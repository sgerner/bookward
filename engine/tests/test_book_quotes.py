from __future__ import annotations

import csv
from datetime import UTC, datetime, timedelta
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
    BOOK_QUOTES_SPACED_REPETITION_MIGRATION_VERSION,
    CATALOG_RATING_MIGRATION_VERSION,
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
        assert exported_quotes[0]["review_state"] == "active"
        assert exported_quotes[0]["review_count"] == 0
        assert exported_quotes[0]["review_interval_days"] == 0
        assert exported_quotes[0]["next_review_at"] is None
        assert exported_quotes[0]["last_reviewed_at"] is None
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
        ).fetchone()[0] == full_migrations[-1][0]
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
        # Empty library returns quote=None and zero counts
        empty_res = client.get("/api/quotes/resurface", headers=headers)
        assert empty_res.status_code == 200
        assert empty_res.json() == {
            "quote": None,
            "total": 0,
            "due_count": 0,
            "retired_count": 0,
            "mastered_count": 0,
            "archived_count": 0,
            "is_due": False,
        }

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


def test_migration_92_adds_spaced_repetition_columns_and_preserves_existing_quotes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert CATALOG_RATING_MIGRATION_VERSION == 89
    assert BOOK_QUOTES_SPACED_REPETITION_MIGRATION_VERSION == 92
    assert BOOK_QUOTES_SPACED_REPETITION_MIGRATION_VERSION <= MIGRATIONS[-1][0]

    monkeypatch.setattr(settings, "db", str(tmp_path / "upgrade89_to_92.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    full_migrations = list(MIGRATIONS)
    monkeypatch.setattr(
        db_module,
        "MIGRATIONS",
        [entry for entry in full_migrations if entry[0] <= CATALOG_RATING_MIGRATION_VERSION],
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
        assert "review_state" not in cols_before
        assert "next_review_at" not in cols_before

    monkeypatch.setattr(db_module, "MIGRATIONS", full_migrations)
    initialize(seed_demo=False)
    initialize(seed_demo=False)

    with connect() as con:
        cols = {
            r["name"] for r in con.execute("PRAGMA table_info(book_quotes)").fetchall()
        }
        for expected_col in (
            "review_state",
            "review_interval_days",
            "review_count",
            "next_review_at",
            "last_reviewed_at",
        ):
            assert expected_col in cols
        index_row = con.execute(
            "SELECT name FROM sqlite_master WHERE type='index' "
            "AND name='idx_book_quotes_review_schedule'"
        ).fetchone()
        assert index_row is not None
        quote, total = select_resurfaced_quote(con)
        assert total == 1
        assert quote is not None
        assert quote["review_state"] == "active"
        assert quote["review_interval_days"] == 0
        assert quote["review_count"] == 0
        assert quote["next_review_at"] is None
        assert quote["last_reviewed_at"] is None


def test_quote_spaced_repetition_intervals_due_ordering_tag_scoping_and_restore(
    database,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from afterword_engine.book_quotes import compute_next_quote_review_interval_days

    # Deterministic pure-Python interval progression
    assert compute_next_quote_review_interval_days(0, "soon") == 1
    assert compute_next_quote_review_interval_days(14, "soon") == 1
    assert compute_next_quote_review_interval_days(0, "later") == 3
    assert compute_next_quote_review_interval_days(3, "later") == 6
    assert compute_next_quote_review_interval_days(6, "later") == 12
    assert compute_next_quote_review_interval_days(0, "someday") == 14
    assert compute_next_quote_review_interval_days(14, "someday") == 42
    assert compute_next_quote_review_interval_days(200, "someday") == 365

    now_box = [datetime(2026, 5, 1, 10, 0, 0, tzinfo=UTC)]
    monkeypatch.setattr(db_module, "_quote_resurface_now", lambda: now_box[0])

    headers = authenticated_headers()
    read_id = _insert_read("A Wizard of Earthsea", "Ursula K. Le Guin")

    with TestClient(app) as client:
        q1 = client.post(
            f"/api/reading-history/{read_id}/quotes",
            headers=headers,
            json={"quote_text": "Soon quote", "tags": ["craft"]},
        ).json()["quote"]
        q2 = client.post(
            f"/api/reading-history/{read_id}/quotes",
            headers=headers,
            json={"quote_text": "Later quote", "tags": ["craft"]},
        ).json()["quote"]
        q3 = client.post(
            f"/api/reading-history/{read_id}/quotes",
            headers=headers,
            json={"quote_text": "Someday quote", "tags": ["leadership"]},
        ).json()["quote"]

        # Validation errors on invalid action / missing quote_id
        assert (
            client.post(
                "/api/quotes/resurface",
                headers=headers,
                json={"quote_id": q1["id"], "action": "invalid"},
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/api/quotes/resurface",
                headers=headers,
                json={"action": "soon"},
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/api/quotes/resurface",
                headers=headers,
                json={"quote_id": q1["id"]},
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/api/quotes/resurface",
                headers=headers,
                json={"quote_id": 999999, "action": "soon"},
            ).status_code
            == 404
        )

        # Tag scoping reports tag-specific due_count
        craft_preview = client.get("/api/quotes/resurface?tag=craft", headers=headers).json()
        assert craft_preview["total"] == 2
        assert craft_preview["due_count"] == 2
        assert craft_preview["is_due"] is True
        assert craft_preview["quote"]["id"] == q1["id"]

        # "Show another" skip does not alter review_interval_days, review_count, or next_review_at
        skip_res = client.post(
            "/api/quotes/resurface",
            headers=headers,
            json={"exclude_id": q1["id"], "tag": "craft"},
        ).json()
        assert skip_res["quote"]["id"] == q2["id"]
        assert skip_res["quote"]["review_count"] == 0
        assert skip_res["quote"]["review_interval_days"] == 0
        assert skip_res["quote"]["next_review_at"] is None
        assert skip_res["due_count"] == 2

        # Rate q1 "soon" (+1d), q2 "later" (+3d), q3 "someday" (+14d)
        r1 = client.post(
            "/api/quotes/resurface",
            headers=headers,
            json={"quote_id": q1["id"], "action": "soon", "tag": "craft"},
        ).json()
        assert r1["reviewed_quote"]["review_interval_days"] == 1
        assert r1["reviewed_quote"]["review_count"] == 1
        assert r1["reviewed_quote"]["last_reviewed_at"] == "2026-05-01 10:00:00.000000"
        assert r1["reviewed_quote"]["next_review_at"] == "2026-05-02 10:00:00.000000"
        assert r1["due_count"] == 1
        assert r1["quote"]["id"] == q2["id"]

        r2 = client.post(
            "/api/quotes/resurface",
            headers=headers,
            json={"quote_id": q2["id"], "action": "later", "tag": "craft"},
        ).json()
        assert r2["reviewed_quote"]["review_interval_days"] == 3
        assert r2["reviewed_quote"]["review_count"] == 1
        assert r2["reviewed_quote"]["next_review_at"] == "2026-05-04 10:00:00.000000"
        # Both craft quotes are now scheduled in the future -> caught up, falls back to earliest upcoming (q1)
        assert r2["due_count"] == 0
        assert r2["total"] == 2
        assert r2["is_due"] is False
        assert r2["quote"]["id"] == q1["id"]

        r3 = client.post(
            "/api/quotes/resurface",
            headers=headers,
            json={"quote_id": q3["id"], "action": "someday"},
        ).json()
        assert r3["reviewed_quote"]["review_interval_days"] == 14
        assert r3["reviewed_quote"]["next_review_at"] == "2026-05-15 10:00:00.000000"
        assert r3["due_count"] == 0
        assert r3["is_due"] is False
        assert r3["quote"]["id"] == q1["id"]

        # Advance clock by 2 days: q1 (Soon, +1d) is due ahead of q2 (+3d) and q3 (+14d)
        now_box[0] = datetime(2026, 5, 3, 10, 0, 0, tzinfo=UTC)
        after_two_days = client.get("/api/quotes/resurface", headers=headers).json()
        assert after_two_days["due_count"] == 1
        assert after_two_days["is_due"] is True
        assert after_two_days["quote"]["id"] == q1["id"]

        # Master q1 and Archive q2 -> both excluded from resurfacing
        mastered = client.post(
            "/api/quotes/resurface",
            headers=headers,
            json={"quote_id": q1["id"], "action": "master"},
        ).json()
        assert mastered["reviewed_quote"]["review_state"] == "mastered"
        assert mastered["reviewed_quote"]["next_review_at"] is None
        assert mastered["mastered_count"] == 1
        assert mastered["retired_count"] == 1
        assert mastered["total"] == 2

        archived = client.post(
            "/api/quotes/resurface",
            headers=headers,
            json={"quote_id": q2["id"], "action": "archive"},
        ).json()
        assert archived["reviewed_quote"]["review_state"] == "archived"
        assert archived["archived_count"] == 1
        assert archived["retired_count"] == 2
        assert archived["total"] == 1
        assert archived["quote"]["id"] == q3["id"]

        # Craft tag now has 0 active quotes and 2 retired quotes
        craft_empty = client.get("/api/quotes/resurface?tag=craft", headers=headers).json()
        assert craft_empty["quote"] is None
        assert craft_empty["total"] == 0
        assert craft_empty["due_count"] == 0
        assert craft_empty["mastered_count"] == 1
        assert craft_empty["archived_count"] == 1
        assert craft_empty["retired_count"] == 2

        # Filter saved quotes by review_state
        assert client.get("/api/quotes?review_state=bogus", headers=headers).status_code == 400
        mastered_list = client.get("/api/quotes?review_state=mastered", headers=headers).json()
        assert [row["id"] for row in mastered_list["quotes"]] == [q1["id"]]
        archived_list = client.get("/api/quotes?review_state=archived", headers=headers).json()
        assert [row["id"] for row in archived_list["quotes"]] == [q2["id"]]
        retired_list = client.get("/api/quotes?review_state=retired", headers=headers).json()
        assert {row["id"] for row in retired_list["quotes"]} == {q1["id"], q2["id"]}

        # Restore q2 back to active -> immediately due and resurfaced again
        restored = client.put(
            f"/api/reading-history/{read_id}/quotes/{q2['id']}",
            headers=headers,
            json={"review_state": "active"},
        )
        assert restored.status_code == 200
        restored_quote = restored.json()["quote"]
        assert restored_quote["review_state"] == "active"
        assert restored_quote["review_interval_days"] == 0
        assert restored_quote["next_review_at"] is None

        craft_restored = client.get("/api/quotes/resurface?tag=craft", headers=headers).json()
        assert craft_restored["total"] == 1
        assert craft_restored["due_count"] == 1
        assert craft_restored["is_due"] is True
        assert craft_restored["quote"]["id"] == q2["id"]


def test_weekly_digest_preview_skips_retired_quotes_and_picks_most_overdue(
    database,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from afterword_engine.digest import digest_preview

    now_box = [datetime(2026, 5, 10, 9, 0, 0, tzinfo=UTC)]
    monkeypatch.setattr(db_module, "_quote_resurface_now", lambda: now_box[0])

    read_id = _insert_read("Piranesi", "Susanna Clarke")
    with transaction() as con:
        c1 = con.execute(
            "INSERT INTO book_quotes (read_id, quote_text, review_state, next_review_at) "
            "VALUES (?, ?, 'archived', '2026-05-01 00:00:00.000000')",
            (read_id, "Archived overdue quote"),
        )
        _ = c1.lastrowid
        con.execute(
            "INSERT INTO book_quotes (read_id, quote_text, review_state, next_review_at) "
            "VALUES (?, ?, 'mastered', '2026-05-01 00:00:00.000000')",
            (read_id, "Mastered overdue quote"),
        )
        c_less = con.execute(
            "INSERT INTO book_quotes (read_id, quote_text, review_state, next_review_at) "
            "VALUES (?, ?, 'active', '2026-05-08 00:00:00.000000')",
            (read_id, "Active slightly overdue quote"),
        )
        less_overdue_id = int(c_less.lastrowid or 0)
        c_most = con.execute(
            "INSERT INTO book_quotes (read_id, quote_text, review_state, next_review_at) "
            "VALUES (?, ?, 'active', '2026-05-03 00:00:00.000000')",
            (read_id, "Active most overdue quote"),
        )
        most_overdue_id = int(c_most.lastrowid or 0)

    preview = digest_preview({"digest_include_quote_resurface": "1"})
    assert preview["resurfaced_quote"] is not None
    assert preview["resurfaced_quote"]["id"] == most_overdue_id

    # Retire the remaining active quotes -> digest preview returns None
    with transaction() as con:
        con.execute(
            "UPDATE book_quotes SET review_state = 'mastered' WHERE id IN (?, ?)",
            (most_overdue_id, less_overdue_id),
        )
    empty_preview = digest_preview({"digest_include_quote_resurface": "1"})
    assert empty_preview["resurfaced_quote"] is None


def _insert_quotes(read_id: int, count: int) -> list[int]:
    with transaction() as con:
        return [
            int(
                con.execute(
                    "INSERT INTO book_quotes (read_id, quote_text) VALUES (?, ?)",
                    (read_id, f"Quote {index}"),
                ).lastrowid
            )
            for index in range(count)
        ]


def test_overdue_quotes_do_not_starve_show_another_or_digest(
    database,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now_box = [datetime(2026, 1, 1, tzinfo=UTC)]
    monkeypatch.setattr(db_module, "_quote_resurface_now", lambda: now_box[0])
    ids = _insert_quotes(_insert_read("Piranesi", "Susanna Clarke"), 5)
    with transaction() as con:
        for quote_id in ids[:2]:
            db_module.apply_quote_review_action(con, quote_id, "later")
            now_box[0] += timedelta(seconds=1)
    now_box[0] += timedelta(days=30)

    headers = authenticated_headers()
    with TestClient(app) as client:
        shown = client.get("/api/quotes/resurface", headers=headers).json()["quote"]["id"]
        assert shown == ids[0]  # most overdue first
        seen = [shown]
        for _ in range(8):
            shown = client.post(
                "/api/quotes/resurface", headers=headers, json={"exclude_id": shown}
            ).json()["quote"]["id"]
            seen.append(shown)
    assert set(seen) == set(ids)

    weekly = []
    for _ in range(5):
        now_box[0] += timedelta(days=7)
        with transaction() as con:
            quote, _total = select_resurfaced_quote(con)
            assert quote is not None
            mark_quote_surfaced(con, quote["id"])
        weekly.append(quote["id"])
    assert set(weekly) == set(ids)


def test_upcoming_quotes_rotate_and_report_the_earliest_review(
    database,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now_box = [datetime(2026, 1, 1, tzinfo=UTC)]
    monkeypatch.setattr(db_module, "_quote_resurface_now", lambda: now_box[0])
    ids = _insert_quotes(_insert_read("Piranesi", "Susanna Clarke"), 3)
    with transaction() as con:
        for quote_id in ids:
            db_module.apply_quote_review_action(con, quote_id, "later")
            now_box[0] += timedelta(hours=1)

    seen = []
    for _ in range(3):
        now_box[0] += timedelta(minutes=1)
        with transaction() as con:
            quote, _total = select_resurfaced_quote(con)
            assert quote is not None
            mark_quote_surfaced(con, quote["id"])
        seen.append(quote["id"])
    assert seen == ids
    with connect() as con:
        result = db_module.select_resurfaced_quote_with_stats(con, exclude_id=ids[0])
    assert result["next_due_at"] == "2026-01-04 00:00:00.000000"


def test_stale_review_cards_change_nothing(database) -> None:
    archived, rated = _insert_quotes(_insert_read("Piranesi", "Susanna Clarke"), 2)
    headers = authenticated_headers()
    with TestClient(app) as client:

        def act(quote_id: int, action: str) -> dict:
            response = client.post(
                "/api/quotes/resurface",
                headers=headers,
                json={"quote_id": quote_id, "action": action, "review_count": 0},
            )
            assert response.status_code == 200
            return response.json()["reviewed_quote"]

        act(archived, "archive")
        assert act(archived, "soon")["review_state"] == "archived"

        first = act(rated, "later")
        assert act(rated, "later") == first
        assert (first["review_interval_days"], first["review_count"]) == (3, 1)

    with transaction() as con:
        restored = db_module.set_quote_review_state(con, rated, "active")
    assert restored == first  # an active quote keeps its schedule


@pytest.mark.parametrize("newest", ["keeper", "absorbed"])
def test_duplicate_merge_keeps_most_recent_quote_review_state(
    database,
    monkeypatch: pytest.MonkeyPatch,
    newest: str,
) -> None:
    from afterword_engine.reading_history_duplicates import (
        merge_reading_history_entries,
    )

    now_box = [datetime(2026, 1, 1, tzinfo=UTC)]
    monkeypatch.setattr(db_module, "_quote_resurface_now", lambda: now_box[0])
    keeper = _insert_read("Piranesi", "Susanna Clarke")
    absorbed = _insert_read("Piranesi: A Novel", "Susanna Clarke")
    (keeper_quote,) = _insert_quotes(keeper, 1)
    (absorbed_quote,) = _insert_quotes(absorbed, 1)
    older, newer = (
        (absorbed_quote, keeper_quote)
        if newest == "keeper"
        else (keeper_quote, absorbed_quote)
    )
    with transaction() as con:
        db_module.apply_quote_review_action(con, older, "later")
        now_box[0] += timedelta(days=1)
        expected = db_module.apply_quote_review_action(con, newer, "archive")
        merge_reading_history_entries(con, keeper_id=keeper, absorbed_ids=[absorbed])
    with connect() as con:
        (merged,) = fetch_book_quotes_map(con, [keeper])[keeper]
    assert expected is not None
    assert merged["id"] == keeper_quote
    for field in (
        "review_state",
        "review_interval_days",
        "review_count",
        "next_review_at",
        "last_reviewed_at",
    ):
        assert merged[field] == expected[field]
