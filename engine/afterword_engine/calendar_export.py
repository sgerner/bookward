"""Stdlib RFC 5545 iCalendar (.ics) export for upcoming Bookward releases."""

from __future__ import annotations

import hashlib
import re
import sqlite3
from collections.abc import Iterable, Mapping
from datetime import UTC, date, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

from .identity import ReadIdentityIndex, book_row_exact_and_prefix_match_keys
from .ingestion import read_identity_rows_with_current_verified_work_ids
from .quality import _projected_verified_identity_row, with_read_candidate_isbns
from .recommendation_filters import _parse_release_date_sort_parts

UPCOMING_CALENDAR_PRODID = "-//Bookward//Upcoming Releases//EN"
UPCOMING_CALENDAR_SCOPES: tuple[str, ...] = ("all", "shortlist", "discover")

READING_CALENDAR_PRODID = "-//Bookward//Reading Calendar//EN"
READING_CALENDAR_CATEGORIES: tuple[str, ...] = (
    "releases",
    "loans",
    "holds",
    "deferrals",
)
_READING_CALENDAR_CATEGORY_SET = frozenset(READING_CALENDAR_CATEGORIES)
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_CRLF = "\r\n"


def reading_calendar_filename(*, now: datetime | None = None) -> str:
    """Build a UTC-dated .ics download filename for the unified reading calendar."""
    timestamp = (now or datetime.now(UTC)).astimezone(UTC)
    return f"bookward-reading-calendar-{timestamp.strftime('%Y-%m-%d')}.ics"


def parse_reading_calendar_categories(raw: str | None) -> tuple[str, ...]:
    """Parse and validate the optional comma-separated ``include`` query parameter."""
    if raw is None or not raw.strip():
        return READING_CALENDAR_CATEGORIES
    categories: list[str] = []
    for token in raw.split(","):
        cleaned = token.strip().lower()
        if not cleaned or cleaned not in _READING_CALENDAR_CATEGORY_SET:
            allowed = ", ".join(f"'{cat}'" for cat in READING_CALENDAR_CATEGORIES)
            raise ValueError(
                f"Unsupported calendar include category {cleaned!r}. Use any of {allowed}."
            )
        if cleaned not in categories:
            categories.append(cleaned)
    return tuple(categories)


def upcoming_calendar_filename(
    scope: str = "all",
    *,
    now: datetime | None = None,
) -> str:
    """Build a UTC-dated .ics download filename for the requested release scope."""
    timestamp = (now or datetime.now(UTC)).astimezone(UTC)
    normalized_scope = (scope or "all").strip().lower()
    date_stamp = timestamp.strftime("%Y-%m-%d")
    if normalized_scope in {"shortlist", "discover"}:
        return f"bookward-upcoming-{normalized_scope}-{date_stamp}.ics"
    return f"bookward-upcoming-releases-{date_stamp}.ics"


def escape_ical_text(value: str) -> str:
    """Escape RFC 5545 TEXT values (backslashes, semicolons, commas, and newlines)."""
    normalized = value.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = _CONTROL_CHARS_RE.sub("", normalized)
    return (
        cleaned.replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\n", "\\n")
    )


def fold_ical_line(line: str, max_octets: int = 75) -> str:
    """Fold a single iCalendar content line to at most ``max_octets`` UTF-8 bytes."""
    if max_octets < 2:
        raise ValueError("max_octets must be at least 2")
    raw = line.replace("\r\n", "").replace("\r", "").replace("\n", "")
    if len(raw.encode("utf-8")) <= max_octets:
        return raw

    segments: list[str] = []
    current_chars: list[str] = []
    current_bytes = 0
    limit = max_octets

    for ch in raw:
        ch_bytes = len(ch.encode("utf-8"))
        if current_chars and current_bytes + ch_bytes > limit:
            segments.append("".join(current_chars))
            current_chars = [ch]
            current_bytes = ch_bytes
            # Continuation lines carry a leading single-space octet.
            limit = max_octets - 1
        else:
            current_chars.append(ch)
            current_bytes += ch_bytes

    if current_chars:
        segments.append("".join(current_chars))

    if len(segments) <= 1:
        return segments[0] if segments else ""
    return segments[0] + "".join(f"{_CRLF} {segment}" for segment in segments[1:])


def upcoming_release_uid(
    candidate_id: Any,
    *,
    title: str = "",
    author: str = "",
    release_day: date | None = None,
) -> str:
    """Return a deterministic RFC 5545 UID for an upcoming release candidate."""
    if candidate_id is not None and not isinstance(candidate_id, bool):
        try:
            numeric_id = int(candidate_id)
        except (TypeError, ValueError):
            cleaned_id = str(candidate_id).strip()
            if cleaned_id:
                safe_id = re.sub(r"[^A-Za-z0-9._-]", "-", cleaned_id)
                return f"bookward-release-{safe_id}@bookward.local"
        else:
            if numeric_id > 0:
                return f"bookward-release-{numeric_id}@bookward.local"

    seed = f"{title.strip().casefold()}|{author.strip().casefold()}|{release_day.isoformat() if release_day else ''}"
    digest = hashlib.blake2b(seed.encode("utf-8"), digest_size=12).hexdigest()
    return f"bookward-release-{digest}@bookward.local"


def _extract_exact_release_day(item: Mapping[str, Any]) -> date | None:
    parts = _parse_release_date_sort_parts(
        item.get("release_date"),
        item.get("date_kind"),
    )
    if parts is None:
        return None
    year, month, day = parts
    if month is None or day is None:
        return None
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _clean_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _sanitize_http_url(value: Any) -> str | None:
    raw = _clean_text(value)
    if not raw or any(ch.isspace() for ch in raw) or _CONTROL_CHARS_RE.search(raw):
        return None
    parsed = urlsplit(raw)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        return None
    return raw


def _calendar_name_for_scope(scope: str) -> str:
    normalized = (scope or "all").strip().lower()
    if normalized == "shortlist":
        return "Bookward Upcoming Shortlist Releases"
    if normalized == "discover":
        return "Bookward Upcoming Discover Releases"
    return "Bookward Upcoming Releases"


def _build_event_description(item: Mapping[str, Any], release_day: date) -> str:
    lines: list[str] = []
    author = _clean_text(item.get("author"))
    if author:
        lines.append(f"Author: {author}")
    lines.append(f"Release date: {release_day.isoformat()}")

    status = _clean_text(item.get("status")).lower()
    if status in {"saved", "imported"}:
        lines.append("List: Shortlist")
    elif status == "recommended":
        lines.append("List: Discover")

    isbn = _clean_text(item.get("isbn13")) or _clean_text(item.get("isbn10")) or _clean_text(item.get("isbn"))
    if isbn:
        lines.append(f"ISBN: {isbn}")

    synopsis = _clean_text(item.get("synopsis")) or _clean_text(item.get("description"))
    if synopsis:
        if lines:
            lines.append("")
        lines.append(synopsis)

    return "\n".join(lines)


def _all_day_event(
    item: Mapping[str, Any],
    *,
    uid: str,
    dtstamp: str,
    day: date,
    summary: str,
    description: str,
    category: str,
) -> list[str]:
    lines = [
        "BEGIN:VEVENT",
        f"UID:{uid}",
        f"DTSTAMP:{dtstamp}",
        f"DTSTART;VALUE=DATE:{day.strftime('%Y%m%d')}",
        f"DTEND;VALUE=DATE:{(day + timedelta(days=1)).strftime('%Y%m%d')}",
        "TRANSP:TRANSPARENT",
        f"SUMMARY:{escape_ical_text(summary)}",
        f"DESCRIPTION:{escape_ical_text(description)}",
        f"CATEGORIES:{category}",
    ]
    source_url = _sanitize_http_url(item.get("source_url"))
    if source_url:
        lines.append(f"URL:{source_url}")
    lines.append("END:VEVENT")
    return lines


def _release_event(
    item: Mapping[str, Any], dtstamp: str
) -> tuple[date, str, str, list[str]] | None:
    """Return ``(day, summary, uid, lines)`` for a day-precision release."""
    release_day = _extract_exact_release_day(item)
    if release_day is None:
        return None
    title = _clean_text(item.get("title")) or "Untitled book"
    author = _clean_text(item.get("author"))
    summary = f"{title} — {author}" if author else title
    uid = upcoming_release_uid(
        item.get("id"), title=title, author=author, release_day=release_day
    )
    lines = _all_day_event(
        item,
        uid=uid,
        dtstamp=dtstamp,
        day=release_day,
        summary=summary,
        description=_build_event_description(item, release_day),
        category="Book Release",
    )
    return release_day, summary, uid, lines


def build_upcoming_releases_ics(
    items: Iterable[Mapping[str, Any]],
    *,
    scope: str = "all",
    now: datetime | None = None,
) -> str:
    """Serialize day-precision upcoming book releases as an RFC 5545 VCALENDAR."""
    dtstamp = (now or datetime.now(UTC)).astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    cal_name = _calendar_name_for_scope(scope)

    lines: list[str] = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:{UPCOMING_CALENDAR_PRODID}",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{escape_ical_text(cal_name)}",
    ]

    for item in items:
        event = _release_event(item, dtstamp)
        if event is not None:
            lines.extend(event[3])

    lines.append("END:VCALENDAR")
    return _CRLF.join(fold_ical_line(line) for line in lines) + _CRLF


def _deterministic_event_uid(
    prefix: str,
    record_id: Any,
    *,
    title: str = "",
    author: str = "",
    event_day: date | None = None,
) -> str:
    if record_id is not None and not isinstance(record_id, bool):
        try:
            numeric_id = int(record_id)
        except (TypeError, ValueError):
            cleaned_id = str(record_id).strip()
            if cleaned_id:
                safe_id = re.sub(r"[^A-Za-z0-9._-]", "-", cleaned_id)
                return f"bookward-{prefix}-{safe_id}@bookward.local"
        else:
            if numeric_id > 0:
                return f"bookward-{prefix}-{numeric_id}@bookward.local"

    seed = f"{prefix}|{title.strip().casefold()}|{author.strip().casefold()}|{event_day.isoformat() if event_day else ''}"
    digest = hashlib.blake2b(seed.encode("utf-8"), digest_size=12).hexdigest()
    return f"bookward-{prefix}-{digest}@bookward.local"


def loan_due_uid(
    loan_id: Any,
    *,
    title: str = "",
    author: str = "",
    due_day: date | None = None,
) -> str:
    """Return a deterministic RFC 5545 UID for an active book loan due date."""
    return _deterministic_event_uid(
        "loan", loan_id, title=title, author=author, event_day=due_day
    )


def hold_pickup_uid(
    loan_id: Any,
    *,
    title: str = "",
    author: str = "",
    expires_day: date | None = None,
) -> str:
    """Return a deterministic RFC 5545 UID for a library hold pickup expiration."""
    return _deterministic_event_uid(
        "hold", loan_id, title=title, author=author, event_day=expires_day
    )


def deferral_wakeup_uid(
    candidate_id: Any,
    *,
    title: str = "",
    author: str = "",
    defer_day: date | None = None,
) -> str:
    """Return a deterministic RFC 5545 UID for a snoozed/deferred candidate wakeup."""
    return _deterministic_event_uid(
        "deferral", candidate_id, title=title, author=author, event_day=defer_day
    )


def parse_iso_calendar_day(value: Any) -> date | None:
    """Parse a strict YYYY-MM-DD calendar date string, returning None if invalid."""
    raw = _clean_text(value)
    if not raw or not _ISO_DATE_RE.match(raw):
        return None
    try:
        day = date.fromisoformat(raw)
    except ValueError:
        return None
    # date.max has no following day for an all-day event's DTEND.
    return day if day < date.max else None


def _table_exists(con: sqlite3.Connection, table_name: str) -> bool:
    row = con.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (table_name,),
    ).fetchone()
    return row is not None


def fetch_active_loan_due_rows(con: sqlite3.Connection) -> list[dict[str, Any]]:
    """Query active loans (returned_at IS NULL, due_at IS NOT NULL) with book titles/authors."""
    if not _table_exists(con, "book_loans"):
        return []
    rows = con.execute(
        """
        SELECT
            bl.id,
            bl.candidate_id,
            bl.read_id,
            bl.direction,
            bl.counterparty,
            bl.loaned_at,
            bl.due_at,
            bl.note,
            COALESCE(NULLIF(TRIM(c.title), ''), NULLIF(TRIM(r.title), ''), 'Untitled book') AS title,
            COALESCE(NULLIF(TRIM(c.author), ''), NULLIF(TRIM(r.author), ''), '') AS author,
            COALESCE(NULLIF(TRIM(c.source_url), ''), '') AS source_url
        FROM book_loans bl
        LEFT JOIN candidates c ON c.id = bl.candidate_id
        LEFT JOIN reads r ON r.id = bl.read_id
        WHERE bl.returned_at IS NULL
          AND bl.direction != 'hold'
          AND bl.due_at IS NOT NULL
          AND TRIM(bl.due_at) != ''
        ORDER BY bl.due_at ASC, bl.id ASC
        """
    ).fetchall()
    return [dict(row) for row in rows]


def fetch_active_hold_pickup_rows(con: sqlite3.Connection) -> list[dict[str, Any]]:
    """Query active library holds with pickup_expires_at and joined book titles/authors."""
    if not _table_exists(con, "book_loans"):
        return []
    rows = con.execute(
        """
        SELECT
            bl.id,
            bl.candidate_id,
            bl.read_id,
            bl.direction,
            bl.counterparty,
            bl.loaned_at,
            bl.hold_status,
            bl.pickup_expires_at,
            bl.note,
            COALESCE(NULLIF(TRIM(c.title), ''), NULLIF(TRIM(r.title), ''), 'Untitled book') AS title,
            COALESCE(NULLIF(TRIM(c.author), ''), NULLIF(TRIM(r.author), ''), '') AS author,
            COALESCE(NULLIF(TRIM(c.source_url), ''), '') AS source_url
        FROM book_loans bl
        LEFT JOIN candidates c ON c.id = bl.candidate_id
        LEFT JOIN reads r ON r.id = bl.read_id
        WHERE bl.direction = 'hold'
          AND bl.returned_at IS NULL
          AND bl.pickup_expires_at IS NOT NULL
          AND TRIM(bl.pickup_expires_at) != ''
        ORDER BY bl.pickup_expires_at ASC, bl.id ASC
        """
    ).fetchall()
    return [dict(row) for row in rows]


def _read_index(con: sqlite3.Connection) -> ReadIdentityIndex:
    reads = [dict(row) for row in con.execute("SELECT * FROM reads")]
    metadata = [
        dict(row)
        for row in con.execute(
            "SELECT read_id,verified_work_id,identity_provider,identity_provider_id,"
            "identity_hash FROM read_metadata WHERE verified_work_id!=''"
        )
    ]
    return with_read_candidate_isbns(
        ReadIdentityIndex.from_reads(
            read_identity_rows_with_current_verified_work_ids(reads, metadata)
        ),
        con,
    )


def fetch_pending_deferral_rows(con: sqlite3.Connection) -> list[dict[str, Any]]:
    """Query snoozed candidates, leaving out books read since (as Waiting does)."""
    if not _table_exists(con, "candidates"):
        return []
    rows = con.execute(
        """
        SELECT
            c.id,
            COALESCE(NULLIF(TRIM(c.title), ''), 'Untitled book') AS title,
            COALESCE(NULLIF(TRIM(c.author), ''), '') AS author,
            c.status,
            c.dnf_reason,
            c.dnf_stopped_at,
            c.defer_until,
            c.defer_reason,
            c.defer_return_status,
            COALESCE(NULLIF(TRIM(c.source_url), ''), '') AS source_url,
            COALESCE(c.description, '') AS description,
            c.isbn13,
            c.isbn10,
            q.openlibrary_work_id AS quality_openlibrary_work_id,
            q.work_id AS quality_work_id,
            q.provider AS quality_provider,
            q.provider_id AS quality_provider_id,
            q.isbn13 AS quality_isbn13,
            q.isbn10 AS quality_isbn10,
            COALESCE(q.isbn_verified, 0) AS quality_isbn_verified,
            COALESCE(q.flags_json, '[]') AS flags_json,
            q.quality_status AS quality_status
        FROM candidates c
        LEFT JOIN candidate_quality q ON q.candidate_id = c.id
        WHERE c.status IN ('maybe_later', 'dnf')
          AND c.defer_until IS NOT NULL
          AND TRIM(c.defer_until) != ''
        ORDER BY c.defer_until ASC, c.id ASC
        """
    ).fetchall()
    if not rows:
        return []
    read_index = _read_index(con)
    return [
        item
        for item in map(dict, rows)
        if not read_index.matches(
            projected := _projected_verified_identity_row(item),
            candidate_keys=book_row_exact_and_prefix_match_keys(projected),
        )
    ]


def _build_loan_description(item: Mapping[str, Any], due_day: date) -> str:
    lines: list[str] = []
    author = _clean_text(item.get("author"))
    if author:
        lines.append(f"Author: {author}")
    lines.append(f"Due date: {due_day.isoformat()}")
    direction = _clean_text(item.get("direction")).lower()
    counterparty = _clean_text(item.get("counterparty"))
    if direction == "lent":
        lines.append(f"Lent to: {counterparty}" if counterparty else "Direction: Lent")
    else:
        lines.append(
            f"Borrowed from: {counterparty}" if counterparty else "Direction: Borrowed"
        )
    loaned_at = _clean_text(item.get("loaned_at"))
    if loaned_at:
        lines.append(f"Loaned on: {loaned_at}")
    note = _clean_text(item.get("note"))
    if note:
        lines.append("")
        lines.append(note)
    return "\n".join(lines)


def _build_hold_description(item: Mapping[str, Any], expires_day: date) -> str:
    lines: list[str] = []
    author = _clean_text(item.get("author"))
    if author:
        lines.append(f"Author: {author}")
    lines.append(f"Pickup expires: {expires_day.isoformat()}")
    counterparty = _clean_text(item.get("counterparty"))
    if counterparty:
        lines.append(f"Library: {counterparty}")
    hold_status = _clean_text(item.get("hold_status")).lower()
    if hold_status:
        lines.append(f"Hold status: {hold_status.capitalize()}")
    note = _clean_text(item.get("note"))
    if note:
        lines.append("")
        lines.append(note)
    return "\n".join(lines)


def _build_deferral_description(item: Mapping[str, Any], defer_day: date) -> str:
    lines: list[str] = []
    author = _clean_text(item.get("author"))
    if author:
        lines.append(f"Author: {author}")
    lines.append(f"Revisit date: {defer_day.isoformat()}")
    return_status = _clean_text(item.get("defer_return_status")).lower()
    if return_status in {"saved", "imported"}:
        lines.append("Returns to: Shortlist")
    else:
        lines.append("Returns to: Discover")
    stopped_at = _clean_text(item.get("dnf_stopped_at"))
    if stopped_at:
        lines.append(f"Stopped at: {stopped_at}")
    synopsis = _clean_text(item.get("synopsis")) or _clean_text(item.get("description"))
    if synopsis:
        lines.append("")
        lines.append(synopsis)
    return "\n".join(lines)


def build_reading_calendar_ics(
    *,
    releases: Iterable[Mapping[str, Any]] = (),
    loans: Iterable[Mapping[str, Any]] = (),
    holds: Iterable[Mapping[str, Any]] = (),
    deferrals: Iterable[Mapping[str, Any]] = (),
    now: datetime | None = None,
) -> str:
    """Serialize releases, loans, holds, and deferrals as one RFC 5545 VCALENDAR."""
    dtstamp = (now or datetime.now(UTC)).astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")

    # (event_day, category_rank, summary_casefold, uid, vevent_lines)
    events: list[tuple[date, int, str, str, list[str]]] = []

    for item in releases:
        event = _release_event(item, dtstamp)
        if event is not None:
            release_day, summary, uid, event_lines = event
            events.append((release_day, 3, summary.casefold(), uid, event_lines))

    for item in loans:
        due_day = parse_iso_calendar_day(item.get("due_at"))
        if due_day is None:
            continue
        title = _clean_text(item.get("title")) or "Untitled book"
        author = _clean_text(item.get("author"))
        direction = _clean_text(item.get("direction")).lower()
        prefix = "Lent book due" if direction == "lent" else "Loan due"
        summary = f"{prefix}: {title} — {author}" if author else f"{prefix}: {title}"
        uid = loan_due_uid(item.get("id"), title=title, author=author, due_day=due_day)
        event_lines = _all_day_event(
            item,
            uid=uid,
            dtstamp=dtstamp,
            day=due_day,
            summary=summary,
            description=_build_loan_description(item, due_day),
            category="Book Loan",
        )
        events.append((due_day, 1, summary.casefold(), uid, event_lines))

    for item in holds:
        expires_day = parse_iso_calendar_day(item.get("pickup_expires_at"))
        if expires_day is None:
            continue
        title = _clean_text(item.get("title")) or "Untitled book"
        author = _clean_text(item.get("author"))
        summary = (
            f"Hold pickup expires: {title} — {author}"
            if author
            else f"Hold pickup expires: {title}"
        )
        uid = hold_pickup_uid(
            item.get("id"), title=title, author=author, expires_day=expires_day
        )
        event_lines = _all_day_event(
            item,
            uid=uid,
            dtstamp=dtstamp,
            day=expires_day,
            summary=summary,
            description=_build_hold_description(item, expires_day),
            category="Library Hold",
        )
        events.append((expires_day, 0, summary.casefold(), uid, event_lines))

    for item in deferrals:
        defer_day = parse_iso_calendar_day(item.get("defer_until"))
        if defer_day is None:
            continue
        title = _clean_text(item.get("title")) or "Untitled book"
        author = _clean_text(item.get("author"))
        summary = f"Revisit: {title} — {author}" if author else f"Revisit: {title}"
        uid = deferral_wakeup_uid(
            item.get("id"), title=title, author=author, defer_day=defer_day
        )
        event_lines = _all_day_event(
            item,
            uid=uid,
            dtstamp=dtstamp,
            day=defer_day,
            summary=summary,
            description=_build_deferral_description(item, defer_day),
            category="Deferred Book",
        )
        events.append((defer_day, 2, summary.casefold(), uid, event_lines))

    events.sort(key=lambda entry: (entry[0], entry[1], entry[2], entry[3]))

    lines: list[str] = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:{READING_CALENDAR_PRODID}",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{escape_ical_text('Bookward Reading Calendar')}",
    ]
    for _, _, _, _, event_lines in events:
        lines.extend(event_lines)
    lines.append("END:VCALENDAR")
    return _CRLF.join(fold_ical_line(line) for line in lines) + _CRLF
