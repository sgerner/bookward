"""On-demand duplicate detection and atomic guided merge for Reading History."""

from __future__ import annotations

import json
import re
import sqlite3
from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import Any

from .book_awards import award_dedupe_key, fetch_awards_by_read_ids
from .book_companion_links import (
    companion_link_dedupe_key,
    fetch_companion_links_by_read_ids,
)
from .book_components import (
    component_dedupe_key,
    fetch_components_by_read_ids,
    merge_component_metadata_if_compatible,
)
from .book_copies import (
    book_copies_table_exists,
    copy_dedupe_key,
    ensure_primary_copy_materialized,
    fetch_copies_by_read_ids,
    has_any_copy_metadata,
    normalize_copy_isbn,
    sync_parent_from_primary_copy,
    sync_primary_copy_from_parent,
)
from .book_format import normalize_book_format
from .book_relationships import reparent_book_relationships_in_connection
from .covers import user_safe_cover_url, validate_user_cover_url
from .custom_lists import (
    MAX_CUSTOM_LIST_ITEM_NOTE_LENGTH,
    _compact_list_positions_in_connection,
)
from .database import (
    MAX_CONTRIBUTOR_CREDIT_LENGTH,
    normalize_audio_minutes,
    normalize_contributor_credit,
    fetch_read_completions_map,
    private_setting,
    sync_latest_completion_from_read,
    stamp_completion_metadata_from_parent,
    sync_read_from_completions,
    upsert_setting,
)
from .identity import (
    BookRowIdentityMatcher,
    ReadIdentityIndex,
    WorkIdentityIndex,
    book_canonical_author_key,
    book_catalog_title_identity_key,
    book_openlibrary_work_id,
    book_row_exact_and_prefix_match_keys,
    read_metadata_identity_hash,
)
from .ingestion import (
    clear_read_catalog_metadata,
    read_catalog_author_support,
    read_identity_rows_with_current_verified_work_ids,
    verified_read_metadata_identity,
)
from .isbn import canonical_isbn
from .mood_pace import (
    merge_moods,
    normalize_pace,
    serialize_moods_for_storage,
    validate_moods_input,
    validate_pace_input,
)
from .review_dimensions import (
    merge_review_dimensions,
    serialize_review_dimensions_for_storage,
    validate_review_dimensions_input,
)
from .personal_tags import normalize_personal_tags, parse_stored_personal_tags
from .publisher_metadata import normalize_imprint, normalize_publisher
from .read_profile import _duplicate_read_sort_key
from .world_coverage import normalize_country, normalize_original_language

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


class ContentWarningsMergeConflictError(DuplicateMergeError):
    """Raised when combining content warnings exceeds the 1000-character limit."""

    def __init__(
        self,
        message: str,
        *,
        combined_length: int,
        max_length: int = MAX_CONTENT_WARNINGS_NOTE_LENGTH,
    ) -> None:
        super().__init__(message, status_code=409)
        self.combined_length = combined_length
        self.max_length = max_length


class CustomListNoteConflictError(DuplicateMergeError):
    """Raised when combining custom list item notes exceeds the 500-character limit."""

    def __init__(
        self,
        message: str,
        *,
        conflicts: list[dict[str, Any]] | None = None,
    ) -> None:
        super().__init__(message, status_code=409)
        self.conflicts = conflicts or []


def _table_exists(con: sqlite3.Connection, table_name: str) -> bool:
    found = con.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (table_name,),
    ).fetchone()
    return found is not None


def _table_columns(con: sqlite3.Connection, table_name: str) -> set[str]:
    if not _table_exists(con, table_name):
        return set()
    return {
        str(row["name"])
        for row in con.execute(f"PRAGMA table_info({table_name})").fetchall()
    }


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
    reads_columns = _table_columns(con, "reads")
    optional_credit_cols = [
        col for col in ("narrator", "translator", "audio_minutes") if col in reads_columns
    ]
    if has_meta:
        optional_select = "".join(f"r.{col}, " for col in optional_credit_cols)
        raw_reads = [
            dict(row)
            for row in con.execute(
                "SELECT r.id, r.title, r.author, r.rating, r.read_at, r.isbn, "
                "r.source, r.created_at, r.openlibrary_work_id, "
                "r.additional_authors, r.review, r.exclude_from_recommendations, "
                f"r.tags, r.page_count, r.owned, r.book_format, {optional_select}"
                "r.content_warnings, "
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
        optional_select = "".join(f"{col}, " for col in optional_credit_cols)
        raw_reads = [
            dict(row)
            for row in con.execute(
                "SELECT id, title, author, rating, read_at, isbn, source, created_at, "
                "openlibrary_work_id, additional_authors, review, "
                f"exclude_from_recommendations, tags, page_count, owned, book_format, {optional_select}"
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
        "audio_minutes": normalize_audio_minutes(row.get("audio_minutes")),
        "tags": parse_stored_personal_tags(row.get("tags")),
        "owned": bool(row.get("owned")),
        "book_format": normalize_book_format(row.get("book_format")),
        "narrator": normalize_contributor_credit(row.get("narrator")),
        "translator": normalize_contributor_credit(row.get("translator")),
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
            "active_holds": int(counts.get("active_holds", 0)),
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
        allow_unknown_author_read_title_wildcards=True,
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
    active_holds_counts = _count_by_read_id(
        con,
        "book_loans",
        all_candidate_read_ids,
        extra_where="returned_at IS NULL AND direction = 'hold'",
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
                "active_holds": active_holds_counts.get(rid, 0),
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


def _merge_contributor_credits(
    values: Sequence[Any], *, max_length: int = MAX_CONTRIBUTOR_CREDIT_LENGTH
) -> str | None:
    seen: set[str] = set()
    parts: list[str] = []
    for raw in values:
        normalized = normalize_contributor_credit(raw, max_length=max_length)
        if not normalized:
            continue
        for segment in normalized.split(","):
            cleaned = normalize_contributor_credit(segment, max_length=max_length)
            if not cleaned:
                continue
            key = cleaned.casefold()
            if key in seen:
                continue
            seen.add(key)
            parts.append(cleaned)
    if not parts:
        return None
    combined = ", ".join(parts)
    if len(combined) > max_length:
        raise DuplicateMergeError(
            f"Combined contributor credits exceed {max_length} characters. "
            "Shorten the narrator or translator credits before merging.",
            status_code=409,
        )
    return combined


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
        raise ContentWarningsMergeConflictError(
            f"Cannot merge books: combining content warnings would be {len(combined)} "
            f"characters (limit is {MAX_CONTENT_WARNINGS_NOTE_LENGTH}). "
            f"Shorten or combine the content warnings before merging.",
            combined_length=len(combined),
            max_length=MAX_CONTENT_WARNINGS_NOTE_LENGTH,
        )
    return combined or None


def _select_merged_page_count(
    all_rows: Sequence[Mapping[str, Any]],
    next_isbn: str | None,
) -> int | None:
    """Select the merged page count scoped to the target ISBN edition."""
    if not all_rows:
        return None
    target_isbn = canonical_isbn(next_isbn)
    if target_isbn:
        for row in all_rows:
            page_count = row.get("page_count")
            if page_count is not None and canonical_isbn(row.get("isbn")) == target_isbn:
                return int(page_count)
        keeper = all_rows[0]
        if not canonical_isbn(keeper.get("isbn")) and keeper.get("page_count") is not None:
            return int(keeper["page_count"])
        return None
    if all(not canonical_isbn(row.get("isbn")) for row in all_rows):
        return next(
            (int(row["page_count"]) for row in all_rows if row.get("page_count") is not None),
            None,
        )
    keeper = all_rows[0]
    if not canonical_isbn(keeper.get("isbn")) and keeper.get("page_count") is not None:
        return int(keeper["page_count"])
    return None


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


_QUOTE_REVIEW_COLUMNS = (
    "review_state",
    "review_interval_days",
    "review_count",
    "next_review_at",
    "last_reviewed_at",
)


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


_COPY_SCALAR_FIELDS = (
    "shelf_location",
    "acquisition_source",
    "acquired_at",
    "purchase_price",
    "copy_condition",
)


def _normalized_copy_field(row: Mapping[str, Any], field: str) -> str | None:
    raw = row.get(field)
    if field == "book_format":
        return normalize_book_format(raw)
    if field == "isbn":
        return normalize_copy_isbn(raw)
    if raw is None:
        return None
    text = str(raw).strip()
    return text or None


def _is_complementary_copy_metadata(
    primary: Mapping[str, Any],
    candidate: Mapping[str, Any],
) -> bool:
    """Return True when candidate copy metadata can fold into primary without conflict."""
    for field in ("book_format", "isbn", *_COPY_SCALAR_FIELDS):
        p_val = _normalized_copy_field(primary, field)
        c_val = _normalized_copy_field(candidate, field)
        if p_val is not None and c_val is not None and p_val != c_val:
            return False

    p_status = _normalized_copy_field(primary, "inventory_status")
    c_status = _normalized_copy_field(candidate, "inventory_status")
    if p_status is not None and c_status is not None and p_status != c_status:
        p_date = _normalized_copy_field(primary, "last_verified_at") or ""
        c_date = _normalized_copy_field(candidate, "last_verified_at") or ""
        if p_date == c_date:
            return False
    return True


def _fold_complementary_copy_metadata(
    primary: dict[str, Any],
    candidate: Mapping[str, Any],
) -> None:
    """Fold non-conflicting copy fields and newer verification observations into primary."""
    for field in ("book_format", "isbn", *_COPY_SCALAR_FIELDS):
        if _normalized_copy_field(primary, field) is None:
            c_val = _normalized_copy_field(candidate, field)
            if c_val is not None:
                primary[field] = c_val

    p_status = _normalized_copy_field(primary, "inventory_status")
    c_status = _normalized_copy_field(candidate, "inventory_status")
    p_date = _normalized_copy_field(primary, "last_verified_at") or ""
    c_date = _normalized_copy_field(candidate, "last_verified_at") or ""
    if c_status is not None:
        if p_status is None or c_date > p_date:
            primary["inventory_status"] = c_status
            primary["last_verified_at"] = c_date or None
    elif p_status is None and c_date and c_date > p_date:
        primary["last_verified_at"] = c_date


def _shares_original_identity(source: Mapping[str, Any], keeper: Mapping[str, Any]) -> bool:
    """Check a link established before the keeper inherited any identifiers."""
    if source["id"] == keeper["id"]:
        return True
    source_work, keeper_work = book_openlibrary_work_id(source), book_openlibrary_work_id(keeper)
    if source_work and keeper_work:
        return source_work == keeper_work
    isbn = canonical_isbn(source.get("isbn"))
    return bool(isbn and isbn == canonical_isbn(keeper.get("isbn")))


def _eligible_merged_metadata(
    source: Mapping[str, Any],
    keeper: Mapping[str, Any],
    merged: Mapping[str, Any],
    metadata: Mapping[str, Any],
) -> bool:
    """Do not promote a cached ISBN result to evidence for a different copy."""
    work = book_openlibrary_work_id({"openlibrary_work_id": metadata.get("verified_work_id")})
    source_work = book_openlibrary_work_id(source)
    merged_work = book_openlibrary_work_id(merged)
    if merged_work and (
        (work and work != merged_work)
        or (source_work and source_work != merged_work)
    ):
        return False
    if metadata.get("identity_evidence") == "{}":
        # Legacy records and classification-only updates lack a field check.
        # A user-confirmed merge may carry an explicit work ID across editions.
        return bool(
            _shares_original_identity(source, keeper)
            or (work and book_openlibrary_work_id(source) == work == merged_work)
            or not (source.get("isbn") or keeper.get("isbn") or merged_work)
        )
    if not _shares_original_identity(source, keeper):
        return False
    if not verified_read_metadata_identity(source, metadata):
        return False
    updated = {**metadata, "identity_hash": read_metadata_identity_hash(merged)}
    return bool(verified_read_metadata_identity(merged, updated))


def _transferable_metadata_fields(
    merged: Mapping[str, Any], metadata: Mapping[str, Any],
) -> set[tuple[str, str, str]]:
    """Retain only evidence still attributed to the field being transferred."""
    kind = verified_read_metadata_identity(merged, metadata)
    if not kind:
        return set()
    work = metadata["verified_work_id"]
    # The identity record can be from one provider while the field combines
    # both ISBN lookups. The field's own exact source list is authoritative.
    try:
        provenance = json.loads(metadata.get("metadata_provenance") or "{}")
    except (TypeError, ValueError):
        return set()
    fields = provenance.get("fields") if isinstance(provenance, dict) else None
    if not isinstance(fields, dict):
        return set()
    pairs: set[tuple[str, str, str]] = set()
    for field in ("description", "genres", "cover_url", "release_date"):
        info = fields.get(field)
        if not isinstance(info, dict):
            continue
        sources = info.get("sources")
        if not isinstance(sources, list):
            sources = [info]
        for item in sources:
            if not isinstance(item, dict):
                continue
            provider, provider_id = item.get("provider"), item.get("provider_id")
            if provider not in ("openlibrary", "google_books") or not isinstance(provider_id, str) or not provider_id:
                continue
            if kind == "verified_work_id" and (provider, provider_id) != ("openlibrary", work):
                continue
            if provider == "openlibrary":
                expected = work or book_openlibrary_work_id(merged)
                if expected and book_openlibrary_work_id({"openlibrary_work_id": provider_id}) != expected:
                    continue
            pairs.add((field, provider, provider_id))
    return pairs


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
    metadata: dict[str, str | None] = {}
    if "recommended_by" in keeper_row:
        rec_values = {
            row["recommended_by"]
            for row in all_rows
            if row["recommended_by"] not in (None, "")
        }
        if len(rec_values) > 1:
            raise DuplicateMergeError(
                "These books have different recommended by values. "
                "Edit them to agree before merging.",
                status_code=409,
            )
        if rec_values:
            metadata["recommended_by"] = rec_values.pop()
    has_book_copies_table = book_copies_table_exists(con)
    copies_by_read = (
        fetch_copies_by_read_ids(con, [keeper_id, *clean_absorbed])
        if has_book_copies_table
        else {}
    )
    keeper_existing_copies = copies_by_read.get(keeper_id, [])
    primary_copy_source = (
        keeper_existing_copies[0] if keeper_existing_copies else keeper_row
    )
    primary_copy_state: dict[str, Any] = {
        "book_format": _normalized_copy_field(primary_copy_source, "book_format"),
        "isbn": _normalized_copy_field(primary_copy_source, "isbn"),
        "shelf_location": _normalized_copy_field(primary_copy_source, "shelf_location"),
        "acquisition_source": _normalized_copy_field(
            primary_copy_source, "acquisition_source"
        ),
        "acquired_at": _normalized_copy_field(primary_copy_source, "acquired_at"),
        "purchase_price": _normalized_copy_field(primary_copy_source, "purchase_price"),
        "copy_condition": _normalized_copy_field(primary_copy_source, "copy_condition"),
        "inventory_status": _normalized_copy_field(
            primary_copy_source, "inventory_status"
        ),
        "last_verified_at": _normalized_copy_field(
            primary_copy_source, "last_verified_at"
        ),
    }
    folded_absorbed_copy_ids: set[int] = set()
    for absorbed_row in absorbed_rows:
        absorbed_id = int(absorbed_row["id"])
        if copies_by_read.get(absorbed_id):
            continue
        if not has_any_copy_metadata(absorbed_row):
            continue
        if _is_complementary_copy_metadata(primary_copy_state, absorbed_row):
            _fold_complementary_copy_metadata(primary_copy_state, absorbed_row)
            folded_absorbed_copy_ids.add(absorbed_id)

    for field in _COPY_SCALAR_FIELDS:
        if field not in keeper_row:
            continue
        if primary_copy_state[field] is not None or keeper_row.get(field) not in (None, ""):
            metadata[field] = primary_copy_state[field]
    if "inventory_status" in keeper_row:
        metadata["inventory_status"] = primary_copy_state["inventory_status"]
        metadata["last_verified_at"] = primary_copy_state["last_verified_at"]
    for field in ("narrator", "translator"):
        metadata[field] = (
            normalize_contributor_credit(overrides[field])
            if field in overrides
            else _merge_contributor_credits([row[field] for row in all_rows])
        )
    for field, normalize in (
        ("original_language", normalize_original_language),
        ("country", normalize_country),
        ("publisher", normalize_publisher),
        ("imprint", normalize_imprint),
    ):
        if field in keeper_row:
            metadata[field] = next(
                (value for row in all_rows if (value := normalize(row.get(field)))), None
            )

    has_audio_minutes_col = "audio_minutes" in keeper_row
    if "audio_minutes" in overrides:
        next_audio_minutes = normalize_audio_minutes(overrides["audio_minutes"])
    elif has_audio_minutes_col:
        audio_values = {
            val
            for row in all_rows
            if (val := normalize_audio_minutes(row.get("audio_minutes"))) is not None
        }
        if len(audio_values) > 1:
            raise DuplicateMergeError(
                "These books have different audio duration values. "
                "Edit them to agree or choose a duration override before merging.",
                status_code=409,
            )
        next_audio_minutes = audio_values.pop() if audio_values else None
    else:
        next_audio_minutes = None

    has_custom_cover_url_col = "custom_cover_url" in keeper_row
    if "custom_cover_url" in overrides:
        try:
            next_custom_cover_url = validate_user_cover_url(
                overrides["custom_cover_url"]
            )
        except ValueError as exc:
            raise DuplicateMergeError(str(exc)) from exc
    elif has_custom_cover_url_col:
        next_custom_cover_url = next(
            (
                cover_val
                for row in all_rows
                if (cover_val := user_safe_cover_url(row.get("custom_cover_url")))
            ),
            None,
        )
    else:
        next_custom_cover_url = None

    # Pre-validate scalar overrides and conflict-prone note merges before any DB mutation.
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

    if "content_warnings" in overrides:
        next_content_warnings = _normalize_content_warnings_note(
            overrides["content_warnings"]
        )
        if (
            next_content_warnings is not None
            and len(next_content_warnings) > MAX_CONTENT_WARNINGS_NOTE_LENGTH
        ):
            raise DuplicateMergeError(
                f"Content warnings note must be {MAX_CONTENT_WARNINGS_NOTE_LENGTH} characters or fewer."
            )
    else:
        next_content_warnings = _merge_content_warnings(
            [row.get("content_warnings") for row in all_rows]
        )

    if "pace" in overrides:
        try:
            next_pace = validate_pace_input(overrides["pace"])
        except ValueError as exc:
            raise DuplicateMergeError(str(exc)) from exc
    else:
        next_pace = next(
            (
                normalize_pace(row.get("pace"))
                for row in all_rows
                if normalize_pace(row.get("pace")) is not None
            ),
            None,
        )

    if "moods" in overrides:
        try:
            next_moods = validate_moods_input(overrides["moods"])
        except ValueError as exc:
            raise DuplicateMergeError(str(exc)) from exc
    else:
        next_moods = merge_moods(*(row.get("moods") for row in all_rows))
    next_moods_json = serialize_moods_for_storage(next_moods)

    if "review_dimensions" in overrides:
        try:
            next_review_dimensions = validate_review_dimensions_input(
                overrides["review_dimensions"]
            )
        except ValueError as exc:
            raise DuplicateMergeError(str(exc)) from exc
    else:
        next_review_dimensions = merge_review_dimensions(
            *(row.get("review_dimensions") for row in all_rows)
        )
    next_review_dimensions_json = serialize_review_dimensions_for_storage(
        next_review_dimensions
    )

    # 1. Check active loan conflicts before any mutation (protects idx_book_loans_active_read).
    if _table_exists(con, "book_loans"):
        active_loans = con.execute(
            f"SELECT id, read_id, counterparty, direction FROM book_loans "
            f"WHERE read_id IN ({placeholders}) AND returned_at IS NULL",
            all_ids,
        ).fetchall()
        if len(active_loans) > 1:
            raise ActiveLoanConflictError(
                "Cannot merge books because multiple entries have active loans or holds. "
                "Return one loan or cancel one hold first before merging."
            )

    abs_placeholders = ",".join("?" for _ in clean_absorbed)

    # 1b. Plan custom_list_items moves/merges and reject combined notes > 500 chars before mutating.
    has_custom_list_items = _table_exists(con, "custom_list_items")
    has_custom_lists = _table_exists(con, "custom_lists")
    planned_list_actions: list[tuple[str, int, int, int | None, str | None]] = []
    if has_custom_list_items:
        if has_custom_lists:
            keeper_list_rows = con.execute(
                "SELECT cli.id, cli.list_id, cli.note, cl.name AS list_name "
                "FROM custom_list_items cli "
                "LEFT JOIN custom_lists cl ON cl.id = cli.list_id "
                "WHERE cli.read_id=?",
                (keeper_id,),
            ).fetchall()
            absorbed_list_rows = con.execute(
                "SELECT cli.id, cli.list_id, cli.note, cl.name AS list_name "
                "FROM custom_list_items cli "
                "LEFT JOIN custom_lists cl ON cl.id = cli.list_id "
                f"WHERE cli.read_id IN ({abs_placeholders}) ORDER BY cli.id ASC",
                clean_absorbed,
            ).fetchall()
        else:
            keeper_list_rows = con.execute(
                "SELECT id, list_id, note, '' AS list_name FROM custom_list_items WHERE read_id=?",
                (keeper_id,),
            ).fetchall()
            absorbed_list_rows = con.execute(
                f"SELECT id, list_id, note, '' AS list_name FROM custom_list_items "
                f"WHERE read_id IN ({abs_placeholders}) ORDER BY id ASC",
                clean_absorbed,
            ).fetchall()

        simulated_list_items: dict[int, dict[str, Any]] = {
            int(row["list_id"]): {
                "id": int(row["id"]),
                "note": str(row["note"] or ""),
                "list_name": str(row["list_name"] or f"List #{int(row['list_id'])}"),
            }
            for row in keeper_list_rows
        }
        list_note_conflicts_by_list: dict[int, dict[str, Any]] = {}
        for row in absorbed_list_rows:
            item_id = int(row["id"])
            list_id = int(row["list_id"])
            list_name = str(row["list_name"] or f"List #{list_id}")
            item_note = str(row["note"] or "")
            existing_item = simulated_list_items.get(list_id)
            if existing_item is None:
                planned_list_actions.append(("move", item_id, list_id, None, None))
                simulated_list_items[list_id] = {
                    "id": item_id,
                    "note": item_note,
                    "list_name": list_name,
                }
            else:
                merged_note = _merge_notes(str(existing_item["note"]), item_note)
                if len(merged_note) > MAX_CUSTOM_LIST_ITEM_NOTE_LENGTH:
                    prev_conflict = list_note_conflicts_by_list.get(list_id)
                    if prev_conflict is None or len(merged_note) > int(
                        prev_conflict["combined_length"]
                    ):
                        list_note_conflicts_by_list[list_id] = {
                            "list_id": list_id,
                            "list_name": list_name,
                            "existing_item_id": int(existing_item["id"]),
                            "absorbed_item_id": item_id,
                            "combined_length": len(merged_note),
                            "max_length": MAX_CUSTOM_LIST_ITEM_NOTE_LENGTH,
                        }
                    continue
                note_update = (
                    merged_note if merged_note != str(existing_item["note"]) else None
                )
                planned_list_actions.append(
                    ("merge", item_id, list_id, int(existing_item["id"]), note_update)
                )
                existing_item["note"] = merged_note

        if list_note_conflicts_by_list:
            conflicts = [
                list_note_conflicts_by_list[lid]
                for lid in sorted(list_note_conflicts_by_list)
            ]
            if len(conflicts) == 1:
                conflict = conflicts[0]
                message = (
                    f"Cannot merge books: combining list notes in '{conflict['list_name']}' "
                    f"would be {conflict['combined_length']} characters "
                    f"(limit is {MAX_CUSTOM_LIST_ITEM_NOTE_LENGTH}). "
                    f"Shorten or combine one of the list notes and try again."
                )
            else:
                list_names = ", ".join(f"'{c['list_name']}'" for c in conflicts)
                message = (
                    f"Cannot merge books: combining list notes in lists {list_names} "
                    f"would exceed the {MAX_CUSTOM_LIST_ITEM_NOTE_LENGTH}-character note limit. "
                    f"Shorten or combine the conflicting list notes and try again."
                )
            raise CustomListNoteConflictError(message, conflicts=conflicts)

    # Snapshot read_metadata and openlibrary_work_id before any deletes (read_metadata has ON DELETE CASCADE).
    has_read_metadata = _table_exists(con, "read_metadata")
    current_meta: dict[int, dict[str, Any]] = {}
    if has_read_metadata:
        for row in con.execute(
            f"SELECT * FROM read_metadata WHERE read_id IN ({placeholders})", all_ids,
        ):
            source_id = int(row["read_id"])
            # A merge must not make stale evidence current for work matching,
            # publication year or subject preferences.
            if row["identity_hash"] == read_metadata_identity_hash(rows_by_id[source_id]):
                current_meta[source_id] = dict(row)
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

    next_additional_authors = _merge_additional_authors(
        [row.get("additional_authors") for row in all_rows]
    )
    merged_identity = {
        **keeper_row, "title": next_title, "author": next_author,
        "additional_authors": next_additional_authors, "isbn": next_isbn,
    }
    author_support = {
        int(row["id"]): read_catalog_author_support(con, row, merged_identity) for row in all_rows
    }
    target_ol_work_id = next((
        str(row["openlibrary_work_id"]).strip() for row in all_rows
        if author_support[row["id"]].work and str(row.get("openlibrary_work_id") or "").strip()
    ), "")
    merged_identity["openlibrary_work_id"] = target_ol_work_id
    # Pick a current field source before falling back to identity-only metadata.
    # Recheck both the original evidence and the edition the keeper will have.
    eligible = [
        current_meta[rid] for rid in all_ids
        if rid in current_meta and author_support[rid].metadata
        and _eligible_merged_metadata(rows_by_id[rid], keeper_row, merged_identity, current_meta[rid])
    ]
    target_meta = max(eligible, key=lambda record: (
        bool(verified_read_metadata_identity(rows_by_id[record["read_id"]], record)),
        bool(record["verified_work_id"]),
    ), default=None)
    # Classification can reside on a separate edition lookup. Keep the
    # keeper's own codes and fill individual gaps only from linked copies.
    codes: dict[str, Any] = {}
    merged_isbn = canonical_isbn(next_isbn)
    merged_work = book_openlibrary_work_id(merged_identity)
    for rid in all_ids:
        record = current_meta.get(rid)
        if record is None:
            continue
        source = rows_by_id[rid]
        if rid != keeper_id and not (
            merged_isbn and canonical_isbn(source.get("isbn")) == merged_isbn
            and _shares_original_identity(source, keeper_row)
        ):
            continue
        record_work = book_openlibrary_work_id({"openlibrary_work_id": record.get("verified_work_id")})
        source_work = book_openlibrary_work_id(source)
        if merged_work and (
            (record_work and record_work != merged_work)
            or (source_work and source_work != merged_work)
        ):
            continue
        for code in ("ddc", "lcc"):
            if code in record and record[code]:
                codes.setdefault(code, record[code])
    # Deleting absorbed reads and updating keeper identity can delete their
    # field-level provenance via triggers. Capture only the selected row's
    # evidence; other absorbed records are not metadata sources for this merge.
    target_provenance = []
    if target_meta is not None and _table_exists(con, "metadata_field_provenance"):
        target_provenance = [dict(row) for row in con.execute(
            "SELECT field,provider,provider_id,confidence,source_payload,verified_at "
            "FROM metadata_field_provenance WHERE entity_type='read' AND entity_id=?",
            (target_meta["read_id"],),
        )]

    summary: dict[str, int] = {
        "completions_moved": 0,
        "completions_deduplicated": 0,
        "quotes_moved": 0,
        "quotes_deduplicated": 0,
        "custom_lists_moved": 0,
        "custom_lists_merged": 0,
        "loans_moved": 0,
        "relationships_moved": 0,
        "relationships_deduplicated": 0,
        "relationships_self_links_removed": 0,
        "challenge_prompts_moved": 0,
        "recommendation_outcomes_moved": 0,
        "association_evidence_moved": 0,
    }

    # 2a. Re-parent read_completions (skipping exact duplicates).
    if _table_exists(con, "read_completions"):
        for merged_id in (keeper_id, *clean_absorbed):
            stamp_completion_metadata_from_parent(con, merged_id)
        keeper_completions = [
            dict(row)
            for row in con.execute(
                "SELECT id, read_at, rating, review FROM read_completions WHERE read_id=?",
                (keeper_id,),
            ).fetchall()
        ]
        seen_completions = {_completion_dedupe_key(row): int(row["id"]) for row in keeper_completions}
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
                # The surviving row inherits anything only the duplicate recorded.
                con.execute(
                    "UPDATE read_completions SET "
                    + ",".join(
                        f"{name}=COALESCE({name},(SELECT {name} FROM read_completions WHERE id=?))"
                        for name in ("book_format", "narrator", "audio_minutes", "review_dimensions")
                    )
                    + " WHERE id=?",
                    (*[int(comp["id"])] * 4, seen_completions[key]),
                )
                con.execute("DELETE FROM read_completions WHERE id=?", (int(comp["id"]),))
                summary["completions_deduplicated"] += 1
            else:
                con.execute(
                    "UPDATE read_completions SET read_id=? WHERE id=?",
                    (keeper_id, int(comp["id"])),
                )
                seen_completions[key] = int(comp["id"])
                summary["completions_moved"] += 1

    # 2b. Re-parent book_quotes (skipping exact duplicates).
    if _table_exists(con, "book_quotes"):
        quote_columns = ", ".join(
            ("id", "quote_text", "location_type", "location_value", "note")
            + _QUOTE_REVIEW_COLUMNS
        )
        keeper_quotes = [
            dict(row)
            for row in con.execute(
                f"SELECT {quote_columns} "
                "FROM book_quotes WHERE read_id=?",
                (keeper_id,),
            ).fetchall()
        ]
        keeper_quotes_by_key = {_quote_dedupe_key(row): row for row in keeper_quotes}
        absorbed_quotes = [
            dict(row)
            for row in con.execute(
                f"SELECT {quote_columns} "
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
                # The copy reviewed most recently decides state and schedule.
                if str(quote.get("last_reviewed_at") or "") > str(
                    existing_quote.get("last_reviewed_at") or ""
                ):
                    assignments = ", ".join(f"{name}=?" for name in _QUOTE_REVIEW_COLUMNS)
                    con.execute(
                        f"UPDATE book_quotes SET {assignments} WHERE id=?",
                        (
                            *(quote[name] for name in _QUOTE_REVIEW_COLUMNS),
                            int(existing_quote["id"]),
                        ),
                    )
                    existing_quote.update(
                        {name: quote[name] for name in _QUOTE_REVIEW_COLUMNS}
                    )
                con.execute("DELETE FROM book_quotes WHERE id=?", (int(quote["id"]),))
                summary["quotes_deduplicated"] += 1
            else:
                con.execute(
                    "UPDATE book_quotes SET read_id=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (keeper_id, int(quote["id"])),
                )
                keeper_quotes_by_key[qkey] = quote
                summary["quotes_moved"] += 1

    # 2c. Re-parent custom_list_items, enforce 500-char note limit, and compact affected lists.
    if has_custom_list_items and planned_list_actions:
        lists_to_compact: set[int] = set()
        affected_lists: set[int] = set()
        for action, item_id, list_id, existing_item_id, note_update in planned_list_actions:
            affected_lists.add(list_id)
            if action == "merge":
                if note_update is not None and existing_item_id is not None:
                    con.execute(
                        "UPDATE custom_list_items SET note=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                        (note_update, existing_item_id),
                    )
                con.execute("DELETE FROM custom_list_items WHERE id=?", (item_id,))
                lists_to_compact.add(list_id)
                summary["custom_lists_merged"] += 1
            else:
                con.execute(
                    "UPDATE custom_list_items SET read_id=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (keeper_id, item_id),
                )
                summary["custom_lists_moved"] += 1

        for list_id in sorted(lists_to_compact):
            _compact_list_positions_in_connection(con, list_id)
        if has_custom_lists:
            for list_id in sorted(affected_lists):
                con.execute(
                    "UPDATE custom_lists SET updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (list_id,),
                )

    # 2c-bis. Re-parent book_awards (dropping exact duplicates).
    if _table_exists(con, "book_awards"):
        awards_by_read = fetch_awards_by_read_ids(con, [keeper_id, *absorbed_ids])
        seen_awards = {
            award_dedupe_key(award) for award in awards_by_read.get(keeper_id, [])
        }
        for absorbed_id in absorbed_ids:
            for award in awards_by_read.get(absorbed_id, []):
                award_key = award_dedupe_key(award)
                if award_key in seen_awards:
                    con.execute("DELETE FROM book_awards WHERE id=?", (award["id"],))
                    continue
                seen_awards.add(award_key)
                con.execute(
                    "UPDATE book_awards SET read_id=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (keeper_id, award["id"]),
                )

    # 2c-ter. Re-parent book_companion_links (dropping duplicate normalized URLs).
    if _table_exists(con, "book_companion_links"):
        links_by_read = fetch_companion_links_by_read_ids(
            con, [keeper_id, *absorbed_ids]
        )
        seen_links = {
            companion_link_dedupe_key(link)
            for link in links_by_read.get(keeper_id, [])
        }
        for absorbed_id in absorbed_ids:
            for link in links_by_read.get(absorbed_id, []):
                link_key = companion_link_dedupe_key(link)
                if link_key in seen_links:
                    con.execute(
                        "DELETE FROM book_companion_links WHERE id=?",
                        (link["id"],),
                    )
                    continue
                seen_links.add(link_key)
                con.execute(
                    "UPDATE book_companion_links "
                    "SET read_id=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (keeper_id, link["id"]),
                )

    # 2c-quater. Re-parent book_components (dropping exact duplicates and preserving order).
    if _table_exists(con, "book_components"):
        components_by_read = fetch_components_by_read_ids(
            con, [keeper_id, *absorbed_ids]
        )
        keeper_components = components_by_read.get(keeper_id, [])
        components_by_key: dict[tuple[str, str], list[int]] = {}
        for component in keeper_components:
            components_by_key.setdefault(
                component_dedupe_key(component), []
            ).append(int(component["id"]))
        next_position = max(
            (int(component["position"]) for component in keeper_components),
            default=0,
        )
        for absorbed_id in absorbed_ids:
            for component in components_by_read.get(absorbed_id, []):
                comp_key = component_dedupe_key(component)
                matching_target_ids = components_by_key.get(comp_key, [])
                merged = any(
                    merge_component_metadata_if_compatible(con, target_id, component)
                    for target_id in matching_target_ids
                )
                if merged:
                    con.execute(
                        "DELETE FROM book_components WHERE id=?",
                        (component["id"],),
                    )
                    continue
                next_position += 1
                con.execute(
                    "UPDATE book_components "
                    "SET read_id=?, position=?, updated_at=CURRENT_TIMESTAMP "
                    "WHERE id=?",
                    (keeper_id, next_position, component["id"]),
                )
                components_by_key.setdefault(comp_key, []).append(int(component["id"]))

    # 2c-ter. Re-parent existing book_copies and convert distinct absorbed scalar copy metadata into child copies.
    if has_book_copies_table:
        keeper_had_existing_copies = bool(keeper_existing_copies)
        keeper_primary_snapshot = (
            keeper_existing_copies[0]
            if keeper_existing_copies
            else {
                "book_format": primary_copy_state["book_format"],
                "isbn": primary_copy_state["isbn"],
                "shelf_location": primary_copy_state["shelf_location"],
                "acquisition_source": primary_copy_state["acquisition_source"],
                "acquired_at": primary_copy_state["acquired_at"],
                "purchase_price": primary_copy_state["purchase_price"],
                "copy_condition": primary_copy_state["copy_condition"],
                "inventory_status": primary_copy_state["inventory_status"],
                "last_verified_at": primary_copy_state["last_verified_at"],
                "note": "",
            }
        )
        seen_copy_keys = {copy_dedupe_key(c) for c in keeper_existing_copies}
        if not seen_copy_keys and has_any_copy_metadata(keeper_primary_snapshot):
            seen_copy_keys.add(copy_dedupe_key(keeper_primary_snapshot))

        copies_moved = 0
        copies_created = 0
        for absorbed_id in clean_absorbed:
            if absorbed_id in folded_absorbed_copy_ids:
                continue
            absorbed_row = rows_by_id[absorbed_id]
            absorbed_copies = copies_by_read.get(absorbed_id, [])
            if absorbed_copies:
                for copy in absorbed_copies:
                    copy_key = copy_dedupe_key(copy)
                    if copy_key in seen_copy_keys:
                        con.execute("DELETE FROM book_copies WHERE id=?", (copy["id"],))
                        continue
                    if not keeper_existing_copies and has_any_copy_metadata(keeper_primary_snapshot):
                        materialized = ensure_primary_copy_materialized(
                            con, read_id=keeper_id, force=True
                        )
                        if materialized is not None:
                            keeper_existing_copies.append(materialized)
                    seen_copy_keys.add(copy_key)
                    con.execute(
                        "UPDATE book_copies SET read_id=?, is_primary=0, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                        (keeper_id, copy["id"]),
                    )
                    copies_moved += 1
            elif has_any_copy_metadata(absorbed_row):
                snapshot = {
                    "book_format": absorbed_row.get("book_format"),
                    "isbn": absorbed_row.get("isbn"),
                    "shelf_location": absorbed_row.get("shelf_location"),
                    "acquisition_source": absorbed_row.get("acquisition_source"),
                    "acquired_at": absorbed_row.get("acquired_at"),
                    "purchase_price": absorbed_row.get("purchase_price"),
                    "copy_condition": absorbed_row.get("copy_condition"),
                    "inventory_status": absorbed_row.get("inventory_status"),
                    "last_verified_at": absorbed_row.get("last_verified_at"),
                    "note": "",
                }
                copy_key = copy_dedupe_key(snapshot)
                if copy_key not in seen_copy_keys:
                    if not keeper_existing_copies and has_any_copy_metadata(keeper_primary_snapshot):
                        materialized = ensure_primary_copy_materialized(
                            con, read_id=keeper_id, force=True
                        )
                        if materialized is not None:
                            keeper_existing_copies.append(materialized)
                    is_first_copy = not keeper_existing_copies and copies_moved == 0 and copies_created == 0
                    con.execute(
                        """
                        INSERT INTO book_copies (
                            candidate_id, read_id, is_primary, book_format, isbn,
                            shelf_location, acquisition_source, acquired_at, purchase_price,
                            copy_condition, inventory_status, last_verified_at, note
                        )
                        VALUES (NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '')
                        """,
                        (
                            keeper_id,
                            1 if is_first_copy else 0,
                            normalize_book_format(snapshot["book_format"]),
                            normalize_copy_isbn(snapshot["isbn"]),
                            snapshot["shelf_location"],
                            snapshot["acquisition_source"],
                            snapshot["acquired_at"],
                            snapshot["purchase_price"],
                            snapshot["copy_condition"],
                            snapshot["inventory_status"],
                            snapshot["last_verified_at"],
                        ),
                    )
                    seen_copy_keys.add(copy_key)
                    copies_created += 1
        summary["copies_moved"] = copies_moved
        summary["copies_created"] = copies_created
        if copies_moved or copies_created:
            sync_parent_from_primary_copy(con, read_id=keeper_id)
            if (
                copies_moved
                and not keeper_had_existing_copies
                and not has_any_copy_metadata(keeper_primary_snapshot)
            ):
                promoted_keeper = con.execute(
                    "SELECT * FROM reads WHERE id=?",
                    (keeper_id,),
                ).fetchone()
                if promoted_keeper is not None:
                    promoted_map = dict(promoted_keeper)
                    for field in (*_COPY_SCALAR_FIELDS, "inventory_status", "last_verified_at"):
                        if field in keeper_row:
                            metadata[field] = promoted_map.get(field)

    # 2d. Re-parent book_loans.
    if _table_exists(con, "book_loans"):
        cur = con.execute(
            f"UPDATE book_loans SET read_id=?, updated_at=CURRENT_TIMESTAMP "
            f"WHERE read_id IN ({abs_placeholders})",
            [keeper_id, *clean_absorbed],
        )
        summary["loans_moved"] = max(0, cur.rowcount)

    # 2d2. Re-parent book_relationships, dropping self-links and deduplicating collisions.
    rel_merge = reparent_book_relationships_in_connection(
        con,
        source_kind="read",
        source_ids=clean_absorbed,
        target_kind="read",
        target_id=keeper_id,
    )
    summary["relationships_moved"] = rel_merge["moved"]
    summary["relationships_deduplicated"] = rel_merge["deduplicated"]
    summary["relationships_self_links_removed"] = rel_merge["self_links_removed"]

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

    # 2h. Delete stale embeddings for absorbed reads.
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
    if "page_count" in overrides:
        next_page_count = overrides["page_count"]
    else:
        next_page_count = _select_merged_page_count(all_rows, next_isbn)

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
        next_owned = int(
            any(bool(row.get("owned")) for row in all_rows)
            or bool(summary.get("copies_moved"))
            or bool(summary.get("copies_created"))
        )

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

    next_source = str(keeper_row.get("source") or "manual")
    if next_source == "demo":
        next_source = "manual_history"

    update_assignments = [
        "title=?",
        "author=?",
        "additional_authors=?",
        "isbn=?",
        "page_count=?",
        "tags=?",
        "owned=?",
        "book_format=?",
        "moods=?",
        "pace=?",
        "review_dimensions=?",
        "content_warnings=?",
        "exclude_from_recommendations=?",
        "is_favorite=?",
        "source=?",
    ]
    update_params: list[Any] = [
        next_title,
        next_author,
        next_additional_authors,
        next_isbn,
        next_page_count,
        next_tags_json,
        next_owned,
        next_book_format,
        next_moods_json,
        next_pace,
        next_review_dimensions_json,
        next_content_warnings,
        next_exclude,
        int(any(bool(row.get("is_favorite")) for row in all_rows)),
        next_source,
    ]
    for field, value in metadata.items():
        update_assignments.append(f"{field}=?")
        update_params.append(value)
    if has_audio_minutes_col:
        update_assignments.append("audio_minutes=?")
        update_params.append(next_audio_minutes)
    if has_custom_cover_url_col:
        update_assignments.append("custom_cover_url=?")
        update_params.append(next_custom_cover_url)
    update_params.append(keeper_id)

    keeper_isbn_before = str(keeper_row.get("isbn") or "").strip() or None
    explicit_identity_override = any(
        key in overrides for key in ("title", "author", "isbn")
    ) and (
        next_title != str(keeper_row["title"])
        or next_author != str(keeper_row["author"])
        or next_isbn != keeper_isbn_before
    )

    # Update keeper row; if title/author/isbn changed via override,
    # read_metadata_clear_on_source_identity_change fires automatically to clear stale work IDs.
    try:
        con.execute(
            f"UPDATE reads SET {', '.join(update_assignments)} WHERE id=?",
            update_params,
        )
    except sqlite3.IntegrityError as exc:
        raise MergeUniqueConflictError(
            "Another book in your reading history already uses that exact title and author."
        ) from exc

    if book_copies_table_exists(con):
        sync_primary_copy_from_parent(con, read_id=keeper_id)

    # 4b. Preserve openlibrary_work_id (even without read_metadata) and read_metadata when
    # identity was not explicitly overridden. Update openlibrary_work_id BEFORE inserting
    # read_metadata so read_metadata_clear_on_work_identity_change does not delete it.
    if not explicit_identity_override:
        if not author_support[keeper_id].metadata:
            clear_read_catalog_metadata(
                con, keeper_id, keep_work=target_ol_work_id if author_support[keeper_id].work else "",
            )
        if not author_support[keeper_id].work:
            con.execute(
                "UPDATE reads SET openlibrary_work_id='',openlibrary_lookup_attempted_at=NULL WHERE id=?",
                (keeper_id,),
            )
        current_ol_row = con.execute(
            "SELECT openlibrary_work_id FROM reads WHERE id=?",
            (keeper_id,),
        ).fetchone()
        current_ol = (
            str(current_ol_row["openlibrary_work_id"] or "").strip()
            if current_ol_row is not None
            else ""
        )
        ol_updated = False
        if target_ol_work_id and current_ol != target_ol_work_id:
            con.execute(
                "UPDATE reads SET openlibrary_work_id=? WHERE id=?",
                (target_ol_work_id, keeper_id),
            )
            ol_updated = True
        if has_read_metadata and target_meta is not None:
            existing_meta_now = con.execute(
                "SELECT 1 FROM read_metadata WHERE read_id=?",
                (keeper_id,),
            ).fetchone()
            if (
                target_meta["read_id"] != keeper_id
                or ol_updated
                or existing_meta_now is None
            ):
                updated_keeper_row = con.execute(
                    "SELECT * FROM reads WHERE id=?",
                    (keeper_id,),
                ).fetchone()
                if updated_keeper_row is None:
                    raise MergeNotFoundError("The selected book was removed.")
                merged_read = dict(updated_keeper_row)
                recomputed_identity_hash = read_metadata_identity_hash(merged_read)
                target_meta_keys = set(target_meta)
                con.execute(
                    "INSERT OR REPLACE INTO read_metadata "
                    "(read_id, verified_work_id, identity_provider, identity_provider_id, "
                    "identity_evidence, metadata_provenance, identity_hash, description, "
                    "description_kind, opening_sentence, preview_url, genres, setting_places, "
                    "setting_periods, cover_url, release_date, date_kind, metadata_checked_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        keeper_id,
                        target_meta["verified_work_id"],
                        target_meta["identity_provider"],
                        target_meta["identity_provider_id"],
                        target_meta["identity_evidence"],
                        target_meta["metadata_provenance"],
                        recomputed_identity_hash,
                        target_meta["description"],
                        target_meta["description_kind"],
                        target_meta["opening_sentence"] if "opening_sentence" in target_meta_keys else "",
                        target_meta["preview_url"] if "preview_url" in target_meta_keys else "",
                        target_meta["genres"],
                        target_meta["setting_places"] if "setting_places" in target_meta_keys else "[]",
                        target_meta["setting_periods"] if "setting_periods" in target_meta_keys else "[]",
                        target_meta["cover_url"],
                        target_meta["release_date"],
                        target_meta["date_kind"],
                        target_meta["metadata_checked_at"],
                    ),
                )
                if target_provenance:
                    allowed = _transferable_metadata_fields(
                        merged_read, {**target_meta, "identity_hash": recomputed_identity_hash},
                    )
                    for item in target_provenance:
                        key = (item["field"], item["provider"], item["provider_id"])
                        if key not in allowed:
                            continue
                        con.execute(
                            "INSERT OR IGNORE INTO metadata_field_provenance "
                            "(entity_type,entity_id,field,provider,provider_id,confidence,source_payload,verified_at) "
                            "VALUES('read',?,?,?,?,?,?,?)",
                            (keeper_id, *key, item["confidence"], item["source_payload"], item["verified_at"]),
                        )

        # An ISBN-10 and its ISBN-13 identify the same edition, even when
        # the original provider lookup digest cannot verify the other form.
        if has_read_metadata and codes:
            con.execute(
                "INSERT INTO read_metadata(read_id,verified_work_id,identity_hash,ddc,lcc) "
                "VALUES(?,'',?,?,?) ON CONFLICT(read_id) DO UPDATE SET "
                "ddc=COALESCE(NULLIF(read_metadata.ddc,''),excluded.ddc),"
                "lcc=COALESCE(NULLIF(read_metadata.lcc,''),excluded.lcc)",
                (keeper_id, read_metadata_identity_hash(merged_identity), codes.get("ddc"), codes.get("lcc")),
            )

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

    metadata_overrides = [
        name
        for name in ("book_format", "narrator", "audio_minutes", "review_dimensions")
        if name in overrides
    ]
    if metadata_overrides:
        sync_latest_completion_from_read(
            con,
            keeper_id,
            read_at=None,
            rating=None,
            review="",
            source=next_source,
            book_format=next_book_format,
            narrator=metadata.get("narrator"),
            audio_minutes=next_audio_minutes,
            review_dimensions=next_review_dimensions,
            book_format_updated="book_format" in overrides,
            narrator_updated="narrator" in overrides,
            audio_minutes_updated="audio_minutes" in overrides,
            review_dimensions_updated="review_dimensions" in overrides,
        )
        # The completion sync above replaced the merged parent values; restore them.
        con.execute(
            f"UPDATE reads SET {', '.join(f'{name}=?' for name in metadata_overrides)} WHERE id=?",
            (
                *[
                    {
                        "book_format": next_book_format,
                        "narrator": metadata.get("narrator"),
                        "audio_minutes": next_audio_minutes,
                        "review_dimensions": next_review_dimensions_json,
                    }[name]
                    for name in metadata_overrides
                ],
                keeper_id,
            ),
        )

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
        "pre_merge_reads": [
            {
                "title": row.get("title"),
                "author": row.get("author"),
            }
            for row in all_rows
        ],
    }
