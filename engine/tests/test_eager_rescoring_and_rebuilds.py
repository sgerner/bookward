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
from afterword_engine.database import (
    MIGRATIONS,
    SCORING_BATCH_LINEAGE_MIGRATION_VERSION,
    JobClaimError,
    RestoreEpochError,
    connect,
    initialize,
    row,
    rows,
    transaction,
)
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

    # 0) Saving the already-active default (local, hashing-768) with a blank URL or API key
    #    does NOT queue a spurious rebuild even though settings.embedding_url defaults to ollama.
    local_noop = client.put(
        "/api/settings",
        json={
            "embedding_backend": "local",
            "embedding_model": "hashing-768",
            "embedding_url": "",
            "embedding_api_key": "local-unused-key",
        },
    )
    assert local_noop.status_code == 200
    assert local_noop.json()["rebuild_job_id"] is None
    assert row("SELECT COUNT(*) AS count FROM jobs")["count"] == 0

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


def test_scoring_batch_lineage_migration_and_columns_preserve_immutability_and_legacy_policy_fallback(
    tmp_path: Path, monkeypatch
):
    from afterword_engine import backups as backups_module
    from afterword_engine import database as database_module
    from afterword_engine import scoring_evidence as scoring_evidence_module
    from afterword_engine.database import _execute_migration_script

    assert SCORING_BATCH_LINEAGE_MIGRATION_VERSION == 41
    migration_versions = [version for version, _ in MIGRATIONS]
    assert migration_versions == list(range(1, len(MIGRATIONS) + 1))
    assert SCORING_BATCH_LINEAGE_MIGRATION_VERSION in migration_versions

    upgrade_db = tmp_path / "migration-40-to-41.db"
    monkeypatch.setattr(settings, "db", str(upgrade_db))

    # Build a real database through the preceding migration (simulating pre-41 main state).
    raw_con = sqlite3.connect(upgrade_db)
    try:
        raw_con.execute(
            "CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
        )
        for version, sql in MIGRATIONS:
            if version >= SCORING_BATCH_LINEAGE_MIGRATION_VERSION:
                continue
            _execute_migration_script(raw_con, sql)
            raw_con.execute("INSERT INTO schema_migrations(version) VALUES(?)", (version,))
        # Pre-add one of the two lineage columns to also verify partial-column idempotency.
        raw_con.execute(
            "ALTER TABLE scoring_batches ADD COLUMN embedding_backend TEXT NOT NULL DEFAULT ''"
        )
        raw_con.commit()
    finally:
        raw_con.close()

    # Re-run initialize() twice to apply Migration 41 and verify idempotency + immutability.
    initialize(seed_demo=False)
    initialize(seed_demo=False)

    assert row(
        "SELECT version FROM schema_migrations WHERE version=?",
        (SCORING_BATCH_LINEAGE_MIGRATION_VERSION,),
    ) == {"version": SCORING_BATCH_LINEAGE_MIGRATION_VERSION}

    # Verify _validate_migrations enforces sequential migration versions and backup validation rejects future versions.
    database_module._validate_migrations()

    bogus_backup = tmp_path / "unknown-migration-backup.db"
    src_con = sqlite3.connect(upgrade_db)
    dst_con = sqlite3.connect(bogus_backup)
    try:
        src_con.backup(dst_con)
        dst_con.execute(
            "INSERT INTO schema_migrations(version) VALUES(?)",
            (len(MIGRATIONS) + 1,),
        )
        dst_con.commit()
    finally:
        src_con.close()
        dst_con.close()
    with pytest.raises(backups_module.BackupError, match="newer Bookward version"):
        backups_module._validate_snapshot(bogus_backup)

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

    # Switch active settings to ollama/qwen3 without rescoring yet -> historical batches remain replayable
    # while explicitly flagging embedding_freshness='embedding_model_mismatch'.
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
        assert mismatch_all["derivation_status"] == "complete"
        assert mismatch_all["stale_embedding_model_candidate_count"] == 2
        assert [c["status"] for c in mismatch_all["candidates"]] == [
            "replayable",
            "replayable",
        ]
        assert [c.get("embedding_freshness") for c in mismatch_all["candidates"]] == [
            "embedding_model_mismatch",
            "embedding_model_mismatch",
        ]
        assert [
            (c.get("batch_embedding_backend"), c.get("batch_embedding_model"))
            for c in mismatch_all["candidates"]
        ] == [
            ("fastembed", "BAAI/bge-small-en-v1.5"),
            ("fastembed", "BAAI/bge-small-en-v1.5"),
        ]

    # Rescore all under model_b, then restore first_cid's old batch link -> 1 mismatched, 1 current.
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
        assert partial_prov["derivation_status"] == "complete"
        assert partial_prov["stale_embedding_model_candidate_count"] == 1
        freshness_by_id = {
            int(c["candidate_id"]): c.get("embedding_freshness")
            for c in partial_prov["candidates"]
        }
        assert freshness_by_id == {
            first_cid: "embedding_model_mismatch",
            second_cid: None,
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
    orig_private_settings = main_module._load_private_settings
    orig_enqueue_followup = main_module.enqueue_followup_job

    def tracked_private_settings(connection=None):
        tid = threading.get_ident()
        lock = database_lock()
        recorded_threads.append(
            ("_load_private_settings", tid, connection is not None and lock.is_locked() or True)
        )
        return orig_private_settings(connection)

    enqueue_connections: list[object] = []

    def tracked_enqueue_followup(kind: str, connection=None):
        tid = threading.get_ident()
        enqueue_connections.append(connection)
        recorded_threads.append(("enqueue_followup_job", tid, connection is not None))
        return orig_enqueue_followup(kind, connection=connection)

    monkeypatch.setattr(main_module, "_load_private_settings", tracked_private_settings)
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
        "_load_private_settings",
        "_load_private_settings",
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
                    "followup_job_id": job_2,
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
                    "followup_job_id": job_2,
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


def _create_schema_36_database(db_path: Path) -> None:
    from afterword_engine.database import _execute_migration_script

    raw_con = sqlite3.connect(db_path)
    try:
        raw_con.execute(
            "CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
        )
        for version, sql in MIGRATIONS:
            if version > 36:
                continue
            _execute_migration_script(raw_con, sql)
            raw_con.execute("INSERT INTO schema_migrations(version) VALUES(?)", (version,))
        raw_con.commit()
    finally:
        raw_con.close()


def test_replay_across_schema_36_upgrade_preserves_batch_and_decision_evidence_and_flags_target_changes(
    tmp_path: Path, monkeypatch
):
    from afterword_engine import profiles
    from afterword_engine.decision_evidence import (
        load_decision_evidence,
        persist_run_evidence,
        replay_decision_evidence,
    )
    from afterword_engine.jobs import worker_loop
    from afterword_engine.scoring_batch_lineage import candidates_need_scoring_lineage_refresh
    from afterword_engine.scoring_evidence import replay_scoring_batch

    monkeypatch.setattr(
        settings,
        "embedding_allowed_hosts",
        "ollama,api.example.com",
    )

    # First produce authentic scoring-batch and decision-evidence artifacts using model_v1,
    # then store them into a genuine schema-36 database (without embedding_backend/embedding_model columns).
    staging_db = tmp_path / "staging-v41.db"
    monkeypatch.setattr(settings, "db", str(staging_db))
    initialize()

    model_v1 = _DeterministicModelEmbedder("fastembed", "BAAI/bge-small-en-v1.5", [0.85, 0.25, 0.1])
    model_v2 = _DeterministicModelEmbedder("ollama", "qwen3-embedding:0.6b", [0.15, 0.9, 0.2])

    with transaction() as con:
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES('embedding_backend','fastembed',0) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value"
        )
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES('embedding_model','BAAI/bge-small-en-v1.5',0) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value"
        )
    assert asyncio.run(score_all(embedder=model_v1)) == 4

    with transaction() as con:
        staged_cands = [
            dict(r)
            for r in con.execute(
                "SELECT * FROM candidates WHERE status='recommended' ORDER BY id"
            ).fetchall()
        ]
        loaded_vecs = load_cached_candidate_vectors(staged_cands, connection=con)
        run_id = "pre-upgrade-run-36"
        con.execute(
            "INSERT INTO recommendation_runs(id, created_at, policy, policy_version, candidate_count) "
            "VALUES(?, '2026-10-01T00:00:00+00:00', 'rating-neighborhood', 'v2', ?)",
            (run_id, len(staged_cands[:2])),
        )
        run_ev = build_decision_evidence(
            con,
            base_pool=staged_cands[:2],
            personalized_pool=staged_cands[:2],
            final_pool=staged_cands[:2],
            interaction_events=[],
            cached_vectors={int(c["id"]): loaded_vecs[int(c["id"])] for c in staged_cands[:2]},
            ranking_metadata={},
            discovery_slate_metadata={},
            request_context={},
        )
        assert persist_run_evidence(con, run_id=run_id, evidence=run_ev) == "complete"
        pre_batch_id = str(staged_cands[0]["score_batch_id"])

    # Build a true schema-36 database and copy pre-upgrade rows (omitting post-36 columns on scoring_batches).
    upgrade_db = tmp_path / "pre-upgrade-schema-36.db"
    _create_schema_36_database(upgrade_db)

    src = sqlite3.connect(staging_db)
    src.row_factory = sqlite3.Row
    dst = sqlite3.connect(upgrade_db)
    try:
        s36_cols = {
            r[1] for r in dst.execute("PRAGMA table_info(scoring_batches)").fetchall()
        }
        assert "embedding_backend" not in s36_cols
        assert "embedding_model" not in s36_cols

        dst_tables = [
            r[0]
            for r in dst.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%' "
                "AND name NOT IN ('schema_migrations', 'scoring_batches', "
                "'scoring_batch_vectors', 'scoring_batch_candidates', 'scoring_batch_reads')"
            ).fetchall()
        ]
        src_tables = {
            r[0]
            for r in src.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        dst.execute("PRAGMA foreign_keys=OFF")
        for table in dst_tables:
            if table not in src_tables:
                continue
            t_cols = [r[1] for r in dst.execute(f"PRAGMA table_info({table})").fetchall()]
            col_list = ",".join(t_cols)
            placeholders = ",".join("?" for _ in t_cols)
            dst.execute(f"DELETE FROM {table}")
            for item in src.execute(f"SELECT {col_list} FROM {table}").fetchall():
                dst.execute(
                    f"INSERT INTO {table}({col_list}) VALUES({placeholders})",
                    tuple(item),
                )

        sb_cols = [r[1] for r in dst.execute("PRAGMA table_info(scoring_batches)").fetchall()]
        sb_col_list = ",".join(sb_cols)
        sb_placeholders = ",".join("?" for _ in sb_cols)
        for item in src.execute(f"SELECT {sb_col_list} FROM scoring_batches").fetchall():
            dst.execute(
                f"INSERT INTO scoring_batches({sb_col_list}) VALUES({sb_placeholders})",
                tuple(item),
            )
        # Also insert a pre-upgrade incomplete scoring_batches row without lineage columns.
        dst.execute(
            "INSERT INTO scoring_batches(id, schema_version, capture_status, reason, captured_at, read_count, candidate_count, vector_count) "
            "VALUES('pre-upgrade-incomplete', 2, 'incomplete', 'read_limit_exceeded', '2026-10-01T00:00:00+00:00', 5, 2, 0)"
        )
        for link_table in (
            "scoring_batch_vectors",
            "scoring_batch_candidates",
            "scoring_batch_reads",
        ):
            l_cols = [r[1] for r in dst.execute(f"PRAGMA table_info({link_table})").fetchall()]
            l_col_list = ",".join(l_cols)
            l_placeholders = ",".join("?" for _ in l_cols)
            for item in src.execute(f"SELECT {l_col_list} FROM {link_table}").fetchall():
                dst.execute(
                    f"INSERT INTO {link_table}({l_col_list}) VALUES({l_placeholders})",
                    tuple(item),
                )
        dst.commit()
    finally:
        src.close()
        dst.close()

    # Point runtime to upgrade_db and run initialize() to upgrade schema 36 -> 41!
    monkeypatch.setattr(settings, "db", str(upgrade_db))
    profiles.initialize_auth()
    initialize(seed_demo=False)

    with connect() as con:
        replayed_batch = load_scoring_batch(con, pre_batch_id)
        assert replayed_batch is not None
        assert replayed_batch["capture_status"] == "complete"
        assert (
            replayed_batch["embedding_backend"],
            replayed_batch["embedding_model"],
        ) == ("fastembed", "BAAI/bge-small-en-v1.5")

        replayed_inc = load_scoring_batch(con, "pre-upgrade-incomplete")
        assert replayed_inc is not None
        assert replayed_inc["capture_status"] == "incomplete"
        assert (replayed_inc["embedding_backend"], replayed_inc["embedding_model"]) == ("", "")

        replayed_run = load_decision_evidence(con, run_id)
        assert replayed_run is not None
        assert replayed_run["capture_status"] == "complete"
        assert replayed_run["decision"]["base_score_provenance"]["derivation_status"] == "complete"

        upgraded_cands = [
            dict(r)
            for r in con.execute(
                "SELECT * FROM candidates WHERE status='recommended' ORDER BY id"
            ).fetchall()
        ]
        assert (
            candidates_need_scoring_lineage_refresh(
                con, [int(c["id"]) for c in upgraded_cands]
            )
            is False
        )
        same_target_ev = build_decision_evidence(
            con,
            base_pool=upgraded_cands[:2],
            personalized_pool=upgraded_cands[:2],
            final_pool=upgraded_cands[:2],
            interaction_events=[],
            cached_vectors={},
            ranking_metadata={},
            discovery_slate_metadata={},
            request_context={},
        )
        assert same_target_ev["base_score_provenance"]["derivation_status"] == "complete"

    # Switch target via PUT /api/settings -> pre-upgrade batches immediately flag mismatch until rebuild runs.
    def fake_get_embedder(backend=None, model=None, url=None, api_key=None):
        resolved_backend, resolved_model = resolve_embedding_target(backend, model)
        if resolved_backend == "ollama":
            return model_v2
        return model_v1

    monkeypatch.setattr(main_module, "get_embedder", fake_get_embedder)
    monkeypatch.setattr("afterword_engine.scoring.get_embedder", fake_get_embedder)

    with TestClient(app, headers=authenticated_headers()) as client:
        switched = client.put(
            "/api/settings",
            json={
                "embedding_backend": "ollama",
                "embedding_model": "qwen3-embedding:0.6b",
                "embedding_url": "http://ollama:11434",
            },
        )
        assert switched.status_code == 200
        rebuild_job_id = switched.json()["rebuild_job_id"]
        assert rebuild_job_id

    with connect() as con:
        assert (
            candidates_need_scoring_lineage_refresh(
                con, [int(c["id"]) for c in upgraded_cands]
            )
            is True
        )
        mismatch_ev = build_decision_evidence(
            con,
            base_pool=upgraded_cands[:2],
            personalized_pool=upgraded_cands[:2],
            final_pool=upgraded_cands[:2],
            interaction_events=[],
            cached_vectors={},
            ranking_metadata={},
            discovery_slate_metadata={},
            request_context={},
        )
        assert mismatch_ev["base_score_provenance"]["derivation_status"] == "complete"
        assert mismatch_ev["base_score_provenance"]["stale_embedding_model_candidate_count"] == 2
        assert [
            c.get("embedding_freshness")
            for c in mismatch_ev["base_score_provenance"]["candidates"]
        ] == [
            "embedding_model_mismatch",
            "embedding_model_mismatch",
        ]

    # Run worker to drain rebuild_embeddings -> new batch is replayable AND historical pre-upgrade replay remains intact!
    async def drain_worker():
        stop = asyncio.Event()
        worker = asyncio.create_task(worker_loop(main_module.handle_job, stop))
        try:
            for _ in range(60):
                st = row("SELECT status FROM jobs WHERE id=?", (rebuild_job_id,))
                if st["status"] in {"complete", "failed"}:
                    break
                await asyncio.sleep(0.05)
            assert st["status"] == "complete"
        finally:
            stop.set()
            await asyncio.wait_for(worker, timeout=3)

    asyncio.run(drain_worker())

    with connect() as con:
        post_cands = [
            dict(r)
            for r in con.execute(
                "SELECT * FROM candidates WHERE status='recommended' ORDER BY id"
            ).fetchall()
        ]
        assert (
            candidates_need_scoring_lineage_refresh(
                con, [int(c["id"]) for c in post_cands]
            )
            is False
        )
        post_ev = build_decision_evidence(
            con,
            base_pool=post_cands[:2],
            personalized_pool=post_cands[:2],
            final_pool=post_cands[:2],
            interaction_events=[],
            cached_vectors={},
            ranking_metadata={},
            discovery_slate_metadata={},
            request_context={},
        )
        assert post_ev["base_score_provenance"]["derivation_status"] == "complete"
        assert post_ev["base_score_provenance"]["stale_embedding_model_candidate_count"] == 0
        # Historical pre-upgrade artifacts remain 100% replayable even after live embeddings cache pruned!
        historical_batch = load_scoring_batch(con, pre_batch_id)
        assert historical_batch is not None and historical_batch["capture_status"] == "complete"
        assert replay_scoring_batch(historical_batch)["verification"]["matches_archived"] is True
        historical_run = load_decision_evidence(con, run_id)
        assert historical_run is not None and historical_run["capture_status"] == "complete"
        assert replay_decision_evidence(historical_run)["verification"]["matches_archived"] is True


def test_job_deduplication_across_schema_36_upgrade_crash_recovery_and_eager_rescore(
    tmp_path: Path, monkeypatch
):
    from afterword_engine import profiles
    from afterword_engine.embeddings import EmbeddingTargetSupersededError
    from afterword_engine.jobs import worker_loop

    upgrade_db = tmp_path / "dedupe-upgrade-36.db"
    _create_schema_36_database(upgrade_db)

    # Seed pre-upgrade jobs: an expired running rebuild, a queued rebuild continuation,
    # and an expired running score job.
    raw_con = sqlite3.connect(upgrade_db)
    try:
        raw_con.execute(
            "INSERT INTO settings(key,value,secret) VALUES('embedding_backend','fastembed',0),"
            "('embedding_model','BAAI/bge-small-en-v1.5',0)"
        )
        raw_con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source) "
            "VALUES('Seed Read', 'Seed Author', 5, '2026-01-01', 'goodreads')"
        )
        src_id = raw_con.execute(
            "INSERT INTO sources(name, kind, url, enabled, is_default) "
            "VALUES('Default Feed', 'rss', 'https://example.com/feed.xml', 1, 1)"
        ).lastrowid
        cand_id = raw_con.execute(
            "INSERT INTO candidates(title, author, description, genres, status, source_id, normalized_key) "
            "VALUES('Seed Candidate', 'Cand Author', 'Desc', '[]', 'recommended', ?, 'seed candidate')",
            (src_id,),
        ).lastrowid
        raw_con.execute(
            "INSERT OR REPLACE INTO candidate_quality(candidate_id, quality_status, quality_score) "
            "VALUES(?, 'accepted', 0.9)",
            (cand_id,),
        )
        raw_con.execute(
            "INSERT INTO jobs(id, kind, status, lease_token, started_at, heartbeat_at, attempts, created_at) VALUES"
            "('expired-rebuild-36', 'rebuild_embeddings', 'running', 'old-lease-1', '2000-01-01T00:00:00+00:00', '2000-01-01T00:00:00+00:00', 1, '2026-10-01 00:00:01'),"
            "('queued-rebuild-36', 'rebuild_embeddings', 'queued', NULL, NULL, NULL, 0, '2026-10-01 00:00:02'),"
            "('expired-score-36', 'score', 'running', 'old-lease-2', '2000-01-01T00:00:00+00:00', '2000-01-01T00:00:00+00:00', 1, '2026-10-01 00:00:03')"
        )
        raw_con.commit()
    finally:
        raw_con.close()

    monkeypatch.setattr(settings, "db", str(upgrade_db))
    profiles.initialize_auth()
    initialize(seed_demo=False)

    rebuild_calls: list[tuple[str | None, str | None]] = []
    score_calls: list[int] = []
    fake_bge = _DeterministicModelEmbedder("fastembed", "BAAI/bge-small-en-v1.5", [0.8, 0.3, 0.1])
    monkeypatch.setattr(main_module, "get_embedder", lambda *_a, **_kw: fake_bge)
    monkeypatch.setattr("afterword_engine.scoring.get_embedder", lambda *_a, **_kw: fake_bge)

    orig_rebuild = main_module.rebuild_all_embeddings
    orig_score = main_module.score_all

    async def tracked_rebuild(*args, **kwargs):
        rebuild_calls.append((args[0] if args else None, args[1] if len(args) > 1 else None))
        return await orig_rebuild(*args, **kwargs)

    async def tracked_score(*args, **kwargs):
        score_calls.append(1)
        return await orig_score(*args, **kwargs)

    monkeypatch.setattr(main_module, "rebuild_all_embeddings", tracked_rebuild)
    monkeypatch.setattr(main_module, "score_all", tracked_score)

    # 1) While queued-rebuild-36 is still queued, restore/undo on stale candidate must NOT queue a redundant score job.
    client = TestClient(app, headers=authenticated_headers())
    client.post(f"/api/recommendations/{cand_id}/feedback", json={"action": "save"})
    assert client.post(f"/api/recommendations/{cand_id}/feedback", json={"action": "restore"}).status_code == 200
    assert (
        row("SELECT COUNT(*) AS count FROM jobs WHERE kind='score' AND status='queued'")["count"]
        == 0
    )

    # 2) Run worker after upgrade -> expired running rebuild & score coalesce onto queued-rebuild-36; rebuild runs ONCE!
    async def run_upgrade_drain():
        stop = asyncio.Event()
        worker = asyncio.create_task(worker_loop(main_module.handle_job, stop))
        try:
            for _ in range(60):
                pending = row(
                    "SELECT COUNT(*) AS count FROM jobs WHERE status IN ('queued','running')"
                )["count"]
                if pending == 0:
                    break
                await asyncio.sleep(0.05)
            assert pending == 0
        finally:
            stop.set()
            await asyncio.wait_for(worker, timeout=3)

    asyncio.run(run_upgrade_drain())

    assert len(rebuild_calls) == 1
    assert len(score_calls) == 0  # score_all inside rebuild_all_embeddings ran, no standalone score job!
    exp_reb = row("SELECT status, result FROM jobs WHERE id='expired-rebuild-36'")
    exp_scr = row("SELECT status, result FROM jobs WHERE id='expired-score-36'")
    q_reb = row("SELECT status, result FROM jobs WHERE id='queued-rebuild-36'")
    assert exp_reb["status"] == "complete"
    assert json.loads(exp_reb["result"])["skipped"] == "superseded_by_queued_job"
    assert exp_scr["status"] == "complete"
    assert json.loads(exp_scr["result"])["skipped"] == "superseded_by_queued_job"
    assert q_reb["status"] == "complete"
    assert json.loads(q_reb["result"]) == {"embeddings": 2, "scored": 1}

    # 3) Graceful worker shutdown while rebuild is running AND a followup rebuild is already queued
    #    coalesces the aborted running job instead of leaving two queued rebuild_embeddings rows.
    from afterword_engine import jobs as jobs_module

    monkeypatch.setattr(jobs_module, "JOB_STOP_GRACE_SECONDS", 0.05)
    started_abort = asyncio.Event()

    async def slow_handler(kind: str):
        started_abort.set()
        await asyncio.sleep(30)

    with transaction() as con:
        con.execute(
            "INSERT INTO jobs(id, kind, status, created_at) VALUES"
            "('running-to-abort', 'rebuild_embeddings', 'queued', '2026-10-02 00:00:01'),"
            "('already-queued-next', 'rebuild_embeddings', 'queued', '2026-10-02 00:00:02')"
        )

    async def run_graceful_stop_coalesce():
        stop = asyncio.Event()
        worker = asyncio.create_task(worker_loop(slow_handler, stop))
        await asyncio.wait_for(started_abort.wait(), timeout=3)
        stop.set()
        await asyncio.wait_for(worker, timeout=3)

    asyncio.run(run_graceful_stop_coalesce())
    queued_after_stop = rows(
        "SELECT id FROM jobs WHERE kind='rebuild_embeddings' AND status='queued'"
    )
    assert queued_after_stop == [{"id": "already-queued-next"}]
    aborted_row = row("SELECT status, result FROM jobs WHERE id='running-to-abort'")
    assert aborted_row["status"] == "complete"
    assert json.loads(aborted_row["result"]) == {
        "embeddings": 0,
        "scored": 0,
        "skipped": "superseded_by_queued_job",
        "followup_job_id": "already-queued-next",
    }

    # 4) Direct handle_job("rebuild_embeddings") superseded without an existing queued rebuild enqueues a single continuation.
    with transaction() as con:
        con.execute("DELETE FROM jobs WHERE status='queued'")

    async def superseded_rebuild(*_args, **_kwargs):
        raise EmbeddingTargetSupersededError("superseded without queued job")

    monkeypatch.setattr(main_module, "rebuild_all_embeddings", superseded_rebuild)
    superseded_out = asyncio.run(main_module.handle_job("rebuild_embeddings"))
    assert superseded_out["skipped"] == "superseded_embedding_target"
    assert (
        row("SELECT COUNT(*) AS count FROM jobs WHERE kind='rebuild_embeddings' AND status='queued'")[
            "count"
        ]
        == 1
    )


def test_module_separation_job_claim_cancellation_fencing_and_405_vector_ownership(
    database, tmp_path: Path, monkeypatch
):
    import ast
    import threading
    from afterword_engine import backups as backups_module
    from afterword_engine import jobs as jobs_module
    from afterword_engine import profiles
    from afterword_engine import rebuild_scheduling, scoring_batch_lineage
    from afterword_engine.jobs import bind_job_claim, worker_loop

    profiles.initialize_auth()

    # 1) Verify clean module separation via AST inspection (no private cross-imports).
    engine_dir = Path(scoring_batch_lineage.__file__).resolve().parent
    lineage_ast = ast.parse((engine_dir / "scoring_batch_lineage.py").read_text())
    sched_ast = ast.parse((engine_dir / "rebuild_scheduling.py").read_text())
    main_ast = ast.parse((engine_dir / "main.py").read_text())

    lineage_imports = {
        node.module
        for node in ast.walk(lineage_ast)
        if isinstance(node, ast.ImportFrom) and node.module
    }
    sched_imports = {
        node.module
        for node in ast.walk(sched_ast)
        if isinstance(node, ast.ImportFrom) and node.module
    }
    assert "database" not in lineage_imports
    assert "rebuild_scheduling" not in lineage_imports
    assert "jobs" not in lineage_imports
    assert "main" not in lineage_imports
    assert "scoring_batch_lineage" not in sched_imports
    assert "decision_evidence" not in sched_imports

    main_decision_imports = [
        alias.name
        for node in ast.walk(main_ast)
        if isinstance(node, ast.ImportFrom) and node.module == "decision_evidence"
        for alias in node.names
    ]
    assert all(not name.startswith("_") for name in main_decision_imports)

    # 2) Verify #405 resolve_embedding_target semantics & local canonicalization in PUT /api/settings.
    monkeypatch.setattr(settings, "embedding_model", "BAAI/bge-base-en-v1.5")
    assert resolve_embedding_target("fastembed", None) == ("fastembed", "BAAI/bge-base-en-v1.5")
    monkeypatch.setattr(settings, "embedding_model", "hashing-768")
    assert resolve_embedding_target("fastembed", None) == ("fastembed", "BAAI/bge-small-en-v1.5")
    assert resolve_embedding_target("local", "custom-test-model") == ("local", "custom-test-model")
    assert resolve_embedding_target("local", "BAAI/bge-small-en-v1.5") == ("local", "hashing-768")

    with TestClient(app, headers=authenticated_headers()) as client:
        local_save = client.put(
            "/api/settings",
            json={
                "embedding_backend": "local",
                "embedding_model": "BAAI/bge-small-en-v1.5",
            },
        )
        assert local_save.status_code == 200
        assert local_save.json()["settings"]["embedding_model"] == "hashing-768"

    # 3) Verify #405 vector ownership: rebuild_all_embeddings preserves other models' caches and cleans orphans only for its own target;
    #    _prune_stale_embeddings refuses to delete other caches when active target vectors are absent.
    model_local = _DeterministicModelEmbedder("local", "hashing-768", [0.7, 0.2, 0.1])
    model_other = _DeterministicModelEmbedder("fastembed", "BAAI/bge-small-en-v1.5", [0.2, 0.8, 0.1])
    monkeypatch.setattr("afterword_engine.scoring.get_embedder", lambda *_a, **_kw: model_local)

    with transaction() as con:
        con.execute(
            "INSERT INTO embeddings(entity_type,entity_id,backend,model,vector,dimensions,content_hash) VALUES"
            "('read', 99999, 'local', 'hashing-768', ?, 1, 'orphan-same-model'),"
            "('read', 1, 'fastembed', 'BAAI/bge-small-en-v1.5', ?, 1, 'other-model-cache')",
            (b"\x00\x00\x80\x3f", b"\x00\x00\x80\x3f"),
        )

    rebuilt = asyncio.run(rebuild_all_embeddings("local", "hashing-768"))
    assert rebuilt["embeddings"] == 8
    # Orphan for ('local', 'hashing-768') was removed, while ('fastembed', 'BAAI/bge-small-en-v1.5') was untouched!
    assert (
        row("SELECT COUNT(*) AS count FROM embeddings WHERE entity_id=99999 AND backend='local'")[
            "count"
        ]
        == 0
    )
    assert (
        row("SELECT COUNT(*) AS count FROM embeddings WHERE backend='fastembed'")["count"]
        == 1
    )

    # Clear active ('local', 'hashing-768') vectors while reads/candidates exist -> _prune_stale_embeddings must NOT wipe fastembed!
    with transaction() as con:
        con.execute("DELETE FROM embeddings WHERE backend='local'")
    main_module._prune_stale_embeddings("local", "hashing-768")
    assert (
        row("SELECT COUNT(*) AS count FROM embeddings WHERE backend='fastembed'")["count"]
        == 1
    )

    # 4) Verify #404 job-claim cancellation & lost-lease write fencing across cached_vectors, score_all, rebuild_all_embeddings, and worker_loop.
    with transaction() as con:
        con.execute("DELETE FROM embeddings WHERE backend='local'")
        con.execute(
            "INSERT INTO jobs(id, kind, status, lease_token) "
            "VALUES('fenced-job-1', 'rebuild_embeddings', 'running', 'valid-lease')"
        )
    batches_before = row("SELECT COUNT(*) AS count FROM scoring_batches")["count"]

    reads_list = rows("SELECT * FROM reads ORDER BY id")
    with bind_job_claim("fenced-job-1", "stolen-lease", profile_id="default"):
        with pytest.raises(JobClaimError):
            asyncio.run(cached_vectors(model_local, "read", reads_list, force=True, persist=True))
        with pytest.raises(JobClaimError):
            asyncio.run(score_all(embedder=model_local))
        with pytest.raises(JobClaimError):
            asyncio.run(rebuild_all_embeddings("local", "hashing-768"))
        with pytest.raises(JobClaimError):
            main_module._prune_stale_embeddings("local", "hashing-768")

    assert row("SELECT COUNT(*) AS count FROM embeddings WHERE backend='local'")["count"] == 0
    assert row("SELECT COUNT(*) AS count FROM scoring_batches")["count"] == batches_before
    assert row("SELECT COUNT(*) AS count FROM embeddings WHERE backend='fastembed'")["count"] == 1

    # Also verify lost-lease inside worker_loop cancels the task and neither completes nor requeues the stolen row.
    monkeypatch.setattr(jobs_module, "JOB_HEARTBEAT_SECONDS", 0.05)
    entered_job = asyncio.Event()
    release_stolen = asyncio.Event()

    async def stolen_lease_handler(kind: str):
        entered_job.set()
        await release_stolen.wait()
        return {"scored": 99}

    with transaction() as con:
        con.execute("DELETE FROM jobs")
        con.execute(
            "INSERT INTO jobs(id, kind, status) VALUES('worker-stolen-job', 'score', 'queued')"
        )

    async def run_stolen_lease_worker():
        stop = asyncio.Event()
        worker = asyncio.create_task(worker_loop(stolen_lease_handler, stop))
        try:
            await asyncio.wait_for(entered_job.wait(), timeout=3)
            with transaction() as con:
                con.execute(
                    "UPDATE jobs SET lease_token='another-worker-token' WHERE id='worker-stolen-job'"
                )
            await asyncio.sleep(0.2)
            release_stolen.set()
            await asyncio.sleep(0.15)
        finally:
            stop.set()
            release_stolen.set()
            await asyncio.wait_for(worker, timeout=3)

    asyncio.run(run_stolen_lease_worker())
    stolen_state = row("SELECT status, lease_token, result FROM jobs WHERE id='worker-stolen-job'")
    assert stolen_state == {
        "status": "running",
        "lease_token": "another-worker-token",
        "result": None,
    }
    assert row("SELECT COUNT(*) AS count FROM jobs")["count"] == 1

    # 5) Verify mid-flight run_fenced_write_stage cancellation rolls back uncommitted writes and drains the thread before worker_loop exits.
    stage_entered = threading.Event()
    stage_release = threading.Event()
    stage_finished = threading.Event()

    def blocked_write_stage():
        try:
            with jobs_module.fenced_write_transaction() as con:
                con.execute(
                    "INSERT INTO embeddings(entity_type,entity_id,backend,model,vector,dimensions,content_hash) "
                    "VALUES('read', 88888, 'local', 'hashing-768', ?, 1, 'aborted-stage')",
                    (b"\x00\x00\x80\x3f",),
                )
                stage_entered.set()
                stage_release.wait(timeout=3)
        finally:
            stage_finished.set()

    async def midflight_stage_handler(kind: str):
        await jobs_module.run_fenced_write_stage(blocked_write_stage)
        return {"scored": 1}

    with transaction() as con:
        con.execute("DELETE FROM jobs")
        con.execute(
            "INSERT INTO jobs(id, kind, status) VALUES('midflight-cancel-job', 'score', 'queued')"
        )

    async def run_midflight_cancel_worker():
        monkeypatch.setattr(jobs_module, "JOB_STOP_GRACE_SECONDS", 0.05)
        stop = asyncio.Event()
        worker = asyncio.create_task(worker_loop(midflight_stage_handler, stop))
        try:
            while not stage_entered.is_set():
                await asyncio.sleep(0.01)
            stop.set()
            await asyncio.sleep(0.08)
            stage_release.set()
            await asyncio.wait_for(worker, timeout=3)
            assert stage_finished.is_set()
        finally:
            stop.set()
            stage_release.set()
            if not worker.done():
                await asyncio.wait_for(worker, timeout=3)

    asyncio.run(run_midflight_cancel_worker())
    assert (
        row("SELECT COUNT(*) AS count FROM embeddings WHERE entity_id=88888")["count"]
        == 0
    )
    assert row("SELECT status FROM jobs WHERE id='midflight-cancel-job'") == {
        "status": "queued"
    }

    # 6) Verify RestoreEpochError takes precedence over JobClaimError when a backup restore swaps the database.
    from afterword_engine.database import bind_restore_epoch, current_restore_epoch

    backup_dir = tmp_path / "backups"
    monkeypatch.setattr(settings, "backup_dir", str(backup_dir))
    snap = backups_module.create_backup()
    epoch_before = current_restore_epoch()
    backups_module.restore_backup(snap["id"])
    assert current_restore_epoch() > epoch_before

    with bind_restore_epoch(epoch_before), bind_job_claim(
        "fenced-job-1", "stolen-lease", profile_id="default"
    ):
        with pytest.raises(RestoreEpochError):
            with main_module.fenced_write_transaction(check_embedding_target=True):
                pass


def test_reset_profile_history_and_undo_to_shortlist_queue_eager_rescore(
    database, tmp_path: Path, monkeypatch
):
    import secrets
    from afterword_engine import profiles
    from afterword_engine.database import profile_scope, reset_profile_history

    monkeypatch.setattr(settings, "backup_dir", str(tmp_path / "backups"))

    # 1) Verify undo_feedback and bulk_undo_feedback back to 'saved' queue score when active model lineage changed.
    headers = authenticated_headers()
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
    assert asyncio.run(score_all(embedder=model_a)) >= 2
    cids = [int(r["id"]) for r in rows("SELECT id FROM candidates ORDER BY id LIMIT 2")]
    cid, cid2 = cids[0], cids[1]
    client = TestClient(app, headers=headers)
    assert client.post(f"/api/recommendations/{cid}/feedback", json={"action": "save"}).status_code == 200
    assert client.post(f"/api/recommendations/{cid2}/feedback", json={"action": "save"}).status_code == 200
    rej = client.post(f"/api/recommendations/{cid}/feedback", json={"action": "reject"}).json()
    bulk_rej = client.post(
        "/api/recommendations/bulk-feedback",
        json={"ids": [cid2], "action": "reject"},
    ).json()
    with transaction() as con:
        con.execute("UPDATE settings SET value='ollama' WHERE key='embedding_backend'")
        con.execute("UPDATE settings SET value='model-b' WHERE key='embedding_model'")
        con.execute("DELETE FROM jobs")
    undone = client.post(
        f"/api/recommendations/{cid}/undo",
        json={"decision_id": rej["decision_id"]},
    )
    assert undone.status_code == 200
    assert undone.json()["status"] == "saved"
    assert row("SELECT COUNT(*) AS count FROM jobs WHERE kind='score' AND status='queued'")["count"] == 1
    with transaction() as con:
        con.execute("DELETE FROM jobs")
    bulk_undone = client.post(
        "/api/recommendations/bulk-undo",
        json={"decisions": bulk_rej["decisions"]},
    )
    assert bulk_undone.status_code == 200
    assert bulk_undone.json()["items"] == [{"id": cid2, "status": "saved"}]
    assert row("SELECT COUNT(*) AS count FROM jobs WHERE kind='score' AND status='queued'")["count"] == 1

    # 2) Verify reset_profile_history queues score when only shortlist ('saved'/'imported') books exist.
    reader = profiles.create_account("shortlist-reset-reader", secrets.token_urlsafe(16))
    with profile_scope(reader["profile_id"]):
        initialize(seed_demo=False)
        with transaction() as con:
            con.execute("UPDATE sources SET enabled=0")
            con.execute(
                "INSERT INTO sources(name, url, kind, enabled) "
                "VALUES('CSV Import', 'https://afterword.local/csv-import', 'builtin', 0)"
            )
            csv_source_id = int(
                con.execute(
                    "SELECT id FROM sources WHERE url='https://afterword.local/csv-import'"
                ).fetchone()["id"]
            )
            con.execute(
                "INSERT INTO candidates(title, author, source_url, description, genres, source_id, status, score, normalized_key) "
                "VALUES('Shortlist Only Book', 'Ada Example', 'https://books.example/shortlist-only', 'Space opera.', '[\"science fiction\"]', ?, 'imported', 0.77, 'shortlist only book ada example')",
                (csv_source_id,),
            )
            imported_cid = int(
                con.execute(
                    "SELECT id FROM candidates WHERE normalized_key='shortlist only book ada example'"
                ).fetchone()["id"]
            )

        summary = reset_profile_history(reader["profile_id"])
        assert summary["score_job_id"] is not None
        queued = row(
            "SELECT kind, status FROM jobs WHERE id=?",
            (summary["score_job_id"],),
        )
        assert queued == {"kind": "score", "status": "queued"}
        assert row("SELECT status, score FROM candidates WHERE id=?", (imported_cid,)) == {
            "status": "imported",
            "score": 0.0,
        }


def _create_schema_version_database(db_path: Path, *, max_version: int) -> None:
    from afterword_engine.database import _execute_migration_script

    raw_con = sqlite3.connect(db_path)
    try:
        raw_con.execute("PRAGMA foreign_keys=ON")
        raw_con.execute(
            "CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
        )
        for version, sql in MIGRATIONS:
            if version > max_version:
                continue
            _execute_migration_script(raw_con, sql)
            raw_con.execute(
                "INSERT INTO schema_migrations(version) VALUES(?)", (version,)
            )
        raw_con.commit()
    finally:
        raw_con.close()


def _assert_upgrade_from_populated_pre_v41_store(
    tmp_path: Path, monkeypatch, *, source_version: int
) -> None:
    from afterword_engine import profiles
    from afterword_engine.database import (
        LLM_RERANK_SETTINGS_MIGRATION_VERSION,
        SHELF_EVIDENCE_MATCH_INDEX_MIGRATION_VERSION,
    )
    from afterword_engine.decision_evidence import (
        load_decision_evidence,
        persist_run_evidence,
        replay_decision_evidence,
    )
    from afterword_engine.jobs import worker_loop
    from afterword_engine.llm_reranker import DEFAULT_OLLAMA_URL
    from afterword_engine.scoring_batch_lineage import (
        candidates_need_scoring_lineage_refresh,
    )
    from afterword_engine.scoring_evidence import replay_scoring_batch

    assert SHELF_EVIDENCE_MATCH_INDEX_MIGRATION_VERSION == 39
    assert LLM_RERANK_SETTINGS_MIGRATION_VERSION == 40
    assert SCORING_BATCH_LINEAGE_MIGRATION_VERSION == 41
    assert source_version in (
        SHELF_EVIDENCE_MATCH_INDEX_MIGRATION_VERSION,
        LLM_RERANK_SETTINGS_MIGRATION_VERSION,
    )

    monkeypatch.setattr(
        settings,
        "embedding_allowed_hosts",
        "ollama,api.example.com",
    )

    staging_db = tmp_path / f"staging-v41-for-v{source_version}.db"
    monkeypatch.setattr(settings, "db", str(staging_db))
    initialize()

    model_v1 = _DeterministicModelEmbedder(
        "fastembed", "BAAI/bge-small-en-v1.5", [0.85, 0.25, 0.1]
    )
    model_v2 = _DeterministicModelEmbedder(
        "ollama", "qwen3-embedding:0.6b", [0.15, 0.9, 0.2]
    )

    with transaction() as con:
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES('embedding_backend','fastembed',0) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value"
        )
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES('embedding_model','BAAI/bge-small-en-v1.5',0) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value"
        )
        seeded = [
            dict(r)
            for r in con.execute(
                "SELECT id, title, author FROM candidates ORDER BY id"
            ).fetchall()
        ]
        rec_a, rec_b, saved_cand, imported_cand = seeded[:4]
        con.execute(
            "UPDATE candidates SET status='saved' WHERE id=?", (saved_cand["id"],)
        )
        con.execute(
            "UPDATE candidates SET status='imported' WHERE id=?",
            (imported_cand["id"],),
        )
        # Seed a to-read shelf item matching rec_a so v39 shelf-match index tables are populated.
        con.execute(
            "INSERT INTO goodreads_shelf_items("
            "shelf, source, title, author, isbn, openlibrary_work_id, added_at, additional_authors"
            ") VALUES('to-read', 'goodreads_csv', ?, ?, NULL, NULL, '2026-09-01', '')",
            (rec_a["title"], rec_a["author"]),
        )

    assert asyncio.run(score_all(embedder=model_v1)) == 4

    run_id = f"pre-upgrade-run-v{source_version}"
    incomplete_batch_id = f"pre-v{source_version}-incomplete"
    expired_rebuild_id = f"expired-rebuild-{source_version}"
    queued_rebuild_id = f"queued-rebuild-{source_version}"
    expired_score_id = f"expired-score-{source_version}"

    with transaction() as con:
        staged_cands = [
            dict(r)
            for r in con.execute("SELECT * FROM candidates ORDER BY id").fetchall()
        ]
        rec_cands = [c for c in staged_cands if c["status"] == "recommended"]
        loaded_vecs = load_cached_candidate_vectors(rec_cands, connection=con)
        con.execute(
            "INSERT INTO recommendation_runs(id, created_at, policy, policy_version, candidate_count) "
            "VALUES(?, '2026-11-01T00:00:00+00:00', 'rating-neighborhood', 'v2', ?)",
            (run_id, len(rec_cands)),
        )
        run_ev = build_decision_evidence(
            con,
            base_pool=rec_cands,
            personalized_pool=rec_cands,
            final_pool=rec_cands,
            interaction_events=[],
            cached_vectors={
                int(c["id"]): loaded_vecs[int(c["id"])] for c in rec_cands
            },
            ranking_metadata={},
            discovery_slate_metadata={},
            request_context={},
        )
        assert persist_run_evidence(con, run_id=run_id, evidence=run_ev) == "complete"
        pre_batch_id = str(rec_cands[0]["score_batch_id"])
        expected_batch_shelf_matches = [
            tuple(r)
            for r in con.execute(
                "SELECT key_kind, match_key, shelf_provider, batch_id "
                "FROM scoring_batch_shelf_matches ORDER BY key_kind, match_key, shelf_provider, batch_id"
            ).fetchall()
        ]
        expected_run_shelf_matches = [
            tuple(r)
            for r in con.execute(
                "SELECT key_kind, match_key, shelf_provider, run_id "
                "FROM recommendation_run_shelf_matches ORDER BY key_kind, match_key, shelf_provider, run_id"
            ).fetchall()
        ]
        assert expected_batch_shelf_matches
        assert expected_run_shelf_matches

    # Construct a genuine v39 or v40 store before Migration 41.
    upgrade_db = tmp_path / f"populated-store-v{source_version}.db"
    _create_schema_version_database(upgrade_db, max_version=source_version)

    src = sqlite3.connect(staging_db)
    src.row_factory = sqlite3.Row
    dst = sqlite3.connect(upgrade_db)
    try:
        pre_versions = [
            int(r[0])
            for r in dst.execute(
                "SELECT version FROM schema_migrations ORDER BY version"
            ).fetchall()
        ]
        assert pre_versions == list(range(1, source_version + 1))
        pre_sb_cols = {
            str(r[1])
            for r in dst.execute("PRAGMA table_info(scoring_batches)").fetchall()
        }
        assert "shelf_evidence_indexed" in pre_sb_cols
        assert "embedding_backend" not in pre_sb_cols
        assert "embedding_model" not in pre_sb_cols

        src_tables = {
            str(r[0])
            for r in src.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        dst_tables = [
            str(r[0])
            for r in dst.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%' AND name != 'schema_migrations'"
            ).fetchall()
        ]
        dst.execute("PRAGMA foreign_keys=OFF")
        for table in dst_tables:
            if table not in src_tables:
                continue
            t_cols = [
                str(r[1])
                for r in dst.execute(f"PRAGMA table_info({table})").fetchall()
            ]
            col_list = ",".join(t_cols)
            placeholders = ",".join("?" for _ in t_cols)
            dst.execute(f"DELETE FROM {table}")
            for item in src.execute(f"SELECT {col_list} FROM {table}").fetchall():
                dst.execute(
                    f"INSERT INTO {table}({col_list}) VALUES({placeholders})",
                    tuple(item),
                )

        dst.execute("DELETE FROM settings WHERE key LIKE 'llm_rerank_%'")
        if source_version == SHELF_EVIDENCE_MATCH_INDEX_MIGRATION_VERSION:
            # Legacy pre-v40 LLM reranker settings should normalize cleanly during v39 -> v41.
            dst.execute(
                "INSERT INTO settings(key, value, secret) VALUES"
                "('llm_rerank_provider', 'ollama', 0),"
                "('llm_rerank_api_url', '', 0)"
            )
        else:
            # Already-migrated v40 LLM reranker settings should remain intact during v40 -> v41.
            dst.execute(
                "INSERT INTO settings(key, value, secret) VALUES"
                "('llm_rerank_mode', 'openai-compatible', 0),"
                "('llm_rerank_provider', '', 0),"
                "('llm_rerank_api_url', 'https://llm.example.com/v1/chat/completions', 0),"
                "('llm_rerank_model', 'qwen2.5-7b-instruct', 0)"
            )

        dst.execute(
            "INSERT INTO scoring_batches("
            "id, schema_version, capture_status, reason, captured_at, "
            "read_count, candidate_count, vector_count, shelf_evidence_indexed"
            ") VALUES(?, 2, 'incomplete', 'read_limit_exceeded', "
            "'2026-11-01T00:00:00+00:00', 4, 2, 0, 1)",
            (incomplete_batch_id,),
        )
        dst.execute(
            "INSERT INTO jobs(id, kind, status, lease_token, started_at, heartbeat_at, attempts, created_at) VALUES"
            "(?, 'rebuild_embeddings', 'running', 'old-pre41-lease-1', '2000-01-01T00:00:00+00:00', '2000-01-01T00:00:00+00:00', 1, '2026-11-01 00:00:01'),"
            "(?, 'rebuild_embeddings', 'queued', NULL, NULL, NULL, 0, '2026-11-01 00:00:02'),"
            "(?, 'score', 'running', 'old-pre41-lease-2', '2000-01-01T00:00:00+00:00', '2000-01-01T00:00:00+00:00', 1, '2026-11-01 00:00:03')",
            (expired_rebuild_id, queued_rebuild_id, expired_score_id),
        )
        dst.commit()
    finally:
        src.close()
        dst.close()

    # Upgrade v39/v40 -> v41 via initialize()!
    monkeypatch.setattr(settings, "db", str(upgrade_db))
    profiles.initialize_auth()
    initialize(seed_demo=False)

    with connect() as con:
        applied_versions = [
            int(r["version"])
            for r in con.execute(
                "SELECT version FROM schema_migrations ORDER BY version"
            ).fetchall()
        ]
        assert applied_versions == list(
            range(1, MIGRATIONS[-1][0] + 1)
        )
        llm_settings = {
            str(r["key"]): str(r["value"])
            for r in con.execute(
                "SELECT key, value FROM settings WHERE key LIKE 'llm_rerank_%'"
            ).fetchall()
        }
        if source_version == SHELF_EVIDENCE_MATCH_INDEX_MIGRATION_VERSION:
            assert llm_settings["llm_rerank_mode"] == "ollama"
            assert llm_settings["llm_rerank_provider"] == "ollama"
            assert llm_settings["llm_rerank_api_url"] == DEFAULT_OLLAMA_URL
        else:
            assert llm_settings == {
                "llm_rerank_mode": "openai-compatible",
                "llm_rerank_provider": "",
                "llm_rerank_api_url": "https://llm.example.com/v1/chat/completions",
                "llm_rerank_model": "qwen2.5-7b-instruct",
            }
        assert [
            tuple(r)
            for r in con.execute(
                "SELECT key_kind, match_key, shelf_provider, batch_id "
                "FROM scoring_batch_shelf_matches ORDER BY key_kind, match_key, shelf_provider, batch_id"
            ).fetchall()
        ] == expected_batch_shelf_matches
        assert [
            tuple(r)
            for r in con.execute(
                "SELECT key_kind, match_key, shelf_provider, run_id "
                "FROM recommendation_run_shelf_matches ORDER BY key_kind, match_key, shelf_provider, run_id"
            ).fetchall()
        ] == expected_run_shelf_matches
        assert (
            con.execute(
                "SELECT shelf_evidence_indexed FROM scoring_batches WHERE id=?",
                (pre_batch_id,),
            ).fetchone()["shelf_evidence_indexed"]
            == 1
        )

        replayed_batch = load_scoring_batch(con, pre_batch_id)
        assert replayed_batch is not None
        assert (
            replayed_batch["embedding_backend"],
            replayed_batch["embedding_model"],
        ) == ("fastembed", "BAAI/bge-small-en-v1.5")
        assert (
            replay_scoring_batch(replayed_batch)["verification"]["matches_archived"]
            is True
        )

        replayed_inc = load_scoring_batch(con, incomplete_batch_id)
        assert replayed_inc is not None
        assert replayed_inc["capture_status"] == "incomplete"
        assert (
            replayed_inc["embedding_backend"],
            replayed_inc["embedding_model"],
        ) == ("", "")

        replayed_run = load_decision_evidence(con, run_id)
        assert replayed_run is not None
        assert (
            replay_decision_evidence(replayed_run)["verification"]["matches_archived"]
            is True
        )

        upgraded_all = [
            dict(r)
            for r in con.execute("SELECT * FROM candidates ORDER BY id").fetchall()
        ]
        assert (
            candidates_need_scoring_lineage_refresh(
                con, [int(c["id"]) for c in upgraded_all]
            )
            is False
        )

    def fake_get_embedder(backend=None, model=None, url=None, api_key=None):
        resolved_backend, resolved_model = resolve_embedding_target(backend, model)
        if resolved_backend == "ollama":
            return model_v2
        return model_v1

    monkeypatch.setattr(main_module, "get_embedder", fake_get_embedder)
    monkeypatch.setattr("afterword_engine.scoring.get_embedder", fake_get_embedder)

    # Switching target deduplicates onto the existing pre-upgrade queued rebuild job!
    with TestClient(app, headers=authenticated_headers()) as client:
        switched = client.put(
            "/api/settings",
            json={
                "embedding_backend": "ollama",
                "embedding_model": "qwen3-embedding:0.6b",
                "embedding_url": "http://ollama:11434",
            },
        )
        assert switched.status_code == 200
        assert switched.json()["rebuild_job_id"] == queued_rebuild_id

    with connect() as con:
        assert (
            candidates_need_scoring_lineage_refresh(
                con, [int(c["id"]) for c in upgraded_all]
            )
            is True
        )

    async def drain_upgrade_jobs():
        stop = asyncio.Event()
        worker = asyncio.create_task(worker_loop(main_module.handle_job, stop))
        try:
            for _ in range(80):
                pending = row(
                    "SELECT COUNT(*) AS count FROM jobs WHERE status IN ('queued','running')"
                )["count"]
                if pending == 0:
                    break
                await asyncio.sleep(0.05)
            assert pending == 0
        finally:
            stop.set()
            await asyncio.wait_for(worker, timeout=3)

    asyncio.run(drain_upgrade_jobs())

    assert (
        json.loads(
            row("SELECT result FROM jobs WHERE id=?", (expired_rebuild_id,))["result"]
        )["skipped"]
        == "superseded_by_queued_job"
    )
    assert (
        json.loads(
            row("SELECT result FROM jobs WHERE id=?", (expired_score_id,))["result"]
        )["skipped"]
        == "superseded_by_queued_job"
    )
    assert json.loads(
        row("SELECT result FROM jobs WHERE id=?", (queued_rebuild_id,))["result"]
    ) == {"embeddings": 8, "scored": 4}

    with connect() as con:
        refreshed_cands = [
            dict(r)
            for r in con.execute(
                "SELECT id, status, score_batch_id FROM candidates ORDER BY id"
            ).fetchall()
        ]
        assert {c["status"] for c in refreshed_cands} == {
            "recommended",
            "saved",
            "imported",
        }
        new_batches = {str(c["score_batch_id"]) for c in refreshed_cands}
        assert len(new_batches) == 1
        new_batch_id = next(iter(new_batches))
        assert new_batch_id != pre_batch_id
        assert dict(
            con.execute(
                "SELECT embedding_backend, embedding_model, shelf_evidence_indexed "
                "FROM scoring_batches WHERE id=?",
                (new_batch_id,),
            ).fetchone()
        ) == {
            "embedding_backend": "ollama",
            "embedding_model": "qwen3-embedding:0.6b",
            "shelf_evidence_indexed": 1,
        }
        assert (
            candidates_need_scoring_lineage_refresh(
                con, [int(c["id"]) for c in refreshed_cands]
            )
            is False
        )
        # Historical pre-v41 batch & run remain replayable after v41 rebuild prunes stale embeddings.
        hist_batch = load_scoring_batch(con, pre_batch_id)
        assert hist_batch is not None
        assert replay_scoring_batch(hist_batch)["verification"]["matches_archived"] is True
        hist_run = load_decision_evidence(con, run_id)
        assert hist_run is not None
        assert replay_decision_evidence(hist_run)["verification"]["matches_archived"] is True


def test_upgrade_from_populated_v39_store_preserves_shelf_indexes_replay_and_job_deduplication(
    tmp_path: Path, monkeypatch
):
    from afterword_engine.database import SHELF_EVIDENCE_MATCH_INDEX_MIGRATION_VERSION

    _assert_upgrade_from_populated_pre_v41_store(
        tmp_path,
        monkeypatch,
        source_version=SHELF_EVIDENCE_MATCH_INDEX_MIGRATION_VERSION,
    )


def test_upgrade_from_populated_v40_store_preserves_llm_rerank_settings_shelf_indexes_replay_and_job_deduplication(
    tmp_path: Path, monkeypatch
):
    from afterword_engine.database import LLM_RERANK_SETTINGS_MIGRATION_VERSION

    _assert_upgrade_from_populated_pre_v41_store(
        tmp_path,
        monkeypatch,
        source_version=LLM_RERANK_SETTINGS_MIGRATION_VERSION,
    )


def test_lease_loss_during_rebuild_fences_vector_replacement_score_publication_and_pruning(
    database, monkeypatch
):
    import threading
    import afterword_engine.scoring as scoring_module
    from afterword_engine import jobs as jobs_module
    from afterword_engine import profiles
    from afterword_engine.jobs import active_job_claim, worker_loop

    profiles.initialize_auth()
    assert asyncio.run(score_all("local", "hashing-768")) == 4

    with transaction() as con:
        con.execute(
            "INSERT INTO embeddings(entity_type,entity_id,backend,model,vector,dimensions,content_hash) "
            "VALUES('read', 9999, 'legacy', 'old-model', ?, 1, 'legacy-keep-until-valid-rebuild')",
            (b"\x00\x00\x80\x3f",),
        )
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES"
            "('embedding_backend','ollama',0),"
            "('embedding_model','qwen3-embedding:0.6b',0),"
            "('embedding_url','http://ollama:11434',0),"
            "('embedding_target_generation','1',0) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value"
        )

    initial_cand_state = [
        dict(r)
        for r in rows("SELECT id, status, score, score_batch_id FROM candidates ORDER BY id")
    ]
    initial_batch_count = row("SELECT COUNT(*) AS count FROM scoring_batches")["count"]
    ollama_embedder = _DeterministicModelEmbedder(
        "ollama", "qwen3-embedding:0.6b", [0.1, 0.9, 0.2]
    )

    def _run_single_rebuild_until_idle(job_id: str, usurper_token: str) -> dict:
        async def _runner():
            stop = asyncio.Event()
            worker = asyncio.create_task(worker_loop(main_module.handle_job, stop))
            try:
                for _ in range(80):
                    state = row(
                        "SELECT status, lease_token, result, error FROM jobs WHERE id=?",
                        (job_id,),
                    )
                    if state and state["lease_token"] == usurper_token:
                        # Give worker_loop time to finish draining its aborted claim.
                        await asyncio.sleep(0.1)
                        break
                    await asyncio.sleep(0.02)
            finally:
                stop.set()
                await asyncio.wait_for(worker, timeout=3)
            return row(
                "SELECT status, lease_token, result, error FROM jobs WHERE id=?",
                (job_id,),
            )

        return asyncio.run(_runner())

    # 1) Lease stolen during embedder.embed() + mid-transaction cancellation inside _replace_target_vectors:
    #    First verify mid-transaction lost-lease rollback inside _replace_target_vectors after SQLite writes begin!
    orig_fenced_tx = scoring_module.fenced_write_transaction
    replace_stage_finished = threading.Event()
    injected_mid_tx_loss = {"done": False}

    from contextlib import contextmanager

    @contextmanager
    def mid_replace_lost_lease_tx(*args, **kwargs):
        with orig_fenced_tx(*args, **kwargs) as con:
            yield con
            if not injected_mid_tx_loss["done"]:
                injected_mid_tx_loss["done"] = True
                # Verify partial ollama vector rows exist inside the uncommitted transaction, then signal lost lease!
                uncommitted_ollama = con.execute(
                    "SELECT COUNT(*) AS count FROM embeddings WHERE backend='ollama'"
                ).fetchone()["count"]
                assert uncommitted_ollama == 8
                claim = active_job_claim()
                assert claim is not None
                claim.mark_cancelled(lease_lost=True)
        replace_stage_finished.set()

    monkeypatch.setattr(main_module, "get_embedder", lambda *_a, **_kw: ollama_embedder)
    monkeypatch.setattr(scoring_module, "get_embedder", lambda *_a, **_kw: ollama_embedder)
    monkeypatch.setattr(
        scoring_module, "fenced_write_transaction", mid_replace_lost_lease_tx
    )

    with transaction() as con:
        con.execute("DELETE FROM jobs")
        con.execute(
            "INSERT INTO jobs(id, kind, status) VALUES('rebuild-lost-mid-replace', 'rebuild_embeddings', 'queued')"
        )

    async def run_mid_replace_abort():
        stop = asyncio.Event()
        worker = asyncio.create_task(worker_loop(main_module.handle_job, stop))
        try:
            for _ in range(80):
                if injected_mid_tx_loss["done"]:
                    await asyncio.sleep(0.1)
                    break
                await asyncio.sleep(0.02)
        finally:
            stop.set()
            await asyncio.wait_for(worker, timeout=3)

    asyncio.run(run_mid_replace_abort())
    assert injected_mid_tx_loss["done"] is True
    # Rolled back completely: zero ollama vectors, zero new batches, legacy + local untouched!
    assert (
        row("SELECT COUNT(*) AS count FROM embeddings WHERE backend='ollama'")["count"]
        == 0
    )
    assert (
        row("SELECT COUNT(*) AS count FROM embeddings WHERE backend='local'")["count"]
        == 8
    )
    assert (
        row("SELECT COUNT(*) AS count FROM embeddings WHERE backend='legacy'")["count"]
        == 1
    )
    assert (
        row("SELECT COUNT(*) AS count FROM scoring_batches")["count"]
        == initial_batch_count
    )
    monkeypatch.setattr(scoring_module, "fenced_write_transaction", orig_fenced_tx)

    # 2) Lease stolen in SQLite during embedder.embed() before _replace_target_vectors opens its write transaction.
    class _StealLeaseDuringEmbed(_DeterministicModelEmbedder):
        def __init__(self):
            super().__init__("ollama", "qwen3-embedding:0.6b", [0.1, 0.9, 0.2])
            self._stole = False

        async def embed(self, texts: list[str]) -> list[list[float]]:
            vecs = await super().embed(texts)
            if not self._stole:
                self._stole = True
                with transaction() as con:
                    con.execute(
                        "UPDATE jobs SET lease_token='usurper-replace-token' "
                        "WHERE id='rebuild-stolen-before-replace'"
                    )
            return vecs

    steal_embedder = _StealLeaseDuringEmbed()
    monkeypatch.setattr(main_module, "get_embedder", lambda *_a, **_kw: steal_embedder)
    monkeypatch.setattr(scoring_module, "get_embedder", lambda *_a, **_kw: steal_embedder)
    with transaction() as con:
        con.execute("DELETE FROM jobs")
        con.execute(
            "INSERT INTO jobs(id, kind, status) VALUES('rebuild-stolen-before-replace', 'rebuild_embeddings', 'queued')"
        )

    state_after_replace_steal = _run_single_rebuild_until_idle(
        "rebuild-stolen-before-replace", "usurper-replace-token"
    )
    assert state_after_replace_steal == {
        "status": "running",
        "lease_token": "usurper-replace-token",
        "result": None,
        "error": None,
    }
    assert (
        row("SELECT COUNT(*) AS count FROM embeddings WHERE backend='ollama'")["count"]
        == 0
    )
    assert [
        dict(r)
        for r in rows("SELECT id, status, score, score_batch_id FROM candidates ORDER BY id")
    ] == initial_cand_state

    # 3) Lease stolen AFTER _replace_target_vectors commits, right before score_all publishes scores & batch evidence.
    monkeypatch.setattr(main_module, "get_embedder", lambda *_a, **_kw: ollama_embedder)
    monkeypatch.setattr(scoring_module, "get_embedder", lambda *_a, **_kw: ollama_embedder)
    orig_prepare_profile = scoring_module.prepare_read_profile

    def steal_before_score_publish(reads, read_vectors, *args, **kwargs):
        profile = orig_prepare_profile(reads, read_vectors, *args, **kwargs)
        with transaction() as con:
            con.execute(
                "UPDATE jobs SET lease_token='usurper-score-token' "
                "WHERE id='rebuild-stolen-before-score'"
            )
        return profile

    monkeypatch.setattr(
        scoring_module, "prepare_read_profile", steal_before_score_publish
    )
    with transaction() as con:
        con.execute("DELETE FROM jobs")
        con.execute(
            "INSERT INTO jobs(id, kind, status) VALUES('rebuild-stolen-before-score', 'rebuild_embeddings', 'queued')"
        )

    state_after_score_steal = _run_single_rebuild_until_idle(
        "rebuild-stolen-before-score", "usurper-score-token"
    )
    assert state_after_score_steal == {
        "status": "running",
        "lease_token": "usurper-score-token",
        "result": None,
        "error": None,
    }
    # Vectors were written while lease was valid, but score publication AND stale-embedding pruning were both fenced!
    assert (
        row("SELECT COUNT(*) AS count FROM embeddings WHERE backend='ollama'")["count"]
        == 8
    )
    assert (
        row("SELECT COUNT(*) AS count FROM scoring_batches")["count"]
        == initial_batch_count
    )
    assert [
        dict(r)
        for r in rows("SELECT id, status, score, score_batch_id FROM candidates ORDER BY id")
    ] == initial_cand_state
    assert (
        row("SELECT COUNT(*) AS count FROM embeddings WHERE backend='legacy'")["count"]
        == 1
    )
    monkeypatch.setattr(scoring_module, "prepare_read_profile", orig_prepare_profile)

    # 4) Lease stolen right after rebuild_all_embeddings finishes, before _prune_stale_embeddings runs!
    orig_rebuild_all = main_module.rebuild_all_embeddings

    async def rebuild_then_steal_before_prune(*args, **kwargs):
        out = await orig_rebuild_all(*args, **kwargs)
        with transaction() as con:
            con.execute(
                "UPDATE jobs SET lease_token='usurper-prune-token' "
                "WHERE id='rebuild-stolen-before-prune'"
            )
        return out

    monkeypatch.setattr(
        main_module, "rebuild_all_embeddings", rebuild_then_steal_before_prune
    )
    with transaction() as con:
        con.execute("DELETE FROM jobs")
        con.execute(
            "INSERT INTO jobs(id, kind, status) VALUES('rebuild-stolen-before-prune', 'rebuild_embeddings', 'queued')"
        )

    state_after_prune_steal = _run_single_rebuild_until_idle(
        "rebuild-stolen-before-prune", "usurper-prune-token"
    )
    assert state_after_prune_steal == {
        "status": "running",
        "lease_token": "usurper-prune-token",
        "result": None,
        "error": None,
    }
    # Stale worker was blocked from pruning legacy/local caches and blocked from marking usurper's job complete!
    assert (
        row("SELECT COUNT(*) AS count FROM embeddings WHERE backend='legacy'")["count"]
        == 1
    )
    assert (
        row("SELECT COUNT(*) AS count FROM embeddings WHERE backend='local'")["count"]
        == 8
    )
    monkeypatch.setattr(main_module, "rebuild_all_embeddings", orig_rebuild_all)

    # 5) Finally, when the legitimate replacement worker runs rebuild_embeddings, vectors, scores, and pruning converge cleanly.
    with transaction() as con:
        con.execute(
            "UPDATE jobs SET status='queued', started_at=NULL, heartbeat_at=NULL, lease_token=NULL "
            "WHERE id='rebuild-stolen-before-prune'"
        )

    async def drain_valid_rebuild():
        stop = asyncio.Event()
        worker = asyncio.create_task(worker_loop(main_module.handle_job, stop))
        try:
            for _ in range(80):
                done_row = row(
                    "SELECT status, result FROM jobs WHERE id='rebuild-stolen-before-prune'"
                )
                if done_row["status"] in {"complete", "failed"}:
                    break
                await asyncio.sleep(0.02)
            assert done_row["status"] == "complete"
            assert json.loads(done_row["result"]) == {"embeddings": 8, "scored": 4}
        finally:
            stop.set()
            await asyncio.wait_for(worker, timeout=3)

    asyncio.run(drain_valid_rebuild())
    assert {
        (r["backend"], r["model"])
        for r in rows("SELECT DISTINCT backend, model FROM embeddings")
    } == {("ollama", "qwen3-embedding:0.6b")}
    final_batches = {
        r["score_batch_id"] for r in rows("SELECT score_batch_id FROM candidates")
    }
    assert len(final_batches) == 1
    assert row(
        "SELECT embedding_backend, embedding_model, capture_status FROM scoring_batches WHERE id=?",
        (next(iter(final_batches)),),
    ) == {
        "embedding_backend": "ollama",
        "embedding_model": "qwen3-embedding:0.6b",
        "capture_status": "complete",
    }


def test_unhiding_unscored_siblings_and_saving_unscored_history_gate_rank_zero_and_queue_score_job(
    database, monkeypatch
):
    from afterword_engine import profiles
    from afterword_engine.quality import QUALITY_VERSION, reconcile_hidden_candidates

    profiles.initialize_auth()
    monkeypatch.setattr(settings, "embedding_backend", "local")
    monkeypatch.setattr(settings, "embedding_model", "hashing-768")
    model_local = _DeterministicModelEmbedder("local", "hashing-768", [0.85, 0.25, 0.15])
    monkeypatch.setattr(main_module, "get_embedder", lambda: model_local)
    monkeypatch.setattr(embeddings_module, "get_embedder", lambda: model_local)

    with transaction() as con:
        src_id = int(
            con.execute(
                "INSERT INTO sources(name,url,kind,enabled) VALUES('Lineage Feed','https://example.com/lin','rss',1) RETURNING id"
            ).fetchone()[0]
        )
        con.execute("DELETE FROM reads")
        con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source) "
            "VALUES('Piranesi','Susanna Clarke',5,'2025-01-10','manual')"
        )

    assert asyncio.run(score_all(embedder=model_local)) >= 1

    with transaction() as con:
        con.execute("DELETE FROM jobs")
        current_batch_id = str(
            con.execute(
                "SELECT id FROM scoring_batches WHERE capture_status='complete' ORDER BY id DESC LIMIT 1"
            ).fetchone()[0]
        )

        def _seed_book(
            title: str,
            author: str,
            *,
            status: str,
            score: float,
            batch_id: str | None,
            work_id: str,
            qscore: float = 0.90,
            flags: list[str] | None = None,
        ) -> int:
            cid = int(
                con.execute(
                    "INSERT INTO candidates(title,author,description,genres,source_id,status,score,explanation,score_batch_id,normalized_key) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?) RETURNING id",
                    (
                        title,
                        author,
                        f"Synopsis for {title}.",
                        json.dumps(["Speculative fiction"]),
                        src_id,
                        status,
                        score,
                        json.dumps(["Initial signal"] if score > 0 else []),
                        batch_id,
                        f"{title.lower()}|{author.lower()}|{status}",
                    ),
                ).fetchone()[0]
            )
            con.execute(
                "INSERT OR IGNORE INTO candidate_sources(candidate_id,source_id,source_url) VALUES(?,?,?)",
                (cid, src_id, f"https://example.com/lin/{cid}"),
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',quality_score=?,flags_json=?,"
                "provider='openlibrary',work_id=?,audit_version=? WHERE candidate_id=?",
                (qscore, json.dumps(flags or []), work_id, QUALITY_VERSION, cid),
            )
            return cid

        # Shortlist item with current lineage + unscored hidden sibling (score=0, no lineage).
        saved_winner_cid = _seed_book(
            "The Dispossessed",
            "Ursula K. Le Guin",
            status="saved",
            score=86.0,
            batch_id=current_batch_id,
            work_id="/works/OL59864W",
            qscore=0.88,
        )
        unscored_sibling_cid = _seed_book(
            "The Dispossessed (Anniversary Edition)",
            "Ursula K. Le Guin",
            status="hidden",
            score=0.0,
            batch_id=None,
            work_id="/works/OL59864W",
            qscore=0.95,
            flags=["shortlisted_overlap"],
        )

        # Unscored History books for single save, bulk save, and single restore+undo.
        unscored_hist_save = _seed_book(
            "Roadside Picnic",
            "Arkady Strugatsky",
            status="rejected",
            score=0.0,
            batch_id=None,
            work_id="/works/OL100001W",
        )
        unscored_hist_bulk_1 = _seed_book(
            "Embassytown",
            "China Mieville",
            status="rejected",
            score=0.0,
            batch_id=None,
            work_id="/works/OL100002W",
        )
        unscored_hist_bulk_2 = _seed_book(
            "Perdido Street Station",
            "China Mieville",
            status="maybe_later",
            score=0.0,
            batch_id=None,
            work_id="/works/OL100003W",
        )
        unscored_hist_restore = _seed_book(
            "anathem",
            "Neal Stephenson",
            status="rejected",
            score=0.0,
            batch_id=None,
            work_id="/works/OL100004W",
        )
        for cid, action in (
            (unscored_hist_save, "reject"),
            (unscored_hist_bulk_1, "reject"),
            (unscored_hist_bulk_2, "maybe_later"),
            (unscored_hist_restore, "reject"),
        ):
            con.execute(
                "INSERT INTO feedback(candidate_id,action,previous_status) VALUES(?,?,?)",
                (cid, action, "recommended"),
            )
        reconcile_hidden_candidates(con)

    client = TestClient(app, headers=authenticated_headers())

    # 1) Shortlist restore when higher-quality hidden sibling has score <= 0:
    #    unscored_sibling_cid wins deduplication as status='new' (NOT Rank 0.0 recommended) and queues 1 score job.
    restore_shortlist = client.post(
        f"/api/recommendations/{saved_winner_cid}/feedback",
        json={"action": "restore"},
    )
    assert restore_shortlist.status_code == 200
    assert row("SELECT status FROM candidates WHERE id=?", (unscored_sibling_cid,))["status"] == "new"
    assert (
        row("SELECT COUNT(*) AS count FROM jobs WHERE kind='score' AND status='queued'")["count"]
        == 1
    )
    discover_items = client.get("/api/recommendations?status=recommended").json()
    discover_ids = {item["id"] for item in discover_items}
    assert unscored_sibling_cid not in discover_ids
    assert all(float(item["score"]) > 0 for item in discover_items)

    # Clear queued job and test single History restore + undo on an unscored Passed book.
    with transaction() as con:
        con.execute("DELETE FROM jobs")
    restore_hist = client.post(
        f"/api/recommendations/{unscored_hist_restore}/feedback",
        json={"action": "restore"},
    )
    assert restore_hist.status_code == 200
    assert restore_hist.json()["status"] == "new"
    assert (
        row("SELECT COUNT(*) AS count FROM jobs WHERE kind='score' AND status='queued'")["count"]
        == 1
    )
    assert unscored_hist_restore not in {
        item["id"] for item in client.get("/api/recommendations?status=recommended").json()
    }
    undo_restore_hist = client.post(
        f"/api/recommendations/{unscored_hist_restore}/undo",
        json={"decision_id": restore_hist.json()["decision_id"]},
    )
    assert undo_restore_hist.status_code == 200
    assert undo_restore_hist.json()["status"] == "rejected"

    # 2) Single History save on an unscored book sets status='saved' and queues 1 score job.
    with transaction() as con:
        con.execute("DELETE FROM jobs")
    save_single = client.post(
        f"/api/recommendations/{unscored_hist_save}/feedback",
        json={"action": "save"},
    )
    assert save_single.status_code == 200
    assert save_single.json()["status"] == "saved"
    assert row("SELECT status FROM candidates WHERE id=?", (unscored_hist_save,))["status"] == "saved"
    assert (
        row("SELECT COUNT(*) AS count FROM jobs WHERE kind='score' AND status='queued'")["count"]
        == 1
    )

    # 3) Bulk History save on unscored books sets status='saved' and queues 1 deduplicated score job.
    with transaction() as con:
        con.execute("DELETE FROM jobs")
    save_bulk = client.post(
        "/api/recommendations/bulk-feedback",
        json={"ids": [unscored_hist_bulk_1, unscored_hist_bulk_2], "action": "save"},
    )
    assert save_bulk.status_code == 200
    assert save_bulk.json()["status"] == "saved"
    assert (
        row("SELECT COUNT(*) AS count FROM jobs WHERE kind='score' AND status='queued'")["count"]
        == 1
    )

    # 4) Single undo and bulk undo queue 1 deduplicated score job when an unhidden sibling lacks scoring lineage.
    save_again = client.post(
        f"/api/recommendations/{saved_winner_cid}/feedback",
        json={"action": "save"},
    )
    assert save_again.status_code == 200
    assert row("SELECT status FROM candidates WHERE id=?", (unscored_sibling_cid,))["status"] == "hidden"
    with transaction() as con:
        con.execute("DELETE FROM jobs")
    undo_save = client.post(
        f"/api/recommendations/{saved_winner_cid}/undo",
        json={"decision_id": save_again.json()["decision_id"]},
    )
    assert undo_save.status_code == 200
    assert row("SELECT status FROM candidates WHERE id=?", (unscored_sibling_cid,))["status"] == "new"
    assert (
        row("SELECT COUNT(*) AS count FROM jobs WHERE kind='score' AND status='queued'")["count"]
        == 1
    )

    save_bulk_winner = client.post(
        "/api/recommendations/bulk-feedback",
        json={"ids": [saved_winner_cid], "action": "save"},
    )
    assert save_bulk_winner.status_code == 200
    with transaction() as con:
        con.execute("DELETE FROM jobs")
    bulk_undo_res = client.post(
        "/api/recommendations/bulk-undo",
        json={"decisions": save_bulk_winner.json()["decisions"]},
    )
    assert bulk_undo_res.status_code == 200
    assert row("SELECT status FROM candidates WHERE id=?", (unscored_sibling_cid,))["status"] == "new"
    assert (
        row("SELECT COUNT(*) AS count FROM jobs WHERE kind='score' AND status='queued'")["count"]
        == 1
    )

    # 5) Once score_all finishes, unscored_sibling_cid promotes to recommended and saved History items gain scores.
    assert asyncio.run(score_all(embedder=model_local)) >= 4
    assert (
        row("SELECT status FROM candidates WHERE id=?", (unscored_sibling_cid,))["status"]
        == "recommended"
    )
    assert float(row("SELECT score FROM candidates WHERE id=?", (unscored_sibling_cid,))["score"]) > 0
    for saved_cid in (unscored_hist_save, unscored_hist_bulk_1, unscored_hist_bulk_2):
        saved_row = row(
            "SELECT status, score, score_batch_id FROM candidates WHERE id=?",
            (saved_cid,),
        )
        assert saved_row["status"] == "saved"
        assert float(saved_row["score"]) > 0
        assert saved_row["score_batch_id"]
