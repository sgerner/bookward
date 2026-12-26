"""Bounded calibration for well-supported, exact community work matches.

Two independently fitted predictions distinguish choosing a book from liking
it. The published archive contains only item factors and aggregate weights.
The projection of a reader's own history lives for one scoring pass.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha256
import io
import logging
from pathlib import Path
from typing import Any

import numpy as np

from .book_reference import REFERENCE_SHA256, ReaderProjection
from .config import settings
from .identity import book_identity

LOGGER = logging.getLogger(__name__)
MODEL_SHA256 = "3852e801c08132210b0e75e94ec6470b7052215771380b4f72b903f9b374ea5a"
_MODEL_PATH = Path(__file__).with_name("reference") / "choice-v1.npz"


@dataclass(frozen=True, slots=True, eq=False)
class ReaderModel:
    factors: np.ndarray
    response: np.ndarray
    choice_weights: np.ndarray
    enjoyment_weights: np.ndarray
    avoidance_weights: np.ndarray

    @classmethod
    def load(cls, path: Path) -> ReaderModel:
        wire = path.read_bytes()
        if sha256(wire).hexdigest() != MODEL_SHA256:
            raise ValueError("Reader model checksum mismatch")
        with np.load(io.BytesIO(wire), allow_pickle=False) as data:
            if data["reference"].tobytes().decode("ascii") != REFERENCE_SHA256:
                raise ValueError("Mismatched book reference")
            model = cls(
                data["factors"].astype(np.float64) / 127,
                data["response"].astype(np.float64) / 1000,
                data["choice"], data["enjoyment"], data["avoidance"],
            )
        for a in (model.factors, model.response, model.choice_weights, model.enjoyment_weights, model.avoidance_weights):
            a.setflags(write=False)
        return model


@lru_cache(maxsize=1)
def load_reader_model() -> ReaderModel | None:
    try:
        return ReaderModel.load(_MODEL_PATH)
    except (OSError, ValueError):
        LOGGER.warning("Bundled reader model unavailable. Keeping the original community estimate.")
        return None


def configured_reader_model() -> ReaderModel | None:
    return load_reader_model() if settings.community_ratings_enabled else None


@dataclass(frozen=True, slots=True, eq=False)
class CalibratedReader:
    projection: ReaderProjection
    model: ReaderModel
    indices: np.ndarray
    centered: np.ndarray
    direction: np.ndarray
    strength: float
    mean: float

    @classmethod
    def fit(cls, reader: ReaderProjection, model: ReaderModel) -> CalibratedReader | None:
        size = len(reader.reference.books)
        if (
            len(model.factors) != size or not reader.history_size or reader.work_count < 5
            or reader.affinity is None or reader.audience is None
        ):
            return None
        coverage = reader.work_count / reader.history_size
        if coverage <= 0.3:
            return None
        exact = reader.indices < size
        indices, ratings = reader.indices[exact], reader.ratings[exact]
        if np.count_nonzero(ratings >= 3.5) < 3:
            return None
        # Never infer that a book was enjoyed merely because it was read.
        # The choice representation describes affinity for previous favorites.
        x = model.factors[indices]
        targets = np.where(ratings >= 3.5, 1.0, np.where(ratings >= 3.0, 0.35, 0.0))
        b = np.linalg.solve(x.T @ x + 3 * np.eye(x.shape[1]), x.T @ targets)
        residuals = ratings - reader.reference.offsets[indices]
        strength = min(1.0, (coverage - 0.3) / 0.6) * min(1.0, len(indices) / 12)
        return cls(reader, model, indices, residuals - residuals.mean(), b, strength, float(ratings.mean()))

    def features(self, targets: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Return the same pair of feature matrices used for fitting, in target order."""
        p, b = self.projection, self.model
        ref = p.reference
        assert p.affinity is not None and p.audience is not None
        if np.any(targets < 0) or np.any(targets >= len(ref.books)):
            raise ValueError("Calibration requires an exact work match")

        def dot(left, right):
            # Keep reductions independent of batch composition and BLAS threading.
            return np.einsum("ij,j->i", left, right, optimize=False)

        def overlap(matrix):
            sim = np.einsum("ik,jk->ij", matrix[targets], matrix[self.indices], optimize=False)
            nearest = np.partition(sim, -2, axis=1)[:, -2:]
            return nearest[:, 1], nearest[:, 0], sim.mean(axis=1)

        close, second, broad = overlap(ref.choice)
        near, next_near, _ = overlap(b.factors)
        choice, residual = ref.choice[targets], ref.residual[targets]
        affinity = dot(choice, p.affinity.direction)
        links = p.affinity.links[targets]
        selection = np.column_stack((
            dot(b.factors[targets], self.direction), near, next_near,
            broad, close, second, affinity, links,
        ))
        high, low, slope, spread = b.response[targets].T
        # A demanding reader and a generous reader can respond differently to
        # the same polarizing book. Center dispersion on the training catalog.
        style = min(1.2, max(-1.2, self.mean - 3.8))
        # The training window has at most 25 matched works. Past that
        # support, use an average at training scale so a long history
        # cannot inflate a signed dot product simply by being longer.
        support = min(1.0, 25 / len(self.indices))
        response = np.column_stack((
            dot(choice, p.choice), dot(residual, p.residual), ref.offsets[targets],
            dot(ref.audience[targets], p.audience),
            support * dot(choice, ref.choice[self.indices].T @ self.centered),
            support * dot(residual, ref.residual[self.indices].T @ (
                p.ratings[p.indices < len(ref.books)] - self.mean
            )),
            links, affinity, high, low, slope * style, spread, spread * style,
        ))
        return selection, response

    def estimates(self, targets: np.ndarray) -> np.ndarray:
        selection, response = self.features(targets)
        exposure = np.einsum("ij,j->i", selection, self.model.choice_weights)
        likely_high = np.einsum("ij,j->i", response, self.model.enjoyment_weights)
        avoid_low = np.einsum("ij,j->i", response, self.model.avoidance_weights)
        # Pairwise utilities are centered, not probabilities or predicted stars.
        return 15 * (0.7 * likely_high + 0.3 * avoid_low + 0.2 * (exposure - 0.75))

    def batch(self, candidates: Sequence[Mapping[str, Any]]) -> dict[int, float]:
        works = self.projection.reference.works
        targets = []
        for row in candidates:
            index = works.get(book_identity(row.get("title"), row.get("author")))
            if index is not None:
                targets.append(index)
        if not targets:
            return {}
        values = self.estimates(np.asarray(targets))
        return dict(zip(targets, values.tolist(), strict=True))

    def combine(self, previous: float, estimate: float) -> float:
        delta = min(8.0, max(-8.0, 0.75 * (estimate - previous)))
        if delta > 0:
            # Match the backlist safeguard used by ReaderProjection.signal.
            coverage = self.projection.work_count / self.projection.history_size
            delta *= 0.25 + 0.75 * coverage ** 0.5
        # Retain separation between highly supported works even if their
        # first-stage estimates both reached +22. Only the bounded delta
        # can go beyond that score, and cautions keep their v5 floor.
        return round(max(-22, min(30, previous + self.strength * delta)), 4)
