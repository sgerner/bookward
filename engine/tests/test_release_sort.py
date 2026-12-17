from datetime import date

from fastapi.testclient import TestClient

from afterword_engine import database, main, profiles
from afterword_engine.recommendation_filters import release_date_sort_key
from auth_helpers import authenticated_headers


def _seed_release_sort_candidates(today: date) -> int:
    next_year = today.year + 1
    year_after = today.year + 2
    with database.connect() as con:
        con.execute("DELETE FROM candidates")
        source_id = con.execute(
            "INSERT INTO sources(name,url,enabled,kind,is_default) VALUES(?,?,1,'rss',0)",
            ("Upcoming Feed", "https://example.com/upcoming.xml"),
        ).lastrowid
        assert source_id is not None

        candidates = [
            # (title, author, release_date, date_kind, score, status, genres, page_count)
            (
                "Zeta Day Early",
                "Followed Author",
                f"{next_year}-01-10",
                "day",
                60.0,
                "recommended",
                '["Science Fiction"]',
                250,
            ),
            (
                "Alpha Day Tie High",
                "Other Author",
                f"{next_year}-01-10",
                "day",
                85.0,
                "recommended",
                '["Science Fiction"]',
                250,
            ),
            (
                "Beta Day Tie Same Score",
                "Other Author",
                f"{next_year}-01-10",
                "day",
                85.0,
                "recommended",
                '["Fantasy"]',
                350,
            ),
            (
                "Late Jan Day",
                "Followed Author",
                f"{next_year}-01-25",
                "day",
                70.0,
                "recommended",
                '["Science Fiction"]',
                250,
            ),
            (
                "Jan Month Only",
                "Other Author",
                f"{next_year}-01-01",
                "month",
                95.0,
                "recommended",
                '["Science Fiction"]',
                250,
            ),
            (
                "Feb Day Release",
                "Followed Author",
                f"{next_year}-02-05",
                "day",
                50.0,
                "recommended",
                '["Science Fiction"]',
                250,
            ),
            (
                "Next Year Only",
                "Other Author",
                f"{next_year}-01-01",
                "year",
                99.0,
                "recommended",
                '["Science Fiction"]',
                250,
            ),
            (
                "Year After Day",
                "Other Author",
                f"{year_after}-01-02",
                "day",
                80.0,
                "recommended",
                '["Science Fiction"]',
                250,
            ),
            (
                "Source Dated Item",
                "Other Author",
                f"{next_year}-01-01",
                "source",
                98.0,
                "recommended",
                '["Science Fiction"]',
                250,
            ),
            (
                "Undated Item",
                "Other Author",
                None,
                "",
                97.0,
                "recommended",
                '["Science Fiction"]',
                250,
            ),
            (
                "Saved Feb Upcoming",
                "Other Author",
                f"{next_year}-02-01",
                "day",
                40.0,
                "saved",
                '["Science Fiction"]',
                250,
            ),
        ]

        for idx, (
            title,
            author,
            release_date,
            date_kind,
            score,
            status,
            genres,
            page_count,
        ) in enumerate(candidates, start=1):
            cid = con.execute(
                """
                INSERT INTO candidates(
                    source_id, normalized_key, title, author, description, genres,
                    release_date, date_kind, page_count, score, status
                )
                VALUES(?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    source_id,
                    f"rel-sort-{idx}",
                    title,
                    author,
                    f"Description for {title}",
                    genres,
                    release_date,
                    date_kind,
                    page_count,
                    score,
                    status,
                ),
            ).lastrowid
            con.execute(
                "INSERT OR REPLACE INTO candidate_quality(candidate_id, quality_status, metadata_confidence) VALUES(?, 'accepted', 0.9)",
                (cid,),
            )
            con.execute(
                "INSERT OR IGNORE INTO candidate_sources(candidate_id, source_id) VALUES(?, ?)",
                (cid, source_id),
            )
        con.commit()
    database.follow_author("Followed Author")
    return int(source_id)


def test_release_date_sort_key_precision_and_tiebreakers():
    items = [
        {"id": 1, "title": "Undated High", "release_date": None, "date_kind": "", "score": 99.0},
        {"id": 2, "title": "Source High", "release_date": "2027-01-01", "date_kind": "source", "score": 98.0},
        {"id": 3, "title": "Year Only 2027", "release_date": "2027-01-01", "date_kind": "year", "score": 97.0},
        {"id": 4, "title": "Month Only Jan", "release_date": "2027-01-01", "date_kind": "month", "score": 96.0},
        {"id": 5, "title": "Day Jan 20", "release_date": "2027-01-20", "date_kind": "day", "score": 40.0},
        {"id": 6, "title": "Day Jan 10 Low", "release_date": "2027-01-10", "date_kind": "day", "score": 50.0},
        {"id": 7, "title": "Beta Jan 10", "release_date": "2027-01-10", "date_kind": "day", "score": 80.0},
        {"id": 8, "title": "Alpha Jan 10", "release_date": "2027-01-10", "date_kind": "day", "score": 80.0},
        {"id": 9, "title": "Feb Month Only", "release_date": "2027-02", "date_kind": "month", "score": 90.0},
        {"id": 10, "title": "Day 2028", "release_date": "2028-01-01", "date_kind": "day", "score": 70.0},
        {"id": 11, "title": "Invalid Date", "release_date": "2027-02-30", "date_kind": "day", "score": 99.5},
    ]
    ordered = sorted(items, key=release_date_sort_key)
    assert [item["title"] for item in ordered] == [
        "Alpha Jan 10",
        "Beta Jan 10",
        "Day Jan 10 Low",
        "Day Jan 20",
        "Month Only Jan",
        "Feb Month Only",
        "Year Only 2027",
        "Day 2028",
        "Invalid Date",
        "Undated High",
        "Source High",
    ]


def test_recommendation_rows_sorts_before_offset_and_limit():
    database.initialize(seed_demo=False)
    today = date.today()
    _seed_release_sort_candidates(today)

    summary_page_1: dict[str, object] = {}
    page_1 = main._recommendation_rows(
        statuses=("recommended",),
        release_status="upcoming",
        sort="release_asc",
        limit=3,
        offset=0,
        page_summary=summary_page_1,
    )
    assert [row["title"] for row in page_1] == [
        "Alpha Day Tie High",
        "Beta Day Tie Same Score",
        "Zeta Day Early",
    ]
    assert summary_page_1["has_more"] is True

    summary_page_2: dict[str, object] = {}
    page_2 = main._recommendation_rows(
        statuses=("recommended",),
        release_status="upcoming",
        sort="release_asc",
        limit=3,
        offset=3,
        page_summary=summary_page_2,
    )
    assert [row["title"] for row in page_2] == [
        "Late Jan Day",
        "Jan Month Only",
        "Feb Day Release",
    ]
    assert summary_page_2["has_more"] is True

    summary_page_3: dict[str, object] = {}
    page_3 = main._recommendation_rows(
        statuses=("recommended",),
        release_status="upcoming",
        sort="release_asc",
        limit=3,
        offset=6,
        page_summary=summary_page_3,
    )
    assert [row["title"] for row in page_3] == [
        "Next Year Only",
        "Year After Day",
    ]
    assert summary_page_3["has_more"] is False


def test_api_recommendations_and_v1_sort_release_asc_and_pagination():
    with TestClient(main.app) as client:
        headers = authenticated_headers()
        database.initialize(seed_demo=False)
        today = date.today()
        source_id = _seed_release_sort_candidates(today)

        # Page 1 on /api/recommendations
        p1 = client.get(
            "/api/recommendations?status=recommended&release_status=upcoming&sort=release_asc&limit=3&offset=0",
            headers=headers,
        )
        assert p1.status_code == 200
        assert p1.headers["x-bookward-has-more"] == "true"
        assert [item["title"] for item in p1.json()] == [
            "Alpha Day Tie High",
            "Beta Day Tie Same Score",
            "Zeta Day Early",
        ]

        # Page 2 on /api/recommendations
        p2 = client.get(
            "/api/recommendations?status=recommended&release_status=upcoming&sort=release_asc&limit=3&offset=3",
            headers=headers,
        )
        assert p2.status_code == 200
        assert p2.headers["x-bookward-has-more"] == "true"
        assert [item["title"] for item in p2.json()] == [
            "Late Jan Day",
            "Jan Month Only",
            "Feb Day Release",
        ]

        # Without release_status=upcoming, source-dated and undated items come last
        all_sorted = client.get(
            "/api/recommendations?status=recommended&sort=release_asc&limit=20&offset=0",
            headers=headers,
        )
        assert all_sorted.status_code == 200
        all_titles = [item["title"] for item in all_sorted.json()]
        assert all_titles[-2:] == ["Source Dated Item", "Undated Item"]
        assert all_titles[:-2] == [
            "Alpha Day Tie High",
            "Beta Day Tie Same Score",
            "Zeta Day Early",
            "Late Jan Day",
            "Jan Month Only",
            "Feb Day Release",
            "Next Year Only",
            "Year After Day",
        ]

        # Compatible with author_familiarity, genre, exclude_genre, length, source_id
        filtered = client.get(
            f"/api/recommendations?status=recommended&release_status=upcoming&sort=release_asc"
            f"&author_familiarity=followed_authors&genre=Science+Fiction&exclude_genre=Fantasy"
            f"&length=short&source_id={source_id}",
            headers=headers,
        )
        assert filtered.status_code == 200
        assert [item["title"] for item in filtered.json()] == [
            "Zeta Day Early",
            "Late Jan Day",
            "Feb Day Release",
        ]

        # Public /api/v1/recommendations with API token
        token = profiles.create_profile_api_token("legacy", "release-sort-token")["token"]
        v1_headers = {"Authorization": f"Bearer {token}"}
        v1_res = client.get(
            "/api/v1/recommendations?release_status=upcoming&sort=release_asc&limit=7&offset=0",
            headers=v1_headers,
        )
        assert v1_res.status_code == 200
        assert v1_res.headers["x-bookward-has-more"] == "true"
        assert [item["title"] for item in v1_res.json()] == [
            "Alpha Day Tie High",
            "Beta Day Tie Same Score",
            "Zeta Day Early",
            "Late Jan Day",
            "Jan Month Only",
            "Saved Feb Upcoming",
            "Feb Day Release",
        ]

        # Invalid sort returns HTTP 400 on both endpoints
        bad_internal = client.get(
            "/api/recommendations?status=recommended&sort=invalid_sort",
            headers=headers,
        )
        assert bad_internal.status_code == 400
        assert "release_asc" in bad_internal.json()["detail"]

        bad_v1 = client.get(
            "/api/v1/recommendations?sort=release_desc",
            headers=v1_headers,
        )
        assert bad_v1.status_code == 400
        assert "release_asc" in bad_v1.json()["detail"]


def test_filter_presets_preserve_release_asc_for_discover_and_shortlist():
    with TestClient(main.app) as client:
        headers = authenticated_headers()

        discover_res = client.post(
            "/api/settings/filter-presets",
            headers=headers,
            json={
                "operation": "add",
                "name": "Upcoming launches",
                "view": "discover",
                "filters": {
                    "author_familiarity": "followed_authors",
                    "release_status": "upcoming",
                    "sort": "release_asc",
                },
            },
        )
        assert discover_res.status_code == 200
        assert discover_res.json()["preset"]["filters"]["sort"] == "release_asc"

        saved_res = client.post(
            "/api/settings/filter-presets",
            headers=headers,
            json={
                "operation": "add",
                "name": "Saved upcoming",
                "view": "saved",
                "filters": {
                    "release_status": "upcoming",
                    "sort": "release_asc",
                },
            },
        )
        assert saved_res.status_code == 200
        assert saved_res.json()["preset"]["filters"]["sort"] == "release_asc"

        reloaded = client.get("/api/settings", headers=headers)
        assert reloaded.status_code == 200
        presets = reloaded.json()["saved_filter_presets"]
        assert [p["filters"]["sort"] for p in presets] == ["release_asc", "release_asc"]
