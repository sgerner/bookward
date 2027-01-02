from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import numpy as np
import pytest
from auth_helpers import authenticated_headers
from fastapi.testclient import TestClient

from afterword_engine import database as db_module
from afterword_engine import embeddings, main, profiles, scoring
from afterword_engine.config import settings
from afterword_engine.database import (
    CUSTOM_FIELDS_MIGRATION_VERSION,
    MIGRATIONS,
    READS_IS_FAVORITE_MIGRATION_VERSION,
    connect,
    initialize,
    normalize_key,
    transaction,
)


def _insert_source(con: sqlite3.Connection, name: str, url: str) -> int:
    cur = con.execute(
        "INSERT INTO sources(name, url, enabled, kind, is_default) VALUES (?, ?, 1, 'rss', 0)",
        (name, url),
    )
    return int(cur.lastrowid or 0)


def _insert_candidate(
    con: sqlite3.Connection,
    *,
    title: str,
    author: str,
    source_id: int,
    score: float,
    status: str = "recommended",
    genres: list[str] | None = None,
) -> int:
    cur = con.execute(
        "INSERT INTO candidates(title, author, description, source_id, genres, score, status, normalized_key) "
        "VALUES (?, ?, '', ?, ?, ?, ?, ?)",
        (
            title,
            author,
            source_id,
            json.dumps(genres or []),
            score,
            status,
            normalize_key(title, author) + f"::{source_id}::{score}",
        ),
    )
    cid = int(cur.lastrowid or 0)
    con.execute(
        "UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id=?",
        (cid,),
    )
    return cid


def _insert_read(
    con: sqlite3.Connection,
    *,
    title: str,
    author: str,
    rating: float | None = 5.0,
    is_favorite: bool = False,
    exclude_from_recommendations: bool = False,
) -> int:
    cur = con.execute(
        "INSERT INTO reads(title, author, rating, source, is_favorite, exclude_from_recommendations) "
        "VALUES (?, ?, ?, 'manual', ?, ?)",
        (title, author, rating, int(is_favorite), int(exclude_from_recommendations)),
    )
    return int(cur.lastrowid or 0)


def _insert_embedding(
    con: sqlite3.Connection,
    *,
    entity_type: str,
    entity_id: int,
    vector: list[float],
) -> None:
    target = dict(
        con.execute("SELECT key, value FROM settings WHERE key IN ('embedding_backend', 'embedding_model')")
    )
    backend = target["embedding_backend"]
    model = target["embedding_model"]
    table = "reads" if entity_type == "read" else "candidates"
    item = dict(con.execute(f"SELECT * FROM {table} WHERE id=?", (entity_id,)).fetchone())
    digest = embeddings.content_hash(scoring.document(item))
    arr = np.asarray(vector, dtype=np.float32)
    con.execute(
        "INSERT OR REPLACE INTO embeddings(entity_type, entity_id, backend, model, vector, dimensions, content_hash) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (entity_type, entity_id, backend, model, arr.tobytes(), int(arr.size), digest),
    )


def _set_embedding_target(con: sqlite3.Connection, *, backend: str = "fastembed", model: str = "BAAI/bge-small-en-v1.5") -> None:
    con.execute("INSERT OR REPLACE INTO settings(key, value) VALUES ('embedding_backend', ?)", (backend,))
    con.execute("INSERT OR REPLACE INTO settings(key, value) VALUES ('embedding_model', ?)", (model,))


def test_migration_111_upgrades_from_110_cleanly_without_data_loss(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "upgrade_110_to_111.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    monkeypatch.setattr(settings, "backup_dir", "")

    full_migrations = list(MIGRATIONS)
    monkeypatch.setattr(
        db_module,
        "MIGRATIONS",
        [entry for entry in full_migrations if entry[0] <= CUSTOM_FIELDS_MIGRATION_VERSION],
    )
    initialize(seed_demo=False)
    with connect() as con:
        con.execute(
            "INSERT INTO reads(title, author, rating, source) VALUES ('Piranesi', 'Susanna Clarke', 5.0, 'manual')"
        )
        max_before = con.execute("SELECT MAX(version) AS v FROM schema_migrations").fetchone()["v"]
        assert max_before == CUSTOM_FIELDS_MIGRATION_VERSION

    # Upgrade 110 -> 111+ and verify idempotency.
    monkeypatch.setattr(db_module, "MIGRATIONS", full_migrations)
    initialize(seed_demo=False)
    initialize(seed_demo=False)

    with connect() as con:
        applied = {
            r["version"]
            for r in con.execute("SELECT version FROM schema_migrations").fetchall()
        }
        assert READS_IS_FAVORITE_MIGRATION_VERSION in applied
        assert MIGRATIONS[-1][0] >= READS_IS_FAVORITE_MIGRATION_VERSION
        row = con.execute(
            "SELECT title, author, rating, is_favorite FROM reads WHERE title='Piranesi'"
        ).fetchone()
        assert row is not None
        assert row["title"] == "Piranesi"
        assert row["rating"] == 5.0
        assert row["is_favorite"] == 0


def test_put_reading_history_favorite_persists_validates_and_skips_rescore() -> None:
    initialize(seed_demo=False)
    profiles.initialize_auth()
    with transaction() as con:
        unrated_id = _insert_read(con, title="Unrated Gem", author="A. Author", rating=None)
        three_star_id = _insert_read(con, title="Three Star Cult Hit", author="B. Author", rating=3.0)

    client = TestClient(main.app)
    headers = authenticated_headers()

    # Mark unrated book as favorite without queuing rescore.
    resp = client.put(
        f"/api/reading-history/{unrated_id}",
        json={"is_favorite": True},
        headers=headers,
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["is_favorite"] is True
    assert body["rating"] is None
    assert body["job_id"] is None

    # Mark sub-5-star book as favorite.
    resp2 = client.put(
        f"/api/reading-history/{three_star_id}",
        json={"is_favorite": True},
        headers=headers,
    )
    assert resp2.status_code == 200
    assert resp2.json()["is_favorite"] is True
    assert resp2.json()["job_id"] is None

    # Verify GET /api/reading-history and /api/overview return is_favorite and favorite_reads count.
    history_resp = client.get("/api/reading-history", headers=headers)
    assert history_resp.status_code == 200
    items_by_id = {item["id"]: item for item in history_resp.json()}
    assert items_by_id[unrated_id]["is_favorite"] is True
    assert items_by_id[three_star_id]["is_favorite"] is True

    overview_resp = client.get("/api/overview", headers=headers)
    assert overview_resp.status_code == 200
    assert overview_resp.json()["counts"]["favorite_reads"] == 2

    # Verify no background score jobs were queued.
    with connect() as con:
        score_jobs = con.execute("SELECT COUNT(*) c FROM jobs WHERE kind='score'").fetchone()["c"]
        assert score_jobs == 0

    # Reject non-boolean is_favorite values.
    for bad_value in ("true", 1, 0, None, ["yes"]):
        bad_resp = client.put(
            f"/api/reading-history/{unrated_id}",
            json={"is_favorite": bad_value},
            headers=headers,
        )
        assert bad_resp.status_code in (400, 422), f"Expected 400/422 for {bad_value!r}, got {bad_resp.status_code}"

    # Clear favorite.
    clear_resp = client.put(
        f"/api/reading-history/{unrated_id}",
        json={"is_favorite": False},
        headers=headers,
    )
    assert clear_resp.status_code == 200
    assert clear_resp.json()["is_favorite"] is False
    assert clear_resp.json()["job_id"] is None


def test_bulk_edit_reading_history_favorites_with_undo_and_no_rescore() -> None:
    initialize(seed_demo=False)
    profiles.initialize_auth()
    with transaction() as con:
        r1 = _insert_read(con, title="Book One", author="Author One", rating=5.0, is_favorite=False)
        r2 = _insert_read(con, title="Book Two", author="Author Two", rating=4.0, is_favorite=True)

    client = TestClient(main.app)
    headers = authenticated_headers()

    resp = client.post(
        "/api/reading-history/bulk-edit",
        json={"ids": [r1, r2], "is_favorite": True},
        headers=headers,
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["updated"] == 1
    assert data["job_id"] is None
    by_id = {item["id"]: item for item in data["items"]}
    assert by_id[r1]["is_favorite"] is True
    assert by_id[r1]["previous_favorite"] is False
    assert by_id[r1]["changed"] is True
    assert by_id[r2]["is_favorite"] is True
    assert by_id[r2]["previous_favorite"] is True
    assert by_id[r2]["changed"] is False

    # Undo via restore_items.
    undo_resp = client.post(
        "/api/reading-history/bulk-edit",
        json={
            "restore_items": [
                {"id": r1, "is_favorite": False},
                {"id": r2, "is_favorite": True},
            ]
        },
        headers=headers,
    )
    assert undo_resp.status_code == 200
    undo_data = undo_resp.json()
    assert undo_data["updated"] == 1
    assert undo_data["job_id"] is None
    undo_by_id = {item["id"]: item for item in undo_data["items"]}
    assert undo_by_id[r1]["is_favorite"] is False
    assert undo_by_id[r2]["is_favorite"] is True

    # Reject non-boolean in bulk-edit.
    bad_resp = client.post(
        "/api/reading-history/bulk-edit",
        json={"ids": [r1], "is_favorite": "yes"},
        headers=headers,
    )
    assert bad_resp.status_code in (400, 422)


def test_similar_to_favorites_ranks_from_averaged_embeddings_and_excludes_excluded_reads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    initialize(seed_demo=False)
    profiles.initialize_auth()
    monkeypatch.setattr(
        embeddings,
        "get_embedder",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("embedder must not be called")),
    )

    with transaction() as con:
        _set_embedding_target(con)
        source_id = _insert_source(con, "Speculative Feed", "https://example.com/spec.xml")
        fav1 = _insert_read(con, title="Favorite A", author="Author A", is_favorite=True)
        fav2 = _insert_read(con, title="Favorite B", author="Author B", is_favorite=True)
        excluded_fav = _insert_read(
            con,
            title="Excluded Favorite",
            author="Author X",
            is_favorite=True,
            exclude_from_recommendations=True,
        )
        non_fav = _insert_read(con, title="Regular Five Star", author="Author C", is_favorite=False)

        # fav1 = [1, 0, 0, 0], fav2 = [0, 1, 0, 0] -> centroid ~ [0.707, 0.707, 0, 0]
        # excluded_fav = [0, 0, 1, 0] MUST be excluded from centroid!
        _insert_embedding(con, entity_type="read", entity_id=fav1, vector=[1.0, 0.0, 0.0, 0.0])
        _insert_embedding(con, entity_type="read", entity_id=fav2, vector=[0.0, 1.0, 0.0, 0.0])
        _insert_embedding(con, entity_type="read", entity_id=excluded_fav, vector=[0.0, 0.0, 1.0, 0.0])
        _insert_embedding(con, entity_type="read", entity_id=non_fav, vector=[0.0, 0.0, 0.0, 1.0])

        blend_match = _insert_candidate(
            con, title="Blend Match", author="Cand 1", source_id=source_id, score=50.0
        )
        excluded_match = _insert_candidate(
            con, title="Excluded Direction Match", author="Cand 2", source_id=source_id, score=99.0
        )
        _insert_embedding(con, entity_type="candidate", entity_id=blend_match, vector=[0.707, 0.707, 0.0, 0.0])
        _insert_embedding(con, entity_type="candidate", entity_id=excluded_match, vector=[0.0, 0.0, 1.0, 0.0])

    client = TestClient(main.app)
    headers = authenticated_headers()

    resp = client.get(
        "/api/recommendations?status=recommended&similar_to_favorites=1",
        headers=headers,
    )
    assert resp.status_code == 200
    items = resp.json()
    assert [item["id"] for item in items] == [blend_match, excluded_match]
    anchor = json.loads(resp.headers["X-Bookward-Similar-Anchor"])
    assert anchor["entity_type"] == "favorites"
    assert anchor["cache_status"] == "cached"
    assert anchor["seed_count"] == 2
    assert anchor["total_seed_count"] == 2


def test_similar_to_favorites_empty_and_conflict_validation() -> None:
    initialize(seed_demo=False)
    profiles.initialize_auth()
    with transaction() as con:
        _set_embedding_target(con)
        source_id = _insert_source(con, "Feed", "https://example.com/feed.xml")
        read_id = _insert_read(con, title="Read Book", author="Author", is_favorite=False)
        cand_id = _insert_candidate(
            con, title="Candidate", author="Author", source_id=source_id, score=80.0
        )

    client = TestClient(main.app)
    headers = authenticated_headers()

    # Zero favorites -> empty result with uncached anchor metadata.
    empty_resp = client.get(
        "/api/recommendations?status=recommended&similar_to_favorites=1",
        headers=headers,
    )
    assert empty_resp.status_code == 200
    assert empty_resp.json() == []
    anchor = json.loads(empty_resp.headers["X-Bookward-Similar-Anchor"])
    assert anchor == {
        "entity_type": "favorites",
        "entity_id": 0,
        "title": "Favorite books",
        "author": "",
        "cache_status": "uncached",
        "seed_count": 0,
        "total_seed_count": 0,
    }

    # One favorite without cached embedding -> uncached with total_seed_count=1.
    client.put(f"/api/reading-history/{read_id}", json={"is_favorite": True}, headers=headers)
    uncached_resp = client.get(
        "/api/recommendations?status=recommended&similar_to_favorites=1",
        headers=headers,
    )
    assert uncached_resp.status_code == 200
    assert uncached_resp.json() == []
    uncached_anchor = json.loads(uncached_resp.headers["X-Bookward-Similar-Anchor"])
    assert uncached_anchor["entity_type"] == "favorites"
    assert uncached_anchor["cache_status"] == "uncached"
    assert uncached_anchor["seed_count"] == 0
    assert uncached_anchor["total_seed_count"] == 1

    # Conflicting seed combinations -> HTTP 400.
    for query in (
        f"similar_to_favorites=1&similar_to_read={read_id}",
        f"similar_to_favorites=1&similar_to_candidate={cand_id}",
        "similar_to_favorites=1&similar_to_list=1",
        f"similar_to_favorites=1&not_similar_to_read={read_id}",
        "similar_to_favorites=1&search=space&search_mode=semantic",
        "similar_to_favorites=1&sort=contrast",
    ):
        conflict_resp = client.get(
            f"/api/recommendations?status=recommended&{query}",
            headers=headers,
        )
        assert conflict_resp.status_code == 400, f"Expected 400 for {query}, got {conflict_resp.status_code}: {conflict_resp.text}"
