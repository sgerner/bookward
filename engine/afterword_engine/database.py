import calendar
import functools
import json
import logging
import math
import os
import re
import sqlite3
import tempfile
import threading
import time
import unicodedata
import weakref
from collections.abc import Collection, Iterable, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from datetime import UTC, date, datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import quote, urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from .config import settings
from .covers import (
    METADATA_NORMALIZATION_VERSION,
    canonical_book_source_url,
    fallback_cover_url,
    is_weak_cover_url,
)
from .file_permissions import (
    chmod_private_file,
    clear_chmod_warning_inode,
    is_tolerated_chmod_error,
    record_chmod_warning_inode,
)
from .book_quotes import (
    compute_next_quote_review_interval_days,
    normalize_quote_tag,
    parse_stored_quote_tags,
    validate_quote_review_action,
    validate_quote_review_state,
)
from .custom_lists import (
    collect_smart_list_tags_in_connection,
    delete_personal_tag_in_smart_lists_in_connection,
    rename_personal_tag_in_smart_lists_in_connection,
)
from .identity import (
    ReadIdentityIndex,
    _folded_author_match_key,
    book_author_display_map,
    book_author_identity_keys,
    book_identity,
    book_identity_matches,
    book_row_author_identity_keys_readonly,
    canonical_series_key,
    derive_series_metadata,
    is_series_key_muted,
    normalize_key,
)
from .isbn import isbn_parts_from_amazon_url
from .personal_tags import (
    MAX_PERSONAL_TAG_LENGTH,
    PERSONAL_TAG_LENGTH_ERROR,
    normalize_personal_tags,
    normalize_single_personal_tag,
    parse_stored_personal_tags,
    remove_personal_tag,
    replace_personal_tag,
)
from .book_format import normalize_book_format
from .read_dates import _parse_read_datetime, exact_read_day, read_day
from .review_dimensions import (
    parse_stored_review_dimensions,
    serialize_review_dimensions_for_storage,
)
from .secret_diagnostics import decode_setting_value, diagnose_private_settings
from .overlap_migration import (
    REVERSIBLE_OVERLAP_MIGRATION_MARKER,
    REVERSIBLE_OVERLAP_MIGRATION_VERSION,
)
from .scoring_batch_lineage import (
    SCORING_BATCH_LINEAGE_MIGRATION_MARKER,
    SCORING_BATCH_LINEAGE_MIGRATION_VERSION,
)
from .subjects import normalize_subjects
from . import secrets as _secrets_module
from .secrets import (
    auth_registry_key_path,
    installation_key_path,
    root_profile_key_path,
    seal,
    unseal,
)

_DEFAULT_UNSEAL = unseal
from .tenancy import (
    ProfileDeletedError,
    active_restore_epoch_binding,
    bound_restore_epoch,
    current_profile_id,
    has_database_path_override,
    profile_database_path,
    profile_scope,
    restore_epoch_latch_scope,
    restore_epoch_scope,
    restore_fence_bypassed,
    unbind_restore_epoch,
)

GOODREADS_RSS_STATE_REPAIR_MIGRATION_VERSION = 44
GOODREADS_RSS_STATE_REPAIR_MIGRATION_MARKER = (
    "-- DYNAMIC_REPAIR_GOODREADS_RSS_STATE_V44"
)
EXPLANATION_READ_LINEAGE_INDEX_MIGRATION_VERSION = 45
EXPLANATION_READ_LINEAGE_INDEX_MIGRATION_MARKER = (
    "-- DYNAMIC_EXPLANATION_READ_LINEAGE_INDEX_V45"
)
HARDCOVER_FABLE_SHELF_SOURCES_MIGRATION_VERSION = 46
HARDCOVER_FABLE_SHELF_SOURCES_MIGRATION_MARKER = (
    "-- DYNAMIC_SHELF_ITEMS_MULTI_TRACKER_V46"
)
CUSTOM_CSV_SHELF_SOURCE_MIGRATION_VERSION = 49
CUSTOM_CSV_SHELF_SOURCE_MIGRATION_MARKER = (
    "-- DYNAMIC_SHELF_ITEMS_MULTI_TRACKER_V49"
)
LOGGER = logging.getLogger(__name__)
METADATA_PROVENANCE_MAX_BYTES = 8192
SEEDED_DEFAULT_SOURCES_KEY = "seeded_default_source_urls"
RESTORE_EPOCH_KEY = "restore_epoch"
RESTORE_QUIESCENCE_TIMEOUT_SECONDS = 5.0
SECRET_SETTING_KEYS: frozenset[str] = frozenset(
    {
        "association_google_books_api_key",
        "association_librarything_api_key",
        "digest_discord_webhook_url",
        "digest_smtp_password",
        "digest_smtp_username",
        "digest_webhook_auth_header",
        "digest_webhook_secret",
        "digest_webhook_url",
        "embedding_api_key",
        "librarr_api_key",
        "llm_rerank_api_key",
        "nyt_api_key",
    }
)


class RestoreEpochError(RuntimeError):
    """Raised when a pre-restore task attempts to write after profile recovery."""


class JobClaimError(RuntimeError):
    """Raised when a worker write stage has been cancelled or lost its job lease."""


class SupersededEmbeddingTargetError(RuntimeError):
    """Raised when the active embedding target changes before a background write commits."""


SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL, secret INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS reads (id INTEGER PRIMARY KEY, title TEXT NOT NULL, author TEXT NOT NULL, rating REAL, read_at TEXT, isbn TEXT, source TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, UNIQUE(title, author));
CREATE TABLE IF NOT EXISTS sources (id INTEGER PRIMARY KEY, name TEXT NOT NULL, url TEXT NOT NULL UNIQUE, kind TEXT NOT NULL DEFAULT 'web', enabled INTEGER NOT NULL DEFAULT 1, is_default INTEGER NOT NULL DEFAULT 0, weight REAL NOT NULL DEFAULT 1, last_status TEXT, last_scanned_at TEXT, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS candidates (id INTEGER PRIMARY KEY, title TEXT NOT NULL, author TEXT NOT NULL, description TEXT NOT NULL DEFAULT '', cover_url TEXT NOT NULL DEFAULT '', source_url TEXT NOT NULL DEFAULT '', source_id INTEGER REFERENCES sources(id), release_date TEXT, date_kind TEXT NOT NULL DEFAULT 'unknown', genres TEXT NOT NULL DEFAULT '[]', score REAL NOT NULL DEFAULT 0, explanation TEXT NOT NULL DEFAULT '[]', status TEXT NOT NULL DEFAULT 'new', normalized_key TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS embeddings (entity_type TEXT NOT NULL, entity_id INTEGER NOT NULL, backend TEXT NOT NULL, model TEXT NOT NULL, vector BLOB NOT NULL, dimensions INTEGER NOT NULL, content_hash TEXT NOT NULL, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(entity_type, entity_id, backend, model));
CREATE TABLE IF NOT EXISTS feedback (id INTEGER PRIMARY KEY, candidate_id INTEGER NOT NULL REFERENCES candidates(id), action TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, kind TEXT NOT NULL, status TEXT NOT NULL, progress REAL NOT NULL DEFAULT 0, result TEXT, error TEXT, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, started_at TEXT, finished_at TEXT);
CREATE TABLE IF NOT EXISTS librarr_imports (id INTEGER PRIMARY KEY, candidate_id INTEGER NOT NULL REFERENCES candidates(id), idempotency_key TEXT NOT NULL UNIQUE, status TEXT NOT NULL, remote_id TEXT, error TEXT, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS idx_candidates_status_score ON candidates(status, score DESC);
CREATE INDEX IF NOT EXISTS idx_candidates_source ON candidates(source_id);
CREATE INDEX IF NOT EXISTS idx_reads_rating ON reads(rating);
"""
IMPRESSION_EFFECTIVE_TIME_INDEX_MIGRATION_VERSION = 38
SHELF_EVIDENCE_MATCH_INDEX_MIGRATION_VERSION = 39
LLM_RERANK_SETTINGS_MIGRATION_VERSION = 40
OUTCOME_EVIDENCE_INDEX_MIGRATION_VERSION = 43
LIBRARR_IMPORTS_METADATA_MIGRATION_VERSION = 47
READS_REVIEW_MIGRATION_VERSION = 48
CANDIDATES_NOTE_MIGRATION_VERSION = 50
PAGE_COUNT_MIGRATION_VERSION = 51
READS_EXCLUDE_FROM_RECOMMENDATIONS_MIGRATION_VERSION = 52
PERSONAL_TAGS_MIGRATION_VERSION = 53
READ_COMPLETIONS_MIGRATION_VERSION = 54
SHORTLIST_POSITION_MIGRATION_VERSION = 55
FEEDBACK_PREVIOUS_SHORTLIST_POSITION_MIGRATION_VERSION = 56
OWNED_FORMAT_MIGRATION_VERSION = 57
BOOK_QUOTES_MIGRATION_VERSION = 58
DNF_REASON_MIGRATION_VERSION = 59
READING_CHALLENGES_MIGRATION_VERSION = 60
CUSTOM_LISTS_MIGRATION_VERSION = 61
BOOK_LOANS_MIGRATION_VERSION = 62
CONTENT_WARNINGS_MIGRATION_VERSION = 63
NARRATOR_TRANSLATOR_MIGRATION_VERSION = 64
SHELF_ACQUISITION_MIGRATION_VERSION = 65
AUDIO_MINUTES_MIGRATION_VERSION = 66
RECOMMENDED_BY_MIGRATION_VERSION = 67
MOOD_PACE_MIGRATION_VERSION = 68
BOOK_QUOTES_RESURFACE_MIGRATION_VERSION = 69
PREDICTED_RATINGS_MIGRATION_VERSION = 70
FEEDBACK_CLEARED_CHALLENGE_PROMPT_IDS_MIGRATION_VERSION = 71
REVIEW_DIMENSIONS_MIGRATION_VERSION = 72
RESCORE_PREDICTIONS_MIGRATION_VERSION = 73
BOOK_RELATIONSHIPS_MIGRATION_VERSION = 74
BOOK_HOLDS_MIGRATION_VERSION = 75
SHELF_INVENTORY_MIGRATION_VERSION = 76
BOOK_AWARDS_MIGRATION_VERSION = 77
LANGUAGE_COUNTRY_MIGRATION_VERSION = 78
QUOTE_TAGS_AND_ENTITY_NOTES_MIGRATION_VERSION = 79
BOOK_COPIES_MIGRATION_VERSION = 80
SETTING_FACETS_MIGRATION_VERSION = 81
SOURCE_FETCH_STATE_MIGRATION_VERSION = 82
SCORING_ARCHIVE_MIGRATION_VERSION = 83
READING_CHALLENGES_BINGO_MIGRATION_VERSION = 84
CUSTOM_COVER_URL_MIGRATION_VERSION = 85
STRANDED_BOOK_COPIES_BACKFILL_MIGRATION_VERSION = 86
STRANDED_BOOK_COPIES_BACKFILL_MIGRATION_MARKER = (
    "-- DYNAMIC_BACKFILL_STRANDED_BOOK_COPIES_V86"
)
BOOK_COMPONENTS_MIGRATION_VERSION = 87
PREDICTION_IDENTITY_MIGRATION_VERSION = 88
CATALOG_RATING_MIGRATION_VERSION = 89
COPY_DISPOSITION_REPLACEMENT_VALUE_MIGRATION_VERSION = 90
COPY_CALL_NUMBERS_MIGRATION_VERSION = 91
BOOK_QUOTES_SPACED_REPETITION_MIGRATION_VERSION = 92
DEFERRAL_DATES_MIGRATION_VERSION = 93
CALIBRE_DB_EPUB_SHELF_SOURCES_MIGRATION_VERSION = 94
DATED_SNOOZE_MIGRATION_VERSION = 95
LLM_PAIRWISE_CACHE_MIGRATION_VERSION = 96
PREDICTION_POLICY_CACHE_MIGRATION_VERSION = 97
LIBRARR_DELIVERY_MIGRATION_VERSION = 98
OPENLIBRARY_AVAILABILITY_CACHE_MIGRATION_VERSION = 99
CONTRIBUTOR_ENTITY_NOTES_MIGRATION_VERSION = 100
RERANK_INPUT_GENERATION_MIGRATION_VERSION = 101
OPENING_LINE_PREVIEW_MIGRATION_VERSION = 102
BOOK_COMPANION_LINKS_MIGRATION_VERSION = 103
SMART_CUSTOM_LISTS_MIGRATION_VERSION = 104
READ_COMPLETION_METADATA_MIGRATION_VERSION = 105
DNF_STOPPED_AT_MIGRATION_VERSION = 106
OPENLIBRARY_AUTHOR_BACKLIST_CACHE_MIGRATION_VERSION = 107
READING_CHALLENGES_CHECKLIST_MIGRATION_VERSION = 108
PUBLISHER_IMPRINT_MIGRATION_VERSION = 109
CUSTOM_FIELDS_MIGRATION_VERSION = 110
READS_IS_FAVORITE_MIGRATION_VERSION = 111
CALIBRE_DB_EPUB_SHELF_SOURCES_MIGRATION_MARKER = (
    "-- DYNAMIC_CALIBRE_DB_EPUB_SHELF_SOURCES_V94"
)

DEFER_REASONS = ("date", "release_date", "series_complete")
DEFER_RETURN_STATUSES = ("recommended", "saved", "imported")
_ISO_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")


def normalize_defer_until(value: object) -> str | None:
    """Return a validated ISO calendar date YYYY-MM-DD, or None."""
    if value is None or isinstance(value, bool):
        return None
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    match = _ISO_DATE_RE.match(cleaned)
    if not match:
        return None
    year, month, day = (int(match.group(1)), int(match.group(2)), int(match.group(3)))
    if year < 1900 or year > 2200:
        return None
    try:
        return datetime(year, month, day, tzinfo=UTC).date().isoformat()
    except ValueError:
        return None


def validate_defer_until(value: object) -> str | None:
    """Validate an optional ISO deferral date YYYY-MM-DD, raising ValueError if malformed."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, str):
        raise ValueError("Deferral date must be an ISO date string (YYYY-MM-DD).")
    cleaned = value.strip()
    if not cleaned:
        return None
    normalized = normalize_defer_until(cleaned)
    if normalized is None:
        raise ValueError("Deferral date must be a valid YYYY-MM-DD calendar date.")
    return normalized


def normalize_defer_reason(value: object) -> str | None:
    """Return a canonical deferral reason or None."""
    if value is None or isinstance(value, bool):
        return None
    if not isinstance(value, str):
        return None
    cleaned = value.strip().lower()
    if cleaned in DEFER_REASONS:
        return cleaned
    return None


def validate_defer_reason(value: object) -> str | None:
    """Validate an optional deferral reason, raising ValueError if invalid."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, str):
        raise ValueError(
            f"Deferral reason must be one of: {', '.join(DEFER_REASONS)}."
        )
    cleaned = value.strip().lower()
    if not cleaned:
        return None
    if cleaned not in DEFER_REASONS:
        raise ValueError(
            f"Deferral reason must be one of: {', '.join(DEFER_REASONS)}."
        )
    return cleaned


def normalize_defer_return_status(value: object) -> str | None:
    """Return a canonical deferral return status ('recommended', 'saved', 'imported') or None."""
    if value is None or isinstance(value, bool):
        return None
    if not isinstance(value, str):
        return None
    cleaned = value.strip().lower()
    if cleaned in DEFER_RETURN_STATUSES:
        return cleaned
    return None


def candidate_defer_return_sql(con: sqlite3.Connection) -> str:
    """Read the shortlist return status in queries also used before migration 93."""
    if con.execute("SELECT 1 FROM pragma_table_info('candidates') WHERE name='defer_return_status'").fetchone():
        return "c.defer_return_status"
    return "NULL"


def candidate_on_shortlist_sql(con: sqlite3.Connection, alias: str = "c") -> str:
    """Return SQL predicate matching active and snoozed shortlist candidates."""
    prefix = f"{alias}." if alias else ""
    status_col = f"{prefix}status"
    if candidate_defer_return_sql(con) == "NULL":
        return f"{status_col} IN ('saved','imported')"
    return (
        f"({status_col} IN ('saved','imported') "
        f"OR ({status_col}='maybe_later' AND {prefix}defer_return_status IN ('saved','imported')))"
    )


def is_on_shortlist(status: object, defer_return_status: object) -> bool:
    """Return True for saved books, including those snoozed off the shortlist."""
    if status == "maybe_later":
        status = defer_return_status
    return status in ("saved", "imported")


def wake_due_deferrals() -> int:
    """Write every due deferral back to its return status; return how many woke.

    Runs before a profile's request or worker work, so the rest of the engine
    only reads ``status``. "Due" means the date has arrived where the person who
    snoozed is. Nothing is written unless a row is due.
    """
    pending = (
        "FROM candidates WHERE status IN ('maybe_later','dnf') AND defer_until IS NOT NULL"
    )
    with connect() as con:
        earliest = con.execute(f"SELECT MIN(defer_until) {pending}").fetchone()[0]
        if earliest is None:
            return 0
        name = private_setting("defer_timezone", connection=con) or private_setting(
            "digest_timezone", connection=con
        )
    try:
        zone = ZoneInfo(name or "UTC")
    except (ZoneInfoNotFoundError, ValueError, OSError):
        zone = ZoneInfo("UTC")
    today = datetime.now(zone).date().isoformat()
    if str(earliest) > today:
        return 0
    with transaction() as con:
        return con.execute(
            "UPDATE candidates SET "
            "status=COALESCE(defer_return_status, CASE WHEN status='dnf' THEN 'saved' ELSE 'recommended' END),"
            "dnf_reason=CASE WHEN status='dnf' THEN NULL ELSE dnf_reason END,"
            "affects_taste=CASE WHEN status='dnf' THEN NULL ELSE affects_taste END,"
            "defer_until=NULL,defer_reason=NULL,defer_return_status=NULL,"
            "updated_at=CURRENT_TIMESTAMP "
            "WHERE status IN ('maybe_later','dnf') AND defer_until IS NOT NULL AND defer_until<=?",
            (today,),
        ).rowcount


MAX_CONTRIBUTOR_CREDIT_LENGTH = 300
MIN_AUDIO_MINUTES = 1
MAX_AUDIO_MINUTES = 60_000


def normalize_audio_minutes(value: object) -> int | None:
    """Return a positive audio duration in minutes within safe bounds, or None."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        parsed = value
    else:
        return None
    if parsed < MIN_AUDIO_MINUTES or parsed > MAX_AUDIO_MINUTES:
        return None
    return parsed


def validate_audio_minutes_input(value: object) -> int | None:
    """Validate an API audio_minutes input, allowing None or a bounded positive int."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(
            f"audio_minutes must be a whole number between {MIN_AUDIO_MINUTES} and {MAX_AUDIO_MINUTES:,}, or null."
        )
    if value < MIN_AUDIO_MINUTES or value > MAX_AUDIO_MINUTES:
        raise ValueError(
            f"audio_minutes must be a whole number between {MIN_AUDIO_MINUTES} and {MAX_AUDIO_MINUTES:,}, or null."
        )
    return value


def normalize_contributor_credit(
    value: object, *, max_length: int = MAX_CONTRIBUTOR_CREDIT_LENGTH
) -> str | None:
    """Trim whitespace, collapse internal spaces, cap length, and return None when empty."""
    if value is None or isinstance(value, bool):
        return None
    cleaned = re.sub(r"\s+", " ", str(value)).strip()
    if not cleaned:
        return None
    if len(cleaned) > max_length:
        cleaned = cleaned[:max_length].strip()
    return cleaned or None


def join_contributor_credits(
    values: Sequence[object], *, max_length: int = MAX_CONTRIBUTOR_CREDIT_LENGTH
) -> str | None:
    """Normalize, deduplicate case-insensitively, and join contributor credits with ', '."""
    seen: set[str] = set()
    parts: list[str] = []
    for raw in values:
        cleaned = normalize_contributor_credit(raw, max_length=max_length)
        if not cleaned:
            continue
        key = cleaned.casefold()
        if key in seen:
            continue
        seen.add(key)
        parts.append(cleaned)
    if not parts:
        return None
    return normalize_contributor_credit(", ".join(parts), max_length=max_length)


def sql_impression_timestamp_us(column_expr: str) -> str:
    """Build a deterministic SQLite UTC-microsecond expression matching ``_read_time``."""
    s = f"upper(replace(replace(trim({column_expr}), '/', '-'), ',', '.'))"
    rest = f"substr({s}, 21)"
    tz_dot = f"ltrim({rest}, '0123456789')"
    frac = f"substr({rest}, 1, length({rest}) - length({tz_dot}))"
    whole = (
        f"CASE "
        f"WHEN substr({s}, 20, 1) = '.' THEN "
        f"CASE WHEN length({frac}) = 0 THEN NULL "
        f"ELSE substr({s}, 1, 19) || (CASE "
        f"WHEN {tz_dot} GLOB '[+-][0-9][0-9][0-9][0-9]' THEN substr({tz_dot}, 1, 3) || ':' || substr({tz_dot}, 4, 2) "
        f"WHEN {tz_dot} GLOB '[+-][0-9][0-9]' THEN {tz_dot} || ':00' "
        f"WHEN {tz_dot} GLOB '[+-][0-9][0-9]:[0-9][0-9]:00' THEN substr({tz_dot}, 1, 6) "
        f"ELSE {tz_dot} END) END "
        f"WHEN {s} GLOB '????-??-??[T ]??:??:??[+-][0-9][0-9][0-9][0-9]' THEN substr({s}, 1, 22) || ':' || substr({s}, 23, 2) "
        f"WHEN {s} GLOB '????-??-??[T ]??:??:??[+-][0-9][0-9]' THEN {s} || ':00' "
        f"WHEN {s} GLOB '????-??-??[T ]??:??:??[+-][0-9][0-9]:[0-9][0-9]:00' THEN substr({s}, 1, 25) "
        f"WHEN {s} GLOB '????-??-??[T ]??:??[+-][0-9][0-9][0-9][0-9]' THEN substr({s}, 1, 19) || ':' || substr({s}, 20, 2) "
        f"WHEN {s} GLOB '????-??-??[T ]??:??[+-][0-9][0-9]' THEN {s} || ':00' "
        f"WHEN {s} GLOB '????-??-??[T ]??:??[+-][0-9][0-9]:[0-9][0-9]:00' THEN substr({s}, 1, 22) "
        f"ELSE {s} END"
    )
    micros = (
        f"CASE WHEN substr({s}, 20, 1) = '.' AND length({frac}) > 0 "
        f"THEN CAST(substr({frac} || '000000', 1, 6) AS INTEGER) ELSE 0 END"
    )
    return (
        f"(CASE WHEN date(substr({s}, 1, 10)) = substr({s}, 1, 10) "
        f"AND substr({s}, 12, 2) != '24' "
        f"THEN unixepoch({whole}) * 1000000 + {micros} ELSE NULL END)"
    )


IMPRESSION_PRESENTED_US_SQL = sql_impression_timestamp_us("presented_at")
IMPRESSION_VISIBLE_US_SQL = sql_impression_timestamp_us("NULLIF(trim(visible_at), '')")
IMPRESSION_EFFECTIVE_US_SQL = (
    f"COALESCE({IMPRESSION_VISIBLE_US_SQL}, {IMPRESSION_PRESENTED_US_SQL})"
)

MIGRATIONS = [
    (1, SCHEMA),
    (
        2,
        """
        ALTER TABLE sources ADD COLUMN lifecycle TEXT NOT NULL DEFAULT 'permanent';
        CREATE INDEX IF NOT EXISTS idx_sources_lifecycle_enabled ON sources(lifecycle, enabled, last_scanned_at);
        """,
    ),
    (
        3,
        """
        CREATE TABLE IF NOT EXISTS digest_items (
            candidate_id INTEGER PRIMARY KEY REFERENCES candidates(id) ON DELETE CASCADE,
            first_period TEXT NOT NULL,
            first_sent_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS notification_deliveries (
            id TEXT PRIMARY KEY,
            period_key TEXT NOT NULL,
            channel TEXT NOT NULL,
            status TEXT NOT NULL,
            recipient TEXT NOT NULL DEFAULT '',
            payload TEXT NOT NULL DEFAULT '{}',
            candidate_ids TEXT NOT NULL DEFAULT '[]',
            attempts INTEGER NOT NULL DEFAULT 0,
            error TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            sent_at TEXT,
            UNIQUE(period_key, channel)
        );
        CREATE INDEX IF NOT EXISTS idx_notification_deliveries_created
            ON notification_deliveries(created_at DESC);
        CREATE INDEX IF NOT EXISTS idx_notification_deliveries_status
            ON notification_deliveries(status, updated_at);
        """,
    ),
    (
        4,
        """
        CREATE TABLE IF NOT EXISTS api_tokens (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            token_prefix TEXT NOT NULL,
            token_hash TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            last_used_at TEXT,
            revoked_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_api_tokens_active
            ON api_tokens(revoked_at, created_at DESC);
        """,
    ),
    (
        5,
        """
        CREATE TABLE IF NOT EXISTS recommendation_runs (
            id TEXT PRIMARY KEY,
            policy TEXT NOT NULL,
            policy_version TEXT NOT NULL,
            session_id TEXT NOT NULL DEFAULT '',
            candidate_count INTEGER NOT NULL,
            metadata TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS recommendation_impressions (
            id INTEGER PRIMARY KEY,
            run_id TEXT NOT NULL REFERENCES recommendation_runs(id) ON DELETE CASCADE,
            candidate_id INTEGER NOT NULL REFERENCES candidates(id) ON DELETE CASCADE,
            rank INTEGER NOT NULL CHECK(rank > 0),
            score REAL NOT NULL,
            propensity REAL NOT NULL CHECK(propensity > 0 AND propensity <= 1),
            presented_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            visible_at TEXT,
            UNIQUE(run_id, candidate_id)
        );
        CREATE TABLE IF NOT EXISTS recommendation_events (
            id INTEGER PRIMARY KEY,
            event_key TEXT NOT NULL UNIQUE,
            run_id TEXT REFERENCES recommendation_runs(id) ON DELETE SET NULL,
            candidate_id INTEGER NOT NULL REFERENCES candidates(id) ON DELETE CASCADE,
            event_type TEXT NOT NULL,
            value REAL,
            source TEXT NOT NULL,
            occurred_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            metadata TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS recommendation_outcomes (
            id INTEGER PRIMARY KEY,
            impression_id INTEGER NOT NULL REFERENCES recommendation_impressions(id) ON DELETE CASCADE,
            event_id INTEGER NOT NULL REFERENCES recommendation_events(id) ON DELETE CASCADE,
            read_id INTEGER REFERENCES reads(id) ON DELETE SET NULL,
            label REAL NOT NULL,
            label_kind TEXT NOT NULL,
            confidence REAL NOT NULL CHECK(confidence >= 0 AND confidence <= 1),
            attributed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(impression_id, event_id)
        );
        CREATE INDEX IF NOT EXISTS idx_recommendation_impressions_candidate_time
            ON recommendation_impressions(candidate_id, presented_at DESC);
        CREATE INDEX IF NOT EXISTS idx_recommendation_impressions_run_rank
            ON recommendation_impressions(run_id, rank);
        CREATE INDEX IF NOT EXISTS idx_recommendation_events_candidate_time
            ON recommendation_events(candidate_id, occurred_at DESC);
        CREATE INDEX IF NOT EXISTS idx_recommendation_events_type_time
            ON recommendation_events(event_type, occurred_at DESC);
        CREATE INDEX IF NOT EXISTS idx_recommendation_outcomes_read
            ON recommendation_outcomes(read_id, attributed_at DESC);
        """,
    ),
    (
        6,
        """
        CREATE TABLE IF NOT EXISTS llm_connections (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            provider_id TEXT NOT NULL,
            model_id TEXT NOT NULL,
            endpoint TEXT NOT NULL DEFAULT '',
            auth_type TEXT NOT NULL DEFAULT 'api_key',
            secret TEXT NOT NULL DEFAULT '',
            enabled INTEGER NOT NULL DEFAULT 1,
            last_status TEXT,
            last_error TEXT,
            last_used_at TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CHECK(auth_type IN ('api_key','openai_codex','claude_code'))
        );
        CREATE INDEX IF NOT EXISTS idx_llm_connections_enabled
            ON llm_connections(enabled, updated_at DESC);
        CREATE TABLE IF NOT EXISTS llm_policies (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            connection_id INTEGER NOT NULL REFERENCES llm_connections(id),
            enabled INTEGER NOT NULL DEFAULT 1,
            top_k INTEGER NOT NULL DEFAULT 20,
            prompt_version TEXT NOT NULL DEFAULT 'shadow-v1',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CHECK(top_k BETWEEN 1 AND 100)
        );
        CREATE INDEX IF NOT EXISTS idx_llm_policies_enabled
            ON llm_policies(enabled, updated_at DESC);
        CREATE TABLE IF NOT EXISTS llm_runs (
            id TEXT PRIMARY KEY,
            policy_id INTEGER NOT NULL REFERENCES llm_policies(id),
            connection_id INTEGER NOT NULL REFERENCES llm_connections(id),
            request_hash TEXT NOT NULL,
            candidate_hash TEXT NOT NULL,
            status TEXT NOT NULL,
            candidate_count INTEGER NOT NULL DEFAULT 0,
            latency_ms INTEGER,
            input_tokens INTEGER,
            output_tokens INTEGER,
            error TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            finished_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_llm_runs_policy_created
            ON llm_runs(policy_id, created_at DESC);
        CREATE INDEX IF NOT EXISTS idx_llm_runs_request
            ON llm_runs(request_hash, created_at DESC);
        CREATE TABLE IF NOT EXISTS llm_scores (
            run_id TEXT NOT NULL REFERENCES llm_runs(id) ON DELETE CASCADE,
            candidate_id INTEGER NOT NULL REFERENCES candidates(id),
            rank INTEGER NOT NULL,
            score REAL NOT NULL,
            confidence REAL,
            reason_codes TEXT NOT NULL DEFAULT '[]',
            PRIMARY KEY(run_id, candidate_id),
            UNIQUE(run_id, rank)
        );
        CREATE INDEX IF NOT EXISTS idx_llm_scores_candidate
            ON llm_scores(candidate_id, run_id);
        """,
    ),
    (
        7,
        """
        CREATE TABLE IF NOT EXISTS association_runs (
            id TEXT PRIMARY KEY,
            provider TEXT NOT NULL,
            status TEXT NOT NULL,
            seed_count INTEGER NOT NULL DEFAULT 0,
            edge_count INTEGER NOT NULL DEFAULT 0,
            error TEXT,
            started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            finished_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_association_runs_provider_started
            ON association_runs(provider, started_at DESC);

        CREATE TABLE IF NOT EXISTS association_requests (
            id INTEGER PRIMARY KEY,
            provider TEXT NOT NULL,
            request_key TEXT NOT NULL,
            status TEXT NOT NULL,
            requested_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS idx_association_requests_provider_time
            ON association_requests(provider, requested_at DESC);

        CREATE TABLE IF NOT EXISTS association_cache (
            provider TEXT NOT NULL,
            cache_key TEXT NOT NULL,
            payload TEXT NOT NULL,
            fetched_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            PRIMARY KEY(provider, cache_key)
        );
        CREATE INDEX IF NOT EXISTS idx_association_cache_expiry
            ON association_cache(provider, expires_at);

        CREATE TABLE IF NOT EXISTS association_evidence (
            provider TEXT NOT NULL,
            seed_read_id INTEGER NOT NULL REFERENCES reads(id) ON DELETE CASCADE,
            candidate_id INTEGER NOT NULL REFERENCES candidates(id) ON DELETE CASCADE,
            external_id TEXT NOT NULL,
            provider_rank INTEGER,
            source_url TEXT NOT NULL DEFAULT '',
            metadata_json TEXT NOT NULL DEFAULT '{}',
            run_id TEXT REFERENCES association_runs(id) ON DELETE SET NULL,
            fetched_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            expires_at TEXT,
            PRIMARY KEY(provider, seed_read_id, external_id)
        );
        CREATE INDEX IF NOT EXISTS idx_association_evidence_candidate
            ON association_evidence(candidate_id, provider);
        CREATE INDEX IF NOT EXISTS idx_association_evidence_seed
            ON association_evidence(seed_read_id, provider);
        CREATE INDEX IF NOT EXISTS idx_reads_recent
            ON reads(COALESCE(read_at, created_at) DESC);
        CREATE INDEX IF NOT EXISTS idx_jobs_queue
            ON jobs(status, created_at);
        """,
    ),
    (
        8,
        """
        CREATE TABLE IF NOT EXISTS candidate_quality (
            candidate_id INTEGER PRIMARY KEY REFERENCES candidates(id) ON DELETE CASCADE,
            quality_status TEXT NOT NULL DEFAULT 'pending'
                CHECK(quality_status IN ('pending','accepted','quarantine','rejected')),
            quality_score REAL NOT NULL DEFAULT 0
                CHECK(quality_score >= 0 AND quality_score <= 1),
            flags_json TEXT NOT NULL DEFAULT '[]',
            provider TEXT NOT NULL DEFAULT '',
            provider_id TEXT NOT NULL DEFAULT '',
            work_id TEXT NOT NULL DEFAULT '',
            isbn13 TEXT NOT NULL DEFAULT '',
            isbn10 TEXT NOT NULL DEFAULT '',
            title_match REAL NOT NULL DEFAULT 0,
            author_match REAL NOT NULL DEFAULT 0,
            audit_version TEXT NOT NULL DEFAULT 'candidate-quality-v1',
            audited_at TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS idx_candidate_quality_status
            ON candidate_quality(quality_status, quality_score DESC);
        CREATE INDEX IF NOT EXISTS idx_candidate_quality_isbn13
            ON candidate_quality(isbn13);
        CREATE TRIGGER IF NOT EXISTS candidate_quality_after_insert
        AFTER INSERT ON candidates
        BEGIN
            INSERT OR IGNORE INTO candidate_quality(candidate_id, quality_status)
            SELECT NEW.id,
                CASE WHEN EXISTS(
                    SELECT 1 FROM sources WHERE id=NEW.source_id AND kind='builtin'
                ) THEN 'accepted' ELSE 'pending' END;
        END;
        INSERT OR IGNORE INTO candidate_quality(candidate_id, quality_status, audit_version)
            SELECT id, 'accepted', 'legacy-pending-audit-v1' FROM candidates;
        """,
    ),
    (
        9,
        """
        ALTER TABLE llm_policies ADD COLUMN reasoning_effort TEXT NOT NULL DEFAULT 'medium';
        -- gpt-5 is an API model and cannot be selected by a ChatGPT account
        -- through Codex app-server.  Existing device-login connections used
        -- this early placeholder, so move them to a subscription model that
        -- the current app-server catalog advertises.
        UPDATE llm_connections
        SET model_id='gpt-5.6-terra', updated_at=CURRENT_TIMESTAMP
        WHERE auth_type='openai_codex' AND model_id='gpt-5';
        """,
    ),
    (
        10,
        """
        ALTER TABLE candidates ADD COLUMN isbn13 TEXT NOT NULL DEFAULT '';
        ALTER TABLE candidates ADD COLUMN isbn10 TEXT NOT NULL DEFAULT '';
        CREATE INDEX IF NOT EXISTS idx_candidates_isbn13 ON candidates(isbn13);
        CREATE INDEX IF NOT EXISTS idx_candidates_isbn10 ON candidates(isbn10);
        """,
    ),
    (
        11,
        """
        ALTER TABLE sources ADD COLUMN filters TEXT NOT NULL DEFAULT '{}';
        """,
    ),
    (
        12,
        """
        -- Remove the retired provider connections, policies, and run history
        -- so stored credentials do not survive the feature removal.
        DROP TABLE IF EXISTS llm_scores;
        DROP TABLE IF EXISTS llm_runs;
        DROP TABLE IF EXISTS llm_policies;
        DROP TABLE IF EXISTS llm_connections;
        DELETE FROM settings WHERE key GLOB 'llm_*' OR key GLOB 'models_catalog*';
        """,
    ),
    (
        13,
        """
        ALTER TABLE candidate_quality ADD COLUMN metadata_checked_at TEXT;
        ALTER TABLE candidate_quality ADD COLUMN metadata_provider TEXT NOT NULL DEFAULT '';
        ALTER TABLE candidate_quality ADD COLUMN metadata_provider_id TEXT NOT NULL DEFAULT '';
        CREATE INDEX IF NOT EXISTS idx_candidate_quality_metadata_checked
            ON candidate_quality(quality_status, metadata_checked_at);
        """,
    ),
    (
        14,
        """
        DROP TRIGGER IF EXISTS candidate_quality_after_insert;
        DROP INDEX IF EXISTS idx_candidate_quality_status;
        DROP INDEX IF EXISTS idx_candidate_quality_isbn13;
        DROP INDEX IF EXISTS idx_candidate_quality_metadata_checked;
        ALTER TABLE candidate_quality RENAME TO candidate_quality_before_metadata_confidence;
        CREATE TABLE candidate_quality (
            candidate_id INTEGER PRIMARY KEY REFERENCES candidates(id) ON DELETE CASCADE,
            quality_status TEXT NOT NULL DEFAULT 'pending'
                CHECK(quality_status IN ('pending','accepted','quarantine','rejected')),
            quality_score REAL NOT NULL DEFAULT 0
                CHECK(quality_score >= 0 AND quality_score <= 1),
            flags_json TEXT NOT NULL DEFAULT '[]',
            provider TEXT NOT NULL DEFAULT '',
            provider_id TEXT NOT NULL DEFAULT '',
            work_id TEXT NOT NULL DEFAULT '',
            isbn13 TEXT NOT NULL DEFAULT '',
            isbn10 TEXT NOT NULL DEFAULT '',
            title_match REAL NOT NULL DEFAULT 0,
            author_match REAL NOT NULL DEFAULT 0,
            audit_version TEXT NOT NULL DEFAULT 'candidate-quality-v1',
            audited_at TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            metadata_checked_at TEXT,
            metadata_provider TEXT NOT NULL DEFAULT '',
            metadata_provider_id TEXT NOT NULL DEFAULT '',
            metadata_confidence REAL NOT NULL DEFAULT 0.5
                CHECK(metadata_confidence >= 0 AND metadata_confidence <= 1)
        );
        INSERT INTO candidate_quality(
            candidate_id,quality_status,quality_score,flags_json,provider,provider_id,
            work_id,isbn13,isbn10,title_match,author_match,audit_version,audited_at,
            created_at,updated_at,metadata_checked_at,metadata_provider,
            metadata_provider_id,metadata_confidence
        )
        SELECT candidate_id,quality_status,quality_score,flags_json,provider,provider_id,
            work_id,isbn13,isbn10,title_match,author_match,audit_version,audited_at,
            created_at,updated_at,metadata_checked_at,metadata_provider,
            metadata_provider_id,0.5
        FROM candidate_quality_before_metadata_confidence AS quality
        WHERE EXISTS (SELECT 1 FROM candidates WHERE id=quality.candidate_id);
        DROP TABLE candidate_quality_before_metadata_confidence;
        CREATE INDEX idx_candidate_quality_status
            ON candidate_quality(quality_status, quality_score DESC);
        CREATE INDEX idx_candidate_quality_isbn13 ON candidate_quality(isbn13);
        CREATE INDEX idx_candidate_quality_metadata_checked
            ON candidate_quality(quality_status, metadata_checked_at);
        CREATE TRIGGER candidate_quality_after_insert
        AFTER INSERT ON candidates
        BEGIN
            INSERT OR IGNORE INTO candidate_quality(candidate_id, quality_status)
            SELECT NEW.id,
                CASE WHEN EXISTS(
                    SELECT 1 FROM sources WHERE id=NEW.source_id AND kind='builtin'
                ) THEN 'accepted' ELSE 'pending' END;
        END;
        """,
    ),
    (
        15,
        """
        ALTER TABLE reads ADD COLUMN openlibrary_work_id TEXT NOT NULL DEFAULT '';
        ALTER TABLE reads ADD COLUMN openlibrary_lookup_attempted_at TEXT;
        CREATE INDEX IF NOT EXISTS idx_reads_openlibrary_work_id
            ON reads(openlibrary_work_id);
        """,
    ),
    (
        16,
        """
        CREATE TABLE IF NOT EXISTS reading_progress (
            candidate_id INTEGER PRIMARY KEY REFERENCES candidates(id) ON DELETE CASCADE,
            status TEXT NOT NULL DEFAULT 'saved'
                CHECK(status IN ('saved','reading','finished')),
            up_next INTEGER NOT NULL DEFAULT 0 CHECK(up_next IN (0,1)),
            rating INTEGER CHECK(rating IS NULL OR rating BETWEEN 1 AND 5),
            started_at TEXT,
            finished_at TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CHECK(up_next=0 OR status='saved')
        );
        CREATE INDEX IF NOT EXISTS idx_reading_progress_shelf
            ON reading_progress(status,up_next,updated_at DESC);
        INSERT OR IGNORE INTO reading_progress(candidate_id,status)
            SELECT id,'saved' FROM candidates WHERE status IN ('saved','imported');
        """,
    ),
    (
        17,
        """
        ALTER TABLE feedback ADD COLUMN previous_status TEXT NOT NULL DEFAULT '';
        ALTER TABLE feedback ADD COLUMN undone_at TEXT;
        CREATE INDEX IF NOT EXISTS idx_feedback_candidate_latest
            ON feedback(candidate_id, id DESC);
        """,
    ),
    (
        18,
        """
        ALTER TABLE candidate_quality ADD COLUMN metadata_version TEXT NOT NULL DEFAULT '';
        -- Enrichment values live on the canonical candidate/read metadata
        -- rows. Keep field-level attribution separately so one catalog's
        -- match identity is never mistaken for provenance of every field.
        CREATE TABLE IF NOT EXISTS metadata_field_provenance (
            id INTEGER PRIMARY KEY,
            entity_type TEXT NOT NULL CHECK(entity_type IN ('candidate','read')),
            entity_id INTEGER NOT NULL,
            field TEXT NOT NULL CHECK(field IN ('description','genres','cover_url','release_date')),
            provider TEXT NOT NULL,
            provider_id TEXT NOT NULL DEFAULT '',
            confidence REAL NOT NULL DEFAULT 0.0
                CHECK(confidence >= 0 AND confidence <= 1),
            source_payload TEXT NOT NULL DEFAULT '{}',
            verified_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(entity_type,entity_id,field,provider,provider_id)
        );
        CREATE INDEX IF NOT EXISTS idx_metadata_provenance_entity
            ON metadata_field_provenance(entity_type,entity_id,field);
        CREATE INDEX IF NOT EXISTS idx_metadata_provenance_verified
            ON metadata_field_provenance(verified_at DESC);

        -- Read enrichment is a separate cache keyed by a verified work ID and
        -- the original read identity fingerprint. Imports and ratings remain
        -- authoritative in reads and are never rewritten by metadata jobs.
        CREATE TABLE IF NOT EXISTS read_metadata (
            read_id INTEGER PRIMARY KEY REFERENCES reads(id) ON DELETE CASCADE,
            verified_work_id TEXT NOT NULL,
            identity_provider TEXT NOT NULL DEFAULT '',
            identity_provider_id TEXT NOT NULL DEFAULT '',
            identity_evidence TEXT NOT NULL DEFAULT '{}' CHECK(json_valid(identity_evidence)),
            metadata_provenance TEXT NOT NULL DEFAULT '{}' CHECK(json_valid(metadata_provenance)),
            identity_hash TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            description_kind TEXT NOT NULL DEFAULT '',
            genres TEXT NOT NULL DEFAULT '[]',
            cover_url TEXT NOT NULL DEFAULT '',
            release_date TEXT NOT NULL DEFAULT '',
            date_kind TEXT NOT NULL DEFAULT '',
            metadata_checked_at TEXT,
            CHECK(json_valid(genres))
        );
        CREATE INDEX IF NOT EXISTS idx_read_metadata_verified_work
            ON read_metadata(verified_work_id);
        CREATE INDEX IF NOT EXISTS idx_read_metadata_checked
            ON read_metadata(metadata_checked_at);
        CREATE TRIGGER IF NOT EXISTS metadata_provenance_clear_after_candidate_delete
        AFTER DELETE ON candidates
        BEGIN
            DELETE FROM metadata_field_provenance
                WHERE entity_type='candidate' AND entity_id=OLD.id;
        END;
        CREATE TRIGGER IF NOT EXISTS metadata_provenance_clear_after_read_delete
        AFTER DELETE ON reads
        BEGIN
            DELETE FROM metadata_field_provenance
                WHERE entity_type='read' AND entity_id=OLD.id;
        END;
        CREATE TRIGGER IF NOT EXISTS read_metadata_clear_on_source_identity_change
        AFTER UPDATE OF title,author,isbn ON reads
        WHEN OLD.title IS NOT NEW.title OR OLD.author IS NOT NEW.author OR OLD.isbn IS NOT NEW.isbn
        BEGIN
            UPDATE reads SET openlibrary_work_id='',openlibrary_lookup_attempted_at=NULL
                WHERE id=NEW.id;
            DELETE FROM metadata_field_provenance
                WHERE entity_type='read' AND entity_id=NEW.id;
            DELETE FROM read_metadata WHERE read_id=NEW.id;
        END;
        CREATE TRIGGER IF NOT EXISTS read_metadata_clear_on_work_identity_change
        AFTER UPDATE OF openlibrary_work_id ON reads
        WHEN OLD.openlibrary_work_id IS NOT NEW.openlibrary_work_id
        BEGIN
            DELETE FROM metadata_field_provenance
                WHERE entity_type='read' AND entity_id=NEW.id;
            DELETE FROM read_metadata WHERE read_id=NEW.id;
        END;
        """,
    ),
    (
        19,
        """
        -- These run-linked copies intentionally have no candidate foreign key.
        -- Feed refresh cleanup may remove catalog rows; the run snapshot remains
        -- available for replay until an explicit privacy purge removes it.
        CREATE TABLE IF NOT EXISTS recommendation_run_evidence (
            run_id TEXT PRIMARY KEY REFERENCES recommendation_runs(id) ON DELETE CASCADE,
            schema_version INTEGER NOT NULL,
            capture_status TEXT NOT NULL
                CHECK(capture_status IN ('complete','incomplete')),
            reason TEXT NOT NULL DEFAULT '',
            captured_at TEXT NOT NULL,
            payload_encoding TEXT NOT NULL DEFAULT '',
            payload BLOB,
            payload_sha256 TEXT NOT NULL DEFAULT '',
            payload_bytes INTEGER NOT NULL DEFAULT 0 CHECK(payload_bytes >= 0),
            vector_count INTEGER NOT NULL DEFAULT 0 CHECK(vector_count >= 0),
            CHECK(
                (capture_status='complete' AND payload IS NOT NULL AND payload_sha256!='')
                OR (capture_status='incomplete' AND payload IS NULL AND payload_sha256='')
            )
        );

        -- Content-addressed float32 artifacts are deduplicated across runs and
        -- are not tied to the current mutable embeddings/candidates tables.
        CREATE TABLE IF NOT EXISTS recommendation_evidence_vectors (
            artifact_hash TEXT PRIMARY KEY,
            backend TEXT NOT NULL,
            model TEXT NOT NULL,
            dimensions INTEGER NOT NULL CHECK(dimensions > 0),
            encoding TEXT NOT NULL CHECK(encoding='float32-le'),
            vector BLOB NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS recommendation_run_evidence_vectors (
            run_id TEXT NOT NULL REFERENCES recommendation_run_evidence(run_id) ON DELETE CASCADE,
            entity_type TEXT NOT NULL CHECK(entity_type IN ('candidate','interaction')),
            entity_id INTEGER NOT NULL,
            artifact_hash TEXT NOT NULL REFERENCES recommendation_evidence_vectors(artifact_hash) ON DELETE RESTRICT,
            PRIMARY KEY(run_id,entity_type,entity_id)
        );
        CREATE INDEX IF NOT EXISTS idx_recommendation_evidence_vectors_artifact
            ON recommendation_run_evidence_vectors(artifact_hash);

        -- Identity links let an explicit privacy purge remove every run whose
        -- replay artifact contains a requested catalog identity.
        CREATE TABLE IF NOT EXISTS recommendation_run_evidence_candidates (
            run_id TEXT NOT NULL REFERENCES recommendation_run_evidence(run_id) ON DELETE CASCADE,
            candidate_id INTEGER NOT NULL,
            identity_hash TEXT NOT NULL DEFAULT '',
            PRIMARY KEY(run_id,candidate_id)
        );
        CREATE INDEX IF NOT EXISTS idx_recommendation_evidence_candidate
            ON recommendation_run_evidence_candidates(candidate_id,run_id);

        -- Durable copies of actually served slots and later first-party events
        -- remain joinable after ordinary catalog cleanup cascades old rows.
        CREATE TABLE IF NOT EXISTS recommendation_evidence_exposures (
            run_id TEXT NOT NULL REFERENCES recommendation_runs(id) ON DELETE CASCADE,
            candidate_id INTEGER NOT NULL,
            identity_hash TEXT NOT NULL DEFAULT '',
            rank INTEGER NOT NULL CHECK(rank > 0),
            score REAL NOT NULL,
            propensity REAL NOT NULL CHECK(propensity > 0 AND propensity <= 1),
            presented_at TEXT NOT NULL,
            candidate_snapshot_json TEXT NOT NULL DEFAULT '{}',
            snapshot_status TEXT NOT NULL DEFAULT 'complete'
                CHECK(snapshot_status IN ('complete','minimal')),
            PRIMARY KEY(run_id,candidate_id)
        );
        CREATE INDEX IF NOT EXISTS idx_recommendation_evidence_exposure_identity
            ON recommendation_evidence_exposures(identity_hash,presented_at DESC);

        CREATE TABLE IF NOT EXISTS recommendation_evidence_events (
            id INTEGER PRIMARY KEY,
            event_key TEXT NOT NULL,
            revision INTEGER NOT NULL CHECK(revision > 0),
            run_id TEXT REFERENCES recommendation_runs(id) ON DELETE CASCADE,
            candidate_id INTEGER NOT NULL,
            event_type TEXT NOT NULL,
            value REAL,
            source TEXT NOT NULL,
            occurred_at TEXT NOT NULL,
            archived_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(event_key,revision)
        );
        CREATE INDEX IF NOT EXISTS idx_recommendation_evidence_events_candidate
            ON recommendation_evidence_events(candidate_id,occurred_at DESC);
        CREATE INDEX IF NOT EXISTS idx_recommendation_evidence_events_run
            ON recommendation_evidence_events(run_id,candidate_id,occurred_at);

        CREATE TABLE IF NOT EXISTS recommendation_evidence_outcomes (
            id INTEGER PRIMARY KEY,
            run_id TEXT NOT NULL REFERENCES recommendation_runs(id) ON DELETE CASCADE,
            event_key TEXT NOT NULL,
            event_revision INTEGER NOT NULL CHECK(event_revision > 0),
            candidate_id INTEGER NOT NULL,
            rank INTEGER NOT NULL CHECK(rank > 0),
            score REAL NOT NULL,
            propensity REAL NOT NULL CHECK(propensity > 0 AND propensity <= 1),
            presented_at TEXT NOT NULL,
            visible_at TEXT,
            label REAL NOT NULL,
            label_kind TEXT NOT NULL,
            confidence REAL NOT NULL CHECK(confidence >= 0 AND confidence <= 1),
            attributed_at TEXT NOT NULL,
            UNIQUE(run_id,event_key,event_revision)
        );
        CREATE INDEX IF NOT EXISTS idx_recommendation_evidence_outcomes_run
            ON recommendation_evidence_outcomes(run_id,rank,attributed_at);

        -- Enforce append-only semantics for ordinary callers. DELETE remains
        -- available to the explicit privacy-purge helper below.
        CREATE TRIGGER recommendation_run_evidence_immutable
        BEFORE UPDATE ON recommendation_run_evidence
        BEGIN SELECT RAISE(ABORT,'recommendation run evidence is immutable'); END;
        CREATE TRIGGER recommendation_evidence_vectors_immutable
        BEFORE UPDATE ON recommendation_evidence_vectors
        BEGIN SELECT RAISE(ABORT,'recommendation evidence vectors are immutable'); END;
        CREATE TRIGGER recommendation_run_evidence_vectors_immutable
        BEFORE UPDATE ON recommendation_run_evidence_vectors
        BEGIN SELECT RAISE(ABORT,'recommendation evidence links are immutable'); END;
        CREATE TRIGGER recommendation_run_evidence_candidates_immutable
        BEFORE UPDATE ON recommendation_run_evidence_candidates
        BEGIN SELECT RAISE(ABORT,'recommendation evidence candidates are immutable'); END;
        CREATE TRIGGER recommendation_evidence_exposures_immutable
        BEFORE UPDATE ON recommendation_evidence_exposures
        BEGIN SELECT RAISE(ABORT,'recommendation evidence exposures are immutable'); END;
        CREATE TRIGGER recommendation_evidence_events_immutable
        BEFORE UPDATE ON recommendation_evidence_events
        BEGIN SELECT RAISE(ABORT,'recommendation evidence events are immutable'); END;
        CREATE TRIGGER recommendation_evidence_outcomes_immutable
        BEFORE UPDATE ON recommendation_evidence_outcomes
        BEGIN SELECT RAISE(ABORT,'recommendation evidence outcomes are immutable'); END;

        -- This counter bounds durable replay payloads and vector binaries. Once
        -- it reaches the application quota, later run records stay explicit
        -- but incomplete and the normal recommendation response still serves.
        CREATE TABLE IF NOT EXISTS recommendation_evidence_budget (
            id INTEGER PRIMARY KEY CHECK(id=1),
            used_bytes INTEGER NOT NULL DEFAULT 0 CHECK(used_bytes >= 0)
        );
        INSERT OR IGNORE INTO recommendation_evidence_budget(id,used_bytes) VALUES(1,0);
        CREATE TRIGGER recommendation_run_evidence_budget_insert
        AFTER INSERT ON recommendation_run_evidence
        WHEN NEW.payload IS NOT NULL
        BEGIN
            UPDATE recommendation_evidence_budget
            SET used_bytes=used_bytes+length(NEW.payload) WHERE id=1;
        END;
        CREATE TRIGGER recommendation_run_evidence_budget_delete
        AFTER DELETE ON recommendation_run_evidence
        WHEN OLD.payload IS NOT NULL
        BEGIN
            UPDATE recommendation_evidence_budget
            SET used_bytes=MAX(0,used_bytes-length(OLD.payload)) WHERE id=1;
        END;
        CREATE TRIGGER recommendation_evidence_vector_budget_insert
        AFTER INSERT ON recommendation_evidence_vectors
        BEGIN
            UPDATE recommendation_evidence_budget
            SET used_bytes=used_bytes+length(NEW.vector) WHERE id=1;
        END;
        CREATE TRIGGER recommendation_evidence_vector_budget_delete
        AFTER DELETE ON recommendation_evidence_vectors
        BEGIN
            UPDATE recommendation_evidence_budget
            SET used_bytes=MAX(0,used_bytes-length(OLD.vector)) WHERE id=1;
        END;
        CREATE TRIGGER recommendation_run_evidence_link_budget_insert
        AFTER INSERT ON recommendation_run_evidence_vectors
        BEGIN
            UPDATE recommendation_evidence_budget
            SET used_bytes=used_bytes+96 WHERE id=1;
        END;
        CREATE TRIGGER recommendation_run_evidence_link_budget_delete
        AFTER DELETE ON recommendation_run_evidence_vectors
        BEGIN
            UPDATE recommendation_evidence_budget
            SET used_bytes=MAX(0,used_bytes-96) WHERE id=1;
        END;
        CREATE TRIGGER recommendation_run_evidence_candidate_budget_insert
        AFTER INSERT ON recommendation_run_evidence_candidates
        BEGIN
            UPDATE recommendation_evidence_budget
            SET used_bytes=used_bytes+72+length(NEW.identity_hash) WHERE id=1;
        END;
        CREATE TRIGGER recommendation_run_evidence_candidate_budget_delete
        AFTER DELETE ON recommendation_run_evidence_candidates
        BEGIN
            UPDATE recommendation_evidence_budget
            SET used_bytes=MAX(0,used_bytes-72-length(OLD.identity_hash)) WHERE id=1;
        END;
        CREATE TRIGGER recommendation_evidence_exposure_budget_insert
        AFTER INSERT ON recommendation_evidence_exposures
        BEGIN
            UPDATE recommendation_evidence_budget
            SET used_bytes=used_bytes+160+length(CAST(NEW.candidate_snapshot_json AS BLOB)) WHERE id=1;
        END;
        CREATE TRIGGER recommendation_evidence_exposure_budget_delete
        AFTER DELETE ON recommendation_evidence_exposures
        BEGIN
            UPDATE recommendation_evidence_budget
            SET used_bytes=MAX(0,used_bytes-160-length(CAST(OLD.candidate_snapshot_json AS BLOB))) WHERE id=1;
        END;
        CREATE TRIGGER recommendation_evidence_event_budget_insert
        AFTER INSERT ON recommendation_evidence_events
        BEGIN
            UPDATE recommendation_evidence_budget
            SET used_bytes=used_bytes+128+length(CAST(NEW.event_key AS BLOB))
                +length(CAST(NEW.event_type AS BLOB))+length(CAST(NEW.source AS BLOB))
                +length(CAST(NEW.occurred_at AS BLOB)) WHERE id=1;
        END;
        CREATE TRIGGER recommendation_evidence_event_budget_delete
        AFTER DELETE ON recommendation_evidence_events
        BEGIN
            UPDATE recommendation_evidence_budget
            SET used_bytes=MAX(0,used_bytes-128-length(CAST(OLD.event_key AS BLOB))
                -length(CAST(OLD.event_type AS BLOB))-length(CAST(OLD.source AS BLOB))
                -length(CAST(OLD.occurred_at AS BLOB))) WHERE id=1;
        END;
        CREATE TRIGGER recommendation_evidence_outcome_budget_insert
        AFTER INSERT ON recommendation_evidence_outcomes
        BEGIN
            UPDATE recommendation_evidence_budget
            SET used_bytes=used_bytes+192+length(CAST(NEW.event_key AS BLOB))
                +length(CAST(NEW.label_kind AS BLOB))+length(CAST(NEW.presented_at AS BLOB))
                +length(CAST(NEW.attributed_at AS BLOB))
                +COALESCE(length(CAST(NEW.visible_at AS BLOB)),0) WHERE id=1;
        END;
        CREATE TRIGGER recommendation_evidence_outcome_budget_delete
        AFTER DELETE ON recommendation_evidence_outcomes
        BEGIN
            UPDATE recommendation_evidence_budget
            SET used_bytes=MAX(0,used_bytes-192-length(CAST(OLD.event_key AS BLOB))
                -length(CAST(OLD.label_kind AS BLOB))-length(CAST(OLD.presented_at AS BLOB))
                -length(CAST(OLD.attributed_at AS BLOB))
                -COALESCE(length(CAST(OLD.visible_at AS BLOB)),0)) WHERE id=1;
        END;
        """,
    ),
    (
        20,
        """
        ALTER TABLE candidates ADD COLUMN score_batch_id TEXT;
        CREATE INDEX IF NOT EXISTS idx_candidates_score_batch_id
            ON candidates(score_batch_id);

        -- A scoring batch is the immutable job-time basis for materialized
        -- candidate scores. Candidate links intentionally survive catalog
        -- cleanup; an explicit privacy purge removes the entire batch.
        CREATE TABLE IF NOT EXISTS scoring_batches (
            id TEXT PRIMARY KEY,
            schema_version INTEGER NOT NULL,
            capture_status TEXT NOT NULL
                CHECK(capture_status IN ('complete','incomplete')),
            reason TEXT NOT NULL DEFAULT '',
            captured_at TEXT NOT NULL,
            payload_encoding TEXT NOT NULL DEFAULT '',
            payload BLOB,
            payload_sha256 TEXT NOT NULL DEFAULT '',
            payload_bytes INTEGER NOT NULL DEFAULT 0 CHECK(payload_bytes >= 0),
            read_count INTEGER NOT NULL DEFAULT 0 CHECK(read_count >= 0),
            candidate_count INTEGER NOT NULL DEFAULT 0 CHECK(candidate_count >= 0),
            vector_count INTEGER NOT NULL DEFAULT 0 CHECK(vector_count >= 0),
            CHECK(
                (capture_status='complete' AND payload IS NOT NULL AND payload_sha256!='')
                OR (capture_status='incomplete' AND payload IS NULL AND payload_sha256='')
            )
        );
        CREATE TABLE IF NOT EXISTS scoring_batch_vectors (
            batch_id TEXT NOT NULL REFERENCES scoring_batches(id) ON DELETE CASCADE,
            entity_type TEXT NOT NULL CHECK(entity_type IN ('read','candidate')),
            entity_id INTEGER NOT NULL,
            artifact_hash TEXT NOT NULL REFERENCES recommendation_evidence_vectors(artifact_hash) ON DELETE RESTRICT,
            PRIMARY KEY(batch_id,entity_type,entity_id)
        );
        CREATE INDEX IF NOT EXISTS idx_scoring_batch_vector_artifact
            ON scoring_batch_vectors(artifact_hash);
        CREATE TABLE IF NOT EXISTS scoring_batch_candidates (
            batch_id TEXT NOT NULL REFERENCES scoring_batches(id) ON DELETE CASCADE,
            candidate_id INTEGER NOT NULL,
            score REAL NOT NULL,
            identity_hash TEXT NOT NULL,
            input_content_hash TEXT NOT NULL,
            PRIMARY KEY(batch_id,candidate_id)
        );
        CREATE INDEX IF NOT EXISTS idx_scoring_batch_candidate
            ON scoring_batch_candidates(candidate_id,batch_id);

        -- Read IDs support targeted history erasure without a live reads FK.
        -- A batch's copied ratings/text/vectors are erased as a unit when any
        -- read from its historical input set is intentionally deleted.
        CREATE TABLE IF NOT EXISTS scoring_batch_reads (
            batch_id TEXT NOT NULL REFERENCES scoring_batches(id) ON DELETE CASCADE,
            read_id INTEGER NOT NULL,
            PRIMARY KEY(batch_id,read_id)
        );
        CREATE INDEX IF NOT EXISTS idx_scoring_batch_read
            ON scoring_batch_reads(read_id,batch_id);

        -- Serving snapshots retain a copy of scorer-batch lineage. Keep a
        -- normalized reverse link so a read/candidate privacy purge can also
        -- remove those run payloads before deleting the referenced batch.
        CREATE TABLE IF NOT EXISTS recommendation_run_evidence_scoring_batches (
            run_id TEXT NOT NULL REFERENCES recommendation_runs(id) ON DELETE CASCADE,
            score_batch_id TEXT NOT NULL,
            PRIMARY KEY(run_id,score_batch_id)
        );
        CREATE INDEX IF NOT EXISTS idx_run_evidence_score_batch
            ON recommendation_run_evidence_scoring_batches(score_batch_id,run_id);

        CREATE TRIGGER scoring_batches_immutable
        BEFORE UPDATE ON scoring_batches
        BEGIN SELECT RAISE(ABORT,'scoring batch evidence is immutable'); END;
        CREATE TRIGGER scoring_batch_vectors_immutable
        BEFORE UPDATE ON scoring_batch_vectors
        BEGIN SELECT RAISE(ABORT,'scoring batch vector links are immutable'); END;
        CREATE TRIGGER scoring_batch_candidates_immutable
        BEFORE UPDATE ON scoring_batch_candidates
        BEGIN SELECT RAISE(ABORT,'scoring batch candidate links are immutable'); END;
        CREATE TRIGGER scoring_batch_reads_immutable
        BEFORE UPDATE ON scoring_batch_reads
        BEGIN SELECT RAISE(ABORT,'scoring batch read links are immutable'); END;
        CREATE TRIGGER run_evidence_scoring_batches_immutable
        BEFORE UPDATE ON recommendation_run_evidence_scoring_batches
        BEGIN SELECT RAISE(ABORT,'recommendation score-batch links are immutable'); END;

        CREATE TRIGGER scoring_batch_budget_insert
        AFTER INSERT ON scoring_batches
        BEGIN
            UPDATE recommendation_evidence_budget
            SET used_bytes=used_bytes+192+length(CAST(NEW.reason AS BLOB))
                +length(CAST(NEW.captured_at AS BLOB))
                +COALESCE(length(NEW.payload),0) WHERE id=1;
        END;
        CREATE TRIGGER scoring_batch_budget_delete
        AFTER DELETE ON scoring_batches
        BEGIN
            UPDATE recommendation_evidence_budget
            SET used_bytes=MAX(0,used_bytes-192-length(CAST(OLD.reason AS BLOB))
                -length(CAST(OLD.captured_at AS BLOB))
                -COALESCE(length(OLD.payload),0)) WHERE id=1;
        END;
        CREATE TRIGGER scoring_batch_vector_budget_insert
        AFTER INSERT ON scoring_batch_vectors
        BEGIN
            UPDATE recommendation_evidence_budget
            SET used_bytes=used_bytes+96 WHERE id=1;
        END;
        CREATE TRIGGER scoring_batch_vector_budget_delete
        AFTER DELETE ON scoring_batch_vectors
        BEGIN
            UPDATE recommendation_evidence_budget
            SET used_bytes=MAX(0,used_bytes-96) WHERE id=1;
        END;
        CREATE TRIGGER scoring_batch_candidate_budget_insert
        AFTER INSERT ON scoring_batch_candidates
        BEGIN
            UPDATE recommendation_evidence_budget
            SET used_bytes=used_bytes+96+length(NEW.identity_hash)
                +length(NEW.input_content_hash) WHERE id=1;
        END;
        CREATE TRIGGER scoring_batch_candidate_budget_delete
        AFTER DELETE ON scoring_batch_candidates
        BEGIN
            UPDATE recommendation_evidence_budget
            SET used_bytes=MAX(0,used_bytes-96-length(OLD.identity_hash)
                -length(OLD.input_content_hash)) WHERE id=1;
        END;
        CREATE TRIGGER scoring_batch_read_budget_insert
        AFTER INSERT ON scoring_batch_reads
        BEGIN
            UPDATE recommendation_evidence_budget
            SET used_bytes=used_bytes+64 WHERE id=1;
        END;
        CREATE TRIGGER scoring_batch_read_budget_delete
        AFTER DELETE ON scoring_batch_reads
        BEGIN
            UPDATE recommendation_evidence_budget
            SET used_bytes=MAX(0,used_bytes-64) WHERE id=1;
        END;
        CREATE TRIGGER run_evidence_scoring_batch_budget_insert
        AFTER INSERT ON recommendation_run_evidence_scoring_batches
        BEGIN
            UPDATE recommendation_evidence_budget
            SET used_bytes=used_bytes+64 WHERE id=1;
        END;
        CREATE TRIGGER run_evidence_scoring_batch_budget_delete
        AFTER DELETE ON recommendation_run_evidence_scoring_batches
        BEGIN
            UPDATE recommendation_evidence_budget
            SET used_bytes=MAX(0,used_bytes-64) WHERE id=1;
        END;
        """,
    ),
    (
        21,
        """
        ALTER TABLE jobs ADD COLUMN heartbeat_at TEXT;
        ALTER TABLE jobs ADD COLUMN lease_token TEXT;
        CREATE INDEX IF NOT EXISTS idx_jobs_status_heartbeat
            ON jobs(status,heartbeat_at);
        """,
    ),
    (
        22,
        """
        DROP INDEX IF EXISTS idx_reading_progress_shelf;
        DROP TABLE IF EXISTS reading_progress;
        """,
    ),
    (
        23,
        """
        ALTER TABLE jobs ADD COLUMN attempts INTEGER NOT NULL DEFAULT 0;
        """,
    ),
    (
        24,
        """
        CREATE TABLE IF NOT EXISTS goodreads_shelf_items (
            id INTEGER PRIMARY KEY,
            shelf TEXT NOT NULL CHECK(shelf IN ('to-read', 'currently-reading')),
            title TEXT NOT NULL,
            author TEXT NOT NULL,
            isbn TEXT,
            openlibrary_work_id TEXT,
            added_at TEXT,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(shelf, title, author)
        );
        CREATE INDEX IF NOT EXISTS idx_goodreads_shelf_items_shelf
            ON goodreads_shelf_items(shelf, updated_at DESC);
        """,
    ),
    (
        25,
        """
        DROP INDEX IF EXISTS idx_reads_recent;
        CREATE INDEX idx_reads_recent
            ON reads(COALESCE(read_at, created_at) DESC, id DESC);
        """,
    ),
    (
        26,
        """
        CREATE INDEX IF NOT EXISTS idx_goodreads_shelf_items_title_author
            ON goodreads_shelf_items(title, author);
        """,
    ),
    (
        27,
        """
        ALTER TABLE sources ADD COLUMN last_attempted_at TEXT;
        UPDATE sources SET last_attempted_at=last_scanned_at
            WHERE last_attempted_at IS NULL AND last_scanned_at IS NOT NULL;
        CREATE INDEX IF NOT EXISTS idx_sources_lifecycle_enabled_attempt
            ON sources(lifecycle, enabled, last_attempted_at);
        ALTER TABLE candidate_quality ADD COLUMN metadata_retry_status TEXT NOT NULL DEFAULT '';
        """,
    ),
    (
        28,
        """
        CREATE INDEX IF NOT EXISTS idx_recommendation_impressions_visible
            ON recommendation_impressions(candidate_id, visible_at)
            WHERE visible_at IS NOT NULL;
        CREATE INDEX IF NOT EXISTS idx_recommendation_runs_created_at
            ON recommendation_runs(created_at);
        CREATE INDEX IF NOT EXISTS idx_recommendation_run_evidence_captured_at
            ON recommendation_run_evidence(captured_at);
        CREATE INDEX IF NOT EXISTS idx_scoring_batches_captured_at
            ON scoring_batches(captured_at);
        CREATE TRIGGER IF NOT EXISTS embeddings_clear_after_candidate_delete
        AFTER DELETE ON candidates
        BEGIN
            DELETE FROM embeddings
                WHERE entity_type='candidate' AND entity_id=OLD.id;
        END;
        CREATE TRIGGER IF NOT EXISTS embeddings_clear_after_read_delete
        AFTER DELETE ON reads
        BEGIN
            DELETE FROM embeddings
                WHERE entity_type='read' AND entity_id=OLD.id;
        END;
        """,
    ),
    (
        29,
        """
        CREATE TABLE IF NOT EXISTS candidate_sources (
            candidate_id INTEGER NOT NULL REFERENCES candidates(id) ON DELETE CASCADE,
            source_id INTEGER NOT NULL REFERENCES sources(id),
            source_url TEXT NOT NULL DEFAULT '',
            first_seen_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            last_seen_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY(candidate_id, source_id)
        );
        CREATE INDEX IF NOT EXISTS idx_candidate_sources_source
            ON candidate_sources(source_id, candidate_id);
        INSERT OR IGNORE INTO candidate_sources(
            candidate_id, source_id, source_url, first_seen_at, last_seen_at
        )
        SELECT
            c.id,
            c.source_id,
            c.source_url,
            COALESCE(c.created_at, CURRENT_TIMESTAMP),
            COALESCE(c.updated_at, c.created_at, CURRENT_TIMESTAMP)
        FROM candidates c
        WHERE c.source_id IS NOT NULL
          AND EXISTS (SELECT 1 FROM sources s WHERE s.id = c.source_id);
        INSERT OR IGNORE INTO candidate_sources(
            candidate_id, source_id, source_url, first_seen_at, last_seen_at
        )
        SELECT
            ae.candidate_id,
            s.id,
            MAX(ae.source_url),
            COALESCE(MIN(ae.fetched_at), CURRENT_TIMESTAMP),
            COALESCE(MAX(ae.fetched_at), CURRENT_TIMESTAMP)
        FROM association_evidence ae
        JOIN candidates c ON c.id = ae.candidate_id
        JOIN sources s ON s.url = 'association://' || ae.provider AND s.kind = 'association'
        GROUP BY ae.candidate_id, s.id;
        UPDATE candidates
        SET source_id = resolved.next_source_id
        FROM (
            SELECT c.id AS candidate_id, best.source_id AS next_source_id
            FROM candidates c
            LEFT JOIN (
                SELECT candidate_id, source_id
                FROM (
                    SELECT
                        cs.candidate_id,
                        cs.source_id,
                        ROW_NUMBER() OVER (
                            PARTITION BY cs.candidate_id
                            ORDER BY
                                s.enabled DESC,
                                CASE WHEN s.kind != 'association' THEN 1 ELSE 0 END DESC,
                                s.weight DESC,
                                s.id ASC
                        ) AS rn
                    FROM candidate_sources cs
                    JOIN sources s ON s.id = cs.source_id
                )
                WHERE rn = 1
            ) AS best ON best.candidate_id = c.id
            WHERE c.source_id IS NOT best.source_id
        ) AS resolved
        WHERE candidates.id = resolved.candidate_id;
        CREATE TRIGGER IF NOT EXISTS candidate_sources_after_candidate_insert
        AFTER INSERT ON candidates
        WHEN NEW.source_id IS NOT NULL
          AND EXISTS (SELECT 1 FROM sources s WHERE s.id = NEW.source_id)
        BEGIN
            INSERT INTO candidate_sources(
                candidate_id, source_id, source_url, first_seen_at, last_seen_at
            )
            VALUES (
                NEW.id,
                NEW.source_id,
                NEW.source_url,
                COALESCE(NEW.created_at, CURRENT_TIMESTAMP),
                COALESCE(NEW.updated_at, NEW.created_at, CURRENT_TIMESTAMP)
            )
            ON CONFLICT(candidate_id, source_id) DO NOTHING;
        END;
        CREATE TRIGGER IF NOT EXISTS candidate_sources_after_candidate_source_reassign
        AFTER UPDATE OF source_id ON candidates
        WHEN NEW.source_id IS NOT OLD.source_id
        BEGIN
            DELETE FROM candidate_sources
            WHERE candidate_id = NEW.id
              AND (
                  NEW.source_id IS NULL
                  OR (
                      OLD.source_id IS NOT NULL
                      AND source_id = OLD.source_id
                      AND NOT EXISTS (
                          SELECT 1 FROM candidate_sources cs
                          WHERE cs.candidate_id = NEW.id AND cs.source_id = NEW.source_id
                      )
                  )
              );
            INSERT INTO candidate_sources(
                candidate_id, source_id, source_url, first_seen_at, last_seen_at
            )
            SELECT
                NEW.id,
                NEW.source_id,
                NEW.source_url,
                COALESCE(NEW.created_at, CURRENT_TIMESTAMP),
                COALESCE(NEW.updated_at, NEW.created_at, CURRENT_TIMESTAMP)
            WHERE NEW.source_id IS NOT NULL
              AND EXISTS (SELECT 1 FROM sources s WHERE s.id = NEW.source_id)
              AND NOT EXISTS (
                  SELECT 1 FROM candidate_sources cs
                  WHERE cs.candidate_id = NEW.id AND cs.source_id = NEW.source_id
              );
            UPDATE candidates
            SET source_id = resolved.next_source_id
            FROM (
                SELECT c.id AS candidate_id, best.source_id AS next_source_id
                FROM candidates c
                LEFT JOIN (
                    SELECT candidate_id, source_id
                    FROM (
                        SELECT
                            cs.candidate_id,
                            cs.source_id,
                            ROW_NUMBER() OVER (
                                PARTITION BY cs.candidate_id
                                ORDER BY
                                    s.enabled DESC,
                                    CASE
                                        WHEN s.kind IN ('web', 'builtin') THEN 2
                                        WHEN s.kind = 'pasted' THEN 1
                                        WHEN s.kind = 'association' THEN 0
                                        ELSE 1
                                    END DESC,
                                    s.weight DESC,
                                    s.id ASC
                            ) AS rn
                        FROM candidate_sources cs
                        JOIN sources s ON s.id = cs.source_id
                        WHERE cs.candidate_id = NEW.id
                    )
                    WHERE rn = 1
                ) AS best ON best.candidate_id = c.id
                WHERE c.id = NEW.id
                  AND c.source_id IS NOT best.source_id
            ) AS resolved
            WHERE candidates.id = resolved.candidate_id;
        END;
        CREATE TRIGGER IF NOT EXISTS candidates_sync_source_after_source_update
        AFTER UPDATE OF enabled, weight, kind ON sources
        WHEN OLD.enabled IS NOT NEW.enabled
          OR OLD.weight IS NOT NEW.weight
          OR OLD.kind IS NOT NEW.kind
        BEGIN
            UPDATE candidates
            SET source_id = resolved.next_source_id,
                updated_at = CURRENT_TIMESTAMP
            FROM (
                SELECT candidate_id, source_id AS next_source_id
                FROM (
                    SELECT
                        cs.candidate_id,
                        cs.source_id,
                        ROW_NUMBER() OVER (
                            PARTITION BY cs.candidate_id
                            ORDER BY
                                s.enabled DESC,
                                CASE
                                    WHEN s.kind IN ('web', 'builtin') THEN 2
                                    WHEN s.kind = 'pasted' THEN 1
                                    WHEN s.kind = 'association' THEN 0
                                    ELSE 1
                                END DESC,
                                s.weight DESC,
                                s.id ASC
                        ) AS rn
                    FROM candidate_sources cs
                    JOIN sources s ON s.id = cs.source_id
                    WHERE cs.candidate_id IN (
                        SELECT candidate_id FROM candidate_sources WHERE source_id = NEW.id
                    )
                )
                WHERE rn = 1
            ) AS resolved
            WHERE candidates.id = resolved.candidate_id
              AND candidates.source_id IS NOT resolved.next_source_id;
        END;
        """,
    ),
    # Migration 30 adds structured secondary contributor storage for Goodreads
    # CSV imports without a historical backfill: existing reads and shelf rows
    # default to '' and match no secondary co-authors until the user re-imports
    # their Goodreads CSV export.
    (
        30,
        """
        ALTER TABLE reads ADD COLUMN additional_authors TEXT NOT NULL DEFAULT '';
        ALTER TABLE goodreads_shelf_items ADD COLUMN additional_authors TEXT NOT NULL DEFAULT '';
        """,
    ),
    (
        31,
        """
        DROP TABLE IF EXISTS temp._m31_demo_reads;
        CREATE TEMP TABLE _m31_demo_reads (
            id INTEGER PRIMARY KEY,
            title TEXT NOT NULL,
            author TEXT NOT NULL,
            isbn TEXT NOT NULL,
            openlibrary_work_id TEXT NOT NULL
        );
        INSERT INTO temp._m31_demo_reads(id, title, author, isbn, openlibrary_work_id)
        SELECT id, title, author, COALESCE(isbn, ''), COALESCE(openlibrary_work_id, '')
        FROM reads
        WHERE source = 'demo'
          AND (
              EXISTS (SELECT 1 FROM reads WHERE source != 'demo')
              OR EXISTS (
                  SELECT 1 FROM sources
                  WHERE url = 'builtin://upcoming' AND enabled = 0
              )
          );

        DROP TABLE IF EXISTS temp._m31_demo_events;
        CREATE TEMP TABLE _m31_demo_events (
            event_id INTEGER,
            event_key TEXT NOT NULL,
            run_id TEXT,
            candidate_id INTEGER
        );
        INSERT INTO temp._m31_demo_events(event_id, event_key, run_id, candidate_id)
        SELECT NULL, printf('read:%08d', id), NULL, NULL
        FROM temp._m31_demo_reads;
        INSERT INTO temp._m31_demo_events(event_id, event_key, run_id, candidate_id)
        SELECT e.id, e.event_key, e.run_id, e.candidate_id
        FROM recommendation_events e
        WHERE EXISTS (
            SELECT 1 FROM temp._m31_demo_reads r
            WHERE e.event_key = printf('read:%08d', r.id)
               OR e.event_key GLOB printf('read:%08d:*', r.id)
               OR e.event_key GLOB printf('manual-read:*:%08d', r.id)
               OR e.event_key GLOB printf('attribution:read:%08d:*', r.id)
        )
           OR (
            e.event_type = 'read'
            AND json_valid(e.metadata)
            AND json_extract(e.metadata, '$.read_source') = 'demo'
            AND (
                EXISTS (SELECT 1 FROM reads WHERE source != 'demo')
                OR EXISTS (
                    SELECT 1 FROM sources
                    WHERE url = 'builtin://upcoming' AND enabled = 0
                )
            )
        );
        INSERT INTO temp._m31_demo_events(event_id, event_key, run_id, candidate_id)
        SELECT NULL, ee.event_key, ee.run_id, ee.candidate_id
        FROM recommendation_evidence_events ee
        WHERE EXISTS (
            SELECT 1 FROM temp._m31_demo_reads r
            WHERE ee.event_key = printf('read:%08d', r.id)
               OR ee.event_key GLOB printf('read:%08d:*', r.id)
               OR ee.event_key GLOB printf('manual-read:*:%08d', r.id)
               OR ee.event_key GLOB printf('attribution:read:%08d:*', r.id)
        )
           OR ee.event_key IN (SELECT DISTINCT event_key FROM temp._m31_demo_events);
        INSERT INTO temp._m31_demo_events(event_id, event_key, run_id, candidate_id)
        SELECT NULL, eo.event_key, eo.run_id, eo.candidate_id
        FROM recommendation_evidence_outcomes eo
        WHERE EXISTS (
            SELECT 1 FROM temp._m31_demo_reads r
            WHERE eo.event_key = printf('read:%08d', r.id)
               OR eo.event_key GLOB printf('read:%08d:*', r.id)
               OR eo.event_key GLOB printf('manual-read:*:%08d', r.id)
               OR eo.event_key GLOB printf('attribution:read:%08d:*', r.id)
        )
           OR eo.event_key IN (SELECT DISTINCT event_key FROM temp._m31_demo_events);

        DROP TABLE IF EXISTS temp._m31_demo_batches;
        CREATE TEMP TABLE _m31_demo_batches (batch_id TEXT PRIMARY KEY);
        INSERT OR IGNORE INTO temp._m31_demo_batches(batch_id)
        SELECT DISTINCT batch_id
        FROM scoring_batch_reads
        WHERE read_id IN (SELECT id FROM temp._m31_demo_reads);

        DROP TABLE IF EXISTS temp._m31_demo_runs;
        CREATE TEMP TABLE _m31_demo_runs (run_id TEXT PRIMARY KEY);
        INSERT OR IGNORE INTO temp._m31_demo_runs(run_id)
        SELECT i.run_id
        FROM recommendation_outcomes o
        JOIN recommendation_impressions i ON i.id = o.impression_id
        WHERE o.read_id IN (SELECT id FROM temp._m31_demo_reads)
          AND i.run_id IS NOT NULL AND i.run_id != '';
        INSERT OR IGNORE INTO temp._m31_demo_runs(run_id)
        SELECT run_id FROM temp._m31_demo_events
        WHERE run_id IS NOT NULL AND run_id != '';
        INSERT OR IGNORE INTO temp._m31_demo_runs(run_id)
        SELECT run_id FROM recommendation_run_evidence_scoring_batches
        WHERE score_batch_id IN (SELECT batch_id FROM temp._m31_demo_batches)
          AND run_id IS NOT NULL AND run_id != '';

        INSERT INTO jobs(id, kind, status)
        SELECT 'migration-31-score-' || lower(hex(randomblob(8))), 'score', 'queued'
        WHERE (
            EXISTS (SELECT 1 FROM temp._m31_demo_reads)
            OR EXISTS (SELECT 1 FROM temp._m31_demo_events WHERE event_id IS NOT NULL)
            OR EXISTS (SELECT 1 FROM temp._m31_demo_batches)
        )
          AND NOT EXISTS (
              SELECT 1 FROM jobs
              WHERE kind = 'score' AND status IN ('queued', 'running')
          );

        UPDATE candidates
        SET status = CASE
                WHEN EXISTS (
                    SELECT 1 FROM sources s
                    WHERE s.id = candidates.source_id AND s.enabled = 1
                ) AND EXISTS (
                    SELECT 1 FROM candidate_quality q
                    WHERE q.candidate_id = candidates.id AND q.quality_status = 'accepted'
                ) THEN 'recommended'
                ELSE 'new'
            END,
            score = CASE
                WHEN EXISTS (
                    SELECT 1 FROM sources s
                    WHERE s.id = candidates.source_id AND s.enabled = 1
                ) AND EXISTS (
                    SELECT 1 FROM candidate_quality q
                    WHERE q.candidate_id = candidates.id AND q.quality_status = 'accepted'
                ) THEN score
                ELSE 0
            END,
            explanation = CASE
                WHEN EXISTS (
                    SELECT 1 FROM sources s
                    WHERE s.id = candidates.source_id AND s.enabled = 1
                ) AND EXISTS (
                    SELECT 1 FROM candidate_quality q
                    WHERE q.candidate_id = candidates.id AND q.quality_status = 'accepted'
                ) THEN explanation
                ELSE '[]'
            END,
            score_batch_id = NULL,
            updated_at = CURRENT_TIMESTAMP
        WHERE status = 'read'
          AND (
              id IN (
                  SELECT candidate_id FROM temp._m31_demo_events
                  WHERE candidate_id IS NOT NULL
              )
              OR EXISTS (
                  SELECT 1 FROM temp._m31_demo_reads r
                  WHERE (
                      lower(trim(r.title)) = lower(trim(candidates.title))
                      AND replace(replace(lower(trim(r.author)), '.', ''), ' ', '')
                          = replace(replace(lower(trim(candidates.author)), '.', ''), ' ', '')
                  )
                     OR (
                      r.isbn != ''
                      AND (
                          r.isbn = candidates.isbn13
                          OR r.isbn = candidates.isbn10
                          OR EXISTS (
                              SELECT 1 FROM candidate_quality q
                              WHERE q.candidate_id = candidates.id
                                AND (r.isbn = q.isbn13 OR r.isbn = q.isbn10)
                          )
                      )
                  )
                     OR (
                      r.openlibrary_work_id != ''
                      AND EXISTS (
                          SELECT 1 FROM candidate_quality q
                          WHERE q.candidate_id = candidates.id
                            AND q.work_id = r.openlibrary_work_id
                      )
                  )
              )
          )
          AND NOT EXISTS (
              SELECT 1 FROM reads keep
              WHERE keep.source != 'demo'
                AND (
                    (
                        lower(trim(keep.title)) = lower(trim(candidates.title))
                        AND replace(replace(lower(trim(keep.author)), '.', ''), ' ', '')
                            = replace(replace(lower(trim(candidates.author)), '.', ''), ' ', '')
                    )
                    OR (
                        COALESCE(keep.isbn, '') != ''
                        AND (
                            keep.isbn = candidates.isbn13
                            OR keep.isbn = candidates.isbn10
                            OR EXISTS (
                                SELECT 1 FROM candidate_quality q
                                WHERE q.candidate_id = candidates.id
                                  AND (keep.isbn = q.isbn13 OR keep.isbn = q.isbn10)
                            )
                        )
                    )
                    OR (
                        COALESCE(keep.openlibrary_work_id, '') != ''
                        AND EXISTS (
                            SELECT 1 FROM candidate_quality q
                            WHERE q.candidate_id = candidates.id
                              AND q.work_id = keep.openlibrary_work_id
                        )
                    )
                )
          );

        UPDATE candidates
        SET score_batch_id = NULL
        WHERE score_batch_id IN (SELECT batch_id FROM temp._m31_demo_batches);

        DELETE FROM recommendation_run_evidence_scoring_batches
        WHERE score_batch_id IN (SELECT batch_id FROM temp._m31_demo_batches)
           OR run_id IN (SELECT run_id FROM temp._m31_demo_runs);
        DELETE FROM scoring_batch_vectors
        WHERE batch_id IN (SELECT batch_id FROM temp._m31_demo_batches);
        DELETE FROM scoring_batch_candidates
        WHERE batch_id IN (SELECT batch_id FROM temp._m31_demo_batches);
        DELETE FROM scoring_batch_reads
        WHERE batch_id IN (SELECT batch_id FROM temp._m31_demo_batches);
        DELETE FROM scoring_batches
        WHERE id IN (SELECT batch_id FROM temp._m31_demo_batches);

        DELETE FROM recommendation_outcomes
        WHERE read_id IN (SELECT id FROM temp._m31_demo_reads)
           OR event_id IN (
               SELECT event_id FROM temp._m31_demo_events WHERE event_id IS NOT NULL
           )
           OR event_id IN (
               SELECT id FROM recommendation_events
               WHERE event_key IN (SELECT DISTINCT event_key FROM temp._m31_demo_events)
           );
        DELETE FROM recommendation_events
        WHERE id IN (
               SELECT event_id FROM temp._m31_demo_events WHERE event_id IS NOT NULL
           )
           OR event_key IN (SELECT DISTINCT event_key FROM temp._m31_demo_events);
        DELETE FROM recommendation_evidence_outcomes
        WHERE event_key IN (SELECT DISTINCT event_key FROM temp._m31_demo_events);
        DELETE FROM recommendation_evidence_events
        WHERE event_key IN (SELECT DISTINCT event_key FROM temp._m31_demo_events);
        DELETE FROM recommendation_run_evidence_vectors
        WHERE run_id IN (SELECT run_id FROM temp._m31_demo_runs);
        DELETE FROM recommendation_run_evidence_candidates
        WHERE run_id IN (SELECT run_id FROM temp._m31_demo_runs);
        DELETE FROM recommendation_run_evidence
        WHERE run_id IN (SELECT run_id FROM temp._m31_demo_runs);

        DELETE FROM recommendation_evidence_vectors
        WHERE (
            EXISTS (SELECT 1 FROM temp._m31_demo_batches)
            OR EXISTS (SELECT 1 FROM temp._m31_demo_runs)
        )
          AND NOT EXISTS (
              SELECT 1 FROM recommendation_run_evidence_vectors r
              WHERE r.artifact_hash = recommendation_evidence_vectors.artifact_hash
          )
          AND NOT EXISTS (
              SELECT 1 FROM scoring_batch_vectors s
              WHERE s.artifact_hash = recommendation_evidence_vectors.artifact_hash
          );

        DELETE FROM embeddings
        WHERE entity_type = 'read'
          AND entity_id IN (SELECT id FROM temp._m31_demo_reads);
        DELETE FROM association_evidence
        WHERE seed_read_id IN (SELECT id FROM temp._m31_demo_reads);
        DELETE FROM read_metadata
        WHERE read_id IN (SELECT id FROM temp._m31_demo_reads);
        DELETE FROM metadata_field_provenance
        WHERE entity_type = 'read'
          AND entity_id IN (SELECT id FROM temp._m31_demo_reads);
        DELETE FROM reads
        WHERE id IN (SELECT id FROM temp._m31_demo_reads);

        DROP TABLE temp._m31_demo_runs;
        DROP TABLE temp._m31_demo_batches;
        DROP TABLE temp._m31_demo_events;
        DROP TABLE temp._m31_demo_reads;
        """,
    ),
    (
        32,
        """
        -- DYNAMIC_GOODREADS_SHELF_ITEMS_REBUILD
        DROP TABLE IF EXISTS goodreads_shelf_items_v2;
        CREATE TABLE goodreads_shelf_items_v2 (
            id INTEGER PRIMARY KEY,
            shelf TEXT NOT NULL CHECK(shelf IN ('to-read', 'currently-reading')),
            source TEXT NOT NULL DEFAULT 'goodreads_csv' CHECK(source IN ('goodreads_csv', 'goodreads_rss', 'storygraph_csv', 'legacy')),
            title TEXT NOT NULL,
            author TEXT NOT NULL,
            isbn TEXT,
            openlibrary_work_id TEXT,
            added_at TEXT,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            additional_authors TEXT NOT NULL DEFAULT '',
            UNIQUE(source, title, author)
        );
        INSERT INTO goodreads_shelf_items_v2(
            shelf, source, title, author, isbn, openlibrary_work_id, added_at, updated_at, additional_authors
        )
        SELECT
            shelf,
            'legacy',
            title,
            author,
            isbn,
            openlibrary_work_id,
            added_at,
            updated_at,
            additional_authors
        FROM (
            SELECT shelf, title, author, isbn, openlibrary_work_id, added_at, updated_at, additional_authors
            FROM goodreads_shelf_items
            ORDER BY updated_at ASC, id ASC
            LIMIT -1
        )
        WHERE 1=1
        ON CONFLICT(source, title, author) DO UPDATE SET
            shelf=excluded.shelf,
            isbn=COALESCE(excluded.isbn, goodreads_shelf_items_v2.isbn),
            openlibrary_work_id=COALESCE(NULLIF(excluded.openlibrary_work_id, ''), goodreads_shelf_items_v2.openlibrary_work_id),
            added_at=COALESCE(excluded.added_at, goodreads_shelf_items_v2.added_at),
            updated_at=excluded.updated_at,
            additional_authors=COALESCE(NULLIF(excluded.additional_authors, ''), goodreads_shelf_items_v2.additional_authors, excluded.additional_authors);
        DROP INDEX IF EXISTS idx_goodreads_shelf_items_shelf;
        DROP INDEX IF EXISTS idx_goodreads_shelf_items_source_shelf;
        DROP INDEX IF EXISTS idx_goodreads_shelf_items_title_author;
        DROP TABLE goodreads_shelf_items;
        ALTER TABLE goodreads_shelf_items_v2 RENAME TO goodreads_shelf_items;
        CREATE INDEX idx_goodreads_shelf_items_shelf
            ON goodreads_shelf_items(shelf, updated_at DESC);
        CREATE INDEX idx_goodreads_shelf_items_source_shelf
            ON goodreads_shelf_items(source, shelf);
        CREATE INDEX idx_goodreads_shelf_items_title_author
            ON goodreads_shelf_items(title, author);
        UPDATE candidates
        SET status='new', score=0, explanation='[]', score_batch_id=NULL, updated_at=CURRENT_TIMESTAMP
        WHERE status='hidden'
          AND NOT EXISTS (
              SELECT 1 FROM feedback f
              WHERE f.candidate_id = candidates.id
                AND f.undone_at IS NULL
                AND f.action IN ('reject', 'maybe_later')
                AND f.id = (
                    SELECT MAX(f2.id) FROM feedback f2
                    WHERE f2.candidate_id = candidates.id
                      AND f2.undone_at IS NULL
                )
          )
          AND NOT EXISTS (
              SELECT 1 FROM recommendation_events e
              WHERE e.candidate_id = candidates.id
                AND e.event_type IN ('reject', 'maybe_later')
                AND e.id = (
                    SELECT MAX(e2.id) FROM recommendation_events e2
                    WHERE e2.candidate_id = candidates.id
                )
          );
        """,
    ),
    (
        33,
        """
        ALTER TABLE candidate_quality ADD COLUMN openlibrary_work_id TEXT NOT NULL DEFAULT '';
        ALTER TABLE candidate_quality ADD COLUMN isbn_verified INTEGER NOT NULL DEFAULT 0
            CHECK(isbn_verified IN (0, 1));
        CREATE INDEX IF NOT EXISTS idx_candidate_quality_openlibrary_work_id
            ON candidate_quality(openlibrary_work_id);

        UPDATE candidate_quality
        SET openlibrary_work_id = CASE
            WHEN INSTR(path_part, '/BOOKS/') > 0 THEN ''
            WHEN INSTR(path_part, '/WORKS/') > 0 THEN (
                SELECT CASE
                    WHEN tok GLOB 'OL[0-9]*W'
                         AND SUBSTR(tok, 3, LENGTH(tok) - 3) NOT GLOB '*[^0-9]*'
                         AND (
                             after_w = ''
                             OR SUBSTR(after_w, 1, 1) IN ('/', '?', '#')
                             OR (
                                 SUBSTR(after_w, 1, 5) = '.JSON'
                                 AND (LENGTH(after_w) = 5 OR SUBSTR(after_w, 6, 1) IN ('/', '?', '#'))
                             )
                         )
                    THEN '/works/' || tok
                    ELSE ''
                END
                FROM (
                    SELECT
                        CASE WHEN INSTR(tail, 'W') > 0 THEN SUBSTR(tail, 1, INSTR(tail, 'W')) ELSE '' END AS tok,
                        CASE WHEN INSTR(tail, 'W') > 0 THEN SUBSTR(tail, INSTR(tail, 'W') + 1) ELSE '' END AS after_w
                    FROM (
                        SELECT SUBSTR(
                            path_part,
                            INSTR(path_part, '/WORKS/') + 7
                        ) AS tail
                    )
                )
            )
            WHEN LOWER(TRIM(provider)) = 'openlibrary'
                 AND path_part GLOB 'OL[0-9]*W'
                 AND SUBSTR(path_part, 3, LENGTH(path_part) - 3) NOT GLOB '*[^0-9]*'
            THEN '/works/' || path_part
            ELSE ''
        END
        FROM (
            SELECT
                cq.candidate_id AS cid,
                CASE
                    WHEN INSTR(no_query, '#') > 0 THEN SUBSTR(no_query, 1, INSTR(no_query, '#') - 1)
                    ELSE no_query
                END AS path_part
            FROM candidate_quality cq
            JOIN (
                SELECT
                    candidate_id,
                    CASE
                        WHEN INSTR(UPPER(TRIM(work_id)), '?') > 0
                        THEN SUBSTR(UPPER(TRIM(work_id)), 1, INSTR(UPPER(TRIM(work_id)), '?') - 1)
                        ELSE UPPER(TRIM(work_id))
                    END AS no_query
                FROM candidate_quality
                WHERE TRIM(work_id) != ''
            ) stripped ON stripped.candidate_id = cq.candidate_id
        ) parsed
        WHERE candidate_quality.candidate_id = parsed.cid;

        UPDATE candidate_quality
        SET openlibrary_work_id = COALESCE((
            SELECT CASE
                WHEN INSTR(path_part, '/BOOKS/') > 0 THEN ''
                WHEN tok GLOB 'OL[0-9]*W'
                     AND SUBSTR(tok, 3, LENGTH(tok) - 3) NOT GLOB '*[^0-9]*'
                     AND (
                         after_w = ''
                         OR SUBSTR(after_w, 1, 1) = '/'
                         OR (
                             SUBSTR(after_w, 1, 5) = '.JSON'
                             AND (LENGTH(after_w) = 5 OR SUBSTR(after_w, 6, 1) = '/')
                         )
                     )
                THEN '/works/' || tok
                ELSE ''
            END
            FROM (
                SELECT
                    path_part,
                    CASE WHEN INSTR(tail, 'W') > 0 THEN SUBSTR(tail, 1, INSTR(tail, 'W')) ELSE '' END AS tok,
                    CASE WHEN INSTR(tail, 'W') > 0 THEN SUBSTR(tail, INSTR(tail, 'W') + 1) ELSE '' END AS after_w
                FROM (
                    SELECT
                        path_part,
                        CASE
                            WHEN INSTR(path_part, '/WORKS/') > 0
                            THEN SUBSTR(path_part, INSTR(path_part, '/WORKS/') + 7)
                            ELSE ''
                        END AS tail
                    FROM (
                        SELECT
                            CASE
                                WHEN INSTR(no_query, '#') > 0 THEN SUBSTR(no_query, 1, INSTR(no_query, '#') - 1)
                                ELSE no_query
                            END AS path_part
                        FROM (
                            SELECT
                                CASE
                                    WHEN INSTR(UPPER(TRIM(c.source_url)), '?') > 0
                                    THEN SUBSTR(UPPER(TRIM(c.source_url)), 1, INSTR(UPPER(TRIM(c.source_url)), '?') - 1)
                                    ELSE UPPER(TRIM(c.source_url))
                                END AS no_query
                            FROM candidates c
                            WHERE c.id = candidate_quality.candidate_id
                              AND INSTR(UPPER(COALESCE(c.source_url, '')), '/WORKS/') > 0
                        )
                    )
                )
            )
        ), '')
        WHERE openlibrary_work_id = ''
          AND EXISTS (
              SELECT 1 FROM candidates c
              WHERE c.id = candidate_quality.candidate_id
                AND INSTR(UPPER(COALESCE(c.source_url, '')), '/WORKS/') > 0
          );

        UPDATE candidate_quality
        SET isbn_verified = 1
        WHERE EXISTS (
            SELECT 1
            FROM (
                SELECT
                    c13,
                    c10,
                    q13,
                    q10,
                    CASE
                        WHEN LENGTH(c13) = 13
                             AND c13 NOT GLOB '*[^0-9]*'
                             AND SUBSTR(c13, 1, 3) IN ('978', '979')
                             AND ((10 - ((
                                 CAST(SUBSTR(c13, 1, 1) AS INT)
                                 + 3 * CAST(SUBSTR(c13, 2, 1) AS INT)
                                 + CAST(SUBSTR(c13, 3, 1) AS INT)
                                 + 3 * CAST(SUBSTR(c13, 4, 1) AS INT)
                                 + CAST(SUBSTR(c13, 5, 1) AS INT)
                                 + 3 * CAST(SUBSTR(c13, 6, 1) AS INT)
                                 + CAST(SUBSTR(c13, 7, 1) AS INT)
                                 + 3 * CAST(SUBSTR(c13, 8, 1) AS INT)
                                 + CAST(SUBSTR(c13, 9, 1) AS INT)
                                 + 3 * CAST(SUBSTR(c13, 10, 1) AS INT)
                                 + CAST(SUBSTR(c13, 11, 1) AS INT)
                                 + 3 * CAST(SUBSTR(c13, 12, 1) AS INT)
                             ) % 10)) % 10) = CAST(SUBSTR(c13, 13, 1) AS INT)
                        THEN 1 ELSE 0
                    END AS c13_valid,
                    CASE
                        WHEN LENGTH(c10) = 10
                             AND SUBSTR(c10, 1, 9) NOT GLOB '*[^0-9]*'
                             AND SUBSTR(c10, 10, 1) GLOB '[0-9X]'
                             AND ((11 - ((
                                 10 * CAST(SUBSTR(c10, 1, 1) AS INT)
                                 + 9 * CAST(SUBSTR(c10, 2, 1) AS INT)
                                 + 8 * CAST(SUBSTR(c10, 3, 1) AS INT)
                                 + 7 * CAST(SUBSTR(c10, 4, 1) AS INT)
                                 + 6 * CAST(SUBSTR(c10, 5, 1) AS INT)
                                 + 5 * CAST(SUBSTR(c10, 6, 1) AS INT)
                                 + 4 * CAST(SUBSTR(c10, 7, 1) AS INT)
                                 + 3 * CAST(SUBSTR(c10, 8, 1) AS INT)
                                 + 2 * CAST(SUBSTR(c10, 9, 1) AS INT)
                             ) % 11)) % 11) = CASE WHEN SUBSTR(c10, 10, 1) = 'X' THEN 10 ELSE CAST(SUBSTR(c10, 10, 1) AS INT) END
                        THEN 1 ELSE 0
                    END AS c10_valid,
                    CASE
                        WHEN LENGTH(q13) = 13
                             AND q13 NOT GLOB '*[^0-9]*'
                             AND SUBSTR(q13, 1, 3) IN ('978', '979')
                             AND ((10 - ((
                                 CAST(SUBSTR(q13, 1, 1) AS INT)
                                 + 3 * CAST(SUBSTR(q13, 2, 1) AS INT)
                                 + CAST(SUBSTR(q13, 3, 1) AS INT)
                                 + 3 * CAST(SUBSTR(q13, 4, 1) AS INT)
                                 + CAST(SUBSTR(q13, 5, 1) AS INT)
                                 + 3 * CAST(SUBSTR(q13, 6, 1) AS INT)
                                 + CAST(SUBSTR(q13, 7, 1) AS INT)
                                 + 3 * CAST(SUBSTR(q13, 8, 1) AS INT)
                                 + CAST(SUBSTR(q13, 9, 1) AS INT)
                                 + 3 * CAST(SUBSTR(q13, 10, 1) AS INT)
                                 + CAST(SUBSTR(q13, 11, 1) AS INT)
                                 + 3 * CAST(SUBSTR(q13, 12, 1) AS INT)
                             ) % 10)) % 10) = CAST(SUBSTR(q13, 13, 1) AS INT)
                        THEN 1 ELSE 0
                    END AS q13_valid,
                    CASE
                        WHEN LENGTH(q10) = 10
                             AND SUBSTR(q10, 1, 9) NOT GLOB '*[^0-9]*'
                             AND SUBSTR(q10, 10, 1) GLOB '[0-9X]'
                             AND ((11 - ((
                                 10 * CAST(SUBSTR(q10, 1, 1) AS INT)
                                 + 9 * CAST(SUBSTR(q10, 2, 1) AS INT)
                                 + 8 * CAST(SUBSTR(q10, 3, 1) AS INT)
                                 + 7 * CAST(SUBSTR(q10, 4, 1) AS INT)
                                 + 6 * CAST(SUBSTR(q10, 5, 1) AS INT)
                                 + 5 * CAST(SUBSTR(q10, 6, 1) AS INT)
                                 + 4 * CAST(SUBSTR(q10, 7, 1) AS INT)
                                 + 3 * CAST(SUBSTR(q10, 8, 1) AS INT)
                                 + 2 * CAST(SUBSTR(q10, 9, 1) AS INT)
                             ) % 11)) % 11) = CASE WHEN SUBSTR(q10, 10, 1) = 'X' THEN 10 ELSE CAST(SUBSTR(q10, 10, 1) AS INT) END
                        THEN 1 ELSE 0
                    END AS q10_valid
                FROM (
                    SELECT
                        REPLACE(REPLACE(UPPER(TRIM(COALESCE(c.isbn13, ''))), '-', ''), ' ', '') AS c13,
                        REPLACE(REPLACE(UPPER(TRIM(COALESCE(c.isbn10, ''))), '-', ''), ' ', '') AS c10,
                        REPLACE(REPLACE(UPPER(TRIM(COALESCE(candidate_quality.isbn13, ''))), '-', ''), ' ', '') AS q13,
                        REPLACE(REPLACE(UPPER(TRIM(COALESCE(candidate_quality.isbn10, ''))), '-', ''), ' ', '') AS q10
                    FROM candidates c
                    WHERE c.id = candidate_quality.candidate_id
                )
            ) norm
            WHERE (norm.c13_valid = 1 AND norm.q13_valid = 1 AND norm.q13 = norm.c13)
               OR (norm.c10_valid = 1 AND norm.q10_valid = 1 AND norm.q10 = norm.c10)
               OR (
                   norm.c13_valid = 1
                   AND norm.q10_valid = 1
                   AND SUBSTR(norm.c13, 1, 3) = '978'
                   AND SUBSTR(norm.c13, 4, 9) = SUBSTR(norm.q10, 1, 9)
               )
               OR (
                   norm.c10_valid = 1
                   AND norm.q13_valid = 1
                   AND SUBSTR(norm.q13, 1, 3) = '978'
                   AND SUBSTR(norm.q13, 4, 9) = SUBSTR(norm.c10, 1, 9)
               )
        );

        CREATE TEMP TABLE _migration_33_requeue AS
        SELECT c.id AS candidate_id
        FROM candidates c
        JOIN candidate_quality q ON q.candidate_id = c.id
        WHERE c.status = 'rejected'
          AND TRIM(COALESCE(c.isbn13, '')) = ''
          AND TRIM(COALESCE(c.isbn10, '')) = ''
          AND q.quality_status = 'rejected'
          AND (TRIM(COALESCE(q.isbn13, '')) != '' OR TRIM(COALESCE(q.isbn10, '')) != '')
          AND json_valid(q.flags_json)
          AND EXISTS (
              SELECT 1 FROM json_each(q.flags_json)
              WHERE value IN ('read_overlap', 'duplicate_identity')
          )
          AND NOT EXISTS (
              SELECT 1 FROM json_each(q.flags_json)
              WHERE value IN (
                  'missing_title',
                  'noise_title',
                  'missing_author',
                  'unknown_author',
                  'title_equals_author',
                  'title_contains_url',
                  'shortlisted_overlap'
              )
          )
          AND NOT EXISTS (
              SELECT 1 FROM feedback f
              WHERE f.candidate_id = c.id
                AND f.undone_at IS NULL
                AND f.action IN ('reject', 'maybe_later')
                AND f.id = (
                    SELECT MAX(f2.id) FROM feedback f2
                    WHERE f2.candidate_id = c.id
                      AND f2.undone_at IS NULL
                )
          )
          AND NOT EXISTS (
              SELECT 1 FROM recommendation_events e
              WHERE e.candidate_id = c.id
                AND e.event_type IN ('reject', 'maybe_later')
                AND e.id = (
                    SELECT MAX(e2.id) FROM recommendation_events e2
                    WHERE e2.candidate_id = c.id
                )
          );

        UPDATE candidates
        SET status = 'new', updated_at = CURRENT_TIMESTAMP
        WHERE id IN (SELECT candidate_id FROM _migration_33_requeue);

        UPDATE candidate_quality
        SET quality_status = 'pending',
            flags_json = COALESCE(
                (
                    SELECT json_group_array(value)
                    FROM json_each(candidate_quality.flags_json)
                    WHERE value NOT IN ('read_overlap', 'duplicate_identity')
                ),
                '[]'
            ),
            isbn_verified = 0,
            updated_at = CURRENT_TIMESTAMP
        WHERE candidate_id IN (SELECT candidate_id FROM _migration_33_requeue);

        DROP TABLE _migration_33_requeue;
        """,
    ),
    (
        34,
        """
        -- DYNAMIC_REPAIR_ZERO_READ_RATINGS
        INSERT INTO jobs(id, kind, status)
        SELECT 'migration-34-score-' || lower(hex(randomblob(8))), 'score', 'queued'
        WHERE (
            EXISTS (SELECT 1 FROM reads WHERE rating IS NOT NULL AND rating <= 0)
            OR EXISTS (
                SELECT 1 FROM recommendation_events
                WHERE event_type = 'read' AND value IS NOT NULL AND value <= 0
            )
        )
          AND NOT EXISTS (
              SELECT 1 FROM jobs
              WHERE kind = 'score' AND status IN ('queued', 'running')
          );
        UPDATE reads
        SET rating = NULL
        WHERE rating IS NOT NULL AND rating <= 0;
        """,
    ),
    (
        35,
        """
        CREATE INDEX IF NOT EXISTS idx_recommendation_events_candidate_type_time
            ON recommendation_events(candidate_id, event_type, occurred_at DESC);
        """,
    ),
    (
        36,
        """
        DELETE FROM candidate_quality
        WHERE NOT EXISTS (
            SELECT 1 FROM candidates WHERE id=candidate_quality.candidate_id
        );
        -- Maintenance connections can have foreign key enforcement disabled.
        CREATE TRIGGER IF NOT EXISTS candidate_quality_after_delete
        AFTER DELETE ON candidates
        BEGIN
            DELETE FROM candidate_quality WHERE candidate_id=OLD.id;
        END;
        """,
    ),
    (
        37,
        """
        -- DYNAMIC_SHELF_ITEMS_MULTI_TRACKER_V37
        DROP TABLE IF EXISTS goodreads_shelf_items_v3;
        CREATE TABLE goodreads_shelf_items_v3 (
            id INTEGER PRIMARY KEY,
            shelf TEXT NOT NULL CHECK(shelf IN ('to-read', 'currently-reading', 'did-not-finish')),
            source TEXT NOT NULL DEFAULT 'goodreads_csv' CHECK(source IN ('goodreads_csv', 'goodreads_rss', 'storygraph_csv', 'bookwyrm_csv', 'calibre_csv', 'openlibrary_csv', 'openreads_csv', 'librarything_tsv', 'legacy')),
            title TEXT NOT NULL,
            author TEXT NOT NULL,
            isbn TEXT,
            openlibrary_work_id TEXT,
            added_at TEXT,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            additional_authors TEXT NOT NULL DEFAULT '',
            UNIQUE(source, title, author)
        );
        INSERT INTO goodreads_shelf_items_v3(
            shelf, source, title, author, isbn, openlibrary_work_id, added_at, updated_at, additional_authors
        )
        SELECT
            shelf,
            CASE WHEN source IN ('goodreads_csv', 'goodreads_rss', 'storygraph_csv', 'bookwyrm_csv', 'calibre_csv', 'openlibrary_csv', 'openreads_csv', 'librarything_tsv', 'legacy') THEN source ELSE 'legacy' END,
            title,
            author,
            isbn,
            openlibrary_work_id,
            added_at,
            updated_at,
            additional_authors
        FROM (
            SELECT shelf, source, title, author, isbn, openlibrary_work_id, added_at, updated_at, additional_authors
            FROM goodreads_shelf_items
            WHERE shelf IN ('to-read', 'currently-reading', 'did-not-finish')
            ORDER BY updated_at ASC, id ASC
            LIMIT -1
        )
        WHERE 1=1
        ON CONFLICT(source, title, author) DO UPDATE SET
            shelf=excluded.shelf,
            isbn=COALESCE(excluded.isbn, goodreads_shelf_items_v3.isbn),
            openlibrary_work_id=COALESCE(NULLIF(excluded.openlibrary_work_id, ''), goodreads_shelf_items_v3.openlibrary_work_id),
            added_at=COALESCE(excluded.added_at, goodreads_shelf_items_v3.added_at),
            updated_at=excluded.updated_at,
            additional_authors=COALESCE(NULLIF(excluded.additional_authors, ''), goodreads_shelf_items_v3.additional_authors, excluded.additional_authors);
        DROP INDEX IF EXISTS idx_goodreads_shelf_items_shelf;
        DROP INDEX IF EXISTS idx_goodreads_shelf_items_source_shelf;
        DROP INDEX IF EXISTS idx_goodreads_shelf_items_title_author;
        DROP TABLE goodreads_shelf_items;
        ALTER TABLE goodreads_shelf_items_v3 RENAME TO goodreads_shelf_items;
        CREATE INDEX idx_goodreads_shelf_items_shelf
            ON goodreads_shelf_items(shelf, updated_at DESC);
        CREATE INDEX idx_goodreads_shelf_items_source_shelf
            ON goodreads_shelf_items(source, shelf);
        CREATE INDEX idx_goodreads_shelf_items_title_author
            ON goodreads_shelf_items(title, author);
        """,
    ),
    (
        IMPRESSION_EFFECTIVE_TIME_INDEX_MIGRATION_VERSION,
        f"""
        -- CREATE_IMPRESSION_EFFECTIVE_TIME_INDEX
        DROP INDEX IF EXISTS idx_recommendation_impressions_effective_time;
        CREATE INDEX idx_recommendation_impressions_effective_time
            ON recommendation_impressions(
                candidate_id,
                {IMPRESSION_EFFECTIVE_US_SQL} DESC,
                id DESC,
                {IMPRESSION_PRESENTED_US_SQL}
            );
        ANALYZE recommendation_impressions;
        """,
    ),
    (
        SHELF_EVIDENCE_MATCH_INDEX_MIGRATION_VERSION,
        """
        -- DYNAMIC_BACKFILL_SHELF_EVIDENCE_MATCHES
        ALTER TABLE scoring_batches
            ADD COLUMN shelf_evidence_indexed INTEGER NOT NULL DEFAULT 0
                CHECK(shelf_evidence_indexed IN (0, 1));
        ALTER TABLE recommendation_run_evidence
            ADD COLUMN shelf_evidence_indexed INTEGER NOT NULL DEFAULT 0
                CHECK(shelf_evidence_indexed IN (0, 1));
        ALTER TABLE recommendation_evidence_exposures
            ADD COLUMN shelf_evidence_indexed INTEGER NOT NULL DEFAULT 0
                CHECK(shelf_evidence_indexed IN (0, 1));

        CREATE TABLE IF NOT EXISTS scoring_batch_shelf_matches (
            key_kind TEXT NOT NULL CHECK(key_kind IN ('exact', 'prefix', 'candidate')),
            match_key TEXT NOT NULL,
            shelf_provider TEXT NOT NULL DEFAULT 'goodreads' CHECK(length(shelf_provider) > 0),
            batch_id TEXT NOT NULL REFERENCES scoring_batches(id) ON DELETE CASCADE,
            candidate_id INTEGER NOT NULL,
            PRIMARY KEY (key_kind, match_key, shelf_provider, batch_id, candidate_id)
        ) WITHOUT ROWID;
        CREATE INDEX IF NOT EXISTS idx_scoring_batch_shelf_matches_batch
            ON scoring_batch_shelf_matches(batch_id);
        CREATE TRIGGER IF NOT EXISTS scoring_batch_shelf_matches_immutable
        BEFORE UPDATE ON scoring_batch_shelf_matches
        BEGIN SELECT RAISE(ABORT,'scoring batch shelf matches are immutable'); END;

        CREATE TABLE IF NOT EXISTS recommendation_run_shelf_matches (
            key_kind TEXT NOT NULL CHECK(key_kind IN ('exact', 'prefix', 'candidate')),
            match_key TEXT NOT NULL,
            shelf_provider TEXT NOT NULL DEFAULT 'goodreads' CHECK(length(shelf_provider) > 0),
            run_id TEXT NOT NULL REFERENCES recommendation_run_evidence(run_id) ON DELETE CASCADE,
            PRIMARY KEY (key_kind, match_key, shelf_provider, run_id)
        ) WITHOUT ROWID;
        CREATE INDEX IF NOT EXISTS idx_recommendation_run_shelf_matches_run
            ON recommendation_run_shelf_matches(run_id);
        CREATE TRIGGER IF NOT EXISTS recommendation_run_shelf_matches_immutable
        BEFORE UPDATE ON recommendation_run_shelf_matches
        BEGIN SELECT RAISE(ABORT,'recommendation run shelf matches are immutable'); END;

        CREATE TABLE IF NOT EXISTS recommendation_exposure_shelf_matches (
            key_kind TEXT NOT NULL CHECK(key_kind IN ('exact', 'prefix', 'candidate')),
            match_key TEXT NOT NULL,
            shelf_provider TEXT NOT NULL DEFAULT 'goodreads' CHECK(length(shelf_provider) > 0),
            run_id TEXT NOT NULL,
            candidate_id INTEGER NOT NULL,
            PRIMARY KEY (key_kind, match_key, shelf_provider, run_id, candidate_id),
            FOREIGN KEY (run_id, candidate_id)
                REFERENCES recommendation_evidence_exposures(run_id, candidate_id)
                ON DELETE CASCADE
        ) WITHOUT ROWID;
        CREATE INDEX IF NOT EXISTS idx_recommendation_exposure_shelf_matches_exposure
            ON recommendation_exposure_shelf_matches(run_id, candidate_id);
        CREATE TRIGGER IF NOT EXISTS recommendation_exposure_shelf_matches_immutable
        BEFORE UPDATE ON recommendation_exposure_shelf_matches
        BEGIN SELECT RAISE(ABORT,'recommendation exposure shelf matches are immutable'); END;

        CREATE INDEX IF NOT EXISTS idx_scoring_batches_shelf_unindexed
            ON scoring_batches(capture_status, id)
            WHERE shelf_evidence_indexed = 0;
        CREATE INDEX IF NOT EXISTS idx_recommendation_run_evidence_shelf_unindexed
            ON recommendation_run_evidence(capture_status, run_id)
            WHERE shelf_evidence_indexed = 0;
        CREATE INDEX IF NOT EXISTS idx_recommendation_evidence_exposures_shelf_unindexed
            ON recommendation_evidence_exposures(run_id, candidate_id)
            WHERE shelf_evidence_indexed = 0;
        """,
    ),
    (
        LLM_RERANK_SETTINGS_MIGRATION_VERSION,
        """
        -- DYNAMIC_MIGRATE_LLM_RERANK_SETTINGS
        SELECT 1;
        """,
    ),
    (
        SCORING_BATCH_LINEAGE_MIGRATION_VERSION,
        f"""
        {SCORING_BATCH_LINEAGE_MIGRATION_MARKER}
        ALTER TABLE scoring_batches ADD COLUMN embedding_backend TEXT NOT NULL DEFAULT '';
        ALTER TABLE scoring_batches ADD COLUMN embedding_model TEXT NOT NULL DEFAULT '';
        """,
    ),
    (
        REVERSIBLE_OVERLAP_MIGRATION_VERSION,
        f"""
        {REVERSIBLE_OVERLAP_MIGRATION_MARKER}
        """,
    ),
    (
        OUTCOME_EVIDENCE_INDEX_MIGRATION_VERSION,
        """
        CREATE INDEX IF NOT EXISTS idx_recommendation_outcomes_event
            ON recommendation_outcomes(event_id);
        CREATE INDEX IF NOT EXISTS idx_recommendation_evidence_outcomes_event_key
            ON recommendation_evidence_outcomes(event_key, event_revision DESC, id DESC);
        CREATE INDEX IF NOT EXISTS idx_recommendation_evidence_outcomes_candidate
            ON recommendation_evidence_outcomes(candidate_id);
        CREATE INDEX IF NOT EXISTS idx_recommendation_evidence_exposures_candidate
            ON recommendation_evidence_exposures(candidate_id);
        """,
    ),
    (
        GOODREADS_RSS_STATE_REPAIR_MIGRATION_VERSION,
        f"""
        {GOODREADS_RSS_STATE_REPAIR_MIGRATION_MARKER}
        """,
    ),
    (
        EXPLANATION_READ_LINEAGE_INDEX_MIGRATION_VERSION,
        f"""
        {EXPLANATION_READ_LINEAGE_INDEX_MIGRATION_MARKER}
        CREATE TABLE IF NOT EXISTS recommendation_run_explanation_reads (
            id INTEGER PRIMARY KEY,
            run_id TEXT NOT NULL REFERENCES recommendation_run_evidence(run_id) ON DELETE CASCADE,
            read_id INTEGER CHECK(read_id IS NULL OR read_id > 0),
            normalized_title TEXT NOT NULL CHECK(length(normalized_title) > 0),
            polarity TEXT NOT NULL CHECK(polarity IN ('positive', 'negative')),
            negative_rating_label TEXT NOT NULL DEFAULT ''
        );
        CREATE UNIQUE INDEX IF NOT EXISTS idx_recommendation_run_explanation_reads_unique
            ON recommendation_run_explanation_reads(
                run_id, COALESCE(read_id, 0), normalized_title, polarity, negative_rating_label
            );
        CREATE INDEX IF NOT EXISTS idx_recommendation_run_explanation_reads_read_id
            ON recommendation_run_explanation_reads(read_id)
            WHERE read_id IS NOT NULL;
        CREATE INDEX IF NOT EXISTS idx_recommendation_run_explanation_reads_title
            ON recommendation_run_explanation_reads(
                normalized_title, polarity, negative_rating_label, run_id
            );
        CREATE INDEX IF NOT EXISTS idx_recommendation_run_explanation_reads_run
            ON recommendation_run_explanation_reads(run_id);
        CREATE TRIGGER IF NOT EXISTS recommendation_run_explanation_reads_immutable
        BEFORE UPDATE ON recommendation_run_explanation_reads
        BEGIN SELECT RAISE(ABORT,'recommendation run explanation reads are immutable'); END;
        CREATE TRIGGER IF NOT EXISTS recommendation_run_explanation_reads_budget_insert
        AFTER INSERT ON recommendation_run_explanation_reads
        BEGIN
            UPDATE recommendation_evidence_budget
            SET used_bytes=used_bytes+64+length(CAST(NEW.normalized_title AS BLOB))
                +length(CAST(NEW.polarity AS BLOB))
                +length(CAST(NEW.negative_rating_label AS BLOB))
            WHERE id=1;
        END;
        CREATE TRIGGER IF NOT EXISTS recommendation_run_explanation_reads_budget_delete
        AFTER DELETE ON recommendation_run_explanation_reads
        BEGIN
            UPDATE recommendation_evidence_budget
            SET used_bytes=MAX(0,used_bytes-64-length(CAST(OLD.normalized_title AS BLOB))
                -length(CAST(OLD.polarity AS BLOB))
                -length(CAST(OLD.negative_rating_label AS BLOB)))
            WHERE id=1;
        END;

        CREATE TABLE IF NOT EXISTS recommendation_exposure_explanation_reads (
            id INTEGER PRIMARY KEY,
            run_id TEXT NOT NULL,
            candidate_id INTEGER NOT NULL,
            read_id INTEGER CHECK(read_id IS NULL OR read_id > 0),
            normalized_title TEXT NOT NULL CHECK(length(normalized_title) > 0),
            polarity TEXT NOT NULL CHECK(polarity IN ('positive', 'negative')),
            negative_rating_label TEXT NOT NULL DEFAULT '',
            FOREIGN KEY (run_id, candidate_id)
                REFERENCES recommendation_evidence_exposures(run_id, candidate_id)
                ON DELETE CASCADE
        );
        CREATE UNIQUE INDEX IF NOT EXISTS idx_recommendation_exposure_explanation_reads_unique
            ON recommendation_exposure_explanation_reads(
                run_id, candidate_id, COALESCE(read_id, 0), normalized_title, polarity, negative_rating_label
            );
        CREATE INDEX IF NOT EXISTS idx_recommendation_exposure_explanation_reads_read_id
            ON recommendation_exposure_explanation_reads(read_id)
            WHERE read_id IS NOT NULL;
        CREATE INDEX IF NOT EXISTS idx_recommendation_exposure_explanation_reads_title
            ON recommendation_exposure_explanation_reads(
                normalized_title, polarity, negative_rating_label, run_id, candidate_id
            );
        CREATE INDEX IF NOT EXISTS idx_recommendation_exposure_explanation_reads_exposure
            ON recommendation_exposure_explanation_reads(run_id, candidate_id);
        CREATE TRIGGER IF NOT EXISTS recommendation_exposure_explanation_reads_immutable
        BEFORE UPDATE ON recommendation_exposure_explanation_reads
        BEGIN SELECT RAISE(ABORT,'recommendation exposure explanation reads are immutable'); END;
        CREATE TRIGGER IF NOT EXISTS recommendation_exposure_explanation_reads_budget_insert
        AFTER INSERT ON recommendation_exposure_explanation_reads
        BEGIN
            UPDATE recommendation_evidence_budget
            SET used_bytes=used_bytes+64+length(CAST(NEW.normalized_title AS BLOB))
                +length(CAST(NEW.polarity AS BLOB))
                +length(CAST(NEW.negative_rating_label AS BLOB))
            WHERE id=1;
        END;
        CREATE TRIGGER IF NOT EXISTS recommendation_exposure_explanation_reads_budget_delete
        AFTER DELETE ON recommendation_exposure_explanation_reads
        BEGIN
            UPDATE recommendation_evidence_budget
            SET used_bytes=MAX(0,used_bytes-64-length(CAST(OLD.normalized_title AS BLOB))
                -length(CAST(OLD.polarity AS BLOB))
                -length(CAST(OLD.negative_rating_label AS BLOB)))
            WHERE id=1;
        END;

        CREATE INDEX IF NOT EXISTS idx_recommendation_run_evidence_explanation_unindexed
            ON recommendation_run_evidence(capture_status, run_id)
            WHERE explanation_evidence_indexed = 0;
        CREATE INDEX IF NOT EXISTS idx_recommendation_evidence_exposures_explanation_unindexed
            ON recommendation_evidence_exposures(run_id, candidate_id)
            WHERE explanation_evidence_indexed = 0;
        """,
    ),
    (
        HARDCOVER_FABLE_SHELF_SOURCES_MIGRATION_VERSION,
        f"""
        {HARDCOVER_FABLE_SHELF_SOURCES_MIGRATION_MARKER}
        """,
    ),
    (
        LIBRARR_IMPORTS_METADATA_MIGRATION_VERSION,
        """
        ALTER TABLE librarr_imports ADD COLUMN media_type TEXT NOT NULL DEFAULT '';
        ALTER TABLE librarr_imports ADD COLUMN handoff_kind TEXT NOT NULL DEFAULT 'wishlist';
        ALTER TABLE librarr_imports ADD COLUMN result_identity TEXT NOT NULL DEFAULT '';
        ALTER TABLE librarr_imports ADD COLUMN result_title TEXT NOT NULL DEFAULT '';
        CREATE INDEX IF NOT EXISTS idx_librarr_imports_candidate_status
            ON librarr_imports(candidate_id, status, updated_at DESC);
        CREATE INDEX IF NOT EXISTS idx_librarr_imports_result_identity
            ON librarr_imports(result_identity, status);
        """,
    ),
    (
        READS_REVIEW_MIGRATION_VERSION,
        """
        ALTER TABLE reads ADD COLUMN review TEXT NOT NULL DEFAULT '';
        """,
    ),
    (
        CUSTOM_CSV_SHELF_SOURCE_MIGRATION_VERSION,
        f"""
        {CUSTOM_CSV_SHELF_SOURCE_MIGRATION_MARKER}
        """,
    ),
    (
        CANDIDATES_NOTE_MIGRATION_VERSION,
        """
        ALTER TABLE candidates ADD COLUMN note TEXT NOT NULL DEFAULT '';
        """,
    ),
    (
        PAGE_COUNT_MIGRATION_VERSION,
        """
        ALTER TABLE candidates ADD COLUMN page_count INTEGER;
        ALTER TABLE reads ADD COLUMN page_count INTEGER;
        """,
    ),
    (
        READS_EXCLUDE_FROM_RECOMMENDATIONS_MIGRATION_VERSION,
        """
        ALTER TABLE reads ADD COLUMN exclude_from_recommendations INTEGER NOT NULL DEFAULT 0;
        """,
    ),
    (
        PERSONAL_TAGS_MIGRATION_VERSION,
        """
        ALTER TABLE candidates ADD COLUMN tags TEXT NOT NULL DEFAULT '[]';
        ALTER TABLE reads ADD COLUMN tags TEXT NOT NULL DEFAULT '[]';
        """,
    ),
    (
        READ_COMPLETIONS_MIGRATION_VERSION,
        """
        CREATE TABLE IF NOT EXISTS read_completions (
            id INTEGER PRIMARY KEY,
            read_id INTEGER NOT NULL REFERENCES reads(id) ON DELETE CASCADE,
            read_at TEXT,
            rating REAL,
            review TEXT NOT NULL DEFAULT '',
            source TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS idx_read_completions_read_id_read_at
            ON read_completions(read_id, read_at DESC);
        INSERT INTO read_completions (read_id, read_at, rating, review, source, created_at)
        SELECT r.id, r.read_at, r.rating, COALESCE(r.review, ''), r.source, r.created_at
        FROM reads r
        WHERE NOT EXISTS (
            SELECT 1 FROM read_completions rc WHERE rc.read_id = r.id
        );
        """,
    ),
    (
        SHORTLIST_POSITION_MIGRATION_VERSION,
        """
        ALTER TABLE candidates ADD COLUMN shortlist_position INTEGER;
        CREATE INDEX IF NOT EXISTS idx_candidates_shortlist_position
            ON candidates(shortlist_position)
            WHERE status IN ('saved', 'imported');
        """,
    ),
    (
        FEEDBACK_PREVIOUS_SHORTLIST_POSITION_MIGRATION_VERSION,
        """
        ALTER TABLE feedback ADD COLUMN previous_shortlist_position INTEGER;
        """,
    ),
    (
        OWNED_FORMAT_MIGRATION_VERSION,
        """
        ALTER TABLE reads ADD COLUMN owned INTEGER NOT NULL DEFAULT 0;
        ALTER TABLE reads ADD COLUMN book_format TEXT;
        ALTER TABLE candidates ADD COLUMN owned INTEGER NOT NULL DEFAULT 0;
        ALTER TABLE candidates ADD COLUMN book_format TEXT;
        """,
    ),
    (
        BOOK_QUOTES_MIGRATION_VERSION,
        """
        CREATE TABLE IF NOT EXISTS book_quotes (
            id INTEGER PRIMARY KEY,
            read_id INTEGER NOT NULL REFERENCES reads(id) ON DELETE CASCADE,
            quote_text TEXT NOT NULL,
            location_type TEXT CHECK (location_type IS NULL OR location_type IN ('page', 'chapter', 'percent')),
            location_value TEXT,
            note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS idx_book_quotes_read_id_created_at
            ON book_quotes(read_id, created_at DESC);
        """,
    ),
    (
        DNF_REASON_MIGRATION_VERSION,
        """
        ALTER TABLE candidates ADD COLUMN dnf_reason TEXT;
        ALTER TABLE candidates ADD COLUMN affects_taste INTEGER;
        ALTER TABLE feedback ADD COLUMN dnf_reason TEXT;
        ALTER TABLE feedback ADD COLUMN affects_taste INTEGER;
        """,
    ),
    (
        READING_CHALLENGES_MIGRATION_VERSION,
        """
        CREATE TABLE IF NOT EXISTS reading_challenges (
            id INTEGER PRIMARY KEY,
            title TEXT NOT NULL,
            year TEXT,
            description TEXT NOT NULL DEFAULT '',
            archived INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS reading_challenge_prompts (
            id INTEGER PRIMARY KEY,
            challenge_id INTEGER NOT NULL REFERENCES reading_challenges(id) ON DELETE CASCADE,
            title TEXT NOT NULL,
            position INTEGER NOT NULL DEFAULT 0,
            candidate_id INTEGER REFERENCES candidates(id) ON DELETE SET NULL,
            read_id INTEGER REFERENCES reads(id) ON DELETE SET NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS idx_reading_challenge_prompts_challenge_pos
            ON reading_challenge_prompts(challenge_id, position, id);
        CREATE INDEX IF NOT EXISTS idx_reading_challenge_prompts_candidate
            ON reading_challenge_prompts(candidate_id);
        CREATE INDEX IF NOT EXISTS idx_reading_challenge_prompts_read
            ON reading_challenge_prompts(read_id);
        """,
    ),
    (
        CUSTOM_LISTS_MIGRATION_VERSION,
        """
        CREATE TABLE IF NOT EXISTS custom_lists (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL COLLATE NOCASE UNIQUE,
            description TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS custom_list_items (
            id INTEGER PRIMARY KEY,
            list_id INTEGER NOT NULL REFERENCES custom_lists(id) ON DELETE CASCADE,
            candidate_id INTEGER REFERENCES candidates(id) ON DELETE CASCADE,
            read_id INTEGER REFERENCES reads(id) ON DELETE CASCADE,
            position INTEGER NOT NULL CHECK(position >= 1),
            note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CHECK(
                (candidate_id IS NOT NULL AND read_id IS NULL)
                OR (candidate_id IS NULL AND read_id IS NOT NULL)
            )
        );
        CREATE UNIQUE INDEX IF NOT EXISTS idx_custom_list_items_list_candidate
            ON custom_list_items(list_id, candidate_id)
            WHERE candidate_id IS NOT NULL;
        CREATE UNIQUE INDEX IF NOT EXISTS idx_custom_list_items_list_read
            ON custom_list_items(list_id, read_id)
            WHERE read_id IS NOT NULL;
        CREATE INDEX IF NOT EXISTS idx_custom_list_items_list_position
            ON custom_list_items(list_id, position ASC, id ASC);
        CREATE INDEX IF NOT EXISTS idx_custom_list_items_candidate_id
            ON custom_list_items(candidate_id)
            WHERE candidate_id IS NOT NULL;
        CREATE INDEX IF NOT EXISTS idx_custom_list_items_read_id
            ON custom_list_items(read_id)
            WHERE read_id IS NOT NULL;
        """,
    ),
    (
        BOOK_LOANS_MIGRATION_VERSION,
        """
        CREATE TABLE IF NOT EXISTS book_loans (
            id INTEGER PRIMARY KEY,
            candidate_id INTEGER REFERENCES candidates(id) ON DELETE SET NULL,
            read_id INTEGER REFERENCES reads(id) ON DELETE SET NULL,
            direction TEXT NOT NULL CHECK(direction IN ('lent', 'borrowed')),
            counterparty TEXT NOT NULL,
            loaned_at TEXT NOT NULL,
            due_at TEXT,
            returned_at TEXT,
            note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS idx_book_loans_candidate_id
            ON book_loans(candidate_id);
        CREATE INDEX IF NOT EXISTS idx_book_loans_read_id
            ON book_loans(read_id);
        CREATE INDEX IF NOT EXISTS idx_book_loans_returned_at
            ON book_loans(returned_at);
        CREATE UNIQUE INDEX IF NOT EXISTS idx_book_loans_active_candidate
            ON book_loans(candidate_id)
            WHERE returned_at IS NULL AND candidate_id IS NOT NULL;
        CREATE UNIQUE INDEX IF NOT EXISTS idx_book_loans_active_read
            ON book_loans(read_id)
            WHERE returned_at IS NULL AND read_id IS NOT NULL;
        """,
    ),
    (
        CONTENT_WARNINGS_MIGRATION_VERSION,
        """
        ALTER TABLE candidates ADD COLUMN content_warnings TEXT;
        ALTER TABLE reads ADD COLUMN content_warnings TEXT;
        """,
    ),
    (
        NARRATOR_TRANSLATOR_MIGRATION_VERSION,
        """
        ALTER TABLE reads ADD COLUMN narrator TEXT;
        ALTER TABLE reads ADD COLUMN translator TEXT;
        ALTER TABLE candidates ADD COLUMN narrator TEXT;
        ALTER TABLE candidates ADD COLUMN translator TEXT;
        """,
    ),
    (
        SHELF_ACQUISITION_MIGRATION_VERSION,
        """
        ALTER TABLE reads ADD COLUMN shelf_location TEXT;
        ALTER TABLE reads ADD COLUMN acquisition_source TEXT;
        ALTER TABLE reads ADD COLUMN acquired_at TEXT;
        ALTER TABLE reads ADD COLUMN purchase_price TEXT;
        ALTER TABLE candidates ADD COLUMN shelf_location TEXT;
        ALTER TABLE candidates ADD COLUMN acquisition_source TEXT;
        ALTER TABLE candidates ADD COLUMN acquired_at TEXT;
        ALTER TABLE candidates ADD COLUMN purchase_price TEXT;
        """,
    ),
    (
        AUDIO_MINUTES_MIGRATION_VERSION,
        """
        ALTER TABLE reads ADD COLUMN audio_minutes INTEGER;
        ALTER TABLE candidates ADD COLUMN audio_minutes INTEGER;
        """,
    ),
    (
        RECOMMENDED_BY_MIGRATION_VERSION,
        # Preview branches used version 66 for different fields. The migration
        # runner tolerates duplicate ADD COLUMN statements on standard upgrades.
        """
        ALTER TABLE reads ADD COLUMN audio_minutes INTEGER;
        ALTER TABLE candidates ADD COLUMN audio_minutes INTEGER;
        ALTER TABLE reads ADD COLUMN recommended_by TEXT;
        ALTER TABLE candidates ADD COLUMN recommended_by TEXT;
        """,
    ),
    (
        MOOD_PACE_MIGRATION_VERSION,
        """
        ALTER TABLE reads ADD COLUMN pace TEXT;
        ALTER TABLE reads ADD COLUMN moods TEXT;
        ALTER TABLE candidates ADD COLUMN pace TEXT;
        ALTER TABLE candidates ADD COLUMN moods TEXT;
        """,
    ),
    (
        BOOK_QUOTES_RESURFACE_MIGRATION_VERSION,
        """
        ALTER TABLE book_quotes ADD COLUMN last_surfaced_at TEXT;
        CREATE INDEX IF NOT EXISTS idx_book_quotes_resurface
            ON book_quotes(last_surfaced_at IS NOT NULL, last_surfaced_at ASC, id ASC);
        """,
    ),
    (
        PREDICTED_RATINGS_MIGRATION_VERSION,
        """
        CREATE TABLE IF NOT EXISTS predicted_ratings (
            candidate_id INTEGER PRIMARY KEY REFERENCES candidates(id) ON DELETE CASCADE,
            predicted_rating REAL,
            save_chance REAL,
            model TEXT NOT NULL,
            history_size INTEGER NOT NULL,
            scored_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        """,
    ),
    (
        FEEDBACK_CLEARED_CHALLENGE_PROMPT_IDS_MIGRATION_VERSION,
        """
        ALTER TABLE feedback ADD COLUMN cleared_challenge_prompt_ids TEXT;
        """,
    ),
    (
        REVIEW_DIMENSIONS_MIGRATION_VERSION,
        """
        ALTER TABLE reads ADD COLUMN review_dimensions TEXT;
        """,
    ),
    (
        RESCORE_PREDICTIONS_MIGRATION_VERSION,
        # Predictions now use genres and descriptions. A size this far off marks the
        # older ones as due while ranking keeps using them until they are replaced.
        "UPDATE predicted_ratings SET history_size=-1000;",
    ),
    (
        BOOK_RELATIONSHIPS_MIGRATION_VERSION,
        """
        CREATE TABLE IF NOT EXISTS book_relationships (
            id INTEGER PRIMARY KEY,
            source_candidate_id INTEGER REFERENCES candidates(id) ON DELETE CASCADE,
            source_read_id INTEGER REFERENCES reads(id) ON DELETE CASCADE,
            target_candidate_id INTEGER REFERENCES candidates(id) ON DELETE CASCADE,
            target_read_id INTEGER REFERENCES reads(id) ON DELETE CASCADE,
            relationship_type TEXT NOT NULL CHECK(
                relationship_type IN (
                    'contains',
                    'companion',
                    'prequel',
                    'retelling',
                    'adaptation',
                    'references'
                )
            ),
            note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CHECK(
                (source_candidate_id IS NOT NULL AND source_read_id IS NULL)
                OR (source_candidate_id IS NULL AND source_read_id IS NOT NULL)
            ),
            CHECK(
                (target_candidate_id IS NOT NULL AND target_read_id IS NULL)
                OR (target_candidate_id IS NULL AND target_read_id IS NOT NULL)
            ),
            CHECK(
                NOT (
                    source_candidate_id IS NOT NULL
                    AND target_candidate_id IS NOT NULL
                    AND source_candidate_id = target_candidate_id
                )
            ),
            CHECK(
                NOT (
                    source_read_id IS NOT NULL
                    AND target_read_id IS NOT NULL
                    AND source_read_id = target_read_id
                )
            )
        );
        CREATE UNIQUE INDEX IF NOT EXISTS idx_book_relationships_unique_cand_cand
            ON book_relationships(source_candidate_id, target_candidate_id, relationship_type)
            WHERE source_candidate_id IS NOT NULL AND target_candidate_id IS NOT NULL;
        CREATE UNIQUE INDEX IF NOT EXISTS idx_book_relationships_unique_cand_read
            ON book_relationships(source_candidate_id, target_read_id, relationship_type)
            WHERE source_candidate_id IS NOT NULL AND target_read_id IS NOT NULL;
        CREATE UNIQUE INDEX IF NOT EXISTS idx_book_relationships_unique_read_cand
            ON book_relationships(source_read_id, target_candidate_id, relationship_type)
            WHERE source_read_id IS NOT NULL AND target_candidate_id IS NOT NULL;
        CREATE UNIQUE INDEX IF NOT EXISTS idx_book_relationships_unique_read_read
            ON book_relationships(source_read_id, target_read_id, relationship_type)
            WHERE source_read_id IS NOT NULL AND target_read_id IS NOT NULL;
        CREATE INDEX IF NOT EXISTS idx_book_relationships_source_candidate
            ON book_relationships(source_candidate_id)
            WHERE source_candidate_id IS NOT NULL;
        CREATE INDEX IF NOT EXISTS idx_book_relationships_source_read
            ON book_relationships(source_read_id)
            WHERE source_read_id IS NOT NULL;
        CREATE INDEX IF NOT EXISTS idx_book_relationships_target_candidate
            ON book_relationships(target_candidate_id)
            WHERE target_candidate_id IS NOT NULL;
        CREATE INDEX IF NOT EXISTS idx_book_relationships_target_read
            ON book_relationships(target_read_id)
            WHERE target_read_id IS NOT NULL;
        """,
    ),
    (
        BOOK_HOLDS_MIGRATION_VERSION,
        """
        CREATE TABLE book_loans_v75 (
            id INTEGER PRIMARY KEY,
            candidate_id INTEGER REFERENCES candidates(id) ON DELETE SET NULL,
            read_id INTEGER REFERENCES reads(id) ON DELETE SET NULL,
            direction TEXT NOT NULL CHECK(direction IN ('lent', 'borrowed', 'hold')),
            counterparty TEXT NOT NULL,
            loaned_at TEXT NOT NULL,
            due_at TEXT,
            returned_at TEXT,
            note TEXT NOT NULL DEFAULT '',
            hold_status TEXT CHECK(hold_status IS NULL OR hold_status IN ('waiting', 'ready', 'suspended')),
            queue_position INTEGER,
            estimated_wait_days INTEGER,
            pickup_expires_at TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        INSERT INTO book_loans_v75 (
            id, candidate_id, read_id, direction, counterparty,
            loaned_at, due_at, returned_at, note, created_at, updated_at
        )
        SELECT
            id, candidate_id, read_id, direction, counterparty,
            loaned_at, due_at, returned_at, note, created_at, updated_at
        FROM book_loans;
        DROP TABLE book_loans;
        ALTER TABLE book_loans_v75 RENAME TO book_loans;
        CREATE INDEX IF NOT EXISTS idx_book_loans_candidate_id
            ON book_loans(candidate_id);
        CREATE INDEX IF NOT EXISTS idx_book_loans_read_id
            ON book_loans(read_id);
        CREATE INDEX IF NOT EXISTS idx_book_loans_returned_at
            ON book_loans(returned_at);
        CREATE UNIQUE INDEX IF NOT EXISTS idx_book_loans_active_candidate
            ON book_loans(candidate_id)
            WHERE returned_at IS NULL AND candidate_id IS NOT NULL;
        CREATE UNIQUE INDEX IF NOT EXISTS idx_book_loans_active_read
            ON book_loans(read_id)
            WHERE returned_at IS NULL AND read_id IS NOT NULL;
        """,
    ),
    (
        SHELF_INVENTORY_MIGRATION_VERSION,
        """
        ALTER TABLE reads ADD COLUMN copy_condition TEXT;
        ALTER TABLE reads ADD COLUMN inventory_status TEXT;
        ALTER TABLE reads ADD COLUMN last_verified_at TEXT;
        ALTER TABLE candidates ADD COLUMN copy_condition TEXT;
        ALTER TABLE candidates ADD COLUMN inventory_status TEXT;
        ALTER TABLE candidates ADD COLUMN last_verified_at TEXT;
        """,
    ),
    (
        BOOK_AWARDS_MIGRATION_VERSION,
        """
        CREATE TABLE IF NOT EXISTS book_awards (
            id INTEGER PRIMARY KEY,
            candidate_id INTEGER REFERENCES candidates(id) ON DELETE SET NULL,
            read_id INTEGER REFERENCES reads(id) ON DELETE SET NULL,
            award_name TEXT NOT NULL,
            award_year INTEGER,
            honor_level TEXT NOT NULL CHECK(
                honor_level IN ('winner', 'shortlist', 'finalist', 'longlist', 'nominee', 'honor')
            ),
            category TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS idx_book_awards_candidate_id
            ON book_awards(candidate_id);
        CREATE INDEX IF NOT EXISTS idx_book_awards_read_id
            ON book_awards(read_id);
        CREATE INDEX IF NOT EXISTS idx_book_awards_name_honor
            ON book_awards(award_name COLLATE NOCASE, honor_level);
        -- Deleting the parent sets its foreign key to NULL; drop unowned rows.
        CREATE TRIGGER IF NOT EXISTS trg_book_awards_drop_orphans
        AFTER UPDATE OF candidate_id, read_id ON book_awards
        WHEN NEW.candidate_id IS NULL AND NEW.read_id IS NULL
        BEGIN
            DELETE FROM book_awards WHERE id = NEW.id;
        END;
        """,
    ),
    (
        LANGUAGE_COUNTRY_MIGRATION_VERSION,
        """
        ALTER TABLE reads ADD COLUMN original_language TEXT;
        ALTER TABLE reads ADD COLUMN country TEXT;
        ALTER TABLE candidates ADD COLUMN original_language TEXT;
        ALTER TABLE candidates ADD COLUMN country TEXT;
        """,
    ),
    (
        QUOTE_TAGS_AND_ENTITY_NOTES_MIGRATION_VERSION,
        """
        ALTER TABLE book_quotes ADD COLUMN tags TEXT NOT NULL DEFAULT '[]';
        CREATE TABLE IF NOT EXISTS entity_notes (
            id INTEGER PRIMARY KEY,
            entity_type TEXT NOT NULL CHECK (entity_type IN ('author', 'series')),
            entity_key TEXT NOT NULL,
            display_name TEXT NOT NULL DEFAULT '',
            note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(entity_type, entity_key)
        );
        CREATE INDEX IF NOT EXISTS idx_entity_notes_type_key
            ON entity_notes(entity_type, entity_key);
        """,
    ),
    (
        BOOK_COPIES_MIGRATION_VERSION,
        """
        CREATE TABLE IF NOT EXISTS book_copies (
            id INTEGER PRIMARY KEY,
            candidate_id INTEGER REFERENCES candidates(id) ON DELETE SET NULL,
            read_id INTEGER REFERENCES reads(id) ON DELETE SET NULL,
            is_primary INTEGER NOT NULL DEFAULT 0 CHECK(is_primary IN (0, 1)),
            book_format TEXT CHECK(book_format IS NULL OR book_format IN ('print', 'ebook', 'audiobook')),
            isbn TEXT,
            shelf_location TEXT,
            acquisition_source TEXT,
            acquired_at TEXT,
            purchase_price TEXT,
            copy_condition TEXT CHECK(copy_condition IS NULL OR copy_condition IN ('fine', 'good', 'fair', 'worn', 'damaged')),
            inventory_status TEXT CHECK(inventory_status IS NULL OR inventory_status IN ('present', 'missing')),
            last_verified_at TEXT,
            note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS idx_book_copies_candidate_id
            ON book_copies(candidate_id);
        CREATE INDEX IF NOT EXISTS idx_book_copies_read_id
            ON book_copies(read_id);
        CREATE UNIQUE INDEX IF NOT EXISTS idx_book_copies_primary_candidate
            ON book_copies(candidate_id)
            WHERE is_primary = 1 AND candidate_id IS NOT NULL;
        CREATE UNIQUE INDEX IF NOT EXISTS idx_book_copies_primary_read
            ON book_copies(read_id)
            WHERE is_primary = 1 AND read_id IS NOT NULL;
        -- Deleting the parent sets its foreign key to NULL; drop unowned rows.
        CREATE TRIGGER IF NOT EXISTS trg_book_copies_drop_orphans
        AFTER UPDATE OF candidate_id, read_id ON book_copies
        WHEN NEW.candidate_id IS NULL AND NEW.read_id IS NULL
        BEGIN
            DELETE FROM book_copies WHERE id = NEW.id;
        END;
        """,
    ),
    (
        SETTING_FACETS_MIGRATION_VERSION,
        """
        ALTER TABLE read_metadata ADD COLUMN setting_places TEXT NOT NULL DEFAULT '[]'
            CHECK(json_valid(setting_places));
        ALTER TABLE read_metadata ADD COLUMN setting_periods TEXT NOT NULL DEFAULT '[]'
            CHECK(json_valid(setting_periods));
        ALTER TABLE candidate_quality ADD COLUMN setting_places TEXT NOT NULL DEFAULT '[]'
            CHECK(json_valid(setting_places));
        ALTER TABLE candidate_quality ADD COLUMN setting_periods TEXT NOT NULL DEFAULT '[]'
            CHECK(json_valid(setting_periods));
        """,
    ),
    (
        SOURCE_FETCH_STATE_MIGRATION_VERSION,
        """
        CREATE TABLE IF NOT EXISTS source_fetch_state (
            source_id INTEGER PRIMARY KEY REFERENCES sources(id) ON DELETE CASCADE,
            state TEXT NOT NULL CHECK(json_valid(state))
        );
        """,
    ),
    (
        SCORING_ARCHIVE_MIGRATION_VERSION,
        """
        -- Old scoring batches compressed in groups; see scoring_archive.py.
        CREATE TABLE IF NOT EXISTS scoring_batch_archives (
            id INTEGER PRIMARY KEY,
            compressed BLOB NOT NULL,
            newest_captured_at TEXT NOT NULL,
            stored_bytes INTEGER NOT NULL CHECK(stored_bytes >= 0)
        );
        CREATE TABLE IF NOT EXISTS scoring_batch_archived (
            batch_id TEXT PRIMARY KEY,
            archive_id INTEGER NOT NULL REFERENCES scoring_batch_archives(id) ON DELETE CASCADE,
            position INTEGER NOT NULL,
            schema_version INTEGER NOT NULL,
            capture_status TEXT NOT NULL,
            reason TEXT NOT NULL,
            captured_at TEXT NOT NULL,
            payload_encoding TEXT NOT NULL,
            payload_sha256 TEXT NOT NULL,
            payload_bytes INTEGER NOT NULL,
            read_count INTEGER NOT NULL,
            candidate_count INTEGER NOT NULL,
            vector_count INTEGER NOT NULL,
            embedding_backend TEXT NOT NULL,
            embedding_model TEXT NOT NULL,
            shelf_evidence_indexed INTEGER NOT NULL,
            segment_offset INTEGER NOT NULL,
            segment_bytes INTEGER NOT NULL,
            segment_sha256 TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_scoring_batch_archived_archive
            ON scoring_batch_archived(archive_id);
        -- mask has one bit per member position that links the entity.
        CREATE TABLE IF NOT EXISTS scoring_batch_archive_keys (
            kind TEXT NOT NULL CHECK(kind IN ('read','candidate')),
            entity_id INTEGER NOT NULL,
            archive_id INTEGER NOT NULL REFERENCES scoring_batch_archives(id) ON DELETE CASCADE,
            mask INTEGER NOT NULL,
            PRIMARY KEY(kind,entity_id,archive_id)
        ) WITHOUT ROWID;
        CREATE INDEX IF NOT EXISTS idx_scoring_batch_archive_keys_archive
            ON scoring_batch_archive_keys(archive_id);
        CREATE TABLE IF NOT EXISTS scoring_batch_archive_vectors (
            archive_id INTEGER NOT NULL REFERENCES scoring_batch_archives(id) ON DELETE CASCADE,
            artifact_hash TEXT NOT NULL REFERENCES recommendation_evidence_vectors(artifact_hash) ON DELETE RESTRICT,
            PRIMARY KEY(archive_id,artifact_hash)
        ) WITHOUT ROWID;
        CREATE INDEX IF NOT EXISTS idx_scoring_batch_archive_vectors_artifact
            ON scoring_batch_archive_vectors(artifact_hash);
        CREATE TABLE IF NOT EXISTS scoring_batch_archive_shelf_matches (
            key_kind TEXT NOT NULL,
            match_key TEXT NOT NULL,
            shelf_provider TEXT NOT NULL,
            candidate_id INTEGER NOT NULL,
            archive_id INTEGER NOT NULL REFERENCES scoring_batch_archives(id) ON DELETE CASCADE,
            mask INTEGER NOT NULL,
            PRIMARY KEY(key_kind,match_key,shelf_provider,candidate_id,archive_id)
        ) WITHOUT ROWID;
        CREATE INDEX IF NOT EXISTS idx_scoring_batch_archive_shelf_matches_archive
            ON scoring_batch_archive_shelf_matches(archive_id);
        CREATE TRIGGER IF NOT EXISTS scoring_batch_archive_budget_insert
        AFTER INSERT ON scoring_batch_archives
        BEGIN
            UPDATE recommendation_evidence_budget
            SET used_bytes=used_bytes+NEW.stored_bytes WHERE id=1;
        END;
        CREATE TRIGGER IF NOT EXISTS scoring_batch_archive_budget_delete
        AFTER DELETE ON scoring_batch_archives
        BEGIN
            UPDATE recommendation_evidence_budget
            SET used_bytes=MAX(0,used_bytes-OLD.stored_bytes) WHERE id=1;
        END;
        """,
    ),
    (
        READING_CHALLENGES_BINGO_MIGRATION_VERSION,
        """
        ALTER TABLE reading_challenges ADD COLUMN layout_mode TEXT NOT NULL DEFAULT 'list'
            CHECK(layout_mode IN ('list', 'bingo'));
        ALTER TABLE reading_challenges ADD COLUMN grid_size INTEGER
            CHECK(grid_size IS NULL OR grid_size IN (3, 4, 5));
        ALTER TABLE reading_challenges ADD COLUMN free_center INTEGER NOT NULL DEFAULT 0
            CHECK(free_center IN (0, 1));
        ALTER TABLE reading_challenge_prompts ADD COLUMN is_free_space INTEGER NOT NULL DEFAULT 0
            CHECK(is_free_space IN (0, 1));
        """,
    ),
    (
        CUSTOM_COVER_URL_MIGRATION_VERSION,
        """
        ALTER TABLE reads ADD COLUMN custom_cover_url TEXT;
        """,
    ),
    (
        STRANDED_BOOK_COPIES_BACKFILL_MIGRATION_VERSION,
        STRANDED_BOOK_COPIES_BACKFILL_MIGRATION_MARKER,
    ),
    (
        BOOK_COMPONENTS_MIGRATION_VERSION,
        """
        CREATE TABLE IF NOT EXISTS book_components (
            id INTEGER PRIMARY KEY,
            candidate_id INTEGER REFERENCES candidates(id) ON DELETE SET NULL,
            read_id INTEGER REFERENCES reads(id) ON DELETE SET NULL,
            position INTEGER NOT NULL DEFAULT 1 CHECK(position >= 1),
            title TEXT NOT NULL,
            component_type TEXT CHECK(
                component_type IS NULL
                OR component_type IN ('story', 'novella', 'essay', 'poem', 'other')
            ),
            is_read INTEGER NOT NULL DEFAULT 0 CHECK(is_read IN (0, 1)),
            completed_at TEXT,
            rating REAL CHECK(
                rating IS NULL OR (rating >= 0.25 AND rating <= 5.0)
            ),
            note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS idx_book_components_candidate_id
            ON book_components(candidate_id, position, id);
        CREATE INDEX IF NOT EXISTS idx_book_components_read_id
            ON book_components(read_id, position, id);
        -- Deleting the parent sets its foreign key to NULL; drop unowned rows.
        CREATE TRIGGER IF NOT EXISTS trg_book_components_drop_orphans
        AFTER UPDATE OF candidate_id, read_id ON book_components
        WHEN NEW.candidate_id IS NULL AND NEW.read_id IS NULL
        BEGIN
            DELETE FROM book_components WHERE id = NEW.id;
        END;
        """,
    ),
    (
        PREDICTION_IDENTITY_MIGRATION_VERSION,
        """
        -- A catalog correction can replace the author without changing the row id.
        -- Keep paid predictions through routine metadata and display-case edits.
        CREATE TRIGGER IF NOT EXISTS predicted_ratings_clear_on_identity_change
        AFTER UPDATE OF title,author ON candidates
        WHEN trim(OLD.title) != trim(NEW.title) COLLATE NOCASE
          OR trim(OLD.author) != trim(NEW.author) COLLATE NOCASE
        BEGIN
            DELETE FROM predicted_ratings WHERE candidate_id=OLD.id;
        END;
        """,
    ),
    (
        CATALOG_RATING_MIGRATION_VERSION,
        """
        ALTER TABLE candidate_quality ADD COLUMN catalog_rating TEXT
            CHECK(catalog_rating IS NULL OR json_valid(catalog_rating));
        """,
    ),
    (
        COPY_DISPOSITION_REPLACEMENT_VALUE_MIGRATION_VERSION,
        """
        ALTER TABLE book_copies ADD COLUMN replacement_value TEXT;
        ALTER TABLE book_copies ADD COLUMN disposition_status TEXT
            CHECK(disposition_status IS NULL OR disposition_status IN ('sold', 'donated', 'gifted', 'lost', 'discarded'));
        ALTER TABLE book_copies ADD COLUMN deaccessioned_at TEXT;
        ALTER TABLE book_copies ADD COLUMN disposal_proceeds TEXT;
        ALTER TABLE reads ADD COLUMN replacement_value TEXT;
        ALTER TABLE reads ADD COLUMN disposition_status TEXT
            CHECK(disposition_status IS NULL OR disposition_status IN ('sold', 'donated', 'gifted', 'lost', 'discarded'));
        ALTER TABLE reads ADD COLUMN deaccessioned_at TEXT;
        ALTER TABLE reads ADD COLUMN disposal_proceeds TEXT;
        ALTER TABLE candidates ADD COLUMN replacement_value TEXT;
        ALTER TABLE candidates ADD COLUMN disposition_status TEXT
            CHECK(disposition_status IS NULL OR disposition_status IN ('sold', 'donated', 'gifted', 'lost', 'discarded'));
        ALTER TABLE candidates ADD COLUMN deaccessioned_at TEXT;
        ALTER TABLE candidates ADD COLUMN disposal_proceeds TEXT;
        """,
    ),
    (
        COPY_CALL_NUMBERS_MIGRATION_VERSION,
        """
        ALTER TABLE read_metadata ADD COLUMN ddc TEXT;
        ALTER TABLE read_metadata ADD COLUMN lcc TEXT;
        ALTER TABLE candidate_quality ADD COLUMN ddc TEXT;
        ALTER TABLE candidate_quality ADD COLUMN lcc TEXT;
        ALTER TABLE book_copies ADD COLUMN ddc TEXT;
        ALTER TABLE book_copies ADD COLUMN lcc TEXT;
        ALTER TABLE book_copies ADD COLUMN call_number TEXT;
        """,
    ),
    (
        BOOK_QUOTES_SPACED_REPETITION_MIGRATION_VERSION,
        """
        ALTER TABLE book_quotes ADD COLUMN review_state TEXT NOT NULL DEFAULT 'active'
            CHECK (review_state IN ('active', 'mastered', 'archived'));
        ALTER TABLE book_quotes ADD COLUMN review_interval_days INTEGER NOT NULL DEFAULT 0
            CHECK (review_interval_days >= 0);
        ALTER TABLE book_quotes ADD COLUMN review_count INTEGER NOT NULL DEFAULT 0
            CHECK (review_count >= 0);
        ALTER TABLE book_quotes ADD COLUMN next_review_at TEXT;
        ALTER TABLE book_quotes ADD COLUMN last_reviewed_at TEXT;
        CREATE INDEX IF NOT EXISTS idx_book_quotes_review_schedule
            ON book_quotes(
                review_state,
                next_review_at ASC,
                last_surfaced_at IS NOT NULL,
                last_surfaced_at ASC,
                id ASC
            );
        """,
    ),
    (
        DEFERRAL_DATES_MIGRATION_VERSION,
        """
        ALTER TABLE candidates ADD COLUMN defer_until TEXT;
        ALTER TABLE candidates ADD COLUMN defer_reason TEXT;
        ALTER TABLE candidates ADD COLUMN defer_return_status TEXT;
        ALTER TABLE feedback ADD COLUMN defer_until TEXT;
        ALTER TABLE feedback ADD COLUMN defer_reason TEXT;
        ALTER TABLE feedback ADD COLUMN defer_return_status TEXT;
        ALTER TABLE feedback ADD COLUMN previous_defer_until TEXT;
        ALTER TABLE feedback ADD COLUMN previous_defer_reason TEXT;
        ALTER TABLE feedback ADD COLUMN previous_defer_return_status TEXT;
        CREATE INDEX IF NOT EXISTS idx_candidates_defer_until
            ON candidates(defer_until)
            WHERE defer_until IS NOT NULL;
        CREATE TABLE IF NOT EXISTS held_series (
            series_key TEXT PRIMARY KEY,
            display_name TEXT NOT NULL,
            author_keys TEXT NOT NULL DEFAULT '[]',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        """,
    ),
    (
        CALIBRE_DB_EPUB_SHELF_SOURCES_MIGRATION_VERSION,
        CALIBRE_DB_EPUB_SHELF_SOURCES_MIGRATION_MARKER,
    ),
    (
        # "Maybe later" without a return date is gone; those books now come back in three months.
        DATED_SNOOZE_MIGRATION_VERSION,
        """
        UPDATE candidates
        SET defer_until=date('now', '+3 months'), defer_reason='date', defer_return_status='recommended'
        WHERE status='maybe_later' AND defer_until IS NULL;
        UPDATE feedback
        SET previous_defer_until=date('now', '+3 months'), previous_defer_reason='date',
            previous_defer_return_status='recommended'
        WHERE previous_status='maybe_later' AND previous_defer_until IS NULL;
        """,
    ),
    (
        LLM_PAIRWISE_CACHE_MIGRATION_VERSION,
        """
        CREATE TABLE IF NOT EXISTS llm_pairwise_cache (
            cache_key TEXT PRIMARY KEY NOT NULL CHECK(
                length(cache_key)=64 AND cache_key NOT GLOB '*[^0-9a-f]*'
            ),
            restore_epoch INTEGER NOT NULL CHECK(restore_epoch >= 0),
            created_at REAL NOT NULL,
            expires_at REAL NOT NULL CHECK(expires_at > created_at),
            payload_json TEXT NOT NULL CHECK(
                length(payload_json) <= 2048 AND json_valid(payload_json)
            )
        );
        CREATE INDEX IF NOT EXISTS idx_llm_pairwise_cache_expiry
            ON llm_pairwise_cache(expires_at, created_at);
        -- Older binaries still reset history by changing restore_epoch and
        -- erase legacy profiles by deleting settings. Keep this cache subject
        -- to those operations even while running a downgraded binary.
        CREATE TABLE IF NOT EXISTS llm_pairwise_cache_generation (
            id INTEGER PRIMARY KEY CHECK(id=1),
            generation INTEGER NOT NULL CHECK(generation>=0)
        );
        INSERT OR IGNORE INTO llm_pairwise_cache_generation VALUES(1, 0);
        CREATE TRIGGER IF NOT EXISTS llm_pairwise_settings_insert
        AFTER INSERT ON settings
        WHEN NEW.key IN ('restore_epoch', 'llm_rerank_enabled', 'llm_rerank_mode',
            'llm_rerank_provider', 'llm_rerank_api_url', 'llm_rerank_api_key', 'llm_rerank_model')
        BEGIN
            DELETE FROM llm_pairwise_cache;
            UPDATE llm_pairwise_cache_generation SET generation=generation+1 WHERE id=1;
        END;
        CREATE TRIGGER IF NOT EXISTS llm_pairwise_settings_update
        AFTER UPDATE ON settings
        WHEN OLD.key IN ('restore_epoch', 'llm_rerank_enabled', 'llm_rerank_mode',
            'llm_rerank_provider', 'llm_rerank_api_url', 'llm_rerank_api_key', 'llm_rerank_model')
          AND (OLD.value IS NOT NEW.value OR OLD.secret IS NOT NEW.secret
               OR (NEW.key='llm_rerank_enabled' AND NEW.value='0'))
        BEGIN
            DELETE FROM llm_pairwise_cache;
            UPDATE llm_pairwise_cache_generation SET generation=generation+1 WHERE id=1;
        END;
        CREATE TRIGGER IF NOT EXISTS llm_pairwise_settings_delete
        AFTER DELETE ON settings
        WHEN OLD.key IN ('restore_epoch', 'llm_rerank_enabled', 'llm_rerank_mode',
            'llm_rerank_provider', 'llm_rerank_api_url', 'llm_rerank_api_key', 'llm_rerank_model')
        BEGIN
            DELETE FROM llm_pairwise_cache;
            UPDATE llm_pairwise_cache_generation SET generation=generation+1 WHERE id=1;
        END;
        """,
    ),
    (
        PREDICTION_POLICY_CACHE_MIGRATION_VERSION,
        """
        CREATE TABLE IF NOT EXISTS predicted_ratings_archive (
            candidate_id INTEGER NOT NULL REFERENCES candidates(id) ON DELETE CASCADE,
            predicted_rating REAL,
            save_chance REAL,
            model TEXT NOT NULL,
            history_size INTEGER NOT NULL,
            scored_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (candidate_id, model)
        );
        INSERT INTO predicted_ratings_archive
            SELECT candidate_id, predicted_rating, save_chance, model, history_size, scored_at
            FROM predicted_ratings WHERE true
            ON CONFLICT(candidate_id,model) DO NOTHING;
        CREATE INDEX IF NOT EXISTS idx_predicted_ratings_archive_model_scored_at
            ON predicted_ratings_archive(model, scored_at);
        -- Old versions continue writing the original candidate-keyed table. Keep
        -- its changes in the archive even while the application is downgraded.
        CREATE TRIGGER IF NOT EXISTS predicted_ratings_archive_insert AFTER INSERT ON predicted_ratings
        BEGIN
            INSERT INTO predicted_ratings_archive VALUES
                (NEW.candidate_id, NEW.predicted_rating, NEW.save_chance,
                 NEW.model, NEW.history_size, NEW.scored_at)
            ON CONFLICT(candidate_id,model) DO UPDATE SET
                predicted_rating=excluded.predicted_rating, save_chance=excluded.save_chance,
                history_size=excluded.history_size, scored_at=excluded.scored_at;
        END;
        CREATE TRIGGER IF NOT EXISTS predicted_ratings_archive_update AFTER UPDATE ON predicted_ratings
        BEGIN
            INSERT INTO predicted_ratings_archive VALUES
                (NEW.candidate_id, NEW.predicted_rating, NEW.save_chance,
                 NEW.model, NEW.history_size, NEW.scored_at)
            ON CONFLICT(candidate_id,model) DO UPDATE SET
                predicted_rating=CASE WHEN OLD.model<>NEW.model AND NEW.predicted_rating IS NULL
                    THEN predicted_ratings_archive.predicted_rating ELSE excluded.predicted_rating END,
                save_chance=CASE WHEN OLD.model<>NEW.model AND NEW.predicted_rating IS NULL
                    THEN predicted_ratings_archive.save_chance ELSE excluded.save_chance END,
                history_size=excluded.history_size, scored_at=excluded.scored_at;
        END;
        CREATE TRIGGER IF NOT EXISTS predicted_ratings_archive_delete AFTER DELETE ON predicted_ratings
        BEGIN
            DELETE FROM predicted_ratings_archive WHERE candidate_id=OLD.candidate_id;
        END;
        """,
    ),
    (
        LIBRARR_DELIVERY_MIGRATION_VERSION,
        """
        ALTER TABLE librarr_imports ADD COLUMN tracking_id TEXT NOT NULL DEFAULT '';
        ALTER TABLE librarr_imports ADD COLUMN sent_at TEXT;
        ALTER TABLE librarr_imports ADD COLUMN delivery_status TEXT NOT NULL DEFAULT '';
        ALTER TABLE librarr_imports ADD COLUMN delivery_error TEXT;
        CREATE INDEX IF NOT EXISTS idx_librarr_imports_unresolved_delivery
            ON librarr_imports(sent_at)
            WHERE delivery_status IN ('waiting','failed','missing');
        """,
    ),
    (
        OPENLIBRARY_AVAILABILITY_CACHE_MIGRATION_VERSION,
        """
        CREATE TABLE IF NOT EXISTS openlibrary_availability_cache (
            isbn TEXT PRIMARY KEY,
            status TEXT NOT NULL,
            item_url TEXT NOT NULL DEFAULT '',
            fetched_at TEXT NOT NULL,
            expires_at TEXT NOT NULL
        );
        """,
    ),
    (
        CONTRIBUTOR_ENTITY_NOTES_MIGRATION_VERSION,
        """
        CREATE TABLE entity_notes_v100 (
            id INTEGER PRIMARY KEY,
            entity_type TEXT NOT NULL CHECK (entity_type IN ('author', 'series', 'narrator', 'translator')),
            entity_key TEXT NOT NULL,
            display_name TEXT NOT NULL DEFAULT '',
            note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(entity_type, entity_key)
        );
        INSERT INTO entity_notes_v100 (
            id, entity_type, entity_key, display_name, note, created_at, updated_at
        )
        SELECT
            id, entity_type, entity_key, display_name, note, created_at, updated_at
        FROM entity_notes;
        DROP TABLE entity_notes;
        ALTER TABLE entity_notes_v100 RENAME TO entity_notes;
        CREATE INDEX IF NOT EXISTS idx_entity_notes_type_key
            ON entity_notes(entity_type, entity_key);
        """,
    ),
    (
        RERANK_INPUT_GENERATION_MIGRATION_VERSION,
        """
        -- Both rerankers share the existing profile-local settings fence.
        -- Never revive a result computed before an edit, even if a later
        -- edit restores the original prompt bytes. A new read by itself
        -- doesn't withdraw anything and needn't break a pinned page.
        CREATE TRIGGER IF NOT EXISTS llm_rerank_read_update
        AFTER UPDATE OF title, author, additional_authors, rating, read_at,
                        isbn, openlibrary_work_id, exclude_from_recommendations ON reads
        WHEN OLD.title IS NOT NEW.title OR OLD.author IS NOT NEW.author
          OR OLD.additional_authors IS NOT NEW.additional_authors
          OR OLD.rating IS NOT NEW.rating OR OLD.read_at IS NOT NEW.read_at
          OR (COALESCE(OLD.isbn,'') != '' AND OLD.isbn IS NOT NEW.isbn)
          OR (OLD.openlibrary_work_id != '' AND OLD.openlibrary_work_id IS NOT NEW.openlibrary_work_id)
          OR OLD.exclude_from_recommendations IS NOT NEW.exclude_from_recommendations
        BEGIN
            DELETE FROM llm_pairwise_cache;
            UPDATE llm_pairwise_cache_generation SET generation=generation+1 WHERE id=1;
        END;
        CREATE TRIGGER IF NOT EXISTS llm_rerank_read_delete
        AFTER DELETE ON reads
        BEGIN
            DELETE FROM llm_pairwise_cache;
            UPDATE llm_pairwise_cache_generation SET generation=generation+1 WHERE id=1;
        END;
        -- An undo can deactivate a saved or rejected book without removing
        -- its event. Older profiles can also have feedback without an event.
        CREATE TRIGGER IF NOT EXISTS llm_rerank_feedback_insert
        AFTER INSERT ON feedback
        WHEN NEW.action='restore' OR (NEW.action IN ('save','reject','maybe_later','dnf') AND EXISTS (
            SELECT 1 FROM feedback f WHERE f.candidate_id=NEW.candidate_id AND f.id!=NEW.id
              AND f.action IN ('save','reject','maybe_later','dnf') AND NULLIF(f.undone_at,'') IS NULL
              AND (NEW.action!='save' OR f.action!='save')
        ))
        BEGIN
            DELETE FROM llm_pairwise_cache;
            UPDATE llm_pairwise_cache_generation SET generation=generation+1 WHERE id=1;
        END;
        CREATE TRIGGER IF NOT EXISTS llm_rerank_feedback_update
        AFTER UPDATE OF candidate_id, action, undone_at, created_at, dnf_reason, affects_taste ON feedback
        WHEN OLD.candidate_id IS NOT NEW.candidate_id OR OLD.action IS NOT NEW.action
          OR OLD.undone_at IS NOT NEW.undone_at OR OLD.created_at IS NOT NEW.created_at
          OR OLD.dnf_reason IS NOT NEW.dnf_reason OR OLD.affects_taste IS NOT NEW.affects_taste
        BEGIN
            DELETE FROM llm_pairwise_cache;
            UPDATE llm_pairwise_cache_generation SET generation=generation+1 WHERE id=1;
        END;
        CREATE TRIGGER IF NOT EXISTS llm_rerank_feedback_delete
        AFTER DELETE ON feedback
        BEGIN
            DELETE FROM llm_pairwise_cache;
            UPDATE llm_pairwise_cache_generation SET generation=generation+1 WHERE id=1;
        END;
        CREATE TRIGGER IF NOT EXISTS llm_rerank_event_insert
        AFTER INSERT ON recommendation_events
        -- Follow-through on an active save is additive. A negative rating
        -- instead replaces the evidence we previously sent about the book.
        WHEN NEW.event_type='restore' OR (
            NEW.event_type IN ('save','reject','maybe_later','dnf','read','librarr_import') AND EXISTS (
                SELECT 1 FROM recommendation_events e
                WHERE e.candidate_id=NEW.candidate_id AND e.id!=NEW.id
                  AND e.event_type IN ('save','reject','maybe_later','dnf','read','librarr_import')
                  AND NOT (
                      (e.event_type IN ('save','librarr_import'))
                      AND (NEW.event_type IN ('save','librarr_import')
                           OR (NEW.event_type='read' AND COALESCE(NEW.value,0)>=3.5))
                  )
                  AND NOT EXISTS (
                      SELECT 1 FROM feedback f WHERE f.id=CAST(substr(e.event_key,10) AS INTEGER)
                        AND e.event_key='feedback:' || f.id AND NULLIF(f.undone_at,'') IS NOT NULL
                  )
            )
        )
        BEGIN
            DELETE FROM llm_pairwise_cache;
            UPDATE llm_pairwise_cache_generation SET generation=generation+1 WHERE id=1;
        END;
        CREATE TRIGGER IF NOT EXISTS llm_rerank_event_update
        AFTER UPDATE OF candidate_id, event_key, event_type, value, occurred_at, metadata ON recommendation_events
        WHEN (OLD.event_type IN ('save','reject','maybe_later','dnf','restore','read','librarr_import')
              OR NEW.event_type IN ('save','reject','maybe_later','dnf','restore','read','librarr_import'))
          AND (OLD.candidate_id IS NOT NEW.candidate_id OR OLD.event_key IS NOT NEW.event_key
               OR OLD.event_type IS NOT NEW.event_type OR OLD.value IS NOT NEW.value
               OR OLD.occurred_at IS NOT NEW.occurred_at OR OLD.metadata IS NOT NEW.metadata)
        BEGIN
            DELETE FROM llm_pairwise_cache;
            UPDATE llm_pairwise_cache_generation SET generation=generation+1 WHERE id=1;
        END;
        CREATE TRIGGER IF NOT EXISTS llm_rerank_event_delete
        AFTER DELETE ON recommendation_events
        WHEN OLD.event_type IN ('save','reject','maybe_later','dnf','restore','read','librarr_import')
        BEGIN
            DELETE FROM llm_pairwise_cache;
            UPDATE llm_pairwise_cache_generation SET generation=generation+1 WHERE id=1;
        END;
        """,
    ),
    (
        OPENING_LINE_PREVIEW_MIGRATION_VERSION,
        """
        ALTER TABLE read_metadata ADD COLUMN opening_sentence TEXT NOT NULL DEFAULT '';
        ALTER TABLE read_metadata ADD COLUMN preview_url TEXT NOT NULL DEFAULT '';
        ALTER TABLE candidate_quality ADD COLUMN opening_sentence TEXT NOT NULL DEFAULT '';
        ALTER TABLE candidate_quality ADD COLUMN preview_url TEXT NOT NULL DEFAULT '';
        """,
    ),
    (
        BOOK_COMPANION_LINKS_MIGRATION_VERSION,
        """
        CREATE TABLE IF NOT EXISTS book_companion_links (
            id INTEGER PRIMARY KEY,
            candidate_id INTEGER REFERENCES candidates(id) ON DELETE SET NULL,
            read_id INTEGER REFERENCES reads(id) ON DELETE SET NULL,
            title TEXT NOT NULL,
            url TEXT NOT NULL,
            note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS idx_book_companion_links_candidate_id
            ON book_companion_links(candidate_id);
        CREATE INDEX IF NOT EXISTS idx_book_companion_links_read_id
            ON book_companion_links(read_id);
        -- Deleting the parent sets its foreign key to NULL; drop unowned rows.
        CREATE TRIGGER IF NOT EXISTS trg_book_companion_links_drop_orphans
        AFTER UPDATE OF candidate_id, read_id ON book_companion_links
        WHEN NEW.candidate_id IS NULL AND NEW.read_id IS NULL
        BEGIN
            DELETE FROM book_companion_links WHERE id = NEW.id;
        END;
        """,
    ),
    (
        SMART_CUSTOM_LISTS_MIGRATION_VERSION,
        """
        ALTER TABLE custom_lists ADD COLUMN list_kind TEXT NOT NULL DEFAULT 'manual' CHECK (list_kind IN ('manual', 'smart'));
        ALTER TABLE custom_lists ADD COLUMN rules_json TEXT;
        """,
    ),
    (
        READ_COMPLETION_METADATA_MIGRATION_VERSION,
        """
        ALTER TABLE read_completions ADD COLUMN book_format TEXT;
        ALTER TABLE read_completions ADD COLUMN narrator TEXT;
        ALTER TABLE read_completions ADD COLUMN audio_minutes INTEGER;
        ALTER TABLE read_completions ADD COLUMN review_dimensions TEXT;
        UPDATE read_completions
        SET
            book_format = (SELECT r.book_format FROM reads r WHERE r.id = read_completions.read_id),
            narrator = (SELECT r.narrator FROM reads r WHERE r.id = read_completions.read_id),
            audio_minutes = (SELECT r.audio_minutes FROM reads r WHERE r.id = read_completions.read_id),
            review_dimensions = (
                SELECT CASE
                    WHEN r.review_dimensions IS NOT NULL AND TRIM(r.review_dimensions) NOT IN ('', '{}')
                    THEN r.review_dimensions
                    ELSE NULL
                END
                FROM reads r WHERE r.id = read_completions.read_id
            )
        WHERE (
            SELECT COUNT(*) FROM read_completions rc2 WHERE rc2.read_id = read_completions.read_id
        ) = 1;
        """,
    ),
    (
        DNF_STOPPED_AT_MIGRATION_VERSION,
        """
        ALTER TABLE candidates ADD COLUMN dnf_stopped_at TEXT;
        ALTER TABLE feedback ADD COLUMN dnf_stopped_at TEXT;
        ALTER TABLE feedback ADD COLUMN previous_dnf_stopped_at TEXT;
        """,
    ),
    (
        OPENLIBRARY_AUTHOR_BACKLIST_CACHE_MIGRATION_VERSION,
        """
        CREATE TABLE IF NOT EXISTS openlibrary_author_backlist_cache (
            cache_key TEXT PRIMARY KEY,
            ol_author_id TEXT NOT NULL DEFAULT '',
            ol_author_name TEXT NOT NULL DEFAULT '',
            resolution_source TEXT NOT NULL DEFAULT '',
            total_works INTEGER NOT NULL DEFAULT 0,
            payload_json TEXT NOT NULL DEFAULT '{}',
            fetched_at TEXT NOT NULL,
            expires_at TEXT NOT NULL
        );
        """,
    ),
    (
        READING_CHALLENGES_CHECKLIST_MIGRATION_VERSION,
        """
        CREATE TABLE reading_challenges_v108 (
            id INTEGER PRIMARY KEY,
            title TEXT NOT NULL,
            year TEXT,
            description TEXT NOT NULL DEFAULT '',
            archived INTEGER NOT NULL DEFAULT 0,
            layout_mode TEXT NOT NULL DEFAULT 'list'
                CHECK(layout_mode IN ('list', 'bingo', 'checklist')),
            grid_size INTEGER
                CHECK(grid_size IS NULL OR grid_size IN (3, 4, 5)),
            free_center INTEGER NOT NULL DEFAULT 0
                CHECK(free_center IN (0, 1)),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        INSERT INTO reading_challenges_v108 (
            id, title, year, description, archived,
            layout_mode, grid_size, free_center, created_at, updated_at
        )
        SELECT
            id, title, year, description, archived,
            layout_mode, grid_size, free_center, created_at, updated_at
        FROM reading_challenges;

        CREATE TABLE reading_challenge_prompts_v108 (
            id INTEGER PRIMARY KEY,
            challenge_id INTEGER NOT NULL REFERENCES reading_challenges_v108(id) ON DELETE CASCADE,
            title TEXT NOT NULL,
            position INTEGER NOT NULL DEFAULT 0,
            is_free_space INTEGER NOT NULL DEFAULT 0 CHECK(is_free_space IN (0, 1)),
            target_title TEXT,
            target_author TEXT,
            target_isbn TEXT,
            target_work_id TEXT,
            candidate_id INTEGER REFERENCES candidates(id) ON DELETE SET NULL,
            read_id INTEGER REFERENCES reads(id) ON DELETE SET NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        INSERT INTO reading_challenge_prompts_v108 (
            id, challenge_id, title, position, is_free_space,
            candidate_id, read_id, created_at, updated_at
        )
        SELECT
            id, challenge_id, title, position, is_free_space,
            candidate_id, read_id, created_at, updated_at
        FROM reading_challenge_prompts;

        DROP TABLE reading_challenge_prompts;
        DROP TABLE reading_challenges;
        ALTER TABLE reading_challenges_v108 RENAME TO reading_challenges;
        ALTER TABLE reading_challenge_prompts_v108 RENAME TO reading_challenge_prompts;

        CREATE INDEX IF NOT EXISTS idx_reading_challenge_prompts_challenge_pos
            ON reading_challenge_prompts(challenge_id, position, id);
        CREATE INDEX IF NOT EXISTS idx_reading_challenge_prompts_candidate
            ON reading_challenge_prompts(candidate_id);
        CREATE INDEX IF NOT EXISTS idx_reading_challenge_prompts_read
            ON reading_challenge_prompts(read_id);
        """,
    ),
    (
        PUBLISHER_IMPRINT_MIGRATION_VERSION,
        """
        ALTER TABLE reads ADD COLUMN publisher TEXT;
        ALTER TABLE reads ADD COLUMN imprint TEXT;
        ALTER TABLE candidates ADD COLUMN publisher TEXT;
        ALTER TABLE candidates ADD COLUMN imprint TEXT;
        """,
    ),
    (
        CUSTOM_FIELDS_MIGRATION_VERSION,
        """
        CREATE TABLE IF NOT EXISTS custom_field_definitions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            slug TEXT NOT NULL UNIQUE,
            label TEXT NOT NULL,
            field_type TEXT NOT NULL CHECK(field_type IN ('text', 'boolean', 'number', 'date', 'select')),
            options_json TEXT NOT NULL DEFAULT '[]',
            sort_order INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        CREATE INDEX IF NOT EXISTS idx_custom_field_definitions_sort
            ON custom_field_definitions(sort_order, id);

        CREATE TABLE IF NOT EXISTS book_custom_field_values (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            field_id INTEGER NOT NULL REFERENCES custom_field_definitions(id) ON DELETE CASCADE,
            candidate_id INTEGER REFERENCES candidates(id) ON DELETE CASCADE,
            read_id INTEGER REFERENCES reads(id) ON DELETE CASCADE,
            value_text TEXT,
            value_bool INTEGER CHECK(value_bool IS NULL OR value_bool IN (0, 1)),
            value_number REAL,
            value_date TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CHECK(
                (candidate_id IS NOT NULL AND read_id IS NULL)
                OR (candidate_id IS NULL AND read_id IS NOT NULL)
            )
        );

        CREATE UNIQUE INDEX IF NOT EXISTS idx_book_custom_field_values_candidate_field
            ON book_custom_field_values(candidate_id, field_id)
            WHERE candidate_id IS NOT NULL;

        CREATE UNIQUE INDEX IF NOT EXISTS idx_book_custom_field_values_read_field
            ON book_custom_field_values(read_id, field_id)
            WHERE read_id IS NOT NULL;

        CREATE INDEX IF NOT EXISTS idx_book_custom_field_values_field_id
            ON book_custom_field_values(field_id);
        """,
    ),
    (
        READS_IS_FAVORITE_MIGRATION_VERSION,
        """
        ALTER TABLE reads ADD COLUMN is_favorite INTEGER NOT NULL DEFAULT 0;
        """,
    ),
]

# Digest settings are stored in the same encrypted key/value store as the
# other installation settings. The API exposes a safe, typed projection while
# this map documents the defaults and lets existing installations upgrade
# without a separate config file.
DEFAULT_DIGEST_APP_URLS = (
    "http://localhost:5173",
    "http://127.0.0.1:3000",
)

DIGEST_SETTING_DEFAULTS = {
    "digest_enabled": "0",
    "digest_channels": "",
    "digest_day": "1",
    "digest_time": "09:00",
    "digest_timezone": "UTC",
    "digest_minimum_score": "80",
    "digest_maximum_books": "5",
    "digest_only_new": "1",
    "digest_include_quote_resurface": "0",
    "digest_include_deadlines": "0",
    "digest_deadline_lookahead_days": "14",
    "digest_include_reading_anniversaries": "0",
    "digest_app_url": "http://localhost:5173",
    "digest_discord_webhook_url": "",
    "digest_email_to": "",
    "digest_email_from": "",
    "digest_smtp_host": "",
    "digest_smtp_port": "587",
    "digest_smtp_security": "starttls",
    "digest_smtp_username": "",
    "digest_smtp_password": "",
    "digest_webhook_url": "",
    "digest_webhook_format": "json",
    "digest_webhook_auth_header": "",
    "digest_webhook_secret": "",
    "digest_last_period": "",
}

# Most default feeds are public. Keep NYT disabled until a key is configured;
# the key is stored encrypted and added only to outgoing Books API requests.
DEFAULT_SOURCES = (
    ("Apple Books · Top audiobooks", "https://itunes.apple.com/us/rss/topaudiobooks/limit=50/xml", 1),
    ("Apple Books · Top paid ebooks", "https://itunes.apple.com/us/rss/toppaidebooks/limit=50/xml", 1),
    ("Open Library · Science fiction", "https://openlibrary.org/subjects/science_fiction.json?limit=50", 1),
    ("Open Library · Fantasy", "https://openlibrary.org/subjects/fantasy.json?limit=50", 1),
    ("Goodreads · Science fiction", "https://www.goodreads.com/genres/science-fiction", 1),
    ("Goodreads · Speculative fiction", "https://www.goodreads.com/genres/speculative-fiction", 1),
    ("Goodreads · Mystery thriller", "https://www.goodreads.com/genres/mystery-thriller", 1),
    ("Goodreads · Literary fiction", "https://www.goodreads.com/genres/literary-fiction", 1),
    ("Publishers Weekly · Starred reviews this week", "https://www.publishersweekly.com/pw/reviews/starred.html", 1),
    ("Penguin Random House · New releases", "https://www.penguinrandomhouse.com/books/new-releases/", 1),
    # Handled in author_releases.py, which reads the URL as a marker.
    ("Open Library · New books by authors you've read", "https://openlibrary.org/authors?new=from-your-reading", 1),
    ("Open Library · Mystery & detective", "https://openlibrary.org/subjects/mystery_and_detective_stories.json?limit=50", 0),
    ("Open Library · Literary fiction", "https://openlibrary.org/subjects/literary_fiction.json?limit=50", 0),
    ("NYT Books overview · API key required", "https://api.nytimes.com/svc/books/v3/lists/overview.json", 0),
)
DEFAULT_SOURCE_URLS = frozenset(url for _, url, _ in DEFAULT_SOURCES)

@dataclass(eq=False)
class _ActiveWorkerJob:
    cancel: object
    loop_thread_id: int
    done: threading.Event


@dataclass(eq=False)
class _ActiveWriteStage:
    cancelled: threading.Event
    done: threading.Event
    owner_thread_id: int | None = None
    drain_deadline: float | None = None

    def cancel(self) -> None:
        self.cancelled.set()


@dataclass(eq=False)
class _ActiveJobClaim:
    profile_id: str
    db_path: str
    job_id: str
    lease_token: str
    epoch: int | None = None
    generation: int | None = None
    stop_event: object = None
    cancelled: threading.Event = field(default_factory=threading.Event)
    lease_lost: threading.Event = field(default_factory=threading.Event)
    closed: threading.Event = field(default_factory=threading.Event)
    _guard: threading.Lock = field(default_factory=threading.Lock)
    _active_write_stages: set[_ActiveWriteStage] = field(default_factory=set)

    def mark_cancelled(
        self, *, lease_lost: bool = False, lost_lease: bool = False
    ) -> None:
        if lease_lost or lost_lease:
            self.lease_lost.set()
        self.cancelled.set()
        with self._guard:
            stages = list(self._active_write_stages)
        for stage in stages:
            stage.cancel()

    def mark_closed(self) -> None:
        self.closed.set()
        with self._guard:
            stages = list(self._active_write_stages)
        for stage in stages:
            stage.cancel()

    def register_write_stage(self, stage: _ActiveWriteStage) -> None:
        with self._guard:
            if self.cancelled.is_set() or self.closed.is_set():
                stage.cancel()
            self._active_write_stages.add(stage)

    def unregister_write_stage(self, stage: _ActiveWriteStage) -> None:
        with self._guard:
            self._active_write_stages.discard(stage)

    def active_write_stages(self) -> list[_ActiveWriteStage]:
        with self._guard:
            return list(self._active_write_stages)


_CURRENT_WRITE_STAGE: ContextVar[_ActiveWriteStage | None] = ContextVar(
    "afterword_current_write_stage", default=None
)
_ACTIVE_JOB_CLAIM: ContextVar[_ActiveJobClaim | None] = ContextVar(
    "afterword_active_job_claim", default=None
)


def current_write_stage() -> _ActiveWriteStage | None:
    return _CURRENT_WRITE_STAGE.get()


def _is_current_write_stage_cancelled() -> bool:
    stage = _CURRENT_WRITE_STAGE.get()
    if stage is not None and stage.cancelled.is_set():
        return True
    claim = _ACTIVE_JOB_CLAIM.get()
    return bool(
        claim is not None
        and (claim.cancelled.is_set() or claim.closed.is_set())
    )


TOMBSTONE_SUFFIX = ".bookward-deleted"


def _tombstone_marker_path(db_path: Path) -> Path:
    return db_path.parent / f".{db_path.name}{TOMBSTONE_SUFFIX}"


def _is_tombstoned_on_disk(db_path: Path) -> bool:
    if db_path == Path(settings.db):
        return False
    return _tombstone_marker_path(db_path).is_file()


def _read_tombstone_marker(db_path: Path) -> dict:
    marker = _tombstone_marker_path(db_path)
    if marker.is_symlink() or not marker.is_file():
        return {}
    try:
        payload = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _write_tombstone_marker(db_path: Path, **fields) -> None:
    if db_path == Path(settings.db):
        return
    marker = _tombstone_marker_path(db_path)
    marker.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if marker.parent.name == "profiles":
        try:
            marker.parent.chmod(0o700)
        except OSError:
            pass
    existing = _read_tombstone_marker(db_path)
    payload = {
        **existing,
        "deleted_at": existing.get("deleted_at")
        or datetime.now(UTC).isoformat(timespec="seconds"),
        "scrub_pending": existing.get("scrub_pending", True),
        **fields,
    }
    descriptor, temp_name = tempfile.mkstemp(
        prefix=".bookward-tombstone-", suffix=".tmp", dir=marker.parent
    )
    try:
        os.fchmod(descriptor, 0o600)
    except OSError as exc:
        if not is_tolerated_chmod_error(exc):
            os.close(descriptor)
            Path(temp_name).unlink(missing_ok=True)
            raise
    temporary = Path(temp_name)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(json.dumps(payload, sort_keys=True).encode("utf-8"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, marker)
        try:
            marker.chmod(0o600)
            try:
                marker_stat = os.lstat(marker)
            except OSError:
                marker_stat = None
            if marker_stat is not None:
                clear_chmod_warning_inode((marker_stat.st_dev, marker_stat.st_ino))
        except OSError as exc:
            if not is_tolerated_chmod_error(exc) or marker.is_symlink() or not os.access(marker, os.R_OK):
                raise
            try:
                marker_stat = os.lstat(marker)
            except OSError:
                marker_stat = None
            if marker_stat is None or record_chmod_warning_inode((marker_stat.st_dev, marker_stat.st_ino)):
                LOGGER.warning(
                    "Could not restrict permissions on tombstone marker %s: %s",
                    marker.name,
                    exc,
                )
        _fsync_directory_if_present(marker.parent)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def read_tombstone_marker(profile_id: str) -> dict | None:
    if profile_id == "legacy":
        return None
    db_path = profile_database_path(profile_id)
    if not _is_tombstoned_on_disk(db_path):
        return None
    return _read_tombstone_marker(db_path)


def update_tombstone_marker(profile_id: str, **fields) -> None:
    if profile_id == "legacy":
        return
    db_path = profile_database_path(profile_id)
    if not _is_tombstoned_on_disk(db_path):
        return
    _write_tombstone_marker(db_path, **fields)


def is_profile_tombstoned(profile_id: str) -> bool:
    if profile_id == "legacy":
        return False
    db_path = profile_database_path(profile_id)
    return database_lock(db_path).is_deleted


def is_database_deleted(path: str | Path | None = None) -> bool:
    return database_lock(path).is_deleted


class _ProfileDatabaseLock:
    """Coordinate shared readers, exclusive writers, restore quiescence, and tombstones.

    ``shared()``, ``try_shared()``, and ``is_locked()`` allow concurrent readers
    (including shared online backups) when idle, while refusing new readers
    during exclusive writer acquisition, ``quiesce()``'s drain window
    (``_restoring_count > 0``), and profile erasure (``_closing_for_delete`` /
    ``_deleted``). ``acquire(deadline=None)`` blocks without a timeout by
    default and raises ``BackupError`` when a restore deadline expires.

    Live connection draining assumes a single engine process (``engine/Dockerfile``
    runs ``uvicorn`` without ``--workers``); ``TOMBSTONE_SUFFIX`` persists deleted
    profile markers on disk so restarts never recreate erased ``.sqlite3`` or key files.
    """

    def __init__(self):
        self._condition = threading.Condition()
        self._writer: int | None = None
        self._write_depth = 0
        self._waiting_writers = 0
        self._connections = 0
        self._connections_by_thread: dict[int, int] = {}
        self._closing_for_delete = False
        self._deleted = False
        self._restoring_count = 0
        self._quiesce_deadlines: dict[int, list[float]] = {}
        self._quiesce_cleanup_by_thread: dict[int, int] = {}
        self._active_jobs: set[_ActiveWorkerJob] = set()
        self._active_write_stages: set[_ActiveWriteStage] = set()
        self._active_schedulers: set[tuple[object, int]] = set()

    def notify_waiters(self) -> None:
        with self._condition:
            self._condition.notify_all()

    def register_write_stage(self, stage: _ActiveWriteStage) -> None:
        with self._condition:
            if self._deleted or self._closing_for_delete or self._restoring_count > 0:
                stage.cancel()
            self._active_write_stages.add(stage)

    def unregister_write_stage(self, stage: _ActiveWriteStage) -> None:
        with self._condition:
            self._active_write_stages.discard(stage)
            self._condition.notify_all()

    def _mark_deleted(self) -> None:
        with self._condition:
            self._deleted = True

    @property
    def is_deleted(self) -> bool:
        with self._condition:
            return self._deleted

    def is_restoring(self) -> bool:
        with self._condition:
            return self._restoring_count > 0

    def is_locked(self) -> bool:
        owner = threading.get_ident()
        with self._condition:
            owns_connection = self._connections_by_thread.get(owner, 0) > 0
            return (
                self._deleted
                or (self._closing_for_delete and self._writer != owner)
                or (self._restoring_count > 0 and self._writer != owner)
                or self._writer not in (None, owner)
                or (
                    bool(self._waiting_writers)
                    and self._writer != owner
                    and not owns_connection
                )
            )

    @contextmanager
    def scheduler_guard(self):
        owner = threading.get_ident()
        entry = (object(), owner)
        with self._condition:
            if self._deleted or (self._closing_for_delete and self._writer != owner):
                raise ProfileDeletedError("Profile has been deleted")
            owns_connection = self._connections_by_thread.get(owner, 0) > 0
            if (
                self._restoring_count > 0
                or self._writer not in (None, owner)
                or (
                    self._waiting_writers
                    and self._writer != owner
                    and not owns_connection
                )
            ):
                allowed = False
            else:
                allowed = True
                self._active_schedulers.add(entry)
        try:
            yield allowed
        finally:
            if allowed:
                with self._condition:
                    self._active_schedulers.discard(entry)
                    self._condition.notify_all()

    @contextmanager
    def track_worker_job(self, cancel_callback, loop_thread_id: int):
        done = threading.Event()
        handle = _ActiveWorkerJob(
            cancel=cancel_callback,
            loop_thread_id=loop_thread_id,
            done=done,
        )
        with self._condition:
            if self._deleted or self._closing_for_delete:
                cancel_callback()
                done.set()
                raise ProfileDeletedError("Profile has been deleted")
            if self._restoring_count > 0:
                cancel_immediately = True
            else:
                cancel_immediately = False
                self._active_jobs.add(handle)
        if cancel_immediately:
            cancel_callback()
            done.set()
            yield handle
            return
        try:
            yield handle
        finally:
            with self._condition:
                self._active_jobs.discard(handle)
                self._condition.notify_all()
            done.set()

    @contextmanager
    def quiesce(self, timeout: float | None = None):
        if timeout is None:
            timeout = RESTORE_QUIESCENCE_TIMEOUT_SECONDS
        current_thread = threading.get_ident()
        deadline = time.monotonic() + max(0.0, timeout)
        with self._condition:
            if self._deleted or self._closing_for_delete:
                raise ProfileDeletedError("Profile has been deleted")
            self._restoring_count += 1
            self._quiesce_deadlines.setdefault(current_thread, []).append(deadline)
            jobs_to_cancel = list(self._active_jobs)
            stages_to_cancel = list(self._active_write_stages)
        try:
            for stage in stages_to_cancel:
                stage.cancel()
            for job_handle in jobs_to_cancel:
                job_handle.cancel()
            if stages_to_cancel or jobs_to_cancel:
                with self._condition:
                    self._condition.notify_all()
            for job_handle in jobs_to_cancel:
                if job_handle.loop_thread_id == current_thread:
                    continue
                remaining = max(0.0, deadline - time.monotonic())
                job_handle.done.wait(timeout=remaining)
            with self._condition:
                while True:
                    for stage in self._active_write_stages:
                        if stage.owner_thread_id != current_thread:
                            stage.cancel()
                    connected_stage_active = any(
                        stage.owner_thread_id is not None
                        and stage.owner_thread_id != current_thread
                        and self._connections_by_thread.get(stage.owner_thread_id, 0)
                        > 0
                        for stage in self._active_write_stages
                    )
                    if not connected_stage_active:
                        break
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    self._condition.wait(timeout=remaining)
            with self._condition:
                while any(
                    thread_id != current_thread
                    for _, thread_id in self._active_schedulers
                ):
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    self._condition.wait(timeout=remaining)
            yield deadline
        finally:
            with self._condition:
                stack = self._quiesce_deadlines.get(current_thread)
                if stack:
                    stack.pop()
                    if not stack:
                        del self._quiesce_deadlines[current_thread]
                self._restoring_count -= 1
                self._condition.notify_all()

    def acquire_connection(self) -> int:
        owner = threading.get_ident()
        with self._condition:
            if self._deleted:
                raise ProfileDeletedError("Profile has been deleted")
            owns_connection = self._connections_by_thread.get(owner, 0) > 0
            if self._closing_for_delete and self._writer != owner and not owns_connection:
                raise ProfileDeletedError("Profile has been deleted")
            if not owns_connection and _is_current_write_stage_cancelled():
                _verify_active_write_context()
                raise JobClaimError(
                    "Write stage cancelled before opening database connection"
                )
            while (
                not self._deleted
                and not (not owns_connection and _is_current_write_stage_cancelled())
                and (
                    self._writer not in (None, owner)
                    or (
                        (self._waiting_writers or self._closing_for_delete)
                        and self._writer != owner
                        and not owns_connection
                    )
                )
            ):
                self._condition.wait()
            if self._deleted or (
                self._closing_for_delete and self._writer != owner and not owns_connection
            ):
                raise ProfileDeletedError("Profile has been deleted")
            if not owns_connection and _is_current_write_stage_cancelled():
                _verify_active_write_context()
                raise JobClaimError(
                    "Write stage cancelled while waiting for profile lock"
                )
            self._connections += 1
            self._connections_by_thread[owner] = (
                self._connections_by_thread.get(owner, 0) + 1
            )
        return owner

    def release_connection(self, owner: int) -> None:
        with self._condition:
            count = self._connections_by_thread.get(owner, 0)
            if not count:
                return
            self._connections -= 1
            if count == 1:
                del self._connections_by_thread[owner]
            else:
                self._connections_by_thread[owner] = count - 1
            self._condition.notify_all()

    @contextmanager
    def shared(self):
        owner = self.acquire_connection()
        try:
            yield self
        finally:
            self.release_connection(owner)

    @contextmanager
    def try_shared(self, *, allow_during_quiesce: bool = False):
        owner = threading.get_ident()
        quiesce_cleanup = False
        with self._condition:
            if self._deleted:
                raise ProfileDeletedError("Profile has been deleted")
            owns_connection = self._connections_by_thread.get(owner, 0) > 0
            if self._closing_for_delete and self._writer != owner and not owns_connection:
                raise ProfileDeletedError("Profile has been deleted")
            quiesce_expired = bool(self._quiesce_deadlines) and not any(
                stack[-1] > time.monotonic()
                for stack in self._quiesce_deadlines.values()
                if stack
            )
            restoring_blocked = (
                self._restoring_count > 0
                and self._writer != owner
                and (not allow_during_quiesce or quiesce_expired)
            )
            if (
                restoring_blocked
                or self._writer not in (None, owner)
                or (
                    self._waiting_writers
                    and self._writer != owner
                    and not owns_connection
                )
            ):
                acquired = False
            else:
                acquired = True
                self._connections += 1
                self._connections_by_thread[owner] = (
                    self._connections_by_thread.get(owner, 0) + 1
                )
                if (
                    self._restoring_count > 0
                    and allow_during_quiesce
                    and self._writer != owner
                ):
                    quiesce_cleanup = True
                    self._quiesce_cleanup_by_thread[owner] = (
                        self._quiesce_cleanup_by_thread.get(owner, 0) + 1
                    )
        try:
            yield acquired
        finally:
            if acquired:
                if quiesce_cleanup:
                    with self._condition:
                        cleanup_count = self._quiesce_cleanup_by_thread.get(owner, 0)
                        if cleanup_count <= 1:
                            self._quiesce_cleanup_by_thread.pop(owner, None)
                        else:
                            self._quiesce_cleanup_by_thread[owner] = cleanup_count - 1
                self.release_connection(owner)

    def acquire(self, deadline: float | None = None) -> None:
        owner = threading.get_ident()
        with self._condition:
            if self._deleted:
                raise ProfileDeletedError("Profile has been deleted")
            if self._writer == owner:
                self._write_depth += 1
                return
            if self._closing_for_delete:
                raise ProfileDeletedError("Profile has been deleted")
            effective_deadline = deadline
            if effective_deadline is None:
                stack = self._quiesce_deadlines.get(owner)
                if stack:
                    effective_deadline = stack[-1]
            cleanup_grace_deadline = (
                effective_deadline + 1.0 if effective_deadline is not None else None
            )
            self._waiting_writers += 1
            try:
                while (
                    not self._deleted
                    and not self._closing_for_delete
                    and (self._writer is not None or self._connections)
                ):
                    if effective_deadline is not None:
                        only_quiesce_cleanup = (
                            self._writer is None
                            and bool(self._connections_by_thread)
                            and all(
                                thread_id in self._quiesce_cleanup_by_thread
                                for thread_id in self._connections_by_thread
                            )
                        )
                        active_deadline = (
                            cleanup_grace_deadline
                            if only_quiesce_cleanup and cleanup_grace_deadline is not None
                            else effective_deadline
                        )
                        remaining = active_deadline - time.monotonic()
                        if remaining <= 0:
                            from .backups import BackupError

                            raise BackupError(
                                "The active database could not be safely closed for restore."
                            )
                        self._condition.wait(timeout=remaining)
                    else:
                        self._condition.wait()
                if self._deleted or self._closing_for_delete:
                    raise ProfileDeletedError("Profile has been deleted")
                self._writer = owner
                self._write_depth = 1
            finally:
                self._waiting_writers -= 1
                if self._writer != owner:
                    self._condition.notify_all()

    @contextmanager
    def exclusive(self, deadline: float | None = None):
        self.acquire(deadline)
        try:
            yield self
        finally:
            self.release()

    def release(self) -> None:
        owner = threading.get_ident()
        with self._condition:
            if self._writer != owner:
                raise RuntimeError("Profile database lock released by a non-owner")
            self._write_depth -= 1
            if not self._write_depth:
                self._writer = None
                self._condition.notify_all()

    @contextmanager
    def tombstone(self, key: str | None = None, metadata: dict | None = None):
        owner = threading.get_ident()
        with self._condition:
            jobs_to_cancel = list(self._active_jobs)
            stages_to_cancel = list(self._active_write_stages)
            if self._writer == owner:
                self._write_depth += 1
                self._closing_for_delete = True
                self._deleted = True
                for stage in stages_to_cancel:
                    stage.cancel()
                for job_handle in jobs_to_cancel:
                    job_handle.cancel()
            else:
                self._closing_for_delete = True
                self._waiting_writers += 1
                for stage in stages_to_cancel:
                    stage.cancel()
                self._condition.notify_all()
                try:
                    for job_handle in jobs_to_cancel:
                        job_handle.cancel()
                    while self._writer is not None or self._connections:
                        self._condition.wait()
                    self._writer = owner
                    self._write_depth = 1
                    self._deleted = True
                finally:
                    self._waiting_writers -= 1
                    self._condition.notify_all()
        if key is not None:
            with _DATABASE_LOCKS_GUARD:
                _TOMBSTONED_LOCKS[key] = self
                _DATABASE_LOCKS[key] = self
        try:
            if key is not None:
                _write_tombstone_marker(Path(key), **(metadata or {}))
            yield self
        finally:
            self.release()

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.release()


_DATABASE_LOCKS: weakref.WeakValueDictionary[str, _ProfileDatabaseLock] = (
    weakref.WeakValueDictionary()
)
_TOMBSTONED_LOCKS: dict[str, _ProfileDatabaseLock] = {}
_DATABASE_LOCKS_GUARD = threading.Lock()
_DATABASE_SETUP_LOCKS: weakref.WeakValueDictionary[str, threading.RLock] = (
    weakref.WeakValueDictionary()
)
_RECORDED_RESTORE_EPOCHS: dict[str, int] = {}
_RESTORE_GENERATIONS: dict[str, int] = {}


def database_lock(path: str | Path | None = None) -> _ProfileDatabaseLock:
    """Return the process lock for one profile database file."""

    resolved_path = Path(path) if path is not None else profile_database_path()
    key = str(resolved_path)
    with _DATABASE_LOCKS_GUARD:
        tombstoned = _TOMBSTONED_LOCKS.get(key)
        if tombstoned is not None:
            return tombstoned
        lock = _DATABASE_LOCKS.setdefault(key, _ProfileDatabaseLock())
        if _is_tombstoned_on_disk(resolved_path):
            lock._mark_deleted()
            _TOMBSTONED_LOCKS[key] = lock
        return lock


def recorded_restore_epoch(path: str | Path | None = None) -> int:
    key = str(Path(path) if path is not None else profile_database_path())
    with _DATABASE_LOCKS_GUARD:
        return _RECORDED_RESTORE_EPOCHS.get(key, 0)


def record_restore_epoch(epoch: int, path: str | Path | None = None) -> int:
    key = str(Path(path) if path is not None else profile_database_path())
    normalized = max(0, int(epoch))
    with _DATABASE_LOCKS_GUARD:
        updated = max(_RECORDED_RESTORE_EPOCHS.get(key, 0), normalized)
        _RECORDED_RESTORE_EPOCHS[key] = updated
        _RESTORE_GENERATIONS[key] = _RESTORE_GENERATIONS.get(key, 0) + 1
        return updated


def profile_restore_generation(path: str | Path | None = None) -> int:
    key = str(Path(path) if path is not None else profile_database_path())
    with _DATABASE_LOCKS_GUARD:
        return _RESTORE_GENERATIONS.get(key, 0)


def _database_setup_lock(path: Path) -> threading.RLock:
    key = str(path)
    with _DATABASE_LOCKS_GUARD:
        return _DATABASE_SETUP_LOCKS.setdefault(key, threading.RLock())


class _LockedConnection(sqlite3.Connection):
    """Keep restores from replacing a profile database used by a live request."""

    def __init__(self, *args, **kwargs):
        self._database_lock = database_lock(args[0] if args else None)
        self._database_lock_owner = self._database_lock.acquire_connection()
        self._database_lock_held = True
        try:
            super().__init__(*args, **kwargs)
        except Exception:
            self._database_lock_held = False
            self._database_lock.release_connection(self._database_lock_owner)
            raise

    def close(self):
        held = getattr(self, "_database_lock_held", False)
        if held:
            self._database_lock_held = False
        try:
            super().close()
        finally:
            if held:
                self._database_lock.release_connection(self._database_lock_owner)

    def __exit__(self, exc_type, exc_value, traceback):
        try:
            return super().__exit__(exc_type, exc_value, traceback)
        finally:
            self.close()


def connect():
    db_path = profile_database_path()
    if database_lock(db_path).is_deleted:
        raise ProfileDeletedError("Profile has been deleted")
    if not restore_fence_bypassed():
        if (
            _CURRENT_WRITE_STAGE.get() is not None
            or _ACTIVE_JOB_CLAIM.get() is not None
        ):
            _verify_active_write_context(db_path)
        from .backups import has_restore_journal

        if has_restore_journal():
            raise sqlite3.OperationalError(
                "Profile database is unavailable until interrupted restore recovery completes."
            )
    db_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if db_path.parent.name == "profiles":
        try:
            db_path.parent.chmod(0o700)
        except OSError:
            pass
    con = sqlite3.connect(
        db_path, timeout=10, check_same_thread=False, factory=_LockedConnection
    )
    try:
        con.row_factory = sqlite3.Row
        con.create_function("book_identity", 2, book_identity, deterministic=True)
        con.create_function("book_identity_matches", 4, book_identity_matches, deterministic=True)
        with _database_setup_lock(db_path):
            page_count = int(con.execute("PRAGMA page_count").fetchone()[0] or 0)
            if page_count == 0:
                con.execute("PRAGMA auto_vacuum=INCREMENTAL")
            mode = con.execute("PRAGMA journal_mode").fetchone()[0]
            if str(mode).lower() != "wal":
                con.execute("PRAGMA journal_mode=WAL")
            con.execute("PRAGMA foreign_keys=ON")
            con.execute("PRAGMA busy_timeout=5000")
            _restrict_database_files()
        binding = active_restore_epoch_binding(db_path)
        if (
            binding is not None
            and binding.epoch is None
            and (
                binding.generation is None
                or profile_restore_generation(db_path) == binding.generation
            )
        ):
            binding.epoch = read_restore_epoch(con)
        return con
    except Exception:
        con.close()
        raise


def _restrict_database_files():
    """Keep the database and SQLite sidecars private to the engine user."""

    db_path = profile_database_path()
    for path in (db_path, Path(f"{db_path}-wal"), Path(f"{db_path}-shm")):
        chmod_private_file(
            path,
            label=f"existing database file {path}",
            logger=LOGGER,
            error_cls=PermissionError,
            symlink_error_message="Database file cannot be a symlink",
            non_regular_error_message="Database path must be a regular file",
            access_error_message="Database file is not readable",
            ignore_missing_initial=True,
            ignore_missing_post=(path != db_path),
        )


def _backfill_source_isbns(con):
    """Recover source ISBNs from legacy Amazon links without accepting rows."""

    candidates = con.execute(
        "SELECT id,isbn13,isbn10,source_url FROM candidates "
        "WHERE source_url!='' AND (isbn13='' OR isbn10='')"
    ).fetchall()
    for candidate in candidates:
        isbn13, isbn10 = isbn_parts_from_amazon_url(candidate["source_url"])
        if not isbn13 and not isbn10:
            continue
        next_isbn13 = candidate["isbn13"] or isbn13
        next_isbn10 = candidate["isbn10"] or isbn10
        if next_isbn13 != candidate["isbn13"] or next_isbn10 != candidate["isbn10"]:
            con.execute(
                "UPDATE candidates SET isbn13=?,isbn10=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
                (next_isbn13, next_isbn10, candidate["id"]),
            )
        # Do not overwrite a provider identifier that was already recorded for
        # an accepted or ambiguous match, or mix an unverified catalog ISBN with
        # a different source ISBN. Blank or matching ledger fields are safe to
        # fill/verify for pending/quarantined rows and let the next audit use
        # source proof.
        con.execute(
            """UPDATE candidate_quality SET
                isbn13=CASE WHEN isbn13='' THEN ? ELSE isbn13 END,
                isbn10=CASE WHEN isbn10='' THEN ? ELSE isbn10 END,
                isbn_verified=1,
                updated_at=CURRENT_TIMESTAMP
            WHERE candidate_id=?
              AND quality_status IN ('pending','quarantine')
              AND (isbn13='' OR isbn13=?)
              AND (isbn10='' OR UPPER(isbn10)=UPPER(?))
              AND (
                  (isbn13='' AND ? != '')
                  OR (isbn10='' AND ? != '')
                  OR isbn_verified=0
              )""",
            (
                next_isbn13,
                next_isbn10,
                candidate["id"],
                next_isbn13,
                next_isbn10,
                next_isbn13,
                next_isbn10,
            ),
        )

def read_restore_epoch(con: sqlite3.Connection) -> int:
    try:
        found = con.execute(
            "SELECT value FROM settings WHERE key=?", (RESTORE_EPOCH_KEY,)
        ).fetchone()
    except sqlite3.OperationalError:
        return 0
    if not found:
        return 0
    try:
        return max(0, int(found[0]))
    except (TypeError, ValueError):
        return 0


def current_restore_epoch() -> int:
    db_path = profile_database_path()
    if not db_path.is_file():
        return recorded_restore_epoch(db_path)
    with connect() as con:
        return read_restore_epoch(con)


@contextmanager
def bind_restore_epoch(epoch: int | None = None):
    target_path = profile_database_path()
    existing = bound_restore_epoch(target_path)
    if epoch is None and existing is not None:
        yield existing
        return
    resolved = current_restore_epoch() if epoch is None else max(0, int(epoch))
    with restore_epoch_scope(resolved, target_path):
        yield resolved


@contextmanager
def bind_request_restore_epoch(path: str | Path | None = None):
    target_path = Path(path) if path is not None else profile_database_path()
    existing = active_restore_epoch_binding(target_path)
    if existing is not None:
        yield existing
        return
    with restore_epoch_latch_scope(
        generation=profile_restore_generation(target_path),
        path=target_path,
    ) as binding:
        yield binding


def _verify_active_write_context(path: str | Path | None = None) -> None:
    resolved_path = str(Path(path) if path is not None else profile_database_path())
    claim = _ACTIVE_JOB_CLAIM.get()
    if (
        claim is not None
        and resolved_path == claim.db_path
        and not restore_fence_bypassed()
    ):
        if (
            claim.generation is not None
            and profile_restore_generation(resolved_path) != claim.generation
        ):
            actual_epoch = recorded_restore_epoch(resolved_path)
            raise RestoreEpochError(
                f"Profile restore generation changed during operation (epoch -> {actual_epoch})"
            )
        if claim.epoch is not None:
            recorded = recorded_restore_epoch(resolved_path)
            if recorded > claim.epoch:
                raise RestoreEpochError(
                    f"Profile restore epoch changed ({claim.epoch} -> {recorded})"
                )
    stage = _CURRENT_WRITE_STAGE.get()
    if stage is not None and stage.cancelled.is_set():
        raise JobClaimError("Active write stage was cancelled before publication")
    if claim is None:
        return
    if claim.cancelled.is_set():
        if claim.lease_lost.is_set():
            raise JobClaimError(
                f"Job {claim.job_id} lost its lease before publication"
            )
        raise JobClaimError(f"Job {claim.job_id} was cancelled before publication")
    if claim.closed.is_set():
        raise JobClaimError(
            f"Job {claim.job_id} is no longer active before publication"
        )


def verify_restore_fence(
    path: str | Path | None = None, *, for_write: bool = False
) -> None:
    resolved_path = Path(path) if path is not None else profile_database_path()
    if database_lock(resolved_path).is_deleted:
        raise ProfileDeletedError("Profile has been deleted")
    if restore_fence_bypassed():
        return
    binding = active_restore_epoch_binding(resolved_path)
    if binding is not None:
        if (
            (for_write or binding.epoch is not None)
            and binding.generation is not None
            and profile_restore_generation(resolved_path) != binding.generation
        ):
            actual_epoch = recorded_restore_epoch(resolved_path)
            raise RestoreEpochError(
                f"Profile restore generation changed during operation (epoch -> {actual_epoch})"
            )
        if binding.epoch is not None:
            recorded = recorded_restore_epoch(resolved_path)
            if recorded > binding.epoch:
                raise RestoreEpochError(
                    f"Profile restore epoch changed ({binding.epoch} -> {recorded})"
                )
    if for_write:
        _verify_active_write_context(resolved_path)


def verify_connection_restore_fence(
    con: sqlite3.Connection,
    path: str | Path | None = None,
    *,
    for_write: bool = False,
) -> None:
    resolved_path = Path(path) if path is not None else profile_database_path()
    if database_lock(resolved_path).is_deleted:
        raise ProfileDeletedError("Profile has been deleted")
    if restore_fence_bypassed():
        return
    binding = active_restore_epoch_binding(resolved_path)
    actual_epoch: int | None = None
    if binding is not None:
        actual_epoch = read_restore_epoch(con)
        if (
            (for_write or binding.epoch is not None)
            and binding.generation is not None
            and profile_restore_generation(resolved_path) != binding.generation
        ):
            raise RestoreEpochError(
                f"Profile restore generation changed during operation (epoch -> {actual_epoch})"
            )
        if binding.epoch is not None and actual_epoch != binding.epoch:
            raise RestoreEpochError(
                f"Profile restore epoch changed ({binding.epoch} -> {actual_epoch})"
            )
    if for_write:
        claim = _ACTIVE_JOB_CLAIM.get()
        if (
            claim is not None
            and str(resolved_path) == claim.db_path
            and claim.epoch is not None
        ):
            claim_actual_epoch = (
                actual_epoch if actual_epoch is not None else read_restore_epoch(con)
            )
            if claim_actual_epoch != claim.epoch:
                raise RestoreEpochError(
                    f"Profile restore epoch changed ({claim.epoch} -> {claim_actual_epoch})"
                )
        _verify_active_write_context(resolved_path)
    if binding is not None and (
        for_write
        or binding.generation is None
        or profile_restore_generation(resolved_path) == binding.generation
    ):
        assert actual_epoch is not None
        binding.epoch = actual_epoch


def fenced_async(fn):
    @functools.wraps(fn)
    async def wrapper(*args, **kwargs):
        with bind_request_restore_epoch():
            return await fn(*args, **kwargs)

    return wrapper


def scheduler_fenced(*, default=None):
    def decorator(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            with database_lock().scheduler_guard() as can_schedule:
                if not can_schedule:
                    return default() if callable(default) else default
                with bind_request_restore_epoch():
                    return fn(*args, **kwargs)

        return wrapper

    return decorator


@contextmanager
def transaction():
    db_path = profile_database_path()
    verify_restore_fence(db_path, for_write=True)
    con = connect()
    try:
        con.execute("BEGIN IMMEDIATE")
        binding = active_restore_epoch_binding(db_path)
        if not restore_fence_bypassed():
            _verify_active_write_context(db_path)
            claim = _ACTIVE_JOB_CLAIM.get()
            if (
                claim is not None
                and str(db_path) == claim.db_path
                and claim.epoch is not None
            ):
                claim_actual_epoch = read_restore_epoch(con)
                if claim_actual_epoch != claim.epoch:
                    raise RestoreEpochError(
                        f"Profile restore epoch changed ({claim.epoch} -> {claim_actual_epoch})"
                    )
        if binding is not None:
            actual_epoch = read_restore_epoch(con)
            if (
                binding.generation is not None
                and profile_restore_generation(db_path) != binding.generation
            ):
                raise RestoreEpochError(
                    f"Profile restore generation changed during operation (epoch -> {actual_epoch})"
                )
            if binding.epoch is not None and actual_epoch != binding.epoch:
                raise RestoreEpochError(
                    f"Profile restore epoch changed ({binding.epoch} -> {actual_epoch})"
                )
            binding.epoch = actual_epoch
        yield con
        if not restore_fence_bypassed():
            _verify_active_write_context(db_path)
            claim = _ACTIVE_JOB_CLAIM.get()
            if (
                claim is not None
                and str(db_path) == claim.db_path
                and claim.epoch is not None
            ):
                claim_actual_epoch = read_restore_epoch(con)
                if claim_actual_epoch != claim.epoch:
                    raise RestoreEpochError(
                        f"Profile restore epoch changed ({claim.epoch} -> {claim_actual_epoch})"
                    )
        if binding is not None:
            actual_epoch = read_restore_epoch(con)
            if (
                binding.generation is not None
                and profile_restore_generation(db_path) != binding.generation
            ):
                raise RestoreEpochError(
                    f"Profile restore generation changed during operation (epoch -> {actual_epoch})"
                )
            if binding.epoch is not None and actual_epoch != binding.epoch:
                raise RestoreEpochError(
                    f"Profile restore epoch changed ({binding.epoch} -> {actual_epoch})"
                )
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()
        try:
            _restrict_database_files()
        except OSError:
            LOGGER.warning(
                "Could not restrict database file permissions after transaction",
                exc_info=True,
            )


def persist_metadata_field_provenance(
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
    """Persist bounded, field-specific catalog attribution for stored values."""

    if field not in {"description", "genres", "cover_url", "release_date"}:
        return 0
    provenance = item.get("_metadata_provenance") or item.get("metadata_provenance") or {}
    fields = provenance.get("fields", {}) if isinstance(provenance, dict) else {}
    field_info = fields.get(field, {}) if isinstance(fields, dict) else {}
    sources = field_info.get("sources") if isinstance(field_info, dict) else None
    if not isinstance(sources, list):
        sources = [field_info] if isinstance(field_info, dict) and field_info else []
    if not sources:
        provider_key = "cover" if field == "cover_url" else field
        provider = item.get(f"_{provider_key}_provider") or item.get(f"{provider_key}_provider") or ""
        provider_id = item.get(f"_{provider_key}_provider_id") or item.get(f"{provider_key}_provider_id") or ""
        if provider or default_provider:
            sources = [{"provider": provider or default_provider, "provider_id": provider_id or default_provider_id}]
    if not sources and default_provider:
        sources = [{"provider": default_provider, "provider_id": default_provider_id}]

    payloads = provenance.get("source_payloads", []) if isinstance(provenance, dict) else []
    now = datetime.now(UTC).isoformat(timespec="microseconds")
    written = 0
    seen = set()
    for source in sources:
        if not isinstance(source, dict):
            continue
        provider = str(source.get("provider") or default_provider or "")[:100]
        provider_id = str(source.get("provider_id") or default_provider_id or "")[:500]
        if not provider or (provider, provider_id) in seen:
            continue
        seen.add((provider, provider_id))
        source_payload = {}
        if isinstance(payloads, list):
            for candidate in payloads:
                if (
                    isinstance(candidate, dict)
                    and candidate.get("provider") == provider
                    and str(candidate.get("provider_id") or "") == provider_id
                ):
                    source_payload = candidate.get("payload") if isinstance(candidate.get("payload"), dict) else {}
                    break
        confidence = source.get("confidence", source.get("identity_quality_score", default_confidence))
        try:
            confidence = max(0.0, min(1.0, float(confidence)))
        except (TypeError, ValueError):
            confidence = float(default_confidence)
        bounded: dict[str, object] = {
            "field": field,
            "field_provenance": source,
            "payload": source_payload,
            "fetched_at": provenance.get("fetched_at", "") if isinstance(provenance, dict) else "",
        }
        cover_url_value = ""
        if field == "cover_url":
            cover_url_value = str(
                item.get("cover_url")
                or source.get("cover_url")
                or (source_payload.get("cover_url") if isinstance(source_payload, dict) else "")
                or ""
            ).strip()
            if cover_url_value:
                bounded["cover_url"] = cover_url_value
        encoded = json.dumps(bounded, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        if len(encoded.encode("utf-8")) > METADATA_PROVENANCE_MAX_BYTES:
            truncated_payload: dict[str, object] = {
                "field": field,
                "provider": provider,
                "provider_id": provider_id,
                "truncated": True,
            }
            if cover_url_value:
                truncated_payload["cover_url"] = cover_url_value
            encoded = json.dumps(
                truncated_payload,
                ensure_ascii=False,
                separators=(",", ":"),
            )
        con.execute(
            """INSERT INTO metadata_field_provenance(
                entity_type,entity_id,field,provider,provider_id,confidence,
                source_payload,verified_at
            ) VALUES(?,?,?,?,?,?,?,?)
            ON CONFLICT(entity_type,entity_id,field,provider,provider_id) DO UPDATE SET
                confidence=excluded.confidence,source_payload=excluded.source_payload,
                verified_at=excluded.verified_at""",
            (entity_type, entity_id, field, provider, provider_id, confidence, encoded, now),
        )
        written += 1
    return written


_SQLITE_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _quote_sqlite_ident(name: str) -> str:
    if not _SQLITE_IDENT_RE.fullmatch(name):
        raise sqlite3.DatabaseError(f"Unsafe SQLite identifier in schema migration: {name!r}")
    return f'"{name}"'


def _rebuild_goodreads_shelf_items_migration(con: sqlite3.Connection) -> None:
    """Rebuild goodreads_shelf_items with neutral 'legacy' provenance while preserving extra columns."""

    table_info = con.execute("PRAGMA table_info(goodreads_shelf_items)").fetchall()
    existing_names = {str(col[1]) for col in table_info}
    core_columns = {
        "id",
        "shelf",
        "source",
        "title",
        "author",
        "isbn",
        "openlibrary_work_id",
        "added_at",
        "updated_at",
    }
    extra_cols = [col for col in table_info if str(col[1]) not in core_columns]
    extra_ddls = []
    extra_quoted = []
    extra_conflict_updates = []
    for col in extra_cols:
        col_name = str(col[1])
        col_type = str(col[2] or "").strip()
        notnull = bool(col[3])
        dflt_value = col[4]
        qname = _quote_sqlite_ident(col_name)
        parts = [qname]
        if col_type:
            parts.append(col_type)
        if notnull:
            parts.append("NOT NULL")
        if dflt_value is not None:
            parts.append(f"DEFAULT {dflt_value}")
        extra_ddls.append(" ".join(parts))
        extra_quoted.append(qname)
        extra_conflict_updates.append(
            f"{qname}=COALESCE(NULLIF(excluded.{qname}, ''), goodreads_shelf_items_v2.{qname}, excluded.{qname})"
        )

    canonical_index_names = {
        "idx_goodreads_shelf_items_shelf",
        "idx_goodreads_shelf_items_source_shelf",
        "idx_goodreads_shelf_items_title_author",
    }
    extra_index_sqls = [
        str(idx_row[1])
        for idx_row in con.execute(
            "SELECT name, sql FROM sqlite_master "
            "WHERE type='index' AND tbl_name='goodreads_shelf_items' AND sql IS NOT NULL"
        ).fetchall()
        if str(idx_row[0]) not in canonical_index_names
    ]

    extra_ddl_clause = (
        ",\n            " + ",\n            ".join(extra_ddls) if extra_ddls else ""
    )
    existing_table_sql_row = con.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='goodreads_shelf_items'"
    ).fetchone()
    existing_table_sql = str(existing_table_sql_row[0] or "") if existing_table_sql_row else ""
    is_multi_tracker_schema = (
        "'bookwyrm_csv'" in existing_table_sql or "'did-not-finish'" in existing_table_sql
    )
    allowed_shelves = (
        GOODREADS_SHELF_NAMES
        if is_multi_tracker_schema
        else ("to-read", "currently-reading")
    )
    allowed_sources = (
        GOODREADS_SHELF_SOURCES
        if is_multi_tracker_schema
        else ("goodreads_csv", "goodreads_rss", "storygraph_csv", "legacy")
    )
    allowed_shelves_sql = ", ".join(f"'{name}'" for name in allowed_shelves)
    allowed_sources_sql = ", ".join(f"'{name}'" for name in allowed_sources)
    con.execute("DROP TABLE IF EXISTS goodreads_shelf_items_v2")
    con.execute(
        f"""
        CREATE TABLE goodreads_shelf_items_v2 (
            id INTEGER PRIMARY KEY,
            shelf TEXT NOT NULL CHECK(shelf IN ({allowed_shelves_sql})),
            source TEXT NOT NULL DEFAULT 'goodreads_csv' CHECK(source IN ({allowed_sources_sql})),
            title TEXT NOT NULL,
            author TEXT NOT NULL,
            isbn TEXT,
            openlibrary_work_id TEXT,
            added_at TEXT,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP{extra_ddl_clause},
            UNIQUE(source, title, author)
        )
        """
    )

    has_source = "source" in existing_names
    inner_cols = ["shelf"]
    if has_source:
        inner_cols.append("source")
    inner_cols.extend(
        ["title", "author", "isbn", "openlibrary_work_id", "added_at", "updated_at", *extra_quoted]
    )
    outer_select_cols = [
        "shelf",
        (
            f"CASE WHEN source IN ({allowed_sources_sql}) THEN source ELSE 'legacy' END"
            if has_source
            else "'legacy'"
        ),
        "title",
        "author",
        "isbn",
        "openlibrary_work_id",
        "added_at",
        "updated_at",
        *extra_quoted,
    ]
    target_cols = [
        "shelf",
        "source",
        "title",
        "author",
        "isbn",
        "openlibrary_work_id",
        "added_at",
        "updated_at",
        *extra_quoted,
    ]
    conflict_updates = [
        "shelf=excluded.shelf",
        "isbn=COALESCE(excluded.isbn, goodreads_shelf_items_v2.isbn)",
        "openlibrary_work_id=COALESCE(NULLIF(excluded.openlibrary_work_id, ''), goodreads_shelf_items_v2.openlibrary_work_id)",
        "added_at=COALESCE(excluded.added_at, goodreads_shelf_items_v2.added_at)",
        "updated_at=excluded.updated_at",
        *extra_conflict_updates,
    ]
    con.execute(
        f"""
        INSERT INTO goodreads_shelf_items_v2({", ".join(target_cols)})
        SELECT {", ".join(outer_select_cols)}
        FROM (
            SELECT {", ".join(inner_cols)}
            FROM goodreads_shelf_items
            ORDER BY updated_at ASC, id ASC
            LIMIT -1
        )
        WHERE 1=1
        ON CONFLICT(source, title, author) DO UPDATE SET
            {", ".join(conflict_updates)}
        """
    )
    con.execute("DROP INDEX IF EXISTS idx_goodreads_shelf_items_shelf")
    con.execute("DROP INDEX IF EXISTS idx_goodreads_shelf_items_source_shelf")
    con.execute("DROP INDEX IF EXISTS idx_goodreads_shelf_items_title_author")
    con.execute("DROP TABLE goodreads_shelf_items")
    con.execute("ALTER TABLE goodreads_shelf_items_v2 RENAME TO goodreads_shelf_items")
    con.execute(
        "CREATE INDEX idx_goodreads_shelf_items_shelf "
        "ON goodreads_shelf_items(shelf, updated_at DESC)"
    )
    con.execute(
        "CREATE INDEX idx_goodreads_shelf_items_source_shelf "
        "ON goodreads_shelf_items(source, shelf)"
    )
    con.execute(
        "CREATE INDEX idx_goodreads_shelf_items_title_author "
        "ON goodreads_shelf_items(title, author)"
    )
    for index_sql in extra_index_sqls:
        con.execute(index_sql)
    existing_tables = {
        str(item[0])
        for item in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    }
    if "candidates" in existing_tables and "candidate_quality" in existing_tables:
        from .quality import DYNAMIC_OVERLAP_FLAGS, _parse_flags_list, intrinsic_local_rejection_flags

        cand_cols = {
            str(col[1])
            for col in con.execute("PRAGMA table_info(candidates)").fetchall()
        }
        isbn13_col = "c.isbn13" if "isbn13" in cand_cols else "''"
        isbn10_col = "c.isbn10" if "isbn10" in cand_cols else "''"
        genres_col = "c.genres" if "genres" in cand_cols else "'[]'"
        source_url_col = "c.source_url" if "source_url" in cand_cols else "''"
        for hidden_item in con.execute(
            f"""
            SELECT c.id, c.title, c.author,
                   {source_url_col} AS source_url,
                   {isbn13_col} AS isbn13,
                   {isbn10_col} AS isbn10,
                   {genres_col} AS genres,
                   q.quality_status, q.flags_json
            FROM candidates c
            LEFT JOIN candidate_quality q ON q.candidate_id = c.id
            WHERE c.status = 'hidden'
              AND COALESCE(q.quality_status, '') != 'rejected'
            """
        ).fetchall():
            item_dict = {
                "id": hidden_item[0],
                "title": hidden_item[1],
                "author": hidden_item[2],
                "source_url": hidden_item[3],
                "isbn13": hidden_item[4],
                "isbn10": hidden_item[5],
                "genres": hidden_item[6],
                "quality_status": hidden_item[7],
                "flags_json": hidden_item[8],
            }
            local_reject = intrinsic_local_rejection_flags(item_dict)
            if local_reject:
                merged = [
                    flag
                    for flag in _parse_flags_list(item_dict["flags_json"])
                    if flag not in DYNAMIC_OVERLAP_FLAGS
                ]
                for flag in local_reject:
                    if flag not in merged:
                        merged.append(flag)
                con.execute(
                    "INSERT INTO candidate_quality("
                    "candidate_id, quality_status, quality_score, flags_json, updated_at"
                    ") VALUES(?, 'rejected', 0, ?, CURRENT_TIMESTAMP) "
                    "ON CONFLICT(candidate_id) DO UPDATE SET "
                    "quality_status='rejected', quality_score=0, "
                    "flags_json=excluded.flags_json, updated_at=CURRENT_TIMESTAMP",
                    (int(item_dict["id"]), json.dumps(merged, separators=(",", ":"))),
                )
    con.execute(
        """
        UPDATE candidates
        SET status=CASE
                WHEN EXISTS (
                    SELECT 1 FROM candidate_quality q
                    WHERE q.candidate_id = candidates.id
                      AND q.quality_status = 'rejected'
                ) THEN 'rejected'
                ELSE 'new'
            END,
            score=0, explanation='[]', score_batch_id=NULL, updated_at=CURRENT_TIMESTAMP
        WHERE status='hidden'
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
        """
    )


GOODREADS_SHELF_NAMES = (
    "to-read",
    "currently-reading",
    "did-not-finish",
)
GOODREADS_SHELF_SOURCES = (
    "goodreads_csv",
    "goodreads_rss",
    "storygraph_csv",
    "bookwyrm_csv",
    "calibre_csv",
    "openlibrary_csv",
    "openreads_csv",
    "librarything_tsv",
    "hardcover_csv",
    "fable_csv",
    "custom_csv",
    "calibre_db",
    "epub_metadata",
    "libby_timeline",
    "legacy",
)


def _widen_goodreads_shelf_items_multi_tracker_migration(con: sqlite3.Connection) -> None:
    """Widen goodreads_shelf_items source and shelf constraints across supported trackers while preserving rows, extra columns, and indexes."""

    allowed_shelves_sql = "(" + ", ".join(f"'{item}'" for item in GOODREADS_SHELF_NAMES) + ")"
    allowed_sources_sql = "(" + ", ".join(f"'{item}'" for item in GOODREADS_SHELF_SOURCES) + ")"

    table_exists = con.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='goodreads_shelf_items'"
    ).fetchone()
    if table_exists is None:
        con.execute(
            f"""
            CREATE TABLE goodreads_shelf_items (
                id INTEGER PRIMARY KEY,
                shelf TEXT NOT NULL CHECK(shelf IN {allowed_shelves_sql}),
                source TEXT NOT NULL DEFAULT 'goodreads_csv' CHECK(source IN {allowed_sources_sql}),
                title TEXT NOT NULL,
                author TEXT NOT NULL,
                isbn TEXT,
                openlibrary_work_id TEXT,
                added_at TEXT,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                additional_authors TEXT NOT NULL DEFAULT '',
                UNIQUE(source, title, author)
            )
            """
        )
        con.execute(
            "CREATE INDEX IF NOT EXISTS idx_goodreads_shelf_items_shelf "
            "ON goodreads_shelf_items(shelf, updated_at DESC)"
        )
        con.execute(
            "CREATE INDEX IF NOT EXISTS idx_goodreads_shelf_items_source_shelf "
            "ON goodreads_shelf_items(source, shelf)"
        )
        con.execute(
            "CREATE INDEX IF NOT EXISTS idx_goodreads_shelf_items_title_author "
            "ON goodreads_shelf_items(title, author)"
        )
        return

    table_info = con.execute("PRAGMA table_info(goodreads_shelf_items)").fetchall()
    existing_names = {str(col[1]) for col in table_info}
    core_columns = {
        "id",
        "shelf",
        "source",
        "title",
        "author",
        "isbn",
        "openlibrary_work_id",
        "added_at",
        "updated_at",
    }
    extra_cols = [col for col in table_info if str(col[1]) not in core_columns]
    extra_ddls = []
    extra_quoted = []
    extra_conflict_updates = []
    for col in extra_cols:
        col_name = str(col[1])
        col_type = str(col[2] or "").strip()
        notnull = bool(col[3])
        dflt_value = col[4]
        qname = _quote_sqlite_ident(col_name)
        parts = [qname]
        if col_type:
            parts.append(col_type)
        if notnull:
            parts.append("NOT NULL")
        if dflt_value is not None:
            parts.append(f"DEFAULT {dflt_value}")
        extra_ddls.append(" ".join(parts))
        extra_quoted.append(qname)
        extra_conflict_updates.append(
            f"{qname}=COALESCE(NULLIF(excluded.{qname}, ''), goodreads_shelf_items_v3.{qname}, excluded.{qname})"
        )
    if "additional_authors" not in existing_names:
        extra_ddls.append('"additional_authors" TEXT NOT NULL DEFAULT \'\'')

    canonical_index_names = {
        "idx_goodreads_shelf_items_shelf",
        "idx_goodreads_shelf_items_source_shelf",
        "idx_goodreads_shelf_items_title_author",
    }
    extra_index_sqls = [
        str(idx_row[1])
        for idx_row in con.execute(
            "SELECT name, sql FROM sqlite_master "
            "WHERE type='index' AND tbl_name='goodreads_shelf_items' AND sql IS NOT NULL"
        ).fetchall()
        if str(idx_row[0]) not in canonical_index_names
    ]

    extra_ddl_clause = (
        ",\n            " + ",\n            ".join(extra_ddls) if extra_ddls else ""
    )
    con.execute("DROP TABLE IF EXISTS goodreads_shelf_items_v3")
    con.execute(
        f"""
        CREATE TABLE goodreads_shelf_items_v3 (
            id INTEGER PRIMARY KEY,
            shelf TEXT NOT NULL CHECK(shelf IN {allowed_shelves_sql}),
            source TEXT NOT NULL DEFAULT 'goodreads_csv' CHECK(source IN {allowed_sources_sql}),
            title TEXT NOT NULL,
            author TEXT NOT NULL,
            isbn TEXT,
            openlibrary_work_id TEXT,
            added_at TEXT,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP{extra_ddl_clause},
            UNIQUE(source, title, author)
        )
        """
    )

    has_source = "source" in existing_names
    inner_cols = ["id", "shelf"]
    if has_source:
        inner_cols.append("source")
    inner_cols.extend(
        ["title", "author", "isbn", "openlibrary_work_id", "added_at", "updated_at", *extra_quoted]
    )
    outer_select_cols = [
        "id",
        "shelf",
        (
            f"CASE WHEN source IN {allowed_sources_sql} THEN source ELSE 'legacy' END"
            if has_source
            else "'legacy'"
        ),
        "title",
        "author",
        "isbn",
        "openlibrary_work_id",
        "added_at",
        "updated_at",
        *extra_quoted,
    ]
    target_cols = [
        "id",
        "shelf",
        "source",
        "title",
        "author",
        "isbn",
        "openlibrary_work_id",
        "added_at",
        "updated_at",
        *extra_quoted,
    ]
    conflict_updates = [
        "shelf=excluded.shelf",
        "isbn=COALESCE(excluded.isbn, goodreads_shelf_items_v3.isbn)",
        "openlibrary_work_id=COALESCE(NULLIF(excluded.openlibrary_work_id, ''), goodreads_shelf_items_v3.openlibrary_work_id)",
        "added_at=COALESCE(excluded.added_at, goodreads_shelf_items_v3.added_at)",
        "updated_at=excluded.updated_at",
        *extra_conflict_updates,
    ]
    con.execute(
        f"""
        INSERT INTO goodreads_shelf_items_v3({", ".join(target_cols)})
        SELECT {", ".join(outer_select_cols)}
        FROM (
            SELECT {", ".join(inner_cols)}
            FROM goodreads_shelf_items
            WHERE shelf IN {allowed_shelves_sql}
            ORDER BY updated_at ASC, id ASC
            LIMIT -1
        )
        WHERE 1=1
        ON CONFLICT(source, title, author) DO UPDATE SET
            {", ".join(conflict_updates)}
        """
    )
    con.execute("DROP INDEX IF EXISTS idx_goodreads_shelf_items_shelf")
    con.execute("DROP INDEX IF EXISTS idx_goodreads_shelf_items_source_shelf")
    con.execute("DROP INDEX IF EXISTS idx_goodreads_shelf_items_title_author")
    con.execute("DROP TABLE goodreads_shelf_items")
    con.execute("ALTER TABLE goodreads_shelf_items_v3 RENAME TO goodreads_shelf_items")
    con.execute(
        "CREATE INDEX idx_goodreads_shelf_items_shelf "
        "ON goodreads_shelf_items(shelf, updated_at DESC)"
    )
    con.execute(
        "CREATE INDEX idx_goodreads_shelf_items_source_shelf "
        "ON goodreads_shelf_items(source, shelf)"
    )
    con.execute(
        "CREATE INDEX idx_goodreads_shelf_items_title_author "
        "ON goodreads_shelf_items(title, author)"
    )
    for index_sql in extra_index_sqls:
        con.execute(index_sql)


def _normalize_stored_rfc2822_date(value: object) -> str | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    if re.fullmatch(r"\d{4}", raw) or re.fullmatch(
        r"(\d{4})[-/](0[1-9]|1[0-2])", raw
    ):
        return None
    try:
        datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return None
    except ValueError:
        pass
    try:
        datetime.strptime(raw, "%Y/%m/%d")
        return None
    except ValueError:
        pass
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
    normalized = (
        utc_dt.date().isoformat()
        if (
            parsed.hour == 0
            and parsed.minute == 0
            and parsed.second == 0
            and parsed.microsecond == 0
        )
        else utc_dt.isoformat()
    )
    return normalized if normalized != value else None


def _repair_goodreads_rss_state_migration(con: sqlite3.Connection) -> None:
    """Normalize stored RFC 2822 dates, clear fabricated RSS outcomes, and queue rescoring."""

    from .learning import (
        READ_OUTCOME_LABEL_KINDS,
        _event_rated_at,
        _normalized_read_rating,
        _read_time,
        attribute_read_outcomes,
        record_event_in_connection,
        utc_now,
    )

    def _outcome_snapshot() -> list[tuple]:
        return [
            (
                int(item["id"]),
                item["impression_id"],
                int(item["event_id"]),
                item["read_id"],
                float(item["label"]),
                str(item["label_kind"]),
                float(item["confidence"]),
            )
            for item in con.execute(
                "SELECT id, impression_id, event_id, read_id, label, label_kind, confidence "
                "FROM recommendation_outcomes ORDER BY id"
            ).fetchall()
        ]

    previous_row_factory = con.row_factory
    con.row_factory = sqlite3.Row
    try:
        outcomes_before = _outcome_snapshot()

        read_updates: list[tuple[str, int]] = []
        for item in con.execute(
            "SELECT id, read_at FROM reads "
            "WHERE read_at IS NOT NULL AND TRIM(read_at) != '' "
            "ORDER BY id"
        ).fetchall():
            normalized = _normalize_stored_rfc2822_date(item["read_at"])
            if normalized is not None:
                read_updates.append((normalized, int(item["id"])))
        if read_updates:
            con.executemany(
                "UPDATE reads SET read_at = ? WHERE id = ?",
                read_updates,
            )

        has_shelf_table = (
            con.execute(
                "SELECT 1 FROM sqlite_master "
                "WHERE type = 'table' AND name = 'goodreads_shelf_items'"
            ).fetchone()
            is not None
        )
        if has_shelf_table:
            shelf_updates: list[tuple[str, int]] = []
            for item in con.execute(
                "SELECT id, added_at FROM goodreads_shelf_items "
                "WHERE added_at IS NOT NULL AND TRIM(added_at) != '' "
                "ORDER BY id"
            ).fetchall():
                normalized = _normalize_stored_rfc2822_date(item["added_at"])
                if normalized is not None:
                    shelf_updates.append((normalized, int(item["id"])))
            if shelf_updates:
                con.executemany(
                    "UPDATE goodreads_shelf_items SET added_at = ? WHERE id = ?",
                    shelf_updates,
                )

        label_placeholders = ",".join("?" for _ in READ_OUTCOME_LABEL_KINDS)
        outcome_event_ids = {
            int(item["event_id"])
            for item in con.execute(
                f"SELECT DISTINCT event_id FROM recommendation_outcomes "
                f"WHERE label_kind IN ({label_placeholders})",
                READ_OUTCOME_LABEL_KINDS,
            ).fetchall()
            if item["event_id"] is not None
        }

        reads_by_id = {
            int(item["id"]): dict(item)
            for item in con.execute("SELECT * FROM reads ORDER BY id").fetchall()
        }
        undated_rss_read_ids: list[int] = []
        for read_id, read_row in reads_by_id.items():
            read_source = str(read_row.get("source") or "").strip().casefold()
            read_time, _ = _read_time(read_row.get("read_at"))
            if read_source == "goodreads_rss" and read_time is None:
                undated_rss_read_ids.append(read_id)

        retracted_event_ids: set[int] = set()
        for read_id in undated_rss_read_ids:
            read_row = reads_by_id[read_id]
            linked_events = [
                dict(item)
                for item in con.execute(
                    """
                    SELECT id, event_key, run_id, candidate_id, value, source, occurred_at, metadata
                    FROM recommendation_events
                    WHERE event_type = 'read'
                      AND event_key NOT GLOB 'manual-read:*'
                      AND (
                          event_key = printf('read:%08d', ?)
                          OR event_key GLOB printf('read:%08d:*', ?)
                          OR id IN (
                              SELECT o.event_id FROM recommendation_outcomes o
                              WHERE o.read_id = ?
                          )
                      )
                    ORDER BY id
                    """,
                    (read_id, read_id, read_id),
                ).fetchall()
            ]
            read_value = _normalized_read_rating(read_row.get("rating"))
            occurred_at = (
                read_row.get("read_at") or read_row.get("created_at") or utc_now()
            )
            for ev in linked_events:
                ev_id = int(ev["id"])
                if ev["run_id"] is None and ev_id not in outcome_event_ids:
                    continue
                metadata: dict[str, object] = {
                    "read_source": str(read_row.get("source") or "goodreads_rss")[:32],
                    "time_precision": "timestamp",
                }
                rated_at = _event_rated_at(ev.get("metadata"))
                if rated_at and read_value is not None:
                    metadata["rated_at"] = rated_at
                record_event_in_connection(
                    con,
                    event_key=str(ev["event_key"]),
                    candidate_id=int(ev["candidate_id"]),
                    event_type="read",
                    run_id=None,
                    value=read_value,
                    source=str(ev.get("source") or "read_import"),
                    metadata=metadata,
                    occurred_at=str(occurred_at),
                    clear_read_outcome=True,
                )
                retracted_event_ids.add(ev_id)
            con.execute(
                f"DELETE FROM recommendation_outcomes "
                f"WHERE read_id = ? AND label_kind IN ({label_placeholders})",
                (read_id, *READ_OUTCOME_LABEL_KINDS),
            )

        has_rss_reads = any(
            str(read_row.get("source") or "").strip().casefold() == "goodreads_rss"
            for read_row in reads_by_id.values()
        )
        orphan_retracted = False
        orphan_rss_events = [
            dict(item)
            for item in con.execute(
                "SELECT id, event_key, run_id, candidate_id, value, source, occurred_at, metadata "
                "FROM recommendation_events "
                "WHERE event_type = 'read' AND event_key NOT GLOB 'manual-read:*' "
                "ORDER BY id"
            ).fetchall()
        ]
        for ev in orphan_rss_events:
            ev_id = int(ev["id"])
            if ev_id in retracted_event_ids:
                continue
            if ev["run_id"] is None and ev_id not in outcome_event_ids:
                continue
            try:
                parsed_meta = json.loads(ev.get("metadata") or "{}")
            except (TypeError, ValueError):
                parsed_meta = {}
            if not isinstance(parsed_meta, dict):
                continue
            if str(parsed_meta.get("read_source") or "").strip().casefold() != "goodreads_rss":
                continue
            parts = str(ev["event_key"]).split(":")
            linked_read = (
                reads_by_id.get(int(parts[1]))
                if len(parts) >= 2 and parts[0] == "read" and parts[1].isdigit()
                else None
            )
            if linked_read is not None and _read_time(linked_read.get("read_at"))[0] is not None:
                continue
            normalized_occ = _normalize_stored_rfc2822_date(ev.get("occurred_at"))
            occ_value = normalized_occ or str(ev.get("occurred_at") or utc_now())
            if linked_read is None and _read_time(occ_value)[0] is not None:
                continue
            retracted_meta = dict(parsed_meta)
            retracted_meta["read_source"] = "goodreads_rss"
            record_event_in_connection(
                con,
                event_key=str(ev["event_key"]),
                candidate_id=int(ev["candidate_id"]),
                event_type="read",
                run_id=None,
                value=ev["value"],
                source=str(ev.get("source") or "read_import"),
                metadata=retracted_meta,
                occurred_at=occ_value,
                clear_read_outcome=True,
            )
            orphan_retracted = True

        if read_updates or has_rss_reads or retracted_event_ids or orphan_retracted:
            attribute_read_outcomes(con)
        outcomes_after = _outcome_snapshot()

        if outcomes_before != outcomes_after:
            con.execute(
                """
                INSERT INTO jobs(id, kind, status)
                SELECT 'migration-43-score-' || lower(hex(randomblob(8))), 'score', 'queued'
                WHERE NOT EXISTS (
                    SELECT 1 FROM jobs
                    WHERE kind = 'score' AND status IN ('queued', 'running')
                )
                """
            )
    finally:
        con.row_factory = previous_row_factory


def _repair_zero_read_ratings_migration(con: sqlite3.Connection) -> None:
    """Clear stored non-positive read ratings, resync read outcomes, and queue rescoring."""

    from .learning import sync_read_rating_in_connection

    previous_row_factory = con.row_factory
    con.row_factory = sqlite3.Row
    try:
        affected_ids = [
            int(item["id"])
            for item in con.execute(
                """
                SELECT r.id
                FROM reads r
                WHERE (r.rating IS NOT NULL AND r.rating <= 0)
                   OR EXISTS (
                       SELECT 1 FROM recommendation_events e
                       WHERE e.event_type = 'read'
                         AND e.value IS NOT NULL
                         AND e.value <= 0
                         AND (
                             e.event_key = printf('read:%08d', r.id)
                             OR e.event_key GLOB printf('read:%08d:*', r.id)
                             OR e.event_key GLOB printf('manual-read:*:%08d', r.id)
                             OR e.id IN (
                                 SELECT o.event_id FROM recommendation_outcomes o
                                 WHERE o.read_id = r.id
                             )
                         )
                   )
                ORDER BY r.id
                """
            ).fetchall()
        ]
        con.execute(
            "UPDATE reads SET rating = NULL WHERE rating IS NOT NULL AND rating <= 0"
        )
        for read_id in affected_ids:
            read_row = con.execute(
                "SELECT * FROM reads WHERE id = ?",
                (read_id,),
            ).fetchone()
            if read_row is not None:
                sync_read_rating_in_connection(con, dict(read_row))

        orphan_events = [
            dict(item)
            for item in con.execute(
                "SELECT id, event_key, run_id, candidate_id, source, occurred_at "
                "FROM recommendation_events "
                "WHERE event_type = 'read' AND value IS NOT NULL AND value <= 0 "
                "ORDER BY id"
            ).fetchall()
        ]
        if orphan_events:
            from .decision_evidence import archive_recommendation_event

            con.execute(
                "UPDATE recommendation_events SET value = NULL "
                "WHERE event_type = 'read' AND value IS NOT NULL AND value <= 0"
            )
            for ev in orphan_events:
                archive_recommendation_event(
                    con,
                    event_key=str(ev["event_key"]),
                    run_id=str(ev["run_id"]) if ev.get("run_id") is not None else None,
                    candidate_id=int(ev["candidate_id"]),
                    event_type="read",
                    value=None,
                    source=str(ev.get("source") or "read_import"),
                    occurred_at=str(ev.get("occurred_at") or ""),
                )

        if affected_ids or orphan_events:
            con.execute(
                """
                INSERT INTO jobs(id, kind, status)
                SELECT 'migration-34-score-' || lower(hex(randomblob(8))), 'score', 'queued'
                WHERE NOT EXISTS (
                    SELECT 1 FROM jobs
                    WHERE kind = 'score' AND status IN ('queued', 'running')
                )
                """
            )
    finally:
        con.row_factory = previous_row_factory


def purge_demo_reads(con: sqlite3.Connection) -> int:
    """Purge synthetic cold-start demo reads, derived evidence, and stale candidate status."""

    demo_rows = [
        dict(item)
        for item in con.execute(
            "SELECT * FROM reads WHERE source='demo' ORDER BY id"
        ).fetchall()
    ]
    orphan_demo_events = [
        dict(item)
        for item in con.execute(
            "SELECT id, event_key, run_id, candidate_id FROM recommendation_events "
            "WHERE event_type='read' AND json_valid(metadata) "
            "AND json_extract(metadata, '$.read_source')='demo'"
        ).fetchall()
    ]
    if not demo_rows and not orphan_demo_events:
        return 0

    from .decision_evidence import purge_recommendation_evidence
    from .identity import WorkIdentityIndex
    from .ingestion import (
        read_identity_rows_with_current_verified_work_ids,
        resolve_eligible_candidate_sources,
    )
    from .quality import (
        DYNAMIC_OVERLAP_FLAGS,
        _HIDDEN_USER_DISMISSAL_GUARD_SQL,
        _parse_flags_list,
        _projected_verified_identity_row,
        _strip_dynamic_flags,
        intrinsic_local_rejection_flags,
        is_intrinsically_rejected_candidate,
        reconcile_hidden_candidates,
    )

    demo_ids = [int(item["id"]) for item in demo_rows]
    real_rows = [
        dict(item)
        for item in con.execute(
            "SELECT * FROM reads WHERE source!='demo' ORDER BY id"
        ).fetchall()
    ]
    try:
        metadata_rows = [
            dict(item)
            for item in con.execute(
                "SELECT read_id,verified_work_id,identity_provider,identity_provider_id,identity_hash "
                "FROM read_metadata WHERE verified_work_id!=''"
            ).fetchall()
        ]
    except sqlite3.OperationalError:
        metadata_rows = []

    demo_id_set = set(demo_ids)
    demo_meta = [item for item in metadata_rows if int(item["read_id"]) in demo_id_set]
    real_meta = [item for item in metadata_rows if int(item["read_id"]) not in demo_id_set]
    demo_index = ReadIdentityIndex.from_reads(
        read_identity_rows_with_current_verified_work_ids(demo_rows, demo_meta)
    )
    real_index = ReadIdentityIndex.from_reads(
        read_identity_rows_with_current_verified_work_ids(real_rows, real_meta)
    )

    demo_linked_candidate_ids = {
        int(item["candidate_id"])
        for item in orphan_demo_events
        if item.get("candidate_id") is not None
    }
    demo_event_ids = {int(item["id"]) for item in orphan_demo_events}
    for start in range(0, len(demo_ids), 100):
        batch = demo_ids[start : start + 100]
        clauses = " OR ".join(
            "event_key = ? OR event_key GLOB ? OR event_key GLOB ? OR event_key GLOB ?"
            for _ in batch
        )
        params: list[str] = []
        for read_id in batch:
            params.append(f"read:{read_id:08d}")
            params.append(f"read:{read_id:08d}:*")
            params.append(f"manual-read:*:{read_id:08d}")
            params.append(f"attribution:read:{read_id:08d}:*")
        for event_row in con.execute(
            f"SELECT id, candidate_id FROM recommendation_events WHERE {clauses}",
            params,
        ).fetchall():
            demo_event_ids.add(int(event_row["id"]))
            if event_row["candidate_id"] is not None:
                demo_linked_candidate_ids.add(int(event_row["candidate_id"]))

    real_linked_candidate_ids = {
        int(event_row["candidate_id"])
        for event_row in con.execute(
            "SELECT id, candidate_id FROM recommendation_events WHERE event_type='read'"
        ).fetchall()
        if int(event_row["id"]) not in demo_event_ids
        and event_row["candidate_id"] is not None
    }

    available_quality_cols = {
        str(col[1])
        for col in con.execute("PRAGMA table_info(candidate_quality)").fetchall()
    }
    ol_expr = (
        "q.openlibrary_work_id"
        if "openlibrary_work_id" in available_quality_cols
        else "''"
    )
    verified_expr = (
        "COALESCE(q.isbn_verified, 0)"
        if "isbn_verified" in available_quality_cols
        else "0"
    )
    version_expr = (
        "COALESCE(q.audit_version, '')"
        if "audit_version" in available_quality_cols
        else "''"
    )
    read_candidates = [
        dict(item)
        for item in con.execute(
            f"SELECT c.*, {ol_expr} AS quality_openlibrary_work_id, "
            "q.work_id quality_work_id, q.provider quality_provider, "
            "q.provider_id AS quality_provider_id, "
            "q.isbn13 quality_isbn13, q.isbn10 quality_isbn10, "
            f"{verified_expr} AS quality_isbn_verified, "
            "q.flags_json AS quality_flags_json, "
            "COALESCE(q.quality_status, 'pending') AS quality_status, "
            f"{version_expr} AS quality_audit_version, "
            "COALESCE(s.enabled, 0) AS source_enabled "
            "FROM candidates c "
            "LEFT JOIN candidate_quality q ON q.candidate_id=c.id "
            "LEFT JOIN sources s ON s.id=c.source_id "
            f"WHERE c.status='read' OR (c.status='hidden' AND {_HIDDEN_USER_DISMISSAL_GUARD_SQL})"
        ).fetchall()
    ]
    eligible_source_ids = set(
        resolve_eligible_candidate_sources(read_candidates, con=con)
    )
    currently_reading_rows: list[dict[str, object]] = []
    try:
        for shelf_row in con.execute(
            "SELECT title, author, additional_authors, isbn, openlibrary_work_id "
            "FROM goodreads_shelf_items WHERE shelf IN ('currently-reading', 'did-not-finish')"
        ).fetchall():
            currently_reading_rows.append(dict(shelf_row))
    except sqlite3.OperationalError as exc:
        if "no such table: goodreads_shelf_items" not in str(exc).casefold():
            raise
    currently_reading_index = WorkIdentityIndex.from_items(currently_reading_rows)

    for cand in read_candidates:
        cid = int(cand["id"])
        projected_cand = _projected_verified_identity_row(cand)
        matched_demo = cid in demo_linked_candidate_ids or demo_index.matches(projected_cand)
        matched_real = cid in real_linked_candidate_ids or real_index.matches(projected_cand)
        if matched_demo and not matched_real:
            local_reject = intrinsic_local_rejection_flags(cand)
            if is_intrinsically_rejected_candidate(cand, check_local_defects=True):
                con.execute(
                    "UPDATE candidates SET status='rejected', score=0, explanation='[]', "
                    "score_batch_id=NULL, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (cid,),
                )
                merged_reject = [
                    flag
                    for flag in _parse_flags_list(cand.get("quality_flags_json"))
                    if flag not in DYNAMIC_OVERLAP_FLAGS
                ]
                for flag in local_reject:
                    if flag not in merged_reject:
                        merged_reject.append(flag)
                encoded_reject = json.dumps(merged_reject, separators=(",", ":"))
                con.execute(
                    "INSERT INTO candidate_quality("
                    "candidate_id, quality_status, quality_score, flags_json, updated_at"
                    ") VALUES(?, 'rejected', 0, ?, CURRENT_TIMESTAMP) "
                    "ON CONFLICT(candidate_id) DO UPDATE SET "
                    "quality_status='rejected', quality_score=0, "
                    "flags_json=excluded.flags_json, updated_at=CURRENT_TIMESTAMP",
                    (cid, encoded_reject),
                )
                continue
            if currently_reading_index.matches(projected_cand):
                con.execute(
                    "UPDATE candidates SET status='hidden', score_batch_id=NULL, "
                    "updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (cid,),
                )
            elif (
                cid in eligible_source_ids
                and str(cand["quality_status"]) == "accepted"
                and float(cand.get("score") or 0) > 0
            ):
                con.execute(
                    "UPDATE candidates SET status='recommended', score_batch_id=NULL, "
                    "updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (cid,),
                )
            else:
                con.execute(
                    "UPDATE candidates SET status='new', score=0, explanation='[]', "
                    "score_batch_id=NULL, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (cid,),
                )
            stripped_flags = _strip_dynamic_flags(cand.get("quality_flags_json"))
            if stripped_flags != str(cand.get("quality_flags_json") or "[]"):
                con.execute(
                    "UPDATE candidate_quality SET flags_json=?, updated_at=CURRENT_TIMESTAMP "
                    "WHERE candidate_id=?",
                    (stripped_flags, cid),
                )

    orphan_run_ids = sorted(
        {str(item["run_id"]) for item in orphan_demo_events if item.get("run_id")}
    )
    if demo_ids or orphan_run_ids:
        purge_recommendation_evidence(
            con,
            read_ids=demo_ids,
            run_ids=orphan_run_ids,
            preserve_runs=True,
        )

    orphan_event_keys = sorted(
        {str(item["event_key"]) for item in orphan_demo_events if item.get("event_key")}
    )
    for start in range(0, len(orphan_event_keys), 400):
        batch = orphan_event_keys[start : start + 400]
        marks = ",".join("?" for _ in batch)
        con.execute(
            "DELETE FROM recommendation_outcomes WHERE event_id IN ("
            f"SELECT id FROM recommendation_events WHERE event_key IN ({marks}))",
            batch,
        )
        con.execute(
            f"DELETE FROM recommendation_evidence_outcomes WHERE event_key IN ({marks})",
            batch,
        )
        con.execute(
            f"DELETE FROM recommendation_events WHERE event_key IN ({marks})",
            batch,
        )
        con.execute(
            f"DELETE FROM recommendation_evidence_events WHERE event_key IN ({marks})",
            batch,
        )

    has_custom_list_items = _table_exists(con, "custom_list_items")
    has_book_loans = _table_exists(con, "book_loans")
    affected_custom_list_ids: set[int] = set()

    for start in range(0, len(demo_ids), 400):
        batch = demo_ids[start : start + 400]
        marks = ",".join("?" for _ in batch)
        con.execute(
            f"DELETE FROM embeddings WHERE entity_type='read' AND entity_id IN ({marks})",
            batch,
        )
        con.execute(
            f"DELETE FROM association_evidence WHERE seed_read_id IN ({marks})",
            batch,
        )
        try:
            con.execute(f"DELETE FROM read_metadata WHERE read_id IN ({marks})", batch)
            con.execute(
                "DELETE FROM metadata_field_provenance "
                f"WHERE entity_type='read' AND entity_id IN ({marks})",
                batch,
            )
        except sqlite3.OperationalError:
            pass
        if has_custom_list_items:
            for list_row in con.execute(
                "SELECT DISTINCT list_id FROM custom_list_items "
                f"WHERE read_id IN ({marks})",
                batch,
            ).fetchall():
                affected_custom_list_ids.add(int(list_row["list_id"]))
        if has_book_loans:
            con.execute(
                f"DELETE FROM book_loans WHERE read_id IN ({marks}) AND candidate_id IS NULL",
                batch,
            )

    deleted = max(0, int(con.execute("DELETE FROM reads WHERE source='demo'").rowcount))
    if affected_custom_list_ids:
        from .custom_lists import _compact_list_positions_in_connection

        has_custom_lists = _table_exists(con, "custom_lists")
        for list_id in sorted(affected_custom_list_ids):
            _compact_list_positions_in_connection(con, list_id)
            if has_custom_lists:
                con.execute(
                    "UPDATE custom_lists SET updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (list_id,),
                )
    reconcile_hidden_candidates(con)
    return deleted or len(orphan_demo_events)


def _backfill_shelf_evidence_matches_migration(con: sqlite3.Connection) -> None:
    """Create shelf-match index tables and backfill existing archive rows via streaming cursors."""

    from .shelf_evidence_index import backfill_shelf_evidence_matches

    backfill_shelf_evidence_matches(con)


def _migrate_llm_rerank_settings_migration(con: sqlite3.Connection) -> None:
    """Backfill and normalize legacy LLM reranker settings without rebinding secret keys."""

    from .llm_reranker import migrate_llm_rerank_settings_rows

    raw_rows = {
        str(item[0]): str(item[1] or "")
        for item in con.execute(
            "SELECT key, value FROM settings WHERE key LIKE 'llm_rerank_%'"
        ).fetchall()
    }
    updates = migrate_llm_rerank_settings_rows(raw_rows)
    for key, value in updates.items():
        con.execute(
            "INSERT INTO settings(key, value, secret, updated_at) "
            "VALUES(?, ?, 0, CURRENT_TIMESTAMP) "
            "ON CONFLICT(key) DO UPDATE SET "
            "value=excluded.value, secret=0, updated_at=CURRENT_TIMESTAMP",
            (key, value),
        )


def _apply_scoring_batch_lineage_columns_migration(con: sqlite3.Connection) -> None:
    """Idempotently add scoring-batch embedding lineage columns."""

    from .scoring_batch_lineage import apply_scoring_batch_lineage_columns_migration

    apply_scoring_batch_lineage_columns_migration(con)


def _apply_explanation_read_lineage_index_migration(
    con: sqlite3.Connection, script: str
) -> None:
    """Idempotently add explanation-read lineage index columns, tables, indexes, and triggers."""

    for table_name in (
        "recommendation_run_evidence",
        "recommendation_evidence_exposures",
    ):
        existing_cols = {
            str(col[1])
            for col in con.execute(f"PRAGMA table_info({table_name})").fetchall()
        }
        if existing_cols and "explanation_evidence_indexed" not in existing_cols:
            con.execute(
                f"ALTER TABLE {table_name} "
                "ADD COLUMN explanation_evidence_indexed INTEGER NOT NULL DEFAULT 0 "
                "CHECK(explanation_evidence_indexed IN (0, 1))"
            )
    ddl_script = script.replace(EXPLANATION_READ_LINEAGE_INDEX_MIGRATION_MARKER, "")
    start = 0
    for index, character in enumerate(ddl_script):
        if character == ";" and sqlite3.complete_statement(ddl_script[start : index + 1]):
            statement = ddl_script[start : index + 1].strip()
            if statement:
                con.execute(statement)
            start = index + 1
    pending = ddl_script[start:]
    if pending.strip():
        con.execute(pending)


def _backfill_stranded_book_copies_migration(con: sqlite3.Connection) -> None:
    """Idempotently reparent book_copies stranded on status='read' candidates."""

    from .book_link_transfers import backfill_stranded_book_copies_in_connection

    backfill_stranded_book_copies_in_connection(con)


def _execute_migration_script(con: sqlite3.Connection, script: str) -> None:
    """Execute complete SQL statements on the caller's active transaction."""

    if (
        "-- DYNAMIC_SHELF_ITEMS_MULTI_TRACKER_V37" in script
        or HARDCOVER_FABLE_SHELF_SOURCES_MIGRATION_MARKER in script
        or CUSTOM_CSV_SHELF_SOURCE_MIGRATION_MARKER in script
        or CALIBRE_DB_EPUB_SHELF_SOURCES_MIGRATION_MARKER in script
    ):
        _widen_goodreads_shelf_items_multi_tracker_migration(con)
        return
    if "-- DYNAMIC_GOODREADS_SHELF_ITEMS_REBUILD" in script:
        _rebuild_goodreads_shelf_items_migration(con)
        return
    if "-- DYNAMIC_REPAIR_ZERO_READ_RATINGS" in script:
        _repair_zero_read_ratings_migration(con)
        return
    if "-- DYNAMIC_BACKFILL_SHELF_EVIDENCE_MATCHES" in script:
        _backfill_shelf_evidence_matches_migration(con)
        return
    if "-- DYNAMIC_MIGRATE_LLM_RERANK_SETTINGS" in script:
        _migrate_llm_rerank_settings_migration(con)
        return
    if SCORING_BATCH_LINEAGE_MIGRATION_MARKER in script:
        _apply_scoring_batch_lineage_columns_migration(con)
        return
    if REVERSIBLE_OVERLAP_MIGRATION_MARKER in script:
        from .overlap_migration import migrate_reversible_overlap_rejections

        migrate_reversible_overlap_rejections(con)
        return
    if GOODREADS_RSS_STATE_REPAIR_MIGRATION_MARKER in script:
        _repair_goodreads_rss_state_migration(con)
        return
    if EXPLANATION_READ_LINEAGE_INDEX_MIGRATION_MARKER in script:
        _apply_explanation_read_lineage_index_migration(con, script)
        return
    if STRANDED_BOOK_COPIES_BACKFILL_MIGRATION_MARKER in script:
        _backfill_stranded_book_copies_migration(con)
        return
    start = 0
    for index, character in enumerate(script):
        if character == ";" and sqlite3.complete_statement(script[start : index + 1]):
            statement = script[start : index + 1].strip()
            if statement:
                _execute_migration_statement(con, statement)
            start = index + 1
    pending = script[start:]
    if pending.strip():
        _execute_migration_statement(con, pending)


def _execute_migration_statement(con: sqlite3.Connection, statement: str) -> None:
    """Run one statement; re-running an ADD COLUMN migration is a no-op."""

    try:
        con.execute(statement)
    except sqlite3.OperationalError as exc:
        is_add_column = re.match(r"\s*ALTER\s+TABLE\s+\S+\s+ADD\s+COLUMN\b", statement, re.I)
        if not (is_add_column and "duplicate column name" in str(exc).lower()):
            raise


def _validate_migrations() -> None:
    versions = [version for version, _ in MIGRATIONS]
    expected = list(range(1, len(MIGRATIONS) + 1))
    if versions != expected:
        raise RuntimeError(
            f"MIGRATIONS must have unique sequential versions 1..{len(MIGRATIONS)}, got {versions}"
        )


_GOOGLE_OUTAGE_REPAIR_KEY = "google_books_outage_repair"


def _release_google_books_outage_rows(con) -> None:
    """Once per database, release books marked as outages by Google Books failures.

    Keyless requests always hit Google's exhausted shared quota. Where Open
    Library identified the book, clearing the marks needs no lookup. Books that
    Google or Apple alone could not settle are audited once more. Rows without a
    Google retry status are Open Library outages and are left alone.
    """

    if con.execute(
        "SELECT 1 FROM settings WHERE key=?", (_GOOGLE_OUTAGE_REPAIR_KEY,)
    ).fetchone():
        return
    failed = "metadata_retry_status IN ('google_books_transient','google_books_error')"
    con.execute(
        f"""UPDATE candidate_quality SET audited_at=NULL
        WHERE {failed} AND quality_status='accepted' AND provider='apple_books'"""
    )
    con.execute(
        f"""UPDATE candidate_quality SET flags_json=(
            SELECT json_group_array(value) FROM json_each(candidate_quality.flags_json)
            WHERE value NOT IN (
                'catalog_provider_unavailable',
                'catalog_provider_rate_limited',
                'catalog_primary_unavailable'
            )
        )
        WHERE {failed} AND quality_status='accepted' AND provider!='apple_books'
          AND json_valid(flags_json)"""
    )
    con.execute(
        f"""UPDATE candidate_quality SET quality_status='pending'
        WHERE {failed} AND quality_status='quarantine'"""
    )
    con.execute(f"UPDATE candidate_quality SET metadata_retry_status='' WHERE {failed}")
    con.execute(
        "INSERT INTO settings(key,value,secret) VALUES(?,'1',0)",
        (_GOOGLE_OUTAGE_REPAIR_KEY,),
    )


def initialize(*, seed_demo: bool = True):
    _validate_migrations()
    db_path = profile_database_path()
    if database_lock(db_path).is_deleted:
        raise ProfileDeletedError("Profile has been deleted")
    db_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with connect() as con:
        con.execute("CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)")
        applied = {item[0] for item in con.execute("SELECT version FROM schema_migrations")}
        for version, script in MIGRATIONS:
            if version in applied:
                continue
            try:
                con.execute("BEGIN IMMEDIATE")
                already_applied = con.execute(
                    "SELECT 1 FROM schema_migrations WHERE version=?", (version,)
                ).fetchone()
                if already_applied:
                    con.commit()
                    continue
                if version == 1 and not has_database_path_override():
                    existing_tables = {
                        item[0]
                        for item in con.execute(
                            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                        )
                    }
                    has_legacy_rows = any(
                        table in existing_tables
                        and con.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone() is not None
                        for table in ("reads", "candidates", "sources")
                    )
                    if not has_legacy_rows:
                        from . import backups

                        if backups.has_profile_backups():
                            con.execute(
                                "CREATE TABLE IF NOT EXISTS settings ("
                                "key TEXT PRIMARY KEY, "
                                "value TEXT NOT NULL, "
                                "secret INTEGER NOT NULL DEFAULT 0, "
                                "updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP"
                                ")"
                            )
                            con.execute(
                                "INSERT OR IGNORE INTO settings(key,value,secret) VALUES(?,?,0)",
                                (
                                    backups.RECOVERY_HOLD_KEY,
                                    datetime.now(UTC).isoformat(timespec="seconds"),
                                ),
                            )
                _execute_migration_script(con, script)
                con.execute(
                    "INSERT INTO schema_migrations(version) VALUES(?)", (version,)
                )
                con.commit()
            except sqlite3.Error as exc:
                if con.in_transaction:
                    con.rollback()
                raise sqlite3.DatabaseError(
                    f"Schema migration {version} failed: {exc}"
                ) from exc
        con.execute(
            "INSERT OR IGNORE INTO settings(key,value,secret) VALUES(?,?,0)",
            (RESTORE_EPOCH_KEY, str(recorded_restore_epoch(db_path))),
        )
        _release_google_books_outage_rows(con)
        con.execute(
            "INSERT OR IGNORE INTO settings(key,value,secret) VALUES(?,?,0)",
            ("source_sync_interval_hours", str(settings.source_sync_interval_hours)),
        )
        existing_digest_app_url_row = con.execute(
            "SELECT value FROM settings WHERE key='digest_app_url'"
        ).fetchone()
        for key, default_value in DIGEST_SETTING_DEFAULTS.items():
            # Credential-shaped values are marked secret even when empty so a
            # later update never accidentally returns or logs them in plain
            # text. Blank secrets are preserved by the settings endpoint.
            value = (
                (settings.public_url or default_value).rstrip("/")
                if key == "digest_app_url"
                else default_value
            )
            secret = 1 if key in SECRET_SETTING_KEYS else 0
            con.execute(
                "INSERT OR IGNORE INTO settings(key,value,secret) VALUES(?,?,?)",
                (key, value, secret),
            )
        con.execute(
            "INSERT OR IGNORE INTO settings(key,value,secret) VALUES('nyt_api_key','',1)"
        )
        # Seed digest_app_url_custom for existing rows that predate the flag so
        # an operator-configured URL (including custom loopback ports such as
        # http://localhost:3000) is preserved across restarts.
        configured_public_url = (settings.public_url or "").rstrip("/")
        custom_flag = con.execute(
            "SELECT value FROM settings WHERE key='digest_app_url_custom'"
        ).fetchone()
        if custom_flag is None:
            if existing_digest_app_url_row is None:
                custom_value = "0"
            else:
                existing_app_url = (
                    str(existing_digest_app_url_row[0] or "").strip().rstrip("/")
                )
                custom_value = (
                    "1"
                    if existing_app_url and existing_app_url not in DEFAULT_DIGEST_APP_URLS
                    else "0"
                )
            con.execute(
                "INSERT INTO settings(key,value,secret) VALUES('digest_app_url_custom',?,0)",
                (custom_value,),
            )
        else:
            custom_value = str(custom_flag[0] or "0")
        # Upgrade an untouched loopback default (http://localhost:5173 or
        # Docker's http://127.0.0.1:3000) when the deployment advertises a
        # different public origin, without overwriting a custom URL.
        if configured_public_url and custom_value != "1":
            placeholders = ",".join("?" for _ in DEFAULT_DIGEST_APP_URLS)
            con.execute(
                f"UPDATE settings SET value=?,updated_at=CURRENT_TIMESTAMP "
                f"WHERE key='digest_app_url' AND RTRIM(value,'/') IN ({placeholders}) "
                f"AND RTRIM(value,'/')!=?",
                (configured_public_url, *DEFAULT_DIGEST_APP_URLS, configured_public_url),
            )
        con.execute("INSERT OR IGNORE INTO sources(name,url,kind,enabled,is_default) VALUES(?,?,?,?,?)", ("Bookward demo upcoming books", "builtin://upcoming", "builtin", 1, 1))
        con.execute(
            "UPDATE sources SET name=? WHERE url='builtin://upcoming' AND name='Afterword demo upcoming books'",
            ("Bookward demo upcoming books",),
        )
        builtin = con.execute("SELECT id,enabled FROM sources WHERE url='builtin://upcoming'").fetchone()
        builtin_id = builtin["id"]
        # Track default URLs once seeded so a user's custom source that shares
        # a default source's display name never blocks seeding that default URL,
        # while editing an already-seeded starter URL will not re-insert the
        # original URL on subsequent startups.
        seeded_row = con.execute(
            "SELECT value FROM settings WHERE key=?",
            (SEEDED_DEFAULT_SOURCES_KEY,),
        ).fetchone()
        try:
            parsed_seeded = json.loads(seeded_row["value"]) if seeded_row else []
        except (TypeError, ValueError, json.JSONDecodeError):
            parsed_seeded = []
        seeded_urls = {
            str(item)
            for item in (parsed_seeded if isinstance(parsed_seeded, list) else [])
            if item
        }
        seeded_changed = False
        for name, url, enabled in DEFAULT_SOURCES:
            if url in seeded_urls:
                continue
            con.execute(
                "INSERT OR IGNORE INTO sources(name,url,kind,enabled,is_default) VALUES(?,?,?,?,0)",
                (name, url, "web", enabled),
            )
            seeded_urls.add(url)
            seeded_changed = True
        if seeded_changed:
            upsert_setting(
                SEEDED_DEFAULT_SOURCES_KEY,
                json.dumps(sorted(seeded_urls), separators=(",", ":")),
                connection=con,
            )
        seed = Path(__file__).with_name("seed.json")
        seed_items = json.loads(seed.read_text()) if seed_demo else []
        if (
            seed_demo
            and builtin["enabled"]
            and not con.execute("SELECT 1 FROM candidates LIMIT 1").fetchone()
            and not con.execute("SELECT 1 FROM reads LIMIT 1").fetchone()
        ):
            for item in seed_items:
                release_date = (date.today() + timedelta(days=int(item.get("release_offset_days", 30)))).isoformat()
                con.execute("""INSERT OR IGNORE INTO candidates(title,author,description,cover_url,source_url,source_id,release_date,date_kind,genres,score,explanation,status,normalized_key)
                VALUES(?,?,?,?,?,?,?, ?,?,?,?,'recommended',?)""", (item["title"], item["author"], item["description"], fallback_cover_url(item["title"], item["author"], item.get("cover_url", ""), item.get("source_url", "")), canonical_book_source_url(item["title"], item["author"], item.get("source_url", "")), builtin_id, release_date, "demo", json.dumps(item["genres"]), item["score"], json.dumps(item["explanation"]), normalize_key(item["title"], item["author"])))
            for title, author, rating in [("Sea of Tranquility","Emily St. John Mandel",5),("The Fifth Season","N. K. Jemisin",5),("Piranesi","Susanna Clarke",4.5),("The Only Good Indians","Stephen Graham Jones",4)]:
                con.execute("INSERT OR IGNORE INTO reads(title,author,rating,source) VALUES(?,?,?,'demo')", (title,author,rating))
            if _table_exists(con, "read_completions"):
                con.execute(
                    "INSERT INTO read_completions (read_id, read_at, rating, review, source, created_at) "
                    "SELECT r.id, r.read_at, r.rating, COALESCE(r.review, ''), r.source, r.created_at "
                    "FROM reads r "
                    "WHERE NOT EXISTS (SELECT 1 FROM read_completions rc WHERE rc.read_id = r.id)"
                )
        # Built-in demo rows are curated and do not need an external catalog
        # round-trip before the first recommendation is visible.  All rows
        # discovered from a source remain pending until the quality worker
        # audits them.
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',audit_version='builtin-curated-v1',updated_at=CURRENT_TIMESTAMP "
            "WHERE candidate_id IN (SELECT id FROM candidates WHERE source_id=? AND status IN ('new','recommended')) "
            "AND audit_version='candidate-quality-v1'",
            (builtin_id,),
        )
        con.execute(
            "UPDATE candidate_quality SET metadata_version=? "
            "WHERE audit_version='builtin-curated-v1' AND metadata_version=''",
            (METADATA_NORMALIZATION_VERSION,),
        )
        # Keep an existing self-hosted installation from displaying the old
        # Open Library ISBN URLs that render as 1x1 transparent GIFs.  This is
        # deliberately network-free; the next refresh can enrich placeholders
        # through the provider resolver.
        for item in seed_items:
            key = normalize_key(item["title"], item["author"])
            current = con.execute("SELECT id,cover_url,source_url FROM candidates WHERE normalized_key=?", (key,)).fetchone()
            if current:
                source_value = canonical_book_source_url(item["title"], item["author"], current["source_url"] or item.get("source_url", ""))
                if source_value and source_value != current["source_url"]:
                    con.execute("UPDATE candidates SET source_url=?,updated_at=CURRENT_TIMESTAMP WHERE id=?", (source_value, current["id"]))
            if current and (is_weak_cover_url(current["cover_url"]) or current["cover_url"].startswith("https://placehold.co/")) and not is_weak_cover_url(item.get("cover_url", "")) and not candidate_has_user_cover(con, int(current["id"])):
                con.execute("UPDATE candidates SET cover_url=?,updated_at=CURRENT_TIMESTAMP WHERE id=?", (fallback_cover_url(item["title"], item["author"], item.get("cover_url", ""), item.get("source_url", "")), current["id"]))
        _backfill_source_isbns(con)
        _repair_legacy_pasted_source_urls(con)
        promote_enabled_checked_candidates(con)
    _restrict_database_files()


def candidate_has_user_cover(con: sqlite3.Connection, candidate_id: int) -> bool:
    """Return True when a candidate's cover_url has explicit user provenance."""
    if not _table_exists(con, "metadata_field_provenance"):
        return False
    row = con.execute(
        "SELECT 1 FROM metadata_field_provenance "
        "WHERE entity_type='candidate' AND entity_id=? AND field='cover_url' AND provider='user' "
        "LIMIT 1",
        (int(candidate_id),),
    ).fetchone()
    return row is not None


_CANDIDATE_SOURCE_PRIORITY_ORDER = """
    s.enabled DESC,
    CASE
        WHEN s.kind IN ('web', 'builtin') THEN 2
        WHEN s.kind = 'pasted' THEN 1
        WHEN s.kind = 'association' THEN 0
        ELSE 1
    END DESC,
    s.weight DESC,
    s.id ASC
"""


def _ensure_candidate_source_priority_triggers(con: sqlite3.Connection) -> None:
    """Ensure candidate_sources triggers rank web/builtin above pasted above association."""

    trigger_rows = con.execute(
        "SELECT name, sql FROM sqlite_master WHERE type='trigger' AND name IN ("
        "'candidate_sources_after_candidate_source_reassign',"
        "'candidates_sync_source_after_source_update'"
        ")"
    ).fetchall()
    trigger_sql = {str(r["name"]): str(r["sql"] or "") for r in trigger_rows}
    if (
        "candidate_sources_after_candidate_source_reassign" in trigger_sql
        and "'pasted'" not in trigger_sql["candidate_sources_after_candidate_source_reassign"]
    ):
        con.execute("DROP TRIGGER IF EXISTS candidate_sources_after_candidate_source_reassign")
        con.execute(
            f"""CREATE TRIGGER candidate_sources_after_candidate_source_reassign
            AFTER UPDATE OF source_id ON candidates
            WHEN NEW.source_id IS NOT OLD.source_id
            BEGIN
                DELETE FROM candidate_sources
                WHERE candidate_id = NEW.id
                  AND (
                      NEW.source_id IS NULL
                      OR (
                          OLD.source_id IS NOT NULL
                          AND source_id = OLD.source_id
                          AND NOT EXISTS (
                              SELECT 1 FROM candidate_sources cs
                              WHERE cs.candidate_id = NEW.id AND cs.source_id = NEW.source_id
                          )
                      )
                  );
                INSERT INTO candidate_sources(
                    candidate_id, source_id, source_url, first_seen_at, last_seen_at
                )
                SELECT
                    NEW.id,
                    NEW.source_id,
                    NEW.source_url,
                    COALESCE(NEW.created_at, CURRENT_TIMESTAMP),
                    COALESCE(NEW.updated_at, NEW.created_at, CURRENT_TIMESTAMP)
                WHERE NEW.source_id IS NOT NULL
                  AND EXISTS (SELECT 1 FROM sources s WHERE s.id = NEW.source_id)
                  AND NOT EXISTS (
                      SELECT 1 FROM candidate_sources cs
                      WHERE cs.candidate_id = NEW.id AND cs.source_id = NEW.source_id
                  );
                UPDATE candidates
                SET source_id = resolved.next_source_id
                FROM (
                    SELECT c.id AS candidate_id, best.source_id AS next_source_id
                    FROM candidates c
                    LEFT JOIN (
                        SELECT candidate_id, source_id
                        FROM (
                            SELECT
                                cs.candidate_id,
                                cs.source_id,
                                ROW_NUMBER() OVER (
                                    PARTITION BY cs.candidate_id
                                    ORDER BY {_CANDIDATE_SOURCE_PRIORITY_ORDER}
                                ) AS rn
                            FROM candidate_sources cs
                            JOIN sources s ON s.id = cs.source_id
                            WHERE cs.candidate_id = NEW.id
                        )
                        WHERE rn = 1
                    ) AS best ON best.candidate_id = c.id
                    WHERE c.id = NEW.id
                      AND c.source_id IS NOT best.source_id
                ) AS resolved
                WHERE candidates.id = resolved.candidate_id;
            END"""
        )
    if (
        "candidates_sync_source_after_source_update" in trigger_sql
        and "'pasted'" not in trigger_sql["candidates_sync_source_after_source_update"]
    ):
        con.execute("DROP TRIGGER IF EXISTS candidates_sync_source_after_source_update")
        con.execute(
            f"""CREATE TRIGGER candidates_sync_source_after_source_update
            AFTER UPDATE OF enabled, weight, kind ON sources
            WHEN OLD.enabled IS NOT NEW.enabled
              OR OLD.weight IS NOT NEW.weight
              OR OLD.kind IS NOT NEW.kind
            BEGIN
                UPDATE candidates
                SET source_id = resolved.next_source_id,
                    updated_at = CURRENT_TIMESTAMP
                FROM (
                    SELECT candidate_id, source_id AS next_source_id
                    FROM (
                        SELECT
                            cs.candidate_id,
                            cs.source_id,
                            ROW_NUMBER() OVER (
                                PARTITION BY cs.candidate_id
                                ORDER BY {_CANDIDATE_SOURCE_PRIORITY_ORDER}
                            ) AS rn
                        FROM candidate_sources cs
                        JOIN sources s ON s.id = cs.source_id
                        WHERE cs.candidate_id IN (
                            SELECT candidate_id FROM candidate_sources WHERE source_id = NEW.id
                        )
                    )
                    WHERE rn = 1
                ) AS resolved
                WHERE candidates.id = resolved.candidate_id
                  AND candidates.source_id IS NOT resolved.next_source_id;
            END"""
        )


def _repair_legacy_pasted_source_urls(con: sqlite3.Connection) -> int:
    """Clear legacy synthetic pasted:// URLs from candidates and recompute source attribution."""

    _ensure_candidate_source_priority_triggers(con)
    affected_rows = con.execute(
        """
        SELECT id AS candidate_id FROM candidates WHERE source_url LIKE 'pasted://%'
        UNION
        SELECT candidate_id FROM candidate_sources WHERE source_url LIKE 'pasted://%'
        UNION
        SELECT c.id AS candidate_id
        FROM candidates c
        JOIN sources s_cur ON s_cur.id = c.source_id
        WHERE s_cur.kind = 'pasted'
          AND EXISTS (
              SELECT 1
              FROM candidate_sources cs
              JOIN sources s_alt ON s_alt.id = cs.source_id
              WHERE cs.candidate_id = c.id
                AND s_alt.enabled = 1
                AND s_alt.kind IN ('web', 'builtin')
          )
        """
    ).fetchall()
    affected_ids = [int(item["candidate_id"]) for item in affected_rows]
    if not affected_ids:
        return 0
    con.execute(
        "UPDATE candidate_sources SET source_url='' WHERE source_url LIKE 'pasted://%'"
    )
    con.execute(
        "UPDATE candidates SET source_url='', updated_at=CURRENT_TIMESTAMP WHERE source_url LIKE 'pasted://%'"
    )
    recompute_candidate_sources(con, affected_ids)
    return len(affected_ids)


def promote_enabled_checked_candidates(con: sqlite3.Connection) -> int:
    """Promote dormant checked candidates linked to an enabled discovery source to 'new'."""

    has_cs = (
        con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='candidate_sources'"
        ).fetchone()
        is not None
    )
    cs_enabled_clause = (
        "OR EXISTS ("
        "SELECT 1 FROM candidate_sources cs "
        "JOIN sources s2 ON s2.id = cs.source_id "
        "WHERE cs.candidate_id = candidates.id AND s2.enabled = 1"
        ")"
        if has_cs
        else ""
    )
    promoted_rows = con.execute(
        f"""SELECT id FROM candidates
        WHERE status='checked'
          AND (
              EXISTS (
                  SELECT 1 FROM sources s
                  WHERE s.id = candidates.source_id AND s.enabled = 1
              )
              {cs_enabled_clause}
          )"""
    ).fetchall()
    promoted_ids = [int(item["id"]) for item in promoted_rows]
    if not promoted_ids:
        return 0
    for start in range(0, len(promoted_ids), 500):
        batch = promoted_ids[start : start + 500]
        marks = ",".join("?" for _ in batch)
        con.execute(
            f"""UPDATE candidates
            SET status='new',
                score=0,
                explanation='[]',
                score_batch_id=NULL,
                updated_at=CURRENT_TIMESTAMP
            WHERE status='checked' AND id IN ({marks})""",
            batch,
        )
    if has_cs:
        recompute_candidate_sources(con, promoted_ids)
    return len(promoted_ids)


def recompute_candidate_sources(
    con: sqlite3.Connection,
    candidate_ids=None,
    *,
    source_id: int | None = None,
) -> int:
    """Materialize primary candidates.source_id and source_url from candidate_sources."""

    if candidate_ids is not None:
        ids = sorted({int(cid) for cid in candidate_ids})
        if not ids:
            return 0
        updated = 0
        for start in range(0, len(ids), 400):
            batch = ids[start : start + 400]
            marks = ",".join("?" for _ in batch)
            updated += con.execute(
                f"""UPDATE candidates
                SET source_id = resolved.next_source_id,
                    source_url = resolved.next_source_url,
                    updated_at = CURRENT_TIMESTAMP
                FROM (
                    SELECT
                        c.id AS candidate_id,
                        best.source_id AS next_source_id,
                        CASE
                            WHEN best.source_id IS NULL THEN c.source_url
                            WHEN length(best.cs_source_url) > 0 THEN best.cs_source_url
                            WHEN c.source_id IS NOT best.source_id
                              OR (
                                  length(c.source_url) > 0
                                  AND EXISTS (
                                      SELECT 1 FROM candidate_sources cs_other
                                      JOIN sources s_other ON s_other.id = cs_other.source_id
                                      WHERE cs_other.candidate_id = c.id
                                        AND cs_other.source_id != best.source_id
                                        AND (
                                            cs_other.source_url = c.source_url
                                            OR s_other.url = c.source_url
                                        )
                                  )
                              )
                            THEN best.fallback_url
                            ELSE c.source_url
                        END AS next_source_url
                    FROM candidates c
                    LEFT JOIN (
                        SELECT candidate_id, source_id, cs_source_url, fallback_url
                        FROM (
                            SELECT
                                cs.candidate_id,
                                cs.source_id,
                                cs.source_url AS cs_source_url,
                                CASE
                                    WHEN s.kind != 'association'
                                     AND (s.url LIKE 'https://%' OR s.url LIKE 'http://%')
                                    THEN s.url
                                    ELSE ''
                                END AS fallback_url,
                                ROW_NUMBER() OVER (
                                    PARTITION BY cs.candidate_id
                                    ORDER BY {_CANDIDATE_SOURCE_PRIORITY_ORDER}
                                ) AS rn
                            FROM candidate_sources cs
                            JOIN sources s ON s.id = cs.source_id
                            WHERE cs.candidate_id IN ({marks})
                        )
                        WHERE rn = 1
                    ) AS best ON best.candidate_id = c.id
                    WHERE c.id IN ({marks})
                ) AS resolved
                WHERE candidates.id = resolved.candidate_id
                  AND (
                      candidates.source_id IS NOT resolved.next_source_id
                      OR candidates.source_url IS NOT resolved.next_source_url
                  )""",
                (*batch, *batch),
            ).rowcount
        return max(0, updated)
    if source_id is not None:
        sid = int(source_id)
        return max(
            0,
            con.execute(
                f"""WITH affected(candidate_id) AS (
                    SELECT candidate_id FROM candidate_sources WHERE source_id = ?
                    UNION
                    SELECT id FROM candidates WHERE source_id = ?
                ),
                best AS (
                    SELECT candidate_id, source_id, cs_source_url, fallback_url
                    FROM (
                        SELECT
                            cs.candidate_id,
                            cs.source_id,
                            cs.source_url AS cs_source_url,
                            CASE
                                WHEN s.kind != 'association'
                                 AND (s.url LIKE 'https://%' OR s.url LIKE 'http://%')
                                THEN s.url
                                ELSE ''
                            END AS fallback_url,
                            ROW_NUMBER() OVER (
                                PARTITION BY cs.candidate_id
                                ORDER BY {_CANDIDATE_SOURCE_PRIORITY_ORDER}
                            ) AS rn
                        FROM candidate_sources cs
                        JOIN affected a ON a.candidate_id = cs.candidate_id
                        JOIN sources s ON s.id = cs.source_id
                    )
                    WHERE rn = 1
                ),
                resolved AS (
                    SELECT
                        c.id AS candidate_id,
                        best.source_id AS next_source_id,
                        CASE
                            WHEN best.source_id IS NULL THEN c.source_url
                            WHEN length(best.cs_source_url) > 0 THEN best.cs_source_url
                            WHEN c.source_id IS NOT best.source_id
                              OR (
                                  length(c.source_url) > 0
                                  AND EXISTS (
                                      SELECT 1 FROM candidate_sources cs_other
                                      JOIN sources s_other ON s_other.id = cs_other.source_id
                                      WHERE cs_other.candidate_id = c.id
                                        AND cs_other.source_id != best.source_id
                                        AND (
                                            cs_other.source_url = c.source_url
                                            OR s_other.url = c.source_url
                                        )
                                  )
                              )
                            THEN best.fallback_url
                            ELSE c.source_url
                        END AS next_source_url
                    FROM candidates c
                    JOIN affected a ON a.candidate_id = c.id
                    LEFT JOIN best ON best.candidate_id = c.id
                )
                UPDATE candidates
                SET source_id = resolved.next_source_id,
                    source_url = resolved.next_source_url,
                    updated_at = CURRENT_TIMESTAMP
                FROM resolved
                WHERE candidates.id = resolved.candidate_id
                  AND (
                      candidates.source_id IS NOT resolved.next_source_id
                      OR candidates.source_url IS NOT resolved.next_source_url
                  )""",
                (sid, sid),
            ).rowcount,
        )
    raise ValueError("Specify candidate_ids or source_id")


def upsert_candidate_source(
    con: sqlite3.Connection,
    candidate_id: int,
    source_id: int,
    source_url: str = "",
) -> int | None:
    """Record or refresh discovery membership and materialize primary attribution."""

    cid = int(candidate_id)
    sid = int(source_id)
    url = str(source_url or "")[:1000]
    con.execute(
        """INSERT INTO candidate_sources(
            candidate_id, source_id, source_url, first_seen_at, last_seen_at
        )
        VALUES (?, ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
        ON CONFLICT(candidate_id, source_id) DO UPDATE SET
            source_url = CASE
                WHEN length(excluded.source_url) > 0 THEN excluded.source_url
                ELSE candidate_sources.source_url
            END,
            last_seen_at = CURRENT_TIMESTAMP""",
        (cid, sid, url),
    )
    recompute_candidate_sources(con, (cid,))
    found = con.execute(
        "SELECT source_id FROM candidates WHERE id=?", (cid,)
    ).fetchone()
    return int(found["source_id"]) if found and found["source_id"] is not None else None


def demote_orphaned_recommended_candidates(
    con: sqlite3.Connection,
    candidate_ids=None,
    *,
    source_id: int | None = None,
    reconcile_hidden: bool = True,
) -> int:
    """Reset recommended rows that lack any remaining enabled owner and reconcile hidden editions."""

    if candidate_ids is None and source_id is None:
        raise ValueError("Specify candidate_ids or source_id")

    from .quality import reconcile_hidden_candidates

    no_enabled_owner = (
        "NOT EXISTS ("
        "SELECT 1 FROM sources s "
        "WHERE s.id = candidates.source_id AND s.enabled = 1"
        ")"
    )
    if candidate_ids is not None:
        ids = sorted({int(cid) for cid in candidate_ids})
        if not ids:
            return 0
        demoted = 0
        for start in range(0, len(ids), 500):
            batch = ids[start : start + 500]
            marks = ",".join("?" for _ in batch)
            demoted += con.execute(
                "UPDATE candidates SET status='new', score=0, explanation='[]', "
                "score_batch_id=NULL, updated_at=CURRENT_TIMESTAMP "
                f"WHERE id IN ({marks}) AND status='recommended' AND {no_enabled_owner}",
                batch,
            ).rowcount
        if reconcile_hidden:
            reconcile_hidden_candidates(con)
        return max(0, demoted)
    demoted = max(
        0,
        con.execute(
            "UPDATE candidates SET status='new', score=0, explanation='[]', "
            "score_batch_id=NULL, updated_at=CURRENT_TIMESTAMP "
            "WHERE status='recommended' "
            "AND (id IN (SELECT candidate_id FROM candidate_sources WHERE source_id=?) OR source_id=?) "
            f"AND {no_enabled_owner}",
            (int(source_id), int(source_id)),
        ).rowcount,
    )
    if reconcile_hidden:
        reconcile_hidden_candidates(con)
    return demoted


CANDIDATE_USER_LINK_RETENTION_REFS: tuple[tuple[str, str], ...] = (
    ("feedback", "candidate_id"),
    ("librarr_imports", "candidate_id"),
    ("custom_list_items", "candidate_id"),
    ("book_loans", "candidate_id"),
    ("book_awards", "candidate_id"),
    ("book_companion_links", "candidate_id"),
    ("book_copies", "candidate_id"),
    ("book_components", "candidate_id"),
    ("book_custom_field_values", "candidate_id"),
    ("book_relationships", "source_candidate_id"),
    ("book_relationships", "target_candidate_id"),
    ("reading_challenge_prompts", "candidate_id"),
)


def candidate_without_user_links_sql(
    con: sqlite3.Connection,
    candidate_id_expr: str = "candidates.id",
) -> str:
    """Return SQL predicate ensuring a candidate has no user-linked records.

    Checks ``sqlite_master`` so partial or legacy test databases without newer
    user-link tables do not fail, and emits separate ``NOT EXISTS`` clauses for
    each ``(table, column)`` pair so SQLite uses per-column covering indexes.
    """

    existing_tables = {
        str(item[0])
        for item in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    }
    clauses = [
        f"NOT EXISTS (SELECT 1 FROM {table} WHERE {table}.{column} = {candidate_id_expr})"
        for table, column in CANDIDATE_USER_LINK_RETENTION_REFS
        if table in existing_tables
    ]
    return " AND ".join(clauses) if clauses else "1=1"


def rows(query: str, params=()):
    with connect() as con:
        return [dict(row) for row in con.execute(query, params).fetchall()]


def _active_unseal():
    return unseal if unseal is not _DEFAULT_UNSEAL else _secrets_module.unseal


def private_setting(key: str, default: str = "", connection=None) -> str:
    """Read one setting, decrypting it when the database marks it secret."""

    if connection is not None:
        found = connection.execute(
            "SELECT value,secret FROM settings WHERE key=?", (key,)
        ).fetchone()
        if not found:
            return default
        if isinstance(found, Mapping):
            raw_value, secret = found["value"], found["secret"]
        else:
            raw_value, secret = found[0], found[1]
    else:
        found = row("SELECT value,secret FROM settings WHERE key=?", (key,))
        if not found:
            return default
        raw_value, secret = found["value"], found["secret"]
    decoded, _ = decode_setting_value(
        key, raw_value, secret, default=default, unseal_fn=_active_unseal()
    )
    return decoded


def load_private_settings(connection=None) -> tuple[dict[str, str], list[str]]:
    """Read all settings, returning decoded values and sorted unreadable secret keys."""

    items = (
        connection.execute("SELECT key,value,secret FROM settings").fetchall()
        if connection is not None
        else rows("SELECT key,value,secret FROM settings")
    )
    return diagnose_private_settings(items, unseal_fn=_active_unseal())


def private_settings(connection=None) -> dict[str, str]:
    """Read all settings, decrypting rows that the database marks secret."""

    decoded, _ = load_private_settings(connection)
    return decoded


def load_llm_rerank_settings(connection=None) -> tuple[dict[str, str], list[str]]:
    """Read only llm_rerank_* settings rows, returning decoded values and unreadable keys."""

    query = "SELECT key,value,secret FROM settings WHERE key GLOB 'llm_rerank_*'"
    items = (
        connection.execute(query).fetchall()
        if connection is not None
        else rows(query)
    )
    return diagnose_private_settings(items, unseal_fn=_active_unseal())


def llm_rerank_settings(connection=None) -> dict[str, str]:
    """Read only llm_rerank_* settings rows, decrypting rows marked secret."""

    decoded, _ = load_llm_rerank_settings(connection)
    return decoded


def _upsert_settings_on_connection(
    con,
    values: Mapping[str, str],
    *,
    include_updated_at: bool = True,
) -> None:
    statement = (
        "INSERT INTO settings(key,value,secret) VALUES(?,?,?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value,secret=excluded.secret,updated_at=CURRENT_TIMESTAMP"
        if include_updated_at
        else "INSERT INTO settings(key,value,secret) VALUES(?,?,?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value,secret=excluded.secret"
    )
    for key, value in values.items():
        is_secret = key in SECRET_SETTING_KEYS
        stored = seal(value) if is_secret and value else value
        con.execute(statement, (key, stored, 1 if is_secret else 0))


def upsert_setting(
    key: str,
    value: str,
    connection=None,
    *,
    include_updated_at: bool = True,
) -> None:
    """Insert or update one setting, sealing non-empty values for secret keys."""

    upsert_settings(
        {key: value},
        connection=connection,
        include_updated_at=include_updated_at,
    )


def upsert_settings(
    values: Mapping[str, str],
    connection=None,
    *,
    include_updated_at: bool = True,
) -> None:
    """Insert or update multiple settings atomically, sealing secret keys."""

    if not values:
        return
    if connection is not None:
        _upsert_settings_on_connection(
            connection, values, include_updated_at=include_updated_at
        )
        return
    with transaction() as con:
        _upsert_settings_on_connection(
            con, values, include_updated_at=include_updated_at
        )

GOODREADS_RSS_SETTINGS_GENERATION_KEY = "goodreads_rss_settings_generation"


def parse_goodreads_rss_settings_generation(raw: object) -> int:
    """Parse a stored Goodreads RSS settings generation counter."""

    if raw is None:
        return 0
    try:
        value = int(str(raw).strip() or "0")
    except ValueError:
        return 0
    return max(0, value)


def read_goodreads_rss_settings_generation(connection=None) -> int:
    """Read the monotonic Goodreads RSS settings generation counter."""

    query = "SELECT value FROM settings WHERE key=?"
    if connection is not None:
        record = connection.execute(
            query, (GOODREADS_RSS_SETTINGS_GENERATION_KEY,)
        ).fetchone()
    else:
        record = row(query, (GOODREADS_RSS_SETTINGS_GENERATION_KEY,))
    if record is None:
        return 0
    return parse_goodreads_rss_settings_generation(record["value"])


def bump_goodreads_rss_settings_generation(connection) -> int:
    """Increment the Goodreads RSS settings generation counter on an open transaction."""

    next_generation = read_goodreads_rss_settings_generation(connection) + 1
    upsert_setting(
        GOODREADS_RSS_SETTINGS_GENERATION_KEY,
        str(next_generation),
        connection=connection,
    )
    return next_generation


MUTED_AUTHORS_SETTING_KEY = "muted_authors"
FOLLOWED_AUTHORS_SETTING_KEY = "followed_authors"
MUTE_RULE_MODES = frozenset({"hide", "label"})
DEFAULT_MUTE_RULE_MODE = "hide"
MAX_MUTE_RULE_LABEL_TEXT_LENGTH = 80


def normalize_mute_rule_mode(raw: object) -> str:
    """Return a valid mute rule mode ('hide' or 'label'), defaulting to 'hide'."""

    cleaned = str(raw or "").strip().casefold()
    if cleaned in MUTE_RULE_MODES:
        return cleaned
    return DEFAULT_MUTE_RULE_MODE


def normalize_mute_rule_label_text(raw: object) -> str:
    """Normalize and trim custom badge text, capping at MAX_MUTE_RULE_LABEL_TEXT_LENGTH."""

    if raw is None:
        return ""
    cleaned = " ".join(unicodedata.normalize("NFKC", str(raw)).split()).strip()
    if len(cleaned) > MAX_MUTE_RULE_LABEL_TEXT_LENGTH:
        cleaned = cleaned[:MAX_MUTE_RULE_LABEL_TEXT_LENGTH].strip()
    return cleaned


def mute_rule_mode(entry: Mapping[str, Any] | None) -> str:
    """Return the effective mode ('hide' or 'label') for a stored mute rule entry."""

    if not isinstance(entry, Mapping):
        return DEFAULT_MUTE_RULE_MODE
    return normalize_mute_rule_mode(entry.get("mode"))


def mute_rule_label_display(entry: Mapping[str, Any]) -> str:
    """Return custom label_text when set, falling back to the rule target name."""

    custom = normalize_mute_rule_label_text(entry.get("label_text"))
    if custom:
        return custom
    return str(entry.get("name") or entry.get("key") or "").strip()


def _attach_mute_rule_fields(
    entry: dict[str, Any],
    *,
    mode: object = None,
    label_text: object = None,
) -> dict[str, Any]:
    normalized_mode = normalize_mute_rule_mode(mode)
    if normalized_mode != DEFAULT_MUTE_RULE_MODE:
        entry["mode"] = normalized_mode
    normalized_label = normalize_mute_rule_label_text(label_text)
    if normalized_label:
        entry["label_text"] = normalized_label
    return entry


def normalize_muted_author_entry(
    name: object,
    key: object = None,
    *,
    mode: object = None,
    label_text: object = None,
) -> dict[str, str] | None:
    """Normalize an author name/key into a canonical Latin-folded entry."""

    raw_name = str(name or "").strip()
    raw_key = str(key or "").strip()
    display_map = book_author_display_map(raw_name) if raw_name else {}
    explicit_keys = {
        _folded_author_match_key(k) or k
        for k in (book_author_identity_keys(raw_key) if raw_key else set())
    }
    if raw_key and not explicit_keys:
        folded = _folded_author_match_key(raw_key)
        if folded:
            explicit_keys.add(folded)

    if display_map:
        folded_pairs = [
            (_folded_author_match_key(candidate_key) or candidate_key, candidate_name or raw_name)
            for candidate_key, candidate_name in display_map.items()
        ]
        if explicit_keys:
            for candidate_key, candidate_name in folded_pairs:
                if candidate_key in explicit_keys:
                    return _attach_mute_rule_fields(
                        {"key": candidate_key, "name": candidate_name},
                        mode=mode,
                        label_text=label_text,
                    )
        first_key, first_name = folded_pairs[0]
        if first_key:
            return _attach_mute_rule_fields(
                {"key": first_key, "name": first_name},
                mode=mode,
                label_text=label_text,
            )

    fallback_key = (
        next(iter(sorted(explicit_keys)))
        if explicit_keys
        else _folded_author_match_key(raw_key or raw_name)
    )
    if not fallback_key:
        return None
    return _attach_mute_rule_fields(
        {"key": fallback_key, "name": raw_name or raw_key or fallback_key},
        mode=mode,
        label_text=label_text,
    )


def parse_muted_authors(raw: object) -> list[dict[str, str]]:
    """Parse stored muted_authors JSON into a deduplicated list of entries."""

    if raw is None or raw == "":
        return []
    parsed: object = raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except (TypeError, json.JSONDecodeError):
            return []
    if not isinstance(parsed, list):
        return []
    result: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in parsed:
        if isinstance(item, Mapping):
            entry = normalize_muted_author_entry(
                item.get("name"),
                item.get("key"),
                mode=item.get("mode"),
                label_text=item.get("label_text"),
            )
        elif isinstance(item, str):
            entry = normalize_muted_author_entry(item)
        else:
            entry = None
        if not entry or entry["key"] in seen:
            continue
        seen.add(entry["key"])
        result.append(entry)
    return result


def muted_authors_list(
    connection=None,
    private: Mapping[str, str] | None = None,
) -> list[dict[str, str]]:
    """Return the profile's muted authors list from the settings table."""

    if private is not None:
        raw = private.get(MUTED_AUTHORS_SETTING_KEY, "")
    else:
        try:
            if connection is not None:
                found = connection.execute(
                    "SELECT value FROM settings WHERE key=?",
                    (MUTED_AUTHORS_SETTING_KEY,),
                ).fetchone()
                raw = (
                    found["value"]
                    if isinstance(found, Mapping)
                    else (found[0] if found else "")
                )
            else:
                found = row(
                    "SELECT value FROM settings WHERE key=?",
                    (MUTED_AUTHORS_SETTING_KEY,),
                )
                raw = found["value"] if found else ""
        except sqlite3.OperationalError:
            return []
    return parse_muted_authors(raw)


def muted_author_keys(
    connection=None,
    private: Mapping[str, str] | None = None,
) -> frozenset[str]:
    """Return the set of Latin-folded hide-mode muted author keys for fast read-time checks."""

    return frozenset(
        item["key"]
        for item in muted_authors_list(connection=connection, private=private)
        if mute_rule_mode(item) == "hide"
    )


def is_book_author_muted(item: Mapping[str, object], muted_keys: Collection[str]) -> bool:
    """Return True if any contributor on the book row matches a muted author key."""

    if not muted_keys:
        return False
    return any(
        (_folded_author_match_key(key) or key) in muted_keys
        for key in book_row_author_identity_keys_readonly(item)
    )


def mute_author(
    name: str,
    *,
    key: str | None = None,
    mode: str | None = None,
    label_text: str | None = None,
    connection=None,
) -> tuple[dict[str, str], list[dict[str, str]], bool]:
    """Append or update a normalized entry in settings.muted_authors atomically."""

    target_mode = normalize_mute_rule_mode(mode)
    entry = normalize_muted_author_entry(
        name,
        key=key,
        mode=target_mode,
        label_text=label_text,
    )
    if entry is None:
        raise ValueError("Author name is required.")

    def _apply(con) -> tuple[dict[str, str], list[dict[str, str]], bool]:
        current = muted_authors_list(connection=con)
        existing_match: tuple[int, dict[str, str]] | None = None
        for idx, existing in enumerate(current):
            if existing["key"] == entry["key"]:
                existing_match = (idx, existing)
                break
        effective_mode = (
            target_mode
            if mode is not None or existing_match is None
            else mute_rule_mode(existing_match[1])
        )
        if effective_mode == "hide":
            current_followed = followed_authors_list(connection=con)
            remaining_followed = [
                item for item in current_followed if item["key"] != entry["key"]
            ]
            if len(remaining_followed) != len(current_followed):
                upsert_setting(
                    FOLLOWED_AUTHORS_SETTING_KEY,
                    json.dumps(remaining_followed, separators=(",", ":")),
                    connection=con,
                )
        if existing_match is not None:
            idx, existing = existing_match
            next_label = (
                normalize_mute_rule_label_text(label_text)
                if label_text is not None
                else normalize_mute_rule_label_text(existing.get("label_text"))
            )
            updated_entry = _attach_mute_rule_fields(
                {"key": existing["key"], "name": existing["name"]},
                mode=effective_mode,
                label_text=next_label,
            )
            if updated_entry == existing:
                return existing, current, False
            updated = [*current[:idx], updated_entry, *current[idx + 1 :]]
            upsert_setting(
                MUTED_AUTHORS_SETTING_KEY,
                json.dumps(updated, separators=(",", ":")),
                connection=con,
            )
            return updated_entry, updated, True
        updated = [*current, entry]
        upsert_setting(
            MUTED_AUTHORS_SETTING_KEY,
            json.dumps(updated, separators=(",", ":")),
            connection=con,
        )
        return entry, updated, True

    if connection is not None:
        return _apply(connection)
    with transaction() as con:
        return _apply(con)


def unmute_author(
    key: str,
    *,
    connection=None,
) -> tuple[dict[str, str] | None, list[dict[str, str]], bool]:
    """Remove a muted author entry by key (or author name) from settings.muted_authors."""

    raw_key = str(key or "").strip()
    if not raw_key:
        raise ValueError("Muted author key is required.")
    target_keys = {raw_key.casefold()}
    normalized = normalize_muted_author_entry(raw_key, key=raw_key)
    if normalized:
        target_keys.add(normalized["key"])
    folded = _folded_author_match_key(raw_key)
    if folded:
        target_keys.add(folded)

    def _apply(con) -> tuple[dict[str, str] | None, list[dict[str, str]], bool]:
        current = muted_authors_list(connection=con)
        removed_entry: dict[str, str] | None = None
        updated: list[dict[str, str]] = []
        for item in current:
            if removed_entry is None and item["key"] in target_keys:
                removed_entry = item
                continue
            updated.append(item)
        if removed_entry is None:
            return None, current, False
        upsert_setting(
            MUTED_AUTHORS_SETTING_KEY,
            json.dumps(updated, separators=(",", ":")),
            connection=con,
        )
        return removed_entry, updated, True

    if connection is not None:
        return _apply(connection)
    with transaction() as con:
        return _apply(con)


def normalize_followed_author_entry(
    name: object,
    key: object = None,
) -> dict[str, str] | None:
    """Normalize an author name/key into a canonical Latin-folded {key, name} entry."""

    return normalize_muted_author_entry(name, key=key)


def parse_followed_authors(raw: object) -> list[dict[str, str]]:
    """Parse stored followed_authors JSON into a deduplicated list of {key, name} dicts."""

    return parse_muted_authors(raw)


def followed_authors_list(
    connection=None,
    private: Mapping[str, str] | None = None,
) -> list[dict[str, str]]:
    """Return the profile's followed authors list from the settings table."""

    if private is not None:
        raw = private.get(FOLLOWED_AUTHORS_SETTING_KEY, "")
    else:
        try:
            if connection is not None:
                found = connection.execute(
                    "SELECT value FROM settings WHERE key=?",
                    (FOLLOWED_AUTHORS_SETTING_KEY,),
                ).fetchone()
                raw = (
                    found["value"]
                    if isinstance(found, Mapping)
                    else (found[0] if found else "")
                )
            else:
                found = row(
                    "SELECT value FROM settings WHERE key=?",
                    (FOLLOWED_AUTHORS_SETTING_KEY,),
                )
                raw = found["value"] if found else ""
        except sqlite3.OperationalError:
            return []
    return parse_followed_authors(raw)


def followed_author_keys(
    connection=None,
    private: Mapping[str, str] | None = None,
) -> frozenset[str]:
    """Return the set of Latin-folded followed author keys for fast read-time checks."""

    return frozenset(
        item["key"]
        for item in followed_authors_list(connection=connection, private=private)
    )


def is_book_author_followed(
    item: Mapping[str, object], followed_keys: Collection[str]
) -> bool:
    """Return True if any contributor on the book row matches a followed author key."""

    if not followed_keys:
        return False
    return any(
        (_folded_author_match_key(key) or key) in followed_keys
        for key in book_row_author_identity_keys_readonly(item)
    )


def follow_author(
    name: str,
    *,
    key: str | None = None,
    connection=None,
) -> tuple[dict[str, str], list[dict[str, str]], bool]:
    """Append a normalized {key, name} entry to settings.followed_authors atomically.

    Also removes any matching hide-mode author from settings.muted_authors to keep
    followed authors and hide-mode mutes mutually exclusive while preserving
    label-mode rules.
    """

    entry = normalize_followed_author_entry(name, key=key)
    if entry is None:
        raise ValueError("Author name is required.")

    def _apply(con) -> tuple[dict[str, str], list[dict[str, str]], bool]:
        current_muted = muted_authors_list(connection=con)
        remaining_muted = [
            item
            for item in current_muted
            if not (item["key"] == entry["key"] and mute_rule_mode(item) == "hide")
        ]
        if len(remaining_muted) != len(current_muted):
            upsert_setting(
                MUTED_AUTHORS_SETTING_KEY,
                json.dumps(remaining_muted, separators=(",", ":")),
                connection=con,
            )
        current = followed_authors_list(connection=con)
        for existing in current:
            if existing["key"] == entry["key"]:
                return existing, current, False
        updated = [*current, entry]
        upsert_setting(
            FOLLOWED_AUTHORS_SETTING_KEY,
            json.dumps(updated, separators=(",", ":")),
            connection=con,
        )
        return entry, updated, True

    if connection is not None:
        return _apply(connection)
    with transaction() as con:
        return _apply(con)


def unfollow_author(
    key: str,
    *,
    connection=None,
) -> tuple[dict[str, str] | None, list[dict[str, str]], bool]:
    """Remove a followed author entry by key (or author name) from settings.followed_authors."""

    raw_key = str(key or "").strip()
    if not raw_key:
        raise ValueError("Followed author key is required.")
    target_keys = {raw_key.casefold()}
    normalized = normalize_followed_author_entry(raw_key, key=raw_key)
    if normalized:
        target_keys.add(normalized["key"])
    folded = _folded_author_match_key(raw_key)
    if folded:
        target_keys.add(folded)

    def _apply(con) -> tuple[dict[str, str] | None, list[dict[str, str]], bool]:
        current = followed_authors_list(connection=con)
        removed_entry: dict[str, str] | None = None
        updated: list[dict[str, str]] = []
        for item in current:
            if removed_entry is None and item["key"] in target_keys:
                removed_entry = item
                continue
            updated.append(item)
        if removed_entry is None:
            return None, current, False
        upsert_setting(
            FOLLOWED_AUTHORS_SETTING_KEY,
            json.dumps(updated, separators=(",", ":")),
            connection=con,
        )
        return removed_entry, updated, True

    if connection is not None:
        return _apply(connection)
    with transaction() as con:
        return _apply(con)


MUTED_SERIES_SETTING_KEY = "muted_series"


def _normalize_muted_series_author_keys(
    author: object = None,
    author_keys: object = None,
) -> list[str]:
    normalized: set[str] = set()
    raw_author = str(author or "").strip()
    if raw_author:
        for candidate_key in book_author_identity_keys(raw_author):
            folded = _folded_author_match_key(candidate_key) or candidate_key
            if folded:
                normalized.add(folded)
        if not normalized:
            folded = _folded_author_match_key(raw_author)
            if folded:
                normalized.add(folded)
    if isinstance(author_keys, Iterable) and not isinstance(author_keys, (str, bytes)):
        for raw_item in author_keys:
            text = str(raw_item or "").strip()
            if not text:
                continue
            item_keys = book_author_identity_keys(text)
            if item_keys:
                for candidate_key in item_keys:
                    folded = _folded_author_match_key(candidate_key) or candidate_key
                    if folded:
                        normalized.add(folded)
            else:
                folded = _folded_author_match_key(text)
                if folded:
                    normalized.add(folded)
    return sorted(normalized)


def normalize_muted_series_entry(
    name: object,
    key: object = None,
    *,
    author: object = None,
    author_keys: object = None,
    mode: object = None,
    label_text: object = None,
) -> dict[str, Any] | None:
    """Normalize a series name/key (and optional author keys) into a canonical entry."""

    raw_name = str(name or "").strip()
    raw_key = str(key or "").strip()
    series_key = canonical_series_key(raw_key or raw_name, series_label=raw_name)
    if not series_key:
        series_key = canonical_series_key(raw_name, series_label=raw_key)
    if not series_key:
        return None
    display_name = raw_name or raw_key or series_key
    normalized_authors = _normalize_muted_series_author_keys(
        author=author,
        author_keys=author_keys,
    )
    entry: dict[str, Any] = {"key": series_key, "name": display_name}
    if normalized_authors:
        entry["author_keys"] = normalized_authors
    return _attach_mute_rule_fields(entry, mode=mode, label_text=label_text)


def parse_muted_series(raw: object) -> list[dict[str, Any]]:
    """Parse stored muted_series JSON into a deduplicated list of series entries."""

    if raw is None or raw == "":
        return []
    parsed: object = raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except (TypeError, json.JSONDecodeError):
            return []
    if not isinstance(parsed, list):
        return []
    result: list[dict[str, Any]] = []
    by_key: dict[str, dict[str, Any]] = {}
    for item in parsed:
        if isinstance(item, Mapping):
            entry = normalize_muted_series_entry(
                item.get("name"),
                item.get("key"),
                author=item.get("author"),
                author_keys=item.get("author_keys"),
                mode=item.get("mode"),
                label_text=item.get("label_text"),
            )
        elif isinstance(item, str):
            entry = normalize_muted_series_entry(item)
        else:
            entry = None
        if not entry:
            continue
        existing = by_key.get(entry["key"])
        if existing is not None:
            merged_authors = sorted(
                set(existing.get("author_keys") or ())
                | set(entry.get("author_keys") or ())
            )
            if merged_authors:
                existing["author_keys"] = merged_authors
            continue
        by_key[entry["key"]] = entry
        result.append(entry)
    return result


def muted_series_list(
    connection=None,
    private: Mapping[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Return the profile's muted series list from the settings table."""

    if private is not None:
        raw = private.get(MUTED_SERIES_SETTING_KEY, "")
    else:
        try:
            if connection is not None:
                found = connection.execute(
                    "SELECT value FROM settings WHERE key=?",
                    (MUTED_SERIES_SETTING_KEY,),
                ).fetchone()
                raw = (
                    found["value"]
                    if isinstance(found, Mapping)
                    else (found[0] if found else "")
                )
            else:
                found = row(
                    "SELECT value FROM settings WHERE key=?",
                    (MUTED_SERIES_SETTING_KEY,),
                )
                raw = found["value"] if found else ""
        except sqlite3.OperationalError:
            return []
    return parse_muted_series(raw)


def _book_row_series_key(item: Mapping[str, object]) -> str:
    series_name = item.get("series_name")
    series_label = item.get("series_label")
    explicit_key = canonical_series_key(series_name, series_label=series_label)
    if explicit_key:
        return explicit_key
    raw_subjects: object = item.get("_raw_genres")
    if raw_subjects is None:
        raw_genres = item.get("genres")
        if raw_genres is None:
            raw_genres = item.get("subjects")
        if isinstance(raw_genres, str):
            try:
                parsed = json.loads(raw_genres)
                raw_subjects = parsed if isinstance(parsed, list) else raw_genres
            except (TypeError, json.JSONDecodeError):
                raw_subjects = raw_genres
        else:
            raw_subjects = raw_genres
    meta = derive_series_metadata(item.get("title"), raw_subjects)
    return canonical_series_key(meta.series_name, series_label=meta.series_label)


def is_book_series_muted(
    item: Mapping[str, object],
    muted_series: Sequence[Mapping[str, Any]],
) -> bool:
    """Return True if the book row belongs to a muted series (with single-word author guard)."""

    if not muted_series:
        return False
    series_key = _book_row_series_key(item)
    if not series_key:
        return False
    return is_series_key_muted(
        series_key,
        book_row_author_identity_keys_readonly(item),
        muted_series,
    )


def mute_series(
    name: str,
    *,
    key: str | None = None,
    author: str | None = None,
    author_keys: Sequence[str] | None = None,
    mode: str | None = None,
    label_text: str | None = None,
    connection=None,
) -> tuple[dict[str, Any], list[dict[str, Any]], bool]:
    """Append or update a normalized series entry in settings.muted_series atomically."""

    target_mode = normalize_mute_rule_mode(mode)
    entry = normalize_muted_series_entry(
        name,
        key=key,
        author=author,
        author_keys=author_keys,
        mode=target_mode,
        label_text=label_text,
    )
    if entry is None:
        raise ValueError("Series name is required.")

    def _apply(con) -> tuple[dict[str, Any], list[dict[str, Any]], bool]:
        current = muted_series_list(connection=con)
        for idx, existing in enumerate(current):
            if existing["key"] == entry["key"]:
                existing_authors = set(existing.get("author_keys") or ())
                new_authors = set(entry.get("author_keys") or ())
                merged = sorted(existing_authors | new_authors)
                next_mode = target_mode if mode is not None else mute_rule_mode(existing)
                next_label = (
                    normalize_mute_rule_label_text(label_text)
                    if label_text is not None
                    else normalize_mute_rule_label_text(existing.get("label_text"))
                )
                updated_entry: dict[str, Any] = {
                    "key": existing["key"],
                    "name": existing["name"],
                }
                if merged:
                    updated_entry["author_keys"] = merged
                _attach_mute_rule_fields(
                    updated_entry,
                    mode=next_mode,
                    label_text=next_label,
                )
                if updated_entry == existing:
                    return existing, current, False
                updated = [*current[:idx], updated_entry, *current[idx + 1 :]]
                upsert_setting(
                    MUTED_SERIES_SETTING_KEY,
                    json.dumps(updated, separators=(",", ":")),
                    connection=con,
                )
                return updated_entry, updated, True
        updated = [*current, entry]
        upsert_setting(
            MUTED_SERIES_SETTING_KEY,
            json.dumps(updated, separators=(",", ":")),
            connection=con,
        )
        return entry, updated, True

    if connection is not None:
        return _apply(connection)
    with transaction() as con:
        return _apply(con)


def unmute_series(
    key: str,
    *,
    connection=None,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]], bool]:
    """Remove a muted series entry by key (or series name) from settings.muted_series."""

    raw_key = str(key or "").strip()
    if not raw_key:
        raise ValueError("Muted series key is required.")
    target_keys = {raw_key.casefold()}
    canonical = canonical_series_key(raw_key)
    if canonical:
        target_keys.add(canonical)

    def _apply(con) -> tuple[dict[str, Any] | None, list[dict[str, Any]], bool]:
        current = muted_series_list(connection=con)
        removed_entry: dict[str, Any] | None = None
        updated: list[dict[str, Any]] = []
        for item in current:
            if removed_entry is None and item["key"] in target_keys:
                removed_entry = item
                continue
            updated.append(item)
        if removed_entry is None:
            return None, current, False
        upsert_setting(
            MUTED_SERIES_SETTING_KEY,
            json.dumps(updated, separators=(",", ":")),
            connection=con,
        )
        return removed_entry, updated, True

    if connection is not None:
        return _apply(connection)
    with transaction() as con:
        return _apply(con)


def held_series_list(connection=None) -> list[dict[str, Any]]:
    """Return the profile's wait-until-complete held series list."""
    query = (
        "SELECT series_key, display_name, author_keys, created_at "
        "FROM held_series ORDER BY created_at ASC, series_key ASC"
    )
    try:
        if connection is not None:
            fetched = connection.execute(query).fetchall()
        else:
            with connect() as con:
                fetched = con.execute(query).fetchall()
    except sqlite3.OperationalError:
        return []
    result: list[dict[str, Any]] = []
    for item in fetched:
        key = canonical_series_key(item["series_key"])
        if not key:
            continue
        name = str(item["display_name"] or "").strip() or key
        raw_authors = item["author_keys"]
        parsed_authors: list[str] = []
        if isinstance(raw_authors, str) and raw_authors.strip():
            try:
                loaded = json.loads(raw_authors)
                if isinstance(loaded, list):
                    parsed_authors = _normalize_muted_series_author_keys(
                        author_keys=[str(v) for v in loaded if isinstance(v, str)]
                    )
            except (TypeError, json.JSONDecodeError):
                parsed_authors = []
        entry: dict[str, Any] = {
            "key": key,
            "name": name,
        }
        if parsed_authors:
            entry["author_keys"] = parsed_authors
        created_at = str(item["created_at"] or "").strip()
        if created_at:
            entry["created_at"] = created_at
        result.append(entry)
    return result


def is_book_series_held(
    item: Mapping[str, object],
    held_series: Sequence[Mapping[str, Any]],
) -> bool:
    """Return True when a book belongs to a wait-until-complete held series."""
    if not held_series:
        return False
    return is_book_series_muted(item, held_series)


def hold_series(
    name: str,
    *,
    key: str | None = None,
    author: str | None = None,
    author_keys: Sequence[str] | None = None,
    connection=None,
) -> tuple[dict[str, Any], list[dict[str, Any]], bool]:
    """Place a series on a wait-until-complete hold atomically."""
    entry = normalize_muted_series_entry(
        name,
        key=key,
        author=author,
        author_keys=author_keys,
    )
    if entry is None:
        raise ValueError("Series name is required.")

    def _apply(con) -> tuple[dict[str, Any], list[dict[str, Any]], bool]:
        existing_row = con.execute(
            "SELECT series_key, display_name, author_keys, created_at "
            "FROM held_series WHERE series_key=?",
            (entry["key"],),
        ).fetchone()
        if existing_row is not None:
            try:
                loaded = json.loads(str(existing_row["author_keys"] or "[]"))
                existing_authors = set(
                    _normalize_muted_series_author_keys(
                        author_keys=loaded if isinstance(loaded, list) else []
                    )
                )
            except (TypeError, json.JSONDecodeError):
                existing_authors = set()
            new_authors = set(entry.get("author_keys") or ())
            merged = sorted(existing_authors | new_authors)
            if merged == sorted(existing_authors):
                current = held_series_list(connection=con)
                matched = next((item for item in current if item["key"] == entry["key"]), entry)
                return matched, current, False
            con.execute(
                "UPDATE held_series SET author_keys=? WHERE series_key=?",
                (json.dumps(merged, separators=(",", ":")), entry["key"]),
            )
            current = held_series_list(connection=con)
            matched = next((item for item in current if item["key"] == entry["key"]), entry)
            return matched, current, True
        author_json = json.dumps(entry.get("author_keys") or [], separators=(",", ":"))
        con.execute(
            "INSERT INTO held_series(series_key, display_name, author_keys) VALUES(?,?,?)",
            (entry["key"], entry["name"], author_json),
        )
        current = held_series_list(connection=con)
        matched = next((item for item in current if item["key"] == entry["key"]), entry)
        return matched, current, True

    if connection is not None:
        return _apply(connection)
    with transaction() as con:
        return _apply(con)


def unhold_series(
    key: str,
    *,
    connection=None,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]], bool]:
    """Release a wait-until-complete series hold by key or series name."""
    raw_key = str(key or "").strip()
    if not raw_key:
        raise ValueError("Held series key is required.")
    target_keys = {raw_key.casefold()}
    canonical = canonical_series_key(raw_key)
    if canonical:
        target_keys.add(canonical)

    def _apply(con) -> tuple[dict[str, Any] | None, list[dict[str, Any]], bool]:
        current = held_series_list(connection=con)
        removed_entry: dict[str, Any] | None = None
        for item in current:
            if item["key"] in target_keys:
                removed_entry = item
                break
        if removed_entry is None:
            return None, current, False
        con.execute(
            "DELETE FROM held_series WHERE series_key=?",
            (removed_entry["key"],),
        )
        updated = held_series_list(connection=con)
        return removed_entry, updated, True

    if connection is not None:
        return _apply(connection)
    with transaction() as con:
        return _apply(con)


MUTED_GENRES_SETTING_KEY = "muted_genres"


def canonical_genre_key(value: object) -> str:
    """Return an NFKC-normalized, whitespace-collapsed, casefolded genre key."""

    raw = unicodedata.normalize("NFKC", str(value or ""))
    cleaned = " ".join(raw.split()).strip(" \t\r\n,;|")
    return cleaned.casefold()


def normalize_muted_genre_entry(
    name: object,
    key: object = None,
    *,
    mode: object = None,
    label_text: object = None,
) -> dict[str, str] | None:
    """Normalize a genre name/key into a canonical entry."""

    raw_name = " ".join(unicodedata.normalize("NFKC", str(name or "")).split()).strip(
        " \t\r\n,;|\u200b"
    )
    raw_key = " ".join(unicodedata.normalize("NFKC", str(key or "")).split()).strip(
        " \t\r\n,;|\u200b"
    )
    genre_key = canonical_genre_key(raw_key or raw_name)
    if not genre_key:
        genre_key = canonical_genre_key(raw_name)
    if not genre_key:
        return None
    display_name = raw_name or raw_key or genre_key
    return _attach_mute_rule_fields(
        {"key": genre_key, "name": display_name},
        mode=mode,
        label_text=label_text,
    )


def parse_muted_genres(raw: object) -> list[dict[str, str]]:
    """Parse stored muted_genres JSON into a deduplicated list of entries."""

    if raw is None or raw == "":
        return []
    parsed: object = raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except (TypeError, json.JSONDecodeError):
            return []
    if not isinstance(parsed, list):
        return []
    result: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in parsed:
        if isinstance(item, Mapping):
            entry = normalize_muted_genre_entry(
                item.get("name"),
                item.get("key"),
                mode=item.get("mode"),
                label_text=item.get("label_text"),
            )
        elif isinstance(item, str):
            entry = normalize_muted_genre_entry(item)
        else:
            entry = None
        if not entry or entry["key"] in seen:
            continue
        seen.add(entry["key"])
        result.append(entry)
    return result


def muted_genres_list(
    connection=None,
    private: Mapping[str, str] | None = None,
) -> list[dict[str, str]]:
    """Return the profile's muted genres list from the settings table."""

    if private is not None:
        raw = private.get(MUTED_GENRES_SETTING_KEY, "")
    else:
        try:
            if connection is not None:
                found = connection.execute(
                    "SELECT value FROM settings WHERE key=?",
                    (MUTED_GENRES_SETTING_KEY,),
                ).fetchone()
                raw = (
                    found["value"]
                    if isinstance(found, Mapping)
                    else (found[0] if found else "")
                )
            else:
                found = row(
                    "SELECT value FROM settings WHERE key=?",
                    (MUTED_GENRES_SETTING_KEY,),
                )
                raw = found["value"] if found else ""
        except sqlite3.OperationalError:
            return []
    return parse_muted_genres(raw)


def muted_genre_keys(
    connection=None,
    private: Mapping[str, str] | None = None,
) -> frozenset[str]:
    """Return the set of canonical hide-mode muted genre keys for fast read-time checks."""

    return frozenset(
        item["key"]
        for item in muted_genres_list(connection=connection, private=private)
        if mute_rule_mode(item) == "hide"
    )


def is_book_genre_muted(
    item: Mapping[str, object],
    muted_keys: Collection[str],
) -> bool:
    """Return True if any normalized subject on the book row matches a muted genre key."""

    if not muted_keys:
        return False
    raw_subjects: object = item.get("_raw_genres")
    if raw_subjects is None:
        raw_subjects = item.get("genres")
    if raw_subjects is None:
        raw_subjects = item.get("subjects")
    if raw_subjects is None or raw_subjects == "":
        return False
    all_subjects = normalize_subjects(raw_subjects, limit=None)
    return any(canonical_genre_key(subject) in muted_keys for subject in all_subjects)


def mute_genre(
    name: str,
    *,
    key: str | None = None,
    mode: str | None = None,
    label_text: str | None = None,
    connection=None,
) -> tuple[dict[str, str], list[dict[str, str]], bool]:
    """Append or update a normalized entry in settings.muted_genres atomically."""

    target_mode = normalize_mute_rule_mode(mode)
    entry = normalize_muted_genre_entry(
        name,
        key=key,
        mode=target_mode,
        label_text=label_text,
    )
    if entry is None:
        raise ValueError("Genre name is required.")

    def _apply(con) -> tuple[dict[str, str], list[dict[str, str]], bool]:
        current = muted_genres_list(connection=con)
        for idx, existing in enumerate(current):
            if existing["key"] == entry["key"]:
                next_mode = target_mode if mode is not None else mute_rule_mode(existing)
                next_label = (
                    normalize_mute_rule_label_text(label_text)
                    if label_text is not None
                    else normalize_mute_rule_label_text(existing.get("label_text"))
                )
                updated_entry = _attach_mute_rule_fields(
                    {"key": existing["key"], "name": existing["name"]},
                    mode=next_mode,
                    label_text=next_label,
                )
                if updated_entry == existing:
                    return existing, current, False
                updated = [*current[:idx], updated_entry, *current[idx + 1 :]]
                upsert_setting(
                    MUTED_GENRES_SETTING_KEY,
                    json.dumps(updated, separators=(",", ":")),
                    connection=con,
                )
                return updated_entry, updated, True
        updated = [*current, entry]
        upsert_setting(
            MUTED_GENRES_SETTING_KEY,
            json.dumps(updated, separators=(",", ":")),
            connection=con,
        )
        return entry, updated, True

    if connection is not None:
        return _apply(connection)
    with transaction() as con:
        return _apply(con)


def unmute_genre(
    key: str,
    *,
    connection=None,
) -> tuple[dict[str, str] | None, list[dict[str, str]], bool]:
    """Remove a muted genre entry by key (or genre name) from settings.muted_genres."""

    raw_key = str(key or "").strip()
    if not raw_key:
        raise ValueError("Muted genre key is required.")
    target_keys = {raw_key.casefold()}
    canonical = canonical_genre_key(raw_key)
    if canonical:
        target_keys.add(canonical)

    def _apply(con) -> tuple[dict[str, str] | None, list[dict[str, str]], bool]:
        current = muted_genres_list(connection=con)
        removed_entry: dict[str, str] | None = None
        updated: list[dict[str, str]] = []
        for item in current:
            if removed_entry is None and item["key"] in target_keys:
                removed_entry = item
                continue
            updated.append(item)
        if removed_entry is None:
            return None, current, False
        upsert_setting(
            MUTED_GENRES_SETTING_KEY,
            json.dumps(updated, separators=(",", ":")),
            connection=con,
        )
        return removed_entry, updated, True

    if connection is not None:
        return _apply(connection)
    with transaction() as con:
        return _apply(con)


def matched_personal_rule_labels(
    item: Mapping[str, object],
    *,
    muted_authors: Sequence[Mapping[str, Any]] = (),
    muted_series: Sequence[Mapping[str, Any]] = (),
    muted_genres: Sequence[Mapping[str, Any]] = (),
) -> list[dict[str, str]]:
    """Return matched label-mode author, series, and genre rules for a book row."""

    label_authors = [
        entry for entry in muted_authors if mute_rule_mode(entry) == "label"
    ]
    label_series = [
        entry for entry in muted_series if mute_rule_mode(entry) == "label"
    ]
    label_genres = [
        entry for entry in muted_genres if mute_rule_mode(entry) == "label"
    ]
    if not label_authors and not label_series and not label_genres:
        return []

    matches: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()

    if label_authors:
        item_author_keys = {
            _folded_author_match_key(k) or k
            for k in book_row_author_identity_keys_readonly(item)
        }
        if item_author_keys:
            for entry in label_authors:
                entry_key = str(entry.get("key") or "").strip()
                if not entry_key or ("author", entry_key) in seen:
                    continue
                if entry_key in item_author_keys:
                    seen.add(("author", entry_key))
                    matches.append(
                        {
                            "kind": "author",
                            "key": entry_key,
                            "name": str(entry.get("name") or entry_key),
                            "label": mute_rule_label_display(entry),
                        }
                    )

    if label_series:
        series_key = _book_row_series_key(item)
        if series_key:
            item_author_identity_keys = book_row_author_identity_keys_readonly(item)
            for entry in label_series:
                entry_key = str(entry.get("key") or "").strip()
                if not entry_key or ("series", entry_key) in seen:
                    continue
                if is_series_key_muted(
                    series_key,
                    item_author_identity_keys,
                    [entry],
                    include_label_mode=True,
                ):
                    seen.add(("series", entry_key))
                    matches.append(
                        {
                            "kind": "series",
                            "key": entry_key,
                            "name": str(entry.get("name") or entry_key),
                            "label": mute_rule_label_display(entry),
                        }
                    )

    if label_genres:
        raw_subjects: object = item.get("_raw_genres")
        if raw_subjects is None:
            raw_subjects = item.get("genres")
        if raw_subjects is None:
            raw_subjects = item.get("subjects")
        if raw_subjects is not None and raw_subjects != "":
            item_genre_keys = {
                canonical_genre_key(subject)
                for subject in normalize_subjects(raw_subjects, limit=None)
            }
            item_genre_keys.discard("")
            if item_genre_keys:
                for entry in label_genres:
                    entry_key = str(entry.get("key") or "").strip()
                    if not entry_key or ("genre", entry_key) in seen:
                        continue
                    if entry_key in item_genre_keys:
                        seen.add(("genre", entry_key))
                        matches.append(
                            {
                                "kind": "genre",
                                "key": entry_key,
                                "name": str(entry.get("name") or entry_key),
                                "label": mute_rule_label_display(entry),
                            }
                        )

    return matches


CONTENT_WARNING_TERMS_SETTING_KEY = "content_warning_terms"
CONTENT_WARNING_MODE_SETTING_KEY = "content_warning_mode"
CONTENT_WARNING_MODES = frozenset({"flag", "hide"})
DEFAULT_CONTENT_WARNING_MODE = "flag"
_CONTENT_WARNING_WORD_CHAR_RE = re.compile(r"\w", re.UNICODE)


def canonical_content_warning_key(value: object) -> str:
    """Return an NFKC-normalized, whitespace-collapsed, casefolded content warning key."""

    raw = unicodedata.normalize("NFKC", str(value or ""))
    cleaned = " ".join(raw.split()).strip(" \t\r\n,;|\u200b")
    return cleaned.casefold()


def normalize_content_warning_entry(
    name: object,
    key: object = None,
) -> dict[str, str] | None:
    """Normalize a personal content warning term into a canonical {key, name} entry."""

    raw_name = " ".join(unicodedata.normalize("NFKC", str(name or "")).split()).strip(
        " \t\r\n,;|\u200b"
    )
    raw_key = " ".join(unicodedata.normalize("NFKC", str(key or "")).split()).strip(
        " \t\r\n,;|\u200b"
    )
    term_key = canonical_content_warning_key(raw_key or raw_name)
    if not term_key:
        term_key = canonical_content_warning_key(raw_name)
    if not term_key:
        return None
    display_name = raw_name or raw_key or term_key
    return {"key": term_key, "name": display_name}


def parse_content_warning_terms(raw: object) -> list[dict[str, str]]:
    """Parse stored content_warning_terms JSON into a deduplicated list of {key, name} dicts."""

    if raw is None or raw == "":
        return []
    parsed: object = raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except (TypeError, json.JSONDecodeError):
            return []
    if not isinstance(parsed, list):
        return []
    result: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in parsed:
        if isinstance(item, Mapping):
            entry = normalize_content_warning_entry(item.get("name"), item.get("key"))
        elif isinstance(item, str):
            entry = normalize_content_warning_entry(item)
        else:
            entry = None
        if not entry or entry["key"] in seen:
            continue
        seen.add(entry["key"])
        result.append(entry)
    return result


def content_warning_terms_list(
    connection=None,
    private: Mapping[str, str] | None = None,
) -> list[dict[str, str]]:
    """Return the profile's personal content warning terms from the settings table."""

    if private is not None:
        raw = private.get(CONTENT_WARNING_TERMS_SETTING_KEY, "")
    else:
        try:
            if connection is not None:
                found = connection.execute(
                    "SELECT value FROM settings WHERE key=?",
                    (CONTENT_WARNING_TERMS_SETTING_KEY,),
                ).fetchone()
                raw = (
                    found["value"]
                    if isinstance(found, Mapping)
                    else (found[0] if found else "")
                )
            else:
                found = row(
                    "SELECT value FROM settings WHERE key=?",
                    (CONTENT_WARNING_TERMS_SETTING_KEY,),
                )
                raw = found["value"] if found else ""
        except sqlite3.OperationalError:
            return []
    return parse_content_warning_terms(raw)


def normalize_content_warning_mode(raw: object) -> str:
    """Return a valid content warning mode ('flag' or 'hide'), defaulting to 'flag'."""

    cleaned = str(raw or "").strip().casefold()
    if cleaned in CONTENT_WARNING_MODES:
        return cleaned
    return DEFAULT_CONTENT_WARNING_MODE


def content_warning_mode(
    connection=None,
    private: Mapping[str, str] | None = None,
) -> str:
    """Return the profile's content warning mode ('flag' or 'hide')."""

    if private is not None:
        raw = private.get(CONTENT_WARNING_MODE_SETTING_KEY, "")
    else:
        try:
            if connection is not None:
                found = connection.execute(
                    "SELECT value FROM settings WHERE key=?",
                    (CONTENT_WARNING_MODE_SETTING_KEY,),
                ).fetchone()
                raw = (
                    found["value"]
                    if isinstance(found, Mapping)
                    else (found[0] if found else "")
                )
            else:
                found = row(
                    "SELECT value FROM settings WHERE key=?",
                    (CONTENT_WARNING_MODE_SETTING_KEY,),
                )
                raw = found["value"] if found else ""
        except sqlite3.OperationalError:
            return DEFAULT_CONTENT_WARNING_MODE
    return normalize_content_warning_mode(raw)


def add_content_warning_term(
    term: str,
    *,
    key: str | None = None,
    connection=None,
) -> tuple[dict[str, str], list[dict[str, str]], bool]:
    """Append a normalized {key, name} entry to settings.content_warning_terms atomically."""

    entry = normalize_content_warning_entry(term, key=key)
    if entry is None:
        raise ValueError("Content warning term is required.")

    def _apply(con) -> tuple[dict[str, str], list[dict[str, str]], bool]:
        current = content_warning_terms_list(connection=con)
        for existing in current:
            if existing["key"] == entry["key"]:
                return existing, current, False
        updated = [*current, entry]
        upsert_setting(
            CONTENT_WARNING_TERMS_SETTING_KEY,
            json.dumps(updated, separators=(",", ":")),
            connection=con,
        )
        return entry, updated, True

    if connection is not None:
        return _apply(connection)
    with transaction() as con:
        return _apply(con)


def remove_content_warning_term(
    key: str,
    *,
    connection=None,
) -> tuple[dict[str, str] | None, list[dict[str, str]], bool]:
    """Remove a content warning term by key (or term text) from settings.content_warning_terms."""

    raw_key = str(key or "").strip()
    if not raw_key:
        raise ValueError("Content warning key is required.")
    target_keys = {raw_key.casefold()}
    canonical = canonical_content_warning_key(raw_key)
    if canonical:
        target_keys.add(canonical)

    def _apply(con) -> tuple[dict[str, str] | None, list[dict[str, str]], bool]:
        current = content_warning_terms_list(connection=con)
        removed_entry: dict[str, str] | None = None
        updated: list[dict[str, str]] = []
        for item in current:
            if removed_entry is None and item["key"] in target_keys:
                removed_entry = item
                continue
            updated.append(item)
        if removed_entry is None:
            return None, current, False
        upsert_setting(
            CONTENT_WARNING_TERMS_SETTING_KEY,
            json.dumps(updated, separators=(",", ":")),
            connection=con,
        )
        return removed_entry, updated, True

    if connection is not None:
        return _apply(connection)
    with transaction() as con:
        return _apply(con)


SNOOZE_MONTHS_SETTING_KEY = "snooze_months"
SNOOZE_MONTHS_CHOICES = (1, 3, 6, 12)
DEFAULT_SNOOZE_MONTHS = 3


def normalize_snooze_months(raw: object) -> int:
    """Return how many months Snooze lasts, defaulting to three."""

    cleaned = str(raw or "").strip()
    return next(
        (months for months in SNOOZE_MONTHS_CHOICES if str(months) == cleaned),
        DEFAULT_SNOOZE_MONTHS,
    )


def set_content_warning_mode(
    mode: str,
    *,
    connection=None,
) -> str:
    """Persist the profile's content warning mode ('flag' or 'hide')."""

    cleaned = str(mode or "").strip().casefold()
    if cleaned not in CONTENT_WARNING_MODES:
        raise ValueError("Content warning mode must be 'flag' or 'hide'.")

    def _apply(con) -> str:
        upsert_setting(
            CONTENT_WARNING_MODE_SETTING_KEY,
            cleaned,
            connection=con,
        )
        return cleaned

    if connection is not None:
        return _apply(connection)
    with transaction() as con:
        return _apply(con)


@functools.lru_cache(maxsize=512)
def _compile_content_warning_pattern(canonical_term: str) -> re.Pattern[str] | None:
    """Compile a case-insensitive word-boundary regex for a canonical warning term."""

    tokens = [part for part in canonical_term.split() if part]
    if not tokens:
        return None
    body = r"\s+".join(re.escape(part) for part in tokens)
    prefix = r"(?<!\w)" if _CONTENT_WARNING_WORD_CHAR_RE.match(tokens[0][0]) else ""
    suffix = r"(?!\w)" if _CONTENT_WARNING_WORD_CHAR_RE.match(tokens[-1][-1]) else ""
    return re.compile(f"{prefix}{body}{suffix}", re.IGNORECASE | re.UNICODE)


def _normalize_content_warning_haystack(text: object) -> str:
    raw = unicodedata.normalize("NFKC", str(text or ""))
    return " ".join(raw.split()).casefold()


def matched_content_warnings(
    item: Mapping[str, object],
    terms: Collection[Mapping[str, str] | str],
) -> list[str]:
    """Return display names of personal content warning terms matching the book."""

    if not terms:
        return []
    normalized_terms: list[tuple[str, str]] = []
    seen_keys: set[str] = set()
    for term in terms:
        if isinstance(term, Mapping):
            entry = normalize_content_warning_entry(term.get("name"), term.get("key"))
        else:
            entry = normalize_content_warning_entry(term)
        if not entry or entry["key"] in seen_keys:
            continue
        seen_keys.add(entry["key"])
        normalized_terms.append((entry["key"], entry["name"]))
    if not normalized_terms:
        return []

    haystack_parts: list[str] = []
    description = item.get("description")
    if description:
        normalized_desc = _normalize_content_warning_haystack(description)
        if normalized_desc:
            haystack_parts.append(normalized_desc)

    raw_subjects: object = item.get("_raw_genres")
    if raw_subjects is None:
        raw_subjects = item.get("genres")
    if raw_subjects is None:
        raw_subjects = item.get("subjects")
    if raw_subjects is not None and raw_subjects != "":
        for subject in normalize_subjects(raw_subjects, limit=None):
            normalized_subject = _normalize_content_warning_haystack(subject)
            if normalized_subject:
                haystack_parts.append(normalized_subject)

    note = item.get("content_warnings")
    if note:
        normalized_note = _normalize_content_warning_haystack(note)
        if normalized_note:
            haystack_parts.append(normalized_note)

    if not haystack_parts:
        return []

    matches: list[str] = []
    for term_key, display_name in normalized_terms:
        pattern = _compile_content_warning_pattern(term_key)
        if pattern is None:
            continue
        if any(pattern.search(part) for part in haystack_parts):
            matches.append(display_name)
    return matches


def normalize_content_warnings_note(value: object) -> str | None:
    if value is None:
        return None
    cleaned = str(value).replace("\r\n", "\n").replace("\r", "\n").strip()
    return cleaned or None


def merge_content_warnings_notes(*notes: object) -> str | None:
    """Combine distinct content warning notes in order, deduplicating identical entries."""

    merged_lines: list[str] = []
    seen_keys: set[str] = set()
    for note in notes:
        normalized = normalize_content_warnings_note(note)
        if not normalized:
            continue
        for raw_line in normalized.split("\n"):
            line = raw_line.strip()
            if not line:
                continue
            dedupe_key = " ".join(unicodedata.normalize("NFKC", line).split()).casefold()
            if dedupe_key in seen_keys:
                continue
            seen_keys.add(dedupe_key)
            merged_lines.append(line)
    if not merged_lines:
        return None
    return "\n".join(merged_lines)


EXTERNAL_LINK_TEMPLATES_SETTING_KEY = "external_link_templates"
MAX_EXTERNAL_LINK_TEMPLATES = 8
MAX_EXTERNAL_LINK_LABEL_LENGTH = 60
MAX_EXTERNAL_LINK_URL_LENGTH = 500
MAX_EXTERNAL_LINK_ID_LENGTH = 64
SUPPORTED_EXTERNAL_LINK_PLACEHOLDERS = (
    "isbn",
    "isbn13",
    "isbn10",
    "title",
    "author",
    "query",
)
_EXTERNAL_LINK_SAMPLE_VALUES: dict[str, str] = {
    "isbn": "9780143127741",
    "isbn13": "9780143127741",
    "isbn10": "0143127748",
    "title": "Piranesi",
    "author": "Susanna Clarke",
    "query": "Piranesi Susanna Clarke",
}
_EXTERNAL_LINK_ID_SAFE_RE = re.compile(r"[^a-z0-9_-]+")
_EXTERNAL_LINK_WHITESPACE_RE = re.compile(r"[\s\x00-\x1f\x7f]")


def _normalize_external_link_id(raw_id: object, label: str, index: int) -> str:
    candidate = str(raw_id or "").strip().lower()
    if candidate:
        cleaned = _EXTERNAL_LINK_ID_SAFE_RE.sub("-", candidate).strip("-_")
        if cleaned:
            return cleaned[:MAX_EXTERNAL_LINK_ID_LENGTH]
    slug = _EXTERNAL_LINK_ID_SAFE_RE.sub("-", label.strip().lower()).strip("-_")
    if slug:
        return slug[:MAX_EXTERNAL_LINK_ID_LENGTH]
    return f"link-{index + 1}"


def validate_external_link_template(
    entry: Mapping[str, object],
    *,
    index: int = 0,
) -> dict[str, object]:
    """Validate and normalize a single external link template entry."""

    label = str(entry.get("label") or "").strip()
    if not label:
        raise ValueError("Enter a label for each external link template.")
    if len(label) > MAX_EXTERNAL_LINK_LABEL_LENGTH:
        raise ValueError(
            f"Link label must be {MAX_EXTERNAL_LINK_LABEL_LENGTH} characters or fewer."
        )

    url_template = str(entry.get("url_template") or "").strip()
    if not url_template:
        raise ValueError(
            "Enter an https:// URL template containing at least one placeholder such as {isbn}, {title}, {author}, or {query}."
        )
    if len(url_template) > MAX_EXTERNAL_LINK_URL_LENGTH:
        raise ValueError(
            f"URL template must be {MAX_EXTERNAL_LINK_URL_LENGTH} characters or fewer."
        )
    if _EXTERNAL_LINK_WHITESPACE_RE.search(url_template):
        raise ValueError(
            "URL template must not contain spaces or control characters. Use placeholders like {title} or {query} instead."
        )
    lowered = url_template.lower()
    if not lowered.startswith("https://"):
        raise ValueError(
            "URL template must start with https:// (http, javascript, and data URLs are not allowed)."
        )

    has_placeholder = any(
        f"{{{token}}}" in url_template
        for token in SUPPORTED_EXTERNAL_LINK_PLACEHOLDERS
    )
    if not has_placeholder:
        raise ValueError(
            "URL template must include at least one supported placeholder: {isbn}, {isbn13}, {isbn10}, {title}, {author}, or {query}."
        )

    sample_url = url_template
    for token, sample in _EXTERNAL_LINK_SAMPLE_VALUES.items():
        sample_url = sample_url.replace(f"{{{token}}}", quote(sample, safe=""))

    try:
        parsed = urlsplit(sample_url)
        _ = parsed.port
    except ValueError as exc:
        raise ValueError(
            "Enter a valid https:// URL template (for example, https://search.worldcat.org/search?q={query})."
        ) from exc

    if parsed.scheme != "https":
        raise ValueError("URL template must use the https:// scheme.")
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise ValueError(
            "URL template must not include embedded credentials (username or password)."
        )
    if not parsed.hostname or "." not in parsed.hostname:
        raise ValueError(
            "Enter a valid https:// URL template with a full domain name."
        )

    enabled_raw = entry.get("enabled", True)
    enabled = (
        bool(enabled_raw)
        if isinstance(enabled_raw, bool)
        else str(enabled_raw).strip().lower() not in {"0", "false", "no", "off", ""}
    )

    return {
        "id": _normalize_external_link_id(entry.get("id"), label, index),
        "label": label,
        "url_template": url_template,
        "enabled": enabled,
    }


def parse_external_link_templates(raw: object) -> list[dict[str, object]]:
    """Parse stored external_link_templates JSON into validated template dicts."""

    if raw is None or raw == "":
        return []
    parsed: object = raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except (TypeError, json.JSONDecodeError):
            return []
    if not isinstance(parsed, list):
        return []
    result: list[dict[str, object]] = []
    seen_ids: set[str] = set()
    for idx, item in enumerate(parsed):
        if len(result) >= MAX_EXTERNAL_LINK_TEMPLATES:
            break
        if not isinstance(item, Mapping):
            continue
        try:
            normalized = validate_external_link_template(item, index=idx)
        except ValueError:
            continue
        base_id = str(normalized["id"])
        unique_id = base_id
        suffix = 2
        while unique_id in seen_ids:
            trim_len = MAX_EXTERNAL_LINK_ID_LENGTH - len(f"-{suffix}")
            unique_id = f"{base_id[:trim_len]}-{suffix}"
            suffix += 1
        normalized["id"] = unique_id
        seen_ids.add(unique_id)
        result.append(normalized)
    return result


def external_link_templates_list(
    connection=None,
    private: Mapping[str, str] | None = None,
) -> list[dict[str, object]]:
    """Return the profile's saved external link templates from the settings table."""

    if private is not None:
        raw = private.get(EXTERNAL_LINK_TEMPLATES_SETTING_KEY, "")
    else:
        try:
            if connection is not None:
                found = connection.execute(
                    "SELECT value FROM settings WHERE key=?",
                    (EXTERNAL_LINK_TEMPLATES_SETTING_KEY,),
                ).fetchone()
                raw = (
                    found["value"]
                    if isinstance(found, Mapping)
                    else (found[0] if found else "")
                )
            else:
                found = row(
                    "SELECT value FROM settings WHERE key=?",
                    (EXTERNAL_LINK_TEMPLATES_SETTING_KEY,),
                )
                raw = found["value"] if found else ""
        except sqlite3.OperationalError:
            return []
    return parse_external_link_templates(raw)


def save_external_link_templates(
    templates: Collection[Mapping[str, object]],
    *,
    connection=None,
) -> list[dict[str, object]]:
    """Validate and save up to 8 profile-scoped external link templates."""

    items = list(templates)
    if len(items) > MAX_EXTERNAL_LINK_TEMPLATES:
        raise ValueError(
            f"You can save at most {MAX_EXTERNAL_LINK_TEMPLATES} external link templates."
        )
    normalized_list: list[dict[str, object]] = []
    seen_ids: set[str] = set()
    for idx, item in enumerate(items):
        normalized = validate_external_link_template(item, index=idx)
        base_id = str(normalized["id"])
        unique_id = base_id
        suffix = 2
        while unique_id in seen_ids:
            trim_len = MAX_EXTERNAL_LINK_ID_LENGTH - len(f"-{suffix}")
            unique_id = f"{base_id[:trim_len]}-{suffix}"
            suffix += 1
        normalized["id"] = unique_id
        seen_ids.add(unique_id)
        normalized_list.append(normalized)

    payload = json.dumps(normalized_list, separators=(",", ":"))
    if connection is not None:
        upsert_setting(
            EXTERNAL_LINK_TEMPLATES_SETTING_KEY,
            payload,
            connection=connection,
        )
        return normalized_list
    with transaction() as con:
        upsert_setting(
            EXTERNAL_LINK_TEMPLATES_SETTING_KEY,
            payload,
            connection=con,
        )
    return normalized_list


def mutate_external_link_templates(
    operation: str,
    *,
    template_id: str | None = None,
    label: str | None = None,
    url_template: str | None = None,
    enabled: bool | None = None,
    connection=None,
) -> tuple[dict[str, object] | None, list[dict[str, object]], bool]:
    """Apply a single external link mutation (add, toggle, delete) atomically against current profile state."""

    op = str(operation or "").strip().lower()
    if op not in {"add", "toggle", "delete"}:
        raise ValueError(
            "Unsupported external link operation. Use add, toggle, or delete."
        )

    if op == "add":
        candidate = validate_external_link_template(
            {
                "id": template_id or "",
                "label": label or "",
                "url_template": url_template or "",
                "enabled": True if enabled is None else enabled,
            }
        )
    else:
        target_id = str(template_id or "").strip()
        if not target_id:
            raise ValueError("External link template ID is required.")

    def _apply(
        con,
    ) -> tuple[dict[str, object] | None, list[dict[str, object]], bool]:
        current = external_link_templates_list(connection=con)
        if op == "add":
            if len(current) >= MAX_EXTERNAL_LINK_TEMPLATES:
                raise ValueError(
                    f"You can save at most {MAX_EXTERNAL_LINK_TEMPLATES} external link templates."
                )
            existing_ids = {str(item["id"]) for item in current}
            base_id = str(candidate["id"])
            unique_id = base_id
            suffix = 2
            while unique_id in existing_ids:
                trim_len = MAX_EXTERNAL_LINK_ID_LENGTH - len(f"-{suffix}")
                unique_id = f"{base_id[:trim_len]}-{suffix}"
                suffix += 1
            added = {**candidate, "id": unique_id}
            updated = [*current, added]
            upsert_setting(
                EXTERNAL_LINK_TEMPLATES_SETTING_KEY,
                json.dumps(updated, separators=(",", ":")),
                connection=con,
            )
            return added, updated, True

        if op == "toggle":
            toggled: dict[str, object] | None = None
            updated = []
            for item in current:
                if toggled is None and str(item["id"]) == target_id:
                    next_enabled = (
                        not bool(item["enabled"])
                        if enabled is None
                        else bool(enabled)
                    )
                    toggled = {**item, "enabled": next_enabled}
                    updated.append(toggled)
                else:
                    updated.append(item)
            if toggled is None:
                return None, current, False
            upsert_setting(
                EXTERNAL_LINK_TEMPLATES_SETTING_KEY,
                json.dumps(updated, separators=(",", ":")),
                connection=con,
            )
            return toggled, updated, True

        # op == "delete"
        removed: dict[str, object] | None = None
        updated = []
        for item in current:
            if removed is None and str(item["id"]) == target_id:
                removed = item
                continue
            updated.append(item)
        if removed is None:
            return None, current, False
        upsert_setting(
            EXTERNAL_LINK_TEMPLATES_SETTING_KEY,
            json.dumps(updated, separators=(",", ":")),
            connection=con,
        )
        return removed, updated, True

    if connection is not None:
        return _apply(connection)
    with transaction() as con:
        return _apply(con)


SAVED_FILTER_PRESETS_SETTING_KEY = "saved_filter_presets"
MAX_SAVED_FILTER_PRESETS = 24
MAX_FILTER_PRESET_NAME_LENGTH = 40
MAX_FILTER_PRESET_ID_LENGTH = 64
MAX_FILTER_PRESET_SEARCH_LENGTH = 200
MAX_FILTER_PRESET_GENRE_LENGTH = 100
MAX_FILTER_PRESET_TAG_LENGTH = 40
MAX_FILTER_PRESET_INCLUDE_GENRES = 20
MAX_FILTER_PRESET_EXCLUDE_GENRES = 20
MAX_FILTER_PRESET_TEXT_LENGTH = 120
MAX_FILTER_PRESET_AUTHOR_LENGTH = 200
MAX_FILTER_PRESET_SERIES_KEY_LENGTH = 200
MAX_FILTER_PRESET_SOURCE_LENGTH = 64
MAX_FILTER_PRESET_CUSTOM_FIELD_SLUG_LENGTH = 64
MAX_FILTER_PRESET_CUSTOM_FIELD_VALUE_LENGTH = 500
VALID_FILTER_PRESET_CUSTOM_FIELD_OPERATORS = ("eq", "contains")
MIN_FILTER_PRESET_PUBLICATION_YEAR = 1000
MAX_FILTER_PRESET_PUBLICATION_YEAR = 2100
VALID_FILTER_PRESET_VIEWS = ("discover", "saved", "history")
VALID_FILTER_PRESET_LENGTHS = ("", "short", "medium", "long")
VALID_FILTER_PRESET_HISTORY_LENGTHS = ("", "short", "medium", "long", "unknown")
VALID_FILTER_PRESET_SERIES_MODES = ("all", "standalone", "started_series", "series_starter")
VALID_FILTER_PRESET_AUTHOR_FAMILIARITIES = (
    "all",
    "read_authors",
    "new_authors",
    "followed_authors",
)
VALID_FILTER_PRESET_RELEASE_STATUSES = ("all", "published", "upcoming")
VALID_FILTER_PRESET_BOOK_FORMATS = ("", "print", "ebook", "audiobook")
VALID_FILTER_PRESET_SEARCH_MODES = ("literal", "semantic")
VALID_FILTER_PRESET_DISCOVER_SORTS = ("score", "release_asc", "contrast", "neutral")
VALID_FILTER_PRESET_SHORTLIST_SORTS = (
    "score",
    "custom",
    "release_asc",
    "oldest_saved",
    "newest_saved",
    "published_newest",
    "published_oldest",
    "shortest",
    "longest",
    "title",
    "author",
)
VALID_FILTER_PRESET_HISTORY_SORTS = (
    "recent",
    "oldest",
    "score_high",
    "score_low",
    "rating_high",
    "rating_low",
    "title",
    "author",
)
VALID_FILTER_PRESET_HISTORY_RATINGS = (
    "all",
    "rated",
    "5",
    "4",
    "3",
    "2",
    "1",
    "unrated",
)
VALID_FILTER_PRESET_HISTORY_EXCLUSIONS = ("all", "included", "excluded")
VALID_FILTER_PRESET_HISTORY_INVENTORY_STATUSES = (
    "all",
    "unverified",
    "present",
    "missing",
)
VALID_FILTER_PRESET_HISTORY_COPY_CONDITIONS = (
    "",
    "fine",
    "good",
    "fair",
    "worn",
    "damaged",
)
VALID_FILTER_PRESET_HISTORY_PACES = ("", "slow", "medium", "fast")
VALID_FILTER_PRESET_HISTORY_MOODS = (
    "adventurous",
    "challenging",
    "dark",
    "emotional",
    "funny",
    "hopeful",
    "informative",
    "inspiring",
    "lighthearted",
    "mysterious",
    "reflective",
    "relaxing",
    "sad",
    "tense",
)
VALID_FILTER_PRESET_HISTORY_MISSING_METADATA = (
    "",
    "any",
    "page_count",
    "audio_minutes",
    "cover_url",
    "isbn",
    "genres",
    "original_language",
    "country",
    "moods",
    "pace",
)
_FILTER_PRESET_ID_SAFE_RE = re.compile(r"[^a-z0-9_-]+")


def _normalize_filter_preset_id(raw_id: object, name: str, index: int) -> str:
    candidate = str(raw_id or "").strip().lower()
    if candidate:
        cleaned = _FILTER_PRESET_ID_SAFE_RE.sub("-", candidate).strip("-_")
        if cleaned:
            return cleaned[:MAX_FILTER_PRESET_ID_LENGTH]
    slug = _FILTER_PRESET_ID_SAFE_RE.sub("-", name.strip().lower()).strip("-_")
    if slug:
        return slug[:MAX_FILTER_PRESET_ID_LENGTH]
    return f"view-{index + 1}"


def _parse_filter_preset_year(raw: object, field_label: str) -> int | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool):
        raise ValueError(
            f"{field_label} must be a four-digit year between "
            f"{MIN_FILTER_PRESET_PUBLICATION_YEAR} and {MAX_FILTER_PRESET_PUBLICATION_YEAR}."
        )
    if isinstance(raw, int):
        year = raw
    elif isinstance(raw, str):
        cleaned = raw.strip()
        if not cleaned:
            return None
        if not re.fullmatch(r"\d{4}", cleaned):
            raise ValueError(
                f"{field_label} must be a four-digit year between "
                f"{MIN_FILTER_PRESET_PUBLICATION_YEAR} and {MAX_FILTER_PRESET_PUBLICATION_YEAR}."
            )
        year = int(cleaned)
    else:
        raise ValueError(
            f"{field_label} must be a four-digit year between "
            f"{MIN_FILTER_PRESET_PUBLICATION_YEAR} and {MAX_FILTER_PRESET_PUBLICATION_YEAR}."
        )
    if year < MIN_FILTER_PRESET_PUBLICATION_YEAR or year > MAX_FILTER_PRESET_PUBLICATION_YEAR:
        raise ValueError(
            f"{field_label} must be between "
            f"{MIN_FILTER_PRESET_PUBLICATION_YEAR} and {MAX_FILTER_PRESET_PUBLICATION_YEAR}."
        )
    return year


def _parse_filter_preset_source_id(raw: object) -> int | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool):
        raise ValueError("Source ID must be a positive integer.")
    if isinstance(raw, int):
        source_id = raw
    elif isinstance(raw, str):
        cleaned = raw.strip()
        if not cleaned:
            return None
        if not re.fullmatch(r"[1-9]\d*", cleaned):
            raise ValueError("Source ID must be a positive integer.")
        source_id = int(cleaned)
    else:
        raise ValueError("Source ID must be a positive integer.")
    if source_id <= 0:
        raise ValueError("Source ID must be a positive integer.")
    return source_id


def validate_saved_filter_preset(
    entry: Mapping[str, object],
    *,
    index: int = 0,
) -> dict[str, object]:
    """Validate and normalize a single saved filter preset entry."""

    name = str(entry.get("name") or "").strip()
    if not name:
        raise ValueError("Enter a name for this saved view.")
    if len(name) > MAX_FILTER_PRESET_NAME_LENGTH:
        raise ValueError(
            f"Saved view name must be {MAX_FILTER_PRESET_NAME_LENGTH} characters or fewer."
        )

    view = str(entry.get("view") or "").strip().lower()
    if view not in VALID_FILTER_PRESET_VIEWS:
        raise ValueError("Saved view must target discover, saved, or history.")

    raw_filters = entry.get("filters")
    if raw_filters is None:
        filters_map: Mapping[str, object] = {}
    elif isinstance(raw_filters, Mapping):
        filters_map = raw_filters
    else:
        raise ValueError("Saved view filters must be an object.")

    q_raw = filters_map.get("q")
    q = str(q_raw).strip() if isinstance(q_raw, str) else ""
    if len(q) > MAX_FILTER_PRESET_SEARCH_LENGTH:
        q = q[:MAX_FILTER_PRESET_SEARCH_LENGTH]

    genres_raw = filters_map.get("genres")
    genre_raw = filters_map.get("genre")
    genres: list[str] = []
    seen_included: set[str] = set()
    if isinstance(genres_raw, list):
        for item in genres_raw:
            if len(genres) >= MAX_FILTER_PRESET_INCLUDE_GENRES:
                break
            if not isinstance(item, str):
                continue
            cleaned = item.strip()[:MAX_FILTER_PRESET_GENRE_LENGTH]
            lowered = cleaned.lower()
            if not cleaned or lowered in seen_included:
                continue
            seen_included.add(lowered)
            genres.append(cleaned)
    elif isinstance(genre_raw, str):
        cleaned_single = genre_raw.strip()[:MAX_FILTER_PRESET_GENRE_LENGTH]
        if cleaned_single:
            seen_included.add(cleaned_single.lower())
            genres.append(cleaned_single)
    genre = genres[0] if genres else ""

    exclude_raw = filters_map.get("exclude_genres")
    exclude_genres: list[str] = []
    seen_excluded: set[str] = set()
    if isinstance(exclude_raw, list):
        for item in exclude_raw:
            if len(exclude_genres) >= MAX_FILTER_PRESET_EXCLUDE_GENRES:
                break
            if not isinstance(item, str):
                continue
            cleaned = item.strip()[:MAX_FILTER_PRESET_GENRE_LENGTH]
            lowered = cleaned.lower()
            if not cleaned or lowered in seen_included or lowered in seen_excluded:
                continue
            seen_excluded.add(lowered)
            exclude_genres.append(cleaned)

    published_after = _parse_filter_preset_year(
        filters_map.get("published_after"), "From year"
    )
    published_before = _parse_filter_preset_year(
        filters_map.get("published_before"), "To year"
    )
    if (
        published_after is not None
        and published_before is not None
        and published_after > published_before
    ):
        raise ValueError("From year must be earlier than or equal to To year.")

    length_raw = filters_map.get("length")
    length = str(length_raw).strip().lower() if isinstance(length_raw, str) else ""
    if view == "history":
        if length == "all":
            length = ""
        if length not in VALID_FILTER_PRESET_HISTORY_LENGTHS:
            raise ValueError(
                "Length filter must be empty, short, medium, long, or unknown."
            )
    elif length not in VALID_FILTER_PRESET_LENGTHS:
        raise ValueError("Length filter must be empty, short, medium, or long.")

    series_raw = filters_map.get("series_mode")
    series_mode = (
        str(series_raw).strip().lower()
        if isinstance(series_raw, str) and series_raw.strip()
        else "all"
    )
    if series_mode not in VALID_FILTER_PRESET_SERIES_MODES:
        raise ValueError("Series filter must be all, standalone, started_series, or series_starter.")

    author_familiarity_raw = filters_map.get("author_familiarity")
    author_familiarity = (
        str(author_familiarity_raw).strip().lower()
        if isinstance(author_familiarity_raw, str) and author_familiarity_raw.strip()
        else "all"
    )
    if author_familiarity not in VALID_FILTER_PRESET_AUTHOR_FAMILIARITIES:
        raise ValueError(
            "Author filter must be all, read_authors, new_authors, or followed_authors."
        )

    release_status_raw = filters_map.get("release_status")
    release_status = (
        str(release_status_raw).strip().lower()
        if isinstance(release_status_raw, str) and release_status_raw.strip()
        else "all"
    )
    if release_status not in VALID_FILTER_PRESET_RELEASE_STATUSES:
        raise ValueError("Release filter must be all, published, or upcoming.")

    tags_raw = filters_map.get("tags")
    tag_raw = filters_map.get("tag")
    exclude_tags_raw = filters_map.get("exclude_tags")
    if view in ("saved", "history"):
        if isinstance(tags_raw, list):
            tags = normalize_personal_tags(tags_raw)
        elif isinstance(tag_raw, str) and normalize_single_personal_tag(tag_raw):
            tags = normalize_personal_tags([tag_raw])
        else:
            tags = []
        included_tag_keys = {item.casefold() for item in tags}
        exclude_tags = [
            item
            for item in (
                normalize_personal_tags(exclude_tags_raw)
                if isinstance(exclude_tags_raw, list)
                else []
            )
            if item.casefold() not in included_tag_keys
        ]
        tag = tags[0] if tags else ""
    else:
        tags = []
        exclude_tags = []
        tag = ''

    owned_only_raw = filters_map.get("owned_only")
    if view in ("saved", "history"):
        if owned_only_raw is None:
            owned_only = False
        elif isinstance(owned_only_raw, bool):
            owned_only = owned_only_raw
        else:
            raise ValueError("Owned filter must be a boolean.")
    else:
        owned_only = False

    book_format_raw = filters_map.get("book_format")
    if view in ("saved", "history"):
        if book_format_raw is None:
            book_format = ""
        elif isinstance(book_format_raw, str):
            book_format = book_format_raw.strip().lower()
            if book_format not in VALID_FILTER_PRESET_BOOK_FORMATS:
                raise ValueError(
                    "Format filter must be empty, print, ebook, or audiobook."
                )
        else:
            raise ValueError(
                "Format filter must be empty, print, ebook, or audiobook."
            )
    else:
        book_format = ""

    search_mode_raw = filters_map.get("search_mode")
    if search_mode_raw is None or (
        isinstance(search_mode_raw, str) and not search_mode_raw.strip()
    ):
        search_mode = "literal"
    elif isinstance(search_mode_raw, str):
        search_mode = search_mode_raw.strip().lower()
        if search_mode not in VALID_FILTER_PRESET_SEARCH_MODES:
            raise ValueError("Search mode must be literal or semantic.")
    else:
        raise ValueError("Search mode must be literal or semantic.")

    award_raw = filters_map.get("award")
    award = str(award_raw).strip()[:200] if isinstance(award_raw, str) else ""

    honor_level_raw = filters_map.get("honor_level")
    if honor_level_raw is None or (
        isinstance(honor_level_raw, str) and not honor_level_raw.strip()
    ):
        honor_level = ""
    elif isinstance(honor_level_raw, str):
        honor_level = honor_level_raw.strip().lower()
        if honor_level not in {
            "winner",
            "shortlist",
            "finalist",
            "longlist",
            "nominee",
            "honor",
        }:
            raise ValueError(
                "Honor level filter must be empty, winner, shortlist, finalist, longlist, nominee, or honor."
            )
    else:
        raise ValueError(
            "Honor level filter must be empty, winner, shortlist, finalist, longlist, nominee, or honor."
        )

    source_id: int | None = None
    sort: str | None = None
    if view == "discover":
        source_id = _parse_filter_preset_source_id(filters_map.get("source_id"))
        sort_raw = filters_map.get("sort")
        if isinstance(sort_raw, str):
            sort_clean = sort_raw.strip().lower()
            if sort_clean in ("release_asc", "contrast", "neutral"):
                sort = sort_clean
    elif view == "saved":
        sort_raw = filters_map.get("sort")
        if sort_raw is None or (isinstance(sort_raw, str) and not sort_raw.strip()):
            sort = "score"
        elif isinstance(sort_raw, str):
            sort_clean = sort_raw.strip().lower()
            if sort_clean not in VALID_FILTER_PRESET_SHORTLIST_SORTS:
                raise ValueError("Choose a valid Shortlist sort order.")
            sort = sort_clean
        else:
            raise ValueError("Choose a valid Shortlist sort order.")
    else:
        sort_raw = filters_map.get("sort")
        if sort_raw is None or (isinstance(sort_raw, str) and not sort_raw.strip()):
            sort = "recent"
        elif isinstance(sort_raw, str):
            sort_clean = sort_raw.strip().lower()
            if sort_clean not in VALID_FILTER_PRESET_HISTORY_SORTS:
                raise ValueError("Choose a valid Reading History sort order.")
            sort = sort_clean
        else:
            raise ValueError("Choose a valid Reading History sort order.")

    normalized_filters: dict[str, object] = {
        "q": q,
        "genre": genre,
        "genres": genres,
        "exclude_genres": exclude_genres,
        "published_after": published_after,
        "published_before": published_before,
        "length": length,
        "series_mode": series_mode,
        "author_familiarity": author_familiarity,
        "release_status": release_status,
        "source_id": source_id,
        "sort": sort,
        "tag": tag,
        "owned_only": owned_only,
        "book_format": book_format,
        "search_mode": search_mode,
        "award": award,
        "honor_level": honor_level,
    }
    normalized_filters["tags"] = tags
    normalized_filters["exclude_tags"] = exclude_tags

    if view in ("saved", "history"):
        custom_field_raw = filters_map.get("custom_field")
        if custom_field_raw is not None:
            if not isinstance(custom_field_raw, Mapping):
                raise ValueError(
                    "Custom field filter must be an object with field, operator, and value."
                )
            cf_field_raw = custom_field_raw.get("field")
            if cf_field_raw is None:
                cf_field = ""
            elif isinstance(cf_field_raw, str):
                cf_field = cf_field_raw.strip().lower()[
                    :MAX_FILTER_PRESET_CUSTOM_FIELD_SLUG_LENGTH
                ]
            else:
                raise ValueError("Custom field filter field must be a string.")

            cf_operator_raw = custom_field_raw.get("operator")
            if cf_operator_raw is None or (
                isinstance(cf_operator_raw, str) and not cf_operator_raw.strip()
            ):
                cf_operator = "eq"
            elif isinstance(cf_operator_raw, str):
                cf_operator = cf_operator_raw.strip().lower()
                if cf_operator not in VALID_FILTER_PRESET_CUSTOM_FIELD_OPERATORS:
                    raise ValueError(
                        "Custom field filter operator must be eq or contains."
                    )
            else:
                raise ValueError(
                    "Custom field filter operator must be eq or contains."
                )

            cf_value_raw = custom_field_raw.get("value")
            if cf_value_raw is None:
                cf_value = ""
            elif isinstance(cf_value_raw, bool):
                cf_value = "true" if cf_value_raw else "false"
            elif isinstance(cf_value_raw, (int, float)):
                if not math.isfinite(cf_value_raw):
                    raise ValueError("Custom field filter value must be finite.")
                cf_value = str(cf_value_raw)[:MAX_FILTER_PRESET_CUSTOM_FIELD_VALUE_LENGTH]
            elif isinstance(cf_value_raw, str):
                cf_value = cf_value_raw.strip()[
                    :MAX_FILTER_PRESET_CUSTOM_FIELD_VALUE_LENGTH
                ]
            else:
                raise ValueError("Custom field filter value must be a string.")

            if cf_field and cf_value:
                normalized_filters["custom_field"] = {
                    "field": cf_field,
                    "operator": cf_operator,
                    "value": cf_value,
                }

    if view == "saved":
        challenge_raw = filters_map.get("challenge_filter")
        challenge_filter = ""
        if challenge_raw is None or (
            isinstance(challenge_raw, str)
            and challenge_raw.strip().lower() in ("", "all")
        ):
            challenge_filter = ""
        elif isinstance(challenge_raw, bool):
            raise ValueError(
                "Challenge filter must be all, any, none, or a challenge ID."
            )
        elif isinstance(challenge_raw, int):
            if challenge_raw <= 0 or challenge_raw > 9_007_199_254_740_991:
                raise ValueError(
                    "Challenge filter must be all, any, none, or a challenge ID."
                )
            challenge_filter = str(challenge_raw)
        elif isinstance(challenge_raw, str):
            cleaned_challenge = challenge_raw.strip().lower()
            if cleaned_challenge in ("any", "none"):
                challenge_filter = cleaned_challenge
            elif (
                cleaned_challenge.isascii()
                and cleaned_challenge.isdigit()
                and not cleaned_challenge.startswith("0")
                and 1 <= int(cleaned_challenge) <= 9_007_199_254_740_991
            ):
                challenge_filter = cleaned_challenge
            else:
                raise ValueError(
                    "Challenge filter must be all, any, none, or a challenge ID."
                )
        else:
            raise ValueError(
                "Challenge filter must be all, any, none, or a challenge ID."
            )
        if challenge_filter:
            normalized_filters["challenge_filter"] = challenge_filter

    if view == "history":
        rating_raw = filters_map.get("rating")
        if rating_raw is None or (isinstance(rating_raw, str) and not rating_raw.strip()):
            rating = "all"
        elif isinstance(rating_raw, str):
            rating = rating_raw.strip().lower()
            if rating not in VALID_FILTER_PRESET_HISTORY_RATINGS:
                raise ValueError("Choose a valid Reading History rating filter.")
        else:
            raise ValueError("Choose a valid Reading History rating filter.")

        year_raw = filters_map.get("year")
        if year_raw is None or (isinstance(year_raw, str) and not year_raw.strip()):
            year = "all"
        elif isinstance(year_raw, bool):
            raise ValueError("Year filter must be all, undated, or a four-digit year.")
        elif isinstance(year_raw, int):
            if year_raw < 1000 or year_raw > 9999:
                raise ValueError("Year filter must be all, undated, or a four-digit year.")
            year = str(year_raw)
        elif isinstance(year_raw, str):
            year_clean = year_raw.strip().lower()
            if year_clean in ("all", "undated"):
                year = year_clean
            elif re.fullmatch(r"\d{4}", year_clean) and 1000 <= int(year_clean) <= 9999:
                year = year_clean
            else:
                raise ValueError("Year filter must be all, undated, or a four-digit year.")
        else:
            raise ValueError("Year filter must be all, undated, or a four-digit year.")

        author_raw = filters_map.get("author")
        author = (
            str(author_raw).strip()[:MAX_FILTER_PRESET_AUTHOR_LENGTH]
            if isinstance(author_raw, str)
            else ""
        )

        series_key_raw = filters_map.get("series_key")
        series_key = (
            str(series_key_raw).strip()[:MAX_FILTER_PRESET_SERIES_KEY_LENGTH]
            if isinstance(series_key_raw, str)
            else ""
        )

        source_raw = filters_map.get("source")
        source_val = (
            str(source_raw).strip()[:MAX_FILTER_PRESET_SOURCE_LENGTH]
            if isinstance(source_raw, str) and source_raw.strip()
            else "all"
        )

        exclusion_raw = filters_map.get("exclusion")
        if exclusion_raw is None or (
            isinstance(exclusion_raw, str) and not exclusion_raw.strip()
        ):
            exclusion = "all"
        elif isinstance(exclusion_raw, str):
            exclusion = exclusion_raw.strip().lower()
            if exclusion not in VALID_FILTER_PRESET_HISTORY_EXCLUSIONS:
                raise ValueError("Exclusion filter must be all, included, or excluded.")
        else:
            raise ValueError("Exclusion filter must be all, included, or excluded.")

        shelf_raw = filters_map.get("shelf_location")
        shelf_location = (
            str(shelf_raw).strip()[:MAX_FILTER_PRESET_TEXT_LENGTH]
            if isinstance(shelf_raw, str)
            else ""
        )

        inventory_raw = filters_map.get("inventory_status")
        if inventory_raw is None or (
            isinstance(inventory_raw, str) and not inventory_raw.strip()
        ):
            inventory_status = "all"
        elif isinstance(inventory_raw, str):
            inventory_status = inventory_raw.strip().lower()
            if inventory_status not in VALID_FILTER_PRESET_HISTORY_INVENTORY_STATUSES:
                raise ValueError(
                    "Inventory status filter must be all, unverified, present, or missing."
                )
        else:
            raise ValueError(
                "Inventory status filter must be all, unverified, present, or missing."
            )

        condition_raw = filters_map.get("copy_condition")
        if condition_raw is None or (
            isinstance(condition_raw, str) and not condition_raw.strip()
        ):
            copy_condition = ""
        elif isinstance(condition_raw, str):
            copy_condition = condition_raw.strip().lower()
            if copy_condition not in VALID_FILTER_PRESET_HISTORY_COPY_CONDITIONS:
                raise ValueError(
                    "Copy condition filter must be empty, fine, good, fair, worn, or damaged."
                )
        else:
            raise ValueError(
                "Copy condition filter must be empty, fine, good, fair, worn, or damaged."
            )

        acq_raw = filters_map.get("acquisition_source")
        acquisition_source = (
            str(acq_raw).strip()[:MAX_FILTER_PRESET_TEXT_LENGTH]
            if isinstance(acq_raw, str)
            else ""
        )

        rec_by_raw = filters_map.get("recommended_by")
        recommended_by = (
            str(rec_by_raw).strip()[:MAX_FILTER_PRESET_TEXT_LENGTH]
            if isinstance(rec_by_raw, str)
            else ""
        )

        on_loan_raw = filters_map.get("on_loan_only")
        if on_loan_raw is None:
            on_loan_only = False
        elif isinstance(on_loan_raw, bool):
            on_loan_only = on_loan_raw
        else:
            raise ValueError("On-loan filter must be a boolean.")

        on_hold_raw = filters_map.get("on_hold_only")
        if on_hold_raw is None:
            on_hold_only = False
        elif isinstance(on_hold_raw, bool):
            on_hold_only = on_hold_raw
        else:
            raise ValueError("On-hold filter must be a boolean.")

        pace_raw = filters_map.get("pace")
        if pace_raw is None or (isinstance(pace_raw, str) and not pace_raw.strip()):
            pace = ""
        elif isinstance(pace_raw, str):
            pace = pace_raw.strip().lower()
            if pace not in VALID_FILTER_PRESET_HISTORY_PACES:
                raise ValueError("Pace filter must be empty, slow, medium, or fast.")
        else:
            raise ValueError("Pace filter must be empty, slow, medium, or fast.")

        moods_raw = filters_map.get("moods")
        moods: list[str] = []
        if moods_raw is None:
            moods = []
        elif isinstance(moods_raw, list):
            seen_moods: set[str] = set()
            for item in moods_raw:
                if not isinstance(item, str):
                    raise ValueError("Moods filter must be a list of valid mood slugs.")
                cleaned_mood = item.strip().lower()
                if not cleaned_mood:
                    continue
                if cleaned_mood not in VALID_FILTER_PRESET_HISTORY_MOODS:
                    raise ValueError("Moods filter must only contain valid mood slugs.")
                if cleaned_mood not in seen_moods:
                    seen_moods.add(cleaned_mood)
                    moods.append(cleaned_mood)
            moods.sort(key=VALID_FILTER_PRESET_HISTORY_MOODS.index)
        else:
            raise ValueError("Moods filter must be a list of valid mood slugs.")

        missing_raw = filters_map.get("missing_metadata")
        if missing_raw is None or (
            isinstance(missing_raw, str) and not missing_raw.strip()
        ):
            missing_metadata = ""
        elif isinstance(missing_raw, str):
            missing_metadata = missing_raw.strip().lower()
            if missing_metadata not in VALID_FILTER_PRESET_HISTORY_MISSING_METADATA:
                raise ValueError("Choose a valid missing metadata filter.")
        else:
            raise ValueError("Choose a valid missing metadata filter.")

        setting_place_raw = filters_map.get("setting_place")
        setting_place = (
            str(setting_place_raw).strip()[:MAX_FILTER_PRESET_TEXT_LENGTH]
            if isinstance(setting_place_raw, str)
            else ""
        )

        setting_period_raw = filters_map.get("setting_period")
        setting_period = (
            str(setting_period_raw).strip()[:MAX_FILTER_PRESET_TEXT_LENGTH]
            if isinstance(setting_period_raw, str)
            else ""
        )

        normalized_filters.update(
            {
                "rating": rating,
                "year": year,
                "author": author,
                "series_key": series_key,
                "source": source_val,
                "exclusion": exclusion,
                "shelf_location": shelf_location,
                "inventory_status": inventory_status,
                "copy_condition": copy_condition,
                "acquisition_source": acquisition_source,
                "recommended_by": recommended_by,
                "on_loan_only": on_loan_only,
                "on_hold_only": on_hold_only,
                "pace": pace,
                "moods": moods,
                "missing_metadata": missing_metadata,
                "setting_place": setting_place,
                "setting_period": setting_period,
            }
        )

    return {
        "id": _normalize_filter_preset_id(entry.get("id"), name, index),
        "name": name,
        "view": view,
        "filters": normalized_filters,
    }


def parse_saved_filter_presets(raw: object) -> list[dict[str, object]]:
    """Parse stored saved_filter_presets JSON into validated preset dicts."""

    if raw is None or raw == "":
        return []
    parsed: object = raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except (TypeError, json.JSONDecodeError):
            return []
    if not isinstance(parsed, list):
        return []
    result: list[dict[str, object]] = []
    seen_ids: set[str] = set()
    seen_names: set[tuple[str, str]] = set()
    for idx, item in enumerate(parsed):
        if len(result) >= MAX_SAVED_FILTER_PRESETS:
            break
        if not isinstance(item, Mapping):
            continue
        try:
            normalized = validate_saved_filter_preset(item, index=idx)
        except ValueError:
            continue
        name_key = (str(normalized["view"]), str(normalized["name"]).casefold())
        if name_key in seen_names:
            continue
        seen_names.add(name_key)
        base_id = str(normalized["id"])
        unique_id = base_id
        suffix = 2
        while unique_id in seen_ids:
            trim_len = MAX_FILTER_PRESET_ID_LENGTH - len(f"-{suffix}")
            unique_id = f"{base_id[:trim_len]}-{suffix}"
            suffix += 1
        normalized["id"] = unique_id
        seen_ids.add(unique_id)
        result.append(normalized)
    return result


def saved_filter_presets_list(
    connection=None,
    private: Mapping[str, str] | None = None,
) -> list[dict[str, object]]:
    """Return the profile's saved filter presets from the settings table."""

    if private is not None:
        raw = private.get(SAVED_FILTER_PRESETS_SETTING_KEY, "")
    else:
        try:
            if connection is not None:
                found = connection.execute(
                    "SELECT value FROM settings WHERE key=?",
                    (SAVED_FILTER_PRESETS_SETTING_KEY,),
                ).fetchone()
                raw = (
                    found["value"]
                    if isinstance(found, Mapping)
                    else (found[0] if found else "")
                )
            else:
                found = row(
                    "SELECT value FROM settings WHERE key=?",
                    (SAVED_FILTER_PRESETS_SETTING_KEY,),
                )
                raw = found["value"] if found else ""
        except sqlite3.OperationalError:
            return []
    return parse_saved_filter_presets(raw)


def save_saved_filter_presets(
    presets: Collection[Mapping[str, object]],
    *,
    connection=None,
) -> list[dict[str, object]]:
    """Validate and save up to 12 profile-scoped filter presets."""

    items = list(presets)
    if len(items) > MAX_SAVED_FILTER_PRESETS:
        raise ValueError(
            f"You can save at most {MAX_SAVED_FILTER_PRESETS} saved views."
        )
    normalized_list: list[dict[str, object]] = []
    seen_ids: set[str] = set()
    seen_names: set[tuple[str, str]] = set()
    for idx, item in enumerate(items):
        normalized = validate_saved_filter_preset(item, index=idx)
        name_key = (str(normalized["view"]), str(normalized["name"]).casefold())
        if name_key in seen_names:
            raise ValueError(
                f'A saved view named "{normalized["name"]}" already exists.'
            )
        seen_names.add(name_key)
        base_id = str(normalized["id"])
        unique_id = base_id
        suffix = 2
        while unique_id in seen_ids:
            trim_len = MAX_FILTER_PRESET_ID_LENGTH - len(f"-{suffix}")
            unique_id = f"{base_id[:trim_len]}-{suffix}"
            suffix += 1
        normalized["id"] = unique_id
        seen_ids.add(unique_id)
        normalized_list.append(normalized)

    payload = json.dumps(normalized_list, separators=(",", ":"))
    if connection is not None:
        upsert_setting(
            SAVED_FILTER_PRESETS_SETTING_KEY,
            payload,
            connection=connection,
        )
        return normalized_list
    with transaction() as con:
        upsert_setting(
            SAVED_FILTER_PRESETS_SETTING_KEY,
            payload,
            connection=con,
        )
    return normalized_list


def mutate_saved_filter_presets(
    operation: str,
    *,
    preset_id: str | None = None,
    name: str | None = None,
    view: str | None = None,
    filters: Mapping[str, object] | None = None,
    connection=None,
) -> tuple[dict[str, object] | None, list[dict[str, object]], bool]:
    """Apply a single filter preset mutation (add, update, delete) atomically against current profile state."""

    op = str(operation or "").strip().lower()
    if op not in {"add", "update", "delete"}:
        raise ValueError("Unsupported filter preset operation. Use add, update, or delete.")

    if op == "add":
        candidate = validate_saved_filter_preset(
            {
                "id": preset_id or "",
                "name": name or "",
                "view": view or "",
                "filters": filters if isinstance(filters, Mapping) else {},
            }
        )
    else:
        target_id = str(preset_id or "").strip()
        if not target_id:
            raise ValueError("Saved view ID is required.")

    def _apply(
        con,
    ) -> tuple[dict[str, object] | None, list[dict[str, object]], bool]:
        current = saved_filter_presets_list(connection=con)
        if op == "add":
            if len(current) >= MAX_SAVED_FILTER_PRESETS:
                raise ValueError(
                    f"You can save at most {MAX_SAVED_FILTER_PRESETS} saved views."
                )
            candidate_view = str(candidate["view"])
            candidate_name_norm = str(candidate["name"]).casefold()
            for existing in current:
                if (
                    str(existing["view"]) == candidate_view
                    and str(existing["name"]).casefold() == candidate_name_norm
                ):
                    raise ValueError(
                        f'A saved view named "{candidate["name"]}" already exists.'
                    )
            existing_ids = {str(item["id"]) for item in current}
            base_id = str(candidate["id"])
            unique_id = base_id
            suffix = 2
            while unique_id in existing_ids:
                trim_len = MAX_FILTER_PRESET_ID_LENGTH - len(f"-{suffix}")
                unique_id = f"{base_id[:trim_len]}-{suffix}"
                suffix += 1
            added = {**candidate, "id": unique_id}
            updated = [*current, added]
            upsert_setting(
                SAVED_FILTER_PRESETS_SETTING_KEY,
                json.dumps(updated, separators=(",", ":")),
                connection=con,
            )
            return added, updated, True

        if op == "update":
            target_index = -1
            existing_target: dict[str, object] | None = None
            for idx, item in enumerate(current):
                if str(item["id"]) == target_id:
                    target_index = idx
                    existing_target = item
                    break
            if existing_target is None:
                raise ValueError("Saved view not found.")

            existing_view = str(existing_target["view"])
            if view is not None and str(view).strip():
                requested_view = str(view).strip().lower()
                if requested_view != existing_view:
                    raise ValueError("Saved view cannot change its target view.")

            next_name = name if name is not None else str(existing_target["name"])
            next_filters = (
                filters
                if isinstance(filters, Mapping)
                else (
                    existing_target["filters"]
                    if isinstance(existing_target.get("filters"), Mapping)
                    else {}
                )
            )
            validated = validate_saved_filter_preset(
                {
                    "id": target_id,
                    "name": next_name,
                    "view": existing_view,
                    "filters": next_filters,
                },
                index=target_index,
            )
            validated["id"] = target_id
            next_name_norm = str(validated["name"]).casefold()
            for other in current:
                if (
                    str(other["id"]) != target_id
                    and str(other["view"]) == existing_view
                    and str(other["name"]).casefold() == next_name_norm
                ):
                    raise ValueError(
                        f'A saved view named "{validated["name"]}" already exists.'
                    )
            changed = validated != existing_target
            updated = [
                validated if idx == target_index else item
                for idx, item in enumerate(current)
            ]
            if changed:
                upsert_setting(
                    SAVED_FILTER_PRESETS_SETTING_KEY,
                    json.dumps(updated, separators=(",", ":")),
                    connection=con,
                )
            return validated, updated, changed

        # op == "delete"
        removed: dict[str, object] | None = None
        updated = []
        for item in current:
            if removed is None and str(item["id"]) == target_id:
                removed = item
                continue
            updated.append(item)
        if removed is None:
            return None, current, False
        upsert_setting(
            SAVED_FILTER_PRESETS_SETTING_KEY,
            json.dumps(updated, separators=(",", ":")),
            connection=con,
        )
        return removed, updated, True

    if connection is not None:
        return _apply(connection)
    with transaction() as con:
        return _apply(con)


READING_GOALS_SETTING_KEY = "reading_goals"
READING_GOAL_MIN_YEAR = 1000
READING_GOAL_MAX_YEAR = 9999
READING_GOAL_MIN_BOOKS = 1
READING_GOAL_MAX_BOOKS = 5000
READING_GOAL_MIN_PAGES = 1
READING_GOAL_MAX_PAGES = 1_000_000
READING_GOAL_MIN_HOURS = 1
READING_GOAL_MAX_HOURS = 10_000
MAX_READING_GOAL_YEARS = 100

_READING_GOAL_YEAR_RE = re.compile(r"^[1-9][0-9]{3}$")
_READING_GOAL_ASCII_INT_RE = re.compile(r"^[0-9]+$")


def validate_reading_goal_year(raw: object) -> str:
    """Validate and normalize a 4-digit ASCII calendar year string."""

    if isinstance(raw, bool):
        raise ValueError("Reading goal year must be a four-digit year (e.g. 2026).")
    if isinstance(raw, int):
        year_text = str(raw)
    elif isinstance(raw, str):
        year_text = raw.strip()
    else:
        raise ValueError("Reading goal year must be a four-digit year (e.g. 2026).")
    if not _READING_GOAL_YEAR_RE.fullmatch(year_text):
        raise ValueError("Reading goal year must be a four-digit year (e.g. 2026).")
    year_int = int(year_text)
    if year_int < READING_GOAL_MIN_YEAR or year_int > READING_GOAL_MAX_YEAR:
        raise ValueError("Reading goal year must be a four-digit year (e.g. 2026).")
    return year_text


def validate_reading_goal_target(
    raw: object,
    *,
    label: str,
    min_value: int,
    max_value: int,
) -> int | None:
    """Validate an optional positive integer reading goal target."""

    if raw is None:
        return None
    if isinstance(raw, bool):
        raise ValueError(
            f"{label} must be a whole number between {min_value:,} and {max_value:,}."
        )
    if isinstance(raw, int):
        parsed = raw
    elif isinstance(raw, str):
        trimmed = raw.strip()
        if not trimmed:
            return None
        if not _READING_GOAL_ASCII_INT_RE.fullmatch(trimmed):
            raise ValueError(
                f"{label} must be a whole number between {min_value:,} and {max_value:,}."
            )
        parsed = int(trimmed)
    else:
        raise ValueError(
            f"{label} must be a whole number between {min_value:,} and {max_value:,}."
        )
    if parsed < min_value or parsed > max_value:
        raise ValueError(
            f"{label} must be a whole number between {min_value:,} and {max_value:,}."
        )
    return parsed


def parse_reading_goals(raw: object) -> dict[str, dict[str, int | None]]:
    """Parse stored reading_goals JSON into a validated year -> goal mapping."""

    if raw is None or raw == "":
        return {}
    parsed: object = raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except (TypeError, json.JSONDecodeError):
            return {}
    if not isinstance(parsed, Mapping):
        return {}
    result: dict[str, dict[str, int | None]] = {}
    for raw_year, raw_entry in parsed.items():
        if len(result) >= MAX_READING_GOAL_YEARS:
            break
        if not isinstance(raw_entry, Mapping):
            continue
        try:
            year_key = validate_reading_goal_year(raw_year)
            books_target = validate_reading_goal_target(
                raw_entry.get("books_target"),
                label="Books target",
                min_value=READING_GOAL_MIN_BOOKS,
                max_value=READING_GOAL_MAX_BOOKS,
            )
            pages_target = validate_reading_goal_target(
                raw_entry.get("pages_target"),
                label="Pages target",
                min_value=READING_GOAL_MIN_PAGES,
                max_value=READING_GOAL_MAX_PAGES,
            )
            hours_target = validate_reading_goal_target(
                raw_entry.get("hours_target"),
                label="Listening hours target",
                min_value=READING_GOAL_MIN_HOURS,
                max_value=READING_GOAL_MAX_HOURS,
            )
        except ValueError:
            continue
        if books_target is None and pages_target is None and hours_target is None:
            continue
        entry: dict[str, int | None] = {
            "books_target": books_target,
            "pages_target": pages_target,
        }
        if hours_target is not None:
            entry["hours_target"] = hours_target
        result[year_key] = entry
    return dict(sorted(result.items(), key=lambda item: item[0], reverse=True))


def reading_goals_map(
    connection=None,
    private: Mapping[str, str] | None = None,
) -> dict[str, dict[str, int | None]]:
    """Return the profile's per-year reading goals from the settings table."""

    if private is not None:
        raw = private.get(READING_GOALS_SETTING_KEY, "")
    else:
        try:
            if connection is not None:
                found = connection.execute(
                    "SELECT value FROM settings WHERE key=?",
                    (READING_GOALS_SETTING_KEY,),
                ).fetchone()
                raw = (
                    found["value"]
                    if isinstance(found, Mapping)
                    else (found[0] if found else "")
                )
            else:
                found = row(
                    "SELECT value FROM settings WHERE key=?",
                    (READING_GOALS_SETTING_KEY,),
                )
                raw = found["value"] if found else ""
        except sqlite3.OperationalError:
            return {}
    return parse_reading_goals(raw)


def mutate_reading_goal(
    year: object,
    *,
    books_target: object = None,
    pages_target: object = None,
    hours_target: object = None,
    clear: bool = False,
    connection=None,
) -> tuple[dict[str, int | None] | None, dict[str, dict[str, int | None]], bool]:
    """Atomically set, update, or clear a single year's reading goal."""

    year_key = validate_reading_goal_year(year)
    if clear:
        next_goal: dict[str, int | None] | None = None
    else:
        parsed_books = validate_reading_goal_target(
            books_target,
            label="Books target",
            min_value=READING_GOAL_MIN_BOOKS,
            max_value=READING_GOAL_MAX_BOOKS,
        )
        parsed_pages = validate_reading_goal_target(
            pages_target,
            label="Pages target",
            min_value=READING_GOAL_MIN_PAGES,
            max_value=READING_GOAL_MAX_PAGES,
        )
        parsed_hours = validate_reading_goal_target(
            hours_target,
            label="Listening hours target",
            min_value=READING_GOAL_MIN_HOURS,
            max_value=READING_GOAL_MAX_HOURS,
        )
        if parsed_books is None and parsed_pages is None and parsed_hours is None:
            raise ValueError(
                "Enter at least one target: books, pages, or listening hours."
            )
        next_goal = {
            "books_target": parsed_books,
            "pages_target": parsed_pages,
        }
        if parsed_hours is not None:
            next_goal["hours_target"] = parsed_hours

    def _apply(
        con,
    ) -> tuple[dict[str, int | None] | None, dict[str, dict[str, int | None]], bool]:
        current = reading_goals_map(connection=con)
        if next_goal is None:
            if year_key not in current:
                return None, current, False
            updated = {k: v for k, v in current.items() if k != year_key}
            upsert_setting(
                READING_GOALS_SETTING_KEY,
                json.dumps(updated, separators=(",", ":")),
                connection=con,
            )
            return None, updated, True

        if year_key not in current and len(current) >= MAX_READING_GOAL_YEARS:
            raise ValueError(
                f"You can save reading goals for at most {MAX_READING_GOAL_YEARS} years."
            )
        if current.get(year_key) == next_goal:
            return next_goal, current, False
        updated = dict(
            sorted(
                {**current, year_key: next_goal}.items(),
                key=lambda item: item[0],
                reverse=True,
            )
        )
        upsert_setting(
            READING_GOALS_SETTING_KEY,
            json.dumps(updated, separators=(",", ":")),
            connection=con,
        )
        return next_goal, updated, True

    if connection is not None:
        return _apply(connection)
    with transaction() as con:
        return _apply(con)


def _extract_preset_tag_lists(
    filters: Mapping[str, object],
) -> tuple[list[str], list[str]]:
    """Extract normalized included and excluded personal tag lists from preset filters."""
    raw_tags = filters.get("tags")
    raw_tag = filters.get("tag")
    raw_exclude_tags = filters.get("exclude_tags")
    if isinstance(raw_tags, list):
        tags = normalize_personal_tags(raw_tags)
    elif isinstance(raw_tag, str) and normalize_single_personal_tag(raw_tag):
        tags = normalize_personal_tags([raw_tag])
    else:
        tags = []
    included_keys = {item.casefold() for item in tags}
    exclude_tags = [
        item
        for item in (
            normalize_personal_tags(raw_exclude_tags)
            if isinstance(raw_exclude_tags, list)
            else []
        )
        if item.casefold() not in included_keys
    ]
    return tags, exclude_tags


def summarize_personal_tags(connection=None) -> list[dict[str, object]]:
    """Aggregate all personal tags across reads, candidates, saved filter presets, and smart lists."""

    def _collect(con) -> list[dict[str, object]]:
        stats: dict[str, dict[str, Any]] = {}

        def _ensure_entry(tag_value: str) -> dict[str, Any]:
            key = tag_value.casefold()
            entry = stats.get(key)
            if entry is None:
                entry = {
                    "read_count": 0,
                    "shortlist_count": 0,
                    "preset_count": 0,
                    "smart_list_count": 0,
                    "variants": {},
                }
                stats[key] = entry
            variants: dict[str, int] = entry["variants"]
            variants[tag_value] = variants.get(tag_value, 0) + 1
            return entry

        read_rows = con.execute(
            "SELECT tags FROM reads WHERE tags IS NOT NULL AND tags != '' AND tags != '[]'"
        ).fetchall()
        for item in read_rows:
            raw_tags = item["tags"] if isinstance(item, Mapping) else item[0]
            for tag_value in parse_stored_personal_tags(raw_tags):
                entry = _ensure_entry(tag_value)
                entry["read_count"] += 1

        candidate_rows = con.execute(
            "SELECT status, tags FROM candidates WHERE tags IS NOT NULL AND tags != '' AND tags != '[]'"
        ).fetchall()
        for item in candidate_rows:
            status = str(
                (item["status"] if isinstance(item, Mapping) else item[0]) or ""
            )
            raw_tags = item["tags"] if isinstance(item, Mapping) else item[1]
            is_shortlist = status in ("saved", "imported")
            for tag_value in parse_stored_personal_tags(raw_tags):
                entry = _ensure_entry(tag_value)
                if is_shortlist:
                    entry["shortlist_count"] += 1

        for preset in saved_filter_presets_list(connection=con):
            filters = preset.get("filters")
            if not isinstance(filters, Mapping):
                continue
            preset_tags, preset_exclude_tags = _extract_preset_tag_lists(filters)
            seen_in_preset: set[str] = set()
            for tag_value in (*preset_tags, *preset_exclude_tags):
                tag_key = tag_value.casefold()
                if tag_key in seen_in_preset:
                    continue
                seen_in_preset.add(tag_key)
                entry = _ensure_entry(tag_value)
                entry["preset_count"] += 1

        for smart_list_tags in collect_smart_list_tags_in_connection(con):
            seen_in_smart_list: set[str] = set()
            for tag_value in smart_list_tags:
                tag_key = tag_value.casefold()
                if tag_key in seen_in_smart_list:
                    continue
                seen_in_smart_list.add(tag_key)
                entry = _ensure_entry(tag_value)
                entry["smart_list_count"] += 1

        results: list[dict[str, object]] = []
        for entry in stats.values():
            variants = entry["variants"]
            canonical = min(
                variants.items(),
                key=lambda pair: (-pair[1], pair[0]),
            )[0]
            read_count = int(entry["read_count"])
            shortlist_count = int(entry["shortlist_count"])
            preset_count = int(entry["preset_count"])
            smart_list_count = int(entry["smart_list_count"])
            results.append(
                {
                    "tag": canonical,
                    "read_count": read_count,
                    "shortlist_count": shortlist_count,
                    "total_count": read_count + shortlist_count,
                    "preset_count": preset_count,
                    "smart_list_count": smart_list_count,
                }
            )

        results.sort(
            key=lambda item: (
                -int(str(item["total_count"])),
                -int(str(item["preset_count"])),
                -int(str(item["smart_list_count"])),
                str(item["tag"]).casefold(),
            )
        )
        return results

    if connection is not None:
        return _collect(connection)
    with connect() as con:
        return _collect(con)


def rename_personal_tag(
    from_tag: str,
    to_tag: str,
    *,
    connection=None,
) -> dict[str, object]:
    """Atomically rename or merge a personal tag across reads, candidates, presets, and smart lists."""

    cleaned_from = normalize_single_personal_tag(from_tag)
    cleaned_to = normalize_single_personal_tag(to_tag)
    if not cleaned_from:
        raise ValueError("Source tag is required.")
    if not cleaned_to:
        raise ValueError("New tag name is required.")
    if len(cleaned_from) > MAX_PERSONAL_TAG_LENGTH or len(cleaned_to) > MAX_PERSONAL_TAG_LENGTH:
        raise ValueError(PERSONAL_TAG_LENGTH_ERROR)
    if cleaned_from == cleaned_to:
        raise ValueError("New tag name must be different from the current tag.")

    from_key = cleaned_from.casefold()
    to_key = cleaned_to.casefold()

    def _apply(con) -> dict[str, object]:
        existing_keys = {
            str(entry["tag"]).casefold()
            for entry in summarize_personal_tags(connection=con)
        }
        merged = from_key != to_key and to_key in existing_keys

        updated_reads = 0
        read_rows = con.execute(
            "SELECT id, tags FROM reads WHERE tags IS NOT NULL AND tags != '' AND tags != '[]'"
        ).fetchall()
        for item in read_rows:
            read_id = int(item["id"] if isinstance(item, Mapping) else item[0])
            raw_tags = item["tags"] if isinstance(item, Mapping) else item[1]
            next_tags, changed = replace_personal_tag(raw_tags, cleaned_from, cleaned_to)
            if changed:
                con.execute(
                    "UPDATE reads SET tags=? WHERE id=?",
                    (json.dumps(next_tags, ensure_ascii=False), read_id),
                )
                updated_reads += 1

        updated_candidates = 0
        updated_shortlist = 0
        candidate_rows = con.execute(
            "SELECT id, status, tags FROM candidates WHERE tags IS NOT NULL AND tags != '' AND tags != '[]'"
        ).fetchall()
        for item in candidate_rows:
            candidate_id = int(item["id"] if isinstance(item, Mapping) else item[0])
            status = str(
                (item["status"] if isinstance(item, Mapping) else item[1]) or ""
            )
            raw_tags = item["tags"] if isinstance(item, Mapping) else item[2]
            next_tags, changed = replace_personal_tag(raw_tags, cleaned_from, cleaned_to)
            if changed:
                con.execute(
                    "UPDATE candidates SET tags=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (json.dumps(next_tags, ensure_ascii=False), candidate_id),
                )
                updated_candidates += 1
                if status in ("saved", "imported"):
                    updated_shortlist += 1

        presets = saved_filter_presets_list(connection=con)
        updated_presets = 0
        for preset in presets:
            filters = preset.get("filters")
            if not isinstance(filters, dict):
                continue
            current_tags, current_exclude_tags = _extract_preset_tag_lists(filters)
            if not current_tags and not current_exclude_tags:
                continue
            next_tags, tags_changed = replace_personal_tag(
                current_tags, cleaned_from, cleaned_to
            )
            next_exclude_raw, exclude_changed = replace_personal_tag(
                current_exclude_tags, cleaned_from, cleaned_to
            )
            included_keys = {item.casefold() for item in next_tags}
            next_exclude_tags = [
                item for item in next_exclude_raw if item.casefold() not in included_keys
            ]
            if (
                tags_changed
                or exclude_changed
                or next_exclude_tags != current_exclude_tags
            ):
                filters["tags"] = next_tags
                filters["exclude_tags"] = next_exclude_tags
                filters["tag"] = next_tags[0] if next_tags else ""
                updated_presets += 1
        if updated_presets > 0:
            presets = save_saved_filter_presets(presets, connection=con)

        updated_smart_lists = rename_personal_tag_in_smart_lists_in_connection(
            con, cleaned_from, cleaned_to
        )

        tags_summary = summarize_personal_tags(connection=con)
        return {
            "from_tag": cleaned_from,
            "to_tag": cleaned_to,
            "merged": merged,
            "updated_reads": updated_reads,
            "updated_candidates": updated_candidates,
            "updated_shortlist": updated_shortlist,
            "updated_presets": updated_presets,
            "updated_smart_lists": updated_smart_lists,
            "saved_filter_presets": presets,
            "tags": tags_summary,
        }

    if connection is not None:
        return _apply(connection)
    with transaction() as con:
        return _apply(con)


def delete_personal_tag(
    tag: str,
    *,
    connection=None,
) -> dict[str, object]:
    """Atomically delete a personal tag from reads, candidates, preset tag filters, and smart lists."""

    cleaned_tag = normalize_single_personal_tag(tag)
    if not cleaned_tag:
        raise ValueError("Tag is required.")
    if len(cleaned_tag) > MAX_PERSONAL_TAG_LENGTH:
        raise ValueError(PERSONAL_TAG_LENGTH_ERROR)

    def _apply(con) -> dict[str, object]:
        updated_reads = 0
        read_rows = con.execute(
            "SELECT id, tags FROM reads WHERE tags IS NOT NULL AND tags != '' AND tags != '[]'"
        ).fetchall()
        for item in read_rows:
            read_id = int(item["id"] if isinstance(item, Mapping) else item[0])
            raw_tags = item["tags"] if isinstance(item, Mapping) else item[1]
            next_tags, changed = remove_personal_tag(raw_tags, cleaned_tag)
            if changed:
                con.execute(
                    "UPDATE reads SET tags=? WHERE id=?",
                    (json.dumps(next_tags, ensure_ascii=False), read_id),
                )
                updated_reads += 1

        updated_candidates = 0
        updated_shortlist = 0
        candidate_rows = con.execute(
            "SELECT id, status, tags FROM candidates WHERE tags IS NOT NULL AND tags != '' AND tags != '[]'"
        ).fetchall()
        for item in candidate_rows:
            candidate_id = int(item["id"] if isinstance(item, Mapping) else item[0])
            status = str(
                (item["status"] if isinstance(item, Mapping) else item[1]) or ""
            )
            raw_tags = item["tags"] if isinstance(item, Mapping) else item[2]
            next_tags, changed = remove_personal_tag(raw_tags, cleaned_tag)
            if changed:
                con.execute(
                    "UPDATE candidates SET tags=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (json.dumps(next_tags, ensure_ascii=False), candidate_id),
                )
                updated_candidates += 1
                if status in ("saved", "imported"):
                    updated_shortlist += 1

        presets = saved_filter_presets_list(connection=con)
        updated_presets = 0
        for preset in presets:
            filters = preset.get("filters")
            if not isinstance(filters, dict):
                continue
            current_tags, current_exclude_tags = _extract_preset_tag_lists(filters)
            if not current_tags and not current_exclude_tags:
                continue
            next_tags, tags_changed = remove_personal_tag(current_tags, cleaned_tag)
            next_exclude_tags, exclude_changed = remove_personal_tag(
                current_exclude_tags, cleaned_tag
            )
            if tags_changed or exclude_changed:
                filters["tags"] = next_tags
                filters["exclude_tags"] = next_exclude_tags
                filters["tag"] = next_tags[0] if next_tags else ""
                updated_presets += 1
        if updated_presets > 0:
            presets = save_saved_filter_presets(presets, connection=con)

        updated_smart_lists = delete_personal_tag_in_smart_lists_in_connection(
            con, cleaned_tag
        )

        tags_summary = summarize_personal_tags(connection=con)
        return {
            "tag": cleaned_tag,
            "updated_reads": updated_reads,
            "updated_candidates": updated_candidates,
            "updated_shortlist": updated_shortlist,
            "updated_presets": updated_presets,
            "updated_smart_lists": updated_smart_lists,
            "saved_filter_presets": presets,
            "tags": tags_summary,
        }

    if connection is not None:
        return _apply(connection)
    with transaction() as con:
        return _apply(con)


def row(query: str, params=()):
    with connect() as con:
        found = con.execute(query, params).fetchone()
        return dict(found) if found else None


_LEGACY_PERSONAL_TABLES = (
    "recommendation_outcomes",
    "recommendation_events",
    "recommendation_impressions",
    "recommendation_exposure_explanation_reads",
    "recommendation_run_explanation_reads",
    "recommendation_exposure_shelf_matches",
    "recommendation_run_shelf_matches",
    "recommendation_runs",
    "scoring_batch_shelf_matches",
    "scoring_batch_reads",
    "scoring_batch_candidates",
    "scoring_batch_vectors",
    "scoring_batches",
    "scoring_batch_archive_shelf_matches",
    "scoring_batch_archive_vectors",
    "scoring_batch_archive_keys",
    "scoring_batch_archived",
    "scoring_batch_archives",
    "recommendation_evidence_vectors",
    "feedback",
    "librarr_imports",
    "digest_items",
    "notification_deliveries",
    "association_evidence",
    "association_runs",
    "association_requests",
    "association_cache",
    "openlibrary_availability_cache",
    "openlibrary_author_backlist_cache",
    "read_metadata",
    "candidate_quality",
    "metadata_field_provenance",
    "embeddings",
    "goodreads_shelf_items",
    "custom_list_items",
    "custom_lists",
    "reading_challenge_prompts",
    "reading_challenges",
    "book_loans",
    "book_quotes",
    "entity_notes",
    "held_series",
    "book_relationships",
    "book_awards",
    "book_companion_links",
    "book_copies",
    "book_components",
    "book_custom_field_values",
    "custom_field_definitions",
    "predicted_ratings",
    "predicted_ratings_archive",
    "llm_pairwise_cache",
    "read_completions",
    "reads",
    "candidate_sources",
    "source_fetch_state",
    "candidates",
    "sources",
    "settings",
    "jobs",
    "api_tokens",
)


def _fsync_directory_if_present(directory: Path) -> None:
    if not directory.is_dir():
        return
    try:
        descriptor = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    except OSError:
        pass


def _vacuum_and_checkpoint_unlocked(db_path: Path) -> None:
    if not db_path.is_file():
        return
    con = sqlite3.connect(db_path, timeout=30, isolation_level=None)
    try:
        con.execute("PRAGMA busy_timeout=5000")
        con.execute("VACUUM")
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
    finally:
        con.close()


def erase_profile_database(
    profile_id: str, *, tombstone_metadata: dict | None = None
) -> None:
    """Unlink a non-legacy profile database/key or wipe personal rows in legacy."""

    from .backups import (
        _RESTORE_JOURNAL_ERRORS,
        _remove_sidecars,
        _restore_journal_key_path,
        _restore_journal_path,
        profile_restore_lock_path,
    )
    from .decision_evidence import purge_recommendation_evidence
    from .llm_reranker import clear_llm_rerank_cache

    clear_llm_rerank_cache(profile_id, clear_durable=True)
    if profile_id != "legacy":
        db_path = profile_database_path(profile_id)
        lock = database_lock(db_path)
        with lock.tombstone(str(db_path), metadata=tombstone_metadata):
            if db_path.is_file():
                try:
                    checkpoint = sqlite3.connect(db_path, timeout=30)
                    try:
                        checkpoint.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
                    finally:
                        checkpoint.close()
                except sqlite3.Error:
                    LOGGER.warning(
                        "Could not checkpoint WAL before unlinking deleted profile %s",
                        profile_id,
                    )
            db_path.unlink(missing_ok=True)
            _remove_sidecars(db_path)
            journal = _restore_journal_path(db_path)
            journal.unlink(missing_ok=True)
            _restore_journal_key_path(journal).unlink(missing_ok=True)
            profile_restore_lock_path(db_path).unlink(missing_ok=True)
            _RESTORE_JOURNAL_ERRORS.pop(str(journal), None)
            with profile_scope(profile_id):
                key_path = installation_key_path()
            if key_path not in {root_profile_key_path(), auth_registry_key_path()}:
                key_path.unlink(missing_ok=True)
            record_restore_epoch(0, db_path)
            _fsync_directory_if_present(db_path.parent)
        return

    db_path = profile_database_path("legacy")
    with database_lock(db_path):
        journal = _restore_journal_path(db_path)
        journal.unlink(missing_ok=True)
        _restore_journal_key_path(journal).unlink(missing_ok=True)
        _RESTORE_JOURNAL_ERRORS.pop(str(journal), None)
        if not db_path.is_file():
            record_restore_epoch(0, db_path)
            return
        con = sqlite3.connect(db_path, timeout=30)
        try:
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA foreign_keys=ON")
            con.execute("PRAGMA busy_timeout=5000")
            con.execute("PRAGMA secure_delete=ON")
            tables = {
                item[0]
                for item in con.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            con.execute("BEGIN IMMEDIATE")
            if {"recommendation_runs", "scoring_batches", "recommendation_evidence_vectors"} <= tables:
                purge_recommendation_evidence(con, clear_all_evidence=True)
            for table in _LEGACY_PERSONAL_TABLES:
                if table in tables:
                    con.execute(f"DELETE FROM {table}")
            if "recommendation_evidence_budget" in tables:
                con.execute(
                    "UPDATE recommendation_evidence_budget SET used_bytes=0 WHERE id=1"
                )
            con.commit()
        except Exception:
            if con.in_transaction:
                con.rollback()
            raise
        finally:
            con.close()
        record_restore_epoch(0, db_path)
        _vacuum_and_checkpoint_unlocked(db_path)
        with profile_scope("legacy"):
            _restrict_database_files()


def reset_profile_history(
    profile_id: str | None = None,
) -> dict[str, int | bool | str | None]:
    """Purge reading history, derived scores, and recommendation evidence while keeping Shortlists and backups."""

    from .custom_lists import _compact_list_positions_in_connection
    from .decision_evidence import purge_recommendation_evidence
    from .llm_reranker import clear_llm_rerank_cache
    from .quality import (
        DYNAMIC_OVERLAP_FLAGS,
        _parse_flags_list,
        _strip_dynamic_flags,
        intrinsic_local_rejection_flags,
        reconcile_hidden_candidates,
    )
    from .reading_history_duplicates import DISMISSED_DUPLICATE_PAIRS_SETTING_KEY

    selected = profile_id if profile_id is not None else (current_profile_id() or "legacy")
    score_job_id: str | None = None
    with profile_scope(selected):
        db_path = profile_database_path()
        lock = database_lock(db_path)
        with (
            unbind_restore_epoch(),
            lock.quiesce() as deadline,
            lock.exclusive(deadline),
        ):
            with transaction() as con:
                con.execute("PRAGMA secure_delete=ON")
                purged = purge_recommendation_evidence(con, clear_all_evidence=True)
                con.execute("DELETE FROM feedback")
                # Snoozed shortlist books are saved books; put them back first so
                # the reset below keeps them.
                con.execute(
                    "UPDATE candidates SET status=defer_return_status WHERE status='maybe_later' "
                    "AND defer_return_status IN ('saved','imported')"
                )
                affected_custom_list_ids: list[int] = []
                if _table_exists(con, "custom_list_items"):
                    affected_custom_list_ids = [
                        int(row["list_id"])
                        for row in con.execute(
                            "SELECT DISTINCT list_id FROM custom_list_items "
                            "WHERE read_id IS NOT NULL ORDER BY list_id ASC"
                        ).fetchall()
                    ]
                if _table_exists(con, "book_loans"):
                    con.execute("DELETE FROM book_loans WHERE candidate_id IS NULL")
                reads_removed = con.execute("DELETE FROM reads").rowcount
                if affected_custom_list_ids:
                    has_custom_lists = _table_exists(con, "custom_lists")
                    for list_id in affected_custom_list_ids:
                        _compact_list_positions_in_connection(con, list_id)
                        if has_custom_lists:
                            con.execute(
                                "UPDATE custom_lists SET updated_at=CURRENT_TIMESTAMP WHERE id=?",
                                (list_id,),
                            )
                con.execute("DELETE FROM read_metadata")
                con.execute(
                    "DELETE FROM metadata_field_provenance WHERE entity_type='read'"
                )
                con.execute("DELETE FROM goodreads_shelf_items")
                con.execute("DELETE FROM embeddings")
                if _table_exists(con, "predicted_ratings"):
                    con.execute("DELETE FROM predicted_ratings")
                if _table_exists(con, "predicted_ratings_archive"):
                    con.execute("DELETE FROM predicted_ratings_archive")
                if _table_exists(con, "llm_pairwise_cache"):
                    con.execute("DELETE FROM llm_pairwise_cache")
                con.execute("DELETE FROM association_evidence")
                con.execute("DELETE FROM association_runs")
                con.execute("DELETE FROM association_requests")
                con.execute("DELETE FROM association_cache")
                con.execute("DELETE FROM digest_items")
                con.execute("DELETE FROM notification_deliveries")
                con.execute(
                    "DELETE FROM settings "
                    "WHERE key IN ('digest_last_period','goodreads_rss_url',?) "
                    "OR key GLOB 'goodreads_rss_last_*'",
                    (DISMISSED_DUPLICATE_PAIRS_SETTING_KEY,),
                )
                con.execute(
                    "DELETE FROM jobs WHERE kind='goodreads_rss' "
                    "OR (status IN ('queued','running') AND ("
                    "kind IN ('score','llm_scores','rebuild_embeddings','read_work_identities','read_metadata','digest') "
                    "OR kind LIKE 'digest:%' OR kind LIKE 'notification_retry:%' "
                    "OR kind LIKE 'association:%'))"
                )
                con.execute(
                    "UPDATE jobs SET status='queued', started_at=NULL, "
                    "heartbeat_at=NULL, lease_token=NULL, "
                    "attempts=CASE WHEN COALESCE(attempts, 0) > 0 THEN attempts - 1 ELSE 0 END "
                    "WHERE status='running'"
                )
                for q_row in con.execute(
                    "SELECT candidate_id, flags_json FROM candidate_quality "
                    "WHERE flags_json LIKE '%read_overlap%' "
                    "OR flags_json LIKE '%shortlisted_overlap%' "
                    "OR flags_json LIKE '%duplicate_identity%'"
                ).fetchall():
                    stripped_flags = _strip_dynamic_flags(q_row["flags_json"])
                    if stripped_flags != str(q_row["flags_json"] or "[]"):
                        con.execute(
                            "UPDATE candidate_quality SET flags_json=?, updated_at=CURRENT_TIMESTAMP "
                            "WHERE candidate_id=?",
                            (stripped_flags, int(q_row["candidate_id"])),
                        )
                for cand_row in con.execute(
                    "SELECT c.id, c.title, c.author, c.source_url, c.isbn13, c.isbn10, c.genres, "
                    "q.quality_status, q.flags_json "
                    "FROM candidates c "
                    "LEFT JOIN candidate_quality q ON q.candidate_id=c.id "
                    "WHERE c.status NOT IN ('saved','imported') "
                    "AND COALESCE(q.quality_status, '')!='rejected'"
                ).fetchall():
                    local_reject = intrinsic_local_rejection_flags(cand_row)
                    if local_reject:
                        merged = [
                            flag
                            for flag in _parse_flags_list(cand_row["flags_json"])
                            if flag not in DYNAMIC_OVERLAP_FLAGS
                        ]
                        for flag in local_reject:
                            if flag not in merged:
                                merged.append(flag)
                        con.execute(
                            "INSERT INTO candidate_quality("
                            "candidate_id, quality_status, quality_score, flags_json, updated_at"
                            ") VALUES(?, 'rejected', 0, ?, CURRENT_TIMESTAMP) "
                            "ON CONFLICT(candidate_id) DO UPDATE SET "
                            "quality_status='rejected', quality_score=0, "
                            "flags_json=excluded.flags_json, updated_at=CURRENT_TIMESTAMP",
                            (int(cand_row["id"]), json.dumps(merged, separators=(",", ":"))),
                        )
                candidates_reset = con.execute(
                    """UPDATE candidates
                    SET score=0,
                        defer_until=NULL,
                        defer_reason=NULL,
                        defer_return_status=NULL,
                        explanation='[]',
                        score_batch_id=NULL,
                        dnf_reason=NULL,
                        affects_taste=NULL,
                        dnf_stopped_at=NULL,
                        status=CASE
                            WHEN status IN ('saved','imported') THEN status
                            WHEN EXISTS (
                                SELECT 1 FROM candidate_quality q
                                WHERE q.candidate_id=candidates.id
                                  AND q.quality_status='rejected'
                            ) THEN 'rejected'
                            ELSE 'new'
                        END,
                        updated_at=CURRENT_TIMESTAMP"""
                ).rowcount
                reconcile_hidden_candidates(con)
                con.execute(
                    "UPDATE recommendation_evidence_budget SET used_bytes=0 WHERE id=1"
                )
                has_scorable_candidates = (
                    con.execute(
                        """
                        SELECT 1
                        FROM candidates c
                        LEFT JOIN candidate_quality q ON q.candidate_id=c.id
                        LEFT JOIN sources s ON s.id=c.source_id
                        WHERE c.status IN ('saved','imported')
                           OR (
                               c.status='new'
                               AND q.quality_status='accepted'
                               AND (
                                   COALESCE(s.enabled, 0)=1
                                   OR EXISTS (
                                       SELECT 1 FROM candidate_sources cs
                                       JOIN sources s2 ON s2.id=cs.source_id
                                       WHERE cs.candidate_id=c.id AND s2.enabled=1
                                   )
                               )
                           )
                        LIMIT 1
                        """
                    ).fetchone()
                    is not None
                )
                next_epoch = max(recorded_restore_epoch(db_path), read_restore_epoch(con)) + 1
                con.execute(
                    "INSERT INTO settings(key,value,secret) VALUES(?,?,0) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value,secret=0,"
                    "updated_at=CURRENT_TIMESTAMP",
                    (RESTORE_EPOCH_KEY, str(next_epoch)),
                )
            record_restore_epoch(next_epoch, db_path)
            _vacuum_and_checkpoint_unlocked(db_path)
            if has_scorable_candidates:
                from .jobs import enqueue_job

                score_job_id = enqueue_job("score", dedupe=True)
            _restrict_database_files()
    clear_llm_rerank_cache(selected, clear_durable=True)
    return {
        "reset": True,
        "reads_removed": max(0, int(reads_removed)),
        "candidates_reset": max(0, int(candidates_reset)),
        "score_job_id": score_job_id,
        **purged,
    }


def _table_exists(con: sqlite3.Connection, table_name: str) -> bool:
    return (
        con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=? LIMIT 1",
            (table_name,),
        ).fetchone()
        is not None
    )


def _normalize_completion_rating(raw: object) -> int | float | None:
    if raw is None or isinstance(raw, bool):
        return None
    try:
        numeric = float(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    if numeric != numeric or numeric <= 0:
        return None
    return int(numeric) if numeric.is_integer() else numeric


READ_COMPLETION_SELECT_COLUMNS = (
    "id, read_id, read_at, rating, review, source, created_at, "
    "book_format, narrator, audio_minutes, review_dimensions"
)


def _normalize_completion_review_dimensions(raw: Any) -> dict[str, int | float] | None:
    if raw is None:
        return None
    parsed = parse_stored_review_dimensions(raw)
    return parsed if parsed else None


def _serialize_completion_review_dimensions(
    value: Mapping[str, int | float] | None,
) -> str | None:
    if not value:
        return None
    normalized = parse_stored_review_dimensions(value)
    if not normalized:
        return None
    return serialize_review_dimensions_for_storage(normalized)


def serialize_read_completion(row: Mapping[str, Any]) -> dict[str, Any]:
    raw_read_at = row.get("read_at")
    read_at_value = str(raw_read_at).strip() or None if raw_read_at is not None else None
    return {
        "id": int(row["id"]),
        "read_id": int(row["read_id"]),
        "read_at": read_at_value,
        "rating": _normalize_completion_rating(row.get("rating")),
        "review": str(row.get("review") or ""),
        "source": str(row.get("source") or ""),
        "created_at": str(row.get("created_at") or ""),
        "book_format": normalize_book_format(row.get("book_format")),
        "narrator": normalize_contributor_credit(row.get("narrator")),
        "audio_minutes": normalize_audio_minutes(row.get("audio_minutes")),
        "review_dimensions": _normalize_completion_review_dimensions(
            row.get("review_dimensions")
        ),
    }


def completion_recency_key(row: Mapping[str, Any]) -> tuple[int, int, str, str, int]:
    """Sort key where larger tuples represent newer completions."""
    raw_read_at = row.get("read_at")
    read_at_str = str(raw_read_at).strip() if raw_read_at is not None else ""
    day = read_day(read_at_str) if read_at_str else None
    has_date = 1 if day is not None else 0
    ordinal = day.toordinal() if day is not None else 0
    created_at = str(row.get("created_at") or "")
    row_id = int(row.get("id") or 0)
    return (has_date, ordinal, read_at_str, created_at, row_id)


def fetch_read_completions_map(
    con: sqlite3.Connection,
    read_ids: Collection[int] | None = None,
) -> dict[int, list[dict[str, Any]]]:
    """Batch-load read_completions grouped by read_id, ordered newest first."""
    if not _table_exists(con, "read_completions"):
        return {}
    if read_ids is not None:
        unique_ids = sorted({int(rid) for rid in read_ids if int(rid) > 0})
        if not unique_ids:
            return {}
        fetched: list[sqlite3.Row] = []
        chunk_size = 500
        for start in range(0, len(unique_ids), chunk_size):
            chunk = unique_ids[start : start + chunk_size]
            placeholders = ",".join("?" for _ in chunk)
            fetched.extend(
                con.execute(
                    f"SELECT {READ_COMPLETION_SELECT_COLUMNS} "
                    f"FROM read_completions WHERE read_id IN ({placeholders})",
                    chunk,
                ).fetchall()
            )
    else:
        fetched = con.execute(
            f"SELECT {READ_COMPLETION_SELECT_COLUMNS} FROM read_completions"
        ).fetchall()

    grouped: dict[int, list[dict[str, Any]]] = {}
    for row in fetched:
        serialized = serialize_read_completion(dict(row))
        grouped.setdefault(serialized["read_id"], []).append(serialized)
    for completions in grouped.values():
        completions.sort(key=completion_recency_key, reverse=True)
    return grouped


BOOK_QUOTE_SELECT_COLUMNS = (
    "id, read_id, quote_text, location_type, location_value, "
    "note, tags, created_at, updated_at, last_surfaced_at, "
    "review_state, review_interval_days, review_count, next_review_at, last_reviewed_at"
)

BOOK_QUOTE_Q_SELECT_COLUMNS = (
    "q.id, q.read_id, q.quote_text, q.location_type, q.location_value, "
    "q.note, q.tags, q.created_at, q.updated_at, q.last_surfaced_at, "
    "q.review_state, q.review_interval_days, q.review_count, q.next_review_at, q.last_reviewed_at"
)


def serialize_book_quote(row: Mapping[str, Any]) -> dict[str, Any]:
    """Serialize a book_quotes row into a consistent JSON-safe dictionary."""
    raw_loc_type = row.get("location_type")
    loc_type = str(raw_loc_type).strip() or None if raw_loc_type is not None else None
    raw_loc_value = row.get("location_value")
    loc_value = str(raw_loc_value).strip() or None if raw_loc_value is not None else None
    raw_last_surfaced = row.get("last_surfaced_at")
    last_surfaced_at = (
        str(raw_last_surfaced).strip() or None
        if raw_last_surfaced is not None
        else None
    )
    raw_review_state = row.get("review_state")
    review_state_text = (
        str(raw_review_state).strip().casefold()
        if raw_review_state is not None
        else "active"
    )
    review_state = (
        review_state_text
        if review_state_text in ("active", "mastered", "archived")
        else "active"
    )
    try:
        review_interval_days = max(0, int(row.get("review_interval_days") or 0))
    except (TypeError, ValueError):
        review_interval_days = 0
    try:
        review_count = max(0, int(row.get("review_count") or 0))
    except (TypeError, ValueError):
        review_count = 0
    raw_next_review = row.get("next_review_at")
    next_review_at = (
        str(raw_next_review).strip() or None
        if raw_next_review is not None
        else None
    )
    raw_last_reviewed = row.get("last_reviewed_at")
    last_reviewed_at = (
        str(raw_last_reviewed).strip() or None
        if raw_last_reviewed is not None
        else None
    )
    serialized: dict[str, Any] = {
        "id": int(row["id"]),
        "read_id": int(row["read_id"]),
        "quote_text": str(row.get("quote_text") or ""),
        "location_type": loc_type,
        "location_value": loc_value,
        "note": str(row.get("note") or ""),
        "tags": parse_stored_quote_tags(row.get("tags")),
        "created_at": str(row.get("created_at") or ""),
        "updated_at": str(row.get("updated_at") or ""),
        "last_surfaced_at": last_surfaced_at,
        "review_state": review_state,
        "review_interval_days": review_interval_days,
        "review_count": review_count,
        "next_review_at": next_review_at,
        "last_reviewed_at": last_reviewed_at,
    }
    if "book_title" in row:
        serialized["book_title"] = str(row.get("book_title") or "")
    if "book_author" in row:
        serialized["book_author"] = str(row.get("book_author") or "")
    return serialized


def book_quote_recency_key(row: Mapping[str, Any]) -> tuple[str, int]:
    """Sort key where larger tuples represent newer quotes."""
    return (str(row.get("created_at") or ""), int(row.get("id") or 0))


def fetch_book_quotes_map(
    con: sqlite3.Connection,
    read_ids: Collection[int] | None = None,
) -> dict[int, list[dict[str, Any]]]:
    """Batch-load book_quotes grouped by read_id, ordered newest first."""
    if not _table_exists(con, "book_quotes"):
        return {}
    if read_ids is not None:
        unique_ids = sorted({int(rid) for rid in read_ids if int(rid) > 0})
        if not unique_ids:
            return {}
        fetched: list[sqlite3.Row] = []
        chunk_size = 500
        for start in range(0, len(unique_ids), chunk_size):
            chunk = unique_ids[start : start + chunk_size]
            placeholders = ",".join("?" for _ in chunk)
            fetched.extend(
                con.execute(
                    f"SELECT {BOOK_QUOTE_SELECT_COLUMNS} "
                    f"FROM book_quotes WHERE read_id IN ({placeholders})",
                    chunk,
                ).fetchall()
            )
    else:
        fetched = con.execute(
            f"SELECT {BOOK_QUOTE_SELECT_COLUMNS} FROM book_quotes"
        ).fetchall()

    grouped: dict[int, list[dict[str, Any]]] = {}
    for row in fetched:
        serialized = serialize_book_quote(dict(row))
        grouped.setdefault(serialized["read_id"], []).append(serialized)
    for quotes in grouped.values():
        quotes.sort(key=book_quote_recency_key, reverse=True)
    return grouped


def _quote_resurface_now_ts() -> str:
    """Return the current UTC timestamp formatted consistently with quote columns."""
    now_dt = _quote_resurface_now()
    if now_dt.tzinfo is None:
        now_dt = now_dt.replace(tzinfo=UTC)
    else:
        now_dt = now_dt.astimezone(UTC)
    return now_dt.strftime("%Y-%m-%d %H:%M:%S.%f")


def select_resurfaced_quote_with_stats(
    con: sqlite3.Connection,
    *,
    exclude_id: int | None = None,
    tag: str | None = None,
) -> dict[str, Any]:
    """Select the next due-first active quote and return queue statistics.

    Excludes ``archived`` and ``mastered`` quotes. Due quotes not yet shown
    since they fell due come first (most overdue first), then every other due
    quote round-robin by ``last_surfaced_at``, so showing a quote always sends
    it to the back. Upcoming quotes follow: those not shown since their last
    review by ``next_review_at``, then the rest round-robin. Never mutates the
    database.
    """
    empty_result: dict[str, Any] = {
        "quote": None,
        "total": 0,
        "due_count": 0,
        "retired_count": 0,
        "mastered_count": 0,
        "archived_count": 0,
        "is_due": False,
    }
    if not _table_exists(con, "book_quotes"):
        return empty_result

    normalized_tag = normalize_quote_tag(tag) if tag is not None else ""
    now_ts = _quote_resurface_now_ts()

    scope_where: list[str] = []
    scope_params: list[Any] = []
    if normalized_tag:
        scope_where.append(
            "EXISTS (SELECT 1 FROM json_each(q.tags) WHERE LOWER(value) = ?)"
        )
        scope_params.append(normalized_tag)

    scope_where_sql = f"WHERE {' AND '.join(scope_where)}" if scope_where else ""
    counts_row = con.execute(
        "SELECT "
        "COALESCE(SUM(CASE WHEN q.review_state = 'active' THEN 1 ELSE 0 END), 0) AS active_total, "
        "COALESCE(SUM(CASE WHEN q.review_state = 'active' AND (q.next_review_at IS NULL OR q.next_review_at <= ?) THEN 1 ELSE 0 END), 0) AS due_count, "
        "COALESCE(SUM(CASE WHEN q.review_state = 'mastered' THEN 1 ELSE 0 END), 0) AS mastered_count, "
        "COALESCE(SUM(CASE WHEN q.review_state = 'archived' THEN 1 ELSE 0 END), 0) AS archived_count, "
        "MIN(CASE WHEN q.review_state = 'active' AND q.next_review_at > ? THEN q.next_review_at END) AS next_due_at "
        "FROM book_quotes q "
        "JOIN reads r ON r.id = q.read_id "
        f"{scope_where_sql}",
        [now_ts, now_ts, *scope_params],
    ).fetchone()

    active_total = int(counts_row["active_total"]) if counts_row else 0
    due_count = int(counts_row["due_count"]) if counts_row else 0
    mastered_count = int(counts_row["mastered_count"]) if counts_row else 0
    archived_count = int(counts_row["archived_count"]) if counts_row else 0
    retired_count = mastered_count + archived_count

    if active_total <= 0:
        return {
            "quote": None,
            "total": 0,
            "due_count": 0,
            "retired_count": retired_count,
            "mastered_count": mastered_count,
            "archived_count": archived_count,
            "is_due": False,
        }

    active_where = ["q.review_state = 'active'", *scope_where]
    base_select = (
        f"SELECT {BOOK_QUOTE_Q_SELECT_COLUMNS}, "
        "r.title AS book_title, r.author AS book_author "
        "FROM book_quotes q "
        "JOIN reads r ON r.id = q.read_id "
    )
    due_sql = "(q.next_review_at IS NULL OR q.next_review_at <= ?)"
    # True until the quote is shown after falling due, or after its last review.
    unseen_due_sql = (
        "(q.next_review_at <= ? "
        "AND COALESCE(q.last_surfaced_at, '') < q.next_review_at)"
    )
    unseen_upcoming_sql = (
        "(q.next_review_at > ? "
        "AND COALESCE(q.last_surfaced_at, '') <= COALESCE(q.last_reviewed_at, ''))"
    )
    order_clause = (
        "ORDER BY "
        f"CASE WHEN {unseen_due_sql} THEN 0 WHEN {due_sql} THEN 1 "
        f"WHEN {unseen_upcoming_sql} THEN 2 ELSE 3 END, "
        f"CASE WHEN {unseen_due_sql} OR {unseen_upcoming_sql} "
        "THEN q.next_review_at ELSE COALESCE(q.last_surfaced_at, '') END, "
        "q.id "
        "LIMIT 1"
    )
    order_params = [now_ts] * 5

    selected = None
    if exclude_id is not None and exclude_id > 0:
        exclude_where = [*active_where, "q.id != ?"]
        selected = con.execute(
            f"{base_select}WHERE {' AND '.join(exclude_where)} {order_clause}",
            [*scope_params, exclude_id, *order_params],
        ).fetchone()
    if selected is None:
        selected = con.execute(
            f"{base_select}WHERE {' AND '.join(active_where)} {order_clause}",
            [*scope_params, *order_params],
        ).fetchone()

    if selected is None:
        return {
            "quote": None,
            "total": active_total,
            "due_count": due_count,
            "retired_count": retired_count,
            "mastered_count": mastered_count,
            "archived_count": archived_count,
            "is_due": False,
        }

    serialized = serialize_book_quote(dict(selected))
    next_review = serialized.get("next_review_at")
    is_due = next_review is None or str(next_review) <= now_ts
    return {
        "quote": serialized,
        "total": active_total,
        "due_count": due_count,
        "retired_count": retired_count,
        "mastered_count": mastered_count,
        "archived_count": archived_count,
        "is_due": is_due,
        **(
            {"next_due_at": str(counts_row["next_due_at"])}
            if counts_row["next_due_at"]
            else {}
        ),
    }


def select_resurfaced_quote(
    con: sqlite3.Connection,
    *,
    exclude_id: int | None = None,
    tag: str | None = None,
) -> tuple[dict[str, Any] | None, int]:
    """Select the next due-first active quote for resurfacing or digest preview.

    Returns ``(serialized_quote_or_none, active_total)``. Never mutates the
    database. Excludes ``archived`` and ``mastered`` quotes.
    """
    result = select_resurfaced_quote_with_stats(
        con,
        exclude_id=exclude_id,
        tag=tag,
    )
    return result["quote"], int(result["total"])


REVIEW_EXCERPT_MAX_CHARS = 180


def truncate_review_excerpt(
    review: object,
    *,
    max_chars: int = REVIEW_EXCERPT_MAX_CHARS,
) -> str:
    """Normalize whitespace in a review and truncate cleanly to ``max_chars``."""
    text = " ".join(str(review or "").split())
    if not text:
        return ""
    if max_chars <= 0:
        return ""
    if len(text) <= max_chars:
        return text
    if max_chars <= 1:
        return "…"
    clipped = text[: max_chars - 1].rstrip()
    last_space = clipped.rfind(" ")
    if last_space >= max_chars // 2:
        clipped = clipped[:last_space].rstrip()
    return f"{clipped}…"


def _anniversary_date_for_year(month: int, day: int, year: int) -> date:
    """Return the calendar anniversary date in ``year`` (mapping Feb 29 -> Feb 28 in non-leap years)."""
    if month == 2 and day == 29 and not calendar.isleap(year):
        return date(year, 2, 28)
    return date(year, month, day)


def fetch_reading_anniversaries(
    con: sqlite3.Connection,
    *,
    reference_date: date,
    window: str = "week",
    max_excerpt_chars: int = REVIEW_EXCERPT_MAX_CHARS,
) -> list[dict[str, Any]]:
    """Return prior-year reading completions matching ``reference_date`` within ``window``.

    - ``window="day"`` matches only ``reference_date``.
    - ``window="week"`` matches the 7-day rolling window centered on ``reference_date``
      (``reference_date - 3 days`` through ``reference_date + 3 days``).
    - Completions whose matching anniversary is not at least one year later, and
      undated / partial dates (year-only or year-month), are excluded.
    - February 29 completions match on February 28 in non-leap years and February 29
      in leap years.
    """
    normalized_window = str(window or "week").strip().lower()
    if normalized_window not in {"day", "week"}:
        raise ValueError("window must be 'day' or 'week'.")

    offsets = (0,) if normalized_window == "day" else (-3, -2, -1, 0, 1, 2, 3)
    window_days = [reference_date + timedelta(days=offset) for offset in offsets]
    window_years = sorted({day.year for day in window_days})
    window_day_to_offset = {
        day: (day - reference_date).days for day in window_days
    }

    has_completions_table = _table_exists(con, "read_completions")
    if has_completions_table:
        rows = con.execute(
            """
            SELECT
                rc.id AS completion_id,
                r.id AS read_id,
                r.title AS title,
                r.author AS author,
                rc.read_at AS read_at,
                rc.rating AS rating,
                rc.review AS review
            FROM read_completions rc
            JOIN reads r ON r.id = rc.read_id
            WHERE rc.read_at IS NOT NULL AND TRIM(rc.read_at) != ''
            UNION ALL
            SELECT
                0 AS completion_id,
                r.id AS read_id,
                r.title AS title,
                r.author AS author,
                r.read_at AS read_at,
                r.rating AS rating,
                COALESCE(r.review, '') AS review
            FROM reads r
            WHERE r.read_at IS NOT NULL
              AND TRIM(r.read_at) != ''
              AND NOT EXISTS (
                  SELECT 1 FROM read_completions rc WHERE rc.read_id = r.id
              )
            """
        ).fetchall()
    else:
        rows = con.execute(
            """
            SELECT
                0 AS completion_id,
                r.id AS read_id,
                r.title AS title,
                r.author AS author,
                r.read_at AS read_at,
                r.rating AS rating,
                COALESCE(r.review, '') AS review
            FROM reads r
            WHERE r.read_at IS NOT NULL AND TRIM(r.read_at) != ''
            """
        ).fetchall()

    matches: list[dict[str, Any]] = []
    for entry in rows:
        completed_on = exact_read_day(entry["read_at"])
        if completed_on is None:
            continue

        matched_anniversary: date | None = None
        matched_offset: int | None = None
        for target_year in window_years:
            if target_year <= completed_on.year:
                continue
            anniv_date = _anniversary_date_for_year(
                completed_on.month,
                completed_on.day,
                target_year,
            )
            offset = window_day_to_offset.get(anniv_date)
            if offset is not None:
                matched_anniversary = anniv_date
                matched_offset = offset
                break

        if matched_anniversary is None or matched_offset is None:
            continue

        years_ago = matched_anniversary.year - completed_on.year
        if years_ago <= 0:
            continue

        raw_rating = entry["rating"]
        rating = float(raw_rating) if raw_rating is not None else None
        matches.append(
            {
                "completion_id": int(entry["completion_id"]),
                "read_id": int(entry["read_id"]),
                "title": str(entry["title"] or "Untitled book"),
                "author": str(entry["author"] or ""),
                "read_at": completed_on.isoformat(),
                "anniversary_date": matched_anniversary.isoformat(),
                "day_offset": matched_offset,
                "years_ago": years_ago,
                "rating": rating,
                "review_excerpt": truncate_review_excerpt(
                    entry["review"],
                    max_chars=max_excerpt_chars,
                ),
            }
        )

    matches.sort(
        key=lambda item: (
            abs(int(item["day_offset"])),
            int(item["day_offset"]),
            -int(str(item["read_at"])[:4]),
            str(item["title"]).casefold(),
            int(item["read_id"]),
            int(item["completion_id"]),
        )
    )
    return matches


def fetch_book_quote_tags(con: sqlite3.Connection) -> list[dict[str, Any]]:
    """Return distinct quote theme tags with counts ordered by frequency then name."""
    if not _table_exists(con, "book_quotes"):
        return []
    rows = con.execute(
        "SELECT q.tags FROM book_quotes q JOIN reads r ON r.id = q.read_id"
    ).fetchall()
    counts: dict[str, int] = {}
    for row in rows:
        for tag_value in parse_stored_quote_tags(row["tags"]):
            counts[tag_value] = counts.get(tag_value, 0) + 1
    return [
        {"tag": tag_name, "count": count}
        for tag_name, count in sorted(
            counts.items(), key=lambda pair: (-pair[1], pair[0])
        )
    ]


def serialize_entity_note(row: Mapping[str, Any]) -> dict[str, Any]:
    """Serialize an entity_notes row into a consistent JSON-safe dictionary."""
    raw_updated = row.get("updated_at")
    updated_at = (
        str(raw_updated).strip() or None if raw_updated is not None else None
    )
    return {
        "entity_type": str(row.get("entity_type") or ""),
        "entity_key": str(row.get("entity_key") or ""),
        "display_name": str(row.get("display_name") or ""),
        "note": str(row.get("note") or ""),
        "updated_at": updated_at,
    }


def fetch_entity_notes_map(
    con: sqlite3.Connection,
    entity_type: str,
    entity_keys: Collection[str] | None = None,
) -> dict[str, dict[str, Any]]:
    """Batch-load entity_notes for a given entity_type keyed by entity_key."""
    if not _table_exists(con, "entity_notes"):
        return {}
    if entity_keys is not None:
        unique_keys = sorted({str(k).strip() for k in entity_keys if str(k).strip()})
        if not unique_keys:
            return {}
        fetched: list[sqlite3.Row] = []
        chunk_size = 500
        for start in range(0, len(unique_keys), chunk_size):
            chunk = unique_keys[start : start + chunk_size]
            placeholders = ",".join("?" for _ in chunk)
            fetched.extend(
                con.execute(
                    "SELECT entity_type, entity_key, display_name, note, updated_at "
                    "FROM entity_notes "
                    f"WHERE entity_type = ? AND entity_key IN ({placeholders})",
                    [entity_type, *chunk],
                ).fetchall()
            )
    else:
        fetched = con.execute(
            "SELECT entity_type, entity_key, display_name, note, updated_at "
            "FROM entity_notes "
            "WHERE entity_type = ? "
            "ORDER BY updated_at DESC, entity_key ASC",
            (entity_type,),
        ).fetchall()
    return {
        str(row["entity_key"]): serialize_entity_note(dict(row))
        for row in fetched
    }


def fetch_entity_note(
    con: sqlite3.Connection,
    entity_type: str,
    entity_keys: Collection[str],
    *,
    preferred_key: str | None = None,
) -> dict[str, Any] | None:
    """Look up a single entity note matching any of ``entity_keys``."""
    notes_map = fetch_entity_notes_map(con, entity_type, entity_keys)
    if not notes_map:
        return None
    if preferred_key and preferred_key in notes_map:
        return notes_map[preferred_key]
    for key in sorted(notes_map):
        return notes_map[key]
    return None


def upsert_entity_note(
    con: sqlite3.Connection,
    *,
    entity_type: str,
    entity_key: str,
    display_name: str,
    note: str,
) -> dict[str, Any]:
    """Create, update, or clear (when ``note`` is empty) a persistent entity note."""
    cleaned_key = entity_key.strip()
    cleaned_display = display_name.strip()
    if not note:
        con.execute(
            "DELETE FROM entity_notes WHERE entity_type = ? AND entity_key = ?",
            (entity_type, cleaned_key),
        )
        return {
            "entity_type": entity_type,
            "entity_key": cleaned_key,
            "display_name": cleaned_display,
            "note": "",
            "updated_at": None,
        }
    now_ts = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S.%f")
    con.execute(
        "INSERT INTO entity_notes (entity_type, entity_key, display_name, note, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(entity_type, entity_key) DO UPDATE SET "
        "display_name = CASE WHEN excluded.display_name != '' THEN excluded.display_name ELSE entity_notes.display_name END, "
        "note = excluded.note, "
        "updated_at = excluded.updated_at",
        (entity_type, cleaned_key, cleaned_display, note, now_ts, now_ts),
    )
    saved = con.execute(
        "SELECT entity_type, entity_key, display_name, note, updated_at "
        "FROM entity_notes WHERE entity_type = ? AND entity_key = ?",
        (entity_type, cleaned_key),
    ).fetchone()
    if saved is not None:
        return serialize_entity_note(dict(saved))
    return {
        "entity_type": entity_type,
        "entity_key": cleaned_key,
        "display_name": cleaned_display,
        "note": note,
        "updated_at": now_ts,
    }


def _quote_resurface_now() -> datetime:
    """Return the current UTC time for quote resurfacing timestamps."""
    return datetime.now(UTC)


def _parse_quote_surfaced_at(raw_value: str) -> datetime | None:
    text = raw_value.strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=UTC)
        except ValueError:
            continue
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _next_quote_surfaced_at(con: sqlite3.Connection) -> str:
    """Return a strictly monotonic UTC timestamp string for ``last_surfaced_at``.

    Uses microsecond precision and bumps 1 microsecond past the current maximum
    ``last_surfaced_at`` in ``book_quotes`` when rapid clicks or a stationary
    clock would otherwise produce a tie.
    """
    now_dt = _quote_resurface_now()
    if now_dt.tzinfo is None:
        now_dt = now_dt.replace(tzinfo=UTC)
    else:
        now_dt = now_dt.astimezone(UTC)
    candidate = now_dt.strftime("%Y-%m-%d %H:%M:%S.%f")

    row = con.execute(
        "SELECT MAX(last_surfaced_at) AS max_ts "
        "FROM book_quotes "
        "WHERE last_surfaced_at IS NOT NULL"
    ).fetchone()
    max_raw = row["max_ts"] if row is not None else None
    if isinstance(max_raw, str) and max_raw.strip():
        max_ts = max_raw.strip()
        if candidate <= max_ts:
            parsed_max = _parse_quote_surfaced_at(max_ts)
            if parsed_max is not None:
                bumped = (parsed_max + timedelta(microseconds=1)).strftime(
                    "%Y-%m-%d %H:%M:%S.%f"
                )
                if bumped > max_ts:
                    return bumped
    return candidate


def mark_quote_surfaced(con: sqlite3.Connection, quote_id: int) -> bool:
    """Stamp ``last_surfaced_at`` with a strictly monotonic UTC timestamp."""
    if quote_id <= 0 or not _table_exists(con, "book_quotes"):
        return False
    surfaced_at = _next_quote_surfaced_at(con)
    cursor = con.execute(
        "UPDATE book_quotes SET last_surfaced_at = ? WHERE id = ?",
        (surfaced_at, quote_id),
    )
    return (cursor.rowcount or 0) > 0


def apply_quote_review_action(
    con: sqlite3.Connection,
    quote_id: int,
    action: str,
    *,
    expected_review_count: int | None = None,
) -> dict[str, Any] | None:
    """Apply a spaced-repetition review action or retirement to a quote.

    A stale card changes nothing: the quote is returned as stored when it is no
    longer active, or when ``expected_review_count`` shows it was already rated.

    Returns the serialized updated quote (including ``book_title`` and
    ``book_author``), or ``None`` if ``quote_id`` does not exist.
    """
    validated_action = validate_quote_review_action(action)
    if quote_id <= 0 or not _table_exists(con, "book_quotes"):
        return None

    existing = con.execute(
        f"SELECT {BOOK_QUOTE_Q_SELECT_COLUMNS}, "
        "r.title AS book_title, r.author AS book_author "
        "FROM book_quotes q "
        "JOIN reads r ON r.id = q.read_id "
        "WHERE q.id = ?",
        (quote_id,),
    ).fetchone()
    if existing is None:
        return None
    if existing["review_state"] != "active" or (
        expected_review_count is not None
        and expected_review_count != existing["review_count"]
    ):
        return serialize_book_quote(dict(existing))

    now_dt = _quote_resurface_now()
    if now_dt.tzinfo is None:
        now_dt = now_dt.replace(tzinfo=UTC)
    else:
        now_dt = now_dt.astimezone(UTC)
    now_ts = now_dt.strftime("%Y-%m-%d %H:%M:%S.%f")

    current_interval = max(0, int(existing["review_interval_days"] or 0))
    current_count = max(0, int(existing["review_count"] or 0))

    if validated_action in ("soon", "later", "someday"):
        next_interval = compute_next_quote_review_interval_days(
            current_interval,
            validated_action,
        )
        next_review_at: str | None = (
            now_dt + timedelta(days=next_interval)
        ).strftime("%Y-%m-%d %H:%M:%S.%f")
        next_state = "active"
        next_count = current_count + 1
    elif validated_action == "master":
        next_interval = current_interval
        next_review_at = None
        next_state = "mastered"
        next_count = current_count + 1
    else:
        # validated_action == "archive"
        next_interval = current_interval
        next_review_at = None
        next_state = "archived"
        next_count = current_count

    con.execute(
        "UPDATE book_quotes "
        "SET review_state = ?, review_interval_days = ?, review_count = ?, "
        "next_review_at = ?, last_reviewed_at = ?, "
        "updated_at = CURRENT_TIMESTAMP "
        "WHERE id = ?",
        (
            next_state,
            next_interval,
            next_count,
            next_review_at,
            now_ts,
            quote_id,
        ),
    )
    refreshed = con.execute(
        f"SELECT {BOOK_QUOTE_Q_SELECT_COLUMNS}, "
        "r.title AS book_title, r.author AS book_author "
        "FROM book_quotes q "
        "JOIN reads r ON r.id = q.read_id "
        "WHERE q.id = ?",
        (quote_id,),
    ).fetchone()
    return serialize_book_quote(dict(refreshed)) if refreshed is not None else None


def set_quote_review_state(
    con: sqlite3.Connection,
    quote_id: int,
    review_state: str,
) -> dict[str, Any] | None:
    """Explicitly set a quote's ``review_state`` (e.g., restore to ``active``)."""
    validated_state = validate_quote_review_state(review_state)
    if quote_id <= 0 or not _table_exists(con, "book_quotes"):
        return None
    existing = con.execute(
        "SELECT id FROM book_quotes WHERE id = ?",
        (quote_id,),
    ).fetchone()
    if existing is None:
        return None

    if validated_state == "active":
        # Restoring an already active quote must not wipe its schedule.
        con.execute(
            "UPDATE book_quotes "
            "SET review_state = 'active', review_interval_days = 0, "
            "next_review_at = NULL, last_reviewed_at = ?, "
            "updated_at = CURRENT_TIMESTAMP "
            "WHERE id = ? AND review_state != 'active'",
            (_quote_resurface_now_ts(), quote_id),
        )
    else:
        now_ts = _quote_resurface_now_ts()
        con.execute(
            "UPDATE book_quotes "
            "SET review_state = ?, next_review_at = NULL, "
            "last_reviewed_at = ?, updated_at = CURRENT_TIMESTAMP "
            "WHERE id = ?",
            (validated_state, now_ts, quote_id),
        )

    refreshed = con.execute(
        f"SELECT {BOOK_QUOTE_Q_SELECT_COLUMNS}, "
        "r.title AS book_title, r.author AS book_author "
        "FROM book_quotes q "
        "JOIN reads r ON r.id = q.read_id "
        "WHERE q.id = ?",
        (quote_id,),
    ).fetchone()
    return serialize_book_quote(dict(refreshed)) if refreshed is not None else None


def earliest_completion_read_at_map(
    completion_rows: Iterable[Mapping[str, Any]],
) -> dict[int, str | None]:
    """Return the earliest ``read_at`` string per ``read_id``, or ``None`` if any completion is undated."""
    best_by_read_id: dict[int, tuple[tuple[datetime, str, str, int], str]] = {}
    undated_read_ids: set[int] = set()
    for row in completion_rows:
        try:
            read_id = int(row["read_id"])
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        if read_id <= 0:
            continue
        if read_id in undated_read_ids:
            continue
        raw_read_at = row.get("read_at")
        read_at_str = str(raw_read_at).strip() if raw_read_at is not None else ""
        if not read_at_str:
            undated_read_ids.add(read_id)
            best_by_read_id.pop(read_id, None)
            continue
        parsed_dt = _parse_read_datetime(read_at_str)
        if parsed_dt is None:
            continue
        created_at = str(row.get("created_at") or "")
        try:
            row_id = int(row.get("id") or 0)
        except (TypeError, ValueError, OverflowError):
            row_id = 0
        key = (parsed_dt, read_at_str, created_at, row_id)
        existing = best_by_read_id.get(read_id)
        if existing is None or key < existing[0]:
            best_by_read_id[read_id] = (key, read_at_str)
    result: dict[int, str | None] = {
        read_id: value for read_id, (_, value) in best_by_read_id.items()
    }
    for read_id in undated_read_ids:
        result[read_id] = None
    return result


def fetch_earliest_read_at_map(
    con: sqlite3.Connection,
    read_ids: Collection[int] | None = None,
) -> dict[int, str | None]:
    """Batch-load the earliest ``read_at`` (or ``None`` if undated) per ``read_id`` from ``read_completions``."""
    if not _table_exists(con, "read_completions"):
        return {}
    fetched: list[dict[str, Any]] = []
    try:
        if read_ids is not None:
            unique_ids = sorted({int(rid) for rid in read_ids if int(rid) > 0})
            if not unique_ids:
                return {}
            chunk_size = 500
            for start in range(0, len(unique_ids), chunk_size):
                chunk = unique_ids[start : start + chunk_size]
                placeholders = ",".join("?" for _ in chunk)
                fetched.extend(
                    dict(row)
                    for row in con.execute(
                        f"SELECT * FROM read_completions WHERE read_id IN ({placeholders})",
                        chunk,
                    ).fetchall()
                )
        else:
            fetched = [
                dict(row)
                for row in con.execute("SELECT * FROM read_completions").fetchall()
            ]
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc).casefold():
            return {}
        raise
    return earliest_completion_read_at_map(fetched)


def resolve_earliest_read_at(
    read_row: Mapping[str, Any],
    earliest_by_read_id: Mapping[int, str | None] | None = None,
) -> Any:
    """Return the earliest completion ``read_at`` (or ``None`` if undated), falling back to ``reads.read_at``."""
    if earliest_by_read_id is not None:
        try:
            read_id = int(read_row["id"])
        except (KeyError, TypeError, ValueError, OverflowError):
            read_id = 0
        if read_id > 0 and read_id in earliest_by_read_id:
            return earliest_by_read_id[read_id]
    return read_row.get("read_at")


def stamp_completion_metadata_from_parent(con: sqlite3.Connection, read_id: int) -> None:
    """Freeze parent fallbacks onto completions before the parent values change.

    A completion with no format of its own is shown and counted with the
    parent's, so copy it down first or a later reread would rewrite history.
    Rubric scores have no fallback and describe only the newest completion.
    """
    rows = [
        dict(row)
        for row in con.execute(
            "SELECT id, read_at, created_at FROM read_completions WHERE read_id=?",
            (read_id,),
        ).fetchall()
    ]
    if not rows:
        return
    con.execute(
        "UPDATE read_completions SET "
        "book_format=COALESCE(read_completions.book_format, r.book_format), "
        "narrator=CASE WHEN COALESCE(read_completions.book_format, r.book_format, 'audiobook')='audiobook' "
        "THEN COALESCE(read_completions.narrator, r.narrator) ELSE read_completions.narrator END, "
        "audio_minutes=CASE WHEN COALESCE(read_completions.book_format, r.book_format, 'audiobook')='audiobook' "
        "THEN COALESCE(read_completions.audio_minutes, r.audio_minutes) ELSE read_completions.audio_minutes END "
        "FROM reads r WHERE r.id=read_completions.read_id AND read_completions.read_id=?",
        (read_id,),
    )
    con.execute(
        "UPDATE read_completions SET review_dimensions=COALESCE(review_dimensions, "
        "(SELECT NULLIF(NULLIF(TRIM(review_dimensions), ''), '{}') FROM reads WHERE id=?)) "
        "WHERE id=?",
        (read_id, int(max(rows, key=completion_recency_key)["id"])),
    )


def sync_read_from_completions(
    con: sqlite3.Connection,
    read_id: int,
    *,
    force_fields: Collection[str] = (),
) -> dict[str, Any] | None:
    """Synchronize parent reads summary fields from the newest completion."""
    if not _table_exists(con, "read_completions"):
        return None
    completion_rows = [
        dict(row)
        for row in con.execute(
            f"SELECT {READ_COMPLETION_SELECT_COLUMNS} "
            "FROM read_completions WHERE read_id=?",
            (read_id,),
        ).fetchall()
    ]
    if not completion_rows:
        return None
    parent_row = con.execute(
        "SELECT book_format, narrator, audio_minutes, review_dimensions "
        "FROM reads WHERE id=?",
        (read_id,),
    ).fetchone()
    parent_data = dict(parent_row) if parent_row is not None else {}
    forced = set(force_fields)
    completion_rows.sort(key=completion_recency_key, reverse=True)
    newest = completion_rows[0]
    effective_rating = next(
        (row.get("rating") for row in completion_rows if row.get("rating") is not None),
        None,
    )
    effective_review = next(
        (str(row.get("review") or "") for row in completion_rows if str(row.get("review") or "").strip()),
        "",
    )
    newest_format = normalize_book_format(newest.get("book_format"))
    if newest_format is not None or "book_format" in forced:
        effective_book_format = newest_format
    else:
        effective_book_format = normalize_book_format(parent_data.get("book_format"))

    newest_narrator = normalize_contributor_credit(newest.get("narrator"))
    if newest_narrator is not None or "narrator" in forced:
        effective_narrator = newest_narrator
    else:
        effective_narrator = normalize_contributor_credit(parent_data.get("narrator"))

    newest_audio_minutes = normalize_audio_minutes(newest.get("audio_minutes"))
    if newest_audio_minutes is not None or "audio_minutes" in forced:
        effective_audio_minutes = newest_audio_minutes
    else:
        effective_audio_minutes = normalize_audio_minutes(parent_data.get("audio_minutes"))

    newest_review_dimensions = _normalize_completion_review_dimensions(
        newest.get("review_dimensions")
    )
    if newest_review_dimensions is not None or "review_dimensions" in forced:
        effective_review_dimensions = newest_review_dimensions or {}
    else:
        effective_review_dimensions = parse_stored_review_dimensions(
            parent_data.get("review_dimensions")
        )
    effective_review_dimensions_json = serialize_review_dimensions_for_storage(
        effective_review_dimensions
    )

    con.execute(
        "UPDATE reads SET read_at=?, rating=?, review=?, book_format=?, narrator=?, "
        "audio_minutes=?, review_dimensions=? WHERE id=?",
        (
            newest.get("read_at"),
            effective_rating,
            effective_review,
            effective_book_format,
            effective_narrator,
            effective_audio_minutes,
            effective_review_dimensions_json,
            read_id,
        ),
    )
    synced = serialize_read_completion(newest)
    synced["rating"] = _normalize_completion_rating(effective_rating)
    synced["review"] = effective_review
    synced["book_format"] = effective_book_format
    synced["narrator"] = effective_narrator
    synced["audio_minutes"] = effective_audio_minutes
    synced["review_dimensions"] = effective_review_dimensions or None
    return synced


def upsert_read_completion(
    con: sqlite3.Connection,
    read_id: int,
    *,
    read_at: str | None,
    rating: float | None,
    review: str,
    source: str,
    book_format: str | None = None,
    narrator: str | None = None,
    audio_minutes: int | None = None,
    review_dimensions: Mapping[str, int | float] | None = None,
) -> tuple[int, bool]:
    """Insert or deduplicate a read_completions row for ``read_id``.

    Returns ``(completion_id, created)``.
    """
    if not _table_exists(con, "read_completions"):
        return 0, False
    normalized_read_at = str(read_at).strip() or None if read_at is not None else None
    normalized_review = str(review or "")
    normalized_format = normalize_book_format(book_format)
    normalized_narrator = normalize_contributor_credit(narrator)
    normalized_audio_minutes = normalize_audio_minutes(audio_minutes)
    serialized_dimensions = _serialize_completion_review_dimensions(review_dimensions)
    existing_rows = [
        dict(row)
        for row in con.execute(
            f"SELECT {READ_COMPLETION_SELECT_COLUMNS} "
            "FROM read_completions WHERE read_id=?",
            (read_id,),
        ).fetchall()
    ]

    match: dict[str, Any] | None = None
    if normalized_read_at is not None:
        for row in existing_rows:
            existing_read_at = (
                str(row["read_at"]).strip() or None if row.get("read_at") is not None else None
            )
            if existing_read_at == normalized_read_at:
                match = row
                break
        if (
            match is None
            and len(existing_rows) == 1
            and not (str(existing_rows[0].get("read_at") or "").strip())
            and not str(existing_rows[0].get("review") or "").strip()
            and (
                existing_rows[0].get("rating") is None
                or rating is None
                or float(existing_rows[0]["rating"]) == float(rating)
            )
        ):
            # Upgrade a single undated placeholder row when a dated completion arrives.
            match = existing_rows[0]
    else:
        if existing_rows:
            existing_rows.sort(key=completion_recency_key, reverse=True)
            match = existing_rows[0]

    if match is not None:
        target_read_at = normalized_read_at if normalized_read_at is not None else match.get("read_at")
        target_rating = rating if rating is not None else match.get("rating")
        target_review = normalized_review if normalized_review else str(match.get("review") or "")
        target_format = normalized_format if normalized_format is not None else match.get("book_format")
        target_narrator = normalized_narrator if normalized_narrator is not None else match.get("narrator")
        target_audio_minutes = (
            normalized_audio_minutes
            if normalized_audio_minutes is not None
            else match.get("audio_minutes")
        )
        target_dimensions = (
            serialized_dimensions
            if serialized_dimensions is not None
            else match.get("review_dimensions")
        )
        con.execute(
            "UPDATE read_completions SET read_at=?, rating=?, review=?, book_format=?, "
            "narrator=?, audio_minutes=?, review_dimensions=? WHERE id=?",
            (
                target_read_at,
                target_rating,
                target_review,
                target_format,
                target_narrator,
                target_audio_minutes,
                target_dimensions,
                int(match["id"]),
            ),
        )
        return int(match["id"]), False

    cursor = con.execute(
        "INSERT INTO read_completions ("
        "read_id, read_at, rating, review, source, book_format, narrator, audio_minutes, review_dimensions"
        ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            read_id,
            normalized_read_at,
            rating,
            normalized_review,
            str(source or "manual"),
            normalized_format,
            normalized_narrator,
            normalized_audio_minutes,
            serialized_dimensions,
        ),
    )
    return int(cursor.lastrowid or 0), True


def sync_latest_completion_from_read(
    con: sqlite3.Connection,
    read_id: int,
    *,
    read_at: str | None,
    rating: float | None,
    review: str,
    source: str,
    book_format: str | None = None,
    narrator: str | None = None,
    audio_minutes: int | None = None,
    review_dimensions: Mapping[str, int | float] | None = None,
    read_at_updated: bool = False,
    rating_updated: bool = False,
    review_updated: bool = False,
    book_format_updated: bool = False,
    narrator_updated: bool = False,
    audio_minutes_updated: bool = False,
    review_dimensions_updated: bool = False,
) -> None:
    """Keep the newest read_completions row synced with PUT /api/reading-history/{read_id}."""
    if not _table_exists(con, "read_completions"):
        return
    serialized_dimensions = _serialize_completion_review_dimensions(review_dimensions)
    existing_rows = [
        dict(row)
        for row in con.execute(
            f"SELECT {READ_COMPLETION_SELECT_COLUMNS} "
            "FROM read_completions WHERE read_id=?",
            (read_id,),
        ).fetchall()
    ]
    if not existing_rows:
        con.execute(
            "INSERT INTO read_completions ("
            "read_id, read_at, rating, review, source, book_format, narrator, audio_minutes, review_dimensions"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                read_id,
                read_at,
                rating,
                str(review or ""),
                str(source or "manual"),
                normalize_book_format(book_format),
                normalize_contributor_credit(narrator),
                normalize_audio_minutes(audio_minutes),
                serialized_dimensions,
            ),
        )
        return
    newest = max(existing_rows, key=completion_recency_key)
    next_read_at = read_at if read_at_updated else newest.get("read_at")
    next_rating = rating if rating_updated else newest.get("rating")
    next_review = str(review or "") if review_updated else str(newest.get("review") or "")
    next_book_format = (
        normalize_book_format(book_format)
        if book_format_updated
        else newest.get("book_format")
    )
    next_narrator = (
        normalize_contributor_credit(narrator)
        if narrator_updated
        else newest.get("narrator")
    )
    next_audio_minutes = (
        normalize_audio_minutes(audio_minutes)
        if audio_minutes_updated
        else newest.get("audio_minutes")
    )
    next_review_dimensions = (
        serialized_dimensions
        if review_dimensions_updated
        else newest.get("review_dimensions")
    )
    con.execute(
        "UPDATE read_completions SET read_at=?, rating=?, review=?, book_format=?, "
        "narrator=?, audio_minutes=?, review_dimensions=? WHERE id=?",
        (
            next_read_at,
            next_rating,
            next_review,
            next_book_format,
            next_narrator,
            next_audio_minutes,
            next_review_dimensions,
            int(newest["id"]),
        ),
    )
