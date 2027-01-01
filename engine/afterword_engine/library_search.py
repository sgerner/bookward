"""Read-only unified library search across books, quotes, notes, and custom lists."""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Collection
from typing import Any

from .book_quotes import escape_like_pattern, format_quote_location
from .custom_fields import custom_fields_tables_exist

ALLOWED_SEARCH_GROUPS: tuple[str, ...] = ("books", "quotes", "notes", "lists")
MIN_QUERY_LENGTH = 2
MAX_QUERY_LENGTH = 200
DEFAULT_LIMIT = 20
MAX_LIMIT = 50
MAX_PER_GROUP = 10

_ALLOWED_GROUP_SET = frozenset(ALLOWED_SEARCH_GROUPS)
_WHITESPACE_RE = re.compile(r"\s+")

_ENTITY_TYPE_LABELS: dict[str, str] = {
    "author": "Author note",
    "series": "Series note",
    "narrator": "Narrator note",
    "translator": "Translator note",
}

_VISIBLE_CANDIDATE_SQL = (
    "(c.status IN ('saved', 'imported', 'maybe_later', 'rejected', 'dnf') "
    "OR (c.status IN ('recommended', 'new') AND q.quality_status = 'accepted'))"
)


_CANDIDATE_TEXT_SQL = (
    "(casefold(c.title) LIKE ? ESCAPE '\\' "
    "OR casefold(c.author) LIKE ? ESCAPE '\\' "
    "OR casefold(COALESCE(c.note, '')) LIKE ? ESCAPE '\\' "
    "OR casefold(COALESCE(c.description, '')) LIKE ? ESCAPE '\\' "
    "OR casefold(COALESCE(c.tags, '')) LIKE ? ESCAPE '\\' "
    "OR casefold(COALESCE(c.isbn13, '')) LIKE ? ESCAPE '\\' "
    "OR casefold(COALESCE(c.isbn10, '')) LIKE ? ESCAPE '\\' "
    "OR casefold(COALESCE(c.shelf_location, '')) LIKE ? ESCAPE '\\' "
    "OR casefold(COALESCE(c.recommended_by, '')) LIKE ? ESCAPE '\\')"
)


def _casefold(value: Any) -> Any:
    # SQLite's LOWER() folds ASCII only, so "Émile" never matched "émile".
    return value.casefold() if isinstance(value, str) else value


def parse_search_types(raw: str | None) -> tuple[str, ...]:
    """Parse and validate optional comma-separated search group types."""
    if raw is None or not raw.strip():
        return ALLOWED_SEARCH_GROUPS
    tokens = [part.strip().casefold() for part in raw.split(",")]
    if any(not token or token not in _ALLOWED_GROUP_SET for token in tokens):
        allowed = ", ".join(ALLOWED_SEARCH_GROUPS)
        raise ValueError(f"types must be a comma-separated list of: {allowed}.")
    ordered: list[str] = []
    seen: set[str] = set()
    for token in tokens:
        if token not in seen:
            seen.add(token)
            ordered.append(token)
    return tuple(ordered)


def validate_search_limit(limit: int) -> int:
    """Validate bounded result limit (1..50)."""
    if isinstance(limit, bool) or limit < 1 or limit > MAX_LIMIT:
        raise ValueError(f"limit must be between 1 and {MAX_LIMIT}.")
    return limit


def validate_search_query(raw: str | None) -> str:
    """Trim and bound the raw search query."""
    term = (raw or "").strip()
    if len(term) > MAX_QUERY_LENGTH:
        raise ValueError(f"q must be {MAX_QUERY_LENGTH} characters or fewer.")
    return term


def _collapse_ws(value: str | None) -> str:
    if not value:
        return ""
    return _WHITESPACE_RE.sub(" ", value).strip()


def extract_search_snippet(text: str | None, term: str, max_length: int = 140) -> str:
    """Return a concise single-line excerpt centered around the first match."""
    cleaned = _collapse_ws(text)
    if not cleaned:
        return ""
    if len(cleaned) <= max_length:
        return cleaned
    needle = term.casefold()
    idx = cleaned.casefold().find(needle) if needle else -1
    if idx < 0:
        return cleaned[: max_length - 1].rstrip() + "…"
    half = max(20, (max_length - len(term)) // 2)
    start = max(0, idx - half)
    end = min(len(cleaned), start + max_length)
    if end - start < max_length and start > 0:
        start = max(0, end - max_length)
    excerpt = cleaned[start:end].strip()
    if start > 0:
        excerpt = "…" + excerpt
    if end < len(cleaned):
        excerpt = excerpt + "…"
    return excerpt


def _candidate_target(
    candidate_id: int,
    status: str,
    defer_until: str | None = None,
    *,
    waiting_candidate_ids: Collection[int] | None = None,
) -> dict[str, Any]:
    if waiting_candidate_ids is not None and candidate_id in waiting_candidate_ids:
        return {
            "view": "decisions",
            "decision_filter": "waiting",
            "candidate_id": candidate_id,
            "open_details": True,
        }
    normalized = (status or "").strip().casefold()
    if normalized in ("saved", "imported"):
        return {
            "view": "saved",
            "candidate_id": candidate_id,
            "open_details": True,
        }
    if normalized in ("recommended", "new"):
        return {
            "view": "discover",
            "candidate_id": candidate_id,
            "open_details": True,
        }
    if normalized == "waiting":
        return {
            "view": "decisions",
            "decision_filter": "waiting",
            "candidate_id": candidate_id,
            "open_details": True,
        }
    if normalized == "maybe_later":
        has_defer_until = bool(str(defer_until or "").strip())
        return {
            "view": "decisions",
            "decision_filter": "waiting" if has_defer_until else "all",
            "candidate_id": candidate_id,
            "open_details": True,
        }
    if normalized in ("rejected", "dnf"):
        return {
            "view": "decisions",
            "decision_filter": normalized,
            "candidate_id": candidate_id,
            "open_details": True,
        }
    return {
        "view": "decisions",
        "decision_filter": "all",
        "candidate_id": candidate_id,
        "open_details": True,
    }


def _candidate_visibility_clause(
    allowed_candidate_ids: frozenset[int] | None,
    allowed_ids_json: str | None,
) -> tuple[str, list[Any]]:
    """Return SQL predicate and bind params for candidate eligibility."""
    if allowed_candidate_ids is None:
        return _VISIBLE_CANDIDATE_SQL, []
    if not allowed_candidate_ids:
        return "0", []
    # Binding a JSON array via json_each uses a single SQLite parameter regardless of set size.
    return "c.id IN (SELECT value FROM json_each(?))", [allowed_ids_json]


def matching_candidate_ids(con: sqlite3.Connection, term: str) -> list[int]:
    """Return every candidate a search for ``term`` could surface, visible or not."""
    con.create_function("casefold", 1, _casefold, deterministic=True)
    pattern = f"%{escape_like_pattern(term.casefold())}%"
    sql = (
        f"SELECT c.id FROM candidates c WHERE {_CANDIDATE_TEXT_SQL} "
        "UNION SELECT candidate_id FROM book_copies WHERE candidate_id IS NOT NULL "
        "AND casefold(COALESCE(note, '')) LIKE ? ESCAPE '\\' "
        "UNION SELECT candidate_id FROM custom_list_items WHERE candidate_id IS NOT NULL "
        "AND casefold(COALESCE(note, '')) LIKE ? ESCAPE '\\'"
    )
    params = [pattern] * 11
    if custom_fields_tables_exist(con):
        sql += (
            " UNION SELECT v.candidate_id FROM book_custom_field_values v "
            "JOIN custom_field_definitions d ON d.id = v.field_id "
            "WHERE v.candidate_id IS NOT NULL "
            "AND d.field_type IN ('text', 'select') "
            "AND casefold(COALESCE(v.value_text, '')) LIKE ? ESCAPE '\\'"
        )
        params.append(pattern)
    rows = con.execute(sql, params).fetchall()
    return [int(row[0]) for row in rows]


def _first_matched_field(
    term_lower: str,
    candidates: list[tuple[str, str | None]],
    fallback_field: str,
) -> tuple[str, str]:
    for field_name, raw_value in candidates:
        cleaned = _collapse_ws(raw_value)
        if cleaned and term_lower in cleaned.casefold():
            return field_name, cleaned
    for field_name, raw_value in candidates:
        cleaned = _collapse_ws(raw_value)
        if cleaned:
            return field_name, cleaned
    return fallback_field, ""


def _search_books(
    con: sqlite3.Connection,
    term: str,
    pattern: str,
    per_group_cap: int,
    *,
    allowed_candidate_ids: frozenset[int] | None = None,
    allowed_ids_json: str | None = None,
    waiting_candidate_ids: frozenset[int] | None = None,
) -> tuple[list[dict[str, Any]], int]:
    term_lower = term.casefold()

    has_custom_fields = custom_fields_tables_exist(con)

    read_custom_field_clause = (
        " OR EXISTS ("
        "SELECT 1 FROM book_custom_field_values v "
        "JOIN custom_field_definitions d ON d.id = v.field_id "
        "WHERE v.read_id = reads.id "
        "AND d.field_type IN ('text', 'select') "
        "AND casefold(COALESCE(v.value_text, '')) LIKE ? ESCAPE '\\'"
        ")"
        if has_custom_fields
        else ""
    )
    read_where = (
        "(casefold(title) LIKE ? ESCAPE '\\' "
        "OR casefold(author) LIKE ? ESCAPE '\\' "
        "OR casefold(COALESCE(additional_authors, '')) LIKE ? ESCAPE '\\' "
        "OR casefold(COALESCE(review, '')) LIKE ? ESCAPE '\\' "
        "OR casefold(COALESCE(tags, '')) LIKE ? ESCAPE '\\' "
        "OR casefold(COALESCE(isbn, '')) LIKE ? ESCAPE '\\' "
        "OR casefold(COALESCE(shelf_location, '')) LIKE ? ESCAPE '\\' "
        "OR casefold(COALESCE(acquisition_source, '')) LIKE ? ESCAPE '\\' "
        "OR casefold(COALESCE(recommended_by, '')) LIKE ? ESCAPE '\\'"
        f"{read_custom_field_clause})"
    )
    read_params = [pattern] * (10 if has_custom_fields else 9)
    read_total_row = con.execute(
        f"SELECT COUNT(*) AS total FROM reads WHERE {read_where}",
        read_params,
    ).fetchone()
    read_total = int(read_total_row["total"]) if read_total_row else 0

    cand_visibility_sql, cand_visibility_params = _candidate_visibility_clause(
        allowed_candidate_ids,
        allowed_ids_json,
    )
    cand_custom_field_clause = (
        " OR EXISTS ("
        "SELECT 1 FROM book_custom_field_values v "
        "JOIN custom_field_definitions d ON d.id = v.field_id "
        "WHERE v.candidate_id = c.id "
        "AND d.field_type IN ('text', 'select') "
        "AND casefold(COALESCE(v.value_text, '')) LIKE ? ESCAPE '\\'"
        ")"
        if has_custom_fields
        else ""
    )
    cand_where = (
        f"{cand_visibility_sql} AND ({_CANDIDATE_TEXT_SQL}{cand_custom_field_clause})"
    )
    cand_params: list[Any] = [
        *cand_visibility_params,
        *([pattern] * (10 if has_custom_fields else 9)),
    ]
    if allowed_candidate_ids is not None and not allowed_candidate_ids:
        cand_total = 0
    else:
        cand_total_row = con.execute(
            "SELECT COUNT(*) AS total FROM candidates c "
            "LEFT JOIN candidate_quality q ON q.candidate_id = c.id "
            f"WHERE {cand_where}",
            cand_params,
        ).fetchone()
        cand_total = int(cand_total_row["total"]) if cand_total_row else 0

    total = read_total + cand_total
    if total == 0:
        return [], 0

    # Balance reads and candidates within the per-group cap so both appear when matching.
    read_fetch_limit = per_group_cap
    cand_fetch_limit = per_group_cap

    read_rows = con.execute(
        "SELECT id, title, author, additional_authors, review, tags, isbn, "
        "shelf_location, acquisition_source, recommended_by, read_at, created_at "
        f"FROM reads WHERE {read_where} "
        "ORDER BY CASE WHEN casefold(title) LIKE ? ESCAPE '\\' THEN 0 "
        "WHEN casefold(COALESCE(review, '')) LIKE ? ESCAPE '\\' THEN 1 ELSE 2 END, "
        "COALESCE(read_at, created_at) DESC, id DESC "
        "LIMIT ?",
        [*read_params, pattern, pattern, read_fetch_limit],
    ).fetchall()

    if cand_total == 0:
        cand_rows = []
    else:
        cand_rows = con.execute(
            "SELECT c.id, c.title, c.author, c.note, c.description, c.tags, c.isbn13, c.isbn10, "
            "c.shelf_location, c.recommended_by, c.status, c.defer_until, c.updated_at "
            "FROM candidates c "
            "LEFT JOIN candidate_quality q ON q.candidate_id = c.id "
            f"WHERE {cand_where} "
            "ORDER BY CASE WHEN c.status IN ('saved', 'imported') THEN 0 "
            "WHEN c.status = 'recommended' THEN 1 ELSE 2 END, "
            "CASE WHEN casefold(c.title) LIKE ? ESCAPE '\\' THEN 0 "
            "WHEN casefold(COALESCE(c.note, '')) LIKE ? ESCAPE '\\' THEN 1 ELSE 2 END, "
            "c.updated_at DESC, c.id DESC "
            "LIMIT ?",
            [*cand_params, pattern, pattern, cand_fetch_limit],
        ).fetchall()

    read_custom_fields_by_id: dict[int, list[tuple[str, str]]] = {}
    cand_custom_fields_by_id: dict[int, list[tuple[str, str]]] = {}
    if has_custom_fields and read_rows:
        read_ids_page = [int(row["id"]) for row in read_rows]
        placeholders = ",".join("?" for _ in read_ids_page)
        for cf_row in con.execute(
            f"SELECT v.read_id, d.label, v.value_text "
            f"FROM book_custom_field_values v "
            f"JOIN custom_field_definitions d ON d.id = v.field_id "
            f"WHERE v.read_id IN ({placeholders}) "
            f"AND d.field_type IN ('text', 'select') "
            f"AND v.value_text IS NOT NULL "
            f"ORDER BY d.sort_order ASC, d.id ASC",
            read_ids_page,
        ).fetchall():
            read_custom_fields_by_id.setdefault(int(cf_row["read_id"]), []).append(
                (f"custom_field:{cf_row['label']}", str(cf_row["value_text"]))
            )
    if has_custom_fields and cand_rows:
        cand_ids_page = [int(row["id"]) for row in cand_rows]
        placeholders = ",".join("?" for _ in cand_ids_page)
        for cf_row in con.execute(
            f"SELECT v.candidate_id, d.label, v.value_text "
            f"FROM book_custom_field_values v "
            f"JOIN custom_field_definitions d ON d.id = v.field_id "
            f"WHERE v.candidate_id IN ({placeholders}) "
            f"AND d.field_type IN ('text', 'select') "
            f"AND v.value_text IS NOT NULL "
            f"ORDER BY d.sort_order ASC, d.id ASC",
            cand_ids_page,
        ).fetchall():
            cand_custom_fields_by_id.setdefault(
                int(cf_row["candidate_id"]), []
            ).append((f"custom_field:{cf_row['label']}", str(cf_row["value_text"])))

    read_items: list[dict[str, Any]] = []
    for row in read_rows:
        read_candidates: list[tuple[str, str | None]] = [
            ("review", row["review"]),
            ("title", row["title"]),
            ("author", row["author"]),
            ("additional_authors", row["additional_authors"]),
            ("tags", row["tags"]),
            ("shelf_location", row["shelf_location"]),
            ("acquisition_source", row["acquisition_source"]),
            ("recommended_by", row["recommended_by"]),
            ("isbn", row["isbn"]),
            *read_custom_fields_by_id.get(int(row["id"]), ()),
        ]
        matched_field, matched_value = _first_matched_field(
            term_lower,
            read_candidates,
            "title",
        )
        snippet = (
            extract_search_snippet(matched_value, term)
            if matched_field not in ("title", "author")
            else extract_search_snippet(row["review"] or "", term)
        )
        read_items.append(
            {
                "kind": "read",
                "id": int(row["id"]),
                "title": str(row["title"] or ""),
                "subtitle": str(row["author"] or ""),
                "matched_field": matched_field,
                "snippet": snippet,
                "target": {
                    "view": "decisions",
                    "decision_filter": "read",
                    "read_id": int(row["id"]),
                    "open_details": False,
                },
            }
        )

    cand_items: list[dict[str, Any]] = []
    for row in cand_rows:
        status = str(row["status"] or "")
        cand_candidates: list[tuple[str, str | None]] = [
            ("note", row["note"]),
            ("title", row["title"]),
            ("author", row["author"]),
            ("description", row["description"]),
            ("tags", row["tags"]),
            ("shelf_location", row["shelf_location"]),
            ("recommended_by", row["recommended_by"]),
            ("isbn", row["isbn13"] or row["isbn10"]),
            *cand_custom_fields_by_id.get(int(row["id"]), ()),
        ]
        matched_field, matched_value = _first_matched_field(
            term_lower,
            cand_candidates,
            "title",
        )
        snippet = (
            extract_search_snippet(matched_value, term)
            if matched_field not in ("title", "author")
            else extract_search_snippet(row["note"] or row["description"] or "", term)
        )
        cand_items.append(
            {
                "kind": "candidate",
                "id": int(row["id"]),
                "title": str(row["title"] or ""),
                "subtitle": str(row["author"] or ""),
                "matched_field": matched_field,
                "snippet": snippet,
                "target": _candidate_target(
                    int(row["id"]),
                    status,
                    row["defer_until"],
                    waiting_candidate_ids=waiting_candidate_ids,
                ),
            }
        )

    # Interleave reads and candidates so neither hides the other within per_group_cap.
    merged: list[dict[str, Any]] = []
    r_idx = 0
    c_idx = 0
    while len(merged) < per_group_cap and (
        r_idx < len(read_items) or c_idx < len(cand_items)
    ):
        if r_idx < len(read_items):
            merged.append(read_items[r_idx])
            r_idx += 1
        if len(merged) < per_group_cap and c_idx < len(cand_items):
            merged.append(cand_items[c_idx])
            c_idx += 1

    return merged, total


def _search_quotes(
    con: sqlite3.Connection,
    term: str,
    pattern: str,
    per_group_cap: int,
) -> tuple[list[dict[str, Any]], int]:
    term_lower = term.casefold()
    where_sql = (
        "(casefold(q.quote_text) LIKE ? ESCAPE '\\' "
        "OR casefold(COALESCE(q.note, '')) LIKE ? ESCAPE '\\' "
        "OR casefold(COALESCE(q.tags, '')) LIKE ? ESCAPE '\\' "
        "OR casefold(r.title) LIKE ? ESCAPE '\\' "
        "OR casefold(r.author) LIKE ? ESCAPE '\\')"
    )
    params = [pattern] * 5
    total_row = con.execute(
        f"SELECT COUNT(*) AS total FROM book_quotes q "
        f"JOIN reads r ON r.id = q.read_id WHERE {where_sql}",
        params,
    ).fetchone()
    total = int(total_row["total"]) if total_row else 0
    if total == 0:
        return [], 0

    rows = con.execute(
        "SELECT q.id, q.read_id, q.quote_text, q.note, q.tags, "
        "q.location_type, q.location_value, r.title AS book_title, r.author AS book_author "
        "FROM book_quotes q "
        "JOIN reads r ON r.id = q.read_id "
        f"WHERE {where_sql} "
        "ORDER BY q.created_at DESC, q.id DESC "
        "LIMIT ?",
        [*params, per_group_cap],
    ).fetchall()

    items: list[dict[str, Any]] = []
    for row in rows:
        matched_field, matched_value = _first_matched_field(
            term_lower,
            [
                ("quote_text", row["quote_text"]),
                ("note", row["note"]),
                ("tags", row["tags"]),
                ("book_title", row["book_title"]),
                ("book_author", row["book_author"]),
            ],
            "quote_text",
        )
        quote_excerpt = extract_search_snippet(row["quote_text"], term, max_length=110)
        location_label = format_quote_location(
            row["location_type"], row["location_value"]
        )
        book_title = str(row["book_title"] or "")
        subtitle = f"{book_title}, {location_label}" if location_label else book_title
        snippet = (
            extract_search_snippet(matched_value, term)
            if matched_field == "note"
            else ""
        )
        items.append(
            {
                "kind": "quote",
                "id": int(row["id"]),
                "title": f'"{quote_excerpt}"',
                "subtitle": subtitle,
                "matched_field": matched_field,
                "snippet": snippet,
                "target": {
                    "view": "decisions",
                    "decision_filter": "read",
                    "read_id": int(row["read_id"]),
                    "quote_id": int(row["id"]),
                    "open_details": False,
                },
            }
        )
    return items, total


def _search_notes(
    con: sqlite3.Connection,
    term: str,
    pattern: str,
    per_group_cap: int,
    *,
    allowed_candidate_ids: frozenset[int] | None = None,
    allowed_ids_json: str | None = None,
    waiting_candidate_ids: frozenset[int] | None = None,
) -> tuple[list[dict[str, Any]], int]:
    term_lower = term.casefold()

    entity_where = (
        "(casefold(COALESCE(display_name, '')) LIKE ? ESCAPE '\\' "
        "OR casefold(entity_key) LIKE ? ESCAPE '\\' "
        "OR casefold(COALESCE(note, '')) LIKE ? ESCAPE '\\')"
    )
    entity_params = [pattern] * 3
    entity_total_row = con.execute(
        f"SELECT COUNT(*) AS total FROM entity_notes WHERE {entity_where}",
        entity_params,
    ).fetchone()
    entity_total = int(entity_total_row["total"]) if entity_total_row else 0

    cand_visibility_sql, cand_visibility_params = _candidate_visibility_clause(
        allowed_candidate_ids,
        allowed_ids_json,
    )
    copy_where = (
        "casefold(COALESCE(bc.note, '')) LIKE ? ESCAPE '\\' "
        "AND (bc.read_id IS NOT NULL OR bc.candidate_id IS NULL "
        f"OR {cand_visibility_sql})"
    )
    copy_params: list[Any] = [pattern, *cand_visibility_params]
    copy_total_row = con.execute(
        "SELECT COUNT(*) AS total FROM book_copies bc "
        "LEFT JOIN candidates c ON c.id = bc.candidate_id "
        "LEFT JOIN candidate_quality q ON q.candidate_id = c.id "
        f"WHERE {copy_where}",
        copy_params,
    ).fetchone()
    copy_total = int(copy_total_row["total"]) if copy_total_row else 0

    total = entity_total + copy_total
    if total == 0:
        return [], 0

    entity_rows = con.execute(
        "SELECT id, entity_type, entity_key, display_name, note, updated_at "
        f"FROM entity_notes WHERE {entity_where} "
        "ORDER BY updated_at DESC, id DESC "
        "LIMIT ?",
        [*entity_params, per_group_cap],
    ).fetchall()

    copy_rows = con.execute(
        "SELECT bc.id, bc.read_id, bc.candidate_id, bc.book_format, bc.note, bc.updated_at, "
        "r.title AS read_title, r.author AS read_author, "
        "c.title AS candidate_title, c.author AS candidate_author, "
        "c.status AS candidate_status, c.defer_until AS candidate_defer_until "
        "FROM book_copies bc "
        "LEFT JOIN reads r ON r.id = bc.read_id "
        "LEFT JOIN candidates c ON c.id = bc.candidate_id "
        "LEFT JOIN candidate_quality q ON q.candidate_id = c.id "
        f"WHERE {copy_where} "
        "ORDER BY bc.updated_at DESC, bc.id DESC "
        "LIMIT ?",
        [*copy_params, per_group_cap],
    ).fetchall()

    entity_items: list[dict[str, Any]] = []
    for row in entity_rows:
        entity_type = str(row["entity_type"] or "author")
        entity_key = str(row["entity_key"] or "")
        display_name = str(row["display_name"] or "").strip() or entity_key
        matched_field, matched_value = _first_matched_field(
            term_lower,
            [
                ("note", row["note"]),
                ("display_name", display_name),
            ],
            "note",
        )
        snippet = extract_search_snippet(
            row["note"] or matched_value,
            term,
        )
        entity_items.append(
            {
                "kind": "entity_note",
                "id": int(row["id"]),
                "title": display_name,
                "subtitle": _ENTITY_TYPE_LABELS.get(entity_type, "Entity note"),
                "matched_field": matched_field,
                "snippet": snippet,
                "target": {
                    "view": "decisions",
                    "decision_filter": "read",
                    "entity_type": entity_type,
                    "entity_key": entity_key,
                    "entity_name": display_name,
                    "open_details": False,
                },
            }
        )

    copy_items: list[dict[str, Any]] = []
    for row in copy_rows:
        read_id = row["read_id"]
        candidate_id = row["candidate_id"]
        title = (
            str(row["read_title"] or "").strip()
            or str(row["candidate_title"] or "").strip()
            or "Owned copy"
        )
        author = (
            str(row["read_author"] or "").strip()
            or str(row["candidate_author"] or "").strip()
        )
        if read_id is not None:
            target = {
                "view": "decisions",
                "decision_filter": "read",
                "read_id": int(read_id),
                "open_details": False,
            }
        elif candidate_id is not None:
            target = _candidate_target(
                int(candidate_id),
                str(row["candidate_status"] or ""),
                row["candidate_defer_until"],
                waiting_candidate_ids=waiting_candidate_ids,
            )
        else:
            target = {
                "view": "decisions",
                "decision_filter": "read",
                "open_details": False,
            }
        copy_items.append(
            {
                "kind": "copy_note",
                "id": int(row["id"]),
                "title": title,
                "subtitle": author or "Copy note",
                "matched_field": "copy_note",
                "snippet": extract_search_snippet(row["note"], term),
                "target": target,
            }
        )

    merged: list[dict[str, Any]] = []
    e_idx = 0
    c_idx = 0
    while len(merged) < per_group_cap and (
        e_idx < len(entity_items) or c_idx < len(copy_items)
    ):
        if e_idx < len(entity_items):
            merged.append(entity_items[e_idx])
            e_idx += 1
        if len(merged) < per_group_cap and c_idx < len(copy_items):
            merged.append(copy_items[c_idx])
            c_idx += 1

    return merged, total


def _search_lists(
    con: sqlite3.Connection,
    term: str,
    pattern: str,
    per_group_cap: int,
    *,
    allowed_candidate_ids: frozenset[int] | None = None,
    allowed_ids_json: str | None = None,
) -> tuple[list[dict[str, Any]], int]:
    term_lower = term.casefold()

    list_where = (
        "(casefold(name) LIKE ? ESCAPE '\\' "
        "OR casefold(COALESCE(description, '')) LIKE ? ESCAPE '\\')"
    )
    list_params = [pattern, pattern]
    list_total_row = con.execute(
        f"SELECT COUNT(*) AS total FROM custom_lists WHERE {list_where}",
        list_params,
    ).fetchone()
    list_total = int(list_total_row["total"]) if list_total_row else 0

    cand_visibility_sql, cand_visibility_params = _candidate_visibility_clause(
        allowed_candidate_ids,
        allowed_ids_json,
    )
    item_where = (
        "casefold(COALESCE(cli.note, '')) LIKE ? ESCAPE '\\' "
        "AND (cli.candidate_id IS NULL OR "
        f"{cand_visibility_sql})"
    )
    item_params: list[Any] = [pattern, *cand_visibility_params]
    item_total_row = con.execute(
        "SELECT COUNT(*) AS total FROM custom_list_items cli "
        "LEFT JOIN candidates c ON c.id = cli.candidate_id "
        "LEFT JOIN candidate_quality q ON q.candidate_id = c.id "
        f"WHERE {item_where}",
        item_params,
    ).fetchone()
    item_total = int(item_total_row["total"]) if item_total_row else 0

    total = list_total + item_total
    if total == 0:
        return [], 0

    list_rows = con.execute(
        "SELECT id, name, description, updated_at "
        f"FROM custom_lists WHERE {list_where} "
        "ORDER BY updated_at DESC, id DESC "
        "LIMIT ?",
        [*list_params, per_group_cap],
    ).fetchall()

    item_rows = con.execute(
        "SELECT cli.id, cli.list_id, cli.candidate_id, cli.read_id, cli.note, cli.updated_at, "
        "cl.name AS list_name, "
        "r.title AS read_title, c.title AS candidate_title "
        "FROM custom_list_items cli "
        "JOIN custom_lists cl ON cl.id = cli.list_id "
        "LEFT JOIN reads r ON r.id = cli.read_id "
        "LEFT JOIN candidates c ON c.id = cli.candidate_id "
        "LEFT JOIN candidate_quality q ON q.candidate_id = c.id "
        f"WHERE {item_where} "
        "ORDER BY cli.updated_at DESC, cli.id DESC "
        "LIMIT ?",
        [*item_params, per_group_cap],
    ).fetchall()

    list_items: list[dict[str, Any]] = []
    for row in list_rows:
        matched_field, matched_value = _first_matched_field(
            term_lower,
            [
                ("description", row["description"]),
                ("name", row["name"]),
            ],
            "name",
        )
        snippet = extract_search_snippet(
            row["description"] or matched_value,
            term,
        )
        list_items.append(
            {
                "kind": "custom_list",
                "id": int(row["id"]),
                "title": str(row["name"] or ""),
                "subtitle": "Custom list",
                "matched_field": matched_field,
                "snippet": snippet,
                "target": {
                    "view": "saved",
                    "list_id": int(row["id"]),
                    "open_details": False,
                },
            }
        )

    list_entry_items: list[dict[str, Any]] = []
    for row in item_rows:
        book_title = (
            str(row["read_title"] or "").strip()
            or str(row["candidate_title"] or "").strip()
        )
        list_name = str(row["list_name"] or "")
        target: dict[str, Any] = {
            "view": "saved",
            "list_id": int(row["list_id"]),
            "open_details": False,
        }
        if row["candidate_id"] is not None:
            target["candidate_id"] = int(row["candidate_id"])
        if row["read_id"] is not None:
            target["read_id"] = int(row["read_id"])
        list_entry_items.append(
            {
                "kind": "custom_list_item",
                "id": int(row["id"]),
                "title": list_name,
                "subtitle": book_title or "List item note",
                "matched_field": "list_item_note",
                "snippet": extract_search_snippet(row["note"], term),
                "target": target,
            }
        )

    merged: list[dict[str, Any]] = []
    l_idx = 0
    i_idx = 0
    while len(merged) < per_group_cap and (
        l_idx < len(list_items) or i_idx < len(list_entry_items)
    ):
        if l_idx < len(list_items):
            merged.append(list_items[l_idx])
            l_idx += 1
        if len(merged) < per_group_cap and i_idx < len(list_entry_items):
            merged.append(list_entry_items[i_idx])
            i_idx += 1

    return merged, total


def _cap_groups_fairly(
    group_items: dict[str, list[dict[str, Any]]],
    selected_types: tuple[str, ...],
    total_limit: int,
) -> dict[str, list[dict[str, Any]]]:
    """Ensure total returned items across groups <= total_limit without starving later groups."""
    total_available = sum(len(group_items[g]) for g in selected_types)
    if total_available <= total_limit:
        return group_items

    allocated: dict[str, int] = {g: 0 for g in selected_types}
    remaining = total_limit
    while remaining > 0:
        progressed = False
        for group_key in selected_types:
            if remaining <= 0:
                break
            if allocated[group_key] < len(group_items[group_key]):
                allocated[group_key] += 1
                remaining -= 1
                progressed = True
        if not progressed:
            break

    return {
        group_key: group_items[group_key][: allocated.get(group_key, 0)]
        for group_key in ALLOWED_SEARCH_GROUPS
    }


def search_library(
    con: sqlite3.Connection,
    *,
    query: str,
    types: tuple[str, ...] = ALLOWED_SEARCH_GROUPS,
    limit: int = DEFAULT_LIMIT,
    allowed_candidate_ids: Collection[int] | None = None,
    waiting_candidate_ids: Collection[int] | None = None,
) -> dict[str, Any]:
    """Run read-only grouped library search across requested groups."""
    term = validate_search_query(query)
    validated_limit = validate_search_limit(limit)

    empty_groups: dict[str, dict[str, Any]] = {
        group_key: {"items": [], "total": 0} for group_key in ALLOWED_SEARCH_GROUPS
    }
    if len(term) < MIN_QUERY_LENGTH:
        return {
            "query": term,
            "min_query_length": MIN_QUERY_LENGTH,
            "groups": empty_groups,
            "total": 0,
        }

    pattern = f"%{escape_like_pattern(term.casefold())}%"
    per_group_cap = min(validated_limit, MAX_PER_GROUP)

    raw_items: dict[str, list[dict[str, Any]]] = {
        group_key: [] for group_key in ALLOWED_SEARCH_GROUPS
    }
    group_totals: dict[str, int] = {
        group_key: 0 for group_key in ALLOWED_SEARCH_GROUPS
    }

    normalized_allowed: frozenset[int] | None = (
        frozenset(int(cid) for cid in allowed_candidate_ids)
        if allowed_candidate_ids is not None
        else None
    )
    allowed_ids_json: str | None = (
        json.dumps(sorted(normalized_allowed))
        if normalized_allowed
        else None
    )
    normalized_waiting: frozenset[int] | None = (
        frozenset(int(cid) for cid in waiting_candidate_ids)
        if waiting_candidate_ids is not None
        else None
    )

    con.create_function("casefold", 1, _casefold, deterministic=True)

    for group_key in types:
        if group_key == "books":
            items, count = _search_books(
                con,
                term,
                pattern,
                per_group_cap,
                allowed_candidate_ids=normalized_allowed,
                allowed_ids_json=allowed_ids_json,
                waiting_candidate_ids=normalized_waiting,
            )
        elif group_key == "quotes":
            items, count = _search_quotes(con, term, pattern, per_group_cap)
        elif group_key == "notes":
            items, count = _search_notes(
                con,
                term,
                pattern,
                per_group_cap,
                allowed_candidate_ids=normalized_allowed,
                allowed_ids_json=allowed_ids_json,
                waiting_candidate_ids=normalized_waiting,
            )
        elif group_key == "lists":
            items, count = _search_lists(
                con,
                term,
                pattern,
                per_group_cap,
                allowed_candidate_ids=normalized_allowed,
                allowed_ids_json=allowed_ids_json,
            )
        else:
            continue
        raw_items[group_key] = items
        group_totals[group_key] = count

    capped_items = _cap_groups_fairly(raw_items, types, validated_limit)

    groups_payload = {
        group_key: {
            "items": capped_items[group_key],
            "total": group_totals[group_key],
        }
        for group_key in ALLOWED_SEARCH_GROUPS
    }
    total = sum(group_totals[group_key] for group_key in types)

    return {
        "query": term,
        "min_query_length": MIN_QUERY_LENGTH,
        "groups": groups_payload,
        "total": total,
    }
