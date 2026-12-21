"""Shared canonical mood and pace normalization and validation helpers."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any

VALID_PACES: tuple[str, ...] = ("slow", "medium", "fast")
VALID_PACE_SET = frozenset(VALID_PACES)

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
