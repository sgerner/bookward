"""On-demand cached Open Library Read API availability lookups."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx

from .covers import _openlibrary_request, metadata_client
from .database import connect, transaction
from .isbn import canonical_isbn

OPEN_LIBRARY_READ_API_BASE = "https://openlibrary.org/api/volumes/brief/isbn"
ALLOWED_ITEM_URL_HOSTS = frozenset({"openlibrary.org", "archive.org"})

STATUS_FREE_TO_READ = "free_to_read"
STATUS_BORROWABLE = "borrowable"
STATUS_PREVIEW = "preview"
STATUS_UNAVAILABLE = "unavailable"
STATUS_ERROR = "error"

STATUS_LABELS: dict[str, str] = {
    STATUS_FREE_TO_READ: "Free to read",
    STATUS_BORROWABLE: "Borrow on Open Library",
    STATUS_PREVIEW: "Read preview",
}

_ACTIONABLE_STATUSES = (STATUS_FREE_TO_READ, STATUS_BORROWABLE, STATUS_PREVIEW)

POSITIVE_TTL_SECONDS = 48 * 3600
MISS_TTL_SECONDS = 6 * 3600
ERROR_TTL_SECONDS = 15 * 60

MAX_BATCH_ISBNS = 24
MAX_UNCACHED_LOOKUPS_PER_REQUEST = 4
MAX_CACHE_ENTRIES = 2048


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _format_timestamp(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat(timespec="microseconds")


def _parse_timestamp(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def validate_openlibrary_item_url(value: object) -> str:
    """Validate an Open Library / Internet Archive item URL and return it as HTTPS.

    The Read API returns ``http://`` and ``www.`` links, so those are upgraded.
    Other hosts, embedded credentials, non-default ports, and control characters
    are rejected.
    """

    if not isinstance(value, str):
        return ""
    raw = value.strip()
    if not raw or len(raw) > 2048:
        return ""
    if any(ord(ch) < 32 or ord(ch) == 127 or ch.isspace() for ch in raw):
        return ""
    try:
        parsed = urlsplit(raw)
    except ValueError:
        return ""
    default_port = {"http": 80, "https": 443}.get(parsed.scheme.casefold())
    if default_port is None:
        return ""
    if parsed.username is not None or parsed.password is not None:
        return ""
    try:
        port = parsed.port
    except ValueError:
        return ""
    if port is not None and port != default_port:
        return ""
    host = (parsed.hostname or "").casefold().rstrip(".").removeprefix("www.")
    if host not in ALLOWED_ITEM_URL_HOSTS:
        return ""
    path = parsed.path or "/"
    if not path.startswith("/"):
        return ""
    return urlunsplit(("https", host, path, parsed.query, parsed.fragment))


def parse_openlibrary_read_response(payload: object) -> tuple[str, str]:
    """Extract the best actionable reading status and validated itemURL.

    ``full access`` maps to ``free_to_read`` and is preferred over ``lendable``
    (``borrowable``), which is preferred over previewable ``restricted`` items
    (``preview``). ``checked out``, ``noview`` items, invalid URLs, and other
    statuses map to ``unavailable``.
    """

    if not isinstance(payload, dict):
        return (STATUS_UNAVAILABLE, "")
    items = payload.get("items")
    if not isinstance(items, list):
        return (STATUS_UNAVAILABLE, "")

    borrowable_url = ""
    preview_url = ""
    for entry in items:
        if not isinstance(entry, dict):
            continue
        raw_status = str(entry.get("status") or "").strip().casefold()
        item_url = validate_openlibrary_item_url(entry.get("itemURL"))
        if not item_url:
            continue
        if raw_status == "full access":
            return (STATUS_FREE_TO_READ, item_url)
        if raw_status == "lendable" and not borrowable_url:
            borrowable_url = item_url
        elif raw_status in ("restricted", "preview") and not preview_url:
            raw_preview = str(entry.get("preview") or "").strip().casefold()
            if raw_preview != "noview":
                preview_url = item_url

    if borrowable_url:
        return (STATUS_BORROWABLE, borrowable_url)
    if preview_url:
        return (STATUS_PREVIEW, preview_url)
    return (STATUS_UNAVAILABLE, "")


def _public_entry(isbn: str, status: str, item_url: str, *, cached: bool) -> dict[str, Any]:
    normalized_status = status if status in _ACTIONABLE_STATUSES else STATUS_UNAVAILABLE
    validated_url = (
        validate_openlibrary_item_url(item_url)
        if normalized_status in _ACTIONABLE_STATUSES
        else ""
    )
    if normalized_status in _ACTIONABLE_STATUSES and not validated_url:
        normalized_status = STATUS_UNAVAILABLE
    return {
        "isbn": isbn,
        "status": normalized_status,
        "label": STATUS_LABELS.get(normalized_status, ""),
        "item_url": validated_url,
        "cached": cached,
    }


def _read_cached_availability(
    isbns: list[str],
    *,
    now: datetime | None = None,
) -> dict[str, dict[str, Any]]:
    if not isbns:
        return {}
    current_time = now or _utc_now()
    marks = ",".join("?" for _ in isbns)
    with connect() as con:
        found = con.execute(
            f"SELECT isbn, status, item_url, expires_at FROM openlibrary_availability_cache "
            f"WHERE isbn IN ({marks})",
            isbns,
        ).fetchall()

    results: dict[str, dict[str, Any]] = {}
    expired_isbns: list[str] = []
    for row_item in found:
        isbn = str(row_item["isbn"])
        expires_at = _parse_timestamp(row_item["expires_at"])
        if expires_at is None or expires_at <= current_time:
            expired_isbns.append(isbn)
            continue
        results[isbn] = _public_entry(
            isbn,
            str(row_item["status"] or ""),
            str(row_item["item_url"] or ""),
            cached=True,
        )

    if expired_isbns:
        expired_marks = ",".join("?" for _ in expired_isbns)
        with transaction() as con:
            con.execute(
                f"DELETE FROM openlibrary_availability_cache WHERE isbn IN ({expired_marks})",
                expired_isbns,
            )

    return results


def _write_cached_availability(
    entries: list[tuple[str, str, str, float]],
    *,
    now: datetime | None = None,
    max_entries: int = MAX_CACHE_ENTRIES,
) -> None:
    if not entries:
        return
    current_time = now or _utc_now()
    fetched_at = _format_timestamp(current_time)
    with transaction() as con:
        for isbn, status, item_url, ttl_seconds in entries:
            if ttl_seconds <= 0:
                continue
            expires_at = _format_timestamp(current_time + timedelta(seconds=ttl_seconds))
            con.execute(
                """INSERT INTO openlibrary_availability_cache(isbn, status, item_url, fetched_at, expires_at)
                VALUES(?, ?, ?, ?, ?)
                ON CONFLICT(isbn) DO UPDATE SET
                    status=excluded.status,
                    item_url=excluded.item_url,
                    fetched_at=excluded.fetched_at,
                    expires_at=excluded.expires_at""",
                (isbn, status, item_url, fetched_at, expires_at),
            )
        if max_entries > 0:
            rows_all = con.execute(
                "SELECT isbn FROM openlibrary_availability_cache "
                "ORDER BY fetched_at DESC, isbn DESC"
            ).fetchall()
            stale_isbns = [str(item["isbn"]) for item in rows_all[max_entries:]]
            for start in range(0, len(stale_isbns), 400):
                batch = stale_isbns[start : start + 400]
                marks = ",".join("?" for _ in batch)
                con.execute(
                    f"DELETE FROM openlibrary_availability_cache WHERE isbn IN ({marks})",
                    batch,
                )


def normalize_requested_isbns(
    raw_isbns: list[str] | tuple[str, ...],
    *,
    max_items: int = MAX_BATCH_ISBNS,
) -> list[str]:
    """Return deduplicated canonical ISBN-13 strings in request order."""

    result: list[str] = []
    seen: set[str] = set()
    for raw in raw_isbns:
        canon = canonical_isbn(raw)
        if not canon or canon in seen:
            continue
        seen.add(canon)
        result.append(canon)
        if len(result) >= max_items:
            break
    return result


async def _fetch_single_isbn_availability(
    client: httpx.AsyncClient,
    isbn: str,
) -> tuple[str, str, float]:
    """Query Open Library Read API for one canonical ISBN.

    Returns ``(cache_status, validated_item_url, ttl_seconds)``.
    """

    url = f"{OPEN_LIBRARY_READ_API_BASE}/{isbn}.json"
    try:
        response = await _openlibrary_request(client, url)
        if response.status_code == 404:
            return (STATUS_UNAVAILABLE, "", MISS_TTL_SECONDS)
        if response.is_error:
            return (STATUS_ERROR, "", ERROR_TTL_SECONDS)
        payload = response.json()
    except (httpx.HTTPError, ValueError, TimeoutError, OSError):
        return (STATUS_ERROR, "", ERROR_TTL_SECONDS)

    status, item_url = parse_openlibrary_read_response(payload)
    if status in _ACTIONABLE_STATUSES:
        return (status, item_url, POSITIVE_TTL_SECONDS)
    return (STATUS_UNAVAILABLE, "", MISS_TTL_SECONDS)


async def lookup_openlibrary_availability(
    raw_isbns: list[str] | tuple[str, ...],
    *,
    client: httpx.AsyncClient | None = None,
    max_uncached: int = MAX_UNCACHED_LOOKUPS_PER_REQUEST,
) -> dict[str, Any]:
    """Resolve Open Library availability for a bounded batch of ISBNs."""

    normalized_isbns = normalize_requested_isbns(raw_isbns, max_items=MAX_BATCH_ISBNS)
    if not normalized_isbns:
        return {"items": {}, "truncated": False}

    cached_items = await asyncio.to_thread(_read_cached_availability, normalized_isbns)
    items: dict[str, dict[str, Any]] = dict(cached_items)
    uncached = [isbn for isbn in normalized_isbns if isbn not in cached_items]
    lookup_cap = max(0, int(max_uncached))
    to_fetch = uncached[:lookup_cap]
    truncated = len(uncached) > lookup_cap

    if to_fetch:
        to_cache: list[tuple[str, str, str, float]] = []
        if client is None:
            async with metadata_client() as owned_client:
                for isbn in to_fetch:
                    cache_status, item_url, ttl_seconds = await _fetch_single_isbn_availability(
                        owned_client, isbn
                    )
                    to_cache.append((isbn, cache_status, item_url, ttl_seconds))
                    items[isbn] = _public_entry(isbn, cache_status, item_url, cached=False)
        else:
            for isbn in to_fetch:
                cache_status, item_url, ttl_seconds = await _fetch_single_isbn_availability(
                    client, isbn
                )
                to_cache.append((isbn, cache_status, item_url, ttl_seconds))
                items[isbn] = _public_entry(isbn, cache_status, item_url, cached=False)

        await asyncio.to_thread(_write_cached_availability, to_cache)

    return {"items": items, "truncated": truncated}
