"""Recommendation telemetry and conservative outcome attribution.

This module records behavior without changing ranking. A run captures the
exact candidates, ranks, scores, and propensities returned to a caller. Later
actions and imported reads can then be joined to those observations without
treating a missing action as a negative label.
"""

from __future__ import annotations

import json
import logging
import math
import re
import sqlite3
import uuid
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime, timezone
from typing import Any

from .database import transaction
from .decision_evidence import (
    POLICY,
    POLICY_VERSION,
    archive_recommendation_event,
    archive_recommendation_outcome,
    archive_served_exposures,
    persist_run_evidence,
    purge_recommendation_evidence,
    build_decision_evidence,
)
from .identity import (
    _isbn_match_keys,
    book_identity,
    book_row_exact_and_prefix_match_keys,
    book_row_identity_match_keys,
)
from .run_metadata import (
    DISCOVERY_RUN_STATUSES,
    NON_DISCOVERY_ITEM_STATUSES,
    is_discovery_run_metadata,
    is_matching_run_profile as _is_matching_run_profile_meta,
    parse_run_metadata as _parse_run_metadata,
)
from .tenancy import current_profile_id


LOGGER = logging.getLogger(__name__)
IMPRESSION_QUERY_CHUNK_SIZE = 500
EVENT_TYPES = {
    "visible",
    "detail_open",
    "source_open",
    "librarr_search",
    "librarr_import",
    "save",
    "reject",
    "maybe_later",
    "restore",
    "read",
}
HISTORICAL_READ_SOURCES = frozenset({"manual_history", "goodreads_csv", "storygraph_csv"})
INACTIVE_CANDIDATE_STATUSES = frozenset({"rejected", "maybe_later", "hidden"})
READ_OUTCOME_LABEL_KINDS = (
    "completed_unrated",
    "rating_positive",
    "rating_negative",
    "rating_neutral",
)
EVENT_KEY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{7,127}$")
RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{7,127}$")
MAX_METADATA_BYTES = 4096


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _json_metadata(metadata: dict[str, Any] | None) -> str:
    value = metadata or {}
    if not isinstance(value, dict) or len(value) > 32:
        raise ValueError("Event metadata must be an object with at most 32 fields")
    if any(
        not isinstance(key, str)
        or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", key)
        for key in value
    ):
        raise ValueError("Event metadata keys must be simple names")
    try:
        encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError("Event metadata must be JSON serializable") from exc
    if len(encoded.encode("utf-8")) > MAX_METADATA_BYTES:
        raise ValueError("Event metadata is too large")
    return encoded


def _validate_identifier(value: str, label: str) -> str:
    if not isinstance(value, str) or not RUN_ID_RE.fullmatch(value):
        raise ValueError(f"Invalid {label}")
    return value


def _validate_event_key(value: str) -> str:
    if not isinstance(value, str) or not EVENT_KEY_RE.fullmatch(value):
        raise ValueError("Invalid event key")
    return value


def _validate_event_type(value: str) -> str:
    if value not in EVENT_TYPES:
        raise ValueError("Unsupported recommendation event type")
    return value


def _validate_value(value: float | None) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("Event value must be numeric") from exc
    if not math.isfinite(number):
        raise ValueError("Event value must be finite")
    return number


def active_profile_key() -> str:
    """Return the canonical profile identifier for run ownership metadata."""

    selected = (current_profile_id() or "").strip()
    return selected or "legacy"


def is_matching_run_profile(
    raw_metadata: Any,
    expected_profile_id: str | None = None,
) -> bool:
    """Return True when run metadata belongs to the active profile (or legacy unlabeled row)."""

    target = (expected_profile_id or active_profile_key()).strip() or "legacy"
    return _is_matching_run_profile_meta(raw_metadata, target)


def create_recommendation_run(
    recommendations: Iterable[dict[str, Any]],
    *,
    run_id: str | None = None,
    session_id: str = "",
    exploration_seed: str | None = None,
    status: str | None = None,
    limit: int | None = None,
    offset: int = 0,
    ranking_metadata: dict[str, Any] | None = None,
    discovery_slate_metadata: dict[str, Any] | None = None,
    decision_evidence: dict[str, Any] | None = None,
    ranks: Sequence[int] | None = None,
) -> str:
    """Persist a ranked discovery slate and return its opaque run identifier.

    Callers may attach the exact marginal ``propensity`` emitted by an
    exploration policy.  Deterministic responses default to one.
    """

    if run_id is not None:
        _validate_identifier(run_id, "recommendation run")
    if session_id:
        _validate_identifier(session_id, "session identifier")
    if exploration_seed:
        _validate_identifier(exploration_seed, "exploration seed")
    if isinstance(offset, bool) or int(offset) < 0:
        raise ValueError("Recommendation offset must be a non-negative integer")
    if status is not None and (
        not isinstance(status, str) or status.strip().lower() not in DISCOVERY_RUN_STATUSES
    ):
        raise ValueError("Recommendation runs may only be created for discovery slates")
    items = list(recommendations)
    for item in items:
        item_status = item.get("status")
        if (
            isinstance(item_status, str)
            and item_status.strip().lower() in NON_DISCOVERY_ITEM_STATUSES
        ):
            raise ValueError(
                "Recommendation exposure runs may not log shortlist, imported, or archived items"
            )
    page_offset = int(offset)
    resolved_ranks = (
        [int(rank) for rank in ranks]
        if ranks is not None
        else list(range(page_offset + 1, page_offset + len(items) + 1))
    )
    if len(resolved_ranks) != len(items):
        raise ValueError("Recommendation ranks must match recommendation count")
    if any(rank <= 0 for rank in resolved_ranks):
        raise ValueError("Recommendation ranks must be positive")
    resolved_run_id = run_id or str(uuid.uuid4())
    normalized_status = status.strip() if isinstance(status, str) else ""
    metadata: dict[str, Any] = {
        "status": "recommended",
        "offset": page_offset,
        "profile_id": active_profile_key(),
    }
    if exploration_seed:
        metadata["exploration_seed"] = exploration_seed
    if normalized_status and normalized_status != "recommended":
        metadata["request_status"] = normalized_status
    if limit is not None:
        metadata["limit"] = int(limit)
    if ranking_metadata:
        metadata["interaction_learning"] = ranking_metadata
    if discovery_slate_metadata:
        metadata["discovery_slate"] = discovery_slate_metadata
    now = utc_now()
    with transaction() as con:
        con.execute(
            "INSERT INTO recommendation_runs(id,policy,policy_version,session_id,candidate_count,metadata,created_at) "
            "VALUES(?,?,?,?,?,?,?)",
            (
                resolved_run_id,
                POLICY,
                POLICY_VERSION,
                session_id,
                len(items),
                _json_metadata(metadata),
                now,
            ),
        )
        for rank, item in zip(resolved_ranks, items):
            try:
                propensity = float(item.get("propensity", 1.0))
            except (TypeError, ValueError) as exc:
                raise ValueError("Recommendation propensity must be numeric") from exc
            if not math.isfinite(propensity) or not 0 < propensity <= 1:
                raise ValueError("Recommendation propensity must be between 0 and 1")
            con.execute(
                "INSERT INTO recommendation_impressions(run_id,candidate_id,rank,score,propensity,presented_at) "
                "VALUES(?,?,?,?,?,?)",
                (resolved_run_id, int(item["id"]), int(rank), float(item.get("score") or 0), propensity, now),
            )
        try:
            con.execute("SAVEPOINT archive_served_exposures")
            archive_served_exposures(
                con,
                run_id=resolved_run_id,
                recommendations=items,
                presented_at=now,
                offset=page_offset,
                ranks=resolved_ranks,
            )
            con.execute("RELEASE SAVEPOINT archive_served_exposures")
        except Exception:
            con.execute("ROLLBACK TO SAVEPOINT archive_served_exposures")
            con.execute("RELEASE SAVEPOINT archive_served_exposures")
            LOGGER.warning("Recommendation exposure archive failed; serving telemetry continues")
        if decision_evidence is not None:
            try:
                con.execute("SAVEPOINT persist_decision_evidence")
                persist_run_evidence(con, run_id=resolved_run_id, evidence=decision_evidence)
                con.execute("RELEASE SAVEPOINT persist_decision_evidence")
            except Exception:
                con.execute("ROLLBACK TO SAVEPOINT persist_decision_evidence")
                con.execute("RELEASE SAVEPOINT persist_decision_evidence")
                LOGGER.warning("Recommendation decision evidence persistence failed")
    return resolved_run_id


def append_recommendation_run_impressions(
    run_id: str,
    recommendations: Iterable[dict[str, Any]],
    *,
    expected_profile_id: str | None = None,
) -> bool:
    """Append newly served discovery pagination candidates to an existing discovery run.

    Ranks are assigned atomically inside ``transaction()`` (``BEGIN IMMEDIATE``)
    so concurrent page loads never collide on duplicate rank numbers.
    """

    _validate_identifier(run_id, "recommendation run")
    items = list(recommendations)
    for item in items:
        item_status = item.get("status")
        if (
            isinstance(item_status, str)
            and item_status.strip().lower() in NON_DISCOVERY_ITEM_STATUSES
        ):
            raise ValueError(
                "Recommendation exposure runs may not log shortlist, imported, or archived items"
            )
    target_profile = (expected_profile_id or active_profile_key()).strip() or "legacy"
    now = utc_now()
    with transaction() as con:
        run_row = con.execute(
            "SELECT id, metadata FROM recommendation_runs WHERE id=?",
            (run_id,),
        ).fetchone()
        if run_row is None:
            return False
        if not is_discovery_run_metadata(run_row["metadata"]) or not is_matching_run_profile(
            run_row["metadata"], target_profile
        ):
            raise ValueError("Invalid recommendation run")
        if not items:
            return True
        parsed_meta = _parse_run_metadata(run_row["metadata"]) or {}
        raw_offset = parsed_meta.get("offset", 0)
        try:
            base_offset = max(0, int(raw_offset)) if not isinstance(raw_offset, bool) else 0
        except (TypeError, ValueError):
            base_offset = 0
        existing = con.execute(
            "SELECT candidate_id,rank FROM recommendation_impressions WHERE run_id=?",
            (run_id,),
        ).fetchall()
        existing_ids = {int(row["candidate_id"]) for row in existing}
        existing_ranks = {int(row["rank"]) for row in existing}
        next_rank = base_offset + 1
        new_items: list[dict[str, Any]] = []
        new_ranks: list[int] = []
        for item in items:
            candidate_id = int(item["id"])
            if candidate_id in existing_ids:
                continue
            while next_rank in existing_ranks:
                next_rank += 1
            rank = next_rank
            existing_ranks.add(rank)
            next_rank += 1
            try:
                propensity = float(item.get("propensity", 1.0))
            except (TypeError, ValueError) as exc:
                raise ValueError("Recommendation propensity must be numeric") from exc
            if not math.isfinite(propensity) or not 0 < propensity <= 1:
                raise ValueError("Recommendation propensity must be between 0 and 1")
            con.execute(
                "INSERT INTO recommendation_impressions(run_id,candidate_id,rank,score,propensity,presented_at) "
                "VALUES(?,?,?,?,?,?)",
                (run_id, candidate_id, rank, float(item.get("score") or 0), propensity, now),
            )
            existing_ids.add(candidate_id)
            new_items.append(item)
            new_ranks.append(rank)
        if new_items:
            con.execute(
                "UPDATE recommendation_runs SET candidate_count=("
                "SELECT COUNT(*) FROM recommendation_impressions WHERE run_id=?) WHERE id=?",
                (run_id, run_id),
            )
            try:
                con.execute("SAVEPOINT archive_served_exposures")
                archive_served_exposures(
                    con,
                    run_id=run_id,
                    recommendations=new_items,
                    presented_at=now,
                    ranks=new_ranks,
                )
                con.execute("RELEASE SAVEPOINT archive_served_exposures")
            except Exception:
                con.execute("ROLLBACK TO SAVEPOINT archive_served_exposures")
                con.execute("RELEASE SAVEPOINT archive_served_exposures")
                LOGGER.warning("Recommendation exposure archive failed; serving telemetry continues")
    return True


def _candidate_exists(con, candidate_id: int) -> bool:
    return con.execute("SELECT 1 FROM candidates WHERE id=?", (candidate_id,)).fetchone() is not None


def _run_impression(con, run_id: str, candidate_id: int):
    return con.execute(
        "SELECT i.id,i.run_id,i.rank,i.score,i.propensity,i.presented_at,i.visible_at,"
        "r.metadata AS run_metadata "
        "FROM recommendation_impressions i "
        "LEFT JOIN recommendation_runs r ON r.id=i.run_id "
        "WHERE i.run_id=? AND i.candidate_id=?",
        (run_id, candidate_id),
    ).fetchone()


def _values_equal(left: Any, right: float | None) -> bool:
    return (
        left is None
        and right is None
        or left is not None
        and right is not None
        and float(left) == float(right)
    )


def validate_candidate_run_id(con, candidate_id: int | None, run_id: str | None) -> str | None:
    if run_id is None:
        return None
    _validate_identifier(run_id, "recommendation run")
    if candidate_id is None or int(candidate_id) <= 0 or not _candidate_exists(con, int(candidate_id)):
        raise ValueError("Recommendation not found")
    if _run_impression(con, run_id, int(candidate_id)) is None:
        raise ValueError("Recommendation run does not contain this candidate")
    return run_id


def _existing_event_matches(
    existing,
    *,
    run_id: str | None,
    candidate_id: int,
    event_type: str,
    value: float | None,
    metadata: str,
) -> bool:
    if (
        int(existing["candidate_id"]) != int(candidate_id)
        or existing["event_type"] != event_type
    ):
        return False
    # Goodreads and manual reads reconcile run attribution, ratings, and
    # date-precision metadata across syncs; browser events remain immutable.
    if event_type == "read":
        return True
    return (
        existing["run_id"] == run_id
        and _values_equal(existing["value"], value)
        and existing["metadata"] == metadata
    )


def _find_latest_impression(con, candidate_id: int, run_id: str | None = None):
    if run_id:
        matched = _run_impression(con, run_id, candidate_id)
        if matched is not None and is_discovery_run_metadata(matched["run_metadata"]):
            return matched
        return None
    rows = con.execute(
        "SELECT i.id,i.run_id,i.rank,i.score,i.propensity,i.presented_at,i.visible_at,"
        "r.metadata AS run_metadata "
        "FROM recommendation_impressions i "
        "JOIN recommendation_runs r ON r.id=i.run_id "
        "WHERE i.candidate_id=? "
        "ORDER BY COALESCE(i.visible_at,i.presented_at) DESC, i.id DESC",
        (candidate_id,),
    ).fetchall()
    return next(
        (row for row in rows if is_discovery_run_metadata(row["run_metadata"])),
        None,
    )


def _record_outcome(
    con,
    *,
    impression_id: int | None,
    event_id: int,
    read_id: int | None,
    label: float,
    label_kind: str,
    confidence: float,
    attributed_at: str | None = None,
):
    if impression_id is None:
        return "none"
    existing = con.execute(
        "SELECT id,read_id,label,label_kind,confidence FROM recommendation_outcomes WHERE impression_id=? AND event_id=?",
        (impression_id, event_id),
    ).fetchone()
    if existing and (
        existing["read_id"] == read_id
        and float(existing["label"]) == float(label)
        and existing["label_kind"] == label_kind
        and float(existing["confidence"]) == float(confidence)
    ):
        return "unchanged"
    con.execute(
        "INSERT INTO recommendation_outcomes(impression_id,event_id,read_id,label,label_kind,confidence,attributed_at) "
        "VALUES(?,?,?,?,?,?,?) ON CONFLICT(impression_id,event_id) DO UPDATE SET "
        "read_id=excluded.read_id,label=excluded.label,label_kind=excluded.label_kind,"
        "confidence=excluded.confidence,attributed_at=excluded.attributed_at",
        (
            impression_id,
            event_id,
            read_id,
            label,
            label_kind,
            confidence,
            attributed_at or utc_now(),
        ),
    )
    return "updated" if existing else "created"


def record_event_in_connection(
    con,
    *,
    event_key: str,
    candidate_id: int,
    event_type: str,
    run_id: str | None = None,
    value: float | None = None,
    source: str = "ui",
    metadata: dict[str, Any] | None = None,
    occurred_at: str | None = None,
    label: float | None = None,
    label_kind: str | None = None,
    confidence: float | None = None,
    read_id: int | None = None,
    clear_read_outcome: bool = False,
):
    """Insert one validated event inside a caller-owned transaction."""

    _validate_event_key(event_key)
    _validate_event_type(event_type)
    candidate_id = int(candidate_id)
    if candidate_id <= 0 or not _candidate_exists(con, candidate_id):
        raise ValueError("Recommendation not found")
    if run_id is not None:
        _validate_identifier(run_id, "recommendation run")
        if _run_impression(con, run_id, candidate_id) is None:
            raise ValueError("Recommendation run does not contain this candidate")
    value = _validate_value(value)
    if not isinstance(source, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.:-]{0,31}", source):
        raise ValueError("Invalid event source")
    encoded_metadata = _json_metadata(metadata)
    timestamp = occurred_at or utc_now()
    existing = con.execute(
        "SELECT id,event_key,run_id,candidate_id,event_type,value,occurred_at,metadata "
        "FROM recommendation_events WHERE event_key=?",
        (event_key,),
    ).fetchone()
    read_changed = False
    effective_run_id = run_id
    active_import = None
    if not existing and event_type == "librarr_import":
        latest_lifecycle = con.execute(
            "SELECT id,event_key,run_id,event_type FROM recommendation_events "
            "WHERE candidate_id=? AND event_type IN "
            "('save','reject','maybe_later','restore','read','librarr_import') "
            "ORDER BY datetime(occurred_at) DESC, id DESC LIMIT 1",
            (candidate_id,),
        ).fetchone()
        if latest_lifecycle and latest_lifecycle["event_type"] == "librarr_import":
            active_import = latest_lifecycle
    if existing:
        if not _existing_event_matches(
            existing,
            run_id=run_id,
            candidate_id=candidate_id,
            event_type=event_type,
            value=value,
            metadata=encoded_metadata,
        ):
            raise ValueError("Event key was already used for a different event")
        event_id = int(existing["id"])
        duplicate = True
        if (
            event_type == "read"
            and run_id is None
            and label is None
            and not clear_read_outcome
        ):
            effective_run_id = existing["run_id"]
        if event_type == "read" and (
            existing["run_id"] != effective_run_id
            or not _values_equal(existing["value"], value)
            or existing["metadata"] != encoded_metadata
            or (occurred_at is not None and existing["occurred_at"] != timestamp)
        ):
            con.execute(
                "UPDATE recommendation_events SET run_id=?,value=?,occurred_at=?,metadata=? WHERE id=?",
                (effective_run_id, value, timestamp, encoded_metadata, event_id),
            )
            read_changed = True
    elif active_import is not None:
        event_id = int(active_import["id"])
        event_key = str(active_import["event_key"])
        if active_import["run_id"] is None and run_id is not None:
            con.execute(
                "UPDATE recommendation_events SET run_id=? WHERE id=?",
                (run_id, event_id),
            )
            effective_run_id = run_id
        else:
            effective_run_id = active_import["run_id"] or run_id
        duplicate = True
    else:
        cursor = con.execute(
            "INSERT INTO recommendation_events(event_key,run_id,candidate_id,event_type,value,source,occurred_at,metadata) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (
                event_key,
                run_id,
                candidate_id,
                event_type,
                value,
                source,
                timestamp,
                encoded_metadata,
            ),
        )
        event_id = int(cursor.lastrowid)
        duplicate = False
    if event_type == "visible" and run_id is not None:
        con.execute(
            "UPDATE recommendation_impressions SET visible_at=COALESCE(visible_at,?) "
            "WHERE run_id=? AND candidate_id=?",
            (timestamp, run_id, candidate_id),
        )
    impression = None
    outcome_at = None
    read_kind_marks = ",".join("?" for _ in READ_OUTCOME_LABEL_KINDS)
    deleted_superseded = 0
    if label is not None:
        label = _validate_value(label)
        confidence = 0.5 if confidence is None else float(confidence)
        if not 0 <= confidence <= 1:
            raise ValueError("Outcome confidence must be between 0 and 1")
        if (
            active_import is not None
            and con.execute(
                "SELECT 1 FROM recommendation_outcomes WHERE event_id=? LIMIT 1",
                (event_id,),
            ).fetchone()
            is not None
        ):
            impression = None
            outcome_status = "unchanged"
        else:
            impression = _find_latest_impression(con, candidate_id, effective_run_id)
            if event_type == "read":
                if impression is None:
                    deleted_superseded = con.execute(
                        f"DELETE FROM recommendation_outcomes "
                        f"WHERE event_id=? AND label_kind IN ({read_kind_marks})",
                        (event_id, *READ_OUTCOME_LABEL_KINDS),
                    ).rowcount
                else:
                    deleted_superseded = con.execute(
                        f"DELETE FROM recommendation_outcomes "
                        f"WHERE event_id=? AND impression_id!=? AND label_kind IN ({read_kind_marks})",
                        (event_id, int(impression["id"]), *READ_OUTCOME_LABEL_KINDS),
                    ).rowcount
            outcome_at = utc_now()
            outcome_status = _record_outcome(
                con,
                impression_id=int(impression["id"]) if impression else None,
                event_id=event_id,
                read_id=read_id,
                label=float(label),
                label_kind=label_kind or event_type,
                confidence=confidence,
                attributed_at=outcome_at,
            )
            if outcome_status == "created" and deleted_superseded > 0:
                outcome_status = "updated"
    else:
        if event_type == "read" and duplicate and clear_read_outcome:
            deleted_superseded = con.execute(
                f"DELETE FROM recommendation_outcomes "
                f"WHERE event_id=? AND label_kind IN ({read_kind_marks})",
                (event_id, *READ_OUTCOME_LABEL_KINDS),
            ).rowcount
        outcome_status = "none"
    archived_revision: int | None = None
    if (
        not duplicate
        or read_changed
        or (event_type == "read" and (outcome_status == "updated" or deleted_superseded > 0))
    ):
        archived_revision = archive_recommendation_event(
            con,
            event_key=event_key,
            run_id=effective_run_id,
            candidate_id=candidate_id,
            event_type=event_type,
            value=value,
            source=source,
            occurred_at=timestamp,
        )
    elif active_import is not None and outcome_status in {"created", "updated"}:
        rev_row = con.execute(
            "SELECT MAX(revision) revision FROM recommendation_evidence_events WHERE event_key=?",
            (event_key,),
        ).fetchone()
        archived_revision = (
            int(rev_row["revision"])
            if rev_row and rev_row["revision"] is not None
            else archive_recommendation_event(
                con,
                event_key=event_key,
                run_id=effective_run_id,
                candidate_id=candidate_id,
                event_type=event_type,
                value=value,
                source=source,
                occurred_at=timestamp,
            )
        )
    if (
        archived_revision is not None
        and impression is not None
        and label is not None
        and (read_changed or outcome_status in {"created", "updated"})
    ):
        archive_recommendation_outcome(
            con,
            event_key=event_key,
            event_revision=archived_revision,
            candidate_id=candidate_id,
            impression=impression,
            label=float(label),
            label_kind=label_kind or event_type,
            confidence=float(confidence),
            attributed_at=outcome_at or utc_now(),
        )
    return {"id": event_id, "duplicate": duplicate, "outcome": outcome_status}


def record_events(events: Iterable[dict[str, Any]]) -> dict[str, Any]:
    values = list(events)
    if not values or len(values) > 100:
        raise ValueError("Send between 1 and 100 recommendation events")
    accepted = 0
    duplicates = 0
    ids: list[int] = []
    with transaction() as con:
        for event in values:
            result = record_event_in_connection(con, **event)
            ids.append(result["id"])
            if result["duplicate"]:
                duplicates += 1
            else:
                accepted += 1
    return {"accepted": accepted, "duplicates": duplicates, "ids": ids}


def _read_time(value: Any):
    raw = str(value or "").strip()
    if not raw:
        return None, False
    try:
        if len(raw) == 10:
            try:
                parsed = datetime.fromisoformat(raw)
            except ValueError:
                parsed = datetime.strptime(raw, "%Y/%m/%d")
            return parsed.replace(tzinfo=timezone.utc), True
        try:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            parsed = datetime.strptime(raw, "%Y/%m/%d")
    except (TypeError, ValueError):
        return None, False
    return parsed.replace(tzinfo=parsed.tzinfo or timezone.utc).astimezone(timezone.utc), False


def _impression_precedes(impression, read_time: datetime, day_precision: bool) -> bool:
    impression_time, _ = _read_time(impression["presented_at"])
    if impression_time is None:
        return False
    # A Goodreads date without a time is deliberately strict: an exposure on
    # the same date could have happened after the book was finished.
    return impression_time.date() < read_time.date() if day_precision else impression_time < read_time


def _latest_preceding_impression(con, candidate_id: int, read_time: datetime, day_precision: bool):
    impression_rows = con.execute(
        "SELECT i.id,i.run_id,i.rank,i.score,i.propensity,i.presented_at,i.visible_at,"
        "r.metadata AS run_metadata "
        "FROM recommendation_impressions i "
        "LEFT JOIN recommendation_runs r ON r.id=i.run_id "
        "WHERE i.candidate_id=? "
        "ORDER BY COALESCE(i.visible_at,i.presented_at) DESC,i.id DESC",
        (candidate_id,),
    )
    return next(
        (
            item
            for item in impression_rows.fetchall()
            if is_discovery_run_metadata(item["run_metadata"])
            and _impression_precedes(item, read_time, day_precision)
        ),
        None,
    )


def _read_label(read: dict[str, Any]):
    rating = read.get("rating")
    if rating is None:
        return 0.75, "completed_unrated", 0.4
    try:
        rating = float(rating)
    except (TypeError, ValueError):
        return 0.75, "completed_unrated", 0.4
    if rating >= 4:
        return 1.0, "rating_positive", 1.0
    if rating <= 2:
        return 0.0, "rating_negative", 1.0
    return 0.5, "rating_neutral", 0.25


def _impression_sort_key(impression) -> tuple[datetime, int]:
    raw_time = impression["visible_at"] or impression["presented_at"]
    parsed, _ = _read_time(raw_time)
    if parsed is None:
        parsed = datetime.min.replace(tzinfo=timezone.utc)
    return (parsed, int(impression["id"]))


def _candidate_quality_attribution_projection(con) -> str:
    available_quality_cols = {
        str(col[1])
        for col in con.execute("PRAGMA table_info(candidate_quality)").fetchall()
    }
    ol_expr = "q.openlibrary_work_id" if "openlibrary_work_id" in available_quality_cols else "''"
    provider_id_expr = "q.provider_id" if "provider_id" in available_quality_cols else "''"
    verified_expr = "COALESCE(q.isbn_verified,0)" if "isbn_verified" in available_quality_cols else "0"
    version_expr = "q.audit_version" if "audit_version" in available_quality_cols else "''"
    return (
        f"CASE WHEN COALESCE(q.quality_status,'')!='quarantine' THEN {ol_expr} ELSE '' END AS quality_openlibrary_work_id,"
        "CASE WHEN COALESCE(q.quality_status,'')!='quarantine' THEN q.work_id ELSE '' END AS quality_work_id,"
        "CASE WHEN COALESCE(q.quality_status,'')!='quarantine' THEN q.provider ELSE '' END AS quality_provider,"
        f"CASE WHEN COALESCE(q.quality_status,'')!='quarantine' THEN {provider_id_expr} ELSE '' END AS quality_provider_id,"
        "CASE WHEN COALESCE(q.quality_status,'')!='quarantine' THEN q.isbn13 ELSE '' END AS quality_isbn13,"
        "CASE WHEN COALESCE(q.quality_status,'')!='quarantine' THEN q.isbn10 ELSE '' END AS quality_isbn10,"
        f"CASE WHEN COALESCE(q.quality_status,'')!='quarantine' THEN {verified_expr} ELSE 0 END AS quality_isbn_verified,"
        f"q.quality_status quality_status,{version_expr} quality_audit_version"
    )


def _attribute_read_outcomes_in_connection(con) -> dict[str, int]:
    from .ingestion import read_identity_rows_with_current_verified_work_ids

    scanned = created = updated = attributed = 0
    raw_reads = [dict(item) for item in con.execute("SELECT * FROM reads ORDER BY id").fetchall()]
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
    reads = read_identity_rows_with_current_verified_work_ids(raw_reads, read_metadata_rows)

    quality_projection = _candidate_quality_attribution_projection(con)
    candidates = [
        dict(item)
        for item in con.execute(
            "SELECT c.id,c.title,c.author,c.source_url,c.status,c.score,c.isbn13,c.isbn10,"
            f"{quality_projection} "
            "FROM candidates c "
            "LEFT JOIN candidate_quality q ON q.candidate_id=c.id "
            "ORDER BY c.id"
        ).fetchall()
    ]
    by_any_match_key: dict[tuple[str, ...], list[dict[str, Any]]] = defaultdict(list)
    by_exact_match_key: dict[tuple[str, ...], list[dict[str, Any]]] = defaultdict(list)
    for item in candidates:
        cand_exact, cand_prefix = book_row_exact_and_prefix_match_keys(item)
        for key in cand_exact:
            by_exact_match_key[key].append(item)
            by_any_match_key[key].append(item)
        for key in cand_prefix:
            by_any_match_key[key].append(item)

    existing_read_events_by_read_id: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for event_row in con.execute(
        "SELECT id,event_key,run_id,candidate_id,occurred_at,metadata "
        "FROM recommendation_events WHERE event_type='read'"
    ).fetchall():
        event_dict = dict(event_row)
        key = str(event_dict["event_key"])
        parts = key.split(":")
        if len(parts) == 2 and parts[0] == "read" and parts[1].isdigit():
            existing_read_events_by_read_id[int(parts[1])].append(event_dict)
        elif len(parts) == 3 and parts[0] == "read" and parts[1].isdigit():
            existing_read_events_by_read_id[int(parts[1])].append(event_dict)
        elif len(parts) == 3 and parts[0] == "manual-read" and parts[2].isdigit():
            existing_read_events_by_read_id[int(parts[2])].append(event_dict)

    eligible_reads: list[
        tuple[
            dict[str, Any],
            int,
            datetime,
            bool,
            dict[int, dict[str, Any]],
            list[dict[str, Any]],
            dict[str, str],
            float | None,
            Any,
        ]
    ] = []
    needed_candidate_ids: set[int] = set()
    for read in reads:
        scanned += 1
        read_id = int(read["id"])
        read_exact, read_prefix = book_row_exact_and_prefix_match_keys(read)
        matched_by_id: dict[int, dict[str, Any]] = {}
        for key in read_exact:
            for item in by_any_match_key.get(key, ()):
                matched_by_id[int(item["id"])] = item
        for key in read_prefix:
            for item in by_exact_match_key.get(key, ()):
                matched_by_id[int(item["id"])] = item

        read_time, day_precision = _read_time(read.get("read_at"))
        source = str(read.get("source") or "").strip().casefold()
        if read_time is None and source not in HISTORICAL_READ_SOURCES:
            read_time, day_precision = _read_time(read.get("created_at"))

        existing_events = existing_read_events_by_read_id.get(read_id, [])
        metadata = {
            "read_source": str(read.get("source") or "unknown")[:32],
            "time_precision": "day" if day_precision else "timestamp",
        }
        read_value = float(read["rating"]) if read.get("rating") is not None else None
        occurred_at = read.get("read_at") or read.get("created_at") or utc_now()

        # Candidate foreign keys cascade on delete, so any surviving read event
        # points to a live catalog candidate that this read no longer matches.
        if not matched_by_id:
            for existing_event in existing_events:
                record_event_in_connection(
                    con,
                    event_key=str(existing_event["event_key"]),
                    candidate_id=int(existing_event["candidate_id"]),
                    event_type="read",
                    run_id=None,
                    value=read_value,
                    source="read_import",
                    metadata=metadata,
                    occurred_at=occurred_at,
                    clear_read_outcome=True,
                )
            continue

        if any(
            str(ev.get("event_key") or "").startswith("manual-read:")
            and _event_marked_historical(ev.get("metadata"))
            for ev in existing_events
        ):
            continue

        # Preserve earlier attributed labels when a later import omits dates for
        # a still-matching book; only an explicit read_time that precedes
        # exposures (or a lost identity match above) clears attribution.
        if read_time is None:
            continue

        eligible_reads.append(
            (
                read,
                read_id,
                read_time,
                day_precision,
                matched_by_id,
                existing_events,
                metadata,
                read_value,
                occurred_at,
            )
        )
        needed_candidate_ids.update(matched_by_id)

    impression_rows_by_candidate: dict[int, list[sqlite3.Row]] = {}
    impression_run_ids: set[str] = set()
    sorted_candidate_ids = sorted(needed_candidate_ids)
    for start in range(0, len(sorted_candidate_ids), IMPRESSION_QUERY_CHUNK_SIZE):
        chunk = sorted_candidate_ids[start : start + IMPRESSION_QUERY_CHUNK_SIZE]
        placeholders = ",".join("?" for _ in chunk)
        for item in con.execute(
            "SELECT id,run_id,candidate_id,rank,score,propensity,presented_at,visible_at "
            f"FROM recommendation_impressions WHERE candidate_id IN ({placeholders}) "
            "ORDER BY candidate_id, COALESCE(visible_at,presented_at) DESC, id DESC",
            chunk,
        ).fetchall():
            impression_rows_by_candidate.setdefault(int(item["candidate_id"]), []).append(item)
            if item["run_id"]:
                impression_run_ids.add(str(item["run_id"]))

    run_metadata_by_id: dict[str, Any] = {}
    sorted_run_ids = sorted(impression_run_ids)
    for start in range(0, len(sorted_run_ids), IMPRESSION_QUERY_CHUNK_SIZE):
        chunk = sorted_run_ids[start : start + IMPRESSION_QUERY_CHUNK_SIZE]
        placeholders = ",".join("?" for _ in chunk)
        for run_row in con.execute(
            f"SELECT id,metadata FROM recommendation_runs WHERE id IN ({placeholders})",
            chunk,
        ).fetchall():
            run_metadata_by_id[str(run_row["id"])] = run_row["metadata"]

    for (
        read,
        read_id,
        read_time,
        day_precision,
        matched_by_id,
        existing_events,
        metadata,
        read_value,
        occurred_at,
    ) in eligible_reads:
        exact_identity = book_identity(read["title"], read["author"])
        read_isbn_keys = _isbn_match_keys(read)
        impressions_by_candidate: dict[int, Any] = {
            cand_id: next(
                (
                    item
                    for item in impression_rows_by_candidate.get(cand_id, ())
                    if is_discovery_run_metadata(run_metadata_by_id.get(str(item["run_id"])))
                    and _impression_precedes(item, read_time, day_precision)
                ),
                None,
            )
            for cand_id in matched_by_id
        }

        def _candidate_rank_key(item: dict[str, Any]):
            cand_id = int(item["id"])
            imp = impressions_by_candidate[cand_id]
            imp_sort = (
                _impression_sort_key(imp)
                if imp is not None
                else (datetime.min.replace(tzinfo=timezone.utc), 0)
            )
            return (
                1 if book_identity(item["title"], item["author"]) == exact_identity else 0,
                1 if bool(read_isbn_keys and (_isbn_match_keys(item) & read_isbn_keys)) else 0,
                1 if imp is not None else 0,
                1 if str(item.get("status") or "") not in INACTIVE_CANDIDATE_STATUSES else 0,
                float(item.get("score") or 0.0),
                imp_sort,
                -cand_id,
            )
        candidate = max(matched_by_id.values(), key=_candidate_rank_key)
        candidate_id = int(candidate["id"])
        impression = impressions_by_candidate[candidate_id]
        if impression is None:
            for existing_event in existing_events:
                record_event_in_connection(
                    con,
                    event_key=str(existing_event["event_key"]),
                    candidate_id=int(existing_event["candidate_id"]),
                    event_type="read",
                    run_id=None,
                    value=read_value,
                    source="read_import",
                    metadata=metadata,
                    occurred_at=occurred_at,
                    clear_read_outcome=True,
                )
            continue

        label, label_kind, confidence = _read_label(read)
        manual_event_key = f"manual-read:{candidate_id}:{read_id:08d}"
        default_event_key = f"read:{read_id:08d}"
        existing_by_key = {str(item["event_key"]): item for item in existing_events}
        if manual_event_key in existing_by_key:
            event_key = manual_event_key
        elif (
            default_event_key not in existing_by_key
            or int(existing_by_key[default_event_key]["candidate_id"]) == candidate_id
        ):
            event_key = default_event_key
        else:
            event_key = f"read:{read_id:08d}:{candidate_id}"

        for existing_event in existing_events:
            if str(existing_event["event_key"]) != event_key:
                record_event_in_connection(
                    con,
                    event_key=str(existing_event["event_key"]),
                    candidate_id=int(existing_event["candidate_id"]),
                    event_type="read",
                    run_id=None,
                    value=read_value,
                    source="read_import",
                    metadata=metadata,
                    occurred_at=occurred_at,
                    clear_read_outcome=True,
                )

        result = record_event_in_connection(
            con,
            event_key=event_key,
            candidate_id=candidate_id,
            event_type="read",
            run_id=str(impression["run_id"]),
            value=read_value,
            source="read_import",
            metadata=metadata,
            occurred_at=occurred_at,
            label=label,
            label_kind=label_kind,
            confidence=confidence,
            read_id=read_id,
        )
        if result["outcome"] == "created":
            created += 1
        elif result["outcome"] == "updated":
            updated += 1
        if result["outcome"] in {"created", "updated"}:
            attributed += 1
    return {
        "reads_scanned": scanned,
        "outcomes_created": created,
        "outcomes_updated": updated,
        "reads_attributed": attributed,
    }


def _event_marked_historical(raw_metadata: Any) -> bool:
    try:
        parsed = json.loads(raw_metadata or "{}")
    except (TypeError, ValueError):
        return False
    return isinstance(parsed, dict) and parsed.get("historical") is True


def attribute_read_outcomes(connection=None) -> dict[str, int]:
    """Join imported reads to the latest preceding recommendation exposure.

    No exposure means no outcome. This function is safe to call repeatedly;
    event and outcome keys are stable across Goodreads re-imports. Historical
    imports need an explicit completion date; their creation time is import
    time, not evidence of when the book was read. If a later import omits a
    completion date for a still-matching book, previously attributed outcomes
    are preserved; if a read stops matching any catalog candidate or its
    explicit completion date moves before all exposures, prior read outcomes
    are cleared.
    """

    if connection is not None:
        return _attribute_read_outcomes_in_connection(connection)
    with transaction() as con:
        return _attribute_read_outcomes_in_connection(con)


def sync_read_rating_in_connection(con, read: dict[str, Any]) -> dict[str, int]:
    """Synchronize read telemetry and attributed outcomes after an inline rating edit."""

    read_id = int(read["id"])
    rating_raw = read.get("rating")
    rating_value = _validate_value(float(rating_raw) if rating_raw is not None else None)
    label, label_kind, confidence = _read_label(read)

    existing_events = [
        dict(item)
        for item in con.execute(
            "SELECT * FROM recommendation_events "
            "WHERE event_type='read' AND ("
            "event_key=? OR event_key GLOB ? OR event_key GLOB ? OR "
            "id IN (SELECT event_id FROM recommendation_outcomes WHERE read_id=?)"
            ") ORDER BY id",
            (
                f"read:{read_id:08d}",
                f"read:{read_id:08d}:*",
                f"manual-read:*:{read_id:08d}",
                read_id,
            ),
        ).fetchall()
    ]

    events_updated = outcomes_created = outcomes_updated = 0
    if existing_events:
        for ev in existing_events:
            event_id = int(ev["id"])
            event_key = str(ev["event_key"])
            candidate_id = int(ev["candidate_id"])
            if not _candidate_exists(con, candidate_id):
                continue
            run_id = str(ev["run_id"]) if ev.get("run_id") is not None else None
            impression = (
                _run_impression(con, run_id, candidate_id)
                if run_id is not None
                else None
            )
            if impression is not None and not is_discovery_run_metadata(
                impression["run_metadata"]
            ):
                impression = None
            if impression is None:
                impression = con.execute(
                    "SELECT i.id,i.run_id,i.rank,i.score,i.propensity,i.presented_at,i.visible_at,"
                    "r.metadata AS run_metadata "
                    "FROM recommendation_outcomes o "
                    "JOIN recommendation_impressions i ON i.id=o.impression_id "
                    "LEFT JOIN recommendation_runs r ON r.id=i.run_id "
                    "WHERE o.event_id=? AND o.read_id=? "
                    "ORDER BY o.id DESC LIMIT 1",
                    (event_id, read_id),
                ).fetchone()
                if impression is not None and not is_discovery_run_metadata(
                    impression["run_metadata"]
                ):
                    impression = None
            existing_value = ev.get("value")
            value_changed = (existing_value is None) != (rating_value is None) or (
                existing_value is not None
                and rating_value is not None
                and float(existing_value) != float(rating_value)
            )
            timestamp = str(ev["occurred_at"]) if ev.get("occurred_at") else utc_now()
            archived_revision = None
            if value_changed:
                con.execute(
                    "UPDATE recommendation_events SET value=?,occurred_at=? WHERE id=?",
                    (rating_value, timestamp, event_id),
                )
                fallback_run_id = None
                if impression is None and run_id is not None:
                    run_row = con.execute(
                        "SELECT metadata FROM recommendation_runs WHERE id=?",
                        (run_id,),
                    ).fetchone()
                    if run_row is not None and is_discovery_run_metadata(run_row["metadata"]):
                        fallback_run_id = run_id
                archive_run_id = (
                    str(impression["run_id"])
                    if impression is not None and impression["run_id"] is not None
                    else fallback_run_id
                )
                if archive_run_id:
                    archived_revision = archive_recommendation_event(
                        con,
                        event_key=event_key,
                        run_id=archive_run_id,
                        candidate_id=candidate_id,
                        event_type="read",
                        value=rating_value,
                        source=str(ev.get("source") or "read_import"),
                        occurred_at=timestamp,
                    )
            events_updated += 1
            if impression is not None:
                outcome_at = utc_now()
                outcome_status = _record_outcome(
                    con,
                    impression_id=int(impression["id"]),
                    event_id=event_id,
                    read_id=read_id,
                    label=float(label),
                    label_kind=label_kind,
                    confidence=float(confidence),
                    attributed_at=outcome_at,
                )
                if outcome_status == "created":
                    outcomes_created += 1
                elif outcome_status == "updated":
                    outcomes_updated += 1
                if outcome_status in {"created", "updated"}:
                    if archived_revision is None:
                        archived_revision = archive_recommendation_event(
                            con,
                            event_key=event_key,
                            run_id=str(impression["run_id"]),
                            candidate_id=candidate_id,
                            event_type="read",
                            value=rating_value,
                            source=str(ev.get("source") or "read_import"),
                            occurred_at=timestamp,
                        )
                    if archived_revision is not None:
                        archive_recommendation_outcome(
                            con,
                            event_key=event_key,
                            event_revision=archived_revision,
                            candidate_id=candidate_id,
                            impression=impression,
                            label=float(label),
                            label_kind=label_kind,
                            confidence=float(confidence),
                            attributed_at=outcome_at,
                        )
        return {
            "events_updated": events_updated,
            "outcomes_created": outcomes_created,
            "outcomes_updated": outcomes_updated,
        }

    target_identity = book_identity(read["title"], read["author"])
    candidates = [
        dict(item) for item in con.execute("SELECT id,title,author FROM candidates").fetchall()
    ]
    candidate = next(
        (
            item
            for item in candidates
            if book_identity(item["title"], item["author"]) == target_identity
        ),
        None,
    )
    if not candidate:
        return {
            "events_updated": 0,
            "outcomes_created": 0,
            "outcomes_updated": 0,
        }

    read_time, day_precision = _read_time(read.get("read_at"))
    source = str(read.get("source") or "").strip().casefold()
    if read_time is None and source not in HISTORICAL_READ_SOURCES:
        read_time, day_precision = _read_time(read.get("created_at"))
    if read_time is None:
        return {
            "events_updated": 0,
            "outcomes_created": 0,
            "outcomes_updated": 0,
        }

    impression = _latest_preceding_impression(con, int(candidate["id"]), read_time, day_precision)
    if impression is None:
        return {
            "events_updated": 0,
            "outcomes_created": 0,
            "outcomes_updated": 0,
        }

    metadata = {
        "read_source": str(read.get("source") or "unknown")[:32],
        "time_precision": "day" if day_precision else "timestamp",
    }
    result = record_event_in_connection(
        con,
        event_key=f"read:{read_id:08d}",
        candidate_id=int(candidate["id"]),
        event_type="read",
        run_id=str(impression["run_id"]),
        value=rating_value,
        source="read_import",
        metadata=metadata,
        occurred_at=read.get("read_at") or read.get("created_at") or utc_now(),
        label=label,
        label_kind=label_kind,
        confidence=confidence,
        read_id=read_id,
    )
    if result["outcome"] == "created":
        outcomes_created += 1
    elif result["outcome"] == "updated":
        outcomes_updated += 1
    return {
        "events_updated": 1,
        "outcomes_created": outcomes_created,
        "outcomes_updated": outcomes_updated,
    }


def reconcile_read_outcomes_in_connection(
    con,
    read: Mapping[str, Any],
    *,
    read_at_updated: bool = False,
    force_historical: bool = False,
) -> dict[str, Any]:
    """Reconcile linked recommendation_events and recommendation_outcomes for one read.

    Rating-only updates delegate to ``sync_read_rating_in_connection`` so stored
    run linkage is preserved even if live impressions were rotated. Completion-date
    and historical-triage updates re-evaluate preceding exposures and retract
    superseded archived outcomes without deleting append-only evidence rows.
    """

    read_row = dict(read)
    if not read_at_updated and not force_historical:
        synced = sync_read_rating_in_connection(con, read_row)
        if synced["outcomes_updated"]:
            outcome_state = "updated"
        elif synced["outcomes_created"]:
            outcome_state = "created"
        else:
            outcome_state = "none"
        return {
            "outcome": outcome_state,
            "outcomes_deleted": 0,
            **synced,
        }

    read_id = int(read_row["id"])
    label_placeholders = ",".join("?" for _ in READ_OUTCOME_LABEL_KINDS)
    existing_events = [
        dict(item)
        for item in con.execute(
            "SELECT id,event_key,candidate_id,run_id,value,source,metadata,occurred_at "
            "FROM recommendation_events "
            "WHERE event_type='read' AND ("
            "event_key=? OR event_key GLOB ? OR event_key GLOB ? OR "
            "id IN (SELECT event_id FROM recommendation_outcomes WHERE read_id=?)"
            ") ORDER BY id ASC",
            (
                f"read:{read_id:08d}",
                f"read:{read_id:08d}:*",
                f"manual-read:[0-9]*:{read_id:08d}",
                read_id,
            ),
        ).fetchall()
    ]
    chosen: dict[str, Any] | None = None
    candidate_id: int | None = None
    event_key: str | None = None
    event_source = "read_import"
    existing_meta: dict[str, Any] = {}
    if existing_events:
        chosen = next(
            (item for item in existing_events if str(item["event_key"]).startswith("manual-read:")),
            existing_events[0],
        )
        candidate_id = int(chosen["candidate_id"])
        event_key = str(chosen["event_key"])
        event_source = str(chosen["source"] or "manual_read")
        try:
            existing_meta = json.loads(chosen["metadata"] or "{}")
        except (TypeError, ValueError):
            existing_meta = {}
        if not _candidate_exists(con, candidate_id):
            candidate_id = None
            chosen = None
    if candidate_id is None:
        target_identity = book_identity(read_row.get("title", ""), read_row.get("author", ""))
        read_exact, read_prefix = book_row_exact_and_prefix_match_keys(read_row)
        quality_projection = _candidate_quality_attribution_projection(con)
        for item in con.execute(
            "SELECT c.id,c.title,c.author,c.source_url,c.isbn13,c.isbn10,"
            f"{quality_projection} "
            "FROM candidates c LEFT JOIN candidate_quality q ON q.candidate_id=c.id "
            "ORDER BY c.id ASC"
        ).fetchall():
            row_dict = dict(item)
            cand_exact, cand_prefix = book_row_exact_and_prefix_match_keys(row_dict)
            if (
                book_identity(row_dict["title"], row_dict["author"]) == target_identity
                or bool(read_exact & (cand_exact | cand_prefix))
                or bool(read_prefix & cand_exact)
            ):
                candidate_id = int(row_dict["id"])
                event_key = f"read:{read_id:08d}"
                event_source = "read_import"
                break
    if candidate_id is None or event_key is None:
        removed = con.execute(
            f"DELETE FROM recommendation_outcomes WHERE read_id=? AND label_kind IN ({label_placeholders})",
            (read_id, *READ_OUTCOME_LABEL_KINDS),
        ).rowcount
        return {"outcome": "deleted" if removed else "none", "outcomes_deleted": max(0, int(removed))}

    read_time, day_precision = _read_time(read_row.get("read_at"))
    source_name = str(read_row.get("source") or "").strip().casefold()
    if read_time is None and source_name not in HISTORICAL_READ_SOURCES:
        read_time, day_precision = _read_time(read_row.get("created_at"))

    existing_outcomes = con.execute(
        f"SELECT id,impression_id,event_id FROM recommendation_outcomes "
        f"WHERE read_id=? AND label_kind IN ({label_placeholders})",
        (read_id, *READ_OUTCOME_LABEL_KINDS),
    ).fetchall()
    was_historical_triage = bool(existing_meta.get("historical") is True)
    skip_attribution = force_historical or (
        was_historical_triage and not read_at_updated and not existing_outcomes
    )

    impression = None
    if read_time is not None and not skip_attribution:
        impression = _latest_preceding_impression(con, candidate_id, read_time, day_precision)

    rating_value = (
        _validate_value(float(read_row["rating"]))
        if read_row.get("rating") is not None
        else None
    )
    label, label_kind, confidence = _read_label(read_row)
    metadata: dict[str, Any] = {
        "read_source": str(read_row.get("source") or "unknown")[:32],
        "time_precision": (
            "unknown"
            if read_time is None
            else ("day" if day_precision else "timestamp")
        ),
    }
    if skip_attribution:
        metadata["historical"] = True
    encoded_metadata = _json_metadata(metadata)

    target_run_id: str | None = str(impression["run_id"]) if impression is not None else None
    occurred_at = (
        str(read_row["read_at"])
        if read_row.get("read_at")
        else (
            str(chosen["occurred_at"])
            if chosen and chosen.get("occurred_at")
            else str(read_row.get("created_at") or utc_now())
        )
    )

    event_id: int | None = None
    archived_revision: int | None = None
    if chosen is not None:
        event_id = int(chosen["id"])
        value_changed = not _values_equal(chosen["value"], rating_value)
        run_changed = chosen["run_id"] != target_run_id
        metadata_changed = chosen["metadata"] != encoded_metadata
        occurred_changed = chosen["occurred_at"] != occurred_at
        if value_changed or run_changed or metadata_changed or occurred_changed:
            con.execute(
                "UPDATE recommendation_events "
                "SET run_id=?,value=?,metadata=?,occurred_at=? WHERE id=?",
                (target_run_id, rating_value, encoded_metadata, occurred_at, event_id),
            )
        if value_changed or run_changed or occurred_changed or impression is None:
            archived_revision = archive_recommendation_event(
                con,
                event_key=event_key,
                run_id=target_run_id,
                candidate_id=candidate_id,
                event_type="read",
                value=rating_value,
                source=event_source,
                occurred_at=occurred_at,
            )
    elif impression is not None:
        _validate_event_key(event_key)
        cursor = con.execute(
            "INSERT INTO recommendation_events(event_key,run_id,candidate_id,event_type,value,source,occurred_at,metadata) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (
                event_key,
                target_run_id,
                candidate_id,
                "read",
                rating_value,
                event_source,
                occurred_at,
                encoded_metadata,
            ),
        )
        event_id = int(cursor.lastrowid)
        archived_revision = archive_recommendation_event(
            con,
            event_key=event_key,
            run_id=target_run_id,
            candidate_id=candidate_id,
            event_type="read",
            value=rating_value,
            source=event_source,
            occurred_at=occurred_at,
        )

    for other_event in existing_events:
        other_id = int(other_event["id"])
        if event_id is not None and other_id == event_id:
            continue
        if other_event.get("run_id") is not None:
            con.execute(
                "UPDATE recommendation_events SET run_id=NULL,value=?,occurred_at=? WHERE id=?",
                (rating_value, occurred_at, other_id),
            )
        archive_recommendation_event(
            con,
            event_key=str(other_event["event_key"]),
            run_id=None,
            candidate_id=int(other_event["candidate_id"]),
            event_type="read",
            value=rating_value,
            source=str(other_event.get("source") or "read_import"),
            occurred_at=occurred_at,
        )

    event_ids = [int(item["id"]) for item in existing_events]
    if event_id is not None and event_id not in event_ids:
        event_ids.append(event_id)

    if impression is None or event_id is None:
        if event_ids:
            event_placeholders = ",".join("?" for _ in event_ids)
            removed = con.execute(
                f"DELETE FROM recommendation_outcomes "
                f"WHERE (read_id=? OR event_id IN ({event_placeholders})) "
                f"AND label_kind IN ({label_placeholders})",
                (read_id, *event_ids, *READ_OUTCOME_LABEL_KINDS),
            ).rowcount
        else:
            removed = con.execute(
                f"DELETE FROM recommendation_outcomes "
                f"WHERE read_id=? AND label_kind IN ({label_placeholders})",
                (read_id, *READ_OUTCOME_LABEL_KINDS),
            ).rowcount
        return {
            "outcome": "deleted" if removed else "none",
            "outcomes_deleted": max(0, int(removed)),
        }

    outcome_at = utc_now()
    result_outcome = _record_outcome(
        con,
        impression_id=int(impression["id"]),
        event_id=event_id,
        read_id=read_id,
        label=float(label),
        label_kind=label_kind,
        confidence=confidence,
        attributed_at=outcome_at,
    )
    if result_outcome in {"created", "updated"}:
        if archived_revision is None:
            archived_revision = archive_recommendation_event(
                con,
                event_key=event_key,
                run_id=target_run_id,
                candidate_id=candidate_id,
                event_type="read",
                value=rating_value,
                source=event_source,
                occurred_at=occurred_at,
            )
        if archived_revision is not None:
            archive_recommendation_outcome(
                con,
                event_key=event_key,
                event_revision=archived_revision,
                candidate_id=candidate_id,
                impression=impression,
                label=float(label),
                label_kind=label_kind,
                confidence=confidence,
                attributed_at=outcome_at,
            )

    event_placeholders = ",".join("?" for _ in event_ids)
    removed = con.execute(
        f"DELETE FROM recommendation_outcomes "
        f"WHERE ((read_id=? OR event_id IN ({event_placeholders})) "
        f"AND NOT (impression_id=? AND event_id=?)) "
        f"AND label_kind IN ({label_placeholders})",
        (read_id, *event_ids, int(impression["id"]), event_id, *READ_OUTCOME_LABEL_KINDS),
    ).rowcount
    return {
        "outcome": result_outcome,
        "outcomes_deleted": max(0, int(removed)),
    }
