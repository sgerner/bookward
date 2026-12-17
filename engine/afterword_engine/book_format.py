"""Shared book format and CSV ownership normalization helpers."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

VALID_BOOK_FORMATS = frozenset({"print", "ebook", "audiobook"})

_AUDIOBOOK_FORMAT_TOKENS = frozenset(
    {
        "audiobook",
        "audio",
        "audio book",
        "audible",
        "audible audio",
        "audio cd",
        "audiocd",
        "mp3",
        "mp3 cd",
        "m4b",
        "m4a",
        "flac",
        "aac",
        "ogg",
        "cd",
        "cassette",
        "spoken word",
        "playaway",
        "overdrive mp3",
        "libro.fm",
        "librofm",
        "digital audio",
    }
)

_EBOOK_FORMAT_TOKENS = frozenset(
    {
        "ebook",
        "e-book",
        "e book",
        "digital",
        "kindle",
        "kindle edition",
        "epub",
        "mobi",
        "azw",
        "azw3",
        "kfx",
        "pdf",
        "djvu",
        "fb2",
        "lit",
        "cbz",
        "cbr",
        "nook",
        "kobo",
        "apple books",
        "ibooks",
        "google play",
        "google play books",
        "scribd",
        "electronic",
        "electronic resource",
        "overdrive read",
    }
)

_PRINT_FORMAT_TOKENS = frozenset(
    {
        "print",
        "paperback",
        "hardcover",
        "hardback",
        "mass market",
        "mass market paperback",
        "trade paperback",
        "board book",
        "leather bound",
        "leatherbound",
        "library binding",
        "spiral-bound",
        "spiral bound",
        "pamphlet",
        "chapbook",
        "physical",
        "book",
        "softcover",
        "cloth",
        "box set",
        "boxed set",
        "large print",
        "flexibound",
        "pocket",
        "pocket paperback",
        "printed",
        "physical book",
        "print book",
    }
)

_TRUTHY_OWNED_VALUES = frozenset({"1", "true", "yes", "y", "t", "owned", "x"})
_FALSY_OWNED_VALUES = frozenset({"0", "false", "no", "n", "f", "none", ""})

CSV_OWNED_COPY_COUNT_HEADERS: tuple[str, ...] = ("owned copies", "owned_copies")
CSV_OWNED_BOOL_HEADERS: tuple[str, ...] = (
    "owned?",
    "owned",
    "is_owned",
    "is owned",
    "own",
    "i own",
    "owned_book",
    "owned book",
    "#owned",
)
CSV_BOOK_FORMAT_HEADERS: tuple[str, ...] = (
    "binding",
    "format",
    "reading format",
    "reading_format",
    "book_format",
    "book format",
    "formats",
    "#format",
)


def _classify_single_book_format_token(token: str) -> str | None:
    cleaned = " ".join(token.strip().casefold().split())
    if not cleaned:
        return None
    if cleaned in VALID_BOOK_FORMATS:
        return cleaned
    if cleaned in _AUDIOBOOK_FORMAT_TOKENS:
        return "audiobook"
    if cleaned in _EBOOK_FORMAT_TOKENS:
        return "ebook"
    if cleaned in _PRINT_FORMAT_TOKENS:
        return "print"
    if any(
        needle in cleaned
        for needle in (
            "audiobook",
            "audible",
            "audio cd",
            "mp3",
            "m4b",
            "playaway",
            "spoken word",
            "audio book",
        )
    ):
        return "audiobook"
    if any(
        needle in cleaned
        for needle in (
            "ebook",
            "e-book",
            "kindle",
            "epub",
            "mobi",
            "azw",
            "kfx",
            "nook",
            "kobo",
            "digital",
        )
    ):
        return "ebook"
    if any(
        needle in cleaned
        for needle in (
            "paperback",
            "hardcover",
            "hardback",
            "softcover",
            "board book",
            "leather bound",
            "library binding",
            "spiral-bound",
            "spiral bound",
            "large print",
            "mass market",
            "print",
            "physical",
        )
    ):
        return "print"
    return None


def normalize_book_format(value: Any) -> str | None:
    """Normalize a book format or CSV binding/format string to 'print', 'ebook', 'audiobook', or None."""
    if value is None or isinstance(value, bool):
        return None
    raw = str(value).strip()
    if not raw:
        return None
    direct = _classify_single_book_format_token(raw)
    if direct is not None:
        return direct
    for part in re.split(r"[,;|/]+", raw):
        classified = _classify_single_book_format_token(part)
        if classified is not None:
            return classified
    return None


def _normalized_row_map(row_map: Mapping[str, str]) -> dict[str, str]:
    normalized: dict[str, str] = {}
    for key, value in row_map.items():
        clean_key = " ".join(str(key or "").strip().casefold().split())
        if clean_key and clean_key not in normalized:
            normalized[clean_key] = str(value or "")
    return normalized


def parse_csv_owned_flag(row_map: Mapping[str, str]) -> int:
    """Parse ownership from CSV row headers (Owned Copies > 0 or truthy owned flags)."""
    lookup = _normalized_row_map(row_map)
    for header in CSV_OWNED_COPY_COUNT_HEADERS:
        raw = str(lookup.get(header) or "").strip()
        if not raw:
            continue
        try:
            if float(raw) > 0:
                return 1
            return 0
        except ValueError:
            lowered = raw.casefold()
            if lowered in _TRUTHY_OWNED_VALUES:
                return 1
            if lowered in _FALSY_OWNED_VALUES:
                return 0
    for header in CSV_OWNED_BOOL_HEADERS:
        raw = str(lookup.get(header) or "").strip()
        if not raw:
            continue
        lowered = raw.casefold()
        if lowered in _TRUTHY_OWNED_VALUES:
            return 1
        if lowered in _FALSY_OWNED_VALUES:
            return 0
        try:
            if float(raw) > 0:
                return 1
            return 0
        except ValueError:
            continue
    return 0


def parse_csv_book_format(row_map: Mapping[str, str]) -> str | None:
    """Parse and normalize book format from CSV binding/format headers."""
    lookup = _normalized_row_map(row_map)
    for header in CSV_BOOK_FORMAT_HEADERS:
        raw = str(lookup.get(header) or "").strip()
        if not raw:
            continue
        normalized = normalize_book_format(raw)
        if normalized is not None:
            return normalized
    return None
