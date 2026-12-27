from __future__ import annotations

import asyncio
import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from auth_helpers import authenticated_headers

from afterword_engine import digest, profiles
from afterword_engine.calendar_export import (
    READING_CALENDAR_PRODID,
    build_reading_calendar_ics,
    deferral_wakeup_uid,
    hold_pickup_uid,
    loan_due_uid,
    parse_reading_calendar_categories,
    reading_calendar_filename,
)
from afterword_engine.config import settings
from afterword_engine.database import initialize, row, transaction
from afterword_engine.main import app


def _unfold_ics(payload: str) -> list[str]:
    assert "\r\n" in payload
    assert payload.endswith("\r\n")
    without_crlf = payload.replace("\r\n", "")
    assert "\n" not in without_crlf
    assert "\r" not in without_crlf
    unfolded = payload.replace("\r\n ", "")
    return [line for line in unfolded.split("\r\n") if line]


def _day(offset_days: int) -> str:
    return (date.today() + timedelta(days=offset_days)).isoformat()


def test_parse_reading_calendar_categories_defaults_and_rejects_unknown() -> None:
    assert parse_reading_calendar_categories(None) == (
        "releases",
        "loans",
        "holds",
        "deferrals",
    )
    assert parse_reading_calendar_categories("") == (
        "releases",
        "loans",
        "holds",
        "deferrals",
    )
    assert parse_reading_calendar_categories("loans, holds, loans") == ("loans", "holds")

    with pytest.raises(ValueError, match="Unsupported calendar include category"):
        parse_reading_calendar_categories("loans,bogus")
    with pytest.raises(ValueError, match="Unsupported calendar include category"):
        parse_reading_calendar_categories("loans,")


def test_deterministic_uids_and_filename() -> None:
    assert loan_due_uid(12) == "bookward-loan-12@bookward.local"
    assert hold_pickup_uid(34) == "bookward-hold-34@bookward.local"
    assert deferral_wakeup_uid(56) == "bookward-deferral-56@bookward.local"

    fixed_now = datetime(2028, 7, 19, 10, 0, 0, tzinfo=UTC)
    assert (
        reading_calendar_filename(now=fixed_now)
        == "bookward-reading-calendar-2028-07-19.ics"
    )


def test_build_reading_calendar_ics_emits_all_four_categories_with_escaping_and_folding() -> None:
    fixed_now = datetime(2028, 1, 10, 12, 0, 0, tzinfo=UTC)
    ics = build_reading_calendar_ics(
        releases=[
            {
                "id": 101,
                "title": "Starless, Sea; \\Chronicle\\",
                "author": "Erin Morgenstern",
                "release_date": "2028-02-20",
                "date_kind": "day",
                "status": "saved",
                "source_url": "https://example.org/release/101",
            }
        ],
        loans=[
            {
                "id": 201,
                "title": "Piranesi",
                "author": "Susanna Clarke",
                "direction": "borrowed",
                "counterparty": "Public Library, Central; Branch",
                "loaned_at": "2028-01-01",
                "due_at": "2028-01-22",
                "note": "Return before closing.\nCheck dust jacket.",
            }
        ],
        holds=[
            {
                "id": 202,
                "title": "The Dispossessed",
                "author": "Ursula K. Le Guin",
                "direction": "hold",
                "counterparty": "Libby / City Library",
                "hold_status": "ready",
                "pickup_expires_at": "2028-01-13",
                "note": "72-hour pickup window",
            }
        ],
        deferrals=[
            {
                "id": 301,
                "title": "A Long Snoozed Book Title " + ("本" * 20),
                "author": "Octavia E. Butler",
                "defer_until": "2028-02-01",
                "defer_return_status": "saved",
                "description": "Revisit in winter.",
            }
        ],
        now=fixed_now,
    )

    for physical_line in ics.split("\r\n"):
        assert len(physical_line.encode("utf-8")) <= 75

    lines = _unfold_ics(ics)
    assert lines[0] == "BEGIN:VCALENDAR"
    assert f"PRODID:{READING_CALENDAR_PRODID}" in lines
    assert "X-WR-CALNAME:Bookward Reading Calendar" in lines
    assert lines.count("BEGIN:VEVENT") == 4
    assert lines.count("END:VEVENT") == 4

    assert "UID:bookward-hold-202@bookward.local" in lines
    assert "CATEGORIES:Library Hold" in lines
    assert "DTSTART;VALUE=DATE:20280113" in lines
    assert "DTEND;VALUE=DATE:20280114" in lines

    assert "UID:bookward-loan-201@bookward.local" in lines
    assert "CATEGORIES:Book Loan" in lines
    assert "DTSTART;VALUE=DATE:20280122" in lines
    assert "DTEND;VALUE=DATE:20280123" in lines

    assert "UID:bookward-deferral-301@bookward.local" in lines
    assert "CATEGORIES:Deferred Book" in lines
    assert "DTSTART;VALUE=DATE:20280201" in lines
    assert "DTEND;VALUE=DATE:20280202" in lines

    assert "UID:bookward-release-101@bookward.local" in lines
    assert "CATEGORIES:Book Release" in lines
    assert "DTSTART;VALUE=DATE:20280220" in lines
    assert "DTEND;VALUE=DATE:20280221" in lines

    # Chronological order: hold (Jan 13) -> loan (Jan 22) -> deferral (Feb 1) -> release (Feb 20)
    uid_lines = [line for line in lines if line.startswith("UID:")]
    assert uid_lines == [
        "UID:bookward-hold-202@bookward.local",
        "UID:bookward-loan-201@bookward.local",
        "UID:bookward-deferral-301@bookward.local",
        "UID:bookward-release-101@bookward.local",
    ]


@pytest.fixture()
def calendar_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "reading-cal.db"))
    monkeypatch.setattr(settings, "backup_dir", str(tmp_path / "backups"))
    initialize(seed_demo=False)
    profiles.initialize_auth()
    return settings.db


def _seed_calendar_data() -> dict[str, int]:
    ids: dict[str, int] = {}
    with transaction() as con:
        src_cur = con.execute(
            "INSERT INTO sources (name, kind, url, enabled) VALUES (?, ?, ?, 1)",
            ("Release Feed", "rss", "https://example.org/releases.xml"),
        )
        source_id = int(src_cur.lastrowid)

        # Upcoming release candidate
        rel_cur = con.execute(
            """
            INSERT INTO candidates
                (source_id, title, author, normalized_key, status, release_date, date_kind, description, source_url)
            VALUES (?, ?, ?, ?, 'saved', ?, 'day', ?, ?)
            """,
            (
                source_id,
                "Upcoming Release Title",
                "Release Author",
                "upcoming-release-title::release-author",
                _day(30),
                "A soon-to-be-published novel.",
                "https://example.org/upcoming",
            ),
        )
        ids["release_candidate_id"] = int(rel_cur.lastrowid)

        # Deferred candidate
        def_cur = con.execute(
            """
            INSERT INTO candidates
                (source_id, title, author, normalized_key, status, defer_until, defer_reason, defer_return_status, description)
            VALUES (?, ?, ?, ?, 'maybe_later', ?, 'date', 'recommended', ?)
            """,
            (
                source_id,
                "Snoozed Winter Novel",
                "Defer Author",
                "snoozed-winter-novel::defer-author",
                _day(10),
                "Save for a quiet weekend.",
            ),
        )
        ids["deferral_candidate_id"] = int(def_cur.lastrowid)

        # Read row for loan joined via reads table (candidate_id IS NULL)
        read_cur = con.execute(
            "INSERT INTO reads (title, author, rating, source) VALUES (?, ?, ?, 'manual')",
            ("Borrowed From Friend", "Read Author", 4.5),
        )
        ids["read_id"] = int(read_cur.lastrowid)

        # Active loan joined to read_id
        loan_cur = con.execute(
            """
            INSERT INTO book_loans
                (candidate_id, read_id, direction, counterparty, loaned_at, due_at, note)
            VALUES (NULL, ?, 'borrowed', 'Maya', ?, ?, 'Paperback copy')
            """,
            (ids["read_id"], _day(-7), _day(5)),
        )
        ids["active_loan_id"] = int(loan_cur.lastrowid)

        # Returned loan (must be excluded)
        con.execute(
            """
            INSERT INTO book_loans
                (candidate_id, read_id, direction, counterparty, loaned_at, due_at, returned_at)
            VALUES (NULL, ?, 'borrowed', 'Returned Lender', ?, ?, ?)
            """,
            (ids["read_id"], _day(-20), _day(2), _day(-1)),
        )

        # Active hold with pickup_expires_at joined to candidate_id
        hold_cur = con.execute(
            """
            INSERT INTO book_loans
                (candidate_id, read_id, direction, counterparty, loaned_at, hold_status, pickup_expires_at, note)
            VALUES (?, NULL, 'hold', 'City Library', ?, 'ready', ?, '72h pickup')
            """,
            (ids["release_candidate_id"], _day(-14), _day(2)),
        )
        ids["active_hold_id"] = int(hold_cur.lastrowid)

        # Waiting hold without pickup_expires_at (must be excluded)
        con.execute(
            """
            INSERT INTO book_loans
                (candidate_id, read_id, direction, counterparty, loaned_at, hold_status, pickup_expires_at)
            VALUES (?, NULL, 'hold', 'County Library', ?, 'waiting', NULL)
            """,
            (ids["deferral_candidate_id"], _day(-5)),
        )

    return ids


def test_reading_calendar_ics_endpoint_and_category_filtering(calendar_db) -> None:
    ids = _seed_calendar_data()
    with TestClient(app) as client:
        headers = authenticated_headers()

        res = client.get("/api/export/reading-calendar.ics", headers=headers)
        assert res.status_code == 200
        assert res.headers["content-type"].startswith("text/calendar")
        assert res.headers["cache-control"] == "private, no-store"
        assert "bookward-reading-calendar-" in res.headers["content-disposition"]

        lines = _unfold_ics(res.text)
        assert f"UID:bookward-release-{ids['release_candidate_id']}@bookward.local" in lines
        assert f"UID:bookward-loan-{ids['active_loan_id']}@bookward.local" in lines
        assert f"UID:bookward-hold-{ids['active_hold_id']}@bookward.local" in lines
        assert f"UID:bookward-deferral-{ids['deferral_candidate_id']}@bookward.local" in lines
        assert "Borrowed From Friend" in res.text
        assert "Returned Lender" not in res.text
        assert "County Library" not in res.text

        # Filter to loans,holds only
        filtered = client.get(
            "/api/export/reading-calendar.ics?include=loans,holds",
            headers=headers,
        )
        assert filtered.status_code == 200
        filtered_lines = _unfold_ics(filtered.text)
        assert filtered_lines.count("BEGIN:VEVENT") == 2
        assert f"UID:bookward-loan-{ids['active_loan_id']}@bookward.local" in filtered_lines
        assert f"UID:bookward-hold-{ids['active_hold_id']}@bookward.local" in filtered_lines
        assert "CATEGORIES:Book Release" not in filtered_lines
        assert "CATEGORIES:Deferred Book" not in filtered_lines

        # Invalid category returns HTTP 400
        bad = client.get(
            "/api/export/reading-calendar.ics?include=loans,invalid",
            headers=headers,
        )
        assert bad.status_code == 400


def test_digest_preview_deadlines_sorting_lookahead_and_opt_out(calendar_db) -> None:
    with transaction() as con:
        read_a = int(
            con.execute(
                "INSERT INTO reads (title, author, source) VALUES (?, ?, 'manual')",
                ("Overdue Book", "Author One"),
            ).lastrowid
        )
        read_hold = int(
            con.execute(
                "INSERT INTO reads (title, author, source) VALUES (?, ?, 'manual')",
                ("Ready Hold Book", "Author Hold"),
            ).lastrowid
        )
        read_b = int(
            con.execute(
                "INSERT INTO reads (title, author, source) VALUES (?, ?, 'manual')",
                ("Far Future Loan", "Author Two"),
            ).lastrowid
        )
        # Overdue loan (-3 days)
        con.execute(
            "INSERT INTO book_loans (read_id, direction, counterparty, loaned_at, due_at) VALUES (?, 'borrowed', 'Library A', ?, ?)",
            (read_a, _day(-17), _day(-3)),
        )
        # Ready hold expiring in 2 days
        con.execute(
            "INSERT INTO book_loans (read_id, direction, counterparty, loaned_at, hold_status, pickup_expires_at) VALUES (?, 'hold', 'Library B', ?, 'ready', ?)",
            (read_hold, _day(-10), _day(2)),
        )
        # Far future loan (+30 days -> excluded by default 14-day lookahead)
        con.execute(
            "INSERT INTO book_loans (read_id, direction, counterparty, loaned_at, due_at) VALUES (?, 'lent', 'Alex', ?, ?)",
            (read_b, _day(-1), _day(30)),
        )
        # Snoozed candidate waking in 7 days
        con.execute(
            "INSERT INTO candidates (title, author, normalized_key, status, defer_until, defer_reason, defer_return_status) VALUES (?, ?, ?, 'maybe_later', ?, 'date', 'recommended')",
            ("Waking Soon", "Author Three", "waking-soon::author-three", _day(7)),
        )

    on = {"digest_include_deadlines": "1"}
    preview = digest.digest_preview(on)
    assert preview["include_deadlines"] is True
    assert preview["deadline_lookahead_days"] == 14
    deadlines = preview["upcoming_deadlines"]
    assert [d["title"] for d in deadlines] == [
        "Overdue Book",
        "Ready Hold Book",
        "Waking Soon",
    ]
    assert deadlines[0]["overdue"] is True
    assert deadlines[0]["kind"] == "loan_due"
    assert deadlines[1]["overdue"] is False
    assert deadlines[1]["kind"] == "hold_pickup"
    assert deadlines[2]["kind"] == "deferral_wakeup"

    # Larger lookahead includes the +30 day loan
    wider = digest.digest_preview({**on, "digest_deadline_lookahead_days": "45"})
    assert len(wider["upcoming_deadlines"]) == 4
    assert wider["upcoming_deadlines"][-1]["title"] == "Far Future Loan"

    # Off by default
    disabled = digest.digest_preview({})
    assert disabled["include_deadlines"] is False
    assert disabled["upcoming_deadlines"] == []


def test_digest_payloads_render_deadlines_and_respect_discord_limit() -> None:
    config = {"app_url": "https://books.example.com", "webhook_format": "json"}
    deadlines = [
        {
            "kind": "hold_pickup",
            "id": 1,
            "title": 'Hold <script>alert(1)</script>',
            "author": "Ursula K. Le Guin",
            "date": "2028-01-12",
            "days_until": -1,
            "overdue": True,
            "counterparty": "City Library",
            "direction": "hold",
            "hold_status": "ready",
        },
        {
            "kind": "loan_due",
            "id": 2,
            "title": "Piranesi",
            "author": "Susanna Clarke",
            "date": "2028-01-18",
            "days_until": 5,
            "overdue": False,
            "counterparty": "Maya",
            "direction": "borrowed",
            "hold_status": None,
        },
    ]

    plain = digest._lines([], config, "2028-W02", upcoming_deadlines=deadlines)
    assert "Bookward · upcoming deadlines (2028-W02)" in plain
    assert "Upcoming deadlines" in plain
    assert "[OVERDUE]" in plain
    assert "Piranesi — Susanna Clarke (Loan due · 2028-01-18 · Maya)" in plain

    html = digest._email_html([], config, "2028-W02", upcoming_deadlines=deadlines)
    assert "2 upcoming reading deadlines" in html
    assert "Upcoming deadlines" in html
    assert "OVERDUE" in html
    assert "<script" not in html

    webhook_json = digest._webhook_payload([], config, "2028-W02", upcoming_deadlines=deadlines)
    assert webhook_json["title"] == "Bookward: 2 upcoming reading deadlines"
    assert len(webhook_json["body"]["upcoming_deadlines"]) == 2
    assert webhook_json["body"]["upcoming_deadlines"][0]["overdue"] is True

    webhook_text = digest._webhook_payload(
        [], {**config, "webhook_format": "text"}, "2028-W02", upcoming_deadlines=deadlines
    )
    assert "Upcoming deadlines" in webhook_text["body"]

    # Discord 2,000-character limit with many long deadline titles
    many_deadlines = [
        {
            "kind": "loan_due",
            "id": idx,
            "title": f"Very Long Book Title Number {idx} " + ("X" * 90),
            "author": "Author Name",
            "date": "2028-01-20",
            "days_until": 3,
            "overdue": False,
            "counterparty": "Neighborhood Library",
            "direction": "borrowed",
            "hold_status": None,
        }
        for idx in range(30)
    ]
    discord_payload = digest._discord_payload(
        [], config, "2028-W02", upcoming_deadlines=many_deadlines
    )
    assert len(discord_payload["content"]) <= 1990
    assert "Upcoming deadlines" in discord_payload["content"]
    assert "more upcoming deadline" in discord_payload["content"]


def test_send_digest_delivers_deadline_only_and_skips_when_both_empty(
    calendar_db, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent_email: list[tuple[str, str, str | None]] = []
    sent_discord: list[dict] = []
    sent_webhook: list[dict] = []

    async def fake_email(_config, subject, body, html=None):
        sent_email.append((subject, body, html))
        return "smtp"

    async def fake_discord(_config, payload):
        sent_discord.append(payload)
        return "discord"

    async def fake_webhook(_config, payload):
        sent_webhook.append(payload)
        return "webhook"

    monkeypatch.setattr(digest, "_send_email", fake_email)
    monkeypatch.setattr(digest, "_send_discord", fake_discord)
    monkeypatch.setattr(digest, "_send_webhook", fake_webhook)

    values = {
        "digest_include_deadlines": "1",
        "digest_channels": "email,discord,webhook",
        "digest_minimum_score": "99",
        "digest_email_to": "reader@example.com",
        "digest_email_from": "bookward@example.com",
        "digest_smtp_host": "smtp.example.com",
        "digest_discord_webhook_url": "https://discord.com/api/webhooks/1/tok",
        "digest_webhook_url": "https://hooks.example.com/bookward",
        "digest_webhook_secret": "test-hmac-secret",
    }

    # Both recommendations and deadlines empty -> skipped with no_new_recommendations
    skipped = asyncio.run(digest.send_digest(values))
    assert skipped["status"] == "skipped"
    assert skipped["reason"] == "no_new_recommendations"
    assert not sent_email and not sent_discord and not sent_webhook

    # Seed one active loan due in 3 days (still zero recommendations)
    with transaction() as con:
        read_id = int(
            con.execute(
                "INSERT INTO reads (title, author, source) VALUES (?, ?, 'manual')",
                ("Due Soon Novel", "Ursula K. Le Guin"),
            ).lastrowid
        )
        con.execute(
            "INSERT INTO book_loans (read_id, direction, counterparty, loaned_at, due_at) VALUES (?, 'borrowed', 'City Library', ?, ?)",
            (read_id, _day(-10), _day(3)),
        )

    delivered = asyncio.run(digest.send_digest(values))
    assert delivered["status"] == "sent"
    assert delivered["items"] == 0
    assert len(sent_email) == 1
    assert len(sent_discord) == 1
    assert len(sent_webhook) == 1

    subject, plain_body, html_body = sent_email[0]
    assert "1 upcoming reading deadline" in subject
    assert "Upcoming deadlines" in plain_body
    assert "Due Soon Novel" in plain_body
    assert html_body is not None and "Upcoming deadlines" in html_body
    assert "1 upcoming reading deadline" in html_body
    assert "Upcoming deadlines" in sent_discord[0]["content"]
    assert len(sent_webhook[0]["body"]["upcoming_deadlines"]) == 1
    assert sent_webhook[0]["body"]["upcoming_deadlines"][0]["title"] == "Due Soon Novel"

    # Delivery rows recorded in SQLite
    stored = row("SELECT status, payload FROM notification_deliveries WHERE channel='email'")
    assert stored is not None and stored["status"] == "sent"
    assert "Due Soon Novel" in json.loads(stored["payload"])["body"]


def test_far_future_due_date_does_not_break_the_calendar() -> None:
    # 9999-12-31 passes loan validation but has no following day for DTEND.
    ics = build_reading_calendar_ics(
        loans=[{"id": 1, "title": "Forever", "due_at": "9999-12-31"}]
    )
    assert "BEGIN:VEVENT" not in ics


def test_retry_of_deadline_only_digest_does_not_pick_up_new_books(
    calendar_db, monkeypatch: pytest.MonkeyPatch
) -> None:
    discord: list[str] = []

    async def fake_email(*_args):
        return "smtp"

    async def fake_discord(_config, payload):
        discord.append(payload["content"])
        if len(discord) == 1:
            raise RuntimeError("discord is down")

    monkeypatch.setattr(digest, "_send_email", fake_email)
    monkeypatch.setattr(digest, "_send_discord", fake_discord)
    with transaction() as con:
        read_id = int(
            con.execute(
                "INSERT INTO reads (title, author, source) VALUES ('Due', 'A', 'manual')"
            ).lastrowid
        )
        con.execute(
            "INSERT INTO book_loans (read_id, direction, counterparty, loaned_at, due_at) "
            "VALUES (?, 'borrowed', 'Library', ?, ?)",
            (read_id, _day(-1), _day(3)),
        )
    values = {
        "digest_include_deadlines": "1",
        "digest_channels": "email,discord",
        "digest_email_to": "reader@example.com",
        "digest_discord_webhook_url": "https://discord.com/api/webhooks/1/tok",
    }
    assert asyncio.run(digest.send_digest(values))["status"] == "failed"

    # A book arrives before the retry; the email channel already went without it.
    monkeypatch.setattr(
        digest,
        "_candidate_rows",
        lambda *_args, **_kwargs: [
            {"id": 999, "title": "Late Arrival", "author": "B", "score": 99}
        ],
    )
    retried = asyncio.run(digest.send_digest(values))
    assert retried["status"] == "sent"
    assert retried["items"] == 0
    assert "Late Arrival" not in discord[1]


@pytest.mark.parametrize("automatic", [False, True])
def test_default_digest_with_overdue_loan_and_no_new_books_sends_nothing(
    calendar_db, monkeypatch: pytest.MonkeyPatch, automatic: bool
) -> None:
    async def unexpected(*_args):
        raise AssertionError("nothing should be sent")

    for name in ("_send_email", "_send_discord", "_send_webhook"):
        monkeypatch.setattr(digest, name, unexpected)
    with transaction() as con:
        read_id = con.execute(
            "INSERT INTO reads (title, author, source) VALUES ('Late', 'A', 'manual')"
        ).lastrowid
        con.execute(
            "INSERT INTO book_loans (read_id, direction, counterparty, loaned_at, due_at) "
            "VALUES (?, 'borrowed', 'Library', ?, ?)",
            (read_id, _day(-30), _day(-9)),
        )
    values = {
        "digest_channels": "email,discord,webhook",
        "digest_email_to": "reader@example.com",
        "digest_discord_webhook_url": "https://discord.com/api/webhooks/1/tok",
        "digest_webhook_url": "https://hooks.example.com/bookward",
    }

    result = asyncio.run(digest.send_digest(values, automatic=automatic))

    assert result["status"] == "skipped"
    assert result["reason"] == "no_new_recommendations"
    assert row("SELECT 1 FROM notification_deliveries") is None


def test_snoozed_book_read_since_is_left_out_of_calendar_and_digest(calendar_db) -> None:
    with transaction() as con:
        for title in ("Read Since", "Still Waiting"):
            con.execute(
                "INSERT INTO candidates (title, author, normalized_key, status, defer_until, "
                "defer_reason, defer_return_status) "
                "VALUES (?, 'Author', ?, 'maybe_later', ?, 'date', 'recommended')",
                (title, f"{title.lower()}::author", _day(5)),
            )
        con.execute(
            "INSERT INTO reads (title, author, source) VALUES ('Read Since', 'Author', 'manual')"
        )

    preview = digest.digest_preview({"digest_include_deadlines": "1"})
    assert [d["title"] for d in preview["upcoming_deadlines"]] == ["Still Waiting"]
    with TestClient(app) as client:
        calendar = client.get(
            "/api/export/reading-calendar.ics", headers=authenticated_headers()
        ).text
    assert "Still Waiting" in calendar
    assert "Read Since" not in calendar
