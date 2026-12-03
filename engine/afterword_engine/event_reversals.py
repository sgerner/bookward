"""Shared SQLite predicates and Python helpers for reversible feedback events.

Centralizes how `feedback.undone_at`, `feedback:{id}` events, and synthetic
`undo-feedback:{id}` / `ui_undo` compensation rows are identified and ordered
across learning, personalization, impression fatigue, LLM reranking, archive
queries, scoring, and maintenance without touching `recommendation_events.source`
on sourceless fixtures.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

_SQL_ALIAS_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

LIFECYCLE_INTERACTION_EVENT_TYPES: tuple[str, ...] = (
    "save",
    "reject",
    "maybe_later",
    "restore",
    "read",
    "librarr_import",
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
        f"AND COALESCE(LOWER(TRIM({ev}.source)), '') != 'ui_undo')"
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
        f"{ev}.event_type IN ('restore', 'maybe_later') "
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


def is_undo_compensation_event(event: Mapping[str, Any]) -> bool:
    """Return True when `event` is a synthetic Undo compensation fallback."""
    if str(event.get("event_key") or "").startswith("undo-feedback:"):
        return True
    if str(event.get("source") or "").strip().casefold() == "ui_undo":
        return True
    raw_id = event.get("id")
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
