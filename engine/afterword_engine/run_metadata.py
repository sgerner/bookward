"""Pure discovery-run and exposure-snapshot predicates shared across serving, telemetry, and evaluation."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any


DISCOVERY_RUN_STATUSES = frozenset({"", "recommended", "all"})
NON_DISCOVERY_ITEM_STATUSES = frozenset(
    {
        "new",
        "saved",
        "imported",
        "rejected",
        "maybe_later",
        "dnf",
        "decisions",
        "excluded",
        "read",
        "checked",
    }
)


def parse_run_metadata(raw_metadata: Any) -> dict[str, Any] | None:
    """Parse stored recommendation run metadata into a mapping, or return ``None`` when malformed."""

    if raw_metadata is None or raw_metadata == "":
        return {}
    if isinstance(raw_metadata, str):
        try:
            parsed = json.loads(raw_metadata)
        except (TypeError, ValueError):
            return None
    elif isinstance(raw_metadata, Mapping):
        parsed = raw_metadata
    else:
        return None
    if not isinstance(parsed, Mapping):
        return None
    return dict(parsed)


def is_discovery_run_metadata(raw_metadata: Any) -> bool:
    """Return True when run metadata belongs to a discovery recommendation run."""

    parsed = parse_run_metadata(raw_metadata)
    if parsed is None:
        return False
    status = parsed.get("status")
    if status is None:
        return True
    return isinstance(status, str) and status.strip() in DISCOVERY_RUN_STATUSES


def is_discovery_exposure_item(item: Mapping[str, Any]) -> bool:
    """Return True when a candidate item represents an eligible discovery exposure."""

    if not isinstance(item, Mapping):
        return False
    if "status" not in item:
        return True
    status = item["status"]
    if not isinstance(status, str):
        return False
    cleaned = status.strip()
    if cleaned in NON_DISCOVERY_ITEM_STATUSES:
        return False
    return cleaned in {"", "recommended"}


def is_discovery_exposure_snapshot(raw_snapshot: Any) -> bool:
    """Return True when an archived candidate snapshot belongs to an eligible discovery exposure."""

    if raw_snapshot is None or raw_snapshot == "":
        return True
    if isinstance(raw_snapshot, str):
        try:
            parsed = json.loads(raw_snapshot)
        except (TypeError, ValueError):
            return False
    elif isinstance(raw_snapshot, Mapping):
        parsed = raw_snapshot
    else:
        return False
    if not isinstance(parsed, Mapping):
        return False
    return is_discovery_exposure_item(parsed)
