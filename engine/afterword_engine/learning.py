"""Recommendation telemetry and conservative outcome attribution.

This module records behavior without changing ranking. A run captures the
exact candidates, ranks, scores, and propensities returned to a caller. Later
actions and imported reads can then be joined to those observations without
treating a missing action as a negative label.
"""

from __future__ import annotations

import contextvars
import hashlib
import json
import logging
import math
import re
import sqlite3
import threading
import uuid
from collections import OrderedDict, defaultdict
from collections.abc import Iterable, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from starlette.background import BackgroundTasks

from .database import (
    IMPRESSION_EFFECTIVE_US_SQL,
    IMPRESSION_PRESENTED_US_SQL,
    RestoreEpochError,
    candidate_defer_return_sql,
    fetch_earliest_read_at_map,
    is_on_shortlist,
    read_restore_epoch,
    resolve_earliest_read_at,
    transaction,
)
from .event_reversals import (
    event_not_undo_compensation_sql,
    event_not_undone_feedback_sql,
)
from .decision_evidence import (
    POLICY,
    POLICY_VERSION,
    archive_recommendation_event,
    archive_recommendation_outcome,
    archive_served_exposures,
    evidence_erasure_count,
    next_recommendation_evidence_revision,
    persist_run_evidence,
)
from .identity import (
    CANDIDATE_QUALITY_IDENTITY_FIELDS,
    AsymmetricIdentityLookup,
    _isbn_match_keys,
    book_identity,
    book_row_exact_and_prefix_match_keys,
    candidate_quality_identity_json_array_projection,
    candidate_quality_identity_projection,
)
from .read_dates import normalized_date_sql
from .run_metadata import (
    DISCOVERY_RUN_STATUSES,
    is_discovery_exposure_item,
    is_discovery_exposure_snapshot,
    is_discovery_run_metadata,
)
from .tenancy import ProfileDeletedError, current_profile_id, profile_database_path


LOGGER = logging.getLogger(__name__)
_UNIX_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
EVENT_TYPES = {
    "visible",
    "detail_open",
    "source_open",
    "librarr_search",
    "librarr_import",
    "save",
    "reject",
    "maybe_later",
    "dnf",
    "restore",
    "read",
}
HISTORICAL_READ_SOURCES = frozenset(
    {
        "manual_history",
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
        "bibtex",
        "ris",
    }
)
INACTIVE_CANDIDATE_STATUSES = frozenset({"rejected", "maybe_later", "dnf", "hidden", "checked"})
READ_OUTCOME_LABEL_KINDS = (
    "completed_unrated",
    "rating_positive",
    "rating_negative",
    "rating_neutral",
)
EVENT_KEY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{7,127}$")
RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{7,127}$")
PROFILE_ID_RE = re.compile(r"^(?:legacy|[0-9a-f]{32})$")
MAX_METADATA_BYTES = 4096


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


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


def _validate_profile_id(value: str) -> str:
    if not isinstance(value, str) or not PROFILE_ID_RE.fullmatch(value):
        raise ValueError("Invalid profile identifier")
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


def _discover_impression_sql(alias: str = "recommendation_impressions") -> str:
    run_status_expr = (
        f"COALESCE(("
        f"SELECT CASE "
        f"WHEN r.metadata IS NULL OR r.metadata = '' THEN 'recommended' "
        f"WHEN json_valid(r.metadata) AND json_type(r.metadata) = 'object' "
        f"THEN CASE "
        f"WHEN json_type(r.metadata, '$.status') IS NULL "
        f"OR json_type(r.metadata, '$.status') = 'null' THEN 'recommended' "
        f"WHEN json_type(r.metadata, '$.status') = 'text' "
        f"THEN TRIM(json_extract(r.metadata, '$.status')) "
        f"ELSE '__invalid__' END "
        f"ELSE '__invalid__' END "
        f"FROM recommendation_runs r WHERE r.id = {alias}.run_id"
        f"), '__invalid__')"
    )
    snapshot_status_expr = (
        f"COALESCE(("
        f"SELECT CASE "
        f"WHEN e.candidate_snapshot_json IS NULL OR e.candidate_snapshot_json = '' "
        f"THEN 'recommended' "
        f"WHEN json_valid(e.candidate_snapshot_json) "
        f"AND json_type(e.candidate_snapshot_json) = 'object' "
        f"THEN CASE "
        f"WHEN json_type(e.candidate_snapshot_json, '$.status') IS NULL "
        f"OR json_type(e.candidate_snapshot_json, '$.status') = 'null' THEN 'recommended' "
        f"WHEN json_type(e.candidate_snapshot_json, '$.status') = 'text' "
        f"THEN TRIM(json_extract(e.candidate_snapshot_json, '$.status')) "
        f"ELSE '__invalid__' END "
        f"ELSE '__invalid__' END "
        f"FROM recommendation_evidence_exposures e "
        f"WHERE e.run_id = {alias}.run_id "
        f"AND e.candidate_id = {alias}.candidate_id"
        f"), 'recommended')"
    )
    return (
        f"CASE WHEN {run_status_expr} IN ('', 'recommended', 'all') "
        f"AND {snapshot_status_expr} IN ('', 'recommended') "
        f"AND NOT ("
        f"{run_status_expr} != 'recommended' "
        f"AND ("
        f"SELECT 1 FROM recommendation_evidence_exposures e "
        f"WHERE e.run_id = {alias}.run_id "
        f"AND e.candidate_id = {alias}.candidate_id "
        f"LIMIT 1"
        f") IS NULL "
        f"AND ("
        f"SELECT 1 FROM recommendation_events pe "
        f"WHERE pe.candidate_id = {alias}.candidate_id "
        f"AND pe.event_type IN ('save', 'reject', 'maybe_later', 'dnf', 'librarr_import') "
        f"AND julianday(pe.occurred_at) < julianday({alias}.presented_at) "
        f"AND ("
        f"SELECT 1 FROM recommendation_events re "
        f"WHERE re.candidate_id = {alias}.candidate_id "
        f"AND re.event_type = 'restore' "
        f"AND julianday(re.occurred_at) > julianday(pe.occurred_at) "
        f"AND julianday(re.occurred_at) <= julianday({alias}.presented_at) "
        f"LIMIT 1"
        f") IS NULL "
        f"LIMIT 1"
        f") IS NOT NULL"
        f") "
        f"THEN 1 ELSE 0 END"
    )


_DISCOVER_IMPRESSION_SQL = _discover_impression_sql()

_EVIDENCE_TASKS: ContextVar[BackgroundTasks | None] = ContextVar(
    "bookward_evidence_tasks", default=None
)


@contextmanager
def run_evidence_after_response(tasks: BackgroundTasks | None):
    """Let runs created in this block write their replay evidence after the response."""

    token = _EVIDENCE_TASKS.set(tasks)
    try:
        yield
    finally:
        _EVIDENCE_TASKS.reset(token)


def _persist_evidence(
    con,
    run_id: str,
    evidence: Mapping[str, Any],
    candidate_match_keys: Mapping[int, Any],
) -> None:
    try:
        con.execute("SAVEPOINT persist_decision_evidence")
        persist_run_evidence(
            con,
            run_id=run_id,
            evidence=evidence,
            candidate_match_keys=candidate_match_keys,
        )
        con.execute("RELEASE SAVEPOINT persist_decision_evidence")
    except Exception:
        con.execute("ROLLBACK TO SAVEPOINT persist_decision_evidence")
        con.execute("RELEASE SAVEPOINT persist_decision_evidence")
        LOGGER.warning("Recommendation decision evidence persistence failed")


def _persist_evidence_later(
    run_id: str,
    evidence: Mapping[str, Any],
    candidate_match_keys: Mapping[int, Any],
    restore_epoch: int,
    erasures: int,
) -> None:
    """Write evidence in its own transaction, unless the data it describes is gone."""

    try:
        with transaction() as con:
            if (
                read_restore_epoch(con) != restore_epoch
                or con.execute(
                    "SELECT 1 FROM recommendation_runs WHERE id=?", (run_id,)
                ).fetchone()
                is None
            ):
                return
            if evidence_erasure_count() != erasures:
                evidence = {
                    "capture_status": "incomplete",
                    "reason": "erased_before_capture",
                    "captured_at": evidence.get("captured_at"),
                }
            _persist_evidence(con, run_id, evidence, candidate_match_keys)
    except (ProfileDeletedError, RestoreEpochError):
        LOGGER.info("Profile changed before recommendation evidence was written")
    except Exception:
        LOGGER.warning(
            "Recommendation decision evidence persistence failed", exc_info=True
        )


def create_recommendation_run(
    recommendations: Iterable[dict[str, Any]],
    *,
    run_id: str | None = None,
    profile_id: str | None = None,
    session_id: str = "",
    exploration_seed: str | None = None,
    status: str | None = None,
    limit: int | None = None,
    offset: int = 0,
    surface: str | None = None,
    ranking_metadata: dict[str, Any] | None = None,
    discovery_slate_metadata: dict[str, Any] | None = None,
    llm_rerank_state: dict[str, Any] | None = None,
    decision_evidence: dict[str, Any] | None = None,
    candidate_match_keys: Mapping[int, Any] | None = None,
) -> str:
    """Persist a ranked discovery slate and return its opaque run identifier.

    Callers may attach the exact marginal ``propensity`` emitted by an
    exploration policy.  Deterministic responses default to one.
    """

    if run_id is not None:
        _validate_identifier(run_id, "recommendation run")
    raw_profile_id = (
        profile_id.strip()
        if isinstance(profile_id, str) and profile_id.strip()
        else (current_profile_id() or "").strip()
    )
    resolved_profile_id = (
        _validate_profile_id(raw_profile_id) if raw_profile_id else ""
    )
    if session_id:
        _validate_identifier(session_id, "session identifier")
    if exploration_seed:
        _validate_identifier(exploration_seed, "exploration seed")
    if isinstance(offset, bool) or int(offset) < 0:
        raise ValueError("Recommendation offset must be a non-negative integer")
    if surface is not None:
        if not isinstance(surface, str) or not re.fullmatch(
            r"[A-Za-z][A-Za-z0-9_.:-]{0,31}", surface
        ):
            raise ValueError("Invalid recommendation surface")
    if status is not None and (
        not isinstance(status, str) or status.strip() not in DISCOVERY_RUN_STATUSES
    ):
        raise ValueError("Recommendation runs may only be created for discovery slates")
    items = list(recommendations)
    for item in items:
        if not is_discovery_exposure_item(item):
            raise ValueError(
                "Recommendation exposure runs may not log shortlist, imported, or archived items"
            )
    if not items:
        raise ValueError("Recommendation exposure runs require at least one discovery candidate")
    resolved_run_id = run_id or str(uuid.uuid4())
    page_offset = int(offset)
    normalized_status = status.strip() if isinstance(status, str) else ""
    metadata: dict[str, Any] = {"status": "recommended", "offset": page_offset}
    if resolved_profile_id:
        metadata["profile_id"] = resolved_profile_id
    if exploration_seed:
        metadata["exploration_seed"] = exploration_seed
    if surface:
        metadata["surface"] = surface
    if normalized_status and normalized_status != "recommended":
        metadata["request_status"] = normalized_status
    if limit is not None:
        metadata["limit"] = int(limit)
    if ranking_metadata:
        metadata["interaction_learning"] = ranking_metadata
    if discovery_slate_metadata:
        metadata["discovery_slate"] = discovery_slate_metadata
    if llm_rerank_state:
        rerank_state_copy = dict(llm_rerank_state)
        metadata["llm_rerank"] = rerank_state_copy
        try:
            encoded_probe = json.dumps(
                metadata, sort_keys=True, separators=(",", ":"), allow_nan=False
            )
        except (TypeError, ValueError) as exc:
            raise ValueError("Event metadata must be JSON serializable") from exc
        if (
            len(encoded_probe.encode("utf-8")) > MAX_METADATA_BYTES
            and "payload" in rerank_state_copy
        ):
            metadata["llm_rerank"] = {
                k: v for k, v in rerank_state_copy.items() if k != "payload"
            }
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
        for rank, item in enumerate(items, page_offset + 1):
            try:
                propensity = float(item.get("propensity", 1.0))
            except (TypeError, ValueError) as exc:
                raise ValueError("Recommendation propensity must be numeric") from exc
            if not math.isfinite(propensity) or not 0 < propensity <= 1:
                raise ValueError("Recommendation propensity must be between 0 and 1")
            con.execute(
                "INSERT INTO recommendation_impressions(run_id,candidate_id,rank,score,propensity,presented_at) "
                "VALUES(?,?,?,?,?,?)",
                (resolved_run_id, int(item["id"]), rank, float(item.get("score") or 0), propensity, now),
            )
        shared_match_keys: dict[int, Any] = (
            dict(candidate_match_keys)
            if isinstance(candidate_match_keys, Mapping)
            else {}
        )
        try:
            con.execute("SAVEPOINT archive_served_exposures")
            precomputed_identities = (
                decision_evidence.get("_identity_hashes")
                if isinstance(decision_evidence, Mapping)
                else None
            )
            archive_served_exposures(
                con,
                run_id=resolved_run_id,
                recommendations=items,
                presented_at=now,
                offset=page_offset,
                identity_hashes=precomputed_identities,
                candidate_match_keys=shared_match_keys,
            )
            con.execute("RELEASE SAVEPOINT archive_served_exposures")
        except Exception:
            con.execute("ROLLBACK TO SAVEPOINT archive_served_exposures")
            con.execute("RELEASE SAVEPOINT archive_served_exposures")
            LOGGER.warning("Recommendation exposure archive failed; serving telemetry continues")
        # Paging replays an applied LLM rerank from this evidence, so it cannot
        # wait in that case.
        tasks = _EVIDENCE_TASKS.get()
        if tasks is not None and llm_rerank_state and llm_rerank_state.get("applied"):
            tasks = None
        if decision_evidence is not None:
            if tasks is None:
                _persist_evidence(
                    con, resolved_run_id, decision_evidence, shared_match_keys
                )
            else:
                fence = (read_restore_epoch(con), evidence_erasure_count())
    if tasks is not None and decision_evidence is not None:
        # Carries the profile scope and restore fence over to the task.
        tasks.add_task(
            contextvars.copy_context().run,
            _persist_evidence_later,
            resolved_run_id,
            decision_evidence,
            shared_match_keys,
            *fence,
        )
    return resolved_run_id


def _candidate_exists(con, candidate_id: int) -> bool:
    return con.execute("SELECT 1 FROM candidates WHERE id=?", (candidate_id,)).fetchone() is not None


def _run_impression(con, run_id: str, candidate_id: int):
    return con.execute(
        f"SELECT id,run_id,rank,score,propensity,presented_at,visible_at,"
        f"{_DISCOVER_IMPRESSION_SQL} AS is_discover "
        "FROM recommendation_impressions WHERE run_id=? AND candidate_id=?",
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
    if run_id is None or (isinstance(run_id, str) and not run_id.strip()):
        return None
    if isinstance(run_id, str):
        run_id = run_id.strip()
        if not run_id:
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


_IANA_TIMEZONE_RE = re.compile(r"^[A-Za-z0-9_+.-]+(?:/[A-Za-z0-9_+.-]+)*$")


def validated_iana_timezone(timezone_name: str | None) -> str | None:
    if not isinstance(timezone_name, str):
        return None
    cleaned = timezone_name.strip()
    if (
        not cleaned
        or len(cleaned) > 64
        or ".." in cleaned
        or not _IANA_TIMEZONE_RE.fullmatch(cleaned)
    ):
        return None
    try:
        ZoneInfo(cleaned)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return None
    return cleaned


def _event_read_timezone(raw_metadata: Any) -> str | None:
    if isinstance(raw_metadata, Mapping):
        parsed = raw_metadata
    elif isinstance(raw_metadata, str) and raw_metadata.strip():
        try:
            parsed = json.loads(raw_metadata)
        except (TypeError, ValueError):
            return None
        if not isinstance(parsed, Mapping):
            return None
    else:
        return None
    return validated_iana_timezone(parsed.get("read_timezone"))


def active_save_run_ids_in_connection(
    con,
    candidate_ids: Iterable[int],
) -> dict[int, str]:
    ids = sorted({int(cid) for cid in candidate_ids if int(cid) > 0})
    if not ids:
        return {}
    resolved: dict[int, str] = {}
    for start in range(0, len(ids), 500):
        chunk = ids[start : start + 500]
        placeholders = ",".join("?" for _ in chunk)
        rows = con.execute(
            "SELECT e.candidate_id, e.event_type, e.run_id "
            "FROM recommendation_events e "
            f"WHERE e.candidate_id IN ({placeholders}) "
            "AND e.event_type IN ('save', 'restore', 'reject', 'maybe_later') "
            f"AND {event_not_undo_compensation_sql('e', include_source=True)} "
            f"AND {event_not_undone_feedback_sql('e', 'f')} "
            f"ORDER BY e.candidate_id ASC, datetime({normalized_date_sql('e.occurred_at')}) DESC, e.id DESC",
            chunk,
        ).fetchall()
        seen: set[int] = set()
        for row in rows:
            cid = int(row["candidate_id"])
            if cid in seen:
                continue
            seen.add(cid)
            if str(row["event_type"] or "") != "save":
                continue
            raw_run_id = str(row["run_id"] or "").strip()
            if raw_run_id:
                matched = _run_impression(con, raw_run_id, cid)
                if matched is not None and int(matched["is_discover"]) == 1:
                    resolved[cid] = raw_run_id
    return resolved


def active_save_run_id_in_connection(con, candidate_id: int) -> str | None:
    cid = int(candidate_id)
    if cid <= 0:
        return None
    return active_save_run_ids_in_connection(con, (cid,)).get(cid)


def _find_latest_impression(
    con,
    candidate_id: int,
    run_id: str | None = None,
    *,
    prefer_active_save: bool = False,
):
    normalized_run_id = run_id.strip() if isinstance(run_id, str) else run_id
    if normalized_run_id is not None and normalized_run_id != "":
        matched = _run_impression(con, str(normalized_run_id), candidate_id)
        if matched is not None and int(matched["is_discover"]) == 1:
            return matched
        return None
    if prefer_active_save:
        active_save_run_id = active_save_run_id_in_connection(con, candidate_id)
        if active_save_run_id:
            matched = _run_impression(con, active_save_run_id, candidate_id)
            if matched is not None and int(matched["is_discover"]) == 1:
                return matched
    return con.execute(
        f"SELECT id,run_id,rank,score,propensity,presented_at,visible_at,"
        f"{_DISCOVER_IMPRESSION_SQL} AS is_discover "
        "FROM recommendation_impressions WHERE candidate_id=?1 "
        f"AND {_DISCOVER_IMPRESSION_SQL} = 1 "
        f"ORDER BY {IMPRESSION_EFFECTIVE_US_SQL} DESC, id DESC LIMIT 1",
        (candidate_id,),
    ).fetchone()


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
    if isinstance(run_id, str):
        run_id = run_id.strip() or None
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
    if (
        not existing
        and event_type == "librarr_import"
        and not event_key.startswith("undo-feedback:")
    ):
        latest_lifecycle = con.execute(
            "SELECT e.id,e.event_key,e.run_id,e.event_type FROM recommendation_events e "
            "WHERE e.candidate_id=? AND e.event_type IN "
            "('save','reject','maybe_later','dnf','restore','read','librarr_import') "
            f"AND {event_not_undo_compensation_sql('e')} "
            f"AND {event_not_undone_feedback_sql('e', 'f')} "
            f"ORDER BY datetime({normalized_date_sql('e.occurred_at')}) DESC, e.id DESC LIMIT 1",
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
            f"UPDATE recommendation_impressions SET visible_at=COALESCE(visible_at,?) "
            f"WHERE run_id=? AND candidate_id=? AND {_DISCOVER_IMPRESSION_SQL} = 1",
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
            impression = _find_latest_impression(
                con,
                candidate_id,
                effective_run_id,
                prefer_active_save=event_type in {"librarr_import", "read", "dnf"},
            )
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
    if (
        archived_revision is not None
        and effective_run_id is not None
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


def restore_event_outcome_in_connection(
    con,
    *,
    event_id: int,
    event_key: str,
    candidate_id: int,
    event_type: str,
    run_id: str | None = None,
    label: float,
    label_kind: str,
    confidence: float,
) -> str:
    """Re-materialize a live and archived outcome under an existing event key without inserting an event.

    Requires provable original Discover attribution via ``run_id``; when ``run_id`` is missing
    or does not resolve to a Discover impression for ``candidate_id``, skips restoration
    rather than falling through to a later impression.
    """

    _validate_event_key(event_key)
    _validate_event_type(event_type)
    candidate_id = int(candidate_id)
    if candidate_id <= 0 or not _candidate_exists(con, candidate_id):
        raise ValueError("Recommendation not found")
    validated_label = _validate_value(label)
    if validated_label is None:
        raise ValueError("Outcome label is required")
    validated_confidence = float(confidence)
    if not 0 <= validated_confidence <= 1:
        raise ValueError("Outcome confidence must be between 0 and 1")
    effective_run_id = run_id.strip() or None if isinstance(run_id, str) else run_id
    if effective_run_id is None:
        return "none"
    _validate_identifier(effective_run_id, "recommendation run")
    impression = _run_impression(con, effective_run_id, candidate_id)
    if impression is None or int(impression["is_discover"]) != 1:
        return "none"
    outcome_at = utc_now()
    outcome_status = _record_outcome(
        con,
        impression_id=int(impression["id"]),
        event_id=int(event_id),
        read_id=None,
        label=float(validated_label),
        label_kind=str(label_kind),
        confidence=validated_confidence,
        attributed_at=outcome_at,
    )
    if outcome_status in {"created", "updated"}:
        next_revision = next_recommendation_evidence_revision(con, event_key)
        archive_recommendation_outcome(
            con,
            event_key=event_key,
            event_revision=next_revision,
            candidate_id=candidate_id,
            impression=impression,
            label=float(validated_label),
            label_kind=str(label_kind),
            confidence=validated_confidence,
            attributed_at=outcome_at,
        )
    return outcome_status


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
    if len(raw) == 4 and raw.isdigit():
        year = int(raw)
        if 1000 <= year <= 9999:
            return datetime(year, 1, 1, tzinfo=UTC), True
        return None, False
    if len(raw) == 7 and raw[4] in {"-", "/"}:
        try:
            year = int(raw[:4])
            month = int(raw[5:])
        except ValueError:
            return None, False
        if 1000 <= year <= 9999 and 1 <= month <= 12:
            return datetime(year, month, 1, tzinfo=UTC), True
        return None, False
    if len(raw) >= 10 and raw[4:5] == "/" and raw[7:8] == "/":
        raw = f"{raw[:4]}-{raw[5:7]}-{raw[8:]}"
    try:
        if len(raw) == 10:
            if raw[4:5] != "-" or raw[7:8] != "-":
                return None, False
            parsed = datetime.strptime(raw, "%Y-%m-%d")
            return parsed.replace(tzinfo=UTC), True
        if "/" in raw and " " not in raw and "T" not in raw and "t" not in raw:
            parsed = datetime.strptime(raw, "%Y/%m/%d")
            return parsed.replace(tzinfo=UTC), False
        if (
            len(raw) < 16
            or raw[4:5] != "-"
            or raw[7:8] != "-"
            or raw[10:11] not in ("T", "t", " ")
            or raw[13:14] != ":"
        ):
            try:
                rfc_parsed = parsedate_to_datetime(raw)
            except (TypeError, ValueError, IndexError, OverflowError):
                return None, False
            if rfc_parsed is None:
                return None, False
            try:
                utc_dt = (
                    rfc_parsed.replace(tzinfo=UTC)
                    if rfc_parsed.tzinfo is None
                    else rfc_parsed.astimezone(UTC)
                )
            except OverflowError:
                return None, False
            if not (1000 <= utc_dt.year <= 9999):
                return None, False
            if (
                rfc_parsed.hour == 0
                and rfc_parsed.minute == 0
                and rfc_parsed.second == 0
                and rfc_parsed.microsecond == 0
            ):
                utc_day = utc_dt.date()
                return (
                    datetime(utc_day.year, utc_day.month, utc_day.day, tzinfo=UTC),
                    True,
                )
            return utc_dt, False
        if len(raw) > 19 and raw[19:20] in (".", ",") and not raw[20:21].isdigit():
            return None, False
        if raw[-1:] in ("Z", "z"):
            raw = f"{raw[:-1]}+00:00"
        time_part = raw[11:]
        tz_pos = max(time_part.find("+"), time_part.find("-"))
        if tz_pos != -1:
            tz_body = time_part[tz_pos + 1 :]
            tz_parts = tz_body.split(":") if ":" in tz_body else [tz_body[:2], tz_body[2:4], tz_body[4:]]
            if (
                len(tz_parts) >= 2
                and tz_parts[1]
                and int(tz_parts[1]) >= 60
            ) or (len(tz_parts) >= 3 and tz_parts[2] not in ("", "00")):
                return None, False
        parsed = datetime.fromisoformat(raw)
    except (TypeError, ValueError):
        return None, False
    return parsed.replace(tzinfo=parsed.tzinfo or UTC).astimezone(UTC), False


def _impression_precedes(
    impression,
    read_time: datetime,
    day_precision: bool,
    read_timezone: str | None = None,
) -> bool:
    impression_time, _ = _read_time(impression["presented_at"])
    if impression_time is None:
        return False
    return _impression_cutoff_us(impression_time, False) < _impression_cutoff_us(
        read_time, day_precision, read_timezone=read_timezone
    )


def _impression_cutoff_us(
    read_time: datetime,
    day_precision: bool,
    read_timezone: str | None = None,
) -> int:
    utc_time = read_time.astimezone(UTC)
    if day_precision:
        # A date without a time is deliberately strict: an exposure on the same
        # date could have happened after the book was finished. When a caller
        # IANA timezone was captured on the read event, evaluate the cutoff at
        # local midnight; otherwise retain 00:00:00Z UTC midnight.
        valid_tz = validated_iana_timezone(read_timezone)
        if valid_tz is not None:
            utc_time = datetime(
                utc_time.year,
                utc_time.month,
                utc_time.day,
                tzinfo=ZoneInfo(valid_tz),
            ).astimezone(UTC)
        else:
            utc_time = datetime(
                utc_time.year,
                utc_time.month,
                utc_time.day,
                tzinfo=UTC,
            )
    return (utc_time - _UNIX_EPOCH) // timedelta(microseconds=1)


def _latest_preceding_impression_before_cutoff(
    con,
    candidate_id: int,
    cutoff_us: int,
):
    return con.execute(
        "SELECT id,run_id,rank,score,propensity,presented_at,visible_at,1 AS is_discover FROM ("
        "SELECT id,run_id,rank,score,propensity,presented_at,visible_at "
        "FROM recommendation_impressions "
        f"WHERE candidate_id=?1 AND {IMPRESSION_EFFECTIVE_US_SQL} >= ?2 "
        f"AND {IMPRESSION_PRESENTED_US_SQL} < ?2 "
        f"AND {_DISCOVER_IMPRESSION_SQL} = 1 "
        f"ORDER BY {IMPRESSION_EFFECTIVE_US_SQL} DESC, id DESC LIMIT 1"
        ") UNION ALL "
        "SELECT id,run_id,rank,score,propensity,presented_at,visible_at,1 AS is_discover FROM ("
        "SELECT id,run_id,rank,score,propensity,presented_at,visible_at "
        "FROM recommendation_impressions "
        f"WHERE candidate_id=?1 AND {IMPRESSION_EFFECTIVE_US_SQL} < ?2 "
        f"AND {IMPRESSION_PRESENTED_US_SQL} < ?2 "
        f"AND {_DISCOVER_IMPRESSION_SQL} = 1 "
        f"ORDER BY {IMPRESSION_EFFECTIVE_US_SQL} DESC, id DESC LIMIT 1"
        ") LIMIT 1",
        (candidate_id, cutoff_us),
    ).fetchone()


def _latest_preceding_impression(
    con,
    candidate_id: int,
    read_time: datetime | None,
    day_precision: bool,
    read_timezone: str | None = None,
):
    if read_time is None:
        return None
    return _latest_preceding_impression_before_cutoff(
        con,
        candidate_id,
        _impression_cutoff_us(read_time, day_precision, read_timezone=read_timezone),
    )


def resolve_preceding_discover_impression_in_connection(
    con,
    candidate_id: int,
    read_time: datetime | None,
    day_precision: bool,
    *,
    read_timezone: str | None = None,
    preferred_run_id: str | None = None,
    active_save_run_ids: Mapping[int, str] | None = None,
    latest_impression_cache: dict[tuple[int, int], Any] | None = None,
):
    """Resolve the preceding Discover impression for a candidate read.

    Precedence order:
    1. Explicit or prior ``manual-read:`` ``preferred_run_id`` (if Discover and preceding cutoff).
    2. Active shortlist save run via preloaded ``active_save_run_ids`` or ``active_save_run_id_in_connection``.
    3. Latest preceding Discover impression before ``_impression_cutoff_us`` using ``read_timezone``.
    """
    if read_time is None:
        return None
    cid = int(candidate_id)
    cutoff_us = _impression_cutoff_us(
        read_time, day_precision, read_timezone=read_timezone
    )

    def _valid_preceding_run_impression(run_id: str | None):
        normalized = str(run_id or "").strip()
        if not normalized:
            return None
        imp = _run_impression(con, normalized, cid)
        if imp is None or int(imp["is_discover"]) != 1:
            return None
        imp_time, _ = _read_time(imp["presented_at"])
        if imp_time is None or _impression_cutoff_us(imp_time, False) >= cutoff_us:
            return None
        return imp

    preferred_imp = _valid_preceding_run_impression(preferred_run_id)
    if preferred_imp is not None:
        return preferred_imp

    if active_save_run_ids is not None:
        active_save_run_id = active_save_run_ids.get(cid)
    else:
        active_save_run_id = active_save_run_id_in_connection(con, cid)
    save_imp = _valid_preceding_run_impression(active_save_run_id)
    if save_imp is not None:
        return save_imp

    if latest_impression_cache is not None:
        cache_key = (cid, cutoff_us)
        if cache_key not in latest_impression_cache:
            latest_impression_cache[cache_key] = (
                _latest_preceding_impression_before_cutoff(con, cid, cutoff_us)
            )
        return latest_impression_cache[cache_key]
    return _latest_preceding_impression_before_cutoff(con, cid, cutoff_us)


def _extract_existing_read_metadata(
    existing_events: Iterable[Mapping[str, Any]],
    *,
    day_precision: bool,
    explicit_read_timezone: str | None = None,
    replace_read_timezone: bool = False,
) -> tuple[str | None, str | None]:
    """Extract ``(effective_read_timezone, existing_rated_at)`` from read events.

    Preserves stored ``read_timezone`` for day-precision reads and drops it when
    a read has full timestamp precision or when ``replace_read_timezone`` is set
    (or a valid ``explicit_read_timezone`` replaces it).
    """
    events_list = list(existing_events)
    existing_rated_at = next(
        (ts for ev in events_list if (ts := _event_rated_at(ev.get("metadata")))),
        None,
    )
    if not day_precision:
        return None, existing_rated_at
    validated_explicit = validated_iana_timezone(explicit_read_timezone)
    if replace_read_timezone:
        return validated_explicit, existing_rated_at
    if validated_explicit is not None:
        return validated_explicit, existing_rated_at
    stored_tz = next(
        (
            tz
            for ev in events_list
            if str(ev.get("event_key") or "").startswith("manual-read:")
            and (tz := _event_read_timezone(ev.get("metadata"))) is not None
        ),
        None,
    ) or next(
        (
            tz
            for ev in events_list
            if (tz := _event_read_timezone(ev.get("metadata"))) is not None
        ),
        None,
    )
    return stored_tz, existing_rated_at


def _normalized_read_rating(raw_rating: Any) -> float | None:
    if raw_rating is None or isinstance(raw_rating, bool):
        return None
    try:
        rating = float(raw_rating)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(rating) or rating <= 0 or rating > 5:
        return None
    return rating


def _read_label(read: dict[str, Any]):
    rating = _normalized_read_rating(read.get("rating"))
    if rating is None:
        return 0.75, "completed_unrated", 0.4
    if rating >= 4:
        return 1.0, "rating_positive", 1.0
    if 0 < rating <= 2:
        return 0.0, "rating_negative", 1.0
    if rating == 3:
        return 0.5, "rating_neutral", 0.25
    label = 0.5 + (rating - 3.0) / 2.0
    confidence = 0.25 + 0.75 * abs(rating - 3.0)
    if rating >= 3.5:
        return label, "rating_positive", confidence
    if rating <= 2.5:
        return label, "rating_negative", confidence
    return label, "rating_neutral", confidence


def _impression_sort_key(impression) -> tuple[int, datetime, int]:
    parsed, _ = _read_time(impression["visible_at"])
    if parsed is None:
        parsed, _ = _read_time(impression["presented_at"])
    if parsed is None:
        parsed = datetime.min.replace(tzinfo=UTC)
    is_discover = (
        int(impression["is_discover"])
        if hasattr(impression, "keys") and "is_discover" in impression.keys()
        else 1
    )
    return (is_discover, parsed, int(impression["id"]))


def _candidate_quality_attribution_projection(con) -> str:
    return candidate_quality_identity_projection(con, exclude_quarantined=True)


def _attribute_read_outcomes_in_connection(con) -> dict[str, int]:
    from .ingestion import read_identity_rows_with_current_verified_work_ids

    scanned = created = updated = attributed = 0
    quality_projection = _candidate_quality_attribution_projection(con)
    candidates = [
        dict(item)
        for item in con.execute(
            "SELECT c.id,c.title,c.author,c.source_url,c.status,c.score,c.isbn13,c.isbn10,"
            f"{candidate_defer_return_sql(con)} AS defer_return_status,"
            f"{quality_projection} "
            "FROM candidates c "
            "LEFT JOIN candidate_quality q ON q.candidate_id=c.id "
            "ORDER BY c.id"
        ).fetchall()
    ]
    existing_read_events_by_read_id: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for event_row in con.execute(
        "SELECT id,event_key,run_id,candidate_id,occurred_at,metadata "
        "FROM recommendation_events WHERE event_type='read' ORDER BY id ASC"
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

    if not candidates and not existing_read_events_by_read_id:
        scanned = int(con.execute("SELECT COUNT(*) FROM reads").fetchone()[0])
        return {
            "reads_scanned": scanned,
            "outcomes_created": 0,
            "outcomes_updated": 0,
            "reads_attributed": 0,
        }

    candidate_lookup = AsymmetricIdentityLookup.from_rows(candidates)
    active_save_run_ids = active_save_run_ids_in_connection(
        con, (int(item["id"]) for item in candidates)
    )
    read_cursor = con.execute("SELECT * FROM reads ORDER BY id")
    earliest_read_at_by_id = fetch_earliest_read_at_map(con)
    metadata_by_read_id: dict[int, dict[str, Any]] = {}
    try:
        for meta_row in con.execute(
            "SELECT read_id,verified_work_id,identity_provider,identity_provider_id,identity_hash "
            "FROM read_metadata WHERE verified_work_id!=''"
        ):
            try:
                metadata_by_read_id[int(meta_row["read_id"])] = dict(meta_row)
            except (KeyError, TypeError, ValueError, OverflowError):
                continue
    except sqlite3.OperationalError as exc:
        if "no such table: read_metadata" not in str(exc).casefold():
            raise

    def _iter_projected_reads():
        while batch := read_cursor.fetchmany(500):
            raw_batch = [dict(row) for row in batch]
            batch_meta = [
                meta
                for row in raw_batch
                if (meta := metadata_by_read_id.get(int(row["id"]))) is not None
            ]
            yield from read_identity_rows_with_current_verified_work_ids(
                raw_batch, batch_meta
            )

    latest_impression_by_candidate_cutoff: dict[
        tuple[int, int], sqlite3.Row | None
    ] = {}
    for read in _iter_projected_reads():
        scanned += 1
        read_id = int(read["id"])
        matched_by_id: dict[int, dict[str, Any]] = {
            int(item["id"]): item for item in candidate_lookup.matching_rows(read)
        }

        effective_read_at = resolve_earliest_read_at(read, earliest_read_at_by_id)
        read_time, day_precision = _read_time(effective_read_at)
        source = str(read.get("source") or "").strip().casefold()
        if read_time is None and source not in HISTORICAL_READ_SOURCES:
            read_time, day_precision = _read_time(read.get("created_at"))

        existing_events = existing_read_events_by_read_id.get(read_id, [])
        effective_read_timezone, existing_rated_at = _extract_existing_read_metadata(
            existing_events,
            day_precision=day_precision,
        )
        metadata: dict[str, Any] = {
            "read_source": str(read.get("source") or "unknown")[:32],
            "time_precision": "day" if day_precision else "timestamp",
        }
        if effective_read_timezone:
            metadata["read_timezone"] = effective_read_timezone
        read_value = _normalized_read_rating(read.get("rating"))
        if existing_rated_at and read_value is not None:
            metadata["rated_at"] = existing_rated_at
        occurred_at = effective_read_at or read.get("created_at") or utc_now()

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

        exact_identity = book_identity(read["title"], read["author"])
        read_isbn_keys = _isbn_match_keys(read)
        prior_manual_run_id_by_candidate = {
            int(ev["candidate_id"]): str(ev["run_id"]).strip()
            for ev in existing_events
            if str(ev.get("event_key") or "").startswith("manual-read:")
            and str(ev.get("run_id") or "").strip()
        }
        impressions_by_candidate: dict[int, Any] = {
            cand_id: resolve_preceding_discover_impression_in_connection(
                con,
                cand_id,
                read_time,
                day_precision,
                read_timezone=effective_read_timezone,
                preferred_run_id=prior_manual_run_id_by_candidate.get(cand_id),
                active_save_run_ids=active_save_run_ids,
                latest_impression_cache=latest_impression_by_candidate_cutoff,
            )
            for cand_id in matched_by_id
        }

        def _candidate_rank_key(item: dict[str, Any]):
            cand_id = int(item["id"])
            imp = impressions_by_candidate[cand_id]
            imp_sort = (
                _impression_sort_key(imp)
                if imp is not None
                else (0, datetime.min.replace(tzinfo=UTC), 0)
            )
            return (
                1 if imp is not None else 0,
                1 if book_identity(item["title"], item["author"]) == exact_identity else 0,
                1 if bool(read_isbn_keys and (_isbn_match_keys(item) & read_isbn_keys)) else 0,
                int(
                    str(item.get("status") or "") not in INACTIVE_CANDIDATE_STATUSES
                    or is_on_shortlist(item.get("status"), item.get("defer_return_status"))
                ),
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


def _event_rated_at(raw_metadata: Any) -> str | None:
    if isinstance(raw_metadata, Mapping):
        parsed = raw_metadata
    else:
        try:
            parsed = json.loads(raw_metadata or "{}")
        except (TypeError, ValueError):
            return None
    if not isinstance(parsed, Mapping):
        return None
    rated_at = parsed.get("rated_at")
    if isinstance(rated_at, str) and rated_at.strip():
        return rated_at.strip()
    return None


def _read_event_key_for_candidate(
    read_id: int,
    candidate_id: int,
    existing_events: Iterable[Mapping[str, Any]],
) -> str:
    manual_event_key = f"manual-read:{candidate_id}:{read_id:08d}"
    default_event_key = f"read:{read_id:08d}"
    existing_list = list(existing_events)
    existing_by_key = {str(item["event_key"]): item for item in existing_list}
    if manual_event_key in existing_by_key:
        return manual_event_key
    for item in existing_list:
        if int(item["candidate_id"]) == int(candidate_id):
            return str(item["event_key"])
    if (
        default_event_key not in existing_by_key
        or int(existing_by_key[default_event_key]["candidate_id"]) == int(candidate_id)
    ):
        return default_event_key
    return f"read:{read_id:08d}:{candidate_id}"


def load_read_events_for_read_in_connection(
    con,
    read_id: int,
    *,
    manual_read_glob: str | None = None,
) -> list[dict[str, Any]]:
    """Load ``read`` recommendation_events linked to ``read_id`` via index seeks."""

    read_id_int = int(read_id)
    exact_key = f"read:{read_id_int:08d}"
    prefix_lo = f"{exact_key}:"
    prefix_hi = f"{exact_key};"
    prefix_glob = f"{exact_key}:*"
    effective_manual_glob = (
        manual_read_glob
        if manual_read_glob is not None
        else f"manual-read:*:{read_id_int:08d}"
    )
    if not effective_manual_glob.startswith("manual-read:"):
        raise ValueError("manual_read_glob must start with 'manual-read:'")
    return [
        dict(item)
        for item in con.execute(
            "SELECT * FROM recommendation_events "
            "WHERE id IN ("
            "SELECT id FROM recommendation_events WHERE event_key = ? "
            "UNION "
            "SELECT id FROM recommendation_events "
            "WHERE event_key >= ? AND event_key < ? AND event_key GLOB ? "
            "UNION "
            "SELECT id FROM recommendation_events "
            "WHERE event_key >= 'manual-read:' AND event_key < 'manual-read;' "
            "AND event_key GLOB ? "
            "UNION "
            "SELECT event_id FROM recommendation_outcomes WHERE read_id = ?"
            ") AND +event_type = 'read' "
            "ORDER BY id ASC",
            (
                exact_key,
                prefix_lo,
                prefix_hi,
                prefix_glob,
                effective_manual_glob,
                read_id_int,
            ),
        ).fetchall()
    ]


_CANDIDATE_IDENTITY_CACHE_MAX_ENTRIES = 8
_CANDIDATE_IDENTITY_CACHE: OrderedDict[
    str,
    tuple[bytes, AsymmetricIdentityLookup, dict[str, tuple[int, ...]]],
] = OrderedDict()
_CANDIDATE_IDENTITY_CACHE_LOCK = threading.Lock()


def _connection_database_cache_key(con) -> str:
    try:
        cur = con.cursor()
        try:
            cur.row_factory = None
            db_rows = cur.execute("PRAGMA database_list").fetchall()
        finally:
            cur.close()
        for _seq, name, filename in db_rows:
            if name == "main":
                if filename:
                    return str(Path(filename).resolve())
                return f":memory:{id(con)}"
    except Exception:
        pass
    return str(profile_database_path().resolve())


_CANDIDATE_ATTRIBUTION_LEADING_FIELDS: tuple[tuple[str, str], ...] = (
    ("id", "c.id"),
    ("title", "c.title"),
    ("author", "c.author"),
    ("source_url", "c.source_url"),
    ("isbn13", "c.isbn13"),
    ("isbn10", "c.isbn10"),
)
_CANDIDATE_ATTRIBUTION_JSON_FIELDS: tuple[str, ...] = (
    *(field_name for field_name, _expr in _CANDIDATE_ATTRIBUTION_LEADING_FIELDS),
    *CANDIDATE_QUALITY_IDENTITY_FIELDS,
)


def _candidate_quality_attribution_sql_parts(con) -> tuple[str, str]:
    json_expr, select_projection, _field_names = (
        candidate_quality_identity_json_array_projection(
            con,
            leading_fields=_CANDIDATE_ATTRIBUTION_LEADING_FIELDS,
            exclude_quarantined=True,
        )
    )
    return json_expr, select_projection


def _cached_candidate_identity_lookup_in_connection(
    con,
) -> tuple[AsymmetricIdentityLookup, dict[str, tuple[int, ...]], str]:
    json_expr, select_projection = _candidate_quality_attribution_sql_parts(con)
    cur = con.cursor()
    try:
        cur.row_factory = lambda _cursor, record: record[0]
        json_rows: list[str] = cur.execute(
            f"SELECT {json_expr} "
            "FROM candidates c "
            "LEFT JOIN candidate_quality q ON q.candidate_id=c.id "
            "ORDER BY c.id ASC"
        ).fetchall()
    finally:
        cur.close()
    fingerprint = hashlib.sha256(
        "\n".join((str(len(json_rows)), *json_rows)).encode("utf-8")
    ).digest()
    database_key = _connection_database_cache_key(con)
    with _CANDIDATE_IDENTITY_CACHE_LOCK:
        cached = _CANDIDATE_IDENTITY_CACHE.get(database_key)
        if cached is not None and cached[0] == fingerprint:
            _CANDIDATE_IDENTITY_CACHE.move_to_end(database_key)
            return cached[1], cached[2], select_projection

    exact_keys_set: set[tuple[str, ...]] = set()
    any_keys_set: set[tuple[str, ...]] = set()
    by_exact: dict[tuple[str, ...], list[object]] = {}
    by_any: dict[tuple[str, ...], list[object]] = {}
    by_identity_raw: dict[str, list[int]] = {}
    for raw_json in json_rows:
        values = json.loads(raw_json)
        identity_row = dict(
            zip(_CANDIDATE_ATTRIBUTION_JSON_FIELDS, values, strict=True)
        )
        cand_id = int(identity_row["id"])
        identity_row["id"] = cand_id
        title = identity_row["title"]
        author = identity_row["author"]
        cand_exact, cand_prefix = book_row_exact_and_prefix_match_keys(identity_row)
        for key in cand_exact:
            exact_keys_set.add(key)
            any_keys_set.add(key)
            by_exact.setdefault(key, []).append(cand_id)
            by_any.setdefault(key, []).append(cand_id)
        for key in cand_prefix:
            any_keys_set.add(key)
            by_any.setdefault(key, []).append(cand_id)
        cand_book_id = book_identity(title, author)
        if cand_book_id != "\x1f":
            by_identity_raw.setdefault(cand_book_id, []).append(cand_id)

    lookup = AsymmetricIdentityLookup(
        exact_match_keys=frozenset(exact_keys_set),
        any_match_keys=frozenset(any_keys_set),
        rows_by_exact_key={key: tuple(ids) for key, ids in by_exact.items()},
        rows_by_any_key={key: tuple(ids) for key, ids in by_any.items()},
    )
    ids_by_book_identity = {
        key: tuple(ids) for key, ids in by_identity_raw.items()
    }
    with _CANDIDATE_IDENTITY_CACHE_LOCK:
        _CANDIDATE_IDENTITY_CACHE[database_key] = (
            fingerprint,
            lookup,
            ids_by_book_identity,
        )
        _CANDIDATE_IDENTITY_CACHE.move_to_end(database_key)
        while len(_CANDIDATE_IDENTITY_CACHE) > _CANDIDATE_IDENTITY_CACHE_MAX_ENTRIES:
            _CANDIDATE_IDENTITY_CACHE.popitem(last=False)
    return lookup, ids_by_book_identity, select_projection


def _enrich_single_read_identity_row(con, read_row: Mapping[str, Any]) -> dict[str, Any]:
    from .ingestion import read_identity_rows_with_current_verified_work_ids

    projected = dict(read_row)
    read_id = projected.get("id")
    if read_id is None:
        return projected
    try:
        metadata_rows = [
            dict(item)
            for item in con.execute(
                "SELECT read_id,verified_work_id,identity_provider,identity_provider_id,identity_hash "
                "FROM read_metadata WHERE read_id=? AND verified_work_id!=''",
                (int(read_id),),
            ).fetchall()
        ]
    except sqlite3.OperationalError as exc:
        if "no such table: read_metadata" not in str(exc).casefold():
            raise
        metadata_rows = []
    return read_identity_rows_with_current_verified_work_ids([projected], metadata_rows)[0]


def select_best_candidate_for_read_in_connection(
    con,
    read_row: Mapping[str, Any],
    *,
    read_time: datetime | None,
    day_precision: bool,
    read_timezone: str | None = None,
    preferred_candidate_id: int | None = None,
    extra_match_rows: Iterable[Mapping[str, Any]] = (),
) -> tuple[dict[str, Any] | None, Any]:
    enriched_read = _enrich_single_read_identity_row(con, read_row)
    exact_identity = book_identity(
        enriched_read.get("title", ""), enriched_read.get("author", "")
    )
    read_isbn_keys = _isbn_match_keys(enriched_read)
    read_exact, read_prefix = book_row_exact_and_prefix_match_keys(enriched_read)
    extra_fallback_identities: set[str] = set()
    for extra in extra_match_rows:
        if not extra:
            continue
        extra_exact, extra_prefix = book_row_exact_and_prefix_match_keys(extra)
        if extra_exact or extra_prefix:
            read_exact = read_exact | extra_exact
            read_prefix = read_prefix | extra_prefix
        else:
            extra_identity = book_identity(
                extra.get("title", ""), extra.get("author", "")
            )
            if extra_identity != "\x1f":
                extra_fallback_identities.add(extra_identity)

    if (
        not read_exact
        and not read_prefix
        and exact_identity == "\x1f"
        and not extra_fallback_identities
    ):
        return None, None

    candidate_lookup, ids_by_book_identity, quality_projection = (
        _cached_candidate_identity_lookup_in_connection(con)
    )
    matched_ids: set[int] = {
        int(cand_id)
        for cand_id in candidate_lookup.matching_rows(
            enriched_read,
            candidate_keys=(read_exact, read_prefix),
        )
    }
    if exact_identity != "\x1f":
        matched_ids.update(ids_by_book_identity.get(exact_identity, ()))
    for extra_identity in extra_fallback_identities:
        matched_ids.update(ids_by_book_identity.get(extra_identity, ()))
    if not matched_ids:
        return None, None

    matched_by_id: dict[int, dict[str, Any]] = {}
    sorted_ids = sorted(matched_ids)
    for start in range(0, len(sorted_ids), 500):
        chunk = sorted_ids[start : start + 500]
        placeholders = ",".join("?" for _ in chunk)
        for item in con.execute(
            "SELECT c.id,c.title,c.author,c.source_url,c.status,c.score,c.isbn13,c.isbn10,"
            f"{candidate_defer_return_sql(con)} AS defer_return_status,"
            f"{quality_projection} "
            "FROM candidates c "
            "LEFT JOIN candidate_quality q ON q.candidate_id=c.id "
            f"WHERE c.id IN ({placeholders}) "
            "ORDER BY c.id ASC",
            chunk,
        ).fetchall():
            row_dict = dict(item)
            matched_by_id[int(row_dict["id"])] = row_dict

    if not matched_by_id:
        return None, None

    active_save_run_ids = (
        active_save_run_ids_in_connection(con, matched_by_id.keys())
        if read_time is not None
        else {}
    )
    impressions_by_candidate: dict[int, Any] = {
        cand_id: (
            resolve_preceding_discover_impression_in_connection(
                con,
                cand_id,
                read_time,
                day_precision,
                read_timezone=read_timezone,
                active_save_run_ids=active_save_run_ids,
            )
            if read_time is not None
            else None
        )
        for cand_id in matched_by_id
    }

    def _candidate_rank_key(item: dict[str, Any]):
        cand_id = int(item["id"])
        imp = impressions_by_candidate[cand_id]
        imp_sort = (
            _impression_sort_key(imp)
            if imp is not None
            else (0, datetime.min.replace(tzinfo=UTC), 0)
        )
        return (
            1 if imp is not None else 0,
            1 if preferred_candidate_id is not None and cand_id == preferred_candidate_id else 0,
            1
            if exact_identity != "\x1f"
            and book_identity(item["title"], item["author"]) == exact_identity
            else 0,
            1 if bool(read_isbn_keys and (_isbn_match_keys(item) & read_isbn_keys)) else 0,
            int(
                str(item.get("status") or "") not in INACTIVE_CANDIDATE_STATUSES
                or is_on_shortlist(item.get("status"), item.get("defer_return_status"))
            ),
            float(item.get("score") or 0.0),
            imp_sort,
            -cand_id,
        )

    best_candidate = max(matched_by_id.values(), key=_candidate_rank_key)
    return best_candidate, impressions_by_candidate[int(best_candidate["id"])]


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


def sync_read_rating_in_connection(
    con,
    read: dict[str, Any],
    *,
    rated_at: str | None = None,
    preserve_only: bool = False,
    read_timezone: str | None = None,
) -> dict[str, int]:
    """Synchronize read telemetry and attributed outcomes after an inline rating edit."""

    read_id = int(read["id"])
    rating_value = _validate_value(_normalized_read_rating(read.get("rating")))
    label, label_kind, confidence = _read_label(read)
    effective_rated_at = (
        None
        if preserve_only or rating_value is None
        else (rated_at or utc_now())
    )

    earliest_read_at_by_id = fetch_earliest_read_at_map(con, [read_id])
    effective_read_at = resolve_earliest_read_at(read, earliest_read_at_by_id)
    read_time, day_precision = _read_time(effective_read_at)
    source = str(read.get("source") or "").strip().casefold()
    if read_time is None and source not in HISTORICAL_READ_SOURCES:
        read_time, day_precision = _read_time(read.get("created_at"))

    existing_events = load_read_events_for_read_in_connection(con, read_id)
    effective_read_timezone, existing_rated_at = _extract_existing_read_metadata(
        existing_events,
        day_precision=day_precision,
        explicit_read_timezone=read_timezone,
    )

    events_updated = outcomes_created = outcomes_updated = 0
    if existing_events:
        historical_triage = any(
            _event_marked_historical(ev.get("metadata")) for ev in existing_events
        )
        valid_events: list[dict[str, Any]] = []
        resolved_impressions: dict[int, Any] = {}
        resolved_discovery_run_ids: dict[int, str | None] = {}
        any_prelinked = False
        for ev in existing_events:
            event_id = int(ev["id"])
            candidate_id = int(ev["candidate_id"])
            if not _candidate_exists(con, candidate_id):
                continue
            valid_events.append(ev)
            run_id = str(ev["run_id"]) if ev.get("run_id") is not None else None
            impression = (
                _run_impression(con, run_id, candidate_id)
                if run_id is not None
                else None
            )
            if impression is not None and int(impression["is_discover"]) != 1:
                impression = None
            if impression is None:
                impression = con.execute(
                    f"SELECT i.id,i.run_id,i.rank,i.score,i.propensity,i.presented_at,i.visible_at,"
                    f"{_discover_impression_sql('i')} AS is_discover "
                    "FROM recommendation_outcomes o "
                    "JOIN recommendation_impressions i ON i.id=o.impression_id "
                    "WHERE o.event_id=? AND o.read_id=? "
                    "ORDER BY o.id DESC LIMIT 1",
                    (event_id, read_id),
                ).fetchone()
                if impression is not None and int(impression["is_discover"]) != 1:
                    impression = None
            discovery_run_id = run_id
            if discovery_run_id is not None:
                run_meta_row = con.execute(
                    "SELECT metadata FROM recommendation_runs WHERE id=?",
                    (discovery_run_id,),
                ).fetchone()
                if run_meta_row is not None and not is_discovery_run_metadata(
                    run_meta_row["metadata"]
                ):
                    discovery_run_id = None
                if discovery_run_id is not None:
                    exp_row = con.execute(
                        "SELECT candidate_snapshot_json FROM recommendation_evidence_exposures "
                        "WHERE run_id=? AND candidate_id=?",
                        (discovery_run_id, candidate_id),
                    ).fetchone()
                    if exp_row is not None and not is_discovery_exposure_snapshot(
                        exp_row["candidate_snapshot_json"]
                    ):
                        discovery_run_id = None
            if discovery_run_id is not None or impression is not None:
                any_prelinked = True
            resolved_impressions[event_id] = impression
            resolved_discovery_run_ids[event_id] = discovery_run_id

        fallback_best: tuple[dict[str, Any], Any] | None = None
        if not any_prelinked and not historical_triage and read_time is not None:
            best_cand, best_imp = select_best_candidate_for_read_in_connection(
                con,
                read,
                read_time=read_time,
                day_precision=day_precision,
                read_timezone=effective_read_timezone,
            )
            if best_cand is not None and best_imp is not None:
                best_cid = int(best_cand["id"])
                matching_ev = next(
                    (ev for ev in valid_events if int(ev["candidate_id"]) == best_cid),
                    None,
                )
                if matching_ev is not None:
                    resolved_impressions[int(matching_ev["id"])] = best_imp
                else:
                    fallback_best = (best_cand, best_imp)

        for ev in valid_events:
            event_id = int(ev["id"])
            event_key = str(ev["event_key"])
            candidate_id = int(ev["candidate_id"])
            run_id = str(ev["run_id"]) if ev.get("run_id") is not None else None
            impression = resolved_impressions.get(event_id)
            discovery_run_id = resolved_discovery_run_ids.get(event_id)
            existing_value = ev.get("value")
            value_changed = (existing_value is None) != (rating_value is None) or (
                existing_value is not None
                and rating_value is not None
                and float(existing_value) != float(rating_value)
            )
            try:
                parsed_ev_meta = json.loads(ev.get("metadata") or "{}")
            except (TypeError, ValueError):
                parsed_ev_meta = {}
            ev_meta: dict[str, Any] = (
                dict(parsed_ev_meta) if isinstance(parsed_ev_meta, dict) else {}
            )
            current_read_source = str(read.get("source") or "").strip()[:32]
            if not ev_meta:
                ev_meta = {
                    "read_source": current_read_source or "unknown",
                    "time_precision": (
                        "unknown"
                        if read_time is None
                        else ("day" if day_precision else "timestamp")
                    ),
                }
            elif current_read_source:
                ev_meta["read_source"] = current_read_source
            if rating_value is None:
                ev_meta.pop("rated_at", None)
            elif effective_rated_at is not None:
                ev_meta["rated_at"] = effective_rated_at
            encoded_ev_meta = _json_metadata(ev_meta)
            meta_changed = ev.get("metadata") != encoded_ev_meta
            target_ev_run_id = (
                str(impression["run_id"])
                if impression is not None and discovery_run_id is None
                else run_id
            )
            run_changed = target_ev_run_id != run_id
            timestamp = str(ev["occurred_at"]) if ev.get("occurred_at") else utc_now()
            archived_revision = None
            if value_changed or meta_changed or run_changed:
                con.execute(
                    "UPDATE recommendation_events SET run_id=?,value=?,occurred_at=?,metadata=? WHERE id=?",
                    (target_ev_run_id, rating_value, timestamp, encoded_ev_meta, event_id),
                )
            if value_changed or run_changed:
                archive_run_id = (
                    str(impression["run_id"])
                    if impression is not None and impression["run_id"] is not None
                    else discovery_run_id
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
                if outcome_status in {"created", "updated"} or archived_revision is not None:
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
        if fallback_best is not None:
            best_cand, best_imp = fallback_best
            fallback_meta: dict[str, Any] = {
                "read_source": str(read.get("source") or "unknown")[:32],
                "time_precision": "day" if day_precision else "timestamp",
            }
            if effective_read_timezone:
                fallback_meta["read_timezone"] = effective_read_timezone
            saved_rated_at = (
                None
                if rating_value is None
                else (effective_rated_at or existing_rated_at)
            )
            if saved_rated_at:
                fallback_meta["rated_at"] = saved_rated_at
            best_cid = int(best_cand["id"])
            result = record_event_in_connection(
                con,
                event_key=_read_event_key_for_candidate(
                    read_id, best_cid, existing_events
                ),
                candidate_id=best_cid,
                event_type="read",
                run_id=str(best_imp["run_id"]),
                value=rating_value,
                source="read_import",
                metadata=fallback_meta,
                occurred_at=effective_read_at or read.get("created_at") or utc_now(),
                label=label,
                label_kind=label_kind,
                confidence=confidence,
                read_id=read_id,
            )
            events_updated += 1
            if result["outcome"] == "created":
                outcomes_created += 1
            elif result["outcome"] == "updated":
                outcomes_updated += 1
        return {
            "events_updated": events_updated,
            "outcomes_created": outcomes_created,
            "outcomes_updated": outcomes_updated,
        }

    candidate, impression = select_best_candidate_for_read_in_connection(
        con,
        read,
        read_time=read_time,
        day_precision=day_precision,
        read_timezone=effective_read_timezone,
    )
    if not candidate:
        return {
            "events_updated": 0,
            "outcomes_created": 0,
            "outcomes_updated": 0,
        }
    if impression is None and preserve_only:
        return {
            "events_updated": 0,
            "outcomes_created": 0,
            "outcomes_updated": 0,
        }

    metadata: dict[str, Any] = {
        "read_source": str(read.get("source") or "unknown")[:32],
        "time_precision": (
            "unknown"
            if read_time is None
            else ("day" if day_precision else "timestamp")
        ),
    }
    if effective_read_timezone:
        metadata["read_timezone"] = effective_read_timezone
    if effective_rated_at is not None:
        metadata["rated_at"] = effective_rated_at
    result = record_event_in_connection(
        con,
        event_key=f"read:{read_id:08d}",
        candidate_id=int(candidate["id"]),
        event_type="read",
        run_id=str(impression["run_id"]) if impression is not None else None,
        value=rating_value,
        source="read_import",
        metadata=metadata,
        occurred_at=effective_read_at or read.get("created_at") or utc_now(),
        label=label if impression is not None else None,
        label_kind=label_kind if impression is not None else None,
        confidence=confidence if impression is not None else None,
        read_id=read_id if impression is not None else None,
        clear_read_outcome=impression is None,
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
    rating_updated: bool = False,
    force_historical: bool = False,
    rated_at: str | None = None,
    read_timezone: str | None = None,
) -> dict[str, Any]:
    """Reconcile linked recommendation_events and recommendation_outcomes for one read.

    Rating-only updates delegate to ``sync_read_rating_in_connection`` so stored
    run linkage is preserved even if live impressions were rotated. Completion-date
    and historical-triage updates re-evaluate preceding exposures and retract
    superseded archived outcomes without deleting append-only evidence rows.
    """

    read_row = dict(read)
    if not read_at_updated and not force_historical:
        synced = sync_read_rating_in_connection(
            con,
            read_row,
            rated_at=rated_at,
            preserve_only=not rating_updated,
            read_timezone=read_timezone,
        )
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
    existing_events = load_read_events_for_read_in_connection(
        con,
        read_id,
        manual_read_glob=f"manual-read:[0-9]*:{read_id:08d}",
    )
    earliest_read_at_by_id = fetch_earliest_read_at_map(con, [read_id])
    effective_read_at = resolve_earliest_read_at(read_row, earliest_read_at_by_id)
    read_time, day_precision = _read_time(effective_read_at)
    source_name = str(read_row.get("source") or "").strip().casefold()
    if read_time is None and source_name not in HISTORICAL_READ_SOURCES:
        read_time, day_precision = _read_time(read_row.get("created_at"))

    chosen: dict[str, Any] | None = None
    candidate_id: int | None = None
    event_key: str | None = None
    event_source = "read_import"
    existing_meta: dict[str, Any] = {}
    effective_read_timezone, existing_rated_at = _extract_existing_read_metadata(
        existing_events,
        day_precision=day_precision,
        explicit_read_timezone=read_timezone,
        replace_read_timezone=read_at_updated,
    )
    if existing_events:
        chosen = next(
            (item for item in existing_events if str(item["event_key"]).startswith("manual-read:")),
            existing_events[0],
        )
        candidate_id = int(chosen["candidate_id"])
        event_key = str(chosen["event_key"])
        event_source = str(chosen["source"] or "manual_read")
        try:
            parsed_chosen_meta = json.loads(chosen["metadata"] or "{}")
            existing_meta = parsed_chosen_meta if isinstance(parsed_chosen_meta, dict) else {}
        except (TypeError, ValueError):
            existing_meta = {}
        if not _candidate_exists(con, candidate_id):
            candidate_id = None
            chosen = None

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
    if candidate_id is not None and read_time is not None and not skip_attribution:
        is_manual_read_choice = chosen is not None and str(chosen["event_key"]).startswith(
            "manual-read:"
        )
        prior_run_id = (
            str(chosen.get("run_id") or "").strip() or None
            if is_manual_read_choice and chosen is not None
            else None
        )
        impression = resolve_preceding_discover_impression_in_connection(
            con,
            candidate_id,
            read_time,
            day_precision,
            read_timezone=effective_read_timezone,
            preferred_run_id=prior_run_id,
        )
        if impression is None or (read_at_updated and not is_manual_read_choice):
            best_cand, best_imp = select_best_candidate_for_read_in_connection(
                con,
                read_row,
                read_time=read_time,
                day_precision=day_precision,
                read_timezone=effective_read_timezone,
                preferred_candidate_id=candidate_id if impression is None else None,
            )
            if (
                best_cand is not None
                and best_imp is not None
                and int(best_cand["id"]) != candidate_id
            ):
                best_cid = int(best_cand["id"])
                matching_existing = next(
                    (
                        item
                        for item in existing_events
                        if int(item["candidate_id"]) == best_cid
                    ),
                    None,
                )
                chosen = matching_existing
                candidate_id = best_cid
                event_key = _read_event_key_for_candidate(
                    read_id, best_cid, existing_events
                )
                event_source = (
                    str(matching_existing["source"] or "read_import")
                    if matching_existing is not None
                    else "read_import"
                )
                impression = best_imp
    if candidate_id is None:
        best_cand, best_imp = select_best_candidate_for_read_in_connection(
            con,
            read_row,
            read_time=None if skip_attribution else read_time,
            day_precision=day_precision,
            read_timezone=effective_read_timezone,
        )
        if best_cand is not None:
            candidate_id = int(best_cand["id"])
            event_key = _read_event_key_for_candidate(
                read_id, candidate_id, existing_events
            )
            event_source = "read_import"
            impression = best_imp
    if candidate_id is None or event_key is None:
        removed = con.execute(
            f"DELETE FROM recommendation_outcomes WHERE read_id=? AND label_kind IN ({label_placeholders})",
            (read_id, *READ_OUTCOME_LABEL_KINDS),
        ).rowcount
        return {"outcome": "deleted" if removed else "none", "outcomes_deleted": max(0, int(removed))}

    rating_value = _validate_value(_normalized_read_rating(read_row.get("rating")))
    label, label_kind, confidence = _read_label(read_row)
    effective_rated_at = (
        None
        if rating_value is None
        else ((rated_at or utc_now()) if rating_updated else existing_rated_at)
    )
    metadata: dict[str, Any] = {
        "read_source": str(read_row.get("source") or "unknown")[:32],
        "time_precision": (
            "unknown"
            if read_time is None
            else ("day" if day_precision else "timestamp")
        ),
    }
    if effective_read_timezone:
        metadata["read_timezone"] = effective_read_timezone
    if effective_rated_at:
        metadata["rated_at"] = effective_rated_at
    if skip_attribution:
        metadata["historical"] = True
    encoded_metadata = _json_metadata(metadata)

    target_run_id: str | None = str(impression["run_id"]) if impression is not None else None
    occurred_at = (
        str(effective_read_at)
        if effective_read_at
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
    elif impression is not None or rating_updated:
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
        if target_run_id:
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
        other_value_changed = not _values_equal(other_event.get("value"), rating_value)
        other_run_changed = other_event.get("run_id") is not None
        other_meta_changed = other_event.get("metadata") != encoded_metadata
        other_occurred_changed = other_event.get("occurred_at") != occurred_at
        if (
            other_value_changed
            or other_run_changed
            or other_meta_changed
            or other_occurred_changed
        ):
            con.execute(
                "UPDATE recommendation_events "
                "SET run_id=NULL,value=?,metadata=?,occurred_at=? WHERE id=?",
                (rating_value, encoded_metadata, occurred_at, other_id),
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
    if result_outcome in {"created", "updated"} or archived_revision is not None:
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
