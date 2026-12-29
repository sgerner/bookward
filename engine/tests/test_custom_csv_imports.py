from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

import pytest
from auth_helpers import authenticated_headers
from fastapi.testclient import TestClient

from afterword_engine import (
    evaluation,
    learning,
    libby_timeline,
    profiles,
    scoring,
    shelf_evidence_index,
)
from afterword_engine.config import settings
from afterword_engine.database import (
    CUSTOM_CSV_SHELF_SOURCE_MIGRATION_VERSION,
    GOODREADS_SHELF_NAMES,
    GOODREADS_SHELF_SOURCES,
    MIGRATIONS,
    _execute_migration_script,
    connect,
    initialize,
    rows,
)
from afterword_engine.ingestion import (
    SUPPORTED_IMPORT_FORMATS_ERROR,
    _detect_csv_source,
    import_csv,
    preview_csv,
)
from afterword_engine.main import app


@pytest.fixture()
def database(tmp_path: Path, monkeypatch):
    db_path = tmp_path / "test.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)
    profiles.initialize_auth()
    return str(db_path)


def test_minimal_title_author_rating_csv_imports_as_custom_csv(database):
    payload = (
        "Title,Author,Rating\n"
        "The Left Hand of Darkness,Ursula K. Le Guin,5\n"
        "Piranesi,Susanna Clarke,\n"
    ).encode("utf-8")

    result = import_csv(payload, include_shelves=True)
    assert result == {
        "imported": 2,
        "source": "custom_csv",
        "shelves": {"to-read": 0, "currently-reading": 0, "did-not-finish": 0},
    }

    stored = rows(
        "SELECT title, author, rating, source FROM reads "
        "WHERE source='custom_csv' ORDER BY title"
    )
    assert stored == [
        {
            "title": "Piranesi",
            "author": "Susanna Clarke",
            "rating": None,
            "source": "custom_csv",
        },
        {
            "title": "The Left Hand of Darkness",
            "author": "Ursula K. Le Guin",
            "rating": 5.0,
            "source": "custom_csv",
        },
    ]


def test_libby_export_imports_as_custom_csv(database, monkeypatch):
    # Loans lapse after their period, so pin "today" inside both of them.
    monkeypatch.setattr(libby_timeline, "_today", lambda: date(2025, 2, 28))
    libby_csv = (
        "cover,title,author,publisher,isbn,timestamp,activity,details,library\n"
        'https://example.test/cover.jpg,Sea of Tranquility,Emily St. John Mandel,Knopf,9780593321447,"Feb 14, 2025 15:30",Borrowed,14 days,City Library\n'
        "https://example.test/cover2.jpg,Project Hail Mary,Andy Weir,Ballantine,9780593135204,2025-03-01T12:00:00Z,Borrowed,21 days,City Library\n"
    ).encode("utf-8")

    result = import_csv(libby_csv, include_shelves=True)
    assert result["source"] == "libby_timeline"
    assert result["imported"] == 0
    assert result["shelves"] == {"to-read": 0, "currently-reading": 2, "did-not-finish": 0}

    stored_shelves = rows(
        "SELECT title, author, isbn, shelf, source FROM goodreads_shelf_items "
        "WHERE source='libby_timeline' ORDER BY title"
    )
    assert stored_shelves == [
        {
            "title": "Project Hail Mary",
            "author": "Andy Weir",
            "isbn": "9780593135204",
            "shelf": "currently-reading",
            "source": "libby_timeline",
        },
        {
            "title": "Sea of Tranquility",
            "author": "Emily St. John Mandel",
            "isbn": "9780593321447",
            "shelf": "currently-reading",
            "source": "libby_timeline",
        },
    ]


def test_literal_club_export_imports_as_custom_csv(database):
    literal_csv = (
        "title,author,isbn13,isbn10,status,rating,date_read\n"
        "A Memory Called Empire,Arkady Martine,9781250186430,,finished,4.5,2025-01-20\n"
        "A Desolation Called Peace,Arkady Martine,9781250186461,,want to read,,\n"
        "The Fifth Season,N. K. Jemisin,9780316229296,,reading,,\n"
    ).encode("utf-8")

    result = import_csv(literal_csv, include_shelves=True)
    assert result == {
        "imported": 1,
        "source": "custom_csv",
        "shelves": {"to-read": 1, "currently-reading": 1, "did-not-finish": 0},
    }

    stored_reads = rows(
        "SELECT title, author, isbn, rating, read_at, source FROM reads "
        "WHERE source='custom_csv'"
    )
    assert stored_reads == [
        {
            "title": "A Memory Called Empire",
            "author": "Arkady Martine",
            "isbn": "9781250186430",
            "rating": 4.5,
            "read_at": "2025-01-20",
            "source": "custom_csv",
        }
    ]

    stored_shelves = rows(
        "SELECT shelf, title, author, isbn, source FROM goodreads_shelf_items "
        "WHERE source='custom_csv' ORDER BY shelf, title"
    )
    assert stored_shelves == [
        {
            "shelf": "currently-reading",
            "title": "The Fifth Season",
            "author": "N. K. Jemisin",
            "isbn": "9780316229296",
            "source": "custom_csv",
        },
        {
            "shelf": "to-read",
            "title": "A Desolation Called Peace",
            "author": "Arkady Martine",
            "isbn": "9781250186461",
            "source": "custom_csv",
        },
    ]


def test_bookward_template_and_alias_headers_import_as_custom_csv(database):
    template_csv = (
        "Title,Author,Rating,Status,Date Read,ISBN\n"
        "The Left Hand of Darkness,Ursula K. Le Guin,5,read,2025-01-15,9780441478125\n"
        "The Dispossessed,Ursula K. Le Guin,,to-read,,9780061054884\n"
        "DNF Sample,Some Writer,,dnf,,\n"
    ).encode("utf-8")

    result = import_csv(template_csv, include_shelves=True)
    assert result == {
        "imported": 1,
        "source": "custom_csv",
        "shelves": {"to-read": 1, "currently-reading": 0, "did-not-finish": 1},
    }

    notion_alias_csv = (
        "Book Title,Writer,Score,State,Finished,ISBN 13\n"
        "Ancillary Justice,Ann Leckie,4,completed,2025-02-02,9780316246620\n"
        "Ancillary Sword,Ann Leckie,,tbr,,9780316246651\n"
    ).encode("utf-8")

    alias_result = import_csv(notion_alias_csv, include_shelves=True)
    assert alias_result == {
        "imported": 1,
        "source": "custom_csv",
        "shelves": {"to-read": 1, "currently-reading": 0, "did-not-finish": 0},
    }

    stored = rows(
        "SELECT title, author, rating, read_at, isbn, source FROM reads "
        "WHERE source='custom_csv' AND title='Ancillary Justice'"
    )
    assert stored == [
        {
            "title": "Ancillary Justice",
            "author": "Ann Leckie",
            "rating": 4.0,
            "read_at": "2025-02-02",
            "isbn": "9780316246620",
            "source": "custom_csv",
        }
    ]


def test_http_upload_accepts_custom_csv_and_rejects_unrelated_csv_with_400(database):
    custom_csv = (
        "Title,Author,Rating,Status,Date Read,ISBN\n"
        "The Left Hand of Darkness,Ursula K. Le Guin,5,read,2025-01-15,9780441478125\n"
        "The Lathe of Heaven,Ursula K. Le Guin,,to-read,,9781416556961\n"
    ).encode("utf-8")
    unrelated_csv = b"Item,Price,Category\nNotebook,12.50,Stationery\n"

    with TestClient(app, headers=authenticated_headers()) as client:
        ok_res = client.post(
            "/api/import/csv",
            files={"file": ("my-books.csv", custom_csv, "text/csv")},
        )
        assert ok_res.status_code == 200, ok_res.text
        ok_body = ok_res.json()
        assert ok_body["source"] == "custom_csv"
        assert ok_body["imported"] == 1
        assert ok_body["shelves"] == {
            "to-read": 1,
            "currently-reading": 0,
            "did-not-finish": 0,
        }

        bad_res = client.post(
            "/api/import/csv",
            files={"file": ("expenses.csv", unrelated_csv, "text/csv")},
        )
        assert bad_res.status_code == 400
        assert bad_res.json()["detail"] == SUPPORTED_IMPORT_FORMATS_ERROR
        assert "Title and Author" in SUPPORTED_IMPORT_FORMATS_ERROR


def test_migration_49_upgrades_existing_v48_profile_database_for_custom_csv_shelves(
    tmp_path: Path, monkeypatch
):
    db_path = tmp_path / "legacy_v48.db"
    monkeypatch.setattr(settings, "db", str(db_path))

    con = sqlite3.connect(db_path)
    try:
        con.execute(
            "CREATE TABLE schema_migrations ("
            "version INTEGER PRIMARY KEY, "
            "applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
        )
        for version, script in MIGRATIONS:
            if version >= CUSTOM_CSV_SHELF_SOURCE_MIGRATION_VERSION:
                continue
            _execute_migration_script(con, script)
            con.execute("INSERT INTO schema_migrations(version) VALUES(?)", (version,))

        # Simulate a real pre-v49 goodreads_shelf_items table without custom_csv.
        con.execute("DROP TABLE goodreads_shelf_items")
        con.execute(
            """
            CREATE TABLE goodreads_shelf_items (
                id INTEGER PRIMARY KEY,
                shelf TEXT NOT NULL CHECK(shelf IN ('to-read', 'currently-reading', 'did-not-finish')),
                source TEXT NOT NULL DEFAULT 'goodreads_csv' CHECK(source IN (
                    'goodreads_csv', 'goodreads_rss', 'storygraph_csv', 'bookwyrm_csv',
                    'calibre_csv', 'openlibrary_csv', 'openreads_csv', 'librarything_tsv',
                    'hardcover_csv', 'fable_csv', 'legacy'
                )),
                title TEXT NOT NULL,
                author TEXT NOT NULL,
                isbn TEXT,
                openlibrary_work_id TEXT,
                added_at TEXT,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                additional_authors TEXT NOT NULL DEFAULT '',
                custom_tag TEXT NOT NULL DEFAULT 'keep',
                UNIQUE(source, title, author)
            )
            """
        )
        con.execute(
            "CREATE INDEX idx_custom_tag_pre_v48 ON goodreads_shelf_items(custom_tag)"
        )
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf, source, title, author, custom_tag) "
            "VALUES('to-read', 'goodreads_csv', 'Existing Book', 'Existing Author', 'preserved')"
        )
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(
                "INSERT INTO goodreads_shelf_items(shelf, source, title, author) "
                "VALUES('to-read', 'custom_csv', 'Blocked', 'Author')"
            )
        con.commit()
    finally:
        con.close()

    initialize(seed_demo=False)
    initialize(seed_demo=False)

    with connect() as con:
        max_version = con.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0]
        assert max_version == MIGRATIONS[-1][0] >= CUSTOM_CSV_SHELF_SOURCE_MIGRATION_VERSION

        preserved = con.execute(
            "SELECT shelf, source, title, author, custom_tag FROM goodreads_shelf_items"
        ).fetchall()
        assert [tuple(r) for r in preserved] == [
            ("to-read", "goodreads_csv", "Existing Book", "Existing Author", "preserved")
        ]

        idx_names = {
            r[0]
            for r in con.execute(
                "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='goodreads_shelf_items'"
            ).fetchall()
        }
        assert "idx_custom_tag_pre_v48" in idx_names

        for shelf_name in GOODREADS_SHELF_NAMES:
            con.execute(
                "INSERT INTO goodreads_shelf_items(shelf, source, title, author) "
                "VALUES(?, ?, ?, ?)",
                (shelf_name, "custom_csv", f"custom {shelf_name}", "Author"),
            )


def test_downstream_registries_include_custom_csv():
    assert "custom_csv" in GOODREADS_SHELF_SOURCES
    assert "custom_csv" in evaluation.HISTORICAL_READ_SOURCES
    assert "custom_csv" in learning.HISTORICAL_READ_SOURCES

    assert scoring.to_read_shelf_provider("custom_csv") == "custom_csv"
    assert (
        scoring.format_to_read_shelf_explanation(["custom_csv"])
        == "On your Custom CSV to-read shelf"
    )
    assert shelf_evidence_index.shelf_provider_for_source("custom_csv") == "custom_csv"
    assert shelf_evidence_index.shelf_provider_for_source("Custom CSV") == "custom_csv"
    assert "On your Custom CSV to-read shelf" in shelf_evidence_index.TO_READ_SHELF_EXPLANATIONS


def test_detect_csv_source_preserves_all_9_trackers_and_falls_back_to_custom_csv():
    # Existing 9 built-in trackers still classify identically
    assert _detect_csv_source(["Title", "Author", "My Rating", "Date Read", "Exclusive Shelf", "Bookshelves"]) == "goodreads_csv"
    assert _detect_csv_source(["Title", "Authors", "Read Status", "Last Date Read", "Star Rating"]) == "storygraph_csv"
    assert _detect_csv_source(["title", "author_text", "shelf_name", "rating"]) == "bookwyrm_csv"
    assert _detect_csv_source(["title", "authors", "rating", "tags", "isbn"]) == "calibre_csv"
    assert _detect_csv_source(["Work ID", "Title", "Authors", "Bookshelf"]) == "openlibrary_csv"
    assert _detect_csv_source(["title", "author", "isbn", "olid", "status", "rating", "finish_date"]) == "openreads_csv"
    assert _detect_csv_source(["Title", "Primary Author", "Collections", "Rating"]) == "librarything_tsv"
    assert _detect_csv_source(["Title", "Author", "ISBN 13", "ISBN 10", "Rating", "Status", "Date Added", "Date Finished"]) == "hardcover_csv"
    assert _detect_csv_source(["isbn", "title", "author", "num_pages", "date_published", "date_started", "date_finished", "bookshelves", "rating", "review"]) == "fable_csv"

    # Generic fallback cases
    assert _detect_csv_source(["Title", "Author", "Rating"]) == "custom_csv"
    assert _detect_csv_source(["Title", "Author", "Rating", "Status", "Date Read", "ISBN"]) == "custom_csv"
    assert _detect_csv_source(["Title", "Author", "Read Status", "Date Read"]) == "custom_csv"
    assert _detect_csv_source(["Title", "Author", "State", "ISBN13"]) == "custom_csv"
    assert _detect_csv_source(["Title", "Author", "Stars", "Date Read"]) == "custom_csv"
    assert _detect_csv_source(["Title", "Author", "Score", "ISBN13"]) == "custom_csv"
    assert _detect_csv_source(["Title", "Authors", "Rating", "ISBN"]) == "custom_csv"
    assert _detect_csv_source(["Title", "Authors", "Read Status", "Date Read", "ISBN13", "Rating"]) == "custom_csv"
    assert _detect_csv_source(["Book", "Creator", "Stars"]) == "custom_csv"
    assert _detect_csv_source(["Book Title", "Writer", "Score", "State"]) == "custom_csv"
    assert _detect_csv_source(["cover", "title", "author", "publisher", "isbn", "timestamp", "activity"]) == "custom_csv"

    # Rejects missing title or missing author
    with pytest.raises(ValueError, match="Title and Author"):
        _detect_csv_source(["Title", "Publisher", "Rating"])
    with pytest.raises(ValueError, match="Title and Author"):
        _detect_csv_source(["Heading", "Writer", "Rating"])


def test_custom_csv_read_status_and_date_read_routes_unread_rows_to_shelves(database):
    payload = (
        "Title,Author,Read Status,Date Read\n"
        "The Dispossessed,Ursula K. Le Guin,to-read,\n"
        "Piranesi,Susanna Clarke,currently-reading,\n"
        "Abandoned Draft,Some Writer,did-not-finish,\n"
    ).encode("utf-8")

    assert _detect_csv_source(["Title", "Author", "Read Status", "Date Read"]) == "custom_csv"

    preview = preview_csv(payload)
    assert preview["source"] == "custom_csv"
    assert preview["ready_to_import"] == 0
    assert preview["shelf_items"] == 3
    assert preview["shelves"] == {
        "to-read": 1,
        "currently-reading": 1,
        "did-not-finish": 1,
    }

    result = import_csv(payload, include_shelves=True)
    assert result == {
        "imported": 0,
        "source": "custom_csv",
        "shelves": {"to-read": 1, "currently-reading": 1, "did-not-finish": 1},
    }
    assert rows("SELECT id FROM reads WHERE source='custom_csv'") == []
    assert rows(
        "SELECT shelf, title, author, source FROM goodreads_shelf_items "
        "WHERE source='custom_csv' ORDER BY shelf, title"
    ) == [
        {
            "shelf": "currently-reading",
            "title": "Piranesi",
            "author": "Susanna Clarke",
            "source": "custom_csv",
        },
        {
            "shelf": "did-not-finish",
            "title": "Abandoned Draft",
            "author": "Some Writer",
            "source": "custom_csv",
        },
        {
            "shelf": "to-read",
            "title": "The Dispossessed",
            "author": "Ursula K. Le Guin",
            "source": "custom_csv",
        },
    ]


def test_custom_csv_state_stars_and_score_with_goodreads_ambiguous_headers(database):
    state_isbn13_csv = (
        "Title,Author,State,ISBN13\n"
        "The Left Hand of Darkness,Ursula K. Le Guin,read,9780441478125\n"
        "The Lathe of Heaven,Ursula K. Le Guin,to-read,9781416556961\n"
    ).encode("utf-8")
    assert _detect_csv_source(["Title", "Author", "State", "ISBN13"]) == "custom_csv"
    state_preview = preview_csv(state_isbn13_csv)
    assert state_preview["source"] == "custom_csv"
    assert state_preview["ready_to_import"] == 1
    assert state_preview["shelves"] == {
        "to-read": 1,
        "currently-reading": 0,
        "did-not-finish": 0,
    }
    assert state_preview["items"] == [
        {
            "title": "The Left Hand of Darkness",
            "author": "Ursula K. Le Guin",
            "rating": None,
            "read_at": None,
            "isbn": "9780441478125",
        }
    ]
    state_import = import_csv(state_isbn13_csv, include_shelves=True)
    assert state_import == {
        "imported": 1,
        "source": "custom_csv",
        "shelves": {"to-read": 1, "currently-reading": 0, "did-not-finish": 0},
    }

    stars_date_read_csv = (
        "Title,Author,Stars,Date Read\n"
        "Exhalation,Ted Chiang,5,2025-02-10\n"
    ).encode("utf-8")
    assert _detect_csv_source(["Title", "Author", "Stars", "Date Read"]) == "custom_csv"
    stars_preview = preview_csv(stars_date_read_csv)
    assert stars_preview["source"] == "custom_csv"
    assert stars_preview["ready_to_import"] == 1
    assert stars_preview["items"] == [
        {
            "title": "Exhalation",
            "author": "Ted Chiang",
            "rating": 5.0,
            "read_at": "2025-02-10",
        }
    ]
    stars_import = import_csv(stars_date_read_csv, include_shelves=True)
    assert stars_import["source"] == "custom_csv"
    assert stars_import["imported"] == 1

    score_isbn13_csv = (
        "Title,Author,Score,ISBN13\n"
        "A Memory Called Empire,Arkady Martine,5,9781250186430\n"
    ).encode("utf-8")
    assert _detect_csv_source(["Title", "Author", "Score", "ISBN13"]) == "custom_csv"
    score_preview = preview_csv(score_isbn13_csv)
    assert score_preview["source"] == "custom_csv"
    assert score_preview["ready_to_import"] == 1
    assert score_preview["items"] == [
        {
            "title": "A Memory Called Empire",
            "author": "Arkady Martine",
            "rating": 5.0,
            "read_at": None,
            "isbn": "9781250186430",
        }
    ]
    score_import = import_csv(score_isbn13_csv, include_shelves=True)
    assert score_import["source"] == "custom_csv"
    assert score_import["imported"] == 1

    stored_reads = rows(
        "SELECT title, rating, read_at, isbn, source FROM reads "
        "WHERE source='custom_csv' ORDER BY title"
    )
    assert stored_reads == [
        {
            "title": "A Memory Called Empire",
            "rating": 5.0,
            "read_at": None,
            "isbn": "9781250186430",
            "source": "custom_csv",
        },
        {
            "title": "Exhalation",
            "rating": 5.0,
            "read_at": "2025-02-10",
            "isbn": None,
            "source": "custom_csv",
        },
        {
            "title": "The Left Hand of Darkness",
            "rating": None,
            "read_at": None,
            "isbn": "9780441478125",
            "source": "custom_csv",
        },
    ]


def test_custom_csv_authors_rating_isbn_preserves_five_star_rating(database):
    payload = (
        "Title,Authors,Rating,ISBN\n"
        "The Fifth Season,N. K. Jemisin,5,9780316229296\n"
    ).encode("utf-8")

    assert _detect_csv_source(["Title", "Authors", "Rating", "ISBN"]) == "custom_csv"

    preview = preview_csv(payload)
    assert preview["source"] == "custom_csv"
    assert preview["ready_to_import"] == 1
    assert preview["items"] == [
        {
            "title": "The Fifth Season",
            "author": "N. K. Jemisin",
            "rating": 5.0,
            "read_at": None,
            "isbn": "9780316229296",
        }
    ]

    result = import_csv(payload, include_shelves=True)
    assert result["source"] == "custom_csv"
    assert result["imported"] == 1

    stored = rows(
        "SELECT title, author, rating, isbn, source FROM reads WHERE source='custom_csv'"
    )
    assert stored == [
        {
            "title": "The Fifth Season",
            "author": "N. K. Jemisin",
            "rating": 5.0,
            "isbn": "9780316229296",
            "source": "custom_csv",
        }
    ]


def test_custom_csv_authors_read_status_date_read_isbn13_rating_avoids_storygraph(database):
    payload = (
        "Title,Authors,Read Status,Date Read,ISBN13,Rating\n"
        "Ancillary Justice,Ann Leckie,read,2025-03-04,9780316246620,4.5\n"
        "Ancillary Sword,Ann Leckie,to-read,,9780316246651,\n"
    ).encode("utf-8")

    assert (
        _detect_csv_source(
            ["Title", "Authors", "Read Status", "Date Read", "ISBN13", "Rating"]
        )
        == "custom_csv"
    )

    preview = preview_csv(payload)
    assert preview["source"] == "custom_csv"
    assert preview["ready_to_import"] == 1
    assert preview["shelf_items"] == 1
    assert preview["shelves"] == {
        "to-read": 1,
        "currently-reading": 0,
        "did-not-finish": 0,
    }
    assert preview["items"] == [
        {
            "title": "Ancillary Justice",
            "author": "Ann Leckie",
            "rating": 4.5,
            "read_at": "2025-03-04",
            "isbn": "9780316246620",
        }
    ]

    result = import_csv(payload, include_shelves=True)
    assert result == {
        "imported": 1,
        "source": "custom_csv",
        "shelves": {"to-read": 1, "currently-reading": 0, "did-not-finish": 0},
    }

    stored = rows(
        "SELECT title, author, rating, read_at, isbn, source FROM reads "
        "WHERE source='custom_csv'"
    )
    assert stored == [
        {
            "title": "Ancillary Justice",
            "author": "Ann Leckie",
            "rating": 4.5,
            "read_at": "2025-03-04",
            "isbn": "9780316246620",
            "source": "custom_csv",
        }
    ]


def test_custom_csv_skipped_shelf_diagnostics_include_raw_shelf_value(database):
    payload = (
        "Title,Author,State\n"
        "Jonathan Strange & Mr Norrell,Susanna Clarke,paused\n"
    ).encode("utf-8")

    assert _detect_csv_source(["Title", "Author", "State"]) == "custom_csv"

    preview = preview_csv(payload)
    assert preview["source"] == "custom_csv"
    assert preview["ready_to_import"] == 0
    assert preview["skipped"] == 1
    assert preview["skip_reasons"] == [
        {
            "row_number": 2,
            "title": "Jonathan Strange & Mr Norrell",
            "reason": "Skipped shelf 'paused'",
            "raw_value": "paused",
        }
    ]

    result = import_csv(payload, include_shelves=True, include_diagnostics=True)
    assert result["source"] == "custom_csv"
    assert result["imported"] == 0
    assert result["skipped"] == 1
    assert result["skip_reasons"] == [
        {
            "row_number": 2,
            "title": "Jonathan Strange & Mr Norrell",
            "reason": "Skipped shelf 'paused'",
            "raw_value": "paused",
        }
    ]


def test_librarything_import_maps_shelf_location_and_acquisition_metadata_and_preserves_added_at_fallback(
    database,
):
    lt_tsv = (
        "Title\tPrimary Author\tCollections\tRating\tDate Read\tDate Acquired\tFrom Where\tCall Number\tPrice\n"
        "The Left Hand of Darkness\tUrsula K. Le Guin\tYour library\t5\t2025-11-10\t2025-10-01\tPowell's Books\tCase 2.Shelf 1\t$16.95\n"
        "Piranesi\tSusanna Clarke\tTo read\t\t\t2026-01-15\tLocal Indie\tHallway.Top\t14 EUR\n"
    ).encode("utf-8")

    result = import_csv(lt_tsv, include_shelves=True)
    assert result["source"] == "librarything_tsv"
    assert result["imported"] == 1
    assert result["shelves"]["to-read"] == 1

    stored_reads = rows(
        "SELECT id, title, shelf_location, acquisition_source, acquired_at, purchase_price "
        "FROM reads WHERE title='The Left Hand of Darkness'"
    )
    assert len(stored_reads) == 1
    read_id = stored_reads[0]["id"]
    assert {k: v for k, v in stored_reads[0].items() if k != "id"} == {
        "title": "The Left Hand of Darkness",
        "shelf_location": None,
        "acquisition_source": "Powell's Books",
        "acquired_at": "2025-10-01",
        "purchase_price": "$16.95",
    }
    stored_copies = rows(
        "SELECT call_number, shelf_location, acquisition_source, acquired_at, purchase_price "
        "FROM book_copies WHERE read_id=?",
        (read_id,),
    )
    assert stored_copies == [
        {
            "call_number": "Case 2.Shelf 1",
            "shelf_location": None,
            "acquisition_source": "Powell's Books",
            "acquired_at": "2025-10-01",
            "purchase_price": "$16.95",
        }
    ]

    # LibraryThing to-read row keeps date acquired as added_at fallback.
    shelf_rows = rows(
        "SELECT title, added_at FROM goodreads_shelf_items WHERE title='Piranesi'"
    )
    assert len(shelf_rows) == 1
    assert shelf_rows[0]["added_at"] == "2026-01-15"


def test_candidate_to_read_sync_copies_shelf_and_acquisition_metadata(database):
    with connect() as con:
        con.execute(
            "INSERT INTO candidates("
            "title,author,description,source_url,status,owned,book_format,"
            "shelf_location,acquisition_source,acquired_at,purchase_price,normalized_key"
            ") VALUES("
            "'Babel','R. F. Kuang','Oxford','https://example.test/babel','saved',1,'print',"
            "'Study.Shelf 4','Bookshop.org','2026-01-20','$24.00','babel::r f kuang'"
            ")"
        )
        con.commit()

    csv_payload = (
        "Title,Author,Rating,Date Read\n"
        "Babel,R. F. Kuang,5,2026-02-10\n"
    ).encode("utf-8")
    result = import_csv(csv_payload, include_shelves=True)
    assert result["imported"] == 1

    synced_read = rows(
        "SELECT owned, book_format, shelf_location, acquisition_source, acquired_at, purchase_price "
        "FROM reads WHERE title='Babel'"
    )
    assert synced_read == [
        {
            "owned": 1,
            "book_format": "print",
            "shelf_location": "Study.Shelf 4",
            "acquisition_source": "Bookshop.org",
            "acquired_at": "2026-01-20",
            "purchase_price": "$24.00",
        }
    ]


def test_goodreads_csv_import_reads_recommended_by_and_shortlist_sync_carries_it_over(
    database,
):
    with connect() as con:
        con.execute(
            "INSERT INTO candidates("
            "title,author,description,source_url,status,recommended_by,normalized_key"
            ") VALUES("
            "'Solaris','Stanislaw Lem','Ocean','https://example.test/solaris','saved','Alex','solaris::stanislaw lem'"
            ")"
        )
        con.commit()

    gr_csv = (
        "Book Id,Title,Author,My Rating,Date Read,Exclusive Shelf,Recommended By\n"
        "101,The Dispossessed,Ursula K. Le Guin,5,2026/01/10,read,  Maya  \n"
        "102,Solaris,Stanislaw Lem,4,2026/02/01,read,\n"
    ).encode("utf-8")
    result = import_csv(gr_csv, include_shelves=True)
    assert result["imported"] == 2

    stored = {
        row["title"]: row["recommended_by"]
        for row in rows("SELECT title, recommended_by FROM reads")
    }
    assert stored["The Dispossessed"] == "Maya"
    assert stored["Solaris"] == "Alex"
