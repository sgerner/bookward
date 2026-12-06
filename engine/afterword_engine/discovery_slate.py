"""Bounded anti-redundancy swaps for the first discovery recommendations.

This layer leaves the ranker's scores intact. It only swaps a redundant item
with a close-scoring candidate a few positions later, appends a plain-language
variety note to promoted items, and keeps every moved item within the
configured displacement bound. Cached candidate vectors are used when
available; the request path never generates embeddings.
"""

from __future__ import annotations

import math
import unicodedata
from collections.abc import Iterable, Mapping, MutableMapping, Sequence
from typing import Any

import numpy as np

from .identity import (
    _author_identity_keys_readonly,
    book_row_author_display_map,
    book_row_author_identity_keys_readonly,
    book_row_slate_author_keys_readonly,
    canonical_part,
)
from .ranking import is_caveat_explanation


POLICY_VERSION = "discovery-slate-v3"
V2_POLICY_VERSION = "discovery-slate-v2"
LEGACY_POLICY_VERSION = "discovery-slate-v1"
DEFAULT_SLATE_SIZE = 8
MAX_DISPLACEMENT = 3
MAX_SCORE_SACRIFICE = 5.0
MAX_BOOKS_PER_AUTHOR = 2
NEAR_DUPLICATE_COSINE = 0.75


def empty_diagnostics(reason: str, *, policy_version: str = POLICY_VERSION) -> dict[str, Any]:
    """Return aggregate run metadata without reader or candidate details."""

    return {
        "policy_version": policy_version,
        "scope": "recommended_only",
        "applied": False,
        "reason": reason,
        "slate_size": 0,
        "max_displacement": MAX_DISPLACEMENT,
        "max_score_sacrifice": MAX_SCORE_SACRIFICE,
        "max_books_per_author": MAX_BOOKS_PER_AUTHOR,
        "near_duplicate_cosine": NEAR_DUPLICATE_COSINE,
        "author_repeat_swaps": 0,
        "similarity_swaps": 0,
        "reordered_items": 0,
    }


def _legacy_author_key(item: Mapping[str, Any]) -> str:
    author = unicodedata.normalize("NFKC", str(item.get("author") or ""))
    return " ".join(author.casefold().split())


def _author_keys(
    item: Mapping[str, Any],
    *,
    legacy_author_keys: bool = False,
    v2_author_keys: bool = False,
) -> frozenset[str] | set[str]:
    if legacy_author_keys:
        key = _legacy_author_key(item)
        return frozenset((key,)) if key else frozenset()
    if v2_author_keys:
        return book_row_author_identity_keys_readonly(item)
    return book_row_slate_author_keys_readonly(item)


def _resolve_slate_contributor_keys(
    items: Iterable[Mapping[str, Any]],
    *,
    legacy_author_keys: bool = False,
    v2_author_keys: bool = False,
) -> list[frozenset[str] | set[str]]:
    return [
        _author_keys(
            item,
            legacy_author_keys=legacy_author_keys,
            v2_author_keys=v2_author_keys,
        )
        for item in items
    ]


def _insert_variety_explanation(
    existing_list: list[str],
    variety_reason: str,
    *,
    legacy_append: bool = False,
) -> list[str]:
    if variety_reason in existing_list:
        return existing_list
    if legacy_append or not existing_list:
        return [*existing_list, variety_reason]
    first_caveat = next(
        (idx for idx, line in enumerate(existing_list) if is_caveat_explanation(line)),
        len(existing_list),
    )
    return [
        *existing_list[:first_caveat],
        variety_reason,
        *existing_list[first_caveat:],
    ]


def _score(item: Mapping[str, Any]) -> float:
    try:
        value = float(item.get("score") or 0)
    except (TypeError, ValueError):
        return 0.0
    return value if math.isfinite(value) else 0.0


def _normalized_vector(
    vectors: Mapping[int, Any],
    item: Mapping[str, Any],
    cache: dict[int, np.ndarray | None],
):
    try:
        candidate_id = int(item["id"])
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
    if candidate_id in cache:
        return cache[candidate_id]
    try:
        raw = vectors.get(candidate_id)
        vector = np.asarray(raw, dtype=np.float32)
    except (TypeError, ValueError, OverflowError):
        cache[candidate_id] = None
        return None
    if vector.ndim != 1 or vector.size == 0 or not np.isfinite(vector).all():
        cache[candidate_id] = None
        return None
    norm = float(np.linalg.norm(vector))
    if not math.isfinite(norm) or norm <= 0:
        cache[candidate_id] = None
        return None
    normalized = vector / norm
    cache[candidate_id] = normalized
    return normalized


def _similarity(
    left: Mapping[str, Any],
    right: Mapping[str, Any],
    vectors: Mapping[int, Any],
    normalized_vectors: dict[int, np.ndarray | None],
) -> float | None:
    left_vector = _normalized_vector(vectors, left, normalized_vectors)
    right_vector = _normalized_vector(vectors, right, normalized_vectors)
    if (
        left_vector is None
        or right_vector is None
        or left_vector.shape != right_vector.shape
    ):
        return None
    value = float(np.dot(left_vector, right_vector))
    return value if math.isfinite(value) else None


def _matched_search_contributor_keys(
    items: Sequence[Mapping[str, Any]] | list[dict[str, Any]],
    author_sets: Sequence[frozenset[str] | set[str]] | list[frozenset[str] | set[str]],
    search: str | None,
    *,
    legacy_author_keys: bool = False,
) -> frozenset[str]:
    raw_search = str(search or "").strip()
    if not raw_search:
        return frozenset()
    query_author_keys = (
        frozenset(filter(None, (_legacy_author_key({"author": raw_search}),)))
        if legacy_author_keys
        else frozenset(_author_identity_keys_readonly(raw_search))
    )
    query_token_sets: list[tuple[str, ...]] = []
    canonical_tokens = tuple(canonical_part(raw_search).split())
    if canonical_tokens:
        query_token_sets.append(canonical_tokens)
    for q_key in query_author_keys:
        q_tokens = tuple(q_key.split())
        if q_tokens and q_tokens not in query_token_sets:
            query_token_sets.append(q_tokens)
    if not query_author_keys and not query_token_sets:
        return frozenset()

    matched: set[str] = set()
    for item, item_keys in zip(items, author_sets):
        if not item_keys:
            continue
        display_map = (
            {} if legacy_author_keys else book_row_author_display_map(item)
        )
        for author_key in item_keys:
            if author_key in matched:
                continue
            if author_key in query_author_keys:
                matched.add(author_key)
                continue
            key_tokens = set(author_key.split())
            label = display_map.get(author_key, "")
            label_tokens = set(canonical_part(label).split()) if label else set()
            if any(
                all(tok in key_tokens for tok in q_tokens)
                or (label_tokens and all(tok in label_tokens for tok in q_tokens))
                for q_tokens in query_token_sets
            ):
                matched.add(author_key)
    return frozenset(matched)


def _redundancy(
    candidate: Mapping[str, Any],
    candidate_authors: frozenset[str] | set[str],
    selected: list[Mapping[str, Any]],
    selected_author_sets: list[frozenset[str] | set[str]],
    vectors: Mapping[int, Any],
    normalized_vectors: dict[int, np.ndarray | None],
    exempt_author_keys: frozenset[str] = frozenset(),
) -> tuple[int, int]:
    author_overflow = 0
    if candidate_authors:
        author_overflow = int(
            any(
                author_key not in exempt_author_keys
                and sum(author_key in item_authors for item_authors in selected_author_sets)
                >= MAX_BOOKS_PER_AUTHOR
                for author_key in candidate_authors
            )
        )
    similar_pairs = sum(
        (similarity := _similarity(candidate, item, vectors, normalized_vectors)) is not None
        and similarity >= NEAR_DUPLICATE_COSINE
        for item in selected
    )
    return author_overflow, int(similar_pairs)


def diversify_discovery_slate(
    recommendations: Iterable[MutableMapping[str, Any]],
    candidate_vectors: Mapping[int, Any] | None = None,
    *,
    slate_size: int = DEFAULT_SLATE_SIZE,
    max_displacement: int = MAX_DISPLACEMENT,
    max_score_sacrifice: float = MAX_SCORE_SACRIFICE,
    legacy_author_keys: bool = False,
    v2_author_keys: bool = False,
    search: str | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Reduce third-and-later author repeats and near-duplicate pairs locally.

    Only the first ``slate_size`` output positions are considered. Candidates
    from later positions can swap into that prefix, but no book moves more than
    ``max_displacement`` from its original position. A swap must lower
    redundancy against the already selected prefix and lose no more than
    ``max_score_sacrifice`` at the current slot. If there is no qualifying
    alternative, the original recommendation remains.
    """

    if isinstance(slate_size, bool) or int(slate_size) < 0:
        raise ValueError("slate_size must be non-negative")
    if isinstance(max_displacement, bool) or int(max_displacement) < 0:
        raise ValueError("max_displacement must be non-negative")
    try:
        max_score_sacrifice = float(max_score_sacrifice)
    except (TypeError, ValueError) as exc:
        raise ValueError("max_score_sacrifice must be non-negative") from exc
    if not math.isfinite(max_score_sacrifice) or max_score_sacrifice < 0:
        raise ValueError("max_score_sacrifice must be non-negative")

    items = [dict(item) for item in recommendations]
    author_sets = _resolve_slate_contributor_keys(
        items,
        legacy_author_keys=legacy_author_keys,
        v2_author_keys=v2_author_keys,
    )
    exempt_author_keys = _matched_search_contributor_keys(
        items, author_sets, search, legacy_author_keys=legacy_author_keys
    )
    original_positions = list(range(len(items)))
    slate_size = min(int(slate_size), len(items))
    max_displacement = int(max_displacement)
    vectors = candidate_vectors or {}
    normalized_vectors: dict[int, np.ndarray | None] = {}
    active_policy_version = (
        LEGACY_POLICY_VERSION
        if legacy_author_keys
        else V2_POLICY_VERSION
        if v2_author_keys
        else POLICY_VERSION
    )
    diagnostics = empty_diagnostics(
        "no_qualifying_swaps", policy_version=active_policy_version
    )
    diagnostics.update(
        {
            "slate_size": slate_size,
            "max_displacement": max_displacement,
            "max_score_sacrifice": max_score_sacrifice,
        }
    )

    author_swaps = 0
    similarity_swaps = 0
    for position in range(slate_size):
        prefix = items[:position]
        prefix_authors = author_sets[:position]
        current_redundancy = _redundancy(
            items[position],
            author_sets[position],
            prefix,
            prefix_authors,
            vectors,
            normalized_vectors,
            exempt_author_keys,
        )
        current_cost = sum(current_redundancy)
        if current_cost == 0:
            continue

        current_score = _score(items[position])
        best: tuple[tuple[int, float, int, int], int, tuple[int, int]] | None = None
        last_position = min(len(items) - 1, position + max_displacement)
        for candidate_position in range(position + 1, last_position + 1):
            moved_forward = original_positions[candidate_position]
            moved_back = original_positions[position]
            if (
                abs(moved_forward - position) > max_displacement
                or abs(moved_back - candidate_position) > max_displacement
            ):
                continue
            candidate = items[candidate_position]
            if _score(candidate) < current_score - max_score_sacrifice:
                continue
            candidate_redundancy = _redundancy(
                candidate,
                author_sets[candidate_position],
                prefix,
                prefix_authors,
                vectors,
                normalized_vectors,
                exempt_author_keys,
            )
            candidate_cost = sum(candidate_redundancy)
            if candidate_cost >= current_cost:
                continue
            # Prefer fewer conflicts, then higher score, then the nearest and
            # earliest original candidate for stable deterministic ties.
            key = (
                candidate_cost,
                -_score(candidate),
                candidate_position - position,
                moved_forward,
            )
            if best is None or key < best[0]:
                best = (key, candidate_position, candidate_redundancy)

        if best is None:
            continue
        _, candidate_position, candidate_redundancy = best
        author_reduced = current_redundancy[0] > candidate_redundancy[0]
        similarity_reduced = current_redundancy[1] > candidate_redundancy[1]
        if author_reduced:
            author_swaps += 1
        if similarity_reduced:
            similarity_swaps += 1
        items[position], items[candidate_position] = (
            items[candidate_position],
            items[position],
        )
        author_sets[position], author_sets[candidate_position] = (
            author_sets[candidate_position],
            author_sets[position],
        )
        original_positions[position], original_positions[candidate_position] = (
            original_positions[candidate_position],
            original_positions[position],
        )
        promoted = items[position]
        existing_explanation = promoted.get("explanation")
        explanation_list = (
            list(existing_explanation) if isinstance(existing_explanation, list) else []
        )
        variety_reason = (
            "Moved up for variety so one author does not crowd your top picks"
            if author_reduced and not similarity_reduced
            else "Moved up for variety alongside closely related books in your top picks"
        )
        if variety_reason not in explanation_list:
            promoted["explanation"] = _insert_variety_explanation(
                explanation_list,
                variety_reason,
                legacy_append=legacy_author_keys,
            )

    reordered = sum(
        original_positions[position] != position for position in range(slate_size)
    )
    diagnostics.update(
        {
            "applied": reordered > 0,
            "reason": "bounded_swaps" if reordered else "no_qualifying_swaps",
            "author_repeat_swaps": author_swaps,
            "similarity_swaps": similarity_swaps,
            "reordered_items": reordered,
        }
    )
    return items, diagnostics
