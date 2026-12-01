"""Date parsing and sync-window cutoffs shared by reading-history signals."""

from datetime import UTC, date, datetime, timedelta
from email.utils import parsedate_to_datetime

GOODREADS_RSS_SYNC_HOUR_UTC = 2
GOODREADS_RSS_SYNC_WINDOW = timedelta(hours=6)


def read_day(value: object) -> date | None:
    """Parse supported read dates as UTC days; leave unknown dates neutral."""
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, date):
        return value
    elif isinstance(value, str):
        value = value.strip()
        if (
            len(value) == 10
            and value[4] in ("-", "/")
            and value[7] == value[4]
            and value.isascii()
            and value[:4].isdigit()
            and value[5:7].isdigit()
            and value[8:10].isdigit()
        ):
            try:
                return date(int(value[:4]), int(value[5:7]), int(value[8:10]))
            except ValueError:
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
        parsed = parsed.replace(tzinfo=UTC)
    try:
        return parsed.astimezone(UTC).date()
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
        read_ts.replace(tzinfo=UTC)
        if read_ts.tzinfo is None
        else read_ts.astimezone(UTC)
    )
    start_of_day = datetime(
        utc_read.year, utc_read.month, utc_read.day, tzinfo=UTC
    )
    if created_ts is None:
        return start_of_day
    utc_created = (
        created_ts.replace(tzinfo=UTC)
        if created_ts.tzinfo is None
        else created_ts.astimezone(UTC)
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
