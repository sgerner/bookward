"""Exact local word and word-pair matching without changing cached embeddings."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from functools import lru_cache
import math
import threading
import time
from typing import Any

import numpy as np

from .subjects import normalize_subjects


SHORT_SEMANTIC_BACKEND = "fastembed"
SHORT_SEMANTIC_MODEL = "BAAI/bge-small-en-v1.5"


def document(item):
    # Read embeddings already exist in production with this exact representation.
    # Keep it stable so adding cleaner candidate subjects does not invalidate the
    # cache for every historical read.
    if "rating" in item:
        return (
            f"{item.get('title', '')} {item.get('author', '')} "
            f"{item.get('genres') or '[]'} {item.get('description', '')}"
        )
    genres = normalize_subjects(item.get("genres", "[]"), limit=8)
    subjects = "; ".join(genres)
    return " ".join(
        str(value).strip()
        for value in (
            item.get("title", ""),
            item.get("author", ""),
            item.get("description", ""),
            f"Subjects: {subjects}" if subjects else "",
        )
        if str(value or "").strip()
    )


def uses_local_words(backend: object, model: object) -> bool:
    return backend == "local" and model == "hashing-768"


def vectors_use_local_words(vectors: object) -> bool:
    """Anonymous matrices have no known tokenizer. Only trust named cached vectors."""
    return uses_local_words(
        getattr(vectors, "embedding_backend", None), getattr(vectors, "embedding_model", None)
    )


def uses_semantic_model(backend: object, model: object) -> bool:
    """Recognize configured model providers without inferring from vector dimensions."""
    return bool(model) and backend in ("fastembed", "sentence-transformers", "ollama", "openai-compatible")


def vectors_use_semantic_model(vectors: object) -> bool:
    return uses_semantic_model(
        getattr(vectors, "embedding_backend", None), getattr(vectors, "embedding_model", None)
    )


def uses_short_semantic_model(backend: object, model: object) -> bool:
    return backend == SHORT_SEMANTIC_BACKEND and model == SHORT_SEMANTIC_MODEL


def vectors_use_short_semantic_model(vectors: object) -> bool:
    return uses_short_semantic_model(
        getattr(vectors, "embedding_backend", None), getattr(vectors, "embedding_model", None)
    )


@lru_cache(maxsize=1)
def _analyzer():
    # Reuse the local provider's tokenizer, word pairs and stop word list.
    from .embeddings import LocalHashingEmbedder

    return LocalHashingEmbedder().vectorizer.build_analyzer()


def word_weights(text: str) -> dict[str, float]:
    counts = Counter(_analyzer()(text))
    # Normalize before projecting onto the history vocabulary. New words
    # in a long description still belong in the denominator.
    norm = math.sqrt(sum(n * n for n in counts.values()))
    return {token: n / norm for token, n in counts.items()}


_TITLE_NOISE = frozenset(
    "book books kindle edition editions series novel novels volume complete trilogy saga stories "
    "story author award bestselling best selling york times part fiction collection guide audio "
    "audiobook unabridged paperback hardcover illustrated omnibus".split()
)


def title_terms(title: object) -> tuple[str, ...]:
    """Distinct content words only, preserving order for deterministic sums."""
    return tuple(dict.fromkeys(
        token for token in _analyzer()(str(title or ""))
        if len(token) >= 4 and token.isalpha() and token not in _TITLE_NOISE
    ))


def _terms(rows: Iterable[Mapping[str, Any]]):
    worker = threading.current_thread() is not threading.main_thread()
    for i, row in enumerate(rows):
        if worker and i and i % 16 == 0:
            time.sleep(0.0002)
        yield word_weights(document(row))


@dataclass(frozen=True, slots=True, eq=False)
class WordHistory:
    """Private, sparse counts aligned to the deduplicated history rows."""

    _vectorizer: Any
    _matrix: Any

    def __post_init__(self) -> None:
        for array in (self._matrix.data, self._matrix.indices, self._matrix.indptr):
            array.setflags(write=False)

    @classmethod
    def from_reads(cls, rows: Iterable[Mapping[str, Any]]) -> WordHistory:
        from sklearn.feature_extraction import DictVectorizer

        vectorizer = DictVectorizer(dtype=np.float32, sort=False)
        return cls(vectorizer, vectorizer.fit_transform(_terms(rows)))

    def subset(self, indices: list[int]) -> WordHistory:
        return WordHistory(self._vectorizer, self._matrix[indices])

    def similarities(self, candidates: Iterable[Mapping[str, Any]]) -> np.ndarray:
        queries = self._vectorizer.transform(_terms(candidates))
        return (queries @ self._matrix.T).toarray()
