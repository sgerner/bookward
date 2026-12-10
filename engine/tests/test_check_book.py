import asyncio

import httpx
import respx
from fastapi.testclient import TestClient

from afterword_engine import covers
from afterword_engine.config import settings
from afterword_engine.database import initialize, row, transaction
from afterword_engine.main import app
from auth_helpers import authenticated_headers


def test_check_book_persists_dormant_candidate_and_returns_candidate_id(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    initialize(seed_demo=False)

    async def fake_enrich(items, **_kwargs):
        return [
            {
                **item,
                "description": "A gripping space opera set on a desert planet.",
                "genres": ["science fiction", "space opera"],
            }
            for item in items
        ]

    monkeypatch.setattr("afterword_engine.ingestion.enrich_book_metadata", fake_enrich)

    with TestClient(app, headers=authenticated_headers()) as client:
        with transaction() as con:
            con.execute(
                """INSERT INTO reads(title, author, rating, source)
                VALUES(?, ?, ?, 'manual')""",
                ("Dune", "Frank Herbert", 5),
            )

        before_count = row("SELECT COUNT(*) AS count FROM candidates")["count"]
        resp = client.post(
            "/api/check-book",
            json={"title": "Dune Messiah", "author": "Frank Herbert"},
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert isinstance(data["candidate_id"], int) and data["candidate_id"] > 0
        assert data["candidate_status"] == "checked"
        assert data["title"] == "Dune Messiah"
        assert data["author"] == "Frank Herbert"
        assert data["has_reads"] is True
        assert data["library_status"] is None
        assert data["library_rating"] is None
        assert 0.0 <= data["score"] <= 100.0
        assert data["verdict"] in {"Strong fit", "Good fit", "Mixed fit", "Weak fit"}
        assert isinstance(data["explanation"], list) and len(data["explanation"]) >= 1
        assert row("SELECT COUNT(*) AS count FROM candidates")["count"] == before_count + 1
        persisted = row("SELECT status, source_id FROM candidates WHERE id=?", (data["candidate_id"],))
        assert persisted["status"] == "checked"
        src = row("SELECT kind, enabled FROM sources WHERE id=?", (persisted["source_id"],))
        assert src["kind"] == "manual_check"
        assert src["enabled"] == 0
        # Hidden manual-check source must not appear in GET /api/sources
        sources_resp = client.get("/api/sources")
        assert sources_resp.status_code == 200
        assert all(s.get("kind") != "manual_check" for s in sources_resp.json())

        empty = client.post("/api/check-book", json={"title": "", "author": ""})
        assert empty.status_code == 400


@respx.mock
def test_check_book_isbn_only_resolves_canonical_metadata(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    initialize(seed_demo=False)

    isbn13 = "9780441172719"
    ol_route = respx.get(covers.OPEN_LIBRARY_SEARCH).mock(
        return_value=httpx.Response(
            200,
            json={
                "docs": [
                    {
                        "key": "/works/OL893415W",
                        "title": "Dune",
                        "author_name": ["Frank Herbert"],
                        "cover_i": 123456,
                        "first_publish_year": 1965,
                        "description": "Set on the desert planet Arrakis, Dune tells the story of Paul Atreides.",
                        "subject": ["Science Fiction", "Space Opera"],
                        "isbn": [isbn13],
                    }
                ]
            },
        )
    )
    gb_route = respx.get(covers.GOOGLE_BOOKS_SEARCH).mock(
        return_value=httpx.Response(200, json={"items": []})
    )

    with TestClient(app, headers=authenticated_headers()) as client:
        with transaction() as con:
            con.execute(
                "INSERT INTO reads(title, author, rating, source) VALUES(?, ?, ?, 'manual')",
                ("Hyperion", "Dan Simmons", 5),
            )

        before_count = row("SELECT COUNT(*) AS count FROM candidates")["count"]
        resp = client.post("/api/check-book", json={"isbn": isbn13})
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["title"] == "Dune"
        assert data["author"] == "Frank Herbert"
        assert "Arrakis" in data["description"]
        assert "123456" in data["cover_url"]
        assert any("science fiction" in g.lower() for g in data["genres"])
        assert data["isbn13"] == isbn13
        assert data["has_reads"] is True
        assert isinstance(data["candidate_id"], int) and data["candidate_id"] > 0
        assert ol_route.called
        assert gb_route.called
        assert row("SELECT COUNT(*) AS count FROM candidates")["count"] == before_count + 1


@respx.mock
def test_check_book_isbn_only_resolves_from_google_books_and_rejects_unverified_records(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    initialize(seed_demo=False)

    isbn13 = "9780593098233"
    respx.get(covers.OPEN_LIBRARY_SEARCH).mock(
        return_value=httpx.Response(
            200,
            json={
                "docs": [
                    {
                        # No ISBN returned -> unverified, must not be accepted when input title is blank
                        "key": "/works/OL999999W",
                        "title": "Wrong Unverified Book",
                        "author_name": ["Someone Else"],
                        "description": "Should be ignored.",
                    }
                ]
            },
        )
    )
    respx.get(covers.GOOGLE_BOOKS_SEARCH).mock(
        return_value=httpx.Response(
            200,
            json={
                "items": [
                    {
                        "id": "gb-dune-messiah",
                        "volumeInfo": {
                            "title": "Dune Messiah",
                            "authors": ["Frank Herbert"],
                            "description": "Twelve years after Paul Atreides became Emperor.",
                            "categories": ["Science Fiction"],
                            "publishedDate": "1969-10-15",
                            "imageLinks": {
                                "thumbnail": "http://books.google.com/books/content?id=gb-dune-messiah"
                            },
                            "industryIdentifiers": [
                                {"type": "ISBN_13", "identifier": isbn13}
                            ],
                        },
                    }
                ]
            },
        )
    )

    with TestClient(app, headers=authenticated_headers()) as client:
        resp = client.post("/api/check-book", json={"isbn": isbn13})
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["title"] == "Dune Messiah"
        assert data["author"] == "Frank Herbert"
        assert "Twelve years" in data["description"]
        assert data["cover_url"].startswith("https://books.google.com/")


@respx.mock
def test_check_book_title_without_author_returns_400_and_skips_remote_lookups(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    initialize(seed_demo=False)

    ol_route = respx.get(covers.OPEN_LIBRARY_SEARCH).mock(
        return_value=httpx.Response(200, json={"docs": []})
    )
    gb_route = respx.get(covers.GOOGLE_BOOKS_SEARCH).mock(
        return_value=httpx.Response(200, json={"items": []})
    )

    with TestClient(app, headers=authenticated_headers()) as client:
        resp = client.post("/api/check-book", json={"title": "Dune", "author": "", "isbn": ""})
        assert resp.status_code == 400
        detail = resp.json()["detail"].lower()
        assert "author" in detail and "isbn" in detail

        author_only = client.post(
            "/api/check-book", json={"title": "", "author": "Frank Herbert", "isbn": ""}
        )
        assert author_only.status_code == 400

    # Providers must also guard against direct unanchored title-only calls
    ol_direct = asyncio.run(covers._lookup_open_library_record("Dune", ""))
    gb_direct = asyncio.run(covers._lookup_google_books_record("Dune", ""))
    assert ol_direct["_fetch_trace"]["status"] == "skipped"
    assert gb_direct["_fetch_trace"]["status"] == "skipped"
    assert not ol_route.called
    assert not gb_route.called


def test_check_book_excludes_self_from_scoring_and_reports_read_status(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    initialize(seed_demo=False)

    async def fake_enrich(items, **_kwargs):
        return [
            {
                **item,
                "title": item["title"] or "Dune",
                "author": "Frank Herbert" if item["author"] == "Unknown author" else item["author"],
                "description": "Desert planet politics, sandworms, and spice melange.",
                "genres": ["science fiction", "space opera"],
            }
            for item in items
        ]

    monkeypatch.setattr("afterword_engine.ingestion.enrich_book_metadata", fake_enrich)

    with TestClient(app, headers=authenticated_headers()) as client:
        with transaction() as con:
            con.execute(
                "INSERT INTO reads(title, author, rating, isbn, source) VALUES(?, ?, ?, ?, 'manual')",
                ("Dune", "Frank Herbert", 5, "9780441172719"),
            )
            con.execute(
                "INSERT INTO reads(title, author, rating, source) VALUES(?, ?, ?, 'manual')",
                ("Pride and Prejudice", "Jane Austen", 5),
            )

        resp = client.post(
            "/api/check-book",
            json={"title": "Dune", "author": "Frank Herbert"},
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["library_status"] == "read"
        assert data["library_rating"] == 5.0
        assert all("Dune" not in reason for reason in data["explanation"]), data["explanation"]
        # Leave-one-out against an unrelated Regency romance read must not self-score near 100
        assert data["score"] < 80.0

        # ISBN-only check of the same read book also returns read status + rating
        isbn_resp = client.post("/api/check-book", json={"isbn": "9780441172719"})
        assert isbn_resp.status_code == 200, isbn_resp.text
        isbn_data = isbn_resp.json()
        assert isbn_data["title"] == "Dune"
        assert isbn_data["library_status"] == "read"
        assert isbn_data["library_rating"] == 5.0
        assert all("Dune" not in reason for reason in isbn_data["explanation"])


def test_check_book_reports_library_status_for_shelves_shortlist_and_decisions(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    initialize(seed_demo=False)

    async def fake_enrich(items, **_kwargs):
        return [
            {
                **item,
                "description": "Speculative fiction novel.",
                "genres": ["science fiction"],
            }
            for item in items
        ]

    monkeypatch.setattr("afterword_engine.ingestion.enrich_book_metadata", fake_enrich)

    with TestClient(app, headers=authenticated_headers()) as client:
        with transaction() as con:
            con.execute("DELETE FROM reads")
            con.execute("DELETE FROM candidates")
            con.execute(
                "INSERT INTO reads(title, author, rating, source) VALUES(?, ?, ?, 'manual')",
                ("The Left Hand of Darkness", "Ursula K. Le Guin", 5),
            )
            con.execute(
                "INSERT INTO goodreads_shelf_items(shelf, source, title, author) VALUES(?, 'goodreads_csv', ?, ?)",
                ("currently-reading", "Piranesi", "Susanna Clarke"),
            )
            con.execute(
                "INSERT INTO goodreads_shelf_items(shelf, source, title, author) VALUES(?, 'goodreads_csv', ?, ?)",
                ("did-not-finish", "Infinite Jest", "David Foster Wallace"),
            )
            con.execute(
                "INSERT INTO goodreads_shelf_items(shelf, source, title, author) VALUES(?, 'goodreads_csv', ?, ?)",
                ("to-read", "Ancillary Justice", "Ann Leckie"),
            )
            con.execute(
                "INSERT INTO candidates(title, author, status, normalized_key) VALUES(?, ?, 'saved', 'k-saved')",
                ("A Memory Called Empire", "Arkady Martine"),
            )
            con.execute(
                "INSERT INTO candidates(title, author, status, normalized_key) VALUES(?, ?, 'imported', 'k-imported')",
                ("Project Hail Mary", "Andy Weir"),
            )
            rej_cur = con.execute(
                "INSERT INTO candidates(title, author, status, normalized_key) VALUES(?, ?, 'rejected', 'k-rejected')",
                ("Ready Player Two", "Ernest Cline"),
            )
            con.execute(
                "INSERT INTO feedback(candidate_id, action) VALUES(?, 'reject')",
                (rej_cur.lastrowid,),
            )
            undone_cur = con.execute(
                "INSERT INTO candidates(title, author, status, normalized_key) VALUES(?, ?, 'rejected', 'k-undone')",
                ("Children of Time", "Adrian Tchaikovsky"),
            )
            con.execute(
                "INSERT INTO feedback(candidate_id, action) VALUES(?, 'reject')",
                (undone_cur.lastrowid,),
            )
            con.execute(
                "INSERT INTO feedback(candidate_id, action) VALUES(?, 'restore')",
                (undone_cur.lastrowid,),
            )

        expected = [
            ("Piranesi", "Susanna Clarke", "currently-reading"),
            ("Infinite Jest", "David Foster Wallace", "did-not-finish"),
            ("Ancillary Justice", "Ann Leckie", "to-read"),
            ("A Memory Called Empire", "Arkady Martine", "saved"),
            ("Project Hail Mary", "Andy Weir", "imported"),
            ("Ready Player Two", "Ernest Cline", "rejected"),
            ("Children of Time", "Adrian Tchaikovsky", None),
        ]
        for title, author, expected_status in expected:
            resp = client.post(
                "/api/check-book",
                json={"title": title, "author": author},
            )
            assert resp.status_code == 200, resp.text
            assert resp.json()["library_status"] == expected_status, (title, resp.json())


@respx.mock
def test_check_book_search_disambiguates_and_annotates_library_status(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    initialize(seed_demo=False)

    respx.get(covers.OPEN_LIBRARY_SEARCH).mock(
        return_value=httpx.Response(
            200,
            json={
                "docs": [
                    {
                        "key": "/works/OL893415W",
                        "title": "Dune",
                        "author_name": ["Frank Herbert"],
                        "cover_i": 123456,
                        "first_publish_year": 1965,
                        "description": "Set on Arrakis.",
                        "subject": ["Science Fiction", "Space Opera"],
                        "isbn": ["9780441172719"],
                    },
                    {
                        "key": "/works/OL893416W",
                        "title": "Dune Messiah",
                        "author_name": ["Frank Herbert"],
                        "cover_i": 234567,
                        "first_publish_year": 1969,
                        "description": "The second Dune novel.",
                        "subject": ["Science Fiction"],
                        "isbn": ["9780593098233"],
                    },
                    {
                        "key": "/works/OL893417W",
                        "title": "Children of Dune",
                        "author_name": ["Frank Herbert"],
                        "first_publish_year": 1976,
                        "subject": ["Science Fiction"],
                    },
                    {
                        "key": "/works/OL893418W",
                        "title": "God Emperor of Dune",
                        "author_name": ["Frank Herbert"],
                        "first_publish_year": 1981,
                    },
                ]
            },
        )
    )
    respx.get(covers.GOOGLE_BOOKS_SEARCH).mock(
        return_value=httpx.Response(
            200,
            json={
                "items": [
                    {
                        # Duplicate of Dune by ISBN — should merge instead of duplicating
                        "id": "gb-dune",
                        "volumeInfo": {
                            "title": "Dune",
                            "authors": ["Frank Herbert"],
                            "description": "Set on the desert planet Arrakis, Dune tells the story of Paul Atreides.",
                            "categories": ["Science Fiction"],
                            "publishedDate": "1965-08-01",
                            "industryIdentifiers": [
                                {"type": "ISBN_13", "identifier": "9780441172719"}
                            ],
                        },
                    },
                    {
                        "id": "gb-heretics",
                        "volumeInfo": {
                            "title": "Heretics of Dune",
                            "authors": ["Frank Herbert"],
                            "publishedDate": "1984",
                            "categories": ["Science Fiction"],
                        },
                    },
                    {
                        "id": "gb-chapterhouse",
                        "volumeInfo": {
                            "title": "Chapterhouse: Dune",
                            "authors": ["Frank Herbert"],
                            "publishedDate": "1985",
                        },
                    },
                ]
            },
        )
    )

    with TestClient(app, headers=authenticated_headers()) as client:
        with transaction() as con:
            con.execute(
                "INSERT INTO reads(title, author, rating, isbn, source) VALUES(?, ?, ?, ?, 'manual')",
                ("Dune", "Frank Herbert", 5, "9780441172719"),
            )
            saved_cur = con.execute(
                "INSERT INTO candidates(title, author, status, normalized_key) VALUES(?, ?, 'saved', 'k-dm')",
                ("Dune Messiah", "Frank Herbert"),
            )
            saved_id = int(saved_cur.lastrowid)
            con.execute(
                "INSERT INTO goodreads_shelf_items(shelf, source, title, author) VALUES('to-read', 'goodreads_csv', ?, ?)",
                ("Children of Dune", "Frank Herbert"),
            )

        empty_resp = client.get("/api/check-book/search", params={"q": "   "})
        assert empty_resp.status_code == 400

        resp = client.get("/api/check-book/search", params={"q": "Dune"})
        assert resp.status_code == 200, resp.text
        payload = resp.json()
        assert payload["query"] == "Dune"
        results = payload["results"]
        # Bounded to 5 matches and deduplicated across Open Library + Google Books
        assert len(results) == 5
        titles = [r["title"] for r in results]
        assert titles.count("Dune") == 1

        by_title = {r["title"]: r for r in results}
        assert by_title["Dune"]["library_status"] == "read"
        assert by_title["Dune"]["library_rating"] == 5.0
        assert "Paul Atreides" in by_title["Dune"]["description"]  # merged richer description
        assert by_title["Dune"]["publish_year"] == 1965

        assert by_title["Dune Messiah"]["library_status"] == "saved"
        assert by_title["Dune Messiah"]["candidate_id"] == saved_id

        assert by_title["Children of Dune"]["library_status"] == "to-read"
        assert by_title["God Emperor of Dune"]["library_status"] is None


@respx.mock
def test_check_book_search_applies_catalog_guards_and_respects_explicit_and_isbn_queries(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    initialize(seed_demo=False)

    ol_route = respx.get(covers.OPEN_LIBRARY_SEARCH).mock(
        return_value=httpx.Response(
            200,
            json={
                "docs": [
                    {
                        "key": "/works/OL1W",
                        "title": "Dune",
                        "author_name": ["Frank Herbert"],
                        "language": ["eng"],
                        "subject": ["Science Fiction"],
                        "isbn": ["9780441172719"],
                    },
                    {
                        "key": "/works/OL2W",
                        "title": "Dune",
                        "author_name": ["Frank Herbert"],
                        "language": ["spa"],
                        "subject": ["Science Fiction"],
                    },
                    {
                        "key": "/works/OL3W",
                        "title": "Dune (Spanish Edition)",
                        "author_name": ["Frank Herbert"],
                        "language": ["eng", "spa"],
                    },
                    {
                        "key": "/works/OL4W",
                        "title": "Dune: Study Guide",
                        "author_name": ["BookCaps"],
                        "language": ["eng"],
                        "subject": ["Study Aids"],
                    },
                    {
                        "key": "/works/OL5W",
                        "title": "Dune Notes",
                        "author_name": ["Study Press"],
                        "language": ["eng"],
                        "subject": ["Study Aids / Book Notes"],
                    },
                ]
            },
        )
    )
    respx.get(covers.GOOGLE_BOOKS_SEARCH).mock(
        return_value=httpx.Response(
            200,
            json={
                "items": [
                    {
                        "id": "gb-fr",
                        "volumeInfo": {
                            "title": "Dune",
                            "authors": ["Frank Herbert"],
                            "language": "fr",
                            "categories": ["Science Fiction"],
                        },
                    },
                    {
                        "id": "gb-de-title",
                        "volumeInfo": {
                            "title": "Dune (German Edition)",
                            "authors": ["Frank Herbert"],
                            "language": "en",
                        },
                    },
                    {
                        "id": "gb-summary",
                        "volumeInfo": {
                            "title": "Summary and Analysis of Dune",
                            "authors": ["QuickRead"],
                            "language": "en",
                        },
                    },
                    {
                        "id": "gb-cat-study",
                        "volumeInfo": {
                            "title": "Dune Companion Notes",
                            "authors": ["Exam Press"],
                            "language": "en",
                            "categories": ["Study Aids / Book Notes"],
                        },
                    },
                    {
                        "id": "gb-clean",
                        "volumeInfo": {
                            "title": "Dune Messiah",
                            "authors": ["Frank Herbert"],
                            "language": "en",
                            "categories": ["Science Fiction"],
                        },
                    },
                ]
            },
        )
    )

    with TestClient(app, headers=authenticated_headers()) as client:
        resp = client.get("/api/check-book/search", params={"q": "Dune"})
        assert resp.status_code == 200, resp.text
        results = resp.json()["results"]
        assert [r["title"] for r in results] == ["Dune", "Dune Messiah"]
        assert ol_route.called
        fields_param = str(ol_route.calls.last.request.url.params.get("fields") or "")
        assert "language" in fields_param.split(",")

    # Explicit foreign-edition query should allow matching foreign editions
    respx.get(covers.OPEN_LIBRARY_SEARCH).mock(
        return_value=httpx.Response(
            200,
            json={
                "docs": [
                    {
                        "key": "/works/OL10W",
                        "title": "Dune (Spanish Edition)",
                        "author_name": ["Frank Herbert"],
                        "language": ["spa"],
                    },
                    {
                        "key": "/works/OL11W",
                        "title": "Dune",
                        "author_name": ["Frank Herbert"],
                        "language": ["eng"],
                    },
                ]
            },
        )
    )
    respx.get(covers.GOOGLE_BOOKS_SEARCH).mock(
        return_value=httpx.Response(
            200,
            json={
                "items": [
                    {
                        "id": "gb-es",
                        "volumeInfo": {
                            "title": "Dune (Spanish Edition)",
                            "authors": ["Frank Herbert"],
                            "language": "es",
                        },
                    },
                ]
            },
        )
    )

    with TestClient(app, headers=authenticated_headers()) as client:
        resp = client.get("/api/check-book/search", params={"q": "Dune Spanish edition"})
        assert resp.status_code == 200, resp.text
        results = resp.json()["results"]
        assert [r["title"] for r in results] == ["Dune (Spanish Edition)"]

    # Explicit study-guide query should allow matching study guides
    respx.get(covers.OPEN_LIBRARY_SEARCH).mock(
        return_value=httpx.Response(
            200,
            json={
                "docs": [
                    {
                        "key": "/works/OL12W",
                        "title": "Dune: Study Guide",
                        "author_name": ["BookCaps"],
                        "language": ["eng"],
                        "subject": ["Study Aids"],
                    },
                ]
            },
        )
    )
    respx.get(covers.GOOGLE_BOOKS_SEARCH).mock(
        return_value=httpx.Response(200, json={"items": []})
    )

    with TestClient(app, headers=authenticated_headers()) as client:
        resp = client.get("/api/check-book/search", params={"q": "Dune study guide"})
        assert resp.status_code == 200, resp.text
        results = resp.json()["results"]
        assert [r["title"] for r in results] == ["Dune: Study Guide"]

    # Exact ISBN lookup should bypass title, language, and derivative subject guards
    respx.get(covers.OPEN_LIBRARY_SEARCH).mock(
        return_value=httpx.Response(
            200,
            json={
                "docs": [
                    {
                        "key": "/works/OL20W",
                        "title": "Dune (Spanish Edition)",
                        "author_name": ["Frank Herbert"],
                        "language": ["spa"],
                        "subject": ["Study Aids"],
                        "isbn": ["9788466353779"],
                    },
                ]
            },
        )
    )
    respx.get(covers.GOOGLE_BOOKS_SEARCH).mock(
        return_value=httpx.Response(
            200,
            json={
                "items": [
                    {
                        "id": "gb-isbn-es",
                        "volumeInfo": {
                            "title": "Dune (Spanish Edition)",
                            "authors": ["Frank Herbert"],
                            "description": "Edicion en espanol de Dune.",
                            "language": "es",
                            "categories": ["Study Aids"],
                            "industryIdentifiers": [
                                {"type": "ISBN_13", "identifier": "9788466353779"}
                            ],
                        },
                    },
                ]
            },
        )
    )

    with TestClient(app, headers=authenticated_headers()) as client:
        resp = client.get("/api/check-book/search", params={"q": "9788466353779"})
        assert resp.status_code == 200, resp.text
        results = resp.json()["results"]
        assert len(results) == 1
        assert results[0]["title"] == "Dune (Spanish Edition)"
        assert results[0]["isbn13"] == "9788466353779"
        assert "Edicion en espanol" in results[0]["description"]


@respx.mock
def test_check_book_search_deduplicates_folded_variants_and_unknown_authors(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    initialize(seed_demo=False)

    respx.get(covers.OPEN_LIBRARY_SEARCH).mock(
        return_value=httpx.Response(
            200,
            json={
                "docs": [
                    {
                        "key": "/works/OL101W",
                        "title": "Les Misérables",
                        "author_name": ["Gabriel García Márquez"],
                        "cover_i": 101,
                        "description": "Short OL description.",
                    },
                    {
                        "key": "/works/OL102W",
                        "title": "The Left Hand of Darkness",
                        "author_name": ["Ursula Le Guin"],
                        "cover_i": 102,
                    },
                    {
                        "key": "/works/OL103W",
                        "title": "Sapiens",
                        "author_name": ["Yuval Noah Harari"],
                        "cover_i": 103,
                    },
                    {
                        "key": "/works/OL104W",
                        "title": "Mysterious Almanac",
                        "author_name": [],
                        "description": "Short unknown-author description.",
                    },
                ]
            },
        )
    )
    respx.get(covers.GOOGLE_BOOKS_SEARCH).mock(
        return_value=httpx.Response(
            200,
            json={
                "items": [
                    {
                        # Diacritic variant in both title and author (no shared ISBN)
                        "id": "gb-diacritics",
                        "volumeInfo": {
                            "title": "Les Miserables",
                            "authors": ["Gabriel Garcia Marquez"],
                            "description": "Much richer Google Books description for diacritic variant.",
                        },
                    },
                    {
                        # Author initial variant (no shared ISBN)
                        "id": "gb-initials",
                        "volumeInfo": {
                            "title": "The Left Hand of Darkness",
                            "authors": ["U. Le Guin"],
                            "description": "A Hainish Cycle classic merged via initials.",
                        },
                    },
                    {
                        # Subtitle variant (no shared ISBN)
                        "id": "gb-subtitle",
                        "volumeInfo": {
                            "title": "Sapiens: A Brief History of Humankind",
                            "authors": ["Yuval Noah Harari"],
                            "description": "History of humankind merged via subtitle folding.",
                        },
                    },
                    {
                        # Second Unknown author entry for same title — should merge
                        "id": "gb-unknown-merge",
                        "volumeInfo": {
                            "title": "Mysterious Almanac",
                            "authors": [],
                            "description": "Richer unknown-author description merged when both lack authors.",
                        },
                    },
                    {
                        # Known author for same title — must NOT merge with Unknown author
                        "id": "gb-known-distinct",
                        "volumeInfo": {
                            "title": "Mysterious Almanac",
                            "authors": ["Jane Doe"],
                            "description": "Known-author edition stays separate.",
                        },
                    },
                ]
            },
        )
    )

    with TestClient(app, headers=authenticated_headers()) as client:
        resp = client.get("/api/check-book/search", params={"q": "Classic books", "limit": 5})
        assert resp.status_code == 200, resp.text
        results = resp.json()["results"]
        assert len(results) == 5

        by_title_author = {(r["title"], r["author"]): r for r in results}
        assert (
            "Much richer Google Books description"
            in by_title_author[("Les Misérables", "Gabriel García Márquez")]["description"]
        )
        assert (
            "merged via initials"
            in by_title_author[("The Left Hand of Darkness", "Ursula Le Guin")]["description"]
        )
        assert (
            "merged via subtitle folding"
            in by_title_author[("Sapiens", "Yuval Noah Harari")]["description"]
        )
        assert (
            "Richer unknown-author description"
            in by_title_author[("Mysterious Almanac", "Unknown author")]["description"]
        )
        assert (
            "Known-author edition stays separate."
            in by_title_author[("Mysterious Almanac", "Jane Doe")]["description"]
        )


def test_check_book_upsert_idempotency_and_discover_exclusion(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    initialize(seed_demo=False)

    async def fake_enrich(items, **_kwargs):
        return items

    monkeypatch.setattr("afterword_engine.ingestion.enrich_book_metadata", fake_enrich)

    with TestClient(app, headers=authenticated_headers()) as client:
        with transaction() as con:
            con.execute(
                "INSERT INTO reads(title, author, rating, source) VALUES(?, ?, ?, 'manual')",
                ("The Left Hand of Darkness", "Ursula K. Le Guin", 5),
            )
            saved_cur = con.execute(
                "INSERT INTO candidates(title, author, status, normalized_key) VALUES(?, ?, 'saved', 'k-piranesi')",
                ("Piranesi", "Susanna Clarke"),
            )
            existing_saved_id = int(saved_cur.lastrowid)

        first = client.post(
            "/api/check-book",
            json={
                "title": "The Dispossessed",
                "author": "Ursula K. Le Guin",
                "description": "An ambiguous utopia across twin worlds.",
                "genres": ["science fiction"],
                "release_date": "1974",
                "date_kind": "year",
                "isbn13": "9780061054884",
            },
        )
        assert first.status_code == 200, first.text
        first_data = first.json()
        cid = first_data["candidate_id"]
        assert cid > 0
        assert first_data["candidate_status"] == "checked"
        assert first_data["release_date"] == "1974"
        assert first_data["isbn13"] == "9780061054884"

        # Checking the exact same book again is idempotent and reuses candidate_id
        second = client.post(
            "/api/check-book",
            json={
                "title": "The Dispossessed",
                "author": "Ursula K. Le Guin",
                "description": "An ambiguous utopia across twin worlds.",
                "genres": ["science fiction"],
            },
        )
        assert second.status_code == 200, second.text
        assert second.json()["candidate_id"] == cid

        # Checking an already-shortlisted candidate reuses its ID and preserves 'saved' status
        saved_check = client.post(
            "/api/check-book",
            json={
                "title": "Piranesi",
                "author": "Susanna Clarke",
                "description": "A house of infinite halls and statues.",
                "genres": ["fantasy"],
            },
        )
        assert saved_check.status_code == 200, saved_check.text
        assert saved_check.json()["candidate_id"] == existing_saved_id
        assert saved_check.json()["candidate_status"] == "saved"
        assert row("SELECT status FROM candidates WHERE id=?", (existing_saved_id,))["status"] == "saved"

        # Dormant checked candidate must NOT appear in Discover feed
        discover_resp = client.get("/api/recommendations")
        assert discover_resp.status_code == 200
        discover_payload = discover_resp.json()
        discover_items = discover_payload if isinstance(discover_payload, list) else discover_payload.get("items", [])
        discover_ids = {item["id"] for item in discover_items}
        assert cid not in discover_ids

        # Shortlisting the dormant candidate via existing feedback endpoint moves it into Shortlist
        save_resp = client.post(
            f"/api/recommendations/{cid}/feedback",
            json={"action": "save"},
        )
        assert save_resp.status_code == 200, save_resp.text
        assert save_resp.json()["status"] == "saved"
        assert row("SELECT status FROM candidates WHERE id=?", (cid,))["status"] == "saved"

        # Marking it read via existing read endpoint transitions it cleanly to read
        read_resp = client.post(
            f"/api/recommendations/{cid}/read",
            json={"rating": 4.5},
        )
        assert read_resp.status_code == 200, read_resp.text
        assert row("SELECT status FROM candidates WHERE id=?", (cid,))["status"] == "read"




def test_check_book_rejects_non_http_cover_urls(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    initialize(seed_demo=False)

    async def fake_enrich(items, **_kwargs):
        return items

    monkeypatch.setattr("afterword_engine.ingestion.enrich_book_metadata", fake_enrich)

    with TestClient(app, headers=authenticated_headers()) as client:
        for bad in ("javascript:alert(1)", "data:image/png;base64,AAAA", "//evil.example/c.png", "ftp://x.example/c.png"):
            resp = client.post(
                "/api/check-book",
                json={"title": "Dune", "author": "Frank Herbert", "cover_url": bad},
            )
            assert resp.status_code == 422, (bad, resp.text)
        ok = client.post(
            "/api/check-book",
            json={"title": "Dune", "author": "Frank Herbert", "cover_url": "https://covers.example/dune.jpg"},
        )
        assert ok.status_code == 200, ok.text
        assert (
            row("SELECT cover_url FROM candidates WHERE id=?", (ok.json()["candidate_id"],))["cover_url"]
            == "https://covers.example/dune.jpg"
        )


def test_checked_candidates_are_excluded_from_audits_and_pruned_after_30_days(tmp_path, monkeypatch):
    from afterword_engine.quality import _due_candidate_quality_breakdown

    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    initialize(seed_demo=False)

    async def fake_enrich(items, **_kwargs):
        return items

    monkeypatch.setattr("afterword_engine.ingestion.enrich_book_metadata", fake_enrich)

    with TestClient(app, headers=authenticated_headers()) as client:
        first = client.post("/api/check-book", json={"title": "Old Check", "author": "A. Author"})
        second = client.post("/api/check-book", json={"title": "Kept Check", "author": "B. Author"})
        assert first.status_code == second.status_code == 200
        old_id = first.json()["candidate_id"]
        kept_id = second.json()["candidate_id"]
        assert _due_candidate_quality_breakdown()[0] == 0

        with transaction() as con:
            for cid in (old_id, kept_id):
                con.execute(
                    "UPDATE candidates SET updated_at=datetime('now','-40 days') WHERE id=?",
                    (cid,),
                )
            con.execute("INSERT INTO feedback(candidate_id, action) VALUES(?, 'save')", (kept_id,))

        third = client.post("/api/check-book", json={"title": "New Check", "author": "C. Author"})
        assert third.status_code == 200
        assert row("SELECT id FROM candidates WHERE id=?", (old_id,)) is None
        assert row("SELECT id FROM candidates WHERE id=?", (kept_id,)) is not None
        assert row("SELECT id FROM candidates WHERE id=?", (third.json()["candidate_id"],)) is not None


@respx.mock
def test_check_book_rejects_invalid_isbns_before_catalog_lookups(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    initialize(seed_demo=False)

    ol_route = respx.get(covers.OPEN_LIBRARY_SEARCH).mock(
        return_value=httpx.Response(200, json={"docs": []})
    )
    gb_route = respx.get(covers.GOOGLE_BOOKS_SEARCH).mock(
        return_value=httpx.Response(200, json={"items": []})
    )

    with TestClient(app, headers=authenticated_headers()) as client:
        for payload in (
            {"isbn": "not-an-isbn"},
            {"isbn": "9780441172710"},  # bad ISBN-13 checksum
            {"isbn": "0441172710"},  # bad ISBN-10 checksum
            {"title": "Dune", "author": "Frank Herbert", "isbn13": "9780441172710"},
            {"title": "Dune", "author": "Frank Herbert", "isbn10": "0441172710"},
        ):
            resp = client.post("/api/check-book", json=payload)
            assert resp.status_code == 400, (payload, resp.text)
            assert "checksum" in resp.json()["detail"].lower()

        for bad_q in ("9780441172710", "0441172710", "ISBN 978-0-441-17271-0", "ISBN 12345"):
            search_resp = client.get("/api/check-book/search", params={"q": bad_q})
            assert search_resp.status_code == 400, (bad_q, search_resp.text)
            assert "checksum" in search_resp.json()["detail"].lower()

        assert not ol_route.called
        assert not gb_route.called

        # Numeric book titles like "1984" must NOT be rejected as invalid ISBNs
        title_resp = client.get("/api/check-book/search", params={"q": "1984"})
        assert title_resp.status_code == 200, title_resp.text
        assert ol_route.called


@respx.mock
def test_check_book_unresolved_isbn_returns_404_without_fabricating_score_or_candidate(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    initialize(seed_demo=False)

    respx.get(covers.OPEN_LIBRARY_SEARCH).mock(
        return_value=httpx.Response(200, json={"docs": []})
    )
    respx.get(covers.GOOGLE_BOOKS_SEARCH).mock(
        return_value=httpx.Response(200, json={"items": []})
    )

    with TestClient(app, headers=authenticated_headers()) as client:
        with transaction() as con:
            con.execute(
                "INSERT INTO reads(title, author, rating, source) VALUES(?, ?, ?, 'manual')",
                ("Dune", "Frank Herbert", 5),
            )

        before_count = row("SELECT COUNT(*) AS count FROM candidates")["count"]
        # Valid ISBN-13 checksum (978-0-306-40615-7), absent from mocked catalogs
        resp = client.post("/api/check-book", json={"isbn": "9780306406157"})
        assert resp.status_code == 404, resp.text
        detail = resp.json()["detail"].lower()
        assert "title" in detail and "author" in detail
        assert row("SELECT COUNT(*) AS count FROM candidates")["count"] == before_count


def test_check_book_zero_read_and_single_read_self_check_omit_numeric_score(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    initialize(seed_demo=False)

    async def fake_enrich(items, **_kwargs):
        return [
            {
                **item,
                "description": "Desert planet politics and spice melange.",
                "genres": ["science fiction"],
            }
            for item in items
        ]

    monkeypatch.setattr("afterword_engine.ingestion.enrich_book_metadata", fake_enrich)

    with TestClient(app, headers=authenticated_headers()) as client:
        with transaction() as con:
            con.execute("DELETE FROM reads")
            con.execute("DELETE FROM candidates")

        # 1. Zero reads
        zero_resp = client.post(
            "/api/check-book",
            json={"title": "Dune", "author": "Frank Herbert"},
        )
        assert zero_resp.status_code == 200, zero_resp.text
        zero_data = zero_resp.json()
        assert zero_data["has_reads"] is False
        assert zero_data["score"] is None
        assert zero_data["matched_candidate_id"] is None
        assert "personalize" in zero_data["verdict"].lower()

        # 2. Single read, checking that same read (0 remaining comparison reads)
        with transaction() as con:
            con.execute(
                "INSERT INTO reads(title, author, rating, source) VALUES(?, ?, ?, 'manual')",
                ("Dune", "Frank Herbert", 5),
            )
            saved_cur = con.execute(
                "INSERT INTO candidates(title, author, status, normalized_key) VALUES(?, ?, 'saved', 'k-dm-match')",
                ("Dune Messiah", "Frank Herbert"),
            )
            saved_id = int(saved_cur.lastrowid)

        self_resp = client.post(
            "/api/check-book",
            json={"title": "Dune", "author": "Frank Herbert"},
        )
        assert self_resp.status_code == 200, self_resp.text
        self_data = self_resp.json()
        assert self_data["library_status"] == "read"
        assert self_data["has_reads"] is False
        assert self_data["score"] is None
        assert "compare" in self_data["verdict"].lower()
        assert any("no other read" in line.lower() for line in self_data["explanation"])

        # 3. Checking a DIFFERENT book with 1 read produces a real score and matched_candidate_id
        other_resp = client.post(
            "/api/check-book",
            json={"title": "Dune Messiah", "author": "Frank Herbert"},
        )
        assert other_resp.status_code == 200, other_resp.text
        other_data = other_resp.json()
        assert other_data["has_reads"] is True
        assert isinstance(other_data["score"], (int, float))
        assert other_data["matched_candidate_id"] == saved_id
        assert other_data["candidate_id"] == saved_id

