"""Validation, normalization, and CSV parsing for shelf location and acquisition metadata."""

from __future__ import annotations

import calendar
import re
from collections.abc import Mapping
from typing import Any

MAX_SHELF_LOCATION_LENGTH = 120
SHELF_PATH_DELIMITER = ">"
SHELF_PATH_JOINER = " > "
MAX_SHELF_PATH_DEPTH = 3
MAX_ACQUISITION_SOURCE_LENGTH = 120
MAX_PURCHASE_PRICE_LENGTH = 40
MAX_REPLACEMENT_VALUE_LENGTH = 40
MAX_DISPOSAL_PROCEEDS_LENGTH = 40
MAX_RECOMMENDED_BY_LENGTH = 120

VALID_COPY_CONDITIONS: tuple[str, ...] = (
    "fine",
    "good",
    "fair",
    "worn",
    "damaged",
)
VALID_INVENTORY_STATUSES: tuple[str, ...] = (
    "present",
    "missing",
)
VALID_DISPOSITION_STATUSES: tuple[str, ...] = (
    "sold",
    "donated",
    "gifted",
    "lost",
    "discarded",
)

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
COPY_CONDITION_ERROR = (
    "copy_condition must be one of fine, good, fair, worn, damaged, or null."
)
INVENTORY_STATUS_ERROR = (
    "inventory_status must be 'present', 'missing', or null."
)
LAST_VERIFIED_AT_TYPE_ERROR = (
    "last_verified_at must be a YYYY-MM-DD date string or null."
)
LAST_VERIFIED_AT_FORMAT_ERROR = (
    "last_verified_at must use YYYY-MM-DD with a valid calendar date."
)
REPLACEMENT_VALUE_TYPE_ERROR = "replacement_value must be a string or null."
REPLACEMENT_VALUE_LENGTH_ERROR = (
    f"replacement_value must be {MAX_REPLACEMENT_VALUE_LENGTH} characters or fewer."
)
DISPOSITION_STATUS_ERROR = (
    "disposition_status must be one of sold, donated, gifted, lost, discarded, or null."
)
DEACCESSIONED_AT_TYPE_ERROR = (
    "deaccessioned_at must be a string (YYYY, YYYY-MM, or YYYY-MM-DD) or null."
)
DEACCESSIONED_AT_FORMAT_ERROR = (
    "deaccessioned_at must use YYYY, YYYY-MM, or YYYY-MM-DD with a valid calendar date."
)
DISPOSAL_PROCEEDS_TYPE_ERROR = "disposal_proceeds must be a string or null."
DISPOSAL_PROCEEDS_LENGTH_ERROR = (
    f"disposal_proceeds must be {MAX_DISPOSAL_PROCEEDS_LENGTH} characters or fewer."
)

_ACQUIRED_AT_RE = re.compile(r"^(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?$")
_LAST_VERIFIED_AT_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_SLASH_DATE_RE = re.compile(r"^(\d{4})/(\d{1,2})(?:/(\d{1,2}))?$")
_US_SLASH_DATE_RE = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})$")
_ISO_PREFIX_RE = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})(?:[T\s].*)?$")

SHELF_LOCATION_CSV_HEADERS: tuple[str, ...] = (
    "shelf location",
    "shelf_location",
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
    "library",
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

COPY_CONDITION_CSV_HEADERS: tuple[str, ...] = (
    "copy condition",
    "copy_condition",
    "condition",
    "book condition",
    "book_condition",
)

INVENTORY_STATUS_CSV_HEADERS: tuple[str, ...] = (
    "inventory status",
    "inventory_status",
    "shelf status",
    "shelf_status",
    "verification status",
    "verification_status",
)

LAST_VERIFIED_AT_CSV_HEADERS: tuple[str, ...] = (
    "last verified at",
    "last_verified_at",
    "last verified",
    "last_verified",
    "verified at",
    "verified_at",
    "date verified",
    "date_verified",
)

REPLACEMENT_VALUE_CSV_HEADERS: tuple[str, ...] = (
    "replacement value",
    "replacement_value",
    "insured value",
    "insured_value",
    "my value",
    "my_value",
    "current value",
    "current_value",
    "value",
)

DISPOSITION_STATUS_CSV_HEADERS: tuple[str, ...] = (
    "disposition status",
    "disposition_status",
    "unhaul status",
    "unhaul_status",
    "disposal status",
    "disposal_status",
)

DEACCESSIONED_AT_CSV_HEADERS: tuple[str, ...] = (
    "deaccessioned at",
    "deaccessioned_at",
    "date deaccessioned",
    "date_deaccessioned",
    "disposal date",
    "disposal_date",
    "unhaul date",
    "unhaul_date",
    "sold date",
    "sold_date",
)

DISPOSAL_PROCEEDS_CSV_HEADERS: tuple[str, ...] = (
    "disposal proceeds",
    "disposal_proceeds",
    "resale proceeds",
    "resale_proceeds",
    "sale price",
    "sale_price",
    "sold price",
    "sold_price",
    "proceeds",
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


def parse_shelf_location_path(value: Any) -> tuple[str, ...]:
    """Split a shelf location on '>' into up to three trimmed non-empty hierarchy segments.

    Flat labels without '>' return a 1-tuple. Values with more than three '>' segments
    fold the trailing segments into the third segment so no information is dropped.
    """
    normalized = normalize_shelf_location(value)
    if normalized is None:
        return ()
    raw_parts = [
        _clean_single_line(part)
        for part in normalized.split(SHELF_PATH_DELIMITER)
    ]
    parts = [part for part in raw_parts if part]
    if not parts:
        return ()
    if len(parts) <= MAX_SHELF_PATH_DEPTH:
        return tuple(parts)
    return (
        parts[0],
        parts[1],
        SHELF_PATH_JOINER.join(parts[2:]),
    )


def format_shelf_location_path(
    *segments: Any,
    strict: bool = False,
) -> str | None:
    """Join up to three non-empty shelf path segments with ' > '.

    When strict=True, raises ValueError if the composed path exceeds MAX_SHELF_LOCATION_LENGTH.
    """
    cleaned_parts: list[str] = []
    for segment in segments:
        if segment is None or isinstance(segment, bool):
            continue
        cleaned = _clean_single_line(str(segment))
        if not cleaned:
            continue
        subparts = [
            _clean_single_line(part)
            for part in cleaned.split(SHELF_PATH_DELIMITER)
        ]
        cleaned_parts.extend(part for part in subparts if part)
    if not cleaned_parts:
        return None
    if len(cleaned_parts) > MAX_SHELF_PATH_DEPTH:
        cleaned_parts = [
            cleaned_parts[0],
            cleaned_parts[1],
            SHELF_PATH_JOINER.join(cleaned_parts[2:]),
        ]
    composed = SHELF_PATH_JOINER.join(cleaned_parts)
    if len(composed) > MAX_SHELF_LOCATION_LENGTH:
        if strict:
            raise ValueError(SHELF_LOCATION_LENGTH_ERROR)
        return composed[:MAX_SHELF_LOCATION_LENGTH].rstrip()
    return composed


def matches_shelf_path_prefix(value: Any, prefix: Any) -> bool:
    """Return True when value's parsed shelf segments match prefix exactly or as a descendant."""
    prefix_parts = parse_shelf_location_path(prefix)
    if not prefix_parts:
        return True
    value_parts = parse_shelf_location_path(value)
    if len(value_parts) < len(prefix_parts):
        return False
    return all(
        value_parts[idx].casefold() == prefix_parts[idx].casefold()
        for idx in range(len(prefix_parts))
    )


def rewrite_shelf_location_prefix(
    value: Any,
    from_path: str,
    to_path: str,
    *,
    include_descendants: bool = True,
) -> str | None:
    """Rewrite a shelf location if it matches from_path (or a descendant when include_descendants=True).

    Returns the rewritten string if matched, or None if value does not match from_path.
    Raises ValueError if the rewritten path exceeds MAX_SHELF_LOCATION_LENGTH.
    """
    from_parts = parse_shelf_location_path(from_path)
    to_parts = parse_shelf_location_path(to_path)
    if not from_parts or not to_parts:
        raise ValueError("from_path and to_path must each contain at least one segment.")
    value_parts = parse_shelf_location_path(value)
    if not value_parts:
        return None
    if len(value_parts) < len(from_parts):
        return None
    if not include_descendants and len(value_parts) != len(from_parts):
        return None
    if not all(
        value_parts[idx].casefold() == from_parts[idx].casefold()
        for idx in range(len(from_parts))
    ):
        return None
    suffix = value_parts[len(from_parts) :]
    rewritten_parts = (*to_parts, *suffix)
    rewritten = SHELF_PATH_JOINER.join(rewritten_parts)
    if len(rewritten) > MAX_SHELF_LOCATION_LENGTH:
        raise ValueError(SHELF_LOCATION_LENGTH_ERROR)
    return rewritten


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


def normalize_replacement_value(value: Any) -> str | None:
    """Normalize a stored or imported replacement value as trimmed multi-currency text or None."""
    if value is None or isinstance(value, bool):
        return None
    cleaned = _clean_single_line(str(value))
    if not cleaned:
        return None
    return cleaned[:MAX_REPLACEMENT_VALUE_LENGTH]


def normalize_disposition_status(value: Any) -> str | None:
    """Normalize a stored or imported copy disposition status or None."""
    if value is None or isinstance(value, bool):
        return None
    cleaned = _clean_single_line(str(value)).casefold()
    if cleaned in VALID_DISPOSITION_STATUSES:
        return cleaned
    return None


def normalize_deaccessioned_at(value: Any) -> str | None:
    """Normalize a stored or imported deaccessioned_at value to YYYY, YYYY-MM, or YYYY-MM-DD."""
    return normalize_acquired_at(value)


def normalize_disposal_proceeds(value: Any) -> str | None:
    """Normalize stored or imported disposal proceeds as trimmed multi-currency text or None."""
    if value is None or isinstance(value, bool):
        return None
    cleaned = _clean_single_line(str(value))
    if not cleaned:
        return None
    return cleaned[:MAX_DISPOSAL_PROCEEDS_LENGTH]


def normalize_recommended_by(value: Any) -> str | None:
    """Normalize a stored or imported recommender name into a trimmed single-line string or None."""
    if value is None or isinstance(value, bool):
        return None
    cleaned = _clean_single_line(str(value))
    if not cleaned:
        return None
    return cleaned[:MAX_RECOMMENDED_BY_LENGTH]


def normalize_copy_condition(value: Any) -> str | None:
    """Normalize a stored or imported copy condition into a canonical grade or None."""
    if value is None or isinstance(value, bool):
        return None
    cleaned = _clean_single_line(str(value)).casefold()
    if cleaned in VALID_COPY_CONDITIONS:
        return cleaned
    return None


def normalize_inventory_status(value: Any) -> str | None:
    """Normalize a stored or imported inventory status ('present' or 'missing') or None."""
    if value is None or isinstance(value, bool):
        return None
    cleaned = _clean_single_line(str(value)).casefold()
    if cleaned in VALID_INVENTORY_STATUSES:
        return cleaned
    return None


def normalize_last_verified_at(value: Any) -> str | None:
    """Normalize a stored or imported verification date to ISO YYYY-MM-DD or None."""
    if value is None or isinstance(value, bool):
        return None
    cleaned = str(value).strip()
    if not cleaned:
        return None
    match = _LAST_VERIFIED_AT_RE.match(cleaned)
    if match:
        return _validate_calendar_parts(
            int(match.group(1)), int(match.group(2)), int(match.group(3))
        )
    slash_match = _SLASH_DATE_RE.match(cleaned)
    if slash_match and slash_match.group(3) is not None:
        return _validate_calendar_parts(
            int(slash_match.group(1)),
            int(slash_match.group(2)),
            int(slash_match.group(3)),
        )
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


def merge_verification(
    existing: tuple[str | None, str | None],
    incoming: tuple[str | None, str | None],
    *,
    prefer_incoming_undated: bool,
) -> tuple[str | None, str | None]:
    """Merge (inventory_status, last_verified_at) as a pair; the newer date wins."""
    if incoming == (None, None):
        return existing
    if existing == (None, None):
        return incoming
    status, verified_at = incoming
    if status is None:
        return existing
    if existing[1] is None:
        return incoming if verified_at or prefer_incoming_undated else existing
    return incoming if verified_at and verified_at >= existing[1] else existing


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


def validate_copy_condition_input(value: Any) -> str | None:
    """Strictly validate API input for copy_condition (blank or null clears)."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(COPY_CONDITION_ERROR)
    cleaned = _clean_single_line(value).casefold()
    if not cleaned:
        return None
    if cleaned not in VALID_COPY_CONDITIONS:
        raise ValueError(COPY_CONDITION_ERROR)
    return cleaned


def validate_inventory_status_input(value: Any) -> str | None:
    """Strictly validate API input for inventory_status (blank or null clears)."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(INVENTORY_STATUS_ERROR)
    cleaned = _clean_single_line(value).casefold()
    if not cleaned:
        return None
    if cleaned not in VALID_INVENTORY_STATUSES:
        raise ValueError(INVENTORY_STATUS_ERROR)
    return cleaned


def validate_last_verified_at_input(value: Any) -> str | None:
    """Strictly validate API input for last_verified_at (YYYY-MM-DD; blank or null clears)."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(LAST_VERIFIED_AT_TYPE_ERROR)
    cleaned = value.strip()
    if not cleaned:
        return None
    match = _LAST_VERIFIED_AT_RE.match(cleaned)
    if not match:
        raise ValueError(LAST_VERIFIED_AT_FORMAT_ERROR)
    normalized = _validate_calendar_parts(
        int(match.group(1)), int(match.group(2)), int(match.group(3))
    )
    if normalized is None:
        raise ValueError(LAST_VERIFIED_AT_FORMAT_ERROR)
    return normalized


def validate_replacement_value_input(value: Any) -> str | None:
    """Strictly validate API input for replacement_value (blank or null clears)."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(REPLACEMENT_VALUE_TYPE_ERROR)
    cleaned = _clean_single_line(value)
    if not cleaned:
        return None
    if len(cleaned) > MAX_REPLACEMENT_VALUE_LENGTH:
        raise ValueError(REPLACEMENT_VALUE_LENGTH_ERROR)
    return cleaned


def validate_disposition_status_input(value: Any) -> str | None:
    """Strictly validate API input for disposition_status (blank or null clears)."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(DISPOSITION_STATUS_ERROR)
    cleaned = _clean_single_line(value).casefold()
    if not cleaned:
        return None
    if cleaned not in VALID_DISPOSITION_STATUSES:
        raise ValueError(DISPOSITION_STATUS_ERROR)
    return cleaned


def validate_deaccessioned_at_input(value: Any) -> str | None:
    """Strictly validate API input for deaccessioned_at (YYYY, YYYY-MM, YYYY-MM-DD; blank or null clears)."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(DEACCESSIONED_AT_TYPE_ERROR)
    cleaned = value.strip()
    if not cleaned:
        return None
    match = _ACQUIRED_AT_RE.match(cleaned)
    if not match:
        raise ValueError(DEACCESSIONED_AT_FORMAT_ERROR)
    year = int(match.group(1))
    month = int(match.group(2)) if match.group(2) is not None else None
    day = int(match.group(3)) if match.group(3) is not None else None
    normalized = _validate_calendar_parts(year, month, day)
    if normalized is None:
        raise ValueError(DEACCESSIONED_AT_FORMAT_ERROR)
    return normalized


def validate_disposal_proceeds_input(value: Any) -> str | None:
    """Strictly validate API input for disposal_proceeds (blank or null clears)."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(DISPOSAL_PROCEEDS_TYPE_ERROR)
    cleaned = _clean_single_line(value)
    if not cleaned:
        return None
    if len(cleaned) > MAX_DISPOSAL_PROCEEDS_LENGTH:
        raise ValueError(DISPOSAL_PROCEEDS_LENGTH_ERROR)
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


def parse_csv_copy_condition(row_map: Mapping[str, str]) -> str | None:
    """Extract normalized copy condition from a CSV row map."""
    return normalize_copy_condition(
        _lookup_csv_header(row_map, COPY_CONDITION_CSV_HEADERS)
    )


def parse_csv_inventory_status(row_map: Mapping[str, str]) -> str | None:
    """Extract normalized inventory status from a CSV row map."""
    return normalize_inventory_status(
        _lookup_csv_header(row_map, INVENTORY_STATUS_CSV_HEADERS)
    )


def parse_csv_last_verified_at(row_map: Mapping[str, str]) -> str | None:
    """Extract normalized verification date (YYYY-MM-DD) from a CSV row map."""
    return normalize_last_verified_at(
        _lookup_csv_header(row_map, LAST_VERIFIED_AT_CSV_HEADERS)
    )


def parse_csv_replacement_value(row_map: Mapping[str, str]) -> str | None:
    """Extract replacement value text from a CSV row map."""
    return normalize_replacement_value(
        _lookup_csv_header(row_map, REPLACEMENT_VALUE_CSV_HEADERS)
    )


def parse_csv_disposition_status(row_map: Mapping[str, str]) -> str | None:
    """Extract normalized disposition status from a CSV row map."""
    return normalize_disposition_status(
        _lookup_csv_header(row_map, DISPOSITION_STATUS_CSV_HEADERS)
    )


def parse_csv_deaccessioned_at(row_map: Mapping[str, str]) -> str | None:
    """Extract normalized deaccession date from a CSV row map."""
    return normalize_deaccessioned_at(
        _lookup_csv_header(row_map, DEACCESSIONED_AT_CSV_HEADERS)
    )


def parse_csv_disposal_proceeds(row_map: Mapping[str, str]) -> str | None:
    """Extract disposal proceeds text from a CSV row map."""
    return normalize_disposal_proceeds(
        _lookup_csv_header(row_map, DISPOSAL_PROCEEDS_CSV_HEADERS)
    )
