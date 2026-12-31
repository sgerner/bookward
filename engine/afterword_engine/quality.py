"""Candidate identity, metadata quality, and catalog enrichment.

Source feeds are useful discovery signals, but they are not authoritative book
records.  This module keeps the ingest boundary conservative: malformed rows
are rejected, plausible rows without a catalog match are quarantined, and
accepted rows carry a stable provider/work/ISBN match when one is available.

The catalog lookups are deliberately best-effort.  A provider outage must not
erase a candidate that a reader explicitly saved, so the audit records the
failure and leaves the row in quarantine for a later retry.
"""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import replace
from difflib import SequenceMatcher
import hashlib
import json
import logging
import re
import sqlite3
import threading
import time
import unicodedata
import uuid
from collections.abc import Awaitable, Callable, Collection, Iterable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any
import httpx

from . import google_books_access
from .catalog_guards import (
    _DERIVATIVE_CATEGORY_PATTERNS,
    _FOREIGN_TITLE_LANGUAGE_PATTERNS,
    _non_latin_scripts,
    catalog_derivative_subjects_conflict,
    catalog_edition_markers,
    catalog_language_allowed,
    catalog_language_codes,  # noqa: F401 - re-exported for callers/tests
    catalog_title_allowed,
)
from .call_numbers import (
    extract_openlibrary_ddc,
    extract_openlibrary_lcc,
    normalize_ddc,
    normalize_lcc,
)
from .catalog_ratings import parse_catalog_rating, rating_snapshot
from .config import settings
from .covers import (
    GOOGLE_BOOKS_SEARCH,
    METADATA_GENRE_LIMIT,
    METADATA_NORMALIZATION_VERSION,
    OPEN_LIBRARY_SEARCH,
    _CATALOG_PROVIDER_FAILURE_STATUSES,
    _bounded_source_payload,
    _catalog_genres,
    _catalog_page_count,
    _classify_catalog_http_error,
    _clean_metadata_text,
    _field_provenance,
    _isbn_identifier_evidence,
    google_books_preview_url,
    validate_preview_url,
    _isbn_provenance_values,
    _openlibrary_publication_date,
    _openlibrary_request,
    _page_candidates,
    _publication_date,
    _query_isbn_matches,
    _record_page_source,
    _utc_now,
    is_weak_cover_url,
    metadata_client,
    parse_page_count,
    safe_cover_url,
)
from .database import (
    _verify_active_write_context,
    _CANDIDATE_SOURCE_PRIORITY_ORDER,
    candidate_on_shortlist_sql,
    connect,
    fenced_async,
    persist_metadata_field_provenance,
    promote_enabled_checked_candidates,
    private_setting,
    recompute_candidate_sources,
    rows,
    transaction,
    upsert_settings,
    verify_connection_restore_fence,
    verify_restore_fence,
)
from .event_reversals import event_not_undone_feedback_sql, feedback_active_sql
from .http_bounds import JSON_CONTENT_TYPES, stream_response_async
from .identity import (
    ReadIdentityIndex,
    WorkIdentityIndex,
    _AUTHOR_SUFFIXES,
    _OPEN_LIBRARY_EDITION,
    _SERIES_NUMBER,
    _folded_author_match_key,
    _isbn_match_keys,
    _raw_isbn_disqualified,
    _title_for_catalog_query,
    _title_without_format_suffix,
    book_openlibrary_work_id,
    book_row_exact_and_prefix_match_keys,
    canonical_part,
    fold_latin_part,
    normalize_key,
    extract_series_info,
)
from .isbn import canonical_isbn, isbn_parts, isbn_parts_from_source
from .jobs import (
    QUALITY_RECOVERY_MANUAL_KEY,
    QUALITY_RETRY_QUARANTINED_BEFORE_KEY,
    active_job_claim,
    current_job_stop_requested,
    fenced_write_transaction,
    run_fenced_write_stage,
    update_job_progress,
    verify_active_job_claim,
)
from .security import safe_error_message
from .subjects import extract_classification_subjects, extract_series_subjects
from .tenancy import profile_database_path


_DEFAULT_PRIVATE_SETTING = private_setting
_DEDUPE_YIELD_INTERVAL = 32


LOGGER = logging.getLogger(__name__)
QUALITY_VERSION = "candidate-quality-v7"
_NON_CATALOG_PROVIDERS = frozenset({"source", "penguinrandomhouse"})
_POLLUTION_FLAGS = frozenset(
    {
        "catalog_homonym_author",
        "catalog_derivative_edition",
        "catalog_foreign_language",
    }
)
DYNAMIC_OVERLAP_FLAGS = frozenset(
    {
        "read_overlap",
        "shortlisted_overlap",
        "duplicate_identity",
    }
)


def _parse_flags_list(raw_flags: object) -> list[str]:
    if isinstance(raw_flags, str):
        try:
            parsed = json.loads(raw_flags)
        except (TypeError, ValueError, json.JSONDecodeError):
            return []
        raw_flags = parsed
    if isinstance(raw_flags, (tuple, set, frozenset)):
        raw_flags = list(raw_flags)
    if not isinstance(raw_flags, list):
        return []
    seen: list[str] = []
    for item in raw_flags:
        flag = str(item or "").strip()
        if flag and flag not in seen:
            seen.append(flag)
    return seen


def _merge_dynamic_flag(raw_flags: object, dynamic_flag: str) -> str:
    intrinsic = [
        flag for flag in _parse_flags_list(raw_flags) if flag not in DYNAMIC_OVERLAP_FLAGS
    ]
    intrinsic.append(dynamic_flag)
    return json.dumps(intrinsic, separators=(",", ":"))


def _strip_dynamic_flags(raw_flags: object) -> str:
    intrinsic = [
        flag for flag in _parse_flags_list(raw_flags) if flag not in DYNAMIC_OVERLAP_FLAGS
    ]
    return json.dumps(intrinsic, separators=(",", ":"))
APPLE_BOOKS_SEARCH = "https://itunes.apple.com/search"
CATALOG_CONCURRENCY = 8
CATALOG_LIMIT = 10
CATALOG_PROVIDER_RETRY_HOURS = 24
CATALOG_QUARANTINE_RETRY_DAYS = 14
QUALITY_AUDIT_BATCH_SIZE = 50
QUALITY_AUDIT_SUBBATCH_SIZE = 10
QUALITY_AUDIT_TIME_BUDGET_SECONDS = 30.0
QUALITY_SWEEP_MODE_KEY = "candidate_quality_audit_mode"
QUALITY_SWEEP_STARTED_AT_KEY = "candidate_quality_audit_started_at"
QUALITY_SWEEP_ACTIVE_KEY = "candidate_quality_audit_active"
QUALITY_SWEEP_COMPLETED_AT_KEY = "candidate_quality_audit_completed_at"
_audit_monotonic = time.monotonic
_AUDIT_TIMESTAMP_LOCK = threading.Lock()
_LAST_AUDIT_TIMESTAMP_US = 0


def _utc_audit_timestamp() -> str:
    """Return a strictly increasing naive UTC timestamp with >=1ms step for SQLite julianday()."""

    global _LAST_AUDIT_TIMESTAMP_US
    epoch_us = int(datetime.now(UTC).timestamp() * 1_000_000)
    with _AUDIT_TIMESTAMP_LOCK:
        if epoch_us < _LAST_AUDIT_TIMESTAMP_US + 1_000:
            epoch_us = _LAST_AUDIT_TIMESTAMP_US + 1_000
        _LAST_AUDIT_TIMESTAMP_US = epoch_us
    resolved = datetime.fromtimestamp(epoch_us / 1_000_000, tz=UTC).replace(tzinfo=None)
    return resolved.isoformat(sep=" ", timespec="microseconds")

_TRAILING_PAREN = re.compile(r"\s*\([^()]{2,80}\)\s*$")
_AUTHOR_SPLIT = re.compile(r"\s*(?:,|;|&|\band\b)\s*", re.IGNORECASE)
_LOCAL_DERIVATIVE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "omnibus",
        re.compile(r"\bomnibus(?:es)?\b", re.IGNORECASE),
    ),
    (
        "box_set",
        re.compile(
            rf"\b(?:box\s*sets?|boxed\s+sets?|complete\s+(?:collection|series|trilogy|duology|quartet|saga)|"
            rf"[2-9]\s*-?\s*in\s*-?\s*1|(?:two|three|four)\s+in\s+one)\b"
            rf"|\b\d+\s*-?\s*(?:book|volume|vol\.?)\s+(?:set|bundle|collection|pack)\b"
            rf"|\b(?:book|series|trilogy|duology|saga)\s+bundles?\b"
            rf"|\b(?:books|volumes|vols\.?)\s+{_SERIES_NUMBER}\s*(?:-|–|—|to|through)\s*{_SERIES_NUMBER}\b"
            rf"|#\s*\d+\s*(?:-|–|—)\s*\d+\b",
            re.IGNORECASE,
        ),
    ),
    _DERIVATIVE_CATEGORY_PATTERNS[0],  # summary
    _DERIVATIVE_CATEGORY_PATTERNS[1],  # study_guide
    _DERIVATIVE_CATEGORY_PATTERNS[2],  # workbook
    (
        "unofficial_companion",
        re.compile(
            r"\b(?:unofficial|unauthorized)\b.*\b(?:companions?|guides?|handbooks?|manuals?|biograph(?:y|ies)|editions?|books?|lexicons?|trivia)\b"
            r"|\b(?:companions?|guides?|handbooks?|manuals?)\b.*\b(?:unofficial|unauthorized)\b"
            r"|\b(?:unofficial|unauthorized)\s+companions?\b"
            r"|\b(?:reader'?s?|viewing|listening|official|series|episode|ultimate)\s+companions?\b"
            r"|\btrivia\s+(?:and|&|book|guide|questions)\b",
            re.IGNORECASE,
        ),
    ),
)
_LOCAL_REJECTION_FLAGS = frozenset(
    {
        "missing_title",
        "noise_title",
        "missing_author",
        "unknown_author",
        "title_equals_author",
        "title_contains_url",
        "box_set",
        "omnibus",
        "summary",
        "study_guide",
        "workbook",
        "unofficial_companion",
    }
)
INTRINSIC_LOCAL_REJECT_FLAGS = _LOCAL_REJECTION_FLAGS
_DISQUALIFYING_DECISION_FLAGS = frozenset(
    {
        *_LOCAL_REJECTION_FLAGS,
        "empty_title_tokens",
        "invalid_source_url",
        "corrupt_isbn",
        "identifier_mismatch",
        "catalog_unmatched",
        "catalog_match_ambiguous",
        *_POLLUTION_FLAGS,
    }
)
UNKNOWN_AUTHOR_RE = re.compile(
    r"^(?:unknown(?:\s+author)?|n/?a|none|null|various(?:\s+authors?)?|anonymous|staff)$",
    re.IGNORECASE,
)
NOISE_TITLE_RE = re.compile(
    r"^(?:untitled|unknown|new releases?|coming soon|book list|books?|n/?a|none|null)$",
    re.IGNORECASE,
)


def _text(value: object, limit: int) -> str:
    value = unicodedata.normalize("NFKC", str(value or ""))
    return " ".join(value.strip().split())[:limit]


def _tokens(value: object) -> set[str]:
    return set(canonical_part(value).split())


def _author_tokens(value: object) -> list[str]:
    tokens = fold_latin_part(value).split()
    while len(tokens) > 1 and tokens[-1] in _AUTHOR_SUFFIXES:
        tokens.pop()
    return tokens


def _split_author_values(value: object) -> list[str]:
    if isinstance(value, (list, tuple, set)):
        raw_items = [str(item) for item in value if item]
    else:
        raw_items = [str(value or "")]
    parts: list[str] = []
    for raw in raw_items:
        for piece in _AUTHOR_SPLIT.split(raw):
            cleaned = piece.strip()
            if cleaned:
                parts.append(cleaned)
    return parts


def _single_author_matches(left: object, right: object) -> bool:
    key_a = _folded_author_match_key(left)
    key_b = _folded_author_match_key(right)
    if not key_a or not key_b:
        return False
    norm_a = fold_latin_part(left)
    norm_b = fold_latin_part(right)
    if key_a == key_b or (norm_a and norm_a == norm_b):
        return True
    parts_a = _author_tokens(left)
    parts_b = _author_tokens(right)
    return bool(
        len(parts_a) >= 2
        and len(parts_b) >= 2
        and parts_a[-1] == parts_b[-1]
        and parts_a[0][0] == parts_b[0][0]
        and (
            parts_a[0] == parts_b[0]
            or len(parts_a[0]) == 1
            or len(parts_b[0]) == 1
        )
    )


def _single_author_similarity(left: object, right: object) -> float:
    key_a = _folded_author_match_key(left)
    key_b = _folded_author_match_key(right)
    if not key_a or not key_b:
        return 0.0
    norm_a = fold_latin_part(left)
    norm_b = fold_latin_part(right)
    if key_a == key_b or (norm_a and norm_a == norm_b):
        return 1.0
    parts_a = _author_tokens(left)
    parts_b = _author_tokens(right)
    if not parts_a or not parts_b:
        return 0.0
    token_a, token_b = set(parts_a), set(parts_b)
    shared = token_a & token_b
    overlap = len(shared) / max(1, len(token_a | token_b))
    if _single_author_matches(left, right):
        return max(overlap, 0.85)
    surname_match = len(parts_a) >= 2 and len(parts_b) >= 2 and parts_a[-1] == parts_b[-1]
    conflicting_given_names = (
        len(parts_a) >= 2
        and len(parts_b) >= 2
        and parts_a[0] != parts_b[0]
        and len(parts_a[0]) > 1
        and len(parts_b[0]) > 1
    )
    if conflicting_given_names:
        return 0.55 if surname_match else min(0.55, overlap)
    surname_score = 0.55 if surname_match else 0.0
    return max(overlap, surname_score)


def _author_similarity(left: object, right: object) -> float:
    left_parts = _split_author_values(left)
    right_parts = _split_author_values(right)
    if not left_parts or not right_parts:
        return 0.0
    best = 0.0
    if isinstance(left, str) and isinstance(right, str):
        best = _single_author_similarity(left, right)
    for left_author in left_parts:
        for right_author in right_parts:
            best = max(best, _single_author_similarity(left_author, right_author))
    return best


def _author_has_homonym_conflict(left: object, right: object) -> bool:
    if _author_similarity(left, right) >= 0.65:
        return False
    for left_author in _split_author_values(left):
        parts_a = _author_tokens(left_author)
        if len(parts_a) < 2 or len(parts_a[0]) <= 1:
            continue
        for right_author in _split_author_values(right):
            parts_b = _author_tokens(right_author)
            if (
                len(parts_b) >= 2
                and len(parts_b[0]) > 1
                and parts_a[-1] == parts_b[-1]
                and parts_a[0] != parts_b[0]
            ):
                return True
    return False


def _strip_foreign_edition_suffix(title: object) -> str:
    raw = _title_without_format_suffix(title)
    for _lang, pattern in _FOREIGN_TITLE_LANGUAGE_PATTERNS:
        raw = pattern.sub("", raw).strip()
    raw = re.sub(r"\s*\(\s*\)\s*|\s*\[\s*\]\s*", " ", raw).strip(" -–—:()[]")
    return raw


def _string_title_similarity(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    token_a = set(a.split())
    token_b = set(b.split())
    shared = token_a & token_b
    overlap = len(shared) / max(1, len(token_a | token_b))
    return max(overlap, SequenceMatcher(None, a, b).ratio())


def _title_similarity(left: object, right: object) -> float:
    if not catalog_title_allowed(left, right):
        return 0.0
    info_left = extract_series_info(left)
    info_right = extract_series_info(right)
    if (
        info_left.volume
        and info_right.volume
        and info_left.volume != info_right.volume
    ):
        return 0.0
    if (
        info_left.volume
        and info_left.volume != "1"
        and info_left.base_matches_series
        and not info_right.volume
    ) or (
        info_right.volume
        and info_right.volume != "1"
        and info_right.base_matches_series
        and not info_left.volume
    ):
        return 0.0

    a = fold_latin_part(left)
    b = fold_latin_part(right)
    score = _string_title_similarity(a, b)
    if score == 1.0:
        return 1.0
    stripped_a = fold_latin_part(_title_without_format_suffix(left))
    stripped_b = fold_latin_part(_title_without_format_suffix(right))
    if stripped_a != a or stripped_b != b:
        score = max(score, _string_title_similarity(stripped_a, stripped_b))
    if info_left.volume and info_left.volume == info_right.volume:
        base_left = fold_latin_part(_title_without_format_suffix(info_left.base_title))
        base_right = fold_latin_part(_title_without_format_suffix(info_right.base_title))
        if base_left and base_right:
            score = max(score, _string_title_similarity(base_left, base_right))
    _, req_langs = catalog_edition_markers(left)
    _, cat_langs = catalog_edition_markers(right)
    if req_langs or cat_langs:
        lang_stripped_a = fold_latin_part(_strip_foreign_edition_suffix(left))
        lang_stripped_b = fold_latin_part(_strip_foreign_edition_suffix(right))
        if lang_stripped_a and lang_stripped_b:
            score = max(score, _string_title_similarity(lang_stripped_a, lang_stripped_b))
    raw_left = str(left or "").strip()
    raw_right = str(right or "").strip()
    if bool(_TRAILING_PAREN.search(raw_left)) != bool(_TRAILING_PAREN.search(raw_right)):
        base_a = fold_latin_part(_TRAILING_PAREN.sub("", raw_left))
        base_b = fold_latin_part(_TRAILING_PAREN.sub("", raw_right))
        if len(base_a.split()) >= 2 and len(base_b.split()) >= 2:
            score = max(score, _string_title_similarity(base_a, base_b))
    return score


def _catalog_item_targets_work(
    requested_title: object,
    requested_author: object,
    catalog_title: object,
    catalog_author: object,
    *,
    isbn_matched: bool = False,
) -> bool:
    if isbn_matched:
        return True
    if _author_similarity(requested_author, catalog_author) < 0.65:
        return False
    req_key = fold_latin_part(_title_without_format_suffix(requested_title))
    if not req_key:
        return False
    cat_full = fold_latin_part(catalog_title)
    cat_stripped = fold_latin_part(_strip_foreign_edition_suffix(catalog_title))
    cat_base = fold_latin_part(_TRAILING_PAREN.sub("", str(catalog_title or "").strip()))
    return bool(
        _string_title_similarity(req_key, cat_stripped) >= 0.82
        or _string_title_similarity(req_key, cat_base) >= 0.82
        or (len(req_key) >= 4 and f" {req_key} " in f" {cat_full} ")
    )


def _is_unknown_or_missing_author(value: object) -> bool:
    cleaned = _text(value, 300)
    return len(cleaned) < 2 or bool(UNKNOWN_AUTHOR_RE.fullmatch(cleaned))


def _record_item_pollution_flags(
    pollution_flags: set[str] | None,
    *,
    requested_title: object,
    requested_author: object,
    catalog_title: object,
    catalog_author: object,
    isbn_matched: bool = False,
) -> None:
    if pollution_flags is None:
        return
    if _is_unknown_or_missing_author(requested_author):
        return
    req_deriv, req_langs = catalog_edition_markers(requested_title)
    cat_deriv, cat_langs = catalog_edition_markers(catalog_title)
    if _catalog_item_targets_work(
        requested_title,
        requested_author,
        catalog_title,
        catalog_author,
        isbn_matched=isbn_matched,
    ):
        if req_deriv != cat_deriv:
            pollution_flags.add("catalog_derivative_edition")
        if (cat_langs - req_langs) or (_non_latin_scripts(catalog_title) - _non_latin_scripts(requested_title)):
            pollution_flags.add("catalog_foreign_language")
    req_key = fold_latin_part(_title_without_format_suffix(requested_title))
    cat_key = fold_latin_part(_title_without_format_suffix(catalog_title))
    if _string_title_similarity(req_key, cat_key) >= 0.82 and _author_has_homonym_conflict(
        requested_author, catalog_author
    ):
        pollution_flags.add("catalog_homonym_author")


def _is_accepted_match(match: dict[str, Any] | None) -> bool:
    return bool(
        match
        and match.get("quality_score", 0) >= 0.82
        and match.get("title_match", 0) >= 0.82
        and match.get("author_match", 0) >= 0.65
    )


def _first_isbn(values: object) -> tuple[str, str]:
    return isbn_parts(values)


def local_flags(candidate: dict[str, Any]) -> list[str]:
    """Return deterministic defects that do not require a network lookup."""

    title = _text(candidate.get("title"), 500)
    author = _text(candidate.get("author"), 300)
    flags: list[str] = []
    if len(title) < 2:
        flags.append("missing_title")
    elif NOISE_TITLE_RE.fullmatch(title):
        flags.append("noise_title")
    if len(author) < 2:
        flags.append("missing_author")
    elif UNKNOWN_AUTHOR_RE.fullmatch(author):
        flags.append("unknown_author")
    if title and author and canonical_part(title) == canonical_part(author):
        flags.append("title_equals_author")
    if title and ("http://" in title.casefold() or "https://" in title.casefold()):
        flags.append("title_contains_url")
    if len(_tokens(title)) < 1:
        flags.append("empty_title_tokens")
    if title:
        for flag_name, pattern in _LOCAL_DERIVATIVE_PATTERNS:
            if pattern.search(title):
                flags.append(flag_name)
    raw_genres = candidate.get("genres")
    if isinstance(raw_genres, str):
        try:
            raw_genres = json.loads(raw_genres)
        except (TypeError, ValueError):
            raw_genres = [raw_genres] if raw_genres.strip() else []
    if raw_genres and catalog_derivative_subjects_conflict("", raw_genres):
        flags.append("study_guide")
    source_url = str(candidate.get("source_url") or "").strip()
    if source_url and not source_url.startswith(("https://", "http://", "association://")):
        flags.append("invalid_source_url")
    for field in ("isbn13", "isbn10", "isbn"):
        raw_value = candidate.get(field)
        if isinstance(raw_value, (list, tuple, set)):
            non_empty_values = [item for item in raw_value if str(item or "").strip()]
            if non_empty_values and not any(isbn_parts(non_empty_values)):
                flags.append("corrupt_isbn")
                break
        elif str(raw_value or "").strip() and not any(isbn_parts(raw_value)):
            flags.append("corrupt_isbn")
            break
    return sorted(set(flags))


def _provider_match(
    *,
    provider: str,
    provider_id: str,
    work_id: str,
    title: str,
    author: str,
    catalog_title: str,
    catalog_author: str,
    isbn13: str = "",
    isbn10: str = "",
    description: str = "",
    description_kind: str = "",
    description_source_field: str = "",
    opening_sentence: str = "",
    preview_url: str = "",
    release_date: str = "",
    release_date_kind: str = "",
    release_date_source_field: str = "",
    cover_url: str = "",
    genres: list[str] | None = None,
    series_tags: list[str] | None = None,
    ddc: str | None = None,
    lcc: str | None = None,
    page_count: int | None = None,
    rating_average: object = None,
    rating_count: object = None,
    source_payload: object = None,
    identifier_evidence: str = "not_applicable",
    identifier_verified: bool = False,
) -> dict[str, Any]:
    title_match = _title_similarity(title, catalog_title)
    if (
        _is_unknown_or_missing_author(author)
        and identifier_verified
        and not _is_unknown_or_missing_author(catalog_author)
        and title_match >= 0.82
    ):
        author_match = 1.0
    else:
        author_match = _author_similarity(author, catalog_author)
    confidence = min(1.0, (title_match * 0.65) + (author_match * 0.35))
    if title_match >= 0.98 and author_match >= 0.98:
        confidence = 1.0
    cleaned_description = _clean_metadata_text(description, 4000)
    cleaned_opening_sentence = _clean_metadata_text(opening_sentence, 1500)
    validated_preview_url = validate_preview_url(preview_url)
    normalized_genres = _catalog_genres(genres, limit=METADATA_GENRE_LIMIT)
    normalized_series_tags = list(
        dict.fromkeys(str(tag).strip() for tag in (series_tags or []) if str(tag).strip())
    )
    description_content_quality_heuristic = 0.0
    if cleaned_description:
        length_quality = min(1.0, len(cleaned_description) / 600.0)
        description_content_quality_heuristic = round(
            (0.5 + 0.5 * length_quality)
            if description_kind == "synopsis"
            else 0.5 * length_quality,
            4,
        )
    if release_date:
        normalized_release_date, inferred_date_kind = _publication_date(release_date)
        if normalized_release_date:
            release_date = normalized_release_date
            release_date_kind = release_date_kind or inferred_date_kind or ""
        else:
            release_date = ""
            release_date_kind = ""
    fields: dict[str, Any] = {}
    if cleaned_description:
        fields["description"] = _field_provenance(
            provider,
            provider_id,
            cleaned_description,
            kind=description_kind,
            source_field=description_source_field,
        )
        fields["description"]["identity_quality_score"] = round(confidence, 4)
        fields["description"]["content_quality_heuristic"] = description_content_quality_heuristic
        fields["description"]["content_quality_note"] = "Heuristic from field type and normalized character length; not a calibrated probability."
    if normalized_genres or normalized_series_tags:
        fields["genres"] = _field_provenance(
            provider, provider_id, normalized_genres, kind="subjects",
            source_field="subject" if provider == "openlibrary" else "categories",
        )
        fields["genres"]["identity_quality_score"] = round(confidence, 4)
    if cover_url:
        fields["cover_url"] = _field_provenance(
            provider, provider_id, cover_url, kind="cover",
            source_field="cover_i" if provider == "openlibrary" else "imageLinks",
        )
    if release_date:
        fields["release_date"] = _field_provenance(
            provider, provider_id, release_date, kind=release_date_kind or "date",
            source_field=release_date_source_field,
        )
    return {
        "provider": provider,
        "provider_id": provider_id,
        "work_id": work_id,
        "isbn13": isbn13,
        "isbn10": isbn10,
        "identifier_evidence": identifier_evidence,
        "identifier_verified": bool(identifier_verified),
        "title_match": round(title_match, 4),
        "author_match": round(author_match, 4),
        "quality_score": round(confidence, 4),
        "identity_quality_score": round(confidence, 4),
        "catalog_title": _text(catalog_title, 500),
        "catalog_author": _text(catalog_author, 300),
        "description": cleaned_description,
        "description_kind": description_kind,
        "description_source_field": description_source_field,
        "description_opening_sentence": cleaned_opening_sentence,
        "opening_sentence": cleaned_opening_sentence,
        "preview_url": validated_preview_url,
        "description_provider": provider if cleaned_description else "",
        "description_provider_id": provider_id if cleaned_description else "",
        "description_content_quality_heuristic": description_content_quality_heuristic,
        "release_date": _text(release_date, 32),
        "release_date_kind": release_date_kind if release_date else "",
        "release_date_source_field": release_date_source_field if release_date else "",
        "cover_url": cover_url,
        "genres": normalized_genres,
        "series_tags": normalized_series_tags,
        "ddc": normalize_ddc(ddc),
        "lcc": normalize_lcc(lcc),
        "page_count": parse_page_count(page_count),
        **(
            {"rating_average": rating_average, "rating_count": rating_count}
            if settings.community_ratings_enabled and parse_catalog_rating(rating_average, rating_count)
            else {}
        ),
        "genres_provider": provider if (normalized_genres or normalized_series_tags) else "",
        "genres_provider_id": provider_id if (normalized_genres or normalized_series_tags) else "",
        "cover_provider": provider if cover_url else "",
        "cover_provider_id": provider_id if cover_url else "",
        "release_date_provider": provider if release_date else "",
        "release_date_provider_id": provider_id if release_date else "",
        "metadata_provenance": {
            "fetched_at": _utc_now(),
            "normalization_version": METADATA_NORMALIZATION_VERSION,
            "fields": fields,
            "fetch_trace": [],
            "source_payloads": [
                {"provider": provider, "provider_id": provider_id, "payload": _bounded_source_payload(source_payload)}
            ] if source_payload else [],
        },
    }


_CATALOG_PROVIDER_LABELS: dict[str, str] = {
    "openlibrary": "Open Library",
    "google_books": "Google Books",
    "apple_books": "Apple Books",
}


async def _fetch_catalog_json(
    client: httpx.AsyncClient,
    url: str,
    *,
    provider: str,
    query_kind: str,
    params: Mapping[str, Any],
    trace: list[dict[str, Any]] | None = None,
    request: Callable[..., Awaitable[httpx.Response]] | None = None,
    rate_limit_statuses: Collection[int] = frozenset(),
) -> tuple[Any, dict[str, Any]] | None:
    fetch_trace: dict[str, Any] = {
        "provider": provider,
        "fetched_at": _utc_now(),
        "query_kind": query_kind,
        "status": "request_error",
    }
    if trace is not None:
        trace.append(fetch_trace)
    provider_label = _CATALOG_PROVIDER_LABELS.get(provider, provider)
    try:
        response = (
            await request(client, url, params=params)
            if request is not None
            else await stream_response_async(
                client,
                "GET",
                url,
                params=params,
                max_bytes=settings.source_max_bytes,
                allowed_content_types=JSON_CONTENT_TYPES,
                allow_missing_content_type=True,
                raise_for_status=False,
                content_type_error=f"{provider_label} returned an unsupported content type",
                size_error=f"{provider_label} response is too large",
            )
        )
        fetch_trace["http_status"] = response.status_code
        if response.is_error:
            classified = _classify_catalog_http_error(response)
            fetch_trace["status"] = (
                "rate_limited"
                if classified == "rate_limited" or response.status_code in rate_limit_statuses
                else classified
            )
            return None
        try:
            payload = response.json()
        except ValueError:
            fetch_trace["status"] = "invalid_json"
            return None
    except Exception as exc:
        fetch_trace["error_type"] = type(exc).__name__
        return None
    return payload, fetch_trace


def _select_best_provider_match(
    candidates: Iterable[dict[str, Any]],
    fetch_trace: dict[str, Any],
    *,
    isbn: str = "",
    mismatched_identifiers: int = 0,
    include_identifier_trace: bool = True,
) -> dict[str, Any] | None:
    best: dict[str, Any] | None = None
    matched_count = 0
    for match in candidates:
        matched_count += 1
        if best is None or (
            _is_accepted_match(match),
            bool(match.get("identifier_verified")),
            match.get("identifier_evidence") != "mismatch",
            match["quality_score"],
            match["description_kind"] == "synopsis",
            match["description_content_quality_heuristic"],
            len(match["genres"]),
        ) > (
            _is_accepted_match(best),
            bool(best.get("identifier_verified")),
            best.get("identifier_evidence") != "mismatch",
            best["quality_score"],
            best["description_kind"] == "synopsis",
            best["description_content_quality_heuristic"],
            len(best["genres"]),
        ):
            best = match
    fetch_trace["matched_count"] = matched_count
    if include_identifier_trace:
        fetch_trace["mismatched_identifier_count"] = mismatched_identifiers
    if best:
        fetch_trace["status"] = "matched"
        fetch_trace["provider_id"] = best["provider_id"]
        fetch_trace["available_fields"] = [
            field for field in ("description", "genres", "cover_url", "release_date") if best.get(field)
        ]
        if include_identifier_trace:
            source_payloads = best["metadata_provenance"]["source_payloads"]
            identifiers = source_payloads[0]["payload"].get("identifiers", []) if source_payloads else []
            evidence, verified = _isbn_identifier_evidence(isbn, identifiers)
            fetch_trace["identifier_evidence"] = evidence
            fetch_trace["identifier_verified"] = verified
            best["isbn_verified"] = bool(isbn and verified)
        else:
            best["isbn_verified"] = False
        best["metadata_provenance"]["fetch_trace"] = [fetch_trace]
    else:
        fetch_trace["status"] = "no_match"
        if include_identifier_trace and isbn:
            fetch_trace["identifier_evidence"] = "mismatch" if mismatched_identifiers else "no_result"
            fetch_trace["identifier_verified"] = False
    return best


async def _open_library_match(
    title: str,
    author: str,
    client: httpx.AsyncClient,
    *,
    isbn: str = "",
    expected_isbn: str = "",
    trace: list[dict[str, Any]] | None = None,
    pollution_flags: set[str] | None = None,
) -> dict[str, Any] | None:
    query_title = _title_for_catalog_query(title) or title
    params = {
        ("isbn" if isbn else "title"): isbn or query_title[:500],
        **({} if isbn else {"author": author[:300]}),
        "limit": CATALOG_LIMIT,
        "fields": (
            "key,title,author_name,cover_i,first_publish_year,first_publish_date,first_sentence,"
            "description,subject,isbn,isbn13,edition_key,language,number_of_pages_median,ddc,lcc"
            + (",ratings_average,ratings_count" if settings.community_ratings_enabled else "")
        ),
    }
    fetched = await _fetch_catalog_json(
        client,
        OPEN_LIBRARY_SEARCH,
        provider="openlibrary",
        query_kind="isbn" if isbn else "title_author",
        params=params,
        trace=trace,
        request=_openlibrary_request,
        rate_limit_statuses={429},
    )
    if fetched is None:
        return None
    payload, fetch_trace = fetched
    docs = payload.get("docs", []) if isinstance(payload, dict) else []
    target_isbn = isbn or expected_isbn
    candidates: list[dict[str, Any]] = []
    mismatched_identifiers = 0
    for doc in docs if isinstance(docs, list) else []:
        if not isinstance(doc, dict):
            continue
        raw_identifiers = [doc.get("isbn13"), doc.get("isbn"), doc.get("isbn10")]
        if isbn and not _query_isbn_matches(isbn, raw_identifiers):
            mismatched_identifiers += 1
            continue
        authors = doc.get("author_name") or []
        if isinstance(authors, str):
            authors = [authors]
        catalog_author = ", ".join(str(value) for value in authors if value)
        catalog_title = str(doc.get("title") or "")
        if not catalog_language_allowed(title, doc.get("language")):
            if isbn:
                mismatched_identifiers += 1
            if pollution_flags is not None and _catalog_item_targets_work(
                title, author, catalog_title, catalog_author, isbn_matched=bool(isbn)
            ):
                pollution_flags.add("catalog_foreign_language")
            continue
        doc_evidence, doc_verified = _isbn_identifier_evidence(target_isbn, raw_identifiers)
        if not doc_verified and catalog_derivative_subjects_conflict(title, doc.get("subject")):
            if isbn:
                mismatched_identifiers += 1
            if pollution_flags is not None and _catalog_item_targets_work(
                title, author, catalog_title, catalog_author, isbn_matched=bool(isbn)
            ):
                pollution_flags.add("catalog_derivative_edition")
            continue
        _record_item_pollution_flags(
            pollution_flags,
            requested_title=title,
            requested_author=author,
            catalog_title=catalog_title,
            catalog_author=catalog_author,
            isbn_matched=bool(isbn),
        )
        projected_identifiers = _isbn_provenance_values(target_isbn, raw_identifiers)
        isbn13, isbn10 = _first_isbn(projected_identifiers)
        cover = ""
        if str(doc.get("cover_i") or "").isdigit():
            cover = f"https://covers.openlibrary.org/b/id/{int(doc['cover_i'])}-L.jpg"
        synopsis = _clean_metadata_text(doc.get("description"), 4000)
        opening_sentence = _clean_metadata_text(doc.get("first_sentence"), 1500)
        description = synopsis or opening_sentence
        description_kind = "synopsis" if synopsis else "opening_sentence" if opening_sentence else ""
        _parsed_release_date, release_date_kind, release_date_source_field = _openlibrary_publication_date(doc)
        release_date = _text(doc.get(release_date_source_field), 32) if release_date_kind else ""
        provider_id = str(doc.get("key") or "")
        canonical_work_id = book_openlibrary_work_id({"openlibrary_work_id": provider_id})
        work_id = (
            ""
            if _OPEN_LIBRARY_EDITION.search(provider_id)
            else (canonical_work_id or (provider_id if provider_id.startswith("/works/") else ""))
        )
        genres = _catalog_genres(doc.get("subject"), limit=METADATA_GENRE_LIMIT)
        series_tags = extract_series_subjects(doc.get("subject"))
        subject_ddc, subject_lcc = extract_classification_subjects(doc.get("subject"))
        doc_ddc = extract_openlibrary_ddc(doc.get("ddc")) or normalize_ddc(subject_ddc)
        doc_lcc = extract_openlibrary_lcc(doc.get("lcc")) or normalize_lcc(subject_lcc)
        page_count = parse_page_count(doc.get("number_of_pages_median"))
        source_payload: dict[str, Any] = {
            "key": provider_id,
            "title": _clean_metadata_text(doc.get("title"), 500),
            "authors": [_clean_metadata_text(value, 300) for value in authors if value],
            "description": synopsis,
            "opening_sentence": opening_sentence,
            "genres": genres,
            "identifiers": projected_identifiers,
            "publication_date": _clean_metadata_text(doc.get(release_date_source_field), 40) if release_date else "",
            "publication_date_source_field": release_date_source_field if release_date else "",
            "cover_id": str(doc.get("cover_i") or "")[:40],
        }
        if series_tags:
            source_payload["series_tags"] = series_tags
        if doc_ddc:
            source_payload["ddc"] = doc_ddc
        if doc_lcc:
            source_payload["lcc"] = doc_lcc
        if page_count is not None:
            source_payload["page_count"] = page_count
        match = _provider_match(
            provider="openlibrary",
            provider_id=provider_id,
            work_id=work_id,
            title=title,
            author=author,
            catalog_title=str(doc.get("title") or ""),
            catalog_author=catalog_author,
            isbn13=isbn13,
            isbn10=isbn10,
            description=description,
            description_kind=description_kind,
            description_source_field="description" if synopsis else "first_sentence" if opening_sentence else "",
            opening_sentence=opening_sentence,
            release_date=release_date or "",
            release_date_kind=release_date_kind or "",
            release_date_source_field=release_date_source_field if release_date else "",
            cover_url=safe_cover_url(cover),
            genres=genres,
            series_tags=series_tags,
            ddc=doc_ddc,
            lcc=doc_lcc,
            page_count=page_count,
            rating_average=doc.get("ratings_average"),
            rating_count=doc.get("ratings_count"),
            source_payload=source_payload,
            identifier_evidence=doc_evidence,
            identifier_verified=doc_verified,
        )
        match["_page_identifiers"] = projected_identifiers
        match["openlibrary_work_id"] = canonical_work_id
        candidates.append(match)
    return _select_best_provider_match(
        candidates,
        fetch_trace,
        isbn=isbn,
        mismatched_identifiers=mismatched_identifiers,
    )


async def _google_books_match(
    title: str,
    author: str,
    client: httpx.AsyncClient,
    *,
    isbn: str = "",
    expected_isbn: str = "",
    trace: list[dict[str, Any]] | None = None,
    google_books_api_key: str = "",
    pollution_flags: set[str] | None = None,
) -> dict[str, Any] | None:
    if not google_books_api_key:
        return None

    def _paused_trace(status: str | None = None) -> dict[str, Any]:
        return {
            "provider": "google_books",
            "fetched_at": _utc_now(),
            "query_kind": "isbn" if isbn else "title_author",
            "status": status
            or google_books_access.pause_status(google_books_api_key)
            or google_books_access.PAUSED_STATUS,
        }

    active_pause = google_books_access.pause_status(google_books_api_key)
    if active_pause:
        if trace is not None:
            trace.append(_paused_trace(active_pause))
        return None
    query_title = _title_for_catalog_query(title) or title
    params = {
        "q": f"isbn:{isbn}" if isbn else f"intitle:{query_title[:300]} inauthor:{author[:200]}",
        "maxResults": CATALOG_LIMIT,
        # Do not include the request URL in fetch traces or exception text.
        "key": google_books_api_key,
    }
    quota_refused = False

    async def _request(active_client, url, *, params):
        nonlocal quota_refused
        response = await stream_response_async(
            active_client,
            "GET",
            url,
            params=params,
            max_bytes=settings.source_max_bytes,
            allowed_content_types=JSON_CONTENT_TYPES,
            allow_missing_content_type=True,
            raise_for_status=False,
            content_type_error="Google Books returned an unsupported content type",
            size_error="Google Books response is too large",
        )
        quota_refused = google_books_access.note_quota_response(google_books_api_key, response)
        return response

    fetched = await _fetch_catalog_json(
        client,
        GOOGLE_BOOKS_SEARCH,
        provider="google_books",
        query_kind="isbn" if isbn else "title_author",
        params=params,
        trace=trace,
        request=_request,
    )
    if quota_refused:
        if trace is not None:
            trace[-1] = _paused_trace()
        return None
    if fetched is None:
        return None
    payload, fetch_trace = fetched
    target_isbn = isbn or expected_isbn
    candidates: list[dict[str, Any]] = []
    mismatched_identifiers = 0
    for item in payload.get("items", []) if isinstance(payload, dict) else []:
        if not isinstance(item, dict):
            continue
        info = item.get("volumeInfo") or {}
        if not isinstance(info, dict):
            continue
        authors = info.get("authors") or []
        if isinstance(authors, str):
            authors = [authors]
        catalog_author = ", ".join(str(value) for value in authors if value)
        catalog_title = str(info.get("title") or "")
        raw_identifiers = info.get("industryIdentifiers", [])
        if not isinstance(raw_identifiers, list):
            raw_identifiers = []
        identifiers = [
            value.get("identifier") for value in raw_identifiers
            if isinstance(value, dict) and value.get("type") in {"ISBN_10", "ISBN_13"}
        ]
        if isbn and not _query_isbn_matches(isbn, identifiers):
            mismatched_identifiers += 1
            continue
        if not catalog_language_allowed(title, info.get("language")):
            if isbn:
                mismatched_identifiers += 1
            if pollution_flags is not None and _catalog_item_targets_work(
                title, author, catalog_title, catalog_author, isbn_matched=bool(isbn)
            ):
                pollution_flags.add("catalog_foreign_language")
            continue
        doc_evidence, doc_verified = _isbn_identifier_evidence(target_isbn, identifiers)
        if not doc_verified and catalog_derivative_subjects_conflict(title, info.get("categories")):
            if isbn:
                mismatched_identifiers += 1
            if pollution_flags is not None and _catalog_item_targets_work(
                title, author, catalog_title, catalog_author, isbn_matched=bool(isbn)
            ):
                pollution_flags.add("catalog_derivative_edition")
            continue
        _record_item_pollution_flags(
            pollution_flags,
            requested_title=title,
            requested_author=author,
            catalog_title=catalog_title,
            catalog_author=catalog_author,
            isbn_matched=bool(isbn),
        )
        projected_identifiers = _isbn_provenance_values(target_isbn, identifiers)
        isbn13, isbn10 = _first_isbn(projected_identifiers)
        image_links = info.get("imageLinks") or {}
        image = ""
        if isinstance(image_links, dict):
            for key in ("extraLarge", "large", "medium", "thumbnail", "smallThumbnail"):
                if image_links.get(key):
                    image = safe_cover_url(str(image_links[key]).replace("http://", "https://"))
                    if image:
                        break
        description = _clean_metadata_text(info.get("description"), 4000)
        provider_id = str(item.get("id") or "")
        genres = _catalog_genres(info.get("categories"), limit=METADATA_GENRE_LIMIT)
        raw_release_date = _text(info.get("publishedDate"), 32)
        _parsed_release_date, release_date_kind = _publication_date(raw_release_date)
        release_date = raw_release_date if release_date_kind else ""
        page_count = parse_page_count(info.get("pageCount"))
        preview_url = google_books_preview_url(item)
        source_payload: dict[str, Any] = {
            "id": provider_id,
            "title": _clean_metadata_text(info.get("title"), 500),
            "authors": [_clean_metadata_text(value, 300) for value in authors if value],
            "description": description,
            "genres": genres,
            "identifiers": projected_identifiers,
            "publication_date": _clean_metadata_text(info.get("publishedDate"), 40),
            "publication_date_source_field": "publishedDate" if release_date else "",
            "cover_url": image,
        }
        if page_count is not None:
            source_payload["page_count"] = page_count
        if preview_url:
            source_payload["preview_url"] = preview_url
        match = _provider_match(
            provider="google_books",
            provider_id=provider_id,
            work_id="",
            title=title,
            author=author,
            catalog_title=str(info.get("title") or ""),
            catalog_author=", ".join(str(value) for value in authors if value),
            isbn13=isbn13,
            isbn10=isbn10,
            description=description,
            description_kind="synopsis" if description else "",
            description_source_field="description" if description else "",
            preview_url=preview_url,
            release_date=release_date,
            release_date_kind=release_date_kind or "",
            release_date_source_field="publishedDate" if release_date else "",
            cover_url=image,
            genres=genres,
            page_count=page_count,
            rating_average=info.get("averageRating"),
            rating_count=info.get("ratingsCount"),
            source_payload=source_payload,
            identifier_evidence=doc_evidence,
            identifier_verified=doc_verified,
        )
        match["openlibrary_work_id"] = ""
        match["_page_identifiers"] = identifiers
        candidates.append(match)
    best = _select_best_provider_match(
        candidates,
        fetch_trace,
        isbn=isbn,
        mismatched_identifiers=mismatched_identifiers,
    )
    if best is not None:
        best["_page_candidates"] = _page_candidates(
            candidate for candidate in candidates if _is_accepted_match(candidate)
        )
    return best


async def _apple_books_match(
    title: str,
    author: str,
    client: httpx.AsyncClient,
    *,
    isbn: str = "",
    media: str = "ebook",
    trace: list[dict[str, Any]] | None = None,
    pollution_flags: set[str] | None = None,
) -> dict[str, Any] | None:
    if isbn:
        return None
    query_title = _title_for_catalog_query(title) or title
    term = " ".join(part for part in (query_title[:200], author[:150]) if part).strip()
    if not term:
        return None
    fetched = await _fetch_catalog_json(
        client,
        APPLE_BOOKS_SEARCH,
        provider="apple_books",
        query_kind=f"title_author_{media}",
        params={"media": media, "term": term, "limit": 5, "country": "us"},
        trace=trace,
        rate_limit_statuses={403, 429},
    )
    if fetched is None:
        return None
    payload, fetch_trace = fetched
    candidates: list[dict[str, Any]] = []
    for item in payload.get("results", []) if isinstance(payload, dict) else []:
        if not isinstance(item, dict):
            continue
        raw_provider_id = item.get("trackId")
        if raw_provider_id is None or not str(raw_provider_id).strip():
            raw_provider_id = item.get("collectionId")
        provider_id = str(raw_provider_id or "").strip()
        catalog_title = str(item.get("trackName") or item.get("collectionName") or "").strip()
        catalog_author = str(item.get("artistName") or "").strip()
        if not provider_id or not catalog_title:
            continue
        if not catalog_language_allowed(title, item.get("language") or item.get("languageCodesISO2A")):
            if pollution_flags is not None and _catalog_item_targets_work(
                title, author, catalog_title, catalog_author
            ):
                pollution_flags.add("catalog_foreign_language")
            continue
        if catalog_derivative_subjects_conflict(title, item.get("genres")):
            if pollution_flags is not None and _catalog_item_targets_work(
                title, author, catalog_title, catalog_author
            ):
                pollution_flags.add("catalog_derivative_edition")
            continue
        _record_item_pollution_flags(
            pollution_flags,
            requested_title=title,
            requested_author=author,
            catalog_title=catalog_title,
            catalog_author=catalog_author,
        )
        description = _clean_metadata_text(item.get("description"))
        description_kind = "synopsis" if description else ""
        release_date, release_date_kind = _publication_date(item.get("releaseDate"))
        raw_cover = str(item.get("artworkUrl100") or "").replace("100x100bb", "600x600bb")
        cover = safe_cover_url(raw_cover)
        raw_genres = item.get("genres")
        if isinstance(raw_genres, str):
            raw_genres = [raw_genres]
        elif isinstance(raw_genres, (list, tuple)):
            raw_genres = list(raw_genres)
        else:
            raw_genres = []
        filtered_genres = [
            g for g in raw_genres if str(g).strip().casefold() not in {"books", "audiobooks"}
        ]
        if not filtered_genres and item.get("primaryGenreName"):
            filtered_genres = [
                g
                for g in [item.get("primaryGenreName")]
                if str(g).strip().casefold() not in {"books", "audiobooks"}
            ]
        genres = _catalog_genres(
            filtered_genres,
            limit=METADATA_GENRE_LIMIT,
        )
        source_payload = {
            "trackId": item.get("trackId") if item.get("trackId") is not None else item.get("collectionId"),
            "trackName": _clean_metadata_text(catalog_title, 500),
            "artistName": _clean_metadata_text(catalog_author, 300),
            "description": description,
            "genres": genres,
            "releaseDate": _clean_metadata_text(item.get("releaseDate"), 40),
            "artworkUrl100": raw_cover,
            "media": media,
        }
        if item.get("collectionId") is not None and item.get("trackId") is None:
            source_payload["collectionId"] = item.get("collectionId")
        if item.get("collectionName") and not item.get("trackName"):
            source_payload["collectionName"] = _clean_metadata_text(item.get("collectionName"), 500)
        if item.get("primaryGenreName") and not item.get("genres"):
            source_payload["primaryGenreName"] = _clean_metadata_text(item.get("primaryGenreName"), 80)
        match = _provider_match(
            provider="apple_books",
            provider_id=provider_id,
            work_id=provider_id,
            title=title,
            author=author,
            catalog_title=catalog_title,
            catalog_author=catalog_author,
            description=description,
            description_kind=description_kind,
            description_source_field="description" if description else "",
            release_date=release_date or "",
            release_date_kind=release_date_kind or "",
            release_date_source_field="releaseDate" if release_date else "",
            cover_url=cover,
            genres=genres,
            rating_average=item.get("averageUserRating") if media == "ebook" and item.get("trackId") else None,
            rating_count=item.get("userRatingCount"),
            source_payload=source_payload,
        )
        match["openlibrary_work_id"] = ""
        candidates.append(match)
    return _select_best_provider_match(
        candidates,
        fetch_trace,
        include_identifier_trace=False,
    )


_RATE_LIMIT_PROBE_GATES: OrderedDict[
    int, tuple[set[str], dict[str, asyncio.Lock], set[str]]
] = OrderedDict()


def _rate_limit_probe_state(
    rate_limited_providers: set[str],
) -> tuple[dict[str, asyncio.Lock], set[str]]:
    key = id(rate_limited_providers)
    existing = _RATE_LIMIT_PROBE_GATES.get(key)
    if existing is not None and existing[0] is rate_limited_providers:
        _RATE_LIMIT_PROBE_GATES.move_to_end(key)
        return existing[1], existing[2]
    locks: dict[str, asyncio.Lock] = {}
    probed: set[str] = set()
    _RATE_LIMIT_PROBE_GATES[key] = (rate_limited_providers, locks, probed)
    while len(_RATE_LIMIT_PROBE_GATES) > 64:
        _RATE_LIMIT_PROBE_GATES.popitem(last=False)
    return locks, probed


async def resolve_catalog_match(
    title: str,
    author: str,
    *,
    client: httpx.AsyncClient,
    cache: dict[tuple[str, ...], asyncio.Task[dict[str, Any] | None]],
    isbn13: str = "",
    isbn10: str = "",
    isbn: str = "",
    google_books_api_key: str = "",
    existing_fields_complete: bool = False,
    rate_limited_providers: set[str] | None = None,
    pollution_flags_out: set[str] | None = None,
) -> dict[str, Any] | None:
    """Resolve identity first, then choose metadata independently per field."""

    source_isbn13, source_isbn10 = isbn_parts(isbn13, isbn10, isbn)
    key = (
        canonical_part(title),
        canonical_part(author),
        source_isbn13,
        source_isbn10,
        bool(google_books_api_key),
        bool(existing_fields_complete),
    )
    existing = cache.get(key)
    if existing is not None:
        cached_result = await existing
        if pollution_flags_out is not None:
            pollution_flags_out.update(getattr(existing, "_pollution_flags", ()))
        return cached_result

    def accepted(match: dict[str, Any] | None) -> bool:
        return bool(
            match
            and match.get("quality_score", 0) >= 0.82
            and match.get("title_match", 0) >= 0.82
            and match.get("author_match", 0) >= 0.65
        )

    detected_pollution: set[str] = set()

    async def lookup():
        fetch_trace: list[dict[str, Any]] = []
        matches: list[dict[str, Any]] = []
        query_isbn = source_isbn13 or source_isbn10

        def _record_rate_limits(traces: list[dict[str, Any]] | None = None):
            if rate_limited_providers is None:
                return
            for trace in traces if traces is not None else fetch_trace:
                if trace.get("status") == "rate_limited" and trace.get("provider"):
                    rate_limited_providers.add(str(trace["provider"]))

        async def _call_provider(
            lookup_provider,
            *,
            isbn_arg: str = "",
            author_override: str | None = None,
        ):
            provider_name = "openlibrary" if lookup_provider is _open_library_match else "google_books"

            def _skipped_trace() -> list[dict[str, Any]]:
                return [
                    {
                        "provider": provider_name,
                        "fetched_at": _utc_now(),
                        "query_kind": "isbn" if isbn_arg else "title_author",
                        "status": "rate_limited",
                        "http_status": 429,
                        "skipped": True,
                    }
                ]

            if rate_limited_providers is not None and provider_name in rate_limited_providers:
                return None, _skipped_trace()

            async def _run_provider():
                kwargs: dict[str, Any] = (
                    {"google_books_api_key": google_books_api_key}
                    if lookup_provider is _google_books_match
                    else {}
                )
                if query_isbn and not isbn_arg:
                    kwargs["expected_isbn"] = query_isbn
                provider_traces: list[dict[str, Any]] = []
                result = await lookup_provider(
                    title,
                    author if author_override is None else author_override,
                    client,
                    isbn=isbn_arg,
                    trace=provider_traces,
                    pollution_flags=detected_pollution,
                    **kwargs,
                )
                _record_rate_limits(provider_traces)
                return result, provider_traces

            if rate_limited_providers is not None:
                probe_locks, probed_providers = _rate_limit_probe_state(rate_limited_providers)
                if provider_name not in probed_providers:
                    probe_lock = probe_locks.setdefault(provider_name, asyncio.Lock())
                    async with probe_lock:
                        if provider_name in rate_limited_providers:
                            return None, _skipped_trace()
                        if provider_name not in probed_providers:
                            result, provider_traces = await _run_provider()
                            probed_providers.add(provider_name)
                            return result, provider_traces
                if provider_name in rate_limited_providers:
                    return None, _skipped_trace()
            return await _run_provider()

        if query_isbn:
            # Query both providers concurrently so a strong identity record with
            # sparse fields does not hide useful verified metadata from the
            # other and Open Library's 1 req/s lock never stalls Google Books.
            stage1_results = await asyncio.gather(
                _call_provider(_open_library_match, isbn_arg=query_isbn),
                _call_provider(_google_books_match, isbn_arg=query_isbn),
            )
            for match, provider_traces in stage1_results:
                fetch_trace.extend(provider_traces)
                if match:
                    matches.append(match)

        effective_author = author
        if _is_unknown_or_missing_author(author):
            resolved_stage1 = next(
                (
                    value
                    for value in matches
                    if accepted(value)
                    and value.get("identifier_verified")
                    and not _is_unknown_or_missing_author(value.get("catalog_author"))
                ),
                None,
            )
            if resolved_stage1 is not None:
                effective_author = str(resolved_stage1.get("catalog_author") or "")

        def has_full_field_coverage(values: list[dict[str, Any]]) -> bool:
            return (
                any(value.get("description_kind") == "synopsis" for value in values)
                and any(value.get("genres") for value in values)
                and any(value.get("cover_url") for value in values)
                and any(value.get("release_date") for value in values)
            )

        accepted_stage1 = [value for value in matches if accepted(value)]
        run_full_stage2 = (
            not query_isbn
            or not accepted_stage1
            or (
                not has_full_field_coverage(accepted_stage1)
                and not existing_fields_complete
            )
        )
        google_only_stage1 = bool(
            query_isbn
            and accepted_stage1
            and all(value.get("provider") == "google_books" for value in accepted_stage1)
        )
        if not _is_unknown_or_missing_author(effective_author) and (
            run_full_stage2 or google_only_stage1
        ):
            unavailable_providers = {
                str(trace.get("provider") or "")
                for trace in fetch_trace
                if trace.get("query_kind") == "isbn"
                and trace.get("status") in _CATALOG_PROVIDER_FAILURE_STATUSES
            }
            candidate_stage2_providers = (
                (_open_library_match, _google_books_match)
                if run_full_stage2
                else (_open_library_match,)
            )
            stage2_providers = [
                lookup_provider
                for lookup_provider in candidate_stage2_providers
                if not (
                    query_isbn
                    and ("openlibrary" if lookup_provider is _open_library_match else "google_books")
                    in unavailable_providers
                )
            ]
            if stage2_providers:
                stage2_results = await asyncio.gather(
                    *(
                        _call_provider(lookup_provider, author_override=effective_author)
                        for lookup_provider in stage2_providers
                    )
                )
                for match, provider_traces in stage2_results:
                    fetch_trace.extend(provider_traces)
                    if match:
                        matches.append(match)

        primary_unavailable = any(
            trace.get("provider") in {"openlibrary", "google_books"}
            and trace.get("status") in _CATALOG_PROVIDER_FAILURE_STATUSES
            for trace in fetch_trace
        )
        if (
            not _is_unknown_or_missing_author(effective_author)
            and not any(accepted(value) for value in matches)
        ):
            async def _run_apple_fallback() -> None:
                apple_match = await _apple_books_match(
                    title,
                    effective_author,
                    client,
                    media="ebook",
                    trace=fetch_trace,
                    pollution_flags=detected_pollution,
                )
                _record_rate_limits()
                if apple_match:
                    matches.append(apple_match)
                apple_rate_limited = any(
                    trace.get("provider") == "apple_books" and trace.get("status") == "rate_limited"
                    for trace in fetch_trace
                )
                if (
                    not accepted(apple_match)
                    and not apple_rate_limited
                    and (rate_limited_providers is None or "apple_books" not in rate_limited_providers)
                ):
                    audio_match = await _apple_books_match(
                        title,
                        effective_author,
                        client,
                        media="audiobook",
                        trace=fetch_trace,
                        pollution_flags=detected_pollution,
                    )
                    _record_rate_limits()
                    if audio_match:
                        matches.append(audio_match)

            def _append_skipped_apple_trace() -> None:
                fetch_trace.append(
                    {
                        "provider": "apple_books",
                        "fetched_at": _utc_now(),
                        "query_kind": "title_author_ebook",
                        "status": "rate_limited",
                        "http_status": 429,
                        "skipped": True,
                    }
                )

            if rate_limited_providers is not None and "apple_books" in rate_limited_providers:
                _append_skipped_apple_trace()
            elif rate_limited_providers is not None:
                probe_locks, probed_providers = _rate_limit_probe_state(rate_limited_providers)
                ran_under_probe = False
                if "apple_books" not in probed_providers:
                    apple_lock = probe_locks.setdefault("apple_books", asyncio.Lock())
                    async with apple_lock:
                        if "apple_books" in rate_limited_providers:
                            _append_skipped_apple_trace()
                            ran_under_probe = True
                        elif "apple_books" not in probed_providers:
                            await _run_apple_fallback()
                            probed_providers.add("apple_books")
                            ran_under_probe = True
                if not ran_under_probe:
                    if "apple_books" in rate_limited_providers:
                        _append_skipped_apple_trace()
                    else:
                        await _run_apple_fallback()
            else:
                await _run_apple_fallback()

        provider_unavailable = any(
            trace.get("status") in _CATALOG_PROVIDER_FAILURE_STATUSES
            for trace in fetch_trace
        )
        provider_rate_limited = any(
            trace.get("status") == "rate_limited" for trace in fetch_trace
        )

        if not matches:
            # Keep the trace for a paused Google key: that lookup is incomplete.
            if provider_unavailable or _google_books_was_paused(
                {"metadata_provenance": {"fetch_trace": fetch_trace}}
            ):
                return {
                    "provider_lookup_unavailable": provider_unavailable,
                    "provider_rate_limited": provider_rate_limited,
                    "quality_score": 0.0,
                    "title_match": 0.0,
                    "author_match": 0.0,
                    "metadata_provenance": {
                        "fetched_at": _utc_now(),
                        "normalization_version": METADATA_NORMALIZATION_VERSION,
                        "fields": {},
                        "fetch_trace": fetch_trace,
                        "source_payloads": [],
                    },
                }
            return None

        # De-duplicate an ISBN and a text result for the same provider record,
        # retaining whichever parsed record supplies more useful fields while
        # preserving exact identifier verification for that record.
        by_record: dict[tuple[str, str], dict[str, Any]] = {}
        for match in matches:
            record_key = (str(match.get("provider") or ""), str(match.get("provider_id") or ""))
            prior = by_record.get(record_key)
            rank = (
                accepted(match),
                match.get("identifier_evidence") != "mismatch",
                match.get("description_kind") == "synopsis",
                len(str(match.get("description") or "")),
                len(match.get("genres") or []),
                bool(match.get("cover_url")),
                bool(match.get("release_date")),
                bool(match.get("identifier_verified")),
            )
            prior_rank = (
                accepted(prior),
                prior.get("identifier_evidence") != "mismatch",
                prior.get("description_kind") == "synopsis",
                len(str(prior.get("description") or "")),
                len(prior.get("genres") or []),
                bool(prior.get("cover_url")),
                bool(prior.get("release_date")),
                bool(prior.get("identifier_verified")),
            ) if prior else None
            if prior is None or rank > prior_rank:
                chosen = dict(match)
                other = prior
            else:
                chosen = dict(prior)
                other = match
            if other and accepted(other) and other.get("_page_candidates"):
                # The same provider record can turn up in both the ISBN
                # and title searches. Check agreement across both calls.
                chosen["_page_candidates"] = [
                    *chosen.get("_page_candidates", []), *other["_page_candidates"],
                ]
            if other and not parse_catalog_rating(chosen.get("rating_average"), chosen.get("rating_count")):
                # Both copies must independently satisfy the strict binding.
                with_rating = {
                    **chosen,
                    "rating_average": other.get("rating_average"),
                    "rating_count": other.get("rating_count"),
                }
                if rating_snapshot(title, effective_author, other) and rating_snapshot(
                    title, effective_author, with_rating
                ):
                    chosen["rating_average"] = other["rating_average"]
                    chosen["rating_count"] = other["rating_count"]
            if other and other.get("identifier_verified") and not chosen.get("identifier_verified"):
                chosen["identifier_verified"] = True
                chosen["identifier_evidence"] = "matched"
            if other and other.get("isbn_verified") and not chosen.get("isbn_verified"):
                chosen["isbn13"], chosen["isbn10"] = isbn_parts(
                    other.get("isbn13", ""),
                    other.get("isbn10", ""),
                    chosen.get("isbn13", ""),
                    chosen.get("isbn10", ""),
                )
                chosen["isbn_verified"] = True
            by_record[record_key] = chosen
        records = list(by_record.values())
        verified_records = [record for record in records if accepted(record)]
        metadata_records = verified_records or []
        if not metadata_records:
            identity_record = dict(max(records, key=lambda record: record["quality_score"]))
            identity_record.pop("_page_candidates", None)
            identity_record.pop("_page_identifiers", None)
            identity_record["work_id"] = ""
            identity_record["openlibrary_work_id"] = ""
            identity_record["isbn_verified"] = False
            identity_record["metadata_provenance"] = {
                "fetched_at": _utc_now(),
                "normalization_version": METADATA_NORMALIZATION_VERSION,
                "fields": {},
                "fetch_trace": fetch_trace,
                "source_payloads": [],
            }
            identity_record["provider_lookup_unavailable"] = provider_unavailable
            identity_record["provider_rate_limited"] = provider_rate_limited
            if detected_pollution:
                identity_record["pollution_flags"] = sorted(detected_pollution)
            return identity_record

        identity_record = max(
            verified_records,
            key=lambda record: (
                accepted(record),
                bool(record.get("identifier_verified")),
                record.get("identifier_evidence") != "mismatch",
                record.get("quality_score", 0),
                bool(record.get("isbn_verified")),
            ),
        )
        has_isbn_verified = bool(
            query_isbn
            and any(
                record.get("identifier_verified") or record.get("isbn_verified")
                for record in metadata_records
            )
        )
        has_openlibrary_isbn_verified = bool(
            query_isbn
            and any(
                record.get("provider") == "openlibrary"
                and (record.get("identifier_verified") or record.get("isbn_verified"))
                for record in metadata_records
            )
        )
        openlibrary_records = [
            record
            for record in verified_records
            if record.get("provider") == "openlibrary"
            and not (has_openlibrary_isbn_verified and record.get("identifier_evidence") == "mismatch")
            and book_openlibrary_work_id(
                {
                    "openlibrary_work_id": record.get("openlibrary_work_id")
                    or record.get("work_id")
                    or record.get("provider_id")
                }
            )
        ]
        best_openlibrary_record = max(
            openlibrary_records,
            key=lambda record: (
                bool(record.get("isbn_verified") or record.get("identifier_verified")),
                record.get("identifier_evidence") != "mismatch",
                record.get("quality_score", 0),
                record.get("release_date_source_field") in {"first_publish_year", "first_publish_date"},
            ),
            default=None,
        )
        openlibrary_work_id = (
            book_openlibrary_work_id(
                {
                    "openlibrary_work_id": best_openlibrary_record.get("openlibrary_work_id")
                    or best_openlibrary_record.get("work_id")
                    or best_openlibrary_record.get("provider_id")
                }
            )
            if best_openlibrary_record
            else ""
        )
        verified_isbn_record = max(
            (
                record
                for record in verified_records
                if record.get("isbn_verified") or record.get("identifier_verified")
            ),
            key=lambda record: (
                bool(record.get("isbn_verified")),
                record.get("quality_score", 0),
            ),
            default=None,
        )
        if verified_isbn_record is not None:
            resolved_isbn13, resolved_isbn10 = isbn_parts(
                source_isbn13,
                source_isbn10,
                verified_isbn_record.get("isbn13", ""),
                verified_isbn_record.get("isbn10", ""),
            )
            isbn_verified = True
            identifier_mismatch = False
        else:
            resolved_isbn13, resolved_isbn10 = isbn_parts(
                identity_record.get("isbn13", ""),
                identity_record.get("isbn10", ""),
            )
            isbn_verified = False
            stage1_contradicted = any(
                not accepted(record)
                and (record.get("isbn_verified") or record.get("identifier_verified"))
                for record in records
            ) or any(
                trace.get("query_kind") == "isbn"
                and (
                    trace.get("status") == "matched"
                    or trace.get("identifier_evidence") == "mismatch"
                    or int(trace.get("mismatched_identifier_count") or 0) > 0
                )
                for trace in fetch_trace
            )
            identifier_mismatch = bool(
                query_isbn
                and stage1_contradicted
            )
        description_records = [record for record in metadata_records if record.get("description")]
        description_record = max(
            description_records,
            key=lambda record: (
                record.get("description_kind") == "synopsis",
                bool(record.get("identifier_verified")),
                record.get("identifier_evidence") != "mismatch",
                record.get("quality_score", 0),
                len(str(record.get("description") or "")),
            ),
            default=None,
        )
        description = str(description_record.get("description") or "") if description_record else ""
        eligible_genre_records = sorted(
            (
                record
                for record in metadata_records
                if not (has_isbn_verified and record.get("identifier_evidence") == "mismatch")
            ),
            key=lambda record: (
                not bool(record.get("identifier_verified")),
                -float(record.get("quality_score", 0) or 0.0),
            ),
        )
        genres: list[str] = []
        genre_sources: list[dict[str, str]] = []
        series_tags: list[str] = []
        for record in eligible_genre_records:
            before = len(genres)
            genres = _catalog_genres(genres + list(record.get("genres") or []), limit=METADATA_GENRE_LIMIT)
            provider = str(record.get("provider") or "")
            record_series_tags = (
                [
                    str(tag).strip()
                    for tag in (record.get("series_tags") or [])
                    if str(tag).strip()
                ]
                if provider == "openlibrary"
                else []
            )
            for tag in record_series_tags:
                if tag not in series_tags:
                    series_tags.append(tag)
            if len(genres) > before or record_series_tags:
                genre_sources.append({
                    "provider": provider,
                    "provider_id": str(record.get("provider_id") or ""),
                    "kind": "subjects",
                    "source_field": "subject" if provider == "openlibrary" else "categories",
                    "normalization_version": METADATA_NORMALIZATION_VERSION,
                })
        cover_record = next(
            (
                record
                for record in sorted(
                    metadata_records,
                    key=lambda record: (
                        not bool(record.get("identifier_verified")),
                        record.get("identifier_evidence") == "mismatch",
                        -float(record.get("quality_score", 0) or 0.0),
                    ),
                )
                if record.get("cover_url")
            ),
            None,
        )
        # Intentional precedence reversal over pure precision ranking: bounded
        # Open Library work dates (first_publish_date / first_publish_year,
        # storing year-only dates as YYYY-01-01 with date_kind="year") rank
        # ahead of day-precision edition dates (Google publishedDate, Apple
        # releaseDate), with day > month > year tie-breaking within each tier.
        # On undated candidates, this populates original work provenance for
        # attach_publication_years -> ranking.py era fitting and feeds original
        # era keys via release_date in interaction_personalization._book_features,
        # while _store_result leaves existing source dates untouched.
        date_rank = {"day": 3, "month": 2, "year": 1}
        eligible_date_records = (
            record
            for record in metadata_records
            if record.get("release_date")
            and (
                not (has_isbn_verified and record.get("identifier_evidence") == "mismatch")
                or (
                    record is best_openlibrary_record
                    and record.get("release_date_source_field")
                    in {"first_publish_date", "first_publish_year"}
                )
            )
        )
        date_record = max(
            eligible_date_records,
            key=lambda record: (
                record.get("provider") == "openlibrary"
                and record.get("release_date_source_field") in {"first_publish_date", "first_publish_year"},
                date_rank.get(
                    record.get("release_date_kind") or _publication_date_kind(record.get("release_date")), 0
                ),
                bool(record.get("identifier_verified")),
                float(record.get("quality_score", 0) or 0.0),
                len(str(record.get("release_date") or "")),
            ),
            default=None,
        )

        resolved_page_count, page_info = _catalog_page_count(metadata_records, source_isbn13)
        ddc_record = next(
            (
                record
                for record in eligible_genre_records
                if normalize_ddc(record.get("ddc")) is not None
            ),
            None,
        )
        lcc_record = next(
            (
                record
                for record in eligible_genre_records
                if normalize_lcc(record.get("lcc")) is not None
            ),
            None,
        )
        resolved_ddc = normalize_ddc(ddc_record.get("ddc")) if ddc_record else None
        resolved_lcc = normalize_lcc(lcc_record.get("lcc")) if lcc_record else None
        opening_candidates = (
            [description_record, *(record for record in metadata_records if record is not description_record)]
            if description_record
            else list(metadata_records)
        )
        resolved_opening_sentence = next(
            (
                cleaned
                for record in opening_candidates
                if (
                    cleaned := _clean_metadata_text(
                        record.get("opening_sentence") or record.get("description_opening_sentence"),
                        1500,
                    )
                )
            ),
            "",
        )
        resolved_preview_url = next(
            (
                validated
                for record in metadata_records
                if (validated := validate_preview_url(record.get("preview_url")))
            ),
            "",
        )

        result = dict(identity_record)
        result.pop("_page_candidates", None)
        result.pop("_page_identifiers", None)
        if primary_unavailable and result.get("provider") == "apple_books":
            result["primary_provider_unavailable"] = True
        result.update({
            "openlibrary_work_id": openlibrary_work_id,
            "isbn13": resolved_isbn13,
            "isbn10": resolved_isbn10,
            "isbn_verified": isbn_verified,
            "identifier_mismatch": identifier_mismatch,
            "page_count": resolved_page_count,
            "ddc": resolved_ddc,
            "lcc": resolved_lcc,
            "description": description,
            "description_kind": description_record.get("description_kind", "") if description_record else "",
            "description_source_field": description_record.get("description_source_field", "") if description_record else "",
            "description_opening_sentence": (
                description_record.get("description_opening_sentence", "")
                if description_record
                else resolved_opening_sentence
            ),
            "opening_sentence": resolved_opening_sentence,
            "preview_url": resolved_preview_url,
            "description_provider": description_record.get("provider", "") if description_record else "",
            "description_provider_id": description_record.get("provider_id", "") if description_record else "",
            "description_content_quality_heuristic": description_record.get("description_content_quality_heuristic", 0.0) if description_record else 0.0,
            "description_candidate": {
                "provider": description_record.get("provider", ""),
                "provider_id": description_record.get("provider_id", ""),
                "text": description,
                "kind": description_record.get("description_kind", ""),
                "source_field": description_record.get("description_source_field", ""),
                "opening_sentence": description_record.get("description_opening_sentence", "") or resolved_opening_sentence,
                "content_quality_heuristic": description_record.get("description_content_quality_heuristic", 0.0),
                "content_quality_note": "Heuristic from field type and normalized character length; not a calibrated probability.",
            } if description_record else {},
            "genres": genres,
            "series_tags": series_tags,
            "genres_provider": genre_sources[0]["provider"] if genre_sources else "",
            "genres_provider_id": genre_sources[0]["provider_id"] if genre_sources else "",
            "cover_url": cover_record.get("cover_url", "") if cover_record else "",
            "cover_provider": cover_record.get("provider", "") if cover_record else "",
            "cover_provider_id": cover_record.get("provider_id", "") if cover_record else "",
            "release_date": date_record.get("release_date", "") if date_record else "",
            "release_date_kind": date_record.get("release_date_kind", "") if date_record else "",
            "release_date_source_field": date_record.get("release_date_source_field", "") if date_record else "",
            "release_date_provider": date_record.get("provider", "") if date_record else "",
            "release_date_provider_id": date_record.get("provider_id", "") if date_record else "",
            "metadata_provider": (
                description_record.get("provider", "") if description_record
                else genre_sources[0]["provider"] if genre_sources
                else cover_record.get("provider", "") if cover_record
                else date_record.get("provider", "") if date_record
                else ""
            ),
            "metadata_provider_id": (
                description_record.get("provider_id", "") if description_record
                else genre_sources[0]["provider_id"] if genre_sources
                else cover_record.get("provider_id", "") if cover_record
                else date_record.get("provider_id", "") if date_record
                else ""
            ),
        })
        fields: dict[str, Any] = {}
        if description_record:
            fields["description"] = _field_provenance(
                str(description_record.get("provider") or ""),
                str(description_record.get("provider_id") or ""),
                description,
                kind=str(description_record.get("description_kind") or ""),
                source_field=str(description_record.get("description_source_field") or ""),
            )
            fields["description"]["identity_quality_score"] = description_record.get("quality_score", 0.0)
            fields["description"]["content_quality_heuristic"] = description_record.get("description_content_quality_heuristic", 0.0)
            fields["description"]["content_quality_note"] = "Heuristic from field type and normalized character length; not a calibrated probability."
        if genre_sources:
            fields["genres"] = {
                "provider": genre_sources[0]["provider"],
                "provider_id": genre_sources[0]["provider_id"],
                "sources": genre_sources,
                "kind": "subjects",
                "source_field": genre_sources[0]["source_field"],
                "value_sha256": _field_provenance("", "", genres)["value_sha256"],
                "normalization_version": METADATA_NORMALIZATION_VERSION,
            }
        if cover_record:
            fields["cover_url"] = _field_provenance(
                str(cover_record.get("provider") or ""), str(cover_record.get("provider_id") or ""),
                cover_record.get("cover_url", ""), kind="cover",
                source_field="cover_i" if cover_record.get("provider") == "openlibrary" else "imageLinks",
            )
        if date_record:
            fields["release_date"] = _field_provenance(
                str(date_record.get("provider") or ""), str(date_record.get("provider_id") or ""),
                date_record.get("release_date", ""),
                kind=str(date_record.get("release_date_kind") or "date"),
                source_field=str(date_record.get("release_date_source_field") or ""),
            )
        result["provider_lookup_unavailable"] = provider_unavailable
        result["provider_rate_limited"] = provider_rate_limited
        result["metadata_provenance"] = {
            "fetched_at": _utc_now(),
            "normalization_version": METADATA_NORMALIZATION_VERSION,
            "fields": fields,
            "fetch_trace": fetch_trace,
            "source_payloads": [
                source
                for record in metadata_records
                for source in record.get("metadata_provenance", {}).get("source_payloads", [])
            ],
        }
        _record_page_source(result["metadata_provenance"], resolved_page_count, page_info)
        return result

    task = asyncio.create_task(lookup())
    setattr(task, "_pollution_flags", detected_pollution)
    cache[key] = task
    resolved = await task
    if pollution_flags_out is not None:
        pollution_flags_out.update(detected_pollution)
    return resolved


def _publication_date_kind(value: object) -> str:
    from .covers import _publication_date

    _, kind = _publication_date(value)
    return str(kind or "")


def _candidate_enabled_source_urls(candidate: Mapping[str, Any]) -> tuple[str, ...]:
    preloaded = candidate.get("_enabled_source_urls")
    if isinstance(preloaded, Iterable) and not isinstance(preloaded, (str, bytes)):
        urls = [str(url).strip() for url in preloaded if str(url).strip()]
    else:
        urls = []
        raw_id = candidate.get("id")
        if raw_id is not None:
            try:
                for record in rows(
                    "SELECT cs.source_url FROM candidate_sources cs "
                    "JOIN sources s ON s.id = cs.source_id "
                    "WHERE cs.candidate_id = ? AND s.enabled = 1 AND cs.source_url != '' "
                    f"ORDER BY {_CANDIDATE_SOURCE_PRIORITY_ORDER}",
                    (int(raw_id),),
                ):
                    url = str(record.get("source_url") or "").strip()
                    if url and url not in urls:
                        urls.append(url)
            except sqlite3.OperationalError:
                pass
    if bool(candidate.get("source_enabled", 1)):
        primary = str(candidate.get("source_url") or "").strip()
        if primary and primary not in urls:
            urls.insert(0, primary)
    return tuple(urls)


async def _audit_one(
    candidate: dict[str, Any],
    client: httpx.AsyncClient,
    cache,
    google_books_api_key: str = "",
    rate_limited_providers: set[str] | None = None,
):
    flags = local_flags(candidate)
    enabled_source_urls = _candidate_enabled_source_urls(candidate)
    primary_source_url = str(candidate.get("source_url") or "")
    isbn_urls = list(
        dict.fromkeys(
            url for url in (primary_source_url, *enabled_source_urls) if url
        )
    )
    source_isbn13, source_isbn10 = isbn_parts_from_source(
        [candidate.get("isbn13"), candidate.get("isbn10"), candidate.get("isbn")],
        isbn_urls[0] if isbn_urls else "",
    )
    if not (source_isbn13 or source_isbn10):
        for extra_url in isbn_urls[1:]:
            source_isbn13, source_isbn10 = isbn_parts_from_source((), extra_url)
            if source_isbn13 or source_isbn10:
                break
    source_work_id = book_openlibrary_work_id(candidate)
    if not source_work_id:
        for extra_url in isbn_urls:
            source_work_id = book_openlibrary_work_id({"source_url": extra_url})
            if source_work_id:
                break
    source_identifiers = {
        "isbn13": source_isbn13,
        "isbn10": source_isbn10,
        "isbn_verified": 0,
        "openlibrary_work_id": source_work_id,
    }
    author_defect = "missing_author" in flags or "unknown_author" in flags
    rejection_flags = _LOCAL_REJECTION_FLAGS | {"empty_title_tokens", "invalid_source_url"}
    if source_isbn13 or source_isbn10:
        rejection_flags = rejection_flags - {"missing_author", "unknown_author"}
    if rejection_flags.intersection(flags):
        return {
            "candidate_id": int(candidate["id"]),
            "quality_status": "rejected",
            "quality_score": 0.0,
            "flags": flags,
            **source_identifiers,
        }
    pollution_flags: set[str] = set()
    match = await resolve_catalog_match(
        candidate["title"],
        candidate["author"],
        client=client,
        cache=cache,
        isbn13=source_isbn13,
        isbn10=source_isbn10,
        google_books_api_key=google_books_api_key,
        existing_fields_complete=_candidate_fields_complete(candidate),
        rate_limited_providers=rate_limited_providers,
        pollution_flags_out=pollution_flags,
    )
    if isinstance(match, dict):
        if isinstance(match.get("pollution_flags"), list):
            pollution_flags.update(str(item) for item in match["pollution_flags"] if item)
        if match.get("catalog_title") or match.get("catalog_author"):
            _record_item_pollution_flags(
                pollution_flags,
                requested_title=candidate["title"],
                requested_author=candidate["author"],
                catalog_title=match.get("catalog_title", ""),
                catalog_author=match.get("catalog_author", ""),
            )
        elif (
            float(match.get("title_match", 0) or 0) >= 0.82
            and 0.5 <= float(match.get("author_match", 0) or 0) <= 0.55
        ):
            pollution_flags.add("catalog_homonym_author")

    fetch_trace = (
        match.get("metadata_provenance", {}).get("fetch_trace", [])
        if isinstance(match, Mapping)
        and isinstance(match.get("metadata_provenance"), Mapping)
        else []
    )
    provider_failed_transiently = bool(
        match
        and (
            match.get("provider_lookup_unavailable")
            or any(
                isinstance(trace, Mapping)
                and trace.get("status") in _CATALOG_PROVIDER_FAILURE_STATUSES
                for trace in fetch_trace
            )
        )
    )
    provider_rate_limited = bool(
        match
        and (
            match.get("provider_rate_limited")
            or any(
                isinstance(trace, Mapping) and trace.get("status") == "rate_limited"
                for trace in fetch_trace
            )
        )
    )
    accepted = bool(match and match.get("provider") and _is_accepted_match(match))
    if accepted and match is not None:
        resolved_catalog_author = _text(match.get("catalog_author"), 300)
        resolved_unknown_author = (
            resolved_catalog_author
            if author_defect and not _is_unknown_or_missing_author(resolved_catalog_author)
            else ""
        )
        accepted_flags = [
            flag
            for flag in flags
            if not (resolved_unknown_author and flag in {"missing_author", "unknown_author"})
        ]
        if match.get("provider") == "apple_books" and match.get("primary_provider_unavailable"):
            accepted_flags.append("catalog_primary_unavailable")
        if provider_failed_transiently:
            accepted_flags.append("catalog_provider_unavailable")
            if provider_rate_limited:
                accepted_flags.append("catalog_provider_rate_limited")
        is_mismatch = bool(match.get("identifier_mismatch"))
        if is_mismatch:
            accepted_flags.append("identifier_mismatch")
        match_isbn13 = str(match.get("isbn13") or "")
        match_isbn10 = str(match.get("isbn10") or "")
        if match.get("isbn_verified"):
            final_isbn13 = source_isbn13 or match_isbn13
            final_isbn10 = source_isbn10 or (
                match_isbn10
                if match_isbn10 and (not final_isbn13 or canonical_isbn(match_isbn10) == final_isbn13)
                else ""
            )
            isbn_verified = 1
        elif is_mismatch:
            final_isbn13 = match_isbn13
            final_isbn10 = (
                match_isbn10
                if match_isbn10 and (not final_isbn13 or canonical_isbn(match_isbn10) == final_isbn13)
                else ""
            )
            isbn_verified = 0
        else:
            final_isbn13 = source_isbn13 or match_isbn13
            valid_match_isbn10 = (
                match_isbn10
                if match_isbn10 and (not final_isbn13 or canonical_isbn(match_isbn10) == final_isbn13)
                else ""
            )
            valid_source_isbn10 = (
                source_isbn10
                if source_isbn10 and (not final_isbn13 or canonical_isbn(source_isbn10) == final_isbn13)
                else ""
            )
            final_isbn10 = valid_match_isbn10 or valid_source_isbn10
            isbn_verified = 0
        openlibrary_work_id = str(match.get("openlibrary_work_id") or "") or source_work_id
        return {
            "candidate_id": int(candidate["id"]),
            "quality_status": "accepted",
            "quality_score": match["quality_score"],
            **match,
            **({"resolved_author": resolved_unknown_author} if resolved_unknown_author else {}),
            "flags": sorted(set(accepted_flags)),
            "work_id": str(match.get("work_id") or ""),
            "openlibrary_work_id": openlibrary_work_id,
            "isbn13": final_isbn13,
            "isbn10": final_isbn10,
            "isbn_verified": isbn_verified,
        }

    # A paused Google key is not an outage, but it cannot prove a book unknown:
    # keep what was accepted and never reject on this lookup.
    google_paused = bool(match) and _google_books_was_paused(match)
    if author_defect and not provider_failed_transiently and not google_paused:
        failure_reason = (
            "catalog_match_ambiguous"
            if match and match.get("quality_score", 0)
            else "catalog_unmatched"
        )
        return {
            "candidate_id": int(candidate["id"]),
            "quality_status": "rejected",
            "quality_score": float(match.get("quality_score", 0) or 0) if match else 0.0,
            "flags": sorted(
                set(flags + [failure_reason, *(pollution_flags & _POLLUTION_FLAGS)])
            ),
            **source_identifiers,
        }

    if not match or provider_failed_transiently or google_paused:
        unavailable = provider_failed_transiently
        failure_flags = ["catalog_provider_unavailable"]
        if provider_rate_limited:
            failure_flags.append("catalog_provider_rate_limited")
        existing_status = str(
            candidate.get("_existing_quality_status")
            or candidate.get("_quality_status")
            or candidate.get("quality_status")
            or ""
        )
        existing_version = str(
            candidate.get("_existing_audit_version")
            or candidate.get("_audit_version")
            or candidate.get("audit_version")
            or ""
        )
        existing_provider = str(
            candidate.get("_existing_provider")
            or candidate.get("_provider")
            or candidate.get("provider")
            or ""
        ).strip()
        existing_audited_at = str(
            candidate.get("_existing_audited_at")
            or candidate.get("audited_at")
            or ""
        ).strip()
        if (
            (unavailable or google_paused)
            and existing_status == "accepted"
            and existing_version != "legacy-pending-audit-v1"
            and (
                existing_provider
                or existing_audited_at
                or existing_version == "builtin-curated-v1"
            )
        ):
            raw_existing_flags = candidate.get("_existing_flags_json")
            if raw_existing_flags is None:
                raw_existing_flags = candidate.get("_flags_json")
            if raw_existing_flags is None:
                raw_existing_flags = candidate.get("flags_json")
            if raw_existing_flags is None:
                raw_existing_flags = candidate.get("flags")
            existing_flags: list[str] = []
            if isinstance(raw_existing_flags, str):
                try:
                    parsed_flags = json.loads(raw_existing_flags)
                    if isinstance(parsed_flags, list):
                        existing_flags = [str(item) for item in parsed_flags if item]
                except (TypeError, ValueError, json.JSONDecodeError):
                    existing_flags = []
            elif isinstance(raw_existing_flags, list):
                existing_flags = [str(item) for item in raw_existing_flags if item]
            preserved_flags = [
                item
                for item in existing_flags
                if item
                not in {
                    "catalog_provider_unavailable",
                    "catalog_provider_rate_limited",
                    *DYNAMIC_OVERLAP_FLAGS,
                }
            ]
            existing_score = candidate.get("_existing_quality_score")
            if existing_score is None:
                existing_score = candidate.get("quality_score")
            existing_title_match = candidate.get("_existing_title_match")
            if existing_title_match is None:
                existing_title_match = candidate.get("title_match")
            existing_author_match = candidate.get("_existing_author_match")
            if existing_author_match is None:
                existing_author_match = candidate.get("author_match")
            return {
                "candidate_id": int(candidate["id"]),
                "quality_status": "accepted",
                "preserved_accepted_outage": True,
                "quality_score": float(existing_score or 0.0),
                "flags": sorted(
                    set(flags + preserved_flags + (failure_flags if unavailable else []))
                ),
                "provider": existing_provider,
                "provider_id": str(
                    candidate.get("_existing_provider_id")
                    or candidate.get("_provider_id")
                    or candidate.get("provider_id")
                    or ""
                ).strip(),
                "work_id": str(
                    candidate.get("_existing_work_id")
                    or candidate.get("work_id")
                    or ""
                ).strip(),
                "openlibrary_work_id": (
                    book_openlibrary_work_id(
                        {
                            "openlibrary_work_id": candidate.get("_existing_openlibrary_work_id")
                            or candidate.get("openlibrary_work_id")
                            or "",
                            "quality_provider": existing_provider,
                            "quality_work_id": candidate.get("_existing_work_id")
                            or candidate.get("work_id")
                            or "",
                            "source_url": candidate.get("source_url", ""),
                        }
                    )
                    or source_work_id
                ),
                "isbn13": str(candidate.get("_existing_quality_isbn13") or "").strip()
                or ("" if "identifier_mismatch" in preserved_flags else source_isbn13),
                "isbn10": str(candidate.get("_existing_quality_isbn10") or "").strip()
                or ("" if "identifier_mismatch" in preserved_flags else source_isbn10),
                "isbn_verified": int(
                    bool(
                        candidate.get("_existing_isbn_verified")
                        or candidate.get("isbn_verified")
                    )
                ),
                "title_match": float(existing_title_match or 0.0),
                "author_match": float(existing_author_match or 0.0),
                "metadata_provenance": match.get("metadata_provenance", {}),
            }
        return {
            "candidate_id": int(candidate["id"]),
            "quality_status": "quarantine",
            "quality_score": 0.0,
            "provider_lookup_unavailable": unavailable,
            "flags": sorted(
                set(
                    flags
                    + (
                        failure_flags
                        if unavailable
                        else ["catalog_unmatched", *(pollution_flags & _POLLUTION_FLAGS)]
                    )
                )
            ),
            **(
                {"metadata_provenance": match.get("metadata_provenance", {})}
                if unavailable or google_paused
                else {}
            ),
            **source_identifiers,
        }
    return {
        "candidate_id": int(candidate["id"]),
        "quality_status": "quarantine",
        "quality_score": match["quality_score"],
        "title_match": match["title_match"],
        "author_match": match["author_match"],
        "flags": sorted(
            set(flags + ["catalog_match_ambiguous", *(pollution_flags & _POLLUTION_FLAGS)])
        ),
        "provider": "",
        "provider_id": "",
        "work_id": "",
        **source_identifiers,
    }


def _candidate_fields_complete(candidate: dict[str, Any]) -> bool:
    flags_raw = str(
        candidate.get("_existing_flags_json") or candidate.get("_flags_json") or ""
    )
    if (
        "catalog_provider_unavailable" in flags_raw
        or "catalog_primary_unavailable" in flags_raw
    ):
        return False
    prior_version = str(
        candidate.get("_existing_audit_version") or candidate.get("_audit_version") or ""
    )
    if prior_version and prior_version != QUALITY_VERSION and (
        candidate.get("_has_catalog_provenance") or candidate.get("_metadata_provider")
    ):
        return False
    genres = candidate.get("genres") or []
    if isinstance(genres, str):
        try:
            genres = json.loads(genres)
        except (TypeError, ValueError, json.JSONDecodeError):
            genres = [genres] if genres.strip() else []
    genres = _catalog_genres(genres, limit=METADATA_GENRE_LIMIT)
    cover_url = str(candidate.get("cover_url") or "")
    source_is_enabled = bool(candidate.get("source_enabled", 1))
    enabled_source_urls = _candidate_enabled_source_urls(candidate)
    preloaded_feeds = candidate.get("_enabled_feed_urls")
    enabled_feed_urls = [
        str(url).strip()
        for url in (
            preloaded_feeds
            if isinstance(preloaded_feeds, Iterable)
            and not isinstance(preloaded_feeds, (str, bytes))
            else ()
        )
        if str(url).strip()
    ]
    if source_is_enabled and candidate.get("source_root"):
        root_url = str(candidate["source_root"]).strip()
        if root_url and root_url not in enabled_feed_urls:
            enabled_feed_urls.insert(0, root_url)
    primary_cover_source = (
        str(candidate.get("source_url") or "") if source_is_enabled else ""
    )
    allowed_sources: str | tuple[str, ...] = (
        tuple(dict.fromkeys(url for url in (primary_cover_source, *enabled_source_urls) if url))
        if enabled_source_urls
        else primary_cover_source
    )
    allowed_feeds: str | tuple[str, ...] = (
        enabled_feed_urls[0]
        if len(enabled_feed_urls) == 1
        else tuple(enabled_feed_urls)
    )
    return bool(
        _clean_metadata_text(candidate.get("description"))
        and genres
        and str(candidate.get("release_date") or "").strip()
        and cover_url
        and not is_weak_cover_url(cover_url)
        and safe_cover_url(
            cover_url,
            allowed_sources,
            allowed_feeds,
        )
    )


def _query_rows(con, sql: str, params: tuple[object, ...] = ()) -> list[dict[str, Any]]:
    if con is not None:
        return [dict(item) for item in con.execute(sql, params).fetchall()]
    with connect() as shared_con:
        return [dict(item) for item in shared_con.execute(sql, params).fetchall()]


def _query_row(con, sql: str, params: tuple[object, ...] = ()) -> dict[str, Any] | None:
    if con is not None:
        found = con.execute(sql, params).fetchone()
        return dict(found) if found else None
    with connect() as shared_con:
        found = shared_con.execute(sql, params).fetchone()
        return dict(found) if found else None


def _attach_catalog_provenance_flags(
    candidates: list[dict[str, Any]],
    *,
    con=None,
) -> list[dict[str, Any]]:
    if not candidates:
        return candidates
    if con is None:
        with connect() as shared_con:
            return _attach_catalog_provenance_flags(candidates, con=shared_con)
    catalog_ids: set[int] = set()
    enabled_source_urls_by_id: dict[int, list[str]] = {}
    enabled_feed_urls_by_id: dict[int, list[str]] = {}
    has_cs = (
        _query_row(
            con,
            "SELECT 1 AS present FROM sqlite_master WHERE type='table' AND name='candidate_sources'",
        )
        is not None
    )
    candidate_ids = [int(item["id"]) for item in candidates]
    for start in range(0, len(candidate_ids), 400):
        batch = candidate_ids[start : start + 400]
        placeholders = ",".join("?" for _ in batch)
        for item in _query_rows(
            con,
            "SELECT DISTINCT entity_id FROM metadata_field_provenance "
            f"WHERE entity_type='candidate' AND entity_id IN ({placeholders}) "
            "AND provider NOT IN ('source','penguinrandomhouse')",
            tuple(batch),
        ):
            catalog_ids.add(int(item["entity_id"]))
        if has_cs:
            for cs_row in _query_rows(
                con,
                "SELECT cs.candidate_id, cs.source_url, s.url AS feed_url "
                "FROM candidate_sources cs "
                "JOIN sources s ON s.id = cs.source_id "
                f"WHERE cs.candidate_id IN ({placeholders}) AND s.enabled = 1 "
                f"ORDER BY cs.candidate_id ASC, {_CANDIDATE_SOURCE_PRIORITY_ORDER}",
                tuple(batch),
            ):
                cid = int(cs_row["candidate_id"])
                src_url = str(cs_row.get("source_url") or "").strip()
                feed_url = str(cs_row.get("feed_url") or "").strip()
                if src_url:
                    src_bucket = enabled_source_urls_by_id.setdefault(cid, [])
                    if src_url not in src_bucket:
                        src_bucket.append(src_url)
                if feed_url:
                    feed_bucket = enabled_feed_urls_by_id.setdefault(cid, [])
                    if feed_url not in feed_bucket:
                        feed_bucket.append(feed_url)
    for candidate in candidates:
        cid = int(candidate["id"])
        candidate["_has_catalog_provenance"] = cid in catalog_ids
        candidate["_enabled_source_urls"] = tuple(enabled_source_urls_by_id.get(cid, ()))
        candidate["_enabled_feed_urls"] = tuple(enabled_feed_urls_by_id.get(cid, ()))
    return candidates


def _paused_before_reset_sql(now: datetime | None = None) -> str:
    """Rows looked up while the Google key was paused and now past their retry cutoff."""

    reset = google_books_access.last_quota_reset(now).isoformat(timespec="seconds")
    short_cutoff = google_books_access.short_pause_retry_before(now).isoformat(timespec="seconds")
    return (
        f"((q.metadata_retry_status='{google_books_access.PAUSED_RETRY_STATUS}' "
        f"AND julianday(COALESCE(q.audited_at,q.updated_at))<julianday('{reset}')) "
        f"OR (q.metadata_retry_status='{google_books_access.SHORT_PAUSED_RETRY_STATUS}' "
        f"AND julianday(COALESCE(q.audited_at,q.updated_at))<=julianday('{short_cutoff}')))"
    )


def candidate_quality_audit_eligibility(
    now: datetime | None = None,
    *,
    include_quarantined: bool = False,
    quarantine_before: str | None = None,
) -> tuple[str, tuple[str, ...]]:
    """Return the shared SQL predicate and parameters for a due bounded audit."""

    reference_time = now or datetime.now(UTC)
    if reference_time.tzinfo is None:
        reference_time = reference_time.replace(tzinfo=UTC)
    outage_retry_before = (
        reference_time - timedelta(hours=CATALOG_PROVIDER_RETRY_HOURS)
    ).isoformat(timespec="seconds")
    if include_quarantined:
        quarantine_cutoff = quarantine_before or reference_time.isoformat(timespec="microseconds")
    else:
        quarantine_cutoff = (
            reference_time - timedelta(days=CATALOG_QUARANTINE_RETRY_DAYS)
        ).isoformat(timespec="seconds")
    predicate = (
        "COALESCE(q.audit_version,'')!='builtin-curated-v1' AND ("
        "COALESCE(q.quality_status,'pending')='pending' "
        "OR q.audit_version='legacy-pending-audit-v1' "
        "OR (q.quality_status IN ('accepted','quarantine') "
        "AND COALESCE(q.audit_version,'')!=? "
        "AND ("
        "(COALESCE(q.audit_version,'') NOT IN ('candidate-quality-v5','candidate-quality-v6') "
        "AND (COALESCE(c.isbn13,'')!='' OR COALESCE(c.isbn10,'')!='' "
        "OR COALESCE(q.isbn13,'')!='' OR COALESCE(q.isbn10,'')!='' "
        "OR LOWER(COALESCE(c.source_url,'')) LIKE '%amazon.%' "
        "OR (q.quality_status='accepted' AND ("
        "COALESCE(q.provider,'')!='' OR COALESCE(q.metadata_provider,'')!='' "
        "OR EXISTS(SELECT 1 FROM metadata_field_provenance mfp "
        "WHERE mfp.entity_type='candidate' AND mfp.entity_id=c.id "
        "AND mfp.provider NOT IN ('source','penguinrandomhouse')))))) "
        "OR (COALESCE(q.audit_version,'')='candidate-quality-v5' "
        "AND ((COALESCE(q.isbn_verified,0)=0 "
        "AND (COALESCE(c.isbn13,'')!='' OR COALESCE(c.isbn10,'')!='' "
        "OR COALESCE(q.isbn13,'')!='' OR COALESCE(q.isbn10,'')!='' "
        "OR LOWER(COALESCE(c.source_url,'')) LIKE '%amazon.%')) "
        "OR (q.quality_status='accepted' AND COALESCE(q.openlibrary_work_id,'')='' AND ("
        "COALESCE(q.provider,'')!='' OR COALESCE(q.metadata_provider,'')!='' "
        "OR EXISTS(SELECT 1 FROM metadata_field_provenance mfp "
        "WHERE mfp.entity_type='candidate' AND mfp.entity_id=c.id "
        "AND mfp.provider NOT IN ('source','penguinrandomhouse')))))) "
        "OR (COALESCE(q.audit_version,'')='candidate-quality-v6' "
        "AND COALESCE(q.isbn_verified,0)=1))) "
        "OR (q.quality_status IN ('accepted','quarantine') "
        "AND (q.flags_json LIKE '%catalog_provider_unavailable%' "
        "OR (q.quality_status='accepted' AND q.flags_json LIKE '%catalog_primary_unavailable%')) "
        "AND (q.audited_at IS NULL OR julianday(COALESCE(q.audited_at,q.updated_at))<=julianday(?))) "
        "OR (q.quality_status='accepted' AND q.provider='apple_books' "
        "AND COALESCE(q.work_id,'')='' AND COALESCE(q.provider_id,'')!='' "
        "AND (q.audited_at IS NULL OR julianday(COALESCE(q.audited_at,q.updated_at))<=julianday(?))) "
        "OR (q.quality_status='quarantine' "
        "AND (julianday(COALESCE(q.audited_at,q.updated_at))<=julianday(?) "
        f"OR {_paused_before_reset_sql(reference_time)})))"
    )
    return predicate, (
        QUALITY_VERSION,
        outage_retry_before,
        outage_retry_before,
        quarantine_cutoff,
    )


def _due_audit_reason(
    candidate: Mapping[str, Any],
    *,
    include_quarantined: bool = False,
) -> str | None:
    audit_version = str(candidate.get("audit_version") or "")
    if audit_version == "builtin-curated-v1":
        return None
    status = str(candidate.get("quality_status") or "pending")
    if status == "pending":
        return "pending"
    if audit_version == "legacy-pending-audit-v1":
        return "legacy_pending"
    raw_flags = candidate.get("flags_json")
    if not raw_flags or raw_flags == "[]":
        flags = []
    else:
        try:
            flags = json.loads(raw_flags)
        except (TypeError, ValueError, json.JSONDecodeError):
            flags = []
    has_provider_outage_flag = isinstance(flags, list) and "catalog_provider_unavailable" in flags
    has_primary_outage_flag = (
        status == "accepted"
        and isinstance(flags, list)
        and "catalog_primary_unavailable" in flags
    )
    has_outage_flag = has_provider_outage_flag or has_primary_outage_flag
    c_isbn13 = str(candidate.get("c_isbn13") or "").strip()
    c_isbn10 = str(candidate.get("c_isbn10") or "").strip()
    q_isbn13 = str(candidate.get("q_isbn13") or "").strip()
    q_isbn10 = str(candidate.get("q_isbn10") or "").strip()
    has_raw_isbn = bool(c_isbn13 or c_isbn10 or q_isbn13 or q_isbn10)
    valid_isbn = any(
        isbn_parts_from_source(
            [c_isbn13 or q_isbn13, c_isbn10 or q_isbn10],
            str(candidate.get("source_url") or ""),
        )
    )
    corrupt_isbn_only = has_raw_isbn and not valid_isbn
    outage_due = bool(candidate.get("outage_due"))
    quarantine_due = bool(candidate.get("quarantine_due"))
    legacy_apple_without_work_id = bool(
        status == "accepted"
        and str(candidate.get("q_provider") or "").strip() == "apple_books"
        and not str(candidate.get("q_work_id") or "").strip()
        and bool(str(candidate.get("q_provider_id") or "").strip())
        and (not str(candidate.get("q_audited_at") or "").strip() or outage_due)
    )

    if status in {"accepted", "quarantine"} and audit_version == QUALITY_VERSION and has_outage_flag:
        if outage_due or (status == "quarantine" and include_quarantined and quarantine_due):
            return "outage_retry"
        return None
    if legacy_apple_without_work_id:
        return "legacy_apple_work_id"
    if status in {"accepted", "quarantine"} and audit_version != QUALITY_VERSION:
        has_catalog_attribution = bool(
            str(candidate.get("q_provider") or "").strip()
            or str(candidate.get("q_metadata_provider") or "").strip()
            or candidate.get("has_catalog_provenance")
        )
        if audit_version == "candidate-quality-v6":
            if bool(candidate.get("q_isbn_verified")):
                return "prior_version_isbn"
            if has_outage_flag and (
                outage_due or (status == "quarantine" and include_quarantined and quarantine_due)
            ):
                return "outage_retry"
            if status == "quarantine" and quarantine_due:
                return "quarantine_retry"
            return None
        if audit_version == "candidate-quality-v5":
            if valid_isbn and not bool(candidate.get("q_isbn_verified")):
                return "prior_version_isbn"
            if status == "accepted" and corrupt_isbn_only:
                return None
            if (
                status == "accepted"
                and has_catalog_attribution
                and not str(candidate.get("q_openlibrary_work_id") or "").strip()
            ):
                return "prior_version_catalog"
            if has_outage_flag and (
                outage_due or (status == "quarantine" and include_quarantined and quarantine_due)
            ):
                return "outage_retry"
            if status == "quarantine" and quarantine_due:
                return "quarantine_retry"
            return None
        if valid_isbn:
            return "prior_version_isbn"
        if status == "accepted" and corrupt_isbn_only:
            return None
        if status == "accepted" and has_catalog_attribution:
            return "prior_version_catalog"
        if has_outage_flag and (
            outage_due or (status == "quarantine" and include_quarantined and quarantine_due)
        ):
            return "outage_retry"
        if status == "quarantine" and quarantine_due:
            return "quarantine_retry"
        return None
    if status == "quarantine" and audit_version == QUALITY_VERSION:
        if quarantine_due:
            return "quarantine_retry"
    return None


def _due_candidate_quality_page_rows(
    predicate: str,
    params: tuple[str, ...],
    *,
    page_size: int,
    last_id: int,
    audited_before: str | None = None,
    sweep_audited_before: str | None = None,
    gated_only: bool = False,
    now: datetime | None = None,
    con=None,
) -> list[dict[str, Any]]:
    quality_version, outage_retry_before, _apple_retry_before, quarantine_cutoff = params
    select_params: list[object] = [
        outage_retry_before,
        quarantine_cutoff,
        quality_version,
    ]
    if sweep_audited_before:
        cutoff_projection = (
            "CASE WHEN q.audited_at IS NULL OR julianday(q.audited_at)<julianday(?) "
            "THEN 1 ELSE 0 END AS before_sweep_cutoff "
        )
        select_params.append(sweep_audited_before)
    else:
        cutoff_projection = "1 AS before_sweep_cutoff "

    where_clauses = [
        "c.id>?",
        "c.status NOT IN ('rejected','checked')",
        "COALESCE(q.quality_status,'')!='rejected'",
        "(s.enabled=1 OR c.status IN ('saved','imported'))",
    ]
    where_params: list[object] = [last_id]
    if gated_only:
        where_clauses.append("COALESCE(q.quality_status,'pending')!='pending'")
        where_clauses.append("COALESCE(q.audit_version,'')!='legacy-pending-audit-v1'")
    where_clauses.append(f"({predicate})")
    where_params.extend(params)
    if audited_before:
        where_clauses.append("(q.audited_at IS NULL OR julianday(q.audited_at)<julianday(?))")
        where_params.append(audited_before)
    where_sql = " AND ".join(where_clauses)
    return _query_rows(
        con,
        "SELECT c.id,c.isbn13 AS c_isbn13,c.isbn10 AS c_isbn10,c.source_url,"
        "q.quality_status,q.audit_version,q.flags_json,"
        "q.isbn13 AS q_isbn13,q.isbn10 AS q_isbn10,"
        "COALESCE(q.isbn_verified,0) AS q_isbn_verified,"
        "q.provider AS q_provider,q.provider_id AS q_provider_id,q.work_id AS q_work_id,"
        "COALESCE(q.openlibrary_work_id,'') AS q_openlibrary_work_id,"
        "q.audited_at AS q_audited_at,q.metadata_provider AS q_metadata_provider,"
        "CASE WHEN q.audited_at IS NULL OR julianday(COALESCE(q.audited_at,q.updated_at))<=julianday(?) THEN 1 ELSE 0 END AS outage_due,"
        "CASE WHEN julianday(COALESCE(q.audited_at,q.updated_at))<=julianday(?) "
        f"OR {_paused_before_reset_sql(now)} THEN 1 ELSE 0 END AS quarantine_due,"
        "CASE WHEN q.quality_status='accepted' AND COALESCE(q.audit_version,'')!=? "
        "AND TRIM(COALESCE(q.provider,''), ' ' || char(9,10,13))='' "
        "AND TRIM(COALESCE(q.metadata_provider,''), ' ' || char(9,10,13))='' "
        "THEN EXISTS(SELECT 1 FROM metadata_field_provenance mfp "
        "WHERE mfp.entity_type='candidate' AND mfp.entity_id=c.id "
        "AND mfp.provider NOT IN ('source','penguinrandomhouse')) "
        "ELSE 0 END AS has_catalog_provenance,"
        f"{cutoff_projection}"
        "FROM candidates c LEFT JOIN candidate_quality q ON q.candidate_id=c.id "
        "LEFT JOIN sources s ON s.id=c.source_id "
        f"WHERE {where_sql} "
        "ORDER BY c.id LIMIT ?",
        (*select_params, *where_params, page_size),
    )


def _scan_due_candidate_quality(
    *,
    now: datetime | None = None,
    include_quarantined: bool = False,
    quarantine_before: str | None = None,
    audited_before: str | None = None,
    sweep_audited_before: str | None = None,
    con=None,
) -> tuple[int, dict[str, int], int]:
    if con is None:
        with connect() as shared_con:
            return _scan_due_candidate_quality(
                now=now,
                include_quarantined=include_quarantined,
                quarantine_before=quarantine_before,
                audited_before=audited_before,
                sweep_audited_before=sweep_audited_before,
                con=shared_con,
            )

    predicate, params = candidate_quality_audit_eligibility(
        now,
        include_quarantined=include_quarantined,
        quarantine_before=quarantine_before,
    )
    effective_audited_before = audited_before or None
    effective_sweep_cutoff = sweep_audited_before or None

    is_pending_reason_expr = "COALESCE(NULLIF(q.quality_status,''),'pending')='pending'"
    is_legacy_pending_reason_expr = (
        "COALESCE(NULLIF(q.quality_status,''),'pending')!='pending' "
        "AND q.audit_version='legacy-pending-audit-v1'"
    )
    direct_where = (
        "c.status NOT IN ('rejected','checked') "
        "AND (s.enabled=1 OR c.status IN ('saved','imported')) "
        "AND COALESCE(q.audit_version,'')!='builtin-curated-v1' "
        "AND (COALESCE(q.quality_status,'pending')='pending' "
        "OR q.audit_version='legacy-pending-audit-v1')"
    )
    direct_where_params: list[object] = []
    if effective_audited_before:
        direct_where += " AND (q.audited_at IS NULL OR julianday(q.audited_at)<julianday(?))"
        direct_where_params.append(effective_audited_before)

    direct_select_params: list[object] = []
    if effective_sweep_cutoff:
        cutoff_sum_expr = (
            "COALESCE(SUM(CASE WHEN q.audited_at IS NULL "
            "OR julianday(q.audited_at)<julianday(?) THEN 1 ELSE 0 END), 0) AS cutoff_count"
        )
        direct_select_params.append(effective_sweep_cutoff)
    else:
        cutoff_sum_expr = "COUNT(*) AS cutoff_count"

    direct_row = (
        _query_row(
            con,
            "SELECT "
            f"COALESCE(SUM(CASE WHEN {is_pending_reason_expr} THEN 1 ELSE 0 END), 0) AS pending_count, "
            f"COALESCE(SUM(CASE WHEN {is_legacy_pending_reason_expr} THEN 1 ELSE 0 END), 0) AS legacy_pending_count, "
            f"{cutoff_sum_expr} "
            "FROM candidates c "
            "LEFT JOIN candidate_quality q ON q.candidate_id=c.id "
            "LEFT JOIN sources s ON s.id=c.source_id "
            f"WHERE {direct_where}",
            (*direct_select_params, *direct_where_params),
        )
        or {}
    )
    pending_count = int(direct_row.get("pending_count") or 0)
    legacy_pending_count = int(direct_row.get("legacy_pending_count") or 0)
    total = pending_count + legacy_pending_count
    cutoff_total = int(direct_row.get("cutoff_count") or 0)
    breakdown: dict[str, int] = {}
    if pending_count > 0:
        breakdown["pending"] = pending_count
    if legacy_pending_count > 0:
        breakdown["legacy_pending"] = legacy_pending_count

    page_size = 250
    last_id = 0
    while True:
        page = _due_candidate_quality_page_rows(
            predicate,
            params,
            page_size=page_size,
            last_id=last_id,
            audited_before=effective_audited_before,
            sweep_audited_before=effective_sweep_cutoff,
            gated_only=True,
            now=now,
            con=con,
        )
        if not page:
            break
        for candidate in page:
            reason = _due_audit_reason(candidate, include_quarantined=include_quarantined)
            if reason:
                total += 1
                breakdown[reason] = breakdown.get(reason, 0) + 1
                if candidate.get("before_sweep_cutoff"):
                    cutoff_total += 1
        last_id = int(page[-1]["id"])
        if len(page) < page_size:
            break
    return total, breakdown, cutoff_total


def _due_candidate_quality_breakdown(
    *,
    now: datetime | None = None,
    include_quarantined: bool = False,
    quarantine_before: str | None = None,
    audited_before: str | None = None,
    con=None,
) -> tuple[int, dict[str, int]]:
    total, breakdown, _ = _scan_due_candidate_quality(
        now=now,
        include_quarantined=include_quarantined,
        quarantine_before=quarantine_before,
        audited_before=audited_before,
        con=con,
    )
    return total, breakdown


def count_candidate_quality_audit_candidates(
    *,
    now: datetime | None = None,
    include_quarantined: bool = False,
    quarantine_before: str | None = None,
    audited_before: str | None = None,
    con=None,
) -> int:
    """Return the exact number of candidates currently due for quality recovery."""

    total, _ = _due_candidate_quality_breakdown(
        now=now,
        include_quarantined=include_quarantined,
        quarantine_before=quarantine_before,
        audited_before=audited_before,
        con=con,
    )
    return total


_AUDIT_CANDIDATE_SELECT = (
    "SELECT c.*,s.url AS source_root,COALESCE(s.enabled, 1) AS source_enabled,"
    "q.quality_status AS _existing_quality_status,"
    "q.quality_score AS _existing_quality_score,"
    "q.flags_json AS _existing_flags_json,"
    "q.provider AS _existing_provider,"
    "q.provider_id AS _existing_provider_id,"
    "q.work_id AS _existing_work_id,"
    "q.openlibrary_work_id AS _existing_openlibrary_work_id,"
    "q.isbn13 AS _existing_quality_isbn13,"
    "q.isbn10 AS _existing_quality_isbn10,"
    "COALESCE(q.isbn_verified,0) AS _existing_isbn_verified,"
    "q.title_match AS _existing_title_match,"
    "q.author_match AS _existing_author_match,"
    "q.audit_version AS _existing_audit_version,"
    "q.audited_at AS _existing_audited_at,"
    "q.metadata_provider AS _metadata_provider,"
    "q.metadata_provider_id AS _metadata_provider_id FROM candidates c "
    "LEFT JOIN sources s ON s.id=c.source_id "
    "LEFT JOIN candidate_quality q ON q.candidate_id=c.id"
)


def candidate_quality_audit_candidates(
    limit: int = QUALITY_AUDIT_BATCH_SIZE,
    *,
    now: datetime | None = None,
    include_quarantined: bool = False,
    quarantine_before: str | None = None,
    audited_before: str | None = None,
    con=None,
) -> list[dict[str, Any]]:
    """Select a bounded batch due for quality audit."""

    if con is None:
        with connect() as shared_con:
            return candidate_quality_audit_candidates(
                limit=limit,
                now=now,
                include_quarantined=include_quarantined,
                quarantine_before=quarantine_before,
                audited_before=audited_before,
                con=shared_con,
            )

    batch_limit = max(1, min(int(limit), QUALITY_AUDIT_BATCH_SIZE))
    predicate, params = candidate_quality_audit_eligibility(
        now,
        include_quarantined=include_quarantined,
        quarantine_before=quarantine_before,
    )
    page_size = max(100, batch_limit * 4)
    selected_ids: list[int] = []
    last_id = 0
    while len(selected_ids) < batch_limit:
        page = _due_candidate_quality_page_rows(
            predicate,
            params,
            page_size=page_size,
            last_id=last_id,
            audited_before=audited_before,
            now=now,
            con=con,
        )
        if not page:
            break
        for candidate in page:
            if _due_audit_reason(candidate, include_quarantined=include_quarantined):
                selected_ids.append(int(candidate["id"]))
            if len(selected_ids) >= batch_limit:
                break
        last_id = int(page[-1]["id"])
        if len(page) < page_size:
            break
    if not selected_ids:
        return []
    placeholders = ",".join("?" for _ in selected_ids)
    selected = _query_rows(
        con,
        f"{_AUDIT_CANDIDATE_SELECT} WHERE c.id IN ({placeholders}) ORDER BY c.id",
        tuple(selected_ids),
    )
    return _attach_catalog_provenance_flags(selected, con=con)


def full_quality_audit_candidates(
    limit: int | None = QUALITY_AUDIT_BATCH_SIZE,
    *,
    audited_before: str | None = None,
    con=None,
) -> list[dict[str, Any]]:
    """Select non-rejected, non-curated candidates for an explicit full sweep."""

    if con is None:
        with connect() as shared_con:
            return full_quality_audit_candidates(
                limit=limit,
                audited_before=audited_before,
                con=shared_con,
            )

    where = (
        "c.status!='rejected' "
        "AND COALESCE(q.quality_status,'')!='rejected' "
        "AND (s.enabled=1 OR c.status IN ('saved','imported')) "
        "AND COALESCE(q.audit_version,'')!='builtin-curated-v1'"
    )
    params: list[object] = []
    if audited_before:
        where += " AND (q.audited_at IS NULL OR julianday(q.audited_at)<julianday(?))"
        params.append(audited_before)
    query = f"{_AUDIT_CANDIDATE_SELECT} WHERE {where} ORDER BY c.id"
    if limit is not None:
        query += " LIMIT ?"
        params.append(max(1, int(limit)))
    return _attach_catalog_provenance_flags(
        _query_rows(con, query, tuple(params)),
        con=con,
    )


def candidate_quality_audit_remaining(
    *,
    mode: str = "incremental",
    audited_before: str | None = None,
    now: datetime | None = None,
    include_quarantined: bool = False,
    quarantine_before: str | None = None,
    con=None,
) -> int:
    """Count remaining candidates eligible in the given sweep mode."""

    if mode == "full":
        base_where = (
            "c.status!='rejected' "
            "AND COALESCE(q.quality_status,'')!='rejected' "
            "AND (s.enabled=1 OR c.status IN ('saved','imported')) "
            "AND COALESCE(q.audit_version,'')!='builtin-curated-v1'"
        )
        base_params: tuple[object, ...] = ()
        if audited_before:
            base_where += " AND (q.audited_at IS NULL OR julianday(q.audited_at)<julianday(?))"
            base_params = (audited_before,)
        found = _query_row(
            con,
            "SELECT COUNT(*) AS count FROM candidates c "
            "LEFT JOIN sources s ON s.id=c.source_id "
            "LEFT JOIN candidate_quality q ON q.candidate_id=c.id "
            f"WHERE {base_where}",
            base_params,
        )
        return int((found or {}).get("count") or 0)

    total, _ = _due_candidate_quality_breakdown(
        now=now,
        include_quarantined=include_quarantined,
        quarantine_before=quarantine_before,
        audited_before=audited_before,
        con=con,
    )
    return total


def has_candidate_quality_audit_candidates(
    *,
    now: datetime | None = None,
    include_quarantined: bool = False,
    quarantine_before: str | None = None,
    audited_before: str | None = None,
    con=None,
) -> bool:
    """Return whether any candidate is due for a bounded quality audit."""

    return bool(
        candidate_quality_audit_candidates(
            limit=1,
            now=now,
            include_quarantined=include_quarantined,
            quarantine_before=quarantine_before,
            audited_before=audited_before,
            con=con,
        )
    )


def _provenance_payload_genres(raw_payload: object) -> list[str]:
    try:
        parsed = json.loads(str(raw_payload or "{}"))
    except (TypeError, ValueError, json.JSONDecodeError):
        return []
    if not isinstance(parsed, dict):
        return []
    payload = parsed.get("payload")
    if isinstance(payload, dict) and payload.get("genres"):
        return _catalog_genres(payload.get("genres"), limit=METADATA_GENRE_LIMIT)
    if parsed.get("genres"):
        return _catalog_genres(parsed.get("genres"), limit=METADATA_GENRE_LIMIT)
    return []


def _result_has_openlibrary_series_tags(result: Mapping[str, Any]) -> bool:
    raw_tags = result.get("series_tags")
    if isinstance(raw_tags, (list, tuple)) and any(str(tag).strip() for tag in raw_tags):
        return True
    provenance = result.get("_metadata_provenance") or result.get("metadata_provenance")
    if not isinstance(provenance, Mapping):
        return False
    fields = provenance.get("fields")
    genre_field = fields.get("genres") if isinstance(fields, Mapping) else None
    if not isinstance(genre_field, Mapping):
        return False
    raw_sources = genre_field.get("sources")
    sources = raw_sources if isinstance(raw_sources, list) else [genre_field]
    ol_provider_ids = {
        str(source.get("provider_id") or "")
        for source in sources
        if isinstance(source, Mapping) and str(source.get("provider") or "") == "openlibrary"
    }
    if not ol_provider_ids:
        return False
    payloads = provenance.get("source_payloads")
    if not isinstance(payloads, list):
        return False
    for entry in payloads:
        if (
            isinstance(entry, Mapping)
            and str(entry.get("provider") or "") == "openlibrary"
            and str(entry.get("provider_id") or "") in ol_provider_ids
        ):
            payload = entry.get("payload")
            tags = payload.get("series_tags") if isinstance(payload, Mapping) else None
            if isinstance(tags, (list, tuple)) and any(str(tag).strip() for tag in tags):
                return True
    return False


def _plan_store_result(con, candidate: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
    candidate_id = int(candidate["id"])
    status = str(result.get("quality_status", "quarantine") or "quarantine")
    raw_flags = result.get("flags", [])
    flags = [str(item) for item in raw_flags] if isinstance(raw_flags, list) else []
    transient_outage = (
        "catalog_provider_unavailable" in flags
        or bool(result.get("provider_lookup_unavailable"))
    )
    if transient_outage and "catalog_provider_unavailable" not in flags:
        flags = sorted(set([*flags, "catalog_provider_unavailable"]))
    has_explicit_pollution = bool(_POLLUTION_FLAGS & set(flags)) and not transient_outage

    prior_quality = con.execute(
        "SELECT quality_status,quality_score,flags_json,provider,provider_id,work_id,"
        "isbn13,isbn10,title_match,author_match,audit_version,audited_at,metadata_provider,"
        "metadata_provider_id,catalog_rating FROM candidate_quality WHERE candidate_id=?",
        (candidate_id,),
    ).fetchone()
    prior_status = str(
        (
            prior_quality["quality_status"]
            if prior_quality
            else (candidate.get("_existing_quality_status") or candidate.get("_quality_status"))
        )
        or ""
    )
    prior_audit_version = str(
        candidate.get("_existing_audit_version")
        or candidate.get("_audit_version")
        or (prior_quality["audit_version"] if prior_quality else "")
        or ""
    )
    try:
        prior_flags = json.loads(
            str(
                (
                    prior_quality["flags_json"]
                    if prior_quality
                    else (candidate.get("_existing_flags_json") or candidate.get("_flags_json"))
                )
                or "[]"
            )
        )
    except (TypeError, ValueError, json.JSONDecodeError):
        prior_flags = []
    had_prior_outage = isinstance(prior_flags, list) and (
        "catalog_provider_unavailable" in prior_flags
        or "catalog_primary_unavailable" in prior_flags
    )
    existing_provider = str(
        candidate.get("_metadata_provider")
        or (prior_quality["metadata_provider"] if prior_quality else "")
        or ""
    )
    existing_provider_id = str(
        candidate.get("_metadata_provider_id")
        or (prior_quality["metadata_provider_id"] if prior_quality else "")
        or ""
    )
    is_prior_version = bool(prior_audit_version and prior_audit_version != QUALITY_VERSION)
    can_reconcile_catalog_fields = (is_prior_version or had_prior_outage) and not transient_outage

    provenance_rows = con.execute(
        "SELECT field,provider,provider_id,source_payload FROM metadata_field_provenance "
        "WHERE entity_type='candidate' AND entity_id=?",
        (candidate_id,),
    ).fetchall()
    source_provenance_fields: set[str] = set()
    user_provenance_fields: set[str] = set()
    catalog_provenance_fields: set[str] = set()
    catalog_recorded_genres: list[str] = []
    source_recorded_genres: list[str] = []
    for prov_row in provenance_rows:
        field_name = str(prov_row["field"] or "")
        provider_name = str(prov_row["provider"] or "")
        if provider_name == "user":
            user_provenance_fields.add(field_name)
        elif provider_name in _NON_CATALOG_PROVIDERS:
            source_provenance_fields.add(field_name)
            if field_name == "genres":
                source_recorded_genres.extend(_provenance_payload_genres(prov_row["source_payload"]))
        else:
            catalog_provenance_fields.add(field_name)
            if field_name == "genres":
                catalog_recorded_genres.extend(_provenance_payload_genres(prov_row["source_payload"]))

    existing_description = _clean_metadata_text(candidate.get("description"), 4000)
    existing_cover = str(candidate.get("cover_url") or "")
    existing_release_date = str(candidate.get("release_date") or "").strip()
    existing_date_kind = str(candidate.get("date_kind") or "")
    raw_existing_genres = candidate.get("genres", "[]")
    if isinstance(raw_existing_genres, str):
        try:
            raw_existing_genres = json.loads(raw_existing_genres)
        except (TypeError, ValueError):
            raw_existing_genres = [raw_existing_genres] if raw_existing_genres.strip() else []
    normalized_existing_genres = _catalog_genres(raw_existing_genres, limit=METADATA_GENRE_LIMIT)

    is_catalog_description = (
        "description" not in source_provenance_fields
        and "description" in catalog_provenance_fields
    )
    is_user_cover = "cover_url" in user_provenance_fields
    is_catalog_cover = (
        not is_user_cover
        and "cover_url" not in source_provenance_fields
        and "cover_url" in catalog_provenance_fields
    )
    is_catalog_date = "release_date" not in source_provenance_fields and (
        "release_date" in catalog_provenance_fields or existing_date_kind == "catalog"
    )
    if "genres" in catalog_provenance_fields and catalog_recorded_genres:
        catalog_genre_keys = {genre.casefold() for genre in catalog_recorded_genres}
        source_genre_keys = {genre.casefold() for genre in source_recorded_genres}
        preserved_source_genres = [
            genre
            for genre in normalized_existing_genres
            if genre.casefold() not in catalog_genre_keys or genre.casefold() in source_genre_keys
        ]
    else:
        preserved_source_genres = normalized_existing_genres

    if result.get("preserved_accepted_outage"):
        preserved_prior_flags = (
            [
                str(item)
                for item in prior_flags
                if item and item not in {"catalog_provider_unavailable", "catalog_provider_rate_limited"}
            ]
            if isinstance(prior_flags, list)
            else []
        )
        return {
            "branch": "preserve_accepted_outage",
            "effective_status": "accepted",
            "flags": sorted(set([*flags, *preserved_prior_flags])),
            "prior_quality": prior_quality,
            "existing_provider": existing_provider,
            "existing_provider_id": existing_provider_id,
            "any_candidate_change": False,
            "cleared_fields": [],
        }

    if status != "accepted":
        has_prior_verified_acceptance = bool(
            prior_quality is not None
            and prior_status == "accepted"
            and (
                str(prior_quality["provider"] or "").strip()
                or str(prior_quality["metadata_provider"] or "").strip()
                or prior_quality["audited_at"] is not None
                or catalog_provenance_fields
            )
        )
        if transient_outage and has_prior_verified_acceptance:
            preserved_prior_flags = (
                [
                    str(item)
                    for item in prior_flags
                    if item and item not in {"catalog_provider_unavailable", "catalog_provider_rate_limited"}
                ]
                if isinstance(prior_flags, list)
                else []
            )
            return {
                "branch": "preserve_accepted_outage",
                "effective_status": "accepted",
                "flags": sorted(set([*flags, *preserved_prior_flags])),
                "prior_quality": prior_quality,
                "existing_provider": existing_provider,
                "existing_provider_id": existing_provider_id,
                "any_candidate_change": False,
                "cleared_fields": [],
            }
        clear_description = bool(has_explicit_pollution and is_catalog_description and existing_description)
        clear_cover = bool(has_explicit_pollution and is_catalog_cover and existing_cover)
        clear_date = bool(has_explicit_pollution and is_catalog_date and existing_release_date)
        clear_genres = bool(has_explicit_pollution and preserved_source_genres != normalized_existing_genres)
        cleared_fields = [
            name
            for name, cleared in (
                ("description", clear_description),
                ("cover_url", clear_cover),
                ("release_date", clear_date),
                ("genres", clear_genres),
            )
            if cleared
        ]
        keep_existing_provider = transient_outage or not has_explicit_pollution
        return {
            "branch": "non_accepted",
            "effective_status": status,
            "flags": flags,
            "next_metadata_provider": existing_provider if keep_existing_provider else "",
            "next_metadata_provider_id": existing_provider_id if keep_existing_provider else "",
            "clear_description": clear_description,
            "clear_cover": clear_cover,
            "clear_date": clear_date,
            "clear_genres": clear_genres,
            "preserved_source_genres": preserved_source_genres,
            "delete_catalog_provenance": bool(has_explicit_pollution and catalog_provenance_fields),
            "any_candidate_change": False,
            "cleared_fields": cleared_fields,
        }

    description = _text(result.get("description"), 4000)
    description_candidate = result.get("description_candidate")
    if not isinstance(description_candidate, dict):
        description_candidate = {}
    can_upgrade_opening_sentence = bool(
        existing_description
        and description_candidate.get("kind") == "synopsis"
        and description_candidate.get("opening_sentence")
        and existing_description == _clean_metadata_text(description_candidate.get("opening_sentence"), 1500)
        and existing_provider
        and existing_provider == str(description_candidate.get("provider") or "")
        and existing_provider_id == str(description_candidate.get("provider_id") or "")
        and description
    )
    if transient_outage and existing_description:
        store_description = False
        next_description = existing_description
    elif is_catalog_description:
        if description:
            store_description = description != existing_description or can_upgrade_opening_sentence
            next_description = description
        elif can_reconcile_catalog_fields and existing_description:
            store_description = True
            next_description = ""
        else:
            store_description = False
            next_description = existing_description
    else:
        store_description = bool(description and (not existing_description or can_upgrade_opening_sentence))
        next_description = description if store_description else existing_description

    existing_opening_sentence = _clean_metadata_text(
        prior_quality["opening_sentence"]
        if prior_quality and "opening_sentence" in prior_quality.keys()
        else "",
        1500,
    )
    incoming_opening_sentence = _clean_metadata_text(
        result.get("opening_sentence")
        or result.get("description_opening_sentence")
        or description_candidate.get("opening_sentence"),
        1500,
    )
    if can_upgrade_opening_sentence and not incoming_opening_sentence:
        incoming_opening_sentence = existing_description
    next_opening_sentence = incoming_opening_sentence or existing_opening_sentence

    existing_preview_url = validate_preview_url(
        prior_quality["preview_url"]
        if prior_quality and "preview_url" in prior_quality.keys()
        else ""
    )
    incoming_preview_url = validate_preview_url(result.get("preview_url"))
    next_preview_url = incoming_preview_url or existing_preview_url

    cover_url = str(result.get("cover_url") or "")
    if is_user_cover:
        store_cover = False
        next_cover = existing_cover
    elif transient_outage and is_catalog_cover and existing_cover:
        store_cover = False
        next_cover = existing_cover
    elif is_catalog_cover:
        if cover_url:
            store_cover = cover_url != existing_cover
            next_cover = cover_url
        elif can_reconcile_catalog_fields and existing_cover:
            store_cover = True
            next_cover = ""
        else:
            store_cover = False
            next_cover = existing_cover
    else:
        store_cover = bool(
            cover_url
            and (
                not existing_cover
                or "/b/isbn/" in existing_cover
                or existing_cover.startswith("https://placehold.co/")
            )
        )
        next_cover = cover_url if store_cover else existing_cover

    release_date = _text(result.get("release_date"), 32)
    next_release_date: str | None = existing_release_date or None
    next_release_date_kind = existing_date_kind
    store_release_date = False
    if is_catalog_date:
        if release_date and not (transient_outage and existing_release_date):
            candidate_date_kind = str(result.get("release_date_kind") or "catalog")
            if release_date != existing_release_date or candidate_date_kind != existing_date_kind:
                store_release_date = True
                next_release_date = release_date
                next_release_date_kind = candidate_date_kind
        elif can_reconcile_catalog_fields and existing_release_date:
            store_release_date = True
            next_release_date = None
            next_release_date_kind = "unknown"
    elif release_date and not existing_release_date:
        store_release_date = True
        next_release_date = release_date
        next_release_date_kind = str(result.get("release_date_kind") or "catalog")

    result_genres = _catalog_genres(result.get("genres", []), limit=METADATA_GENRE_LIMIT)
    has_genre_series_tags = _result_has_openlibrary_series_tags(result)
    if transient_outage:
        merged_genres = (
            _catalog_genres(normalized_existing_genres + result_genres, limit=METADATA_GENRE_LIMIT)
            if result_genres
            else normalized_existing_genres
        )
    else:
        genre_base = (
            preserved_source_genres
            if "genres" in catalog_provenance_fields and (can_reconcile_catalog_fields or result_genres)
            else normalized_existing_genres
        )
        merged_genres = _catalog_genres(genre_base + result_genres, limit=METADATA_GENRE_LIMIT)
    store_genres = merged_genres != normalized_existing_genres

    existing_author = _text(candidate.get("author"), 300)
    resolved_author_candidate = _text(
        result.get("resolved_author") or result.get("catalog_author"), 300
    )
    store_author = False
    next_author = existing_author
    next_normalized_key = ""
    if (
        _is_unknown_or_missing_author(existing_author)
        and not _is_unknown_or_missing_author(resolved_author_candidate)
    ):
        proposed_key = normalize_key(candidate.get("title", ""), resolved_author_candidate)
        collision = con.execute(
            "SELECT id FROM candidates WHERE normalized_key=? AND id!=?",
            (proposed_key, candidate_id),
        ).fetchone()
        if collision is None:
            store_author = True
            next_author = resolved_author_candidate
            next_normalized_key = proposed_key

    existing_page_count = parse_page_count(candidate.get("page_count"))
    incoming_page_count = parse_page_count(result.get("page_count"))
    store_page_count = bool(
        incoming_page_count is not None and existing_page_count is None
    )
    if store_page_count:
        # The lookup may have waited on the network. Plan and store under
        # one write transaction, using the identity and count as fetched.
        store_page_count = con.execute(
            "SELECT 1 FROM candidates WHERE id=? AND page_count IS ? AND title IS ? "
            "AND author IS ? AND isbn13 IS ? AND isbn10 IS ? AND source_url IS ?",
            (
                candidate_id, candidate.get("page_count"), candidate.get("title"),
                candidate.get("author"), candidate.get("isbn13", ""), candidate.get("isbn10", ""),
                candidate.get("source_url", ""),
            ),
        ).fetchone() is not None
    next_page_count = (
        incoming_page_count if store_page_count else existing_page_count
    )

    cleared_fields: list[str] = []
    if store_description and not next_description and existing_description:
        cleared_fields.append("description")
    if store_cover and not next_cover and existing_cover:
        cleared_fields.append("cover_url")
    if store_release_date and not next_release_date and existing_release_date:
        cleared_fields.append("release_date")
    if store_genres and len(merged_genres) < len(normalized_existing_genres):
        cleared_fields.append("genres")

    catalog_rating = (
        None if _is_unknown_or_missing_author(next_author)
        else rating_snapshot(candidate.get("title", ""), next_author, result)
    )
    return {
        "branch": "accepted",
        "catalog_rating": catalog_rating,
        "effective_status": "accepted",
        "flags": flags,
        "transient_outage": transient_outage,
        "can_reconcile_catalog_fields": can_reconcile_catalog_fields,
        "existing_provider": existing_provider,
        "existing_provider_id": existing_provider_id,
        "catalog_provenance_fields": catalog_provenance_fields,
        "is_catalog_description": is_catalog_description,
        "is_catalog_cover": is_catalog_cover,
        "is_catalog_date": is_catalog_date,
        "description": description,
        "store_description": store_description,
        "next_description": next_description,
        "next_opening_sentence": next_opening_sentence,
        "next_preview_url": next_preview_url,
        "store_cover": store_cover,
        "next_cover": next_cover,
        "store_release_date": store_release_date,
        "next_release_date": next_release_date,
        "next_release_date_kind": next_release_date_kind,
        "result_genres": result_genres,
        "merged_genres": merged_genres,
        "store_genres": store_genres,
        "has_genre_series_tags": has_genre_series_tags,
        "store_author": store_author,
        "next_author": next_author,
        "next_normalized_key": next_normalized_key,
        "store_page_count": store_page_count,
        "next_page_count": next_page_count,
        "any_candidate_change": bool(
            store_description
            or store_cover
            or store_release_date
            or store_genres
            or store_author
            or store_page_count
            or catalog_rating != (prior_quality["catalog_rating"] if prior_quality else None)
        ),
        "cleared_fields": cleared_fields,
    }


def _google_books_outage_retry_status(
    result: Mapping[str, Any],
    flags: list[str] | tuple[str, ...],
) -> str:
    if not any(
        flag in flags
        for flag in (
            "catalog_provider_unavailable",
            "catalog_provider_rate_limited",
            "catalog_primary_unavailable",
        )
    ):
        return ""
    provenance = result.get("metadata_provenance")
    traces = (
        provenance.get("fetch_trace", [])
        if isinstance(provenance, dict)
        else []
    )
    if not isinstance(traces, list):
        return ""
    retry_status = ""
    for trace in traces:
        if not isinstance(trace, dict) or trace.get("provider") != "google_books":
            continue
        trace_status = trace.get("status")
        http_status = trace.get("http_status")
        if trace_status in {
            "rate_limited",
            "server_error",
            "request_error",
            "timeout",
            "provider_unavailable",
        } or (
            isinstance(http_status, int)
            and (http_status in {408, 429} or http_status >= 500)
        ):
            return "google_books_transient"
        if trace_status == "credential_error" or (
            isinstance(http_status, int) and http_status in {400, 401, 403}
        ):
            retry_status = "google_books_error"
    return retry_status


def _google_books_paused_retry_status(result: Mapping[str, Any]) -> str:
    provenance = result.get("metadata_provenance")
    traces = provenance.get("fetch_trace") if isinstance(provenance, dict) else None
    if not isinstance(traces, list):
        return ""
    short_paused = False
    for trace in traces:
        if not isinstance(trace, dict):
            continue
        status = trace.get("status")
        if status == google_books_access.PAUSED_STATUS:
            return google_books_access.PAUSED_RETRY_STATUS
        if status == google_books_access.SHORT_PAUSED_STATUS:
            short_paused = True
    return google_books_access.SHORT_PAUSED_RETRY_STATUS if short_paused else ""


def _google_books_was_paused(result: Mapping[str, Any]) -> bool:
    return bool(_google_books_paused_retry_status(result))


def _store_result(
    con,
    candidate: dict[str, Any],
    result: dict[str, Any],
    *,
    plan: dict[str, Any] | None = None,
) -> bool:
    candidate_id = int(candidate["id"])
    if plan is None:
        plan = _plan_store_result(con, candidate, result)
    flags = plan["flags"]
    audited_at = _utc_audit_timestamp()

    if plan["branch"] == "preserve_accepted_outage":
        preserved_retry_status = _google_books_outage_retry_status(
            result, flags
        ) or _google_books_paused_retry_status(result)
        con.execute(
            """UPDATE candidate_quality SET
                flags_json=?,
                openlibrary_work_id=CASE WHEN openlibrary_work_id!='' THEN openlibrary_work_id ELSE ? END,
                isbn13=CASE WHEN isbn13!='' THEN isbn13 ELSE ? END,
                isbn10=CASE WHEN isbn10!='' THEN isbn10 ELSE ? END,
                isbn_verified=CASE WHEN isbn_verified=1 THEN 1 ELSE ? END,
                metadata_retry_status=CASE WHEN ?!='' THEN ? ELSE metadata_retry_status END,
                audit_version=?,
                audited_at=?,
                updated_at=CURRENT_TIMESTAMP
            WHERE candidate_id=?""",
            (
                json.dumps(flags, separators=(",", ":")),
                str(result.get("openlibrary_work_id", "")),
                str(result.get("isbn13", "")),
                str(result.get("isbn10", "")),
                int(bool(result.get("isbn_verified"))),
                preserved_retry_status,
                preserved_retry_status,
                QUALITY_VERSION,
                audited_at,
                candidate_id,
            ),
        )
        return False

    if plan["branch"] == "non_accepted":
        status = plan["effective_status"]
        quarantine_retry_status = (
            _google_books_outage_retry_status(result, flags)
            or _google_books_paused_retry_status(result)
            if status == "quarantine"
            else ""
        )
        con.execute(
            """INSERT INTO candidate_quality(
                candidate_id,quality_status,quality_score,flags_json,provider,provider_id,
                work_id,openlibrary_work_id,isbn13,isbn10,isbn_verified,title_match,author_match,
                audit_version,metadata_provider,metadata_provider_id,metadata_retry_status,
                audited_at,updated_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,CURRENT_TIMESTAMP)
            ON CONFLICT(candidate_id) DO UPDATE SET
                quality_status=excluded.quality_status,
                catalog_rating=NULL,
                quality_score=excluded.quality_score,
                flags_json=excluded.flags_json,
                provider=excluded.provider,
                provider_id=excluded.provider_id,
                work_id=excluded.work_id,
                openlibrary_work_id=excluded.openlibrary_work_id,
                isbn13=excluded.isbn13,
                isbn10=excluded.isbn10,
                isbn_verified=excluded.isbn_verified,
                title_match=excluded.title_match,
                author_match=excluded.author_match,
                audit_version=excluded.audit_version,
                metadata_provider=excluded.metadata_provider,
                metadata_provider_id=excluded.metadata_provider_id,
                metadata_retry_status=excluded.metadata_retry_status,
                audited_at=excluded.audited_at,
                updated_at=CURRENT_TIMESTAMP""",
            (
                candidate_id,
                status,
                float(result.get("quality_score", 0) or 0),
                json.dumps(flags, separators=(",", ":")),
                str(result.get("provider", "")),
                str(result.get("provider_id", "")),
                str(result.get("work_id", "")),
                str(result.get("openlibrary_work_id", "")),
                str(result.get("isbn13", "")),
                str(result.get("isbn10", "")),
                int(bool(result.get("isbn_verified"))),
                float(result.get("title_match", 0) or 0),
                float(result.get("author_match", 0) or 0),
                QUALITY_VERSION,
                plan["next_metadata_provider"],
                plan["next_metadata_provider_id"],
                quarantine_retry_status,
                audited_at,
            ),
        )
        if status == "rejected" and candidate.get("status") in {"new", "recommended", "hidden"}:
            con.execute(
                "UPDATE candidates SET status='rejected',updated_at=CURRENT_TIMESTAMP WHERE id=?",
                (candidate_id,),
            )
        if (
            plan["clear_description"]
            or plan["clear_cover"]
            or plan["clear_date"]
            or plan["clear_genres"]
        ):
            cleaned_genres_json = json.dumps(
                plan["preserved_source_genres"], ensure_ascii=False, separators=(",", ":")
            )
            con.execute(
                """UPDATE candidates SET
                    description=CASE WHEN ?=1 THEN '' ELSE description END,
                    cover_url=CASE WHEN ?=1 THEN '' ELSE cover_url END,
                    release_date=CASE WHEN ?=1 THEN NULL ELSE release_date END,
                    date_kind=CASE WHEN ?=1 THEN 'unknown' ELSE date_kind END,
                    genres=CASE WHEN ?=1 THEN ? ELSE genres END,
                    updated_at=CURRENT_TIMESTAMP WHERE id=?""",
                (
                    int(plan["clear_description"]),
                    int(plan["clear_cover"]),
                    int(plan["clear_date"]),
                    int(plan["clear_date"]),
                    int(plan["clear_genres"]),
                    cleaned_genres_json,
                    candidate_id,
                ),
            )
        if plan["delete_catalog_provenance"]:
            con.execute(
                "DELETE FROM metadata_field_provenance "
                "WHERE entity_type='candidate' AND entity_id=? "
                "AND provider NOT IN ('source','penguinrandomhouse','user')",
                (candidate_id,),
            )
        return False

    store_description = plan["store_description"]
    next_description = plan["next_description"]
    store_cover = plan["store_cover"]
    next_cover = plan["next_cover"]
    store_release_date = plan["store_release_date"]
    next_release_date = plan["next_release_date"]
    next_release_date_kind = plan["next_release_date_kind"]
    result_genres = plan["result_genres"]
    merged_genres = plan["merged_genres"]
    store_genres = plan["store_genres"]
    has_genre_series_tags = bool(plan.get("has_genre_series_tags"))
    is_catalog_description = plan["is_catalog_description"]
    is_catalog_cover = plan["is_catalog_cover"]
    is_catalog_date = plan["is_catalog_date"]
    catalog_provenance_fields = plan["catalog_provenance_fields"]
    can_reconcile_catalog_fields = plan["can_reconcile_catalog_fields"]
    existing_provider = plan["existing_provider"]
    existing_provider_id = plan["existing_provider_id"]
    description = plan["description"]
    genres_json = json.dumps(merged_genres, ensure_ascii=False, separators=(",", ":"))

    selected_fields = []
    if store_description and next_description:
        selected_fields.append(("description", result.get("description_provider"), result.get("description_provider_id")))
    if (store_genres and result_genres) or has_genre_series_tags:
        selected_fields.append(("genres", result.get("genres_provider"), result.get("genres_provider_id")))
    if store_cover and next_cover:
        selected_fields.append(("cover_url", result.get("cover_provider"), result.get("cover_provider_id")))
    if store_release_date and next_release_date:
        selected_fields.append(("release_date", result.get("release_date_provider"), result.get("release_date_provider_id")))

    if store_description:
        metadata_provider = str(result.get("description_provider") or "") if next_description else ""
        metadata_provider_id = str(result.get("description_provider_id") or "") if next_description else ""
    elif is_catalog_description and description and not plan["transient_outage"]:
        metadata_provider = str(result.get("description_provider") or existing_provider)
        metadata_provider_id = str(result.get("description_provider_id") or existing_provider_id)
    else:
        metadata_provider = existing_provider
        metadata_provider_id = existing_provider_id

    has_primary_fallback_outage = "catalog_primary_unavailable" in flags
    is_transient_outage = int(
        bool(plan["transient_outage"] or has_primary_fallback_outage)
    )
    accepted_retry_status = (
        _google_books_outage_retry_status(result, flags)
        if is_transient_outage
        else ""
    ) or _google_books_paused_retry_status(result)
    initial_checked_at = None if is_transient_outage else audited_at
    initial_metadata_version = (
        "" if is_transient_outage else METADATA_NORMALIZATION_VERSION
    )
    con.execute(
        """INSERT INTO candidate_quality(
            candidate_id,quality_status,quality_score,flags_json,provider,provider_id,
            work_id,openlibrary_work_id,isbn13,isbn10,isbn_verified,title_match,author_match,
            audit_version,metadata_provider,metadata_provider_id,metadata_retry_status,
            metadata_checked_at,metadata_version,catalog_rating,ddc,lcc,
            opening_sentence,preview_url,audited_at,updated_at
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,CURRENT_TIMESTAMP)
        ON CONFLICT(candidate_id) DO UPDATE SET
            quality_status=excluded.quality_status,
            catalog_rating=excluded.catalog_rating,
            ddc=COALESCE(excluded.ddc, candidate_quality.ddc),
            lcc=COALESCE(excluded.lcc, candidate_quality.lcc),
            opening_sentence=CASE
                WHEN excluded.opening_sentence!='' THEN excluded.opening_sentence
                ELSE candidate_quality.opening_sentence
            END,
            preview_url=CASE
                WHEN excluded.preview_url!='' THEN excluded.preview_url
                ELSE candidate_quality.preview_url
            END,
            quality_score=excluded.quality_score,
            flags_json=excluded.flags_json,
            provider=excluded.provider,
            provider_id=excluded.provider_id,
            work_id=excluded.work_id,
            openlibrary_work_id=CASE
                WHEN excluded.openlibrary_work_id!='' THEN excluded.openlibrary_work_id
                WHEN ?=1 OR excluded.flags_json LIKE '%catalog_provider_unavailable%' THEN candidate_quality.openlibrary_work_id
                ELSE ''
            END,
            isbn13=CASE
                WHEN excluded.flags_json LIKE '%"identifier_mismatch"%' THEN excluded.isbn13
                WHEN excluded.isbn13!='' OR ?=0 THEN excluded.isbn13
                ELSE candidate_quality.isbn13
            END,
            isbn10=CASE
                WHEN excluded.flags_json LIKE '%"identifier_mismatch"%' THEN excluded.isbn10
                WHEN excluded.isbn10!='' OR ?=0 THEN excluded.isbn10
                ELSE candidate_quality.isbn10
            END,
            isbn_verified=CASE
                WHEN excluded.isbn_verified=1 THEN 1
                WHEN excluded.flags_json LIKE '%"identifier_mismatch"%' THEN excluded.isbn_verified
                WHEN ?=1 AND (
                    (excluded.isbn13='' AND candidate_quality.isbn13!='')
                    OR (excluded.isbn10='' AND candidate_quality.isbn10!='')
                ) THEN candidate_quality.isbn_verified
                ELSE excluded.isbn_verified
            END,
            title_match=excluded.title_match,
            author_match=excluded.author_match,
            audit_version=excluded.audit_version,
            metadata_provider=excluded.metadata_provider,
            metadata_provider_id=excluded.metadata_provider_id,
            metadata_retry_status=CASE
                WHEN excluded.metadata_retry_status!='' THEN excluded.metadata_retry_status
                WHEN ?=0 AND candidate_quality.metadata_retry_status IN ('google_books_transient','google_books_error','google_books_paused','google_books_rate_limited') THEN ''
                ELSE candidate_quality.metadata_retry_status
            END,
            metadata_checked_at=CASE
                WHEN ?=1 THEN candidate_quality.metadata_checked_at
                ELSE COALESCE(candidate_quality.metadata_checked_at, excluded.metadata_checked_at)
            END,
            metadata_version=CASE
                WHEN ?=1 THEN candidate_quality.metadata_version
                WHEN candidate_quality.metadata_version!='' THEN candidate_quality.metadata_version
                ELSE excluded.metadata_version
            END,
            audited_at=excluded.audited_at,
            updated_at=CURRENT_TIMESTAMP""",
        (
            candidate_id,
            "accepted",
            float(result.get("quality_score", 0) or 0),
            json.dumps(flags, separators=(",", ":")),
            str(result.get("provider", "")),
            str(result.get("provider_id", "")),
            str(result.get("work_id", "")),
            str(result.get("openlibrary_work_id", "")),
            str(result.get("isbn13", "")),
            str(result.get("isbn10", "")),
            int(bool(result.get("isbn_verified"))),
            float(result.get("title_match", 0) or 0),
            float(result.get("author_match", 0) or 0),
            QUALITY_VERSION,
            metadata_provider,
            metadata_provider_id,
            accepted_retry_status,
            initial_checked_at,
            initial_metadata_version,
            plan["catalog_rating"],
            normalize_ddc(result.get("ddc")),
            normalize_lcc(result.get("lcc")),
            plan["next_opening_sentence"],
            plan["next_preview_url"],
            audited_at,
            is_transient_outage,
            is_transient_outage,
            is_transient_outage,
            is_transient_outage,
            is_transient_outage,
            is_transient_outage,
            is_transient_outage,
        ),
    )

    any_candidate_change = plan["any_candidate_change"]
    store_author = bool(plan.get("store_author"))
    next_author = str(plan.get("next_author") or candidate.get("author") or "")
    next_normalized_key = str(plan.get("next_normalized_key") or "")
    store_page_count = bool(plan.get("store_page_count"))
    next_page_count = plan.get("next_page_count")
    if any_candidate_change:
        con.execute(
            """UPDATE candidates SET
                author=CASE WHEN ?=1 THEN ? ELSE author END,
                normalized_key=CASE WHEN ?=1 THEN ? ELSE normalized_key END,
                description=CASE WHEN ?=1 THEN ? ELSE description END,
                cover_url=CASE WHEN ?=1 THEN ? ELSE cover_url END,
                release_date=CASE WHEN ?=1 THEN ? ELSE release_date END,
                date_kind=CASE WHEN ?=1 THEN ? ELSE date_kind END,
                genres=CASE WHEN ?=1 THEN ? ELSE genres END,
                page_count=CASE WHEN ?=1 THEN ? ELSE page_count END,
                updated_at=CURRENT_TIMESTAMP WHERE id=?""",
            (
                int(store_author), next_author,
                int(store_author), next_normalized_key,
                int(store_description), next_description,
                int(store_cover), next_cover,
                int(store_release_date), next_release_date,
                int(store_release_date), next_release_date_kind,
                int(store_genres), genres_json,
                int(store_page_count), next_page_count,
                candidate_id,
            ),
        )

    provenance_refresh_fields = set()
    if store_description or (is_catalog_description and can_reconcile_catalog_fields):
        provenance_refresh_fields.add("description")
    if (
        store_genres
        or (has_genre_series_tags and not plan["transient_outage"])
        or ("genres" in catalog_provenance_fields and can_reconcile_catalog_fields)
    ):
        provenance_refresh_fields.add("genres")
    if store_cover or (is_catalog_cover and can_reconcile_catalog_fields):
        provenance_refresh_fields.add("cover_url")
    if store_release_date or (is_catalog_date and can_reconcile_catalog_fields):
        provenance_refresh_fields.add("release_date")

    result_cover_provider = str(result.get("cover_provider") or "").strip().lower()
    result_has_catalog_cover = bool(
        result.get("cover_url")
        and result_cover_provider
        and result_cover_provider not in {"source", "penguinrandomhouse"}
    )
    purge_stale_source_cover = bool(
        (store_cover and next_cover and result_has_catalog_cover)
        or (
            "cover_url" in catalog_provenance_fields
            and not is_transient_outage
            and result_has_catalog_cover
            and str(candidate.get("cover_url") or "") == str(result.get("cover_url") or "")
        )
    )
    if purge_stale_source_cover:
        con.execute(
            "DELETE FROM metadata_field_provenance "
            "WHERE entity_type='candidate' AND entity_id=? AND field='cover_url' "
            "AND provider='source'",
            (candidate_id,),
        )

    for field in provenance_refresh_fields:
        con.execute(
            "DELETE FROM metadata_field_provenance "
            "WHERE entity_type='candidate' AND entity_id=? AND field=? "
            "AND provider NOT IN ('source','penguinrandomhouse','user')",
            (candidate_id, field),
        )

    field_provider_keys = {
        "description": ("description_provider", "description_provider_id"),
        "genres": ("genres_provider", "genres_provider_id"),
        "cover_url": ("cover_provider", "cover_provider_id"),
        "release_date": ("release_date_provider", "release_date_provider_id"),
    }
    provenance_fields_to_write = list(selected_fields)
    if can_reconcile_catalog_fields:
        existing_selected = {field for field, _, _ in provenance_fields_to_write}
        if "description" in provenance_refresh_fields and next_description and is_catalog_description and "description" not in existing_selected:
            provenance_fields_to_write.append(("description", result.get("description_provider"), result.get("description_provider_id")))
        if "genres" in provenance_refresh_fields and (result_genres or has_genre_series_tags) and "genres" not in existing_selected:
            provenance_fields_to_write.append(("genres", result.get("genres_provider"), result.get("genres_provider_id")))
        if "cover_url" in provenance_refresh_fields and next_cover and is_catalog_cover and "cover_url" not in existing_selected:
            provenance_fields_to_write.append(("cover_url", result.get("cover_provider"), result.get("cover_provider_id")))
        if "release_date" in provenance_refresh_fields and next_release_date and is_catalog_date and "release_date" not in existing_selected:
            provenance_fields_to_write.append(("release_date", result.get("release_date_provider"), result.get("release_date_provider_id")))

    for field, provider, provider_id in provenance_fields_to_write:
        provider_key, provider_id_key = field_provider_keys[field]
        persist_metadata_field_provenance(
            con,
            "candidate",
            candidate_id,
            field,
            result,
            default_provider=str(provider or result.get(provider_key) or ""),
            default_provider_id=str(provider_id or result.get(provider_id_key) or ""),
            default_confidence=float(result.get("quality_score", 0) or 0),
        )
    return any_candidate_change


_HIDDEN_USER_DISMISSAL_GUARD_SQL = f"""
NOT EXISTS (
    SELECT 1 FROM feedback f
    WHERE f.candidate_id = c.id
      AND {feedback_active_sql('f')}
      AND f.action IN ('reject', 'maybe_later', 'dnf')
      AND f.id = (
          SELECT MAX(f2.id) FROM feedback f2
          WHERE f2.candidate_id = c.id
            AND {feedback_active_sql('f2')}
      )
)
AND NOT EXISTS (
    SELECT 1 FROM recommendation_events e
    WHERE e.candidate_id = c.id
      AND e.event_type IN ('reject', 'maybe_later', 'dnf')
      AND {event_not_undone_feedback_sql('e', 'ef')}
      AND e.id = (
          SELECT MAX(e2.id) FROM recommendation_events e2
          WHERE e2.candidate_id = c.id
            AND {event_not_undone_feedback_sql('e2', 'ef2')}
      )
)
"""


def _parse_quality_flags(raw_flags: object) -> set[str]:
    return set(_parse_flags_list(raw_flags))


def intrinsic_local_rejection_flags(candidate: Mapping[str, Any]) -> list[str]:
    """Return deterministic local defects that unconditionally reject a candidate without network lookup."""

    cand_dict = dict(candidate)
    flags = local_flags(cand_dict)
    if not flags:
        return []
    source_isbn13, source_isbn10 = isbn_parts_from_source(
        [cand_dict.get("isbn13"), cand_dict.get("isbn10"), cand_dict.get("isbn")],
        str(cand_dict.get("source_url") or ""),
    )
    rejection_flags = _LOCAL_REJECTION_FLAGS | {"empty_title_tokens", "invalid_source_url"}
    if source_isbn13 or source_isbn10:
        rejection_flags = rejection_flags - {"missing_author", "unknown_author"}
    return [flag for flag in flags if flag in rejection_flags]


def is_intrinsically_rejected_candidate(
    candidate: Mapping[str, Any],
    *,
    check_local_defects: bool = False,
) -> bool:
    """Return whether ``candidate`` carries an intrinsic catalog or local rejection."""

    cand_dict = dict(candidate)
    quality_status = str(cand_dict.get("quality_status") or "").strip().casefold()
    if quality_status == "rejected":
        return True
    if check_local_defects and intrinsic_local_rejection_flags(cand_dict):
        return True
    return False


def with_read_candidate_isbns(
    index: ReadIdentityIndex, connection=None
) -> ReadIdentityIndex:
    """Extend discovery filters without changing imported history or its metadata."""
    if not index.match_keys:
        return index
    if connection is not None:
        # Reduced audit snapshots can omit verification or mismatch evidence.
        columns = {col[1] for col in connection.execute("PRAGMA table_info(candidate_quality)")}
        if not {"isbn_verified", "flags_json", "isbn13", "isbn10"} <= columns:
            return index
    # Goodreads widgets omit ISBNs. Only borrow verified identifiers from
    # catalog entries independently matched to a current read by title/author.
    sql = """
        SELECT c.title,c.author,q.isbn13,q.isbn10,q.flags_json
        FROM candidates c JOIN candidate_quality q ON q.candidate_id=c.id
        WHERE c.status='read' AND q.quality_status='accepted' AND q.isbn_verified=1
    """
    candidates = connection.execute(sql) if connection is not None else rows(sql)
    keys: set[tuple[str, ...]] = set()
    for candidate in candidates:
        if _raw_isbn_disqualified(candidate):
            continue
        # A prefix or title-only fallback is too weak to infer an ISBN.
        exact, _ = book_row_exact_and_prefix_match_keys(
            {"title": candidate["title"], "author": candidate["author"]}
        )
        if exact & index.exact_match_keys:
            keys.update(_isbn_match_keys(candidate))
    if not keys:
        return index
    return replace(
        index,
        match_keys=index.match_keys.union(keys),
        exact_match_keys=index.exact_match_keys.union(keys),
    )


def _projected_verified_identity_row(item: Mapping[str, Any]) -> dict[str, Any]:
    """Project row identity fields while stripping unaccepted or contradicted identifiers."""

    projected = dict(item)
    if (
        ("isbn" in projected or "isbn10" in projected or "isbn13" in projected)
        and _raw_isbn_disqualified(projected)
    ):
        for key in ("isbn", "isbn10", "isbn13"):
            projected.pop(key, None)
    quality_status = str(projected.get("quality_status") or "").strip().casefold()
    if quality_status and quality_status != "accepted":
        for key in (
            "quality_openlibrary_work_id",
            "quality_work_id",
            "quality_provider",
            "quality_provider_id",
            "quality_isbn13",
            "quality_isbn10",
            "quality_isbn_verified",
            "quality_audit_version",
        ):
            projected.pop(key, None)
    return projected


def is_eligible_decision_row(item: Mapping[str, Any]) -> bool:
    """Return whether an active passed or deferred row may suppress alternate editions."""

    row_dict = dict(item)
    quality_status = str(row_dict.get("quality_status") or "").strip().casefold()
    if quality_status in {"rejected", "quarantine"}:
        return False
    if _parse_quality_flags(row_dict.get("flags_json")) & _DISQUALIFYING_DECISION_FLAGS:
        return False
    if local_flags(row_dict):
        return False
    derivatives, foreign_languages = catalog_edition_markers(row_dict.get("title"))
    if derivatives or foreign_languages:
        return False
    if _non_latin_scripts(row_dict.get("title")) or _non_latin_scripts(row_dict.get("author")):
        return False
    return True


def _quality_identity_projection(
    connection=None, *, include_flags: bool = False
) -> str:
    if connection is None:
        base = (
            "q.quality_status AS quality_status,"
            "q.openlibrary_work_id AS quality_openlibrary_work_id,"
            "q.work_id AS quality_work_id,q.provider AS quality_provider,"
            "q.provider_id AS quality_provider_id,"
            "q.isbn13 AS quality_isbn13,q.isbn10 AS quality_isbn10,"
            "COALESCE(q.isbn_verified,0) AS quality_isbn_verified,"
            "q.audit_version AS quality_audit_version"
        )
        return f"{base},q.flags_json AS flags_json" if include_flags else base

    available = {
        str(col[1])
        for col in connection.execute("PRAGMA table_info(candidate_quality)").fetchall()
    }
    ol_expr = "q.openlibrary_work_id" if "openlibrary_work_id" in available else "''"
    provider_id_expr = "q.provider_id" if "provider_id" in available else "''"
    verified_expr = (
        "COALESCE(q.isbn_verified,0)" if "isbn_verified" in available else "NULL"
    )
    version_expr = "q.audit_version" if "audit_version" in available else "''"
    base = (
        f"q.quality_status AS quality_status,"
        f"{ol_expr} AS quality_openlibrary_work_id,"
        f"q.work_id AS quality_work_id,q.provider AS quality_provider,"
        f"{provider_id_expr} AS quality_provider_id,"
        f"q.isbn13 AS quality_isbn13,q.isbn10 AS quality_isbn10,"
        f"{verified_expr} AS quality_isbn_verified,"
        f"{version_expr} AS quality_audit_version"
    )
    if include_flags:
        flags_expr = "q.flags_json" if "flags_json" in available else "'[]'"
        return f"{base},{flags_expr} AS flags_json"
    return base


_DECISION_IDENTITY_CACHE_MAX_ENTRIES = 8
_DECISION_IDENTITY_CACHE: OrderedDict[
    tuple[str, bytes], WorkIdentityIndex
] = OrderedDict()
_DECISION_IDENTITY_CACHE_LOCK = threading.Lock()


def active_decision_identity_index(
    connection=None,
    *,
    precomputed_keys: (
        Mapping[int, tuple[set[tuple[str, ...]], set[tuple[str, ...]]]] | None
    ) = None,
) -> WorkIdentityIndex:
    """Build a two-tier work index of active passed and deferred reader decisions."""

    fetch = (
        (
            lambda sql, values=(): [
                dict(item) for item in connection.execute(sql, values).fetchall()
            ]
        )
        if connection is not None
        else rows
    )
    decision_projection = _quality_identity_projection(connection, include_flags=True)
    restore_projection = _quality_identity_projection(connection, include_flags=True)
    latest_feedback_expr = (
        "COALESCE((SELECT f.id FROM feedback f "
        f"WHERE f.candidate_id=c.id AND {feedback_active_sql('f')} "
        "ORDER BY f.id DESC LIMIT 1), 0) AS latest_feedback_id"
    )
    decision_rows = fetch(
        "SELECT c.id,c.title,c.author,c.source_url,c.isbn13,c.isbn10,c.genres,c.status,"
        f"{decision_projection},{latest_feedback_expr} "
        "FROM candidates c "
        "LEFT JOIN candidate_quality q ON q.candidate_id=c.id "
        "WHERE c.status IN ('maybe_later', 'dnf') "
        "OR (c.status='rejected' AND ("
        "("
        "SELECT f.action FROM feedback f "
        f"WHERE f.candidate_id=c.id AND {feedback_active_sql('f')} "
        "ORDER BY f.id DESC LIMIT 1"
        ")='reject' "
        "OR ("
        f"NOT EXISTS (SELECT 1 FROM feedback f WHERE f.candidate_id=c.id AND {feedback_active_sql('f')}) "
        "AND ("
        "SELECT e.event_type FROM recommendation_events e "
        f"WHERE e.candidate_id=c.id AND {event_not_undone_feedback_sql('e', 'ef')} "
        "ORDER BY e.id DESC LIMIT 1"
        ")='reject'"
        ")"
        "))"
    )
    if not decision_rows:
        return WorkIdentityIndex()

    restored_rows = fetch(
        "SELECT c.id,c.title,c.author,c.source_url,c.isbn13,c.isbn10,c.status,"
        f"{restore_projection},{latest_feedback_expr} "
        "FROM candidates c "
        "LEFT JOIN candidate_quality q ON q.candidate_id=c.id "
        "WHERE (c.status IN ('recommended', 'new') "
        f"OR (c.status='hidden' AND {_HIDDEN_USER_DISMISSAL_GUARD_SQL})) AND ("
        "SELECT f.action FROM feedback f "
        f"WHERE f.candidate_id=c.id AND {feedback_active_sql('f')} "
        "ORDER BY f.id DESC LIMIT 1"
        ")='restore'"
    )
    fingerprint = hashlib.sha256(
        json.dumps(
            (decision_rows, restored_rows),
            separators=(",", ":"),
            sort_keys=True,
            default=str,
        ).encode()
    ).digest()
    cache_key = (str(profile_database_path().resolve()), fingerprint)
    with _DECISION_IDENTITY_CACHE_LOCK:
        cached = _DECISION_IDENTITY_CACHE.get(cache_key)
        if cached is not None:
            _DECISION_IDENTITY_CACHE.move_to_end(cache_key)
            return cached.copy()

    projected_restores = [
        (
            restore_fid,
            book_row_exact_and_prefix_match_keys(_projected_verified_identity_row(rrow)),
        )
        for rrow in restored_rows
        if (restore_fid := int(rrow.get("latest_feedback_id") or 0)) > 0
    ]

    index = WorkIdentityIndex()
    for drow in decision_rows:
        if not is_eligible_decision_row(drow):
            continue
        cid = int(drow["id"])
        quality_status = str(drow.get("quality_status") or "").strip().casefold()
        if (
            precomputed_keys is not None
            and quality_status == "accepted"
            and cid in precomputed_keys
        ):
            d_exact, d_prefix = precomputed_keys[cid]
        else:
            d_exact, d_prefix = book_row_exact_and_prefix_match_keys(
                _projected_verified_identity_row(drow)
            )
        decision_feedback_id = int(drow.get("latest_feedback_id") or 0)
        if projected_restores and any(
            restore_fid > decision_feedback_id
            and bool((d_exact & (r_exact | r_prefix)) or (d_prefix & r_exact))
            for restore_fid, (r_exact, r_prefix) in projected_restores
        ):
            continue
        index.add_keys(d_exact, d_prefix)

    with _DECISION_IDENTITY_CACHE_LOCK:
        _DECISION_IDENTITY_CACHE[cache_key] = index.copy()
        _DECISION_IDENTITY_CACHE.move_to_end(cache_key)
        while len(_DECISION_IDENTITY_CACHE) > _DECISION_IDENTITY_CACHE_MAX_ENTRIES:
            _DECISION_IDENTITY_CACHE.popitem(last=False)
    return index


active_decision_identity_lookup = active_decision_identity_index


def suppressed_shelf_identity_index(connection=None) -> WorkIdentityIndex:
    """Build a two-tier work index of imported currently-reading and did-not-finish shelf items."""

    sql = (
        "SELECT title, author, additional_authors, isbn, openlibrary_work_id "
        "FROM goodreads_shelf_items "
        "WHERE shelf IN ('currently-reading', 'did-not-finish')"
    )
    try:
        shelf_rows = (
            [dict(item) for item in connection.execute(sql).fetchall()]
            if connection is not None
            else rows(sql)
        )
    except sqlite3.OperationalError as exc:
        if "no such table: goodreads_shelf_items" not in str(exc).casefold():
            raise
        return WorkIdentityIndex()
    return WorkIdentityIndex.from_items(shelf_rows)


def recover_stale_hidden_candidates(
    con,
    *,
    currently_reading_index: WorkIdentityIndex | None = None,
) -> int:
    """Reset stale hidden rows that no longer match active shelf, read, shortlist, decision, or duplicate state."""

    from .ingestion import (
        has_candidate_sources_table,
        read_identity_rows_with_current_verified_work_ids,
        resolve_eligible_candidate_sources,
    )

    quality_projection = _quality_identity_projection(con, include_flags=True)
    hidden_rows = con.execute(
        f"""SELECT c.id, c.title, c.author, c.source_url, c.isbn13, c.isbn10, c.genres,
        CASE WHEN q.candidate_id IS NOT NULL THEN 1 ELSE 0 END AS has_quality_row,
        {quality_projection}
        FROM candidates c
        LEFT JOIN candidate_quality q ON q.candidate_id = c.id
        WHERE c.status = 'hidden'
          AND {_HIDDEN_USER_DISMISSAL_GUARD_SQL}"""
    ).fetchall()
    if not hidden_rows:
        return 0

    if currently_reading_index is None:
        shelf_rows: list[dict[str, Any]] = []
        try:
            shelf_rows = [
                dict(srow)
                for srow in con.execute(
                    "SELECT shelf, title, author, additional_authors, isbn, openlibrary_work_id "
                    "FROM goodreads_shelf_items WHERE shelf IN ('currently-reading', 'did-not-finish')"
                ).fetchall()
            ]
        except sqlite3.OperationalError as exc:
            if "no such table: goodreads_shelf_items" not in str(exc).casefold():
                raise
        currently_reading_index = WorkIdentityIndex.from_items(shelf_rows)

    read_rows = [dict(item) for item in con.execute("SELECT * FROM reads").fetchall()]
    try:
        read_metadata_rows = [
            dict(item)
            for item in con.execute(
                "SELECT read_id,verified_work_id,identity_provider,identity_provider_id,identity_hash "
                "FROM read_metadata WHERE verified_work_id!=''"
            ).fetchall()
        ]
    except sqlite3.OperationalError as exc:
        if "no such table: read_metadata" not in str(exc).casefold():
            raise
        read_metadata_rows = []
    read_index = ReadIdentityIndex.from_reads(
        read_identity_rows_with_current_verified_work_ids(
            read_rows, read_metadata_rows
        ),
        allow_unknown_author_read_title_wildcards=False,
    )
    read_index = with_read_candidate_isbns(read_index, con)

    shortlist_projection = _quality_identity_projection(con, include_flags=True)
    shortlist_where = candidate_on_shortlist_sql(con, "c")
    shortlisted_index = WorkIdentityIndex()
    for srow in con.execute(
        f"""SELECT c.title,c.author,c.isbn13,c.isbn10,c.source_url,
        {shortlist_projection}
        FROM candidates c
        LEFT JOIN candidate_quality q ON q.candidate_id=c.id
        WHERE {shortlist_where}"""
    ).fetchall():
        projected_srow = _projected_verified_identity_row(srow)
        s_keys = book_row_exact_and_prefix_match_keys(projected_srow)
        if not read_index.matches(projected_srow, candidate_keys=s_keys):
            shortlisted_index.add_keys(*s_keys)

    decision_index = active_decision_identity_index(con)

    has_cs = has_candidate_sources_table(con)
    cs_enabled_clause = (
        "OR EXISTS ("
        "SELECT 1 FROM candidate_sources cs JOIN sources s2 ON s2.id=cs.source_id "
        "WHERE cs.candidate_id=c.id AND s2.enabled=1"
        ")"
        if has_cs
        else ""
    )
    active_rows = [
        dict(arow)
        for arow in con.execute(
            f"""SELECT c.id,c.title,c.author,c.isbn13,c.isbn10,c.source_url,c.source_id,c.genres,
            {shortlist_projection}
            FROM candidates c
            JOIN candidate_quality q ON q.candidate_id=c.id
            LEFT JOIN sources s ON s.id=c.source_id
            WHERE c.status IN ('new','recommended')
              AND q.quality_status='accepted'
              AND (COALESCE(s.enabled, 0)=1 {cs_enabled_clause})"""
        ).fetchall()
    ]
    eligible_active_ids = set(
        resolve_eligible_candidate_sources(active_rows, con=con)
    )
    active_winner_index = WorkIdentityIndex()
    for arow in active_rows:
        if int(arow["id"]) not in eligible_active_ids:
            continue
        projected_arow = _projected_verified_identity_row(arow)
        a_exact, a_prefix = book_row_exact_and_prefix_match_keys(projected_arow)
        if (
            currently_reading_index.matches_keys(a_exact, a_prefix)
            or read_index.matches(projected_arow, candidate_keys=(a_exact, a_prefix))
            or shortlisted_index.matches_keys(a_exact, a_prefix)
            or decision_index.matches_keys(a_exact, a_prefix)
        ):
            continue
        active_winner_index.add_keys(a_exact, a_prefix)

    recoverable_ids: list[int] = []
    rejected_status_updates: list[tuple[int]] = []
    quality_rejection_updates: list[tuple[int, str]] = []
    quality_flag_updates: list[tuple[str, int]] = []
    seen_recovered = WorkIdentityIndex()

    for hrow in hidden_rows:
        cid = int(hrow["id"])
        local_reject = intrinsic_local_rejection_flags(hrow)
        if (
            str(hrow["quality_status"] or "").strip().casefold() == "rejected"
            or local_reject
        ):
            rejected_status_updates.append((cid,))
            merged_flags = [
                flag
                for flag in _parse_flags_list(hrow["flags_json"])
                if flag not in DYNAMIC_OVERLAP_FLAGS
            ]
            for flag in local_reject:
                if flag not in merged_flags:
                    merged_flags.append(flag)
            encoded = json.dumps(merged_flags, separators=(",", ":"))
            if str(hrow["quality_status"] or "").strip().casefold() != "rejected":
                quality_rejection_updates.append((cid, encoded))
            elif int(hrow["has_quality_row"] or 0) == 1 and encoded != str(hrow["flags_json"] or "[]"):
                quality_flag_updates.append((encoded, cid))
            continue

        projected_hrow = _projected_verified_identity_row(hrow)
        exact_keys, prefix_keys = book_row_exact_and_prefix_match_keys(projected_hrow)
        if (
            currently_reading_index.matches_keys(exact_keys, prefix_keys)
            or read_index.matches(projected_hrow, candidate_keys=(exact_keys, prefix_keys))
            or shortlisted_index.matches_keys(exact_keys, prefix_keys)
            or decision_index.matches_keys(exact_keys, prefix_keys)
            or active_winner_index.matches_keys(exact_keys, prefix_keys)
            or seen_recovered.matches_keys(exact_keys, prefix_keys)
        ):
            continue

        seen_recovered.add_keys(exact_keys, prefix_keys)
        recoverable_ids.append(cid)
        if int(hrow["has_quality_row"] or 0) == 1:
            next_flags = _strip_dynamic_flags(hrow["flags_json"])
            if next_flags != str(hrow["flags_json"] or "[]"):
                quality_flag_updates.append((next_flags, cid))

    if rejected_status_updates:
        con.executemany(
            "UPDATE candidates SET status='rejected', score=0, explanation='[]', score_batch_id=NULL, "
            "updated_at=CURRENT_TIMESTAMP WHERE id=? AND status='hidden'",
            rejected_status_updates,
        )
    if quality_rejection_updates:
        con.executemany(
            "INSERT INTO candidate_quality("
            "candidate_id, quality_status, quality_score, flags_json, updated_at"
            ") VALUES(?, 'rejected', 0, ?, CURRENT_TIMESTAMP) "
            "ON CONFLICT(candidate_id) DO UPDATE SET "
            "quality_status='rejected', quality_score=0, "
            "flags_json=excluded.flags_json, updated_at=CURRENT_TIMESTAMP",
            quality_rejection_updates,
        )
    if recoverable_ids:
        con.executemany(
            "UPDATE candidates SET status='new', score=0, explanation='[]', score_batch_id=NULL, "
            "updated_at=CURRENT_TIMESTAMP WHERE id=? AND status='hidden'",
            ((cid,) for cid in recoverable_ids),
        )
    if quality_flag_updates:
        con.executemany(
            "UPDATE candidate_quality SET flags_json=?, updated_at=CURRENT_TIMESTAMP WHERE candidate_id=?",
            quality_flag_updates,
        )
    return len(recoverable_ids)


def requeue_falsely_rejected_local_derivatives(con) -> int:
    """Requeue candidates previously rejected solely by broad local study_guide/unofficial_companion regexes."""

    candidate_rows = con.execute(
        f"""SELECT c.id, c.title, c.author, c.source_url, c.isbn13, c.isbn10, c.genres,
        q.flags_json
        FROM candidates c
        JOIN candidate_quality q ON q.candidate_id = c.id
        WHERE c.status = 'rejected'
          AND q.quality_status = 'rejected'
          AND COALESCE(q.provider, '') = ''
          AND (q.flags_json LIKE '%study_guide%' OR q.flags_json LIKE '%unofficial_companion%')
          AND {_HIDDEN_USER_DISMISSAL_GUARD_SQL}"""
    ).fetchall()
    if not candidate_rows:
        return 0
    requeue_ids: list[int] = []
    for item in candidate_rows:
        item_dict = dict(item)
        existing_flags = _parse_quality_flags(item_dict.get("flags_json"))
        if not (existing_flags & {"study_guide", "unofficial_companion"}):
            continue
        if intrinsic_local_rejection_flags(item_dict):
            continue
        requeue_ids.append(int(item_dict["id"]))
    if not requeue_ids:
        return 0
    con.executemany(
        "UPDATE candidates SET status='new', score=0, explanation='[]', score_batch_id=NULL, "
        "updated_at=CURRENT_TIMESTAMP WHERE id=? AND status='rejected'",
        ((cid,) for cid in requeue_ids),
    )
    con.executemany(
        "UPDATE candidate_quality SET quality_status='pending', flags_json='[]', "
        "updated_at=CURRENT_TIMESTAMP WHERE candidate_id=? AND quality_status='rejected'",
        ((cid,) for cid in requeue_ids),
    )
    return len(requeue_ids)


def _dedupe_checkpoint(step: int = 0, *, interval: int = _DEDUPE_YIELD_INTERVAL) -> None:
    if step == 0 or step % interval == 0:
        _verify_active_write_context()
        verify_restore_fence(for_write=True)
        if step > 0:
            time.sleep(0)


def _dedupe_and_hide(
    con,
    *,
    scoped_ids: set[int] | None = None,
    target_work_index: WorkIdentityIndex | None = None,
    unhidden_ids_out: set[int] | None = None,
    target_read_index: ReadIdentityIndex | None = None,
    promoted_ids_out: list[int] | None = None,
) -> int:
    """Suppress read/shortlist overlaps and duplicate editions in status='hidden' and restore newly eligible rows."""

    _dedupe_checkpoint()
    has_target_scope = target_work_index is not None or target_read_index is not None

    def matches_target_scope(projected_row: Mapping[str, Any]) -> bool:
        if target_work_index is not None and target_work_index.matches(projected_row):
            return True
        if target_read_index is not None and target_read_index.matches(projected_row):
            return True
        return False
    changed = 0
    if not has_target_scope and scoped_ids is None:
        changed += requeue_falsely_rejected_local_derivatives(con)
    candidate_status_updates: list[tuple[int]] = []
    rejected_status_updates: list[tuple[int]] = []
    promoted_ids: list[int] = []
    reset_to_new_ids: list[int] = []
    quality_flag_updates: list[tuple[str, int]] = []
    quality_rejection_updates: list[tuple[int, str]] = []
    legacy_recovered_rows: list[tuple[str, int]] = []
    legacy_hidden_dup_ids: list[int] = []

    def hide_candidate(item, flag: str | None = None) -> None:
        nonlocal changed
        cid = int(item["id"])
        has_q = int(item["has_quality_row"] or 0) == 1
        if str(item["status"]) != "hidden":
            candidate_status_updates.append((cid,))
            changed += 1
        if not has_q:
            return
        if flag is not None:
            next_flags = _merge_dynamic_flag(item["flags_json"], flag)
            if next_flags != str(item["flags_json"] or "[]"):
                quality_flag_updates.append((next_flags, cid))
        else:
            cleaned = json.dumps(
                [
                    existing
                    for existing in _parse_flags_list(item["flags_json"])
                    if existing not in {"read_overlap", "shortlisted_overlap"}
                ],
                separators=(",", ":"),
            )
            if cleaned != str(item["flags_json"] or "[]"):
                quality_flag_updates.append((cleaned, cid))

    from .ingestion import (
        has_candidate_sources_table,
        read_identity_rows_with_current_verified_work_ids,
        resolve_eligible_candidate_sources,
    )

    promote_enabled_checked_candidates(con)
    has_cs = has_candidate_sources_table(con)
    has_source_expr = (
        "CASE WHEN s.id IS NOT NULL OR EXISTS ("
        "SELECT 1 FROM candidate_sources cs JOIN sources s2 ON s2.id=cs.source_id "
        "WHERE cs.candidate_id=c.id"
        ") THEN 1 ELSE 0 END"
        if has_cs
        else "CASE WHEN s.id IS NOT NULL THEN 1 ELSE 0 END"
    )
    source_enabled_expr = (
        "CASE WHEN s.enabled=1 OR EXISTS ("
        "SELECT 1 FROM candidate_sources cs JOIN sources s2 ON s2.id=cs.source_id "
        "WHERE cs.candidate_id=c.id AND s2.enabled=1"
        ") THEN 1 ELSE 0 END"
        if has_cs
        else "CASE WHEN s.enabled=1 THEN 1 ELSE 0 END"
    )
    quality_projection = _quality_identity_projection(con, include_flags=True)

    pool_cursor = con.execute(
        f"""SELECT c.id,c.title,c.author,c.description,c.cover_url,c.score,
        c.status,c.source_id,c.isbn13,c.isbn10,c.source_url,c.genres,
        {has_source_expr} AS has_source,
        {source_enabled_expr} AS source_enabled,
        CASE WHEN q.candidate_id IS NOT NULL THEN 1 ELSE 0 END AS has_quality_row,
        q.quality_score,
        {quality_projection}
        FROM candidates c
        LEFT JOIN candidate_quality q ON q.candidate_id=c.id
        LEFT JOIN sources s ON s.id=c.source_id
        WHERE (c.status IN ('new','recommended') AND q.candidate_id IS NOT NULL)
           OR (c.status='hidden' AND {_HIDDEN_USER_DISMISSAL_GUARD_SQL})"""
    )
    pool: list[Any] = []
    if hasattr(pool_cursor, "fetchmany"):
        while True:
            chunk_rows = pool_cursor.fetchmany(256)
            if not chunk_rows:
                break
            if pool:
                _dedupe_checkpoint(len(pool), interval=1)
            pool.extend(chunk_rows)
    else:
        pool = pool_cursor.fetchall()

    legacy_recoverable_rejected = con.execute(
        f"""SELECT c.id,c.title,c.author,c.description,c.cover_url,c.score,
        c.status,c.source_id,c.isbn13,c.isbn10,c.source_url,c.genres,
        {has_source_expr} AS has_source,
        {source_enabled_expr} AS source_enabled,
        1 AS has_quality_row,
        q.quality_score,
        {quality_projection}
        FROM candidates c
        JOIN candidate_quality q ON q.candidate_id=c.id
        LEFT JOIN sources s ON s.id=c.source_id
        WHERE c.status='rejected'
          AND q.quality_status='rejected'
          AND q.flags_json IN ('["duplicate_identity"]','["shortlisted_overlap"]')
          AND {has_source_expr}=1
          AND {_HIDDEN_USER_DISMISSAL_GUARD_SQL}"""
    ).fetchall()

    read_rows = [dict(item) for item in con.execute("SELECT * FROM reads").fetchall()]
    try:
        read_metadata_rows = [
            dict(item)
            for item in con.execute(
                "SELECT read_id,verified_work_id,identity_provider,identity_provider_id,identity_hash "
                "FROM read_metadata WHERE verified_work_id!=''"
            ).fetchall()
        ]
    except sqlite3.OperationalError as exc:
        if "no such table: read_metadata" not in str(exc).casefold():
            raise
        read_metadata_rows = []
    read_index = ReadIdentityIndex.from_reads(
        read_identity_rows_with_current_verified_work_ids(
            read_rows, read_metadata_rows
        ),
        allow_unknown_author_read_title_wildcards=False,
    )
    read_index = with_read_candidate_isbns(read_index, con)
    _dedupe_checkpoint(
        len(read_rows) if len(read_rows) >= _DEDUPE_YIELD_INTERVAL else 0,
        interval=1,
    )
    if read_rows:
        rejected_without_read_overlap = con.execute(
            f"""SELECT c.id,c.title,c.author,c.isbn13,c.isbn10,c.source_url,
            {quality_projection}
            FROM candidates c
            JOIN candidate_quality q ON q.candidate_id=c.id
            WHERE c.status='rejected' AND q.quality_status='rejected'
            AND q.flags_json NOT LIKE '%"read_overlap"%'"""
        ).fetchall()
        flag_updates: list[tuple[str, int]] = []
        for rej_idx, item in enumerate(rejected_without_read_overlap):
            _dedupe_checkpoint(rej_idx)
            projected_rej = _projected_verified_identity_row(item)
            if has_target_scope and (
                int(item["id"]) not in (scoped_ids or set())
                and not matches_target_scope(projected_rej)
            ):
                continue
            if not read_index.matches(projected_rej):
                continue
            merged_flags = _parse_flags_list(item["flags_json"])
            if "read_overlap" not in merged_flags:
                merged_flags.append("read_overlap")
                flag_updates.append(
                    (json.dumps(merged_flags, separators=(",", ":")), int(item["id"]))
                )
        if flag_updates:
            _dedupe_checkpoint()
            con.executemany(
                "UPDATE candidate_quality SET flags_json=?,updated_at=CURRENT_TIMESTAMP "
                "WHERE candidate_id=?",
                flag_updates,
            )

    if has_target_scope:
        effective_scoped = scoped_ids or set()
        scoped_pool = []
        for scope_idx, item in enumerate(pool):
            _dedupe_checkpoint(scope_idx)
            if int(item["id"]) in effective_scoped or matches_target_scope(
                _projected_verified_identity_row(item)
            ):
                scoped_pool.append(item)
        pool = scoped_pool
        scoped_legacy = []
        for leg_scope_idx, raw_item in enumerate(legacy_recoverable_rejected):
            _dedupe_checkpoint(leg_scope_idx)
            if int(raw_item["id"]) in effective_scoped or matches_target_scope(
                {**dict(raw_item), "quality_status": "accepted"}
            ):
                scoped_legacy.append(raw_item)
        legacy_recoverable_rejected = scoped_legacy

    if not pool and not legacy_recoverable_rejected:
        return 0

    combined_source_rows = (*pool, *legacy_recoverable_rejected)
    eligible_source_ids: set[int] = set()
    for src_batch_start in range(0, len(combined_source_rows), 400):
        if src_batch_start > 0:
            _dedupe_checkpoint(src_batch_start, interval=1)
        batch_slice = combined_source_rows[src_batch_start : src_batch_start + 400]
        source_batch_dicts: list[dict[str, Any]] = []
        for src_idx, raw_src_item in enumerate(batch_slice):
            _dedupe_checkpoint(src_idx)
            source_batch_dicts.append(dict(raw_src_item))
        eligible_source_ids.update(
            resolve_eligible_candidate_sources(
                source_batch_dicts,
                con=con,
            )
        )
    del combined_source_rows
    _dedupe_checkpoint(
        len(pool) + len(legacy_recoverable_rejected)
        if (len(pool) + len(legacy_recoverable_rejected)) >= _DEDUPE_YIELD_INTERVAL
        else 0,
        interval=1,
    )

    def reject_intrinsically_invalid_candidate(item, local_reject_flags: list[str]) -> None:
        nonlocal changed
        cid = int(item["id"])
        if str(item["status"]) != "rejected":
            rejected_status_updates.append((cid,))
            changed += 1
        merged_flags = [
            flag
            for flag in _parse_flags_list(item["flags_json"])
            if flag not in DYNAMIC_OVERLAP_FLAGS
        ]
        for flag in local_reject_flags:
            if flag not in merged_flags:
                merged_flags.append(flag)
        if read_rows and read_index.matches(_projected_verified_identity_row(item)):
            if "read_overlap" not in merged_flags:
                merged_flags.append("read_overlap")
        encoded = json.dumps(merged_flags, separators=(",", ":"))
        if str(item["quality_status"] or "").strip().casefold() != "rejected":
            quality_rejection_updates.append((cid, encoded))
        elif int(item["has_quality_row"] or 0) == 1 and encoded != str(item["flags_json"] or "[]"):
            quality_flag_updates.append((encoded, cid))

    def restore_candidate(item) -> None:
        nonlocal changed
        cid = int(item["id"])
        was_hidden = str(item["status"]) == "hidden"
        if was_hidden:
            if (
                str(item["quality_status"] or "") == "accepted"
                and cid in eligible_source_ids
                and float(item["score"] or 0) > 0
            ):
                promoted_ids.append(cid)
            else:
                reset_to_new_ids.append(cid)
            changed += 1
        if int(item["has_quality_row"] or 0) == 1:
            next_flags = _strip_dynamic_flags(item["flags_json"])
            if next_flags != str(item["flags_json"] or "[]"):
                quality_flag_updates.append((next_flags, cid))

    shortlist_projection = _quality_identity_projection(con, include_flags=True)
    shortlist_where = candidate_on_shortlist_sql(con, "c")
    shortlisted_index = WorkIdentityIndex()
    for srow_idx, srow in enumerate(
        con.execute(
            f"""SELECT c.title,c.author,c.isbn13,c.isbn10,c.source_url,
            {shortlist_projection}
            FROM candidates c
            LEFT JOIN candidate_quality q ON q.candidate_id=c.id
            WHERE {shortlist_where}"""
        ).fetchall()
    ):
        _dedupe_checkpoint(srow_idx)
        projected_srow = _projected_verified_identity_row(srow)
        s_keys = book_row_exact_and_prefix_match_keys(projected_srow)
        if not read_index.matches(projected_srow, candidate_keys=s_keys):
            shortlisted_index.add_keys(*s_keys)

    dismissed_work_index = active_decision_identity_index(con)
    if pool or legacy_recoverable_rejected:
        currently_reading_index = suppressed_shelf_identity_index(con)
    else:
        currently_reading_index = WorkIdentityIndex()
    _dedupe_checkpoint()

    eligible: list[tuple[Any, tuple[set[tuple[str, ...]], set[tuple[str, ...]]]]] = []
    for pool_idx, item in enumerate(pool):
        _dedupe_checkpoint(pool_idx)
        is_hidden = str(item["status"]) == "hidden"
        local_reject = intrinsic_local_rejection_flags(item) if is_hidden else []
        if (
            str(item["quality_status"] or "").strip().casefold() == "rejected"
            or local_reject
        ):
            reject_intrinsically_invalid_candidate(item, local_reject)
            continue

        projected_item = _projected_verified_identity_row(item)
        exact_keys, prefix_keys = book_row_exact_and_prefix_match_keys(projected_item)
        cand_keys = (exact_keys, prefix_keys)
        if read_index.matches(projected_item, candidate_keys=cand_keys):
            hide_candidate(item, "read_overlap")
            continue
        if shortlisted_index.matches_keys(exact_keys, prefix_keys):
            hide_candidate(item, "shortlisted_overlap")
            continue
        if dismissed_work_index.matches_keys(exact_keys, prefix_keys):
            if is_hidden:
                hide_candidate(item, None)
            continue
        if currently_reading_index.matches_keys(exact_keys, prefix_keys):
            hide_candidate(item, None)
            continue
        eligible.append((item, cand_keys))

    legacy_recoverable_by_id: dict[int, dict[str, Any]] = {}
    eligible_legacy_recoverable: list[
        tuple[dict[str, Any], tuple[set[tuple[str, ...]], set[tuple[str, ...]]]]
    ] = []
    for rec_idx, raw_item in enumerate(legacy_recoverable_rejected):
        _dedupe_checkpoint(rec_idx)
        item_dict = dict(raw_item)
        if local_flags(item_dict):
            continue
        derivatives, foreign_languages = catalog_edition_markers(item_dict.get("title"))
        if derivatives or foreign_languages:
            continue
        if _non_latin_scripts(item_dict.get("title")) or _non_latin_scripts(
            item_dict.get("author")
        ):
            continue
        accepted_projection = {**item_dict, "quality_status": "accepted"}
        rec_exact, rec_prefix = book_row_exact_and_prefix_match_keys(accepted_projection)
        rec_keys = (rec_exact, rec_prefix)
        if (
            read_index.matches(accepted_projection, candidate_keys=rec_keys)
            or shortlisted_index.matches_keys(rec_exact, rec_prefix)
            or dismissed_work_index.matches_keys(rec_exact, rec_prefix)
            or currently_reading_index.matches_keys(rec_exact, rec_prefix)
        ):
            continue
        cid = int(item_dict["id"])
        legacy_recoverable_by_id[cid] = item_dict
        eligible_legacy_recoverable.append((item_dict, rec_keys))

    accepted_sourced: list[
        tuple[Any, tuple[set[tuple[str, ...]], set[tuple[str, ...]]]]
    ] = []
    other_eligible: list[Any] = []
    for part_idx, (item, cand_keys) in enumerate(eligible):
        _dedupe_checkpoint(part_idx)
        if str(item["quality_status"]) == "accepted" and int(item["has_source"] or 0) == 1:
            accepted_sourced.append((item, cand_keys))
        else:
            other_eligible.append(item)

    keyed_ordered: list[
        tuple[
            tuple[int, int, float, int, int, float, int],
            tuple[Any, tuple[set[tuple[str, ...]], set[tuple[str, ...]]]],
        ]
    ] = []
    for rank_idx, pair in enumerate((*accepted_sourced, *eligible_legacy_recoverable)):
        _dedupe_checkpoint(rank_idx)
        row_item = pair[0]
        cid = int(row_item["id"])
        keyed_ordered.append(
            (
                (
                    -int(cid in eligible_source_ids),
                    -int(row_item["source_enabled"] or 0),
                    -float(row_item["quality_score"] or 0),
                    -int(bool(row_item["description"])),
                    -int(bool(row_item["cover_url"])),
                    -float(row_item["score"] or 0),
                    cid,
                ),
                pair,
            )
        )
    keyed_ordered.sort(key=lambda entry: entry[0])
    if len(keyed_ordered) >= _DEDUPE_YIELD_INTERVAL:
        _dedupe_checkpoint(len(keyed_ordered), interval=1)

    seen_index = WorkIdentityIndex()
    for ord_idx, (_rank_key, (item, (exact_keys, prefix_keys))) in enumerate(keyed_ordered):
        _dedupe_checkpoint(ord_idx)
        cid = int(item["id"])
        if seen_index.matches_keys(exact_keys, prefix_keys):
            if cid in legacy_recoverable_by_id:
                legacy_hidden_dup_ids.append(cid)
            else:
                hide_candidate(item, "duplicate_identity")
            continue
        seen_index.add_keys(exact_keys, prefix_keys)
        if cid in legacy_recoverable_by_id:
            restored_status = (
                "recommended"
                if float(item.get("score") or 0) > 0 and cid in eligible_source_ids
                else "new"
            )
            legacy_recovered_rows.append((restored_status, cid))
            changed += 1
        else:
            restore_candidate(item)

    for oth_idx, item in enumerate(other_eligible):
        _dedupe_checkpoint(oth_idx)
        restore_candidate(item)

    _dedupe_checkpoint()
    if candidate_status_updates:
        _verify_active_write_context()
        con.executemany(
            "UPDATE candidates SET status='hidden',updated_at=CURRENT_TIMESTAMP WHERE id=?",
            candidate_status_updates,
        )
    if rejected_status_updates:
        _verify_active_write_context()
        con.executemany(
            "UPDATE candidates SET status='rejected',score=0,explanation='[]',score_batch_id=NULL,"
            "updated_at=CURRENT_TIMESTAMP WHERE id=?",
            rejected_status_updates,
        )
    if promoted_ids:
        _verify_active_write_context()
        con.executemany(
            "UPDATE candidates SET status='recommended',score_batch_id=NULL,"
            "updated_at=CURRENT_TIMESTAMP WHERE id=?",
            ((cid,) for cid in promoted_ids),
        )
    if reset_to_new_ids:
        _verify_active_write_context()
        con.executemany(
            "UPDATE candidates SET status='new',score=0,explanation='[]',score_batch_id=NULL,"
            "updated_at=CURRENT_TIMESTAMP WHERE id=?",
            ((cid,) for cid in reset_to_new_ids),
        )
    if quality_rejection_updates:
        _verify_active_write_context()
        con.executemany(
            "INSERT INTO candidate_quality("
            "candidate_id,quality_status,quality_score,flags_json,updated_at"
            ") VALUES(?,'rejected',0,?,CURRENT_TIMESTAMP) "
            "ON CONFLICT(candidate_id) DO UPDATE SET "
            "quality_status='rejected',quality_score=0,"
            "flags_json=excluded.flags_json,updated_at=CURRENT_TIMESTAMP",
            quality_rejection_updates,
        )
    if quality_flag_updates:
        _verify_active_write_context()
        con.executemany(
            "UPDATE candidate_quality SET flags_json=?,updated_at=CURRENT_TIMESTAMP WHERE candidate_id=?",
            quality_flag_updates,
        )
    if legacy_hidden_dup_ids:
        _verify_active_write_context()
        encoded_dup_flag = json.dumps(["duplicate_identity"], separators=(",", ":"))
        con.executemany(
            "UPDATE candidates SET status='hidden',updated_at=CURRENT_TIMESTAMP WHERE id=?",
            ((cid,) for cid in legacy_hidden_dup_ids),
        )
        _verify_active_write_context()
        con.executemany(
            "UPDATE candidate_quality SET quality_status='accepted',flags_json=?,"
            "updated_at=CURRENT_TIMESTAMP WHERE candidate_id=?",
            ((encoded_dup_flag, cid) for cid in legacy_hidden_dup_ids),
        )
        changed += len(legacy_hidden_dup_ids)
    if legacy_recovered_rows:
        _verify_active_write_context()
        con.executemany(
            "UPDATE candidates SET status=?,score_batch_id=NULL,updated_at=CURRENT_TIMESTAMP WHERE id=?",
            legacy_recovered_rows,
        )
        _verify_active_write_context()
        con.executemany(
            "UPDATE candidate_quality SET quality_status='accepted',flags_json='[]',"
            "updated_at=CURRENT_TIMESTAMP WHERE candidate_id=?",
            ((cid,) for _status, cid in legacy_recovered_rows),
        )
    _dedupe_checkpoint()
    if unhidden_ids_out is not None:
        unhidden_ids_out.update(promoted_ids)
        unhidden_ids_out.update(reset_to_new_ids)
        unhidden_ids_out.update(cid for _status, cid in legacy_recovered_rows)
    if promoted_ids_out is not None:
        seen_promoted = set(promoted_ids_out)
        for cid in (
            *promoted_ids,
            *(
                rec_cid
                for rec_status, rec_cid in legacy_recovered_rows
                if rec_status == "recommended" or rec_cid in eligible_source_ids
            ),
        ):
            if cid not in seen_promoted:
                seen_promoted.add(cid)
                promoted_ids_out.append(cid)
    return changed


def reconcile_reenabled_sources(
    con: sqlite3.Connection,
    source_ids: Iterable[int],
) -> int:
    """Recompute primary source attribution and hidden-candidate state for re-enabled sources."""

    unique_ids = sorted({int(source_id) for source_id in source_ids})
    if not unique_ids:
        return 0
    for source_id in unique_ids:
        recompute_candidate_sources(con, source_id=source_id)
    return reconcile_hidden_candidates(con)


def reconcile_hidden_candidates(
    con,
    *,
    candidate_ids: Iterable[int] | None = None,
    extra_work_rows: Iterable[Mapping[str, Any]] | None = None,
    read_identities: Iterable[Mapping[str, Any]] | None = None,
    unhidden_ids_out: set[int] | None = None,
    promoted_ids_out: list[int] | None = None,
) -> int:
    """Reconcile reversible overlap/duplicate suppression against current reader and source state."""

    if candidate_ids is None and extra_work_rows is None and read_identities is None:
        return _dedupe_and_hide(
            con, unhidden_ids_out=unhidden_ids_out, promoted_ids_out=promoted_ids_out
        )

    scoped_ids = {int(cid) for cid in (candidate_ids or ())}
    extra_rows = [dict(item) for item in (extra_work_rows or ())]
    supplied_reads = [dict(rrow) for rrow in (read_identities or ()) if rrow]
    if not scoped_ids and not extra_rows and not supplied_reads:
        return 0

    target_rows = []
    if scoped_ids:
        placeholders = ",".join("?" for _ in scoped_ids)
        projection = _quality_identity_projection(con, include_flags=True)
        target_rows = con.execute(
            f"""SELECT c.id,c.title,c.author,c.status,c.isbn13,c.isbn10,c.source_url,
            {projection}
            FROM candidates c
            LEFT JOIN candidate_quality q ON q.candidate_id=c.id
            WHERE c.id IN ({placeholders})""",
            tuple(scoped_ids),
        ).fetchall()
    if not target_rows and not extra_rows and not supplied_reads:
        return 0

    target_work_index = WorkIdentityIndex()
    for erow in extra_rows:
        target_work_index.add(erow)
    scoped_read_rows: list[dict[str, Any]] = []
    for rrow in supplied_reads:
        target_work_index.add(rrow)
        scoped_read_rows.append(rrow)

    read_target_candidates: list[dict[str, Any]] = []
    for trow in target_rows:
        trow_dict = dict(trow)
        projected_trow = _projected_verified_identity_row(trow_dict)
        target_work_index.add(projected_trow)
        if str(trow_dict.get("quality_status") or "").strip().casefold() == "rejected" and str(
            trow_dict.get("flags_json") or ""
        ) in ('["duplicate_identity"]', '["shortlisted_overlap"]'):
            target_work_index.add({**trow_dict, "quality_status": "accepted"})
        if str(trow_dict.get("status") or "") == "read":
            read_target_candidates.append(projected_trow)

    if read_target_candidates:
        from .ingestion import read_identity_rows_with_current_verified_work_ids

        all_reads = [
            dict(rrow) for rrow in con.execute("SELECT * FROM reads").fetchall()
        ]
        if all_reads:
            try:
                rm_rows = [
                    dict(mrow)
                    for mrow in con.execute(
                        "SELECT read_id,verified_work_id,identity_provider,"
                        "identity_provider_id,identity_hash "
                        "FROM read_metadata WHERE verified_work_id!=''"
                    ).fetchall()
                ]
            except sqlite3.OperationalError as exc:
                if "no such table: read_metadata" not in str(exc).casefold():
                    raise
                rm_rows = []
            cand_keys_list = [
                (cand, book_row_exact_and_prefix_match_keys(cand))
                for cand in read_target_candidates
            ]
            for enriched_read in read_identity_rows_with_current_verified_work_ids(
                all_reads, rm_rows
            ):
                single_read_index = ReadIdentityIndex.from_reads(
                    [enriched_read],
                    allow_unknown_author_read_title_wildcards=False,
                )
                if any(
                    single_read_index.matches(cand, candidate_keys=ckeys)
                    for cand, ckeys in cand_keys_list
                ):
                    target_work_index.add(enriched_read)
                    scoped_read_rows.append(enriched_read)

    target_read_index = (
        ReadIdentityIndex.from_reads(
            scoped_read_rows,
            allow_unknown_author_read_title_wildcards=False,
        )
        if scoped_read_rows
        else None
    )
    return _dedupe_and_hide(
        con,
        scoped_ids=scoped_ids,
        target_work_index=target_work_index,
        unhidden_ids_out=unhidden_ids_out,
        target_read_index=target_read_index,
        promoted_ids_out=promoted_ids_out,
    )


async def _checkpoint_audit_stage(*, for_write: bool = True) -> None:
    """Yield to the event loop and enforce cancellation, claim, and restore fencing."""

    await asyncio.sleep(0)
    verify_restore_fence(for_write=for_write)
    if for_write:
        verify_active_job_claim()


@contextmanager
def _audit_write_transaction():
    """Open BEGIN IMMEDIATE fenced against restore epoch and active job claim when present."""

    if active_job_claim() is not None:
        with fenced_write_transaction() as con:
            yield con
    else:
        with transaction() as con:
            yield con


def _count_audit_candidates_stage(
    *,
    include_quarantined: bool = False,
    quarantine_before: str | None = None,
    audited_before: str | None = None,
) -> tuple[int, dict[str, int]]:
    verify_restore_fence()
    with connect() as con:
        verify_connection_restore_fence(con)
        due_total, breakdown = _due_candidate_quality_breakdown(
            include_quarantined=include_quarantined,
            quarantine_before=quarantine_before,
            audited_before=audited_before,
            con=con,
        )
        verify_connection_restore_fence(con)
    return due_total, breakdown


def _select_audit_candidates_stage(
    *,
    only_pending: bool,
    retry_quarantined: bool,
    limit: int | None,
    quarantine_before: str | None,
    audited_before: str | None,
    dry_run: bool,
) -> tuple[list[dict[str, Any]], str]:
    for_write = not dry_run
    verify_restore_fence(for_write=for_write)
    if for_write:
        verify_active_job_claim()
    with connect() as con:
        verify_connection_restore_fence(con, for_write=for_write)
        if for_write:
            verify_active_job_claim(con)
        if only_pending or retry_quarantined:
            candidates = candidate_quality_audit_candidates(
                limit=limit if limit is not None else QUALITY_AUDIT_BATCH_SIZE,
                include_quarantined=retry_quarantined,
                quarantine_before=quarantine_before,
                audited_before=audited_before,
                con=con,
            )
        else:
            candidates = full_quality_audit_candidates(
                limit=limit,
                audited_before=audited_before,
                con=con,
            )
        if candidates:
            google_books_api_key, _source = google_books_access.effective_api_key(
                con if private_setting is _DEFAULT_PRIVATE_SETTING else None,
                read_setting=private_setting,
            )
        else:
            google_books_api_key = ""
        verify_connection_restore_fence(con, for_write=for_write)
        if for_write:
            verify_active_job_claim(con)
    return candidates, google_books_api_key


def _empty_audit_dedupe_stage(*, job_id: str | None = None) -> int:
    verify_restore_fence(for_write=True)
    verify_active_job_claim()
    with _audit_write_transaction() as con:
        deduped = _dedupe_and_hide(con)
        _verify_active_write_context()
        update_job_progress(1.0, job_id=job_id, con=con)
    return deduped


def _plan_dry_run_subbatch_stage(
    chunk: list[dict[str, Any]],
    chunk_results: list[dict[str, Any]],
) -> tuple[dict[str, int], int, int]:
    verify_restore_fence()
    batch_counts = {"accepted": 0, "quarantine": 0, "rejected": 0}
    batch_would_enrich = 0
    batch_would_clear = 0
    with connect() as con:
        verify_connection_restore_fence(con)
        for idx, (candidate, result) in enumerate(zip(chunk, chunk_results)):
            if idx:
                verify_restore_fence()
                time.sleep(0)
            plan = _plan_store_result(con, candidate, result)
            eff_status = plan["effective_status"]
            batch_counts[eff_status] = batch_counts.get(eff_status, 0) + 1
            if plan["any_candidate_change"]:
                batch_would_enrich += 1
            if plan["cleared_fields"]:
                batch_would_clear += 1
        verify_connection_restore_fence(con)
    return batch_counts, batch_would_enrich, batch_would_clear


def _persist_audit_subbatch_stage(
    chunk: list[dict[str, Any]],
    chunk_results: list[dict[str, Any]],
    *,
    audited_after_chunk: int,
    total_selected: int,
    job_id: str | None = None,
) -> tuple[dict[str, int], int, int]:
    verify_restore_fence(for_write=True)
    verify_active_job_claim()
    batch_counts = {"accepted": 0, "quarantine": 0, "rejected": 0}
    batch_status_changed = 0
    batch_enriched = 0
    with _audit_write_transaction() as con:
        for idx, (candidate, result) in enumerate(zip(chunk, chunk_results)):
            _verify_active_write_context()
            verify_restore_fence(for_write=True)
            if idx:
                time.sleep(0)
            plan = _plan_store_result(con, candidate, result)
            eff_status = plan["effective_status"]
            batch_counts[eff_status] = batch_counts.get(eff_status, 0) + 1
            previous_quality_status = str(
                candidate.get("_existing_quality_status")
                or candidate.get("_quality_status")
                or "pending"
            )
            previous_candidate_status = str(candidate.get("status") or "new")
            if eff_status != previous_quality_status or (
                eff_status == "rejected"
                and previous_candidate_status in {"new", "recommended"}
            ):
                batch_status_changed += 1
            if _store_result(con, candidate, result, plan=plan):
                batch_enriched += 1
        _verify_active_write_context()
        update_job_progress(
            audited_after_chunk / total_selected, job_id=job_id, con=con
        )
    return batch_counts, batch_status_changed, batch_enriched


def _requeue_falsely_rejected_local_derivatives_stage() -> int:
    verify_restore_fence(for_write=True)
    verify_active_job_claim()
    with _audit_write_transaction() as con:
        return requeue_falsely_rejected_local_derivatives(con)


def _dedupe_audit_candidates_stage() -> int:
    verify_restore_fence(for_write=True)
    verify_active_job_claim()
    with _audit_write_transaction() as con:
        return _dedupe_and_hide(con)


def _count_remaining_audit_candidates_stage(
    *,
    include_quarantined: bool = False,
    quarantine_before: str | None = None,
    audited_before: str | None = None,
    for_write: bool = False,
) -> int:
    verify_restore_fence(for_write=for_write)
    if for_write:
        verify_active_job_claim()
    with connect() as con:
        verify_connection_restore_fence(con, for_write=for_write)
        if for_write:
            verify_active_job_claim(con)
        total = count_candidate_quality_audit_candidates(
            include_quarantined=include_quarantined,
            quarantine_before=quarantine_before,
            audited_before=audited_before,
            con=con,
        )
        verify_connection_restore_fence(con, for_write=for_write)
        if for_write:
            verify_active_job_claim(con)
    return total


@fenced_async
async def audit_candidates(
    *,
    only_pending: bool = False,
    limit: int | None = None,
    dry_run: bool = False,
    count_only: bool = False,
    retry_quarantined: bool = False,
    quarantine_before: str | None = None,
    audited_before: str | None = None,
    max_duration_seconds: float | None = None,
    progress_callback: Callable[[dict[str, Any]], None] | None = None,
    job_id: str | None = None,
    stop: Any = None,
    include_remaining: bool = True,
) -> dict[str, Any]:
    """Audit and enrich candidates in checkpointed 10-row sub-batches."""

    effective_quarantine_before = (
        quarantine_before
        if quarantine_before is not None
        else (_utc_audit_timestamp() if retry_quarantined else None)
    )

    if count_only:
        due_total, breakdown = await asyncio.to_thread(
            lambda: _count_audit_candidates_stage(
                include_quarantined=retry_quarantined,
                quarantine_before=effective_quarantine_before,
                audited_before=audited_before,
            )
        )
        await _checkpoint_audit_stage(for_write=False)
        if only_pending:
            effective_limit = (
                max(1, min(int(limit), QUALITY_AUDIT_BATCH_SIZE))
                if limit is not None
                else QUALITY_AUDIT_BATCH_SIZE
            )
            selected_count = min(due_total, effective_limit)
        else:
            selected_count = (
                min(due_total, max(1, int(limit))) if limit is not None else due_total
            )
        remaining_count = max(0, due_total - selected_count)
        return {
            "count_only": True,
            "dry_run": True,
            "only_pending": only_pending,
            "retry_quarantined": retry_quarantined,
            "due": due_total,
            "selected": selected_count,
            "remaining": remaining_count,
            "breakdown": breakdown,
            "audited": 0,
            "accepted": 0,
            "quarantine": 0,
            "rejected": 0,
            "deduped": 0,
            "enriched": 0,
            "quality_version": QUALITY_VERSION,
        }

    for_write = not dry_run
    if for_write:
        await run_fenced_write_stage(_requeue_falsely_rejected_local_derivatives_stage)
    candidates, google_books_api_key = await asyncio.to_thread(
        lambda: _select_audit_candidates_stage(
            only_pending=only_pending,
            retry_quarantined=retry_quarantined,
            limit=limit,
            quarantine_before=effective_quarantine_before,
            audited_before=audited_before,
            dry_run=dry_run,
        )
    )
    await _checkpoint_audit_stage(for_write=for_write)

    if not candidates:
        if dry_run:
            return {
                "dry_run": True,
                "audited": 0,
                "accepted": 0,
                "quarantine": 0,
                "rejected": 0,
                "deduped": 0,
                "enriched": 0,
                "would_enrich": 0,
                "would_clear": 0,
                "remaining": 0,
                "timed_out": False,
                "elapsed_seconds": 0.0,
                "quality_version": QUALITY_VERSION,
            }
        deduped = await run_fenced_write_stage(
            _empty_audit_dedupe_stage,
            job_id=job_id,
        )
        return {
            "audited": 0,
            "accepted": 0,
            "quarantine": 0,
            "rejected": 0,
            "deduped": deduped,
            "enriched": 0,
            "status_changed": deduped,
            "remaining": 0,
            "timed_out": False,
            "elapsed_seconds": 0.0,
            "quality_version": QUALITY_VERSION,
        }

    effective_max_duration: float | None
    if max_duration_seconds is not None:
        effective_max_duration = max(0.0, float(max_duration_seconds))
    elif only_pending or retry_quarantined:
        effective_max_duration = QUALITY_AUDIT_TIME_BUDGET_SECONDS
    else:
        effective_max_duration = None

    started_at = _audit_monotonic()
    semaphore = asyncio.Semaphore(CATALOG_CONCURRENCY)
    cache: dict[tuple[str, ...], asyncio.Task[dict[str, Any] | None]] = {}
    rate_limited_providers: set[str] = set()
    counts = {"accepted": 0, "quarantine": 0, "rejected": 0}
    enriched = 0
    deduped = 0
    status_changed = 0
    would_enrich = 0
    would_clear = 0
    audited_count = 0
    timed_out = False
    stopped = False
    total_selected = len(candidates)

    async with metadata_client() as client:
        async def run(candidate):
            async with semaphore:
                return await _audit_one(
                    candidate,
                    client,
                    cache,
                    google_books_api_key,
                    rate_limited_providers=rate_limited_providers,
                )

        for start in range(0, total_selected, QUALITY_AUDIT_SUBBATCH_SIZE):
            if audited_count > 0 and current_job_stop_requested(stop):
                stopped = True
                break
            if (
                start > 0
                and effective_max_duration is not None
                and (_audit_monotonic() - started_at) >= effective_max_duration
            ):
                timed_out = True
                break
            chunk = candidates[start : start + QUALITY_AUDIT_SUBBATCH_SIZE]
            chunk_results = await asyncio.gather(*(run(candidate) for candidate in chunk))
            await _checkpoint_audit_stage(for_write=for_write)
            if dry_run:
                (
                    batch_counts,
                    batch_would_enrich,
                    batch_would_clear,
                ) = await asyncio.to_thread(
                    _plan_dry_run_subbatch_stage,
                    chunk,
                    chunk_results,
                )
                for key, value in batch_counts.items():
                    counts[key] = counts.get(key, 0) + value
                would_enrich += batch_would_enrich
                would_clear += batch_would_clear
                audited_count += len(chunk)
            else:
                (
                    batch_counts,
                    batch_status_changed,
                    batch_enriched,
                ) = await run_fenced_write_stage(
                    _persist_audit_subbatch_stage,
                    chunk,
                    chunk_results,
                    audited_after_chunk=audited_count + len(chunk),
                    total_selected=total_selected,
                    job_id=job_id,
                )
                for key, value in batch_counts.items():
                    counts[key] = counts.get(key, 0) + value
                status_changed += batch_status_changed
                enriched += batch_enriched
                audited_count += len(chunk)

            elapsed_so_far = max(0.0, _audit_monotonic() - started_at)
            snapshot = {
                "audited": audited_count,
                "selected": total_selected,
                "accepted": counts["accepted"],
                "quarantine": counts["quarantine"],
                "rejected": counts["rejected"],
                "enriched": would_enrich if dry_run else enriched,
                "elapsed_seconds": round(elapsed_so_far, 3),
                "dry_run": dry_run,
            }
            if progress_callback is not None:
                progress_callback(snapshot)
            LOGGER.info(
                "Candidate quality audit progress: %d/%d audited (accepted=%d quarantine=%d rejected=%d elapsed=%.2fs dry_run=%s)",
                audited_count,
                total_selected,
                counts["accepted"],
                counts["quarantine"],
                counts["rejected"],
                elapsed_so_far,
                dry_run,
            )
            await _checkpoint_audit_stage(for_write=for_write)
            if audited_count < total_selected and current_job_stop_requested(stop):
                stopped = True
                break

    elapsed = round(max(0.0, _audit_monotonic() - started_at), 3)
    if dry_run:
        if only_pending or retry_quarantined:
            await _checkpoint_audit_stage(for_write=False)
            due_total = await asyncio.to_thread(
                lambda: _count_remaining_audit_candidates_stage(
                    include_quarantined=retry_quarantined,
                    quarantine_before=effective_quarantine_before,
                    audited_before=audited_before,
                    for_write=False,
                )
            )
        else:
            due_total = total_selected
        return {
            "dry_run": True,
            "audited": audited_count,
            **counts,
            "deduped": 0,
            "enriched": 0,
            "would_enrich": would_enrich,
            "would_clear": would_clear,
            "remaining": max(0, due_total - audited_count),
            "timed_out": timed_out,
            "elapsed_seconds": elapsed,
            "quality_version": QUALITY_VERSION,
        }

    if audited_count > 0:
        await _checkpoint_audit_stage(for_write=True)
        deduped = await run_fenced_write_stage(_dedupe_audit_candidates_stage)
        status_changed += deduped
    if include_remaining and (only_pending or retry_quarantined):
        await _checkpoint_audit_stage(for_write=True)
        remaining = await asyncio.to_thread(
            lambda: _count_remaining_audit_candidates_stage(
                include_quarantined=retry_quarantined,
                quarantine_before=effective_quarantine_before,
                audited_before=audited_before,
                for_write=True,
            )
        )
    else:
        remaining = 0
    report: dict[str, Any] = {
        "audited": audited_count,
        **counts,
        "deduped": deduped,
        "enriched": enriched,
        "status_changed": status_changed,
        "remaining": remaining,
        "timed_out": timed_out,
        "elapsed_seconds": elapsed,
        "quality_version": QUALITY_VERSION,
    }
    if stopped:
        report["stopped"] = True
    return report


def _save_sweep_settings(con, values: dict[str, str]) -> None:
    upsert_settings(values, connection=con)


def _load_sweep_settings(con=None) -> dict[str, str]:
    keys = (
        QUALITY_SWEEP_MODE_KEY,
        QUALITY_SWEEP_STARTED_AT_KEY,
        QUALITY_SWEEP_ACTIVE_KEY,
        QUALITY_SWEEP_COMPLETED_AT_KEY,
        QUALITY_RETRY_QUARANTINED_BEFORE_KEY,
        QUALITY_RECOVERY_MANUAL_KEY,
    )
    placeholders = ",".join("?" for _ in keys)
    return {
        item["key"]: str(item["value"] or "")
        for item in _query_rows(
            con,
            f"SELECT key,value FROM settings WHERE key IN ({placeholders})",
            keys,
        )
    }


def configure_candidate_quality_sweep(
    mode: str | None = None,
    *,
    retry: bool = False,
    compute_remaining: bool = True,
) -> dict[str, Any]:
    """Persist sweep state in settings and queue a deduplicated manual audit job."""

    with transaction() as con:
        stored = _load_sweep_settings(con)
        stored_mode = (
            "full" if stored.get(QUALITY_SWEEP_MODE_KEY) == "full" else "incremental"
        )
        stored_started_at = stored.get(QUALITY_SWEEP_STARTED_AT_KEY, "").strip()
        stored_active = stored.get(QUALITY_SWEEP_ACTIVE_KEY) == "1"

        if mode in {"incremental", "full"}:
            requested_mode = str(mode)
        elif retry:
            requested_mode = stored_mode
        else:
            requested_mode = "incremental"

        existing = con.execute(
            "SELECT id,status FROM jobs WHERE kind='candidate_quality' "
            "AND status IN ('queued','running') "
            "ORDER BY CASE WHEN status='running' THEN 0 ELSE 1 END, rowid ASC LIMIT 1"
        ).fetchone()

        if existing:
            if requested_mode == "full" and stored_mode != "full":
                effective_mode = "full"
                effective_started_at = _utc_audit_timestamp()
                _save_sweep_settings(
                    con,
                    {
                        QUALITY_SWEEP_MODE_KEY: effective_mode,
                        QUALITY_SWEEP_STARTED_AT_KEY: effective_started_at,
                        QUALITY_SWEEP_ACTIVE_KEY: "1",
                        QUALITY_SWEEP_COMPLETED_AT_KEY: "",
                    },
                )
            else:
                effective_mode = stored_mode if stored_active else requested_mode
                effective_started_at = stored_started_at or _utc_audit_timestamp()
                if not stored_active or not stored_started_at:
                    _save_sweep_settings(
                        con,
                        {
                            QUALITY_SWEEP_MODE_KEY: effective_mode,
                            QUALITY_SWEEP_STARTED_AT_KEY: effective_started_at,
                            QUALITY_SWEEP_ACTIVE_KEY: "1",
                            QUALITY_SWEEP_COMPLETED_AT_KEY: "",
                        },
                    )
            job_id = str(existing["id"])
        else:
            preserve_unfinished_full = (
                not retry
                and stored_active
                and bool(stored_started_at)
                and stored_mode == "full"
                and mode != "full"
                and candidate_quality_audit_remaining(
                    mode="full", audited_before=stored_started_at, con=con
                )
                > 0
            )
            if (
                retry
                and stored_active
                and stored_started_at
                and requested_mode == stored_mode
            ) or preserve_unfinished_full:
                effective_mode = stored_mode
                effective_started_at = stored_started_at
            else:
                effective_mode = requested_mode
                effective_started_at = _utc_audit_timestamp()
            _save_sweep_settings(
                con,
                {
                    QUALITY_SWEEP_MODE_KEY: effective_mode,
                    QUALITY_SWEEP_STARTED_AT_KEY: effective_started_at,
                    QUALITY_SWEEP_ACTIVE_KEY: "1",
                    QUALITY_SWEEP_COMPLETED_AT_KEY: "",
                },
            )
            job_id = str(uuid.uuid4())
            con.execute(
                "INSERT INTO jobs(id,kind,status) VALUES(?,'candidate_quality','queued')",
                (job_id,),
            )

    remaining = (
        candidate_quality_audit_remaining(
            mode=effective_mode, audited_before=effective_started_at
        )
        if compute_remaining
        else 0
    )
    return {
        "job_id": job_id,
        "mode": effective_mode,
        "started_at": effective_started_at,
        "remaining": remaining,
    }


def prepare_candidate_quality_batch() -> tuple[str, str]:
    """Return active (mode, started_at) for a candidate_quality worker turn."""

    with transaction() as con:
        stored = _load_sweep_settings(con)
        stored_mode = (
            "full" if stored.get(QUALITY_SWEEP_MODE_KEY) == "full" else "incremental"
        )
        stored_started_at = stored.get(QUALITY_SWEEP_STARTED_AT_KEY, "").strip()
        stored_active = stored.get(QUALITY_SWEEP_ACTIVE_KEY) == "1"
        if stored_active and stored_started_at:
            return stored_mode, stored_started_at
        started_at = _utc_audit_timestamp()
        _save_sweep_settings(
            con,
            {
                QUALITY_SWEEP_MODE_KEY: stored_mode,
                QUALITY_SWEEP_STARTED_AT_KEY: started_at,
                QUALITY_SWEEP_ACTIVE_KEY: "1",
                QUALITY_SWEEP_COMPLETED_AT_KEY: "",
            },
        )
        return stored_mode, started_at


def finish_candidate_quality_batch(
    *,
    mode: str,
    started_at: str,
    stopped: bool = False,
    remaining: int | None = None,
) -> int:
    """Compute remaining candidates in the sweep and close sweep state when done."""

    resolved_remaining = (
        candidate_quality_audit_remaining(mode=mode, audited_before=started_at)
        if remaining is None
        else max(0, int(remaining))
    )
    if resolved_remaining == 0 and not stopped:
        with transaction() as con:
            _save_sweep_settings(
                con,
                {
                    QUALITY_SWEEP_ACTIVE_KEY: "0",
                    QUALITY_SWEEP_COMPLETED_AT_KEY: _utc_audit_timestamp(),
                },
            )
    return resolved_remaining


def _load_sweep_state_and_jobs(
    con,
) -> tuple[dict[str, str], dict[str, dict[str, Any]]]:
    stored = _load_sweep_settings(con)
    job_rows = _query_rows(
        con,
        "SELECT 'active_manual' AS slot,rowid,id,kind,status,progress,error,created_at,started_at,finished_at,attempts "
        "FROM (SELECT rowid,id,kind,status,progress,error,created_at,started_at,finished_at,attempts "
        "FROM jobs WHERE kind='candidate_quality' AND status IN ('running','queued') "
        "ORDER BY CASE WHEN status='running' THEN 0 ELSE 1 END, rowid ASC LIMIT 1) "
        "UNION ALL "
        "SELECT 'latest_manual' AS slot,rowid,id,kind,status,progress,error,created_at,started_at,finished_at,attempts "
        "FROM (SELECT rowid,id,kind,status,progress,error,created_at,started_at,finished_at,attempts "
        "FROM jobs WHERE kind='candidate_quality' ORDER BY rowid DESC LIMIT 1) "
        "UNION ALL "
        "SELECT 'active_recovery' AS slot,rowid,id,kind,status,progress,error,created_at,started_at,finished_at,attempts "
        "FROM (SELECT rowid,id,kind,status,progress,error,created_at,started_at,finished_at,attempts "
        "FROM jobs WHERE kind='candidate_quality_recovery' AND status IN ('running','queued') "
        "ORDER BY CASE WHEN status='running' THEN 0 ELSE 1 END, rowid ASC LIMIT 1) "
        "UNION ALL "
        "SELECT 'latest_recovery' AS slot,rowid,id,kind,status,progress,error,created_at,started_at,finished_at,attempts "
        "FROM (SELECT rowid,id,kind,status,progress,error,created_at,started_at,finished_at,attempts "
        "FROM jobs WHERE kind='candidate_quality_recovery' ORDER BY rowid DESC LIMIT 1)",
    )
    jobs_by_slot: dict[str, dict[str, Any]] = {}
    for item in job_rows:
        slot = str(item.pop("slot", ""))
        if slot:
            jobs_by_slot[slot] = item
    return stored, jobs_by_slot


def _is_recovery_failure_active(
    jobs_by_slot: Mapping[str, dict[str, Any]],
) -> bool:
    latest_recovery = jobs_by_slot.get("latest_recovery")
    if not latest_recovery or latest_recovery.get("status") != "failed":
        return False
    latest_manual = jobs_by_slot.get("latest_manual")
    if (
        latest_manual
        and latest_manual.get("status") == "complete"
        and int(latest_manual.get("rowid") or 0) > int(latest_recovery.get("rowid") or 0)
    ):
        return False
    return True


def _sanitize_audit_error(raw_error: object) -> str:
    text = str(raw_error or "").strip()
    if not text:
        return "Catalog audit failed."
    sanitized = safe_error_message(text, limit=2000).strip()
    return sanitized or "Catalog audit failed."


def _count_eligible_quarantined(con) -> int:
    quarantine_row = (
        _query_row(
            con,
            "SELECT COUNT(*) AS count "
            "FROM candidate_quality q "
            "JOIN candidates c ON c.id=q.candidate_id "
            "LEFT JOIN sources s ON s.id=c.source_id "
            "WHERE q.quality_status='quarantine' "
            "AND c.status!='rejected' "
            "AND (s.enabled=1 OR c.status IN ('saved','imported')) "
            "AND COALESCE(q.audit_version,'')!='builtin-curated-v1'",
        )
        or {}
    )
    return max(0, int(quarantine_row.get("count") or 0))


def _resolve_sweep_remaining_scope(
    stored: Mapping[str, str],
    jobs_by_slot: Mapping[str, dict[str, Any]],
) -> tuple[str, str | None]:
    stored_mode = (
        "full" if stored.get(QUALITY_SWEEP_MODE_KEY) == "full" else "incremental"
    )
    stored_started_at = stored.get(QUALITY_SWEEP_STARTED_AT_KEY, "").strip()
    stored_active = stored.get(QUALITY_SWEEP_ACTIVE_KEY) == "1"
    stored_completed_at = stored.get(QUALITY_SWEEP_COMPLETED_AT_KEY, "").strip()
    active_manual = jobs_by_slot.get("active_manual")
    latest_manual = jobs_by_slot.get("latest_manual")
    if active_manual:
        return stored_mode, (stored_started_at or None)
    if (
        latest_manual
        and latest_manual["status"] == "failed"
        and (stored_active or not stored_completed_at)
    ):
        return (
            stored_mode,
            stored_started_at if (stored_active and stored_started_at) else None,
        )
    if stored_active:
        return stored_mode, (stored_started_at or None)
    return "incremental", None


def get_candidate_quality_sweep_status(
    *,
    con=None,
    remaining_counts: Mapping[tuple[str, str | None], int] | None = None,
    _loaded_state: tuple[dict[str, str], dict[str, dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Return active sweep mode, remaining count, progress, and latest error."""

    if con is None:
        with connect() as shared_con:
            return get_candidate_quality_sweep_status(
                con=shared_con,
                remaining_counts=remaining_counts,
                _loaded_state=_loaded_state,
            )

    stored, jobs_by_slot = (
        _loaded_state if _loaded_state is not None else _load_sweep_state_and_jobs(con)
    )
    stored_mode = (
        "full" if stored.get(QUALITY_SWEEP_MODE_KEY) == "full" else "incremental"
    )
    stored_started_at = stored.get(QUALITY_SWEEP_STARTED_AT_KEY, "").strip()
    stored_active = stored.get(QUALITY_SWEEP_ACTIVE_KEY) == "1"
    stored_completed_at = stored.get(QUALITY_SWEEP_COMPLETED_AT_KEY, "").strip()
    retry_cutoff = stored.get(QUALITY_RETRY_QUARANTINED_BEFORE_KEY, "").strip()
    is_manual_recovery = stored.get(QUALITY_RECOVERY_MANUAL_KEY, "").strip() == "1"

    active_manual = jobs_by_slot.get("active_manual")
    latest_manual = jobs_by_slot.get("latest_manual")
    active_recovery = jobs_by_slot.get("active_recovery")
    latest_recovery = jobs_by_slot.get("latest_recovery")
    manual_failed = bool(
        latest_manual
        and latest_manual["status"] == "failed"
        and (stored_active or not stored_completed_at)
    )
    recovery_failed = _is_recovery_failure_active(jobs_by_slot)
    quarantined_remaining = _count_eligible_quarantined(con)

    def _remaining_for(
        mode_name: str,
        cutoff: str | None = None,
        *,
        include_quarantined: bool = False,
        quarantine_before: str | None = None,
    ) -> int:
        normalized_cutoff = cutoff or None
        if (
            not include_quarantined
            and remaining_counts is not None
            and (mode_name, normalized_cutoff) in remaining_counts
        ):
            return max(0, int(remaining_counts[(mode_name, normalized_cutoff)]))
        return candidate_quality_audit_remaining(
            mode=mode_name,
            audited_before=normalized_cutoff,
            include_quarantined=include_quarantined,
            quarantine_before=quarantine_before,
            con=con,
        )

    if active_manual:
        mode = stored_mode
        remaining = _remaining_for(mode, stored_started_at or None)
        status = str(active_manual["status"])
        active = True
        progress = float(active_manual["progress"] or 0.0)
        job_id = str(active_manual["id"])
        last_error = None
        can_retry = False
    elif active_recovery and (is_manual_recovery or bool(retry_cutoff)):
        mode = "incremental"
        remaining = _remaining_for(
            "incremental",
            None,
            include_quarantined=bool(retry_cutoff) or is_manual_recovery,
            quarantine_before=retry_cutoff or None,
        )
        status = str(active_recovery["status"])
        active = True
        progress = float(active_recovery["progress"] or 0.0)
        job_id = str(active_recovery["id"])
        last_error = None
        can_retry = False
    elif manual_failed and (
        not recovery_failed
        or int((latest_manual or {}).get("rowid") or 0)
        >= int((latest_recovery or {}).get("rowid") or 0)
    ):
        assert latest_manual is not None
        mode = stored_mode
        remaining = _remaining_for(
            mode,
            stored_started_at if (stored_active and stored_started_at) else None,
        )
        status = "failed"
        active = False
        progress = float(latest_manual["progress"] or 0.0)
        job_id = str(latest_manual["id"])
        last_error = _sanitize_audit_error(latest_manual.get("error"))
        can_retry = True
    elif recovery_failed and not stored_active:
        assert latest_recovery is not None
        mode = "incremental"
        remaining = _remaining_for(
            "incremental",
            None,
            include_quarantined=True,
            quarantine_before=retry_cutoff or None,
        )
        status = "failed"
        active = False
        progress = float(latest_recovery["progress"] or 0.0)
        job_id = str(latest_recovery["id"])
        last_error = _sanitize_audit_error(latest_recovery.get("error"))
        can_retry = True
    elif stored_active:
        mode = stored_mode
        remaining = _remaining_for(mode, stored_started_at or None)
        status = "paused" if remaining > 0 else "complete"
        active = False
        progress = 1.0 if remaining == 0 else float((latest_manual or {}).get("progress") or 0.0)
        job_id = str(latest_manual["id"]) if latest_manual else None
        last_error = None
        can_retry = remaining > 0
    elif active_recovery:
        mode = "incremental"
        remaining = _remaining_for(
            "incremental",
            None,
            include_quarantined=bool(retry_cutoff),
            quarantine_before=retry_cutoff or None,
        )
        status = str(active_recovery["status"])
        active = True
        progress = float(active_recovery["progress"] or 0.0)
        job_id = str(active_recovery["id"])
        last_error = None
        can_retry = False
    else:
        mode = "incremental"
        remaining = _remaining_for(
            "incremental",
            None,
            include_quarantined=bool(retry_cutoff),
            quarantine_before=retry_cutoff or None,
        )
        has_completed = bool(
            stored_completed_at
            or (latest_manual and latest_manual["status"] == "complete")
            or (latest_recovery and latest_recovery["status"] == "complete")
        )
        status = "complete" if has_completed else "idle"
        active = False
        progress = 1.0 if has_completed else 0.0
        if latest_manual and (
            not latest_recovery
            or int(latest_manual.get("rowid") or 0) >= int(latest_recovery.get("rowid") or 0)
        ):
            job_id = str(latest_manual["id"])
        elif latest_recovery:
            job_id = str(latest_recovery["id"])
        else:
            job_id = None
        last_error = None
        can_retry = False

    return {
        "status": status,
        "active": active,
        "mode": mode,
        "last_mode": (
            stored_mode
            if (stored_completed_at or latest_manual or stored_active)
            else None
        ),
        "batch_size": QUALITY_AUDIT_BATCH_SIZE,
        "subbatch_size": QUALITY_AUDIT_SUBBATCH_SIZE,
        "remaining": remaining,
        "quarantined_remaining": quarantined_remaining,
        "progress": round(progress, 4),
        "started_at": stored_started_at or None,
        "completed_at": stored_completed_at or None,
        "job_id": job_id,
        "last_error": last_error,
        "can_retry": can_retry,
    }


def quality_summary(
    *,
    con=None,
    due: tuple[int, dict[str, int]] | None = None,
    remaining_counts: Mapping[tuple[str, str | None], int] | None = None,
) -> dict[str, Any]:
    if con is None:
        with connect() as shared_con:
            return quality_summary(
                con=shared_con,
                due=due,
                remaining_counts=remaining_counts,
            )

    status_rows = _query_rows(
        con,
        "SELECT q.quality_status, COUNT(*) AS count, "
        "SUM(CASE WHEN q.isbn13!='' THEN 1 ELSE 0 END) AS with_isbn13, "
        "SUM(CASE WHEN q.provider!='' THEN 1 ELSE 0 END) AS with_catalog_match "
        "FROM candidate_quality q "
        "GROUP BY q.quality_status ORDER BY q.quality_status",
    )
    if status_rows:
        summary = [
            {
                "quality_status": item["quality_status"],
                "count": int(item["count"]),
            }
            for item in status_rows
        ]
        identifiers: dict[str, int | None] = {
            "total": sum(int(item["count"]) for item in status_rows),
            "with_isbn13": sum(int(item["with_isbn13"] or 0) for item in status_rows),
            "with_catalog_match": sum(
                int(item["with_catalog_match"] or 0) for item in status_rows
            ),
        }
    else:
        summary = []
        identifiers = {
            "total": 0,
            "with_isbn13": None,
            "with_catalog_match": None,
        }

    flag_counts: dict[str, int] = {}
    quarantine_outage_count = 0
    for item in _query_rows(
        con,
        "SELECT quality_status, flags_json, COUNT(*) AS count FROM candidate_quality "
        "WHERE flags_json IS NOT NULL AND flags_json != '' AND flags_json != '[]' "
        "GROUP BY quality_status, flags_json",
    ):
        row_count = int(item.get("count") or 0)
        if row_count <= 0:
            continue
        try:
            flags = json.loads(item.get("flags_json") or "[]")
        except (TypeError, ValueError, json.JSONDecodeError):
            flags = []
        if isinstance(flags, list):
            normalized_flags = [str(flag) for flag in flags]
            for key in normalized_flags:
                flag_counts[key] = flag_counts.get(key, 0) + row_count
            if str(item.get("quality_status") or "") == "quarantine" and (
                "catalog_provider_unavailable" in normalized_flags
                or "catalog_provider_rate_limited" in normalized_flags
            ):
                quarantine_outage_count += row_count

    sweep_state = _load_sweep_state_and_jobs(con)
    target_mode, target_cutoff = _resolve_sweep_remaining_scope(*sweep_state)
    effective_remaining: dict[tuple[str, str | None], int] = {
        (mode_name, cutoff or None): int(value)
        for (mode_name, cutoff), value in (remaining_counts or {}).items()
    }
    if due is not None:
        due_total, due_breakdown = due
        effective_remaining.setdefault(("incremental", None), int(due_total))
    elif (
        target_mode == "incremental"
        and (target_mode, target_cutoff) not in effective_remaining
    ):
        due_total, due_breakdown, cutoff_remaining = _scan_due_candidate_quality(
            sweep_audited_before=target_cutoff,
            con=con,
        )
        effective_remaining[("incremental", None)] = due_total
        effective_remaining[(target_mode, target_cutoff)] = cutoff_remaining
    else:
        due_total, due_breakdown, _ = _scan_due_candidate_quality(con=con)
        effective_remaining.setdefault(("incremental", None), due_total)

    return {
        "statuses": summary,
        "identifiers": identifiers,
        "flags": dict(sorted(flag_counts.items(), key=lambda item: (-item[1], item[0]))),
        "quarantine_outage_count": quarantine_outage_count,
        "due": due_total,
        "due_breakdown": due_breakdown,
        "quarantine_retry_days": CATALOG_QUARANTINE_RETRY_DAYS,
        "version": QUALITY_VERSION,
        "audit": get_candidate_quality_sweep_status(
            con=con,
            remaining_counts=effective_remaining,
            _loaded_state=sweep_state,
        ),
    }
