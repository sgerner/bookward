"""Tests for stateless CSV import dry-run preview, row diagnostics, and invalid_rating_mode."""

from __future__ import annotations

import asyncio
import io
import threading
from pathlib import Path

from auth_helpers import authenticated_headers
from fastapi.testclient import TestClient
import pytest
from starlette.datastructures import UploadFile

from afterword_engine import ingestion, main, profiles
from afterword_engine.config import settings
from afterword_engine.database import initialize, row, rows
from afterword_engine.main import app
from afterword_engine.tenancy import profile_scope


@pytest.fixture()
def database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    db_path = tmp_path / "test_csv_preview.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    monkeypatch.setattr(settings, "backup_dir", "")
    initialize(seed_demo=False)
    profiles.initialize_auth()
    return db_path


def test_csv_preview_returns_counts_and_diagnostics_without_mutating_db(database: Path):
    csv_payload = (
        "Book Id,Title,Author,ISBN,ISBN13,My Rating,Date Read,Date Added,Exclusive Shelf\n"
        "1,Dune,Frank Herbert,,9780441172719,5,2024/01/10,2024/01/01,read\n"
        "2,Dune,Frank Herbert,,9780441172719,4,2024/01/05,2024/01/01,read\n"
        "3,The Left Hand of Darkness,,9780441478125,,5,2024/02/01,2024/01/15,read\n"
        "4,Neuromancer,William Gibson,,,0,,2024/02/10,not-interested\n"
        "5,Hyperion,Dan Simmons,,,0,,2024/03/01,to-read\n"
        "6,Piranesi,Susanna Clarke,,,0,,2024/03/05,currently-reading\n"
        "7,Foundation,Isaac Asimov,,,six,2024/03/10,2024/03/01,read\n"
    ).encode("utf-8")

    with TestClient(app, headers=authenticated_headers()) as client:
        before_reads = row("SELECT COUNT(*) count FROM reads")["count"]
        before_shelves = row("SELECT COUNT(*) count FROM goodreads_shelf_items")["count"]
        res = client.post(
            "/api/import/csv/preview",
            files={"file": ("goodreads_library_export.csv", csv_payload, "text/csv")},
        )
        after_reads = row("SELECT COUNT(*) count FROM reads")["count"]
        after_shelves = row("SELECT COUNT(*) count FROM goodreads_shelf_items")["count"]

    assert res.status_code == 200, res.text
    body = res.json()
    assert body["source"] == "goodreads_csv"
    assert body["total_rows"] == 7
    assert body["ready_to_import"] == 1
    assert body["shelves"] == {
        "to-read": 1,
        "currently-reading": 1,
        "did-not-finish": 0,
    }
    assert body["shelf_items"] == 2
    assert body["duplicates_merged"] == 1
    assert body["skipped"] == 2
    assert body["invalid_ratings"] == 1
    assert body["importable_invalid_ratings"] == 1
    assert len(body["items"]) == 1
    assert body["items"][0]["title"] == "Dune"
    assert body["truncated_items"] is False

    assert len(body["invalid_rating_rows"]) == 1
    assert body["invalid_rating_rows"][0] == {
        "row_number": 8,
        "title": "Foundation",
        "reason": "Invalid rating 'six'",
        "raw_value": "six",
    }
    assert len(body["skip_reasons"]) == 2
    assert body["skip_reasons"][0]["row_number"] == 4
    assert body["skip_reasons"][0]["reason"] == "Missing author"
    assert body["skip_reasons"][1]["row_number"] == 5
    assert "not-interested" in body["skip_reasons"][1]["reason"]
    assert len(body["duplicate_rows"]) == 1
    assert body["duplicate_rows"][0]["row_number"] == 3
    assert body["duplicate_rows"][0]["title"] == "Dune"

    # Database must remain untouched after preview
    assert after_reads == before_reads
    assert after_shelves == before_shelves
    assert row("SELECT COUNT(*) count FROM reads WHERE source != 'demo'")["count"] == 0


def test_csv_import_invalid_rating_modes_fail_unrated_and_skip_row(database: Path):
    csv_payload = (
        "Book Id,Title,Author,My Rating,Date Read,Exclusive Shelf\n"
        "1,Dune,Frank Herbert,5,2024/01/10,read\n"
        "2,Foundation,Isaac Asimov,six,2024/02/10,read\n"
        "3,Missing Author Book,,4,2024/03/10,read\n"
    ).encode("utf-8")

    with TestClient(app, headers=authenticated_headers()) as client:
        # Default (omitted) mode must fail with 400 for backward compatibility
        res_default = client.post(
            "/api/import/csv",
            files={"file": ("books.csv", csv_payload, "text/csv")},
        )
        assert res_default.status_code == 400
        assert "rating" in res_default.json()["detail"].lower()
        assert row("SELECT COUNT(*) count FROM reads WHERE source != 'demo'")["count"] == 0

        # Legacy goodreads endpoint default also fails with 400
        res_gr_default = client.post(
            "/api/import/goodreads/csv",
            files={"file": ("books.csv", csv_payload, "text/csv")},
        )
        assert res_gr_default.status_code == 400

        # Invalid mode string rejected with 400
        res_bad_mode = client.post(
            "/api/import/csv",
            files={"file": ("books.csv", csv_payload, "text/csv")},
            data={"invalid_rating_mode": "bogus"},
        )
        assert res_bad_mode.status_code == 400

        # skip_row skips only the malformed-rating row and reports diagnostics
        res_skip = client.post(
            "/api/import/csv",
            files={"file": ("books.csv", csv_payload, "text/csv")},
            data={"invalid_rating_mode": "skip_row"},
        )
        assert res_skip.status_code == 200, res_skip.text
        skip_body = res_skip.json()
        assert skip_body["imported"] == 1
        assert skip_body["invalid_ratings"] == 1
        assert skip_body["skipped"] == 2
        assert any(
            item["row_number"] == 3 and "six" in item["reason"]
            for item in skip_body["skip_reasons"]
        )
        imported_reads = rows("SELECT title, rating FROM reads ORDER BY title")
        assert [(r["title"], r["rating"]) for r in imported_reads] == [("Dune", 5.0)]

        # import_unrated imports valid books AND saves malformed-rating rows with NULL rating
        res_unrated = client.post(
            "/api/import/csv",
            files={"file": ("books.csv", csv_payload, "text/csv")},
            data={"invalid_rating_mode": "import_unrated"},
        )
        assert res_unrated.status_code == 200, res_unrated.text
        unrated_body = res_unrated.json()
        assert unrated_body["imported"] == 2
        assert unrated_body["invalid_ratings"] == 1
        assert unrated_body["skipped"] == 1
        assert len(unrated_body["invalid_rating_rows"]) == 1
        imported_reads = rows("SELECT title, rating FROM reads ORDER BY title")
        assert [(r["title"], r["rating"]) for r in imported_reads] == [
            ("Dune", 5.0),
            ("Foundation", None),
        ]


def test_csv_preview_caps_items_and_diagnostics_and_sets_truncation_flags():
    lines = ["Title,Author,My Rating,Date Read,Exclusive Shelf"]
    for idx in range(1, 35):
        lines.append(f"Ready Book {idx},Author {idx},4,2024/01/01,read")
    for idx in range(1, 60):
        lines.append(f"Skipped Book {idx},,4,2024/01/01,read")
    for idx in range(1, 56):
        lines.append(f"Bad Rating {idx},Author {idx},invalid{idx},2024/01/01,read")
    payload = ("\n".join(lines) + "\n").encode("utf-8")

    preview = ingestion.preview_csv(payload)
    assert preview["ready_to_import"] == 34
    assert len(preview["items"]) == ingestion.MAX_CSV_PREVIEW_ITEMS
    assert preview["truncated_items"] is True
    assert preview["skipped"] == 59
    assert len(preview["skip_reasons"]) == ingestion.MAX_CSV_DIAGNOSTICS
    assert preview["truncated_skips"] is True
    assert preview["invalid_ratings"] == 55
    assert len(preview["invalid_rating_rows"]) == ingestion.MAX_CSV_DIAGNOSTICS
    assert preview["truncated_invalid_ratings"] is True


def test_csv_preview_runs_in_import_worker_without_profile_write_lock(database: Path):
    event_loop_thread = threading.get_ident()
    worker_threads: list[int] = []
    original_preview = ingestion.preview_csv

    def tracked_preview(content: bytes):
        worker_threads.append(threading.get_ident())
        return original_preview(content)

    csv_bytes = (
        b"Title,Author,My Rating,Date Read,Exclusive Shelf\n"
        b"Dune,Frank Herbert,5,2024/01/10,read\n"
    )

    async def run_while_write_lock_held():
        async with ingestion.serialize_profile_import():
            upload = UploadFile(filename="books.csv", file=io.BytesIO(csv_bytes))
            return await asyncio.wait_for(main._preview_csv_upload(upload), timeout=3.0)

    original_main_preview = main.preview_csv
    main.preview_csv = tracked_preview
    try:
        with profile_scope("legacy"):
            result = asyncio.run(run_while_write_lock_held())
    finally:
        main.preview_csv = original_main_preview

    assert result["ready_to_import"] == 1
    assert worker_threads and worker_threads[0] != event_loop_thread


def test_csv_preview_enforces_size_and_row_limits(database: Path):
    with TestClient(app, headers=authenticated_headers()) as client:
        oversized = b"Title,Author\n" + (b"a" * 10_000_005)
        res_size = client.post(
            "/api/import/csv/preview",
            files={"file": ("huge.csv", oversized, "text/csv")},
        )
        assert res_size.status_code == 413

    too_many_rows = (
        "Title,Author,My Rating,Exclusive Shelf\n" + "Book,Author,4,read\n" * 20_001
    ).encode("utf-8")
    with pytest.raises(ValueError, match="20,000-book limit"):
        ingestion.preview_csv(too_many_rows)
