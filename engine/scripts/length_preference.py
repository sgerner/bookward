"""Candidate length evidence for the offline page-count study."""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
import math


def _log_pages(value: object) -> float | None:
    # Exclude improbable values, booleans and provider placeholders.
    if type(value) is not int or not 12 <= value <= 2048:
        return None
    return math.log2(value / 256)


@dataclass(frozen=True, slots=True)
class LengthPreference:
    """A short reader history, expressed in doublings of page count."""

    examples: tuple[tuple[float, float], ...]
    coverage: float

    @classmethod
    def fit(cls, history: Iterable[tuple[object, float]]) -> LengthPreference | None:
        """Use only distinct usable ratings, after removing the candidate."""
        count = 0
        observations = []
        for pages, rating in history:
            count += 1
            if count > 40:
                return None
            length = _log_pages(pages)
            if length is None:
                continue
            response = 20.0 * (rating >= 4) - 10.0 * (rating <= 2)
            observations.append((length, response))
        if count < 10 or len(observations) < 8 or len(observations) * 2 < count:
            return None
        mean = sum(value for _, value in observations) / len(observations)
        return cls(tuple((length, value - mean) for length, value in observations), len(observations) / count)

    def adjustment(self, pages: object, confidence: float | None) -> float:
        """Combine prior choice of similar lengths with above-average enjoyment."""
        value = _log_pages(pages)
        if value is None or confidence is None or not 0 < confidence <= 1:
            return 0.0
        support = feedback = 0.0
        for length, response in self.examples:
            similarity = math.exp(-0.5 * ((value - length) / 0.65) ** 2)
            support += similarity
            feedback += similarity * response
        # Around 300 pages a match is common even for unrelated books.
        common = math.exp(-0.5 * ((value - 0.25) / 0.8) ** 2)
        size = len(self.examples)
        choice = 5 * (support / size - 0.5) - 2 * (common - 0.5)
        # Sparse reading logs contain weaker evidence about length. Keep
        # the choice and rating parts on the same scale under missingness.
        points = (choice + feedback / (support + 3)) * size / (size + 8) * self.coverage
        return round(confidence * max(-3.0, min(3.0, points)), 4)
