"""Single-book reading challenges and prompt tracking backed by SQLite."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .database import (
    candidate_defer_return_sql,
    candidate_on_shortlist_sql,
    connect,
    is_on_shortlist,
    transaction,
    validate_reading_goal_year,
)
from .identity import ReadIdentityIndex
from .ingestion import (
    load_verified_read_metadata_rows_in_connection,
    read_identity_rows_with_current_verified_work_ids,
)
from .isbn import canonical_isbn
from .openlibrary_author_backlist import normalize_ol_work_id
from .quality import _projected_verified_identity_row, _quality_identity_projection

MAX_CHALLENGE_TITLE_LENGTH = 120
MAX_CHALLENGE_DESCRIPTION_LENGTH = 500
MAX_PROMPT_TITLE_LENGTH = 200
MAX_TARGET_AUTHOR_LENGTH = 200
MAX_TARGET_ISBN_LENGTH = 32
MAX_TARGET_WORK_ID_LENGTH = 64
MAX_PROMPTS_PER_CHALLENGE = 200
VALID_LAYOUT_MODES = ("list", "bingo", "checklist")
VALID_BINGO_GRID_SIZES = (3, 4, 5)

_CHECKLIST_DASH_TOKENS = frozenset({"-", "–", "—"})


@dataclass(slots=True)
class _ChecklistMatchContext:
    read_index: ReadIdentityIndex
    candidate_index: ReadIdentityIndex
    owned_read_ids: set[int]
    owned_candidate_ids: set[int]


class ChallengeNotFoundError(LookupError):
    """Raised when a requested reading challenge does not exist."""


class ChallengePromptNotFoundError(LookupError):
    """Raised when a requested reading challenge prompt does not exist."""


def _validate_challenge_title(raw: object) -> str:
    if not isinstance(raw, str):
        raise ValueError("Challenge title is required.")
    title = " ".join(raw.split())
    if not title:
        raise ValueError("Challenge title is required.")
    if len(title) > MAX_CHALLENGE_TITLE_LENGTH:
        raise ValueError(
            f"Challenge title must be {MAX_CHALLENGE_TITLE_LENGTH} characters or fewer."
        )
    return title


def _validate_challenge_year(raw: object) -> str | None:
    if raw is None:
        return None
    if isinstance(raw, str):
        trimmed = raw.strip()
        if not trimmed:
            return None
        return validate_reading_goal_year(trimmed)
    return validate_reading_goal_year(raw)


def _validate_challenge_description(raw: object) -> str:
    if raw is None:
        return ""
    if not isinstance(raw, str):
        raise ValueError("Challenge description must be text.")
    text = raw.strip()
    if len(text) > MAX_CHALLENGE_DESCRIPTION_LENGTH:
        raise ValueError(
            f"Challenge description must be {MAX_CHALLENGE_DESCRIPTION_LENGTH} characters or fewer."
        )
    return text


def _validate_prompt_title(raw: object) -> str:
    if not isinstance(raw, str):
        raise ValueError("Prompt title is required.")
    title = " ".join(raw.split())
    if not title:
        raise ValueError("Prompt title is required.")
    if len(title) > MAX_PROMPT_TITLE_LENGTH:
        raise ValueError(
            f"Prompt title must be {MAX_PROMPT_TITLE_LENGTH} characters or fewer."
        )
    return title


def _validate_optional_positive_int(raw: object, *, label: str) -> int | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool):
        raise ValueError(f"{label} must be a positive integer.")
    if isinstance(raw, int):
        value = raw
    elif isinstance(raw, str):
        trimmed = raw.strip()
        if not trimmed:
            return None
        if not trimmed.isascii() or not trimmed.isdigit():
            raise ValueError(f"{label} must be a positive integer.")
        value = int(trimmed)
    else:
        raise ValueError(f"{label} must be a positive integer.")
    if value <= 0:
        raise ValueError(f"{label} must be a positive integer.")
    return value


def _validate_layout_mode(raw: object) -> str:
    if raw is None or raw == "":
        return "list"
    if not isinstance(raw, str):
        raise ValueError("Layout mode must be 'list', 'bingo', or 'checklist'.")
    normalized = raw.strip().lower()
    if not normalized:
        return "list"
    if normalized not in VALID_LAYOUT_MODES:
        raise ValueError("Layout mode must be 'list', 'bingo', or 'checklist'.")
    return normalized


def parse_checklist_book_line(raw: str) -> tuple[str, str | None]:
    """Parse a pasted checklist line ('Title | Author', 'Title - Author', or 'Title by Author')."""
    tokens = raw.split()
    if not tokens:
        return "", None
    text = " ".join(tokens)
    if "|" in text:
        left, right = text.split("|", 1)
        left_clean = left.strip()
        right_clean = right.strip()
        if left_clean and right_clean:
            return left_clean, right_clean
    for idx in range(len(tokens) - 2, 0, -1):
        if tokens[idx] in _CHECKLIST_DASH_TOKENS:
            return " ".join(tokens[:idx]), " ".join(tokens[idx + 1 :])
    for idx in range(len(tokens) - 2, 0, -1):
        if tokens[idx].lower() == "by":
            return " ".join(tokens[:idx]), " ".join(tokens[idx + 1 :])
    return text, None


def _validate_optional_target_title(raw: object) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise ValueError("Target title must be text.")
    cleaned = " ".join(raw.split())
    if not cleaned:
        return None
    if len(cleaned) > MAX_PROMPT_TITLE_LENGTH:
        raise ValueError(
            f"Target title must be {MAX_PROMPT_TITLE_LENGTH} characters or fewer."
        )
    return cleaned


def _validate_optional_target_author(raw: object) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise ValueError("Target author must be text.")
    cleaned = " ".join(raw.split())
    if not cleaned:
        return None
    if len(cleaned) > MAX_TARGET_AUTHOR_LENGTH:
        raise ValueError(
            f"Target author must be {MAX_TARGET_AUTHOR_LENGTH} characters or fewer."
        )
    return cleaned


def _validate_optional_target_isbn(raw: object) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise ValueError("Target ISBN must be text.")
    cleaned = raw.strip()
    if not cleaned:
        return None
    normalized = canonical_isbn(cleaned) or cleaned
    if len(normalized) > MAX_TARGET_ISBN_LENGTH:
        raise ValueError(
            f"Target ISBN must be {MAX_TARGET_ISBN_LENGTH} characters or fewer."
        )
    return normalized


def _validate_optional_target_work_id(raw: object) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise ValueError("Target work ID must be text.")
    cleaned = raw.strip()
    if not cleaned:
        return None
    normalized = normalize_ol_work_id(cleaned) or cleaned
    if len(normalized) > MAX_TARGET_WORK_ID_LENGTH:
        raise ValueError(
            f"Target work ID must be {MAX_TARGET_WORK_ID_LENGTH} characters or fewer."
        )
    return normalized


def _normalize_checklist_prompt_entry(
    raw_prompt: object,
    *,
    layout_mode: str,
) -> tuple[str, str | None, str | None, str | None, str | None] | None:
    """Return (title, target_title, target_author, target_isbn, target_work_id) or None if blank."""
    if isinstance(raw_prompt, Mapping):
        raw_title = raw_prompt.get("title")
        raw_target_title = raw_prompt.get("target_title")
        raw_target_author = raw_prompt.get("target_author")
        raw_target_isbn = raw_prompt.get("target_isbn")
        raw_target_work_id = raw_prompt.get("target_work_id")

        target_title = _validate_optional_target_title(raw_target_title)
        target_author = _validate_optional_target_author(raw_target_author)
        target_isbn = _validate_optional_target_isbn(raw_target_isbn)
        target_work_id = _validate_optional_target_work_id(raw_target_work_id)

        if raw_title is None or (isinstance(raw_title, str) and not raw_title.strip()):
            if target_title is None:
                return None
            prompt_title = _validate_prompt_title(target_title)
        else:
            prompt_title = _validate_prompt_title(raw_title)

        if layout_mode == "checklist" and target_title is None:
            parsed_title, parsed_author = parse_checklist_book_line(prompt_title)
            prompt_title = _validate_prompt_title(parsed_title)
            target_title = prompt_title
            if target_author is None and parsed_author:
                target_author = _validate_optional_target_author(parsed_author)

        return prompt_title, target_title, target_author, target_isbn, target_work_id

    if isinstance(raw_prompt, str) and not raw_prompt.strip():
        return None
    prompt_title = _validate_prompt_title(raw_prompt)
    if layout_mode == "checklist":
        parsed_title, parsed_author = parse_checklist_book_line(prompt_title)
        clean_target_title = _validate_prompt_title(parsed_title)
        clean_target_author = (
            _validate_optional_target_author(parsed_author) if parsed_author else None
        )
        return clean_target_title, clean_target_title, clean_target_author, None, None
    return prompt_title, None, None, None, None


def _validate_grid_size(raw: object, *, layout_mode: str) -> int | None:
    if layout_mode != "bingo":
        return None
    if raw is None or raw == "":
        return 5
    if isinstance(raw, bool):
        raise ValueError("Bingo grid size must be 3, 4, or 5.")
    if isinstance(raw, int):
        value = raw
    elif isinstance(raw, str):
        trimmed = raw.strip()
        if not trimmed:
            return 5
        if not trimmed.isascii() or not trimmed.isdigit():
            raise ValueError("Bingo grid size must be 3, 4, or 5.")
        value = int(trimmed)
    else:
        raise ValueError("Bingo grid size must be 3, 4, or 5.")
    if value not in VALID_BINGO_GRID_SIZES:
        raise ValueError("Bingo grid size must be 3, 4, or 5.")
    return value


def _validate_bool_flag(raw: object, *, label: str, default: bool = False) -> bool:
    if raw is None or raw == "":
        return default
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, int) and raw in (0, 1):
        return bool(raw)
    if isinstance(raw, str):
        lowered = raw.strip().lower()
        if lowered in ("1", "true", "yes", "on"):
            return True
        if lowered in ("0", "false", "no", "off"):
            return False
    raise ValueError(f"{label} must be a boolean.")


def _validate_free_center(
    raw: object,
    *,
    layout_mode: str,
    grid_size: int | None,
) -> bool:
    if layout_mode != "bingo" or grid_size is None or grid_size % 2 == 0:
        return False
    return _validate_bool_flag(raw, label="Free center", default=False)


def _compute_bingo_summary(
    prompts: Sequence[dict[str, Any]],
    grid_size: int,
) -> dict[str, Any]:
    total_cells = grid_size * grid_size
    completed_by_pos: dict[int, bool] = {}
    for prompt in prompts:
        pos = int(prompt["position"])
        if 0 <= pos < total_cells:
            completed_by_pos[pos] = bool(prompt["completed"])

    completed_rows: list[int] = []
    for row in range(grid_size):
        if all(completed_by_pos.get(row * grid_size + col, False) for col in range(grid_size)):
            completed_rows.append(row)

    completed_cols: list[int] = []
    for col in range(grid_size):
        if all(completed_by_pos.get(row * grid_size + col, False) for row in range(grid_size)):
            completed_cols.append(col)

    main_diagonal = all(
        completed_by_pos.get(idx * grid_size + idx, False) for idx in range(grid_size)
    )
    anti_diagonal = all(
        completed_by_pos.get(idx * grid_size + (grid_size - 1 - idx), False)
        for idx in range(grid_size)
    )
    total_bingos = (
        len(completed_rows)
        + len(completed_cols)
        + (1 if main_diagonal else 0)
        + (1 if anti_diagonal else 0)
    )
    blackout = total_cells > 0 and all(
        completed_by_pos.get(pos, False) for pos in range(total_cells)
    )
    return {
        "grid_size": grid_size,
        "completed_rows": completed_rows,
        "completed_cols": completed_cols,
        "main_diagonal": main_diagonal,
        "anti_diagonal": anti_diagonal,
        "total_bingos": total_bingos,
        "blackout": blackout,
    }


def _compute_duplicate_books(
    prompts: Sequence[dict[str, Any]],
) -> tuple[list[int], list[int]]:
    candidate_counts: dict[int, int] = {}
    read_counts: dict[int, int] = {}
    for prompt in prompts:
        cid = prompt.get("candidate_id")
        if isinstance(cid, int) and cid > 0:
            candidate_counts[cid] = candidate_counts.get(cid, 0) + 1
        rid = prompt.get("read_id")
        if isinstance(rid, int) and rid > 0:
            read_counts[rid] = read_counts.get(rid, 0) + 1
    duplicate_candidate_ids = sorted(cid for cid, cnt in candidate_counts.items() if cnt > 1)
    duplicate_read_ids = sorted(rid for rid, cnt in read_counts.items() if cnt > 1)
    return duplicate_candidate_ids, duplicate_read_ids


def _tables_exist(con: sqlite3.Connection) -> bool:
    row = con.execute(
        "SELECT COUNT(*) AS cnt FROM sqlite_master "
        "WHERE type='table' AND name IN ('reading_challenges', 'reading_challenge_prompts')"
    ).fetchone()
    return bool(row and int(row["cnt"]) == 2)


def fetch_active_challenge_prompts_by_candidate_ids(
    con: sqlite3.Connection,
    candidate_ids: Sequence[int],
) -> dict[int, list[dict[str, Any]]]:
    """Return active (non-archived) prompt assignments keyed by candidate_id."""

    unique_ids = list(
        dict.fromkeys(
            int(cid)
            for cid in candidate_ids
            if isinstance(cid, int) and not isinstance(cid, bool) and cid > 0
        )
    )
    if not unique_ids or not _tables_exist(con):
        return {}
    by_candidate: dict[int, list[dict[str, Any]]] = {}
    batch_size = 500
    for start in range(0, len(unique_ids), batch_size):
        chunk = unique_ids[start : start + batch_size]
        placeholders = ",".join("?" for _ in chunk)
        rows = con.execute(
            f"SELECT p.id AS prompt_id, p.challenge_id, p.candidate_id, "
            f"p.title AS prompt_title, c.title AS challenge_title "
            f"FROM reading_challenge_prompts p "
            f"JOIN reading_challenges c ON c.id = p.challenge_id "
            f"WHERE c.archived = 0 AND p.candidate_id IN ({placeholders}) "
            f"ORDER BY c.id ASC, p.position ASC, p.id ASC",
            chunk,
        ).fetchall()
        for row in rows:
            cid = row["candidate_id"]
            if cid is None:
                continue
            by_candidate.setdefault(int(cid), []).append(
                {
                    "prompt_id": int(row["prompt_id"]),
                    "challenge_id": int(row["challenge_id"]),
                    "challenge_title": str(row["challenge_title"] or ""),
                    "prompt_title": str(row["prompt_title"] or ""),
                }
            )
    return by_candidate


def _build_checklist_match_context(con: sqlite3.Connection) -> _ChecklistMatchContext:
    """Build ReadIdentityIndex over reads and active candidates once per list call."""
    raw_read_rows = [
        dict(item)
        for item in con.execute(
            "SELECT r.id, r.title, r.author, "
            "COALESCE(r.additional_authors, '') AS additional_authors, "
            "r.isbn, r.rating, r.read_at, r.owned, "
            "COALESCE(r.openlibrary_work_id, '') AS openlibrary_work_id "
            "FROM reads r "
            "ORDER BY r.id ASC"
        ).fetchall()
    ]
    if raw_read_rows:
        try:
            read_metadata_rows = load_verified_read_metadata_rows_in_connection(con)
        except sqlite3.OperationalError as exc:
            if "no such column" not in str(exc).casefold():
                raise
            read_metadata_rows = []
        read_rows = read_identity_rows_with_current_verified_work_ids(
            raw_read_rows, read_metadata_rows
        )
    else:
        read_rows = []

    quality_projection = _quality_identity_projection(con)
    shortlist_predicate = candidate_on_shortlist_sql(con, "c")
    candidate_rows = [
        _projected_verified_identity_row(dict(item))
        for item in con.execute(
            "SELECT c.id, c.title, c.author, c.status, c.isbn13, c.isbn10, c.owned, "
            f"{quality_projection} "
            "FROM candidates c "
            "LEFT JOIN candidate_quality q ON q.candidate_id = c.id "
            f"WHERE {shortlist_predicate} "
            "ORDER BY c.id ASC"
        ).fetchall()
    ]
    owned_read_ids = {int(r["id"]) for r in read_rows if bool(r.get("owned"))}
    owned_candidate_ids = {int(c["id"]) for c in candidate_rows if bool(c.get("owned"))}

    copies_table = con.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='book_copies'"
    ).fetchone()
    if copies_table is not None:
        for copy_row in con.execute(
            "SELECT read_id, candidate_id FROM book_copies "
            "WHERE disposition_status IS NULL "
            "AND (read_id IS NOT NULL OR candidate_id IS NOT NULL)"
        ).fetchall():
            if copy_row["read_id"] is not None:
                owned_read_ids.add(int(copy_row["read_id"]))
            if copy_row["candidate_id"] is not None:
                owned_candidate_ids.add(int(copy_row["candidate_id"]))

    return _ChecklistMatchContext(
        read_index=ReadIdentityIndex.from_reads(read_rows, retain_rows=True),
        candidate_index=ReadIdentityIndex.from_reads(candidate_rows, retain_rows=True),
        owned_read_ids=owned_read_ids,
        owned_candidate_ids=owned_candidate_ids,
    )


def _serialize_prompt_row(
    row: sqlite3.Row,
    *,
    layout_mode: str = "list",
    grid_size: int | None = None,
    checklist_ctx: _ChecklistMatchContext | None = None,
) -> dict[str, Any]:
    raw_candidate_id = row["candidate_id"]
    raw_read_id = row["read_id"]
    candidate_status = str(row["candidate_status"] or "")
    candidate_defer_return_status = (
        row["candidate_defer_return_status"]
        if "candidate_defer_return_status" in row.keys()
        else None
    )
    has_active_shortlist_candidate = (
        raw_candidate_id is not None
        and row["candidate_title"] is not None
        and is_on_shortlist(candidate_status, candidate_defer_return_status)
    )
    candidate_id = int(raw_candidate_id) if has_active_shortlist_candidate else None
    read_id = (
        int(raw_read_id)
        if raw_read_id is not None and row["read_title"] is not None
        else None
    )
    is_free_space = bool(row["is_free_space"])
    position = int(row["position"] or 0)
    grid_row: int | None = None
    grid_col: int | None = None
    if grid_size in VALID_BINGO_GRID_SIZES and 0 <= position < grid_size * grid_size:
        grid_row = position // grid_size
        grid_col = position % grid_size

    target_title = str(row["target_title"]).strip() if row["target_title"] else None
    target_author = str(row["target_author"]).strip() if row["target_author"] else None
    target_isbn = str(row["target_isbn"]).strip() if row["target_isbn"] else None
    target_work_id = str(row["target_work_id"]).strip() if row["target_work_id"] else None

    planned_book = (
        {
            "id": candidate_id,
            "title": str(row["candidate_title"] or ""),
            "author": str(row["candidate_author"] or ""),
            "status": candidate_status,
        }
        if candidate_id is not None
        else None
    )
    completed_book = (
        {
            "id": read_id,
            "title": str(row["read_title"] or ""),
            "author": str(row["read_author"] or ""),
            "rating": row["read_rating"],
            "read_at": row["read_at"],
        }
        if read_id is not None
        else None
    )

    owned = False
    match_source: str | None = None

    if layout_mode == "checklist":
        if read_id is not None:
            completed = True
            status = "completed"
            match_source = "manual"
            if checklist_ctx is not None:
                owned = read_id in checklist_ctx.owned_read_ids
            else:
                owned = bool(row["read_owned"])
        elif candidate_id is not None:
            completed = False
            status = "planned"
            match_source = "manual"
            if checklist_ctx is not None:
                owned = candidate_id in checklist_ctx.owned_candidate_ids
            else:
                owned = bool(row["candidate_owned"])
        else:
            matched_reads: list[object] = []
            matched_candidates: list[object] = []
            if checklist_ctx is not None:
                probe_isbn = target_isbn or ""
                probe = {
                    "title": target_title or str(row["title"] or ""),
                    "author": target_author or "",
                    "isbn": probe_isbn,
                    "isbn13": probe_isbn if len(probe_isbn) == 13 else "",
                    "isbn10": probe_isbn if len(probe_isbn) == 10 else "",
                    "openlibrary_work_id": target_work_id or "",
                }
                matched_reads = checklist_ctx.read_index.matching_rows(probe)
                matched_candidates = checklist_ctx.candidate_index.matching_rows(probe)
                owned = any(
                    isinstance(m, Mapping) and int(m["id"]) in checklist_ctx.owned_read_ids
                    for m in matched_reads
                ) or any(
                    isinstance(m, Mapping)
                    and int(m["id"]) in checklist_ctx.owned_candidate_ids
                    for m in matched_candidates
                )
            first_read = (
                matched_reads[0]
                if matched_reads and isinstance(matched_reads[0], Mapping)
                else None
            )
            first_candidate = (
                matched_candidates[0]
                if matched_candidates and isinstance(matched_candidates[0], Mapping)
                else None
            )
            if first_read is not None:
                completed = True
                status = "completed"
                match_source = "auto"
                completed_book = {
                    "id": int(first_read["id"]),
                    "title": str(first_read.get("title") or ""),
                    "author": str(first_read.get("author") or ""),
                    "rating": first_read.get("rating"),
                    "read_at": first_read.get("read_at"),
                }
            elif first_candidate is not None:
                completed = False
                status = "planned"
                match_source = "auto"
                planned_book = {
                    "id": int(first_candidate["id"]),
                    "title": str(first_candidate.get("title") or ""),
                    "author": str(first_candidate.get("author") or ""),
                    "status": str(first_candidate.get("status") or "saved"),
                }
            else:
                completed = False
                status = "missing"
                match_source = None
    else:
        completed = read_id is not None or is_free_space
        status = "completed" if completed else ("planned" if candidate_id is not None else "open")
        if read_id is not None or candidate_id is not None:
            match_source = "manual"
        owned = bool(
            (read_id is not None and row["read_owned"])
            or (candidate_id is not None and row["candidate_owned"])
        )

    return {
        "id": int(row["id"]),
        "challenge_id": int(row["challenge_id"]),
        "title": str(row["title"] or ""),
        "target_title": target_title,
        "target_author": target_author,
        "target_isbn": target_isbn,
        "target_work_id": target_work_id,
        "position": position,
        "row": grid_row,
        "col": grid_col,
        "is_free_space": is_free_space,
        "is_duplicate_book": False,
        "candidate_id": candidate_id,
        "read_id": read_id,
        "status": status,
        "completed": completed,
        "owned": owned,
        "match_source": match_source,
        "planned_book": planned_book,
        "completed_book": completed_book,
        "created_at": str(row["created_at"] or ""),
        "updated_at": str(row["updated_at"] or ""),
    }


def list_reading_challenges(
    connection: sqlite3.Connection | None = None,
    *,
    include_archived: bool = True,
) -> list[dict[str, Any]]:
    """Return all reading challenges with ordered prompts and linked books."""

    def _load(con: sqlite3.Connection) -> list[dict[str, Any]]:
        if not _tables_exist(con):
            return []
        where_clause = "" if include_archived else "WHERE archived = 0 "
        challenge_rows = con.execute(
            "SELECT id, title, year, description, archived, layout_mode, grid_size, free_center, "
            "created_at, updated_at "
            f"FROM reading_challenges {where_clause}"
            "ORDER BY archived ASC, "
            "CASE WHEN year IS NULL OR TRIM(year) = '' THEN 1 ELSE 0 END ASC, "
            "year DESC, created_at DESC, id DESC"
        ).fetchall()
        if not challenge_rows:
            return []

        challenge_ids = [int(item["id"]) for item in challenge_rows]
        challenge_layout_modes: dict[int, str] = {}
        challenge_grid_sizes: dict[int, int | None] = {}
        has_checklist_challenge = False
        for crow in challenge_rows:
            cid = int(crow["id"])
            mode = str(crow["layout_mode"] or "list")
            if mode not in VALID_LAYOUT_MODES:
                mode = "list"
            challenge_layout_modes[cid] = mode
            if mode == "checklist":
                has_checklist_challenge = True
            raw_size = crow["grid_size"]
            size = (
                int(raw_size)
                if mode == "bingo" and raw_size is not None and int(raw_size) in VALID_BINGO_GRID_SIZES
                else None
            )
            challenge_grid_sizes[cid] = size

        checklist_ctx = (
            _build_checklist_match_context(con) if has_checklist_challenge else None
        )

        placeholders = ",".join("?" for _ in challenge_ids)
        defer_return_expr = candidate_defer_return_sql(con)
        prompt_rows = con.execute(
            "SELECT p.id, p.challenge_id, p.title, p.position, p.is_free_space, "
            "p.target_title, p.target_author, p.target_isbn, p.target_work_id, "
            "p.candidate_id, p.read_id, p.created_at, p.updated_at, "
            "c.title AS candidate_title, c.author AS candidate_author, "
            "c.status AS candidate_status, "
            f"{defer_return_expr} AS candidate_defer_return_status, "
            "c.owned AS candidate_owned, "
            "r.title AS read_title, r.author AS read_author, r.rating AS read_rating, "
            "r.read_at AS read_at, r.owned AS read_owned "
            "FROM reading_challenge_prompts p "
            "LEFT JOIN candidates c ON c.id = p.candidate_id "
            "LEFT JOIN reads r ON r.id = p.read_id "
            f"WHERE p.challenge_id IN ({placeholders}) "
            "ORDER BY p.challenge_id ASC, p.position ASC, p.id ASC",
            tuple(challenge_ids),
        ).fetchall()

        prompts_by_challenge: dict[int, list[dict[str, Any]]] = {
            cid: [] for cid in challenge_ids
        }
        for prow in prompt_rows:
            cid = int(prow["challenge_id"])
            mode = challenge_layout_modes.get(cid, "list")
            prompts_by_challenge.setdefault(cid, []).append(
                _serialize_prompt_row(
                    prow,
                    layout_mode=mode,
                    grid_size=challenge_grid_sizes.get(cid),
                    checklist_ctx=checklist_ctx if mode == "checklist" else None,
                )
            )

        challenges: list[dict[str, Any]] = []
        for crow in challenge_rows:
            cid = int(crow["id"])
            prompts = prompts_by_challenge.get(cid, [])
            layout_mode = challenge_layout_modes.get(cid, "list")
            grid_size = challenge_grid_sizes.get(cid)
            free_center = bool(crow["free_center"]) if layout_mode == "bingo" else False
            duplicate_candidate_ids, duplicate_read_ids = _compute_duplicate_books(prompts)
            dup_cand_set = set(duplicate_candidate_ids)
            dup_read_set = set(duplicate_read_ids)
            for item in prompts:
                item["is_duplicate_book"] = (
                    (item["candidate_id"] in dup_cand_set)
                    or (item["read_id"] in dup_read_set)
                )
            completed_count = sum(1 for item in prompts if item["completed"])
            planned_count = sum(1 for item in prompts if item["status"] == "planned")
            owned_count = sum(1 for item in prompts if item["owned"])
            missing_count = sum(1 for item in prompts if item["status"] == "missing")
            bingo_summary = (
                _compute_bingo_summary(prompts, grid_size)
                if layout_mode == "bingo" and grid_size is not None
                else None
            )
            challenges.append(
                {
                    "id": cid,
                    "title": str(crow["title"] or ""),
                    "year": str(crow["year"]).strip() if crow["year"] else None,
                    "description": str(crow["description"] or ""),
                    "archived": bool(crow["archived"]),
                    "layout_mode": layout_mode,
                    "grid_size": grid_size,
                    "free_center": free_center,
                    "duplicate_candidate_ids": duplicate_candidate_ids,
                    "duplicate_read_ids": duplicate_read_ids,
                    "bingo": bingo_summary,
                    "total_prompts": len(prompts),
                    "completed_prompts": completed_count,
                    "planned_prompts": planned_count,
                    "owned_prompts": owned_count,
                    "missing_prompts": missing_count,
                    "prompts": prompts,
                    "created_at": str(crow["created_at"] or ""),
                    "updated_at": str(crow["updated_at"] or ""),
                }
            )
        return challenges

    if connection is not None:
        return _load(connection)
    with connect() as con:
        return _load(con)


def list_shortlist_book_options(
    connection: sqlite3.Connection | None = None,
) -> list[dict[str, Any]]:
    """Return lightweight Shortlist books available for prompt planning."""

    def _load(con: sqlite3.Connection) -> list[dict[str, Any]]:
        rows = con.execute(
            "SELECT id, title, author, status "
            "FROM candidates "
            "WHERE status IN ('saved', 'imported') "
            "ORDER BY "
            "CASE WHEN shortlist_position IS NULL THEN 1 ELSE 0 END ASC, "
            "shortlist_position ASC, updated_at DESC, id DESC"
        ).fetchall()
        return [
            {
                "id": int(row["id"]),
                "title": str(row["title"] or ""),
                "author": str(row["author"] or ""),
                "status": str(row["status"] or ""),
            }
            for row in rows
        ]

    if connection is not None:
        return _load(connection)
    with connect() as con:
        return _load(con)


def _get_challenge_by_id(con: sqlite3.Connection, challenge_id: int) -> dict[str, Any]:
    challenges = list_reading_challenges(con, include_archived=True)
    for item in challenges:
        if item["id"] == challenge_id:
            return item
    raise ChallengeNotFoundError("Reading challenge not found.")


def _get_prompt_by_id(
    con: sqlite3.Connection,
    challenge_id: int,
    prompt_id: int,
) -> dict[str, Any]:
    defer_return_expr = candidate_defer_return_sql(con)
    row = con.execute(
        "SELECT p.id, p.challenge_id, p.title, p.position, p.is_free_space, "
        "p.target_title, p.target_author, p.target_isbn, p.target_work_id, "
        "p.candidate_id, p.read_id, p.created_at, p.updated_at, "
        "ch.layout_mode AS challenge_layout_mode, ch.grid_size AS challenge_grid_size, "
        "c.title AS candidate_title, c.author AS candidate_author, "
        "c.status AS candidate_status, "
        f"{defer_return_expr} AS candidate_defer_return_status, "
        "c.owned AS candidate_owned, "
        "r.title AS read_title, r.author AS read_author, r.rating AS read_rating, "
        "r.read_at AS read_at, r.owned AS read_owned "
        "FROM reading_challenge_prompts p "
        "JOIN reading_challenges ch ON ch.id = p.challenge_id "
        "LEFT JOIN candidates c ON c.id = p.candidate_id "
        "LEFT JOIN reads r ON r.id = p.read_id "
        "WHERE p.id = ? AND p.challenge_id = ?",
        (prompt_id, challenge_id),
    ).fetchone()
    if row is None:
        raise ChallengePromptNotFoundError("Challenge prompt not found.")
    layout_mode = str(row["challenge_layout_mode"] or "list")
    if layout_mode not in VALID_LAYOUT_MODES:
        layout_mode = "list"
    raw_size = row["challenge_grid_size"]
    grid_size = (
        int(raw_size)
        if layout_mode == "bingo"
        and raw_size is not None
        and int(raw_size) in VALID_BINGO_GRID_SIZES
        else None
    )
    checklist_ctx = (
        _build_checklist_match_context(con) if layout_mode == "checklist" else None
    )
    return _serialize_prompt_row(
        row,
        layout_mode=layout_mode,
        grid_size=grid_size,
        checklist_ctx=checklist_ctx,
    )


def get_challenge_prompt_target(
    challenge_id: int,
    prompt_id: int,
) -> dict[str, Any]:
    """Return stored prompt and target work metadata for one-click shortlisting."""
    with connect() as con:
        row = con.execute(
            "SELECT p.id, p.challenge_id, p.title, p.target_title, p.target_author, "
            "p.target_isbn, p.target_work_id, p.candidate_id, p.read_id, "
            "ch.layout_mode "
            "FROM reading_challenge_prompts p "
            "JOIN reading_challenges ch ON ch.id = p.challenge_id "
            "WHERE p.id = ? AND p.challenge_id = ?",
            (prompt_id, challenge_id),
        ).fetchone()
        if row is None:
            raise ChallengePromptNotFoundError("Challenge prompt not found.")
        return {
            "id": int(row["id"]),
            "challenge_id": int(row["challenge_id"]),
            "layout_mode": str(row["layout_mode"] or "list"),
            "title": str(row["title"] or ""),
            "target_title": str(row["target_title"]).strip() if row["target_title"] else None,
            "target_author": str(row["target_author"]).strip() if row["target_author"] else None,
            "target_isbn": str(row["target_isbn"]).strip() if row["target_isbn"] else None,
            "target_work_id": str(row["target_work_id"]).strip() if row["target_work_id"] else None,
            "candidate_id": int(row["candidate_id"]) if row["candidate_id"] is not None else None,
            "read_id": int(row["read_id"]) if row["read_id"] is not None else None,
        }


def _assert_candidate_exists(con: sqlite3.Connection, candidate_id: int) -> None:
    row = con.execute(
        "SELECT id, status FROM candidates WHERE id = ?",
        (candidate_id,),
    ).fetchone()
    if row is None:
        raise ValueError("Selected shortlisted book was not found.")
    if str(row["status"] or "") not in ("saved", "imported"):
        raise ValueError("Only shortlisted books can be assigned as planned books.")


def _assert_read_exists(con: sqlite3.Connection, read_id: int) -> None:
    row = con.execute("SELECT id FROM reads WHERE id = ?", (read_id,)).fetchone()
    if row is None:
        raise ValueError("Selected read book was not found.")


def create_reading_challenge(
    *,
    title: object,
    year: object = None,
    description: object = "",
    prompts: Iterable[object] | None = None,
    layout_mode: object = "list",
    grid_size: object = None,
    free_center: object = False,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Create a new reading challenge with optional initial prompts or bingo board."""
    clean_title = _validate_challenge_title(title)
    clean_year = _validate_challenge_year(year)
    clean_description = _validate_challenge_description(description)
    clean_layout_mode = _validate_layout_mode(layout_mode)
    clean_grid_size = _validate_grid_size(grid_size, layout_mode=clean_layout_mode)
    clean_free_center = _validate_free_center(
        free_center,
        layout_mode=clean_layout_mode,
        grid_size=clean_grid_size,
    )

    initial_prompts: list[tuple[str, str | None, str | None, str | None, str | None]] = []
    if prompts is not None:
        for raw_prompt in prompts:
            entry = _normalize_checklist_prompt_entry(
                raw_prompt, layout_mode=clean_layout_mode
            )
            if entry is None:
                continue
            initial_prompts.append(entry)
        if len(initial_prompts) > MAX_PROMPTS_PER_CHALLENGE:
            raise ValueError(
                f"A challenge can have at most {MAX_PROMPTS_PER_CHALLENGE} prompts."
            )

    rows_to_insert: list[
        tuple[str, int, int, str | None, str | None, str | None, str | None]
    ] = []
    if clean_layout_mode == "bingo" and clean_grid_size is not None:
        total_squares = clean_grid_size * clean_grid_size
        if len(initial_prompts) > total_squares:
            raise ValueError(
                f"A {clean_grid_size}x{clean_grid_size} bingo board can have at most "
                f"{total_squares} squares."
            )
        center_index = (
            total_squares // 2
            if clean_free_center and clean_grid_size % 2 == 1
            else None
        )
        consume_all_in_order = len(initial_prompts) == total_squares
        prompt_cursor = 0
        for pos in range(total_squares):
            is_center = center_index is not None and pos == center_index
            if is_center and not consume_all_in_order:
                rows_to_insert.append(("Free Space", pos, 1, None, None, None, None))
            elif prompt_cursor < len(initial_prompts):
                p_title, t_title, t_author, t_isbn, t_work_id = initial_prompts[prompt_cursor]
                rows_to_insert.append(
                    (
                        p_title,
                        pos,
                        1 if is_center else 0,
                        t_title,
                        t_author,
                        t_isbn,
                        t_work_id,
                    )
                )
                prompt_cursor += 1
            else:
                rows_to_insert.append(
                    (f"Square {pos + 1}", pos, 1 if is_center else 0, None, None, None, None)
                )
    else:
        for index, (p_title, t_title, t_author, t_isbn, t_work_id) in enumerate(
            initial_prompts
        ):
            rows_to_insert.append(
                (p_title, index, 0, t_title, t_author, t_isbn, t_work_id)
            )

    with transaction() as con:
        cur = con.execute(
            "INSERT INTO reading_challenges "
            "(title, year, description, archived, layout_mode, grid_size, free_center) "
            "VALUES (?, ?, ?, 0, ?, ?, ?)",
            (
                clean_title,
                clean_year,
                clean_description,
                clean_layout_mode,
                clean_grid_size,
                1 if clean_free_center else 0,
            ),
        )
        challenge_id = int(cur.lastrowid or 0)
        for (
            prompt_title,
            position,
            is_free_space,
            target_title,
            target_author,
            target_isbn,
            target_work_id,
        ) in rows_to_insert:
            con.execute(
                "INSERT INTO reading_challenge_prompts "
                "(challenge_id, title, position, is_free_space, "
                "target_title, target_author, target_isbn, target_work_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    challenge_id,
                    prompt_title,
                    position,
                    is_free_space,
                    target_title,
                    target_author,
                    target_isbn,
                    target_work_id,
                ),
            )
        all_challenges = list_reading_challenges(con, include_archived=True)
        created = next(item for item in all_challenges if item["id"] == challenge_id)
    return created, all_challenges


def update_reading_challenge(
    challenge_id: int,
    *,
    title: object = None,
    title_provided: bool = False,
    year: object = None,
    year_provided: bool = False,
    description: object = None,
    description_provided: bool = False,
    archived: object = None,
    archived_provided: bool = False,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Update a reading challenge's metadata or archived state."""
    updates: list[str] = []
    params: list[Any] = []

    if title_provided:
        updates.append("title = ?")
        params.append(_validate_challenge_title(title))
    if year_provided:
        updates.append("year = ?")
        params.append(_validate_challenge_year(year))
    if description_provided:
        updates.append("description = ?")
        params.append(_validate_challenge_description(description))
    if archived_provided:
        if not isinstance(archived, bool):
            raise ValueError("Archived must be a boolean.")
        updates.append("archived = ?")
        params.append(1 if archived else 0)

    with transaction() as con:
        existing = con.execute(
            "SELECT id FROM reading_challenges WHERE id = ?",
            (challenge_id,),
        ).fetchone()
        if existing is None:
            raise ChallengeNotFoundError("Reading challenge not found.")
        if updates:
            updates.append("updated_at = CURRENT_TIMESTAMP")
            params.append(challenge_id)
            con.execute(
                f"UPDATE reading_challenges SET {', '.join(updates)} WHERE id = ?",
                tuple(params),
            )
        all_challenges = list_reading_challenges(con, include_archived=True)
        updated = next(item for item in all_challenges if item["id"] == challenge_id)
    return updated, all_challenges


def delete_reading_challenge(challenge_id: int) -> list[dict[str, Any]]:
    """Delete a reading challenge and its prompts."""
    with transaction() as con:
        cur = con.execute(
            "DELETE FROM reading_challenges WHERE id = ?",
            (challenge_id,),
        )
        if cur.rowcount == 0:
            raise ChallengeNotFoundError("Reading challenge not found.")
        return list_reading_challenges(con, include_archived=True)


def create_challenge_prompt(
    challenge_id: int,
    *,
    title: object,
    candidate_id: object = None,
    read_id: object = None,
    is_free_space: object = False,
    target_title: object = None,
    target_author: object = None,
    target_isbn: object = None,
    target_work_id: object = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Add a single-book prompt to an existing reading challenge."""
    clean_target_title = _validate_optional_target_title(target_title)
    clean_target_author = _validate_optional_target_author(target_author)
    clean_target_isbn = _validate_optional_target_isbn(target_isbn)
    clean_target_work_id = _validate_optional_target_work_id(target_work_id)
    raw_title = (
        clean_target_title
        if (title is None or (isinstance(title, str) and not title.strip()))
        and clean_target_title is not None
        else title
    )
    clean_title = _validate_prompt_title(raw_title)
    clean_candidate_id = _validate_optional_positive_int(
        candidate_id, label="Shortlisted book ID"
    )
    clean_read_id = _validate_optional_positive_int(read_id, label="Read book ID")
    clean_free_space = _validate_bool_flag(
        is_free_space, label="Free space", default=False
    )

    with transaction() as con:
        existing = con.execute(
            "SELECT id, layout_mode FROM reading_challenges WHERE id = ?",
            (challenge_id,),
        ).fetchone()
        if existing is None:
            raise ChallengeNotFoundError("Reading challenge not found.")
        challenge_layout_mode = str(existing["layout_mode"] or "list")
        if challenge_layout_mode == "checklist" and clean_target_title is None:
            parsed_title, parsed_author = parse_checklist_book_line(clean_title)
            clean_title = _validate_prompt_title(parsed_title)
            clean_target_title = clean_title
            if clean_target_author is None and parsed_author:
                clean_target_author = _validate_optional_target_author(parsed_author)

        count_row = con.execute(
            "SELECT COUNT(*) AS cnt, COALESCE(MAX(position), -1) AS max_pos "
            "FROM reading_challenge_prompts WHERE challenge_id = ?",
            (challenge_id,),
        ).fetchone()
        if count_row and int(count_row["cnt"]) >= MAX_PROMPTS_PER_CHALLENGE:
            raise ValueError(
                f"A challenge can have at most {MAX_PROMPTS_PER_CHALLENGE} prompts."
            )
        next_pos = int(count_row["max_pos"]) + 1 if count_row else 0

        if clean_candidate_id is not None:
            _assert_candidate_exists(con, clean_candidate_id)
        if clean_read_id is not None:
            _assert_read_exists(con, clean_read_id)

        cur = con.execute(
            "INSERT INTO reading_challenge_prompts "
            "(challenge_id, title, position, is_free_space, "
            "target_title, target_author, target_isbn, target_work_id, "
            "candidate_id, read_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                challenge_id,
                clean_title,
                next_pos,
                1 if clean_free_space else 0,
                clean_target_title,
                clean_target_author,
                clean_target_isbn,
                clean_target_work_id,
                clean_candidate_id,
                clean_read_id,
            ),
        )
        prompt_id = int(cur.lastrowid or 0)
        con.execute(
            "UPDATE reading_challenges SET updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (challenge_id,),
        )
        all_challenges = list_reading_challenges(con, include_archived=True)
        challenge = next(item for item in all_challenges if item["id"] == challenge_id)
        prompt = next(
            (p for p in challenge["prompts"] if p["id"] == prompt_id),
            _get_prompt_by_id(con, challenge_id, prompt_id),
        )
    return prompt, all_challenges


def update_challenge_prompt(
    challenge_id: int,
    prompt_id: int,
    *,
    title: object = None,
    title_provided: bool = False,
    candidate_id: object = None,
    candidate_id_provided: bool = False,
    read_id: object = None,
    read_id_provided: bool = False,
    is_free_space: object = None,
    is_free_space_provided: bool = False,
    target_title: object = None,
    target_title_provided: bool = False,
    target_author: object = None,
    target_author_provided: bool = False,
    target_isbn: object = None,
    target_isbn_provided: bool = False,
    target_work_id: object = None,
    target_work_id_provided: bool = False,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Edit a prompt's title, target work metadata, free-space flag, and/or assign or clear links."""
    updates: list[str] = []
    params: list[Any] = []
    clean_candidate_id: int | None = None
    clean_read_id: int | None = None
    clean_title: str | None = None

    if title_provided:
        clean_title = _validate_prompt_title(title)
    if candidate_id_provided:
        clean_candidate_id = _validate_optional_positive_int(
            candidate_id, label="Shortlisted book ID"
        )
        updates.append("candidate_id = ?")
        params.append(clean_candidate_id)
    if read_id_provided:
        clean_read_id = _validate_optional_positive_int(read_id, label="Read book ID")
        updates.append("read_id = ?")
        params.append(clean_read_id)
    if is_free_space_provided:
        clean_free_space = _validate_bool_flag(
            is_free_space, label="Free space", default=False
        )
        updates.append("is_free_space = ?")
        params.append(1 if clean_free_space else 0)
    clean_target_title = (
        _validate_optional_target_title(target_title) if target_title_provided else None
    )
    clean_target_author = (
        _validate_optional_target_author(target_author) if target_author_provided else None
    )
    clean_target_isbn = (
        _validate_optional_target_isbn(target_isbn) if target_isbn_provided else None
    )
    clean_target_work_id = (
        _validate_optional_target_work_id(target_work_id)
        if target_work_id_provided
        else None
    )

    with transaction() as con:
        existing = con.execute(
            "SELECT p.id, ch.layout_mode "
            "FROM reading_challenge_prompts p "
            "JOIN reading_challenges ch ON ch.id = p.challenge_id "
            "WHERE p.id = ? AND p.challenge_id = ?",
            (prompt_id, challenge_id),
        ).fetchone()
        if existing is None:
            raise ChallengePromptNotFoundError("Challenge prompt not found.")
        challenge_layout_mode = str(existing["layout_mode"] or "list")

        if title_provided and clean_title is not None:
            if (
                challenge_layout_mode == "checklist"
                and not target_title_provided
            ):
                parsed_title, parsed_author = parse_checklist_book_line(clean_title)
                clean_title = _validate_prompt_title(parsed_title)
                clean_target_title = clean_title
                target_title_provided = True
                if not target_author_provided and parsed_author:
                    clean_target_author = _validate_optional_target_author(parsed_author)
                    target_author_provided = True
            updates.append("title = ?")
            params.append(clean_title)
        if target_title_provided:
            updates.append("target_title = ?")
            params.append(clean_target_title)
        if target_author_provided:
            updates.append("target_author = ?")
            params.append(clean_target_author)
        if target_isbn_provided:
            updates.append("target_isbn = ?")
            params.append(clean_target_isbn)
        if target_work_id_provided:
            updates.append("target_work_id = ?")
            params.append(clean_target_work_id)

        if candidate_id_provided and clean_candidate_id is not None:
            _assert_candidate_exists(con, clean_candidate_id)
        if read_id_provided and clean_read_id is not None:
            _assert_read_exists(con, clean_read_id)
        if updates:
            updates.append("updated_at = CURRENT_TIMESTAMP")
            params.extend([prompt_id, challenge_id])
            con.execute(
                f"UPDATE reading_challenge_prompts SET {', '.join(updates)} "
                "WHERE id = ? AND challenge_id = ?",
                tuple(params),
            )
            con.execute(
                "UPDATE reading_challenges SET updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (challenge_id,),
            )
        all_challenges = list_reading_challenges(con, include_archived=True)
        challenge = next(item for item in all_challenges if item["id"] == challenge_id)
        prompt = next(
            (p for p in challenge["prompts"] if p["id"] == prompt_id),
            _get_prompt_by_id(con, challenge_id, prompt_id),
        )
    return prompt, all_challenges


def reorder_challenge_prompts(
    challenge_id: int,
    prompt_ids: Iterable[object],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Persist an explicit ordered list of prompt IDs within a challenge."""
    ordered_ids: list[int] = []
    seen: set[int] = set()
    for raw_id in prompt_ids:
        parsed = _validate_optional_positive_int(raw_id, label="Prompt ID")
        if parsed is None:
            raise ValueError("Prompt ID must be a positive integer.")
        if parsed in seen:
            raise ValueError("Duplicate prompt IDs are not allowed when reordering.")
        seen.add(parsed)
        ordered_ids.append(parsed)

    with transaction() as con:
        existing = con.execute(
            "SELECT id FROM reading_challenges WHERE id = ?",
            (challenge_id,),
        ).fetchone()
        if existing is None:
            raise ChallengeNotFoundError("Reading challenge not found.")
        current_rows = con.execute(
            "SELECT id FROM reading_challenge_prompts WHERE challenge_id = ? "
            "ORDER BY position ASC, id ASC",
            (challenge_id,),
        ).fetchall()
        current_ids = [int(row["id"]) for row in current_rows]
        if set(ordered_ids) != set(current_ids):
            raise ValueError(
                "Prompt reorder list must include every prompt in the challenge exactly once."
            )
        for position, prompt_id in enumerate(ordered_ids):
            con.execute(
                "UPDATE reading_challenge_prompts "
                "SET position = ?, updated_at = CURRENT_TIMESTAMP "
                "WHERE id = ? AND challenge_id = ?",
                (position, prompt_id, challenge_id),
            )
        con.execute(
            "UPDATE reading_challenges SET updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (challenge_id,),
        )
        all_challenges = list_reading_challenges(con, include_archived=True)
        updated = next(item for item in all_challenges if item["id"] == challenge_id)
    return updated, all_challenges


def delete_challenge_prompt(challenge_id: int, prompt_id: int) -> list[dict[str, Any]]:
    """Delete a prompt and compact remaining prompt positions."""
    with transaction() as con:
        cur = con.execute(
            "DELETE FROM reading_challenge_prompts WHERE id = ? AND challenge_id = ?",
            (prompt_id, challenge_id),
        )
        if cur.rowcount == 0:
            raise ChallengePromptNotFoundError("Challenge prompt not found.")
        remaining = con.execute(
            "SELECT id FROM reading_challenge_prompts WHERE challenge_id = ? "
            "ORDER BY position ASC, id ASC",
            (challenge_id,),
        ).fetchall()
        for position, row in enumerate(remaining):
            con.execute(
                "UPDATE reading_challenge_prompts SET position = ? WHERE id = ?",
                (position, int(row["id"])),
            )
        con.execute(
            "UPDATE reading_challenges SET updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (challenge_id,),
        )
        return list_reading_challenges(con, include_archived=True)


def promote_shortlist_prompts_to_read(
    con: sqlite3.Connection,
    candidate_ids: Iterable[int],
    read_id: int,
) -> int:
    """Promote all uncompleted prompts linked to candidate_ids to completed using read_id."""
    unique_ids = sorted({int(cid) for cid in candidate_ids if int(cid) > 0})
    if not unique_ids or read_id <= 0:
        return 0
    if not _tables_exist(con):
        return 0
    placeholders = ",".join("?" for _ in unique_ids)
    eligible_rows = con.execute(
        f"SELECT id FROM candidates "
        f"WHERE id IN ({placeholders}) AND status IN ('saved', 'imported', 'read')",
        tuple(unique_ids),
    ).fetchall()
    eligible_ids = sorted(int(row["id"]) for row in eligible_rows)
    if not eligible_ids:
        return 0
    eligible_placeholders = ",".join("?" for _ in eligible_ids)
    affected_challenges = con.execute(
        f"SELECT DISTINCT challenge_id FROM reading_challenge_prompts "
        f"WHERE candidate_id IN ({eligible_placeholders}) AND read_id IS NULL",
        tuple(eligible_ids),
    ).fetchall()
    if not affected_challenges:
        return 0
    cur = con.execute(
        "UPDATE reading_challenge_prompts "
        "SET read_id = ?, candidate_id = NULL, updated_at = CURRENT_TIMESTAMP "
        f"WHERE candidate_id IN ({eligible_placeholders}) AND read_id IS NULL",
        (read_id, *eligible_ids),
    )
    challenge_ids = [int(row["challenge_id"]) for row in affected_challenges]
    if challenge_ids:
        c_placeholders = ",".join("?" for _ in challenge_ids)
        con.execute(
            f"UPDATE reading_challenges SET updated_at = CURRENT_TIMESTAMP "
            f"WHERE id IN ({c_placeholders})",
            tuple(challenge_ids),
        )
    return int(cur.rowcount or 0)


def serialize_cleared_challenge_prompt_ids(prompt_ids: Sequence[int]) -> str | None:
    """Serialize cleared challenge prompt IDs as compact sorted JSON, or None when empty."""
    normalized = sorted(
        {
            int(pid)
            for pid in prompt_ids
            if isinstance(pid, int) and not isinstance(pid, bool) and pid > 0
        }
    )
    if not normalized:
        return None
    return json.dumps(normalized, separators=(",", ":"))


def parse_cleared_challenge_prompt_ids(raw: object) -> list[int]:
    """Defensively parse stored cleared_challenge_prompt_ids JSON into sorted positive ints."""
    if not isinstance(raw, str) or not raw.strip():
        return []
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return []
    if not isinstance(parsed, list):
        return []
    return sorted(
        {
            int(item)
            for item in parsed
            if isinstance(item, int) and not isinstance(item, bool) and item > 0
        }
    )


def clear_unshortlisted_candidate_prompts_returning_ids(
    con: sqlite3.Connection,
    candidate_id: int,
) -> list[int]:
    """Clear candidate_id on uncompleted prompts and return their sorted IDs."""
    if candidate_id <= 0 or not _tables_exist(con):
        return []
    rows = con.execute(
        "SELECT id, challenge_id FROM reading_challenge_prompts "
        "WHERE candidate_id = ? AND read_id IS NULL "
        "ORDER BY id ASC",
        (candidate_id,),
    ).fetchall()
    if not rows:
        return []
    prompt_ids = [int(row["id"]) for row in rows]
    challenge_ids = sorted({int(row["challenge_id"]) for row in rows})
    p_placeholders = ",".join("?" for _ in prompt_ids)
    con.execute(
        f"UPDATE reading_challenge_prompts "
        f"SET candidate_id = NULL, updated_at = CURRENT_TIMESTAMP "
        f"WHERE id IN ({p_placeholders}) AND candidate_id = ? AND read_id IS NULL",
        (*prompt_ids, candidate_id),
    )
    if challenge_ids:
        c_placeholders = ",".join("?" for _ in challenge_ids)
        con.execute(
            f"UPDATE reading_challenges SET updated_at = CURRENT_TIMESTAMP "
            f"WHERE id IN ({c_placeholders})",
            tuple(challenge_ids),
        )
    return prompt_ids


def clear_unshortlisted_candidate_prompts(
    con: sqlite3.Connection,
    candidate_id: int,
) -> int:
    """Clear candidate_id on uncompleted prompts when a candidate leaves the shortlist."""
    return len(clear_unshortlisted_candidate_prompts_returning_ids(con, candidate_id))


def restore_unshortlisted_candidate_prompts(
    con: sqlite3.Connection,
    candidate_id: int,
    prompt_ids: Sequence[int],
) -> list[int]:
    """Restore candidate_id on prompts that are still unassigned and uncompleted."""
    if candidate_id <= 0 or not _tables_exist(con):
        return []
    normalized_ids = sorted(
        {
            int(pid)
            for pid in prompt_ids
            if isinstance(pid, int) and not isinstance(pid, bool) and pid > 0
        }
    )
    if not normalized_ids:
        return []
    placeholders = ",".join("?" for _ in normalized_ids)
    rows = con.execute(
        f"SELECT id, challenge_id FROM reading_challenge_prompts "
        f"WHERE id IN ({placeholders}) AND candidate_id IS NULL AND read_id IS NULL "
        "ORDER BY id ASC",
        tuple(normalized_ids),
    ).fetchall()
    if not rows:
        return []
    restored_ids = [int(row["id"]) for row in rows]
    challenge_ids = sorted({int(row["challenge_id"]) for row in rows})
    r_placeholders = ",".join("?" for _ in restored_ids)
    con.execute(
        f"UPDATE reading_challenge_prompts "
        f"SET candidate_id = ?, updated_at = CURRENT_TIMESTAMP "
        f"WHERE id IN ({r_placeholders}) AND candidate_id IS NULL AND read_id IS NULL",
        (candidate_id, *restored_ids),
    )
    if challenge_ids:
        c_placeholders = ",".join("?" for _ in challenge_ids)
        con.execute(
            f"UPDATE reading_challenges SET updated_at = CURRENT_TIMESTAMP "
            f"WHERE id IN ({c_placeholders})",
            tuple(challenge_ids),
        )
    return restored_ids


def build_challenges_export_payload(con: sqlite3.Connection) -> list[dict[str, Any]]:
    """Serialize reading challenges and prompts for JSON library export."""
    challenges = list_reading_challenges(con, include_archived=True)
    exported: list[dict[str, Any]] = []
    for challenge in challenges:
        exported_prompts: list[dict[str, Any]] = []
        for prompt in challenge["prompts"]:
            planned = prompt["planned_book"]
            completed = prompt["completed_book"]
            exported_prompts.append(
                {
                    "title": prompt["title"],
                    "target_title": prompt["target_title"],
                    "target_author": prompt["target_author"],
                    "target_isbn": prompt["target_isbn"],
                    "target_work_id": prompt["target_work_id"],
                    "position": prompt["position"],
                    "row": prompt["row"],
                    "col": prompt["col"],
                    "is_free_space": prompt["is_free_space"],
                    "status": prompt["status"],
                    "completed": prompt["completed"],
                    "owned": prompt["owned"],
                    "planned_book": (
                        {
                            "title": planned["title"],
                            "author": planned["author"],
                        }
                        if planned
                        else None
                    ),
                    "completed_book": (
                        {
                            "title": completed["title"],
                            "author": completed["author"],
                            "rating": completed["rating"],
                            "read_at": completed["read_at"],
                        }
                        if completed
                        else None
                    ),
                }
            )
        exported.append(
            {
                "title": challenge["title"],
                "year": challenge["year"],
                "description": challenge["description"],
                "archived": challenge["archived"],
                "layout_mode": challenge["layout_mode"],
                "grid_size": challenge["grid_size"],
                "free_center": challenge["free_center"],
                "bingo": challenge["bingo"],
                "total_prompts": challenge["total_prompts"],
                "completed_prompts": challenge["completed_prompts"],
                "planned_prompts": challenge["planned_prompts"],
                "owned_prompts": challenge["owned_prompts"],
                "missing_prompts": challenge["missing_prompts"],
                "created_at": challenge["created_at"],
                "updated_at": challenge["updated_at"],
                "prompts": exported_prompts,
            }
        )
    return exported
