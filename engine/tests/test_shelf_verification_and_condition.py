from __future__ import annotations

import csv
import io
import json
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

from afterword_engine import database as db_module
from afterword_engine.config import settings
from afterword_engine.database import (
    MIGRATIONS,
    SHELF_INVENTORY_MIGRATION_VERSION,
    connect,
    initialize,
)
from afterword_engine.ingestion import import_csv
from afterword_engine.library_export import (
    export_library_csv,
    export_library_json,
    export_library_markdown_zip,
)
from afterword_engine.main import app
from tests.auth_helpers import authenticated_headers


def _seed_candidate(con, *, title: str, author: str, status: str = "saved") -> int:
    source_id = int(con.execute("SELECT id FROM sources LIMIT 1").fetchone()["id"])
    key = f"{title.lower()}::{author.lower()}"
    cid = int(
        con.execute(
            "INSERT INTO candidates("
            "title,author,description,source_url,source_id,score,status,normalized_key"
            ") VALUES(?,?,?,?,?,?,?,?)",
            (
                title,
                author,
                f"Synopsis for {title}",
                f"https://example.test/{title.lower().replace(' ', '-')}",
                source_id,
                0.88,
                status,
                key,
            ),
        ).lastrowid
    )
    con.execute(
        "INSERT OR REPLACE INTO candidate_quality(candidate_id, quality_status, metadata_confidence) "
        "VALUES(?, 'accepted', 0.9)",
        (cid,),
    )
    con.commit()
    return cid


def test_migration_76_adds_inventory_and_condition_columns_preserving_rows(
    tmp_path: Path, monkeypatch
):
    assert SHELF_INVENTORY_MIGRATION_VERSION == 76
    assert any(version == SHELF_INVENTORY_MIGRATION_VERSION for version, _ in MIGRATIONS)

    monkeypatch.setattr(settings, "db", str(tmp_path / "upgrade_to_76.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    full_migrations = list(MIGRATIONS)
    monkeypatch.setattr(
        db_module,
        "MIGRATIONS",
        [entry for entry in full_migrations if entry[0] < SHELF_INVENTORY_MIGRATION_VERSION],
    )
    initialize(seed_demo=False)

    with connect() as con:
        read_cols_before = {
            str(col[1]) for col in con.execute("PRAGMA table_info(reads)").fetchall()
        }
        cand_cols_before = {
            str(col[1]) for col in con.execute("PRAGMA table_info(candidates)").fetchall()
        }
        assert "copy_condition" not in read_cols_before
        assert "inventory_status" not in read_cols_before
        assert "last_verified_at" not in read_cols_before
        assert "copy_condition" not in cand_cols_before
        assert "inventory_status" not in cand_cols_before
        assert "last_verified_at" not in cand_cols_before

        con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source,shelf_location) "
            "VALUES('Piranesi','Susanna Clarke',5,'2025-11-10','manual','Living Room')"
        )
        con.execute(
            "INSERT INTO candidates(title,author,description,source_url,status,shelf_location,normalized_key) "
            "VALUES('Dune','Frank Herbert','Arrakis','https://example.test/dune','saved','Study','dune::frank herbert')"
        )
        con.commit()

    monkeypatch.setattr(db_module, "MIGRATIONS", full_migrations)
    initialize(seed_demo=False)
    initialize(seed_demo=False)

    with connect() as con:
        read_cols_after = {
            str(col[1]) for col in con.execute("PRAGMA table_info(reads)").fetchall()
        }
        cand_cols_after = {
            str(col[1]) for col in con.execute("PRAGMA table_info(candidates)").fetchall()
        }
        assert {"copy_condition", "inventory_status", "last_verified_at"} <= read_cols_after
        assert {"copy_condition", "inventory_status", "last_verified_at"} <= cand_cols_after

        read_row = con.execute(
            "SELECT shelf_location, copy_condition, inventory_status, last_verified_at "
            "FROM reads WHERE title='Piranesi'"
        ).fetchone()
        cand_row = con.execute(
            "SELECT shelf_location, copy_condition, inventory_status, last_verified_at "
            "FROM candidates WHERE title='Dune'"
        ).fetchone()

    assert read_row is not None
    assert read_row["shelf_location"] == "Living Room"
    assert read_row["copy_condition"] is None
    assert read_row["inventory_status"] is None
    assert read_row["last_verified_at"] is None

    assert cand_row is not None
    assert cand_row["shelf_location"] == "Study"
    assert cand_row["copy_condition"] is None
    assert cand_row["inventory_status"] is None
    assert cand_row["last_verified_at"] is None


def test_candidate_and_read_endpoints_validate_persist_and_do_not_rescore_or_mutate_loans(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "inventory_api.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    with TestClient(app) as client:
        headers = authenticated_headers()
        with connect() as con:
            cid = _seed_candidate(con, title="Piranesi", author="Susanna Clarke")
            con.execute(
                "INSERT INTO book_loans(candidate_id, direction, counterparty, loaned_at, note) "
                "VALUES(?, 'lent', 'Alex', '2026-12-01', 'Return soon')",
                (cid,),
            )
            con.commit()

        # Invalid payloads rejected with HTTP 400
        assert (
            client.put(
                f"/api/recommendations/{cid}/metadata",
                json={"copy_condition": "mint"},
                headers=headers,
            ).status_code
            == 400
        )
        assert (
            client.put(
                f"/api/recommendations/{cid}/metadata",
                json={"inventory_status": "lost"},
                headers=headers,
            ).status_code
            == 400
        )
        assert (
            client.put(
                f"/api/recommendations/{cid}/metadata",
                json={"last_verified_at": "2026-12"},
                headers=headers,
            ).status_code
            == 400
        )
        assert (
            client.put(
                f"/api/recommendations/{cid}/metadata",
                json={"last_verified_at": "2026-02-30"},
                headers=headers,
            ).status_code
            == 400
        )

        # Valid update persists and does not trigger rescoring
        resp = client.put(
            f"/api/recommendations/{cid}/metadata",
            json={
                "shelf_location": "Living Room – Shelf B",
                "copy_condition": "Fine",
                "inventory_status": "PRESENT",
                "last_verified_at": "2026-12-22",
            },
            headers=headers,
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["copy_condition"] == "fine"
        assert data["inventory_status"] == "present"
        assert data["last_verified_at"] == "2026-12-22"
        assert data["job_id"] is None

        # Active loan remains untouched
        with connect() as con:
            loan = con.execute(
                "SELECT direction, counterparty, returned_at FROM book_loans WHERE candidate_id=?",
                (cid,),
            ).fetchone()
        assert loan is not None
        assert loan["direction"] == "lent"
        assert loan["counterparty"] == "Alex"
        assert loan["returned_at"] is None

        # Promote shortlist candidate to reading history and verify fields carry over
        promote_resp = client.post(
            f"/api/recommendations/{cid}/read",
            json={"rating": 5},
            headers=headers,
        )
        assert promote_resp.status_code == 200
        read_id = int(promote_resp.json()["read_id"])

        history_resp = client.get("/api/reading-history", headers=headers)
        assert history_resp.status_code == 200
        history_item = next(item for item in history_resp.json() if item["id"] == read_id)
        assert history_item["copy_condition"] == "fine"
        assert history_item["inventory_status"] == "present"
        assert history_item["last_verified_at"] == "2026-12-22"

        # Update reading history item directly without triggering rescoring
        read_update = client.put(
            f"/api/reading-history/{read_id}",
            json={
                "copy_condition": "worn",
                "inventory_status": "missing",
                "last_verified_at": "2026-12-23",
            },
            headers=headers,
        )
        assert read_update.status_code == 200
        read_data = read_update.json()
        assert read_data["copy_condition"] == "worn"
        assert read_data["inventory_status"] == "missing"
        assert read_data["last_verified_at"] == "2026-12-23"
        assert read_data["job_id"] is None

        # Invalid reading history payloads rejected
        assert (
            client.put(
                f"/api/reading-history/{read_id}",
                json={"copy_condition": "brand-new"},
                headers=headers,
            ).status_code
            == 400
        )
        assert (
            client.put(
                f"/api/reading-history/{read_id}",
                json={"inventory_status": "unknown"},
                headers=headers,
            ).status_code
            == 400
        )
        assert (
            client.put(
                f"/api/reading-history/{read_id}",
                json={"last_verified_at": "2026"},
                headers=headers,
            ).status_code
            == 400
        )

        # Remove read back to shortlist -> restores updated inventory & condition fields
        del_resp = client.delete(
            f"/api/reading-history/{read_id}",
            params={"target_status": "shortlist"},
            headers=headers,
        )
        assert del_resp.status_code == 200
        with connect() as con:
            restored = con.execute(
                "SELECT status, copy_condition, inventory_status, last_verified_at "
                "FROM candidates WHERE id=?",
                (cid,),
            ).fetchone()
        assert restored is not None
        assert restored["status"] == "saved"
        assert restored["copy_condition"] == "worn"
        assert restored["inventory_status"] == "missing"
        assert restored["last_verified_at"] == "2026-12-23"


def test_duplicate_read_merge_preserves_inventory_and_condition(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "dup_merge_inventory.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    with TestClient(app) as client:
        headers = authenticated_headers()
        with connect() as con:
            keeper_id = int(
                con.execute(
                    "INSERT INTO reads(title,author,rating,read_at,source,shelf_location) "
                    "VALUES('Dune','Frank Herbert',5,'2025-01-10','manual','Study')"
                ).lastrowid
            )
            dup_id = int(
                con.execute(
                    "INSERT INTO reads("
                    "title,author,rating,read_at,source,copy_condition,inventory_status,last_verified_at"
                    ") VALUES('Dune (Book 1)','Frank Herbert',4,'2024-06-01','custom_csv','good','present','2026-12-20')"
                ).lastrowid
            )
            con.commit()

        merge_resp = client.post(
            "/api/reading-history/merge",
            json={"keeper_id": keeper_id, "absorbed_ids": [dup_id]},
            headers=headers,
        )
        assert merge_resp.status_code == 200
        with connect() as con:
            keeper = con.execute(
                "SELECT copy_condition, inventory_status, last_verified_at "
                "FROM reads WHERE id=?",
                (keeper_id,),
            ).fetchone()
        assert keeper is not None
        assert keeper["copy_condition"] == "good"
        assert keeper["inventory_status"] == "present"
        assert keeper["last_verified_at"] == "2026-12-20"


def test_csv_import_and_json_csv_markdown_exports_round_trip_inventory_fields(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "export_roundtrip.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    initialize(seed_demo=False)

    csv_input = (
        "Title,Author,Rating,Date Read,Shelf Location,Copy Condition,Inventory Status,Last Verified At\n"
        "The Left Hand of Darkness,Ursula K. Le Guin,5,2025-01-15,Living Room,Fine,Present,2026-12-22\n"
    )
    summary = import_csv(csv_input.encode("utf-8"))
    assert summary["imported"] == 1

    # JSON export includes fields
    exported_json = json.loads(export_library_json())
    assert len(exported_json["reads"]) == 1
    read_entry = exported_json["reads"][0]
    assert read_entry["copy_condition"] == "fine"
    assert read_entry["inventory_status"] == "present"
    assert read_entry["last_verified_at"] == "2026-12-22"

    # CSV export includes columns and values
    exported_csv = export_library_csv()
    rows = list(csv.DictReader(io.StringIO(exported_csv)))
    assert len(rows) == 1
    assert rows[0]["Copy Condition"] == "fine"
    assert rows[0]["Inventory Status"] == "present"
    assert rows[0]["Last Verified At"] == "2026-12-22"

    # Markdown zip export includes frontmatter keys
    md_zip_bytes = export_library_markdown_zip()
    with zipfile.ZipFile(io.BytesIO(md_zip_bytes)) as zf:
        md_names = [
            name
            for name in zf.namelist()
            if name.endswith(".md") and "darkness" in name.lower()
        ]
        assert len(md_names) == 1
        md_content = zf.read(md_names[0]).decode("utf-8")
    assert 'copy_condition: "fine"' in md_content
    assert 'inventory_status: "present"' in md_content
    assert 'last_verified_at: "2026-12-22"' in md_content

    # Re-importing the exported CSV into a fresh DB preserves the 3 fields
    monkeypatch.setattr(settings, "db", str(tmp_path / "reimport_roundtrip.db"))
    initialize(seed_demo=False)
    reimport_summary = import_csv(exported_csv.encode("utf-8"))
    assert reimport_summary["imported"] == 1
    reimported_json = json.loads(export_library_json())
    assert reimported_json["reads"][0]["copy_condition"] == "fine"
    assert reimported_json["reads"][0]["inventory_status"] == "present"
    assert reimported_json["reads"][0]["last_verified_at"] == "2026-12-22"


def test_verification_pair_keeps_the_newest_observation(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "pair.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    header = b"Title,Author,My Rating,Date Read,Exclusive Shelf,Inventory Status,Last Verified At\n"
    row = b"Emma,Jane Austen,5,2025/01/01,read,"

    def stored():
        with connect() as con:
            return tuple(
                con.execute(
                    "SELECT inventory_status,last_verified_at FROM reads WHERE title='Emma'"
                ).fetchone()
            )

    with TestClient(app):
        import_csv(header + row + b"missing,2026-12-22\n")
        for stale in (b"present,2025-03-01\n", b"present,\n", b",2026-12-30\n"):
            import_csv(header + row + stale)
            assert stored() == ("missing", "2026-12-22")
        import_csv(header + row + b"present,2026-12-23\n")
        assert stored() == ("present", "2026-12-23")


def test_duplicate_merge_takes_newest_verification(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "newest.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    with TestClient(app) as client:
        headers = authenticated_headers()

        def merge(*checks):
            with connect() as con:
                con.execute("DELETE FROM reads")
                ids = [
                    con.execute(
                        "INSERT INTO reads(title,author,rating,source,inventory_status,last_verified_at) "
                        "VALUES(?,'Frank Herbert',4,'manual',?,?)",
                        (f"Dune (Book {index})", *check),
                    ).lastrowid
                    for index, check in enumerate(checks)
                ]
                con.commit()
            response = client.post(
                "/api/reading-history/merge",
                json={"keeper_id": ids[0], "absorbed_ids": ids[1:]},
                headers=headers,
            )
            with connect() as con:
                kept = con.execute(
                    "SELECT inventory_status,last_verified_at FROM reads WHERE id=?",
                    (ids[0],),
                ).fetchone()
            return response.status_code, tuple(kept)

        assert merge(("present", "2026-12-01"), ("missing", "2026-12-20")) == (
            200,
            ("missing", "2026-12-20"),
        )
        # Same-date conflicting verification statuses are preserved as distinct copies.
        assert merge(("present", "2026-12-20"), ("missing", "2026-12-20")) == (
            200,
            ("present", "2026-12-20"),
        )
        with connect() as con:
            copies = [
                tuple(row)
                for row in con.execute(
                    "SELECT is_primary, inventory_status, last_verified_at "
                    "FROM book_copies ORDER BY is_primary DESC, id ASC"
                ).fetchall()
            ]
        assert copies == [
            (1, "present", "2026-12-20"),
            (0, "missing", "2026-12-20"),
        ]
