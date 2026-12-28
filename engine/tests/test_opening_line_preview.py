"""Offline regression tests for opening_sentence and preview_url persistence."""

from __future__ import annotations

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from afterword_engine import covers, quality
from afterword_engine.database import (
    MIGRATIONS,
    OPENING_LINE_PREVIEW_MIGRATION_VERSION,
    initialize,
    row,
    rows,
    transaction,
)
from afterword_engine.main import _candidate_quality_setting_projection, app
from tests.auth_helpers import authenticated_headers


@pytest.fixture(autouse=True)
def _init_db():
    initialize(seed_demo=False)


def test_migration_102_adds_opening_sentence_and_preview_url_columns():
    assert MIGRATIONS[-1][0] >= OPENING_LINE_PREVIEW_MIGRATION_VERSION
    for table in ("candidate_quality", "read_metadata"):
        cols = {item["name"] for item in rows(f"PRAGMA table_info({table})")}
        assert "opening_sentence" in cols
        assert "preview_url" in cols


def test_validate_google_books_and_general_preview_urls():
    assert (
        covers.validate_google_books_preview_url(
            "http://books.google.com/books?id=abc123&printsec=frontcover"
        )
        == "https://books.google.com/books?id=abc123&printsec=frontcover"
    )
    assert (
        covers.validate_google_books_preview_url(
            "https://www.books.google.com:443/books?id=abc123"
        )
        == "https://books.google.com/books?id=abc123"
    )
    assert (
        covers.validate_preview_url("https://openlibrary.org/books/OL1M/Piranesi")
        == "https://openlibrary.org/books/OL1M/Piranesi"
    )
    assert (
        covers.validate_preview_url("https://archive.org/details/piranesi0000clar")
        == "https://archive.org/details/piranesi0000clar"
    )
    assert (
        covers.validate_google_books_preview_url("https://openlibrary.org/books/OL1M")
        == ""
    )

    rejected = [
        "",
        None,
        "javascript:alert(1)",
        "ftp://books.google.com/books?id=1",
        "https://books.google.com.evil.com/books?id=1",
        "https://evil.books.google.com/books?id=1",
        "https://user:pass@books.google.com/books?id=1",
        "https://books.google.com:8443/books?id=1",
        "https://books.google.com/books?id=1\nX-Injected: 1",
    ]
    for bad in rejected:
        assert covers.validate_google_books_preview_url(bad) == "", bad
        assert covers.validate_preview_url(bad) == "", bad


@pytest.mark.anyio
async def test_covers_preserves_opening_sentence_and_google_preview_link():
    opening = "When the Moon rose in the Third Northern Hall I went to the Ninth Vestibule."
    synopsis = "Piranesi's house is no ordinary building: its rooms are infinite."
    with respx.mock(assert_all_called=False) as router:
        router.get(covers.OPEN_LIBRARY_SEARCH).mock(
            return_value=httpx.Response(
                200,
                json={
                    "docs": [
                        {
                            "key": "/works/OL2163649W",
                            "title": "Piranesi",
                            "author_name": ["Susanna Clarke"],
                            "description": synopsis,
                            "first_sentence": [opening],
                            "first_publish_year": 2020,
                            "subject": ["Fantasy"],
                            "isbn": ["9781635575637"],
                        }
                    ]
                },
            )
        )
        router.get(covers.GOOGLE_BOOKS_SEARCH).mock(
            return_value=httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "id": "gb-piranesi",
                            "accessInfo": {"viewability": "PARTIAL"},
                            "volumeInfo": {
                                "title": "Piranesi",
                                "authors": ["Susanna Clarke"],
                                "description": synopsis,
                                "publishedDate": "2020-09-15",
                                "categories": ["Fiction"],
                                "previewLink": "http://books.google.com/books?id=gb-piranesi&printsec=frontcover",
                                "industryIdentifiers": [
                                    {"type": "ISBN_13", "identifier": "9781635575637"}
                                ],
                            },
                        }
                    ]
                },
            )
        )

        async with httpx.AsyncClient() as client:
            resolved = await covers.resolve_book_metadata(
                "Piranesi",
                "Susanna Clarke",
                isbn13="9781635575637",
                client=client,
                google_books_api_key="test-key",
            )
            assert resolved["description"] == synopsis
            assert resolved["opening_sentence"] == opening
            assert (
                resolved["preview_url"]
                == "https://books.google.com/books?id=gb-piranesi&printsec=frontcover"
            )

            ol_matches = await covers._search_open_library_matches(
                "Piranesi", isbn_query="9781635575637", limit=5, client=client
            )
            assert ol_matches[0]["description"] == synopsis
            assert ol_matches[0]["opening_sentence"] == opening

            gb_matches = await covers._search_google_books_matches(
                "Piranesi",
                isbn_query="9781635575637",
                limit=5,
                client=client,
                google_books_api_key="test-key",
            )
            assert (
                gb_matches[0]["preview_url"]
                == "https://books.google.com/books?id=gb-piranesi&printsec=frontcover"
            )


@pytest.mark.anyio
async def test_resolve_openlibrary_work_metadata_preserves_opening_sentence():
    opening = "Call me Ishmael."
    synopsis = "A whaling voyage in pursuit of the white whale."

    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://openlibrary.org/works/OL102749W.json"
        return httpx.Response(
            200,
            json={
                "key": "/works/OL102749W",
                "title": "Moby-Dick",
                "description": {"value": synopsis},
                "first_sentence": {"value": opening},
                "subjects": ["Fiction"],
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        work_meta = await covers.resolve_openlibrary_work_metadata(
            "/works/OL102749W",
            title="Moby-Dick",
            client=client,
        )
    assert work_meta["description"] == synopsis
    assert work_meta["opening_sentence"] == opening
    assert "opening_sentence" in work_meta["metadata_provenance"]["fields"]


def test_quality_plan_store_result_preserves_opening_sentence_on_synopsis_upgrade():
    opening = "It was a bright cold day in April, and the clocks were striking thirteen."
    synopsis = "Winston Smith works at the Ministry of Truth in Oceania."
    with transaction() as con:
        cur = con.execute(
            """INSERT INTO candidates(
                title, author, normalized_key, description, genres, status
            ) VALUES (?, ?, ?, ?, '[]', 'recommended')""",
            ("Nineteen Eighty-Four", "George Orwell", "nineteen eighty-four::george orwell", opening),
        )
        candidate_id = int(cur.lastrowid)
        con.execute(
            """UPDATE candidate_quality SET
                quality_status='accepted',
                provider='openlibrary',
                provider_id='/works/OL1168083W',
                metadata_provider='openlibrary',
                metadata_provider_id='/works/OL1168083W'
            WHERE candidate_id=?""",
            (candidate_id,),
        )
        candidate = dict(con.execute("SELECT * FROM candidates WHERE id=?", (candidate_id,)).fetchone())
        audit_result = {
            "quality_status": "accepted",
            "quality_score": 1.0,
            "flags": [],
            "provider": "openlibrary",
            "provider_id": "/works/OL1168083W",
            "work_id": "/works/OL1168083W",
            "openlibrary_work_id": "/works/OL1168083W",
            "title_match": 1.0,
            "author_match": 1.0,
            "description": synopsis,
            "description_kind": "synopsis",
            "description_provider": "openlibrary",
            "description_provider_id": "/works/OL1168083W",
            "description_opening_sentence": opening,
            "opening_sentence": opening,
            "preview_url": "https://books.google.com/books?id=orwell1984",
            "description_candidate": {
                "provider": "openlibrary",
                "provider_id": "/works/OL1168083W",
                "text": synopsis,
                "kind": "synopsis",
                "source_field": "description",
                "opening_sentence": opening,
            },
            "genres": ["Dystopian"],
            "genres_provider": "openlibrary",
            "genres_provider_id": "/works/OL1168083W",
        }
        plan = quality._plan_store_result(con, candidate, audit_result)
        assert plan["store_description"] is True
        assert plan["next_description"] == synopsis
        assert plan["next_opening_sentence"] == opening
        assert plan["next_preview_url"] == "https://books.google.com/books?id=orwell1984"

        quality._store_result(con, candidate, audit_result, plan=plan)

    stored_candidate = row("SELECT description FROM candidates WHERE id=?", (candidate_id,))
    stored_quality = row(
        "SELECT opening_sentence, preview_url FROM candidate_quality WHERE candidate_id=?",
        (candidate_id,),
    )
    assert stored_candidate["description"] == synopsis
    assert stored_quality["opening_sentence"] == opening
    assert stored_quality["preview_url"] == "https://books.google.com/books?id=orwell1984"


def test_recommendations_api_projects_opening_sentence_and_preview_url():
    opening = "When the Moon rose in the Third Northern Hall I went to the Ninth Vestibule."
    preview = "https://books.google.com/books?id=gb-piranesi"
    with transaction() as con:
        src = con.execute("SELECT id FROM sources WHERE enabled=1 LIMIT 1").fetchone()
        if src is None:
            src_cur = con.execute(
                "INSERT INTO sources(name, url, kind, enabled) VALUES ('Test Source', 'https://example.com/feed', 'rss', 1)"
            )
            source_id = int(src_cur.lastrowid)
        else:
            source_id = int(src["id"])
        cur = con.execute(
            """INSERT INTO candidates(
                source_id, title, author, normalized_key, description, genres, score, status
            ) VALUES (?, ?, ?, ?, ?, '["Fantasy"]', 95, 'recommended')""",
            (source_id, "Piranesi", "Susanna Clarke", "piranesi::susanna clarke", "A house of endless halls."),
        )
        candidate_id = int(cur.lastrowid)
        con.execute(
            """UPDATE candidate_quality SET
                quality_status='accepted',
                opening_sentence=?,
                preview_url=?
            WHERE candidate_id=?""",
            (opening, preview, candidate_id),
        )
        projection = _candidate_quality_setting_projection(con)
        assert "opening_sentence" in projection
        assert "preview_url" in projection

    with TestClient(app) as client:
        resp = client.get("/api/recommendations?limit=20", headers=authenticated_headers())
        assert resp.status_code == 200
        payload = resp.json()
        matched = next(item for item in payload if item["id"] == candidate_id)
        assert matched["opening_sentence"] == opening
        assert matched["preview_url"] == preview


@pytest.mark.parametrize(
    ("access", "kept"),
    [
        ({"viewability": "PARTIAL"}, True),
        ({"viewability": "ALL_PAGES"}, True),
        ({"viewability": "NO_PAGES"}, False),
        ({"viewability": "UNKNOWN"}, False),
        ({}, False),
        (None, False),
    ],
)
def test_google_preview_link_requires_viewable_pages(access, kept):
    link = "https://books.google.com/books?id=gb1"
    item = {"volumeInfo": {"previewLink": link}, "accessInfo": access}
    assert covers.google_books_preview_url(item) == (link if kept else "")
