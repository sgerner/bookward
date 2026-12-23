"""Validation, parsing, formatting, and SQLite persistence helpers for structured book awards."""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Collection, Iterable, Mapping
from typing import Any

VALID_HONOR_LEVELS: tuple[str, ...] = (
    "winner",
    "shortlist",
    "finalist",
    "longlist",
    "nominee",
    "honor",
)
_VALID_HONOR_LEVEL_SET = frozenset(VALID_HONOR_LEVELS)

HONOR_LEVEL_LABELS: dict[str, str] = {
    "winner": "Winner",
    "shortlist": "Shortlist",
    "finalist": "Finalist",
    "longlist": "Longlist",
    "nominee": "Nominee",
    "honor": "Honor",
}

MAX_AWARD_NAME_LENGTH = 200
MAX_AWARD_CATEGORY_LENGTH = 160
MIN_AWARD_YEAR = 1000
MAX_AWARD_YEAR = 9999

_WHITESPACE_RE = re.compile(r"\s+")
_FOUR_DIGIT_YEAR_RE = re.compile(r"(?<!\d)(\d{4})(?!\d)")
_HONOR_TOKEN_ALIASES: tuple[tuple[str, str], ...] = (
    ("shortlisted", "shortlist"),
    ("shortlist", "shortlist"),
    ("longlisted", "longlist"),
    ("longlist", "longlist"),
    ("nominated", "nominee"),
    ("nominee", "nominee"),
    ("finalist", "finalist"),
    ("winner", "winner"),
    ("won", "winner"),
    ("honour", "honor"),
    ("honor", "honor"),
)


def _collapse_whitespace(value: str) -> str:
    return _WHITESPACE_RE.sub(" ", value).strip()


def normalize_award_name(value: Any) -> str:
    """Validate and trim a required non-empty award name."""
    if not isinstance(value, str):
        raise ValueError("award_name must be a non-empty string.")
    cleaned = _collapse_whitespace(value)
    if not cleaned:
        raise ValueError("award_name is required.")
    if len(cleaned) > MAX_AWARD_NAME_LENGTH:
        raise ValueError(
            f"award_name must be {MAX_AWARD_NAME_LENGTH} characters or fewer."
        )
    return cleaned


def normalize_award_year(value: Any) -> int | None:
    """Validate an optional 4-digit award year (1000..9999)."""
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError("award_year must be a 4-digit year.")
    if isinstance(value, int):
        year = value
    elif isinstance(value, str):
        cleaned = value.strip()
        if not cleaned:
            return None
        if not (cleaned.isascii() and cleaned.isdigit() and len(cleaned) == 4):
            raise ValueError("award_year must be a 4-digit year.")
        year = int(cleaned)
    else:
        raise ValueError("award_year must be a 4-digit year.")
    if year < MIN_AWARD_YEAR or year > MAX_AWARD_YEAR:
        raise ValueError(
            f"award_year must be between {MIN_AWARD_YEAR} and {MAX_AWARD_YEAR}."
        )
    return year


def normalize_honor_level(value: Any) -> str:
    """Validate and normalize a required honor level."""
    if not isinstance(value, str):
        raise ValueError(
            f"honor_level must be one of: {', '.join(VALID_HONOR_LEVELS)}."
        )
    cleaned = value.strip().lower()
    if cleaned not in _VALID_HONOR_LEVEL_SET:
        raise ValueError(
            f"honor_level must be one of: {', '.join(VALID_HONOR_LEVELS)}."
        )
    return cleaned


def normalize_honor_level_filter(value: Any) -> str | None:
    """Normalize an optional honor_level filter value; returns None when empty/invalid."""
    if not isinstance(value, str):
        return None
    cleaned = value.strip().lower()
    if cleaned in _VALID_HONOR_LEVEL_SET:
        return cleaned
    return None


def normalize_award_category(value: Any) -> str:
    """Validate and trim an optional award category string."""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError("category must be a string.")
    cleaned = _collapse_whitespace(value)
    if len(cleaned) > MAX_AWARD_CATEGORY_LENGTH:
        raise ValueError(
            f"category must be {MAX_AWARD_CATEGORY_LENGTH} characters or fewer."
        )
    return cleaned


def award_dedupe_key(award: Mapping[str, Any]) -> tuple[str, int | None, str, str]:
    """Canonical case-insensitive key used to prevent duplicate awards on a book."""
    name = _collapse_whitespace(str(award.get("award_name") or "")).casefold()
    raw_year = award.get("award_year")
    year = (
        int(raw_year)
        if isinstance(raw_year, int) and not isinstance(raw_year, bool)
        else None
    )
    honor = str(award.get("honor_level") or "").strip().lower()
    category = _collapse_whitespace(str(award.get("category") or "")).casefold()
    return (name, year, honor, category)


def _book_awards_table_exists(con: sqlite3.Connection) -> bool:
    row = con.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='book_awards'"
    ).fetchone()
    return row is not None


def serialize_book_award(row: Mapping[str, Any]) -> dict[str, Any]:
    """Serialize a book_awards row into a JSON-ready dictionary."""
    raw_year = row["award_year"]
    year = (
        int(raw_year)
        if raw_year is not None and not isinstance(raw_year, bool)
        else None
    )
    return {
        "id": int(row["id"]),
        "candidate_id": (
            int(row["candidate_id"]) if row["candidate_id"] is not None else None
        ),
        "read_id": int(row["read_id"]) if row["read_id"] is not None else None,
        "award_name": str(row["award_name"]),
        "award_year": year,
        "honor_level": str(row["honor_level"]),
        "category": str(row["category"] or ""),
        "created_at": str(row["created_at"] or ""),
        "updated_at": str(row["updated_at"] or ""),
    }


def format_award_display(award: Mapping[str, Any]) -> str:
    """Format a structured award for compact display and CSV export."""
    name = _collapse_whitespace(str(award.get("award_name") or ""))
    if not name:
        return ""
    details: list[str] = []
    raw_year = award.get("award_year")
    if isinstance(raw_year, int) and not isinstance(raw_year, bool):
        details.append(str(raw_year))
    honor = str(award.get("honor_level") or "").strip().lower()
    if honor:
        details.append(HONOR_LEVEL_LABELS.get(honor, honor.title()))
    category = _collapse_whitespace(str(award.get("category") or ""))
    if category:
        details.append(category)
    if not details:
        return name
    return f"{name} ({', '.join(details)})"


def format_awards_for_csv(awards: Iterable[Mapping[str, Any]] | None) -> str:
    """Encode awards as a JSON array so CSV export/import round-trips exactly."""
    items = [
        {
            field: award.get(field)
            for field in ("award_name", "award_year", "honor_level", "category")
        }
        for award in awards or ()
    ]
    return json.dumps(items, ensure_ascii=False) if items else ""


def _parse_json_awards(text: str) -> list[dict[str, Any]] | None:
    """Parse Bookward's own JSON Awards cell; None when the text is not one."""
    if not text.startswith("["):
        return None
    try:
        entries = json.loads(text)
    except ValueError:
        return None
    if not isinstance(entries, list) or not all(isinstance(e, dict) for e in entries):
        return None
    parsed: list[dict[str, Any]] = []
    for entry in entries:
        try:
            parsed.append(
                {
                    "award_name": normalize_award_name(entry.get("award_name")),
                    "award_year": normalize_award_year(entry.get("award_year")),
                    "honor_level": normalize_honor_level(entry.get("honor_level")),
                    "category": normalize_award_category(entry.get("category")),
                }
            )
        except ValueError:
            continue
    return parsed


def parse_librarything_awards(raw: Any) -> list[dict[str, Any]]:
    """Parse optional LibraryThing TSV award text into normalized award dicts.

    Supports formats such as:
    - "Booker Prize (2025, Finalist)"
    - "Hugo Award (Best Novel, Winner, 2024)"
    - "2023 Pulitzer Prize for Fiction Winner"
    - Semicolon- or pipe-delimited lists of multiple awards
    """
    if not isinstance(raw, str):
        return []
    text = raw.strip()
    if not text:
        return []
    from_json = _parse_json_awards(text)
    if from_json is not None:
        return from_json

    raw_entries = [part.strip() for part in re.split(r"[;\r\n|]+", text) if part.strip()]
    parsed: list[dict[str, Any]] = []
    seen: set[tuple[str, int | None, str, str]] = set()

    for entry in raw_entries:
        award_year: int | None = None
        honor_level: str | None = None
        category = ""

        paren_match = re.search(r"\(([^()]+)\)\s*$", entry)
        base_text = entry
        if paren_match:
            base_text = entry[: paren_match.start()].strip(" ,:-–—")
            inner_parts = [p.strip() for p in paren_match.group(1).split(",") if p.strip()]
            category_parts: list[str] = []
            for part in inner_parts:
                lowered = part.casefold()
                if award_year is None and part.isascii() and part.isdigit() and len(part) == 4:
                    year_val = int(part)
                    if MIN_AWARD_YEAR <= year_val <= MAX_AWARD_YEAR:
                        award_year = year_val
                        continue
                matched_honor = None
                for alias, canonical in _HONOR_TOKEN_ALIASES:
                    if lowered == alias:
                        matched_honor = canonical
                        break
                if matched_honor is not None and honor_level is None:
                    honor_level = matched_honor
                    continue
                category_parts.append(part)
            category = _collapse_whitespace(", ".join(category_parts))

        if award_year is None:
            year_match = _FOUR_DIGIT_YEAR_RE.search(base_text)
            if year_match:
                year_val = int(year_match.group(1))
                if MIN_AWARD_YEAR <= year_val <= MAX_AWARD_YEAR:
                    award_year = year_val
                    base_text = (
                        base_text[: year_match.start()] + " " + base_text[year_match.end() :]
                    )

        if honor_level is None:
            for alias, canonical in _HONOR_TOKEN_ALIASES:
                token_re = re.compile(rf"(?i)(?<!\w){re.escape(alias)}(?!\w)")
                match = token_re.search(base_text)
                if match:
                    honor_level = canonical
                    base_text = base_text[: match.start()] + " " + base_text[match.end() :]
                    break

        cleaned_name = _collapse_whitespace(base_text.strip(" ,:-–—"))
        if not cleaned_name:
            continue
        cleaned_name = cleaned_name[:MAX_AWARD_NAME_LENGTH]
        cleaned_category = category[:MAX_AWARD_CATEGORY_LENGTH]
        resolved_honor = honor_level or "honor"

        item = {
            "award_name": cleaned_name,
            "award_year": award_year,
            "honor_level": resolved_honor,
            "category": cleaned_category,
        }
        key = award_dedupe_key(item)
        if key in seen:
            continue
        seen.add(key)
        parsed.append(item)

    return parsed


def fetch_awards_by_candidate_ids(
    con: sqlite3.Connection,
    candidate_ids: Collection[int],
) -> dict[int, list[dict[str, Any]]]:
    """Batch-load structured awards keyed by candidate_id."""
    if not _book_awards_table_exists(con):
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
            "SELECT id, candidate_id, read_id, award_name, award_year, "
            "honor_level, category, created_at, updated_at "
            "FROM book_awards "
            f"WHERE candidate_id IN ({placeholders}) "
            "ORDER BY (award_year IS NULL) ASC, award_year DESC, "
            "award_name COLLATE NOCASE ASC, id ASC",
            chunk,
        ).fetchall()
        for row in rows:
            serialized = serialize_book_award(dict(row))
            cid = serialized["candidate_id"]
            if cid is not None:
                result.setdefault(cid, []).append(serialized)
    return result


def fetch_awards_by_read_ids(
    con: sqlite3.Connection,
    read_ids: Collection[int],
) -> dict[int, list[dict[str, Any]]]:
    """Batch-load structured awards keyed by read_id."""
    if not _book_awards_table_exists(con):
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
            "SELECT id, candidate_id, read_id, award_name, award_year, "
            "honor_level, category, created_at, updated_at "
            "FROM book_awards "
            f"WHERE read_id IN ({placeholders}) "
            "ORDER BY (award_year IS NULL) ASC, award_year DESC, "
            "award_name COLLATE NOCASE ASC, id ASC",
            chunk,
        ).fetchall()
        for row in rows:
            serialized = serialize_book_award(dict(row))
            rid = serialized["read_id"]
            if rid is not None:
                result.setdefault(rid, []).append(serialized)
    return result


def list_book_awards(
    con: sqlite3.Connection,
    *,
    candidate_id: int | None = None,
    read_id: int | None = None,
) -> list[dict[str, Any]]:
    """Return all awards attached to a candidate or read."""
    if candidate_id is None and read_id is None:
        raise ValueError("Either candidate_id or read_id must be provided.")
    if candidate_id is not None:
        return fetch_awards_by_candidate_ids(con, [int(candidate_id)]).get(
            int(candidate_id), []
        )
    assert read_id is not None
    return fetch_awards_by_read_ids(con, [int(read_id)]).get(int(read_id), [])


def create_book_award(
    con: sqlite3.Connection,
    *,
    candidate_id: int | None = None,
    read_id: int | None = None,
    award_name: str,
    award_year: int | str | None = None,
    honor_level: str,
    category: str | None = "",
) -> dict[str, Any]:
    """Create a structured book award, deduplicating exact matches on the same book."""
    if candidate_id is None and read_id is None:
        raise ValueError("Either candidate_id or read_id must be provided.")
    clean_name = normalize_award_name(award_name)
    clean_year = normalize_award_year(award_year)
    clean_honor = normalize_honor_level(honor_level)
    clean_category = normalize_award_category(category)

    existing_awards = list_book_awards(
        con,
        candidate_id=int(candidate_id) if candidate_id is not None else None,
        read_id=int(read_id) if read_id is not None else None,
    )
    target_key = award_dedupe_key(
        {
            "award_name": clean_name,
            "award_year": clean_year,
            "honor_level": clean_honor,
            "category": clean_category,
        }
    )
    for existing in existing_awards:
        if award_dedupe_key(existing) == target_key:
            return existing

    cursor = con.execute(
        "INSERT INTO book_awards "
        "(candidate_id, read_id, award_name, award_year, honor_level, category) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (
            int(candidate_id) if candidate_id is not None else None,
            int(read_id) if read_id is not None else None,
            clean_name,
            clean_year,
            clean_honor,
            clean_category,
        ),
    )
    assert cursor.lastrowid is not None
    award_id = int(cursor.lastrowid)
    row = con.execute(
        "SELECT id, candidate_id, read_id, award_name, award_year, "
        "honor_level, category, created_at, updated_at "
        "FROM book_awards WHERE id=?",
        (award_id,),
    ).fetchone()
    assert row is not None
    return serialize_book_award(dict(row))


def update_book_award(
    con: sqlite3.Connection,
    award_id: int,
    *,
    candidate_id: int | None = None,
    read_id: int | None = None,
    award_name: str,
    award_year: int | str | None = None,
    honor_level: str,
    category: str | None = "",
) -> dict[str, Any] | None:
    """Update an existing structured book award scoped to a candidate or read."""
    if candidate_id is None and read_id is None:
        raise ValueError("Either candidate_id or read_id must be provided.")
    clean_name = normalize_award_name(award_name)
    clean_year = normalize_award_year(award_year)
    clean_honor = normalize_honor_level(honor_level)
    clean_category = normalize_award_category(category)

    if candidate_id is not None:
        existing = con.execute(
            "SELECT id FROM book_awards WHERE id=? AND candidate_id=?",
            (int(award_id), int(candidate_id)),
        ).fetchone()
    else:
        assert read_id is not None
        existing = con.execute(
            "SELECT id FROM book_awards WHERE id=? AND read_id=?",
            (int(award_id), int(read_id)),
        ).fetchone()
    if existing is None:
        return None

    con.execute(
        "UPDATE book_awards "
        "SET award_name=?, award_year=?, honor_level=?, category=?, "
        "updated_at=CURRENT_TIMESTAMP "
        "WHERE id=?",
        (
            clean_name,
            clean_year,
            clean_honor,
            clean_category,
            int(award_id),
        ),
    )
    row = con.execute(
        "SELECT id, candidate_id, read_id, award_name, award_year, "
        "honor_level, category, created_at, updated_at "
        "FROM book_awards WHERE id=?",
        (int(award_id),),
    ).fetchone()
    assert row is not None
    return serialize_book_award(dict(row))


def delete_book_award(
    con: sqlite3.Connection,
    award_id: int,
    *,
    candidate_id: int | None = None,
    read_id: int | None = None,
) -> bool:
    """Delete a structured book award scoped to a candidate or read."""
    if candidate_id is None and read_id is None:
        raise ValueError("Either candidate_id or read_id must be provided.")
    if candidate_id is not None:
        cur = con.execute(
            "DELETE FROM book_awards WHERE id=? AND candidate_id=?",
            (int(award_id), int(candidate_id)),
        )
    else:
        assert read_id is not None
        cur = con.execute(
            "DELETE FROM book_awards WHERE id=? AND read_id=?",
            (int(award_id), int(read_id)),
        )
    return int(cur.rowcount or 0) > 0
