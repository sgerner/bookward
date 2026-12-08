import asyncio

import httpx
import respx
from fastapi.testclient import TestClient

from afterword_engine import covers
from afterword_engine.config import settings
from afterword_engine.database import initialize, row, transaction
from afterword_engine.main import app
from auth_helpers import authenticated_headers


def test_check_book_scores_ephemerally_without_saving_candidate(tmp_path, monkeypatch):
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
        assert data["title"] == "Dune Messiah"
        assert data["author"] == "Frank Herbert"
        assert data["has_reads"] is True
        assert data["library_status"] is None
        assert data["library_rating"] is None
        assert 0.0 <= data["score"] <= 100.0
        assert data["verdict"] in {"Strong fit", "Good fit", "Mixed fit", "Weak fit"}
        assert isinstance(data["explanation"], list) and len(data["explanation"]) >= 1
        assert row("SELECT COUNT(*) AS count FROM candidates")["count"] == before_count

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
        assert ol_route.called
        assert gb_route.called
        assert row("SELECT COUNT(*) AS count FROM candidates")["count"] == before_count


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
def test_check_book_title_only_resolves_author_and_metadata_without_author_filter(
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
                        "key": "/works/OL_NO_AUTHOR",
                        "title": "Dune",
                        "author_name": [],
                        "description": "Should be ignored because author is missing.",
                    },
                    {
                        "key": "/works/OL_SUBTITLE",
                        "title": "Dune: Messiah",
                        "author_name": ["Frank Herbert"],
                        "description": "Should be ignored because title is not an exact match.",
                    },
                    {
                        "key": "/works/OL_LOW_SIGNAL",
                        "title": "Dune",
                        "author_name": ["Other Author"],
                    },
                    {
                        "key": "/works/OL893415W",
                        "title": "Dune",
                        "author_name": ["Frank Herbert"],
                        "cover_i": 654321,
                        "first_publish_year": 1965,
                        "description": "Set on the desert planet Arrakis, Dune follows Paul Atreides.",
                        "subject": ["Science Fiction", "Space Opera"],
                    },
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

        resp = client.post(
            "/api/check-book", json={"title": "Dune", "author": "", "isbn": ""}
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["title"] == "Dune"
        assert data["author"] == "Frank Herbert"
        assert "Arrakis" in data["description"]
        assert "654321" in data["cover_url"]
        assert any("science fiction" in g.lower() for g in data["genres"])
        assert data["has_reads"] is True
        assert 0.0 <= data["score"] <= 100.0
        assert ol_route.called
        assert gb_route.called
        ol_params = ol_route.calls[0].request.url.params
        assert ol_params.get("title") == "Dune"
        assert "author" not in ol_params
        gb_q = gb_route.calls[0].request.url.params.get("q", "")
        assert gb_q == "intitle:Dune"
        assert "inauthor:" not in gb_q

        author_only = client.post(
            "/api/check-book", json={"title": "", "author": "Frank Herbert", "isbn": ""}
        )
        assert author_only.status_code == 400

    # Strict default calls must still skip unanchored title-only lookups with zero HTTP calls
    ol_calls_before = ol_route.call_count
    gb_calls_before = gb_route.call_count
    ol_direct = asyncio.run(covers._lookup_open_library_record("Dune", ""))
    gb_direct = asyncio.run(covers._lookup_google_books_record("Dune", ""))
    strict_meta = asyncio.run(covers.resolve_book_metadata("Dune", "Unknown author"))
    assert ol_direct["_fetch_trace"]["status"] == "skipped"
    assert gb_direct["_fetch_trace"]["status"] == "skipped"
    assert strict_meta["provider"] == ""
    assert ol_route.call_count == ol_calls_before
    assert gb_route.call_count == gb_calls_before


@respx.mock
def test_check_book_invalid_isbn_only_returns_400(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    initialize(seed_demo=False)

    ol_route = respx.get(covers.OPEN_LIBRARY_SEARCH).mock(
        return_value=httpx.Response(200, json={"docs": []})
    )
    gb_route = respx.get(covers.GOOGLE_BOOKS_SEARCH).mock(
        return_value=httpx.Response(200, json={"items": []})
    )

    with TestClient(app, headers=authenticated_headers()) as client:
        for bad_isbn in ("not-an-isbn", "12345", "9780441172710"):
            resp = client.post(
                "/api/check-book", json={"title": "", "author": "", "isbn": bad_isbn}
            )
            assert resp.status_code == 400
            detail = resp.json()["detail"].lower()
            assert "isbn" in detail

    assert not ol_route.called
    assert not gb_route.called


@respx.mock
def test_check_book_unmatched_inputs_score_and_note_unavailable_metadata(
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

        isbn_resp = client.post(
            "/api/check-book", json={"title": "", "author": "", "isbn": "978-0-441-17271-9"}
        )
        assert isbn_resp.status_code == 200, isbn_resp.text
        isbn_data = isbn_resp.json()
        assert isbn_data["title"] == "9780441172719"
        assert isbn_data["author"] == "Unknown author"
        assert any("catalog metadata was unavailable" in r.lower() for r in isbn_data["explanation"])

        title_resp = client.post(
            "/api/check-book", json={"title": "Completely Uncataloged Novel", "author": "", "isbn": ""}
        )
        assert title_resp.status_code == 200, title_resp.text
        title_data = title_resp.json()
        assert title_data["title"] == "Completely Uncataloged Novel"
        assert title_data["author"] == "Unknown author"
        assert any("catalog metadata was unavailable" in r.lower() for r in title_data["explanation"])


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

