"""Shared text normalization and pinned HTTPS transport for association providers."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

import httpx

from ..associations import record_association_request
from ..identity import book_identity
from ..jobs import run_fenced_write_stage
from ..security import resolve_pinned_target_async, send_pinned_json_async


DEFAULT_USER_AGENT = "Bookward/0.1 (+self-hosted book recommender)"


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
