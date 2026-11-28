"""Date parsing shared by reading-history signals."""

from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime


def _parse_read_datetime(value: object) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=timezone.utc)
    elif isinstance(value, str):
        value = value.strip()
        if not value:
            return None
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            try:
                parsed = datetime.strptime(value, "%Y/%m/%d")
            except ValueError:
                try:
                    parsed = parsedate_to_datetime(value)
                except (TypeError, ValueError, IndexError, OverflowError):
                    return None
    else:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    try:
        return parsed.astimezone(timezone.utc)
    except OverflowError:
        return None


def read_day(value: object) -> date | None:
    """Parse supported read dates as UTC days; leave unknown dates neutral."""
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    parsed = _parse_read_datetime(value)
    return parsed.date() if parsed is not None else None


def read_recency_key(
    item: dict[str, object],
    *,
    fallback_order: int = 0,
) -> tuple[int, float, str, int]:
    """Return a deterministic recency key aligned with ``READS_RECENT_ORDER_SQL``."""
    raw_read_at = str(item.get("read_at") or "").strip()
    raw_created_at = str(item.get("created_at") or "").strip()
    has_read_at = 1 if raw_read_at else 0
    parsed = _parse_read_datetime(raw_read_at if has_read_at else raw_created_at)
    timestamp = parsed.timestamp() if parsed is not None else 0.0
    raw_tie = raw_read_at or raw_created_at
    try:
        row_id = int(item.get("id") or fallback_order)
    except (TypeError, ValueError):
        row_id = fallback_order
    return (has_read_at, timestamp, raw_tie, row_id)
