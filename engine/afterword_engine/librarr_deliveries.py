"""Follow books handed to Librarr until they arrive, fail, or go quiet.

Librarr accepts a download long before the file reaches the library, and it has
no callback Bookward can rely on for torrents and NZBs. This module polls two
read-only endpoints, ``/api/downloads`` and ``/api/activity``, and records the
outcome on the matching ``librarr_imports`` row.
"""

from __future__ import annotations

import base64
import re
import sqlite3
from collections.abc import Collection, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

WAITING = "waiting"
ARRIVED = "arrived"
FAILED = "failed"
MISSING = "missing"
UNRESOLVED = (FAILED, MISSING)

# The status of a handoff whose latest attempt did not go through. A rejected
# re-send keeps the earlier handoff, so its problem can still clear.
FAILED_ATTEMPT_STATUS_SQL = (
    "CASE WHEN delivery_status IN ('failed','missing') THEN 'complete' ELSE 'failed' END"
)

MISSING_AFTER = timedelta(hours=24)
# A slow download can still arrive after it was reported, so keep looking a while.
STOP_CHECKING_AFTER = timedelta(days=14)
# Librarr and Bookward may run on hosts whose clocks differ slightly.
CLOCK_SKEW = timedelta(minutes=5)

_ARRIVAL_EVENTS = frozenset({"torrent_import", "nzb_import", "download_complete"})
_FAILURE_REASONS = {
    "error": "Librarr reported a download error.",
    "failed": "Librarr reported a failed download.",
    "dead_letter": "Librarr gave up after several tries.",
    "missingfiles": "The downloaded files are missing.",
}
_BTIH_RE = re.compile(r"btih:([0-9a-z]+)", re.IGNORECASE)
_WORD_RE = re.compile(r"[^\W_]+")
_SOURCE_TAG_RE = re.compile(r"\[abb\]", re.IGNORECASE)


def tracking_id(response: Mapping[str, Any], result: Mapping[str, Any]) -> str:
    """Return the ID Librarr will report this download under, if it has one."""

    for value in (response.get("job_id"), response.get("nzo_id"), result.get("info_hash")):
        if isinstance(value, str) and value.strip():
            return value.strip().lower()
    for key in ("magnet_url", "guid", "download_url"):
        match = _BTIH_RE.search(str(result.get(key) or ""))
        if match:
            value = match.group(1)
            if len(value) == 32:  # Base32 in the magnet, hex in the torrent client.
                try:
                    value = base64.b32decode(value, casefold=True).hex()
                except ValueError:
                    pass
            return value.lower()
    return ""


def _title_words(value: object) -> frozenset[str]:
    text = _SOURCE_TAG_RE.sub(" ", str(value or "")).casefold()
    return frozenset(_WORD_RE.findall(text))


def _parse_time(value: object) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value or "").strip())
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def _matches(handoff: Mapping[str, Any], entry_ids: Sequence[object], title: object) -> bool:
    known = str(handoff.get("tracking_id") or "").lower()
    if known:
        return known in {str(value or "").lower() for value in entry_ids}
    # AudioBookBay results carry no hash, so the release title is all there is.
    words = _title_words(handoff.get("result_title"))
    return bool(words) and words == _title_words(title)


def resolve_delivery(
    handoff: Mapping[str, Any],
    downloads: Sequence[Mapping[str, Any]],
    events: Sequence[Mapping[str, Any]],
    *,
    now: datetime,
) -> tuple[str, str | None]:
    """Return the (status, reason) Librarr's current state supports for a handoff."""

    sent_at = _parse_time(handoff.get("sent_at")) or now
    for event in events:
        if str(event.get("event_type") or "") not in _ARRIVAL_EVENTS:
            continue
        happened_at = _parse_time(event.get("timestamp"))
        if happened_at is None or happened_at < sent_at - CLOCK_SKEW:
            continue
        if _matches(handoff, (event.get("job_id"),), event.get("title")):
            return ARRIVED, None

    entry = next(
        (
            item
            for item in downloads
            if _matches(handoff, (item.get("job_id"), item.get("hash")), item.get("title"))
        ),
        None,
    )
    if entry is not None:
        state = str(entry.get("status") or "").lower()
        # A finished torrent still has to be imported; a finished job already was.
        if state == "completed" and entry.get("job_id"):
            return ARRIVED, None
        if state in _FAILURE_REASONS:
            return FAILED, str(entry.get("error") or "").strip() or _FAILURE_REASONS[state]
    if entry is None and not handoff.get("tracking_id"):
        # Librarr may import under a name we cannot match, so silence proves
        # nothing. Keep any problem that was already reported.
        reported = handoff.get("delivery_status")
        if reported in UNRESOLVED:
            return str(reported), handoff.get("delivery_error")
        return WAITING, None
    if now - sent_at < MISSING_AFTER:
        return WAITING, None
    if entry is not None and str(entry.get("status") or "").lower() != "completed":
        return MISSING, "Still downloading after 24 hours."
    return MISSING, "Librarr has not added it to the library after 24 hours."


def _cutoff(now: datetime | None) -> str:
    """Return the oldest ``sent_at`` that is still followed."""

    return ((now or datetime.now(UTC)) - STOP_CHECKING_AFTER).strftime("%Y-%m-%d %H:%M:%S")


def open_handoffs(con: sqlite3.Connection, *, now: datetime | None = None) -> list[dict[str, Any]]:
    """Return handoffs whose outcome can still change."""

    return [
        dict(item)
        for item in con.execute(
            "SELECT id,tracking_id,result_title,sent_at,delivery_status,delivery_error "
            "FROM librarr_imports "
            "WHERE delivery_status IN ('waiting','failed','missing') AND sent_at>=? "
            "ORDER BY id",
            (_cutoff(now),),
        ).fetchall()
    ]


def save_delivery(
    con: sqlite3.Connection, handoff: Mapping[str, Any], status: str, reason: str | None
) -> bool:
    """Store an outcome unless the book was sent again since it was read."""

    return (
        con.execute(
            "UPDATE librarr_imports SET delivery_status=?,delivery_error=? "
            "WHERE id=? AND sent_at=? AND status='complete'",
            (status, reason, handoff["id"], handoff["sent_at"]),
        ).rowcount
        > 0
    )


def fetch_undelivered_by_candidate_ids(
    con: sqlite3.Connection,
    candidate_ids: Collection[int],
    *,
    now: datetime | None = None,
) -> dict[int, dict[str, Any]]:
    """Return the newest failed or missing handoff for each candidate.

    A later handoff of the same format replaces an earlier problem, and a problem
    is dropped once its handoff is no longer checked.
    """

    wanted = {int(value) for value in candidate_ids}
    if not wanted:
        return {}
    found: dict[int, dict[str, Any]] = {}
    for item in con.execute(
        "SELECT candidate_id,delivery_status,delivery_error,media_type "
        "FROM librarr_imports AS problem "
        "WHERE delivery_status IN ('failed','missing') AND sent_at>=? AND NOT EXISTS ("
        "SELECT 1 FROM librarr_imports AS later "
        "WHERE later.candidate_id=problem.candidate_id AND later.media_type=problem.media_type "
        "AND later.status='complete' AND later.id!=problem.id "
        "AND COALESCE(later.sent_at,later.updated_at)>problem.sent_at"
        ") ORDER BY sent_at, id",
        (_cutoff(now),),
    ).fetchall():
        if int(item["candidate_id"]) in wanted:
            found[int(item["candidate_id"])] = {
                "status": item["delivery_status"],
                "reason": item["delivery_error"],
                "media_type": item["media_type"],
            }
    return found
