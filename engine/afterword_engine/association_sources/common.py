"""Shared text normalization and pinned HTTPS transport for association providers."""

from __future__ import annotations

from collections.abc import Callable, Mapping
import time
from typing import Any

import httpx

from ..associations import record_association_request
from ..identity import book_identity
from ..jobs import run_fenced_write_stage
from ..security import resolve_pinned_target_async, send_pinned_json_async


DEFAULT_USER_AGENT = "Bookward/0.1 (+self-hosted book recommender)"
FATAL_HTTP_STATUS_CODES = frozenset({401, 403, 429})


def is_fatal_provider_error(exc: Exception) -> bool:
    """Return True when an upstream HTTP status should abort the run immediately."""

    return (
        isinstance(exc, httpx.HTTPStatusError)
        and exc.response is not None
        and exc.response.status_code in FATAL_HTTP_STATUS_CODES
    )


class AssociationRunCircuitBreaker:
    """Per-run circuit breaker and total-failure tracker for association providers."""

    def __init__(
        self,
        *,
        max_consecutive_failures: int = 3,
        max_run_seconds: float | None = None,
        clock: Callable[[], float] | None = None,
    ):
        self.max_consecutive_failures = max(1, int(max_consecutive_failures))
        self._clock: Callable[[], float] = clock if clock is not None else time.monotonic
        self.deadline: float | None = (
            self._clock() + max(0.0, float(max_run_seconds))
            if max_run_seconds is not None
            else None
        )
        self.attempted_seeds = 0
        self.succeeded_seeds = 0
        self.consecutive_failures = 0
        self.total_failures = 0
        self.last_error: Exception | None = None
        self.tripped = False

    def should_stop(self) -> bool:
        """Return True when the circuit breaker has tripped or the run budget expired."""

        if self.tripped:
            return True
        if self.deadline is not None and self._clock() >= self.deadline:
            self.tripped = True
            return True
        return False

    def record_success(self) -> None:
        """Record a seed that completed without a transport or parsing failure."""

        self.attempted_seeds += 1
        self.succeeded_seeds += 1
        self.consecutive_failures = 0

    def record_failure(self, exc: Exception) -> bool:
        """Record a seed failure and return True if the circuit breaker tripped."""

        self.attempted_seeds += 1
        self.total_failures += 1
        self.consecutive_failures += 1
        self.last_error = exc
        if (
            is_fatal_provider_error(exc)
            or self.consecutive_failures >= self.max_consecutive_failures
            or (self.deadline is not None and self._clock() >= self.deadline)
        ):
            self.tripped = True
        return self.tripped

    def raise_if_total_failure(self) -> None:
        """Re-raise the last captured error when zero seeds succeeded and at least one failed."""

        if (
            self.succeeded_seeds == 0
            and self.total_failures > 0
            and self.last_error is not None
        ):
            raise self.last_error


def clean(value: object, limit: int = 500) -> str:
    """Collapse provider text whitespace and enforce a field length limit."""

    return " ".join(str(value or "").split()).strip()[:limit]


def title_key(value: object) -> str:
    """Return the normalized title component of a book identity."""

    return book_identity(value, "").split("\x1f", 1)[0]


async def fetch_pinned_association_json(
    url: httpx.URL | str,
    *,
    provider: str,
    request_key: str,
    source_label: str,
    params: Mapping[str, Any] | None = None,
    timeout_seconds: float,
    max_bytes: int,
    user_agent: str = DEFAULT_USER_AGENT,
    require_mapping: bool = True,
    on_response: Callable[[httpx.Response], None] | None = None,
) -> tuple[Any, httpx.Headers]:
    """Fetch JSON over SSRF-pinned HTTPS and record association request telemetry."""

    target = await resolve_pinned_target_async(url)
    try:
        async with httpx.AsyncClient(
            timeout=timeout_seconds,
            follow_redirects=False,
            trust_env=False,
            headers={"User-Agent": user_agent},
        ) as client:
            response, payload = await send_pinned_json_async(
                "GET",
                target,
                client=client,
                params=params,
                max_bytes=max_bytes,
                content_type_error=f"{source_label} returned an unsupported content type",
                size_error=f"{source_label} response is too large",
            )
            if require_mapping and not isinstance(payload, Mapping):
                raise ValueError(f"{source_label} response must be an object")
            if on_response is not None:
                on_response(response)
    except Exception:
        await run_fenced_write_stage(
            record_association_request, provider, request_key, "error"
        )
        raise
    await run_fenced_write_stage(
        record_association_request, provider, request_key, "ok"
    )
    return payload, response.headers
