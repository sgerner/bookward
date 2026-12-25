"""A fixed, public book reference. All adaptation to a reader stays in memory."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from functools import lru_cache
import hashlib
import io
import json
import logging
import math
from pathlib import Path
from types import MappingProxyType
from typing import Any

import numpy as np

from .config import settings
from .identity import book_identity

LOGGER = logging.getLogger(__name__)
REFERENCE_SHA256 = "62754ad8ff578bf94aebe51ed9173ac77e41888523249ffbe2d2aeca55a3155e"
_REFERENCE_PATH = Path(__file__).with_name("reference") / "goodbooks-v1.npz"


def _readonly(values: np.ndarray) -> np.ndarray:
    values.setflags(write=False)
    return values


def _author_key(identity: str) -> str:
    return identity.rpartition("\x1f")[2]


@dataclass(frozen=True, slots=True)
class ReferenceBook:
    title: str
    author: str
    identity: str
    volume: str | None
    subjects: tuple[str, ...]
    isbn13: str


@dataclass(frozen=True, slots=True, eq=False)
class BookReference:
    """The first N rows describe works. Remaining rows are weaker author averages."""

    books: tuple[ReferenceBook, ...]
    works: Mapping[str, int]
    authors: Mapping[str, int]
    counts: np.ndarray
    offsets: np.ndarray
    choice: np.ndarray
    residual: np.ndarray
    audience: np.ndarray
    links: np.ndarray
    strengths: np.ndarray

    def match(self, identity: str) -> int | None:
        index = self.works.get(identity)
        return index if index is not None else self.authors.get(_author_key(identity))

    @classmethod
    def load(cls, path: Path) -> BookReference:
        # Verify before opening the archive. This is a bundled data file with
        # a fixed schema, never a pickle or a model supplied through an API.
        wire = path.read_bytes()
        if hashlib.sha256(wire).hexdigest() != REFERENCE_SHA256:
            raise ValueError("Book reference checksum mismatch")
        with np.load(io.BytesIO(wire), allow_pickle=False) as archive:
            metadata = json.loads(archive["metadata"].tobytes())
            books = tuple(
                ReferenceBook(title, author, identity, volume, tuple(tags), isbn)
                for title, author, identity, volume, tags, isbn in metadata["books"]
            )
            counts = archive["counts"]
            offsets = archive["offsets"].astype(np.float64) / 1000
            choice = archive["choice"].astype(np.float64) / 127
            residual = archive["residual"].astype(np.float64) / 127
            audience = archive["audience"].astype(np.float64) / 100
            links = archive["links"]
            strengths = (archive["strengths"].astype(np.float64) / 255) ** 2

        works = {book.identity: i for i, book in enumerate(books)}
        groups: dict[str, list[int]] = defaultdict(list)
        for identity, i in works.items():
            author = _author_key(identity)
            parts = author.split()
            if len(parts) >= 2 and len(parts[0]) >= 2 and len(parts[-1]) >= 3 and author != "unknown author":
                groups[author].append(i)
        authors = {author: len(books) + i for i, author in enumerate(groups)}
        # One centroid per multi-token author name. Do not renormalize it:
        # disagreement between their works should weaken transfer.
        members = np.array([i for group in groups.values() for i in group])
        sizes = np.array([len(group) for group in groups.values()])
        starts = np.cumsum(sizes) - sizes

        def with_authors(values: np.ndarray) -> np.ndarray:
            sums = np.add.reduceat(values[members], starts, axis=0)
            means = sums / (sizes[:, None] if values.ndim == 2 else sizes)
            return _readonly(np.concatenate((values, means)))

        return cls(
            books, MappingProxyType(works), MappingProxyType(authors),
            _readonly(counts), with_authors(offsets), with_authors(choice), with_authors(residual),
            _readonly(audience), _readonly(links), _readonly(strengths),
        )


@lru_cache(maxsize=1)
def load_book_reference() -> BookReference | None:
    try:
        return BookReference.load(_REFERENCE_PATH)
    except (OSError, ValueError):
        LOGGER.warning("Bundled book reference unavailable. Using local rating evidence only.")
        return None


def configured_book_reference() -> BookReference | None:
    return load_book_reference() if settings.community_ratings_enabled else None


def _fit(vectors: np.ndarray, target: np.ndarray) -> np.ndarray:
    """Ridge regression without penalizing the intercept, in the smaller dimension."""
    x = vectors - vectors.mean(axis=0)
    y = target - target.mean()
    if len(y) < x.shape[1]:
        return x.T @ np.linalg.solve(x @ x.T + 4 * np.eye(len(y)), y)
    return np.linalg.solve(x.T @ x + 4 * np.eye(x.shape[1]), x.T @ y)


@dataclass(frozen=True, slots=True, eq=False)
class ReadingAffinity:
    """Co-reading predicts interest in a book separately from its likely rating."""

    direction: np.ndarray
    links: np.ndarray

    @classmethod
    def fit(
        cls, reference: BookReference, indices: np.ndarray, ratings: np.ndarray,
    ) -> ReadingAffinity | None:
        if not np.any(ratings >= 3.5):
            return None
        # Co-reading is evidence of exposure, not approval. A disliked
        # work should count against similar suggestions, even for a strict reader.
        weights = np.where(
            ratings >= 3.5,
            1 + 0.35 * (ratings - ratings.mean()),
            np.where(ratings <= 2.5, -0.3, 0),
        )
        x = reference.choice[indices]
        direction = np.linalg.solve(x.T @ x + 3 * np.eye(x.shape[1]), x.T @ weights)
        direction *= np.sqrt((len(ratings) + 15) / (len(ratings) + 5))
        # Only exact works supply a direct link. Repeated links saturate.
        size = len(reference.books)
        exact = indices < size
        seeds = indices[exact]
        support = reference.strengths[seeds] * weights[exact, None]
        linked = np.bincount(
            reference.links[seeds].ravel(), weights=support.ravel(), minlength=size,
        )
        return cls(direction, 0.3 * np.arcsinh(5 * linked))

    def score(self, reference: BookReference, index: int | slice) -> Any:
        return reference.choice[index] @ self.direction + self.links[index]


@dataclass(frozen=True, slots=True, eq=False)
class ReaderProjection:
    """Predict deviations from public offsets using only this reader's prior ratings."""

    reference: BookReference
    positions: np.ndarray
    indices: np.ndarray
    ratings: np.ndarray
    choice: np.ndarray
    residual: np.ndarray
    affinity: ReadingAffinity | None
    history_size: int
    work_count: int
    audience: np.ndarray | None

    @classmethod
    def from_history(
        cls, reference: BookReference, identities: Sequence[str], ratings: np.ndarray
    ) -> ReaderProjection:
        matches = np.fromiter(
            (idx if (idx := reference.match(key)) is not None else -1 for key in identities),
            dtype=np.int64, count=len(identities),
        )
        positions = np.flatnonzero(matches >= 0)
        return cls._build(reference, positions, matches[positions], ratings[positions], len(identities))

    @classmethod
    def _build(
        cls, reference: BookReference, positions: np.ndarray, indices: np.ndarray, ratings: np.ndarray,
        history_size: int,
    ) -> ReaderProjection:
        if len(indices) >= 2:
            errors = ratings - reference.offsets[indices]
            choice = _fit(reference.choice[indices], errors)
            residual = _fit(reference.residual[indices], errors)
        else:
            choice = np.zeros(reference.choice.shape[1])
            residual = np.zeros(reference.residual.shape[1])
        affinity = ReadingAffinity.fit(reference, indices, ratings)
        exact = indices < len(reference.books)
        work_count = int(np.count_nonzero(exact))
        audience = None
        if np.any(ratings[exact] >= 3.5):
            # Mirror the leave-one-out training representation. A work's
            # presence describes exposure. Its rating enters the separate
            # affinity and residual estimates above.
            books = reference.choice[indices[exact]].sum(axis=0)
            length = np.linalg.norm(books)
            if length > 0:
                audience = np.append(books / length, 1.0)
                audience *= 25 * math.sqrt(work_count / (work_count + 4))
        return cls(
            reference, positions, indices, ratings, choice, residual, affinity,
            history_size, work_count, audience,
        )

    def _without(self, excluded: Sequence[int]) -> ReaderProjection:
        if not excluded:
            return self
        keep = self.positions != excluded[0]
        for i in excluded[1:]:
            keep &= self.positions != i
        remaining = self.history_size - len(excluded)
        if keep.all():
            return replace(self, history_size=remaining)
        return self._build(
            self.reference, self.positions[keep], self.indices[keep], self.ratings[keep], remaining,
        )

    def estimate(self, index: int | slice) -> Any:
        ref = self.reference
        return (
            ref.offsets[index]
            + 0.5 * (ref.choice[index] @ self.choice)
            + 0.5 * (ref.residual[index] @ self.residual)
        )

    def signal(
        self, candidate: Mapping[str, Any], excluded: Sequence[int]
    ) -> dict[str, Any] | None:
        key = book_identity(candidate.get("title"), candidate.get("author"))
        index = self.reference.match(key)
        if index is None:
            return None
        reader = self._without(excluded)
        value = float(reader.estimate(index))
        exact = index < len(self.reference.books)
        strength, cap = (45, 18) if exact else (20, 6)
        points = max(-cap, min(cap, value * strength))
        if exact and reader.affinity is not None:
            # Do not transfer a specific work's co-readership to an unknown
            # book by the same author. Do not use popularity in Discover.
            interest = float(reader.affinity.score(self.reference, index))
            points += max(-8, min(12, 12 * interest))
            if reader.audience is not None:
                adjustment = float(self.reference.audience[index] @ reader.audience)
                points += max(-8, min(8, adjustment))
            points = max(-22, min(22, points))
        # A reader whose library scarcely overlaps the reference should
        # still see their own favorites ahead of widely liked backlist books.
        # Use only exact work matches for coverage. Retain cautions in full.
        if points > 0 and reader.history_size:
            points *= 0.25 + 0.75 * math.sqrt(reader.work_count / reader.history_size)
        return {
            "match": "work" if exact else "author",
            "points": round(points, 4),
        }
