import asyncio

import httpx
import respx
from fastapi.testclient import TestClient

import pytest
from afterword_engine import covers
from afterword_engine.config import settings
from afterword_engine.database import initialize, row, rows, transaction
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


@pytest.mark.usefixtures("google_books_key")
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


@pytest.mark.usefixtures("google_books_key")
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


@pytest.mark.usefixtures("google_books_key")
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


@pytest.mark.usefixtures("google_books_key")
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


def test_stale_checked_pruning_keeps_all_user_linked_candidates(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    initialize(seed_demo=False)

    async def fake_enrich(items, **_kwargs):
        return items

    monkeypatch.setattr("afterword_engine.ingestion.enrich_book_metadata", fake_enrich)

    with TestClient(app, headers=authenticated_headers()) as client:
        titles = (
            "Untouched Stale Check",
            "Listed Stale Check",
            "Loaned Stale Check",
            "Awarded Stale Check",
            "Copied Stale Check",
            "Related Source Stale Check",
            "Related Target Stale Check",
            "Challenge Stale Check",
        )
        ids: dict[str, int] = {}
        for idx, title in enumerate(titles):
            resp = client.post(
                "/api/check-book",
                json={"title": title, "author": f"Author {idx}"},
            )
            assert resp.status_code == 200, resp.text
            ids[title] = resp.json()["candidate_id"]

        untouched = ids["Untouched Stale Check"]
        listed = ids["Listed Stale Check"]
        loaned = ids["Loaned Stale Check"]
        awarded = ids["Awarded Stale Check"]
        copied = ids["Copied Stale Check"]
        rel_source = ids["Related Source Stale Check"]
        rel_target = ids["Related Target Stale Check"]
        challenged = ids["Challenge Stale Check"]
        keep_ids = (listed, loaned, awarded, copied, rel_source, rel_target, challenged)

        with transaction() as con:
            read_id = con.execute(
                "INSERT INTO reads(title, author, rating, source) "
                "VALUES('Anchor Read', 'Anchor Author', 5, 'manual')"
            ).lastrowid
            list_id = con.execute("INSERT INTO custom_lists(name) VALUES('Checked List')").lastrowid
            con.execute(
                "INSERT INTO custom_list_items(list_id, candidate_id, position) VALUES(?, ?, 1)",
                (list_id, listed),
            )
            con.execute(
                "INSERT INTO book_loans(candidate_id, direction, counterparty, loaned_at) "
                "VALUES(?, 'lent', 'Alex', '2026-01-02')",
                (loaned,),
            )
            con.execute(
                "INSERT INTO book_awards(candidate_id, award_name, honor_level) "
                "VALUES(?, 'Nebula Award', 'finalist')",
                (awarded,),
            )
            con.execute(
                "INSERT INTO book_copies(candidate_id, is_primary, book_format) "
                "VALUES(?, 1, 'ebook')",
                (copied,),
            )
            con.execute(
                "INSERT INTO book_relationships(source_candidate_id, target_read_id, relationship_type) "
                "VALUES(?, ?, 'companion')",
                (rel_source, read_id),
            )
            con.execute(
                "INSERT INTO book_relationships(source_read_id, target_candidate_id, relationship_type) "
                "VALUES(?, ?, 'retelling')",
                (read_id, rel_target),
            )
            challenge_id = con.execute(
                "INSERT INTO reading_challenges(title, year) VALUES('2026 Reading', '2026')"
            ).lastrowid
            con.execute(
                "INSERT INTO reading_challenge_prompts(challenge_id, title, position, candidate_id) "
                "VALUES(?, 'Manual check prompt', 1, ?)",
                (challenge_id, challenged),
            )
            for cid in ids.values():
                con.execute(
                    "UPDATE candidates SET updated_at=datetime('now','-40 days') WHERE id=?",
                    (cid,),
                )

        trigger = client.post(
            "/api/check-book",
            json={"title": "Fresh Trigger Check", "author": "Trigger Author"},
        )
        assert trigger.status_code == 200

        assert row("SELECT id FROM candidates WHERE id=?", (untouched,)) is None
        for cid in keep_ids:
            assert row("SELECT id FROM candidates WHERE id=?", (cid,)) is not None
        assert row("SELECT candidate_id FROM custom_list_items") == {"candidate_id": listed}
        assert row("SELECT candidate_id FROM book_loans") == {"candidate_id": loaned}
        assert row("SELECT candidate_id FROM book_awards") == {"candidate_id": awarded}
        assert row("SELECT candidate_id FROM book_copies") == {"candidate_id": copied}
        assert {
            (item["source_candidate_id"], item["target_candidate_id"])
            for item in rows(
                "SELECT source_candidate_id, target_candidate_id FROM book_relationships"
            )
        } == {(rel_source, None), (None, rel_target)}
        assert row("SELECT candidate_id FROM reading_challenge_prompts") == {
            "candidate_id": challenged
        }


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

    # 1. Batch annotation across reads, shelves, candidates, unknown-author strict vs authorless, and unmatched.
    matches = [
        {"title": "Dune", "author": "Frank Herbert", "isbn13": "9780441172719"},
        {"title": "Piranesi", "author": "Susanna Clarke"},
        {"title": "The Lathe of Heaven", "author": "Ursula K. Le Guin"},
        {"title": "Circe", "author": "Madeline Miller"},
        {"title": "Unknown Author Read", "author": "Some Catalog Author"},
        {"title": "Unknown Author Read", "author": ""},
        {"title": "Unmatched Book", "author": "Unmatched Author"},
    ]
    annotated = scoring.annotate_catalog_matches_with_library_status(matches)
    assert [m["library_status"] for m in annotated] == [
        "read",
        "currently-reading",
        "maybe_later",
        "to-read",
        None,
        "read",
        None,
    ]
    # Last rated read (rating=5) wins over earlier rating=4 and later unrated row.
    assert annotated[0]["library_rating"] == 5.0
    assert annotated[1]["candidate_id"] == piranesi_candidate_id
    assert annotated[2]["candidate_id"] == lathe_candidate_id
    assert annotated[4]["library_rating"] is None
    assert annotated[5]["library_rating"] == 3.0
    assert annotated[6]["candidate_id"] is None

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


def test_checked_candidate_promoted_by_enabled_feed_into_discover(tmp_path, monkeypatch):
    from afterword_engine.ingestion import _persist_scanned_candidate_items
    from afterword_engine.main import _recommendation_rows
    from afterword_engine.quality import _due_candidate_quality_breakdown
    from afterword_engine.scoring import score_all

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
            feed_cur = con.execute(
                "INSERT INTO sources(name, url, kind, enabled, is_default) "
                "VALUES('Sci-Fi RSS', 'https://feeds.example/scifi.rss', 'web', 1, 0)"
            )
            feed_id = int(feed_cur.lastrowid)
            saved_cur = con.execute(
                "INSERT INTO candidates(title, author, description, genres, source_id, status, score, normalized_key) "
                "VALUES(?, ?, ?, ?, ?, 'saved', 91.0, ?)",
                (
                    "A Wizard of Earthsea",
                    "Ursula K. Le Guin",
                    "A young mage learns the balance of magic.",
                    '["fantasy"]',
                    feed_id,
                    "a wizard of earthsea::ursula k le guin",
                ),
            )
            saved_id = int(saved_cur.lastrowid)

        checked_resp = client.post(
            "/api/check-book",
            json={
                "title": "The Lathe of Heaven",
                "author": "Ursula K. Le Guin",
                "description": "A man whose dreams alter reality.",
                "genres": ["science fiction"],
            },
        )
        assert checked_resp.status_code == 200, checked_resp.text
        checked_id = checked_resp.json()["candidate_id"]
        assert checked_resp.json()["candidate_status"] == "checked"
        assert float(row("SELECT score FROM candidates WHERE id=?", (checked_id,))["score"]) > 0

        # Enabled feed later scans both the checked book and an already-saved book
        with transaction() as con:
            source_row = con.execute("SELECT * FROM sources WHERE id=?", (feed_id,)).fetchone()
            _persist_scanned_candidate_items(
                con,
                source_row,
                [
                    {
                        "title": "The Lathe of Heaven",
                        "author": "Ursula K. Le Guin",
                        "description": "A man whose dreams alter reality.",
                        "genres": ["science fiction"],
                        "source_url": "https://feeds.example/lathe-of-heaven",
                    },
                    {
                        "title": "A Wizard of Earthsea",
                        "author": "Ursula K. Le Guin",
                        "description": "A young mage learns the balance of magic.",
                        "genres": ["fantasy"],
                        "source_url": "https://feeds.example/earthsea",
                    },
                ],
            )

        promoted = row(
            "SELECT status, score, explanation, source_id FROM candidates WHERE id=?",
            (checked_id,),
        )
        assert promoted["status"] == "new"
        assert float(promoted["score"]) == 0.0
        assert promoted["explanation"] == "[]"
        assert int(promoted["source_id"]) == feed_id

        # Never overwrite non-checked statuses like 'saved'
        saved_after = row("SELECT status, score FROM candidates WHERE id=?", (saved_id,))
        assert saved_after["status"] == "saved"
        assert float(saved_after["score"]) == 91.0

        # Promoted 'new' candidate is now eligible for quality audit
        assert _due_candidate_quality_breakdown()[0] >= 1

        # After passing quality audit, score_all scores it and surfaces it in Discover
        with transaction() as con:
            con.execute(
                "INSERT INTO candidate_quality(candidate_id, quality_status, quality_score, audit_version, flags_json) "
                "VALUES(?, 'accepted', 0.95, 'test-v1', '[]') "
                "ON CONFLICT(candidate_id) DO UPDATE SET quality_status='accepted', quality_score=0.95",
                (checked_id,),
            )

        asyncio.run(score_all())

        scored = row("SELECT status, score FROM candidates WHERE id=?", (checked_id,))
        assert scored["status"] == "recommended"
        assert float(scored["score"]) > 0

        discover_rows = _recommendation_rows(statuses=("recommended",))
        assert checked_id in {int(item["id"]) for item in discover_rows}


def test_blackholed_checked_candidate_repaired_and_excluded_from_all_and_audits(
    tmp_path, monkeypatch
):
    from afterword_engine.main import _recommendation_rows
    from afterword_engine.quality import (
        _due_candidate_quality_breakdown,
        reconcile_hidden_candidates,
    )

    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    initialize(seed_demo=False)

    with transaction() as con:
        feed_cur = con.execute(
            "INSERT INTO sources(name, url, kind, enabled, is_default) "
            "VALUES('Enabled Feed', 'https://feeds.example/enabled.rss', 'web', 1, 0)"
        )
        feed_id = int(feed_cur.lastrowid)
        manual_cur = con.execute(
            "INSERT INTO sources(name, url, kind, enabled, is_default) "
            "VALUES('Manual check', 'manual-check://', 'manual_check', 0, 0)"
        )
        manual_id = int(manual_cur.lastrowid)

        # Simulate a pre-existing blackholed checked row with an enabled primary source
        blackholed_cur = con.execute(
            "INSERT INTO candidates(title, author, source_id, status, score, explanation, normalized_key) "
            "VALUES('Blackholed Book', 'Author A', ?, 'checked', 72.5, '[\"old\"]', 'k-blackholed')",
            (feed_id,),
        )
        blackholed_id = int(blackholed_cur.lastrowid)
        con.execute(
            "INSERT INTO candidate_quality(candidate_id, quality_status, quality_score, audit_version, flags_json) "
            "VALUES(?, 'accepted', 0.9, 'test-v1', '[]') "
            "ON CONFLICT(candidate_id) DO UPDATE SET quality_status='accepted', quality_score=0.9, audit_version='test-v1', flags_json='[]'",
            (blackholed_id,),
        )

        # Simulate an unpromoted checked row linked to an enabled source without quality row
        unaudited_cur = con.execute(
            "INSERT INTO candidates(title, author, source_id, status, score, normalized_key) "
            "VALUES('Unaudited Checked', 'Author B', ?, 'checked', 65.0, 'k-unaudited')",
            (feed_id,),
        )
        unaudited_id = int(unaudited_cur.lastrowid)

        # Dormant manual_check-only row (must remain 'checked')
        dormant_cur = con.execute(
            "INSERT INTO candidates(title, author, source_id, status, score, normalized_key) "
            "VALUES('Dormant Manual', 'Author C', ?, 'checked', 60.0, 'k-dormant')",
            (manual_id,),
        )
        dormant_id = int(dormant_cur.lastrowid)

    # Unfiltered status='all' (statuses=None) must NEVER return status='checked' rows
    all_rows_before = _recommendation_rows(statuses=None)
    all_ids_before = {int(item["id"]) for item in all_rows_before}
    assert blackholed_id not in all_ids_before
    assert unaudited_id not in all_ids_before
    assert dormant_id not in all_ids_before

    # Quality audit selector must skip c.status='checked' even if source is enabled
    assert _due_candidate_quality_breakdown()[0] == 0

    # Startup initialize() repairs already-blackholed rows linked to enabled sources
    initialize(seed_demo=False)
    for repaired_id in (blackholed_id, unaudited_id):
        repaired = row("SELECT status, score, explanation FROM candidates WHERE id=?", (repaired_id,))
        assert repaired["status"] == "new"
        assert float(repaired["score"]) == 0.0
        assert repaired["explanation"] == "[]"
    assert row("SELECT status FROM candidates WHERE id=?", (dormant_id,))["status"] == "checked"

    # Reconciliation also promotes a checked row linked to an enabled source via candidate_sources
    with transaction() as con:
        cs_cur = con.execute(
            "INSERT INTO candidates(title, author, source_id, status, score, normalized_key) "
            "VALUES('CS Linked Checked', 'Author D', ?, 'checked', 55.0, 'k-cs-checked')",
            (manual_id,),
        )
        cs_checked_id = int(cs_cur.lastrowid)
        con.execute(
            "INSERT INTO candidate_sources(candidate_id, source_id, source_url) VALUES(?, ?, ?)",
            (cs_checked_id, feed_id, "https://feeds.example/cs-checked"),
        )
        reconcile_hidden_candidates(con)

    cs_after = row("SELECT status, score, source_id FROM candidates WHERE id=?", (cs_checked_id,))
    assert cs_after["status"] == "new"
    assert float(cs_after["score"]) == 0.0
    assert int(cs_after["source_id"]) == feed_id


def test_check_book_reuses_discover_candidate_for_alternate_edition_and_preserves_attribution(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    initialize(seed_demo=False)

    async def fake_enrich(items, **_kwargs):
        return items

    monkeypatch.setattr("afterword_engine.ingestion.enrich_book_metadata", fake_enrich)

    with TestClient(app, headers=authenticated_headers()) as client:
        with transaction() as con:
            con.execute(
                "INSERT INTO reads(title, author, rating, source) VALUES(?, ?, ?, 'manual')",
                ("The Name of the Rose", "Umberto Eco", 5),
            )
            feed_cur = con.execute(
                "INSERT INTO sources(name, url, kind, enabled, is_default) "
                "VALUES('Literary Feed', 'https://feeds.example/lit.rss', 'web', 1, 0)"
            )
            feed_id = int(feed_cur.lastrowid)
            cand_cur = con.execute(
                "INSERT INTO candidates(title, author, description, genres, source_id, isbn13, status, score, explanation, normalized_key) "
                "VALUES(?, ?, ?, ?, ?, ?, 'recommended', 88.5, '[\"Strong match\"]', ?)",
                (
                    "The Shadow of the Wind",
                    "Carlos Ruiz Zafon",
                    "A boy discovers a forgotten book in Barcelona.",
                    '["mystery", "historical fiction"]',
                    feed_id,
                    "9780143034902",
                    "the shadow of the wind::carlos ruiz zafon",
                ),
            )
            discover_id = int(cand_cur.lastrowid)
            con.execute(
                "INSERT INTO candidate_quality(candidate_id, quality_status, quality_score, audit_version, openlibrary_work_id, flags_json) "
                "VALUES(?, 'accepted', 0.95, 'test-v1', '/works/OL12345W', '[]') "
                "ON CONFLICT(candidate_id) DO UPDATE SET quality_status='accepted', quality_score=0.95, audit_version='test-v1', openlibrary_work_id='/works/OL12345W', flags_json='[]'",
                (discover_id,),
            )
            con.execute(
                "INSERT INTO recommendation_runs(id, policy, policy_version, session_id, candidate_count, metadata) "
                "VALUES('run-discover-001', 'hybrid', 'v1', 'sess-1', 1, '{\"status\":\"recommended\"}')"
            )
            con.execute(
                "INSERT INTO recommendation_impressions(run_id, candidate_id, rank, score, propensity, visible_at) "
                "VALUES('run-discover-001', ?, 1, 88.5, 1.0, CURRENT_TIMESTAMP)",
                (discover_id,),
            )

        before_count = row("SELECT COUNT(*) AS count FROM candidates")["count"]

        # Check an alternate edition (subtitled title + different ISBN, same work identity)
        resp = client.post(
            "/api/check-book",
            json={
                "title": "The Shadow of the Wind: A Novel",
                "author": "Carlos Ruiz Zafon",
                "isbn13": "9780143126393",
                "openlibrary_work_id": "/works/OL12345W",
                "description": "A boy discovers a forgotten book in Barcelona.",
                "genres": ["mystery"],
            },
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["candidate_id"] == discover_id
        assert data["matched_candidate_id"] == discover_id
        assert data["candidate_status"] == "recommended"
        assert data["library_status"] is None
        assert row("SELECT COUNT(*) AS count FROM candidates")["count"] == before_count

        # Original positive Discover score must not be overwritten
        stored = row("SELECT status, score FROM candidates WHERE id=?", (discover_id,))
        assert stored["status"] == "recommended"
        assert float(stored["score"]) == 88.5

        # Shortlisting from the Check a book panel (without explicit run_id) logs save on discover_id
        # and preserves attribution to the original Discover run_id without hiding the row.
        save_resp = client.post(
            f"/api/recommendations/{discover_id}/feedback",
            json={"action": "save"},
        )
        assert save_resp.status_code == 200, save_resp.text
        assert save_resp.json()["status"] == "saved"
        assert row("SELECT status FROM candidates WHERE id=?", (discover_id,))["status"] == "saved"
        assert row("SELECT COUNT(*) AS count FROM candidates WHERE status='hidden'")["count"] == 0

        outcome = row(
            "SELECT i.candidate_id, i.run_id, e.event_type "
            "FROM recommendation_outcomes o "
            "JOIN recommendation_impressions i ON i.id = o.impression_id "
            "JOIN recommendation_events e ON e.id = o.event_id "
            "WHERE e.candidate_id = ? "
            "ORDER BY o.id DESC LIMIT 1",
            (discover_id,),
        )
        assert outcome is not None
        assert int(outcome["candidate_id"]) == discover_id
        assert outcome["run_id"] == "run-discover-001"
        assert outcome["event_type"] == "save"


def test_shortlisted_manual_check_only_book_restores_to_checked(tmp_path, monkeypatch):
    from afterword_engine.main import _recommendation_rows

    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    initialize(seed_demo=False)

    async def fake_enrich(items, **_kwargs):
        return items

    monkeypatch.setattr("afterword_engine.ingestion.enrich_book_metadata", fake_enrich)

    with TestClient(app, headers=authenticated_headers()) as client:
        checked = client.post(
            "/api/check-book",
            json={
                "title": "Manual Only Book",
                "author": "Solo Author",
                "description": "A book checked manually without any feed.",
                "genres": ["fiction"],
            },
        )
        assert checked.status_code == 200, checked.text
        cid = checked.json()["candidate_id"]
        assert row("SELECT status FROM candidates WHERE id=?", (cid,))["status"] == "checked"

        # Shortlist the manual_check-only book
        save_resp = client.post(
            f"/api/recommendations/{cid}/feedback",
            json={"action": "save"},
        )
        assert save_resp.status_code == 200, save_resp.text
        assert save_resp.json()["status"] == "saved"

        # Remove from Shortlist (restore) -> returns to 'checked', NOT 'new'
        restore_resp = client.post(
            f"/api/recommendations/{cid}/feedback",
            json={"action": "restore"},
        )
        assert restore_resp.status_code == 200, restore_resp.text
        assert restore_resp.json()["status"] == "checked"
        assert row("SELECT status FROM candidates WHERE id=?", (cid,))["status"] == "checked"

        # Must stay out of Discover and unfiltered status='all'
        assert cid not in {int(item["id"]) for item in _recommendation_rows(statuses=None)}
        all_resp = client.get("/api/recommendations", params={"status": "all"})
        assert all_resp.status_code == 200
        all_payload = all_resp.json()
        all_items = all_payload if isinstance(all_payload, list) else all_payload.get("items", [])
        assert cid not in {int(item["id"]) for item in all_items}

        # Bulk restore also returns manual_check-only shortlisted item to 'checked'
        resave_resp = client.post(
            f"/api/recommendations/{cid}/feedback",
            json={"action": "save"},
        )
        assert resave_resp.status_code == 200, resave_resp.text
        bulk_restore = client.post(
            "/api/recommendations/bulk-feedback",
            json={"ids": [cid], "action": "restore"},
        )
        assert bulk_restore.status_code == 200, bulk_restore.text
        assert row("SELECT status FROM candidates WHERE id=?", (cid,))["status"] == "checked"


def test_checked_status_in_shared_inactive_and_non_discovery_constants():
    from afterword_engine import evaluation, learning, run_metadata

    assert "checked" in learning.INACTIVE_CANDIDATE_STATUSES
    assert "checked" in evaluation.INACTIVE_CANDIDATE_STATUSES
    assert "checked" in run_metadata.NON_DISCOVERY_ITEM_STATUSES


def test_check_reuses_only_compatible_audited_metadata():
    from afterword_engine.scoring import _apply_checked_book_metadata

    record = {
        "title": "Return to the Valley", "author": "Riley Lake", "isbn13": "9780140328721",
        "isbn10": "", "quality_status": "accepted", "catalog_confidence": 0.95,
        "quality_openlibrary_work_id": "/works/OL123W", "description": "Stored synopsis",
        "genres": '["Fantasy"]',
    }
    query = {"title": record["title"], "author": record["author"]}
    for mismatch in (
        {"title": "Volume Two"}, {"author": "Another Writer"}, {"isbn": "9780306406157"},
        {"openlibrary_work_id": "/works/OL456W"},
    ):
        different = {**query, **mismatch}
        _apply_checked_book_metadata(different, record)
        assert different == {**query, **mismatch}

    for status in ("pending", "quarantine", "rejected"):
        unverified = query.copy()
        _apply_checked_book_metadata(unverified, {**record, "quality_status": status})
        assert unverified == query

    supplied = {**query, "isbn10": "0140328726", "description": "Submitted text", "genres": ["Adventure"]}
    result = supplied.copy()
    _apply_checked_book_metadata(result, record)
    assert result == {**supplied, "catalog_confidence": 0.95}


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

    # A title-only check can fall back to the same accepted catalog text.
    local = asyncio.run(scoring.score_single_book(
        title=candidate_title, author=candidate_author, enrich=False,
    ))
    assert local["description"] == candidate_description
    assert local["genres"] == candidate_genres
    assert local["score"] == pytest.approx(score_all_score, abs=0.1)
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


def test_shortlisted_and_imported_override_did_not_finish_and_fallback_on_removal(
    tmp_path, monkeypatch
):
    from afterword_engine import scoring

    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    initialize(seed_demo=False)

    with transaction() as con:
        con.executemany(
            "INSERT INTO goodreads_shelf_items(shelf, source, title, author, isbn) "
            "VALUES(?, ?, ?, ?, '')",
            [
                ("did-not-finish", "storygraph_csv", "Infinite Jest", "David Foster Wallace"),
                ("did-not-finish", "storygraph_csv", "A Little Life", "Hanya Yanagihara"),
                ("currently-reading", "goodreads_csv", "Piranesi", "Susanna Clarke"),
            ],
        )
        saved_dnf_cid = int(
            con.execute(
                "INSERT INTO candidates(title, author, status, normalized_key) "
                "VALUES(?, ?, 'saved', 'k-saved-infinite-jest')",
                ("Infinite Jest", "David Foster Wallace"),
            ).lastrowid
            or 0
        )
        imported_dnf_cid = int(
            con.execute(
                "INSERT INTO candidates(title, author, status, normalized_key) "
                "VALUES(?, ?, 'imported', 'k-imported-little-life')",
                ("A Little Life", "Hanya Yanagihara"),
            ).lastrowid
            or 0
        )
        cr_saved_cid = int(
            con.execute(
                "INSERT INTO candidates(title, author, status, normalized_key) "
                "VALUES(?, ?, 'saved', 'k-saved-piranesi')",
                ("Piranesi", "Susanna Clarke"),
            ).lastrowid
            or 0
        )

    annotated = scoring.annotate_catalog_matches_with_library_status(
        [
            {"title": "Infinite Jest", "author": "David Foster Wallace"},
            {"title": "A Little Life", "author": "Hanya Yanagihara"},
            {"title": "Piranesi", "author": "Susanna Clarke"},
        ]
    )
    assert [m["library_status"] for m in annotated] == [
        "saved",
        "imported",
        "currently-reading",
    ]
    assert [m["candidate_id"] for m in annotated] == [
        saved_dnf_cid,
        imported_dnf_cid,
        cr_saved_cid,
    ]

    with TestClient(app, headers=authenticated_headers()) as client:
        check_resp = client.post(
            "/api/check-book",
            json={
                "title": "Infinite Jest",
                "author": "David Foster Wallace",
                "description": "A sprawling novel set in a near-future North America.",
                "genres": ["literary fiction"],
            },
        )
        assert check_resp.status_code == 200, check_resp.text
        check_data = check_resp.json()
        assert check_data["library_status"] == "saved"
        assert check_data["candidate_id"] == saved_dnf_cid

        # Removing from shortlist drops 'saved', falling back to imported 'did-not-finish'.
        remove_resp = client.post(
            f"/api/recommendations/{saved_dnf_cid}/feedback",
            json={"action": "restore"},
        )
        assert remove_resp.status_code == 200, remove_resp.text
        assert remove_resp.json()["status"] in {"recommended", "new"}

    fallback = scoring.annotate_catalog_matches_with_library_status(
        [{"title": "Infinite Jest", "author": "David Foster Wallace"}]
    )
    assert fallback[0]["library_status"] == "did-not-finish"
    assert fallback[0]["candidate_id"] == saved_dnf_cid


def test_check_book_library_status_projects_verified_work_ids_and_ignores_stale_hashes(
    tmp_path, monkeypatch
):
    from afterword_engine import scoring
    from afterword_engine.identity import read_metadata_identity_hash

    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    initialize(seed_demo=False)

    with transaction() as con:
        fresh_read_id = int(
            con.execute(
                "INSERT INTO reads(title, author, rating, source) VALUES(?, ?, ?, 'manual')",
                ("Harry Potter and the Philosopher's Stone", "J. K. Rowling", 5),
            ).lastrowid
            or 0
        )
        fresh_read = dict(
            con.execute("SELECT * FROM reads WHERE id=?", (fresh_read_id,)).fetchone()
        )
        con.execute(
            "INSERT INTO read_metadata(read_id, verified_work_id, identity_provider, "
            "identity_provider_id, identity_hash) VALUES (?, ?, 'openlibrary', ?, ?)",
            (
                fresh_read_id,
                "/works/OL82563W",
                "/works/OL82563W",
                read_metadata_identity_hash(fresh_read),
            ),
        )

        stale_read_id = int(
            con.execute(
                "INSERT INTO reads(title, author, rating, source) VALUES(?, ?, ?, 'manual')",
                ("Northern Lights", "Philip Pullman", 4),
            ).lastrowid
            or 0
        )
        stale_read = dict(
            con.execute("SELECT * FROM reads WHERE id=?", (stale_read_id,)).fetchone()
        )
        con.execute(
            "INSERT INTO read_metadata(read_id, verified_work_id, identity_provider, "
            "identity_provider_id, identity_hash) VALUES (?, ?, 'openlibrary', ?, ?)",
            (
                stale_read_id,
                "/works/OL1516593W",
                "/works/OL1516593W",
                read_metadata_identity_hash({**stale_read, "title": "Edited Prior Title"}),
            ),
        )

    annotated = scoring.annotate_catalog_matches_with_library_status(
        [
            {
                "title": "Harry Potter and the Sorcerer's Stone",
                "author": "J. K. Rowling",
                "openlibrary_work_id": "/works/OL82563W",
            },
            {
                "title": "The Golden Compass",
                "author": "Philip Pullman",
                "openlibrary_work_id": "/works/OL1516593W",
            },
        ]
    )
    assert annotated[0]["library_status"] == "read"
    assert annotated[0]["library_rating"] == 5.0
    assert annotated[1]["library_status"] is None
    assert annotated[1]["library_rating"] is None

    fresh_scored = asyncio.run(
        scoring.score_single_book(
            title="Harry Potter and the Sorcerer's Stone",
            author="J. K. Rowling",
            description="A young wizard discovers his magical heritage.",
            genres=["fantasy"],
            openlibrary_work_id="/works/OL82563W",
            enrich=False,
        )
    )
    assert fresh_scored["library_status"] == "read"
    assert fresh_scored["library_rating"] == 5.0
    assert fresh_scored["has_reads"] is True
    assert fresh_scored["score"] is not None
    assert fresh_scored["verdict"] in {"Strong fit", "Good fit", "Mixed fit", "Weak fit"}
    assert all(
        "philosopher's stone" not in line.casefold()
        for line in fresh_scored["explanation"]
    )

    stale_scored = asyncio.run(
        scoring.score_single_book(
            title="The Golden Compass",
            author="Philip Pullman",
            description="A girl journeys north to rescue kidnapped children.",
            genres=["fantasy"],
            openlibrary_work_id="/works/OL1516593W",
            enrich=False,
        )
    )
    assert stale_scored["library_status"] is None
    assert stale_scored["library_rating"] is None
    assert stale_scored["has_reads"] is True
    assert stale_scored["score"] is not None


def test_check_book_bare_verified_work_id_excludes_alternate_edition(
    tmp_path, monkeypatch
):
    from afterword_engine import scoring
    from afterword_engine.identity import read_metadata_identity_hash

    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    initialize(seed_demo=False)

    with transaction() as con:
        hp_read_id = int(
            con.execute(
                "INSERT INTO reads(title, author, rating, source) "
                "VALUES(?, ?, ?, 'manual')",
                (
                    "Harry Potter and the Philosopher's Stone",
                    "J. K. Rowling",
                    5,
                ),
            ).lastrowid
            or 0
        )
        hp_read = dict(
            con.execute("SELECT * FROM reads WHERE id=?", (hp_read_id,)).fetchone()
        )
        con.execute(
            "INSERT INTO read_metadata(read_id, verified_work_id, identity_provider, "
            "identity_provider_id, identity_hash) VALUES (?, ?, 'openlibrary', ?, ?)",
            (
                hp_read_id,
                "OL82563W",
                "OL82563W",
                read_metadata_identity_hash(hp_read),
            ),
        )

    one_read_scored = asyncio.run(
        scoring.score_single_book(
            title="Harry Potter and the Sorcerer's Stone",
            author="J. K. Rowling",
            description="A young wizard discovers his magical heritage.",
            genres=["fantasy"],
            openlibrary_work_id="/works/OL82563W",
            enrich=False,
        )
    )
    assert one_read_scored["library_status"] == "read"
    assert one_read_scored["library_rating"] == 5.0
    assert one_read_scored["score"] is None
    assert one_read_scored["has_reads"] is False
    assert one_read_scored["verdict"] == "Add another read to compare"
    assert any(
        "already in your reading history" in line.casefold()
        for line in one_read_scored["explanation"]
    )

    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title, author, rating, source) "
            "VALUES(?, ?, ?, 'manual')",
            (
                "The Silent Patient",
                "Alex Michaelides",
                2,
            ),
        )

    two_read_scored = asyncio.run(
        scoring.score_single_book(
            title="Harry Potter and the Sorcerer's Stone",
            author="J. K. Rowling",
            description="A young wizard discovers his magical heritage.",
            genres=["fantasy"],
            openlibrary_work_id="/works/OL82563W",
            enrich=False,
        )
    )
    assert two_read_scored["library_status"] == "read"
    assert two_read_scored["library_rating"] == 5.0
    assert two_read_scored["has_reads"] is True
    assert two_read_scored["score"] is not None
    assert two_read_scored["verdict"] in {
        "Strong fit",
        "Good fit",
        "Mixed fit",
        "Weak fit",
    }
    assert all(
        "philosopher's stone" not in line.casefold()
        for line in two_read_scored["explanation"]
    )

    with transaction() as con:
        con.execute("DELETE FROM read_metadata WHERE read_id=?", (hp_read_id,))
        con.execute("DELETE FROM reads WHERE id=?", (hp_read_id,))

    leave_one_out_baseline = asyncio.run(
        scoring.score_single_book(
            title="Harry Potter and the Sorcerer's Stone",
            author="J. K. Rowling",
            description="A young wizard discovers his magical heritage.",
            genres=["fantasy"],
            openlibrary_work_id="/works/OL82563W",
            enrich=False,
        )
    )
    assert two_read_scored["score"] == leave_one_out_baseline["score"]
    assert two_read_scored["verdict"] == leave_one_out_baseline["verdict"]
    assert two_read_scored["explanation"] == leave_one_out_baseline["explanation"]


def test_check_book_ignores_non_openlibrary_provider_metadata_consistently(
    tmp_path, monkeypatch
):
    from afterword_engine import scoring
    from afterword_engine.identity import read_metadata_identity_hash

    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    initialize(seed_demo=False)

    with transaction() as con:
        read_id = int(
            con.execute(
                "INSERT INTO reads(title, author, rating, source) "
                "VALUES(?, ?, ?, 'manual')",
                (
                    "Harry Potter and the Philosopher's Stone",
                    "J. K. Rowling",
                    5,
                ),
            ).lastrowid
            or 0
        )
        read_row = dict(
            con.execute("SELECT * FROM reads WHERE id=?", (read_id,)).fetchone()
        )
        con.execute(
            "INSERT INTO read_metadata(read_id, verified_work_id, identity_provider, "
            "identity_provider_id, identity_hash) VALUES (?, ?, 'google_books', ?, ?)",
            (
                read_id,
                "/works/OL82563W",
                "gb-vol-123",
                read_metadata_identity_hash(read_row),
            ),
        )

    scored = asyncio.run(
        scoring.score_single_book(
            title="Harry Potter and the Sorcerer's Stone",
            author="J. K. Rowling",
            description="A young wizard discovers his magical heritage.",
            genres=["fantasy"],
            openlibrary_work_id="/works/OL82563W",
            enrich=False,
        )
    )
    assert scored["library_status"] is None
    assert scored["library_rating"] is None
    assert scored["has_reads"] is True
    assert scored["score"] is not None
    assert scored["verdict"] != "Add another read to compare"
    assert scored["verdict"] in {"Strong fit", "Good fit", "Mixed fit", "Weak fit"}


