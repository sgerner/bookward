import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from afterword_engine import profiles
from afterword_engine.config import settings
from afterword_engine.database import initialize, mute_author, normalize_key, transaction
from afterword_engine.identity import ReadIdentityIndex
from afterword_engine.main import (
    _format_recommendation_item,
    _matches_recommendation_filter,
    app,
)
from auth_helpers import authenticated_headers


@pytest.fixture()
def database(tmp_path: Path):
    settings.db = str(tmp_path / "test_author_familiarity.db")
    initialize()
    profiles.initialize_auth()
    return settings.db


def _seed_candidate(
    con,
    *,
    title: str,
    author: str,
    score: float,
    genres: list[str] | None = None,
    status: str = "recommended",
    page_count: int | None = 360,
    release_date: str = "2025-05-01",
) -> int:
    source_row = con.execute("SELECT id FROM sources WHERE enabled=1 LIMIT 1").fetchone()
    if source_row is None:
        con.execute(
            "INSERT INTO sources(name, url, enabled) VALUES ('Test Feed', 'https://example.com/feed.xml', 1)"
        )
        source_id = int(con.execute("SELECT last_insert_rowid()").fetchone()[0])
    else:
        source_id = int(source_row["id"])
    con.execute(
        """
        INSERT INTO candidates(
            normalized_key, title, author, description, cover_url, source_url, release_date,
            date_kind, genres, score, explanation, status, source_id, page_count
        ) VALUES (?, ?, ?, ?, '', 'https://example.com/book', ?, 'day', ?, ?, '["Matches taste"]', ?, ?, ?)
        """,
        (
            normalize_key(title, author),
            title,
            author,
            f"Summary for {title}",
            release_date,
            json.dumps(genres or ["Science Fiction"]),
            score,
            status,
            source_id,
            page_count,
        ),
    )
    candidate_id = int(con.execute("SELECT last_insert_rowid()").fetchone()[0])
    con.execute(
        "INSERT OR REPLACE INTO candidate_quality(candidate_id, quality_status, metadata_confidence) VALUES (?, 'accepted', 0.95)",
        (candidate_id,),
    )
    return candidate_id


def test_read_identity_index_retains_canonical_read_author_keys_and_matches_candidates():
    index = ReadIdentityIndex.from_reads(
        [
            {"title": "Leviathan Wakes", "author": "James S. A. Corey"},
            {"title": "Blindness", "author": "José Saramago"},
            {
                "title": "Good Omens",
                "author": "Neil Gaiman",
                "additional_authors": "Terry Pratchett",
            },
            {"title": "Untitled Mystery", "author": "Unknown author"},
        ]
    )

    assert "james s a corey" in index.read_author_keys
    assert "jose saramago" in index.read_author_keys
    assert "neil gaiman" in index.read_author_keys
    assert "terry pratchett" in index.read_author_keys
    assert "unknown author" not in index.read_author_keys

    assert index.has_read_author({"author": "James S.A. Corey"}) is True
    assert index.has_read_author({"author": "Saramago, Jose"}) is True
    # Co-authored candidate matches if any contributor is in reading history.
    assert index.has_read_author({"author": "Stephen Baxter, Terry Pratchett"}) is True
    assert index.has_read_author({"author": "Susanna Clarke"}) is False
    assert index.has_read_author({"author": "Unknown author"}) is False

    empty_index = ReadIdentityIndex.from_reads([])
    assert empty_index.read_author_keys == frozenset()
    assert empty_index.has_read_author({"author": "James S. A. Corey"}) is False


def test_matches_recommendation_filter_and_format_item_honor_author_familiarity():
    read_index = ReadIdentityIndex.from_reads(
        [{"title": "Leviathan Wakes", "author": "James S. A. Corey"}]
    )
    known_candidate = {
        "title": "The Mercy of Gods",
        "author": "James S. A. Corey",
        "genres": '["Science Fiction"]',
        "page_count": 368,
    }
    new_candidate = {
        "title": "Piranesi",
        "author": "Susanna Clarke",
        "genres": '["Fantasy"]',
        "page_count": 272,
    }

    assert _matches_recommendation_filter(
        known_candidate,
        author_familiarity="read_authors",
        read_author_keys=read_index.read_author_keys,
    ) is True
    assert _matches_recommendation_filter(
        new_candidate,
        author_familiarity="read_authors",
        read_author_keys=read_index.read_author_keys,
    ) is False
    assert _matches_recommendation_filter(
        known_candidate,
        author_familiarity="new_authors",
        read_author_keys=read_index.read_author_keys,
    ) is False
    assert _matches_recommendation_filter(
        new_candidate,
        author_familiarity="new_authors",
        read_author_keys=read_index.read_author_keys,
    ) is True
    assert _matches_recommendation_filter(
        known_candidate,
        author_familiarity="all",
        read_author_keys=read_index.read_author_keys,
    ) is True

    formatted_known = _format_recommendation_item(
        known_candidate,
        format_urls=False,
        read_author_keys=read_index.read_author_keys,
    )
    formatted_new = _format_recommendation_item(
        new_candidate,
        format_urls=False,
        read_author_keys=read_index.read_author_keys,
    )
    assert formatted_known["known_author"] is True
    assert formatted_new["known_author"] is False


def test_recommendations_author_familiarity_filters_discover_shortlist_v1_and_muted_authors(
    database,
):
    with transaction() as con:
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM candidate_quality")
        con.execute("DELETE FROM reads")
        con.execute(
            "INSERT INTO reads(title, author, rating, source) VALUES (?, ?, 5, 'goodreads_csv')",
            ("Leviathan Wakes (The Expanse, #1)", "James S. A. Corey"),
        )
        con.execute(
            "INSERT INTO reads(title, author, rating, source) VALUES (?, ?, 5, 'goodreads_csv')",
            ("The Tainted Cup", "Robert Jackson Bennett"),
        )
        con.execute(
            "INSERT INTO reads(title, author, rating, source) VALUES (?, ?, 4, 'goodreads_csv')",
            ("Muted Past Read", "Muted Familiar Author"),
        )
        mute_author("Muted Familiar Author", connection=con)

        # Read-author unread candidates (standalone, started series, co-authored, and muted).
        _seed_candidate(
            con,
            title="The Mercy of Gods",
            author="James S. A. Corey",
            score=98.0,
            genres=["Science Fiction"],
            page_count=368,
            release_date="2025-02-01",
        )
        _seed_candidate(
            con,
            title="Caliban's War (The Expanse, #2)",
            author="James S. A. Corey",
            score=96.0,
            genres=["Science Fiction"],
            page_count=595,
            release_date="2012-06-25",
        )
        _seed_candidate(
            con,
            title="A Drop of Corruption",
            author="Robert Jackson Bennett, Coauthor New",
            score=94.0,
            genres=["Fantasy", "Mystery"],
            page_count=432,
            release_date="2025-04-01",
        )
        _seed_candidate(
            con,
            title="Suppressed Familiar Book",
            author="Muted Familiar Author",
            score=99.0,
            genres=["Science Fiction"],
        )
        # New-author candidate.
        _seed_candidate(
            con,
            title="Piranesi",
            author="Susanna Clarke",
            score=90.0,
            genres=["Fantasy"],
            page_count=272,
            release_date="2020-09-15",
        )
        # Shortlist items (one read author, one new author).
        _seed_candidate(
            con,
            title="Foundryside",
            author="Robert Jackson Bennett",
            score=89.0,
            genres=["Fantasy"],
            status="saved",
            page_count=501,
            release_date="2018-08-21",
        )
        _seed_candidate(
            con,
            title="Station Eleven",
            author="Emily St. John Mandel",
            score=85.0,
            genres=["Literary Fiction"],
            status="saved",
            page_count=333,
            release_date="2014-09-09",
        )

    with TestClient(app, headers=authenticated_headers()) as client:
        read_resp = client.get(
            "/api/recommendations",
            params={
                "status": "recommended",
                "author_familiarity": "read_authors",
                "limit": 24,
            },
        )
        assert read_resp.status_code == 200
        read_items = read_resp.json()
        assert [item["title"] for item in read_items] == [
            "The Mercy of Gods",
            "Caliban's War (The Expanse, #2)",
            "A Drop of Corruption",
        ]
        assert all(item["known_author"] is True for item in read_items)

        # Combining author_familiarity with series_mode, length, genre, year, and search.
        combined_resp = client.get(
            "/api/recommendations",
            params={
                "status": "recommended",
                "author_familiarity": "read_authors",
                "series_mode": "standalone",
                "length": "medium",
                "genre": "Science Fiction",
                "published_after": "2024",
                "search": "Mercy",
                "limit": 24,
            },
        )
        assert combined_resp.status_code == 200
        assert [item["title"] for item in combined_resp.json()] == ["The Mercy of Gods"]

        new_resp = client.get(
            "/api/recommendations",
            params={
                "status": "recommended",
                "author_familiarity": "new_authors",
                "limit": 24,
            },
        )
        assert new_resp.status_code == 200
        new_items = new_resp.json()
        assert [item["title"] for item in new_items] == ["Piranesi"]
        assert new_items[0]["known_author"] is False

        # Shortlist (status=saved) filtering for both read_authors and new_authors.
        saved_read = client.get(
            "/api/recommendations",
            params={
                "status": "saved",
                "author_familiarity": "read_authors",
                "limit": 24,
            },
        )
        assert saved_read.status_code == 200
        assert [item["title"] for item in saved_read.json()] == ["Foundryside"]
        assert saved_read.json()[0]["known_author"] is True

        saved_new = client.get(
            "/api/recommendations",
            params={
                "status": "saved",
                "author_familiarity": "new_authors",
                "limit": 24,
            },
        )
        assert saved_new.status_code == 200
        assert [item["title"] for item in saved_new.json()] == ["Station Eleven"]
        assert saved_new.json()[0]["known_author"] is False

        # /api/v1/recommendations accepts author_familiarity and validates values.
        token = client.post(
            "/api/settings/api-tokens",
            json={"name": "Author Familiarity CLI"},
        ).json()["token"]
        v1_headers = {"Authorization": f"Bearer {token}"}
        v1_read = client.get(
            "/api/v1/recommendations",
            params={
                "status": "recommended",
                "author_familiarity": "read_authors",
                "limit": 24,
            },
            headers=v1_headers,
        )
        assert v1_read.status_code == 200
        assert [item["title"] for item in v1_read.json()] == [
            "The Mercy of Gods",
            "Caliban's War (The Expanse, #2)",
            "A Drop of Corruption",
        ]

        invalid_resp = client.get(
            "/api/recommendations",
            params={"status": "recommended", "author_familiarity": "favorites"},
        )
        assert invalid_resp.status_code == 422


def test_recommendations_author_familiarity_with_empty_reading_history(database):
    with transaction() as con:
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM candidate_quality")
        con.execute("DELETE FROM reads")
        _seed_candidate(
            con,
            title="Piranesi",
            author="Susanna Clarke",
            score=90.0,
            genres=["Fantasy"],
        )

    with TestClient(app, headers=authenticated_headers()) as client:
        read_resp = client.get(
            "/api/recommendations",
            params={
                "status": "recommended",
                "author_familiarity": "read_authors",
                "limit": 24,
            },
        )
        assert read_resp.status_code == 200
        assert read_resp.json() == []

        new_resp = client.get(
            "/api/recommendations",
            params={
                "status": "recommended",
                "author_familiarity": "new_authors",
                "limit": 24,
            },
        )
        assert new_resp.status_code == 200
        assert [item["title"] for item in new_resp.json()] == ["Piranesi"]
        assert new_resp.json()[0]["known_author"] is False
