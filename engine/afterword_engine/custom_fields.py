"""Lightweight typed custom fields for shortlist candidates and reading history books."""

from __future__ import annotations

import json
import math
import re
import sqlite3
from collections.abc import Iterable, Mapping
from datetime import UTC, date, datetime
from typing import Any, Literal

CustomFieldType = Literal["text", "boolean", "number", "date", "select"]

VALID_CUSTOM_FIELD_TYPES: tuple[CustomFieldType, ...] = (
    "text",
    "boolean",
    "number",
    "date",
    "select",
)
_VALID_CUSTOM_FIELD_TYPE_SET: frozenset[str] = frozenset(VALID_CUSTOM_FIELD_TYPES)

MAX_CUSTOM_FIELD_DEFINITIONS = 50
MAX_CUSTOM_FIELD_LABEL_LENGTH = 80
MAX_CUSTOM_FIELD_SLUG_LENGTH = 64
MAX_CUSTOM_FIELD_OPTIONS = 50
MAX_CUSTOM_FIELD_OPTION_LENGTH = 80
MAX_CUSTOM_FIELD_TEXT_LENGTH = 500
MAX_CUSTOM_FIELD_NUMBER_ABS = 1e12

_ISO_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_SLUG_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")


def _utc_now_iso() -> str:
    return (
        datetime.now(UTC)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def custom_fields_tables_exist(con: sqlite3.Connection) -> bool:
    """Return True when both custom field tables exist in the database."""
    rows = con.execute(
        "SELECT name FROM sqlite_master WHERE type='table' "
        "AND name IN ('custom_field_definitions', 'book_custom_field_values')"
    ).fetchall()
    return len(rows) == 2


def normalize_field_label(raw: Any) -> str:
    """Validate and normalize a custom field display label."""
    if not isinstance(raw, str):
        raise ValueError("Custom field label must be a string.")
    cleaned = _CONTROL_CHAR_RE.sub(" ", raw).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    if not cleaned:
        raise ValueError("Custom field label cannot be empty.")
    if len(cleaned) > MAX_CUSTOM_FIELD_LABEL_LENGTH:
        raise ValueError(
            f"Custom field label must be {MAX_CUSTOM_FIELD_LABEL_LENGTH} characters or fewer."
        )
    return cleaned


def normalize_field_type(raw: Any) -> CustomFieldType:
    """Validate and normalize a custom field type."""
    if not isinstance(raw, str):
        raise ValueError(
            f"Field type must be one of: {', '.join(VALID_CUSTOM_FIELD_TYPES)}."
        )
    cleaned = raw.strip().casefold()
    if cleaned not in _VALID_CUSTOM_FIELD_TYPE_SET:
        raise ValueError(
            f"Unsupported field type {raw!r}. "
            f"Use one of: {', '.join(VALID_CUSTOM_FIELD_TYPES)}."
        )
    return cleaned  # type: ignore[return-value]


def normalize_select_options(raw: Any, field_type: CustomFieldType) -> list[str]:
    """Validate select options (1..50 unique non-empty strings for select; empty otherwise)."""
    if field_type != "select":
        if raw is None or raw == []:
            return []
        if isinstance(raw, list) and not raw:
            return []
        raise ValueError("Options are only supported for 'select' custom fields.")

    if not isinstance(raw, list):
        raise ValueError("Select custom fields require a list of options.")

    options: list[str] = []
    seen_lower: set[str] = set()
    for item in raw:
        if not isinstance(item, str):
            raise ValueError("Each select option must be a string.")
        cleaned = _CONTROL_CHAR_RE.sub(" ", item).strip()
        cleaned = re.sub(r"\s+", " ", cleaned)
        if not cleaned:
            continue
        if len(cleaned) > MAX_CUSTOM_FIELD_OPTION_LENGTH:
            raise ValueError(
                f"Each select option must be {MAX_CUSTOM_FIELD_OPTION_LENGTH} characters or fewer."
            )
        folded = cleaned.casefold()
        if folded in seen_lower:
            continue
        seen_lower.add(folded)
        options.append(cleaned)

    if not options:
        raise ValueError("Select custom fields require at least one non-empty option.")
    if len(options) > MAX_CUSTOM_FIELD_OPTIONS:
        raise ValueError(
            f"Select custom fields support at most {MAX_CUSTOM_FIELD_OPTIONS} options."
        )
    return options


def parse_stored_options(options_json: Any) -> list[str]:
    """Safely parse options_json from SQLite."""
    if not options_json:
        return []
    try:
        parsed = json.loads(str(options_json))
    except (TypeError, ValueError):
        return []
    if not isinstance(parsed, list):
        return []
    return [str(item).strip() for item in parsed if isinstance(item, str) and item.strip()]


def generate_unique_slug(con: sqlite3.Connection, label: str) -> str:
    """Build a deterministic, unique slug from a field label."""
    base = _SLUG_NON_ALNUM_RE.sub("_", label.casefold()).strip("_") or "field"
    base = base[:MAX_CUSTOM_FIELD_SLUG_LENGTH].rstrip("_") or "field"
    existing = {
        str(row["slug"])
        for row in con.execute("SELECT slug FROM custom_field_definitions").fetchall()
    }
    if base not in existing:
        return base
    suffix = 2
    while True:
        suffix_str = f"_{suffix}"
        max_base_len = MAX_CUSTOM_FIELD_SLUG_LENGTH - len(suffix_str)
        candidate = f"{base[:max_base_len].rstrip('_') or 'field'}{suffix_str}"
        if candidate not in existing:
            return candidate
        suffix += 1


def _serialize_definition(row: sqlite3.Row | Mapping[str, Any]) -> dict[str, Any]:
    field_type = str(row["field_type"])
    options = parse_stored_options(row["options_json"]) if field_type == "select" else []
    return {
        "id": int(row["id"]),
        "slug": str(row["slug"]),
        "label": str(row["label"]),
        "field_type": field_type,
        "options": options,
        "sort_order": int(row["sort_order"]),
        "created_at": str(row["created_at"] or ""),
        "updated_at": str(row["updated_at"] or ""),
    }


def list_custom_field_definitions(con: sqlite3.Connection) -> list[dict[str, Any]]:
    """Return all custom field definitions ordered by sort_order ASC, id ASC."""
    if not custom_fields_tables_exist(con):
        return []
    rows = con.execute(
        "SELECT id, slug, label, field_type, options_json, sort_order, created_at, updated_at "
        "FROM custom_field_definitions ORDER BY sort_order ASC, id ASC"
    ).fetchall()
    return [_serialize_definition(row) for row in rows]


def get_custom_field_definition(
    con: sqlite3.Connection, field_id: int
) -> dict[str, Any] | None:
    """Return a single custom field definition by id, or None."""
    if not custom_fields_tables_exist(con):
        return None
    row = con.execute(
        "SELECT id, slug, label, field_type, options_json, sort_order, created_at, updated_at "
        "FROM custom_field_definitions WHERE id = ?",
        (field_id,),
    ).fetchone()
    return _serialize_definition(row) if row is not None else None


def create_custom_field_definition(
    con: sqlite3.Connection,
    *,
    label: Any,
    field_type: Any,
    options: Any = None,
) -> dict[str, Any]:
    """Create a new custom field definition, enforcing the library cap."""
    clean_label = normalize_field_label(label)
    clean_type = normalize_field_type(field_type)
    clean_options = normalize_select_options(options, clean_type)

    count_row = con.execute(
        "SELECT COUNT(*) AS total FROM custom_field_definitions"
    ).fetchone()
    total = int(count_row["total"]) if count_row is not None else 0
    if total >= MAX_CUSTOM_FIELD_DEFINITIONS:
        raise ValueError(
            f"A library can have at most {MAX_CUSTOM_FIELD_DEFINITIONS} custom fields."
        )

    max_order_row = con.execute(
        "SELECT COALESCE(MAX(sort_order), -1) AS max_order FROM custom_field_definitions"
    ).fetchone()
    next_order = (int(max_order_row["max_order"]) if max_order_row is not None else -1) + 1

    slug = generate_unique_slug(con, clean_label)
    now = _utc_now_iso()
    cursor = con.execute(
        "INSERT INTO custom_field_definitions "
        "(slug, label, field_type, options_json, sort_order, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            slug,
            clean_label,
            clean_type,
            json.dumps(clean_options, ensure_ascii=False),
            next_order,
            now,
            now,
        ),
    )
    created = get_custom_field_definition(con, int(cursor.lastrowid or 0))
    assert created is not None
    return created


def update_custom_field_definition(
    con: sqlite3.Connection,
    field_id: int,
    *,
    label: Any = None,
    options: Any = None,
) -> dict[str, Any] | None:
    """Update a custom field definition's label and/or select options."""
    existing = get_custom_field_definition(con, field_id)
    if existing is None:
        return None

    field_type = existing["field_type"]
    next_label = existing["label"] if label is None else normalize_field_label(label)
    if options is None:
        next_options = existing["options"]
    else:
        next_options = normalize_select_options(options, field_type)

    now = _utc_now_iso()
    con.execute(
        "UPDATE custom_field_definitions "
        "SET label = ?, options_json = ?, updated_at = ? "
        "WHERE id = ?",
        (
            next_label,
            json.dumps(next_options, ensure_ascii=False),
            now,
            field_id,
        ),
    )
    return get_custom_field_definition(con, field_id)


def reorder_custom_field_definitions(
    con: sqlite3.Connection, ordered_ids: list[int]
) -> list[dict[str, Any]]:
    """Reorder all custom field definitions atomically."""
    if not isinstance(ordered_ids, list) or any(
        isinstance(item, bool) or not isinstance(item, int) for item in ordered_ids
    ):
        raise ValueError("ordered_ids must be a list of integer field IDs.")

    existing = list_custom_field_definitions(con)
    existing_ids = [item["id"] for item in existing]
    if len(ordered_ids) != len(set(ordered_ids)):
        raise ValueError("ordered_ids cannot contain duplicate IDs.")
    if set(ordered_ids) != set(existing_ids):
        raise ValueError("ordered_ids must include every active custom field ID exactly once.")

    now = _utc_now_iso()
    for index, field_id in enumerate(ordered_ids):
        con.execute(
            "UPDATE custom_field_definitions SET sort_order = ?, updated_at = ? WHERE id = ?",
            (index, now, field_id),
        )
    return list_custom_field_definitions(con)


def delete_custom_field_definition(con: sqlite3.Connection, field_id: int) -> bool:
    """Delete a custom field definition and cascade deletion of its book values."""
    existing = get_custom_field_definition(con, field_id)
    if existing is None:
        return False
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("DELETE FROM custom_field_definitions WHERE id = ?", (field_id,))
    return True


def validate_custom_field_value(
    definition: Mapping[str, Any], raw_value: Any
) -> str | bool | int | float | None:
    """Validate and coerce a raw value against a custom field definition.

    Returns ``None`` when the value is cleared (``None`` or empty/whitespace string).
    Raises ``ValueError`` with a clear message when invalid.
    """
    label = str(definition.get("label") or definition.get("slug") or "Custom field")
    field_type = str(definition.get("field_type") or "")

    if raw_value is None:
        return None
    if isinstance(raw_value, str) and not raw_value.strip():
        return None

    if field_type == "text":
        if not isinstance(raw_value, str):
            raise ValueError(f"{label}: expected a text string.")
        cleaned = raw_value.strip()
        if len(cleaned) > MAX_CUSTOM_FIELD_TEXT_LENGTH:
            raise ValueError(
                f"{label}: text value must be {MAX_CUSTOM_FIELD_TEXT_LENGTH} characters or fewer."
            )
        return cleaned

    if field_type == "boolean":
        if isinstance(raw_value, bool):
            return raw_value
        if isinstance(raw_value, str):
            folded = raw_value.strip().casefold()
            if folded == "true":
                return True
            if folded == "false":
                return False
        raise ValueError(f"{label}: expected a boolean value (true or false).")

    if field_type == "number":
        if isinstance(raw_value, bool):
            raise ValueError(f"{label}: expected a numeric value.")
        numeric: float
        if isinstance(raw_value, (int, float)):
            numeric = float(raw_value)
        elif isinstance(raw_value, str):
            try:
                numeric = float(raw_value.strip())
            except ValueError as exc:
                raise ValueError(
                    f"{label}: {raw_value!r} is not a valid number."
                ) from exc
        else:
            raise ValueError(f"{label}: expected a numeric value.")
        if not math.isfinite(numeric) or abs(numeric) > MAX_CUSTOM_FIELD_NUMBER_ABS:
            raise ValueError(
                f"{label}: number must be finite and within ±{int(MAX_CUSTOM_FIELD_NUMBER_ABS)}."
            )
        return int(numeric) if numeric.is_integer() else numeric

    if field_type == "date":
        if not isinstance(raw_value, str):
            raise ValueError(f"{label}: expected an ISO date string (YYYY-MM-DD).")
        cleaned = raw_value.strip()
        if not _ISO_DATE_RE.match(cleaned):
            raise ValueError(
                f"{label}: {cleaned!r} is not a valid ISO date (expected YYYY-MM-DD)."
            )
        try:
            date.fromisoformat(cleaned)
        except ValueError as exc:
            raise ValueError(
                f"{label}: {cleaned!r} is not a valid calendar date."
            ) from exc
        return cleaned

    if field_type == "select":
        if not isinstance(raw_value, str):
            raise ValueError(f"{label}: expected one of the configured options.")
        cleaned = raw_value.strip()
        options = definition.get("options") or []
        if cleaned not in options:
            allowed = ", ".join(str(opt) for opt in options)
            raise ValueError(
                f"{label}: {cleaned!r} is not an allowed option. Allowed options: {allowed}."
            )
        return cleaned

    raise ValueError(f"{label}: unsupported field type {field_type!r}.")


def _extract_typed_value(
    field_type: str, row: sqlite3.Row | Mapping[str, Any]
) -> str | bool | int | float | None:
    if field_type in ("text", "select"):
        val = row["value_text"]
        return str(val) if val is not None else None
    if field_type == "boolean":
        val = row["value_bool"]
        return bool(val) if val is not None else None
    if field_type == "number":
        val = row["value_number"]
        if val is None:
            return None
        num = float(val)
        return int(num) if num.is_integer() else num
    if field_type == "date":
        val = row["value_date"]
        return str(val) if val is not None else None
    return None


def get_book_custom_field_values(
    con: sqlite3.Connection,
    *,
    candidate_id: int | None = None,
    read_id: int | None = None,
) -> dict[str, Any]:
    """Return {slug: typed_value} for a single candidate or read."""
    if (candidate_id is None) == (read_id is None):
        raise ValueError("Specify exactly one of candidate_id or read_id.")
    if not custom_fields_tables_exist(con):
        return {}
    col = "candidate_id" if candidate_id is not None else "read_id"
    book_id = candidate_id if candidate_id is not None else read_id
    rows = con.execute(
        f"SELECT d.slug, d.field_type, v.value_text, v.value_bool, v.value_number, v.value_date "
        f"FROM book_custom_field_values v "
        f"JOIN custom_field_definitions d ON d.id = v.field_id "
        f"WHERE v.{col} = ? "
        f"ORDER BY d.sort_order ASC, d.id ASC",
        (book_id,),
    ).fetchall()
    result: dict[str, Any] = {}
    for row in rows:
        typed = _extract_typed_value(str(row["field_type"]), row)
        if typed is not None:
            result[str(row["slug"])] = typed
    return result


def fetch_custom_field_values_map(
    con: sqlite3.Connection,
    *,
    candidate_ids: Iterable[int] | None = None,
    read_ids: Iterable[int] | None = None,
) -> dict[int, dict[str, Any]]:
    """Batch-fetch {book_id: {slug: typed_value}} for candidates or reads."""
    if (candidate_ids is None) == (read_ids is None):
        raise ValueError("Specify exactly one of candidate_ids or read_ids.")
    if not custom_fields_tables_exist(con):
        return {}
    col = "candidate_id" if candidate_ids is not None else "read_id"
    ids = sorted({int(book_id) for book_id in (candidate_ids if candidate_ids is not None else read_ids or ())})
    if not ids:
        return {}

    result: dict[int, dict[str, Any]] = {}
    for start in range(0, len(ids), 400):
        chunk = ids[start : start + 400]
        placeholders = ",".join("?" for _ in chunk)
        rows = con.execute(
            f"SELECT v.{col} AS book_id, d.slug, d.field_type, "
            f"v.value_text, v.value_bool, v.value_number, v.value_date "
            f"FROM book_custom_field_values v "
            f"JOIN custom_field_definitions d ON d.id = v.field_id "
            f"WHERE v.{col} IN ({placeholders}) "
            f"ORDER BY d.sort_order ASC, d.id ASC",
            chunk,
        ).fetchall()
        for row in rows:
            typed = _extract_typed_value(str(row["field_type"]), row)
            if typed is not None:
                result.setdefault(int(row["book_id"]), {})[str(row["slug"])] = typed
    return result


def fetch_all_book_custom_field_values(
    con: sqlite3.Connection,
) -> dict[str, dict[str, dict[str, Any]]]:
    """Return all custom field values indexed by book kind and stringified book ID."""
    if not custom_fields_tables_exist(con):
        return {"candidates": {}, "reads": {}}
    rows = con.execute(
        "SELECT v.candidate_id, v.read_id, d.slug, d.field_type, "
        "v.value_text, v.value_bool, v.value_number, v.value_date "
        "FROM book_custom_field_values v "
        "JOIN custom_field_definitions d ON d.id = v.field_id "
        "ORDER BY d.sort_order ASC, d.id ASC"
    ).fetchall()
    candidates: dict[str, dict[str, Any]] = {}
    reads: dict[str, dict[str, Any]] = {}
    for row in rows:
        typed = _extract_typed_value(str(row["field_type"]), row)
        if typed is None:
            continue
        slug = str(row["slug"])
        if row["candidate_id"] is not None:
            candidates.setdefault(str(int(row["candidate_id"])), {})[slug] = typed
        elif row["read_id"] is not None:
            reads.setdefault(str(int(row["read_id"])), {})[slug] = typed
    return {"candidates": candidates, "reads": reads}


def set_book_custom_field_values(
    con: sqlite3.Connection,
    *,
    candidate_id: int | None = None,
    read_id: int | None = None,
    values: Mapping[str, Any],
) -> dict[str, Any]:
    """Validate and upsert/clear custom field values for a candidate or read.

    Keys in ``values`` are custom field slugs. Setting a key to ``None`` or ``""``
    removes the stored value for that field. Unmentioned fields are left untouched.
    """
    if (candidate_id is None) == (read_id is None):
        raise ValueError("Specify exactly one of candidate_id or read_id.")
    if not isinstance(values, Mapping):
        raise ValueError("values must be an object mapping custom field slugs to values.")

    definitions = list_custom_field_definitions(con)
    defs_by_slug = {item["slug"]: item for item in definitions}

    validated_updates: list[tuple[dict[str, Any], str | bool | int | float | None]] = []
    for raw_key, raw_value in values.items():
        slug = str(raw_key).strip()
        definition = defs_by_slug.get(slug)
        if definition is None:
            raise ValueError(f"Unknown custom field {slug!r}.")
        coerced = validate_custom_field_value(definition, raw_value)
        validated_updates.append((definition, coerced))

    col = "candidate_id" if candidate_id is not None else "read_id"
    book_id = candidate_id if candidate_id is not None else read_id
    now = _utc_now_iso()

    for definition, coerced in validated_updates:
        field_id = int(definition["id"])
        field_type = str(definition["field_type"])
        if coerced is None:
            con.execute(
                f"DELETE FROM book_custom_field_values WHERE {col} = ? AND field_id = ?",
                (book_id, field_id),
            )
            continue

        value_text: str | None = None
        value_bool: int | None = None
        value_number: float | None = None
        value_date: str | None = None
        if field_type in ("text", "select"):
            value_text = str(coerced)
        elif field_type == "boolean":
            value_bool = 1 if coerced else 0
        elif field_type == "number":
            value_number = float(coerced)
        elif field_type == "date":
            value_date = str(coerced)

        existing = con.execute(
            f"SELECT id FROM book_custom_field_values WHERE {col} = ? AND field_id = ?",
            (book_id, field_id),
        ).fetchone()
        if existing is not None:
            con.execute(
                "UPDATE book_custom_field_values "
                "SET value_text = ?, value_bool = ?, value_number = ?, value_date = ?, updated_at = ? "
                "WHERE id = ?",
                (value_text, value_bool, value_number, value_date, now, int(existing["id"])),
            )
        else:
            con.execute(
                "INSERT INTO book_custom_field_values "
                "(field_id, candidate_id, read_id, value_text, value_bool, value_number, value_date, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    field_id,
                    candidate_id,
                    read_id,
                    value_text,
                    value_bool,
                    value_number,
                    value_date,
                    now,
                    now,
                ),
            )

    return get_book_custom_field_values(
        con, candidate_id=candidate_id, read_id=read_id
    )


def format_custom_field_export_value(
    definition: Mapping[str, Any], value: Any
) -> str:
    """Format a typed custom field value as a CSV-safe string (before neutralization)."""
    if value is None:
        return ""
    field_type = str(definition.get("field_type") or "")
    if field_type == "boolean":
        return "true" if value else "false"
    if field_type == "number":
        if isinstance(value, bool):
            return ""
        num = float(value)
        return str(int(num)) if num.is_integer() else str(num)
    return str(value)
