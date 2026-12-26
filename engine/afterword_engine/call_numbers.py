"""Validation, normalization, extraction, and precedence helpers for DDC, LCC, and call numbers."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

MAX_DDC_LENGTH = 40
MAX_LCC_LENGTH = 60
MAX_CALL_NUMBER_LENGTH = 80

DDC_TYPE_ERROR = "ddc must be a string or null."
DDC_LENGTH_ERROR = f"ddc must be {MAX_DDC_LENGTH} characters or fewer."
LCC_TYPE_ERROR = "lcc must be a string or null."
LCC_LENGTH_ERROR = f"lcc must be {MAX_LCC_LENGTH} characters or fewer."
CALL_NUMBER_TYPE_ERROR = "call_number must be a string or null."
CALL_NUMBER_LENGTH_ERROR = (
    f"call_number must be {MAX_CALL_NUMBER_LENGTH} characters or fewer."
)

DDC_CSV_HEADERS: tuple[str, ...] = (
    "ddc",
    "dewey decimal",
    "dewey_decimal",
    "dewey",
    "dewey decimal class",
    "dewey_decimal_class",
)

LCC_CSV_HEADERS: tuple[str, ...] = (
    "lcc",
    "lc classification",
    "lc_classification",
    "library of congress",
    "library_of_congress",
)

CALL_NUMBER_CSV_HEADERS: tuple[str, ...] = (
    "call number",
    "call_number",
    "call #",
    "call#",
)

_DDC_PREFIX_RE = re.compile(r"^(?:ddc|dewey(?:\s+decimal)?)\s*:\s*", re.IGNORECASE)
_LCC_PREFIX_RE = re.compile(r"^lcc\s*:\s*", re.IGNORECASE)
_DDC_NUMERIC_RE = re.compile(r"^\d{3}(?:\.\d+)?(?:\b|$)")


def _clean_single_line(raw: str) -> str:
    return " ".join(
        raw.replace("\r\n", " ").replace("\r", " ").replace("\n", " ").split()
    )


def normalize_ddc(value: Any) -> str | None:
    """Normalize a stored, imported, or catalog DDC value into a trimmed string or None."""
    if value is None or isinstance(value, bool):
        return None
    cleaned = _clean_single_line(str(value))
    if not cleaned:
        return None
    cleaned = _DDC_PREFIX_RE.sub("", cleaned).strip()
    if not cleaned:
        return None
    return cleaned[:MAX_DDC_LENGTH]


def normalize_lcc(value: Any) -> str | None:
    """Normalize a stored, imported, or catalog LCC value into a trimmed string or None."""
    if value is None or isinstance(value, bool):
        return None
    cleaned = _clean_single_line(str(value))
    if not cleaned:
        return None
    cleaned = _LCC_PREFIX_RE.sub("", cleaned).strip()
    if not cleaned:
        return None
    return cleaned[:MAX_LCC_LENGTH]


def normalize_call_number(value: Any) -> str | None:
    """Normalize a stored or imported custom call number into a trimmed string or None."""
    if value is None or isinstance(value, bool):
        return None
    cleaned = _clean_single_line(str(value))
    if not cleaned:
        return None
    return cleaned[:MAX_CALL_NUMBER_LENGTH]


def validate_ddc_input(value: Any) -> str | None:
    """Strictly validate API input for ddc (blank or null clears)."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(DDC_TYPE_ERROR)
    cleaned = _DDC_PREFIX_RE.sub("", _clean_single_line(value)).strip()
    if not cleaned:
        return None
    if len(cleaned) > MAX_DDC_LENGTH:
        raise ValueError(DDC_LENGTH_ERROR)
    return cleaned


def validate_lcc_input(value: Any) -> str | None:
    """Strictly validate API input for lcc (blank or null clears)."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(LCC_TYPE_ERROR)
    cleaned = _LCC_PREFIX_RE.sub("", _clean_single_line(value)).strip()
    if not cleaned:
        return None
    if len(cleaned) > MAX_LCC_LENGTH:
        raise ValueError(LCC_LENGTH_ERROR)
    return cleaned


def validate_call_number_input(value: Any) -> str | None:
    """Strictly validate API input for call_number (blank or null clears)."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(CALL_NUMBER_TYPE_ERROR)
    cleaned = _clean_single_line(value)
    if not cleaned:
        return None
    if len(cleaned) > MAX_CALL_NUMBER_LENGTH:
        raise ValueError(CALL_NUMBER_LENGTH_ERROR)
    return cleaned


def extract_openlibrary_ddc(raw: Any) -> str | None:
    """Extract the best DDC classification from Open Library ddc / dewey_decimal_class values."""
    if raw is None or isinstance(raw, bool):
        return None
    items: Sequence[Any] = raw if isinstance(raw, (list, tuple)) else (raw,)
    fallback: str | None = None
    for entry in items:
        normalized = normalize_ddc(entry)
        if not normalized:
            continue
        if _DDC_NUMERIC_RE.match(normalized):
            return normalized
        if fallback is None:
            fallback = normalized
    return fallback


def extract_openlibrary_lcc(raw: Any) -> str | None:
    """Extract the best LCC classification from Open Library lcc / lc_classifications values."""
    if raw is None or isinstance(raw, bool):
        return None
    items: Sequence[Any] = raw if isinstance(raw, (list, tuple)) else (raw,)
    for entry in items:
        normalized = normalize_lcc(entry)
        if normalized:
            return normalized
    return None


def _lookup_csv_header(
    row_map: Mapping[str, str], headers: tuple[str, ...]
) -> str | None:
    lowered = {str(k).strip().casefold(): v for k, v in row_map.items()}
    for header in headers:
        raw = lowered.get(header)
        if raw is not None and str(raw).strip():
            return str(raw)
    return None


def parse_csv_ddc(row_map: Mapping[str, str]) -> str | None:
    """Extract normalized DDC from a CSV row map."""
    return normalize_ddc(_lookup_csv_header(row_map, DDC_CSV_HEADERS))


def parse_csv_lcc(row_map: Mapping[str, str]) -> str | None:
    """Extract normalized LCC from a CSV row map."""
    return normalize_lcc(_lookup_csv_header(row_map, LCC_CSV_HEADERS))


def parse_csv_call_number(row_map: Mapping[str, str]) -> str | None:
    """Extract normalized custom call number from a CSV row map."""
    return normalize_call_number(_lookup_csv_header(row_map, CALL_NUMBER_CSV_HEADERS))


def resolve_effective_classification(
    copies: Sequence[Mapping[str, Any]] | None,
    *,
    work_ddc: Any = None,
    work_lcc: Any = None,
) -> dict[str, str | None]:
    """Resolve effective ddc, lcc, and call_number with primary-copy override over work defaults."""
    clean_work_ddc = normalize_ddc(work_ddc)
    clean_work_lcc = normalize_lcc(work_lcc)

    primary_copy: Mapping[str, Any] | None = None
    if copies:
        for copy in copies:
            if copy.get("is_primary"):
                primary_copy = copy
                break
        if primary_copy is None:
            primary_copy = copies[0]

    copy_ddc = normalize_ddc(primary_copy.get("ddc")) if primary_copy else None
    copy_lcc = normalize_lcc(primary_copy.get("lcc")) if primary_copy else None
    copy_call_number = (
        normalize_call_number(primary_copy.get("call_number"))
        if primary_copy
        else None
    )

    return {
        "work_ddc": clean_work_ddc,
        "work_lcc": clean_work_lcc,
        "ddc": copy_ddc or clean_work_ddc,
        "lcc": copy_lcc or clean_work_lcc,
        "call_number": copy_call_number,
    }
