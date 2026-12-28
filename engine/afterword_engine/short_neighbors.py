"""Candidate-independent history inputs for two to six rated books."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import math
from typing import Any

from .book_reference import BookReference
from .identity import book_identity
from .open_catalog import OpenCatalog
from .read_profile import ReadProfile
from .similar_books import Feature, _features, _text_features, catalog_features


@dataclass(frozen=True)
class _Seed:
    features: dict[Feature, float]
    reference_index: int | None
    weight: float


def _seed(profile: ReadProfile, i: int, reference: BookReference, catalog: OpenCatalog) -> _Seed:
    identity = profile.history_identities[i]
    keys = profile.history_row_keys[i][0] if profile.history_row_keys else ()
    work = catalog.find(identity, keys)
    terms = dict(_text_features(profile.history_titles[i], "", "", None, ()))
    terms.update(catalog_features((), profile.contributor_keys[i], catalog, work))
    weight = min(1.0, max(-0.5, (float(profile.rating_values[i]) - 2.5) / 2))
    return _Seed(terms, reference.match(identity), weight)


@dataclass(frozen=True)
class ShortNeighbors:
    reference: BookReference
    catalog: OpenCatalog
    seeds: tuple[_Seed, ...]

    @classmethod
    def fit(cls, profile: ReadProfile, reference: BookReference, catalog: OpenCatalog) -> ShortNeighbors:
        return cls(reference, catalog, tuple(
            _seed(profile, i, reference, catalog) for i in range(profile.size)
        ))

    def _affinity(self, index: int | None, prior: int | None) -> float:
        if index is None or prior is None:
            return 0.0
        size = len(self.reference.books)
        # Direct co-reading links between two matched works already contribute
        # to the main rating projection. Only use a weaker author fallback.
        if index < size and prior < size:
            return 0.0
        affinity = float(self.reference.choice[index] @ self.reference.choice[prior])
        return max(0.0, affinity) * (0.5 if index < size else 0.25) * (0.5 if prior >= size else 1.0)

    def signal(self, candidate: Mapping[str, Any], excluded: Sequence[int]) -> dict[str, float]:
        # Unlike Find similar, the score must agree for a single candidate
        # and a catalog batch. There are no frequency weights from the pool.
        terms = dict(_features(candidate, self.catalog))
        index = self.reference.match(book_identity(candidate.get("title"), candidate.get("author")))
        direct, links = 0.0, 0.0
        for i, seed in enumerate(self.seeds):
            if i in excluded:
                continue
            overlap = math.fsum(v * terms.get(k, 0.0) for k, v in seed.features.items())
            direct += seed.weight * overlap
            links += seed.weight * self._affinity(index, seed.reference_index)
        scale = 50.0 / math.sqrt(len(self.seeds) - len(excluded))
        points = max(-12.0, min(12.0, scale * (direct + 2 * links)))
        return {"points": round(points, 6), "direct": scale * direct, "links": scale * links * 2}
