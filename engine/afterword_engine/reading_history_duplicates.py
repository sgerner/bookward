"""On-demand duplicate detection and atomic guided merge for Reading History."""

from __future__ import annotations

import json
import re
import sqlite3
from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import Any

from .book_format import normalize_book_format
from .database import (
    fetch_read_completions_map,
    private_setting,
    sync_latest_completion_from_read,
    sync_read_from_completions,
    upsert_setting,
)
from .identity import (
    BookRowIdentityMatcher,
    ReadIdentityIndex,
    WorkIdentityIndex,
    book_canonical_author_key,
    book_catalog_title_identity_key,
    book_row_exact_and_prefix_match_keys,
)
from .ingestion import read_identity_rows_with_current_verified_work_ids
from .personal_tags import normalize_personal_tags, parse_stored_personal_tags
from .read_profile import _duplicate_read_sort_key

DISMISSED_DUPLICATE_PAIRS_SETTING_KEY = "reading_history_dismissed_duplicate_pairs"
MAX_CONTENT_WARNINGS_NOTE_LENGTH = 1000

MATCH_REASON_PRIORITY: dict[str, int] = {
    "isbn": 0,
    "verified_work_id": 1,
    "exact_identity": 2,
    "subtitle_variant": 3,
}


class DuplicateMergeError(Exception):
    """Base error for reading history merge failures."""

    def __init__(self, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


class ActiveLoanConflictError(DuplicateMergeError):
    """Raised when merging reads that both have active unreturned loans."""

    def __init__(self, message: str) -> None:
        super().__init__(message, status_code=409)


class MergeNotFoundError(DuplicateMergeError):
    """Raised when one or more read_ids to merge do not exist."""

    def __init__(self, message: str) -> None:
        super().__init__(message, status_code=404)


class MergeUniqueConflictError(DuplicateMergeError):
    """Raised when merged (title, author) collides with another existing read."""

    def __init__(self, message: str) -> None:
        super().__init__(message, status_code=409)


def _table_exists(con: sqlite3.Connection, table_name: str) -> bool:
    found = con.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (table_name,),
    ).fetchone()
    return found is not None


def _normalize_pair(id_a: int, id_b: int) -> tuple[int, int]:
    return (id_a, id_b) if id_a <= id_b else (id_b, id_a)


def load_dismissed_duplicate_pairs(con: sqlite3.Connection) -> set[tuple[int, int]]:
    """Load persisted dismissed duplicate pairs from the settings table."""
    raw = private_setting(DISMISSED_DUPLICATE_PAIRS_SETTING_KEY, "[]", connection=con)
    if not raw:
        return set()
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return set()
    if not isinstance(parsed, list):
        return set()
    pairs: set[tuple[int, int]] = set()
    for entry in parsed:
        if (
            isinstance(entry, (list, tuple))
            and len(entry) == 2
            and isinstance(entry[0], int)
            and isinstance(entry[1], int)
            and not isinstance(entry[0], bool)
            and not isinstance(entry[1], bool)
            and entry[0] > 0
            and entry[1] > 0
            and entry[0] != entry[1]
        ):
            pairs.add(_normalize_pair(entry[0], entry[1]))
    return pairs


def save_dismissed_duplicate_pairs(
    con: sqlite3.Connection,
    pairs: set[tuple[int, int]],
) -> list[list[int]]:
    """Persist dismissed duplicate pairs in the settings table."""
    serialized = [[a, b] for a, b in sorted(pairs)]
    upsert_setting(
        DISMISSED_DUPLICATE_PAIRS_SETTING_KEY,
        json.dumps(serialized, separators=(",", ":")),
        connection=con,
    )
    return serialized


def dismiss_duplicate_pairs(
    con: sqlite3.Connection,
    read_ids: Sequence[int],
) -> int:
    """Persist all pairwise combinations of ``read_ids`` as dismissed false positives."""
    unique_ids = sorted({int(rid) for rid in read_ids if int(rid) > 0})
    if len(unique_ids) < 2:
        raise DuplicateMergeError("Provide at least two distinct read IDs to dismiss.")
    existing_ids = {
        int(row["id"])
        for row in con.execute("SELECT id FROM reads").fetchall()
    }
    missing = [rid for rid in unique_ids if rid not in existing_ids]
    if missing:
        raise MergeNotFoundError("One or more read entries were not found.")

    pairs = {
        pair
        for pair in load_dismissed_duplicate_pairs(con)
        if pair[0] in existing_ids and pair[1] in existing_ids
    }
    for idx, left in enumerate(unique_ids):
        for right in unique_ids[idx + 1 :]:
            pairs.add(_normalize_pair(left, right))
    save_dismissed_duplicate_pairs(con, pairs)
    return len(pairs)


def _prune_dismissed_pairs_for_deleted_reads(
    con: sqlite3.Connection,
    deleted_ids: Sequence[int],
) -> None:
    deleted_set = {int(rid) for rid in deleted_ids}
    if not deleted_set:
        return
    pairs = load_dismissed_duplicate_pairs(con)
    if not pairs:
        return
    pruned = {
        pair for pair in pairs if pair[0] not in deleted_set and pair[1] not in deleted_set
    }
    if len(pruned) != len(pairs):
        save_dismissed_duplicate_pairs(con, pruned)


def _load_reads_with_metadata(con: sqlite3.Connection) -> tuple[list[dict[str, Any]], set[int]]:
    has_meta = _table_exists(con, "read_metadata")
    if has_meta:
        raw_reads = [
            dict(row)
            for row in con.execute(
                "SELECT r.id, r.title, r.author, r.rating, r.read_at, r.isbn, "
                "r.source, r.created_at, r.openlibrary_work_id, "
                "r.additional_authors, r.review, r.exclude_from_recommendations, "
                "r.tags, r.page_count, r.owned, r.book_format, r.content_warnings, "
                "m.verified_work_id AS rm_verified_work_id, "
                "m.identity_provider AS rm_identity_provider, "
                "m.identity_provider_id AS rm_identity_provider_id, "
                "m.identity_hash AS rm_identity_hash "
                "FROM reads r "
                "LEFT JOIN read_metadata m ON m.read_id = r.id "
                "ORDER BY r.id ASC"
            ).fetchall()
        ]
        meta_rows = [
            dict(row)
            for row in con.execute(
                "SELECT read_id, verified_work_id, identity_provider, "
                "identity_provider_id, identity_hash "
                "FROM read_metadata WHERE verified_work_id != ''"
            ).fetchall()
        ]
    else:
        raw_reads = [
            dict(row)
            for row in con.execute(
                "SELECT id, title, author, rating, read_at, isbn, source, created_at, "
                "openlibrary_work_id, additional_authors, review, "
                "exclude_from_recommendations, tags, page_count, owned, book_format, "
                "content_warnings FROM reads ORDER BY id ASC"
            ).fetchall()
        ]
        meta_rows = []

    projected = read_identity_rows_with_current_verified_work_ids(raw_reads, meta_rows)
    verified_read_ids = {
        int(row["read_id"])
        for row in meta_rows
        if str(row.get("verified_work_id") or "").strip()
    }
    return projected, verified_read_ids


def _count_by_read_id(
    con: sqlite3.Connection,
    table: str,
    read_ids: Sequence[int],
    *,
    column: str = "read_id",
    extra_where: str = "",
) -> dict[int, int]:
    if not read_ids or not _table_exists(con, table):
        return {}
    placeholders = ",".join("?" for _ in read_ids)
    where_clause = f"{column} IN ({placeholders})"
    if extra_where:
        where_clause = f"{where_clause} AND {extra_where}"
    rows = con.execute(
        f"SELECT {column} AS rid, COUNT(*) AS cnt FROM {table} "
        f"WHERE {where_clause} GROUP BY {column}",
        list(read_ids),
    ).fetchall()
    return {int(row["rid"]): int(row["cnt"]) for row in rows}


def _classify_pair_match_reasons(
    exact_a: set[tuple[str, ...]],
    prefix_a: set[tuple[str, ...]],
    exact_b: set[tuple[str, ...]],
    prefix_b: set[tuple[str, ...]],
) -> set[str]:
    reasons: set[str] = set()
    shared_exact = exact_a & exact_b
    for key in shared_exact:
        if key and key[0] == "isbn":
            reasons.add("isbn")
        elif key and key[0] == "work":
            reasons.add("verified_work_id")
        else:
            reasons.add("exact_identity")
    if (exact_a & prefix_b) or (prefix_a & exact_b) or (prefix_a & prefix_b):
        reasons.add("subtitle_variant")
    return reasons


def _sort_match_reasons(reasons: set[str]) -> list[str]:
    return sorted(
        reasons,
        key=lambda r: (MATCH_REASON_PRIORITY.get(r, 99), r),
    )


def _keeper_rank_key(
    read: Mapping[str, Any],
    *,
    counts: Mapping[str, int],
    has_verified_metadata: bool,
    position: int,
) -> tuple[int, tuple[int, int, float, Any, int]]:
    rating_present = 1 if read.get("rating") is not None else 0
    review_present = 1 if str(read.get("review") or "").strip() else 0
    isbn_present = 1 if str(read.get("isbn") or "").strip() else 0
    page_count_present = 1 if read.get("page_count") is not None else 0
    completions_score = min(int(counts.get("completions", 0)), 5)
    quotes_score = min(int(counts.get("quotes", 0)), 5)
    lists_score = min(int(counts.get("custom_lists", 0)), 3)
    completeness = (
        (3 if has_verified_metadata else 0)
        + (2 * rating_present)
        + (2 * review_present)
        + completions_score
        + quotes_score
        + lists_score
        + isbn_present
        + page_count_present
    )
    return (-completeness, _duplicate_read_sort_key(read, position=position))


def _serialize_candidate_read(
    row: Mapping[str, Any],
    *,
    counts: Mapping[str, int],
    has_verified_metadata: bool,
) -> dict[str, Any]:
    raw_rating = row.get("rating")
    normalized_rating = (
        int(raw_rating)
        if raw_rating is not None and float(raw_rating).is_integer()
        else raw_rating
    )
    verified_work_id = (
        str(row.get("rm_verified_work_id") or "").strip()
        or str(row.get("openlibrary_work_id") or "").strip()
        or None
    )
    return {
        "id": int(row["id"]),
        "title": str(row.get("title") or ""),
        "author": str(row.get("author") or ""),
        "additional_authors": str(row.get("additional_authors") or ""),
        "isbn": str(row.get("isbn") or "").strip() or None,
        "rating": normalized_rating,
        "read_at": row.get("read_at"),
        "source": str(row.get("source") or ""),
        "created_at": row.get("created_at"),
        "review": str(row.get("review") or ""),
        "page_count": row.get("page_count"),
        "tags": parse_stored_personal_tags(row.get("tags")),
        "owned": bool(row.get("owned")),
        "book_format": normalize_book_format(row.get("book_format")),
        "content_warnings": _normalize_content_warnings_note(
            row.get("content_warnings")
        ),
        "exclude_from_recommendations": bool(row.get("exclude_from_recommendations")),
        "verified_work_id": verified_work_id,
        "has_verified_metadata": has_verified_metadata,
        "counts": {
            "completions": int(counts.get("completions", 0)),
            "quotes": int(counts.get("quotes", 0)),
            "custom_lists": int(counts.get("custom_lists", 0)),
            "loans": int(counts.get("loans", 0)),
            "active_loans": int(counts.get("active_loans", 0)),
            "challenge_prompts": int(counts.get("challenge_prompts", 0)),
            "recommendation_outcomes": int(counts.get("recommendation_outcomes", 0)),
        },
    }


_SUBTITLE_SPLIT_RE = re.compile(r"\s*(?::|\s[-–—]\s)\s*")


def _base_subtitle_author_key(read: Mapping[str, Any]) -> tuple[str, str] | None:
    """Return ``(author_key, base_title_key)`` when a title contains a subtitle separator."""
    raw_title = str(read.get("title") or "").strip()
    if not raw_title or not _SUBTITLE_SPLIT_RE.search(raw_title):
        return None
    base_raw = _SUBTITLE_SPLIT_RE.split(raw_title, maxsplit=1)[0].strip()
    base_key = book_catalog_title_identity_key(base_raw)
    if len(base_key) < 4:
        return None
    author_key = book_canonical_author_key(read.get("author"))
    if not author_key:
        return None
    return (author_key, base_key)


def scan_reading_history_duplicates(
    con: sqlite3.Connection,
    *,
    include_dismissed: bool = False,
) -> dict[str, Any]:
    """Scan ``reads`` joined with ``read_metadata`` and return candidate duplicate clusters."""
    projected_reads, verified_read_ids = _load_reads_with_metadata(con)
    dismissed_pairs = load_dismissed_duplicate_pairs(con)
    if len(projected_reads) < 2:
        return {
            "groups": [],
            "total_groups": 0,
            "dismissed_pairs_count": len(dismissed_pairs),
        }

    row_keys: list[tuple[set[tuple[str, ...]], set[tuple[str, ...]]]] = []
    work_indices: list[WorkIdentityIndex] = []
    matcher = BookRowIdentityMatcher()
    by_prefix_key: dict[tuple[str, ...], list[int]] = defaultdict(list)
    by_base_subtitle_key: dict[tuple[str, str], list[int]] = defaultdict(list)

    for idx, read in enumerate(projected_reads):
        exact_keys, prefix_keys = book_row_exact_and_prefix_match_keys(read)
        row_keys.append((exact_keys, prefix_keys))
        work_index = WorkIdentityIndex()
        work_index.add_keys(exact_keys, prefix_keys)
        work_indices.append(work_index)
        matcher.add(read, candidate_keys=(exact_keys, prefix_keys))
        for pkey in prefix_keys:
            by_prefix_key[pkey].append(idx)
        base_sub_key = _base_subtitle_author_key(read)
        if base_sub_key is not None:
            by_base_subtitle_key[base_sub_key].append(idx)

    # Also build ReadIdentityIndex to catch unknown-author title fallbacks.
    read_identity_index = ReadIdentityIndex.from_reads(
        projected_reads,
        retain_rows=True,
    )

    parent = list(range(len(projected_reads)))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            if ra < rb:
                parent[rb] = ra
            else:
                parent[ra] = rb

    pair_reasons: dict[tuple[int, int], set[str]] = defaultdict(set)

    def link_pair(i: int, j: int, reasons: set[str]) -> None:
        if i == j:
            return
        left, right = (i, j) if i < j else (j, i)
        id_left = int(projected_reads[left]["id"])
        id_right = int(projected_reads[right]["id"])
        if not include_dismissed and _normalize_pair(id_left, id_right) in dismissed_pairs:
            return
        pair_reasons[(left, right)].update(reasons)
        union(left, right)

    # Pass 1: BookRowIdentityMatcher & WorkIdentityIndex (exact, ISBN, verified work ID, one-sided prefix)
    for idx, read in enumerate(projected_reads):
        exact_i, prefix_i = row_keys[idx]
        matched_indices = matcher.matching_indices(
            read, candidate_keys=(exact_i, prefix_i)
        )
        for other_idx in matched_indices:
            if other_idx <= idx:
                continue
            exact_j, prefix_j = row_keys[other_idx]
            if not work_indices[idx].matches_index(work_indices[other_idx]):
                continue
            reasons = _classify_pair_match_reasons(exact_i, prefix_i, exact_j, prefix_j)
            if not reasons:
                reasons = {"exact_identity"}
            link_pair(idx, other_idx, reasons)

    # Pass 2: ReadIdentityIndex unknown-author title matches
    if (
        read_identity_index._rows_by_unknown_author_title_key
        and read_identity_index._rows_by_title_key
    ):
        for title_key, unknown_indices in (
            read_identity_index._rows_by_unknown_author_title_key.items()
        ):
            all_title_indices = read_identity_index._rows_by_title_key.get(title_key, ())
            for u_idx in unknown_indices:
                for other_idx in all_title_indices:
                    if u_idx == other_idx:
                        continue
                    exact_i, prefix_i = row_keys[u_idx]
                    exact_j, prefix_j = row_keys[other_idx]
                    reasons = _classify_pair_match_reasons(
                        exact_i, prefix_i, exact_j, prefix_j
                    )
                    if not reasons:
                        reasons = {"exact_identity"}
                    link_pair(u_idx, other_idx, reasons)

    # Pass 3: Two-sided subtitled editions sharing normalized base-title + author prefix key
    for pkey, indices in by_prefix_key.items():
        if len(indices) < 2:
            continue
        # Only pair rows with a known author key in prefix_keys (author_key, prefix_title_key).
        if not pkey or len(pkey) < 2 or not pkey[0]:
            continue
        for pos, left in enumerate(indices):
            for right in indices[pos + 1 :]:
                link_pair(left, right, {"subtitle_variant"})

    for indices in by_base_subtitle_key.values():
        if len(indices) < 2:
            continue
        for pos, left in enumerate(indices):
            for right in indices[pos + 1 :]:
                link_pair(left, right, {"subtitle_variant"})

    clusters_by_root: dict[int, list[int]] = defaultdict(list)
    for idx in range(len(projected_reads)):
        clusters_by_root[find(idx)].append(idx)

    candidate_clusters = [
        indices for indices in clusters_by_root.values() if len(indices) >= 2
    ]
    if not candidate_clusters:
        return {
            "groups": [],
            "total_groups": 0,
            "dismissed_pairs_count": len(dismissed_pairs),
        }

    all_candidate_read_ids = [
        int(projected_reads[idx]["id"])
        for indices in candidate_clusters
        for idx in indices
    ]

    completions_counts = _count_by_read_id(con, "read_completions", all_candidate_read_ids)
    quotes_counts = _count_by_read_id(con, "book_quotes", all_candidate_read_ids)
    custom_lists_counts = _count_by_read_id(con, "custom_list_items", all_candidate_read_ids)
    loans_counts = _count_by_read_id(con, "book_loans", all_candidate_read_ids)
    active_loans_counts = _count_by_read_id(
        con,
        "book_loans",
        all_candidate_read_ids,
        extra_where="returned_at IS NULL",
    )
    challenge_prompts_counts = _count_by_read_id(
        con, "reading_challenge_prompts", all_candidate_read_ids
    )
    outcomes_counts = _count_by_read_id(
        con, "recommendation_outcomes", all_candidate_read_ids
    )

    groups: list[dict[str, Any]] = []
    for indices in candidate_clusters:
        cluster_reasons: set[str] = set()
        for pos, left in enumerate(indices):
            for right in indices[pos + 1 :]:
                a, b = (left, right) if left < right else (right, left)
                cluster_reasons.update(pair_reasons.get((a, b), set()))
        ordered_reasons = _sort_match_reasons(cluster_reasons or {"exact_identity"})

        ranked_members: list[tuple[tuple[int, tuple[int, int, float, Any, int]], dict[str, Any]]] = []
        active_loan_rows = 0
        for pos, idx in enumerate(indices):
            row = projected_reads[idx]
            rid = int(row["id"])
            counts = {
                "completions": completions_counts.get(rid, 0),
                "quotes": quotes_counts.get(rid, 0),
                "custom_lists": custom_lists_counts.get(rid, 0),
                "loans": loans_counts.get(rid, 0),
                "active_loans": active_loans_counts.get(rid, 0),
                "challenge_prompts": challenge_prompts_counts.get(rid, 0),
                "recommendation_outcomes": outcomes_counts.get(rid, 0),
            }
            if counts["active_loans"] > 0:
                active_loan_rows += 1
            has_verified = rid in verified_read_ids or bool(
                str(row.get("openlibrary_work_id") or "").strip()
            )
            serialized = _serialize_candidate_read(
                row,
                counts=counts,
                has_verified_metadata=has_verified,
            )
            rank_key = _keeper_rank_key(
                row,
                counts=counts,
                has_verified_metadata=has_verified,
                position=pos,
            )
            ranked_members.append((rank_key, serialized))

        ranked_members.sort(key=lambda item: item[0])
        ordered_reads = [item[1] for item in ranked_members]
        sorted_ids = sorted(int(item["id"]) for item in ordered_reads)
        cluster_id = "dup-" + "-".join(str(rid) for rid in sorted_ids)
        groups.append(
            {
                "cluster_id": cluster_id,
                "match_reason": ordered_reasons[0],
                "match_reasons": ordered_reasons,
                "default_keeper_id": int(ordered_reads[0]["id"]),
                "has_active_loan_conflict": active_loan_rows >= 2,
                "reads": ordered_reads,
            }
        )

    groups.sort(
        key=lambda g: (
            MATCH_REASON_PRIORITY.get(str(g["match_reason"]), 99),
            str(g["reads"][0]["title"]).casefold(),
            int(g["default_keeper_id"]),
        )
    )
    return {
        "groups": groups,
        "total_groups": len(groups),
        "dismissed_pairs_count": len(dismissed_pairs),
    }


def _normalize_content_warnings_note(value: Any) -> str | None:
    if value is None:
        return None
    cleaned = str(value).replace("\r\n", "\n").replace("\r", "\n").strip()
    return cleaned or None


def _merge_content_warnings(values: Sequence[Any]) -> str | None:
    seen: set[str] = set()
    parts: list[str] = []
    for raw in values:
        cleaned = _normalize_content_warnings_note(raw)
        if not cleaned:
            continue
        key = cleaned.casefold()
        if key in seen:
            continue
        seen.add(key)
        parts.append(cleaned)
    if not parts:
        return None
    combined = "\n".join(parts)
    if len(combined) > MAX_CONTENT_WARNINGS_NOTE_LENGTH:
        combined = combined[:MAX_CONTENT_WARNINGS_NOTE_LENGTH].rstrip()
    return combined or None


def _merge_additional_authors(values: Sequence[Any]) -> str:
    seen: set[str] = set()
    parts: list[str] = []
    for raw in values:
        text = str(raw or "").strip()
        if not text:
            continue
        for segment in text.split(","):
            cleaned = " ".join(segment.split()).strip()
            if not cleaned:
                continue
            key = cleaned.casefold()
            if key in seen:
                continue
            seen.add(key)
            parts.append(cleaned)
    return ", ".join(parts)


def _merge_notes(primary: str, secondary: str) -> str:
    left = str(primary or "").strip()
    right = str(secondary or "").strip()
    if not right:
        return left
    if not left:
        return right
    if right.casefold() in left.casefold():
        return left
    if left.casefold() in right.casefold():
        return right
    return f"{left}\n{right}"


def _completion_dedupe_key(row: Mapping[str, Any]) -> tuple[str, float | None, str]:
    raw_read_at = str(row.get("read_at") or "").strip()
    raw_rating = row.get("rating")
    norm_rating = None if raw_rating is None else round(float(raw_rating), 4)
    raw_review = str(row.get("review") or "").strip()
    return (raw_read_at, norm_rating, raw_review)


def _quote_dedupe_key(row: Mapping[str, Any]) -> tuple[str, str, str]:
    return (
        " ".join(str(row.get("quote_text") or "").split()).casefold(),
        str(row.get("location_type") or "").strip().casefold(),
        str(row.get("location_value") or "").strip().casefold(),
    )


def merge_reading_history_entries(
    con: sqlite3.Connection,
    *,
    keeper_id: int,
    absorbed_ids: Sequence[int],
    overrides: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Atomically merge ``absorbed_ids`` into ``keeper_id`` on an active transaction connection."""
    overrides = overrides or {}
    if keeper_id <= 0:
        raise MergeNotFoundError("Keeper read entry not found.")

    clean_absorbed: list[int] = []
    seen_absorbed: set[int] = set()
    for raw_id in absorbed_ids:
        rid = int(raw_id)
        if rid <= 0:
            raise DuplicateMergeError("All absorbed read IDs must be positive integers.")
        if rid == keeper_id:
            raise DuplicateMergeError("Keeper read ID cannot also be in absorbed_ids.")
        if rid not in seen_absorbed:
            seen_absorbed.add(rid)
            clean_absorbed.append(rid)

    if not clean_absorbed:
        raise DuplicateMergeError("Provide at least one absorbed read ID to merge.")

    all_ids = [keeper_id, *clean_absorbed]
    placeholders = ",".join("?" for _ in all_ids)
    fetched = con.execute(
        f"SELECT * FROM reads WHERE id IN ({placeholders})",
        all_ids,
    ).fetchall()
    rows_by_id = {int(row["id"]): dict(row) for row in fetched}
    missing = [rid for rid in all_ids if rid not in rows_by_id]
    if missing:
        raise MergeNotFoundError(
            f"Read entries not found: {', '.join(str(rid) for rid in missing)}."
        )

    keeper_row = rows_by_id[keeper_id]
    absorbed_rows = [rows_by_id[rid] for rid in clean_absorbed]
    all_rows = [keeper_row, *absorbed_rows]

    # 1. Check active loan conflicts before any mutation (protects idx_book_loans_active_read).
    if _table_exists(con, "book_loans"):
        active_loans = con.execute(
            f"SELECT id, read_id, counterparty, direction FROM book_loans "
            f"WHERE read_id IN ({placeholders}) AND returned_at IS NULL",
            all_ids,
        ).fetchall()
        if len(active_loans) > 1:
            raise ActiveLoanConflictError(
                "Cannot merge books because multiple entries have active unreturned loans. "
                "Return one loan first before merging."
            )

    # Snapshot read_metadata before any deletes (read_metadata has ON DELETE CASCADE).
    has_read_metadata = _table_exists(con, "read_metadata")
    keeper_meta = None
    absorbed_meta_source = None
    if has_read_metadata:
        keeper_meta_row = con.execute(
            "SELECT * FROM read_metadata WHERE read_id=?",
            (keeper_id,),
        ).fetchone()
        keeper_meta = dict(keeper_meta_row) if keeper_meta_row else None
        if not keeper_meta or not str(keeper_meta.get("verified_work_id") or "").strip():
            abs_placeholders = ",".join("?" for _ in clean_absorbed)
            abs_meta_rows = [
                dict(row)
                for row in con.execute(
                    f"SELECT * FROM read_metadata WHERE read_id IN ({abs_placeholders})",
                    clean_absorbed,
                ).fetchall()
            ]
            # Prefer a row with a non-empty verified_work_id
            abs_meta_rows.sort(
                key=lambda r: (
                    0 if str(r.get("verified_work_id") or "").strip() else 1,
                    clean_absorbed.index(int(r["read_id"])),
                )
            )
            if abs_meta_rows:
                absorbed_meta_source = abs_meta_rows[0]

    abs_placeholders = ",".join("?" for _ in clean_absorbed)
    summary: dict[str, int] = {
        "completions_moved": 0,
        "completions_deduplicated": 0,
        "quotes_moved": 0,
        "quotes_deduplicated": 0,
        "custom_lists_moved": 0,
        "custom_lists_merged": 0,
        "loans_moved": 0,
        "challenge_prompts_moved": 0,
        "recommendation_outcomes_moved": 0,
        "association_evidence_moved": 0,
    }

    # 2a. Re-parent read_completions (skipping exact duplicates).
    if _table_exists(con, "read_completions"):
        keeper_completions = [
            dict(row)
            for row in con.execute(
                "SELECT id, read_at, rating, review FROM read_completions WHERE read_id=?",
                (keeper_id,),
            ).fetchall()
        ]
        seen_completions = {_completion_dedupe_key(row) for row in keeper_completions}
        absorbed_completions = [
            dict(row)
            for row in con.execute(
                f"SELECT id, read_at, rating, review FROM read_completions "
                f"WHERE read_id IN ({abs_placeholders}) ORDER BY id ASC",
                clean_absorbed,
            ).fetchall()
        ]
        for comp in absorbed_completions:
            key = _completion_dedupe_key(comp)
            if key in seen_completions:
                con.execute("DELETE FROM read_completions WHERE id=?", (int(comp["id"]),))
                summary["completions_deduplicated"] += 1
            else:
                con.execute(
                    "UPDATE read_completions SET read_id=? WHERE id=?",
                    (keeper_id, int(comp["id"])),
                )
                seen_completions.add(key)
                summary["completions_moved"] += 1

    # 2b. Re-parent book_quotes (skipping exact duplicates).
    if _table_exists(con, "book_quotes"):
        keeper_quotes = [
            dict(row)
            for row in con.execute(
                "SELECT id, quote_text, location_type, location_value, note "
                "FROM book_quotes WHERE read_id=?",
                (keeper_id,),
            ).fetchall()
        ]
        keeper_quotes_by_key = {_quote_dedupe_key(row): row for row in keeper_quotes}
        absorbed_quotes = [
            dict(row)
            for row in con.execute(
                f"SELECT id, quote_text, location_type, location_value, note "
                f"FROM book_quotes WHERE read_id IN ({abs_placeholders}) ORDER BY id ASC",
                clean_absorbed,
            ).fetchall()
        ]
        for quote in absorbed_quotes:
            qkey = _quote_dedupe_key(quote)
            existing_quote = keeper_quotes_by_key.get(qkey)
            if existing_quote is not None:
                merged_note = _merge_notes(
                    str(existing_quote.get("note") or ""),
                    str(quote.get("note") or ""),
                )
                if merged_note != str(existing_quote.get("note") or ""):
                    con.execute(
                        "UPDATE book_quotes SET note=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                        (merged_note, int(existing_quote["id"])),
                    )
                    existing_quote["note"] = merged_note
                con.execute("DELETE FROM book_quotes WHERE id=?", (int(quote["id"]),))
                summary["quotes_deduplicated"] += 1
            else:
                con.execute(
                    "UPDATE book_quotes SET read_id=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (keeper_id, int(quote["id"])),
                )
                keeper_quotes_by_key[qkey] = quote
                summary["quotes_moved"] += 1

    # 2c. Re-parent custom_list_items (merging notes when both belong to the same list_id).
    if _table_exists(con, "custom_list_items"):
        keeper_list_items = {
            int(row["list_id"]): dict(row)
            for row in con.execute(
                "SELECT id, list_id, note FROM custom_list_items WHERE read_id=?",
                (keeper_id,),
            ).fetchall()
        }
        absorbed_list_items = [
            dict(row)
            for row in con.execute(
                f"SELECT id, list_id, note FROM custom_list_items "
                f"WHERE read_id IN ({abs_placeholders}) ORDER BY id ASC",
                clean_absorbed,
            ).fetchall()
        ]
        for item in absorbed_list_items:
            list_id = int(item["list_id"])
            existing_item = keeper_list_items.get(list_id)
            if existing_item is not None:
                merged_note = _merge_notes(
                    str(existing_item.get("note") or ""),
                    str(item.get("note") or ""),
                )
                if merged_note != str(existing_item.get("note") or ""):
                    con.execute(
                        "UPDATE custom_list_items SET note=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                        (merged_note, int(existing_item["id"])),
                    )
                    existing_item["note"] = merged_note
                con.execute("DELETE FROM custom_list_items WHERE id=?", (int(item["id"]),))
                summary["custom_lists_merged"] += 1
            else:
                con.execute(
                    "UPDATE custom_list_items SET read_id=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (keeper_id, int(item["id"])),
                )
                keeper_list_items[list_id] = item
                summary["custom_lists_moved"] += 1

    # 2d. Re-parent book_loans.
    if _table_exists(con, "book_loans"):
        cur = con.execute(
            f"UPDATE book_loans SET read_id=?, updated_at=CURRENT_TIMESTAMP "
            f"WHERE read_id IN ({abs_placeholders})",
            [keeper_id, *clean_absorbed],
        )
        summary["loans_moved"] = max(0, cur.rowcount)

    # 2e. Re-point reading_challenge_prompts.
    if _table_exists(con, "reading_challenge_prompts"):
        cur = con.execute(
            f"UPDATE reading_challenge_prompts SET read_id=?, updated_at=CURRENT_TIMESTAMP "
            f"WHERE read_id IN ({abs_placeholders})",
            [keeper_id, *clean_absorbed],
        )
        summary["challenge_prompts_moved"] = max(0, cur.rowcount)

    # 2f. Re-point recommendation_outcomes.
    if _table_exists(con, "recommendation_outcomes"):
        cur = con.execute(
            f"UPDATE recommendation_outcomes SET read_id=? "
            f"WHERE read_id IN ({abs_placeholders})",
            [keeper_id, *clean_absorbed],
        )
        summary["recommendation_outcomes_moved"] = max(0, cur.rowcount)

    # 2g. Transfer non-conflicting association_evidence rows.
    if _table_exists(con, "association_evidence"):
        moved_evidence = 0
        for abs_id in clean_absorbed:
            cur = con.execute(
                "UPDATE OR IGNORE association_evidence SET seed_read_id=? "
                "WHERE seed_read_id=?",
                (keeper_id, abs_id),
            )
            moved_evidence += max(0, cur.rowcount)
            con.execute(
                "DELETE FROM association_evidence WHERE seed_read_id=?",
                (abs_id,),
            )
        summary["association_evidence_moved"] = moved_evidence

    # 2h. Copy read_metadata from absorbed row if keeper lacks enrichment.
    if has_read_metadata and absorbed_meta_source is not None:
        con.execute(
            "INSERT OR REPLACE INTO read_metadata "
            "(read_id, verified_work_id, identity_provider, identity_provider_id, "
            "identity_evidence, metadata_provenance, identity_hash, description, "
            "description_kind, genres, cover_url, release_date, date_kind, metadata_checked_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                keeper_id,
                absorbed_meta_source["verified_work_id"],
                absorbed_meta_source["identity_provider"],
                absorbed_meta_source["identity_provider_id"],
                absorbed_meta_source["identity_evidence"],
                absorbed_meta_source["metadata_provenance"],
                absorbed_meta_source["identity_hash"],
                absorbed_meta_source["description"],
                absorbed_meta_source["description_kind"],
                absorbed_meta_source["genres"],
                absorbed_meta_source["cover_url"],
                absorbed_meta_source["release_date"],
                absorbed_meta_source["date_kind"],
                absorbed_meta_source["metadata_checked_at"],
            ),
        )
        if not str(keeper_row.get("openlibrary_work_id") or "").strip():
            source_ol = str(
                rows_by_id[int(absorbed_meta_source["read_id"])].get(
                    "openlibrary_work_id"
                )
                or ""
            ).strip()
            if source_ol:
                con.execute(
                    "UPDATE reads SET openlibrary_work_id=? WHERE id=?",
                    (source_ol, keeper_id),
                )

    # 2i. Delete stale embeddings for absorbed reads.
    if _table_exists(con, "embeddings"):
        con.execute(
            f"DELETE FROM embeddings WHERE entity_type='read' AND entity_id IN ({abs_placeholders})",
            clean_absorbed,
        )

    # 3. Delete absorbed rows from reads (frees UNIQUE(title, author) before updating keeper).
    con.execute(
        f"DELETE FROM reads WHERE id IN ({abs_placeholders})",
        clean_absorbed,
    )

    # 4. Compute unioned scalar fields + explicit overrides for keeper.
    next_title = (
        str(overrides["title"]).strip()
        if "title" in overrides and overrides["title"] is not None
        else str(keeper_row["title"])
    )
    if not next_title:
        raise DuplicateMergeError("Title cannot be empty.")

    next_author = (
        str(overrides["author"]).strip()
        if "author" in overrides and overrides["author"] is not None
        else str(keeper_row["author"])
    )
    if not next_author:
        raise DuplicateMergeError("Author cannot be empty.")

    next_additional_authors = _merge_additional_authors(
        [row.get("additional_authors") for row in all_rows]
    )

    if "isbn" in overrides:
        raw_isbn = overrides["isbn"]
        next_isbn = str(raw_isbn).strip() or None if raw_isbn is not None else None
    else:
        next_isbn = next(
            (
                str(row.get("isbn") or "").strip()
                for row in all_rows
                if str(row.get("isbn") or "").strip()
            ),
            None,
        )

    if "page_count" in overrides:
        next_page_count = overrides["page_count"]
    else:
        next_page_count = next(
            (row.get("page_count") for row in all_rows if row.get("page_count") is not None),
            None,
        )

    if "book_format" in overrides:
        next_book_format = normalize_book_format(overrides["book_format"])
    else:
        next_book_format = next(
            (
                normalize_book_format(row.get("book_format"))
                for row in all_rows
                if normalize_book_format(row.get("book_format")) is not None
            ),
            None,
        )

    if "owned" in overrides and overrides["owned"] is not None:
        next_owned = int(bool(overrides["owned"]))
    else:
        next_owned = int(any(bool(row.get("owned")) for row in all_rows))

    if (
        "exclude_from_recommendations" in overrides
        and overrides["exclude_from_recommendations"] is not None
    ):
        next_exclude = int(bool(overrides["exclude_from_recommendations"]))
    else:
        next_exclude = int(bool(keeper_row.get("exclude_from_recommendations")))

    combined_tags_raw: list[str] = []
    for row in all_rows:
        combined_tags_raw.extend(parse_stored_personal_tags(row.get("tags")))
    next_tags = normalize_personal_tags(combined_tags_raw)
    next_tags_json = json.dumps(next_tags, ensure_ascii=False)

    next_content_warnings = _merge_content_warnings(
        [row.get("content_warnings") for row in all_rows]
    )

    next_source = str(keeper_row.get("source") or "manual")
    if next_source == "demo":
        next_source = "manual_history"

    # Update keeper row; if title/author/isbn changed, read_metadata_clear_on_source_identity_change
    # fires automatically to clear stale work IDs for clean re-verification.
    try:
        con.execute(
            "UPDATE reads SET title=?, author=?, additional_authors=?, isbn=?, "
            "page_count=?, tags=?, owned=?, book_format=?, content_warnings=?, "
            "exclude_from_recommendations=?, source=? WHERE id=?",
            (
                next_title,
                next_author,
                next_additional_authors,
                next_isbn,
                next_page_count,
                next_tags_json,
                next_owned,
                next_book_format,
                next_content_warnings,
                next_exclude,
                next_source,
                keeper_id,
            ),
        )
    except sqlite3.IntegrityError as exc:
        raise MergeUniqueConflictError(
            "Another book in your reading history already uses that exact title and author."
        ) from exc

    # 5. Resynchronize keeper summary read_at/rating/review from completions, then apply explicit overrides.
    synced = sync_read_from_completions(con, keeper_id)
    if synced is None:
        # Fallback if read_completions had no rows for any merged read
        fallback_read_at = next(
            (row.get("read_at") for row in all_rows if row.get("read_at")),
            None,
        )
        fallback_rating = next(
            (row.get("rating") for row in all_rows if row.get("rating") is not None),
            None,
        )
        fallback_review = next(
            (str(row.get("review") or "") for row in all_rows if str(row.get("review") or "").strip()),
            "",
        )
        con.execute(
            "UPDATE reads SET read_at=?, rating=?, review=? WHERE id=?",
            (fallback_read_at, fallback_rating, fallback_review, keeper_id),
        )

    rating_override = "rating" in overrides
    review_override = "review" in overrides
    if rating_override or review_override:
        current_keeper = dict(
            con.execute(
                "SELECT read_at, rating, review, source FROM reads WHERE id=?",
                (keeper_id,),
            ).fetchone()
        )
        final_rating = (
            overrides["rating"] if rating_override else current_keeper.get("rating")
        )
        final_review = (
            str(overrides["review"] or "")
            if review_override
            else str(current_keeper.get("review") or "")
        )
        con.execute(
            "UPDATE reads SET rating=?, review=? WHERE id=?",
            (final_rating, final_review, keeper_id),
        )
        sync_latest_completion_from_read(
            con,
            keeper_id,
            read_at=current_keeper.get("read_at"),
            rating=final_rating,
            review=final_review,
            source=str(current_keeper.get("source") or next_source),
            read_at_updated=False,
            rating_updated=rating_override,
            review_updated=review_override,
        )
        sync_read_from_completions(con, keeper_id)

    # 6. Prune dismissed pairs referencing absorbed reads.
    _prune_dismissed_pairs_for_deleted_reads(con, clean_absorbed)

    updated_keeper = dict(
        con.execute("SELECT * FROM reads WHERE id=?", (keeper_id,)).fetchone()
    )
    completions = fetch_read_completions_map(con, [keeper_id]).get(keeper_id, [])

    return {
        "keeper_row": updated_keeper,
        "completions": completions,
        "absorbed_ids": clean_absorbed,
        "summary": summary,
    }
