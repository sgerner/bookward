"""Serving-time impression fatigue decay for stale unacted recommendations.

Applies a bounded score decay to ``recommended`` candidates that have been
visibly presented across multiple distinct days without any user action,
preventing stale top-of-slate repetition without turning unobserved
impressions into negative training labels.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
import json
import sqlite3
from typing import Any

from .database import connect
from .event_reversals import (
    covering_event_active_lifecycle_sql,
    feedback_active_sql,
)
from .identity import book_row_exact_and_prefix_match_keys
from .quality import (
    _parse_quality_flags,
    _projected_verified_identity_row,
    _quality_identity_projection,
)
from .read_dates import normalized_date_sql


_Keys = set[tuple[str, ...]]


def _duplicate_links(
    con: sqlite3.Connection,
    candidate_keys: Mapping[int, tuple[_Keys, _Keys]],
    visible_floor: str,
) -> dict[int, int]:
    """Map recent hidden duplicates to one unambiguous eligible work.

    Discover has already verified the keys of each surviving recommendation.
    Only hidden rows with recent visibility or a reset need identity work here.
    A source filter or a rejection can hide a second matching sequel. Never
    infer exposure from a bare title matching a subtitle or only one coauthor.
    """
    if not candidate_keys:
        return {}
    rows = con.execute(
        f"""
        SELECT c.id,c.title,c.author,c.source_url,c.isbn13,c.isbn10,c.genres,
               {_quality_identity_projection(con, include_flags=True)}
        FROM candidates c JOIN candidate_quality q ON q.candidate_id=c.id
        WHERE c.status='hidden' AND q.quality_status='accepted'
          AND instr(q.flags_json, '"duplicate_identity"') > 0
          AND (
              EXISTS (SELECT 1 FROM recommendation_impressions i
                      WHERE i.candidate_id=c.id AND i.visible_at>=?)
              OR EXISTS (SELECT 1 FROM recommendation_events e
                         WHERE e.candidate_id=c.id AND e.event_type IN ('restore','dnf','maybe_later'))
              OR EXISTS (SELECT 1 FROM feedback f
                         WHERE f.candidate_id=c.id AND f.action IN ('restore','dnf','maybe_later'))
          )
        """,
        (visible_floor,),
    )
    duplicates: dict[int, _Keys] = {}
    wanted: _Keys = set()
    for row in rows:
        if "duplicate_identity" not in _parse_quality_flags(row["flags_json"]):
            continue
        exact, _ = book_row_exact_and_prefix_match_keys(
            _projected_verified_identity_row(dict(row))
        )
        # Use the identity index's full contributor set paired with an exact
        # title, or the same validated identifier, across listings.
        keys = {k for k in exact if k[0].startswith("set:") or k[0] in {"isbn", "work"}}
        if keys:
            duplicates[int(row["id"])] = keys
            wanted.update(keys)
    if not wanted:
        return {}

    targets: dict[tuple[str, ...], int | None] = {}
    for cid, (exact, _) in candidate_keys.items():
        for key in exact & wanted:
            targets[key] = None if key in targets else cid
    links: dict[int, int] = {}
    for duplicate, keys in duplicates.items():
        matches = {targets[k] for k in keys if k in targets}
        if len(matches) == 1 and (survivor := matches.pop()) is not None:
            links[duplicate] = survivor
    return links


def load_unacted_visible_impression_counts(
    connection=None,
    *,
    window_days: int = 21,
    now: datetime | None = None,
    visible_before: datetime | None = None,
    exclude_run_id: str | None = None,
    candidate_match_keys: Mapping[int, tuple[_Keys, _Keys]] | None = None,
) -> dict[int, int]:
    """Count unacted visible days per work when verified Discover keys are available."""
    if window_days <= 0:
        return {}
    if connection is None:
        with connect() as con:
            return load_unacted_visible_impression_counts(
                con, window_days=window_days, now=now, visible_before=visible_before,
                exclude_run_id=exclude_run_id, candidate_match_keys=candidate_match_keys,
            )
    min_utc = datetime.min.replace(tzinfo=UTC)
    reference = (now or datetime.now(UTC)).astimezone(UTC)
    try:
        cutoff_dt = reference - timedelta(days=int(window_days))
    except OverflowError:
        cutoff_dt = min_utc
    try:
        floor_dt = cutoff_dt - timedelta(days=1)
    except OverflowError:
        floor_dt = min_utc
    cutoff = cutoff_dt.isoformat()
    visible_floor = floor_dt.date().isoformat()
    upper_bound: str | None = None
    if visible_before is not None:
        upper_dt = (
            visible_before.replace(tzinfo=UTC)
            if visible_before.tzinfo is None
            else visible_before.astimezone(UTC)
        )
        upper_bound = upper_dt.isoformat()
    excluded_run = exclude_run_id.strip() if isinstance(exclude_run_id, str) else ""

    exists_extra_clauses: list[str] = []
    exists_extra_params: list[Any] = []
    outer_extra_clauses: list[str] = []
    outer_extra_params: list[Any] = []
    if upper_bound is not None:
        exists_extra_clauses.append("AND julianday(wi.visible_at) < julianday(?)")
        exists_extra_params.append(upper_bound)
        outer_extra_clauses.append("AND julianday(i.visible_at) < julianday(?)")
        outer_extra_params.append(upper_bound)
    if excluded_run:
        exists_extra_clauses.append("AND wi.run_id != ?")
        exists_extra_params.append(excluded_run)
        outer_extra_clauses.append("AND i.run_id != ?")
        outer_extra_params.append(excluded_run)
    exists_extra_sql = (
        "\n                    " + "\n                    ".join(exists_extra_clauses)
        if exists_extra_clauses
        else ""
    )
    outer_extra_sql = (
        "\n          " + "\n          ".join(outer_extra_clauses)
        if outer_extra_clauses
        else ""
    )

    aliases = _duplicate_links(connection, candidate_match_keys or {}, visible_floor)
    # Keep the lifecycle checks per row, then apply the latest reset across
    # each work. Materialize before joining impressions so those checks are
    # done once per candidate, even on days with multiple visible impressions.
    query = f"""
        WITH aliases AS MATERIALIZED (
            SELECT CAST(key AS INTEGER) AS duplicate_id, value AS survivor_id FROM json_each(?)
        ),
        active_candidates AS MATERIALIZED (
            SELECT
                c.id AS candidate_id,
                COALESCE(
                    (
                        SELECT MAX(reset_day)
                        FROM (
                            SELECT julianday(e.occurred_at) AS reset_day
                            FROM recommendation_events e
                            WHERE e.candidate_id = c.id
                              AND e.event_type IN ('maybe_later', 'dnf', 'restore')
                              AND {covering_event_active_lifecycle_sql('e', 'ue', 'uf', include_source=True)}
                            UNION ALL
                            SELECT julianday(f.created_at) AS reset_day
                            FROM feedback f
                            WHERE f.candidate_id = c.id
                              AND f.action IN ('maybe_later', 'dnf', 'restore')
                              AND {feedback_active_sql('f')}
                              AND NOT EXISTS (
                                  SELECT 1 FROM recommendation_events fe
                                  WHERE fe.event_key = 'feedback:' || f.id
                              )
                        )
                        WHERE reset_day IS NOT NULL
                    ),
                    -1e9
                ) AS reset_day
            FROM candidates c
            WHERE (
                (c.status = 'recommended' AND (
                    c.id IN (SELECT survivor_id FROM aliases)
                    OR EXISTS (
                        SELECT 1
                        FROM recommendation_impressions wi
                        WHERE wi.candidate_id = c.id
                          AND wi.visible_at IS NOT NULL
                          AND wi.visible_at >= ?
                          AND julianday(wi.visible_at) >= julianday(?){exists_extra_sql}
                    )
                ))
                OR c.id IN (SELECT duplicate_id FROM aliases)
            )
              AND NOT EXISTS (
                  SELECT 1
                  FROM recommendation_events e
                  WHERE e.candidate_id = c.id
                    AND e.event_type IN ('save', 'reject', 'librarr_import', 'read')
                    AND {covering_event_active_lifecycle_sql('e', 'ue', 'uf', include_source=True)}
                    AND julianday({normalized_date_sql("e.occurred_at")}) > COALESCE(
                        (
                            SELECT MAX(restore_day)
                            FROM (
                                SELECT julianday(r.occurred_at) AS restore_day
                                FROM recommendation_events r
                                WHERE r.candidate_id = c.id
                                  AND r.event_type = 'restore'
                                  AND {covering_event_active_lifecycle_sql('r', 'ure', 'urf', include_source=True)}
                                UNION ALL
                                SELECT julianday(rf.created_at) AS restore_day
                                FROM feedback rf
                                WHERE rf.candidate_id = c.id
                                  AND rf.action = 'restore'
                                  AND {feedback_active_sql('rf')}
                                  AND NOT EXISTS (
                                      SELECT 1 FROM recommendation_events rfe
                                      WHERE rfe.event_key = 'feedback:' || rf.id
                                  )
                            )
                            WHERE restore_day IS NOT NULL
                        ),
                        -1e9
                    )
              )
        ),
        linked AS (
            SELECT c.candidate_id, c.reset_day,
                   COALESCE(a.survivor_id,c.candidate_id) AS work_id
            FROM active_candidates c LEFT JOIN aliases a ON a.duplicate_id=c.candidate_id
            WHERE a.survivor_id IS NULL OR a.survivor_id IN (SELECT candidate_id FROM active_candidates)
        ),
        exposures AS MATERIALIZED (
            SELECT candidate_id,work_id,MAX(reset_day) OVER (PARTITION BY work_id) AS reset_day
            FROM linked
        )
        SELECT ac.work_id AS candidate_id, COUNT(DISTINCT substr(i.visible_at, 1, 10)) AS visible_days
        FROM exposures ac
        JOIN recommendation_impressions i ON i.candidate_id = ac.candidate_id
        WHERE i.visible_at IS NOT NULL
          AND i.visible_at >= ?
          AND julianday(i.visible_at) >= julianday(?)
          AND julianday(i.visible_at) > ac.reset_day{outer_extra_sql}
        GROUP BY ac.work_id
        """
    params = (
        json.dumps(aliases),
        visible_floor,
        cutoff,
        *exists_extra_params,
        visible_floor,
        cutoff,
        *outer_extra_params,
    )
    rows = connection.execute(query, params).fetchall()
    return {int(row["candidate_id"]): int(row["visible_days"]) for row in rows}


def apply_impression_fatigue(
    candidates: Sequence[dict[str, Any]],
    visible_day_counts: dict[int, int],
    *,
    grace_days: int = 3,
    penalty_per_day: float = 0.75,
    max_penalty: float = 4.5,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Apply bounded impression fatigue to ``recommended`` items and re-sort them."""
    if not candidates:
        return [], {"applied": False, "adjusted_candidates": 0, "max_penalty": 0.0}

    adjusted_recommended: list[dict[str, Any]] = []
    other_items: list[dict[str, Any]] = []
    adjusted_count = 0
    max_applied = 0.0

    for item in candidates:
        copy = dict(item)
        if copy.get("status") != "recommended":
            other_items.append(copy)
            continue
        candidate_id = int(copy.get("id") or 0)
        visible_days = int(visible_day_counts.get(candidate_id, 0))
        excess_days = max(0, visible_days - max(0, int(grace_days)))
        penalty = min(max(0.0, float(max_penalty)), excess_days * max(0.0, float(penalty_per_day)))
        if penalty > 0:
            base_score = float(copy.get("score") or 0.0)
            copy["score"] = round(max(0.0, base_score - penalty), 2)
            copy["fatigue_penalty"] = round(penalty, 2)
            explanation = copy.get("explanation")
            explanation_list = list(explanation) if isinstance(explanation, list) else []
            fatigue_reason = (
                "Lowered after appearing on several recent days without a decision"
            )
            if fatigue_reason not in explanation_list:
                copy["explanation"] = [*explanation_list, fatigue_reason]
            adjusted_count += 1
            max_applied = max(max_applied, penalty)
        adjusted_recommended.append(copy)

    if adjusted_count:
        adjusted_recommended.sort(
            key=lambda row: (-float(row.get("score") or 0.0), -int(row.get("id") or 0))
        )

    return adjusted_recommended + other_items, {
        "applied": adjusted_count > 0,
        "adjusted_candidates": adjusted_count,
        "max_penalty": round(max_applied, 2),
    }
