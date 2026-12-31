"""Libby / OverDrive Timeline CSV and JSON importer and loan persistence helpers."""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Any, TypedDict

from .book_format import normalize_book_format
from .book_loans import (
    MAX_LOAN_COUNTERPARTY_LENGTH,
    mark_active_loan_returned,
    upsert_active_loan,
)
from .database import (
    GOODREADS_SHELF_NAMES,
    candidate_defer_return_sql,
    is_on_shortlist,
    normalize_defer_return_status,
)
from .identity import book_identity, normalize_key
from .isbn import isbn_parts, normalize_isbn_identifier
from .publisher_metadata import normalize_publisher
from .shelf_acquisition import normalize_acquisition_source

LIBBY_TIMELINE_SOURCE = "libby_timeline"
MAX_LIBBY_EVENTS = 20_000
MAX_LIBBY_DIAGNOSTICS = 50
# Used when a borrow does not state its period ("21 days") in the details column.
DEFAULT_LIBBY_LOAN_DAYS = 21
LIBBY_RETURNED_SKIP_REASON = "Returned loan: Libby doesn't record whether it was finished"
_LOAN_DAYS_RE = re.compile(r"\b(\d{1,3})\s*days?\b", re.IGNORECASE)

LIBBY_ACTIVITY_HEADERS = frozenset({"activity", "activity type", "activity_type"})
LIBBY_LIBRARY_HEADERS = frozenset({"library", "library name", "library_name"})
LIBBY_TIMESTAMP_HEADERS = frozenset({"timestamp", "date", "activity date", "activity_date"})

_BORROW_ACTIVITIES = frozenset(
    {"borrowed", "borrow", "checked out", "checkout", "loaned", "loan"}
)
_RENEW_ACTIVITIES = frozenset({"renewed", "renew", "renewal"})
_RETURN_ACTIVITIES = frozenset(
    {
        "returned",
        "return",
        "loan returned",
        "returned early",
        "expired",
        "loan expired",
        "auto-returned",
        "auto returned",
    }
)
_HOLD_ACTIVITIES = frozenset(
    {"placed on hold", "placed hold", "hold", "hold placed", "on hold"}
)
_CANCEL_HOLD_ACTIVITIES = frozenset(
    {
        "canceled hold",
        "cancelled hold",
        "hold canceled",
        "hold cancelled",
        "removed hold",
        "hold expired",
    }
)

_HUMAN_DATETIME_FORMATS: tuple[str, ...] = (
    "%B %d, %Y %H:%M:%S",
    "%B %d, %Y %H:%M",
    "%B %d, %Y %I:%M:%S %p",
    "%B %d, %Y %I:%M %p",
    "%B %d, %Y, %H:%M:%S",
    "%B %d, %Y, %H:%M",
    "%B %d, %Y, %I:%M:%S %p",
    "%B %d, %Y, %I:%M %p",
    "%b %d, %Y %H:%M:%S",
    "%b %d, %Y %H:%M",
    "%b %d, %Y %I:%M:%S %p",
    "%b %d, %Y %I:%M %p",
    "%b %d, %Y, %H:%M:%S",
    "%b %d, %Y, %H:%M",
    "%b %d, %Y, %I:%M:%S %p",
    "%b %d, %Y, %I:%M %p",
    "%B %d, %Y",
    "%b %d, %Y",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%d",
    "%Y/%m/%d %H:%M:%S",
    "%Y/%m/%d %H:%M",
    "%Y/%m/%d",
    "%m/%d/%Y %H:%M:%S",
    "%m/%d/%Y %H:%M",
    "%m/%d/%Y %I:%M:%S %p",
    "%m/%d/%Y %I:%M %p",
    "%m/%d/%Y",
    # A raw export re-saved by a spreadsheet.
    "%m/%d/%y %H:%M",
    "%m/%d/%y",
)

_AUDIOBOOK_HINT_RE = re.compile(r"\b(audiobook|audio\s*book|overdrive\s+mp3)\b", re.IGNORECASE)
_EBOOK_HINT_RE = re.compile(r"\b(e-?book|epub|kindle|overdrive\s+read)\b", re.IGNORECASE)
_WS_RE = re.compile(r"\s+")


def _today() -> date:
    return datetime.now(UTC).date()


def _libby_loan_due(event: Mapping[str, Any]) -> date:
    stated = _LOAN_DAYS_RE.search(event["details"])
    days = int(stated.group(1)) if stated else DEFAULT_LIBBY_LOAN_DAYS
    return date.fromisoformat(event["iso_date"]) + timedelta(days=days)


def is_libby_timeline_csv_headers(headers: set[str]) -> bool:
    """Return True when normalized CSV headers match a Libby Timeline export."""
    return (
        "title" in headers
        and bool(headers & LIBBY_ACTIVITY_HEADERS)
        and bool(headers & LIBBY_LIBRARY_HEADERS)
        and bool(headers & LIBBY_TIMESTAMP_HEADERS)
    )


def _extract_text_field(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, Mapping):
        for key in ("text", "name", "title", "label", "value"):
            candidate = value.get(key)
            if isinstance(candidate, str) and candidate.strip():
                return candidate.strip()
        return ""
    if isinstance(value, (list, tuple)):
        parts = [_extract_text_field(item) for item in value]
        return ", ".join(part for part in parts if part)
    return str(value).strip()


def _normalize_libby_activity(value: object) -> str | None:
    raw = _WS_RE.sub(" ", _extract_text_field(value)).strip().casefold()
    if not raw:
        return None
    if raw in _BORROW_ACTIVITIES:
        return "borrowed"
    if raw in _RENEW_ACTIVITIES:
        return "renewed"
    if raw in _RETURN_ACTIVITIES:
        return "returned"
    if raw in _HOLD_ACTIVITIES:
        return "hold"
    if raw in _CANCEL_HOLD_ACTIVITIES:
        return "canceled_hold"
    return None


def _parse_libby_timestamp(value: object) -> tuple[datetime, str] | None:
    """Parse a Libby timestamp (epoch ms/s, ISO 8601, or human date) to (utc_dt, YYYY-MM-DD)."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        numeric = float(value)
        if not (numeric == numeric) or numeric <= 0:
            return None
        seconds = numeric / 1000.0 if numeric >= 100_000_000_000 else numeric
        try:
            dt = datetime.fromtimestamp(seconds, tz=UTC)
        except (OSError, OverflowError, ValueError):
            return None
        return dt, dt.date().isoformat()

    raw = _WS_RE.sub(" ", str(value)).strip()
    if not raw:
        return None

    if re.fullmatch(r"\d+(?:\.\d+)?", raw):
        try:
            numeric = float(raw)
        except ValueError:
            return None
        if numeric >= 100_000_000:
            seconds = numeric / 1000.0 if numeric >= 100_000_000_000 else numeric
            try:
                dt = datetime.fromtimestamp(seconds, tz=UTC)
            except (OSError, OverflowError, ValueError):
                return None
            return dt, dt.date().isoformat()
        return None

    iso_candidate = raw[:-1] + "+00:00" if raw.endswith(("Z", "z")) else raw
    try:
        parsed_iso = datetime.fromisoformat(iso_candidate)
        if parsed_iso.tzinfo is None:
            parsed_iso = parsed_iso.replace(tzinfo=UTC)
        else:
            parsed_iso = parsed_iso.astimezone(UTC)
        return parsed_iso, parsed_iso.date().isoformat()
    except ValueError:
        pass

    # Strip trailing timezone abbreviations like "UTC", "EST", "PDT"
    cleaned = re.sub(r"\s+(?![AP]M$)[A-Z]{2,4}$", "", raw)
    for fmt in _HUMAN_DATETIME_FORMATS:
        try:
            parsed = datetime.strptime(cleaned, fmt).replace(tzinfo=UTC)
            return parsed, parsed.date().isoformat()
        except ValueError:
            continue
    return None


def _extract_libby_format(raw_format: object, details: str = "", cover: object = None) -> str | None:
    candidates: list[str] = []
    if isinstance(raw_format, Mapping):
        for key in ("id", "name", "format", "type", "text"):
            val = raw_format.get(key)
            if isinstance(val, str) and val.strip():
                candidates.append(val.strip())
    elif raw_format is not None:
        text = str(raw_format).strip()
        if text:
            candidates.append(text)

    if isinstance(cover, Mapping):
        for key in ("format", "contentType", "type"):
            val = cover.get(key)
            if isinstance(val, str) and val.strip():
                candidates.append(val.strip())

    for candidate in candidates:
        normalized = normalize_book_format(candidate)
        if normalized in {"ebook", "audiobook"}:
            return normalized
        if _AUDIOBOOK_HINT_RE.search(candidate):
            return "audiobook"
        if _EBOOK_HINT_RE.search(candidate):
            return "ebook"

    if details:
        if _AUDIOBOOK_HINT_RE.search(details):
            return "audiobook"
        if _EBOOK_HINT_RE.search(details):
            return "ebook"
    return None


def format_libby_acquisition_source(library: str) -> str:
    """Format a Libby acquisition_source guaranteed to match isLibraryAcquisitionSource."""
    cleaned = _WS_RE.sub(" ", (library or "")).strip()
    if not cleaned:
        return "Libby"
    if "libby" in cleaned.casefold():
        return normalize_acquisition_source(cleaned) or "Libby"
    formatted = f"Libby ({cleaned})"
    return normalize_acquisition_source(formatted) or "Libby"


def _format_libby_counterparty(library: str) -> str:
    source = format_libby_acquisition_source(library)
    return source[:MAX_LOAN_COUNTERPARTY_LENGTH]


def _normalize_libby_counterparty(value: str) -> str:
    return _WS_RE.sub(" ", (value or "")).strip().casefold()


def _libby_counterparty_matches_return(
    active_counterparty: str,
    closed_counterparties: Sequence[str],
) -> bool:
    normalized_active = _normalize_libby_counterparty(active_counterparty)
    if "libby" not in normalized_active:
        return False
    normalized_closed = [
        _normalize_libby_counterparty(cp)
        for cp in closed_counterparties
        if str(cp or "").strip()
    ]
    if not normalized_closed:
        return True
    if normalized_active == "libby" or "libby" in normalized_closed:
        return True
    return normalized_active in normalized_closed


def _libby_work_key(title: str, author: str) -> tuple[str, ...]:
    identity = book_identity(title, author)
    title_part, _, author_part = identity.partition("\x1f")
    if title_part and author_part:
        return ("identity", identity)
    return ("literal", title, author)


def _append_diagnostic(
    bucket: list[dict[str, Any]],
    *,
    row_number: int,
    title: str,
    reason: str,
    raw_value: str = "",
) -> None:
    if len(bucket) >= MAX_LIBBY_DIAGNOSTICS:
        return
    bucket.append(
        {
            "row_number": row_number,
            "title": (title or "(untitled)")[:200],
            "reason": reason[:240],
            "raw_value": str(raw_value or "")[:160],
        }
    )


def _looks_like_libby_event_dict(item: object) -> bool:
    if not isinstance(item, Mapping):
        return False
    keys = {str(k).strip().casefold() for k in item}
    has_activity = bool(keys & {"activity", "activitytype", "activity_type", "activity type"})
    has_context = bool(keys & {"title", "timestamp", "library", "libraryname", "library_name"})
    return has_activity and has_context


def try_parse_libby_timeline_json(
    content: bytes,
    *,
    batch_yield: Callable[[], None] | None = None,
) -> dict[str, Any] | None:
    """Detect and parse a Libby Timeline JSON export, or return None if not Libby JSON."""
    stripped = content.lstrip()
    if not stripped or stripped[:1] not in (b"{", b"["):
        return None
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("Libby JSON must be valid UTF-8") from exc
    try:
        payload = json.loads(text)
    except (json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("Libby JSON is malformed") from exc

    events_raw: list[Any] | None = None
    if isinstance(payload, Mapping):
        if payload.get("format") == "bookward_epub_metadata_v1":
            return None
        for key in ("timeline", "activities", "items"):
            candidate = payload.get(key)
            if isinstance(candidate, list):
                if not candidate or any(_looks_like_libby_event_dict(item) for item in candidate):
                    events_raw = candidate
                    break
        if events_raw is None:
            return None
    elif isinstance(payload, list):
        if not payload or not any(_looks_like_libby_event_dict(item) for item in payload):
            return None
        events_raw = payload
    else:
        return None

    normalized_events: list[tuple[int, Mapping[str, Any]]] = []
    for idx, entry in enumerate(events_raw, start=1):
        if idx > MAX_LIBBY_EVENTS:
            raise ValueError("CSV exceeds the 20,000-book limit")
        if batch_yield is not None and idx % 25 == 0:
            batch_yield()
        if isinstance(entry, Mapping):
            normalized_events.append((idx, entry))
        else:
            normalized_events.append((idx, {}))
    return _fold_libby_events(normalized_events, batch_yield=batch_yield)


def parse_libby_timeline_csv_rows(
    normalized_headers: list[str],
    row_iter: Iterable[Sequence[object]],
    *,
    batch_yield: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """Parse Libby Timeline rows from an opened CSV/TSV reader."""
    normalized_events: list[tuple[int, dict[str, Any]]] = []
    for row_number, raw_cells in enumerate(row_iter, start=2):
        if row_number > MAX_LIBBY_EVENTS + 1:
            raise ValueError("CSV exceeds the 20,000-book limit")
        if batch_yield is not None and row_number % 25 == 0:
            batch_yield()
        if not any(bool(str(cell or "").strip()) for cell in raw_cells):
            continue
        row_map: dict[str, Any] = {}
        for header, cell in zip(normalized_headers, raw_cells):
            if not header:
                continue
            val = str(cell or "").strip()
            if val and not row_map.get(header):
                row_map[header] = val
        normalized_events.append((row_number, row_map))
    return _fold_libby_events(normalized_events, batch_yield=batch_yield)


def _lookup_event_field(event: Mapping[str, Any], *names: str) -> object:
    for name in names:
        if name in event and event[name] not in (None, ""):
            return event[name]
    lowered = {str(k).strip().casefold(): v for k, v in event.items()}
    for name in names:
        key = name.casefold()
        if key in lowered and lowered[key] not in (None, ""):
            return lowered[key]
    return None


def _fold_libby_events(
    indexed_events: Sequence[tuple[int, Mapping[str, Any]]],
    *,
    batch_yield: Callable[[], None] | None = None,
) -> dict[str, Any]:
    total_rows = 0
    skipped = 0
    skip_reasons: list[dict[str, Any]] = []
    duplicates_merged = 0
    duplicate_rows: list[dict[str, Any]] = []

    grouped_events: dict[tuple[str, ...], list[dict[str, Any]]] = {}

    for idx, (row_number, event) in enumerate(indexed_events, start=1):
        if batch_yield is not None and idx % 25 == 0:
            batch_yield()
        total_rows += 1

        title = _extract_text_field(_lookup_event_field(event, "title", "book title", "book_title"))
        raw_author = _lookup_event_field(event, "author", "authors", "creator")
        author = _extract_text_field(raw_author) or "Unknown author"
        raw_activity = _lookup_event_field(event, "activity", "activity type", "activity_type", "activityType")
        raw_timestamp = _lookup_event_field(
            event, "timestamp", "date", "activity date", "activity_date", "activityDate"
        )
        library = _extract_text_field(
            _lookup_event_field(event, "library", "library name", "library_name", "libraryName")
        )
        publisher = _extract_text_field(_lookup_event_field(event, "publisher"))
        raw_isbn = _extract_text_field(_lookup_event_field(event, "isbn", "isbn13", "isbn10"))
        details = _extract_text_field(_lookup_event_field(event, "details", "detail", "note"))
        raw_format = _lookup_event_field(event, "format", "media type", "media_type", "type")
        raw_cover = _lookup_event_field(event, "cover")

        cover_format = raw_cover.get("format") if isinstance(raw_cover, Mapping) else None
        if "magazine" in f"{raw_format} {cover_format}".casefold():
            skipped += 1
            _append_diagnostic(
                skip_reasons,
                row_number=row_number,
                title=title,
                reason="Magazines are not imported",
            )
            continue

        if not title:
            skipped += 1
            _append_diagnostic(
                skip_reasons,
                row_number=row_number,
                title="(untitled)",
                reason="Missing title",
            )
            continue

        activity_text = _extract_text_field(raw_activity)
        activity = _normalize_libby_activity(raw_activity)
        if activity is None:
            skipped += 1
            reason = (
                f"Unsupported activity type: {activity_text}"
                if activity_text
                else "Missing activity type"
            )
            _append_diagnostic(
                skip_reasons,
                row_number=row_number,
                title=title,
                reason=reason,
                raw_value=activity_text,
            )
            continue

        parsed_ts = _parse_libby_timestamp(raw_timestamp)
        if parsed_ts is None:
            skipped += 1
            raw_ts_str = "" if raw_timestamp is None else str(raw_timestamp).strip()
            reason = "Malformed timestamp" if raw_ts_str else "Missing timestamp"
            _append_diagnostic(
                skip_reasons,
                row_number=row_number,
                title=title,
                reason=reason,
                raw_value=raw_ts_str,
            )
            continue

        dt_utc, iso_date = parsed_ts
        isbn13, isbn10 = isbn_parts(raw_isbn)
        isbn = isbn13 or isbn10 or normalize_isbn_identifier(raw_isbn)
        book_format = _extract_libby_format(raw_format, details=details, cover=raw_cover)

        work_key = _libby_work_key(title, author)
        grouped_events.setdefault(work_key, []).append(
            {
                "row_number": row_number,
                "title": title,
                "author": author,
                "publisher": publisher,
                "isbn": isbn,
                "activity": activity,
                "raw_activity": activity_text,
                "dt_utc": dt_utc,
                "iso_date": iso_date,
                "library": library,
                "details": details,
                "book_format": book_format,
            }
        )

    shelf_rows: list[tuple[Any, ...]] = []
    shelf_counts: dict[str, int] = {name: 0 for name in GOODREADS_SHELF_NAMES}
    loan_operations: list[dict[str, Any]] = []
    active_loans = 0
    active_holds = 0

    for work_key, events in grouped_events.items():
        events.sort(key=lambda item: (item["dt_utc"], item["row_number"]))

        if len(events) > 1:
            duplicates_merged += len(events) - 1
            for merged_event in events[1:]:
                _append_diagnostic(
                    duplicate_rows,
                    row_number=merged_event["row_number"],
                    title=merged_event["title"],
                    reason=f"Merged timeline event ({merged_event['raw_activity'] or merged_event['activity']})",
                    raw_value=merged_event["iso_date"],
                )

        # Pick canonical metadata across the book's timeline events.
        title = next((ev["title"] for ev in events if ev["title"]), events[0]["title"])
        author = next(
            (ev["author"] for ev in events if ev["author"] and ev["author"] != "Unknown author"),
            events[0]["author"],
        )
        isbn = next((ev["isbn"] for ev in events if ev["isbn"]), "")
        book_publisher = normalize_publisher(
            next((ev["publisher"] for ev in events if ev["publisher"]), None)
        )
        book_format = next((ev["book_format"] for ev in reversed(events) if ev["book_format"]), None)

        by_library: dict[str, list[dict[str, Any]]] = {}
        for ev in events:
            lib_key = _format_libby_counterparty(ev["library"]).casefold()
            by_library.setdefault(lib_key, []).append(ev)

        # Classify each library's latest state independently before merging across libraries.
        active_loan_states: list[dict[str, Any]] = []
        active_hold_states: list[dict[str, Any]] = []
        closed_states: list[dict[str, Any]] = []

        for lib_events in by_library.values():
            lib_latest = lib_events[-1]
            lib_act = lib_latest["activity"]
            lib_name = next((ev["library"] for ev in reversed(lib_events) if ev["library"]), "")
            lib_counterparty = _format_libby_counterparty(lib_name)
            lib_acq_source = format_libby_acquisition_source(lib_name)
            lib_format = (
                next((ev["book_format"] for ev in reversed(lib_events) if ev["book_format"]), None)
                or book_format
            )

            lib_returned_on: str | None = None
            if lib_act in {"returned", "canceled_hold"}:
                lib_returned_on = lib_latest["iso_date"]
            elif lib_act in {"borrowed", "renewed"} and _libby_loan_due(lib_latest) < _today():
                # Libby need not log a return when a loan simply lapses.
                lib_returned_on = _libby_loan_due(lib_latest).isoformat()

            if lib_returned_on is not None:
                closed_states.append(
                    {
                        "latest_event": lib_latest,
                        "counterparty": lib_counterparty,
                        "acquisition_source": lib_acq_source,
                        "book_format": lib_format,
                        "returned_on": lib_returned_on,
                        "is_returned_loan": lib_act != "canceled_hold",
                    }
                )
            elif lib_act in {"borrowed", "renewed"}:
                # Find the start of the active borrow cycle at this library.
                active_borrow_date = lib_latest["iso_date"]
                for ev in reversed(lib_events):
                    if ev["activity"] == "borrowed":
                        active_borrow_date = ev["iso_date"]
                        break
                    if ev["activity"] == "returned":
                        break
                active_loan_states.append(
                    {
                        "latest_event": lib_latest,
                        "counterparty": lib_counterparty,
                        "acquisition_source": lib_acq_source,
                        "book_format": lib_format,
                        "active_borrow_date": active_borrow_date,
                    }
                )
            elif lib_act == "hold":
                active_hold_states.append(
                    {
                        "latest_event": lib_latest,
                        "counterparty": lib_counterparty,
                        "acquisition_source": lib_acq_source,
                        "book_format": lib_format,
                        "hold_date": lib_latest["iso_date"],
                    }
                )

        def _state_recency(state: Mapping[str, Any]) -> tuple[datetime, int]:
            ev = state["latest_event"]
            return (ev["dt_utc"], ev["row_number"])

        if active_loan_states:
            winner = max(active_loan_states, key=_state_recency)
            shelf_rows.append(
                (
                    "currently-reading",
                    title,
                    author,
                    "",
                    isbn or None,
                    winner["active_borrow_date"],
                    "",
                    0,
                    winner["book_format"],
                )
            )
            shelf_counts["currently-reading"] += 1
            loan_operations.append(
                {
                    "action": "upsert",
                    "direction": "borrowed",
                    "counterparty": winner["counterparty"],
                    "loaned_at": winner["active_borrow_date"],
                    "hold_status": None,
                    "title": title,
                    "author": author,
                    "isbn": isbn,
                    "publisher": book_publisher,
                    "book_format": winner["book_format"],
                    "acquisition_source": winner["acquisition_source"],
                }
            )
            active_loans += 1
        elif active_hold_states:
            winner = max(active_hold_states, key=_state_recency)
            shelf_rows.append(
                (
                    "to-read",
                    title,
                    author,
                    "",
                    isbn or None,
                    winner["hold_date"],
                    "",
                    0,
                    winner["book_format"],
                )
            )
            shelf_counts["to-read"] += 1
            loan_operations.append(
                {
                    "action": "upsert",
                    "direction": "hold",
                    "counterparty": winner["counterparty"],
                    "loaned_at": winner["hold_date"],
                    "hold_status": "waiting",
                    "title": title,
                    "author": author,
                    "isbn": isbn,
                    "publisher": book_publisher,
                    "book_format": winner["book_format"],
                    "acquisition_source": winner["acquisition_source"],
                }
            )
            active_holds += 1
        elif closed_states:
            winner = max(closed_states, key=_state_recency)
            closed_counterparties = list(
                dict.fromkeys(state["counterparty"] for state in closed_states)
            )
            # A return says nothing about reading, so it only closes the loan:
            # no read, read date, completion or shelf entry.
            loan_operations.append(
                {
                    "action": "return",
                    "returned_at": winner["returned_on"],
                    "title": title,
                    "author": author,
                    "isbn": isbn,
                    "counterparty": winner["counterparty"],
                    "counterparties": closed_counterparties,
                }
            )
            returned_loan_states = [
                state for state in closed_states if state["is_returned_loan"]
            ]
            if returned_loan_states:
                returned_winner = max(returned_loan_states, key=_state_recency)
                skipped += 1
                _append_diagnostic(
                    skip_reasons,
                    row_number=returned_winner["latest_event"]["row_number"],
                    title=title,
                    reason=LIBBY_RETURNED_SKIP_REASON,
                )

    return {
        "source": LIBBY_TIMELINE_SOURCE,
        "has_shelf_column": True,
        "shelf_rows": shelf_rows,
        "shelf_counts": shelf_counts,
        # Borrowing is not reading: a Libby timeline never adds to reading history.
        "parsed_reads": {},
        "raw_read_keys": [],
        "loan_operations": loan_operations,
        "active_loans": active_loans,
        "active_holds": active_holds,
        "total_rows": total_rows,
        "ready_to_import": 0,
        "duplicates_merged": duplicates_merged,
        "skipped": skipped,
        "invalid_ratings": 0,
        "importable_invalid_ratings": 0,
        "unique_tags": 0,
        "tagged_books": 0,
        "skip_reasons": skip_reasons,
        "truncated_skips": skipped > len(skip_reasons),
        "invalid_rating_rows": [],
        "truncated_invalid_ratings": False,
        "duplicate_rows": duplicate_rows,
        "truncated_duplicates": duplicates_merged > len(duplicate_rows),
    }


def _find_matching_read_id(
    con: sqlite3.Connection,
    *,
    title: str,
    author: str,
    isbn: str,
) -> int | None:
    target_identity = book_identity(title, author)
    target_isbn13, target_isbn10 = isbn_parts(isbn)
    rows = con.execute("SELECT id, title, author, isbn FROM reads").fetchall()
    for row in rows:
        if book_identity(row["title"], row["author"]) == target_identity:
            return int(row["id"])
        if target_isbn13 or target_isbn10:
            row_isbn13, row_isbn10 = isbn_parts(row["isbn"])
            if (target_isbn13 and row_isbn13 == target_isbn13) or (
                target_isbn10 and row_isbn10 == target_isbn10
            ):
                return int(row["id"])
    return None


_SAVED_CANDIDATE_STATUSES = frozenset({"saved", "imported"})
_PROMOTABLE_CANDIDATE_STATUSES = frozenset({"recommended", "new"})
_INACTIVE_CANDIDATE_STATUSES = frozenset({"hidden", "rejected", "dnf"})


class _MatchedCandidate(TypedDict):
    id: int
    status: str
    defer_return_status: str | None
    normalized_key: str
    is_exact_key: bool


def _candidate_status_priority(
    status: str,
    defer_return_status: str | None = None,
) -> int:
    normalized = str(status or "").strip().casefold()
    normalized_defer_return = normalize_defer_return_status(defer_return_status)
    if normalized in _SAVED_CANDIDATE_STATUSES:
        return 0
    if is_on_shortlist(normalized, normalized_defer_return):
        return 1
    if normalized in _PROMOTABLE_CANDIDATE_STATUSES:
        return 2
    if normalized in _INACTIVE_CANDIDATE_STATUSES:
        return 4
    return 3


def _find_matching_candidates(
    con: sqlite3.Connection,
    *,
    title: str,
    author: str,
    isbn: str,
) -> list[_MatchedCandidate]:
    key = normalize_key(title, author)
    target_identity = book_identity(title, author)
    target_isbn13, target_isbn10 = isbn_parts(isbn)
    defer_return_sql = candidate_defer_return_sql(con)
    rows = con.execute(
        "SELECT c.id, c.title, c.author, c.isbn13, c.isbn10, c.status, "
        f"{defer_return_sql} AS defer_return_status, c.normalized_key "
        "FROM candidates c"
    ).fetchall()
    matches: list[_MatchedCandidate] = []
    for row in rows:
        row_key = str(row["normalized_key"] or "")
        is_exact_key = row_key == key
        matched = is_exact_key or book_identity(row["title"], row["author"]) == target_identity
        if not matched and (target_isbn13 or target_isbn10):
            row_isbn13, row_isbn10 = isbn_parts(row["isbn13"], row["isbn10"])
            matched = bool(
                (target_isbn13 and row_isbn13 == target_isbn13)
                or (target_isbn10 and row_isbn10 == target_isbn10)
            )
        if matched:
            matches.append(
                {
                    "id": int(row["id"]),
                    "status": str(row["status"] or "").strip().casefold(),
                    "defer_return_status": normalize_defer_return_status(
                        row["defer_return_status"]
                    ),
                    "normalized_key": row_key,
                    "is_exact_key": is_exact_key,
                }
            )
    matches.sort(
        key=lambda item: (
            _candidate_status_priority(item["status"], item["defer_return_status"]),
            0 if item["is_exact_key"] else 1,
            item["id"],
        )
    )
    return matches


def _find_matching_candidate_id(
    con: sqlite3.Connection,
    *,
    title: str,
    author: str,
    isbn: str,
) -> int | None:
    matches = _find_matching_candidates(con, title=title, author=author, isbn=isbn)
    return matches[0]["id"] if matches else None


def _is_candidate_user_dismissed(con: sqlite3.Connection, candidate_id: int) -> bool:
    from .quality import _HIDDEN_USER_DISMISSAL_GUARD_SQL

    try:
        not_dismissed = con.execute(
            f"SELECT 1 FROM candidates c WHERE c.id=? AND ({_HIDDEN_USER_DISMISSAL_GUARD_SQL})",
            (int(candidate_id),),
        ).fetchone()
        return not_dismissed is None
    except sqlite3.OperationalError:
        try:
            latest = con.execute(
                "SELECT action FROM feedback WHERE candidate_id=? ORDER BY id DESC LIMIT 1",
                (int(candidate_id),),
            ).fetchone()
        except sqlite3.OperationalError:
            return False
        return latest is not None and str(latest["action"] or "").strip().casefold() in {
            "reject",
            "maybe_later",
            "dnf",
        }


def _promote_candidate_to_saved(con: sqlite3.Connection, candidate_id: int) -> None:
    con.execute(
        "UPDATE candidates SET status='saved', updated_at=CURRENT_TIMESTAMP WHERE id=?",
        (int(candidate_id),),
    )


def _fetch_active_loans(
    con: sqlite3.Connection,
    *,
    read_id: int | None,
    candidate_ids: Sequence[int],
) -> list[sqlite3.Row]:
    clauses: list[str] = []
    params: list[int] = []
    if read_id is not None:
        clauses.append("read_id=?")
        params.append(int(read_id))
    unique_cids = list(dict.fromkeys(int(cid) for cid in candidate_ids))
    if unique_cids:
        marks = ",".join("?" for _ in unique_cids)
        clauses.append(f"candidate_id IN ({marks})")
        params.extend(unique_cids)
    if not clauses:
        return []
    return con.execute(
        "SELECT id, read_id, candidate_id, counterparty, loaned_at, note "
        "FROM book_loans "
        f"WHERE returned_at IS NULL AND ({' OR '.join(clauses)}) "
        "ORDER BY id",
        params,
    ).fetchall()


def _ensure_libby_candidate(
    con: sqlite3.Connection,
    *,
    title: str,
    author: str,
    isbn: str,
    publisher: str | None = None,
    book_format: str | None,
    acquisition_source: str,
    loaned_at: str,
) -> int:
    from .scoring import _ensure_manual_check_source

    source_id = _ensure_manual_check_source(con)
    key = normalize_key(title, author)
    isbn13, isbn10 = isbn_parts(isbn)
    cand_cols = {
        str(col[1])
        for col in con.execute("PRAGMA table_info(candidates)").fetchall()
    }
    cols = [
        "title",
        "author",
        "description",
        "cover_url",
        "source_url",
        "source_id",
        "status",
        "isbn13",
        "isbn10",
        "normalized_key",
    ]
    vals: list[Any] = [
        title,
        author,
        "",
        "",
        "",
        source_id,
        "saved",
        isbn13,
        isbn10,
        key,
    ]
    if "book_format" in cand_cols and book_format:
        cols.append("book_format")
        vals.append(book_format)
    clean_publisher = normalize_publisher(publisher)
    if "publisher" in cand_cols and clean_publisher:
        cols.append("publisher")
        vals.append(clean_publisher)
    if "acquisition_source" in cand_cols and acquisition_source:
        cols.append("acquisition_source")
        vals.append(acquisition_source)
    if "acquired_at" in cand_cols and loaned_at:
        cols.append("acquired_at")
        vals.append(loaned_at)
    placeholders = ",".join("?" for _ in cols)
    cursor = con.execute(
        f"INSERT INTO candidates ({', '.join(cols)}) VALUES ({placeholders})",
        vals,
    )
    assert cursor.lastrowid is not None
    return int(cursor.lastrowid)


def _existing_active_loan_note(
    con: sqlite3.Connection,
    *,
    read_id: int | None = None,
    candidate_id: int | None = None,
    candidate_ids: Sequence[int] = (),
) -> str:
    if read_id is not None:
        row = con.execute(
            "SELECT note FROM book_loans WHERE read_id=? AND returned_at IS NULL",
            (int(read_id),),
        ).fetchone()
        if row is not None and str(row["note"] or "").strip():
            return str(row["note"])
    ordered_cids: list[int] = []
    if candidate_id is not None:
        ordered_cids.append(int(candidate_id))
    for cid in candidate_ids:
        int_cid = int(cid)
        if int_cid not in ordered_cids:
            ordered_cids.append(int_cid)
    for cid in ordered_cids:
        row = con.execute(
            "SELECT note FROM book_loans WHERE candidate_id=? AND returned_at IS NULL",
            (cid,),
        ).fetchone()
        if row is not None and str(row["note"] or "").strip():
            return str(row["note"])
    return ""


def persist_imported_book_loans(
    con: sqlite3.Connection,
    loan_operations: Sequence[Mapping[str, Any]],
) -> None:
    """Persist Libby active loans, holds, and returns inside the active import transaction."""
    if not loan_operations:
        return
    table_exists = con.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='book_loans'"
    ).fetchone()
    if table_exists is None:
        return

    for op in loan_operations:
        action = str(op.get("action") or "")
        title = str(op.get("title") or "").strip()
        author = str(op.get("author") or "").strip() or "Unknown author"
        isbn = str(op.get("isbn") or "").strip()
        if not title:
            continue
        # Nothing to close, so skip the whole-library match below.
        if action == "return" and not con.execute(
            "SELECT 1 FROM book_loans WHERE returned_at IS NULL "
            "AND counterparty LIKE '%libby%' LIMIT 1"
        ).fetchone():
            continue

        read_id = _find_matching_read_id(con, title=title, author=author, isbn=isbn)
        matching_candidates = _find_matching_candidates(
            con, title=title, author=author, isbn=isbn
        )
        candidate_ids = [cand["id"] for cand in matching_candidates]

        # Never overwrite or close a loan the user recorded themselves, or one
        # newer than this (possibly stale) export.
        active = _fetch_active_loans(
            con,
            read_id=read_id,
            candidate_ids=candidate_ids,
        )
        event_date = str(op.get("returned_at") or op.get("loaned_at") or "")
        if any(
            "libby" not in str(loan["counterparty"]).casefold()
            or str(loan["loaned_at"] or "") > event_date
            for loan in active
        ):
            continue

        if action == "return":
            returned_at = str(op.get("returned_at") or "").strip() or None
            raw_closed = op.get("counterparties")
            if isinstance(raw_closed, Sequence) and not isinstance(raw_closed, (str, bytes)):
                closed_counterparties = [str(cp) for cp in raw_closed if str(cp or "").strip()]
            elif op.get("counterparty"):
                closed_counterparties = [str(op["counterparty"])]
            else:
                closed_counterparties = []
            for loan in active:
                if not _libby_counterparty_matches_return(
                    str(loan["counterparty"] or ""),
                    closed_counterparties,
                ):
                    continue
                if loan["read_id"] is not None:
                    mark_active_loan_returned(
                        con, read_id=int(loan["read_id"]), returned_at=returned_at
                    )
                elif loan["candidate_id"] is not None:
                    mark_active_loan_returned(
                        con, candidate_id=int(loan["candidate_id"]), returned_at=returned_at
                    )
            continue

        if action == "upsert":
            direction = str(op.get("direction") or "")
            counterparty = str(op.get("counterparty") or "Libby")
            loaned_at = str(op.get("loaned_at") or "").strip() or None
            hold_status = op.get("hold_status")
            clean_publisher = normalize_publisher(op.get("publisher"))
            preserved_note = _existing_active_loan_note(
                con,
                read_id=read_id,
                candidate_ids=candidate_ids,
            )

            if read_id is not None:
                if clean_publisher:
                    read_cols = {
                        str(col[1])
                        for col in con.execute("PRAGMA table_info(reads)").fetchall()
                    }
                    if "publisher" in read_cols:
                        con.execute(
                            "UPDATE reads SET publisher=? "
                            "WHERE id=? AND (publisher IS NULL OR TRIM(publisher)='')",
                            (clean_publisher, read_id),
                        )
                # If a prior active loan was attached only to any sibling candidate, close it
                # before attaching to the read so there are never duplicate active loans.
                for cid in candidate_ids:
                    cand_only = con.execute(
                        "SELECT id FROM book_loans "
                        "WHERE candidate_id=? AND read_id IS NULL AND returned_at IS NULL",
                        (int(cid),),
                    ).fetchone()
                    if cand_only is not None:
                        mark_active_loan_returned(
                            con, candidate_id=cid, returned_at=loaned_at
                        )
                upsert_active_loan(
                    con,
                    read_id=read_id,
                    direction=direction,
                    counterparty=counterparty,
                    loaned_at=loaned_at,
                    note=preserved_note,
                    hold_status=str(hold_status) if hold_status is not None else None,
                )
            else:
                top_candidate = matching_candidates[0] if matching_candidates else None
                if top_candidate is None:
                    target_candidate_id = _ensure_libby_candidate(
                        con,
                        title=title,
                        author=author,
                        isbn=isbn,
                        publisher=clean_publisher,
                        book_format=op.get("book_format"),
                        acquisition_source=str(op.get("acquisition_source") or "Libby"),
                        loaned_at=loaned_at or "",
                    )
                elif is_on_shortlist(
                    top_candidate["status"], top_candidate["defer_return_status"]
                ):
                    target_candidate_id = top_candidate["id"]
                elif top_candidate["status"] in _PROMOTABLE_CANDIDATE_STATUSES:
                    target_candidate_id = top_candidate["id"]
                    _promote_candidate_to_saved(con, target_candidate_id)
                else:
                    target_candidate_id = top_candidate["id"]
                    if (
                        top_candidate["status"] == "hidden"
                        and not _is_candidate_user_dismissed(con, target_candidate_id)
                    ):
                        _promote_candidate_to_saved(con, target_candidate_id)

                if clean_publisher:
                    cand_cols = {
                        str(col[1])
                        for col in con.execute("PRAGMA table_info(candidates)").fetchall()
                    }
                    if "publisher" in cand_cols:
                        con.execute(
                            "UPDATE candidates SET publisher=? "
                            "WHERE id=? AND (publisher IS NULL OR TRIM(publisher)='')",
                            (clean_publisher, target_candidate_id),
                        )

                for cid in candidate_ids:
                    if cid != target_candidate_id:
                        mark_active_loan_returned(
                            con, candidate_id=cid, returned_at=loaned_at
                        )
                upsert_active_loan(
                    con,
                    candidate_id=target_candidate_id,
                    direction=direction,
                    counterparty=counterparty,
                    loaned_at=loaned_at,
                    note=preserved_note,
                    hold_status=str(hold_status) if hold_status is not None else None,
                )
