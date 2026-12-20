"""Stdlib RFC 5545 iCalendar (.ics) export for upcoming Bookward releases."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable, Mapping
from datetime import UTC, date, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

from .recommendation_filters import _parse_release_date_sort_parts

UPCOMING_CALENDAR_PRODID = "-//Bookward//Upcoming Releases//EN"
UPCOMING_CALENDAR_SCOPES: tuple[str, ...] = ("all", "shortlist", "discover")

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_CRLF = "\r\n"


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
        release_day = _extract_exact_release_day(item)
        if release_day is None:
            continue

        title = _clean_text(item.get("title")) or "Untitled book"
        author = _clean_text(item.get("author"))
        summary = f"{title} — {author}" if author else title
        next_day = release_day + timedelta(days=1)
        uid = upcoming_release_uid(
            item.get("id"),
            title=title,
            author=author,
            release_day=release_day,
        )
        description = _build_event_description(item, release_day)
        source_url = _sanitize_http_url(item.get("source_url"))

        lines.extend(
            [
                "BEGIN:VEVENT",
                f"UID:{uid}",
                f"DTSTAMP:{dtstamp}",
                f"DTSTART;VALUE=DATE:{release_day.strftime('%Y%m%d')}",
                f"DTEND;VALUE=DATE:{next_day.strftime('%Y%m%d')}",
                "TRANSP:TRANSPARENT",
                f"SUMMARY:{escape_ical_text(summary)}",
                f"DESCRIPTION:{escape_ical_text(description)}",
                "CATEGORIES:Book Release",
            ]
        )
        if source_url:
            lines.append(f"URL:{source_url}")
        lines.append("END:VEVENT")

    lines.append("END:VCALENDAR")
    return _CRLF.join(fold_ical_line(line) for line in lines) + _CRLF
