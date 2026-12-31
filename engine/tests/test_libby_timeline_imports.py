"""Unit and integration tests for Libby Timeline CSV and JSON importer."""

from __future__ import annotations

import json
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
from afterword_engine.book_loans import upsert_active_loan
from afterword_engine.config import settings
from afterword_engine.database import (
    GOODREADS_SHELF_SOURCES,
    initialize,
    row,
    rows,
    transaction,
    wake_due_deferrals,
)
from afterword_engine.identity import normalize_key
from afterword_engine.ingestion import _detect_csv_source, import_csv, preview_csv
from afterword_engine.main import _SHELF_SOURCE_LABELS, app


@pytest.fixture(autouse=True)
def pinned_today(monkeypatch):
    # Loans lapse after their period, so the fixtures need a fixed "today".
    monkeypatch.setattr(libby_timeline, "_today", lambda: date(2026, 2, 20))


@pytest.fixture()
def database(tmp_path: Path, monkeypatch):
    db_path = tmp_path / "libby_test.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)
    profiles.initialize_auth()
    return str(db_path)


def test_libby_csv_detection_and_preview_counts(database):
    csv_payload = (
        "cover,title,author,publisher,isbn,timestamp,activity,details,library,format\n"
        ",The Left Hand of Darkness,Ursula K. Le Guin,Ace,9780441478125,2026-01-10 10:00:00,Borrowed,,Seattle Public Library,ebook\n"
        ",The Left Hand of Darkness,Ursula K. Le Guin,Ace,9780441478125,2026-01-20 12:00:00,Renewed,,Seattle Public Library,ebook\n"
        ",The Left Hand of Darkness,Ursula K. Le Guin,Ace,9780441478125,2026-01-28 09:15:00,Returned,,Seattle Public Library,ebook\n"
        ",Piranesi,Susanna Clarke,Bloomsbury,9781635575637,2026-02-05 14:30:00,Borrowed,,Brooklyn Public Library,audiobook\n"
        ",The Dispossessed,Ursula K. Le Guin,Harper,9780061054884,2026-02-08 08:00:00,Placed on hold,,Seattle Public Library,ebook\n"
        ",,Missing Title Author,Pub,,2026-02-09 08:00:00,Borrowed,,Seattle Public Library,ebook\n"
        ",Sampled Book,Some Author,Pub,,2026-02-10 08:00:00,Sampled,,Seattle Public Library,ebook\n"
        ",Bad Date Book,Some Author,Pub,,not-a-date,Borrowed,,Seattle Public Library,ebook\n"
    ).encode("utf-8")

    assert _detect_csv_source(
        ["cover", "title", "author", "publisher", "isbn", "timestamp", "activity", "details", "library", "format"]
    ) == "libby_timeline"

    preview = preview_csv(csv_payload)
    assert preview["source"] == "libby_timeline"
    assert preview["total_rows"] == 8
    assert preview["ready_to_import"] == 0
    assert preview["shelves"] == {
        "to-read": 1,
        "currently-reading": 1,
        "did-not-finish": 0,
    }
    assert preview["shelf_items"] == 2
    assert preview["active_loans"] == 1
    assert preview["active_holds"] == 1
    assert preview["duplicates_merged"] == 2
    assert preview["skipped"] == 4
    reasons = [entry["reason"] for entry in preview["skip_reasons"]]
    assert "Missing title" in reasons
    assert any("Unsupported activity type" in reason for reason in reasons)
    assert "Malformed timestamp" in reasons
    assert libby_timeline.LIBBY_RETURNED_SKIP_REASON in reasons
    assert preview["items"] == []


def test_libby_json_detection_and_preview_endpoint(database):
    json_payload = json.dumps(
        {
            "version": 1,
            "timeline": [
                {
                    "title": {"text": "Station Eleven", "url": "https://libbyapp.com/open/loan/1"},
                    "author": "Emily St. John Mandel",
                    "publisher": "Knopf",
                    "isbn": "9780385353304",
                    "timestamp": 1767571200000,  # 2026-01-05T00:00:00Z
                    "activity": "Borrowed",
                    "library": {"text": "King County Library System", "key": "kcls"},
                    "cover": {"format": "audiobook"},
                },
                {
                    "title": {"text": "Station Eleven"},
                    "author": "Emily St. John Mandel",
                    "timestamp": 1768867200000,  # 2026-01-20T00:00:00Z
                    "activity": "Returned",
                    "library": {"text": "King County Library System"},
                },
                {
                    "title": {"text": "A Memory Called Empire"},
                    "author": "Arkady Martine",
                    "isbn": "9781250186430",
                    "timestamp": "February 12, 2026 2:15 PM",
                    "activity": "Placed on hold",
                    "library": {"text": "Seattle Public Library"},
                    "format": "ebook",
                },
            ],
        }
    ).encode("utf-8")

    with TestClient(app) as client:
        headers = authenticated_headers()
        res = client.post(
            "/api/import/csv/preview",
            files={"file": ("libbytimeline-activities.json", json_payload, "application/json")},
            headers=headers,
        )
        assert res.status_code == 200
        body = res.json()
        assert body["source"] == "libby_timeline"
        assert body["ready_to_import"] == 0
        assert body["shelf_items"] == 1
        assert body["active_loans"] == 0
        assert body["active_holds"] == 1
        assert body["duplicates_merged"] == 1
        assert body["skipped"] == 1
        assert body["skip_reasons"][0]["title"] == "Station Eleven"
        assert body["skip_reasons"][0]["reason"] == libby_timeline.LIBBY_RETURNED_SKIP_REASON


def test_libby_commit_persists_reads_shelves_loans_and_holds_atomically(database):
    # Out-of-order chronological events to verify chronological folding.
    csv_payload = (
        "title,author,publisher,isbn,timestamp,activity,library,format\n"
        "The Left Hand of Darkness,Ursula K. Le Guin,Ace,9780441478125,2026-01-28,Returned,Seattle Public Library,ebook\n"
        "The Left Hand of Darkness,Ursula K. Le Guin,Ace,9780441478125,2026-01-10,Borrowed,Seattle Public Library,ebook\n"
        "The Left Hand of Darkness,Ursula K. Le Guin,Ace,9780441478125,2026-01-20,Renewed,Seattle Public Library,ebook\n"
        "Piranesi,Susanna Clarke,Bloomsbury,9781635575637,2026-02-05,Borrowed,Brooklyn Public Library,audiobook\n"
        "The Dispossessed,Ursula K. Le Guin,Harper,9780061054884,2026-02-08,Placed on hold,Seattle Public Library,ebook\n"
    ).encode("utf-8")

    result = import_csv(csv_payload, include_shelves=True, include_diagnostics=True)
    assert result["source"] == "libby_timeline"
    assert result["imported"] == 0
    assert result["shelves"] == {
        "to-read": 1,
        "currently-reading": 1,
        "did-not-finish": 0,
    }
    assert result["active_loans"] == 1
    assert result["active_holds"] == 1
    assert result["duplicates_merged"] == 2

    assert rows("SELECT * FROM reads") == []
    assert rows("SELECT * FROM read_completions") == []

    shelf_items = rows(
        "SELECT shelf, source, title FROM goodreads_shelf_items ORDER BY shelf, title"
    )
    assert shelf_items == [
        {"shelf": "currently-reading", "source": "libby_timeline", "title": "Piranesi"},
        {"shelf": "to-read", "source": "libby_timeline", "title": "The Dispossessed"},
    ]

    active_loans = rows(
        "SELECT c.title, bl.direction, bl.counterparty, bl.loaned_at, bl.returned_at, bl.hold_status "
        "FROM book_loans bl JOIN candidates c ON c.id = bl.candidate_id "
        "WHERE bl.returned_at IS NULL ORDER BY c.title"
    )
    assert active_loans == [
        {
            "title": "Piranesi",
            "direction": "borrowed",
            "counterparty": "Libby (Brooklyn Public Library)",
            "loaned_at": "2026-02-05",
            "returned_at": None,
            "hold_status": None,
        },
        {
            "title": "The Dispossessed",
            "direction": "hold",
            "counterparty": "Libby (Seattle Public Library)",
            "loaned_at": "2026-02-08",
            "returned_at": None,
            "hold_status": "waiting",
        },
    ]


def test_libby_reimport_returns_prior_loan_and_preserves_user_ratings_reviews_and_notes(database):
    initial_csv = (
        "title,author,isbn,timestamp,activity,library,format\n"
        "The Left Hand of Darkness,Ursula K. Le Guin,9780441478125,2026-01-10,Borrowed,Seattle Public Library,ebook\n"
        "The Left Hand of Darkness,Ursula K. Le Guin,9780441478125,2026-01-28,Returned,Seattle Public Library,ebook\n"
        "Piranesi,Susanna Clarke,9781635575637,2026-02-05,Borrowed,Brooklyn Public Library,audiobook\n"
        "The Dispossessed,Ursula K. Le Guin,9780061054884,2026-02-08,Placed on hold,Seattle Public Library,ebook\n"
    ).encode("utf-8")
    import_csv(initial_csv, include_shelves=True)

    # The user already has this book, and adds a note to the hold.
    with transaction() as con:
        read_id = con.execute(
            "INSERT INTO reads(title,author,isbn,rating,review,read_at,source) VALUES("
            "'The Left Hand of Darkness','Ursula K. Le Guin','9780441478125',5.0,"
            "'Unforgettable winter world','2020-03-01','manual')"
        ).lastrowid
        con.execute(
            "INSERT INTO read_completions(read_id,read_at,rating,source) "
            "VALUES(?,'2020-03-01',5.0,'manual')",
            (read_id,),
        )
        con.execute(
            "UPDATE book_loans SET note='Deliver after vacation' "
            "WHERE direction='hold' AND returned_at IS NULL"
        )
    reads_before = rows("SELECT * FROM reads")
    completions_before = rows("SELECT * FROM read_completions")

    # Updated export: Piranesi is now returned; The Dispossessed is still on hold.
    updated_csv = (
        "title,author,isbn,timestamp,activity,library,format\n"
        "The Left Hand of Darkness,Ursula K. Le Guin,9780441478125,2026-01-10,Borrowed,Seattle Public Library,ebook\n"
        "The Left Hand of Darkness,Ursula K. Le Guin,9780441478125,2026-01-28,Returned,Seattle Public Library,ebook\n"
        "Piranesi,Susanna Clarke,9781635575637,2026-02-05,Borrowed,Brooklyn Public Library,audiobook\n"
        "Piranesi,Susanna Clarke,9781635575637,2026-02-19,Returned,Brooklyn Public Library,audiobook\n"
        "The Dispossessed,Ursula K. Le Guin,9780061054884,2026-02-08,Placed on hold,Seattle Public Library,ebook\n"
    ).encode("utf-8")

    reimport = import_csv(updated_csv, include_shelves=True, include_diagnostics=True)
    assert reimport["imported"] == 0
    assert reimport["active_loans"] == 0
    assert reimport["active_holds"] == 1

    # Returns change nothing in reading history, and Piranesi's loan is closed.
    assert rows("SELECT * FROM reads") == reads_before
    assert rows("SELECT * FROM read_completions") == completions_before

    piranesi_loans = rows(
        "SELECT bl.direction, bl.returned_at "
        "FROM book_loans bl JOIN candidates c ON c.id = bl.candidate_id "
        "WHERE c.title='Piranesi'"
    )
    assert piranesi_loans == [{"direction": "borrowed", "returned_at": "2026-02-19"}]

    # The Dispossessed hold remains active and keeps the user's manual loan note.
    hold_loans = rows(
        "SELECT c.title, bl.direction, bl.hold_status, bl.note, bl.returned_at "
        "FROM book_loans bl JOIN candidates c ON c.id = bl.candidate_id "
        "WHERE c.title='The Dispossessed'"
    )
    assert hold_loans == [
        {
            "title": "The Dispossessed",
            "direction": "hold",
            "hold_status": "waiting",
            "note": "Deliver after vacation",
            "returned_at": None,
        }
    ]


def test_generic_csv_library_column_populates_acquisition_source(database):
    generic_csv = (
        "Title,Author,Rating,Status,Date Read,Library\n"
        "A Wizard of Earthsea,Ursula K. Le Guin,5,read,2026-03-01,Seattle Public Library\n"
    ).encode("utf-8")

    result = import_csv(generic_csv)
    assert result["source"] == "custom_csv"
    assert result["imported"] == 1
    assert row(
        "SELECT title, acquisition_source FROM reads WHERE title='A Wizard of Earthsea'"
    ) == {
        "title": "A Wizard of Earthsea",
        "acquisition_source": "Seattle Public Library",
    }


def test_libby_source_registered_across_engine_registries():
    assert _SHELF_SOURCE_LABELS["libby_timeline"] == "Libby"
    assert "libby_timeline" in GOODREADS_SHELF_SOURCES
    assert "libby_timeline" in learning.HISTORICAL_READ_SOURCES
    assert "libby_timeline" in evaluation.HISTORICAL_READ_SOURCES
    assert scoring.SHELF_SOURCE_TO_PROVIDER["libby_timeline"] == "libby"
    assert shelf_evidence_index.shelf_provider_for_source("libby_timeline") == "libby"


RAW_HEADER = "cover,title,author,publisher,isbn,timestamp,activity,details,library\n"


def test_libby_lapsed_loans_spreadsheet_dates_and_magazines(database):
    preview = preview_csv(
        (
            RAW_HEADER
            + ",Lapsed,A,P,,2025-01-01T00:00:00Z,Borrowed,21 days,Lib\n"
            + ",Resaved,A,P,,10/01/25 10:00,Returned,,Lib\n"
        ).encode()
    )
    assert [entry["reason"] for entry in preview["skip_reasons"]] == [
        libby_timeline.LIBBY_RETURNED_SKIP_REASON
    ] * 2
    assert preview["ready_to_import"] == 0
    assert preview["active_loans"] == 0
    assert preview["shelves"]["currently-reading"] == 0

    magazine = {
        "title": {"text": "Weekly"},
        "activity": "Borrowed",
        "timestamp": 1771500000000,
        "cover": {"format": "magazine"},
    }
    assert preview_csv(json.dumps({"timeline": [magazine]}).encode())["shelf_items"] == 0


def test_libby_import_leaves_manual_loans_alone(database):
    with transaction() as con:
        read_id = con.execute(
            "INSERT INTO reads(title,author,source) VALUES('Mine','A','manual')"
        ).lastrowid
        upsert_active_loan(
            con, read_id=read_id, direction="lent", counterparty="Bob", loaned_at="2025-01-01"
        )
    for events in (
        ",Mine,A,P,,2026-02-19T00:00:00Z,Borrowed,21 days,Lib\n",
        ",Mine,A,P,,2026-02-19T00:00:00Z,Returned,,Lib\n",
    ):
        import_csv((RAW_HEADER + events).encode(), include_shelves=True)
    assert rows("SELECT direction, counterparty, returned_at FROM book_loans") == [
        {"direction": "lent", "counterparty": "Bob", "returned_at": None}
    ]


def test_libby_detection_needs_a_library_column_and_deep_json_is_rejected(database):
    assert _detect_csv_source(["title", "author", "activity", "date"]) != "libby_timeline"
    with pytest.raises(ValueError):
        preview_csv(b"[" * 100_000)


def test_libby_returns_only_import_closes_loans_without_creating_reads(database):
    borrowed = RAW_HEADER + ",Kept,A,P,,2026-02-19T00:00:00Z,Borrowed,21 days,Lib\n"
    import_csv(borrowed.encode(), include_shelves=True)

    returns = (
        RAW_HEADER
        + ",Kept,A,P,,2026-02-20T00:00:00Z,Returned,,Lib\n"
        + ",Unseen,A,P,,2026-02-20T00:00:00Z,Returned,,Lib\n"
    ).encode()
    with TestClient(app) as client:
        response = client.post(
            "/api/import/csv",
            files={"file": ("libbytimeline.csv", returns, "text/csv")},
            headers=authenticated_headers(),
        )
    assert response.status_code == 200
    assert response.json()["imported"] == 0
    assert response.json()["skipped"] == 2
    assert rows("SELECT * FROM reads") == []
    assert rows("SELECT * FROM read_completions") == []
    assert rows("SELECT * FROM goodreads_shelf_items") == []
    assert rows("SELECT title FROM candidates") == [{"title": "Kept"}]
    assert rows("SELECT returned_at FROM book_loans") == [{"returned_at": "2026-02-20"}]


def test_libby_multi_library_active_borrow_survives_other_library_cancel_return_and_lapse(database):
    from afterword_engine.quality import suppressed_shelf_identity_index

    # Fresh import: active Seattle borrow + later King County hold cancellation.
    fresh_csv = (
        "title,author,isbn,timestamp,activity,details,library,format\n"
        "Piranesi,Susanna Clarke,9781635575637,2026-02-05,Borrowed,21 days,Seattle Public Library,ebook\n"
        "Piranesi,Susanna Clarke,9781635575637,2026-02-06,Placed on hold,,King County Library System,ebook\n"
        "Piranesi,Susanna Clarke,9781635575637,2026-02-15,Canceled hold,,King County Library System,ebook\n"
    ).encode("utf-8")

    fresh = import_csv(fresh_csv, include_shelves=True, include_diagnostics=True)
    assert fresh["active_loans"] == 1
    assert fresh["active_holds"] == 0
    assert fresh["shelves"]["currently-reading"] == 1
    assert rows("SELECT shelf, title FROM goodreads_shelf_items") == [
        {"shelf": "currently-reading", "title": "Piranesi"}
    ]
    assert rows("SELECT direction, counterparty, loaned_at, returned_at FROM book_loans") == [
        {
            "direction": "borrowed",
            "counterparty": "Libby (Seattle Public Library)",
            "loaned_at": "2026-02-05",
            "returned_at": None,
        }
    ]
    piranesi_item = {
        "title": "Piranesi",
        "author": "Susanna Clarke",
        "isbn": "9781635575637",
    }
    assert suppressed_shelf_identity_index().matches(piranesi_item)

    # Re-import with later return at another library AND a lapsed borrow at a third library.
    reimport_csv = (
        "title,author,isbn,timestamp,activity,details,library,format\n"
        "Piranesi,Susanna Clarke,9781635575637,2026-02-05,Borrowed,21 days,Seattle Public Library,ebook\n"
        "Piranesi,Susanna Clarke,9781635575637,2026-02-16,Borrowed,21 days,King County Library System,audiobook\n"
        "Piranesi,Susanna Clarke,9781635575637,2026-02-19,Returned,,King County Library System,audiobook\n"
        "Piranesi,Susanna Clarke,9781635575637,2026-01-10,Borrowed,14 days,Brooklyn Public Library,ebook\n"
    ).encode("utf-8")

    reimport = import_csv(reimport_csv, include_shelves=True, include_diagnostics=True)
    assert reimport["active_loans"] == 1
    assert reimport["active_holds"] == 0
    assert reimport["shelves"]["currently-reading"] == 1
    assert rows("SELECT shelf, title FROM goodreads_shelf_items") == [
        {"shelf": "currently-reading", "title": "Piranesi"}
    ]
    assert rows("SELECT direction, counterparty, loaned_at, returned_at FROM book_loans") == [
        {
            "direction": "borrowed",
            "counterparty": "Libby (Seattle Public Library)",
            "loaned_at": "2026-02-05",
            "returned_at": None,
        }
    ]
    assert suppressed_shelf_identity_index().matches(piranesi_item)


def test_libby_multi_library_precedence_and_concurrent_loans(database):
    csv_payload = (
        "title,author,isbn,timestamp,activity,details,library,format\n"
        # Active hold at Seattle survives later canceled hold at King County.
        "The Dispossessed,Ursula K. Le Guin,9780061054884,2026-02-08,Placed on hold,,Seattle Public Library,ebook\n"
        "The Dispossessed,Ursula K. Le Guin,9780061054884,2026-02-12,Canceled hold,,King County Library System,ebook\n"
        # Active loan at Seattle takes precedence over a later active hold at King County.
        "Piranesi,Susanna Clarke,9781635575637,2026-02-05,Borrowed,21 days,Seattle Public Library,ebook\n"
        "Piranesi,Susanna Clarke,9781635575637,2026-02-18,Placed on hold,,King County Library System,audiobook\n"
        # Concurrent active loans pick the most recently active library (Seattle renewed Feb 19 vs Brooklyn borrowed Feb 14).
        "Station Eleven,Emily St. John Mandel,9780385353304,2026-02-02,Borrowed,21 days,Seattle Public Library,ebook\n"
        "Station Eleven,Emily St. John Mandel,9780385353304,2026-02-14,Borrowed,21 days,Brooklyn Public Library,audiobook\n"
        "Station Eleven,Emily St. John Mandel,9780385353304,2026-02-19,Renewed,21 days,Seattle Public Library,ebook\n"
    ).encode("utf-8")

    result = import_csv(csv_payload, include_shelves=True, include_diagnostics=True)
    assert result["active_loans"] == 2
    assert result["active_holds"] == 1
    assert result["shelves"] == {
        "to-read": 1,
        "currently-reading": 2,
        "did-not-finish": 0,
    }

    loans = rows(
        "SELECT c.title, c.acquisition_source, bl.direction, bl.counterparty, bl.loaned_at, bl.hold_status, bl.returned_at "
        "FROM book_loans bl JOIN candidates c ON c.id = bl.candidate_id "
        "ORDER BY c.title"
    )
    assert loans == [
        {
            "title": "Piranesi",
            "acquisition_source": "Libby (Seattle Public Library)",
            "direction": "borrowed",
            "counterparty": "Libby (Seattle Public Library)",
            "loaned_at": "2026-02-05",
            "hold_status": None,
            "returned_at": None,
        },
        {
            "title": "Station Eleven",
            "acquisition_source": "Libby (Seattle Public Library)",
            "direction": "borrowed",
            "counterparty": "Libby (Seattle Public Library)",
            "loaned_at": "2026-02-02",
            "hold_status": None,
            "returned_at": None,
        },
        {
            "title": "The Dispossessed",
            "acquisition_source": "Libby (Seattle Public Library)",
            "direction": "hold",
            "counterparty": "Libby (Seattle Public Library)",
            "loaned_at": "2026-02-08",
            "hold_status": "waiting",
            "returned_at": None,
        },
    ]


def test_libby_multi_library_all_closed_returns_active_loan(database):
    initial_csv = (
        "title,author,isbn,timestamp,activity,details,library,format\n"
        "Piranesi,Susanna Clarke,9781635575637,2026-02-05,Borrowed,21 days,Seattle Public Library,ebook\n"
        "Piranesi,Susanna Clarke,9781635575637,2026-02-06,Placed on hold,,King County Library System,ebook\n"
    ).encode("utf-8")
    import_csv(initial_csv, include_shelves=True)

    all_closed_csv = (
        "title,author,isbn,timestamp,activity,details,library,format\n"
        "Piranesi,Susanna Clarke,9781635575637,2026-02-05,Borrowed,21 days,Seattle Public Library,ebook\n"
        "Piranesi,Susanna Clarke,9781635575637,2026-02-18,Returned,,seattle  public library,ebook\n"
        "Piranesi,Susanna Clarke,9781635575637,2026-02-06,Placed on hold,,King County Library System,ebook\n"
        "Piranesi,Susanna Clarke,9781635575637,2026-02-19,Canceled hold,,King County Library System,ebook\n"
    ).encode("utf-8")

    result = import_csv(all_closed_csv, include_shelves=True, include_diagnostics=True)
    assert result["active_loans"] == 0
    assert result["active_holds"] == 0
    assert result["shelves"]["currently-reading"] == 0
    assert result["skipped"] == 1
    assert rows("SELECT counterparty, returned_at FROM book_loans") == [
        {"counterparty": "Libby (Seattle Public Library)", "returned_at": "2026-02-19"}
    ]


def test_libby_partial_single_library_return_isolation_and_generic_wildcard(database):
    # Seed an active loan at Seattle Public Library.
    seattle_borrow = (
        "title,author,isbn,timestamp,activity,details,library,format\n"
        "Piranesi,Susanna Clarke,9781635575637,2026-02-05,Borrowed,21 days,Seattle Public Library,ebook\n"
    ).encode("utf-8")
    import_csv(seattle_borrow, include_shelves=True)

    # A partial export returning/canceling only at King County must NOT close the Seattle loan.
    other_library_return = (
        "title,author,isbn,timestamp,activity,details,library,format\n"
        "Piranesi,Susanna Clarke,9781635575637,2026-02-18,Canceled hold,,King County Library System,ebook\n"
    ).encode("utf-8")
    import_csv(other_library_return, include_shelves=True)
    assert rows("SELECT counterparty, returned_at FROM book_loans") == [
        {"counterparty": "Libby (Seattle Public Library)", "returned_at": None}
    ]

    # A partial export returning at the same library (with mixed case/spacing) closes it.
    matching_return = (
        "title,author,isbn,timestamp,activity,details,library,format\n"
        "Piranesi,Susanna Clarke,9781635575637,2026-02-19,Returned,,SEATTLE   PUBLIC LIBRARY,ebook\n"
    ).encode("utf-8")
    import_csv(matching_return, include_shelves=True)
    assert rows("SELECT counterparty, returned_at FROM book_loans") == [
        {"counterparty": "Libby (Seattle Public Library)", "returned_at": "2026-02-19"}
    ]

    # Generic "Libby" (blank library) acts as a wildcard when closing a named-library loan.
    named_borrow = (
        "title,author,isbn,timestamp,activity,details,library,format\n"
        "Station Eleven,Emily St. John Mandel,9780385353304,2026-02-05,Borrowed,21 days,Seattle Public Library,ebook\n"
    ).encode("utf-8")
    import_csv(named_borrow, include_shelves=True)
    generic_return = (
        "title,author,isbn,timestamp,activity,details,library,format\n"
        "Station Eleven,Emily St. John Mandel,9780385353304,2026-02-19,Returned,,,ebook\n"
    ).encode("utf-8")
    import_csv(generic_return, include_shelves=True)
    assert rows(
        "SELECT bl.counterparty, bl.returned_at FROM book_loans bl "
        "JOIN candidates c ON c.id = bl.candidate_id WHERE c.title = 'Station Eleven'"
    ) == [{"counterparty": "Libby (Seattle Public Library)", "returned_at": "2026-02-19"}]

    # Generic "Libby" stored on an active loan is also closed by a named-library return.
    generic_borrow = (
        "title,author,isbn,timestamp,activity,details,library,format\n"
        "The Dispossessed,Ursula K. Le Guin,9780061054884,2026-02-05,Borrowed,21 days,,ebook\n"
    ).encode("utf-8")
    import_csv(generic_borrow, include_shelves=True)
    named_return = (
        "title,author,isbn,timestamp,activity,details,library,format\n"
        "The Dispossessed,Ursula K. Le Guin,9780061054884,2026-02-19,Returned,,Seattle Public Library,ebook\n"
    ).encode("utf-8")
    import_csv(named_return, include_shelves=True)
    assert rows(
        "SELECT bl.counterparty, bl.returned_at FROM book_loans bl "
        "JOIN candidates c ON c.id = bl.candidate_id WHERE c.title = 'The Dispossessed'"
    ) == [{"counterparty": "Libby", "returned_at": "2026-02-19"}]
def test_libby_import_preserves_manual_loan_on_saved_sibling_over_hidden_duplicate(database):
    with transaction() as con:
        hidden_id = con.execute(
            "INSERT INTO candidates(title,author,status,isbn13,normalized_key) "
            "VALUES('Piranesi','Susanna Clarke','hidden','9781635575637',?)",
            (normalize_key("Piranesi", "Susanna Clarke"),),
        ).lastrowid
        saved_id = con.execute(
            "INSERT INTO candidates(title,author,status,isbn13,normalized_key) "
            "VALUES('Piranesi: A Novel','Susanna Clarke','saved','9781635575637',?)",
            (normalize_key("Piranesi: A Novel", "Susanna Clarke"),),
        ).lastrowid
        upsert_active_loan(
            con,
            candidate_id=saved_id,
            direction="borrowed",
            counterparty="Alice",
            loaned_at="2026-01-15",
            note="Return after book club",
        )

    csv_payload = (
        "title,author,isbn,timestamp,activity,library,format\n"
        "Piranesi,Susanna Clarke,9781635575637,2026-02-05,Borrowed,Brooklyn Public Library,audiobook\n"
    ).encode("utf-8")
    import_csv(csv_payload, include_shelves=True)

    assert rows(
        "SELECT candidate_id, direction, counterparty, loaned_at, returned_at, note "
        "FROM book_loans ORDER BY id"
    ) == [
        {
            "candidate_id": saved_id,
            "direction": "borrowed",
            "counterparty": "Alice",
            "loaned_at": "2026-01-15",
            "returned_at": None,
            "note": "Return after book club",
        }
    ]
    assert rows("SELECT id FROM book_loans WHERE candidate_id=?", (hidden_id,)) == []


def test_libby_import_prefers_saved_candidate_over_hidden_duplicate(database):
    with transaction() as con:
        hidden_id = con.execute(
            "INSERT INTO candidates(title,author,status,isbn13,normalized_key) "
            "VALUES('Piranesi','Susanna Clarke','hidden','9781635575637',?)",
            (normalize_key("Piranesi", "Susanna Clarke"),),
        ).lastrowid
        saved_id = con.execute(
            "INSERT INTO candidates(title,author,status,isbn13,normalized_key) "
            "VALUES('Piranesi: A Novel','Susanna Clarke','saved','9781635575637',?)",
            (normalize_key("Piranesi: A Novel", "Susanna Clarke"),),
        ).lastrowid

    csv_payload = (
        "title,author,isbn,timestamp,activity,library,format\n"
        "Piranesi,Susanna Clarke,9781635575637,2026-02-05,Borrowed,Brooklyn Public Library,audiobook\n"
    ).encode("utf-8")
    import_csv(csv_payload, include_shelves=True)

    assert rows(
        "SELECT candidate_id, direction, counterparty, loaned_at, returned_at "
        "FROM book_loans ORDER BY id"
    ) == [
        {
            "candidate_id": saved_id,
            "direction": "borrowed",
            "counterparty": "Libby (Brooklyn Public Library)",
            "loaned_at": "2026-02-05",
            "returned_at": None,
        }
    ]
    assert rows("SELECT id FROM book_loans WHERE candidate_id=?", (hidden_id,)) == []


def test_libby_import_promotes_recommended_candidate_before_reconciliation(database):
    with transaction() as con:
        rec_id = con.execute(
            "INSERT INTO candidates(title,author,status,isbn13,normalized_key) "
            "VALUES('The Dispossessed','Ursula K. Le Guin','recommended','9780061054884',?)",
            (normalize_key("The Dispossessed", "Ursula K. Le Guin"),),
        ).lastrowid
        con.execute(
            "INSERT OR REPLACE INTO candidate_quality(candidate_id,quality_status,quality_score,flags_json) "
            "VALUES(?,'accepted',0.9,'[]')",
            (rec_id,),
        )

    csv_payload = (
        "title,author,isbn,timestamp,activity,library,format\n"
        "The Dispossessed,Ursula K. Le Guin,9780061054884,2026-02-08,Borrowed,Seattle Public Library,ebook\n"
    ).encode("utf-8")
    import_csv(csv_payload, include_shelves=True)

    assert row("SELECT id, status FROM candidates WHERE id=?", (rec_id,)) == {
        "id": rec_id,
        "status": "saved",
    }
    assert rows(
        "SELECT candidate_id, direction, counterparty, loaned_at, returned_at "
        "FROM book_loans ORDER BY id"
    ) == [
        {
            "candidate_id": rec_id,
            "direction": "borrowed",
            "counterparty": "Libby (Seattle Public Library)",
            "loaned_at": "2026-02-08",
            "returned_at": None,
        }
    ]


def test_libby_return_and_reattach_close_sibling_candidate_libby_loans(database):
    with transaction() as con:
        hidden_id = con.execute(
            "INSERT INTO candidates(title,author,status,isbn13,normalized_key) "
            "VALUES('Piranesi','Susanna Clarke','hidden','9781635575637',?)",
            (normalize_key("Piranesi", "Susanna Clarke"),),
        ).lastrowid
        saved_id = con.execute(
            "INSERT INTO candidates(title,author,status,isbn13,normalized_key) "
            "VALUES('Piranesi: A Novel','Susanna Clarke','saved','9781635575637',?)",
            (normalize_key("Piranesi: A Novel", "Susanna Clarke"),),
        ).lastrowid
        upsert_active_loan(
            con,
            candidate_id=hidden_id,
            direction="borrowed",
            counterparty="Libby (Brooklyn Public Library)",
            loaned_at="2026-02-01",
            note="Listen on commute",
        )

    # Re-importing an active borrow migrates the active Libby loan to the saved candidate,
    # closes the hidden sibling loan, and preserves the user's note.
    borrow_csv = (
        "title,author,isbn,timestamp,activity,library,format\n"
        "Piranesi,Susanna Clarke,9781635575637,2026-02-05,Borrowed,Brooklyn Public Library,audiobook\n"
    ).encode("utf-8")
    import_csv(borrow_csv, include_shelves=True)

    assert rows(
        "SELECT candidate_id, returned_at, note FROM book_loans ORDER BY id"
    ) == [
        {"candidate_id": hidden_id, "returned_at": "2026-02-05", "note": "Listen on commute"},
        {"candidate_id": saved_id, "returned_at": None, "note": "Listen on commute"},
    ]

    # Put an active Libby loan back on the hidden sibling to verify Libby return closes sibling rows.
    with transaction() as con:
        con.execute("UPDATE book_loans SET returned_at='2026-02-06' WHERE candidate_id=?", (saved_id,))
        upsert_active_loan(
            con,
            candidate_id=hidden_id,
            direction="borrowed",
            counterparty="Libby (Brooklyn Public Library)",
            loaned_at="2026-02-07",
        )

    return_csv = (
        "title,author,isbn,timestamp,activity,library,format\n"
        "Piranesi,Susanna Clarke,9781635575637,2026-02-19,Returned,Brooklyn Public Library,audiobook\n"
    ).encode("utf-8")
    import_csv(return_csv, include_shelves=True)

    assert rows("SELECT id FROM book_loans WHERE returned_at IS NULL") == []
    assert row(
        "SELECT returned_at FROM book_loans WHERE candidate_id=? ORDER BY id DESC LIMIT 1",
        (hidden_id,),
    ) == {"returned_at": "2026-02-19"}


def test_libby_fallback_handles_hidden_and_dismissed_candidates_safely(database):
    with transaction() as con:
        # 1) Rejected candidate with different normalized_key -> reused without creating a duplicate.
        rej_other_id = con.execute(
            "INSERT INTO candidates(title,author,status,isbn13,normalized_key) "
            "VALUES('Dune: Deluxe Edition','Frank Herbert','rejected','9780441172719',?)",
            (normalize_key("Dune: Deluxe Edition", "Frank Herbert"),),
        ).lastrowid
        # 2) Non-dismissed hidden candidate with exact normalized_key -> promoted to saved.
        hidden_exact_id = con.execute(
            "INSERT INTO candidates(title,author,status,isbn13,normalized_key) "
            "VALUES('Hyperion','Dan Simmons','hidden','9780553283686',?)",
            (normalize_key("Hyperion", "Dan Simmons"),),
        ).lastrowid
        # 3) User-dismissed hidden candidate with exact normalized_key -> never un-rejected.
        dismissed_hidden_id = con.execute(
            "INSERT INTO candidates(title,author,status,isbn13,normalized_key) "
            "VALUES('Neuromancer','William Gibson','hidden','9780441569595',?)",
            (normalize_key("Neuromancer", "William Gibson"),),
        ).lastrowid
        con.execute(
            "INSERT INTO feedback(candidate_id, action) VALUES(?, 'reject')",
            (dismissed_hidden_id,),
        )
        # 4) Rejected candidate with exact normalized_key -> never un-rejected.
        rejected_exact_id = con.execute(
            "INSERT INTO candidates(title,author,status,isbn13,normalized_key) "
            "VALUES('Snow Crash','Neal Stephenson','rejected','9780553380958',?)",
            (normalize_key("Snow Crash", "Neal Stephenson"),),
        ).lastrowid

    csv_payload = (
        "title,author,isbn,timestamp,activity,library,format\n"
        "Dune,Frank Herbert,9780441172719,2026-02-10,Borrowed,Seattle Public Library,ebook\n"
        "Hyperion,Dan Simmons,9780553283686,2026-02-10,Borrowed,Seattle Public Library,ebook\n"
        "Neuromancer,William Gibson,9780441569595,2026-02-10,Borrowed,Seattle Public Library,ebook\n"
        "Snow Crash,Neal Stephenson,9780553380958,2026-02-10,Borrowed,Seattle Public Library,ebook\n"
    ).encode("utf-8")
    import_csv(csv_payload, include_shelves=True)

    # Dune: rejected sibling stays rejected and is reused without inserting a duplicate saved row.
    assert row("SELECT status FROM candidates WHERE id=?", (rej_other_id,)) == {"status": "rejected"}
    assert (
        row(
            "SELECT id FROM candidates WHERE normalized_key=?",
            (normalize_key("Dune", "Frank Herbert"),),
        )
        is None
    )
    assert rows(
        "SELECT candidate_id FROM book_loans WHERE candidate_id=? AND returned_at IS NULL",
        (rej_other_id,),
    ) == [{"candidate_id": rej_other_id}]

    # Hyperion: non-dismissed hidden candidate is promoted to saved on exact normalized_key collision.
    assert row("SELECT status FROM candidates WHERE id=?", (hidden_exact_id,)) == {"status": "saved"}
    assert rows(
        "SELECT candidate_id FROM book_loans WHERE candidate_id=? AND returned_at IS NULL",
        (hidden_exact_id,),
    ) == [{"candidate_id": hidden_exact_id}]

    # Neuromancer & Snow Crash: user-dismissed / rejected exact-key rows are never un-rejected.
    assert row("SELECT status FROM candidates WHERE id=?", (dismissed_hidden_id,)) == {
        "status": "hidden"
    }
    assert row("SELECT status FROM candidates WHERE id=?", (rejected_exact_id,)) == {
        "status": "rejected"
    }


def test_libby_candidate_ranking_tie_breaks_by_exact_key_then_lowest_id(database):
    with transaction() as con:
        saved_variant_id = con.execute(
            "INSERT INTO candidates(title,author,status,isbn13,normalized_key) "
            "VALUES('Kindred: Graphic Novel','Octavia E. Butler','saved','9780807083697',?)",
            (normalize_key("Kindred: Graphic Novel", "Octavia E. Butler"),),
        ).lastrowid
        imported_exact_id = con.execute(
            "INSERT INTO candidates(title,author,status,isbn13,normalized_key) "
            "VALUES('Kindred','Octavia E. Butler','imported','9780807083697',?)",
            (normalize_key("Kindred", "Octavia E. Butler"),),
        ).lastrowid

    csv_payload = (
        "title,author,isbn,timestamp,activity,library,format\n"
        "Kindred,Octavia E. Butler,9780807083697,2026-02-10,Borrowed,Seattle Public Library,ebook\n"
    ).encode("utf-8")
    import_csv(csv_payload, include_shelves=True)

    assert rows("SELECT candidate_id FROM book_loans WHERE returned_at IS NULL") == [
        {"candidate_id": imported_exact_id}
    ]
    assert rows("SELECT id FROM book_loans WHERE candidate_id=?", (saved_variant_id,)) == []


def test_libby_snoozed_shortlist_variant_reused_before_and_after_wake(database):
    with transaction() as con:
        snoozed_id = con.execute(
            "INSERT INTO candidates("
            "title,author,status,defer_until,defer_return_status,isbn13,normalized_key"
            ") VALUES("
            "'Dune: Deluxe Edition','Frank Herbert','maybe_later','2026-01-01','saved',"
            "'9780441172719',?"
            ")",
            (normalize_key("Dune: Deluxe Edition", "Frank Herbert"),),
        ).lastrowid

    csv_payload = (
        "title,author,isbn,timestamp,activity,library,format\n"
        "Dune,Frank Herbert,9780441172719,2026-02-10,Borrowed,Seattle Public Library,ebook\n"
    ).encode("utf-8")
    import_csv(csv_payload, include_shelves=True)

    # Before wake_due_deferrals: snoozed shortlist row keeps its snooze state and receives the loan.
    assert rows("SELECT id, status, defer_return_status FROM candidates") == [
        {"id": snoozed_id, "status": "maybe_later", "defer_return_status": "saved"}
    ]
    assert rows("SELECT candidate_id FROM book_loans WHERE returned_at IS NULL") == [
        {"candidate_id": snoozed_id}
    ]

    # After wake_due_deferrals: single shortlist row wakes to saved with no duplicate.
    assert wake_due_deferrals() == 1
    assert rows("SELECT id, status, defer_return_status FROM candidates") == [
        {"id": snoozed_id, "status": "saved", "defer_return_status": None}
    ]
    assert rows("SELECT candidate_id FROM book_loans WHERE returned_at IS NULL") == [
        {"candidate_id": snoozed_id}
    ]


def test_libby_reuses_rejected_and_dnf_subtitle_variants_without_duplicates(database):
    with transaction() as con:
        rejected_id = con.execute(
            "INSERT INTO candidates(title,author,status,isbn13,normalized_key) "
            "VALUES('Dune: Deluxe Edition','Frank Herbert','rejected','9780441172719',?)",
            (normalize_key("Dune: Deluxe Edition", "Frank Herbert"),),
        ).lastrowid
        dnf_id = con.execute(
            "INSERT INTO candidates(title,author,status,isbn13,normalized_key) "
            "VALUES('The Left Hand of Darkness: 50th Anniversary Edition',"
            "'Ursula K. Le Guin','dnf','9780441478125',?)",
            (
                normalize_key(
                    "The Left Hand of Darkness: 50th Anniversary Edition",
                    "Ursula K. Le Guin",
                ),
            ),
        ).lastrowid

    csv_payload = (
        "title,author,isbn,timestamp,activity,library,format\n"
        "Dune,Frank Herbert,9780441172719,2026-02-10,Borrowed,Seattle Public Library,ebook\n"
        "The Left Hand of Darkness,Ursula K. Le Guin,9780441478125,2026-02-11,Borrowed,"
        "Seattle Public Library,ebook\n"
    ).encode("utf-8")
    import_csv(csv_payload, include_shelves=True)

    assert rows("SELECT id, status FROM candidates ORDER BY id") == [
        {"id": rejected_id, "status": "rejected"},
        {"id": dnf_id, "status": "dnf"},
    ]
    assert rows(
        "SELECT candidate_id FROM book_loans WHERE returned_at IS NULL ORDER BY candidate_id"
    ) == [
        {"candidate_id": rejected_id},
        {"candidate_id": dnf_id},
    ]


def test_libby_snoozed_shortlist_ranks_ahead_of_recommended_and_hidden_siblings(database):
    with transaction() as con:
        recommended_id = con.execute(
            "INSERT INTO candidates(title,author,status,isbn13,normalized_key) "
            "VALUES('Piranesi','Susanna Clarke','recommended','9781635575637',?)",
            (normalize_key("Piranesi", "Susanna Clarke"),),
        ).lastrowid
        hidden_id = con.execute(
            "INSERT INTO candidates(title,author,status,isbn13,normalized_key) "
            "VALUES('Piranesi: Collector Edition','Susanna Clarke','hidden','9781635575637',?)",
            (normalize_key("Piranesi: Collector Edition", "Susanna Clarke"),),
        ).lastrowid
        snoozed_id = con.execute(
            "INSERT INTO candidates("
            "title,author,status,defer_until,defer_return_status,isbn13,normalized_key"
            ") VALUES("
            "'Piranesi: Hardcover Edition','Susanna Clarke','maybe_later','2026-04-01','saved',"
            "'9781635575637',?"
            ")",
            (normalize_key("Piranesi: Hardcover Edition", "Susanna Clarke"),),
        ).lastrowid

        # Active saved row still outranks a snoozed shortlist sibling and closes stale loans on it.
        active_saved_id = con.execute(
            "INSERT INTO candidates(title,author,status,isbn13,normalized_key) "
            "VALUES('Hyperion: Special Edition','Dan Simmons','saved','9780553283686',?)",
            (normalize_key("Hyperion: Special Edition", "Dan Simmons"),),
        ).lastrowid
        snoozed_hyperion_id = con.execute(
            "INSERT INTO candidates("
            "title,author,status,defer_until,defer_return_status,isbn13,normalized_key"
            ") VALUES("
            "'Hyperion','Dan Simmons','maybe_later','2026-04-01','saved','9780553283686',?"
            ")",
            (normalize_key("Hyperion", "Dan Simmons"),),
        ).lastrowid
        upsert_active_loan(
            con,
            candidate_id=snoozed_hyperion_id,
            direction="borrowed",
            counterparty="Libby (Seattle Public Library)",
            loaned_at="2026-02-01",
        )

        # Verify ranking puts snoozed shortlist ahead of recommended and hidden,
        # and active saved ahead of snoozed shortlist.
        piranesi_matches = libby_timeline._find_matching_candidates(
            con, title="Piranesi", author="Susanna Clarke", isbn="9781635575637"
        )
        assert [match["id"] for match in piranesi_matches] == [
            snoozed_id,
            recommended_id,
            hidden_id,
        ]
        hyperion_matches = libby_timeline._find_matching_candidates(
            con, title="Hyperion", author="Dan Simmons", isbn="9780553283686"
        )
        assert [match["id"] for match in hyperion_matches] == [
            active_saved_id,
            snoozed_hyperion_id,
        ]

    csv_payload = (
        "title,author,isbn,timestamp,activity,library,format\n"
        "Piranesi,Susanna Clarke,9781635575637,2026-02-10,Borrowed,Seattle Public Library,ebook\n"
        "Hyperion,Dan Simmons,9780553283686,2026-02-10,Borrowed,Seattle Public Library,ebook\n"
    ).encode("utf-8")
    import_csv(csv_payload, include_shelves=True)

    # Snoozed shortlist row keeps its snooze state; neither recommended nor hidden sibling is promoted.
    assert rows(
        "SELECT id, status, defer_return_status FROM candidates WHERE id IN (?, ?, ?) ORDER BY id",
        (recommended_id, hidden_id, snoozed_id),
    ) == [
        {"id": recommended_id, "status": "hidden", "defer_return_status": None},
        {"id": hidden_id, "status": "hidden", "defer_return_status": None},
        {"id": snoozed_id, "status": "maybe_later", "defer_return_status": "saved"},
    ]
    assert rows("SELECT id FROM candidates WHERE author='Susanna Clarke'") == [
        {"id": recommended_id},
        {"id": hidden_id},
        {"id": snoozed_id},
    ]
    assert rows(
        "SELECT candidate_id FROM book_loans "
        "WHERE candidate_id IN (?, ?, ?) AND returned_at IS NULL",
        (recommended_id, hidden_id, snoozed_id),
    ) == [{"candidate_id": snoozed_id}]

    assert rows(
        "SELECT candidate_id FROM book_loans "
        "WHERE candidate_id IN (?, ?) AND returned_at IS NULL",
        (active_saved_id, snoozed_hyperion_id),
    ) == [{"candidate_id": active_saved_id}]
    assert row(
        "SELECT returned_at FROM book_loans WHERE candidate_id=? ORDER BY id DESC LIMIT 1",
        (snoozed_hyperion_id,),
    ) == {"returned_at": "2026-02-10"}


def test_libby_pre_migration_schema_without_defer_return_status():
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    try:
        con.executescript(
            """
            CREATE TABLE reads (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                author TEXT NOT NULL,
                isbn TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE candidates (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                author TEXT NOT NULL,
                isbn13 TEXT NOT NULL DEFAULT '',
                isbn10 TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'new',
                normalized_key TEXT NOT NULL DEFAULT '',
                updated_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE book_loans (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                candidate_id INTEGER,
                read_id INTEGER,
                direction TEXT NOT NULL,
                counterparty TEXT NOT NULL DEFAULT '',
                loaned_at TEXT,
                due_at TEXT,
                returned_at TEXT,
                note TEXT NOT NULL DEFAULT '',
                hold_status TEXT,
                queue_position INTEGER,
                estimated_wait_days INTEGER,
                pickup_expires_at TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            """
        )
        candidate_id = con.execute(
            "INSERT INTO candidates(title,author,status,isbn13,normalized_key) "
            "VALUES('Dune: Deluxe Edition','Frank Herbert','maybe_later','9780441172719',?)",
            (normalize_key("Dune: Deluxe Edition", "Frank Herbert"),),
        ).lastrowid

        matches = libby_timeline._find_matching_candidates(
            con, title="Dune", author="Frank Herbert", isbn="9780441172719"
        )
        assert matches == [
            {
                "id": candidate_id,
                "status": "maybe_later",
                "defer_return_status": None,
                "normalized_key": normalize_key("Dune: Deluxe Edition", "Frank Herbert"),
                "is_exact_key": False,
            }
        ]

        libby_timeline.persist_imported_book_loans(
            con,
            [
                {
                    "action": "upsert",
                    "title": "Dune",
                    "author": "Frank Herbert",
                    "isbn": "9780441172719",
                    "direction": "borrowed",
                    "counterparty": "Libby (Seattle Public Library)",
                    "loaned_at": "2026-02-10",
                }
            ],
        )

        cand_rows = [
            dict(r) for r in con.execute("SELECT id, status FROM candidates ORDER BY id").fetchall()
        ]
        assert cand_rows == [{"id": candidate_id, "status": "maybe_later"}]
        loan_rows = [
            dict(r)
            for r in con.execute(
                "SELECT candidate_id, direction, counterparty, loaned_at "
                "FROM book_loans WHERE returned_at IS NULL"
            ).fetchall()
        ]
        assert loan_rows == [
            {
                "candidate_id": candidate_id,
                "direction": "borrowed",
                "counterparty": "Libby (Seattle Public Library)",
                "loaned_at": "2026-02-10",
            }
        ]
    finally:
        con.close()
