from __future__ import annotations

import csv
import time
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from auth_helpers import authenticated_headers

from afterword_engine import profiles
from afterword_engine.book_quotes import (
    MAX_BOOK_QUOTE_NOTE_LENGTH,
    MAX_BOOK_QUOTE_TEXT_LENGTH,
)
from afterword_engine.config import settings
from afterword_engine.database import connect, fetch_book_quotes_map, initialize, transaction
from afterword_engine.main import app
from afterword_engine.quote_import import (
    MAX_QUOTE_IMPORT_BYTES,
    commit_quote_import,
    parse_quote_import_bytes,
    parse_quote_import_files,
    preview_quote_import,
)


@pytest.fixture()
def database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "quote-import.db"))
    monkeypatch.setattr(settings, "backup_dir", str(tmp_path / "backups"))
    initialize(seed_demo=False)
    profiles.initialize_auth()
    return settings.db


def _insert_read(
    title: str,
    author: str,
    rating: float | None = 5.0,
    additional_authors: str = "",
) -> int:
    with transaction() as con:
        cur = con.execute(
            "INSERT INTO reads (title, author, additional_authors, rating, read_at, source) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (title, author, additional_authors, rating, "2025-05-01", "manual"),
        )
        return int(cur.lastrowid)


SAMPLE_KINDLE_CLIPPINGS = (
    "\ufeffPiranesi (Susanna Clarke)\r\n"
    "- Your Highlight on page 19 | Location 210-215 | Added on Friday, January 15, 2026 8:30:12 PM\r\n"
    "\r\n"
    "The Beauty of the House is immeasurable; its Kindness infinite.\r\n"
    "==========\r\n"
    "\ufeffPiranesi (Susanna Clarke)\r\n"
    "- Your Note on Location 215 | Added on Friday, January 15, 2026 8:31:00 PM\r\n"
    "\r\n"
    "Opening invocation\r\n"
    "==========\r\n"
    "Piranesi (Susanna Clarke)\r\n"
    "- Your Highlight on Location 412-418 | Added on Friday, January 15, 2026 8:40:00 PM\r\n"
    "\r\n"
    "I realized that the search for the Knowledge has encouraged us to think of the House as if it were a sort of riddle.\r\n"
    "==========\r\n"
    "Piranesi (Susanna Clarke)\r\n"
    "- Your Bookmark on Location 500 | Added on Friday, January 15, 2026 8:45:00 PM\r\n"
    "\r\n"
    "\r\n"
    "==========\r\n"
    "Unmatched Novel (Unknown Author)\r\n"
    "- Your Highlight on Location 88-92 | Added on Friday, January 15, 2026 9:00:00 PM\r\n"
    "\r\n"
    "This book is not in Reading History yet.\r\n"
    "==========\r\n"
)


SAMPLE_READWISE_CSV = (
    "\ufeffHighlight,Book Title,Book Author,Amazon Book ID,Note,Color,Tags,Location Type,Location,Highlighted at\n"
    '"Light is the left hand of darkness.","The Left Hand of Darkness","Ursula K. Le Guin","","Core poem","yellow","","page","233","2026-01-10 10:00:00"\n'
    '"To learn which questions are unanswerable.","The Left Hand of Darkness","Ursula K. Le Guin","","","yellow","","percent","64.5%","2026-01-10 10:05:00"\n'
    '"A chapter highlight.","The Left Hand of Darkness","Ursula K. Le Guin","","","blue","","chapter","16","2026-01-10 10:06:00"\n'
    '"A Kindle loc highlight.","The Left Hand of Darkness","Ursula K. Le Guin","B001","Keep location","yellow","","location","123-128","2026-01-10 10:07:00"\n'
    '"","The Left Hand of Darkness","Ursula K. Le Guin","","","","","page","10","2026-01-10 10:08:00"\n'
    '"Not in library quote.","Missing Book","Jane Doe","","","","","page","12","2026-01-10 10:09:00"\n'
)


def test_parse_kindle_clippings_bom_note_pairing_and_bookmarks() -> None:
    parsed = parse_quote_import_bytes(SAMPLE_KINDLE_CLIPPINGS.encode("utf-8"))
    assert parsed.source == "kindle_clippings"
    assert parsed.skipped_bookmarks == 1
    assert parsed.skipped_invalid == 0
    assert len(parsed.candidates) == 3

    first = parsed.candidates[0]
    assert first.book_title == "Piranesi"
    assert first.book_author == "Susanna Clarke"
    assert first.location_type == "page"
    assert first.location_value == "19"
    assert first.note == "Opening invocation"

    second = parsed.candidates[1]
    assert second.location_type is None
    assert second.location_value is None
    assert second.note == "Kindle loc. 412-418"

    third = parsed.candidates[2]
    assert third.book_title == "Unmatched Novel"
    assert third.book_author == "Unknown Author"
    assert third.note == "Kindle loc. 88-92"


def test_preview_is_read_only_and_commit_is_idempotent_with_note_merge(database) -> None:
    piranesi_id = _insert_read("Piranesi", "Susanna Clarke")

    preview = preview_quote_import(SAMPLE_KINDLE_CLIPPINGS.encode("utf-8"))
    assert preview["source"] == "kindle_clippings"
    assert preview["matched_books"] == 1
    assert preview["ready_to_import"] == 2
    assert preview["duplicates"] == 0
    assert preview["notes_merged"] == 0
    assert preview["skipped_bookmarks"] == 1
    assert preview["skipped_invalid"] == 0
    assert preview["unmatched_quotes"] == 1
    assert preview["unmatched_books"] == [
        {"title": "Unmatched Novel", "author": "Unknown Author", "quote_count": 1}
    ]
    assert len(preview["items"]) == 2

    # Preview must not write to SQLite.
    with connect() as con:
        assert fetch_book_quotes_map(con, [piranesi_id]).get(piranesi_id, []) == []

    # Commit inserts both matched highlights.
    committed = commit_quote_import(SAMPLE_KINDLE_CLIPPINGS.encode("utf-8"))
    assert committed["imported"] == 2
    assert committed["notes_merged"] == 0
    assert committed["duplicates"] == 0
    assert committed["updated_read_ids"] == [piranesi_id]

    with connect() as con:
        quotes = fetch_book_quotes_map(con, [piranesi_id]).get(piranesi_id, [])
        assert len(quotes) == 2

    # Re-importing the exact same file inserts zero rows.
    second_commit = commit_quote_import(SAMPLE_KINDLE_CLIPPINGS.encode("utf-8"))
    assert second_commit["imported"] == 0
    assert second_commit["notes_merged"] == 0
    assert second_commit["duplicates"] == 2
    assert second_commit["updated_read_ids"] == []

    # Re-importing with a newly added note merges onto the existing quote.
    updated_clippings = (
        SAMPLE_KINDLE_CLIPPINGS
        + "Piranesi (Susanna Clarke)\n"
        + "- Your Note on Location 418 | Added on Saturday, January 16, 2026 9:00:00 AM\n\n"
        + "Key theme about the House\n"
        + "==========\n"
    )
    merge_preview = preview_quote_import(updated_clippings.encode("utf-8"))
    assert merge_preview["ready_to_import"] == 0
    assert merge_preview["notes_merged"] == 1
    assert merge_preview["duplicates"] == 1

    merge_commit = commit_quote_import(updated_clippings.encode("utf-8"))
    assert merge_commit["imported"] == 0
    assert merge_commit["notes_merged"] == 1
    assert merge_commit["duplicates"] == 1
    assert merge_commit["updated_read_ids"] == [piranesi_id]

    with connect() as con:
        quotes = fetch_book_quotes_map(con, [piranesi_id]).get(piranesi_id, [])
        assert len(quotes) == 2
        by_text = {q["quote_text"]: q for q in quotes}
        riddle_quote = next(
            q for text, q in by_text.items() if "sort of riddle" in text
        )
        assert "Key theme about the House" in riddle_quote["note"]
        assert "Kindle loc. 412-418" in riddle_quote["note"]


def test_readwise_csv_import_locations_and_length_limit_skips(database) -> None:
    lhod_id = _insert_read("The Left Hand of Darkness", "Ursula K. Le Guin")

    oversized_text = "x" * (MAX_BOOK_QUOTE_TEXT_LENGTH + 5)
    oversized_note = "n" * (MAX_BOOK_QUOTE_NOTE_LENGTH + 5)
    csv_with_invalid = (
        SAMPLE_READWISE_CSV
        + f'"{oversized_text}","The Left Hand of Darkness","Ursula K. Le Guin","","","","","page","5",""\n'
        + f'"Valid quote with huge note.","The Left Hand of Darkness","Ursula K. Le Guin","","{oversized_note}","","","page","6",""\n'
    )

    preview = preview_quote_import(csv_with_invalid.encode("utf-8"))
    assert preview["source"] == "readwise_csv"
    assert preview["matched_books"] == 1
    assert preview["ready_to_import"] == 4
    # 1 empty highlight + 1 oversized text + 1 oversized note
    assert preview["skipped_invalid"] == 3
    assert preview["unmatched_quotes"] == 1
    assert preview["unmatched_books"] == [
        {"title": "Missing Book", "author": "Jane Doe", "quote_count": 1}
    ]

    committed = commit_quote_import(csv_with_invalid.encode("utf-8"))
    assert committed["imported"] == 4
    assert committed["skipped_invalid"] == 3

    with connect() as con:
        quotes = fetch_book_quotes_map(con, [lhod_id]).get(lhod_id, [])
        assert len(quotes) == 4
        by_text = {q["quote_text"]: q for q in quotes}
        assert by_text["Light is the left hand of darkness."]["location_type"] == "page"
        assert by_text["Light is the left hand of darkness."]["location_value"] == "233"
        assert by_text["To learn which questions are unanswerable."]["location_type"] == "percent"
        assert by_text["To learn which questions are unanswerable."]["location_value"] == "64.5"
        assert by_text["A chapter highlight."]["location_type"] == "chapter"
        assert by_text["A chapter highlight."]["location_value"] == "16"
        assert by_text["A Kindle loc highlight."]["location_type"] is None
        assert by_text["A Kindle loc highlight."]["location_value"] is None
        assert by_text["A Kindle loc highlight."]["note"] == "Keep location\nKindle loc. 123-128"


def test_quotes_import_endpoints_and_search_integration(database) -> None:
    headers = authenticated_headers()
    read_id = _insert_read("Piranesi", "Susanna Clarke")

    with TestClient(app) as client:
        # Preview endpoint
        preview_res = client.post(
            "/api/quotes/import/preview",
            headers=headers,
            files={
                "file": (
                    "My Clippings.txt",
                    SAMPLE_KINDLE_CLIPPINGS.encode("utf-8"),
                    "text/plain",
                )
            },
        )
        assert preview_res.status_code == 200, preview_res.text
        preview_body = preview_res.json()
        assert preview_body["source"] == "kindle_clippings"
        assert preview_body["ready_to_import"] == 2
        assert preview_body["skipped_bookmarks"] == 1
        assert preview_body["unmatched_books"][0]["title"] == "Unmatched Novel"

        # Commit endpoint
        commit_res = client.post(
            "/api/quotes/import",
            headers=headers,
            files={
                "file": (
                    "My Clippings.txt",
                    SAMPLE_KINDLE_CLIPPINGS.encode("utf-8"),
                    "text/plain",
                )
            },
        )
        assert commit_res.status_code == 200, commit_res.text
        commit_body = commit_res.json()
        assert commit_body["imported"] == 2
        assert commit_body["updated_read_ids"] == [read_id]

        # Imported quotes immediately searchable via GET /api/quotes
        search_res = client.get("/api/quotes?q=immeasurable", headers=headers)
        assert search_res.status_code == 200
        assert search_res.json()["total"] == 1
        assert search_res.json()["quotes"][0]["book_title"] == "Piranesi"

        # Invalid file returns 400
        bad_res = client.post(
            "/api/quotes/import/preview",
            headers=headers,
            files={"file": ("notes.txt", b"Just random unstructured text", "text/plain")},
        )
        assert bad_res.status_code == 400

        # Oversized upload (>10 MB) returns 413
        oversized_res = client.post(
            "/api/quotes/import/preview",
            headers=headers,
            files={
                "file": (
                    "huge.txt",
                    b"a" * (MAX_QUOTE_IMPORT_BYTES + 1),
                    "text/plain",
                )
            },
        )
        assert oversized_res.status_code == 413


@pytest.mark.parametrize("reverse_order", [False, True])
def test_ambiguous_additional_author_tie_is_unmatched_in_both_orders(
    database,
    reverse_order: bool,
) -> None:
    reads_to_insert = [
        ("Shared Title", "Alice Alpha", "Shared Contributor"),
        ("Shared Title", "Bob Beta", "Shared Contributor"),
    ]
    if reverse_order:
        reads_to_insert.reverse()

    read_ids = [
        _insert_read(title, author, additional_authors=extra)
        for title, author, extra in reads_to_insert
    ]

    clippings = (
        "Shared Title (Shared Contributor)\r\n"
        "- Your Highlight on page 42 | Location 510-515 | Added on Friday, January 15, 2026 8:30:12 PM\r\n"
        "\r\n"
        "A quote that must not be attached to an arbitrary read.\r\n"
        "==========\r\n"
    ).encode("utf-8")

    preview = preview_quote_import(clippings)
    assert preview["matched_books"] == 0
    assert preview["ready_to_import"] == 0
    assert preview["unmatched_quotes"] == 1
    assert preview["unmatched_books"] == [
        {"title": "Shared Title", "author": "Shared Contributor", "quote_count": 1}
    ]
    assert preview["items"] == []

    committed = commit_quote_import(clippings)
    assert committed["matched_books"] == 0
    assert committed["imported"] == 0
    assert committed["unmatched_quotes"] == 1
    assert committed["unmatched_books"] == [
        {"title": "Shared Title", "author": "Shared Contributor", "quote_count": 1}
    ]
    assert committed["updated_read_ids"] == []

    with connect() as con:
        quotes_map = fetch_book_quotes_map(con, read_ids)
        for rid in read_ids:
            assert quotes_map.get(rid, []) == []


def test_unambiguous_matches_succeed_while_identity_ties_are_unmatched(database) -> None:
    good_omens_id = _insert_read(
        "Good Omens",
        "Terry Pratchett",
        additional_authors="Neil Gaiman",
    )
    dune_id = _insert_read("Dune: A Novel", "Frank Herbert")
    tied_exact_a = _insert_read("Neuromancer", "William Gibson")
    tied_exact_b = _insert_read("Neuromancer (Unabridged)", "William Gibson")
    tied_variant_a = _insert_read("Foundation: First Story", "Isaac Asimov")
    tied_variant_b = _insert_read("Foundation: Second Story", "Isaac Asimov")

    csv_payload = (
        "Highlight,Book Title,Book Author,Note,Location Type,Location\n"
        '"Unambiguous co-author quote.","Good Omens","Neil Gaiman","","page","12"\n'
        '"Unambiguous subtitle variant quote.","Dune","Frank Herbert","","page","34"\n'
        '"Tied exact identity quote.","Neuromancer","William Gibson","","page","56"\n'
        '"Tied variant identity quote.","Foundation","Isaac Asimov","","page","78"\n'
    ).encode("utf-8")

    preview = preview_quote_import(csv_payload)
    assert preview["matched_books"] == 2
    assert preview["ready_to_import"] == 2
    assert preview["unmatched_quotes"] == 2
    assert preview["unmatched_books"] == [
        {"title": "Foundation", "author": "Isaac Asimov", "quote_count": 1},
        {"title": "Neuromancer", "author": "William Gibson", "quote_count": 1},
    ]

    committed = commit_quote_import(csv_payload)
    assert committed["matched_books"] == 2
    assert committed["imported"] == 2
    assert committed["unmatched_quotes"] == 2
    assert committed["updated_read_ids"] == sorted([good_omens_id, dune_id])

    with connect() as con:
        quotes_map = fetch_book_quotes_map(
            con,
            [
                good_omens_id,
                dune_id,
                tied_exact_a,
                tied_exact_b,
                tied_variant_a,
                tied_variant_b,
            ],
        )
        assert len(quotes_map.get(good_omens_id, [])) == 1
        assert len(quotes_map.get(dune_id, [])) == 1
        assert quotes_map.get(tied_exact_a, []) == []
        assert quotes_map.get(tied_exact_b, []) == []
        assert quotes_map.get(tied_variant_a, []) == []
        assert quotes_map.get(tied_variant_b, []) == []


def _build_quoted_first_line_kindle_clippings(*, exceed_csv_limit: bool) -> bytes:
    header_line = (
        '"Quoted Opening Title (Susanna Clarke)\r\n'
        if exceed_csv_limit
        else '"Quoted Opening Title" (Susanna Clarke)\r\n'
    )
    first_entry = (
        f"{header_line}"
        "- Your Highlight on page 19 | Location 210-215 | Added on Friday, January 15, 2026 8:30:12 PM\r\n"
        "\r\n"
        "The Beauty of the House is immeasurable.\r\n"
        "==========\r\n"
    )
    if not exceed_csv_limit:
        return first_entry.encode("utf-8")

    # Pad with additional quote-free Kindle entries so csv.reader exceeds
    # csv.field_size_limit() while scanning the unclosed leading quote.
    filler_entry = (
        "Piranesi (Susanna Clarke)\r\n"
        "- Your Highlight on page 20 | Location 220-225 | Added on Friday, January 15, 2026 8:35:00 PM\r\n"
        "\r\n"
        + ("a" * 1000)
        + "\r\n"
        "==========\r\n"
    )
    repeat_count = (csv.field_size_limit() // len(filler_entry)) + 2
    return (first_entry + (filler_entry * repeat_count)).encode("utf-8")


def test_parse_quote_import_bytes_handles_csv_errors_and_quoted_kindle() -> None:
    limit = csv.field_size_limit()

    oversized_header = f"Highlight,{'h' * (limit + 10)}\n".encode("utf-8")
    with pytest.raises(ValueError, match="Unrecognized highlights file"):
        parse_quote_import_bytes(oversized_header)

    oversized_body_field = (
        "Highlight,Book Title,Book Author\n"
        f'"{"x" * (limit + 10)}","Piranesi","Susanna Clarke"\n'
    ).encode("utf-8")
    with pytest.raises(ValueError, match="CSV is malformed"):
        parse_quote_import_bytes(oversized_body_field)

    unclosed_quote_body = (
        "Highlight,Book Title,Book Author\n"
        f'"{"u" * (limit + 10)}\n'
    ).encode("utf-8")
    with pytest.raises(ValueError, match="CSV is malformed"):
        parse_quote_import_bytes(unclosed_quote_body)

    short_quoted_kindle = parse_quote_import_bytes(
        _build_quoted_first_line_kindle_clippings(exceed_csv_limit=False)
    )
    assert short_quoted_kindle.source == "kindle_clippings"
    assert len(short_quoted_kindle.candidates) == 1
    assert short_quoted_kindle.candidates[0].book_title == '"Quoted Opening Title"'
    assert short_quoted_kindle.candidates[0].book_author == "Susanna Clarke"

    large_quoted_kindle = parse_quote_import_bytes(
        _build_quoted_first_line_kindle_clippings(exceed_csv_limit=True)
    )
    assert large_quoted_kindle.source == "kindle_clippings"
    assert len(large_quoted_kindle.candidates) >= 2
    assert large_quoted_kindle.candidates[0].book_title == '"Quoted Opening Title'
    assert large_quoted_kindle.candidates[0].book_author == "Susanna Clarke"


def test_quotes_import_endpoints_return_400_on_csv_errors(database) -> None:
    headers = authenticated_headers()
    piranesi_id = _insert_read("Piranesi", "Susanna Clarke")
    quoted_title_id = _insert_read('"Quoted Opening Title', "Susanna Clarke")
    limit = csv.field_size_limit()

    malformed_cases = [
        (
            "oversized-header.csv",
            f"Highlight,{'h' * (limit + 10)}\n".encode("utf-8"),
            "Unrecognized highlights file",
        ),
        (
            "oversized-field.csv",
            (
                "Highlight,Book Title,Book Author\n"
                '"Valid earlier row.","Piranesi","Susanna Clarke"\n'
                f'"{"x" * (limit + 10)}","Piranesi","Susanna Clarke"\n'
            ).encode("utf-8"),
            "CSV is malformed",
        ),
        (
            "unclosed-quote.csv",
            (
                "Highlight,Book Title,Book Author\n"
                '"Valid earlier row.","Piranesi","Susanna Clarke"\n'
                f'"{"u" * (limit + 10)}\n'
            ).encode("utf-8"),
            "CSV is malformed",
        ),
    ]

    with TestClient(app) as client:
        for endpoint in ("/api/quotes/import/preview", "/api/quotes/import"):
            for filename, payload, expected_detail in malformed_cases:
                res = client.post(
                    endpoint,
                    headers=headers,
                    files={"file": (filename, payload, "text/csv")},
                )
                assert res.status_code == 400, (endpoint, filename, res.text)
                assert expected_detail in res.json()["detail"]

        # Malformed body rows must fail before any database writes.
        with connect() as con:
            assert fetch_book_quotes_map(con, [piranesi_id]).get(piranesi_id, []) == []

        # A valid Kindle file starting with an unclosed quote above csv.field_size_limit()
        # must fall through to Kindle parsing and succeed on both endpoints.
        quoted_kindle = _build_quoted_first_line_kindle_clippings(exceed_csv_limit=True)
        preview_res = client.post(
            "/api/quotes/import/preview",
            headers=headers,
            files={"file": ("My Clippings.txt", quoted_kindle, "text/plain")},
        )
        assert preview_res.status_code == 200, preview_res.text
        preview_body = preview_res.json()
        assert preview_body["source"] == "kindle_clippings"
        assert preview_body["ready_to_import"] == 2

        commit_res = client.post(
            "/api/quotes/import",
            headers=headers,
            files={"file": ("My Clippings.txt", quoted_kindle, "text/plain")},
        )
        assert commit_res.status_code == 200, commit_res.text
        commit_body = commit_res.json()
        assert commit_body["source"] == "kindle_clippings"
        assert commit_body["imported"] == 2
        assert commit_body["updated_read_ids"] == sorted([piranesi_id, quoted_title_id])


def _build_kobo_sqlite_bytes(
    *,
    books: list[tuple[str, str, str]],
    chapters: list[tuple[str, str, str]],
    bookmarks: list[tuple[str, str, str | None, str | None, float | None, str, str]],
) -> bytes:
    import sqlite3
    import tempfile

    with tempfile.TemporaryDirectory(prefix="test-kobo-src-") as tmp_dir:
        db_path = Path(tmp_dir) / "KoboReader.sqlite"
        con = sqlite3.connect(db_path)
        try:
            con.execute(
                "CREATE TABLE content ("
                "ContentID TEXT PRIMARY KEY, "
                "Title TEXT, "
                "Attribution TEXT, "
                "BookTitle TEXT)"
            )
            con.execute(
                "CREATE TABLE Bookmark ("
                "BookmarkID TEXT PRIMARY KEY, "
                "VolumeID TEXT, "
                "ContentID TEXT, "
                "Text TEXT, "
                "Annotation TEXT, "
                "ChapterProgress REAL, "
                "DateCreated TEXT, "
                "Hidden TEXT)"
            )
            for vol_id, title, author in books:
                con.execute(
                    "INSERT INTO content (ContentID, Title, Attribution, BookTitle) "
                    "VALUES (?, ?, ?, ?)",
                    (vol_id, title, author, title),
                )
            for chap_id, chap_title, book_title in chapters:
                con.execute(
                    "INSERT INTO content (ContentID, Title, Attribution, BookTitle) "
                    "VALUES (?, ?, ?, ?)",
                    (chap_id, chap_title, "", book_title),
                )
            for idx, (vol_id, content_id, text, annotation, progress, date_created, hidden) in enumerate(bookmarks, start=1):
                con.execute(
                    "INSERT INTO Bookmark "
                    "(BookmarkID, VolumeID, ContentID, Text, Annotation, ChapterProgress, DateCreated, Hidden) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (f"bm-{idx}", vol_id, content_id, text, annotation, progress, date_created, hidden),
                )
            con.commit()
        finally:
            con.close()
        return db_path.read_bytes()


def test_kindle_action_tags_stitching_headings_tags_and_prose_preservation(database) -> None:
    piranesi_id = _insert_read("Piranesi", "Susanna Clarke")

    clippings = (
        "Piranesi (Susanna Clarke)\r\n"
        "- Your Highlight on Location 50-55 | Added on Friday, January 15, 2026 8:00:00 PM\r\n\r\n"
        "Part I: The Vestibules\r\n"
        "==========\r\n"
        "Piranesi (Susanna Clarke)\r\n"
        "- Your Note on Location 55 | Added on Friday, January 15, 2026 8:00:10 PM\r\n\r\n"
        ".h1\r\n"
        "==========\r\n"
        "Piranesi (Susanna Clarke)\r\n"
        "- Your Highlight on Location 70-75 | Added on Friday, January 15, 2026 8:01:00 PM\r\n\r\n"
        "Chapter 2: The Tides\r\n"
        "==========\r\n"
        "Piranesi (Susanna Clarke)\r\n"
        "- Your Note on Location 75 | Added on Friday, January 15, 2026 8:01:10 PM\r\n\r\n"
        ".h2\r\n"
        "==========\r\n"
        "Piranesi (Susanna Clarke)\r\n"
        "- Your Highlight on Location 100-110 | Added on Friday, January 15, 2026 8:05:00 PM\r\n\r\n"
        "The Beauty of the House is immeasurable;\r\n"
        "==========\r\n"
        "Piranesi (Susanna Clarke)\r\n"
        "- Your Note on Location 110 | Added on Friday, January 15, 2026 8:05:10 PM\r\n\r\n"
        ".c1 .Wonder Opening cadence.\r\n"
        "==========\r\n"
        "Piranesi (Susanna Clarke)\r\n"
        "- Your Highlight on page 24 | Location 120-125 | Added on Friday, January 15, 2026 8:06:00 PM\r\n\r\n"
        "An intervening highlight with an explicit page number.\r\n"
        "==========\r\n"
        "Piranesi (Susanna Clarke)\r\n"
        "- Your Note on page 24 | Location 125 | Added on Friday, January 15, 2026 8:06:10 PM\r\n\r\n"
        "Dr. Ketterley appears here. See v1.2 notes...\r\n"
        "==========\r\n"
        "Piranesi (Susanna Clarke)\r\n"
        "- Your Highlight on Location 130-140 | Added on Friday, January 15, 2026 8:07:00 PM\r\n\r\n"
        "its Kindness infinite.\r\n"
        "==========\r\n"
        "Piranesi (Susanna Clarke)\r\n"
        "- Your Note on Location 140 | Added on Friday, January 15, 2026 8:07:10 PM\r\n\r\n"
        ".c2 .Craft Closing cadence.\r\n"
        "==========\r\n"
    ).encode("utf-8")

    preview = preview_quote_import(clippings)
    assert preview["source"] == "kindle_clippings"
    assert preview["ready_to_import"] == 2
    assert len(preview["items"]) == 2

    stitched_item = preview["items"][0]
    assert stitched_item["quote_text"] == "The Beauty of the House is immeasurable; its Kindness infinite."
    assert stitched_item["location_type"] == "chapter"
    assert stitched_item["location_value"] == "Chapter 2: The Tides"
    assert stitched_item["tags"] == ["wonder", "craft"]
    assert "Opening cadence." in stitched_item["note"]
    assert "Closing cadence." in stitched_item["note"]
    assert ".c1" not in stitched_item["note"]
    assert ".c2" not in stitched_item["note"]
    assert ".Wonder" not in stitched_item["note"]
    assert ".Craft" not in stitched_item["note"]

    intervening_item = preview["items"][1]
    assert intervening_item["location_type"] == "page"
    assert intervening_item["location_value"] == "24"
    assert intervening_item["tags"] == []
    assert intervening_item["note"] == "Dr. Ketterley appears here. See v1.2 notes..."

    committed = commit_quote_import(clippings)
    assert committed["imported"] == 2

    with connect() as con:
        quotes = fetch_book_quotes_map(con, [piranesi_id]).get(piranesi_id, [])
        assert len(quotes) == 2
        stitched_db = next(q for q in quotes if "immeasurable" in q["quote_text"])
        assert stitched_db["tags"] == ["wonder", "craft"]
        assert stitched_db["location_type"] == "chapter"
        assert stitched_db["location_value"] == "Chapter 2: The Tides"


def test_readwise_csv_tags_column_inline_tags_and_limits(database) -> None:
    lhod_id = _insert_read("The Left Hand of Darkness", "Ursula K. Le Guin")
    long_tag = "a" * 55
    many_tags = ", ".join(f"tag{i}" for i in range(1, 16))
    payload = (
        "Highlight,Book Title,Book Author,Note,Tags,Location Type,Location\n"
        f'"Light is the left hand of darkness.","The Left Hand of Darkness","Ursula K. Le Guin",".Philosophy Core poem.","Wonder, {long_tag}","page","233"\n'
        f'"To learn which questions are unanswerable.","The Left Hand of Darkness","Ursula K. Le Guin",".h1 Winter Chapter\n.extra Keep this note.","{many_tags}","",""\n'
    ).encode("utf-8")

    preview = preview_quote_import(payload)
    assert preview["source"] == "readwise_csv"
    assert preview["ready_to_import"] == 2

    committed = commit_quote_import(payload)
    assert committed["imported"] == 2

    with connect() as con:
        quotes = fetch_book_quotes_map(con, [lhod_id]).get(lhod_id, [])
        by_text = {q["quote_text"]: q for q in quotes}

        q1 = by_text["Light is the left hand of darkness."]
        assert q1["note"] == "Core poem."
        assert q1["tags"] == ["wonder", "a" * 40, "philosophy"]

        q2 = by_text["To learn which questions are unanswerable."]
        assert q2["location_type"] == "chapter"
        assert q2["location_value"] == "Winter Chapter"
        assert q2["note"] == "Keep this note."
        assert len(q2["tags"]) == 12
        assert q2["tags"][0] == "tag1"
        assert q2["tags"][-1] == "tag12"


def test_kobo_sqlite_import_preview_commit_and_idempotent_tag_merge(database) -> None:
    headers = authenticated_headers()
    piranesi_id = _insert_read("Piranesi", "Susanna Clarke")

    kobo_bytes = _build_kobo_sqlite_bytes(
        books=[
            ("vol-1", "Piranesi", "Susanna Clarke"),
            ("vol-2", "Unmatched Kobo Book", "Someone Else"),
        ],
        chapters=[
            ("vol-1!ch1.xhtml", "The First Northern Hall", "Piranesi"),
        ],
        bookmarks=[
            (
                "vol-1",
                "vol-1!ch1.xhtml#kobo.1.1",
                "The Beauty of the House is immeasurable;",
                ".c1 .wonder First half.",
                0.15,
                "2026-01-10T10:00:00Z",
                "false",
            ),
            (
                "vol-1",
                "vol-1!ch1.xhtml#kobo.1.2",
                "its Kindness infinite.",
                ".c2 .architecture Second half.",
                0.16,
                "2026-01-10T10:01:00Z",
                "false",
            ),
            (
                "vol-1",
                "vol-1!ch2.xhtml",
                "The tides obey a calendar of their own.",
                ".memory",
                0.625,
                "2026-01-10T10:05:00Z",
                "false",
            ),
            (
                "vol-1",
                "vol-1!ch2.xhtml",
                None,
                "Dogear bookmark without text",
                0.7,
                "2026-01-10T10:06:00Z",
                "false",
            ),
            (
                "vol-2",
                "vol-2!ch1.xhtml",
                "Unmatched Kobo highlight.",
                "",
                0.2,
                "2026-01-10T10:10:00Z",
                "false",
            ),
        ],
    )

    with TestClient(app) as client:
        preview_res = client.post(
            "/api/quotes/import/preview",
            headers=headers,
            files={"file": ("KoboReader.sqlite", kobo_bytes, "application/x-sqlite3")},
        )
        assert preview_res.status_code == 200, preview_res.text
        preview_body = preview_res.json()
        assert preview_body["source"] == "kobo_sqlite"
        assert preview_body["matched_books"] == 1
        assert preview_body["ready_to_import"] == 2
        assert preview_body["skipped_bookmarks"] == 1
        assert preview_body["unmatched_quotes"] == 1
        assert preview_body["items"][0]["tags"] == ["wonder", "architecture"]
        assert preview_body["items"][0]["location_type"] == "chapter"
        assert preview_body["items"][0]["location_value"] == "The First Northern Hall"
        assert preview_body["items"][1]["location_type"] == "percent"
        assert preview_body["items"][1]["location_value"] == "62.5"
        assert preview_body["items"][1]["tags"] == ["memory"]

        commit_res = client.post(
            "/api/quotes/import",
            headers=headers,
            files={"file": ("KoboReader.sqlite", kobo_bytes, "application/x-sqlite3")},
        )
        assert commit_res.status_code == 200, commit_res.text
        assert commit_res.json()["imported"] == 2

    # Re-importing the exact same Kobo SQLite file is idempotent.
    second_commit = commit_quote_import(kobo_bytes)
    assert second_commit["imported"] == 0
    assert second_commit["notes_merged"] == 0
    assert second_commit["duplicates"] == 2

    # Re-importing with a newly added tag and note merges onto the existing quote.
    updated_kobo = _build_kobo_sqlite_bytes(
        books=[("vol-1", "Piranesi", "Susanna Clarke")],
        chapters=[],
        bookmarks=[
            (
                "vol-1",
                "vol-1!ch2.xhtml",
                "The tides obey a calendar of their own.",
                ".memory .ritual Added reflection.",
                0.625,
                "2026-01-12T10:05:00Z",
                "false",
            ),
        ],
    )
    merge_preview = preview_quote_import(updated_kobo)
    assert merge_preview["ready_to_import"] == 0
    assert merge_preview["notes_merged"] == 1
    assert merge_preview["items"][0]["action"] == "merge_note"
    assert merge_preview["items"][0]["tags"] == ["memory", "ritual"]

    merge_commit = commit_quote_import(updated_kobo)
    assert merge_commit["imported"] == 0
    assert merge_commit["notes_merged"] == 1
    assert merge_commit["updated_read_ids"] == [piranesi_id]

    with connect() as con:
        quotes = fetch_book_quotes_map(con, [piranesi_id]).get(piranesi_id, [])
        tides = next(q for q in quotes if "tides obey" in q["quote_text"])
        assert tides["tags"] == ["memory", "ritual"]
        assert tides["note"] == "Added reflection."


def test_corrupt_and_non_kobo_sqlite_return_400_and_clean_temp_dir(
    database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sqlite3

    headers = authenticated_headers()
    isolated_tmp = tmp_path / "kobo-temp-check"
    isolated_tmp.mkdir()
    monkeypatch.setenv("TMPDIR", str(isolated_tmp))

    # 1. Corrupt SQLite header + garbage bytes
    corrupt_sqlite = b"SQLite format 3\x00" + b"\xff\x00corrupt-bytes" * 64

    # 2. Valid SQLite file that is NOT a Kobo database
    non_kobo_path = tmp_path / "other.sqlite"
    con = sqlite3.connect(non_kobo_path)
    try:
        con.execute("CREATE TABLE notes (id INTEGER PRIMARY KEY, body TEXT)")
        con.execute("INSERT INTO notes (body) VALUES ('not kobo')")
        con.commit()
    finally:
        con.close()
    non_kobo_sqlite = non_kobo_path.read_bytes()

    with TestClient(app) as client:
        for name, payload in (
            ("corrupt.sqlite", corrupt_sqlite),
            ("other.db", non_kobo_sqlite),
        ):
            res = client.post(
                "/api/quotes/import/preview",
                headers=headers,
                files={"file": (name, payload, "application/x-sqlite3")},
            )
            assert res.status_code == 400, (name, res.text)
            assert "Kobo" in res.json()["detail"] or "SQLite" in res.json()["detail"]

    # Temporary directory must be clean after errors.
    assert list(isolated_tmp.iterdir()) == []


def test_kobo_text_and_kobo_json_exports(database) -> None:
    piranesi_id = _insert_read("Piranesi", "Susanna Clarke")

    kobo_text = (
        "Exported from Kobo\n"
        "Title: Piranesi\n"
        "Author: Susanna Clarke\n"
        "---\n"
        "Chapter: Hall of Statues\n"
        "Highlight: Every statue tells a story.\n"
        "Note: .myth .imagery Favorite image.\n"
        "---\n"
        "Progress: 48%\n"
        "Highlight: The sea rose quietly.\n"
        "Note: .atmosphere\n"
    ).encode("utf-8")

    parsed_text = parse_quote_import_bytes(kobo_text)
    assert parsed_text.source == "kobo_text"
    assert len(parsed_text.candidates) == 2
    assert parsed_text.candidates[0].location_type == "chapter"
    assert parsed_text.candidates[0].location_value == "Hall of Statues"
    assert parsed_text.candidates[0].tags == ["myth", "imagery"]
    assert parsed_text.candidates[0].note == "Favorite image."
    assert parsed_text.candidates[1].location_type == "percent"
    assert parsed_text.candidates[1].location_value == "48"
    assert parsed_text.candidates[1].tags == ["atmosphere"]

    text_commit = commit_quote_import(kobo_text)
    assert text_commit["source"] == "kobo_text"
    assert text_commit["imported"] == 2

    kobo_json = (
        '{"books":[{"title":"Piranesi","author":"Susanna Clarke","highlights":['
        '{"text":"Sunlight moved across the marble floor.","note":".light .craft","chapter":"Upper Halls"},'
        '{"text":"","note":"Empty bookmark"}'
        ']}]}'
    ).encode("utf-8")

    json_preview = preview_quote_import(kobo_json)
    assert json_preview["source"] == "kobo_json"
    assert json_preview["ready_to_import"] == 1
    assert json_preview["skipped_bookmarks"] == 1
    assert json_preview["items"][0]["tags"] == ["light", "craft"]
    assert json_preview["items"][0]["location_type"] == "chapter"
    assert json_preview["items"][0]["location_value"] == "Upper Halls"

    json_commit = commit_quote_import(kobo_json)
    assert json_commit["source"] == "kobo_json"
    assert json_commit["imported"] == 1
    assert json_commit["updated_read_ids"] == [piranesi_id]



def test_kindle_title_starting_with_bracket_is_not_parsed_as_json() -> None:
    parsed = parse_quote_import_bytes(
        b"[Trilogy] Dune (Frank Herbert)\n"
        b"- Your Highlight on page 3 | Added on Friday\n\nFear.\n==========\n"
    )
    assert parsed.source == "kindle_clippings"
    assert [c.quote_text for c in parsed.candidates] == ["Fear."]


@pytest.mark.parametrize(
    "note", ["Check the .env file first", "We moved to .NET, then back"]
)
def test_mid_sentence_dot_words_stay_in_the_note(note: str) -> None:
    payload = f'Highlight,Book Title,Note\nA line.,A Book,"{note}"\n'.encode()
    [candidate] = parse_quote_import_bytes(payload).candidates
    assert (candidate.note, candidate.tags) == (note, [])


def test_oversized_stitch_keeps_the_parts_separate() -> None:
    rows = "".join(f"{'w' * 3000},A Book,.c{index}\n" for index in (1, 2, 3))
    parsed = parse_quote_import_bytes(f"Highlight,Book Title,Note\n{rows}".encode())
    assert [len(c.quote_text) for c in parsed.candidates] == [3000, 3000, 3000]


def test_hostile_json_is_rejected_without_crashing() -> None:
    with pytest.raises(ValueError):
        parse_quote_import_bytes(b"[" * 200_000)
    huge = b'[{"text":"a","title":"b","progress":1' + b"0" * 400 + b"}]"
    assert parse_quote_import_bytes(huge).candidates[0].location_type is None


def test_long_whitespace_runs_parse_in_linear_time() -> None:
    blank_lines = b"Kobo highlights\n" + b"\n" * 200_000 + b"x"
    heading = b"Highlight,Book Title,Note\nA,B,.h1 a" + b" " * 100_000 + b"b\n"
    started = time.monotonic()
    parse_quote_import_bytes(blank_lines)
    parse_quote_import_bytes(heading)
    assert time.monotonic() - started < 5


def _build_apple_books_sqlite_pair(
    books: list[tuple[str, str, str]],
    annotations: list[tuple[str, str | None, str | None, int, str | None, float]],
) -> tuple[bytes, bytes]:
    import sqlite3
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        ann_path = Path(tmp) / "AEAnnotation_v10312011_1727_local.sqlite"
        lib_path = Path(tmp) / "BKLibrary-1-091020131601.sqlite"

        ann_con = sqlite3.connect(ann_path)
        try:
            ann_con.execute(
                """
                CREATE TABLE ZAEANNOTATION (
                    Z_PK INTEGER PRIMARY KEY,
                    ZANNOTATIONASSETID TEXT,
                    ZANNOTATIONSELECTEDTEXT TEXT,
                    ZANNOTATIONNOTE TEXT,
                    ZANNOTATIONDELETED INTEGER DEFAULT 0,
                    ZFUTUREPROOFING5 TEXT,
                    ZANNOTATIONCREATIONDATE REAL
                )
                """
            )
            ann_con.executemany(
                "INSERT INTO ZAEANNOTATION "
                "(ZANNOTATIONASSETID, ZANNOTATIONSELECTEDTEXT, ZANNOTATIONNOTE, "
                "ZANNOTATIONDELETED, ZFUTUREPROOFING5, ZANNOTATIONCREATIONDATE) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                annotations,
            )
            ann_con.commit()
        finally:
            ann_con.close()

        lib_con = sqlite3.connect(lib_path)
        try:
            lib_con.execute(
                """
                CREATE TABLE ZBKLIBRARYASSET (
                    Z_PK INTEGER PRIMARY KEY,
                    ZASSETID TEXT,
                    ZTITLE TEXT,
                    ZAUTHOR TEXT
                )
                """
            )
            lib_con.executemany(
                "INSERT INTO ZBKLIBRARYASSET (ZASSETID, ZTITLE, ZAUTHOR) VALUES (?, ?, ?)",
                books,
            )
            lib_con.commit()
        finally:
            lib_con.close()

        return ann_path.read_bytes(), lib_path.read_bytes()


def test_apple_books_sqlite_pair_preview_commit_and_dedupe(database) -> None:
    headers = authenticated_headers()
    piranesi_id = _insert_read("Piranesi", "Susanna Clarke")

    ann_bytes, lib_bytes = _build_apple_books_sqlite_pair(
        books=[
            ("asset-piranesi", "Piranesi", "Susanna Clarke"),
            ("asset-unmatched", "Unknown Title", "Unknown Author"),
        ],
        annotations=[
            (
                "asset-piranesi",
                "The Beauty of the House is immeasurable;",
                ".c1 .wonder Opening part.",
                0,
                "The First Northern Hall",
                100.0,
            ),
            (
                "asset-piranesi",
                "its Kindness infinite.",
                ".c2 .architecture Second part.",
                0,
                "The First Northern Hall",
                101.0,
            ),
            (
                "asset-piranesi",
                "This deleted highlight must be skipped.",
                "Deleted note",
                1,
                "Deleted Chapter",
                102.0,
            ),
            (
                "asset-piranesi",
                "   ",
                "Empty bookmark note",
                0,
                "The Second Hall",
                103.0,
            ),
            (
                "asset-unmatched",
                "Unmatched Apple Books quote.",
                "",
                0,
                "Chapter 1",
                104.0,
            ),
        ],
    )

    # Order of files should not matter (BKLibrary first, AEAnnotation second).
    with TestClient(app) as client:
        preview_res = client.post(
            "/api/quotes/import/preview",
            headers=headers,
            files=[
                ("files", ("BKLibrary-1-091020131601.sqlite", lib_bytes, "application/x-sqlite3")),
                ("files", ("AEAnnotation_v10312011_1727_local.sqlite", ann_bytes, "application/x-sqlite3")),
            ],
        )
        assert preview_res.status_code == 200, preview_res.text
        preview_body = preview_res.json()
        assert preview_body["source"] == "apple_books_sqlite"
        assert preview_body["matched_books"] == 1
        assert preview_body["ready_to_import"] == 1
        assert preview_body["skipped_bookmarks"] == 1
        assert preview_body["unmatched_quotes"] == 1
        assert preview_body["items"][0]["quote_text"] == (
            "The Beauty of the House is immeasurable; its Kindness infinite."
        )
        assert preview_body["items"][0]["location_type"] == "chapter"
        assert preview_body["items"][0]["location_value"] == "The First Northern Hall"
        assert preview_body["items"][0]["tags"] == ["wonder", "architecture"]
        assert "Opening part." in preview_body["items"][0]["note"]
        assert "Second part." in preview_body["items"][0]["note"]

        commit_res = client.post(
            "/api/quotes/import",
            headers=headers,
            files=[
                ("files", ("AEAnnotation.sqlite", ann_bytes, "application/x-sqlite3")),
                ("files", ("BKLibrary.sqlite", lib_bytes, "application/x-sqlite3")),
            ],
        )
        assert commit_res.status_code == 200, commit_res.text
        commit_body = commit_res.json()
        assert commit_body["source"] == "apple_books_sqlite"
        assert commit_body["imported"] == 1
        assert commit_body["updated_read_ids"] == [piranesi_id]

    # Re-importing is idempotent.
    second_commit = commit_quote_import([ann_bytes, lib_bytes])
    assert second_commit["imported"] == 0
    assert second_commit["duplicates"] == 1

    with connect() as con:
        quotes = fetch_book_quotes_map(con, [piranesi_id]).get(piranesi_id, [])
        assert len(quotes) == 1
        assert quotes[0]["location_type"] == "chapter"
        assert quotes[0]["location_value"] == "The First Northern Hall"


def test_single_apple_books_sqlite_returns_400_and_cleans_temp_dir(
    database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers = authenticated_headers()
    isolated_tmp = tmp_path / "apple-books-temp-check"
    isolated_tmp.mkdir()
    monkeypatch.setenv("TMPDIR", str(isolated_tmp))

    ann_bytes, lib_bytes = _build_apple_books_sqlite_pair(
        books=[("asset-1", "Piranesi", "Susanna Clarke")],
        annotations=[("asset-1", "Quote.", "", 0, "Ch 1", 1.0)],
    )

    with TestClient(app) as client:
        for fname, payload in (
            ("AEAnnotation.sqlite", ann_bytes),
            ("BKLibrary.sqlite", lib_bytes),
        ):
            res = client.post(
                "/api/quotes/import/preview",
                headers=headers,
                files={"file": (fname, payload, "application/x-sqlite3")},
            )
            assert res.status_code == 400, (fname, res.text)
            detail = res.json()["detail"]
            assert "AEAnnotation" in detail and "BKLibrary" in detail

    assert list(isolated_tmp.iterdir()) == []


def test_multi_file_upload_limits(database) -> None:
    headers = authenticated_headers()
    ann_bytes, lib_bytes = _build_apple_books_sqlite_pair(
        books=[("asset-1", "Piranesi", "Susanna Clarke")],
        annotations=[("asset-1", "Quote.", "", 0, "Ch 1", 1.0)],
    )
    with TestClient(app) as client:
        too_many = client.post(
            "/api/quotes/import/preview",
            headers=headers,
            files=[
                ("files", ("a.sqlite", ann_bytes, "application/x-sqlite3")),
                ("files", ("b.sqlite", lib_bytes, "application/x-sqlite3")),
                ("files", ("c.sqlite", lib_bytes, "application/x-sqlite3")),
            ],
        )
        assert too_many.status_code == 400

    with pytest.raises(ValueError, match="10 MB"):
        parse_quote_import_files(
            [b"a" * (MAX_QUOTE_IMPORT_BYTES // 2 + 1), b"b" * (MAX_QUOTE_IMPORT_BYTES // 2 + 1)]
        )


def test_koreader_json_import_preview_and_commit(database) -> None:
    headers = authenticated_headers()
    piranesi_id = _insert_read("Piranesi", "Susanna Clarke")
    lhod_id = _insert_read("The Left Hand of Darkness", "Ursula K. Le Guin")

    koreader_json = (
        '['
        '{"title":"Piranesi","author":"Susanna Clarke","entries":['
        '{"chapter":"The First Northern Hall","page":19,"text":"The Beauty of the House is immeasurable.","note":".wonder Favorite opening."},'
        '{"chapter":"The Second Hall","text":"The tides obey a calendar of their own.","note":".memory"},'
        '{"chapter":"The Third Hall","page":55,"text":"","note":"Empty bookmark"}'
        ']},'
        '{"title":"The Left Hand of Darkness","author":"Ursula K. Le Guin","entries":['
        '{"chapter":"Chapter 16","page":233,"text":"Light is the left hand of darkness.","note":".poetry Core poem."}'
        ']}'
        ']'
    ).encode("utf-8")

    with TestClient(app) as client:
        preview_res = client.post(
            "/api/quotes/import/preview",
            headers=headers,
            files={"file": ("koreader-highlights.json", koreader_json, "application/json")},
        )
        assert preview_res.status_code == 200, preview_res.text
        preview_body = preview_res.json()
        assert preview_body["source"] == "koreader_json"
        assert preview_body["matched_books"] == 2
        assert preview_body["ready_to_import"] == 3
        assert preview_body["skipped_bookmarks"] == 1
        assert preview_body["items"][0]["location_type"] == "page"
        assert preview_body["items"][0]["location_value"] == "19"
        assert preview_body["items"][0]["tags"] == ["wonder"]
        assert preview_body["items"][0]["note"] == "Favorite opening."
        assert preview_body["items"][1]["location_type"] == "chapter"
        assert preview_body["items"][1]["location_value"] == "The Second Hall"
        assert preview_body["items"][1]["tags"] == ["memory"]

        commit_res = client.post(
            "/api/quotes/import",
            headers=headers,
            files={"file": ("koreader-highlights.json", koreader_json, "application/json")},
        )
        assert commit_res.status_code == 200, commit_res.text
        commit_body = commit_res.json()
        assert commit_body["source"] == "koreader_json"
        assert commit_body["imported"] == 3
        assert commit_body["updated_read_ids"] == sorted([piranesi_id, lhod_id])


def test_koreader_markdown_import_preview_and_commit(database) -> None:
    headers = authenticated_headers()
    piranesi_id = _insert_read("Piranesi", "Susanna Clarke")

    koreader_md = (
        "# Piranesi\n"
        "##### Susanna Clarke\n\n"
        "## The First Northern Hall\n"
        "### Page: 19 @ 2026-01-15 20:30:12\n"
        "The Beauty of the House is immeasurable; its Kindness infinite.\n"
        "> .wonder Opening invocation.\n\n"
        "---\n\n"
        "## The Second Hall\n"
        "> The tides obey a calendar of their own.\n"
        "**Note:** .memory Tidal rhythm.\n"
    ).encode("utf-8")

    with TestClient(app) as client:
        preview_res = client.post(
            "/api/quotes/import/preview",
            headers=headers,
            files={"file": ("Piranesi.md", koreader_md, "text/markdown")},
        )
        assert preview_res.status_code == 200, preview_res.text
        preview_body = preview_res.json()
        assert preview_body["source"] == "koreader_markdown"
        assert preview_body["matched_books"] == 1
        assert preview_body["ready_to_import"] == 2
        assert preview_body["items"][0]["location_type"] == "page"
        assert preview_body["items"][0]["location_value"] == "19"
        assert preview_body["items"][0]["tags"] == ["wonder"]
        assert preview_body["items"][0]["note"] == "Opening invocation."
        assert preview_body["items"][1]["location_type"] == "chapter"
        assert preview_body["items"][1]["location_value"] == "The Second Hall"
        assert preview_body["items"][1]["tags"] == ["memory"]
        assert preview_body["items"][1]["note"] == "Tidal rhythm."

        commit_res = client.post(
            "/api/quotes/import",
            headers=headers,
            files={"file": ("Piranesi.md", koreader_md, "text/markdown")},
        )
        assert commit_res.status_code == 200, commit_res.text
        commit_body = commit_res.json()
        assert commit_body["source"] == "koreader_markdown"
        assert commit_body["imported"] == 2
        assert commit_body["updated_read_ids"] == [piranesi_id]


def test_koreader_markdown_upstream_exporter_layout_preview_commit_and_repeat(
    database,
) -> None:
    """Verify upstream KOReader md.lua layout with styled text, --- note divider, and backlinks."""
    headers = authenticated_headers()
    piranesi_id = _insert_read("Piranesi", "Susanna Clarke")

    koreader_md = (
        "# Piranesi\n"
        "##### Susanna Clarke\n\n"
        "## The First Northern Hall\n"
        "### Page 19 @ 15 January 2026 08:30:12 PM\n"
        "==The Beauty of the House is immeasurable; its Kindness infinite.==\n\n"
        "---\n"
        "Opening invocation of the House.\n\n"
        "[View in book](<file:///mnt/us/documents/Piranesi.epub?pos=/body/DocFragment[3]/body/p[4]>)\n"
        "### Page 24 @ 15 January 2026 08:45:00 PM\n"
        "**_The tides obey a calendar of their own._**\n\n"
        "[View in book](<file:///mnt/us/documents/Piranesi.epub?pos=/body/DocFragment[3]/body/p[12]>)\n"
    ).encode("utf-8")

    # Variant with different exporter formatting wrappers to verify stable deduplication.
    koreader_md_reformatted = (
        "# Piranesi\n"
        "##### Susanna Clarke\n\n"
        "## The First Northern Hall\n"
        "### Page 19 @ 15 January 2026 08:30:12 PM\n"
        "<u>The Beauty of the House is immeasurable; its Kindness infinite.</u>\n\n"
        "---\n"
        "Opening invocation of the House.\n\n"
        "[View in book](<file:///mnt/us/documents/Piranesi.epub?pos=/body/DocFragment[3]/body/p[4]>)\n"
        "### Page 24 @ 15 January 2026 08:45:00 PM\n"
        "~~The tides obey a calendar of their own.~~\n\n"
        "[View in book](<file:///mnt/us/documents/Piranesi.epub?pos=/body/DocFragment[3]/body/p[12]>)\n"
    ).encode("utf-8")

    with TestClient(app) as client:
        preview_res = client.post(
            "/api/quotes/import/preview",
            headers=headers,
            files={"file": ("Piranesi.md", koreader_md, "text/markdown")},
        )
        assert preview_res.status_code == 200, preview_res.text
        preview_body = preview_res.json()
        assert preview_body["source"] == "koreader_markdown"
        assert preview_body["total_entries"] == 2
        assert preview_body["matched_books"] == 1
        assert preview_body["ready_to_import"] == 2
        assert preview_body["duplicates"] == 0
        assert len(preview_body["items"]) == 2
        assert preview_body["items"][0]["quote_text"] == (
            "The Beauty of the House is immeasurable; its Kindness infinite."
        )
        assert preview_body["items"][0]["note"] == "Opening invocation of the House."
        assert preview_body["items"][0]["location_type"] == "page"
        assert preview_body["items"][0]["location_value"] == "19"
        assert preview_body["items"][1]["quote_text"] == (
            "The tides obey a calendar of their own."
        )
        assert preview_body["items"][1]["note"] == ""
        assert preview_body["items"][1]["location_type"] == "page"
        assert preview_body["items"][1]["location_value"] == "24"

        commit_res = client.post(
            "/api/quotes/import",
            headers=headers,
            files={"file": ("Piranesi.md", koreader_md, "text/markdown")},
        )
        assert commit_res.status_code == 200, commit_res.text
        commit_body = commit_res.json()
        assert commit_body["source"] == "koreader_markdown"
        assert commit_body["imported"] == 2
        assert commit_body["duplicates"] == 0
        assert commit_body["updated_read_ids"] == [piranesi_id]

        # Repeat import of the same export is idempotent and preserves quote count, text, and note.
        repeat_preview_res = client.post(
            "/api/quotes/import/preview",
            headers=headers,
            files={"file": ("Piranesi.md", koreader_md, "text/markdown")},
        )
        assert repeat_preview_res.status_code == 200, repeat_preview_res.text
        repeat_preview = repeat_preview_res.json()
        assert repeat_preview["ready_to_import"] == 0
        assert repeat_preview["duplicates"] == 2

        repeat_commit_res = client.post(
            "/api/quotes/import",
            headers=headers,
            files={"file": ("Piranesi.md", koreader_md, "text/markdown")},
        )
        assert repeat_commit_res.status_code == 200, repeat_commit_res.text
        repeat_commit = repeat_commit_res.json()
        assert repeat_commit["imported"] == 0
        assert repeat_commit["duplicates"] == 2
        assert repeat_commit["updated_read_ids"] == []

        # Re-importing with different KOReader exporter formatting wrappers still deduplicates stably.
        reformatted_commit_res = client.post(
            "/api/quotes/import",
            headers=headers,
            files={"file": ("Piranesi.md", koreader_md_reformatted, "text/markdown")},
        )
        assert reformatted_commit_res.status_code == 200, reformatted_commit_res.text
        reformatted_commit = reformatted_commit_res.json()
        assert reformatted_commit["imported"] == 0
        assert reformatted_commit["duplicates"] == 2

    with connect() as con:
        quotes = fetch_book_quotes_map(con, [piranesi_id]).get(piranesi_id, [])
        assert len(quotes) == 2
        by_text = {q["quote_text"]: q for q in quotes}
        assert set(by_text.keys()) == {
            "The Beauty of the House is immeasurable; its Kindness infinite.",
            "The tides obey a calendar of their own.",
        }
        assert (
            by_text["The Beauty of the House is immeasurable; its Kindness infinite."]["note"]
            == "Opening invocation of the House."
        )
        assert by_text["The tides obey a calendar of their own."]["note"] == ""

