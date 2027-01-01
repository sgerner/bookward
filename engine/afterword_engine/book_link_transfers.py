"""Shared transactional bidirectional link transfer between candidates and reads."""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Mapping
from typing import Any, Literal

from .book_awards import award_dedupe_key
from .book_companion_links import companion_link_dedupe_key
from .book_components import (
    component_dedupe_key,
    merge_component_metadata_if_compatible,
)
from .book_copies import (
    book_copies_table_exists,
    copy_dedupe_key,
    ensure_primary_copy_materialized,
    sync_parent_from_primary_copy,
)
from .book_format import normalize_book_format
from .book_loans import BookLoanTransferConflictError
from .book_relationships import reparent_book_relationships_in_connection
from .custom_lists import (
    CUSTOM_LIST_NOTE_MERGE_SEPARATOR,
    MAX_CUSTOM_LIST_ITEM_NOTE_LENGTH,
    CustomListNoteMergeConflictError,
    _compact_list_positions_in_connection,
)
from .shelf_acquisition import (
    normalize_acquired_at,
    normalize_acquisition_source,
    normalize_copy_condition,
    normalize_inventory_status,
    normalize_last_verified_at,
    normalize_purchase_price,
    normalize_shelf_location,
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


def _parent_scalar_copy_signature(
    row: Mapping[str, Any],
) -> tuple[
    str | None,
    str | None,
    str | None,
    str | None,
    str | None,
    str | None,
    str | None,
    str | None,
]:
    """Return a canonical signature for copy-specific scalar fields shared by reads/candidates."""

    def _norm_ci(val: str | None) -> str | None:
        return val.casefold() if val is not None else None

    return (
        normalize_book_format(row.get("book_format")),
        _norm_ci(normalize_shelf_location(row.get("shelf_location"))),
        _norm_ci(normalize_acquisition_source(row.get("acquisition_source"))),
        normalize_acquired_at(row.get("acquired_at")),
        _norm_ci(normalize_purchase_price(row.get("purchase_price"))),
        normalize_copy_condition(row.get("copy_condition")),
        normalize_inventory_status(row.get("inventory_status")),
        normalize_last_verified_at(row.get("last_verified_at")),
    )


def transfer_book_copies_in_connection(
    con: sqlite3.Connection,
    *,
    source_kind: BookLinkKind,
    source_id: int,
    target_kind: BookLinkKind,
    target_id: int,
) -> int:
    """Transfer, deduplicate, reconcile primary status, and sync scalar copy fields for book_copies.

    Shared by live link transfers and the stranded-copies backfill migration.
    """
    if source_kind not in _VALID_KINDS or target_kind not in _VALID_KINDS:
        raise ValueError("source_kind and target_kind must be 'candidate' or 'read'.")
    if source_kind == target_kind:
        raise ValueError("source_kind and target_kind must be different.")

    clean_source_id = int(source_id)
    clean_target_id = int(target_id)
    if clean_source_id <= 0 or clean_target_id <= 0:
        return 0
    if not book_copies_table_exists(con):
        return 0

    source_col = _column_for_kind(source_kind)
    target_col = _column_for_kind(target_kind)
    source_rows = con.execute(
        f"SELECT * FROM book_copies WHERE {source_col} = ? ORDER BY is_primary DESC, id ASC",
        (clean_source_id,),
    ).fetchall()
    if not source_rows:
        return 0

    target_table = "reads" if target_kind == "read" else "candidates"
    target_parent_row = con.execute(
        f"SELECT * FROM {target_table} WHERE id = ?",
        (clean_target_id,),
    ).fetchone()
    if target_parent_row is None:
        return 0
    target_parent = dict(target_parent_row)

    target_kw: dict[str, int | None] = (
        {"read_id": clean_target_id, "candidate_id": None}
        if target_kind == "read"
        else {"read_id": None, "candidate_id": clean_target_id}
    )

    existing_target_rows = con.execute(
        f"SELECT * FROM book_copies WHERE {target_col} = ? ORDER BY is_primary DESC, id ASC",
        (clean_target_id,),
    ).fetchall()

    if existing_target_rows:
        ensure_primary_copy_materialized(con, **target_kw, force=False)
        existing_target_rows = con.execute(
            f"SELECT * FROM book_copies WHERE {target_col} = ? ORDER BY is_primary DESC, id ASC",
            (clean_target_id,),
        ).fetchall()
    else:
        source_table = "reads" if source_kind == "read" else "candidates"
        source_parent_row = con.execute(
            f"SELECT * FROM {source_table} WHERE id = ?",
            (clean_source_id,),
        ).fetchone()
        target_sig = _parent_scalar_copy_signature(target_parent)
        primary_source_sigs = {_parent_scalar_copy_signature(dict(source_rows[0]))}
        if source_parent_row is not None:
            primary_source_sigs.add(_parent_scalar_copy_signature(dict(source_parent_row)))
        is_restorable_placeholder = (
            target_kind == "candidate"
            and str(target_parent.get("status") or "").strip().casefold()
            in {"read", "hidden"}
        )
        if (
            any(target_sig)
            and not is_restorable_placeholder
            and target_sig not in primary_source_sigs
        ):
            materialized = ensure_primary_copy_materialized(
                con, **target_kw, force=False
            )
            if materialized is not None:
                existing_target_rows = con.execute(
                    f"SELECT * FROM book_copies WHERE {target_col} = ? "
                    f"ORDER BY is_primary DESC, id ASC",
                    (clean_target_id,),
                ).fetchall()

    target_keys_by_id = {
        int(row["id"]): copy_dedupe_key(dict(row)) for row in existing_target_rows
    }
    target_keys = set(target_keys_by_id.values())
    target_has_primary = any(bool(row["is_primary"]) for row in existing_target_rows)

    transferred_copies = 0
    for copy_row in source_rows:
        copy_id = int(copy_row["id"])
        copy_dict = dict(copy_row)
        existing_target_fk = copy_dict.get(target_col)
        if existing_target_fk is not None and int(existing_target_fk) == clean_target_id:
            con.execute(
                f"UPDATE book_copies SET {source_col} = NULL, updated_at = CURRENT_TIMESTAMP "
                f"WHERE id = ?",
                (copy_id,),
            )
            continue

        key = copy_dedupe_key(copy_dict)
        if key in target_keys:
            con.execute("DELETE FROM book_copies WHERE id = ?", (copy_id,))
            continue

        next_is_primary = 0 if target_has_primary else 1
        con.execute(
            f"UPDATE book_copies "
            f"SET {source_col} = NULL, {target_col} = ?, is_primary = ?, "
            f"updated_at = CURRENT_TIMESTAMP "
            f"WHERE id = ?",
            (clean_target_id, next_is_primary, copy_id),
        )
        if next_is_primary == 1:
            target_has_primary = True
        target_keys.add(key)
        target_keys_by_id[copy_id] = key
        transferred_copies += 1

    sync_parent_from_primary_copy(con, **target_kw)

    if source_kind == "candidate":
        sync_parent_from_primary_copy(con, candidate_id=clean_source_id)

    return transferred_copies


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
    has_companion_links_table = _table_exists(con, "book_companion_links")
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

    transferred_companion_links = 0
    if has_companion_links_table:
        if source_kind == "candidate":
            existing_target_links = con.execute(
                "SELECT id, url FROM book_companion_links WHERE read_id = ?",
                (clean_target_id,),
            ).fetchall()
            target_link_keys = {
                companion_link_dedupe_key(dict(row)) for row in existing_target_links
            }
            source_link_rows = con.execute(
                "SELECT id, url FROM book_companion_links "
                "WHERE candidate_id = ? AND (read_id IS NULL OR read_id != ?) "
                "ORDER BY id ASC",
                (clean_source_id, clean_target_id),
            ).fetchall()
            for link_row in source_link_rows:
                link_id = int(link_row["id"])
                link_key = companion_link_dedupe_key(dict(link_row))
                if link_key in target_link_keys:
                    con.execute(
                        "DELETE FROM book_companion_links WHERE id = ?",
                        (link_id,),
                    )
                else:
                    con.execute(
                        "UPDATE book_companion_links "
                        "SET candidate_id = NULL, read_id = ?, updated_at = CURRENT_TIMESTAMP "
                        "WHERE id = ?",
                        (clean_target_id, link_id),
                    )
                    target_link_keys.add(link_key)
                    transferred_companion_links += 1
        else:
            existing_target_links = con.execute(
                "SELECT id, url FROM book_companion_links WHERE candidate_id = ?",
                (clean_target_id,),
            ).fetchall()
            target_link_keys_by_id = {
                int(row["id"]): companion_link_dedupe_key(dict(row))
                for row in existing_target_links
            }
            target_link_keys = set(target_link_keys_by_id.values())
            source_link_rows = con.execute(
                "SELECT id, candidate_id, url FROM book_companion_links "
                "WHERE read_id = ? ORDER BY id ASC",
                (clean_source_id,),
            ).fetchall()
            for link_row in source_link_rows:
                link_id = int(link_row["id"])
                link_key = companion_link_dedupe_key(dict(link_row))
                already_on_target_other_row = (
                    link_key in target_link_keys
                    and target_link_keys_by_id.get(link_id) != link_key
                )
                if already_on_target_other_row:
                    con.execute(
                        "DELETE FROM book_companion_links WHERE id = ?",
                        (link_id,),
                    )
                else:
                    con.execute(
                        "UPDATE book_companion_links "
                        "SET candidate_id = ?, read_id = NULL, updated_at = CURRENT_TIMESTAMP "
                        "WHERE id = ?",
                        (clean_target_id, link_id),
                    )
                    target_link_keys.add(link_key)
                    target_link_keys_by_id[link_id] = link_key
                    transferred_companion_links += 1

    transferred_components = 0
    if has_components_table:
        if source_kind == "candidate":
            existing_target_components = con.execute(
                "SELECT id, position, title, component_type "
                "FROM book_components WHERE read_id = ? ORDER BY position ASC, id ASC",
                (clean_target_id,),
            ).fetchall()
            target_components_by_key: dict[tuple[str, str], list[int]] = {}
            for row in existing_target_components:
                target_components_by_key.setdefault(
                    component_dedupe_key(dict(row)), []
                ).append(int(row["id"]))
            next_pos = max(
                (int(row["position"]) for row in existing_target_components),
                default=0,
            )
            source_component_rows = con.execute(
                "SELECT id, position, title, component_type, is_read, completed_at, rating, note "
                "FROM book_components "
                "WHERE candidate_id = ? AND (read_id IS NULL OR read_id != ?) "
                "ORDER BY position ASC, id ASC",
                (clean_source_id, clean_target_id),
            ).fetchall()
            for comp_row in source_component_rows:
                comp_id = int(comp_row["id"])
                comp_key = component_dedupe_key(dict(comp_row))
                matching_target_ids = target_components_by_key.get(comp_key, [])
                merged = any(
                    merge_component_metadata_if_compatible(con, target_id, dict(comp_row))
                    for target_id in matching_target_ids
                    if target_id != comp_id
                )
                if merged:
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
                    target_components_by_key.setdefault(comp_key, []).append(comp_id)
                    transferred_components += 1
        else:
            existing_target_components = con.execute(
                "SELECT id, position, title, component_type "
                "FROM book_components WHERE candidate_id = ? ORDER BY position ASC, id ASC",
                (clean_target_id,),
            ).fetchall()
            target_components_by_key = {}
            for row in existing_target_components:
                target_components_by_key.setdefault(
                    component_dedupe_key(dict(row)), []
                ).append(int(row["id"]))
            next_pos = max(
                (int(row["position"]) for row in existing_target_components),
                default=0,
            )
            source_component_rows = con.execute(
                "SELECT id, candidate_id, position, title, component_type, "
                "is_read, completed_at, rating, note "
                "FROM book_components WHERE read_id = ? ORDER BY position ASC, id ASC",
                (clean_source_id,),
            ).fetchall()
            for comp_row in source_component_rows:
                comp_id = int(comp_row["id"])
                comp_key = component_dedupe_key(dict(comp_row))
                matching_target_ids = target_components_by_key.get(comp_key, [])
                merged = any(
                    merge_component_metadata_if_compatible(con, target_id, dict(comp_row))
                    for target_id in matching_target_ids
                    if target_id != comp_id
                )
                if merged:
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
                    target_components_by_key.setdefault(comp_key, []).append(comp_id)
                    transferred_components += 1
    transferred_copies = transfer_book_copies_in_connection(
        con,
        source_kind=source_kind,
        source_id=clean_source_id,
        target_kind=target_kind,
        target_id=clean_target_id,
    )
    transferred_custom_field_values = transfer_book_custom_field_values_in_connection(
        con,
        source_kind=source_kind,
        source_id=clean_source_id,
        target_kind=target_kind,
        target_id=clean_target_id,
    )

    return {
        "custom_list_items": transferred_list_items,
        "reading_challenge_prompts": transferred_prompts,
        "book_loans": transferred_loans,
        "book_relationships": rel_transfer["moved"],
        "book_awards": transferred_awards,
        "book_companion_links": transferred_companion_links,
        "book_components": transferred_components,
        "book_copies": transferred_copies,
        "book_custom_field_values": transferred_custom_field_values,
    }


def transfer_book_custom_field_values_in_connection(
    con: sqlite3.Connection,
    *,
    source_kind: BookLinkKind,
    source_id: int,
    target_kind: BookLinkKind,
    target_id: int,
) -> int:
    """Atomically transfer book_custom_field_values rows between a candidate and a read.

    When the target book already has a value for the same custom field, the target's
    existing value is preserved and the duplicate source row is removed so no unique
    constraint violation or stranded row occurs.
    """
    if source_kind not in _VALID_KINDS or target_kind not in _VALID_KINDS:
        raise ValueError("source_kind and target_kind must be 'candidate' or 'read'.")
    if source_kind == target_kind and int(source_id) == int(target_id):
        return 0
    if not _table_exists(con, "book_custom_field_values"):
        return 0

    source_col = _column_for_kind(source_kind)
    target_col = _column_for_kind(target_kind)
    clean_source_id = int(source_id)
    clean_target_id = int(target_id)

    source_rows = con.execute(
        f"SELECT id, field_id FROM book_custom_field_values "
        f"WHERE {source_col} = ? ORDER BY id ASC",
        (clean_source_id,),
    ).fetchall()
    if not source_rows:
        return 0

    existing_target_field_ids = {
        int(row["field_id"])
        for row in con.execute(
            f"SELECT field_id FROM book_custom_field_values WHERE {target_col} = ?",
            (clean_target_id,),
        ).fetchall()
    }

    transferred = 0
    for row in source_rows:
        row_id = int(row["id"])
        field_id = int(row["field_id"])
        if field_id in existing_target_field_ids:
            con.execute(
                "DELETE FROM book_custom_field_values WHERE id = ?",
                (row_id,),
            )
            continue
        con.execute(
            f"UPDATE book_custom_field_values "
            f"SET {target_col} = ?, {source_col} = NULL, updated_at = CURRENT_TIMESTAMP "
            f"WHERE id = ?",
            (clean_target_id, row_id),
        )
        existing_target_field_ids.add(field_id)
        transferred += 1

    return transferred


_EVENT_KEY_READ_ID_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^read:(\d+)(?::|$)"),
    re.compile(r"^manual-read:[^:]+:(\d+)$"),
    re.compile(r"^attribution:read:(\d+):"),
)


def _extract_read_ids_from_event_row(event_key: Any, metadata: Any) -> set[int]:
    """Extract positive integer read IDs referenced by a recommendation_events row."""
    found: set[int] = set()
    key_str = str(event_key or "").strip()
    if key_str:
        for pattern in _EVENT_KEY_READ_ID_PATTERNS:
            match = pattern.match(key_str)
            if match is not None:
                parsed = int(match.group(1))
                if parsed > 0:
                    found.add(parsed)
                break
    if metadata:
        try:
            parsed_meta = json.loads(str(metadata))
        except (TypeError, ValueError):
            parsed_meta = None
        if isinstance(parsed_meta, dict):
            raw_rid = parsed_meta.get("read_id")
            if isinstance(raw_rid, int) and not isinstance(raw_rid, bool) and raw_rid > 0:
                found.add(raw_rid)
    return found


def backfill_stranded_book_copies_in_connection(
    con: sqlite3.Connection,
) -> dict[str, int]:
    """Idempotently reparent book_copies stranded on status='read' candidates onto matching reads.

    Matches candidates to existing reads using recorded link events first
    (recommendation_outcomes and recommendation_events) and deterministic work
    identity matching as a fallback. Candidates matching zero or multiple distinct
    reads are skipped so copies are never attached to the wrong book.
    """
    summary = {
        "stranded_candidates": 0,
        "reparented_candidates": 0,
        "reparented_copies": 0,
        "skipped_unmatched": 0,
        "skipped_ambiguous": 0,
    }
    previous_row_factory = con.row_factory
    con.row_factory = sqlite3.Row
    try:
        if (
            not _table_exists(con, "book_copies")
            or not _table_exists(con, "candidates")
            or not _table_exists(con, "reads")
        ):
            return summary

        stranded_rows = con.execute(
            "SELECT DISTINCT c.id "
            "FROM book_copies bc "
            "JOIN candidates c ON c.id = bc.candidate_id "
            "WHERE bc.candidate_id IS NOT NULL "
            "  AND bc.read_id IS NULL "
            "  AND c.status = 'read' "
            "ORDER BY c.id ASC"
        ).fetchall()
        stranded_candidate_ids = [int(row["id"]) for row in stranded_rows]
        summary["stranded_candidates"] = len(stranded_candidate_ids)
        if not stranded_candidate_ids:
            return summary

        read_rows = [
            dict(row)
            for row in con.execute("SELECT * FROM reads ORDER BY id ASC").fetchall()
        ]
        if not read_rows:
            summary["skipped_unmatched"] = len(stranded_candidate_ids)
            return summary
        existing_read_ids = {int(row["id"]) for row in read_rows}

        # Tier 1: Recorded candidate -> read link events.
        event_matches_by_candidate: dict[int, set[int]] = {}
        has_events = _table_exists(con, "recommendation_events")
        has_outcomes = _table_exists(con, "recommendation_outcomes")

        for start in range(0, len(stranded_candidate_ids), 400):
            chunk = stranded_candidate_ids[start : start + 400]
            placeholders = ",".join("?" for _ in chunk)
            if has_events and has_outcomes:
                for row in con.execute(
                    f"SELECT e.candidate_id, o.read_id "
                    f"FROM recommendation_outcomes o "
                    f"JOIN recommendation_events e ON e.id = o.event_id "
                    f"WHERE e.candidate_id IN ({placeholders}) "
                    f"  AND o.read_id IS NOT NULL",
                    chunk,
                ).fetchall():
                    cid = int(row["candidate_id"])
                    rid = int(row["read_id"])
                    if rid in existing_read_ids:
                        event_matches_by_candidate.setdefault(cid, set()).add(rid)
            if has_events:
                for row in con.execute(
                    f"SELECT candidate_id, event_key, metadata "
                    f"FROM recommendation_events "
                    f"WHERE candidate_id IN ({placeholders})",
                    chunk,
                ).fetchall():
                    cid = int(row["candidate_id"])
                    for rid in _extract_read_ids_from_event_row(
                        row["event_key"], row["metadata"]
                    ):
                        if rid in existing_read_ids:
                            event_matches_by_candidate.setdefault(cid, set()).add(rid)

        resolved_targets: dict[int, int] = {}
        fallback_candidate_ids: list[int] = []
        for cid in stranded_candidate_ids:
            matched_event_reads = event_matches_by_candidate.get(cid, set())
            if len(matched_event_reads) == 1:
                resolved_targets[cid] = next(iter(matched_event_reads))
            elif len(matched_event_reads) > 1:
                summary["skipped_ambiguous"] += 1
            else:
                fallback_candidate_ids.append(cid)

        # Tier 2: Deterministic work identity matching fallback.
        if fallback_candidate_ids:
            from .identity import (
                book_row_identity_match_keys,
                candidate_quality_identity_projection,
            )
            from .ingestion import read_identity_rows_with_current_verified_work_ids
            from .quality import _projected_verified_identity_row

            metadata_rows: list[dict[str, Any]] = []
            if _table_exists(con, "read_metadata"):
                try:
                    metadata_rows = [
                        dict(row)
                        for row in con.execute(
                            "SELECT read_id, verified_work_id, identity_provider, "
                            "identity_provider_id, identity_hash "
                            "FROM read_metadata WHERE verified_work_id != ''"
                        ).fetchall()
                    ]
                except sqlite3.OperationalError:
                    metadata_rows = []

            enriched_reads = read_identity_rows_with_current_verified_work_ids(
                read_rows, metadata_rows
            )
            read_keys_by_id = {
                int(item["id"]): book_row_identity_match_keys(item)
                for item in enriched_reads
            }

            has_quality = _table_exists(con, "candidate_quality")
            projection = (
                candidate_quality_identity_projection(con) if has_quality else ""
            )

            candidates_by_id: dict[int, dict[str, Any]] = {}
            for start in range(0, len(fallback_candidate_ids), 400):
                chunk = fallback_candidate_ids[start : start + 400]
                placeholders = ",".join("?" for _ in chunk)
                if has_quality and projection:
                    query = (
                        f"SELECT c.*, {projection} "
                        f"FROM candidates c "
                        f"LEFT JOIN candidate_quality q ON q.candidate_id = c.id "
                        f"WHERE c.id IN ({placeholders})"
                    )
                else:
                    query = f"SELECT c.* FROM candidates c WHERE c.id IN ({placeholders})"
                for row in con.execute(query, chunk).fetchall():
                    candidates_by_id[int(row["id"])] = dict(row)

            for cid in fallback_candidate_ids:
                cand_row = candidates_by_id.get(cid)
                if cand_row is None:
                    summary["skipped_unmatched"] += 1
                    continue
                projected_cand = _projected_verified_identity_row(cand_row)
                cand_keys = book_row_identity_match_keys(projected_cand)
                matched_reads = [
                    rid
                    for rid, r_keys in read_keys_by_id.items()
                    if r_keys.matches_index(cand_keys)
                ]
                if len(matched_reads) == 1:
                    resolved_targets[cid] = matched_reads[0]
                elif len(matched_reads) > 1:
                    summary["skipped_ambiguous"] += 1
                else:
                    summary["skipped_unmatched"] += 1

        for cid in sorted(resolved_targets):
            target_read_id = resolved_targets[cid]
            moved = transfer_book_copies_in_connection(
                con,
                source_kind="candidate",
                source_id=cid,
                target_kind="read",
                target_id=target_read_id,
            )
            summary["reparented_candidates"] += 1
            summary["reparented_copies"] += moved

        return summary
    finally:
        con.row_factory = previous_row_factory
