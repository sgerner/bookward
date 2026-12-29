"""Canonical DNF reason presets and taste-signal defaults."""

from __future__ import annotations

from collections.abc import Mapping
import json
from typing import Any

DNF_REASON_PRESETS: tuple[str, ...] = (
    "wrong_mood",
    "loan_expired",
    "pacing",
    "writing_style",
    "content",
    "lost_interest",
    "other",
)
VALID_DNF_REASONS: frozenset[str] = frozenset(DNF_REASON_PRESETS)

SITUATIONAL_DNF_REASONS: frozenset[str] = frozenset(
    {
        "wrong_mood",
        "loan_expired",
    }
)
TASTE_DNF_REASONS: frozenset[str] = frozenset(
    {
        "pacing",
        "writing_style",
        "content",
        "lost_interest",
        "other",
    }
)

DNF_REASON_ERROR = (
    "Invalid dnf_reason. Choose wrong_mood, loan_expired, pacing, "
    "writing_style, content, lost_interest, or other."
)
DNF_AFFECTS_TASTE_ERROR = "affects_taste must be a boolean or null"
MAX_DNF_STOPPED_AT_LENGTH = 120
DNF_STOPPED_AT_TYPE_ERROR = "dnf_stopped_at must be a string or null"
DNF_STOPPED_AT_MAX_LENGTH_ERROR = (
    f"Stopping note must be {MAX_DNF_STOPPED_AT_LENGTH} characters or fewer."
)


def normalize_dnf_stopped_at(value: Any) -> str | None:
    """Normalize a stored or incoming one-time stopping-point note; returns None if empty."""
    if value is None or isinstance(value, bool):
        return None
    if not isinstance(value, str):
        return None
    cleaned = " ".join(value.split()).strip()
    if not cleaned:
        return None
    if len(cleaned) > MAX_DNF_STOPPED_AT_LENGTH:
        cleaned = cleaned[:MAX_DNF_STOPPED_AT_LENGTH].strip()
    return cleaned or None


def validate_dnf_stopped_at(value: Any) -> str | None:
    """Validate an incoming optional one-time stopping-point note."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, str):
        raise ValueError(DNF_STOPPED_AT_TYPE_ERROR)
    cleaned = " ".join(value.split()).strip()
    if not cleaned:
        return None
    if len(cleaned) > MAX_DNF_STOPPED_AT_LENGTH:
        raise ValueError(DNF_STOPPED_AT_MAX_LENGTH_ERROR)
    return cleaned


def normalize_dnf_reason(value: Any) -> str | None:
    """Normalize a stored or incoming DNF reason preset; returns None if unrecognized."""
    if value is None or isinstance(value, bool):
        return None
    if not isinstance(value, str):
        return None
    cleaned = value.strip().lower()
    if not cleaned:
        return None
    return cleaned if cleaned in VALID_DNF_REASONS else None


def validate_dnf_reason(value: Any) -> str | None:
    """Validate an incoming DNF reason preset; raises ValueError on invalid input."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, str):
        raise ValueError(DNF_REASON_ERROR)
    cleaned = value.strip().lower()
    if not cleaned:
        return None
    if cleaned not in VALID_DNF_REASONS:
        raise ValueError(DNF_REASON_ERROR)
    return cleaned


def validate_affects_taste(value: Any) -> bool | None:
    """Validate an incoming optional affects_taste boolean."""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    raise ValueError(DNF_AFFECTS_TASTE_ERROR)


def normalize_stored_affects_taste(value: Any) -> bool | None:
    """Normalize a stored SQLite INTEGER/bool affects_taste column value."""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    return None


def default_dnf_affects_taste(dnf_reason: str | None) -> bool:
    """Return whether a DNF reason counts as a negative taste signal by default."""
    normalized = normalize_dnf_reason(dnf_reason)
    if normalized in SITUATIONAL_DNF_REASONS:
        return False
    return True


def resolve_dnf_affects_taste(
    dnf_reason: str | None,
    affects_taste: bool | None,
) -> bool:
    """Resolve the effective affects_taste boolean, honoring explicit user overrides."""
    if affects_taste is not None:
        return bool(affects_taste)
    return default_dnf_affects_taste(dnf_reason)


def parse_dnf_metadata(raw_metadata: Any) -> dict[str, Any]:
    """Parse DNF metadata from a Mapping or JSON string; returns {} on invalid input."""
    if isinstance(raw_metadata, Mapping):
        return dict(raw_metadata)
    if not isinstance(raw_metadata, str) or not raw_metadata.strip():
        return {}
    try:
        parsed = json.loads(raw_metadata)
    except (TypeError, ValueError):
        return {}
    return dict(parsed) if isinstance(parsed, Mapping) else {}


def dnf_event_affects_taste(event: Mapping[str, Any] | None) -> bool:
    """Resolve whether a DNF event counts against taste from its metadata.

    Honors explicit ``affects_taste`` overrides first, then falls back to
    ``default_dnf_affects_taste(dnf_reason)``, defaulting legacy reasonless DNFs
    to ``True``.
    """
    if not isinstance(event, Mapping):
        return True
    meta = parse_dnf_metadata(event.get("metadata"))
    explicit = normalize_stored_affects_taste(meta.get("affects_taste"))
    reason = normalize_dnf_reason(meta.get("dnf_reason"))
    return resolve_dnf_affects_taste(reason, explicit)


def serialize_dnf_feedback_metadata(
    dnf_reason: Any,
    affects_taste: Any,
) -> str | None:
    """Serialize stored feedback DNF columns into event metadata JSON."""
    normalized_reason = normalize_dnf_reason(dnf_reason)
    normalized_affects = normalize_stored_affects_taste(affects_taste)
    if normalized_reason is None and normalized_affects is None:
        return None
    return json.dumps(
        {
            "dnf_reason": normalized_reason,
            "affects_taste": normalized_affects,
        },
        separators=(",", ":"),
    )
