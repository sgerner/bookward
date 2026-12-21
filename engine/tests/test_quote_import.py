from __future__ import annotations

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


def _insert_read(title: str, author: str, rating: float | None = 5.0) -> int:
    with transaction() as con:
        cur = con.execute(
            "INSERT INTO reads (title, author, rating, read_at, source) "
            "VALUES (?, ?, ?, ?, ?)",
            (title, author, rating, "2025-05-01", "manual"),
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
