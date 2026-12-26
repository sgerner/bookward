import json
import sqlite3
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

from afterword_engine import database as db_module
from afterword_engine.database import (
    CALIBRE_DB_EPUB_SHELF_SOURCES_MIGRATION_VERSION,
    GOODREADS_SHELF_SOURCES,
    MIGRATIONS,
    connect,
    initialize,
)
from afterword_engine.ingestion import import_csv, preview_csv
from afterword_engine.main import app
from auth_helpers import authenticated_headers


def _build_calibre_metadata_db_bytes(tmp_path: Path) -> bytes:
    db_file = tmp_path / "calibre_sample.db"
    con = sqlite3.connect(db_file)
    try:
        con.executescript(
            """
            CREATE TABLE books (
                id INTEGER PRIMARY KEY,
                title TEXT NOT NULL,
                author_sort TEXT,
                timestamp TEXT,
                pubdate TEXT,
                isbn TEXT,
                uuid TEXT
            );
            CREATE TABLE authors (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL
            );
            CREATE TABLE books_authors_link (
                id INTEGER PRIMARY KEY,
                book INTEGER NOT NULL,
                author INTEGER NOT NULL
            );
            CREATE TABLE ratings (
                id INTEGER PRIMARY KEY,
                rating INTEGER
            );
            CREATE TABLE books_ratings_link (
                id INTEGER PRIMARY KEY,
                book INTEGER NOT NULL,
                rating INTEGER NOT NULL
            );
            CREATE TABLE tags (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL
            );
            CREATE TABLE books_tags_link (
                id INTEGER PRIMARY KEY,
                book INTEGER NOT NULL,
                tag INTEGER NOT NULL
            );
            CREATE TABLE identifiers (
                id INTEGER PRIMARY KEY,
                book INTEGER NOT NULL,
                type TEXT NOT NULL,
                val TEXT NOT NULL
            );
            CREATE TABLE custom_columns (
                id INTEGER PRIMARY KEY,
                label TEXT NOT NULL,
                datatype TEXT NOT NULL,
                is_multiple INTEGER NOT NULL DEFAULT 0,
                normalized INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE custom_column_1 (
                id INTEGER PRIMARY KEY,
                book INTEGER NOT NULL,
                value INTEGER
            );
            CREATE TABLE custom_column_2 (
                id INTEGER PRIMARY KEY,
                book INTEGER NOT NULL,
                value TEXT
            );
            CREATE TABLE custom_column_3 (
                id INTEGER PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE books_custom_column_3_link (
                id INTEGER PRIMARY KEY,
                book INTEGER NOT NULL,
                value INTEGER NOT NULL
            );

            INSERT INTO custom_columns (id, label, datatype, is_multiple, normalized) VALUES
                (1, 'read', 'bool', 0, 0),
                (2, 'date_read', 'datetime', 0, 0),
                (3, 'status', 'text', 0, 1);

            INSERT INTO books (id, title, author_sort, timestamp, pubdate, isbn, uuid) VALUES
                (1, 'Dune', 'Herbert, Frank', '2024-01-05 12:00:00+00:00', '1965-08-01', '', 'uuid-1'),
                (2, 'Good Omens', 'Pratchett, Terry & Gaiman, Neil', '2024-02-01 10:00:00+00:00', '1990-05-01', '9780060853983', 'uuid-2'),
                (3, 'Piranesi', 'Clarke, Susanna', '2024-03-10 08:00:00+00:00', '2020-09-15', '', 'uuid-3'),
                (4, 'Unread Reference', 'Author, Some', '2024-04-01 08:00:00+00:00', '2021-01-01', '', 'uuid-4');

            INSERT INTO authors (id, name) VALUES
                (1, 'Frank Herbert'),
                (2, 'Terry Pratchett'),
                (3, 'Neil Gaiman'),
                (4, 'Susanna Clarke'),
                (5, 'Some Author');

            INSERT INTO books_authors_link (id, book, author) VALUES
                (1, 1, 1),
                (2, 2, 2),
                (3, 2, 3),
                (4, 3, 4),
                (5, 4, 5);

            INSERT INTO ratings (id, rating) VALUES
                (1, 10),
                (2, 8);

            INSERT INTO books_ratings_link (id, book, rating) VALUES
                (1, 1, 1),
                (2, 2, 2);

            INSERT INTO tags (id, name) VALUES
                (1, 'sci-fi'),
                (2, 'classic'),
                (3, 'to-read');

            INSERT INTO books_tags_link (id, book, tag) VALUES
                (1, 1, 1),
                (2, 1, 2),
                (3, 3, 3);

            INSERT INTO identifiers (id, book, type, val) VALUES
                (1, 1, 'isbn', '9780441172719'),
                (2, 3, 'isbn', '9781635575637');

            INSERT INTO custom_column_1 (id, book, value) VALUES
                (1, 1, 1),
                (2, 2, 1),
                (3, 3, 0),
                (4, 4, 0);

            INSERT INTO custom_column_2 (id, book, value) VALUES
                (1, 1, '2024-01-20 00:00:00+00:00'),
                (2, 2, '2024-02-14 00:00:00+00:00');

            INSERT INTO custom_column_3 (id, value) VALUES
                (1, 'to-read');
            INSERT INTO books_custom_column_3_link (id, book, value) VALUES
                (1, 3, 1);
            """
        )
        con.commit()
    finally:
        con.close()
    return db_file.read_bytes()


def test_calibre_metadata_db_preview_and_import(tmp_path: Path):
    initialize(seed_demo=False)
    payload = _build_calibre_metadata_db_bytes(tmp_path)

    before_dirs = set(Path(tempfile.gettempdir()).glob("bookward-calibre-db-*"))
    preview = preview_csv(payload)
    after_dirs = set(Path(tempfile.gettempdir()).glob("bookward-calibre-db-*"))
    assert after_dirs == before_dirs

    assert preview["source"] == "calibre_db"
    assert preview["ready_to_import"] == 2
    assert preview["shelves"]["to-read"] == 1
    assert preview["skipped"] == 1
    titles = {item["title"]: item for item in preview["items"]}
    assert titles["Dune"]["author"] == "Frank Herbert"
    assert titles["Dune"]["rating"] == 5.0
    assert titles["Dune"]["read_at"].startswith("2024-01-20")
    assert titles["Dune"]["isbn"] == "9780441172719"
    assert set(titles["Dune"]["tags"]) == {"sci-fi", "classic"}
    assert titles["Good Omens"]["author"] == "Terry Pratchett"
    assert titles["Good Omens"]["rating"] == 4.0

    imported = import_csv(payload, include_shelves=True, include_diagnostics=True)
    assert imported["source"] == "calibre_db"
    assert imported["imported"] == 2
    assert imported["shelves"]["to-read"] == 1

    with connect() as con:
        reads = con.execute(
            "SELECT title, author, rating, source FROM reads WHERE source='calibre_db' ORDER BY title"
        ).fetchall()
        assert [(r["title"], r["author"], r["rating"], r["source"]) for r in reads] == [
            ("Dune", "Frank Herbert", 5.0, "calibre_db"),
            ("Good Omens", "Terry Pratchett", 4.0, "calibre_db"),
        ]
        shelves = con.execute(
            "SELECT title, shelf, source FROM goodreads_shelf_items WHERE source='calibre_db'"
        ).fetchall()
        assert [(s["title"], s["shelf"], s["source"]) for s in shelves] == [
            ("Piranesi", "to-read", "calibre_db")
        ]


def test_non_calibre_and_corrupt_db_rejected_without_mutating_state(tmp_path: Path):
    initialize(seed_demo=False)
    headers = authenticated_headers()

    non_calibre_path = tmp_path / "other.db"
    con = sqlite3.connect(non_calibre_path)
    try:
        con.execute("CREATE TABLE notes (id INTEGER PRIMARY KEY, body TEXT)")
        con.execute("INSERT INTO notes (body) VALUES ('hello')")
        con.commit()
    finally:
        con.close()
    non_calibre_bytes = non_calibre_path.read_bytes()
    corrupt_sqlite_bytes = b"SQLite format 3\x00" + b"\xff" * 2048

    with TestClient(app) as client:
        with connect() as check_con:
            initial_reads = check_con.execute("SELECT COUNT(*) FROM reads").fetchone()[0]

        resp_non_calibre = client.post(
            "/api/import/csv/preview",
            files={"file": ("other.db", non_calibre_bytes, "application/x-sqlite3")},
            headers=headers,
        )
        assert resp_non_calibre.status_code == 400
        assert "Calibre" in resp_non_calibre.json()["detail"]

        resp_corrupt = client.post(
            "/api/import/csv",
            files={"file": ("corrupt.db", corrupt_sqlite_bytes, "application/x-sqlite3")},
            headers=headers,
        )
        assert resp_corrupt.status_code == 400
        assert "SQLite" in resp_corrupt.json()["detail"]

        with connect() as check_con:
            after_reads = check_con.execute("SELECT COUNT(*) FROM reads").fetchone()[0]
        assert after_reads == initial_reads


def test_browser_extracted_epub_metadata_json_preview_and_import():
    initialize(seed_demo=False)
    headers = authenticated_headers()
    payload = json.dumps(
        {
            "format": "bookward_epub_metadata_v1",
            "items": [
                {
                    "filename": "left-hand.epub",
                    "title": "The Left Hand of Darkness",
                    "author": "Ursula K. Le Guin",
                    "additional_authors": [],
                    "isbn": "9780441478125",
                    "rating": 4.5,
                    "read_at": "2024-06-12",
                    "tags": ["sci-fi", "hugo"],
                },
                {
                    "filename": "earthsea.opf",
                    "title": "A Wizard of Earthsea",
                    "author": "Ursula K. Le Guin",
                    "additional_authors": [],
                    "isbn": "9780547773742",
                    "rating": None,
                    "tags": ["fantasy"],
                },
                {
                    "filename": "tbr.epub",
                    "title": "The Dispossessed",
                    "author": "Ursula K. Le Guin",
                    "additional_authors": [],
                    "status": "to-read",
                    "tags": ["to-read", "sci-fi"],
                },
            ],
            "skipped": [
                {
                    "filename": "encrypted.epub",
                    "reason": "Encrypted EPUB archive is not supported",
                },
                {
                    "filename": "broken.epub",
                    "reason": "Not a valid ZIP/EPUB archive",
                },
            ],
        }
    ).encode("utf-8")

    with TestClient(app) as client:
        preview_resp = client.post(
            "/api/import/csv/preview",
            files={"file": ("epub-metadata.json", payload, "application/json")},
            headers=headers,
        )
        assert preview_resp.status_code == 200
        preview = preview_resp.json()
        assert preview["source"] == "epub_metadata"
        assert preview["ready_to_import"] == 2
        assert preview["shelves"]["to-read"] == 1
        assert preview["skipped"] == 2
        skip_titles = [row["title"] for row in preview["skip_reasons"]]
        assert "encrypted.epub" in skip_titles
        assert "broken.epub" in skip_titles

        import_resp = client.post(
            "/api/import/csv",
            files={"file": ("epub-metadata.json", payload, "application/json")},
            headers=headers,
        )
        assert import_resp.status_code == 200
        imported = import_resp.json()
        assert imported["source"] == "epub_metadata"
        assert imported["imported"] == 2
        assert imported["shelves"]["to-read"] == 1
        assert imported["skipped"] == 2

    with connect() as con:
        reads = con.execute(
            "SELECT title, author, rating, source FROM reads WHERE source='epub_metadata' ORDER BY title"
        ).fetchall()
        assert [(r["title"], r["author"], r["rating"], r["source"]) for r in reads] == [
            ("A Wizard of Earthsea", "Ursula K. Le Guin", None, "epub_metadata"),
            ("The Left Hand of Darkness", "Ursula K. Le Guin", 4.5, "epub_metadata"),
        ]
        shelves = con.execute(
            "SELECT title, shelf, source FROM goodreads_shelf_items WHERE source='epub_metadata'"
        ).fetchall()
        assert [(s["title"], s["shelf"], s["source"]) for s in shelves] == [
            ("The Dispossessed", "to-read", "epub_metadata")
        ]


def test_migration_94_widens_goodreads_shelf_items_for_calibre_db_and_epub_metadata(
    monkeypatch,
):
    assert "calibre_db" in GOODREADS_SHELF_SOURCES
    assert "epub_metadata" in GOODREADS_SHELF_SOURCES
    assert CALIBRE_DB_EPUB_SHELF_SOURCES_MIGRATION_VERSION <= MIGRATIONS[-1][0]

    full_migrations = list(MIGRATIONS)
    pre_94_migrations = [
        entry
        for entry in full_migrations
        if entry[0] < CALIBRE_DB_EPUB_SHELF_SOURCES_MIGRATION_VERSION
    ]
    monkeypatch.setattr(db_module, "MIGRATIONS", pre_94_migrations)
    initialize(seed_demo=False)

    with connect() as con:
        con.execute(
            "INSERT INTO goodreads_shelf_items (shelf, source, title, author) "
            "VALUES ('to-read', 'goodreads_csv', 'Preserved Book', 'Preserved Author')"
        )
        con.commit()

    monkeypatch.setattr(db_module, "MIGRATIONS", full_migrations)
    initialize(seed_demo=False)

    with connect() as con:
        con.execute(
            "INSERT INTO goodreads_shelf_items (shelf, source, title, author) "
            "VALUES ('to-read', 'calibre_db', 'Calibre Shelf Book', 'Author A')"
        )
        con.execute(
            "INSERT INTO goodreads_shelf_items (shelf, source, title, author) "
            "VALUES ('currently-reading', 'epub_metadata', 'EPUB Shelf Book', 'Author B')"
        )
        con.commit()
        rows = con.execute(
            "SELECT source, title FROM goodreads_shelf_items ORDER BY source, title"
        ).fetchall()
        assert [(r["source"], r["title"]) for r in rows] == [
            ("calibre_db", "Calibre Shelf Book"),
            ("epub_metadata", "EPUB Shelf Book"),
            ("goodreads_csv", "Preserved Book"),
        ]


def test_migration_94_preserves_sparse_shelf_item_ids_across_repeated_startups(
    monkeypatch,
):
    full_migrations = list(MIGRATIONS)
    pre_94_migrations = [
        entry
        for entry in full_migrations
        if entry[0] < CALIBRE_DB_EPUB_SHELF_SOURCES_MIGRATION_VERSION
    ]
    monkeypatch.setattr(db_module, "MIGRATIONS", pre_94_migrations)
    initialize(seed_demo=False)

    with connect() as con:
        con.execute(
            "INSERT INTO goodreads_shelf_items (id, shelf, source, title, author) "
            "VALUES (44, 'to-read', 'custom_csv', 'Sparse Custom Book', 'Author One')"
        )
        con.execute(
            "INSERT INTO goodreads_shelf_items (id, shelf, source, title, author) "
            "VALUES (107, 'currently-reading', 'goodreads_csv', 'Sparse Goodreads Book', 'Author Two')"
        )
        con.commit()

    monkeypatch.setattr(db_module, "MIGRATIONS", full_migrations)
    # Run two full startups to verify sparse IDs survive both migration and subsequent startup.
    initialize(seed_demo=False)
    initialize(seed_demo=False)

    with connect() as con:
        rows = con.execute(
            "SELECT id, shelf, source, title, author FROM goodreads_shelf_items ORDER BY id ASC"
        ).fetchall()
        assert [
            (r["id"], r["shelf"], r["source"], r["title"], r["author"]) for r in rows
        ] == [
            (44, "to-read", "custom_csv", "Sparse Custom Book", "Author One"),
            (107, "currently-reading", "goodreads_csv", "Sparse Goodreads Book", "Author Two"),
        ]


def test_epub_metadata_preserves_comma_containing_creators_and_coauthors():
    initialize(seed_demo=False)
    payload = json.dumps(
        {
            "format": "bookward_epub_metadata_v1",
            "items": [
                {
                    "filename": "earthsea.opf",
                    "title": "A Wizard of Earthsea",
                    "author": "Le Guin, Ursula K.",
                    "additional_authors": [],
                    "isbn": "9780547773742",
                    "rating": 5.0,
                    "read_at": "2024-06-12",
                    "tags": ["fantasy"],
                },
                {
                    "filename": "anthology.epub",
                    "title": "The Norton Book of Science Fiction",
                    "author": "Le Guin, Ursula K.",
                    "additional_authors": ["Brian Attebery"],
                    "isbn": "9780393972412",
                    "rating": 4.5,
                    "read_at": "2024-07-01",
                    "tags": ["sci-fi"],
                },
                {
                    "filename": "coauthored-inverted.epub",
                    "title": "Inverted Coauthors",
                    "author": "Le Guin, Ursula K.",
                    "additional_authors": ["Clarke, Susanna", "Vinge, Vernor"],
                    "status": "to-read",
                    "tags": ["to-read"],
                },
            ],
            "skipped": [],
        }
    ).encode("utf-8")

    preview = preview_csv(payload)
    assert preview["source"] == "epub_metadata"
    assert preview["ready_to_import"] == 2
    assert preview["shelves"]["to-read"] == 1
    preview_by_title = {item["title"]: item for item in preview["items"]}
    assert preview_by_title["A Wizard of Earthsea"]["author"] == "Le Guin, Ursula K."
    assert (
        preview_by_title["The Norton Book of Science Fiction"]["author"]
        == "Le Guin, Ursula K."
    )

    imported = import_csv(payload, include_shelves=True, include_diagnostics=True)
    assert imported["source"] == "epub_metadata"
    assert imported["imported"] == 2
    assert imported["shelves"]["to-read"] == 1

    with connect() as con:
        reads = con.execute(
            "SELECT title, author, additional_authors FROM reads "
            "WHERE source='epub_metadata' ORDER BY title"
        ).fetchall()
        assert [
            (r["title"], r["author"], r["additional_authors"]) for r in reads
        ] == [
            ("A Wizard of Earthsea", "Le Guin, Ursula K.", ""),
            (
                "The Norton Book of Science Fiction",
                "Le Guin, Ursula K.",
                "Brian Attebery",
            ),
        ]
        shelves = con.execute(
            "SELECT title, author, additional_authors, shelf FROM goodreads_shelf_items "
            "WHERE source='epub_metadata'"
        ).fetchall()
        assert [
            (s["title"], s["author"], s["additional_authors"], s["shelf"])
            for s in shelves
        ] == [
            (
                "Inverted Coauthors",
                "Le Guin, Ursula K.",
                "Clarke, Susanna; Vinge, Vernor",
                "to-read",
            )
        ]


