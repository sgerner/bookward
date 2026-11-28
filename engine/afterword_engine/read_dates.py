"""Date parsing shared by reading-history signals."""

import re
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime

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
