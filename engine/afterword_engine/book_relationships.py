"""Typed work-to-work book relationships across reads and shortlist candidates."""

from __future__ import annotations

from collections.abc import Sequence
import sqlite3
from typing import Any, Literal

BookEndpointKind = Literal["candidate", "read"]

BOOK_RELATIONSHIP_TYPES: tuple[str, ...] = (
    "contains",
    "companion",
    "prequel",
    "retelling",
    "adaptation",
    "references",
)

INVERSE_RELATIONSHIP_TYPES: dict[str, str] = {
    "contains": "contained_in",
    "companion": "companion_to",
    "prequel": "sequel_or_follows",
    "retelling": "retold_by",
    "adaptation": "adapted_by",
    "references": "referenced_by",
}

MAX_BOOK_RELATIONSHIP_NOTE_LENGTH = 200

RELATIONSHIP_TYPE_ERROR = (
    "relationship_type must be one of: "
    + ", ".join(BOOK_RELATIONSHIP_TYPES)
    + "."
)
RELATIONSHIP_NOTE_LENGTH_ERROR = (
    f"Relationship note must be {MAX_BOOK_RELATIONSHIP_NOTE_LENGTH} characters or fewer."
)
RELATIONSHIP_SELF_LINK_ERROR = "A book cannot be linked to itself."
RELATIONSHIP_DUPLICATE_ERROR = "This relationship already exists."

_VALID_KINDS: frozenset[str] = frozenset({"candidate", "read"})


class BookRelationshipNotFoundError(LookupError):
    """Raised when a requested relationship or referenced book does not exist."""


def _table_exists(con: sqlite3.Connection, table_name: str) -> bool:
    row = con.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (table_name,),
    ).fetchone()
    return row is not None


def validate_relationship_type(raw: Any) -> str:
    """Validate and normalize a canonical relationship type."""
    if not isinstance(raw, str):
        raise ValueError(RELATIONSHIP_TYPE_ERROR)
    cleaned = raw.strip().lower()
    if cleaned not in INVERSE_RELATIONSHIP_TYPES:
        raise ValueError(RELATIONSHIP_TYPE_ERROR)
    return cleaned


def validate_relationship_note(raw: Any) -> str:
    """Validate and normalize an optional relationship note (<= 200 chars)."""
    if raw is None:
        return ""
    if not isinstance(raw, str):
        raise ValueError("Relationship note must be text.")
    cleaned = raw.strip()
    if len(cleaned) > MAX_BOOK_RELATIONSHIP_NOTE_LENGTH:
        raise ValueError(RELATIONSHIP_NOTE_LENGTH_ERROR)
    return cleaned


def _validate_positive_int(raw: Any, label: str) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 1:
        raise ValueError(f"{label} must be a positive integer.")
    return raw


def _validate_endpoint(
    candidate_id: Any,
    read_id: Any,
    *,
    role: str,
) -> tuple[int | None, int | None]:
    has_candidate = candidate_id is not None
    has_read = read_id is not None
    if has_candidate == has_read:
        raise ValueError(
            f"Provide exactly one of {role}_candidate_id or {role}_read_id as a positive integer."
        )
    if has_candidate:
        return _validate_positive_int(candidate_id, f"{role}_candidate_id"), None
    return None, _validate_positive_int(read_id, f"{role}_read_id")


def _ensure_book_exists(
    con: sqlite3.Connection,
    *,
    candidate_id: int | None,
    read_id: int | None,
    role: str,
) -> None:
    if candidate_id is not None:
        found = con.execute(
            "SELECT 1 FROM candidates WHERE id = ?",
            (candidate_id,),
        ).fetchone()
        if found is None:
            raise BookRelationshipNotFoundError(
                f"{role.capitalize()} shortlist book not found."
            )
    elif read_id is not None:
        found = con.execute(
            "SELECT 1 FROM reads WHERE id = ?",
            (read_id,),
        ).fetchone()
        if found is None:
            raise BookRelationshipNotFoundError(
                f"{role.capitalize()} reading history book not found."
            )


_SELECT_RELATIONSHIPS_SQL = (
    "SELECT "
    "br.id, br.source_candidate_id, br.source_read_id, "
    "br.target_candidate_id, br.target_read_id, "
    "br.relationship_type, br.note, br.created_at, br.updated_at, "
    "sc.title AS source_candidate_title, sc.author AS source_candidate_author, "
    "sc.status AS source_candidate_status, "
    "sr.title AS source_read_title, sr.author AS source_read_author, "
    "tc.title AS target_candidate_title, tc.author AS target_candidate_author, "
    "tc.status AS target_candidate_status, "
    "tr.title AS target_read_title, tr.author AS target_read_author "
    "FROM book_relationships br "
    "LEFT JOIN candidates sc ON sc.id = br.source_candidate_id "
    "LEFT JOIN reads sr ON sr.id = br.source_read_id "
    "LEFT JOIN candidates tc ON tc.id = br.target_candidate_id "
    "LEFT JOIN reads tr ON tr.id = br.target_read_id "
)


def _serialize_endpoint(
    *,
    candidate_id: int | None,
    read_id: int | None,
    candidate_title: Any,
    candidate_author: Any,
    candidate_status: Any,
    read_title: Any,
    read_author: Any,
) -> dict[str, Any]:
    if read_id is not None:
        return {
            "book_type": "read",
            "candidate_id": None,
            "read_id": int(read_id),
            "title": str(read_title or ""),
            "author": str(read_author or ""),
            "status": "read",
        }
    return {
        "book_type": "candidate",
        "candidate_id": int(candidate_id) if candidate_id is not None else None,
        "read_id": None,
        "title": str(candidate_title or ""),
        "author": str(candidate_author or ""),
        "status": str(candidate_status or ""),
    }


def _serialize_relationship_row(
    row: sqlite3.Row,
    *,
    perspective_kind: BookEndpointKind | None = None,
    perspective_id: int | None = None,
) -> dict[str, Any]:
    rel_type = str(row["relationship_type"])
    inverse_type = INVERSE_RELATIONSHIP_TYPES.get(rel_type, rel_type)

    source_cand_id = (
        int(row["source_candidate_id"])
        if row["source_candidate_id"] is not None
        else None
    )
    source_read_id = (
        int(row["source_read_id"]) if row["source_read_id"] is not None else None
    )
    target_cand_id = (
        int(row["target_candidate_id"])
        if row["target_candidate_id"] is not None
        else None
    )
    target_read_id = (
        int(row["target_read_id"]) if row["target_read_id"] is not None else None
    )

    source = _serialize_endpoint(
        candidate_id=source_cand_id,
        read_id=source_read_id,
        candidate_title=row["source_candidate_title"],
        candidate_author=row["source_candidate_author"],
        candidate_status=row["source_candidate_status"],
        read_title=row["source_read_title"],
        read_author=row["source_read_author"],
    )
    target = _serialize_endpoint(
        candidate_id=target_cand_id,
        read_id=target_read_id,
        candidate_title=row["target_candidate_title"],
        candidate_author=row["target_candidate_author"],
        candidate_status=row["target_candidate_status"],
        read_title=row["target_read_title"],
        read_author=row["target_read_author"],
    )

    payload: dict[str, Any] = {
        "id": int(row["id"]),
        "relationship_type": rel_type,
        "inverse_type": inverse_type,
        "note": str(row["note"] or ""),
        "created_at": str(row["created_at"] or ""),
        "updated_at": str(row["updated_at"] or ""),
        "source": source,
        "target": target,
    }

    if perspective_kind is not None and perspective_id is not None:
        is_outgoing = (
            perspective_kind == "candidate" and source_cand_id == perspective_id
        ) or (perspective_kind == "read" and source_read_id == perspective_id)
        payload["direction"] = "outgoing" if is_outgoing else "incoming"
        payload["display_type"] = rel_type if is_outgoing else inverse_type
        payload["related_book"] = target if is_outgoing else source

    return payload


def list_book_relationships_in_connection(
    con: sqlite3.Connection,
    *,
    candidate_id: int | None = None,
    read_id: int | None = None,
) -> list[dict[str, Any]]:
    """List relationships for the active profile or scoped to a single book."""
    if not _table_exists(con, "book_relationships"):
        return []

    if candidate_id is not None and read_id is not None:
        raise ValueError("Provide at most one of candidate_id or read_id.")

    if candidate_id is not None:
        clean_id = _validate_positive_int(candidate_id, "candidate_id")
        rows = con.execute(
            _SELECT_RELATIONSHIPS_SQL
            + "WHERE br.source_candidate_id = ? OR br.target_candidate_id = ? "
            "ORDER BY br.created_at DESC, br.id DESC",
            (clean_id, clean_id),
        ).fetchall()
        return [
            _serialize_relationship_row(
                entry, perspective_kind="candidate", perspective_id=clean_id
            )
            for entry in rows
        ]

    if read_id is not None:
        clean_id = _validate_positive_int(read_id, "read_id")
        rows = con.execute(
            _SELECT_RELATIONSHIPS_SQL
            + "WHERE br.source_read_id = ? OR br.target_read_id = ? "
            "ORDER BY br.created_at DESC, br.id DESC",
            (clean_id, clean_id),
        ).fetchall()
        return [
            _serialize_relationship_row(
                entry, perspective_kind="read", perspective_id=clean_id
            )
            for entry in rows
        ]

    rows = con.execute(
        _SELECT_RELATIONSHIPS_SQL + "ORDER BY br.created_at DESC, br.id DESC"
    ).fetchall()
    return [_serialize_relationship_row(entry) for entry in rows]


def list_linkable_books_in_connection(
    con: sqlite3.Connection,
) -> list[dict[str, Any]]:
    """Every read and shortlist book that can be picked as a link target."""
    rows = con.execute(
        "SELECT 'candidate' AS kind, id, title, author, status FROM candidates "
        "WHERE status IN ('saved', 'imported') "
        "UNION ALL SELECT 'read', id, title, author, 'read' FROM reads "
        "ORDER BY title COLLATE NOCASE, kind, id"
    ).fetchall()
    return [dict(row) for row in rows]


def create_book_relationship_in_connection(
    con: sqlite3.Connection,
    *,
    source_candidate_id: int | None = None,
    source_read_id: int | None = None,
    target_candidate_id: int | None = None,
    target_read_id: int | None = None,
    relationship_type: Any,
    note: Any = "",
) -> dict[str, Any]:
    """Create a canonical directed book relationship edge."""
    src_cand, src_read = _validate_endpoint(
        source_candidate_id, source_read_id, role="source"
    )
    tgt_cand, tgt_read = _validate_endpoint(
        target_candidate_id, target_read_id, role="target"
    )

    if (src_cand is not None and src_cand == tgt_cand) or (
        src_read is not None and src_read == tgt_read
    ):
        raise ValueError(RELATIONSHIP_SELF_LINK_ERROR)

    clean_type = validate_relationship_type(relationship_type)
    clean_note = validate_relationship_note(note)

    _ensure_book_exists(
        con, candidate_id=src_cand, read_id=src_read, role="source"
    )
    _ensure_book_exists(
        con, candidate_id=tgt_cand, read_id=tgt_read, role="target"
    )

    if clean_type == "companion" and _find_existing_relationship(
        con,
        exclude_id=0,
        source_candidate_id=src_cand,
        source_read_id=src_read,
        target_candidate_id=tgt_cand,
        target_read_id=tgt_read,
        relationship_type=clean_type,
    ):
        raise ValueError(RELATIONSHIP_DUPLICATE_ERROR)

    try:
        cur = con.execute(
            "INSERT INTO book_relationships ("
            "source_candidate_id, source_read_id, "
            "target_candidate_id, target_read_id, "
            "relationship_type, note"
            ") VALUES (?, ?, ?, ?, ?, ?)",
            (src_cand, src_read, tgt_cand, tgt_read, clean_type, clean_note),
        )
    except sqlite3.IntegrityError as exc:
        raise ValueError(RELATIONSHIP_DUPLICATE_ERROR) from exc

    rel_id = int(cur.lastrowid or 0)
    created_row = con.execute(
        _SELECT_RELATIONSHIPS_SQL + "WHERE br.id = ?",
        (rel_id,),
    ).fetchone()
    if created_row is None:
        raise BookRelationshipNotFoundError("Book relationship not found.")
    return _serialize_relationship_row(created_row)


def delete_book_relationship_in_connection(
    con: sqlite3.Connection, relationship_id: int
) -> dict[str, Any]:
    """Delete a book relationship edge by ID."""
    clean_id = _validate_positive_int(relationship_id, "relationship_id")
    existing = con.execute(
        "SELECT id FROM book_relationships WHERE id = ?",
        (clean_id,),
    ).fetchone()
    if existing is None:
        raise BookRelationshipNotFoundError("Book relationship not found.")
    con.execute("DELETE FROM book_relationships WHERE id = ?", (clean_id,))
    return {"deleted": True, "id": clean_id}


def _find_existing_relationship(
    con: sqlite3.Connection,
    *,
    exclude_id: int,
    source_candidate_id: int | None,
    source_read_id: int | None,
    target_candidate_id: int | None,
    target_read_id: int | None,
    relationship_type: str,
) -> sqlite3.Row | None:
    """Find the same edge. ``companion`` is symmetric, so either direction counts."""
    source = (source_candidate_id, source_read_id)
    target = (target_candidate_id, target_read_id)
    pairs = [(*source, *target)]
    if relationship_type == "companion":
        pairs.append((*target, *source))
    for pair in pairs:
        row = con.execute(
            "SELECT id, note FROM book_relationships "
            "WHERE id != ? "
            "AND source_candidate_id IS ? "
            "AND source_read_id IS ? "
            "AND target_candidate_id IS ? "
            "AND target_read_id IS ? "
            "AND relationship_type = ?",
            (exclude_id, *pair, relationship_type),
        ).fetchone()
        if row is not None:
            return row
    return None


def reparent_book_relationships_in_connection(
    con: sqlite3.Connection,
    *,
    source_kind: BookEndpointKind,
    source_ids: Sequence[int],
    target_kind: BookEndpointKind,
    target_id: int,
) -> dict[str, int]:
    """Re-parent incoming and outgoing relationship endpoints to a surviving book.

    Drops any resulting self-links and deduplicates colliding
    (source, target, relationship_type) edges cleanly.
    """
    if source_kind not in _VALID_KINDS or target_kind not in _VALID_KINDS:
        raise ValueError("source_kind and target_kind must be 'candidate' or 'read'.")

    clean_source_ids = [int(sid) for sid in source_ids if int(sid) > 0]
    clean_target_id = int(target_id)
    if (
        not clean_source_ids
        or clean_target_id <= 0
        or not _table_exists(con, "book_relationships")
    ):
        return {
            "moved": 0,
            "deduplicated": 0,
            "self_links_removed": 0,
        }

    source_id_set = set(clean_source_ids)
    placeholders = ",".join("?" for _ in clean_source_ids)
    if source_kind == "candidate":
        rows = con.execute(
            "SELECT id, source_candidate_id, source_read_id, "
            "target_candidate_id, target_read_id, relationship_type, note "
            "FROM book_relationships "
            f"WHERE source_candidate_id IN ({placeholders}) "
            f"OR target_candidate_id IN ({placeholders}) "
            "ORDER BY id ASC",
            [*clean_source_ids, *clean_source_ids],
        ).fetchall()
    else:
        rows = con.execute(
            "SELECT id, source_candidate_id, source_read_id, "
            "target_candidate_id, target_read_id, relationship_type, note "
            "FROM book_relationships "
            f"WHERE source_read_id IN ({placeholders}) "
            f"OR target_read_id IN ({placeholders}) "
            "ORDER BY id ASC",
            [*clean_source_ids, *clean_source_ids],
        ).fetchall()

    moved = 0
    deduplicated = 0
    self_links_removed = 0

    for entry in rows:
        rel_id = int(entry["id"])
        src_cand = (
            int(entry["source_candidate_id"])
            if entry["source_candidate_id"] is not None
            else None
        )
        src_read = (
            int(entry["source_read_id"])
            if entry["source_read_id"] is not None
            else None
        )
        tgt_cand = (
            int(entry["target_candidate_id"])
            if entry["target_candidate_id"] is not None
            else None
        )
        tgt_read = (
            int(entry["target_read_id"])
            if entry["target_read_id"] is not None
            else None
        )
        rel_type = str(entry["relationship_type"])
        rel_note = str(entry["note"] or "").strip()

        new_src_cand, new_src_read = src_cand, src_read
        if (source_kind == "candidate" and src_cand in source_id_set) or (
            source_kind == "read" and src_read in source_id_set
        ):
            if target_kind == "candidate":
                new_src_cand, new_src_read = clean_target_id, None
            else:
                new_src_cand, new_src_read = None, clean_target_id

        new_tgt_cand, new_tgt_read = tgt_cand, tgt_read
        if (source_kind == "candidate" and tgt_cand in source_id_set) or (
            source_kind == "read" and tgt_read in source_id_set
        ):
            if target_kind == "candidate":
                new_tgt_cand, new_tgt_read = clean_target_id, None
            else:
                new_tgt_cand, new_tgt_read = None, clean_target_id

        # Drop resulting self-link
        if (new_src_cand is not None and new_src_cand == new_tgt_cand) or (
            new_src_read is not None and new_src_read == new_tgt_read
        ):
            con.execute("DELETE FROM book_relationships WHERE id = ?", (rel_id,))
            self_links_removed += 1
            continue

        # Check for collision with an existing edge
        existing = _find_existing_relationship(
            con,
            exclude_id=rel_id,
            source_candidate_id=new_src_cand,
            source_read_id=new_src_read,
            target_candidate_id=new_tgt_cand,
            target_read_id=new_tgt_read,
            relationship_type=rel_type,
        )
        if existing is not None:
            existing_note = str(existing["note"] or "").strip()
            if rel_note and rel_note not in existing_note:
                # Keep both notes, even past the input limit, so a merge loses nothing.
                merged_note = " / ".join(filter(None, (existing_note, rel_note)))
                con.execute(
                    "UPDATE book_relationships "
                    "SET note = ?, updated_at = CURRENT_TIMESTAMP "
                    "WHERE id = ?",
                    (merged_note, int(existing["id"])),
                )
            con.execute("DELETE FROM book_relationships WHERE id = ?", (rel_id,))
            deduplicated += 1
            continue

        con.execute(
            "UPDATE book_relationships "
            "SET source_candidate_id = ?, source_read_id = ?, "
            "target_candidate_id = ?, target_read_id = ?, "
            "updated_at = CURRENT_TIMESTAMP "
            "WHERE id = ?",
            (new_src_cand, new_src_read, new_tgt_cand, new_tgt_read, rel_id),
        )
        moved += 1

    return {
        "moved": moved,
        "deduplicated": deduplicated,
        "self_links_removed": self_links_removed,
    }
