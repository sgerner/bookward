"""Shared transactional bidirectional link transfer between candidates and reads."""

from __future__ import annotations

import sqlite3
from typing import Any, Literal

from .book_awards import award_dedupe_key
from .book_components import component_dedupe_key
from .book_loans import BookLoanTransferConflictError
from .book_relationships import reparent_book_relationships_in_connection
from .custom_lists import (
    CUSTOM_LIST_NOTE_MERGE_SEPARATOR,
    MAX_CUSTOM_LIST_ITEM_NOTE_LENGTH,
    CustomListNoteMergeConflictError,
    _compact_list_positions_in_connection,
)

BookLinkKind = Literal["candidate", "read"]
BookLinkTargetScope = Literal["shortlist", "discover"]
_VALID_KINDS: frozenset[str] = frozenset({"candidate", "read"})
_VALID_TARGET_SCOPES: frozenset[str] = frozenset({"shortlist", "discover"})


def _table_exists(con: sqlite3.Connection, table_name: str) -> bool:
    row = con.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (table_name,),
    ).fetchone()
    return row is not None


def _column_for_kind(kind: BookLinkKind) -> str:
    return "candidate_id" if kind == "candidate" else "read_id"


def _action_label(
    source_kind: BookLinkKind,
    target_kind: BookLinkKind,
    target_scope: BookLinkTargetScope = "shortlist",
) -> str:
    if source_kind == "candidate" and target_kind == "read":
        return "mark as read"
    if target_scope == "discover":
        return "restore to Discover"
    return "return to shortlist"


def _plan_custom_list_transfer(
    con: sqlite3.Connection,
    *,
    source_kind: BookLinkKind,
    source_id: int,
    target_kind: BookLinkKind,
    target_id: int,
) -> tuple[list[tuple[str, int, int, int | None, str | None]], list[dict[str, Any]]]:
    """Pre-flight validation and action planning for custom_list_items transfer."""
    if not _table_exists(con, "custom_list_items") or not _table_exists(con, "custom_lists"):
        return [], []

    source_col = _column_for_kind(source_kind)
    target_col = _column_for_kind(target_kind)
    rows = con.execute(
        f"SELECT cli.id, cli.list_id, cli.position, cli.note, cl.name AS list_name "
        f"FROM custom_list_items cli "
        f"JOIN custom_lists cl ON cl.id = cli.list_id "
        f"WHERE cli.{source_col}=? "
        f"ORDER BY cli.list_id ASC, cli.position ASC, cli.id ASC",
        (source_id,),
    ).fetchall()
    if not rows:
        return [], []

    planned_actions: list[tuple[str, int, int, int | None, str | None]] = []
    conflicts: list[dict[str, Any]] = []
    for row in rows:
        item_id = int(row["id"])
        list_id = int(row["list_id"])
        list_name = str(row["list_name"] or f"List #{list_id}")
        source_note = str(row["note"] or "").strip()
        existing_target_item = con.execute(
            f"SELECT id, note FROM custom_list_items WHERE list_id=? AND {target_col}=?",
            (list_id, target_id),
        ).fetchone()
        if existing_target_item is None:
            planned_actions.append(("move", item_id, list_id, None, None))
            continue

        existing_item_id = int(existing_target_item["id"])
        raw_existing_note = str(existing_target_item["note"] or "")
        existing_note = raw_existing_note.strip()
        merged_note: str | None = None
        if not source_note:
            merged_note = None
        elif not existing_note:
            merged_note = source_note
        elif existing_note == source_note:
            merged_note = existing_note if raw_existing_note != existing_note else None
        else:
            combined = f"{existing_note}{CUSTOM_LIST_NOTE_MERGE_SEPARATOR}{source_note}"
            if len(combined) > MAX_CUSTOM_LIST_ITEM_NOTE_LENGTH:
                conflicts.append(
                    {
                        "list_id": list_id,
                        "list_name": list_name,
                        "existing_item_id": existing_item_id,
                        "source_item_id": item_id,
                        "candidate_item_id": item_id if source_kind == "candidate" else existing_item_id,
                        "combined_length": len(combined),
                        "max_length": MAX_CUSTOM_LIST_ITEM_NOTE_LENGTH,
                    }
                )
                continue
            merged_note = combined
        planned_actions.append(("merge", item_id, list_id, existing_item_id, merged_note))

    return planned_actions, conflicts


def _validate_book_loan_transfer(
    con: sqlite3.Connection,
    *,
    source_kind: BookLinkKind,
    source_id: int,
    target_kind: BookLinkKind,
    target_id: int,
    target_scope: BookLinkTargetScope = "shortlist",
) -> tuple[bool, int | None]:
    """Pre-flight active-loan uniqueness check; returns (table_exists, source_active_loan_id)."""
    if not _table_exists(con, "book_loans"):
        return False, None

    source_col = _column_for_kind(source_kind)
    target_col = _column_for_kind(target_kind)
    source_active = con.execute(
        f"SELECT id, direction, counterparty, loaned_at, due_at "
        f"FROM book_loans WHERE {source_col}=? AND returned_at IS NULL",
        (source_id,),
    ).fetchone()
    if source_active is None:
        return True, None

    source_loan_id = int(source_active["id"])
    target_active = con.execute(
        f"SELECT id, direction, counterparty, loaned_at, due_at "
        f"FROM book_loans WHERE {target_col}=? AND returned_at IS NULL AND id!=?",
        (target_id, source_loan_id),
    ).fetchone()
    if target_active is not None:
        action = _action_label(source_kind, target_kind, target_scope=target_scope)
        if source_kind == "read":
            if target_scope == "discover":
                subject = "the reading history entry and the matching Discover book"
            else:
                subject = "the reading history entry and the matching shortlisted book"
        else:
            subject = "the shortlisted book and the matching reading history entry"
        message = (
            f"Cannot {action}: both {subject} have different active loans or holds "
            f"({source_active['counterparty']} and {target_active['counterparty']}). "
            f"Return the loan or cancel the hold on one of them and try again."
        )
        raise BookLoanTransferConflictError(
            message,
            conflicts=[
                {
                    "source_loan_id": source_loan_id,
                    "source_counterparty": str(source_active["counterparty"] or ""),
                    "target_loan_id": int(target_active["id"]),
                    "target_counterparty": str(target_active["counterparty"] or ""),
                }
            ],
        )

    return True, source_loan_id


def transfer_book_links_in_connection(
    con: sqlite3.Connection,
    *,
    source_kind: BookLinkKind,
    source_id: int,
    target_kind: BookLinkKind,
    target_id: int,
    target_scope: BookLinkTargetScope = "shortlist",
) -> dict[str, int]:
    """Atomically transfer custom_list_items, reading_challenge_prompts, book_loans, relationships, and awards.

    Runs pre-flight validation across linked tables before mutating any row.
    When transferring from a read back to a Discover candidate (``target_scope="discover"``),
    ``reading_challenge_prompts`` are intentionally skipped so ``ON DELETE SET NULL``
    reverts completed prompts to open without attaching a non-shortlisted candidate.
    Raises CustomListNoteMergeConflictError or BookLoanTransferConflictError on conflict.
    """
    if source_kind not in _VALID_KINDS or target_kind not in _VALID_KINDS:
        raise ValueError("source_kind and target_kind must be 'candidate' or 'read'.")
    if source_kind == target_kind:
        raise ValueError("source_kind and target_kind must be different.")
    if target_scope not in _VALID_TARGET_SCOPES:
        raise ValueError("target_scope must be 'shortlist' or 'discover'.")

    clean_source_id = int(source_id)
    clean_target_id = int(target_id)
    if clean_source_id <= 0 or clean_target_id <= 0:
        return {
            "custom_list_items": 0,
            "reading_challenge_prompts": 0,
            "book_loans": 0,
            "book_relationships": 0,
        }

    # --- Phase 1: Pre-flight validation (read-only) ---
    planned_list_actions, list_conflicts = _plan_custom_list_transfer(
        con,
        source_kind=source_kind,
        source_id=clean_source_id,
        target_kind=target_kind,
        target_id=clean_target_id,
    )
    if list_conflicts:
        action = _action_label(source_kind, target_kind, target_scope=target_scope)
        candidate_label = (
            "Discover"
            if source_kind == "read" and target_scope == "discover"
            else "shortlist"
        )
        if len(list_conflicts) == 1:
            conflict = list_conflicts[0]
            message = (
                f"Cannot {action}: combining the {candidate_label} and reading history notes in "
                f"list '{conflict['list_name']}' would be {conflict['combined_length']} "
                f"characters (limit is {MAX_CUSTOM_LIST_ITEM_NOTE_LENGTH}). "
                f"Shorten or combine one of the list notes and try again."
            )
        else:
            list_names = ", ".join(f"'{c['list_name']}'" for c in list_conflicts)
            message = (
                f"Cannot {action}: combining the {candidate_label} and reading history notes in "
                f"lists {list_names} would exceed the {MAX_CUSTOM_LIST_ITEM_NOTE_LENGTH}-character "
                f"note limit. Shorten or combine the conflicting list notes and try again."
            )
        raise CustomListNoteMergeConflictError(message, conflicts=list_conflicts)

    has_loans_table, _source_active_loan_id = _validate_book_loan_transfer(
        con,
        source_kind=source_kind,
        source_id=clean_source_id,
        target_kind=target_kind,
        target_id=clean_target_id,
        target_scope=target_scope,
    )
    has_awards_table = _table_exists(con, "book_awards")
    has_components_table = _table_exists(con, "book_components")

    transfer_challenge_prompts = not (
        source_kind == "read" and target_scope == "discover"
    )
    has_challenge_tables = (
        transfer_challenge_prompts
        and _table_exists(con, "reading_challenge_prompts")
        and _table_exists(con, "reading_challenges")
    )
    affected_challenge_ids: list[int] = []
    if has_challenge_tables:
        if source_kind == "candidate":
            challenge_rows = con.execute(
                "SELECT DISTINCT challenge_id FROM reading_challenge_prompts "
                "WHERE candidate_id = ? AND read_id IS NULL",
                (clean_source_id,),
            ).fetchall()
        else:
            challenge_rows = con.execute(
                "SELECT DISTINCT challenge_id FROM reading_challenge_prompts "
                "WHERE read_id = ?",
                (clean_source_id,),
            ).fetchall()
        affected_challenge_ids = [int(row["challenge_id"]) for row in challenge_rows]

    # --- Phase 2: Atomic mutations ---
    source_col = _column_for_kind(source_kind)
    target_col = _column_for_kind(target_kind)

    transferred_list_items = 0
    if planned_list_actions:
        lists_to_compact: set[int] = set()
        touched_lists: set[int] = set()
        for action, item_id, list_id, target_existing_item_id, target_merged_note in planned_list_actions:
            if action == "move":
                con.execute(
                    f"UPDATE custom_list_items "
                    f"SET {source_col}=NULL, {target_col}=?, updated_at=CURRENT_TIMESTAMP "
                    f"WHERE id=?",
                    (clean_target_id, item_id),
                )
                touched_lists.add(list_id)
                transferred_list_items += 1
            else:
                if target_merged_note is not None and target_existing_item_id is not None:
                    con.execute(
                        "UPDATE custom_list_items SET note=?, updated_at=CURRENT_TIMESTAMP "
                        "WHERE id=?",
                        (target_merged_note, target_existing_item_id),
                    )
                con.execute(
                    "DELETE FROM custom_list_items WHERE id=?",
                    (item_id,),
                )
                lists_to_compact.add(list_id)
                touched_lists.add(list_id)
                transferred_list_items += 1

        for list_id in sorted(lists_to_compact):
            _compact_list_positions_in_connection(con, list_id)
        for list_id in sorted(touched_lists):
            con.execute(
                "UPDATE custom_lists SET updated_at=CURRENT_TIMESTAMP WHERE id=?",
                (list_id,),
            )

    transferred_prompts = 0
    if affected_challenge_ids:
        if source_kind == "candidate":
            cur = con.execute(
                "UPDATE reading_challenge_prompts "
                "SET read_id = ?, candidate_id = NULL, updated_at = CURRENT_TIMESTAMP "
                "WHERE candidate_id = ? AND read_id IS NULL",
                (clean_target_id, clean_source_id),
            )
        else:
            cur = con.execute(
                "UPDATE reading_challenge_prompts "
                "SET candidate_id = ?, read_id = NULL, updated_at = CURRENT_TIMESTAMP "
                "WHERE read_id = ?",
                (clean_target_id, clean_source_id),
            )
        transferred_prompts = int(cur.rowcount or 0)
        c_placeholders = ",".join("?" for _ in affected_challenge_ids)
        con.execute(
            f"UPDATE reading_challenges SET updated_at = CURRENT_TIMESTAMP "
            f"WHERE id IN ({c_placeholders})",
            tuple(affected_challenge_ids),
        )

    transferred_loans = 0
    if has_loans_table:
        if source_kind == "candidate":
            # Attach read_id while preserving candidate_id for backward compatibility.
            cur = con.execute(
                "UPDATE book_loans "
                "SET read_id = ?, updated_at = CURRENT_TIMESTAMP "
                "WHERE candidate_id = ? AND (read_id IS NULL OR read_id != ?)",
                (clean_target_id, clean_source_id, clean_target_id),
            )
            transferred_loans = int(cur.rowcount or 0)
        else:
            # Re-attach all read-side loans (active and returned) to the restored shortlist candidate
            # and clear read_id before the read row is deleted.
            cur = con.execute(
                "UPDATE book_loans "
                "SET candidate_id = ?, read_id = NULL, updated_at = CURRENT_TIMESTAMP "
                "WHERE read_id = ?",
                (clean_target_id, clean_source_id),
            )
            transferred_loans = int(cur.rowcount or 0)

    rel_transfer = reparent_book_relationships_in_connection(
        con,
        source_kind=source_kind,
        source_ids=[clean_source_id],
        target_kind=target_kind,
        target_id=clean_target_id,
    )
    transferred_awards = 0
    if has_awards_table:
        if source_kind == "candidate":
            existing_target_rows = con.execute(
                "SELECT id, award_name, award_year, honor_level, category "
                "FROM book_awards WHERE read_id = ?",
                (clean_target_id,),
            ).fetchall()
            target_keys = {award_dedupe_key(dict(row)) for row in existing_target_rows}
            source_award_rows = con.execute(
                "SELECT id, award_name, award_year, honor_level, category "
                "FROM book_awards "
                "WHERE candidate_id = ? AND (read_id IS NULL OR read_id != ?) "
                "ORDER BY id ASC",
                (clean_source_id, clean_target_id),
            ).fetchall()
            for award_row in source_award_rows:
                award_id = int(award_row["id"])
                key = award_dedupe_key(dict(award_row))
                if key in target_keys:
                    con.execute(
                        "DELETE FROM book_awards WHERE id = ?",
                        (award_id,),
                    )
                else:
                    con.execute(
                        "UPDATE book_awards "
                        "SET candidate_id = NULL, read_id = ?, updated_at = CURRENT_TIMESTAMP "
                        "WHERE id = ?",
                        (clean_target_id, award_id),
                    )
                    target_keys.add(key)
                    transferred_awards += 1
        else:
            existing_target_rows = con.execute(
                "SELECT id, award_name, award_year, honor_level, category "
                "FROM book_awards WHERE candidate_id = ?",
                (clean_target_id,),
            ).fetchall()
            target_keys_by_id = {
                int(row["id"]): award_dedupe_key(dict(row))
                for row in existing_target_rows
            }
            target_keys = set(target_keys_by_id.values())
            source_award_rows = con.execute(
                "SELECT id, candidate_id, award_name, award_year, honor_level, category "
                "FROM book_awards WHERE read_id = ? ORDER BY id ASC",
                (clean_source_id,),
            ).fetchall()
            for award_row in source_award_rows:
                award_id = int(award_row["id"])
                key = award_dedupe_key(dict(award_row))
                already_on_target_other_row = (
                    key in target_keys
                    and target_keys_by_id.get(award_id) != key
                )
                if already_on_target_other_row:
                    con.execute(
                        "DELETE FROM book_awards WHERE id = ?",
                        (award_id,),
                    )
                else:
                    con.execute(
                        "UPDATE book_awards "
                        "SET candidate_id = ?, read_id = NULL, updated_at = CURRENT_TIMESTAMP "
                        "WHERE id = ?",
                        (clean_target_id, award_id),
                    )
                    target_keys.add(key)
                    target_keys_by_id[award_id] = key
                    transferred_awards += 1

    transferred_components = 0
    if has_components_table:
        if source_kind == "candidate":
            existing_target_components = con.execute(
                "SELECT id, position, title, component_type "
                "FROM book_components WHERE read_id = ? ORDER BY position ASC, id ASC",
                (clean_target_id,),
            ).fetchall()
            target_comp_keys = {
                component_dedupe_key(dict(row)) for row in existing_target_components
            }
            next_pos = max(
                (int(row["position"]) for row in existing_target_components),
                default=0,
            )
            source_component_rows = con.execute(
                "SELECT id, position, title, component_type "
                "FROM book_components "
                "WHERE candidate_id = ? AND (read_id IS NULL OR read_id != ?) "
                "ORDER BY position ASC, id ASC",
                (clean_source_id, clean_target_id),
            ).fetchall()
            for comp_row in source_component_rows:
                comp_id = int(comp_row["id"])
                comp_key = component_dedupe_key(dict(comp_row))
                if comp_key in target_comp_keys:
                    con.execute(
                        "DELETE FROM book_components WHERE id = ?",
                        (comp_id,),
                    )
                else:
                    next_pos += 1
                    con.execute(
                        "UPDATE book_components "
                        "SET candidate_id = NULL, read_id = ?, position = ?, "
                        "updated_at = CURRENT_TIMESTAMP "
                        "WHERE id = ?",
                        (clean_target_id, next_pos, comp_id),
                    )
                    target_comp_keys.add(comp_key)
                    transferred_components += 1
        else:
            existing_target_components = con.execute(
                "SELECT id, position, title, component_type "
                "FROM book_components WHERE candidate_id = ? ORDER BY position ASC, id ASC",
                (clean_target_id,),
            ).fetchall()
            target_comp_keys_by_id = {
                int(row["id"]): component_dedupe_key(dict(row))
                for row in existing_target_components
            }
            target_comp_keys = set(target_comp_keys_by_id.values())
            next_pos = max(
                (int(row["position"]) for row in existing_target_components),
                default=0,
            )
            source_component_rows = con.execute(
                "SELECT id, candidate_id, position, title, component_type "
                "FROM book_components WHERE read_id = ? ORDER BY position ASC, id ASC",
                (clean_source_id,),
            ).fetchall()
            for comp_row in source_component_rows:
                comp_id = int(comp_row["id"])
                comp_key = component_dedupe_key(dict(comp_row))
                already_on_target_other_row = (
                    comp_key in target_comp_keys
                    and target_comp_keys_by_id.get(comp_id) != comp_key
                )
                if already_on_target_other_row:
                    con.execute(
                        "DELETE FROM book_components WHERE id = ?",
                        (comp_id,),
                    )
                else:
                    next_pos += 1
                    con.execute(
                        "UPDATE book_components "
                        "SET candidate_id = ?, read_id = NULL, position = ?, "
                        "updated_at = CURRENT_TIMESTAMP "
                        "WHERE id = ?",
                        (clean_target_id, next_pos, comp_id),
                    )
                    target_comp_keys.add(comp_key)
                    target_comp_keys_by_id[comp_id] = comp_key
                    transferred_components += 1

    return {
        "custom_list_items": transferred_list_items,
        "reading_challenge_prompts": transferred_prompts,
        "book_loans": transferred_loans,
        "book_relationships": rel_transfer["moved"],
        "book_awards": transferred_awards,
        "book_components": transferred_components,
    }
