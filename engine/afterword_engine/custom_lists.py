"""Curated ordered personal lists with per-item notes and atomic reordering."""

from __future__ import annotations

import sqlite3
from typing import Any

from .isbn import isbn_parts, normalize_isbn_identifier

MAX_CUSTOM_LIST_NAME_LENGTH = 80
MAX_CUSTOM_LIST_DESCRIPTION_LENGTH = 500
MAX_CUSTOM_LIST_ITEM_NOTE_LENGTH = 500

LIST_NAME_REQUIRED_ERROR = "List name is required."
LIST_NAME_LENGTH_ERROR = (
    f"List name must be {MAX_CUSTOM_LIST_NAME_LENGTH} characters or fewer."
)
LIST_DESCRIPTION_LENGTH_ERROR = (
    f"List description must be {MAX_CUSTOM_LIST_DESCRIPTION_LENGTH} characters or fewer."
)
LIST_ITEM_NOTE_LENGTH_ERROR = (
    f"List item note must be {MAX_CUSTOM_LIST_ITEM_NOTE_LENGTH} characters or fewer."
)
LIST_NAME_DUPLICATE_ERROR = "A list with that name already exists."
LIST_ITEM_BOOK_TARGET_ERROR = (
    "Provide exactly one of candidate_id or read_id as a positive integer."
)
LIST_ITEM_POSITION_ERROR = "List item position must be a positive integer."
LIST_ITEM_DUPLICATE_ERROR = "This book is already in that list."
CUSTOM_LIST_NOTE_MERGE_SEPARATOR = "\n\n"


class CustomListNotFoundError(LookupError):
    """Raised when a requested custom list, item, or referenced book does not exist."""


class CustomListNoteMergeConflictError(ValueError):
    """Raised when merging distinct candidate and read list notes exceeds the note limit."""

    def __init__(
        self,
        message: str,
        *,
        conflicts: list[dict[str, Any]] | None = None,
    ) -> None:
        super().__init__(message)
        self.conflicts = conflicts or []


def validate_list_name(raw: Any) -> str:
    """Normalize and validate a custom list name."""
    if not isinstance(raw, str):
        raise ValueError(LIST_NAME_REQUIRED_ERROR)
    cleaned = " ".join(raw.split())
    if not cleaned:
        raise ValueError(LIST_NAME_REQUIRED_ERROR)
    if len(cleaned) > MAX_CUSTOM_LIST_NAME_LENGTH:
        raise ValueError(LIST_NAME_LENGTH_ERROR)
    return cleaned


def validate_list_description(raw: Any) -> str:
    """Normalize and validate an optional custom list description."""
    if raw is None:
        return ""
    if not isinstance(raw, str):
        raise ValueError("List description must be text.")
    cleaned = raw.strip()
    if len(cleaned) > MAX_CUSTOM_LIST_DESCRIPTION_LENGTH:
        raise ValueError(LIST_DESCRIPTION_LENGTH_ERROR)
    return cleaned


def validate_item_note(raw: Any) -> str:
    """Normalize and validate an optional per-item list note."""
    if raw is None:
        return ""
    if not isinstance(raw, str):
        raise ValueError("List item note must be text.")
    cleaned = raw.strip()
    if len(cleaned) > MAX_CUSTOM_LIST_ITEM_NOTE_LENGTH:
        raise ValueError(LIST_ITEM_NOTE_LENGTH_ERROR)
    return cleaned


def validate_positive_int(raw: Any, error_message: str) -> int:
    """Validate that a value is a strictly positive integer (excluding booleans)."""
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 1:
        raise ValueError(error_message)
    return raw


def _table_exists(con: sqlite3.Connection, table_name: str) -> bool:
    row = con.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (table_name,),
    ).fetchone()
    return row is not None


def _compact_list_positions_in_connection(
    con: sqlite3.Connection, list_id: int
) -> list[dict[str, int]]:
    rows = con.execute(
        "SELECT id, position FROM custom_list_items "
        "WHERE list_id=? ORDER BY position ASC, id ASC",
        (list_id,),
    ).fetchall()
    positions: list[dict[str, int]] = []
    for pos, row in enumerate(rows, start=1):
        row_id = int(row["id"])
        if int(row["position"]) != pos:
            con.execute(
                "UPDATE custom_list_items SET position=?, updated_at=CURRENT_TIMESTAMP "
                "WHERE id=?",
                (pos, row_id),
            )
        positions.append({"id": row_id, "position": pos})
    return positions


def _serialize_list_summary(
    row: sqlite3.Row,
    members: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "name": str(row["name"] or ""),
        "description": str(row["description"] or ""),
        "item_count": len(members),
        "members": members,
        "created_at": str(row["created_at"] or ""),
        "updated_at": str(row["updated_at"] or ""),
    }


def list_custom_lists_in_connection(con: sqlite3.Connection) -> list[dict[str, Any]]:
    """Return all custom lists for the active profile with lightweight member summaries."""
    if not _table_exists(con, "custom_lists"):
        return []
    list_rows = con.execute(
        "SELECT id, name, description, created_at, updated_at "
        "FROM custom_lists ORDER BY LOWER(name) ASC, id ASC"
    ).fetchall()
    if not list_rows:
        return []
    item_rows = con.execute(
        "SELECT id, list_id, candidate_id, read_id, position, note "
        "FROM custom_list_items ORDER BY list_id ASC, position ASC, id ASC"
    ).fetchall()
    members_by_list: dict[int, list[dict[str, Any]]] = {}
    for item in item_rows:
        lid = int(item["list_id"])
        members_by_list.setdefault(lid, []).append(
            {
                "id": int(item["id"]),
                "candidate_id": (
                    int(item["candidate_id"])
                    if item["candidate_id"] is not None
                    else None
                ),
                "read_id": (
                    int(item["read_id"]) if item["read_id"] is not None else None
                ),
                "position": int(item["position"]),
                "note": str(item["note"] or ""),
            }
        )
    return [
        _serialize_list_summary(row, members_by_list.get(int(row["id"]), []))
        for row in list_rows
    ]


def _extract_item_isbns(
    row: sqlite3.Row, *, is_read: bool
) -> tuple[str | None, str | None, str | None]:
    if is_read:
        raw = str(row["read_isbn"] or "").strip()
        if not raw:
            return None, None, None
        isbn13, isbn10 = isbn_parts(raw)
        if not isbn13 and not isbn10:
            compact = normalize_isbn_identifier(raw)
            if len(compact) == 13:
                isbn13 = compact
            elif len(compact) == 10:
                isbn10 = compact
        primary = isbn13 or isbn10 or raw
        return isbn13 or None, isbn10 or None, primary or None
    isbn13 = str(row["candidate_isbn13"] or "").strip()
    isbn10 = str(row["candidate_isbn10"] or "").strip()
    primary = isbn13 or isbn10
    return isbn13 or None, isbn10 or None, primary or None


def _serialize_item_row(row: sqlite3.Row) -> dict[str, Any]:
    is_read = row["read_id"] is not None
    raw_rating = row["read_rating"]
    rating: int | float | None = None
    if raw_rating is not None:
        try:
            numeric = float(raw_rating)
            if numeric > 0:
                rating = int(numeric) if numeric.is_integer() else numeric
        except (TypeError, ValueError):
            rating = None
    isbn13, isbn10, isbn = _extract_item_isbns(row, is_read=is_read)
    raw_format = (
        row["read_book_format"] if is_read else row["candidate_book_format"]
    )
    book_format = str(raw_format or "").strip().lower() or None
    return {
        "id": int(row["id"]),
        "list_id": int(row["list_id"]),
        "book_type": "read" if is_read else "candidate",
        "candidate_id": (
            int(row["candidate_id"]) if row["candidate_id"] is not None else None
        ),
        "read_id": int(row["read_id"]) if row["read_id"] is not None else None,
        "position": int(row["position"]),
        "note": str(row["note"] or ""),
        "title": str(row["read_title"] if is_read else row["candidate_title"] or ""),
        "author": str(row["read_author"] if is_read else row["candidate_author"] or ""),
        "status": "read" if is_read else str(row["candidate_status"] or ""),
        "rating": rating if is_read else None,
        "read_at": str(row["read_at"] or "") or None if is_read else None,
        "cover_url": str(row["candidate_cover_url"] or "") if not is_read else "",
        "isbn13": isbn13,
        "isbn10": isbn10,
        "isbn": isbn,
        "book_format": book_format,
        "created_at": str(row["created_at"] or ""),
        "updated_at": str(row["updated_at"] or ""),
    }


def get_custom_list_detail_in_connection(
    con: sqlite3.Connection, list_id: int
) -> dict[str, Any]:
    """Return a single custom list with its ordered items and joined book metadata."""
    list_row = con.execute(
        "SELECT id, name, description, created_at, updated_at "
        "FROM custom_lists WHERE id=?",
        (list_id,),
    ).fetchone()
    if not list_row:
        raise CustomListNotFoundError("Custom list not found.")
    item_rows = con.execute(
        "SELECT i.id, i.list_id, i.candidate_id, i.read_id, i.position, i.note, "
        "i.created_at, i.updated_at, "
        "c.title AS candidate_title, c.author AS candidate_author, "
        "c.status AS candidate_status, c.cover_url AS candidate_cover_url, "
        "c.isbn13 AS candidate_isbn13, c.isbn10 AS candidate_isbn10, "
        "c.book_format AS candidate_book_format, "
        "r.title AS read_title, r.author AS read_author, "
        "r.rating AS read_rating, r.read_at AS read_at, "
        "r.isbn AS read_isbn, r.book_format AS read_book_format "
        "FROM custom_list_items i "
        "LEFT JOIN candidates c ON c.id = i.candidate_id "
        "LEFT JOIN reads r ON r.id = i.read_id "
        "WHERE i.list_id=? "
        "ORDER BY i.position ASC, i.id ASC",
        (list_id,),
    ).fetchall()
    items = [_serialize_item_row(row) for row in item_rows]
    return {
        "id": int(list_row["id"]),
        "name": str(list_row["name"] or ""),
        "description": str(list_row["description"] or ""),
        "item_count": len(items),
        "items": items,
        "created_at": str(list_row["created_at"] or ""),
        "updated_at": str(list_row["updated_at"] or ""),
    }


def create_custom_list_in_connection(
    con: sqlite3.Connection,
    name: Any,
    description: Any = "",
) -> dict[str, Any]:
    """Create a new custom list after validating name uniqueness and length limits."""
    clean_name = validate_list_name(name)
    clean_description = validate_list_description(description)
    existing = con.execute(
        "SELECT id FROM custom_lists WHERE name = ? COLLATE NOCASE",
        (clean_name,),
    ).fetchone()
    if existing:
        raise ValueError(LIST_NAME_DUPLICATE_ERROR)
    cursor = con.execute(
        "INSERT INTO custom_lists (name, description) VALUES (?, ?)",
        (clean_name, clean_description),
    )
    list_id = int(cursor.lastrowid or 0)
    return get_custom_list_detail_in_connection(con, list_id)


def update_custom_list_in_connection(
    con: sqlite3.Connection,
    list_id: int,
    *,
    name: Any = None,
    name_provided: bool = False,
    description: Any = None,
    description_provided: bool = False,
) -> dict[str, Any]:
    """Rename and/or update the description of an existing custom list."""
    existing = con.execute(
        "SELECT id, name, description FROM custom_lists WHERE id=?",
        (list_id,),
    ).fetchone()
    if not existing:
        raise CustomListNotFoundError("Custom list not found.")
    next_name = (
        validate_list_name(name) if name_provided else str(existing["name"] or "")
    )
    next_description = (
        validate_list_description(description)
        if description_provided
        else str(existing["description"] or "")
    )
    if name_provided:
        conflict = con.execute(
            "SELECT id FROM custom_lists WHERE name = ? COLLATE NOCASE AND id != ?",
            (next_name, list_id),
        ).fetchone()
        if conflict:
            raise ValueError(LIST_NAME_DUPLICATE_ERROR)
    con.execute(
        "UPDATE custom_lists SET name=?, description=?, updated_at=CURRENT_TIMESTAMP "
        "WHERE id=?",
        (next_name, next_description, list_id),
    )
    return get_custom_list_detail_in_connection(con, list_id)


def delete_custom_list_in_connection(
    con: sqlite3.Connection, list_id: int
) -> dict[str, Any]:
    """Delete a custom list without affecting any candidate or read records."""
    existing = con.execute(
        "SELECT id FROM custom_lists WHERE id=?",
        (list_id,),
    ).fetchone()
    if not existing:
        raise CustomListNotFoundError("Custom list not found.")
    con.execute("DELETE FROM custom_lists WHERE id=?", (list_id,))
    return {"deleted": True, "id": list_id}


def reorder_custom_list_item_in_connection(
    con: sqlite3.Connection,
    list_id: int,
    item_id: int,
    target_position: Any,
) -> tuple[int, list[dict[str, int]]]:
    """Move a list item to a 1-based position and compact all positions atomically."""
    validated_target = validate_positive_int(target_position, LIST_ITEM_POSITION_ERROR)
    rows = con.execute(
        "SELECT id, position FROM custom_list_items "
        "WHERE list_id=? ORDER BY position ASC, id ASC",
        (list_id,),
    ).fetchall()
    if not rows:
        raise CustomListNotFoundError("Custom list item not found.")
    current_positions = {int(row["id"]): int(row["position"]) for row in rows}
    if item_id not in current_positions:
        raise CustomListNotFoundError("Custom list item not found.")

    clamped_target = max(1, min(validated_target, len(rows)))
    ordered_ids = [int(row["id"]) for row in rows if int(row["id"]) != item_id]
    ordered_ids.insert(clamped_target - 1, item_id)

    positions: list[dict[str, int]] = []
    for pos, row_id in enumerate(ordered_ids, start=1):
        if current_positions.get(row_id) != pos:
            con.execute(
                "UPDATE custom_list_items SET position=?, updated_at=CURRENT_TIMESTAMP "
                "WHERE id=?",
                (pos, row_id),
            )
        positions.append({"id": row_id, "position": pos})
    con.execute(
        "UPDATE custom_lists SET updated_at=CURRENT_TIMESTAMP WHERE id=?",
        (list_id,),
    )
    return clamped_target, positions


def add_custom_list_item_in_connection(
    con: sqlite3.Connection,
    list_id: int,
    *,
    candidate_id: Any = None,
    read_id: Any = None,
    note: Any = "",
    position: Any = None,
) -> dict[str, Any]:
    """Add a candidate or read to a custom list with optional note and position."""
    has_candidate = candidate_id is not None
    has_read = read_id is not None
    if has_candidate == has_read:
        raise ValueError(LIST_ITEM_BOOK_TARGET_ERROR)
    clean_candidate_id: int | None = None
    clean_read_id: int | None = None
    if has_candidate:
        clean_candidate_id = validate_positive_int(
            candidate_id, LIST_ITEM_BOOK_TARGET_ERROR
        )
    else:
        clean_read_id = validate_positive_int(read_id, LIST_ITEM_BOOK_TARGET_ERROR)

    clean_note = validate_item_note(note)
    target_position: int | None = None
    if position is not None:
        target_position = validate_positive_int(position, LIST_ITEM_POSITION_ERROR)

    list_row = con.execute(
        "SELECT id FROM custom_lists WHERE id=?",
        (list_id,),
    ).fetchone()
    if not list_row:
        raise CustomListNotFoundError("Custom list not found.")

    if clean_candidate_id is not None:
        cand = con.execute(
            "SELECT id FROM candidates WHERE id=?",
            (clean_candidate_id,),
        ).fetchone()
        if not cand:
            raise CustomListNotFoundError("Candidate not found.")
        dup = con.execute(
            "SELECT id FROM custom_list_items WHERE list_id=? AND candidate_id=?",
            (list_id, clean_candidate_id),
        ).fetchone()
    else:
        read = con.execute(
            "SELECT id FROM reads WHERE id=?",
            (clean_read_id,),
        ).fetchone()
        if not read:
            raise CustomListNotFoundError("Read book not found.")
        dup = con.execute(
            "SELECT id FROM custom_list_items WHERE list_id=? AND read_id=?",
            (list_id, clean_read_id),
        ).fetchone()

    if dup:
        raise ValueError(LIST_ITEM_DUPLICATE_ERROR)

    max_row = con.execute(
        "SELECT COALESCE(MAX(position), 0) AS max_pos FROM custom_list_items WHERE list_id=?",
        (list_id,),
    ).fetchone()
    next_position = int(max_row["max_pos"]) + 1 if max_row else 1

    cursor = con.execute(
        "INSERT INTO custom_list_items (list_id, candidate_id, read_id, position, note) "
        "VALUES (?, ?, ?, ?, ?)",
        (list_id, clean_candidate_id, clean_read_id, next_position, clean_note),
    )
    item_id = int(cursor.lastrowid or 0)
    if target_position is not None:
        reorder_custom_list_item_in_connection(con, list_id, item_id, target_position)
    else:
        con.execute(
            "UPDATE custom_lists SET updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (list_id,),
        )

    detail = get_custom_list_detail_in_connection(con, list_id)
    created_item = next(
        (item for item in detail["items"] if item["id"] == item_id), None
    )
    return {
        "item": created_item,
        "list": detail,
    }


def update_custom_list_item_in_connection(
    con: sqlite3.Connection,
    list_id: int,
    item_id: int,
    *,
    note: Any = None,
    note_provided: bool = False,
    position: Any = None,
    position_provided: bool = False,
) -> dict[str, Any]:
    """Update a list item's note and/or position atomically."""
    existing = con.execute(
        "SELECT id, list_id, note, position FROM custom_list_items "
        "WHERE id=? AND list_id=?",
        (item_id, list_id),
    ).fetchone()
    if not existing:
        raise CustomListNotFoundError("Custom list item not found.")

    if note_provided:
        clean_note = validate_item_note(note)
        con.execute(
            "UPDATE custom_list_items SET note=?, updated_at=CURRENT_TIMESTAMP "
            "WHERE id=? AND list_id=?",
            (clean_note, item_id, list_id),
        )
    if position_provided:
        reorder_custom_list_item_in_connection(con, list_id, item_id, position)
    else:
        con.execute(
            "UPDATE custom_lists SET updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (list_id,),
        )

    detail = get_custom_list_detail_in_connection(con, list_id)
    updated_item = next(
        (item for item in detail["items"] if item["id"] == item_id), None
    )
    return {
        "item": updated_item,
        "list": detail,
    }


def remove_custom_list_item_in_connection(
    con: sqlite3.Connection, list_id: int, item_id: int
) -> dict[str, Any]:
    """Remove an item from a custom list and compact the remaining positions."""
    existing = con.execute(
        "SELECT id FROM custom_list_items WHERE id=? AND list_id=?",
        (item_id, list_id),
    ).fetchone()
    if not existing:
        raise CustomListNotFoundError("Custom list item not found.")
    con.execute(
        "DELETE FROM custom_list_items WHERE id=? AND list_id=?",
        (item_id, list_id),
    )
    positions = _compact_list_positions_in_connection(con, list_id)
    con.execute(
        "UPDATE custom_lists SET updated_at=CURRENT_TIMESTAMP WHERE id=?",
        (list_id,),
    )
    return {
        "deleted": True,
        "id": item_id,
        "list_id": list_id,
        "positions": positions,
    }


def migrate_candidate_custom_lists_to_read_in_connection(
    con: sqlite3.Connection,
    candidate_id: int,
    read_id: int,
) -> int:
    """Atomically transfer candidate list memberships to read_id, preserving notes without truncation."""
    if candidate_id <= 0 or read_id <= 0:
        return 0
    if not _table_exists(con, "custom_list_items"):
        return 0
    rows = con.execute(
        "SELECT cli.id, cli.list_id, cli.position, cli.note, cl.name AS list_name "
        "FROM custom_list_items cli "
        "JOIN custom_lists cl ON cl.id = cli.list_id "
        "WHERE cli.candidate_id=? "
        "ORDER BY cli.list_id ASC, cli.position ASC, cli.id ASC",
        (candidate_id,),
    ).fetchall()
    if not rows:
        return 0

    planned_actions: list[tuple[str, int, int, int | None, str | None]] = []
    conflicts: list[dict[str, Any]] = []
    for row in rows:
        item_id = int(row["id"])
        list_id = int(row["list_id"])
        list_name = str(row["list_name"] or f"List #{list_id}")
        candidate_note = str(row["note"] or "").strip()
        existing_read_item = con.execute(
            "SELECT id, note FROM custom_list_items WHERE list_id=? AND read_id=?",
            (list_id, read_id),
        ).fetchone()
        if existing_read_item is None:
            planned_actions.append(("move", item_id, list_id, None, None))
            continue

        existing_item_id = int(existing_read_item["id"])
        raw_existing_note = str(existing_read_item["note"] or "")
        existing_note = raw_existing_note.strip()
        merged_note: str | None = None
        if not candidate_note:
            merged_note = None
        elif not existing_note:
            merged_note = candidate_note
        elif existing_note == candidate_note:
            merged_note = existing_note if raw_existing_note != existing_note else None
        else:
            combined = f"{existing_note}{CUSTOM_LIST_NOTE_MERGE_SEPARATOR}{candidate_note}"
            if len(combined) > MAX_CUSTOM_LIST_ITEM_NOTE_LENGTH:
                conflicts.append(
                    {
                        "list_id": list_id,
                        "list_name": list_name,
                        "existing_item_id": existing_item_id,
                        "candidate_item_id": item_id,
                        "combined_length": len(combined),
                        "max_length": MAX_CUSTOM_LIST_ITEM_NOTE_LENGTH,
                    }
                )
                continue
            merged_note = combined
        planned_actions.append(("merge", item_id, list_id, existing_item_id, merged_note))

    if conflicts:
        if len(conflicts) == 1:
            conflict = conflicts[0]
            message = (
                f"Cannot mark as read: combining the shortlist and reading history notes in "
                f"list '{conflict['list_name']}' would be {conflict['combined_length']} "
                f"characters (limit is {MAX_CUSTOM_LIST_ITEM_NOTE_LENGTH}). "
                f"Shorten or combine one of the list notes and try again."
            )
        else:
            list_names = ", ".join(f"'{c['list_name']}'" for c in conflicts)
            message = (
                f"Cannot mark as read: combining the shortlist and reading history notes in "
                f"lists {list_names} would exceed the {MAX_CUSTOM_LIST_ITEM_NOTE_LENGTH}-character "
                f"note limit. Shorten or combine the conflicting list notes and try again."
            )
        raise CustomListNoteMergeConflictError(message, conflicts=conflicts)

    migrated_count = 0
    lists_to_compact: set[int] = set()
    for action, item_id, list_id, target_existing_item_id, target_merged_note in planned_actions:
        if action == "move":
            con.execute(
                "UPDATE custom_list_items "
                "SET candidate_id=NULL, read_id=?, updated_at=CURRENT_TIMESTAMP "
                "WHERE id=?",
                (read_id, item_id),
            )
            con.execute(
                "UPDATE custom_lists SET updated_at=CURRENT_TIMESTAMP WHERE id=?",
                (list_id,),
            )
            migrated_count += 1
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
            migrated_count += 1

    for list_id in sorted(lists_to_compact):
        _compact_list_positions_in_connection(con, list_id)
        con.execute(
            "UPDATE custom_lists SET updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (list_id,),
        )

    return migrated_count
