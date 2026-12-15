"""Shared SQLite predicates and Python helpers for reversible feedback events.

Centralizes how `feedback.undone_at`, `feedback:{id}` events, and synthetic
`undo-feedback:{id}` / `ui_undo` compensation rows are identified and ordered
across learning, personalization, impression fatigue, LLM reranking, archive
queries, scoring, and maintenance without touching `recommendation_events.source`
on sourceless fixtures.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Iterable, Mapping
from datetime import UTC, date, datetime
from typing import Any

_SQL_ALIAS_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

type EventRowLike = Mapping[str, Any] | sqlite3.Row


def _row_get(item: EventRowLike, key: str, default: Any = None) -> Any:
    if isinstance(item, Mapping):
        return item.get(key, default)
    if isinstance(item, sqlite3.Row):
        return item[key] if key in item.keys() else default
    return default


def _coerce_row_dict(item: object) -> dict[str, Any] | None:
    if isinstance(item, (Mapping, sqlite3.Row)):
        return dict(item)
    return None

LIFECYCLE_INTERACTION_EVENT_TYPES: tuple[str, ...] = (
    "save",
    "reject",
    "maybe_later",
    "dnf",
    "restore",
    "read",
    "librarr_import",
)

SHORTLIST_OUTCOME_LABEL_KINDS: tuple[str, ...] = (
    "explicit_feedback",
    "librarr_import",
)

FEEDBACK_DECISION_OUTCOME_LABEL_KINDS: tuple[str, ...] = (
    *SHORTLIST_OUTCOME_LABEL_KINDS,
    "dnf",
)


def _validate_alias(alias: str) -> str:
    if not _SQL_ALIAS_RE.fullmatch(alias):
        raise ValueError(f"Invalid SQL alias: {alias!r}")
    return alias


def feedback_active_sql(alias: str = "f") -> str:
    """Return SQL predicate matching non-undone `feedback` rows (`NULL` or `''`)."""
    checked = _validate_alias(alias)
    return f"NULLIF({checked}.undone_at, '') IS NULL"


def feedback_undone_sql(alias: str = "f") -> str:
    """Return SQL predicate matching undone `feedback` rows."""
    checked = _validate_alias(alias)
    return f"NULLIF({checked}.undone_at, '') IS NOT NULL"


def event_not_undone_feedback_sql(
    event_alias: str = "e",
    feedback_alias: str = "f",
) -> str:
    """Exclude `feedback:{id}` events whose backing `feedback` row was undone.

    Uses an indexed integer primary-key lookup on `feedback.id` and avoids
    referencing `recommendation_events.source` so sourceless fixtures (such as
    `audit_production_pipeline.py`) remain compatible.
    """
    ev = _validate_alias(event_alias)
    fb = _validate_alias(feedback_alias)
    return (
        f"NOT EXISTS ("
        f"SELECT 1 FROM feedback {fb} "
        f"WHERE {fb}.id = CASE "
        f"WHEN {ev}.event_key GLOB 'feedback:*' "
        f"THEN CAST(substr({ev}.event_key, 10) AS INTEGER) "
        f"END "
        f"AND {ev}.event_key = 'feedback:' || {fb}.id "
        f"AND {feedback_undone_sql(fb)}"
        f")"
    )


def event_not_undo_compensation_sql(
    event_alias: str = "e",
    *,
    include_source: bool = False,
) -> str:
    """Exclude synthetic `undo-feedback:*` (and optional `ui_undo`) compensation rows."""
    ev = _validate_alias(event_alias)
    key_clause = f"COALESCE({ev}.event_key, '') NOT GLOB 'undo-feedback:*'"
    if not include_source:
        return key_clause
    return (
        f"({key_clause} "
        f"AND COALESCE(LOWER(TRIM({ev}.source)), '') NOT IN ('ui_undo', 'api_v1_undo'))"
    )


def covering_event_active_lifecycle_sql(
    event_alias: str = "e",
    lookup_alias: str = "ue",
    feedback_alias: str = "uf",
    *,
    include_source: bool = False,
) -> str:
    """Guard a covering-index scan on `recommendation_events` via PK anti-probe.

    Keeps `(candidate_id, event_type, occurred_at DESC)` as a covering index on
    `event_alias` by deferring `event_key` / `source` checks to an integer
    primary-key lookup on `lookup_alias` inside `NOT EXISTS`.
    """
    ev = _validate_alias(event_alias)
    lu = _validate_alias(lookup_alias)
    fb = _validate_alias(feedback_alias)
    active_pred = (
        f"({event_not_undo_compensation_sql(lu, include_source=include_source)} "
        f"AND {event_not_undone_feedback_sql(lu, fb)})"
    )
    return (
        f"NOT EXISTS ("
        f"SELECT 1 FROM recommendation_events {lu} "
        f"WHERE {lu}.id = {ev}.id "
        f"AND NOT {active_pred}"
        f")"
    )


def event_active_embedding_signal_sql(
    event_alias: str = "e",
    feedback_alias: str = "uf",
    newer_alias: str = "en",
    newer_feedback_alias: str = "ufn",
) -> str:
    """Match non-undone events that still contribute an active embedding signal.

    Excludes undone `feedback:{id}` rows, excludes `undo-feedback:*` rows whose
    compensation type carries no preference signal (`restore`, `maybe_later`),
    and excludes older `undo-feedback:*` compensations superseded by a newer
    non-undone lifecycle event on the same candidate.
    """
    ev = _validate_alias(event_alias)
    fb = _validate_alias(feedback_alias)
    nw = _validate_alias(newer_alias)
    nw_fb = _validate_alias(newer_feedback_alias)
    lifecycle_sql = ",".join(f"'{kind}'" for kind in LIFECYCLE_INTERACTION_EVENT_TYPES)
    return (
        f"{event_not_undone_feedback_sql(ev, fb)} "
        f"AND NOT ("
        f"COALESCE({ev}.event_key, '') GLOB 'undo-feedback:*' "
        f"AND ("
        f"{ev}.event_type IN ('restore', 'maybe_later', 'dnf') "
        f"OR EXISTS ("
        f"SELECT 1 FROM recommendation_events {nw} "
        f"WHERE {nw}.candidate_id = {ev}.candidate_id "
        f"AND {nw}.id > {ev}.id "
        f"AND {nw}.event_type IN ({lifecycle_sql}) "
        f"AND {event_not_undone_feedback_sql(nw, nw_fb)}"
        f")"
        f")"
        f")"
    )


def active_rejected_candidate_sql(
    candidate_alias: str = "c",
    feedback_alias: str = "f",
) -> str:
    """Match `status='rejected'` candidates whose newest active feedback is `reject`."""
    cand = _validate_alias(candidate_alias)
    fb = _validate_alias(feedback_alias)
    return (
        f"({cand}.status='rejected' AND COALESCE(("
        f"SELECT {fb}.action FROM feedback {fb} "
        f"WHERE {fb}.candidate_id={cand}.id AND {feedback_active_sql(fb)} "
        f"ORDER BY {fb}.id DESC LIMIT 1"
        f"),'')='reject')"
    )


def active_dnf_candidate_sql(
    candidate_alias: str = "c",
    feedback_alias: str = "f",
) -> str:
    """Match `status='dnf'` candidates whose newest active feedback is `dnf`."""
    cand = _validate_alias(candidate_alias)
    fb = _validate_alias(feedback_alias)
    return (
        f"({cand}.status='dnf' AND COALESCE(("
        f"SELECT {fb}.action FROM feedback {fb} "
        f"WHERE {fb}.candidate_id={cand}.id AND {feedback_active_sql(fb)} "
        f"ORDER BY {fb}.id DESC LIMIT 1"
        f"),'')='dnf')"
    )


def is_undo_compensation_event(event: EventRowLike) -> bool:
    """Return True when `event` is a synthetic Undo compensation fallback."""
    if str(_row_get(event, "event_key") or "").startswith("undo-feedback:"):
        return True
    if str(_row_get(event, "source") or "").strip().casefold() in {"ui_undo", "api_v1_undo"}:
        return True
    raw_id = _row_get(event, "id")
    if raw_id is not None and not isinstance(raw_id, bool):
        try:
            return int(raw_id) < 0
        except (TypeError, ValueError, OverflowError):
            return False
    return False


def normalize_event_order_id(raw_id: object) -> int:
    """Normalize positive or negative snapshot event IDs for chronological tie-breaks."""
    if isinstance(raw_id, bool):
        return 0
    try:
        event_id = int(raw_id or 0)  # type: ignore[arg-type]
    except (TypeError, ValueError, OverflowError):
        return 0
    return -event_id if event_id < 0 else event_id


def is_feedback_undone(item: EventRowLike) -> bool:
    """Return True when a feedback or event row carries a non-empty undo marker."""
    if bool(_row_get(item, "undone")):
        return True
    return bool(str(_row_get(item, "undone_at") or "").strip())


def parse_prefixed_event_id(event_key: object, prefix: str) -> int | None:
    """Parse a canonical non-negative integer suffix from `<prefix><id>`."""
    raw = str(event_key or "")
    if not raw.startswith(prefix):
        return None
    suffix = raw[len(prefix) :]
    if not suffix:
        return None
    try:
        parsed = int(suffix)
    except (TypeError, ValueError, OverflowError):
        return None
    if parsed < 0 or raw != f"{prefix}{parsed}":
        return None
    return parsed


def parse_feedback_event_id(event_key: object) -> int | None:
    """Return the integer feedback decision ID for `feedback:<id>`, or None."""
    return parse_prefixed_event_id(event_key, "feedback:")


def parse_undo_feedback_event_id(event_key: object) -> int | None:
    """Return the integer feedback decision ID for `undo-feedback:<id>`, or None."""
    return parse_prefixed_event_id(event_key, "undo-feedback:")


def _collect_undone_decision_ids(
    events: Iterable[EventRowLike],
    feedback_rows: Iterable[EventRowLike] | None = None,
) -> set[int]:
    undone_ids: set[int] = set()
    if feedback_rows is not None:
        for fb in feedback_rows:
            if not isinstance(fb, (Mapping, sqlite3.Row)) or not is_feedback_undone(fb):
                continue
            raw_id = _row_get(fb, "id")
            if raw_id is None or isinstance(raw_id, bool):
                continue
            try:
                undone_ids.add(int(raw_id))
            except (TypeError, ValueError, OverflowError):
                continue
    for ev in events:
        target_id = parse_undo_feedback_event_id(_row_get(ev, "event_key"))
        if target_id is not None:
            undone_ids.add(target_id)
    return undone_ids


def filter_active_interaction_events(
    events: Iterable[EventRowLike],
    feedback_rows: Iterable[EventRowLike] | None = None,
) -> list[dict[str, Any]]:
    """Exclude undone feedback events from an in-memory interaction sequence.

    Preserves synthetic `undo-feedback:*` fallback rows (including `restore` and
    `maybe_later`) so per-work reducers in personalization and LLM reranking can
    unwind multi-step LIFO compensations while still letting un-undone primary
    events take precedence.
    """
    materialized = [
        coerced for item in events if (coerced := _coerce_row_dict(item)) is not None
    ]
    if not materialized:
        return []
    undone_ids = _collect_undone_decision_ids(materialized, feedback_rows)
    active: list[dict[str, Any]] = []
    for item in materialized:
        if is_feedback_undone(item):
            continue
        fb_id = parse_feedback_event_id(item.get("event_key"))
        if fb_id is not None and fb_id in undone_ids:
            continue
        active.append(item)
    return active


_DAY_ONLY_DATE_RE = re.compile(r"^\d{4}[-/]\d{2}[-/]\d{2}$")
_PARTIAL_DATE_RE = re.compile(r"^\d{4}(?:[-/](?:0[1-9]|1[0-2]))?$")


def parse_event_datetime(value: object) -> datetime | None:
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

                    parsed_day = read_day(raw)
                    if parsed_day is None:
                        return None
                    parsed = datetime.combine(parsed_day, datetime.min.time())
    else:
        return None
    return parsed.replace(tzinfo=parsed.tzinfo or UTC).astimezone(UTC)


def _parse_event_timestamp(value: object) -> datetime | None:
    return parse_event_datetime(value)


def extract_read_event_metadata(raw_metadata: object) -> tuple[str | None, str | None]:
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


def is_day_precision_timestamp(raw_occurred: object, time_precision: str | None) -> bool:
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


def effective_event_datetime(
    event: Mapping[str, Any],
    *,
    event_type: str | None = None,
    allow_legacy_fallbacks: bool = False,
) -> datetime | None:
    if event_type is not None:
        resolved_type = event_type
    elif allow_legacy_fallbacks:
        resolved_type = (
            str(event.get("event_type") or event.get("action") or "").strip().casefold()
        )
    else:
        resolved_type = str(event.get("event_type") or "").casefold()

    raw_occurred_at = event.get("occurred_at")
    raw_occurred = (
        raw_occurred_at or event.get("created_at")
        if allow_legacy_fallbacks
        else raw_occurred_at
    )
    if resolved_type != "read":
        return parse_event_datetime(raw_occurred)
    rated_at_str, time_precision = extract_read_event_metadata(event.get("metadata"))
    if rated_at_str:
        rated_dt = parse_event_datetime(rated_at_str)
        if rated_dt is not None:
            return rated_dt
    occurred = parse_event_datetime(raw_occurred)
    precision_source = raw_occurred_at if allow_legacy_fallbacks else raw_occurred
    if occurred is not None and is_day_precision_timestamp(precision_source, time_precision):
        return occurred.replace(hour=23, minute=59, second=59, microsecond=999999)
    return occurred


def filter_active_embedding_signal_events(
    events: Iterable[EventRowLike],
    feedback_rows: Iterable[EventRowLike] | None = None,
) -> list[dict[str, Any]]:
    """Mirror `event_active_embedding_signal_sql` on exported event tables.

    Excludes undone `feedback:{id}` rows, excludes synthetic `undo-feedback:*`
    rows whose compensation type carries no preference signal (`restore`,
    `maybe_later`), and excludes synthetic `undo-feedback:*` rows superseded by
    a newer non-undone lifecycle event on the same candidate or redundant with
    an already-active primary lifecycle row on that candidate.
    """
    active_events = filter_active_interaction_events(events, feedback_rows)
    if not active_events:
        return []

    lifecycle_set = frozenset(LIFECYCLE_INTERACTION_EVENT_TYPES)
    primary_candidates: set[int] = set()
    if feedback_rows is not None:
        for fb in feedback_rows:
            if not isinstance(fb, (Mapping, sqlite3.Row)) or is_feedback_undone(fb):
                continue
            action = str(_row_get(fb, "action") or "").strip().casefold()
            if action not in {"save", "reject", "maybe_later", "dnf", "restore"}:
                continue
            raw_cid = _row_get(fb, "candidate_id")
            if raw_cid is not None and not isinstance(raw_cid, bool):
                try:
                    cid = int(raw_cid)
                    if cid > 0:
                        primary_candidates.add(cid)
                except (TypeError, ValueError, OverflowError):
                    pass

    lifecycle_by_cid: dict[int, list[tuple[int, datetime | None, int]]] = {}
    for idx, ev in enumerate(active_events):
        ev_type = str(ev.get("event_type") or ev.get("action") or "").strip().casefold()
        if ev_type not in lifecycle_set:
            continue
        raw_cid = ev.get("candidate_id")
        if raw_cid is None or isinstance(raw_cid, bool):
            continue
        try:
            cid = int(raw_cid)
        except (TypeError, ValueError, OverflowError):
            continue
        if cid <= 0:
            continue
        if not is_undo_compensation_event(ev):
            primary_candidates.add(cid)
        ev_id = normalize_event_order_id(ev.get("id"))
        ev_dt = _parse_event_timestamp(ev.get("occurred_at") or ev.get("created_at"))
        lifecycle_by_cid.setdefault(cid, []).append((ev_id, ev_dt, idx))

    result: list[dict[str, Any]] = []
    for idx, ev in enumerate(active_events):
        if is_undo_compensation_event(ev):
            ev_type = str(ev.get("event_type") or ev.get("action") or "").strip().casefold()
            if ev_type in {"restore", "maybe_later", "dnf"}:
                continue
            raw_cid = ev.get("candidate_id")
            cid = 0
            if raw_cid is not None and not isinstance(raw_cid, bool):
                try:
                    cid = int(raw_cid)
                except (TypeError, ValueError, OverflowError):
                    cid = 0
            if cid > 0:
                if cid in primary_candidates:
                    continue
                ev_id = normalize_event_order_id(ev.get("id"))
                ev_dt = _parse_event_timestamp(ev.get("occurred_at") or ev.get("created_at"))
                superseded = False
                for other_id, other_dt, other_idx in lifecycle_by_cid.get(cid, ()):
                    if other_idx == idx:
                        continue
                    if ev_id > 0 and other_id > 0:
                        if other_id > ev_id:
                            superseded = True
                            break
                    elif ev_dt is not None and other_dt is not None and other_dt > ev_dt:
                        superseded = True
                        break
                    elif ev_id == 0 and other_id == 0 and ev_dt == other_dt and other_idx > idx:
                        superseded = True
                        break
                if superseded:
                    continue
        result.append(ev)
    return result
