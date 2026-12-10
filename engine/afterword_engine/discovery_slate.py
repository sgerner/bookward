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


_UNRESOLVED_VECTOR = object()


class _WindowVectors:
    """Sliding-window store for normalized candidate vectors.

    Uses a preallocated float32 matrix with O(1) add and O(1) swap-with-last
    eviction when all window vectors share a single dimension, falling back to
    per-vector dot products if mixed vector dimensions are encountered.
    """

    __slots__ = (
        "_initial_capacity",
        "_matrix",
        "_row_count",
        "_pos_to_row",
        "_row_to_pos",
        "_mixed_mode",
        "_fallback",
    )

    def __init__(self, initial_capacity: int) -> None:
        self._initial_capacity = max(1, initial_capacity)
        self._matrix: np.ndarray | None = None
        self._row_count = 0
        self._pos_to_row: dict[int, int] = {}
        self._row_to_pos: list[int] = []
        self._mixed_mode = False
        self._fallback: dict[int, np.ndarray] = {}

    def add(self, pos: int, vec: np.ndarray | None) -> None:
        if vec is None:
            return
        if self._mixed_mode:
            self._fallback[pos] = vec
            return
        matrix = self._matrix
        if matrix is None:
            matrix = np.empty((self._initial_capacity, vec.shape[0]), dtype=np.float32)
            matrix[0] = vec
            self._matrix = matrix
            self._row_count = 1
            self._pos_to_row[pos] = 0
            self._row_to_pos.append(pos)
            return
        if vec.shape[0] != matrix.shape[1]:
            self._mixed_mode = True
            self._fallback = {
                self._row_to_pos[row_idx]: matrix[row_idx].copy()
                for row_idx in range(self._row_count)
            }
            self._fallback[pos] = vec
            self._matrix = None
            self._row_count = 0
            self._pos_to_row.clear()
            self._row_to_pos.clear()
            return
        row_count = self._row_count
        if row_count == matrix.shape[0]:
            grown = np.empty((matrix.shape[0] * 2, matrix.shape[1]), dtype=np.float32)
            grown[:row_count] = matrix
            matrix = grown
            self._matrix = matrix
        matrix[row_count] = vec
        self._pos_to_row[pos] = row_count
        self._row_to_pos.append(pos)
        self._row_count = row_count + 1

    def evict(self, pos: int) -> None:
        if self._mixed_mode:
            self._fallback.pop(pos, None)
            return
        row_idx = self._pos_to_row.pop(pos, None)
        if row_idx is None:
            return
        last_idx = self._row_count - 1
        if row_idx != last_idx:
            assert self._matrix is not None
            self._matrix[row_idx] = self._matrix[last_idx]
            moved_pos = self._row_to_pos[last_idx]
            self._row_to_pos[row_idx] = moved_pos
            self._pos_to_row[moved_pos] = row_idx
        self._row_to_pos.pop()
        self._row_count = last_idx

    def count_similar(self, vec: np.ndarray | None) -> int:
        if vec is None:
            return 0
        if self._mixed_mode:
            vec_shape = vec.shape
            count = 0
            for other in self._fallback.values():
                if other.shape == vec_shape:
                    val = float(np.dot(vec, other))
                    if math.isfinite(val) and val >= NEAR_DUPLICATE_COSINE:
                        count += 1
            return count
        row_count = self._row_count
        matrix = self._matrix
        if row_count == 0 or matrix is None or vec.shape[0] != matrix.shape[1]:
            return 0
        dots = matrix[:row_count] @ vec
        return int(np.count_nonzero(np.isfinite(dots) & (dots >= NEAR_DUPLICATE_COSINE)))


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
    scores = [_score(item) for item in items]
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
    has_vectors = bool(vectors)
    normalized_vectors: dict[int, np.ndarray | None] = {}
    item_vectors: list[Any] = [_UNRESOLVED_VECTOR] * len(items) if has_vectors else []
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

    use_window = is_legacy_slate_policy or effective_window_size > 0
    window_author_counts: dict[str, int] = {}
    window_series_counts: dict[str, int] = {}
    window_source_counts: dict[str, int] = {}
    window_vectors = (
        _WindowVectors(
            effective_window_size
            if (not is_legacy_slate_policy and effective_window_size > 0)
            else max(8, effective_slate_size)
        )
        if (has_vectors and use_window)
        else None
    )

    def _get_item_vector(idx: int) -> np.ndarray | None:
        vec = item_vectors[idx]
        if vec is _UNRESOLVED_VECTOR:
            vec = _normalized_vector(vectors, items[idx], normalized_vectors)
            item_vectors[idx] = vec
        return vec

    def _metadata_overflow(idx: int) -> tuple[int, int, int]:
        author_overflow = 0
        item_authors = author_sets[idx]
        if item_authors:
            for author_key in item_authors:
                if (
                    author_key not in exempt_author_keys
                    and window_author_counts.get(author_key, 0) >= MAX_BOOKS_PER_AUTHOR
                ):
                    author_overflow = 1
                    break
        series_overflow = 0
        source_overflow = 0
        if enforce_series_and_source:
            item_series = series_keys[idx]
            if (
                item_series
                and item_series not in exempt_series_keys
                and window_series_counts.get(item_series, 0) >= MAX_BOOKS_PER_SERIES
            ):
                series_overflow = 1
            item_source = source_keys[idx]
            if (
                item_source
                and window_source_counts.get(item_source, 0) >= MAX_BOOKS_PER_SOURCE
            ):
                source_overflow = 1
        return author_overflow, series_overflow, source_overflow

    author_swaps = 0
    similarity_swaps = 0
    series_swaps = 0
    source_swaps = 0
    for position in range(effective_slate_size):
        if position == 0 or not use_window:
            continue

        prev_pos = position - 1
        for author_key in author_sets[prev_pos]:
            window_author_counts[author_key] = window_author_counts.get(author_key, 0) + 1
        if enforce_series_and_source:
            prev_series = series_keys[prev_pos]
            if prev_series:
                window_series_counts[prev_series] = (
                    window_series_counts.get(prev_series, 0) + 1
                )
            prev_source = source_keys[prev_pos]
            if prev_source:
                window_source_counts[prev_source] = (
                    window_source_counts.get(prev_source, 0) + 1
                )
        if window_vectors is not None:
            window_vectors.add(prev_pos, _get_item_vector(prev_pos))

        if not is_legacy_slate_policy and position > effective_window_size:
            evict_pos = position - effective_window_size - 1
            for author_key in author_sets[evict_pos]:
                remaining = window_author_counts[author_key] - 1
                if remaining <= 0:
                    del window_author_counts[author_key]
                else:
                    window_author_counts[author_key] = remaining
            if enforce_series_and_source:
                evict_series = series_keys[evict_pos]
                if evict_series:
                    remaining = window_series_counts[evict_series] - 1
                    if remaining <= 0:
                        del window_series_counts[evict_series]
                    else:
                        window_series_counts[evict_series] = remaining
                evict_source = source_keys[evict_pos]
                if evict_source:
                    remaining = window_source_counts[evict_source] - 1
                    if remaining <= 0:
                        del window_source_counts[evict_source]
                    else:
                        window_source_counts[evict_source] = remaining
            if window_vectors is not None:
                window_vectors.evict(evict_pos)

        cur_author, cur_series, cur_source = _metadata_overflow(position)
        cur_similar = (
            window_vectors.count_similar(_get_item_vector(position))
            if window_vectors is not None
            else 0
        )
        current_redundancy = (cur_author, cur_similar, cur_series, cur_source)
        current_cost = cur_author + cur_similar + cur_series + cur_source
        if current_cost == 0:
            continue

        current_score = scores[position]
        min_candidate_score = current_score - max_score_sacrifice
        moved_back = original_positions[position]
        best: (
            tuple[tuple[int, float, int, int], int, tuple[int, int, int, int], bool]
            | None
        ) = None
        last_position = min(len(items) - 1, position + effective_max_displacement)
        for candidate_position in range(position + 1, last_position + 1):
            moved_forward = original_positions[candidate_position]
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
            candidate_score = scores[candidate_position]
            if candidate_score < min_candidate_score:
                continue
            cand_author, cand_series, cand_source = _metadata_overflow(candidate_position)
            meta_cost = cand_author + cand_series + cand_source
            if meta_cost >= current_cost:
                continue
            neg_candidate_score = -candidate_score
            dist = candidate_position - position
            if (
                best is not None
                and (meta_cost, neg_candidate_score, dist, moved_forward) >= best[0]
            ):
                continue
            cand_similar = (
                window_vectors.count_similar(_get_item_vector(candidate_position))
                if window_vectors is not None
                else 0
            )
            candidate_cost = meta_cost + cand_similar
            if candidate_cost >= current_cost:
                continue
            # Prefer fewer conflicts, then higher score, then the nearest and
            # earliest original candidate for stable deterministic ties.
            key = (
                candidate_cost,
                neg_candidate_score,
                dist,
                moved_forward,
            )
            if best is None or key < best[0]:
                best = (
                    key,
                    candidate_position,
                    (cand_author, cand_similar, cand_series, cand_source),
                    use_shift,
                )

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
            _rotate_right(scores, position, candidate_position)
            _rotate_right(author_sets, position, candidate_position)
            _rotate_right(series_keys, position, candidate_position)
            _rotate_right(source_keys, position, candidate_position)
            _rotate_right(original_positions, position, candidate_position)
            if has_vectors:
                _rotate_right(item_vectors, position, candidate_position)
        else:
            items[position], items[candidate_position] = (
                items[candidate_position],
                items[position],
            )
            scores[position], scores[candidate_position] = (
                scores[candidate_position],
                scores[position],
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
            if has_vectors:
                item_vectors[position], item_vectors[candidate_position] = (
                    item_vectors[candidate_position],
                    item_vectors[position],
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
