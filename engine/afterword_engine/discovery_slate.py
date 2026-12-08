"""Bounded anti-redundancy swaps for the first discovery recommendations.

This layer leaves the ranker's scores intact. It only swaps a redundant item
with a close-scoring candidate a few positions later, appends a plain-language
variety note to promoted items, and keeps every moved item within the
configured displacement bound. Cached candidate vectors are used when
available; the request path never generates embeddings.
"""

from __future__ import annotations

import math
import re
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


POLICY_VERSION = "discovery-slate-v4"
V3_POLICY_VERSION = "discovery-slate-v3"
V2_POLICY_VERSION = "discovery-slate-v2"
LEGACY_POLICY_VERSION = "discovery-slate-v1"
DEFAULT_SLATE_SIZE = 8
DEFAULT_WINDOW_SIZE = 8
MAX_DISPLACEMENT = 6
LEGACY_MAX_DISPLACEMENT = 3
MAX_SCORE_SACRIFICE = 5.0
MAX_BOOKS_PER_AUTHOR = 2
MAX_BOOKS_PER_SERIES = 1
MAX_BOOKS_PER_SOURCE = 3
NEAR_DUPLICATE_COSINE = 0.75

_LEGACY_POLICY_VERSIONS = frozenset(
    {LEGACY_POLICY_VERSION, V2_POLICY_VERSION, V3_POLICY_VERSION}
)
_SERIES_VOLUME_SUFFIX_RE = re.compile(
    r"\s*(?:#\s*[0-9]+(?:\.[0-9]+)?|(?:book|vol\.?|volume|part)\s+[0-9ivxlcdm]+(?:\.[0-9]+)?)\s*$",
    re.IGNORECASE,
)
_GENERIC_VOLUME_ONLY_RE = re.compile(
    r"^(?:book|vol\.?|volume|part)\s+[0-9ivxlcdm]+(?:\.[0-9]+)?$",
    re.IGNORECASE,
)


def empty_diagnostics(reason: str, *, policy_version: str = POLICY_VERSION) -> dict[str, Any]:
    """Return aggregate run metadata without reader or candidate details."""

    is_legacy = policy_version in _LEGACY_POLICY_VERSIONS
    return {
        "policy_version": policy_version,
        "scope": "recommended_only",
        "applied": False,
        "reason": reason,
        "slate_size": 0,
        "window_size": DEFAULT_WINDOW_SIZE,
        "max_displacement": LEGACY_MAX_DISPLACEMENT if is_legacy else MAX_DISPLACEMENT,
        "max_score_sacrifice": MAX_SCORE_SACRIFICE,
        "max_books_per_author": MAX_BOOKS_PER_AUTHOR,
        "max_books_per_series": MAX_BOOKS_PER_SERIES,
        "max_books_per_source": MAX_BOOKS_PER_SOURCE,
        "near_duplicate_cosine": NEAR_DUPLICATE_COSINE,
        "author_repeat_swaps": 0,
        "similarity_swaps": 0,
        "series_repeat_swaps": 0,
        "source_repeat_swaps": 0,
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


def _series_key(item: Mapping[str, Any]) -> str:
    raw = str(item.get("series_label") or "").strip()
    if not raw:
        return ""
    normalized = unicodedata.normalize("NFKC", raw).strip()
    if not normalized or _GENERIC_VOLUME_ONLY_RE.fullmatch(normalized):
        return ""
    stripped = _SERIES_VOLUME_SUFFIX_RE.sub("", normalized).strip()
    return canonical_part(stripped)


def _source_key(item: Mapping[str, Any]) -> str:
    raw = item.get("source_id")
    if raw is None or isinstance(raw, bool):
        return ""
    return str(raw).strip()


def _matched_search_series_keys(
    series_keys: Sequence[str],
    search: str | None,
) -> frozenset[str]:
    raw_search = str(search or "").strip()
    if not raw_search:
        return frozenset()
    query_tokens = tuple(canonical_part(raw_search).split())
    if not query_tokens:
        return frozenset()
    query_token_set = set(query_tokens)
    matched: set[str] = set()
    for series_key in series_keys:
        if not series_key or series_key in matched:
            continue
        key_tokens = set(series_key.split())
        if all(tok in key_tokens for tok in query_tokens) or (
            len(series_key) >= 3 and all(tok in query_token_set for tok in key_tokens)
        ):
            matched.add(series_key)
    return frozenset(matched)


def _rotate_right(seq: list[Any], start: int, end: int) -> None:
    value = seq[end]
    seq[start + 1 : end + 1] = seq[start:end]
    seq[start] = value


def _redundancy(
    candidate: Mapping[str, Any],
    candidate_authors: frozenset[str] | set[str],
    selected: list[Mapping[str, Any]],
    selected_author_sets: list[frozenset[str] | set[str]],
    vectors: Mapping[int, Any],
    normalized_vectors: dict[int, np.ndarray | None],
    exempt_author_keys: frozenset[str] = frozenset(),
    *,
    candidate_series: str = "",
    selected_series: Sequence[str] = (),
    exempt_series_keys: frozenset[str] = frozenset(),
    candidate_source: str = "",
    selected_sources: Sequence[str] = (),
    enforce_series_and_source: bool = True,
) -> tuple[int, int, int, int]:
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
    series_overflow = 0
    source_overflow = 0
    if enforce_series_and_source:
        if candidate_series and candidate_series not in exempt_series_keys:
            series_overflow = int(
                sum(key == candidate_series for key in selected_series)
                >= MAX_BOOKS_PER_SERIES
            )
        if candidate_source:
            source_overflow = int(
                sum(key == candidate_source for key in selected_sources)
                >= MAX_BOOKS_PER_SOURCE
            )
    return author_overflow, int(similar_pairs), series_overflow, source_overflow


def diversify_discovery_slate(
    recommendations: Iterable[MutableMapping[str, Any]],
    candidate_vectors: Mapping[int, Any] | None = None,
    *,
    slate_size: int | None = None,
    window_size: int = DEFAULT_WINDOW_SIZE,
    max_displacement: int | None = None,
    max_score_sacrifice: float = MAX_SCORE_SACRIFICE,
    legacy_author_keys: bool = False,
    v2_author_keys: bool = False,
    v3_slate_policy: bool = False,
    search: str | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Reduce author, series, source, and near-duplicate repeats locally.

    Under ``discovery-slate-v4`` (default), the bounded swap pass iterates across
    the full recommendation pool (unless ``slate_size`` is explicitly specified)
    and evaluates redundancy against the trailing ``window_size`` selected items.
    Candidates from later positions can move into the current slot, but no book
    moves more than ``max_displacement`` from its original position. A swap must
    lower redundancy against the active window and lose no more than
    ``max_score_sacrifice`` at the current slot. Legacy ``v1``, ``v2``, and
    ``v3`` policies preserve their prefix-only behavior for deterministic replay.
    """

    is_legacy_slate_policy = legacy_author_keys or v2_author_keys or v3_slate_policy

    if slate_size is not None:
        if isinstance(slate_size, bool) or int(slate_size) < 0:
            raise ValueError("slate_size must be non-negative")
    if isinstance(window_size, bool) or int(window_size) < 0:
        raise ValueError("window_size must be non-negative")
    if max_displacement is not None:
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
    enforce_series_and_source = not is_legacy_slate_policy
    series_keys = (
        [_series_key(item) for item in items]
        if enforce_series_and_source
        else [""] * len(items)
    )
    source_keys = (
        [_source_key(item) for item in items]
        if enforce_series_and_source
        else [""] * len(items)
    )
    exempt_series_keys = (
        _matched_search_series_keys(series_keys, search)
        if enforce_series_and_source
        else frozenset()
    )

    original_positions = list(range(len(items)))
    if slate_size is None:
        effective_slate_size = (
            min(DEFAULT_SLATE_SIZE, len(items))
            if is_legacy_slate_policy
            else len(items)
        )
    else:
        effective_slate_size = min(int(slate_size), len(items))
    effective_window_size = int(window_size)
    effective_max_displacement = (
        (LEGACY_MAX_DISPLACEMENT if is_legacy_slate_policy else MAX_DISPLACEMENT)
        if max_displacement is None
        else int(max_displacement)
    )
    vectors = candidate_vectors or {}
    normalized_vectors: dict[int, np.ndarray | None] = {}
    active_policy_version = (
        LEGACY_POLICY_VERSION
        if legacy_author_keys
        else V2_POLICY_VERSION
        if v2_author_keys
        else V3_POLICY_VERSION
        if v3_slate_policy
        else POLICY_VERSION
    )
    diagnostics = empty_diagnostics(
        "no_qualifying_swaps", policy_version=active_policy_version
    )
    diagnostics.update(
        {
            "slate_size": effective_slate_size,
            "window_size": effective_window_size,
            "max_displacement": effective_max_displacement,
            "max_score_sacrifice": max_score_sacrifice,
        }
    )

    author_swaps = 0
    similarity_swaps = 0
    series_swaps = 0
    source_swaps = 0
    for position in range(effective_slate_size):
        window_start = (
            0 if is_legacy_slate_policy else max(0, position - effective_window_size)
        )
        window = items[window_start:position]
        window_authors = author_sets[window_start:position]
        window_series = series_keys[window_start:position]
        window_sources = source_keys[window_start:position]
        current_redundancy = _redundancy(
            items[position],
            author_sets[position],
            window,
            window_authors,
            vectors,
            normalized_vectors,
            exempt_author_keys,
            candidate_series=series_keys[position],
            selected_series=window_series,
            exempt_series_keys=exempt_series_keys,
            candidate_source=source_keys[position],
            selected_sources=window_sources,
            enforce_series_and_source=enforce_series_and_source,
        )
        current_cost = sum(current_redundancy)
        if current_cost == 0:
            continue

        current_score = _score(items[position])
        best: (
            tuple[tuple[int, float, int, int], int, tuple[int, int, int, int], bool]
            | None
        ) = None
        last_position = min(len(items) - 1, position + effective_max_displacement)
        for candidate_position in range(position + 1, last_position + 1):
            moved_forward = original_positions[candidate_position]
            moved_back = original_positions[position]
            if abs(moved_forward - position) > effective_max_displacement:
                continue
            pairwise_ok = abs(moved_back - candidate_position) <= effective_max_displacement
            use_shift = False
            if not pairwise_ok:
                if is_legacy_slate_policy:
                    continue
                if not all(
                    abs(original_positions[idx] - (idx + 1)) <= effective_max_displacement
                    for idx in range(position, candidate_position)
                ):
                    continue
                use_shift = True
            candidate = items[candidate_position]
            if _score(candidate) < current_score - max_score_sacrifice:
                continue
            candidate_redundancy = _redundancy(
                candidate,
                author_sets[candidate_position],
                window,
                window_authors,
                vectors,
                normalized_vectors,
                exempt_author_keys,
                candidate_series=series_keys[candidate_position],
                selected_series=window_series,
                exempt_series_keys=exempt_series_keys,
                candidate_source=source_keys[candidate_position],
                selected_sources=window_sources,
                enforce_series_and_source=enforce_series_and_source,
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
                best = (key, candidate_position, candidate_redundancy, use_shift)

        if best is None:
            continue
        _, candidate_position, candidate_redundancy, use_shift = best
        author_reduced = current_redundancy[0] > candidate_redundancy[0]
        similarity_reduced = current_redundancy[1] > candidate_redundancy[1]
        series_reduced = current_redundancy[2] > candidate_redundancy[2]
        source_reduced = current_redundancy[3] > candidate_redundancy[3]
        if author_reduced:
            author_swaps += 1
        if similarity_reduced:
            similarity_swaps += 1
        if series_reduced:
            series_swaps += 1
        if source_reduced:
            source_swaps += 1
        if use_shift:
            _rotate_right(items, position, candidate_position)
            _rotate_right(author_sets, position, candidate_position)
            _rotate_right(series_keys, position, candidate_position)
            _rotate_right(source_keys, position, candidate_position)
            _rotate_right(original_positions, position, candidate_position)
        else:
            items[position], items[candidate_position] = (
                items[candidate_position],
                items[position],
            )
            author_sets[position], author_sets[candidate_position] = (
                author_sets[candidate_position],
                author_sets[position],
            )
            series_keys[position], series_keys[candidate_position] = (
                series_keys[candidate_position],
                series_keys[position],
            )
            source_keys[position], source_keys[candidate_position] = (
                source_keys[candidate_position],
                source_keys[position],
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
        if author_reduced and not similarity_reduced and not series_reduced and not source_reduced:
            variety_reason = (
                "Moved up for variety so one author does not crowd your top picks"
            )
        elif series_reduced and not author_reduced and not similarity_reduced and not source_reduced:
            variety_reason = (
                "Moved up for variety so one series does not crowd your recommendations"
            )
        elif source_reduced and not author_reduced and not similarity_reduced and not series_reduced:
            variety_reason = "Moved up for variety across recommendation sources"
        else:
            variety_reason = (
                "Moved up for variety alongside closely related books in your top picks"
            )
        if variety_reason not in explanation_list:
            promoted["explanation"] = _insert_variety_explanation(
                explanation_list,
                variety_reason,
                legacy_append=legacy_author_keys,
            )

    reordered = sum(
        original_positions[position] != position for position in range(effective_slate_size)
    )
    diagnostics.update(
        {
            "applied": reordered > 0,
            "reason": "bounded_swaps" if reordered else "no_qualifying_swaps",
            "author_repeat_swaps": author_swaps,
            "similarity_swaps": similarity_swaps,
            "series_repeat_swaps": series_swaps,
            "source_repeat_swaps": source_swaps,
            "reordered_items": reordered,
        }
    )
    return items, diagnostics
