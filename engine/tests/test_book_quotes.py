from __future__ import annotations

import csv
from datetime import UTC, datetime
import io
import json
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from auth_helpers import authenticated_headers

from afterword_engine import database as db_module
from afterword_engine import profiles
from afterword_engine.book_quotes import (
    MAX_BOOK_QUOTE_NOTE_LENGTH,
    MAX_BOOK_QUOTE_TEXT_LENGTH,
    format_quote_location,
    format_quotes_for_csv,
)
from afterword_engine.config import settings
from afterword_engine.database import (
    BOOK_QUOTES_MIGRATION_VERSION,
    BOOK_QUOTES_RESURFACE_MIGRATION_VERSION,
    MIGRATIONS,
    MOOD_PACE_MIGRATION_VERSION,
    OWNED_FORMAT_MIGRATION_VERSION,
    SHELF_ACQUISITION_MIGRATION_VERSION,
    connect,
    fetch_book_quotes_map,
    initialize,
    mark_quote_surfaced,
    select_resurfaced_quote,
    transaction,
)
from afterword_engine.main import app
from afterword_engine.tenancy import profile_scope


@pytest.fixture()
def database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "book-quotes.db"))
    monkeypatch.setattr(settings, "backup_dir", str(tmp_path / "backups"))
    initialize(seed_demo=False)
    profiles.initialize_auth()
    return settings.db


def _insert_read(title: str, author: str, rating: float | None = 5.0) -> int:
    with transaction() as con:
        cur = con.execute(
            "INSERT INTO reads (title, author, rating, read_at, source, review) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (title, author, rating, "2025-04-01", "manual", "Existing book review."),
        )
        return int(cur.lastrowid)


def test_migration_58_upgrades_v57_database_and_cascades_on_read_delete(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert OWNED_FORMAT_MIGRATION_VERSION == 57
    assert BOOK_QUOTES_MIGRATION_VERSION == 58
    assert BOOK_QUOTES_MIGRATION_VERSION <= MIGRATIONS[-1][0]

    monkeypatch.setattr(settings, "db", str(tmp_path / "upgrade57_to_58.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    full_migrations = list(MIGRATIONS)
    monkeypatch.setattr(
        db_module,
        "MIGRATIONS",
        [entry for entry in full_migrations if entry[0] <= OWNED_FORMAT_MIGRATION_VERSION],
    )
    initialize(seed_demo=False)
    read_id = _insert_read("Piranesi", "Susanna Clarke")

    with connect() as con:
        exists_before = con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='book_quotes'"
        ).fetchone()
        assert exists_before is None

    monkeypatch.setattr(db_module, "MIGRATIONS", full_migrations)
    initialize(seed_demo=False)

    with transaction() as con:
        exists_after = con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='book_quotes'"
        ).fetchone()
        assert exists_after is not None

        index_row = con.execute(
            "SELECT name FROM sqlite_master WHERE type='index' "
            "AND name='idx_book_quotes_read_id_created_at'"
        ).fetchone()
        assert index_row is not None

        con.execute(
            "INSERT INTO book_quotes (read_id, quote_text, location_type, location_value, note) "
            "VALUES (?, ?, ?, ?, ?)",
            (read_id, "The Beauty of the House is immeasurable.", "page", "19", "Opening mood"),
        )
        assert len(fetch_book_quotes_map(con, [read_id]).get(read_id, [])) == 1

        con.execute("DELETE FROM reads WHERE id=?", (read_id,))
        remaining = con.execute(
            "SELECT COUNT(*) AS cnt FROM book_quotes WHERE read_id=?",
            (read_id,),
        ).fetchone()
        assert int(remaining["cnt"]) == 0


def test_book_quotes_crud_validation_and_no_scoring_job(database) -> None:
    headers = authenticated_headers()
    read_id = _insert_read("The Left Hand of Darkness", "Ursula K. Le Guin")

    with TestClient(app) as client:
        # Initially empty
        list_res = client.get(f"/api/reading-history/{read_id}/quotes", headers=headers)
        assert list_res.status_code == 200
        assert list_res.json() == {"quotes": [], "quote_count": 0}

        # Create quote 1 with page location and note
        create_1 = client.post(
            f"/api/reading-history/{read_id}/quotes",
            headers=headers,
            json={
                "quote_text": "Light is the left hand of darkness.",
                "location_type": "page",
                "location_value": "233",
                "note": "Core poem of the novel.",
            },
        )
        assert create_1.status_code == 201, create_1.text
        body_1 = create_1.json()
        q1_id = body_1["quote"]["id"]
        assert body_1["quote"]["quote_text"] == "Light is the left hand of darkness."
        assert body_1["quote"]["location_type"] == "page"
        assert body_1["quote"]["location_value"] == "233"
        assert body_1["quote"]["note"] == "Core poem of the novel."
        assert body_1["quote_count"] == 1

        # Create quote 2 with percent location
        create_2 = client.post(
            f"/api/reading-history/{read_id}/quotes",
            headers=headers,
            json={
                "quote_text": "To learn which questions are unanswerable.",
                "location_type": "percent",
                "location_value": "64.5%",
                "note": "",
            },
        )
        assert create_2.status_code == 201, create_2.text
        q2_id = create_2.json()["quote"]["id"]
        assert create_2.json()["quote"]["location_value"] == "64.5"
        assert create_2.json()["quote_count"] == 2

        # Verify reading history includes quotes and quote_count without touching review
        history_res = client.get("/api/reading-history", headers=headers)
        assert history_res.status_code == 200
        read_item = next(item for item in history_res.json() if item["id"] == read_id)
        assert read_item["review"] == "Existing book review."
        assert read_item["quote_count"] == 2
        assert [q["id"] for q in read_item["quotes"]] == [q2_id, q1_id]

        # Update quote 1
        update_1 = client.put(
            f"/api/reading-history/{read_id}/quotes/{q1_id}",
            headers=headers,
            json={
                "location_type": "chapter",
                "location_value": "Chapter 16",
                "note": "Tormer's Lay.",
            },
        )
        assert update_1.status_code == 200, update_1.text
        assert update_1.json()["quote"]["location_type"] == "chapter"
        assert update_1.json()["quote"]["location_value"] == "Chapter 16"
        assert update_1.json()["quote"]["note"] == "Tormer's Lay."

        # Clear location on quote 1
        clear_loc = client.put(
            f"/api/reading-history/{read_id}/quotes/{q1_id}",
            headers=headers,
            json={"location_type": None},
        )
        assert clear_loc.status_code == 200, clear_loc.text
        assert clear_loc.json()["quote"]["location_type"] is None
        assert clear_loc.json()["quote"]["location_value"] is None

        # Validation errors return 400
        for bad_payload in (
            {"quote_text": "   "},
            {"quote_text": "a" * (MAX_BOOK_QUOTE_TEXT_LENGTH + 1)},
            {"quote_text": "Valid", "note": "n" * (MAX_BOOK_QUOTE_NOTE_LENGTH + 1)},
            {"quote_text": "Valid", "location_type": "paragraph", "location_value": "3"},
            {"quote_text": "Valid", "location_type": "page", "location_value": ""},
            {"quote_text": "Valid", "location_type": None, "location_value": "42"},
            {"quote_text": "Valid", "location_type": "page", "location_value": "abc"},
            {"quote_text": "Valid", "location_type": "percent", "location_value": "120"},
        ):
            bad_res = client.post(
                f"/api/reading-history/{read_id}/quotes",
                headers=headers,
                json=bad_payload,
            )
            assert bad_res.status_code == 400, (bad_payload, bad_res.text)

        # Empty PUT returns 400
        empty_put = client.put(
            f"/api/reading-history/{read_id}/quotes/{q1_id}",
            headers=headers,
            json={},
        )
        assert empty_put.status_code == 400

        # Missing read_id or quote_id returns 404
        assert client.get("/api/reading-history/99999/quotes", headers=headers).status_code == 404
        assert (
            client.post(
                "/api/reading-history/99999/quotes",
                headers=headers,
                json={"quote_text": "Missing book"},
            ).status_code
            == 404
        )
        assert (
            client.put(
                f"/api/reading-history/{read_id}/quotes/99999",
                headers=headers,
                json={"note": "Missing"},
            ).status_code
            == 404
        )
        assert (
            client.delete(
                f"/api/reading-history/{read_id}/quotes/99999",
                headers=headers,
            ).status_code
            == 404
        )

        # Delete quote 2
        del_res = client.delete(
            f"/api/reading-history/{read_id}/quotes/{q2_id}",
            headers=headers,
        )
        assert del_res.status_code == 200
        assert del_res.json()["deleted_id"] == q2_id
        assert del_res.json()["quote_count"] == 1

        # Verify no scoring jobs were enqueued by quote operations
        with connect() as con:
            job_count = con.execute("SELECT COUNT(*) AS cnt FROM jobs").fetchone()
            assert int(job_count["cnt"]) == 0


def test_cross_library_quote_search_and_profile_isolation(database) -> None:
    headers = authenticated_headers()
    read_1 = _insert_read("Piranesi", "Susanna Clarke")
    read_2 = _insert_read("A Wizard of Earthsea", "Ursula K. Le Guin")

    with TestClient(app) as client:
        r1 = client.post(
            f"/api/reading-history/{read_1}/quotes",
            headers=headers,
            json={
                "quote_text": "The Beauty of the House is immeasurable; its Kindness infinite.",
                "location_type": "page",
                "location_value": "19",
                "note": "Tides and statues motif 100% memorable",
            },
        )
        assert r1.status_code == 201
        q1_id = r1.json()["quote"]["id"]

        r2 = client.post(
            f"/api/reading-history/{read_2}/quotes",
            headers=headers,
            json={
                "quote_text": "Only in silence the word, only in dark the light.",
                "location_type": "chapter",
                "location_value": "1",
                "note": "Creation of Ea",
            },
        )
        assert r2.status_code == 201
        q2_id = r2.json()["quote"]["id"]

        # Unfiltered search returns newest first
        all_res = client.get("/api/quotes", headers=headers)
        assert all_res.status_code == 200
        assert all_res.json()["total"] == 2
        assert [q["id"] for q in all_res.json()["quotes"]] == [q2_id, q1_id]
        assert all_res.json()["quotes"][0]["book_title"] == "A Wizard of Earthsea"
        assert all_res.json()["quotes"][0]["book_author"] == "Ursula K. Le Guin"

        # Match by quote text
        by_text = client.get("/api/quotes?q=immeasurable", headers=headers).json()
        assert [q["id"] for q in by_text["quotes"]] == [q1_id]

        # Match by reflection note (including literal % wildcard)
        by_note = client.get("/api/quotes?q=100%25", headers=headers).json()
        assert [q["id"] for q in by_note["quotes"]] == [q1_id]

        # Match by book title
        by_title = client.get("/api/quotes?q=earthsea", headers=headers).json()
        assert [q["id"] for q in by_title["quotes"]] == [q2_id]

        # Match by author
        by_author = client.get("/api/quotes?q=Susanna", headers=headers).json()
        assert [q["id"] for q in by_author["quotes"]] == [q1_id]

        # Filter by read_id and limit
        by_read = client.get(f"/api/quotes?read_id={read_2}&limit=1", headers=headers).json()
        assert by_read["total"] == 1
        assert [q["id"] for q in by_read["quotes"]] == [q2_id]

        # Invalid query parameters
        assert client.get("/api/quotes?limit=0", headers=headers).status_code == 400
        assert client.get("/api/quotes?read_id=0", headers=headers).status_code == 400

    # Profile isolation
    other_account = profiles.create_account("quote-reader-b", "Another-Valid-Pass-99!")
    profiles.update_password(other_account["id"], "Another-Valid-Pass-99!")
    with profile_scope(other_account["profile_id"]):
        initialize(seed_demo=False)
        other_read_id = _insert_read("Other Profile Book", "Other Author")
        with transaction() as con:
            con.execute(
                "INSERT INTO book_quotes (read_id, quote_text) VALUES (?, ?)",
                (other_read_id, "Private quote from profile B."),
            )
    other_session_id, _ = profiles.create_session(other_account["id"])
    other_headers = {"x-bookward-session": other_session_id}

    with TestClient(app) as client:
        res_a = client.get("/api/quotes?q=Private", headers=headers).json()
        assert res_a["total"] == 0
        res_b = client.get("/api/quotes?q=Private", headers=other_headers).json()
        assert res_b["total"] == 1
        assert res_b["quotes"][0]["book_title"] == "Other Profile Book"


def test_library_export_includes_quotes_in_json_and_formula_safe_csv(database) -> None:
    headers = authenticated_headers()
    read_id = _insert_read("The Dispossessed", "Ursula K. Le Guin")

    with TestClient(app) as client:
        res_q1 = client.post(
            f"/api/reading-history/{read_id}/quotes",
            headers=headers,
            json={
                "quote_text": "=HYPERLINK(\"http://evil.example\")",
                "note": "Starts with formula trigger",
            },
        )
        assert res_q1.status_code == 201
        res_q2 = client.post(
            f"/api/reading-history/{read_id}/quotes",
            headers=headers,
            json={
                "quote_text": "You cannot buy the revolution.",
                "location_type": "page",
                "location_value": "301",
                "note": "Key thesis",
            },
        )
        assert res_q2.status_code == 201

        json_res = client.get("/api/export/library?format=json", headers=headers)
        assert json_res.status_code == 200
        json_body = json.loads(json_res.text)
        assert len(json_body["reads"]) == 1
        exported_quotes = json_body["reads"][0]["quotes"]
        assert len(exported_quotes) == 2
        assert exported_quotes[0]["quote_text"] == "You cannot buy the revolution."
        assert exported_quotes[0]["location_type"] == "page"
        assert exported_quotes[0]["location_value"] == "301"
        assert exported_quotes[0]["note"] == "Key thesis"
        assert exported_quotes[1]["quote_text"] == '=HYPERLINK("http://evil.example")'

        csv_res = client.get("/api/export/library?format=csv", headers=headers)
        assert csv_res.status_code == 200
        rows = list(csv.DictReader(io.StringIO(csv_res.text)))
        assert len(rows) == 1
        assert rows[0]["Quote Count"] == "2"
        assert "[p. 301] You cannot buy the revolution. — Key thesis" in rows[0]["Quotes"]

        # Verify direct formula neutralization when the leading quote starts with '='
        del_res = client.delete(
            f"/api/reading-history/{read_id}/quotes/{res_q2.json()['quote']['id']}",
            headers=headers,
        )
        assert del_res.status_code == 200
        csv_formula_res = client.get("/api/export/library?format=csv", headers=headers)
        formula_rows = list(csv.DictReader(io.StringIO(csv_formula_res.text)))
        assert formula_rows[0]["Quote Count"] == "1"
        assert formula_rows[0]["Quotes"].startswith("'=")


def test_format_helpers() -> None:
    assert format_quote_location("page", "42") == "p. 42"
    assert format_quote_location("page", "42-45") == "pp. 42-45"
    assert format_quote_location("chapter", "3") == "Ch. 3"
    assert format_quote_location("percent", "50") == "50%"
    assert format_quote_location(None, None) == ""
    assert (
        format_quotes_for_csv(
            [
                {
                    "quote_text": "Passage one",
                    "location_type": "page",
                    "location_value": "12",
                    "note": "Good",
                }
            ]
        )
        == "[p. 12] Passage one — Good"
    )


def test_migration_69_adds_last_surfaced_at_and_rotation_index(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert SHELF_ACQUISITION_MIGRATION_VERSION == 65
    assert MOOD_PACE_MIGRATION_VERSION == 68
    assert BOOK_QUOTES_RESURFACE_MIGRATION_VERSION == 69
    assert BOOK_QUOTES_RESURFACE_MIGRATION_VERSION <= MIGRATIONS[-1][0]

    monkeypatch.setattr(settings, "db", str(tmp_path / "upgrade68_to_69.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    full_migrations = list(MIGRATIONS)
    monkeypatch.setattr(
        db_module,
        "MIGRATIONS",
        [entry for entry in full_migrations if entry[0] <= MOOD_PACE_MIGRATION_VERSION],
    )
    initialize(seed_demo=False)
    read_id = _insert_read("Piranesi", "Susanna Clarke")
    with transaction() as con:
        con.execute(
            "INSERT INTO book_quotes (read_id, quote_text) VALUES (?, ?)",
            (read_id, "The Beauty of the House is immeasurable."),
        )
    with connect() as con:
        cols_before = {
            r["name"] for r in con.execute("PRAGMA table_info(book_quotes)").fetchall()
        }
        assert "last_surfaced_at" not in cols_before

    monkeypatch.setattr(db_module, "MIGRATIONS", full_migrations)
    initialize(seed_demo=False)
    initialize(seed_demo=False)

    with connect() as con:
        cols = {
            r["name"] for r in con.execute("PRAGMA table_info(book_quotes)").fetchall()
        }
        assert "last_surfaced_at" in cols
        assert con.execute(
            "SELECT MAX(version) FROM schema_migrations"
        ).fetchone()[0] == BOOK_QUOTES_RESURFACE_MIGRATION_VERSION
        index_row = con.execute(
            "SELECT name FROM sqlite_master WHERE type='index' "
            "AND name='idx_book_quotes_resurface'"
        ).fetchone()
        assert index_row is not None
        quote, total = select_resurfaced_quote(con)
        assert total == 1
        assert quote is not None
        assert quote["last_surfaced_at"] is None


def test_resurface_quote_round_robin_exclude_id_and_empty_library(database) -> None:
    headers = authenticated_headers()

    with TestClient(app) as client:
        # Empty library returns quote=None and total=0
        empty_res = client.get("/api/quotes/resurface", headers=headers)
        assert empty_res.status_code == 200
        assert empty_res.json() == {"quote": None, "total": 0}

        # Invalid exclude_id returns 400
        bad_res = client.get("/api/quotes/resurface?exclude_id=0", headers=headers)
        assert bad_res.status_code == 400

        read_1 = _insert_read("The Dispossessed", "Ursula K. Le Guin")
        read_2 = _insert_read("The Tombs of Atuan", "Ursula K. Le Guin")

        q1 = client.post(
            f"/api/reading-history/{read_1}/quotes",
            headers=headers,
            json={"quote_text": "First passage", "location_type": "page", "location_value": "19"},
        ).json()["quote"]

        # Single-quote library: exclude_id matching the only quote falls back to it
        single_res = client.get(
            f"/api/quotes/resurface?exclude_id={q1['id']}",
            headers=headers,
        )
        assert single_res.status_code == 200
        single_body = single_res.json()
        assert single_body["total"] == 1
        assert single_body["quote"]["id"] == q1["id"]
        assert single_body["quote"]["last_surfaced_at"] is None

        q2 = client.post(
            f"/api/reading-history/{read_2}/quotes",
            headers=headers,
            json={"quote_text": "Second passage", "location_type": "chapter", "location_value": "3"},
        ).json()["quote"]
        q3 = client.post(
            f"/api/reading-history/{read_2}/quotes",
            headers=headers,
            json={"quote_text": "Third passage"},
        ).json()["quote"]

        # GET is strictly read-only even if a legacy mark_surfaced query param is supplied
        preview_1 = client.get("/api/quotes/resurface", headers=headers).json()
        preview_2 = client.get(
            "/api/quotes/resurface?mark_surfaced=true",
            headers=headers,
        ).json()
        assert preview_1["total"] == 3
        assert preview_1["quote"]["id"] == q1["id"]
        assert preview_2["quote"]["id"] == q1["id"]
        assert preview_1["quote"]["last_surfaced_at"] is None
        assert preview_2["quote"]["last_surfaced_at"] is None
        assert preview_1["quote"]["book_title"] == "The Dispossessed"
        assert preview_1["quote"]["book_author"] == "Ursula K. Le Guin"

        # exclude_id skips q1 and picks q2 without mutating on GET
        skipped = client.get(
            f"/api/quotes/resurface?exclude_id={q1['id']}",
            headers=headers,
        ).json()
        assert skipped["quote"]["id"] == q2["id"]
        assert skipped["quote"]["last_surfaced_at"] is None

        # POST validates exclude_id
        assert (
            client.post(
                "/api/quotes/resurface",
                headers=headers,
                json={"exclude_id": 0},
            ).status_code
            == 400
        )

        # POST stamps last_surfaced_at and advances round-robin order
        surfaced_1 = client.post(
            "/api/quotes/resurface",
            headers=headers,
        ).json()
        assert surfaced_1["quote"]["id"] == q1["id"]
        assert surfaced_1["quote"]["last_surfaced_at"] is not None

        surfaced_2 = client.post(
            "/api/quotes/resurface",
            headers=headers,
            json={"exclude_id": q1["id"]},
        ).json()
        assert surfaced_2["quote"]["id"] == q2["id"]
        assert surfaced_2["quote"]["last_surfaced_at"] is not None

        surfaced_3 = client.post(
            "/api/quotes/resurface",
            headers=headers,
            json={"exclude_id": q2["id"]},
        ).json()
        assert surfaced_3["quote"]["id"] == q3["id"]
        assert surfaced_3["quote"]["last_surfaced_at"] is not None

        # Explicit distinct timestamps verify oldest-first round-robin ordering
        with transaction() as con:
            con.execute(
                "UPDATE book_quotes SET last_surfaced_at=? WHERE id=?",
                ("2026-01-03 00:00:00", q1["id"]),
            )
            con.execute(
                "UPDATE book_quotes SET last_surfaced_at=? WHERE id=?",
                ("2026-01-01 00:00:00", q2["id"]),
            )
            con.execute(
                "UPDATE book_quotes SET last_surfaced_at=? WHERE id=?",
                ("2026-01-02 00:00:00", q3["id"]),
            )
            picked, total = select_resurfaced_quote(con)
            assert total == 3
            assert picked is not None and picked["id"] == q2["id"]
            assert mark_quote_surfaced(con, q2["id"]) is True
            picked_next, _ = select_resurfaced_quote(con)
            assert picked_next is not None and picked_next["id"] == q3["id"]


def test_resurface_quote_fixed_clock_two_full_cycles_and_read_only_get(
    database,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Rapid POST rotations under a frozen clock visit all quotes across two full cycles,
    and preview GET never mutates any row's last_surfaced_at timestamp."""
    fixed_now = datetime(2026, 4, 2, 9, 0, 0, tzinfo=UTC)
    monkeypatch.setattr(db_module, "_quote_resurface_now", lambda: fixed_now)

    headers = authenticated_headers()
    read_id = _insert_read("A Wizard of Earthsea", "Ursula K. Le Guin")

    def _snapshot_timestamps() -> dict[int, str | None]:
        with connect() as con:
            rows = con.execute(
                "SELECT id, last_surfaced_at FROM book_quotes ORDER BY id ASC"
            ).fetchall()
        return {int(row["id"]): row["last_surfaced_at"] for row in rows}

    with TestClient(app) as client:
        q1 = client.post(
            f"/api/reading-history/{read_id}/quotes",
            headers=headers,
            json={"quote_text": "Quote one"},
        ).json()["quote"]
        q2 = client.post(
            f"/api/reading-history/{read_id}/quotes",
            headers=headers,
            json={"quote_text": "Quote two"},
        ).json()["quote"]
        q3 = client.post(
            f"/api/reading-history/{read_id}/quotes",
            headers=headers,
            json={"quote_text": "Quote three"},
        ).json()["quote"]
        expected_ids = [q1["id"], q2["id"], q3["id"]]

        # Preview GET (including with legacy mark_surfaced query param) leaves every timestamp NULL
        before_get = _snapshot_timestamps()
        assert before_get == {qid: None for qid in expected_ids}

        preview_res = client.get("/api/quotes/resurface", headers=headers)
        assert preview_res.status_code == 200
        assert preview_res.json()["quote"]["id"] == q1["id"]

        preview_with_flag = client.get(
            f"/api/quotes/resurface?exclude_id={q1['id']}&mark_surfaced=true",
            headers=headers,
        )
        assert preview_with_flag.status_code == 200
        assert preview_with_flag.json()["quote"]["id"] == q2["id"]
        assert _snapshot_timestamps() == before_get

        # Two full cycles of rapid POST advances under a frozen clock
        visited_ids: list[int] = []
        timestamps: list[str] = []
        last_id: int | None = None
        for step in range(6):
            body = {"exclude_id": last_id} if last_id is not None else {}
            res = client.post(
                "/api/quotes/resurface",
                headers=headers,
                json=body,
            )
            assert res.status_code == 200
            payload = res.json()
            assert payload["total"] == 3
            quote = payload["quote"]
            assert quote is not None
            visited_ids.append(int(quote["id"]))
            assert isinstance(quote["last_surfaced_at"], str)
            timestamps.append(quote["last_surfaced_at"])
            last_id = int(quote["id"])

            # Preview GET after each cycle leaves every timestamp unchanged
            if step in (2, 5):
                snap_before = _snapshot_timestamps()
                get_res = client.get("/api/quotes/resurface", headers=headers)
                assert get_res.status_code == 200
                assert get_res.json()["quote"]["id"] == q1["id"]
                assert _snapshot_timestamps() == snap_before

        assert visited_ids == expected_ids + expected_ids
        assert timestamps == sorted(timestamps)
        assert len(set(timestamps)) == 6
