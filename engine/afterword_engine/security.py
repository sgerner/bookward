import asyncio
from collections.abc import Callable, Iterable, Mapping, Sequence
import ipaddress
import re
import socket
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
_ERROR_URL_RE = re.compile(r"https?://[^\s'\"<>]+")
_SAFE_SERVICE_PATH_RE = re.compile(r"^/[A-Za-z0-9._~/%+:@-]*$")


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


def resolve_public_target_address(target: PublicTarget) -> str:
    """Resolve a validated PublicTarget via DNS and enforce global-IP policy."""

    try:
        infos = socket.getaddrinfo(target.host, target.port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ValueError("Host could not be resolved") from exc
    addresses = []
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0])
        except ValueError as exc:
            raise ValueError("Invalid public URL") from exc
        if not _is_global_ip(ip):
            raise ValueError(
                "Private, loopback, and link-local addresses are not allowed"
            )
        addresses.append(str(ip))
    if not addresses:
        raise ValueError("Host did not resolve to an address")
    return addresses[0]


def resolve_public_target(url: str, allow_http=False):
    target = parse_public_target(url, allow_http=allow_http)
    address = resolve_public_target_address(target)
    return url, address, target.host


def validate_public_url(url: str, allow_http=False):
    resolve_public_target(url, allow_http=allow_http)
    return url


def canonical_service_url(base_url: str, suffix: str = "") -> tuple[httpx.URL, str]:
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
    if "\\" in base_path or any(seg in {".", ".."} for seg in base_path.split("/")):
        raise ValueError("Service URL must be a plain HTTP(S) origin")
    full_path = f"{base_path}{suffix}"
    if full_path and not _SAFE_SERVICE_PATH_RE.fullmatch(full_path):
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
    _, address, resolved_host = resolve_public_target(raw_url, allow_http=allow_http)
    return PinnedRequestTarget(
        original=httpx.URL(raw_url),
        hostname=resolved_host,
        address=address,
        pinned=True,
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


def _build_pinned_request_context(
    client: httpx.AsyncClient,
    method: str,
    target: PinnedRequestTarget,
    *,
    params: Any = None,
    headers: Mapping[str, str] | None = None,
) -> tuple[httpx.URL, dict[str, str], dict[str, Any] | None, httpx.Request]:
    request_headers = dict(headers or {})
    unpinned_kwargs: dict[str, Any] = {}
    if params is not None:
        unpinned_kwargs["params"] = params
    unpinned_url = client.build_request(method, target.original, **unpinned_kwargs).url
    public_request = client.build_request(method, redact_url(unpinned_url))
    if not target.pinned or not target.address:
        return target.original, request_headers, None, public_request
    pinned_url = target.original.copy_with(host=target.address)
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
) -> httpx.RequestError:
    sanitized = sanitize_pinned_error_message(
        exc,
        address=target.address or "",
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
    ) -> None:
        self._inner = inner
        self._target = target
        self._public_request = public_request

    async def __aiter__(self):
        try:
            async for chunk in self._inner:
                yield chunk
        except httpx.RequestError as exc:
            raise _rewrite_pinned_request_error(
                exc,
                target=self._target,
                public_request=self._public_request,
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
    params: Any = None,
    headers: Mapping[str, str] | None = None,
    request_kwargs: Mapping[str, Any] | None = None,
) -> tuple[httpx.URL, dict[str, Any], httpx.Request]:
    req_url, req_headers, extensions, public_request = _build_pinned_request_context(
        client,
        method,
        target,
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
        req_url, call_kwargs, public_request = _prepare_pinned_request(
            active_client,
            method,
            resolved,
            params=params,
            headers=headers,
            request_kwargs=request_kwargs,
        )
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
            raise _rewrite_pinned_request_error(
                exc,
                target=resolved,
                public_request=public_request,
            ) from None

    if client is not None:
        return await _execute(client)
    async with httpx.AsyncClient(
        timeout=timeout,
        follow_redirects=False,
        trust_env=False,
    ) as managed_client:
        return await _execute(managed_client)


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
        req_url, call_kwargs, public_request = _prepare_pinned_request(
            client,
            method,
            resolved,
            params=params,
            headers=headers,
            request_kwargs=request_kwargs,
        )
        request = client.build_request(method, req_url, **call_kwargs)
        try:
            response = await client.send(request, stream=True, follow_redirects=False)
        except httpx.RequestError as exc:
            raise _rewrite_pinned_request_error(
                exc,
                target=resolved,
                public_request=public_request,
            ) from None
        response.request = public_request
        if resolved.pinned and resolved.address and isinstance(response.stream, httpx.AsyncByteStream):
            response.stream = _SanitizedPinnedByteStream(
                response.stream,
                target=resolved,
                public_request=public_request,
            )
        return client, response
    except BaseException:
        if response is not None:
            await response.aclose()
        await client.aclose()
        raise
