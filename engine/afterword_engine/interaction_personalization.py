"""Confidence-gated, on-policy personalization from existing user actions.

The learner only uses observed saves, rejects, imports, and attributed ratings.
It never turns an unclicked or unseen recommendation into a negative label.
Preference estimates are rebuilt cheaply from the local event log at request
time, so a newly confident signal affects the next recommendation response.
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
import unicodedata
from collections import defaultdict
from collections.abc import Iterable, Mapping
from contextlib import nullcontext
from datetime import UTC, date, datetime
from functools import lru_cache
from typing import Any

import numpy as np

from .config import settings
from .database import rows


@lru_cache(maxsize=1)
def _blas_controller():
    try:
        from threadpoolctl import ThreadpoolController

        return ThreadpoolController()
    except Exception:
        return None


def _single_thread_blas():
    controller = _blas_controller()
    if controller is None:
        return nullcontext()
    return controller.limit(limits=1, user_api="blas")
from .embeddings import content_hash, resolve_embedding_target
from .event_reversals import (
    event_not_undone_feedback_sql,
    feedback_active_sql,
    filter_active_interaction_events,
    is_undo_compensation_event,
    normalize_event_order_id,
)
from .identity import (
    _clean_author_display,
    _LATIN_FOLD_DICT,
    _PRE_NFKC_LATIN_MAP,
    _folded_author_match_key,
    book_event_work_match_keys_readonly,
    book_identity,
    book_row_author_display_map,
    book_row_author_identity_keys_readonly,
    book_row_slate_author_keys_readonly,
)
from .ranking import is_caveat_explanation
from .scoring import document
from .subjects import (
    NOISE_SUBJECTS,
    normalize_subjects,
    resolve_subject_label,
    subject_display_map,
)


MAX_INTERACTION_EVENTS = 5_000
DECAY_HALF_LIFE_DAYS = 730.0
MIN_EFFECTIVE_BOOKS = 6.0
MIN_WEIGHTED_EVIDENCE = 4.5
WILSON_Z = 1.96
_EFFECTIVE_COUNT_EPSILON = 1e-9
MAX_AUTHOR_ADJUSTMENT = 4.0
MAX_ERA_ADJUSTMENT = 3.5
MAX_CONTEMPORARY_ERA_ADJUSTMENT = 1.0
MAX_SUBJECT_ADJUSTMENT = 2.0
MAX_TOTAL_ADJUSTMENT = 8.0
_MAX_SUBJECTS_PER_CANDIDATE = 4
_SUBJECT_DIMINISHING_WEIGHTS = (1.0, 0.5, 0.25, 0.125)
_FEATURE_RATE_SCALE = 0.5
_CONFIDENCE_GAP_SCALE = 0.15
_MATURE_OBSERVATION_THRESHOLD = 20
_EB_MIN_FEATURE_WEIGHT = 1.5
_EB_AUTHOR_PRIOR_STRENGTH = 3.0
_EB_ERA_PRIOR_STRENGTH = 3.0
_EB_CONTEMPORARY_ERA_PRIOR_STRENGTH = 4.0
_EB_SUBJECT_PRIOR_STRENGTH = 3.5
_SEMANTIC_SIMILARITY_FLOOR = 0.45
_SEMANTIC_POSITIVE_FLOOR = 0.52
_SEMANTIC_PRIOR_WEIGHT = 1.5
_SEMANTIC_MATURE_PRIOR_WEIGHT = 1.0
_SEMANTIC_MIN_OBSERVATIONS = 10
_SEMANTIC_BATCH_SIZE = 512
_MAX_SEMANTIC_ADJUSTMENT = 4.0
_MAX_MATURE_SEMANTIC_ADJUSTMENT = 5.0
_NONINFORMATIVE_SUBJECTS = NOISE_SUBJECTS | {
    "abridged",
    "audio",
    "audio book",
    "audio books",
    "audiobook",
    "audiobooks",
    "book",
    "books",
    "e book",
    "e books",
    "ebook",
    "ebooks",
    "fiction",
    "fiction general",
    "fiction literature",
    "general",
    "general fiction",
    "general non fiction",
    "general nonfiction",
    "hardcover",
    "juvenile fiction",
    "juvenile non fiction",
    "juvenile nonfiction",
    "large print",
    "large print books",
    "large type",
    "large type books",
    "literary",
    "literary collections",
    "literature",
    "mass market",
    "non fiction",
    "non fiction general",
    "nonfiction",
    "nonfiction general",
    "novel",
    "novels",
    "paperback",
    "trade paperback",
    "unabridged",
    "young adult fiction",
    "young adult non fiction",
    "young adult nonfiction",
}


def load_interaction_events(
    connection=None,
    *,
    limit: int = MAX_INTERACTION_EVENTS,
):
    """Load recent actions and feedback across the whole installation.

    Recommendation runs retain their historical session identifiers for
    telemetry, but a self-hosted Bookward installation has one shared learner
    profile across browsers and devices.
    """
    values: tuple[Any, ...] = (max(1, min(MAX_INTERACTION_EVENTS, int(limit))),)
    from .read_dates import normalized_date_sql

    query = f"""
        SELECT id,event_key,candidate_id,event_type,value,occurred_at,title,author,genres,description,release_date,metadata
        FROM (
            SELECT e.id,e.event_key,e.candidate_id,e.event_type,e.value,e.occurred_at,
                   c.title,c.author,c.genres,c.description,c.release_date,e.metadata
            FROM recommendation_events e
            JOIN candidates c ON c.id=e.candidate_id
            WHERE e.event_type IN ('save','reject','maybe_later','restore','read','librarr_import')
              AND {event_not_undone_feedback_sql('e', 'f')}
            UNION ALL
            SELECT 1000000000+f.id AS id,NULL AS event_key,f.candidate_id,f.action AS event_type,
                   NULL AS value,f.created_at AS occurred_at,
                   c.title,c.author,c.genres,c.description,c.release_date,NULL AS metadata
            FROM feedback f
            JOIN candidates c ON c.id=f.candidate_id
            WHERE f.action IN ('save','reject','maybe_later','restore')
              AND {feedback_active_sql('f')}
              AND NOT EXISTS (
                  SELECT 1 FROM recommendation_events e
                  WHERE e.event_key='feedback:' || f.id
              )
        )
        ORDER BY COALESCE(
            CASE
                WHEN event_type='read' AND metadata IS NOT NULL AND json_valid(metadata)
                THEN datetime(json_extract(metadata, '$.rated_at'))
            END,
            datetime({normalized_date_sql('occurred_at')})
        ) DESC,id DESC
        LIMIT ?
    """
    if connection is not None:
        return [dict(item) for item in connection.execute(query, values).fetchall()]
    return rows(query, values)


class _CachedCandidateVectorMap(dict[int, np.ndarray]):
    """Candidate vector lookup map carrying precomputed hashes and cache metadata."""

    __slots__ = (
        "embedding_backend",
        "embedding_model",
        "document_hashes",
        "embedding_rows",
        "queried_ids",
    )

    def __init__(
        self,
        *args: Any,
        embedding_backend: str | None = None,
        embedding_model: str | None = None,
        document_hashes: dict[int, str] | None = None,
        embedding_rows: dict[int, tuple[str, int]] | None = None,
        queried_ids: frozenset[int] | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        self.embedding_backend = embedding_backend
        self.embedding_model = embedding_model
        self.document_hashes = document_hashes if document_hashes is not None else {}
        self.embedding_rows = embedding_rows if embedding_rows is not None else {}
        self.queried_ids = queried_ids if queried_ids is not None else frozenset()


def load_cached_candidate_vectors(items, connection=None) -> dict[int, np.ndarray]:
    """Load valid current-model vectors, retaining same-model fallbacks when text hashes lag."""

    item_by_id = {int(item["id"]): item for item in items if item.get("id") is not None}
    item_by_id = {
        item_id: item
        for item_id, item in item_by_id.items()
        if item.get("candidate_id") is None or int(item["candidate_id"]) == item_id
    }
    if not item_by_id:
        return _CachedCandidateVectorMap()
    if connection is not None:
        configured = {
            item["key"]: item["value"]
            for item in connection.execute(
                "SELECT key,value FROM settings WHERE key IN ('embedding_backend','embedding_model')"
            ).fetchall()
        }
    else:
        configured = {
            item["key"]: item["value"]
            for item in rows(
                "SELECT key,value FROM settings WHERE key IN ('embedding_backend','embedding_model')"
            )
        }
    hashes = {item_id: content_hash(document(item)) for item_id, item in item_by_id.items()}
    backend, model = resolve_embedding_target(
        configured.get("embedding_backend", settings.embedding_backend),
        configured.get("embedding_model", settings.embedding_model),
    )
    if not backend or not model:
        return _CachedCandidateVectorMap(
            embedding_backend=backend,
            embedding_model=model,
            document_hashes=hashes,
            embedding_rows={},
            queried_ids=frozenset(item_by_id),
        )
    embedding_rows: dict[int, tuple[str, int]] = {}
    fresh: dict[int, np.ndarray] = {}
    fallback: dict[int, np.ndarray] = {}
    item_ids = list(item_by_id)
    has_dimensions_column = True
    for start in range(0, len(item_ids), 500):
        batch = item_ids[start : start + 500]
        placeholders = ",".join("?" for _ in batch)
        values = (backend, model, *batch)
        if has_dimensions_column:
            query = (
                "SELECT entity_id,vector,content_hash,dimensions FROM embeddings "
                "WHERE entity_type='candidate' AND backend=? AND model=? "
                f"AND entity_id IN ({placeholders})"
            )
            try:
                cached = (
                    connection.execute(query, values).fetchall()
                    if connection is not None
                    else rows(query, values)
                )
            except sqlite3.OperationalError as exc:
                if "dimensions" not in str(exc).casefold():
                    raise
                has_dimensions_column = False
                fallback_query = (
                    "SELECT entity_id,vector,content_hash FROM embeddings "
                    "WHERE entity_type='candidate' AND backend=? AND model=? "
                    f"AND entity_id IN ({placeholders})"
                )
                cached = (
                    connection.execute(fallback_query, values).fetchall()
                    if connection is not None
                    else rows(fallback_query, values)
                )
        else:
            fallback_query = (
                "SELECT entity_id,vector,content_hash FROM embeddings "
                "WHERE entity_type='candidate' AND backend=? AND model=? "
                f"AND entity_id IN ({placeholders})"
            )
            cached = (
                connection.execute(fallback_query, values).fetchall()
                if connection is not None
                else rows(fallback_query, values)
            )
        for item in cached:
            item_id = int(item["entity_id"])
            raw_vector = item["vector"]
            if has_dimensions_column:
                stored_dims = int(item["dimensions"] or 0)
            else:
                stored_dims = (
                    len(raw_vector) // 4
                    if isinstance(raw_vector, (bytes, bytearray, memoryview))
                    else 0
                )
            stored_hash = str(item["content_hash"] or "").strip()
            embedding_rows[item_id] = (str(item["content_hash"] or ""), stored_dims)
            if not stored_hash:
                continue
            raw = bytes(raw_vector or b"")
            if not raw or len(raw) % np.dtype(np.float32).itemsize:
                continue
            vector = np.frombuffer(raw, dtype=np.float32).copy()
            vec_dims = int(vector.size)
            if (
                vec_dims <= 0
                or vec_dims > 8192
                or (has_dimensions_column and stored_dims != vec_dims)
            ):
                continue
            if np.isfinite(vector).all() and np.linalg.norm(vector) > 0:
                if stored_hash == hashes.get(item_id):
                    fresh[item_id] = vector
                else:
                    fallback[item_id] = vector
    if fresh:
        fresh_dims = {int(vec.size) for vec in fresh.values()}
        if len(fresh_dims) != 1:
            selected = {}
        elif not fallback:
            selected = fresh
        else:
            expected_dim = next(iter(fresh_dims))
            compatible_fallback = {
                item_id: vec
                for item_id, vec in fallback.items()
                if int(vec.size) == expected_dim
            }
            selected = {**compatible_fallback, **fresh}
    elif fallback:
        fallback_dims = {int(vec.size) for vec in fallback.values()}
        if len(fallback_dims) != 1:
            selected = {}
        elif has_dimensions_column:
            expected_dim = next(iter(fallback_dims))
            dim_query = (
                "SELECT DISTINCT dimensions FROM embeddings "
                "WHERE entity_type IN ('read','candidate') "
                "AND backend=? AND model=? AND dimensions > 0 LIMIT 2"
            )
            model_dims = {
                int(row["dimensions"])
                for row in (
                    connection.execute(dim_query, (backend, model)).fetchall()
                    if connection is not None
                    else rows(dim_query, (backend, model))
                )
            }
            selected = fallback if model_dims == {expected_dim} else {}
        else:
            selected = fallback
    else:
        selected = {}
    return _CachedCandidateVectorMap(
        selected,
        embedding_backend=backend,
        embedding_model=model,
        document_hashes=hashes,
        embedding_rows=embedding_rows,
        queried_ids=frozenset(item_by_id),
    )


def _parse_datetime(value: object) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, date):
        parsed = datetime.combine(value, datetime.min.time())
    elif isinstance(value, str) and value.strip():
        raw = value.strip()
        try:
            parsed = datetime.fromisoformat(raw)
        except ValueError:
            if len(raw) == 4 and raw.isdigit():
                year = int(raw)
                return datetime(year, 1, 1, tzinfo=UTC) if 1000 <= year <= 9999 else None
            if len(raw) == 7 and raw[4] in ("-", "/"):
                try:
                    year = int(raw[:4])
                    month = int(raw[5:])
                except ValueError:
                    return None
                if 1000 <= year <= 9999 and 1 <= month <= 12:
                    return datetime(year, month, 1, tzinfo=UTC)
                return None
            try:
                parsed = datetime.strptime(raw, "%Y/%m/%d")
            except ValueError:
                try:
                    parsed = datetime.strptime(raw, "%Y-%m-%d %H:%M:%S")
                except ValueError:
                    from .read_dates import read_day

                    parsed_day = read_day(value)
                    if parsed_day is None:
                        return None
                    parsed = datetime.combine(parsed_day, datetime.min.time())
    else:
        return None
    return parsed.replace(tzinfo=parsed.tzinfo or UTC).astimezone(UTC)


_ELIGIBLE_EVENT_TYPES = frozenset(
    {"save", "reject", "maybe_later", "restore", "read", "librarr_import"}
)
_UNSET = object()
_DAY_ONLY_DATE_RE = re.compile(r"^\d{4}[-/]\d{2}[-/]\d{2}$")
_PARTIAL_DATE_RE = re.compile(r"^\d{4}(?:[-/](?:0[1-9]|1[0-2]))?$")


def _extract_read_event_metadata(raw_metadata: object) -> tuple[str | None, str | None]:
    if not raw_metadata:
        return None, None
    parsed: Any = raw_metadata
    if isinstance(raw_metadata, str):
        text = raw_metadata.strip()
        if not text or ("rated_at" not in text and "time_precision" not in text):
            return None, None
        try:
            parsed = json.loads(text)
        except ValueError:
            return None, None
    if not isinstance(parsed, Mapping):
        return None, None
    rated_raw = parsed.get("rated_at")
    rated_at = str(rated_raw).strip() if isinstance(rated_raw, str) and rated_raw.strip() else None
    precision_raw = parsed.get("time_precision")
    precision = (
        str(precision_raw).strip().casefold()
        if isinstance(precision_raw, str) and precision_raw.strip()
        else None
    )
    return rated_at, precision


def _is_day_precision_timestamp(raw_occurred: object, time_precision: str | None) -> bool:
    if (
        time_precision is None
        and type(raw_occurred) is str
        and len(raw_occurred) > 10
        and raw_occurred[10] in ("T", "t", " ")
    ):
        return False
    if isinstance(raw_occurred, str) and _PARTIAL_DATE_RE.match(raw_occurred.strip()):
        return False
    if time_precision in {"year", "month"}:
        return False
    if time_precision == "day":
        return True
    if time_precision == "timestamp":
        return False
    if isinstance(raw_occurred, date) and not isinstance(raw_occurred, datetime):
        return True
    if isinstance(raw_occurred, str):
        return bool(_DAY_ONLY_DATE_RE.match(raw_occurred.strip()))
    return False


def _effective_event_datetime(
    event: Mapping[str, Any],
    *,
    event_type: str | None = None,
) -> datetime | None:
    resolved_type = (
        event_type
        if event_type is not None
        else str(event.get("event_type") or "").casefold()
    )
    raw_occurred = event.get("occurred_at")
    if resolved_type != "read":
        return _parse_datetime(raw_occurred)
    rated_at_str, time_precision = _extract_read_event_metadata(event.get("metadata"))
    if rated_at_str:
        rated_dt = _parse_datetime(rated_at_str)
        if rated_dt is not None:
            return rated_dt
    occurred = _parse_datetime(raw_occurred)
    if occurred is not None and _is_day_precision_timestamp(raw_occurred, time_precision):
        return occurred.replace(hour=23, minute=59, second=59, microsecond=999999)
    return occurred


def _is_undo_compensation(event: Mapping[str, Any]) -> bool:
    if type(event) is dict:
        ek = event.get("event_key")
        if ek and str(ek).startswith("undo-feedback:"):
            return True
        src = event.get("source")
        if src and str(src).strip().casefold() == "ui_undo":
            return True
        raw_id = event.get("id")
        if type(raw_id) is int:
            return raw_id < 0
        if raw_id is None or type(raw_id) is bool:
            return False
        try:
            return int(raw_id) < 0
        except (TypeError, ValueError, OverflowError):
            return False
    return is_undo_compensation_event(event)


def _active_events_readonly(events: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    if type(events) is list:
        for item in events:
            if (
                type(item) is not dict
                or item.get("undone")
                or item.get("undone_at")
                or item.get("event_key")
            ):
                return filter_active_interaction_events(events)
        return events
    return filter_active_interaction_events(events)


def _event_order(
    event: dict[str, Any],
    input_index: int = 0,
    *,
    occurred: datetime | None | object = _UNSET,
) -> tuple[float, int, int]:
    if type(event) is not dict and not isinstance(event, dict):
        event = dict(event)
    if occurred is _UNSET:
        occurred = _effective_event_datetime(event)
    # Stable event ids and input order break timestamp ties. Missing timestamps
    # sort before dated events, allowing a later known action to supersede them.
    timestamp = (
        occurred.timestamp()
        if type(occurred) is datetime or isinstance(occurred, datetime)
        else float("-inf")
    )
    raw_id = event.get("id")
    if type(raw_id) is int:
        event_id = -raw_id if raw_id < 0 else raw_id
    else:
        event_id = normalize_event_order_id(raw_id)
    return timestamp, event_id, input_index


def _event_label(event: dict[str, Any]) -> tuple[float | None, float]:
    event_type = str(event.get("event_type") or "").casefold()
    if event_type == "save":
        return 1.0, 1.0
    if event_type == "reject":
        return 0.0, 1.0
    if event_type == "maybe_later":
        # This neutral event still replaces an earlier save or rejection for
        # the same book so a deferral cannot keep training the learner.
        return None, 0.0
    if event_type == "restore":
        # Restoring a rejected item is an explicit correction of that signal.
        return None, 0.0
    if event_type == "librarr_import":
        # Acquisition is meaningful intent, but weaker evidence of enjoyment.
        return 1.0, 0.7
    if event_type == "read":
        try:
            rating = float(event.get("value"))
        except (TypeError, ValueError):
            return None, 0.0
        if not math.isfinite(rating) or rating <= 0:
            return None, 0.0
        if rating >= 3.5:
            if rating >= 5:
                return 1.0, 1.0
            if rating >= 4:
                return 1.0, 0.85
            return 1.0, 0.7
        if rating <= 2.5:
            if rating <= 1:
                return 0.0, 1.0
            if rating <= 2:
                return 0.0, 0.85
            return 0.0, 0.7
    # Three-star and unrated reads are neutral. Opens, searches, and missing
    # actions are not satisfaction labels.
    return None, 0.0


def _author_key(value: object) -> str:
    identity = book_identity("", value)
    return identity.split("\x1f", 1)[-1].strip()


def _feature_key(value: object, *, legacy_marks: bool = False) -> str:
    text = str(value or "")
    if legacy_marks:
        normalized = unicodedata.normalize("NFKD", text).casefold()
        chars = [char if char.isalnum() else " " for char in normalized]
        return " ".join("".join(chars).split())
    if text.isascii():
        chars = [char if char.isalnum() else " " for char in text.lower()]
        return " ".join("".join(chars).split())
    normalized = unicodedata.normalize(
        "NFKD", text.translate(_PRE_NFKC_LATIN_MAP)
    ).casefold()
    without_marks = "".join(
        _LATIN_FOLD_DICT.get(ord(char), char)
        for char in normalized
        if unicodedata.category(char) != "Mn"
    )
    chars = [char if char.isalnum() else " " for char in without_marks]
    return " ".join("".join(chars).split())


def _book_features(
    item: dict[str, Any],
    *,
    legacy_author_keys: bool = False,
    legacy_v3_features: bool = False,
) -> set[str]:
    keys: set[str] = set()
    if legacy_author_keys:
        author = str(item.get("author") or "").strip()
        normalized_author = _author_key(author)
        if normalized_author:
            keys.add(f"author:{normalized_author}")
    elif legacy_v3_features:
        for normalized_author in book_row_author_identity_keys_readonly(item):
            keys.add(f"author:{normalized_author}")
    else:
        for normalized_author in book_row_slate_author_keys_readonly(item):
            keys.add(f"author:{normalized_author}")

    use_legacy_marks = legacy_author_keys or legacy_v3_features
    for subject in normalize_subjects(item.get("genres"), limit=12):
        normalized_subject = (
            _feature_key(subject, legacy_marks=True)
            if use_legacy_marks
            else _feature_key(subject)
        )
        if (
            not normalized_subject
            or normalized_subject in _NONINFORMATIVE_SUBJECTS
            or len(normalized_subject) < 3
        ):
            continue
        key = f"subject:{normalized_subject}"
        keys.add(key)
        if len([value for value in keys if value.startswith("subject:")]) >= _MAX_SUBJECTS_PER_CANDIDATE:
            break

    raw_year = (
        item.get("first_publication_year") or item.get("release_date")
        if legacy_author_keys
        else item.get("first_publication_year")
    )
    if raw_year is not None:
        match = re.match(r"^(\d{4})", str(raw_year).strip())
        if match:
            year = int(match.group(1))
            if 1000 <= year <= 2100:
                if year <= 1950:
                    keys.add("era:pre_1950")
                elif year < 2000:
                    keys.add("era:1950_1999")
                elif year >= 2020:
                    keys.add("era:2020_plus")
    return keys


def _merge_observation_groups(target: list[Any], source: list[Any]) -> None:
    target_fallback = bool(target[4])
    source_fallback = bool(source[4])
    if target_fallback and not source_fallback:
        target[:] = source
        return
    if not target_fallback and source_fallback:
        return
    if source[0] < target[0]:
        target[0] = source[0]
    if source[1] > target[1]:
        target[1] = source[1]
        target[2] = source[2]
        target[3] = source[3]


def _latest_observations(
    events: Iterable[dict[str, Any]],
    *,
    now: datetime,
    interaction_vectors: dict[int, np.ndarray] | None = None,
    legacy_author_keys: bool = False,
    legacy_v3_policy: bool = False,
) -> list[dict[str, Any]]:
    if legacy_author_keys or legacy_v3_policy:
        deduped: dict[str, list[Any]] = {}
        for input_index, event in enumerate(_active_events_readonly(events)):
            raw_et = event.get("event_type")
            event_type = (
                raw_et
                if type(raw_et) is str and raw_et in _ELIGIBLE_EVENT_TYPES
                else str(raw_et or "").casefold()
            )
            if event_type not in _ELIGIBLE_EVENT_TYPES:
                continue
            identity = book_identity(event.get("title", ""), event.get("author", ""))
            if identity == "\x1f":
                continue
            is_fallback = _is_undo_compensation(event)
            existing = deduped.get(identity)
            if existing is not None and not existing[5] and is_fallback:
                continue
            occurred = _effective_event_datetime(event, event_type=event_type)
            order_key = _event_order(event, input_index, occurred=occurred)
            if existing is None:
                deduped[identity] = [order_key, order_key, identity, event, occurred, is_fallback]
            elif existing[5] and not is_fallback:
                existing[:] = [order_key, order_key, identity, event, occurred, False]
            else:
                if order_key < existing[0]:
                    existing[0] = order_key
                if order_key > existing[1]:
                    existing[1] = order_key
                    existing[3] = event
                    existing[4] = occurred
        ordered_entries = [
            (entry[2], entry[3], entry[4])
            for entry in sorted(deduped.values(), key=lambda entry: entry[0])
        ]
    else:
        groups: list[list[Any] | None] = []
        by_exact: dict[tuple[str, ...], int] = {}
        by_any: dict[tuple[str, ...], int] = {}
        gid_by_exact_raw: dict[tuple[str, str, str], int] = {}
        for input_index, event in enumerate(_active_events_readonly(events)):
            raw_et = event.get("event_type")
            event_type = (
                raw_et
                if type(raw_et) is str and raw_et in _ELIGIBLE_EVENT_TYPES
                else str(raw_et or "").casefold()
            )
            if event_type not in _ELIGIBLE_EVENT_TYPES:
                continue
            raw_title = event.get("title", "")
            raw_author = event.get("author", "")
            raw_additional = event.get("additional_authors", "")
            raw_triple = (
                raw_title if type(raw_title) is str else str(raw_title or ""),
                raw_author if type(raw_author) is str else str(raw_author or ""),
                raw_additional
                if type(raw_additional) is str
                else str(raw_additional or ""),
            )
            cached_gid = gid_by_exact_raw.get(raw_triple)
            if cached_gid is not None:
                primary_group = groups[cached_gid]
                assert primary_group is not None
                is_fallback = _is_undo_compensation(event)
                if not primary_group[4] and is_fallback:
                    continue
                occurred = _effective_event_datetime(event, event_type=event_type)
                order_key = _event_order(event, input_index, occurred=occurred)
                if primary_group[4] and not is_fallback:
                    primary_group[:] = [order_key, order_key, event, occurred, False]
                else:
                    if order_key < primary_group[0]:
                        primary_group[0] = order_key
                    if order_key > primary_group[1]:
                        primary_group[1] = order_key
                        primary_group[2] = event
                        primary_group[3] = occurred
                continue

            exact_keys, prefix_keys = book_event_work_match_keys_readonly(
                raw_triple[0], raw_triple[1], raw_triple[2]
            )
            if not exact_keys and not prefix_keys:
                raw_identity = book_identity(raw_triple[0], raw_triple[1])
                if raw_identity == "\x1f":
                    continue
                exact_keys = (("raw", raw_identity),)

            matched_gids: list[int] = []
            for key in exact_keys:
                gid = by_any.get(key)
                if gid is not None and gid not in matched_gids:
                    matched_gids.append(gid)
            for key in prefix_keys:
                gid = by_exact.get(key)
                if gid is not None and gid not in matched_gids:
                    matched_gids.append(gid)

            is_fallback = _is_undo_compensation(event)
            if not matched_gids:
                occurred = _effective_event_datetime(event, event_type=event_type)
                order_key = _event_order(event, input_index, occurred=occurred)
                gid = len(groups)
                groups.append([order_key, order_key, event, occurred, is_fallback])
                for key in exact_keys:
                    by_exact[key] = gid
                    by_any[key] = gid
                for key in prefix_keys:
                    by_any.setdefault(key, gid)
                if not prefix_keys:
                    gid_by_exact_raw[raw_triple] = gid
                continue

            primary_gid = matched_gids[0]
            primary_group = groups[primary_gid]
            assert primary_group is not None
            if len(matched_gids) > 1:
                for secondary_gid in matched_gids[1:]:
                    secondary_group = groups[secondary_gid]
                    if secondary_group is None:
                        continue
                    _merge_observation_groups(primary_group, secondary_group)
                    groups[secondary_gid] = None
                merged_set = set(matched_gids[1:])
                for key, mapped_gid in list(by_exact.items()):
                    if mapped_gid in merged_set:
                        by_exact[key] = primary_gid
                for key, mapped_gid in list(by_any.items()):
                    if mapped_gid in merged_set:
                        by_any[key] = primary_gid
                for raw_key, mapped_gid in list(gid_by_exact_raw.items()):
                    if mapped_gid in merged_set:
                        gid_by_exact_raw[raw_key] = primary_gid

            for key in exact_keys:
                by_exact[key] = primary_gid
                by_any[key] = primary_gid
            for key in prefix_keys:
                by_any.setdefault(key, primary_gid)
            if not prefix_keys:
                gid_by_exact_raw[raw_triple] = primary_gid

            if not primary_group[4] and is_fallback:
                continue
            occurred = _effective_event_datetime(event, event_type=event_type)
            order_key = _event_order(event, input_index, occurred=occurred)
            if primary_group[4] and not is_fallback:
                primary_group[:] = [order_key, order_key, event, occurred, False]
            else:
                if order_key < primary_group[0]:
                    primary_group[0] = order_key
                if order_key > primary_group[1]:
                    primary_group[1] = order_key
                    primary_group[2] = event
                    primary_group[3] = occurred

        ordered_entries = [
            (None, group[2], group[3])
            for group in sorted(
                (entry for entry in groups if entry is not None),
                key=lambda entry: entry[0],
            )
        ]

    vectors = interaction_vectors or {}
    observations: list[dict[str, Any]] = []
    for precomputed_identity, event, occurred in ordered_entries:
        label, reliability = _event_label(event)
        if label is None:
            continue
        age_days = max(0.0, (now - occurred).total_seconds() / 86_400) if occurred else 0.0
        weight = reliability * (0.5 ** (age_days / DECAY_HALF_LIFE_DAYS))
        if weight < 0.05:
            continue
        if legacy_author_keys:
            features = _book_features(event, legacy_author_keys=True)
        elif legacy_v3_policy:
            features = _book_features(event, legacy_v3_features=True)
        else:
            features = _book_features(event)
        if not features:
            continue
        try:
            candidate_id = int(event.get("candidate_id"))
        except (TypeError, ValueError):
            candidate_id = 0
        identity = (
            precomputed_identity
            if precomputed_identity is not None
            else book_identity(event.get("title", ""), event.get("author", ""))
        )
        observations.append(
            {
                "identity": identity,
                "candidate_id": candidate_id,
                "label": label,
                "reliability": reliability,
                "occurred_at": occurred,
                "features": features,
                "vector": vectors.get(candidate_id),
                "weight": weight,
            }
        )
    return observations


def _wilson_interval(successes: float, total: float, effective_n: float):
    if total <= 0 or effective_n <= 0:
        return 0.0, 1.0
    proportion = min(1.0, max(0.0, successes / total))
    n = max(1.0, effective_n)
    z2 = WILSON_Z * WILSON_Z
    denominator = 1 + z2 / n
    center = (proportion + z2 / (2 * n)) / denominator
    margin = WILSON_Z * math.sqrt(
        proportion * (1 - proportion) / n + z2 / (4 * n * n)
    ) / denominator
    return max(0.0, center - margin), min(1.0, center + margin)


def _group_stats(observations: list[dict[str, Any]]):
    weight = sum(item["weight"] for item in observations)
    positive = sum(item["weight"] for item in observations if item["label"] == 1.0)
    squared_weight = sum(item["weight"] ** 2 for item in observations)
    return _stats_from_sums(weight, positive, squared_weight)


def _stats_from_sums(weight: float, positive: float, squared_weight: float):
    effective_n = weight * weight / squared_weight if squared_weight else 0.0
    interval = _wilson_interval(positive, weight, effective_n)
    rate = positive / weight if weight else 0.5
    return {
        "weight": weight,
        "positive": positive,
        "negative": max(0.0, weight - positive),
        "squared_weight": squared_weight,
        "effective_n": effective_n,
        "rate": rate,
        "interval": interval,
    }


def _feature_cap_and_prior(feature: str) -> tuple[float, float]:
    if feature.startswith("author:"):
        return MAX_AUTHOR_ADJUSTMENT, _EB_AUTHOR_PRIOR_STRENGTH
    if feature == "era:2020_plus":
        return MAX_CONTEMPORARY_ERA_ADJUSTMENT, _EB_CONTEMPORARY_ERA_PRIOR_STRENGTH
    if feature.startswith("era:"):
        return MAX_ERA_ADJUSTMENT, _EB_ERA_PRIOR_STRENGTH
    return MAX_SUBJECT_ADJUSTMENT, _EB_SUBJECT_PRIOR_STRENGTH


def _learn_feature_effects(observations: list[dict[str, Any]]):
    """Return preference differences supported by Wilson intervals or mature EB shrinkage."""

    global_stats = _group_stats(observations)
    if global_stats["weight"] < MIN_WEIGHTED_EVIDENCE:
        return {}
    global_rate = global_stats["rate"]
    mature_history = len(observations) >= _MATURE_OBSERVATION_THRESHOLD
    grouped: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0, 0.0])
    for observation in observations:
        weight = observation["weight"]
        for feature in observation["features"]:
            stats = grouped[feature]
            stats[0] += weight
            stats[1] += weight if observation["label"] == 1.0 else 0.0
            stats[2] += weight * weight

    effects: dict[str, float] = {}
    for feature, sums in grouped.items():
        feature_stats = _stats_from_sums(*sums)
        other_stats = _stats_from_sums(
            max(0.0, global_stats["weight"] - sums[0]),
            max(0.0, global_stats["positive"] - sums[1]),
            max(0.0, global_stats["squared_weight"] - sums[2]),
        )
        cap, prior_strength = _feature_cap_and_prior(feature)
        if (
            feature_stats["effective_n"] + _EFFECTIVE_COUNT_EPSILON >= MIN_EFFECTIVE_BOOKS
            and other_stats["effective_n"] + _EFFECTIVE_COUNT_EPSILON >= MIN_EFFECTIVE_BOOKS
            and feature_stats["weight"] >= MIN_WEIGHTED_EVIDENCE
            and other_stats["weight"] >= MIN_WEIGHTED_EVIDENCE
        ):
            feature_low, feature_high = feature_stats["interval"]
            other_low, other_high = other_stats["interval"]
            if feature_low > other_high:
                sign = 1.0
                interval_gap = feature_low - other_high
            elif feature_high < other_low:
                sign = -1.0
                interval_gap = other_low - feature_high
            else:
                sign = 0.0
                interval_gap = 0.0
            if sign != 0.0:
                difference = abs(feature_stats["rate"] - other_stats["rate"])
                confidence = min(1.0, interval_gap / _CONFIDENCE_GAP_SCALE)
                raw_strength = min(1.0, difference / _FEATURE_RATE_SCALE)
                effects[feature] = sign * cap * raw_strength * confidence
                continue

        if mature_history and sums[0] >= _EB_MIN_FEATURE_WEIGHT:
            shrunk_rate = (sums[1] + prior_strength * global_rate) / (sums[0] + prior_strength)
            delta = shrunk_rate - global_rate
            scaled = max(-cap, min(cap, cap * (delta / _FEATURE_RATE_SCALE)))
            if abs(scaled) >= 0.05:
                effects[feature] = scaled
    return effects


def _learn_semantic_adjustments(
    observations: list[dict[str, Any]],
    recommendations: list[dict[str, Any]],
    candidate_vectors: dict[int, np.ndarray] | None,
):
    """Find confident save/reject differences among semantically close books."""

    if not candidate_vectors:
        return {}, 0
    vector_observations = [
        item for item in observations
        if item.get("vector") is not None
    ]
    if not vector_observations:
        return {}, 0
    dimensions = int(np.asarray(vector_observations[0]["vector"]).size)
    vector_observations = [
        item for item in vector_observations
        if np.asarray(item["vector"]).size == dimensions
    ]
    if len(vector_observations) < 2:
        return {}, len(vector_observations)
    with np.errstate(over="ignore", invalid="ignore"):
        reference = np.stack(
            [np.asarray(item["vector"], dtype=np.float32) for item in vector_observations]
        )
        norms = np.linalg.norm(reference, axis=1, keepdims=True)
        reference = np.divide(reference, norms, out=np.zeros_like(reference), where=norms != 0)
        valid = np.linalg.norm(reference, axis=1) > 0
    reference = reference[valid]
    vector_observations = [item for item, keep in zip(vector_observations, valid) if keep]
    if len(vector_observations) < _SEMANTIC_MIN_OBSERVATIONS:
        return {}, len(vector_observations)

    labels = np.asarray([item["label"] for item in vector_observations], dtype=np.float64)
    base_weights = np.asarray([item["weight"] for item in vector_observations], dtype=np.float64)
    total_weight = float(base_weights.sum())
    if total_weight < MIN_WEIGHTED_EVIDENCE:
        return {}, len(vector_observations)
    global_rate = float((base_weights @ labels + 1.0) / (total_weight + 2.0))
    mature_semantics = len(vector_observations) >= _MATURE_OBSERVATION_THRESHOLD

    seen_ids: set[int] = set()
    candidate_ids: list[int] = []
    candidate_rows: list[np.ndarray] = []
    with np.errstate(over="ignore", invalid="ignore"):
        for candidate in recommendations:
            if candidate.get("status") != "recommended":
                continue
            try:
                candidate_id = int(candidate["id"])
            except (KeyError, TypeError, ValueError, OverflowError):
                continue
            if candidate_id in seen_ids:
                continue
            seen_ids.add(candidate_id)
            raw_vector = candidate_vectors.get(candidate_id)
            if raw_vector is None:
                continue
            if isinstance(raw_vector, np.ndarray):
                if raw_vector.ndim != 1 or raw_vector.shape[0] != dimensions:
                    continue
                vector = (
                    raw_vector
                    if raw_vector.dtype == np.float32
                    else raw_vector.astype(np.float32)
                )
            else:
                if isinstance(raw_vector, (str, bytes)):
                    continue
                if isinstance(raw_vector, (list, tuple)) and len(raw_vector) != dimensions:
                    continue
                try:
                    vector = np.asarray(raw_vector, dtype=np.float32)
                except (TypeError, ValueError, OverflowError):
                    continue
                if vector.ndim != 1 or vector.shape[0] != dimensions:
                    continue
            candidate_ids.append(candidate_id)
            candidate_rows.append(vector)

        if not candidate_rows:
            return {}, len(vector_observations)

        candidate_matrix = np.stack(candidate_rows)
        candidate_norms = np.linalg.norm(candidate_matrix, axis=1)
        valid_candidates = np.isfinite(candidate_norms) & (candidate_norms > 0.0)
        if not np.any(valid_candidates):
            return {}, len(vector_observations)
        if not np.all(valid_candidates):
            candidate_matrix = candidate_matrix[valid_candidates]
            candidate_norms = candidate_norms[valid_candidates]
            candidate_ids = [
                cid for cid, keep in zip(candidate_ids, valid_candidates) if keep
            ]
        candidate_matrix /= candidate_norms[:, None]

    pos_mask = labels == 1.0
    neg_mask = labels == 0.0
    pos_reference_t = reference[pos_mask].T if np.any(pos_mask) else None
    neg_reference_t = reference[neg_mask].T if np.any(neg_mask) else None
    if pos_reference_t is None and neg_reference_t is None:
        return {}, len(vector_observations)
    pos_weights = base_weights[pos_mask]
    neg_weights = base_weights[neg_mask]

    if mature_semantics:
        pos_floor = _SEMANTIC_POSITIVE_FLOOR
        neg_floor = _SEMANTIC_SIMILARITY_FLOOR
        prior_weight = _SEMANTIC_MATURE_PRIOR_WEIGHT
        max_adj = _MAX_MATURE_SEMANTIC_ADJUSTMENT
    else:
        pos_floor = _SEMANTIC_SIMILARITY_FLOOR
        neg_floor = _SEMANTIC_SIMILARITY_FLOOR
        prior_weight = _SEMANTIC_PRIOR_WEIGHT
        max_adj = _MAX_SEMANTIC_ADJUSTMENT

    pos_span = 1.0 - pos_floor
    neg_span = 1.0 - neg_floor
    adjustments: dict[int, float] = {}
    with _single_thread_blas():
        for start in range(0, len(candidate_ids), _SEMANTIC_BATCH_SIZE):
            batch_slice = candidate_matrix[start : start + _SEMANTIC_BATCH_SIZE]
            if pos_reference_t is not None:
                pos_sim = (batch_slice @ pos_reference_t).astype(np.float64)
                pos_rel = np.maximum(pos_sim - pos_floor, 0.0) / pos_span
                if mature_semantics:
                    pos_rel *= pos_rel
                w_pos = pos_rel @ pos_weights
            else:
                w_pos = np.zeros(len(batch_slice), dtype=np.float64)

            if neg_reference_t is not None:
                neg_sim = (batch_slice @ neg_reference_t).astype(np.float64)
                neg_rel = np.maximum(neg_sim - neg_floor, 0.0) / neg_span
                w_neg = neg_rel @ neg_weights
            else:
                w_neg = np.zeros(len(batch_slice), dtype=np.float64)

            w_tot = w_pos + w_neg
            active = w_tot > 0.0
            if not np.any(active):
                continue
            posterior_rate = (w_pos + prior_weight * global_rate) / (w_tot + prior_weight)
            delta = posterior_rate - global_rate
            scaled = np.clip(max_adj * (delta / _FEATURE_RATE_SCALE), -max_adj, max_adj)
            keep = active & (np.abs(scaled) >= 0.05)
            for offset in np.flatnonzero(keep):
                adjustments[candidate_ids[start + int(offset)]] = float(scaled[offset])

    return adjustments, len(vector_observations)


def _aggregate_feature_delta(
    feature_keys: set[str],
    effects: dict[str, float],
    *,
    legacy_author_keys: bool = False,
) -> float:
    delta = 0.0
    author_delta = 0.0
    subject_deltas: list[float] = []
    for feature in feature_keys:
        effect = effects.get(feature, 0.0)
        if not effect:
            continue
        if feature.startswith("subject:"):
            subject_deltas.append(effect)
        elif feature.startswith("author:") and not legacy_author_keys:
            author_delta += effect
        else:
            delta += effect
    if author_delta:
        delta += max(-MAX_AUTHOR_ADJUSTMENT, min(MAX_AUTHOR_ADJUSTMENT, author_delta))
    if subject_deltas:
        subject_deltas.sort(key=abs, reverse=True)
        delta += sum(
            weight * value
            for weight, value in zip(_SUBJECT_DIMINISHING_WEIGHTS, subject_deltas)
        )
    return delta


def _insert_personalization_explanation(
    existing_list: list[str],
    message: str,
    *,
    positive: bool,
    legacy_append: bool = False,
) -> list[str]:
    if message in existing_list:
        return existing_list
    if legacy_append or not positive or not existing_list:
        return [*existing_list, message]
    insert_at = next(
        (
            idx
            for idx, line in enumerate(existing_list)
            if line.strip().casefold().startswith("from ")
            or line.strip().casefold().startswith("moved up ")
            or is_caveat_explanation(line)
        ),
        len(existing_list),
    )
    return [
        *existing_list[:insert_at],
        message,
        *existing_list[insert_at:],
    ]


def personalize_recommendations(
    recommendations: list[dict[str, Any]],
    events: Iterable[dict[str, Any]],
    *,
    now: datetime | None = None,
    interaction_vectors: dict[int, np.ndarray] | None = None,
    candidate_vectors: dict[int, np.ndarray] | None = None,
    legacy_author_keys: bool = False,
    legacy_v3_policy: bool = False,
    legacy_pre_clamp_delta: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Apply bounded live score adjustments and return aggregate diagnostics.

    Only recommended items are adjusted. Saved/imported state is preserved,
    and stable sorting keeps the champion's order when scores tie.
    """

    current_time = now or datetime.now(UTC)
    current_time = current_time.replace(tzinfo=current_time.tzinfo or UTC).astimezone(UTC)
    if legacy_author_keys:
        observations = _latest_observations(
            events,
            now=current_time,
            interaction_vectors=interaction_vectors,
            legacy_author_keys=True,
        )
    elif legacy_v3_policy:
        observations = _latest_observations(
            events,
            now=current_time,
            interaction_vectors=interaction_vectors,
            legacy_v3_policy=True,
        )
    else:
        observations = _latest_observations(
            events,
            now=current_time,
            interaction_vectors=interaction_vectors,
        )
    effects = _learn_feature_effects(observations)
    semantic_adjustments, semantic_evidence_books = _learn_semantic_adjustments(
        observations, recommendations, candidate_vectors
    )
    adjusted = []
    adjusted_count = 0
    semantic_adjusted_count = 0
    max_movement = 0.0
    for original in recommendations:
        item = dict(original)
        if item.get("status") != "recommended":
            adjusted.append(item)
            continue
        if legacy_author_keys:
            feature_keys = _book_features(item, legacy_author_keys=True)
        elif legacy_v3_policy:
            feature_keys = _book_features(item, legacy_v3_features=True)
        else:
            feature_keys = _book_features(item)
        delta = _aggregate_feature_delta(
            feature_keys, effects, legacy_author_keys=legacy_author_keys
        )
        try:
            candidate_id = int(item["id"])
        except (KeyError, TypeError, ValueError, OverflowError):
            candidate_id = 0
        semantic_delta = semantic_adjustments.get(candidate_id, 0.0)
        delta += semantic_delta
        delta = max(-MAX_TOTAL_ADJUSTMENT, min(MAX_TOTAL_ADJUSTMENT, delta))
        try:
            metadata_confidence = float(item.get("metadata_confidence"))
        except (TypeError, ValueError):
            metadata_confidence = 0.0
        if not math.isfinite(metadata_confidence):
            metadata_confidence = 0.0
        confidence_scale = max(0.0, min(1.0, metadata_confidence))
        scaled_semantic = semantic_delta * confidence_scale
        delta *= confidence_scale
        try:
            base_score = float(item.get("score") or 0.0)
        except (TypeError, ValueError):
            base_score = 0.0
        if not math.isfinite(base_score):
            base_score = 0.0
        new_score = round(max(0.0, min(100.0, base_score + delta)), 1)
        if legacy_pre_clamp_delta:
            if abs(scaled_semantic) >= 0.05:
                semantic_adjusted_count += 1
            effective_delta = delta
            meaningful_movement = abs(delta) >= 0.05
        else:
            clamped_base = round(max(0.0, min(100.0, base_score)), 1)
            effective_delta = round(new_score - clamped_base, 1)
            meaningful_movement = abs(effective_delta) >= 0.05
            if meaningful_movement and abs(scaled_semantic) >= 0.05:
                semantic_new_score = round(
                    max(0.0, min(100.0, base_score + scaled_semantic)), 1
                )
                if abs(round(semantic_new_score - clamped_base, 1)) >= 0.05:
                    semantic_adjusted_count += 1
        if meaningful_movement:
            item["score"] = new_score
            explanation = item.get("explanation")
            if not isinstance(explanation, list):
                explanation = []
            message = (
                "Raised using books you shortlisted, added to Librarr, or rated highly"
                if effective_delta > 0
                else "Lowered using books you rejected or rated poorly"
            )
            # Name a contributing feature only when its learned effect agrees
            # with the actual movement; semantic-only changes retain the
            # general explanation rather than inventing a seed-book match.
            contributing = sorted(
                (
                    feature
                    for feature in feature_keys
                    if effects.get(feature, 0.0) * effective_delta > 0
                ),
                key=lambda feature: (-abs(effects[feature]), feature),
            )
            if contributing:
                feature = contributing[0]
                if feature.startswith("author:"):
                    if legacy_author_keys:
                        detail = f"author {item.get('author')}"
                    else:
                        author_key = feature.removeprefix("author:")
                        author_labels = book_row_author_display_map(item)
                        for raw_k, label in list(author_labels.items()):
                            folded_k = _folded_author_match_key(raw_k)
                            if folded_k:
                                author_labels.setdefault(folded_k, label)
                        raw_label = author_labels.get(author_key) or author_key
                        author_label = _clean_author_display(raw_label) or author_key
                        detail = f"author {author_label}"
                elif feature.startswith("era:"):
                    detail = "publication era"
                else:
                    subject_key = feature.removeprefix("subject:")
                    subject_labels = subject_display_map(item.get("genres"), limit=12)
                    if subject_key not in subject_labels and not (
                        legacy_author_keys or legacy_v3_policy
                    ):
                        for _raw_k, label in list(subject_labels.items()):
                            folded_k = _feature_key(label)
                            if folded_k:
                                subject_labels.setdefault(folded_k, label)
                    subject_label = resolve_subject_label(subject_key, subject_labels)
                    detail = f"subject {subject_label}"
                message += f" ({detail})"
            if message not in explanation:
                item["explanation"] = _insert_personalization_explanation(
                    explanation,
                    message,
                    positive=effective_delta > 0,
                    legacy_append=legacy_author_keys,
                )
            adjusted_count += 1
            max_movement = max(max_movement, abs(effective_delta))
        adjusted.append(item)

    recommended = [item for item in adjusted if item.get("status") == "recommended"]
    other_statuses = [item for item in adjusted if item.get("status") != "recommended"]
    recommended.sort(key=lambda item: float(item.get("score") or 0.0), reverse=True)
    diagnostics = {
        "applied": adjusted_count > 0,
        "observed_books": len(observations),
        "qualified_features": len(effects),
        "semantic_evidence_books": semantic_evidence_books,
        "semantic_adjusted_candidates": semantic_adjusted_count,
        "adjusted_candidates": adjusted_count,
        "max_score_adjustment": round(max_movement, 1),
    }
    return recommended + other_statuses, diagnostics
