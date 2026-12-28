"""Transient, regularized reader fit for the established-history experiment.

The reader supplies every training label. Fit title terms and contributors
jointly so correlated evidence from the same series shares credit. Dense
similarity can inform relative ratings only on the small semantic model.
"""
from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from itertools import islice
import math
from typing import Any

import numpy as np

from .lexical import title_terms
from .read_profile import NEGATIVE_RATING_MAX, POSITIVE_RATING_MIN, ReadProfile

MIN_HISTORY = 25
MAX_HISTORY = 128
_SHRINK = 2.0


def _words(text: str) -> dict[str, float]:
    terms = [word for word in title_terms(text) if len(word) <= 24]
    weight = 1 / math.sqrt(len(terms)) if terms else 0.0
    return dict.fromkeys(terms, weight)


def _query(candidate: Mapping[str, Any]) -> dict[str, float]:
    title = _words(str(candidate.get("title") or "")[:256])
    description = str(candidate.get("description") or "")[:600]
    if len(description.strip()) < 150:
        return title
    for key, value in _words(description).items():
        title[key] = title.get(key, 0.0) + 2 * value
    norm = math.sqrt(sum(value * value for value in title.values()))
    return {key: value / norm for key, value in title.items()} if norm else {}


def _authors(keys: Collection[str]) -> dict[str, float]:
    return dict.fromkeys(sorted(keys), 1 / math.sqrt(len(keys))) if keys else {}


def _index(rows: list[dict[str, float]]) -> tuple[dict[str, np.ndarray], np.ndarray]:
    vocab = dict.fromkeys(key for row in rows for key in row)
    matrix = np.zeros((len(vocab), len(rows)))
    postings = dict(zip(vocab, matrix, strict=True))
    for column, row in enumerate(rows):
        for key, weight in row.items():
            postings[key][column] = weight
    return postings, matrix.T @ matrix


class ReaderResponse:
    """Two bounded rating signals on at most 128 distinct earlier works."""

    def __init__(self, selected: list[tuple[int, str]], profile: ReadProfile, *, semantic: bool):
        self.ids = [i for i, _ in selected]
        ratings = profile.rating_values[self.ids]
        high = (ratings >= POSITIVE_RATING_MIN).astype(float)
        low = (ratings <= NEGATIVE_RATING_MAX).astype(float)
        direction = high - low
        relative = 0.5 * high + 0.3 * ratings - 0.2 * low
        relative -= relative.mean()
        self.words, text = _index([_words(title) for _, title in selected])
        self.contributors, authors = _index([_authors(profile.contributor_keys[i]) for i in self.ids])
        kernel = authors + text + _SHRINK * np.eye(len(selected))
        self.semantic = semantic
        if semantic:
            vectors = profile.all_matrix[self.ids].astype(float)
            self.direction = np.linalg.solve(kernel, direction)
            # An odd power preserves direction and reduces weak similarities.
            self.relative = np.linalg.solve(kernel + (vectors @ vectors.T) ** 5, relative)
        else:
            targets = np.column_stack((direction, relative))
            self.direction, self.relative = np.linalg.solve(kernel, targets).T

    @classmethod
    def fit(
        cls, profile: ReadProfile, excluded: Sequence[int], *, semantic: bool,
    ) -> ReaderResponse | None:
        skip = frozenset(excluded)
        rows = (row for row in profile.recent_titles if row[0] not in skip)
        selected = list(islice(rows, MAX_HISTORY))
        if len(selected) < MIN_HISTORY:
            return None
        return cls(selected, profile, semantic=semantic)

    def points(
        self, candidate: Mapping[str, Any], author_keys: Collection[str], similarities: np.ndarray,
    ) -> float:
        similarity = np.zeros_like(self.direction)
        for word, weight in _query(candidate).items():
            if (posting := self.words.get(word)) is not None:
                similarity += weight * posting
        similarity *= max(0.0, min(1.0, (float(similarity.max()) - 0.05) / 0.18))
        for key, weight in _authors(author_keys).items():
            if (posting := self.contributors.get(key)) is not None:
                similarity += weight * posting
        direction = float(similarity @ self.direction)
        if self.semantic:
            similarity += similarities[self.ids].astype(float) ** 5
        relative = float(similarity @ self.relative)
        return 4 * math.tanh(3 * (0.5 * direction + 2 * relative))
