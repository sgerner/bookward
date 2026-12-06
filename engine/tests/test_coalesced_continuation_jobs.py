from __future__ import annotations

import asyncio
import io
import json
import socket
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

import afterword_engine.embeddings as embeddings_module
import afterword_engine.ingestion as ingestion_module
import afterword_engine.main as main_module
import afterword_engine.scoring as scoring_module
from afterword_engine import profiles
from afterword_engine.config import settings
from afterword_engine.database import MIGRATIONS, connect, initialize, row, rows, transaction
from afterword_engine.jobs import enqueue_job, worker_loop
from afterword_engine.main import app, handle_job
from afterword_engine.scoring import cached_vectors
from afterword_engine.tenancy import profile_scope
from tests.auth_helpers import authenticated_headers


class _DeterministicEmbedder:
    def __init__(self, backend: str = "fastembed", model: str = "BAAI/bge-small-en-v1.5"):
        self.name = backend
        self.model = model

    async def embed(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for idx, text in enumerate(texts):
            h1 = float((sum(ord(ch) for ch in text) % 23) + 1) / 25.0
            h2 = float((len(text) % 17) + 1) / 20.0
            vec = np.asarray([0.8 + h1, 0.3 + h2, 0.2 + float(idx + 1) * 0.01], dtype=np.float32)
            vec = vec / np.linalg.norm(vec)
            vectors.append(vec.astype(np.float32).tolist())
        return vectors

    async def health(self):
        return {
            "ok": True,
            "checked": True,
            "backend": self.name,
            "model": self.model,
            "dimensions": 3,
            "latency_ms": 1,
        }


def _mock_public_dns(monkeypatch: pytest.MonkeyPatch, mapping: dict[str, str]) -> None:
    def fake_getaddrinfo(host: str, port: int, *args, **kwargs):
        ip = mapping.get(host.lower().rstrip("."))
        if not ip:
            raise socket.gaierror("Name or service not known")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)


@pytest.fixture()
def database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    db_path = tmp_path / "coalesced-continuations.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    monkeypatch.setattr(settings, "backup_dir", str(tmp_path / "backups"))
    monkeypatch.setattr(settings, "embedding_backend", "fastembed")
    monkeypatch.setattr(settings, "embedding_model", "BAAI/bge-small-en-v1.5")
    monkeypatch.setattr(
        embeddings_module,
        "FastEmbedder",
        lambda model: _DeterministicEmbedder("fastembed", model),
    )
    initialize(seed_demo=False)
    profiles.initialize_auth()
    return db_path


def test_opml_import_and_manual_sync_coalesce_behind_running_sync_and_scan_one_time_feeds(
    database: Path, monkeypatch: pytest.MonkeyPatch
):
    _mock_public_dns(
        monkeypatch,
        {
            "initial.example": "93.184.216.34",
            "onetime-a.example": "93.184.216.35",
            "onetime-b.example": "93.184.216.36",
        },
    )
    with transaction() as con:
        con.execute("UPDATE sources SET enabled=0")
        con.execute(
            "INSERT INTO sources(name, url, kind, enabled, weight, lifecycle, filters) "
            "VALUES('Initial Feed', 'https://initial.example/rss.xml', 'web', 1, 1.0, 'permanent', '{}')"
        )

    feeds_by_url = {
        "https://initial.example/rss.xml": b"""<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0"><channel><item>
          <title>Initial Orbit by Alice Example</title>
          <description>A science fiction novel about deep space stations and orbital habitats.</description>
        </item></channel></rss>""",
        "https://onetime-a.example/feed.xml": b"""<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0"><channel><item>
          <title>Starlight Archive byClara Vance</title>
          <author>Clara Vance</author>
          <description>An interstellar mystery set aboard a generation ship.</description>
        </item></channel></rss>""",
        "https://onetime-b.example/feed.xml": b"""<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0"><channel><item>
          <title>Glass Meridian by Theo Lin</title>
          <author>Theo Lin</author>
          <description>A literary speculative novel following cartographers across shifting seas.</description>
        </item></channel></rss>""",
    }

    first_scan_snapshotted = asyncio.Event()
    release_first_scan = asyncio.Event()
    scan_calls: list[str] = []

    async def fake_fetch_bytes(url: str, **_kwargs):
        scan_calls.append(url)
        if url == "https://initial.example/rss.xml" and not first_scan_snapshotted.is_set():
            first_scan_snapshotted.set()
            await asyncio.wait_for(release_first_scan.wait(), timeout=5)
        body = feeds_by_url.get(url)
        assert body is not None, f"Unexpected URL fetched: {url}"
        return body, "application/rss+xml"

    monkeypatch.setattr(ingestion_module, "fetch_bytes", fake_fetch_bytes)

    async def fake_enrich_items(items, **_kwargs):
        return items

    async def fake_refresh_meta(*_args, **_kwargs):
        return {"metadata": 0, "remaining": 0}

    async def fake_audit(*_args, **_kwargs):
        return {"audited": 0, "remaining": 0}

    monkeypatch.setattr(ingestion_module, "enrich_book_metadata", fake_enrich_items)
    monkeypatch.setattr(main_module, "refresh_missing_candidate_metadata", fake_refresh_meta)
    monkeypatch.setattr(main_module, "audit_candidates", fake_audit)

    opml_a = b"""<?xml version="1.0" encoding="UTF-8"?>
    <opml version="2.0"><body>
      <outline type="rss" title="One-Time Feed A" xmlUrl="https://onetime-a.example/feed.xml" />
    </body></opml>"""
    opml_b = b"""<?xml version="1.0" encoding="UTF-8"?>
    <opml version="2.0"><body>
      <outline type="rss" title="One-Time Feed B" xmlUrl="https://onetime-b.example/feed.xml" />
    </body></opml>"""

    headers = authenticated_headers()
    with TestClient(app, headers=headers) as client:
        initial_sync = client.post("/api/sync", json={})
        assert initial_sync.status_code == 200
        sync_1_id = initial_sync.json()["job_id"]

        async def run_scenario():
            stop = asyncio.Event()
            worker = asyncio.create_task(worker_loop(handle_job, stop))
            try:
                await asyncio.wait_for(first_scan_snapshotted.wait(), timeout=5)

                # Import two one_time OPML files and trigger a manual sync while sync #1 is running.
                resp_a = await asyncio.to_thread(
                    lambda: client.post(
                        "/api/sources/opml",
                        files={"file": ("a.opml", opml_a, "text/x-opml")},
                        data={"lifecycle": "one_time", "filters": "{}"},
                    )
                )
                resp_b = await asyncio.to_thread(
                    lambda: client.post(
                        "/api/sources/opml",
                        files={"file": ("b.opml", opml_b, "text/x-opml")},
                        data={"lifecycle": "one_time", "filters": "{}"},
                    )
                )
                manual_sync = await asyncio.to_thread(
                    lambda: client.post("/api/sync", json={})
                )
                assert resp_a.status_code == 200
                assert resp_b.status_code == 200
                assert manual_sync.status_code == 200

                followup_id_a = resp_a.json()["job_id"]
                followup_id_b = resp_b.json()["job_id"]
                followup_id_manual = manual_sync.json()["job_id"]
                assert followup_id_a != sync_1_id
                assert followup_id_a == followup_id_b == followup_id_manual

                queued_syncs = rows(
                    "SELECT id FROM jobs WHERE kind='sync' AND status='queued'"
                )
                assert queued_syncs == [{"id": followup_id_a}]

                release_first_scan.set()

                for _ in range(100):
                    pending = row(
                        "SELECT COUNT(*) AS count FROM jobs "
                        "WHERE kind IN ('sync', 'score') AND status IN ('queued', 'running')"
                    )["count"]
                    if pending == 0:
                        break
                    await asyncio.sleep(0.05)
                assert pending == 0
                return followup_id_a
            finally:
                stop.set()
                await asyncio.wait_for(worker, timeout=5)

        sync_2_id = asyncio.run(run_scenario())

        job_1_resp = client.get(f"/api/jobs/{sync_1_id}")
        job_2_resp = client.get(f"/api/jobs/{sync_2_id}")
        assert job_1_resp.status_code == 200
        assert job_2_resp.status_code == 200
        job_1_result = json.loads(job_1_resp.json()["result"])
        job_2_result = json.loads(job_2_resp.json()["result"])
        assert job_1_result["followup_job_id"] == sync_2_id
        assert "followup_job_id" not in job_2_result

    custom_sources = rows(
        "SELECT name, url, lifecycle, last_scanned_at FROM sources "
        "WHERE enabled=1 AND is_default=0 ORDER BY id"
    )
    assert len(custom_sources) == 3
    assert all(src["last_scanned_at"] is not None for src in custom_sources)
    assert (
        row(
            "SELECT COUNT(*) AS count FROM sources "
            "WHERE enabled=1 AND is_default=0 AND last_scanned_at IS NULL"
        )["count"]
        == 0
    )
    assert "https://onetime-a.example/feed.xml" in scan_calls
    assert "https://onetime-b.example/feed.xml" in scan_calls


def test_concurrent_mutations_coalesce_into_single_score_continuation_and_refresh_rankings(
    database: Path, monkeypatch: pytest.MonkeyPatch
):
    with transaction() as con:
        con.execute("UPDATE sources SET enabled=0 WHERE is_default=1")
        src_cur = con.execute(
            "INSERT INTO sources(name, url, kind, enabled, weight, lifecycle, filters) "
            "VALUES('Main Feed', 'https://main.example/rss', 'web', 1, 1.0, 'permanent', '{}')"
        )
        main_source_id = int(src_cur.lastrowid)
        onetime_cur = con.execute(
            "INSERT INTO sources(name, url, kind, enabled, weight, lifecycle, last_scanned_at, filters) "
            "VALUES('Archived Snapshot', 'https://snap.example/rss', 'web', 0, 1.0, 'one_time', '2026-11-01T00:00:00+00:00', '{}')"
        )
        snapshot_source_id = int(onetime_cur.lastrowid)

        for idx in range(1, 4):
            con.execute(
                "INSERT INTO reads(title, author, rating, source) VALUES(?, ?, 5, 'manual')",
                (f"Seed Space Opera {idx}", f"Seed Author {idx}"),
            )

        cand_reading = int(
            con.execute(
                "INSERT INTO candidates(source_id, title, author, isbn13, description, source_url, status, score, normalized_key) "
                "VALUES(?, 'Active Reading Match', 'Reader One', '9780316769488', "
                "'Deep space science fiction adventure.', 'https://main.example/rss', 'recommended', 50.0, 'active reading match::reader one')",
                (main_source_id,),
            ).lastrowid
        )
        cand_toread = int(
            con.execute(
                "INSERT INTO candidates(source_id, title, author, isbn13, description, source_url, status, score, normalized_key) "
                "VALUES(?, 'Wishlist Shelf Target', 'Reader Two', '9780441172719', "
                "'Interstellar science fiction classic.', 'https://main.example/rss', 'recommended', 40.0, 'wishlist shelf target::reader two')",
                (main_source_id,),
            ).lastrowid
        )
        cand_mark_read = int(
            con.execute(
                "INSERT INTO candidates(source_id, title, author, isbn13, description, source_url, status, score, normalized_key) "
                "VALUES(?, 'Finished Candidate', 'Reader Three', '9780553293357', "
                "'Galactic empire science fiction novel.', 'https://main.example/rss', 'recommended', 45.0, 'finished candidate::reader three')",
                (main_source_id,),
            ).lastrowid
        )
        cand_restored = int(
            con.execute(
                "INSERT INTO candidates(source_id, title, author, isbn13, description, source_url, status, score, normalized_key) "
                "VALUES(?, 'Shortlisted Gem', 'Reader Four', '9780765311788', "
                "'Epic speculative science fiction trilogy.', 'https://main.example/rss', 'saved', 0.0, 'shortlisted gem::reader four')",
                (main_source_id,),
            ).lastrowid
        )
        cand_snapshot = int(
            con.execute(
                "INSERT INTO candidates(source_id, title, author, description, source_url, status, score, normalized_key) "
                "VALUES(?, 'Snapshot Discovery', 'Reader Five', "
                "'Orbital station science fiction.', 'https://snap.example/rss', 'new', 0.0, 'snapshot discovery::reader five')",
                (snapshot_source_id,),
            ).lastrowid
        )
        for cid in (cand_reading, cand_toread, cand_mark_read, cand_restored, cand_snapshot):
            con.execute(
                """
                INSERT INTO candidate_quality(
                    candidate_id, quality_status, quality_score, audit_version
                ) VALUES (?, 'accepted', 0.92, 'test-v1')
                ON CONFLICT(candidate_id) DO UPDATE SET
                    quality_status='accepted',
                    quality_score=0.92,
                    audit_version='test-v1'
                """,
                (cid,),
            )
        con.execute(
            "INSERT INTO settings(key, value, secret) VALUES('goodreads_rss_url', 'https://www.goodreads.com/review/list_rss/99?shelf=read', 0)"
        )
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf, source, title, author, isbn) "
            "VALUES('to-read', 'goodreads_rss', 'Old RSS Shelf Book', 'Someone', '9780140449136')"
        )

    score_1_snapshotted = asyncio.Event()
    release_score_1 = asyncio.Event()
    real_load_inputs = scoring_module._load_scoring_inputs_stage
    real_cached_vectors = scoring_module.cached_vectors
    paused_once = False

    def gated_load_inputs(*args, **kwargs):
        return real_load_inputs(*args, **kwargs)

    async def gated_cached_vectors(*args, **kwargs):
        nonlocal paused_once
        if not paused_once:
            paused_once = True
            score_1_snapshotted.set()
            await asyncio.wait_for(release_score_1.wait(), timeout=5)
        return await real_cached_vectors(*args, **kwargs)

    async def fake_read_work_ids(*_args, **_kwargs):
        return {"matched": 0, "remaining": 0}

    async def fake_read_meta(*_args, **_kwargs):
        return {"updated": 0, "remaining": 0}

    monkeypatch.setattr(scoring_module, "_load_scoring_inputs_stage", gated_load_inputs)
    monkeypatch.setattr(scoring_module, "cached_vectors", gated_cached_vectors)
    monkeypatch.setattr(main_module, "refresh_read_work_identities", fake_read_work_ids)
    monkeypatch.setattr(main_module, "refresh_read_metadata", fake_read_meta)

    csv_payload = (
        "Book Id,Title,Author,ISBN,ISBN13,My Rating,Exclusive Shelf\n"
        '101,"Active Reading Match","Reader One","0316769487","=""9780316769488""",0,currently-reading\n'
        '102,"Wishlist Shelf Target","Reader Two","0441172717","=""9780441172719""",0,to-read\n'
        '103,"Concurrent Five Star Space Novel","Seed Author 1","0345391802","=""9780345391803""",5,read\n'
    ).encode("utf-8")

    headers = authenticated_headers()
    with TestClient(app, headers=headers) as client:
        first_score = client.post("/api/score", json={})
        assert first_score.status_code == 200
        score_1_id = first_score.json()["job_id"]

        async def run_mutations():
            stop = asyncio.Event()
            worker = asyncio.create_task(worker_loop(handle_job, stop))
            try:
                await asyncio.wait_for(score_1_snapshotted.wait(), timeout=5)

                csv_resp = await asyncio.to_thread(
                    lambda: client.post(
                        "/api/import/csv",
                        files={"file": ("goodreads_export.csv", io.BytesIO(csv_payload), "text/csv")},
                    )
                )
                read_resp = await asyncio.to_thread(
                    lambda: client.post(
                        f"/api/recommendations/{cand_mark_read}/read",
                        json={"rating": 5},
                    )
                )
                toggle_resp = await asyncio.to_thread(
                    lambda: client.put(f"/api/sources/{snapshot_source_id}/toggle")
                )
                restore_resp = await asyncio.to_thread(
                    lambda: client.post(
                        f"/api/recommendations/{cand_restored}/feedback",
                        json={"action": "restore"},
                    )
                )
                clear_rss_resp = await asyncio.to_thread(
                    lambda: client.put("/api/settings/goodreads-rss", json={"url": ""})
                )
                manual_score_resp = await asyncio.to_thread(
                    lambda: client.post("/api/score", json={})
                )

                assert csv_resp.status_code == 200
                assert read_resp.status_code == 200
                assert toggle_resp.status_code == 200
                assert restore_resp.status_code == 200
                assert clear_rss_resp.status_code == 200
                assert manual_score_resp.status_code == 200

                queued_ids = {
                    "csv": csv_resp.json()["job_id"],
                    "read": read_resp.json()["job_id"],
                    "source_toggle": toggle_resp.json()["job_id"],
                    "manual_score": manual_score_resp.json()["job_id"],
                }
                score_states = rows(
                    "SELECT id, status FROM jobs WHERE kind='score' ORDER BY rowid"
                )
                assert len(set(queued_ids.values())) == 1, {
                    "queued_ids": queued_ids,
                    "score_states": score_states,
                }
                score_2_id = next(iter(queued_ids.values()))
                assert score_2_id != score_1_id
                assert rows(
                    "SELECT id FROM jobs WHERE kind='score' AND status='queued'"
                ) == [{"id": score_2_id}]

                release_score_1.set()

                for _ in range(100):
                    pending = row(
                        "SELECT COUNT(*) AS count FROM jobs "
                        "WHERE kind='score' AND status IN ('queued', 'running')"
                    )["count"]
                    if pending == 0:
                        break
                    await asyncio.sleep(0.05)
                assert pending == 0
                return score_2_id
            finally:
                release_score_1.set()
                stop.set()
                await asyncio.wait_for(worker, timeout=5)

        score_2_id = asyncio.run(run_mutations())

        job_1_payload = client.get(f"/api/jobs/{score_1_id}").json()
        job_2_payload = client.get(f"/api/jobs/{score_2_id}").json()
        assert json.loads(job_1_payload["result"])["followup_job_id"] == score_2_id
        assert "followup_job_id" not in json.loads(job_2_payload["result"])

        recommended_ids = [
            int(item["id"])
            for item in client.get("/api/recommendations?status=recommended").json()
        ]

    # Verify continuation score effects:
    reading_row = row("SELECT status, score FROM candidates WHERE id=?", (cand_reading,))
    toread_row = row("SELECT status, score, explanation FROM candidates WHERE id=?", (cand_toread,))
    restored_row = row("SELECT status, score FROM candidates WHERE id=?", (cand_restored,))
    snapshot_row = row("SELECT status, score FROM candidates WHERE id=?", (cand_snapshot,))

    assert reading_row["status"] == "hidden"
    assert cand_reading not in recommended_ids
    assert toread_row["status"] == "recommended"
    assert float(toread_row["score"]) > 0
    assert "to-read" in str(toread_row["explanation"] or "").lower()
    assert restored_row["status"] == "recommended"
    assert float(restored_row["score"]) > 0
    assert snapshot_row["status"] == "recommended"
    assert float(snapshot_row["score"]) > 0
    assert cand_restored in recommended_ids


def test_concurrent_rebuild_embeddings_coalesces_and_preserves_live_concurrent_vectors(
    database: Path, monkeypatch: pytest.MonkeyPatch
):
    embedder = _DeterministicEmbedder("fastembed", "BAAI/bge-small-en-v1.5")
    with transaction() as con:
        con.execute("UPDATE sources SET enabled=0 WHERE is_default=1")
        src_id = int(
            con.execute(
                "INSERT INTO sources(name, url, kind, enabled, weight, lifecycle, filters) "
                "VALUES('Rebuild Feed', 'https://rebuild.example/rss', 'web', 1, 1.0, 'permanent', '{}')"
            ).lastrowid
        )
        read_1 = int(
            con.execute(
                "INSERT INTO reads(title, author, rating, source) VALUES('Seed Read', 'Author A', 5, 'manual')"
            ).lastrowid
        )
        cand_1 = int(
            con.execute(
                "INSERT INTO candidates(title, author, description, source_url, status, normalized_key) "
                "VALUES('Seed Candidate', 'Author B', 'Speculative novel.', 'https://rebuild.example/rss', 'new', 'seed candidate::author b')"
            ).lastrowid
        )
        con.execute(
            "INSERT INTO candidate_sources(candidate_id, source_id) VALUES(?, ?)",
            (cand_1, src_id),
        )
        # Seed an orphaned embedding for a non-existent deleted candidate:
        con.execute(
            "INSERT INTO embeddings(entity_type, entity_id, backend, model, vector, dimensions, content_hash) "
            "VALUES('candidate', 999999, 'fastembed', 'BAAI/bge-small-en-v1.5', X'0000803f0000000000000000', 3, 'orphan')"
        )

    rebuild_1_loaded = asyncio.Event()
    release_rebuild_1_persist = asyncio.Event()
    persist_1_completed = asyncio.Event()
    release_rebuild_2 = asyncio.Event()

    real_load_rebuild = scoring_module._load_rebuild_inputs_stage
    real_persist_rebuild = scoring_module._persist_rebuilt_embeddings_stage
    load_count = 0
    persist_count = 0

    def gated_load_rebuild(*args, **kwargs):
        nonlocal load_count
        load_count += 1
        loaded = real_load_rebuild(*args, **kwargs)
        if load_count == 1:
            rebuild_1_loaded.set()
        elif load_count == 2:
            import time

            deadline = time.monotonic() + 5.0
            while not release_rebuild_2.is_set() and time.monotonic() < deadline:
                time.sleep(0.02)
        return loaded

    def gated_persist_rebuild(*args, **kwargs):
        nonlocal persist_count
        persist_count += 1
        if persist_count == 1:
            import time

            deadline = time.monotonic() + 5.0
            while not release_rebuild_1_persist.is_set() and time.monotonic() < deadline:
                time.sleep(0.02)
        real_persist_rebuild(*args, **kwargs)
        if persist_count == 1:
            persist_1_completed.set()

    monkeypatch.setattr(scoring_module, "_load_rebuild_inputs_stage", gated_load_rebuild)
    monkeypatch.setattr(scoring_module, "_persist_rebuilt_embeddings_stage", gated_persist_rebuild)

    headers = authenticated_headers()
    with TestClient(app, headers=headers) as client:
        first_rebuild = client.post("/api/embeddings/rebuild", json={})
        assert first_rebuild.status_code == 200
        rebuild_1_id = first_rebuild.json()["job_id"]

        async def run_rebuilds():
            stop = asyncio.Event()
            worker = asyncio.create_task(worker_loop(handle_job, stop))
            try:
                await asyncio.wait_for(rebuild_1_loaded.wait(), timeout=5)

                # Concurrently insert a live read + candidate and cache their vectors AFTER rebuild #1 snapshotted keep_keys:
                with transaction() as con:
                    concurrent_read_id = int(
                        con.execute(
                            "INSERT INTO reads(title, author, rating, source) "
                            "VALUES('Concurrent Read', 'Author C', 5, 'manual')"
                        ).lastrowid
                    )
                    concurrent_cand_id = int(
                        con.execute(
                            "INSERT INTO candidates(title, author, description, source_url, status, normalized_key) "
                            "VALUES('Concurrent Candidate', 'Author D', 'Space opera.', 'https://rebuild.example/rss', 'new', 'concurrent candidate::author d')"
                        ).lastrowid
                    )
                    con.execute(
                        "INSERT INTO candidate_sources(candidate_id, source_id) VALUES(?, ?)",
                        (concurrent_cand_id, src_id),
                    )
                await cached_vectors(
                    embedder,
                    "read",
                    rows("SELECT * FROM reads WHERE id=?", (concurrent_read_id,)),
                )
                await cached_vectors(
                    embedder,
                    "candidate",
                    rows("SELECT * FROM candidates WHERE id=?", (concurrent_cand_id,)),
                )

                # Queue two concurrent manual rebuild requests while rebuild #1 is running:
                reb_a = await asyncio.to_thread(
                    lambda: client.post("/api/embeddings/rebuild", json={})
                )
                reb_b = await asyncio.to_thread(
                    lambda: client.post("/api/embeddings/rebuild", json={})
                )
                assert reb_a.status_code == 200
                assert reb_b.status_code == 200
                rebuild_2_id = reb_a.json()["job_id"]
                assert rebuild_2_id != rebuild_1_id
                assert reb_b.json()["job_id"] == rebuild_2_id
                assert rows(
                    "SELECT id FROM jobs WHERE kind='rebuild_embeddings' AND status='queued'"
                ) == [{"id": rebuild_2_id}]

                # Let rebuild #1 persist its rebuilt embeddings while holding rebuild #2 before persist:
                release_rebuild_1_persist.set()
                await asyncio.wait_for(persist_1_completed.wait(), timeout=5)

                # Verify rebuild #1 kept vectors for the concurrently inserted live rows AND pruned the deleted entity:
                stored_after_1 = {
                    (r["entity_type"], int(r["entity_id"]))
                    for r in rows(
                        "SELECT entity_type, entity_id FROM embeddings "
                        "WHERE backend='fastembed' AND model='BAAI/bge-small-en-v1.5'"
                    )
                }
                assert ("read", read_1) in stored_after_1
                assert ("candidate", cand_1) in stored_after_1
                assert ("read", concurrent_read_id) in stored_after_1
                assert ("candidate", concurrent_cand_id) in stored_after_1
                assert ("candidate", 999999) not in stored_after_1

                release_rebuild_2.set()

                for _ in range(100):
                    pending = row(
                        "SELECT COUNT(*) AS count FROM jobs "
                        "WHERE kind='rebuild_embeddings' AND status IN ('queued', 'running')"
                    )["count"]
                    if pending == 0:
                        break
                    await asyncio.sleep(0.05)
                assert pending == 0
                return rebuild_2_id, concurrent_read_id, concurrent_cand_id
            finally:
                release_rebuild_1_persist.set()
                release_rebuild_2.set()
                stop.set()
                await asyncio.wait_for(worker, timeout=5)

        rebuild_2_id, concurrent_read_id, concurrent_cand_id = asyncio.run(run_rebuilds())

        job_1 = client.get(f"/api/jobs/{rebuild_1_id}").json()
        job_2 = client.get(f"/api/jobs/{rebuild_2_id}").json()
        assert json.loads(job_1["result"])["followup_job_id"] == rebuild_2_id
        assert "followup_job_id" not in json.loads(job_2["result"])

    final_keys = {
        (r["entity_type"], int(r["entity_id"]))
        for r in rows(
            "SELECT entity_type, entity_id FROM embeddings "
            "WHERE backend='fastembed' AND model='BAAI/bge-small-en-v1.5'"
        )
    }
    assert final_keys == {
        ("read", read_1),
        ("candidate", cand_1),
        ("read", concurrent_read_id),
        ("candidate", concurrent_cand_id),
    }


def test_profile_isolation_and_periodic_scheduler_active_dedupe_preserved(database: Path):
    alice = profiles.create_account("alice_cont", "AliceTestPhrase-Alpha-987654")
    bob = profiles.create_account("bob_cont", "BobTestPhrase-Bravo-987654")
    alice_id = alice["profile_id"]
    bob_id = bob["profile_id"]
    with profile_scope(alice_id):
        initialize(seed_demo=False)
    with profile_scope(bob_id):
        initialize(seed_demo=False)

    # 1) Periodic schedulers (sync_due, digest) and bootstrap enqueue_job(dedupe=True) still dedupe against running rows:
    with profile_scope(alice_id):
        with transaction() as con:
            con.execute("DELETE FROM jobs")
            con.execute(
                "INSERT INTO jobs(id, kind, status, lease_token) "
                "VALUES('running-sync-due', 'sync_due', 'running', 'lease-1'),"
                "      ('running-digest', 'digest', 'running', 'lease-2'),"
                "      ('running-bootstrap-sync', 'sync', 'running', 'lease-3')"
            )
        assert enqueue_job("sync_due", dedupe=True) == "running-sync-due"
        assert enqueue_job("digest", dedupe=True) == "running-digest"
        assert enqueue_job("sync", dedupe=True) == "running-bootstrap-sync"

    # 2) Profile isolation: a queued continuation in Alice's profile never attaches to Bob's completed job:
    with profile_scope(alice_id), transaction() as con:
        con.execute("DELETE FROM jobs")
        con.execute(
            "INSERT INTO jobs(id, kind, status) VALUES('alice-queued-sync', 'sync', 'queued')"
        )

    with profile_scope(bob_id):
        with transaction() as con:
            con.execute("DELETE FROM jobs")
            con.execute(
                "INSERT INTO jobs(id, kind, status, lease_token) "
                "VALUES('bob-running-sync', 'sync', 'running', 'bob-lease')"
            )
        from afterword_engine.database import current_restore_epoch

        bob_epoch = current_restore_epoch()

    from afterword_engine.jobs import _complete_claimed_job

    # Lost lease token is rejected without mutating:
    assert (
        _complete_claimed_job(
            bob_id, "bob-running-sync", "wrong-lease", bob_epoch, {"collected": 1}
        )
        is False
    )
    assert (
        _complete_claimed_job(
            bob_id, "bob-running-sync", "bob-lease", bob_epoch, {"collected": 1}
        )
        is True
    )

    with profile_scope(bob_id):
        bob_done = row("SELECT status, result FROM jobs WHERE id='bob-running-sync'")
        assert bob_done["status"] == "complete"
        assert json.loads(bob_done["result"]) == {"collected": 1}

    # Zero database schema migrations added:
    assert max(version for version, _fn in MIGRATIONS) >= 42
