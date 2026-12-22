from __future__ import annotations

import csv
import io

import pytest
from fastapi.testclient import TestClient

from afterword_engine import database
from afterword_engine.database import (
    AUDIO_MINUTES_MIGRATION_VERSION,
    connect,
    initialize,
)
from afterword_engine.ingestion import import_goodreads_csv
from afterword_engine.library_export import (
    LIBRARY_CSV_HEADERS,
    build_library_export_payload,
    export_library_csv,
)
from afterword_engine.main import app
from auth_helpers import authenticated_headers


@pytest.fixture()
def isolated_db(tmp_path, monkeypatch):
    db_path = tmp_path / "afterword.db"
    monkeypatch.setenv("AFTERWORD_DB", str(db_path))
    monkeypatch.setattr(database.settings, "db", str(db_path))
    initialize(seed_demo=False)
    return db_path


def _insert_candidate(
    con,
    *,
    title: str,
    author: str,
    status: str = "saved",
    score: float = 85.0,
    source_id: int = 10,
    book_format: str | None = None,
    audio_minutes: int | None = None,
    normalized_key: str | None = None,
) -> int:
    con.execute(
        "INSERT OR IGNORE INTO sources (id, name, url, kind, enabled) "
        "VALUES (?, 'Test Source', 'https://example.com/feed', 'rss', 1)",
        (source_id,),
    )
    key = normalized_key or f"{title.lower()}::{author.lower()}::{status}"
    cur = con.execute(
        """
        INSERT INTO candidates (
            title, author, description, cover_url, source_url, source_id,
            genres, score, explanation, status, normalized_key, book_format, audio_minutes
        ) VALUES (?, ?, 'A synopsis', '', '', ?, '["Speculative"]', ?, '["Match"]', ?, ?, ?, ?)
        """,
        (title, author, source_id, score, status, key, book_format, audio_minutes),
    )
    candidate_id = int(cur.lastrowid)
    con.execute(
        """
        INSERT OR REPLACE INTO candidate_quality (
            candidate_id, quality_status, metadata_confidence, flags_json
        ) VALUES (?, 'accepted', 0.9, '[]')
        """,
        (candidate_id,),
    )
    con.execute(
        "INSERT OR IGNORE INTO candidate_sources (candidate_id, source_id) VALUES (?, ?)",
        (candidate_id, source_id),
    )
    return candidate_id


def test_upgrade_from_preview_with_recommended_by_at_version_66(tmp_path, monkeypatch):
    db_path = tmp_path / "preview.db"
    monkeypatch.setenv("AFTERWORD_DB", str(db_path))
    monkeypatch.setattr(database.settings, "db", str(db_path))
    migrations = database.MIGRATIONS
    preview = [m for m in migrations if m[0] < 66]
    preview.append((66, """
        ALTER TABLE reads ADD COLUMN recommended_by TEXT;
        ALTER TABLE candidates ADD COLUMN recommended_by TEXT;
    """))
    monkeypatch.setattr(database, "MIGRATIONS", preview)
    initialize(seed_demo=False)
    with connect() as con:
        con.execute(
            "INSERT INTO reads(title, author, source, recommended_by) "
            "VALUES ('Preview', 'Author', 'manual', 'Friend')"
        )
        con.commit()

    monkeypatch.setattr(database, "MIGRATIONS", migrations)
    initialize(seed_demo=False)
    with connect() as con:
        row = con.execute(
            "SELECT recommended_by, audio_minutes FROM reads WHERE title='Preview'"
        ).fetchone()
        assert tuple(row) == ("Friend", None)
        assert "audio_minutes" in {
            col["name"] for col in con.execute("PRAGMA table_info(candidates)")
        }


def test_migration_66_adds_nullable_audio_minutes_on_fresh_and_upgraded_dbs(
    tmp_path, monkeypatch
):
    db_path = tmp_path / "upgrade.db"
    monkeypatch.setenv("AFTERWORD_DB", str(db_path))
    monkeypatch.setattr(database.settings, "db", str(db_path))

    original_migrations = list(database.MIGRATIONS)
    monkeypatch.setattr(
        database,
        "MIGRATIONS",
        [m for m in original_migrations if m[0] < AUDIO_MINUTES_MIGRATION_VERSION],
    )
    initialize(seed_demo=False)
    with connect() as con:
        read_cols_before = {
            row["name"] for row in con.execute("PRAGMA table_info(reads)").fetchall()
        }
        cand_cols_before = {
            row["name"]
            for row in con.execute("PRAGMA table_info(candidates)").fetchall()
        }
        assert "audio_minutes" not in read_cols_before
        assert "audio_minutes" not in cand_cols_before
        con.execute(
            "INSERT INTO reads (title, author, rating, source) VALUES ('Pre-migration Book', 'Author A', 5, 'manual')"
        )
        con.commit()

    monkeypatch.setattr(database, "MIGRATIONS", original_migrations)
    initialize(seed_demo=False)
    with connect() as con:
        read_cols_after = {
            row["name"] for row in con.execute("PRAGMA table_info(reads)").fetchall()
        }
        cand_cols_after = {
            row["name"]
            for row in con.execute("PRAGMA table_info(candidates)").fetchall()
        }
        assert "audio_minutes" in read_cols_after
        assert "audio_minutes" in cand_cols_after
        row = con.execute(
            "SELECT title, audio_minutes FROM reads WHERE title = 'Pre-migration Book'"
        ).fetchone()
        assert row is not None
        assert row["audio_minutes"] is None


def test_audio_minutes_endpoints_validation_roundtrip_and_mark_read(isolated_db):
    with connect() as con:
        read_id = int(
            con.execute(
                "INSERT INTO reads (title, author, rating, read_at, book_format, source) "
                "VALUES ('Project Hail Mary', 'Andy Weir', 5, '2026-03-01', 'audiobook', 'manual')"
            ).lastrowid
        )
        cand_id = _insert_candidate(
            con,
            title="The Martian",
            author="Andy Weir",
            status="saved",
            book_format="audiobook",
        )
        con.commit()

    client = TestClient(app)
    headers = authenticated_headers()

    # Invalid values return HTTP 422
    for invalid in [0, -15, True, False, 12.5, "120", 60001]:
        r_read = client.put(
            f"/api/reading-history/{read_id}",
            json={"audio_minutes": invalid},
            headers=headers,
        )
        assert r_read.status_code == 422, f"Expected 422 for read audio_minutes={invalid!r}"

        r_cand = client.put(
            f"/api/recommendations/{cand_id}/metadata",
            json={"audio_minutes": invalid},
            headers=headers,
        )
        assert r_cand.status_code == 422, f"Expected 422 for cand audio_minutes={invalid!r}"

        r_mark = client.post(
            f"/api/recommendations/{cand_id}/read",
            json={"rating": 5, "audio_minutes": invalid},
            headers=headers,
        )
        assert r_mark.status_code == 422, f"Expected 422 for mark-read audio_minutes={invalid!r}"

    # Valid update on reading history
    resp = client.put(
        f"/api/reading-history/{read_id}",
        json={"audio_minutes": 970},
        headers=headers,
    )
    assert resp.status_code == 200
    assert resp.json()["audio_minutes"] == 970

    hist = client.get("/api/reading-history", headers=headers)
    assert hist.status_code == 200
    items = hist.json()
    assert any(item["id"] == read_id and item["audio_minutes"] == 970 for item in items)

    # Clear back to null
    resp_clear = client.put(
        f"/api/reading-history/{read_id}",
        json={"audio_minutes": None},
        headers=headers,
    )
    assert resp_clear.status_code == 200
    assert resp_clear.json()["audio_minutes"] is None

    # Update candidate metadata and verify shortlist + mark-read transfer
    resp_cand = client.put(
        f"/api/recommendations/{cand_id}/metadata",
        json={"book_format": "audiobook", "audio_minutes": 659},
        headers=headers,
    )
    assert resp_cand.status_code == 200
    assert resp_cand.json()["audio_minutes"] == 659

    recs = client.get("/api/recommendations?status=saved", headers=headers)
    assert recs.status_code == 200
    assert any(c["id"] == cand_id and c["audio_minutes"] == 659 for c in recs.json())

    mark_resp = client.post(
        f"/api/recommendations/{cand_id}/read",
        json={"rating": 4.5},
        headers=headers,
    )
    assert mark_resp.status_code == 200
    with connect() as con:
        transferred = con.execute(
            "SELECT audio_minutes, book_format FROM reads WHERE title = 'The Martian'"
        ).fetchone()
        assert transferred is not None
        assert transferred["audio_minutes"] == 659
        assert transferred["book_format"] == "audiobook"


def test_goodreads_import_then_delete_read_keeps_audio_minutes(isolated_db):
    with connect() as con:
        cand_id = _insert_candidate(
            con,
            title="The Martian",
            author="Andy Weir",
            book_format="audiobook",
            audio_minutes=600,
        )
        con.commit()

    client = TestClient(app)
    headers = authenticated_headers()
    import_goodreads_csv(
        b"Title,Author,My Rating,Date Read,Exclusive Shelf\n"
        b"The Martian,Andy Weir,5,2026/03/01,read\n"
    )
    with connect() as con:
        read = con.execute("SELECT id,audio_minutes FROM reads").fetchone()
    assert read["audio_minutes"] == 600

    assert (
        client.delete(f"/api/reading-history/{read['id']}", headers=headers).status_code
        == 200
    )
    with connect() as con:
        restored = con.execute(
            "SELECT status,audio_minutes FROM candidates WHERE id=?", (cand_id,)
        ).fetchone()
    assert tuple(restored) == ("recommended", 600)


def test_reading_goals_hours_target_validation_and_backward_compat(isolated_db):
    client = TestClient(app)
    headers = authenticated_headers()

    # Hours-only goal
    resp = client.put(
        "/api/settings/reading-goals",
        json={"year": "2026", "hours_target": 120},
        headers=headers,
    )
    assert resp.status_code == 200
    assert resp.json()["reading_goals"]["2026"] == {
        "books_target": None,
        "pages_target": None,
        "hours_target": 120,
    }

    # Combined books + pages + hours goal
    resp2 = client.put(
        "/api/settings/reading-goals",
        json={
            "year": "2026",
            "books_target": 24,
            "pages_target": 8000,
            "hours_target": 60,
        },
        headers=headers,
    )
    assert resp2.status_code == 200
    assert resp2.json()["reading_goals"]["2026"] == {
        "books_target": 24,
        "pages_target": 8000,
        "hours_target": 60,
    }

    # Goal without hours_target omits hours_target key for backward compatibility
    resp3 = client.put(
        "/api/settings/reading-goals",
        json={"year": "2025", "books_target": 12},
        headers=headers,
    )
    assert resp3.status_code == 200
    assert resp3.json()["reading_goals"]["2025"] == {
        "books_target": 12,
        "pages_target": None,
    }

    # Invalid hours_target values rejected with 400
    for bad in [0, -10, 10001, True, 12.5, "abc"]:
        bad_resp = client.put(
            "/api/settings/reading-goals",
            json={"year": "2026", "hours_target": bad},
            headers=headers,
        )
        assert bad_resp.status_code in (400, 422), f"Expected 400/422 for hours_target={bad!r}"

    # Verify persisted settings via GET /api/settings
    saved_resp = client.get("/api/settings", headers=headers)
    assert saved_resp.status_code == 200
    saved_goals = saved_resp.json()["reading_goals"]
    assert saved_goals["2026"]["hours_target"] == 60
    assert "hours_target" not in saved_goals["2025"]


def test_library_export_includes_audio_minutes_in_csv_and_json(isolated_db):
    with connect() as con:
        con.execute(
            "INSERT INTO reads (title, author, rating, read_at, book_format, audio_minutes, source) "
            "VALUES ('Audio Read', 'Author One', 5, '2026-01-15', 'audiobook', 750, 'manual')"
        )
        con.execute(
            "INSERT INTO reads (title, author, rating, read_at, book_format, audio_minutes, source) "
            "VALUES ('Print Read', 'Author Two', 4, '2026-02-15', 'print', NULL, 'manual')"
        )
        _insert_candidate(
            con,
            title="Audio Shortlist",
            author="Author Three",
            status="saved",
            book_format="audiobook",
            audio_minutes=480,
        )
        con.commit()

    payload = build_library_export_payload()
    assert payload["reads"][0]["audio_minutes"] in (750, None)
    by_title = {row["title"]: row for row in payload["reads"]}
    assert by_title["Audio Read"]["audio_minutes"] == 750
    assert by_title["Print Read"]["audio_minutes"] is None
    assert payload["shortlist"][0]["audio_minutes"] == 480

    assert "Audio Minutes" in LIBRARY_CSV_HEADERS
    csv_text = export_library_csv()
    rows = list(csv.DictReader(io.StringIO(csv_text)))
    csv_by_title = {row["Title"]: row for row in rows}
    assert csv_by_title["Audio Read"]["Audio Minutes"] == "750"
    assert csv_by_title["Print Read"]["Audio Minutes"] == ""
    assert csv_by_title["Audio Shortlist"]["Audio Minutes"] == "480"


def test_duplicate_detection_and_merge_preserves_and_resolves_audio_minutes(isolated_db):
    with connect() as con:
        id_a = int(
            con.execute(
                "INSERT INTO reads (title, author, rating, read_at, book_format, audio_minutes, source) "
                "VALUES ('Dune', 'Frank Herbert', 5, '2025-01-01', 'audiobook', 1262, 'manual')"
            ).lastrowid
        )
        id_b = int(
            con.execute(
                "INSERT INTO reads (title, author, rating, read_at, book_format, audio_minutes, source) "
                "VALUES ('Dune (Dune, #1)', 'Frank Herbert', 5, '2025-01-02', 'audiobook', NULL, 'manual')"
            ).lastrowid
        )
        id_c = int(
            con.execute(
                "INSERT INTO reads (title, author, rating, read_at, book_format, audio_minutes, source) "
                "VALUES ('Neuromancer', 'William Gibson', 4, '2025-03-01', 'audiobook', 630, 'manual')"
            ).lastrowid
        )
        id_d = int(
            con.execute(
                "INSERT INTO reads (title, author, rating, read_at, book_format, audio_minutes, source) "
                "VALUES ('Neuromancer: A Novel', 'William Gibson', 4, '2025-03-02', 'audiobook', 645, 'manual')"
            ).lastrowid
        )
        con.commit()

    client = TestClient(app)
    headers = authenticated_headers()

    # Duplicate list exposes audio_minutes
    dups_resp = client.get("/api/reading-history/duplicates", headers=headers)
    assert dups_resp.status_code == 200
    all_dup_items = [
        item
        for group in dups_resp.json()["groups"]
        for item in group["reads"]
    ]
    by_id = {item["id"]: item for item in all_dup_items}
    assert by_id[id_a]["audio_minutes"] == 1262
    assert by_id[id_b]["audio_minutes"] is None

    # Merge preserves single non-null audio_minutes automatically
    merge_ok = client.post(
        "/api/reading-history/merge",
        json={"keeper_id": id_b, "absorbed_ids": [id_a]},
        headers=headers,
    )
    assert merge_ok.status_code == 200
    assert merge_ok.json()["merged"]["audio_minutes"] == 1262

    # Merge with disagreeing audio_minutes returns 409 conflict
    merge_conflict = client.post(
        "/api/reading-history/merge",
        json={"keeper_id": id_c, "absorbed_ids": [id_d]},
        headers=headers,
    )
    assert merge_conflict.status_code == 409

    # Merge with explicit audio_minutes override succeeds
    merge_override = client.post(
        "/api/reading-history/merge",
        json={"keeper_id": id_c, "absorbed_ids": [id_d], "audio_minutes": 645},
        headers=headers,
    )
    assert merge_override.status_code == 200
    assert merge_override.json()["merged"]["audio_minutes"] == 645
    with connect() as con:
        row = con.execute(
            "SELECT audio_minutes FROM reads WHERE id = ?", (id_c,)
        ).fetchone()
        assert row is not None
        assert row["audio_minutes"] == 645
