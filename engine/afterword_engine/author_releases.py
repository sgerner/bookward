"""New books by authors the reader has already read, followed, or started a series by.

Other sources list whatever is popular. This one starts from the reader's own
history and explicit follows: verified Open Library works identify the exact
authors, cached Open Library author lookups resolve unread or unverified follows
and started-series authors, and batched searches find their recent and upcoming books.
"""

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import json
import re
from typing import Any
from urllib.parse import urlencode

from .catalog_guards import catalog_language_codes
from .database import (
    connect,
    followed_authors_list,
    muted_author_keys,
    muted_series_list,
    normalize_muted_author_entry,
    rows,
    transaction,
)
from .identity import (
    StartedSeriesIndex,
    _folded_author_match_key,
    book_author_identity_keys,
    book_canonical_author_key,
    book_row_author_identity_keys_readonly,
    folded_author_matches,
)
from .isbn import canonical_isbn

AUTHOR_RELEASES_URL = "https://openlibrary.org/authors?new=from-your-reading"
AUTHOR_RELEASES_NAME = "Open Library · New books by authors you've read"
# New books by authors averaging below this did no better than the general pool.
MIN_AUTHOR_AVERAGE = 2.5
FOLLOWED_AUTHOR_PRIORITY = 5.0
STARTED_SERIES_PRIORITY = 3.5
RECENT_DAYS = 180
WORKS_PER_REQUEST = 100
AUTHORS_PER_REQUEST = 60
RESULTS_PER_REQUEST = 200
MAX_PAGES = 5
MAX_UNCACHED_AUTHOR_LOOKUPS = 25
MAX_SEED_VERIFIED_WORK_IDS = 40
POSITIVE_CACHE_TTL_SECONDS = 48 * 3600
MISS_CACHE_TTL_SECONDS = 6 * 3600
MAX_CACHE_ENTRIES = 512
_OL_AUTHOR_ID_RE = re.compile(r"OL\d+A")
_OL_WORK_ID_RE = re.compile(r"/works/OL\d+W")
_FIELDS = (
    "key,title,author_key,author_name,first_publish_year,language,cover_i,isbn,subject"
)


@dataclass(frozen=True, slots=True)
class AuthorReleaseSeed:
    """Explicitly followed or active started-series author seed for release scans."""

    canonical_key: str
    display_name: str
    match_keys: frozenset[str]
    verified_work_ids: tuple[str, ...] = ()
    is_followed: bool = False
    is_started_series: bool = False


@dataclass(frozen=True, slots=True)
class ReleaseScanSeeds:
    """Merged release-scan inputs loaded from reads, follows, series, and mutes."""

    rated_works: dict[str, list[tuple[tuple[str, str], float]]]
    author_seeds: tuple[AuthorReleaseSeed, ...]
    muted_author_keys: frozenset[str]
    has_unverified_rated_reads: bool = False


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


def _normalize_ol_author_id(value: object) -> str:
    if not isinstance(value, str):
        return ""
    cleaned = value.strip()
    if cleaned.startswith("/authors/"):
        cleaned = cleaned[len("/authors/") :]
    cleaned = cleaned.strip("/")
    return cleaned if _OL_AUTHOR_ID_RE.fullmatch(cleaned) else ""


def _normalize_ol_work_id(value: object) -> str:
    if not isinstance(value, str):
        return ""
    cleaned = value.strip()
    if cleaned.startswith("OL") and cleaned.endswith("W"):
        cleaned = f"/works/{cleaned}"
    return cleaned if _OL_WORK_ID_RE.fullmatch(cleaned) else ""


def _build_author_match_context(
    raw_author: str, raw_key: str = ""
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


def _name_matches_author(
    candidate_name: object,
    target_display_name: str,
    match_keys: Collection[str],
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


def _author_name_is_muted(name: object, muted_keys: Collection[str]) -> bool:
    if not muted_keys:
        return False
    name_str = str(name or "").strip()
    if not name_str:
        return False
    for key in book_author_identity_keys(name_str):
        folded = _folded_author_match_key(key) or key
        if key in muted_keys or folded in muted_keys:
            return True
    folded_raw = _folded_author_match_key(name_str)
    return bool(folded_raw and folded_raw in muted_keys)


def _read_all_authors_muted(read: Mapping[str, Any], muted_keys: Collection[str]) -> bool:
    if not muted_keys:
        return False
    keys = book_row_author_identity_keys_readonly(read)
    if not keys:
        return False
    return all((_folded_author_match_key(key) or key) in muted_keys for key in keys)


def _read_author_resolution_cache(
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


def _write_author_resolution_cache(
    *,
    cache_key: str,
    ol_author_id: str,
    ol_author_name: str,
    resolution_source: str,
    ttl_seconds: float,
    now: datetime | None = None,
    max_entries: int = MAX_CACHE_ENTRIES,
) -> None:
    if ttl_seconds <= 0:
        return
    current_time = now or _utc_now()
    fetched_at = _format_timestamp(current_time)
    expires_at = _format_timestamp(current_time + timedelta(seconds=ttl_seconds))
    payload_json = json.dumps({"found": bool(ol_author_id)}, ensure_ascii=False)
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
                0,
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


def _english_isbns(document: dict[str, Any]) -> list[str]:
    isbns = [canonical_isbn(value) for value in document.get("isbn") or []]
    return [isbn for isbn in isbns if isbn and re.match(r"978[01]|9798", isbn)]


async def _search(
    fetch: Callable[[str], Awaitable[Any]], query: str, fields: str, limit: int, page: int = 1
) -> dict[str, Any]:
    parameters = {"q": query, "fields": fields, "limit": limit, "page": page}
    # A failed page must fail the scan: a short list would drop the missing books.
    payload = (await fetch(f"/search.json?{urlencode(parameters)}")).json()
    if not isinstance(payload, dict) or not isinstance(payload.get("docs"), list):
        raise ValueError("Open Library search returned an unexpected response")
    if page == 1 and not payload["docs"] and int(payload.get("numFound") or 0) > 0:
        raise ValueError("Open Library search omitted the results it counted")
    return payload


async def _resolve_seed_via_verified_works(
    fetch: Callable[[str], Awaitable[Any]],
    verified_work_ids: Sequence[str],
    display_name: str,
    match_keys: Collection[str],
) -> tuple[str, str]:
    if not verified_work_ids:
        return ("", "")
    query = "key:(" + " OR ".join(f'"{wid}"' for wid in verified_work_ids) + ")"
    payload = await _search(
        fetch, query, "key,author_key,author_name", len(verified_work_ids)
    )
    counts: Counter[str] = Counter()
    names_by_id: dict[str, str] = {}
    for doc in payload["docs"]:
        if not isinstance(doc, dict):
            continue
        author_keys = doc.get("author_key") or []
        author_names = doc.get("author_name") or []
        if not isinstance(author_keys, list) or not isinstance(author_names, list):
            continue
        for raw_id, raw_name in zip(author_keys, author_names):
            ol_id = _normalize_ol_author_id(raw_id)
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


async def _resolve_seed_via_author_search(
    fetch: Callable[[str], Awaitable[Any]],
    display_name: str,
    match_keys: Collection[str],
) -> tuple[str, str]:
    params = urlencode({"q": display_name, "limit": 5})
    payload = (await fetch(f"/search/authors.json?{params}")).json()
    if not isinstance(payload, dict) or not isinstance(payload.get("docs"), list):
        raise ValueError("Open Library author search returned an unexpected response")

    target_folded = _folded_author_match_key(display_name) or display_name.casefold()
    candidates: list[tuple[int, int, str, str]] = []
    for doc in payload["docs"]:
        if not isinstance(doc, dict):
            continue
        ol_id = _normalize_ol_author_id(doc.get("key"))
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


_RATED_READS = (
    "r.rating > 0 AND r.rating <= 5 AND COALESCE(r.exclude_from_recommendations, 0) = 0"
)


def has_rated_reads() -> bool:
    return bool(rows(f"SELECT 1 FROM reads r WHERE {_RATED_READS} LIMIT 1"))


def load_rated_works() -> dict[str, list[tuple[tuple[str, str], float]]]:
    works: dict[str, list[tuple[tuple[str, str], float]]] = {}
    for read in rows(
        "SELECT r.author,COALESCE(r.additional_authors,'') AS additional_authors,"
        "r.rating,COALESCE(NULLIF(r.openlibrary_work_id,''),"
        "m.verified_work_id,'') AS work_id FROM reads r "
        "LEFT JOIN read_metadata m ON m.read_id=r.id "
        f"WHERE {_RATED_READS} ORDER BY r.id"
    ):
        if _OL_WORK_ID_RE.fullmatch(read["work_id"]):
            works.setdefault(read["work_id"], []).append(
                (
                    (str(read["author"] or ""), str(read["additional_authors"] or "")),
                    float(read["rating"]),
                )
            )
    return works


def _register_read_author_display_names(
    read: Mapping[str, Any], display_names: dict[str, str]
) -> None:
    raw_fields = [str(read.get("author") or "")]
    additional = str(read.get("additional_authors") or "")
    if additional:
        raw_fields.extend(part.strip() for part in additional.split(",") if part.strip())
    for raw in raw_fields:
        entry = normalize_muted_author_entry(raw)
        if not entry:
            continue
        display_names.setdefault(entry["key"], entry["name"])
        for candidate_key in book_author_identity_keys(raw):
            folded = _folded_author_match_key(candidate_key) or candidate_key
            if folded:
                display_names.setdefault(folded, entry["name"])


def load_release_scan_seeds() -> ReleaseScanSeeds:
    """Load rated works, explicitly followed authors, and active started-series authors."""
    with connect() as con:
        muted_keys = muted_author_keys(connection=con)
        muted_series = muted_series_list(connection=con)
        followed_entries = followed_authors_list(connection=con)
        read_rows = [
            dict(item)
            for item in con.execute(
                "SELECT r.id, r.title, r.author, "
                "COALESCE(r.additional_authors, '') AS additional_authors, "
                "r.rating, "
                "COALESCE(r.exclude_from_recommendations, 0) AS exclude_from_recommendations, "
                "COALESCE(NULLIF(r.openlibrary_work_id, ''), m.verified_work_id, '') AS work_id, "
                "COALESCE(m.genres, '[]') AS genres "
                "FROM reads r "
                "LEFT JOIN read_metadata m ON m.read_id = r.id "
                "WHERE COALESCE(r.exclude_from_recommendations, 0) = 0 "
                "ORDER BY r.id"
            ).fetchall()
        ]

    rated_works: dict[str, list[tuple[tuple[str, str], float]]] = {}
    has_unverified_rated_reads = False
    read_display_names: dict[str, str] = {}
    work_ids_by_author_key: dict[str, list[str]] = {}

    for read in read_rows:
        _register_read_author_display_names(read, read_display_names)
        work_id = _normalize_ol_work_id(read.get("work_id"))
        if work_id:
            for key in book_row_author_identity_keys_readonly(read):
                folded = _folded_author_match_key(key) or key
                if folded:
                    bucket = work_ids_by_author_key.setdefault(folded, [])
                    if work_id not in bucket and len(bucket) < MAX_SEED_VERIFIED_WORK_IDS:
                        bucket.append(work_id)

        raw_rating = read.get("rating")
        if raw_rating is None:
            continue
        rating = float(raw_rating)
        if not (0 < rating <= 5):
            continue
        if _read_all_authors_muted(read, muted_keys):
            continue
        if work_id:
            rated_works.setdefault(work_id, []).append(
                (
                    (str(read["author"] or ""), str(read["additional_authors"] or "")),
                    rating,
                )
            )
        else:
            has_unverified_rated_reads = True

    merged_seeds: dict[str, dict[str, Any]] = {}

    def _add_seed(
        raw_name: str,
        raw_key: str,
        *,
        is_followed: bool = False,
        is_started_series: bool = False,
    ) -> None:
        canonical_key, display_name, match_keys = _build_author_match_context(
            raw_name, raw_key
        )
        if not canonical_key or not match_keys:
            return
        if canonical_key in muted_keys or any(key in muted_keys for key in match_keys):
            return
        verified_work_ids: list[str] = []
        seen_wids: set[str] = set()
        for key in sorted(match_keys):
            for wid in work_ids_by_author_key.get(key, ()):
                if wid not in seen_wids:
                    seen_wids.add(wid)
                    verified_work_ids.append(wid)
                    if len(verified_work_ids) >= MAX_SEED_VERIFIED_WORK_IDS:
                        break
            if len(verified_work_ids) >= MAX_SEED_VERIFIED_WORK_IDS:
                break

        existing = merged_seeds.get(canonical_key)
        if existing is None:
            merged_seeds[canonical_key] = {
                "canonical_key": canonical_key,
                "display_name": display_name,
                "match_keys": set(match_keys),
                "verified_work_ids": verified_work_ids,
                "is_followed": is_followed,
                "is_started_series": is_started_series,
            }
        else:
            existing["match_keys"].update(match_keys)
            existing["is_followed"] = existing["is_followed"] or is_followed
            existing["is_started_series"] = (
                existing["is_started_series"] or is_started_series
            )
            if is_followed and display_name:
                existing["display_name"] = display_name
            for wid in verified_work_ids:
                if (
                    wid not in existing["verified_work_ids"]
                    and len(existing["verified_work_ids"]) < MAX_SEED_VERIFIED_WORK_IDS
                ):
                    existing["verified_work_ids"].append(wid)

    for entry in followed_entries:
        _add_seed(
            str(entry.get("name") or ""),
            str(entry.get("key") or ""),
            is_followed=True,
        )

    started_series = StartedSeriesIndex.from_reads(read_rows, muted_series=muted_series)
    for series_entry in started_series.entries.values():
        for raw_author_key in sorted(series_entry.author_keys):
            folded = _folded_author_match_key(raw_author_key) or raw_author_key
            display = read_display_names.get(folded) or read_display_names.get(
                raw_author_key, raw_author_key
            )
            _add_seed(display, folded, is_started_series=True)

    ordered_seeds = tuple(
        AuthorReleaseSeed(
            canonical_key=item["canonical_key"],
            display_name=item["display_name"],
            match_keys=frozenset(item["match_keys"]),
            verified_work_ids=tuple(item["verified_work_ids"]),
            is_followed=bool(item["is_followed"]),
            is_started_series=bool(item["is_started_series"]),
        )
        for item in sorted(
            merged_seeds.values(),
            key=lambda seed: (not seed["is_followed"], seed["canonical_key"]),
        )
    )
    return ReleaseScanSeeds(
        rated_works=rated_works,
        author_seeds=ordered_seeds,
        muted_author_keys=muted_keys,
        has_unverified_rated_reads=has_unverified_rated_reads,
    )


async def collect_author_releases(
    fetch: Callable[[str], Awaitable[Any]],
    works: Mapping[str, Sequence[tuple[str | tuple[str, ...], float]]],
    *,
    author_seeds: Sequence[AuthorReleaseSeed] = (),
    muted_authors: Collection[str] = (),
    max_uncached_lookups: int = MAX_UNCACHED_AUTHOR_LOOKUPS,
    read_cache: Callable[[str], dict[str, Any] | None] | None = None,
    write_cache: Callable[..., None] | None = None,
) -> list[dict[str, Any]]:
    """Return Open Library documents, followed and best-rated authors first."""
    ratings: dict[str, list[float]] = {}
    resolved_from_works: Counter[tuple[str, str]] = Counter()
    work_ids = list(works)
    matched_a_read = False
    for start in range(0, len(work_ids), WORKS_PER_REQUEST):
        batch = work_ids[start : start + WORKS_PER_REQUEST]
        query = "key:(" + " OR ".join(f'"{work_id}"' for work_id in batch) + ")"
        payload = await _search(fetch, query, "key,author_key,author_name", len(batch))
        for document in payload["docs"]:
            matched_a_read = matched_a_read or document.get("key") in works
            for author_key, name in zip(
                document.get("author_key") or [], document.get("author_name") or []
            ):
                if _author_name_is_muted(name, muted_authors):
                    continue
                ol_id = _normalize_ol_author_id(author_key)
                for read_author, rating in works.get(document.get("key"), ()):
                    # Skip translators and narrators the read does not credit.
                    if folded_author_matches(read_author, name):
                        ratings.setdefault(author_key, []).append(rating)
                        if ol_id and isinstance(name, str) and name.strip():
                            resolved_from_works[(ol_id, name.strip())] += 1
    # An outage can answer with nothing, which must not read as "no authors".
    if works and not matched_a_read:
        raise ValueError("Open Library search found none of the rated books")

    followed_ol_ids: set[str] = set()
    started_series_ol_ids: set[str] = set()

    if author_seeds:
        cache_reader = read_cache or _read_author_resolution_cache
        cache_writer = write_cache or _write_author_resolution_cache
        uncached_lookups = 0
        queried_work_ids = set(work_ids)

        for seed in author_seeds:
            if seed.canonical_key in muted_authors or any(
                key in muted_authors for key in seed.match_keys
            ):
                continue

            matched_counts: Counter[str] = Counter()
            for (ol_id, ol_name), count in resolved_from_works.items():
                if _name_matches_author(ol_name, seed.display_name, seed.match_keys):
                    matched_counts[ol_id] += count

            ol_author_id = ""
            if matched_counts:
                ol_author_id = sorted(
                    matched_counts.items(), key=lambda pair: (-pair[1], pair[0])
                )[0][0]
            else:
                cache_key = f"resolve:{seed.canonical_key}"
                cached = await asyncio.to_thread(cache_reader, cache_key)
                if cached is not None:
                    ol_author_id = _normalize_ol_author_id(cached.get("ol_author_id"))
                elif uncached_lookups < max_uncached_lookups:
                    uncached_lookups += 1
                    unqueried_work_ids = [
                        wid for wid in seed.verified_work_ids if wid not in queried_work_ids
                    ]
                    ol_author_name = ""
                    resolution_source = ""
                    if unqueried_work_ids:
                        ol_author_id, ol_author_name = await _resolve_seed_via_verified_works(
                            fetch,
                            unqueried_work_ids,
                            seed.display_name,
                            seed.match_keys,
                        )
                        if ol_author_id:
                            resolution_source = "verified_work"
                    if not ol_author_id:
                        ol_author_id, ol_author_name = await _resolve_seed_via_author_search(
                            fetch,
                            seed.display_name,
                            seed.match_keys,
                        )
                        if ol_author_id:
                            resolution_source = "author_search"
                    ttl = (
                        POSITIVE_CACHE_TTL_SECONDS
                        if ol_author_id
                        else MISS_CACHE_TTL_SECONDS
                    )
                    await asyncio.to_thread(
                        cache_writer,
                        cache_key=cache_key,
                        ol_author_id=ol_author_id,
                        ol_author_name=ol_author_name,
                        resolution_source=resolution_source,
                        ttl_seconds=ttl,
                    )

            if ol_author_id:
                if seed.is_followed:
                    followed_ol_ids.add(ol_author_id)
                if seed.is_started_series:
                    started_series_ol_ids.add(ol_author_id)

    priorities: dict[str, float] = {}
    for author_key, values in ratings.items():
        if not _OL_AUTHOR_ID_RE.fullmatch(author_key):
            continue
        average = sum(values) / len(values)
        if (
            average >= MIN_AUTHOR_AVERAGE
            or author_key in followed_ol_ids
            or author_key in started_series_ol_ids
        ):
            priorities[author_key] = average
    for author_key in started_series_ol_ids:
        priorities[author_key] = max(
            priorities.get(author_key, 0.0), STARTED_SERIES_PRIORITY
        )
    for author_key in followed_ol_ids:
        priorities[author_key] = max(
            priorities.get(author_key, 0.0), FOLLOWED_AUTHOR_PRIORITY
        )

    now = datetime.now(UTC)
    # The catalog dates books by year only. Older years are mostly misdated reprints.
    first_year = (now - timedelta(days=RECENT_DAYS)).year
    found: dict[str, dict[str, Any]] = {}
    author_keys = sorted(priorities)
    for start in range(0, len(author_keys), AUTHORS_PER_REQUEST):
        batch = author_keys[start : start + AUTHORS_PER_REQUEST]
        query = (
            f"author_key:({' OR '.join(batch)}) "
            f"AND first_publish_year:[{first_year} TO {now.year + 1}]"
        )
        for page in range(1, MAX_PAGES + 1):
            payload = await _search(fetch, query, _FIELDS, RESULTS_PER_REQUEST, page)
            found.update({str(document.get("key")): document for document in payload["docs"]})
            if page * RESULTS_PER_REQUEST >= int(payload.get("numFound") or 0):
                break

    if found and not any(str(doc.get("title") or "").strip() for doc in found.values()):
        raise ValueError("Open Library search returned no readable books")

    releases = []
    for document in found.values():
        isbns = _english_isbns(document)
        languages = catalog_language_codes(document.get("language"))
        # Fall back to English-group ISBNs only when language metadata is absent.
        if "en" in languages or (not languages and isbns):
            priority = max(
                priorities.get(key, 0.0) for key in document.get("author_key") or [""]
            )
            releases.append((priority, {**document, "isbn": isbns}))
    releases.sort(key=lambda release: (-release[0], str(release[1].get("key"))))
    return [document for _, document in releases]
