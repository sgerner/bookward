"""Serving-time impression fatigue decay for stale unacted recommendations.

Applies a bounded score decay to ``recommended`` candidates that have been
visibly presented across multiple distinct days without any user action,
preventing stale top-of-slate repetition without turning unobserved
impressions into negative training labels.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from .database import connect
from .event_reversals import (
    covering_event_active_lifecycle_sql,
    feedback_active_sql,
)
from .read_dates import normalized_date_sql


def load_unacted_visible_impression_counts(
    connection=None,
    *,
    window_days: int = 21,
    now: datetime | None = None,
    visible_before: datetime | None = None,
    exclude_run_id: str | None = None,
) -> dict[int, int]:
    """Return distinct visible impression days in the window per unacted candidate."""
    if window_days <= 0:
        return {}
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

    query = f"""
        WITH active_candidates AS MATERIALIZED (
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
            WHERE c.status = 'recommended'
              AND EXISTS (
                  SELECT 1
                  FROM recommendation_impressions wi
                  WHERE wi.candidate_id = c.id
                    AND wi.visible_at IS NOT NULL
                    AND wi.visible_at >= ?
                    AND julianday(wi.visible_at) >= julianday(?){exists_extra_sql}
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
        )
        SELECT ac.candidate_id, COUNT(DISTINCT substr(i.visible_at, 1, 10)) AS visible_days
        FROM active_candidates ac
        JOIN recommendation_impressions i ON i.candidate_id = ac.candidate_id
        WHERE i.visible_at IS NOT NULL
          AND i.visible_at >= ?
          AND julianday(i.visible_at) >= julianday(?)
          AND julianday(i.visible_at) > ac.reset_day{outer_extra_sql}
        GROUP BY ac.candidate_id
        """
    params = (
        visible_floor,
        cutoff,
        *exists_extra_params,
        visible_floor,
        cutoff,
        *outer_extra_params,
    )
    if connection is None:
        with connect() as con:
            rows = con.execute(query, params).fetchall()
    else:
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
