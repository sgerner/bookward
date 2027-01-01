"""Shelf audit catalog snapshots and atomic batch reconciliation."""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from typing import Any, Literal

from .book_copies import (
    book_copies_table_exists,
    ensure_primary_copy_materialized,
    list_book_copies,
    update_book_copy,
)
from .book_format import normalize_book_format
from .isbn import canonical_isbn
from .shelf_acquisition import (
    SHELF_PATH_JOINER,
    matches_shelf_path_prefix,
    normalize_copy_condition,
    normalize_disposition_status,
    normalize_inventory_status,
    normalize_last_verified_at,
    normalize_shelf_location,
    parse_shelf_location_path,
    validate_inventory_status_input,
    validate_last_verified_at_input,
    validate_shelf_location_input,
)

MAX_SHELF_AUDIT_ITEMS = 2000

_LIBRARY_CANDIDATE_STATUSES = frozenset({"saved", "maybe_later", "imported"})


def normalize_required_shelf_path(value: Any) -> str:
    """Validate and format a non-empty shelf path for auditing."""
    validated = validate_shelf_location_input(value)
    segments = parse_shelf_location_path(validated)
    if not segments:
        raise ValueError("shelf_path must be a non-empty shelf path.")
    return SHELF_PATH_JOINER.join(segments)


def _collect_canonical_isbns(*values: Any) -> list[str]:
    seen: list[str] = []
    for raw in values:
        if raw is None or isinstance(raw, bool):
            continue
        isbn = canonical_isbn(raw)
        if isbn and isbn not in seen:
            seen.append(isbn)
    return seen


def _table_exists(con: sqlite3.Connection, name: str) -> bool:
    row = con.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (name,),
    ).fetchone()
    return row is not None


def _build_copy_entry(
    *,
    target_type: Literal["read", "candidate"],
    target_id: int,
    copy_id: int | None,
    is_primary: bool,
    title: str,
    author: str,
    isbns: list[str],
    shelf_location: str | None,
    inventory_status: str | None,
    last_verified_at: str | None,
    book_format: str | None,
    copy_condition: str | None,
) -> dict[str, Any]:
    return {
        "target_type": target_type,
        "target_id": target_id,
        "copy_id": copy_id,
        "is_primary": is_primary,
        "title": title,
        "author": author,
        "isbn13": isbns[0] if isbns else None,
        "isbns": isbns,
        "shelf_location": shelf_location,
        "inventory_status": inventory_status,
        "last_verified_at": last_verified_at,
        "book_format": book_format,
        "copy_condition": copy_condition,
    }


def _candidate_in_library(
    row: Mapping[str, Any],
    *,
    has_copies: bool,
    shelf_location: str | None,
) -> bool:
    status = str(row.get("status") or "").strip().lower()
    if status == "read":
        return False
    if has_copies or shelf_location is not None:
        return True
    if bool(row.get("owned")):
        return True
    return status in _LIBRARY_CANDIDATE_STATUSES


def build_shelf_audit_catalog(
    con: sqlite3.Connection,
    shelf_path: Any,
) -> dict[str, Any]:
    """Return expected active copies on ``shelf_path`` and other library copies with ISBNs."""
    normalized_path = normalize_required_shelf_path(shelf_path)
    has_copies_table = book_copies_table_exists(con)
    has_quality_table = _table_exists(con, "candidate_quality")

    copies_by_read: dict[int, list[dict[str, Any]]] = {}
    copies_by_candidate: dict[int, list[dict[str, Any]]] = {}
    if has_copies_table:
        for copy_row in con.execute(
            """
            SELECT *
            FROM book_copies
            ORDER BY is_primary DESC, id ASC
            """
        ).fetchall():
            copy_dict = dict(copy_row)
            rid = copy_dict.get("read_id")
            cid = copy_dict.get("candidate_id")
            if rid is not None:
                copies_by_read.setdefault(int(rid), []).append(copy_dict)
            elif cid is not None:
                copies_by_candidate.setdefault(int(cid), []).append(copy_dict)

    expected_copies: list[dict[str, Any]] = []
    other_copies: list[dict[str, Any]] = []

    def _classify_copy(entry: dict[str, Any]) -> None:
        loc = entry["shelf_location"]
        if loc and matches_shelf_path_prefix(loc, normalized_path):
            expected_copies.append(entry)
        elif entry["isbns"]:
            other_copies.append(entry)

    # 1. Reading history entries and their active copies
    read_rows = con.execute(
        "SELECT * FROM reads WHERE COALESCE(LOWER(TRIM(source)), '') != 'demo' "
        "ORDER BY LOWER(title) ASC, id ASC"
    ).fetchall()
    for raw_read in read_rows:
        read_dict = dict(raw_read)
        read_id = int(read_dict["id"])
        title = str(read_dict.get("title") or "").strip() or "Untitled"
        author = str(read_dict.get("author") or "").strip()
        parent_isbns = _collect_canonical_isbns(read_dict.get("isbn"))
        read_copies = copies_by_read.get(read_id, [])
        if read_copies:
            for copy_dict in read_copies:
                if normalize_disposition_status(copy_dict.get("disposition_status")) is not None:
                    continue
                isbns = _collect_canonical_isbns(copy_dict.get("isbn"), *parent_isbns)
                entry = _build_copy_entry(
                    target_type="read",
                    target_id=read_id,
                    copy_id=int(copy_dict["id"]),
                    is_primary=bool(copy_dict.get("is_primary")),
                    title=title,
                    author=author,
                    isbns=isbns,
                    shelf_location=normalize_shelf_location(copy_dict.get("shelf_location")),
                    inventory_status=normalize_inventory_status(copy_dict.get("inventory_status")),
                    last_verified_at=normalize_last_verified_at(copy_dict.get("last_verified_at")),
                    book_format=normalize_book_format(copy_dict.get("book_format")),
                    copy_condition=normalize_copy_condition(copy_dict.get("copy_condition")),
                )
                _classify_copy(entry)
        else:
            if normalize_disposition_status(read_dict.get("disposition_status")) is not None:
                continue
            entry = _build_copy_entry(
                target_type="read",
                target_id=read_id,
                copy_id=None,
                is_primary=True,
                title=title,
                author=author,
                isbns=parent_isbns,
                shelf_location=normalize_shelf_location(read_dict.get("shelf_location")),
                inventory_status=normalize_inventory_status(read_dict.get("inventory_status")),
                last_verified_at=normalize_last_verified_at(read_dict.get("last_verified_at")),
                book_format=normalize_book_format(read_dict.get("book_format")),
                copy_condition=normalize_copy_condition(read_dict.get("copy_condition")),
            )
            _classify_copy(entry)

    # 2. Candidate/shortlist entries and their active copies
    quality_isbns_by_candidate: dict[int, tuple[str, str]] = {}
    if has_quality_table:
        for q_row in con.execute(
            "SELECT candidate_id, isbn13, isbn10 FROM candidate_quality"
        ).fetchall():
            quality_isbns_by_candidate[int(q_row["candidate_id"])] = (
                str(q_row["isbn13"] or ""),
                str(q_row["isbn10"] or ""),
            )

    cand_rows = con.execute(
        "SELECT * FROM candidates WHERE COALESCE(LOWER(TRIM(status)), '') != 'read' "
        "ORDER BY LOWER(title) ASC, id ASC"
    ).fetchall()
    for raw_cand in cand_rows:
        cand_dict = dict(raw_cand)
        cand_id = int(cand_dict["id"])
        cand_copies = copies_by_candidate.get(cand_id, [])
        parent_shelf = normalize_shelf_location(cand_dict.get("shelf_location"))
        if not _candidate_in_library(
            cand_dict, has_copies=bool(cand_copies), shelf_location=parent_shelf
        ):
            continue
        title = str(cand_dict.get("title") or "").strip() or "Untitled"
        author = str(cand_dict.get("author") or "").strip()
        q13, q10 = quality_isbns_by_candidate.get(cand_id, ("", ""))
        parent_isbns = _collect_canonical_isbns(
            cand_dict.get("isbn13"),
            cand_dict.get("isbn10"),
            q13,
            q10,
        )
        if cand_copies:
            for copy_dict in cand_copies:
                if normalize_disposition_status(copy_dict.get("disposition_status")) is not None:
                    continue
                isbns = _collect_canonical_isbns(copy_dict.get("isbn"), *parent_isbns)
                entry = _build_copy_entry(
                    target_type="candidate",
                    target_id=cand_id,
                    copy_id=int(copy_dict["id"]),
                    is_primary=bool(copy_dict.get("is_primary")),
                    title=title,
                    author=author,
                    isbns=isbns,
                    shelf_location=normalize_shelf_location(copy_dict.get("shelf_location")),
                    inventory_status=normalize_inventory_status(copy_dict.get("inventory_status")),
                    last_verified_at=normalize_last_verified_at(copy_dict.get("last_verified_at")),
                    book_format=normalize_book_format(copy_dict.get("book_format")),
                    copy_condition=normalize_copy_condition(copy_dict.get("copy_condition")),
                )
                _classify_copy(entry)
        else:
            if normalize_disposition_status(cand_dict.get("disposition_status")) is not None:
                continue
            entry = _build_copy_entry(
                target_type="candidate",
                target_id=cand_id,
                copy_id=None,
                is_primary=True,
                title=title,
                author=author,
                isbns=parent_isbns,
                shelf_location=parent_shelf,
                inventory_status=normalize_inventory_status(cand_dict.get("inventory_status")),
                last_verified_at=normalize_last_verified_at(cand_dict.get("last_verified_at")),
                book_format=normalize_book_format(cand_dict.get("book_format")),
                copy_condition=normalize_copy_condition(cand_dict.get("copy_condition")),
            )
            _classify_copy(entry)

    return {
        "shelf_path": normalized_path,
        "expected_copies": expected_copies,
        "other_copies": other_copies,
    }


def reconcile_shelf_audit(
    con: sqlite3.Connection,
    *,
    shelf_path: Any,
    verified_at: Any = None,
    items: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Atomically apply shelf audit verifications, shelf moves, and missing flags.

    Caller must run this inside a SQLite transaction so any error rolls back all updates.
    """
    normalized_path = normalize_required_shelf_path(shelf_path)
    if verified_at is None or (isinstance(verified_at, str) and not verified_at.strip()):
        clean_verified_at = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    else:
        validated_date = validate_last_verified_at_input(verified_at)
        if validated_date is None:
            clean_verified_at = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        else:
            clean_verified_at = validated_date

    if len(items) > MAX_SHELF_AUDIT_ITEMS:
        raise ValueError(
            f"A single shelf audit cannot update more than {MAX_SHELF_AUDIT_ITEMS} copies."
        )

    seen_targets: dict[tuple[str, int, int | None], tuple[str, bool]] = {}
    normalized_items: list[dict[str, Any]] = []
    for raw_item in items:
        target_type = str(raw_item.get("target_type") or "").strip().lower()
        if target_type not in {"read", "candidate"}:
            raise ValueError("target_type must be 'read' or 'candidate'.")
        target_id = int(raw_item.get("target_id") or 0)
        if target_id <= 0:
            raise ValueError("target_id must be a positive integer.")
        raw_copy_id = raw_item.get("copy_id")
        copy_id: int | None = None
        if raw_copy_id is not None:
            copy_id = int(raw_copy_id)
            if copy_id <= 0:
                raise ValueError("copy_id must be a positive integer or null.")
        inventory_status = validate_inventory_status_input(raw_item.get("inventory_status"))
        if inventory_status not in {"present", "missing"}:
            raise ValueError("inventory_status must be 'present' or 'missing'.")
        move_to_shelf = bool(raw_item.get("move_to_shelf", False))

        dedupe_key = (target_type, target_id, copy_id)
        desired = (inventory_status, move_to_shelf)
        if dedupe_key in seen_targets:
            if seen_targets[dedupe_key] != desired:
                raise ValueError("Conflicting duplicate updates for the same book copy.")
            continue
        seen_targets[dedupe_key] = desired
        normalized_items.append(
            {
                "target_type": target_type,
                "target_id": target_id,
                "copy_id": copy_id,
                "inventory_status": inventory_status,
                "move_to_shelf": move_to_shelf,
            }
        )

    verified_count = 0
    moved_count = 0
    missing_count = 0
    touched_read_ids: list[int] = []
    touched_candidate_ids: list[int] = []

    for item in normalized_items:
        target_type = item["target_type"]
        target_id = item["target_id"]
        copy_id = item["copy_id"]
        inventory_status = item["inventory_status"]
        move_to_shelf = item["move_to_shelf"]

        if target_type == "read":
            parent_row = con.execute(
                "SELECT id FROM reads WHERE id=?",
                (target_id,),
            ).fetchone()
            if parent_row is None:
                raise LookupError(f"Read entry {target_id} not found.")
            if copy_id is None:
                materialized = ensure_primary_copy_materialized(
                    con, read_id=target_id, force=True
                )
                if materialized is None:
                    raise LookupError(f"Copy for read entry {target_id} could not be materialized.")
                resolved_copy_id = int(materialized["id"])
            else:
                existing_copy = con.execute(
                    "SELECT id, disposition_status FROM book_copies WHERE id=? AND read_id=?",
                    (copy_id, target_id),
                ).fetchone()
                if existing_copy is None:
                    raise LookupError(f"Copy {copy_id} for read entry {target_id} not found.")
                if normalize_disposition_status(existing_copy["disposition_status"]) is not None:
                    raise ValueError(f"Copy {copy_id} is deaccessioned and cannot be verified.")
                resolved_copy_id = copy_id

            fields: dict[str, Any] = {
                "inventory_status": inventory_status,
                "last_verified_at": clean_verified_at,
            }
            if move_to_shelf:
                fields["shelf_location"] = normalized_path
            updated = update_book_copy(
                con,
                resolved_copy_id,
                read_id=target_id,
                fields=fields,
            )
            if updated is None:
                raise LookupError(f"Copy {resolved_copy_id} for read entry {target_id} not found.")
            if target_id not in touched_read_ids:
                touched_read_ids.append(target_id)
        else:
            parent_row = con.execute(
                "SELECT id, status FROM candidates WHERE id=?",
                (target_id,),
            ).fetchone()
            if parent_row is None:
                raise LookupError(f"Candidate {target_id} not found.")
            if str(parent_row["status"] or "").strip().lower() == "read":
                raise ValueError(
                    f"Candidate {target_id} has already been marked read and cannot be reconciled."
                )
            if copy_id is None:
                materialized = ensure_primary_copy_materialized(
                    con, candidate_id=target_id, force=True
                )
                if materialized is None:
                    raise LookupError(f"Copy for candidate {target_id} could not be materialized.")
                resolved_copy_id = int(materialized["id"])
            else:
                existing_copy = con.execute(
                    "SELECT id, disposition_status FROM book_copies WHERE id=? AND candidate_id=?",
                    (copy_id, target_id),
                ).fetchone()
                if existing_copy is None:
                    raise LookupError(f"Copy {copy_id} for candidate {target_id} not found.")
                if normalize_disposition_status(existing_copy["disposition_status"]) is not None:
                    raise ValueError(f"Copy {copy_id} is deaccessioned and cannot be verified.")
                resolved_copy_id = copy_id

            fields = {
                "inventory_status": inventory_status,
                "last_verified_at": clean_verified_at,
            }
            if move_to_shelf:
                fields["shelf_location"] = normalized_path
            updated = update_book_copy(
                con,
                resolved_copy_id,
                candidate_id=target_id,
                fields=fields,
            )
            if updated is None:
                raise LookupError(f"Copy {resolved_copy_id} for candidate {target_id} not found.")
            if target_id not in touched_candidate_ids:
                touched_candidate_ids.append(target_id)

        if inventory_status == "present":
            verified_count += 1
        else:
            missing_count += 1
        if move_to_shelf:
            moved_count += 1

    updated_reads: list[dict[str, Any]] = []
    for rid in touched_read_ids:
        read_row = con.execute(
            "SELECT id, shelf_location, inventory_status, last_verified_at FROM reads WHERE id=?",
            (rid,),
        ).fetchone()
        if read_row is not None:
            copies = list_book_copies(con, read_id=rid)
            updated_reads.append(
                {
                    "id": rid,
                    "shelf_location": normalize_shelf_location(read_row["shelf_location"]),
                    "inventory_status": normalize_inventory_status(read_row["inventory_status"]),
                    "last_verified_at": normalize_last_verified_at(read_row["last_verified_at"]),
                    "copies": copies,
                    "copy_count": len(copies),
                }
            )

    updated_candidates: list[dict[str, Any]] = []
    for cid in touched_candidate_ids:
        cand_row = con.execute(
            "SELECT id, shelf_location, inventory_status, last_verified_at FROM candidates WHERE id=?",
            (cid,),
        ).fetchone()
        if cand_row is not None:
            copies = list_book_copies(con, candidate_id=cid)
            updated_candidates.append(
                {
                    "id": cid,
                    "shelf_location": normalize_shelf_location(cand_row["shelf_location"]),
                    "inventory_status": normalize_inventory_status(cand_row["inventory_status"]),
                    "last_verified_at": normalize_last_verified_at(cand_row["last_verified_at"]),
                    "copies": copies,
                    "copy_count": len(copies),
                }
            )

    return {
        "shelf_path": normalized_path,
        "verified_at": clean_verified_at,
        "verified_count": verified_count,
        "moved_count": moved_count,
        "missing_count": missing_count,
        "total_updated": len(normalized_items),
        "updated_reads": updated_reads,
        "updated_candidates": updated_candidates,
    }
