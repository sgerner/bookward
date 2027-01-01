from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from afterword_engine.book_copies import create_book_copy
from afterword_engine.config import settings
from afterword_engine.database import connect
from afterword_engine.main import app
from afterword_engine.shelf_audit import _candidate_in_library
from tests.auth_helpers import authenticated_headers


def _seed_candidate(
    con,
    *,
    title: str,
    author: str,
    status: str = "saved",
    isbn13: str = "",
    isbn10: str = "",
    shelf_location: str | None = None,
    owned: int = 0,
) -> int:
    source_id = int(con.execute("SELECT id FROM sources LIMIT 1").fetchone()["id"])
    key = f"{title.lower()}::{author.lower()}"
    cid = int(
        con.execute(
            "INSERT INTO candidates("
            "title,author,description,source_url,source_id,score,status,normalized_key,"
            "isbn13,isbn10,shelf_location,owned"
            ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                title,
                author,
                f"Synopsis for {title}",
                f"https://example.test/{title.lower().replace(' ', '-')}",
                source_id,
                0.88,
                status,
                key,
                isbn13,
                isbn10,
                shelf_location,
                owned,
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


def test_shelf_audit_catalog_classifies_expected_misplaced_and_excludes_deaccessioned(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "shelf_audit_catalog.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    with TestClient(app) as client:
        headers = authenticated_headers()
        with connect() as con:
            # 1. Read book on target shelf (with ISBN-10 converted to ISBN-13)
            read_on_shelf = int(
                con.execute(
                    "INSERT INTO reads(title,author,rating,read_at,source,isbn,shelf_location) "
                    "VALUES('Left Hand of Darkness','Ursula K. Le Guin',5,'2025-10-01','manual','0441478123','Living Room > Bookcase A > Shelf 1')"
                ).lastrowid
            )
            # 2. Read book on another shelf (misplaced candidate)
            read_other_shelf = int(
                con.execute(
                    "INSERT INTO reads(title,author,rating,read_at,source,isbn,shelf_location) "
                    "VALUES('Dune','Frank Herbert',5,'2025-09-01','manual','9780441172719','Study > Top Shelf')"
                ).lastrowid
            )
            # 3. Shortlist candidate with one active copy on target shelf and one deaccessioned copy
            cand_id = _seed_candidate(
                con,
                title="Hyperion",
                author="Dan Simmons",
                isbn13="9780553283686",
                shelf_location="Living Room > Bookcase A > Shelf 1",
            )
            active_copy = create_book_copy(
                con,
                candidate_id=cand_id,
                isbn="9780553283686",
                shelf_location="Living Room > Bookcase A > Shelf 1",
                is_primary=True,
                materialize_existing_primary=False,
            )
            create_book_copy(
                con,
                candidate_id=cand_id,
                isbn="9780553283686",
                shelf_location="Living Room > Bookcase A > Shelf 1",
                disposition_status="donated",
                deaccessioned_at="2026-01-10",
                materialize_existing_primary=False,
            )
            # 4. Unsaved/rejected discovery candidate should not appear as misplaced
            _seed_candidate(
                con,
                title="Rejected Discovery Book",
                author="Someone",
                status="rejected",
                isbn13="9780140449136",
            )
            con.commit()

        res = client.get(
            "/api/shelf-audit/catalog",
            params={"shelf_path": "Living Room > Bookcase A"},
            headers=headers,
        )
        assert res.status_code == 200, res.text
        payload = res.json()
        assert payload["shelf_path"] == "Living Room > Bookcase A"

        expected = payload["expected_copies"]
        assert len(expected) == 2
        expected_by_key = {(item["target_type"], item["target_id"]): item for item in expected}
        assert ("read", read_on_shelf) in expected_by_key
        assert expected_by_key[("read", read_on_shelf)]["isbn13"] == "9780441478125"
        assert ("candidate", cand_id) in expected_by_key
        assert expected_by_key[("candidate", cand_id)]["copy_id"] == active_copy["id"]

        other = payload["other_copies"]
        other_keys = {(item["target_type"], item["target_id"]) for item in other}
        assert ("read", read_other_shelf) in other_keys
        assert all(item["title"] != "Rejected Discovery Book" for item in other)

        bad_res = client.get(
            "/api/shelf-audit/catalog",
            params={"shelf_path": "   "},
            headers=headers,
        )
        assert bad_res.status_code == 400


def test_shelf_audit_reconcile_updates_present_moves_missing_atomically(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "shelf_audit_reconcile.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    with TestClient(app) as client:
        headers = authenticated_headers()
        with connect() as con:
            # Expected copy 1: scanned present (no book_copies row yet -> materialized)
            read_present = int(
                con.execute(
                    "INSERT INTO reads(title,author,rating,read_at,source,isbn,shelf_location) "
                    "VALUES('A Wizard of Earthsea','Ursula K. Le Guin',5,'2025-05-01','manual','9780547773742','Living Room > Shelf 1')"
                ).lastrowid
            )
            # Expected copy 2: not scanned -> marked missing
            read_missing = int(
                con.execute(
                    "INSERT INTO reads(title,author,rating,read_at,source,isbn,shelf_location) "
                    "VALUES('The Tombs of Atuan','Ursula K. Le Guin',5,'2025-05-02','manual','9780547773759','Living Room > Shelf 1')"
                ).lastrowid
            )
            # Misplaced candidate: scanned present AND moved to Living Room > Shelf 1
            cand_moved = _seed_candidate(
                con,
                title="Dune Messiah",
                author="Frank Herbert",
                isbn13="9780593098233",
                shelf_location="Study > Shelf 2",
            )
            moved_copy = create_book_copy(
                con,
                candidate_id=cand_moved,
                isbn="9780593098233",
                shelf_location="Study > Shelf 2",
                is_primary=True,
                materialize_existing_primary=False,
            )
            # Misplaced candidate: scanned present, NOT moved
            cand_kept = _seed_candidate(
                con,
                title="Children of Dune",
                author="Frank Herbert",
                isbn13="9780593098240",
                shelf_location="Study > Shelf 2",
            )
            kept_copy = create_book_copy(
                con,
                candidate_id=cand_kept,
                isbn="9780593098240",
                shelf_location="Study > Shelf 2",
                is_primary=True,
                materialize_existing_primary=False,
            )
            con.commit()

        res = client.post(
            "/api/shelf-audit/reconcile",
            headers=headers,
            json={
                "shelf_path": "Living Room > Shelf 1",
                "verified_at": "2026-12-31",
                "items": [
                    {
                        "target_type": "read",
                        "target_id": read_present,
                        "copy_id": None,
                        "inventory_status": "present",
                        "move_to_shelf": False,
                    },
                    {
                        "target_type": "read",
                        "target_id": read_missing,
                        "copy_id": None,
                        "inventory_status": "missing",
                        "move_to_shelf": False,
                    },
                    {
                        "target_type": "candidate",
                        "target_id": cand_moved,
                        "copy_id": moved_copy["id"],
                        "inventory_status": "present",
                        "move_to_shelf": True,
                    },
                    {
                        "target_type": "candidate",
                        "target_id": cand_kept,
                        "copy_id": kept_copy["id"],
                        "inventory_status": "present",
                        "move_to_shelf": False,
                    },
                ],
            },
        )
        assert res.status_code == 200, res.text
        data = res.json()
        assert data["shelf_path"] == "Living Room > Shelf 1"
        assert data["verified_at"] == "2026-12-31"
        assert data["verified_count"] == 3
        assert data["moved_count"] == 1
        assert data["missing_count"] == 1
        assert data["total_updated"] == 4
        assert len(data["updated_reads"]) == 2
        assert len(data["updated_candidates"]) == 2

        # Verify parent tables and book_copies are synchronized
        with connect() as con:
            r1 = con.execute(
                "SELECT shelf_location, inventory_status, last_verified_at FROM reads WHERE id=?",
                (read_present,),
            ).fetchone()
            assert dict(r1) == {
                "shelf_location": "Living Room > Shelf 1",
                "inventory_status": "present",
                "last_verified_at": "2026-12-31",
            }
            r2 = con.execute(
                "SELECT shelf_location, inventory_status, last_verified_at FROM reads WHERE id=?",
                (read_missing,),
            ).fetchone()
            assert dict(r2) == {
                "shelf_location": "Living Room > Shelf 1",
                "inventory_status": "missing",
                "last_verified_at": "2026-12-31",
            }
            c_moved = con.execute(
                "SELECT shelf_location, inventory_status, last_verified_at FROM candidates WHERE id=?",
                (cand_moved,),
            ).fetchone()
            assert dict(c_moved) == {
                "shelf_location": "Living Room > Shelf 1",
                "inventory_status": "present",
                "last_verified_at": "2026-12-31",
            }
            c_kept = con.execute(
                "SELECT shelf_location, inventory_status, last_verified_at FROM candidates WHERE id=?",
                (cand_kept,),
            ).fetchone()
            assert dict(c_kept) == {
                "shelf_location": "Study > Shelf 2",
                "inventory_status": "present",
                "last_verified_at": "2026-12-31",
            }
            bc_moved = con.execute(
                "SELECT shelf_location, inventory_status, last_verified_at FROM book_copies WHERE id=?",
                (moved_copy["id"],),
            ).fetchone()
            assert dict(bc_moved) == {
                "shelf_location": "Living Room > Shelf 1",
                "inventory_status": "present",
                "last_verified_at": "2026-12-31",
            }


def test_shelf_audit_reconcile_rolls_back_atomically_on_missing_target(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "shelf_audit_rollback.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    with TestClient(app) as client:
        headers = authenticated_headers()
        with connect() as con:
            read_id = int(
                con.execute(
                    "INSERT INTO reads(title,author,rating,read_at,source,isbn,shelf_location) "
                    "VALUES('Rollback Test','Author',4,'2025-05-01','manual','9780547773742','Living Room > Shelf 1')"
                ).lastrowid
            )
            con.commit()

        res = client.post(
            "/api/shelf-audit/reconcile",
            headers=headers,
            json={
                "shelf_path": "Living Room > Shelf 1",
                "verified_at": "2026-12-31",
                "items": [
                    {
                        "target_type": "read",
                        "target_id": read_id,
                        "copy_id": None,
                        "inventory_status": "present",
                        "move_to_shelf": False,
                    },
                    {
                        "target_type": "read",
                        "target_id": 999999,
                        "copy_id": None,
                        "inventory_status": "missing",
                        "move_to_shelf": False,
                    },
                ],
            },
        )
        assert res.status_code == 404

        with connect() as con:
            row = con.execute(
                "SELECT inventory_status, last_verified_at FROM reads WHERE id=?",
                (read_id,),
            ).fetchone()
            assert row["inventory_status"] is None
            assert row["last_verified_at"] is None


def test_candidate_in_library_excludes_read_status():
    assert (
        _candidate_in_library(
            {"status": "read", "owned": 1},
            has_copies=True,
            shelf_location="Living Room > Shelf 1",
        )
        is False
    )
    assert (
        _candidate_in_library(
            {"status": " READ ", "owned": 1},
            has_copies=False,
            shelf_location="Living Room > Shelf 1",
        )
        is False
    )
    assert (
        _candidate_in_library(
            {"status": "saved", "owned": 1},
            has_copies=False,
            shelf_location=None,
        )
        is True
    )


def test_shelf_audit_catalog_excludes_demo_reads(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "shelf_audit_demo_reads.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    with TestClient(app) as client:
        headers = authenticated_headers()
        with connect() as con:
            manual_read_id = int(
                con.execute(
                    "INSERT INTO reads(title,author,rating,read_at,source,isbn,shelf_location) "
                    "VALUES('Manual Audit Book','Test Author',5,'2025-11-01','manual','9780316229296','Living Room > Shelf 1')"
                ).lastrowid
            )
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source,isbn,shelf_location) "
                "VALUES('Demo On Shelf','Demo Author',5,'2025-11-02','demo','9780441172719','Living Room > Shelf 1')"
            )
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source,isbn,shelf_location) "
                "VALUES('Demo Other Shelf','Demo Author',4,'2025-11-03','demo','9780553283686','Study > Shelf 2')"
            )
            con.commit()

        res = client.get(
            "/api/shelf-audit/catalog",
            params={"shelf_path": "Living Room > Shelf 1"},
            headers=headers,
        )
        assert res.status_code == 200, res.text
        payload = res.json()
        expected = payload["expected_copies"]
        other = payload["other_copies"]

        assert [(item["target_type"], item["target_id"]) for item in expected] == [
            ("read", manual_read_id)
        ]
        all_titles = {item["title"] for item in [*expected, *other]}
        assert "Demo On Shelf" not in all_titles
        assert "Demo Other Shelf" not in all_titles


def test_shelf_audit_catalog_excludes_read_candidates_after_mark_read(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "shelf_audit_mark_read.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    with TestClient(app) as client:
        headers = authenticated_headers()
        with connect() as con:
            scalar_cand_id = _seed_candidate(
                con,
                title="The Dispossessed",
                author="Ursula K. Le Guin",
                isbn13="9780061054884",
                shelf_location="Living Room > Bookcase A > Shelf 1",
                owned=1,
            )
            copy_cand_id = _seed_candidate(
                con,
                title="The Lathe of Heaven",
                author="Ursula K. Le Guin",
                isbn13="9781416556961",
                shelf_location="Living Room > Bookcase A > Shelf 1",
                owned=1,
            )
            transferred_copy = create_book_copy(
                con,
                candidate_id=copy_cand_id,
                isbn="9781416556961",
                shelf_location="Living Room > Bookcase A > Shelf 1",
                is_primary=True,
                materialize_existing_primary=False,
            )
            con.commit()

        scalar_read_res = client.post(
            f"/api/recommendations/{scalar_cand_id}/read",
            headers=headers,
            json={"rating": 5},
        )
        assert scalar_read_res.status_code == 200, scalar_read_res.text
        scalar_read_id = int(scalar_read_res.json()["read_id"])

        copy_read_res = client.post(
            f"/api/recommendations/{copy_cand_id}/read",
            headers=headers,
            json={"rating": 5},
        )
        assert copy_read_res.status_code == 200, copy_read_res.text
        copy_read_id = int(copy_read_res.json()["read_id"])

        catalog_res = client.get(
            "/api/shelf-audit/catalog",
            params={"shelf_path": "Living Room > Bookcase A"},
            headers=headers,
        )
        assert catalog_res.status_code == 200, catalog_res.text
        payload = catalog_res.json()

        expected = payload["expected_copies"]
        other = payload["other_copies"]
        assert len(expected) == 2
        expected_by_key = {(item["target_type"], item["target_id"]): item for item in expected}
        assert set(expected_by_key.keys()) == {
            ("read", scalar_read_id),
            ("read", copy_read_id),
        }
        assert expected_by_key[("read", scalar_read_id)]["copy_id"] is None
        assert expected_by_key[("read", copy_read_id)]["copy_id"] == transferred_copy["id"]

        all_entries = [*expected, *other]
        assert not any(
            item["target_type"] == "candidate"
            and item["target_id"] in {scalar_cand_id, copy_cand_id}
            for item in all_entries
        )


def test_shelf_audit_reconcile_rejects_read_candidates_and_rolls_back_atomically(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "shelf_audit_reconcile_read_cand.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    with TestClient(app) as client:
        headers = authenticated_headers()
        with connect() as con:
            valid_read_id = int(
                con.execute(
                    "INSERT INTO reads(title,author,rating,read_at,source,isbn,shelf_location) "
                    "VALUES('A Memory Called Empire','Arkady Martine',5,'2025-10-01','manual','9781250186430','Living Room > Shelf 1')"
                ).lastrowid
            )
            scalar_cand_id = _seed_candidate(
                con,
                title="A Desolation Called Peace",
                author="Arkady Martine",
                isbn13="9781250186461",
                shelf_location="Living Room > Shelf 1",
                owned=1,
            )
            copy_cand_id = _seed_candidate(
                con,
                title="Ancillary Justice",
                author="Ann Leckie",
                isbn13="9780316246620",
                shelf_location="Living Room > Shelf 1",
                owned=1,
            )
            stale_copy = create_book_copy(
                con,
                candidate_id=copy_cand_id,
                isbn="9780316246620",
                shelf_location="Living Room > Shelf 1",
                is_primary=True,
                materialize_existing_primary=False,
            )
            con.commit()

        assert (
            client.post(
                f"/api/recommendations/{scalar_cand_id}/read",
                headers=headers,
                json={"rating": 5},
            ).status_code
            == 200
        )
        assert (
            client.post(
                f"/api/recommendations/{copy_cand_id}/read",
                headers=headers,
                json={"rating": 5},
            ).status_code
            == 200
        )

        # Reject scalar-only read candidate (copy_id=None), copy-backed read candidate (copy_id=None),
        # and copy-backed read candidate with stale transferred copy_id; each must roll back atomically.
        stale_targets = [
            (scalar_cand_id, None),
            (copy_cand_id, None),
            (copy_cand_id, stale_copy["id"]),
        ]
        for target_cand_id, stale_copy_id in stale_targets:
            res = client.post(
                "/api/shelf-audit/reconcile",
                headers=headers,
                json={
                    "shelf_path": "Living Room > Shelf 1",
                    "verified_at": "2026-12-31",
                    "items": [
                        {
                            "target_type": "read",
                            "target_id": valid_read_id,
                            "copy_id": None,
                            "inventory_status": "present",
                            "move_to_shelf": False,
                        },
                        {
                            "target_type": "candidate",
                            "target_id": target_cand_id,
                            "copy_id": stale_copy_id,
                            "inventory_status": "missing",
                            "move_to_shelf": False,
                        },
                    ],
                },
            )
            assert res.status_code == 400, res.text

            with connect() as con:
                read_row = con.execute(
                    "SELECT inventory_status, last_verified_at FROM reads WHERE id=?",
                    (valid_read_id,),
                ).fetchone()
                assert read_row["inventory_status"] is None
                assert read_row["last_verified_at"] is None

                ghost_count = int(
                    con.execute(
                        "SELECT COUNT(*) AS cnt FROM book_copies WHERE candidate_id IN (?, ?)",
                        (scalar_cand_id, copy_cand_id),
                    ).fetchone()["cnt"]
                )
                assert ghost_count == 0

