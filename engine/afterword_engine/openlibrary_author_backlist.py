"""On-demand cached Open Library author backlist lookups."""

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
import json
import re
import sqlite3
from typing import Any
from urllib.parse import urlencode

import httpx

from .covers import _openlibrary_request, metadata_client
from .database import (
    connect,
    normalize_muted_author_entry,
    transaction,
    upsert_candidate_source,
)
from .identity import (
    ReadIdentityIndex,
    _folded_author_match_key,
    _series_entry_volume_sort_key,
    book_author_identity_keys,
    book_canonical_author_key,
    book_openlibrary_work_id,
    canonical_series_key,
    classify_series_volume,
    compute_missing_core_volumes,
    _normalize_series_number,
    derive_series_metadata,
    expand_series_volume_core_numbers,
    extract_series_info,
    folded_author_matches,
    format_series_name,
    normalize_key,
)
from .subjects import extract_series_subjects
from .ingestion import (
    load_verified_read_metadata_rows_in_connection,
    read_identity_rows_with_current_verified_work_ids,
    resolve_eligible_candidate_sources,
)
from .isbn import isbn_parts
from .quality import (
    _projected_verified_identity_row,
    _quality_identity_projection,
)

OPEN_LIBRARY_SEARCH_URL = "https://openlibrary.org/search.json"
OPEN_LIBRARY_AUTHOR_SEARCH_URL = "https://openlibrary.org/search/authors.json"
OPEN_LIBRARY_WORKS_BASE = "https://openlibrary.org/works"

AUTHOR_BACKLIST_SOURCE_NAME = "Open Library · Author backlist"
AUTHOR_BACKLIST_SOURCE_URL = "https://openlibrary.org/authors?backlist=manual"
AUTHOR_BACKLIST_SOURCE_KIND = "openlibrary_backlist"

POSITIVE_TTL_SECONDS = 48 * 3600
MISS_TTL_SECONDS = 6 * 3600
MAX_CACHE_ENTRIES = 512

DEFAULT_PAGE_LIMIT = 20
MAX_PAGE_LIMIT = 50
MAX_VERIFIED_WORK_IDS = 40

_OL_AUTHOR_ID_RE = re.compile(r"OL\d+A")
_OL_WORK_ID_RE = re.compile(r"/works/OL\d+W")
_YEAR_RE = re.compile(r"\b(1[4-9]\d{2}|20\d{2})\b")
_PARTIAL_SPLIT_OF_RE = re.compile(
    r"\b(?:part|pt\.?)\s+(?:\d{1,2}|[ivx]{1,4}|one|two|three|four)\s+of\s+(?:\d{1,2}|[ivx]{1,4}|two|three|four)\b",
    re.IGNORECASE,
)
_PARTIAL_SPLIT_MARKER_RE = re.compile(
    r"(?::|,|\(|-|—|–)\s*(?:part|pt\.?)\s+(?:\d{1,2}|[ivx]{1,4}|one|two|three|four)\b",
    re.IGNORECASE,
)


class OpenLibraryBacklistError(RuntimeError):
    """Raised when an upstream Open Library request fails or returns invalid data."""


class OpenLibraryBacklistConflictError(RuntimeError):
    """Raised when shortlisting a backlist work that is already in Reading History."""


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


def normalize_ol_author_id(value: object) -> str:
    if not isinstance(value, str):
        return ""
    cleaned = value.strip()
    if cleaned.startswith("/authors/"):
        cleaned = cleaned[len("/authors/") :]
    cleaned = cleaned.strip("/")
    return cleaned if _OL_AUTHOR_ID_RE.fullmatch(cleaned) else ""


def normalize_ol_work_id(value: object) -> str:
    if not isinstance(value, str):
        return ""
    cleaned = value.strip()
    if cleaned.startswith("OL") and cleaned.endswith("W"):
        cleaned = f"/works/{cleaned}"
    return cleaned if _OL_WORK_ID_RE.fullmatch(cleaned) else ""


def parse_publication_year(entry: Mapping[str, Any]) -> int | None:
    """Extract a reasonable 4-digit publication year from an Open Library work entry."""
    max_year = _utc_now().year + 5
    raw_year = entry.get("first_publish_year")
    if isinstance(raw_year, int) and not isinstance(raw_year, bool):
        if 1400 <= raw_year <= max_year:
            return raw_year
    raw_date = entry.get("first_publish_date")
    if isinstance(raw_date, str) and raw_date.strip():
        match = _YEAR_RE.search(raw_date)
        if match:
            year = int(match.group(1))
            if 1400 <= year <= max_year:
                return year
    return None


def _build_author_match_context(
    raw_author: str, raw_key: str
) -> tuple[str, str, set[str]]:
    normalized_entry = normalize_muted_author_entry(raw_author, key=raw_key)
    canonical_key = normalized_entry["key"] if normalized_entry else ""
    fallback_display_name = (
        normalized_entry["name"] if normalized_entry else (raw_author or raw_key)
    )

    match_keys: set[str] = set()
    if canonical_key:
        match_keys.add(canonical_key)
        folded_canon = _folded_author_match_key(canonical_key)
        if folded_canon:
            match_keys.add(folded_canon)
        canon_from_key = book_canonical_author_key(canonical_key)
        if canon_from_key:
            match_keys.add(canon_from_key)
    if raw_key:
        for candidate_key in book_author_identity_keys(raw_key):
            folded = _folded_author_match_key(candidate_key) or candidate_key
            if folded:
                match_keys.add(folded)
        canon_raw_key = book_canonical_author_key(raw_key)
        if canon_raw_key:
            folded_raw_key = _folded_author_match_key(canon_raw_key) or canon_raw_key
            if folded_raw_key:
                match_keys.add(folded_raw_key)
                if not canonical_key:
                    canonical_key = folded_raw_key
    return canonical_key, fallback_display_name, match_keys


def _read_cache_entry(
    cache_key: str,
    *,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    current_time = now or _utc_now()
    with connect() as con:
        found = con.execute(
            "SELECT cache_key, ol_author_id, ol_author_name, resolution_source, "
            "total_works, payload_json, fetched_at, expires_at "
            "FROM openlibrary_author_backlist_cache WHERE cache_key=?",
            (cache_key,),
        ).fetchone()
    if found is None:
        return None
    expires_at = _parse_timestamp(found["expires_at"])
    if expires_at is None or expires_at <= current_time:
        with transaction() as con:
            con.execute(
                "DELETE FROM openlibrary_author_backlist_cache WHERE cache_key=?",
                (cache_key,),
            )
        return None
    try:
        payload = json.loads(str(found["payload_json"] or "{}"))
    except ValueError:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    return {
        "cache_key": str(found["cache_key"]),
        "ol_author_id": str(found["ol_author_id"] or ""),
        "ol_author_name": str(found["ol_author_name"] or ""),
        "resolution_source": str(found["resolution_source"] or ""),
        "total_works": int(found["total_works"] or 0),
        "payload": payload,
    }


def _write_cache_entry(
    *,
    cache_key: str,
    ol_author_id: str,
    ol_author_name: str,
    resolution_source: str,
    total_works: int,
    payload: Mapping[str, Any],
    ttl_seconds: float,
    now: datetime | None = None,
    max_entries: int = MAX_CACHE_ENTRIES,
) -> None:
    if ttl_seconds <= 0:
        return
    current_time = now or _utc_now()
    fetched_at = _format_timestamp(current_time)
    expires_at = _format_timestamp(current_time + timedelta(seconds=ttl_seconds))
    payload_json = json.dumps(payload, ensure_ascii=False)
    with transaction() as con:
        con.execute(
            """INSERT INTO openlibrary_author_backlist_cache(
                cache_key, ol_author_id, ol_author_name, resolution_source,
                total_works, payload_json, fetched_at, expires_at
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(cache_key) DO UPDATE SET
                ol_author_id=excluded.ol_author_id,
                ol_author_name=excluded.ol_author_name,
                resolution_source=excluded.resolution_source,
                total_works=excluded.total_works,
                payload_json=excluded.payload_json,
                fetched_at=excluded.fetched_at,
                expires_at=excluded.expires_at""",
            (
                cache_key,
                ol_author_id,
                ol_author_name,
                resolution_source,
                int(total_works),
                payload_json,
                fetched_at,
                expires_at,
            ),
        )
        if max_entries > 0:
            rows_all = con.execute(
                "SELECT cache_key FROM openlibrary_author_backlist_cache "
                "ORDER BY fetched_at DESC, cache_key DESC"
            ).fetchall()
            stale_keys = [str(item["cache_key"]) for item in rows_all[max_entries:]]
            for start in range(0, len(stale_keys), 400):
                batch = stale_keys[start : start + 400]
                marks = ",".join("?" for _ in batch)
                con.execute(
                    f"DELETE FROM openlibrary_author_backlist_cache "
                    f"WHERE cache_key IN ({marks})",
                    batch,
                )


def _load_projected_reads(con) -> list[dict[str, Any]]:
    read_rows = [
        dict(item)
        for item in con.execute(
            "SELECT r.id, r.title, r.author, "
            "COALESCE(r.additional_authors, '') AS additional_authors, "
            "r.isbn, "
            "COALESCE(r.openlibrary_work_id, '') AS openlibrary_work_id "
            "FROM reads r "
            "ORDER BY r.id"
        ).fetchall()
    ]
    if not read_rows:
        return []
    try:
        read_metadata_rows = load_verified_read_metadata_rows_in_connection(con)
    except sqlite3.OperationalError as exc:
        if "no such column" not in str(exc).casefold():
            raise
        read_metadata_rows = []
    return read_identity_rows_with_current_verified_work_ids(
        read_rows, read_metadata_rows
    )


def _collect_local_author_state(match_keys: set[str]) -> dict[str, Any]:
    """Load local reads, candidates, and verified Open Library work IDs for matching."""
    with connect() as con:
        enriched_reads = _load_projected_reads(con)

        quality_projection = _quality_identity_projection(con)
        candidate_rows = [
            _projected_verified_identity_row(dict(item))
            for item in con.execute(
                "SELECT c.id, c.title, c.author, c.status, c.isbn13, c.isbn10, "
                f"c.genres, {quality_projection} "
                "FROM candidates c "
                "LEFT JOIN candidate_quality q ON q.candidate_id = c.id "
                "WHERE c.status IN ('saved', 'imported', 'recommended', 'rejected', 'maybe_later', 'dnf') "
                "ORDER BY c.id"
            ).fetchall()
        ]
        accepted_recommended = [
            item
            for item in candidate_rows
            if item.get("status") == "recommended"
            and str(item.get("quality_status") or "").strip().casefold() == "accepted"
        ]
        eligible_discover_sources = (
            resolve_eligible_candidate_sources(accepted_recommended, con=con)
            if accepted_recommended
            else {}
        )

    verified_work_ids: list[str] = []
    seen_work_ids: set[str] = set()

    for item in enriched_reads:
        if not ReadIdentityIndex.matches_author_keys(item, match_keys):
            continue
        wid = normalize_ol_work_id(book_openlibrary_work_id(item))
        if wid and wid not in seen_work_ids:
            seen_work_ids.add(wid)
            verified_work_ids.append(wid)
            if len(verified_work_ids) >= MAX_VERIFIED_WORK_IDS:
                break

    if len(verified_work_ids) < MAX_VERIFIED_WORK_IDS:
        for item in candidate_rows:
            if not ReadIdentityIndex.matches_author_keys(item, match_keys):
                continue
            wid = normalize_ol_work_id(book_openlibrary_work_id(item))
            if wid and wid not in seen_work_ids:
                seen_work_ids.add(wid)
                verified_work_ids.append(wid)
                if len(verified_work_ids) >= MAX_VERIFIED_WORK_IDS:
                    break

    shortlist_rows = [
        item for item in candidate_rows if item.get("status") in ("saved", "imported")
    ]
    discover_rows = [
        item
        for item in accepted_recommended
        if item.get("id") is not None and int(item["id"]) in eligible_discover_sources
    ]
    past_decision_rows = [
        item
        for item in candidate_rows
        if item.get("status") in ("rejected", "maybe_later", "dnf")
    ]

    return {
        "verified_work_ids": verified_work_ids,
        "read_index": ReadIdentityIndex.from_reads(enriched_reads, retain_rows=True),
        "shortlist_index": ReadIdentityIndex.from_reads(shortlist_rows, retain_rows=True),
        "discover_index": ReadIdentityIndex.from_reads(discover_rows, retain_rows=True),
        "past_index": ReadIdentityIndex.from_reads(past_decision_rows, retain_rows=True),
    }


def _name_matches_author(
    candidate_name: object,
    target_display_name: str,
    match_keys: set[str],
) -> bool:
    name_str = str(candidate_name or "").strip()
    if not name_str:
        return False
    if folded_author_matches(target_display_name, name_str):
        return True
    for key in book_author_identity_keys(name_str):
        folded = _folded_author_match_key(key) or key
        if key in match_keys or folded in match_keys:
            return True
    return False


async def _ol_get_json(client: httpx.AsyncClient, url: str) -> dict[str, Any]:
    try:
        response = await _openlibrary_request(client, url)
        if response.is_error:
            raise OpenLibraryBacklistError(
                f"Open Library returned HTTP {response.status_code}."
            )
        payload = response.json()
    except OpenLibraryBacklistError:
        raise
    except (httpx.HTTPError, ValueError, TimeoutError, OSError) as exc:
        raise OpenLibraryBacklistError(
            "Open Library could not be reached right now."
        ) from exc
    if not isinstance(payload, dict):
        raise OpenLibraryBacklistError("Open Library returned an unexpected response.")
    return payload


async def _resolve_author_via_verified_works(
    client: httpx.AsyncClient,
    verified_work_ids: list[str],
    display_name: str,
    match_keys: set[str],
) -> tuple[str, str]:
    if not verified_work_ids:
        return ("", "")
    query = "key:(" + " OR ".join(f'"{wid}"' for wid in verified_work_ids) + ")"
    params = urlencode(
        {
            "q": query,
            "fields": "key,author_key,author_name",
            "limit": len(verified_work_ids),
        }
    )
    payload = await _ol_get_json(client, f"{OPEN_LIBRARY_SEARCH_URL}?{params}")
    docs = payload.get("docs")
    if not isinstance(docs, list):
        return ("", "")

    counts: Counter[str] = Counter()
    names_by_id: dict[str, str] = {}
    for doc in docs:
        if not isinstance(doc, dict):
            continue
        author_keys = doc.get("author_key") or []
        author_names = doc.get("author_name") or []
        if not isinstance(author_keys, list) or not isinstance(author_names, list):
            continue
        for raw_id, raw_name in zip(author_keys, author_names):
            ol_id = normalize_ol_author_id(raw_id)
            if not ol_id:
                continue
            if _name_matches_author(raw_name, display_name, match_keys):
                counts[ol_id] += 1
                if ol_id not in names_by_id and isinstance(raw_name, str) and raw_name.strip():
                    names_by_id[ol_id] = raw_name.strip()

    if not counts:
        return ("", "")
    best_id = sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))[0][0]
    return (best_id, names_by_id.get(best_id, display_name))


async def _resolve_author_via_search(
    client: httpx.AsyncClient,
    display_name: str,
    match_keys: set[str],
) -> tuple[str, str]:
    params = urlencode({"q": display_name, "limit": 5})
    payload = await _ol_get_json(client, f"{OPEN_LIBRARY_AUTHOR_SEARCH_URL}?{params}")
    docs = payload.get("docs")
    if not isinstance(docs, list):
        return ("", "")

    target_folded = _folded_author_match_key(display_name) or display_name.casefold()
    candidates: list[tuple[int, int, str, str]] = []
    for doc in docs:
        if not isinstance(doc, dict):
            continue
        ol_id = normalize_ol_author_id(doc.get("key"))
        if not ol_id:
            continue
        doc_name = str(doc.get("name") or "").strip()
        alt_names = doc.get("alternate_names")
        all_names = [doc_name] if doc_name else []
        if isinstance(alt_names, list):
            all_names.extend(
                str(alt).strip() for alt in alt_names if isinstance(alt, str) and alt.strip()
            )
        if not any(_name_matches_author(name, display_name, match_keys) for name in all_names):
            continue
        exact_primary = int(
            bool(doc_name)
            and (_folded_author_match_key(doc_name) or doc_name.casefold()) == target_folded
        )
        raw_work_count = doc.get("work_count")
        work_count = int(raw_work_count) if isinstance(raw_work_count, int) else 0
        candidates.append((exact_primary, work_count, ol_id, doc_name or display_name))

    if not candidates:
        return ("", "")
    candidates.sort(key=lambda item: (-item[0], -item[1], item[2]))
    _, _, best_id, best_name = candidates[0]
    return (best_id, best_name)


def _normalize_works_page(
    payload: Mapping[str, Any],
    *,
    ol_author_name: str,
) -> tuple[int, list[dict[str, Any]]]:
    raw_entries = payload.get("docs")
    if not isinstance(raw_entries, list):
        raise OpenLibraryBacklistError(
            "Open Library author works response did not contain results."
        )
    raw_size = payload.get("numFound")
    total_works = (
        int(raw_size)
        if isinstance(raw_size, int) and raw_size >= 0
        else len(raw_entries)
    )
    normalized: list[dict[str, Any]] = []
    seen_work_ids: set[str] = set()
    for entry in raw_entries:
        if not isinstance(entry, dict):
            continue
        work_id = normalize_ol_work_id(entry.get("key"))
        title = " ".join(str(entry.get("title") or "").split()).strip()
        if not work_id or not title:
            continue
        if work_id in seen_work_ids:
            continue
        seen_work_ids.add(work_id)
        year = parse_publication_year(entry)
        normalized.append(
            {
                "work_id": work_id,
                "title": title,
                "author": ol_author_name,
                "first_publication_year": year,
                "openlibrary_url": f"https://openlibrary.org{work_id}",
            }
        )
    return total_works, normalized


def _annotate_works_with_local_status(
    works: list[dict[str, Any]],
    *,
    fallback_author: str,
    local_state: Mapping[str, Any],
) -> list[dict[str, Any]]:
    read_index: ReadIdentityIndex = local_state["read_index"]
    shortlist_index: ReadIdentityIndex = local_state["shortlist_index"]
    discover_index: ReadIdentityIndex = local_state["discover_index"]
    past_index: ReadIdentityIndex = local_state["past_index"]

    annotated: list[dict[str, Any]] = []
    for work in works:
        author_for_match = str(work.get("author") or fallback_author).strip() or fallback_author
        probe = {
            "title": work["title"],
            "author": author_for_match,
            "openlibrary_work_id": work["work_id"],
        }
        local_status = "unread"
        local_candidate_id: int | None = None
        if read_index.matches(probe):
            local_status = "read"
        else:
            for status_name, index in (
                ("shortlist", shortlist_index),
                ("discover", discover_index),
                ("past_decisions", past_index),
            ):
                matched = index.matching_rows(probe)
                if matched:
                    local_status = status_name
                    first_row = matched[0]
                    if isinstance(first_row, Mapping) and first_row.get("id") is not None:
                        local_candidate_id = int(first_row["id"])
                    break
        annotated.append(
            {
                "work_id": work["work_id"],
                "title": work["title"],
                "author": author_for_match,
                "first_publication_year": work.get("first_publication_year"),
                "openlibrary_url": work["openlibrary_url"],
                "local_status": local_status,
                "local_candidate_id": local_candidate_id,
            }
        )
    return annotated


async def lookup_author_backlist(
    *,
    author: str | None = None,
    key: str | None = None,
    offset: int = 0,
    limit: int = DEFAULT_PAGE_LIMIT,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Resolve an author on Open Library and return a paginated, locally-matched backlist."""
    raw_author = (author or "").strip()
    raw_key = (key or "").strip()
    canonical_key, display_name, match_keys = _build_author_match_context(
        raw_author, raw_key
    )
    if not canonical_key or not match_keys:
        raise ValueError("Valid author name or key is required.")

    bounded_offset = max(0, int(offset))
    bounded_limit = max(1, min(MAX_PAGE_LIMIT, int(limit)))

    local_state = await asyncio.to_thread(_collect_local_author_state, match_keys)

    resolve_cache_key = f"resolve:{canonical_key}"
    cached_resolution = await asyncio.to_thread(_read_cache_entry, resolve_cache_key)

    async def _run_with_client(active_client: httpx.AsyncClient) -> dict[str, Any]:
        resolution_cached = False
        if cached_resolution is not None:
            ol_author_id = cached_resolution["ol_author_id"]
            ol_author_name = cached_resolution["ol_author_name"]
            resolution_source = cached_resolution["resolution_source"]
            resolution_cached = True
        else:
            ol_author_id, ol_author_name = await _resolve_author_via_verified_works(
                active_client,
                local_state["verified_work_ids"],
                display_name,
                match_keys,
            )
            resolution_source = "verified_work" if ol_author_id else ""
            if not ol_author_id:
                ol_author_id, ol_author_name = await _resolve_author_via_search(
                    active_client,
                    display_name,
                    match_keys,
                )
                resolution_source = "author_search" if ol_author_id else ""
            ttl = POSITIVE_TTL_SECONDS if ol_author_id else MISS_TTL_SECONDS
            await asyncio.to_thread(
                _write_cache_entry,
                cache_key=resolve_cache_key,
                ol_author_id=ol_author_id,
                ol_author_name=ol_author_name,
                resolution_source=resolution_source,
                total_works=0,
                payload={"found": bool(ol_author_id)},
                ttl_seconds=ttl,
            )

        if not ol_author_id:
            return {
                "status": "not_found",
                "author": display_name,
                "canonical_key": canonical_key,
                "ol_author_id": "",
                "ol_author_name": "",
                "resolution_source": "",
                "total_works": 0,
                "offset": bounded_offset,
                "limit": bounded_limit,
                "has_more": False,
                "next_offset": None,
                "cached": resolution_cached,
                "unread_count": 0,
                "works": [],
            }

        works_cache_key = (
            f"works:{ol_author_id}:offset:{bounded_offset}:limit:{bounded_limit}"
        )
        cached_page = await asyncio.to_thread(_read_cache_entry, works_cache_key)
        page_cached = False
        if cached_page is not None:
            total_works = int(cached_page["total_works"])
            raw_works = cached_page["payload"].get("works")
            works = raw_works if isinstance(raw_works, list) else []
            raw_entry_count = int(cached_page["payload"].get("raw_count") or len(works))
            page_cached = True
        else:
            # Not /authors/{id}/works.json: that lists newest records first
            # (mostly untitled-year translations), search ranks by readership.
            params = urlencode(
                {
                    "author_key": ol_author_id,
                    "fields": "key,title,first_publish_year",
                    "limit": bounded_limit,
                    "offset": bounded_offset,
                }
            )
            payload = await _ol_get_json(active_client, f"{OPEN_LIBRARY_SEARCH_URL}?{params}")
            raw_entries = payload.get("docs")
            raw_entry_count = len(raw_entries) if isinstance(raw_entries, list) else 0
            total_works, works = _normalize_works_page(
                payload,
                ol_author_name=ol_author_name or display_name,
            )
            await asyncio.to_thread(
                _write_cache_entry,
                cache_key=works_cache_key,
                ol_author_id=ol_author_id,
                ol_author_name=ol_author_name or display_name,
                resolution_source=resolution_source,
                total_works=total_works,
                payload={"works": works, "raw_count": raw_entry_count},
                ttl_seconds=POSITIVE_TTL_SECONDS,
            )

        annotated = _annotate_works_with_local_status(
            works,
            fallback_author=display_name,
            local_state=local_state,
        )
        next_offset_candidate = bounded_offset + raw_entry_count
        has_more = raw_entry_count > 0 and next_offset_candidate < total_works
        unread_count = sum(1 for item in annotated if item["local_status"] == "unread")

        return {
            "status": "ok",
            "author": display_name,
            "canonical_key": canonical_key,
            "ol_author_id": ol_author_id,
            "ol_author_name": ol_author_name or display_name,
            "resolution_source": resolution_source,
            "total_works": total_works,
            "offset": bounded_offset,
            "limit": bounded_limit,
            "has_more": has_more,
            "next_offset": next_offset_candidate if has_more else None,
            "cached": resolution_cached and page_cached,
            "unread_count": unread_count,
            "works": annotated,
        }

    if client is None:
        async with metadata_client() as owned_client:
            return await _run_with_client(owned_client)
    return await _run_with_client(client)


def _is_partial_split_edition(title: str) -> bool:
    """Return True for split-volume partial editions such as 'Part 1 of 2' or 'Title: Part 1'."""
    if not title:
        return False
    if _PARTIAL_SPLIT_OF_RE.search(title):
        return True
    return bool(_PARTIAL_SPLIT_MARKER_RE.search(title))


def _match_series_fields(
    names: object, positions: object, target_series_key: str
) -> tuple[str, str | None] | None:
    """Match the parallel `series_name` / `series_position` lists of a search doc."""
    if not isinstance(names, list):
        return None
    aligned = isinstance(positions, list) and len(positions) == len(names)
    for index, raw_name in enumerate(names):
        name = format_series_name(raw_name)
        if canonical_series_key(name) == target_series_key:
            volume = _normalize_series_number(positions[index]) if aligned else None
            return (name, volume)
    return None


def _match_work_to_series(
    title: str,
    raw_subjects: object,
    target_series_key: str,
    target_display_name: str,
    series_names: object = None,
    series_positions: object = None,
) -> tuple[str, str | None, str | None] | None:
    """Match an Open Library work to `target_series_key`, returning `(series_name, volume, role)` or None."""
    if _is_partial_split_edition(title):
        return None

    title_meta = derive_series_metadata(title)
    # Open Library's own series fields; most works carry no `series:` subject.
    listed = _match_series_fields(series_names, series_positions, target_series_key)
    if listed:
        name, volume = listed
        volume = volume or title_meta.series_volume
        return (name, volume, classify_series_volume(volume))
    title_series_key = canonical_series_key(
        title_meta.series_name, series_label=title_meta.series_label
    )
    if title_series_key and title_series_key != target_series_key:
        return None

    matched_subject_name = ""
    matched_subject_volume: str | None = None
    conflicting_subject_volume = False
    for raw_tag in extract_series_subjects(raw_subjects, limit=None):
        tag_body = re.sub(r"^series\s*:\s*", "", raw_tag, flags=re.IGNORECASE).strip()
        tag_info = extract_series_info(tag_body, ranges=True)
        tag_name = format_series_name(tag_info.series_name or tag_info.base_title or tag_body)
        tag_key = canonical_series_key(tag_name)
        if tag_key != target_series_key:
            continue
        if not matched_subject_name and tag_name:
            matched_subject_name = tag_name
        if tag_info.volume:
            if matched_subject_volume is None:
                matched_subject_volume = tag_info.volume
            elif matched_subject_volume != tag_info.volume:
                conflicting_subject_volume = True

    if conflicting_subject_volume:
        return None

    if (
        title_meta.series_volume
        and matched_subject_volume
        and title_meta.series_volume != matched_subject_volume
    ):
        return None

    derived_meta = derive_series_metadata(title, raw_subjects)
    derived_key = canonical_series_key(
        derived_meta.series_name, series_label=derived_meta.series_label
    )

    if derived_key == target_series_key:
        series_name = derived_meta.series_name or matched_subject_name or target_display_name
        volume = title_meta.series_volume or matched_subject_volume or derived_meta.series_volume
        return (series_name, volume, classify_series_volume(volume))

    if matched_subject_name or title_series_key == target_series_key:
        series_name = title_meta.series_name or matched_subject_name or target_display_name
        volume = title_meta.series_volume or matched_subject_volume
        return (series_name, volume, classify_series_volume(volume))

    return None


def _normalize_series_works_page(
    payload: Mapping[str, Any],
    *,
    target_series_key: str,
    target_display_name: str,
    fallback_author: str,
) -> tuple[int, list[dict[str, Any]]]:
    raw_entries = payload.get("docs")
    if not isinstance(raw_entries, list):
        raise OpenLibraryBacklistError(
            "Open Library series works response did not contain results."
        )
    raw_size = payload.get("numFound")
    total_works = (
        int(raw_size)
        if isinstance(raw_size, int) and raw_size >= 0
        else len(raw_entries)
    )
    normalized: list[dict[str, Any]] = []
    seen_work_ids: set[str] = set()
    for entry in raw_entries:
        if not isinstance(entry, dict):
            continue
        work_id = normalize_ol_work_id(entry.get("key"))
        title = " ".join(str(entry.get("title") or "").split()).strip()
        if not work_id or not title or work_id in seen_work_ids:
            continue
        matched = _match_work_to_series(
            title,
            entry.get("subject"),
            target_series_key,
            target_display_name,
            entry.get("series_name"),
            entry.get("series_position"),
        )
        if matched is None:
            continue
        seen_work_ids.add(work_id)
        series_name, series_volume, series_role = matched
        raw_authors = entry.get("author_name")
        author_name = ""
        if isinstance(raw_authors, list):
            for candidate_author in raw_authors:
                if isinstance(candidate_author, str) and candidate_author.strip():
                    author_name = candidate_author.strip()
                    break
        elif isinstance(raw_authors, str) and raw_authors.strip():
            author_name = raw_authors.strip()
        if not author_name:
            author_name = fallback_author
        year = parse_publication_year(entry)
        normalized.append(
            {
                "work_id": work_id,
                "title": title,
                "author": author_name,
                "first_publication_year": year,
                "openlibrary_url": f"https://openlibrary.org{work_id}",
                "series_name": series_name,
                "series_volume": series_volume,
                "series_role": series_role,
            }
        )

    normalized.sort(
        key=lambda item: (
            _series_entry_volume_sort_key(item.get("series_volume")),
            (
                0,
                int(item["first_publication_year"]),
            )
            if isinstance(item.get("first_publication_year"), int)
            else (1, 0),
            str(item.get("title") or "").casefold(),
            str(item.get("work_id") or ""),
        )
    )
    return total_works, normalized


def _collect_local_series_state(target_series_key: str) -> dict[str, Any]:
    """Load local read/candidate indexes and missing core volumes for a series."""
    with connect() as con:
        enriched_reads = _load_projected_reads(con)
        raw_series_reads = [
            dict(item)
            for item in con.execute(
                "SELECT title, author, COALESCE(exclude_from_recommendations, 0) AS excluded "
                "FROM reads"
            ).fetchall()
        ]
        quality_projection = _quality_identity_projection(con)
        candidate_rows = [
            _projected_verified_identity_row(dict(item))
            for item in con.execute(
                "SELECT c.id, c.title, c.author, c.status, c.isbn13, c.isbn10, "
                f"c.genres, {quality_projection} "
                "FROM candidates c "
                "LEFT JOIN candidate_quality q ON q.candidate_id = c.id "
                "WHERE c.status IN ('saved', 'imported', 'recommended', 'rejected', 'maybe_later', 'dnf') "
                "ORDER BY c.id"
            ).fetchall()
        ]
        accepted_recommended = [
            item
            for item in candidate_rows
            if item.get("status") == "recommended"
            and str(item.get("quality_status") or "").strip().casefold() == "accepted"
        ]
        eligible_discover_sources = (
            resolve_eligible_candidate_sources(accepted_recommended, con=con)
            if accepted_recommended
            else {}
        )

    included_volumes: list[str] = []
    excluded_core_numbers: set[int] = set()
    author_counts: Counter[str] = Counter()
    for read_row in raw_series_reads:
        meta = derive_series_metadata(read_row.get("title"))
        row_key = canonical_series_key(meta.series_name, series_label=meta.series_label)
        if row_key != target_series_key:
            continue
        if int(read_row.get("excluded") or 0) == 1:
            if meta.series_volume:
                excluded_core_numbers.update(
                    expand_series_volume_core_numbers(meta.series_volume)
                )
            continue
        if meta.series_volume:
            included_volumes.append(meta.series_volume)
        author_text = str(read_row.get("author") or "").strip()
        if author_text:
            author_counts[author_text] += 1

    missing_volumes = [
        volume
        for volume in compute_missing_core_volumes(included_volumes)
        if int(volume) not in excluded_core_numbers
    ]
    primary_author = (
        sorted(author_counts.items(), key=lambda pair: (-pair[1], pair[0]))[0][0]
        if author_counts
        else ""
    )

    shortlist_rows = [
        item for item in candidate_rows if item.get("status") in ("saved", "imported")
    ]
    discover_rows = [
        item
        for item in accepted_recommended
        if item.get("id") is not None and int(item["id"]) in eligible_discover_sources
    ]
    past_decision_rows = [
        item
        for item in candidate_rows
        if item.get("status") in ("rejected", "maybe_later", "dnf")
    ]

    return {
        "missing_volumes": missing_volumes,
        "primary_author": primary_author,
        "read_index": ReadIdentityIndex.from_reads(enriched_reads, retain_rows=True),
        "shortlist_index": ReadIdentityIndex.from_reads(shortlist_rows, retain_rows=True),
        "discover_index": ReadIdentityIndex.from_reads(discover_rows, retain_rows=True),
        "past_index": ReadIdentityIndex.from_reads(past_decision_rows, retain_rows=True),
    }


def _annotate_series_works(
    works: list[dict[str, Any]],
    *,
    fallback_author: str,
    local_state: Mapping[str, Any],
    missing_volumes: list[str],
) -> list[dict[str, Any]]:
    base_annotated = _annotate_works_with_local_status(
        works,
        fallback_author=fallback_author,
        local_state=local_state,
    )
    missing_set = set(missing_volumes)
    enriched: list[dict[str, Any]] = []
    for raw_work, item in zip(works, base_annotated):
        series_volume = raw_work.get("series_volume")
        fills_missing = False
        if item["local_status"] != "read" and missing_set and isinstance(series_volume, str) and series_volume:
            covered = expand_series_volume_core_numbers(series_volume)
            fills_missing = any(str(num) in missing_set for num in covered)
        enriched.append(
            {
                **item,
                "series_name": raw_work.get("series_name") or "",
                "series_volume": series_volume,
                "series_role": raw_work.get("series_role"),
                "fills_missing_volume": fills_missing,
            }
        )
    return enriched


async def lookup_series_backlist(
    *,
    series: str | None = None,
    key: str | None = None,
    author: str | None = None,
    offset: int = 0,
    limit: int = DEFAULT_PAGE_LIMIT,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Look up paginated Open Library works for a series and annotate local status and gaps."""
    raw_series = (series or "").strip()
    raw_key = (key or "").strip()
    raw_author = (author or "").strip()

    target_series_key = canonical_series_key(raw_series) or canonical_series_key(raw_key)
    if not target_series_key:
        raise ValueError("Valid series name or key is required.")

    display_name = (
        format_series_name(raw_series)
        or format_series_name(raw_key)
        or raw_series
        or raw_key
    )
    bounded_offset = max(0, int(offset))
    bounded_limit = max(1, min(MAX_PAGE_LIMIT, int(limit)))

    local_state = await asyncio.to_thread(_collect_local_series_state, target_series_key)
    effective_author = raw_author or str(local_state.get("primary_author") or "").strip()
    author_cache_part = (
        _folded_author_match_key(effective_author) or effective_author.casefold()
        if effective_author
        else "*"
    )
    cache_key = (
        f"series:{target_series_key}:author:{author_cache_part}:"
        f"offset:{bounded_offset}:limit:{bounded_limit}"
    )

    cached_page = await asyncio.to_thread(_read_cache_entry, cache_key)

    async def _run_with_client(active_client: httpx.AsyncClient) -> dict[str, Any]:
        page_cached = False
        if cached_page is not None:
            total_works = int(cached_page["total_works"])
            raw_works = cached_page["payload"].get("works")
            works = raw_works if isinstance(raw_works, list) else []
            raw_entry_count = int(cached_page["payload"].get("raw_count") or len(works))
            page_cached = True
        else:
            query_params: dict[str, Any] = {
                "q": display_name,
                "fields": (
                    "key,title,author_name,first_publish_year,subject,"
                    "series_name,series_position"
                ),
                "limit": bounded_limit,
                "offset": bounded_offset,
            }
            if effective_author:
                query_params["author"] = effective_author
            params = urlencode(query_params)
            payload = await _ol_get_json(
                active_client, f"{OPEN_LIBRARY_SEARCH_URL}?{params}"
            )
            raw_entries = payload.get("docs")
            raw_entry_count = len(raw_entries) if isinstance(raw_entries, list) else 0
            total_works, works = _normalize_series_works_page(
                payload,
                target_series_key=target_series_key,
                target_display_name=display_name,
                fallback_author=effective_author,
            )
            ttl = POSITIVE_TTL_SECONDS if works else MISS_TTL_SECONDS
            await asyncio.to_thread(
                _write_cache_entry,
                cache_key=cache_key,
                ol_author_id="",
                ol_author_name=effective_author,
                resolution_source="series_search",
                total_works=total_works,
                payload={"works": works, "raw_count": raw_entry_count},
                ttl_seconds=ttl,
            )

        missing_volumes: list[str] = list(local_state.get("missing_volumes") or [])
        annotated = _annotate_series_works(
            works,
            fallback_author=effective_author,
            local_state=local_state,
            missing_volumes=missing_volumes,
        )
        next_offset_candidate = bounded_offset + raw_entry_count
        has_more = raw_entry_count > 0 and next_offset_candidate < total_works
        unread_count = sum(1 for item in annotated if item["local_status"] == "unread")

        return {
            "status": "ok" if annotated else "not_found",
            "series": display_name,
            "canonical_key": target_series_key,
            "author": effective_author,
            "missing_volumes": missing_volumes,
            "total_works": total_works,
            "offset": bounded_offset,
            "limit": bounded_limit,
            "has_more": has_more,
            "next_offset": next_offset_candidate if has_more else None,
            "cached": page_cached,
            "unread_count": unread_count,
            "works": annotated,
        }

    if client is None:
        async with metadata_client() as owned_client:
            return await _run_with_client(owned_client)
    return await _run_with_client(client)


def _ensure_author_backlist_source(con) -> int:
    existing = con.execute(
        "SELECT id FROM sources WHERE url=? OR kind=? ORDER BY id LIMIT 1",
        (AUTHOR_BACKLIST_SOURCE_URL, AUTHOR_BACKLIST_SOURCE_KIND),
    ).fetchone()
    if existing:
        return int(existing["id"])
    cursor = con.execute(
        "INSERT INTO sources(name, url, kind, enabled, is_default, weight, lifecycle, filters) "
        "VALUES(?, ?, ?, 0, 0, 1.0, 'one_time', '{}')",
        (
            AUTHOR_BACKLIST_SOURCE_NAME,
            AUTHOR_BACKLIST_SOURCE_URL,
            AUTHOR_BACKLIST_SOURCE_KIND,
        ),
    )
    return int(cursor.lastrowid)


def _backfill_candidate_metadata(
    con: sqlite3.Connection,
    cand_id: int,
    *,
    release_date: str | None,
    date_kind: str,
    source_url: str,
    isbn13: str,
    isbn10: str,
) -> None:
    con.execute(
        "UPDATE candidates SET "
        "release_date=CASE WHEN (release_date IS NULL OR trim(release_date)='') AND ? IS NOT NULL THEN ? ELSE release_date END, "
        "date_kind=CASE WHEN (date_kind IS NULL OR date_kind='' OR date_kind='unknown') AND ?!='unknown' THEN ? ELSE date_kind END, "
        "source_url=CASE WHEN trim(source_url)='' AND ?!='' THEN ? ELSE source_url END, "
        "isbn13=CASE WHEN trim(COALESCE(isbn13, ''))='' AND ?!='' THEN ? ELSE isbn13 END, "
        "isbn10=CASE WHEN trim(COALESCE(isbn10, ''))='' AND ?!='' THEN ? ELSE isbn10 END, "
        "updated_at=CURRENT_TIMESTAMP WHERE id=?",
        (
            release_date,
            release_date,
            date_kind,
            date_kind,
            source_url,
            source_url,
            isbn13,
            isbn13,
            isbn10,
            isbn10,
            cand_id,
        ),
    )


def _format_candidate_series_tag(
    series_name: str | None, series_volume: str | None
) -> str:
    clean_name = format_series_name(series_name)
    if not clean_name:
        return ""
    clean_vol = str(series_volume or "").strip()
    if clean_vol:
        return f"series:{clean_name} #{clean_vol}"
    return f"series:{clean_name}"


def _backfill_candidate_series_tag(
    con: sqlite3.Connection,
    cand_id: int,
    series_tag: str,
) -> None:
    if not series_tag:
        return
    existing = con.execute(
        "SELECT title, genres FROM candidates WHERE id=?",
        (cand_id,),
    ).fetchone()
    if existing is None:
        return
    try:
        raw_genres = json.loads(str(existing["genres"] or "[]"))
    except ValueError:
        raw_genres = []
    genres_list = (
        [str(item) for item in raw_genres if isinstance(item, str)]
        if isinstance(raw_genres, list)
        else []
    )
    if derive_series_metadata(existing["title"], genres_list).series_name:
        return
    if series_tag not in genres_list:
        genres_list.append(series_tag)
        con.execute(
            "UPDATE candidates SET genres=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (json.dumps(genres_list, ensure_ascii=False), cand_id),
        )


def shortlist_author_backlist_work(
    *,
    title: str,
    author: str,
    work_id: str | None = None,
    first_publication_year: int | None = None,
    isbn: str | None = None,
    series_name: str | None = None,
    series_volume: str | None = None,
) -> tuple[int, bool]:
    """Find or create the candidate for a backlist work, without creating duplicates.

    Returns ``(candidate_id, already_shortlisted)``. When it is not already
    shortlisted the caller applies the ordinary ``save`` decision.
    """
    cleaned_title = " ".join(str(title or "").split()).strip()[:500]
    cleaned_author = " ".join(str(author or "").split()).strip()[:300]
    if not cleaned_title or not cleaned_author:
        raise ValueError("Book title and author are required.")

    cleaned_work_id = normalize_ol_work_id(work_id) if work_id else ""
    isbn13, isbn10 = isbn_parts(isbn)
    pub_year: int | None = None
    if isinstance(first_publication_year, int) and not isinstance(first_publication_year, bool):
        if 1400 <= first_publication_year <= _utc_now().year + 5:
            pub_year = first_publication_year

    probe = {
        "title": cleaned_title,
        "author": cleaned_author,
        "openlibrary_work_id": cleaned_work_id,
        "isbn": isbn13 or isbn10,
        "isbn13": isbn13,
        "isbn10": isbn10,
    }
    release_date = f"{pub_year:04d}-01-01" if pub_year is not None else None
    date_kind = "publication" if pub_year is not None else "unknown"
    source_url = (
        f"https://openlibrary.org{cleaned_work_id}" if cleaned_work_id else ""
    )
    series_tag = _format_candidate_series_tag(series_name, series_volume)

    with transaction() as con:
        enriched_reads = _load_projected_reads(con)
        read_index = ReadIdentityIndex.from_reads(enriched_reads)
        if read_index.matches(probe):
            raise OpenLibraryBacklistConflictError(
                "This book is already in your Reading History."
            )

        quality_projection = _quality_identity_projection(con)
        existing_candidates = [
            _projected_verified_identity_row(dict(item))
            for item in con.execute(
                "SELECT c.id, c.title, c.author, c.status, c.isbn13, c.isbn10, "
                f"c.release_date, c.date_kind, c.source_url, {quality_projection} "
                "FROM candidates c "
                "LEFT JOIN candidate_quality q ON q.candidate_id = c.id "
                "WHERE LOWER(TRIM(COALESCE(q.quality_status, ''))) NOT IN ('rejected', 'quarantine') "
                "ORDER BY CASE WHEN c.status IN ('saved', 'imported') THEN 0 "
                "WHEN c.status = 'recommended' THEN 1 ELSE 2 END, c.id ASC"
            ).fetchall()
        ]
        cand_index = ReadIdentityIndex.from_reads(existing_candidates, retain_rows=True)
        matched_rows = cand_index.matching_rows(probe)
        matched_candidate = (
            matched_rows[0]
            if matched_rows and isinstance(matched_rows[0], Mapping)
            else None
        )

        if matched_candidate is not None:
            cand_id = int(matched_candidate["id"])
            current_status = str(matched_candidate.get("status") or "")
            if cleaned_work_id:
                con.execute(
                    """INSERT INTO candidate_quality(
                        candidate_id, quality_status, flags_json, openlibrary_work_id,
                        metadata_provider, metadata_provider_id
                    ) VALUES(?, 'accepted', '[]', ?, 'openlibrary', ?)
                    ON CONFLICT(candidate_id) DO UPDATE SET
                        openlibrary_work_id=CASE
                            WHEN candidate_quality.openlibrary_work_id='' THEN excluded.openlibrary_work_id
                            ELSE candidate_quality.openlibrary_work_id
                        END,
                        updated_at=CURRENT_TIMESTAMP""",
                    (cand_id, cleaned_work_id, cleaned_work_id),
                )
            _backfill_candidate_metadata(
                con,
                cand_id,
                release_date=release_date,
                date_kind=date_kind,
                source_url=source_url,
                isbn13=isbn13,
                isbn10=isbn10,
            )
            _backfill_candidate_series_tag(con, cand_id, series_tag)
            return (cand_id, current_status in ("saved", "imported"))

        source_id = _ensure_author_backlist_source(con)
        key = normalize_key(cleaned_title, cleaned_author)
        colliding_row = con.execute(
            "SELECT id, status FROM candidates WHERE normalized_key = ?",
            (key,),
        ).fetchone()
        if colliding_row is not None:
            cand_id = int(colliding_row["id"])
            current_status = str(colliding_row["status"] or "")
            _backfill_candidate_metadata(
                con,
                cand_id,
                release_date=release_date,
                date_kind=date_kind,
                source_url=source_url,
                isbn13=isbn13,
                isbn10=isbn10,
            )
            _backfill_candidate_series_tag(con, cand_id, series_tag)
            upsert_candidate_source(con, cand_id, source_id, source_url)
            con.execute(
                """INSERT INTO candidate_quality(
                    candidate_id, quality_status, flags_json, openlibrary_work_id,
                    metadata_provider, metadata_provider_id
                ) VALUES(?, 'accepted', '[]', ?, ?, ?)
                ON CONFLICT(candidate_id) DO UPDATE SET
                    quality_status='accepted',
                    flags_json='[]',
                    openlibrary_work_id=CASE
                        WHEN trim(COALESCE(candidate_quality.openlibrary_work_id, ''))='' AND excluded.openlibrary_work_id!=''
                        THEN excluded.openlibrary_work_id
                        ELSE candidate_quality.openlibrary_work_id
                    END,
                    metadata_provider=CASE
                        WHEN trim(COALESCE(candidate_quality.metadata_provider, ''))='' AND excluded.metadata_provider!=''
                        THEN excluded.metadata_provider
                        ELSE candidate_quality.metadata_provider
                    END,
                    metadata_provider_id=CASE
                        WHEN trim(COALESCE(candidate_quality.metadata_provider_id, ''))='' AND excluded.metadata_provider_id!=''
                        THEN excluded.metadata_provider_id
                        ELSE candidate_quality.metadata_provider_id
                    END,
                    updated_at=CURRENT_TIMESTAMP""",
                (
                    cand_id,
                    cleaned_work_id,
                    "openlibrary" if cleaned_work_id else "",
                    cleaned_work_id,
                ),
            )
            return (cand_id, current_status in ("saved", "imported"))

        initial_genres = (
            json.dumps([series_tag], ensure_ascii=False)
            if series_tag and not derive_series_metadata(cleaned_title).series_name
            else "[]"
        )
        cursor = con.execute(
            """INSERT INTO candidates(
                title, author, description, cover_url, source_url, source_id,
                release_date, date_kind, genres, score, explanation, status, normalized_key,
                isbn13, isbn10
            ) VALUES(?, ?, '', '', ?, ?, ?, ?, ?, 0, '[]', 'new', ?, ?, ?)""",
            (
                cleaned_title,
                cleaned_author,
                source_url,
                source_id,
                release_date,
                date_kind,
                initial_genres,
                key,
                isbn13,
                isbn10,
            ),
        )
        cand_id = int(cursor.lastrowid)
        upsert_candidate_source(con, cand_id, source_id, source_url)
        con.execute(
            """INSERT OR REPLACE INTO candidate_quality(
                candidate_id, quality_status, flags_json, openlibrary_work_id,
                metadata_provider, metadata_provider_id
            ) VALUES(?, 'accepted', '[]', ?, ?, ?)""",
            (
                cand_id,
                cleaned_work_id,
                "openlibrary" if cleaned_work_id else "",
                cleaned_work_id,
            ),
        )
        return (cand_id, False)
