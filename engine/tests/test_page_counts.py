from __future__ import annotations

import asyncio
import json

import httpx
import respx
from fastapi.testclient import TestClient

import pytest
from afterword_engine import covers, database as db_module, ingestion, profiles
from afterword_engine.config import settings
from afterword_engine.database import (
    MIGRATIONS,
    PAGE_COUNT_MIGRATION_VERSION,
    connect,
    initialize,
    transaction,
)
from afterword_engine.main import app
from auth_helpers import authenticated_headers


def test_parse_page_count_accepts_positive_integers_and_rejects_invalid_values():
    assert covers.parse_page_count(1) == 1
    assert covers.parse_page_count(284) == 284
    assert covers.parse_page_count("284") == 284
    assert covers.parse_page_count(" 312 ") == 312
    assert covers.parse_page_count(300.0) == 300
    assert covers.parse_page_count("450.0") == 450
    assert covers.parse_page_count("00284") == 284
    assert covers.parse_page_count(covers.MAX_PAGE_COUNT) == covers.MAX_PAGE_COUNT
    assert covers.parse_page_count(str(covers.MAX_PAGE_COUNT)) == covers.MAX_PAGE_COUNT
    assert covers.parse_page_count(f"{covers.MAX_PAGE_COUNT}.0") == covers.MAX_PAGE_COUNT

    for invalid in (
        None,
        True,
        False,
        0,
        -1,
        -250,
        0.0,
        284.5,
        float("nan"),
        float("inf"),
        float("-inf"),
        covers.MAX_PAGE_COUNT + 1,
        10**30,
        float(1 << 63),
        1e30,
        "",
        " ",
        "0",
        "0.0",
        "-5",
        "abc",
        "284 pages",
        str(covers.MAX_PAGE_COUNT + 1),
        f"{covers.MAX_PAGE_COUNT + 1}.0",
        "9" * 5000,
        "²",
        "2³",
        "¹²³",
        "²³.0",
        "٢٥٠",
        "٢٥٠.0",
        "３００",
    ):
        assert covers.parse_page_count(invalid) is None


def test_page_count_migration_upgrades_from_v50_and_preserves_existing_rows(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "upgrade_v50.db"))
    full_migrations = list(MIGRATIONS)
    monkeypatch.setattr(
        db_module,
        "MIGRATIONS",
        [entry for entry in full_migrations if entry[0] < PAGE_COUNT_MIGRATION_VERSION],
    )
    initialize(seed_demo=False)

    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title, author, rating, source) VALUES(?, ?, ?, ?)",
            ("Legacy Read", "Legacy Author", 5.0, "manual"),
        )
        con.execute(
            "INSERT INTO candidates(title, author, normalized_key) VALUES(?, ?, ?)",
            ("Legacy Candidate", "Legacy Author", "legacy candidate::legacy author"),
        )

    monkeypatch.setattr(db_module, "MIGRATIONS", full_migrations)
    initialize(seed_demo=False)

    with connect() as con:
        candidate_cols = {col[1] for col in con.execute("PRAGMA table_info(candidates)").fetchall()}
        read_cols = {col[1] for col in con.execute("PRAGMA table_info(reads)").fetchall()}
        assert "page_count" in candidate_cols
        assert "page_count" in read_cols

        read_row = con.execute("SELECT page_count FROM reads WHERE title='Legacy Read'").fetchone()
        cand_row = con.execute("SELECT page_count FROM candidates WHERE title='Legacy Candidate'").fetchone()
        assert read_row["page_count"] is None
        assert cand_row["page_count"] is None


@respx.mock
def test_open_library_enrichment_requests_and_parses_page_count():
    seen_fields: list[str] = []

    def ol_handler(request: httpx.Request) -> httpx.Response:
        seen_fields.append(request.url.params.get("fields", ""))
        return httpx.Response(
            200,
            json={
                "docs": [
                    {
                        "key": "/works/OL12345W",
                        "title": "The Orbital Archive",
                        "author_name": ["Elena Vance"],
                        "cover_i": 123456,
                        "first_publish_year": 2023,
                        "description": "A short science fiction novella about a relay satellite.",
                        "subject": ["Science Fiction", "Novella"],
                        "language": ["eng"],
                        "number_of_pages_median": 196,
                    }
                ]
            },
        )

    respx.get(covers.OPEN_LIBRARY_SEARCH).mock(side_effect=ol_handler)
    respx.get(covers.GOOGLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"items": []}))

    metadata = asyncio.run(
        covers.resolve_book_metadata("The Orbital Archive", "Elena Vance")
    )
    assert seen_fields
    assert "number_of_pages_median" in seen_fields[0].split(",")
    assert metadata["page_count"] == 196


@pytest.mark.usefixtures("google_books_key")
@respx.mock
def test_google_books_enrichment_parses_positive_page_count_and_ignores_non_positive():
    respx.get(covers.OPEN_LIBRARY_SEARCH).mock(return_value=httpx.Response(200, json={"docs": []}))
    respx.get(covers.GOOGLE_BOOKS_SEARCH).mock(
        return_value=httpx.Response(
            200,
            json={
                "items": [
                    {
                        "id": "gb-1",
                        "volumeInfo": {
                            "title": "Salt & Ash",
                            "authors": ["Julian Mercer"],
                            "publishedDate": "2021-05-01",
                            "description": "A literary mystery set on a coastal island.",
                            "categories": ["Mystery", "Literary"],
                            "language": "en",
                            "pageCount": 242,
                        },
                    }
                ]
            },
        )
    )

    metadata = asyncio.run(covers.resolve_book_metadata("Salt & Ash", "Julian Mercer"))
    assert metadata["page_count"] == 242

    respx.get(covers.GOOGLE_BOOKS_SEARCH).mock(
        return_value=httpx.Response(
            200,
            json={
                "items": [
                    {
                        "id": "gb-2",
                        "volumeInfo": {
                            "title": "Zero Pages Book",
                            "authors": ["Julian Mercer"],
                            "publishedDate": "2021-05-01",
                            "description": "Missing valid page count.",
                            "categories": ["Mystery"],
                            "language": "en",
                            "pageCount": 0,
                        },
                    }
                ]
            },
        )
    )
    zero_metadata = asyncio.run(covers.resolve_book_metadata("Zero Pages Book", "Julian Mercer"))
    assert zero_metadata["page_count"] is None


def test_csv_imports_preserve_valid_page_counts_and_ignore_invalid_values():
    initialize(seed_demo=False)

    goodreads_csv = (
        "Book Id,Title,Author,My Rating,Number of Pages,Exclusive Shelf,Date Read\n"
        "1,The Orbital Archive,Elena Vance,5,196,read,2024/01/15\n"
        "2,Blank Pages Book,Elena Vance,4,,read,2024/01/20\n"
        "3,Invalid Pages Book,Elena Vance,4,-12,read,2024/01/22\n"
        "4,Text Pages Book,Elena Vance,4,unknown,read,2024/01/25\n"
    ).encode("utf-8")
    gr_result = ingestion.import_csv(goodreads_csv)
    assert gr_result["imported"] == 4

    fable_csv = (
        "title,author,rating,num_pages,date_finished,status\n"
        "Salt & Ash,Julian Mercer,5,242,2024-02-10,finished\n"
    ).encode("utf-8")
    fable_result = ingestion.import_csv(fable_csv)
    assert fable_result["imported"] == 1

    generic_csv = (
        "Title,Author,Rating,pages\n"
        "Signal Beneath,Kenji Takahashi,5,278\n"
    ).encode("utf-8")
    generic_result = ingestion.import_csv(generic_csv)
    assert generic_result["imported"] == 1

    page_count_col_csv = (
        "Title,Author,Rating,page_count\n"
        "The Cartographer's Alibi,Clara Lindqvist,5,294\n"
    ).encode("utf-8")
    pc_result = ingestion.import_csv(page_count_col_csv)
    assert pc_result["imported"] == 1

    with connect() as con:
        rows = {
            row["title"]: row["page_count"]
            for row in con.execute("SELECT title, page_count FROM reads").fetchall()
        }
    assert rows["The Orbital Archive"] == 196
    assert rows["Blank Pages Book"] is None
    assert rows["Invalid Pages Book"] is None
    assert rows["Text Pages Book"] is None
    assert rows["Salt & Ash"] == 242
    assert rows["Signal Beneath"] == 278
    assert rows["The Cartographer's Alibi"] == 294


def test_csv_import_ignores_oversized_and_unicode_digit_page_counts():
    initialize(seed_demo=False)

    malformed_csv = (
        "Title,Author,Rating,Number of Pages\n"
        f"Max Valid Book,Elena Vance,5,{covers.MAX_PAGE_COUNT}\n"
        f"Overflow Book,Elena Vance,4,{covers.MAX_PAGE_COUNT + 1}\n"
        "Huge Overflow Book,Elena Vance,4,999999999999999999999999999999\n"
        "Superscript Book,Elena Vance,4,²\n"
        "Mixed Superscript Book,Elena Vance,4,2³\n"
        "Arabic Digits Book,Elena Vance,4,٢٥٠\n"
        "Arabic Float Book,Elena Vance,4,٢٥٠.0\n"
    ).encode("utf-8")

    result = ingestion.import_csv(malformed_csv)
    assert result["imported"] == 7

    with connect() as con:
        rows = {
            row["title"]: row["page_count"]
            for row in con.execute("SELECT title, page_count FROM reads").fetchall()
        }
    assert rows["Max Valid Book"] == covers.MAX_PAGE_COUNT
    assert rows["Overflow Book"] is None
    assert rows["Huge Overflow Book"] is None
    assert rows["Superscript Book"] is None
    assert rows["Mixed Superscript Book"] is None
    assert rows["Arabic Digits Book"] is None
    assert rows["Arabic Float Book"] is None


@respx.mock
def test_catalog_enrichment_ignores_oversized_and_unicode_digit_page_counts():
    respx.get(covers.OPEN_LIBRARY_SEARCH).mock(
        return_value=httpx.Response(
            200,
            json={
                "docs": [
                    {
                        "key": "/works/OL99999W",
                        "title": "Overflow Catalog Book",
                        "author_name": ["Elena Vance"],
                        "number_of_pages_median": covers.MAX_PAGE_COUNT + 1,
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
                        "id": "gb-overflow",
                        "volumeInfo": {
                            "title": "Overflow Catalog Book",
                            "authors": ["Elena Vance"],
                            "pageCount": "2³",
                        },
                    }
                ]
            },
        )
    )

    metadata = asyncio.run(
        covers.resolve_book_metadata("Overflow Catalog Book", "Elena Vance")
    )
    assert metadata["page_count"] is None


def test_recommendations_api_length_filter_boundaries_composition_and_400():
    initialize(seed_demo=False)
    profiles.initialize_auth()
    headers = authenticated_headers()

    with transaction() as con:
        source_a = int(
            con.execute(
                "INSERT INTO sources(name, url, kind, enabled) VALUES(?, ?, 'web', 1)",
                ("Source Alpha", "https://example.com/alpha"),
            ).lastrowid
        )
        source_b = int(
            con.execute(
                "INSERT INTO sources(name, url, kind, enabled) VALUES(?, ?, 'web', 1)",
                ("Source Beta", "https://example.com/beta"),
            ).lastrowid
        )
        books = [
            ("Short Min", "Author A", ["Science Fiction"], 1, source_a, 95.0),
            ("Short Max", "Author B", ["Science Fiction"], 299, source_a, 92.0),
            ("Medium Min", "Author C", ["Science Fiction"], 300, source_a, 90.0),
            ("Medium Max", "Author D", ["Fantasy"], 499, source_b, 88.0),
            ("Long Min", "Author E", ["Science Fiction"], 500, source_a, 86.0),
            ("Long Epic", "Author F", ["Romance"], 720, source_b, 84.0),
            ("Unknown Length", "Author G", ["Science Fiction"], None, source_a, 82.0),
        ]
        for title, author, genres, page_count, src_id, score in books:
            cand_id = int(
                con.execute(
                    "INSERT INTO candidates("
                    "title, author, description, genres, score, status, source_id, page_count, normalized_key"
                    ") VALUES(?, ?, ?, ?, ?, 'recommended', ?, ?, ?)",
                    (
                        title,
                        author,
                        f"Synopsis for {title}",
                        json.dumps(genres),
                        score,
                        src_id,
                        page_count,
                        f"{title.lower()}::{author.lower()}",
                    ),
                ).lastrowid
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id=?",
                (cand_id,),
            )

    with TestClient(app, headers=headers) as client:
        all_resp = client.get("/api/recommendations?status=recommended")
        assert all_resp.status_code == 200
        all_items = all_resp.json()
        assert len(all_items) == 7
        by_title = {item["title"]: item for item in all_items}
        assert by_title["Short Max"]["page_count"] == 299
        assert by_title["Unknown Length"]["page_count"] is None

        short_resp = client.get("/api/recommendations?status=recommended&length=short")
        assert short_resp.status_code == 200
        assert {item["title"] for item in short_resp.json()} == {"Short Min", "Short Max"}

        medium_resp = client.get("/api/recommendations?status=recommended&length=medium")
        assert medium_resp.status_code == 200
        assert {item["title"] for item in medium_resp.json()} == {"Medium Min", "Medium Max"}

        long_resp = client.get("/api/recommendations?status=recommended&length=long")
        assert long_resp.status_code == 200
        assert {item["title"] for item in long_resp.json()} == {"Long Min", "Long Epic"}

        composed = client.get(
            f"/api/recommendations?status=recommended&length=long&genre=Science+Fiction&exclude_genre=Romance&source_id={source_a}&search=Long"
        )
        assert composed.status_code == 200
        assert [item["title"] for item in composed.json()] == ["Long Min"]

        invalid_resp = client.get("/api/recommendations?status=recommended&length=novella")
        assert invalid_resp.status_code == 400


@pytest.mark.parametrize(
    ("existing_isbn", "existing_pages", "candidate_pages", "expected"),
    [
        (None, None, 320, 320),  # A newly created read belongs to the candidate.
        ("9780307474278", None, 320, 320),
        ("9780307474278", 0, 320, 320),
        ("9780307474278", 280, 320, 280),
        ("9780061120084", None, 320, None),
        ("", None, 320, None),
        ("9780307474278", None, 0, None),
    ],
)
def test_mark_read_transfers_pages_only_for_matching_editions(
    existing_isbn, existing_pages, candidate_pages, expected
):
    initialize(seed_demo=False)
    with transaction() as con:
        cid = con.execute(
            "INSERT INTO candidates(title,author,status,isbn13,page_count,normalized_key) "
            "VALUES('Synthetic Book','Synthetic Author','saved','9780307474278',?,'synthetic book')",
            (candidate_pages,),
        ).lastrowid
        if existing_isbn is not None:
            con.execute(
                "INSERT INTO reads(title,author,isbn,page_count,source) VALUES(?,?,?,?,?)",
                ("Synthetic Book", "Synthetic Author", existing_isbn, existing_pages, "manual"),
            )
    client = TestClient(app)
    response = client.post(
        f"/api/recommendations/{cid}/read", json={}, headers=authenticated_headers()
    )
    assert response.status_code == 200, response.text
    with connect() as con:
        assert con.execute("SELECT page_count FROM reads WHERE title='Synthetic Book'").fetchone()[0] == expected


@pytest.mark.parametrize(
    ("old_isbn", "new_isbn", "target_isbn", "old_pages", "new_pages", "expected"),
    [
        ("9780307474278", "9780061120084", "9780061120084", 310, None, None),
        ("9780307474278", "9780061120084", "9780061120084", 310, 280, 280),
        ("9780307474278", "9780061120084", "9780307474278", 310, 280, 310),
        ("9780307474278", "0307474275", "9780307474278", 0, 280, 280),
        ("9780307474278", "9780307474278", "9780307474278", 310, None, 310),
    ],
)
def test_import_page_counts_follow_the_retained_edition(
    old_isbn, new_isbn, target_isbn, old_pages, new_pages, expected
):
    assert ingestion._merge_edition_page_count(
        old_pages, new_pages, old_isbn, new_isbn, target_isbn, prefer_incoming=True
    ) == expected


@pytest.mark.parametrize("other", [
    {"isbn13": "9780061120084"},
    {"source_url": "https://www.amazon.com/dp/0061120081"},
])
def test_scan_repairs_invalid_pages_without_overwriting_valid_or_conflicting_edition(other):
    initialize(seed_demo=False)
    with transaction() as con:
        sid = con.execute(
            "INSERT INTO sources(name,url,kind,enabled,weight,lifecycle) VALUES(?,?,?,?,?,?)",
            ("Synthetic", "pasted://synthetic", "pasted", 1, 1.0, "one_time"),
        ).lastrowid
        source = dict(con.execute("SELECT * FROM sources WHERE id=?", (sid,)).fetchone())
        for title, pages in (("Invalid", 0), ("Known", 260), ("Other Edition", 0)):
            ingestion._persist_scanned_candidate_items(con, source, [{
                "title": title, "author": "Synthetic Author", "isbn13": "9780307474278",
                "page_count": pages,
            }])
        con.execute("UPDATE candidates SET page_count=0 WHERE title IN ('Invalid','Other Edition')")
        for title in ("Invalid", "Known", "Other Edition"):
            ingestion._persist_scanned_candidate_items(con, source, [{
                "title": title, "author": "Synthetic Author",
                **(other if title == "Other Edition" else {"isbn13": "9780307474278"}),
                "page_count": 320,
            }])
        stored = {r["title"]: r["page_count"] for r in con.execute("SELECT title,page_count FROM candidates")}
    assert stored == {"Invalid": 320, "Known": 260, "Other Edition": 0}


def test_candidate_refresh_repairs_invalid_page_count_without_clobbering_concurrent_change():
    from datetime import UTC, datetime

    initialize(seed_demo=False)
    with transaction() as con:
        ids = []
        for title in ("Invalid", "Known", "Concurrent"):
            ids.append(con.execute(
                "INSERT INTO candidates(title,author,page_count,normalized_key) VALUES(?,?,?,?)",
                (title, "Synthetic Author", 260 if title == "Known" else 0, title.lower()),
            ).lastrowid)
    with connect() as con:
        previous = [dict(con.execute("SELECT * FROM candidates WHERE id=?", (cid,)).fetchone()) for cid in ids]
    enriched = [{**item, "page_count": 320} for item in previous]
    with transaction() as con:
        con.execute("UPDATE candidates SET page_count=290 WHERE id=?", (ids[2],))
    ingestion._persist_missing_candidate_metadata(previous, enriched, datetime.now(UTC))
    with connect() as con:
        pages = [con.execute("SELECT page_count FROM candidates WHERE id=?", (cid,)).fetchone()[0] for cid in ids]
    assert pages == [320, 260, 290]


@pytest.mark.parametrize("new_pages,expected", [(None, None), (285, 285)])
def test_import_replacement_isbn_never_keeps_old_edition_pages(new_pages, expected):
    initialize(seed_demo=False)
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,isbn,page_count,source) VALUES(?,?,?,?,?)",
            ("Synthetic Book", "Synthetic Author", "9780307474278", 320, "manual"),
        )
        ingestion.ExistingReadReconciler(con).upsert_import_batch([(
            "Synthetic Book", "Synthetic Author", "", None, None, "9780061120084",
            "goodreads_rss", True, "", "", new_pages, None, None, 0, None, None, None,
        )])
        stored = con.execute("SELECT isbn,page_count FROM reads").fetchone()
    assert tuple(stored) == ("9780061120084", expected)


def test_candidate_refresh_does_not_apply_pages_after_isbn_changes():
    from datetime import UTC, datetime

    initialize(seed_demo=False)
    with transaction() as con:
        cid = con.execute(
            "INSERT INTO candidates(title,author,isbn13,page_count,normalized_key) VALUES(?,?,?,?,?)",
            ("Synthetic Book", "Synthetic Author", "9780307474278", 0, "synthetic book"),
        ).lastrowid
    with connect() as con:
        previous = dict(con.execute("SELECT * FROM candidates WHERE id=?", (cid,)).fetchone())
    with transaction() as con:
        con.execute("UPDATE candidates SET isbn13='9780061120084' WHERE id=?", (cid,))
    ingestion._persist_missing_candidate_metadata(
        [previous], [{**previous, "page_count": 320}], datetime.now(UTC)
    )
    with connect() as con:
        assert con.execute("SELECT page_count FROM candidates WHERE id=?", (cid,)).fetchone()[0] == 0


@pytest.mark.parametrize(("listing", "verified", "expected"), [
    ("", 1, 318),
    ("", 0, None),
    ("9780061120084", 1, None),
])
def test_mark_read_uses_verified_catalog_only_isbn_without_overriding_listing(listing, verified, expected):
    from afterword_engine.quality import QUALITY_VERSION

    initialize(seed_demo=False)
    with transaction() as con:
        cid = con.execute(
            "INSERT INTO candidates(title,author,status,isbn13,page_count,normalized_key) "
            "VALUES('Synthetic Book','Synthetic Author','saved',?,318,'synthetic book')",
            (listing,),
        ).lastrowid
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',quality_score=1,"
            "isbn13='9780307474278',isbn_verified=?,audit_version=? WHERE candidate_id=?",
            (verified, QUALITY_VERSION, cid),
        )
    response = TestClient(app).post(
        f"/api/recommendations/{cid}/read", json={}, headers=authenticated_headers()
    )
    assert response.status_code == 200, response.text
    with connect() as con:
        assert con.execute("SELECT page_count FROM reads WHERE title='Synthetic Book'").fetchone()[0] == expected


@pytest.mark.parametrize(("incoming", "expected"), [
    ({"isbn13": "9780061120084"}, None),
    ({"isbn10": "0061120081"}, None),
    ({"source_url": "https://www.amazon.com/dp/0061120081"}, None),
    ({"isbn13": "9780307474278", "isbn10": "0061120081"}, None),
    ({}, None),
    ({"isbn10": "0307474275"}, 420),
])
def test_scan_drops_another_edition_count_before_restoring_stored_isbn(monkeypatch, incoming, expected):
    initialize(seed_demo=False)
    work = {"title": "Synthetic Book", "author": "Synthetic Author"}
    with transaction() as con:
        sid = con.execute(
            "INSERT INTO sources(name,url,kind,enabled,weight) VALUES(?,?,'rss',1,1.0)",
            ("Synthetic source", "https://example.test/books.xml"),
        ).lastrowid
        source = dict(con.execute("SELECT * FROM sources WHERE id=?", (sid,)).fetchone())
        ingestion._persist_scanned_candidate_items(con, source, [{**work, "isbn13": "9780307474278"}])

    async def fetch(url):
        return "application/json", [{**work, **incoming, "page_count": 420}]

    async def no_enrichment(items):
        return items

    monkeypatch.setattr(ingestion, "_fetch_and_parse_source", fetch)
    monkeypatch.setattr(ingestion, "enrich_book_metadata", no_enrichment)
    assert asyncio.run(ingestion.scan_source(source)) == 1
    with connect() as con:
        saved = con.execute(
            "SELECT c.isbn13,c.page_count,c.isbn10,q.isbn10 FROM candidates c "
            "JOIN candidate_quality q ON c.id=q.candidate_id WHERE c.title='Synthetic Book'"
        ).fetchone()
        isbn10 = "0307474275" if expected else ""
        assert tuple(saved) == ("9780307474278", expected, isbn10, isbn10)


@pytest.mark.parametrize("changed", [False, True])
def test_page_refresh_rechecks_catalog_only_isbn(changed):
    from datetime import UTC, datetime

    initialize(seed_demo=False)
    with transaction() as con:
        cid = con.execute(
            "INSERT INTO candidates(title,author,normalized_key) VALUES('Story','Writer','story')"
        ).lastrowid
        con.execute(
            "UPDATE candidate_quality SET isbn13='9780307474278',isbn_verified=1 WHERE candidate_id=?", (cid,)
        )
        previous = dict(con.execute("SELECT * FROM candidates WHERE id=?", (cid,)).fetchone())
        previous.update(_candidate_isbn13="", _candidate_isbn10="", isbn13="9780307474278")
        if changed:
            con.execute("UPDATE candidate_quality SET isbn13='9780061120084' WHERE candidate_id=?", (cid,))
    ingestion._persist_missing_candidate_metadata(
        [previous], [{**previous, "page_count": 298}], datetime.now(UTC)
    )
    with connect() as con:
        assert con.execute("SELECT page_count FROM candidates WHERE id=?", (cid,)).fetchone()[0] == (
            None if changed else 298
        )


@pytest.mark.parametrize(("edit", "expected"), [
    (None, 285), ("page_count=210", 210), ("isbn13='9780061120084'", None), ("title='Changed'", None),
])
def test_quality_rechecks_page_count_after_lookup(edit, expected):
    from afterword_engine.quality import _store_result

    initialize(seed_demo=False)
    with transaction() as con:
        cid = con.execute(
            "INSERT INTO candidates(title,author,isbn13,normalized_key) "
            "VALUES('Synthetic Book','Synthetic Author','9780307474278','synthetic book')",
        ).lastrowid
        previous = dict(con.execute("SELECT * FROM candidates WHERE id=?", (cid,)).fetchone())
        if edit:
            con.execute(f"UPDATE candidates SET {edit} WHERE id=?", (cid,))
        result = {
            "quality_status": "accepted", "quality_score": 1.0, "title_match": 1.0, "author_match": 1.0,
            "flags": [], "provider": "google_books", "provider_id": "synthetic-edition",
            "isbn13": "9780307474278", "isbn_verified": 1, "page_count": 285,
        }
        _store_result(con, previous, result)
        assert con.execute("SELECT page_count FROM candidates WHERE id=?", (cid,)).fetchone()[0] == expected


def test_first_isbn_on_read_prefers_edition_length_but_preserves_imported_count():
    assert ingestion._merge_edition_page_count(
        310, 290, "", "9780307474278", "9780307474278", prefer_incoming=False,
    ) == 290
    assert ingestion._merge_edition_page_count(
        310, None, "", "9780307474278", "9780307474278", prefer_incoming=True,
    ) == 310
    assert ingestion._merge_edition_page_count(
        310, 290, "9780307474278", "", "9780307474278", prefer_incoming=True,
    ) == 310


@pytest.mark.parametrize(("verified", "new_pages", "expected"), [
    ("", 290, 290),
    ("", None, None),
    ("9780307474278", None, 310),
    ("9780061120084", None, None),
    ("9780061120084", 290, 290),
])
def test_first_listing_isbn_replaces_unidentified_candidate_estimate(verified, new_pages, expected):
    initialize(seed_demo=False)
    with transaction() as con:
        sid = con.execute(
            "INSERT INTO sources(name,url,kind,enabled,weight) VALUES(?,?,'rss',1,1.0)",
            ("Synthetic source", "https://example.test/books.xml"),
        ).lastrowid
        source = dict(con.execute("SELECT * FROM sources WHERE id=?", (sid,)).fetchone())
        work = {"title": "Synthetic Book", "author": "Synthetic Author", "page_count": 310}
        ingestion._persist_scanned_candidate_items(con, source, [work])
        if verified:
            con.execute("UPDATE candidate_quality SET isbn13=?,isbn_verified=1", (verified,))
        ingestion._persist_scanned_candidate_items(
            con, source, [{**work, "page_count": new_pages, "isbn10": "0307474275"}]
        )
        saved = con.execute("SELECT isbn13,page_count FROM candidates WHERE title='Synthetic Book'").fetchone()
        assert tuple(saved) == ("9780307474278", expected)
        if verified == "9780061120084":
            assert tuple(con.execute("SELECT isbn13,isbn10 FROM candidate_quality").fetchone()) == (verified, "")
