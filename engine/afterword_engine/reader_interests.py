"""Specific, locally supported interests for books outside the collaborative model."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import math
from typing import Any

from .lexical import title_terms
from .open_catalog import CatalogWork, OpenCatalog, catalog_key, topic_key
from .read_profile import ReadProfile
from .subjects import preference_subjects

# Match both directions across catalogs, including for imports whose only
# metadata is a title and author. A shared store or format is not a subject.
_Term = tuple[str, int | str]


@dataclass(frozen=True, slots=True)
class _BookTerms:
    weights: dict[_Term, float]
    enriched: bool
    library: bool
    inferred: bool


def _terms(
    labels: Sequence[str], words: Sequence[str], work: CatalogWork | None, catalog: OpenCatalog | None,
    *, history: bool,
) -> _BookTerms:
    terms: dict[_Term, float] = {}
    topics = dict.fromkeys(catalog_key(name) for label in labels if (name := topic_key(label)))
    extra = [catalog.topic_codes[k] for k in work.labels] if catalog is not None and work else []
    # For richly tagged books retain the original evidence. Limit the
    # influence of additional subjects that appear in a different catalog.
    weights = dict.fromkeys(topics, 1.0)
    for code in extra:
        weights.setdefault(code, 0.3 if topics else 1.0)
    initial = len(weights)
    if work:
        for code in work.library_topics:
            weights.setdefault(code, 0.3 if topics else 1.0)
    inferred = False
    if not weights and work and work.inferred:
        for code, strength in work.inferred:
            # An author and a title word may suggest the same topic. Do not
            # count it twice or let a lone weak cue normalize to full strength.
            weights.setdefault(code, 0.65 * strength)
        inferred = True
    if weights:
        norm = math.sqrt(sum(w * w for w in weights.values()))
        if inferred:
            norm = max(1.2, norm)
        terms.update({("subject", k): w / norm for k, w in weights.items()})
    if words:
        terms.update({("title", w): 1 / math.sqrt(len(words)) for w in words})
    if work and catalog:
        if work.publisher:
            terms["imprint", work.publisher] = 1.0
        if work.length:
            terms["length", work.length] = 1.0
        if history and work.index is not None:
            for neighbor, weight in catalog.neighbors(work.index):
                terms["lists", neighbor] = weight
        elif not history and work.index is not None:
            terms["lists", work.index] = 1.0
    # Additional subjects also change the normalization of native terms.
    return _BookTerms(terms, len(weights) > len(topics), len(weights) > initial, inferred)


@dataclass(slots=True)
class _Support:
    count: int = 0
    enriched: int = 0
    from_library: int = 0
    inferred: int = 0
    direction: float = 0.0
    weighted_stars: float = 0.0
    weight: float = 0.0

    def add(self, weight: float, stars: float, terms: _BookTerms) -> None:
        self.count += 1
        self.enriched += terms.enriched
        self.from_library += terms.library
        self.inferred += terms.inferred
        self.direction += weight * _direction(stars)
        self.weighted_stars += weight * stars
        self.weight += weight


def _direction(stars: float) -> int:
    return 1 if stars >= 3.5 else -1 if stars <= 2.5 else 0


@dataclass(frozen=True, slots=True, eq=False)
class InterestProfile:
    """A sparse index of prior ratings. Inference is linear in the candidate's labels."""

    terms: list[_BookTerms]
    totals: Mapping[_Term, _Support]
    catalog: OpenCatalog | None
    rating_balance: int

    @classmethod
    def fit(cls, profile: ReadProfile, catalog: OpenCatalog | None) -> InterestProfile:
        prefs = profile.preferences
        if prefs is None:
            raise ValueError("Missing rated history")
        terms = []
        totals: dict[_Term, _Support] = {}
        for i, identity in enumerate(profile.history_identities):
            work = None
            if catalog is not None:
                infer = not any(topic_key(label) for label in prefs.subjects[i])
                if profile.history_row_keys:
                    work = catalog.find(identity, profile.history_row_keys[i][0], infer=infer)
                elif profile.history_rows is not None:
                    work = catalog.match(profile.history_rows[i], infer=infer)
            entry = _terms(prefs.subjects[i], prefs.titles[i], work, catalog, history=True)
            terms.append(entry)
            for key, weight in entry.weights.items():
                totals.setdefault(key, _Support()).add(weight, float(profile.rating_values[i]), entry)
        return cls(terms, totals, catalog, sum(_direction(v) for v in profile.rating_values))

    def signal(
        self, candidate: Mapping[str, Any], excluded: Sequence[int], profile: ReadProfile, mean: float,
        *, caution: bool, known_author: bool,
    ) -> dict[str, Any] | None:
        size = len(self.terms) - len(excluded)
        if size < 2:
            return None
        balance = self.rating_balance - sum(_direction(profile.rating_values[i]) for i in excluded)
        # A broad topic favored as often as everything else is weak evidence
        # in a long library. Shrink the reader's baseline toward neutral in
        # a short history, where repeated positives can still be useful.
        baseline = balance / (size + 24)
        labels = preference_subjects(candidate.get("genres") or candidate.get("catalog_subjects"))
        work = None
        if self.catalog is not None:
            work = self.catalog.match(candidate, infer=not any(topic_key(label) for label in labels))
        terms = _terms(
            tuple(labels), title_terms(candidate.get("title")), work, self.catalog, history=False,
        )
        net: dict[str, float] = {}
        used_catalog = False
        used_library = False
        inferred = False
        for key, weight in terms.weights.items():
            total = self.totals.get(key)
            if total is None:
                continue
            field = key[0]
            count = total.count
            from_catalog = total.enriched
            library_count = total.from_library
            inferred_count = total.inferred
            direction = total.direction - baseline * total.weight
            residual = total.weighted_stars - total.weight * mean
            for i in excluded:
                prior_terms = self.terms[i]
                if prior := prior_terms.weights.get(key):
                    count -= 1
                    from_catalog -= prior_terms.enriched
                    library_count -= prior_terms.library
                    inferred_count -= prior_terms.inferred
                    rating = float(profile.rating_values[i])
                    direction -= prior * (_direction(rating) - baseline)
                    residual -= prior * (rating - mean)
            if not count or (field in ("imprint", "length") and count < 3):
                continue
            # Never interpret a popular page count as an intrinsic preference
            # for that length. Require a contrast with the reader's own mean.
            value = residual if field in ("length", "imprint") else direction + 0.75 * residual
            if value and field != "title" and (field != "subject" or terms.enriched or from_catalog > 0):
                used_catalog = True
                if field == "subject" and (terms.library or library_count > 0):
                    used_library = True
                    inferred |= terms.inferred or inferred_count > 0
            net[field] = net.get(field, 0) + weight * value * math.sqrt(6 / (5 + count))
        if not net:
            return None
        decay = 24 / (24 + size)
        scales = {
            "subject": 3 * math.sqrt(decay), "title": 2.5 * decay,
            "lists": 4.0 * math.sqrt(decay), "imprint": 0.6, "length": 0.6,
        }
        parts = {k: scales[k] * math.asinh(v) for k, v in net.items()}
        points = min(0.0 if caution else 6.0, max(-6.0, sum(parts.values())))
        # The author and series adjustments already carry direct evidence.
        # Avoid rewarding the same book again at full strength through its
        # subjects or recurring title words. Keep negative evidence intact.
        if points > 0 and known_author:
            points *= 0.4
        if abs(points) < 0.05:
            return None
        strongest = max(parts, key=lambda key: parts[key] * points)
        return {
            "points": round(points, 4), "reason": strongest,
            "catalog": used_catalog,
            **({"library": True} if used_library else {}),
            **({"inferred": True} if inferred else {}),
        }


def interest_explanation(signal: Mapping[str, Any]) -> str:
    if signal.get("inferred") and signal["reason"] == "subject":
        if signal["points"] > 0:
            return "Possible topic match based on titles or authors of books you rated"
        return "Reduced: titles or authors suggest a topic you may enjoy less"
    source = {
        "subject": "books on similar subjects", "title": "books with similar titles",
        "lists": "books listed alongside this one on Open Library",
        "imprint": "other books from this imprint", "length": "books of a similar length",
    }.get(signal["reason"], "similar books")
    if signal["points"] > 0:
        return f"Your ratings for {source} suggest a closer match"
    return f"Reduced: your ratings for {source} suggest a weaker match"
