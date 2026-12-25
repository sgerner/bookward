"""Reader-relative evidence from rated works, independent of the embedding provider."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
import math
import threading
import time
from types import MappingProxyType
from typing import Any

import numpy as np

from .identity import canonical_series_key, derive_series_metadata
from .subjects import preference_subjects, resolve_subject_label


# Pseudo-observations at this reader's average. A catalog label is weaker
# evidence than an exact author or a series shared with that author.
_AUTHOR_PRIOR = 2
_SUBJECT_PRIOR = 8
_AUTHOR_POINTS = 18
_SERIES_POINTS = 18
_SUBJECT_POINTS = 20
_MAX_POINTS = 18


def _series_key(book: Mapping[str, Any]) -> str:
    series = derive_series_metadata(book.get("title"), book.get("genres"))
    return canonical_series_key(series.series_name)


@dataclass(frozen=True, slots=True)
class RatingPreferences:
    """Features aligned with the deduplicated, rated rows of a ReadProfile."""

    series: tuple[str, ...]
    subjects: tuple[tuple[str, ...], ...]
    totals: Mapping[str, tuple[int, float]]

    @classmethod
    def from_reads(cls, reads: Iterable[Mapping[str, Any]], ratings: np.ndarray) -> RatingPreferences:
        series, subjects = [], []
        in_worker = threading.current_thread() is not threading.main_thread()
        for i, read in enumerate(reads):
            if in_worker and i and i % 64 == 0:
                time.sleep(0.0002)
            series.append(_series_key(read))
            subjects.append(tuple(preference_subjects(read.get("catalog_subjects") or read.get("genres"))))
        return cls._build(tuple(series), tuple(subjects), ratings)

    @classmethod
    def _build(
        cls,
        series: tuple[str, ...],
        subjects: tuple[tuple[str, ...], ...],
        ratings: np.ndarray,
    ) -> RatingPreferences:
        totals: dict[str, tuple[int, float]] = {}
        for keys, rating in zip(subjects, ratings, strict=True):
            for key in keys:
                count, total = totals.get(key, (0, 0.0))
                totals[key] = count + 1, total + float(rating)
        return cls(series, subjects, MappingProxyType(totals))

    def subset(self, indices: list[int], ratings: np.ndarray) -> RatingPreferences:
        return self._build(
            tuple(self.series[i] for i in indices),
            tuple(self.subjects[i] for i in indices),
            ratings,
        )

    def adjustment(
        self,
        candidate: Mapping[str, Any],
        ratings: np.ndarray,
        mean: float,
        author_indices: Sequence[int],
        excluded: Sequence[int],
    ) -> tuple[float, str]:
        """Pool signed deviations, removing the target from every sufficient statistic."""
        if len(ratings) - len(excluded) < 2:
            return 0.0, ""
        author = sum(float(ratings[i]) - mean for i in author_indices)
        author_points = _AUTHOR_POINTS * author / (len(author_indices) + _AUTHOR_PRIOR)
        series_points = 0.0
        if author_indices and (series := _series_key(candidate)):
            same_series = [i for i in author_indices if self.series[i] == series]
            series_points = _SERIES_POINTS * sum(
                float(ratings[i]) - mean for i in same_series
            ) / (len(same_series) + _AUTHOR_PRIOR)

        topics: list[tuple[float, str]] = []
        if self.totals:
            labels = candidate.get("genres") or candidate.get("catalog_subjects")
            for key, label in preference_subjects(labels).items():
                count, total = self.totals.get(key, (0, 0.0))
                for i in excluded:
                    if key in self.subjects[i]:
                        count -= 1
                        total -= float(ratings[i])
                if count >= 2:
                    delta = (total - mean * count) / (count + _SUBJECT_PRIOR)
                    topics.append((delta, label))
        subject_points = (
            _SUBJECT_POINTS * sum(delta for delta, _ in topics) / math.sqrt(len(topics))
            if topics else 0.0
        )
        points = author_points + series_points + subject_points
        points = min(_MAX_POINTS, max(-_MAX_POINTS, points))
        if abs(points) < 0.05:
            return 0.0, ""

        # Use only the strongest agreeing reason. Author evidence also has
        # its own existing explanation in the neighborhood ranker.
        if abs(subject_points) > max(abs(series_points), abs(author_points)) and subject_points * points > 0:
            _, label = max(
                (item for item in topics if item[0] * points > 0),
                key=lambda item: abs(item[0]),
            )
            subject = resolve_subject_label(label)
            reason = (
                f'Your ratings for “{subject}” are above your average'
                if points > 0 else f'Reduced: your ratings for “{subject}” are below your average'
            )
        elif abs(series_points) >= abs(author_points) and series_points * points > 0:
            reason = (
                "Your ratings for this series are above your average"
                if points > 0 else "Reduced: your ratings for this series are below your average"
            )
        else:
            reason = ""
        return points, reason
