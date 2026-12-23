"""Validation and SQLite persistence helpers for book lending and borrowing."""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Collection, Mapping
from datetime import UTC, date, datetime
from typing import Any

VALID_LOAN_DIRECTIONS: tuple[str, ...] = ("lent", "borrowed", "hold")
_VALID_LOAN_DIRECTION_SET = frozenset(VALID_LOAN_DIRECTIONS)
VALID_HOLD_STATUSES: tuple[str, ...] = ("waiting", "ready", "suspended")
_VALID_HOLD_STATUS_SET = frozenset(VALID_HOLD_STATUSES)
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

MAX_LOAN_COUNTERPARTY_LENGTH = 200
MAX_LOAN_NOTE_LENGTH = 500
MAX_HOLD_NUMBER = 1_000_000

_BOOK_LOAN_SELECT_COLUMNS = (
    "id, candidate_id, read_id, direction, counterparty, "
    "loaned_at, due_at, returned_at, note, "
    "hold_status, queue_position, estimated_wait_days, pickup_expires_at, "
    "created_at, updated_at"
)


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
    """Validate and normalize a loan direction ('lent', 'borrowed', or 'hold')."""
    if not isinstance(value, str):
        raise ValueError("direction must be 'lent', 'borrowed', or 'hold'.")
    cleaned = value.strip().lower()
    if cleaned not in _VALID_LOAN_DIRECTION_SET:
        raise ValueError("direction must be 'lent', 'borrowed', or 'hold'.")
    return cleaned


def normalize_hold_status(
    value: Any,
    *,
    required: bool = False,
) -> str | None:
    """Validate and normalize a library hold status ('waiting', 'ready', or 'suspended')."""
    if value is None:
        if required:
            return "waiting"
        return None
    if not isinstance(value, str):
        raise ValueError("hold_status must be 'waiting', 'ready', or 'suspended'.")
    cleaned = value.strip().lower()
    if not cleaned:
        if required:
            return "waiting"
        return None
    if cleaned not in _VALID_HOLD_STATUS_SET:
        raise ValueError("hold_status must be 'waiting', 'ready', or 'suspended'.")
    return cleaned


def normalize_queue_position(value: Any) -> int | None:
    """Validate an optional positive integer queue position."""
    if value is None:
        return None
    if isinstance(value, str):
        cleaned = value.strip()
        if not cleaned:
            return None
        if not cleaned.isdigit():
            raise ValueError("queue_position must be a positive whole number.")
        parsed = int(cleaned)
    elif isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("queue_position must be a positive whole number.")
    else:
        parsed = value
    if parsed < 1:
        raise ValueError("queue_position must be a positive whole number.")
    if parsed > MAX_HOLD_NUMBER:
        raise ValueError(f"queue_position must be {MAX_HOLD_NUMBER} or less.")
    return parsed


def normalize_estimated_wait_days(value: Any) -> int | None:
    """Validate an optional non-negative integer estimated wait in days."""
    if value is None:
        return None
    if isinstance(value, str):
        cleaned = value.strip()
        if not cleaned:
            return None
        if not cleaned.isdigit():
            raise ValueError("estimated_wait_days must be a non-negative whole number.")
        parsed = int(cleaned)
    elif isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("estimated_wait_days must be a non-negative whole number.")
    else:
        parsed = value
    if parsed < 0:
        raise ValueError("estimated_wait_days must be a non-negative whole number.")
    if parsed > MAX_HOLD_NUMBER:
        raise ValueError(f"estimated_wait_days must be {MAX_HOLD_NUMBER} or less.")
    return parsed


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
        "hold_status": str(row["hold_status"]) if row.get("hold_status") else None,
        "queue_position": (
            int(row["queue_position"])
            if row.get("queue_position") is not None
            else None
        ),
        "estimated_wait_days": (
            int(row["estimated_wait_days"])
            if row.get("estimated_wait_days") is not None
            else None
        ),
        "pickup_expires_at": (
            str(row["pickup_expires_at"]) if row.get("pickup_expires_at") else None
        ),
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
            f"SELECT {_BOOK_LOAN_SELECT_COLUMNS} "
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
            f"SELECT {_BOOK_LOAN_SELECT_COLUMNS} "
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
    hold_status: str | None = None,
    queue_position: int | None = None,
    estimated_wait_days: int | None = None,
    pickup_expires_at: str | None = None,
) -> dict[str, Any]:
    """Create or update the single active loan or library hold for a candidate or read."""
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
    clean_hold_status = normalize_hold_status(
        hold_status, required=(clean_direction == "hold")
    )
    clean_queue_position = normalize_queue_position(queue_position)
    clean_estimated_wait_days = normalize_estimated_wait_days(estimated_wait_days)
    clean_pickup_expires_at = normalize_loan_date(
        pickup_expires_at, field_name="pickup_expires_at", required=False
    )

    if clean_direction == "hold":
        clean_due_at = None
    else:
        clean_hold_status = None
        clean_queue_position = None
        clean_estimated_wait_days = None
        clean_pickup_expires_at = None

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
            "hold_status=?, queue_position=?, estimated_wait_days=?, pickup_expires_at=?, "
            "updated_at=CURRENT_TIMESTAMP "
            "WHERE id=?",
            (
                clean_direction,
                clean_counterparty,
                clean_loaned_at,
                clean_due_at,
                clean_note,
                clean_hold_status,
                clean_queue_position,
                clean_estimated_wait_days,
                clean_pickup_expires_at,
                loan_id,
            ),
        )
    else:
        cursor = con.execute(
            "INSERT INTO book_loans "
            "(candidate_id, read_id, direction, counterparty, loaned_at, due_at, note, "
            "hold_status, queue_position, estimated_wait_days, pickup_expires_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                int(candidate_id) if candidate_id is not None else None,
                int(read_id) if read_id is not None else None,
                clean_direction,
                clean_counterparty,
                clean_loaned_at,
                clean_due_at,
                clean_note,
                clean_hold_status,
                clean_queue_position,
                clean_estimated_wait_days,
                clean_pickup_expires_at,
            ),
        )
        assert cursor.lastrowid is not None
        loan_id = int(cursor.lastrowid)

    row = con.execute(
        f"SELECT {_BOOK_LOAN_SELECT_COLUMNS} FROM book_loans WHERE id=?",
        (loan_id,),
    ).fetchone()
    assert row is not None
    return serialize_book_loan(dict(row))


def checkout_active_hold(
    con: sqlite3.Connection,
    *,
    candidate_id: int | None = None,
    read_id: int | None = None,
    loaned_at: str | None = None,
    due_at: str | None = None,
    note: str | None = None,
) -> dict[str, Any] | None:
    """Convert an active library hold into an active borrowed loan."""
    if candidate_id is None and read_id is None:
        raise ValueError("Either candidate_id or read_id must be provided.")
    clean_loaned_at = (
        normalize_loan_date(loaned_at, field_name="loaned_at", required=True)
        if loaned_at is not None and str(loaned_at).strip() != ""
        else today_utc_iso_date()
    )
    clean_due_at = normalize_loan_date(due_at, field_name="due_at", required=False)
    clean_note = normalize_loan_note(note) if note is not None else None

    if candidate_id is not None:
        existing = con.execute(
            "SELECT id, note FROM book_loans "
            "WHERE candidate_id=? AND returned_at IS NULL AND direction='hold'",
            (int(candidate_id),),
        ).fetchone()
    else:
        assert read_id is not None
        existing = con.execute(
            "SELECT id, note FROM book_loans "
            "WHERE read_id=? AND returned_at IS NULL AND direction='hold'",
            (int(read_id),),
        ).fetchone()
    if existing is None:
        return None
    loan_id = int(existing["id"])
    final_note = clean_note if clean_note is not None else str(existing["note"] or "")
    con.execute(
        "UPDATE book_loans "
        "SET direction='borrowed', loaned_at=?, due_at=?, note=?, "
        "hold_status=NULL, queue_position=NULL, estimated_wait_days=NULL, "
        "pickup_expires_at=NULL, updated_at=CURRENT_TIMESTAMP "
        "WHERE id=?",
        (clean_loaned_at, clean_due_at, final_note, loan_id),
    )
    row = con.execute(
        f"SELECT {_BOOK_LOAN_SELECT_COLUMNS} FROM book_loans WHERE id=?",
        (loan_id,),
    ).fetchone()
    return serialize_book_loan(dict(row)) if row is not None else None


def mark_active_loan_returned(
    con: sqlite3.Connection,
    *,
    candidate_id: int | None = None,
    read_id: int | None = None,
    returned_at: str | None = None,
) -> dict[str, Any] | None:
    """Mark the active loan or hold for a candidate or read as returned/canceled."""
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
        f"SELECT {_BOOK_LOAN_SELECT_COLUMNS} FROM book_loans WHERE id=?",
        (loan_id,),
    ).fetchone()
    return serialize_book_loan(dict(row)) if row is not None else None


def promote_candidate_active_loan_to_read(
    con: sqlite3.Connection,
    *,
    candidate_id: int,
    read_id: int,
) -> dict[str, Any] | None:
    """Attach read_id to a candidate's active loan or hold when promoted to reads."""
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
            f"SELECT {_BOOK_LOAN_SELECT_COLUMNS} FROM book_loans WHERE id=?",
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
        f"SELECT {_BOOK_LOAN_SELECT_COLUMNS} FROM book_loans WHERE id=?",
        (loan_id,),
    ).fetchone()
    return serialize_book_loan(dict(row)) if row is not None else None
