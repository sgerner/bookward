"""Local Find similar ordering for a read, candidate, or custom list."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterator, Mapping, Sequence
import math
import threading
import time
from typing import Any

import numpy as np

from .book_reference import BookReference
from .identity import book_identity, book_row_author_identity_keys_readonly
from .lexical import document, word_weights
from .subjects import preference_subjects

Book = Mapping[str, Any]


def _features(row: Book) -> Iterator[tuple[tuple[str, str], float]]:
    # Separate unit-length blocks keep a long synopsis from washing out a
    # matching title, topic or contributor. Weights apply on both sides.
    for token, weight in word_weights(document(row)).items():
        yield ("text", token), weight
    for token, weight in word_weights(str(row.get("title") or "")).items():
        yield ("title", token), math.sqrt(0.7) * weight
    subjects = preference_subjects(row.get("catalog_subjects") or row.get("genres"))
    for key in subjects:
        yield ("subject", key), math.sqrt(0.35 / len(subjects))
    authors = book_row_author_identity_keys_readonly(row)
    for key in authors:
        yield ("author", key), math.sqrt(0.25 / len(authors))


NEGATIVE_SEED_WEIGHT = 0.5


def _community_scores(
    seeds: Sequence[Book],
    candidates: Sequence[Book],
    ref: BookReference,
    negative_seeds: Sequence[Book] = (),
) -> np.ndarray:
    """Mean affinity to the anchors, with no popularity or book quality prior."""
    if not seeds:
        return np.zeros(len(candidates))
    size = len(ref.books)

    def match(row):
        return ref.match(book_identity(row.get("title"), row.get("author")))

    pos_direction = np.zeros(ref.choice.shape[1])
    pos_links = np.zeros(size)
    for row in seeds:
        index = match(row)
        if index is None:
            continue
        if index < size:
            pos_direction += ref.choice[index]
            pos_links[ref.links[index]] += np.arcsinh(10 * ref.strengths[index])
        else:
            pos_direction += 0.5 * ref.choice[index]
    direction = pos_direction / len(seeds)
    links = pos_links / len(seeds)

    if negative_seeds:
        neg_direction = np.zeros(ref.choice.shape[1])
        neg_links = np.zeros(size)
        for row in negative_seeds:
            index = match(row)
            if index is None:
                continue
            if index < size:
                neg_direction += ref.choice[index]
                neg_links[ref.links[index]] += np.arcsinh(10 * ref.strengths[index])
            else:
                neg_direction += 0.5 * ref.choice[index]
        direction = direction - NEGATIVE_SEED_WEIGHT * (neg_direction / len(negative_seeds))
        links = links - NEGATIVE_SEED_WEIGHT * (neg_links / len(negative_seeds))

    scores = np.zeros(len(candidates))
    if not np.any(direction) and not np.any(links):
        return scores
    has_negatives = bool(negative_seeds)
    for i, row in enumerate(candidates):
        index = match(row)
        if index is not None:
            raw_similarity = float(direction @ ref.choice[index])
            similarity = raw_similarity if has_negatives else max(0.0, raw_similarity)
            scores[i] = (
                0.5 * similarity + 0.25 * links[index] if index < size else 0.25 * similarity
            )
    return scores


def local_similarities(
    seeds: Sequence[Book],
    candidates: Sequence[Book],
    reference: BookReference | None,
    negative_seeds: Sequence[Book] = (),
) -> np.ndarray:
    """Compute the mean without allocating a candidates-by-list-sized matrix."""
    if not seeds:
        raise ValueError("A similarity search needs at least one book")
    center: dict[tuple[str, str], float] = defaultdict(float)
    scores = np.zeros(len(candidates))
    in_worker = threading.current_thread() is not threading.main_thread()
    pos_scale = 1.0 / len(seeds)
    for i, seed in enumerate(seeds):
        if in_worker and i and i % 32 == 0:
            time.sleep(0.0002)
        for key, weight in _features(seed):
            center[key] += weight * pos_scale
    if negative_seeds:
        neg_scale = NEGATIVE_SEED_WEIGHT / len(negative_seeds)
        for i, seed in enumerate(negative_seeds):
            if in_worker and i and i % 32 == 0:
                time.sleep(0.0002)
            for key, weight in _features(seed):
                center[key] -= weight * neg_scale
    for i, row in enumerate(candidates):
        if in_worker and i and i % 32 == 0:
            time.sleep(0.0002)
        scores[i] = sum(weight * center.get(key, 0.0) for key, weight in _features(row))
    if reference is not None:
        scores += _community_scores(seeds, candidates, reference, negative_seeds=negative_seeds)
    scores = np.nan_to_num(scores, nan=0.0, posinf=0.0, neginf=0.0)
    return np.maximum(scores, 0.0)


def adjust_for_fit(similarities: np.ndarray, candidates: Sequence[Book]) -> np.ndarray:
    """Favor likely fits among related works without giving unrelated titles a match."""
    # The cold-start ranker assigns 54 to a complete record. Cap the
    # multiplier on both sides and leave the original Discover score intact.
    fit = np.array([c["score"] if c.get("score") is not None else 54 for c in candidates], dtype=float)
    return similarities * (1 + np.clip((fit - 54) * 0.02, -0.4, 0.4))
