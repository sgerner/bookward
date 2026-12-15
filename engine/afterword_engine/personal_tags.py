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
