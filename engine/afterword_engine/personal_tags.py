"""Shared personal tag normalization helpers for reads, candidates, and imports."""

from __future__ import annotations

import json
import re
from typing import Any

MAX_PERSONAL_TAGS = 20
MAX_PERSONAL_TAG_LENGTH = 40
PERSONAL_TAGS_TYPE_ERROR = "Personal tags must be a list of strings."
PERSONAL_TAGS_COUNT_ERROR = f"Use {MAX_PERSONAL_TAGS} personal tags or fewer per book."
PERSONAL_TAG_LENGTH_ERROR = (
    f"Each personal tag must be {MAX_PERSONAL_TAG_LENGTH} characters or fewer."
)


def normalize_personal_tags(values: Any) -> list[str]:
    """Trim, collapse spaces, case-insensitively dedupe, and cap stored personal tags."""
    if not isinstance(values, (list, tuple)):
        return []
    normalized: list[str] = []
    seen: set[str] = set()
    for item in values:
        if not isinstance(item, str):
            continue
        cleaned = re.sub(r"\s+", " ", item).strip()
        if not cleaned:
            continue
        if len(cleaned) > MAX_PERSONAL_TAG_LENGTH:
            cleaned = cleaned[:MAX_PERSONAL_TAG_LENGTH].rstrip()
            if not cleaned:
                continue
        key = cleaned.casefold()
        if key in seen:
            continue
        seen.add(key)
        normalized.append(cleaned)
        if len(normalized) >= MAX_PERSONAL_TAGS:
            break
    return normalized


def normalize_single_personal_tag(value: Any) -> str:
    """Trim and collapse whitespace on a single personal tag string."""
    if not isinstance(value, str):
        return ""
    return re.sub(r"\s+", " ", value).strip()


def replace_personal_tag(
    values: Any,
    from_tag: str,
    to_tag: str,
) -> tuple[list[str], bool]:
    """Replace from_tag (and any case-variant of to_tag) with to_tag, deduped and capped."""
    current = parse_stored_personal_tags(values)
    from_key = normalize_single_personal_tag(from_tag).casefold()
    cleaned_to = normalize_single_personal_tag(to_tag)
    if not from_key or not cleaned_to:
        return current, False
    to_key = cleaned_to.casefold()
    replaced_raw: list[str] = []
    matched = False
    for existing in current:
        existing_key = existing.casefold()
        if existing_key == from_key:
            replaced_raw.append(cleaned_to)
            matched = True
        elif existing_key == to_key and existing != cleaned_to:
            replaced_raw.append(cleaned_to)
            matched = True
        else:
            replaced_raw.append(existing)
    if not matched:
        return current, False
    normalized = normalize_personal_tags(replaced_raw)
    return normalized, normalized != current


def remove_personal_tag(values: Any, target_tag: str) -> tuple[list[str], bool]:
    """Remove target_tag case-insensitively from a stored personal tag list."""
    current = parse_stored_personal_tags(values)
    target_key = normalize_single_personal_tag(target_tag).casefold()
    if not target_key:
        return current, False
    filtered = [tag for tag in current if tag.casefold() != target_key]
    return filtered, len(filtered) != len(current)


def parse_stored_personal_tags(raw: Any) -> list[str]:
    """Parse JSON-encoded or list-like stored personal tags and normalize them."""
    if raw is None:
        return []
    if isinstance(raw, (list, tuple)):
        return normalize_personal_tags(raw)
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return []
        try:
            parsed = json.loads(text)
        except Exception:
            return []
        return normalize_personal_tags(parsed)
    return []
