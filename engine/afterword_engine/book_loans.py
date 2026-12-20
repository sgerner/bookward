"""Validation and SQLite persistence helpers for book lending and borrowing."""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Collection, Mapping
from datetime import UTC, date, datetime
from typing import Any

VALID_LOAN_DIRECTIONS: tuple[str, ...] = ("lent", "borrowed")
_VALID_LOAN_DIRECTION_SET = frozenset(VALID_LOAN_DIRECTIONS)
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

MAX_LOAN_COUNTERPARTY_LENGTH = 200
MAX_LOAN_NOTE_LENGTH = 500


class BookLoanTransferConflictError(ValueError):
    """Raised when both source and target books hold distinct active loans during link transfer."""

    def __init__(
        self,
        message: str,
        *,
        conflicts: list[dict[str, Any]] | None = None,
    ) -> None:
        super().__init__(message)
        self.conflicts = conflicts or []


def today_utc_iso_date() -> str:
    """Return today's UTC date formatted as YYYY-MM-DD."""
    return datetime.now(UTC).date().isoformat()


def normalize_loan_direction(value: Any) -> str:
    """Validate and normalize a loan direction ('lent' or 'borrowed')."""
    if not isinstance(value, str):
        raise ValueError("direction must be 'lent' or 'borrowed'.")
    cleaned = value.strip().lower()
    if cleaned not in _VALID_LOAN_DIRECTION_SET:
        raise ValueError("direction must be 'lent' or 'borrowed'.")
    return cleaned


def normalize_loan_counterparty(value: Any) -> str:
    """Validate and trim a required non-empty counterparty name."""
    if not isinstance(value, str):
        raise ValueError("counterparty must be a non-empty string.")
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("counterparty is required.")
    if len(cleaned) > MAX_LOAN_COUNTERPARTY_LENGTH:
        raise ValueError(
            f"counterparty must be {MAX_LOAN_COUNTERPARTY_LENGTH} characters or fewer."
        )
    return cleaned


def normalize_loan_date(
    value: Any,
    *,
    field_name: str = "date",
    required: bool = False,
) -> str | None:
    """Validate a strict ISO YYYY-MM-DD date string."""
    if value is None:
        if required:
            raise ValueError(f"{field_name} must be a valid YYYY-MM-DD date.")
        return None
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a valid YYYY-MM-DD date.")
    cleaned = value.strip()
    if not cleaned:
        if required:
            raise ValueError(f"{field_name} must be a valid YYYY-MM-DD date.")
        return None
    if not _ISO_DATE_RE.match(cleaned):
        raise ValueError(f"{field_name} must be formatted as YYYY-MM-DD.")
    try:
        date.fromisoformat(cleaned)
    except ValueError as exc:
        raise ValueError(f"{field_name} must be a valid calendar date.") from exc
    return cleaned


def normalize_loan_note(value: Any) -> str:
    """Normalize an optional loan note string."""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError("note must be a string.")
    cleaned = value.strip()
    if len(cleaned) > MAX_LOAN_NOTE_LENGTH:
        raise ValueError(
            f"note must be {MAX_LOAN_NOTE_LENGTH} characters or fewer."
        )
    return cleaned


def _book_loans_table_exists(con: sqlite3.Connection) -> bool:
    row = con.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='book_loans'"
    ).fetchone()
    return row is not None


def serialize_book_loan(row: Mapping[str, Any]) -> dict[str, Any]:
    """Serialize a book_loans row into a JSON-ready dictionary."""
    return {
        "id": int(row["id"]),
        "candidate_id": (
            int(row["candidate_id"]) if row["candidate_id"] is not None else None
        ),
        "read_id": int(row["read_id"]) if row["read_id"] is not None else None,
        "direction": str(row["direction"]),
        "counterparty": str(row["counterparty"]),
        "loaned_at": str(row["loaned_at"]),
        "due_at": str(row["due_at"]) if row["due_at"] else None,
        "returned_at": str(row["returned_at"]) if row["returned_at"] else None,
        "note": str(row["note"] or ""),
        "created_at": str(row["created_at"] or ""),
        "updated_at": str(row["updated_at"] or ""),
    }


def fetch_active_loans_by_candidate_ids(
    con: sqlite3.Connection,
    candidate_ids: Collection[int],
) -> dict[int, dict[str, Any]]:
    """Batch-load active loans (returned_at IS NULL) keyed by candidate_id."""
    if not _book_loans_table_exists(con):
        return {}
    unique_ids = sorted({int(cid) for cid in candidate_ids if int(cid) > 0})
    if not unique_ids:
        return {}
    result: dict[int, dict[str, Any]] = {}
    chunk_size = 500
    for start in range(0, len(unique_ids), chunk_size):
        chunk = unique_ids[start : start + chunk_size]
        placeholders = ",".join("?" for _ in chunk)
        rows = con.execute(
            "SELECT id, candidate_id, read_id, direction, counterparty, "
            "loaned_at, due_at, returned_at, note, created_at, updated_at "
            "FROM book_loans "
            f"WHERE returned_at IS NULL AND candidate_id IN ({placeholders})",
            chunk,
        ).fetchall()
        for row in rows:
            serialized = serialize_book_loan(dict(row))
            if serialized["candidate_id"] is not None:
                result[serialized["candidate_id"]] = serialized
    return result


def fetch_active_loans_by_read_ids(
    con: sqlite3.Connection,
    read_ids: Collection[int],
) -> dict[int, dict[str, Any]]:
    """Batch-load active loans (returned_at IS NULL) keyed by read_id."""
    if not _book_loans_table_exists(con):
        return {}
    unique_ids = sorted({int(rid) for rid in read_ids if int(rid) > 0})
    if not unique_ids:
        return {}
    result: dict[int, dict[str, Any]] = {}
    chunk_size = 500
    for start in range(0, len(unique_ids), chunk_size):
        chunk = unique_ids[start : start + chunk_size]
        placeholders = ",".join("?" for _ in chunk)
        rows = con.execute(
            "SELECT id, candidate_id, read_id, direction, counterparty, "
            "loaned_at, due_at, returned_at, note, created_at, updated_at "
            "FROM book_loans "
            f"WHERE returned_at IS NULL AND read_id IN ({placeholders})",
            chunk,
        ).fetchall()
        for row in rows:
            serialized = serialize_book_loan(dict(row))
            if serialized["read_id"] is not None:
                result[serialized["read_id"]] = serialized
    return result


def upsert_active_loan(
    con: sqlite3.Connection,
    *,
    candidate_id: int | None = None,
    read_id: int | None = None,
    direction: str,
    counterparty: str,
    loaned_at: str | None = None,
    due_at: str | None = None,
    note: str = "",
) -> dict[str, Any]:
    """Create or update the single active loan for a candidate or read."""
    if candidate_id is None and read_id is None:
        raise ValueError("Either candidate_id or read_id must be provided.")
    clean_direction = normalize_loan_direction(direction)
    clean_counterparty = normalize_loan_counterparty(counterparty)
    clean_loaned_at = (
        normalize_loan_date(loaned_at, field_name="loaned_at", required=True)
        if loaned_at is not None and str(loaned_at).strip() != ""
        else today_utc_iso_date()
    )
    clean_due_at = normalize_loan_date(due_at, field_name="due_at", required=False)
    clean_note = normalize_loan_note(note)

    existing = None
    if candidate_id is not None:
        existing = con.execute(
            "SELECT id FROM book_loans "
            "WHERE candidate_id=? AND returned_at IS NULL",
            (int(candidate_id),),
        ).fetchone()
    if existing is None and read_id is not None:
        existing = con.execute(
            "SELECT id FROM book_loans "
            "WHERE read_id=? AND returned_at IS NULL",
            (int(read_id),),
        ).fetchone()

    if existing is not None:
        loan_id = int(existing["id"])
        con.execute(
            "UPDATE book_loans "
            "SET direction=?, counterparty=?, loaned_at=?, due_at=?, note=?, "
            "updated_at=CURRENT_TIMESTAMP "
            "WHERE id=?",
            (
                clean_direction,
                clean_counterparty,
                clean_loaned_at,
                clean_due_at,
                clean_note,
                loan_id,
            ),
        )
    else:
        cursor = con.execute(
            "INSERT INTO book_loans "
            "(candidate_id, read_id, direction, counterparty, loaned_at, due_at, note) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                int(candidate_id) if candidate_id is not None else None,
                int(read_id) if read_id is not None else None,
                clean_direction,
                clean_counterparty,
                clean_loaned_at,
                clean_due_at,
                clean_note,
            ),
        )
        assert cursor.lastrowid is not None
        loan_id = int(cursor.lastrowid)

    row = con.execute(
        "SELECT id, candidate_id, read_id, direction, counterparty, "
        "loaned_at, due_at, returned_at, note, created_at, updated_at "
        "FROM book_loans WHERE id=?",
        (loan_id,),
    ).fetchone()
    assert row is not None
    return serialize_book_loan(dict(row))


def mark_active_loan_returned(
    con: sqlite3.Connection,
    *,
    candidate_id: int | None = None,
    read_id: int | None = None,
    returned_at: str | None = None,
) -> dict[str, Any] | None:
    """Mark the active loan for a candidate or read as returned."""
    if candidate_id is None and read_id is None:
        raise ValueError("Either candidate_id or read_id must be provided.")
    clean_returned_at = (
        normalize_loan_date(returned_at, field_name="returned_at", required=True)
        if returned_at is not None and str(returned_at).strip() != ""
        else today_utc_iso_date()
    )
    if candidate_id is not None:
        existing = con.execute(
            "SELECT id FROM book_loans "
            "WHERE candidate_id=? AND returned_at IS NULL",
            (int(candidate_id),),
        ).fetchone()
    else:
        assert read_id is not None
        existing = con.execute(
            "SELECT id FROM book_loans "
            "WHERE read_id=? AND returned_at IS NULL",
            (int(read_id),),
        ).fetchone()
    if existing is None:
        return None
    loan_id = int(existing["id"])
    con.execute(
        "UPDATE book_loans "
        "SET returned_at=?, updated_at=CURRENT_TIMESTAMP "
        "WHERE id=?",
        (clean_returned_at, loan_id),
    )
    row = con.execute(
        "SELECT id, candidate_id, read_id, direction, counterparty, "
        "loaned_at, due_at, returned_at, note, created_at, updated_at "
        "FROM book_loans WHERE id=?",
        (loan_id,),
    ).fetchone()
    return serialize_book_loan(dict(row)) if row is not None else None


def promote_candidate_active_loan_to_read(
    con: sqlite3.Connection,
    *,
    candidate_id: int,
    read_id: int,
) -> dict[str, Any] | None:
    """Attach read_id to a candidate's active loan when promoted to reads."""
    if not _book_loans_table_exists(con):
        return None
    candidate_loan = con.execute(
        "SELECT id, read_id FROM book_loans "
        "WHERE candidate_id=? AND returned_at IS NULL",
        (int(candidate_id),),
    ).fetchone()
    if candidate_loan is None:
        return None
    loan_id = int(candidate_loan["id"])
    existing_read_loan = con.execute(
        "SELECT id FROM book_loans "
        "WHERE read_id=? AND returned_at IS NULL AND id!=?",
        (int(read_id), loan_id),
    ).fetchone()
    if existing_read_loan is not None:
        # Preserve the existing active loan already recorded on the read row.
        row = con.execute(
            "SELECT id, candidate_id, read_id, direction, counterparty, "
            "loaned_at, due_at, returned_at, note, created_at, updated_at "
            "FROM book_loans WHERE id=?",
            (int(existing_read_loan["id"]),),
        ).fetchone()
        return serialize_book_loan(dict(row)) if row is not None else None

    con.execute(
        "UPDATE book_loans "
        "SET read_id=?, updated_at=CURRENT_TIMESTAMP "
        "WHERE id=?",
        (int(read_id), loan_id),
    )
    row = con.execute(
        "SELECT id, candidate_id, read_id, direction, counterparty, "
        "loaned_at, due_at, returned_at, note, created_at, updated_at "
        "FROM book_loans WHERE id=?",
        (loan_id,),
    ).fetchone()
    return serialize_book_loan(dict(row)) if row is not None else None
