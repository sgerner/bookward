"""Normalize subject labels before they reach storage, embeddings, or readers."""

from __future__ import annotations

from collections.abc import Mapping
import html
import json
import re
import unicodedata
from functools import lru_cache

from .identity import _LATIN_FOLD_DICT, _PRE_NFKC_LATIN_MAP


_CLASSIFICATION_PREFIX = re.compile(r"^\s*\d{2,3}\.\d{1,3}\s+")
_SERIES_PREFIX = re.compile(r"^series\s*:\s*", re.IGNORECASE)
_NYT_PREFIX = re.compile(r"^nyt\s*:", re.IGNORECASE)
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


def _iter_raw_subjects(value: object) -> list[str]:
    if isinstance(value, str):
        try:
            decoded = json.loads(value)
        except (TypeError, ValueError):
            values: list[object] = [value]
        else:
            values = list(decoded) if isinstance(decoded, (list, tuple)) else [decoded]
    elif isinstance(value, (list, tuple, set)):
        values = list(value)
    else:
        return []

    cleaned: list[str] = []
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
        subject = unicodedata.normalize("NFKC", decoded_text)
        subject = _WHITESPACE.sub(" ", _HTML_TAG.sub(" ", subject)).strip(" \t\r\n,;|")
        if subject:
            cleaned.append(subject)
    return cleaned


def extract_series_subjects(value: object, limit: int | None = 4) -> list[str]:
    """Return cleaned series tag values extracted from raw `series:` subjects."""

    if limit is not None and limit <= 0:
        return []
    found: list[str] = []
    seen: set[str] = set()
    for subject in _iter_raw_subjects(value):
        if not _SERIES_PREFIX.match(subject):
            continue
        series_raw = _SERIES_PREFIX.sub("", subject).strip(" \t\r\n,;|_/-")
        series_clean = _WHITESPACE.sub(" ", series_raw.replace("_", " ")).strip()
        if not series_clean or len(series_clean) > 120:
            continue
        key = _subject_key(series_clean)
        if not key or len(key) < 2 or key in seen:
            continue
        seen.add(key)
        found.append(f"series:{series_clean}")
        if limit is not None and len(found) >= limit:
            break
    return found


def extract_classification_subjects(value: object) -> tuple[str | None, str | None]:
    """Extract (ddc, lcc) defaults from raw subject tags before system prefixes are stripped."""

    ddc: str | None = None
    lcc: str | None = None
    for subject in _iter_raw_subjects(value):
        lowered = subject.casefold()
        if ddc is None:
            if lowered.startswith("ddc:"):
                candidate = _WHITESPACE.sub(" ", subject[4:]).strip()
                if candidate:
                    ddc = candidate[:40]
            elif lowered.startswith("dewey:"):
                candidate = _WHITESPACE.sub(" ", subject[6:]).strip()
                if candidate:
                    ddc = candidate[:40]
            else:
                prefix_match = _CLASSIFICATION_PREFIX.match(subject)
                if prefix_match:
                    candidate = prefix_match.group(0).strip()
                    if candidate:
                        ddc = candidate[:40]
        if lcc is None and lowered.startswith("lcc:"):
            candidate = _WHITESPACE.sub(" ", subject[4:]).strip()
            if candidate:
                lcc = candidate[:60]
        if ddc is not None and lcc is not None:
            break
    return ddc, lcc


def _subject_key_uncached(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value).casefold()
    return " ".join(
        "".join(char if char.isalnum() else " " for char in normalized).split()
    )


@lru_cache(maxsize=4096)
def _cached_subject_key(value: str) -> str:
    return _subject_key_uncached(value)


def _subject_key(value: str) -> str:
    if type(value) is str and len(value) <= 512:
        return _cached_subject_key(value)
    return _subject_key_uncached(value)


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


_NONINFORMATIVE_SUBJECTS = NOISE_SUBJECTS | {
    "abridged",
    "audio",
    "audio book",
    "audio books",
    "audiobook",
    "audiobooks",
    "book",
    "books",
    "e book",
    "e books",
    "ebook",
    "ebooks",
    "fiction",
    "fiction general",
    "fiction literature",
    "general",
    "general fiction",
    "general non fiction",
    "general nonfiction",
    "hardcover",
    "juvenile fiction",
    "juvenile non fiction",
    "juvenile nonfiction",
    "large print",
    "large print books",
    "large type",
    "large type books",
    "literary",
    "literary collections",
    "literature",
    "mass market",
    "non fiction",
    "non fiction general",
    "nonfiction",
    "nonfiction general",
    "novel",
    "novels",
    "paperback",
    "trade paperback",
    "unabridged",
    "young adult fiction",
    "young adult non fiction",
    "young adult nonfiction",
}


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
    return bool(
        lowered.startswith(_SYSTEM_SUBJECT_PREFIXES)
        or _NYT_PREFIX.match(value)
        or _SERIES_PREFIX.match(value)
    )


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


def _normalize_subjects_uncached(value: object, limit: int | None = 8) -> list[str]:
    """Return concise topical labels, dropping catalog codes and list metadata."""

    if limit is not None and limit <= 0:
        return []

    subjects: list[str] = []
    seen: set[str] = set()
    for cleaned in _iter_raw_subjects(value):
        if _is_system_subject(cleaned):
            continue
        for segment in _split_subject_segments(cleaned):
            subject = _CLASSIFICATION_PREFIX.sub("", segment[:160].strip()).strip(" \t\r\n,;|")
            if not subject or len(subject) > 80 or _is_system_subject(subject):
                continue
            key = _subject_key(subject)
            if not key or key in _NOISE_SUBJECTS or key in seen:
                continue
            if len(key) < 2 or all(token.isdigit() for token in key.split()):
                continue
            seen.add(key)
            subjects.append(subject)
            if limit is not None and len(subjects) >= max(0, limit):
                return subjects
    return subjects


_UNIFIED_SUBJECT_CACHE_LIMIT = 12


@lru_cache(maxsize=32_768)
def _cached_normalize_subjects(
    value: str | tuple[str, ...], limit: int
) -> tuple[str, ...]:
    if type(value) is str:
        stripped = value.lstrip()
        if stripped.startswith("["):
            try:
                decoded = json.loads(stripped)
            except ValueError:
                decoded = None
            if type(decoded) is list and len(decoded) <= 128:
                total_chars = 0
                all_strings = True
                for subject in decoded:
                    if type(subject) is not str:
                        all_strings = False
                        break
                    total_chars += len(subject)
                    if total_chars > 4096:
                        all_strings = False
                        break
                if all_strings:
                    return _cached_normalize_subjects(tuple(decoded), limit)
    return tuple(_normalize_subjects_uncached(value, limit))


def normalize_subjects(value: object, limit: int | None = 8) -> list[str]:
    """Return concise topical labels, dropping catalog codes and list metadata."""

    if type(limit) is int and 0 < limit <= 64:
        cache_limit = max(_UNIFIED_SUBJECT_CACHE_LIMIT, limit)
        if type(value) is str and len(value) <= 4096:
            return list(_cached_normalize_subjects(value, cache_limit)[:limit])
        if type(value) in (list, tuple) and len(value) <= 128:
            total_chars = 0
            for subject in value:
                if type(subject) is not str:
                    return _normalize_subjects_uncached(value, limit)
                total_chars += len(subject)
                if total_chars > 4096:
                    return _normalize_subjects_uncached(value, limit)
            return list(_cached_normalize_subjects(tuple(value), cache_limit)[:limit])
    return _normalize_subjects_uncached(value, limit)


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


def subject_feature_key(value: object, *, legacy_marks: bool = False) -> str:
    text = str(value or "")
    if legacy_marks:
        normalized = unicodedata.normalize("NFKD", text).casefold()
        chars = [char if char.isalnum() else " " for char in normalized]
        return " ".join("".join(chars).split())
    if text.isascii():
        chars = [char if char.isalnum() else " " for char in text.lower()]
        return " ".join("".join(chars).split())
    normalized = unicodedata.normalize(
        "NFKD", text.translate(_PRE_NFKC_LATIN_MAP)
    ).casefold()
    without_marks = "".join(
        _LATIN_FOLD_DICT.get(ord(char), char)
        for char in normalized
        if unicodedata.category(char) != "Mn"
    )
    chars = [char if char.isalnum() else " " for char in without_marks]
    return " ".join("".join(chars).split())


def preference_subjects(
    value: object, *, limit: int = 8, legacy_marks: bool = False
) -> dict[str, str]:
    """Map distinct topical features to their catalog labels, excluding format noise."""
    labels: dict[str, str] = {}
    for subject in normalize_subjects(value, limit=12):
        key = subject_feature_key(subject, legacy_marks=legacy_marks)
        if len(key) < 3 or key in _NONINFORMATIVE_SUBJECTS:
            continue
        labels.setdefault(key, subject)
        if len(labels) >= limit:
            break
    return labels
