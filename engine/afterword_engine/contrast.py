"""Deterministic outside-your-comfort-zone contrast ranking for Discover.

Computes novelty across five existing metadata facets (genres, publication
decade, canonical moods, canonical pace, and canonical languages/countries/
world regions), enforces a fixed quality and non-disliked floor before ranking
by novelty, preserves anti-redundancy diversity in the top slate, and attaches
1-3 plain-language contrast reasons to each candidate's ``explanation`` list.

Zero new dependencies, zero outbound network/LLM calls, deterministic ordering.
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any, TypeVar

import numpy as np

from .database import connect, rows
from .identity import book_row_slate_author_keys_readonly, canonical_series_key
from .mood_pace import normalize_moods, normalize_pace
from .publication_year_metadata import attach_publication_years
from .ranking import is_caveat_explanation, parse_read_explanation
from .world_coverage import (
    country_to_region,
    normalize_country,
    normalize_original_language,
)

# Quality and non-disliked floor thresholds.
CONTRAST_MIN_SCORE = 42.0
CONTRAST_MIN_METADATA_CONFIDENCE = 0.25
CONTRAST_DISLIKED_RATING_MAX = 2.5

# Facet weights for the composite contrast novelty score.
_WEIGHT_GENRE = 0.34
_WEIGHT_WORLD = 0.22
_WEIGHT_ERA = 0.20
_WEIGHT_MOOD = 0.14
_WEIGHT_PACE = 0.10

# Anti-redundancy slate parameters (mirroring discovery-slate diversity caps).
CONTRAST_SLATE_WINDOW_SIZE = 8
CONTRAST_SLATE_MAX_DISPLACEMENT = 8
CONTRAST_SLATE_MAX_SACRIFICE = 0.25
CONTRAST_MAX_BOOKS_PER_AUTHOR = 2
CONTRAST_MAX_BOOKS_PER_SERIES = 1
CONTRAST_MAX_BOOKS_PER_SOURCE = 3
CONTRAST_NEAR_DUPLICATE_COSINE = 0.75

_YEAR_RE = re.compile(r"\b(1[5-9]\d{2}|20\d{2}|2100)\b")
_RARE_FACET_SHARE = 0.15


def _parse_json_or_list(value: Any) -> list[str]:
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return []
        try:
            parsed = json.loads(stripped)
        except json.JSONDecodeError:
            return [part.strip() for part in stripped.split(",") if part.strip()]
        if isinstance(parsed, list):
            return [str(item).strip() for item in parsed if isinstance(item, str) and item.strip()]
        return []
    if isinstance(value, (list, tuple, set, frozenset)):
        return [str(item).strip() for item in value if isinstance(item, str) and item.strip()]
    return []


def _extract_genres(item: Mapping[str, Any]) -> list[tuple[str, str]]:
    """Return deduplicated ``(key, display_label)`` genre pairs."""
    raw = item.get("genres")
    if raw is None or raw == "" or raw == "[]":
        raw = item.get("rm_genres")
    tokens = _parse_json_or_list(raw)
    seen: set[str] = set()
    result: list[tuple[str, str]] = []
    for token in tokens:
        cleaned = " ".join(token.split()).strip()
        if not cleaned:
            continue
        key = cleaned.casefold()
        if key in seen:
            continue
        seen.add(key)
        result.append((key, cleaned))
    return result


def _extract_publication_decade(item: Mapping[str, Any]) -> int | None:
    """Extract canonical publication decade (e.g. 1960) from year or date fields."""
    for field in (
        "first_publication_year",
        "published_on",
        "release_date",
        "rm_release_date",
    ):
        value = item.get(field)
        if value is None or isinstance(value, bool):
            continue
        if isinstance(value, (int, np.integer)):
            year = int(value)
            if 1500 <= year <= 2100:
                return (year // 10) * 10
            continue
        if isinstance(value, float) and math.isfinite(value):
            year = int(value)
            if 1500 <= year <= 2100:
                return (year // 10) * 10
            continue
        if isinstance(value, str):
            text = value.strip()
            if not text:
                continue
            match = _YEAR_RE.search(text)
            if match:
                year = int(match.group(1))
                if 1500 <= year <= 2100:
                    return (year // 10) * 10
    return None


def _extract_moods(item: Mapping[str, Any]) -> list[str]:
    raw = item.get("moods")
    if isinstance(raw, str):
        raw = _parse_json_or_list(raw)
    return normalize_moods(raw)


def _extract_pace(item: Mapping[str, Any]) -> str | None:
    return normalize_pace(item.get("pace"))


def _extract_world(item: Mapping[str, Any]) -> tuple[str | None, str | None, str | None]:
    language = normalize_original_language(item.get("original_language"))
    country = normalize_country(item.get("country"))
    region = country_to_region(country) if country else None
    return language, country, region


def _safe_float(value: Any, default: float = 0.0) -> float:
    if value is None or isinstance(value, bool):
        return default
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    return parsed if math.isfinite(parsed) else default


def _candidate_id(item: Mapping[str, Any]) -> int:
    raw = item.get("id")
    if raw is None or isinstance(raw, bool):
        return 0
    try:
        return int(raw)
    except (TypeError, ValueError):
        return 0


def _normalized_vector(
    vectors: Mapping[int, Any] | None,
    item: Mapping[str, Any],
    cache: dict[int, np.ndarray | None],
) -> np.ndarray | None:
    if not vectors:
        return None
    cid = _candidate_id(item)
    if cid <= 0:
        return None
    if cid in cache:
        return cache[cid]
    raw = vectors.get(cid)
    if raw is None:
        cache[cid] = None
        return None
    vec = np.asarray(raw, dtype=np.float32)
    if vec.ndim != 1 or vec.size == 0 or not np.all(np.isfinite(vec)):
        cache[cid] = None
        return None
    norm = float(np.linalg.norm(vec))
    if not math.isfinite(norm) or norm <= 0.0:
        cache[cid] = None
        return None
    normalized = vec / norm
    cache[cid] = normalized
    return normalized


def _vector_similarity(
    left: Mapping[str, Any],
    right: Mapping[str, Any],
    vectors: Mapping[int, Any] | None,
    cache: dict[int, np.ndarray | None],
) -> float | None:
    left_vec = _normalized_vector(vectors, left, cache)
    right_vec = _normalized_vector(vectors, right, cache)
    if left_vec is None or right_vec is None or left_vec.shape != right_vec.shape:
        return None
    value = float(np.dot(left_vec, right_vec))
    return value if math.isfinite(value) else None


def _has_negative_explanation(explanation: Any) -> bool:
    if isinstance(explanation, str):
        lines = _parse_json_or_list(explanation)
    elif isinstance(explanation, list):
        lines = [str(line) for line in explanation if isinstance(line, str)]
    else:
        return False
    for line in lines:
        parsed = parse_read_explanation(line)
        if parsed is not None and parsed.polarity == "negative":
            return True
        lowered = line.strip().casefold()
        if (
            lowered.startswith("lowered ")
            or lowered.startswith("reduced:")
            or "lower-rated author" in lowered
            or "mixed ratings in your reading history" in lowered
        ):
            return True
    return False


class _ReaderFacetProfile:
    """Aggregated facet exposure and disliked-author signals from read history."""

    __slots__ = (
        "genre_counts",
        "genre_total",
        "decade_counts",
        "decade_total",
        "median_decade",
        "mood_counts",
        "mood_total",
        "pace_counts",
        "pace_total",
        "language_counts",
        "language_total",
        "country_counts",
        "country_total",
        "region_counts",
        "region_total",
        "read_author_keys",
        "disliked_author_keys",
        "total_reads",
    )

    def __init__(self, read_rows: Sequence[Mapping[str, Any]]) -> None:
        self.genre_counts: Counter[str] = Counter()
        self.decade_counts: Counter[int] = Counter()
        self.mood_counts: Counter[str] = Counter()
        self.pace_counts: Counter[str] = Counter()
        self.language_counts: Counter[str] = Counter()
        self.country_counts: Counter[str] = Counter()
        self.region_counts: Counter[str] = Counter()
        self.read_author_keys: set[str] = set()
        author_ratings: dict[str, list[float]] = {}
        decades_list: list[int] = []
        total_reads = 0

        for row in read_rows:
            if row.get("exclude_from_recommendations"):
                continue
            total_reads += 1
            raw_rating = row.get("rating")
            rating = (
                _safe_float(raw_rating, default=-1.0)
                if raw_rating is not None and not isinstance(raw_rating, bool)
                else None
            )
            if rating is not None and rating <= 0.0:
                rating = None

            author_keys = book_row_slate_author_keys_readonly(row)
            self.read_author_keys.update(author_keys)
            if rating is not None:
                for key in author_keys:
                    author_ratings.setdefault(key, []).append(rating)

            # Weight reads into the reader's comfort-zone profile.
            # Disliked reads still count slightly for exposure, while positive/neutral
            # reads define the reader's comfort zone most strongly.
            weight = 1
            if rating is not None and rating <= CONTRAST_DISLIKED_RATING_MAX:
                weight = 1
            elif rating is not None and rating >= 4.0:
                weight = 2

            for g_key, _ in _extract_genres(row):
                self.genre_counts[g_key] += weight
            decade = _extract_publication_decade(row)
            if decade is not None:
                self.decade_counts[decade] += weight
                decades_list.extend([decade] * weight)
            for mood in _extract_moods(row):
                self.mood_counts[mood] += weight
            pace = _extract_pace(row)
            if pace is not None:
                self.pace_counts[pace] += weight
            language, country, region = _extract_world(row)
            if language:
                self.language_counts[language] += weight
            if country:
                self.country_counts[country] += weight
            if region:
                self.region_counts[region] += weight

        self.total_reads = total_reads
        self.genre_total = sum(self.genre_counts.values())
        self.decade_total = sum(self.decade_counts.values())
        self.mood_total = sum(self.mood_counts.values())
        self.pace_total = sum(self.pace_counts.values())
        self.language_total = sum(self.language_counts.values())
        self.country_total = sum(self.country_counts.values())
        self.region_total = sum(self.region_counts.values())

        if decades_list:
            decades_list.sort()
            self.median_decade: int | None = decades_list[len(decades_list) // 2]
        else:
            self.median_decade = None

        self.disliked_author_keys: frozenset[str] = frozenset(
            key
            for key, ratings in author_ratings.items()
            if ratings and (sum(ratings) / len(ratings)) <= CONTRAST_DISLIKED_RATING_MAX
        )


class _CatalogFacetDistribution:
    """Catalog-level inverse-frequency fallback for sparse or empty histories."""

    __slots__ = (
        "genre_counts",
        "genre_total",
        "decade_counts",
        "decade_total",
        "mood_counts",
        "mood_total",
        "pace_counts",
        "pace_total",
        "language_counts",
        "language_total",
        "country_counts",
        "country_total",
        "region_counts",
        "region_total",
    )

    def __init__(self, candidates: Sequence[Mapping[str, Any]]) -> None:
        self.genre_counts: Counter[str] = Counter()
        self.decade_counts: Counter[int] = Counter()
        self.mood_counts: Counter[str] = Counter()
        self.pace_counts: Counter[str] = Counter()
        self.language_counts: Counter[str] = Counter()
        self.country_counts: Counter[str] = Counter()
        self.region_counts: Counter[str] = Counter()

        for item in candidates:
            for g_key, _ in _extract_genres(item):
                self.genre_counts[g_key] += 1
            decade = _extract_publication_decade(item)
            if decade is not None:
                self.decade_counts[decade] += 1
            for mood in _extract_moods(item):
                self.mood_counts[mood] += 1
            pace = _extract_pace(item)
            if pace is not None:
                self.pace_counts[pace] += 1
            language, country, region = _extract_world(item)
            if language:
                self.language_counts[language] += 1
            if country:
                self.country_counts[country] += 1
            if region:
                self.region_counts[region] += 1

        self.genre_total = sum(self.genre_counts.values())
        self.decade_total = sum(self.decade_counts.values())
        self.mood_total = sum(self.mood_counts.values())
        self.pace_total = sum(self.pace_counts.values())
        self.language_total = sum(self.language_counts.values())
        self.country_total = sum(self.country_counts.values())
        self.region_total = sum(self.region_counts.values())


def _passes_quality_and_non_disliked_floor(
    item: Mapping[str, Any],
    profile: _ReaderFacetProfile,
) -> bool:
    score = _safe_float(item.get("score"), default=50.0)
    if score < CONTRAST_MIN_SCORE:
        return False

    raw_confidence = item.get("metadata_confidence")
    if raw_confidence is not None and not isinstance(raw_confidence, bool):
        confidence = _safe_float(raw_confidence, default=1.0)
        if confidence < CONTRAST_MIN_METADATA_CONFIDENCE:
            return False

    if _has_negative_explanation(item.get("explanation")):
        return False

    author_keys = book_row_slate_author_keys_readonly(item)
    if author_keys and (author_keys & profile.disliked_author_keys):
        return False

    return True


def _score_candidate_contrast(
    item: Mapping[str, Any],
    profile: _ReaderFacetProfile,
    catalog: _CatalogFacetDistribution,
) -> tuple[float, list[str]]:
    """Return ``(contrast_score, contrast_reasons)`` for one candidate."""
    weighted_sum = 0.0
    active_weight = 0.0
    # Each entry is (priority_score, reason_text)
    candidate_reasons: list[tuple[float, str]] = []

    # 1. Genres facet
    genres = _extract_genres(item)
    if genres:
        if profile.genre_total > 0:
            genre_novelties: list[tuple[float, float, str]] = []
            for g_key, g_label in genres:
                share = profile.genre_counts.get(g_key, 0) / profile.genre_total
                novelty = 1.0 - share
                genre_novelties.append((novelty, share, g_label))
            # Mean novelty across candidate's genres, anchored by strongest novel genre.
            avg_novelty = sum(entry[0] for entry in genre_novelties) / len(genre_novelties)
            best_novelty, best_share, best_label = max(
                genre_novelties, key=lambda entry: (entry[0], entry[2])
            )
            facet_score = 0.65 * avg_novelty + 0.35 * best_novelty
            weighted_sum += _WEIGHT_GENRE * facet_score
            active_weight += _WEIGHT_GENRE
            if best_share == 0.0:
                candidate_reasons.append(
                    (_WEIGHT_GENRE * best_novelty + 0.08, f"Unexplored genre: {best_label}")
                )
            elif best_share <= _RARE_FACET_SHARE:
                candidate_reasons.append(
                    (_WEIGHT_GENRE * best_novelty, f"Rare genre for you: {best_label}")
                )
        elif catalog.genre_total > 0:
            cat_novelties = [
                (1.0 - (catalog.genre_counts.get(g_key, 0) / catalog.genre_total), g_label)
                for g_key, g_label in genres
            ]
            avg_novelty = sum(entry[0] for entry in cat_novelties) / len(cat_novelties)
            best_novelty, best_label = max(cat_novelties, key=lambda entry: (entry[0], entry[1]))
            weighted_sum += _WEIGHT_GENRE * avg_novelty
            active_weight += _WEIGHT_GENRE
            candidate_reasons.append(
                (_WEIGHT_GENRE * best_novelty, f"Distinct genre in catalog: {best_label}")
            )

    # 2. World facet (region, country, original language)
    language, country, region = _extract_world(item)
    world_signals: list[tuple[float, float, str]] = []
    if region:
        if profile.region_total > 0:
            share = profile.region_counts.get(region, 0) / profile.region_total
            novelty = 1.0 - share
            world_signals.append((novelty, share, f"New region for you: {region}"))
        elif catalog.region_total > 0:
            share = catalog.region_counts.get(region, 0) / catalog.region_total
            world_signals.append((1.0 - share, share, f"New region for you: {region}"))
    if country:
        if profile.country_total > 0:
            share = profile.country_counts.get(country, 0) / profile.country_total
            novelty = 1.0 - share
            world_signals.append((novelty, share, f"New country for you: {country}"))
        elif catalog.country_total > 0:
            share = catalog.country_counts.get(country, 0) / catalog.country_total
            world_signals.append((1.0 - share, share, f"New country for you: {country}"))
    if language:
        if profile.language_total > 0:
            share = profile.language_counts.get(language, 0) / profile.language_total
            novelty = 1.0 - share
            world_signals.append((novelty, share, f"Different language: {language}"))
        elif catalog.language_total > 0 and language.casefold() != "english":
            share = catalog.language_counts.get(language, 0) / catalog.language_total
            world_signals.append((1.0 - share, share, f"Different language: {language}"))
    if world_signals:
        best_world = max(world_signals, key=lambda entry: entry[0])
        facet_score = sum(entry[0] for entry in world_signals) / len(world_signals)
        facet_score = 0.5 * facet_score + 0.5 * best_world[0]
        weighted_sum += _WEIGHT_WORLD * facet_score
        active_weight += _WEIGHT_WORLD
        if best_world[1] <= _RARE_FACET_SHARE or profile.total_reads == 0:
            bonus = 0.06 if best_world[1] == 0.0 else 0.0
            candidate_reasons.append((_WEIGHT_WORLD * best_world[0] + bonus, best_world[2]))

    # 3. Publication decade / era facet
    decade = _extract_publication_decade(item)
    if decade is not None:
        if profile.decade_total > 0:
            share = profile.decade_counts.get(decade, 0) / profile.decade_total
            distance_bonus = 0.0
            if profile.median_decade is not None:
                decade_gap = abs(decade - profile.median_decade) / 10.0
                distance_bonus = min(0.25, decade_gap * 0.06)
            novelty = min(1.0, (1.0 - share) * 0.8 + distance_bonus)
            weighted_sum += _WEIGHT_ERA * novelty
            active_weight += _WEIGHT_ERA
            if share <= _RARE_FACET_SHARE:
                if profile.median_decade is not None and decade < profile.median_decade:
                    era_label = f"Earlier era: {decade}s"
                elif profile.median_decade is not None and decade > profile.median_decade:
                    era_label = f"Newer era: {decade}s"
                else:
                    era_label = f"Different era: {decade}s"
                bonus = 0.05 if share == 0.0 else 0.0
                candidate_reasons.append((_WEIGHT_ERA * novelty + bonus, era_label))
        elif catalog.decade_total > 0:
            share = catalog.decade_counts.get(decade, 0) / catalog.decade_total
            novelty = 1.0 - share
            weighted_sum += _WEIGHT_ERA * novelty
            active_weight += _WEIGHT_ERA
            candidate_reasons.append((_WEIGHT_ERA * novelty, f"Distinct era: {decade}s"))

    # 4. Canonical moods facet
    moods = _extract_moods(item)
    if moods:
        if profile.mood_total > 0:
            mood_novelties = [
                (1.0 - (profile.mood_counts.get(m, 0) / profile.mood_total), profile.mood_counts.get(m, 0) / profile.mood_total, m)
                for m in moods
            ]
            avg_novelty = sum(entry[0] for entry in mood_novelties) / len(mood_novelties)
            best_novelty, best_share, best_mood = max(
                mood_novelties, key=lambda entry: (entry[0], entry[2])
            )
            facet_score = 0.6 * avg_novelty + 0.4 * best_novelty
            weighted_sum += _WEIGHT_MOOD * facet_score
            active_weight += _WEIGHT_MOOD
            if best_share <= _RARE_FACET_SHARE:
                candidate_reasons.append(
                    (_WEIGHT_MOOD * best_novelty, f"Different mood: {best_mood.title()}")
                )
        elif catalog.mood_total > 0:
            cat_moods = [
                (1.0 - (catalog.mood_counts.get(m, 0) / catalog.mood_total), m)
                for m in moods
            ]
            avg_novelty = sum(entry[0] for entry in cat_moods) / len(cat_moods)
            best_novelty, best_mood = max(cat_moods, key=lambda entry: (entry[0], entry[1]))
            weighted_sum += _WEIGHT_MOOD * avg_novelty
            active_weight += _WEIGHT_MOOD
            candidate_reasons.append(
                (_WEIGHT_MOOD * best_novelty, f"Different mood: {best_mood.title()}")
            )

    # 5. Canonical pace facet
    pace = _extract_pace(item)
    if pace is not None:
        if profile.pace_total > 0:
            share = profile.pace_counts.get(pace, 0) / profile.pace_total
            novelty = 1.0 - share
            weighted_sum += _WEIGHT_PACE * novelty
            active_weight += _WEIGHT_PACE
            if share <= _RARE_FACET_SHARE:
                candidate_reasons.append(
                    (_WEIGHT_PACE * novelty, f"Different pace: {pace.title()}")
                )
        elif catalog.pace_total > 0:
            share = catalog.pace_counts.get(pace, 0) / catalog.pace_total
            novelty = 1.0 - share
            weighted_sum += _WEIGHT_PACE * novelty
            active_weight += _WEIGHT_PACE
            candidate_reasons.append(
                (_WEIGHT_PACE * novelty, f"Different pace: {pace.title()}")
            )

    # Combine normalized facet novelty with gentle coverage and quality tie-breakers.
    if active_weight > 0.0:
        base_novelty = weighted_sum / active_weight
        # Small coverage scaling so a book with rich contrast across 3+ facets
        # beats a book with only 1 weak facet, without penalizing sparse catalogs.
        coverage_factor = 0.78 + 0.22 * min(1.0, active_weight / 0.70)
        novelty_score = base_novelty * coverage_factor
    else:
        novelty_score = 0.15

    # Small bonus for an author the reader has not read yet.
    author_keys = book_row_slate_author_keys_readonly(item)
    is_new_author = bool(author_keys) and not bool(author_keys & profile.read_author_keys)
    if is_new_author and profile.read_author_keys:
        novelty_score += 0.04

    # Gentle quality tie-breaker so well-regarded novel books edge out mediocre ones.
    base_score = max(0.0, min(100.0, _safe_float(item.get("score"), default=50.0)))
    contrast_score = novelty_score + (base_score / 100.0) * 0.12

    # Select 1 to 3 plain-language contrast reasons.
    candidate_reasons.sort(key=lambda entry: (-entry[0], entry[1]))
    reasons: list[str] = []
    seen_reasons: set[str] = set()
    for _, text in candidate_reasons:
        if text not in seen_reasons:
            seen_reasons.add(text)
            reasons.append(text)
        if len(reasons) >= 3:
            break

    if not reasons:
        if is_new_author and profile.read_author_keys:
            reasons.append("New author outside your usual reads")
        elif genres:
            reasons.append(f"Distinct genre in catalog: {genres[0][1]}")
        elif decade is not None:
            reasons.append(f"Distinct era: {decade}s")
        else:
            reasons.append("Broadens your Discover variety")

    return contrast_score, reasons


def _attach_contrast_reasons(
    existing_explanation: Any,
    contrast_reasons: Sequence[str],
) -> list[str]:
    if isinstance(existing_explanation, str):
        existing = _parse_json_or_list(existing_explanation)
    elif isinstance(existing_explanation, list):
        existing = [str(line).strip() for line in existing_explanation if isinstance(line, str) and line.strip()]
    else:
        existing = []

    result: list[str] = []
    seen: set[str] = set()
    for reason in contrast_reasons:
        cleaned = reason.strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            result.append(cleaned)

    # Preserve non-caveat existing reasons, then caveats at the end.
    non_caveats: list[str] = []
    caveats: list[str] = []
    for line in existing:
        if line in seen:
            continue
        seen.add(line)
        if is_caveat_explanation(line):
            caveats.append(line)
        else:
            non_caveats.append(line)

    return [*result, *non_caveats, *caveats]


def _contrast_redundancy(
    candidate: Mapping[str, Any],
    candidate_authors: frozenset[str] | set[str],
    candidate_series: str,
    candidate_source: str,
    window: Sequence[Mapping[str, Any]],
    window_authors: Sequence[frozenset[str] | set[str]],
    window_series: Sequence[str],
    window_sources: Sequence[str],
    vectors: Mapping[int, Any] | None,
    vector_cache: dict[int, np.ndarray | None],
) -> tuple[int, int, int, int]:
    author_conflict = 0
    if candidate_authors:
        for author_key in candidate_authors:
            count = sum(1 for keys in window_authors if author_key in keys)
            if count >= CONTRAST_MAX_BOOKS_PER_AUTHOR:
                author_conflict = 1
                break

    series_conflict = 0
    if candidate_series:
        series_count = sum(1 for s in window_series if s == candidate_series)
        if series_count >= CONTRAST_MAX_BOOKS_PER_SERIES:
            series_conflict = 1

    source_conflict = 0
    if candidate_source:
        source_count = sum(1 for src in window_sources if src == candidate_source)
        if source_count >= CONTRAST_MAX_BOOKS_PER_SOURCE:
            source_conflict = 1

    similarity_conflict = 0
    if vectors:
        for prior in window:
            sim = _vector_similarity(candidate, prior, vectors, vector_cache)
            if sim is not None and sim >= CONTRAST_NEAR_DUPLICATE_COSINE:
                similarity_conflict = 1
                break

    return (author_conflict, series_conflict, source_conflict, similarity_conflict)


_T = TypeVar("_T")


def _rotate_into_position(seq: list[_T], target: int, source: int) -> None:
    moved = seq[source]
    seq[target + 1 : source + 1] = seq[target:source]
    seq[target] = moved


def _diversify_contrast_slate(
    ranked_entries: list[tuple[int, float, float, int, dict[str, Any]]],
    cached_vectors: Mapping[int, Any] | None,
    *,
    slate_size: int | None = None,
) -> list[dict[str, Any]]:
    """Preserve anti-redundancy diversity in the top contrast slate."""
    total = len(ranked_entries)
    if total <= 1:
        return [entry[4] for entry in ranked_entries]

    effective_slate = (
        total if slate_size is None else min(total, max(0, int(slate_size)))
    )
    if effective_slate <= 1:
        return [entry[4] for entry in ranked_entries]

    entries = list(ranked_entries)
    original_positions = list(range(total))
    author_sets = [book_row_slate_author_keys_readonly(e[4]) for e in entries]
    series_keys = [
        canonical_series_key(e[4].get("series_name"), series_label=e[4].get("series_label"))
        for e in entries
    ]
    source_keys = [
        str(e[4].get("source_id")).strip()
        if e[4].get("source_id") is not None and not isinstance(e[4].get("source_id"), bool)
        else ""
        for e in entries
    ]
    vector_cache: dict[int, np.ndarray | None] = {}

    for pos in range(effective_slate):
        window_start = max(0, pos - CONTRAST_SLATE_WINDOW_SIZE)
        window_items = [e[4] for e in entries[window_start:pos]]
        window_authors = author_sets[window_start:pos]
        window_series = series_keys[window_start:pos]
        window_sources = source_keys[window_start:pos]

        current_red = _contrast_redundancy(
            entries[pos][4],
            author_sets[pos],
            series_keys[pos],
            source_keys[pos],
            window_items,
            window_authors,
            window_series,
            window_sources,
            cached_vectors,
            vector_cache,
        )
        current_cost = sum(current_red)
        if current_cost == 0:
            continue

        current_tier = entries[pos][0]
        current_contrast = entries[pos][1]
        best: tuple[tuple[int, float, int, int], int] | None = None
        last_pos = min(total - 1, pos + CONTRAST_SLATE_MAX_DISPLACEMENT)

        for cand_pos in range(pos + 1, last_pos + 1):
            # Never promote a floor-failing item above a floor-passing item.
            if entries[cand_pos][0] != current_tier:
                continue
            if abs(original_positions[cand_pos] - pos) > CONTRAST_SLATE_MAX_DISPLACEMENT:
                continue
            if entries[cand_pos][1] < current_contrast - CONTRAST_SLATE_MAX_SACRIFICE:
                continue
            cand_red = _contrast_redundancy(
                entries[cand_pos][4],
                author_sets[cand_pos],
                series_keys[cand_pos],
                source_keys[cand_pos],
                window_items,
                window_authors,
                window_series,
                window_sources,
                cached_vectors,
                vector_cache,
            )
            cand_cost = sum(cand_red)
            if cand_cost >= current_cost:
                continue
            key = (
                cand_cost,
                -entries[cand_pos][1],
                cand_pos - pos,
                original_positions[cand_pos],
            )
            if best is None or key < best[0]:
                best = (key, cand_pos)

        if best is None:
            continue

        _, chosen_pos = best
        # Rotate chosen item into ``pos`` to preserve relative order of intervening items.
        _rotate_into_position(entries, pos, chosen_pos)
        _rotate_into_position(original_positions, pos, chosen_pos)
        _rotate_into_position(author_sets, pos, chosen_pos)
        _rotate_into_position(series_keys, pos, chosen_pos)
        _rotate_into_position(source_keys, pos, chosen_pos)

    return [entry[4] for entry in entries]


def load_contrast_read_rows(
    connection: sqlite3.Connection | None = None,
) -> list[dict[str, Any]]:
    """Load read history enriched with genres, publication years, moods, pace, and origin."""

    def _fetch(sql: str, values: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        if connection is not None:
            return [dict(item) for item in connection.execute(sql, values).fetchall()]
        return rows(sql, values)

    try:
        read_items = _fetch(
            "SELECT r.id,r.title,r.author,r.additional_authors,r.rating,r.read_at,"
            "r.isbn,r.openlibrary_work_id,r.exclude_from_recommendations,"
            "r.moods,r.pace,r.original_language,r.country,"
            "m.genres AS rm_genres,m.release_date AS rm_release_date "
            "FROM reads r "
            "LEFT JOIN read_metadata m ON m.read_id=r.id "
            "ORDER BY COALESCE(r.read_at, r.created_at) DESC, r.id DESC"
        )
    except sqlite3.OperationalError as exc:
        if "no such table: read_metadata" not in str(exc).casefold():
            raise
        read_items = _fetch(
            "SELECT id,title,author,additional_authors,rating,read_at,"
            "isbn,openlibrary_work_id,exclude_from_recommendations,"
            "moods,pace,original_language,country "
            "FROM reads ORDER BY COALESCE(read_at, created_at) DESC, id DESC"
        )
    if read_items:
        try:
            if connection is not None:
                attach_publication_years(connection, read_items, [])
            else:
                with connect() as pub_con:
                    attach_publication_years(pub_con, read_items, [])
        except Exception:
            pass
    return read_items


def rank_contrast_recommendations(
    candidates: Sequence[Mapping[str, Any]],
    read_rows: Sequence[Mapping[str, Any]],
    *,
    cached_vectors: Mapping[int, Any] | None = None,
    slate_size: int | None = None,
) -> list[dict[str, Any]]:
    """Rank eligible Discover recommendations outside the reader's comfort zone.

    Returns new item dicts with 1-3 plain-language contrast reasons prepended
    to each candidate's ``explanation`` list. Never mutates input mappings.
    """
    if not candidates:
        return []

    profile = _ReaderFacetProfile(read_rows)
    catalog = _CatalogFacetDistribution(candidates)

    scored: list[tuple[int, float, float, int, dict[str, Any]]] = []
    for raw_item in candidates:
        item = dict(raw_item)
        passes_floor = _passes_quality_and_non_disliked_floor(item, profile)
        tier = 0 if passes_floor else 1
        contrast_score, contrast_reasons = _score_candidate_contrast(item, profile, catalog)
        item["explanation"] = _attach_contrast_reasons(
            item.get("explanation"),
            contrast_reasons,
        )
        base_score = _safe_float(item.get("score"), default=50.0)
        cid = _candidate_id(item)
        scored.append((tier, contrast_score, base_score, cid, item))

    # Deterministic primary ordering:
    # 1. Passing quality & non-disliked floor (tier 0) before failing (tier 1)
    # 2. Higher contrast score
    # 3. Higher base quality score
    # 4. Lower candidate ID for deterministic ties
    scored.sort(key=lambda entry: (entry[0], -entry[1], -entry[2], entry[3]))

    return _diversify_contrast_slate(
        scored,
        cached_vectors,
        slate_size=slate_size,
    )
