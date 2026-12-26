"""Experimental bounded coverage of independently supported reader interests.

This module contains subject-labeled and cached-vector variants that run after
v4; neither is enabled in serving. See docs/interest-coverage.md for study and
input requirements.
"""
from __future__ import annotations

from collections import Counter, defaultdict, deque
from collections.abc import Iterable, Mapping, Sequence
from hashlib import sha256
import math
from typing import Any

import numpy as np

from . import discovery_slate as slate
from .identity import book_row_identity_match_keys
from .subjects import preference_subjects, subject_feature_key

POLICY_VERSION = "interest-coverage-experiment-v1"
MAX_DISPLACEMENT = 3
MAX_SCORE_SACRIFICE = 2.0
SLATE_SIZE = 8
_GENERIC = frozenset({
    "fiction", "nonfiction", "non fiction", "literature", "novels", "fantasy", "romance",
    "science fiction", "historical fiction", "mystery", "thriller", "young adult", "adult fiction",
    "contemporary fiction", "general fiction", "classics", "adventure", "books", "history",
})

VECTOR_POLICY_VERSION = "vector-interest-coverage-experiment-v1"
VECTOR_MAX_HISTORY = 240
VECTOR_MAX_INTERESTS = 8
VECTOR_MIN_SUPPORT = 2
VECTOR_MAX_DISPLACEMENT = 3
VECTOR_MAX_SCORE_SACRIFICE = 2.0
VECTOR_READ_CLUSTER_SIMILARITY = 0.50
VECTOR_READ_CLUSTER_MARGIN = 0.06
VECTOR_CANDIDATE_SIMILARITY = 0.52
VECTOR_CANDIDATE_MARGIN = 0.05
VECTOR_NEGATIVE_MARGIN = 0.03
VECTOR_CENTROID_OVERLAP = 0.84


def _subjects(row: Mapping[str, Any]) -> set[str]:
    value = row.get("catalog_subjects") or row.get("genres") or row.get("rm_genres")
    return set(preference_subjects(value))


def _ids(items: Sequence[Mapping[str, Any]]) -> list[int] | None:
    result = []
    for item in items:
        raw = item.get("id")
        if isinstance(raw, bool) or not isinstance(raw, int) or raw <= 0:
            return None
        result.append(raw)
    return result if len(result) == len(set(result)) else None


def _score(item: Mapping[str, Any]) -> float | None:
    value = item.get("score")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return float(value) if math.isfinite(value) else None
    except OverflowError:
        return None


def _signature(item: Mapping[str, Any]) -> list[Any]:
    keys = book_row_identity_match_keys(item)
    return [item["id"], _score(item), sorted([list(key) for key in keys.exact_keys]),
            sorted([list(key) for key in keys.prefix_keys]), sorted(slate._author_keys(item)),
            slate._series_key(item), slate._source_key(item)]


def _support(history: Iterable[Mapping[str, Any]], vetted: set[str]):
    entries = []
    # Exclude duplicate identities rather than selecting their best rating.
    for row in history:
        if not isinstance(row, Mapping) or row.get("exclude_from_recommendations") not in (None, False, 0):
            continue
        keys = book_row_identity_match_keys(row)
        authors = slate._author_keys(row)
        if not keys or not authors or not row.get("title"):
            continue
        entries.append((row, keys, frozenset(authors), _subjects(row) & vetted))
    duplicates: set[int] = set()
    for i, (_, keys, _, _) in enumerate(entries):
        for j in range(i):
            if keys.matches_index(entries[j][1]):
                duplicates.update((i, j))
    by_subject = defaultdict(list)
    for i, (row, _, authors, labels) in enumerate(entries):
        if i in duplicates:
            continue
        rating = _score({"score": row.get("rating")})
        if rating is None or not 4 <= rating <= 5:
            continue
        for label in labels:
            by_subject[label].append((i, authors, slate._series_key(row)))
    result = {}
    for label, books in by_subject.items():
        # Two authors, not two works of the same writer, establish support.
        if len(books) >= 2 and any(not a[1] & b[1] for i, a in enumerate(books) for b in books[i + 1:]):
            result[label] = books
    # Overlapping supporting works or authors make purported interests ambiguous.
    ambiguous: set[str] = set()
    ordered_labels = sorted(result)
    for i, left in enumerate(ordered_labels):
        for right in ordered_labels[i + 1:]:
            lbooks, rbooks = result[left], result[right]
            if ({book[0] for book in lbooks} & {book[0] for book in rbooks}
                    or any(a[1] & b[1] for a in lbooks for b in rbooks)):
                ambiguous.update((left, right))
    return {key: value for key, value in result.items() if key not in ambiguous}


def _conflicts(items: Sequence[Mapping[str, Any]], vectors: Mapping[int, Any]) -> tuple[int, int, int, int]:
    cache: dict[int, Any] = {}
    totals = [0, 0, 0, 0]
    selected: list[Mapping[str, Any]] = []
    authors: list[Any] = []
    series: list[str] = []
    sources: list[str] = []
    for item in items:
        current_authors = slate._author_keys(item)
        current_series = slate._series_key(item)
        current_source = slate._source_key(item)
        values = slate._redundancy(item, current_authors, selected, authors, vectors, cache,
                                   candidate_series=current_series, selected_series=series,
                                   candidate_source=current_source, selected_sources=sources)
        totals = [a + b for a, b in zip(totals, values, strict=True)]
        selected.append(item)
        authors.append(current_authors)
        series.append(current_series)
        sources.append(current_source)
    return tuple(totals)  # type: ignore[return-value]


def rerank_interest_coverage(
    v4_items: Sequence[Mapping[str, Any]], history: Iterable[Mapping[str, Any]], *,
    vetted_subjects: Iterable[str] = (), candidate_vectors: Mapping[int, Any] | None = None,
    original_positions: Mapping[int, int] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Try one bounded swap; candidate lists and all input mappings are unchanged."""
    items = [dict(item) for item in v4_items]
    ids = _ids(items)
    diagnostics: dict[str, Any] = {"policy_version": POLICY_VERSION, "applied": False, "reason": "insufficient_evidence"}
    if ids is None or len(items) <= SLATE_SIZE:
        return items, diagnostics
    if original_positions is not None and (
        set(ids) != set(original_positions) or any(type(value) is not int for value in original_positions.values())
        or set(original_positions.values()) != set(range(len(items)))
        or any(abs(original_positions[cid] - index) > slate.MAX_DISPLACEMENT for index, cid in enumerate(ids))
    ):
        diagnostics["reason"] = "invalid_original_positions"
        return items, diagnostics
    vetted = {subject_feature_key(label) for label in vetted_subjects if isinstance(label, str)}
    vetted = {key for key in vetted if key not in _GENERIC and len(key.split()) >= 2}
    support = _support(history, vetted)
    diagnostics["supported_interests"] = len(support)
    if len(support) < 2:
        return items, diagnostics
    matches = [(_subjects(item) & support.keys()) for item in items]
    top = matches[:SLATE_SIZE]
    # Ambiguous top cards cannot establish concentration or absence.
    if any(len(subjects) > 1 for subjects in top):
        diagnostics["reason"] = "ambiguous_slate"
        return items, diagnostics
    counts = Counter(next(iter(subjects)) for subjects in top if subjects)
    before = _conflicts(items[:SLATE_SIZE], candidate_vectors or {})
    for position in range(SLATE_SIZE - 1, -1, -1):
        current = top[position]
        if len(current) != 1 or counts[next(iter(current))] < 3:
            continue
        old_score = _score(items[position])
        if old_score is None:
            continue
        for index in range(SLATE_SIZE, min(len(items), position + MAX_DISPLACEMENT + 1)):
            if len(matches[index]) != 1:
                continue
            target = next(iter(matches[index]))
            if counts[target] != 0:
                continue
            new_score = _score(items[index])
            if new_score is None or new_score < old_score - MAX_SCORE_SACRIFICE:
                continue
            candidate_authors = slate._author_keys(items[index])
            candidate_series = slate._series_key(items[index])
            if not candidate_authors or any(candidate_authors & authors or (candidate_series and candidate_series == series)
                                            for _, authors, series in support[target]):
                continue
            if original_positions is not None and (
                abs(original_positions[ids[index]] - position) > slate.MAX_DISPLACEMENT
                or abs(original_positions[ids[position]] - index) > slate.MAX_DISPLACEMENT
            ):
                continue
            trial = list(items[:SLATE_SIZE])
            trial[position] = items[index]
            others: list[Mapping[str, Any]] = [item for i, item in enumerate(items[:SLATE_SIZE]) if i != position]
            candidate_keys = book_row_identity_match_keys(items[index])
            if not candidate_keys or any(candidate_keys.matches(item) for item in others):
                continue
            if any(slate._redundancy(
                items[index], candidate_authors, others, [slate._author_keys(item) for item in others],
                candidate_vectors or {}, {}, candidate_series=candidate_series,
                selected_series=[slate._series_key(item) for item in others],
                candidate_source=slate._source_key(items[index]),
                selected_sources=[slate._source_key(item) for item in others],
            )):
                continue
            after = _conflicts(trial, candidate_vectors or {})
            if any(a > b for a, b in zip(after, before, strict=True)):
                continue
            # The affected prefix is private replay evidence; omit history and subjects.
            move = {"version": POLICY_VERSION, "prefix": [_signature(item) for item in items[:index + 1]],
                    "from": index, "to": position}
            items[position], items[index] = items[index], items[position]
            diagnostics.update({"applied": True, "reason": "recovered_interest", "move": move,
                                "before_covered": len(counts), "after_covered": len(counts) + 1})
            return items, diagnostics
    diagnostics["reason"] = "no_safe_move"
    return items, diagnostics


def replay_interest_coverage(archived_move: Mapping[str, Any], v4_items: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Replay a captured decision only when its entire affected prefix matches."""
    items = [dict(item) for item in v4_items]
    ids = _ids(items)
    if not isinstance(archived_move, Mapping) or archived_move.get("version") != POLICY_VERSION or ids is None:
        raise ValueError("Invalid interest coverage replay")
    start, end = archived_move.get("from"), archived_move.get("to")
    if (type(start) is not int or type(end) is not int or not 0 <= end < SLATE_SIZE <= start < len(items)
            or start - end > MAX_DISPLACEMENT
            or archived_move.get("prefix") != [_signature(item) for item in items[:start + 1]]):
        raise ValueError("Interest coverage replay does not match slate")
    items[end], items[start] = items[start], items[end]
    return items


def _normalized_vector(value: Any) -> np.ndarray | None:
    try:
        vector = np.asarray(value, dtype=np.float32).reshape(-1)
    except (TypeError, ValueError):
        return None
    if not vector.size or not np.isfinite(vector).all():
        return None
    norm = float(np.linalg.norm(vector))
    if not math.isfinite(norm) or norm <= 1e-8:
        return None
    return vector / norm


def _vector_fingerprint(value: Any) -> str:
    vector = _normalized_vector(value)
    if vector is None:
        return ""
    return sha256(vector.astype("<f4", copy=False).tobytes()).hexdigest()


def _independent_history_evidence(
    history: Iterable[Mapping[str, Any]], history_vectors: Mapping[int, Any]
) -> tuple[list[tuple[np.ndarray, frozenset[str], float]], list[np.ndarray]]:
    rows = list(deque(history, maxlen=VECTOR_MAX_HISTORY))
    seen_ids: set[int] = set()
    exact_owner: dict[tuple[str, ...], int] = {}
    prefix_owner: dict[tuple[str, ...], int] = {}
    duplicate_indices: set[int] = set()
    normalized_rows: list[tuple[int, Mapping[str, Any], float, frozenset[str], np.ndarray | None]] = []
    for index, row in enumerate(rows):
        if not isinstance(row, Mapping) or row.get("exclude_from_recommendations") not in (None, False, 0):
            continue
        raw_id = row.get("id")
        if isinstance(raw_id, bool) or not isinstance(raw_id, int) or raw_id <= 0 or raw_id in seen_ids:
            continue
        seen_ids.add(raw_id)
        rating = _score({"score": row.get("rating")})
        authors = frozenset(slate._author_keys(row))
        if rating is None or not 1 <= rating <= 5 or not authors or not row.get("title"):
            continue
        keys = book_row_identity_match_keys(row)
        prior = {
            *[exact_owner[key] for key in keys.exact_keys if key in exact_owner],
            *[prefix_owner[key] for key in keys.exact_keys if key in prefix_owner],
            *[exact_owner[key] for key in keys.prefix_keys if key in exact_owner],
        }
        if prior:
            duplicate_indices.add(index)
            duplicate_indices.update(prior)
        for key in keys.exact_keys:
            exact_owner.setdefault(key, index)
        for key in keys.prefix_keys:
            prefix_owner.setdefault(key, index)
        vector = _normalized_vector(history_vectors.get(raw_id))
        normalized_rows.append((index, row, rating, authors, vector))

    positive: list[tuple[np.ndarray, frozenset[str], float]] = []
    seen_positive_authors: set[str] = set()
    negative: list[np.ndarray] = []
    ordered_rows = sorted(
        normalized_rows,
        key=lambda value: (-value[2], -value[0]),
    )
    for index, _row, rating, authors, vector in ordered_rows:
        if index in duplicate_indices or vector is None:
            continue
        if rating >= 4:
            if authors & seen_positive_authors:
                continue
            seen_positive_authors.update(authors)
            positive.append((vector, authors, rating))
        elif rating <= 2:
            negative.append(vector)
    return positive, negative


def _infer_vector_interests(
    positives: Sequence[tuple[np.ndarray, frozenset[str], float]],
    *,
    cluster_similarity: float,
    cluster_margin: float,
    centroid_overlap: float,
) -> list[np.ndarray]:
    clusters: list[dict[str, Any]] = []
    for vector, _authors, rating in positives:
        similarities = [float(cluster["center"] @ vector) for cluster in clusters]
        best_index = max(range(len(similarities)), key=similarities.__getitem__) if similarities else -1
        best = similarities[best_index] if best_index >= 0 else -1.0
        runner_up = max(
            (score for index, score in enumerate(similarities) if index != best_index),
            default=-1.0,
        )
        if best >= cluster_similarity:
            if best - runner_up < cluster_margin:
                continue
            cluster = clusters[best_index]
            cluster["sum"] = cluster["sum"] + vector * max(1.0, rating - 3.0)
            cluster["weight"] += max(1.0, rating - 3.0)
            center = _normalized_vector(cluster["sum"])
            if center is not None:
                cluster["center"] = center
            cluster["count"] += 1
        elif len(clusters) < VECTOR_MAX_INTERESTS:
            clusters.append({
                "sum": vector * max(1.0, rating - 3.0),
                "weight": max(1.0, rating - 3.0),
                "center": vector,
                "count": 1,
            })

    supported = [
        cluster["center"]
        for cluster in clusters
        if cluster["count"] >= VECTOR_MIN_SUPPORT and cluster["center"] is not None
    ]
    ambiguous: set[int] = set()
    for left in range(len(supported)):
        for right in range(left + 1, len(supported)):
            if float(supported[left] @ supported[right]) >= centroid_overlap:
                ambiguous.update((left, right))
    return [center for index, center in enumerate(supported) if index not in ambiguous]


def _vector_interest_assignment(
    vector: Any,
    centers: Sequence[np.ndarray],
    negatives: Sequence[np.ndarray],
    *,
    candidate_similarity: float,
    candidate_margin: float,
    negative_margin: float,
) -> tuple[int, float] | None:
    current = _normalized_vector(vector)
    if current is None or not centers:
        return None
    similarities = [float(center @ current) if center.shape == current.shape else -1.0 for center in centers]
    best_index = max(range(len(similarities)), key=similarities.__getitem__)
    best = similarities[best_index]
    runner_up = max((score for i, score in enumerate(similarities) if i != best_index), default=-1.0)
    if best < candidate_similarity or best - runner_up < candidate_margin:
        return None
    if any(
        negative.shape == current.shape and float(negative @ current) >= best - negative_margin
        for negative in negatives
    ):
        return None
    return best_index, best


def _valid_original_positions(
    ids: Sequence[int], original_positions: Mapping[int, int] | None
) -> bool:
    if original_positions is None:
        return True
    if (
        set(ids) != set(original_positions)
        or any(type(value) is not int for value in original_positions.values())
        or set(original_positions.values()) != set(range(len(ids)))
    ):
        return False
    return all(
        abs(original_positions[candidate_id] - index) <= slate.MAX_DISPLACEMENT
        for index, candidate_id in enumerate(ids)
    )


def _vector_signature(item: Mapping[str, Any], vectors: Mapping[int, Any]) -> list[Any]:
    return [_signature(item), _vector_fingerprint(vectors.get(int(item["id"])))]


def rerank_vector_interest_coverage(
    base_items: Sequence[Mapping[str, Any]],
    history: Iterable[Mapping[str, Any]],
    history_vectors: Mapping[int, Any],
    candidate_vectors: Mapping[int, Any],
    *,
    original_positions: Mapping[int, int] | None = None,
    cluster_similarity: float = VECTOR_READ_CLUSTER_SIMILARITY,
    cluster_margin: float = VECTOR_READ_CLUSTER_MARGIN,
    candidate_similarity: float = VECTOR_CANDIDATE_SIMILARITY,
    candidate_margin: float = VECTOR_CANDIDATE_MARGIN,
    negative_margin: float = VECTOR_NEGATIVE_MARGIN,
    centroid_overlap: float = VECTOR_CENTROID_OVERLAP,
    max_score_sacrifice: float = VECTOR_MAX_SCORE_SACRIFICE,
    max_displacement: int = VECTOR_MAX_DISPLACEMENT,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Try one score-bounded coverage swap using independently liked vector interests.

    The input slate is the immutable v5 order. Missing vectors, weak or
    ambiguous interests, conflicting low-rated evidence, and failed hard
    variety or displacement checks all leave that order unchanged.
    """
    items = [dict(item) for item in base_items]
    ids: list[int] = []
    for item in items:
        raw = item.get("id")
        if isinstance(raw, bool) or not isinstance(raw, int) or raw <= 0:
            return items, {"policy_version": VECTOR_POLICY_VERSION, "applied": False, "reason": "invalid_slate"}
        ids.append(raw)
    diagnostics: dict[str, Any] = {
        "policy_version": VECTOR_POLICY_VERSION,
        "applied": False,
        "reason": "insufficient_evidence",
    }
    if len(ids) <= SLATE_SIZE or len(ids) != len(set(ids)):
        return items, {**diagnostics, "reason": "invalid_slate"}
    bounded_parameters = (
        cluster_similarity,
        cluster_margin,
        candidate_similarity,
        candidate_margin,
        negative_margin,
        centroid_overlap,
        max_score_sacrifice,
    )
    if (
        not _valid_original_positions(ids, original_positions)
        or type(max_displacement) is not int
        or not 1 <= max_displacement <= slate.MAX_DISPLACEMENT
        or any(not math.isfinite(float(value)) for value in bounded_parameters)
        or any(not 0 <= value <= 1 for value in bounded_parameters[:-1])
        or max_score_sacrifice < 0
    ):
        return items, {**diagnostics, "reason": "invalid_guard"}

    positives, negatives = _independent_history_evidence(history, history_vectors)
    centers = _infer_vector_interests(
        positives,
        cluster_similarity=cluster_similarity,
        cluster_margin=cluster_margin,
        centroid_overlap=centroid_overlap,
    )
    diagnostics["supported_interests"] = len(centers)
    if len(centers) < 2:
        return items, diagnostics
    assignments = [
        _vector_interest_assignment(
            candidate_vectors.get(candidate_id),
            centers,
            negatives,
            candidate_similarity=candidate_similarity,
            candidate_margin=candidate_margin,
            negative_margin=negative_margin,
        )
        for candidate_id in ids
    ]
    top_assignments = assignments[:SLATE_SIZE]
    counts = Counter(assignment[0] for assignment in top_assignments if assignment is not None)
    diagnostics["covered_interests"] = len(counts)
    if not counts:
        return items, {**diagnostics, "reason": "unmatched_slate"}
    before = _conflicts(items[:SLATE_SIZE], candidate_vectors)
    safe_sacrifices = float(max_score_sacrifice)
    possible: list[tuple[float, float, int, int, int, int]] = []
    for position, outgoing in enumerate(items[:SLATE_SIZE]):
        outgoing_assignment = top_assignments[position]
        if outgoing_assignment is None or counts[outgoing_assignment[0]] < 2:
            continue
        old_score = _score(outgoing)
        if old_score is None:
            continue
        first_index = max(SLATE_SIZE, position + 1)
        last_index = min(len(items), position + max_displacement + 1)
        for index in range(first_index, last_index):
            incoming_assignment = assignments[index]
            if incoming_assignment is None or counts[incoming_assignment[0]] != 0:
                continue
            incoming = items[index]
            new_score = _score(incoming)
            if new_score is None or new_score < old_score - safe_sacrifices:
                continue
            incoming_authors = slate._author_keys(incoming)
            selected = [item for slot, item in enumerate(items[:SLATE_SIZE]) if slot != position]
            if not incoming_authors or any(incoming_authors & slate._author_keys(item) for item in selected):
                continue
            incoming_keys = book_row_identity_match_keys(incoming)
            if not incoming_keys or any(incoming_keys.matches(item) for item in selected):
                continue
            trial = list(items[:SLATE_SIZE])
            trial[position] = incoming
            after = _conflicts(trial, candidate_vectors)
            if any(after_value > before_value for after_value, before_value in zip(after, before, strict=True)):
                continue
            if original_positions is not None and (
                abs(original_positions[ids[index]] - position) > slate.MAX_DISPLACEMENT
                or abs(original_positions[ids[position]] - index) > slate.MAX_DISPLACEMENT
            ):
                continue
            possible.append((new_score, incoming_assignment[1], -position, index, position, ids[index]))
    if not possible:
        return items, {**diagnostics, "reason": "no_safe_move"}
    _score_value, similarity, _position_order, index, position, incoming_id = max(possible)
    move = {
        "version": VECTOR_POLICY_VERSION,
        "prefix": [_vector_signature(item, candidate_vectors) for item in items[:index + 1]],
        "from": index,
        "to": position,
        "similarity": round(similarity, 5),
        "original_positions": (
            [original_positions[ids[position]], original_positions[incoming_id]]
            if original_positions is not None
            else None
        ),
    }
    items[position], items[index] = items[index], items[position]
    diagnostics.update({
        "applied": True,
        "reason": "recovered_vector_interest",
        "before_covered": len(counts),
        "after_covered": len(counts) + 1,
        "move": move,
    })
    return items, diagnostics


def replay_vector_interest_coverage(
    archived_move: Mapping[str, Any],
    base_items: Sequence[Mapping[str, Any]],
    candidate_vectors: Mapping[int, Any],
    *,
    original_positions: Mapping[int, int] | None = None,
) -> list[dict[str, Any]]:
    """Replay a vector-interest swap only when base rows and cached vectors match."""
    items = [dict(item) for item in base_items]
    ids = _ids(items)
    if not isinstance(archived_move, Mapping) or archived_move.get("version") != VECTOR_POLICY_VERSION or ids is None:
        raise ValueError("Invalid vector interest coverage replay")
    start, end = archived_move.get("from"), archived_move.get("to")
    if (
        type(start) is not int
        or type(end) is not int
        or not 0 <= end < SLATE_SIZE <= start < len(items)
        or start - end > VECTOR_MAX_DISPLACEMENT
    ):
        raise ValueError("Vector interest coverage replay does not match slate")
    expected_prefix = [_vector_signature(item, candidate_vectors) for item in items[:start + 1]]
    if archived_move.get("prefix") != expected_prefix:
        raise ValueError("Vector interest coverage replay does not match slate")
    saved_positions = archived_move.get("original_positions")
    if saved_positions is not None:
        if original_positions is None:
            raise ValueError("Vector interest coverage replay needs original positions")
        current_positions = [original_positions.get(ids[end]), original_positions.get(ids[start])]
        if current_positions != saved_positions:
            raise ValueError("Vector interest coverage replay does not match original positions")
    items[end], items[start] = items[start], items[end]
    return items
