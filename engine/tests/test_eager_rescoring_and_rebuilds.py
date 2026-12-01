import asyncio
import json
import sqlite3
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

import afterword_engine.embeddings as embeddings_module
import afterword_engine.main as main_module
from afterword_engine.config import settings
from afterword_engine.database import MIGRATIONS, connect, initialize, row, rows, transaction
from afterword_engine.decision_evidence import build_decision_evidence
from afterword_engine.embeddings import get_embedder, resolve_embedding_target
from afterword_engine.interaction_personalization import load_cached_candidate_vectors
from afterword_engine.main import EngineSettings, app, overview_payload, safe_settings, tracked_recommendations
from afterword_engine.scoring import cached_vectors, rebuild_all_embeddings, score_all
from afterword_engine.scoring_evidence import (
    SCORING_BATCH_SCHEMA_VERSION,
    build_scoring_batch_evidence,
    load_scoring_batch,
    persist_scoring_batch,
)
from tests.auth_helpers import authenticated_headers


class _DeterministicModelEmbedder:
    def __init__(self, backend: str, model: str, bias: list[float]):
        self.name = backend
        self.model = model
        self._bias = np.asarray(bias, dtype=np.float32)

    async def embed(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for idx, text in enumerate(texts):
            signal = float((sum(ord(ch) for ch in text) % 17) + 1) / 20.0
            vec = self._bias + np.asarray([signal, float(idx + 1) * 0.03, 0.1], dtype=np.float32)
            vec = vec / np.linalg.norm(vec)
            vectors.append(vec.astype(np.float32).tolist())
        return vectors

    async def health(self):
        return {
            "ok": True,
            "checked": True,
            "backend": self.name,
            "model": self.model,
            "dimensions": int(self._bias.size),
            "latency_ms": 1,
        }


@pytest.fixture()
def database(tmp_path: Path, monkeypatch):
    db_path = tmp_path / "eager-rescoring.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    monkeypatch.setattr(
        settings,
        "embedding_allowed_hosts",
        "ollama,ollama-a,ollama-b,ollama-c,ollama-1,ollama-mid-score,api.example.com",
    )
    initialize()
    return db_path


def test_fastembed_default_hashing_768_resolves_across_serving_provenance_and_settings(
    database, monkeypatch
):
    monkeypatch.setattr(settings, "embedding_backend", "fastembed")
    monkeypatch.setattr(settings, "embedding_model", "hashing-768")

    fake_bge = _DeterministicModelEmbedder(
        "fastembed", "BAAI/bge-small-en-v1.5", [0.9, 0.2, 0.1]
    )
    monkeypatch.setattr(
        embeddings_module,
        "FastEmbedder",
        lambda model: _DeterministicModelEmbedder("fastembed", model, [0.9, 0.2, 0.1]),
    )

    embedder = get_embedder()
    assert (embedder.name, embedder.model) == ("fastembed", "BAAI/bge-small-en-v1.5")

    candidates = rows("SELECT * FROM candidates ORDER BY id")
    persisted = asyncio.run(cached_vectors(fake_bge, "candidate", candidates))
    assert len(persisted) == len(candidates)

    with connect() as con:
        loaded = load_cached_candidate_vectors(candidates, connection=con)
        assert set(loaded) == {int(item["id"]) for item in candidates}

        projected = safe_settings(include_api_tokens=False, connection=con)
        assert projected["embedding_backend"] == "fastembed"
        assert projected["embedding_model"] == "BAAI/bge-small-en-v1.5"

        evidence = build_decision_evidence(
            con,
            base_pool=candidates[:2],
            personalized_pool=candidates[:2],
            final_pool=candidates[:2],
            interaction_events=[],
            cached_vectors={int(c["id"]): loaded[int(c["id"])] for c in candidates[:2]},
            ranking_metadata={},
            discovery_slate_metadata={},
            request_context={},
        )

    assert evidence["capture_status"] == "complete"
    assert evidence["policy"]["embedding_backend"] == "fastembed"
    assert evidence["policy"]["embedding_model"] == "BAAI/bge-small-en-v1.5"
    assert len(evidence["vectors"]) == 2
    for manifest_entry in evidence["vectors"]:
        assert manifest_entry["backend"] == "fastembed"
        assert manifest_entry["model"] == "BAAI/bge-small-en-v1.5"
    assert len(evidence["_vector_artifacts"]) == 2
    for descriptor in evidence["_vector_artifacts"]:
        assert descriptor["backend"] == "fastembed"
        assert descriptor["model"] == "BAAI/bge-small-en-v1.5"
        assert descriptor["source_hash_status"] == "cache_match"


@pytest.mark.parametrize("raw_model", ["", "   ", "hashing-768"])
def test_openai_compatible_rejects_blank_or_default_local_model(database, raw_model):
    assert resolve_embedding_target("openai-compatible", raw_model) == (
        "openai-compatible",
        "",
    )
    with pytest.raises(ValueError, match="explicit model"):
        get_embedder("openai-compatible", raw_model, "https://api.example.com/v1", "k1")

    with pytest.raises(ValueError, match="explicit model"):
        EngineSettings(
            embedding_backend="openai-compatible",
            embedding_model=raw_model,
            embedding_url="https://api.example.com/v1",
            embedding_api_key="k1",
        ).validate_values()

    with TestClient(app, headers=authenticated_headers()) as client:
        res = client.put(
            "/api/settings",
            json={
                "embedding_backend": "openai-compatible",
                "embedding_model": raw_model,
                "embedding_url": "https://api.example.com/v1",
                "embedding_api_key": "k1",
            },
        )
    assert res.status_code == 400
    assert "explicit model" in res.json()["detail"]


def test_put_settings_queues_rebuild_on_target_or_endpoint_change_and_skips_unrelated_updates(
    database, monkeypatch
):
    def fake_get_embedder(backend=None, model=None, url=None, api_key=None):
        resolved_backend, resolved_model = resolve_embedding_target(backend, model)
        if resolved_backend == "openai-compatible" and not resolved_model:
            raise ValueError("OpenAI-compatible providers require an explicit model name")
        return _DeterministicModelEmbedder(resolved_backend, resolved_model, [0.6, 0.5, 0.2])

    monkeypatch.setattr(main_module, "get_embedder", fake_get_embedder)

    client = TestClient(app, headers=authenticated_headers())

    # 1) Switching from default (local, hashing-768) to fastembed (default BGE) queues rebuild_embeddings.
    first = client.put(
        "/api/settings",
        json={
            "embedding_backend": "fastembed",
            "embedding_model": "hashing-768",
            "embedding_url": "",
            "embedding_api_key": "",
        },
    )
    assert first.status_code == 200
    first_body = first.json()
    assert first_body["saved"] is True
    assert first_body["rebuild_job_id"]
    queued_jobs = rows("SELECT id, kind, status FROM jobs WHERE kind='rebuild_embeddings'")
    assert len(queued_jobs) == 1
    assert queued_jobs[0]["id"] == first_body["rebuild_job_id"]
    assert queued_jobs[0]["status"] == "queued"

    # Clear queued job so subsequent checks verify fresh scheduling vs skipping cleanly.
    with transaction() as con:
        con.execute("DELETE FROM jobs")

    # 2) Re-saving the exact same resolved target does NOT queue a rebuild.
    noop = client.put(
        "/api/settings",
        json={
            "embedding_backend": "fastembed",
            "embedding_model": "BAAI/bge-small-en-v1.5",
            "embedding_url": "",
            "embedding_api_key": "",
        },
    )
    assert noop.status_code == 200
    assert noop.json()["rebuild_job_id"] is None
    assert row("SELECT COUNT(*) AS count FROM jobs")["count"] == 0

    # 3) API-key-only update runs health check but skips rebuild_embeddings.
    key_only = client.put(
        "/api/settings",
        json={
            "embedding_backend": "fastembed",
            "embedding_model": "BAAI/bge-small-en-v1.5",
            "embedding_url": "",
            "embedding_api_key": "key-v1",
        },
    )
    assert key_only.status_code == 200
    assert key_only.json()["embedding"]["ok"] is True
    assert key_only.json()["rebuild_job_id"] is None
    assert row("SELECT COUNT(*) AS count FROM jobs")["count"] == 0

    # 4) Librarr-only update skips both health check and rebuild_embeddings.
    librarr_only = client.put("/api/settings", json={"librarr_media_type": "ebook"})
    assert librarr_only.status_code == 200
    assert librarr_only.json()["embedding"]["checked"] is False
    assert librarr_only.json()["rebuild_job_id"] is None
    assert row("SELECT COUNT(*) AS count FROM jobs")["count"] == 0

    # 5) Switching to ollama queues rebuild_embeddings; changing endpoint URL queues another;
    #    trailing-slash-only URL normalization does NOT queue a duplicate rebuild.
    ollama_first = client.put(
        "/api/settings",
        json={
            "embedding_backend": "ollama",
            "embedding_model": "qwen3-embedding:0.6b",
            "embedding_url": "http://ollama-a:11434",
        },
    )
    assert ollama_first.status_code == 200
    assert ollama_first.json()["rebuild_job_id"]
    with transaction() as con:
        con.execute("DELETE FROM jobs")

    trailing_slash = client.put(
        "/api/settings",
        json={
            "embedding_backend": "ollama",
            "embedding_model": "qwen3-embedding:0.6b",
            "embedding_url": "http://ollama-a:11434/",
        },
    )
    assert trailing_slash.status_code == 200
    assert trailing_slash.json()["rebuild_job_id"] is None
    assert row("SELECT COUNT(*) AS count FROM jobs")["count"] == 0

    endpoint_changed = client.put(
        "/api/settings",
        json={
            "embedding_backend": "ollama",
            "embedding_model": "qwen3-embedding:0.6b",
            "embedding_url": "http://ollama-b:11434",
        },
    )
    assert endpoint_changed.status_code == 200
    assert endpoint_changed.json()["rebuild_job_id"]
    assert row("SELECT COUNT(*) AS count FROM jobs WHERE kind='rebuild_embeddings'")["count"] == 1


def test_migration_36_and_scoring_batch_columns_preserve_immutability_and_legacy_policy_fallback(
    tmp_path: Path, monkeypatch
):
    from afterword_engine import scoring_evidence as scoring_evidence_module
    from afterword_engine.database import _execute_migration_script

    upgrade_db = tmp_path / "migration-35-to-36.db"
    monkeypatch.setattr(settings, "db", str(upgrade_db))

    # Build a real database through Migration 35 (simulating pre-Migration-36 main state).
    raw_con = sqlite3.connect(upgrade_db)
    try:
        raw_con.execute(
            "CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
        )
        for version, sql in MIGRATIONS:
            if version >= 36:
                continue
            _execute_migration_script(raw_con, sql)
            raw_con.execute("INSERT INTO schema_migrations(version) VALUES(?)", (version,))
        raw_con.commit()
    finally:
        raw_con.close()

    # Re-run initialize() twice to apply Migration 36 and verify idempotency + immutability.
    initialize(seed_demo=False)
    initialize(seed_demo=False)

    assert row("SELECT version FROM schema_migrations WHERE version=36") == {"version": 36}

    with transaction() as con:
        cols = {
            item["name"]: item
            for item in con.execute("PRAGMA table_info(scoring_batches)").fetchall()
        }
        assert "embedding_backend" in cols
        assert "embedding_model" in cols

        # Raw incomplete-batch inserts omitting the new columns continue to succeed with DEFAULT ''.
        con.execute(
            "INSERT INTO scoring_batches(id, schema_version, capture_status, reason, captured_at) "
            "VALUES('raw-incomplete-legacy', 2, 'incomplete', 'fixture', '2026-10-01T00:00:00+00:00')"
        )
        raw_inc = con.execute(
            "SELECT embedding_backend, embedding_model FROM scoring_batches WHERE id='raw-incomplete-legacy'"
        ).fetchone()
        assert (raw_inc["embedding_backend"], raw_inc["embedding_model"]) == ("", "")

        # _insert_incomplete via persist_scoring_batch writes embedding_backend and embedding_model.
        monkeypatch.setattr(scoring_evidence_module, "MAX_SCORING_READS", 0)
        inc_ev = build_scoring_batch_evidence(
            con,
            captured_at="2026-10-02T00:00:00+00:00",
            read_history=[{"id": 1, "title": "R", "author": "A"}],
            rated_reads=[],
            candidates=[],
            ranked=[],
            read_vectors=[],
            candidate_vectors={},
            backend="fastembed",
            model="BAAI/bge-small-en-v1.5",
            scoring_batch_size=64,
        )
        assert persist_scoring_batch(con, batch_id="typed-incomplete", evidence=inc_ev) == "incomplete"
        typed_inc = load_scoring_batch(con, "typed-incomplete")
        assert typed_inc["capture_status"] == "incomplete"
        assert typed_inc["embedding_backend"] == "fastembed"
        assert typed_inc["embedding_model"] == "BAAI/bge-small-en-v1.5"

        # Immutability trigger remains intact.
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            con.execute(
                "UPDATE scoring_batches SET embedding_model='tampered' WHERE id='typed-incomplete'"
            )


def test_base_score_provenance_flags_cross_model_batches_including_legacy_policy_blobs(
    database, monkeypatch
):
    model_a = _DeterministicModelEmbedder("fastembed", "BAAI/bge-small-en-v1.5", [0.8, 0.3, 0.1])
    model_b = _DeterministicModelEmbedder("ollama", "qwen3-embedding:0.6b", [0.2, 0.9, 0.1])

    with transaction() as con:
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES('embedding_backend','fastembed',0) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value"
        )
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES('embedding_model','BAAI/bge-small-en-v1.5',0) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value"
        )

    assert asyncio.run(score_all(embedder=model_a)) == 4

    with connect() as con:
        all_cands = [
            dict(r)
            for r in con.execute(
                "SELECT * FROM candidates WHERE status='recommended' ORDER BY id"
            ).fetchall()
        ]
        batch_a = all_cands[0]["score_batch_id"]
        batch_row = con.execute(
            "SELECT embedding_backend, embedding_model FROM scoring_batches WHERE id=?",
            (batch_a,),
        ).fetchone()
        assert (batch_row["embedding_backend"], batch_row["embedding_model"]) == (
            "fastembed",
            "BAAI/bge-small-en-v1.5",
        )

        matching_prov = build_decision_evidence(
            con,
            base_pool=all_cands[:2],
            personalized_pool=all_cands[:2],
            final_pool=all_cands[:2],
            interaction_events=[],
            cached_vectors={},
            ranking_metadata={},
            discovery_slate_metadata={},
            request_context={},
        )["base_score_provenance"]
        assert matching_prov["derivation_status"] == "complete"
        assert [c["status"] for c in matching_prov["candidates"]] == [
            "replayable",
            "replayable",
        ]

    # Simulate a pre-Migration-34 legacy complete batch by inserting a copy of batch_a with empty model columns.
    with transaction() as con:
        orig = con.execute("SELECT * FROM scoring_batches WHERE id=?", (batch_a,)).fetchone()
        legacy_batch_id = "legacy-pre-m34-batch"
        con.execute(
            "INSERT INTO scoring_batches("
            "id,schema_version,capture_status,reason,captured_at,payload_encoding,payload,"
            "payload_sha256,payload_bytes,read_count,candidate_count,vector_count,"
            "embedding_backend,embedding_model) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                legacy_batch_id,
                orig["schema_version"],
                orig["capture_status"],
                orig["reason"],
                orig["captured_at"],
                orig["payload_encoding"],
                orig["payload"],
                orig["payload_sha256"],
                orig["payload_bytes"],
                orig["read_count"],
                orig["candidate_count"],
                orig["vector_count"],
                "",
                "",
            ),
        )
        first_cid = int(all_cands[0]["id"])
        second_cid = int(all_cands[1]["id"])
        con.execute(
            "INSERT INTO scoring_batch_candidates(batch_id,candidate_id,score,identity_hash,input_content_hash) "
            "SELECT ?,candidate_id,score,identity_hash,input_content_hash "
            "FROM scoring_batch_candidates WHERE batch_id=? AND candidate_id=?",
            (legacy_batch_id, batch_a, first_cid),
        )
        con.execute(
            "UPDATE candidates SET score_batch_id=? WHERE id=?",
            (legacy_batch_id, first_cid),
        )

    # Under fastembed BGE, the legacy batch's policy JSON matches -> still complete!
    with connect() as con:
        refreshed_pair = [
            dict(r)
            for r in con.execute(
                "SELECT * FROM candidates WHERE id IN (?,?) ORDER BY id",
                (first_cid, second_cid),
            ).fetchall()
        ]
        legacy_match = build_decision_evidence(
            con,
            base_pool=refreshed_pair,
            personalized_pool=refreshed_pair,
            final_pool=refreshed_pair,
            interaction_events=[],
            cached_vectors={},
            ranking_metadata={},
            discovery_slate_metadata={},
            request_context={},
        )["base_score_provenance"]
        assert legacy_match["derivation_status"] == "complete"

    # Switch active settings to ollama/qwen3 without rescoring yet -> all candidates become embedding_model_mismatch ("incomplete").
    with transaction() as con:
        con.execute("UPDATE settings SET value='ollama' WHERE key='embedding_backend'")
        con.execute(
            "UPDATE settings SET value='qwen3-embedding:0.6b' WHERE key='embedding_model'"
        )

    with connect() as con:
        mismatch_all = build_decision_evidence(
            con,
            base_pool=refreshed_pair,
            personalized_pool=refreshed_pair,
            final_pool=refreshed_pair,
            interaction_events=[],
            cached_vectors={},
            ranking_metadata={},
            discovery_slate_metadata={},
            request_context={},
        )["base_score_provenance"]
        assert mismatch_all["derivation_status"] == "incomplete"
        assert [c["status"] for c in mismatch_all["candidates"]] == [
            "embedding_model_mismatch",
            "embedding_model_mismatch",
        ]

    # Rescore only second_cid under model_b while preserving first_cid's old batch link -> "partial".
    assert asyncio.run(score_all(embedder=model_b)) == 4
    with transaction() as con:
        old_score = con.execute(
            "SELECT score FROM scoring_batch_candidates WHERE batch_id=? AND candidate_id=?",
            (legacy_batch_id, first_cid),
        ).fetchone()["score"]
        con.execute(
            "UPDATE candidates SET score=?, score_batch_id=? WHERE id=?",
            (old_score, legacy_batch_id, first_cid),
        )

    with connect() as con:
        mixed_pair = [
            dict(r)
            for r in con.execute(
                "SELECT * FROM candidates WHERE id IN (?,?) ORDER BY id",
                (first_cid, second_cid),
            ).fetchall()
        ]
        partial_prov = build_decision_evidence(
            con,
            base_pool=mixed_pair,
            personalized_pool=mixed_pair,
            final_pool=mixed_pair,
            interaction_events=[],
            cached_vectors={},
            ranking_metadata={},
            discovery_slate_metadata={},
            request_context={},
        )["base_score_provenance"]
        assert partial_prov["derivation_status"] == "partial"
        statuses_by_id = {
            int(c["candidate_id"]): c["status"] for c in partial_prov["candidates"]
        }
        assert statuses_by_id == {
            first_cid: "embedding_model_mismatch",
            second_cid: "replayable",
        }


def test_score_all_and_rebuild_rescore_curated_statuses_with_shortlist_left_join_fallbacks(
    database, monkeypatch
):
    model_v1 = _DeterministicModelEmbedder("fastembed", "model-v1", [0.95, 0.05, 0.05])
    model_v2 = _DeterministicModelEmbedder("ollama", "model-v2", [0.05, 0.95, 0.05])

    with transaction() as con:
        seeded_ids = [
            int(r["id"])
            for r in con.execute("SELECT id FROM candidates ORDER BY id").fetchall()
        ]
        rec_id, saved_id, imported_id, maybe_id = seeded_ids[:4]
        source_id = int(
            con.execute("SELECT id FROM sources WHERE is_default=1 LIMIT 1").fetchone()[0]
        )

        # Orphaned/unverified saved Shortlist item (source_id=NULL, candidate_quality deleted) -> LEFT JOIN fallback.
        orphan_saved_id = int(
            con.execute(
                "INSERT INTO candidates(title,author,description,genres,status,source_id,normalized_key) "
                "VALUES('Orphan Shortlist Book','O. Writer','Saved without source or quality','[\"Fantasy\"]','saved',NULL,'orphan shortlist')"
            ).lastrowid
        )
        con.execute("DELETE FROM candidate_quality WHERE candidate_id=?", (orphan_saved_id,))

        # Restorable rejected book (enabled source + accepted quality + active reject feedback).
        restorable_rejected_id = int(
            con.execute(
                "INSERT INTO candidates(title,author,description,genres,status,source_id,normalized_key) "
                "VALUES('User Dismissed Book','D. Writer','Dismissed by user','[\"Mystery\"]','rejected',?,'user dismissed')",
                (source_id,),
            ).lastrowid
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.9 "
            "WHERE candidate_id=?",
            (restorable_rejected_id,),
        )
        con.execute(
            "INSERT INTO feedback(candidate_id,action,previous_status) VALUES(?,?,?)",
            (restorable_rejected_id, "reject", "recommended"),
        )

        # Non-restorable system-rejected book (no reject feedback row) -> must NOT be rescored.
        system_rejected_id = int(
            con.execute(
                "INSERT INTO candidates(title,author,description,genres,status,score,source_id,normalized_key) "
                "VALUES('System Dedupe Rejected','S. Writer','System rejected','[]','rejected',12.3,?,'sys rejected')",
                (source_id,),
            ).lastrowid
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.9 "
            "WHERE candidate_id=?",
            (system_rejected_id,),
        )

        con.execute("UPDATE candidates SET status='recommended' WHERE id=?", (rec_id,))
        con.execute("UPDATE candidates SET status='saved' WHERE id=?", (saved_id,))
        con.execute("UPDATE candidates SET status='imported' WHERE id=?", (imported_id,))
        con.execute("UPDATE candidates SET status='maybe_later' WHERE id=?", (maybe_id,))
        con.execute(
            "INSERT INTO feedback(candidate_id,action,previous_status) VALUES(?,?,?)",
            (maybe_id, "maybe_later", "recommended"),
        )

    assert asyncio.run(score_all(embedder=model_v1)) == 6
    v1_rows = {
        int(r["id"]): dict(r)
        for r in rows("SELECT id, status, score, score_batch_id FROM candidates")
    }
    v1_batches = {
        v1_rows[cid]["score_batch_id"]
        for cid in (
            rec_id,
            saved_id,
            imported_id,
            maybe_id,
            orphan_saved_id,
            restorable_rejected_id,
        )
    }
    assert len(v1_batches) == 1 and None not in v1_batches
    assert v1_rows[system_rejected_id]["score_batch_id"] is None
    assert v1_rows[system_rejected_id]["score"] == 12.3

    # Switch active target to model_v2 and run rebuild_all_embeddings.
    with transaction() as con:
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES('embedding_backend','ollama',0) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value"
        )
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES('embedding_model','model-v2',0) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value"
        )
    monkeypatch.setattr(
        "afterword_engine.scoring.get_embedder",
        lambda *_args, **_kwargs: model_v2,
    )
    rebuild_result = asyncio.run(rebuild_all_embeddings("ollama", "model-v2", "http://ollama:11434"))
    assert rebuild_result["scored"] == 6
    assert rebuild_result["backend"] == "ollama"
    assert rebuild_result["model"] == "model-v2"

    v2_rows = {
        int(r["id"]): dict(r)
        for r in rows("SELECT id, status, score, score_batch_id FROM candidates")
    }
    assert v2_rows[rec_id]["status"] == "recommended"
    assert v2_rows[saved_id]["status"] == "saved"
    assert v2_rows[imported_id]["status"] == "imported"
    assert v2_rows[orphan_saved_id]["status"] == "saved"
    assert v2_rows[maybe_id]["status"] == "maybe_later"
    assert v2_rows[restorable_rejected_id]["status"] == "rejected"
    assert v2_rows[system_rejected_id]["status"] == "rejected"
    assert v2_rows[system_rejected_id]["score_batch_id"] is None

    v2_batches = {
        v2_rows[cid]["score_batch_id"]
        for cid in (
            rec_id,
            saved_id,
            imported_id,
            maybe_id,
            orphan_saved_id,
            restorable_rejected_id,
        )
    }
    assert len(v2_batches) == 1
    v2_batch_id = next(iter(v2_batches))
    assert v2_batch_id not in v1_batches

    overview = overview_payload(include_api_tokens=False)
    shortlist_served = [
        item
        for item in overview["recommendations"]
        if item["status"] in {"saved", "imported"}
    ]
    assert {int(item["id"]) for item in shortlist_served} == {
        saved_id,
        imported_id,
        orphan_saved_id,
    }
    for item in shortlist_served:
        assert item["score"] == v2_rows[int(item["id"])]["score"]


def test_restore_and_undo_endpoints_queue_score_only_when_score_batch_is_missing_or_stale(
    database,
):
    model_a = _DeterministicModelEmbedder("fastembed", "model-a", [0.8, 0.3, 0.1])
    with transaction() as con:
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES('embedding_backend','fastembed',0) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value"
        )
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES('embedding_model','model-a',0) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value"
        )
    assert asyncio.run(score_all(embedder=model_a)) == 4

    cids = [int(r["id"]) for r in rows("SELECT id FROM candidates ORDER BY id")]
    c1, c2, c3, c4 = cids[:4]
    client = TestClient(app, headers=authenticated_headers())

    # 1) Current-model batch link intact -> restore, undo, bulk-restore, and bulk-undo do NOT queue score.
    d1 = client.post(f"/api/recommendations/{c1}/feedback", json={"action": "reject"}).json()[
        "decision_id"
    ]
    assert client.post(f"/api/recommendations/{c1}/undo", json={"decision_id": d1}).status_code == 200
    assert row("SELECT COUNT(*) AS count FROM jobs WHERE kind='score'")["count"] == 0

    client.post(f"/api/recommendations/{c1}/feedback", json={"action": "save"})
    assert client.post(f"/api/recommendations/{c1}/feedback", json={"action": "restore"}).status_code == 200
    assert row("SELECT COUNT(*) AS count FROM jobs WHERE kind='score'")["count"] == 0

    bulk_saved = client.post(
        "/api/recommendations/bulk-feedback",
        json={"ids": [c2, c3], "action": "save"},
    ).json()
    assert (
        client.post(
            "/api/recommendations/bulk-undo",
            json={"decisions": bulk_saved["decisions"]},
        ).status_code
        == 200
    )
    assert row("SELECT COUNT(*) AS count FROM jobs WHERE kind='score'")["count"] == 0

    client.post("/api/recommendations/bulk-feedback", json={"ids": [c2, c3], "action": "reject"})
    assert (
        client.post(
            "/api/recommendations/bulk-feedback",
            json={"ids": [c2, c3], "action": "restore"},
        ).status_code
        == 200
    )
    assert row("SELECT COUNT(*) AS count FROM jobs WHERE kind='score'")["count"] == 0

    # 2) Switch active model so existing score_batch_id is cross-model stale, and clear c4's batch link:
    #    each of feedback(restore), undo_feedback, bulk_feedback(restore), and bulk_undo_feedback queues score!
    with transaction() as con:
        con.execute("UPDATE settings SET value='ollama' WHERE key='embedding_backend'")
        con.execute("UPDATE settings SET value='model-b' WHERE key='embedding_model'")
        con.execute("UPDATE candidates SET score_batch_id=NULL WHERE id=?", (c4,))

    # 2a) single feedback(restore) on stale cross-model batch
    client.post(f"/api/recommendations/{c1}/feedback", json={"action": "save"})
    assert client.post(f"/api/recommendations/{c1}/feedback", json={"action": "restore"}).status_code == 200
    assert row("SELECT COUNT(*) AS count FROM jobs WHERE kind='score' AND status='queued'")["count"] == 1
    with transaction() as con:
        con.execute("DELETE FROM jobs")

    # 2b) single undo_feedback on missing batch link
    d4 = client.post(f"/api/recommendations/{c4}/feedback", json={"action": "reject"}).json()[
        "decision_id"
    ]
    assert client.post(f"/api/recommendations/{c4}/undo", json={"decision_id": d4}).status_code == 200
    assert row("SELECT COUNT(*) AS count FROM jobs WHERE kind='score' AND status='queued'")["count"] == 1
    with transaction() as con:
        con.execute("DELETE FROM jobs")

    # 2c) bulk_feedback(restore) on stale cross-model batches
    client.post("/api/recommendations/bulk-feedback", json={"ids": [c2, c3], "action": "save"})
    assert (
        client.post(
            "/api/recommendations/bulk-feedback",
            json={"ids": [c2, c3], "action": "restore"},
        ).status_code
        == 200
    )
    assert row("SELECT COUNT(*) AS count FROM jobs WHERE kind='score' AND status='queued'")["count"] == 1
    with transaction() as con:
        con.execute("DELETE FROM jobs")

    # 2d) bulk_undo_feedback on stale cross-model batches
    bulk_rej = client.post(
        "/api/recommendations/bulk-feedback",
        json={"ids": [c2, c3], "action": "reject"},
    ).json()
    undone_resp = client.post(
        "/api/recommendations/bulk-undo",
        json={"decisions": bulk_rej["decisions"]},
    )
    assert undone_resp.status_code == 200
    assert undone_resp.json() == {
        "undone": 2,
        "items": [{"id": c2, "status": "recommended"}, {"id": c3, "status": "recommended"}],
    }
    assert row("SELECT COUNT(*) AS count FROM jobs WHERE kind='score' AND status='queued'")["count"] == 1


def test_update_settings_offloads_sqlite_and_followup_enqueue_off_event_loop_thread(
    database, monkeypatch
):
    import threading
    import httpx
    from afterword_engine.database import database_lock

    recorded_threads: list[tuple[str, int, bool]] = []
    orig_private_settings = main_module.private_settings
    orig_enqueue_followup = main_module.enqueue_followup_job

    def tracked_private_settings(connection=None):
        tid = threading.get_ident()
        lock = database_lock()
        recorded_threads.append(
            ("private_settings", tid, connection is not None and lock.is_locked() or True)
        )
        return orig_private_settings(connection)

    enqueue_connections: list[object] = []

    def tracked_enqueue_followup(kind: str, connection=None):
        tid = threading.get_ident()
        enqueue_connections.append(connection)
        recorded_threads.append(("enqueue_followup_job", tid, connection is not None))
        return orig_enqueue_followup(kind, connection=connection)

    monkeypatch.setattr(main_module, "private_settings", tracked_private_settings)
    monkeypatch.setattr(main_module, "enqueue_followup_job", tracked_enqueue_followup)
    monkeypatch.setattr(
        main_module,
        "get_embedder",
        lambda backend, model, url, api_key: _DeterministicModelEmbedder(
            *resolve_embedding_target(backend, model), [0.5, 0.5, 0.1]
        ),
    )

    async def run():
        loop_tid = threading.get_ident()
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://testserver",
            headers=authenticated_headers(),
        ) as client:
            res = await client.put(
                "/api/settings",
                json={
                    "embedding_backend": "fastembed",
                    "embedding_model": "BAAI/bge-small-en-v1.5",
                },
            )
            assert res.status_code == 200
            assert res.json()["rebuild_job_id"]
        return loop_tid

    loop_tid = asyncio.run(run())
    assert [name for name, _, _ in recorded_threads] == [
        "private_settings",
        "private_settings",
        "enqueue_followup_job",
    ]
    assert len(enqueue_connections) == 1 and enqueue_connections[0] is not None
    for name, tid, _ in recorded_threads:
        assert tid != loop_tid, f"{name} ran on the asyncio event loop thread"


def test_put_settings_enqueues_rebuild_atomically_and_rolls_back_on_queue_failure(
    database, monkeypatch
):
    monkeypatch.setattr(
        main_module,
        "get_embedder",
        lambda backend, model, url, api_key: _DeterministicModelEmbedder(
            *resolve_embedding_target(backend, model), [0.5, 0.5, 0.1]
        ),
    )

    headers = authenticated_headers()

    # 1) Simulate a SQLite failure when inserting the rebuild job inside the settings transaction.
    with transaction() as con:
        con.execute(
            "CREATE TRIGGER fail_rebuild_enqueue BEFORE INSERT ON jobs "
            "WHEN NEW.kind = 'rebuild_embeddings' "
            "BEGIN SELECT RAISE(ABORT, 'simulated rebuild queue failure'); END;"
        )

    with TestClient(app, headers=headers, raise_server_exceptions=False) as client:
        failed = client.put(
            "/api/settings",
            json={
                "embedding_backend": "ollama",
                "embedding_model": "qwen3-embedding:0.6b",
                "embedding_url": "http://ollama-1:11434",
            },
        )
        assert failed.status_code == 500

    # Settings and generation must have rolled back completely; no target is live without a rebuild.
    after_trigger_abort = main_module.private_settings()
    assert after_trigger_abort.get("embedding_backend", "local") == "local"
    assert after_trigger_abort.get("embedding_model", "hashing-768") == "hashing-768"
    assert after_trigger_abort.get("embedding_target_generation") is None
    assert row("SELECT COUNT(*) AS count FROM jobs WHERE kind='rebuild_embeddings'")["count"] == 0

    with transaction() as con:
        con.execute("DROP TRIGGER fail_rebuild_enqueue")

    # 2) Also verify Python-level failure in enqueue_followup_job rolls back the settings transaction.
    orig_enqueue = main_module.enqueue_followup_job

    def raising_enqueue(kind: str, connection=None):
        assert connection is not None
        raise sqlite3.OperationalError("simulated python enqueue error")

    monkeypatch.setattr(main_module, "enqueue_followup_job", raising_enqueue)
    with TestClient(app, headers=headers, raise_server_exceptions=False) as client:
        failed_py = client.put(
            "/api/settings",
            json={
                "embedding_backend": "fastembed",
                "embedding_model": "BAAI/bge-small-en-v1.5",
                "embedding_url": "",
            },
        )
        assert failed_py.status_code == 500

    after_py_abort = main_module.private_settings()
    assert after_py_abort.get("embedding_backend", "local") == "local"
    assert after_py_abort.get("embedding_target_generation") is None
    assert row("SELECT COUNT(*) AS count FROM jobs WHERE kind='rebuild_embeddings'")["count"] == 0

    # 3) Restore real enqueue_followup_job and verify settings + generation + job commit atomically.
    monkeypatch.setattr(main_module, "enqueue_followup_job", orig_enqueue)
    with TestClient(app, headers=headers) as client:
        ok = client.put(
            "/api/settings",
            json={
                "embedding_backend": "ollama",
                "embedding_model": "qwen3-embedding:0.6b",
                "embedding_url": "http://ollama-1:11434",
            },
        )
        assert ok.status_code == 200
        job_id = ok.json()["rebuild_job_id"]
        assert job_id

    committed = main_module.private_settings()
    assert committed["embedding_backend"] == "ollama"
    assert committed["embedding_model"] == "qwen3-embedding:0.6b"
    assert committed["embedding_url"] == "http://ollama-1:11434"
    assert committed["embedding_target_generation"] == "1"
    queued = rows("SELECT id, status FROM jobs WHERE kind='rebuild_embeddings'")
    assert queued == [{"id": job_id, "status": "queued"}]


def test_two_consecutive_settings_changes_during_inflight_rebuild_dedupe_followup_and_fence_stale_writes_and_prune(
    database, monkeypatch
):
    import httpx
    from afterword_engine import profiles
    from afterword_engine.jobs import worker_loop

    profiles.initialize_auth()
    assert asyncio.run(score_all("local", "hashing-768")) == 4
    with transaction() as con:
        con.execute(
            "INSERT INTO embeddings(entity_type,entity_id,backend,model,vector,dimensions,content_hash) "
            "VALUES('read',9999,'legacy','old-model',?,?,?)",
            (b"\x00\x00\x80\x3f", 1, "legacy-sentinel"),
        )
    initial_batches = {
        r["score_batch_id"] for r in rows("SELECT score_batch_id FROM candidates")
    }
    assert len(initial_batches) == 1 and None not in initial_batches

    m1_started = asyncio.Event()
    release_m1 = asyncio.Event()
    m3_started = asyncio.Event()
    release_m3 = asyncio.Event()

    class _GatedEmbedder(_DeterministicModelEmbedder):
        def __init__(
            self,
            backend: str,
            model: str,
            bias: list[float],
            *,
            started_event: asyncio.Event | None = None,
            release_event: asyncio.Event | None = None,
        ):
            super().__init__(backend, model, bias)
            self._started = started_event
            self._release = release_event

        async def embed(self, texts: list[str]) -> list[list[float]]:
            # Health check passes single-item probe; rebuild embeds reads/candidates.
            if self._started is not None and texts != ["Bookward embedding health check"]:
                self._started.set()
                assert self._release is not None
                await self._release.wait()
            return await super().embed(texts)

    def fake_get_embedder(backend=None, model=None, url=None, api_key=None):
        resolved_backend, resolved_model = resolve_embedding_target(backend, model)
        if resolved_backend == "ollama":
            return _GatedEmbedder(
                "ollama",
                resolved_model,
                [0.95, 0.05, 0.05],
                started_event=m1_started,
                release_event=release_m1,
            )
        if resolved_backend == "fastembed":
            return _DeterministicModelEmbedder("fastembed", resolved_model, [0.5, 0.5, 0.1])
        if resolved_backend == "openai-compatible":
            return _GatedEmbedder(
                "openai-compatible",
                resolved_model,
                [0.05, 0.95, 0.05],
                started_event=m3_started,
                release_event=release_m3,
            )
        return _DeterministicModelEmbedder(resolved_backend, resolved_model, [0.3, 0.3, 0.3])

    monkeypatch.setattr(main_module, "get_embedder", fake_get_embedder)
    monkeypatch.setattr("afterword_engine.scoring.get_embedder", fake_get_embedder)

    headers = authenticated_headers()

    async def scenario():
        stop = asyncio.Event()
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver", headers=headers
        ) as client:
            # Change #1 -> queues job_1 for ollama.
            r1 = await client.put(
                "/api/settings",
                json={
                    "embedding_backend": "ollama",
                    "embedding_model": "qwen3-embedding:0.6b",
                    "embedding_url": "http://ollama-1:11434",
                },
            )
            assert r1.status_code == 200
            job_1 = r1.json()["rebuild_job_id"]
            assert job_1

            worker = asyncio.create_task(worker_loop(main_module.handle_job, stop))
            try:
                await asyncio.wait_for(m1_started.wait(), timeout=3)
                assert row("SELECT status FROM jobs WHERE id=?", (job_1,))["status"] == "running"

                # Consecutive Change #2 while job_1 is running -> queues follow-up job_2.
                r2 = await client.put(
                    "/api/settings",
                    json={
                        "embedding_backend": "fastembed",
                        "embedding_model": "BAAI/bge-small-en-v1.5",
                        "embedding_url": "",
                    },
                )
                assert r2.status_code == 200
                job_2 = r2.json()["rebuild_job_id"]
                assert job_2 and job_2 != job_1
                assert row("SELECT status FROM jobs WHERE id=?", (job_2,))["status"] == "queued"

                # Consecutive Change #3 while job_1 is STILL running -> deduplicates onto job_2!
                r3 = await client.put(
                    "/api/settings",
                    json={
                        "embedding_backend": "openai-compatible",
                        "embedding_model": "text-embedding-3-small",
                        "embedding_url": "https://api.example.com/v1",
                        "embedding_api_key": "k-live",
                    },
                )
                assert r3.status_code == 200
                assert r3.json()["rebuild_job_id"] == job_2
                assert (
                    row(
                        "SELECT COUNT(*) AS count FROM jobs "
                        "WHERE kind='rebuild_embeddings' AND status='queued'"
                    )["count"]
                    == 1
                )
                assert main_module.private_settings()["embedding_target_generation"] == "3"

                # Release M1 and hold M3 once job_2 starts so we can inspect DB state right after job_1 exits.
                release_m1.set()
                await asyncio.wait_for(m3_started.wait(), timeout=3)

                j1_row = row("SELECT status, result, error FROM jobs WHERE id=?", (job_1,))
                assert j1_row["status"] == "complete"
                assert j1_row["error"] is None
                j1_result = json.loads(j1_row["result"])
                assert j1_result == {
                    "embeddings": 0,
                    "scored": 0,
                    "skipped": "superseded_embedding_target",
                }

                # Superseded job_1 must NOT have written ollama vectors, published ollama scores, or pruned local/legacy caches.
                assert (
                    row("SELECT COUNT(*) AS count FROM embeddings WHERE backend='ollama'")[
                        "count"
                    ]
                    == 0
                )
                assert (
                    row("SELECT COUNT(*) AS count FROM embeddings WHERE backend='local'")[
                        "count"
                    ]
                    == 8
                )
                assert (
                    row("SELECT COUNT(*) AS count FROM embeddings WHERE backend='legacy'")[
                        "count"
                    ]
                    == 1
                )
                assert (
                    row(
                        "SELECT COUNT(*) AS count FROM scoring_batches WHERE embedding_backend='ollama'"
                    )["count"]
                    == 0
                )
                assert {
                    r["score_batch_id"] for r in rows("SELECT score_batch_id FROM candidates")
                } == initial_batches

                # Release M3 so the deduplicated follow-up job_2 completes for the latest target.
                release_m3.set()
                for _ in range(60):
                    j2_row = row("SELECT status, result, error FROM jobs WHERE id=?", (job_2,))
                    if j2_row["status"] in {"complete", "failed"}:
                        break
                    await asyncio.sleep(0.05)
                assert j2_row["status"] == "complete", j2_row
                assert json.loads(j2_row["result"]) == {"embeddings": 8, "scored": 4}
            finally:
                stop.set()
                release_m1.set()
                release_m3.set()
                await asyncio.wait_for(worker, timeout=3)

    asyncio.run(scenario())

    # After job_2 completes, only openai-compatible/text-embedding-3-small vectors remain and all candidates use its batch.
    stored_models = {
        (r["backend"], r["model"])
        for r in rows("SELECT DISTINCT backend, model FROM embeddings")
    }
    assert stored_models == {("openai-compatible", "text-embedding-3-small")}
    assert row("SELECT COUNT(*) AS count FROM embeddings")["count"] == 8
    final_batches = {
        r["score_batch_id"] for r in rows("SELECT score_batch_id FROM candidates")
    }
    assert len(final_batches) == 1
    final_batch_id = next(iter(final_batches))
    assert final_batch_id not in initial_batches
    assert row(
        "SELECT embedding_backend, embedding_model FROM scoring_batches WHERE id=?",
        (final_batch_id,),
    ) == {
        "embedding_backend": "openai-compatible",
        "embedding_model": "text-embedding-3-small",
    }


def test_same_backend_model_endpoint_changes_and_aba_reverts_fence_rebuild_score_and_prune(
    database, monkeypatch
):
    import httpx
    from afterword_engine import profiles
    from afterword_engine.embeddings import EmbeddingTargetSupersededError
    from afterword_engine.jobs import worker_loop
    from afterword_engine.maintenance import prune_stale_and_dismissed_embeddings

    profiles.initialize_auth()
    assert asyncio.run(score_all("local", "hashing-768")) == 4

    url_a_inflight = asyncio.Event()
    release_url_a_first = asyncio.Event()

    class _EndpointAwareOllamaEmbedder(_DeterministicModelEmbedder):
        def __init__(self, url: str, model: str, *, gate_first: bool = False):
            bias = (
                [0.98, 0.02, 0.01]
                if "ollama-a" in url
                else [0.02, 0.98, 0.01]
            )
            super().__init__("ollama", model, bias)
            self.url = url.rstrip("/")
            self._gate_first = gate_first

        async def embed(self, texts: list[str]) -> list[list[float]]:
            if self._gate_first and texts != ["Bookward embedding health check"]:
                url_a_inflight.set()
                await release_url_a_first.wait()
            return await super().embed(texts)

    call_counter = {"ollama_a_rebuilds": 0}

    def fake_get_embedder(backend=None, model=None, url=None, api_key=None):
        resolved_backend, resolved_model = resolve_embedding_target(backend, model)
        resolved_url = str(url or settings.embedding_url).strip().rstrip("/")
        if resolved_backend == "ollama":
            gate = False
            if "ollama-a" in resolved_url and call_counter["ollama_a_rebuilds"] == 1:
                # call 0 is health check for save #1; call 1 is job_1's rebuild_all_embeddings!
                gate = True
            if "ollama-a" in resolved_url:
                call_counter["ollama_a_rebuilds"] += 1
            return _EndpointAwareOllamaEmbedder(resolved_url, resolved_model, gate_first=gate)
        return _DeterministicModelEmbedder(resolved_backend, resolved_model, [0.4, 0.4, 0.2])

    monkeypatch.setattr(main_module, "get_embedder", fake_get_embedder)
    monkeypatch.setattr("afterword_engine.scoring.get_embedder", fake_get_embedder)

    headers = authenticated_headers()

    # Part 1: Same (backend, model) = ('ollama', 'qwen3-embedding:0.6b') with ABA URL changes:
    # ollama-a -> ollama-b -> ollama-a while job_1 (ollama-a, gen=1) is in flight!
    async def run_aba_endpoint_scenario():
        stop = asyncio.Event()
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver", headers=headers
        ) as client:
            s1 = await client.put(
                "/api/settings",
                json={
                    "embedding_backend": "ollama",
                    "embedding_model": "qwen3-embedding:0.6b",
                    "embedding_url": "http://ollama-a:11434",
                },
            )
            assert s1.status_code == 200
            job_1 = s1.json()["rebuild_job_id"]

            worker = asyncio.create_task(worker_loop(main_module.handle_job, stop))
            try:
                await asyncio.wait_for(url_a_inflight.wait(), timeout=3)

                # Same backend & model, different endpoint URL (ollama-b) -> queues job_2, gen=2.
                s2 = await client.put(
                    "/api/settings",
                    json={
                        "embedding_backend": "ollama",
                        "embedding_model": "qwen3-embedding:0.6b",
                        "embedding_url": "http://ollama-b:11434",
                    },
                )
                assert s2.status_code == 200
                job_2 = s2.json()["rebuild_job_id"]
                assert job_2 and job_2 != job_1

                # Consecutive revert BACK to ollama-a while job_1 is still in flight -> deduplicates job_2, gen=3!
                s3 = await client.put(
                    "/api/settings",
                    json={
                        "embedding_backend": "ollama",
                        "embedding_model": "qwen3-embedding:0.6b",
                        "embedding_url": "http://ollama-a:11434",
                    },
                )
                assert s3.status_code == 200
                assert s3.json()["rebuild_job_id"] == job_2
                assert main_module.private_settings()["embedding_target_generation"] == "3"

                release_url_a_first.set()
                for _ in range(60):
                    j1_done = row("SELECT status, result FROM jobs WHERE id=?", (job_1,))
                    j2_done = row("SELECT status, result FROM jobs WHERE id=?", (job_2,))
                    if j1_done["status"] == "complete" and j2_done["status"] == "complete":
                        break
                    await asyncio.sleep(0.05)

                # Even though active URL returned to ollama-a, job_1 (gen=1) was superseded by gen=3!
                assert json.loads(j1_done["result"]) == {
                    "embeddings": 0,
                    "scored": 0,
                    "skipped": "superseded_embedding_target",
                }
                assert json.loads(j2_done["result"]) == {"embeddings": 8, "scored": 4}
            finally:
                stop.set()
                release_url_a_first.set()
                await asyncio.wait_for(worker, timeout=3)

    asyncio.run(run_aba_endpoint_scenario())

    # Part 2: Direct score_all, _prune_stale_embeddings, & maintenance prune fence against
    # endpoint/generation changes inside their write transactions.
    existing_read_id = row("SELECT id FROM reads ORDER BY id LIMIT 1")["id"]
    stale_fence = main_module.embedding_target_fence_from_settings(
        main_module.private_settings()
    )
    batches_before = row("SELECT COUNT(*) AS count FROM scoring_batches")["count"]
    with transaction() as con:
        con.execute(
            "INSERT INTO embeddings(entity_type,entity_id,backend,model,vector,dimensions,content_hash) "
            "VALUES('read',?,'local','hashing-768',?,?,?)",
            (existing_read_id, b"\x00\x00\x80\x3f", 1, "keep-until-new-rebuild"),
        )
        # Same backend & model ('ollama', 'qwen3-embedding:0.6b'), but endpoint changed to ollama-b!
        con.execute(
            "UPDATE settings SET value='http://ollama-b:11434' WHERE key='embedding_url'"
        )

    with pytest.raises(EmbeddingTargetSupersededError):
        asyncio.run(
            score_all("ollama", "qwen3-embedding:0.6b", expected_fence=stale_fence)
        )
    assert row("SELECT COUNT(*) AS count FROM scoring_batches")["count"] == batches_before

    with pytest.raises(EmbeddingTargetSupersededError):
        main_module._prune_stale_embeddings(
            "ollama", "qwen3-embedding:0.6b", expected_fence=stale_fence
        )
    assert (
        row(
            "SELECT COUNT(*) AS count FROM embeddings WHERE backend='local' AND entity_id=?",
            (existing_read_id,),
        )["count"]
        == 1
    )

    # Also verify score_all fences inside its write transaction when settings change mid-scoring
    # (after score_all starts and embeds/loads vectors, before score_batch publication).
    mid_score_fence = main_module.embedding_target_fence_from_settings(
        main_module.private_settings()
    )
    orig_embedder = fake_get_embedder(
        "ollama", "qwen3-embedding:0.6b", "http://ollama-b:11434", ""
    )

    class _MutateSettingsDuringScoreEmbedder(_DeterministicModelEmbedder):
        def __init__(self):
            super().__init__("ollama", "qwen3-embedding:0.6b", [0.02, 0.98, 0.01])

        async def embed(self, texts: list[str]) -> list[list[float]]:
            vecs = await orig_embedder.embed(texts)
            with transaction() as con:
                con.execute(
                    "UPDATE settings SET value='http://ollama-mid-score:11434' "
                    "WHERE key='embedding_url'"
                )
            return vecs

    with transaction() as con:
        # Clear cached candidate vectors so score_all invokes embed() before its write transaction.
        con.execute(
            "DELETE FROM embeddings WHERE entity_type='candidate' AND backend='ollama'"
        )
    with pytest.raises(EmbeddingTargetSupersededError):
        asyncio.run(
            score_all(
                "ollama",
                "qwen3-embedding:0.6b",
                embedder=_MutateSettingsDuringScoreEmbedder(),
                expected_fence=mid_score_fence,
            )
        )
    assert row("SELECT COUNT(*) AS count FROM scoring_batches")["count"] == batches_before

    # Restore candidate vectors for active target so maintenance would normally prune stale models,
    # then verify maintenance prune_stale_and_dismissed_embeddings aborts stale-model delete if
    # target changes before the write step.
    active_fence = main_module.embedding_target_fence_from_settings(
        main_module.private_settings()
    )
    assert (
        asyncio.run(
            main_module.rebuild_all_embeddings(
                "ollama",
                "qwen3-embedding:0.6b",
                url="http://ollama-mid-score:11434",
                expected_fence=active_fence,
            )
        )["embeddings"]
        == 8
    )

    import afterword_engine.maintenance as maintenance_module

    orig_read_with_con = maintenance_module._read_with_connection

    def mutating_read_with_con(connection, fn):
        result = orig_read_with_con(connection, fn)
        if fn is maintenance_module.read_embedding_target_fence:
            with transaction() as writer:
                writer.execute(
                    "UPDATE settings SET value='http://ollama-c:11434' WHERE key='embedding_url'"
                )
        return result

    monkeypatch.setattr(maintenance_module, "_read_with_connection", mutating_read_with_con)
    maint = prune_stale_and_dismissed_embeddings()
    assert maint["removed_orphan_or_virtual"] == 0
    assert maint["removed_stale_model"] == 0
    assert (
        row(
            "SELECT COUNT(*) AS count FROM embeddings WHERE backend='local' AND entity_id=?",
            (existing_read_id,),
        )["count"]
        == 1
    )


def test_score_all_respects_decoupled_openlibrary_work_ids_and_unverified_isbns_on_saved_shelves(
    database,
):
    model = _DeterministicModelEmbedder("ollama", "qwen3-embedding:0.6b", [0.4, 0.7, 0.2])

    with transaction() as con:
        con.execute("DELETE FROM candidates")
        con.execute(
            "INSERT INTO reads(title, author, rating, read_at, isbn, source, openlibrary_work_id) "
            "VALUES('Already Read By ISBN', 'Author One', 5, '2026-01-01', '9780307474278', 'goodreads', ''), "
            "      ('Already Read By Work', 'Author Two', 4, '2026-01-02', '', 'goodreads', '/works/OL999999W')"
        )
        # Saved candidate with unverified catalog ISBN colliding with a read ISBN under v6:
        # must NOT be skipped as a read overlap, and must receive a fresh batch score.
        c_unverified_isbn = con.execute(
            "INSERT INTO candidates(title, author, description, genres, status, score, normalized_key) "
            "VALUES('Distinct Saved Book', 'Author Three', 'Thoughtful literary fiction', '[]', 'saved', 12.0, 'distinct saved book')"
        ).lastrowid
        con.execute(
            "UPDATE candidate_quality "
            "SET quality_status='accepted', quality_score=0.9, isbn13='9780307474278', "
            "    isbn_verified=0, audit_version='candidate-quality-v6' "
            "WHERE candidate_id=?",
            (c_unverified_isbn,),
        )
        # Saved candidate whose decoupled openlibrary_work_id matches a read work ID:
        # MUST be recognized as already read and excluded from rescoring.
        c_work_overlap = con.execute(
            "INSERT INTO candidates(title, author, description, genres, status, score, normalized_key) "
            "VALUES('Translated Edition Title', 'Author Two', 'Another edition', '[]', 'saved', 15.0, 'translated edition title')"
        ).lastrowid
        con.execute(
            "UPDATE candidate_quality "
            "SET quality_status='accepted', quality_score=0.9, provider='google_books', "
            "    work_id='gb-opaque-123', openlibrary_work_id='/works/OL999999W', "
            "    audit_version='candidate-quality-v6' "
            "WHERE candidate_id=?",
            (c_work_overlap,),
        )

    assert asyncio.run(score_all(embedder=model)) == 1
    kept = row("SELECT status, score, score_batch_id FROM candidates WHERE id=?", (c_unverified_isbn,))
    skipped = row("SELECT status, score, score_batch_id FROM candidates WHERE id=?", (c_work_overlap,))
    assert kept["status"] == "saved"
    assert kept["score_batch_id"] is not None
    assert kept["score"] != 12.0
    assert skipped == {"status": "saved", "score": 15.0, "score_batch_id": None}