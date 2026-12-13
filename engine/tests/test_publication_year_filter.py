from fastapi.testclient import TestClient

from afterword_engine import main, profiles
from afterword_engine.database import connect, initialize
from auth_helpers import authenticated_headers


def _v1_headers() -> dict[str, str]:
    token = profiles.create_profile_api_token("legacy", "year-filter-test")["token"]
    return {"Authorization": f"Bearer {token}"}


def _seed_candidates_with_years() -> None:
    initialize(seed_demo=False)
    with connect() as con:
        con.execute("DELETE FROM candidates")
        con.execute(
            "INSERT INTO sources(name, url, enabled, kind, is_default) VALUES(?, ?, 1, 'rss', 0)",
            ("Year Test Feed", "https://example.test/years.xml"),
        )
        source_id = int(con.execute("SELECT last_insert_rowid()").fetchone()[0])
        books = [
            ("Classic Novel", "Author A", "1985-04-12", "recommended", 92.0),
            ("Millennium Book", "Author B", "2000", "recommended", 90.0),
            ("Recent Hit", "Author C", "2024-09-01", "recommended", 95.0),
            ("Boundary Release", "Author D", "2020-01-15", "recommended", 88.0),
            ("Upper Boundary", "Author E", "2025-11-20", "recommended", 87.0),
            ("Undated Book", "Author F", None, "recommended", 99.0),
            ("Unparseable Date Book", "Author G", "forthcoming", "recommended", 96.0),
            ("Saved Recent", "Author H", "2023-06-10", "saved", 91.0),
            ("Saved Classic", "Author I", "1988-02-01", "saved", 89.0),
            ("Saved Undated", "Author J", "", "saved", 94.0),
        ]
        for idx, (title, author, release_date, status, score) in enumerate(books, start=1):
            cur = con.execute(
                """
                INSERT INTO candidates(
                    source_id, normalized_key, title, author, description, cover_url, source_url,
                    release_date, date_kind, genres, score, explanation, status
                ) VALUES (?, ?, ?, ?, '', '', '', ?, 'published', '["Fiction"]', ?, '["Match"]', ?)
                """,
                (source_id, f"year-test-{idx}", title, author, release_date, score, status),
            )
            candidate_id = int(cur.lastrowid)
            con.execute(
                """
                INSERT OR REPLACE INTO candidate_quality(candidate_id, quality_status, metadata_confidence)
                VALUES (?, 'accepted', 0.9)
                """,
                (candidate_id,),
            )


def test_matches_recommendation_filter_publication_year_bounds():
    dated = {"title": "Book", "author": "Author", "release_date": "2022-05-10"}
    year_only = {"title": "Book", "author": "Author", "release_date": "1995"}
    undated = {"title": "Book", "author": "Author", "release_date": None}
    bad_date = {"title": "Book", "author": "Author", "release_date": "TBA"}

    assert main._matches_recommendation_filter(undated) is True
    assert main._matches_recommendation_filter(dated, published_after=2020, published_before=2025) is True
    assert main._matches_recommendation_filter(dated, published_after=2022, published_before=2022) is True
    assert main._matches_recommendation_filter(dated, published_after=2023) is False
    assert main._matches_recommendation_filter(dated, published_before=2021) is False
    assert main._matches_recommendation_filter(year_only, published_after=1990, published_before=1999) is True
    assert main._matches_recommendation_filter(undated, published_after=2020) is False
    assert main._matches_recommendation_filter(undated, published_before=2025) is False
    assert main._matches_recommendation_filter(bad_date, published_after=2000) is False


def test_api_recommendations_and_v1_filter_by_publication_year():
    with TestClient(main.app) as client:
        headers = authenticated_headers()
        _seed_candidates_with_years()

        # Unfiltered includes undated books
        all_resp = client.get("/api/recommendations?status=recommended", headers=headers)
        assert all_resp.status_code == 200
        all_titles = {item["title"] for item in all_resp.json()}
        assert "Undated Book" in all_titles
        assert "Classic Novel" in all_titles

        # Inclusive range 2020..2025 excludes older, undated, and unparseable books
        bounded = client.get(
            "/api/recommendations?status=recommended&published_after=2020&published_before=2025",
            headers=headers,
        )
        assert bounded.status_code == 200
        bounded_titles = [item["title"] for item in bounded.json()]
        assert set(bounded_titles) == {"Recent Hit", "Boundary Release", "Upper Boundary"}

        # Single lower bound 2024+
        recent = client.get(
            "/api/recommendations?status=recommended&published_after=2024",
            headers=headers,
        )
        assert recent.status_code == 200
        assert {item["title"] for item in recent.json()} == {"Recent Hit", "Upper Boundary"}

        # Single upper bound <=1999
        classic = client.get(
            "/api/recommendations?status=recommended&published_before=1999",
            headers=headers,
        )
        assert classic.status_code == 200
        assert {item["title"] for item in classic.json()} == {"Classic Novel"}

        # Shortlist status=saved filtering
        saved_filtered = client.get(
            "/api/recommendations?status=saved&published_after=1980&published_before=1999",
            headers=headers,
        )
        assert saved_filtered.status_code == 200
        assert {item["title"] for item in saved_filtered.json()} == {"Saved Classic"}

        # /api/v1/recommendations mirrors the exact same filter
        v1_headers = _v1_headers()
        v1_resp = client.get(
            "/api/v1/recommendations?status=recommended&published_after=2020&published_before=2025",
            headers=v1_headers,
        )
        assert v1_resp.status_code == 200
        assert {item["title"] for item in v1_resp.json()} == {
            "Recent Hit",
            "Boundary Release",
            "Upper Boundary",
        }


def test_api_recommendations_rejects_invalid_publication_years_with_400():
    with TestClient(main.app) as client:
        headers = authenticated_headers()
        v1_headers = _v1_headers()
        _seed_candidates_with_years()

        invalid_queries = [
            "published_after=999",
            "published_before=2101",
            "published_after=2025&published_before=2020",
            "published_after=abcd",
            "published_before=202",
        ]
        for query in invalid_queries:
            resp = client.get(f"/api/recommendations?{query}", headers=headers)
            assert resp.status_code == 400, f"Expected 400 for {query}, got {resp.status_code}"
            assert resp.json().get("detail")

            v1_resp = client.get(f"/api/v1/recommendations?{query}", headers=v1_headers)
            assert v1_resp.status_code == 400, f"Expected 400 on v1 for {query}, got {v1_resp.status_code}"
            assert v1_resp.json().get("detail")
