"""Date parsing and sync-window cutoffs shared by reading-history signals."""

from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

GOODREADS_RSS_SYNC_HOUR_UTC = 2
GOODREADS_RSS_SYNC_WINDOW = timedelta(hours=6)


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
    parsed_read_at = _parse_read_datetime(raw_read_at) if raw_read_at else None
    has_valid_read_at = 1 if parsed_read_at is not None else 0
    parsed = (
        parsed_read_at
        if parsed_read_at is not None
        else _parse_read_datetime(raw_created_at)
    )
    timestamp = parsed.timestamp() if parsed is not None else 0.0
    raw_tie = raw_read_at or raw_created_at
    try:
        row_id = int(item.get("id") or fallback_order)
    except (TypeError, ValueError):
        row_id = fallback_order
    return (has_valid_read_at, timestamp, raw_tie, row_id)


def day_precision_pre_read_cutoff(
    read_ts: datetime,
    created_ts: datetime | None,
    *,
    source: object = "",
) -> datetime:
    """Return the pre-read UTC cutoff for a day-precision completion date.

    Same-day imports use ``created_ts``. Nightly Goodreads RSS syncs run at
    ``02:00 UTC`` on the following day; when ``created_ts`` lands inside that
    next-day nightly sync window, bounding the cutoff to the end of the read's
    UTC day (``start_of_day + 1 day``, ``00:00:00Z``) preserves pre-read runs on
    ``read_day`` while still excluding post-midnight next-day runs. Sync lags
    beyond the nightly window fall back to ``start_of_day`` (``00:00:00Z``).
    """

    utc_read = (
        read_ts.replace(tzinfo=timezone.utc)
        if read_ts.tzinfo is None
        else read_ts.astimezone(timezone.utc)
    )
    start_of_day = datetime(
        utc_read.year, utc_read.month, utc_read.day, tzinfo=timezone.utc
    )
    if created_ts is None:
        return start_of_day
    utc_created = (
        created_ts.replace(tzinfo=timezone.utc)
        if created_ts.tzinfo is None
        else created_ts.astimezone(timezone.utc)
    )
    if utc_created.date() == utc_read.date():
        return utc_created
    end_of_day = start_of_day + timedelta(days=1)
    normalized_source = str(source or "").strip().casefold()
    if (
        normalized_source == "goodreads_rss"
        and end_of_day <= utc_created <= end_of_day + GOODREADS_RSS_SYNC_WINDOW
    ):
        return end_of_day
    return start_of_day
