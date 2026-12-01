"""Normalize subject labels before they reach storage, embeddings, or readers."""

from __future__ import annotations

from collections.abc import Mapping
import html
import json
import re
import unicodedata


_CLASSIFICATION_PREFIX = re.compile(r"^\s*\d{2,3}\.\d{1,3}\s+")
_WHITESPACE = re.compile(r"\s+")
_HTML_TAG = re.compile(r"<[^>]*>")
_SPACED_SLASH = re.compile(r"\s+/\s+")
_NUMERIC_RATIO = re.compile(r"^\d+(?:/\d+)+$")
_DIGIT_SLASH = re.compile(r"\d/\d")
_UPPER_INITIALISM_SLASH = re.compile(r"^[A-Z0-9]{1,4}(?:/[A-Z0-9]{1,4})+$")
_SYSTEM_SUBJECT_PREFIXES = (
    "nyt:",
    "collection:",
    "collectionid:",
    "ia:",
    "internetarchive:",
    "openlibrary:",
    "lcc:",
    "ddc:",
    "dewey:",
    "oclc:",
    "isbn:",
    "asin:",
    "urn:",
    "http://",
    "https://",
)


def _subject_key(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value).casefold()
    return " ".join(
        "".join(char if char.isalnum() else " " for char in normalized).split()
    )


_RAW_NOISE_SUBJECTS = (
    # General category filler
    "general",
    # Curated/staff list labels & generic bestseller tags
    "new york times bestseller",
    "new york times best seller",
    "nyt bestseller",
    "nyt best seller",
    "bestseller",
    "best seller",
    "bestsellers",
    "best sellers",
    "open library staff picks",
    "staff picks",
    # Internet Archive / Open Library lending, accessibility & system flags
    "accessible book",
    "books for people with print disabilities",
    "books to borrow",
    "borrowable",
    "daisy",
    "in library",
    "internet archive",
    "internet archive wishlist",
    "large print",
    "large print books",
    "large type",
    "large type books",
    "lending library",
    "open library",
    "overdrive",
    "people with print disabilities",
    "print disabled",
    "printdisabled",
    "protected daisy",
    "readable",
    "readable book",
    # New York Times bestseller chart names
    "Advice, How-To & Miscellaneous",
    "Advice How-To and Miscellaneous",
    "Audio Fiction",
    "Audio Non-Fiction",
    "Audio Nonfiction",
    "Children's Middle Grade E-Book",
    "Children's Middle Grade Hardcover",
    "Children's Middle Grade Paperback",
    "Childrens Middle Grade E-Book",
    "Childrens Middle Grade Hardcover",
    "Childrens Middle Grade Paperback",
    "Combined Print & E-Book Fiction",
    "Combined Print & E-Book Nonfiction",
    "Combined Print and E-Book Fiction",
    "Combined Print and E-Book Nonfiction",
    "E-Book Fiction",
    "E-Book Non-Fiction",
    "E-Book Nonfiction",
    "Hardcover Advice",
    "Hardcover Advice & Misc.",
    "Hardcover Business Books",
    "Hardcover Fiction",
    "Hardcover Graphic Books",
    "Hardcover Non-Fiction",
    "Hardcover Nonfiction",
    "Hardcover Political Books",
    "Mass Market Monthly",
    "Mass Market Paperback",
    "Paperback Advice",
    "Paperback Advice & Misc.",
    "Paperback Business Books",
    "Paperback Graphic Books",
    "Paperback Non-Fiction",
    "Paperback Nonfiction",
    "Paperback Trade Fiction",
    "Trade Fiction Paperback",
    "Young Adult E-Book",
    "Young Adult Hardcover",
    "Young Adult Paperback",
    "Young Adult Paperback Monthly",
)
NOISE_SUBJECTS: frozenset[str] = frozenset(
    _subject_key(label) for label in _RAW_NOISE_SUBJECTS
)
_NOISE_SUBJECTS = NOISE_SUBJECTS


def _decode_html_entities(value: str) -> str:
    text = value
    for _ in range(2):
        if "&" not in text:
            break
        decoded = html.unescape(text)
        if decoded == text:
            break
        text = decoded
    return text


def _is_system_subject(value: str) -> bool:
    lowered = value.casefold()
    return lowered.startswith(_SYSTEM_SUBJECT_PREFIXES)


def _normalize_bisac_segment_case(segment: str) -> str:
    letters = [char for char in segment if char.isalpha()]
    if len(letters) > 4 and all(char.isupper() for char in letters):
        return segment[:1].upper() + segment[1:].lower()
    return segment


def _split_unspaced_slashes(segment: str) -> list[str]:
    if "/" not in segment:
        return [segment]
    stripped = segment.strip()
    if (
        _NUMERIC_RATIO.fullmatch(stripped)
        or _DIGIT_SLASH.search(stripped)
        or _UPPER_INITIALISM_SLASH.fullmatch(stripped)
    ):
        return [segment]
    parts = [part.strip(" \t\r\n,;|") for part in stripped.split("/")]
    non_empty = [part for part in parts if part]
    if len(non_empty) <= 1 or any(len(part) < 2 for part in non_empty):
        return [segment]
    return non_empty


def _split_subject_segments(subject: str) -> list[str]:
    if "/" not in subject:
        return [subject]
    coarse_parts = (
        [part.strip(" \t\r\n,;|") for part in _SPACED_SLASH.split(subject)]
        if _SPACED_SLASH.search(subject)
        else [subject]
    )
    segments: list[str] = []
    for coarse in coarse_parts:
        if not coarse:
            continue
        segments.extend(_split_unspaced_slashes(coarse))
    if len(segments) > 1:
        return [_normalize_bisac_segment_case(seg) for seg in segments if seg]
    return segments


def normalize_subjects(value: object, limit: int = 8) -> list[str]:
    """Return concise topical labels, dropping catalog codes and list metadata."""

    if limit <= 0:
        return []

    if isinstance(value, str):
        try:
            decoded = json.loads(value)
        except (TypeError, ValueError):
            values = [value]
        else:
            values = decoded if isinstance(decoded, (list, tuple)) else [decoded]
    elif isinstance(value, (list, tuple)):
        values = list(value)
    else:
        return []

    subjects: list[str] = []
    seen: set[str] = set()
    for raw in values:
        if isinstance(raw, dict):
            raw = (
                raw.get("name")
                or raw.get("subject")
                or raw.get("value")
                or raw.get("@value")
                or raw.get("term")
                or raw.get("label")
                or raw.get("text")
                or ""
            )
        decoded_text = _decode_html_entities(str(raw or ""))
        cleaned = unicodedata.normalize("NFKC", decoded_text)
        cleaned = _WHITESPACE.sub(" ", _HTML_TAG.sub(" ", cleaned)).strip(" \t\r\n,;|")
        while cleaned:
            if _is_system_subject(cleaned):
                cleaned = ""
                break
            next_cleaned = _CLASSIFICATION_PREFIX.sub("", cleaned).strip(" \t\r\n,;|")
            if next_cleaned == cleaned:
                break
            cleaned = next_cleaned
        if not cleaned:
            continue
        for segment in _split_subject_segments(cleaned):
            subject = segment[:160].strip(" \t\r\n,;|")
            while subject:
                if _is_system_subject(subject):
                    subject = ""
                    break
                next_subject = _CLASSIFICATION_PREFIX.sub("", subject).strip(" \t\r\n,;|")
                if next_subject == subject:
                    break
                subject = next_subject
            if not subject or len(subject) > 80 or _is_system_subject(subject):
                continue
            key = _subject_key(subject)
            if not key or key in _NOISE_SUBJECTS or key in seen:
                continue
            if len(key) < 2 or all(token.isdigit() for token in key.split()):
                continue
            seen.add(key)
            subjects.append(subject)
            if len(subjects) >= max(0, limit):
                return subjects
    return subjects


def _sentence_case_if_lower(value: str) -> str:
    if value and value == value.lower() and any(ch.isalpha() for ch in value):
        return value[:1].upper() + value[1:]
    return value


def subject_display_map(value: object, limit: int = 8) -> dict[str, str]:
    """Map normalized subject keys to display-cased subject labels."""

    mapping: dict[str, str] = {}
    for subject in normalize_subjects(value, limit=limit):
        key = _subject_key(subject)
        if key and key not in mapping:
            mapping[key] = _sentence_case_if_lower(subject)
    return mapping


def resolve_subject_label(
    raw_subject: str,
    subject_labels: Mapping[str, str] | None = None,
) -> str:
    """Resolve a display-cased subject label without falling back to lowercase."""

    cleaned = _WHITESPACE.sub(
        " ",
        _HTML_TAG.sub(
            " ",
            unicodedata.normalize("NFKC", _decode_html_entities(str(raw_subject or ""))),
        ),
    ).strip()
    if not cleaned:
        return ""
    key = _subject_key(cleaned)
    if subject_labels and key in subject_labels:
        return subject_labels[key]
    return _sentence_case_if_lower(cleaned)
