from pathlib import Path

from fastapi.testclient import TestClient

from afterword_engine import database as db_module
from afterword_engine import main as main_module
from afterword_engine.config import settings
from afterword_engine.database import (
    CANDIDATES_NOTE_MIGRATION_VERSION,
    MIGRATIONS,
    connect,
    initialize,
)
from afterword_engine.main import MAX_CANDIDATE_NOTE_LENGTH, app
from tests.auth_helpers import authenticated_headers


def test_migration_50_adds_candidates_note_column_and_initializes_empty(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "upgrade50.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    full_migrations = list(MIGRATIONS)
    monkeypatch.setattr(
        db_module,
        "MIGRATIONS",
        [entry for entry in full_migrations if entry[0] < CANDIDATES_NOTE_MIGRATION_VERSION],
    )
    initialize(seed_demo=False)

    with connect() as con:
        cols_before = {
            str(col[1])
            for col in con.execute("PRAGMA table_info(candidates)").fetchall()
        }
        assert "note" not in cols_before
        con.execute(
            "INSERT INTO candidates(title,author,description,source_url,status,normalized_key) "
            "VALUES('Piranesi','Susanna Clarke','Labyrinth house','https://example.test/piranesi','saved','piranesi::susanna clarke')"
        )
        con.commit()

    monkeypatch.setattr(db_module, "MIGRATIONS", full_migrations)
    initialize(seed_demo=False)
    # Re-running initialize must be idempotent.
    initialize(seed_demo=False)

    with connect() as con:
        cols_after = {
            str(col[1])
            for col in con.execute("PRAGMA table_info(candidates)").fetchall()
        }
        row = con.execute(
            "SELECT note FROM candidates WHERE title='Piranesi'"
        ).fetchone()
    assert "note" in cols_after
    assert row is not None
    assert row["note"] == ""


def test_put_candidate_note_validation_persistence_and_no_rescore_or_cache_eviction(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "candidate_notes.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    cache_clear_calls: list[str] = []
    monkeypatch.setattr(
        main_module,
        "clear_llm_rerank_cache",
        lambda profile_id: cache_clear_calls.append(profile_id),
    )

    with TestClient(app) as client:
        headers = authenticated_headers()
        with connect() as con:
            con.execute("DELETE FROM jobs")
            cursor = con.execute(
                "INSERT INTO candidates(title,author,description,source_url,status,normalized_key) "
                "VALUES('Piranesi','Susanna Clarke','Labyrinth house','https://example.test/1','saved','piranesi::susanna clarke')"
            )
            candidate_id = int(cursor.lastrowid)
            con.commit()

        # Unknown and non-positive candidate IDs return 404.
        assert (
            client.put(
                "/api/recommendations/999999/note",
                json={"note": "Missing"},
                headers=headers,
            ).status_code
            == 404
        )
        assert (
            client.put(
                "/api/recommendations/0/note",
                json={"note": "Zero"},
                headers=headers,
            ).status_code
            == 404
        )

        # Missing note key returns 400.
        assert (
            client.put(
                f"/api/recommendations/{candidate_id}/note",
                json={},
                headers=headers,
            ).status_code
            == 400
        )

        # Non-string types return 400.
        for bad_value in (123, True, ["note"], {"text": "note"}):
            resp = client.put(
                f"/api/recommendations/{candidate_id}/note",
                json={"note": bad_value},
                headers=headers,
            )
            assert resp.status_code == 400, f"Expected 400 for {bad_value!r}, got {resp.status_code}"

        # Over-length note returns 400.
        too_long = client.put(
            f"/api/recommendations/{candidate_id}/note",
            json={"note": "a" * (MAX_CANDIDATE_NOTE_LENGTH + 1)},
            headers=headers,
        )
        assert too_long.status_code == 400

        # Valid note normalizes CRLF/CR and trims surrounding whitespace.
        saved = client.put(
            f"/api/recommendations/{candidate_id}/note",
            json={"note": "  Recommended by Sam.\r\nAutumn book club pick.\rSecond line.  "},
            headers=headers,
        )
        assert saved.status_code == 200
        assert saved.json() == {
            "id": candidate_id,
            "note": "Recommended by Sam.\nAutumn book club pick.\nSecond line.",
            "status": "saved",
            "job_id": None,
        }

        # Clear via null.
        cleared_null = client.put(
            f"/api/recommendations/{candidate_id}/note",
            json={"note": None},
            headers=headers,
        )
        assert cleared_null.status_code == 200
        assert cleared_null.json()["note"] == ""

        # Save again, then clear via empty/whitespace string.
        assert (
            client.put(
                f"/api/recommendations/{candidate_id}/note",
                json={"note": "Winter cabin trip"},
                headers=headers,
            ).status_code
            == 200
        )
        cleared_blank = client.put(
            f"/api/recommendations/{candidate_id}/note",
            json={"note": "   \r\n  "},
            headers=headers,
        )
        assert cleared_blank.status_code == 200
        assert cleared_blank.json()["note"] == ""

        # Verify no rescore jobs queued and LLM rerank cache was never cleared.
        with connect() as con:
            jobs = con.execute("SELECT kind FROM jobs").fetchall()
        assert jobs == []
        assert cache_clear_calls == []


def test_recommendations_include_note_search_by_note_and_preserve_across_status_changes(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "note_search.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    with TestClient(app) as client:
        headers = authenticated_headers()
        with connect() as con:
            con.execute("DELETE FROM reads")
            source_id = int(con.execute("SELECT id FROM sources LIMIT 1").fetchone()["id"])
            c1 = int(
                con.execute(
                    "INSERT INTO candidates(title,author,description,source_url,source_id,status,score,normalized_key) "
                    "VALUES('Piranesi','Susanna Clarke','Marble halls','https://example.test/p',?,'saved',92,'piranesi::susanna clarke')",
                    (source_id,),
                ).lastrowid
            )
            c2 = int(
                con.execute(
                    "INSERT INTO candidates(title,author,description,source_url,source_id,status,score,normalized_key) "
                    "VALUES('The Left Hand of Darkness','Ursula K. Le Guin','Ice world','https://example.test/l',?,'maybe_later',88,'left hand::ursula k le guin')",
                    (source_id,),
                ).lastrowid
            )
            con.execute(
                "INSERT INTO feedback(candidate_id, action) VALUES(?, 'maybe_later')",
                (c2,),
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id IN (?, ?)",
                (c1, c2),
            )
            con.commit()

        # Save distinct notes on both candidates.
        assert (
            client.put(
                f"/api/recommendations/{c1}/note",
                json={"note": "Recommended by Sam for autumn read-along"},
                headers=headers,
            ).status_code
            == 200
        )
        assert (
            client.put(
                f"/api/recommendations/{c2}/note",
                json={"note": "Winter cabin trip shortlist"},
                headers=headers,
            ).status_code
            == 200
        )

        # Shortlist search matches personal note.
        shortlist_search = client.get(
            "/api/recommendations",
            params={"status": "saved", "search": "read-along"},
            headers=headers,
        )
        assert shortlist_search.status_code == 200
        items = shortlist_search.json()
        assert [item["id"] for item in items] == [c1]
        assert items[0]["note"] == "Recommended by Sam for autumn read-along"

        # History (maybe_later) search matches personal note.
        history_search = client.get(
            "/api/recommendations",
            params={"status": "maybe_later", "search": "cabin trip"},
            headers=headers,
        )
        assert history_search.status_code == 200
        hist_items = history_search.json()
        assert [item["id"] for item in hist_items] == [c2]
        assert hist_items[0]["note"] == "Winter cabin trip shortlist"

        # Promote maybe_later -> saved -> recommended and confirm note is preserved.
        promote = client.post(
            f"/api/recommendations/{c2}/feedback",
            json={"action": "save"},
            headers=headers,
        )
        assert promote.status_code == 200

        shortlist_after_promote = client.get(
            "/api/recommendations",
            params={"status": "saved", "search": "cabin trip"},
            headers=headers,
        )
        assert shortlist_after_promote.status_code == 200
        promoted_items = shortlist_after_promote.json()
        assert [item["id"] for item in promoted_items] == [c2]
        assert promoted_items[0]["note"] == "Winter cabin trip shortlist"

        restore = client.post(
            f"/api/recommendations/{c2}/feedback",
            json={"action": "restore"},
            headers=headers,
        )
        assert restore.status_code == 200

        with connect() as con:
            row = con.execute("SELECT status, note FROM candidates WHERE id=?", (c2,)).fetchone()
        assert row["status"] == "recommended"
        assert row["note"] == "Winter cabin trip shortlist"
