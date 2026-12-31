"""Shared zero-dependency publisher and imprint normalization and validation helpers."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

MAX_PUBLISHER_LENGTH = 300
MAX_IMPRINT_LENGTH = 300

PUBLISHER_TYPE_ERROR = "publisher must be a string or null."
PUBLISHER_LENGTH_ERROR = (
    f"publisher must be {MAX_PUBLISHER_LENGTH} characters or fewer."
)
IMPRINT_TYPE_ERROR = "imprint must be a string or null."
IMPRINT_LENGTH_ERROR = f"imprint must be {MAX_IMPRINT_LENGTH} characters or fewer."

CSV_PUBLISHER_HEADERS: tuple[str, ...] = (
    "publisher",
    "pub",
    "publishing house",
    "publishing_house",
    "press",
)
CSV_IMPRINT_HEADERS: tuple[str, ...] = (
    "imprint",
    "publisher imprint",
    "publisher_imprint",
)

_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _normalized_row_map(row_map: Mapping[str, str]) -> dict[str, str]:
    normalized: dict[str, str] = {}
    for key, value in row_map.items():
        clean_key = " ".join(str(key or "").strip().casefold().split())
        if clean_key and clean_key not in normalized:
            normalized[clean_key] = str(value or "")
    return normalized


def _clean_text(value: str) -> str:
    stripped = _CONTROL_CHAR_RE.sub("", value)
    return " ".join(stripped.strip().split())


def normalize_publisher(value: Any) -> str | None:
    """Leniently normalize a publisher name to a single trimmed line."""
    if value is None or isinstance(value, bool):
        return None
    if not isinstance(value, str):
        return None
    cleaned = _clean_text(value)
    if not cleaned:
        return None
    if len(cleaned) > MAX_PUBLISHER_LENGTH:
        cleaned = cleaned[:MAX_PUBLISHER_LENGTH].rstrip()
    return cleaned or None


def validate_publisher_input(value: Any) -> str | None:
    """Strictly validate API input for publisher (null or blank clears)."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, str):
        raise ValueError(PUBLISHER_TYPE_ERROR)
    cleaned = _clean_text(value)
    if not cleaned:
        return None
    if len(cleaned) > MAX_PUBLISHER_LENGTH:
        raise ValueError(PUBLISHER_LENGTH_ERROR)
    return cleaned


def normalize_imprint(value: Any) -> str | None:
    """Leniently normalize an imprint name to a single trimmed line."""
    if value is None or isinstance(value, bool):
        return None
    if not isinstance(value, str):
        return None
    cleaned = _clean_text(value)
    if not cleaned:
        return None
    if len(cleaned) > MAX_IMPRINT_LENGTH:
        cleaned = cleaned[:MAX_IMPRINT_LENGTH].rstrip()
    return cleaned or None


def validate_imprint_input(value: Any) -> str | None:
    """Strictly validate API input for imprint (null or blank clears)."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, str):
        raise ValueError(IMPRINT_TYPE_ERROR)
    cleaned = _clean_text(value)
    if not cleaned:
        return None
    if len(cleaned) > MAX_IMPRINT_LENGTH:
        raise ValueError(IMPRINT_LENGTH_ERROR)
    return cleaned


def parse_csv_publisher(row_map: Mapping[str, str]) -> str | None:
    """Extract normalized publisher from a CSV row mapping."""
    normalized = _normalized_row_map(row_map)
    for header in CSV_PUBLISHER_HEADERS:
        raw = normalized.get(header)
        if raw and raw.strip():
            parsed = normalize_publisher(raw)
            if parsed:
                return parsed
    return None


def parse_csv_imprint(row_map: Mapping[str, str]) -> str | None:
    """Extract normalized imprint from a CSV row mapping."""
    normalized = _normalized_row_map(row_map)
    for header in CSV_IMPRINT_HEADERS:
        raw = normalized.get(header)
        if raw and raw.strip():
            parsed = normalize_imprint(raw)
            if parsed:
                return parsed
    return None
