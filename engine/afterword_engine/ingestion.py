import asyncio
import contextvars
import csv
import hashlib
import html
import inspect
import io
import ipaddress
import itertools
import json
import math
import re
import sqlite3
import tempfile
import threading
import time
import unicodedata
import weakref
from collections import deque
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, contextmanager, nullcontext
from contextvars import ContextVar
from datetime import UTC, date, datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, NamedTuple
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse
import xml.etree.ElementTree as ET
import feedparser
import httpx
from bs4 import (
    BeautifulSoup,
    Comment,
    Declaration,
    Doctype,
    NavigableString,
    ProcessingInstruction,
    Tag,
)
from . import google_books_access
from .author_releases import (
    AUTHOR_RELEASES_NAME,
    AUTHOR_RELEASES_URL,
    collect_author_releases,
    load_release_scan_seeds,
)
from .catalog_ratings import attach_catalog_rating
from .book_awards import (
    _book_awards_table_exists,
    award_dedupe_key,
    create_book_award,
    parse_librarything_awards,
)
from .book_copies import (
    book_copies_table_exists,
    copy_dedupe_key,
    create_book_copy,
    list_book_copies,
)
from .book_format import (
    normalize_book_format,
    parse_csv_book_format,
    parse_csv_book_formats,
    parse_csv_owned_copy_count,
    parse_csv_owned_flag,
)
from .book_link_transfers import transfer_book_links_in_connection
from .bibliographic_import import (
    BIBTEX_SOURCE,
    RIS_SOURCE,
    try_load_bibliographic_rows,
)
from .book_loans import BookLoanTransferConflictError
from .call_numbers import (
    extract_openlibrary_ddc,
    extract_openlibrary_lcc,
    normalize_ddc,
    normalize_lcc,
    parse_csv_call_number,
    parse_csv_ddc,
    parse_csv_lcc,
)
from .custom_lists import CustomListNoteMergeConflictError
from .libby_timeline import (
    LIBBY_ACTIVITY_HEADERS,
    LIBBY_TIMELINE_SOURCE,
    is_libby_timeline_csv_headers,
    parse_libby_timeline_csv_rows,
    persist_imported_book_loans,
    try_parse_libby_timeline_json,
)
from .shelf_acquisition import (
    merge_verification,
    normalize_acquired_at,
    normalize_acquisition_source,
    normalize_copy_condition,
    normalize_inventory_status,
    normalize_last_verified_at,
    normalize_purchase_price,
    normalize_recommended_by,
    normalize_shelf_location,
    parse_csv_acquired_at,
    parse_csv_acquisition_source,
    parse_csv_copy_condition,
    parse_csv_inventory_status,
    parse_csv_last_verified_at,
    parse_csv_purchase_price,
    parse_csv_recommended_by,
    parse_csv_shelf_location,
)
from .catalog_guards import (
    catalog_derivative_subjects_conflict,
    catalog_language_allowed,
    catalog_title_allowed,
)
from .config import settings
from .mood_pace import (
    merge_moods,
    normalize_pace,
    parse_csv_moods,
    parse_csv_pace,
    parse_stored_moods,
    serialize_moods_for_storage,
)
from .personal_tags import normalize_personal_tags, parse_stored_personal_tags
from .publisher_metadata import (
    CSV_IMPRINT_HEADERS,
    CSV_PUBLISHER_HEADERS,
    normalize_imprint,
    normalize_publisher,
    parse_csv_imprint,
    parse_csv_publisher,
)
from .world_coverage import (
    normalize_country,
    normalize_original_language,
    parse_csv_country,
    parse_csv_original_language,
)
from . import covers as covers_module
from .covers import (
    METADATA_GENRE_LIMIT,
    METADATA_NORMALIZATION_VERSION,
    METADATA_SETTING_PERIOD_LIMIT,
    METADATA_SETTING_PLACE_LIMIT,
    _clean_metadata_text,
    _extract_openlibrary_author_refs,
    _publication_date,
    is_weak_cover_url,
    metadata_client,
    normalize_setting_facets,
    parse_page_count,
    resolve_book_metadata,
    resolve_openlibrary_work_metadata,
    safe_cover_url,
    user_safe_cover_url,
    validate_preview_url,
)
from . import source_fetch_state
from .database import (
    DEFAULT_SOURCE_URLS,
    GOODREADS_SHELF_NAMES,
    RestoreEpochError,
    _CANDIDATE_SOURCE_PRIORITY_ORDER,
    bind_request_restore_epoch,
    candidate_defer_return_sql,
    candidate_has_user_cover,
    candidate_on_shortlist_sql,
    candidate_without_user_links_sql,
    connect,
    database_lock,
    demote_orphaned_recommended_candidates,
    join_contributor_credits,
    merge_content_warnings_notes,
    normalize_audio_minutes,
    normalize_content_warnings_note,
    normalize_contributor_credit,
    normalize_key,
    persist_metadata_field_provenance,
    private_setting,
    purge_demo_reads,
    read_goodreads_rss_settings_generation,
    recompute_candidate_sources,
    sync_latest_completion_from_read,
    sync_read_from_completions,
    upsert_read_completion,
    restore_fence_bypassed,
    row,
    rows,
    transaction,
    upsert_candidate_source,
    verify_restore_fence,
)
from .identity import (
    AsymmetricIdentityLookup,
    BookRowIdentityMatcher,
    ReadIdentityIndex,
    WorkIdentityIndex,
    _isbn_match_keys,
    book_identity,
    book_identity_match_keys,
    book_openlibrary_work_id,
    book_row_author_identity_keys,
    book_row_identity_match_keys,
    candidate_quality_identity_projection,
    folded_author_cache_key,
    folded_author_matches,
    folded_catalog_title_identity_key,
    folded_title_matches,
    read_metadata_identity_hash,
)
from .tenancy import ProfileDeletedError, profile_database_path
from .http_bounds import (
    JSON_CONTENT_TYPES,
    SOURCE_CONTENT_TYPES,
    materialize_response,
    read_bounded_bytes_async,
    read_bounded_json_async,
    validate_response_headers,
)
from .isbn import canonical_isbn, isbn_parts, isbn_parts_from_source
from .read_dates import read_day, read_recency_key
from . import security as _security_module
from .security import (
    BLOCKED_HOSTS,
    pinned_stream_async,
    resolve_pinned_target_async,
    validate_public_url,
)

_DEFAULT_VALIDATE_PUBLIC_URL = validate_public_url
from .subjects import extract_series_subjects, normalize_subjects


IMPORT_WORKER_CONCURRENCY = 4
IMPORT_WORKER_MAX_QUEUE = 64
IMPORT_READ_UPSERT_BATCH_SIZE = 200
IMPORT_SHELF_UPSERT_BATCH_SIZE = 500
_IMPORT_WORKER_CANCELLED = "Import worker cancelled"


class ImportQueueFullError(RuntimeError):
    """Raised when the bounded import worker queue is full."""


class _ImportWorkerCancelledError(RuntimeError):
    pass


class _ImportWorkerQueueState:
    def __init__(self) -> None:
        self.active = 0
        self.waiters: deque[asyncio.Future[None]] = deque()


_IMPORT_WORKER_QUEUES: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop, _ImportWorkerQueueState
] = weakref.WeakKeyDictionary()
_PROFILE_IMPORT_LOCKS: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop, weakref.WeakValueDictionary[str, asyncio.Lock]
] = weakref.WeakKeyDictionary()
_HELD_PROFILE_IMPORTS: ContextVar[tuple[str, ...]] = ContextVar(
    "bookward_held_profile_imports", default=()
)
_IMPORT_THREAD_STATE = threading.local()
_IMPORT_EXECUTOR = ThreadPoolExecutor(
    max_workers=IMPORT_WORKER_CONCURRENCY, thread_name_prefix="bookward-import"
)
SOURCE_PARSE_WORKER_CONCURRENCY = 2
_SOURCE_PARSE_EXECUTOR = ThreadPoolExecutor(
    max_workers=SOURCE_PARSE_WORKER_CONCURRENCY,
    thread_name_prefix="bookward-source-parse",
)


def _check_fenced_restore_state(db_path: Path) -> None:
    lock = database_lock(db_path)
    if lock.is_deleted:
        raise ProfileDeletedError("Profile has been deleted")
    if restore_fence_bypassed():
        return
    if lock.is_restoring():
        raise RestoreEpochError("Profile database is restoring during import")
    verify_restore_fence(db_path, for_write=True)


def _check_import_worker_abort() -> None:
    if not getattr(_IMPORT_THREAD_STATE, "active", False):
        return
    db_path = getattr(_IMPORT_THREAD_STATE, "db_path", None)
    if db_path is not None:
        _check_fenced_restore_state(db_path)
    cancel_event = getattr(_IMPORT_THREAD_STATE, "cancel_event", None)
    if cancel_event is not None and cancel_event.is_set():
        raise _ImportWorkerCancelledError(_IMPORT_WORKER_CANCELLED)


def _import_worker_batch_yield() -> None:
    if getattr(_IMPORT_THREAD_STATE, "active", False):
        _check_import_worker_abort()
        time.sleep(0.0002)


def _sqlite_import_progress_yield() -> int:
    try:
        _check_import_worker_abort()
    except BaseException as exc:
        _IMPORT_THREAD_STATE.abort_error = exc
        return 1
    return 0


@contextmanager
def _cooperative_import_connection(con):
    if not getattr(_IMPORT_THREAD_STATE, "active", False):
        yield con
        return
    _IMPORT_THREAD_STATE.abort_error = None
    con.set_progress_handler(_sqlite_import_progress_yield, 800)
    try:
        yield con
        _check_import_worker_abort()
    except sqlite3.OperationalError as exc:
        abort_error = getattr(_IMPORT_THREAD_STATE, "abort_error", None)
        if abort_error is not None:
            _IMPORT_THREAD_STATE.abort_error = None
            raise abort_error from exc
        raise
    finally:
        con.set_progress_handler(None, 0)


def _run_import_worker_thread(func, args, kwargs, cancel_event, db_path: Path):
    _IMPORT_THREAD_STATE.active = True
    _IMPORT_THREAD_STATE.cancel_event = cancel_event
    _IMPORT_THREAD_STATE.db_path = db_path
    _IMPORT_THREAD_STATE.abort_error = None
    try:
        _check_import_worker_abort()
        return func(*args, **kwargs)
    finally:
        _IMPORT_THREAD_STATE.active = False
        _IMPORT_THREAD_STATE.cancel_event = None
        _IMPORT_THREAD_STATE.db_path = None
        _IMPORT_THREAD_STATE.abort_error = None


def _release_import_worker_slot(state: _ImportWorkerQueueState) -> None:
    while state.waiters:
        waiter = state.waiters.popleft()
        if not waiter.done():
            waiter.set_result(None)
            return
    state.active = max(0, state.active - 1)


@asynccontextmanager
async def _import_worker_slot():
    loop = asyncio.get_running_loop()
    state = _IMPORT_WORKER_QUEUES.get(loop)
    if state is None:
        state = _ImportWorkerQueueState()
        _IMPORT_WORKER_QUEUES[loop] = state
    while state.waiters and state.waiters[0].done():
        state.waiters.popleft()
    concurrency = max(1, int(IMPORT_WORKER_CONCURRENCY))
    max_queue = max(0, int(IMPORT_WORKER_MAX_QUEUE))
    if state.active < concurrency and not state.waiters:
        state.active += 1
    else:
        queued = sum(not waiter.done() for waiter in state.waiters)
        if queued >= max_queue:
            raise ImportQueueFullError("Import worker queue is full; try again shortly.")
        waiter: asyncio.Future[None] = loop.create_future()
        state.waiters.append(waiter)
        try:
            await waiter
        except BaseException:
            if waiter.done() and not waiter.cancelled():
                _release_import_worker_slot(state)
            else:
                try:
                    state.waiters.remove(waiter)
                except ValueError:
                    pass
            raise
    try:
        yield
    finally:
        _release_import_worker_slot(state)


async def run_in_import_worker(func, /, *args, **kwargs):
    """Run synchronous import parsing and persistence off the event loop."""
    db_path = Path(profile_database_path())
    with bind_request_restore_epoch(db_path):
        _check_fenced_restore_state(db_path)
        async with _import_worker_slot():
            _check_fenced_restore_state(db_path)
            cancel_event = threading.Event()
            context = contextvars.copy_context()
            loop = asyncio.get_running_loop()
            future = loop.run_in_executor(
                _IMPORT_EXECUTOR,
                context.run,
                _run_import_worker_thread,
                func,
                args,
                kwargs,
                cancel_event,
                db_path,
            )
            try:
                return await asyncio.shield(future)
            except asyncio.CancelledError:
                cancel_event.set()
                while not future.done():
                    try:
                        await asyncio.shield(future)
                    except asyncio.CancelledError:
                        continue
                    except Exception:
                        break
                if future.done() and not future.cancelled():
                    future.exception()
                raise


async def _run_in_source_parse_worker(func, /, *args, **kwargs):
    """Run synchronous source XML, JSON, and HTML parsing off the event loop."""
    context = contextvars.copy_context()
    loop = asyncio.get_running_loop()

    def _call():
        return func(*args, **kwargs)

    future = loop.run_in_executor(_SOURCE_PARSE_EXECUTOR, context.run, _call)
    future.add_done_callback(
        lambda done_future: (
            None if done_future.cancelled() else done_future.exception()
        )
    )
    return await future


async def gather_draining_on_cancel(*coros, return_exceptions: bool = False):
    if not coros:
        return []
    tasks = [asyncio.ensure_future(coro) for coro in coros]
    try:
        results = await asyncio.gather(*tasks, return_exceptions=True)
    except asyncio.CancelledError:
        for task in tasks:
            if not task.done():
                task.cancel()
        while any(not task.done() for task in tasks):
            try:
                await asyncio.shield(asyncio.gather(*tasks, return_exceptions=True))
            except asyncio.CancelledError:
                continue
        for task in tasks:
            if task.done() and not task.cancelled():
                task.exception()
        raise
    if return_exceptions:
        return results
    for result in results:
        if isinstance(
            result,
            (RestoreEpochError, ProfileDeletedError, ImportQueueFullError, asyncio.CancelledError),
        ):
            raise result
    first_error = next(
        (result for result in results if isinstance(result, BaseException)), None
    )
    if first_error is not None:
        raise first_error
    return results


@asynccontextmanager
async def serialize_profile_import(path: str | Path | None = None):
    loop = asyncio.get_running_loop()
    locks = _PROFILE_IMPORT_LOCKS.get(loop)
    if locks is None:
        locks = weakref.WeakValueDictionary()
        _PROFILE_IMPORT_LOCKS[loop] = locks
    key = str(Path(path) if path is not None else profile_database_path())
    held = _HELD_PROFILE_IMPORTS.get()
    if key in held:
        yield
        return
    lock = locks.get(key)
    if lock is None:
        lock = asyncio.Lock()
        locks[key] = lock
    async with lock:
        token = _HELD_PROFILE_IMPORTS.set((*held, key))
        try:
            yield
        finally:
            _HELD_PROFILE_IMPORTS.reset(token)

GOODREADS_TIP_RE = re.compile(
    r'''new\s+Tip\(\$\('(?P<id>bookCover[^']+)'\),\s*"(?P<body>(?:\\.|[^"\\])*)"\s*,''',
    re.S,
)
GOODREADS_TITLE_RE = re.compile(r'class=\\"readable bookTitle\\"[^>]*>(.*?)<\\/a>', re.S)
GOODREADS_AUTHOR_RE = re.compile(r'class=\\"authorName\\"[^>]*>(.*?)<\\/a>', re.S)
GOODREADS_LINK_RE = re.compile(r'href=\\"(https://www\.goodreads\.com/book/show/[^"?]+)', re.S)
GOODREADS_YEAR_RE = re.compile(r'(?:published|release date:)\s+(\d{4})', re.I)
GOODREADS_BOOK_ID_RE = re.compile(r"/book/show/(\d+)", re.I)
GOODREADS_TOOLTIPS_URL = "https://www.goodreads.com/tooltips"
GOODREADS_BLOG_HOSTS = frozenset({"goodreads.com", "www.goodreads.com"})
EDITORIAL_SOURCE_HOSTS = frozenset(
    {"andrewliptak.com", "www.andrewliptak.com", "transfer-orbit.ghost.io"}
)
PENGUIN_RANDOM_HOUSE_HOSTS = frozenset(
    {"penguinrandomhouse.com", "www.penguinrandomhouse.com"}
)
SOURCE_MAX_REDIRECTS = 4
SOURCE_MAX_DISCOVERED_FEEDS = 3
SOURCE_MAX_DISCOVERED_CANDIDATES = 12
FEED_AUTODISCOVERY_TYPES = frozenset(
    {
        "application/rss+xml",
        "application/atom+xml",
        "application/rdf+xml",
        "application/feed+json",
        "text/rss+xml",
        "text/atom+xml",
    }
)
COMMENT_FEED_RE = re.compile(r"(?:^|[\W_])comments?(?:$|[\W_\d])", re.I)
BOOK_FEED_HINT_RE = re.compile(
    r"(?:^|[\W_])(?:books?|bookshelf|bookshelves|booklists?|reading|reads|literary|literature|novels?|fiction|non[-_]?fiction|bestsellers?)(?:$|[\W_\d])",
    re.I,
)
JSON_FEED_VERSION_RE = re.compile(
    r"^https?://(?:www\.)?jsonfeed\.org/version/1(?:\.\d+)?/?$",
    re.I,
)
JSON_FEED_HINT_RE = re.compile(
    r"(?:^|[\W_])(?:feeds?|jsonfeed|rss|atom|syndication)(?:$|[\W_\d])",
    re.I,
)
OEMBED_HINT_RE = re.compile(r"(?:^|[\W_])oembed(?:$|[\W_\d])", re.I)
WP_JSON_PATH_RE = re.compile(r"(?:^|/)wp-json(?:/|$)", re.I)
SOURCE_FILTER_MAX_GENRES = 12
SOURCE_FILTER_GENRE_MAX_LENGTH = 80
READ_WORK_IDENTITY_BATCH_SIZE = 25
READ_WORK_IDENTITY_RETRY_DAYS = 30
READ_METADATA_BATCH_SIZE = 5
READ_METADATA_RETRY_DAYS = 30
READ_METADATA_TRANSIENT_RETRY_HOURS = 24
CANDIDATE_METADATA_BATCH_SIZE = 50
CANDIDATE_METADATA_RETRY_DAYS = 30
CANDIDATE_METADATA_COVER_RETRY_DAYS = 7
CANDIDATE_METADATA_TRANSIENT_RETRY_HOURS = 24
SOURCE_METADATA_ENRICHMENT_BATCH_SIZE = 50
SOURCE_METADATA_ENRICHMENT_MAX_BATCHES = 3
SOURCE_PREVIEW_ENRICHMENT_SAMPLE_SIZE = 5
READ_WORK_IDENTITY_MAX_REDIRECTS = 3


def _filter_genre_values(value):
    if isinstance(value, str):
        try:
            decoded = json.loads(value)
        except (TypeError, ValueError):
            value = value.split(",")
        else:
            value = decoded if isinstance(decoded, (list, tuple)) else [value]
    if not isinstance(value, (list, tuple)):
        return []
    values = []
    seen = set()
    for raw in value:
        genre = re.sub(r"\s+", " ", str(raw or "")).strip()
        if not genre:
            continue
        genre = genre[:SOURCE_FILTER_GENRE_MAX_LENGTH]
        key = genre.casefold()
        if key in seen:
            continue
        seen.add(key)
        values.append(genre)
        if len(values) >= SOURCE_FILTER_MAX_GENRES:
            break
    return values


def _stored_genre_values(value):
    return normalize_subjects(value, limit=METADATA_GENRE_LIMIT)


def normalize_source_filters(value):
    """Return the small, forward-compatible filter shape stored per source."""

    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (TypeError, ValueError):
            value = {}
    if not isinstance(value, dict):
        value = {}
    return {
        "include_genres": _filter_genre_values(value.get("include_genres")),
        "exclude_genres": _filter_genre_values(value.get("exclude_genres")),
    }


def _genre_matches(wanted, available):
    def words(value):
        value = unicodedata.normalize("NFKC", str(value or "")).casefold()
        return re.findall(r"[\w]+", value)

    wanted_words, available_words = words(wanted), words(available)
    if not wanted_words or not available_words:
        return False

    def contains_phrase(phrase, text):
        return any(text[index:index + len(phrase)] == phrase for index in range(len(text) - len(phrase) + 1))

    return contains_phrase(wanted_words, available_words)


def genres_match_source_filters(
    genres,
    filters,
    *,
    allow_untagged: bool = False,
) -> bool:
    """Return whether ``genres`` satisfy ``filters``.

    When ``allow_untagged`` is False (the default used for preview counts,
    scoring, and recommendation serving), an ``include_genres`` rule requires
    at least one matching genre. When ``allow_untagged`` is True (used during
    source scans), untagged items pass ``include_genres`` so background catalog
    audits and metadata refreshes can verify their subjects.
    """

    configured = normalize_source_filters(filters)
    include = configured["include_genres"]
    exclude = configured["exclude_genres"]
    if not include and not exclude:
        return True
    raw_genres = genres or []
    if isinstance(raw_genres, str):
        try:
            raw_genres = json.loads(raw_genres)
        except (TypeError, ValueError):
            raw_genres = [raw_genres]
    if not isinstance(raw_genres, (list, tuple)):
        raw_genres = []
    cleaned_genres = [str(genre) for genre in raw_genres if str(genre).strip()]
    if not cleaned_genres:
        return allow_untagged if include else True
    if include and not any(
        _genre_matches(wanted, genre)
        for wanted in include
        for genre in cleaned_genres
    ):
        return False
    if exclude and any(
        _genre_matches(blocked, genre)
        for blocked in exclude
        for genre in cleaned_genres
    ):
        return False
    return True


def filter_source_items(items, filters, *, allow_untagged: bool = False):
    """Apply optional per-source genre filters to parsed or candidate items."""

    configured = normalize_source_filters(filters)
    if not configured["include_genres"] and not configured["exclude_genres"]:
        return list(items)
    return [
        item
        for item in items
        if genres_match_source_filters(
            item.get("genres"),
            configured,
            allow_untagged=allow_untagged,
        )
    ]


def has_candidate_sources_table(con=None) -> bool:
    """Return True when ``candidate_sources`` exists on ``con`` (or the active DB)."""

    sql = "SELECT 1 AS present FROM sqlite_master WHERE type='table' AND name='candidate_sources'"
    try:
        if con is not None:
            return con.execute(sql).fetchone() is not None
        return row(sql) is not None
    except sqlite3.OperationalError:
        return False


def _sources_table_columns(con=None) -> set[str]:
    sql = "PRAGMA table_info(sources)"
    try:
        if con is not None:
            return {str(item["name"]) for item in con.execute(sql).fetchall()}
        return {str(item["name"]) for item in rows(sql)}
    except sqlite3.OperationalError:
        return set()


def resolve_eligible_candidate_sources(
    candidates,
    *,
    con=None,
    source_id: int | None = None,
) -> dict[int, dict]:
    """Return the highest-priority enabled source whose filters accept each candidate.

    Candidate provenance in ``candidate_sources`` and ``candidates.source_id``
    remains untouched; scoring and serving call this helper to verify active
    source filter eligibility and attribute shared books to an eligible source.
    """

    candidate_list = list(candidates)
    candidate_ids = list(
        dict.fromkeys(
            int(item["id"])
            for item in candidate_list
            if item.get("id") is not None
        )
    )
    if not candidate_ids:
        return {}

    has_cs = has_candidate_sources_table(con)
    source_cols = _sources_table_columns(con)
    weight_expr = "s.weight" if "weight" in source_cols else "1.0"
    kind_expr = "s.kind" if "kind" in source_cols else "'web'"
    enabled_expr = "s.enabled" if "enabled" in source_cols else "1"
    filters_expr = "s.filters" if "filters" in source_cols else "'{}'"
    url_expr = "s.url" if "url" in source_cols else "''"
    source_filter_sql = " AND s.id = ?" if source_id is not None else ""
    source_filter_params = (int(source_id),) if source_id is not None else ()

    cs_absence_guard = (
        "AND NOT EXISTS (SELECT 1 FROM candidate_sources cs2 WHERE cs2.candidate_id = c.id AND cs2.source_id = c.source_id)"
        if source_id is not None
        else "AND NOT EXISTS (SELECT 1 FROM candidate_sources cs2 WHERE cs2.candidate_id = c.id)"
    )

    def _query_batch(batch_ids: list[int]) -> list[dict]:
        placeholders = ",".join("?" for _ in batch_ids)
        if has_cs:
            union_sql = (
                "SELECT candidate_id, id, name, url, candidate_source_url, weight, kind, enabled, filters FROM ("
                f"SELECT cs.candidate_id AS candidate_id, s.id, s.name, {url_expr} AS url, "
                f"cs.source_url AS candidate_source_url, {weight_expr} AS weight, "
                f"{kind_expr} AS kind, {enabled_expr} AS enabled, {filters_expr} AS filters "
                "FROM candidate_sources cs "
                "JOIN sources s ON s.id = cs.source_id "
                f"WHERE cs.candidate_id IN ({placeholders}) AND {enabled_expr} = 1{source_filter_sql} "
                "UNION "
                f"SELECT c.id AS candidate_id, s.id, s.name, {url_expr} AS url, "
                f"c.source_url AS candidate_source_url, {weight_expr} AS weight, "
                f"{kind_expr} AS kind, {enabled_expr} AS enabled, {filters_expr} AS filters "
                "FROM candidates c "
                "JOIN sources s ON s.id = c.source_id "
                f"WHERE c.id IN ({placeholders}) AND {enabled_expr} = 1{source_filter_sql} "
                f"{cs_absence_guard}"
                ") ORDER BY candidate_id ASC, "
                "CASE WHEN kind != 'association' THEN 1 ELSE 0 END DESC, "
                "weight DESC, id ASC"
            )
            params = (
                *batch_ids,
                *source_filter_params,
                *batch_ids,
                *source_filter_params,
            )
            if con is not None:
                return [dict(row_item) for row_item in con.execute(union_sql, params).fetchall()]
            return rows(union_sql, params)
        fallback_sql = (
            f"SELECT c.id AS candidate_id, s.id, s.name, {url_expr} AS url, "
            f"c.source_url AS candidate_source_url, {weight_expr} AS weight, "
            f"{kind_expr} AS kind, {enabled_expr} AS enabled, {filters_expr} AS filters "
            "FROM candidates c "
            "JOIN sources s ON s.id = c.source_id "
            f"WHERE c.id IN ({placeholders}) AND {enabled_expr} = 1{source_filter_sql} "
            "ORDER BY c.id ASC, "
            f"CASE WHEN {kind_expr} != 'association' THEN 1 ELSE 0 END DESC, "
            f"{weight_expr} DESC, s.id ASC"
        )
        fallback_params = (*batch_ids, *source_filter_params)
        if con is not None:
            return [dict(row_item) for row_item in con.execute(fallback_sql, fallback_params).fetchall()]
        return rows(fallback_sql, fallback_params)

    sources_by_candidate: dict[int, list[dict]] = {}
    for start in range(0, len(candidate_ids), 400):
        batch = candidate_ids[start : start + 400]
        for source_row in _query_batch(batch):
            cid = int(source_row["candidate_id"])
            sources_by_candidate.setdefault(cid, []).append(source_row)

    eligible: dict[int, dict] = {}
    for item in candidate_list:
        raw_id = item.get("id")
        if raw_id is None:
            continue
        cid = int(raw_id)
        if cid in eligible:
            continue
        for source_row in sources_by_candidate.get(cid, ()):
            if genres_match_source_filters(
                item.get("genres"),
                source_row.get("filters"),
                allow_untagged=False,
            ):
                eligible[cid] = source_row
                break
    return eligible


def apply_eligible_source_attribution(item: dict, eligible_source: dict) -> dict:
    """Apply an eligible owning source's identity, link, weight, and explanation label to ``item``."""

    previous_name = str(item.get("source_name") or "").strip()
    was_disabled_owner = "source_enabled" in item and not bool(item.get("source_enabled"))
    next_name = str(eligible_source.get("name") or "").strip()
    item["source_id"] = int(eligible_source["id"])
    item["source_name"] = next_name
    raw_weight = eligible_source.get("weight")
    item["source_weight"] = 1.0 if raw_weight is None else float(raw_weight)
    item["source_enabled"] = 1
    candidate_source_url = str(eligible_source.get("candidate_source_url") or "").strip()
    eligible_feed_url = str(eligible_source.get("url") or "").strip()
    if candidate_source_url:
        item["source_url"] = candidate_source_url
    elif was_disabled_owner or not str(item.get("source_url") or "").strip():
        if eligible_feed_url.startswith(("https://", "http://")):
            item["source_url"] = eligible_feed_url
        elif was_disabled_owner:
            item["source_url"] = ""
    if "_source_feed_url" in item:
        if eligible_feed_url:
            item["_eligible_source_feed_url"] = eligible_feed_url
        if was_disabled_owner:
            item["_source_feed_url"] = (
                eligible_feed_url
                if eligible_feed_url.startswith(("https://", "http://"))
                else ""
            )
    raw_explanation = item.get("explanation")
    if next_name and raw_explanation and previous_name != next_name:
        was_string = isinstance(raw_explanation, str)
        parsed = raw_explanation
        if was_string:
            try:
                parsed = json.loads(raw_explanation)
            except (TypeError, ValueError):
                parsed = None
        if isinstance(parsed, list):
            target_label = f"From {next_name}"
            previous_label = f"From {previous_name}" if previous_name else ""
            updated: list[object] = []
            replaced = False
            for entry in parsed:
                text = str(entry).strip() if isinstance(entry, str) else None
                if text is not None and previous_label and text == previous_label:
                    if target_label not in updated:
                        updated.append(target_label)
                    replaced = True
                else:
                    if entry not in updated:
                        updated.append(entry)
            if replaced:
                item["explanation"] = (
                    json.dumps(updated) if was_string else updated
                )
    return item


def _clean_text(value, limit=4000):
    if isinstance(value, Tag):
        unescaped = value.get_text(" ", strip=True)
    else:
        unescaped = html.unescape(str(value or ""))
    if "<" not in unescaped:
        text = html.unescape(unescaped)
    else:
        text = BeautifulSoup(unescaped, "html.parser").get_text(" ", strip=True)
    return re.sub(r"\s+", " ", text).strip()[:limit]


def _clean_editorial_title(value):
    # Ghost sometimes splits an italicized word across an inline text node
    # (for example ``T`` + ``he Tower``), which BeautifulSoup renders as
    # ``T he Tower``. Rejoin only a single letter followed by lowercase text.
    return re.sub(r"\b([A-Za-z])\s+([a-z])", r"\1\2", _clean_text(value, 500))


def _date_value(value):
    raw = str(value or "").strip()
    if not raw:
        return None
    if re.fullmatch(r"\d{4}", raw):
        try:
            return date(int(raw), 1, 1).isoformat()
        except ValueError:
            return None
    if re.fullmatch(r"\d{4}-\d{2}", raw):
        try:
            year, month = (int(part) for part in raw.split("-"))
            return date(year, month, 1).isoformat()
        except ValueError:
            return None
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
        try:
            return date.fromisoformat(raw).isoformat()
        except ValueError:
            return None
    try:
        return datetime.fromisoformat(raw).date().isoformat()
    except ValueError:
        pass
    for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S%z", "%B %d, %Y", "%b %d, %Y"):
        try:
            return datetime.strptime(raw, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def _read_date_value(value):
    """Keep only supported completion dates; blank or malformed values are unknown."""

    raw = str(value or "").strip()
    if not raw:
        return None
    if re.fullmatch(r"\d{4}", raw):
        year = int(raw)
        return raw if 1000 <= year <= 9999 else None
    month_match = re.fullmatch(r"(\d{4})[-/](0[1-9]|1[0-2])", raw)
    if month_match:
        year = int(month_match.group(1))
        return raw if 1000 <= year <= 9999 else None
    try:
        datetime.fromisoformat(raw)
        return raw
    except ValueError:
        pass
    try:
        datetime.strptime(raw, "%Y/%m/%d")
        return raw
    except ValueError:
        pass
    for fmt in (
        "%B %d, %Y",
        "%b %d, %Y",
        "%d %B %Y",
        "%d %b %Y",
        "%B %d, %Y %H:%M",
        "%b %d, %Y %H:%M",
    ):
        try:
            return datetime.strptime(raw, fmt).date().isoformat()
        except ValueError:
            continue
    try:
        parsed = parsedate_to_datetime(raw)
    except (TypeError, ValueError, IndexError, OverflowError):
        return None
    if parsed is None:
        return None
    try:
        utc_dt = (
            parsed.replace(tzinfo=UTC)
            if parsed.tzinfo is None
            else parsed.astimezone(UTC)
        )
    except OverflowError:
        return None
    if not (1000 <= utc_dt.year <= 9999):
        return None
    if (
        parsed.hour == 0
        and parsed.minute == 0
        and parsed.second == 0
        and parsed.microsecond == 0
    ):
        return utc_dt.date().isoformat()
    return utc_dt.isoformat()


def _apple_value(entry, *keys):
    for key in keys:
        value = entry.get(key)
        if isinstance(value, dict):
            value = (
                value.get("label")
                or value.get("name")
                or value.get("value")
                or value.get("attributes", {}).get("label")
            )
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _apple_link(entry):
    if not isinstance(entry, dict):
        return ""
    value = entry.get("url") or entry.get("link")
    if isinstance(value, str):
        return metadata_url(value)
    if isinstance(value, dict):
        return metadata_url(value.get("attributes", {}).get("href"))
    if isinstance(value, list):
        for item in value:
            if not isinstance(item, dict):
                continue
            href = item.get("attributes", {}).get("href")
            if href and item.get("attributes", {}).get("type") == "text/html":
                return metadata_url(href)
        for item in value:
            if isinstance(item, dict):
                href = item.get("attributes", {}).get("href")
                if href:
                    return metadata_url(href)
    return ""


def _is_apple_spacer_image(value) -> bool:
    raw = str(value or "").strip()
    if not raw:
        return False
    try:
        path = (urlparse(raw).path or "").casefold()
    except ValueError:
        path = raw.casefold()
    return path == "spacer.gif" or path.endswith("/spacer.gif")


def _apple_image_height(item) -> int:
    if not isinstance(item, dict):
        return 0
    raw = item.get("height")
    if raw in (None, "") and isinstance(item.get("attributes"), dict):
        raw = item["attributes"].get("height")
    try:
        return int(str(raw or "").strip())
    except (TypeError, ValueError):
        return 0


def _apple_image_url(item) -> str:
    if isinstance(item, str):
        return item.strip()
    if isinstance(item, dict):
        attributes = item.get("attributes")
        attr_href = attributes.get("href") if isinstance(attributes, dict) else ""
        value = item.get("label") or item.get("value") or item.get("href") or attr_href
        if isinstance(value, str):
            return value.strip()
    return ""


def _apple_artwork_dimension(value) -> int:
    raw = str(value or "").strip()
    if not raw:
        return 0
    try:
        parsed = urlparse(raw)
    except ValueError:
        return 0
    host = (parsed.hostname or "").casefold().rstrip(".")
    if host != "mzstatic.com" and not host.endswith(".mzstatic.com"):
        return 0
    match = re.search(r"/(\d+)x(\d+)[a-z]*\.[a-z0-9]+$", parsed.path or "", re.I)
    if not match:
        return 0
    return max(int(match.group(1)), int(match.group(2)))


def _xml_local_name(tag) -> str:
    raw = str(tag or "")
    return raw.rsplit("}", 1)[-1] if "}" in raw else raw


def _extract_apple_xml_images(content: bytes) -> list[list[dict[str, object]]]:
    stripped = bytes(content or b"").lstrip()
    if not stripped:
        return []
    try:
        root = ET.fromstring(stripped)
    except (ET.ParseError, ValueError, TypeError, LookupError):
        return []
    if _xml_local_name(root.tag) == "feed":
        xml_entries = [child for child in root if _xml_local_name(child.tag) == "entry"]
    else:
        xml_entries = [
            elem for elem in root.iter() if _xml_local_name(elem.tag) in {"entry", "item"}
        ]
    extracted: list[list[dict[str, object]]] = []
    for xml_entry in xml_entries:
        images: list[dict[str, object]] = []
        for child in xml_entry:
            if _xml_local_name(child.tag) != "image":
                continue
            url = (child.text or child.attrib.get("href") or "").strip()
            if not url:
                continue
            height = str(child.attrib.get("height") or "").strip()
            attributes = {"height": height} if height else {}
            images.append({"label": url, "attributes": attributes})
        extracted.append(images)
    return extracted


def _apple_cover(entry, summary, source_url):
    if isinstance(entry, dict):
        for key in (
            "artworkUrl600",
            "artworkUrl512",
            "artworkUrl100",
            "artworkUrl",
            "im:image",
            "im_image",
        ):
            value = entry.get(key)
            if isinstance(value, list):
                candidates = [
                    (_apple_image_height(item), index, _apple_image_url(item))
                    for index, item in enumerate(value)
                ]
                for _height, _index, candidate_url in sorted(candidates, reverse=True):
                    if not candidate_url or _is_apple_spacer_image(candidate_url):
                        continue
                    cover = safe_cover_url(candidate_url, source_url)
                    if cover:
                        return cover
            else:
                candidate_url = _apple_image_url(value)
                if candidate_url and not _is_apple_spacer_image(candidate_url):
                    cover = safe_cover_url(candidate_url, source_url)
                    if cover:
                        return cover
    soup = BeautifulSoup(html.unescape(str(summary or "")), "html.parser")
    for image in soup.select("img[src]"):
        src = str(image.get("src") or "").strip()
        if not src or _is_apple_spacer_image(src):
            continue
        cover = safe_cover_url(src, source_url)
        if cover:
            return cover
    return ""


def _is_apple_price_table_text(value) -> bool:
    cleaned = re.sub(r"\s+", " ", str(value or "")).strip().casefold()
    if not cleaned:
        return False
    return (
        "genre:" in cleaned
        and "price:" in cleaned
        and ("publish date:" in cleaned or "release date:" in cleaned)
    )


def _apple_entry_summary(entry) -> str:
    summary = _apple_value(entry, "summary")
    if summary:
        return summary
    if not isinstance(entry, dict):
        return ""
    content = entry.get("content")
    if isinstance(content, list):
        for item in content:
            if isinstance(item, dict):
                text = _apple_value({"content": item}, "content")
                if text:
                    return text
            elif isinstance(item, str) and item.strip():
                return item.strip()
        return ""
    return _apple_value(entry, "content")


def _clean_apple_description(summary) -> str:
    raw = str(summary or "")
    if not raw.strip():
        return ""
    if "<table" not in raw.casefold() and "&lt;table" in raw.casefold():
        raw = html.unescape(raw)
    soup = BeautifulSoup(raw, "html.parser")
    if soup.find("table") is not None:
        for row_node in reversed(soup.find_all("tr")):
            if row_node.find("table") is not None or row_node.find("tr") is not None:
                continue
            if _is_apple_price_table_text(row_node.get_text(" ", strip=True)):
                row_node.decompose()
        for table in reversed(soup.find_all("table")):
            if (
                table.find("table") is None
                and table.find("tr") is None
                and _is_apple_price_table_text(table.get_text(" ", strip=True))
            ):
                table.decompose()
            elif not table.get_text(strip=True):
                table.decompose()
    return _clean_text(str(soup))


def _with_source_isbn(item, values=()):
    """Attach only checksum-valid source ISBNs to a parsed item."""

    isbn13, isbn10 = isbn_parts_from_source(values, item.get("source_url", ""))
    if not isbn13 and not isbn10:
        return item
    enriched = dict(item)
    if isbn13:
        enriched["isbn13"] = isbn13
    if isbn10:
        enriched["isbn10"] = isbn10
    return enriched


def _parse_apple_entries(entries, source_url):
    items = []
    for entry in entries[: settings.source_max_items]:
        summary = _apple_entry_summary(entry)
        title = _apple_value(entry, "im:name", "im_name", "name", "trackName")
        author = _apple_value(entry, "im:artist", "im_artist", "artistName", "author")
        if not title:
            raw_title = _apple_value(entry, "title")
            title, _, inferred_author = raw_title.rpartition(" - ")
            title, author = title or raw_title, author or inferred_author
        if not author:
            raw_title = _apple_value(entry, "title")
            _, _, author = raw_title.rpartition(" - ")
        link = _apple_link(entry) or source_url
        release = _apple_value(
            entry, "im:releaseDate", "im_releasedate", "releaseDate"
        )
        if isinstance(entry, dict) and isinstance(entry.get("im:releaseDate"), dict):
            release = entry["im:releaseDate"].get("label") or entry["im:releaseDate"].get("attributes", {}).get("label") or release
        tags = entry.get("category") if isinstance(entry, dict) else None
        genres = []
        if isinstance(tags, dict):
            term = tags.get("attributes", {}).get("term")
            if term:
                genres.append(str(term))
        if not genres and isinstance(entry, dict):
            raw_genres = entry.get("genres") or entry.get("tags") or []
            if isinstance(raw_genres, (str, dict)):
                raw_genres = [raw_genres]
            if isinstance(raw_genres, list):
                for genre in raw_genres:
                    value = (
                        genre.get("name") or genre.get("term")
                        if isinstance(genre, dict)
                        else genre
                    )
                    if value:
                        genres.append(str(value))
        if not genres:
            genre_match = re.search(
                r"Genre:\s*(.*?)(?:\s+Price:|\s+Publish Date:|$)",
                _clean_text(summary),
                re.I,
            )
            if genre_match:
                genres = [genre_match.group(1).strip()]
        if title and author:
            items.append(
                _with_source_isbn(
                    {
                        "title": title[:500],
                        "author": author[:300],
                        "description": _clean_apple_description(summary),
                        "cover_url": _apple_cover(entry, summary, source_url),
                        "source_url": link,
                        "release_date": _date_value(release),
                        "genres": normalize_subjects(genres, limit=METADATA_GENRE_LIMIT),
                    },
                    [entry.get(key) for key in ("isbn13", "isbn10", "isbn")]
                    if isinstance(entry, dict)
                    else (),
                )
            )
    return items


def _parse_open_library(payload, source_url):
    works = payload.get("works", []) if isinstance(payload, dict) else []
    if not isinstance(works, list):
        works = []
    items = []
    seen = set()
    for work in works[: settings.source_max_items]:
        if not isinstance(work, dict):
            continue
        title = str(work.get("title", "")).strip()
        authors = work.get("authors") or []
        if isinstance(authors, (str, dict)):
            authors = [authors]
        names = [
            str(author.get("name", "")).strip()
            if isinstance(author, dict)
            else str(author).strip()
            for author in authors
            if (author.get("name") if isinstance(author, dict) else author)
        ]
        if not names:
            author_names = work.get("author_name") or work.get("author_names") or []
            if isinstance(author_names, str):
                author_names = [author_names]
            if isinstance(author_names, list):
                names = [str(author).strip() for author in author_names if author]
        author = names[0] if names else "Unknown author"
        key = normalize_key(title, author)
        if not title or key in seen:
            continue
        seen.add(key)
        description = work.get("description", "")
        if isinstance(description, dict):
            description = description.get("value", "")
        cover_id = work.get("cover_id") or work.get("cover_i")
        work_key = str(work.get("key", ""))
        source = metadata_url(f"https://openlibrary.org{work_key}" if work_key.startswith("/") else work_key, source_url)
        raw_release_date = work.get("first_publish_date") or work.get("first_publish_year")
        subjects = work.get("subject") or work.get("subjects") or []
        if isinstance(subjects, str):
            subjects = [subjects]
        series_tags = extract_series_subjects(subjects)
        parsed_item = {
            "title": title[:500],
            "author": author[:300],
            "description": _clean_text(description),
            "cover_url": safe_cover_url(f"https://covers.openlibrary.org/b/id/{int(cover_id)}-L.jpg", source_url) if str(cover_id).isdigit() else "",
            "source_url": source,
            "release_date": _date_value(raw_release_date),
            "date_kind": _date_kind(raw_release_date),
            "genres": normalize_subjects(subjects, limit=METADATA_GENRE_LIMIT),
        }
        if series_tags:
            parsed_item["_series_tags"] = series_tags
        items.append(
            _with_source_isbn(
                parsed_item,
                [work.get(key) for key in ("isbn13", "isbn10", "isbn")],
            )
        )
    return items


def _parse_nytimes(payload, source_url):
    results = payload.get("results", {}) if isinstance(payload, dict) else {}
    lists = results.get("lists", []) if isinstance(results, dict) else []
    books = [book for listing in lists if isinstance(listing, dict) for book in listing.get("books", []) if isinstance(book, dict)]
    if isinstance(results, dict) and isinstance(results.get("books"), list):
        books.extend(book for book in results["books"] if isinstance(book, dict))
    items = []
    for book in books[: settings.source_max_items]:
        title = str(book.get("title", "")).strip()
        author = str(book.get("author", "Unknown author")).strip()
        if not title:
            continue
        source = metadata_url(book.get("amazon_product_url"), source_url)
        items.append(
            _with_source_isbn(
                {
                    "title": title[:500],
                    "author": author[:300],
                    "description": _clean_text(book.get("description", "")),
                    "cover_url": safe_cover_url(book.get("book_image", ""), source_url),
                    "source_url": source,
                    "release_date": _date_value(book.get("published_date")),
                    "genres": [],
                },
                [
                    book.get("primary_isbn13"),
                    book.get("primary_isbn10"),
                    book.get("isbn13"),
                    book.get("isbn10"),
                    book.get("isbn"),
                ],
            )
        )
    return items


def _decode_goodreads_fragment(value):
    return html.unescape(value.replace(r"\/", "/").replace(r'\"', '"').replace(r"\'", "'").replace(r"\n", "\n"))


def _source_matches(source_url, host, path_prefix=None):
    """Match a provider using parsed URL components, not raw URL text."""

    try:
        parsed = urlparse(source_url)
    except ValueError:
        return False
    parsed_host = (parsed.hostname or "").casefold().rstrip(".")
    if parsed_host != host:
        return False
    return path_prefix is None or parsed.path.startswith(path_prefix)


def _source_host(source_url):
    try:
        return (urlparse(source_url).hostname or "").casefold().rstrip(".")
    except ValueError:
        return ""


def _is_apple_source(source_url):
    """Recognize both legacy iTunes and current Apple RSS endpoints."""

    return any(
        _source_matches(source_url, host)
        for host in ("itunes.apple.com", "rss.marketingtools.apple.com")
    )


def _apple_artwork_request_url(source_url):
    """Prefer Apple's JSON feed on marketingtools, which includes artwork absent from its RSS."""

    try:
        parsed = urlparse(source_url)
    except ValueError:
        return source_url
    if (
        (parsed.hostname or "").casefold().rstrip(".")
        == "rss.marketingtools.apple.com"
        and parsed.path.casefold().endswith(".rss")
    ):
        return parsed._replace(path=f"{parsed.path[:-4]}.json").geturl()
    return source_url


def _is_goodreads_blog_source(source_url):
    return _source_host(source_url) in GOODREADS_BLOG_HOSTS and urlparse(source_url).path.startswith(
        "/blog/show/"
    )


def _is_editorial_source(source_url):
    return _source_host(source_url) in EDITORIAL_SOURCE_HOSTS


def _goodreads_tooltip_description(soup) -> str:
    for selector in (
        "span[id^='freeText']:not([id^='freeTextContainer'])",
        "span[id^='freeTextContainer']",
    ):
        node = soup.select_one(selector)
        text = _clean_text(node) if node else ""
        if text:
            return text
    return ""


def _parse_goodreads_genre(content, source_url):
    soup = BeautifulSoup(content, "html.parser")
    covers = {}
    for wrapper in soup.select("div.coverWrapper[id]"):
        image = wrapper.select_one("img.bookImage, img.bookCover")
        covers[wrapper.get("id")] = safe_cover_url(image.get("src") if image else "", source_url)
    items = []
    seen = set()
    for script in soup.find_all("script"):
        script_text = script.get_text() or ""
        for match in GOODREADS_TIP_RE.finditer(script_text):
            body = match.group("body")
            title_match = GOODREADS_TITLE_RE.search(body)
            author_match = GOODREADS_AUTHOR_RE.search(body)
            if not title_match or not author_match:
                continue
            title = _clean_text(_decode_goodreads_fragment(title_match.group(1)), 500)
            author = _clean_text(_decode_goodreads_fragment(author_match.group(1)), 300)
            key = normalize_key(title, author)
            if not title or not author or key in seen:
                continue
            seen.add(key)
            decoded = _decode_goodreads_fragment(body)
            description_match = re.search(r'<div class="addBookTipDescription">(.*?)</div>', decoded, re.S)
            description = description_match.group(1) if description_match else ""
            description_soup = BeautifulSoup(description, "html.parser")
            tooltip_description = _goodreads_tooltip_description(description_soup)
            link_match = GOODREADS_LINK_RE.search(body)
            year_match = GOODREADS_YEAR_RE.search(decoded)
            slug = urlparse(source_url).path.rstrip("/").rsplit("/", 1)[-1]
            items.append({
                "title": title,
                "author": author,
                "description": tooltip_description or _clean_text(description),
                "cover_url": covers.get(match.group("id"), ""),
                "source_url": metadata_url(link_match.group(1) if link_match else "", source_url),
                "release_date": _date_value(year_match.group(1)) if year_match else None,
                "genres": [slug.replace("-", " ").title()] if slug else [],
            })
            if len(items) >= settings.source_max_items:
                return items
    return items


def _parse_goodreads_blog(content, source_url):
    """Parse Goodreads editorial pages without relying on legacy genre markup.

    Blog pages render each recommendation as a tooltip trigger.  The card has
    a stable Goodreads book id and cover, while the author and description are
    supplied by the batched ``/tooltips`` endpoint and filled in by the async
    enrichment step below.
    """

    soup = BeautifulSoup(content, "html.parser")
    items = []
    seen = set()
    for card in soup.select(".tooltipTrigger.book[data-resource-id]"):
        resource_id = str(card.get("data-resource-id") or "").strip()
        if not resource_id or resource_id in seen:
            continue
        seen.add(resource_id)
        image = card.select_one("img[src]")
        title = _clean_text(image.get("alt") if image else "", 500)
        link = card.select_one("a[href*='/book/show/']")
        href = urljoin("https://www.goodreads.com", link.get("href", "")) if link else ""
        if not title and link:
            title = _clean_text(link.get_text(" ", strip=True), 500)
        if not title or not href:
            continue
        items.append(
            {
                "title": title,
                "author": "Unknown author",
                "description": "",
                "cover_url": safe_cover_url(image.get("src") if image else "", source_url),
                "source_url": metadata_url(href, source_url),
                "release_date": None,
                "genres": [],
            }
        )
        if len(items) >= settings.source_max_items:
            break
    return items


_UNKNOWN_SOURCE_AUTHOR_RE = re.compile(
    r"^(?:unknown(?:\s+author)?|n/?a|none|null|various(?:\s+authors?)?|anonymous|staff)$",
    re.I,
)
_NON_AUTHOR_HEADING_NOUNS = frozenset(
    {
        "admin",
        "age",
        "all",
        "article",
        "articles",
        "author",
        "authors",
        "bestseller",
        "bestsellers",
        "book",
        "books",
        "category",
        "categories",
        "chance",
        "chocolate",
        "choice",
        "color",
        "colour",
        "country",
        "dark",
        "date",
        "day",
        "design",
        "dozen",
        "editor",
        "editorial",
        "editors",
        "fire",
        "force",
        "format",
        "genre",
        "genres",
        "grace",
        "grade",
        "heart",
        "honor",
        "imprint",
        "language",
        "length",
        "level",
        "light",
        "me",
        "month",
        "mood",
        "nature",
        "night",
        "northwest",
        "number",
        "numbers",
        "page",
        "pages",
        "piece",
        "popularity",
        "price",
        "proxy",
        "publisher",
        "publishers",
        "rating",
        "ratings",
        "region",
        "relevance",
        "release",
        "river",
        "sea",
        "season",
        "series",
        "side",
        "size",
        "staff",
        "stealth",
        "step",
        "subject",
        "subjects",
        "sword",
        "team",
        "theme",
        "themes",
        "time",
        "title",
        "titles",
        "topic",
        "topics",
        "us",
        "voices",
        "water",
        "word",
        "world",
        "year",
        "you",
    }
)
_NON_BOOK_HEADING_TITLE_RE = re.compile(
    r"^(?:(?:recent|latest|more|all|featured|popular|related|new|top|browse|shop|sort|filter|search)\s+)?"
    r"(?:posts?|articles?|reviews?|columns?|essays?|updates?|dispatches?|newsletters?|comments?|"
    r"entries|archives?|books?|picks?|recommendations?|lists?|results?|items?|categories|genres?)$"
    r"|^(?:written|posted|published|reviewed|curated|selected|compiled|hosted|sponsored|presented|"
    r"sort|sorted|filter|filtered|browse|shop|books\s+inspired|inspired|photographs?|photos?|"
    r"illustrations?|art|cover\s+art)$",
    re.I,
)
_ATTRIBUTION_REVIEW_PREFIX_RE = re.compile(
    r"^(?:(?:(?:audio\s*book|book|featured|starred|mini|quick)\s+review|review)"
    r"(?:\s*[:\-–—]\s*|\s+of\s+)"
    r"|(?:new\s+release|book\s+excerpt|excerpt)\s*[:\-–—]\s*)",
    re.I,
)
_REVIEW_ONLY_PREFIX_RE = re.compile(
    r"^(?:(?:audio\s*book|book|featured|starred|mini|quick)\s+review|review)"
    r"(?:\s*[:\-–—]\s*|\s+of\s+)",
    re.I,
)
_ATTRIBUTION_SECONDARY_CONTRIBUTOR_RE = re.compile(
    r"(?:,|\s+and|\s*;)\s*(?:translated|illustrated|narrated|adapted|"
    r"with\s+(?:an?\s+)?(?:introduction|foreword|afterword))\s+by\s+.+$",
    re.I,
)
_ATTRIBUTION_MARKER_RE = re.compile(r"(?:,\s*|\s+)(?P<marker>edited\s+by|by)\s+", re.I)
_AFTER_LINK_ATTRIBUTION_RE = re.compile(r"(?:^|,\s*|\s+)(?:edited\s+by|by)\s+", re.I)
_ATTRIBUTION_NAME_PARTICLES = frozenset(
    {
        "a",
        "al",
        "and",
        "ben",
        "bin",
        "d",
        "da",
        "de",
        "del",
        "della",
        "der",
        "di",
        "du",
        "el",
        "ibn",
        "jr",
        "la",
        "le",
        "mac",
        "mc",
        "o",
        "of",
        "sr",
        "st",
        "the",
        "van",
        "von",
        "with",
        "&",
        "ii",
        "iii",
        "iv",
    }
)
_COLLECTIVE_AUTHOR_ENDINGS = frozenset(
    {"brothers", "sisters", "collective", "press", "magazine", "society", "project"}
)
_NON_BOOK_LINK_SEGMENT_RE = re.compile(
    r"(?:^|/)(?:authors?|contributors?|tags?|categor(?:y|ies)|topics?|about|contact|"
    r"login|signin|signup|register|search|subscribe|account|cart|checkout)(?:/|$)",
    re.I,
)


def _editorial_book_link(href, source_url=""):
    resolved = urljoin(source_url, str(href or "").strip()) if source_url else str(href or "").strip()
    try:
        parsed = urlparse(resolved)
    except ValueError:
        return False
    host = (parsed.hostname or "").casefold().rstrip(".")
    return parsed.scheme in {"http", "https"} and bool(host) and host not in EDITORIAL_SOURCE_HOSTS


def _single_heading_book_link(href, source_url):
    raw = str(href or "").strip()
    if not raw or raw.startswith(("#", "javascript:", "mailto:", "tel:")):
        return False
    if _is_editorial_source(source_url):
        return _editorial_book_link(raw, source_url)
    resolved = urljoin(source_url, raw)
    if not metadata_url(resolved):
        return False
    if _comparable_url_key(resolved) == _comparable_url_key(source_url):
        return False
    try:
        parsed = urlparse(resolved)
    except ValueError:
        return False
    if _NON_BOOK_LINK_SEGMENT_RE.search(parsed.path or ""):
        return False
    return True


def _editorial_date(value, source_url):
    match = re.search(
        r"\b(January|February|March|April|May|June|July|August|September|October|November|December)"
        r"\s+(\d{1,2})(?:st|nd|rd|th)?(?:\s*,\s*(20\d{2}))?\b",
        str(value or ""),
        re.I,
    )
    if not match:
        return None
    if match.group(3):
        year = int(match.group(3))
    else:
        year_match = re.search(r"\b(20\d{2})\b", source_url)
        year = int(year_match.group(1)) if year_match else datetime.now().year
    try:
        return datetime.strptime(
            f"{match.group(1)} {int(match.group(2))} {year}", "%B %d %Y"
        ).date().isoformat()
    except ValueError:
        return None


def _text_before(node, child):
    parts = []
    for part in node.descendants:
        if part is child:
            break
        if isinstance(part, str) and not part.find_parent("a"):
            parts.append(part)
        elif getattr(part, "name", None) == "a" and part is not child and child not in part.descendants:
            parts.append(part.get_text(" ", strip=True))
    return _clean_text(" ".join(parts), 500)


def _text_after(node, child):
    seen_child = False
    parts = []
    for part in node.descendants:
        if part is child:
            seen_child = True
            continue
        if not seen_child:
            continue
        if hasattr(child, "descendants") and part in child.descendants:
            continue
        if isinstance(part, str):
            parts.append(part)
    return _clean_text(" ".join(parts), 500)


def _strip_outer_quotes(value: str) -> str:
    cleaned = str(value or "").strip()
    quote_pairs = (('"', '"'), ("'", "'"), ("\u201c", "\u201d"), ("\u2018", "\u2019"))
    for left, right in quote_pairs:
        if len(cleaned) >= 3 and cleaned.startswith(left) and cleaned.endswith(right):
            inner = cleaned[len(left) : -len(right)].strip()
            if inner and left not in inner and right not in inner:
                return inner
    return cleaned


def _is_plausible_attributed_title(value: str) -> bool:
    cleaned = _strip_outer_quotes(_clean_text(value, 500))
    if len(cleaned) < 2 or not any(ch.isalpha() for ch in cleaned):
        return False
    if "http://" in cleaned.casefold() or "https://" in cleaned.casefold():
        return False
    if _NON_BOOK_HEADING_TITLE_RE.fullmatch(cleaned):
        return False
    return True


def _is_plausible_attributed_author(value: str, *, allow_single_word: bool = False) -> bool:
    cleaned = _clean_text(value, 300).strip(" .,:;-–—")
    if len(cleaned) < 2 or len(cleaned) > 140:
        return False
    if not any(ch.isalpha() for ch in cleaned):
        return False
    if "http://" in cleaned.casefold() or "https://" in cleaned.casefold() or "@" in cleaned:
        return False
    if _UNKNOWN_SOURCE_AUTHOR_RE.fullmatch(cleaned):
        return False
    words = [
        re.sub(r"^[^\w]+|[^\w]+$", "", token, flags=re.UNICODE)
        for token in cleaned.split()
    ]
    words = [word for word in words if word]
    if not words or len(words) > 12:
        return False
    lowered_words = [word.casefold() for word in words]
    if len(words) == 1:
        if not allow_single_word:
            return False
        return lowered_words[0] not in _NON_AUTHOR_HEADING_NOUNS and words[0][0].isupper()
    if lowered_words[0] == "the" and lowered_words[-1] not in _COLLECTIVE_AUTHOR_ENDINGS:
        return False
    significant = [w for w, lw in zip(words, lowered_words) if lw not in _ATTRIBUTION_NAME_PARTICLES]
    if not significant:
        return False
    if all(w.casefold() in _NON_AUTHOR_HEADING_NOUNS for w in significant):
        return False
    if any(w.casefold() in {"color", "colour", "size", "genre", "genres", "category", "categories", "date", "price", "rating", "relevance", "popularity"} for w in significant):
        return False
    capitalized_count = sum(
        1
        for word in significant
        if word[0].isupper() or (len(word) >= 2 and any(ch.isupper() for ch in word))
    )
    return capitalized_count >= max(1, len(significant) - 1)


def _split_attributed_book_title(
    raw_value: str,
    source_url: str = "",
    *,
    allow_single_word_author: bool = False,
) -> tuple[str, str, str | None] | None:
    cleaned = _clean_editorial_title(raw_value)
    if not cleaned or re.match(r"^(?:edited\s+)?by\b", cleaned, re.I):
        return None
    had_review_prefix = False
    prefix_match = _ATTRIBUTION_REVIEW_PREFIX_RE.match(cleaned)
    working = cleaned[prefix_match.end() :].strip() if prefix_match else cleaned
    if prefix_match:
        had_review_prefix = True
    date_hint = ""
    trailing_paren = re.search(r"\s+\((?P<paren>[^()]{2,80})\)\s*$", working)
    if trailing_paren:
        before_paren = working[: trailing_paren.start()].strip()
        if _ATTRIBUTION_MARKER_RE.search(before_paren):
            date_hint = trailing_paren.group("paren")
            working = before_paren
    secondary_match = _ATTRIBUTION_SECONDARY_CONTRIBUTOR_RE.search(working)
    if secondary_match:
        before_secondary = working[: secondary_match.start()].strip()
        if _ATTRIBUTION_MARKER_RE.search(before_secondary):
            working = before_secondary
        else:
            return None
    markers = list(_ATTRIBUTION_MARKER_RE.finditer(working))
    if not markers:
        return None
    marker = markers[-1]
    raw_title = _strip_outer_quotes(working[: marker.start()].strip())
    raw_author = working[marker.end() :].strip(" .,:;-–—")
    raw_author = re.sub(r"\s*\((?:goodreads\s+)?author\)\s*$", "", raw_author, flags=re.I).strip()
    is_edited_by = marker.group("marker").casefold().startswith("edited")
    if not _is_plausible_attributed_title(raw_title):
        return None
    # Guard against reduplicative titles like "Day by Day" or "Step by Step".
    title_last_token = re.sub(r"\W+$", "", raw_title.rsplit(None, 1)[-1]).casefold()
    author_only_token = re.sub(r"\W+$", "", raw_author).casefold()
    if title_last_token and title_last_token == author_only_token:
        return None
    if not _is_plausible_attributed_author(
        raw_author,
        allow_single_word=allow_single_word_author or is_edited_by or had_review_prefix,
    ):
        return None
    release_date = _editorial_date(date_hint, source_url) if date_hint else None
    return raw_title, _clean_text(raw_author, 300), release_date


def _single_heading_blurb_and_cover(heading, source_url, feed_url=""):
    book_container = _generic_card_container(heading)
    cover_url = _generic_container_cover(book_container, source_url, feed_url=feed_url)
    blurb_parts = []
    sibling = heading.find_next_sibling()
    while sibling is not None:
        if sibling.name in (
            "h1",
            "h2",
            "h3",
            "h4",
            "h5",
            "h6",
            "hr",
            "article",
            "section",
            "table",
            "ul",
            "ol",
            "nav",
            "footer",
            "aside",
            "form",
        ):
            break
        if hasattr(sibling, "select_one") and sibling.select_one("h1, h2, h3, h4"):
            break
        if not cover_url and sibling.name in ("figure", "div", "p"):
            cover_url = _generic_container_cover(sibling, source_url, feed_url=feed_url)
        if sibling.name == "p":
            paragraph = _generic_heading_pair_description(sibling)
            if paragraph:
                blurb_parts.append(paragraph)
                if len(blurb_parts) >= 3 or sum(len(part) for part in blurb_parts) >= 3600:
                    break
        sibling = sibling.find_next_sibling()
    return _clean_text(" ".join(blurb_parts), 4000), cover_url


def _parse_generic_single_headings(soup, source_url, feed_url="", max_items=None):
    """Parse single-heading ``Title by Author`` / ``edited by Author`` entries across HTML pages."""

    item_limit = settings.source_max_items if max_items is None else max_items
    items = []
    for heading in soup.select("h2, h3, h4"):
        if heading.find_parent(["nav", "header", "footer", "aside", "form"]) is not None:
            continue
        heading_classes = {str(value).casefold() for value in (heading.get("class") or [])}
        if heading_classes.intersection(
            {"book-title", "author", "authors", "contributor", "contributors", "isbn-related"}
        ):
            continue
        heading_text = _clean_text(heading.get_text(" ", strip=True), 1200)
        if not heading_text or re.match(r"^(?:edited\s+)?by\b", heading_text, re.I):
            continue
        candidate_links = [
            link
            for link in heading.select("a[href]")
            if _single_heading_book_link(link.get("href", ""), source_url)
        ]
        title_links = []
        full_heading_link = None
        for link in candidate_links:
            before_text = _text_before(heading, link)
            after_text = _text_after(heading, link)
            if re.search(r"\b(?:edited\s+by|by)\s*$", before_text, re.I) and not _AFTER_LINK_ATTRIBUTION_RE.search(after_text):
                continue
            if _AFTER_LINK_ATTRIBUTION_RE.search(after_text):
                title_links.append(link)
            elif not before_text and _ATTRIBUTION_MARKER_RE.search(_clean_text(link.get_text(" ", strip=True), 1200)):
                full_heading_link = link

        has_explicit_title_link = bool(title_links)
        split = _split_attributed_book_title(
            heading_text,
            source_url,
            allow_single_word_author=has_explicit_title_link,
        )
        if split is None:
            continue
        parsed_title, author, date_value = split
        description, cover_url = _single_heading_blurb_and_cover(
            heading, source_url, feed_url=feed_url
        )
        has_book_evidence = bool(
            title_links
            or full_heading_link is not None
            or description
            or _has_generic_book_semantics(heading)
        )
        if not has_book_evidence:
            continue

        if title_links:
            grouped_links = []
            for link in title_links:
                href = link.get("href", "")
                title_text = link.get_text(" ", strip=True)
                if grouped_links and grouped_links[-1][0] == href:
                    grouped_links[-1][1] = f"{grouped_links[-1][1]} {title_text}"
                else:
                    grouped_links.append([href, title_text])
            prefix = _text_before(heading, title_links[0]) if len(grouped_links) > 1 else ""
            entry_description = description if len(grouped_links) == 1 else ""
            for href, link_title_text in grouped_links:
                title = (
                    parsed_title
                    if len(grouped_links) == 1
                    else (
                        _clean_editorial_title(f"{prefix} {link_title_text}")
                        if prefix
                        else _clean_editorial_title(link_title_text)
                    )
                )
                title = _strip_outer_quotes(title)
                if not title or not author:
                    continue
                book_url = metadata_url(urljoin(source_url, href), source_url)
                _merge_book_item(
                    items,
                    {
                        "title": title,
                        "author": author,
                        "description": entry_description,
                        "cover_url": cover_url if len(grouped_links) == 1 else "",
                        "source_url": book_url,
                        "release_date": date_value,
                        "date_kind": "day" if date_value else "",
                        "genres": [],
                    },
                    source_url,
                )
                if len(items) >= item_limit:
                    return items
        else:
            href = full_heading_link.get("href", "") if full_heading_link is not None else ""
            book_url = metadata_url(urljoin(source_url, href), source_url) if href else metadata_url("", source_url)
            _merge_book_item(
                items,
                {
                    "title": parsed_title,
                    "author": author,
                    "description": description,
                    "cover_url": cover_url,
                    "source_url": book_url,
                    "release_date": date_value,
                    "date_kind": "day" if date_value else "",
                    "genres": [],
                },
                source_url,
            )
            if len(items) >= item_limit:
                return items
    return items


def metadata_url(value, fallback=""):
    for candidate in (value, fallback):
        try:
            parsed = httpx.URL(str(candidate))
        except Exception:
            continue
        if parsed.scheme in ("http", "https") and parsed.host and not parsed.username and not parsed.password:
            return str(parsed)
    return ""

SUPPORTED_IMPORT_FORMATS_ERROR = (
    "CSV, TSV, JSON, BibTeX, or RIS must match Bookward JSON, Goodreads, The StoryGraph, "
    "BookWyrm, Calibre, Open Library, OpenReads, LibraryThing, Hardcover, Fable, "
    "Libby Timeline, BibTeX (.bib), or RIS (.ris) export format, or include Title and Author columns"
)
STORYGRAPH_IDENTIFYING_HEADERS = frozenset(
    {"read status", "isbn/uid", "star rating", "last date read", "dates read"}
)
STORYGRAPH_DISTINCTIVE_HEADERS = frozenset(
    {"isbn/uid", "last date read", "dates read", "contributors", "format"}
)
STORYGRAPH_NON_NATIVE_CUSTOM_HEADERS = frozenset(
    {"rating", "date read", "date_read", "isbn13", "isbn", "stars", "score"}
)
BOOKWYRM_IDENTIFYING_HEADERS = frozenset(
    {
        "author_text",
        "author text",
        "inventaire_id",
        "review_cw",
        "openlibrary_key",
        "goodreads_key",
        "librarything_key",
        "shelf_name",
        "stopped_dates",
        "stopped_date",
        "stopped date",
        "stopped_reading",
    }
)
LIBRARYTHING_AUTHOR_HEADERS = frozenset(
    {
        "primary author",
        "primary_author",
        "author (first, last)",
        "author (last, first)",
        "other authors",
        "secondary author",
    }
)
LIBRARYTHING_IDENTIFYING_HEADERS = frozenset(
    {
        "collections",
        "collection",
        "bcid",
        "ddc",
        "lcc",
        "dewey decimal",
        "isbns",
        "date entered",
        "entry date",
        "date acquired",
        "date ended",
        "sort character",
    }
)
OPENLIBRARY_IDENTIFYING_HEADERS = frozenset(
    {
        "work id",
        "work_id",
        "edition id",
        "edition_id",
        "edition count",
        "edition_count",
        "bookshelf",
        "my ratings",
        "my_ratings",
        "ratingsdate",
        "ratings date",
        "ratings_date",
        "rating date",
        "first publish year",
        "first_publish_year",
    }
)
OPENREADS_IDENTIFYING_HEADERS = frozenset(
    {
        "olid",
        "my_review",
        "book_format",
        "book format",
        "book_type",
        "book type",
        "finish_date",
        "finish date",
        "start_date",
        "start date",
        "readings",
        "finish_date_0",
        "start_date_0",
    }
)
GOODREADS_STRICT_EXCLUSIVE_HEADERS = frozenset(
    {
        "exclusive shelf",
        "my rating",
        "author l-f",
        "bookshelves with positions",
        "additional authors",
        "book id",
        "average rating",
        "number of pages",
        "original publication year",
        "read count",
        "owned copies",
        "my review",
    }
)
GOODREADS_EXCLUSIVE_HEADERS = GOODREADS_STRICT_EXCLUSIVE_HEADERS | frozenset(
    {
        "date read",
        "date_read",
        "isbn13",
    }
)
GOODREADS_IDENTIFYING_HEADERS = GOODREADS_EXCLUSIVE_HEADERS | frozenset({"bookshelves"})
GOODREADS_CUSTOM_ALIAS_CONFLICT_HEADERS = frozenset(
    {"status", "read status", "bookshelf", "state", "star rating", "stars", "score"}
)
HARDCOVER_IDENTIFYING_HEADERS = frozenset(
    {
        "hardcover id",
        "hardcover_id",
        "date finished",
        "date_finished",
        "date started",
        "date_started",
        "isbn 13",
        "isbn 10",
        "reading format",
        "reading_format",
    }
)
FABLE_IDENTIFYING_HEADERS = frozenset(
    {
        "date_finished",
        "date_started",
        "num_pages",
        "date_published",
    }
)
CALIBRE_EXCLUSIVE_HEADERS = frozenset(
    {
        "author_sort",
        "author sort",
        "title_sort",
        "title sort",
        "series_index",
        "series index",
        "library_name",
        "library name",
        "ondevice",
        "on device",
        "uuid",
    }
)
CALIBRE_IDENTIFYING_HEADERS = CALIBRE_EXCLUSIVE_HEADERS | frozenset(
    {
        "pubdate",
        "timestamp",
        "identifiers",
        "formats",
        "isbn",
        "rating",
        "tags",
        "comments",
        "size",
    }
)
CUSTOM_CSV_TITLE_HEADERS: tuple[str, ...] = ("title", "book", "book title")
CUSTOM_CSV_AUTHOR_HEADERS: tuple[str, ...] = ("author", "authors", "writer", "creator")
CUSTOM_CSV_RATING_HEADERS: tuple[str, ...] = ("rating", "star rating", "stars", "score")
CUSTOM_CSV_STATUS_HEADERS: tuple[str, ...] = (
    "status",
    "read status",
    "shelf",
    "bookshelf",
    "state",
)
CUSTOM_CSV_READ_DATE_HEADERS: tuple[str, ...] = (
    "date read",
    "date_read",
    "date finished",
    "date_finished",
    "finished",
    "timestamp",
)
CUSTOM_CSV_ISBN_HEADERS: tuple[str, ...] = (
    "isbn13",
    "isbn 13",
    "isbn_13",
    "isbn",
    "isbn10",
)
CUSTOM_CSV_TAG_HEADERS: tuple[str, ...] = (
    "tags",
    "tag",
    "shelves",
    "bookshelves",
)
CUSTOM_CSV_BOOKWARD_ID_HEADERS: tuple[str, ...] = (
    "bookward id",
    "bookward_id",
)
VALID_CONFLICT_MODES: frozenset[str] = frozenset({"merge", "fill_missing", "replace"})
CUSTOM_CSV_COLUMN_MAP_TARGETS: dict[str, str] = {
    "title": "title",
    "author": "author",
    "bookward_id": "bookward id",
    "rating": "rating",
    "status": "status",
    "date_read": "date read",
    "isbn": "isbn",
    "tags": "tags",
    "review": "review",
    "notes": "notes",
    "page_count": "pages",
    "owned": "owned",
    "format": "format",
    "narrator": "narrator",
    "translator": "translator",
    "original_language": "original language",
    "country": "country",
    "moods": "moods",
    "pace": "pace",
    "shelf_location": "shelf location",
    "recommended_by": "recommended by",
    "publisher": "publisher",
    "imprint": "imprint",
}
_BOOKWARD_READ_ID_RE = re.compile(r"^read:(\d+)$", re.IGNORECASE)


def _normalize_conflict_mode(mode: str | None) -> str:
    normalized = (mode or "merge").strip().lower()
    if normalized not in VALID_CONFLICT_MODES:
        raise ValueError(
            "conflict_mode must be one of 'merge', 'fill_missing', or 'replace'"
        )
    return normalized


def _parse_bookward_read_id(value: object) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool):
        return value if value > 0 else None
    raw = str(value or "").strip()
    if not raw:
        return None
    if raw.startswith("'"):
        raw = raw[1:].strip()
    match = _BOOKWARD_READ_ID_RE.match(raw)
    if not match:
        return None
    parsed = int(match.group(1))
    return parsed if parsed > 0 else None


def _suggest_column_target(raw_header: str) -> str:
    norm = _normalize_header_name(raw_header)
    if not norm:
        return ""
    if norm in CUSTOM_CSV_BOOKWARD_ID_HEADERS:
        return "bookward_id"
    if norm in CUSTOM_CSV_TITLE_HEADERS or norm in {"book name", "book_name", "name"}:
        return "title"
    if norm in CUSTOM_CSV_AUTHOR_HEADERS or norm in {"creator name", "creator_name", "author name", "author_name"}:
        return "author"
    if norm in CUSTOM_CSV_RATING_HEADERS or norm in {"my score", "my_score", "my rating", "my_rating"}:
        return "rating"
    if norm in CUSTOM_CSV_STATUS_HEADERS or norm in {"reading status", "reading_status"}:
        return "status"
    if norm in CUSTOM_CSV_READ_DATE_HEADERS or norm in {"completed", "date completed", "date_completed"}:
        return "date_read"
    if norm in CUSTOM_CSV_ISBN_HEADERS or norm in {"isbn-13", "isbn-10", "ean", "ean13"}:
        return "isbn"
    if norm in CUSTOM_CSV_TAG_HEADERS or norm in {"genres", "genre", "categories", "category", "labels"}:
        return "tags"
    if norm in {"review", "my review", "my_review"}:
        return "review"
    if norm in {"note", "notes", "private notes", "private_notes"}:
        return "notes"
    if norm in {"pages", "page count", "page_count", "number of pages", "num_pages"}:
        return "page_count"
    if norm in {"owned", "own", "owned copies"}:
        return "owned"
    if norm in {"format", "book format", "book_format", "binding"}:
        return "format"
    if norm in {"narrator", "narrators"}:
        return "narrator"
    if norm in {"translator", "translators"}:
        return "translator"
    if norm in {"original language", "original_language", "language"}:
        return "original_language"
    if norm in {"country", "author country", "author_country"}:
        return "country"
    if norm in {"mood", "moods"}:
        return "moods"
    if norm in {"pace", "pacing"}:
        return "pace"
    if norm in {"shelf location", "shelf_location", "location"}:
        return "shelf_location"
    if norm in {"recommended by", "recommended_by"}:
        return "recommended_by"
    if norm in CSV_PUBLISHER_HEADERS:
        return "publisher"
    if norm in CSV_IMPRINT_HEADERS:
        return "imprint"
    # Soft substring fallbacks for arbitrary tracker exports
    if "bookward" in norm and "id" in norm:
        return "bookward_id"
    if "title" in norm or ("book" in norm and "name" in norm):
        return "title"
    if "author" in norm or "creator" in norm or "writer" in norm:
        return "author"
    if "rating" in norm or "score" in norm or "star" in norm:
        return "rating"
    if "isbn" in norm:
        return "isbn"
    if "tag" in norm or "shelf" in norm or "shelves" in norm:
        return "tags"
    if "status" in norm:
        return "status"
    if "date" in norm and ("read" in norm or "finish" in norm or "complet" in norm):
        return "date_read"
    if "review" in norm:
        return "review"
    if "note" in norm:
        return "notes"
    if "page" in norm:
        return "page_count"
    return ""


def _suggest_column_map(raw_headers: Sequence[str]) -> dict[str, str]:
    suggested: dict[str, str] = {}
    used_targets: set[str] = set()
    for raw_header in raw_headers:
        header = str(raw_header or "").strip()
        if not header or header in suggested:
            continue
        target = _suggest_column_target(header)
        if target and target not in used_targets:
            suggested[header] = target
            used_targets.add(target)
    return suggested


def _parse_and_validate_column_map(
    raw_column_map: Mapping[str, Any] | str | None,
    raw_headers: Sequence[str] | None = None,
) -> dict[str, str] | None:
    if raw_column_map is None:
        return None
    parsed_obj: Any = raw_column_map
    if isinstance(raw_column_map, str):
        stripped = raw_column_map.strip()
        if not stripped:
            return None
        try:
            parsed_obj = json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise ValueError("column_map must be valid JSON") from exc
    if not isinstance(parsed_obj, Mapping):
        raise ValueError("column_map must be a JSON object mapping CSV headers to Bookward fields")
    validated: dict[str, str] = {}
    for raw_key, raw_target in parsed_obj.items():
        if not isinstance(raw_key, str) or not raw_key.strip():
            raise ValueError("column_map keys must be non-empty CSV header names")
        key = raw_key.strip()
        if raw_target is None:
            continue
        if not isinstance(raw_target, str):
            raise ValueError(f"Invalid column_map target for '{key}'")
        target = raw_target.strip().lower()
        if not target or target == "ignore":
            continue
        if target not in CUSTOM_CSV_COLUMN_MAP_TARGETS:
            raise ValueError(f"Unknown column_map target field '{raw_target}'")
        validated[key] = target
    if "title" not in validated.values():
        raise ValueError("column_map must map at least one CSV column to 'title'")
    if raw_headers is not None:
        header_lookup = {_normalize_header_name(h) for h in raw_headers if str(h or "").strip()}
        title_matched = any(
            target == "title" and _normalize_header_name(col) in header_lookup
            for col, target in validated.items()
        )
        if not title_matched:
            raise ValueError("column_map 'title' column was not found in CSV headers")
    return validated


def _open_tabular_rows_for_mapping(
    text: str,
    *,
    filename: str | None = None,
) -> tuple[list[str], list[list[str]]]:
    first_line = next((line for line in text.splitlines() if line.strip()), "")
    delimiters = tuple(
        sorted(
            (",", "\t", ";"),
            key=lambda candidate: first_line.count(candidate),
            reverse=True,
        )
    )
    best_headers: list[str] = []
    best_rows: list[list[str]] = []
    for delimiter in delimiters:
        if delimiter != "," and delimiter not in first_line:
            continue
        row_iter = csv.reader(io.StringIO(text), delimiter=delimiter)
        raw_headers = next(row_iter, None)
        if not raw_headers:
            continue
        cleaned_headers = [str(cell or "").strip() for cell in raw_headers]
        if not any(cleaned_headers):
            continue
        rows = list(row_iter)
        if len(cleaned_headers) >= 2:
            return cleaned_headers, rows
        if not best_headers:
            best_headers = cleaned_headers
            best_rows = rows
    ext = (filename or "").strip().lower()
    has_non_empty_row = any(
        any(str(cell or "").strip() for cell in row) for row in best_rows
    )
    if (
        not best_headers
        or (len(best_headers) < 2 and not has_non_empty_row)
        or (ext.endswith((".bib", ".bibtex", ".ris")) and len(best_headers) < 2)
    ):
        raise ValueError(SUPPORTED_IMPORT_FORMATS_ERROR)
    return best_headers, best_rows


def _collect_column_samples(
    raw_headers: Sequence[str],
    rows: Sequence[Sequence[object]],
    *,
    max_samples: int = 3,
) -> tuple[list[dict[str, Any]], int]:
    samples_by_idx: list[list[str]] = [[] for _ in raw_headers]
    total_rows = 0
    for raw_cells in rows:
        if not any(str(cell or "").strip() for cell in raw_cells):
            continue
        total_rows += 1
        for idx in range(len(raw_headers)):
            if len(samples_by_idx[idx]) >= max_samples:
                continue
            cell_val = str(raw_cells[idx] if idx < len(raw_cells) else "").strip()
            if cell_val:
                samples_by_idx[idx].append(cell_val[:160])
    suggested = _suggest_column_map(raw_headers)
    sample_columns: list[dict[str, Any]] = []
    for idx, raw_header in enumerate(raw_headers):
        header = str(raw_header or "").strip()
        if not header:
            continue
        sample_columns.append(
            {
                "header": header,
                "samples": samples_by_idx[idx],
                "suggested_field": suggested.get(header, ""),
            }
        )
    return sample_columns, total_rows


def _detect_present_fields(
    header_set: set[str],
    applied_column_map: Mapping[str, str] | None,
) -> frozenset[str]:
    if applied_column_map is not None:
        return frozenset(applied_column_map.values())
    present: set[str] = set()
    if header_set & frozenset(CUSTOM_CSV_TITLE_HEADERS):
        present.add("title")
    if header_set & frozenset(CUSTOM_CSV_AUTHOR_HEADERS):
        present.add("author")
    if header_set & frozenset(CUSTOM_CSV_BOOKWARD_ID_HEADERS):
        present.add("bookward_id")
    if header_set & (frozenset(CUSTOM_CSV_RATING_HEADERS) | {"my rating", "my_rating"}):
        present.add("rating")
    if header_set & (frozenset(CUSTOM_CSV_STATUS_HEADERS) | {"exclusive shelf", "read status"}):
        present.add("status")
    if header_set & (frozenset(CUSTOM_CSV_READ_DATE_HEADERS) | {"last date read"}):
        present.add("date_read")
    if header_set & frozenset(CUSTOM_CSV_ISBN_HEADERS):
        present.add("isbn")
    if header_set & frozenset(CUSTOM_CSV_TAG_HEADERS):
        present.add("tags")
    if header_set & {"review", "my review", "my_review"}:
        present.add("review")
    if header_set & {"note", "notes", "private notes", "private_notes"}:
        present.add("notes")
    if header_set & {"number of pages", "num_pages", "pages", "page_count", "page count"}:
        present.add("page_count")
    if header_set & {"owned", "owned?", "owned copies"}:
        present.add("owned")
    if header_set & {"format", "book format", "book_format", "binding"}:
        present.add("format")
    if header_set & {"narrator", "narrators"}:
        present.add("narrator")
    if header_set & {"translator", "translators"}:
        present.add("translator")
    if header_set & {"original language", "original_language", "language"}:
        present.add("original_language")
    if header_set & {"country", "author country", "author_country"}:
        present.add("country")
    if header_set & {"mood", "moods"}:
        present.add("moods")
    if header_set & {"pace", "pacing"}:
        present.add("pace")
    if header_set & {"shelf location", "shelf_location"}:
        present.add("shelf_location")
    if header_set & {"acquisition source", "acquisition_source"}:
        present.add("acquisition_source")
    if header_set & {"acquired at", "acquired_at"}:
        present.add("acquired_at")
    if header_set & {"purchase price", "purchase_price"}:
        present.add("purchase_price")
    if header_set & {"recommended by", "recommended_by"}:
        present.add("recommended_by")
    if header_set & frozenset(CSV_PUBLISHER_HEADERS):
        present.add("publisher")
    if header_set & frozenset(CSV_IMPRINT_HEADERS):
        present.add("imprint")
    if header_set & {"copy condition", "copy_condition"}:
        present.add("copy_condition")
    if header_set & {"inventory status", "inventory_status"}:
        present.add("inventory_status")
    if header_set & {"last verified at", "last_verified_at"}:
        present.add("last_verified_at")
    return frozenset(present)
SHELF_CAPABLE_HEADERS_BY_SOURCE: dict[str, frozenset[str]] = {
    "goodreads_csv": frozenset({"exclusive shelf", "shelf"}),
    "storygraph_csv": frozenset({"read status"}),
    "bookwyrm_csv": frozenset(
        {
            "shelf_name",
            "shelf",
            "shelves",
            "read_status",
            "status",
            "stopped_dates",
            "stopped_date",
            "stopped date",
            "stopped_reading",
        }
    ),
    "openlibrary_csv": frozenset({"bookshelf", "shelf", "reading log", "reading_log", "status"}),
    "openreads_csv": frozenset({"status", "tags"}),
    "calibre_csv": frozenset(
        {
            "tags",
            "#status",
            "#read_status",
            "read_status",
            "read status",
            "status",
            "#shelf",
            "shelf",
            "exclusive shelf",
            "#read",
            "read",
        }
    ),
    "calibre_db": frozenset(
        {
            "tags",
            "#status",
            "#read_status",
            "read_status",
            "read status",
            "status",
            "#shelf",
            "shelf",
            "exclusive shelf",
            "#read",
            "read",
        }
    ),
    "librarything_tsv": frozenset(
        {"collections", "collection", "tags", "to read", "currently reading", "wishlist"}
    ),
    "hardcover_csv": frozenset({"status", "read status", "shelf"}),
    "fable_csv": frozenset({"bookshelves"}),
    "custom_csv": frozenset(CUSTOM_CSV_STATUS_HEADERS),
    "epub_metadata": frozenset({"status", "tags"}),
    LIBBY_TIMELINE_SOURCE: LIBBY_ACTIVITY_HEADERS,
}
_COMPLETED_STATUS_VALUES = frozenset(
    {
        "read",
        "already read",
        "already-read",
        "already_read",
        "finished",
        "completed",
        "read but unowned",
    }
)
_TO_READ_STATUS_VALUES = frozenset(
    {
        "to-read",
        "to read",
        "to_read",
        "want to read",
        "want-to-read",
        "want_to_read",
        "for later",
        "for-later",
        "for_later",
        "wishlist",
        "tbr",
        "plan to read",
        "plan-to-read",
        "plan_to_read",
        "planned",
    }
)
_CURRENTLY_READING_STATUS_VALUES = frozenset(
    {
        "currently-reading",
        "currently reading",
        "currently_reading",
        "reading",
        "in progress",
        "in-progress",
        "in_progress",
    }
)
_ABANDONED_STATUS_VALUES = frozenset(
    {
        "abandoned",
        "did-not-finish",
        "did not finish",
        "did_not_finish",
        "dnf",
        "stopped-reading",
        "stopped reading",
        "stopped_reading",
        "unfinished",
        "dropped",
    }
)
_UNREAD_STATUS_VALUES = frozenset(
    {
        "unread",
        "not read",
        "not-read",
        "not_read",
        "paused",
    }
)
_BUILTIN_STATUS_TAG_VALUES = (
    _COMPLETED_STATUS_VALUES
    | _TO_READ_STATUS_VALUES
    | _CURRENTLY_READING_STATUS_VALUES
    | _ABANDONED_STATUS_VALUES
    | _UNREAD_STATUS_VALUES
)
_CALIBRE_GENRE_TAGS = frozenset(
    {
        "fiction",
        "nonfiction",
        "non-fiction",
        "science fiction",
        "sci-fi",
        "fantasy",
        "mystery",
        "romance",
        "horror",
        "biography",
        "history",
        "poetry",
    }
)
_TRUTHY_BOOL_VALUES = frozenset({"true", "yes", "1", "y"})
_FALSY_BOOL_VALUES = frozenset({"false", "no", "0", "n"})
_STORYGRAPH_AUTHOR_SUFFIXES = frozenset(
    {"jr", "sr", "ii", "iii", "iv", "v", "vi", "vii", "viii"}
)
_SURNAME_PARTICLES = frozenset(
    {"da", "de", "del", "della", "di", "du", "la", "le", "st", "st.", "van", "von"}
)
_STORYGRAPH_ISBN_CANDIDATE_RE = re.compile(r"^[0-9\s-]+[0-9Xx]?$")
_CALIBRE_STAR_GLYPH_RE = re.compile(r"^[★☆½\s]+$")
_DECIMAL_COMMA_RATING_RE = re.compile(r"^[+-]?\d+,\d+$")
_UTF32_BOM_PREFIXES = (b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")
_UTF16_BOM_PREFIXES = (b"\xff\xfe", b"\xfe\xff")
_BINARY_TABULAR_MAGIC_PREFIXES = (
    b"PK\x03\x04",
    b"PK\x05\x06",
    b"PK\x07\x08",
    b"%PDF",
    b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",
)
_GOODREADS_ABANDONED_SHELF_TOKENS = frozenset(
    {"dnf", "dnfed", "abandon", "abandoned", "unfinished"}
)
_GOODREADS_ABANDONED_SHELF_PHRASES = (
    "did not finish",
    "didnt finish",
    "didn t finish",
)


def _normalize_header_name(name: object) -> str:
    if name is None:
        return ""
    cleaned = str(name).strip()
    if len(cleaned) >= 2 and cleaned[0] == "'" and cleaned[-1] == "'":
        cleaned = cleaned[1:-1].strip()
    return re.sub(r"\s+", " ", cleaned).casefold()


def _detect_csv_source(fieldnames) -> str:
    headers = {_normalize_header_name(name) for name in (fieldnames or ()) if name is not None}
    headers.discard("")
    if "title" in headers:
        has_author_col = bool(headers & {"author", "authors"})
        has_hardcover_id = bool(headers & {"hardcover id", "hardcover_id"})
        if (
            has_author_col
            and "status" in headers
            and "shortlist position" in headers
            and "exclude from recommendations" in headers
        ):
            return "custom_csv"
        if is_libby_timeline_csv_headers(headers):
            return LIBBY_TIMELINE_SOURCE
        if "author_text" in headers or "author text" in headers or (
            has_author_col and (headers & BOOKWYRM_IDENTIFYING_HEADERS)
        ):
            return "bookwyrm_csv"
        if (headers & LIBRARYTHING_AUTHOR_HEADERS) or (
            has_author_col and (headers & LIBRARYTHING_IDENTIFYING_HEADERS)
        ):
            return "librarything_tsv"
        if (
            "authors" in headers
            and (headers & STORYGRAPH_IDENTIFYING_HEADERS)
            and not (headers & CALIBRE_EXCLUSIVE_HEADERS)
            and (
                (headers & STORYGRAPH_DISTINCTIVE_HEADERS)
                or not (headers & HARDCOVER_IDENTIFYING_HEADERS)
            )
            and not (
                (headers & STORYGRAPH_NON_NATIVE_CUSTOM_HEADERS)
                and not (headers & STORYGRAPH_DISTINCTIVE_HEADERS)
            )
        ):
            return "storygraph_csv"
        if has_author_col and (headers & OPENLIBRARY_IDENTIFYING_HEADERS):
            return "openlibrary_csv"
        if (
            has_author_col
            and not (headers & GOODREADS_EXCLUSIVE_HEADERS)
            and not has_hardcover_id
            and (
                (
                    "bookshelves" in headers
                    and (headers & (FABLE_IDENTIFYING_HEADERS | {"rating", "isbn", "review"}))
                )
                or (
                    (headers & {"num_pages", "date_published"})
                    and (headers & {"date_finished", "date_started"})
                )
            )
        ):
            return "fable_csv"
        if has_author_col and not has_hardcover_id and (headers & OPENREADS_IDENTIFYING_HEADERS):
            return "openreads_csv"
        # Status plus date added is a weak signal, so any marker of another
        # tracker wins. Tags alone aren't one: Calibre ratings get halved.
        has_other_tracker_marker = bool(headers & GOODREADS_STRICT_EXCLUSIVE_HEADERS) or (
            "authors" in headers
            and (
                bool(headers & {"pubdate", "identifiers", "formats"})
                or any(header.startswith("#") for header in headers)
            )
        )
        if (
            has_author_col
            and not (headers & CALIBRE_EXCLUSIVE_HEADERS)
            and (
                (headers & HARDCOVER_IDENTIFYING_HEADERS)
                or (
                    "status" in headers
                    and ("date added" in headers or "date_added" in headers)
                    and not has_other_tracker_marker
                )
            )
        ):
            return "hardcover_csv"
        if "authors" in headers and (
            (headers & CALIBRE_EXCLUSIVE_HEADERS)
            or (headers & {"pubdate", "identifiers", "formats", "tags"})
            or any(header.startswith("#") for header in headers)
        ):
            return "calibre_csv"
        if (
            "author" in headers
            and (headers & GOODREADS_EXCLUSIVE_HEADERS)
            and not (
                (headers & GOODREADS_CUSTOM_ALIAS_CONFLICT_HEADERS)
                and not (headers & (GOODREADS_STRICT_EXCLUSIVE_HEADERS | {"bookshelves"}))
            )
        ):
            return "goodreads_csv"
    if (headers & frozenset(CUSTOM_CSV_TITLE_HEADERS)) and (
        (headers & frozenset(CUSTOM_CSV_AUTHOR_HEADERS))
        or (headers & frozenset(CUSTOM_CSV_BOOKWARD_ID_HEADERS))
    ):
        return "custom_csv"
    raise ValueError(SUPPORTED_IMPORT_FORMATS_ERROR)


def _open_tabular_rows(text: str) -> tuple[list[str], str, object]:
    first_line = next((line for line in text.splitlines() if line.strip()), "")
    delimiters = tuple(
        sorted(
            (",", "\t", ";"),
            key=lambda candidate: first_line.count(candidate),
            reverse=True,
        )
    )
    for delimiter in delimiters:
        row_iter = csv.reader(io.StringIO(text), delimiter=delimiter)
        raw_headers = next(row_iter, None)
        if not raw_headers:
            continue
        try:
            source = _detect_csv_source(raw_headers)
        except ValueError:
            continue
        normalized_headers = [_normalize_header_name(name) for name in raw_headers]
        return normalized_headers, source, row_iter
    raise ValueError(SUPPORTED_IMPORT_FORMATS_ERROR)


def _split_author_contributors(value: object) -> tuple[str, str]:
    raw = str(value or "").strip()
    if not raw:
        return "", ""
    if "&" in raw or ";" in raw or "|" in raw:
        contributors = [part.strip() for part in re.split(r"\s*[&;|]\s*", raw) if part.strip()]
    else:
        comma_parts = [part.strip() for part in raw.split(",") if part.strip()]
        contributors = []
        index = 0
        while index < len(comma_parts):
            current = comma_parts[index]
            if (
                index + 1 < len(comma_parts)
                and comma_parts[index + 1].rstrip(".").casefold() in _STORYGRAPH_AUTHOR_SUFFIXES
            ):
                current = f"{current}, {comma_parts[index + 1]}"
                index += 2
            else:
                index += 1
            contributors.append(current)
    if not contributors:
        return "", ""
    primary = contributors[0][:300]
    additional = ", ".join(contributors[1:])[:500]
    return primary, additional


_TRAILING_ROLE_NOTES_RE = re.compile(r"(?:\s*\([^()]+\))+\s*$")


def _detach_trailing_role_notes(raw: str) -> tuple[str, str]:
    """Detach trailing parenthetical role notes so comma inversion never splits around them."""

    if not raw or not raw.endswith(")"):
        return raw, ""
    match = _TRAILING_ROLE_NOTES_RE.search(raw)
    if not match:
        return raw, ""
    role_block = match.group(0)
    # Only detach when every trailing parenthetical is a recognized primary or secondary role note.
    from .identity import _PAREN_GROUP_RE, _classify_role_paren

    groups = _PAREN_GROUP_RE.findall(role_block)
    if not groups or any(_classify_role_paren(group) is None for group in groups):
        return raw, ""
    core = raw[: match.start()].strip()
    if not core:
        return raw, ""
    normalized_roles = " ".join(f"({group.strip()})" for group in groups)
    return core, f" {normalized_roles}"


def _looks_like_librarything_inverted_single(raw: str) -> bool:
    core, _role_suffix = _detach_trailing_role_notes(raw.strip())
    if "," not in core or "(" in core:
        return False
    parts = [part.strip() for part in core.split(",") if part.strip()]
    if len(parts) == 3 and (
        parts[2].rstrip(".").casefold() in _STORYGRAPH_AUTHOR_SUFFIXES
        or parts[1].rstrip(".").casefold() in _STORYGRAPH_AUTHOR_SUFFIXES
    ):
        return True
    if len(parts) != 2:
        return False
    if parts[1].rstrip(".").casefold() in _STORYGRAPH_AUTHOR_SUFFIXES:
        return True
    left_words = parts[0].split()
    right_words = parts[1].split()
    surname_ok = (
        len(left_words) == 1
        or (len(left_words) == 2 and left_words[0].casefold() in _SURNAME_PARTICLES)
    )
    given_ok = (
        len(right_words) == 1
        or any(len(word.rstrip(".")) == 1 for word in right_words)
    )
    return surname_ok and given_ok


def _flip_last_first_author(value: object) -> str:
    raw = str(value or "").strip()
    if not raw or "," not in raw:
        return raw[:300]
    core, role_suffix = _detach_trailing_role_notes(raw)
    if "," not in core:
        return f"{core}{role_suffix}"[:300]
    parts = [part.strip() for part in core.split(",") if part.strip()]
    if len(parts) == 2:
        if parts[1].rstrip(".").casefold() in _STORYGRAPH_AUTHOR_SUFFIXES:
            return f"{parts[0]}, {parts[1]}{role_suffix}"[:300]
        return f"{parts[1]} {parts[0]}{role_suffix}"[:300]
    if len(parts) == 3 and parts[2].rstrip(".").casefold() in _STORYGRAPH_AUTHOR_SUFFIXES:
        return f"{parts[1]} {parts[0]}, {parts[2]}{role_suffix}"[:300]
    if len(parts) == 3 and parts[1].rstrip(".").casefold() in _STORYGRAPH_AUTHOR_SUFFIXES:
        return f"{parts[2]} {parts[0]}, {parts[1]}{role_suffix}"[:300]
    return raw[:300]


def _calibre_authors(authors_raw: str, author_sort_raw: str) -> tuple[str, str]:
    raw = authors_raw.strip()
    if not raw and author_sort_raw.strip():
        parts = [
            _flip_last_first_author(part)
            for part in re.split(r"\s*[&;|]\s*", author_sort_raw)
            if part.strip()
        ]
        if not parts:
            return "", ""
        return parts[0][:300], ", ".join(parts[1:])[:500]
    if "&" in raw or ";" in raw or "|" in raw:
        parts = [
            _flip_last_first_author(part)
            for part in re.split(r"\s*[&;|]\s*", raw)
            if part.strip()
        ]
        if not parts:
            return "", ""
        return parts[0][:300], ", ".join(parts[1:])[:500]
    if "," in raw:
        if author_sort_raw.strip() and raw.casefold() == author_sort_raw.strip().casefold():
            return _flip_last_first_author(raw), ""
        parts = [part.strip() for part in raw.split(",") if part.strip()]
        if len(parts) == 3 and (
            parts[1].rstrip(".").casefold() in _STORYGRAPH_AUTHOR_SUFFIXES
            or parts[2].rstrip(".").casefold() in _STORYGRAPH_AUTHOR_SUFFIXES
        ):
            return _flip_last_first_author(raw), ""
        if len(parts) == 2 and parts[1].rstrip(".").casefold() not in _STORYGRAPH_AUTHOR_SUFFIXES:
            left_words = parts[0].split()
            right_words = parts[1].split()
            looks_like_last_first = (
                len(left_words) == 1
                or (len(left_words) == 2 and left_words[0].casefold() in _SURNAME_PARTICLES)
            ) and (
                len(right_words) == 1
                or any(len(word.rstrip(".")) == 1 and word.endswith(".") for word in right_words)
            )
            if looks_like_last_first:
                return f"{parts[1]} {parts[0]}"[:300], ""
    return _split_author_contributors(raw)


_STORYGRAPH_AUTHOR_ROLE_RE = re.compile(r"\(([^)]*)\)")
_STORYGRAPH_COAUTHOR_ROLES = frozenset({"author", "co-author", "coauthor", "writer"})
_CONTRIBUTOR_NARRATOR_ROLES = frozenset({"narrator", "reader", "performer"})
_CONTRIBUTOR_TRANSLATOR_ROLES = frozenset({"translator"})
_CONTRIBUTOR_PREFIX_ROLE_RE = re.compile(
    r"^\s*(narrator|reader|performer|translator)\s*:\s*(.+?)\s*$",
    re.IGNORECASE,
)


def _extract_contributor_roles(candidate: str) -> tuple[str, set[str]]:
    roles: set[str] = set()
    working = str(candidate or "").strip()
    prefix_match = _CONTRIBUTOR_PREFIX_ROLE_RE.match(working)
    if prefix_match:
        roles.add(prefix_match.group(1).strip().casefold())
        working = prefix_match.group(2).strip()
    for match in _STORYGRAPH_AUTHOR_ROLE_RE.findall(working):
        for token in re.split(r"[,;/&]+", match):
            cleaned_role = token.strip().casefold()
            if cleaned_role:
                roles.add(cleaned_role)
    cleaned_name = re.sub(r"\s*\([^)]*\)\s*", " ", working)
    cleaned_name = re.sub(r"\s+", " ", cleaned_name).strip()
    return cleaned_name, roles


def _parse_csv_contributor_list(value: object) -> list[str]:
    text = str(value or "").strip()
    if not text:
        return []
    parts: list[str] = []
    for segment in re.split(r"\s*[;|]\s*", text):
        parts.extend(_split_storygraph_author_list(segment))
    return parts


def _librarything_authors_and_roles(
    row_map: dict[str, str],
) -> tuple[str, str, str | None, str | None]:
    first_last = row_map.get("author (first, last)", "")
    if first_last:
        primary = first_last[:300]
    else:
        raw_primary = (
            row_map.get("primary author")
            or row_map.get("primary_author")
            or row_map.get("author (last, first)")
            or row_map.get("author")
            or row_map.get("authors")
            or ""
        )
        primary = _flip_last_first_author(raw_primary)
    secondary_raw = row_map.get("other authors") or row_map.get("secondary author") or ""
    if not secondary_raw:
        return primary, "", None, None
    if ";" in secondary_raw or "|" in secondary_raw or "&" in secondary_raw:
        raw_parts = re.split(r"\s*[;|&]\s*", secondary_raw)
    elif _looks_like_librarything_inverted_single(secondary_raw):
        raw_parts = [secondary_raw]
    else:
        sec_primary, sec_rest = _split_author_contributors(secondary_raw)
        raw_parts = [part for part in (sec_primary, sec_rest) if part]
    secondary_parts: list[str] = []
    narrators: list[str] = []
    translators: list[str] = []
    for part in raw_parts:
        role_name, roles = _extract_contributor_roles(part)
        if role_name and (roles & (_CONTRIBUTOR_NARRATOR_ROLES | _CONTRIBUTOR_TRANSLATOR_ROLES)):
            flipped_role_name = _flip_last_first_author(role_name)
            if flipped_role_name:
                if roles & _CONTRIBUTOR_NARRATOR_ROLES:
                    narrators.append(flipped_role_name)
                if roles & _CONTRIBUTOR_TRANSLATOR_ROLES:
                    translators.append(flipped_role_name)
        # LibraryThing exposes translator/editor credits as "Other Authors";
        # keep their role notes instead of applying StoryGraph's author-only filter.
        cleaned = _clean_storygraph_coauthor(part)
        if not cleaned:
            cleaned = re.sub(
                r"\s*\((?:author|co-author|coauthor|writer)\)\s*$",
                "",
                part,
                flags=re.IGNORECASE,
            )
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        if not cleaned:
            continue
        flipped = _flip_last_first_author(cleaned)
        if flipped:
            secondary_parts.append(flipped)
    return (
        primary,
        ", ".join(secondary_parts)[:500],
        join_contributor_credits(narrators),
        join_contributor_credits(translators),
    )


def _librarything_authors(row_map: dict[str, str]) -> tuple[str, str]:
    primary, secondary, _, _ = _librarything_authors_and_roles(row_map)
    return primary, secondary


def _split_storygraph_author_list(value) -> list[str]:
    parts = [part.strip() for part in str(value or "").split(",") if part.strip()]
    if not parts:
        return []
    merged: list[str] = []
    for part in parts:
        if merged and part.rstrip(".").casefold() in _STORYGRAPH_AUTHOR_SUFFIXES:
            merged[-1] = f"{merged[-1]}, {part}"
        else:
            merged.append(part)
    return merged


def _clean_storygraph_coauthor(candidate: str) -> str:
    roles = [
        match.strip().casefold()
        for match in _STORYGRAPH_AUTHOR_ROLE_RE.findall(candidate)
        if match.strip()
    ]
    if roles and not any(role in _STORYGRAPH_COAUTHOR_ROLES for role in roles):
        return ""
    cleaned = re.sub(r"\s*\([^)]*\)\s*", " ", candidate)
    return re.sub(r"\s+", " ", cleaned).strip()


def _storygraph_authors_and_roles(
    authors_value, contributors_value=None
) -> tuple[str, str, str | None, str | None]:
    author_list = _split_storygraph_author_list(authors_value)
    if not author_list:
        return "", "", None, None
    primary_clean, primary_roles = _extract_contributor_roles(author_list[0])
    primary = primary_clean[:300]
    if not primary:
        return "", "", None, None
    seen = {primary.casefold()}
    secondary: list[str] = []
    narrators: list[str] = []
    translators: list[str] = []
    if primary_roles & _CONTRIBUTOR_NARRATOR_ROLES:
        narrators.append(primary)
    if primary_roles & _CONTRIBUTOR_TRANSLATOR_ROLES:
        translators.append(primary)
    for candidate in (*author_list[1:], *_split_storygraph_author_list(contributors_value)):
        role_name, roles = _extract_contributor_roles(candidate)
        if role_name:
            if roles & _CONTRIBUTOR_NARRATOR_ROLES:
                narrators.append(role_name)
            if roles & _CONTRIBUTOR_TRANSLATOR_ROLES:
                translators.append(role_name)
        cleaned = _clean_storygraph_coauthor(candidate)
        if not cleaned:
            continue
        norm = cleaned.casefold()
        if norm in seen:
            continue
        seen.add(norm)
        secondary.append(cleaned)
    return (
        primary,
        ", ".join(secondary)[:500],
        join_contributor_credits(narrators),
        join_contributor_credits(translators),
    )


def _storygraph_authors(authors_value, contributors_value=None) -> tuple[str, str]:
    primary, secondary, _, _ = _storygraph_authors_and_roles(
        authors_value, contributors_value
    )
    return primary, secondary


def _storygraph_isbn(value) -> str | None:
    cleaned = str(value or "").strip().strip('="').strip()
    if not cleaned or not _STORYGRAPH_ISBN_CANDIDATE_RE.fullmatch(cleaned):
        return None
    return canonical_isbn(cleaned) or None


def _extract_canonical_isbn(*values: object, identifiers: object = "") -> str | None:
    candidates: list[str] = []
    for raw_value in values:
        text = str(raw_value or "").strip()
        if not text:
            continue
        for token in re.split(r"[,;|/]+", text):
            cleaned = token.strip().strip("=\"[]'").strip()
            if cleaned.casefold().startswith("isbn:"):
                cleaned = cleaned[5:].strip()
            if cleaned and _STORYGRAPH_ISBN_CANDIDATE_RE.fullmatch(cleaned):
                candidates.append(cleaned)
    id_text = str(identifiers or "").strip()
    if id_text:
        for token in re.split(r"[,;|]+", id_text):
            cleaned = token.strip().strip("=\"[]'").strip()
            if not cleaned.casefold().startswith("isbn:"):
                continue
            cleaned = cleaned[5:].strip()
            if cleaned and _STORYGRAPH_ISBN_CANDIDATE_RE.fullmatch(cleaned):
                candidates.append(cleaned)
    fallback_isbn13 = ""
    for candidate in candidates:
        valid = canonical_isbn(candidate)
        if not valid:
            continue
        digits = re.sub(r"[^0-9Xx]", "", candidate)
        if len(digits) == 13:
            return valid
        if not fallback_isbn13:
            fallback_isbn13 = valid
    return fallback_isbn13 or None


_OPENLIBRARY_IDENTIFIER_PREFIXES = frozenset(
    {
        "openlibrary",
        "openlibrary_work",
        "openlibrary-work",
        "open_library",
        "olid",
        "ol",
        "work",
        "work_id",
        "uri",
        "url",
    }
)


def _normalize_imported_openlibrary_work_id(candidate: str) -> str:
    cleaned = candidate.strip().strip("=\"[]'").strip()
    if not cleaned:
        return ""
    if cleaned.casefold().startswith(("http://", "https://")):
        try:
            host = (urlparse(cleaned).hostname or "").casefold().rstrip(".")
        except ValueError:
            return ""
        if host not in {"openlibrary.org", "www.openlibrary.org"}:
            return ""
    return book_openlibrary_work_id({"openlibrary_work_id": cleaned})


def _extract_openlibrary_work_id(*values: object, identifiers: object = "") -> str:
    for raw_value in values:
        text = str(raw_value or "").strip()
        if not text:
            continue
        direct = _normalize_imported_openlibrary_work_id(text)
        if direct:
            return direct
        for token in re.split(r"[,;|]+", text):
            work_id = _normalize_imported_openlibrary_work_id(token)
            if work_id:
                return work_id
    id_text = str(identifiers or "").strip()
    if id_text:
        for token in re.split(r"[,;|]+", id_text):
            cleaned = token.strip().strip("=\"[]'").strip()
            if not cleaned:
                continue
            if cleaned.casefold().startswith(("http://", "https://")):
                work_id = _normalize_imported_openlibrary_work_id(cleaned)
                if work_id:
                    return work_id
                continue
            if ":" in cleaned:
                prefix, _, rest = cleaned.partition(":")
                norm_prefix = prefix.strip().casefold()
                rest = rest.strip().strip("=\"[]'").strip()
                if not rest or norm_prefix not in _OPENLIBRARY_IDENTIFIER_PREFIXES:
                    continue
                if norm_prefix in {"uri", "url"} and not (
                    rest.casefold().startswith(("http://", "https://", "/works/"))
                ):
                    continue
                work_id = _normalize_imported_openlibrary_work_id(rest)
                if work_id:
                    return work_id
            else:
                work_id = _normalize_imported_openlibrary_work_id(cleaned)
                if work_id:
                    return work_id
    return ""


def _goodreads_isbn(isbn13_value, isbn_value) -> str | None:
    candidates = []
    for raw in (isbn13_value, isbn_value):
        cleaned = str(raw or "").strip().strip('="').strip()
        if cleaned and _STORYGRAPH_ISBN_CANDIDATE_RE.fullmatch(cleaned):
            candidates.append(cleaned)
    isbn13, _isbn10 = isbn_parts(candidates)
    return isbn13 or None


def _is_abandoned_goodreads_shelf(shelf: str) -> bool:
    lowered = re.sub(r"\s+", " ", shelf.strip()).casefold()
    if not lowered:
        return False
    if lowered in _ABANDONED_STATUS_VALUES:
        return True
    tokens = [token for token in re.split(r"[^a-z0-9]+", lowered) if token]
    if not tokens:
        return False
    if any(token in _GOODREADS_ABANDONED_SHELF_TOKENS for token in tokens):
        return True
    normalized = " ".join(tokens)
    return any(phrase in normalized for phrase in _GOODREADS_ABANDONED_SHELF_PHRASES)


def _csv_read_work_key(title: str, author: str) -> tuple[str, ...]:
    identity = book_identity(title, author)
    title_part, _, author_part = identity.partition("\x1f")
    if title_part and author_part:
        return ("identity", identity)
    return ("literal", title, author)


MAX_READ_REVIEW_LENGTH = 10_000


def normalize_read_review(value: object, *, truncate: bool = False) -> str:
    if value is None:
        return ""
    cleaned = str(value).replace("\r\n", "\n").replace("\r", "\n").strip()
    if truncate and len(cleaned) > MAX_READ_REVIEW_LENGTH:
        return cleaned[:MAX_READ_REVIEW_LENGTH].rstrip()
    return cleaned


def _combine_csv_review_and_notes(review_raw: str, private_notes_raw: str) -> str:
    review = normalize_read_review(review_raw)
    notes = normalize_read_review(private_notes_raw)
    if review and notes:
        if notes in review:
            combined = review
        elif review in notes:
            combined = notes
        else:
            combined = f"{review}\n\n{notes}"
    else:
        combined = review or notes
    return normalize_read_review(combined, truncate=True)


def _merge_edition_page_count(
    existing_pages: object, incoming_pages: object, old_isbn: object,
    incoming_isbn: object, target_isbn: object, *, prefer_incoming: bool,
) -> int | None:
    """Keep pages with their ISBN when two known editions disagree."""
    old_pages = parse_page_count(existing_pages)
    new_pages = parse_page_count(incoming_pages)
    old_id = canonical_isbn(old_isbn)
    new_id = canonical_isbn(incoming_isbn)
    target_id = canonical_isbn(target_isbn)
    # A title-only import cannot correct an identified edition. If an
    # existing read gains its first ISBN, keep any user-supplied length
    # unless the import also supplies the new edition's length.
    if old_id and not new_id:
        return old_pages
    if not old_id and new_id and new_pages is not None:
        return new_pages
    if old_id and new_id and old_id != new_id:
        if target_id == old_id:
            return old_pages
        if target_id == new_id:
            return new_pages
        return None
    if new_pages is not None and (old_pages is None or prefer_incoming):
        return new_pages
    return old_pages


def _merge_csv_read_entry(existing: dict, incoming: dict) -> None:
    existing_day = read_day(existing.get("read_at"))
    incoming_day = read_day(incoming.get("read_at"))

    existing_rating = existing.get("rating")
    incoming_rating = incoming.get("rating")
    if existing_rating is None:
        merged_rating = incoming_rating
    elif incoming_rating is None:
        merged_rating = existing_rating
    elif existing_day is not None and incoming_day is not None and existing_day != incoming_day:
        merged_rating = incoming_rating if incoming_day > existing_day else existing_rating
    elif incoming_day is not None and existing_day is None:
        merged_rating = incoming_rating
    elif existing_day is not None and incoming_day is None:
        merged_rating = existing_rating
    else:
        merged_rating = incoming_rating

    if existing_day is not None and incoming_day is not None:
        merged_read_at = (
            incoming.get("read_at")
            if incoming_day >= existing_day
            else existing.get("read_at")
        )
    elif incoming_day is not None:
        merged_read_at = incoming.get("read_at")
    elif existing_day is not None:
        merged_read_at = existing.get("read_at")
    else:
        merged_read_at = incoming.get("read_at") or existing.get("read_at")

    existing_review = normalize_read_review(existing.get("review"), truncate=True)
    incoming_review = normalize_read_review(incoming.get("review"), truncate=True)
    if not existing_review:
        merged_review = incoming_review
    elif not incoming_review:
        merged_review = existing_review
    elif existing_day is not None and incoming_day is not None and existing_day != incoming_day:
        merged_review = incoming_review if incoming_day > existing_day else existing_review
    elif incoming_day is not None and existing_day is None:
        merged_review = incoming_review
    elif existing_day is not None and incoming_day is None:
        merged_review = existing_review
    else:
        merged_review = incoming_review

    existing["rating"] = merged_rating
    existing["read_at"] = merged_read_at
    existing["review"] = merged_review
    old_isbn = existing.get("isbn")
    incoming_isbn = incoming.get("isbn")
    target_isbn = (
        incoming_isbn if incoming.get("allow_isbn_update") and incoming_isbn
        else old_isbn or incoming_isbn
    )
    existing["page_count"] = _merge_edition_page_count(
        existing.get("page_count"), incoming.get("page_count"),
        old_isbn, incoming_isbn, target_isbn,
        prefer_incoming=(
            (existing_day is not None and incoming_day is not None and incoming_day >= existing_day)
            or (incoming_day is not None and existing_day is None)
        ),
    )
    if incoming.get("additional_authors"):
        existing["additional_authors"] = incoming["additional_authors"]
    if not existing.get("publication_year") and incoming.get("publication_year"):
        existing["publication_year"] = incoming["publication_year"]
    existing_publisher = normalize_publisher(existing.get("publisher"))
    incoming_publisher = normalize_publisher(incoming.get("publisher"))
    existing["publisher"] = existing_publisher or incoming_publisher
    existing_imprint = normalize_imprint(existing.get("imprint"))
    incoming_imprint = normalize_imprint(incoming.get("imprint"))
    existing["imprint"] = existing_imprint or incoming_imprint
    if incoming.get("allow_isbn_update") and incoming.get("isbn"):
        existing["isbn"] = incoming["isbn"]
        existing["allow_isbn_update"] = True
    elif not existing.get("isbn") and incoming.get("isbn"):
        existing["isbn"] = incoming["isbn"]
    incoming_work_id = book_openlibrary_work_id(incoming)
    existing_work_id = book_openlibrary_work_id(existing)
    if incoming_work_id and (
        not existing_work_id
        or (existing_day is not None and incoming_day is not None and incoming_day >= existing_day)
        or (incoming_day is not None and existing_day is None)
        or (existing_day is None and incoming_day is None)
    ):
        existing["openlibrary_work_id"] = incoming_work_id
    elif existing_work_id:
        existing["openlibrary_work_id"] = existing_work_id
    existing["tags"] = normalize_personal_tags(
        [*(existing.get("tags") or ()), *(incoming.get("tags") or ())]
    )
    existing["moods"] = merge_moods(existing.get("moods"), incoming.get("moods"))
    merged_awards: list[dict[str, Any]] = []
    seen_award_keys: set[tuple[str, int | None, str, str]] = set()
    for award_item in (
        *(existing.get("awards") or ()),
        *(incoming.get("awards") or ()),
    ):
        if not isinstance(award_item, Mapping):
            continue
        key = award_dedupe_key(award_item)
        if key in seen_award_keys:
            continue
        seen_award_keys.add(key)
        merged_awards.append(dict(award_item))
    existing["awards"] = merged_awards
    merged_copies: list[dict[str, Any]] = []
    for copy_item in (
        *(existing.get("copies") or ()),
        *(incoming.get("copies") or ()),
    ):
        if isinstance(copy_item, Mapping):
            merged_copies.append(dict(copy_item))
    if merged_copies:
        existing["copies"] = merged_copies
    existing["owned"] = int(bool(existing.get("owned")) or bool(incoming.get("owned")))
    incoming_pace = normalize_pace(incoming.get("pace"))
    existing_pace = normalize_pace(existing.get("pace"))
    if incoming_pace is not None and (
        existing_pace is None
        or (existing_day is not None and incoming_day is not None and incoming_day >= existing_day)
        or (incoming_day is not None and existing_day is None)
    ):
        existing["pace"] = incoming_pace
    else:
        existing["pace"] = existing_pace
    incoming_format = normalize_book_format(incoming.get("book_format"))
    existing_format = normalize_book_format(existing.get("book_format"))
    if incoming_format is not None and (
        existing_format is None
        or (existing_day is not None and incoming_day is not None and incoming_day >= existing_day)
        or (incoming_day is not None and existing_day is None)
    ):
        existing["book_format"] = incoming_format
    else:
        existing["book_format"] = existing_format
    for field_name, normalizer in (
        ("shelf_location", normalize_shelf_location),
        ("acquisition_source", normalize_acquisition_source),
        ("acquired_at", normalize_acquired_at),
        ("purchase_price", normalize_purchase_price),
        ("recommended_by", normalize_recommended_by),
        ("copy_condition", normalize_copy_condition),
    ):
        incoming_val = normalizer(incoming.get(field_name))
        existing_val = normalizer(existing.get(field_name))
        if incoming_val is not None and (
            existing_val is None
            or (
                existing_day is not None
                and incoming_day is not None
                and incoming_day >= existing_day
            )
            or (incoming_day is not None and existing_day is None)
        ):
            existing[field_name] = incoming_val
        else:
            existing[field_name] = existing_val
    existing["inventory_status"], existing["last_verified_at"] = merge_verification(
        (
            normalize_inventory_status(existing.get("inventory_status")),
            normalize_last_verified_at(existing.get("last_verified_at")),
        ),
        (
            normalize_inventory_status(incoming.get("inventory_status")),
            normalize_last_verified_at(incoming.get("last_verified_at")),
        ),
        prefer_incoming_undated=incoming_day is not None
        and (existing_day is None or incoming_day >= existing_day),
    )
    existing_narrator = normalize_contributor_credit(existing.get("narrator"))
    incoming_narrator = normalize_contributor_credit(incoming.get("narrator"))
    existing["narrator"] = existing_narrator or incoming_narrator
    existing_translator = normalize_contributor_credit(existing.get("translator"))
    incoming_translator = normalize_contributor_credit(incoming.get("translator"))
    existing["translator"] = existing_translator or incoming_translator
    existing_lang = normalize_original_language(existing.get("original_language"))
    incoming_lang = normalize_original_language(incoming.get("original_language"))
    existing["original_language"] = existing_lang or incoming_lang
    existing_country = normalize_country(existing.get("country"))
    incoming_country = normalize_country(incoming.get("country"))
    existing["country"] = existing_country or incoming_country

    existing_completions = list(existing.get("completions") or ())
    incoming_completions = list(incoming.get("completions") or ())
    if existing_completions or incoming_completions:
        existing["completions"] = _merge_csv_completions(
            existing_completions, incoming_completions
        )


def _merge_csv_completions(
    existing_completions: list[dict[str, Any]],
    incoming_completions: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Merge per-row completion dicts without duplicating identical read_at dates."""
    merged: list[dict[str, Any]] = []
    by_date: dict[str, dict[str, Any]] = {}
    undated: dict[str, Any] | None = None

    for comp in (*existing_completions, *incoming_completions):
        raw_date = comp.get("read_at")
        date_str = str(raw_date).strip() or None if raw_date is not None else None
        rating = comp.get("rating")
        review = normalize_read_review(comp.get("review"), truncate=True)
        source = str(comp.get("source") or "")
        if date_str is not None:
            current = by_date.get(date_str)
            if current is None:
                entry = {
                    "read_at": date_str,
                    "rating": rating,
                    "review": review,
                    "source": source,
                }
                by_date[date_str] = entry
                merged.append(entry)
            else:
                if rating is not None:
                    current["rating"] = rating
                if review:
                    current["review"] = review
                if source and not current.get("source"):
                    current["source"] = source
        else:
            if undated is None:
                undated = {
                    "read_at": None,
                    "rating": rating,
                    "review": review,
                    "source": source,
                }
            else:
                if rating is not None:
                    undated["rating"] = rating
                if review:
                    undated["review"] = review
                if source and not undated.get("source"):
                    undated["source"] = source

    if undated is not None and not merged:
        merged.append(undated)
    elif undated is not None and merged:
        # Attach undated rating/review to the newest dated completion if it lacks them.
        newest = max(
            merged,
            key=lambda item: (
                read_day(item["read_at"]).toordinal()
                if read_day(item["read_at"]) is not None
                else 0,
                str(item["read_at"] or ""),
            ),
        )
        if newest.get("rating") is None and undated.get("rating") is not None:
            newest["rating"] = undated["rating"]
        if not newest.get("review") and undated.get("review"):
            newest["review"] = undated["review"]

    merged.sort(
        key=lambda item: (
            1 if read_day(item["read_at"]) is not None else 0,
            read_day(item["read_at"]).toordinal()
            if read_day(item["read_at"]) is not None
            else 0,
            str(item["read_at"] or ""),
        ),
        reverse=True,
    )
    return merged


def _build_row_completions(
    dates: list[str],
    *,
    read_at: str | None,
    rating: float | None,
    review: str,
    source: str,
) -> list[dict[str, Any]]:
    """Build per-date completion dicts for a single parsed CSV row."""
    distinct_dates: list[str] = []
    seen: set[str] = set()
    for candidate in dates:
        cleaned = str(candidate or "").strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            distinct_dates.append(cleaned)
    if read_at:
        cleaned_read_at = str(read_at).strip()
        if cleaned_read_at and cleaned_read_at not in seen:
            seen.add(cleaned_read_at)
            distinct_dates.append(cleaned_read_at)
    if not distinct_dates:
        return [
            {
                "read_at": None,
                "rating": rating,
                "review": review,
                "source": source,
            }
        ]
    distinct_dates.sort(
        key=lambda value: (
            read_day(value).toordinal() if read_day(value) is not None else 0,
            value,
        ),
        reverse=True,
    )
    completions: list[dict[str, Any]] = []
    for index, date_str in enumerate(distinct_dates):
        completions.append(
            {
                "read_at": date_str,
                "rating": rating if index == 0 else None,
                "review": review if index == 0 else "",
                "source": source,
            }
        )
    return completions


def _storygraph_completion_date_from_entry(entry: str) -> str | None:
    direct = _read_date_value(entry)
    if direct is not None:
        return direct
    explicit_range = re.fullmatch(
        r"(.+?)\s*(?:\.\.|[–—]|\bto\b)\s*(.*)", entry, flags=re.IGNORECASE
    )
    if explicit_range:
        return _read_date_value(explicit_range.group(2))
    date_prefix_range = re.fullmatch(
        r"\d{4}(?:[-/]\d{1,2}(?:[-/]\d{1,2})?)?\s*-\s*(.*)", entry
    )
    if date_prefix_range:
        return _read_date_value(date_prefix_range.group(1))
    if "-" in entry:
        return _read_date_value(entry.rsplit("-", 1)[1])
    return None


def _storygraph_read_dates(last_date_read, dates_read) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()

    def _add(value: str | None) -> None:
        if value is not None and value not in seen:
            seen.add(value)
            found.append(value)

    _add(_read_date_value(last_date_read))
    raw_ranges = str(dates_read or "").strip()
    if raw_ranges:
        whole = _read_date_value(raw_ranges)
        if whole is not None:
            _add(whole)
        else:
            for part in re.split(r"[,;]", raw_ranges):
                entry = part.strip()
                if not entry:
                    continue
                _add(_storygraph_completion_date_from_entry(entry))

    found.sort(
        key=lambda value: (
            read_day(value).toordinal() if read_day(value) is not None else 0,
            value,
        ),
        reverse=True,
    )
    return found


def _storygraph_read_date(last_date_read, dates_read) -> str | None:
    direct = _read_date_value(last_date_read)
    if direct is not None:
        return direct
    dates = _storygraph_read_dates(last_date_read, dates_read)
    return dates[0] if dates else None


def _all_read_dates(*values: object) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()

    def _add(value: str | None) -> None:
        if value is not None and value not in seen:
            seen.add(value)
            found.append(value)

    for raw in values:
        text = str(raw or "").strip()
        if not text:
            continue
        direct = _read_date_value(text)
        if direct is not None:
            _add(direct)
            continue
        for chunk in re.split(r"[;,]", text):
            chunk = chunk.strip()
            if not chunk:
                continue
            if "|" in chunk:
                pipe_parts = [part.strip() for part in chunk.split("|")]
                candidate = (
                    _read_date_value(pipe_parts[1])
                    if len(pipe_parts) >= 2 and pipe_parts[1]
                    else None
                )
                if candidate is None:
                    for part in reversed(pipe_parts):
                        candidate = _read_date_value(part)
                        if candidate is not None:
                            break
            else:
                candidate = _storygraph_completion_date_from_entry(chunk)
            _add(candidate)

    found.sort(
        key=lambda value: (
            read_day(value).toordinal() if read_day(value) is not None else 0,
            value,
        ),
        reverse=True,
    )
    return found


def _latest_read_date(*values: object) -> str | None:
    dates = _all_read_dates(*values)
    return dates[0] if dates else None


def _first_present(row_map: dict[str, str], *keys: str) -> str:
    for key in keys:
        value = row_map.get(key, "")
        if value:
            return value
    return ""


def _split_tokens(raw: str) -> list[str]:
    if not raw:
        return []
    tokens = (
        raw.split("|||||")
        if "|||||" in raw
        else re.split(r"[,;|]", raw)
    )
    return [re.sub(r"\s+", " ", token).strip().casefold() for token in tokens if token.strip()]


def _extract_csv_tags(*raw_values: str | None) -> list[str]:
    candidates: list[str] = []
    for raw in raw_values:
        if not raw:
            continue
        raw_tokens = (
            raw.split("|||||")
            if "|||||" in raw
            else re.split(r"[,;|]", raw)
        )
        for token in raw_tokens:
            cleaned = re.sub(r"\s+", " ", token).strip()
            if not cleaned:
                continue
            lowered = cleaned.casefold()
            if lowered in _BUILTIN_STATUS_TAG_VALUES or _is_abandoned_goodreads_shelf(lowered):
                continue
            candidates.append(cleaned)
    return normalize_personal_tags(candidates)


def _classify_exclusive_shelf(raw: str) -> str:
    if not raw:
        return "neutral"
    tokens = _split_tokens(raw)
    if not tokens:
        return "neutral"
    if any(
        token in _ABANDONED_STATUS_VALUES or _is_abandoned_goodreads_shelf(token)
        for token in tokens
    ):
        return "did-not-finish"
    if any(token in _UNREAD_STATUS_VALUES for token in tokens):
        return "skip"
    if any(token in _COMPLETED_STATUS_VALUES for token in tokens):
        return "read"
    if any(token in _CURRENTLY_READING_STATUS_VALUES for token in tokens):
        return "currently-reading"
    if any(token in _TO_READ_STATUS_VALUES for token in tokens):
        return "to-read"
    return "neutral"


def _classify_tags_only(raw: str) -> str:
    tokens = _split_tokens(raw)
    if not tokens:
        return "neutral"
    if any(
        token in _ABANDONED_STATUS_VALUES or _is_abandoned_goodreads_shelf(token)
        for token in tokens
    ):
        return "did-not-finish"
    if any(token in _UNREAD_STATUS_VALUES for token in tokens):
        return "skip"
    if any(token in _COMPLETED_STATUS_VALUES for token in tokens):
        return "read"
    if any(token in _CURRENTLY_READING_STATUS_VALUES for token in tokens):
        return "currently-reading"
    if any(token in _TO_READ_STATUS_VALUES for token in tokens):
        return "to-read"
    return "neutral"


def _parse_row_rating(rating_raw: str, *, source: str, row_number: int, title: str) -> float | None:
    if not rating_raw:
        return None
    normalized_raw = rating_raw.strip() if isinstance(rating_raw, str) else rating_raw
    if not normalized_raw:
        return None
    if isinstance(normalized_raw, str) and _DECIMAL_COMMA_RATING_RE.fullmatch(normalized_raw):
        normalized_raw = normalized_raw.replace(",", ".", 1)
    if source in {"calibre_csv", "calibre_db"}:
        if isinstance(rating_raw, str) and _CALIBRE_STAR_GLYPH_RE.fullmatch(rating_raw):
            stars = rating_raw.count("★") + (0.5 if "½" in rating_raw else 0.0)
            if not 0 <= stars <= 5:
                raise ValueError(
                    f"CSV row {row_number} ({title!r}): rating must be between 0 and 5. No books were imported."
                )
            return stars or None
        try:
            raw_calibre = float(normalized_raw)
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"CSV row {row_number} ({title!r}): rating must be numeric and between 0 and 10 (0 to 5 stars). No books were imported."
            ) from exc
        if not math.isfinite(raw_calibre) or not 0 <= raw_calibre <= 10:
            raise ValueError(
                f"CSV row {row_number} ({title!r}): rating must be between 0 and 10 (0 to 5 stars). No books were imported."
            )
        return (raw_calibre / 2.0) or None
    try:
        rating = float(normalized_raw or 0) or None
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"CSV row {row_number} ({title!r}): rating must be numeric and between 0 and 5. No books were imported."
        ) from exc
    if rating is not None and (not math.isfinite(rating) or not 0 <= rating <= 5):
        raise ValueError(
            f"CSV row {row_number} ({title!r}): rating must be between 0 and 5. No books were imported."
        )
    return rating


def _decode_tabular_bytes(content: bytes) -> str:
    if content.startswith(_UTF32_BOM_PREFIXES):
        raise ValueError(
            "UTF-32 library exports are not supported; save the file as UTF-8 CSV or TSV"
        )
    if content.startswith(_BINARY_TABULAR_MAGIC_PREFIXES):
        raise ValueError(
            "Binary files such as Excel workbooks, ZIP archives, and PDFs are not supported; export a plain-text CSV or TSV"
        )
    if content.startswith(_UTF16_BOM_PREFIXES):
        try:
            text = content.decode("utf-16", errors="strict")
        except UnicodeDecodeError as exc:
            raise ValueError("UTF-16 CSV or TSV export is malformed") from exc
    else:
        if b"\x00" in content:
            raise ValueError(
                "Binary files containing NUL bytes are not supported; export a plain-text CSV or TSV"
            )
        if content.startswith(b"\xef\xbb\xbf"):
            try:
                text = content.decode("utf-8-sig", errors="strict")
            except UnicodeDecodeError as exc:
                raise ValueError("CSV with UTF-8 BOM contains invalid UTF-8 bytes") from exc
        else:
            try:
                text = content.decode("utf-8-sig", errors="strict")
            except UnicodeDecodeError:
                try:
                    text = content.decode("cp1252", errors="strict")
                except UnicodeDecodeError:
                    text = content.decode("latin-1", errors="strict")
    if "\x00" in text:
        raise ValueError(
            "Binary files containing NUL bytes are not supported; export a plain-text CSV or TSV"
        )
    if text.startswith("\ufeff"):
        text = text.lstrip("\ufeff")
    return text


MAX_CSV_PREVIEW_ITEMS = 25
MAX_CSV_DIAGNOSTICS = 50
VALID_INVALID_RATING_MODES = frozenset({"fail", "import_unrated", "skip_row"})
_SQLITE_MAGIC_PREFIX = b"SQLite format 3\x00"
_EPUB_METADATA_JSON_FORMAT = "bookward_epub_metadata_v1"
_CALIBRE_CUSTOM_COL_LABEL_RE = re.compile(r"^[A-Za-z0-9_]+$")


def _format_calibre_custom_value(value: Any, datatype: str) -> str:
    if value is None:
        return ""
    if datatype == "bool":
        if isinstance(value, bool):
            return "true" if value else "false"
        if isinstance(value, (int, float)):
            return "true" if value != 0 else "false"
        return str(value).strip()
    if datatype == "datetime":
        text = str(value).strip()
        if text.startswith("0101-01-01"):
            return ""
        return text
    return str(value).strip()


def _load_calibre_db_rows(content: bytes) -> tuple[list[str], list[list[str]]]:
    """Read a Calibre metadata.db SQLite file strictly read-only and project rows for Calibre mapping."""
    with tempfile.TemporaryDirectory(prefix="bookward-calibre-db-") as tmpdir:
        db_path = Path(tmpdir) / "metadata.db"
        db_path.write_bytes(content)
        con: sqlite3.Connection | None = None
        try:
            con = sqlite3.connect(
                f"file:{db_path.as_posix()}?mode=ro&immutable=1",
                uri=True,
            )
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA query_only = ON")
            tables = {
                str(db_row[0])
                for db_row in con.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            if "books" not in tables:
                raise ValueError(
                    "Uploaded SQLite file is not a valid Calibre metadata.db database (missing required 'books' table)."
                )
            book_cols = {
                str(db_row[1])
                for db_row in con.execute("PRAGMA table_info(books)").fetchall()
            }
            if "id" not in book_cols or "title" not in book_cols:
                raise ValueError(
                    "Uploaded SQLite file is not a valid Calibre metadata.db database (missing required book columns)."
                )

            select_book_cols = ["id", "title"]
            for optional_col in ("author_sort", "timestamp", "pubdate", "isbn", "uuid"):
                if optional_col in book_cols:
                    select_book_cols.append(optional_col)
            book_rows = con.execute(
                f"SELECT {', '.join(select_book_cols)} FROM books ORDER BY id ASC LIMIT 20001"
            ).fetchall()
            if len(book_rows) > 20_000:
                raise ValueError("Calibre database exceeds the 20,000-book limit")

            authors_by_book: dict[int, list[str]] = {}
            if {"authors", "books_authors_link"} <= tables:
                for db_row in con.execute(
                    "SELECT l.book, a.name "
                    "FROM books_authors_link l "
                    "JOIN authors a ON a.id = l.author "
                    "ORDER BY l.book ASC, l.id ASC"
                ).fetchall():
                    name = str(db_row[1] or "").strip()
                    if name:
                        authors_by_book.setdefault(int(db_row[0]), []).append(name)

            ratings_by_book: dict[int, str] = {}
            if {"ratings", "books_ratings_link"} <= tables:
                for db_row in con.execute(
                    "SELECT l.book, r.rating "
                    "FROM books_ratings_link l "
                    "JOIN ratings r ON r.id = l.rating"
                ).fetchall():
                    if db_row[1] is not None:
                        ratings_by_book[int(db_row[0])] = str(db_row[1])

            tags_by_book: dict[int, list[str]] = {}
            if {"tags", "books_tags_link"} <= tables:
                for db_row in con.execute(
                    "SELECT l.book, t.name "
                    "FROM books_tags_link l "
                    "JOIN tags t ON t.id = l.tag "
                    "ORDER BY l.book ASC, l.id ASC"
                ).fetchall():
                    tag_name = str(db_row[1] or "").strip()
                    if tag_name:
                        tags_by_book.setdefault(int(db_row[0]), []).append(tag_name)

            identifiers_by_book: dict[int, list[str]] = {}
            if "identifiers" in tables:
                for db_row in con.execute(
                    "SELECT book, type, val FROM identifiers ORDER BY book ASC, id ASC"
                ).fetchall():
                    id_type = str(db_row[1] or "").strip().lower()
                    id_val = str(db_row[2] or "").strip()
                    if id_type and id_val:
                        identifiers_by_book.setdefault(int(db_row[0]), []).append(
                            f"{id_type}:{id_val}"
                        )

            custom_headers: list[str] = []
            custom_values: dict[str, dict[int, str]] = {}
            if "custom_columns" in tables:
                cc_rows = con.execute(
                    "SELECT id, label, datatype, is_multiple, normalized FROM custom_columns ORDER BY id ASC"
                ).fetchall()
                for cc in cc_rows:
                    col_id = cc["id"]
                    label = str(cc["label"] or "").strip().lower()
                    datatype = str(cc["datatype"] or "").strip().lower()
                    normalized_flag = bool(cc["normalized"])
                    if (
                        not isinstance(col_id, int)
                        or col_id <= 0
                        or not label
                        or not _CALIBRE_CUSTOM_COL_LABEL_RE.fullmatch(label)
                    ):
                        continue
                    header_name = f"#{label}"
                    val_table = f"custom_column_{col_id}"
                    link_table = f"books_custom_column_{col_id}_link"
                    if val_table not in tables:
                        continue
                    col_map: dict[int, list[str]] = {}
                    if normalized_flag and link_table in tables:
                        query = (
                            f"SELECT l.book, v.value "
                            f"FROM {link_table} l "
                            f"JOIN {val_table} v ON v.id = l.value "
                            f"ORDER BY l.book ASC, l.id ASC"
                        )
                    else:
                        query = f"SELECT book, value FROM {val_table}"
                    try:
                        for vrow in con.execute(query).fetchall():
                            formatted = _format_calibre_custom_value(vrow[1], datatype)
                            if formatted:
                                col_map.setdefault(int(vrow[0]), []).append(formatted)
                    except sqlite3.DatabaseError:
                        continue
                    custom_headers.append(header_name)
                    custom_values[header_name] = {
                        book_id: ", ".join(vals) for book_id, vals in col_map.items()
                    }

            base_headers = [
                "title",
                "authors",
                "author_sort",
                "isbn",
                "identifiers",
                "rating",
                "tags",
                "timestamp",
                "pubdate",
            ]
            headers = [*base_headers, *custom_headers]
            rows: list[list[str]] = []
            for book in book_rows:
                book_id = int(book["id"])
                title_val = str(book["title"] or "").strip()
                authors_val = " & ".join(authors_by_book.get(book_id, ()))
                author_sort_val = (
                    str(book["author_sort"] or "").strip()
                    if "author_sort" in book_cols
                    else ""
                )
                isbn_val = (
                    str(book["isbn"] or "").strip() if "isbn" in book_cols else ""
                )
                identifiers_val = ",".join(identifiers_by_book.get(book_id, ()))
                rating_val = ratings_by_book.get(book_id, "")
                tags_val = ", ".join(tags_by_book.get(book_id, ()))
                timestamp_val = (
                    str(book["timestamp"] or "").strip()
                    if "timestamp" in book_cols
                    else ""
                )
                pubdate_val = (
                    str(book["pubdate"] or "").strip()
                    if "pubdate" in book_cols
                    else ""
                )
                row_cells = [
                    title_val,
                    authors_val,
                    author_sort_val,
                    isbn_val,
                    identifiers_val,
                    rating_val,
                    tags_val,
                    timestamp_val,
                    pubdate_val,
                ]
                for header_name in custom_headers:
                    row_cells.append(custom_values[header_name].get(book_id, ""))
                rows.append(row_cells)
            return headers, rows
        except sqlite3.DatabaseError as exc:
            raise ValueError(
                "Uploaded file is not a valid SQLite Calibre metadata.db database."
            ) from exc
        finally:
            if con is not None:
                con.close()


def _extract_epub_metadata_creators(item: dict[str, Any]) -> list[str]:
    """Extract an ordered, deduplicated list of intact OPF creator names."""
    candidates: list[str] = []
    raw_creators = item.get("creators")
    if isinstance(raw_creators, list):
        for entry in raw_creators:
            name = str(entry or "").strip()
            if name:
                candidates.append(name)
    primary = str(item.get("author") or "").strip()
    if primary:
        candidates.append(primary)
    raw_addl = item.get("additional_authors")
    if isinstance(raw_addl, list):
        for entry in raw_addl:
            name = str(entry or "").strip()
            if name:
                candidates.append(name)
    elif isinstance(raw_addl, str):
        addl_name = raw_addl.strip()
        if addl_name:
            candidates.append(addl_name)
    deduped: list[str] = []
    seen: set[str] = set()
    for name in candidates:
        key = name.casefold()
        if key in seen:
            continue
        seen.add(key)
        deduped.append(name)
    return deduped


def _format_structured_additional_authors(extra_creators: Sequence[str]) -> str:
    cleaned = [name.strip() for name in extra_creators if name and name.strip()]
    if not cleaned:
        return ""
    separator = "; " if any("," in name for name in cleaned) else ", "
    return separator.join(cleaned)[:500]


def _try_load_epub_metadata_json(
    content: bytes,
) -> tuple[list[str], list[list[object]], list[dict[str, Any]]] | None:
    """Detect and parse browser-extracted EPUB/OPF metadata JSON payloads."""
    stripped = content.lstrip()
    if not stripped.startswith(b"{"):
        return None
    try:
        payload = json.loads(stripped.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict) or payload.get("format") != _EPUB_METADATA_JSON_FORMAT:
        return None
    raw_items = payload.get("items")
    if not isinstance(raw_items, list):
        raise ValueError("EPUB metadata payload is malformed (missing items list)")
    if len(raw_items) > 20_000:
        raise ValueError("EPUB metadata batch exceeds the 20,000-book limit")
    raw_skipped = payload.get("skipped")
    pre_skipped: list[dict[str, Any]] = []
    if isinstance(raw_skipped, list):
        for idx, entry in enumerate(raw_skipped, start=1):
            if not isinstance(entry, dict):
                continue
            filename = str(entry.get("filename") or f"file-{idx}").strip()[:200]
            reason = str(entry.get("reason") or "Skipped unreadable ebook file").strip()[:240]
            pre_skipped.append(
                {
                    "row_number": idx,
                    "title": filename,
                    "reason": reason,
                    "raw_value": filename,
                }
            )
    headers = [
        "title",
        "author",
        "additional_authors",
        "creators",
        "isbn",
        "rating",
        "read_at",
        "added_at",
        "status",
        "tags",
        "original_language",
        "book_format",
    ]
    rows: list[list[object]] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        creators = _extract_epub_metadata_creators(item)
        author = creators[0] if creators else ""
        addl = _format_structured_additional_authors(creators[1:])
        isbn = str(item.get("isbn") or "").strip()
        raw_rating = item.get("rating")
        rating_str = "" if raw_rating is None else str(raw_rating).strip()
        read_at = str(item.get("read_at") or "").strip()
        added_at = str(item.get("added_at") or "").strip()
        status = str(item.get("status") or "").strip()
        raw_tags = item.get("tags")
        tags_str = (
            ", ".join(str(t).strip() for t in raw_tags if str(t).strip())
            if isinstance(raw_tags, list)
            else str(raw_tags or "").strip()
        )
        orig_lang = str(item.get("original_language") or "").strip()
        book_fmt = str(item.get("book_format") or "ebook").strip()
        rows.append(
            [
                title,
                author,
                addl,
                creators,
                isbn,
                rating_str,
                read_at,
                added_at,
                status,
                tags_str,
                orig_lang,
                book_fmt,
            ]
        )
    return headers, rows, pre_skipped


def _normalize_invalid_rating_mode(mode: str | None) -> str:
    normalized = (mode or "fail").strip().lower()
    if normalized not in VALID_INVALID_RATING_MODES:
        raise ValueError(
            "invalid_rating_mode must be one of 'fail', 'import_unrated', or 'skip_row'"
        )
    return normalized


def _append_csv_diagnostic(
    bucket: list[dict[str, Any]],
    *,
    row_number: int,
    title: str,
    reason: str,
    raw_value: str = "",
) -> None:
    if len(bucket) >= MAX_CSV_DIAGNOSTICS:
        return
    bucket.append(
        {
            "row_number": row_number,
            "title": (title or "(untitled)")[:200],
            "reason": reason[:240],
            "raw_value": str(raw_value or "")[:160],
        }
    )


def _parse_csv_import(
    content: bytes,
    *,
    invalid_rating_mode: str = "fail",
    preview_mode: bool = False,
    filename: str | None = None,
    column_map: Mapping[str, Any] | str | None = None,
) -> dict[str, Any]:
    mode = _normalize_invalid_rating_mode(invalid_rating_mode)
    if len(content) > 10_000_000:
        raise ValueError("CSV is larger than 10 MB")
    pre_skipped: list[dict[str, Any]] = []
    applied_column_map: dict[str, str] | None = None
    detected_headers: list[str] | None = None
    sample_columns: list[dict[str, Any]] | None = None
    suggested_column_map: dict[str, str] | None = None
    if column_map is not None:
        # Validate structure/targets early even before reading tabular headers.
        _parse_and_validate_column_map(column_map)
    if content.startswith(_SQLITE_MAGIC_PREFIX):
        normalized_headers, db_rows = _load_calibre_db_rows(content)
        source = "calibre_db"
        row_iter: Iterable[Sequence[object]] = db_rows
    else:
        epub_loaded = _try_load_epub_metadata_json(content)
        if epub_loaded is not None:
            normalized_headers, epub_rows, pre_skipped = epub_loaded
            source = "epub_metadata"
            row_iter = epub_rows
        else:
            from .bookward_json_import import try_parse_bookward_json

            bookward_json_parsed = try_parse_bookward_json(
                content,
                filename=filename,
                batch_yield=_import_worker_batch_yield,
            )
            if bookward_json_parsed is not None:
                return bookward_json_parsed
            libby_parsed = try_parse_libby_timeline_json(
                content,
                batch_yield=_import_worker_batch_yield,
            )
            if libby_parsed is not None:
                return libby_parsed
            stripped_prefix = content.lstrip()[:1]
            if stripped_prefix in (b"{", b"["):
                raise ValueError(SUPPORTED_IMPORT_FORMATS_ERROR)
            text = _decode_tabular_bytes(content)
            bib_loaded = (
                None
                if column_map is not None
                else try_load_bibliographic_rows(
                    text,
                    filename=filename,
                    batch_yield=_import_worker_batch_yield,
                )
            )
            if bib_loaded is not None:
                source, normalized_headers, bib_rows, pre_skipped = bib_loaded
                row_iter = bib_rows
            elif column_map is not None:
                try:
                    raw_headers, tabular_rows = _open_tabular_rows_for_mapping(
                        text, filename=filename
                    )
                except csv.Error as exc:
                    raise ValueError("CSV is malformed") from exc
                applied_column_map = _parse_and_validate_column_map(column_map, raw_headers)
                assert applied_column_map is not None
                normalized_map_lookup = {
                    _normalize_header_name(col): target
                    for col, target in applied_column_map.items()
                }
                normalized_headers = [
                    CUSTOM_CSV_COLUMN_MAP_TARGETS[normalized_map_lookup[_normalize_header_name(h)]]
                    if _normalize_header_name(h) in normalized_map_lookup
                    else ""
                    for h in raw_headers
                ]
                detected_headers = [h for h in raw_headers if h]
                if preview_mode:
                    sample_columns, _ = _collect_column_samples(raw_headers, tabular_rows)
                    suggested_column_map = _suggest_column_map(raw_headers)
                source = "custom_csv"
                row_iter = tabular_rows
            else:
                try:
                    normalized_headers, source, row_iter = _open_tabular_rows(text)
                except csv.Error as exc:
                    raise ValueError("CSV is malformed") from exc
                except ValueError:
                    if not preview_mode:
                        raise
                    try:
                        raw_headers, tabular_rows = _open_tabular_rows_for_mapping(
                            text, filename=filename
                        )
                    except csv.Error as exc:
                        raise ValueError("CSV is malformed") from exc
                    sample_columns, total_sample_rows = _collect_column_samples(
                        raw_headers, tabular_rows
                    )
                    suggested_column_map = _suggest_column_map(raw_headers)
                    detected_headers = [h for h in raw_headers if h]
                    return {
                        "source": "custom_csv",
                        "needs_column_mapping": True,
                        "detected_headers": detected_headers,
                        "sample_columns": sample_columns,
                        "suggested_column_map": suggested_column_map,
                        "has_shelf_column": False,
                        "shelf_rows": [],
                        "shelf_counts": {name: 0 for name in GOODREADS_SHELF_NAMES},
                        "parsed_reads": {},
                        "raw_read_keys": [],
                        "total_rows": total_sample_rows,
                        "ready_to_import": 0,
                        "duplicates_merged": 0,
                        "skipped": 0,
                        "invalid_ratings": 0,
                        "importable_invalid_ratings": 0,
                        "unique_tags": 0,
                        "tagged_books": 0,
                        "skip_reasons": [],
                        "truncated_skips": False,
                        "invalid_rating_rows": [],
                        "truncated_invalid_ratings": False,
                        "duplicate_rows": [],
                        "truncated_duplicates": False,
                    }
                if source == LIBBY_TIMELINE_SOURCE:
                    try:
                        return parse_libby_timeline_csv_rows(
                            normalized_headers,
                            row_iter,
                            batch_yield=_import_worker_batch_yield,
                        )
                    except csv.Error as exc:
                        raise ValueError("CSV is malformed") from exc
    header_set = {header for header in normalized_headers if header}
    present_fields = _detect_present_fields(header_set, applied_column_map)
    has_shelf_column = bool(header_set & SHELF_CAPABLE_HEADERS_BY_SOURCE.get(source, frozenset()))
    is_bookward_export_csv = (
        source == "custom_csv"
        and "status" in header_set
        and "shortlist position" in header_set
        and "exclude from recommendations" in header_set
    )
    shelf_rows: list[tuple] = []
    shelf_counts: dict[str, int] = {name: 0 for name in GOODREADS_SHELF_NAMES}
    seen_shelf_keys: set[tuple[str, tuple[str, ...]]] = set()
    parsed_reads: dict[tuple[str, ...], dict] = {}
    work_key_by_ol_id: dict[str, tuple[str, ...]] = {}
    raw_read_keys: list[tuple[str, str]] = []
    total_rows = len(pre_skipped)
    duplicates_merged = 0
    skipped = len(pre_skipped)
    invalid_ratings = 0
    skip_reasons: list[dict[str, Any]] = pre_skipped[:MAX_CSV_DIAGNOSTICS]
    invalid_rating_rows: list[dict[str, Any]] = []
    duplicate_rows: list[dict[str, Any]] = []
    importable_invalid_work_keys: set[tuple[str, ...]] = set()
    try:
        for row_number, raw_cells in enumerate(row_iter, start=2):
            if row_number > 20_001:
                raise ValueError("CSV exceeds the 20,000-book limit")
            if row_number % 25 == 0:
                _import_worker_batch_yield()
            if not any(
                (bool(cell) if isinstance(cell, (list, tuple)) else bool(str(cell or "").strip()))
                for cell in raw_cells
            ):
                continue
            total_rows += 1
            row_map: dict[str, str] = {}
            structured_creators: list[str] = []
            for header, cell in zip(normalized_headers, raw_cells):
                if not header:
                    continue
                if (
                    source == "epub_metadata"
                    and header == "creators"
                    and isinstance(cell, (list, tuple))
                ):
                    structured_creators = [
                        str(entry).strip() for entry in cell if str(entry or "").strip()
                    ]
                    continue
                val = str(cell or "").strip()
                if header not in row_map or (val and not row_map[header]):
                    row_map[header] = val
            title = row_map.get("title", "")[:500]
            added_at: str | None = None
            raw_shelf_value = ""
            openlibrary_work_id = _extract_openlibrary_work_id(
                row_map.get("openlibrary_work_id"),
                row_map.get("openlibrary_key"),
                row_map.get("openlibrary"),
                row_map.get("olid"),
                row_map.get("work id"),
                row_map.get("work_id"),
                row_map.get("#openlibrary"),
                row_map.get("#olid"),
                row_map.get("#work_id"),
                row_map.get("isbn/uid"),
                row_map.get("key"),
                identifiers=row_map.get("identifiers", ""),
            )
            pre_parsed_rating: float | None = None
            has_pre_parsed_rating = False
            pre_parsed_rating_invalid = False
            review_raw = ""
            private_notes_raw = ""
            row_read_dates: list[str] = []
            raw_tag_values: tuple[str | None, ...] = ()
            extracted_narrator: str | None = None
            extracted_translator: str | None = None
            publication_year: int | None = None
            publisher: str | None = None
            imprint: str | None = None
            if source == "storygraph_csv":
                (
                    author,
                    additional_authors,
                    extracted_narrator,
                    extracted_translator,
                ) = _storygraph_authors_and_roles(
                    row_map.get("authors"), row_map.get("contributors")
                )
                raw_shelf_value = row_map.get("read status", "")
                shelf = _classify_exclusive_shelf(raw_shelf_value)
                isbn = _storygraph_isbn(row_map.get("isbn/uid"))
                rating_raw = row_map.get("star rating", "")
                row_read_dates = _storygraph_read_dates(
                    row_map.get("last date read"),
                    row_map.get("dates read"),
                )
                read_at = _storygraph_read_date(
                    row_map.get("last date read"),
                    row_map.get("dates read"),
                )
                added_at = _read_date_value(row_map.get("date added"))
                review_raw = _first_present(row_map, "review", "my review", "my_review")
                private_notes_raw = _first_present(
                    row_map, "private notes", "private_notes", "notes"
                )
                raw_tag_values = (row_map.get("tags"),)
            elif source == "bookwyrm_csv":
                author, additional_authors = _split_author_contributors(
                    _first_present(row_map, "author_text", "author text", "authors", "author")
                )
                isbn = _extract_canonical_isbn(
                    row_map.get("isbn_13"),
                    row_map.get("isbn 13"),
                    row_map.get("isbn13"),
                    row_map.get("isbn_10"),
                    row_map.get("isbn 10"),
                    row_map.get("isbn10"),
                    row_map.get("isbn"),
                )
                rating_raw = row_map.get("rating", "")
                row_read_dates = _all_read_dates(
                    row_map.get("finish_dates"),
                    row_map.get("finished_reading"),
                    row_map.get("finish_date"),
                    row_map.get("finish date"),
                    row_map.get("dates_read"),
                    row_map.get("date_read"),
                    row_map.get("date read"),
                )
                read_at = row_read_dates[0] if row_read_dates else None
                added_at = _latest_read_date(
                    row_map.get("shelved_date"),
                    row_map.get("date_added"),
                    row_map.get("date added"),
                    row_map.get("added_date"),
                    row_map.get("start_dates"),
                    row_map.get("started_reading"),
                )
                review_raw = _first_present(
                    row_map,
                    "review_text",
                    "review text",
                    "review",
                    "my_review",
                    "my review",
                )
                private_notes_raw = _first_present(
                    row_map, "private_notes", "private notes", "notes"
                )
                shelf_raw = _first_present(
                    row_map, "shelf_name", "shelf", "shelves", "read_status", "status"
                )
                raw_shelf_value = shelf_raw
                stopped_raw = _first_present(
                    row_map, "stopped_dates", "stopped_date", "stopped date", "stopped_reading"
                )
                if not _split_tokens(shelf_raw):
                    shelf = (
                        "read"
                        if read_at is not None
                        else "did-not-finish"
                        if stopped_raw
                        else "neutral"
                    )
                else:
                    shelf = _classify_exclusive_shelf(shelf_raw)
                raw_tag_values = (row_map.get("shelves"), row_map.get("shelf_name"))
            elif source in {"calibre_csv", "calibre_db"}:
                author, additional_authors = _calibre_authors(
                    row_map.get("authors", ""),
                    _first_present(row_map, "author_sort", "author sort"),
                )
                isbn = _extract_canonical_isbn(
                    row_map.get("isbn"),
                    row_map.get("isbn13"),
                    row_map.get("isbn10"),
                    identifiers=row_map.get("identifiers", ""),
                )
                rating_raw = (
                    row_map.get("#rating", "")
                    if "#rating" in header_set
                    else row_map.get("rating", "")
                )
                read_at = _latest_read_date(
                    row_map.get("#date_read"),
                    row_map.get("#read_date"),
                    row_map.get("#last_read"),
                    row_map.get("#finished"),
                    row_map.get("date_read"),
                    row_map.get("date read"),
                    row_map.get("read_date"),
                    row_map.get("read date"),
                    row_map.get("last_date_read"),
                    row_map.get("finish_date"),
                )
                added_at = _read_date_value(
                    _first_present(row_map, "date added", "date_added", "timestamp")
                )
                review_raw = _first_present(row_map, "#review", "review", "my review", "my_review")
                private_notes_raw = _first_present(
                    row_map, "#notes", "notes", "private notes", "private_notes"
                )
                explicit_status = _first_present(
                    row_map,
                    "#status",
                    "#read_status",
                    "read_status",
                    "read status",
                    "status",
                    "#shelf",
                    "shelf",
                    "exclusive shelf",
                )
                bool_read = _first_present(row_map, "#read", "read").casefold()
                tags_raw = row_map.get("tags", "")
                raw_shelf_value = explicit_status or bool_read or tags_raw
                if bool_read in _FALSY_BOOL_VALUES:
                    status_shelf = (
                        _classify_exclusive_shelf(explicit_status) if explicit_status else ""
                    )
                    tag_shelf = _classify_tags_only(tags_raw)
                    if status_shelf in {"to-read", "currently-reading"}:
                        shelf = status_shelf
                    elif (
                        status_shelf == "did-not-finish"
                        or tag_shelf == "did-not-finish"
                    ):
                        shelf = "did-not-finish"
                    elif status_shelf != "skip" and tag_shelf in {"to-read", "currently-reading"}:
                        shelf = tag_shelf
                    elif status_shelf not in {"", "skip"}:
                        shelf = status_shelf
                    elif tag_shelf not in {"neutral", "skip"}:
                        shelf = tag_shelf
                    else:
                        shelf = "skip"
                elif _split_tokens(explicit_status):
                    shelf = _classify_exclusive_shelf(explicit_status)
                elif bool_read in _TRUTHY_BOOL_VALUES:
                    tag_shelf = _classify_tags_only(tags_raw)
                    shelf = (
                        "did-not-finish"
                        if tag_shelf == "did-not-finish"
                        else "skip"
                        if tag_shelf == "skip"
                        else "read"
                    )
                elif _split_tokens(bool_read):
                    shelf = _classify_exclusive_shelf(bool_read)
                else:
                    tag_shelf = _classify_tags_only(tags_raw)
                    if tag_shelf in GOODREADS_SHELF_NAMES:
                        shelf = tag_shelf
                    elif tag_shelf == "skip":
                        shelf = "skip"
                    elif read_at is not None:
                        shelf = "read"
                    elif tags_raw and all(
                        token in _CALIBRE_GENRE_TAGS for token in _split_tokens(tags_raw)
                    ):
                        shelf = "skip"
                    else:
                        shelf = tag_shelf
                raw_tag_values = (tags_raw,)
            elif source in {BIBTEX_SOURCE, RIS_SOURCE}:
                author = row_map.get("author", "")[:300]
                additional_authors = row_map.get("additional_authors", "")[:500]
                isbn = _extract_canonical_isbn(row_map.get("isbn"))
                rating_raw = ""
                read_at = None
                shelf = "read"
                private_notes_raw = row_map.get("notes", "")
                raw_tag_values = (row_map.get("tags"),)
                raw_pub_year = row_map.get("publication_year", "").strip()
                if raw_pub_year.isdigit():
                    parsed_year = int(raw_pub_year)
                    if 1000 <= parsed_year <= 2100:
                        publication_year = parsed_year
                publisher = normalize_publisher(row_map.get("publisher"))
                imprint = normalize_imprint(row_map.get("imprint"))
            elif source == "epub_metadata":
                creators = list(structured_creators)
                if not creators:
                    fallback_author = row_map.get("author", "").strip()
                    if fallback_author:
                        creators = [fallback_author]
                author = creators[0][:300] if creators else ""
                additional_authors = _format_structured_additional_authors(creators[1:])
                isbn = _extract_canonical_isbn(row_map.get("isbn"))
                rating_raw = row_map.get("rating", "")
                read_at = _read_date_value(row_map.get("read_at"))
                added_at = _read_date_value(row_map.get("added_at"))
                status_raw = row_map.get("status", "")
                tags_raw = row_map.get("tags", "")
                raw_shelf_value = status_raw or tags_raw
                if _split_tokens(status_raw):
                    shelf = _classify_exclusive_shelf(status_raw)
                else:
                    tag_shelf = _classify_tags_only(tags_raw)
                    if tag_shelf in GOODREADS_SHELF_NAMES or tag_shelf == "skip":
                        shelf = tag_shelf
                    else:
                        shelf = "read"
                raw_tag_values = (tags_raw,)
            elif source == "openlibrary_csv":
                author, additional_authors = _split_author_contributors(
                    _first_present(row_map, "authors", "author")
                )
                isbn = _extract_canonical_isbn(
                    row_map.get("isbn_13"),
                    row_map.get("isbn 13"),
                    row_map.get("isbn13"),
                    row_map.get("isbn_10"),
                    row_map.get("isbn 10"),
                    row_map.get("isbn10"),
                    row_map.get("isbn"),
                    row_map.get("isbns"),
                )
                rating_raw = _first_present(
                    row_map, "my ratings", "my_ratings", "my rating", "rating"
                )
                read_at = _latest_read_date(
                    row_map.get("date read"),
                    row_map.get("date_read"),
                    row_map.get("ratingsdate"),
                    row_map.get("ratings date"),
                    row_map.get("ratings_date"),
                    row_map.get("rating date"),
                )
                added_at = _read_date_value(
                    _first_present(
                        row_map,
                        "date added",
                        "date_added",
                        "shelf date",
                        "shelf_date",
                        "ratingsdate",
                        "ratings date",
                        "ratings_date",
                    )
                )
                raw_shelf_value = _first_present(
                    row_map, "bookshelf", "shelf", "reading log", "reading_log", "status"
                )
                shelf = _classify_exclusive_shelf(raw_shelf_value)
                review_raw = _first_present(row_map, "my review", "my_review", "review")
                private_notes_raw = _first_present(
                    row_map, "private notes", "private_notes", "notes"
                )
                raw_tag_values = (row_map.get("bookshelf"), row_map.get("tags"))
            elif source == "openreads_csv":
                author, additional_authors = _split_author_contributors(
                    _first_present(row_map, "author", "authors")
                )
                isbn = _extract_canonical_isbn(
                    row_map.get("isbn_13"),
                    row_map.get("isbn13"),
                    row_map.get("isbn_10"),
                    row_map.get("isbn10"),
                    row_map.get("isbn"),
                )
                rating_raw = row_map.get("rating", "")
                numbered_finish_dates = [
                    val
                    for key, val in row_map.items()
                    if key.startswith("finish_date_") and val
                ]
                read_at = _latest_read_date(
                    row_map.get("finish_date"),
                    row_map.get("finish date"),
                    row_map.get("date_read"),
                    row_map.get("date read"),
                    *numbered_finish_dates,
                    row_map.get("readings"),
                )
                added_at = _latest_read_date(
                    row_map.get("date_added"),
                    row_map.get("date added"),
                    row_map.get("start_date"),
                    row_map.get("start date"),
                )
                review_raw = _first_present(row_map, "my_review", "my review", "review")
                private_notes_raw = _first_present(
                    row_map, "notes", "private_notes", "private notes"
                )
                status_raw = row_map.get("status", "").strip().casefold()
                raw_shelf_value = status_raw or row_map.get("tags", "")
                if status_raw == "0":
                    shelf = "read"
                elif status_raw == "1":
                    shelf = "currently-reading"
                elif status_raw == "2":
                    shelf = "to-read"
                elif status_raw == "3":
                    shelf = "did-not-finish"
                elif status_raw:
                    shelf = _classify_exclusive_shelf(status_raw)
                else:
                    shelf = _classify_tags_only(row_map.get("tags", ""))
                raw_tag_values = (row_map.get("tags"),)
            elif source == "librarything_tsv":
                (
                    author,
                    additional_authors,
                    extracted_narrator,
                    extracted_translator,
                ) = _librarything_authors_and_roles(row_map)
                isbn = _extract_canonical_isbn(
                    row_map.get("isbn13"),
                    row_map.get("isbn_13"),
                    row_map.get("isbn"),
                    row_map.get("isbns"),
                    row_map.get("isbn10"),
                    row_map.get("isbn_10"),
                )
                rating_raw = _first_present(row_map, "rating", "stars", "my rating")
                read_at = _latest_read_date(
                    row_map.get("date read"),
                    row_map.get("date_read"),
                    row_map.get("date ended"),
                    row_map.get("date_ended"),
                    row_map.get("reading dates"),
                    row_map.get("finish date"),
                )
                added_at = _read_date_value(
                    _first_present(
                        row_map,
                        "date entered",
                        "date_entered",
                        "entry date",
                        "entry_date",
                        "date acquired",
                        "date added",
                    )
                )
                review_raw = _first_present(row_map, "review", "my review", "my_review")
                private_notes_raw = _first_present(
                    row_map,
                    "private comments",
                    "private_comments",
                    "comment",
                    "comments",
                    "notes",
                )
                raw_collections = _first_present(row_map, "collections", "collection")
                raw_tags = row_map.get("tags", "")
                raw_shelf_value = raw_collections or raw_tags
                collections_tokens = _split_tokens(raw_collections)
                tags_tokens = _split_tokens(raw_tags)
                combined_tokens = collections_tokens + tags_tokens
                currently_reading_flag = (
                    row_map.get("currently reading", "").casefold() in _TRUTHY_BOOL_VALUES
                )
                to_read_flag = (
                    row_map.get("to read", "").casefold() in _TRUTHY_BOOL_VALUES
                    or row_map.get("wishlist", "").casefold() in _TRUTHY_BOOL_VALUES
                )
                if any(
                    token in _ABANDONED_STATUS_VALUES or _is_abandoned_goodreads_shelf(token)
                    for token in combined_tokens
                ):
                    shelf = "did-not-finish"
                elif any(token in _UNREAD_STATUS_VALUES for token in combined_tokens):
                    shelf = "skip"
                elif any(token in _COMPLETED_STATUS_VALUES for token in collections_tokens):
                    shelf = "read"
                elif currently_reading_flag or any(
                    token in _CURRENTLY_READING_STATUS_VALUES for token in combined_tokens
                ):
                    shelf = "currently-reading"
                elif to_read_flag or any(
                    token in _TO_READ_STATUS_VALUES for token in combined_tokens
                ):
                    shelf = "to-read"
                elif read_at is not None or any(
                    token in _COMPLETED_STATUS_VALUES for token in tags_tokens
                ):
                    shelf = "read"
                elif title and author:
                    try:
                        pre_parsed_rating = _parse_row_rating(
                            rating_raw,
                            source=source,
                            row_number=row_number,
                            title=title,
                        )
                        has_pre_parsed_rating = True
                    except ValueError:
                        if not preview_mode and mode == "fail":
                            raise
                        pre_parsed_rating_invalid = True
                        has_pre_parsed_rating = True
                        pre_parsed_rating = None
                    shelf = (
                        "read"
                        if read_at is not None
                        or (pre_parsed_rating is not None and pre_parsed_rating > 0)
                        else "neutral"
                        if pre_parsed_rating_invalid
                        else "skip"
                    )
                else:
                    shelf = "skip"
                raw_tag_values = (raw_collections, raw_tags)
            elif source == "hardcover_csv":
                author, additional_authors = _split_author_contributors(
                    _first_present(row_map, "authors", "author")
                )
                isbn = _extract_canonical_isbn(
                    row_map.get("isbn 13"),
                    row_map.get("isbn_13"),
                    row_map.get("isbn13"),
                    row_map.get("isbn 10"),
                    row_map.get("isbn_10"),
                    row_map.get("isbn10"),
                    row_map.get("isbn"),
                )
                rating_raw = row_map.get("rating", "")
                row_read_dates = _all_read_dates(
                    row_map.get("date finished"),
                    row_map.get("date_finished"),
                    row_map.get("date read"),
                    row_map.get("date_read"),
                    row_map.get("last date read"),
                )
                read_at = row_read_dates[0] if row_read_dates else None
                added_at = _latest_read_date(
                    row_map.get("date added"),
                    row_map.get("date_added"),
                    row_map.get("date started"),
                    row_map.get("date_started"),
                )
                raw_shelf_value = _first_present(row_map, "status", "read status", "shelf")
                shelf = _classify_exclusive_shelf(raw_shelf_value)
                review_raw = _first_present(row_map, "review", "my review", "my_review")
                private_notes_raw = _first_present(
                    row_map, "private notes", "private_notes", "notes"
                )
                raw_tag_values = (row_map.get("tags"),)
            elif source == "fable_csv":
                author, additional_authors = _split_author_contributors(
                    _first_present(row_map, "author", "authors")
                )
                isbn = _extract_canonical_isbn(
                    row_map.get("isbn"),
                    row_map.get("isbn_13"),
                    row_map.get("isbn13"),
                    row_map.get("isbn_10"),
                    row_map.get("isbn10"),
                )
                rating_raw = row_map.get("rating", "")
                read_at = _latest_read_date(
                    row_map.get("date_finished"),
                    row_map.get("date finished"),
                )
                added_at = _latest_read_date(
                    row_map.get("date_started"),
                    row_map.get("date started"),
                    row_map.get("date_added"),
                    row_map.get("date added"),
                )
                raw_shelf_value = row_map.get("bookshelves", "")
                shelf = _classify_exclusive_shelf(raw_shelf_value)
                review_raw = _first_present(row_map, "review", "my_review", "my review")
                private_notes_raw = _first_present(
                    row_map, "private_notes", "private notes", "notes"
                )
                raw_tag_values = (row_map.get("bookshelves"),)
            elif source == "custom_csv":
                title = _first_present(row_map, *CUSTOM_CSV_TITLE_HEADERS)[:500]
                author, additional_authors = _split_author_contributors(
                    _first_present(row_map, *CUSTOM_CSV_AUTHOR_HEADERS)
                )
                isbn = _extract_canonical_isbn(
                    *(row_map.get(header) for header in CUSTOM_CSV_ISBN_HEADERS)
                )
                rating_raw = _first_present(row_map, *CUSTOM_CSV_RATING_HEADERS)
                read_at = _latest_read_date(
                    *(row_map.get(header) for header in CUSTOM_CSV_READ_DATE_HEADERS)
                )
                added_at = _latest_read_date(
                    row_map.get("date added"),
                    row_map.get("date_added"),
                    row_map.get("date started"),
                    row_map.get("date_started"),
                )
                if not has_shelf_column:
                    shelf = "read"
                else:
                    raw_shelf_value = _first_present(row_map, *CUSTOM_CSV_STATUS_HEADERS)
                    shelf = _classify_exclusive_shelf(raw_shelf_value)
                    if (
                        is_bookward_export_csv
                        and shelf == "neutral"
                        and raw_shelf_value.strip().casefold() in {"saved", "imported"}
                    ):
                        shelf = "to-read"
                review_raw = _first_present(row_map, "review", "my review", "my_review")
                private_notes_raw = _first_present(
                    row_map, "private notes", "private_notes", "notes"
                )
                raw_tag_values = tuple(
                    row_map.get(header) for header in CUSTOM_CSV_TAG_HEADERS
                )
            else:
                author = row_map.get("author", "")[:300]
                additional_authors = _first_present(
                    row_map, "additional authors", "additional_authors"
                )[:500]
                raw_shelf = _first_present(row_map, "exclusive shelf", "shelf")
                raw_shelf_value = raw_shelf
                normalized_shelf = re.sub(r"\s+", " ", raw_shelf).strip().casefold()
                if not has_shelf_column:
                    shelf = "read"
                elif normalized_shelf == "read":
                    shelf = "read"
                elif normalized_shelf in {"to-read", "currently-reading"}:
                    shelf = normalized_shelf
                elif (
                    normalized_shelf in _ABANDONED_STATUS_VALUES
                    or _is_abandoned_goodreads_shelf(normalized_shelf)
                ):
                    shelf = "did-not-finish"
                elif normalized_shelf in _UNREAD_STATUS_VALUES:
                    shelf = "skip"
                else:
                    shelf = "neutral"
                isbn = _goodreads_isbn(row_map.get("isbn13"), row_map.get("isbn"))
                rating_raw = _first_present(row_map, "my rating", "rating")
                read_at = _read_date_value(_first_present(row_map, "date read", "date_read"))
                added_at = _read_date_value(_first_present(row_map, "date added", "date_added"))
                review_raw = _first_present(row_map, "my review", "my_review", "review")
                private_notes_raw = _first_present(
                    row_map, "private notes", "private_notes", "notes"
                )
                raw_tag_values = (row_map.get("bookshelves"),)
            if not title or (not author and applied_column_map is None):
                skipped += 1
                missing_reason = (
                    "Missing title and author"
                    if not title and not author
                    else "Missing title"
                    if not title
                    else "Missing author"
                )
                _append_csv_diagnostic(
                    skip_reasons,
                    row_number=row_number,
                    title=title,
                    reason=missing_reason,
                    raw_value=author if not title else title,
                )
                continue
            owned_copy_count = parse_csv_owned_copy_count(row_map)
            owned = 1 if owned_copy_count > 0 else parse_csv_owned_flag(row_map)
            book_formats = parse_csv_book_formats(row_map)
            book_format = book_formats[0] if book_formats else parse_csv_book_format(row_map)
            moods = parse_csv_moods(row_map)
            pace = parse_csv_pace(row_map)
            shelf_location = parse_csv_shelf_location(row_map)
            ddc = parse_csv_ddc(row_map)
            lcc = parse_csv_lcc(row_map)
            call_number = parse_csv_call_number(row_map)
            acquisition_source = parse_csv_acquisition_source(row_map)
            acquired_at = parse_csv_acquired_at(row_map)
            purchase_price = parse_csv_purchase_price(row_map)
            recommended_by = parse_csv_recommended_by(row_map)
            copy_condition = parse_csv_copy_condition(row_map)
            inventory_status = parse_csv_inventory_status(row_map)
            last_verified_at = parse_csv_last_verified_at(row_map)
            csv_copies: list[dict[str, Any]] = []
            if (
                len(book_formats) > 1
                or owned_copy_count > 1
                or ddc is not None
                or lcc is not None
                or call_number is not None
            ):
                if len(book_formats) > 1 or owned_copy_count > 1:
                    owned = 1
                primary_copy = {
                    "is_primary": True,
                    "book_format": book_format,
                    "isbn": isbn,
                    "shelf_location": shelf_location,
                    "ddc": ddc,
                    "lcc": lcc,
                    "call_number": call_number,
                    "acquisition_source": acquisition_source,
                    "acquired_at": acquired_at,
                    "purchase_price": purchase_price,
                    "copy_condition": copy_condition,
                    "inventory_status": inventory_status,
                    "last_verified_at": last_verified_at,
                    "note": "",
                }
                csv_copies.append(primary_copy)
                for extra_format in book_formats[1:]:
                    csv_copies.append(
                        {
                            "is_primary": False,
                            "book_format": extra_format,
                            "isbn": None,
                            "shelf_location": shelf_location,
                            "ddc": ddc,
                            "lcc": lcc,
                            "call_number": call_number,
                            "acquisition_source": acquisition_source,
                            "acquired_at": acquired_at,
                            "purchase_price": None,
                            "copy_condition": copy_condition,
                            "inventory_status": inventory_status,
                            "last_verified_at": last_verified_at,
                            "note": "",
                        }
                    )
                extra_count = owned_copy_count - len(csv_copies)
                for _ in range(max(0, extra_count)):
                    csv_copies.append(
                        {
                            "is_primary": False,
                            "book_format": book_format,
                            "isbn": None,
                            "shelf_location": shelf_location,
                            "ddc": ddc,
                            "lcc": lcc,
                            "call_number": call_number,
                            "acquisition_source": acquisition_source,
                            "acquired_at": acquired_at,
                            "purchase_price": None,
                            "copy_condition": copy_condition,
                            "inventory_status": inventory_status,
                            "last_verified_at": last_verified_at,
                            "note": "",
                        }
                    )
            raw_awards = _first_present(
                row_map,
                "awards",
                "awards and honors",
                "awards_and_honors",
                "award",
                "honors",
            )
            awards = parse_librarything_awards(raw_awards) if raw_awards else []
            original_language = parse_csv_original_language(row_map)
            country = parse_csv_country(row_map)
            publisher = publisher or parse_csv_publisher(row_map)
            imprint = imprint or parse_csv_imprint(row_map)
            direct_narrators = _parse_csv_contributor_list(
                _first_present(row_map, "narrator", "narrators")
            )
            direct_translators = _parse_csv_contributor_list(
                _first_present(row_map, "translator", "translators")
            )
            narrator = join_contributor_credits(
                [
                    *(_parse_csv_contributor_list(extracted_narrator) if extracted_narrator else ()),
                    *direct_narrators,
                ]
            )
            translator = join_contributor_credits(
                [
                    *(
                        _parse_csv_contributor_list(extracted_translator)
                        if extracted_translator
                        else ()
                    ),
                    *direct_translators,
                ]
            )
            if shelf in GOODREADS_SHELF_NAMES:
                shelf_rows.append(
                    (
                        shelf,
                        title,
                        author,
                        additional_authors,
                        isbn,
                        added_at,
                        openlibrary_work_id or None,
                        owned,
                        book_format,
                        narrator,
                        translator,
                        moods,
                        pace,
                        original_language,
                        country,
                        awards,
                    )
                )
                shelf_dedupe_key = (shelf, _csv_read_work_key(title, author))
                if shelf_dedupe_key not in seen_shelf_keys:
                    seen_shelf_keys.add(shelf_dedupe_key)
                    shelf_counts[shelf] = shelf_counts.get(shelf, 0) + 1
                continue
            if shelf == "skip":
                skipped += 1
                shelf_reason = (
                    f"Skipped shelf '{raw_shelf_value}'"
                    if raw_shelf_value
                    else "Skipped unread row"
                )
                _append_csv_diagnostic(
                    skip_reasons,
                    row_number=row_number,
                    title=title,
                    reason=shelf_reason,
                    raw_value=raw_shelf_value,
                )
                continue
            rating_invalid = pre_parsed_rating_invalid
            if has_pre_parsed_rating:
                rating = pre_parsed_rating
            else:
                try:
                    rating = _parse_row_rating(
                        rating_raw, source=source, row_number=row_number, title=title
                    )
                except ValueError:
                    if not preview_mode and mode == "fail":
                        raise
                    rating_invalid = True
                    rating = None
            if rating_invalid:
                invalid_ratings += 1
                rating_reason = f"Invalid rating '{rating_raw}'"
                _append_csv_diagnostic(
                    invalid_rating_rows,
                    row_number=row_number,
                    title=title,
                    reason=rating_reason,
                    raw_value=rating_raw,
                )
                if preview_mode:
                    if shelf == "read" or read_at is not None:
                        importable_invalid_work_keys.add(_csv_read_work_key(title, author))
                    continue
                if mode == "skip_row":
                    skipped += 1
                    _append_csv_diagnostic(
                        skip_reasons,
                        row_number=row_number,
                        title=title,
                        reason=rating_reason,
                        raw_value=rating_raw,
                    )
                    continue
            if shelf != "read" and read_at is None and (rating is None or rating <= 0):
                skipped += 1
                unrated_reason = (
                    f"Skipped shelf '{raw_shelf_value}'"
                    if raw_shelf_value
                    else "No read date or rating"
                )
                _append_csv_diagnostic(
                    skip_reasons,
                    row_number=row_number,
                    title=title,
                    reason=unrated_reason,
                    raw_value=raw_shelf_value,
                )
                continue
            raw_read_keys.append((title, author))
            bookward_id_raw = _first_present(row_map, *CUSTOM_CSV_BOOKWARD_ID_HEADERS)
            bookward_read_id = _parse_bookward_read_id(bookward_id_raw)
            work_key = (
                ("bookward_read_id", str(bookward_read_id))
                if bookward_read_id is not None
                else _csv_read_work_key(title, author)
            )
            review = _combine_csv_review_and_notes(review_raw, private_notes_raw)
            page_count = parse_page_count(
                _first_present(
                    row_map,
                    "number of pages",
                    "num_pages",
                    "pages",
                    "page_count",
                    "page count",
                )
            )
            tags = _extract_csv_tags(*raw_tag_values)
            entry = {
                "title": title,
                "author": author,
                "additional_authors": additional_authors,
                "rating": rating,
                "read_at": read_at,
                "isbn": isbn,
                "openlibrary_work_id": openlibrary_work_id,
                **({"bookward_id": bookward_id_raw} if bookward_id_raw else {}),
                **({"bookward_read_id": bookward_read_id} if bookward_read_id is not None else {}),
                "present_fields": present_fields,
                "source": source,
                "review": review,
                "page_count": page_count,
                "tags": tags,
                "owned": owned,
                "book_format": book_format,
                "moods": moods,
                "pace": pace,
                "narrator": narrator,
                "translator": translator,
                "original_language": original_language,
                "country": country,
                "publisher": publisher,
                "imprint": imprint,
                **({"publication_year": publication_year} if publication_year is not None else {}),
                "shelf_location": shelf_location,
                "acquisition_source": acquisition_source,
                "acquired_at": acquired_at,
                "purchase_price": purchase_price,
                "recommended_by": recommended_by,
                "copy_condition": copy_condition,
                "inventory_status": inventory_status,
                "last_verified_at": last_verified_at,
                "awards": awards,
                "copies": csv_copies,
                "completions": _build_row_completions(
                    row_read_dates,
                    read_at=read_at,
                    rating=rating,
                    review=review,
                    source=source,
                ),
            }
            if work_key in parsed_reads:
                duplicates_merged += 1
                _append_csv_diagnostic(
                    duplicate_rows,
                    row_number=row_number,
                    title=title,
                    reason="Merged duplicate book",
                    raw_value=author,
                )
                _merge_csv_read_entry(parsed_reads[work_key], entry)
                merged_work_id = book_openlibrary_work_id(parsed_reads[work_key])
                if merged_work_id:
                    work_key_by_ol_id.setdefault(merged_work_id, work_key)
            elif openlibrary_work_id and openlibrary_work_id in work_key_by_ol_id:
                duplicates_merged += 1
                _append_csv_diagnostic(
                    duplicate_rows,
                    row_number=row_number,
                    title=title,
                    reason="Merged duplicate book",
                    raw_value=author,
                )
                existing_key = work_key_by_ol_id[openlibrary_work_id]
                _merge_csv_read_entry(parsed_reads[existing_key], entry)
            else:
                parsed_reads[work_key] = entry
                if openlibrary_work_id:
                    work_key_by_ol_id[openlibrary_work_id] = work_key
    except csv.Error as exc:
        raise ValueError("CSV is malformed") from exc
    importable_invalid_ratings = sum(
        1 for key in importable_invalid_work_keys if key not in parsed_reads
    )
    tagged_books = sum(1 for entry in parsed_reads.values() if entry.get("tags"))
    unique_tags = len(
        {
            tag.casefold()
            for entry in parsed_reads.values()
            for tag in (entry.get("tags") or ())
        }
    )
    return {
        "source": source,
        "needs_column_mapping": False,
        **({"detected_headers": detected_headers} if detected_headers is not None else {}),
        **({"sample_columns": sample_columns} if sample_columns is not None else {}),
        **(
            {"suggested_column_map": suggested_column_map}
            if suggested_column_map is not None
            else {}
        ),
        **(
            {"applied_column_map": applied_column_map}
            if applied_column_map is not None
            else {}
        ),
        "has_shelf_column": has_shelf_column,
        "shelf_rows": shelf_rows,
        "shelf_counts": shelf_counts,
        "parsed_reads": parsed_reads,
        "raw_read_keys": raw_read_keys,
        "total_rows": total_rows,
        "ready_to_import": len(parsed_reads),
        "duplicates_merged": duplicates_merged,
        "skipped": skipped,
        "invalid_ratings": invalid_ratings,
        "importable_invalid_ratings": importable_invalid_ratings,
        "unique_tags": unique_tags,
        "tagged_books": tagged_books,
        "skip_reasons": skip_reasons,
        "truncated_skips": skipped > len(skip_reasons),
        "invalid_rating_rows": invalid_rating_rows,
        "truncated_invalid_ratings": invalid_ratings > len(invalid_rating_rows),
        "duplicate_rows": duplicate_rows,
        "truncated_duplicates": duplicates_merged > len(duplicate_rows),
    }


def _count_preview_existing_matches(
    parsed_reads: Mapping[tuple[str, ...], dict],
) -> tuple[int, int]:
    if not parsed_reads:
        return 0, 0
    try:
        with connect() as con:
            reconciler = ExistingReadReconciler(con)
    except sqlite3.Error:
        return 0, 0
    matched_existing = 0
    matched_by_id = 0
    for entry in parsed_reads.values():
        matched, _idx, _is_exact = reconciler.find_match(entry)
        if matched is not None:
            matched_existing += 1
            query_read_id = _parse_bookward_read_id(
                entry.get("bookward_read_id") or entry.get("bookward_id")
            )
            if query_read_id is not None and int(matched["id"]) == query_read_id:
                matched_by_id += 1
    return matched_existing, matched_by_id


def preview_csv(
    content: bytes,
    *,
    filename: str | None = None,
    column_map: Mapping[str, Any] | str | None = None,
) -> dict[str, Any]:
    parsed = _parse_csv_import(
        content,
        invalid_rating_mode="fail",
        preview_mode=True,
        filename=filename,
        column_map=column_map,
    )
    if parsed.get("needs_column_mapping"):
        shelves = parsed["shelf_counts"]
        return {
            "source": parsed["source"],
            "needs_column_mapping": True,
            "detected_headers": parsed.get("detected_headers", []),
            "sample_columns": parsed.get("sample_columns", []),
            "suggested_column_map": parsed.get("suggested_column_map", {}),
            "total_rows": parsed["total_rows"],
            "ready_to_import": 0,
            "matched_existing": 0,
            "matched_by_id": 0,
            "new_books": 0,
            "shelves": shelves,
            "shelf_items": 0,
            "active_loans": 0,
            "active_holds": 0,
            "duplicates_merged": 0,
            "skipped": 0,
            "invalid_ratings": 0,
            "importable_invalid_ratings": 0,
            "unique_tags": 0,
            "tagged_books": 0,
            "items": [],
            "truncated_items": False,
            "skip_reasons": [],
            "truncated_skips": False,
            "invalid_rating_rows": [],
            "truncated_invalid_ratings": False,
            "duplicate_rows": [],
            "truncated_duplicates": False,
        }
    parsed_reads: dict[tuple[str, ...], dict] = parsed["parsed_reads"]
    matched_existing, matched_by_id = _count_preview_existing_matches(parsed_reads)
    new_books = max(0, int(parsed["ready_to_import"]) - matched_existing)
    preview_only_fields: set[str] = set()
    for entry in parsed_reads.values():
        if entry.get("publication_year") is not None:
            preview_only_fields.add("publication_year")
    items: list[dict[str, Any]] = []
    for entry in list(parsed_reads.values())[:MAX_CSV_PREVIEW_ITEMS]:
        preview_only: dict[str, Any] = {}
        if entry.get("publication_year") is not None:
            preview_only["publication_year"] = entry["publication_year"]
        items.append(
            {
                "title": entry["title"],
                "author": entry["author"],
                "rating": entry["rating"],
                "read_at": entry["read_at"],
                **({"isbn": entry["isbn"]} if entry.get("isbn") else {}),
                **({"tags": list(entry["tags"])} if entry.get("tags") else {}),
                **({"owned": True} if entry.get("owned") else {}),
                **(
                    {"book_format": entry["book_format"]}
                    if entry.get("book_format")
                    else {}
                ),
                **({"narrator": entry["narrator"]} if entry.get("narrator") else {}),
                **({"translator": entry["translator"]} if entry.get("translator") else {}),
                **(
                    {"original_language": entry["original_language"]}
                    if entry.get("original_language")
                    else {}
                ),
                **({"country": entry["country"]} if entry.get("country") else {}),
                **({"publisher": entry["publisher"]} if entry.get("publisher") else {}),
                **({"imprint": entry["imprint"]} if entry.get("imprint") else {}),
                **({"moods": list(entry["moods"])} if entry.get("moods") else {}),
                **({"pace": entry["pace"]} if entry.get("pace") else {}),
                **(
                    {"shelf_location": entry["shelf_location"]}
                    if entry.get("shelf_location")
                    else {}
                ),
                **(
                    {"acquisition_source": entry["acquisition_source"]}
                    if entry.get("acquisition_source")
                    else {}
                ),
                **(
                    {"acquired_at": entry["acquired_at"]}
                    if entry.get("acquired_at")
                    else {}
                ),
                **(
                    {"purchase_price": entry["purchase_price"]}
                    if entry.get("purchase_price")
                    else {}
                ),
                **(
                    {"recommended_by": entry["recommended_by"]}
                    if entry.get("recommended_by")
                    else {}
                ),
                **(
                    {"copy_condition": entry["copy_condition"]}
                    if entry.get("copy_condition")
                    else {}
                ),
                **(
                    {"inventory_status": entry["inventory_status"]}
                    if entry.get("inventory_status")
                    else {}
                ),
                **(
                    {"last_verified_at": entry["last_verified_at"]}
                    if entry.get("last_verified_at")
                    else {}
                ),
                **({"awards": list(entry["awards"])} if entry.get("awards") else {}),
                **({"preview_only": preview_only} if preview_only else {}),
            }
        )
    shelves = parsed["shelf_counts"]
    return {
        "source": parsed["source"],
        "needs_column_mapping": False,
        **(
            {"detected_headers": parsed["detected_headers"]}
            if "detected_headers" in parsed
            else {}
        ),
        **(
            {"sample_columns": parsed["sample_columns"]}
            if "sample_columns" in parsed
            else {}
        ),
        **(
            {"suggested_column_map": parsed["suggested_column_map"]}
            if "suggested_column_map" in parsed
            else {}
        ),
        **(
            {"applied_column_map": parsed["applied_column_map"]}
            if "applied_column_map" in parsed
            else {}
        ),
        "total_rows": parsed["total_rows"],
        "ready_to_import": parsed["ready_to_import"],
        "matched_existing": matched_existing,
        "matched_by_id": matched_by_id,
        "new_books": new_books,
        "shelves": shelves,
        "shelf_items": sum(shelves.values()),
        "active_loans": int(parsed.get("active_loans") or 0),
        "active_holds": int(parsed.get("active_holds") or 0),
        **(
            {"collections": dict(parsed["collections"])}
            if isinstance(parsed.get("collections"), Mapping)
            else {}
        ),
        "duplicates_merged": parsed["duplicates_merged"],
        "skipped": parsed["skipped"],
        "invalid_ratings": parsed["invalid_ratings"],
        "importable_invalid_ratings": parsed["importable_invalid_ratings"],
        "unique_tags": parsed["unique_tags"],
        "tagged_books": parsed["tagged_books"],
        "items": items,
        "truncated_items": parsed["ready_to_import"] > len(items),
        **(
            {"preview_only_fields": sorted(preview_only_fields)}
            if preview_only_fields
            else {}
        ),
        "skip_reasons": parsed["skip_reasons"],
        "truncated_skips": parsed["truncated_skips"],
        "invalid_rating_rows": parsed["invalid_rating_rows"],
        "truncated_invalid_ratings": parsed["truncated_invalid_ratings"],
        "duplicate_rows": parsed["duplicate_rows"],
        "truncated_duplicates": parsed["truncated_duplicates"],
    }


def import_csv(
    content: bytes,
    *,
    connection=None,
    include_shelves: bool = False,
    include_diagnostics: bool = False,
    invalid_rating_mode: str = "fail",
    before_commit: Callable[[object], None] | None = None,
    filename: str | None = None,
    column_map: Mapping[str, Any] | str | None = None,
    conflict_mode: str = "merge",
) -> dict[str, Any]:
    normalized_conflict_mode = _normalize_conflict_mode(conflict_mode)
    parsed = _parse_csv_import(
        content,
        invalid_rating_mode=invalid_rating_mode,
        preview_mode=False,
        filename=filename,
        column_map=column_map,
    )
    parsed_reads = parsed["parsed_reads"]
    shelf_rows = parsed["shelf_rows"]
    loan_operations = parsed.get("loan_operations") or ()
    bookward_json_data = parsed.get("bookward_json_data")
    source = parsed["source"]
    count = len(parsed_reads)
    has_shelf_rows = bool(shelf_rows)
    synced_shelves = _persist_imported_history(
        [("shelf", shelf_rows)] if shelf_rows else (),
        read_count=count,
        csv_source=source,
        replace_shelves=has_shelf_rows or parsed["has_shelf_column"],
        parsed_reads=parsed_reads,
        raw_read_keys=parsed["raw_read_keys"],
        loan_operations=loan_operations,
        bookward_json_data=bookward_json_data,
        connection=connection,
        before_commit=before_commit,
        conflict_mode=normalized_conflict_mode,
    )
    result: dict[str, Any] = {"imported": count, "source": source}
    if include_shelves:
        result["shelves"] = synced_shelves
    if include_diagnostics:
        result.update(
            {
                "total_rows": parsed["total_rows"],
                "active_loans": int(parsed.get("active_loans") or 0),
                "active_holds": int(parsed.get("active_holds") or 0),
                **(
                    {"collections": dict(parsed["collections"])}
                    if isinstance(parsed.get("collections"), Mapping)
                    else {}
                ),
                "duplicates_merged": parsed["duplicates_merged"],
                "skipped": parsed["skipped"],
                "invalid_ratings": parsed["invalid_ratings"],
                "unique_tags": parsed["unique_tags"],
                "tagged_books": parsed["tagged_books"],
                "skip_reasons": parsed["skip_reasons"],
                "truncated_skips": parsed["truncated_skips"],
                "invalid_rating_rows": parsed["invalid_rating_rows"],
                "truncated_invalid_ratings": parsed["truncated_invalid_ratings"],
                "duplicate_rows": parsed["duplicate_rows"],
                "truncated_duplicates": parsed["truncated_duplicates"],
            }
        )
    return result


def import_goodreads_csv(content: bytes, *, connection=None):
    return int(import_csv(content, connection=connection)["imported"])

SOURCE_SYNC_CONCURRENCY = 8


class _SourceSyncSlot(NamedTuple):
    client: httpx.AsyncClient
    fetch_semaphore: asyncio.Semaphore
    commit_gate: asyncio.Event


_ACTIVE_SOURCE_CLIENT: ContextVar[httpx.AsyncClient | None] = ContextVar(
    "bookward_active_source_client", default=None
)
_ACTIVE_SOURCE_SYNC_SLOT: ContextVar[_SourceSyncSlot | None] = ContextVar(
    "bookward_active_source_sync_slot", default=None
)
_LAST_SOURCE_PARSE_URL: ContextVar[str] = ContextVar(
    "bookward_last_source_parse_url", default=""
)
_LAST_SOURCE_PARSE_TITLE: ContextVar[str] = ContextVar(
    "bookward_last_source_parse_title", default=""
)
_AWAITING_WORK_IDS: ContextVar[bool] = ContextVar(
    "bookward_awaiting_work_ids", default=False
)


def _source_client():
    return httpx.AsyncClient(
        timeout=settings.source_timeout_seconds,
        follow_redirects=False,
        trust_env=False,
        headers={
            "User-Agent": "Bookward/0.1 (+self-hosted book recommender)",
            "Accept-Encoding": "identity",
        },
    )


class _SourceSyncBatch:
    def __init__(
        self,
        client: httpx.AsyncClient | None,
        fetch_semaphore: asyncio.Semaphore,
        commit_gates: list[asyncio.Event],
    ) -> None:
        self.client = client
        self.fetch_semaphore = fetch_semaphore
        self._commit_gates = commit_gates

    @asynccontextmanager
    async def source_slot(self, index: int):
        if self.client is None:
            raise RuntimeError("Source sync batch has no active HTTP client")
        commit_gate = self._commit_gates[index]
        next_gate = self._commit_gates[index + 1]
        slot = _SourceSyncSlot(
            client=self.client,
            fetch_semaphore=self.fetch_semaphore,
            commit_gate=commit_gate,
        )
        token = _ACTIVE_SOURCE_SYNC_SLOT.set(slot)
        try:
            yield commit_gate
        finally:
            _ACTIVE_SOURCE_SYNC_SLOT.reset(token)
            next_gate.set()


@asynccontextmanager
async def source_sync_context(
    source_count: int, *, concurrency: int = SOURCE_SYNC_CONCURRENCY
):
    max_in_flight = max(1, int(concurrency))
    semaphore = asyncio.Semaphore(max_in_flight)
    gates = [asyncio.Event() for _ in range(max(0, int(source_count)) + 1)]
    gates[0].set()
    if source_count <= 0:
        yield _SourceSyncBatch(None, semaphore, gates)
        return
    async with _source_client() as client:
        yield _SourceSyncBatch(client, semaphore, gates)


@asynccontextmanager
async def _shared_or_owned_source_client():
    shared_client = _ACTIVE_SOURCE_CLIENT.get()
    if shared_client is not None:
        yield shared_client
        return
    async with _source_client() as owned_client:
        yield owned_client


@asynccontextmanager
async def _source_sync_fetch_scope():
    slot = _ACTIVE_SOURCE_SYNC_SLOT.get()
    if slot is None:
        yield
        return
    async with slot.fetch_semaphore:
        token = _ACTIVE_SOURCE_CLIENT.set(slot.client)
        try:
            yield
        finally:
            _ACTIVE_SOURCE_CLIENT.reset(token)


async def _wait_for_source_commit_gate() -> None:
    slot = _ACTIVE_SOURCE_SYNC_SLOT.get()
    if slot is not None:
        await slot.commit_gate.wait()


@asynccontextmanager
async def _request_pinned(client, method, url, *, params=None, headers=None, allow_http=False):
    target = await resolve_pinned_target_async(url, allow_http=allow_http)
    async with pinned_stream_async(
        client,
        method,
        target,
        params=params,
        headers=headers,
    ) as (response, _active_address):
        yield response


async def _request_openlibrary_json(
    client,
    path: str,
    *,
    raise_for_status: bool = True,
    redirect_error_label: str = "Open Library endpoint",
):
    """Fetch an Open Library JSON path with shared rate limiting and SSRF-pinned hops."""

    normalized_path = str(path or "").strip()
    if not normalized_path.startswith("/"):
        raise ValueError(f"{redirect_error_label} requires a relative path")
    url = f"https://openlibrary.org{normalized_path}"
    for _ in range(READ_WORK_IDENTITY_MAX_REDIRECTS + 1):
        await covers_module.wait_for_openlibrary_request_slot()
        async with _request_pinned(client, "GET", url) as response:
            location = response.headers.get("location", "").strip()
            if not response.is_redirect or not location:
                if response.status_code == 404 or (not raise_for_status and response.is_error):
                    return materialize_response(response, b"")
                if raise_for_status:
                    response.raise_for_status()
                body = await read_bounded_bytes_async(
                    response,
                    max_bytes=settings.source_max_bytes,
                    allowed_content_types=JSON_CONTENT_TYPES,
                    allow_missing_content_type=True,
                    content_type_error="Open Library returned an unsupported content type",
                    size_error="Open Library response is too large",
                )
                return materialize_response(response, body)

        target = urljoin(url, location)
        parsed = urlparse(target)
        if (
            parsed.scheme != "https"
            or parsed.hostname != "openlibrary.org"
            or parsed.port not in (None, 443)
            or parsed.username
            or parsed.password
        ):
            raise ValueError(f"{redirect_error_label} returned an unsafe redirect")
        url = target

    raise httpx.TooManyRedirects(f"Too many redirects from the {redirect_error_label}")


async def _request_openlibrary_edition(client, isbn13: str):
    """Follow Open Library's ISBN-to-edition redirect with every hop pinned.

    The generic pinned request intentionally does not follow redirects because
    doing so without validating each destination would bypass SSRF protections.
    Open Library's ISBN endpoint redirects to ``/books/<edition>.json``; allow
    only HTTPS redirects back to the same public catalog host.
    """

    return await _request_openlibrary_json(
        client,
        f"/isbn/{isbn13}.json",
        raise_for_status=True,
        redirect_error_label="Open Library ISBN endpoint",
    )


def _openlibrary_payload_titles(payload: object) -> list[str]:
    if not isinstance(payload, dict):
        return []
    raw_title = str(payload.get("title") or "").strip()
    if not raw_title:
        return []
    titles = [raw_title]
    subtitle = str(payload.get("subtitle") or "").strip()
    if subtitle:
        titles.append(f"{raw_title}: {subtitle}")
    return titles


def _openlibrary_payload_title_keys(payload: object) -> set[str]:
    return {
        key
        for candidate_title in _openlibrary_payload_titles(payload)
        if (key := folded_catalog_title_identity_key(candidate_title))
    }


def _openlibrary_work_from_edition(
    payload,
    requested_isbn13: str,
    *,
    read: dict | None = None,
    work_payload: object = None,
    resolved_authors: Iterable[str] = (),
) -> str:
    """Return a single verified Open Library work key for an ISBN edition."""

    if not isinstance(payload, dict):
        return ""
    edition_isbns = set()
    for field in ("isbn_13", "isbn_10"):
        values = payload.get(field) or []
        if isinstance(values, (str, int)):
            values = [values]
        if not isinstance(values, (list, tuple, set)):
            continue
        for value in values:
            isbn13, _isbn10 = isbn_parts(value)
            if isbn13:
                edition_isbns.add(isbn13)
    if not requested_isbn13 or requested_isbn13 not in edition_isbns:
        return ""

    works = payload.get("works") or []
    if not isinstance(works, list):
        return ""
    work_ids = set()
    for work in works:
        if not isinstance(work, dict):
            continue
        work_id = book_openlibrary_work_id(
            {"openlibrary_work_id": work.get("key", "")}
        )
        if work_id:
            work_ids.add(work_id)
    # An edition linked to several works is ambiguous for automatic exclusion.
    if len(work_ids) != 1:
        return ""
    candidate_work_id = next(iter(work_ids))
    if read is None:
        return candidate_work_id

    read_title = str(read.get("title") or "").strip()
    if not folded_catalog_title_identity_key(read_title):
        return ""
    edition_titles = _openlibrary_payload_titles(payload)
    if edition_titles:
        if not any(
            folded_title_matches(read_title, candidate_title)
            for candidate_title in edition_titles
        ):
            return ""
    else:
        work_titles = _openlibrary_payload_titles(work_payload)
        if not any(
            folded_title_matches(read_title, candidate_title)
            for candidate_title in work_titles
        ):
            return ""

    if not folded_author_matches(
        (read.get("author"), read.get("additional_authors")),
        resolved_authors,
    ):
        return ""
    return candidate_work_id


def _select_read_work_identity_batch(
    limit: int,
) -> tuple[list[tuple[float, dict]], int]:
    reads = rows("SELECT * FROM reads ORDER BY id")
    candidates = rows(
        "SELECT c.*,q.openlibrary_work_id quality_openlibrary_work_id,"
        "q.work_id quality_work_id,q.provider quality_provider,"
        "q.provider_id AS quality_provider_id,"
        "q.isbn13 quality_isbn13,q.isbn10 quality_isbn10,"
        "COALESCE(q.isbn_verified,0) quality_isbn_verified,"
        "q.quality_status quality_status,q.audit_version quality_audit_version,"
        "COALESCE(q.flags_json,'[]') AS flags_json "
        "FROM candidates c JOIN candidate_quality q ON q.candidate_id=c.id "
        "JOIN sources s ON s.id=c.source_id "
        "WHERE c.status IN ('new','recommended') "
        "AND q.quality_status='accepted' AND s.enabled=1"
    )

    candidates_by_author: dict[str, list[tuple[dict, WorkIdentityIndex]]] = {}
    for candidate in candidates:
        if not book_openlibrary_work_id(candidate):
            continue
        author_keys = book_row_author_identity_keys(candidate)
        if not author_keys:
            continue
        candidate_keys = book_row_identity_match_keys(candidate)
        for author_key in author_keys:
            candidates_by_author.setdefault(author_key, []).append(
                (candidate, candidate_keys)
            )

    now = datetime.now(UTC)
    retry_before = now - timedelta(days=READ_WORK_IDENTITY_RETRY_DAYS)
    targets: dict[int, tuple[float, dict]] = {}
    for read in reads:
        if not read.get("isbn") or read.get("openlibrary_work_id"):
            continue
        attempted_at = read.get("openlibrary_lookup_attempted_at")
        if attempted_at:
            try:
                attempted = datetime.fromisoformat(str(attempted_at))
            except ValueError:
                attempted = retry_before - timedelta(seconds=1)
            if attempted.tzinfo is None:
                attempted = attempted.replace(tzinfo=UTC)
            if attempted > retry_before:
                continue

        read_author_keys = book_row_author_identity_keys(read)
        if not read_author_keys:
            continue
        seen_candidate_ids: set[int] = set()
        author_candidates: list[tuple[dict, WorkIdentityIndex]] = []
        for author_key in read_author_keys:
            for candidate, candidate_keys in candidates_by_author.get(author_key, ()):
                candidate_id = int(candidate["id"])
                if candidate_id not in seen_candidate_ids:
                    seen_candidate_ids.add(candidate_id)
                    author_candidates.append((candidate, candidate_keys))
        if not author_candidates:
            continue
        read_keys = book_row_identity_match_keys(read)
        unmatched = [
            candidate
            for candidate, candidate_keys in author_candidates
            if not read_keys.matches_index(candidate_keys)
        ]
        if not unmatched:
            continue
        isbn13, _isbn10 = isbn_parts(read.get("isbn"))
        if not isbn13:
            continue
        priority = max(float(candidate.get("score") or 0) for candidate in unmatched)
        previous = targets.get(int(read["id"]))
        if previous is None or priority > previous[0]:
            targets[int(read["id"])] = (priority, read)

    batch_size = max(1, min(int(limit), READ_WORK_IDENTITY_BATCH_SIZE))
    batch = sorted(
        targets.values(),
        key=lambda item: (-item[0], int(item[1]["id"])),
    )[:batch_size]
    return batch, len(targets)


def read_work_identities_refresh_remaining() -> int:
    """Count ISBN-bearing reads due for Open Library work-identity resolution."""

    _batch, total_targets = _select_read_work_identity_batch(1)
    return total_targets


def _read_author_keys(read):
    return folded_author_cache_key(read.get("author"), read.get("additional_authors"))


def _read_lookup_current(con, expected) -> bool:
    """Recheck the inputs used to verify a catalog response under the write lock."""
    row = con.execute(
        "SELECT title,author,additional_authors,isbn,openlibrary_work_id FROM reads WHERE id=?",
        (expected["id"],),
    ).fetchone()
    if row is None:
        return False
    current = dict(row)
    return (
        read_metadata_identity_hash(current) == read_metadata_identity_hash(expected)
        and _read_author_keys(current) == _read_author_keys(expected)
    )


class _ReadWorkLookup(NamedTuple):
    read: dict
    work_id: str
    attempted_at: str
    ddc: str | None
    lcc: str | None
    authors: tuple[str, ...] = ()


def _persist_read_work_identity_updates(updates: list[_ReadWorkLookup]) -> tuple[int, bool]:
    matched = 0
    stale = False
    with transaction() as con:
        for read, work_id, attempted_at, edition_ddc, edition_lcc, authors in updates:
            if not _read_lookup_current(con, read):
                stale = True
                continue
            read_id = read["id"]
            if not work_id:
                con.execute(
                    "UPDATE reads SET openlibrary_lookup_attempted_at=? WHERE id=?",
                    (attempted_at, read_id),
                )
                continue
            con.execute(
                "UPDATE reads SET openlibrary_work_id=?,"
                "openlibrary_lookup_attempted_at=? WHERE id=?",
                (work_id, attempted_at, read_id),
            )
            matched += 1
            clean_ddc = normalize_ddc(edition_ddc)
            clean_lcc = normalize_lcc(edition_lcc)
            if not authors and clean_ddc is None and clean_lcc is None:
                continue
            identity_hash = read_metadata_identity_hash({**read, "openlibrary_work_id": work_id})
            # A work lookup is not a full metadata refresh. Remember the
            # public author matches, leaving the first metadata fetch due.
            provenance = {"work_lookup_authors": authors} if authors else {}
            con.execute(
                """INSERT INTO read_metadata(
                    read_id,verified_work_id,identity_provider,identity_provider_id,identity_hash,
                    ddc,lcc,metadata_provenance
                )
                VALUES(?,?,'openlibrary',?,?,?,?,?)
                ON CONFLICT(read_id) DO UPDATE SET
                    ddc=COALESCE(read_metadata.ddc, excluded.ddc),
                    lcc=COALESCE(read_metadata.lcc, excluded.lcc)""",
                (read_id, work_id, work_id, identity_hash, clean_ddc, clean_lcc, json.dumps(provenance)),
            )
    return matched, stale


async def refresh_read_work_identities(
    limit: int = READ_WORK_IDENTITY_BATCH_SIZE,
) -> dict[str, int]:
    """Cache verified Open Library work IDs for reads that could collide.

    ISBN lookups are limited to reads by an author with an active, accepted
    Open Library candidate whose title/edition identity does not already match.
    This keeps requests focused and lets the exact work key, rather than fuzzy
    title translation, decide whether two rows describe one work.
    """

    batch, total_targets = await asyncio.to_thread(
        _select_read_work_identity_batch, limit
    )
    if not batch:
        return {"checked": 0, "matched": 0, "lookup_failures": 0, "remaining": 0}

    updates = []
    lookup_failures = 0
    author_cache: dict[str, str] = {}
    async with metadata_client() as client:
        for _priority, read in batch:
            isbn13, _isbn10 = isbn_parts(read.get("isbn"))
            work_id = ""
            resolved_authors: list[str] = []
            edition_ddc: str | None = None
            edition_lcc: str | None = None
            try:
                response = await _request_openlibrary_edition(client, isbn13)
                if response.status_code != 404:
                    response.raise_for_status()
                    edition_payload = response.json()
                    if isinstance(edition_payload, dict):
                        edition_ddc = extract_openlibrary_ddc(
                            edition_payload.get("dewey_decimal_class")
                        )
                        edition_lcc = extract_openlibrary_lcc(
                            edition_payload.get("lc_classifications")
                        )
                    candidate_work_id = _openlibrary_work_from_edition(
                        edition_payload, isbn13
                    )
                    if candidate_work_id:
                        inline_authors, author_keys = _extract_openlibrary_author_refs(
                            edition_payload
                        )
                        work_payload: object = None
                        edition_has_title = bool(
                            _openlibrary_payload_title_keys(edition_payload)
                        )
                        if (not inline_authors and not author_keys) or not edition_has_title:
                            work_resp = await _request_openlibrary_json(
                                client,
                                f"{candidate_work_id}.json",
                                raise_for_status=True,
                                redirect_error_label="Open Library work endpoint",
                            )
                            if work_resp.status_code != 404:
                                work_payload = work_resp.json()
                                if isinstance(work_payload, dict) and str(work_payload.get("key") or "") == candidate_work_id:
                                    work_inline, work_keys = _extract_openlibrary_author_refs(
                                        work_payload
                                    )
                                    seen_inline = {item.casefold() for item in inline_authors}
                                    for name in work_inline:
                                        if name.casefold() not in seen_inline:
                                            seen_inline.add(name.casefold())
                                            inline_authors.append(name)
                                    seen_keys = set(author_keys)
                                    for key in work_keys:
                                        if key not in seen_keys and len(author_keys) < 8:
                                            seen_keys.add(key)
                                            author_keys.append(key)
                                else:
                                    work_payload = None

                        resolved_authors = list(inline_authors)
                        seen_resolved = {item.casefold() for item in resolved_authors}
                        for author_key in author_keys:
                            if author_key in author_cache:
                                cached_name = author_cache[author_key]
                            else:
                                author_resp = await _request_openlibrary_json(
                                    client,
                                    f"{author_key}.json",
                                    raise_for_status=True,
                                    redirect_error_label="Open Library author endpoint",
                                )
                                cached_name = ""
                                if author_resp.status_code != 404:
                                    author_json = author_resp.json()
                                    if isinstance(author_json, dict):
                                        cached_name = str(
                                            author_json.get("name")
                                            or author_json.get("personal_name")
                                            or ""
                                        ).strip()
                                author_cache[author_key] = cached_name
                            if cached_name and cached_name.casefold() not in seen_resolved:
                                seen_resolved.add(cached_name.casefold())
                                resolved_authors.append(cached_name)

                        work_id = _openlibrary_work_from_edition(
                            edition_payload,
                            isbn13,
                            read=read,
                            work_payload=work_payload,
                            resolved_authors=resolved_authors,
                        )
            except Exception:
                # A failed optional lookup must not block recommendation
                # serving. Its attempt timestamp also prevents a tight retry.
                lookup_failures += 1
            updates.append(
                _ReadWorkLookup(
                    read,
                    work_id,
                    datetime.now(UTC).isoformat(timespec="microseconds"),
                    edition_ddc,
                    edition_lcc,
                    tuple(
                        name[:200] for name in resolved_authors
                        if folded_author_matches((read.get("author"), read.get("additional_authors")), name)
                    )[:16] if work_id and read.get("additional_authors") else (),
                )
            )

    matched, stale = await asyncio.to_thread(_persist_read_work_identity_updates, updates)
    remaining = max(0, total_targets - len(batch))
    if stale:
        remaining = await asyncio.to_thread(read_work_identities_refresh_remaining)
    return {
        "checked": len(batch),
        "matched": matched,
        "lookup_failures": lookup_failures,
        "remaining": remaining,
    }


_PROJECTED_READ_METADATA_KEYS = frozenset(
    {
        "quality_work_id",
        "quality_provider",
        "read_metadata_work_id",
        "read_metadata_identity_provider",
        "read_metadata_identity_provider_id",
        "read_metadata_identity_hash",
    }
)


def _index_verified_read_metadata_rows(metadata_rows) -> dict[int, dict]:
    metadata_by_read_id: dict[int, dict] = {}
    for metadata in metadata_rows:
        try:
            read_id = int(metadata["read_id"])
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        metadata_by_read_id[read_id] = dict(metadata)
    return metadata_by_read_id


def _project_read_identity_row(read, metadata_by_read_id: dict[int, dict]) -> dict:
    item = dict(read)
    try:
        metadata = metadata_by_read_id.get(int(item["id"]))
    except (KeyError, TypeError, ValueError, OverflowError):
        metadata = None
    if metadata is None:
        return item

    if str(metadata.get("identity_hash") or "") != read_metadata_identity_hash(item):
        return item
    if str(metadata.get("identity_provider") or "").strip().casefold() != "openlibrary":
        return item

    work_id = book_openlibrary_work_id(
        {"openlibrary_work_id": metadata.get("verified_work_id") or ""}
    )
    provider_work_id = book_openlibrary_work_id(
        {"openlibrary_work_id": metadata.get("identity_provider_id") or ""}
    )
    if not work_id or work_id != provider_work_id:
        return item

    current_work_id = book_openlibrary_work_id(item)
    if current_work_id and current_work_id != work_id:
        return item

    item.update(
        quality_work_id=work_id,
        quality_provider="openlibrary",
        read_metadata_work_id=work_id,
        read_metadata_identity_provider="openlibrary",
        read_metadata_identity_provider_id=provider_work_id,
        read_metadata_identity_hash=str(metadata["identity_hash"]),
    )
    return item


def read_identity_rows_with_current_verified_work_ids(reads, metadata_rows):
    """Project fresh, provider-consistent verified work IDs onto read rows.

    Read metadata is a cache, not an authority over the live read row. Its
    identity hash must still match the live read, and the persisted Open
    Library work ID must agree with the provider identity that was verified.
    If the read already carries a different Open Library work ID, its metadata
    row is ignored so the projection cannot replace a raw identity key.
    """

    read_rows = [dict(read) for read in reads]
    if not read_rows:
        return []
    read_ids: set[int] = set()
    for read in read_rows:
        try:
            read_ids.add(int(read["id"]))
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
    if not read_ids:
        return read_rows
    metadata_rows = list(metadata_rows)
    if not metadata_rows:
        return read_rows

    def matching_metadata_rows():
        for metadata in metadata_rows:
            try:
                read_id = int(metadata["read_id"])
            except (KeyError, TypeError, ValueError, OverflowError):
                continue
            if read_id in read_ids:
                yield metadata

    metadata_by_read_id = _index_verified_read_metadata_rows(matching_metadata_rows())
    return [
        _project_read_identity_row(read, metadata_by_read_id)
        for read in read_rows
    ]


def load_verified_read_metadata_rows_in_connection(con) -> list[dict]:
    """Return verified ``read_metadata`` rows when the table exists."""

    try:
        return [
            dict(item)
            for item in con.execute(
                "SELECT read_id,verified_work_id,identity_provider,"
                "identity_provider_id,identity_hash "
                "FROM read_metadata WHERE verified_work_id!=''"
            ).fetchall()
        ]
    except sqlite3.OperationalError as exc:
        if "no such table: read_metadata" not in str(exc).casefold():
            raise
        return []


def transition_matching_shortlist_candidates_to_read(
    con, items, *, transfer_links: bool = True
) -> list[int]:
    """Transition all shortlisted (`saved` / `imported`) candidates matching ``items`` to `read`."""

    rows_list = [dict(item) for item in items if item]
    if not rows_list:
        return []
    quality_projection = candidate_quality_identity_projection(
        con, exclude_quarantined=True
    )
    shortlist_where = candidate_on_shortlist_sql(con, "c")
    shortlisted = [
        dict(row)
        for row in con.execute(
            f"SELECT c.id,c.title,c.author,c.cover_url,c.source_url,c.isbn13,c.isbn10,c.tags,c.owned,c.book_format,c.content_warnings,"
            f"c.narrator,c.translator,c.original_language,c.country,c.shelf_location,c.acquisition_source,c.acquired_at,c.purchase_price,c.recommended_by,"
            f"c.copy_condition,c.inventory_status,c.last_verified_at,c.moods,c.pace,c.audio_minutes,{quality_projection} "
            "FROM candidates c "
            "LEFT JOIN candidate_quality q ON q.candidate_id=c.id "
            f"WHERE {shortlist_where} "
            "ORDER BY c.id"
        ).fetchall()
    ]
    if not shortlisted:
        return []
    read_index = ReadIdentityIndex.from_reads(rows_list, retain_rows=True)
    matched_ids: list[int] = []
    link_target_read_id_by_candidate_id: dict[int, int] = {}
    tags_by_read_id: dict[int, list[str]] = {}
    owned_by_read_id: dict[int, int] = {}
    format_by_read_id: dict[int, str] = {}
    content_warnings_by_read_id: dict[int, list[str]] = {}
    narrator_by_read_id: dict[int, str] = {}
    translator_by_read_id: dict[int, str] = {}
    original_language_by_read_id: dict[int, str] = {}
    country_by_read_id: dict[int, str] = {}
    shelf_location_by_read_id: dict[int, str] = {}
    acquisition_source_by_read_id: dict[int, str] = {}
    acquired_at_by_read_id: dict[int, str] = {}
    purchase_price_by_read_id: dict[int, str] = {}
    recommended_by_by_read_id: dict[int, str] = {}
    copy_condition_by_read_id: dict[int, str] = {}
    inventory_status_by_read_id: dict[int, str] = {}
    last_verified_at_by_read_id: dict[int, str] = {}
    moods_by_read_id: dict[int, list[str]] = {}
    pace_by_read_id: dict[int, str] = {}
    audio_minutes_by_read_id: dict[int, int] = {}
    custom_cover_url_by_read_id: dict[int, str] = {}
    for candidate in shortlisted:
        matched_rows = read_index.matching_rows(candidate)
        if not matched_rows:
            continue
        candidate_id = int(candidate["id"])
        matched_ids.append(candidate_id)
        target_read_ids: list[int] = []
        for matched_row in matched_rows:
            if not isinstance(matched_row, Mapping):
                continue
            raw_read_id = matched_row.get("read_id")
            if isinstance(raw_read_id, bool) or raw_read_id is None:
                continue
            try:
                read_id = int(raw_read_id)
            except (TypeError, ValueError):
                continue
            if read_id > 0 and read_id not in target_read_ids:
                target_read_ids.append(read_id)
        if target_read_ids:
            link_target_read_id_by_candidate_id[candidate_id] = target_read_ids[0]
        candidate_tags = parse_stored_personal_tags(candidate.get("tags"))
        candidate_owned = int(bool(candidate.get("owned")))
        candidate_format = normalize_book_format(candidate.get("book_format"))
        candidate_content_warnings = normalize_content_warnings_note(
            candidate.get("content_warnings")
        )
        candidate_narrator = normalize_contributor_credit(candidate.get("narrator"))
        candidate_translator = normalize_contributor_credit(candidate.get("translator"))
        candidate_original_language = normalize_original_language(
            candidate.get("original_language")
        )
        candidate_country = normalize_country(candidate.get("country"))
        candidate_shelf_location = normalize_shelf_location(
            candidate.get("shelf_location")
        )
        candidate_acquisition_source = normalize_acquisition_source(
            candidate.get("acquisition_source")
        )
        candidate_acquired_at = normalize_acquired_at(candidate.get("acquired_at"))
        candidate_purchase_price = normalize_purchase_price(
            candidate.get("purchase_price")
        )
        candidate_recommended_by = normalize_recommended_by(candidate.get("recommended_by"))
        candidate_copy_condition = normalize_copy_condition(
            candidate.get("copy_condition")
        )
        candidate_inventory_status = normalize_inventory_status(
            candidate.get("inventory_status")
        )
        candidate_last_verified_at = normalize_last_verified_at(
            candidate.get("last_verified_at")
        )
        candidate_moods = parse_stored_moods(candidate.get("moods"))
        candidate_pace = normalize_pace(candidate.get("pace"))
        candidate_audio_minutes = normalize_audio_minutes(candidate.get("audio_minutes"))
        candidate_custom_cover_url = (
            user_safe_cover_url(candidate.get("cover_url")) or None
            if candidate_has_user_cover(con, candidate_id)
            else None
        )
        if (
            not candidate_tags
            and not candidate_owned
            and candidate_format is None
            and candidate_content_warnings is None
            and candidate_narrator is None
            and candidate_translator is None
            and candidate_original_language is None
            and candidate_country is None
            and candidate_shelf_location is None
            and candidate_acquisition_source is None
            and candidate_acquired_at is None
            and candidate_purchase_price is None
            and candidate_recommended_by is None
            and candidate_copy_condition is None
            and candidate_inventory_status is None
            and candidate_last_verified_at is None
            and not candidate_moods
            and candidate_pace is None
            and candidate_audio_minutes is None
            and candidate_custom_cover_url is None
        ):
            continue
        for read_id in target_read_ids:
            if candidate_tags:
                tags_by_read_id.setdefault(read_id, []).extend(candidate_tags)
            if candidate_owned:
                owned_by_read_id[read_id] = 1
            if candidate_format is not None and read_id not in format_by_read_id:
                format_by_read_id[read_id] = candidate_format
            if candidate_content_warnings is not None:
                content_warnings_by_read_id.setdefault(read_id, []).append(
                    candidate_content_warnings
                )
            if candidate_narrator is not None and read_id not in narrator_by_read_id:
                narrator_by_read_id[read_id] = candidate_narrator
            if candidate_translator is not None and read_id not in translator_by_read_id:
                translator_by_read_id[read_id] = candidate_translator
            if (
                candidate_original_language is not None
                and read_id not in original_language_by_read_id
            ):
                original_language_by_read_id[read_id] = candidate_original_language
            if candidate_country is not None and read_id not in country_by_read_id:
                country_by_read_id[read_id] = candidate_country
            if (
                candidate_shelf_location is not None
                and read_id not in shelf_location_by_read_id
            ):
                shelf_location_by_read_id[read_id] = candidate_shelf_location
            if (
                candidate_acquisition_source is not None
                and read_id not in acquisition_source_by_read_id
            ):
                acquisition_source_by_read_id[read_id] = candidate_acquisition_source
            if (
                candidate_acquired_at is not None
                and read_id not in acquired_at_by_read_id
            ):
                acquired_at_by_read_id[read_id] = candidate_acquired_at
            if (
                candidate_purchase_price is not None
                and read_id not in purchase_price_by_read_id
            ):
                purchase_price_by_read_id[read_id] = candidate_purchase_price
            if (
                candidate_recommended_by is not None
                and read_id not in recommended_by_by_read_id
            ):
                recommended_by_by_read_id[read_id] = candidate_recommended_by
            if (
                candidate_copy_condition is not None
                and read_id not in copy_condition_by_read_id
            ):
                copy_condition_by_read_id[read_id] = candidate_copy_condition
            if (
                candidate_inventory_status is not None
                and read_id not in inventory_status_by_read_id
            ):
                inventory_status_by_read_id[read_id] = candidate_inventory_status
            if (
                candidate_last_verified_at is not None
                and read_id not in last_verified_at_by_read_id
            ):
                last_verified_at_by_read_id[read_id] = candidate_last_verified_at
            if candidate_moods:
                moods_by_read_id.setdefault(read_id, []).extend(candidate_moods)
            if candidate_pace is not None and read_id not in pace_by_read_id:
                pace_by_read_id[read_id] = candidate_pace
            if (
                candidate_audio_minutes is not None
                and read_id not in audio_minutes_by_read_id
            ):
                audio_minutes_by_read_id[read_id] = candidate_audio_minutes
            if (
                candidate_custom_cover_url is not None
                and read_id not in custom_cover_url_by_read_id
            ):
                custom_cover_url_by_read_id[read_id] = candidate_custom_cover_url
    defer_clear_sql = (
        "defer_until=NULL,defer_reason=NULL,defer_return_status=NULL,"
        if candidate_defer_return_sql(con) != "NULL"
        else ""
    )
    for start in range(0, len(matched_ids), 400):
        chunk = matched_ids[start : start + 400]
        placeholders = ",".join("?" for _ in chunk)
        con.execute(
            f"UPDATE candidates SET status='read',shortlist_position=NULL,{defer_clear_sql}"
            f"updated_at=CURRENT_TIMESTAMP WHERE id IN ({placeholders})",
            chunk,
        )
    if transfer_links and link_target_read_id_by_candidate_id:
        for candidate_id, read_id in link_target_read_id_by_candidate_id.items():
            try:
                transfer_book_links_in_connection(
                    con,
                    source_kind="candidate",
                    source_id=candidate_id,
                    target_kind="read",
                    target_id=read_id,
                )
            except (
                BookLoanTransferConflictError,
                CustomListNoteMergeConflictError,
            ):
                continue
    metadata_read_ids = list(
        dict.fromkeys(
            (
                *tags_by_read_id.keys(),
                *owned_by_read_id.keys(),
                *format_by_read_id.keys(),
                *content_warnings_by_read_id.keys(),
                *narrator_by_read_id.keys(),
                *translator_by_read_id.keys(),
                *original_language_by_read_id.keys(),
                *country_by_read_id.keys(),
                *shelf_location_by_read_id.keys(),
                *acquisition_source_by_read_id.keys(),
                *acquired_at_by_read_id.keys(),
                *purchase_price_by_read_id.keys(),
                *recommended_by_by_read_id.keys(),
                *copy_condition_by_read_id.keys(),
                *inventory_status_by_read_id.keys(),
                *last_verified_at_by_read_id.keys(),
                *moods_by_read_id.keys(),
                *pace_by_read_id.keys(),
                *audio_minutes_by_read_id.keys(),
                *custom_cover_url_by_read_id.keys(),
            )
        )
    )
    if metadata_read_ids:
        existing_meta_by_read_id: dict[
            int,
            tuple[
                list[str],
                int,
                str | None,
                str | None,
                str | None,
                str | None,
                str | None,
                str | None,
                str | None,
                str | None,
                str | None,
                str | None,
                str | None,
                str | None,
                str | None,
                str | None,
                list[str],
                str | None,
                int | None,
                str | None,
            ],
        ] = {}
        for start in range(0, len(metadata_read_ids), 400):
            chunk = metadata_read_ids[start : start + 400]
            placeholders = ",".join("?" for _ in chunk)
            for read_row in con.execute(
                f"SELECT id,tags,owned,book_format,content_warnings,narrator,translator,original_language,country,"
                f"shelf_location,acquisition_source,acquired_at,purchase_price,recommended_by,"
                f"copy_condition,inventory_status,last_verified_at,moods,pace,audio_minutes,custom_cover_url "
                f"FROM reads WHERE id IN ({placeholders})",
                chunk,
            ).fetchall():
                existing_meta_by_read_id[int(read_row["id"])] = (
                    parse_stored_personal_tags(read_row["tags"]),
                    int(bool(read_row["owned"])),
                    normalize_book_format(read_row["book_format"]),
                    normalize_content_warnings_note(read_row["content_warnings"]),
                    normalize_contributor_credit(read_row["narrator"]),
                    normalize_contributor_credit(read_row["translator"]),
                    normalize_original_language(read_row["original_language"]),
                    normalize_country(read_row["country"]),
                    normalize_shelf_location(read_row["shelf_location"]),
                    normalize_acquisition_source(read_row["acquisition_source"]),
                    normalize_acquired_at(read_row["acquired_at"]),
                    normalize_purchase_price(read_row["purchase_price"]),
                    normalize_recommended_by(read_row["recommended_by"]),
                    normalize_copy_condition(read_row["copy_condition"]),
                    normalize_inventory_status(read_row["inventory_status"]),
                    normalize_last_verified_at(read_row["last_verified_at"]),
                    parse_stored_moods(read_row["moods"]),
                    normalize_pace(read_row["pace"]),
                    normalize_audio_minutes(read_row["audio_minutes"]),
                    user_safe_cover_url(read_row["custom_cover_url"]) or None,
                )
        for read_id in metadata_read_ids:
            if read_id not in existing_meta_by_read_id:
                continue
            (
                existing_tags,
                existing_owned,
                existing_format,
                existing_content_warnings,
                existing_narrator,
                existing_translator,
                existing_original_language,
                existing_country,
                existing_shelf_location,
                existing_acquisition_source,
                existing_acquired_at,
                existing_purchase_price,
                existing_recommended_by,
                existing_copy_condition,
                existing_inventory_status,
                existing_last_verified_at,
                existing_moods,
                existing_pace,
                existing_audio_minutes,
                existing_custom_cover_url,
            ) = existing_meta_by_read_id[read_id]
            incoming_tags = tags_by_read_id.get(read_id, [])
            merged_tags = normalize_personal_tags([*existing_tags, *incoming_tags])
            merged_owned = 1 if (existing_owned or owned_by_read_id.get(read_id, 0)) else 0
            merged_format = existing_format or format_by_read_id.get(read_id)
            incoming_content_warnings = content_warnings_by_read_id.get(read_id, [])
            merged_content_warnings = merge_content_warnings_notes(
                existing_content_warnings,
                *incoming_content_warnings,
            )
            merged_narrator = existing_narrator or narrator_by_read_id.get(read_id)
            merged_translator = existing_translator or translator_by_read_id.get(read_id)
            merged_original_language = (
                existing_original_language or original_language_by_read_id.get(read_id)
            )
            merged_country = existing_country or country_by_read_id.get(read_id)
            merged_shelf_location = (
                existing_shelf_location or shelf_location_by_read_id.get(read_id)
            )
            merged_acquisition_source = (
                existing_acquisition_source
                or acquisition_source_by_read_id.get(read_id)
            )
            merged_acquired_at = existing_acquired_at or acquired_at_by_read_id.get(
                read_id
            )
            merged_purchase_price = (
                existing_purchase_price or purchase_price_by_read_id.get(read_id)
            )
            merged_recommended_by = (
                existing_recommended_by or recommended_by_by_read_id.get(read_id)
            )
            merged_copy_condition = (
                existing_copy_condition or copy_condition_by_read_id.get(read_id)
            )
            merged_inventory_status = (
                existing_inventory_status or inventory_status_by_read_id.get(read_id)
            )
            merged_last_verified_at = (
                existing_last_verified_at or last_verified_at_by_read_id.get(read_id)
            )
            merged_moods = merge_moods(existing_moods, moods_by_read_id.get(read_id, []))
            merged_pace = existing_pace or pace_by_read_id.get(read_id)
            merged_audio_minutes = (
                existing_audio_minutes or audio_minutes_by_read_id.get(read_id)
            )
            merged_custom_cover_url = (
                existing_custom_cover_url or custom_cover_url_by_read_id.get(read_id)
            )
            if (
                merged_tags != existing_tags
                or merged_owned != existing_owned
                or merged_format != existing_format
                or merged_content_warnings != existing_content_warnings
                or merged_narrator != existing_narrator
                or merged_translator != existing_translator
                or merged_original_language != existing_original_language
                or merged_country != existing_country
                or merged_shelf_location != existing_shelf_location
                or merged_acquisition_source != existing_acquisition_source
                or merged_acquired_at != existing_acquired_at
                or merged_purchase_price != existing_purchase_price
                or merged_recommended_by != existing_recommended_by
                or merged_copy_condition != existing_copy_condition
                or merged_inventory_status != existing_inventory_status
                or merged_last_verified_at != existing_last_verified_at
                or merged_moods != existing_moods
                or merged_pace != existing_pace
                or merged_audio_minutes != existing_audio_minutes
                or merged_custom_cover_url != existing_custom_cover_url
            ):
                con.execute(
                    "UPDATE reads SET tags=?, owned=?, book_format=?, content_warnings=?, "
                    "narrator=?, translator=?, original_language=?, country=?, "
                    "shelf_location=?, acquisition_source=?, acquired_at=?, purchase_price=?, "
                    "recommended_by=?, copy_condition=?, inventory_status=?, last_verified_at=?, "
                    "moods=?, pace=?, audio_minutes=?, custom_cover_url=? WHERE id=?",
                    (
                        json.dumps(merged_tags, ensure_ascii=False),
                        merged_owned,
                        merged_format,
                        merged_content_warnings,
                        merged_narrator,
                        merged_translator,
                        merged_original_language,
                        merged_country,
                        merged_shelf_location,
                        merged_acquisition_source,
                        merged_acquired_at,
                        merged_purchase_price,
                        merged_recommended_by,
                        merged_copy_condition,
                        merged_inventory_status,
                        merged_last_verified_at,
                        serialize_moods_for_storage(merged_moods),
                        merged_pace,
                        merged_audio_minutes,
                        merged_custom_cover_url,
                        read_id,
                    ),
                )
    if matched_ids:
        ranked_where = candidate_on_shortlist_sql(con, "")
        ranked_rows = con.execute(
            "SELECT id, shortlist_position FROM candidates "
            f"WHERE {ranked_where} AND shortlist_position IS NOT NULL "
            "ORDER BY shortlist_position ASC, score DESC, title COLLATE NOCASE ASC, id ASC"
        ).fetchall()
        for expected_pos, ranked_row in enumerate(ranked_rows, start=1):
            if ranked_row["shortlist_position"] != expected_pos:
                con.execute(
                    "UPDATE candidates SET shortlist_position=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (expected_pos, int(ranked_row["id"])),
                )
    return matched_ids


def delete_matching_goodreads_shelf_items_in_connection(
    con,
    items,
    *,
    sources: Iterable[str] | None = None,
) -> None:
    """Remove tracker shelf rows promoted to completed reads."""

    pairs = list(
        dict.fromkeys(
            (str(item.get("title") or ""), str(item.get("author") or ""))
            for item in items
            if item
        )
    )
    if not pairs:
        return
    if sources is None:
        con.executemany(
            "DELETE FROM goodreads_shelf_items WHERE title=? AND author=?",
            pairs,
        )
        return
    source_scope = tuple(dict.fromkeys(str(source) for source in sources if source))
    if not source_scope:
        return
    source_marks = ",".join("?" for _ in source_scope)
    con.executemany(
        "DELETE FROM goodreads_shelf_items "
        f"WHERE source IN ({source_marks}) AND title=? AND author=?",
        [(*source_scope, title, author) for title, author in pairs],
    )


class _ReadAuthorSupport(NamedTuple):
    work: bool
    metadata: bool
    codes_only: bool = False


def read_catalog_author_support(con, source, destination) -> _ReadAuthorSupport:
    """If an author key disappeared, check all catalog contributors again.

    Coauthor additions normally leave the stored identity alone. But a changed
    contributor list can also change how an inverted name is parsed.
    """
    if (
        source.get("author") == destination.get("author")
        and source.get("additional_authors") == destination.get("additional_authors")
    ) or set(_read_author_keys(source)).issubset(_read_author_keys(destination)):
        return _ReadAuthorSupport(True, True)
    authors = (destination.get("author"), destination.get("additional_authors"))
    work_id = book_openlibrary_work_id({"openlibrary_work_id": source.get("openlibrary_work_id")})
    # Imported work IDs and old edition-only matches have no catalog author
    # payload. Preserve these independent claims when the primary author still
    # matches, including initials on another edition of the same book.
    same_primary = folded_author_matches(source.get("author"), authors)
    legacy_work = bool(work_id and same_primary)
    metadata = con.execute(
        "SELECT identity_provider,identity_provider_id,identity_evidence,metadata_provenance,"
        "verified_work_id,ddc,lcc "
        "FROM read_metadata WHERE read_id=?", (source["id"],),
    ).fetchone()
    if metadata is None:
        return _ReadAuthorSupport(legacy_work, legacy_work)
    try:
        provenance = json.loads(metadata["metadata_provenance"])
    except (TypeError, ValueError):
        return _ReadAuthorSupport(legacy_work, False)
    if not isinstance(provenance, dict):
        return _ReadAuthorSupport(legacy_work, False)
    work_supported = (
        bool(work_id and folded_author_matches(authors, provenance["work_lookup_authors"]))
        if "work_lookup_authors" in provenance else legacy_work
    )
    payloads = provenance.get("source_payloads", [])
    if not isinstance(payloads, list):
        return _ReadAuthorSupport(work_supported, False)
    if not payloads and metadata["identity_evidence"] == "{}":
        # A merge of equivalent ISBN-10/13 editions can retain just the
        # library codes. An unsuccessful lookup adds a retry timestamp,
        # but is not evidence about the edition or its contributors.
        codes_only = (
            same_primary and not work_id and not metadata["verified_work_id"]
            and not metadata["identity_provider"] and not metadata["identity_provider_id"]
            and bool(metadata["ddc"] or metadata["lcc"])
        )
        return _ReadAuthorSupport(work_supported, work_supported, codes_only)
    needed = {(metadata["identity_provider"], metadata["identity_provider_id"])}
    for field in ("description", "genres", "cover_url", "release_date"):
        for item in _read_field_sources(provenance, field):
            needed.add((str(item.get("provider") or ""), str(item.get("provider_id") or "")))
    needed.update(tuple(row) for row in con.execute(
        "SELECT provider,provider_id FROM metadata_field_provenance "
        "WHERE entity_type='read' AND entity_id=? AND provider!='user'", (source["id"],),
    ))
    for item in payloads:
        if not isinstance(item, dict) or not isinstance(item.get("payload"), dict):
            continue
        pair = (str(item.get("provider") or ""), str(item.get("provider_id") or ""))
        matches = folded_author_matches(authors, item["payload"].get("authors"))
        # A title variant can have a valid work ID but fields from a
        # separate ISBN query. Test each claim against its own evidence.
        if work_id and pair == ("openlibrary", work_id):
            work_supported = matches
        if matches:
            needed.discard(pair)
    return _ReadAuthorSupport(work_supported, not needed and (not work_id or work_supported))


def clear_read_catalog_metadata(con, read_id: int, *, keep_work: str = "", keep_codes: bool = False) -> None:
    edition = None
    if keep_work or keep_codes:
        edition = con.execute(
            "SELECT identity_hash,ddc,lcc,json_extract(metadata_provenance,'$.work_lookup_authors') "
            "FROM read_metadata WHERE read_id=?", (read_id,),
        ).fetchone()
    con.execute(
        "DELETE FROM metadata_field_provenance WHERE entity_type='read' AND entity_id=? AND provider!='user'",
        (read_id,),
    )
    con.execute("DELETE FROM read_metadata WHERE read_id=?", (read_id,))
    if edition and keep_codes and not keep_work:
        con.execute(
            "INSERT INTO read_metadata(read_id,verified_work_id,identity_hash,ddc,lcc) VALUES(?,'',?,?,?)",
            (read_id, *edition[:3]),
        )
    elif edition and (edition[1] or edition[2] or edition[3]):
        # The edition match is still current. Drop the ISBN-sourced fields
        # and their retry timestamp, retaining the edition's author evidence.
        con.execute(
            "INSERT INTO read_metadata(read_id,verified_work_id,identity_provider,identity_provider_id,"
            "identity_hash,ddc,lcc,metadata_provenance) VALUES(?,?,'openlibrary',?,?,?,?,"
            "CASE WHEN json_valid(?) THEN json_object('work_lookup_authors',json(?)) ELSE '{}' END)",
            (read_id, keep_work, keep_work, *edition, edition[3]),
        )


class ExistingReadReconciler:
    """Variant-aware ``reads`` lookup and batch upsert helper inside a transaction."""

    def __init__(self, con):
        self.con = con
        self._default_created_at = str(
            con.execute("SELECT CURRENT_TIMESTAMP").fetchone()[0]
        )
        raw_reads = [
            dict(item)
            for item in con.execute(
                "SELECT * FROM reads WHERE source!='demo' ORDER BY id"
            ).fetchall()
        ]
        self._metadata_by_read_id = _index_verified_read_metadata_rows(
            load_verified_read_metadata_rows_in_connection(con)
        )
        self.items = [self._project_row(item) for item in raw_reads]
        self._by_read_id: dict[int, int] = {
            int(item["id"]): idx for idx, item in enumerate(self.items)
        }
        self._by_exact_pair: dict[tuple[str, str], int] = {
            (str(item["title"]), str(item["author"])): idx
            for idx, item in enumerate(self.items)
        }
        self._matcher = BookRowIdentityMatcher(self.items)
        self._batch_pos = 0
        self._batch_recency_by_read_id: dict[int, tuple[int, float, str, int]] = {}
        self._touched_items: list[dict] = []

    def _project_row(self, row_dict: dict) -> dict:
        return _project_read_identity_row(row_dict, self._metadata_by_read_id)

    def find_match(self, query_item: dict) -> tuple[dict | None, int | None, bool]:
        query_read_id = _parse_bookward_read_id(
            query_item.get("bookward_read_id") or query_item.get("bookward_id")
        )
        if query_read_id is not None:
            id_idx = self._by_read_id.get(query_read_id)
            if id_idx is not None:
                if query_item.get("require_bookward_id_identity_check"):
                    candidate_row = self.items[id_idx]
                    same_identity = (
                        book_identity(
                            candidate_row.get("title", ""),
                            candidate_row.get("author", ""),
                        )
                        == book_identity(
                            query_item.get("title", ""),
                            query_item.get("author", ""),
                        )
                    )
                    query_isbns = _isbn_match_keys(query_item)
                    same_isbn = bool(
                        query_isbns and (_isbn_match_keys(candidate_row) & query_isbns)
                    )
                    if same_identity or same_isbn:
                        return candidate_row, id_idx, True
                else:
                    return self.items[id_idx], id_idx, True
        pair = (
            str(query_item.get("title") or ""),
            str(query_item.get("author") or ""),
        )
        exact_idx = self._by_exact_pair.get(pair)
        if exact_idx is not None:
            return self.items[exact_idx], exact_idx, True
        indices = self._matcher.matching_indices(query_item)
        if not indices:
            return None, None, False
        exact_identity = book_identity(
            query_item.get("title", ""), query_item.get("author", "")
        )
        query_isbns = _isbn_match_keys(query_item)
        query_work_id = book_openlibrary_work_id(query_item)

        def _rank(idx: int):
            row_item = self.items[idx]
            return (
                1
                if book_identity(row_item.get("title", ""), row_item.get("author", ""))
                == exact_identity
                else 0,
                1
                if bool(query_work_id and book_openlibrary_work_id(row_item) == query_work_id)
                else 0,
                1 if bool(query_isbns and (_isbn_match_keys(row_item) & query_isbns)) else 0,
                read_recency_key(row_item),
            )

        best_idx = max(indices, key=_rank)
        return self.items[best_idx], best_idx, False

    def upsert_import_batch(
        self,
        values: list[tuple],
        *,
        conflict_mode: str = "merge",
        row_meta: Sequence[Mapping[str, Any]] | None = None,
    ) -> list[tuple[str, str]]:
        mode = _normalize_conflict_mode(conflict_mode)
        shelf_delete_keys: list[tuple[str, str]] = []
        for row_idx, raw_row in enumerate(values):
            meta = row_meta[row_idx] if row_meta and row_idx < len(row_meta) else None
            bookward_read_id = (
                _parse_bookward_read_id(
                    meta.get("bookward_read_id") or meta.get("bookward_id")
                )
                if meta
                else None
            )
            present_fields: frozenset[str] | None = (
                frozenset(meta["present_fields"])
                if meta and meta.get("present_fields") is not None
                else None
            )
            raw_openlibrary_work_id: object = ""
            raw_review: object = ""
            raw_page_count: object = None
            raw_tags: object = None
            raw_completions: Sequence[Mapping[str, Any]] | None = None
            raw_owned: object = 0
            raw_book_format: object = None
            raw_narrator: object = None
            raw_translator: object = None
            raw_shelf_location: object = None
            raw_acquisition_source: object = None
            raw_acquired_at: object = None
            raw_purchase_price: object = None
            raw_recommended_by: object = None
            raw_moods: object = None
            raw_pace: object = None
            raw_copy_condition: object = None
            raw_inventory_status: object = None
            raw_last_verified_at: object = None
            raw_awards: Sequence[Mapping[str, Any]] | None = None
            raw_original_language: object = None
            raw_country: object = None
            raw_copies: Sequence[Mapping[str, Any]] | None = None
            raw_publisher: object = None
            raw_imprint: object = None
            if len(raw_row) in {22, 23, 24, 30, 31, 33}:
                (
                    title,
                    author,
                    additional_authors,
                    raw_rating,
                    raw_read_at,
                    raw_isbn,
                    source,
                    raw_allow_isbn_update,
                    raw_openlibrary_work_id,
                    raw_review,
                    raw_page_count,
                    raw_tags,
                    raw_completions,
                    raw_owned,
                    raw_book_format,
                    raw_narrator,
                    raw_translator,
                    raw_shelf_location,
                    raw_acquisition_source,
                    raw_acquired_at,
                    raw_purchase_price,
                    *optional_metadata,
                ) = raw_row
                if len(raw_row) == 22:
                    raw_recommended_by = optional_metadata[0]
                elif len(raw_row) == 23:
                    raw_moods, raw_pace = optional_metadata
                elif len(raw_row) == 24:
                    raw_recommended_by, raw_moods, raw_pace = optional_metadata
                elif len(raw_row) == 30:
                    (
                        raw_recommended_by,
                        raw_moods,
                        raw_pace,
                        raw_copy_condition,
                        raw_inventory_status,
                        raw_last_verified_at,
                        raw_awards,
                        raw_original_language,
                        raw_country,
                    ) = optional_metadata
                elif len(raw_row) == 31:
                    (
                        raw_recommended_by,
                        raw_moods,
                        raw_pace,
                        raw_copy_condition,
                        raw_inventory_status,
                        raw_last_verified_at,
                        raw_awards,
                        raw_original_language,
                        raw_country,
                        raw_copies,
                    ) = optional_metadata
                else:
                    (
                        raw_recommended_by,
                        raw_moods,
                        raw_pace,
                        raw_copy_condition,
                        raw_inventory_status,
                        raw_last_verified_at,
                        raw_awards,
                        raw_original_language,
                        raw_country,
                        raw_copies,
                        raw_publisher,
                        raw_imprint,
                    ) = optional_metadata
                allow_isbn_update: bool | None = bool(raw_allow_isbn_update)
            elif len(raw_row) == 21:
                (
                    title,
                    author,
                    additional_authors,
                    raw_rating,
                    raw_read_at,
                    raw_isbn,
                    source,
                    raw_allow_isbn_update,
                    raw_openlibrary_work_id,
                    raw_review,
                    raw_page_count,
                    raw_tags,
                    raw_completions,
                    raw_owned,
                    raw_book_format,
                    raw_narrator,
                    raw_translator,
                    raw_shelf_location,
                    raw_acquisition_source,
                    raw_acquired_at,
                    raw_purchase_price,
                ) = raw_row
                allow_isbn_update = bool(raw_allow_isbn_update)
            elif len(raw_row) == 17:
                (
                    title,
                    author,
                    additional_authors,
                    raw_rating,
                    raw_read_at,
                    raw_isbn,
                    source,
                    raw_allow_isbn_update,
                    raw_openlibrary_work_id,
                    raw_review,
                    raw_page_count,
                    raw_tags,
                    raw_completions,
                    raw_owned,
                    raw_book_format,
                    raw_narrator,
                    raw_translator,
                ) = raw_row
                allow_isbn_update = bool(raw_allow_isbn_update)
            elif len(raw_row) == 15:
                (
                    title,
                    author,
                    additional_authors,
                    raw_rating,
                    raw_read_at,
                    raw_isbn,
                    source,
                    raw_allow_isbn_update,
                    raw_openlibrary_work_id,
                    raw_review,
                    raw_page_count,
                    raw_tags,
                    raw_completions,
                    raw_owned,
                    raw_book_format,
                ) = raw_row
                allow_isbn_update = bool(raw_allow_isbn_update)
            elif len(raw_row) == 13:
                (
                    title,
                    author,
                    additional_authors,
                    raw_rating,
                    raw_read_at,
                    raw_isbn,
                    source,
                    raw_allow_isbn_update,
                    raw_openlibrary_work_id,
                    raw_review,
                    raw_page_count,
                    raw_tags,
                    raw_completions,
                ) = raw_row
                allow_isbn_update = bool(raw_allow_isbn_update)
            elif len(raw_row) == 12:
                (
                    title,
                    author,
                    additional_authors,
                    raw_rating,
                    raw_read_at,
                    raw_isbn,
                    source,
                    raw_allow_isbn_update,
                    raw_openlibrary_work_id,
                    raw_review,
                    raw_page_count,
                    raw_tags,
                ) = raw_row
                allow_isbn_update = bool(raw_allow_isbn_update)
            elif len(raw_row) == 11:
                (
                    title,
                    author,
                    additional_authors,
                    raw_rating,
                    raw_read_at,
                    raw_isbn,
                    source,
                    raw_allow_isbn_update,
                    raw_openlibrary_work_id,
                    raw_review,
                    raw_page_count,
                ) = raw_row
                allow_isbn_update = bool(raw_allow_isbn_update)
            elif len(raw_row) == 10:
                (
                    title,
                    author,
                    additional_authors,
                    raw_rating,
                    raw_read_at,
                    raw_isbn,
                    source,
                    raw_allow_isbn_update,
                    raw_openlibrary_work_id,
                    raw_review,
                ) = raw_row
                allow_isbn_update = bool(raw_allow_isbn_update)
            elif len(raw_row) == 9:
                (
                    title,
                    author,
                    additional_authors,
                    raw_rating,
                    raw_read_at,
                    raw_isbn,
                    source,
                    raw_allow_isbn_update,
                    raw_openlibrary_work_id,
                ) = raw_row
                allow_isbn_update = bool(raw_allow_isbn_update)
            elif len(raw_row) == 8:
                (
                    title,
                    author,
                    additional_authors,
                    raw_rating,
                    raw_read_at,
                    raw_isbn,
                    source,
                    raw_allow_isbn_update,
                ) = raw_row
                allow_isbn_update = bool(raw_allow_isbn_update)
                raw_openlibrary_work_id = ""
            else:
                (
                    title,
                    author,
                    additional_authors,
                    raw_rating,
                    raw_read_at,
                    raw_isbn,
                    source,
                ) = raw_row
                allow_isbn_update = None
                raw_openlibrary_work_id = ""
            self._batch_pos += 1
            rating = (
                raw_rating
                if (
                    raw_rating is not None
                    and math.isfinite(raw_rating)
                    and raw_rating > 0
                )
                else None
            )
            read_at = (
                str(raw_read_at).strip() or None
                if raw_read_at is not None
                else None
            )
            isbn = (
                str(raw_isbn).strip() or None
                if raw_isbn is not None
                else None
            )
            openlibrary_work_id = book_openlibrary_work_id(
                {"openlibrary_work_id": raw_openlibrary_work_id}
            )
            review = normalize_read_review(raw_review, truncate=True)
            page_count = parse_page_count(raw_page_count)
            incoming_tags = parse_stored_personal_tags(raw_tags)
            incoming_tags_json = json.dumps(incoming_tags, ensure_ascii=False)
            incoming_owned = int(bool(raw_owned))
            incoming_book_format = normalize_book_format(raw_book_format)
            incoming_narrator = normalize_contributor_credit(raw_narrator)
            incoming_translator = normalize_contributor_credit(raw_translator)
            incoming_shelf_location = normalize_shelf_location(raw_shelf_location)
            incoming_acquisition_source = normalize_acquisition_source(
                raw_acquisition_source
            )
            incoming_acquired_at = normalize_acquired_at(raw_acquired_at)
            incoming_purchase_price = normalize_purchase_price(raw_purchase_price)
            incoming_recommended_by = normalize_recommended_by(raw_recommended_by)
            incoming_moods = parse_stored_moods(raw_moods)
            incoming_moods_json = serialize_moods_for_storage(incoming_moods)
            incoming_pace = normalize_pace(raw_pace)
            incoming_copy_condition = normalize_copy_condition(raw_copy_condition)
            incoming_inventory_status = normalize_inventory_status(raw_inventory_status)
            incoming_last_verified_at = normalize_last_verified_at(raw_last_verified_at)
            incoming_original_language = normalize_original_language(
                raw_original_language
            )
            incoming_country = normalize_country(raw_country)
            incoming_publisher = normalize_publisher(raw_publisher)
            incoming_imprint = normalize_imprint(raw_imprint)
            incoming = {
                "title": title,
                "author": author,
                "additional_authors": additional_authors or "",
                "rating": rating,
                "read_at": read_at,
                "isbn": isbn,
                "openlibrary_work_id": openlibrary_work_id,
                "source": source,
                "review": review,
                "page_count": page_count,
                "tags": incoming_tags_json,
                "owned": incoming_owned,
                "book_format": incoming_book_format,
                "narrator": incoming_narrator,
                "translator": incoming_translator,
                "original_language": incoming_original_language,
                "country": incoming_country,
                "publisher": incoming_publisher,
                "imprint": incoming_imprint,
                "shelf_location": incoming_shelf_location,
                "acquisition_source": incoming_acquisition_source,
                "acquired_at": incoming_acquired_at,
                "purchase_price": incoming_purchase_price,
                "recommended_by": incoming_recommended_by,
                "copy_condition": incoming_copy_condition,
                "inventory_status": incoming_inventory_status,
                "last_verified_at": incoming_last_verified_at,
                "moods": incoming_moods_json,
                "pace": incoming_pace,
                **({"bookward_read_id": bookward_read_id} if bookward_read_id is not None else {}),
                **(
                    {"require_bookward_id_identity_check": True}
                    if meta and meta.get("require_bookward_id_identity_check")
                    else {}
                ),
            }
            # Bookward JSON carries the full completion history and restores it
            # itself; deriving rows from the summary here would duplicate it.
            has_history = bool(
                raw_completions
                and meta
                and meta.get("require_bookward_id_identity_check")
            )
            shelf_delete_keys.append((str(title), str(author)))
            self._touched_items.append(incoming)
            incoming_recency = read_recency_key(
                incoming, fallback_order=self._batch_pos
            )
            matched, match_idx, is_exact_pair = self.find_match(incoming)
            if matched is None:
                cursor = self.con.execute(
                    "INSERT INTO reads("
                    "title,author,additional_authors,rating,read_at,isbn,source,"
                    "openlibrary_work_id,openlibrary_lookup_attempted_at,review,page_count,tags,owned,book_format,"
                    "narrator,translator,original_language,country,publisher,imprint,shelf_location,acquisition_source,acquired_at,purchase_price,recommended_by,"
                    "copy_condition,inventory_status,last_verified_at,moods,pace"
                    ") VALUES(?,?,?,?,?,?,?,?,"
                    "CASE WHEN ?!='' THEN CURRENT_TIMESTAMP ELSE NULL END,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        title,
                        author,
                        additional_authors or "",
                        rating,
                        read_at,
                        isbn,
                        source,
                        openlibrary_work_id,
                        openlibrary_work_id,
                        review,
                        page_count,
                        incoming_tags_json,
                        incoming_owned,
                        incoming_book_format,
                        incoming_narrator,
                        incoming_translator,
                        incoming_original_language,
                        incoming_country,
                        incoming_publisher,
                        incoming_imprint,
                        incoming_shelf_location,
                        incoming_acquisition_source,
                        incoming_acquired_at,
                        incoming_purchase_price,
                        incoming_recommended_by,
                        incoming_copy_condition,
                        incoming_inventory_status,
                        incoming_last_verified_at,
                        incoming_moods_json,
                        incoming_pace,
                    ),
                )
                inserted_read_id = int(cursor.lastrowid)
                incoming["read_id"] = inserted_read_id
                if meta and meta.get("require_bookward_id_identity_check"):
                    meta["resolved_read_id"] = inserted_read_id
                    if meta.get("created_at"):
                        self.con.execute(
                            "UPDATE reads SET created_at=? WHERE id=?",
                            (meta["created_at"], inserted_read_id),
                        )
                row_completions = (
                    []
                    if has_history
                    else list(raw_completions)
                    if raw_completions
                    else [
                        {
                            "read_at": read_at,
                            "rating": rating,
                            "review": review,
                            "source": source,
                        }
                    ]
                )
                for comp in row_completions:
                    upsert_read_completion(
                        self.con,
                        inserted_read_id,
                        read_at=comp.get("read_at"),
                        rating=comp.get("rating"),
                        review=normalize_read_review(comp.get("review"), truncate=True),
                        source=str(comp.get("source") or source),
                    )
                if len(row_completions) > 1:
                    synced = sync_read_from_completions(self.con, inserted_read_id)
                    if synced is not None:
                        read_at = synced.get("read_at")
                        rating = synced.get("rating")
                        review = str(synced.get("review") or "")
                for award_item in raw_awards or ():
                    if isinstance(award_item, Mapping) and award_item.get("award_name"):
                        create_book_award(
                            self.con,
                            read_id=inserted_read_id,
                            award_name=str(award_item["award_name"]),
                            award_year=award_item.get("award_year"),
                            honor_level=str(award_item.get("honor_level") or "honor"),
                            category=str(award_item.get("category") or ""),
                        )
                if raw_copies and book_copies_table_exists(self.con):
                    for idx, copy_item in enumerate(raw_copies):
                        if not isinstance(copy_item, Mapping):
                            continue
                        try:
                            create_book_copy(
                                self.con,
                                read_id=inserted_read_id,
                                book_format=copy_item.get("book_format"),
                                isbn=copy_item.get("isbn"),
                                shelf_location=copy_item.get("shelf_location"),
                                ddc=copy_item.get("ddc"),
                                lcc=copy_item.get("lcc"),
                                call_number=copy_item.get("call_number"),
                                acquisition_source=copy_item.get("acquisition_source"),
                                acquired_at=copy_item.get("acquired_at"),
                                purchase_price=copy_item.get("purchase_price"),
                                copy_condition=copy_item.get("copy_condition"),
                                inventory_status=copy_item.get("inventory_status"),
                                last_verified_at=copy_item.get("last_verified_at"),
                                note=copy_item.get("note") or "",
                                is_primary=(idx == 0),
                                materialize_existing_primary=False,
                            )
                        except ValueError:
                            continue
                inserted = {
                    "id": inserted_read_id,
                    "title": title,
                    "author": author,
                    "additional_authors": additional_authors or "",
                    "rating": rating,
                    "read_at": read_at,
                    "isbn": isbn,
                    "source": source,
                    "created_at": self._default_created_at,
                    "openlibrary_work_id": openlibrary_work_id,
                    "openlibrary_lookup_attempted_at": (
                        self._default_created_at if openlibrary_work_id else None
                    ),
                    "review": review,
                    "page_count": page_count,
                    "tags": incoming_tags_json,
                    "owned": incoming_owned,
                    "book_format": incoming_book_format,
                    "narrator": incoming_narrator,
                    "translator": incoming_translator,
                    "original_language": incoming_original_language,
                    "country": incoming_country,
                    "publisher": incoming_publisher,
                    "imprint": incoming_imprint,
                    "shelf_location": incoming_shelf_location,
                    "acquisition_source": incoming_acquisition_source,
                    "acquired_at": incoming_acquired_at,
                    "purchase_price": incoming_purchase_price,
                    "recommended_by": incoming_recommended_by,
                    "copy_condition": incoming_copy_condition,
                    "inventory_status": incoming_inventory_status,
                    "last_verified_at": incoming_last_verified_at,
                    "moods": incoming_moods_json,
                    "pace": incoming_pace,
                }
                projected = self._project_row(inserted)
                idx = self._matcher.add(projected)
                self.items.append(projected)
                self._by_exact_pair[
                    (str(inserted["title"]), str(inserted["author"]))
                ] = idx
                self._batch_recency_by_read_id[int(inserted["id"])] = incoming_recency
                continue

            assert match_idx is not None
            shelf_delete_keys.append((str(matched["title"]), str(matched["author"])))
            read_id = int(matched["id"])
            matched_by_id = bookward_read_id is not None and read_id == bookward_read_id
            incoming["read_id"] = read_id
            if meta and meta.get("require_bookward_id_identity_check"):
                meta["resolved_read_id"] = read_id

            def _field_present(name: str) -> bool:
                return present_fields is None or name in present_fields

            existing_title = str(matched.get("title") or "")
            existing_author = str(matched.get("author") or "")
            author_value = str(author or "").strip()
            if mode == "replace":
                target_title = (
                    title if (matched_by_id and title and _field_present("title")) else existing_title
                )
                target_author = (
                    author
                    if (matched_by_id and author_value and _field_present("author"))
                    else existing_author
                )
            elif mode == "fill_missing":
                target_title = existing_title or title
                target_author = existing_author or author
            else:
                target_title = title if (matched_by_id and title) else existing_title
                target_author = author if (matched_by_id and author) else existing_author
            if not author_value and target_author:
                incoming["author"] = target_author

            prior_batch_recency = self._batch_recency_by_read_id.get(read_id)
            inc_add = str(additional_authors or "").strip()
            existing_additional = str(matched.get("additional_authors") or "")
            if mode == "fill_missing":
                target_additional = existing_additional or inc_add
            elif mode == "replace" and _field_present("author") and author_value:
                target_additional = inc_add
            else:
                target_additional = inc_add if inc_add else existing_additional
            incoming["additional_authors"] = target_additional
            incoming_day = read_day(read_at)
            existing_day = read_day(matched.get("read_at"))
            older_than_prior_batch = (
                prior_batch_recency is not None
                and incoming_recency < prior_batch_recency
            )
            older_dated_variant = (
                not is_exact_pair
                and incoming_day is not None
                and existing_day is not None
                and incoming_day < existing_day
            )
            existing_rating = matched.get("rating")
            if mode == "fill_missing":
                target_rating = existing_rating if existing_rating is not None else rating
            elif mode == "replace" and _field_present("rating"):
                target_rating = rating
            elif rating is None:
                target_rating = existing_rating
            elif existing_rating is None:
                target_rating = rating
            elif older_than_prior_batch or older_dated_variant:
                target_rating = existing_rating
            else:
                target_rating = rating

            existing_read_at = matched.get("read_at")
            if mode == "fill_missing":
                target_read_at = existing_read_at if existing_read_at else read_at
            elif mode == "replace" and _field_present("date_read"):
                target_read_at = read_at
            elif read_at is None:
                target_read_at = existing_read_at
            elif older_than_prior_batch or older_dated_variant:
                target_read_at = existing_read_at
            else:
                target_read_at = read_at

            if not (older_than_prior_batch or older_dated_variant):
                self._batch_recency_by_read_id[read_id] = (
                    max(prior_batch_recency, incoming_recency)
                    if prior_batch_recency is not None
                    else incoming_recency
                )

            old_isbn = matched.get("isbn")
            if mode == "fill_missing":
                if any(isbn_parts(old_isbn)):
                    target_isbn = old_isbn
                    isbn_changed = False
                else:
                    target_isbn = isbn if isbn is not None else old_isbn
                    isbn_changed = target_isbn is not None and target_isbn != old_isbn
            elif mode == "replace" and _field_present("isbn"):
                target_isbn = isbn
                isbn_changed = target_isbn != old_isbn
            else:
                effective_allow_isbn_update = (
                    allow_isbn_update
                    if allow_isbn_update is not None
                    else (source == "goodreads_rss" and is_exact_pair)
                )
                if effective_allow_isbn_update and isbn:
                    old_canonical = canonical_isbn(old_isbn)
                    new_canonical = canonical_isbn(isbn)
                    if (
                        isbn == old_isbn
                        or (new_canonical and new_canonical == old_canonical)
                    ):
                        target_isbn = old_isbn
                        isbn_changed = False
                    else:
                        target_isbn = isbn
                        isbn_changed = True
                elif any(isbn_parts(old_isbn)):
                    target_isbn = old_isbn
                    isbn_changed = False
                else:
                    target_isbn = isbn if isbn is not None else old_isbn
                    isbn_changed = target_isbn is not None and target_isbn != old_isbn
            existing_work_id = str(matched.get("openlibrary_work_id") or "")
            if openlibrary_work_id:
                if (older_than_prior_batch or older_dated_variant) and existing_work_id and not isbn_changed:
                    target_work_id = existing_work_id
                else:
                    target_work_id = openlibrary_work_id
            else:
                target_work_id = "" if isbn_changed else existing_work_id
            author_support = read_catalog_author_support(
                self.con, matched, {"author": target_author, "additional_authors": target_additional},
            )
            if not author_support.metadata:
                clear_read_catalog_metadata(
                    self.con, read_id, keep_work=existing_work_id if author_support.work else "",
                    keep_codes=author_support.codes_only and not isbn_changed,
                )
            if not author_support.work and target_work_id != openlibrary_work_id:
                target_work_id = ""
            work_id_changed = target_work_id != existing_work_id
            if work_id_changed and existing_work_id:
                for touched_item in self._touched_items:
                    if book_openlibrary_work_id(touched_item) == existing_work_id:
                        touched_item["openlibrary_work_id"] = target_work_id
            target_lookup_at = (
                None
                if (isbn_changed or work_id_changed or not author_support.work)
                else matched.get("openlibrary_lookup_attempted_at")
            )
            incoming["openlibrary_work_id"] = target_work_id

            existing_review = str(matched.get("review") or "")
            if mode == "fill_missing":
                target_review = existing_review if existing_review else review
            elif mode == "replace" and (_field_present("review") or _field_present("notes")):
                target_review = review
            elif not review:
                target_review = existing_review
            elif not existing_review:
                target_review = review
            elif older_than_prior_batch or older_dated_variant:
                target_review = existing_review
            else:
                target_review = review

            if mode == "fill_missing":
                target_page_count = (
                    matched.get("page_count")
                    if matched.get("page_count") is not None
                    else page_count
                )
            elif mode == "replace" and _field_present("page_count"):
                target_page_count = page_count
            else:
                target_page_count = _merge_edition_page_count(
                    matched.get("page_count"), page_count, old_isbn, isbn, target_isbn,
                    prefer_incoming=not (older_than_prior_batch or older_dated_variant),
                )

            existing_tags = parse_stored_personal_tags(matched.get("tags"))
            if mode == "fill_missing":
                target_tags = existing_tags if existing_tags else incoming_tags
            elif mode == "replace" and _field_present("tags"):
                target_tags = normalize_personal_tags(incoming_tags)
            else:
                target_tags = normalize_personal_tags([*existing_tags, *incoming_tags])
            target_tags_json = json.dumps(target_tags, ensure_ascii=False)

            existing_owned = int(bool(matched.get("owned")))
            if mode == "replace" and _field_present("owned"):
                target_owned = 1 if incoming_owned else 0
            else:
                target_owned = 1 if (existing_owned or incoming_owned) else 0

            existing_book_format = normalize_book_format(matched.get("book_format"))
            if mode == "fill_missing":
                target_book_format = existing_book_format or incoming_book_format
            elif mode == "replace" and _field_present("format"):
                target_book_format = incoming_book_format
            elif incoming_book_format is None:
                target_book_format = existing_book_format
            elif existing_book_format is None:
                target_book_format = incoming_book_format
            elif older_than_prior_batch or older_dated_variant:
                target_book_format = existing_book_format
            else:
                target_book_format = incoming_book_format

            def _resolve_optional_meta(
                existing_val: str | None,
                incoming_val: str | None,
                field_name: str,
                *,
                preserve_existing_in_merge: bool = False,
            ) -> str | None:
                if mode == "fill_missing":
                    return existing_val or incoming_val
                if mode == "replace" and _field_present(field_name):
                    return incoming_val
                if preserve_existing_in_merge:
                    return existing_val or incoming_val
                if incoming_val is None:
                    return existing_val
                if existing_val is None:
                    return incoming_val
                if older_than_prior_batch or older_dated_variant:
                    return existing_val
                return incoming_val

            target_narrator = _resolve_optional_meta(
                normalize_contributor_credit(matched.get("narrator")),
                incoming_narrator,
                "narrator",
                preserve_existing_in_merge=True,
            )
            target_translator = _resolve_optional_meta(
                normalize_contributor_credit(matched.get("translator")),
                incoming_translator,
                "translator",
                preserve_existing_in_merge=True,
            )
            target_original_language = _resolve_optional_meta(
                normalize_original_language(matched.get("original_language")),
                incoming_original_language,
                "original_language",
                preserve_existing_in_merge=True,
            )
            target_country = _resolve_optional_meta(
                normalize_country(matched.get("country")),
                incoming_country,
                "country",
                preserve_existing_in_merge=True,
            )
            target_publisher = _resolve_optional_meta(
                normalize_publisher(matched.get("publisher")),
                incoming_publisher,
                "publisher",
                preserve_existing_in_merge=True,
            )
            target_imprint = _resolve_optional_meta(
                normalize_imprint(matched.get("imprint")),
                incoming_imprint,
                "imprint",
                preserve_existing_in_merge=True,
            )
            target_shelf_location = _resolve_optional_meta(
                normalize_shelf_location(matched.get("shelf_location")),
                incoming_shelf_location,
                "shelf_location",
            )
            target_acquisition_source = _resolve_optional_meta(
                normalize_acquisition_source(matched.get("acquisition_source")),
                incoming_acquisition_source,
                "acquisition_source",
            )
            target_acquired_at = _resolve_optional_meta(
                normalize_acquired_at(matched.get("acquired_at")),
                incoming_acquired_at,
                "acquired_at",
            )
            target_purchase_price = _resolve_optional_meta(
                normalize_purchase_price(matched.get("purchase_price")),
                incoming_purchase_price,
                "purchase_price",
            )
            target_recommended_by = _resolve_optional_meta(
                normalize_recommended_by(matched.get("recommended_by")),
                incoming_recommended_by,
                "recommended_by",
            )
            target_copy_condition = _resolve_optional_meta(
                normalize_copy_condition(matched.get("copy_condition")),
                incoming_copy_condition,
                "copy_condition",
            )
            if mode == "fill_missing":
                existing_inv = normalize_inventory_status(matched.get("inventory_status"))
                existing_ver = normalize_last_verified_at(matched.get("last_verified_at"))
                target_inventory_status = existing_inv or incoming_inventory_status
                target_last_verified_at = existing_ver or incoming_last_verified_at
            elif mode == "replace" and (
                _field_present("inventory_status") or _field_present("last_verified_at")
            ):
                target_inventory_status = (
                    incoming_inventory_status
                    if _field_present("inventory_status")
                    else normalize_inventory_status(matched.get("inventory_status"))
                )
                target_last_verified_at = (
                    incoming_last_verified_at
                    if _field_present("last_verified_at")
                    else normalize_last_verified_at(matched.get("last_verified_at"))
                )
            else:
                target_inventory_status, target_last_verified_at = merge_verification(
                    (
                        normalize_inventory_status(matched.get("inventory_status")),
                        normalize_last_verified_at(matched.get("last_verified_at")),
                    ),
                    (incoming_inventory_status, incoming_last_verified_at),
                    prefer_incoming_undated=not (
                        older_than_prior_batch or older_dated_variant
                    ),
                )
            existing_moods = parse_stored_moods(matched.get("moods"))
            if mode == "fill_missing":
                target_moods = existing_moods if existing_moods else incoming_moods
            elif mode == "replace" and _field_present("moods"):
                target_moods = incoming_moods
            else:
                target_moods = merge_moods(matched.get("moods"), incoming_moods)
            target_moods_json = serialize_moods_for_storage(target_moods)
            target_pace = _resolve_optional_meta(
                normalize_pace(matched.get("pace")),
                incoming_pace,
                "pace",
                preserve_existing_in_merge=True,
            )

            self.con.execute(
                "UPDATE reads SET title=?,author=?,additional_authors=?,rating=?,read_at=?,"
                "openlibrary_work_id=?,openlibrary_lookup_attempted_at=?,isbn=?,review=?,page_count=?,tags=?,owned=?,book_format=?,"
                "narrator=?,translator=?,original_language=?,country=?,publisher=?,imprint=?,shelf_location=?,acquisition_source=?,acquired_at=?,purchase_price=?,"
                "recommended_by=?,copy_condition=?,inventory_status=?,last_verified_at=?,moods=?,pace=? "
                "WHERE id=?",
                (
                    target_title,
                    target_author,
                    target_additional,
                    target_rating,
                    target_read_at,
                    target_work_id,
                    target_lookup_at,
                    target_isbn,
                    target_review,
                    target_page_count,
                    target_tags_json,
                    target_owned,
                    target_book_format,
                    target_narrator,
                    target_translator,
                    target_original_language,
                    target_country,
                    target_publisher,
                    target_imprint,
                    target_shelf_location,
                    target_acquisition_source,
                    target_acquired_at,
                    target_purchase_price,
                    target_recommended_by,
                    target_copy_condition,
                    target_inventory_status,
                    target_last_verified_at,
                    target_moods_json,
                    target_pace,
                    read_id,
                ),
            )
            if has_history:
                pass
            elif mode == "replace":
                sync_latest_completion_from_read(
                    self.con,
                    read_id,
                    read_at=target_read_at,
                    rating=target_rating,
                    review=normalize_read_review(target_review, truncate=True),
                    source=source,
                    book_format=target_book_format,
                    narrator=target_narrator,
                    read_at_updated=_field_present("date_read"),
                    rating_updated=_field_present("rating"),
                    review_updated=_field_present("review") or _field_present("notes"),
                    book_format_updated=_field_present("format"),
                    narrator_updated=_field_present("narrator"),
                )
            else:
                if mode == "fill_missing":
                    row_completions = [
                        {
                            "read_at": target_read_at,
                            "rating": target_rating,
                            "review": target_review,
                            "source": source,
                        }
                    ]
                else:
                    row_completions = (
                        list(raw_completions)
                        if raw_completions
                        else [
                            {
                                "read_at": read_at,
                                "rating": rating,
                                "review": review,
                                "source": source,
                            }
                        ]
                    )
                for comp in row_completions:
                    upsert_read_completion(
                        self.con,
                        read_id,
                        read_at=comp.get("read_at"),
                        rating=comp.get("rating"),
                        review=normalize_read_review(comp.get("review"), truncate=True),
                        source=str(comp.get("source") or source),
                    )
                if len(row_completions) > 1:
                    synced = sync_read_from_completions(self.con, read_id)
                    if synced is not None:
                        if synced.get("read_at") is not None:
                            target_read_at = synced.get("read_at")
                        if synced.get("rating") is not None:
                            target_rating = synced.get("rating")
                        if synced.get("review"):
                            target_review = str(synced.get("review") or "")
            if target_work_id and target_isbn != old_isbn:
                self.con.execute(
                    "UPDATE reads SET openlibrary_work_id=?,"
                    "openlibrary_lookup_attempted_at=COALESCE(?,CURRENT_TIMESTAMP) WHERE id=?",
                    (target_work_id, target_lookup_at, read_id),
                )
            if isbn_changed or work_id_changed or target_isbn != old_isbn or not author_support.metadata:
                self._metadata_by_read_id.pop(read_id, None)
            updated = {
                key: value
                for key, value in matched.items()
                if key not in _PROJECTED_READ_METADATA_KEYS
            }
            updated.update(
                title=target_title,
                author=target_author,
                additional_authors=target_additional,
                rating=target_rating,
                read_at=target_read_at,
                openlibrary_work_id=target_work_id,
                openlibrary_lookup_attempted_at=target_lookup_at,
                isbn=target_isbn,
                review=target_review,
                page_count=target_page_count,
                tags=target_tags_json,
                owned=target_owned,
                book_format=target_book_format,
                narrator=target_narrator,
                translator=target_translator,
                original_language=target_original_language,
                country=target_country,
                publisher=target_publisher,
                imprint=target_imprint,
                shelf_location=target_shelf_location,
                acquisition_source=target_acquisition_source,
                acquired_at=target_acquired_at,
                purchase_price=target_purchase_price,
                recommended_by=target_recommended_by,
                copy_condition=target_copy_condition,
                inventory_status=target_inventory_status,
                last_verified_at=target_last_verified_at,
                moods=target_moods_json,
                pace=target_pace,
            )
            projected = self._project_row(updated)
            self.items[match_idx] = projected
            old_pair = (existing_title, existing_author)
            new_pair = (target_title, target_author)
            if old_pair != new_pair:
                if self._by_exact_pair.get(old_pair) == match_idx:
                    self._by_exact_pair.pop(old_pair, None)
                self._by_exact_pair[new_pair] = match_idx
            if (
                target_title != existing_title
                or target_author != existing_author
                or target_additional != str(matched.get("additional_authors") or "")
                or target_isbn != old_isbn
                or target_work_id != str(matched.get("openlibrary_work_id") or "")
                or projected.get("read_metadata_work_id")
                != matched.get("read_metadata_work_id")
            ):
                self._matcher.update(match_idx, projected)
            else:
                self._matcher._items[match_idx] = projected
            if read_id not in self._batch_recency_by_read_id:
                self._batch_recency_by_read_id[read_id] = read_recency_key(updated)
            for award_item in raw_awards or ():
                if isinstance(award_item, Mapping) and award_item.get("award_name"):
                    create_book_award(
                        self.con,
                        read_id=read_id,
                        award_name=str(award_item["award_name"]),
                        award_year=award_item.get("award_year"),
                        honor_level=str(award_item.get("honor_level") or "honor"),
                        category=str(award_item.get("category") or ""),
                    )
            if raw_copies and book_copies_table_exists(self.con):
                existing_copies = list_book_copies(self.con, read_id=read_id)
                if not existing_copies:
                    for idx, copy_item in enumerate(raw_copies):
                        if not isinstance(copy_item, Mapping):
                            continue
                        try:
                            create_book_copy(
                                self.con,
                                read_id=read_id,
                                book_format=copy_item.get("book_format"),
                                isbn=copy_item.get("isbn"),
                                shelf_location=copy_item.get("shelf_location"),
                                ddc=copy_item.get("ddc"),
                                lcc=copy_item.get("lcc"),
                                call_number=copy_item.get("call_number"),
                                acquisition_source=copy_item.get("acquisition_source"),
                                acquired_at=copy_item.get("acquired_at"),
                                purchase_price=copy_item.get("purchase_price"),
                                copy_condition=copy_item.get("copy_condition"),
                                inventory_status=copy_item.get("inventory_status"),
                                last_verified_at=copy_item.get("last_verified_at"),
                                note=copy_item.get("note") or "",
                                is_primary=(idx == 0),
                                materialize_existing_primary=False,
                            )
                        except ValueError:
                            continue
                else:
                    existing_keys = {copy_dedupe_key(c) for c in existing_copies}
                    for copy_item in raw_copies:
                        if not isinstance(copy_item, Mapping):
                            continue
                        key = copy_dedupe_key(copy_item)
                        if key in existing_keys:
                            continue
                        try:
                            create_book_copy(
                                self.con,
                                read_id=read_id,
                                book_format=copy_item.get("book_format"),
                                isbn=copy_item.get("isbn"),
                                shelf_location=copy_item.get("shelf_location"),
                                ddc=copy_item.get("ddc"),
                                lcc=copy_item.get("lcc"),
                                call_number=copy_item.get("call_number"),
                                acquisition_source=copy_item.get("acquisition_source"),
                                acquired_at=copy_item.get("acquired_at"),
                                purchase_price=copy_item.get("purchase_price"),
                                copy_condition=copy_item.get("copy_condition"),
                                inventory_status=copy_item.get("inventory_status"),
                                last_verified_at=copy_item.get("last_verified_at"),
                                note=copy_item.get("note") or "",
                                is_primary=False,
                            )
                            existing_keys.add(key)
                        except ValueError:
                            continue
        return shelf_delete_keys

    def touched_rows(self) -> list[dict]:
        touched_reads = [
            {**item, "read_id": int(item["id"])}
            for item in self.items
            if int(item["id"]) in self._batch_recency_by_read_id
        ]
        return [*touched_reads, *self._touched_items]

    def reconcile_shortlist(self) -> list[int]:
        return transition_matching_shortlist_candidates_to_read(
            self.con, self.touched_rows()
        )


def _returned_identifiers_match_read(returned, wanted13, wanted10):
    """Compare every projected provider identifier with the read's ISBN."""

    values = list(returned) if isinstance(returned, (list, tuple, set)) else [returned]
    for value in values:
        returned13, returned10 = isbn_parts(value)
        canonical = canonical_isbn(value)
        if canonical and (canonical == wanted13 or canonical == wanted10):
            return True
        if (wanted13 and returned13 == wanted13) or (wanted10 and returned10 == wanted10):
            return True
    return False


def _read_metadata_rows():
    return rows(
        """SELECT r.*,m.verified_work_id AS cached_work_id,
            m.identity_provider AS cached_identity_provider,
            m.identity_provider_id AS cached_identity_provider_id,
            m.identity_hash AS cached_identity_hash,
            m.description AS cached_description,
            m.description_kind AS cached_description_kind,
            m.genres AS cached_genres,m.cover_url AS cached_cover_url,
            m.release_date AS cached_release_date,m.date_kind AS cached_date_kind,
            m.metadata_provenance AS cached_metadata_provenance,
            m.metadata_checked_at
        FROM reads r LEFT JOIN read_metadata m ON m.read_id=r.id
        WHERE TRIM(COALESCE(r.isbn,''))!=''
           OR TRIM(COALESCE(r.openlibrary_work_id,''))!=''
        ORDER BY COALESCE(m.metadata_checked_at,'') ASC,r.id"""
    )


_READ_METADATA_TRANSIENT_TRACE_STATUSES = {
    "request_error",
    "rate_limited",
    "server_error",
    "timeout",
    "provider_unavailable",
    "credential_error",
    "invalid_json",
    "invalid_response",
}


def _trace_is_transient_work_failure(trace: object) -> bool:
    if not isinstance(trace, dict):
        return False
    status = str(trace.get("status") or "")
    if status in _READ_METADATA_TRANSIENT_TRACE_STATUSES:
        return True
    return status == "http_error" and trace.get("http_status") != 404


def _read_metadata_attempt_is_due(read, retry_before, *, now: datetime | None = None):
    current_work_id = book_openlibrary_work_id(read)
    if not any(isbn_parts(read.get("isbn"))) and not current_work_id:
        return False
    cached_work_id = book_openlibrary_work_id(
        {"openlibrary_work_id": read.get("cached_work_id") or ""}
    )
    if str(read.get("cached_identity_hash") or "") != read_metadata_identity_hash(read):
        return True
    attempted_at = read.get("metadata_checked_at")
    if not attempted_at:
        return True
    try:
        attempted = datetime.fromisoformat(str(attempted_at))
    except ValueError:
        return True
    if attempted.tzinfo is None:
        attempted = attempted.replace(tzinfo=UTC)
    reference_time = now or datetime.now(UTC)
    if reference_time.tzinfo is None:
        reference_time = reference_time.replace(tzinfo=UTC)
    try:
        provenance = json.loads(read.get("cached_metadata_provenance") or "{}")
    except (TypeError, ValueError, json.JSONDecodeError):
        provenance = {}
    attempt = provenance.get("last_attempt", provenance) if isinstance(provenance, dict) else {}
    traces = attempt.get("fetch_trace", []) if isinstance(attempt, dict) else []
    has_daily_pause = isinstance(traces, list) and any(
        isinstance(trace, dict)
        and trace.get("status") == google_books_access.PAUSED_STATUS
        for trace in traces
    )
    has_short_pause = isinstance(traces, list) and any(
        isinstance(trace, dict)
        and trace.get("status") == google_books_access.SHORT_PAUSED_STATUS
        for trace in traces
    )
    if has_short_pause and not has_daily_pause:
        return attempted <= google_books_access.short_pause_retry_before(reference_time)
    transient_retry_before = reference_time - timedelta(hours=READ_METADATA_TRANSIENT_RETRY_HOURS)
    if attempted > transient_retry_before:
        # The job requeues itself while reads are due, so a completed lookup must
        # always wait, whatever it saved. Otherwise one odd book loops forever.
        return False
    if current_work_id and cached_work_id and cached_work_id != current_work_id:
        return True
    transient_statuses = {
        "request_error",
        "rate_limited",
        "server_error",
        "timeout",
        "provider_unavailable",
    }
    transient = bool(
        isinstance(attempt, dict)
        and (attempt.get("error_type") or attempt.get("attempt_status") in {"request_error", "provider_unavailable"})
    ) or (
        isinstance(traces, list)
        and any(isinstance(trace, dict) and trace.get("status") in transient_statuses for trace in traces)
    )
    title_variant_attempt = bool(
        isinstance(attempt, dict)
        and attempt.get("attempt_status") == "work_title_variant"
    )
    if attempted < google_books_access.last_quota_reset(reference_time) and has_daily_pause:
        return True
    if current_work_id and not transient:
        if cached_work_id == current_work_id:
            source_payloads = provenance.get("source_payloads", []) if isinstance(provenance, dict) else []
            matched_payload = next(
                (
                    item.get("payload")
                    for item in source_payloads
                    if isinstance(item, dict)
                    and item.get("provider") == "openlibrary"
                    and str(item.get("provider_id") or "") == current_work_id
                    and isinstance(item.get("payload"), dict)
                ),
                None,
            )
            if not isinstance(matched_payload, dict):
                return True
            payload_authors = matched_payload.get("authors", [])
            if not isinstance(payload_authors, (list, tuple)):
                payload_authors = [payload_authors]
            title_matches = folded_title_matches(
                read.get("title", ""), matched_payload.get("title", "")
            )
            author_matches = folded_author_matches(
                (read.get("author"), read.get("additional_authors")),
                payload_authors,
            )
            if not author_matches or (not title_variant_attempt and not title_matches):
                return True
        elif (
            not title_variant_attempt
            and isinstance(traces, list)
            and any(
                isinstance(trace, dict)
                and trace.get("provider") == "openlibrary"
                and trace.get("query_kind") == "verified_work_id"
                and (
                    trace.get("http_status") == 404
                    or trace.get("status")
                    in {"matched", "work_id_mismatch", "invalid_work_id"}
                )
                for trace in traces
            )
        ):
            return True
    return transient or attempted <= retry_before


def _openlibrary_work_identity_match(metadata, read) -> tuple[bool, bool, bool]:
    """Compare an Open Library work payload against a read's work ID, title, and author."""

    known_work_id = book_openlibrary_work_id(read)
    if not known_work_id or not isinstance(metadata, dict):
        return False, False, False
    provenance = metadata.get("metadata_provenance", {})
    payloads = provenance.get("source_payloads", []) if isinstance(provenance, dict) else []
    if not isinstance(payloads, list):
        payloads = []
    returned_id = book_openlibrary_work_id(
        {"openlibrary_work_id": metadata.get("work_id") or metadata.get("provider_id", "")}
    )
    returned_id_matches = returned_id == known_work_id
    title_matches = folded_title_matches(
        read.get("title", ""), metadata.get("catalog_title", "")
    )
    source = next(
        (
            item for item in payloads
            if isinstance(item, dict)
            and item.get("provider") == "openlibrary"
            and str(item.get("provider_id") or "") == known_work_id
            and isinstance(item.get("payload"), dict)
        ),
        None,
    )
    catalog_authors: list[object] = []
    if source:
        raw_authors = source["payload"].get("authors", [])
        if isinstance(raw_authors, (list, tuple)):
            catalog_authors.extend(raw_authors)
        elif raw_authors:
            catalog_authors.append(raw_authors)
    if not catalog_authors and metadata.get("catalog_author"):
        catalog_authors.append(metadata.get("catalog_author"))
    author_matches = folded_author_matches(
        (read.get("author"), read.get("additional_authors")),
        catalog_authors,
    )
    return returned_id_matches, title_matches, author_matches


def _read_payload_passes_catalog_guards(
    requested_title: object,
    source_payload: dict | None,
    *,
    fallback_title: object = "",
    fallback_genres: object = None,
    fallback_languages: object = None,
) -> bool:
    payload = source_payload if isinstance(source_payload, dict) else {}
    catalog_title = payload.get("title") or fallback_title or ""
    if not catalog_title_allowed(requested_title, catalog_title):
        return False
    languages = (
        payload.get("language")
        if payload.get("language") is not None
        else payload.get("languages")
        if payload.get("languages") is not None
        else fallback_languages
    )
    if not catalog_language_allowed(requested_title, languages):
        return False
    subjects = (
        payload.get("subjects")
        if payload.get("subjects") is not None
        else payload.get("subject")
        if payload.get("subject") is not None
        else payload.get("categories")
        if payload.get("categories") is not None
        else payload.get("genres")
        if payload.get("genres") is not None
        else fallback_genres
    )
    if catalog_derivative_subjects_conflict(requested_title, subjects):
        return False
    return True


def _verified_read_metadata(metadata, read):
    """Keep only fields from an exact ISBN result or a cached exact work key."""

    provenance = metadata.get("metadata_provenance", {})
    if not isinstance(provenance, dict):
        return {}, {}, ""
    traces = provenance.get("fetch_trace", [])
    payloads = provenance.get("source_payloads", [])
    if not isinstance(traces, list) or not isinstance(payloads, list):
        return {}, {}, ""

    read_raw_title = read.get("title", "")
    known_work_id = book_openlibrary_work_id(read)
    verified: dict[tuple[str, str], dict] = {}
    if known_work_id:
        returned_id_matches, title_matches, author_matches = (
            _openlibrary_work_identity_match(metadata, read)
        )
        work_source = next(
            (
                item for item in payloads
                if isinstance(item, dict)
                and item.get("provider") == "openlibrary"
                and str(item.get("provider_id") or "") == known_work_id
                and isinstance(item.get("payload"), dict)
            ),
            None,
        )
        matching_trace = any(
            isinstance(trace, dict)
            and trace.get("provider") == "openlibrary"
            and trace.get("status") == "matched"
            and trace.get("provider_id") == known_work_id
            for trace in traces
        )
        has_transient_trace = any(_trace_is_transient_work_failure(trace) for trace in traces)
        guards_ok = _read_payload_passes_catalog_guards(
            read_raw_title,
            work_source["payload"] if work_source else None,
            fallback_title=metadata.get("catalog_title", ""),
            fallback_genres=metadata.get("genres"),
            fallback_languages=(
                metadata.get("language")
                if metadata.get("language") is not None
                else metadata.get("languages")
            ),
        )
        if (
            returned_id_matches
            and title_matches
            and author_matches
            and matching_trace
            and not has_transient_trace
            and guards_ok
        ):
            verified[("openlibrary", known_work_id)] = {"kind": "verified_work_id"}
    else:
        wanted13, wanted10 = isbn_parts(read.get("isbn"))
        matched_isbn_traces = [
            trace for trace in traces
            if isinstance(trace, dict)
            and trace.get("query_kind") == "isbn"
            and trace.get("status") == "matched"
            and trace.get("provider")
            and trace.get("provider_id")
        ]
        for trace in matched_isbn_traces:
            provider = str(trace.get("provider") or "")
            provider_id = str(trace.get("provider_id") or "")
            source = next(
                (
                    item for item in payloads
                    if isinstance(item, dict)
                    and item.get("provider") == provider
                    and str(item.get("provider_id") or "") == provider_id
                    and isinstance(item.get("payload"), dict)
                ),
                None,
            )
            if not source:
                continue
            source_payload = source["payload"]
            identifier_matches = _returned_identifiers_match_read(
                source_payload.get("identifiers", []), wanted13, wanted10
            )
            title_matches = folded_title_matches(
                read.get("title", ""), source_payload.get("title", "")
            )
            catalog_authors = source_payload.get("authors", [])
            if not isinstance(catalog_authors, (list, tuple)):
                catalog_authors = [catalog_authors]
            author_matches = folded_author_matches(
                (read.get("author"), read.get("additional_authors")),
                catalog_authors,
            )
            guards_ok = _read_payload_passes_catalog_guards(
                read_raw_title,
                source_payload,
            )
            if identifier_matches and title_matches and author_matches and guards_ok:
                verified[(provider, provider_id)] = {
                    "kind": "isbn_record",
                    "query_kind": "isbn",
                    "identifier_verified": True,
                }

    if not verified:
        return {}, {}, ""

    fields = provenance.get("fields", {})
    if not isinstance(fields, dict):
        fields = {}
    trusted_payloads = [
        source for source in payloads
        if isinstance(source, dict)
        and (str(source.get("provider") or ""), str(source.get("provider_id") or "")) in verified
    ]
    filtered_fields = {}
    selected_by_field = {}
    for field in ("description", "genres", "cover_url", "release_date"):
        info = fields.get(field)
        if not isinstance(info, dict):
            continue
        sources = info.get("sources")
        if not isinstance(sources, list):
            sources = [info]
        selected = [
            source for source in sources
            if isinstance(source, dict)
            and (str(source.get("provider") or ""), str(source.get("provider_id") or "")) in verified
        ]
        if selected:
            # Never carry a merged field's top-level attribution through after
            # its source has been filtered out. In particular, genres can be
            # merged from one verified and one unrelated catalog result.
            selected_by_field[field] = selected
            selected_field = dict(selected[0])
            selected_field["provider"] = str(selected[0].get("provider") or "")
            selected_field["provider_id"] = str(selected[0].get("provider_id") or "")
            selected_field["source_field"] = str(selected[0].get("source_field") or "")
            if field == "genres":
                selected_values = normalize_subjects(
                    [
                        value
                        for source in selected
                        for payload in trusted_payloads
                        if payload.get("provider") == source.get("provider")
                        and str(payload.get("provider_id") or "") == str(source.get("provider_id") or "")
                        and isinstance(payload.get("payload"), dict)
                        for value in payload["payload"].get("genres", [])
                    ],
                    limit=METADATA_GENRE_LIMIT,
                )
                selected_field["value_sha256"] = hashlib.sha256(
                    json.dumps(selected_values, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
                ).hexdigest()
            filtered_fields[field] = (
                {**info, **selected_field, "sources": selected}
                if len(selected) != 1 or info.get("sources")
                else selected_field
            )

    filtered = dict(metadata)
    filtered["metadata_provenance"] = {
        **provenance,
        "fields": filtered_fields,
        "fetch_trace": [
            trace for trace in traces
            if isinstance(trace, dict)
            and (str(trace.get("provider") or ""), str(trace.get("provider_id") or "")) in verified
        ],
        "source_payloads": trusted_payloads,
    }
    for field, provider_key in (
        ("description", "description"),
        ("cover_url", "cover"),
        ("release_date", "release_date"),
        ("genres", "genres"),
    ):
        selected = selected_by_field.get(field, [])
        if not selected:
            filtered[field] = [] if field == "genres" else ""
            filtered[f"{provider_key}_provider"] = ""
            filtered[f"{provider_key}_provider_id"] = ""
            continue
        first = selected[0]
        filtered[f"{provider_key}_provider"] = str(first.get("provider") or "")
        filtered[f"{provider_key}_provider_id"] = str(first.get("provider_id") or "")
        if field == "genres":
            filtered["genres"] = normalize_subjects(
                [
                    value
                    for source in selected
                    for payload in trusted_payloads
                    if payload.get("provider") == source.get("provider")
                    and str(payload.get("provider_id") or "") == str(source.get("provider_id") or "")
                    and isinstance(payload.get("payload"), dict)
                    for value in payload["payload"].get("genres", [])
                ],
                limit=METADATA_GENRE_LIMIT,
            )

    identity_provider, identity_provider_id = next(iter(verified))
    verified_work_id = (
        book_openlibrary_work_id({"openlibrary_work_id": identity_provider_id})
        if identity_provider == "openlibrary"
        else ""
    )
    evidence = {
        "kind": verified[(identity_provider, identity_provider_id)]["kind"],
        "provider": identity_provider,
        "provider_id": identity_provider_id,
        "isbn_sha256": hashlib.sha256("|".join(isbn_parts(read.get("isbn"))).encode()).hexdigest(),
    }
    return filtered, evidence, verified_work_id


def _read_metadata_attempt_provenance(provenance, *, status, error_type=""):
    """Keep bounded request evidence without caching an unverified book record."""

    traces = provenance.get("fetch_trace", []) if isinstance(provenance, dict) else []
    safe_traces = []
    if isinstance(traces, list):
        for trace in traces[:12]:
            if not isinstance(trace, dict):
                continue
            item = {
                key: str(trace[key])[:100]
                for key in ("provider", "status", "query_kind", "identifier_evidence", "error_type")
                if trace.get(key) is not None
            }
            if isinstance(trace.get("http_status"), int):
                item["http_status"] = trace["http_status"]
            if isinstance(trace.get("matched_count"), int):
                item["matched_count"] = max(0, trace["matched_count"])
            if item:
                safe_traces.append(item)
    fetched_at = provenance.get("fetched_at") if isinstance(provenance, dict) else ""
    result = {
        "fetched_at": str(fetched_at or datetime.now(UTC).isoformat(timespec="seconds"))[:40],
        "attempt_status": str(status)[:60],
        "fetch_trace": safe_traces,
        "source_payloads": [],
    }
    if error_type:
        result["error_type"] = str(error_type)[:100]
    return result


def read_metadata_refresh_remaining(
    retry_days: int = READ_METADATA_RETRY_DAYS,
) -> int:
    """Count ISBN-bearing reads due for bounded metadata enrichment."""

    retry_before = datetime.now(UTC) - timedelta(days=max(1, int(retry_days)))
    return sum(
        1 for read in _read_metadata_rows()
        if _read_metadata_attempt_is_due(read, retry_before)
    )


def _read_field_sources(provenance, field):
    fields = provenance.get("fields", {}) if isinstance(provenance, dict) else {}
    info = fields.get(field) if isinstance(fields, dict) else None
    if not isinstance(info, dict):
        return []
    sources = info.get("sources")
    if not isinstance(sources, list):
        sources = [info]
    return [source for source in sources if isinstance(source, dict)]


def verified_read_metadata_identity(read, metadata) -> str | None:
    """Return the identity check still supported by this read and the cached evidence."""
    # A single-book check can already carry a work ID projected from this
    # cache. Compare the fingerprint against the original imported identity.
    original = {key: read.get(key) for key in ("title", "author", "isbn", "openlibrary_work_id")}
    if metadata["identity_hash"] != read_metadata_identity_hash(original):
        return None
    try:
        evidence = json.loads(metadata["identity_evidence"])
    except (TypeError, ValueError):
        return None
    if not isinstance(evidence, dict):
        return None
    provider, provider_id = metadata["identity_provider"], metadata["identity_provider_id"]
    if (
        provider not in {"openlibrary", "google_books"} or not provider_id
        or evidence.get("provider") != provider or evidence.get("provider_id") != provider_id
    ):
        return None
    work = book_openlibrary_work_id(read)
    verified_work = metadata["verified_work_id"]
    if verified_work and (
        provider != "openlibrary"
        or book_openlibrary_work_id({"openlibrary_work_id": provider_id}) != verified_work
        or (work and work != verified_work)
    ):
        return None
    if evidence.get("kind") == "verified_work_id":
        if not work or work != verified_work:
            return None
    elif evidence.get("kind") == "isbn_record":
        parts = isbn_parts(read.get("isbn"))
        isbn_digest = hashlib.sha256("|".join(parts).encode()).hexdigest()
        if not any(parts) or evidence.get("isbn_sha256") != isbn_digest:
            return None
    else:
        return None

    return evidence["kind"]


def _verified_rating_subjects(read, metadata, providers):
    """Accept only a current identity and the exact catalog field verified at ingestion."""
    if not verified_read_metadata_identity(read, metadata):
        return []
    try:
        field = json.loads(metadata["genre_provenance"])
    except (TypeError, ValueError):
        return []
    if not isinstance(field, dict):
        return []
    sources = field.get("sources", [field])
    if not isinstance(sources, list) or not sources or not all(
        isinstance(source, dict)
        and source.get("provider") in ("openlibrary", "google_books")
        and isinstance(source.get("provider_id"), str) and source["provider_id"]
        and (source["provider"], source["provider_id"]) in providers
        for source in sources
    ):
        return []
    subjects = normalize_subjects(metadata["genres"], limit=METADATA_GENRE_LIMIT)
    encoded = json.dumps(subjects, ensure_ascii=False, separators=(",", ":")).encode()
    if hashlib.sha256(encoded).hexdigest() != field.get("value_sha256"):
        return []
    return subjects


def attach_verified_read_subjects(con, reads):
    """Attach local rating features without changing read embedding documents."""
    by_id = {}
    for read in reads:
        read.pop("catalog_subjects", None)
        if read.get("id") is not None and not read.get("exclude_from_recommendations"):
            by_id[int(read["id"])] = read
    ids = list(by_id)
    for start in range(0, len(ids), 400):
        batch = ids[start:start + 400]
        marks = ",".join("?" for _ in batch)
        found = con.execute(
            "SELECT m.read_id, m.identity_hash, m.identity_evidence, m.identity_provider, "
            "m.identity_provider_id, m.verified_work_id, m.genres, "
            "json_extract(m.metadata_provenance,'$.fields.genres') AS genre_provenance, "
            "p.provider, p.provider_id FROM read_metadata m "
            "JOIN metadata_field_provenance p ON p.entity_type='read' AND p.entity_id=m.read_id "
            "AND p.field='genres' AND p.confidence=1 "
            f"WHERE m.read_id IN ({marks}) AND m.genres!='[]' ORDER BY m.read_id",
            batch,
        )
        for idx, (read_id, group) in enumerate(itertools.groupby(found, key=lambda row: row["read_id"])):
            if idx and idx % 64 == 0 and threading.current_thread() is not threading.main_thread():
                time.sleep(0.0002)
            rows_for_read = list(group)
            providers = {(r["provider"], r["provider_id"]) for r in rows_for_read}
            read = by_id[read_id]
            subjects = _verified_rating_subjects(read, rows_for_read[0], providers)
            if subjects:
                read["catalog_subjects"] = subjects


def _verified_read_synopsis(read, metadata) -> str:
    """Use a catalog synopsis only while its text and author evidence still match."""
    kind = verified_read_metadata_identity(read, metadata)
    if not kind:
        return ""
    try:
        provenance = json.loads(metadata["metadata_provenance"])
    except (TypeError, ValueError):
        return ""
    sources = _read_field_sources(provenance, "description")
    if len(sources) != 1:
        return ""
    field = sources[0]
    text = metadata["description"]
    provider, provider_id = metadata["provider"], metadata["provider_id"]
    if (
        provider not in ("openlibrary", "google_books") or not provider_id
        or (field.get("provider"), field.get("provider_id")) != (provider, provider_id)
        or field.get("kind") != "synopsis" or field.get("source_field") != "description"
        or field.get("normalization_version") != METADATA_NORMALIZATION_VERSION
        or not isinstance(text, str) or not text.strip()
        or hashlib.sha256(text.encode()).hexdigest() != field.get("value_sha256")
    ):
        return ""
    work = metadata["verified_work_id"] or book_openlibrary_work_id(read)
    if kind == "verified_work_id" and (provider, provider_id) != ("openlibrary", work):
        return ""
    if provider == "openlibrary" and work and book_openlibrary_work_id({"openlibrary_work_id": provider_id}) != work:
        return ""
    payloads = provenance.get("source_payloads")
    if not isinstance(payloads, list):
        return ""
    for item in payloads:
        if not isinstance(item, dict) or (item.get("provider"), item.get("provider_id")) != (provider, provider_id):
            continue
        payload = item.get("payload")
        if isinstance(payload, dict) and folded_author_matches(
            (read.get("author"), read.get("additional_authors")), payload.get("authors")
        ):
            return text
    return ""


def attach_verified_read_synopses(con, reads):
    """Enrich local similarity seeds after checking their original embedding documents."""
    by_id = {}
    for read in reads:
        read.pop("catalog_synopsis", None)
        if read.get("id") is not None and not read.get("exclude_from_recommendations"):
            by_id[int(read["id"])] = read
    ids = list(by_id)
    for start in range(0, len(ids), 400):
        batch = ids[start:start + 400]
        marks = ",".join("?" for _ in batch)
        found = con.execute(
            "SELECT m.read_id, m.identity_hash, m.identity_evidence, m.identity_provider, "
            "m.identity_provider_id, m.verified_work_id, m.description, m.metadata_provenance, "
            "p.provider, p.provider_id FROM read_metadata m "
            "JOIN metadata_field_provenance p ON p.entity_type='read' AND p.entity_id=m.read_id "
            "AND p.field='description' AND p.confidence=1 "
            f"WHERE m.read_id IN ({marks}) AND m.description_kind='synopsis' AND m.description!=''",
            batch,
        )
        for metadata in found:
            read = by_id[metadata["read_id"]]
            if description := _verified_read_synopsis(read, metadata):
                read["catalog_synopsis"] = description


def _read_description_upgrade_allowed(con, read_id, existing, metadata, description, description_kind):
    """Allow opener-to-synopsis replacement only for the exact cached source."""

    if (
        not existing
        or not existing["description"]
        or existing["description_kind"] != "opening_sentence"
        or description_kind != "synopsis"
        or not description
    ):
        return False

    cached_source = con.execute(
        "SELECT provider,provider_id FROM metadata_field_provenance "
        "WHERE entity_type='read' AND entity_id=? AND field='description' "
        "ORDER BY verified_at DESC LIMIT 1",
        (read_id,),
    ).fetchone()
    if cached_source:
        cached_pair = (str(cached_source["provider"] or ""), str(cached_source["provider_id"] or ""))
    else:
        try:
            prior = json.loads(existing["metadata_provenance"] or "{}")
        except (TypeError, ValueError, json.JSONDecodeError):
            prior = {}
        sources = _read_field_sources(prior, "description")
        if not sources:
            return False
        cached_pair = (str(sources[0].get("provider") or ""), str(sources[0].get("provider_id") or ""))
    if not all(cached_pair):
        return False

    provenance = metadata.get("metadata_provenance", {})
    for source in _read_field_sources(provenance, "description"):
        pair = (str(source.get("provider") or ""), str(source.get("provider_id") or ""))
        if pair != cached_pair or str(source.get("kind") or "") != "synopsis":
            continue
        for payload in provenance.get("source_payloads", []) if isinstance(provenance, dict) else []:
            if (
                isinstance(payload, dict)
                and str(payload.get("provider") or "") == pair[0]
                and str(payload.get("provider_id") or "") == pair[1]
                and isinstance(payload.get("payload"), dict)
                and str(payload["payload"].get("opening_sentence") or "") == existing["description"]
            ):
                return True
    return False


def _read_metadata_provenance_for_storage(existing, attempt, fields_added, verified):
    """Retain provenance for cached primitives while recording each attempt."""

    try:
        previous = json.loads(existing["metadata_provenance"] or "{}") if existing else {}
    except (TypeError, ValueError, json.JSONDecodeError):
        previous = {}
    if not isinstance(previous, dict):
        previous = {}
    try:
        previous_evidence = json.loads(existing["identity_evidence"] or "{}") if existing else {}
    except (TypeError, ValueError, json.JSONDecodeError):
        previous_evidence = {}
    has_previous_identity = bool(
        existing
        and str(existing["identity_provider"] or "")
        and str(existing["identity_provider_id"] or "")
        and isinstance(previous_evidence, dict)
        and previous_evidence
    )
    if "work_lookup_authors" in previous:
        attempt = {**attempt, "work_lookup_authors": previous["work_lookup_authors"]}
    if not verified:
        if has_previous_identity:
            previous["last_attempt"] = attempt
            return previous
        return attempt

    if not has_previous_identity:
        return attempt

    old_fields = previous.get("fields", {})
    if not isinstance(old_fields, dict):
        old_fields = {}
    new_fields = attempt.get("fields", {}) if isinstance(attempt, dict) else {}
    if not isinstance(new_fields, dict):
        new_fields = {}
    stored_fields = dict(old_fields)
    for field, contributed in fields_added.items():
        if contributed and field in new_fields:
            stored_fields[field] = new_fields[field]

    needed_sources = set()
    for field_info in stored_fields.values():
        sources = field_info.get("sources") if isinstance(field_info, dict) else None
        if not isinstance(sources, list):
            sources = [field_info] if isinstance(field_info, dict) else []
        for source in sources:
            if isinstance(source, dict) and source.get("provider") and source.get("provider_id"):
                needed_sources.add((str(source["provider"]), str(source["provider_id"])))
    payload_by_source = {}
    # Keep every payload behind this verification, even when it added no fields:
    # the due check compares its title and author with the read.
    for provenance in (previous, attempt):
        payloads = provenance.get("source_payloads", []) if isinstance(provenance, dict) else []
        if not isinstance(payloads, list):
            continue
        for source in payloads:
            if not isinstance(source, dict):
                continue
            pair = (str(source.get("provider") or ""), str(source.get("provider_id") or ""))
            if (provenance is attempt or pair in needed_sources) and isinstance(source.get("payload"), dict):
                payload_by_source[pair] = source

    combined = dict(attempt)
    combined["fields"] = stored_fields
    combined["source_payloads"] = [payload_by_source[pair] for pair in sorted(payload_by_source)]
    combined["attempt_status"] = "verified"
    return combined


def _load_due_read_metadata_batch(limit: int) -> tuple[list[dict], str]:
    retry_before = datetime.now(UTC) - timedelta(days=READ_METADATA_RETRY_DAYS)
    due = [
        read for read in _read_metadata_rows()
        if _read_metadata_attempt_is_due(read, retry_before)
    ]
    batch_size = max(1, min(int(limit), READ_METADATA_BATCH_SIZE))
    batch = due[:batch_size]
    if not batch:
        return [], ""
    google_books_api_key, _source = google_books_access.effective_api_key(
        read_setting=private_setting
    )
    return batch, google_books_api_key


def _persist_read_metadata_attempt(
    read: dict,
    metadata: dict,
    identity_evidence: dict,
    verified_work_id: str,
    identity_provider: str,
    identity_provider_id: str,
    metadata_provenance: dict,
    description: str,
    description_kind: str,
    genres: list[str],
    setting_places: list[str],
    setting_periods: list[str],
    cover_url: str,
    release_date: str,
    date_kind: str,
    checked_timestamp: str,
    ddc: str | None = None,
    lcc: str | None = None,
    opening_sentence: str = "",
    preview_url: str = "",
) -> int:
    with transaction() as con:
        if not _read_lookup_current(con, read):
            return 0
        read_id = int(read["id"])
        identity_hash = read_metadata_identity_hash(read)
        existing = con.execute("SELECT * FROM read_metadata WHERE read_id=?", (read_id,)).fetchone()
        if existing and existing["identity_hash"] != identity_hash:
            clear_read_catalog_metadata(con, read_id)
            existing = None

        previous_genres = normalize_subjects(existing["genres"] if existing else [], limit=METADATA_GENRE_LIMIT)
        merged_genres = normalize_subjects(previous_genres + genres, limit=METADATA_GENRE_LIMIT)
        previous_setting_places = normalize_setting_facets(
            existing["setting_places"] if existing else [],
            limit=METADATA_SETTING_PLACE_LIMIT,
        )
        merged_setting_places = normalize_setting_facets(
            previous_setting_places + setting_places,
            limit=METADATA_SETTING_PLACE_LIMIT,
        )
        previous_setting_periods = normalize_setting_facets(
            existing["setting_periods"] if existing else [],
            limit=METADATA_SETTING_PERIOD_LIMIT,
        )
        merged_setting_periods = normalize_setting_facets(
            previous_setting_periods + setting_periods,
            limit=METADATA_SETTING_PERIOD_LIMIT,
        )
        previous_description = existing["description"] if existing else ""
        previous_cover = existing["cover_url"] if existing else ""
        previous_release = existing["release_date"] if existing else ""
        description_upgrade = _read_description_upgrade_allowed(
            con,
            read_id,
            existing,
            metadata,
            description,
            description_kind,
        )
        new_description = (
            description
            if not previous_description or description_upgrade
            else previous_description
        )
        new_description_kind = (
            description_kind
            if not previous_description or description_upgrade
            else existing["description_kind"]
        )
        new_cover = cover_url if cover_url and (not previous_cover or is_weak_cover_url(previous_cover)) else previous_cover
        new_release = previous_release or release_date
        new_date_kind = existing["date_kind"] if existing and previous_release else date_kind
        previous_ddc = normalize_ddc(existing["ddc"]) if existing and "ddc" in existing.keys() else None
        previous_lcc = normalize_lcc(existing["lcc"]) if existing and "lcc" in existing.keys() else None
        new_ddc = normalize_ddc(ddc) or previous_ddc
        new_lcc = normalize_lcc(lcc) or previous_lcc
        previous_opening_sentence = _clean_metadata_text(
            existing["opening_sentence"] if existing and "opening_sentence" in existing.keys() else "",
            1500,
        )
        incoming_opening_sentence = _clean_metadata_text(opening_sentence, 1500)
        if description_upgrade and not incoming_opening_sentence and previous_description:
            incoming_opening_sentence = _clean_metadata_text(previous_description, 1500)
        new_opening_sentence = incoming_opening_sentence or previous_opening_sentence
        previous_preview_url = validate_preview_url(
            existing["preview_url"] if existing and "preview_url" in existing.keys() else ""
        )
        new_preview_url = validate_preview_url(preview_url) or previous_preview_url
        fields_added = {
            "description": bool(description and (not previous_description or description_upgrade)),
            "opening_sentence": bool(new_opening_sentence and new_opening_sentence != previous_opening_sentence),
            "preview_url": bool(new_preview_url and new_preview_url != previous_preview_url),
            "genres": merged_genres != previous_genres,
            "setting_places": merged_setting_places != previous_setting_places,
            "setting_periods": merged_setting_periods != previous_setting_periods,
            "cover_url": bool(new_cover and new_cover != previous_cover),
            "release_date": bool(release_date and not previous_release),
        }
        try:
            existing_identity_evidence = json.loads(existing["identity_evidence"] or "{}") if existing else {}
        except (TypeError, ValueError, json.JSONDecodeError):
            existing_identity_evidence = {}
        preserve_identity = bool(
            existing
            and not identity_evidence
            and existing["identity_provider"]
            and existing["identity_provider_id"]
            and isinstance(existing_identity_evidence, dict)
            and existing_identity_evidence
        )
        stored_identity_provider = (
            identity_provider if identity_evidence else str(existing["identity_provider"] or "") if preserve_identity else ""
        )
        stored_identity_provider_id = (
            identity_provider_id if identity_evidence else str(existing["identity_provider_id"] or "") if preserve_identity else ""
        )
        stored_verified_work_id = (
            verified_work_id if identity_evidence else str(existing["verified_work_id"] or "") if preserve_identity else ""
        )
        stored_identity_evidence = (
            identity_evidence
            if identity_evidence
            else existing_identity_evidence if preserve_identity
            else {}
        )
        stored_provenance = _read_metadata_provenance_for_storage(
            existing,
            metadata_provenance,
            fields_added,
            bool(identity_evidence),
        )
        con.execute(
            """INSERT INTO read_metadata(
                read_id,verified_work_id,identity_provider,identity_provider_id,
                identity_evidence,metadata_provenance,identity_hash,
                description,description_kind,opening_sentence,preview_url,
                genres,setting_places,setting_periods,
                ddc,lcc,
                cover_url,release_date,date_kind,metadata_checked_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(read_id) DO UPDATE SET
                verified_work_id=excluded.verified_work_id,
                identity_provider=excluded.identity_provider,
                identity_provider_id=excluded.identity_provider_id,
                identity_evidence=excluded.identity_evidence,
                metadata_provenance=excluded.metadata_provenance,
                identity_hash=excluded.identity_hash,
                description=excluded.description,description_kind=excluded.description_kind,
                opening_sentence=excluded.opening_sentence,
                preview_url=excluded.preview_url,
                genres=excluded.genres,
                setting_places=excluded.setting_places,
                setting_periods=excluded.setting_periods,
                ddc=excluded.ddc,
                lcc=excluded.lcc,
                cover_url=excluded.cover_url,
                release_date=excluded.release_date,date_kind=excluded.date_kind,
                metadata_checked_at=excluded.metadata_checked_at""",
            (
                read_id, stored_verified_work_id, stored_identity_provider, stored_identity_provider_id,
                json.dumps(stored_identity_evidence, ensure_ascii=False, separators=(",", ":")),
                json.dumps(stored_provenance, ensure_ascii=False, separators=(",", ":")),
                identity_hash, new_description, new_description_kind,
                new_opening_sentence, new_preview_url,
                json.dumps(merged_genres, ensure_ascii=False, separators=(",", ":")),
                json.dumps(merged_setting_places, ensure_ascii=False, separators=(",", ":")),
                json.dumps(merged_setting_periods, ensure_ascii=False, separators=(",", ":")),
                new_ddc, new_lcc,
                new_cover, new_release, new_date_kind, checked_timestamp,
            ),
        )
        provenance_item = dict(metadata)
        provenance_item["_metadata_provenance"] = metadata.get("metadata_provenance", {})
        for field, contributed in fields_added.items():
            if contributed and field in {"description", "genres", "cover_url", "release_date"}:
                _persist_metadata_field_provenance(
                    con,
                    "read",
                    read_id,
                    field,
                    provenance_item,
                    default_provider=identity_provider,
                    default_provider_id=identity_provider_id,
                    default_confidence=1.0,
                )
        return int(any(fields_added.values()))


def _clear_contradicted_read_work_id(read: dict) -> bool:
    with transaction() as con:
        if not _read_lookup_current(con, read):
            return False
        # Stamp the lookup so the identity job does not reassign the same ID at once.
        con.execute(
            "UPDATE reads SET openlibrary_work_id='',openlibrary_lookup_attempted_at=? WHERE id=?",
            (datetime.now(UTC).isoformat(), read["id"]),
        )
        return True


async def refresh_read_metadata(
    limit: int = READ_METADATA_BATCH_SIZE,
) -> dict[str, int]:
    """Cache exact-identity public metadata without editing reads or ratings."""

    batch, google_books_api_key = await asyncio.to_thread(
        _load_due_read_metadata_batch, limit
    )
    if not batch:
        return {"checked": 0, "updated": 0, "lookup_failures": 0, "remaining": 0}

    checked_at = lambda: datetime.now(UTC).isoformat(timespec="microseconds")
    updated = 0
    lookup_failures = 0
    async with metadata_client() as client:
        for read in batch:
            read_isbn13, read_isbn10 = isbn_parts(read.get("isbn"))
            work_id = book_openlibrary_work_id(read)
            metadata = {}
            attempt_provenance = {}
            attempt_error_type = ""
            identity_evidence = {}
            verified_work_id = ""
            title_only_work_mismatch = False
            try:
                if work_id:
                    combined_author = ", ".join(
                        str(part).strip()
                        for part in (read.get("author"), read.get("additional_authors"))
                        if str(part or "").strip()
                    )
                    work_metadata = await resolve_openlibrary_work_metadata(
                        work_id,
                        title=str(read.get("title") or ""),
                        author=combined_author,
                        client=client,
                    )
                    attempt_provenance = work_metadata.get("metadata_provenance", {})
                    traces = (
                        attempt_provenance.get("fetch_trace", [])
                        if isinstance(attempt_provenance, dict)
                        else []
                    )
                    matched_work_trace = any(
                        isinstance(trace, dict)
                        and trace.get("status") == "matched"
                        and trace.get("provider_id") == work_id
                        for trace in traces
                    )
                    if not matched_work_trace:
                        metadata = {}
                    else:
                        metadata = work_metadata
                    metadata, identity_evidence, verified_work_id = _verified_read_metadata(
                        metadata, read
                    )
                    has_transient_work_error = any(
                        _trace_is_transient_work_failure(trace)
                        for trace in traces
                    )
                    returned_id_matches, title_matches, author_matches = (
                        _openlibrary_work_identity_match(work_metadata, read)
                        if matched_work_trace
                        else (False, False, False)
                    )
                    has_hard_work_trace_contradiction = any(
                        isinstance(trace, dict)
                        and trace.get("query_kind") != "verified_work_author"
                        and (
                            trace.get("http_status") == 404
                            or trace.get("status")
                            in {"work_id_mismatch", "invalid_work_id"}
                        )
                        for trace in traces
                    )
                    work_contradicted = (
                        not identity_evidence
                        and not has_transient_work_error
                        and (
                            has_hard_work_trace_contradiction
                            or (
                                matched_work_trace
                                and (not returned_id_matches or not author_matches)
                            )
                        )
                    )
                    title_only_work_mismatch = (
                        not identity_evidence
                        and not has_transient_work_error
                        and not work_contradicted
                        and matched_work_trace
                        and returned_id_matches
                        and author_matches
                        and not title_matches
                    )
                    if work_contradicted:
                        cleared = await asyncio.to_thread(_clear_contradicted_read_work_id, read)
                        if cleared:
                            read = {**read, "openlibrary_work_id": ""}
                            work_id = ""
                            fallback_metadata = await resolve_book_metadata(
                                str(read.get("title") or ""),
                                str(read.get("author") or ""),
                                isbn13=read_isbn13,
                                isbn10=read_isbn10,
                                google_books_api_key=google_books_api_key,
                                client=client,
                            )
                            attempt_provenance = fallback_metadata.get(
                                "metadata_provenance", {}
                            )
                            metadata, identity_evidence, verified_work_id = (
                                _verified_read_metadata(fallback_metadata, read)
                            )
                    elif title_only_work_mismatch and (read_isbn13 or read_isbn10):
                        fallback_metadata = await resolve_book_metadata(
                            str(read.get("title") or ""),
                            str(read.get("author") or ""),
                            isbn13=read_isbn13,
                            isbn10=read_isbn10,
                            google_books_api_key=google_books_api_key,
                            client=client,
                        )
                        attempt_provenance = fallback_metadata.get(
                            "metadata_provenance", {}
                        )
                        metadata, identity_evidence, verified_work_id = (
                            _verified_read_metadata(
                                fallback_metadata,
                                {**read, "openlibrary_work_id": ""},
                            )
                        )
                else:
                    metadata = await resolve_book_metadata(
                        str(read.get("title") or ""),
                        str(read.get("author") or ""),
                        isbn13=read_isbn13,
                        isbn10=read_isbn10,
                        google_books_api_key=google_books_api_key,
                        client=client,
                    )
                    attempt_provenance = metadata.get("metadata_provenance", {})
                    metadata, identity_evidence, verified_work_id = _verified_read_metadata(
                        metadata, read
                    )
                if identity_evidence:
                    attempt_provenance = {
                        **metadata.get("metadata_provenance", {}),
                        "attempt_status": "verified",
                    }
                else:
                    attempt_provenance = _read_metadata_attempt_provenance(
                        attempt_provenance,
                        status="identity_unverified",
                    )
            except Exception as exc:
                # Provider failures and invalid identity matches receive the
                # same negative-cache window, so one bad record cannot spin.
                lookup_failures += 1
                attempt_error_type = type(exc).__name__
                attempt_provenance = _read_metadata_attempt_provenance(
                    attempt_provenance,
                    status="request_error",
                    error_type=attempt_error_type,
                )
                metadata, identity_evidence, verified_work_id = {}, {}, ""

            identity_provider = str(identity_evidence.get("provider") or "")
            identity_provider_id = str(identity_evidence.get("provider_id") or "")
            if identity_evidence or attempt_error_type:
                metadata_provenance = attempt_provenance
            else:
                has_transient_attempt = any(
                    isinstance(trace, dict)
                    and trace.get("status")
                    in {
                        "request_error",
                        "rate_limited",
                        "server_error",
                        "timeout",
                    }
                    for trace in attempt_provenance.get("fetch_trace", [])
                )
                attempt_status = (
                    "provider_unavailable"
                    if has_transient_attempt
                    else "work_title_variant"
                    if title_only_work_mismatch
                    else "no_verified_record"
                )
                metadata_provenance = _read_metadata_attempt_provenance(
                    attempt_provenance,
                    status=attempt_status,
                )
            description = str(metadata.get("description") or "").strip()
            description_kind = str(metadata.get("description_kind") or "")
            genres = normalize_subjects(metadata.get("genres", []), limit=METADATA_GENRE_LIMIT)
            setting_places = normalize_setting_facets(
                metadata.get("setting_places", []), limit=METADATA_SETTING_PLACE_LIMIT
            )
            setting_periods = normalize_setting_facets(
                metadata.get("setting_periods", []), limit=METADATA_SETTING_PERIOD_LIMIT
            )
            cover_url = safe_cover_url(metadata.get("cover_url", ""))
            release_date = str(metadata.get("release_date") or "")
            date_kind = str(metadata.get("date_kind") or "")
            meta_ddc = normalize_ddc(metadata.get("ddc"))
            meta_lcc = normalize_lcc(metadata.get("lcc"))
            opening_sentence = _clean_metadata_text(metadata.get("opening_sentence"), 1500)
            preview_url = validate_preview_url(metadata.get("preview_url"))

            updated += await asyncio.to_thread(
                _persist_read_metadata_attempt,
                read,
                metadata,
                identity_evidence,
                verified_work_id,
                identity_provider,
                identity_provider_id,
                metadata_provenance,
                description,
                description_kind,
                genres,
                setting_places,
                setting_periods,
                cover_url,
                release_date,
                date_kind,
                checked_at(),
                meta_ddc,
                meta_lcc,
                opening_sentence,
                preview_url,
            )

    remaining = await asyncio.to_thread(read_metadata_refresh_remaining)
    return {
        "checked": len(batch),
        "updated": updated,
        "lookup_failures": lookup_failures,
        "remaining": remaining,
    }

class SourceNotModified(Exception):
    """The server confirmed that our stored copy of a source is current."""


# Per-scan record of fetch_bytes responses, plus validators to send with the first.
_FETCH_EXCHANGE: ContextVar[dict | None] = ContextVar("source_fetch_exchange", default=None)


async def _fetch_bytes_with_client(
    client,
    url: str,
    allow_goodreads_http=False,
    *,
    return_url=False,
    return_permanent_url=False,
):
    current_url = str(url)
    permanent_url = current_url
    still_permanent = True
    exchange = _FETCH_EXCHANGE.get()
    validators = exchange.pop("send", None) if exchange else None
    for _ in range(SOURCE_MAX_REDIRECTS + 1):
        async with _request_pinned(
            client,
            "GET",
            current_url,
            allow_http=allow_goodreads_http,
            **({"headers": validators} if validators else {}),
        ) as response:
            if validators and response.status_code == 304:
                raise SourceNotModified
            validators = None
            if exchange is not None:
                exchange["responses"].append(
                    (
                        response.status_code,
                        response.headers.get("etag"),
                        response.headers.get("last-modified"),
                    )
                )
            if response.is_redirect:
                location = response.headers.get("location")
                if not location:
                    raise ValueError("Source returned an invalid redirect")
                next_url = str(httpx.URL(current_url).join(location))
                if still_permanent and response.status_code in {301, 308}:
                    permanent_url = next_url
                else:
                    still_permanent = False
                current_url = next_url
                continue
            response.raise_for_status()
            content_type = validate_response_headers(
                response,
                max_bytes=settings.source_max_bytes,
                allowed_content_types=SOURCE_CONTENT_TYPES,
                allow_missing_content_type=False,
                content_type_error="Source returned an unsupported content type",
                size_error="Source response is too large",
            )
            content = await read_bounded_bytes_async(
                response,
                max_bytes=settings.source_max_bytes,
                allowed_content_types=SOURCE_CONTENT_TYPES,
                allow_missing_content_type=False,
                content_type_error="Source returned an unsupported content type",
                size_error="Source response is too large",
            )
            if return_permanent_url:
                return content, content_type, current_url, permanent_url
            if return_url:
                return content, content_type, current_url
            return content, content_type
    raise ValueError("Source returned too many redirects")


async def fetch_bytes(
    url: str,
    allow_goodreads_http=False,
    client=None,
    *,
    return_url=False,
    return_permanent_url=False,
):
    active_client = client if client is not None else _ACTIVE_SOURCE_CLIENT.get()
    if active_client is not None:
        return await _fetch_bytes_with_client(
            active_client,
            url,
            allow_goodreads_http,
            return_url=return_url,
            return_permanent_url=return_permanent_url,
        )
    async with _source_client() as owned_client:
        return await _fetch_bytes_with_client(
            owned_client,
            url,
            allow_goodreads_http,
            return_url=return_url,
            return_permanent_url=return_permanent_url,
        )


async def _call_fetch_bytes(url: str, *, client=None):
    params = inspect.signature(fetch_bytes).parameters
    accepts_kwargs = any(
        param.kind == inspect.Parameter.VAR_KEYWORD for param in params.values()
    )
    kwargs = {}
    if client is not None and ("client" in params or accepts_kwargs):
        kwargs["client"] = client
    if "return_permanent_url" in params:
        kwargs["return_permanent_url"] = True
    elif "return_url" in params:
        kwargs["return_url"] = True
    result = await fetch_bytes(url, **kwargs)
    if isinstance(result, tuple) and len(result) == 4:
        return result
    if isinstance(result, tuple) and len(result) == 3:
        content, content_type, final_url = result
        return content, content_type, final_url, str(url)
    content, content_type = result
    return content, content_type, str(url), str(url)


def _goodreads_tooltip_params(resource_ids):
    params = []
    for resource_id in resource_ids:
        key = f"Book.{resource_id}"
        params.extend(
            [
                (f"resources[{key}][type]", "Book"),
                (f"resources[{key}][id]", resource_id),
            ]
        )
    return params


async def _goodreads_tooltips(client, resource_ids):
    if not resource_ids:
        return {}

    async def request_batches():
        collected = {}
        for start in range(0, len(resource_ids), 50):
            async with _request_pinned(
                client,
                "GET",
                GOODREADS_TOOLTIPS_URL,
                params=_goodreads_tooltip_params(resource_ids[start : start + 50]),
            ) as response:
                response.raise_for_status()
                payload = await read_bounded_json_async(
                    response,
                    max_bytes=settings.source_max_bytes,
                    content_type_error="Goodreads tooltips returned an unsupported content type",
                    size_error="Goodreads tooltips response is too large",
                )
            batch = payload.get("tooltips", {}) if isinstance(payload, dict) else {}
            if isinstance(batch, dict):
                collected.update(batch)
        return collected

    try:
        return await request_batches()
    except httpx.HTTPError:
        # Goodreads normally accepts the session established by the source
        # page. If an edge node requires a fresh session, seed it once and
        # retry the same bounded batches; the fixed public host is pinned and
        # revalidated on every request.
        async with _request_pinned(client, "GET", "https://www.goodreads.com/") as home:
            home.raise_for_status()
            await read_bounded_bytes_async(
                home,
                max_bytes=settings.source_max_bytes,
                allowed_content_types=SOURCE_CONTENT_TYPES,
                allow_missing_content_type=True,
                content_type_error="Goodreads returned an unsupported content type",
                size_error="Goodreads response is too large",
            )
        return await request_batches()


def _parse_goodreads_blog_tooltips(items, tooltips):
    enriched = []
    for item in items:
        match = GOODREADS_BOOK_ID_RE.search(item.get("source_url", ""))
        tooltip_html = tooltips.get(f"Book.{match.group(1)}") if match else ""
        if not tooltip_html:
            enriched.append(item)
            continue
        soup = BeautifulSoup(tooltip_html, "html.parser")
        title_node = soup.select_one("h2 a, a.readable")
        authors = [
            _clean_text(author.get_text(" ", strip=True), 300)
            for author in soup.select("a.authorName")
            if author.get_text(strip=True)
        ]
        tooltip_description = _goodreads_tooltip_description(soup)
        published = soup.select_one(".bookRatingAndPublishing")
        published_text = published.get_text(" ", strip=True) if published else ""
        year_match = GOODREADS_YEAR_RE.search(published_text)
        book_link = title_node.get("href") if title_node else ""
        updated = {
            **item,
            "title": _clean_text(title_node.get_text(" ", strip=True), 500)
            if title_node
            else item["title"],
            "author": ", ".join(authors)[:300] if authors else item["author"],
            "description": tooltip_description,
            "source_url": metadata_url(
                urljoin("https://www.goodreads.com", book_link), item.get("source_url", "")
            ),
            "release_date": f"{year_match.group(1)}-01-01" if year_match else None,
            "date_kind": "year" if year_match else item.get("date_kind", "source"),
        }
        enriched.append(updated)
    return enriched


async def enrich_goodreads_blog_items(items, client):
    resource_ids = []
    for item in items:
        match = GOODREADS_BOOK_ID_RE.search(item.get("source_url", ""))
        if match and match.group(1) not in resource_ids:
            resource_ids.append(match.group(1))
    try:
        tooltips = await _goodreads_tooltips(client, resource_ids)
    except Exception:
        # The page itself remains a valid source if Goodreads temporarily
        # blocks or changes the tooltip endpoint; retain card-level metadata.
        return items
    if not items or not tooltips:
        return list(items)
    return await _run_in_source_parse_worker(
        _parse_goodreads_blog_tooltips, items, tooltips
    )


def _nyt_request_url(url: str) -> str:
    """Attach the encrypted Books API key only to the outgoing NYT request."""

    parsed = urlparse(url)
    if (parsed.hostname or "").casefold().rstrip(".") != "api.nytimes.com":
        return url
    api_key = private_setting("nyt_api_key").strip()
    if not api_key:
        return url
    query = [(key, value) for key, value in parse_qsl(parsed.query, keep_blank_values=True)
             if key.casefold() != "api-key"]
    query.append(("api-key", api_key))
    return parsed._replace(query=urlencode(query)).geturl()


def _clean_parsed_subjects(items):
    return [
        {**item, "genres": normalize_subjects(item.get("genres"), limit=METADATA_GENRE_LIMIT)}
        for item in items
    ]


def _has_resolvable_book_identity(item, fallback_source_url=""):
    title = _clean_text(item.get("title") or "", 500)
    if len(title) < 2:
        return False
    author = _clean_text(item.get("author") or "", 300)
    if len(author) >= 2 and not _UNKNOWN_SOURCE_AUTHOR_RE.fullmatch(author):
        return True
    isbn13, isbn10 = isbn_parts_from_source(
        [item.get("isbn13"), item.get("isbn10"), item.get("isbn")],
        item.get("source_url", fallback_source_url),
    )
    return bool(isbn13 or isbn10)


def _filter_resolvable_preview_items(items, fallback_source_url=""):
    return [
        item
        for item in items
        if _has_resolvable_book_identity(item, fallback_source_url)
    ]


def _validate_public_source_url(url: str) -> str:
    validator = (
        validate_public_url
        if validate_public_url is not _DEFAULT_VALIDATE_PUBLIC_URL
        else _security_module.validate_public_url
    )
    return validator(url)


async def _validate_public_source_url_async(url: str) -> str:
    return await asyncio.to_thread(_validate_public_source_url, url)


def _has_inline_nyt_api_key(url: str) -> bool:
    try:
        parsed = urlparse(url)
    except ValueError:
        return True
    return (parsed.hostname or "").casefold().rstrip(".") == "api.nytimes.com" and any(
        key.casefold() == "api-key"
        for key, _ in parse_qsl(parsed.query, keep_blank_values=True)
    )


def _finalize_parsed_source_items(items, parse_url: str) -> tuple[list[dict], bool]:
    cleaned = _clean_parsed_subjects(items)
    return cleaned, bool(_filter_resolvable_preview_items(cleaned, parse_url))


def _parse_initial_source_response(
    content: bytes,
    content_type: str,
    parse_url: str,
    *,
    original_url: str = "",
    check_resolvable: bool = True,
) -> tuple[list[dict], bool, str, list[dict]]:
    html_soup = None
    if parse_book_items is _DEFAULT_PARSE_BOOK_ITEMS:
        raw_items, html_soup = _parse_book_items_with_html_soup(
            content, content_type, parse_url
        )
    else:
        raw_items = parse_book_items(content, content_type, parse_url)
    items = _clean_parsed_subjects(raw_items)
    has_resolvable = (
        bool(_filter_resolvable_preview_items(items, parse_url))
        if check_resolvable and items
        else False
    )
    candidates: list[dict] = []
    if _should_discover_html_feeds(content, content_type, parse_url):
        if discover_feed_urls is not _DEFAULT_DISCOVER_FEED_URLS:
            candidates = [
                {
                    "url": candidate,
                    "title": "",
                    "is_comment": False,
                    "has_book_hint": False,
                    "order": order,
                }
                for order, candidate in enumerate(
                    discover_feed_urls(content, parse_url, original_url=original_url)
                )
            ]
        elif html_soup is not None:
            candidates = _discover_feed_candidates_from_soup(
                html_soup, parse_url, original_url=original_url
            )
        else:
            candidates = _discover_feed_candidates(
                content, parse_url, original_url=original_url
            )
    parsed_title = (
        _extract_html_document_title(html_soup)
        if html_soup is not None
        else parse_source_title(content, content_type, parse_url)
    )
    return items, has_resolvable, parsed_title, candidates


def _parse_discovered_feed_response(
    feed_content: bytes,
    feed_content_type: str,
    feed_parse_url: str,
) -> tuple[bool, list[dict], bool, str]:
    if not _is_feed_response(feed_content, feed_content_type):
        return False, [], False, ""
    feed_items = _clean_parsed_subjects(
        parse_book_items(feed_content, feed_content_type, feed_parse_url)
    )
    return (
        True,
        feed_items,
        bool(_filter_resolvable_preview_items(feed_items, feed_parse_url)),
        parse_source_title(feed_content, feed_content_type, feed_parse_url),
    )


async def _discover_best_html_feed(
    content: bytes,
    page_url: str,
    *,
    original_url: str = "",
    candidates: list[dict] | None = None,
) -> tuple[str, list[dict], str, str, str] | None:
    if candidates is None:
        candidates = _discover_feed_candidates(
            content, page_url, original_url=original_url
        )
    if not candidates:
        return None
    fetched_feeds = 0
    viable_feeds: list[tuple[tuple[bool, bool, int, bool, int], str, list[dict], str, str, str]] = []
    has_primary_match = False
    async with _shared_or_owned_source_client() as client:
        for candidate in candidates[:SOURCE_MAX_DISCOVERED_CANDIDATES]:
            if fetched_feeds >= SOURCE_MAX_DISCOVERED_FEEDS:
                break
            if candidate["is_comment"] and has_primary_match:
                continue
            candidate_url = candidate["url"]
            if _has_inline_nyt_api_key(candidate_url):
                continue
            try:
                await _validate_public_source_url_async(candidate_url)
            except ValueError:
                continue
            fetched_feeds += 1
            try:
                (
                    feed_content,
                    feed_content_type,
                    feed_final_url,
                    feed_permanent_url,
                ) = await _call_fetch_bytes(candidate_url, client=client)
            except (httpx.HTTPError, ValueError):
                continue
            if not _is_feed_response(feed_content, feed_content_type):
                continue
            feed_parse_url = _strip_url_fragment(feed_final_url) or candidate_url
            (
                is_feed,
                feed_items,
                resolvable,
                feed_title,
            ) = await _run_in_source_parse_worker(
                _parse_discovered_feed_response,
                feed_content,
                feed_content_type,
                feed_parse_url,
            )
            if not is_feed or not resolvable:
                continue
            resolvable_items = _filter_resolvable_preview_items(
                feed_items, feed_parse_url
            )
            if not resolvable_items:
                continue
            permanent_candidate = _strip_url_fragment(feed_permanent_url)
            resolved_feed_url = (
                permanent_candidate
                if permanent_candidate and not _has_inline_nyt_api_key(permanent_candidate)
                else candidate_url
            )
            score = (
                not candidate["is_comment"],
                bool(candidate["has_book_hint"]),
                len(resolvable_items),
                bool(feed_title and BOOK_FEED_HINT_RE.search(feed_title)),
                -int(candidate["order"]),
            )
            viable_feeds.append(
                (
                    score,
                    feed_content_type,
                    feed_items,
                    feed_parse_url,
                    resolved_feed_url,
                    feed_title,
                )
            )
            if not candidate["is_comment"]:
                has_primary_match = True
    if not viable_feeds:
        return None
    _, best_type, best_items, best_parse_url, best_resolved_url, best_title = max(
        viable_feeds, key=lambda entry: entry[0]
    )
    return best_type, best_items, best_parse_url, best_resolved_url, best_title


async def _fetch_and_parse_source(
    url,
    *,
    include_resolved_url=False,
    lifecycle: str = "permanent",
):
    effective_lifecycle = "one_time" if lifecycle == "one_time" else "permanent"
    if url == AUTHOR_RELEASES_URL:
        seeds = await asyncio.to_thread(load_release_scan_seeds)
        if not seeds.rated_works and not seeds.author_seeds:
            _AWAITING_WORK_IDS.set(seeds.has_unverified_rated_reads)
        else:
            _AWAITING_WORK_IDS.set(False)
        async with _shared_or_owned_source_client() as client:
            documents = await collect_author_releases(
                lambda path: _request_openlibrary_json(client, path),
                seeds.rated_works,
                author_seeds=seeds.author_seeds,
                muted_authors=seeds.muted_author_keys,
            )
        _LAST_SOURCE_PARSE_URL.set(url)
        _LAST_SOURCE_PARSE_TITLE.set(AUTHOR_RELEASES_NAME)
        items = _clean_parsed_subjects(_parse_open_library({"works": documents}, url))
        result = ("application/json", items)
        return (*result, url) if include_resolved_url else result
    request_url = _nyt_request_url(_apple_artwork_request_url(url))
    if _is_goodreads_blog_source(url):
        async with _source_client() as client:
            content, content_type, final_url, permanent_url = await _call_fetch_bytes(
                url, client=client
            )
            parse_url = _strip_url_fragment(final_url) or url
            _LAST_SOURCE_PARSE_URL.set(parse_url)
            items = await _run_in_source_parse_worker(
                parse_book_items, content, content_type, parse_url
            )
            parsed_title = await _run_in_source_parse_worker(
                parse_source_title, content, content_type, parse_url
            )
            items = await enrich_goodreads_blog_items(items, client)
            cleaned, has_resolvable = await _run_in_source_parse_worker(
                _finalize_parsed_source_items, items, parse_url
            )
            _LAST_SOURCE_PARSE_TITLE.set(parsed_title)
            resolved_url = (
                (_strip_url_fragment(permanent_url) or url)
                if has_resolvable
                else url
            )
            return (
                (content_type, cleaned, resolved_url)
                if include_resolved_url
                else (content_type, cleaned)
            )
    used_transformed_url = request_url != url
    try:
        content, content_type, final_url, permanent_url = await _call_fetch_bytes(request_url)
    except (httpx.HTTPError, ValueError):
        if request_url == url:
            raise
        used_transformed_url = False
        content, content_type, final_url, permanent_url = await _call_fetch_bytes(url)
    parse_url = url if used_transformed_url else (_strip_url_fragment(final_url) or url)
    page_url = parse_url
    can_discover_feeds = _should_discover_html_feeds(content, content_type, parse_url)

    _LAST_SOURCE_PARSE_URL.set(parse_url)
    redirected_goodreads_blog = (
        not used_transformed_url and _is_goodreads_blog_source(parse_url)
    )
    items, has_resolvable, direct_title, candidates = await _run_in_source_parse_worker(
        _parse_initial_source_response,
        content,
        content_type,
        parse_url,
        original_url=url,
        check_resolvable=not used_transformed_url and not redirected_goodreads_blog,
    )
    _LAST_SOURCE_PARSE_TITLE.set(direct_title)
    if redirected_goodreads_blog and items:
        async with _shared_or_owned_source_client() as client:
            enriched_items = await enrich_goodreads_blog_items(items, client)
        items, has_resolvable = await _run_in_source_parse_worker(
            _finalize_parsed_source_items, enriched_items, parse_url
        )
    should_try_discovered_feed = can_discover_feeds and (
        effective_lifecycle == "permanent" or not has_resolvable
    )
    if should_try_discovered_feed:
        discovered_feed = await _discover_best_html_feed(
            content, page_url, original_url=url, candidates=candidates
        )
        if discovered_feed is not None:
            (
                feed_content_type,
                feed_items,
                feed_parse_url,
                resolved_feed_url,
                feed_title,
            ) = discovered_feed
            _LAST_SOURCE_PARSE_URL.set(feed_parse_url)
            _LAST_SOURCE_PARSE_TITLE.set(feed_title)
            return (
                (feed_content_type, feed_items, resolved_feed_url)
                if include_resolved_url
                else (feed_content_type, feed_items)
            )
    resolved_url = (
        (_strip_url_fragment(permanent_url) or url)
        if (not used_transformed_url and has_resolvable)
        else url
    )
    return (content_type, items, resolved_url) if include_resolved_url else (content_type, items)

def validate_goodreads_rss_url(url: str) -> str:
    try:
        parsed = httpx.URL(url)
    except (TypeError, httpx.InvalidURL) as exc:
        raise ValueError("Use a Goodreads read-shelf RSS URL") from exc
    host = parsed.host or ""
    if (
        parsed.scheme not in {"http", "https"}
        or parsed.username
        or parsed.password
        or parsed.fragment
        or not (host == "goodreads.com" or host.endswith(".goodreads.com"))
        or not parsed.path.startswith("/review/list_rss/")
    ):
        raise ValueError("Use a Goodreads read-shelf RSS URL")
    shelves = parsed.params.get_list("shelf")
    if any(shelf and shelf.casefold() != "read" for shelf in shelves):
        raise ValueError("Use the Goodreads read shelf")
    return str(parsed.copy_set_param("shelf", "read"))


def goodreads_shelf_rss_url(read_rss_url: str, shelf: str) -> str:
    """Derive a Goodreads ``to-read`` or ``currently-reading`` RSS URL from the read-shelf URL."""
    if shelf not in {"to-read", "currently-reading"}:
        raise ValueError(f"Unsupported Goodreads shelf: {shelf}")
    validated = validate_goodreads_rss_url(read_rss_url)
    parsed = httpx.URL(validated)
    return str(parsed.copy_set_param("shelf", shelf))


DEFAULT_GOODREADS_SHELVES: tuple[str, ...] = ("to-read", "currently-reading")
GoodreadsShelfRow = tuple[str, str, str, str | None, str | None]
GoodreadsCsvShelfRow = (
    tuple[str, str, str, str, str | None, str | None]
    | tuple[str, str, str, str, str | None, str | None, str | None]
    | tuple[str, str, str, str, str | None, str | None, str | None, int, str | None]
    | tuple[
        str,
        str,
        str,
        str,
        str | None,
        str | None,
        str | None,
        int,
        str | None,
        str | None,
        str | None,
    ]
    | tuple[
        str,
        str,
        str,
        str,
        str | None,
        str | None,
        str | None,
        int,
        str | None,
        str | None,
        str | None,
        list[str],
        str | None,
    ]
    | tuple[
        str,
        str,
        str,
        str,
        str | None,
        str | None,
        str | None,
        int,
        str | None,
        str | None,
        str | None,
        list[str],
        str | None,
        str | None,
        str | None,
    ]
    | tuple[
        str,
        str,
        str,
        str,
        str | None,
        str | None,
        str | None,
        int,
        str | None,
        str | None,
        str | None,
        list[str],
        str | None,
        str | None,
        str | None,
        Sequence[Mapping[str, Any]],
    ]
)
ImportedReadRow = (
    tuple[str, str, str, float | None, str | None, str | None, str]
    | tuple[str, str, str, float | None, str | None, str | None, str, bool]
    | tuple[str, str, str, float | None, str | None, str | None, str, bool, str | None]
    | tuple[str, str, str, float | None, str | None, str | None, str, bool, str | None, str]
    | tuple[str, str, str, float | None, str | None, str | None, str, bool, str | None, str, int | None]
    | tuple[
        str,
        str,
        str,
        float | None,
        str | None,
        str | None,
        str,
        bool,
        str | None,
        str,
        int | None,
        Sequence[Mapping[str, Any]],
    ]
    | tuple[
        str,
        str,
        str,
        float | None,
        str | None,
        str | None,
        str,
        bool,
        str | None,
        str,
        int | None,
        list[str],
        Sequence[Mapping[str, Any]],
    ]
    | tuple[
        str,
        str,
        str,
        float | None,
        str | None,
        str | None,
        str,
        bool,
        str | None,
        str,
        int | None,
        list[str],
        Sequence[Mapping[str, Any]],
        int,
        str | None,
    ]
    | tuple[
        str,
        str,
        str,
        float | None,
        str | None,
        str | None,
        str,
        bool,
        str | None,
        str,
        int | None,
        list[str],
        Sequence[Mapping[str, Any]],
        int,
        str | None,
        str | None,
        str | None,
    ]
    | tuple[
        str,
        str,
        str,
        float | None,
        str | None,
        str | None,
        str,
        bool,
        str | None,
        str,
        int | None,
        list[str],
        Sequence[Mapping[str, Any]],
        int,
        str | None,
        str | None,
        str | None,
        str | None,
        str | None,
        str | None,
        str | None,
    ]
    | tuple[
        str,
        str,
        str,
        float | None,
        str | None,
        str | None,
        str,
        bool,
        str | None,
        str,
        int | None,
        list[str],
        Sequence[Mapping[str, Any]],
        int,
        str | None,
        str | None,
        str | None,
        str | None,
        str | None,
        str | None,
        str | None,
        str | None,
        list[str],
        str | None,
    ]
)
_GOODREADS_SHELF_SNAPSHOT_COLUMNS: tuple[str, ...] = (
    "shelf",
    "source",
    "title",
    "author",
    "additional_authors",
    "isbn",
    "openlibrary_work_id",
)
_PRIVATE_GOODREADS_SHELF = "private_shelf"
_UNAVAILABLE_GOODREADS_SHELF = "unavailable_shelf"
GoodreadsShelfFetchResult = list[GoodreadsShelfRow] | str | None


def _parse_goodreads_shelf_rows(shelf: str, content: bytes) -> list[GoodreadsShelfRow]:
    feed = feedparser.parse(content)
    entries = list(feed.entries[:500])
    shelf_rows: list[GoodreadsShelfRow] = []
    for idx, entry in enumerate(entries, start=1):
        if idx % 25 == 0:
            _import_worker_batch_yield()
        title = str(entry.get("title", "")).strip()[:500]
        author = str(
            entry.get("author_name") or entry.get("book_author_name") or "Unknown author"
        ).strip()[:300]
        if not title:
            continue
        isbn = _goodreads_isbn(entry.get("isbn13"), entry.get("isbn"))
        shelf_rows.append(
            (
                shelf,
                title,
                author,
                isbn,
                _read_date_value(entry.get("user_date_added")),
            )
        )
    return shelf_rows


async def _fetch_goodreads_shelf(
    read_rss_url: str,
    shelf: str,
    client: httpx.AsyncClient,
) -> GoodreadsShelfFetchResult:
    try:
        shelf_url = goodreads_shelf_rss_url(read_rss_url, shelf)
        content, _ = await fetch_bytes(shelf_url, allow_goodreads_http=True, client=client)
    except httpx.HTTPStatusError as exc:
        status_code = exc.response.status_code if exc.response is not None else 0
        if status_code in {401, 403}:
            return _PRIVATE_GOODREADS_SHELF
        if status_code in {404, 410}:
            return _UNAVAILABLE_GOODREADS_SHELF
        return None
    except (RestoreEpochError, ProfileDeletedError, ImportQueueFullError):
        raise
    except Exception:
        return None
    return await run_in_import_worker(_parse_goodreads_shelf_rows, shelf, content)


async def _fetch_goodreads_shelves(
    read_rss_url: str,
    shelves: tuple[str, ...] = DEFAULT_GOODREADS_SHELVES,
    client: httpx.AsyncClient | None = None,
) -> dict[str, GoodreadsShelfFetchResult]:
    if not shelves:
        return {}
    if client is None:
        async with _source_client() as owned_client:
            fetched = await gather_draining_on_cancel(
                *(_fetch_goodreads_shelf(read_rss_url, shelf, owned_client) for shelf in shelves)
            )
    else:
        fetched = await gather_draining_on_cancel(
            *(_fetch_goodreads_shelf(read_rss_url, shelf, client) for shelf in shelves)
        )
    return dict(zip(shelves, fetched))


def _snapshot_goodreads_shelf_items(
    con,
    *,
    sources: Iterable[str],
    shelves: Iterable[str] | None = None,
) -> list[dict]:
    """Snapshot shelf rows matching ``sources`` (and optional ``shelves``)."""
    source_values = tuple(sources)
    if not source_values:
        return []
    source_marks = ",".join("?" for _ in source_values)
    if shelves is None:
        fetched = con.execute(
            "SELECT shelf, source, title, author, additional_authors, isbn, openlibrary_work_id "
            f"FROM goodreads_shelf_items WHERE source IN ({source_marks})",
            source_values,
        ).fetchall()
    else:
        shelf_values = tuple(shelves)
        if not shelf_values:
            return []
        shelf_marks = ",".join("?" for _ in shelf_values)
        fetched = con.execute(
            "SELECT shelf, source, title, author, additional_authors, isbn, openlibrary_work_id "
            f"FROM goodreads_shelf_items WHERE source IN ({source_marks}) "
            f"AND shelf IN ({shelf_marks})",
            (*source_values, *shelf_values),
        ).fetchall()
    return [
        dict(item)
        if hasattr(item, "keys")
        else dict(zip(_GOODREADS_SHELF_SNAPSHOT_COLUMNS, item))
        for item in fetched
    ]


def _delete_goodreads_shelf_items(
    con,
    *,
    sources: Iterable[str],
    shelves: Iterable[str] | None = None,
) -> None:
    """Delete shelf rows matching ``sources`` (and optional ``shelves``)."""
    source_values = tuple(sources)
    if not source_values:
        return
    source_marks = ",".join("?" for _ in source_values)
    if shelves is None:
        con.execute(
            f"DELETE FROM goodreads_shelf_items WHERE source IN ({source_marks})",
            source_values,
        )
        return
    shelf_values = tuple(shelves)
    if not shelf_values:
        return
    shelf_marks = ",".join("?" for _ in shelf_values)
    con.execute(
        f"DELETE FROM goodreads_shelf_items WHERE source IN ({source_marks}) "
        f"AND shelf IN ({shelf_marks})",
        (*source_values, *shelf_values),
    )


def clear_goodreads_shelf_items(
    con,
    *,
    sources: Iterable[str],
    shelves: Iterable[str] | None = None,
) -> list[dict]:
    """Snapshot and delete shelf rows matching ``sources`` (and optional ``shelves``)."""
    source_values = tuple(sources)
    if not source_values:
        return []
    if shelves is None:
        shelf_values = None
    else:
        shelf_values = tuple(shelves)
        if not shelf_values:
            return []
    previous_rows = _snapshot_goodreads_shelf_items(
        con,
        sources=source_values,
        shelves=shelf_values,
    )
    _delete_goodreads_shelf_items(
        con,
        sources=source_values,
        shelves=shelf_values,
    )
    return previous_rows


def _csv_shelf_persistence_scope(
    con,
    source: str,
) -> tuple[str, tuple[str, ...]]:
    """Resolve ``(shelf_source, replacement_sources)`` for CSV shelf persistence."""
    if source == "goodreads_csv":
        return "goodreads_csv", ("goodreads_csv", "legacy")
    table_row = con.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='goodreads_shelf_items'"
    ).fetchone()
    table_sql = str(table_row[0] if table_row else "")
    lowered = table_sql.casefold()
    if table_sql and (
        f"'{source.casefold()}'" in lowered
        or not re.search(r"\bsource\s+in\s*\(", lowered)
    ):
        return source, (source,)
    return "goodreads_csv", ()


def _upsert_goodreads_shelf_items(
    con,
    shelf_rows: Iterable[GoodreadsShelfRow | GoodreadsCsvShelfRow],
    *,
    source: str,
) -> None:
    """Upsert 5-, 6-, 7-, 9-, 11-, 13-, 15-, or 16-tuple shelf rows while preserving non-empty metadata on conflict."""
    normalized_rows = []
    candidate_metadata_rows: list[dict[str, Any]] = []
    for item in shelf_rows:
        owned_val = 0
        book_format_val: str | None = None
        narrator_val: str | None = None
        translator_val: str | None = None
        original_language_val: str | None = None
        country_val: str | None = None
        moods_val: list[str] = []
        pace_val: str | None = None
        awards_val: list[dict[str, Any]] = []
        if len(item) == 5:
            shelf, title, author, isbn, added_at = item
            additional_authors = ""
            raw_work_id = ""
        elif len(item) == 6:
            shelf, title, author, additional_authors, isbn, added_at = item
            additional_authors = additional_authors or ""
            raw_work_id = ""
        elif len(item) == 7:
            shelf, title, author, additional_authors, isbn, added_at, raw_work_id = item
            additional_authors = additional_authors or ""
        elif len(item) == 9:
            (
                shelf,
                title,
                author,
                additional_authors,
                isbn,
                added_at,
                raw_work_id,
                raw_owned,
                raw_book_format,
            ) = item
            additional_authors = additional_authors or ""
            owned_val = int(bool(raw_owned))
            book_format_val = normalize_book_format(raw_book_format)
        elif len(item) == 11:
            (
                shelf,
                title,
                author,
                additional_authors,
                isbn,
                added_at,
                raw_work_id,
                raw_owned,
                raw_book_format,
                raw_narrator,
                raw_translator,
            ) = item
            additional_authors = additional_authors or ""
            owned_val = int(bool(raw_owned))
            book_format_val = normalize_book_format(raw_book_format)
            narrator_val = normalize_contributor_credit(raw_narrator)
            translator_val = normalize_contributor_credit(raw_translator)
        elif len(item) == 13:
            (
                shelf,
                title,
                author,
                additional_authors,
                isbn,
                added_at,
                raw_work_id,
                raw_owned,
                raw_book_format,
                raw_narrator,
                raw_translator,
                raw_moods,
                raw_pace,
            ) = item
            additional_authors = additional_authors or ""
            owned_val = int(bool(raw_owned))
            book_format_val = normalize_book_format(raw_book_format)
            narrator_val = normalize_contributor_credit(raw_narrator)
            translator_val = normalize_contributor_credit(raw_translator)
            moods_val = parse_stored_moods(raw_moods)
            pace_val = normalize_pace(raw_pace)
        elif len(item) == 15:
            (
                shelf,
                title,
                author,
                additional_authors,
                isbn,
                added_at,
                raw_work_id,
                raw_owned,
                raw_book_format,
                raw_narrator,
                raw_translator,
                raw_moods,
                raw_pace,
                raw_original_language,
                raw_country,
            ) = item
            additional_authors = additional_authors or ""
            owned_val = int(bool(raw_owned))
            book_format_val = normalize_book_format(raw_book_format)
            narrator_val = normalize_contributor_credit(raw_narrator)
            translator_val = normalize_contributor_credit(raw_translator)
            moods_val = parse_stored_moods(raw_moods)
            pace_val = normalize_pace(raw_pace)
            original_language_val = normalize_original_language(raw_original_language)
            country_val = normalize_country(raw_country)
        elif len(item) == 16:
            (
                shelf,
                title,
                author,
                additional_authors,
                isbn,
                added_at,
                raw_work_id,
                raw_owned,
                raw_book_format,
                raw_narrator,
                raw_translator,
                raw_moods,
                raw_pace,
                raw_original_language,
                raw_country,
                raw_awards,
            ) = item
            additional_authors = additional_authors or ""
            owned_val = int(bool(raw_owned))
            book_format_val = normalize_book_format(raw_book_format)
            narrator_val = normalize_contributor_credit(raw_narrator)
            translator_val = normalize_contributor_credit(raw_translator)
            moods_val = parse_stored_moods(raw_moods)
            pace_val = normalize_pace(raw_pace)
            original_language_val = normalize_original_language(raw_original_language)
            country_val = normalize_country(raw_country)
            if isinstance(raw_awards, Sequence) and not isinstance(
                raw_awards, (str, bytes)
            ):
                awards_val = [
                    dict(entry)
                    for entry in raw_awards
                    if isinstance(entry, Mapping) and entry.get("award_name")
                ]
        else:
            raise ValueError(
                f"Expected 5-, 6-, 7-, 9-, 11-, 13-, 15-, or 16-tuple shelf row, got {len(item)} values"
            )
        openlibrary_work_id = (
            book_openlibrary_work_id({"openlibrary_work_id": raw_work_id}) or None
        )
        normalized_rows.append(
            (
                shelf,
                source,
                title,
                author,
                additional_authors,
                isbn or None,
                openlibrary_work_id,
                added_at or None,
            )
        )
        if (
            owned_val
            or book_format_val is not None
            or narrator_val is not None
            or translator_val is not None
            or original_language_val is not None
            or country_val is not None
            or moods_val
            or pace_val is not None
            or awards_val
        ):
            candidate_metadata_rows.append(
                {
                    "title": title,
                    "author": author,
                    "additional_authors": additional_authors,
                    "isbn": isbn or None,
                    "openlibrary_work_id": openlibrary_work_id or "",
                    "owned": owned_val,
                    "book_format": book_format_val,
                    "narrator": narrator_val,
                    "translator": translator_val,
                    "original_language": original_language_val,
                    "country": country_val,
                    "moods": moods_val,
                    "pace": pace_val,
                    "awards": awards_val,
                }
            )
    if not normalized_rows:
        return
    sql = (
        "INSERT INTO goodreads_shelf_items("
        "shelf, source, title, author, additional_authors, isbn, openlibrary_work_id, added_at"
        ") VALUES(?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(source, title, author) DO UPDATE SET "
        "shelf=excluded.shelf, "
        "additional_authors=COALESCE(NULLIF(excluded.additional_authors, ''), "
        "goodreads_shelf_items.additional_authors), "
        "isbn=COALESCE(NULLIF(excluded.isbn, ''), goodreads_shelf_items.isbn), "
        "openlibrary_work_id=COALESCE(NULLIF(excluded.openlibrary_work_id, ''), "
        "goodreads_shelf_items.openlibrary_work_id), "
        "added_at=COALESCE(NULLIF(excluded.added_at, ''), goodreads_shelf_items.added_at), "
        "updated_at=CURRENT_TIMESTAMP"
    )
    for start in range(0, len(normalized_rows), IMPORT_SHELF_UPSERT_BATCH_SIZE):
        if start > 0:
            _import_worker_batch_yield()
        con.executemany(
            sql,
            normalized_rows[start : start + IMPORT_SHELF_UPSERT_BATCH_SIZE],
        )
    if candidate_metadata_rows:
        _propagate_shelf_owned_format_to_candidates(con, candidate_metadata_rows)


def _propagate_shelf_owned_format_to_candidates(
    con,
    metadata_rows: Sequence[dict[str, Any]],
) -> None:
    """Propagate imported shelf ownership and format onto matching candidates without rescoring."""
    if not metadata_rows:
        return
    quality_projection = candidate_quality_identity_projection(
        con, exclude_quarantined=True
    )
    candidates = [
        dict(row)
        for row in con.execute(
            f"SELECT c.id,c.title,c.author,c.source_url,c.isbn13,c.isbn10,c.owned,c.book_format,c.narrator,c.translator,c.original_language,c.country,c.moods,c.pace,{quality_projection} "
            "FROM candidates c "
            "LEFT JOIN candidate_quality q ON q.candidate_id=c.id "
            "WHERE c.status != 'read' "
            "ORDER BY c.id"
        ).fetchall()
    ]
    if not candidates:
        return
    shelf_index = ReadIdentityIndex.from_reads(list(metadata_rows), retain_rows=True)
    has_book_awards_table = _book_awards_table_exists(con)
    updates: list[tuple[int, str | None, str | None, str | None, str | None, str | None, str | None, str | None, int]] = []
    for candidate in candidates:
        matched = shelf_index.matching_rows(candidate)
        if not matched:
            continue
        existing_owned = int(bool(candidate.get("owned")))
        existing_format = normalize_book_format(candidate.get("book_format"))
        existing_narrator = normalize_contributor_credit(candidate.get("narrator"))
        existing_translator = normalize_contributor_credit(candidate.get("translator"))
        existing_original_language = normalize_original_language(
            candidate.get("original_language")
        )
        existing_country = normalize_country(candidate.get("country"))
        existing_moods = parse_stored_moods(candidate.get("moods"))
        existing_pace = normalize_pace(candidate.get("pace"))
        next_owned = existing_owned
        next_format = existing_format
        next_narrator = existing_narrator
        next_translator = existing_translator
        next_original_language = existing_original_language
        next_country = existing_country
        next_moods = list(existing_moods)
        next_pace = existing_pace
        incoming_awards: list[Mapping[str, Any]] = []
        for item in matched:
            if not isinstance(item, Mapping):
                continue
            if item.get("owned"):
                next_owned = 1
            if next_format is None:
                incoming_fmt = normalize_book_format(item.get("book_format"))
                if incoming_fmt is not None:
                    next_format = incoming_fmt
            if next_narrator is None:
                incoming_narr = normalize_contributor_credit(item.get("narrator"))
                if incoming_narr is not None:
                    next_narrator = incoming_narr
            if next_translator is None:
                incoming_trans = normalize_contributor_credit(item.get("translator"))
                if incoming_trans is not None:
                    next_translator = incoming_trans
            if next_original_language is None:
                incoming_lang = normalize_original_language(
                    item.get("original_language")
                )
                if incoming_lang is not None:
                    next_original_language = incoming_lang
            if next_country is None:
                incoming_country = normalize_country(item.get("country"))
                if incoming_country is not None:
                    next_country = incoming_country
            incoming_moods = parse_stored_moods(item.get("moods"))
            if incoming_moods:
                next_moods = merge_moods(next_moods, incoming_moods)
            if next_pace is None:
                incoming_pace = normalize_pace(item.get("pace"))
                if incoming_pace is not None:
                    next_pace = incoming_pace
            raw_item_awards = item.get("awards")
            if isinstance(raw_item_awards, Sequence) and not isinstance(
                raw_item_awards, (str, bytes)
            ):
                for award_entry in raw_item_awards:
                    if isinstance(award_entry, Mapping) and award_entry.get(
                        "award_name"
                    ):
                        incoming_awards.append(award_entry)
        if has_book_awards_table and incoming_awards:
            candidate_id = int(candidate["id"])
            for award_item in incoming_awards:
                try:
                    create_book_award(
                        con,
                        candidate_id=candidate_id,
                        award_name=str(award_item["award_name"]),
                        award_year=award_item.get("award_year"),
                        honor_level=str(award_item.get("honor_level") or "honor"),
                        category=str(award_item.get("category") or ""),
                    )
                except ValueError:
                    continue
        if (
            next_owned != existing_owned
            or next_format != existing_format
            or next_narrator != existing_narrator
            or next_translator != existing_translator
            or next_original_language != existing_original_language
            or next_country != existing_country
            or next_moods != existing_moods
            or next_pace != existing_pace
        ):
            updates.append(
                (
                    next_owned,
                    next_format,
                    next_narrator,
                    next_translator,
                    next_original_language,
                    next_country,
                    serialize_moods_for_storage(next_moods),
                    next_pace,
                    int(candidate["id"]),
                )
            )
    if updates:
        con.executemany(
            "UPDATE candidates SET owned=?, book_format=?, narrator=?, translator=?, original_language=?, country=?, moods=?, pace=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
            updates,
        )


def _read_promotion_shelf_sources(source: str) -> tuple[str, ...]:
    """Return tracker scopes whose shelf rows a completed read may promote."""
    if source in {"goodreads_csv", "goodreads_rss", "legacy"}:
        return ("goodreads_csv", "goodreads_rss", "legacy")
    return (source,) if source else ()


def _upsert_imported_reads(
    con,
    read_rows: Iterable[ImportedReadRow],
    *,
    extra_read_identity_rows: Iterable[dict] = (),
    extra_shelf_delete_keys: Iterable[tuple[str, str]] = (),
    extra_shelf_delete_sources: Iterable[str] = (),
    conflict_mode: str = "merge",
    row_meta: Sequence[Mapping[str, Any]] | None = None,
) -> None:
    """Reconcile imported reads against variants, delete promoted tracker shelves, and update shortlist."""

    normalized_rows: list[tuple] = []
    for raw_item in read_rows:
        if len(raw_item) in {22, 23, 24, 30, 31, 33}:
            (
                title,
                author,
                additional_authors,
                rating,
                read_at,
                isbn,
                source,
                allow_isbn_update,
                openlibrary_work_id,
                review,
                page_count,
                tags,
                completions,
                owned,
                book_format,
                narrator,
                translator,
                shelf_location,
                acquisition_source,
                acquired_at,
                purchase_price,
                *optional_metadata,
            ) = raw_item
            recommended_by = None
            moods = None
            pace = None
            copy_condition = None
            inventory_status = None
            last_verified_at = None
            awards = ()
            original_language = None
            country = None
            copies = ()
            publisher = None
            imprint = None
            if len(raw_item) == 22:
                recommended_by = optional_metadata[0]
            elif len(raw_item) == 23:
                moods, pace = optional_metadata
            elif len(raw_item) == 24:
                recommended_by, moods, pace = optional_metadata
            elif len(raw_item) == 30:
                (
                    recommended_by,
                    moods,
                    pace,
                    copy_condition,
                    inventory_status,
                    last_verified_at,
                    awards,
                    original_language,
                    country,
                ) = optional_metadata
            elif len(raw_item) == 31:
                (
                    recommended_by,
                    moods,
                    pace,
                    copy_condition,
                    inventory_status,
                    last_verified_at,
                    awards,
                    original_language,
                    country,
                    copies,
                ) = optional_metadata
            else:
                (
                    recommended_by,
                    moods,
                    pace,
                    copy_condition,
                    inventory_status,
                    last_verified_at,
                    awards,
                    original_language,
                    country,
                    copies,
                    publisher,
                    imprint,
                ) = optional_metadata
            normalized_rows.append(
                (
                    title,
                    author,
                    additional_authors or "",
                    rating,
                    read_at or None,
                    isbn or None,
                    source,
                    bool(allow_isbn_update),
                    book_openlibrary_work_id({"openlibrary_work_id": openlibrary_work_id}),
                    normalize_read_review(review, truncate=True),
                    parse_page_count(page_count),
                    parse_stored_personal_tags(tags),
                    tuple(completions or ()),
                    int(bool(owned)),
                    normalize_book_format(book_format),
                    normalize_contributor_credit(narrator),
                    normalize_contributor_credit(translator),
                    normalize_shelf_location(shelf_location),
                    normalize_acquisition_source(acquisition_source),
                    normalize_acquired_at(acquired_at),
                    normalize_purchase_price(purchase_price),
                    normalize_recommended_by(recommended_by),
                    parse_stored_moods(moods),
                    normalize_pace(pace),
                    normalize_copy_condition(copy_condition),
                    normalize_inventory_status(inventory_status),
                    normalize_last_verified_at(last_verified_at),
                    tuple(awards or ()),
                    normalize_original_language(original_language),
                    normalize_country(country),
                    tuple(copies or ()),
                    normalize_publisher(publisher),
                    normalize_imprint(imprint),
                )
            )
        elif len(raw_item) == 21:
            (
                title,
                author,
                additional_authors,
                rating,
                read_at,
                isbn,
                source,
                allow_isbn_update,
                openlibrary_work_id,
                review,
                page_count,
                tags,
                completions,
                owned,
                book_format,
                narrator,
                translator,
                shelf_location,
                acquisition_source,
                acquired_at,
                purchase_price,
            ) = raw_item
            normalized_rows.append(
                (
                    title,
                    author,
                    additional_authors or "",
                    rating,
                    read_at or None,
                    isbn or None,
                    source,
                    bool(allow_isbn_update),
                    book_openlibrary_work_id({"openlibrary_work_id": openlibrary_work_id}),
                    normalize_read_review(review, truncate=True),
                    parse_page_count(page_count),
                    parse_stored_personal_tags(tags),
                    tuple(completions or ()),
                    int(bool(owned)),
                    normalize_book_format(book_format),
                    normalize_contributor_credit(narrator),
                    normalize_contributor_credit(translator),
                    normalize_shelf_location(shelf_location),
                    normalize_acquisition_source(acquisition_source),
                    normalize_acquired_at(acquired_at),
                    normalize_purchase_price(purchase_price),
                )
            )
        elif len(raw_item) == 17:
            (
                title,
                author,
                additional_authors,
                rating,
                read_at,
                isbn,
                source,
                allow_isbn_update,
                openlibrary_work_id,
                review,
                page_count,
                tags,
                completions,
                owned,
                book_format,
                narrator,
                translator,
            ) = raw_item
            normalized_rows.append(
                (
                    title,
                    author,
                    additional_authors or "",
                    rating,
                    read_at or None,
                    isbn or None,
                    source,
                    bool(allow_isbn_update),
                    book_openlibrary_work_id({"openlibrary_work_id": openlibrary_work_id}),
                    normalize_read_review(review, truncate=True),
                    parse_page_count(page_count),
                    parse_stored_personal_tags(tags),
                    tuple(completions or ()),
                    int(bool(owned)),
                    normalize_book_format(book_format),
                    normalize_contributor_credit(narrator),
                    normalize_contributor_credit(translator),
                )
            )
        elif len(raw_item) == 15:
            (
                title,
                author,
                additional_authors,
                rating,
                read_at,
                isbn,
                source,
                allow_isbn_update,
                openlibrary_work_id,
                review,
                page_count,
                tags,
                completions,
                owned,
                book_format,
            ) = raw_item
            normalized_rows.append(
                (
                    title,
                    author,
                    additional_authors or "",
                    rating,
                    read_at or None,
                    isbn or None,
                    source,
                    bool(allow_isbn_update),
                    book_openlibrary_work_id({"openlibrary_work_id": openlibrary_work_id}),
                    normalize_read_review(review, truncate=True),
                    parse_page_count(page_count),
                    parse_stored_personal_tags(tags),
                    tuple(completions or ()),
                    int(bool(owned)),
                    normalize_book_format(book_format),
                )
            )
        elif len(raw_item) == 13:
            (
                title,
                author,
                additional_authors,
                rating,
                read_at,
                isbn,
                source,
                allow_isbn_update,
                openlibrary_work_id,
                review,
                page_count,
                tags,
                completions,
            ) = raw_item
            normalized_rows.append(
                (
                    title,
                    author,
                    additional_authors or "",
                    rating,
                    read_at or None,
                    isbn or None,
                    source,
                    bool(allow_isbn_update),
                    book_openlibrary_work_id({"openlibrary_work_id": openlibrary_work_id}),
                    normalize_read_review(review, truncate=True),
                    parse_page_count(page_count),
                    parse_stored_personal_tags(tags),
                    tuple(completions or ()),
                )
            )
        elif len(raw_item) == 12:
            (
                title,
                author,
                additional_authors,
                rating,
                read_at,
                isbn,
                source,
                allow_isbn_update,
                openlibrary_work_id,
                review,
                page_count,
                tags,
            ) = raw_item
            normalized_rows.append(
                (
                    title,
                    author,
                    additional_authors or "",
                    rating,
                    read_at or None,
                    isbn or None,
                    source,
                    bool(allow_isbn_update),
                    book_openlibrary_work_id({"openlibrary_work_id": openlibrary_work_id}),
                    normalize_read_review(review, truncate=True),
                    parse_page_count(page_count),
                    parse_stored_personal_tags(tags),
                )
            )
        elif len(raw_item) == 11:
            (
                title,
                author,
                additional_authors,
                rating,
                read_at,
                isbn,
                source,
                allow_isbn_update,
                openlibrary_work_id,
                review,
                page_count,
            ) = raw_item
            normalized_rows.append(
                (
                    title,
                    author,
                    additional_authors or "",
                    rating,
                    read_at or None,
                    isbn or None,
                    source,
                    bool(allow_isbn_update),
                    book_openlibrary_work_id({"openlibrary_work_id": openlibrary_work_id}),
                    normalize_read_review(review, truncate=True),
                    parse_page_count(page_count),
                )
            )
        elif len(raw_item) == 10:
            (
                title,
                author,
                additional_authors,
                rating,
                read_at,
                isbn,
                source,
                allow_isbn_update,
                openlibrary_work_id,
                review,
            ) = raw_item
            normalized_rows.append(
                (
                    title,
                    author,
                    additional_authors or "",
                    rating,
                    read_at or None,
                    isbn or None,
                    source,
                    bool(allow_isbn_update),
                    book_openlibrary_work_id({"openlibrary_work_id": openlibrary_work_id}),
                    normalize_read_review(review, truncate=True),
                )
            )
        elif len(raw_item) == 9:
            (
                title,
                author,
                additional_authors,
                rating,
                read_at,
                isbn,
                source,
                allow_isbn_update,
                openlibrary_work_id,
            ) = raw_item
            normalized_rows.append(
                (
                    title,
                    author,
                    additional_authors or "",
                    rating,
                    read_at or None,
                    isbn or None,
                    source,
                    bool(allow_isbn_update),
                    book_openlibrary_work_id({"openlibrary_work_id": openlibrary_work_id}),
                )
            )
        elif len(raw_item) == 8:
            (
                title,
                author,
                additional_authors,
                rating,
                read_at,
                isbn,
                source,
                allow_isbn_update,
            ) = raw_item
            normalized_rows.append(
                (
                    title,
                    author,
                    additional_authors or "",
                    rating,
                    read_at or None,
                    isbn or None,
                    source,
                    bool(allow_isbn_update),
                )
            )
        else:
            title, author, additional_authors, rating, read_at, isbn, source = raw_item
            normalized_rows.append(
                (
                    title,
                    author,
                    additional_authors or "",
                    rating,
                    read_at or None,
                    isbn or None,
                    source,
                )
            )

    shelf_delete_keys_by_sources: dict[tuple[str, ...], list[tuple[str, str]]] = {}
    shelf_delete_seen_by_sources: dict[tuple[str, ...], set[tuple[str, str]]] = {}
    identity_rows_by_sources: dict[tuple[str, ...], list[dict]] = {}

    def _normalize_scope(sources: Iterable[str]) -> tuple[str, ...]:
        return tuple(dict.fromkeys(str(source) for source in sources if source))

    def add_shelf_delete_key(sources: Iterable[str], key: tuple[str, str]) -> None:
        source_scope = _normalize_scope(sources)
        if not source_scope:
            return
        seen = shelf_delete_seen_by_sources.setdefault(source_scope, set())
        if key not in seen:
            seen.add(key)
            shelf_delete_keys_by_sources.setdefault(source_scope, []).append(key)

    def add_identity_row(sources: Iterable[str], row_dict: dict) -> None:
        source_scope = _normalize_scope(sources)
        if not source_scope:
            return
        identity_rows_by_sources.setdefault(source_scope, []).append(row_dict)

    reconciler = ExistingReadReconciler(con) if normalized_rows else None
    idx = 0
    total_rows = len(normalized_rows)
    while idx < total_rows:
        assert reconciler is not None
        if idx > 0:
            _import_worker_batch_yield()
        scope = _read_promotion_shelf_sources(normalized_rows[idx][6])
        end = min(idx + IMPORT_READ_UPSERT_BATCH_SIZE, total_rows)
        batch: list[tuple] = []
        batch_meta: list[Mapping[str, Any]] = []
        while idx < end and _read_promotion_shelf_sources(normalized_rows[idx][6]) == scope:
            item = normalized_rows[idx]
            batch.append(item)
            if row_meta is not None and idx < len(row_meta):
                batch_meta.append(row_meta[idx])
            idx += 1
        prev_touched_len = len(reconciler._touched_items)
        if conflict_mode == "merge" and row_meta is None:
            batch_shelf_delete_keys = reconciler.upsert_import_batch(batch)
        else:
            batch_shelf_delete_keys = reconciler.upsert_import_batch(
                batch,
                conflict_mode=conflict_mode,
                row_meta=batch_meta if row_meta is not None else None,
            )
        for shelf_delete_key in batch_shelf_delete_keys:
            add_shelf_delete_key(scope, shelf_delete_key)
        for touched_incoming in reconciler._touched_items[prev_touched_len:]:
            add_identity_row(
                scope,
                {
                    "title": touched_incoming["title"],
                    "author": touched_incoming["author"],
                    "additional_authors": touched_incoming["additional_authors"],
                    "isbn": touched_incoming["isbn"],
                    "openlibrary_work_id": touched_incoming.get("openlibrary_work_id") or "",
                },
            )

    extra_sources = tuple(extra_shelf_delete_sources)
    for key in extra_shelf_delete_keys:
        add_shelf_delete_key(extra_sources, (str(key[0]), str(key[1])))
        add_identity_row(extra_sources, {"title": str(key[0]), "author": str(key[1])})
    for raw_entry in extra_read_identity_rows:
        entry_sources = (
            _read_promotion_shelf_sources(str(raw_entry.get("source") or ""))
            or extra_sources
        )
        add_identity_row(entry_sources, dict(raw_entry))

    all_scopes = tuple(
        dict.fromkeys((*shelf_delete_keys_by_sources.keys(), *identity_rows_by_sources.keys()))
    )
    persisted_by_exact: dict[tuple[str, str], dict] = {}
    if reconciler is not None and all_scopes:
        for enriched in reconciler.items:
            persisted_by_exact[(str(enriched["title"]), str(enriched["author"]))] = enriched

    for sources in all_scopes:
        # Shelf-to-read promotion intentionally preserves prior scoring batches
        # and serving runs so `attribute_read_outcomes()` can link this completed
        # read to preceding impressions while the book remains in `reads`.
        shelf_delete_keys = shelf_delete_keys_by_sources.get(sources, ())
        if shelf_delete_keys:
            delete_matching_goodreads_shelf_items_in_connection(
                con,
                [{"title": title, "author": author} for title, author in shelf_delete_keys],
                sources=sources,
            )
        scope_identity_rows = list(identity_rows_by_sources.get(sources, ()))
        for title, author in shelf_delete_keys:
            enriched = persisted_by_exact.get((title, author))
            if enriched is not None:
                scope_identity_rows.append(enriched)
        if not scope_identity_rows:
            continue
        source_marks = ",".join("?" for _ in sources)
        remaining_shelves = con.execute(
            "SELECT id, title, author, additional_authors, isbn, openlibrary_work_id "
            f"FROM goodreads_shelf_items WHERE source IN ({source_marks})",
            sources,
        ).fetchall()
        if not remaining_shelves:
            continue
        unique_identity_rows: list[dict] = []
        seen_identity_tuples: set[tuple[str, str, str, str, str, str]] = set()
        for id_row in scope_identity_rows:
            id_sig = (
                str(id_row.get("title") or ""),
                str(id_row.get("author") or ""),
                str(id_row.get("additional_authors") or ""),
                str(id_row.get("isbn") or ""),
                str(id_row.get("openlibrary_work_id") or ""),
                str(id_row.get("read_metadata_work_id") or ""),
            )
            if id_sig not in seen_identity_tuples:
                seen_identity_tuples.add(id_sig)
                unique_identity_rows.append(id_row)
        completed_lookup = AsymmetricIdentityLookup.from_rows(unique_identity_rows)
        matched_ids = [
            (int(srow["id"]),)
            for srow in remaining_shelves
            if completed_lookup.matches(srow)
        ]
        if matched_ids:
            con.executemany(
                "DELETE FROM goodreads_shelf_items WHERE id=?",
                matched_ids,
            )
    if reconciler is not None:
        reconciler.reconcile_shortlist()


def _persist_imported_history(
    batches: Iterable[tuple] = (),
    *,
    read_count: int,
    csv_source: str | None = None,
    shelf_source: str | None = None,
    replace_shelves: bool = False,
    clear_shelf_sources: Iterable[str] | None = None,
    clear_shelves: Iterable[str] | None = None,
    parsed_reads: dict[tuple[str, ...], dict] | None = None,
    raw_read_keys: Iterable[tuple[str, str]] = (),
    loan_operations: Sequence[dict[str, Any]] = (),
    bookward_json_data: Mapping[str, Any] | None = None,
    connection=None,
    before_commit: Callable[[object], None] | None = None,
    conflict_mode: str = "merge",
) -> dict[str, int]:
    """Persist ordered shelf/read import batches and attribute read outcomes atomically."""
    batch_items = []
    for batch in batches:
        if len(batch) == 2:
            kind, values = batch
            batch_items.append((kind, list(values) if kind == "read" else values))
        elif len(batch) == 3 and batch[0] == "shelf":
            batch_items.append((batch[0], batch[1], batch[2]))
        else:
            raise ValueError(f"Unsupported import batch: {batch!r}")
    raw_read_keys = list(raw_read_keys)
    promotion_sources: set[str] = set()
    if csv_source is not None and (parsed_reads or raw_read_keys):
        promotion_sources.update(_read_promotion_shelf_sources(csv_source))
    elif shelf_source is not None and (parsed_reads or raw_read_keys):
        promotion_sources.update(_read_promotion_shelf_sources(shelf_source))
    for batch in batch_items:
        if batch[0] != "read":
            continue
        values = batch[1] if len(batch) == 2 else batch[2]
        for batch_row in values:
            if len(batch_row) >= 7:
                promotion_sources.update(_read_promotion_shelf_sources(str(batch_row[6] or "")))

    context = nullcontext(connection) if connection is not None else transaction()
    with context as con, _cooperative_import_connection(con):
        # Importing a history is also the point at which naturally supplied
        # ratings can become outcomes for recommendations shown earlier. Import
        # lazily to keep the ingestion module independent of the telemetry
        # module during application startup.
        from .learning import attribute_read_outcomes

        has_shelf_rows = any(
            batch[0] == "shelf" and bool(batch[1] if len(batch) == 2 else batch[2])
            for batch in batch_items
        )
        adds_loans = any(op.get("action") == "upsert" for op in loan_operations)
        has_bookward_collections = bool(
            bookward_json_data
            and any(bookward_json_data.get(k) for k in bookward_json_data)
        )
        if read_count > 0 or has_shelf_rows or adds_loans or has_bookward_collections:
            purge_demo_reads(con)
        scoped_source: str | None = None
        scoped_clear_sources: tuple[str, ...] = ()
        if csv_source is not None and (
            shelf_source is None or (replace_shelves and clear_shelf_sources is None)
        ):
            scoped_source, scoped_clear_sources = _csv_shelf_persistence_scope(
                con, csv_source
            )
        resolved_shelf_source = (
            shelf_source
            if shelf_source is not None
            else (scoped_source if scoped_source is not None else "goodreads_csv")
        )
        if clear_shelf_sources is not None:
            resolved_clear_sources = tuple(clear_shelf_sources)
        elif replace_shelves:
            resolved_clear_sources = (
                scoped_clear_sources
                if csv_source is not None
                else (resolved_shelf_source,)
            )
        else:
            resolved_clear_sources = ()
        previous_shelf_rows = (
            _snapshot_goodreads_shelf_items(
                con,
                sources=tuple(sorted(promotion_sources)),
            )
            if promotion_sources
            else []
        )
        if resolved_clear_sources:
            uncovered_clear_sources = tuple(
                source
                for source in resolved_clear_sources
                if source not in promotion_sources
            )
            if uncovered_clear_sources:
                previous_shelf_rows.extend(
                    _snapshot_goodreads_shelf_items(
                        con,
                        sources=uncovered_clear_sources,
                        shelves=clear_shelves,
                    )
                )
            _delete_goodreads_shelf_items(
                con,
                sources=resolved_clear_sources,
                shelves=clear_shelves,
            )
        for batch in batch_items:
            if len(batch) == 2:
                kind, values = batch
                batch_shelf_source = resolved_shelf_source
            elif len(batch) == 3 and batch[0] == "shelf":
                kind, batch_shelf_source, values = batch
            else:
                raise ValueError(f"Unsupported import batch: {batch!r}")
            if kind == "shelf":
                _upsert_goodreads_shelf_items(
                    con,
                    values,
                    source=batch_shelf_source,
                )
            elif kind == "read":
                _upsert_imported_reads(con, values)
            else:
                raise ValueError(f"Unsupported import batch kind: {kind}")
        if parsed_reads or raw_read_keys:
            parsed_read_entries = list((parsed_reads or {}).values())
            _upsert_imported_reads(
                con,
                [
                    (
                        entry["title"],
                        entry["author"],
                        entry["additional_authors"],
                        entry["rating"],
                        entry["read_at"],
                        entry["isbn"],
                        entry["source"],
                        bool(entry.get("allow_isbn_update")),
                        entry.get("openlibrary_work_id") or "",
                        entry.get("review") or "",
                        entry.get("page_count"),
                        entry.get("tags") or [],
                        tuple(entry.get("completions") or ()),
                        int(bool(entry.get("owned"))),
                        normalize_book_format(entry.get("book_format")),
                        normalize_contributor_credit(entry.get("narrator")),
                        normalize_contributor_credit(entry.get("translator")),
                        normalize_shelf_location(entry.get("shelf_location")),
                        normalize_acquisition_source(entry.get("acquisition_source")),
                        normalize_acquired_at(entry.get("acquired_at")),
                        normalize_purchase_price(entry.get("purchase_price")),
                        normalize_recommended_by(entry.get("recommended_by")),
                        parse_stored_moods(entry.get("moods")),
                        normalize_pace(entry.get("pace")),
                        normalize_copy_condition(entry.get("copy_condition")),
                        normalize_inventory_status(entry.get("inventory_status")),
                        normalize_last_verified_at(entry.get("last_verified_at")),
                        tuple(entry.get("awards") or ()),
                        normalize_original_language(entry.get("original_language")),
                        normalize_country(entry.get("country")),
                        tuple(entry.get("copies") or ()),
                        normalize_publisher(entry.get("publisher")),
                        normalize_imprint(entry.get("imprint")),
                    )
                    for entry in parsed_read_entries
                ],
                extra_read_identity_rows=parsed_read_entries,
                extra_shelf_delete_keys=raw_read_keys,
                extra_shelf_delete_sources=_read_promotion_shelf_sources(
                    csv_source or shelf_source or resolved_shelf_source
                ),
                conflict_mode=conflict_mode,
                row_meta=parsed_read_entries,
            )
        _import_worker_batch_yield()
        purge_deleted_shelf_evidence(
            con,
            previous_shelf_rows,
            extra_read_rows=list(parsed_reads.values()) if parsed_reads else (),
        )
        _import_worker_batch_yield()
        attribute_read_outcomes(con)
        if loan_operations:
            _import_worker_batch_yield()
            persist_imported_book_loans(con, loan_operations)
        if bookward_json_data:
            from .bookward_json_import import persist_bookward_json_collections

            _import_worker_batch_yield()
            persist_bookward_json_collections(
                con,
                bookward_json_data,
                conflict_mode=conflict_mode,
                batch_yield=_import_worker_batch_yield,
            )
        from .quality import reconcile_hidden_candidates

        _import_worker_batch_yield()
        reconcile_hidden_candidates(con)
        synced_shelves = {shelf: 0 for shelf in GOODREADS_SHELF_NAMES}
        shelf_sources = tuple(
            dict.fromkeys(
                resolved_shelf_source if len(batch) == 2 else str(batch[1])
                for batch in batch_items
                if batch[0] == "shelf" and (batch[1] if len(batch) == 2 else batch[2])
            )
        )
        if shelf_sources:
            marks = ",".join("?" for _ in shelf_sources)
            for srow in con.execute(
                "SELECT shelf, COUNT(*) AS total FROM goodreads_shelf_items "
                f"WHERE source IN ({marks}) GROUP BY shelf",
                shelf_sources,
            ).fetchall():
                shelf_name = str(srow["shelf"])
                if shelf_name in synced_shelves:
                    synced_shelves[shelf_name] = int(srow["total"])
        if before_commit is not None:
            before_commit(con)
        return synced_shelves


def purge_deleted_shelf_evidence(
    con,
    previous_rows: list[dict],
    *,
    extra_read_rows: Iterable[dict] = (),
) -> dict[str, int] | None:
    """Reconcile removed shelf rows against hidden candidates and provider-scoped shelf evidence.

    Handles:
    - Unhiding candidates previously suppressed by `currently-reading` / `did-not-finish`
      when no longer on any suppressed shelf or in `reads` (unless guarded by active
      `reject` / `maybe_later` feedback or events).
    - Retaining shelf evidence when an item moves across shelves within the same
      provider (`to-read` <-> `currently-reading` / `did-not-finish`) or remains on
      another source of the same provider (`goodreads_rss` vs `goodreads_csv`).
    - Provider-scoped shelf removal when an item is deleted from one provider's
      shelves (e.g. StoryGraph) while still present on another provider's shelves
      (e.g. Goodreads): purges only the removed provider's and combined archives
      while preserving the remaining provider's archives.
    - Full unscoped shelf removal when an item is removed from all shelves and is
      not promoted into `reads`.
    """
    if not previous_rows:
        return None
    from .shelf_evidence_index import shelf_provider_for_source

    shelf_cols = {
        str(col[1])
        for col in con.execute("PRAGMA table_info(goodreads_shelf_items)").fetchall()
    }
    source_expr = "source" if "source" in shelf_cols else "'' AS source"
    add_authors_expr = (
        "additional_authors"
        if "additional_authors" in shelf_cols
        else "'' AS additional_authors"
    )
    shelf_ol_expr = (
        "openlibrary_work_id"
        if "openlibrary_work_id" in shelf_cols
        else "'' AS openlibrary_work_id"
    )
    remaining_rows = [
        dict(row)
        for row in con.execute(
            f"SELECT shelf, {source_expr}, title, author, "
            f"{add_authors_expr}, isbn, {shelf_ol_expr} "
            "FROM goodreads_shelf_items"
        ).fetchall()
    ]
    normalized_previous_rows = [
        row if isinstance(row, dict) else dict(row) for row in previous_rows
    ]
    remaining_suppressed_lookup = AsymmetricIdentityLookup.from_rows(
        row
        for row in remaining_rows
        if row.get("shelf") in {"currently-reading", "did-not-finish"}
    )
    previous_suppressed_candidates = [
        row
        for row in normalized_previous_rows
        if row.get("shelf") in {"currently-reading", "did-not-finish"}
        and not remaining_suppressed_lookup.matches(row)
    ]

    remaining_all_lookup = AsymmetricIdentityLookup.from_rows(remaining_rows)
    all_rows_by_provider: dict[str, list[dict]] = {}
    for rrow in remaining_rows:
        rprov = shelf_provider_for_source(
            rrow.get("shelf_provider") or rrow.get("source")
        )
        if rprov is not None:
            all_rows_by_provider.setdefault(rprov, []).append(rrow)
    remaining_provider_all_lookups = {
        rprov: AsymmetricIdentityLookup.from_rows(prows)
        for rprov, prows in all_rows_by_provider.items()
    }

    stale_rows: list[dict] = []
    for prev_row in normalized_previous_rows:
        prov = shelf_provider_for_source(
            prev_row.get("shelf_provider") or prev_row.get("source")
        )
        if prov is not None:
            prov_all_lookup = remaining_provider_all_lookups.get(prov)
            if prov_all_lookup and prov_all_lookup.matches(prev_row):
                continue
            candidate_row = dict(prev_row)
            if remaining_all_lookup and remaining_all_lookup.matches(prev_row):
                candidate_row["shelf_provider"] = prov
            else:
                candidate_row.pop("source", None)
                candidate_row.pop("shelf_provider", None)
            stale_rows.append(candidate_row)
        else:
            if remaining_all_lookup and remaining_all_lookup.matches(prev_row):
                continue
            stale_rows.append(dict(prev_row))

    if not previous_suppressed_candidates and not stale_rows:
        return None
    raw_reads = [
        dict(row)
        for row in con.execute(
            "SELECT id, title, author, additional_authors, isbn, openlibrary_work_id FROM reads"
        ).fetchall()
    ]
    has_read_meta = (
        con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='read_metadata'"
        ).fetchone()
        is not None
    )
    read_metadata_rows = (
        [
            dict(row)
            for row in con.execute(
                "SELECT read_id, verified_work_id, identity_provider, "
                "identity_provider_id, identity_hash "
                "FROM read_metadata WHERE verified_work_id != ''"
            ).fetchall()
        ]
        if has_read_meta
        else []
    )
    read_lookup = AsymmetricIdentityLookup.from_rows(
        [
            *read_identity_rows_with_current_verified_work_ids(
                raw_reads, read_metadata_rows
            ),
            *(dict(row) for row in extra_read_rows),
        ]
    )
    should_rescore = False
    available_quality_cols = {
        str(col[1])
        for col in con.execute("PRAGMA table_info(candidate_quality)").fetchall()
    }
    ol_expr = (
        "q.openlibrary_work_id"
        if "openlibrary_work_id" in available_quality_cols
        else "''"
    )
    provider_id_expr = (
        "q.provider_id" if "provider_id" in available_quality_cols else "''"
    )
    verified_expr = (
        "COALESCE(q.isbn_verified, 0)"
        if "isbn_verified" in available_quality_cols
        else "0"
    )
    version_expr = (
        "q.audit_version" if "audit_version" in available_quality_cols else "''"
    )
    cleared_suppressed_rows = [
        row for row in previous_suppressed_candidates if not read_lookup.matches(row)
    ]
    if cleared_suppressed_rows:
        from .quality import (
            DYNAMIC_OVERLAP_FLAGS,
            _parse_flags_list,
            _projected_verified_identity_row,
            active_decision_identity_lookup,
            intrinsic_local_rejection_flags,
            is_intrinsically_rejected_candidate,
        )

        cleared_suppressed_lookup = AsymmetricIdentityLookup.from_rows(
            cleared_suppressed_rows
        )
        flags_expr = (
            "q.flags_json" if "flags_json" in available_quality_cols else "'[]'"
        )
        hidden_candidates = [
            dict(crow)
            for crow in con.execute(
                f"SELECT c.id, c.title, c.author, c.source_url, c.isbn13, c.isbn10, c.genres, "
                f"{ol_expr} AS quality_openlibrary_work_id, "
                "q.work_id AS quality_work_id, q.provider AS quality_provider, "
                f"{provider_id_expr} AS quality_provider_id, "
                "q.isbn13 AS quality_isbn13, q.isbn10 AS quality_isbn10, "
                f"{verified_expr} AS quality_isbn_verified, "
                "q.quality_status AS quality_status, "
                f"{flags_expr} AS quality_flags_json, "
                f"{version_expr} AS quality_audit_version "
                "FROM candidates c LEFT JOIN candidate_quality q ON q.candidate_id=c.id "
                "WHERE c.status='hidden'"
            ).fetchall()
        ]
        dismissed_lookup = active_decision_identity_lookup(con)
        unhide_ids: list[int] = []
        rejected_updates: list[tuple[int, str]] = []
        for cdict in hidden_candidates:
            projected_cdict = _projected_verified_identity_row(cdict)
            if not cleared_suppressed_lookup.matches(projected_cdict):
                continue
            cid = int(cdict["id"])
            if is_intrinsically_rejected_candidate(cdict, check_local_defects=True):
                local_reject = intrinsic_local_rejection_flags(cdict)
                merged_reject = [
                    flag
                    for flag in _parse_flags_list(cdict.get("quality_flags_json"))
                    if flag not in DYNAMIC_OVERLAP_FLAGS
                ]
                for flag in local_reject:
                    if flag not in merged_reject:
                        merged_reject.append(flag)
                rejected_updates.append(
                    (cid, json.dumps(merged_reject, separators=(",", ":")))
                )
                continue
            if dismissed_lookup.matches(projected_cdict):
                continue
            unhide_ids.append(cid)
        if rejected_updates:
            con.executemany(
                "UPDATE candidates SET status='rejected', score=0, explanation='[]', "
                "score_batch_id=NULL, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                [(cid,) for cid, _ in rejected_updates],
            )
            con.executemany(
                "INSERT INTO candidate_quality("
                "candidate_id, quality_status, quality_score, flags_json, updated_at"
                ") VALUES(?, 'rejected', 0, ?, CURRENT_TIMESTAMP) "
                "ON CONFLICT(candidate_id) DO UPDATE SET "
                "quality_status='rejected', quality_score=0, "
                "flags_json=excluded.flags_json, updated_at=CURRENT_TIMESTAMP",
                rejected_updates,
            )
        if unhide_ids:
            marks = ",".join("?" for _ in unhide_ids)
            updated_hidden = con.execute(
                f"""
                UPDATE candidates
                SET status='new', score=0, explanation='[]', score_batch_id=NULL, updated_at=CURRENT_TIMESTAMP
                WHERE id IN ({marks})
                  AND status='hidden'
                  AND NOT EXISTS (
                      SELECT 1 FROM feedback f
                      WHERE f.candidate_id = candidates.id
                        AND f.undone_at IS NULL
                        AND f.action IN ('reject', 'maybe_later', 'dnf')
                        AND f.id = (
                            SELECT MAX(f2.id) FROM feedback f2
                            WHERE f2.candidate_id = candidates.id
                              AND f2.undone_at IS NULL
                        )
                  )
                  AND NOT EXISTS (
                      SELECT 1 FROM recommendation_events e
                      WHERE e.candidate_id = candidates.id
                        AND e.event_type IN ('reject', 'maybe_later', 'dnf')
                        AND e.id = (
                            SELECT MAX(e2.id) FROM recommendation_events e2
                            WHERE e2.candidate_id = candidates.id
                        )
                  )
                """,
                unhide_ids,
            ).rowcount
            if updated_hidden > 0:
                should_rescore = True
    if not stale_rows:
        if should_rescore:
            from .decision_evidence import _schedule_rescore_if_needed

            _schedule_rescore_if_needed(con)
        return None
    # Intentional: books promoted from shelves into `reads` remain part
    # of the user's library and retain prior batches/runs so read-outcome
    # attribution and score provenance stay intact (erased via `read_ids`
    # if the read row itself is later purged).
    deleted_shelf_rows = [
        row for row in stale_rows if not read_lookup.matches(row)
    ]
    result: dict[str, int] | None = None
    if deleted_shelf_rows:
        from .decision_evidence import purge_recommendation_evidence

        result = purge_recommendation_evidence(
            con,
            shelf_items=deleted_shelf_rows,
            preserve_runs=True,
        )
        should_rescore = True
    if should_rescore:
        from .decision_evidence import _schedule_rescore_if_needed

        _schedule_rescore_if_needed(con)
    return result


def _apply_goodreads_shelves(
    fetched_shelves: dict[str, GoodreadsShelfFetchResult],
    shelves: tuple[str, ...] = DEFAULT_GOODREADS_SHELVES,
    *,
    connection=None,
) -> dict[str, int]:
    imported: dict[str, int] = {}
    updated_shelves: list[str] = []
    for shelf in shelves:
        result = fetched_shelves.get(shelf)
        if result is None or result == _UNAVAILABLE_GOODREADS_SHELF:
            imported[shelf] = 0
        else:
            updated_shelves.append(shelf)
    if not updated_shelves:
        return imported

    context = nullcontext(connection) if connection is not None else transaction()
    with context as con, _cooperative_import_connection(con):
        previous_rows = _snapshot_goodreads_shelf_items(
            con,
            sources=("goodreads_rss",),
            shelves=updated_shelves,
        )
        for shelf in updated_shelves:
            raw_rows = fetched_shelves.get(shelf)
            shelf_rows = raw_rows if isinstance(raw_rows, list) else []
            _delete_goodreads_shelf_items(
                con,
                sources=("goodreads_rss",),
                shelves=(shelf,),
            )
            _upsert_goodreads_shelf_items(
                con,
                shelf_rows,
                source="goodreads_rss",
            )
            imported[shelf] = len(shelf_rows)

        purge_deleted_shelf_evidence(con, previous_rows)
        from .quality import reconcile_hidden_candidates

        reconcile_hidden_candidates(con)
    return imported


async def import_goodreads_shelves(
    read_rss_url: str,
    shelves: tuple[str, ...] = DEFAULT_GOODREADS_SHELVES,
    client: httpx.AsyncClient | None = None,
) -> dict[str, int]:
    """Import Goodreads non-read shelves separately from completed ``reads``."""
    with bind_request_restore_epoch():
        _check_fenced_restore_state(Path(profile_database_path()))
        fetched_shelves = await _fetch_goodreads_shelves(
            read_rss_url,
            shelves=shelves,
            client=client,
        )
        async with serialize_profile_import():
            return await run_in_import_worker(
                _apply_goodreads_shelves, fetched_shelves, shelves=shelves
            )


def _explicit_goodreads_isbn13(raw_value: object) -> str | None:
    cleaned = str(raw_value or "").strip().strip('="').strip()
    if not cleaned or not _STORYGRAPH_ISBN_CANDIDATE_RE.fullmatch(cleaned):
        return None
    digits = re.sub(r"[^0-9Xx]", "", cleaned)
    if len(digits) != 13:
        return None
    return canonical_isbn(cleaned) or None


def _parse_rss_star_rating(raw_rating: object) -> float | None:
    try:
        rating = (
            float(raw_rating)
            if raw_rating is not None and str(raw_rating).strip() != ""
            else None
        )
    except (TypeError, ValueError):
        return None
    if rating is not None and (not math.isfinite(rating) or not 0 < rating <= 5):
        return None
    return rating


_GOODREADS_WIDGET_RATINGS = {
    "it was amazing": 5,
    "really liked it": 4,
    "liked it": 3,
    "it was ok": 2,
    "did not like it": 1,
}


def goodreads_widget_url(read_rss_url: str) -> str:
    """Derive the public read-shelf widget URL, newest reads first."""
    path = httpx.URL(validate_goodreads_rss_url(read_rss_url)).path
    match = re.match(r"/review/list_rss/(\d+)", path)
    if match is None:
        raise ValueError("Use a Goodreads read-shelf RSS URL")
    return (
        f"https://www.goodreads.com/review/custom_widget/{match.group(1)}.Books"
        "?shelf=read&sort=date_read&order=d&num_books=100"
        "&show_rating=1&show_author=1&show_title=1"
    )


def _parse_goodreads_widget(content: bytes) -> list[dict[str, object]]:
    """Read titles, authors, and star ratings; the widget has no dates or ISBNs."""
    script = content.decode("utf-8", errors="replace")
    match = re.search(r"var widget_code = '((?:[^'\\]|\\.)*)'", script, re.S)
    markup = (
        re.sub(
            r"\\(.)",
            lambda escape: "\n" if escape.group(1) == "n" else escape.group(1),
            match.group(1),
            flags=re.S,
        )
        if match
        else ""
    )
    entries: list[dict[str, object]] = []
    for book in BeautifulSoup(markup, "html.parser").select(
        "[class^=gr_custom_each_container]"
    ):
        title = book.select_one("[class^=gr_custom_title] a")
        author = book.select_one("[class^=gr_custom_author] a")
        stars = book.select_one("[class^=gr_custom_rating] [title]")
        if title is None or author is None:
            continue
        entries.append(
            {
                "title": title.get_text(" ", strip=True),
                "author_name": author.get_text(" ", strip=True),
                "user_rating": _GOODREADS_WIDGET_RATINGS.get(
                    str(stars["title"]).strip().casefold() if stars else ""
                ),
            }
        )
    if not entries:
        raise ValueError(
            "Goodreads returned no books. Check that your profile and read shelf are public."
        )
    return entries


def _apply_goodreads_read_widget(
    content: bytes,
    *,
    connection=None,
    expected_generation: int | None = None,
) -> int:
    return _apply_goodreads_read_entries(
        _parse_goodreads_widget(content),
        connection=connection,
        expected_generation=expected_generation,
    )


def _apply_goodreads_read_rss(
    content: bytes,
    *,
    connection=None,
    expected_generation: int | None = None,
) -> int:
    return _apply_goodreads_read_entries(
        feedparser.parse(content).entries[:500],
        connection=connection,
        expected_generation=expected_generation,
    )


def _apply_goodreads_read_entries(
    entries: Sequence[Mapping[str, Any]],
    *,
    connection=None,
    expected_generation: int | None = None,
) -> int:
    parsed_reads: dict[tuple[str, ...], dict] = {}
    raw_read_keys: list[tuple[str, str]] = []
    for idx, entry in enumerate(entries, start=1):
        if idx % 25 == 0:
            _import_worker_batch_yield()
        title = str(entry.get("title", "")).strip()[:500]
        author = str(
            entry.get("author_name") or entry.get("book_author_name") or "Unknown author"
        ).strip()[:300]
        if not title:
            continue
        rating = _parse_rss_star_rating(entry.get("user_rating"))
        read_at = _read_date_value(entry.get("user_read_at"))
        explicit_isbn13 = _explicit_goodreads_isbn13(entry.get("isbn13"))
        isbn = explicit_isbn13 or _goodreads_isbn(
            entry.get("isbn13"), entry.get("isbn")
        )
        raw_read_keys.append((title, author))
        work_key = _csv_read_work_key(title, author)
        row_entry = {
            "title": title,
            "author": author,
            "additional_authors": "",
            "rating": rating,
            "read_at": read_at,
            "isbn": isbn,
            "source": "goodreads_rss",
            "allow_isbn_update": bool(explicit_isbn13),
        }
        if work_key in parsed_reads:
            _merge_csv_read_entry(parsed_reads[work_key], row_entry)
        else:
            parsed_reads[work_key] = row_entry
    count = len(parsed_reads)
    if expected_generation is not None:
        context = nullcontext(connection) if connection is not None else transaction()
        with context as con:
            current_generation = read_goodreads_rss_settings_generation(con)
            if current_generation != expected_generation:
                raise GoodreadsRSSSyncSupersededError(
                    f"Goodreads RSS settings generation changed ({expected_generation} -> {current_generation})"
                )
            _persist_imported_history(
                read_count=count,
                shelf_source="goodreads_rss",
                parsed_reads=parsed_reads,
                raw_read_keys=raw_read_keys,
                connection=con,
            )
    else:
        _persist_imported_history(
            read_count=count,
            shelf_source="goodreads_rss",
            parsed_reads=parsed_reads,
            raw_read_keys=raw_read_keys,
            connection=connection,
        )
    return count


class GoodreadsRSSSyncSupersededError(Exception):
    """Raised when Goodreads RSS settings changed while a sync was in flight."""


async def _fetch_goodreads_reads(
    url: str, client: httpx.AsyncClient | None = None
) -> tuple[Callable[..., int], bytes]:
    with bind_request_restore_epoch():
        _check_fenced_restore_state(Path(profile_database_path()))
        url = validate_goodreads_rss_url(url)
        try:
            content, _ = await fetch_bytes(url, allow_goodreads_http=True, client=client)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code not in {404, 410}:
                raise
            # Goodreads retired its shelf RSS feeds in October 2026.
            content, _ = await fetch_bytes(goodreads_widget_url(url), client=client)
            apply_fn: Callable[..., int] = _apply_goodreads_read_widget
        else:
            apply_fn = _apply_goodreads_read_rss
        return apply_fn, content


async def import_goodreads_rss(
    url: str,
    client: httpx.AsyncClient | None = None,
    *,
    expected_generation: int | None = None,
):
    with bind_request_restore_epoch():
        apply_fn, content = await _fetch_goodreads_reads(url, client=client)
        async with serialize_profile_import():
            if expected_generation is None:
                return await run_in_import_worker(apply_fn, content)
            return await run_in_import_worker(
                apply_fn,
                content,
                expected_generation=expected_generation,
            )


def _schema_type_matches(value, *wanted):
    raw_types = value.get("@type", []) if isinstance(value, dict) else []
    types = [raw_types] if isinstance(raw_types, str) else raw_types
    if not isinstance(types, (list, tuple)):
        return False
    wanted_types = set(wanted)
    return any(str(raw).rsplit("/", 1)[-1].rsplit("#", 1)[-1] in wanted_types for raw in types)


def _iter_jsonld_nodes(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            if isinstance(child, (dict, list)):
                yield from _iter_jsonld_nodes(child)
    elif isinstance(value, list):
        for child in value:
            yield from _iter_jsonld_nodes(child)


def _schema_text(value, limit=4000):
    if isinstance(value, str):
        return _clean_text(value, limit)
    if isinstance(value, (int, float)):
        return str(value)[:limit]
    if isinstance(value, dict):
        for key in ("name", "@value", "value", "text"):
            if value.get(key) not in (None, ""):
                return _schema_text(value[key], limit)
        return ""
    if isinstance(value, (list, tuple)):
        values = []
        for child in value:
            text = _schema_text(child, limit)
            if text and text not in values:
                values.append(text)
        return ", ".join(values)[:limit]
    return ""


def _schema_url(value):
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        for key in ("url", "contentUrl", "@id"):
            if value.get(key):
                return _schema_url(value[key])
    if isinstance(value, (list, tuple)):
        for child in value:
            url = _schema_url(child)
            if url:
                return url
    return ""


def _schema_author(value):
    return _schema_text(value, 300) or "Unknown author"


def _schema_image(value):
    if isinstance(value, (list, tuple)):
        values = value
    else:
        values = [value]
    for child in values:
        image = _schema_url(child)
        if image and not image.startswith("data:"):
            return image
    return ""


def _schema_genres(value):
    raw_genres = value.get("genre", []) if isinstance(value, dict) else []
    return normalize_subjects(raw_genres, limit=METADATA_GENRE_LIMIT)


def _date_kind(raw_value):
    raw = str(raw_value or "").strip()
    if not raw or not _date_value(raw):
        return ""
    if re.fullmatch(r"\d{4}", raw):
        return "year"
    if re.fullmatch(r"\d{4}-\d{2}", raw):
        return "month"
    return "day"


def _schema_release(value):
    raw = _schema_text(value, 100)
    release_date = _date_value(raw)
    return release_date, _date_kind(raw) if release_date else ""


def _book_metadata_url(value, source_url):
    fallback = metadata_url(source_url)
    candidate = _schema_url(value)
    if not candidate:
        return fallback
    resolved = metadata_url(urljoin(source_url, candidate), fallback)
    if resolved:
        parsed = urlparse(resolved)
        resolved = parsed._replace(fragment="").geturl()
    return resolved or fallback


def _merge_book_item(items, item, source_url):
    title = _clean_text(item.get("title"), 500)
    if not title:
        return
    item_source_url = metadata_url(item.get("source_url"), source_url)
    isbn13, isbn10 = isbn_parts_from_source(
        [item.get("isbn13"), item.get("isbn10"), item.get("isbn")],
        item_source_url,
    )
    normalized = {
        "title": title,
        "author": _clean_text(item.get("author") or "Unknown author", 300),
        "description": _clean_text(item.get("description"), 4000),
        "cover_url": item.get("cover_url", "") or "",
        "source_url": item_source_url,
        "release_date": item.get("release_date"),
        "date_kind": item.get("date_kind", "") or "",
        "genres": normalize_subjects(item.get("genres"), limit=METADATA_GENRE_LIMIT),
    }
    if isbn13:
        normalized["isbn13"] = isbn13
    if isbn10:
        normalized["isbn10"] = isbn10
    title_key = normalize_key(title, "")
    author_key = normalize_key(normalized["author"], "")
    unknown_authors = {"", normalize_key("Unknown author", "")}
    for existing in items:
        if normalize_key(existing.get("title", ""), "") != title_key:
            continue
        existing_author_key = normalize_key(existing.get("author", ""), "")
        authors_unknown = existing_author_key in unknown_authors or author_key in unknown_authors
        if authors_unknown:
            existing_source = existing.get("source_url", "")
            same_specific_source = (
                existing_source
                and normalized["source_url"]
                and existing_source != source_url
                and normalized["source_url"] != source_url
                and existing_source == normalized["source_url"]
            )
            if not same_specific_source:
                continue
        elif existing_author_key != author_key:
            continue
        existing_precision = {"year": 1, "month": 2, "day": 3}.get(existing.get("date_kind", ""), 0)
        incoming_precision = {"year": 1, "month": 2, "day": 3}.get(normalized.get("date_kind", ""), 0)
        for field in ("description", "cover_url", "isbn13", "isbn10"):
            if not existing.get(field) and normalized.get(field):
                existing[field] = normalized[field]
        if normalized.get("release_date") and (
            not existing.get("release_date") or incoming_precision > existing_precision
        ):
            existing["release_date"] = normalized["release_date"]
            existing["date_kind"] = normalized.get("date_kind", "")
        elif not existing.get("date_kind") and normalized.get("date_kind"):
            existing["date_kind"] = normalized["date_kind"]
        if normalized.get("genres"):
            existing["genres"] = normalize_subjects(
                (existing.get("genres") or []) + normalized["genres"], limit=METADATA_GENRE_LIMIT
            )
        if existing_author_key in unknown_authors and author_key not in unknown_authors:
            existing["author"] = normalized["author"]
        if existing.get("source_url") in ("", source_url) and normalized.get("source_url") != source_url:
            existing["source_url"] = normalized["source_url"]
        return
    items.append(normalized)


def _parse_jsonld_books(payloads, source_url, feed_url="", max_items=None):
    item_limit = settings.source_max_items if max_items is None else max_items
    items = []
    for payload in payloads:
        for value in _iter_jsonld_nodes(payload):
            if not _schema_type_matches(value, "Book", "Audiobook"):
                continue
            release_date, date_kind = _schema_release(value.get("datePublished"))
            image = _schema_image(value.get("image"))
            _merge_book_item(
                items,
                {
                    "title": _schema_text(value.get("name"), 500),
                    "author": _schema_author(value.get("author")),
                    "description": _schema_text(value.get("description"), 4000),
                    "cover_url": safe_cover_url(urljoin(source_url, image), source_url, feed_url) if image else "",
                    "source_url": _book_metadata_url(value.get("url") or value.get("sameAs") or value.get("@id"), source_url),
                    "isbn13": value.get("isbn13"),
                    "isbn10": value.get("isbn10"),
                    "isbn": value.get("isbn"),
                    "release_date": release_date,
                    "date_kind": date_kind,
                    "genres": _schema_genres(value),
                },
                source_url,
            )
            if len(items) >= item_limit:
                return items
    return items


def _html_node_value(node):
    if not node:
        return ""
    return node.get("content") or node.get("datetime") or node.get_text(" ", strip=True)


def _generic_container_cover(container, source_url, feed_url=""):
    if not container:
        return ""
    attributes = (
        "data-lazy-src",
        "data-src",
        "data-original",
        "data-srcset",
        "src",
        "srcset",
        "content",
    )
    for node in container.select(
        "img, [itemprop='image'], meta[property='og:image'], meta[name='twitter:image']"
    ):
        for attribute in attributes:
            image = node.get(attribute)
            if not image:
                continue
            if "srcset" in attribute:
                image = image.split(",", 1)[0].strip().split(" ", 1)[0]
            if not image or image.startswith("data:"):
                continue
            cover = safe_cover_url(urljoin(source_url, image), source_url, feed_url)
            if cover:
                return cover
    return ""


def _container_has_cover_candidate(container):
    if not container:
        return False
    attributes = (
        "data-lazy-src",
        "data-src",
        "data-original",
        "data-srcset",
        "src",
        "srcset",
        "content",
    )
    for node in container.select(
        "img, [itemprop='image'], meta[property='og:image'], meta[name='twitter:image']"
    ):
        for attribute in attributes:
            image = node.get(attribute)
            if not image:
                continue
            if "srcset" in attribute:
                image = image.split(",", 1)[0].strip().split(" ", 1)[0]
            if image and not image.startswith("data:"):
                return True
    return False


def _generic_card_container(heading):
    for ancestor in heading.parents:
        if not ancestor or ancestor.name in ("body", "html", "[document]"):
            break
        classes = {str(value).casefold() for value in (ancestor.get("class") or [])}
        if ancestor.name == "td" and "starredreview-grid" in classes:
            row_node = ancestor.find_parent("tr")
            shares_row = bool(
                row_node
                and (
                    len(row_node.select("td.starredreview-grid")) > 1
                    or any(
                        cell is not ancestor and cell.select_one("h1, h2, h3, h4")
                        for cell in row_node.find_all(["td", "th"], recursive=False)
                    )
                )
            )
            if _container_has_cover_candidate(ancestor) or shares_row:
                return ancestor
        if ancestor.name == "tr" and ancestor.select_one("td.starredreview-grid"):
            return ancestor
        itemtype = str(ancestor.get("itemtype") or "").casefold()
        if ancestor.name in ("article", "li") or "book" in itemtype or classes.intersection(
            {"book", "book-card", "book-item", "book-listing", "book-blurb", "card", "listing"}
        ):
            return ancestor
    parent = heading.parent
    if (
        parent
        and parent.name not in ("body", "html", "[document]", "main", "section")
        and len(parent.select("h1, h2, h3, h4")) <= 2
        and parent.select_one(".author-name, [itemprop='author']")
    ):
        return parent
    return None


def _has_generic_book_semantics(heading):
    for ancestor in [heading, *heading.parents]:
        if not ancestor or ancestor.name in ("body", "html", "[document]"):
            break
        classes = {str(value).casefold() for value in (ancestor.get("class") or [])}
        itemtype = str(ancestor.get("itemtype") or "").casefold()
        if "book" in itemtype or classes.intersection(
            {"book", "book-card", "book-item", "book-listing", "book-blurb"}
        ):
            return True
    return False


def _parse_generic_book_cards(soup, source_url, feed_url="", max_items=None):
    item_limit = settings.source_max_items if max_items is None else max_items
    items = []
    for heading in soup.select(
        "h1.book-title, h2.book-title, h3.book-title, h4.book-title, "
        "h1[itemprop='name'], h2[itemprop='name'], h3[itemprop='name'], h4[itemprop='name']"
    ):
        title = _clean_text(heading.get_text(" ", strip=True), 500)
        container = _generic_card_container(heading)
        author_node = container.select_one(".author-name, [itemprop='author']") if container else None
        author = _clean_text(_html_node_value(author_node), 300)
        author = re.sub(r"^\s*(?:by|author)\s*:?[\s]+", "", author, flags=re.I)
        if not title or not author:
            continue
        link = heading.find_parent("a", href=True) or heading.find("a", href=True)
        if not link and container:
            link = container.select_one("a[itemprop='url'][href], a[href]")
        href = link.get("href", "") if link else ""
        description_node = container.select_one(".blurb-content, .description, [itemprop='description']") if container else None
        paragraphs = description_node.select("p") if description_node else []
        paragraph_text = []
        for paragraph in paragraphs:
            text = _clean_text(paragraph, 4000)
            if text:
                paragraph_text.append(text)
        description = " ".join(paragraph_text)
        if not description and description_node:
            description = _clean_text(description_node, 4000)
        genres = [
            _clean_text(node, 80)
            for node in (container.select(".genre-tag, [itemprop='genre']") if container else [])
            if _clean_text(node, 80)
        ]
        date_node = container.select_one("[itemprop='datePublished'], time") if container else None
        raw_date = _html_node_value(date_node)
        _merge_book_item(
            items,
            {
                "title": title,
                "author": author,
                "description": description,
                "cover_url": _generic_container_cover(container, source_url, feed_url=feed_url),
                "source_url": metadata_url(urljoin(source_url, href), source_url),
                "release_date": _date_value(raw_date),
                "date_kind": _date_kind(raw_date),
                "genres": list(dict.fromkeys(genres))[:8],
            },
            source_url,
        )
        if len(items) >= item_limit:
            break
    return items


_GENERIC_CTA_PARAGRAPH_RE = re.compile(
    r"(?:(?:read|see|view)\s+(?:the\s+)?)?"
    r"(?:(?:complete|full|entire)\s+(?:review|article|story)|review|more|read\s+more|"
    r"continue(?:\s+reading)?|more\s+info(?:rmation)?|learn\s+more|details|full\s+synopsis)"
    r"[\s.!?:;»›→>…-]*",
    re.I,
)
_GENERIC_METADATA_ISBN_TOKEN_RE = re.compile(
    r"(?:97[89](?:[-\s]?[0-9]){10}|(?:[0-9][-\s]?){9}[0-9Xx])\b"
)


def _is_generic_cta_paragraph(value):
    text = _clean_text(value, 200)
    return bool(text and _GENERIC_CTA_PARAGRAPH_RE.fullmatch(text))


def _generic_heading_pair_description(node):
    if not node or node.name != "p":
        return ""
    description = _clean_text(node, 4000)
    if not description or _is_generic_cta_paragraph(description):
        return ""
    links = node.find_all("a")
    if links:
        trailing_cta = _clean_text(links[-1], 200)
        if _is_generic_cta_paragraph(trailing_cta) and description.endswith(trailing_cta):
            description = description[: -len(trailing_cta)].strip()
    return description


def _generic_metadata_from_line(value):
    text = _clean_text(value, 600)
    if not text:
        return "", ""
    leading_by = bool(re.match(r"^(?:by|written\s+by|author)\s+", text, re.I))
    text = re.sub(r"^(?:by|written\s+by|author)\s*:?[\s]+", "", text, flags=re.I).strip()
    isbn_match = re.search(r"\bISBN(?:-\d+)?\s*[:#]?\s*([0-9Xx][0-9Xx -]{8,17})", text, re.I)
    if isbn_match:
        token_match = _GENERIC_METADATA_ISBN_TOKEN_RE.search(text[isbn_match.start(1) :])
        raw_isbn = token_match.group(0) if token_match else isbn_match.group(1)
        isbn13, isbn10 = isbn_parts(raw_isbn)
        isbn = isbn10 or isbn13
        text = text[: isbn_match.start()].strip(" .,-(;:")
        price_match = re.search(r"\s[$€£]\s*[\d,.]+", text)
        if price_match:
            text = text[: price_match.start()].strip(" .,-(;:")
        parts = re.split(r"\.\s+", text, maxsplit=1)
        return (_clean_text(parts[0], 300) if parts else ""), isbn
    parenthesized = re.fullmatch(r"(.+?)\s+\([^()]+\)", text)
    if parenthesized:
        return _clean_text(parenthesized.group(1), 300), ""
    if leading_by and text:
        return _clean_text(text, 300), ""
    return "", ""


def _parse_generic_heading_pairs(soup, source_url, feed_url="", max_items=None):
    item_limit = settings.source_max_items if max_items is None else max_items
    items = []
    for heading in soup.select("h2, h3, h4"):
        heading_classes = {str(value).casefold() for value in (heading.get("class") or [])}
        if heading_classes.intersection({"book-title", "author", "authors", "contributor", "contributors", "isbn-related"}):
            continue
        title = _clean_text(heading.get_text(" ", strip=True), 500)
        link = heading.find("a", href=True)
        metadata = heading.find_next_sibling()
        book_container = _generic_card_container(heading)
        is_semantic_book = heading.get("itemprop") == "name" or _has_generic_book_semantics(heading)
        bounded_heading_pair = (
            book_container is not None
            and book_container.name in ("article", "li")
            and metadata is not None
            and metadata.name in ("h3", "h4")
        )
        if not link and not is_semantic_book and not bounded_heading_pair:
            continue
        if link and re.match(r"^by\s+", title, re.I) and "author" in link.get("href", "").casefold():
            continue
        if metadata and metadata.name == heading.name and heading.name in ("h1", "h2", "h3"):
            continue
        author, isbn = _generic_metadata_from_line(metadata.get_text(" ", strip=True) if metadata else "")
        if not title or not author:
            continue
        href = link.get("href", "") if link else ""
        description_node = metadata.find_next_sibling() if metadata else None
        description = _generic_heading_pair_description(description_node)
        _merge_book_item(
            items,
            {
                "title": title,
                "author": author,
                "description": description,
                "cover_url": _generic_container_cover(book_container, source_url, feed_url=feed_url),
                "source_url": metadata_url(urljoin(source_url, href), source_url),
                "isbn": isbn,
                "release_date": None,
                "date_kind": "",
                "genres": [],
            },
            source_url,
        )
        if len(items) >= item_limit:
            break
    return items


def _parse_generic_html(soup, source_url, feed_url="", max_items=None):
    item_limit = settings.source_max_items if max_items is None else max_items
    items = _parse_generic_book_cards(
        soup, source_url, feed_url=feed_url, max_items=item_limit
    )
    for item in _parse_generic_heading_pairs(
        soup, source_url, feed_url=feed_url, max_items=item_limit
    ):
        _merge_book_item(items, item, source_url)
        if len(items) >= item_limit:
            return items[:item_limit]
    for item in _parse_generic_single_headings(
        soup, source_url, feed_url=feed_url, max_items=item_limit
    ):
        _merge_book_item(items, item, source_url)
        if len(items) >= item_limit:
            break
    return items[:item_limit]


_HTML_TAG_START_RE = re.compile(r"<[a-zA-Z!/]")


def _unescape_feed_html_fragment(raw_value: str) -> str:
    current = raw_value
    for _ in range(3):
        unescaped = html.unescape(current)
        if unescaped == current:
            break
        current = unescaped
    return current


def _extract_html_fragment_books(
    html_text: str,
    entry_url: str,
    *,
    feed_url: str = "",
    max_items: int | None = None,
) -> list[dict]:
    item_limit = settings.source_max_items if max_items is None else max_items
    soup = BeautifulSoup(html_text, "html.parser")
    payloads = []
    for node in soup.select('script[type="application/ld+json"]'):
        try:
            payloads.append(json.loads(node.string or node.get_text() or "null"))
        except json.JSONDecodeError:
            continue
    items = _parse_jsonld_books(
        payloads, entry_url, feed_url=feed_url, max_items=item_limit
    )
    if len(items) < item_limit:
        for item in _parse_generic_html(
            soup, entry_url, feed_url=feed_url, max_items=item_limit
        ):
            _merge_book_item(items, item, entry_url)
            if len(items) >= item_limit:
                break
    return items[:item_limit]


def _parse_entry_html_books(
    fragments: Iterable[object],
    entry_url: str,
    *,
    feed_url: str = "",
    max_items: int | None = None,
) -> list[dict]:
    item_limit = settings.source_max_items if max_items is None else max_items
    if item_limit <= 0:
        return []
    target_url = metadata_url(entry_url, feed_url)
    extracted: list[dict] = []
    seen_fragments: set[str] = set()
    for raw_fragment in fragments:
        if not isinstance(raw_fragment, str):
            continue
        trimmed = raw_fragment.strip()
        if not trimmed or trimmed in seen_fragments:
            continue
        seen_fragments.add(trimmed)
        if "<" not in trimmed and "&" not in trimmed:
            continue
        if _HTML_TAG_START_RE.search(trimmed):
            fragment_books = _extract_html_fragment_books(
                trimmed,
                target_url,
                feed_url=feed_url,
                max_items=item_limit,
            )
            if not fragment_books and "&" in trimmed:
                unescaped = _unescape_feed_html_fragment(trimmed)
                if unescaped != trimmed and _HTML_TAG_START_RE.search(unescaped):
                    fragment_books = _extract_html_fragment_books(
                        unescaped,
                        target_url,
                        feed_url=feed_url,
                        max_items=item_limit,
                    )
        else:
            unescaped = _unescape_feed_html_fragment(trimmed)
            if not _HTML_TAG_START_RE.search(unescaped):
                continue
            fragment_books = _extract_html_fragment_books(
                unescaped,
                target_url,
                feed_url=feed_url,
                max_items=item_limit,
            )
        for book in fragment_books:
            _merge_book_item(extracted, book, target_url)
            if len(extracted) >= item_limit:
                return extracted[:item_limit]
    return extracted[:item_limit]

def _strip_url_fragment(url: str) -> str:
    try:
        return str(httpx.URL(str(url)).copy_with(fragment=None))
    except (TypeError, ValueError, httpx.InvalidURL):
        return ""


def _comparable_url_key(url: str) -> str:
    try:
        parsed = httpx.URL(str(url)).copy_with(fragment=None)
    except (TypeError, ValueError, httpx.InvalidURL):
        return ""
    return str(parsed.copy_with(path=parsed.path or "/"))


def _canonical_feed_candidate_url(raw_href: str, base_url: str) -> str:
    href = str(raw_href or "").strip()
    if not href:
        return ""
    try:
        resolved = httpx.URL(str(base_url)).join(href).copy_with(fragment=None)
    except (TypeError, ValueError, httpx.InvalidURL):
        return ""
    if resolved.scheme != "https" or not resolved.host or resolved.username or resolved.password:
        return ""
    # httpx reports the scheme default (443) as None; a page author must not be
    # able to point discovery at an arbitrary port on a public host.
    if resolved.port is not None:
        return ""
    host = resolved.host.lower().rstrip(".")
    if host in BLOCKED_HOSTS or host.endswith(".local"):
        return ""
    if host == "api.nytimes.com" and any(
        key.casefold() == "api-key" for key, _ in resolved.params.multi_items()
    ):
        return ""
    try:
        ip = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        ip = None
    if ip is not None and not ip.is_global:
        return ""
    return str(resolved)


def _is_json_feed_payload(payload: object) -> bool:
    if not isinstance(payload, dict):
        return False
    version = payload.get("version")
    if not isinstance(version, str) or not JSON_FEED_VERSION_RE.match(version.strip()):
        return False
    return isinstance(payload.get("items"), list)


def _decode_json_feed_bytes(content: bytes) -> dict | None:
    stripped = content.removeprefix(b"\xef\xbb\xbf").lstrip()
    if not stripped.startswith(b"{"):
        return None
    try:
        payload = json.loads(stripped)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None
    return payload if _is_json_feed_payload(payload) else None


def _is_feed_response(content: bytes, content_type: str) -> bool:
    lowered_type = str(content_type or "").lower()
    stripped = content.lstrip()
    if stripped.startswith((b"<?xml", b"<rss", b"<feed", b"<rdf:")):
        return True
    if _decode_json_feed_bytes(content) is not None:
        return True
    if "xhtml" in lowered_type:
        return False
    return any(kind in lowered_type for kind in ("xml", "rss", "atom"))


def _should_discover_html_feeds(content: bytes, content_type: str, source_url: str) -> bool:
    if (
        _is_goodreads_blog_source(source_url)
        or _source_matches(source_url, "goodreads.com", "/genres/")
        or _source_matches(source_url, "www.goodreads.com", "/genres/")
    ):
        return False
    lowered_type = str(content_type or "").lower()
    if "html" not in lowered_type:
        return False
    return not _is_feed_response(content, content_type)


def _is_wp_rest_rel(rel: str) -> bool:
    if "://" not in rel:
        return False
    parsed_rel = urlparse(rel)
    return (
        parsed_rel.scheme in {"http", "https"}
        and parsed_rel.hostname == "api.w.org"
        and parsed_rel.path in {"", "/"}
        and not parsed_rel.query
        and not parsed_rel.fragment
    )


def _is_generic_rest_link(rels: set[str], mime_type: str, title: str, parsed) -> bool:
    if "oembed" in rels or any(_is_wp_rest_rel(rel) for rel in rels) or "oembed" in mime_type:
        return True
    if OEMBED_HINT_RE.search(title) or OEMBED_HINT_RE.search(f"{parsed.path}?{parsed.query}"):
        return True
    if WP_JSON_PATH_RE.search(parsed.path):
        return True
    return any(
        key.casefold() == "rest_route"
        for key, _ in parse_qsl(parsed.query, keep_blank_values=True)
    )


def _is_json_feed_link_hint(rels: set[str], title: str, parsed) -> bool:
    if any(JSON_FEED_HINT_RE.search(part) for part in rels if part != "alternate"):
        return True
    if JSON_FEED_HINT_RE.search(title) or JSON_FEED_HINT_RE.search(parsed.path):
        return True
    for key, value in parse_qsl(parsed.query, keep_blank_values=True):
        if JSON_FEED_HINT_RE.search(key):
            return True
        if key.casefold() not in {"url", "redirect", "return_to", "next"} and JSON_FEED_HINT_RE.search(value):
            return True
    return False


def _extract_raw_feed_links_from_soup(
    soup: BeautifulSoup, page_url: str, original_url: str = ""
) -> list[dict]:
    excluded = {
        key
        for key in (_comparable_url_key(page_url), _comparable_url_key(original_url))
        if key
    }
    raw_links: list[dict] = []
    for order, link in enumerate(soup.find_all("link", href=True)):
        raw_rel = link.get("rel")
        rels = {
            part.casefold()
            for part in (
                raw_rel if isinstance(raw_rel, (list, tuple)) else str(raw_rel or "").split()
            )
            if part
        }
        if "alternate" not in rels or "stylesheet" in rels:
            continue
        mime_type = str(link.get("type") or "").split(";", 1)[0].strip().casefold()
        if mime_type not in FEED_AUTODISCOVERY_TYPES and mime_type != "application/json":
            continue
        candidate = _canonical_feed_candidate_url(link.get("href", ""), page_url)
        if not candidate:
            continue
        if _comparable_url_key(candidate) in excluded:
            continue
        parsed = urlparse(candidate)
        title = str(link.get("title") or "")
        if _is_generic_rest_link(rels, mime_type, title, parsed):
            continue
        if mime_type == "application/json" and not _is_json_feed_link_hint(rels, title, parsed):
            continue
        path_and_query = f"{parsed.path}?{parsed.query}"
        is_comment = bool(
            COMMENT_FEED_RE.search(title)
            or COMMENT_FEED_RE.search(path_and_query)
        )
        has_book_hint = not is_comment and bool(
            BOOK_FEED_HINT_RE.search(title)
            or BOOK_FEED_HINT_RE.search(path_and_query)
        )
        raw_links.append(
            {
                "url": candidate,
                "title": title,
                "is_comment": is_comment,
                "has_book_hint": has_book_hint,
                "order": order,
            }
        )
    return raw_links


def _extract_raw_feed_links(
    content: bytes, page_url: str, original_url: str = ""
) -> list[dict]:
    soup = BeautifulSoup(content, "html.parser")
    return _extract_raw_feed_links_from_soup(soup, page_url, original_url)


def _rank_feed_candidates(raw_links: list[dict]) -> list[dict]:
    book_feeds = [item for item in raw_links if not item["is_comment"] and item["has_book_hint"]]
    primary_feeds = [
        item for item in raw_links if not item["is_comment"] and not item["has_book_hint"]
    ]
    comment_feeds = [item for item in raw_links if item["is_comment"]]
    ordered: list[dict] = []
    seen: set[str] = set()
    for item in [*book_feeds, *primary_feeds, *comment_feeds]:
        key = _comparable_url_key(item["url"])
        if not key or key in seen:
            continue
        seen.add(key)
        ordered.append(item)
    return ordered


def _discover_feed_candidates_from_soup(
    soup: BeautifulSoup, page_url: str, original_url: str = ""
) -> list[dict]:
    return _rank_feed_candidates(
        _extract_raw_feed_links_from_soup(soup, page_url, original_url)
    )


def _discover_feed_candidates(
    content: bytes, page_url: str, original_url: str = ""
) -> list[dict]:
    return _rank_feed_candidates(
        _extract_raw_feed_links(content, page_url, original_url=original_url)
    )


def discover_feed_urls(content: bytes, page_url: str, original_url: str = "") -> list[str]:
    """Extract alternate RSS, Atom, and JSON Feed URLs from HTML link tags."""
    raw_links = _extract_raw_feed_links(content, page_url, original_url=original_url)
    primary_feeds = [item["url"] for item in raw_links if not item["is_comment"]]
    comment_feeds = [item["url"] for item in raw_links if item["is_comment"]]
    ordered: list[str] = []
    seen: set[str] = set()
    for candidate in [*primary_feeds, *comment_feeds]:
        key = _comparable_url_key(candidate)
        if not key or key in seen:
            continue
        seen.add(key)
        ordered.append(candidate)
    return ordered


_DEFAULT_DISCOVER_FEED_URLS = discover_feed_urls


_XML_NOISE_TAGS = frozenset(
    {
        "uncategorized",
        "book review",
        "book reviews",
        "review",
        "reviews",
        "books",
        "new releases",
        "featured",
        "articles",
        "posts",
        "blog",
        "news",
    }
)
_XML_REVIEW_STUB_RE = re.compile(
    r"^(?:(?:audio\s*book|book)\s+review\s*[:\-–—]|review\s+of\b|rating\s*[:\-]|★+[\s☆½]*$)"
    r"|\b(?:rated\s+(?:a\s+book|it)\b|shelved\s+as\b|added\s+to\s+[\w-]+\s+shelf\b|"
    r"average\s+rating\s*:\s*\d|read\s+(?:our|the)\s+(?:full\s+)?review\b)",
    re.I,
)
_XML_TRUNCATED_STUB_RE = re.compile(r"(?:\[\s*(?:\.{3}|…)\s*\]|(?:\.{3}|…))\s*$")
_RSS_EMAIL_AUTHOR_RE = re.compile(r"^\S+@\S+\s*\((?P<name>[^()]+)\)\s*$")


def _clean_xml_text(value, limit=4000):
    current = str(value or "")
    for _ in range(3):
        unescaped = html.unescape(current)
        if unescaped == current:
            break
        current = unescaped
    return _clean_text(current, limit)


def _is_xml_review_stub(text: str) -> bool:
    cleaned = str(text or "").strip()
    if not cleaned:
        return True
    if _is_generic_cta_paragraph(cleaned):
        return True
    if len(cleaned) <= 220 and _XML_REVIEW_STUB_RE.search(cleaned):
        return True
    return False


def _xml_entry_description(entry) -> str:
    book_description = _clean_xml_text(entry.get("book_description"), 4000)
    if book_description and not _is_xml_review_stub(book_description):
        return book_description

    content_blocks = entry.get("content") or []
    raw_content_parts = [
        str(block.get("value") or "")
        for block in content_blocks
        if isinstance(block, dict) and block.get("value")
    ]
    full_content = _clean_xml_text(" ".join(raw_content_parts), 4000) if raw_content_parts else ""
    summary_text = _clean_xml_text(entry.get("summary") or entry.get("description") or "", 4000)

    content_usable = bool(full_content and not _is_xml_review_stub(full_content))
    summary_usable = bool(summary_text and not _is_xml_review_stub(summary_text))

    if content_usable and not summary_usable:
        return full_content
    if summary_usable and not content_usable:
        return summary_text
    if content_usable and summary_usable:
        if _XML_TRUNCATED_STUB_RE.search(summary_text) or len(full_content) > len(summary_text):
            return full_content
        return summary_text
    return ""


def _xml_entry_genres(entry) -> list[str]:
    raw_tags = []
    for field in ("tags", "category"):
        value = entry.get(field)
        entries = value if isinstance(value, (list, tuple)) else [value]
        for tag in entries:
            if isinstance(tag, dict):
                attributes = tag.get("attributes")
                attributes = attributes if isinstance(attributes, dict) else {}
                candidates = [tag.get(key) or attributes.get(key) for key in ("label", "term")]
            else:
                candidates = [tag]
            for candidate in candidates:
                cleaned = _clean_xml_text(candidate, 80)
                if cleaned and " ".join(cleaned.casefold().split()) not in _XML_NOISE_TAGS:
                    raw_tags.append(cleaned)
    return normalize_subjects(raw_tags, limit=METADATA_GENRE_LIMIT)


def _xml_entry_cover_url(entry, source_url: str, entry_source_url: str) -> str:
    base_url = entry_source_url or source_url
    raw_candidates: list[str] = []
    for field in (
        "book_large_image_url",
        "book_medium_image_url",
        "book_image_url",
        "book_small_image_url",
    ):
        if entry.get(field):
            raw_candidates.append(str(entry.get(field)))
    entry_image = entry.get("image")
    if isinstance(entry_image, dict):
        if entry_image.get("href") or entry_image.get("url"):
            raw_candidates.append(str(entry_image.get("href") or entry_image.get("url")))
    elif isinstance(entry_image, str) and entry_image.strip():
        raw_candidates.append(entry_image)

    for media_list_key in ("media_thumbnail", "media_content"):
        media_items = entry.get(media_list_key) or []
        if isinstance(media_items, dict):
            media_items = [media_items]
        for media in media_items:
            if not isinstance(media, dict):
                continue
            media_type = str(media.get("type") or "").casefold()
            medium = str(media.get("medium") or "").casefold()
            if media_list_key == "media_content" and media_type and not media_type.startswith("image/"):
                continue
            if media_list_key == "media_content" and medium and medium != "image":
                continue
            if media.get("url"):
                raw_candidates.append(str(media.get("url")))

    for enclosure in [*(entry.get("enclosures") or []), *(entry.get("links") or [])]:
        if not isinstance(enclosure, dict):
            continue
        rel = str(enclosure.get("rel") or "enclosure").casefold()
        if rel != "enclosure":
            continue
        enc_href = str(enclosure.get("href") or enclosure.get("url") or "").strip()
        enc_type = str(enclosure.get("type") or "").casefold()
        if not enc_href:
            continue
        if enc_type.startswith("image/") or re.search(
            r"\.(?:jpe?g|png|webp|avif|gif)(?:[?#]|$)", enc_href, re.I
        ):
            raw_candidates.append(enc_href)

    for raw_candidate in raw_candidates:
        cleaned = raw_candidate.strip()
        if not cleaned or cleaned.startswith("data:"):
            continue
        for scope_url in (source_url, base_url):
            resolved = urljoin(scope_url, cleaned)
            cover = safe_cover_url(resolved, scope_url)
            if cover:
                return cover

    html_fragments = [
        *(
            str(block.get("value") or "")
            for block in (entry.get("content") or [])
            if isinstance(block, dict) and block.get("value")
        ),
        str(entry.get("summary") or ""),
        str(entry.get("description") or ""),
    ]
    for fragment in html_fragments:
        if not fragment or ("<img" not in fragment.casefold() and "&lt;img" not in fragment.casefold()):
            continue
        unescaped = fragment
        for _ in range(2):
            next_val = html.unescape(unescaped)
            if next_val == unescaped:
                break
            unescaped = next_val
        fragment_soup = BeautifulSoup(unescaped, "html.parser")
        for scope_url in (source_url, base_url):
            cover = _generic_container_cover(fragment_soup, scope_url)
            if cover:
                return cover
    return ""


def _normalize_xml_byline_author(raw_value: object) -> str:
    cleaned = _clean_xml_text(raw_value, 300)
    if not cleaned:
        return ""
    email_match = _RSS_EMAIL_AUTHOR_RE.match(cleaned)
    if email_match:
        cleaned = _clean_xml_text(email_match.group("name"), 300)
    cleaned = re.sub(r"^\s*(?:by|written\s+by|reviewed\s+by)\s+", "", cleaned, flags=re.I).strip()
    if (
        not cleaned
        or len(cleaned) < 2
        or "@" in cleaned
        or "http://" in cleaned.casefold()
        or "https://" in cleaned.casefold()
        or _UNKNOWN_SOURCE_AUTHOR_RE.fullmatch(cleaned)
    ):
        return ""
    return cleaned


def _strip_feed_review_prefix(raw_title: str) -> tuple[str, bool]:
    cleaned = _strip_outer_quotes(raw_title)
    if not cleaned:
        return "", False
    review_only_match = _REVIEW_ONLY_PREFIX_RE.match(cleaned)
    prefix_match = _ATTRIBUTION_REVIEW_PREFIX_RE.match(cleaned)
    if not prefix_match:
        return cleaned, False
    candidate = _strip_outer_quotes(cleaned[prefix_match.end() :].strip())
    if not _is_plausible_attributed_title(candidate):
        return cleaned, False
    return candidate, bool(review_only_match)


def _xml_entry_has_explicit_book_fields(entry) -> bool:
    if _clean_xml_text(entry.get("book_title"), 500):
        return True
    for book_author_field in ("book_author_name", "author_name", "book_author"):
        if _normalize_xml_byline_author(entry.get(book_author_field)):
            return True
    if _clean_xml_text(entry.get("book_description"), 4000):
        return True
    if _clean_xml_text(entry.get("book_published"), 40):
        return True
    for image_field in (
        "book_large_image_url",
        "book_medium_image_url",
        "book_image_url",
        "book_small_image_url",
    ):
        if str(entry.get(image_field) or "").strip():
            return True
    isbn13, isbn10 = isbn_parts(
        *(entry.get(key) for key in ("isbn13", "isbn10", "isbn", "book_isbn", "prism_isbn"))
    )
    return bool(isbn13 or isbn10)


def _resolve_xml_entry_title_and_author(
    entry,
    source_url: str,
    *,
    allow_byline: bool = True,
) -> tuple[str, str, str | None, bool]:
    raw_book_title = _clean_xml_text(entry.get("book_title"), 500)
    raw_title = raw_book_title or _clean_xml_text(entry.get("title"), 500)
    if not raw_title:
        return "", "Unknown author", None, False

    for book_author_field in ("book_author_name", "author_name", "book_author"):
        explicit_book_author = _normalize_xml_byline_author(entry.get(book_author_field))
        if explicit_book_author:
            split = _split_attributed_book_title(
                raw_title, source_url, allow_single_word_author=True
            )
            if split and normalize_key(split[1], "") == normalize_key(explicit_book_author, ""):
                return split[0], explicit_book_author, split[2], True
            cleaned_title = (
                _strip_outer_quotes(raw_title)
                if raw_book_title
                else _strip_feed_review_prefix(raw_title)[0]
            )
            return cleaned_title, explicit_book_author, None, True

    split = _split_attributed_book_title(raw_title, source_url, allow_single_word_author=False)
    if split is not None:
        return split[0], split[1], split[2], True

    cleaned_title, had_review_only_prefix = (
        (_strip_outer_quotes(raw_title), False)
        if raw_book_title
        else _strip_feed_review_prefix(raw_title)
    )
    if not allow_byline or had_review_only_prefix:
        return cleaned_title, "Unknown author", None, bool(raw_book_title)

    byline = _normalize_xml_byline_author(entry.get("author"))
    if not byline:
        authors_list = entry.get("authors") or []
        if isinstance(authors_list, list):
            names = [
                _normalize_xml_byline_author(a.get("name") if isinstance(a, dict) else a)
                for a in authors_list
            ]
            names = [name for name in names if name]
            if names:
                byline = ", ".join(dict.fromkeys(names))[:300]
    return cleaned_title, (byline or "Unknown author"), None, bool(raw_book_title)


def _parse_xml_feed_items(entries, source_url: str, *, feed_link: str = ""):
    max_items = int(settings.source_max_items)
    if max_items <= 0:
        return []
    entry_scan_limit = max(max_items, 50)
    html_item_probe_limit = max(max_items, 2)
    prepared_entries = []
    has_roundup_entries = False
    is_editorial_feed = _is_editorial_source(source_url) or _is_editorial_source(feed_link)

    for entry in entries[:entry_scan_limit]:
        entry_source_url = metadata_url(
            urljoin(source_url, str(entry.get("link"))) if entry.get("link") else "",
            source_url,
        )
        if not is_editorial_feed and _is_editorial_source(entry_source_url):
            is_editorial_feed = True
        has_explicit_fields = _xml_entry_has_explicit_book_fields(entry)
        extracted_books: list[dict] = []
        if not has_explicit_fields:
            html_fragments = [
                *(
                    block.get("value")
                    for block in (entry.get("content") or [])
                    if isinstance(block, dict) and block.get("value")
                ),
                entry.get("summary"),
                entry.get("description"),
            ]
            extracted_books = _parse_entry_html_books(
                html_fragments,
                entry_source_url or source_url,
                feed_url=source_url,
                max_items=html_item_probe_limit,
            )
            if len(extracted_books) > 1:
                has_roundup_entries = True
        prepared_entries.append((entry, entry_source_url, has_explicit_fields, extracted_books))

    skip_unattributed_headlines = has_roundup_entries or is_editorial_feed
    items: list[dict] = []
    for entry, entry_source_url, has_explicit_fields, extracted_books in prepared_entries:
        if len(items) >= max_items:
            break
        entry_genres = _xml_entry_genres(entry)
        if extracted_books:
            is_single_book_entry = len(extracted_books) == 1
            entry_cover = (
                _xml_entry_cover_url(entry, source_url, entry_source_url)
                if is_single_book_entry
                else ""
            )
            entry_description = _xml_entry_description(entry) if is_single_book_entry else ""
            for book in extracted_books:
                merged_book = dict(book)
                if not merged_book.get("genres") and entry_genres:
                    merged_book["genres"] = list(entry_genres)
                if is_single_book_entry:
                    if not merged_book.get("cover_url") and entry_cover:
                        merged_book["cover_url"] = entry_cover
                    if not merged_book.get("description") and entry_description:
                        merged_book["description"] = entry_description
                _merge_book_item(items, merged_book, entry_source_url or source_url)
                if len(items) >= max_items:
                    break
            continue

        title, author, split_release_date, is_attributed = _resolve_xml_entry_title_and_author(
            entry,
            entry_source_url or source_url,
            allow_byline=not skip_unattributed_headlines,
        )
        if not title:
            continue
        if skip_unattributed_headlines and not is_attributed and not has_explicit_fields:
            continue
        book_published_raw = _clean_xml_text(entry.get("book_published"), 40)
        release_date = _date_value(book_published_raw) if book_published_raw else split_release_date
        date_kind = (
            _date_kind(book_published_raw)
            if (book_published_raw and release_date)
            else ("day" if split_release_date else "")
        )
        item = _with_source_isbn(
            {
                "title": title[:500],
                "author": author[:300],
                "description": _xml_entry_description(entry),
                "cover_url": _xml_entry_cover_url(entry, source_url, entry_source_url),
                "source_url": entry_source_url,
                "release_date": release_date,
                "date_kind": date_kind,
                "genres": entry_genres,
            },
            [
                entry.get(key)
                for key in ("isbn13", "isbn10", "isbn", "book_isbn", "prism_isbn")
            ],
        )
        if skip_unattributed_headlines:
            _merge_book_item(items, item, entry_source_url or source_url)
        else:
            items.append(item)
    return items[:max_items]


def _json_feed_author(node: object) -> str:
    if not isinstance(node, dict):
        return ""
    raw_authors = node.get("authors")
    if isinstance(raw_authors, list):
        names: list[str] = []
        for entry in raw_authors:
            raw_name = entry.get("name") if isinstance(entry, dict) else entry
            if isinstance(raw_name, str):
                cleaned = _clean_text(raw_name, 300)
                if cleaned and cleaned not in names:
                    names.append(cleaned)
        if names:
            return ", ".join(names)[:300]
    raw_author = node.get("author")
    if isinstance(raw_author, dict):
        raw_name = raw_author.get("name")
        return _clean_text(raw_name, 300) if isinstance(raw_name, str) else ""
    if isinstance(raw_author, str):
        return _clean_text(raw_author, 300)
    return ""


def _json_feed_description(entry: dict) -> str:
    summary = entry.get("summary")
    if isinstance(summary, str):
        cleaned = _clean_text(summary, 4000)
        if cleaned:
            return cleaned
    content_text = entry.get("content_text")
    if isinstance(content_text, str):
        cleaned = re.sub(r"\s+", " ", content_text).strip()[:4000]
        if cleaned:
            return cleaned
    content_html = entry.get("content_html")
    if isinstance(content_html, str):
        cleaned = _clean_text(content_html, 4000)
        if cleaned:
            return cleaned
    return ""


def _json_feed_item_url(value: object, base_url: str) -> str:
    if not isinstance(value, str) or not value.strip():
        return ""
    raw = value.strip()
    candidate = urljoin(base_url, raw) if base_url else raw
    return metadata_url(candidate)


def _json_feed_entry_genres(entry: dict) -> list[str]:
    raw_tags = entry.get("tags")
    if isinstance(raw_tags, (list, tuple)):
        candidates = raw_tags
    elif isinstance(raw_tags, str):
        candidates = [raw_tags]
    else:
        return []
    filtered: list[str] = []
    for raw in candidates:
        cleaned = _clean_text(raw, 80) if isinstance(raw, str) else ""
        if cleaned and " ".join(cleaned.casefold().split()) not in _XML_NOISE_TAGS:
            filtered.append(cleaned)
    return normalize_subjects(filtered, limit=METADATA_GENRE_LIMIT)


def _json_entry_has_explicit_book_fields(entry: dict) -> bool:
    if isinstance(entry.get("book_title"), str) and _clean_text(entry.get("book_title"), 500):
        return True
    for book_author_field in ("book_author_name", "author_name", "book_author"):
        if _normalize_xml_byline_author(entry.get(book_author_field)):
            return True
    isbn13, isbn10 = isbn_parts(
        entry.get("isbn13"),
        entry.get("isbn10"),
        entry.get("isbn"),
    )
    return bool(isbn13 or isbn10)


def _resolve_json_entry_title_and_author(
    entry: dict,
    feed_author: str,
    source_url: str,
    *,
    allow_byline: bool = True,
) -> tuple[str, str, str | None, bool]:
    raw_book_title = (
        _clean_text(entry.get("book_title"), 500)
        if isinstance(entry.get("book_title"), str)
        else ""
    )
    raw_entry_title = entry.get("title")
    raw_title = raw_book_title or (
        _clean_text(raw_entry_title, 500) if isinstance(raw_entry_title, str) else ""
    )
    if not raw_title:
        return "", "Unknown author", None, False

    for book_author_field in ("book_author_name", "author_name", "book_author"):
        explicit_book_author = _normalize_xml_byline_author(entry.get(book_author_field))
        if explicit_book_author:
            split = _split_attributed_book_title(
                raw_title, source_url, allow_single_word_author=True
            )
            if split and normalize_key(split[1], "") == normalize_key(explicit_book_author, ""):
                return split[0], explicit_book_author, split[2], True
            cleaned_title = (
                _strip_outer_quotes(raw_title)
                if raw_book_title
                else _strip_feed_review_prefix(raw_title)[0]
            )
            return cleaned_title, explicit_book_author, None, True

    split = _split_attributed_book_title(raw_title, source_url, allow_single_word_author=False)
    if split is not None:
        return split[0], split[1], split[2], True

    cleaned_title, had_review_only_prefix = (
        (_strip_outer_quotes(raw_title), False)
        if raw_book_title
        else _strip_feed_review_prefix(raw_title)
    )
    if not allow_byline or had_review_only_prefix:
        return cleaned_title, "Unknown author", None, bool(raw_book_title)

    byline = _json_feed_author(entry) or feed_author
    if byline and _UNKNOWN_SOURCE_AUTHOR_RE.fullmatch(byline):
        byline = ""
    return cleaned_title, (byline or "Unknown author"), None, bool(raw_book_title)


def _json_feed_entry_cover_url(entry: dict, base_url: str) -> str:
    for raw_image in (entry.get("image"), entry.get("banner_image")):
        if isinstance(raw_image, str) and raw_image.strip():
            candidate_image = raw_image.strip()
            if not candidate_image.startswith("data:"):
                cover_url = safe_cover_url(urljoin(base_url, candidate_image), base_url)
                if cover_url:
                    return cover_url
    return ""


def _parse_json_feed_items(payload: dict, source_url: str) -> list[dict]:
    max_items = int(settings.source_max_items)
    if max_items <= 0:
        return []
    raw_items = payload.get("items") if isinstance(payload, dict) else None
    if not isinstance(raw_items, list):
        return []
    feed_author = _json_feed_author(payload)
    base_url = (
        metadata_url(source_url)
        or metadata_url(payload.get("feed_url"))
        or metadata_url(payload.get("home_page_url"))
    )
    entry_scan_limit = max(max_items, 50)
    html_item_probe_limit = max(max_items, 2)
    prepared_entries = []
    has_roundup_entries = False
    is_editorial_feed = any(
        _is_editorial_source(candidate)
        for candidate in (
            source_url,
            base_url,
            str(payload.get("feed_url") or ""),
            str(payload.get("home_page_url") or ""),
        )
        if candidate
    )

    for entry in raw_items:
        if not isinstance(entry, dict):
            continue
        if len(prepared_entries) >= entry_scan_limit:
            break
        raw_title = entry.get("title")
        title = _clean_text(raw_title, 500) if isinstance(raw_title, str) else ""
        if not title:
            continue
        resolved_url = _json_feed_item_url(entry.get("url"), base_url)
        resolved_external_url = _json_feed_item_url(entry.get("external_url"), base_url)
        item_source_url = resolved_url or resolved_external_url or metadata_url(source_url)
        entry_parse_url = item_source_url or base_url
        if not is_editorial_feed and _is_editorial_source(entry_parse_url):
            is_editorial_feed = True
        has_explicit_fields = _json_entry_has_explicit_book_fields(entry)
        extracted_books: list[dict] = []
        if not has_explicit_fields:
            extracted_books = _parse_entry_html_books(
                (entry.get("content_html"), entry.get("summary")),
                entry_parse_url,
                feed_url=base_url,
                max_items=html_item_probe_limit,
            )
            if len(extracted_books) > 1:
                has_roundup_entries = True
        prepared_entries.append(
            (
                entry,
                item_source_url,
                entry_parse_url,
                resolved_external_url,
                has_explicit_fields,
                extracted_books,
            )
        )

    skip_unattributed_headlines = has_roundup_entries or is_editorial_feed
    items: list[dict] = []
    for (
        entry,
        item_source_url,
        entry_parse_url,
        resolved_external_url,
        has_explicit_fields,
        extracted_books,
    ) in prepared_entries:
        if len(items) >= max_items:
            break
        genres = _json_feed_entry_genres(entry)
        if extracted_books:
            is_single_book_entry = len(extracted_books) == 1
            entry_cover = _json_feed_entry_cover_url(entry, base_url) if is_single_book_entry else ""
            entry_description = _json_feed_description(entry) if is_single_book_entry else ""
            external_isbns = (
                isbn_parts_from_source((), resolved_external_url)
                if is_single_book_entry and resolved_external_url
                else ("", "")
            )
            for book in extracted_books:
                merged_book = dict(book)
                if not merged_book.get("genres") and genres:
                    merged_book["genres"] = list(genres)
                if is_single_book_entry:
                    if not merged_book.get("cover_url") and entry_cover:
                        merged_book["cover_url"] = entry_cover
                    if not merged_book.get("description") and entry_description:
                        merged_book["description"] = entry_description
                    if not merged_book.get("isbn13") and not merged_book.get("isbn10"):
                        merged_book = _with_source_isbn(merged_book, external_isbns)
                _merge_book_item(items, merged_book, entry_parse_url)
                if len(items) >= max_items:
                    break
            continue

        title, author, split_release_date, is_attributed = _resolve_json_entry_title_and_author(
            entry,
            feed_author,
            entry_parse_url,
            allow_byline=not skip_unattributed_headlines,
        )
        if not title:
            continue
        if skip_unattributed_headlines and not is_attributed and not has_explicit_fields:
            continue
        cover_url = _json_feed_entry_cover_url(entry, base_url)
        raw_published = entry.get("date_published")
        release_date, date_kind = _schema_release(
            raw_published if isinstance(raw_published, str) else ""
        )
        if not release_date and split_release_date:
            release_date = split_release_date
            date_kind = "day"
        item = _with_source_isbn(
            {
                "title": title,
                "author": author,
                "description": _json_feed_description(entry),
                "cover_url": cover_url,
                "source_url": item_source_url,
                "release_date": release_date,
                "date_kind": date_kind,
                "genres": genres,
            },
            [
                entry.get("isbn13"),
                entry.get("isbn10"),
                entry.get("isbn"),
                *isbn_parts_from_source((), resolved_external_url),
            ],
        )
        if skip_unattributed_headlines:
            _merge_book_item(items, item, entry_parse_url)
        else:
            items.append(item)
    return items[:max_items]


_SOURCE_TITLE_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _clean_source_title(value: object) -> str:
    if value is None or isinstance(value, (bool, int, float, dict, list, tuple)):
        return ""
    sanitized = _SOURCE_TITLE_CONTROL_RE.sub(" ", str(value))
    cleaned = _clean_xml_text(sanitized, 300)
    bounded = re.sub(r"\s+", " ", cleaned).strip()[:100].strip()
    return bounded if len(bounded) >= 2 else ""


def _extract_html_document_title(soup: BeautifulSoup) -> str:
    title_node = soup.find("title")
    if title_node is not None:
        title_text = _clean_source_title(title_node.get_text(" ", strip=True))
        if title_text:
            return title_text
    for selector in (
        'meta[property="og:title"]',
        'meta[name="twitter:title"]',
        'meta[property="og:site_name"]',
    ):
        meta_node = soup.select_one(selector)
        if meta_node is not None:
            meta_title = _clean_source_title(meta_node.get("content"))
            if meta_title:
                return meta_title
    h1_node = soup.find("h1")
    if h1_node is not None:
        h1_text = _clean_source_title(h1_node.get_text(" ", strip=True))
        if h1_text:
            return h1_text
    return ""


def parse_source_title(content: bytes, content_type: str, source_url: str = "") -> str:
    lowered_type = str(content_type or "").lower()
    if (
        "xml" in lowered_type
        or "rss" in lowered_type
        or "atom" in lowered_type
        or content.lstrip().startswith((b"<?xml", b"<rss", b"<feed", b"<rdf:"))
    ):
        feed = feedparser.parse(content)
        feed_meta = getattr(feed, "feed", None)
        raw_title = (
            feed_meta.get("title")
            if isinstance(feed_meta, dict)
            else getattr(feed_meta, "title", "")
        )
        return _clean_source_title(raw_title)
    if "json" in lowered_type or "javascript" in lowered_type:
        try:
            payload = json.loads(content.removeprefix(b"\xef\xbb\xbf"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return ""
        if _is_json_feed_payload(payload):
            return _clean_source_title(payload.get("title"))
        if _is_apple_source(source_url) and isinstance(payload, dict):
            feed = payload.get("feed", {})
            return _clean_source_title(
                _apple_value(feed, "title") if isinstance(feed, dict) else ""
            )
        if (
            _source_matches(source_url, "openlibrary.org")
            and isinstance(payload, dict)
            and isinstance(payload.get("works"), list)
        ):
            return _clean_source_title(payload.get("name"))
        if _source_matches(source_url, "api.nytimes.com") and isinstance(payload, dict):
            results = payload.get("results", {})
            if isinstance(results, dict):
                return _clean_source_title(
                    results.get("display_name") or results.get("list_name")
                )
        return ""
    json_feed = _decode_json_feed_bytes(content)
    if json_feed is not None:
        return _clean_source_title(json_feed.get("title"))
    soup = BeautifulSoup(content, "html.parser")
    return _extract_html_document_title(soup)


def _parse_book_items_with_html_soup(
    content: bytes,
    content_type: str,
    source_url: str,
    *,
    html_soup: BeautifulSoup | None = None,
) -> tuple[list[dict], BeautifulSoup | None]:
    _LAST_SOURCE_PARSE_TITLE.set("")
    lowered_type = str(content_type or "").lower()
    if (
        "xml" in lowered_type
        or "rss" in lowered_type
        or "atom" in lowered_type
        or content.lstrip().startswith((b"<?xml", b"<rss", b"<feed", b"<rdf:"))
    ):
        is_apple = _is_apple_source(source_url)
        apple_xml_images = _extract_apple_xml_images(content) if is_apple else []
        feed = feedparser.parse(content, sanitize_html=is_apple)
        feed_meta = getattr(feed, "feed", None)
        _LAST_SOURCE_PARSE_TITLE.set(
            _clean_source_title(
                feed_meta.get("title")
                if isinstance(feed_meta, dict)
                else getattr(feed_meta, "title", "")
            )
        )
        if is_apple:
            entries = [
                {**entry, "im:image": apple_xml_images[index]}
                if isinstance(entry, dict)
                and index < len(apple_xml_images)
                and apple_xml_images[index]
                else entry
                for index, entry in enumerate(feed.entries)
            ]
            return _parse_apple_entries(entries, source_url), None
        feed_header = getattr(feed, "feed", None)
        feed_link = (
            str(feed_header.get("link") or "")
            if isinstance(feed_header, dict)
            else ""
        )
        return _parse_xml_feed_items(feed.entries, source_url, feed_link=feed_link), None
    payloads = []
    soup = None
    if "json" in lowered_type or "javascript" in lowered_type:
        try:
            payloads = [json.loads(content.removeprefix(b"\xef\xbb\xbf"))]
        except (json.JSONDecodeError, UnicodeDecodeError):
            return [], None
        payload = payloads[0]
        if _is_json_feed_payload(payload):
            _LAST_SOURCE_PARSE_TITLE.set(_clean_source_title(payload.get("title")))
            return _parse_json_feed_items(payload, source_url), None
        if _is_apple_source(source_url) and isinstance(payload, dict):
            feed = payload.get("feed", {})
            if isinstance(feed, dict):
                _LAST_SOURCE_PARSE_TITLE.set(
                    _clean_source_title(_apple_value(feed, "title"))
                )
            entries = feed.get("entry") if isinstance(feed, dict) else None
            if not isinstance(entries, list) or not entries:
                entries = feed.get("results", []) if isinstance(feed, dict) else []
            if not entries and isinstance(payload.get("results"), list):
                entries = payload["results"]
            return _parse_apple_entries(entries, source_url), None
        if (
            _source_matches(source_url, "openlibrary.org")
            and isinstance(payload, dict)
            and isinstance(payload.get("works"), list)
        ):
            _LAST_SOURCE_PARSE_TITLE.set(_clean_source_title(payload.get("name")))
            return _parse_open_library(payload, source_url), None
        if _source_matches(source_url, "api.nytimes.com") and isinstance(payload, dict):
            results = payload.get("results", {})
            if isinstance(results, dict):
                _LAST_SOURCE_PARSE_TITLE.set(
                    _clean_source_title(
                        results.get("display_name") or results.get("list_name")
                    )
                )
            return _parse_nytimes(payload, source_url), None
    else:
        json_feed = _decode_json_feed_bytes(content)
        if json_feed is not None:
            _LAST_SOURCE_PARSE_TITLE.set(_clean_source_title(json_feed.get("title")))
            return _parse_json_feed_items(json_feed, source_url), None
        if _is_goodreads_blog_source(source_url):
            _LAST_SOURCE_PARSE_TITLE.set(parse_source_title(content, content_type, source_url))
            return _parse_goodreads_blog(content, source_url), None
        if _source_matches(source_url, "goodreads.com", "/genres/") or _source_matches(source_url, "www.goodreads.com", "/genres/"):
            _LAST_SOURCE_PARSE_TITLE.set(parse_source_title(content, content_type, source_url))
            return _parse_goodreads_genre(content, source_url), None
        soup = html_soup if html_soup is not None else BeautifulSoup(content, "html.parser")
        _LAST_SOURCE_PARSE_TITLE.set(_extract_html_document_title(soup))
        for node in soup.select('script[type="application/ld+json"]'):
            try: payloads.append(json.loads(node.string or node.get_text() or "null"))
            except json.JSONDecodeError: continue
    items = _parse_jsonld_books(payloads, source_url)
    if soup is not None:
        for item in _parse_generic_html(soup, source_url):
            _merge_book_item(items, item, source_url)
            if len(items) >= settings.source_max_items:
                break
    return items[: settings.source_max_items], soup


def parse_book_items(content: bytes, content_type: str, source_url: str):
    items, _ = _parse_book_items_with_html_soup(content, content_type, source_url)
    return items


_DEFAULT_PARSE_BOOK_ITEMS = parse_book_items


async def enrich_book_metadata(items, *, feed_url: str | Iterable[str] = ""):
    """Fill summaries and publication dates while preserving source metadata."""

    # The batch-wide field selection and the requests must see the same items,
    # including when an importer provides a one-shot iterator.
    items = tuple(items or ())
    if not items:
        return []
    semaphore = asyncio.Semaphore(8)
    lookup_cache = {}
    google_books_api_key = ""
    if profile_database_path().exists():
        google_books_api_key, _source = await asyncio.to_thread(
            google_books_access.effective_api_key, read_setting=private_setting
        )
    resolve_params = inspect.signature(resolve_book_metadata).parameters
    accepts_extra = any(
        param.kind == inspect.Parameter.VAR_KEYWORD for param in resolve_params.values()
    )
    accepts_feed_url = "feed_url" in resolve_params or accepts_extra
    # All requests sharing this batch cache must ask for the same fields.
    include_catalog_ratings = bool(settings.community_ratings_enabled and any(
        item.get("_rating_provider") and item.get("_rating_provider_id") for item in items
    ))

    async with metadata_client() as client:
        async def enrich(item):
            async with semaphore:
                isbn13, isbn10 = _extract_isbn_parts_from_urls(
                    [item.get("isbn13"), item.get("isbn10"), item.get("isbn")],
                    item.get("source_url", ""),
                    *(item.get("_enabled_source_urls") or ()),
                )
                item_feed_url = item.get("_feed_url") or feed_url
                resolve_kwargs = {}
                if accepts_feed_url and item_feed_url:
                    resolve_kwargs["feed_url"] = item_feed_url
                if include_catalog_ratings and ("include_catalog_ratings" in resolve_params or accepts_extra):
                    resolve_kwargs["include_catalog_ratings"] = True
                if item.get("_rating_provider") and ("rating_provider" in resolve_params or accepts_extra):
                    resolve_kwargs["rating_provider"] = item["_rating_provider"]
                    resolve_kwargs["rating_provider_id"] = item.get("_rating_provider_id", "")
                metadata = await resolve_book_metadata(
                    item["title"],
                    item.get("author", "Unknown author"),
                    item.get("cover_url", ""),
                    item.get("source_url", ""),
                    item.get("description", ""),
                    item.get("release_date", ""),
                    item.get("genres", []),
                    client=client,
                    lookup_cache=lookup_cache,
                    expected_provider=item.get("_expected_provider", ""),
                    expected_provider_id=item.get("_expected_provider_id", ""),
                    isbn13=isbn13,
                    isbn10=isbn10,
                    prefer_isbn_cover=bool(isbn13 or isbn10),
                    google_books_api_key=google_books_api_key,
                    prefer_catalog_synopsis=bool(item.get("_prefer_catalog_synopsis")),
                    **resolve_kwargs,
                )
                enriched = {**item, "cover_url": metadata["cover_url"]}
                enriched.pop("_catalog_rating", None)
                if item.get("_rating_provider") and "_catalog_rating" in metadata:
                    enriched["_catalog_rating"] = metadata["_catalog_rating"]
                resolved_title = _clean_text(
                    metadata.get("resolved_title") or metadata.get("catalog_title") or "",
                    500,
                )
                if resolved_title and not _clean_text(enriched.get("title") or "", 500):
                    enriched["title"] = resolved_title
                resolved_author = _clean_text(metadata.get("resolved_author") or "", 300)
                if resolved_author and (
                    not _clean_text(enriched.get("author") or "", 300)
                    or _UNKNOWN_SOURCE_AUTHOR_RE.fullmatch(
                        _clean_text(enriched.get("author") or "", 300)
                    )
                ):
                    enriched["author"] = resolved_author
                if isbn13:
                    enriched["isbn13"] = isbn13
                if isbn10:
                    enriched["isbn10"] = isbn10
                if not enriched.get("description") and metadata["description"]:
                    enriched["description"] = metadata["description"]
                if not enriched.get("opening_sentence") and metadata.get("opening_sentence"):
                    enriched["opening_sentence"] = _clean_metadata_text(metadata.get("opening_sentence"), 1500)
                if not enriched.get("preview_url") and metadata.get("preview_url"):
                    enriched["preview_url"] = validate_preview_url(metadata.get("preview_url"))
                if not enriched.get("release_date") and metadata["release_date"]:
                    enriched["release_date"] = metadata["release_date"]
                    enriched["date_kind"] = metadata.get("date_kind") or "day"
                elif enriched.get("release_date") and not enriched.get("date_kind"):
                    enriched["date_kind"] = "source"
                enriched["genres"] = normalize_subjects(
                    normalize_subjects(enriched.get("genres", []), limit=METADATA_GENRE_LIMIT)
                    + normalize_subjects(metadata.get("genres", []), limit=METADATA_GENRE_LIMIT),
                    limit=METADATA_GENRE_LIMIT,
                )
                enriched["setting_places"] = normalize_setting_facets(
                    normalize_setting_facets(
                        enriched.get("setting_places", []),
                        limit=METADATA_SETTING_PLACE_LIMIT,
                    )
                    + normalize_setting_facets(
                        metadata.get("setting_places", []),
                        limit=METADATA_SETTING_PLACE_LIMIT,
                    ),
                    limit=METADATA_SETTING_PLACE_LIMIT,
                )
                enriched["setting_periods"] = normalize_setting_facets(
                    normalize_setting_facets(
                        enriched.get("setting_periods", []),
                        limit=METADATA_SETTING_PERIOD_LIMIT,
                    )
                    + normalize_setting_facets(
                        metadata.get("setting_periods", []),
                        limit=METADATA_SETTING_PERIOD_LIMIT,
                    ),
                    limit=METADATA_SETTING_PERIOD_LIMIT,
                )
                resolved_page_count = parse_page_count(metadata.get("page_count"))
                if parse_page_count(enriched.get("page_count")) is None and resolved_page_count is not None:
                    enriched["page_count"] = resolved_page_count
                if normalize_ddc(enriched.get("ddc")) is None and normalize_ddc(metadata.get("ddc")) is not None:
                    enriched["ddc"] = normalize_ddc(metadata.get("ddc"))
                if normalize_lcc(enriched.get("lcc")) is None and normalize_lcc(metadata.get("lcc")) is not None:
                    enriched["lcc"] = normalize_lcc(metadata.get("lcc"))
                enriched["_metadata_provider"] = metadata.get("provider", "")
                enriched["_metadata_provider_id"] = metadata.get("provider_id", "")
                enriched["_metadata_work_id"] = metadata.get("work_id", "")
                enriched["_metadata_title_match"] = metadata.get("title_match", 0.0)
                enriched["_metadata_author_match"] = metadata.get("author_match", 0.0)
                for field in ("description", "genres", "cover", "release_date"):
                    provider_field = "cover_url" if field == "cover" else field
                    enriched[f"_{provider_field}_provider"] = (
                        metadata.get(f"{field}_provider")
                        or item.get(f"_{provider_field}_provider", "")
                    )
                    enriched[f"_{provider_field}_provider_id"] = (
                        metadata.get(f"{field}_provider_id")
                        or item.get(f"_{provider_field}_provider_id", "")
                    )
                enriched["_description_candidate"] = metadata.get("description_candidate")
                catalog_provenance = metadata.get("metadata_provenance", {})
                prior_provenance = item.get("_metadata_provenance", {})
                if isinstance(prior_provenance, dict) and isinstance(catalog_provenance, dict):
                    fields = dict(prior_provenance.get("fields", {}))
                    fields.update(catalog_provenance.get("fields", {}))
                    payloads = list(prior_provenance.get("source_payloads", []))
                    payload_keys = {
                        (entry.get("provider"), entry.get("provider_id"))
                        for entry in payloads
                        if isinstance(entry, dict)
                    }
                    payloads.extend(
                        entry
                        for entry in catalog_provenance.get("source_payloads", [])
                        if isinstance(entry, dict)
                        and (entry.get("provider"), entry.get("provider_id")) not in payload_keys
                    )
                    enriched["_metadata_provenance"] = {
                        **prior_provenance,
                        **catalog_provenance,
                        "fields": fields,
                        "source_payloads": payloads,
                    }
                else:
                    enriched["_metadata_provenance"] = catalog_provenance or prior_provenance
                return enriched

        return await asyncio.gather(*(enrich(item) for item in items))


def _extract_isbn_parts_from_urls(
    raw_values: Sequence[object],
    *source_urls: object,
) -> tuple[str, str]:
    seen: set[str] = set()
    urls = [
        cleaned
        for raw_url in source_urls
        if (cleaned := str(raw_url or "").strip()) and not (cleaned in seen or seen.add(cleaned))
    ]
    if not urls:
        return isbn_parts_from_source(raw_values, "")
    isbn13, isbn10 = isbn_parts_from_source(raw_values, urls[0])
    if isbn13 or isbn10:
        return isbn13, isbn10
    for extra_url in urls[1:]:
        isbn13, isbn10 = isbn_parts_from_source((), extra_url)
        if isbn13 or isbn10:
            return isbn13, isbn10
    return "", ""


def _extract_openlibrary_work_id_from_urls(
    item: Mapping[str, object] | None,
    *source_urls: object,
) -> str:
    if item is not None:
        direct = book_openlibrary_work_id(item)
        if direct:
            return direct
    for raw_url in source_urls:
        cleaned = str(raw_url or "").strip()
        if not cleaned:
            continue
        work_id = book_openlibrary_work_id({"source_url": cleaned})
        if work_id:
            return work_id
    return ""


def _is_single_penguin_random_house_book_url(value: object) -> bool:
    try:
        parsed = urlparse(str(value or ""))
        host = (parsed.hostname or "").casefold().rstrip(".")
        port = parsed.port
    except ValueError:
        return False
    return bool(
        parsed.scheme == "https"
        and host in PENGUIN_RANDOM_HOUSE_HOSTS
        and port in (None, 443)
        and not parsed.username
        and not parsed.password
        and re.match(r"^/books/\d+(?:/|$)", parsed.path)
    )


def _first_penguin_random_house_book_url(
    value: object,
    extra_urls: Iterable[object] = (),
) -> str:
    candidates: list[object] = []
    if isinstance(value, Mapping):
        candidates.append(value.get("source_url", ""))
        enabled_urls = value.get("_enabled_source_urls")
        if isinstance(enabled_urls, Iterable) and not isinstance(enabled_urls, (str, bytes)):
            candidates.extend(enabled_urls)
    elif isinstance(value, Iterable) and not isinstance(value, (str, bytes)):
        candidates.extend(value)
    else:
        candidates.append(value)
    candidates.extend(extra_urls)
    seen: set[str] = set()
    for raw_url in candidates:
        cleaned = str(raw_url or "").strip()
        if not cleaned or cleaned in seen:
            continue
        seen.add(cleaned)
        if _is_single_penguin_random_house_book_url(cleaned):
            return cleaned
    return ""


def _penguin_random_house_book_url(value):
    """Accept only HTTPS Penguin Random House product pages for detail fetches."""

    return bool(_first_penguin_random_house_book_url(value))


def _load_enabled_candidate_source_urls_for_ids(
    candidate_ids: Sequence[int],
    *,
    con=None,
) -> dict[int, list[str]]:
    unique_ids = list(dict.fromkeys(int(cid) for cid in candidate_ids))
    if not unique_ids or not has_candidate_sources_table(con):
        return {}
    by_id: dict[int, list[str]] = {}
    for start in range(0, len(unique_ids), 400):
        batch = unique_ids[start : start + 400]
        placeholders = ",".join("?" for _ in batch)
        sql = (
            "SELECT cs.candidate_id, cs.source_url "
            "FROM candidate_sources cs "
            "JOIN sources s ON s.id = cs.source_id "
            f"WHERE cs.candidate_id IN ({placeholders}) AND s.enabled = 1 AND cs.source_url != '' "
            f"ORDER BY cs.candidate_id ASC, {_CANDIDATE_SOURCE_PRIORITY_ORDER}"
        )
        fetched = (
            [dict(record) for record in con.execute(sql, batch).fetchall()]
            if con is not None
            else rows(sql, tuple(batch))
        )
        for record in fetched:
            cid = int(record["candidate_id"])
            url = str(record.get("source_url") or "").strip()
            if url:
                bucket = by_id.setdefault(cid, [])
                if url not in bucket:
                    bucket.append(url)
    return by_id


def _penguin_random_house_page_metadata_from_soup(
    soup: BeautifulSoup, source_url
) -> dict:
    if not _penguin_random_house_book_url(source_url):
        return {}
    description_node = (
        soup.select_one("#book-description-copy .copy-height")
        or soup.select_one("#book-description-copy")
        or soup.select_one(".book-description-content .drawer-copy-text")
    )
    description = _clean_text(description_node, 4000) if description_node else ""
    if not description:
        description_meta = (
            soup.select_one('meta[itemprop="description"]')
            or soup.select_one('meta[property="og:description"]')
            or soup.select_one('meta[name="description"]')
        )
        if description_meta:
            description = _clean_text(description_meta.get("content", ""), 4000)
    isbn_value = ""
    tealium_node = soup.select_one('meta[name="Tealium"]')
    isbn_node = soup.select_one('meta[name="twitter:text:isbn"]')
    if isbn_node:
        isbn_value = isbn_node.get("content", "")
    if not isbn_value and tealium_node:
        isbn_value = tealium_node.get("data-book-isbn", "")
    isbn13, isbn10 = isbn_parts(isbn_value)
    return {
        "title": tealium_node.get("data-book-title", "") if tealium_node else "",
        "author": tealium_node.get("data-book-authors", "") if tealium_node else "",
        "description": description,
        "isbn13": isbn13,
        "isbn10": isbn10,
    }


def _penguin_random_house_page_metadata(content, source_url):
    """Extract the full description drawer and selected-edition ISBN from PRH."""

    if not _penguin_random_house_book_url(source_url):
        return {}
    soup = BeautifulSoup(content, "html.parser")
    return _penguin_random_house_page_metadata_from_soup(soup, source_url)


_DEFAULT_PENGUIN_RANDOM_HOUSE_PAGE_METADATA = _penguin_random_house_page_metadata


def _parse_penguin_random_house_product_items(content, content_type, source_url):
    html_soup = None
    if parse_book_items is _DEFAULT_PARSE_BOOK_ITEMS:
        detail_items, html_soup = _parse_book_items_with_html_soup(
            content, content_type, source_url
        )
    else:
        detail_items = parse_book_items(content, content_type, source_url)
    if (
        html_soup is not None
        and _penguin_random_house_page_metadata
        is _DEFAULT_PENGUIN_RANDOM_HOUSE_PAGE_METADATA
    ):
        page_metadata = _penguin_random_house_page_metadata_from_soup(
            html_soup, source_url
        )
    else:
        page_metadata = _penguin_random_house_page_metadata(content, source_url)
    if not detail_items and page_metadata.get("title") and page_metadata.get("author"):
        detail_items = [{**page_metadata, "source_url": source_url}]
    for detail in detail_items:
        for field in ("description", "isbn13", "isbn10"):
            if not detail.get(field) and page_metadata.get(field):
                detail[field] = page_metadata[field]
    return detail_items


async def _load_penguin_random_house_product_items(source_url, client=None):
    """Fetch and parse one allowlisted publisher page with its page metadata."""

    if not _penguin_random_house_book_url(source_url):
        return []
    content, content_type = await fetch_bytes(source_url, client=client)
    return await _run_in_source_parse_worker(
        _parse_penguin_random_house_product_items,
        content,
        content_type,
        source_url,
    )


def _penguin_random_house_item_matches(item, detail):
    wanted = book_identity_match_keys(item.get("title", ""), item.get("author", ""))
    if not wanted or not (wanted & book_identity_match_keys(detail.get("title", ""), detail.get("author", ""))):
        return False
    supplied_isbn = item.get("isbn13") or item.get("isbn10") or item.get("isbn")
    if not supplied_isbn:
        return True
    returned_isbns = [detail.get("isbn13"), detail.get("isbn10"), detail.get("isbn")]
    wanted13, wanted10 = isbn_parts(supplied_isbn)
    return _returned_identifiers_match_read(returned_isbns, wanted13, wanted10)


async def resolve_penguin_random_house_product_description(item, client=None):
    """Resolve a description from the exact linked PRH product page.

    When the candidate has an ISBN, the product page must return that same
    ISBN as well as a matching title and author. The result carries the field
    provenance needed by private pilot cards and metadata storage.
    """

    if not (item.get("title") and item.get("author")):
        return {}
    source_url = _first_penguin_random_house_book_url(item)
    if not source_url and profile_database_path().exists():
        def _lookup_stored_prh_urls() -> list[str]:
            try:
                if item.get("id") is not None:
                    cid = int(item["id"])
                    return _load_enabled_candidate_source_urls_for_ids([cid]).get(cid, [])
                key = normalize_key(item.get("title", ""), item.get("author", ""))
                found = row("SELECT id FROM candidates WHERE normalized_key=?", (key,))
                if not found:
                    return []
                cid = int(found["id"])
                return _load_enabled_candidate_source_urls_for_ids([cid]).get(cid, [])
            except sqlite3.OperationalError:
                return []

        source_url = _first_penguin_random_house_book_url(
            (),
            await asyncio.to_thread(_lookup_stored_prh_urls),
        )
    if not source_url:
        return {}
    detail_items = await _load_penguin_random_house_product_items(source_url, client=client)
    matches = [
        detail for detail in detail_items
        if _penguin_random_house_item_matches(item, detail)
        and _clean_text(detail.get("description"), 4000)
    ]
    if not matches:
        return {}
    detail = max(
        matches,
        key=lambda value: (
            len(_clean_text(value.get("description"), 4000)),
            bool(value.get("isbn13") or value.get("isbn10")),
        ),
    )
    parsed_url = urlparse(source_url)
    provider_id = f"https://{parsed_url.netloc}{parsed_url.path}"
    description = _clean_text(detail.get("description"), 4000)
    identifiers = [
        value for value in (detail.get("isbn13"), detail.get("isbn10")) if value
    ]
    payload = {
        "title": str(detail.get("title") or item.get("title") or "")[:500],
        "authors": [str(detail.get("author") or item.get("author") or "")[:300]],
        "description": description,
        "identifiers": identifiers,
    }
    return {
        "description": description,
        "isbn13": str(detail.get("isbn13") or ""),
        "isbn10": str(detail.get("isbn10") or ""),
        "provider": "penguinrandomhouse",
        "provider_id": provider_id,
        "kind": "publisher_product",
        "source_field": "description",
        "source_payload": payload,
    }


async def enrich_penguin_random_house_items(items):
    """Follow PRH product links for publisher descriptions, ISBNs, and covers.

    The new-releases page lists a book and author but leaves the full
    description and ISBN on the linked product page. ``parse_book_items``
    reads the product's structured identity; this adds a bounded,
    host-restricted detail fetch for the description drawer and only merges
    metadata when the page identifies the same book and author.
    """

    if not items:
        return []
    eligible_items = [
        item
        for item in items
        if item.get("title") and item.get("author")
    ]
    if not eligible_items:
        return items
    book_keys = list(
        dict.fromkeys(
            normalize_key(item.get("title", ""), item.get("author", ""))
            for item in eligible_items
        )
    )
    existing_metadata = {}
    stored_urls_by_key: dict[str, list[str]] = {}
    has_direct_prh = any(_penguin_random_house_book_url(item) for item in eligible_items)
    if book_keys and (has_direct_prh or profile_database_path().exists()):
        def _load_existing_prh_context() -> tuple[dict[str, dict], dict[str, list[str]]]:
            metadata_by_key: dict[str, dict] = {}
            id_to_key: dict[int, str] = {}
            try:
                for start in range(0, len(book_keys), 400):
                    key_batch = book_keys[start : start + 400]
                    placeholders = ",".join("?" for _ in key_batch)
                    for record in rows(
                        "SELECT id,normalized_key,description,cover_url FROM candidates "
                        f"WHERE normalized_key IN ({placeholders})",
                        tuple(key_batch),
                    ):
                        nkey = str(record["normalized_key"])
                        cid = int(record["id"])
                        id_to_key[cid] = nkey
                        metadata_by_key[nkey] = {
                            "description": record.get("description", ""),
                            "cover_url": record.get("cover_url", ""),
                        }
                urls_by_id = _load_enabled_candidate_source_urls_for_ids(list(id_to_key))
                urls_by_key = {
                    id_to_key[cid]: urls
                    for cid, urls in urls_by_id.items()
                    if cid in id_to_key
                }
                return metadata_by_key, urls_by_key
            except sqlite3.OperationalError:
                return metadata_by_key, {}

        existing_metadata, stored_urls_by_key = await asyncio.to_thread(
            _load_existing_prh_context
        )

    def resolved_prh_url(item) -> str:
        key = normalize_key(item.get("title", ""), item.get("author", ""))
        return _first_penguin_random_house_book_url(
            item,
            stored_urls_by_key.get(key, ()),
        )

    candidate_items = [
        item
        for item in eligible_items
        if resolved_prh_url(item)
    ]
    if not candidate_items:
        return items

    def missing_detail_fields(item):
        existing = existing_metadata.get(
            normalize_key(item.get("title", ""), item.get("author", "")), {}
        )
        description_missing = not (
            _clean_text(item.get("description"), 4000)
            or _clean_text(existing.get("description"), 4000)
        )
        has_cover = any(
            cover and not is_weak_cover_url(cover)
            for cover in (item.get("cover_url"), existing.get("cover_url"))
        )
        return description_missing, not has_cover

    linked_items = [
        item
        for item in candidate_items
        if any(missing_detail_fields(item))
    ]
    if not linked_items:
        return items

    semaphore = asyncio.Semaphore(8)
    page_tasks = {}
    async with _source_client() as client:
        async def load_product_page(url):
            async with semaphore:
                try:
                    return await _load_penguin_random_house_product_items(url, client=client)
                except Exception:
                    # A single unavailable product page must not fail its feed.
                    return []

        async def enrich(item):
            if not (item.get("title") and item.get("author")):
                return item
            need_description, need_cover = missing_detail_fields(item)
            if not need_description and not need_cover:
                return item
            url = resolved_prh_url(item)
            if not url:
                return item
            task = page_tasks.get(url)
            if task is None:
                task = asyncio.create_task(load_product_page(url))
                page_tasks[url] = task
            detail_items = await task
            matches = [
                detail
                for detail in detail_items
                if _penguin_random_house_item_matches(item, detail)
            ]
            if not matches:
                return item
            detail = max(
                matches,
                key=lambda value: (
                    bool(_clean_text(value.get("description"), 4000)),
                    len(_clean_text(value.get("description"), 4000)),
                    bool(value.get("isbn13") or value.get("isbn10")),
                ),
            )
            enriched = dict(item)
            publisher_fields = {}
            for field in (
                "description",
                "cover_url",
                "isbn13",
                "isbn10",
                "release_date",
                "date_kind",
            ):
                if (
                    field == "description"
                    and need_description
                    and not enriched.get(field)
                    and detail.get(field)
                ):
                    enriched[field] = detail[field]
                    publisher_fields[field] = detail[field]
                elif (
                    field == "cover_url"
                    and need_cover
                    and detail.get(field)
                    and not is_weak_cover_url(detail[field])
                ):
                    enriched[field] = detail[field]
                elif field not in ("description", "cover_url") and not enriched.get(field) and detail.get(field):
                    enriched[field] = detail[field]
            enriched["genres"] = normalize_subjects(
                normalize_subjects(enriched.get("genres", []), limit=METADATA_GENRE_LIMIT)
                + normalize_subjects(detail.get("genres", []), limit=METADATA_GENRE_LIMIT),
                limit=METADATA_GENRE_LIMIT,
            )
            if publisher_fields:
                parsed_url = urlparse(url)
                provider_id = f"https://{parsed_url.netloc}{parsed_url.path}"
                payload = {
                    "title": str(detail.get("title") or item.get("title") or "")[:500],
                    "authors": [str(detail.get("author") or item.get("author") or "")[:300]],
                    "description": str(publisher_fields["description"])[:4000],
                    "identifiers": [
                        value for value in (detail.get("isbn13"), detail.get("isbn10")) if value
                    ],
                }
                provenance = dict(enriched.get("_metadata_provenance") or {})
                fields = dict(provenance.get("fields", {}))
                fields["description"] = {
                    "provider": "penguinrandomhouse",
                    "provider_id": provider_id,
                    "kind": "publisher_product",
                    "source_field": "description",
                }
                payloads = list(provenance.get("source_payloads", []))
                payloads.append({
                    "provider": "penguinrandomhouse",
                    "provider_id": provider_id,
                    "payload": payload,
                })
                enriched["_description_provider"] = "penguinrandomhouse"
                enriched["_description_provider_id"] = provider_id
                enriched["_metadata_provenance"] = {
                    **provenance,
                    "fetched_at": datetime.now(UTC).isoformat(timespec="seconds"),
                    "fields": fields,
                    "source_payloads": payloads,
                }
            return enriched

        return await asyncio.gather(*(enrich(item) for item in items))


def _normalize_stored_candidate_subject_ids() -> set[int]:
    candidates = rows("SELECT id,genres FROM candidates")
    updates: list[tuple[str, int]] = []
    updated_ids: set[int] = set()
    for candidate in candidates:
        raw_genres = candidate.get("genres")
        normalized_list = normalize_subjects(raw_genres, limit=METADATA_GENRE_LIMIT)
        existing_list = None
        if isinstance(raw_genres, str) and raw_genres.strip():
            try:
                parsed = json.loads(raw_genres)
            except ValueError:
                parsed = None
            if isinstance(parsed, list) and all(isinstance(entry, str) for entry in parsed):
                existing_list = parsed
        if existing_list is not None and existing_list == normalized_list:
            continue
        normalized = json.dumps(
            normalized_list,
            ensure_ascii=False,
            separators=(",", ":"),
        )
        if normalized != (raw_genres or "[]"):
            candidate_id = int(candidate["id"])
            updates.append((normalized, candidate_id))
            updated_ids.add(candidate_id)
    if updates:
        with transaction() as con:
            con.executemany(
                "UPDATE candidates SET genres=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
                updates,
            )
    return updated_ids


def _normalize_stored_candidate_catalog_date_ids() -> set[int]:
    candidates = rows(
        "SELECT id,release_date,date_kind FROM candidates "
        "WHERE date_kind='catalog' AND release_date IS NOT NULL AND TRIM(release_date)!=''"
    )
    updates: list[tuple[str, str, int]] = []
    updated_ids: set[int] = set()
    for candidate in candidates:
        canonical_date, precision = _publication_date(candidate.get("release_date"))
        if not canonical_date or not precision:
            # Keep malformed legacy text visible for manual/source review.
            continue
        try:
            parsed_date = date.fromisoformat(canonical_date)
        except ValueError:
            # In particular, reject year zero even though a year-only catalog
            # value can otherwise be expanded into an ISO-looking string.
            continue
        if not 1 <= parsed_date.year <= 9999:
            continue
        if (canonical_date, precision) != (candidate.get("release_date"), candidate.get("date_kind")):
            candidate_id = int(candidate["id"])
            updates.append((canonical_date, precision, candidate_id))
            updated_ids.add(candidate_id)
    if updates:
        with transaction() as con:
            con.executemany(
                "UPDATE candidates SET release_date=?,date_kind=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
                updates,
            )
    return updated_ids


def _persist_metadata_field_provenance(
    con,
    entity_type,
    entity_id,
    field,
    item,
    *,
    default_provider="",
    default_provider_id="",
    default_confidence=0.0,
):
    return persist_metadata_field_provenance(
        con,
        entity_type,
        entity_id,
        field,
        item,
        default_provider=default_provider,
        default_provider_id=default_provider_id,
        default_confidence=default_confidence,
    )


_TRANSIENT_METADATA_TRACE_STATUSES = frozenset(
    {
        "rate_limited",
        "server_error",
        "request_error",
        "timeout",
        "provider_unavailable",
    }
)


def _trace_failure_is_transient(trace: dict) -> bool:
    status = trace.get("status")
    if status in _TRANSIENT_METADATA_TRACE_STATUSES:
        return True
    if status in {"credential_error", "http_error"}:
        return False
    http_status = trace.get("http_status")
    return isinstance(http_status, int) and (
        http_status in {408, 429} or http_status >= 500
    )


def _candidate_metadata_retry_status(item: dict) -> str:
    provenance = item.get("_metadata_provenance")
    if not isinstance(provenance, dict):
        return ""
    traces = provenance.get("fetch_trace")
    if not isinstance(traces, list):
        return ""
    has_transient = False
    has_google_transient = False
    has_google_credential_error = False
    google_paused = False
    google_short_paused = False
    for trace in traces:
        if not isinstance(trace, dict):
            continue
        is_google = trace.get("provider") == "google_books"
        if trace.get("status") == google_books_access.PAUSED_STATUS:
            google_paused = True
        elif trace.get("status") == google_books_access.SHORT_PAUSED_STATUS:
            google_short_paused = True
        if _trace_failure_is_transient(trace):
            has_transient = True
            if is_google:
                has_google_transient = True
            continue
        http_status = trace.get("http_status")
        if is_google and (
            trace.get("status") == "credential_error"
            or (isinstance(http_status, int) and http_status in {400, 401, 403})
        ):
            has_google_credential_error = True
    if has_google_transient:
        return "google_books_transient"
    if has_transient:
        return "transient"
    if has_google_credential_error:
        return "google_books_error"
    if google_paused:
        return google_books_access.PAUSED_RETRY_STATUS
    if google_short_paused:
        return google_books_access.SHORT_PAUSED_RETRY_STATUS
    return ""


def _is_apple_candidate_url(value) -> bool:
    return any(
        _source_matches(str(value or ""), host)
        for host in (
            "itunes.apple.com",
            "geo.itunes.apple.com",
            "rss.marketingtools.apple.com",
            "books.apple.com",
        )
    )


def _corrupted_apple_candidate_ids() -> set[int]:
    """Identify candidates holding Apple price-table blurbs with source-only provenance."""

    suspect_rows = rows(
        "SELECT id,description,source_id,source_url FROM candidates "
        "WHERE description LIKE '%Genre:%' AND description LIKE '%Price:%'"
    )
    if not suspect_rows:
        return set()
    apple_source_ids = {
        int(source["id"])
        for source in rows("SELECT id,url FROM sources")
        if _is_apple_source(source.get("url", ""))
    }
    corrupted: set[int] = set()
    for candidate in suspect_rows:
        cid = int(candidate["id"])
        if not _is_apple_price_table_text(candidate.get("description", "")):
            continue
        prov_rows = rows(
            "SELECT provider,provider_id FROM metadata_field_provenance "
            "WHERE entity_type='candidate' AND entity_id=? AND field='description'",
            (cid,),
        )
        if not prov_rows:
            continue
        providers = {str(prov.get("provider") or "").strip().lower() for prov in prov_rows}
        if providers != {"source"}:
            continue
        prov_apple = any(
            str(prov.get("provider_id") or "").strip().isdigit()
            and int(str(prov["provider_id"]).strip()) in apple_source_ids
            for prov in prov_rows
        ) or any(
            _is_apple_candidate_url(prov.get("provider_id", ""))
            for prov in prov_rows
        )
        source_apple = (
            candidate.get("source_id") is not None
            and int(candidate["source_id"]) in apple_source_ids
        )
        link_apple = _is_apple_candidate_url(candidate.get("source_url", ""))
        linked_source_apple = False
        if not (prov_apple or source_apple or link_apple) and apple_source_ids:
            marks = ",".join("?" for _ in apple_source_ids)
            linked_source_apple = bool(
                row(
                    f"SELECT 1 FROM candidate_sources WHERE candidate_id=? AND source_id IN ({marks}) LIMIT 1",
                    (cid, *apple_source_ids),
                )
            )
        if prov_apple or source_apple or link_apple or linked_source_apple:
            corrupted.add(cid)
    return corrupted


def _repair_corrupted_apple_candidate_descriptions() -> set[int]:
    """Clear Apple price-table blurbs and reset metadata_checked_at for catalog backfill."""

    corrupted_ids = sorted(_corrupted_apple_candidate_ids())
    if not corrupted_ids:
        return set()
    with transaction() as con:
        for cid in corrupted_ids:
            con.execute(
                "UPDATE candidates SET description='',updated_at=CURRENT_TIMESTAMP WHERE id=?",
                (cid,),
            )
            con.execute(
                "DELETE FROM metadata_field_provenance "
                "WHERE entity_type='candidate' AND entity_id=? AND field='description' AND provider='source'",
                (cid,),
            )
            con.execute(
                "UPDATE candidate_quality SET metadata_checked_at=NULL,metadata_retry_status='',"
                "updated_at=CURRENT_TIMESTAMP WHERE candidate_id=?",
                (cid,),
            )
    return set(corrupted_ids)


def _description_extends_stored_prefix(stored: str, incoming: str) -> bool:
    stored_clean = re.sub(r"\s+", " ", str(stored or "")).strip()
    incoming_clean = re.sub(r"\s+", " ", str(incoming or "")).strip()
    if not stored_clean or not incoming_clean or len(incoming_clean) <= len(stored_clean):
        return False
    if incoming_clean.startswith(stored_clean):
        return True
    prefix = re.sub(r"(?:\s*(?:\.\.\.|…))+\s*$", "", stored_clean).strip()
    return bool(prefix) and prefix != stored_clean and incoming_clean.startswith(prefix)


def candidate_metadata_refresh_remaining(
    retry_days: int = CANDIDATE_METADATA_RETRY_DAYS,
    *,
    now: datetime | None = None,
) -> int:
    """Count accepted candidates due for a sparse-field or version refresh."""

    reference_time = now or datetime.now(UTC)
    if reference_time.tzinfo is None:
        reference_time = reference_time.replace(tzinfo=UTC)
    retry_before = (
        reference_time - timedelta(days=max(1, int(retry_days)))
    ).isoformat(timespec="seconds")
    cover_retry_days = min(
        max(1, int(retry_days)), CANDIDATE_METADATA_COVER_RETRY_DAYS
    )
    cover_retry_before = (
        reference_time - timedelta(days=cover_retry_days)
    ).isoformat(timespec="seconds")
    transient_retry_before = (
        reference_time - timedelta(hours=CANDIDATE_METADATA_TRANSIENT_RETRY_HOURS)
    ).isoformat(timespec="seconds")
    corrupted_ids = sorted(_corrupted_apple_candidate_ids())
    corrupted_clause = (
        f" OR c.id IN ({','.join('?' for _ in corrupted_ids)})"
        if corrupted_ids
        else ""
    )
    result = row(
        f"""SELECT COUNT(*) AS count FROM candidates c
        JOIN candidate_quality q ON q.candidate_id=c.id
        WHERE c.status!='rejected' AND q.quality_status='accepted'
          AND (
            q.metadata_version!=?
            OR c.cover_url='' OR c.cover_url LIKE '%/b/isbn/%'
            OR c.cover_url LIKE 'https://placehold.co/%'
            OR c.description='' OR c.release_date IS NULL
            OR CASE WHEN json_valid(c.genres) THEN json_array_length(c.genres) ELSE 0 END=0{corrupted_clause}
          )
          AND (
            q.metadata_version!=?
            OR q.metadata_checked_at IS NULL
            OR q.metadata_checked_at<=CASE
              WHEN q.metadata_retry_status IN ('transient','google_books_transient') THEN ?
              WHEN q.metadata_retry_status='google_books_paused' THEN ?
              WHEN q.metadata_retry_status='google_books_rate_limited' THEN ?
              WHEN c.cover_url='' OR c.cover_url LIKE '%/b/isbn/%'
                OR c.cover_url LIKE 'https://placehold.co/%'
              THEN ? ELSE ? END{corrupted_clause}
          )""",
        (
            METADATA_NORMALIZATION_VERSION,
            *corrupted_ids,
            METADATA_NORMALIZATION_VERSION,
            transient_retry_before,
            google_books_access.last_quota_reset(reference_time).isoformat(timespec="seconds"),
            google_books_access.short_pause_retry_before(reference_time).isoformat(
                timespec="seconds"
            ),
            cover_retry_before,
            retry_before,
            *corrupted_ids,
        ),
    )
    return int(result["count"] if result else 0)


def candidate_untagged_and_awaiting_metadata_refresh(
    candidate_row,
    *,
    now: datetime | None = None,
    retry_days: int = CANDIDATE_METADATA_RETRY_DAYS,
) -> bool:
    """Return True when an accepted candidate has no stored genres and is due for ``refresh_missing_candidate_metadata``."""

    if str(candidate_row.get("status") or "") == "rejected":
        return False
    if str(candidate_row.get("quality_status") or "") != "accepted":
        return False
    if _stored_genre_values(candidate_row.get("genres")):
        return False
    if str(candidate_row.get("metadata_version") or "") != METADATA_NORMALIZATION_VERSION:
        return True
    checked_at_raw = str(candidate_row.get("metadata_checked_at") or "").strip()
    if not checked_at_raw:
        return True
    reference_time = now or datetime.now(UTC)
    if reference_time.tzinfo is None:
        reference_time = reference_time.replace(tzinfo=UTC)
    retry_status = str(candidate_row.get("metadata_retry_status") or "")
    cover_url = str(candidate_row.get("cover_url") or "")
    if retry_status in {"transient", "google_books_transient"}:
        cutoff = (
            reference_time - timedelta(hours=CANDIDATE_METADATA_TRANSIENT_RETRY_HOURS)
        ).isoformat(timespec="seconds")
    elif retry_status == google_books_access.PAUSED_RETRY_STATUS:
        cutoff = google_books_access.last_quota_reset(reference_time).isoformat(
            timespec="seconds"
        )
    elif retry_status == google_books_access.SHORT_PAUSED_RETRY_STATUS:
        cutoff = google_books_access.short_pause_retry_before(reference_time).isoformat(
            timespec="seconds"
        )
    elif (
        not cover_url
        or "/b/isbn/" in cover_url
        or cover_url.startswith("https://placehold.co/")
    ):
        cover_days = min(max(1, int(retry_days)), CANDIDATE_METADATA_COVER_RETRY_DAYS)
        cutoff = (reference_time - timedelta(days=cover_days)).isoformat(
            timespec="seconds"
        )
    else:
        cutoff = (
            reference_time - timedelta(days=max(1, int(retry_days)))
        ).isoformat(timespec="seconds")
    return checked_at_raw <= cutoff


def _prepare_missing_candidate_metadata_inputs(
    reference_time: datetime,
) -> tuple[set[int], list[dict], list[dict]]:
    repaired_ids = (
        _normalize_stored_candidate_subject_ids()
        | _normalize_stored_candidate_catalog_date_ids()
        | _repair_corrupted_apple_candidate_descriptions()
    )

    candidates = rows(
        "SELECT c.id,c.title,c.author,c.description,c.cover_url,c.source_url,c.release_date,c.date_kind,c.genres,c.page_count,"
        "COALESCE(s.url,'') AS _feed_url,"
        "c.isbn13 AS _candidate_isbn13,c.isbn10 AS _candidate_isbn10,"
        "COALESCE(NULLIF(c.isbn13,''),NULLIF(q.isbn13,''),'') AS isbn13,"
        "COALESCE(NULLIF(c.isbn10,''),NULLIF(q.isbn10,''),'') AS isbn10,"
        "q.provider AS _expected_provider,q.provider_id AS _expected_provider_id,"
        "q.provider AS _rating_provider,q.provider_id AS _rating_provider_id,"
        "q.work_id AS _rating_work_id,q.openlibrary_work_id AS _rating_openlibrary_work_id,"
        "q.catalog_rating AS _existing_catalog_rating,q.audited_at AS _rating_audited_at,"
        "q.metadata_checked_at AS _rating_checked_at,q.flags_json AS _rating_flags,"
        "q.metadata_provider AS _legacy_metadata_provider,"
        "q.metadata_provider_id AS _legacy_metadata_provider_id,"
        "q.metadata_version AS _metadata_version,"
        "COALESCE(q.setting_places,'[]') AS _existing_setting_places,"
        "COALESCE(q.setting_periods,'[]') AS _existing_setting_periods,"
        "COALESCE(q.opening_sentence,'') AS _existing_opening_sentence,"
        "COALESCE(q.preview_url,'') AS _existing_preview_url "
        "FROM candidates c "
        "LEFT JOIN sources s ON s.id=c.source_id "
        "JOIN candidate_quality q ON q.candidate_id=c.id "
        "WHERE c.status!='rejected' AND q.quality_status='accepted' AND ("
        "q.metadata_version!=? OR cover_url='' OR cover_url LIKE '%/b/isbn/%' "
        "OR cover_url LIKE 'https://placehold.co/%' OR description='' OR release_date IS NULL "
        "OR CASE WHEN json_valid(genres) THEN json_array_length(genres) ELSE 0 END=0) "
        "AND (q.metadata_version!=? OR q.metadata_checked_at IS NULL OR "
        "q.metadata_checked_at<=CASE "
        "WHEN q.metadata_retry_status IN ('transient','google_books_transient') THEN ? "
        "WHEN q.metadata_retry_status='google_books_paused' THEN ? "
        "WHEN q.metadata_retry_status='google_books_rate_limited' THEN ? "
        "WHEN c.cover_url='' OR c.cover_url LIKE '%/b/isbn/%' "
        "OR c.cover_url LIKE 'https://placehold.co/%' THEN ? ELSE ? END) "
        "ORDER BY CASE WHEN q.metadata_version!=? THEN 0 ELSE 1 END,"
        "q.metadata_checked_at ASC,c.score DESC,c.id LIMIT ?",
        (
            METADATA_NORMALIZATION_VERSION,
            METADATA_NORMALIZATION_VERSION,
            (
                reference_time
                - timedelta(hours=CANDIDATE_METADATA_TRANSIENT_RETRY_HOURS)
            ).isoformat(timespec="seconds"),
            google_books_access.last_quota_reset(reference_time).isoformat(timespec="seconds"),
            google_books_access.short_pause_retry_before(reference_time).isoformat(
                timespec="seconds"
            ),
            (
                reference_time
                - timedelta(days=CANDIDATE_METADATA_COVER_RETRY_DAYS)
            ).isoformat(timespec="seconds"),
            (
                reference_time
                - timedelta(days=CANDIDATE_METADATA_RETRY_DAYS)
            ).isoformat(timespec="seconds"),
            METADATA_NORMALIZATION_VERSION,
            CANDIDATE_METADATA_BATCH_SIZE,
        ),
    )
    if not candidates:
        return repaired_ids, [], []
    inputs = []
    for candidate in candidates:
        item = {**candidate, "genres": _stored_genre_values(candidate.get("genres"))}
        has_legacy_description = bool(
            candidate.get("description")
            and candidate.get("_legacy_metadata_provider")
            and not row(
                "SELECT 1 FROM metadata_field_provenance "
                "WHERE entity_type='candidate' AND entity_id=? AND field='description' LIMIT 1",
                (candidate["id"],),
            )
        )
        item["_legacy_description_upgrade"] = has_legacy_description
        if has_legacy_description:
            item["_expected_provider"] = candidate.get("_legacy_metadata_provider") or ""
            item["_expected_provider_id"] = candidate.get("_legacy_metadata_provider_id") or ""
            item["_prefer_catalog_synopsis"] = True
        inputs.append(item)
    return repaired_ids, candidates, inputs


def _persist_missing_candidate_metadata(
    candidates: list[dict],
    enriched: list[dict],
    reference_time: datetime,
) -> set[int]:
    changed_ids: set[int] = set()
    with transaction() as con:
        for previous, item in zip(candidates, enriched):
            snapshot = item.get("_catalog_rating")
            # Only an explicit null from the verified record can retire a
            # rating. On an outage or unrelated result there is no key.
            clearing = "_catalog_rating" in item and snapshot is None
            projection = {"title": previous["title"], "author": previous["author"]}
            attach_catalog_rating(projection, {
                "_catalog_rating": previous.get("_existing_catalog_rating") if clearing else snapshot,
                "quality_status": "accepted",
                "catalog_confidence": 1,
                "quality_provider": previous.get("_rating_provider"),
                "quality_provider_id": previous.get("_rating_provider_id"),
                "quality_work_id": previous.get("_rating_work_id"),
                "quality_openlibrary_work_id": previous.get("_rating_openlibrary_work_id"),
            })
            if projection.get("catalog_rating"):
                updated = con.execute(
                    """UPDATE candidate_quality SET catalog_rating=?,updated_at=CURRENT_TIMESTAMP
                    WHERE candidate_id=? AND quality_status='accepted' AND quality_score=1
                      AND provider=? AND provider_id=? AND work_id=? AND openlibrary_work_id=?
                      AND audited_at IS ? AND metadata_checked_at IS ?
                      AND flags_json IS ? AND json_valid(flags_json)
                      AND NOT EXISTS (SELECT 1 FROM json_each(
                          CASE WHEN json_valid(flags_json) THEN flags_json ELSE '[]' END
                      ) WHERE value='identifier_mismatch')
                      AND catalog_rating IS ? AND catalog_rating IS NOT ?
                      AND EXISTS (SELECT 1 FROM candidates c WHERE c.id=candidate_quality.candidate_id
                        AND c.status!='rejected' AND c.title=? AND c.author=?)""",
                    (snapshot, previous["id"], previous.get("_rating_provider"),
                     previous.get("_rating_provider_id"), previous.get("_rating_work_id"),
                     previous.get("_rating_openlibrary_work_id"), previous.get("_rating_audited_at"),
                     previous.get("_rating_checked_at"), previous.get("_rating_flags"),
                     previous.get("_existing_catalog_rating"),
                     snapshot, previous["title"], previous["author"]),
                )
                if updated.rowcount:
                    changed_ids.add(int(previous["id"]))
            description = item.get("description", "")
            description_upgrade = False
            candidate_description = item.get("_description_candidate")
            if (
                previous.get("description")
                and item.get("_legacy_description_upgrade")
                and isinstance(candidate_description, dict)
            ):
                description_upgrade = bool(
                    candidate_description.get("kind") == "synopsis"
                    and candidate_description.get("provider") == previous.get("_legacy_metadata_provider")
                    and candidate_description.get("provider_id") == previous.get("_legacy_metadata_provider_id")
                    and candidate_description.get("text")
                )
                if description_upgrade:
                    description = str(candidate_description["text"])
            cover_url = item.get("cover_url", "")
            release_date = item.get("release_date") or None
            date_kind = item.get("date_kind") or previous.get("date_kind") or "unknown"
            previous_genres = _stored_genre_values(previous.get("genres", []))
            item_genres = normalize_subjects(item.get("genres", []), limit=METADATA_GENRE_LIMIT)
            genres = normalize_subjects(previous_genres + item_genres, limit=METADATA_GENRE_LIMIT)
            genres_json = json.dumps(genres, ensure_ascii=False, separators=(",", ":"))
            previous_setting_places = normalize_setting_facets(
                previous.get("_existing_setting_places", []),
                limit=METADATA_SETTING_PLACE_LIMIT,
            )
            item_setting_places = normalize_setting_facets(
                item.get("setting_places", []),
                limit=METADATA_SETTING_PLACE_LIMIT,
            )
            setting_places = normalize_setting_facets(
                previous_setting_places + item_setting_places,
                limit=METADATA_SETTING_PLACE_LIMIT,
            )
            setting_places_json = json.dumps(
                setting_places, ensure_ascii=False, separators=(",", ":")
            )
            previous_setting_periods = normalize_setting_facets(
                previous.get("_existing_setting_periods", []),
                limit=METADATA_SETTING_PERIOD_LIMIT,
            )
            item_setting_periods = normalize_setting_facets(
                item.get("setting_periods", []),
                limit=METADATA_SETTING_PERIOD_LIMIT,
            )
            setting_periods = normalize_setting_facets(
                previous_setting_periods + item_setting_periods,
                limit=METADATA_SETTING_PERIOD_LIMIT,
            )
            setting_periods_json = json.dumps(
                setting_periods, ensure_ascii=False, separators=(",", ":")
            )
            previous_opening_sentence = _clean_metadata_text(
                previous.get("_existing_opening_sentence", ""), 1500
            )
            incoming_opening_sentence = _clean_metadata_text(
                item.get("opening_sentence")
                or (candidate_description.get("opening_sentence") if isinstance(candidate_description, dict) else ""),
                1500,
            )
            if description_upgrade and not incoming_opening_sentence and previous.get("description"):
                incoming_opening_sentence = _clean_metadata_text(previous.get("description"), 1500)
            opening_sentence = incoming_opening_sentence or previous_opening_sentence
            previous_preview_url = validate_preview_url(previous.get("_existing_preview_url", ""))
            preview_url = validate_preview_url(item.get("preview_url")) or previous_preview_url
            metadata_provider = str(item.get("_metadata_provider", "") or "")
            metadata_provider_id = str(item.get("_metadata_provider_id", "") or "")
            has_user_cover = candidate_has_user_cover(con, int(item["id"]))
            cover_changed = bool(
                not has_user_cover
                and cover_url
                and not is_weak_cover_url(cover_url)
                and (
                    not previous.get("cover_url")
                    or is_weak_cover_url(previous.get("cover_url"))
                    or cover_url != previous.get("cover_url")
                )
            )
            description_changed = bool(description and (not previous.get("description") or description_upgrade))
            release_changed = bool(release_date and not previous.get("release_date"))
            genres_changed = len(genres) > len(previous_genres)
            setting_facets_changed = (
                setting_places != previous_setting_places
                or setting_periods != previous_setting_periods
            )
            incoming_page_count = parse_page_count(item.get("page_count"))
            page_count_changed = bool(
                incoming_page_count is not None
                and parse_page_count(previous.get("page_count")) is None
            )
            if (
                description_changed
                or cover_changed
                or release_changed
                or genres_changed
                or setting_facets_changed
            ):
                changed_ids.add(int(item["id"]))
            con.execute(
                """UPDATE candidates SET
                description=CASE WHEN (description='' AND ?!='') OR ?=1 THEN ? ELSE description END,
                cover_url=CASE WHEN ?=1 THEN ? ELSE cover_url END,
                release_date=COALESCE(release_date, ?),
                date_kind=CASE WHEN release_date IS NULL AND ? IS NOT NULL THEN ? ELSE date_kind END,
                genres=CASE WHEN ?!='[]' THEN ? ELSE genres END,
                page_count=CASE WHEN ?=1 AND page_count IS ? AND title IS ? AND author IS ?
                    AND isbn13 IS ? AND isbn10 IS ?
                    AND COALESCE(NULLIF(isbn13,''),(SELECT q.isbn13 FROM candidate_quality q
                        WHERE q.candidate_id=candidates.id),'') IS ?
                    AND COALESCE(NULLIF(isbn10,''),(SELECT q.isbn10 FROM candidate_quality q
                        WHERE q.candidate_id=candidates.id),'') IS ?
                    THEN ? ELSE page_count END,
                updated_at=CURRENT_TIMESTAMP WHERE id=?""",
                (
                    description,
                    int(description_upgrade),
                    description,
                    int(cover_changed),
                    cover_url,
                    release_date,
                    release_date,
                    date_kind,
                    genres_json,
                    genres_json,
                    int(page_count_changed),
                    previous.get("page_count"),
                    previous["title"],
                    previous["author"],
                    previous.get("_candidate_isbn13", previous.get("isbn13")),
                    previous.get("_candidate_isbn10", previous.get("isbn10")),
                    previous.get("isbn13") or "",
                    previous.get("isbn10") or "",
                    incoming_page_count,
                    item["id"],
                ),
            )
            if cover_changed and (
                str(item.get("_cover_url_provider") or metadata_provider or "")
                .strip()
                .lower()
                not in {"", "source", "penguinrandomhouse"}
            ):
                con.execute(
                    "DELETE FROM metadata_field_provenance "
                    "WHERE entity_type='candidate' AND entity_id=? AND field='cover_url' "
                    "AND provider='source'",
                    (int(item["id"]),),
                )
            for field, contributed in (
                ("description", description_changed),
                ("cover_url", cover_changed),
                ("release_date", release_changed),
                ("genres", genres_changed),
            ):
                if contributed:
                    _persist_metadata_field_provenance(
                        con,
                        "candidate",
                        int(item["id"]),
                        field,
                        item,
                        default_provider=metadata_provider or "catalog",
                        default_provider_id=metadata_provider_id,
                        default_confidence=1.0,
                    )
            effective_description = (
                description
                if (not previous.get("description") and description) or description_upgrade
                else (previous.get("description") or "")
            )
            effective_cover = (
                cover_url if cover_changed else (previous.get("cover_url") or "")
            )
            effective_release_date = previous.get("release_date") or release_date
            still_sparse = bool(
                not effective_cover
                or is_weak_cover_url(effective_cover)
                or str(effective_cover).startswith("https://placehold.co/")
                or not effective_description
                or not effective_release_date
                or not genres
            )
            metadata_retry_status = (
                _candidate_metadata_retry_status(item) if still_sparse else ""
            )
            con.execute(
                """UPDATE candidate_quality SET metadata_checked_at=?,metadata_version=?,
                    metadata_retry_status=?,
                    setting_places=?,
                    setting_periods=?,
                    opening_sentence=?,
                    preview_url=?,
                    ddc=COALESCE(?, ddc),
                    lcc=COALESCE(?, lcc),
                    metadata_provider=CASE WHEN ?=1 AND ?!='' THEN ? ELSE metadata_provider END,
                    metadata_provider_id=CASE WHEN ?=1 AND ?!='' THEN ? ELSE metadata_provider_id END,
                    updated_at=CURRENT_TIMESTAMP
                    WHERE candidate_id=? AND quality_status='accepted'""",
                (
                    reference_time.isoformat(timespec="microseconds"),
                    METADATA_NORMALIZATION_VERSION,
                    metadata_retry_status,
                    setting_places_json,
                    setting_periods_json,
                    opening_sentence,
                    preview_url,
                    normalize_ddc(item.get("ddc")),
                    normalize_lcc(item.get("lcc")),
                    int(description_changed),
                    metadata_provider,
                    metadata_provider,
                    int(description_changed),
                    metadata_provider_id,
                    metadata_provider_id,
                    item["id"],
                ),
            )
    return changed_ids


async def refresh_missing_candidate_metadata(*, now: datetime | None = None):
    """Backfill sparse metadata for catalog-accepted candidates only."""

    reference_time = now or datetime.now(UTC)
    if reference_time.tzinfo is None:
        reference_time = reference_time.replace(tzinfo=UTC)
    repaired_ids, candidates, inputs = await asyncio.to_thread(
        _prepare_missing_candidate_metadata_inputs, reference_time
    )
    if not candidates:
        return len(repaired_ids)
    enriched = await enrich_book_metadata(inputs)
    changed_ids = await asyncio.to_thread(
        _persist_missing_candidate_metadata,
        candidates,
        enriched,
        reference_time,
    )
    return len(repaired_ids | changed_ids)


def _parse_utc_timestamp(value) -> datetime | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _scan_item_needs_enrichment(item):
    author = _clean_text(item.get("author") or "", 300)
    if not author or _UNKNOWN_SOURCE_AUTHOR_RE.fullmatch(author):
        isbn13, isbn10 = _extract_isbn_parts_from_urls(
            [item.get("isbn13"), item.get("isbn10"), item.get("isbn")],
            item.get("source_url", ""),
            *(item.get("_enabled_source_urls") or ()),
        )
        if isbn13 or isbn10:
            return True
    cover_url = str(item.get("cover_url") or "")
    has_cover = bool(cover_url and not is_weak_cover_url(cover_url))
    return not (
        _clean_text(item.get("description"), 4000)
        and has_cover
        and str(item.get("release_date") or "").strip()
        and _stored_genre_values(item.get("genres"))
    )


def _scan_item_due_for_enrichment(
    item,
    stored=None,
    *,
    now: datetime | None = None,
    has_new_source_isbn: bool = False,
) -> bool:
    if not _scan_item_needs_enrichment(item):
        return False
    if has_new_source_isbn or not stored:
        return True
    if str(stored.get("metadata_version") or "") != METADATA_NORMALIZATION_VERSION:
        return True
    checked_at = _parse_utc_timestamp(stored.get("metadata_checked_at"))
    if checked_at is None:
        return True
    reference_now = now or datetime.now(UTC)
    cover_url = str(item.get("cover_url") or "")
    has_cover = bool(cover_url and not is_weak_cover_url(cover_url))
    retry_days = (
        CANDIDATE_METADATA_RETRY_DAYS
        if has_cover
        else min(CANDIDATE_METADATA_RETRY_DAYS, CANDIDATE_METADATA_COVER_RETRY_DAYS)
    )
    return checked_at <= reference_now - timedelta(days=max(1, int(retry_days)))


def _source_kind_priority(kind: object) -> int:
    normalized = str(kind or "web").strip().lower()
    if normalized in {"web", "builtin"}:
        return 2
    if normalized == "pasted":
        return 1
    if normalized == "association":
        return 0
    return 1


def _source_priority_tuple(source_row: Mapping[str, object] | sqlite3.Row) -> tuple[int, int, float, int]:
    enabled = 1 if int(source_row["enabled"] if source_row["enabled"] is not None else 1) else 0
    kind_rank = _source_kind_priority(source_row["kind"])
    raw_weight = source_row["weight"]
    weight = 1.0 if raw_weight is None else float(raw_weight)
    return (enabled, kind_rank, weight, -int(source_row["id"]))


def _persist_scanned_candidate_items(con, source, batch_items, *, checked_at: str | None = None):
    has_cs = has_candidate_sources_table(con)
    source_priority_cache: dict[int, tuple[int, int, float, int]] = {}
    if isinstance(source, Mapping) and source.get("id") is not None:
        source_id_int = int(source["id"])
        db_source = con.execute(
            "SELECT id, enabled, kind, weight FROM sources WHERE id=?",
            (source_id_int,),
        ).fetchone()
        if db_source is not None:
            source_priority_cache[source_id_int] = _source_priority_tuple(db_source)
        else:
            source_priority_cache[source_id_int] = (
                1 if bool(source.get("enabled", 1)) else 0,
                _source_kind_priority(source.get("kind", "web")),
                1.0 if source.get("weight") is None else float(source.get("weight")),
                -source_id_int,
            )

    def _priority_for_source_id(sid: int) -> tuple[int, int, float, int] | None:
        if sid in source_priority_cache:
            return source_priority_cache[sid]
        found = con.execute(
            "SELECT id, enabled, kind, weight FROM sources WHERE id=?",
            (sid,),
        ).fetchone()
        if found is None:
            return None
        prio = _source_priority_tuple(found)
        source_priority_cache[sid] = prio
        return prio

    scanning_source_prio = (
        _priority_for_source_id(int(source["id"]))
        if source["id"] is not None
        else None
    )
    promote_checked = bool(
        scanning_source_prio[0] == 1
        if scanning_source_prio is not None
        else bool(source["enabled"] if "enabled" in source.keys() else 1)
    )
    default_source_url = (
        ""
        if str(source["url"] or "").startswith("pasted://")
        else source["url"]
    )
    for item in batch_items:
        key = normalize_key(item["title"], item.get("author", "Unknown author"))
        incoming_source_url = str(item.get("source_url", default_source_url) or "")
        existing = con.execute(
            "SELECT c.id,c.source_id,c.source_url,c.isbn13,c.isbn10,c.description,c.cover_url,"
            "c.release_date,c.date_kind,c.genres,c.page_count,"
            "q.isbn13 AS quality_isbn13,q.isbn10 AS quality_isbn10,q.isbn_verified "
            "FROM candidates c LEFT JOIN candidate_quality q ON q.candidate_id=c.id WHERE c.normalized_key=?",
            (key,),
        ).fetchone()
        enabled_source_urls = [
            str(url).strip()
            for url in (item.get("_enabled_source_urls") or ())
            if str(url).strip()
        ]
        if existing and not enabled_source_urls and has_cs:
            enabled_source_urls = _load_enabled_candidate_source_urls_for_ids(
                [int(existing["id"])], con=con
            ).get(int(existing["id"]), [])
        existing_primary_url = ""
        if existing and existing["source_url"]:
            existing_owner_id = existing["source_id"]
            owner_prio = (
                _priority_for_source_id(int(existing_owner_id))
                if existing_owner_id is not None
                else None
            )
            if owner_prio is None or owner_prio[0] == 1:
                existing_primary_url = str(existing["source_url"])
        isbn13, isbn10 = _extract_isbn_parts_from_urls(
            [item.get("isbn13"), item.get("isbn10"), item.get("isbn")],
            incoming_source_url,
            *enabled_source_urls,
            existing_primary_url,
        )
        openlibrary_work_id = _extract_openlibrary_work_id_from_urls(
            item,
            incoming_source_url,
            *enabled_source_urls,
            existing_primary_url,
        )
        genres = normalize_subjects(
            _stored_genre_values(existing["genres"] if existing else [])
            + normalize_subjects(item.get("genres", []), limit=METADATA_GENRE_LIMIT),
            limit=METADATA_GENRE_LIMIT,
        )
        genres_json = json.dumps(genres, ensure_ascii=False, separators=(",", ":"))
        source_series_tags = [
            str(tag) for tag in (item.get("_series_tags") or []) if str(tag).strip()
        ]
        source_fields = set(item.get("_source_provided_fields", []))
        if source_series_tags:
            source_fields.add("genres")
        existing_description = str(existing["description"] or "").strip() if existing else ""
        incoming_description = str(item.get("description") or "").strip()
        existing_description_providers = {
            str(prov["provider"] or "").strip().lower()
            for prov in con.execute(
                "SELECT provider FROM metadata_field_provenance "
                "WHERE entity_type='candidate' AND entity_id=? AND field='description'",
                (existing["id"],),
            ).fetchall()
        } if existing and existing_description else set()
        allow_description_update = bool(
            incoming_description
            and (
                not existing_description
                or (
                    "description" in source_fields
                    and existing_description_providers == {"source"}
                    and _description_extends_stored_prefix(
                        existing_description, incoming_description
                    )
                )
            )
        )
        existing_cover = str(existing["cover_url"] or "").strip() if existing else ""
        incoming_cover = str(item.get("cover_url") or "").strip()
        has_existing_real_cover = bool(
            existing_cover
            and not is_weak_cover_url(existing_cover)
            and not _is_apple_spacer_image(existing_cover)
        )
        has_incoming_real_cover = bool(
            incoming_cover
            and not is_weak_cover_url(incoming_cover)
            and not _is_apple_spacer_image(incoming_cover)
        )
        incoming_cover_provider = str(item.get("_cover_url_provider") or "").strip().lower()
        incoming_is_catalog_cover = bool(
            incoming_cover_provider
            and incoming_cover_provider not in {"source", "penguinrandomhouse"}
        )
        apple_cover_upgrade = (
            _apple_artwork_dimension(incoming_cover) > _apple_artwork_dimension(existing_cover)
            and _apple_artwork_dimension(existing_cover) > 0
        )
        existing_cover_prov_rows = (
            con.execute(
                "SELECT provider, provider_id FROM metadata_field_provenance "
                "WHERE entity_type='candidate' AND entity_id=? AND field='cover_url'",
                (existing["id"],),
            ).fetchall()
            if existing and has_existing_real_cover
            else []
        )
        existing_cover_providers = {
            str(prov["provider"] or "").strip().lower()
            for prov in existing_cover_prov_rows
            if str(prov["provider"] or "").strip()
        }
        existing_has_user_cover = "user" in existing_cover_providers
        existing_has_catalog_cover = any(
            provider not in {"source", "penguinrandomhouse", "user"}
            for provider in existing_cover_providers
        )
        if existing_has_user_cover or not has_incoming_real_cover:
            allow_cover_update = False
        elif not has_existing_real_cover:
            allow_cover_update = True
        elif existing_has_catalog_cover:
            allow_cover_update = False
        elif incoming_is_catalog_cover or apple_cover_upgrade:
            allow_cover_update = True
        elif "cover_url" in source_fields and existing_cover_providers == {"source"}:
            scanning_prio = _priority_for_source_id(int(source["id"]))
            owner_prios: list[tuple[int, int, float, int]] = []
            for prov in existing_cover_prov_rows:
                raw_pid = str(prov["provider_id"] or "").strip()
                if raw_pid.isdigit():
                    owner_prio = _priority_for_source_id(int(raw_pid))
                    if owner_prio is not None:
                        owner_prios.append(owner_prio)
            if not owner_prios and existing is not None and existing["source_id"] is not None:
                fallback_owner_prio = _priority_for_source_id(int(existing["source_id"]))
                if fallback_owner_prio is not None:
                    owner_prios.append(fallback_owner_prio)
            allow_cover_update = bool(
                scanning_prio is not None
                and (not owner_prios or scanning_prio >= max(owner_prios))
            )
        else:
            allow_cover_update = False
        existing_release_date = str(existing["release_date"] or "").strip() if existing else ""
        existing_date_kind = str(existing["date_kind"] or "").strip().lower() if existing else ""
        incoming_release_date = str(item.get("release_date") or "").strip() or None
        incoming_date_kind = str(item.get("date_kind") or "source").strip() or "source"
        existing_release_providers = {
            str(prov["provider"] or "").strip().lower()
            for prov in con.execute(
                "SELECT provider FROM metadata_field_provenance "
                "WHERE entity_type='candidate' AND entity_id=? AND field='release_date'",
                (existing["id"],),
            ).fetchall()
        } if existing and existing_release_date else set()
        # Require an explicit source-only provenance row before letting a feed
        # overwrite an existing release_date so legacy catalog/manual rows with
        # no metadata_field_provenance entries (e.g. date_kind day/month/year)
        # remain protected alongside catalog-verified and mixed-provenance rows.
        allow_release_update = bool(
            incoming_release_date
            and (
                not existing_release_date
                or (
                    "release_date" in source_fields
                    and existing_date_kind not in {"manual", "demo", "catalog"}
                    and existing_release_providers == {"source"}
                )
            )
        )
        incoming_page_count = parse_page_count(item.get("page_count"))
        # Only this listing can identify the edition its count describes.
        # Other feeds may have supplied a fallback ISBN for the same title.
        incoming_page_isbn, incoming_isbn10 = isbn_parts_from_source(
            [item.get("isbn13"), item.get("isbn10"), item.get("isbn")], incoming_source_url
        )
        if incoming_isbn10 and canonical_isbn(incoming_isbn10) != incoming_page_isbn:
            incoming_page_count = None
            isbn10 = ""
        listed = isbn_parts(existing["isbn13"], existing["isbn10"])[0] if existing else ""
        if listed and isbn13 and listed != isbn13:
            # Do not fill a missing ISBN-10 from a different edition.
            isbn13, isbn10 = listed, ""
        quality_isbn = isbn_parts(existing["quality_isbn13"], existing["quality_isbn10"])[0] if existing else ""
        existing_page_isbn = listed or (quality_isbn if existing and existing["isbn_verified"] else "")
        target_page_isbn = isbn13 or existing_page_isbn
        if incoming_page_isbn != target_page_isbn:
            incoming_page_count = None
        # Unlike the reader's imported counts, unverified estimates from
        # previous feeds must not block backfill for a newly identified edition.
        allow_page_update = bool(
            existing is not None and (
                target_page_isbn != existing_page_isbn
                or (incoming_page_count is not None and parse_page_count(existing["page_count"]) is None)
            )
        )
        con.execute(
            """INSERT INTO candidates(title,author,description,cover_url,source_url,source_id,release_date,date_kind,genres,isbn13,isbn10,page_count,normalized_key)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(normalized_key) DO UPDATE SET
            description=CASE WHEN ?=1 THEN excluded.description ELSE description END,
            cover_url=CASE WHEN ?=1 THEN excluded.cover_url ELSE cover_url END,
            source_url=CASE
                WHEN (excluded.source_url LIKE 'https://%' OR excluded.source_url LIKE 'http://%')
                     AND (length(source_url)=0 OR source_url LIKE 'pasted://%')
                THEN excluded.source_url
                WHEN length(source_url)>0 THEN source_url
                ELSE excluded.source_url
            END,
            release_date=CASE WHEN ?=1 THEN excluded.release_date ELSE release_date END,
            date_kind=CASE WHEN ?=1 THEN excluded.date_kind ELSE date_kind END,
            genres=CASE WHEN excluded.genres!='[]' THEN excluded.genres ELSE genres END,
            isbn13=CASE WHEN isbn13='' AND excluded.isbn13!='' THEN excluded.isbn13 ELSE isbn13 END,
            isbn10=CASE WHEN isbn10='' AND excluded.isbn10!='' THEN excluded.isbn10 ELSE isbn10 END,
            page_count=CASE WHEN ?=1 THEN excluded.page_count ELSE page_count END,
            status=CASE WHEN ?=1 AND status='checked' THEN 'new' ELSE status END,
            score=CASE WHEN ?=1 AND status='checked' THEN 0 ELSE score END,
            explanation=CASE WHEN ?=1 AND status='checked' THEN '[]' ELSE explanation END,
            score_batch_id=CASE WHEN ?=1 AND status='checked' THEN NULL ELSE score_batch_id END,
            updated_at=CURRENT_TIMESTAMP""",
            (
                item["title"],
                item.get("author", "Unknown author"),
                item.get("description", ""),
                item.get("cover_url", ""),
                incoming_source_url,
                source["id"],
                incoming_release_date,
                incoming_date_kind,
                genres_json,
                isbn13,
                isbn10,
                incoming_page_count,
                key,
                int(allow_description_update),
                int(allow_cover_update),
                int(allow_release_update),
                int(allow_release_update),
                int(allow_page_update),
                int(promote_checked),
                int(promote_checked),
                int(promote_checked),
                int(promote_checked),
            ),
        )
        candidate = con.execute(
            "SELECT id,isbn13,isbn10,description,cover_url,release_date,date_kind,genres FROM candidates WHERE normalized_key=?",
            (key,),
        ).fetchone()
        if candidate:
            upsert_candidate_source(
                con,
                int(candidate["id"]),
                int(source["id"]),
                incoming_source_url,
            )
            description_added = bool(
                item.get("description")
                and candidate["description"] == item.get("description")
                and (
                    not existing_description
                    or (allow_description_update and existing_description != candidate["description"])
                )
            )
            if description_added and existing_description and "description" in source_fields:
                con.execute(
                    "DELETE FROM metadata_field_provenance "
                    "WHERE entity_type='candidate' AND entity_id=? AND field='description' "
                    "AND provider='source' AND provider_id!=?",
                    (int(candidate["id"]), str(source["id"])),
                )
            cover_added = bool(
                item.get("cover_url")
                and not is_weak_cover_url(item.get("cover_url"))
                and candidate["cover_url"] == item.get("cover_url")
                and (not existing or existing["cover_url"] != candidate["cover_url"])
            )
            if cover_added:
                if incoming_is_catalog_cover:
                    con.execute(
                        "DELETE FROM metadata_field_provenance "
                        "WHERE entity_type='candidate' AND entity_id=? AND field='cover_url' "
                        "AND provider='source'",
                        (int(candidate["id"]),),
                    )
                elif existing:
                    con.execute(
                        "DELETE FROM metadata_field_provenance "
                        "WHERE entity_type='candidate' AND entity_id=? AND field='cover_url' "
                        "AND provider='source' AND provider_id!=?",
                        (int(candidate["id"]), str(source["id"])),
                    )
            stored_release_date = str(candidate["release_date"] or "").strip()
            stored_date_kind = str(candidate["date_kind"] or "").strip().lower()
            release_added = bool(
                incoming_release_date
                and stored_release_date == incoming_release_date
                and (
                    not existing_release_date
                    or existing_release_date != stored_release_date
                    or (allow_release_update and existing_date_kind != stored_date_kind)
                )
            )
            previous_genres = _stored_genre_values(existing["genres"] if existing else [])
            genres_added = len(_stored_genre_values(candidate["genres"])) > len(previous_genres)
            source_provenance = {
                "metadata_provenance": {
                    "fields": {
                        field: {
                            "provider": "source",
                            "provider_id": str(source["id"]),
                            "kind": "source_item",
                        }
                        for field in source_fields
                    },
                    "source_payloads": (
                        [
                            {
                                "provider": "source",
                                "provider_id": str(source["id"]),
                                "payload": {"series_tags": source_series_tags},
                            }
                        ]
                        if source_series_tags
                        else []
                    ),
                }
            }
            contributed = {
                "description": description_added,
                "cover_url": cover_added,
                "release_date": release_added,
                "genres": genres_added or bool(source_series_tags),
            }
            for field, applied in contributed.items():
                if not applied:
                    continue
                source_provided = field in source_fields and not (
                    field == "cover_url" and item.get("_cover_url_provider")
                )
                if source_provided:
                    _persist_metadata_field_provenance(
                        con,
                        "candidate",
                        int(candidate["id"]),
                        field,
                        source_provenance,
                        default_provider="source",
                        default_provider_id=str(source["id"]),
                        default_confidence=1.0,
                    )
                _persist_metadata_field_provenance(
                    con,
                    "candidate",
                    int(candidate["id"]),
                    field,
                    item,
                )
        if candidate and (openlibrary_work_id or isbn13 or isbn10):
            # Never complete one edition's identifier pair with another's.
            same_edition = not quality_isbn or quality_isbn == isbn13
            con.execute(
                """UPDATE candidate_quality SET
                    openlibrary_work_id=CASE WHEN openlibrary_work_id='' AND ?!='' THEN ? ELSE openlibrary_work_id END,
                    isbn13=CASE WHEN isbn13='' AND ?!='' THEN ? ELSE isbn13 END,
                    isbn10=CASE WHEN isbn10='' AND ?!='' THEN ? ELSE isbn10 END,
                    updated_at=CURRENT_TIMESTAMP
                WHERE candidate_id=?""",
                (
                    openlibrary_work_id,
                    openlibrary_work_id,
                    isbn13 if same_edition else "",
                    isbn13,
                    isbn10 if same_edition else "",
                    isbn10,
                    candidate["id"],
                ),
            )
        if candidate:
            scan_setting_places = normalize_setting_facets(
                item.get("setting_places", []), limit=METADATA_SETTING_PLACE_LIMIT
            )
            scan_setting_periods = normalize_setting_facets(
                item.get("setting_periods", []), limit=METADATA_SETTING_PERIOD_LIMIT
            )
            scan_ddc = normalize_ddc(item.get("ddc"))
            scan_lcc = normalize_lcc(item.get("lcc"))
            scan_opening_sentence = _clean_metadata_text(item.get("opening_sentence"), 1500)
            scan_preview_url = validate_preview_url(item.get("preview_url"))
            if (
                scan_setting_places
                or scan_setting_periods
                or scan_ddc
                or scan_lcc
                or scan_opening_sentence
                or scan_preview_url
            ):
                existing_quality = con.execute(
                    "SELECT setting_places, setting_periods FROM candidate_quality WHERE candidate_id=?",
                    (candidate["id"],),
                ).fetchone()
                merged_scan_places = normalize_setting_facets(
                    normalize_setting_facets(
                        existing_quality["setting_places"] if existing_quality else [],
                        limit=METADATA_SETTING_PLACE_LIMIT,
                    )
                    + scan_setting_places,
                    limit=METADATA_SETTING_PLACE_LIMIT,
                )
                merged_scan_periods = normalize_setting_facets(
                    normalize_setting_facets(
                        existing_quality["setting_periods"] if existing_quality else [],
                        limit=METADATA_SETTING_PERIOD_LIMIT,
                    )
                    + scan_setting_periods,
                    limit=METADATA_SETTING_PERIOD_LIMIT,
                )
                con.execute(
                    """UPDATE candidate_quality SET
                        setting_places=?,
                        setting_periods=?,
                        opening_sentence=CASE WHEN ?!='' THEN ? ELSE opening_sentence END,
                        preview_url=CASE WHEN ?!='' THEN ? ELSE preview_url END,
                        ddc=COALESCE(?, ddc),
                        lcc=COALESCE(?, lcc),
                        updated_at=CURRENT_TIMESTAMP
                    WHERE candidate_id=?""",
                    (
                        json.dumps(merged_scan_places, ensure_ascii=False, separators=(",", ":")),
                        json.dumps(merged_scan_periods, ensure_ascii=False, separators=(",", ":")),
                        scan_opening_sentence,
                        scan_opening_sentence,
                        scan_preview_url,
                        scan_preview_url,
                        scan_ddc,
                        scan_lcc,
                        candidate["id"],
                    ),
                )
        if candidate and checked_at:
            retry_status = (
                _candidate_metadata_retry_status(item)
                if _scan_item_needs_enrichment(item)
                else ""
            )
            con.execute(
                """UPDATE candidate_quality SET
                    metadata_checked_at=?,
                    metadata_version=?,
                    metadata_retry_status=?,
                    updated_at=CURRENT_TIMESTAMP
                WHERE candidate_id=?""",
                (
                    checked_at,
                    METADATA_NORMALIZATION_VERSION,
                    retry_status,
                    candidate["id"],
                ),
            )
        isbn_added = bool(
            (isbn13 and not (existing["isbn13"] if existing else ""))
            or (isbn10 and not (existing["isbn10"] if existing else ""))
        )
        if existing and isbn_added:
            # A newly discovered ISBN is evidence for a retry, not proof
            # of identity. Requeue only quarantined rows; accepted rows
            # remain untouched and therefore cannot change ranking here.
            con.execute(
                """UPDATE candidate_quality SET quality_status='pending',
                    updated_at=CURRENT_TIMESTAMP
                WHERE candidate_id=? AND quality_status='quarantine'""",
                (candidate["id"],),
            )


def _load_stored_preview_candidates(possible_keys: list[str]) -> dict[str, dict]:
    if not possible_keys or not profile_database_path().exists():
        return {}
    try:
        return _load_stored_scan_candidates(possible_keys)
    except sqlite3.OperationalError:
        return {}


async def _call_enrich_book_metadata(items, *, feed_url: str | Iterable[str] = ""):
    if not feed_url:
        return await enrich_book_metadata(items)
    params = inspect.signature(enrich_book_metadata).parameters
    accepts_feed_url = "feed_url" in params or any(
        param.kind == inspect.Parameter.VAR_KEYWORD for param in params.values()
    )
    if accepts_feed_url:
        return await enrich_book_metadata(items, feed_url=feed_url)
    return await enrich_book_metadata(items)


async def preview_source(url, filters=None, *, lifecycle: str = "permanent"):
    _LAST_SOURCE_PARSE_URL.set("")
    _LAST_SOURCE_PARSE_TITLE.set("")
    effective_lifecycle = "one_time" if lifecycle == "one_time" else "permanent"
    params = inspect.signature(_fetch_and_parse_source).parameters
    fetch_kwargs = {}
    if "include_resolved_url" in params:
        fetch_kwargs["include_resolved_url"] = True
    if "lifecycle" in params or any(
        param.kind == inspect.Parameter.VAR_KEYWORD for param in params.values()
    ):
        fetch_kwargs["lifecycle"] = effective_lifecycle
    if fetch_kwargs.get("include_resolved_url"):
        content_type, items, resolved_url = await _fetch_and_parse_source(
            url, **fetch_kwargs
        )
    else:
        content_type, items = await _fetch_and_parse_source(url, **fetch_kwargs)
        resolved_url = url
    parse_url = _LAST_SOURCE_PARSE_URL.get() or resolved_url
    parsed_title = _LAST_SOURCE_PARSE_TITLE.get()

    configured_filters = normalize_source_filters(filters)
    has_genre_filters = bool(
        configured_filters["include_genres"] or configured_filters["exclude_genres"]
    )
    prepared_items = _clean_parsed_subjects([dict(item) for item in items])

    possible_keys = list(
        dict.fromkeys(
            normalize_key(item["title"], item.get("author", "Unknown author"))
            for item in prepared_items
            if item.get("title")
        )
    )
    stored_candidates = (
        await asyncio.to_thread(_load_stored_preview_candidates, possible_keys)
        if possible_keys
        else {}
    )
    for item in prepared_items:
        stored = stored_candidates.get(
            normalize_key(item.get("title", ""), item.get("author", "Unknown author")),
            {},
        )
        if not stored:
            continue
        known_isbn13, known_isbn10 = isbn_parts(
            stored.get("isbn13", ""),
            stored.get("isbn10", ""),
        )
        if known_isbn13 and not item.get("isbn13"):
            item["isbn13"] = known_isbn13
        if known_isbn10 and not item.get("isbn10"):
            item["isbn10"] = known_isbn10
        stored_genres = _stored_genre_values(stored.get("genres", []))
        if stored_genres:
            item["genres"] = normalize_subjects(
                stored_genres
                + normalize_subjects(item.get("genres", []), limit=METADATA_GENRE_LIMIT),
                limit=METADATA_GENRE_LIMIT,
            )

    prepared_items = _filter_resolvable_preview_items(prepared_items, resolved_url)
    raw_count = len(prepared_items)
    if has_genre_filters:
        sample_indices = [
            index
            for index, item in enumerate(prepared_items)
            if not _stored_genre_values(item.get("genres"))
        ][:SOURCE_PREVIEW_ENRICHMENT_SAMPLE_SIZE]
        if sample_indices:
            sample_inputs = [dict(prepared_items[index]) for index in sample_indices]
            timeout_budget = min(
                5.0,
                max(0.5, float(settings.source_timeout_seconds) * 0.5),
            )
            preview_feed_urls = tuple(
                dict.fromkeys(
                    candidate_url
                    for candidate_url in (parse_url, resolved_url, url)
                    if candidate_url
                )
            )
            try:
                enriched_sample = await asyncio.wait_for(
                    _call_enrich_book_metadata(
                        sample_inputs,
                        feed_url=preview_feed_urls[0]
                        if len(preview_feed_urls) == 1
                        else preview_feed_urls,
                    ),
                    timeout=timeout_budget,
                )
            except (asyncio.TimeoutError, httpx.HTTPError, OSError, ValueError):
                enriched_sample = None
            if enriched_sample:
                cleaned_sample = _clean_parsed_subjects(enriched_sample)
                for index, enriched_item in zip(sample_indices, cleaned_sample):
                    prepared_items[index] = enriched_item

    filtered = filter_source_items(
        prepared_items,
        configured_filters,
        allow_untagged=False,
    )
    untagged_items = [
        item
        for item in prepared_items
        if not _stored_genre_values(item.get("genres"))
    ]
    sample_source = (
        filtered
        if filtered or not configured_filters["include_genres"]
        else untagged_items
    )
    result = {
        "url": resolved_url,
        "content_type": content_type,
        "count": len(filtered),
        "raw_count": raw_count,
        "untagged_count": len(untagged_items),
        "sample": sample_source[:5],
    }
    if parsed_title:
        result["title"] = parsed_title
    return result

def _load_stored_scan_candidates(possible_keys: list[str]) -> dict[str, dict]:
    stored_candidates: dict[str, dict] = {}
    id_to_key: dict[int, str] = {}
    for start in range(0, len(possible_keys), 400):
        key_batch = possible_keys[start : start + 400]
        if not key_batch:
            continue
        placeholders = ",".join("?" for _ in key_batch)
        for candidate in rows(
            "SELECT c.id,c.normalized_key,c.source_url,c.description,c.cover_url,c.release_date,c.date_kind,c.genres,"
            "COALESCE(s.enabled, 1) AS source_enabled,COALESCE(s.url, '') AS source_feed_url,"
            "COALESCE(NULLIF(c.isbn13,''),NULLIF(q.isbn13,''),'') AS isbn13,"
            "COALESCE(NULLIF(c.isbn10,''),NULLIF(q.isbn10,''),'') AS isbn10,"
            "COALESCE(q.openlibrary_work_id,'') AS openlibrary_work_id,"
            "q.metadata_checked_at,q.metadata_version "
            "FROM candidates c "
            "LEFT JOIN sources s ON s.id=c.source_id "
            "LEFT JOIN candidate_quality q ON q.candidate_id=c.id "
            f"WHERE c.normalized_key IN ({placeholders})",
            tuple(key_batch),
        ):
            nkey = str(candidate["normalized_key"])
            stored_candidates[nkey] = candidate
            if candidate.get("id") is not None:
                id_to_key[int(candidate["id"])] = nkey
    if id_to_key and has_candidate_sources_table():
        candidate_ids = list(id_to_key)
        for start in range(0, len(candidate_ids), 400):
            batch_ids = candidate_ids[start : start + 400]
            placeholders = ",".join("?" for _ in batch_ids)
            for cs_row in rows(
                "SELECT cs.candidate_id, cs.source_url, s.url AS feed_url "
                "FROM candidate_sources cs "
                "JOIN sources s ON s.id=cs.source_id "
                f"WHERE cs.candidate_id IN ({placeholders}) AND s.enabled=1 "
                f"ORDER BY cs.candidate_id ASC, {_CANDIDATE_SOURCE_PRIORITY_ORDER}",
                tuple(batch_ids),
            ):
                nkey = id_to_key.get(int(cs_row["candidate_id"]))
                if not nkey:
                    continue
                target = stored_candidates[nkey]
                src_urls = target.setdefault("_enabled_source_urls", [])
                feed_urls = target.setdefault("_enabled_feed_urls", [])
                cs_url = str(cs_row.get("source_url") or "").strip()
                feed_url = str(cs_row.get("feed_url") or "").strip()
                if cs_url and cs_url not in src_urls:
                    src_urls.append(cs_url)
                if feed_url and feed_url not in feed_urls:
                    feed_urls.append(feed_url)
    return stored_candidates


def _persist_scanned_candidate_chunk(
    source: dict, chunk_to_persist: list[dict], checked_at: str
) -> None:
    with transaction() as con:
        _persist_scanned_candidate_items(
            con,
            source,
            chunk_to_persist,
            checked_at=checked_at,
        )


def _can_promote_scanned_source_url(source: dict, resolved_url: str | None) -> str | None:
    if (
        not resolved_url
        or source.get("kind", "web") != "web"
        or bool(source.get("is_default"))
    ):
        return None
    current_url = str(source.get("url") or "").strip()
    if not current_url or current_url in DEFAULT_SOURCE_URLS:
        return None
    candidate_url = _strip_url_fragment(str(resolved_url).strip())
    if (
        not candidate_url
        or len(candidate_url) > 2048
        or candidate_url == current_url
        or candidate_url in DEFAULT_SOURCE_URLS
        or _has_inline_nyt_api_key(candidate_url)
    ):
        return None
    try:
        _validate_public_source_url(candidate_url)
    except ValueError:
        return None
    return candidate_url


def _finalize_scanned_source_items(
    source: dict,
    items: list[dict],
    remaining_items: list[dict],
    raw_count: int,
    resolved_url: str | None = None,
    *,
    connection=None,
) -> None:
    candidate_url = (
        _can_promote_scanned_source_url(source, resolved_url)
        if raw_count > 0
        else None
    )
    promoted_url: str | None = None
    with nullcontext(connection) if connection is not None else transaction() as con:
        _persist_scanned_candidate_items(con, source, remaining_items)
        seen = [
            normalize_key(item["title"], item.get("author", "Unknown author"))
            for item in items
        ]
        is_author_releases = source.get("url") == AUTHOR_RELEASES_URL
        # Rated books still waiting for a work ID say nothing about new releases.
        awaiting_work_ids = is_author_releases and _AWAITING_WORK_IDS.get()
        allow_empty_scan = (
            is_author_releases and raw_count == 0 and not awaiting_work_ids
        )
        if seen or allow_empty_scan:
            unique_seen = list(dict.fromkeys(seen))
            if unique_seen:
                placeholders = ",".join("?" for _ in unique_seen)
                stale_ids = [
                    int(item["id"])
                    for item in con.execute(
                        f"""SELECT c.id FROM candidates c
                        WHERE (
                            EXISTS (
                                SELECT 1 FROM candidate_sources cs
                                WHERE cs.candidate_id=c.id AND cs.source_id=?
                            )
                            OR c.source_id=?
                        )
                        AND c.normalized_key NOT IN ({placeholders})""",
                        (source["id"], source["id"], *unique_seen),
                    ).fetchall()
                ]
            else:
                stale_ids = [
                    int(item["id"])
                    for item in con.execute(
                        """SELECT c.id FROM candidates c
                        WHERE EXISTS (
                            SELECT 1 FROM candidate_sources cs
                            WHERE cs.candidate_id=c.id AND cs.source_id=?
                        )
                        OR c.source_id=?""",
                        (source["id"], source["id"]),
                    ).fetchall()
                ]
            if stale_ids:
                user_links_guard = candidate_without_user_links_sql(con)
                for start in range(0, len(stale_ids), 500):
                    batch = stale_ids[start : start + 500]
                    id_marks = ",".join("?" for _ in batch)
                    con.execute(
                        f"DELETE FROM candidate_sources WHERE source_id=? AND candidate_id IN ({id_marks})",
                        (source["id"], *batch),
                    )
                    con.execute(
                        f"""DELETE FROM candidates
                        WHERE id IN ({id_marks})
                          AND status IN ('new', 'recommended')
                          AND NOT EXISTS (
                              SELECT 1 FROM candidate_sources cs WHERE cs.candidate_id=candidates.id
                          )
                          AND {user_links_guard}""",
                        batch,
                    )
                recompute_candidate_sources(con, stale_ids)
                demote_orphaned_recommended_candidates(con, stale_ids)
            if seen or stale_ids:
                source_fetch_state.mark_scores_stale(con)
            else:
                source["_unchanged"] = True
            con.execute(
                "UPDATE sources SET last_status=?, last_scanned_at=CURRENT_TIMESTAMP, last_attempted_at=CURRENT_TIMESTAMP WHERE id=?",
                (f"ok:{len(items)}", source["id"]),
            )
        else:
            source["_unchanged"] = True
            # An empty upstream response or a zero-match filter run must not
            # delete previously discovered candidates or overwrite the age of
            # the last good scan.
            status = "filtered:0" if raw_count else "empty:0"
            if awaiting_work_ids:
                status = "deferred:0"
            con.execute(
                "UPDATE sources SET last_status=?, last_attempted_at=CURRENT_TIMESTAMP WHERE id=?",
                (status, source["id"]),
            )
        if candidate_url:
            try:
                cursor = con.execute(
                    "UPDATE sources SET url=? WHERE id=? AND url=? AND kind='web' AND is_default=0",
                    (candidate_url, source["id"], source["url"]),
                )
                if cursor.rowcount:
                    promoted_url = candidate_url
            except sqlite3.IntegrityError:
                promoted_url = None
        fetched = source.get("_fetched")
        if fetched and (seen or allow_empty_scan):
            source_fetch_state.save(
                con, {**source, "url": promoted_url or source["url"]}, fetched, len(items)
            )
    if promoted_url and isinstance(source, dict):
        source["_promoted_url"] = promoted_url


async def scan_source(source):
    _LAST_SOURCE_PARSE_URL.set("")
    _LAST_SOURCE_PARSE_TITLE.set("")
    _AWAITING_WORK_IDS.set(False)
    source_lifecycle = (
        "one_time" if source.get("lifecycle") == "one_time" else "permanent"
    )
    # Only scheduled syncs may skip work; a manual sync always stores in full.
    previous = None
    if not source.get("_skip_unchanged"):
        # If this fetch fails, the next scheduled one must still be a full one.
        await asyncio.to_thread(source_fetch_state.forget, source["id"])
    elif source_lifecycle == "permanent":
        previous = await asyncio.to_thread(source_fetch_state.load, source)
    validators = {
        header: previous[field]
        for field, header in (("etag", "If-None-Match"), ("last_modified", "If-Modified-Since"))
        if previous and previous.get(field)
    }
    exchange: dict = {"send": validators, "responses": []}
    _FETCH_EXCHANGE.set(exchange)
    not_modified = False
    async with _source_sync_fetch_scope():
        fetch_params = inspect.signature(_fetch_and_parse_source).parameters
        fetch_kwargs = {}
        if "include_resolved_url" in fetch_params:
            fetch_kwargs["include_resolved_url"] = True
        if "lifecycle" in fetch_params or any(
            param.kind == inspect.Parameter.VAR_KEYWORD
            for param in fetch_params.values()
        ):
            fetch_kwargs["lifecycle"] = source_lifecycle
        try:
            if fetch_kwargs.get("include_resolved_url"):
                _, items, resolved_url = await _fetch_and_parse_source(
                    source["url"], **fetch_kwargs
                )
            else:
                _, items = await _fetch_and_parse_source(source["url"], **fetch_kwargs)
                resolved_url = source["url"]
        except SourceNotModified:
            not_modified = True
    _FETCH_EXCHANGE.set(None)
    if not not_modified:
        # Validators only describe the whole source when one plain GET produced it.
        etag = last_modified = None
        responses = exchange["responses"]
        if (
            len(responses) == 1
            and responses[0][0] == 200
            and not _is_goodreads_blog_source(source["url"])
        ):
            _, etag, last_modified = responses[0]
        fetched = {
            "digest": source_fetch_state.items_digest(items),
            "etag": etag,
            "last_modified": last_modified,
        }
        source["_fetched"] = fetched
    if not_modified or (
        previous and previous["digest"] == fetched["digest"] and not _AWAITING_WORK_IDS.get()
    ):
        await _wait_for_source_commit_gate()
        source["_unchanged"] = True
        return await asyncio.to_thread(
            source_fetch_state.record_unchanged,
            source,
            previous if not_modified else {**previous, **fetched},
        )
    parse_url = _LAST_SOURCE_PARSE_URL.get() or resolved_url
    raw_count = len(items)
    configured_filters = normalize_source_filters(source.get("filters"))
    cleaned = _clean_parsed_subjects(items)
    # Keep untagged rows in the candidate pool until catalog enrichment and
    # background quality audits have had a chance to supply subjects. Known
    # non-matches are removed before the provider pass.
    possible = filter_source_items(
        cleaned,
        configured_filters,
        allow_untagged=True,
    )

    # A prior scan or quality pass may already know identifiers and catalog
    # fields that the current feed omits. Hydrate stored metadata first and
    # skip recently checked items so warm scans do not repeat sparse lookups.
    await _wait_for_source_commit_gate()
    scan_started_at = datetime.now(UTC)
    possible_keys = list(
        dict.fromkeys(
            normalize_key(item["title"], item.get("author", "Unknown author"))
            for item in possible
        )
    )
    stored_candidates = (
        await asyncio.to_thread(_load_stored_scan_candidates, possible_keys)
        if possible_keys
        else {}
    )
    due_for_enrichment_ids = set()
    for item_index, item in enumerate(possible):
        item["_scan_enrichment_id"] = item_index
        item["_source_provided_fields"] = [
            field for field in ("description", "cover_url", "release_date", "genres")
            if item.get(field) or (field == "genres" and item.get("_series_tags"))
        ]
        item["_source_provider_id"] = str(source["id"])
        stored = stored_candidates.get(
            normalize_key(item["title"], item.get("author", "Unknown author")),
            {},
        )
        enabled_source_urls = list(stored.get("_enabled_source_urls") or [])
        if (
            stored.get("source_enabled", 1)
            and stored.get("source_url")
            and str(stored["source_url"]) not in enabled_source_urls
        ):
            enabled_source_urls.append(str(stored["source_url"]))
        if enabled_source_urls:
            item["_enabled_source_urls"] = tuple(enabled_source_urls)
        enabled_feed_urls = list(stored.get("_enabled_feed_urls") or [])
        if (
            stored.get("source_enabled", 1)
            and stored.get("source_feed_url")
            and str(stored["source_feed_url"]) not in enabled_feed_urls
        ):
            enabled_feed_urls.append(str(stored["source_feed_url"]))
        if enabled_feed_urls:
            item["_enabled_feed_urls"] = tuple(enabled_feed_urls)
        known_isbn13, known_isbn10 = _extract_isbn_parts_from_urls(
            [stored.get("isbn13", ""), stored.get("isbn10", "")],
            *enabled_source_urls,
        )
        source_isbn13, source_isbn10 = isbn_parts_from_source(
            [item.get("isbn13"), item.get("isbn10"), item.get("isbn")],
            item.get("source_url", source["url"]),
        )
        if source_isbn10 and canonical_isbn(source_isbn10) != source_isbn13:
            item.pop("page_count", None)
            item.pop("isbn10", None)
            item.pop("isbn", None)
            source_isbn10 = ""
        if known_isbn13 and not source_isbn13:
            # Don't stamp a title-only listing's count with a stored ISBN.
            item.pop("page_count", None)
        has_new_source_isbn = bool(
            (source_isbn13 or source_isbn10) and not (known_isbn13 or known_isbn10)
        )
        source_matches_known_isbn = _returned_identifiers_match_read(
            [source_isbn13, source_isbn10], known_isbn13, known_isbn10
        )
        if (
            (known_isbn13 or known_isbn10)
            and (source_isbn13 or source_isbn10)
            and not source_matches_known_isbn
        ):
            # Candidate rows are keyed by title and author, so a source can
            # occasionally expose another edition ISBN for the same book.
            # Keep the stored edition and drop the incoming edition's length
            # before the catalog lookup can fill it using the retained ISBN.
            item.pop("page_count", None)
            item.pop("isbn10", None)
            item.pop("isbn", None)
            isbn13, isbn10 = known_isbn13, known_isbn10
        else:
            isbn13, isbn10 = _extract_isbn_parts_from_urls(
                [item.get("isbn13"), item.get("isbn10"), item.get("isbn"), known_isbn13, known_isbn10],
                item.get("source_url", source["url"]),
                *enabled_source_urls,
            )
        if isbn13:
            item["isbn13"] = isbn13
        if isbn10:
            item["isbn10"] = isbn10
        known_work_id = _extract_openlibrary_work_id_from_urls(
            item,
            stored.get("openlibrary_work_id", ""),
            item.get("source_url", source["url"]),
            *enabled_source_urls,
        )
        if known_work_id and not item.get("openlibrary_work_id"):
            item["openlibrary_work_id"] = known_work_id
        stored_description = str(stored.get("description") or "")
        if (
            not _clean_text(item.get("description"), 4000)
            and _clean_text(stored_description, 4000)
            and not (_is_apple_source(source["url"]) and _is_apple_price_table_text(stored_description))
        ):
            item["description"] = stored_description
        if not item.get("release_date") and stored.get("release_date"):
            item["release_date"] = stored["release_date"]
            if not item.get("date_kind") and stored.get("date_kind"):
                item["date_kind"] = stored["date_kind"]
        stored_genres = _stored_genre_values(stored.get("genres", []))
        if stored_genres:
            item["genres"] = normalize_subjects(
                stored_genres + normalize_subjects(item.get("genres", []), limit=METADATA_GENRE_LIMIT),
                limit=METADATA_GENRE_LIMIT,
            )
        stored_cover = str(stored.get("cover_url") or "")
        incoming_cover = str(item.get("cover_url") or "")
        apple_cover_upgrade = (
            _apple_artwork_dimension(incoming_cover) > _apple_artwork_dimension(stored_cover)
            and _apple_artwork_dimension(stored_cover) > 0
        )
        if (
            stored_cover
            and not is_weak_cover_url(stored_cover)
            and not _is_apple_spacer_image(stored_cover)
            and not apple_cover_upgrade
        ):
            item["cover_url"] = stored_cover
            if (
                stored_cover != incoming_cover
                and "cover_url" in item["_source_provided_fields"]
            ):
                item["_source_provided_fields"] = [
                    field
                    for field in item["_source_provided_fields"]
                    if field != "cover_url"
                ]
        if _scan_item_due_for_enrichment(
            item,
            stored,
            now=scan_started_at,
            has_new_source_isbn=has_new_source_isbn,
        ):
            due_for_enrichment_ids.add(item_index)

    # Stored catalog genres hydrated from SQLite may already disqualify an item
    # before spending any scan enrichment budget on it.
    possible = filter_source_items(
        possible,
        configured_filters,
        allow_untagged=True,
    )

    scan_feed_urls = tuple(
        dict.fromkeys(
            candidate_url
            for candidate_url in (parse_url, resolved_url, source["url"])
            if candidate_url
        )
    )
    scan_feed_url = (
        scan_feed_urls[0] if len(scan_feed_urls) == 1 else scan_feed_urls
    )

    def _item_allowed_feed_urls(item):
        extra = tuple(
            dict.fromkeys(
                url
                for url in (
                    *scan_feed_urls,
                    *(item.get("_enabled_source_urls") or ()),
                    *(item.get("_enabled_feed_urls") or ()),
                )
                if url
            )
        )
        return extra[0] if len(extra) == 1 else extra

    for item in possible:
        if item.get("_enabled_source_urls") or item.get("_enabled_feed_urls"):
            item["_feed_url"] = _item_allowed_feed_urls(item)

    def enrichment_priority(item):
        isbn13, isbn10 = _extract_isbn_parts_from_urls(
            [item.get("isbn13"), item.get("isbn10"), item.get("isbn")],
            item.get("source_url", source["url"]),
            *(item.get("_enabled_source_urls") or ()),
        )
        source_cover = safe_cover_url(
            item.get("cover_url", ""),
            item.get("source_url", ""),
            item.get("_feed_url") or scan_feed_url,
        )
        return (
            bool(item.get("genres")) if configured_filters["include_genres"] else False,
            not bool(isbn13 or isbn10),
            bool(source_cover),
        )

    batch_size = max(1, int(SOURCE_METADATA_ENRICHMENT_BATCH_SIZE))
    max_enrichment_items = batch_size * max(1, int(SOURCE_METADATA_ENRICHMENT_MAX_BATCHES))
    enrichment_pool = sorted(
        (
            item
            for item in possible
            if item.get("_scan_enrichment_id") in due_for_enrichment_ids
        ),
        key=enrichment_priority,
    )[:max_enrichment_items]
    enriched_by_id = {}
    persisted_enrichment_ids = set()
    for start in range(0, len(enrichment_pool), batch_size):
        batch = enrichment_pool[start : start + batch_size]
        publisher_batch = await enrich_penguin_random_house_items(batch)
        enriched_batch = await _call_enrich_book_metadata(
            _clean_parsed_subjects(publisher_batch),
            feed_url=scan_feed_url,
        )
        cleaned_chunk = _clean_parsed_subjects(enriched_batch)
        for source_item, enriched_item in zip(batch, cleaned_chunk):
            enrichment_id = enriched_item.get(
                "_scan_enrichment_id", source_item.get("_scan_enrichment_id")
            )
            if enrichment_id is not None:
                enriched_by_id[enrichment_id] = enriched_item
                persisted_enrichment_ids.add(enrichment_id)
        chunk_accepted = filter_source_items(
            cleaned_chunk, configured_filters, allow_untagged=True,
        )
        if chunk_accepted:
            chunk_checked_at = datetime.now(UTC).isoformat(timespec="microseconds")
            chunk_to_persist = [
                {k: v for k, v in item.items() if k != "_scan_enrichment_id"}
                for item in chunk_accepted
            ]
            await asyncio.to_thread(
                _persist_scanned_candidate_chunk,
                source,
                chunk_to_persist,
                chunk_checked_at,
            )

    merged_items = [
        enriched_by_id.get(item.get("_scan_enrichment_id"), item)
        for item in possible
    ]
    unpersisted_items = [
        {k: v for k, v in item.items() if k != "_scan_enrichment_id"}
        for item in merged_items
        if item.get("_scan_enrichment_id") not in persisted_enrichment_ids
    ]
    for item in merged_items:
        item.pop("_scan_enrichment_id", None)
    items = filter_source_items(
        _clean_parsed_subjects(merged_items),
        configured_filters,
        allow_untagged=True,
    )
    remaining_items = filter_source_items(
        _clean_parsed_subjects(unpersisted_items),
        configured_filters,
        allow_untagged=True,
    )
    finalize_params = inspect.signature(_finalize_scanned_source_items).parameters
    accepts_resolved_url = "resolved_url" in finalize_params or any(
        param.kind in {inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD}
        for param in finalize_params.values()
    )
    if accepts_resolved_url:
        await asyncio.to_thread(
            _finalize_scanned_source_items,
            source,
            items,
            remaining_items,
            raw_count,
            resolved_url,
        )
    else:
        await asyncio.to_thread(
            _finalize_scanned_source_items,
            source,
            items,
            remaining_items,
            raw_count,
        )
    return len(items)


_PASTED_ISBN_RE = re.compile(r"\b(?:97[89][-\s]?)?\d{1,5}[-\s]?\d{1,7}[-\s]?\d{1,7}[-\s]?[\dXx]\b")
_PASTED_HTML_TAG_RE = re.compile(
    r"</?(?:a|abbr|address|article|aside|b|blockquote|body|br|caption|cite|code|dd|del|details|dfn|div|dl|dt|em|fieldset|figcaption|figure|footer|form|h[1-6]|head|header|hr|html|i|img|ins|kbd|li|main|mark|nav|noscript|ol|p|pre|q|s|script|section|small|span|strong|style|sub|summary|sup|table|tbody|td|tfoot|th|thead|time|title|tr|u|ul)\b[^>]*>",
    re.IGNORECASE,
)
_PASTED_HTML_BLOCK_TAGS = frozenset(
    {
        "address",
        "article",
        "aside",
        "blockquote",
        "dd",
        "details",
        "div",
        "dl",
        "dt",
        "fieldset",
        "figcaption",
        "figure",
        "footer",
        "form",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "header",
        "hr",
        "li",
        "main",
        "nav",
        "ol",
        "p",
        "pre",
        "section",
        "summary",
        "table",
        "tbody",
        "td",
        "tfoot",
        "th",
        "thead",
        "tr",
        "ul",
    }
)
_PASTED_HTML_INLINE_TAGS = frozenset(
    {
        "a",
        "abbr",
        "b",
        "cite",
        "code",
        "del",
        "dfn",
        "em",
        "i",
        "ins",
        "kbd",
        "mark",
        "q",
        "s",
        "small",
        "span",
        "strong",
        "sub",
        "sup",
        "time",
        "u",
    }
)
_PASTED_MD_LINK_RE = re.compile(r"\[([^\[\]]+)\]\(([^()\s]+)\)")
_PASTED_TRAILING_YEAR_RE = re.compile(r",\s*(?:19|20)\d{2}\s*$")
_PASTED_PAREN_SERIES_RE = re.compile(
    r"\b(?:book|volume|vol\.|part|chapter|episode|edition|series|trilogy|quartet|duology|omnibus)\b",
    re.IGNORECASE,
)
_PASTED_NON_AUTHOR_PAREN_TOKENS = frozenset(
    {
        "hardcover",
        "paperback",
        "ebook",
        "e-book",
        "audiobook",
        "audio",
        "pbk",
        "hc",
        "tpb",
        "novel",
        "memoir",
        "nonfiction",
        "fiction",
        "poetry",
        "essays",
        "anthology",
        "reprint",
        "illustrated",
        "abridged",
        "unabridged",
    }
)
_PASTED_COLON_IGNORED_PREFIXES = frozenset(
    {
        "isbn",
        "isbn-10",
        "isbn-13",
        "isbn10",
        "isbn13",
        "url",
        "link",
        "note",
        "notes",
        "source",
        "category",
        "genre",
        "genres",
        "section",
        "part",
        "chapter",
        "book",
        "volume",
        "vol",
        "vol.",
        "series",
        "http",
        "https",
        "ftp",
    }
)
PASTED_SKIP_REASONS_LIMIT = 50
_PASTED_SKIP_SNIPPET_LIMIT = 140


def _clean_pasted_title(value: str) -> str:
    cleaned = _clean_text(value, 500).strip(" \"'“”‘’")
    # Title-case ALL CAPS headlines like NYT Notable Books ("THE MINISTRY OF TIME").
    if len(cleaned) >= 4 and cleaned.isupper():
        cleaned = cleaned.title()
    return cleaned


def _clean_pasted_author(value: str) -> str:
    cleaned = _clean_text(value, 300).strip(" .,;:\"'“”‘’")
    paren_idx = cleaned.rfind("(")
    if paren_idx > 0 and cleaned.endswith(")"):
        cleaned = cleaned[:paren_idx].strip(" .,;:")
    return cleaned


def _strip_pasted_markdown_links(line: str) -> str:
    if "[" not in line or "](" not in line:
        return line
    return _PASTED_MD_LINK_RE.sub(r"\1", line).strip()


def _strip_pasted_line_prefix(line: str) -> str:
    s = line.strip()
    if not s:
        return ""
    if s[0] in "-*•·–—":
        return s[1:].strip()
    idx = 0
    while idx < len(s) and s[idx].isdigit():
        idx += 1
    if idx > 0 and idx < len(s) and s[idx] in ".)":
        return s[idx + 1 :].strip()
    return s


_PASTED_AUTHOR_ABBREVIATIONS = frozenset(
    {
        "jr",
        "sr",
        "dr",
        "mr",
        "mrs",
        "ms",
        "st",
        "ste",
        "prof",
        "rev",
        "gen",
        "col",
        "lt",
        "sgt",
        "capt",
        "hon",
        "phd",
        "md",
        "esq",
        "mt",
    }
)


def _find_author_sentence_period(part: str, limit: int) -> int:
    idx = part.find(".", 1, limit)
    while idx != -1:
        start = idx
        while start > 0 and part[start - 1].isalpha():
            start -= 1
        token = part[start:idx]
        after = part[idx + 1] if idx + 1 < len(part) else ""
        is_single_initial = len(token) == 1
        is_abbreviation = token.lower() in _PASTED_AUTHOR_ABBREVIATIONS
        is_mid_token = bool(after and not after.isspace())
        if not is_single_initial and not is_abbreviation and not is_mid_token:
            return idx
        idx = part.find(".", idx + 1, limit)
    return -1


def _split_author_and_rest(raw_author_part: str) -> tuple[str, str]:
    part = raw_author_part.strip()
    paren_idx = part.find("(")
    dot_limit = paren_idx if paren_idx > 0 else len(part)
    dot_idx = _find_author_sentence_period(part, dot_limit)
    cut_positions = [pos for pos in (dot_idx, paren_idx) if pos > 0]
    if cut_positions:
        cut = min(cut_positions)
        author = part[:cut].strip()
        rest = part[cut:].lstrip(". ").strip()
        return author, rest
    return part, ""


def _paren_depth_before(text: str, pos: int) -> int:
    depth = 0
    for ch in text[:pos]:
        if ch == "(":
            depth += 1
        elif ch == ")" and depth > 0:
            depth -= 1
    return depth


_PASTED_BY_ROLE_WORDS = frozenset(
    {
        "translated",
        "edited",
        "illustrated",
        "narrated",
        "read",
        "foreword",
        "introduction",
        "adapted",
        "retold",
        "compiled",
        "selected",
    }
)


_PASTED_BY_ROLE_CLAUSE_RE = re.compile(
    r"[,;]?\s+(?:" + "|".join(sorted(_PASTED_BY_ROLE_WORDS)) + r")\s+by\s+.*$",
    re.IGNORECASE,
)


def _extract_pasted_html_text(text: str) -> str:
    if "<" not in text or ">" not in text or not _PASTED_HTML_TAG_RE.search(text):
        return text
    soup = BeautifulSoup(text, "html.parser")
    for tag in soup.find_all(["script", "style"]):
        tag.decompose()
    chunks: list[str] = []

    def _walk(node, *, in_inline: bool = False) -> None:
        if isinstance(node, Tag):
            name = (node.name or "").lower()
            if name in ("script", "style"):
                return
            if name == "br":
                chunks.append("\n")
                return
            is_block = name in _PASTED_HTML_BLOCK_TAGS
            next_inline = in_inline or (name in _PASTED_HTML_INLINE_TAGS)
            if is_block:
                chunks.append("\n")
                next_inline = False
            for child in node.children:
                _walk(child, in_inline=next_inline)
            if is_block:
                chunks.append("\n")
        elif isinstance(node, NavigableString) and not isinstance(
            node, (Comment, Declaration, Doctype, ProcessingInstruction)
        ):
            val = str(node)
            if in_inline and ("\n" in val or "\r" in val):
                val = re.sub(r"[\r\n]+", " ", val)
            chunks.append(val)

    _walk(soup)
    return "".join(chunks)


def _is_valid_pasted_isbn_token(token: str) -> bool:
    compact = re.sub(r"[-\s]", "", token)
    if len(compact) == 13:
        return compact.isdigit() and compact.startswith(("978", "979"))
    if len(compact) == 10:
        return compact[:9].isdigit() and (compact[9].isdigit() or compact[9] in "Xx")
    return False


def _find_pasted_isbn_label_start(text: str, isbn_start: int, min_pos: int) -> int:
    pos = isbn_start
    while pos > min_pos and text[pos - 1].isspace():
        pos -= 1
    if pos > min_pos and text[pos - 1] in ":#":
        pos -= 1
        while pos > min_pos and text[pos - 1].isspace():
            pos -= 1
    if pos - 2 >= min_pos and text[pos - 2 : pos] in ("10", "13"):
        suffix_start = pos - 2
        if suffix_start > min_pos and (
            text[suffix_start - 1] == "-" or text[suffix_start - 1].isspace()
        ):
            suffix_start -= 1
        if (
            suffix_start - 4 >= min_pos
            and text[suffix_start - 4 : suffix_start].lower() == "isbn"
        ):
            label_start = suffix_start - 4
            if label_start == 0 or not (
                text[label_start - 1].isalnum() or text[label_start - 1] == "_"
            ):
                return label_start
    if pos - 4 >= min_pos and text[pos - 4 : pos].lower() == "isbn":
        label_start = pos - 4
        if label_start == 0 or not (
            text[label_start - 1].isalnum() or text[label_start - 1] == "_"
        ):
            return label_start
    return isbn_start


def _strip_pasted_punct_before_closers(text: str) -> str:
    out: list[str] = []
    for ch in text:
        if ch in ".)]":
            idx = len(out)
            while idx > 0 and out[idx - 1].isspace():
                idx -= 1
            punct_idx = idx
            while punct_idx > 0 and out[punct_idx - 1] in ",;:":
                punct_idx -= 1
            if punct_idx < idx:
                del out[punct_idx:]
        out.append(ch)
    return "".join(out)


def _strip_pasted_isbn(text: str) -> tuple[str, str]:
    isbn_val = ""
    parts: list[str] = []
    last_pos = 0
    for match in _PASTED_ISBN_RE.finditer(text):
        token = match.group(0)
        if not _is_valid_pasted_isbn_token(token):
            continue
        if not isbn_val:
            isbn_val = token
        span_start = _find_pasted_isbn_label_start(text, match.start(), last_pos)
        parts.append(text[last_pos:span_start])
        last_pos = match.end()
    if not isbn_val:
        return text, ""
    parts.append(text[last_pos:])
    cleaned = "".join(parts)
    cleaned = re.sub(r"\([\s,;:\-–—|.]*\)", "", cleaned)
    cleaned = re.sub(r"\[[\s,;:\-–—|.]*\]", "", cleaned)
    cleaned = re.sub(r"([(\[])\s*[,;:]+\s*", r"\1", cleaned)
    cleaned = _strip_pasted_punct_before_closers(cleaned)
    cleaned = " ".join(cleaned.split()).strip(" ,;:|–—-")
    if not cleaned.strip(" .,:;|–—-"):
        return "", isbn_val
    return cleaned, isbn_val


def _normalize_pasted_author_and_rest(raw_author_part: str) -> tuple[str, str]:
    cleaned_part, _ = _strip_pasted_isbn(raw_author_part)
    author, rest = _split_author_and_rest(cleaned_part)
    author = _PASTED_BY_ROLE_CLAUSE_RE.sub("", author).strip(" ,;")
    return author, rest


def _parse_pasted_line_by(line: str) -> tuple[str, str, str] | None:
    lower = line.lower()
    for marker in (", by ", " by "):
        candidates: list[int] = []
        search_start = 1
        while True:
            pos = lower.find(marker, search_start)
            if pos == -1:
                break
            if (
                _paren_depth_before(line, pos) == 0
                and _find_author_sentence_period(line, pos) == -1
            ):
                candidates.append(pos)
            search_start = pos + 1
        for pos in reversed(candidates):
            title = line[:pos].strip()
            preceding = title.split()[-1].strip(".,;:()[]").lower() if title else ""
            if preceding in _PASTED_BY_ROLE_WORDS:
                continue
            author_part = line[pos + len(marker) :].strip()
            if title and author_part:
                author, rest = _normalize_pasted_author_and_rest(author_part)
                if author:
                    return title, author, rest
    return None


def _parse_pasted_line_sep(line: str) -> tuple[str, str, str] | None:
    for sep in (" — ", " – ", " - ", " | "):
        candidates: list[int] = []
        search_start = 1
        while True:
            pos = line.find(sep, search_start)
            if pos == -1:
                break
            if (
                _paren_depth_before(line, pos) == 0
                and _find_author_sentence_period(line, pos) == -1
            ):
                candidates.append(pos)
            search_start = pos + 1
        for pos in reversed(candidates):
            title = line[:pos].strip()
            author_part = line[pos + len(sep) :].strip()
            if title and author_part:
                author, rest = _normalize_pasted_author_and_rest(author_part)
                if author:
                    return title, author, rest
    return None


def _parse_pasted_line_paren(line: str) -> tuple[str, str] | None:
    if not line.endswith(")"):
        return None
    open_idx = line.rfind("(")
    if open_idx <= 0:
        return None
    title = line[:open_idx].strip()
    inside = line[open_idx + 1 : -1].strip()
    if not title or not inside:
        return None
    if any(sym in inside for sym in ("$", "£", "€", "://")):
        return None
    author = _PASTED_TRAILING_YEAR_RE.sub("", inside).strip(" .,;:")
    if len(author) < 2 or not any(ch.isalpha() for ch in author):
        return None
    if any(ch.isdigit() for ch in author) or "#" in author:
        return None
    if author.lower() in _PASTED_NON_AUTHOR_PAREN_TOKENS:
        return None
    if _PASTED_PAREN_SERIES_RE.search(author):
        return None
    return title, author


def _parse_pasted_line_colon(line: str) -> tuple[str, str] | None:
    if "://" in line:
        return None
    pos = line.find(": ")
    if pos <= 0:
        return None
    author = line[:pos].strip()
    title = line[pos + 2 :].strip()
    if not author or not title:
        return None
    if len(author) < 2 or len(author) > 120 or not any(ch.isalpha() for ch in author):
        return None
    if any(ch.isdigit() for ch in author):
        return None
    if any(sym in author for sym in ("?", "!", ";", "/", "[", "]", "(", ")")):
        return None
    words = author.split()
    if len(words) < 2:
        return None
    if (
        author.lower() in _PASTED_COLON_IGNORED_PREFIXES
        or words[0].lower() in _PASTED_COLON_IGNORED_PREFIXES
    ):
        return None
    if len(title) < 2:
        return None
    return title, author


def parse_pasted_book_list_detailed(
    raw_text: str,
    source_url: str = "",
    *,
    max_skip_reasons: int = PASTED_SKIP_REASONS_LIMIT,
) -> dict:
    """Extract book items and per-line diagnostics from pasted plain text, Markdown, or HTML."""
    text = str(raw_text or "").strip()
    if not text:
        return {
            "items": [],
            "total_lines": 0,
            "skipped": 0,
            "skip_reasons": [],
            "truncated": False,
        }

    text = _extract_pasted_html_text(text)

    numbered_lines: list[tuple[int, str]] = []
    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        normalized = " ".join(raw_line.split())
        if normalized:
            numbered_lines.append((line_no, normalized))

    max_items = max(1, int(settings.source_max_items))
    max_reasons = max(1, int(max_skip_reasons))
    items: list[dict] = []
    seen_keys: set[str] = set()
    skip_reasons: list[dict] = []
    skipped = 0
    truncated = False
    index = 0

    def record_skip(line_no: int, raw_line: str, reason: str) -> None:
        nonlocal skipped, truncated
        skipped += 1
        if len(skip_reasons) < max_reasons:
            skip_reasons.append(
                {
                    "line": line_no,
                    "text": _clean_text(raw_line, _PASTED_SKIP_SNIPPET_LIMIT),
                    "reason": reason,
                }
            )
        else:
            truncated = True

    def add_item(
        line_no: int,
        raw_line: str,
        title: str,
        author: str,
        description: str = "",
        isbn: str = "",
    ) -> None:
        nonlocal truncated
        if len(items) >= max_items:
            truncated = True
            record_skip(
                line_no,
                raw_line,
                f"Exceeded maximum of {max_items} books per pasted list",
            )
            return
        cleaned_title = _clean_pasted_title(title)
        cleaned_author = _clean_pasted_author(author)
        if len(cleaned_title) < 2:
            record_skip(line_no, raw_line, "Title is too short")
            return
        if len(cleaned_author) < 2 and not isbn:
            record_skip(line_no, raw_line, "Author is missing or too short")
            return
        resolved_author = cleaned_author or "Unknown author"
        key = normalize_key(cleaned_title, resolved_author)
        if key in seen_keys:
            record_skip(line_no, raw_line, "Duplicate entry in pasted text")
            return
        seen_keys.add(key)
        entry: dict = {
            "title": cleaned_title,
            "author": resolved_author,
            "description": _clean_text(description, 4000),
            "source_url": source_url,
            "genres": [],
        }
        if isbn:
            entry["isbn"] = isbn
        items.append(entry)

    while index < len(numbered_lines):
        line_no, raw_line = numbered_lines[index]
        line = _strip_pasted_markdown_links(_strip_pasted_line_prefix(raw_line))
        if not line:
            record_skip(line_no, raw_line, "No book title or author found on this line")
            index += 1
            continue

        if len(items) >= max_items:
            truncated = True
            record_skip(
                line_no,
                raw_line,
                f"Exceeded maximum of {max_items} books per pasted list",
            )
            index += 1
            continue

        line, isbn_val = _strip_pasted_isbn(line)
        if not line:
            record_skip(line_no, raw_line, "No book title or author found on this line")
            index += 1
            continue

        # Copied review pages include image alt text and prose with apparent
        # author separators ("by" or an em dash). Keep the actual heading/byline.
        if re.match(r'^the (?:book )?cover of [“"].+[”"],? by ', line, re.IGNORECASE):
            record_skip(line_no, raw_line, "Book cover caption")
            index += 1
            continue
        if re.match(r'^for fans of [“"].+[”"],? by ', line, re.IGNORECASE):
            record_skip(line_no, raw_line, "Book comparison")
            index += 1
            continue
        if len(line) > 180 and line.lower().endswith("read our review."):
            record_skip(line_no, raw_line, "Book review paragraph")
            index += 1
            continue

        # Two-line format: "Title" followed by "By Author"
        if index + 1 < len(numbered_lines):
            _next_line_no, next_raw = numbered_lines[index + 1]
            next_line = _strip_pasted_markdown_links(_strip_pasted_line_prefix(next_raw))
            next_line, next_isbn_val = _strip_pasted_isbn(next_line)
            if (
                next_line.lower().startswith("by ")
                and len(line) <= 180
                and _parse_pasted_line_by(line) is None
            ):
                author, rest = _normalize_pasted_author_and_rest(next_line[3:].strip())
                add_item(
                    line_no,
                    f"{raw_line} / {next_raw}",
                    line,
                    author,
                    description=rest,
                    isbn=isbn_val or next_isbn_val,
                )
                index += 2
                continue

        # "TITLE, by Author. (Publisher, $28.) Blurb..."
        by_parsed = _parse_pasted_line_by(line)
        if by_parsed is not None:
            title, author, rest = by_parsed
            add_item(line_no, raw_line, title, author, description=rest, isbn=isbn_val)
            index += 1
            continue

        # "Title — Author" / "Title - Author" / "Title | Author"
        sep_parsed = _parse_pasted_line_sep(line)
        if sep_parsed is not None:
            title, author, rest = sep_parsed
            add_item(line_no, raw_line, title, author, description=rest, isbn=isbn_val)
            index += 1
            continue

        # "Title (Author)"
        paren_parsed = _parse_pasted_line_paren(line)
        if paren_parsed is not None:
            title, author = paren_parsed
            add_item(line_no, raw_line, title, author, isbn=isbn_val)
            index += 1
            continue

        # "Author: Title"
        colon_parsed = _parse_pasted_line_colon(line)
        if colon_parsed is not None:
            title, author = colon_parsed
            add_item(line_no, raw_line, title, author, isbn=isbn_val)
            index += 1
            continue

        record_skip(
            line_no,
            raw_line,
            "Unrecognized format (try 'Title by Author', 'Title — Author', 'Title (Author)', or 'Author: Title')",
        )
        index += 1

    return {
        "items": items[:max_items],
        "total_lines": len(numbered_lines),
        "skipped": skipped,
        "skip_reasons": skip_reasons,
        "truncated": truncated,
    }


def parse_pasted_book_list(raw_text: str, source_url: str = "") -> list[dict]:
    """Extract book items from pasted plain text, article excerpts, or HTML."""
    return parse_pasted_book_list_detailed(raw_text, source_url=source_url)["items"]


def ingest_pasted_source(source: dict, items: list[dict], *, connection=None) -> int:
    """Persist parsed pasted-list items into candidates and update source status."""
    cleaned = _clean_parsed_subjects(items)
    _finalize_scanned_source_items(source, cleaned, cleaned, len(cleaned), connection=connection)
    return len(cleaned)


def append_pasted_source(source: dict, items: list[dict]) -> dict:
    """Append parsed items to an existing pasted source without removing prior candidates."""
    cleaned = _clean_parsed_subjects(items)
    with transaction() as con:
        has_cs = has_candidate_sources_table(con)
        if has_cs:
            existing_rows = con.execute(
                """SELECT c.normalized_key FROM candidates c
                WHERE c.source_id=?
                   OR EXISTS (
                       SELECT 1 FROM candidate_sources cs
                       WHERE cs.candidate_id=c.id AND cs.source_id=?
                   )""",
                (source["id"], source["id"]),
            ).fetchall()
        else:
            existing_rows = con.execute(
                "SELECT normalized_key FROM candidates WHERE source_id=?",
                (source["id"],),
            ).fetchall()
        existing_keys = {str(r["normalized_key"]) for r in existing_rows}

        new_items: list[dict] = []
        duplicates = 0
        for item in cleaned:
            key = normalize_key(item["title"], item.get("author", "Unknown author"))
            if key in existing_keys:
                duplicates += 1
                continue
            existing_keys.add(key)
            new_items.append(item)

        if new_items:
            _persist_scanned_candidate_items(con, source, new_items)

        if has_cs:
            total_row = con.execute(
                """SELECT COUNT(DISTINCT c.id) AS total FROM candidates c
                WHERE c.source_id=?
                   OR EXISTS (
                       SELECT 1 FROM candidate_sources cs
                       WHERE cs.candidate_id=c.id AND cs.source_id=?
                   )""",
                (source["id"], source["id"]),
            ).fetchone()
        else:
            total_row = con.execute(
                "SELECT COUNT(*) AS total FROM candidates WHERE source_id=?",
                (source["id"],),
            ).fetchone()
        total_count = int(total_row["total"]) if total_row else len(existing_keys)
        con.execute(
            "UPDATE sources SET last_status=?, last_scanned_at=CURRENT_TIMESTAMP, last_attempted_at=CURRENT_TIMESTAMP WHERE id=?",
            (f"ok:{total_count}", source["id"]),
        )

    return {
        "added": len(new_items),
        "duplicates": duplicates,
        "total": total_count,
    }

