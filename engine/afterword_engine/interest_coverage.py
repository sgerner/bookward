"""Experimental bounded coverage of independently supported reader interests.

This pure pass runs after v4; it is not enabled in serving. See the study and
input requirements in docs/interest-coverage.md.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
import math
from typing import Any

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
