from __future__ import annotations

from datetime import date
from pathlib import Path

from auth_helpers import authenticated_headers
import pytest
from fastapi.testclient import TestClient

from afterword_engine import profiles
from afterword_engine.config import settings
from afterword_engine.database import (
    PUBLISHER_IMPRINT_MIGRATION_VERSION,
    connect,
    initialize,
    row,
)
from afterword_engine.ingestion import import_csv, preview_csv
from afterword_engine.main import app
from afterword_engine.publisher_metadata import (
    MAX_IMPRINT_LENGTH,
    MAX_PUBLISHER_LENGTH,
    normalize_imprint,
    normalize_publisher,
    validate_imprint_input,
    validate_publisher_input,
)
from afterword_engine.reading_history_duplicates import (
    merge_reading_history_entries,
)


@pytest.fixture()
def database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    db_path = tmp_path / "test_publisher_imprint.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    monkeypatch.setattr(settings, "backup_dir", "")
    initialize(seed_demo=False)
    profiles.initialize_auth()
    return db_path


def test_publisher_and_imprint_validation_helpers():
    assert normalize_publisher("  Fitzcarraldo   Editions \n ") == "Fitzcarraldo Editions"
    assert normalize_publisher("   ") is None
    assert normalize_publisher(None) is None

    assert normalize_imprint("  New   Directions\tPaperbook ") == "New Directions Paperbook"
    assert normalize_imprint("") is None
    assert normalize_imprint(None) is None

    assert validate_publisher_input("  New Directions  ") == "New Directions"
    assert validate_publisher_input("") is None
    assert validate_publisher_input(None) is None
    assert validate_imprint_input("  Vintage International ") == "Vintage International"
    assert validate_imprint_input("  ") is None
    assert validate_imprint_input(None) is None

    with pytest.raises(ValueError, match="string or null"):
        validate_publisher_input(123)
    with pytest.raises(ValueError, match="string or null"):
        validate_imprint_input(["not", "a", "string"])
    with pytest.raises(ValueError, match=str(MAX_PUBLISHER_LENGTH)):
        validate_publisher_input("A" * (MAX_PUBLISHER_LENGTH + 1))
    with pytest.raises(ValueError, match=str(MAX_IMPRINT_LENGTH)):
        validate_imprint_input("B" * (MAX_IMPRINT_LENGTH + 1))


def test_migration_109_adds_publisher_and_imprint_columns(database: Path):
    with connect() as con:
        applied = {
            r["version"]
            for r in con.execute("SELECT version FROM schema_migrations").fetchall()
        }
        assert PUBLISHER_IMPRINT_MIGRATION_VERSION in applied
        read_cols = {
            r["name"] for r in con.execute("PRAGMA table_info(reads)").fetchall()
        }
        cand_cols = {
            r["name"] for r in con.execute("PRAGMA table_info(candidates)").fetchall()
        }
        assert "publisher" in read_cols
        assert "imprint" in read_cols
        assert "publisher" in cand_cols
        assert "imprint" in cand_cols


def test_csv_bibtex_ris_and_duplicate_merge_persist_publisher_and_imprint(
    database: Path,
):
    csv_payload = (
        "Title,Author,Publisher,Imprint,ISBN13,Exclusive Shelf\n"
        "The Years,Annie Ernaux,Fitzcarraldo Editions,Fitzcarraldo Essays,9781910695463,read\n"
    ).encode("utf-8")

    preview = preview_csv(csv_payload, filename="library.csv")
    assert "publisher" not in preview.get("preview_only_fields", [])
    assert preview["items"][0]["publisher"] == "Fitzcarraldo Editions"
    assert preview["items"][0]["imprint"] == "Fitzcarraldo Essays"

    result = import_csv(csv_payload, filename="library.csv")
    assert result["imported"] == 1

    saved = row(
        "SELECT id, publisher, imprint FROM reads WHERE title='The Years'"
    )
    assert saved["publisher"] == "Fitzcarraldo Editions"
    assert saved["imprint"] == "Fitzcarraldo Essays"

    # Re-importing the same book with a different publisher must NOT overwrite existing values.
    overwrite_payload = (
        "Title,Author,Publisher,Imprint,ISBN13,Exclusive Shelf\n"
        "The Years,Annie Ernaux,Seven Stories Press,Other Imprint,9781910695463,read\n"
    ).encode("utf-8")
    import_csv(overwrite_payload, filename="library2.csv")
    still_saved = row(
        "SELECT id, publisher, imprint FROM reads WHERE title='The Years'"
    )
    assert still_saved["publisher"] == "Fitzcarraldo Editions"
    assert still_saved["imprint"] == "Fitzcarraldo Essays"

    # Importing a blank-publisher read and then re-importing with a publisher fills the blank.
    blank_csv = (
        "Title,Author,ISBN13,Exclusive Shelf\n"
        "Piranesi,Susanna Clarke,9781635575637,read\n"
    ).encode("utf-8")
    import_csv(blank_csv, filename="blank.csv")
    bib_fill = (
        "@book{clarke2020piranesi,\n"
        "  title = {Piranesi},\n"
        "  author = {Clarke, Susanna},\n"
        "  isbn = {9781635575637},\n"
        "  publisher = {Bloomsbury Publishing}\n"
        "}\n"
    ).encode("utf-8")
    import_csv(bib_fill, filename="fill.bib")
    filled = row("SELECT publisher, imprint FROM reads WHERE title='Piranesi'")
    assert filled["publisher"] == "Bloomsbury Publishing"
    assert filled["imprint"] is None


def test_reading_history_duplicate_merge_preserves_existing_and_fills_blank(
    database: Path,
):
    with connect() as con:
        con.execute(
            "INSERT INTO reads(title, author, source, publisher, imprint) VALUES(?,?,?,?,?)",
            ("Invisible Cities", "Italo Calvino", "manual", None, "Harbrace Paperbound"),
        )
        keeper_id = con.execute("SELECT last_insert_rowid()").fetchone()[0]
        con.execute(
            "INSERT INTO reads(title, author, source, publisher, imprint) VALUES(?,?,?,?,?)",
            ("Invisible Cities: A Novel", "Italo Calvino", "goodreads", "Harcourt Brace Jovanovich", "Vintage"),
        )
        dup_id = con.execute("SELECT last_insert_rowid()").fetchone()[0]
        con.commit()

        merge_reading_history_entries(
            con, keeper_id=keeper_id, absorbed_ids=[dup_id]
        )
        con.commit()

        merged = con.execute(
            "SELECT publisher, imprint FROM reads WHERE id=?", (keeper_id,)
        ).fetchone()
        assert merged["publisher"] == "Harcourt Brace Jovanovich"
        assert merged["imprint"] == "Harbrace Paperbound"


def test_libby_timeline_persists_publisher_on_created_candidate(database: Path):
    today = date.today().isoformat()
    libby_csv = (
        "title,author,publisher,isbn,timestamp,activity,library,format\n"
        f"The Years,Annie Ernaux,Fitzcarraldo Editions,9781910695463,{today},Borrowed,City Library,ebook\n"
    ).encode("utf-8")
    res = import_csv(
        libby_csv,
        include_shelves=True,
        include_diagnostics=True,
    )
    assert res["source"] == "libby_timeline"
    assert res["active_loans"] == 1
    cand = row(
        "SELECT publisher FROM candidates WHERE title='The Years'"
    )
    assert cand is not None
    assert cand["publisher"] == "Fitzcarraldo Editions"


def test_reading_history_and_candidate_api_put_and_filter(database: Path):
    with connect() as con:
        con.execute(
            "INSERT INTO reads(title, author, source, rating) VALUES(?,?,?,?)",
            ("The Years", "Annie Ernaux", "manual", 5),
        )
        read_id = con.execute("SELECT last_insert_rowid()").fetchone()[0]
        con.execute(
            "INSERT INTO sources(name, url, enabled) VALUES('Test Feed','https://example.com/feed',1)"
        )
        source_id = con.execute("SELECT last_insert_rowid()").fetchone()[0]
        con.execute(
            "INSERT INTO candidates(title, author, normalized_key, source_id, status, score, publisher, imprint) "
            "VALUES('Austerlitz', 'W. G. Sebald', 'austerlitz::w g sebald', ?, 'saved', 0.9, 'Modern Library', 'Modern Library Classics')",
            (source_id,),
        )
        cand1_id = con.execute("SELECT last_insert_rowid()").fetchone()[0]
        con.execute(
            "INSERT INTO candidates(title, author, normalized_key, source_id, status, score, publisher, imprint) "
            "VALUES('The Rings of Saturn', 'W. G. Sebald', 'the rings of saturn::w g sebald', ?, 'saved', 0.8, 'New Directions', 'New Directions Paperbook')",
            (source_id,),
        )
        cand2_id = con.execute("SELECT last_insert_rowid()").fetchone()[0]
        con.commit()

    with TestClient(app) as client:
        headers = authenticated_headers()
        # PUT reading-history sets publisher and imprint
        put_res = client.put(
            f"/api/reading-history/{read_id}",
            headers=headers,
            json={"publisher": "  Fitzcarraldo Editions ", "imprint": " Fitzcarraldo Essays "},
        )
        assert put_res.status_code == 200, put_res.text
        assert put_res.json()["publisher"] == "Fitzcarraldo Editions"
        assert put_res.json()["imprint"] == "Fitzcarraldo Essays"

        # GET reading-history returns publisher and imprint
        hist_res = client.get("/api/reading-history", headers=headers)
        assert hist_res.status_code == 200
        read_item = next(item for item in hist_res.json() if item["id"] == read_id)
        assert read_item["publisher"] == "Fitzcarraldo Editions"
        assert read_item["imprint"] == "Fitzcarraldo Essays"

        # Blank or null clears field
        clear_res = client.put(
            f"/api/reading-history/{read_id}",
            headers=headers,
            json={"publisher": "", "imprint": None},
        )
        assert clear_res.status_code == 200
        assert clear_res.json()["publisher"] is None
        assert clear_res.json()["imprint"] is None

        # Rejects > 300 chars with 400
        long_res = client.put(
            f"/api/reading-history/{read_id}",
            headers=headers,
            json={"publisher": "P" * 301},
        )
        assert long_res.status_code == 400

        # PUT candidate metadata sets publisher and imprint
        cand_put = client.put(
            f"/api/recommendations/{cand1_id}/metadata",
            headers=headers,
            json={"publisher": "Penguin Books", "imprint": "Penguin Modern Classics"},
        )
        assert cand_put.status_code == 200, cand_put.text
        assert cand_put.json()["publisher"] == "Penguin Books"
        assert cand_put.json()["imprint"] == "Penguin Modern Classics"

        # Rejects > 300 chars on candidate metadata
        cand_long = client.put(
            f"/api/recommendations/{cand1_id}/metadata",
            headers=headers,
            json={"imprint": "I" * 301},
        )
        assert cand_long.status_code == 400

        # Filter recommendations by publisher (case-insensitive substring)
        pub_filter = client.get(
            "/api/recommendations",
            headers=headers,
            params={"status": "saved", "publisher": "new directions"},
        )
        assert pub_filter.status_code == 200
        pub_ids = [item["id"] for item in pub_filter.json()]
        assert pub_ids == [cand2_id]

        # Filter recommendations by imprint (case-insensitive substring)
        imp_filter = client.get(
            "/api/recommendations",
            headers=headers,
            params={"status": "saved", "imprint": "modern classics"},
        )
        assert imp_filter.status_code == 200
        imp_ids = [item["id"] for item in imp_filter.json()]
        assert imp_ids == [cand1_id]


def test_mark_read_and_remove_read_round_trip_preserves_publisher_and_imprint(
    database: Path,
):
    with connect() as con:
        con.execute(
            "INSERT INTO sources(name, url, enabled) VALUES('Test Feed','https://example.com/feed',1)"
        )
        source_id = int(con.execute("SELECT last_insert_rowid()").fetchone()[0])
        con.execute(
            "INSERT INTO candidates("
            "title, author, description, source_url, normalized_key, source_id, status, score, publisher, imprint"
            ") VALUES("
            "'Austerlitz', 'W. G. Sebald', 'Memory and architecture', 'https://example.com/austerlitz', "
            "'austerlitz::w g sebald', ?, 'saved', 85, 'Modern Library', 'Modern Library Classics'"
            ")",
            (source_id,),
        )
        cand_id = int(con.execute("SELECT last_insert_rowid()").fetchone()[0])
        con.execute(
            "INSERT OR REPLACE INTO candidate_quality(candidate_id,quality_status,quality_score,flags_json) "
            "VALUES(?,'accepted',0.92,'[]')",
            (cand_id,),
        )
        con.commit()

    with TestClient(app) as client:
        headers = authenticated_headers()

        # Mark Read copies publisher and imprint forward onto the read entry.
        mark_res = client.post(
            f"/api/recommendations/{cand_id}/read",
            headers=headers,
            json={"rating": 5},
        )
        assert mark_res.status_code == 200, mark_res.text
        read_id = mark_res.json()["read_id"]
        assert mark_res.json()["publisher"] == "Modern Library"
        assert mark_res.json()["imprint"] == "Modern Library Classics"

        # Removing the read back to Shortlist restores both fields.
        del_res = client.delete(
            f"/api/reading-history/{read_id}?target_status=shortlist",
            headers=headers,
        )
        assert del_res.status_code == 200, del_res.text
        restored = row(
            "SELECT status, publisher, imprint FROM candidates WHERE id=?",
            (cand_id,),
        )
        assert restored["status"] == "saved"
        assert restored["publisher"] == "Modern Library"
        assert restored["imprint"] == "Modern Library Classics"

