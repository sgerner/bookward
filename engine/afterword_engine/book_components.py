"""Validation, normalization, and SQLite persistence helpers for anthology book components."""

from __future__ import annotations

import math
import re
import sqlite3
from collections.abc import Collection, Mapping, Sequence
from datetime import datetime
from typing import Any

VALID_COMPONENT_TYPES: tuple[str, ...] = (
    "story",
    "novella",
    "essay",
    "poem",
    "other",
)
_VALID_COMPONENT_TYPE_SET = frozenset(VALID_COMPONENT_TYPES)

COMPONENT_TYPE_LABELS: dict[str, str] = {
    "story": "Story",
    "novella": "Novella",
    "essay": "Essay",
    "poem": "Poem",
    "other": "Other",
}

MAX_COMPONENT_TITLE_LENGTH = 240
MAX_COMPONENT_NOTE_LENGTH = 1000

_WHITESPACE_RE = re.compile(r"\s+")
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _collapse_whitespace(value: str) -> str:
    return _WHITESPACE_RE.sub(" ", value).strip()


def normalize_component_title(value: Any) -> str:
    """Validate and trim a required non-empty component title."""
    if not isinstance(value, str):
        raise ValueError("title must be a non-empty string.")
    cleaned = _collapse_whitespace(value)
    if not cleaned:
        raise ValueError("title is required.")
    if len(cleaned) > MAX_COMPONENT_TITLE_LENGTH:
        raise ValueError(
            f"title must be {MAX_COMPONENT_TITLE_LENGTH} characters or fewer."
        )
    return cleaned


def normalize_component_type(value: Any) -> str | None:
    """Validate and normalize an optional component piece type."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(
            f"component_type must be one of: {', '.join(VALID_COMPONENT_TYPES)}."
        )
    cleaned = value.strip().lower()
    if not cleaned:
        return None
    if cleaned not in _VALID_COMPONENT_TYPE_SET:
        raise ValueError(
            f"component_type must be one of: {', '.join(VALID_COMPONENT_TYPES)}."
        )
    return cleaned


def normalize_component_is_read(value: Any) -> bool:
    """Validate a binary read checkoff flag."""
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    raise ValueError("is_read must be a boolean.")


def normalize_component_completed_at(value: Any) -> str | None:
    """Validate an optional YYYY-MM-DD completion date."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("completed_at must be a YYYY-MM-DD date string.")
    cleaned = value.strip()
    if not cleaned:
        return None
    if not _ISO_DATE_RE.fullmatch(cleaned):
        raise ValueError("completed_at must use YYYY-MM-DD format.")
    try:
        datetime.strptime(cleaned, "%Y-%m-%d")
    except ValueError as exc:
        raise ValueError("completed_at must be a valid calendar date.") from exc
    return cleaned


def normalize_component_rating(value: Any) -> float | None:
    """Validate an optional rating in 0.25-star increments from 0.25 to 5.0."""
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError("rating must be between 0.25 and 5.0 in 0.25-star increments.")
    parsed: float
    if isinstance(value, (int, float)):
        parsed = float(value)
    elif isinstance(value, str):
        cleaned = value.strip()
        if not cleaned:
            return None
        try:
            parsed = float(cleaned)
        except ValueError as exc:
            raise ValueError(
                "rating must be between 0.25 and 5.0 in 0.25-star increments."
            ) from exc
    else:
        raise ValueError("rating must be between 0.25 and 5.0 in 0.25-star increments.")
    if not math.isfinite(parsed * 4):
        raise ValueError("rating must be between 0.25 and 5.0 in 0.25-star increments.")
    steps = round(parsed * 4)
    if steps < 1 or steps > 20 or abs(parsed * 4 - steps) > 1e-9:
        raise ValueError("rating must be between 0.25 and 5.0 in 0.25-star increments.")
    return steps / 4.0


def normalize_component_note(value: Any) -> str:
    """Validate and trim an optional short note."""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError("note must be a string.")
    cleaned = value.strip()
    if len(cleaned) > MAX_COMPONENT_NOTE_LENGTH:
        raise ValueError(
            f"note must be {MAX_COMPONENT_NOTE_LENGTH} characters or fewer."
        )
    return cleaned


def component_dedupe_key(component: dict[str, Any]) -> tuple[str, str]:
    """Canonical case-insensitive key for deduplicating components during transfers/merges."""
    title = _collapse_whitespace(str(component.get("title") or "")).casefold()
    ctype = str(component.get("component_type") or "").strip().lower()
    return (title, ctype)


def merge_component_metadata_if_compatible(
    con: sqlite3.Connection,
    target_component_id: int,
    source_component: Mapping[str, Any],
) -> bool:
    """Merge a matching component when no completion data would be lost."""
    target_row = con.execute(
        "SELECT is_read, completed_at, rating, note "
        "FROM book_components WHERE id=?",
        (int(target_component_id),),
    ).fetchone()
    if target_row is None:
        return False

    target_completed_at = target_row["completed_at"]
    source_completed_at = source_component.get("completed_at")
    if (
        target_completed_at
        and source_completed_at
        and str(target_completed_at) != str(source_completed_at)
    ):
        return False

    target_rating = target_row["rating"]
    source_rating = source_component.get("rating")
    if (
        target_rating is not None
        and source_rating is not None
        and float(target_rating) != float(source_rating)
    ):
        return False

    target_note = str(target_row["note"] or "").strip()
    source_note = str(source_component.get("note") or "").strip()
    if target_note and source_note and target_note != source_note:
        return False
    merged_note = target_note or source_note

    con.execute(
        "UPDATE book_components "
        "SET is_read=?, completed_at=?, rating=?, note=?, "
        "updated_at=CURRENT_TIMESTAMP WHERE id=?",
        (
            1 if bool(target_row["is_read"]) or bool(source_component.get("is_read")) else 0,
            target_completed_at or source_completed_at,
            target_rating if target_rating is not None else source_rating,
            merged_note,
            int(target_component_id),
        ),
    )
    return True


def _book_components_table_exists(con: sqlite3.Connection) -> bool:
    row = con.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='book_components'"
    ).fetchone()
    return row is not None


def serialize_book_component(row: dict[str, Any]) -> dict[str, Any]:
    """Serialize a book_components row into a JSON-ready dictionary."""
    raw_rating = row.get("rating")
    rating = (
        float(raw_rating)
        if raw_rating is not None and not isinstance(raw_rating, bool)
        else None
    )
    raw_type = row.get("component_type")
    component_type = str(raw_type).strip().lower() if raw_type else None
    raw_completed = row.get("completed_at")
    completed_at = str(raw_completed).strip() if raw_completed else None
    return {
        "id": int(row["id"]),
        "candidate_id": (
            int(row["candidate_id"]) if row["candidate_id"] is not None else None
        ),
        "read_id": int(row["read_id"]) if row["read_id"] is not None else None,
        "position": int(row["position"]),
        "title": str(row["title"]),
        "component_type": component_type,
        "is_read": bool(row["is_read"]),
        "completed_at": completed_at,
        "rating": rating,
        "note": str(row.get("note") or ""),
        "created_at": str(row.get("created_at") or ""),
        "updated_at": str(row.get("updated_at") or ""),
    }


def _compact_component_positions(
    con: sqlite3.Connection,
    *,
    candidate_id: int | None = None,
    read_id: int | None = None,
) -> None:
    if candidate_id is not None:
        rows = con.execute(
            "SELECT id, position FROM book_components "
            "WHERE candidate_id=? ORDER BY position ASC, id ASC",
            (int(candidate_id),),
        ).fetchall()
    else:
        assert read_id is not None
        rows = con.execute(
            "SELECT id, position FROM book_components "
            "WHERE read_id=? ORDER BY position ASC, id ASC",
            (int(read_id),),
        ).fetchall()
    for index, row in enumerate(rows, start=1):
        if int(row["position"]) != index:
            con.execute(
                "UPDATE book_components SET position=? WHERE id=?",
                (index, int(row["id"])),
            )


def fetch_components_by_candidate_ids(
    con: sqlite3.Connection,
    candidate_ids: Collection[int],
) -> dict[int, list[dict[str, Any]]]:
    """Batch-load anthology components keyed by candidate_id."""
    if not _book_components_table_exists(con):
        return {}
    unique_ids = sorted({int(cid) for cid in candidate_ids if int(cid) > 0})
    if not unique_ids:
        return {}
    result: dict[int, list[dict[str, Any]]] = {}
    chunk_size = 500
    for start in range(0, len(unique_ids), chunk_size):
        chunk = unique_ids[start : start + chunk_size]
        placeholders = ",".join("?" for _ in chunk)
        rows = con.execute(
            "SELECT id, candidate_id, read_id, position, title, component_type, "
            "is_read, completed_at, rating, note, created_at, updated_at "
            "FROM book_components "
            f"WHERE candidate_id IN ({placeholders}) "
            "ORDER BY position ASC, id ASC",
            chunk,
        ).fetchall()
        for row in rows:
            serialized = serialize_book_component(dict(row))
            cid = serialized["candidate_id"]
            if cid is not None:
                result.setdefault(cid, []).append(serialized)
    return result


def fetch_components_by_read_ids(
    con: sqlite3.Connection,
    read_ids: Collection[int],
) -> dict[int, list[dict[str, Any]]]:
    """Batch-load anthology components keyed by read_id."""
    if not _book_components_table_exists(con):
        return {}
    unique_ids = sorted({int(rid) for rid in read_ids if int(rid) > 0})
    if not unique_ids:
        return {}
    result: dict[int, list[dict[str, Any]]] = {}
    chunk_size = 500
    for start in range(0, len(unique_ids), chunk_size):
        chunk = unique_ids[start : start + chunk_size]
        placeholders = ",".join("?" for _ in chunk)
        rows = con.execute(
            "SELECT id, candidate_id, read_id, position, title, component_type, "
            "is_read, completed_at, rating, note, created_at, updated_at "
            "FROM book_components "
            f"WHERE read_id IN ({placeholders}) "
            "ORDER BY position ASC, id ASC",
            chunk,
        ).fetchall()
        for row in rows:
            serialized = serialize_book_component(dict(row))
            rid = serialized["read_id"]
            if rid is not None:
                result.setdefault(rid, []).append(serialized)
    return result


def list_book_components(
    con: sqlite3.Connection,
    *,
    candidate_id: int | None = None,
    read_id: int | None = None,
) -> list[dict[str, Any]]:
    """Return all components attached to a candidate or read in display order."""
    if candidate_id is None and read_id is None:
        raise ValueError("Either candidate_id or read_id must be provided.")
    if candidate_id is not None:
        return fetch_components_by_candidate_ids(con, [int(candidate_id)]).get(
            int(candidate_id), []
        )
    assert read_id is not None
    return fetch_components_by_read_ids(con, [int(read_id)]).get(int(read_id), [])


def create_book_component(
    con: sqlite3.Connection,
    *,
    candidate_id: int | None = None,
    read_id: int | None = None,
    title: str,
    component_type: str | None = None,
    is_read: bool = False,
    completed_at: str | None = None,
    rating: float | int | str | None = None,
    note: str | None = "",
) -> dict[str, Any]:
    """Create a component entry appended to the end of a book's contents."""
    if candidate_id is None and read_id is None:
        raise ValueError("Either candidate_id or read_id must be provided.")
    clean_title = normalize_component_title(title)
    clean_type = normalize_component_type(component_type)
    clean_is_read = normalize_component_is_read(is_read)
    clean_completed_at = normalize_component_completed_at(completed_at)
    clean_rating = normalize_component_rating(rating)
    clean_note = normalize_component_note(note)

    if candidate_id is not None:
        max_row = con.execute(
            "SELECT COALESCE(MAX(position), 0) AS max_pos FROM book_components WHERE candidate_id=?",
            (int(candidate_id),),
        ).fetchone()
    else:
        assert read_id is not None
        max_row = con.execute(
            "SELECT COALESCE(MAX(position), 0) AS max_pos FROM book_components WHERE read_id=?",
            (int(read_id),),
        ).fetchone()
    next_position = int(max_row["max_pos"] if max_row is not None else 0) + 1

    cursor = con.execute(
        "INSERT INTO book_components "
        "(candidate_id, read_id, position, title, component_type, is_read, completed_at, rating, note) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            int(candidate_id) if candidate_id is not None else None,
            int(read_id) if read_id is not None else None,
            next_position,
            clean_title,
            clean_type,
            1 if clean_is_read else 0,
            clean_completed_at,
            clean_rating,
            clean_note,
        ),
    )
    assert cursor.lastrowid is not None
    component_id = int(cursor.lastrowid)
    row = con.execute(
        "SELECT id, candidate_id, read_id, position, title, component_type, "
        "is_read, completed_at, rating, note, created_at, updated_at "
        "FROM book_components WHERE id=?",
        (component_id,),
    ).fetchone()
    assert row is not None
    return serialize_book_component(dict(row))


def update_book_component(
    con: sqlite3.Connection,
    component_id: int,
    *,
    candidate_id: int | None = None,
    read_id: int | None = None,
    title: str,
    component_type: str | None = None,
    is_read: bool = False,
    completed_at: str | None = None,
    rating: float | int | str | None = None,
    note: str | None = "",
) -> dict[str, Any] | None:
    """Update an existing component scoped to a candidate or read."""
    if candidate_id is None and read_id is None:
        raise ValueError("Either candidate_id or read_id must be provided.")
    clean_title = normalize_component_title(title)
    clean_type = normalize_component_type(component_type)
    clean_is_read = normalize_component_is_read(is_read)
    clean_completed_at = normalize_component_completed_at(completed_at)
    clean_rating = normalize_component_rating(rating)
    clean_note = normalize_component_note(note)

    if candidate_id is not None:
        existing = con.execute(
            "SELECT id FROM book_components WHERE id=? AND candidate_id=?",
            (int(component_id), int(candidate_id)),
        ).fetchone()
    else:
        assert read_id is not None
        existing = con.execute(
            "SELECT id FROM book_components WHERE id=? AND read_id=?",
            (int(component_id), int(read_id)),
        ).fetchone()
    if existing is None:
        return None

    con.execute(
        "UPDATE book_components "
        "SET title=?, component_type=?, is_read=?, completed_at=?, rating=?, note=?, "
        "updated_at=CURRENT_TIMESTAMP "
        "WHERE id=?",
        (
            clean_title,
            clean_type,
            1 if clean_is_read else 0,
            clean_completed_at,
            clean_rating,
            clean_note,
            int(component_id),
        ),
    )
    row = con.execute(
        "SELECT id, candidate_id, read_id, position, title, component_type, "
        "is_read, completed_at, rating, note, created_at, updated_at "
        "FROM book_components WHERE id=?",
        (int(component_id),),
    ).fetchone()
    assert row is not None
    return serialize_book_component(dict(row))


def reorder_book_components(
    con: sqlite3.Connection,
    ordered_ids: Sequence[int],
    *,
    candidate_id: int | None = None,
    read_id: int | None = None,
) -> list[dict[str, Any]]:
    """Reorder all components attached to a candidate or read."""
    if candidate_id is None and read_id is None:
        raise ValueError("Either candidate_id or read_id must be provided.")
    existing_components = list_book_components(
        con,
        candidate_id=candidate_id,
        read_id=read_id,
    )
    existing_ids = [item["id"] for item in existing_components]
    cleaned_ids: list[int] = []
    seen: set[int] = set()
    for raw_id in ordered_ids:
        if isinstance(raw_id, bool) or not isinstance(raw_id, int) or raw_id <= 0:
            raise ValueError("ordered_ids must contain positive integer component IDs.")
        if raw_id in seen:
            raise ValueError("ordered_ids must not contain duplicate component IDs.")
        seen.add(raw_id)
        cleaned_ids.append(raw_id)
    if set(cleaned_ids) != set(existing_ids):
        raise ValueError("ordered_ids must match all component IDs for this book.")

    for index, comp_id in enumerate(cleaned_ids, start=1):
        con.execute(
            "UPDATE book_components SET position=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (index, comp_id),
        )
    return list_book_components(con, candidate_id=candidate_id, read_id=read_id)


def delete_book_component(
    con: sqlite3.Connection,
    component_id: int,
    *,
    candidate_id: int | None = None,
    read_id: int | None = None,
) -> bool:
    """Delete a component scoped to a candidate or read and compact positions."""
    if candidate_id is None and read_id is None:
        raise ValueError("Either candidate_id or read_id must be provided.")
    if candidate_id is not None:
        cur = con.execute(
            "DELETE FROM book_components WHERE id=? AND candidate_id=?",
            (int(component_id), int(candidate_id)),
        )
    else:
        assert read_id is not None
        cur = con.execute(
            "DELETE FROM book_components WHERE id=? AND read_id=?",
            (int(component_id), int(read_id)),
        )
    deleted = int(cur.rowcount or 0) > 0
    if deleted:
        _compact_component_positions(con, candidate_id=candidate_id, read_id=read_id)
    return deleted
