from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from auth_helpers import authenticated_headers

from afterword_engine import profiles
from afterword_engine.calendar_export import (
    UPCOMING_CALENDAR_PRODID,
    build_upcoming_releases_ics,
    escape_ical_text,
    fold_ical_line,
    upcoming_calendar_filename,
    upcoming_release_uid,
)
from afterword_engine.config import settings
from afterword_engine.database import connect, follow_author, initialize, transaction
from afterword_engine.main import app


def _unfold_ics(payload: str) -> list[str]:
    assert "\r\n" in payload
    assert payload.endswith("\r\n")
    without_crlf = payload.replace("\r\n", "")
    assert "\n" not in without_crlf
    assert "\r" not in without_crlf
    unfolded = payload.replace("\r\n ", "")
    return [line for line in unfolded.split("\r\n") if line]


def _future_day(offset_days: int) -> date:
    return date.today() + timedelta(days=offset_days)


def test_escape_ical_text_escapes_rfc5545_special_characters() -> None:
    raw = "A\\B; C, D\r\nLine 2\rLine 3\nEnd\x00\x07"
    assert escape_ical_text(raw) == r"A\\B\; C\, D\nLine 2\nLine 3\nEnd"


def test_fold_ical_line_enforces_75_octet_limit_without_splitting_utf8() -> None:
    ascii_line = "SUMMARY:" + ("A" * 160)
    folded_ascii = fold_ical_line(ascii_line)
    for physical_line in folded_ascii.split("\r\n"):
        assert len(physical_line.encode("utf-8")) <= 75
    assert folded_ascii.replace("\r\n ", "") == ascii_line

    # Multi-byte UTF-8 characters (3-byte CJK + 4-byte emoji) crossing the 75-octet boundary
    utf8_line = "DESCRIPTION:" + ("本" * 20) + "📚" * 12 + " — Ursula K. Le Guin"
    folded_utf8 = fold_ical_line(utf8_line)
    for physical_line in folded_utf8.split("\r\n"):
        encoded = physical_line.encode("utf-8")
        assert len(encoded) <= 75
        assert encoded.decode("utf-8") == physical_line
    assert folded_utf8.replace("\r\n ", "") == utf8_line


def test_upcoming_release_uid_is_deterministic_from_candidate_id() -> None:
    assert upcoming_release_uid(42) == "bookward-release-42@bookward.local"
    assert upcoming_release_uid("42") == "bookward-release-42@bookward.local"
    fallback_a = upcoming_release_uid(
        None,
        title="The Starless Crown",
        author="James Rollins",
        release_day=date(2028, 3, 15),
    )
    fallback_b = upcoming_release_uid(
        None,
        title="the starless crown",
        author="james rollins",
        release_day=date(2028, 3, 15),
    )
    assert fallback_a == fallback_b
    assert fallback_a.endswith("@bookward.local")


def test_upcoming_calendar_filename_uses_utc_date_and_scope() -> None:
    fixed_now = datetime(2028, 4, 5, 18, 30, 0, tzinfo=UTC)
    assert (
        upcoming_calendar_filename("all", now=fixed_now)
        == "bookward-upcoming-releases-2028-04-05.ics"
    )
    assert (
        upcoming_calendar_filename("shortlist", now=fixed_now)
        == "bookward-upcoming-shortlist-2028-04-05.ics"
    )
    assert (
        upcoming_calendar_filename("discover", now=fixed_now)
        == "bookward-upcoming-discover-2028-04-05.ics"
    )


def test_build_upcoming_releases_ics_handles_all_day_events_escaping_and_precision() -> None:
    fixed_now = datetime(2028, 1, 10, 12, 0, 0, tzinfo=UTC)
    items = [
        {
            "id": 101,
            "title": "Winds, Shadows; and \\Steel\\",
            "author": "Le Guin, Ursula K.",
            "release_date": "2028-02-28",
            "date_kind": "day",
            "status": "saved",
            "isbn13": "9780441478125",
            "synopsis": "First line, with comma; and \\slash.\nSecond line of synopsis.",
            "source_url": "https://example.org/books/101",
        },
        {
            "id": 102,
            "title": "Leap Day Novel",
            "author": "Octavia Butler",
            "release_date": "2028-02-29",
            "date_kind": "day",
            "status": "recommended",
            "source_url": "javascript:alert(1)",
        },
        # Month-only, year-only, source-dated, and missing dates must be excluded
        {
            "id": 103,
            "title": "Month Only String",
            "author": "Author A",
            "release_date": "2028-06",
            "date_kind": "month",
        },
        {
            "id": 104,
            "title": "Day String With Month Kind",
            "author": "Author B",
            "release_date": "2028-06-15",
            "date_kind": "month",
        },
        {
            "id": 105,
            "title": "Year Only",
            "author": "Author C",
            "release_date": "2029",
            "date_kind": "year",
        },
        {
            "id": 106,
            "title": "Source Dated",
            "author": "Author D",
            "release_date": "2028-07-04",
            "date_kind": "source",
        },
        {
            "id": 107,
            "title": "Undated Book",
            "author": "Author E",
            "release_date": None,
            "date_kind": None,
        },
    ]

    ics = build_upcoming_releases_ics(items, scope="all", now=fixed_now)
    for physical_line in ics.split("\r\n"):
        assert len(physical_line.encode("utf-8")) <= 75

    lines = _unfold_ics(ics)
    assert lines[0] == "BEGIN:VCALENDAR"
    assert "VERSION:2.0" in lines
    assert f"PRODID:{UPCOMING_CALENDAR_PRODID}" in lines
    assert lines[-1] == "END:VCALENDAR"

    assert lines.count("BEGIN:VEVENT") == 2
    assert lines.count("END:VEVENT") == 2

    # First event: Feb 28, 2028 (leap year -> exclusive DTEND is Feb 29, 2028)
    assert "UID:bookward-release-101@bookward.local" in lines
    assert "DTSTAMP:20280110T120000Z" in lines
    assert "DTSTART;VALUE=DATE:20280228" in lines
    assert "DTEND;VALUE=DATE:20280229" in lines
    assert "TRANSP:TRANSPARENT" in lines
    assert (
        r"SUMMARY:Winds\, Shadows\; and \\Steel\\ — Le Guin\, Ursula K." in lines
    )
    desc_lines = [line for line in lines if line.startswith("DESCRIPTION:")]
    assert len(desc_lines) == 2
    assert (
        r"Author: Le Guin\, Ursula K.\nRelease date: 2028-02-28\nList: Shortlist\nISBN: 9780441478125\n\nFirst line\, with comma\; and \\slash.\nSecond line of synopsis."
        in desc_lines[0]
    )
    assert "URL:https://example.org/books/101" in lines

    # Second event: Feb 29, 2028 -> exclusive DTEND is Mar 1, 2028; invalid URL omitted
    assert "UID:bookward-release-102@bookward.local" in lines
    assert "DTSTART;VALUE=DATE:20280229" in lines
    assert "DTEND;VALUE=DATE:20280301" in lines
    assert not any("javascript:" in line for line in lines)

    # Excluded non-day-precision titles must not appear anywhere
    for excluded_title in (
        "Month Only String",
        "Day String With Month Kind",
        "Year Only",
        "Source Dated",
        "Undated Book",
    ):
        assert excluded_title not in ics


def test_build_upcoming_releases_ics_returns_valid_empty_calendar() -> None:
    fixed_now = datetime(2028, 1, 10, 12, 0, 0, tzinfo=UTC)
    ics = build_upcoming_releases_ics([], scope="shortlist", now=fixed_now)
    lines = _unfold_ics(ics)
    assert lines[0] == "BEGIN:VCALENDAR"
    assert "VERSION:2.0" in lines
    assert "X-WR-CALNAME:Bookward Upcoming Shortlist Releases" in lines
    assert "BEGIN:VEVENT" not in lines
    assert lines[-1] == "END:VCALENDAR"


@pytest.fixture()
def database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "calendar-export.db"))
    monkeypatch.setattr(settings, "backup_dir", str(tmp_path / "backups"))
    initialize(seed_demo=False)
    profiles.initialize_auth()
    return settings.db


def _seed_upcoming_candidates() -> dict[str, int]:
    day_shortlist = _future_day(30).isoformat()
    day_discover_followed = _future_day(45).isoformat()
    day_discover_other = _future_day(60).isoformat()
    month_only = f"{date.today().year + 2}-08"
    past_day = "2020-05-10"

    ids: dict[str, int] = {}
    with transaction() as con:
        src_cur = con.execute(
            "INSERT INTO sources (name, kind, url, enabled) VALUES (?, ?, ?, 1)",
            ("Upcoming Feed", "rss", "https://example.org/feed.xml"),
        )
        source_id = int(src_cur.lastrowid)

        rows = [
            (
                "shortlist_exact",
                "Shortlist Exact Release",
                "Followed Writer",
                "saved",
                day_shortlist,
                "day",
                "A shortlisted upcoming release.",
                "https://example.org/shortlist-exact",
            ),
            (
                "discover_followed",
                "Discover Followed Release",
                "Followed Writer",
                "recommended",
                day_discover_followed,
                "day",
                "A recommended upcoming book by a followed author.",
                "https://example.org/discover-followed",
            ),
            (
                "discover_other",
                "Discover Other Release",
                "New Voice",
                "recommended",
                day_discover_other,
                "day",
                "Another recommended upcoming book.",
                "https://example.org/discover-other",
            ),
            (
                "month_only",
                "Month Precision Upcoming",
                "Followed Writer",
                "saved",
                month_only,
                "month",
                "Should be excluded because it only has month precision.",
                "https://example.org/month-only",
            ),
            (
                "published_book",
                "Already Published Book",
                "Followed Writer",
                "recommended",
                past_day,
                "day",
                "Already published.",
                "https://example.org/published",
            ),
            (
                "rejected_upcoming",
                "Rejected Upcoming Book",
                "Followed Writer",
                "rejected",
                day_discover_other,
                "day",
                "Rejected by reader.",
                "https://example.org/rejected",
            ),
        ]

        for key, title, author, status, rel_date, date_kind, synopsis, url in rows:
            cur = con.execute(
                "INSERT INTO candidates "
                "(source_id, title, author, description, status, score, release_date, date_kind, source_url, normalized_key) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (source_id, title, author, synopsis, status, 0.9, rel_date, date_kind, url, f"cal-test-{key}"),
            )
            cid = int(cur.lastrowid)
            ids[key] = cid
            con.execute(
                "INSERT OR REPLACE INTO candidate_quality "
                "(candidate_id, quality_status, quality_score, metadata_confidence) "
                "VALUES (?, 'accepted', 0.95, 0.95)",
                (cid,),
            )

    follow_author("Followed Writer")
    return ids


def test_upcoming_releases_ics_endpoint_scopes_filters_and_headers(database) -> None:
    headers = authenticated_headers()

    with TestClient(app) as client:
        with transaction() as con:
            con.execute("DELETE FROM candidates")
        ids = _seed_upcoming_candidates()

        # 1. Default scope=all includes shortlist + discover exact-day upcoming releases only
        res_all = client.get("/api/export/upcoming-releases.ics", headers=headers)
        assert res_all.status_code == 200
        assert res_all.headers["content-type"] == "text/calendar; charset=utf-8"
        assert res_all.headers["cache-control"] == "private, no-store"
        assert re.match(
            r'^attachment; filename="bookward-upcoming-releases-\d{4}-\d{2}-\d{2}\.ics"$',
            res_all.headers["content-disposition"],
        )

        lines_all = _unfold_ics(res_all.text)
        assert lines_all.count("BEGIN:VEVENT") == 3
        assert f"UID:bookward-release-{ids['shortlist_exact']}@bookward.local" in lines_all
        assert f"UID:bookward-release-{ids['discover_followed']}@bookward.local" in lines_all
        assert f"UID:bookward-release-{ids['discover_other']}@bookward.local" in lines_all
        assert "A shortlisted upcoming release." in res_all.text
        assert "Month Precision Upcoming" not in res_all.text
        assert "Already Published Book" not in res_all.text
        assert "Rejected Upcoming Book" not in res_all.text

        # 2. scope=shortlist returns only shortlisted exact-day upcoming release
        res_shortlist = client.get(
            "/api/export/upcoming-releases.ics?scope=shortlist",
            headers=headers,
        )
        assert res_shortlist.status_code == 200
        assert re.match(
            r'^attachment; filename="bookward-upcoming-shortlist-\d{4}-\d{2}-\d{2}\.ics"$',
            res_shortlist.headers["content-disposition"],
        )
        lines_shortlist = _unfold_ics(res_shortlist.text)
        assert lines_shortlist.count("BEGIN:VEVENT") == 1
        assert f"UID:bookward-release-{ids['shortlist_exact']}@bookward.local" in lines_shortlist

        # 3. scope=discover returns only recommended exact-day upcoming releases
        res_discover = client.get(
            "/api/export/upcoming-releases.ics?scope=discover",
            headers=headers,
        )
        assert res_discover.status_code == 200
        lines_discover = _unfold_ics(res_discover.text)
        assert lines_discover.count("BEGIN:VEVENT") == 2
        assert f"UID:bookward-release-{ids['discover_followed']}@bookward.local" in lines_discover
        assert f"UID:bookward-release-{ids['discover_other']}@bookward.local" in lines_discover

        # 4. author_familiarity=followed_authors filters discover to followed authors
        res_followed = client.get(
            "/api/export/upcoming-releases.ics?scope=discover&author_familiarity=followed_authors",
            headers=headers,
        )
        assert res_followed.status_code == 200
        lines_followed = _unfold_ics(res_followed.text)
        assert lines_followed.count("BEGIN:VEVENT") == 1
        assert f"UID:bookward-release-{ids['discover_followed']}@bookward.local" in lines_followed
        assert "Discover Other Release" not in res_followed.text

        # 5. Invalid scope / author_familiarity return 400
        bad_scope = client.get(
            "/api/export/upcoming-releases.ics?scope=decisions",
            headers=headers,
        )
        assert bad_scope.status_code == 400
        assert "Unsupported export scope" in bad_scope.json()["detail"]

        bad_author = client.get(
            "/api/export/upcoming-releases.ics?author_familiarity=unknown",
            headers=headers,
        )
        assert bad_author.status_code == 400
        assert "Unsupported author_familiarity" in bad_author.json()["detail"]

    # 6. Verify export did not create recommendation runs or impressions
    with connect() as con:
        run_count = int(con.execute("SELECT COUNT(*) FROM recommendation_runs").fetchone()[0])
        imp_count = int(con.execute("SELECT COUNT(*) FROM recommendation_impressions").fetchone()[0])
    assert run_count == 0
    assert imp_count == 0


def test_upcoming_releases_ics_endpoint_returns_valid_empty_calendar(database) -> None:
    headers = authenticated_headers()
    with TestClient(app) as client:
        with transaction() as con:
            con.execute("DELETE FROM candidates")
        res = client.get("/api/export/upcoming-releases.ics", headers=headers)
    assert res.status_code == 200
    assert res.headers["content-type"] == "text/calendar; charset=utf-8"
    lines = _unfold_ics(res.text)
    assert lines[0] == "BEGIN:VCALENDAR"
    assert "BEGIN:VEVENT" not in lines
    assert lines[-1] == "END:VCALENDAR"
