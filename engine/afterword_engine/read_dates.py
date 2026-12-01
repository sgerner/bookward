"""Date parsing and sync-window cutoffs shared by reading-history signals."""

import re
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

GOODREADS_RSS_SYNC_HOUR_UTC = 2
GOODREADS_RSS_SYNC_WINDOW = timedelta(hours=6)

_YEAR_ONLY_RE = re.compile(r"^(\d{4})$")
_YEAR_MONTH_RE = re.compile(r"^(\d{4})[-/](0[1-9]|1[0-2])$")


def read_day(value: object) -> date | None:
    """Parse supported read dates as UTC days; leave unknown dates neutral."""
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, date):
        return value
    elif isinstance(value, str):
        value = value.strip()
        if not value:
            return None
        year_match = _YEAR_ONLY_RE.fullmatch(value)
        if year_match:
            year = int(year_match.group(1))
            return date(year, 1, 1) if 1000 <= year <= 9999 else None
        month_match = _YEAR_MONTH_RE.fullmatch(value)
        if month_match:
            year = int(month_match.group(1))
            month = int(month_match.group(2))
            return date(year, month, 1) if 1000 <= year <= 9999 else None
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
        return parsed.astimezone(timezone.utc).date()
    except OverflowError:
        return None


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
