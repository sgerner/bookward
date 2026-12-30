"""Tests for native Hardcover and Fable CSV parsers, strict detection, migration 45, and downstream registries."""

from __future__ import annotations

from pathlib import Path
import sqlite3

from auth_helpers import authenticated_headers
from fastapi.testclient import TestClient
import pytest

from afterword_engine import evaluation, learning, profiles, scoring, shelf_evidence_index
from afterword_engine.config import settings
from afterword_engine.database import (
    GOODREADS_SHELF_NAMES,
    GOODREADS_SHELF_SOURCES,
    HARDCOVER_FABLE_SHELF_SOURCES_MIGRATION_VERSION,
    MIGRATIONS,
    _execute_migration_script,
    connect,
    initialize,
    row,
    rows,
)
from afterword_engine.ingestion import (
    SUPPORTED_IMPORT_FORMATS_ERROR,
    _detect_csv_source,
    import_csv,
)
from afterword_engine.main import app


@pytest.fixture()
def database(tmp_path: Path, monkeypatch):
    db_path = tmp_path / "test.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)
    profiles.initialize_auth()
    return str(db_path)


def test_hardcover_singular_and_plural_author_csv_imports_preserve_ratings_isbns_dates_and_shelves(
    database,
):
    singular_hardcover_csv = (
        "Title,Author,ISBN 13,ISBN 10,Rating,Status,Date Added,Date Started,Date Finished,Review\n"
        '"The Left Hand of Darkness",Ursula K. Le Guin,9780441478125,0441478123,5.0,Read,2024-01-01,2024-01-02,2024-01-15,"Classic"\n'
        '"Piranesi",Susanna Clarke,,163557563X,4.0,Read,2024-02-01,,2024-02-20,\n'
        '"Unrated Finished",Some Author,9780143127550,,0,Read,2024-03-01,,2024-03-10,\n'
        '"The Dispossessed",Ursula K. Le Guin,9780061054884,,0,Want to Read,2024-04-01,,,\n'
        '"Dune Messiah",Frank Herbert,9780593098233,,,Currently Reading,2024-04-05,2024-04-06,,\n'
        '"Dropped Book",Other Writer,,,2.0,Did Not Finish,2024-04-10,,,\n'
    ).encode("utf-8")

    result = import_csv(singular_hardcover_csv, include_shelves=True)
    assert result == {
        "imported": 3,
        "source": "hardcover_csv",
        "shelves": {"to-read": 1, "currently-reading": 1, "did-not-finish": 1},
    }

    assert row(
        "SELECT title, author, rating, read_at, isbn, source FROM reads WHERE title='The Left Hand of Darkness'"
    ) == {
        "title": "The Left Hand of Darkness",
        "author": "Ursula K. Le Guin",
        "rating": 5.0,
        "read_at": "2024-01-15",
        "isbn": "9780441478125",
        "source": "hardcover_csv",
    }
    assert row(
        "SELECT title, author, rating, read_at, isbn, source FROM reads WHERE title='Piranesi'"
    ) == {
        "title": "Piranesi",
        "author": "Susanna Clarke",
        "rating": 4.0,
        "read_at": "2024-02-20",
        "isbn": "9781635575637",
        "source": "hardcover_csv",
    }
    assert row(
        "SELECT title, rating, read_at, source FROM reads WHERE title='Unrated Finished'"
    ) == {
        "title": "Unrated Finished",
        "rating": None,
        "read_at": "2024-03-10",
        "source": "hardcover_csv",
    }
    assert rows(
        "SELECT shelf, title, author, isbn, added_at, source FROM goodreads_shelf_items "
        "WHERE source='hardcover_csv' ORDER BY shelf, title"
    ) == [
        {
            "shelf": "currently-reading",
            "title": "Dune Messiah",
            "author": "Frank Herbert",
            "isbn": "9780593098233",
            "added_at": "2024-04-06",
            "source": "hardcover_csv",
        },
        {
            "shelf": "did-not-finish",
            "title": "Dropped Book",
            "author": "Other Writer",
            "isbn": None,
            "added_at": "2024-04-10",
            "source": "hardcover_csv",
        },
        {
            "shelf": "to-read",
            "title": "The Dispossessed",
            "author": "Ursula K. Le Guin",
            "isbn": "9780061054884",
            "added_at": "2024-04-01",
            "source": "hardcover_csv",
        },
    ]

    # Plural Authors schema must also detect hardcover_csv (not calibre_csv) and never halve ratings.
    plural_hardcover_csv = (
        "Title,Authors,ISBN 13,ISBN 10,Rating,Status,Date Added,Date Finished\n"
        '"Good Omens","Neil Gaiman, Terry Pratchett",9780060853983,0060853980,5.0,Read,2025-01-01,2025-01-12\n'
        '"A Wizard of Earthsea",Ursula K. Le Guin,9780547773742,,4.0,Read,2025-01-15,2025-01-25\n'
        '"Future Hardcover Read",Octavia E. Butler,9780807083697,,,Want to Read,2025-02-01,\n'
    ).encode("utf-8")

    plural_result = import_csv(plural_hardcover_csv, include_shelves=True)
    assert plural_result == {
        "imported": 2,
        "source": "hardcover_csv",
        "shelves": {"to-read": 1, "currently-reading": 0, "did-not-finish": 0},
    }
    assert row(
        "SELECT author, additional_authors, rating, read_at, isbn, source "
        "FROM reads WHERE title='Good Omens'"
    ) == {
        "author": "Neil Gaiman",
        "additional_authors": "Terry Pratchett",
        "rating": 5.0,
        "read_at": "2025-01-12",
        "isbn": "9780060853983",
        "source": "hardcover_csv",
    }
    assert row(
        "SELECT author, rating, read_at, isbn, source "
        "FROM reads WHERE title='A Wizard of Earthsea'"
    ) == {
        "author": "Ursula K. Le Guin",
        "rating": 4.0,
        "read_at": "2025-01-25",
        "isbn": "9780547773742",
        "source": "hardcover_csv",
    }
    assert rows(
        "SELECT shelf, title, author, source FROM goodreads_shelf_items WHERE source='hardcover_csv'"
    ) == [
        {
            "shelf": "to-read",
            "title": "Future Hardcover Read",
            "author": "Octavia E. Butler",
            "source": "hardcover_csv",
        }
    ]


def test_fable_csv_import_maps_bookshelves_dates_isbns_and_zero_ratings(database):
    fable_csv = (
        "isbn,title,author,num_pages,date_published,date_started,date_finished,bookshelves,rating,review\n"
        '9780593135204,"Project Hail Mary",Andy Weir,496,2021-05-04,2025-01-01,2025-01-14,"finished, favorites",5,\n'
        '9780385353304,"Station Eleven",Emily St. John Mandel,333,2014-09-09,2025-02-01,2025-02-11,finished,0,\n'
        '9780316452502,"Children of Time",Adrian Tchaikovsky,600,2015-06-04,,,want-to-read,0,\n'
        '9780765385253,"Binti",Nnedi Okorafor,96,2015-09-22,2025-03-01,,currently-reading,0,\n'
        '9780156027601,"Solaris",Stanislaw Lem,204,1961-01-01,2025-03-05,,did-not-finish,2.5,\n'
    ).encode("utf-8")

    result = import_csv(fable_csv, include_shelves=True)
    assert result == {
        "imported": 2,
        "source": "fable_csv",
        "shelves": {"to-read": 1, "currently-reading": 1, "did-not-finish": 1},
    }

    assert rows(
        "SELECT title, author, rating, read_at, isbn, source FROM reads "
        "WHERE source='fable_csv' ORDER BY title"
    ) == [
        {
            "title": "Project Hail Mary",
            "author": "Andy Weir",
            "rating": 5.0,
            "read_at": "2025-01-14",
            "isbn": "9780593135204",
            "source": "fable_csv",
        },
        {
            "title": "Station Eleven",
            "author": "Emily St. John Mandel",
            "rating": None,
            "read_at": "2025-02-11",
            "isbn": "9780385353304",
            "source": "fable_csv",
        },
    ]

    assert rows(
        "SELECT shelf, title, author, isbn, added_at, source FROM goodreads_shelf_items "
        "WHERE source='fable_csv' ORDER BY shelf, title"
    ) == [
        {
            "shelf": "currently-reading",
            "title": "Binti",
            "author": "Nnedi Okorafor",
            "isbn": "9780765385253",
            "added_at": "2025-03-01",
            "source": "fable_csv",
        },
        {
            "shelf": "did-not-finish",
            "title": "Solaris",
            "author": "Stanislaw Lem",
            "isbn": "9780156027601",
            "added_at": "2025-03-05",
            "source": "fable_csv",
        },
        {
            "shelf": "to-read",
            "title": "Children of Time",
            "author": "Adrian Tchaikovsky",
            "isbn": "9780316452502",
            "added_at": None,
            "source": "fable_csv",
        },
    ]


@pytest.mark.parametrize(
    ("filename", "payload"),
    [
        (
            "missing-author.csv",
            b"Title,Publisher,ISBN,Timestamp\nPiranesi,Bloomsbury,9781635575637,2025-02-01\n",
        ),
        (
            "missing-title.csv",
            b"Heading,Author,Status,Library\nPiranesi,Susanna Clarke,Borrowed,City Library\n",
        ),
        (
            "expenses.csv",
            b"Item,Cost,Category\nNotebook,12.50,Stationery\n",
        ),
    ],
)
def test_unrecognized_csv_exports_return_http_400_and_write_zero_rows(
    database, filename: str, payload: bytes
):
    with pytest.raises(ValueError, match="Hardcover, Fable, Libby Timeline, BibTeX"):
        import_csv(payload)

    with TestClient(app, headers=authenticated_headers()) as client:
        before_reads = row("SELECT COUNT(*) count FROM reads")["count"]
        before_shelves = row("SELECT COUNT(*) count FROM goodreads_shelf_items")["count"]
        res = client.post(
            "/api/import/csv",
            files={"file": (filename, payload, "text/csv")},
        )
        assert res.status_code == 400, (filename, res.text)
        assert res.json()["detail"] == SUPPORTED_IMPORT_FORMATS_ERROR
        assert row("SELECT COUNT(*) count FROM reads")["count"] == before_reads
        assert row("SELECT COUNT(*) count FROM goodreads_shelf_items")["count"] == before_shelves
        assert row("SELECT COUNT(*) count FROM reads WHERE source != 'demo'")["count"] == 0


def test_http_upload_accepts_hardcover_and_fable_csv(database):
    hardcover_csv = (
        "Title,Author,ISBN 13,Rating,Status,Date Added,Date Finished\n"
        "Hyperion,Dan Simmons,9780553283686,4.5,Read,2025-01-01,2025-01-20\n"
        "Endymion,Dan Simmons,9780553572940,,Want to Read,2025-01-21,\n"
    ).encode("utf-8")
    fable_csv = (
        "isbn,title,author,date_started,date_finished,bookshelves,rating\n"
        "9780441172719,Dune,Frank Herbert,2025-02-01,2025-02-15,finished,5\n"
        "9780441172696,Children of Dune,Frank Herbert,,,want-to-read,0\n"
    ).encode("utf-8")

    with TestClient(app, headers=authenticated_headers()) as client:
        hc_res = client.post(
            "/api/import/csv",
            files={"file": ("hardcover.csv", hardcover_csv, "text/csv")},
        )
        assert hc_res.status_code == 200, hc_res.text
        hc_body = hc_res.json()
        assert hc_body["source"] == "hardcover_csv"
        assert hc_body["imported"] == 1
        assert hc_body["shelves"] == {"to-read": 1, "currently-reading": 0, "did-not-finish": 0}

        fb_res = client.post(
            "/api/import/csv",
            files={"file": ("fable.csv", fable_csv, "text/csv")},
        )
        assert fb_res.status_code == 200, fb_res.text
        fb_body = fb_res.json()
        assert fb_body["source"] == "fable_csv"
        assert fb_body["imported"] == 1
        assert fb_body["shelves"] == {"to-read": 1, "currently-reading": 0, "did-not-finish": 0}


def test_migration_46_upgrades_existing_v45_profile_database_for_hardcover_and_fable_shelves(
    tmp_path: Path, monkeypatch
):
    db_path = tmp_path / "legacy_v45.db"
    monkeypatch.setattr(settings, "db", str(db_path))

    con = sqlite3.connect(db_path)
    try:
        con.execute(
            "CREATE TABLE schema_migrations ("
            "version INTEGER PRIMARY KEY, "
            "applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
        )
        for version, script in MIGRATIONS:
            if version >= HARDCOVER_FABLE_SHELF_SOURCES_MIGRATION_VERSION:
                continue
            _execute_migration_script(con, script)
            con.execute("INSERT INTO schema_migrations(version) VALUES(?)", (version,))

        # Simulate a real pre-v46 goodreads_shelf_items table with only the 9 old sources.
        con.execute("DROP TABLE goodreads_shelf_items")
        con.execute(
            """
            CREATE TABLE goodreads_shelf_items (
                id INTEGER PRIMARY KEY,
                shelf TEXT NOT NULL CHECK(shelf IN ('to-read', 'currently-reading', 'did-not-finish')),
                source TEXT NOT NULL DEFAULT 'goodreads_csv' CHECK(source IN (
                    'goodreads_csv', 'goodreads_rss', 'storygraph_csv', 'bookwyrm_csv',
                    'calibre_csv', 'openlibrary_csv', 'openreads_csv', 'librarything_tsv', 'legacy'
                )),
                title TEXT NOT NULL,
                author TEXT NOT NULL,
                isbn TEXT,
                openlibrary_work_id TEXT,
                added_at TEXT,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                additional_authors TEXT NOT NULL DEFAULT '',
                custom_tag TEXT NOT NULL DEFAULT 'keep'
                ,UNIQUE(source, title, author)
            )
            """
        )
        con.execute(
            "CREATE INDEX idx_custom_tag_pre_v46 ON goodreads_shelf_items(custom_tag)"
        )
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf, source, title, author, custom_tag) "
            "VALUES('to-read', 'goodreads_csv', 'Existing Book', 'Existing Author', 'preserved')"
        )
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(
                "INSERT INTO goodreads_shelf_items(shelf, source, title, author) "
                "VALUES('to-read', 'hardcover_csv', 'Blocked', 'Author')"
            )
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(
                "INSERT INTO goodreads_shelf_items(shelf, source, title, author) "
                "VALUES('to-read', 'fable_csv', 'Blocked', 'Author')"
            )
        con.commit()
    finally:
        con.close()

    initialize(seed_demo=False)
    initialize(seed_demo=False)

    with connect() as con:
        max_version = con.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0]
        assert max_version == MIGRATIONS[-1][0] >= HARDCOVER_FABLE_SHELF_SOURCES_MIGRATION_VERSION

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
        assert "idx_custom_tag_pre_v46" in idx_names

        for src in ("hardcover_csv", "fable_csv"):
            for shelf_name in GOODREADS_SHELF_NAMES:
                con.execute(
                    "INSERT INTO goodreads_shelf_items(shelf, source, title, author) "
                    "VALUES(?, ?, ?, ?)",
                    (shelf_name, src, f"{src} {shelf_name}", "Author"),
                )


def test_downstream_registries_include_hardcover_and_fable():
    for src in ("hardcover_csv", "fable_csv"):
        assert src in GOODREADS_SHELF_SOURCES
        assert src in evaluation.HISTORICAL_READ_SOURCES
        assert src in learning.HISTORICAL_READ_SOURCES

    assert scoring.to_read_shelf_provider("hardcover_csv") == "hardcover"
    assert scoring.to_read_shelf_provider("fable_csv") == "fable"
    assert (
        scoring.format_to_read_shelf_explanation(["hardcover"])
        == "On your Hardcover to-read shelf"
    )
    assert (
        scoring.format_to_read_shelf_explanation(["fable"])
        == "On your Fable to-read shelf"
    )
    assert (
        scoring.format_to_read_shelf_explanation(["hardcover", "fable"])
        == "On your Hardcover and Fable to-read shelves"
    )

    assert shelf_evidence_index.shelf_provider_for_source("hardcover_csv") == "hardcover"
    assert shelf_evidence_index.shelf_provider_for_source("hardcover") == "hardcover"
    assert shelf_evidence_index.shelf_provider_for_source("fable_csv") == "fable"
    assert shelf_evidence_index.shelf_provider_for_source("fable") == "fable"
    assert "On your Hardcover to-read shelf" in shelf_evidence_index.TO_READ_SHELF_EXPLANATIONS
    assert "On your Fable to-read shelf" in shelf_evidence_index.TO_READ_SHELF_EXPLANATIONS


def test_detect_csv_source_distinguishes_hardcover_fable_and_existing_trackers():
    assert _detect_csv_source(["Title", "Author", "ISBN 13", "ISBN 10", "Rating", "Status", "Date Added", "Date Finished"]) == "hardcover_csv"
    assert _detect_csv_source(["Title", "Authors", "ISBN 13", "ISBN 10", "Rating", "Status", "Date Added", "Date Finished"]) == "hardcover_csv"
    assert _detect_csv_source(["isbn", "title", "author", "num_pages", "date_published", "date_started", "date_finished", "bookshelves", "rating", "review"]) == "fable_csv"
    assert _detect_csv_source(["Title", "Author", "My Rating", "Date Read", "Exclusive Shelf", "Bookshelves"]) == "goodreads_csv"
    assert _detect_csv_source(["title", "author", "isbn", "olid", "status", "rating", "finish_date"]) == "openreads_csv"
    assert _detect_csv_source(["title", "authors", "rating", "tags", "isbn"]) == "calibre_csv"


def test_openreads_csv_with_date_added_preserves_unrated_reads_finish_date_and_all_shelves(
    database,
):
    openreads_csv = (
        "title,author,isbn,olid,status,rating,date_added,finish_date,tags\n"
        '"Rated Finished",Ursula K. Le Guin,9780441478125,OL1W,0,4.5,2025-01-01,2025-01-12,\n'
        '"Unrated Finished",Susanna Clarke,9781635575637,OL2W,0,,2025-01-05,2025-01-20,\n'
        '"Reading Now",Frank Herbert,9780593098233,OL3W,1,,2025-02-01,,\n'
        '"Planned Book",Octavia E. Butler,9780807083697,OL4W,2,,2025-02-05,,\n'
        '"Rated Abandoned",Stanislaw Lem,9780156027601,OL5W,3,2.0,2025-02-10,,\n'
    ).encode("utf-8")

    result = import_csv(openreads_csv, include_shelves=True)
    assert result == {
        "imported": 2,
        "source": "openreads_csv",
        "shelves": {"to-read": 1, "currently-reading": 1, "did-not-finish": 1},
    }

    assert rows(
        "SELECT title, author, rating, read_at, isbn, source FROM reads "
        "WHERE source='openreads_csv' ORDER BY title"
    ) == [
        {
            "title": "Rated Finished",
            "author": "Ursula K. Le Guin",
            "rating": 4.5,
            "read_at": "2025-01-12",
            "isbn": "9780441478125",
            "source": "openreads_csv",
        },
        {
            "title": "Unrated Finished",
            "author": "Susanna Clarke",
            "rating": None,
            "read_at": "2025-01-20",
            "isbn": "9781635575637",
            "source": "openreads_csv",
        },
    ]

    assert rows(
        "SELECT shelf, title, author, isbn, added_at, source FROM goodreads_shelf_items "
        "WHERE source='openreads_csv' ORDER BY shelf, title"
    ) == [
        {
            "shelf": "currently-reading",
            "title": "Reading Now",
            "author": "Frank Herbert",
            "isbn": "9780593098233",
            "added_at": "2025-02-01",
            "source": "openreads_csv",
        },
        {
            "shelf": "did-not-finish",
            "title": "Rated Abandoned",
            "author": "Stanislaw Lem",
            "isbn": "9780156027601",
            "added_at": "2025-02-10",
            "source": "openreads_csv",
        },
        {
            "shelf": "to-read",
            "title": "Planned Book",
            "author": "Octavia E. Butler",
            "isbn": "9780807083697",
            "added_at": "2025-02-05",
            "source": "openreads_csv",
        },
    ]


def test_cross_provider_collision_imports_route_to_hardcover_and_calibre(database):
    # 1. Hardcover export with Authors + Read Status + ISBN 13 + Rating + Date Finished
    # must route to hardcover_csv (not storygraph_csv) and preserve ISBN 13, rating, and date.
    hardcover_read_status_csv = (
        "Title,Authors,Read Status,ISBN 13,Rating,Date Finished\n"
        '"The Dispossessed",Ursula K. Le Guin,Read,9780061054884,4.5,2025-03-10\n'
        '"Queued Hardcover",Octavia E. Butler,Want to Read,9780807083697,,\n'
    ).encode("utf-8")
    hc_read_status_res = import_csv(hardcover_read_status_csv, include_shelves=True)
    assert hc_read_status_res == {
        "imported": 1,
        "source": "hardcover_csv",
        "shelves": {"to-read": 1, "currently-reading": 0, "did-not-finish": 0},
    }
    assert row(
        "SELECT title, author, rating, read_at, isbn, source FROM reads WHERE title='The Dispossessed'"
    ) == {
        "title": "The Dispossessed",
        "author": "Ursula K. Le Guin",
        "rating": 4.5,
        "read_at": "2025-03-10",
        "isbn": "9780061054884",
        "source": "hardcover_csv",
    }

    # 2. Hardcover export with num_pages + date_finished + status + hardcover_id
    # must route to hardcover_csv (not fable_csv) and preserve status and read_at.
    hardcover_id_csv = (
        "title,author,num_pages,date_finished,status,hardcover_id,rating\n"
        '"Hyperion",Dan Simmons,482,2025-04-02,Read,hc-101,5.0\n'
        '"Endymion",Dan Simmons,441,,Want to Read,hc-102,\n'
    ).encode("utf-8")
    hc_id_res = import_csv(hardcover_id_csv, include_shelves=True)
    assert hc_id_res == {
        "imported": 1,
        "source": "hardcover_csv",
        "shelves": {"to-read": 1, "currently-reading": 0, "did-not-finish": 0},
    }
    assert row(
        "SELECT title, author, rating, read_at, source FROM reads WHERE title='Hyperion'"
    ) == {
        "title": "Hyperion",
        "author": "Dan Simmons",
        "rating": 5.0,
        "read_at": "2025-04-02",
        "source": "hardcover_csv",
    }

    # 3. Tags don't make a status + date_added file Calibre: its ratings would be halved.
    assert (
        _detect_csv_source(["title", "authors", "isbn", "rating", "status", "date_added", "tags"])
        == "hardcover_csv"
    )


def test_detect_csv_source_precedence_prevents_hardcover_hijacking():
    # Standard and minimal OpenReads headers with date_added and status
    assert (
        _detect_csv_source(
            ["title", "author", "isbn", "olid", "status", "rating", "finish_date", "date_added"]
        )
        == "openreads_csv"
    )
    assert (
        _detect_csv_source(["title", "author", "status", "finish_date", "date_added"])
        == "openreads_csv"
    )
    assert (
        _detect_csv_source(["title", "author", "olid", "status", "date_added"])
        == "openreads_csv"
    )

    # Custom Calibre headers with structural / # columns + status + date_added (no exclusive headers)
    assert (
        _detect_csv_source(
            ["title", "authors", "rating", "formats", "identifiers", "#date_read", "status", "date_added"]
        )
        == "calibre_csv"
    )
    assert (
        _detect_csv_source(["title", "authors", "rating", "pubdate", "status", "date_added"])
        == "calibre_csv"
    )
    assert (
        _detect_csv_source(["title", "authors", "rating", "#custom_shelf", "status", "date_added"])
        == "calibre_csv"
    )

    # Goodreads export with Date Added and an extra Status column
    assert (
        _detect_csv_source(
            ["Book Id", "Title", "Author", "My Rating", "Date Read", "Date Added", "Exclusive Shelf", "Status"]
        )
        == "goodreads_csv"
    )

    # Minimal Hardcover exports still fall back to hardcover_csv
    assert _detect_csv_source(["Title", "Author", "Status", "Date Added"]) == "hardcover_csv"
    assert _detect_csv_source(["Title", "Authors", "Status", "Date Added"]) == "hardcover_csv"

    # Native StoryGraph columns still win over a column shared with Hardcover
    assert (
        _detect_csv_source(["Title", "Authors", "ISBN/UID", "Read Status", "Date Started"])
        == "storygraph_csv"
    )


def test_custom_calibre_csv_with_status_and_date_added_scales_ratings_and_preserves_date_read(
    database,
):
    custom_calibre_csv = (
        "title,authors,rating,formats,identifiers,#date_read,status,date_added\n"
        '"Hyperion",Dan Simmons,8,epub,isbn:9780553283686,2025-01-20,read,2025-01-01\n'
        '"Solaris",Stanislaw Lem,4,epub,isbn:9780156027601,2025-02-14,read,2025-02-01\n'
        '"A Memory Called Empire",Arkady Martine,10,epub,isbn:9781250186430,,to-read,2025-02-20\n'
    ).encode("utf-8")

    result = import_csv(custom_calibre_csv, include_shelves=True)
    assert result == {
        "imported": 2,
        "source": "calibre_csv",
        "shelves": {"to-read": 1, "currently-reading": 0, "did-not-finish": 0},
    }

    assert rows(
        "SELECT title, author, rating, read_at, isbn, source FROM reads "
        "WHERE source='calibre_csv' ORDER BY title"
    ) == [
        {
            "title": "Hyperion",
            "author": "Dan Simmons",
            "rating": 4.0,
            "read_at": "2025-01-20",
            "isbn": "9780553283686",
            "source": "calibre_csv",
        },
        {
            "title": "Solaris",
            "author": "Stanislaw Lem",
            "rating": 2.0,
            "read_at": "2025-02-14",
            "isbn": "9780156027601",
            "source": "calibre_csv",
        },
    ]
    assert rows(
        "SELECT shelf, title, author, isbn, added_at, source FROM goodreads_shelf_items "
        "WHERE source='calibre_csv'"
    ) == [
        {
            "shelf": "to-read",
            "title": "A Memory Called Empire",
            "author": "Arkady Martine",
            "isbn": "9781250186430",
            "added_at": "2025-02-20",
            "source": "calibre_csv",
        }
    ]
