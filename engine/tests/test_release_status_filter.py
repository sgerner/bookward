from datetime import date, timedelta

from fastapi.testclient import TestClient

from afterword_engine import main, profiles
from afterword_engine.database import connect, initialize
from auth_helpers import authenticated_headers


def _v1_headers() -> dict[str, str]:
    token = profiles.create_profile_api_token("legacy", "release-status-filter-test")["token"]
    return {"Authorization": f"Bearer {token}"}


def _seed_candidates_for_release_status(today: date) -> None:
    initialize(seed_demo=False)
    past_day = (today - timedelta(days=5)).isoformat()
    today_iso = today.isoformat()
    future_day = (today + timedelta(days=10)).isoformat()
    future_demo = (today + timedelta(days=25)).isoformat()
    current_month = date(today.year, today.month, 1).isoformat()
    next_month_year = today.year + 1 if today.month == 12 else today.year
    next_month_num = 1 if today.month == 12 else today.month + 1
    next_month = date(next_month_year, next_month_num, 1).isoformat()
    current_year = date(today.year, 1, 1).isoformat()
    next_year = date(today.year + 1, 1, 1).isoformat()

    with connect() as con:
        con.execute("DELETE FROM candidates")
        con.execute(
            "INSERT INTO sources(name, url, enabled, kind, is_default) VALUES(?, ?, 1, 'rss', 0)",
            ("Release Status Test Feed", "https://example.test/release-status.xml"),
        )
        source_id = int(con.execute("SELECT last_insert_rowid()").fetchone()[0])
        books = [
            ("Past Day Book", "Author A", past_day, "day", "recommended", 95.0),
            ("Today Day Book", "Author B", today_iso, "day", "recommended", 94.0),
            ("Future Day Book", "Author C", future_day, "day", "recommended", 93.0),
            ("Future Demo Book", "Author D", future_demo, "demo", "recommended", 92.0),
            ("Current Month Book", "Author E", current_month, "month", "recommended", 91.0),
            ("Next Month Book", "Author F", next_month, "month", "recommended", 90.0),
            ("Current Year Book", "Author G", current_year, "year", "recommended", 89.0),
            ("Next Year Book", "Author H", next_year, "year", "recommended", 88.0),
            ("Missing Date Book", "Author I", None, "", "recommended", 99.0),
            ("Unparseable Date Book", "Author J", "TBA", "day", "recommended", 98.0),
            ("Saved Published Book", "Author K", past_day, "day", "saved", 91.0),
            ("Saved Upcoming Book", "Author L", future_day, "day", "saved", 92.0),
            ("Saved Undated Book", "Author M", "", "", "saved", 93.0),
        ]
        for idx, (title, author, release_date, date_kind, status, score) in enumerate(books, start=1):
            cur = con.execute(
                """
                INSERT INTO candidates(
                    source_id, normalized_key, title, author, description, cover_url, source_url,
                    release_date, date_kind, genres, score, explanation, status
                ) VALUES (?, ?, ?, ?, '', '', '', ?, ?, '["Fiction"]', ?, '["Match"]', ?)
                """,
                (source_id, f"release-status-{idx}", title, author, release_date, date_kind, score, status),
            )
            candidate_id = int(cur.lastrowid)
            con.execute(
                """
                INSERT OR REPLACE INTO candidate_quality(candidate_id, quality_status, metadata_confidence)
                VALUES (?, 'accepted', 0.9)
                """,
                (candidate_id,),
            )


def test_classify_release_status_and_matches_filter_precision():
    ref = date(2026, 6, 15)

    # day precision
    assert main._classify_release_status("2026-06-14", "day", today=ref) == "published"
    assert main._classify_release_status("2026-06-15", "day", today=ref) == "published"
    assert main._classify_release_status("2026-06-16", "day", today=ref) == "upcoming"

    # demo precision
    assert main._classify_release_status("2026-06-15", "demo", today=ref) == "published"
    assert main._classify_release_status("2026-07-01", "demo", today=ref) == "upcoming"

    # month precision
    assert main._classify_release_status("2026-05-01", "month", today=ref) == "published"
    assert main._classify_release_status("2026-06-01", "month", today=ref) == "published"
    assert main._classify_release_status("2026-07-01", "month", today=ref) == "upcoming"
    assert main._classify_release_status("2026-07", "month", today=ref) == "upcoming"
    assert main._classify_release_status("2026-06", "month", today=ref) == "published"

    # year precision
    assert main._classify_release_status("2025-01-01", "year", today=ref) == "published"
    assert main._classify_release_status("2026-01-01", "year", today=ref) == "published"
    assert main._classify_release_status("2027-01-01", "year", today=ref) == "upcoming"
    assert main._classify_release_status("2026", "year", today=ref) == "published"
    assert main._classify_release_status("2027", "year", today=ref) == "upcoming"

    # missing and unparseable dates
    assert main._classify_release_status(None, "day", today=ref) is None
    assert main._classify_release_status("", "", today=ref) is None
    assert main._classify_release_status("forthcoming", "day", today=ref) is None
    assert main._classify_release_status("2026-02-30", "day", today=ref) is None

    same_year_published = {"release_date": "2026-03-10", "date_kind": "day"}
    same_year_upcoming = {"release_date": "2026-09-20", "date_kind": "day"}
    undated = {"release_date": None, "date_kind": ""}

    assert main._matches_recommendation_filter(undated, release_status="all", today=ref) is True
    assert main._matches_recommendation_filter(undated, release_status="published", today=ref) is False
    assert main._matches_recommendation_filter(undated, release_status="upcoming", today=ref) is False

    # Combined release_status + publication year bounds
    assert (
        main._matches_recommendation_filter(
            same_year_upcoming,
            published_after=2026,
            published_before=2026,
            release_status="upcoming",
            today=ref,
        )
        is True
    )
    assert (
        main._matches_recommendation_filter(
            same_year_published,
            published_after=2026,
            published_before=2026,
            release_status="upcoming",
            today=ref,
        )
        is False
    )
    assert (
        main._matches_recommendation_filter(
            same_year_published,
            published_after=2026,
            published_before=2026,
            release_status="published",
            today=ref,
        )
        is True
    )


def test_api_recommendations_and_v1_filter_by_release_status():
    today = date.today()
    with TestClient(main.app) as client:
        headers = authenticated_headers()
        _seed_candidates_for_release_status(today)

        # all / omitted includes undated and unparseable books
        all_resp = client.get(
            "/api/recommendations?status=recommended&release_status=all",
            headers=headers,
        )
        assert all_resp.status_code == 200
        all_titles = {item["title"] for item in all_resp.json()}
        assert "Missing Date Book" in all_titles
        assert "Unparseable Date Book" in all_titles
        assert "Past Day Book" in all_titles
        assert "Future Day Book" in all_titles

        # upcoming returns only future-dated books across day, demo, month, year
        upcoming_resp = client.get(
            "/api/recommendations?status=recommended&release_status=upcoming",
            headers=headers,
        )
        assert upcoming_resp.status_code == 200
        assert {item["title"] for item in upcoming_resp.json()} == {
            "Future Day Book",
            "Future Demo Book",
            "Next Month Book",
            "Next Year Book",
        }

        # published excludes future-dated books and missing/unparseable dates
        published_resp = client.get(
            "/api/recommendations?status=recommended&release_status=published",
            headers=headers,
        )
        assert published_resp.status_code == 200
        assert {item["title"] for item in published_resp.json()} == {
            "Past Day Book",
            "Today Day Book",
            "Current Month Book",
            "Current Year Book",
        }

        # Combined year-range + release_status intersection
        next_year_only = client.get(
            f"/api/recommendations?status=recommended&published_after={today.year + 1}&published_before={today.year + 1}&release_status=upcoming",
            headers=headers,
        )
        assert next_year_only.status_code == 200
        next_year_titles = {item["title"] for item in next_year_only.json()}
        assert "Next Year Book" in next_year_titles
        assert "Past Day Book" not in next_year_titles

        # Shortlist status=saved filtering
        saved_upcoming = client.get(
            "/api/recommendations?status=saved&release_status=upcoming",
            headers=headers,
        )
        assert saved_upcoming.status_code == 200
        assert {item["title"] for item in saved_upcoming.json()} == {"Saved Upcoming Book"}

        saved_published = client.get(
            "/api/recommendations?status=saved&release_status=published",
            headers=headers,
        )
        assert saved_published.status_code == 200
        assert {item["title"] for item in saved_published.json()} == {"Saved Published Book"}

        # /api/v1/recommendations mirrors the exact same filter
        v1_headers = _v1_headers()
        v1_upcoming = client.get(
            "/api/v1/recommendations?status=recommended&release_status=upcoming",
            headers=v1_headers,
        )
        assert v1_upcoming.status_code == 200
        assert {item["title"] for item in v1_upcoming.json()} == {
            "Future Day Book",
            "Future Demo Book",
            "Next Month Book",
            "Next Year Book",
        }

        # Invalid release_status returns HTTP 400 on both endpoints
        bad_resp = client.get(
            "/api/recommendations?status=recommended&release_status=soon",
            headers=headers,
        )
        assert bad_resp.status_code == 400

        bad_v1_resp = client.get(
            "/api/v1/recommendations?status=recommended&release_status=soon",
            headers=v1_headers,
        )
        assert bad_v1_resp.status_code == 400


def test_seeded_demo_books_match_release_status_upcoming():
    with TestClient(main.app) as client:
        headers = authenticated_headers()
        initialize(seed_demo=True)

        upcoming_resp = client.get(
            "/api/recommendations?status=recommended&release_status=upcoming",
            headers=headers,
        )
        assert upcoming_resp.status_code == 200
        upcoming_items = upcoming_resp.json()
        assert len(upcoming_items) > 0
        assert all(item.get("date_kind") == "demo" for item in upcoming_items)

        published_resp = client.get(
            "/api/recommendations?status=recommended&release_status=published",
            headers=headers,
        )
        assert published_resp.status_code == 200
        assert published_resp.json() == []
