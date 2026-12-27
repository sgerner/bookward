"""Small, defensive client for the optional Librarr integration.

The engine owns the Librarr API key, so the browser never talks to Librarr
directly.  Keeping the client here also makes the media-type behaviour shared
by wishlist imports and the interactive search flow.
"""

from __future__ import annotations

from collections.abc import Mapping
import hashlib
import json
import re
import time
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx

from .config import settings
from .http_bounds import (
    JSON_CONTENT_TYPES,
    validate_response_headers,
)
from .security import (
    PinnedRequestTarget,
    open_pinned_stream_async,
    parse_allowed_hosts,
    resolve_service_target_async,
    safe_error_message,
    send_pinned_bytes_async,
    validate_service_url,
)

MEDIA_TYPES = frozenset({"ebook", "audiobook"})
_BEARER_SECRET_RE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{6,}")
_API_KEY_HEADER_RE = re.compile(r"(?i)\b(?:x-api-key|api[_-]?key)\s*[:=]\s*[^\s,;\"']+")


class StreamingUnsupportedError(ValueError):
    """Raised when the configured Librarr version has no SSE search route."""


class LibrarrRejectedError(ValueError):
    """Raised when Librarr answers a download with HTTP 200 but did not accept it."""


def sanitize_librarr_error(
    error: object,
    *,
    api_key: str = "",
    limit: int = 500,
) -> str:
    cleaned = safe_error_message(error, limit=max(limit * 2, 1000))
    secret = str(api_key or "").strip()
    if secret:
        cleaned = cleaned.replace(secret, "[redacted]")
    cleaned = _BEARER_SECRET_RE.sub("Bearer [redacted]", cleaned)
    cleaned = _API_KEY_HEADER_RE.sub("X-Api-Key: [redacted]", cleaned)
    cleaned = re.sub(r"[\x00-\x1f\x7f]+", " ", cleaned).strip()
    return (cleaned or "Librarr request failed")[:limit]


def _extract_result_text(
    result: Mapping[str, Any],
    keys: tuple[str, ...],
    fallback: str,
) -> str:
    for key in keys:
        value = result.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return str(value)
        if isinstance(value, list):
            parts = [
                str(item)
                for item in value
                if isinstance(item, (str, int, float)) and not isinstance(item, bool) and str(item)
            ]
            if parts:
                return ", ".join(parts)
        if isinstance(value, Mapping):
            for nested_key in ("url", "href", "name", "title"):
                nested = value.get(nested_key)
                if isinstance(nested, str) and nested.strip():
                    return nested.strip()
    return fallback


def librarr_result_title(result: Mapping[str, Any]) -> str:
    return _extract_result_text(result, ("title", "name"), "Untitled result")


def librarr_result_identity(result: Mapping[str, Any], media_type: str | None) -> str:
    """Return a deterministic normalized identity matching LibrarrModal.svelte."""
    media = normalize_media_type(media_type)
    title = librarr_result_title(result)
    author = _extract_result_text(result, ("author", "authors", "artist"), "Author unavailable")
    fmt = _extract_result_text(result, ("media_type", "format", "type"), media)
    raw = _extract_result_text(
        result,
        ("id", "guid", "isbn", "asin"),
        f"{title}-{author}-{fmt}",
    ).strip().lower()
    return f"{media}:{raw}"


def normalize_media_type(value: str | None) -> str:
    media_type = str(value or "audiobook").strip().lower()
    if media_type not in MEDIA_TYPES:
        raise ValueError("Librarr media type must be ebook or audiobook")
    return media_type


def canonical_librarr_url(value: str | None) -> str:
    raw = str(value or "").strip().rstrip("/")
    if not raw:
        return ""
    try:
        parsed = urlsplit(raw)
    except ValueError:
        return raw
    scheme = parsed.scheme.lower()
    hostname = (parsed.hostname or "").lower().rstrip(".")
    if not scheme or not hostname or parsed.username or parsed.password:
        return raw
    host_part = f"[{hostname}]" if ":" in hostname else hostname
    try:
        port = parsed.port
    except ValueError:
        return raw
    default_port = (scheme == "http" and port == 80) or (scheme == "https" and port == 443)
    authority = f"{host_part}:{port}" if port is not None and not default_port else host_part
    path = parsed.path.rstrip("/")
    return urlunsplit((scheme, authority, path, "", ""))


def wishlist_idempotency_key(
    *,
    book_key: str,
    media_type: str | None,
    service_url: str | None,
) -> str:
    """Return a deterministic wishlist handoff key scoped by book, media format, and service URL."""

    normalized_book = str(book_key or "").strip()
    if not normalized_book:
        raise ValueError("Book identity is required for Librarr wishlist handoff")
    media = normalize_media_type(media_type)
    canonical_url = canonical_librarr_url(service_url)
    return hashlib.sha256(
        f"wishlist:{normalized_book}:{media}:{canonical_url}".encode("utf-8")
    ).hexdigest()


def download_idempotency_key(
    *,
    book_key: str,
    media_type: str | None,
    result: Mapping[str, Any],
    service_url: str | None,
) -> str:
    """Return a deterministic download handoff key scoped by book, media format, service URL, and result."""

    normalized_book = str(book_key or "").strip()
    media = normalize_media_type(media_type)
    canonical_url = canonical_librarr_url(service_url)
    encoded = json.dumps(dict(result), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(
        f"download:{normalized_book}:{media}:{canonical_url}:{encoded}".encode("utf-8")
    ).hexdigest()


def _service_credentials(config: Mapping[str, Any]) -> tuple[str, dict[str, str], set[str]]:
    base_url = str(config.get("librarr_url", "")).strip().rstrip("/")
    api_key = str(config.get("librarr_api_key", "")).strip()
    if not base_url or not api_key:
        raise ValueError("Connect Librarr first")
    allowed_hosts = parse_allowed_hosts(config.get("librarr_allowed_hosts", ""))
    return base_url, {"X-Api-Key": api_key}, allowed_hosts


def _service(config: dict[str, Any]) -> tuple[str, dict[str, str]]:
    base_url, headers, allowed_hosts = _service_credentials(config)
    validate_service_url(base_url, allowed_hosts)
    return base_url, headers


async def _resolve_librarr_target(
    config: Mapping[str, Any],
    endpoint: str,
) -> tuple[PinnedRequestTarget, dict[str, str]]:
    base_url, headers, allowed_hosts = _service_credentials(config)
    target = await resolve_service_target_async(
        base_url,
        endpoint,
        allowed_hosts=allowed_hosts,
    )
    return target, headers


def _results(payload: Any) -> list[dict[str, Any]]:
    """Extract a bounded list from the response shapes used by Librarr versions."""

    values: Any = payload
    if isinstance(payload, dict):
        for key in ("results", "items", "books", "data"):
            if key in payload:
                values = payload[key]
                break
    if not isinstance(values, list):
        return []
    # Do not reflect arbitrary nested payloads into the browser.  A generous
    # cap still keeps a broken/hostile service from making the page enormous.
    output: list[dict[str, Any]] = []
    for value in values[:50]:
        if not isinstance(value, dict):
            continue
        try:
            if len(json.dumps(value, separators=(",", ":"))) > 25_000:
                continue
        except (TypeError, ValueError):
            continue
        output.append(value)
    return output


async def search(config: dict[str, Any], query: str, media_type: str) -> dict[str, Any]:
    media = normalize_media_type(media_type)
    clean_query = str(query).strip()
    if len(clean_query) < 2 or len(clean_query) > 200:
        raise ValueError("Search must be between 2 and 200 characters")
    endpoint = "/api/search/audiobooks" if media == "audiobook" else "/api/search"
    target, headers = await _resolve_librarr_target(config, endpoint)
    async with httpx.AsyncClient(timeout=30, follow_redirects=False, trust_env=False) as client:
        _response, body = await send_pinned_bytes_async(
            "GET",
            target,
            client=client,
            params={"q": clean_query},
            headers=headers,
            max_bytes=settings.librarr_max_bytes,
            allowed_content_types=JSON_CONTENT_TYPES,
            allow_missing_content_type=True,
            content_type_error="Librarr returned an unsupported search content type",
            size_error="Librarr search response is too large",
        )
        try:
            payload = json.loads(body)
        except ValueError as exc:
            raise ValueError("Librarr returned an invalid search response") from exc
    return {"results": _results(payload), "media_type": media}


async def open_search_stream(
    config: dict[str, Any], query: str, media_type: str
) -> tuple[httpx.AsyncClient, httpx.Response]:
    """Open Librarr's SSE search and return its live response for proxying.

    The client and response stay open until the downstream consumer closes the
    stream. Callers must close both, including when the browser disconnects.
    """

    media = normalize_media_type(media_type)
    clean_query = str(query).strip()
    if len(clean_query) < 2 or len(clean_query) > 200:
        raise ValueError("Search must be between 2 and 200 characters")
    endpoint = (
        "/api/search/audiobooks/stream"
        if media == "audiobook"
        else "/api/search/stream"
    )
    target, headers = await _resolve_librarr_target(config, endpoint)
    headers = {**headers, "Accept": "text/event-stream"}
    client, response = await open_pinned_stream_async(
        "GET",
        target,
        timeout=httpx.Timeout(55.0, connect=5.0),
        params={"q": clean_query},
        headers=headers,
    )
    try:
        if response.status_code in {404, 405}:
            raise StreamingUnsupportedError(
                "The connected Librarr version does not support streaming search"
            )
        response.raise_for_status()
        content_type = response.headers.get("content-type", "").lower()
        if not content_type.startswith("text/event-stream"):
            raise StreamingUnsupportedError(
                "The connected Librarr version does not support streaming search"
            )
        validate_response_headers(
            response,
            max_bytes=settings.librarr_stream_max_bytes,
            allowed_content_types=("text/event-stream",),
            allow_missing_content_type=False,
            size_error="Librarr search stream is too large",
        )
        return client, response
    except BaseException:
        await response.aclose()
        await client.aclose()
        raise


async def download(config: dict[str, Any], result: dict[str, Any], media_type: str, idempotency_key: str) -> dict[str, Any]:
    media = normalize_media_type(media_type)
    if not result:
        raise ValueError("Choose a Librarr search result first")
    # Validate and bound the forwarded object before it reaches the service.
    try:
        encoded = json.dumps(result, separators=(",", ":"))
    except (TypeError, ValueError) as exc:
        raise ValueError("Librarr search result is not valid JSON") from exc
    if len(encoded) > 100_000:
        raise ValueError("Librarr search result is too large")
    endpoint = "/api/download/audiobook" if media == "audiobook" else "/api/download"
    target, headers = await _resolve_librarr_target(config, endpoint)
    request_headers = {**headers, "Idempotency-Key": idempotency_key}
    async with httpx.AsyncClient(timeout=30, follow_redirects=False, trust_env=False) as client:
        _response, body = await send_pinned_bytes_async(
            "POST",
            target,
            client=client,
            headers=request_headers,
            json=result,
            max_bytes=settings.librarr_max_bytes,
            allowed_content_types=JSON_CONTENT_TYPES,
            allow_missing_content_type=True,
            content_type_error="Librarr returned an unsupported download content type",
            size_error="Librarr download response is too large",
        )
        try:
            payload = json.loads(body) if body.strip() else {}
        except ValueError:
            payload = {}
    if not isinstance(payload, dict):
        return {"result": payload}
    if payload.get("success") is False:
        raise LibrarrRejectedError(
            sanitize_librarr_error(
                payload.get("error") or "Librarr did not accept this download",
                api_key=str(config.get("librarr_api_key") or ""),
            )
        )
    return payload


async def fetch_delivery_state(
    config: Mapping[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return Librarr's current downloads and its recent activity."""

    async with httpx.AsyncClient(timeout=30, follow_redirects=False, trust_env=False) as client:

        async def _read(endpoint: str, key: str, params: dict[str, str]) -> list[dict[str, Any]]:
            target, headers = await _resolve_librarr_target(config, endpoint)
            _response, body = await send_pinned_bytes_async(
                "GET",
                target,
                client=client,
                params=params,
                headers=headers,
                max_bytes=settings.librarr_max_bytes,
                allowed_content_types=JSON_CONTENT_TYPES,
                allow_missing_content_type=True,
                content_type_error="Librarr returned an unsupported status content type",
                size_error="Librarr status response is too large",
            )
            payload = json.loads(body)
            items = payload.get(key) if isinstance(payload, dict) else None
            if items is not None and not isinstance(items, list):
                raise ValueError("Librarr returned an invalid status response")
            return [item for item in items or [] if isinstance(item, dict)]

        downloads = await _read("/api/downloads", "downloads", {})
        events = await _read("/api/activity", "events", {"limit": "500"})
    return downloads, events


async def test_connection(
    config: Mapping[str, Any],
    *,
    media_type: str = "audiobook",
) -> dict[str, Any]:
    """Run a read-only authenticated probe against Librarr without writing any data."""

    media = normalize_media_type(media_type)
    base_url, headers, _allowed_hosts = _service_credentials(config)
    api_key = headers.get("X-Api-Key", "")
    endpoint = "/api/search/audiobooks" if media == "audiobook" else "/api/search"
    target, resolved_headers = await _resolve_librarr_target(config, endpoint)
    started = time.monotonic()
    try:
        async with httpx.AsyncClient(timeout=15, follow_redirects=False, trust_env=False) as client:
            response, body = await send_pinned_bytes_async(
                "GET",
                target,
                client=client,
                params={"q": "bookward"},
                headers=resolved_headers,
                max_bytes=settings.librarr_max_bytes,
                allowed_content_types=JSON_CONTENT_TYPES,
                allow_missing_content_type=True,
                content_type_error="Librarr returned an unsupported probe content type",
                size_error="Librarr probe response is too large",
            )
            if body.strip():
                try:
                    json.loads(body)
                except ValueError as exc:
                    raise ValueError(
                        "Librarr returned a non-JSON response. Check the server URL."
                    ) from exc
    except httpx.HTTPStatusError as exc:
        status_code = exc.response.status_code if exc.response is not None else 0
        if status_code in {401, 403}:
            raise PermissionError(
                f"Librarr rejected the API key (HTTP {status_code}). Check your Librarr API key."
            ) from exc
        if status_code in {404, 405}:
            raise ValueError(
                f"Librarr search endpoint was not found at this URL (HTTP {status_code}). Check the server URL."
            ) from exc
        raise RuntimeError(
            f"Librarr returned HTTP {status_code}: {sanitize_librarr_error(exc, api_key=api_key)}"
        ) from exc
    latency_ms = max(0, int(round((time.monotonic() - started) * 1000)))
    return {
        "ok": True,
        "checked": True,
        "url": canonical_librarr_url(base_url),
        "media_type": media,
        "latency_ms": latency_ms,
        "status_code": response.status_code,
    }

