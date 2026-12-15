import asyncio
from collections.abc import AsyncIterator, Callable, Iterable, Mapping, Sequence
from contextlib import asynccontextmanager
import ipaddress
from itertools import zip_longest
import re
import socket
import ssl
import time
from typing import Any, NamedTuple
from urllib.parse import urlparse, urlsplit, urlunsplit

import httpx

from .http_bounds import (
    JSON_CONTENT_TYPES,
    _OMIT,
    stream_bytes_async,
    stream_json_async,
)

BLOCKED_HOSTS = {"localhost", "localhost.localdomain", "metadata.google.internal"}
PINNED_MAX_CONNECT_ATTEMPTS = 4
_ERROR_URL_RE = re.compile(r"https?://[^\s'\"<>]+")
SAFE_SERVICE_PATH_RE = re.compile(r"^/[A-Za-z0-9._~/%+:@-]*$")


def _redact_single_url(raw: str) -> str:
    try:
        parsed = urlsplit(raw)
        hostname = parsed.hostname or ""
        host_display = f"[{hostname}]" if ":" in hostname else hostname
        port = f":{parsed.port}" if parsed.port is not None else ""
        authority = host_display + port
        path = "/[redacted]" if "/webhooks/" in parsed.path.casefold() else parsed.path
        query = "[redacted]" if parsed.query else ""
        return urlunsplit((parsed.scheme, authority, path, query, ""))
    except ValueError:
        return "[redacted URL]"


def _redact_error_url(match):
    raw = match.group(0)
    trailing = ""
    while raw and raw[-1] in ".,;:)]}":
        trailing = raw[-1] + trailing
        raw = raw[:-1]
    return _redact_single_url(raw) + trailing


def redact_url(url: object) -> str:
    """Redact query parameters and webhook paths on a single URL."""

    raw = str(url or "").strip()
    if not raw:
        return ""
    return _redact_single_url(raw)


def safe_error_message(error, limit=400):
    """Keep provider failures useful without persisting URL credentials."""

    message = str(error or "").strip() or "Request failed"
    return _ERROR_URL_RE.sub(_redact_error_url, message)[:limit]


def sanitize_pinned_error_message(
    error: object,
    *,
    address: str,
    hostname: str,
    limit: int = 400,
) -> str:
    """Replace pinned IP literals on address boundaries and redact URL secrets."""

    message = str(error or "").strip() or "Request failed"
    if address and hostname:
        try:
            parsed_ip = ipaddress.ip_address(address)
        except ValueError:
            parsed_ip = None
        if parsed_ip is not None and parsed_ip.version == 6:
            message = re.sub(
                re.escape(f"[{address}]"),
                hostname,
                message,
                flags=re.IGNORECASE,
            )
            message = re.sub(
                rf"(?<![0-9A-Fa-f:]){re.escape(address)}(?![0-9A-Fa-f:])",
                hostname,
                message,
                flags=re.IGNORECASE,
            )
        elif address:
            message = re.sub(
                rf"(?<![0-9.]){re.escape(address)}(?![0-9.])",
                hostname,
                message,
            )
    return safe_error_message(message, limit=limit)

class PublicTarget(NamedTuple):
    scheme: str
    host: str
    port: int


class PinnedRequestTarget(NamedTuple):
    original: httpx.URL
    hostname: str
    address: str | None
    pinned: bool
    addresses: tuple[str, ...] = ()


def normalize_allowed_host(value: object) -> str:
    return str(value or "").strip().lower().rstrip(".").strip("[]")


def parse_allowed_hosts(raw: Iterable[str] | str | None) -> set[str]:
    if raw is None:
        return set()
    items = str(raw).split(",") if isinstance(raw, str) else raw
    result: set[str] = set()
    for item in items:
        normalized = normalize_allowed_host(item)
        if normalized:
            result.add(normalized)
    return result


def _is_global_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    mapped = getattr(ip, "ipv4_mapped", None)
    effective = mapped if mapped is not None else ip
    return bool(effective.is_global)


def parse_public_target(url: str, allow_http: bool = False) -> PublicTarget:
    """Parse an outbound URL and enforce local scheme, authority, port, and host policy."""

    try:
        parsed = urlparse(url)
    except ValueError as exc:
        raise ValueError("Invalid public URL") from exc
    allowed_schemes = {"https", "http"} if allow_http else {"https"}
    if parsed.scheme not in allowed_schemes:
        raise ValueError("Sources must use HTTPS")
    if (
        not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise ValueError("Invalid public URL")
    try:
        raw_port = parsed.port
    except ValueError as exc:
        raise ValueError("Invalid public URL") from exc
    if raw_port == 0:
        raise ValueError("Invalid public URL")
    host = parsed.hostname.lower().rstrip(".")
    if not host:
        raise ValueError("Invalid public URL")
    if (
        host in BLOCKED_HOSTS
        or host.endswith(".local")
        or host.endswith(".localhost")
    ):
        raise ValueError("Local addresses are not allowed")
    try:
        literal_ip = ipaddress.ip_address(host)
    except ValueError:
        literal_ip = None
    if literal_ip is not None and not _is_global_ip(literal_ip):
        raise ValueError("Private, loopback, and link-local addresses are not allowed")
    port = (
        raw_port
        if raw_port is not None
        else (443 if parsed.scheme == "https" else 80)
    )
    return PublicTarget(parsed.scheme, host, port)


def resolve_public_target_addresses(target: PublicTarget) -> tuple[str, ...]:
    """Resolve a validated PublicTarget via DNS, enforce global-IP policy on every record, and interleave families."""

    try:
        infos = socket.getaddrinfo(target.host, target.port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ValueError("Host could not be resolved") from exc
    ipv4_addresses: list[str] = []
    ipv6_addresses: list[str] = []
    seen: set[str] = set()
    first_version: int | None = None
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0])
        except ValueError as exc:
            raise ValueError("Invalid public URL") from exc
        if not _is_global_ip(ip):
            raise ValueError(
                "Private, loopback, and link-local addresses are not allowed"
            )
        addr = str(ip)
        if addr in seen:
            continue
        seen.add(addr)
        if first_version is None:
            first_version = ip.version
        if ip.version == 4:
            ipv4_addresses.append(addr)
        else:
            ipv6_addresses.append(addr)
    if not seen:
        raise ValueError("Host did not resolve to an address")
    primary, secondary = (
        (ipv4_addresses, ipv6_addresses)
        if first_version == 4
        else (ipv6_addresses, ipv4_addresses)
    )
    ordered: list[str] = []
    for primary_addr, secondary_addr in zip_longest(primary, secondary):
        if primary_addr is not None:
            ordered.append(primary_addr)
        if secondary_addr is not None:
            ordered.append(secondary_addr)
    return tuple(ordered)


def resolve_public_target_address(target: PublicTarget) -> str:
    """Resolve a validated PublicTarget via DNS and return the first ordered global address."""

    return resolve_public_target_addresses(target)[0]


def resolve_public_target(url: str, allow_http=False):
    target = parse_public_target(url, allow_http=allow_http)
    address = resolve_public_target_address(target)
    return url, address, target.host


_DEFAULT_RESOLVE_PUBLIC_TARGET = resolve_public_target


def validate_public_url(url: str, allow_http=False):
    resolve_public_target(url, allow_http=allow_http)
    return url


async def validate_public_url_async(url: str, allow_http: bool = False) -> str:
    return await asyncio.to_thread(validate_public_url, url, allow_http=allow_http)


def looks_like_local_host(host: str) -> bool:
    cleaned = str(host or "").strip().lower().strip("[]").rstrip(".")
    if not cleaned:
        return False
    try:
        addr = ipaddress.ip_address(cleaned)
        if addr.is_link_local or addr.is_multicast or addr.is_unspecified:
            return False
        return bool(addr.is_loopback or addr.is_private)
    except ValueError:
        pass
    if cleaned == "localhost" or cleaned.endswith(
        (".localhost", ".local", ".internal", ".lan", ".home.arpa")
    ):
        return True
    return "." not in cleaned


def canonical_service_url(
    base_url: str,
    suffix: str = "",
    *,
    reject_percent_in_base_path: bool = False,
    default_root_path: bool = False,
) -> tuple[httpx.URL, str]:
    cleaned_base = str(base_url or "").strip().rstrip("/")
    parsed = urlparse(cleaned_base)
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Service URL must be a plain HTTP(S) origin") from exc
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or port == 0
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Service URL must be a plain HTTP(S) origin")
    base_path = parsed.path.rstrip("/")
    if (
        "\\" in base_path
        or (reject_percent_in_base_path and "%" in base_path)
        or any(seg in {".", ".."} for seg in base_path.split("/"))
    ):
        raise ValueError("Service URL must be a plain HTTP(S) origin")
    full_path = f"{base_path}{suffix}"
    if default_root_path:
        full_path = full_path or "/"
    if full_path and not SAFE_SERVICE_PATH_RE.fullmatch(full_path):
        raise ValueError("Service URL must be a plain HTTP(S) origin")
    scheme = parsed.scheme.lower()
    hostname = parsed.hostname.lower().rstrip(".")
    try:
        is_ipv6 = ipaddress.ip_address(hostname).version == 6
    except ValueError:
        is_ipv6 = False
    authority_host = f"[{hostname}]" if is_ipv6 else hostname
    authority = f"{authority_host}:{port}" if port is not None else authority_host
    return httpx.URL(urlunsplit((scheme, authority, full_path, "", ""))), hostname


def validate_service_url(url: str, allowed_hosts: Iterable[str] | str):
    parsed = urlparse(url)
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Service URL must be a plain HTTP(S) origin") from exc
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or port == 0
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Service URL must be a plain HTTP(S) origin")
    if normalize_allowed_host(parsed.hostname) in parse_allowed_hosts(allowed_hosts):
        return url
    return validate_public_url(url, allow_http=parsed.scheme == "http")


def _match_allowlisted_target(
    url: httpx.URL | str,
    *,
    allow_http: bool,
    allowed: set[str],
) -> PinnedRequestTarget | None:
    if not allowed:
        return None
    raw_url = str(url).strip()
    if not raw_url or any(ch.isspace() for ch in raw_url):
        return None
    try:
        parsed = urlparse(raw_url)
        port = parsed.port
    except ValueError:
        return None
    allowed_schemes = {"https", "http"} if allow_http else {"https"}
    if (
        parsed.scheme not in allowed_schemes
        or not parsed.hostname
        or port == 0
        or parsed.username is not None
        or parsed.password is not None
        or "#" in raw_url
    ):
        return None
    normalized_host = normalize_allowed_host(parsed.hostname)
    if not normalized_host or normalized_host not in allowed:
        return None
    return PinnedRequestTarget(
        original=httpx.URL(raw_url),
        hostname=normalized_host,
        address=None,
        pinned=False,
        addresses=(),
    )


def resolve_pinned_target(
    url: httpx.URL | str,
    *,
    allow_http: bool = False,
    allow_allowlisted_http: bool | None = None,
    allowed_hosts: Iterable[str] | str | None = None,
) -> PinnedRequestTarget:
    allowed = parse_allowed_hosts(allowed_hosts)
    allowlisted_http = allow_http if allow_allowlisted_http is None else allow_allowlisted_http
    allowlisted = _match_allowlisted_target(
        url,
        allow_http=allowlisted_http,
        allowed=allowed,
    )
    if allowlisted is not None:
        return allowlisted
    raw_url = str(url).strip()
    if resolve_public_target is not _DEFAULT_RESOLVE_PUBLIC_TARGET:
        _, address, resolved_host = resolve_public_target(raw_url, allow_http=allow_http)
        addresses: tuple[str, ...] = (address,) if address else ()
    else:
        public_target = parse_public_target(raw_url, allow_http=allow_http)
        addresses = resolve_public_target_addresses(public_target)
        address = addresses[0]
        resolved_host = public_target.host
    return PinnedRequestTarget(
        original=httpx.URL(raw_url),
        hostname=resolved_host,
        address=address,
        pinned=True,
        addresses=addresses,
    )


async def resolve_pinned_target_async(
    url: httpx.URL | str,
    *,
    allow_http: bool = False,
    allow_allowlisted_http: bool | None = None,
    allowed_hosts: Iterable[str] | str | None = None,
) -> PinnedRequestTarget:
    allowed = parse_allowed_hosts(allowed_hosts)
    allowlisted_http = allow_http if allow_allowlisted_http is None else allow_allowlisted_http
    allowlisted = _match_allowlisted_target(
        url,
        allow_http=allowlisted_http,
        allowed=allowed,
    )
    if allowlisted is not None:
        return allowlisted
    return await asyncio.to_thread(
        resolve_pinned_target,
        url,
        allow_http=allow_http,
        allow_allowlisted_http=allowlisted_http,
        allowed_hosts=allowed,
    )


def resolve_service_target(
    base_url: str,
    suffix: str = "",
    *,
    allowed_hosts: Iterable[str] | str | None = None,
) -> PinnedRequestTarget:
    original, _hostname = canonical_service_url(base_url, suffix)
    return resolve_pinned_target(
        original,
        allow_http=original.scheme == "http",
        allowed_hosts=allowed_hosts,
    )


async def resolve_service_target_async(
    base_url: str,
    suffix: str = "",
    *,
    allowed_hosts: Iterable[str] | str | None = None,
) -> PinnedRequestTarget:
    original, _hostname = canonical_service_url(base_url, suffix)
    return await resolve_pinned_target_async(
        original,
        allow_http=original.scheme == "http",
        allowed_hosts=allowed_hosts,
    )


def pinned_attempt_addresses(
    target: PinnedRequestTarget,
    *,
    max_attempts: int = PINNED_MAX_CONNECT_ATTEMPTS,
) -> tuple[str | None, ...]:
    """Return the bounded sequence of addresses to attempt for a resolved target."""

    if not target.pinned:
        return (None,)
    raw_addresses = target.addresses or ((target.address,) if target.address else ())
    if not raw_addresses:
        return (None,)
    limit = max(1, int(max_attempts))
    return tuple(raw_addresses[:limit])


def is_retryable_connect_error(exc: BaseException) -> bool:
    """Return True only for pre-TLS TCP connect errors/timeouts safe to retry on another IP."""

    if not isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout)):
        return False
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, ssl.SSLError):
            return False
        current = current.__cause__ if current.__cause__ is not None else current.__context__
    return True


def pinned_attempt_connect_timeout(
    deadline: float | None,
    *,
    remaining_attempts: int,
    now: float | None = None,
) -> float | None:
    """Compute the per-attempt connect timeout slice from a monotonic deadline.

    Returns ``None`` when no deadline is active, ``0.0`` once the deadline is
    exhausted, all remaining seconds on the final attempt, or an equal share
    ``remaining / remaining_attempts`` when multiple attempts remain.
    """

    if deadline is None:
        return None
    current = time.monotonic() if now is None else now
    remaining = deadline - current
    if remaining <= 0:
        return 0.0
    attempts_left = max(1, int(remaining_attempts))
    if attempts_left <= 1:
        return remaining
    return remaining / attempts_left


def with_connect_timeout(
    base_timeout: float | httpx.Timeout | None,
    connect_timeout: float | None,
) -> httpx.Timeout | None:
    """Return an httpx.Timeout overriding only ``connect`` while preserving other fields."""

    if connect_timeout is None:
        return None
    if isinstance(base_timeout, httpx.Timeout):
        return httpx.Timeout(
            connect=connect_timeout,
            read=base_timeout.read,
            write=base_timeout.write,
            pool=base_timeout.pool,
        )
    if isinstance(base_timeout, (int, float)):
        return httpx.Timeout(float(base_timeout), connect=connect_timeout)
    return httpx.Timeout(None, connect=connect_timeout)


def _effective_httpx_timeout(
    client: httpx.AsyncClient | None,
    timeout: float | httpx.Timeout | None,
    request_kwargs: Mapping[str, Any] | None = None,
) -> float | httpx.Timeout | None:
    if request_kwargs and "timeout" in request_kwargs:
        return request_kwargs["timeout"]
    effective = getattr(client, "timeout", None) if client is not None else timeout
    if effective is None:
        effective = timeout
    return effective


def _connect_budget_seconds(
    client: httpx.AsyncClient | None,
    timeout: float | httpx.Timeout | None,
    request_kwargs: Mapping[str, Any] | None = None,
) -> float | None:
    effective = _effective_httpx_timeout(client, timeout, request_kwargs)
    if isinstance(effective, httpx.Timeout):
        candidate = effective.connect
        if candidate is None:
            candidate = effective.pool
        if candidate is None:
            candidate = effective.read
        return float(candidate) if candidate is not None and candidate > 0 else None
    if isinstance(effective, (int, float)) and effective > 0:
        return float(effective)
    return None


def _build_pinned_request_context(
    client: httpx.AsyncClient,
    method: str,
    target: PinnedRequestTarget,
    *,
    address: str | None = None,
    params: Any = None,
    headers: Mapping[str, str] | None = None,
) -> tuple[httpx.URL, dict[str, str], dict[str, Any] | None, httpx.Request]:
    request_headers = dict(headers or {})
    unpinned_kwargs: dict[str, Any] = {}
    if params is not None:
        unpinned_kwargs["params"] = params
    unpinned_url = client.build_request(method, target.original, **unpinned_kwargs).url
    public_request = client.build_request(method, redact_url(unpinned_url))
    active_address = address if address is not None else target.address
    if not target.pinned or not active_address:
        return target.original, request_headers, None, public_request
    pinned_url = target.original.copy_with(host=active_address)
    default_port = 443 if target.original.scheme == "https" else 80
    host_display = f"[{target.hostname}]" if ":" in target.hostname else target.hostname
    host_header = (
        host_display
        if target.original.port in (None, default_port)
        else f"{host_display}:{target.original.port}"
    )
    pinned_headers = {**request_headers, "Host": host_header}
    return pinned_url, pinned_headers, {"sni_hostname": target.hostname}, public_request


def _rewrite_pinned_request_error(
    exc: httpx.RequestError,
    *,
    target: PinnedRequestTarget,
    public_request: httpx.Request,
    address: str | None = None,
) -> httpx.RequestError:
    active_address = address if address is not None else (target.address or "")
    sanitized = sanitize_pinned_error_message(
        exc,
        address=active_address,
        hostname=target.hostname,
    )
    try:
        return type(exc)(sanitized, request=public_request)
    except TypeError:
        return httpx.RequestError(sanitized, request=public_request)


class _SanitizedPinnedByteStream(httpx.AsyncByteStream):
    def __init__(
        self,
        inner: httpx.AsyncByteStream,
        *,
        target: PinnedRequestTarget,
        public_request: httpx.Request,
        address: str | None = None,
    ) -> None:
        self._inner = inner
        self._target = target
        self._public_request = public_request
        self._address = address if address is not None else target.address

    async def __aiter__(self):
        try:
            async for chunk in self._inner:
                yield chunk
        except httpx.RequestError as exc:
            raise _rewrite_pinned_request_error(
                exc,
                target=self._target,
                public_request=self._public_request,
                address=self._address,
            ) from None

    async def aclose(self) -> None:
        await self._inner.aclose()


async def _ensure_pinned_target_async(
    target: PinnedRequestTarget | httpx.URL | str,
    *,
    allow_http: bool = False,
    allow_allowlisted_http: bool | None = None,
    allowed_hosts: Iterable[str] | str | None = None,
) -> PinnedRequestTarget:
    if isinstance(target, PinnedRequestTarget):
        return target
    return await resolve_pinned_target_async(
        target,
        allow_http=allow_http,
        allow_allowlisted_http=allow_allowlisted_http,
        allowed_hosts=allowed_hosts,
    )


def _prepare_pinned_request(
    client: httpx.AsyncClient,
    method: str,
    target: PinnedRequestTarget,
    *,
    address: str | None = None,
    params: Any = None,
    headers: Mapping[str, str] | None = None,
    request_kwargs: Mapping[str, Any] | None = None,
) -> tuple[httpx.URL, dict[str, Any], httpx.Request]:
    req_url, req_headers, extensions, public_request = _build_pinned_request_context(
        client,
        method,
        target,
        address=address,
        params=params,
        headers=headers,
    )
    call_kwargs = dict(request_kwargs or {})
    if params is not None:
        call_kwargs["params"] = params
    if headers is not None or req_headers:
        call_kwargs["headers"] = req_headers
    if extensions is not None:
        call_kwargs["extensions"] = extensions
    return req_url, call_kwargs, public_request


async def _send_pinned_bounded_async(
    method: str,
    target: PinnedRequestTarget | httpx.URL | str,
    *,
    requester: Callable[..., Any],
    max_bytes: int,
    client: httpx.AsyncClient | None = None,
    timeout: float | httpx.Timeout = 30.0,
    allow_http: bool = False,
    allow_allowlisted_http: bool | None = None,
    allowed_hosts: Iterable[str] | str | None = None,
    allowed_content_types: Sequence[str] | None = None,
    allow_missing_content_type: bool = False,
    content_type_error: str = "Response returned an unsupported content type",
    size_error: str = "Response is too large",
    raise_for_status: Any = _OMIT,
    auth: Any = _OMIT,
    params: Any = None,
    headers: Mapping[str, str] | None = None,
    request_kwargs: Mapping[str, Any] | None = None,
) -> tuple[Any, Any]:
    resolved = await _ensure_pinned_target_async(
        target,
        allow_http=allow_http,
        allow_allowlisted_http=allow_allowlisted_http,
        allowed_hosts=allowed_hosts,
    )

    async def _execute(active_client: httpx.AsyncClient) -> tuple[Any, Any]:
        attempts = pinned_attempt_addresses(resolved)
        base_timeout = _effective_httpx_timeout(active_client, timeout, request_kwargs)
        budget = _connect_budget_seconds(active_client, timeout, request_kwargs)
        connect_start = time.monotonic()
        deadline = (connect_start + budget) if budget is not None else None
        last_failure: tuple[httpx.RequestError, httpx.Request, str | None] | None = None
        for index, attempt_address in enumerate(attempts):
            req_url, call_kwargs, public_request = _prepare_pinned_request(
                active_client,
                method,
                resolved,
                address=attempt_address,
                params=params,
                headers=headers,
                request_kwargs=request_kwargs,
            )
            if attempt_address is not None and deadline is not None:
                connect_slice = pinned_attempt_connect_timeout(
                    deadline,
                    remaining_attempts=len(attempts) - index,
                    now=connect_start if index == 0 else None,
                )
                if connect_slice is not None and connect_slice <= 0:
                    if last_failure is not None:
                        prev_exc, prev_public_request, prev_address = last_failure
                        raise _rewrite_pinned_request_error(
                            prev_exc,
                            target=resolved,
                            public_request=prev_public_request,
                            address=prev_address,
                        ) from None
                elif connect_slice is not None:
                    sliced_timeout = with_connect_timeout(base_timeout, connect_slice)
                    if sliced_timeout is not None:
                        call_kwargs["timeout"] = sliced_timeout
            requester_kwargs: dict[str, Any] = {
                "max_bytes": max_bytes,
                "allowed_content_types": allowed_content_types,
                "allow_missing_content_type": allow_missing_content_type,
                "content_type_error": content_type_error,
                "size_error": size_error,
                "public_request": public_request,
                "auth": auth,
                "follow_redirects": False,
            }
            if raise_for_status is not _OMIT:
                requester_kwargs["raise_for_status"] = raise_for_status
            try:
                return await requester(
                    active_client,
                    method,
                    req_url,
                    **requester_kwargs,
                    **call_kwargs,
                )
            except httpx.RequestError as exc:
                can_retry = (
                    attempt_address is not None
                    and index + 1 < len(attempts)
                    and is_retryable_connect_error(exc)
                    and (deadline is None or time.monotonic() < deadline)
                )
                if can_retry:
                    last_failure = (exc, public_request, attempt_address)
                    continue
                raise _rewrite_pinned_request_error(
                    exc,
                    target=resolved,
                    public_request=public_request,
                    address=attempt_address,
                ) from None
        raise RuntimeError("Pinned request did not attempt any target address")

    if client is not None:
        return await _execute(client)
    async with httpx.AsyncClient(
        timeout=timeout,
        follow_redirects=False,
        trust_env=False,
    ) as managed_client:
        return await _execute(managed_client)


async def _send_pinned_stream_on_client_async(
    client: httpx.AsyncClient,
    method: str,
    resolved: PinnedRequestTarget,
    *,
    timeout: float | httpx.Timeout | None = None,
    params: Any = None,
    headers: Mapping[str, str] | None = None,
    request_kwargs: Mapping[str, Any] | None = None,
) -> tuple[httpx.Response, httpx.Request, str | None]:
    attempts = pinned_attempt_addresses(resolved)
    base_timeout = _effective_httpx_timeout(client, timeout, request_kwargs)
    budget = _connect_budget_seconds(client, timeout, request_kwargs)
    connect_start = time.monotonic()
    deadline = (connect_start + budget) if budget is not None else None
    last_failure: tuple[httpx.RequestError, httpx.Request, str | None] | None = None
    for index, attempt_address in enumerate(attempts):
        req_url, call_kwargs, public_request = _prepare_pinned_request(
            client,
            method,
            resolved,
            address=attempt_address,
            params=params,
            headers=headers,
            request_kwargs=request_kwargs,
        )
        if attempt_address is not None and deadline is not None:
            connect_slice = pinned_attempt_connect_timeout(
                deadline,
                remaining_attempts=len(attempts) - index,
                now=connect_start if index == 0 else None,
            )
            if connect_slice is not None and connect_slice <= 0:
                if last_failure is not None:
                    prev_exc, prev_public_request, prev_address = last_failure
                    raise _rewrite_pinned_request_error(
                        prev_exc,
                        target=resolved,
                        public_request=prev_public_request,
                        address=prev_address,
                    ) from None
            elif connect_slice is not None:
                sliced_timeout = with_connect_timeout(base_timeout, connect_slice)
                if sliced_timeout is not None:
                    call_kwargs["timeout"] = sliced_timeout
        request = client.build_request(method, req_url, **call_kwargs)
        try:
            response = await client.send(request, stream=True, follow_redirects=False)
        except httpx.RequestError as exc:
            can_retry = (
                attempt_address is not None
                and index + 1 < len(attempts)
                and is_retryable_connect_error(exc)
                and (deadline is None or time.monotonic() < deadline)
            )
            if can_retry:
                last_failure = (exc, public_request, attempt_address)
                continue
            raise _rewrite_pinned_request_error(
                exc,
                target=resolved,
                public_request=public_request,
                address=attempt_address,
            ) from None
        try:
            response.request = public_request
            if (
                resolved.pinned
                and attempt_address
                and isinstance(response.stream, httpx.AsyncByteStream)
            ):
                response.stream = _SanitizedPinnedByteStream(
                    response.stream,
                    target=resolved,
                    public_request=public_request,
                    address=attempt_address,
                )
        except BaseException:
            await response.aclose()
            raise
        return response, public_request, attempt_address
    raise RuntimeError("Pinned stream did not attempt any target address")


@asynccontextmanager
async def pinned_stream_async(
    client: httpx.AsyncClient,
    method: str,
    target: PinnedRequestTarget | httpx.URL | str,
    *,
    allow_http: bool = False,
    allow_allowlisted_http: bool | None = None,
    allowed_hosts: Iterable[str] | str | None = None,
    params: Any = None,
    headers: Mapping[str, str] | None = None,
    **request_kwargs: Any,
) -> AsyncIterator[tuple[httpx.Response, str | None]]:
    """Open a streaming response on an existing AsyncClient with multi-address connect fallback."""

    resolved = await _ensure_pinned_target_async(
        target,
        allow_http=allow_http,
        allow_allowlisted_http=allow_allowlisted_http,
        allowed_hosts=allowed_hosts,
    )
    response: httpx.Response | None = None
    public_request: httpx.Request | None = None
    active_address: str | None = None
    try:
        response, public_request, active_address = await _send_pinned_stream_on_client_async(
            client,
            method,
            resolved,
            params=params,
            headers=headers,
            request_kwargs=request_kwargs,
        )
        yield response, active_address
    except httpx.RequestError as exc:
        if public_request is None:
            raise
        raise _rewrite_pinned_request_error(
            exc,
            target=resolved,
            public_request=public_request,
            address=active_address,
        ) from None
    finally:
        if response is not None:
            await response.aclose()


async def send_pinned_bytes_async(
    method: str,
    target: PinnedRequestTarget | httpx.URL | str,
    *,
    max_bytes: int,
    client: httpx.AsyncClient | None = None,
    timeout: float | httpx.Timeout = 30.0,
    allow_http: bool = False,
    allow_allowlisted_http: bool | None = None,
    allowed_hosts: Iterable[str] | str | None = None,
    allowed_content_types: Sequence[str] | None = None,
    allow_missing_content_type: bool = False,
    content_type_error: str = "Response returned an unsupported content type",
    size_error: str = "Response is too large",
    raise_for_status: bool = True,
    auth: Any = _OMIT,
    params: Any = None,
    headers: Mapping[str, str] | None = None,
    bytes_requester: Callable[..., Any] = stream_bytes_async,
    **request_kwargs: Any,
) -> tuple[Any, bytes]:
    return await _send_pinned_bounded_async(
        method,
        target,
        requester=bytes_requester,
        max_bytes=max_bytes,
        client=client,
        timeout=timeout,
        allow_http=allow_http,
        allow_allowlisted_http=allow_allowlisted_http,
        allowed_hosts=allowed_hosts,
        allowed_content_types=allowed_content_types,
        allow_missing_content_type=allow_missing_content_type,
        content_type_error=content_type_error,
        size_error=size_error,
        raise_for_status=raise_for_status,
        auth=auth,
        params=params,
        headers=headers,
        request_kwargs=request_kwargs,
    )


async def send_pinned_json_async(
    method: str,
    target: PinnedRequestTarget | httpx.URL | str,
    *,
    max_bytes: int,
    client: httpx.AsyncClient | None = None,
    timeout: float | httpx.Timeout = 30.0,
    allow_http: bool = False,
    allow_allowlisted_http: bool | None = None,
    allowed_hosts: Iterable[str] | str | None = None,
    allowed_content_types: Sequence[str] | None = JSON_CONTENT_TYPES,
    allow_missing_content_type: bool = True,
    content_type_error: str = "Response returned an unsupported content type",
    size_error: str = "Response is too large",
    auth: Any = _OMIT,
    params: Any = None,
    headers: Mapping[str, str] | None = None,
    json_requester: Callable[..., Any] = stream_json_async,
    **request_kwargs: Any,
) -> tuple[Any, Any]:
    return await _send_pinned_bounded_async(
        method,
        target,
        requester=json_requester,
        max_bytes=max_bytes,
        client=client,
        timeout=timeout,
        allow_http=allow_http,
        allow_allowlisted_http=allow_allowlisted_http,
        allowed_hosts=allowed_hosts,
        allowed_content_types=allowed_content_types,
        allow_missing_content_type=allow_missing_content_type,
        content_type_error=content_type_error,
        size_error=size_error,
        auth=auth,
        params=params,
        headers=headers,
        request_kwargs=request_kwargs,
    )


async def open_pinned_stream_async(
    method: str,
    target: PinnedRequestTarget | httpx.URL | str,
    *,
    timeout: float | httpx.Timeout = 30.0,
    allow_http: bool = False,
    allow_allowlisted_http: bool | None = None,
    allowed_hosts: Iterable[str] | str | None = None,
    params: Any = None,
    headers: Mapping[str, str] | None = None,
    **request_kwargs: Any,
) -> tuple[httpx.AsyncClient, httpx.Response]:
    resolved = await _ensure_pinned_target_async(
        target,
        allow_http=allow_http,
        allow_allowlisted_http=allow_allowlisted_http,
        allowed_hosts=allowed_hosts,
    )
    client = httpx.AsyncClient(
        timeout=timeout,
        follow_redirects=False,
        trust_env=False,
    )
    response: httpx.Response | None = None
    try:
        response, _public_request, _attempt_address = await _send_pinned_stream_on_client_async(
            client,
            method,
            resolved,
            timeout=timeout,
            params=params,
            headers=headers,
            request_kwargs=request_kwargs,
        )
        return client, response
    except BaseException:
        if response is not None:
            await response.aclose()
        await client.aclose()
        raise
