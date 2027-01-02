"""Shared canonical four-dimension review rubric normalization and validation helpers."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping
from typing import Any

VALID_REVIEW_DIMENSIONS: tuple[str, ...] = (
    "plot",
    "characters",
    "writing",
    "atmosphere",
)
VALID_REVIEW_DIMENSION_SET = frozenset(VALID_REVIEW_DIMENSIONS)
REVIEW_DIMENSION_LABELS: dict[str, str] = {
    "plot": "Plot",
    "characters": "Characters",
    "writing": "Writing",
    "atmosphere": "Atmosphere",
}

REVIEW_DIMENSIONS_TYPE_ERROR = (
    "review_dimensions must be an object mapping dimension keys "
    f"({', '.join(VALID_REVIEW_DIMENSIONS)}) to quarter-star ratings between 0.25 and 5, or null."
)
REVIEW_DIMENSIONS_KEY_ERROR = (
    "review_dimensions keys must be one of: "
    + ", ".join(VALID_REVIEW_DIMENSIONS)
    + "."
)
REVIEW_DIMENSIONS_SCORE_ERROR = (
    "Each review dimension rating must be in 0.25-star increments between 0.25 and 5, or null."
)

_NUMERIC_SCORE_RE = re.compile(r"^\d+(?:\.\d+)?$")


def _parse_quarter_star_score(value: Any, *, strict: bool) -> int | float | None:
    if value is None:
        return None
    if isinstance(value, bool):
        if strict:
            raise ValueError(REVIEW_DIMENSIONS_SCORE_ERROR)
        return None
    if isinstance(value, (int, float)):
        numeric = float(value)
    elif isinstance(value, str):
        trimmed = value.strip()
        if not trimmed:
            if strict:
                raise ValueError(REVIEW_DIMENSIONS_SCORE_ERROR)
            return None
        if not _NUMERIC_SCORE_RE.fullmatch(trimmed):
            if strict:
                raise ValueError(REVIEW_DIMENSIONS_SCORE_ERROR)
            return None
        numeric = float(trimmed)
    else:
        if strict:
            raise ValueError(REVIEW_DIMENSIONS_SCORE_ERROR)
        return None
    if not math.isfinite(numeric * 4):
        if strict:
            raise ValueError(REVIEW_DIMENSIONS_SCORE_ERROR)
        return None
    steps = round(numeric * 4.0)
    if not (1 <= steps <= 20 and abs(numeric * 4.0 - steps) < 1e-9):
        if strict:
            raise ValueError(REVIEW_DIMENSIONS_SCORE_ERROR)
        return None
    canonical = steps / 4.0
    return int(canonical) if canonical.is_integer() else canonical


def normalize_review_dimensions(value: Any) -> dict[str, int | float]:
    """Leniently normalize a review_dimensions mapping in deterministic key order."""
    if not isinstance(value, Mapping):
        return {}
    found: dict[str, int | float] = {}
    for raw_key, raw_score in value.items():
        if not isinstance(raw_key, str):
            continue
        cleaned_key = raw_key.strip().casefold()
        if cleaned_key not in VALID_REVIEW_DIMENSION_SET:
            continue
        score = _parse_quarter_star_score(raw_score, strict=False)
        if score is not None:
            found[cleaned_key] = score
    return {key: found[key] for key in VALID_REVIEW_DIMENSIONS if key in found}


def validate_review_dimensions_input(value: Any) -> dict[str, int | float]:
    """Strictly validate API input for review_dimensions (null or {} clears)."""
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise ValueError(REVIEW_DIMENSIONS_TYPE_ERROR)
    found: dict[str, int | float] = {}
    seen_keys: set[str] = set()
    for raw_key, raw_score in value.items():
        if not isinstance(raw_key, str):
            raise ValueError(REVIEW_DIMENSIONS_KEY_ERROR)
        cleaned_key = raw_key.strip().casefold()
        if not cleaned_key or cleaned_key not in VALID_REVIEW_DIMENSION_SET:
            raise ValueError(REVIEW_DIMENSIONS_KEY_ERROR)
        if cleaned_key in seen_keys:
            raise ValueError(f"Duplicate review dimension key: {cleaned_key}.")
        seen_keys.add(cleaned_key)
        score = _parse_quarter_star_score(raw_score, strict=True)
        if score is not None:
            found[cleaned_key] = score
    return {key: found[key] for key in VALID_REVIEW_DIMENSIONS if key in found}


def parse_stored_review_dimensions(raw: Any) -> dict[str, int | float]:
    """Parse JSON-encoded or mapping-like stored review dimensions into canonical order."""
    if raw is None:
        return {}
    if isinstance(raw, Mapping):
        return normalize_review_dimensions(raw)
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return {}
        try:
            parsed = json.loads(text)
        except Exception:
            return {}
        return normalize_review_dimensions(parsed)
    return {}


def serialize_review_dimensions_for_storage(value: Any) -> str | None:
    """Serialize normalized review dimensions to JSON object string, or None when empty."""
    normalized = parse_stored_review_dimensions(value)
    if not normalized:
        return None
    return json.dumps(normalized, ensure_ascii=False)


def merge_review_dimensions(*sources: Any) -> dict[str, int | float]:
    """Preserve primary review dimension scores and backfill unset keys from later sources."""
    merged: dict[str, int | float] = {}
    for source in sources:
        parsed = parse_stored_review_dimensions(source)
        for key in VALID_REVIEW_DIMENSIONS:
            if key not in merged and key in parsed:
                merged[key] = parsed[key]
    return {key: merged[key] for key in VALID_REVIEW_DIMENSIONS if key in merged}
