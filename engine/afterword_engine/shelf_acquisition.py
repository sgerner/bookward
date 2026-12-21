"""Validation, normalization, and CSV parsing for shelf location and acquisition metadata."""

from __future__ import annotations

import calendar
import re
from collections.abc import Mapping
from typing import Any

MAX_SHELF_LOCATION_LENGTH = 120
MAX_ACQUISITION_SOURCE_LENGTH = 120
MAX_PURCHASE_PRICE_LENGTH = 40
MAX_RECOMMENDED_BY_LENGTH = 120

SHELF_LOCATION_TYPE_ERROR = "shelf_location must be a string or null."
SHELF_LOCATION_LENGTH_ERROR = (
    f"shelf_location must be {MAX_SHELF_LOCATION_LENGTH} characters or fewer."
)
ACQUISITION_SOURCE_TYPE_ERROR = "acquisition_source must be a string or null."
ACQUISITION_SOURCE_LENGTH_ERROR = (
    f"acquisition_source must be {MAX_ACQUISITION_SOURCE_LENGTH} characters or fewer."
)
ACQUIRED_AT_TYPE_ERROR = (
    "acquired_at must be a string (YYYY, YYYY-MM, or YYYY-MM-DD) or null."
)
ACQUIRED_AT_FORMAT_ERROR = (
    "acquired_at must use YYYY, YYYY-MM, or YYYY-MM-DD with a valid calendar date."
)
PURCHASE_PRICE_TYPE_ERROR = "purchase_price must be a string or null."
PURCHASE_PRICE_LENGTH_ERROR = (
    f"purchase_price must be {MAX_PURCHASE_PRICE_LENGTH} characters or fewer."
)
RECOMMENDED_BY_TYPE_ERROR = "recommended_by must be a string or null."
RECOMMENDED_BY_LENGTH_ERROR = (
    f"recommended_by must be {MAX_RECOMMENDED_BY_LENGTH} characters or fewer."
)

_ACQUIRED_AT_RE = re.compile(r"^(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?$")
_SLASH_DATE_RE = re.compile(r"^(\d{4})/(\d{1,2})(?:/(\d{1,2}))?$")
_US_SLASH_DATE_RE = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})$")
_ISO_PREFIX_RE = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})(?:[T\s].*)?$")

SHELF_LOCATION_CSV_HEADERS: tuple[str, ...] = (
    "shelf location",
    "shelf_location",
    "call number",
    "call_number",
    "call #",
    "call#",
    "position",
    "bookcase",
    "location",
    "shelf",
)

ACQUISITION_SOURCE_CSV_HEADERS: tuple[str, ...] = (
    "acquisition source",
    "acquisition_source",
    "from where?",
    "from where",
    "from_where",
    "purchased from",
    "purchased_from",
    "acquired from",
    "acquired_from",
    "bookstore",
    "vendor",
    "store",
)

ACQUIRED_AT_CSV_HEADERS: tuple[str, ...] = (
    "acquired at",
    "acquired_at",
    "date acquired",
    "date_acquired",
    "purchase date",
    "purchase_date",
    "date purchased",
    "date_purchased",
)

PURCHASE_PRICE_CSV_HEADERS: tuple[str, ...] = (
    "purchase price",
    "purchase_price",
    "price paid",
    "price_paid",
    "price",
    "cost",
)

RECOMMENDED_BY_CSV_HEADERS: tuple[str, ...] = (
    "recommended by",
    "recommended_by",
)


def _clean_single_line(raw: str) -> str:
    return " ".join(raw.replace("\r\n", " ").replace("\r", " ").replace("\n", " ").split())


def _validate_calendar_parts(
    year: int, month: int | None = None, day: int | None = None
) -> str | None:
    if year < 1000 or year > 9999:
        return None
    if month is None:
        return f"{year:04d}"
    if month < 1 or month > 12:
        return None
    if day is None:
        return f"{year:04d}-{month:02d}"
    max_day = calendar.monthrange(year, month)[1]
    if day < 1 or day > max_day:
        return None
    return f"{year:04d}-{month:02d}-{day:02d}"


def normalize_shelf_location(value: Any) -> str | None:
    """Normalize a stored or imported shelf location into a trimmed single-line string or None."""
    if value is None or isinstance(value, bool):
        return None
    cleaned = _clean_single_line(str(value))
    if not cleaned:
        return None
    return cleaned[:MAX_SHELF_LOCATION_LENGTH]


def normalize_acquisition_source(value: Any) -> str | None:
    """Normalize a stored or imported acquisition source into a trimmed single-line string or None."""
    if value is None or isinstance(value, bool):
        return None
    cleaned = _clean_single_line(str(value))
    if not cleaned:
        return None
    return cleaned[:MAX_ACQUISITION_SOURCE_LENGTH]


def normalize_acquired_at(value: Any) -> str | None:
    """Normalize a stored or imported acquired_at value to YYYY, YYYY-MM, or YYYY-MM-DD."""
    if value is None or isinstance(value, bool):
        return None
    cleaned = str(value).strip()
    if not cleaned:
        return None
    match = _ACQUIRED_AT_RE.match(cleaned)
    if match:
        year = int(match.group(1))
        month = int(match.group(2)) if match.group(2) is not None else None
        day = int(match.group(3)) if match.group(3) is not None else None
        return _validate_calendar_parts(year, month, day)
    slash_match = _SLASH_DATE_RE.match(cleaned)
    if slash_match:
        year = int(slash_match.group(1))
        month = int(slash_match.group(2))
        day = int(slash_match.group(3)) if slash_match.group(3) is not None else None
        return _validate_calendar_parts(year, month, day)
    iso_prefix = _ISO_PREFIX_RE.match(cleaned)
    if iso_prefix:
        return _validate_calendar_parts(
            int(iso_prefix.group(1)),
            int(iso_prefix.group(2)),
            int(iso_prefix.group(3)),
        )
    us_match = _US_SLASH_DATE_RE.match(cleaned)
    if us_match:
        return _validate_calendar_parts(
            int(us_match.group(3)),
            int(us_match.group(1)),
            int(us_match.group(2)),
        )
    return None


def normalize_purchase_price(value: Any) -> str | None:
    """Normalize a stored or imported purchase price as trimmed multi-currency text or None."""
    if value is None or isinstance(value, bool):
        return None
    cleaned = _clean_single_line(str(value))
    if not cleaned:
        return None
    return cleaned[:MAX_PURCHASE_PRICE_LENGTH]


def normalize_recommended_by(value: Any) -> str | None:
    """Normalize a stored or imported recommender name into a trimmed single-line string or None."""
    if value is None or isinstance(value, bool):
        return None
    cleaned = _clean_single_line(str(value))
    if not cleaned:
        return None
    return cleaned[:MAX_RECOMMENDED_BY_LENGTH]


def validate_shelf_location_input(value: Any) -> str | None:
    """Strictly validate API input for shelf_location (blank or null clears)."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(SHELF_LOCATION_TYPE_ERROR)
    cleaned = _clean_single_line(value)
    if not cleaned:
        return None
    if len(cleaned) > MAX_SHELF_LOCATION_LENGTH:
        raise ValueError(SHELF_LOCATION_LENGTH_ERROR)
    return cleaned


def validate_acquisition_source_input(value: Any) -> str | None:
    """Strictly validate API input for acquisition_source (blank or null clears)."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(ACQUISITION_SOURCE_TYPE_ERROR)
    cleaned = _clean_single_line(value)
    if not cleaned:
        return None
    if len(cleaned) > MAX_ACQUISITION_SOURCE_LENGTH:
        raise ValueError(ACQUISITION_SOURCE_LENGTH_ERROR)
    return cleaned


def validate_acquired_at_input(value: Any) -> str | None:
    """Strictly validate API input for acquired_at (YYYY, YYYY-MM, YYYY-MM-DD; blank or null clears)."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(ACQUIRED_AT_TYPE_ERROR)
    cleaned = value.strip()
    if not cleaned:
        return None
    match = _ACQUIRED_AT_RE.match(cleaned)
    if not match:
        raise ValueError(ACQUIRED_AT_FORMAT_ERROR)
    year = int(match.group(1))
    month = int(match.group(2)) if match.group(2) is not None else None
    day = int(match.group(3)) if match.group(3) is not None else None
    normalized = _validate_calendar_parts(year, month, day)
    if normalized is None:
        raise ValueError(ACQUIRED_AT_FORMAT_ERROR)
    return normalized


def validate_purchase_price_input(value: Any) -> str | None:
    """Strictly validate API input for purchase_price (blank or null clears)."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(PURCHASE_PRICE_TYPE_ERROR)
    cleaned = _clean_single_line(value)
    if not cleaned:
        return None
    if len(cleaned) > MAX_PURCHASE_PRICE_LENGTH:
        raise ValueError(PURCHASE_PRICE_LENGTH_ERROR)
    return cleaned


def validate_recommended_by_input(value: Any) -> str | None:
    """Strictly validate API input for recommended_by (blank or null clears)."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(RECOMMENDED_BY_TYPE_ERROR)
    cleaned = _clean_single_line(value)
    if not cleaned:
        return None
    if len(cleaned) > MAX_RECOMMENDED_BY_LENGTH:
        raise ValueError(RECOMMENDED_BY_LENGTH_ERROR)
    return cleaned


def _lookup_csv_header(
    row_map: Mapping[str, str], headers: tuple[str, ...]
) -> str | None:
    lowered = {str(k).strip().casefold(): v for k, v in row_map.items()}
    for header in headers:
        raw = lowered.get(header)
        if raw is not None and str(raw).strip():
            return str(raw)
    return None


def parse_csv_shelf_location(row_map: Mapping[str, str]) -> str | None:
    """Extract shelf location or call number from a CSV row map."""
    return normalize_shelf_location(
        _lookup_csv_header(row_map, SHELF_LOCATION_CSV_HEADERS)
    )


def parse_csv_acquisition_source(row_map: Mapping[str, str]) -> str | None:
    """Extract acquisition source ('From where?', etc.) from a CSV row map."""
    return normalize_acquisition_source(
        _lookup_csv_header(row_map, ACQUISITION_SOURCE_CSV_HEADERS)
    )


def parse_csv_acquired_at(row_map: Mapping[str, str]) -> str | None:
    """Extract normalized acquired date from a CSV row map."""
    return normalize_acquired_at(_lookup_csv_header(row_map, ACQUIRED_AT_CSV_HEADERS))


def parse_csv_purchase_price(row_map: Mapping[str, str]) -> str | None:
    """Extract purchase price text from a CSV row map."""
    return normalize_purchase_price(
        _lookup_csv_header(row_map, PURCHASE_PRICE_CSV_HEADERS)
    )


def parse_csv_recommended_by(row_map: Mapping[str, str]) -> str | None:
    """Extract recommender name from a CSV row map."""
    return normalize_recommended_by(
        _lookup_csv_header(row_map, RECOMMENDED_BY_CSV_HEADERS)
    )
