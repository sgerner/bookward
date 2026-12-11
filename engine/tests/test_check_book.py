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


def test_check_book_library_status_avoids_per_row_read_identity_rebuilds(
    tmp_path, monkeypatch
):
    from afterword_engine import scoring
    from afterword_engine.database import rows
    from afterword_engine.identity import ReadIdentityIndex

    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    initialize(seed_demo=False)

    with transaction() as con:
        # Multiple reads including duplicate editions to verify reversed() tie-breaking
        con.executemany(
            "INSERT INTO reads(title, author, rating, isbn, source) VALUES(?, ?, ?, ?, 'manual')",
            [
                ("Dune", "Frank Herbert", 4, "9780441172719"),
                ("Dune: Deluxe Edition", "Frank Herbert", 5, "9780441172719"),
                ("Dune: Collector's Edition", "Frank Herbert", None, ""),
                ("Hyperion", "Dan Simmons", 4.5, ""),
                ("Unknown Author Read", "Unknown author", 3, ""),
            ],
        )
        con.executemany(
            "INSERT INTO goodreads_shelf_items(shelf, source, title, author, isbn) "
            "VALUES(?, 'goodreads_csv', ?, ?, ?)",
            [
                ("currently-reading", "Piranesi", "Susanna Clarke", ""),
                ("to-read", "Circe", "Madeline Miller", ""),
                ("did-not-finish", "Infinite Jest", "David Foster Wallace", ""),
            ],
        )
        saved_cur = con.execute(
            "INSERT INTO candidates(title, author, status, normalized_key) "
            "VALUES(?, ?, 'saved', 'k-saved-piranesi')",
            ("Piranesi", "Susanna Clarke"),
        )
        piranesi_candidate_id = int(saved_cur.lastrowid)
        maybe_cur = con.execute(
            "INSERT INTO candidates(title, author, status, normalized_key) "
            "VALUES(?, ?, 'maybe_later', 'k-maybe-lathe')",
            ("The Lathe of Heaven", "Ursula K. Le Guin"),
        )
        lathe_candidate_id = int(maybe_cur.lastrowid)

    orig_from_reads = ReadIdentityIndex.from_reads.__func__
    recorded_sizes: list[int] = []

    @classmethod
    def spy_from_reads(cls, items, *args, **kwargs):
        materialized = list(items)
        recorded_sizes.append(len(materialized))
        return orig_from_reads(cls, materialized, *args, **kwargs)

    monkeypatch.setattr(ReadIdentityIndex, "from_reads", spy_from_reads)

    # 1. Batch annotation across reads, shelves, candidates, unknown-author fallback, and unmatched.
    matches = [
        {"title": "Dune", "author": "Frank Herbert", "isbn13": "9780441172719"},
        {"title": "Piranesi", "author": "Susanna Clarke"},
        {"title": "The Lathe of Heaven", "author": "Ursula K. Le Guin"},
        {"title": "Circe", "author": "Madeline Miller"},
        {"title": "Unknown Author Read", "author": "Some Catalog Author"},
        {"title": "Unmatched Book", "author": "Unmatched Author"},
    ]
    annotated = scoring.annotate_catalog_matches_with_library_status(matches)
    assert [m["library_status"] for m in annotated] == [
        "read",
        "currently-reading",
        "maybe_later",
        "to-read",
        "read",
        None,
    ]
    # Last rated read (rating=5) wins over earlier rating=4 and later unrated row.
    assert annotated[0]["library_rating"] == 5.0
    assert annotated[1]["candidate_id"] == piranesi_candidate_id
    assert annotated[2]["candidate_id"] == lathe_candidate_id
    assert annotated[4]["library_rating"] == 3.0
    assert annotated[5]["candidate_id"] is None

    # At most one from_reads build per non-empty table (reads, shelves, candidates) and zero single-row rebuilds.
    assert len(recorded_sizes) == 3
    assert all(size > 1 for size in recorded_sizes)

    # 2. Single-book status resolution builds at most one index per non-empty table.
    recorded_sizes.clear()
    all_reads = rows("SELECT * FROM reads")
    status, rating, matched_row, matched_cid = scoring._resolve_single_book_library_status(
        {"title": "Dune", "author": "Frank Herbert", "isbn": "9780441172719"},
        all_reads,
    )
    assert status == "read"
    assert rating == 5.0
    assert matched_row is not None and matched_row["title"] == "Dune: Deluxe Edition"
    assert matched_cid is None
    assert len(recorded_sizes) == 3
    assert all(size > 1 for size in recorded_sizes)

    # 3. With empty shelves and candidates, only 1 ReadIdentityIndex.from_reads call occurs.
    with transaction() as con:
        con.execute("DELETE FROM goodreads_shelf_items")
        con.execute("DELETE FROM candidates")

    recorded_sizes.clear()
    annotated_reads_only = scoring.annotate_catalog_matches_with_library_status(
        [
            {"title": "Dune", "author": "Frank Herbert"},
            {"title": "Hyperion", "author": "Dan Simmons"},
        ]
    )
    assert [m["library_status"] for m in annotated_reads_only] == ["read", "read"]
    assert recorded_sizes == [len(all_reads)]


def test_score_single_book_matches_score_all_with_genres_era_and_to_read_boost(
    tmp_path, monkeypatch
):
    import json
    from types import SimpleNamespace

    from afterword_engine import publication_era_signal, scoring
    from afterword_engine.database import normalize_key

    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    initialize(seed_demo=False)

    candidate_title = "Starlight Voyage"
    candidate_author = "Ursula K. Le Guin"
    candidate_description = (
        "An expansive philosophical science fiction novel following an envoy across "
        "twin worlds shaped by anarchist ideals, scarcity, and quiet diplomacy. "
        "As tensions mount between rival orbital colonies, a physicist travels across "
        "the political divide to reconcile competing theories of time, solidarity, "
        "and human freedom in a vividly realized speculative universe filled with "
        "intricate social institutions, scientific wonder, and unforgettable character studies."
    )
    candidate_genres = [
        "Science Fiction",
        "Space Opera",
        "Political Fiction",
        "Philosophical Fiction",
        "nyt:bestsellers",
    ]
    work_id = "/works/OL991234W"

    with transaction() as con:
        source_id = int(
            con.execute(
                "INSERT INTO sources(name, url, kind, enabled, weight, lifecycle, filters) "
                "VALUES('Test Feed', 'https://example.test/feed', 'rss', 1, 1.0, 'recurring', '{}')"
            ).lastrowid
        )
        con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source) "
            "VALUES(?, ?, ?, ?, 'manual')",
            (
                "The Left Hand of Darkness",
                "Ursula K. Le Guin",
                5,
                "2024-03-01",
            ),
        )
        con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source) "
            "VALUES(?, ?, ?, ?, 'manual')",
            (
                "A Wizard of Earthsea",
                "Ursula K. Le Guin",
                4,
                "2024-02-01",
            ),
        )
        # Unrated read must be ignored for scoring parity with score_all
        con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source) "
            "VALUES(?, ?, ?, ?, 'manual')",
            (
                "Unrated Memoir",
                "Other Author",
                None,
                "2024-04-01",
            ),
        )
        candidate_id = int(
            con.execute(
                "INSERT INTO candidates("
                "title, author, description, genres, release_date, date_kind, "
                "source_id, status, normalized_key"
                ") VALUES(?, ?, ?, ?, ?, 'year', ?, 'new', ?)",
                (
                    candidate_title,
                    candidate_author,
                    candidate_description,
                    json.dumps(candidate_genres),
                    "1974",
                    source_id,
                    normalize_key(candidate_title, candidate_author),
                ),
            ).lastrowid
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted', quality_score=1.0, "
            "provider='openlibrary', provider_id=?, work_id=? WHERE candidate_id=?",
            (work_id, work_id, candidate_id),
        )
        source_payload = {
            "field": "release_date",
            "field_provenance": {
                "provider": "openlibrary",
                "provider_id": work_id,
                "source_field": "first_publish_date",
            },
            "payload": {
                "key": work_id,
                "publication_date": "1974",
                "publication_date_source_field": "first_publish_date",
            },
        }
        con.execute(
            "INSERT INTO metadata_field_provenance("
            "entity_type, entity_id, field, provider, provider_id, source_payload"
            ") VALUES('candidate', ?, 'release_date', 'openlibrary', ?, ?)",
            (candidate_id, work_id, json.dumps(source_payload, sort_keys=True)),
        )
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf, source, title, author) "
            "VALUES('to-read', 'goodreads_csv', ?, ?)",
            (candidate_title, candidate_author),
        )

    era_calls = []

    def fake_fit_era(era_rows, era_vectors, baseline_cb):
        era_calls.append(len(era_rows))
        return SimpleNamespace(
            adjustment=lambda year: 2.5 if year == 1974 else 0.0,
            diagnostics={"enabled": True, "reason": "validated"},
        )

    monkeypatch.setattr(publication_era_signal, "fit_publication_era_signal", fake_fit_era)

    scored_count = asyncio.run(scoring.score_all())
    assert scored_count >= 1
    score_all_row = row(
        "SELECT score, explanation FROM candidates WHERE id=?",
        (candidate_id,),
    )
    score_all_score = float(score_all_row["score"])
    score_all_explanation = json.loads(score_all_row["explanation"])

    # Clear embeddings before calling score_single_book to ensure read-only parity without cache reliance
    with transaction() as con:
        con.execute("DELETE FROM embeddings")

    single = asyncio.run(
        scoring.score_single_book(
            title=candidate_title,
            author=candidate_author,
            description=candidate_description,
            genres=candidate_genres,
            release_date="1974",
            date_kind="year",
            enrich=False,
        )
    )

    assert len(era_calls) == 2  # Once in score_all, once in score_single_book
    assert single["has_reads"] is True
    assert single["score"] is not None
    assert abs(single["score"] - score_all_score) <= 0.1
    assert any("to-read shelf" in reason.lower() for reason in score_all_explanation)
    assert any("to-read shelf" in reason.lower() for reason in single["explanation"])
    assert any("1970s" in reason for reason in single["explanation"])
    assert single["enrichment_status"] == "skipped"
    assert single["enrichment_warning"] is None
    assert row("SELECT COUNT(*) AS count FROM embeddings")["count"] == 0


def test_check_book_writes_zero_rows_to_embeddings_table(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    initialize(seed_demo=False)

    async def fake_enrich(items, **_kwargs):
        return [
            {
                **item,
                "description": "A vivid speculative fiction novel about orbital cities.",
                "genres": ["science fiction"],
            }
            for item in items
        ]

    monkeypatch.setattr("afterword_engine.ingestion.enrich_book_metadata", fake_enrich)

    with TestClient(app, headers=authenticated_headers()) as client:
        with transaction() as con:
            con.execute("DELETE FROM reads")
            con.execute("DELETE FROM embeddings")
            con.execute(
                "INSERT INTO reads(title, author, rating, source) VALUES(?, ?, ?, 'manual')",
                ("Unrated Read Only", "Some Author", None),
            )

        unrated_resp = client.post(
            "/api/check-book",
            json={"title": "Orbital Drift", "author": "Ada Lovelace"},
        )
        assert unrated_resp.status_code == 200, unrated_resp.text
        assert row("SELECT COUNT(*) AS count FROM embeddings")["count"] == 0

        with transaction() as con:
            con.execute(
                "INSERT INTO reads(title, author, rating, source) VALUES(?, ?, ?, 'manual')",
                ("Dune", "Frank Herbert", 5),
            )

        rated_resp = client.post(
            "/api/check-book",
            json={"title": "Dune Messiah", "author": "Frank Herbert"},
        )
        assert rated_resp.status_code == 200, rated_resp.text
        assert rated_resp.json()["has_reads"] is True
        assert isinstance(rated_resp.json()["score"], (int, float))
        assert row("SELECT COUNT(*) AS count FROM embeddings")["count"] == 0


def test_check_book_unrated_only_history_returns_rating_prompt_instead_of_already_read(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    initialize(seed_demo=False)

    async def fake_enrich(items, **_kwargs):
        return [
            {
                **item,
                "description": "A gripping mystery set on a coastal island.",
                "genres": ["mystery"],
            }
            for item in items
        ]

    monkeypatch.setattr("afterword_engine.ingestion.enrich_book_metadata", fake_enrich)

    with TestClient(app, headers=authenticated_headers()) as client:
        with transaction() as con:
            con.execute("DELETE FROM reads")
            con.execute("DELETE FROM candidates")
            con.execute("DELETE FROM embeddings")
            con.execute(
                "INSERT INTO reads(title, author, rating, source) VALUES(?, ?, ?, 'manual')",
                ("Piranesi", "Susanna Clarke", None),
            )
            con.execute(
                "INSERT INTO reads(title, author, rating, source) VALUES(?, ?, ?, 'manual')",
                ("Circe", "Madeline Miller", 0),
            )

        resp = client.post(
            "/api/check-book",
            json={"title": "The Glass Hotel", "author": "Emily St. John Mandel"},
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["score"] is None
        assert data["has_reads"] is False
        assert data["library_status"] is None
        assert "rate" in data["verdict"].lower()
        joined_explanation = " ".join(data["explanation"]).lower()
        assert "rate" in joined_explanation
        assert "already in your reading history" not in joined_explanation
        assert row("SELECT COUNT(*) AS count FROM embeddings")["count"] == 0

        # Checking one of the unrated reads still preserves library_status='read'
        # while prompting for star ratings instead of claiming no other reads exist.
        read_resp = client.post(
            "/api/check-book",
            json={"title": "Piranesi", "author": "Susanna Clarke"},
        )
        assert read_resp.status_code == 200, read_resp.text
        read_data = read_resp.json()
        assert read_data["library_status"] == "read"
        assert read_data["library_rating"] is None
        assert read_data["score"] is None
        assert read_data["has_reads"] is False
        assert "rate" in read_data["verdict"].lower()


def test_check_book_logs_enrichment_errors_and_surfaces_enrichment_status(
    tmp_path, monkeypatch, caplog
):
    import logging

    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    initialize(seed_demo=False)

    async def failing_enrich(_items, **_kwargs):
        raise RuntimeError("secret upstream token=xyz timeout")

    monkeypatch.setattr("afterword_engine.ingestion.enrich_book_metadata", failing_enrich)

    with TestClient(app, headers=authenticated_headers()) as client:
        with transaction() as con:
            con.execute("DELETE FROM reads")
            con.execute(
                "INSERT INTO reads(title, author, rating, source) VALUES(?, ?, ?, 'manual')",
                ("Dune", "Frank Herbert", 5),
            )

        with caplog.at_level(logging.WARNING, logger="afterword_engine.scoring"):
            failed_resp = client.post(
                "/api/check-book",
                json={"title": "Dune Messiah", "author": "Frank Herbert"},
            )
        assert failed_resp.status_code == 200, failed_resp.text
        failed_data = failed_resp.json()
        assert failed_data["has_reads"] is True
        assert isinstance(failed_data["score"], (int, float))
        assert failed_data["enrichment_status"] == "failed"
        assert isinstance(failed_data["enrichment_warning"], str)
        assert failed_data["enrichment_warning"].strip() != ""
        assert "secret upstream token=xyz" not in failed_data["enrichment_warning"]
        assert any(
            getattr(rec, "event", None) == "check_book_enrichment_failed"
            and getattr(rec, "error_type", None) == "RuntimeError"
            for rec in caplog.records
        )

        # Complete metadata skips enrichment
        skipped_resp = client.post(
            "/api/check-book",
            json={
                "title": "Children of Dune",
                "author": "Frank Herbert",
                "description": "The heirs of Paul Atreides face a changing Arrakis.",
                "genres": ["science fiction"],
            },
        )
        assert skipped_resp.status_code == 200, skipped_resp.text
        skipped_data = skipped_resp.json()
        assert skipped_data["enrichment_status"] == "skipped"
        assert skipped_data["enrichment_warning"] is None

        # Successful enrichment reports ok
        async def ok_enrich(items, **_kwargs):
            return [
                {
                    **item,
                    "description": "The God Emperor rules Arrakis for millennia.",
                    "genres": ["science fiction"],
                }
                for item in items
            ]

        monkeypatch.setattr("afterword_engine.ingestion.enrich_book_metadata", ok_enrich)
        ok_resp = client.post(
            "/api/check-book",
            json={"title": "God Emperor of Dune", "author": "Frank Herbert"},
        )
        assert ok_resp.status_code == 200, ok_resp.text
        ok_data = ok_resp.json()
        assert ok_data["enrichment_status"] == "ok"
        assert ok_data["enrichment_warning"] is None

