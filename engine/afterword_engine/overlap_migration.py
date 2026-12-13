"""Isolated schema migration recovering prior overlap/duplicate rejections."""

from __future__ import annotations

import json
import sqlite3

REVERSIBLE_OVERLAP_MIGRATION_VERSION = 42
REVERSIBLE_OVERLAP_MIGRATION_MARKER = "-- MIGRATE_REVERSIBLE_OVERLAP_REJECTIONS_V42"


def migrate_reversible_overlap_rejections(con: sqlite3.Connection) -> None:
    """Recover prior overlap/duplicate rejections without exposing intrinsically rejected or user-passed items."""

    from .quality import (
        DYNAMIC_OVERLAP_FLAGS,
        INTRINSIC_LOCAL_REJECT_FLAGS,
        _NON_CATALOG_PROVIDERS,
        _POLLUTION_FLAGS,
        _parse_flags_list,
        _strip_dynamic_flags,
        intrinsic_local_rejection_flags,
        local_flags,
        reconcile_hidden_candidates,
    )

    previous_row_factory = con.row_factory
    con.row_factory = sqlite3.Row
    try:
        tables = {
            str(item[0])
            for item in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        if "candidates" not in tables or "candidate_quality" not in tables:
            return

        candidate_cols = {
            str(col[1])
            for col in con.execute("PRAGMA table_info(candidates)").fetchall()
        }
        quality_cols = {
            str(col[1])
            for col in con.execute("PRAGMA table_info(candidate_quality)").fetchall()
        }
        has_sources = "sources" in tables
        has_feedback = "feedback" in tables
        has_events = "recommendation_events" in tables

        genres_expr = "c.genres" if "genres" in candidate_cols else "'[]'"
        isbn13_expr = "c.isbn13" if "isbn13" in candidate_cols else "''"
        isbn10_expr = "c.isbn10" if "isbn10" in candidate_cols else "''"
        source_url_expr = "c.source_url" if "source_url" in candidate_cols else "''"
        source_kind_expr = "COALESCE(s.kind, '')" if has_sources else "''"
        source_join = "LEFT JOIN sources s ON s.id = c.source_id" if has_sources else ""

        provider_expr = "q.provider" if "provider" in quality_cols else "''"
        provider_id_expr = "q.provider_id" if "provider_id" in quality_cols else "''"
        work_id_expr = "q.work_id" if "work_id" in quality_cols else "''"
        audit_version_expr = (
            "q.audit_version" if "audit_version" in quality_cols else "''"
        )
        audited_at_expr = "q.audited_at" if "audited_at" in quality_cols else "NULL"

        dismissal_clauses: list[str] = []
        if has_feedback:
            from .event_reversals import feedback_active_sql

            dismissal_clauses.append(
                f"""EXISTS (
                    SELECT 1 FROM feedback f
                    WHERE f.candidate_id = c.id
                      AND {feedback_active_sql('f')}
                      AND f.action IN ('reject', 'maybe_later', 'dnf')
                      AND f.id = (
                          SELECT MAX(f2.id) FROM feedback f2
                          WHERE f2.candidate_id = c.id
                            AND {feedback_active_sql('f2')}
                      )
                )"""
            )
        if has_events:
            event_cols = {
                str(col[1])
                for col in con.execute(
                    "PRAGMA table_info(recommendation_events)"
                ).fetchall()
            }
            if has_feedback and "event_key" in event_cols:
                from .event_reversals import event_not_undone_feedback_sql

                event_guard = f"AND {event_not_undone_feedback_sql('e', 'ef')}"
                event_max_guard = f"AND {event_not_undone_feedback_sql('e2', 'ef2')}"
            else:
                event_guard = ""
                event_max_guard = ""
            dismissal_clauses.append(
                f"""EXISTS (
                    SELECT 1 FROM recommendation_events e
                    WHERE e.candidate_id = c.id
                      AND e.event_type IN ('reject', 'maybe_later', 'dnf')
                      {event_guard}
                      AND e.id = (
                          SELECT MAX(e2.id) FROM recommendation_events e2
                          WHERE e2.candidate_id = c.id
                            {event_max_guard}
                      )
                )"""
            )
        has_user_dismissal_expr = (
            "(" + " OR ".join(dismissal_clauses) + ")" if dismissal_clauses else "0"
        )

        non_recoverable_flags = (
            INTRINSIC_LOCAL_REJECT_FLAGS
            | _POLLUTION_FLAGS
            | {
                "empty_title_tokens",
                "invalid_source_url",
                "catalog_unmatched",
                "catalog_match_ambiguous",
            }
        )

        candidates_to_check = [
            dict(item)
            for item in con.execute(
                f"""
                SELECT c.id, c.title, c.author, c.status, c.source_id,
                       {source_url_expr} AS source_url,
                       {isbn13_expr} AS isbn13,
                       {isbn10_expr} AS isbn10,
                       {genres_expr} AS genres,
                       {source_kind_expr} AS source_kind,
                       q.quality_status, q.quality_score, q.flags_json,
                       {provider_expr} AS provider,
                       {provider_id_expr} AS provider_id,
                       {work_id_expr} AS work_id,
                       {audit_version_expr} AS audit_version,
                       {audited_at_expr} AS audited_at,
                       {has_user_dismissal_expr} AS has_user_dismissal
                FROM candidates c
                LEFT JOIN candidate_quality q ON q.candidate_id = c.id
                {source_join}
                WHERE (
                    q.quality_status = 'rejected'
                    AND (
                        q.flags_json LIKE '%read_overlap%'
                        OR q.flags_json LIKE '%shortlisted_overlap%'
                        OR q.flags_json LIKE '%duplicate_identity%'
                    )
                ) OR c.status = 'hidden'
                """
            ).fetchall()
        ]
        if not candidates_to_check:
            return

        needs_reconcile = False
        for item in candidates_to_check:
            cid = int(item["id"])
            stored_flags = _parse_flags_list(item.get("flags_json"))
            q_status = str(item.get("quality_status") or "").strip().casefold()
            c_status = str(item.get("status") or "").strip().casefold()

            if c_status == "hidden" and q_status != "rejected":
                local_reject = intrinsic_local_rejection_flags(item)
                if local_reject:
                    merged_reject = [
                        flag
                        for flag in stored_flags
                        if flag not in DYNAMIC_OVERLAP_FLAGS
                    ]
                    for flag in local_reject:
                        if flag not in merged_reject:
                            merged_reject.append(flag)
                    con.execute(
                        "INSERT INTO candidate_quality("
                        "candidate_id, quality_status, quality_score, flags_json, updated_at"
                        ") VALUES(?, 'rejected', 0, ?, CURRENT_TIMESTAMP) "
                        "ON CONFLICT(candidate_id) DO UPDATE SET "
                        "quality_status='rejected', quality_score=0, "
                        "flags_json=excluded.flags_json, updated_at=CURRENT_TIMESTAMP",
                        (cid, json.dumps(merged_reject, separators=(",", ":"))),
                    )
                    con.execute(
                        "UPDATE candidates SET status='rejected', score=0, explanation='[]', "
                        "score_batch_id=NULL, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                        (cid,),
                    )
                elif not bool(item.get("has_user_dismissal")):
                    needs_reconcile = True
                continue

            if q_status != "rejected":
                continue

            if not (set(stored_flags) & DYNAMIC_OVERLAP_FLAGS):
                if c_status == "hidden" and not bool(item.get("has_user_dismissal")):
                    con.execute(
                        "UPDATE candidates SET status='rejected', score=0, explanation='[]', "
                        "score_batch_id=NULL, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                        (cid,),
                    )
                continue

            if set(stored_flags) & non_recoverable_flags:
                if c_status in {"new", "recommended", "hidden"}:
                    con.execute(
                        "UPDATE candidates SET status='rejected', score=0, explanation='[]', "
                        "score_batch_id=NULL, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                        (cid,),
                    )
                continue

            local_reject = intrinsic_local_rejection_flags(item)
            if local_reject:
                all_local = local_flags(item)
                encoded_intrinsic = json.dumps(
                    all_local or local_reject, separators=(",", ":")
                )
                con.execute(
                    "UPDATE candidate_quality SET quality_status='rejected', flags_json=?, "
                    "updated_at=CURRENT_TIMESTAMP WHERE candidate_id=?",
                    (encoded_intrinsic, cid),
                )
                if c_status in {"new", "recommended", "hidden"}:
                    con.execute(
                        "UPDATE candidates SET status='rejected', score=0, explanation='[]', "
                        "score_batch_id=NULL, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                        (cid,),
                    )
                continue

            is_curated = (
                str(item.get("audit_version") or "") == "builtin-curated-v1"
                or str(item.get("source_kind") or "") == "builtin"
            )
            provider_name = str(item.get("provider") or "").strip().casefold()
            has_accepted_catalog_match = (
                bool(provider_name)
                and provider_name not in _NON_CATALOG_PROVIDERS
                and float(item.get("quality_score") or 0) > 0
            )
            if is_curated or has_accepted_catalog_match:
                restored_quality_status = "accepted"
            elif str(item.get("audited_at") or "").strip():
                restored_quality_status = "quarantine"
            else:
                restored_quality_status = "pending"

            if bool(item.get("has_user_dismissal")):
                con.execute(
                    "UPDATE candidate_quality SET quality_status=?, flags_json=?, "
                    "updated_at=CURRENT_TIMESTAMP WHERE candidate_id=?",
                    (
                        restored_quality_status,
                        _strip_dynamic_flags(item.get("flags_json")),
                        cid,
                    ),
                )
                continue

            if c_status == "rejected":
                con.execute(
                    "UPDATE candidate_quality SET quality_status=?, updated_at=CURRENT_TIMESTAMP "
                    "WHERE candidate_id=?",
                    (restored_quality_status, cid),
                )
                con.execute(
                    "UPDATE candidates SET status='hidden', updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (cid,),
                )
                needs_reconcile = True
            else:
                con.execute(
                    "UPDATE candidate_quality SET quality_status=?, flags_json=?, "
                    "updated_at=CURRENT_TIMESTAMP WHERE candidate_id=?",
                    (
                        restored_quality_status,
                        _strip_dynamic_flags(item.get("flags_json")),
                        cid,
                    ),
                )
                if c_status == "hidden":
                    needs_reconcile = True

        if needs_reconcile:
            reconcile_hidden_candidates(con)
    finally:
        con.row_factory = previous_row_factory
