from __future__ import annotations

import csv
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
