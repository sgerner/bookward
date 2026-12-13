"""Regression tests for locale CSV/TSV delimiters, decimal commas, legacy encodings, and binary rejection."""

from __future__ import annotations

import io
from pathlib import Path
import zipfile

from auth_helpers import authenticated_headers
from fastapi.testclient import TestClient
import pytest

from afterword_engine import profiles
from afterword_engine.config import settings
from afterword_engine.database import initialize, row, transaction
from afterword_engine.ingestion import (
    _decode_tabular_bytes,
    _open_tabular_rows,
    _parse_row_rating,
    import_csv,
)
from afterword_engine.main import app


@pytest.fixture()
def database(tmp_path: Path):
    settings.db = str(tmp_path / "test.db")
    initialize()
    profiles.initialize_auth()
    return settings.db


def test_semicolon_csv_imports_across_all_seven_trackers_with_decimal_comma_ratings(database):
    samples = [
        (
            "goodreads_csv",
            (
                "Title;Author;Additional Authors;ISBN13;My Rating;Date Read;Exclusive Shelf\n"
                "L'Étranger;Albert Camus;;=\"9782070360024\";5;2025/02/10;read\n"
                "À lire bientôt;Émile Zola;;;0;;to-read\n"
            ),
            {
                "title": "L'Étranger",
                "author": "Albert Camus",
                "additional_authors": "",
                "rating": 5.0,
                "read_at": "2025/02/10",
                "isbn": "9782070360024",
                "source": "goodreads_csv",
            },
            {"to-read": 1, "currently-reading": 0, "did-not-finish": 0},
        ),
        (
            "storygraph_csv",
            (
                "Title;Authors;Contributors;ISBN/UID;Read Status;Last Date Read;Star Rating\n"
                'La Peste;"Albert Camus, Jean Grenier (author)";;9782070360420;read;2025/03/14;"4,75"\n'
                "En cours;Marguerite Yourcenar;;9782070367986;currently-reading;;\n"
            ),
            {
                "title": "La Peste",
                "author": "Albert Camus",
                "additional_authors": "Jean Grenier",
                "rating": 4.75,
                "read_at": "2025/03/14",
                "isbn": "9782070360420",
                "source": "storygraph_csv",
            },
            {"to-read": 0, "currently-reading": 1, "did-not-finish": 0},
        ),
        (
            "bookwyrm_csv",
            (
                "remote_id;title;author_text;isbn_13;shelf_name;rating;finish_dates\n"
                "https://bw.example/book/10;Solaris;Stanisław Lem;9780156027601;Read;4,5;2025-04-02\n"
                "https://bw.example/book/11;Futur Livre;Autre Auteur;;to-read;;\n"
            ),
            {
                "title": "Solaris",
                "author": "Stanisław Lem",
                "additional_authors": "",
                "rating": 4.5,
                "read_at": "2025-04-02",
                "isbn": "9780156027601",
                "source": "bookwyrm_csv",
            },
            {"to-read": 1, "currently-reading": 0, "did-not-finish": 0},
        ),
        (
            "calibre_csv",
            (
                "id;title;authors;author_sort;isbn;rating;tags;timestamp;#date_read;uuid\n"
                '1;"Der Steppenwolf";Hermann Hesse;"Hesse, Hermann";9783518366752;9,0;"Belletristik, read";2025-01-01;2025-05-01;u-de-1\n'
                '2;"Warteliste";Thomas Mann;"Mann, Thomas";;0,0;"to-read";2025-01-02;;u-de-2\n'
            ),
            {
                "title": "Der Steppenwolf",
                "author": "Hermann Hesse",
                "additional_authors": "",
                "rating": 4.5,
                "read_at": "2025-05-01",
                "isbn": "9783518366752",
                "source": "calibre_csv",
            },
            {"to-read": 1, "currently-reading": 0, "did-not-finish": 0},
        ),
        (
            "openlibrary_csv",
            (
                "Work ID;Title;Authors;First Publish Year;ISBN;Bookshelf;My Ratings;RatingsDate\n"
                "OL100W;Ensaio sobre a Cegueira;José Saramago;1995;9789722110211;Already Read;4,5;2025-06-11\n"
            ),
            {
                "title": "Ensaio sobre a Cegueira",
                "author": "José Saramago",
                "additional_authors": "",
                "rating": 4.5,
                "read_at": "2025-06-11",
                "isbn": "9789722110211",
                "source": "openlibrary_csv",
            },
            {"to-read": 0, "currently-reading": 0, "did-not-finish": 0},
        ),
        (
            "openreads_csv",
            (
                "title;subtitle;author;isbn;olid;tags;my_review;book_format;status;rating;finish_date\n"
                '"L\'Amie prodigieuse";"Tome 1; Enfance";Elena Ferrante;9782070466764;OL200W;roman;;paperback;finished;4,25;2025-07-19\n'
            ),
            {
                "title": "L'Amie prodigieuse",
                "author": "Elena Ferrante",
                "additional_authors": "",
                "rating": 4.25,
                "read_at": "2025-07-19",
                "isbn": "9782070466764",
                "source": "openreads_csv",
            },
            {"to-read": 0, "currently-reading": 0, "did-not-finish": 0},
        ),
        (
            "librarything_tsv",
            (
                "Book ID;Title;Author (First, Last);Author (Last, First);Other Authors;ISBNs;Stars;Collections;Date Read\n"
                "501;Ficciones;;Borges, Jorge Luis;;[9780802130303];4,5;Your library;2025-08-22\n"
            ),
            {
                "title": "Ficciones",
                "author": "Jorge Luis Borges",
                "additional_authors": "",
                "rating": 4.5,
                "read_at": "2025-08-22",
                "isbn": "9780802130303",
                "source": "librarything_tsv",
            },
            {"to-read": 0, "currently-reading": 0, "did-not-finish": 0},
        ),
    ]

    for expected_source, csv_text, expected_row, expected_shelves in samples:
        result = import_csv(csv_text.encode("utf-8"), include_shelves=True)
        assert result == {
            "imported": 1,
            "source": expected_source,
            "shelves": expected_shelves,
        }
        stored = row(
            "SELECT title, author, additional_authors, rating, read_at, isbn, source "
            "FROM reads WHERE title = ?",
            (expected_row["title"],),
        )
        assert stored == expected_row


def test_open_tabular_rows_falls_back_when_comma_headers_tie_with_semicolon_delimiters():
    # Two commas inside LibraryThing header names tie with two semicolon delimiters;
    # comma splitting fails _detect_csv_source, and semicolon splitting succeeds.
    text = "Title;Author (First, Last);Author (Last, First)\nKindred;Octavia E. Butler;Butler, Octavia E.\n"
    headers, source, row_iter = _open_tabular_rows(text)
    assert source == "librarything_tsv"
    assert headers == ["title", "author (first, last)", "author (last, first)"]
    assert list(row_iter) == [["Kindred", "Octavia E. Butler", "Butler, Octavia E."]]


def test_decimal_comma_ratings_scale_zero_and_rollback_invalid_or_out_of_range(database):
    assert _parse_row_rating("4,5", source="storygraph_csv", row_number=2, title="A") == 4.5
    assert _parse_row_rating("0,0", source="goodreads_csv", row_number=2, title="A") is None
    assert _parse_row_rating("7,5", source="calibre_csv", row_number=2, title="A") == 3.75
    assert _parse_row_rating("0,0", source="calibre_csv", row_number=2, title="A") is None

    # Multi-comma values like 4,5,2 must be rejected and roll back earlier rows.
    multi_comma_csv = (
        "Title;Authors;Read Status;Star Rating\n"
        "Valid First;Writer One;read;4,5\n"
        "Multi Comma;Writer Two;read;4,5,2\n"
    ).encode("utf-8")
    with pytest.raises(
        ValueError,
        match=r"CSV row 3 \('Multi Comma'\): rating must be numeric and between 0 and 5\. No books were imported\.",
    ):
        import_csv(multi_comma_csv)
    assert row("SELECT COUNT(*) count FROM reads WHERE title='Valid First'")["count"] == 0

    # Out-of-range decimal commas like 5,25 and -0,25 must fail closed and roll back.
    for bad_rating in ("5,25", "-0,25"):
        out_of_range_csv = (
            "Title;Authors;Read Status;Star Rating\n"
            "Should Not Persist;Writer One;read;4,25\n"
            f"Too Extreme;Writer Two;read;{bad_rating}\n"
        ).encode("utf-8")
        with pytest.raises(
            ValueError,
            match=r"CSV row 3 \('Too Extreme'\): rating must be between 0 and 5\. No books were imported\.",
        ):
            import_csv(out_of_range_csv)
        assert (
            row("SELECT COUNT(*) count FROM reads WHERE title='Should Not Persist'")["count"]
            == 0
        )

    # Out-of-range Calibre decimal commas (> 10) also roll back atomically.
    bad_calibre = (
        "title;authors;rating;tags;isbn\n"
        "Valid Calibre;Writer One;8,5;read;\n"
        "Overflow Calibre;Writer Two;10,5;read;\n"
    ).encode("utf-8")
    with pytest.raises(
        ValueError,
        match=r"CSV row 3 \('Overflow Calibre'\): rating must be between 0 and 10 \(0 to 5 stars\)\. No books were imported\.",
    ):
        import_csv(bad_calibre)
    assert row("SELECT COUNT(*) count FROM reads WHERE title='Valid Calibre'")["count"] == 0


def test_bom_utf16_cp1252_and_latin1_exports_decode_and_upload_as_txt(database):
    # 1. Excel "Unicode Text (*.txt)" -> UTF-16 LE with BOM + tab-separated + CRLF
    excel_utf16_le_tsv = (
        "Book ID\tTitle\tAuthor (Last, First)\tStars\tCollections\tDate Read\r\n"
        "11\tMémoires d'Hadrien\tYourcenar, Marguerite\t4,5\tYour library\t2025-01-15\r\n"
    ).encode("utf-16")
    assert excel_utf16_le_tsv.startswith(b"\xff\xfe")

    # 2. Explicit UTF-16 BE with BOM + semicolon CSV
    utf16_be_csv = (
        "\ufeffTitle;Authors;Read Status;Star Rating\n"
        "Pedro Páramo;Juan Rulfo;read;4,75\n"
    ).encode("utf-16-be")
    assert utf16_be_csv.startswith(b"\xfe\xff")

    # 3. Windows-1252 (cp1252) CSV with curly apostrophe (0x92) and euro sign (0x80)
    cp1252_csv = (
        "Title;Author;My Rating;Exclusive Shelf\r\n"
        "L’Élégance du hérisson (10 €);Muriel Barbery;4;read\r\n"
    ).encode("cp1252")
    with pytest.raises(UnicodeDecodeError):
        cp1252_csv.decode("utf-8")

    # 4. ISO-8859-1 / latin-1 LibraryThing TSV containing byte 0x81 (undefined in cp1252)
    latin1_tsv = (
        b"Book ID\tTitle\tPrimary Author\tStars\tCollections\n"
        + "22\tFräulein Else\tSchnitzler, Arthur\t4\tYour library, archive-\x81\n".encode("latin-1")
    )
    with pytest.raises(UnicodeDecodeError):
        latin1_tsv.decode("utf-8")
    with pytest.raises(UnicodeDecodeError):
        latin1_tsv.decode("cp1252")

    with TestClient(app, headers=authenticated_headers()) as client:
        for filename, media_type, payload, expected_source, expected_title, expected_author, expected_rating in (
            (
                "librarything-export.txt",
                "text/plain",
                excel_utf16_le_tsv,
                "librarything_tsv",
                "Mémoires d'Hadrien",
                "Marguerite Yourcenar",
                4.5,
            ),
            (
                "storygraph-utf16be.csv",
                "text/csv",
                utf16_be_csv,
                "storygraph_csv",
                "Pedro Páramo",
                "Juan Rulfo",
                4.75,
            ),
            (
                "goodreads-ansi.csv",
                "text/csv",
                cp1252_csv,
                "goodreads_csv",
                "L’Élégance du hérisson (10 €)",
                "Muriel Barbery",
                4.0,
            ),
            (
                "librarything-latin1.txt",
                "text/plain",
                latin1_tsv,
                "librarything_tsv",
                "Fräulein Else",
                "Arthur Schnitzler",
                4.0,
            ),
        ):
            res = client.post(
                "/api/import/csv",
                files={"file": (filename, payload, media_type)},
            )
            assert res.status_code == 200, (filename, res.text)
            body = res.json()
            assert body["imported"] == 1
            assert body["source"] == expected_source
            imported_row = row(
                "SELECT title, author, rating, source FROM reads WHERE title = ?",
                (expected_title,),
            )
            assert imported_row == {
                "title": expected_title,
                "author": expected_author,
                "rating": expected_rating,
                "source": expected_source,
            }


def _minimal_xlsx_bytes() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("xl/workbook.xml", "<workbook/>")
    return buf.getvalue()


@pytest.mark.parametrize(
    ("filename", "media_type", "payload"),
    [
        ("library.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", _minimal_xlsx_bytes()),
        ("empty.zip", "application/zip", b"PK\x05\x06" + (b"\x00" * 18)),
        ("reading-list.pdf", "application/pdf", b"%PDF-1.7\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n"),
        ("legacy.xls", "application/vnd.ms-excel", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"Title,Author\nA,B\n"),
        ("utf32le.csv", "text/csv", "Title,Author\nDune,Frank Herbert\n".encode("utf-32-le")),
        ("utf32le-bom.csv", "text/csv", b"\xff\xfe\x00\x00" + "Title,Author\nDune,Frank Herbert\n".encode("utf-32-le")),
        ("utf32be-bom.csv", "text/csv", b"\x00\x00\xfe\xff" + "Title,Author\nDune,Frank Herbert\n".encode("utf-32-be")),
        ("truncated-utf16.txt", "text/plain", b"\xff\xfeT\x00i"),
        ("nul-in-utf16.txt", "text/plain", b"\xff\xfeT\x00\x00\x00i\x00"),
        ("corrupt-utf8-bom.csv", "text/csv", b"\xef\xbb\xbfTitle,Author\n\xff\xfe,Writer\n"),
        ("raw-nul.csv", "text/csv", b"Title,Author\nDune\x00,Frank Herbert\n"),
    ],
)
def test_binary_and_unsupported_uploads_reject_with_http_400_without_modifying_reads(
    database,
    filename: str,
    media_type: str,
    payload: bytes,
):
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title, author, rating, source) "
            "VALUES('Existing Read', 'Existing Author', 5, 'goodreads_csv') "
            "ON CONFLICT(title, author) DO NOTHING"
        )
    before_count = row("SELECT COUNT(*) count FROM reads")["count"]

    with pytest.raises(ValueError):
        _decode_tabular_bytes(payload)

    with TestClient(app, headers=authenticated_headers()) as client:
        for endpoint in ("/api/import/csv", "/api/import/goodreads/csv"):
            res = client.post(
                endpoint,
                files={"file": (filename, payload, media_type)},
            )
            assert res.status_code == 400, (endpoint, filename, res.text)
            assert res.json()["detail"]

    assert row("SELECT COUNT(*) count FROM reads")["count"] == before_count
