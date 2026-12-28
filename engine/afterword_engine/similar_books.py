"""Local Find similar ordering for a read, candidate, or custom list."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Iterator, Mapping, Sequence
import math
import threading
import time
from typing import Any

import numpy as np

from .book_reference import BookReference
from .identity import book_identity, book_row_author_identity_keys_readonly
from .lexical import word_weights
from .open_catalog import CatalogWork, OpenCatalog, catalog_key, topic_key
from .subjects import preference_subjects

Book = Mapping[str, Any]
Feature = tuple[str, str | int]
NEGATIVE_SEED_WEIGHT = 0.5
# Each (backend, model, dimension) must pass both semantic retrieval phases.
HYBRID_TARGETS: frozenset[tuple[str, str, int]] = frozenset()


_FORMAT_WORDS = frozenset(
    "book books ebook ebooks kindle edition editions series novel novels volume volumes "
    "fiction nonfiction paperback hardcover audiobook unabridged bestseller bestselling".split()
)


def _content_weights(text: str) -> dict[str, float]:
    # The analyzer emits words and pairs. Test the second word only
    # when the first is noise. Keep numeric titles such as 1984.
    kept = {}
    for token, weight in word_weights(text).items():
        first, _, second = token.partition(" ")
        if first in _FORMAT_WORDS or (len(first) < 3 and first.isdecimal()):
            if not second or second in _FORMAT_WORDS or (len(second) < 3 and second.isdecimal()):
                continue
        kept[token] = weight
    norm = math.sqrt(sum(w * w for w in kept.values()))
    if norm == 1:
        return kept
    return {token: w / norm for token, w in kept.items()}


def _text_features(
    name: str, labels: str, synopsis: str, vocabulary: set[str] | None, needles: tuple[str, ...],
) -> Iterator[tuple[Feature, float]]:
    # Each retained bigram includes a retained unigram. If none of a
    # short seed's words occurs even as a substring, skip tokenization.
    # Positive matches still require exact tokens from the analyzer.
    if needles:
        text = " ".join((name, labels, synopsis)).lower()
        if not any(term in text for term in needles):
            return
    # Analyze fields separately. This avoids synthetic matches on the
    # "Subjects:" prefix, contributors' first names and cross-field bigrams.
    title = _content_weights(name)
    terms = dict(title)
    for text, weight in ((labels, 0.35), (synopsis, 0.9)):
        if text:
            for token, value in _content_weights(text).items():
                terms[token] = terms.get(token, 0.0) + weight * value
    # Normalize against the complete text, but skip the work for
    # candidates with no possible overlap and omit unused features.
    if vocabulary is None or not vocabulary.isdisjoint(terms):
        norm = math.sqrt(sum(w * w for w in terms.values()))
        for token, value in terms.items():
            if vocabulary is None or token in vocabulary:
                yield ("text", token), value / norm
    for token, value in title.items():
        yield ("title", token), math.sqrt(0.2) * value


def _features(
    row: Book, catalog: OpenCatalog | None, vocabulary: set[str] | None = None,
    needles: tuple[str, ...] = (),
) -> Iterator[tuple[Feature, float]]:
    subjects = preference_subjects(row.get("catalog_subjects") or row.get("genres"))
    labels = dict.fromkeys(label for name in subjects.values() if (label := topic_key(name)))
    synopsis = row.get("catalog_synopsis") if "rating" in row else row.get("description")
    yield from _text_features(
        str(row.get("title") or ""), " ".join(labels), str(synopsis or "")[:600], vocabulary, needles,
    )
    work = catalog.match(row) if catalog is not None else None
    yield from catalog_features(labels, book_row_author_identity_keys_readonly(row), catalog, work)


def catalog_features(
    labels: Collection[str], authors: Collection[str], catalog: OpenCatalog | None, work: CatalogWork | None,
) -> Iterator[tuple[Feature, float]]:
    """Exact catalog matches only. Never infer new topics from the title."""
    topics = {catalog_key(label): 1.0 for label in labels}
    if catalog is not None and work is not None:
        for key in (*work.library_topics, *(catalog.topic_codes[i] for i in work.labels)):
            topics.setdefault(key, 0.45 if labels else 1.0)
    norm = math.sqrt(sum(w * w for w in topics.values()))
    for key, value in topics.items():
        yield ("subject", key), math.sqrt(0.17) * value / norm
    for author in authors:
        yield ("author", author), math.sqrt(0.5 / len(authors))


def _community_scores(seeds: Sequence[Book], candidates: Sequence[Book], ref: BookReference) -> np.ndarray:
    """Sum community affinity before averaging over this group of anchors."""
    size = len(ref.books)

    def match(row):
        return ref.match(book_identity(row.get("title"), row.get("author")))

    direction = np.zeros(ref.choice.shape[1])
    links = np.zeros(size)
    for row in seeds:
        index = match(row)
        if index is None:
            continue
        if index < size:
            direction += ref.choice[index]
            links[ref.links[index]] += np.arcsinh(10 * ref.strengths[index])
        else:
            direction += 0.5 * ref.choice[index]

    scores = np.zeros(len(candidates))
    if not np.any(direction) and not np.any(links):
        return scores
    for i, row in enumerate(candidates):
        index = match(row)
        if index is not None:
            similarity = max(0.0, float(direction @ ref.choice[index]))
            scores[i] = (
                0.5 * similarity + 0.25 * links[index] if index < size else 0.25 * similarity
            )
    return scores


def _overlap_scores(
    size: int, center: Mapping[Feature, float], shared: Mapping[Feature, list[tuple[int, float]]],
) -> np.ndarray:
    """Weight shared terms by their frequency in the complete candidate pool."""
    scores = np.zeros(size)
    for key, matches in shared.items():
        factor = center[key]
        if size >= 8 and key[0] != "author":
            factor *= max(0.1, math.log((size + 1) / (len(matches) + 1)) / math.log((size + 1) / 2))
        for i, weight in matches:
            scores[i] += weight * factor
    return scores


def local_similarities(
    seeds: Sequence[Book], candidates: Sequence[Book], reference: BookReference | None,
    negative_seeds: Sequence[Book] = (),
    *,
    catalog: OpenCatalog | None = None,
) -> np.ndarray:
    """Compute the mean without allocating a candidates-by-list-sized matrix."""
    if not seeds:
        raise ValueError("A similarity search needs at least one book")
    center: dict[Feature, float] = defaultdict(float)
    in_worker = threading.current_thread() is not threading.main_thread()
    for i, seed in enumerate(seeds):
        if in_worker and i and i % 32 == 0:
            time.sleep(0.0002)
        for key, weight in _features(seed, catalog):
            center[key] += weight
    # Keep the two groups equally weighted per book within each group.
    # Only evidence shared with a positive anchor can earn a match.
    if negative_seeds:
        penalty = NEGATIVE_SEED_WEIGHT * len(seeds) / len(negative_seeds)
        for i, seed in enumerate(negative_seeds):
            if in_worker and i and i % 32 == 0:
                time.sleep(0.0002)
            for key, weight in _features(seed, catalog):
                center[key] -= penalty * weight
    # Retain only shared terms. A word repeated in every book should
    # contribute less than an uncommon one, even for a long custom list.
    shared: dict[Feature, list[tuple[int, float]]] = defaultdict(list)
    vocabulary = {token for (kind, token) in center if kind == "text" and isinstance(token, str)}
    words = tuple(token for token in vocabulary if " " not in token)
    needles = words if len(words) <= 16 else ()
    if not any(kind == "subject" for kind, _ in center):
        catalog = None
    for i, row in enumerate(candidates):
        if in_worker and i and i % 32 == 0:
            time.sleep(0.0002)
        for key, weight in _features(row, catalog, vocabulary, needles):
            if key in center:
                shared[key].append((i, weight))
    scores = _overlap_scores(len(candidates), center, shared)
    if reference is not None:
        scores += _community_scores(seeds, candidates, reference)
        if negative_seeds:
            scores -= penalty * _community_scores(negative_seeds, candidates, reference)
    scores = np.nan_to_num(scores, nan=0.0, posinf=0.0, neginf=0.0)
    return np.maximum(scores, 0.0) / len(seeds)


def adjust_for_fit(similarities: np.ndarray, candidates: Sequence[Book]) -> np.ndarray:
    """Favor likely fits among related works without giving unrelated titles a match."""
    # The cold-start ranker assigns 54 to a complete record. Cap the
    # multiplier on both sides and leave the original Discover score intact.
    fit = np.array([c["score"] if c.get("score") is not None else 54 for c in candidates], dtype=float)
    return similarities * (1 + np.clip((fit - 54) * 0.02, -0.4, 0.4))


def uses_hybrid(
    backend: str, model: str, dimensions: int, anchor_type: str, pool_size: int,
) -> bool:
    return (
        60 <= pool_size <= 4800 and anchor_type in {"candidate", "read"}
        and (backend, model, dimensions) in HYBRID_TARGETS
    )


def typical_similarity(candidates: np.ndarray) -> np.ndarray:
    """Mean cosine of each unit vector to the pool, without a square matrix."""
    return candidates @ candidates.mean(axis=0, dtype=np.float64)


def hybrid_similarities(cosines: np.ndarray, typical: np.ndarray, local: np.ndarray) -> np.ndarray:
    """Reward specific matches and downweight books close to almost everything."""
    spread = np.std(cosines, axis=-1, keepdims=True, dtype=np.float64)
    return cosines - 0.5 * typical + 8.0 * spread * np.sqrt(np.maximum(local, 0.0))
