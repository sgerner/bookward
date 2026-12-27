"""Validation, normalization, and formatting helpers for per-book quotes."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from typing import Any

MAX_BOOK_QUOTE_TEXT_LENGTH = 5_000
MAX_BOOK_QUOTE_NOTE_LENGTH = 2_000
MAX_BOOK_QUOTE_LOCATION_LENGTH = 64
MAX_BOOK_QUOTE_TAGS = 12
MAX_BOOK_QUOTE_TAG_LENGTH = 40
MAX_ENTITY_NOTE_LENGTH = 4_000
ALLOWED_ENTITY_NOTE_TYPES: tuple[str, ...] = (
    "author",
    "series",
    "narrator",
    "translator",
)
_ALLOWED_ENTITY_NOTE_TYPE_SET = frozenset(ALLOWED_ENTITY_NOTE_TYPES)

ALLOWED_BOOK_QUOTE_LOCATION_TYPES: tuple[str, ...] = (
    "page",
    "chapter",
    "percent",
)
_ALLOWED_LOCATION_TYPE_SET = frozenset(ALLOWED_BOOK_QUOTE_LOCATION_TYPES)

ALLOWED_QUOTE_REVIEW_STATES: tuple[str, ...] = (
    "active",
    "mastered",
    "archived",
)
_ALLOWED_QUOTE_REVIEW_STATE_SET = frozenset(ALLOWED_QUOTE_REVIEW_STATES)

ALLOWED_QUOTE_REVIEW_STATE_FILTERS: tuple[str, ...] = (
    "all",
    "active",
    "mastered",
    "archived",
    "retired",
)
_ALLOWED_QUOTE_REVIEW_STATE_FILTER_SET = frozenset(ALLOWED_QUOTE_REVIEW_STATE_FILTERS)

ALLOWED_QUOTE_REVIEW_ACTIONS: tuple[str, ...] = (
    "soon",
    "later",
    "someday",
    "master",
    "archive",
)
_ALLOWED_QUOTE_REVIEW_ACTION_SET = frozenset(ALLOWED_QUOTE_REVIEW_ACTIONS)

MAX_QUOTE_REVIEW_INTERVAL_DAYS = 365
QUOTE_REVIEW_STATE_MESSAGE = (
    "Review state must be one of: active, mastered, or archived."
)
QUOTE_REVIEW_STATE_FILTER_MESSAGE = (
    "review_state must be one of: all, active, mastered, archived, or retired."
)
QUOTE_REVIEW_ACTION_MESSAGE = (
    "Review action must be one of: soon, later, someday, master, or archive."
)

_PAGE_RANGE_RE = re.compile(r"^([1-9]\d*)(?:\s*[-–]\s*([1-9]\d*))?$")
_PERCENT_RE = re.compile(r"^(\d+(?:\.\d+)?)\s*%?$")

QUOTE_TEXT_REQUIRED_MESSAGE = "Enter a quote before saving."
QUOTE_TEXT_TYPE_MESSAGE = "Quote text must be a string."
QUOTE_TEXT_LENGTH_MESSAGE = (
    f"Quote text must be {MAX_BOOK_QUOTE_TEXT_LENGTH:,} characters or fewer."
)
QUOTE_NOTE_TYPE_MESSAGE = "Quote note must be a string or null."
QUOTE_NOTE_LENGTH_MESSAGE = (
    f"Quote note must be {MAX_BOOK_QUOTE_NOTE_LENGTH:,} characters or fewer."
)
QUOTE_LOCATION_TYPE_MESSAGE = (
    "Location type must be one of: page, chapter, or percent."
)
QUOTE_LOCATION_VALUE_TYPE_MESSAGE = "Location value must be a string or null."
QUOTE_LOCATION_VALUE_REQUIRED_MESSAGE = (
    "Enter a location value when a location type is selected."
)
QUOTE_LOCATION_TYPE_REQUIRED_MESSAGE = (
    "Choose a location type (page, chapter, or percent) when entering a location."
)
QUOTE_LOCATION_LENGTH_MESSAGE = (
    f"Location value must be {MAX_BOOK_QUOTE_LOCATION_LENGTH} characters or fewer."
)
QUOTE_PAGE_INVALID_MESSAGE = (
    "Page location must be a positive page number or range (for example, 42 or 42-45)."
)
QUOTE_PERCENT_INVALID_MESSAGE = (
    "Percent location must be a number between 0 and 100."
)
QUOTE_TAGS_TYPE_MESSAGE = "Quote theme tags must be a list of strings."
QUOTE_TAGS_COUNT_MESSAGE = (
    f"Use {MAX_BOOK_QUOTE_TAGS} theme tags or fewer per quote."
)
QUOTE_TAG_LENGTH_MESSAGE = (
    f"Each theme tag must be {MAX_BOOK_QUOTE_TAG_LENGTH} characters or fewer."
)
ENTITY_NOTE_TYPE_MESSAGE = (
    "Entity type must be 'author', 'series', 'narrator', or 'translator'."
)
ENTITY_NOTE_TEXT_TYPE_MESSAGE = "Note must be a string or null."
ENTITY_NOTE_LENGTH_MESSAGE = (
    f"Note must be {MAX_ENTITY_NOTE_LENGTH:,} characters or fewer."
)


def normalize_quote_text(value: str) -> str:
    """Normalize line endings and trim surrounding whitespace."""
    return value.replace("\r\n", "\n").replace("\r", "\n").strip()


def validate_quote_text(raw: Any) -> str:
    """Validate and normalize quote text (1..5000 chars)."""
    if not isinstance(raw, str):
        raise ValueError(QUOTE_TEXT_TYPE_MESSAGE)
    normalized = normalize_quote_text(raw)
    if not normalized:
        raise ValueError(QUOTE_TEXT_REQUIRED_MESSAGE)
    if len(normalized) > MAX_BOOK_QUOTE_TEXT_LENGTH:
        raise ValueError(QUOTE_TEXT_LENGTH_MESSAGE)
    return normalized


def validate_quote_note(raw: Any) -> str:
    """Validate and normalize optional reflection note (0..2000 chars)."""
    if raw is None:
        return ""
    if not isinstance(raw, str):
        raise ValueError(QUOTE_NOTE_TYPE_MESSAGE)
    normalized = normalize_quote_text(raw)
    if len(normalized) > MAX_BOOK_QUOTE_NOTE_LENGTH:
        raise ValueError(QUOTE_NOTE_LENGTH_MESSAGE)
    return normalized


def validate_quote_location(
    raw_type: Any,
    raw_value: Any,
) -> tuple[str | None, str | None]:
    """Validate and normalize optional (location_type, location_value) pair."""
    if raw_type is None:
        loc_type: str | None = None
    elif isinstance(raw_type, str):
        cleaned_type = raw_type.strip().casefold()
        if not cleaned_type:
            loc_type = None
        elif cleaned_type in _ALLOWED_LOCATION_TYPE_SET:
            loc_type = cleaned_type
        else:
            raise ValueError(QUOTE_LOCATION_TYPE_MESSAGE)
    else:
        raise ValueError(QUOTE_LOCATION_TYPE_MESSAGE)

    if raw_value is None:
        loc_value: str | None = None
    elif isinstance(raw_value, str):
        cleaned_value = normalize_quote_text(raw_value)
        loc_value = cleaned_value or None
    else:
        raise ValueError(QUOTE_LOCATION_VALUE_TYPE_MESSAGE)

    if loc_type is None and loc_value is None:
        return None, None
    if loc_type is None and loc_value is not None:
        raise ValueError(QUOTE_LOCATION_TYPE_REQUIRED_MESSAGE)
    if loc_type is not None and loc_value is None:
        raise ValueError(QUOTE_LOCATION_VALUE_REQUIRED_MESSAGE)

    assert loc_type is not None and loc_value is not None
    if len(loc_value) > MAX_BOOK_QUOTE_LOCATION_LENGTH:
        raise ValueError(QUOTE_LOCATION_LENGTH_MESSAGE)

    if loc_type == "page":
        match = _PAGE_RANGE_RE.match(loc_value)
        if not match:
            raise ValueError(QUOTE_PAGE_INVALID_MESSAGE)
        start_page = int(match.group(1))
        end_str = match.group(2)
        if end_str is not None:
            end_page = int(end_str)
            if end_page < start_page:
                raise ValueError(QUOTE_PAGE_INVALID_MESSAGE)
            loc_value = f"{start_page}-{end_page}"
        else:
            loc_value = str(start_page)
    elif loc_type == "percent":
        match = _PERCENT_RE.match(loc_value)
        if not match:
            raise ValueError(QUOTE_PERCENT_INVALID_MESSAGE)
        pct = float(match.group(1))
        if pct < 0 or pct > 100:
            raise ValueError(QUOTE_PERCENT_INVALID_MESSAGE)
        loc_value = str(int(pct)) if pct.is_integer() else f"{pct:g}"

    return loc_type, loc_value


def format_quote_location(
    location_type: str | None,
    location_value: str | None,
) -> str:
    """Format a compact location label such as 'p. 42', 'Ch. 3', or '45%'."""
    if not location_type or not location_value:
        return ""
    if location_type == "page":
        prefix = "pp." if "-" in location_value else "p."
        return f"{prefix} {location_value}"
    if location_type == "chapter":
        return f"Ch. {location_value}"
    if location_type == "percent":
        return f"{location_value}%"
    return location_value


def format_quotes_for_csv(quotes: Iterable[Mapping[str, Any]]) -> str:
    """Format a book's quotes into a single readable string for CSV export."""
    parts: list[str] = []
    for quote in quotes:
        text = str(quote.get("quote_text") or "").strip()
        if not text:
            continue
        loc = format_quote_location(
            quote.get("location_type"),
            quote.get("location_value"),
        )
        note = str(quote.get("note") or "").strip()
        entry = text
        if loc:
            entry = f"[{loc}] {entry}"
        if note:
            entry = f"{entry} — {note}"
        parts.append(entry)
    return " | ".join(parts)


def escape_like_pattern(term: str) -> str:
    """Escape SQLite LIKE wildcards ('%', '_', '\\') for safe substring search."""
    return (
        term.replace("\\", "\\\\")
        .replace("%", "\\%")
        .replace("_", "\\_")
    )


def normalize_quote_tag(raw: Any) -> str:
    """Trim, collapse internal whitespace, and lowercase a single theme tag."""
    if not isinstance(raw, str):
        return ""
    return re.sub(r"\s+", " ", raw).strip().casefold()


def validate_quote_tags(raw: Any) -> list[str]:
    """Validate and normalize quote theme tags into a deduplicated lowercase list."""
    if raw is None:
        return []
    if not isinstance(raw, (list, tuple)):
        raise ValueError(QUOTE_TAGS_TYPE_MESSAGE)
    normalized: list[str] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, str):
            raise ValueError(QUOTE_TAGS_TYPE_MESSAGE)
        cleaned = normalize_quote_tag(item)
        if not cleaned:
            continue
        if len(cleaned) > MAX_BOOK_QUOTE_TAG_LENGTH:
            raise ValueError(QUOTE_TAG_LENGTH_MESSAGE)
        if cleaned in seen:
            continue
        seen.add(cleaned)
        normalized.append(cleaned)
        if len(normalized) > MAX_BOOK_QUOTE_TAGS:
            raise ValueError(QUOTE_TAGS_COUNT_MESSAGE)
    return normalized


def parse_stored_quote_tags(raw: Any) -> list[str]:
    """Parse JSON-encoded or list-like stored quote theme tags safely."""
    if raw is None:
        return []
    values: Any
    if isinstance(raw, (list, tuple)):
        values = raw
    elif isinstance(raw, str):
        text = raw.strip()
        if not text:
            return []
        try:
            values = json.loads(text)
        except Exception:
            return []
        if not isinstance(values, (list, tuple)):
            return []
    else:
        return []
    normalized: list[str] = []
    seen: set[str] = set()
    for item in values:
        if not isinstance(item, str):
            continue
        cleaned = normalize_quote_tag(item)
        if not cleaned:
            continue
        if len(cleaned) > MAX_BOOK_QUOTE_TAG_LENGTH:
            cleaned = cleaned[:MAX_BOOK_QUOTE_TAG_LENGTH].rstrip()
            if not cleaned:
                continue
        if cleaned in seen:
            continue
        seen.add(cleaned)
        normalized.append(cleaned)
        if len(normalized) >= MAX_BOOK_QUOTE_TAGS:
            break
    return normalized


def validate_entity_type(raw: Any) -> str:
    """Validate entity note type ('author' or 'series')."""
    if not isinstance(raw, str):
        raise ValueError(ENTITY_NOTE_TYPE_MESSAGE)
    cleaned = raw.strip().casefold()
    if cleaned not in _ALLOWED_ENTITY_NOTE_TYPE_SET:
        raise ValueError(ENTITY_NOTE_TYPE_MESSAGE)
    return cleaned


def validate_entity_note(raw: Any) -> str:
    """Validate and normalize a personal note for an author or series."""
    if raw is None:
        return ""
    if not isinstance(raw, str):
        raise ValueError(ENTITY_NOTE_TEXT_TYPE_MESSAGE)
    normalized = normalize_quote_text(raw)
    if len(normalized) > MAX_ENTITY_NOTE_LENGTH:
        raise ValueError(ENTITY_NOTE_LENGTH_MESSAGE)
    return normalized


def validate_quote_review_state(raw: Any) -> str:
    """Validate a quote review state ('active', 'mastered', or 'archived')."""
    if not isinstance(raw, str):
        raise ValueError(QUOTE_REVIEW_STATE_MESSAGE)
    cleaned = raw.strip().casefold()
    if cleaned not in _ALLOWED_QUOTE_REVIEW_STATE_SET:
        raise ValueError(QUOTE_REVIEW_STATE_MESSAGE)
    return cleaned


def validate_quote_review_state_filter(raw: Any) -> str:
    """Validate an optional quote list review_state filter.

    Returns ``""`` when empty or ``"all"``, otherwise one of
    ``"active"``, ``"mastered"``, ``"archived"``, or ``"retired"``.
    """
    if raw is None:
        return ""
    if not isinstance(raw, str):
        raise ValueError(QUOTE_REVIEW_STATE_FILTER_MESSAGE)
    cleaned = raw.strip().casefold()
    if not cleaned or cleaned == "all":
        return ""
    if cleaned not in _ALLOWED_QUOTE_REVIEW_STATE_FILTER_SET:
        raise ValueError(QUOTE_REVIEW_STATE_FILTER_MESSAGE)
    return cleaned


def validate_quote_review_action(raw: Any) -> str:
    """Validate a quote resurfacing feedback action."""
    if not isinstance(raw, str):
        raise ValueError(QUOTE_REVIEW_ACTION_MESSAGE)
    cleaned = raw.strip().casefold()
    if cleaned not in _ALLOWED_QUOTE_REVIEW_ACTION_SET:
        raise ValueError(QUOTE_REVIEW_ACTION_MESSAGE)
    return cleaned


def compute_next_quote_review_interval_days(
    current_interval_days: int,
    action: str,
) -> int:
    """Deterministically compute the next review interval in days.

    - ``soon``: resets to a short 1-day interval.
    - ``later``: starts at 3 days, then doubles (bounded by 365 days).
    - ``someday``: jumps to at least 14 days, then triples (bounded by 365 days).
    """
    validated_action = validate_quote_review_action(action)
    current = max(0, int(current_interval_days))
    if validated_action == "soon":
        return 1
    if validated_action == "later":
        if current < 3:
            return 3
        return min(MAX_QUOTE_REVIEW_INTERVAL_DAYS, max(current + 1, current * 2))
    if validated_action == "someday":
        return min(MAX_QUOTE_REVIEW_INTERVAL_DAYS, max(14, current * 3))
    return current
