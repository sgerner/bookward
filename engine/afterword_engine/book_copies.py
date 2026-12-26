"""Validation, serialization, primary-copy synchronization, and CRUD helpers for book_copies."""

from __future__ import annotations

import sqlite3
from collections.abc import Collection, Mapping
from typing import Any

from .book_format import VALID_BOOK_FORMATS, normalize_book_format
from .call_numbers import (
    normalize_call_number,
    normalize_ddc,
    normalize_lcc,
    validate_call_number_input as validate_call_number_payload,
    validate_ddc_input as validate_ddc_payload,
    validate_lcc_input as validate_lcc_payload,
)
from .shelf_acquisition import (
    normalize_acquired_at,
    normalize_acquisition_source,
    normalize_copy_condition,
    normalize_inventory_status,
    normalize_last_verified_at,
    normalize_purchase_price,
    normalize_shelf_location,
    validate_acquired_at_input as validate_acquired_at_payload,
    validate_acquisition_source_input as validate_acquisition_source_payload,
    validate_copy_condition_input as validate_copy_condition_payload,
    validate_inventory_status_input as validate_inventory_status_payload,
    validate_last_verified_at_input as validate_last_verified_at_payload,
    validate_purchase_price_input as validate_purchase_price_payload,
    validate_shelf_location_input as validate_shelf_location_payload,
)

MAX_COPY_ISBN_LENGTH = 32
MAX_COPY_NOTE_LENGTH = 500
MAX_COPIES_PER_BOOK = 50

COPY_SCALAR_FIELDS: tuple[str, ...] = (
    "book_format",
    "isbn",
    "shelf_location",
    "acquisition_source",
    "acquired_at",
    "purchase_price",
    "copy_condition",
    "inventory_status",
    "last_verified_at",
)


def _clean_single_line(raw: str) -> str:
    return " ".join(raw.replace("\r\n", " ").replace("\r", " ").replace("\n", " ").split())


def normalize_copy_isbn(value: Any) -> str | None:
    """Normalize a stored or imported copy ISBN into a trimmed single-line string or None."""
    if value is None or isinstance(value, bool):
        return None
    cleaned = _clean_single_line(str(value))
    if not cleaned:
        return None
    return cleaned[:MAX_COPY_ISBN_LENGTH]


def validate_copy_isbn_payload(value: Any) -> str | None:
    """Validate an API payload isbn field for a copy."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("isbn must be a string or null.")
    cleaned = _clean_single_line(value)
    if not cleaned:
        return None
    if len(cleaned) > MAX_COPY_ISBN_LENGTH:
        raise ValueError(f"isbn must be {MAX_COPY_ISBN_LENGTH} characters or fewer.")
    return cleaned


def normalize_copy_note(value: Any) -> str:
    """Normalize a stored or imported copy note into a trimmed string."""
    if value is None or isinstance(value, bool):
        return ""
    cleaned = str(value).strip()
    if not cleaned:
        return ""
    return cleaned[:MAX_COPY_NOTE_LENGTH]


def validate_copy_note_payload(value: Any) -> str:
    """Validate an API payload note field for a copy."""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError("note must be a string or null.")
    cleaned = value.strip()
    if len(cleaned) > MAX_COPY_NOTE_LENGTH:
        raise ValueError(f"note must be {MAX_COPY_NOTE_LENGTH} characters or fewer.")
    return cleaned


def validate_copy_book_format_payload(value: Any) -> str | None:
    """Validate an API payload book_format field for a copy."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(
            f"book_format must be one of: {', '.join(VALID_BOOK_FORMATS)}, or null."
        )
    cleaned = value.strip().lower()
    if not cleaned:
        return None
    if cleaned not in VALID_BOOK_FORMATS:
        raise ValueError(
            f"book_format must be one of: {', '.join(VALID_BOOK_FORMATS)}, or null."
        )
    return cleaned


def book_copies_table_exists(con: sqlite3.Connection) -> bool:
    """Return True if the book_copies table exists on this connection."""
    row = con.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='book_copies'"
    ).fetchone()
    return row is not None


def serialize_book_copy(row: Mapping[str, Any]) -> dict[str, Any]:
    """Serialize a book_copies row into a JSON-ready dictionary."""
    return {
        "id": int(row["id"]),
        "candidate_id": (
            int(row["candidate_id"]) if row["candidate_id"] is not None else None
        ),
        "read_id": int(row["read_id"]) if row["read_id"] is not None else None,
        "is_primary": bool(row["is_primary"]),
        "book_format": normalize_book_format(row["book_format"]),
        "isbn": normalize_copy_isbn(row["isbn"]),
        "shelf_location": normalize_shelf_location(row["shelf_location"]),
        "ddc": normalize_ddc(row.get("ddc")),
        "lcc": normalize_lcc(row.get("lcc")),
        "call_number": normalize_call_number(row.get("call_number")),
        "acquisition_source": normalize_acquisition_source(row["acquisition_source"]),
        "acquired_at": normalize_acquired_at(row["acquired_at"]),
        "purchase_price": normalize_purchase_price(row["purchase_price"]),
        "copy_condition": normalize_copy_condition(row["copy_condition"]),
        "inventory_status": normalize_inventory_status(row["inventory_status"]),
        "last_verified_at": normalize_last_verified_at(row["last_verified_at"]),
        "note": normalize_copy_note(row["note"]),
        "created_at": str(row["created_at"] or ""),
        "updated_at": str(row["updated_at"] or ""),
    }


def copy_dedupe_key(
    copy: Mapping[str, Any],
) -> tuple[
    str | None,
    str | None,
    str | None,
    str | None,
    str | None,
    str | None,
    str | None,
    str | None,
    str | None,
    str | None,
    str | None,
    str | None,
    str,
]:
    """Return a canonical case-insensitive deduplication key for a copy's metadata."""

    def _norm_ci(val: str | None) -> str | None:
        return val.casefold() if val is not None else None

    return (
        normalize_book_format(copy.get("book_format")),
        _norm_ci(normalize_copy_isbn(copy.get("isbn"))),
        _norm_ci(normalize_shelf_location(copy.get("shelf_location"))),
        _norm_ci(normalize_ddc(copy.get("ddc"))),
        _norm_ci(normalize_lcc(copy.get("lcc"))),
        _norm_ci(normalize_call_number(copy.get("call_number"))),
        _norm_ci(normalize_acquisition_source(copy.get("acquisition_source"))),
        normalize_acquired_at(copy.get("acquired_at")),
        _norm_ci(normalize_purchase_price(copy.get("purchase_price"))),
        normalize_copy_condition(copy.get("copy_condition")),
        normalize_inventory_status(copy.get("inventory_status")),
        normalize_last_verified_at(copy.get("last_verified_at")),
        normalize_copy_note(copy.get("note")).casefold(),
    )


def has_any_copy_metadata(row: Mapping[str, Any]) -> bool:
    """Return True if a row or copy dict has any non-empty copy-level metadata."""
    return any(
        (
            normalize_book_format(row.get("book_format")) is not None,
            normalize_copy_isbn(row.get("isbn")) is not None,
            normalize_shelf_location(row.get("shelf_location")) is not None,
            normalize_ddc(row.get("ddc")) is not None,
            normalize_lcc(row.get("lcc")) is not None,
            normalize_call_number(row.get("call_number")) is not None,
            normalize_acquisition_source(row.get("acquisition_source")) is not None,
            normalize_acquired_at(row.get("acquired_at")) is not None,
            normalize_purchase_price(row.get("purchase_price")) is not None,
            normalize_copy_condition(row.get("copy_condition")) is not None,
            normalize_inventory_status(row.get("inventory_status")) is not None,
            normalize_last_verified_at(row.get("last_verified_at")) is not None,
            bool(normalize_copy_note(row.get("note"))),
        )
    )


def _resolve_target(
    *, read_id: int | None = None, candidate_id: int | None = None
) -> tuple[str, int, str]:
    if (read_id is None) == (candidate_id is None):
        raise ValueError("Specify exactly one of read_id or candidate_id.")
    if read_id is not None:
        return "read_id", int(read_id), "reads"
    return "candidate_id", int(candidate_id or 0), "candidates"


def fetch_copies_by_read_ids(
    con: sqlite3.Connection, read_ids: Collection[int]
) -> dict[int, list[dict[str, Any]]]:
    """Batch-fetch serialized book_copies grouped by read_id."""
    if not read_ids or not book_copies_table_exists(con):
        return {}
    clean_ids = sorted({int(rid) for rid in read_ids if int(rid) > 0})
    if not clean_ids:
        return {}
    placeholders = ",".join("?" for _ in clean_ids)
    rows = con.execute(
        f"""
        SELECT *
        FROM book_copies
        WHERE read_id IN ({placeholders})
        ORDER BY is_primary DESC, id ASC
        """,
        clean_ids,
    ).fetchall()
    grouped: dict[int, list[dict[str, Any]]] = {rid: [] for rid in clean_ids}
    for row in rows:
        serialized = serialize_book_copy(dict(row))
        rid = serialized["read_id"]
        if rid is not None:
            grouped.setdefault(rid, []).append(serialized)
    return grouped


def fetch_copies_by_candidate_ids(
    con: sqlite3.Connection, candidate_ids: Collection[int]
) -> dict[int, list[dict[str, Any]]]:
    """Batch-fetch serialized book_copies grouped by candidate_id."""
    if not candidate_ids or not book_copies_table_exists(con):
        return {}
    clean_ids = sorted({int(cid) for cid in candidate_ids if int(cid) > 0})
    if not clean_ids:
        return {}
    placeholders = ",".join("?" for _ in clean_ids)
    rows = con.execute(
        f"""
        SELECT *
        FROM book_copies
        WHERE candidate_id IN ({placeholders})
        ORDER BY is_primary DESC, id ASC
        """,
        clean_ids,
    ).fetchall()
    grouped: dict[int, list[dict[str, Any]]] = {cid: [] for cid in clean_ids}
    for row in rows:
        serialized = serialize_book_copy(dict(row))
        cid = serialized["candidate_id"]
        if cid is not None:
            grouped.setdefault(cid, []).append(serialized)
    return grouped


def list_book_copies(
    con: sqlite3.Connection,
    *,
    read_id: int | None = None,
    candidate_id: int | None = None,
) -> list[dict[str, Any]]:
    """Return ordered book_copies for a single read or candidate."""
    if read_id is not None:
        return fetch_copies_by_read_ids(con, [int(read_id)]).get(int(read_id), [])
    if candidate_id is not None:
        return fetch_copies_by_candidate_ids(con, [int(candidate_id)]).get(
            int(candidate_id), []
        )
    raise ValueError("Specify exactly one of read_id or candidate_id.")


def _fetch_parent_row(
    con: sqlite3.Connection, *, read_id: int | None = None, candidate_id: int | None = None
) -> dict[str, Any] | None:
    if read_id is not None:
        row = con.execute("SELECT * FROM reads WHERE id=?", (int(read_id),)).fetchone()
        return dict(row) if row is not None else None
    row = con.execute(
        "SELECT * FROM candidates WHERE id=?", (int(candidate_id or 0),)
    ).fetchone()
    return dict(row) if row is not None else None


def ensure_primary_copy_materialized(
    con: sqlite3.Connection,
    *,
    read_id: int | None = None,
    candidate_id: int | None = None,
    force: bool = False,
) -> dict[str, Any] | None:
    """Lazily materialize a primary book_copies row from parent scalar columns if none exists.

    When ``force=False``, only materializes when the parent row has ``owned=1`` or any copy metadata.
    Returns the primary copy row if one exists or was materialized, else None.
    """
    if not book_copies_table_exists(con):
        return None
    col, target_id, _ = _resolve_target(read_id=read_id, candidate_id=candidate_id)
    existing = con.execute(
        f"""
        SELECT *
        FROM book_copies
        WHERE {col}=?
        ORDER BY is_primary DESC, id ASC
        LIMIT 1
        """,
        (target_id,),
    ).fetchone()
    if existing is not None:
        if not existing["is_primary"]:
            con.execute(
                "UPDATE book_copies SET is_primary=1, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                (int(existing["id"]),),
            )
            refreshed = con.execute(
                "SELECT * FROM book_copies WHERE id=?", (int(existing["id"]),)
            ).fetchone()
            return serialize_book_copy(dict(refreshed)) if refreshed is not None else None
        return serialize_book_copy(dict(existing))

    parent = _fetch_parent_row(con, read_id=read_id, candidate_id=candidate_id)
    if parent is None:
        return None
    if not force and not bool(parent.get("owned")) and not has_any_copy_metadata(parent):
        return None

    cur = con.execute(
        """
        INSERT INTO book_copies (
            candidate_id, read_id, is_primary, book_format, isbn,
            shelf_location, acquisition_source, acquired_at, purchase_price,
            copy_condition, inventory_status, last_verified_at, note
        )
        VALUES (?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, '')
        """,
        (
            int(candidate_id) if candidate_id is not None else None,
            int(read_id) if read_id is not None else None,
            normalize_book_format(parent.get("book_format")),
            normalize_copy_isbn(parent.get("isbn")) if read_id is not None else None,
            normalize_shelf_location(parent.get("shelf_location")),
            normalize_acquisition_source(parent.get("acquisition_source")),
            normalize_acquired_at(parent.get("acquired_at")),
            normalize_purchase_price(parent.get("purchase_price")),
            normalize_copy_condition(parent.get("copy_condition")),
            normalize_inventory_status(parent.get("inventory_status")),
            normalize_last_verified_at(parent.get("last_verified_at")),
        ),
    )
    created = con.execute(
        "SELECT * FROM book_copies WHERE id=?", (int(cur.lastrowid or 0),)
    ).fetchone()
    return serialize_book_copy(dict(created)) if created is not None else None


def sync_parent_from_primary_copy(
    con: sqlite3.Connection,
    *,
    read_id: int | None = None,
    candidate_id: int | None = None,
) -> dict[str, Any] | None:
    """Sync parent reads/candidates scalar copy columns from the primary book_copies row.

    If copies exist but none is marked primary, promotes the oldest copy first.
    If no copies remain, clears copy-specific scalar fields on the parent row.
    """
    if not book_copies_table_exists(con):
        return None
    col, target_id, _ = _resolve_target(read_id=read_id, candidate_id=candidate_id)
    primary = con.execute(
        f"""
        SELECT * FROM book_copies
        WHERE {col}=?
        ORDER BY is_primary DESC, id ASC
        LIMIT 1
        """,
        (target_id,),
    ).fetchone()

    if primary is not None:
        if not primary["is_primary"]:
            con.execute(
                "UPDATE book_copies SET is_primary=1, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                (int(primary["id"]),),
            )
            primary = con.execute(
                "SELECT * FROM book_copies WHERE id=?", (int(primary["id"]),)
            ).fetchone()
        primary_dict = serialize_book_copy(dict(primary))
        if read_id is not None:
            # Preserve the parent read's canonical ISBN when the primary copy
            # has no ISBN so the source-identity trigger does not clear
            # openlibrary_work_id, read_metadata, and provenance.
            con.execute(
                """
                UPDATE reads
                SET owned=1,
                    book_format=?,
                    isbn=COALESCE(?, isbn),
                    shelf_location=?,
                    acquisition_source=?,
                    acquired_at=?,
                    purchase_price=?,
                    copy_condition=?,
                    inventory_status=?,
                    last_verified_at=?
                WHERE id=?
                """,
                (
                    primary_dict["book_format"],
                    primary_dict["isbn"],
                    primary_dict["shelf_location"],
                    primary_dict["acquisition_source"],
                    primary_dict["acquired_at"],
                    primary_dict["purchase_price"],
                    primary_dict["copy_condition"],
                    primary_dict["inventory_status"],
                    primary_dict["last_verified_at"],
                    int(read_id),
                ),
            )
        else:
            con.execute(
                """
                UPDATE candidates
                SET owned=1,
                    book_format=?,
                    shelf_location=?,
                    acquisition_source=?,
                    acquired_at=?,
                    purchase_price=?,
                    copy_condition=?,
                    inventory_status=?,
                    last_verified_at=?,
                    updated_at=CURRENT_TIMESTAMP
                WHERE id=?
                """,
                (
                    primary_dict["book_format"],
                    primary_dict["shelf_location"],
                    primary_dict["acquisition_source"],
                    primary_dict["acquired_at"],
                    primary_dict["purchase_price"],
                    primary_dict["copy_condition"],
                    primary_dict["inventory_status"],
                    primary_dict["last_verified_at"],
                    int(candidate_id or 0),
                ),
            )
        return primary_dict

    # No copies remain: clear scalar copy fields so parent stays synchronized.
    if read_id is not None:
        con.execute(
            """
            UPDATE reads
            SET book_format=NULL,
                shelf_location=NULL,
                acquisition_source=NULL,
                acquired_at=NULL,
                purchase_price=NULL,
                copy_condition=NULL,
                inventory_status=NULL,
                last_verified_at=NULL
            WHERE id=?
            """,
            (int(read_id),),
        )
    else:
        con.execute(
            """
            UPDATE candidates
            SET book_format=NULL,
                shelf_location=NULL,
                acquisition_source=NULL,
                acquired_at=NULL,
                purchase_price=NULL,
                copy_condition=NULL,
                inventory_status=NULL,
                last_verified_at=NULL,
                updated_at=CURRENT_TIMESTAMP
            WHERE id=?
            """,
            (int(candidate_id or 0),),
        )
    return None


def sync_primary_copy_from_parent(
    con: sqlite3.Connection,
    *,
    read_id: int | None = None,
    candidate_id: int | None = None,
) -> dict[str, Any] | None:
    """Propagate scalar copy column updates from parent reads/candidates to an existing primary copy.

    Respects lazy materialization: if no book_copies rows exist yet for this parent,
    this function is a no-op and returns None.
    """
    if not book_copies_table_exists(con):
        return None
    col, target_id, _ = _resolve_target(read_id=read_id, candidate_id=candidate_id)
    primary = con.execute(
        f"""
        SELECT id, isbn FROM book_copies
        WHERE {col}=? AND is_primary=1
        LIMIT 1
        """,
        (target_id,),
    ).fetchone()
    if primary is None:
        return None

    parent = _fetch_parent_row(con, read_id=read_id, candidate_id=candidate_id)
    if parent is None:
        return None

    next_isbn = (
        normalize_copy_isbn(parent.get("isbn"))
        if read_id is not None
        else normalize_copy_isbn(primary["isbn"])
    )
    con.execute(
        """
        UPDATE book_copies
        SET book_format=?,
            isbn=?,
            shelf_location=?,
            acquisition_source=?,
            acquired_at=?,
            purchase_price=?,
            copy_condition=?,
            inventory_status=?,
            last_verified_at=?,
            updated_at=CURRENT_TIMESTAMP
        WHERE id=?
        """,
        (
            normalize_book_format(parent.get("book_format")),
            next_isbn,
            normalize_shelf_location(parent.get("shelf_location")),
            normalize_acquisition_source(parent.get("acquisition_source")),
            normalize_acquired_at(parent.get("acquired_at")),
            normalize_purchase_price(parent.get("purchase_price")),
            normalize_copy_condition(parent.get("copy_condition")),
            normalize_inventory_status(parent.get("inventory_status")),
            normalize_last_verified_at(parent.get("last_verified_at")),
            int(primary["id"]),
        ),
    )
    updated = con.execute(
        "SELECT * FROM book_copies WHERE id=?", (int(primary["id"]),)
    ).fetchone()
    return serialize_book_copy(dict(updated)) if updated is not None else None


def create_book_copy(
    con: sqlite3.Connection,
    *,
    read_id: int | None = None,
    candidate_id: int | None = None,
    book_format: Any = None,
    isbn: Any = None,
    shelf_location: Any = None,
    ddc: Any = None,
    lcc: Any = None,
    call_number: Any = None,
    acquisition_source: Any = None,
    acquired_at: Any = None,
    purchase_price: Any = None,
    copy_condition: Any = None,
    inventory_status: Any = None,
    last_verified_at: Any = None,
    note: Any = "",
    is_primary: bool | None = None,
    materialize_existing_primary: bool = True,
) -> dict[str, Any]:
    """Create a new book_copies row, lazily materializing the existing primary copy if needed."""
    col, target_id, _ = _resolve_target(read_id=read_id, candidate_id=candidate_id)

    clean_format = validate_copy_book_format_payload(book_format)
    clean_isbn = validate_copy_isbn_payload(isbn)
    clean_shelf = validate_shelf_location_payload(shelf_location)
    clean_ddc = validate_ddc_payload(ddc)
    clean_lcc = validate_lcc_payload(lcc)
    clean_call_number = validate_call_number_payload(call_number)
    clean_source = validate_acquisition_source_payload(acquisition_source)
    clean_acquired = validate_acquired_at_payload(acquired_at)
    clean_price = validate_purchase_price_payload(purchase_price)
    clean_condition = validate_copy_condition_payload(copy_condition)
    clean_inventory = validate_inventory_status_payload(inventory_status)
    clean_verified = validate_last_verified_at_payload(last_verified_at)
    clean_note = validate_copy_note_payload(note)

    # Lazily materialize an existing single-copy parent before adding another copy
    # so existing scalar metadata is preserved as the first copy.
    existing_count = int(
        con.execute(
            f"SELECT COUNT(*) FROM book_copies WHERE {col}=?", (target_id,)
        ).fetchone()[0]
    )
    if existing_count == 0 and materialize_existing_primary:
        materialized = ensure_primary_copy_materialized(
            con, read_id=read_id, candidate_id=candidate_id, force=False
        )
        if materialized is not None:
            existing_count = 1

    if existing_count >= MAX_COPIES_PER_BOOK:
        raise ValueError(
            f"A book can have at most {MAX_COPIES_PER_BOOK} copies."
        )

    make_primary = True if existing_count == 0 else bool(is_primary)
    if make_primary and existing_count > 0:
        con.execute(
            f"UPDATE book_copies SET is_primary=0, updated_at=CURRENT_TIMESTAMP WHERE {col}=? AND is_primary=1",
            (target_id,),
        )

    cur = con.execute(
        """
        INSERT INTO book_copies (
            candidate_id, read_id, is_primary, book_format, isbn,
            shelf_location, ddc, lcc, call_number,
            acquisition_source, acquired_at, purchase_price,
            copy_condition, inventory_status, last_verified_at, note
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            int(candidate_id) if candidate_id is not None else None,
            int(read_id) if read_id is not None else None,
            1 if make_primary else 0,
            clean_format,
            clean_isbn,
            clean_shelf,
            clean_ddc,
            clean_lcc,
            clean_call_number,
            clean_source,
            clean_acquired,
            clean_price,
            clean_condition,
            clean_inventory,
            clean_verified,
            clean_note,
        ),
    )
    new_id = int(cur.lastrowid or 0)
    sync_parent_from_primary_copy(con, read_id=read_id, candidate_id=candidate_id)
    created = con.execute("SELECT * FROM book_copies WHERE id=?", (new_id,)).fetchone()
    assert created is not None
    return serialize_book_copy(dict(created))


def update_book_copy(
    con: sqlite3.Connection,
    copy_id: int,
    *,
    read_id: int | None = None,
    candidate_id: int | None = None,
    fields: Mapping[str, Any],
) -> dict[str, Any] | None:
    """Update fields on an existing book_copies row and sync parent if primary."""
    col, target_id, _ = _resolve_target(read_id=read_id, candidate_id=candidate_id)
    existing = con.execute(
        f"SELECT * FROM book_copies WHERE id=? AND {col}=?",
        (int(copy_id), target_id),
    ).fetchone()
    if existing is None:
        return None

    existing_dict = dict(existing)
    next_format = (
        validate_copy_book_format_payload(fields["book_format"])
        if "book_format" in fields
        else normalize_book_format(existing_dict["book_format"])
    )
    next_isbn = (
        validate_copy_isbn_payload(fields["isbn"])
        if "isbn" in fields
        else normalize_copy_isbn(existing_dict["isbn"])
    )
    next_shelf = (
        validate_shelf_location_payload(fields["shelf_location"])
        if "shelf_location" in fields
        else normalize_shelf_location(existing_dict["shelf_location"])
    )
    next_ddc = (
        validate_ddc_payload(fields["ddc"])
        if "ddc" in fields
        else normalize_ddc(existing_dict.get("ddc"))
    )
    next_lcc = (
        validate_lcc_payload(fields["lcc"])
        if "lcc" in fields
        else normalize_lcc(existing_dict.get("lcc"))
    )
    next_call_number = (
        validate_call_number_payload(fields["call_number"])
        if "call_number" in fields
        else normalize_call_number(existing_dict.get("call_number"))
    )
    next_source = (
        validate_acquisition_source_payload(fields["acquisition_source"])
        if "acquisition_source" in fields
        else normalize_acquisition_source(existing_dict["acquisition_source"])
    )
    next_acquired = (
        validate_acquired_at_payload(fields["acquired_at"])
        if "acquired_at" in fields
        else normalize_acquired_at(existing_dict["acquired_at"])
    )
    next_price = (
        validate_purchase_price_payload(fields["purchase_price"])
        if "purchase_price" in fields
        else normalize_purchase_price(existing_dict["purchase_price"])
    )
    next_condition = (
        validate_copy_condition_payload(fields["copy_condition"])
        if "copy_condition" in fields
        else normalize_copy_condition(existing_dict["copy_condition"])
    )
    next_inventory = (
        validate_inventory_status_payload(fields["inventory_status"])
        if "inventory_status" in fields
        else normalize_inventory_status(existing_dict["inventory_status"])
    )
    next_verified = (
        validate_last_verified_at_payload(fields["last_verified_at"])
        if "last_verified_at" in fields
        else normalize_last_verified_at(existing_dict["last_verified_at"])
    )
    next_note = (
        validate_copy_note_payload(fields["note"])
        if "note" in fields
        else normalize_copy_note(existing_dict["note"])
    )
    next_primary = bool(existing_dict["is_primary"])
    if "is_primary" in fields and fields["is_primary"] is not None:
        if bool(fields["is_primary"]) and not next_primary:
            con.execute(
                f"UPDATE book_copies SET is_primary=0, updated_at=CURRENT_TIMESTAMP WHERE {col}=? AND is_primary=1",
                (target_id,),
            )
            next_primary = True

    con.execute(
        """
        UPDATE book_copies
        SET is_primary=?,
            book_format=?,
            isbn=?,
            shelf_location=?,
            ddc=?,
            lcc=?,
            call_number=?,
            acquisition_source=?,
            acquired_at=?,
            purchase_price=?,
            copy_condition=?,
            inventory_status=?,
            last_verified_at=?,
            note=?,
            updated_at=CURRENT_TIMESTAMP
        WHERE id=?
        """,
        (
            1 if next_primary else 0,
            next_format,
            next_isbn,
            next_shelf,
            next_ddc,
            next_lcc,
            next_call_number,
            next_source,
            next_acquired,
            next_price,
            next_condition,
            next_inventory,
            next_verified,
            next_note,
            int(copy_id),
        ),
    )
    if next_primary:
        sync_parent_from_primary_copy(con, read_id=read_id, candidate_id=candidate_id)
    updated = con.execute("SELECT * FROM book_copies WHERE id=?", (int(copy_id),)).fetchone()
    return serialize_book_copy(dict(updated)) if updated is not None else None


def promote_book_copy(
    con: sqlite3.Connection,
    copy_id: int,
    *,
    read_id: int | None = None,
    candidate_id: int | None = None,
) -> dict[str, Any] | None:
    """Promote an existing copy to primary and sync the parent row's scalar columns."""
    col, target_id, _ = _resolve_target(read_id=read_id, candidate_id=candidate_id)
    existing = con.execute(
        f"SELECT id, is_primary FROM book_copies WHERE id=? AND {col}=?",
        (int(copy_id), target_id),
    ).fetchone()
    if existing is None:
        return None
    if not existing["is_primary"]:
        con.execute(
            f"UPDATE book_copies SET is_primary=0, updated_at=CURRENT_TIMESTAMP WHERE {col}=? AND is_primary=1",
            (target_id,),
        )
        con.execute(
            "UPDATE book_copies SET is_primary=1, updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (int(copy_id),),
        )
    sync_parent_from_primary_copy(con, read_id=read_id, candidate_id=candidate_id)
    promoted = con.execute(
        "SELECT * FROM book_copies WHERE id=?", (int(copy_id),)
    ).fetchone()
    return serialize_book_copy(dict(promoted)) if promoted is not None else None


def delete_book_copy(
    con: sqlite3.Connection,
    copy_id: int,
    *,
    read_id: int | None = None,
    candidate_id: int | None = None,
) -> bool:
    """Delete a book_copies row, promoting the next copy if primary, and sync parent."""
    col, target_id, _ = _resolve_target(read_id=read_id, candidate_id=candidate_id)
    existing = con.execute(
        f"SELECT id, is_primary FROM book_copies WHERE id=? AND {col}=?",
        (int(copy_id), target_id),
    ).fetchone()
    if existing is None:
        return False
    was_primary = bool(existing["is_primary"])
    con.execute("DELETE FROM book_copies WHERE id=?", (int(copy_id),))
    if was_primary:
        sync_parent_from_primary_copy(con, read_id=read_id, candidate_id=candidate_id)
    return True
