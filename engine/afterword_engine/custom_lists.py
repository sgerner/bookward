"""Curated ordered personal lists with per-item notes and atomic reordering."""

from __future__ import annotations

import json
import math
import re
import sqlite3
from collections.abc import Mapping
from typing import Any

from .identity import (
    ReadIdentityIndex,
    WorkIdentityIndex,
    book_row_exact_and_prefix_match_keys,
    candidate_quality_identity_projection,
)
from .isbn import isbn_parts, normalize_isbn_identifier
from .personal_tags import (
    MAX_PERSONAL_TAG_LENGTH,
    MAX_PERSONAL_TAGS,
    normalize_personal_tags,
    parse_stored_personal_tags,
    remove_personal_tag,
    replace_personal_tag,
)
from .publication_year_metadata import attach_publication_years
from .publisher_metadata import normalize_imprint, normalize_publisher

MAX_CUSTOM_LIST_NAME_LENGTH = 80
MAX_CUSTOM_LIST_DESCRIPTION_LENGTH = 500
MAX_CUSTOM_LIST_ITEM_NOTE_LENGTH = 500
MAX_SMART_LIST_ITEMS = 500

VALID_CUSTOM_LIST_KINDS = ("manual", "smart")
VALID_SMART_LIST_SCOPES = ("all", "shortlist", "history")
VALID_SMART_LIST_FORMATS = ("print", "ebook", "audiobook")
VALID_SMART_LIST_SORTS = ("title", "author", "recent", "rating_high", "score_high")
VALID_SMART_LIST_RULE_KEYS = frozenset(
    {
        "scope",
        "book_format",
        "owned",
        "include_tags",
        "exclude_tags",
        "min_rating",
        "year_min",
        "year_max",
        "sort",
    }
)
SHORTLIST_CANDIDATE_STATUSES = ("saved", "imported")
MIN_SMART_LIST_YEAR = 1000
MAX_SMART_LIST_YEAR = 2100
_YEAR_PREFIX_RE = re.compile(r"^\s*(\d{4})(?:\D|$)")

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
LIST_KIND_ERROR = "list_kind must be 'manual' or 'smart'."
SMART_LIST_RULES_OBJECT_ERROR = "Smart list rules must be a JSON object."
SMART_LIST_MANUAL_RULES_ERROR = "Manual lists cannot have smart rules."
SMART_LIST_SHORTLIST_RATING_ERROR = (
    "Shortlist books have no rating. Choose another scope or set minimum rating to Any."
)
SMART_LIST_MUTATION_ERROR = (
    "Smart lists update automatically and cannot be edited manually."
)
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


def validate_list_kind(raw: Any) -> str:
    """Validate custom list kind ('manual' or 'smart')."""
    if raw is None:
        return "manual"
    if not isinstance(raw, str):
        raise ValueError(LIST_KIND_ERROR)
    cleaned = raw.strip().lower()
    if cleaned not in VALID_CUSTOM_LIST_KINDS:
        raise ValueError(LIST_KIND_ERROR)
    return cleaned


def _validate_smart_rule_tags(raw: Any, field_name: str) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError(f"{field_name} must be a list of tag strings.")
    cleaned_items: list[str] = []
    for entry in raw:
        if not isinstance(entry, str):
            raise ValueError(f"{field_name} must contain only strings.")
        compact = " ".join(entry.split())
        if not compact:
            continue
        if len(compact) > MAX_PERSONAL_TAG_LENGTH:
            raise ValueError(
                f"Each tag in {field_name} must be {MAX_PERSONAL_TAG_LENGTH} characters or fewer."
            )
        cleaned_items.append(compact)
    normalized = normalize_personal_tags(cleaned_items)
    if len(cleaned_items) > MAX_PERSONAL_TAGS and len(normalized) >= MAX_PERSONAL_TAGS:
        raise ValueError(f"Use {MAX_PERSONAL_TAGS} tags or fewer in {field_name}.")
    return normalized


def _validate_smart_rule_year(raw: Any, field_name: str) -> int | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise ValueError(
            f"{field_name} must be an integer between {MIN_SMART_LIST_YEAR} and {MAX_SMART_LIST_YEAR}."
        )
    if raw < MIN_SMART_LIST_YEAR or raw > MAX_SMART_LIST_YEAR:
        raise ValueError(
            f"{field_name} must be between {MIN_SMART_LIST_YEAR} and {MAX_SMART_LIST_YEAR}."
        )
    return raw


def default_smart_list_rules() -> dict[str, Any]:
    """Return canonical default smart list rules."""
    return {
        "scope": "all",
        "book_format": None,
        "owned": None,
        "include_tags": [],
        "exclude_tags": [],
        "min_rating": None,
        "year_min": None,
        "year_max": None,
        "sort": "recent",
    }


def validate_smart_list_rules(raw: Any) -> dict[str, Any]:
    """Validate and normalize a flat AND smart list rules object against strict allowlists."""
    if raw is None:
        return default_smart_list_rules()
    if not isinstance(raw, dict):
        raise ValueError(SMART_LIST_RULES_OBJECT_ERROR)

    unknown_keys = sorted(str(key) for key in raw.keys() if key not in VALID_SMART_LIST_RULE_KEYS)
    if unknown_keys:
        raise ValueError(f"Unsupported smart list rule field(s): {', '.join(unknown_keys)}.")

    raw_scope = raw.get("scope", "all")
    if not isinstance(raw_scope, str) or raw_scope.strip().lower() not in VALID_SMART_LIST_SCOPES:
        raise ValueError("scope must be 'all', 'shortlist', or 'history'.")
    scope = raw_scope.strip().lower()

    raw_format = raw.get("book_format")
    book_format: str | None = None
    if raw_format is not None:
        if not isinstance(raw_format, str):
            raise ValueError("book_format must be 'print', 'ebook', 'audiobook', or null.")
        cleaned_format = raw_format.strip().lower()
        if cleaned_format:
            if cleaned_format not in VALID_SMART_LIST_FORMATS:
                raise ValueError("book_format must be 'print', 'ebook', 'audiobook', or null.")
            book_format = cleaned_format

    raw_owned = raw.get("owned")
    owned: bool | None = None
    if raw_owned is not None:
        if not isinstance(raw_owned, bool):
            raise ValueError("owned must be true, false, or null.")
        owned = raw_owned

    include_tags = _validate_smart_rule_tags(raw.get("include_tags"), "include_tags")
    exclude_tags = _validate_smart_rule_tags(raw.get("exclude_tags"), "exclude_tags")

    raw_min_rating = raw.get("min_rating")
    min_rating: float | None = None
    if raw_min_rating is not None and raw_min_rating != "":
        if isinstance(raw_min_rating, bool) or not isinstance(raw_min_rating, (int, float)):
            raise ValueError("min_rating must be a number between 0.5 and 5.0.")
        numeric_rating = float(raw_min_rating)
        if not math.isfinite(numeric_rating) or numeric_rating < 0.5 or numeric_rating > 5.0:
            raise ValueError("min_rating must be between 0.5 and 5.0.")
        min_rating = round(numeric_rating, 2)
    if scope == "shortlist" and min_rating is not None:
        raise ValueError(SMART_LIST_SHORTLIST_RATING_ERROR)

    year_min = _validate_smart_rule_year(raw.get("year_min"), "year_min")
    year_max = _validate_smart_rule_year(raw.get("year_max"), "year_max")
    if year_min is not None and year_max is not None and year_min > year_max:
        raise ValueError("year_min cannot be greater than year_max.")

    raw_sort = raw.get("sort", "recent")
    if not isinstance(raw_sort, str) or raw_sort.strip().lower() not in VALID_SMART_LIST_SORTS:
        raise ValueError(
            "sort must be one of 'title', 'author', 'recent', 'rating_high', or 'score_high'."
        )
    sort = raw_sort.strip().lower()

    return {
        "scope": scope,
        "book_format": book_format,
        "owned": owned,
        "include_tags": include_tags,
        "exclude_tags": exclude_tags,
        "min_rating": min_rating,
        "year_min": year_min,
        "year_max": year_max,
        "sort": sort,
    }


def parse_stored_smart_list_rules(raw: Any) -> dict[str, Any]:
    """Parse stored JSON rules safely, falling back to canonical defaults."""
    if isinstance(raw, dict):
        try:
            return validate_smart_list_rules(raw)
        except ValueError:
            return default_smart_list_rules()
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except (TypeError, json.JSONDecodeError):
            return default_smart_list_rules()
        if isinstance(parsed, dict):
            try:
                return validate_smart_list_rules(parsed)
            except ValueError:
                return default_smart_list_rules()
    return default_smart_list_rules()


def _extract_year_from_string(value: Any) -> int | None:
    if not isinstance(value, str):
        return None
    match = _YEAR_PREFIX_RE.match(value)
    if not match:
        return None
    year = int(match.group(1))
    if MIN_SMART_LIST_YEAR <= year <= MAX_SMART_LIST_YEAR:
        return year
    return None


def _matches_tag_rules(
    raw_tags: Any,
    include_keys: frozenset[str],
    exclude_keys: frozenset[str],
) -> bool:
    if not include_keys and not exclude_keys:
        return True
    book_tags = {tag.casefold() for tag in parse_stored_personal_tags(raw_tags)}
    if include_keys and not include_keys.issubset(book_tags):
        return False
    if exclude_keys and not exclude_keys.isdisjoint(book_tags):
        return False
    return True


def _serialize_smart_candidate(
    row: dict[str, Any],
    *,
    list_id: int,
    position: int,
) -> dict[str, Any]:
    cand_id = int(row["id"])
    isbn13 = str(row.get("isbn13") or "").strip() or None
    isbn10 = str(row.get("isbn10") or "").strip() or None
    isbn = isbn13 or isbn10
    book_format = str(row.get("book_format") or "").strip().lower() or None
    return {
        "id": cand_id * 2,
        "list_id": list_id,
        "book_type": "candidate",
        "candidate_id": cand_id,
        "read_id": None,
        "position": position,
        "note": "",
        "title": str(row.get("title") or ""),
        "author": str(row.get("author") or ""),
        "status": str(row.get("status") or ""),
        "rating": None,
        "read_at": None,
        "cover_url": str(row.get("cover_url") or ""),
        "isbn13": isbn13,
        "isbn10": isbn10,
        "isbn": isbn,
        "book_format": book_format,
        "publisher": normalize_publisher(row.get("publisher")),
        "imprint": normalize_imprint(row.get("imprint")),
        "created_at": str(row.get("created_at") or ""),
        "updated_at": str(row.get("updated_at") or ""),
    }


def _serialize_smart_read(
    row: dict[str, Any],
    *,
    list_id: int,
    position: int,
) -> dict[str, Any]:
    read_id = int(row["id"])
    raw_rating = row.get("rating")
    rating: int | float | None = None
    if raw_rating is not None:
        try:
            numeric = float(raw_rating)
            if numeric > 0:
                rating = int(numeric) if numeric.is_integer() else numeric
        except (TypeError, ValueError):
            rating = None
    raw_isbn = str(row.get("isbn") or "").strip()
    isbn13: str | None = None
    isbn10: str | None = None
    isbn: str | None = None
    if raw_isbn:
        parsed_13, parsed_10 = isbn_parts(raw_isbn)
        if not parsed_13 and not parsed_10:
            compact = normalize_isbn_identifier(raw_isbn)
            if len(compact) == 13:
                parsed_13 = compact
            elif len(compact) == 10:
                parsed_10 = compact
        isbn13 = parsed_13 or None
        isbn10 = parsed_10 or None
        isbn = isbn13 or isbn10 or raw_isbn
    book_format = str(row.get("book_format") or "").strip().lower() or None
    created_at = str(row.get("created_at") or "")
    return {
        "id": read_id * 2 + 1,
        "list_id": list_id,
        "book_type": "read",
        "candidate_id": None,
        "read_id": read_id,
        "position": position,
        "note": "",
        "title": str(row.get("title") or ""),
        "author": str(row.get("author") or ""),
        "status": "read",
        "rating": rating,
        "read_at": str(row.get("read_at") or "") or None,
        "cover_url": "",
        "isbn13": isbn13,
        "isbn10": isbn10,
        "isbn": isbn,
        "book_format": book_format,
        "publisher": normalize_publisher(row.get("publisher")),
        "imprint": normalize_imprint(row.get("imprint")),
        "created_at": created_at,
        "updated_at": created_at,
    }


def _smart_list_includes_shortlist(rules: Mapping[str, Any]) -> bool:
    """Return whether a smart list queries shortlist candidates."""
    scope = str(rules.get("scope") or "all")
    return scope in ("all", "shortlist") and rules.get("min_rating") is None


def _build_smart_list_read_identity_index(
    con: sqlite3.Connection,
) -> ReadIdentityIndex:
    """Build a ReadIdentityIndex from reads with verified work IDs and read candidate ISBNs."""
    from .ingestion import (
        load_verified_read_metadata_rows_in_connection,
        read_identity_rows_with_current_verified_work_ids,
    )
    from .quality import with_read_candidate_isbns

    read_rows = [dict(row) for row in con.execute("SELECT * FROM reads").fetchall()]
    if not read_rows:
        return ReadIdentityIndex.from_reads(())
    try:
        read_metadata_rows = load_verified_read_metadata_rows_in_connection(con)
    except sqlite3.OperationalError as exc:
        if "no such column" not in str(exc).casefold():
            raise
        read_metadata_rows = []
    projected_reads = read_identity_rows_with_current_verified_work_ids(
        read_rows, read_metadata_rows
    )
    index = ReadIdentityIndex.from_reads(projected_reads)
    return with_read_candidate_isbns(index, con)


def _smart_list_sources(
    rules: dict[str, Any],
) -> list[tuple[str, str, list[Any]]]:
    """Return (table, WHERE clause, parameters) for the rules SQL can apply."""
    scope = str(rules.get("scope") or "all")
    book_format = rules.get("book_format")
    owned = rules.get("owned")
    min_rating = rules.get("min_rating")

    def _shared_conditions(prefix: str = "") -> tuple[list[str], list[Any]]:
        where: list[str] = []
        params: list[Any] = []
        if book_format is not None:
            where.append(f"LOWER(TRIM(COALESCE({prefix}book_format, ''))) = ?")
            params.append(book_format)
        if owned is True:
            where.append(f"COALESCE({prefix}owned, 0) = 1")
        elif owned is False:
            where.append(f"COALESCE({prefix}owned, 0) = 0")
        return where, params

    sources: list[tuple[str, str, list[Any]]] = []
    if _smart_list_includes_shortlist(rules):
        cand_shared_where, cand_shared_params = _shared_conditions("c.")
        where = ["c.status IN (?, ?)", *cand_shared_where]
        params = [*SHORTLIST_CANDIDATE_STATUSES, *cand_shared_params]
        sources.append(("candidates", f"WHERE {' AND '.join(where)}", params))
    if scope in ("all", "history"):
        read_where, read_params = _shared_conditions()
        if min_rating is not None:
            read_where.append("rating IS NOT NULL AND rating >= ?")
            read_params.append(float(min_rating))
        clause = f"WHERE {' AND '.join(read_where)}" if read_where else ""
        sources.append(("reads", clause, read_params))
    return sources


def _query_smart_list_candidates_in_connection(
    con: sqlite3.Connection,
    where: str,
    params: list[Any],
    *,
    full_columns: bool,
) -> list[dict[str, Any]]:
    """Query shortlist candidates with optional candidate_quality identity columns."""
    if full_columns:
        base_columns = (
            "c.id, c.title, c.author, c.status, c.cover_url, c.isbn13, c.isbn10, "
            "c.book_format, c.publisher, c.imprint, c.tags, c.owned, c.score, c.release_date, c.date_kind, "
            "c.created_at, c.updated_at"
        )
    else:
        base_columns = (
            "c.id, c.title, c.author, c.status, c.isbn13, c.isbn10, "
            "c.tags, c.created_at, c.updated_at"
        )
    if _table_exists(con, "candidate_quality"):
        quality_projection = candidate_quality_identity_projection(con)
        sql = (
            f"SELECT {base_columns}, {quality_projection} "
            f"FROM candidates c "
            f"LEFT JOIN candidate_quality q ON q.candidate_id = c.id "
            f"{where}"
        )
    else:
        sql = f"SELECT {base_columns} FROM candidates c {where}"
    return [dict(row) for row in con.execute(sql, params).fetchall()]


def _filter_unread_smart_list_candidates(
    candidates: list[dict[str, Any]],
    include_keys: frozenset[str],
    exclude_keys: frozenset[str],
    read_identity_index: ReadIdentityIndex,
) -> list[tuple[dict[str, Any], set[tuple[str, ...]], set[tuple[str, ...]]]]:
    """Filter shortlist candidates by tag rules and exclude already-read works."""
    from .quality import _projected_verified_identity_row

    filtered: list[tuple[dict[str, Any], set[tuple[str, ...]], set[tuple[str, ...]]]] = []
    for cand in candidates:
        if not _matches_tag_rules(cand.get("tags"), include_keys, exclude_keys):
            continue
        projected = _projected_verified_identity_row(cand)
        exact_keys, prefix_keys = book_row_exact_and_prefix_match_keys(projected)
        if read_identity_index.matches(projected, candidate_keys=(exact_keys, prefix_keys)):
            continue
        filtered.append((cand, exact_keys, prefix_keys))
    return filtered


def _deduplicate_smart_list_candidates(
    entries: list[tuple[dict[str, Any], set[tuple[str, ...]], set[tuple[str, ...]]]],
) -> list[dict[str, Any]]:
    """Deduplicate unread shortlist candidates by work identity.

    Prefers ``saved`` over ``imported``, then newer timestamp, then lower ``id``.
    """
    if len(entries) <= 1:
        return [cand for cand, _exact, _prefix in entries]

    ordered = list(entries)
    ordered.sort(key=lambda item: int(item[0]["id"]))
    ordered.sort(
        key=lambda item: str(item[0].get("updated_at") or item[0].get("created_at") or ""),
        reverse=True,
    )
    ordered.sort(
        key=lambda item: 0
        if str(item[0].get("status") or "").strip().lower() == "saved"
        else 1
    )

    seen_works = WorkIdentityIndex()
    deduped: list[dict[str, Any]] = []
    for cand, exact_keys, prefix_keys in ordered:
        if seen_works.matches_keys(exact_keys, prefix_keys):
            continue
        seen_works.add_keys(exact_keys, prefix_keys)
        deduped.append(cand)
    return deduped


def _count_smart_list_items_in_connection(
    con: sqlite3.Connection,
    list_id: int,
    rules: dict[str, Any],
    *,
    read_identity_index: ReadIdentityIndex | None = None,
) -> int:
    """Count a smart list's books with the same filtering and deduplication as evaluation."""
    if rules.get("year_min") is not None or rules.get("year_max") is not None:
        return len(
            _evaluate_smart_list_items_in_connection(
                con,
                list_id,
                rules,
                read_identity_index=read_identity_index,
            )
        )
    include_keys = frozenset(tag.casefold() for tag in (rules.get("include_tags") or []))
    exclude_keys = frozenset(tag.casefold() for tag in (rules.get("exclude_tags") or []))
    total = 0
    for table, where, params in _smart_list_sources(rules):
        if table == "candidates":
            active_read_index = (
                read_identity_index
                if read_identity_index is not None
                else _build_smart_list_read_identity_index(con)
            )
            raw_candidates = _query_smart_list_candidates_in_connection(
                con, where, params, full_columns=False
            )
            unread_entries = _filter_unread_smart_list_candidates(
                raw_candidates, include_keys, exclude_keys, active_read_index
            )
            total += len(_deduplicate_smart_list_candidates(unread_entries))
        elif include_keys or exclude_keys:
            total += sum(
                _matches_tag_rules(row["tags"], include_keys, exclude_keys)
                for row in con.execute(f"SELECT tags FROM {table} {where}", params)
            )
        else:
            total += con.execute(
                f"SELECT COUNT(*) FROM {table} {where}", params
            ).fetchone()[0]
    return min(total, MAX_SMART_LIST_ITEMS)


def _evaluate_smart_list_items_in_connection(
    con: sqlite3.Connection,
    list_id: int,
    rules: dict[str, Any],
    *,
    read_identity_index: ReadIdentityIndex | None = None,
) -> list[dict[str, Any]]:
    """Dynamically evaluate smart list rules across shortlist candidates and reading history."""
    include_keys = frozenset(tag.casefold() for tag in (rules.get("include_tags") or []))
    exclude_keys = frozenset(tag.casefold() for tag in (rules.get("exclude_tags") or []))
    year_min = rules.get("year_min")
    year_max = rules.get("year_max")
    sort_by = str(rules.get("sort") or "recent")

    matched_candidate_entries: list[
        tuple[dict[str, Any], set[tuple[str, ...]], set[tuple[str, ...]]]
    ] = []
    matched_reads: list[dict[str, Any]] = []

    for table, where, params in _smart_list_sources(rules):
        if table == "candidates":
            active_read_index = (
                read_identity_index
                if read_identity_index is not None
                else _build_smart_list_read_identity_index(con)
            )
            raw_candidates = _query_smart_list_candidates_in_connection(
                con, where, params, full_columns=True
            )
            matched_candidate_entries = _filter_unread_smart_list_candidates(
                raw_candidates, include_keys, exclude_keys, active_read_index
            )
        else:
            columns = (
                "id, title, author, rating, read_at, isbn, book_format, "
                "tags, owned, openlibrary_work_id, created_at"
            )
            for row in con.execute(f"SELECT {columns} FROM {table} {where}", params):
                if _matches_tag_rules(row["tags"], include_keys, exclude_keys):
                    matched_reads.append(dict(row))

    if year_min is not None or year_max is not None:
        attach_publication_years(
            con,
            matched_reads,
            [cand for cand, _exact, _prefix in matched_candidate_entries],
        )
        filtered_candidate_entries: list[
            tuple[dict[str, Any], set[tuple[str, ...]], set[tuple[str, ...]]]
        ] = []
        for cand, exact_keys, prefix_keys in matched_candidate_entries:
            pub_year = cand.get("first_publication_year")
            if pub_year is None and str(cand.get("date_kind") or "").strip().lower() != "source":
                pub_year = _extract_year_from_string(cand.get("release_date"))
            if pub_year is None:
                continue
            if year_min is not None and pub_year < year_min:
                continue
            if year_max is not None and pub_year > year_max:
                continue
            filtered_candidate_entries.append((cand, exact_keys, prefix_keys))
        matched_candidate_entries = filtered_candidate_entries

        filtered_reads: list[dict[str, Any]] = []
        for read in matched_reads:
            pub_year = read.get("first_publication_year")
            if pub_year is None:
                continue
            if year_min is not None and pub_year < year_min:
                continue
            if year_max is not None and pub_year > year_max:
                continue
            filtered_reads.append(read)
        matched_reads = filtered_reads

    matched_candidates = _deduplicate_smart_list_candidates(matched_candidate_entries)

    entries: list[tuple[str, dict[str, Any]]] = [
        ("candidate", cand) for cand in matched_candidates
    ] + [("read", read) for read in matched_reads]

    def _entry_title(entry: tuple[str, dict[str, Any]]) -> str:
        return str(entry[1].get("title") or "").casefold()

    def _entry_author(entry: tuple[str, dict[str, Any]]) -> str:
        return str(entry[1].get("author") or "").casefold()

    def _entry_recent(entry: tuple[str, dict[str, Any]]) -> str:
        kind, row = entry
        if kind == "read":
            return str(row.get("read_at") or row.get("created_at") or "")
        return str(row.get("updated_at") or row.get("created_at") or "")

    def _entry_rating(entry: tuple[str, dict[str, Any]]) -> float | None:
        kind, row = entry
        if kind != "read" or row.get("rating") is None:
            return None
        try:
            numeric = float(row["rating"])
            return numeric if numeric > 0 else None
        except (TypeError, ValueError):
            return None

    def _entry_score(entry: tuple[str, dict[str, Any]]) -> float | None:
        kind, row = entry
        if kind != "candidate" or row.get("score") is None:
            return None
        try:
            return float(row["score"])
        except (TypeError, ValueError):
            return None

    if sort_by == "title":
        entries.sort(key=lambda e: (_entry_title(e), _entry_author(e), e[0], int(e[1]["id"])))
    elif sort_by == "author":
        entries.sort(key=lambda e: (_entry_author(e), _entry_title(e), e[0], int(e[1]["id"])))
    elif sort_by == "rating_high":
        entries.sort(
            key=lambda e: (
                _entry_rating(e) is None,
                -(_entry_rating(e) or 0.0),
                _entry_score(e) is None,
                -(_entry_score(e) or 0.0),
                _entry_title(e),
                int(e[1]["id"]),
            )
        )
    elif sort_by == "score_high":
        entries.sort(
            key=lambda e: (
                _entry_score(e) is None,
                -(_entry_score(e) or 0.0),
                _entry_rating(e) is None,
                -(_entry_rating(e) or 0.0),
                _entry_title(e),
                int(e[1]["id"]),
            )
        )
    else:
        # "recent": newest timestamp first, deterministic tie-breaking
        entries.sort(
            key=lambda e: (_entry_title(e), e[0], int(e[1]["id"])),
        )
        entries.sort(
            key=lambda e: _entry_recent(e),
            reverse=True,
        )

    capped = entries[:MAX_SMART_LIST_ITEMS]
    serialized: list[dict[str, Any]] = []
    for position, (kind, row) in enumerate(capped, start=1):
        if kind == "read":
            serialized.append(
                _serialize_smart_read(row, list_id=list_id, position=position)
            )
        else:
            serialized.append(
                _serialize_smart_candidate(row, list_id=list_id, position=position)
            )
    return serialized


def _assert_manual_list_in_connection(con: sqlite3.Connection, list_id: int) -> None:
    row = con.execute(
        "SELECT id, list_kind FROM custom_lists WHERE id=?",
        (list_id,),
    ).fetchone()
    if not row:
        raise CustomListNotFoundError("Custom list not found.")
    if str(row["list_kind"] or "manual") == "smart":
        raise ValueError(SMART_LIST_MUTATION_ERROR)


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
    *,
    item_count: int | None = None,
    rules: dict[str, Any] | None = None,
) -> dict[str, Any]:
    list_kind = str(row["list_kind"] or "manual")
    return {
        "id": int(row["id"]),
        "name": str(row["name"] or ""),
        "description": str(row["description"] or ""),
        "list_kind": list_kind,
        "rules": rules if list_kind == "smart" else None,
        "item_count": len(members) if item_count is None else item_count,
        "members": members,
        "created_at": str(row["created_at"] or ""),
        "updated_at": str(row["updated_at"] or ""),
    }


def list_custom_lists_in_connection(con: sqlite3.Connection) -> list[dict[str, Any]]:
    """Return all custom lists for the active profile with lightweight member summaries."""
    if not _table_exists(con, "custom_lists"):
        return []
    list_rows = con.execute(
        "SELECT id, name, description, list_kind, rules_json, created_at, updated_at "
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
    summaries: list[dict[str, Any]] = []
    shared_read_identity_index: ReadIdentityIndex | None = None
    for row in list_rows:
        lid = int(row["id"])
        list_kind = str(row["list_kind"] or "manual")
        if list_kind == "smart":
            rules = parse_stored_smart_list_rules(row["rules_json"])
            if _smart_list_includes_shortlist(rules) and shared_read_identity_index is None:
                shared_read_identity_index = _build_smart_list_read_identity_index(con)
            summaries.append(
                _serialize_list_summary(
                    row,
                    [],
                    item_count=_count_smart_list_items_in_connection(
                        con,
                        lid,
                        rules,
                        read_identity_index=shared_read_identity_index,
                    ),
                    rules=rules,
                )
            )
        else:
            summaries.append(
                _serialize_list_summary(row, members_by_list.get(lid, []))
            )
    return summaries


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
    raw_publisher = (
        row["read_publisher"] if is_read else row["candidate_publisher"]
    )
    raw_imprint = (
        row["read_imprint"] if is_read else row["candidate_imprint"]
    )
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
        "publisher": normalize_publisher(raw_publisher),
        "imprint": normalize_imprint(raw_imprint),
        "created_at": str(row["created_at"] or ""),
        "updated_at": str(row["updated_at"] or ""),
    }


def get_custom_list_detail_in_connection(
    con: sqlite3.Connection, list_id: int
) -> dict[str, Any]:
    """Return a single custom list with its ordered items and joined book metadata."""
    list_row = con.execute(
        "SELECT id, name, description, list_kind, rules_json, created_at, updated_at "
        "FROM custom_lists WHERE id=?",
        (list_id,),
    ).fetchone()
    if not list_row:
        raise CustomListNotFoundError("Custom list not found.")
    list_kind = str(list_row["list_kind"] or "manual")
    rules: dict[str, Any] | None = None
    if list_kind == "smart":
        rules = parse_stored_smart_list_rules(list_row["rules_json"])
        items = _evaluate_smart_list_items_in_connection(con, list_id, rules)
    else:
        item_rows = con.execute(
            "SELECT i.id, i.list_id, i.candidate_id, i.read_id, i.position, i.note, "
            "i.created_at, i.updated_at, "
            "c.title AS candidate_title, c.author AS candidate_author, "
            "c.status AS candidate_status, c.cover_url AS candidate_cover_url, "
            "c.isbn13 AS candidate_isbn13, c.isbn10 AS candidate_isbn10, "
            "c.book_format AS candidate_book_format, "
            "c.publisher AS candidate_publisher, c.imprint AS candidate_imprint, "
            "r.title AS read_title, r.author AS read_author, "
            "r.rating AS read_rating, r.read_at AS read_at, "
            "r.isbn AS read_isbn, r.book_format AS read_book_format, "
            "r.publisher AS read_publisher, r.imprint AS read_imprint "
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
        "list_kind": list_kind,
        "rules": rules,
        "item_count": len(items),
        "items": items,
        "created_at": str(list_row["created_at"] or ""),
        "updated_at": str(list_row["updated_at"] or ""),
    }


def create_custom_list_in_connection(
    con: sqlite3.Connection,
    name: Any,
    description: Any = "",
    *,
    list_kind: Any = "manual",
    rules: Any = None,
) -> dict[str, Any]:
    """Create a new manual or smart custom list after validating name and rules."""
    clean_name = validate_list_name(name)
    clean_description = validate_list_description(description)
    clean_kind = validate_list_kind(list_kind)
    rules_json: str | None = None
    if clean_kind == "smart":
        clean_rules = validate_smart_list_rules(rules)
        rules_json = json.dumps(clean_rules, separators=(",", ":"), sort_keys=True)
    elif rules is not None:
        raise ValueError(SMART_LIST_MANUAL_RULES_ERROR)
    existing = con.execute(
        "SELECT id FROM custom_lists WHERE name = ? COLLATE NOCASE",
        (clean_name,),
    ).fetchone()
    if existing:
        raise ValueError(LIST_NAME_DUPLICATE_ERROR)
    cursor = con.execute(
        "INSERT INTO custom_lists (name, description, list_kind, rules_json) "
        "VALUES (?, ?, ?, ?)",
        (clean_name, clean_description, clean_kind, rules_json),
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
    list_kind: Any = None,
    list_kind_provided: bool = False,
    rules: Any = None,
    rules_provided: bool = False,
) -> dict[str, Any]:
    """Rename, update description, and/or update smart rules of an existing custom list."""
    existing = con.execute(
        "SELECT id, name, description, list_kind, rules_json FROM custom_lists WHERE id=?",
        (list_id,),
    ).fetchone()
    if not existing:
        raise CustomListNotFoundError("Custom list not found.")
    existing_kind = str(existing["list_kind"] or "manual")
    next_name = (
        validate_list_name(name) if name_provided else str(existing["name"] or "")
    )
    next_description = (
        validate_list_description(description)
        if description_provided
        else str(existing["description"] or "")
    )
    next_kind = validate_list_kind(list_kind) if list_kind_provided else existing_kind
    if next_kind != existing_kind:
        if next_kind == "smart":
            item_count_row = con.execute(
                "SELECT COUNT(*) AS cnt FROM custom_list_items WHERE list_id=?",
                (list_id,),
            ).fetchone()
            if item_count_row and int(item_count_row["cnt"]) > 0:
                raise ValueError(
                    "Cannot convert a non-empty manual list into a smart list."
                )
    next_rules_json: str | None = existing["rules_json"]
    if next_kind == "smart":
        if rules_provided or existing_kind != "smart":
            clean_rules = validate_smart_list_rules(rules)
            next_rules_json = json.dumps(
                clean_rules, separators=(",", ":"), sort_keys=True
            )
    else:
        if rules_provided and rules is not None:
            raise ValueError(SMART_LIST_MANUAL_RULES_ERROR)
        next_rules_json = None
    if name_provided:
        conflict = con.execute(
            "SELECT id FROM custom_lists WHERE name = ? COLLATE NOCASE AND id != ?",
            (next_name, list_id),
        ).fetchone()
        if conflict:
            raise ValueError(LIST_NAME_DUPLICATE_ERROR)
    con.execute(
        "UPDATE custom_lists SET name=?, description=?, list_kind=?, rules_json=?, "
        "updated_at=CURRENT_TIMESTAMP WHERE id=?",
        (next_name, next_description, next_kind, next_rules_json, list_id),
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
    _assert_manual_list_in_connection(con, list_id)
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

    _assert_manual_list_in_connection(con, list_id)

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
    _assert_manual_list_in_connection(con, list_id)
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
    _assert_manual_list_in_connection(con, list_id)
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


def collect_smart_list_tags_in_connection(
    con: sqlite3.Connection,
) -> list[list[str]]:
    """Return deduplicated personal tag lists referenced by each smart list."""
    if not _table_exists(con, "custom_lists"):
        return []
    rows = con.execute(
        "SELECT rules_json FROM custom_lists WHERE list_kind = 'smart'"
    ).fetchall()
    per_list_tags: list[list[str]] = []
    for row in rows:
        raw_rules = (
            row["rules_json"]
            if isinstance(row, (sqlite3.Row, Mapping))
            else row[0]
        )
        rules = parse_stored_smart_list_rules(raw_rules)
        include_tags = list(rules.get("include_tags") or [])
        exclude_tags = list(rules.get("exclude_tags") or [])
        if not include_tags and not exclude_tags:
            continue
        seen_keys: set[str] = set()
        unique_tags: list[str] = []
        for tag_value in (*include_tags, *exclude_tags):
            tag_key = tag_value.casefold()
            if tag_key in seen_keys:
                continue
            seen_keys.add(tag_key)
            unique_tags.append(tag_value)
        if unique_tags:
            per_list_tags.append(unique_tags)
    return per_list_tags


def rename_personal_tag_in_smart_lists_in_connection(
    con: sqlite3.Connection,
    from_tag: str,
    to_tag: str,
) -> int:
    """Rename or merge a personal tag inside smart list include_tags and exclude_tags."""
    if not _table_exists(con, "custom_lists"):
        return 0
    rows = con.execute(
        "SELECT id, rules_json FROM custom_lists WHERE list_kind = 'smart'"
    ).fetchall()
    updated_count = 0
    for row in rows:
        is_mapped = isinstance(row, (sqlite3.Row, Mapping))
        list_id = int(row["id"] if is_mapped else row[0])
        raw_rules = row["rules_json"] if is_mapped else row[1]
        rules = parse_stored_smart_list_rules(raw_rules)
        current_include = list(rules.get("include_tags") or [])
        current_exclude = list(rules.get("exclude_tags") or [])
        if not current_include and not current_exclude:
            continue
        next_include, include_changed = replace_personal_tag(
            current_include, from_tag, to_tag
        )
        next_exclude_raw, exclude_changed = replace_personal_tag(
            current_exclude, from_tag, to_tag
        )
        if not include_changed and not exclude_changed:
            continue
        included_keys = {item.casefold() for item in next_include}
        next_exclude = [
            item for item in next_exclude_raw if item.casefold() not in included_keys
        ]
        updated_rules = validate_smart_list_rules(
            {
                **rules,
                "include_tags": next_include,
                "exclude_tags": next_exclude,
            }
        )
        con.execute(
            "UPDATE custom_lists SET rules_json=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (
                json.dumps(updated_rules, separators=(",", ":"), sort_keys=True),
                list_id,
            ),
        )
        updated_count += 1
    return updated_count


def delete_personal_tag_in_smart_lists_in_connection(
    con: sqlite3.Connection,
    tag: str,
) -> int:
    """Remove a personal tag from smart list include_tags and exclude_tags."""
    if not _table_exists(con, "custom_lists"):
        return 0
    rows = con.execute(
        "SELECT id, rules_json FROM custom_lists WHERE list_kind = 'smart'"
    ).fetchall()
    updated_count = 0
    for row in rows:
        is_mapped = isinstance(row, (sqlite3.Row, Mapping))
        list_id = int(row["id"] if is_mapped else row[0])
        raw_rules = row["rules_json"] if is_mapped else row[1]
        rules = parse_stored_smart_list_rules(raw_rules)
        current_include = list(rules.get("include_tags") or [])
        current_exclude = list(rules.get("exclude_tags") or [])
        if not current_include and not current_exclude:
            continue
        next_include, include_changed = remove_personal_tag(current_include, tag)
        next_exclude, exclude_changed = remove_personal_tag(current_exclude, tag)
        if not include_changed and not exclude_changed:
            continue
        updated_rules = validate_smart_list_rules(
            {
                **rules,
                "include_tags": next_include,
                "exclude_tags": next_exclude,
            }
        )
        con.execute(
            "UPDATE custom_lists SET rules_json=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (
                json.dumps(updated_rules, separators=(",", ":"), sort_keys=True),
                list_id,
            ),
        )
        updated_count += 1
    return updated_count
