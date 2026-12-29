from __future__ import annotations

from datetime import date

import pytest
from fastapi.testclient import TestClient

from auth_helpers import authenticated_headers

from afterword_engine import digest
from afterword_engine.database import (
    connect,
    fetch_reading_anniversaries,
    initialize,
    transaction,
    truncate_review_excerpt,
)
from afterword_engine.main import app
from afterword_engine.read_dates import exact_read_day


def _seed_read_with_completion(
    title: str,
    author: str,
    *,
    read_at: str | None,
    rating: float | None = 4.5,
    review: str = "",
    extra_completions: list[tuple[str | None, float | None, str]] | None = None,
) -> int:
    with transaction() as con:
        cursor = con.execute(
            """
            INSERT INTO reads (title, author, rating, review, read_at, source)
            VALUES (?, ?, ?, ?, ?, 'manual')
            """,
            (title, author, rating, review, read_at),
        )
        read_id = int(cursor.lastrowid)
        con.execute(
            """
            INSERT INTO read_completions (read_id, read_at, rating, review, source)
            VALUES (?, ?, ?, ?, 'manual')
            """,
            (read_id, read_at, rating, review),
        )
        for comp_date, comp_rating, comp_review in extra_completions or []:
            con.execute(
                """
                INSERT INTO read_completions (read_id, read_at, rating, review, source)
                VALUES (?, ?, ?, ?, 'manual')
                """,
                (read_id, comp_date, comp_rating, comp_review),
            )
    return read_id


def test_exact_read_day_rejects_partial_and_invalid_dates() -> None:
    assert exact_read_day("2024-05-10") == date(2024, 5, 10)
    assert exact_read_day("2024/05/10") == date(2024, 5, 10)
    assert exact_read_day("2024-05-10T18:30:00Z") == date(2024, 5, 10)
    assert exact_read_day("2024") is None
    assert exact_read_day("2024-05") is None
    assert exact_read_day("2024/05") is None
    assert exact_read_day("") is None
    assert exact_read_day(None) is None
    assert exact_read_day("not-a-date") is None


def test_truncate_review_excerpt_normalizes_and_clips() -> None:
    assert truncate_review_excerpt("   ") == ""
    assert truncate_review_excerpt("A   short\n\treview.") == "A short review."
    long_text = "word " * 60
    excerpt = truncate_review_excerpt(long_text, max_chars=50)
    assert len(excerpt) <= 50
    assert excerpt.endswith("…")


def test_fetch_reading_anniversaries_day_week_sorting_and_exclusions() -> None:
    initialize(seed_demo=False)
    # Matching exact day across two earlier years
    _seed_read_with_completion(
        "Older Exact",
        "Author A",
        read_at="2021-06-15",
        rating=4.0,
        review="Read in 2021.",
    )
    _seed_read_with_completion(
        "Newer Exact",
        "Author B",
        read_at="2024-06-15",
        rating=5.0,
        review="A   wonderful\nsecond   memory.",
    )
    # Within 7-day rolling window (-3..+3)
    _seed_read_with_completion(
        "Two Days Earlier",
        "Author C",
        read_at="2023-06-13",
        rating=3.5,
        review="Before reference date.",
    )
    _seed_read_with_completion(
        "Three Days Later",
        "Author D",
        read_at="2022-06-18",
        rating=None,
        review="Edge of rolling week.",
    )
    # Outside 7-day rolling window (+4)
    _seed_read_with_completion(
        "Too Far",
        "Author E",
        read_at="2022-06-19",
    )
    # Excluded: current calendar year
    _seed_read_with_completion(
        "Same Year Read",
        "Author F",
        read_at="2026-06-15",
    )
    # Excluded: undated, year-only, year-month
    _seed_read_with_completion("Undated Book", "Author G", read_at=None)
    _seed_read_with_completion("Year Only Book", "Author H", read_at="2023")
    _seed_read_with_completion("Year Month Book", "Author I", read_at="2023-06")

    ref = date(2026, 6, 15)
    with connect() as con:
        day_items = fetch_reading_anniversaries(con, reference_date=ref, window="day")
        week_items = fetch_reading_anniversaries(con, reference_date=ref, window="week")

    assert [item["title"] for item in day_items] == ["Newer Exact", "Older Exact"]
    assert day_items[0]["years_ago"] == 2
    assert day_items[0]["day_offset"] == 0
    assert day_items[0]["review_excerpt"] == "A wonderful second memory."
    assert day_items[1]["years_ago"] == 5

    # Week window sorted by closest calendar match (abs offset), then most recent year
    assert [item["title"] for item in week_items] == [
        "Newer Exact",
        "Older Exact",
        "Two Days Earlier",
        "Three Days Later",
    ]
    assert week_items[2]["day_offset"] == -2
    assert week_items[3]["day_offset"] == 3
    assert week_items[3]["rating"] is None


def test_fetch_reading_anniversaries_leap_day_and_year_boundary() -> None:
    initialize(seed_demo=False)
    _seed_read_with_completion(
        "Leap Day Novel",
        "Leap Author",
        read_at="2024-02-29",
        rating=5.0,
        review="Finished on leap day.",
    )
    _seed_read_with_completion(
        "New Year Classic",
        "NY Author",
        read_at="2023-01-01",
        rating=4.5,
        review="Started the year right.",
    )
    _seed_read_with_completion(
        "Recent NYE Read",
        "Recent Author",
        read_at="2025-12-31",
        rating=4.0,
        review="Two days ago, not an anniversary.",
    )
    _seed_read_with_completion(
        "Older NYE Read",
        "Old Author",
        read_at="2023-12-31",
        rating=4.5,
        review="Two years ago on NYE.",
    )

    with connect() as con:
        # Non-leap year (2025): Feb 29 completion matches on Feb 28
        non_leap = fetch_reading_anniversaries(
            con, reference_date=date(2025, 2, 28), window="day"
        )
        assert [item["title"] for item in non_leap] == ["Leap Day Novel"]
        assert non_leap[0]["years_ago"] == 1
        assert non_leap[0]["anniversary_date"] == "2025-02-28"

        # Leap year (2028): Feb 29 completion does NOT match Feb 28 in day window
        leap_feb28_day = fetch_reading_anniversaries(
            con, reference_date=date(2028, 2, 28), window="day"
        )
        assert leap_feb28_day == []

        # Leap year (2028): Feb 29 completion matches Feb 29 in day window
        leap_feb29_day = fetch_reading_anniversaries(
            con, reference_date=date(2028, 2, 29), window="day"
        )
        assert [item["title"] for item in leap_feb29_day] == ["Leap Day Novel"]
        assert leap_feb29_day[0]["years_ago"] == 4
        assert leap_feb29_day[0]["anniversary_date"] == "2028-02-29"

        # Leap year (2028): Feb 29 matches Feb 28 in week window with offset +1
        leap_feb28_week = fetch_reading_anniversaries(
            con, reference_date=date(2028, 2, 28), window="week"
        )
        assert [item["title"] for item in leap_feb28_week] == ["Leap Day Novel"]
        assert leap_feb28_week[0]["day_offset"] == 1

        # Year boundary wrap forward (Dec 30, 2026 -> includes Jan 1, 2027)
        dec_wrap = fetch_reading_anniversaries(
            con, reference_date=date(2026, 12, 30), window="week"
        )
        assert [item["title"] for item in dec_wrap] == [
            "Recent NYE Read",
            "Older NYE Read",
            "New Year Classic",
        ]
        assert dec_wrap[2]["years_ago"] == 4
        assert dec_wrap[2]["day_offset"] == 2

        # Year boundary wrap backward (Jan 2, 2026 -> excludes 2025-12-31 as 0 years ago, includes 2023-12-31)
        jan_wrap = fetch_reading_anniversaries(
            con, reference_date=date(2026, 1, 2), window="week"
        )
        assert [item["title"] for item in jan_wrap] == [
            "New Year Classic",
            "Older NYE Read",
        ]
        assert jan_wrap[1]["years_ago"] == 2
        assert jan_wrap[1]["day_offset"] == -2


def test_api_reads_anniversaries_endpoint_validation_and_timezone_date() -> None:
    initialize(seed_demo=False)
    read_id = _seed_read_with_completion(
        "Solstice Read",
        "Solstice Author",
        read_at="2022-09-22",
        rating=5.0,
        review="Crisp autumn pages.",
    )

    with TestClient(app) as client:
        headers = authenticated_headers()

        res_day = client.get(
            "/api/reads/anniversaries?date=2026-09-22&window=day",
            headers=headers,
        )
        assert res_day.status_code == 200
        body = res_day.json()
        assert body["reference_date"] == "2026-09-22"
        assert body["window"] == "day"
        assert body["count"] == 1
        assert body["items"][0]["read_id"] == read_id
        assert body["items"][0]["title"] == "Solstice Read"
        assert body["items"][0]["years_ago"] == 4

        # Different local calendar date (e.g. timezone shifted to Sept 21) -> empty in day window, present in week
        res_other_day = client.get(
            "/api/reads/anniversaries?date=2026-09-21&window=day",
            headers=headers,
        )
        assert res_other_day.status_code == 200
        assert res_other_day.json()["items"] == []

        res_week = client.get(
            "/api/reads/anniversaries?date=2026-09-21&window=week",
            headers=headers,
        )
        assert res_week.status_code == 200
        assert res_week.json()["count"] == 1
        assert res_week.json()["items"][0]["day_offset"] == 1

        # Invalid parameters return 400
        bad_window = client.get(
            "/api/reads/anniversaries?date=2026-09-22&window=month",
            headers=headers,
        )
        assert bad_window.status_code == 400

        bad_date = client.get(
            "/api/reads/anniversaries?date=2026-02-30&window=day",
            headers=headers,
        )
        assert bad_date.status_code == 400

        # Opt-in digest setting defaults to False and persists via /api/digest/settings
        get_digest = client.get("/api/digest/settings", headers=headers)
        assert get_digest.status_code == 200
        assert get_digest.json()["include_reading_anniversaries"] is False

        save_digest = client.put(
            "/api/digest/settings",
            headers=headers,
            json={"include_reading_anniversaries": True},
        )
        assert save_digest.status_code == 200
        saved_body = save_digest.json()
        saved_digest = saved_body.get("digest", saved_body)
        assert saved_digest["include_reading_anniversaries"] is True

        get_digest_after = client.get("/api/digest/settings", headers=headers)
        assert get_digest_after.status_code == 200
        assert get_digest_after.json()["include_reading_anniversaries"] is True


def test_digest_preview_and_formatters_include_and_omit_reading_anniversaries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    initialize(seed_demo=False)
    monkeypatch.setattr(digest, "_digest_today", lambda _cfg: date(2026, 4, 10))
    _seed_read_with_completion(
        "The Memory Garden",
        "K. Lin",
        read_at="2023-04-10",
        rating=4.5,
        review="Unforgettable quiet prose about time and memory.",
    )

    # Disabled by default
    default_preview = digest.digest_preview({})
    assert default_preview["include_reading_anniversaries"] is False
    assert default_preview["reading_anniversaries"] == []

    # Opt-in enabled
    enabled_preview = digest.digest_preview({"digest_include_reading_anniversaries": "1"})
    assert enabled_preview["include_reading_anniversaries"] is True
    assert len(enabled_preview["reading_anniversaries"]) == 1
    anniv = enabled_preview["reading_anniversaries"][0]
    assert anniv["title"] == "The Memory Garden"
    assert anniv["years_ago"] == 3

    sample_items = [
        {
            "id": 1,
            "title": "New Pick",
            "author": "Pick Author",
            "score": 92.0,
            "explanation": ["Matches your favorite authors"],
            "genres": ["Literary"],
            "source_name": "Feed",
            "release_date": "2026-04-01",
        }
    ]
    cfg = digest.digest_config({"digest_include_reading_anniversaries": "1"})
    key = "2026-W15"

    # Plain-text lines
    text_with = digest._lines(
        sample_items, cfg, key, reading_anniversaries=enabled_preview["reading_anniversaries"]
    )
    assert "On this week in your reading history" in text_with
    assert "The Memory Garden — K. Lin (3 years ago · 4.5/5)" in text_with
    assert "Unforgettable quiet prose" in text_with

    text_without = digest._lines(sample_items, cfg, key, reading_anniversaries=())
    assert "On this week in your reading history" not in text_without

    # HTML email
    html_with = digest._email_html(
        sample_items, cfg, key, reading_anniversaries=enabled_preview["reading_anniversaries"]
    )
    assert "On this week in your reading history" in html_with
    assert "The Memory Garden — K. Lin" in html_with
    assert "3 years ago" in html_with
    assert "Rated 4.5/5" in html_with

    html_without = digest._email_html(sample_items, cfg, key, reading_anniversaries=())
    assert "On this week in your reading history" not in html_without

    # Webhook JSON & text
    webhook_json = digest._webhook_payload(
        sample_items, cfg, key, reading_anniversaries=enabled_preview["reading_anniversaries"]
    )
    assert webhook_json["format"] == "json"
    assert len(webhook_json["body"]["reading_anniversaries"]) == 1
    assert webhook_json["body"]["reading_anniversaries"][0]["title"] == "The Memory Garden"

    webhook_json_empty = digest._webhook_payload(
        sample_items, cfg, key, reading_anniversaries=()
    )
    assert "reading_anniversaries" not in webhook_json_empty["body"]

    text_cfg = {**cfg, "webhook_format": "text"}
    webhook_text = digest._webhook_payload(
        sample_items, text_cfg, key, reading_anniversaries=enabled_preview["reading_anniversaries"]
    )
    assert webhook_text["format"] == "text"
    assert "On this week in your reading history" in webhook_text["body"]

    # Discord 2,000-character limit guard caps anniversary rows cleanly
    many_anniversaries = [
        {
            "completion_id": idx,
            "read_id": idx,
            "title": f"Long Anniversary Book Title Number {idx}",
            "author": f"Author Name {idx}",
            "read_at": "2020-04-10",
            "anniversary_date": "2026-04-10",
            "day_offset": 0,
            "years_ago": 6,
            "rating": 5.0,
            "review_excerpt": "A memorable reflection excerpt " * 5,
        }
        for idx in range(1, 20)
    ]
    discord_payload = digest._discord_payload(
        sample_items, cfg, key, reading_anniversaries=many_anniversaries
    )
    assert len(discord_payload["content"]) <= 1990
    assert "more reading anniversar" in discord_payload["content"]


def test_anniversary_in_early_january_shows_at_the_end_of_december() -> None:
    initialize(seed_demo=False)
    _seed_read_with_completion("New Year Book", "A", read_at="2025-01-02")
    _seed_read_with_completion("This Week Book", "A", read_at="2025-12-30")
    with connect() as con:
        items = fetch_reading_anniversaries(con, reference_date=date(2025, 12, 31))
    assert [(item["title"], item["years_ago"]) for item in items] == [("New Year Book", 1)]


def test_send_preparation_gathers_capped_anniversaries_off_the_event_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    initialize(seed_demo=False)
    monkeypatch.setattr(digest, "_digest_today", lambda _cfg: date(2026, 4, 10))
    for index in range(digest.MAX_DIGEST_ANNIVERSARIES + 3):
        _seed_read_with_completion(f"Book {index}", "A", read_at="2023-04-10")
    monkeypatch.setattr(digest, "_upcoming_deadlines", lambda _cfg: [{"title": "Due"}])
    monkeypatch.setattr(digest, "_preview_resurfaced_quote", lambda _cfg: None)
    config = digest.digest_config({"digest_include_reading_anniversaries": "1"})
    # send_digest runs this helper through asyncio.to_thread.
    prepared = digest._prepare_send_digest_state(
        config, {}, "2026-W15", ["webhook"], automatic=False
    )
    assert len(prepared["reading_anniversaries"]) == digest.MAX_DIGEST_ANNIVERSARIES
