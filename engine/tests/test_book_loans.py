from __future__ import annotations

import csv
import io
import zipfile
import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from auth_helpers import authenticated_headers

from afterword_engine import database as db_module, profiles
from afterword_engine.config import settings
from afterword_engine.book_loans import (
    ORPHANED_LOAN_BOOK_TITLE,
    fetch_active_loans_by_candidate_ids,
    fetch_loan_ledger,
)
from afterword_engine.database import (
    BOOK_HOLDS_MIGRATION_VERSION,
    BOOK_LOANS_MIGRATION_VERSION,
    BOOK_QUOTES_MIGRATION_VERSION,
    MIGRATIONS,
    OWNED_FORMAT_MIGRATION_VERSION,
    RESCORE_PREDICTIONS_MIGRATION_VERSION,
    connect,
    fetch_book_quotes_map,
    initialize,
    purge_demo_reads,
    reset_profile_history,
    transaction,
)
from afterword_engine.library_export import (
    LIBRARY_CSV_HEADERS,
    build_library_export_payload,
    export_library_csv,
)
from afterword_engine.main import app


@pytest.fixture()
def database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "book-loans.db"))
    monkeypatch.setattr(settings, "backup_dir", str(tmp_path / "backups"))
    initialize(seed_demo=False)
    profiles.initialize_auth()
    return settings.db


def _insert_candidate(
    *,
    title: str,
    author: str,
    status: str = "saved",
    owned: int = 0,
    book_format: str | None = None,
) -> int:
    with transaction() as con:
        cur = con.execute(
            "INSERT INTO candidates "
            "(title, author, status, normalized_key, owned, book_format) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                title,
                author,
                status,
                f"{title.lower()}::{author.lower()}",
                owned,
                book_format,
            ),
        )
        return int(cur.lastrowid)


def _insert_read(
    *,
    title: str,
    author: str,
    rating: float | None = 5.0,
    owned: int = 1,
    book_format: str | None = "print",
) -> int:
    with transaction() as con:
        cur = con.execute(
            "INSERT INTO reads "
            "(title, author, rating, read_at, source, owned, book_format) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (title, author, rating, "2026-01-10", "manual", owned, book_format),
        )
        return int(cur.lastrowid)


def test_migration_from_preceding_schema_creates_book_loans_and_preserves_owned_and_format(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert BOOK_QUOTES_MIGRATION_VERSION > OWNED_FORMAT_MIGRATION_VERSION
    assert BOOK_LOANS_MIGRATION_VERSION > BOOK_QUOTES_MIGRATION_VERSION
    assert BOOK_LOANS_MIGRATION_VERSION < MIGRATIONS[-1][0]

    db_path = tmp_path / "upgrade-preceding.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    monkeypatch.setattr(settings, "backup_dir", "")

    full_migrations = list(MIGRATIONS)
    preceding_migrations = [
        entry for entry in full_migrations if entry[0] < BOOK_LOANS_MIGRATION_VERSION
    ]
    assert preceding_migrations[-1][0] == BOOK_LOANS_MIGRATION_VERSION - 1
    monkeypatch.setattr(db_module, "MIGRATIONS", preceding_migrations)
    initialize(seed_demo=False)

    with transaction() as before_con:
        tables_before = {
            row["name"]
            for row in before_con.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        assert "book_quotes" in tables_before
        assert "book_loans" not in tables_before

        read_cur_1 = before_con.execute(
            "INSERT INTO reads "
            "(title, author, rating, read_at, source, owned, book_format) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("Dune", "Frank Herbert", 5.0, "2025-01-10", "manual", 1, "print"),
        )
        existing_read_1 = int(read_cur_1.lastrowid)
        before_con.execute(
            "INSERT INTO book_quotes "
            "(read_id, quote_text, location_type, location_value, note) "
            "VALUES (?, ?, ?, ?, ?)",
            (
                existing_read_1,
                "Fear is the mind-killer.",
                "page",
                "8",
                "Litany against fear",
            ),
        )
        read_cur_2 = before_con.execute(
            "INSERT INTO reads "
            "(title, author, rating, read_at, source, owned, book_format) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("Piranesi", "Susanna Clarke", 4.5, "2025-02-10", "manual", 0, "ebook"),
        )
        existing_read_2 = int(read_cur_2.lastrowid)

        cand_cur_1 = before_con.execute(
            "INSERT INTO candidates "
            "(title, author, status, note, normalized_key, owned, book_format) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                "Babel",
                "R. F. Kuang",
                "saved",
                "Book club pick",
                "babel::r f kuang",
                1,
                "audiobook",
            ),
        )
        existing_cand_1 = int(cand_cur_1.lastrowid)
        cand_cur_2 = before_con.execute(
            "INSERT INTO candidates "
            "(title, author, status, normalized_key, owned, book_format) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                "The Dispossessed",
                "Ursula K. Le Guin",
                "saved",
                "the dispossessed::ursula k le guin",
                0,
                None,
            ),
        )
        existing_cand_2 = int(cand_cur_2.lastrowid)

    monkeypatch.setattr(db_module, "MIGRATIONS", full_migrations)
    initialize(seed_demo=False)
    # Replay initialization to verify upgrade idempotency on populated data.
    initialize(seed_demo=False)

    with connect() as check_con:
        assert check_con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert check_con.execute("PRAGMA foreign_key_check").fetchall() == []

        tables = {
            row["name"]
            for row in check_con.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        assert "book_quotes" in tables
        assert "book_loans" in tables

        columns = {
            row["name"]
            for row in check_con.execute("PRAGMA table_info(book_loans)").fetchall()
        }
        assert columns == {
            "id",
            "candidate_id",
            "read_id",
            "direction",
            "counterparty",
            "loaned_at",
            "due_at",
            "returned_at",
            "note",
            "hold_status",
            "queue_position",
            "estimated_wait_days",
            "pickup_expires_at",
            "created_at",
            "updated_at",
        }

        indexes = {
            row["name"]
            for row in check_con.execute(
                "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='book_loans'"
            ).fetchall()
        }
        assert {
            "idx_book_loans_candidate_id",
            "idx_book_loans_read_id",
            "idx_book_loans_returned_at",
            "idx_book_loans_active_candidate",
            "idx_book_loans_active_read",
        }.issubset(indexes)

        applied = {
            int(row["version"])
            for row in check_con.execute("SELECT version FROM schema_migrations").fetchall()
        }
        assert BOOK_QUOTES_MIGRATION_VERSION in applied
        assert BOOK_LOANS_MIGRATION_VERSION in applied

        reads_after = {
            int(row["id"]): (int(row["owned"]), row["book_format"])
            for row in check_con.execute(
                "SELECT id, owned, book_format FROM reads"
            ).fetchall()
        }
        assert reads_after[existing_read_1] == (1, "print")
        assert reads_after[existing_read_2] == (0, "ebook")

        cands_after = {
            int(row["id"]): (int(row["owned"]), row["book_format"], str(row["note"] or ""))
            for row in check_con.execute(
                "SELECT id, owned, book_format, note FROM candidates"
            ).fetchall()
        }
        assert cands_after[existing_cand_1] == (1, "audiobook", "Book club pick")
        assert cands_after[existing_cand_2] == (0, None, "")

        quotes_after = fetch_book_quotes_map(check_con, [existing_read_1]).get(
            existing_read_1, []
        )
        assert len(quotes_after) == 1
        assert quotes_after[0]["quote_text"] == "Fear is the mind-killer."
        assert quotes_after[0]["location_type"] == "page"
        assert quotes_after[0]["location_value"] == "8"
        assert quotes_after[0]["note"] == "Litany against fear"

    # Attach an active loan on the same upgraded read that holds the pre-existing quote + note,
    # then verify quote access, reading-history hydration, and CSV/JSON export columns together.
    profiles.initialize_auth()
    headers = authenticated_headers()
    with TestClient(app) as client:
        loan_res = client.put(
            f"/api/reading-history/{existing_read_1}/loan",
            json={
                "direction": "lent",
                "counterparty": "Paul",
                "loaned_at": "2026-12-01",
                "due_at": "2026-12-22",
                "note": "Hardcover edition",
            },
            headers=headers,
        )
        assert loan_res.status_code == 200
        assert loan_res.json()["job_id"] is None

        quotes_search = client.get("/api/quotes?q=Litany", headers=headers)
        assert quotes_search.status_code == 200
        assert quotes_search.json()["total"] == 1
        assert quotes_search.json()["quotes"][0]["note"] == "Litany against fear"

        history_res = client.get("/api/reading-history", headers=headers)
        assert history_res.status_code == 200
        dune_item = next(
            item for item in history_res.json() if item["id"] == existing_read_1
        )
        assert dune_item["quote_count"] == 1
        assert dune_item["quotes"][0]["quote_text"] == "Fear is the mind-killer."
        assert dune_item["quotes"][0]["note"] == "Litany against fear"
        assert dune_item["active_loan"]["direction"] == "lent"
        assert dune_item["active_loan"]["counterparty"] == "Paul"

        csv_res = client.get("/api/export/library?format=csv", headers=headers)
        assert csv_res.status_code == 200
        raw_rows = list(csv.reader(io.StringIO(csv_res.text)))
        assert tuple(raw_rows[0]) == LIBRARY_CSV_HEADERS
        for row in raw_rows[1:]:
            assert len(row) == len(LIBRARY_CSV_HEADERS)

        csv_by_title = {
            row["Title"]: row for row in csv.DictReader(io.StringIO(csv_res.text))
        }
        dune_csv = csv_by_title["Dune"]
        assert dune_csv["Owned"] == "true"
        assert dune_csv["Format"] == "print"
        assert dune_csv["Quote Count"] == "1"
        assert dune_csv["Quotes"] == "[p. 8] Fear is the mind-killer. — Litany against fear"
        assert dune_csv["Loan Direction"] == "lent"
        assert dune_csv["Loan Counterparty"] == "Paul"
        assert dune_csv["Loaned At"] == "2026-12-01"
        assert dune_csv["Loan Due At"] == "2026-12-22"
        assert dune_csv["Loan Note"] == "Hardcover edition"

        json_res = client.get("/api/export/library?format=json", headers=headers)
        assert json_res.status_code == 200
        dune_json = next(
            item for item in json_res.json()["reads"] if item["title"] == "Dune"
        )
        assert len(dune_json["quotes"]) == 1
        assert dune_json["quotes"][0]["note"] == "Litany against fear"
        assert dune_json["active_loan"] == {
            "direction": "lent",
            "counterparty": "Paul",
            "loaned_at": "2026-12-01",
            "due_at": "2026-12-22",
            "note": "Hardcover edition",
        }


def test_active_loan_uniqueness_and_historical_loans(database: str) -> None:
    candidate_id = _insert_candidate(title="Piranesi", author="Susanna Clarke")
    read_id = _insert_read(title="Dune", author="Frank Herbert")

    with transaction() as con:
        con.execute(
            "INSERT INTO book_loans (candidate_id, direction, counterparty, loaned_at) "
            "VALUES (?, 'borrowed', 'Public Library', '2026-12-01')",
            (candidate_id,),
        )
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(
                "INSERT INTO book_loans (candidate_id, direction, counterparty, loaned_at) "
                "VALUES (?, 'lent', 'Alex', '2026-12-02')",
                (candidate_id,),
            )
        # Returned loans do not block creating a new active loan.
        con.execute(
            "UPDATE book_loans SET returned_at='2026-12-10' WHERE candidate_id=?",
            (candidate_id,),
        )
        con.execute(
            "INSERT INTO book_loans (candidate_id, direction, counterparty, loaned_at) "
            "VALUES (?, 'lent', 'Sam', '2026-12-11')",
            (candidate_id,),
        )

        con.execute(
            "INSERT INTO book_loans (read_id, direction, counterparty, loaned_at) "
            "VALUES (?, 'lent', 'Jamie', '2026-12-01')",
            (read_id,),
        )
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(
                "INSERT INTO book_loans (read_id, direction, counterparty, loaned_at) "
                "VALUES (?, 'lent', 'Taylor', '2026-12-03')",
                (read_id,),
            )


def test_candidate_and_read_loan_endpoints_and_no_rescoring(database: str) -> None:
    candidate_id = _insert_candidate(title="The Dispossessed", author="Ursula K. Le Guin")
    other_candidate_id = _insert_candidate(title="Lathe of Heaven", author="Ursula K. Le Guin")
    read_id = _insert_read(title="The Left Hand of Darkness", author="Ursula K. Le Guin")

    with TestClient(app) as client:
        headers = authenticated_headers()

        # Validation failures
        bad_dir = client.put(
            f"/api/recommendations/{candidate_id}/loan",
            json={"direction": "stolen", "counterparty": "Library"},
            headers=headers,
        )
        assert bad_dir.status_code == 400

        empty_cp = client.put(
            f"/api/recommendations/{candidate_id}/loan",
            json={"direction": "borrowed", "counterparty": "   "},
            headers=headers,
        )
        assert empty_cp.status_code == 400

        bad_date = client.put(
            f"/api/recommendations/{candidate_id}/loan",
            json={
                "direction": "borrowed",
                "counterparty": "Libby",
                "loaned_at": "12/18/2026",
            },
            headers=headers,
        )
        assert bad_date.status_code == 400

        bad_due = client.put(
            f"/api/recommendations/{candidate_id}/loan",
            json={
                "direction": "borrowed",
                "counterparty": "Libby",
                "loaned_at": "2026-12-01",
                "due_at": "2026-02-30",
            },
            headers=headers,
        )
        assert bad_due.status_code == 400

        # Create active loan on shortlist candidate
        created = client.put(
            f"/api/recommendations/{candidate_id}/loan",
            json={
                "direction": "borrowed",
                "counterparty": "  Seattle Public Library  ",
                "loaned_at": "2026-12-10",
                "due_at": "2026-12-22",
                "note": "  Libby 14-day checkout  ",
            },
            headers=headers,
        )
        assert created.status_code == 200
        body = created.json()
        assert body["job_id"] is None
        assert body["active_loan"]["direction"] == "borrowed"
        assert body["active_loan"]["counterparty"] == "Seattle Public Library"
        assert body["active_loan"]["loaned_at"] == "2026-12-10"
        assert body["active_loan"]["due_at"] == "2026-12-22"
        assert body["active_loan"]["note"] == "Libby 14-day checkout"
        assert body["active_loan"]["returned_at"] is None

        # Update existing active loan in place
        updated = client.put(
            f"/api/recommendations/{candidate_id}/loan",
            json={
                "direction": "borrowed",
                "counterparty": "Seattle Public Library",
                "loaned_at": "2026-12-10",
                "due_at": "2026-12-24",
                "note": "Renewed",
            },
            headers=headers,
        )
        assert updated.status_code == 200
        assert updated.json()["active_loan"]["id"] == body["active_loan"]["id"]
        assert updated.json()["active_loan"]["due_at"] == "2026-12-24"

        # Filter shortlist by on_loan_only=true
        filtered = client.get(
            "/api/recommendations?status=saved&on_loan_only=true",
            headers=headers,
        )
        assert filtered.status_code == 200
        items = filtered.json()
        assert [item["id"] for item in items] == [candidate_id]
        assert items[0]["active_loan"]["counterparty"] == "Seattle Public Library"

        # Without filter, both appear and the other has active_loan=None
        unfiltered = client.get("/api/recommendations?status=saved", headers=headers)
        assert unfiltered.status_code == 200
        by_id = {item["id"]: item for item in unfiltered.json()}
        assert by_id[candidate_id]["active_loan"]["due_at"] == "2026-12-24"
        assert by_id[other_candidate_id]["active_loan"] is None

        # Create active loan on reading history item
        read_loan = client.put(
            f"/api/reading-history/{read_id}/loan",
            json={
                "direction": "lent",
                "counterparty": "Maya",
                "loaned_at": "2026-12-12",
                "due_at": "2026-12-21",
                "note": "Paperback copy",
            },
            headers=headers,
        )
        assert read_loan.status_code == 200
        assert read_loan.json()["job_id"] is None
        assert read_loan.json()["active_loan"]["direction"] == "lent"
        assert read_loan.json()["active_loan"]["counterparty"] == "Maya"

        history_resp = client.get("/api/reading-history", headers=headers)
        assert history_resp.status_code == 200
        history_by_id = {item["id"]: item for item in history_resp.json()}
        assert history_by_id[read_id]["active_loan"]["counterparty"] == "Maya"

        # Mark read loan returned
        ret_resp = client.post(
            f"/api/reading-history/{read_id}/loan/return",
            headers=headers,
        )
        assert ret_resp.status_code == 200
        assert ret_resp.json()["active_loan"] is None
        assert ret_resp.json()["returned_loan"]["returned_at"] is not None
        assert ret_resp.json()["job_id"] is None

        history_after = client.get("/api/reading-history", headers=headers)
        assert history_after.status_code == 200
        assert {i["id"]: i for i in history_after.json()}[read_id]["active_loan"] is None

        # Marking returned again returns 404
        ret_again = client.post(
            f"/api/reading-history/{read_id}/loan/return",
            headers=headers,
        )
        assert ret_again.status_code == 404

        # Verify no background rescoring jobs were enqueued
        with connect() as con:
            job_count = con.execute("SELECT COUNT(*) AS c FROM jobs").fetchone()["c"]
            assert job_count == 0


def test_shortlist_to_read_promotion_preserves_active_loan(database: str) -> None:
    candidate_id = _insert_candidate(
        title="A Memory Called Empire",
        author="Arkady Martine",
        status="saved",
        owned=0,
        book_format="ebook",
    )

    with TestClient(app) as client:
        headers = authenticated_headers()

        loan_resp = client.put(
            f"/api/recommendations/{candidate_id}/loan",
            json={
                "direction": "borrowed",
                "counterparty": "Brooklyn Public Library",
                "loaned_at": "2026-12-05",
                "due_at": "2026-12-26",
                "note": "Libby hold",
            },
            headers=headers,
        )
        assert loan_resp.status_code == 200
        original_loan_id = loan_resp.json()["active_loan"]["id"]

        # Promote shortlist candidate to Reading History via mark-read
        mark_read = client.post(
            f"/api/recommendations/{candidate_id}/read",
            json={"rating": 5.0},
            headers=headers,
        )
        assert mark_read.status_code == 200

        history = client.get("/api/reading-history", headers=headers).json()
        promoted = next(item for item in history if item["title"] == "A Memory Called Empire")
        assert promoted["active_loan"] is not None
        assert promoted["active_loan"]["id"] == original_loan_id
        assert promoted["active_loan"]["candidate_id"] == candidate_id
        assert promoted["active_loan"]["read_id"] == promoted["id"]
        assert promoted["active_loan"]["direction"] == "borrowed"
        assert promoted["active_loan"]["counterparty"] == "Brooklyn Public Library"
        assert promoted["active_loan"]["loaned_at"] == "2026-12-05"
        assert promoted["active_loan"]["due_at"] == "2026-12-26"

        # Reader can mark it returned from Reading History
        returned = client.post(
            f"/api/reading-history/{promoted['id']}/loan/return",
            headers=headers,
        )
        assert returned.status_code == 200
        assert returned.json()["active_loan"] is None


def test_library_exports_include_active_loans_and_neutralize_csv_formulas(
    database: str,
) -> None:
    read_id = _insert_read(title="Hyperion", author="Dan Simmons")
    cand_id = _insert_candidate(title="Babel", author="R. F. Kuang")

    with transaction() as con:
        con.execute(
            "INSERT INTO book_loans "
            "(read_id, direction, counterparty, loaned_at, due_at, note) "
            "VALUES (?, 'lent', '=CMD|\"/C calc\"!A0', '2026-12-01', '2026-12-20', '+SUM(1,2) note')",
            (read_id,),
        )
        con.execute(
            "INSERT INTO book_loans "
            "(candidate_id, direction, counterparty, loaned_at, due_at, note) "
            "VALUES (?, 'borrowed', '@Libby', '2026-12-10', '2026-12-24', '-check due date')",
            (cand_id,),
        )

    payload = build_library_export_payload()
    read_export = next(r for r in payload["reads"] if r["title"] == "Hyperion")
    assert read_export["active_loan"] == {
        "direction": "lent",
        "counterparty": '=CMD|"/C calc"!A0',
        "loaned_at": "2026-12-01",
        "due_at": "2026-12-20",
        "note": "+SUM(1,2) note",
    }
    shortlist_export = next(s for s in payload["shortlist"] if s["title"] == "Babel")
    assert shortlist_export["active_loan"] == {
        "direction": "borrowed",
        "counterparty": "@Libby",
        "loaned_at": "2026-12-10",
        "due_at": "2026-12-24",
        "note": "-check due date",
    }

    csv_text = export_library_csv(payload)
    rows = list(csv.reader(io.StringIO(csv_text)))
    assert tuple(rows[0]) == LIBRARY_CSV_HEADERS
    owned = LIBRARY_CSV_HEADERS.index("Owned")
    loan = LIBRARY_CSV_HEADERS.index("Loan Direction")
    assert LIBRARY_CSV_HEADERS[owned : owned + 4] + LIBRARY_CSV_HEADERS[loan : loan + 5] == (
        "Owned",
        "Format",
        "Quote Count",
        "Quotes",
        "Loan Direction",
        "Loan Counterparty",
        "Loaned At",
        "Loan Due At",
        "Loan Note",
    )
    for row in rows[1:]:
        assert len(row) == len(LIBRARY_CSV_HEADERS)

    by_title = {row[0]: row for row in rows[1:]}
    hyperion_row = by_title["Hyperion"]
    assert hyperion_row[owned : owned + 4] + hyperion_row[loan : loan + 5] == [
        "true",
        "print",
        "0",
        "",
        "lent",
        "'=CMD|\"/C calc\"!A0",
        "2026-12-01",
        "2026-12-20",
        "'+SUM(1,2) note",
    ]
    babel_row = by_title["Babel"]
    assert babel_row[owned : owned + 4] + babel_row[loan : loan + 5] == [
        "false",
        "",
        "",
        "",
        "borrowed",
        "'@Libby",
        "2026-12-10",
        "2026-12-24",
        "'-check due date",
    ]


def test_delete_reading_history_entry_cleans_read_only_loans_and_preserves_candidate_loans(
    database,
) -> None:
    read_only_id = _insert_read(title="Read Only Loan Book", author="Author One")
    read_dual_id = _insert_read(title="Dual Linked Loan Book", author="Author Two")
    read_other_id = _insert_read(title="Other Read Book", author="Author Three")
    read_no_table_id = _insert_read(title="No Table Read Book", author="Author Four")
    cand_dual_id = _insert_candidate(title="Dual Linked Loan Book", author="Author Two", status="saved")
    cand_only_id = _insert_candidate(title="Candidate Only Loan Book", author="Author Five", status="saved")

    with transaction() as con:
        active_read_only_loan_id = int(
            con.execute(
                "INSERT INTO book_loans "
                "(read_id, direction, counterparty, loaned_at, note) "
                "VALUES (?, 'lent', 'Alex', '2026-11-01', 'Active read-only')",
                (read_only_id,),
            ).lastrowid
        )
        returned_read_only_loan_id = int(
            con.execute(
                "INSERT INTO book_loans "
                "(read_id, direction, counterparty, loaned_at, returned_at, note) "
                "VALUES (?, 'borrowed', 'Library', '2026-10-01', '2026-10-15', 'Returned read-only')",
                (read_only_id,),
            ).lastrowid
        )
        dual_loan_id = int(
            con.execute(
                "INSERT INTO book_loans "
                "(candidate_id, read_id, direction, counterparty, loaned_at, note) "
                "VALUES (?, ?, 'lent', 'Sam', '2026-11-05', 'Promoted dual-linked')",
                (cand_dual_id, read_dual_id),
            ).lastrowid
        )
        dual_returned_read_only_loan_id = int(
            con.execute(
                "INSERT INTO book_loans "
                "(read_id, direction, counterparty, loaned_at, returned_at, note) "
                "VALUES (?, 'lent', 'Pat', '2026-09-01', '2026-09-10', 'Returned on dual read')",
                (read_dual_id,),
            ).lastrowid
        )
        other_read_loan_id = int(
            con.execute(
                "INSERT INTO book_loans "
                "(read_id, direction, counterparty, loaned_at, note) "
                "VALUES (?, 'lent', 'Taylor', '2026-11-10', 'Other read active')",
                (read_other_id,),
            ).lastrowid
        )
        cand_only_loan_id = int(
            con.execute(
                "INSERT INTO book_loans "
                "(candidate_id, direction, counterparty, loaned_at, note) "
                "VALUES (?, 'borrowed', 'Libby', '2026-11-12', 'Candidate only active')",
                (cand_only_id,),
            ).lastrowid
        )

    headers = authenticated_headers()
    with TestClient(app) as client:
        res_1 = client.delete(f"/api/reading-history/{read_only_id}", headers=headers)
        assert res_1.status_code == 200
        res_2 = client.delete(f"/api/reading-history/{read_dual_id}", headers=headers)
        assert res_2.status_code == 200

        with connect() as con:
            remaining = {
                int(row["id"]): dict(row)
                for row in con.execute(
                    "SELECT id, candidate_id, read_id, returned_at FROM book_loans"
                ).fetchall()
            }
            assert active_read_only_loan_id not in remaining
            assert returned_read_only_loan_id not in remaining
            assert dual_returned_read_only_loan_id not in remaining
            assert set(remaining) == {dual_loan_id, other_read_loan_id, cand_only_loan_id}
            assert remaining[dual_loan_id]["candidate_id"] == cand_dual_id
            assert remaining[dual_loan_id]["read_id"] is None
            assert remaining[dual_loan_id]["returned_at"] is None
            assert remaining[other_read_loan_id]["read_id"] == read_other_id
            assert remaining[cand_only_loan_id]["candidate_id"] == cand_only_id

            orphan_count = int(
                con.execute(
                    "SELECT COUNT(*) FROM book_loans WHERE candidate_id IS NULL AND read_id IS NULL"
                ).fetchone()[0]
            )
            assert orphan_count == 0

        with transaction() as con:
            con.execute("DROP TABLE book_loans")

        res_3 = client.delete(f"/api/reading-history/{read_no_table_id}", headers=headers)
        assert res_3.status_code == 200


def test_reset_profile_history_cleans_read_only_and_orphaned_loans_while_preserving_candidate_loans(
    database,
) -> None:
    read_1_id = _insert_read(title="Reset Read One", author="Author One")
    read_2_id = _insert_read(title="Reset Read Two", author="Author Two")
    cand_dual_id = _insert_candidate(title="Reset Read Two", author="Author Two", status="saved")
    cand_only_id = _insert_candidate(title="Reset Shortlist Book", author="Author Three", status="imported")

    with transaction() as con:
        con.execute(
            "INSERT INTO book_loans (read_id, direction, counterparty, loaned_at, note) "
            "VALUES (?, 'lent', 'Jordan', '2026-11-01', 'Active read-only')",
            (read_1_id,),
        )
        con.execute(
            "INSERT INTO book_loans (read_id, direction, counterparty, loaned_at, returned_at, note) "
            "VALUES (?, 'borrowed', 'Library', '2026-10-01', '2026-10-12', 'Returned read-only')",
            (read_1_id,),
        )
        con.execute(
            "INSERT INTO book_loans (candidate_id, read_id, direction, counterparty, loaned_at, note) "
            "VALUES (NULL, NULL, 'lent', 'Ghost Active', '2026-08-01', 'Pre-existing active orphan')"
        )
        con.execute(
            "INSERT INTO book_loans (candidate_id, read_id, direction, counterparty, loaned_at, returned_at, note) "
            "VALUES (NULL, NULL, 'borrowed', 'Ghost Returned', '2026-07-01', '2026-07-15', 'Pre-existing returned orphan')"
        )
        dual_loan_id = int(
            con.execute(
                "INSERT INTO book_loans (candidate_id, read_id, direction, counterparty, loaned_at, note) "
                "VALUES (?, ?, 'lent', 'Morgan', '2026-11-08', 'Promoted dual-linked')",
                (cand_dual_id, read_2_id),
            ).lastrowid
        )
        cand_only_loan_id = int(
            con.execute(
                "INSERT INTO book_loans (candidate_id, direction, counterparty, loaned_at, note) "
                "VALUES (?, 'borrowed', 'Friend', '2026-11-09', 'Candidate-only')",
                (cand_only_id,),
            ).lastrowid
        )

    summary = reset_profile_history()
    assert summary["reset"] is True
    assert summary["reads_removed"] == 2

    with connect() as con:
        remaining = {
            int(row["id"]): dict(row)
            for row in con.execute(
                "SELECT id, candidate_id, read_id, returned_at, counterparty FROM book_loans"
            ).fetchall()
        }
        assert set(remaining) == {dual_loan_id, cand_only_loan_id}
        assert remaining[dual_loan_id]["candidate_id"] == cand_dual_id
        assert remaining[dual_loan_id]["read_id"] is None
        assert remaining[dual_loan_id]["returned_at"] is None
        assert remaining[cand_only_loan_id]["candidate_id"] == cand_only_id
        assert remaining[cand_only_loan_id]["read_id"] is None

        active_by_candidate = fetch_active_loans_by_candidate_ids(
            con, [cand_dual_id, cand_only_id]
        )
        assert set(active_by_candidate) == {cand_dual_id, cand_only_id}

    with transaction() as con:
        con.execute("DROP TABLE book_loans")

    summary_no_table = reset_profile_history()
    assert summary_no_table["reset"] is True


def test_purge_demo_reads_deletes_read_only_demo_loans_and_preserves_candidate_and_real_loans(
    database,
) -> None:
    real_read_id = _insert_read(title="Real Read", author="Real Author")
    cand_dual_id = _insert_candidate(title="Demo Dual Book", author="Demo Author Two", status="saved")
    cand_only_id = _insert_candidate(title="Shortlist Book", author="Shortlist Author", status="imported")

    with transaction() as con:
        demo_read_1_id = int(
            con.execute(
                "INSERT INTO reads (title, author, rating, read_at, source, owned, book_format) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                ("Demo Read One", "Demo Author One", 5.0, "2026-01-10", "demo", 1, "print"),
            ).lastrowid
        )
        demo_read_2_id = int(
            con.execute(
                "INSERT INTO reads (title, author, rating, read_at, source, owned, book_format) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                ("Demo Dual Book", "Demo Author Two", 4.5, "2026-01-12", "demo", 1, "print"),
            ).lastrowid
        )
        con.execute(
            "INSERT INTO book_loans (read_id, direction, counterparty, loaned_at, note) "
            "VALUES (?, 'lent', 'Jordan', '2026-11-01', 'Active demo read-only')",
            (demo_read_1_id,),
        )
        con.execute(
            "INSERT INTO book_loans (read_id, direction, counterparty, loaned_at, returned_at, note) "
            "VALUES (?, 'borrowed', 'Library', '2026-10-01', '2026-10-12', 'Returned demo read-only')",
            (demo_read_1_id,),
        )
        dual_loan_id = int(
            con.execute(
                "INSERT INTO book_loans (candidate_id, read_id, direction, counterparty, loaned_at, note) "
                "VALUES (?, ?, 'lent', 'Morgan', '2026-11-08', 'Demo dual-linked')",
                (cand_dual_id, demo_read_2_id),
            ).lastrowid
        )
        cand_only_loan_id = int(
            con.execute(
                "INSERT INTO book_loans (candidate_id, direction, counterparty, loaned_at, note) "
                "VALUES (?, 'borrowed', 'Friend', '2026-11-09', 'Candidate-only')",
                (cand_only_id,),
            ).lastrowid
        )
        real_read_loan_id = int(
            con.execute(
                "INSERT INTO book_loans (read_id, direction, counterparty, loaned_at, note) "
                "VALUES (?, 'lent', 'Taylor', '2026-11-10', 'Real read loan')",
                (real_read_id,),
            ).lastrowid
        )

        purged = purge_demo_reads(con)
        assert purged == 2

    with connect() as con:
        remaining = {
            int(row["id"]): dict(row)
            for row in con.execute(
                "SELECT id, candidate_id, read_id, returned_at, counterparty FROM book_loans"
            ).fetchall()
        }
        assert set(remaining) == {dual_loan_id, cand_only_loan_id, real_read_loan_id}
        assert remaining[dual_loan_id]["candidate_id"] == cand_dual_id
        assert remaining[dual_loan_id]["read_id"] is None
        assert remaining[dual_loan_id]["returned_at"] is None
        assert remaining[cand_only_loan_id]["candidate_id"] == cand_only_id
        assert remaining[cand_only_loan_id]["read_id"] is None
        assert remaining[real_read_loan_id]["candidate_id"] is None
        assert remaining[real_read_loan_id]["read_id"] == real_read_id

    with transaction() as con:
        con.execute("DROP TABLE book_loans")
        con.execute(
            "INSERT INTO reads (title, author, rating, read_at, source) "
            "VALUES ('Demo Without Loans Table', 'Demo Author', 4.0, '2026-01-15', 'demo')"
        )
        assert purge_demo_reads(con) == 1


def test_migration_v73_to_v75_preserves_existing_loans_and_enforces_hold_constraints(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert BOOK_HOLDS_MIGRATION_VERSION == 75
    assert BOOK_HOLDS_MIGRATION_VERSION == RESCORE_PREDICTIONS_MIGRATION_VERSION + 2

    db_path = tmp_path / "upgrade-v73-to-v75.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    monkeypatch.setattr(settings, "backup_dir", "")

    full_migrations = list(MIGRATIONS)
    v73_migrations = [
        entry for entry in full_migrations if entry[0] <= RESCORE_PREDICTIONS_MIGRATION_VERSION
    ]
    assert v73_migrations[-1][0] == RESCORE_PREDICTIONS_MIGRATION_VERSION
    monkeypatch.setattr(db_module, "MIGRATIONS", v73_migrations)
    initialize(seed_demo=False)

    with transaction() as before_con:
        cand_id = int(
            before_con.execute(
                "INSERT INTO candidates (title, author, status, normalized_key) "
                "VALUES ('Hyperion', 'Dan Simmons', 'saved', 'hyperion::dan simmons')"
            ).lastrowid
        )
        read_id = int(
            before_con.execute(
                "INSERT INTO reads (title, author, rating, read_at, source) "
                "VALUES ('Piranesi', 'Susanna Clarke', 5.0, '2026-01-10', 'manual')"
            ).lastrowid
        )
        before_con.execute(
            "INSERT INTO book_loans (candidate_id, direction, counterparty, loaned_at, due_at, note) "
            "VALUES (?, 'borrowed', 'Central Library', '2026-12-01', '2026-12-15', 'Libby copy')",
            (cand_id,),
        )
        before_con.execute(
            "INSERT INTO book_loans (read_id, direction, counterparty, loaned_at, note) "
            "VALUES (?, 'lent', 'Maya', '2026-12-02', 'Hardcover')",
            (read_id,),
        )

    monkeypatch.setattr(db_module, "MIGRATIONS", full_migrations)
    initialize(seed_demo=False)
    # Re-run initialize to confirm idempotency
    initialize(seed_demo=False)

    with connect() as con:
        assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert con.execute("PRAGMA foreign_key_check").fetchall() == []

        rows = {
            row["counterparty"]: dict(row)
            for row in con.execute("SELECT * FROM book_loans").fetchall()
        }
        assert set(rows) == {"Central Library", "Maya"}
        assert rows["Central Library"]["direction"] == "borrowed"
        assert rows["Central Library"]["due_at"] == "2026-12-15"
        assert rows["Central Library"]["hold_status"] is None
        assert rows["Maya"]["direction"] == "lent"
        assert rows["Maya"]["note"] == "Hardcover"

        with pytest.raises(sqlite3.IntegrityError):
            con.execute(
                "INSERT INTO book_loans (direction, counterparty, loaned_at) "
                "VALUES ('invalid_dir', 'Test', '2026-12-10')"
            )
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(
                "INSERT INTO book_loans (direction, counterparty, loaned_at, hold_status) "
                "VALUES ('hold', 'Libby', '2026-12-10', 'bogus_status')"
            )


def test_library_hold_lifecycle_checkout_cancel_and_filters(database: str) -> None:
    hold_cand_id = _insert_candidate(title="The Left Hand of Darkness", author="Ursula K. Le Guin")
    borrowed_cand_id = _insert_candidate(title="Ancillary Justice", author="Ann Leckie")
    plain_cand_id = _insert_candidate(title="A Memory Called Empire", author="Arkady Martine")
    read_id = _insert_read(title="The Goblin Emperor", author="Katherine Addison")

    with TestClient(app) as client:
        headers = authenticated_headers()

        # Validation errors on bad hold fields
        for bad_payload in (
            {"direction": "hold", "counterparty": "Libby", "hold_status": "expired"},
            {"direction": "hold", "counterparty": "Libby", "queue_position": 0},
            {"direction": "hold", "counterparty": "Libby", "queue_position": -2},
            {"direction": "hold", "counterparty": "Libby", "estimated_wait_days": -1},
            {"direction": "hold", "counterparty": "Libby", "pickup_expires_at": "2026-02-30"},
        ):
            bad_res = client.put(
                f"/api/recommendations/{hold_cand_id}/loan",
                json=bad_payload,
                headers=headers,
            )
            assert bad_res.status_code in (400, 422)

        # Save a library hold on shortlist candidate
        hold_res = client.put(
            f"/api/recommendations/{hold_cand_id}/loan",
            json={
                "direction": "hold",
                "counterparty": "Seattle Public Library",
                "loaned_at": "2026-12-18",
                "hold_status": "waiting",
                "queue_position": 4,
                "estimated_wait_days": 14,
                "pickup_expires_at": None,
                "note": "Libby audiobook",
            },
            headers=headers,
        )
        assert hold_res.status_code == 200
        hold_loan = hold_res.json()["active_loan"]
        assert hold_loan["direction"] == "hold"
        assert hold_loan["counterparty"] == "Seattle Public Library"
        assert hold_loan["hold_status"] == "waiting"
        assert hold_loan["queue_position"] == 4
        assert hold_loan["estimated_wait_days"] == 14
        assert hold_loan["pickup_expires_at"] is None
        assert hold_loan["due_at"] is None

        # Save a borrowed loan on another candidate
        borrowed_res = client.put(
            f"/api/recommendations/{borrowed_cand_id}/loan",
            json={
                "direction": "borrowed",
                "counterparty": "King County Library",
                "loaned_at": "2026-12-15",
                "due_at": "2026-12-29",
            },
            headers=headers,
        )
        assert borrowed_res.status_code == 200

        # on_hold_only returns only the hold candidate
        holds_only = client.get(
            "/api/recommendations?status=saved&on_hold_only=true",
            headers=headers,
        )
        assert holds_only.status_code == 200
        assert [item["id"] for item in holds_only.json()] == [hold_cand_id]

        # on_loan_only returns only borrowed/lent candidates (excludes holds)
        loans_only = client.get(
            "/api/recommendations?status=saved&on_loan_only=true",
            headers=headers,
        )
        assert loans_only.status_code == 200
        assert [item["id"] for item in loans_only.json()] == [borrowed_cand_id]

        # Both flags together return both active holds and active loans
        both = client.get(
            "/api/recommendations?status=saved&on_loan_only=true&on_hold_only=true",
            headers=headers,
        )
        assert both.status_code == 200
        assert {item["id"] for item in both.json()} == {hold_cand_id, borrowed_cand_id}

        # Checkout on a candidate without an active hold returns 404
        missing_checkout = client.post(
            f"/api/recommendations/{borrowed_cand_id}/loan/checkout",
            headers=headers,
        )
        assert missing_checkout.status_code == 404
        plain_checkout = client.post(
            f"/api/recommendations/{plain_cand_id}/loan/checkout",
            headers=headers,
        )
        assert plain_checkout.status_code == 404

        # Update hold to ready with pickup window, then check it out
        ready_res = client.put(
            f"/api/recommendations/{hold_cand_id}/loan",
            json={
                "direction": "hold",
                "counterparty": "Seattle Public Library",
                "loaned_at": "2026-12-18",
                "hold_status": "ready",
                "pickup_expires_at": "2026-12-25",
                "note": "Libby audiobook",
            },
            headers=headers,
        )
        assert ready_res.status_code == 200
        assert ready_res.json()["active_loan"]["hold_status"] == "ready"
        assert ready_res.json()["active_loan"]["pickup_expires_at"] == "2026-12-25"

        checkout_res = client.post(
            f"/api/recommendations/{hold_cand_id}/loan/checkout",
            json={"loaned_at": "2026-12-22", "due_at": "2027-01-05"},
            headers=headers,
        )
        assert checkout_res.status_code == 200
        checked_out = checkout_res.json()["active_loan"]
        assert checked_out["id"] == hold_loan["id"]
        assert checked_out["direction"] == "borrowed"
        assert checked_out["counterparty"] == "Seattle Public Library"
        assert checked_out["loaned_at"] == "2026-12-22"
        assert checked_out["due_at"] == "2027-01-05"
        assert checked_out["note"] == "Libby audiobook"
        assert checked_out["hold_status"] is None
        assert checked_out["queue_position"] is None
        assert checked_out["estimated_wait_days"] is None
        assert checked_out["pickup_expires_at"] is None

        # Reading history hold: save, suspend, checkout, and cancel via /return
        read_hold_res = client.put(
            f"/api/reading-history/{read_id}/loan",
            json={
                "direction": "hold",
                "counterparty": "Libby",
                "loaned_at": "2026-12-19",
                "hold_status": "suspended",
                "queue_position": 2,
                "estimated_wait_days": 7,
                "note": "Re-read hold",
            },
            headers=headers,
        )
        assert read_hold_res.status_code == 200
        assert read_hold_res.json()["active_loan"]["hold_status"] == "suspended"

        # Cancel hold via /return
        cancel_res = client.post(
            f"/api/reading-history/{read_id}/loan/return",
            headers=headers,
        )
        assert cancel_res.status_code == 200
        assert cancel_res.json()["active_loan"] is None
        assert cancel_res.json()["returned_loan"]["direction"] == "hold"
        assert cancel_res.json()["returned_loan"]["returned_at"] is not None

        # Checkout on reading history without active hold returns 404
        assert (
            client.post(
                f"/api/reading-history/{read_id}/loan/checkout",
                headers=headers,
            ).status_code
            == 404
        )


def test_library_hold_survives_promotion_and_exports(database: str) -> None:
    cand_id = _insert_candidate(title="The City & The City", author="China Mieville")
    read_id = _insert_read(title="Embassytown", author="China Mieville")

    with TestClient(app) as client:
        headers = authenticated_headers()

        hold_res = client.put(
            f"/api/recommendations/{cand_id}/loan",
            json={
                "direction": "hold",
                "counterparty": "Brooklyn Public Library",
                "loaned_at": "2026-12-18",
                "hold_status": "ready",
                "queue_position": 1,
                "estimated_wait_days": 0,
                "pickup_expires_at": "2026-12-24",
                "note": "Branch pickup",
            },
            headers=headers,
        )
        assert hold_res.status_code == 200

        read_hold_res = client.put(
            f"/api/reading-history/{read_id}/loan",
            json={
                "direction": "hold",
                "counterparty": "Libby",
                "loaned_at": "2026-12-19",
                "hold_status": "waiting",
                "queue_position": 5,
                "estimated_wait_days": 21,
                "note": "Ebook hold",
            },
            headers=headers,
        )
        assert read_hold_res.status_code == 200

        # JSON and CSV exports include hold metadata
        export_payload = build_library_export_payload()
        shortlist_by_title = {item["title"]: item for item in export_payload["shortlist"]}
        reads_by_title = {item["title"]: item for item in export_payload["reads"]}

        assert shortlist_by_title["The City & The City"]["active_loan"] == {
            "direction": "hold",
            "counterparty": "Brooklyn Public Library",
            "loaned_at": "2026-12-18",
            "due_at": None,
            "note": "Branch pickup",
            "hold_status": "ready",
            "queue_position": 1,
            "estimated_wait_days": 0,
            "pickup_expires_at": "2026-12-24",
        }
        assert reads_by_title["Embassytown"]["active_loan"]["hold_status"] == "waiting"
        assert reads_by_title["Embassytown"]["active_loan"]["queue_position"] == 5

        csv_text = export_library_csv(export_payload)
        rows = list(csv.reader(io.StringIO(csv_text)))
        assert tuple(rows[0]) == LIBRARY_CSV_HEADERS
        for row in rows[1:]:
            assert len(row) == len(LIBRARY_CSV_HEADERS)
        by_title = {row["Title"]: row for row in csv.DictReader(io.StringIO(csv_text))}
        assert by_title["The City & The City"]["Loan Direction"] == "hold"
        assert by_title["The City & The City"]["Hold Status"] == "ready"
        assert by_title["The City & The City"]["Hold Queue Position"] == "1"
        assert by_title["The City & The City"]["Hold Estimated Wait Days"] == "0"
        assert by_title["The City & The City"]["Hold Pickup Expires At"] == "2026-12-24"

        # Promoting shortlist candidate to read preserves the active hold and its metadata
        promote_res = client.post(
            f"/api/recommendations/{cand_id}/read",
            json={"rating": 5.0},
            headers=headers,
        )
        assert promote_res.status_code == 200
        history_items = client.get("/api/reading-history", headers=headers).json()
        promoted = next(item for item in history_items if item["title"] == "The City & The City")
        assert promoted["active_loan"] is not None
        assert promoted["active_loan"]["direction"] == "hold"
        assert promoted["active_loan"]["hold_status"] == "ready"
        assert promoted["active_loan"]["pickup_expires_at"] == "2026-12-24"




def test_hold_numbers_are_bounded_and_markdown_export_keeps_hold_fields(database: str) -> None:
    cand_id = _insert_candidate(title="Piranesi", author="Susanna Clarke")
    url = f"/api/recommendations/{cand_id}/loan"
    hold = {"direction": "hold", "counterparty": "Libby"}

    with TestClient(app) as client:
        headers = authenticated_headers()
        for field in ("queue_position", "estimated_wait_days"):
            res = client.put(url, json={**hold, field: 10**20}, headers=headers)
            assert res.status_code == 400
        res = client.put(
            url,
            json={
                **hold,
                "hold_status": "ready",
                "queue_position": 4,
                "estimated_wait_days": 0,
                "pickup_expires_at": "2030-01-01",
            },
            headers=headers,
        )
        assert res.status_code == 200
        export = client.get("/api/export/library?format=markdown_zip", headers=headers)

    with zipfile.ZipFile(io.BytesIO(export.content)) as archive:
        text = "".join(archive.read(name).decode() for name in archive.namelist())
    for key in (
        "hold_status",
        "hold_queue_position",
        "hold_estimated_wait_days",
        "hold_pickup_expires_at",
    ):
        assert f"\n{key}: " in text


def test_fetch_loan_ledger_filters_sorts_summarizes_and_handles_orphans(
    database: str,
) -> None:
    cand_overdue = _insert_candidate(
        title="Piranesi", author="Susanna Clarke", status="saved"
    )
    cand_hold = _insert_candidate(
        title="Drive Your Plow Over the Bones of the Dead",
        author="Olga Tokarczuk",
        status="saved",
    )
    read_overdue = _insert_read(
        title="The Left Hand of Darkness", author="Ursula K. Le Guin"
    )
    read_due_soon = _insert_read(title="Orbital", author="Samantha Harvey")
    read_returned = _insert_read(
        title="Invisible Cities", author="Italo Calvino"
    )

    with transaction() as con:
        # Overdue lent candidate (due 2026-12-26)
        con.execute(
            "INSERT INTO book_loans "
            "(candidate_id, direction, counterparty, loaned_at, due_at, note) "
            "VALUES (?, 'lent', 'Maya Chen', '2026-11-28', '2026-12-26', 'Paperback copy')",
            (cand_overdue,),
        )
        # Overdue borrowed read (due 2026-12-29)
        con.execute(
            "INSERT INTO book_loans "
            "(read_id, direction, counterparty, loaned_at, due_at) "
            "VALUES (?, 'borrowed', 'Seattle Public Library', '2026-12-08', '2026-12-29')",
            (read_overdue,),
        )
        # Due soon lent read (due 2027-01-03)
        con.execute(
            "INSERT INTO book_loans "
            "(read_id, direction, counterparty, loaned_at, due_at) "
            "VALUES (?, 'lent', 'David Park', '2026-12-12', '2027-01-03')",
            (read_due_soon,),
        )
        # Ready hold due soon (pickup_expires_at 2027-01-02)
        con.execute(
            "INSERT INTO book_loans "
            "(candidate_id, direction, counterparty, loaned_at, hold_status, pickup_expires_at) "
            "VALUES (?, 'hold', 'Seattle Public Library', '2026-12-10', 'ready', '2027-01-02')",
            (cand_hold,),
        )
        # Returned loan (older) with different casing of Maya Chen
        con.execute(
            "INSERT INTO book_loans "
            "(read_id, direction, counterparty, loaned_at, due_at, returned_at, note) "
            "VALUES (?, 'lent', 'maya chen', '2026-09-01', '2026-09-20', '2026-09-18', 'Older return')",
            (read_returned,),
        )
        # Orphaned returned loan (newer return date, both candidate_id and read_id NULL)
        con.execute(
            "INSERT INTO book_loans "
            "(candidate_id, read_id, direction, counterparty, loaned_at, returned_at, note) "
            "VALUES (NULL, NULL, 'borrowed', 'Alex Rivera', '2026-10-01', '2026-10-15', 'Removed from library')"
        )

    today = "2026-12-30"
    with connect() as con:
        active = fetch_loan_ledger(con, status="active", today=today)
        assert active["total"] == 4
        assert [item["book_title"] for item in active["items"]] == [
            "Piranesi",
            "The Left Hand of Darkness",
            "Drive Your Plow Over the Bones of the Dead",
            "Orbital",
        ]
        assert [item["urgency"] for item in active["items"]] == [
            "overdue",
            "overdue",
            "due_soon",
            "due_soon",
        ]
        assert active["items"][0]["book_scope"] == "shortlist"
        assert active["items"][0]["target_view"] == "saved"
        assert active["items"][1]["book_scope"] == "history"
        assert active["items"][1]["target_view"] == "decisions"
        assert active["summary"] == {
            "active_lent": 2,
            "active_borrowed": 1,
            "active_holds": 1,
            "active_total": 4,
            "overdue": 2,
            "due_soon": 2,
            "returned": 2,
        }
        assert active["counterparties"] == [
            {
                "counterparty": "Seattle Public Library",
                "active_count": 2,
                "total_count": 2,
            },
            {"counterparty": "David Park", "active_count": 1, "total_count": 1},
            {"counterparty": "Maya Chen", "active_count": 1, "total_count": 2},
            {"counterparty": "Alex Rivera", "active_count": 0, "total_count": 1},
        ]

        # Returned items sorted reverse returned_at, orphan handled gracefully
        returned = fetch_loan_ledger(con, status="returned", today=today)
        assert returned["total"] == 2
        assert [item["returned_at"] for item in returned["items"]] == [
            "2026-10-15",
            "2026-09-18",
        ]
        assert returned["items"][0]["book_title"] == ORPHANED_LOAN_BOOK_TITLE
        assert returned["items"][0]["book_scope"] == "orphaned"
        assert returned["items"][0]["target_view"] is None

        # All status = active sorted first, then returned reverse chronological
        all_loans = fetch_loan_ledger(con, status="all", today=today)
        assert all_loans["total"] == 6
        assert [item["is_active"] for item in all_loans["items"]] == [
            True,
            True,
            True,
            True,
            False,
            False,
        ]

        # Case-insensitive exact counterparty filter
        maya_all = fetch_loan_ledger(
            con, status="all", counterparty="MAYA CHEN", today=today
        )
        assert maya_all["total"] == 2
        assert [item["book_title"] for item in maya_all["items"]] == [
            "Piranesi",
            "Invisible Cities",
        ]

        # Direction and overdue_only filters
        holds = fetch_loan_ledger(con, status="active", direction="hold", today=today)
        assert [item["book_title"] for item in holds["items"]] == [
            "Drive Your Plow Over the Bones of the Dead"
        ]
        overdue = fetch_loan_ledger(con, status="active", overdue_only=True, today=today)
        assert [item["book_title"] for item in overdue["items"]] == [
            "Piranesi",
            "The Left Hand of Darkness",
        ]


def test_loans_api_and_v1_endpoints_filter_validate_and_reflect_mutations(
    database: str,
) -> None:
    cand_id = _insert_candidate(title="Austerlitz", author="W.G. Sebald", status="saved")
    read_id = _insert_read(title="The Overstory", author="Richard Powers")

    with TestClient(app) as client:
        headers = authenticated_headers()

        # Create active hold on candidate and overdue lent loan on read
        res_hold = client.put(
            f"/api/recommendations/{cand_id}/loan",
            json={
                "direction": "hold",
                "counterparty": "Brooklyn Public Library",
                "hold_status": "ready",
                "pickup_expires_at": "2030-05-01",
            },
            headers=headers,
        )
        assert res_hold.status_code == 200

        res_lent = client.put(
            f"/api/reading-history/{read_id}/loan",
            json={
                "direction": "lent",
                "counterparty": "Jordan Lee",
                "loaned_at": "2024-01-01",
                "due_at": "2024-01-15",
                "note": "Signed copy",
            },
            headers=headers,
        )
        assert res_lent.status_code == 200

        # Invalid query parameters return 400
        assert client.get("/api/loans?status=bogus", headers=headers).status_code == 400
        assert (
            client.get("/api/loans?direction=invalid", headers=headers).status_code == 400
        )

        # GET /api/loans returns both active items with overdue first
        ledger_res = client.get("/api/loans", headers=headers)
        assert ledger_res.status_code == 200
        ledger = ledger_res.json()
        assert ledger["total"] == 2
        assert [item["book_title"] for item in ledger["items"]] == [
            "The Overstory",
            "Austerlitz",
        ]
        assert ledger["summary"]["active_total"] == 2
        assert ledger["summary"]["overdue"] == 1
        assert ledger["summary"]["active_holds"] == 1

        # Filter overdue_only=true
        overdue_res = client.get("/api/loans?overdue_only=true", headers=headers)
        assert overdue_res.status_code == 200
        assert [item["book_title"] for item in overdue_res.json()["items"]] == [
            "The Overstory"
        ]

        # /api/v1/loans returns matching payload using Bearer token
        api_token = profiles.create_profile_api_token("legacy", "loans-v1-test")[
            "token"
        ]
        v1_res = client.get(
            "/api/v1/loans?counterparty=jordan%20lee",
            headers={"Authorization": f"Bearer {api_token}"},
        )
        assert v1_res.status_code == 200
        v1_body = v1_res.json()
        assert v1_body["total"] == 1
        assert v1_body["items"][0]["book_title"] == "The Overstory"

        # Mark read loan returned and check out candidate hold
        ret_res = client.post(
            f"/api/reading-history/{read_id}/loan/return", headers=headers
        )
        assert ret_res.status_code == 200
        chk_res = client.post(
            f"/api/recommendations/{cand_id}/loan/checkout",
            json={"due_at": "2030-06-01"},
            headers=headers,
        )
        assert chk_res.status_code == 200

        after_active = client.get("/api/loans?status=active", headers=headers).json()
        assert after_active["total"] == 1
        assert after_active["items"][0]["book_title"] == "Austerlitz"
        assert after_active["items"][0]["direction"] == "borrowed"
        assert after_active["summary"]["returned"] == 1
        assert after_active["summary"]["active_holds"] == 0

        after_returned = client.get(
            "/api/loans?status=returned", headers=headers
        ).json()
        assert after_returned["total"] == 1
        assert after_returned["items"][0]["book_title"] == "The Overstory"
        assert after_returned["items"][0]["returned_at"] is not None

