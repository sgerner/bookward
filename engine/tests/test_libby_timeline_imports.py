"""Unit and integration tests for Libby Timeline CSV and JSON importer."""

from __future__ import annotations

import json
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
from afterword_engine.database import GOODREADS_SHELF_SOURCES, initialize, row, rows, transaction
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
