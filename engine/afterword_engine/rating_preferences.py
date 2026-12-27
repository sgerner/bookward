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
from .lexical import title_terms
from .open_catalog import topic_key
from .subjects import preference_subjects, resolve_subject_label


# Pseudo-observations at this reader's average. A catalog label is weaker
# evidence than an exact author or a series shared with that author.
_AUTHOR_PRIOR = 2
_SUBJECT_PRIOR = 8
_AUTHOR_POINTS = 18
_SERIES_POINTS = 18
_SUBJECT_POINTS = 20
_MAX_POINTS = 18


def _interest(rating: float) -> int:
    return 1 if rating >= 3.5 else -1 if rating <= 2.5 else 0


def _series(book: Mapping[str, Any]) -> tuple[str, int]:
    series = derive_series_metadata(book.get("title"), book.get("genres"))
    volume = series.series_volume or ""
    # Fractional volumes and generic "Book 2" labels cannot establish a
    # whole-number sequence with a named series.
    number = int(volume) if volume.isdecimal() and len(volume) <= 3 else 0
    return canonical_series_key(series.series_name), number


@dataclass(frozen=True, slots=True)
class RatingPreferences:
    """Features aligned with the deduplicated, rated rows of a ReadProfile."""

    series: tuple[tuple[str, int], ...]
    subjects: tuple[tuple[str, ...], ...]
    totals: Mapping[str, tuple[int, float, int]]
    titles: tuple[tuple[str, ...], ...]
    title_support: Mapping[str, int]
    title_rows: Mapping[str, tuple[int, ...]]

    @classmethod
    def from_reads(
        cls, reads: Iterable[Mapping[str, Any]], ratings: np.ndarray, *, title_interests: bool = False,
    ) -> RatingPreferences:
        series, subjects, titles = [], [], []
        in_worker = threading.current_thread() is not threading.main_thread()
        for i, read in enumerate(reads):
            if in_worker and i and i % 64 == 0:
                time.sleep(0.0002)
            series.append(_series(read))
            subjects.append(tuple(preference_subjects(read.get("catalog_subjects") or read.get("genres"))))
            titles.append(title_terms(read.get("title")) if title_interests else ())
        return cls._build(tuple(series), tuple(subjects), tuple(titles), ratings)

    @classmethod
    def _build(
        cls,
        series: tuple[tuple[str, int], ...],
        subjects: tuple[tuple[str, ...], ...],
        titles: tuple[tuple[str, ...], ...],
        ratings: np.ndarray,
    ) -> RatingPreferences:
        totals: dict[str, tuple[int, float, int]] = {}
        title_support: dict[str, int] = {}
        title_rows: dict[str, list[int]] = {}
        for i, (keys, terms, rating) in enumerate(zip(subjects, titles, ratings, strict=True)):
            sign = _interest(rating)
            for key in keys:
                count, total, support = totals.get(key, (0, 0.0, 0))
                totals[key] = count + 1, total + float(rating), support + sign
            for term in terms:
                title_support[term] = title_support.get(term, 0) + sign
                title_rows.setdefault(term, []).append(i)
        return cls(
            series, subjects, MappingProxyType(totals), titles, MappingProxyType(title_support),
            MappingProxyType({term: tuple(indices) for term, indices in title_rows.items()}),
        )

    def _joint_support(
        self, title: object, subjects: Iterable[str], excluded: Sequence[int], ratings: np.ndarray,
    ) -> float:
        topics = {topic for label in subjects if (topic := topic_key(label))}
        if not topics:
            return 0.0
        overlaps: dict[int, int] = {}
        for word in title_terms(title):
            for i in self.title_rows.get(word, ()):
                if i not in excluded:
                    overlaps[i] = min(2, 1 + overlaps.get(i, 0))
        total = signed = 0
        for i, weight in overlaps.items():
            if any(topic_key(label) in topics for label in self.subjects[i]):
                total += weight
                signed += weight * _interest(float(ratings[i]))
        return signed / (0.2 + total)

    def semantic_confirmation(
        self, title: object, ratings: np.ndarray, author_indices: Sequence[int],
        excluded: Sequence[int], *, stronger_dislike: bool,
    ) -> float:
        """Use the best liked and disliked title matches, independent of synopsis length."""
        signs = {_interest(float(ratings[i])) for i in author_indices if i not in excluded}
        author = int(1 in signs) - int(-1 in signs)
        terms = title_terms(title)
        shared: dict[int, int] = {}
        for term in terms:
            for i in self.title_rows.get(term, ()):
                if i not in excluded:
                    shared[i] = shared.get(i, 0) + 1
        liked = disliked = 0.0
        for i, count in shared.items():
            overlap = count / math.sqrt(len(terms) * len(self.titles[i]))
            sign = _interest(float(ratings[i]))
            if sign > 0:
                liked = max(liked, overlap)
            elif sign < 0:
                disliked = max(disliked, overlap)
        title_match = liked - disliked
        if stronger_dislike:
            author = min(0, author)
            title_match = min(0.0, title_match)
        return author + 3 * title_match

    def subset(self, indices: list[int], ratings: np.ndarray) -> RatingPreferences:
        return self._build(
            tuple(self.series[i] for i in indices),
            tuple(self.subjects[i] for i in indices),
            tuple(self.titles[i] for i in indices),
            ratings,
        )

    def adjustment(
        self,
        candidate: Mapping[str, Any],
        ratings: np.ndarray,
        mean: float,
        author_indices: Sequence[int],
        excluded: Sequence[int],
        *,
        use_interests: bool = False,
        semantic: bool = False,
        stronger_dislike: bool = False,
        exclude_store_labels: bool = False,
        repeat_author_scale: float = 0.0,
        calibrated: bool = False,
    ) -> tuple[float, str]:
        """Pool signed deviations, removing the target from every sufficient statistic."""
        size = len(ratings) - len(excluded)
        if not size or (size < 2 and not use_interests and not author_indices):
            return 0.0, ""
        # A history can be all likes or all dislikes. Use the direction of
        # those ratings where work-specific co-reading evidence is missing.
        # Broad topics become ubiquitous in large libraries. Direct evidence
        # about a particular author still matters as a reader adds books.
        topic_weight = math.sqrt(16 / (16 + size)) if use_interests else 0.0
        # Dense models already pick up same-author resemblance. Add only
        # half the usual author bonus, and avoid promoting a weak match
        # when a disliked book is closer than every liked one.
        caution = semantic and stronger_dislike
        author = sum(float(ratings[i]) - mean for i in author_indices)
        author_points = _AUTHOR_POINTS * author / (len(author_indices) + _AUTHOR_PRIOR)
        if use_interests and author_indices:
            signs = {_interest(ratings[i]) for i in author_indices}
            if 1 in signs and -1 not in signs and not caution:
                author_points += 3 if semantic else 6
                # A repeated choice can matter even when the reader gives
                # nearly every book the same rating. Require consistent likes
                # at least as strong on average as this reader's usual rating.
                if repeat_author_scale and len(author_indices) >= 2 and signs == {1} and author >= -1e-9:
                    repeats = min(3.0, math.log2(1 + len(author_indices)))
                    author_points += (1 if semantic else 2) * repeat_author_scale * repeats
            elif signs == {-1}:
                author_points -= 4
        series_points = 0.0
        continuation = False
        if author_indices:
            name, volume = _series(candidate)
            same_series = [i for i in author_indices if name and self.series[i][0] == name]
            series_points = _SERIES_POINTS * sum(
                float(ratings[i]) - mean for i in same_series
            ) / (len(same_series) + _AUTHOR_PRIOR)
            # Give an adjacent sequel some priority over a later installment.
            # Missing history does not establish that a reader skipped a book.
            if volume > 1 and same_series:
                continuation = (
                    max(self.series[i][1] for i in same_series) == volume - 1
                    and all(ratings[i] >= 3.5 for i in same_series if self.series[i][1] == volume - 1)
                )
                if continuation:
                    series_points += 4

        topics: list[tuple[float, str]] = []
        interests: list[tuple[int, str]] = []
        keys: dict[str, str] = {}
        topic_count = 0
        if self.totals:
            labels = candidate.get("genres") or candidate.get("catalog_subjects")
            keys = preference_subjects(labels)
            if exclude_store_labels:
                for store in ("kindle store", "kindle ebooks", "kindle unlimited"):
                    keys.pop(store, None)
            topic_count = len(keys)
            for key, label in keys.items():
                count, total, support = self.totals.get(key, (0, 0.0, 0))
                for i in excluded:
                    if key in self.subjects[i]:
                        count -= 1
                        total -= float(ratings[i])
                        support -= _interest(ratings[i])
                if topic_weight and support:
                    interests.append((support, label))
                if count >= 2:
                    delta = (total - mean * count) / (count + _SUBJECT_PRIOR)
                    topics.append((delta, label))
        relative_points = (
            _SUBJECT_POINTS * sum(delta for delta, _ in topics) / math.sqrt(len(topics))
            if topics else 0.0
        )
        interest_points = 0.0
        if interests:
            net = sum(support for support, _ in interests) / math.sqrt(topic_count)
            interest_points = topic_weight * max(-6, min(6, 2.5 * math.asinh(net)))
            if caution:
                interest_points = min(0.0, interest_points)
        joint_reason = False
        if calibrated and use_interests and size > 10:
            # As the library grows, broad positive support for a topic
            # saturates. Use a more specific overlap on one prior book,
            # and put more weight on the author's reader-relative ratings.
            # Fade the contrast for very long histories where chance title
            # overlaps become common.
            trust = min(1.0, (size - 10) / 30) * math.sqrt(min(1.0, 50 / size))
            author_change = 12 * author / (len(author_indices) + _AUTHOR_PRIOR)
            author_points += trust * (min(0.0, author_change) if caution else author_change)
            joint = 4 * self._joint_support(candidate.get("title"), keys, excluded, ratings)
            if caution:
                joint = min(0.0, joint)
            elif joint > 0 and author_indices:
                joint *= 0.4
            # Retain the stronger warning if either signal is negative.
            target = min(interest_points, joint) if interest_points < 0 else joint
            joint_reason = bool(
                joint and joint == target and abs(trust * target) >= abs((1 - trust) * interest_points)
            )
            interest_points += trust * (target - interest_points)
        subject_points = relative_points + interest_points
        # Title-only imports can lack every subject. A shared title word
        # still matters when a long candidate synopsis dilutes its cosine.
        # Let this weak cue decay faster than an actual shared subject.
        title_points = 0.0
        if topic_weight and self.title_support and (terms := title_terms(candidate.get("title"))):
            overlap = 0.0
            for term in terms:
                support = self.title_support.get(term, 0)
                for i in excluded:
                    if term in self.titles[i]:
                        support -= _interest(ratings[i])
                overlap += math.asinh(support)
            title_points = topic_weight ** 2 * max(-6, min(6, 4 * overlap / math.sqrt(len(terms))))
            if caution:
                title_points = min(0.0, title_points)
        points = author_points + series_points + subject_points + title_points
        points = min(_MAX_POINTS, max(-_MAX_POINTS, points))
        if abs(points) < 0.05:
            return 0.0, ""

        # Use only the strongest agreeing reason. Author evidence also has
        # its own existing explanation in the neighborhood ranker.
        if continuation and points > 0 and series_points > 0:
            reason = "You liked the previous numbered volume in this series"
        elif abs(subject_points) > max(abs(series_points), abs(author_points)) and subject_points * points > 0:
            if abs(interest_points) > abs(relative_points) and joint_reason:
                reason = (
                    "Shares a topic and a title word with a book you rated highly"
                    if points > 0 else "Reduced: shares a topic and a title word with a book you rated poorly"
                )
            elif abs(interest_points) > abs(relative_points):
                _, label = max(
                    (item for item in interests if item[0] * points > 0),
                    key=lambda item: abs(item[0]),
                )
                subject = resolve_subject_label(label)
                reason = (
                    f'You liked a book tagged “{subject}”'
                    if points > 0 else f'Reduced: you rated a book tagged “{subject}” poorly'
                )
            else:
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
