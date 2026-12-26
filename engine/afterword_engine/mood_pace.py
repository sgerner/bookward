"""Shared canonical mood and pace normalization and validation helpers."""

from __future__ import annotations

from dataclasses import dataclass
import json
import re
from collections.abc import Mapping, Sequence
from typing import Any

VALID_PACES: tuple[str, ...] = ("slow", "medium", "fast")
VALID_PACE_SET = frozenset(VALID_PACES)
_PACE_INDEX: dict[str, int] = {slug: idx for idx, slug in enumerate(VALID_PACES)}

VALID_MOOD_STRICTNESS: tuple[str, ...] = ("flexible", "balanced", "exact")
VALID_MOOD_STRICTNESS_SET = frozenset(VALID_MOOD_STRICTNESS)
DEFAULT_MOOD_STRICTNESS = "flexible"

VALID_LENGTH_BUCKETS: tuple[str, ...] = ("short", "medium", "long")
VALID_LENGTH_BUCKET_SET = frozenset(VALID_LENGTH_BUCKETS)

_SOFT_WEIGHT_MOOD = 0.5
_SOFT_WEIGHT_PACE = 0.25
_SOFT_WEIGHT_LENGTH = 0.25
_SOFT_LENGTH_SCALE_PAGES = 100.0
_BALANCED_MIN_LENGTH_SCORE = 0.5

VALID_MOODS: tuple[str, ...] = (
    "adventurous",
    "challenging",
    "dark",
    "emotional",
    "funny",
    "hopeful",
    "informative",
    "inspiring",
    "lighthearted",
    "mysterious",
    "reflective",
    "relaxing",
    "sad",
    "tense",
)
VALID_MOOD_SET = frozenset(VALID_MOODS)
_MOOD_ORDER: dict[str, int] = {slug: idx for idx, slug in enumerate(VALID_MOODS)}

PACE_VALIDATION_ERROR = "pace must be 'slow', 'medium', 'fast', or null."
MOODS_TYPE_ERROR = "moods must be a list of canonical mood strings."
MOODS_VALUE_ERROR = (
    "moods must only contain canonical mood slugs: "
    + ", ".join(VALID_MOODS)
    + "."
)
MOOD_STRICTNESS_VALIDATION_ERROR = (
    "mood_strictness must be 'flexible', 'balanced', or 'exact'."
)

_PACE_ALIASES: dict[str, str] = {
    "slow": "slow",
    "slow-paced": "slow",
    "slow paced": "slow",
    "medium": "medium",
    "medium-paced": "medium",
    "medium paced": "medium",
    "fast": "fast",
    "fast-paced": "fast",
    "fast paced": "fast",
}

CSV_MOODS_HEADERS: tuple[str, ...] = ("moods", "mood")
CSV_PACE_HEADERS: tuple[str, ...] = ("pace", "pacing")


def _normalized_row_map(row_map: Mapping[str, str]) -> dict[str, str]:
    normalized: dict[str, str] = {}
    for key, value in row_map.items():
        clean_key = " ".join(str(key or "").strip().casefold().split())
        if clean_key and clean_key not in normalized:
            normalized[clean_key] = str(value or "")
    return normalized


def normalize_pace(value: Any) -> str | None:
    """Leniently normalize a pace string to 'slow', 'medium', 'fast', or None."""
    if value is None or isinstance(value, bool):
        return None
    if not isinstance(value, str):
        return None
    cleaned = " ".join(value.strip().casefold().split())
    if not cleaned:
        return None
    if cleaned in _PACE_ALIASES:
        return _PACE_ALIASES[cleaned]
    for part in re.split(r"[,;|/]+", cleaned):
        part_clean = " ".join(part.strip().split())
        if part_clean in _PACE_ALIASES:
            return _PACE_ALIASES[part_clean]
    return None


def validate_pace_input(value: Any) -> str | None:
    """Strictly validate API input for pace (null or blank clears)."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, str):
        raise ValueError(PACE_VALIDATION_ERROR)
    cleaned = " ".join(value.strip().casefold().split())
    if not cleaned:
        return None
    if cleaned not in VALID_PACE_SET:
        raise ValueError(PACE_VALIDATION_ERROR)
    return cleaned


def normalize_moods(values: Any) -> list[str]:
    """Filter, deduplicate, and return canonical mood slugs in deterministic order."""
    if not isinstance(values, (list, tuple, set, frozenset)):
        return []
    found: set[str] = set()
    for item in values:
        if not isinstance(item, str):
            continue
        cleaned = " ".join(item.strip().casefold().split())
        if cleaned in VALID_MOOD_SET:
            found.add(cleaned)
    return sorted(found, key=lambda slug: _MOOD_ORDER[slug])


def validate_moods_input(value: Any) -> list[str]:
    """Strictly validate API input for moods (list of canonical mood slugs)."""
    if value is None:
        return []
    if not isinstance(value, (list, tuple)):
        raise ValueError(MOODS_TYPE_ERROR)
    found: set[str] = set()
    for item in value:
        if not isinstance(item, str):
            raise ValueError(MOODS_TYPE_ERROR)
        cleaned = " ".join(item.strip().casefold().split())
        if not cleaned or cleaned not in VALID_MOOD_SET:
            raise ValueError(MOODS_VALUE_ERROR)
        found.add(cleaned)
    return sorted(found, key=lambda slug: _MOOD_ORDER[slug])


def parse_stored_moods(raw: Any) -> list[str]:
    """Parse JSON-encoded or list-like stored moods into canonical deterministic order."""
    if raw is None:
        return []
    if isinstance(raw, (list, tuple, set, frozenset)):
        return normalize_moods(raw)
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return []
        try:
            parsed = json.loads(text)
        except Exception:
            return []
        return normalize_moods(parsed)
    return []


def serialize_moods_for_storage(values: Any) -> str | None:
    """Serialize normalized canonical moods to a JSON array string, or None when empty."""
    normalized = parse_stored_moods(values)
    if not normalized:
        return None
    return json.dumps(normalized, ensure_ascii=False)


def merge_moods(*sources: Any) -> list[str]:
    """Union multiple stored or list-like mood collections in canonical deterministic order."""
    combined: list[str] = []
    for source in sources:
        combined.extend(parse_stored_moods(source))
    return normalize_moods(combined)


def parse_csv_moods(row_map: Mapping[str, str]) -> list[str]:
    """Parse comma-delimited canonical moods from CSV headers, ignoring unknown tokens."""
    lookup = _normalized_row_map(row_map)
    tokens: list[str] = []
    for header in CSV_MOODS_HEADERS:
        raw = str(lookup.get(header) or "").strip()
        if not raw:
            continue
        for part in re.split(r"[,;|]+", raw):
            cleaned = " ".join(part.strip().casefold().split())
            if cleaned:
                tokens.append(cleaned)
    return normalize_moods(tokens)


def parse_csv_pace(row_map: Mapping[str, str]) -> str | None:
    """Parse canonical pace from CSV headers, ignoring unknown tokens."""
    lookup = _normalized_row_map(row_map)
    for header in CSV_PACE_HEADERS:
        raw = str(lookup.get(header) or "").strip()
        if not raw:
            continue
        normalized = normalize_pace(raw)
        if normalized is not None:
            return normalized
    return None


def validate_mood_strictness_input(value: Any) -> str | None:
    """Strictly validate API input for mood_strictness ('flexible', 'balanced', 'exact', or None)."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, str):
        raise ValueError(MOOD_STRICTNESS_VALIDATION_ERROR)
    cleaned = " ".join(value.strip().casefold().split())
    if not cleaned:
        return None
    if cleaned not in VALID_MOOD_STRICTNESS_SET:
        raise ValueError(MOOD_STRICTNESS_VALIDATION_ERROR)
    return cleaned


def _parse_positive_page_count(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 1 else None
    if isinstance(value, float):
        if value != value or value <= 0 or not value.is_integer():
            return None
        return int(value)
    if isinstance(value, str):
        cleaned = value.strip()
        if cleaned.isdigit():
            parsed = int(cleaned)
            return parsed if parsed >= 1 else None
    return None


def _normalize_length_bucket(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip().casefold()
    if cleaned in VALID_LENGTH_BUCKET_SET:
        return cleaned
    return None


def _score_length_proximity(page_count: Any, length_bucket: str) -> tuple[float, bool]:
    pages = _parse_positive_page_count(page_count)
    if pages is None:
        return 0.0, False
    if length_bucket == "short":
        if 1 <= pages <= 299:
            return 1.0, True
        distance = float(pages - 299)
    elif length_bucket == "medium":
        if 300 <= pages <= 499:
            return 1.0, True
        distance = float(300 - pages) if pages < 300 else float(pages - 499)
    elif length_bucket == "long":
        if pages >= 500:
            return 1.0, True
        distance = float(500 - pages)
    else:
        return 0.0, False
    return _SOFT_LENGTH_SCALE_PAGES / (_SOFT_LENGTH_SCALE_PAGES + distance), False


@dataclass(frozen=True)
class SoftMoodPaceScore:
    """Weighted soft-overlap score across mood, pace, and length preferences."""

    score: float
    mood_score: float | None
    pace_score: float | None
    length_score: float | None
    matched_moods: tuple[str, ...]
    pace_matched: bool
    length_matched: bool
    exact_match: bool
    passes_balanced: bool


def score_mood_pace_length(
    item: Mapping[str, Any],
    *,
    selected_moods: Sequence[str] | None = None,
    selected_pace: str | None = None,
    selected_length: str | None = None,
) -> SoftMoodPaceScore:
    """Score how closely an item matches selected mood, pace, and length preferences.

    Mirrors ``scoreMoodPaceLength`` in ``src/lib/mood-pace.ts`` for deterministic parity.
    """
    clean_moods = normalize_moods(list(selected_moods or ()))
    clean_pace = normalize_pace(selected_pace)
    clean_length = _normalize_length_bucket(selected_length)

    if not clean_moods and clean_pace is None and clean_length is None:
        return SoftMoodPaceScore(
            score=1.0,
            mood_score=None,
            pace_score=None,
            length_score=None,
            matched_moods=(),
            pace_matched=True,
            length_matched=True,
            exact_match=True,
            passes_balanced=True,
        )

    weighted_sum = 0.0
    total_weight = 0.0

    mood_score: float | None = None
    matched_moods: tuple[str, ...] = ()
    mood_exact = True
    if clean_moods:
        item_moods = set(parse_stored_moods(item.get("moods")))
        matched = tuple(slug for slug in clean_moods if slug in item_moods)
        matched_moods = matched
        mood_score = len(matched) / len(clean_moods)
        mood_exact = len(matched) == len(clean_moods)
        weighted_sum += _SOFT_WEIGHT_MOOD * mood_score
        total_weight += _SOFT_WEIGHT_MOOD

    pace_score: float | None = None
    pace_matched = True
    if clean_pace is not None:
        item_pace = normalize_pace(item.get("pace"))
        if item_pace is None:
            pace_score = 0.0
            pace_matched = False
        else:
            distance = abs(_PACE_INDEX[item_pace] - _PACE_INDEX[clean_pace])
            if distance == 0:
                pace_score = 1.0
                pace_matched = True
            elif distance == 1:
                pace_score = 0.5
                pace_matched = False
            else:
                pace_score = 0.0
                pace_matched = False
        weighted_sum += _SOFT_WEIGHT_PACE * pace_score
        total_weight += _SOFT_WEIGHT_PACE

    length_score: float | None = None
    length_matched = True
    if clean_length is not None:
        length_score, length_matched = _score_length_proximity(
            item.get("page_count"), clean_length
        )
        weighted_sum += _SOFT_WEIGHT_LENGTH * length_score
        total_weight += _SOFT_WEIGHT_LENGTH

    combined = weighted_sum / total_weight if total_weight > 0.0 else 1.0
    exact_match = mood_exact and pace_matched and length_matched
    passes_balanced = bool(
        matched_moods
        or (pace_score is not None and pace_score > 0.0)
        or (length_score is not None and length_score >= _BALANCED_MIN_LENGTH_SCORE)
    )
    return SoftMoodPaceScore(
        score=combined,
        mood_score=mood_score,
        pace_score=pace_score,
        length_score=length_score,
        matched_moods=matched_moods,
        pace_matched=pace_matched,
        length_matched=length_matched,
        exact_match=exact_match,
        passes_balanced=passes_balanced,
    )


def matches_moods_and_pace_filter(
    item: Mapping[str, Any],
    selected_moods: Sequence[str] | None = None,
    selected_pace: str | None = None,
) -> bool:
    """Strict boolean AND matcher for canonical moods and pace."""
    clean_pace = normalize_pace(selected_pace)
    if clean_pace is not None and normalize_pace(item.get("pace")) != clean_pace:
        return False
    clean_moods = normalize_moods(list(selected_moods or ()))
    if clean_moods:
        item_moods = set(parse_stored_moods(item.get("moods")))
        for mood in clean_moods:
            if mood not in item_moods:
                return False
    return True


def rank_items_by_mood_pace_length(
    items: list[dict[str, Any]],
    *,
    selected_moods: Sequence[str] | None = None,
    selected_pace: str | None = None,
    selected_length: str | None = None,
    strictness: str = DEFAULT_MOOD_STRICTNESS,
    preserve_order: bool = False,
) -> list[dict[str, Any]]:
    """Filter and/or deterministically re-rank candidate rows by mood, pace, and length."""
    clean_moods = normalize_moods(list(selected_moods or ()))
    clean_pace = normalize_pace(selected_pace)
    clean_length = _normalize_length_bucket(selected_length)
    if not clean_moods and clean_pace is None and clean_length is None:
        return items

    scored: list[tuple[dict[str, Any], SoftMoodPaceScore]] = []
    for item in items:
        soft = score_mood_pace_length(
            item,
            selected_moods=clean_moods,
            selected_pace=clean_pace,
            selected_length=clean_length,
        )
        if strictness == "exact":
            if not soft.exact_match:
                continue
        elif strictness == "balanced":
            if not soft.passes_balanced:
                continue
        scored.append((item, soft))

    if strictness == "exact" or preserve_order:
        return [item for item, _ in scored]

    soft_weight = 0.75 if strictness == "balanced" else 0.65
    base_weight = 1.0 - soft_weight

    def _sort_key(entry: tuple[dict[str, Any], SoftMoodPaceScore]) -> tuple[float, float, float, str, int]:
        item, soft = entry
        raw_score = item.get("score")
        try:
            base_score = float(raw_score) if raw_score is not None else 0.0
        except (TypeError, ValueError):
            base_score = 0.0
        normalized_base = max(0.0, min(100.0, base_score)) / 100.0
        blended = soft_weight * soft.score + base_weight * normalized_base
        title = str(item.get("title") or "").casefold()
        raw_id = item.get("id")
        try:
            item_id = int(raw_id) if raw_id is not None else 0
        except (TypeError, ValueError):
            item_id = 0
        return (-blended, -soft.score, -base_score, title, item_id)

    scored.sort(key=_sort_key)
    return [item for item, _ in scored]

