import copy
import hashlib
import json
from pathlib import Path
import sqlite3
from datetime import UTC, datetime
import zlib

import numpy as np
import pytest

from afterword_engine.config import settings
from afterword_engine.database import connect, initialize, transaction
from afterword_engine.decision_evidence import (
    EVIDENCE_SCHEMA_VERSION,
    archive_served_exposures,
    build_decision_evidence,
    load_decision_evidence,
    persist_run_evidence,
    purge_recommendation_evidence,
    replay_decision_evidence,
    verify_decision_evidence_replay,
)
import afterword_engine.decision_evidence as decision_evidence_module
from afterword_engine.embeddings import content_hash, vector_blob
from afterword_engine.learning import create_recommendation_run, record_event_in_connection
from afterword_engine.scoring import document
from afterword_engine.interaction_personalization import personalize_recommendations
from afterword_engine.discovery_slate import diversify_discovery_slate
from afterword_engine.main import tracked_recommendations


@pytest.fixture()
def database(tmp_path: Path):
    settings.db = str(tmp_path / "decision-evidence.db")
    initialize()
    return settings.db


def _candidate(con, title, author, *, score=71.2):
    source_id = con.execute("SELECT id FROM sources WHERE is_default=1 LIMIT 1").fetchone()[0]
    candidate_id = con.execute(
        "INSERT INTO candidates(title,author,description,genres,score,status,source_id,normalized_key) "
        "VALUES(?,?,?,?,?,'recommended',?,?)",
        (title, author, f"A captured description for {title}.", json.dumps(["Science fiction"]), score, source_id, f"{title}-{author}"),
    ).lastrowid
    con.execute(
        "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.82,"
        "metadata_confidence=0.68 WHERE candidate_id=?",
        (candidate_id,),
    )
    return {
        "id": candidate_id,
        "title": title,
        "author": author,
        "description": f"A captured description for {title}.",
        "genres": ["Science fiction"],
        "score": score,
        "explanation": ["From the default source"],
        "status": "recommended",
        "source_id": source_id,
        "source_name": "Default feed",
        "source_weight": 0.5,
        "catalog_confidence": 0.82,
        "quality_score": 0.82,
        "quality_status": "accepted",
        "metadata_confidence": 0.68,
        "release_date": "2026-11-01",
        "date_kind": "day",
    }


def _build(con, pool, events, vectors, **context):
    return build_decision_evidence(
        con,
        base_pool=pool,
        personalized_pool=pool,
        final_pool=pool,
        interaction_events=events,
        cached_vectors=vectors,
        ranking_metadata={
            "mode": "confidence_gated_live",
            "scope": "installation",
            "applied": True,
            "adjusted_candidates": 1,
            "secret": "must-not-be-captured",
        },
        discovery_slate_metadata={
            "policy_version": "discovery-slate-v1",
            "applied": False,
            "reason": "no_qualifying_swaps",
        },
        request_context={
            "status": "recommended",
            "limit": 24,
            "offset": 0,
            "ranking_at": "2026-10-02T19:37:00-07:00",
            "exploration_enabled": False,
            "exploration_epsilon": 0.0,
            "exploration_stable_top_k": 8,
            "build_id": "test-build-127",
            "session_id": "must-not-be-captured",
            "embedding_api_key": "must-not-be-captured",
            "general_setting": "must-not-be-captured",
            **context,
        },
    )


def _set_embeddings(con, candidates, vectors):
    con.execute("UPDATE settings SET value='local' WHERE key='embedding_backend'")
    con.execute("UPDATE settings SET value='hashing-768' WHERE key='embedding_model'")
    for candidate in candidates:
        candidate_id = int(candidate["id"])
        vector = np.asarray(vectors[candidate_id], dtype=np.float32)
        con.execute(
            "INSERT INTO embeddings(entity_type,entity_id,backend,model,vector,dimensions,content_hash) "
            "VALUES('candidate',?,'local','hashing-768',?,?,?)",
            (
                candidate_id,
                vector_blob(vector),
                int(vector.size),
                content_hash(document(candidate)),
            ),
        )


def test_decision_snapshot_replays_online_inputs_and_survives_catalog_cleanup(database):
    vector = np.asarray([0.25, -0.5, 0.75], dtype=np.float32)
    with transaction() as con:
        candidate = _candidate(con, "After the Blue Moon", "R. Example")
        _set_embeddings(con, [candidate], {candidate["id"]: vector})
        evidence = _build(
            con,
            [candidate],
            [
                {
                    "id": 901,
                    "candidate_id": candidate["id"],
                    "event_type": "save",
                    "value": None,
                    "occurred_at": "2026-10-01T12:00:00+00:00",
                    "title": candidate["title"],
                    "author": candidate["author"],
                    "genres": json.dumps(candidate["genres"]),
                    "description": candidate["description"],
                    "metadata": {"session_id": "private-event-metadata"},
                }
            ],
            {candidate["id"]: vector},
        )

    assert evidence["capture_status"] == "complete"
    assert evidence["base_score_provenance"]["derivation_status"] == "unknown"
    assert evidence["policy"]["build_id"] == "test-build-127"
    assert evidence["request_context"]["ranking_at"] == "2026-10-02T19:37:00-07:00"
    assert evidence["request_context"]["exploration_enabled"] is False
    assert "session_id" not in evidence["request_context"]
    assert "embedding_api_key" not in evidence["request_context"]
    assert evidence["policy"]["ranking"] == {
        "mode": "confidence_gated_live",
        "scope": "installation",
        "applied": True,
        "adjusted_candidates": 1,
    }
    artifact = evidence["_vector_artifacts"][0]
    assert artifact["source_content_hash"] == content_hash(document(candidate))
    assert artifact["source_hash_status"] == "cache_match"
    assert artifact["vector_bytes"] == vector.astype("<f4").tobytes()
    assert b"must-not-be-captured" not in json.dumps(
        {key: value for key, value in evidence.items() if not key.startswith("_")}
    ).encode()

    run_id = create_recommendation_run([candidate], decision_evidence=evidence)
    with transaction() as con:
        record_event_in_connection(
            con,
            event_key="visible-evidence-001",
            candidate_id=candidate["id"],
            event_type="visible",
            run_id=run_id,
            occurred_at="2026-10-02T19:38:00-07:00",
        )
        record_event_in_connection(
            con,
            event_key="save-evidence-001",
            candidate_id=candidate["id"],
            event_type="save",
            run_id=run_id,
            label=1.0,
            label_kind="explicit_feedback",
            confidence=0.8,
        )
        logical_budget = (
            con.execute(
                "SELECT COALESCE(SUM(length(payload)),0) total "
                "FROM recommendation_run_evidence WHERE payload IS NOT NULL"
            ).fetchone()["total"]
            + con.execute(
                "SELECT COALESCE(SUM(length(vector)),0) total "
                "FROM recommendation_evidence_vectors"
            ).fetchone()["total"]
            + 96 * con.execute(
                "SELECT COUNT(*) count FROM recommendation_run_evidence_vectors"
            ).fetchone()["count"]
            + con.execute(
                "SELECT COALESCE(SUM(72+length(identity_hash)),0) total "
                "FROM recommendation_run_evidence_candidates"
            ).fetchone()["total"]
            + con.execute(
                "SELECT COALESCE(SUM(160+length(CAST(candidate_snapshot_json AS BLOB))),0) total "
                "FROM recommendation_evidence_exposures"
            ).fetchone()["total"]
            + con.execute(
                "SELECT COALESCE(SUM(128+length(CAST(event_key AS BLOB)) "
                "+length(CAST(event_type AS BLOB))+length(CAST(source AS BLOB)) "
                "+length(CAST(occurred_at AS BLOB))),0) total "
                "FROM recommendation_evidence_events"
            ).fetchone()["total"]
            + con.execute(
                "SELECT COALESCE(SUM(192+length(CAST(event_key AS BLOB)) "
                "+length(CAST(label_kind AS BLOB))+length(CAST(presented_at AS BLOB)) "
                "+length(CAST(attributed_at AS BLOB)) "
                "+COALESCE(length(CAST(visible_at AS BLOB)),0)),0) total "
                "FROM recommendation_evidence_outcomes"
            ).fetchone()["total"]
        )
        assert con.execute(
            "SELECT used_bytes FROM recommendation_evidence_budget WHERE id=1"
        ).fetchone()["used_bytes"] == logical_budget
        before = con.execute(
            "SELECT used_bytes FROM recommendation_evidence_budget WHERE id=1"
        ).fetchone()["used_bytes"]
        con.execute("DELETE FROM candidates WHERE id=?", (candidate["id"],))
        after = con.execute(
            "SELECT used_bytes FROM recommendation_evidence_budget WHERE id=1"
        ).fetchone()["used_bytes"]

    assert after == before
    with connect() as con:
        loaded = load_decision_evidence(con, run_id)
        assert loaded["capture_status"] == "complete"
        assert loaded["decision"]["pools"]["base"][0]["title"] == "After the Blue Moon"
        assert loaded["decision"]["base_score_provenance"]["derivation_status"] == "unknown"
        assert len(loaded["served_exposures"]) == 1
        assert loaded["served_exposures"][0]["candidate_id"] == candidate["id"]
        assert loaded["served_exposures"][0]["snapshot_status"] == "complete"
        assert [event["event_type"] for event in loaded["events"]] == ["visible", "save"]
        assert loaded["outcomes"][0]["rank"] == 1
        assert loaded["outcomes"][0]["label"] == 1.0
        stored_vector = loaded["decision"]["vectors"][0]
        assert stored_vector["dimensions"] == 3
        assert np.frombuffer(stored_vector["vector_bytes"], dtype="<f4").tolist() == vector.tolist()
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            con.execute(
                "UPDATE recommendation_run_evidence SET reason='rewritten' WHERE run_id=?",
                (run_id,),
            )
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            con.execute(
                "UPDATE recommendation_evidence_exposures SET score=0 WHERE run_id=?",
                (run_id,),
            )
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            con.execute(
                "UPDATE recommendation_evidence_events SET event_type='reject' WHERE run_id=?",
                (run_id,),
            )
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            con.execute(
                "UPDATE recommendation_evidence_outcomes SET label=0 WHERE run_id=?",
                (run_id,),
            )
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            con.execute(
                "UPDATE recommendation_evidence_vectors SET model='changed'"
            )


def test_privacy_purge_removes_entire_run_and_unreferenced_artifacts(database):
    shared_vector = np.asarray([1.0, 0.0], dtype=np.float32)
    with transaction() as con:
        first = _candidate(con, "First Book", "A. Author")
        second = _candidate(con, "Second Book", "B. Author")
        _set_embeddings(con, [first, second], {first["id"]: shared_vector, second["id"]: shared_vector})
        evidence_first = _build(con, [first, second], [], {first["id"]: shared_vector, second["id"]: shared_vector})
        evidence_second = _build(con, [second], [], {second["id"]: shared_vector})
    run_first = create_recommendation_run([first, second], decision_evidence=evidence_first)
    run_second = create_recommendation_run([second], decision_evidence=evidence_second)

    with transaction() as con:
        record_event_in_connection(
            con,
            event_key="purge-save-event-001",
            candidate_id=first["id"],
            event_type="save",
            run_id=run_first,
            label=1.0,
            label_kind="explicit_feedback",
            confidence=1.0,
        )
        shared_artifact = con.execute(
            "SELECT artifact_hash FROM recommendation_evidence_vectors LIMIT 1"
        ).fetchone()["artifact_hash"]
        removed = purge_recommendation_evidence(con, candidate_ids=[first["id"]])
        assert removed["runs_removed"] == 1
        assert con.execute(
            "SELECT 1 FROM recommendation_run_evidence WHERE run_id=?", (run_first,)
        ).fetchone() is None
        assert con.execute(
            "SELECT 1 FROM recommendation_run_evidence WHERE run_id=?", (run_second,)
        ).fetchone() is not None
        assert con.execute(
            "SELECT COUNT(*) FROM recommendation_evidence_events WHERE run_id=?", (run_first,)
        ).fetchone()[0] == 0
        assert con.execute(
            "SELECT COUNT(*) FROM recommendation_evidence_outcomes WHERE run_id=?", (run_first,)
        ).fetchone()[0] == 0
        assert con.execute(
            "SELECT COUNT(*) FROM recommendation_evidence_exposures WHERE run_id=?", (run_first,)
        ).fetchone()[0] == 0
        assert con.execute(
            "SELECT 1 FROM recommendation_evidence_vectors WHERE artifact_hash=?", (shared_artifact,)
        ).fetchone() is not None

    with transaction() as con:
        removed = purge_recommendation_evidence(con, run_ids=[run_second])
        assert removed["runs_removed"] == 1
        assert con.execute("SELECT COUNT(*) FROM recommendation_evidence_vectors").fetchone()[0] == 0
        assert con.execute("SELECT used_bytes FROM recommendation_evidence_budget WHERE id=1").fetchone()[0] == 0


def test_run_quota_counts_shared_vector_bytes_once(database, monkeypatch):
    shared_vector = np.asarray([0.25, -0.5, 0.75], dtype=np.float32)
    with transaction() as con:
        first = _candidate(con, "Shared Vector First", "E. Author")
        second = _candidate(con, "Shared Vector Second", "F. Author")
        vectors = {first["id"]: shared_vector, second["id"]: shared_vector}
        _set_embeddings(con, [first, second], vectors)
        evidence = _build(con, [first, second], [], vectors)

        artifacts = evidence["_vector_artifacts"]
        manifest = []
        unique_bytes = {}
        for artifact in artifacts:
            raw = artifact["vector_bytes"]
            spec = decision_evidence_module._canonical_json(
                {
                    "backend": artifact["backend"],
                    "model": artifact["model"],
                    "dimensions": artifact["dimensions"],
                    "encoding": "float32-le",
                }
            )
            artifact_hash = hashlib.sha256(spec + b"\0" + raw).hexdigest()
            unique_bytes[artifact_hash] = len(raw)
            manifest.append(
                {
                    "entity_type": artifact["entity_type"],
                    "entity_id": artifact["entity_id"],
                    "backend": artifact["backend"],
                    "model": artifact["model"],
                    "dimensions": artifact["dimensions"],
                    "encoding": "float32-le",
                    "source_content_hash": artifact["source_content_hash"],
                    "artifact_hash": artifact_hash,
                    "vector_sha256": hashlib.sha256(raw).hexdigest(),
                }
            )
        payload = {
            key: value
            for key, value in evidence.items()
            if not key.startswith("_") and key != "vectors"
        }
        payload["vectors"] = manifest
        packed = zlib.compress(decision_evidence_module._canonical_json(payload), level=1)
        identities = evidence["_candidate_identities"]
        references = 96 * len(artifacts) + sum(
            72 + len(str(item["identity_hash"]).encode("utf-8"))
            for item in identities
        )
        exact_budget = len(packed) + sum(unique_bytes.values()) + references
        monkeypatch.setattr(
            decision_evidence_module, "MAX_STORED_EVIDENCE_BYTES", exact_budget
        )
        run_id = "shared-vector-quota-run"
        con.execute(
            "INSERT INTO recommendation_runs(id,policy,policy_version,candidate_count) "
            "VALUES(?,?,?,?)",
            (run_id, "fixture", "fixture-v1", 2),
        )
        assert persist_run_evidence(con, run_id=run_id, evidence=evidence) == "complete"
        assert con.execute(
            "SELECT COUNT(*) FROM recommendation_evidence_vectors"
        ).fetchone()[0] == 1
        assert con.execute(
            "SELECT used_bytes FROM recommendation_evidence_budget WHERE id=1"
        ).fetchone()[0] == exact_budget


def test_actual_vector_and_text_hash_are_retained_when_cache_row_is_stale(database):
    vector = np.asarray([0.125, -0.25, 0.5], dtype=np.float32)
    with transaction() as con:
        candidate = _candidate(con, "Stale Cache Book", "D. Author")
        con.execute("UPDATE settings SET value='local' WHERE key='embedding_backend'")
        con.execute("UPDATE settings SET value='hashing-768' WHERE key='embedding_model'")
        con.execute(
            "INSERT INTO embeddings(entity_type,entity_id,backend,model,vector,dimensions,content_hash) "
            "VALUES('candidate',?,'local','hashing-768',?,?,?)",
            (candidate["id"], vector_blob(vector), int(vector.size), "stale-cache-hash"),
        )
        evidence = _build(con, [candidate], [], {candidate["id"]: vector})

    artifact = evidence["_vector_artifacts"][0]
    assert artifact["source_content_hash"] == content_hash(document(candidate))
    assert artifact["stored_cache_content_hash"] == "stale-cache-hash"
    assert artifact["source_hash_status"] == "cache_mismatch"
    assert artifact["vector_bytes"] == vector.astype("<f4").tobytes()

    run_id = create_recommendation_run([candidate], decision_evidence=evidence)
    with connect() as con:
        stored = load_decision_evidence(con, run_id)["decision"]["vectors"][0]
    assert stored["source_content_hash"] == content_hash(document(candidate))
    assert np.frombuffer(stored["vector_bytes"], dtype="<f4").tolist() == vector.tolist()


def test_capture_caps_and_storage_quota_fail_open_with_explicit_incomplete_marker(database):
    with transaction() as con:
        candidate = _candidate(con, "Bounded Book", "C. Author")
        too_many = _build(con, [{}] * 5_001, [], {})
        complete = _build(con, [candidate], [], {})
    assert too_many["capture_status"] == "incomplete"
    assert too_many["reason"] == "pool_limit_exceeded"

    run_id = create_recommendation_run([candidate], decision_evidence=too_many)
    with connect() as con:
        loaded = load_decision_evidence(con, run_id)
        assert loaded["capture_status"] == "incomplete"
        assert loaded["reason"] == "pool_limit_exceeded"

    with transaction() as con:
        con.execute(
            "UPDATE recommendation_evidence_budget SET used_bytes=? WHERE id=1",
            (2 * 1024 * 1024 * 1024,),
        )
        candidate = dict(candidate)
        candidate["id"] = int(candidate["id"])
    quota_run = create_recommendation_run([candidate], decision_evidence=complete)
    with connect() as con:
        loaded = load_decision_evidence(con, quota_run)
        assert loaded["capture_status"] == "incomplete"
        assert loaded["reason"] == "storage_quota_exceeded"


def test_capture_checks_quota_before_building_snapshots(database, monkeypatch):
    with transaction() as con:
        candidate = _candidate(con, "Quota Book", "C. Author")
        con.execute(
            "UPDATE recommendation_evidence_budget SET used_bytes=? WHERE id=1",
            (decision_evidence_module.MAX_STORED_EVIDENCE_BYTES - 99,),
        )
        decision_evidence_module.set_evidence_rotation_enabled(False, con)
        with monkeypatch.context() as patch:
            def unexpected_snapshot(*args, **kwargs):
                pytest.fail("Replay capture attempted to build a snapshot at quota")

            patch.setattr(decision_evidence_module, "_snapshot", unexpected_snapshot)
            evidence = _build(con, [candidate], [], {})
        assert evidence["capture_status"] == "incomplete"
        assert evidence["reason"] == "storage_quota_exceeded"

        decision_evidence_module.set_evidence_rotation_enabled(True, con)
        assert _build(con, [candidate], [], {})["capture_status"] == "complete"


@pytest.mark.parametrize(
    "status,limit,offset",
    [(None, 2, 1), ("recommended", 2, 1)],
    ids=["all-visible-page", "recommended-page"],
)
def test_full_serving_replay_matches_two_request_contexts(database, status, limit, offset):
    previous_exploration = settings.exploration_enabled
    settings.exploration_enabled = False
    try:
        with transaction() as con:
            con.execute("UPDATE candidates SET status='excluded'")
            visible = [
                _candidate(con, "Replay One", "A. Author", score=81.2),
                _candidate(con, "Replay Two", "B. Author", score=79.8),
                _candidate(con, "Replay Three", "C. Author", score=79.8),
                _candidate(con, "Replay Saved", "D. Author", score=20.0),
            ]
            con.execute(
                "UPDATE candidates SET status='saved' WHERE id=?", (visible[-1]["id"],)
            )
            vectors = {
                int(item["id"]): np.asarray([index + 1, 2, 1], dtype=np.float32)
                for index, item in enumerate(visible)
            }
            _set_embeddings(con, visible, vectors)

        with connect() as con:
            served, run_id = tracked_recommendations(
                status=status, limit=limit, offset=offset, connection=con
            )
        with connect() as con:
            record = load_decision_evidence(con, run_id)

        assert record["capture_status"] == "complete"
        decision = record["decision"]
        assert decision["base_score_provenance"]["derivation_status"] == "unknown"
        assert decision["request_context"]["ranking_at"]
        assert decision["request_context"]["exploration_enabled"] is False
        assert {
            "main.py",
            "scoring.py",
            "ranking.py",
            "interaction_personalization.py",
            "discovery_slate.py",
            "exploration.py",
        }.issubset(decision["policy"]["source_hashes"])
        vector_map = {
            int(item["entity_id"]): np.frombuffer(item["vector_bytes"], dtype="<f4")
            for item in decision["vectors"]
        }
        ranking_at = datetime.fromisoformat(decision["request_context"]["ranking_at"])
        replayed_personalized, _ = personalize_recommendations(
            decision["pools"]["base"],
            decision["interaction_profile"],
            now=ranking_at,
            interaction_vectors=vector_map,
            candidate_vectors=vector_map,
        )
        assert [item["id"] for item in replayed_personalized] == [
            item["id"] for item in decision["pools"]["personalized"]
        ]
        assert [item["score"] for item in replayed_personalized] == [
            item["score"] for item in decision["pools"]["personalized"]
        ]
        replayed_recommended = [
            item for item in replayed_personalized if item.get("status") == "recommended"
        ]
        replayed_diversified, _ = diversify_discovery_slate(
            replayed_recommended, vector_map
        )
        replayed_final = replayed_diversified + [
            item for item in replayed_personalized if item.get("status") != "recommended"
        ]
        assert [item["id"] for item in replayed_final] == [
            item["id"] for item in decision["pools"]["final"]
        ]
        assert [item["score"] for item in replayed_final] == [
            item["score"] for item in decision["pools"]["final"]
        ]

        replayed_served = replayed_final[offset : offset + limit]
        assert [item["id"] for item in replayed_served] == [
            item["id"] for item in served
        ]
        assert [item["score"] for item in replayed_served] == [
            item["score"] for item in served
        ]
        assert [item["candidate_id"] for item in record["served_exposures"]] == [
            item["id"] for item in served
        ]
    finally:
        settings.exploration_enabled = previous_exploration


def test_purge_read_ids_expands_two_part_three_part_and_manual_read_keys(database):
    vec = np.asarray([0.5, 0.25, -0.5], dtype=np.float32)
    with transaction() as con:
        cand_a = _candidate(con, "Purge Read Alpha", "A. Writer")
        cand_b = _candidate(con, "Purge Read Beta", "B. Writer")
        cand_c = _candidate(con, "Purge Read Gamma", "C. Writer")
        cand_keep = _candidate(con, "Purge Read Keep", "D. Writer")
        all_cands = [cand_a, cand_b, cand_c, cand_keep]
        vec_map = {item["id"]: vec for item in all_cands}
        _set_embeddings(con, all_cands, vec_map)
        ev_a = _build(con, [cand_a], [], {cand_a["id"]: vec})
        ev_b = _build(con, [cand_b], [], {cand_b["id"]: vec})
        ev_c = _build(con, [cand_c], [], {cand_c["id"]: vec})
        ev_keep = _build(con, [cand_keep], [], {cand_keep["id"]: vec})
        read_id = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) "
                "VALUES('Purge Read Alpha','A. Writer',5,'2025-06-01','goodreads_csv')"
            ).lastrowid
        )
        other_read_id = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) "
                "VALUES('Purge Read Keep','D. Writer',4,'2025-06-01','goodreads_csv')"
            ).lastrowid
        )

    run_a = create_recommendation_run([cand_a], decision_evidence=ev_a)
    run_b = create_recommendation_run([cand_b], decision_evidence=ev_b)
    run_c = create_recommendation_run([cand_c], decision_evidence=ev_c)
    run_keep = create_recommendation_run([cand_keep], decision_evidence=ev_keep)

    two_part_key = f"read:{read_id:08d}"
    three_part_key = f"read:{read_id:08d}:{cand_b['id']}"
    manual_key = f"manual-read:{cand_c['id']}:{read_id:08d}"
    keep_key = f"read:{other_read_id:08d}"

    with transaction() as con:
        for key, cand, run, rid in (
            (two_part_key, cand_a, run_a, read_id),
            (three_part_key, cand_b, run_b, read_id),
            (manual_key, cand_c, run_c, read_id),
            (keep_key, cand_keep, run_keep, other_read_id),
        ):
            record_event_in_connection(
                con,
                event_key=key,
                candidate_id=cand["id"],
                event_type="read",
                run_id=run,
                value=5.0,
                source="read_import",
                label=1.0,
                label_kind="rating_positive",
                confidence=1.0,
                read_id=rid,
            )

        removed = purge_recommendation_evidence(con, read_ids=[read_id])
        assert removed["runs_removed"] == 3
        for purged_run in (run_a, run_b, run_c):
            assert (
                con.execute(
                    "SELECT 1 FROM recommendation_runs WHERE id=?", (purged_run,)
                ).fetchone()
                is None
            )
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_runs WHERE id=?", (run_keep,)
            ).fetchone()
            is not None
        )
        for table in (
            "recommendation_events",
            "recommendation_evidence_events",
            "recommendation_evidence_outcomes",
        ):
            assert (
                con.execute(
                    f"SELECT COUNT(*) FROM {table} WHERE event_key IN (?,?,?)",
                    (two_part_key, three_part_key, manual_key),
                ).fetchone()[0]
                == 0
            )
            assert (
                con.execute(
                    f"SELECT COUNT(*) FROM {table} WHERE event_key=?",
                    (keep_key,),
                ).fetchone()[0]
                == 1
            )


def test_purge_orphan_sweep_is_scoped_to_purged_runs(database):
    vec = np.asarray([0.3, -0.4, 0.8], dtype=np.float32)
    with transaction() as con:
        first = _candidate(con, "Scoped Purge First", "E. Writer")
        second = _candidate(con, "Scoped Purge Second", "F. Writer")
        unrelated = _candidate(con, "Scoped Purge Unrelated", "G. Writer")
        _set_embeddings(
            con,
            [first, second, unrelated],
            {first["id"]: vec, second["id"]: vec, unrelated["id"]: vec},
        )
        ev_first = _build(con, [first, second], [], {first["id"]: vec, second["id"]: vec})
        ev_second = _build(con, [second], [], {second["id"]: vec})

    run_first = create_recommendation_run([first, second], decision_evidence=ev_first)
    run_second = create_recommendation_run([second], decision_evidence=ev_second)

    key_purged = "scoped-read:00000001"
    key_shared = "scoped-read:00000002"
    key_unrelated_orphan = "unrelated-orphan:00000099"

    with transaction() as con:
        # key_purged belongs only to run_first, then gets an unlinked retraction revision.
        record_event_in_connection(
            con,
            event_key=key_purged,
            candidate_id=first["id"],
            event_type="read",
            run_id=run_first,
            value=5.0,
            source="read_import",
            label=1.0,
            label_kind="rating_positive",
            confidence=1.0,
        )
        record_event_in_connection(
            con,
            event_key=key_purged,
            candidate_id=first["id"],
            event_type="read",
            run_id=None,
            value=5.0,
            source="read_import",
            clear_read_outcome=True,
        )

        # key_shared spans run_first and run_second, then gets an unlinked retraction revision.
        record_event_in_connection(
            con,
            event_key=key_shared,
            candidate_id=second["id"],
            event_type="read",
            run_id=run_first,
            value=4.0,
            source="read_import",
            label=1.0,
            label_kind="rating_positive",
            confidence=1.0,
        )
        record_event_in_connection(
            con,
            event_key=key_shared,
            candidate_id=second["id"],
            event_type="read",
            run_id=run_second,
            value=5.0,
            source="read_import",
            label=1.0,
            label_kind="rating_positive",
            confidence=1.0,
        )
        record_event_in_connection(
            con,
            event_key=key_shared,
            candidate_id=second["id"],
            event_type="read",
            run_id=None,
            value=5.0,
            source="read_import",
            clear_read_outcome=True,
        )

        # Unrelated run-less evidence event with no run_id IS NOT NULL sibling anywhere.
        con.execute(
            "INSERT INTO recommendation_evidence_events("
            "event_key,revision,run_id,candidate_id,event_type,value,source,occurred_at) "
            "VALUES(?,1,NULL,?,'restore',NULL,'ui_undo','2025-06-02T00:00:00+00:00')",
            (key_unrelated_orphan, unrelated["id"]),
        )

        removed = purge_recommendation_evidence(con, run_ids=[run_first])
        assert removed["runs_removed"] == 1

        # key_purged's unlinked revision is cleaned up with run_first.
        assert (
            con.execute(
                "SELECT COUNT(*) FROM recommendation_evidence_events WHERE event_key=?",
                (key_purged,),
            ).fetchone()[0]
            == 0
        )
        # key_shared still has run_second, so both its run_second revision and unlinked retraction remain.
        assert (
            con.execute(
                "SELECT COUNT(*) FROM recommendation_evidence_events WHERE event_key=?",
                (key_shared,),
            ).fetchone()[0]
            == 2
        )
        loaded_second = load_decision_evidence(con, run_second)
        assert loaded_second["outcomes"] == []
        assert [
            (item["event_key"], item["revision"])
            for item in loaded_second["events"]
        ] == [(key_shared, 2), (key_shared, 3)]
        # Unrelated run-less evidence row is untouched because the sweep is scoped to run_first's keys.
        assert (
            con.execute(
                "SELECT COUNT(*) FROM recommendation_evidence_events WHERE event_key=?",
                (key_unrelated_orphan,),
            ).fetchone()[0]
            == 1
        )

        # Purging run_second now cleans up key_shared's unlinked revision while still preserving key_unrelated_orphan.
        removed_second = purge_recommendation_evidence(con, run_ids=[run_second])
        assert removed_second["runs_removed"] == 1
        assert (
            con.execute(
                "SELECT COUNT(*) FROM recommendation_evidence_events WHERE event_key=?",
                (key_shared,),
            ).fetchone()[0]
            == 0
        )
        assert (
            con.execute(
                "SELECT COUNT(*) FROM recommendation_evidence_events WHERE event_key=?",
                (key_unrelated_orphan,),
            ).fetchone()[0]
            == 1
        )


def test_purge_read_ids_matches_all_four_key_patterns_batching_and_preserve_runs(
    database,
):
    vec = np.asarray([0.4, 0.3, -0.5], dtype=np.float32)
    with transaction() as con:
        cand_two = _candidate(con, "Four Key Two-Part", "A. Author")
        cand_three = _candidate(con, "Four Key Three-Part", "B. Author")
        cand_manual = _candidate(con, "Four Key Manual", "C. Author")
        cand_attr = _candidate(con, "Four Key Attribution", "D. Author")
        cand_keep = _candidate(con, "Four Key Keep Read", "E. Author")
        cand_fb = _candidate(con, "Four Key Keep Feedback", "F. Author")
        cand_full_two = _candidate(con, "Full Purge Two-Part", "G. Author")
        cand_full_three = _candidate(con, "Full Purge Three-Part", "H. Author")
        cand_full_manual = _candidate(con, "Full Purge Manual", "I. Author")
        cand_full_attr = _candidate(con, "Full Purge Attribution", "J. Author")

        shared_cands = [cand_two, cand_three, cand_manual, cand_attr, cand_keep, cand_fb]
        full_cands = [cand_full_two, cand_full_three, cand_full_manual, cand_full_attr]
        all_cands = [*shared_cands, *full_cands]
        vec_map = {item["id"]: vec for item in all_cands}
        _set_embeddings(con, all_cands, vec_map)

        ev_shared = _build(con, shared_cands, [], {item["id"]: vec for item in shared_cands})
        ev_full_two = _build(con, [cand_full_two], [], {cand_full_two["id"]: vec})
        ev_full_three = _build(con, [cand_full_three], [], {cand_full_three["id"]: vec})
        ev_full_manual = _build(con, [cand_full_manual], [], {cand_full_manual["id"]: vec})
        ev_full_attr = _build(con, [cand_full_attr], [], {cand_full_attr["id"]: vec})

        target_read_id = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) "
                "VALUES('Target Purge Book','A. Author',5,'2025-06-01','demo')"
            ).lastrowid
        )
        full_read_id = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) "
                "VALUES('Full Purge Book','G. Author',5,'2025-06-01','goodreads_csv')"
            ).lastrowid
        )
        keep_read_id = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) "
                "VALUES('Keep Real Book','E. Author',4,'2025-06-01','goodreads_csv')"
            ).lastrowid
        )
        padding_read_ids = [
            int(
                con.execute(
                    "INSERT INTO reads(title,author,rating,read_at,source) "
                    "VALUES(?,?,4,'2025-06-01','demo')",
                    (f"Batch Padding {idx}", "P. Author"),
                ).lastrowid
            )
            for idx in range(120)
        ]

    run_shared = create_recommendation_run(shared_cands, decision_evidence=ev_shared)
    run_full_two = create_recommendation_run([cand_full_two], decision_evidence=ev_full_two)
    run_full_three = create_recommendation_run([cand_full_three], decision_evidence=ev_full_three)
    run_full_manual = create_recommendation_run([cand_full_manual], decision_evidence=ev_full_manual)
    run_full_attr = create_recommendation_run([cand_full_attr], decision_evidence=ev_full_attr)

    shared_keys = (
        f"read:{target_read_id:08d}",
        f"read:{target_read_id:08d}:{cand_three['id']}",
        f"manual-read:{cand_manual['id']}:{target_read_id:08d}",
        f"attribution:read:{target_read_id:08d}:{cand_attr['id']}",
    )
    keep_read_key = f"read:{keep_read_id:08d}"
    keep_feedback_key = f"feedback:keep-{cand_fb['id']}"

    full_keys = (
        f"read:{full_read_id:08d}",
        f"read:{full_read_id:08d}:{cand_full_three['id']}",
        f"manual-read:{cand_full_manual['id']}:{full_read_id:08d}",
        f"attribution:read:{full_read_id:08d}:{cand_full_attr['id']}",
    )

    with transaction() as con:
        for key, cand in zip(
            shared_keys,
            (cand_two, cand_three, cand_manual, cand_attr),
            strict=True,
        ):
            record_event_in_connection(
                con,
                event_key=key,
                candidate_id=cand["id"],
                event_type="read",
                run_id=run_shared,
                value=5.0,
                source="read_import",
                label=1.0,
                label_kind="rating_positive",
                confidence=1.0,
                read_id=target_read_id,
            )
        # Also append an unlinked retraction revision on one of the target read keys.
        record_event_in_connection(
            con,
            event_key=shared_keys[0],
            candidate_id=cand_two["id"],
            event_type="read",
            run_id=None,
            value=5.0,
            source="read_import",
            clear_read_outcome=True,
        )
        record_event_in_connection(
            con,
            event_key=keep_read_key,
            candidate_id=cand_keep["id"],
            event_type="read",
            run_id=run_shared,
            value=4.0,
            source="read_import",
            label=1.0,
            label_kind="rating_positive",
            confidence=1.0,
            read_id=keep_read_id,
        )
        record_event_in_connection(
            con,
            event_key=keep_feedback_key,
            candidate_id=cand_fb["id"],
            event_type="save",
            run_id=run_shared,
            value=1.0,
            source="ui_feedback",
            label=0.8,
            label_kind="explicit_feedback",
            confidence=0.9,
        )

        for key, cand, run in zip(
            full_keys,
            (cand_full_two, cand_full_three, cand_full_manual, cand_full_attr),
            (run_full_two, run_full_three, run_full_manual, run_full_attr),
            strict=True,
        ):
            record_event_in_connection(
                con,
                event_key=key,
                candidate_id=cand["id"],
                event_type="read",
                run_id=run,
                value=5.0,
                source="read_import",
                label=1.0,
                label_kind="rating_positive",
                confidence=1.0,
                read_id=full_read_id,
            )
        record_event_in_connection(
            con,
            event_key=full_keys[3],
            candidate_id=cand_full_attr["id"],
            event_type="read",
            run_id=None,
            value=5.0,
            source="read_import",
            clear_read_outcome=True,
        )

        # 1. preserve_runs=True across >100 batched read IDs removes all 4 read key forms
        # (including unlinked revisions) and replay snapshot while keeping run_shared + kept rows.
        preserved_result = purge_recommendation_evidence(
            con,
            read_ids=[target_read_id, *padding_read_ids],
            preserve_runs=True,
        )
        assert preserved_result["runs_removed"] == 1
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_runs WHERE id=?", (run_shared,)
            ).fetchone()
            is not None
        )
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_run_evidence WHERE run_id=?",
                (run_shared,),
            ).fetchone()
            is None
        )
        assert (
            con.execute(
                "SELECT COUNT(*) FROM recommendation_impressions WHERE run_id=?",
                (run_shared,),
            ).fetchone()[0]
            == len(shared_cands)
        )
        assert (
            con.execute(
                "SELECT COUNT(*) FROM recommendation_evidence_exposures WHERE run_id=?",
                (run_shared,),
            ).fetchone()[0]
            == len(shared_cands)
        )
        for key in shared_keys:
            for table in (
                "recommendation_events",
                "recommendation_evidence_events",
                "recommendation_evidence_outcomes",
            ):
                assert (
                    con.execute(
                        f"SELECT COUNT(*) FROM {table} WHERE event_key=?",
                        (key,),
                    ).fetchone()[0]
                    == 0
                )
        assert (
            con.execute(
                "SELECT COUNT(*) FROM recommendation_outcomes WHERE read_id=?",
                (target_read_id,),
            ).fetchone()[0]
            == 0
        )
        for kept_key in (keep_read_key, keep_feedback_key):
            for table in (
                "recommendation_events",
                "recommendation_evidence_events",
                "recommendation_evidence_outcomes",
            ):
                assert (
                    con.execute(
                        f"SELECT COUNT(*) FROM {table} WHERE event_key=?",
                        (kept_key,),
                    ).fetchone()[0]
                    == 1
                )

        # 2. preserve_runs=False removes all 4 runs, all 4 key forms, and unlinked revisions.
        full_result = purge_recommendation_evidence(con, read_ids=[full_read_id])
        assert full_result["runs_removed"] == 4
        for purged_run in (run_full_two, run_full_three, run_full_manual, run_full_attr):
            assert (
                con.execute(
                    "SELECT 1 FROM recommendation_runs WHERE id=?", (purged_run,)
                ).fetchone()
                is None
            )
        for key in full_keys:
            for table in (
                "recommendation_events",
                "recommendation_evidence_events",
                "recommendation_evidence_outcomes",
            ):
                assert (
                    con.execute(
                        f"SELECT COUNT(*) FROM {table} WHERE event_key=?",
                        (key,),
                    ).fetchone()[0]
                    == 0
                )


def _seed_verified_openlibrary_year(con, candidate_id: int, work_id: str, year: int) -> None:
    con.execute(
        "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.85,"
        "metadata_confidence=0.8,provider='openlibrary',work_id=? WHERE candidate_id=?",
        (work_id, candidate_id),
    )
    con.execute(
        "INSERT OR REPLACE INTO metadata_field_provenance("
        "entity_type,entity_id,field,provider,provider_id,confidence,source_payload"
        ") VALUES('candidate',?,'release_date','openlibrary',?,0.95,?)",
        (
            candidate_id,
            work_id,
            json.dumps(
                {
                    "field": "release_date",
                    "field_provenance": {
                        "provider": "openlibrary",
                        "provider_id": work_id,
                    },
                    "payload": {
                        "key": work_id,
                        "publication_date": str(year),
                        "publication_date_source_field": "first_publish_year",
                    },
                }
            ),
        ),
    )


def test_era_profile_fields_replay_reproduces_observed_books_and_era_adjustments(database):
    previous_exploration = settings.exploration_enabled
    settings.exploration_enabled = False
    try:
        with transaction() as con:
            con.execute("UPDATE candidates SET status='excluded'")
            source_id = con.execute("SELECT id FROM sources WHERE is_default=1 LIMIT 1").fetchone()[0]
            # Seed 22 historical acted candidates: 11 classic 1960s-1970s saves, 11 2020s rejects.
            for idx in range(11):
                classic_year = 1965 if idx == 0 else 1970 + (idx % 9)
                classic_id = con.execute(
                    "INSERT INTO candidates(title,author,description,genres,score,status,source_id,normalized_key,release_date) "
                    "VALUES(?,?,?,?,75.0,'saved',?,?,?)",
                    (
                        f"Classic Era Save {idx}",
                        f"Classic Author {idx}",
                        "Vintage speculative work.",
                        json.dumps(["Space opera"]),
                        source_id,
                        f"classic-era-save-{idx}",
                        "2024-11-15",
                    ),
                ).lastrowid
                _seed_verified_openlibrary_year(
                    con, classic_id, f"/works/OL700{idx:02d}W", classic_year
                )
                con.execute(
                    "INSERT INTO recommendation_events(event_key,candidate_id,event_type,source,occurred_at) "
                    "VALUES(?,?,'save','ui',?)",
                    (f"era-save-{idx}", classic_id, f"2026-10-{10 + (idx % 10):02d}T12:00:00+00:00"),
                )

                modern_year = 2020 + (idx % 5)
                modern_id = con.execute(
                    "INSERT INTO candidates(title,author,description,genres,score,status,source_id,normalized_key,release_date) "
                    "VALUES(?,?,?,?,75.0,'excluded',?,?,?)",
                    (
                        f"Modern Era Reject {idx}",
                        f"Modern Author {idx}",
                        "Recent release.",
                        json.dumps(["Cyberpunk"]),
                        source_id,
                        f"modern-era-reject-{idx}",
                        f"{modern_year}-04-10",
                    ),
                ).lastrowid
                _seed_verified_openlibrary_year(
                    con, modern_id, f"/works/OL800{idx:02d}W", modern_year
                )
                con.execute(
                    "INSERT INTO recommendation_events(event_key,candidate_id,event_type,source,occurred_at) "
                    "VALUES(?,?,'reject','ui',?)",
                    (f"era-reject-{idx}", modern_id, f"2026-10-{10 + (idx % 10):02d}T13:00:00+00:00"),
                )

            cand_modern = _candidate(con, "Live Modern Candidate", "Z. New", score=78.0)
            # 1965 Open Library classic (Stoner) with a 2025 paperback reprint release_date
            # and a stored 1960s batch boost explanation.
            cand_classic = _candidate(con, "Stoner", "John Williams", score=77.6)
            con.execute(
                "UPDATE candidates SET release_date='2024-09-01' WHERE id=?",
                (cand_modern["id"],),
            )
            _seed_verified_openlibrary_year(
                con, cand_modern["id"], "/works/OL90001W", 2024
            )
            con.execute(
                "UPDATE candidates SET release_date='2025-02-04',explanation=? WHERE id=?",
                (
                    json.dumps(
                        [
                            "Matches your high ratings for books from the 1960s",
                            "From Default feed",
                        ]
                    ),
                    cand_classic["id"],
                ),
            )
            _seed_verified_openlibrary_year(
                con, cand_classic["id"], "/works/OL1922526W", 1965
            )
            cand_modern["release_date"] = "2024-09-01"
            cand_classic["release_date"] = "2025-02-04"
            vectors = {
                int(cand_modern["id"]): np.asarray([1.0, 0.2, 0.1], dtype=np.float32),
                int(cand_classic["id"]): np.asarray([0.2, 1.0, 0.1], dtype=np.float32),
            }
            _set_embeddings(con, [cand_modern, cand_classic], vectors)

        with connect() as con:
            served, run_id = tracked_recommendations(
                status="recommended", limit=10, offset=0, connection=con
            )
        with connect() as con:
            record = load_decision_evidence(con, run_id)

        served_by_id = {item["id"]: item for item in served}
        stoner_served = served_by_id[cand_classic["id"]]
        assert stoner_served["score"] > 77.6
        assert (
            "Matches your high ratings for books from the 1960s"
            in stoner_served["explanation"]
        )
        assert not any(
            "Lowered" in line and "publication era" in line
            for line in stoner_served["explanation"]
        )

        assert record["capture_status"] == "complete"
        decision = record["decision"]
        assert decision["schema_version"] == EVIDENCE_SCHEMA_VERSION == 2
        assert decision["policy"]["ranking"]["applied"] is True
        assert decision["policy"]["ranking"]["observed_books"] == 22
        assert any(item.get("release_date") for item in decision["interaction_profile"])
        assert any(
            item.get("first_publication_year") == 1965
            for item in decision["interaction_profile"]
        )

        replayed = replay_decision_evidence(record)
        assert replayed["verification"]["matches_archived"] is True
        assert replayed["verification"]["max_score_drift"] == 0.0
        assert replayed["diagnostics"]["personalization"]["observed_books"] == 22
        assert [item["id"] for item in replayed["pools"]["served"]] == [
            item["id"] for item in served
        ]
        assert [item["score"] for item in replayed["pools"]["served"]] == [
            item["score"] for item in served
        ]

        # Also verify explicit first_publication_year overrides reprint release_date in PROFILE_FIELDS.
        ranking_at_iso = "2026-11-15T12:00:00+00:00"
        fpy_events = [
            {
                "id": 5000 + i,
                "candidate_id": 8000 + i,
                "event_type": "save" if i < 11 else "reject",
                "value": None,
                "occurred_at": f"2026-11-{(i % 9) + 1:02d}T10:00:00+00:00",
                "title": f"Reprint Book {i}",
                "author": f"Unique Author {i}",
                "genres": json.dumps(["History"]),
                "description": "Reprint edition.",
                "release_date": "2024-01-01",
                "first_publication_year": 1968 if i < 11 else 2023,
            }
            for i in range(22)
        ]
        pool_inputs = [
            {**cand_modern, "release_date": "2024-09-01", "first_publication_year": 2024},
            {**cand_classic, "release_date": "2024-09-01", "first_publication_year": 1969},
        ]
        personalized_fpy, fpy_diag = personalize_recommendations(
            pool_inputs,
            fpy_events,
            now=datetime.fromisoformat(ranking_at_iso),
            interaction_vectors={},
            candidate_vectors=vectors,
        )
        assert fpy_diag["applied"] is True
        with connect() as con:
            fpy_evidence = build_decision_evidence(
                con,
                base_pool=pool_inputs,
                personalized_pool=personalized_fpy,
                final_pool=personalized_fpy,
                interaction_events=fpy_events,
                cached_vectors=vectors,
                ranking_metadata=fpy_diag,
                discovery_slate_metadata={"applied": False, "reason": "no_qualifying_swaps"},
                request_context={
                    "status": "recommended",
                    "limit": 10,
                    "offset": 0,
                    "ranking_at": ranking_at_iso,
                    "exploration_enabled": False,
                },
            )
        fpy_run_id = create_recommendation_run(personalized_fpy, decision_evidence=fpy_evidence)
        with connect() as con:
            loaded_fpy = load_decision_evidence(con, fpy_run_id)
        assert loaded_fpy["decision"]["interaction_profile"][0]["first_publication_year"] == 1968
        assert verify_decision_evidence_replay(loaded_fpy)["matches_archived"] is True
    finally:
        settings.exploration_enabled = previous_exploration


@pytest.mark.parametrize("rerank_mode", ["adjustments", "listwise"])
def test_impression_fatigue_and_llm_reranker_replay_without_network_or_secret_leakage(
    database, monkeypatch, rerank_mode
):
    import httpx
    import socket
    from types import SimpleNamespace

    from afterword_engine import llm_reranker
    from afterword_engine.secrets import seal

    llm_reranker.clear_llm_rerank_cache()
    monkeypatch.setattr(
        llm_reranker, "_BACKGROUND_RERANK_EXECUTOR",
        SimpleNamespace(submit=lambda refresh: refresh()),
    )
    monkeypatch.setattr(settings, "exploration_enabled", False)
    monkeypatch.setattr(settings, "impression_fatigue_enabled", True)
    monkeypatch.setattr(settings, "impression_fatigue_window_days", 21)
    monkeypatch.setattr(settings, "impression_fatigue_grace_days", 1)
    monkeypatch.setattr(settings, "impression_fatigue_penalty_per_day", 1.5)
    monkeypatch.setattr(settings, "impression_fatigue_max_penalty", 9.0)
    monkeypatch.setattr(settings, "llm_rerank_top_k", 24)
    monkeypatch.setattr(settings, "llm_rerank_max_delta", 2.0)
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 8443))
        ],
    )

    with transaction() as con:
        con.execute("UPDATE candidates SET status='excluded'")
        con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source) VALUES(?,?,?,?,?)",
            ("Grounded Favorite", "R. Reader", 5.0, "2026-09-15", "test"),
        )
        first = _candidate(con, "Fatigued Front-Runner", "A. Writer", score=82.0)
        second = _candidate(con, "Fresh Challenger", "B. Writer", score=79.5)
        third = _candidate(con, "Steady Contender", "C. Writer", score=78.0)
        vectors = {
            int(first["id"]): np.asarray([1.0, 0.0, 0.0], dtype=np.float32),
            int(second["id"]): np.asarray([0.0, 1.0, 0.0], dtype=np.float32),
            int(third["id"]): np.asarray([0.0, 0.0, 1.0], dtype=np.float32),
        }
        _set_embeddings(con, [first, second, third], vectors)

        # One of the four days was visible on a now-superseded source row.
        # Only the survivor's aggregate count is needed for exact replay.
        duplicate = _candidate(con, "Earlier Listing", first["author"])
        con.execute(
            "UPDATE candidates SET title=?, status='hidden' WHERE id=?",
            (first["title"], duplicate["id"]),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted', flags_json=? WHERE candidate_id=?",
            (json.dumps(["duplicate_identity"]), duplicate["id"]),
        )
        now_utc = datetime.now().astimezone()
        for day_offset in (1, 2, 3, 4):
            day_iso = (
                datetime.fromtimestamp(
                    now_utc.timestamp() - day_offset * 86400, tz=now_utc.tzinfo
                )
                .astimezone()
                .isoformat()
            )
            hist_run = f"fatigue-hist-{rerank_mode}-{day_offset}"
            con.execute(
                "INSERT INTO recommendation_runs(id,policy,policy_version,candidate_count,created_at) "
                "VALUES(?,?,?,1,?)",
                (hist_run, "default", "v1", day_iso),
            )
            con.execute(
                "INSERT INTO recommendation_impressions(run_id,candidate_id,rank,score,propensity,presented_at,visible_at) "
                "VALUES(?,?,1,82.0,1.0,?,?)",
                (hist_run, (duplicate if day_offset == 4 else first)["id"], day_iso, day_iso),
            )

        con.executemany(
            "INSERT INTO settings(key,value,secret) VALUES(?,?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value,secret=excluded.secret",
            [
                ("llm_rerank_enabled", "1", 0),
                ("llm_rerank_provider", "openai", 0),
                (
                    "llm_rerank_api_url",
                    "https://api.example.com:8443/v1/keys/path-key-token-444/chat/completions?token=query-secret-999#frag",
                    0,
                ),
                ("llm_rerank_api_key", seal("sk-live-super-secret-bearer-777"), 1),
                ("llm_rerank_model", "gpt-4o-mini", 0),
            ],
        )

    llm_calls = 0

    class _FakeLLMResponse:
        status_code = 200
        headers: dict[str, str] = {}

        def raise_for_status(self) -> None:
            return None

        def iter_bytes(self):
            yield json.dumps(self.json()).encode("utf-8")

        def close(self) -> None:
            return None

        def json(self) -> dict:
            if rerank_mode == "adjustments":
                body = {
                    "adjustments": [
                        {"id": third["id"], "delta": 2.5, "reason": "Compelling thematic depth"},
                        {"id": second["id"], "delta": -0.5, "reason": "Slightly narrower hook"},
                        {"id": 999999, "delta": 5.0, "reason": "Hallucinated candidate"},
                    ]
                }
            else:
                body = {
                    "rankings": [
                        {"id": third["id"], "reason": "Best overall fit"},
                        {"id": first["id"], "reason": "Strong premise despite delay"},
                        {"id": second["id"], "reason": "Solid runner-up"},
                    ]
                }
            return {"choices": [{"message": {"content": json.dumps(body)}}]}

    class _ServingClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def build_request(self, method: str, url: str, **kwargs):
            return {"method": method, "url": str(url), **kwargs}

        def send(self, request, *, stream: bool = False, **kwargs):
            nonlocal llm_calls
            assert stream is True
            llm_calls += 1
            assert "Bearer sk-live-super-secret-bearer-777" == request["headers"]["Authorization"]
            return _FakeLLMResponse()

    monkeypatch.setattr(httpx, "Client", _ServingClient)
    with connect() as con:
        cold_served, cold_run_id = tracked_recommendations(
            status="recommended", limit=10, offset=0, connection=con
        )
        served, run_id = tracked_recommendations(
            status="recommended", limit=10, offset=0, connection=con
        )
    assert llm_calls == 1

    # Block all HTTP clients during archive loading and replay to prove zero network calls.
    class _BlockedClient:
        def __init__(self, *args, **kwargs):
            raise AssertionError("Replay must never instantiate an HTTP client")

    monkeypatch.setattr(httpx, "Client", _BlockedClient)
    monkeypatch.setattr(httpx, "AsyncClient", _BlockedClient)

    with connect() as con:
        cold_evidence = load_decision_evidence(con, cold_run_id)
        raw_blob = con.execute(
            "SELECT payload FROM recommendation_run_evidence WHERE run_id=?",
            (run_id,),
        ).fetchone()["payload"]
        raw_decompressed = zlib.decompress(raw_blob).decode("utf-8")
        record = load_decision_evidence(con, run_id)

    cold_decision = cold_evidence["decision"]
    assert cold_decision["stage_inputs"]["llm_rerank"]["mode"] == "none"
    assert cold_decision["policy"]["ranking"]["llm_rerank"]["reason"] == "cache_miss"
    cold_replay = replay_decision_evidence(cold_evidence)
    assert cold_replay["verification"]["matches_archived"]
    assert [row["id"] for row in cold_replay["pools"]["served"]] == [
        row["id"] for row in cold_served
    ]

    assert record["capture_status"] == "complete"
    decision = record["decision"]
    assert decision["schema_version"] == 2

    # Secret non-leakage assertions across raw compressed payload and loaded structure.
    serialized_loaded = json.dumps(
        {
            **decision,
            "vectors": [
                {k: v for k, v in item.items() if k != "vector_bytes"}
                for item in decision["vectors"]
            ],
        }
    )
    for text_blob in (raw_decompressed, serialized_loaded):
        assert "sk-live-super-secret-bearer-777" not in text_blob
        assert "super-secret-pass" not in text_blob
        assert "user-cred" not in text_blob
        assert "path-key-token-444" not in text_blob
        assert "/v1/" not in text_blob
        assert "query-secret-999" not in text_blob
        assert "frag" not in text_blob
        assert "bearer" not in text_blob.lower()
        assert "api_key" not in text_blob.lower()
        assert "session_id" not in text_blob.lower()

    fatigue_stage = decision["stage_inputs"]["impression_fatigue"]
    assert fatigue_stage["settings"]["enabled"] is True
    assert fatigue_stage["visible_day_counts"] == {str(first["id"]): 4}
    personalized_by_id = {int(item["id"]): item for item in decision["pools"]["personalized"]}
    assert personalized_by_id[int(first["id"])]["fatigue_penalty"] == 4.5

    llm_stage = decision["stage_inputs"]["llm_rerank"]
    assert llm_stage["settings"]["enabled"] is True
    assert llm_stage["settings"]["configured"] is True
    assert llm_stage["settings"]["endpoint_url"] == "https://api.example.com:8443"
    assert llm_stage["settings"]["model"] == "gpt-4o-mini"
    from afterword_engine.decision_evidence import _safe_endpoint_url

    credentialed_url = (
        "https://"
        + "user-cred"
        + ":"
        + "super-secret-pass"
        + "@api.example.com:8443/v1/chat?api_key=q#frag"
    )
    assert _safe_endpoint_url(credentialed_url) == "https://api.example.com:8443"
    assert llm_stage["mode"] == rerank_mode
    if rerank_mode == "adjustments":
        assert len(llm_stage["adjustments"]) == 2
        assert llm_stage["rankings"] == []
    else:
        assert len(llm_stage["rankings"]) == 3
        assert llm_stage["adjustments"] == []

    assert decision["policy"]["ranking"]["impression_fatigue"] == {
        "applied": True,
        "adjusted_candidates": 1,
        "max_penalty": 4.5,
    }
    assert decision["policy"]["ranking"]["llm_rerank"]["applied"] is True
    assert decision["policy"]["ranking"]["llm_rerank"]["mode"] == rerank_mode

    replayed = replay_decision_evidence(record)
    assert replayed["verification"]["matches_archived"] is True
    assert replayed["verification"]["max_score_drift"] == 0.0
    assert [item["id"] for item in replayed["pools"]["served"]] == [
        item["id"] for item in served
    ]
    assert [item["score"] for item in replayed["pools"]["served"]] == [
        item["score"] for item in served
    ]
    assert [item["explanation"] for item in replayed["pools"]["served"]] == [
        item["explanation"] for item in served
    ]

    # Previous runs stored the same per-candidate aggregate with v4 semantics.
    decision["policy"]["version"] = "rating-kernel-recency-era-confidence-interaction-installation-slate-v4"
    assert replay_decision_evidence(record)["verification"]["matches_archived"]

    # Verify candidate privacy purge clears the extended v2 run and restores zero budget.
    with transaction() as con:
        purge_recommendation_evidence(con, clear_all_evidence=True)
        assert (
            con.execute(
                "SELECT used_bytes FROM recommendation_evidence_budget WHERE id=1"
            ).fetchone()[0]
            == 0
        )


def test_empty_pairwise_fallback_retains_the_empty_order():
    from afterword_engine.decision_evidence import _normalize_llm_rerank_stage

    stage = _normalize_llm_rerank_stage(
        {"top_k": 5}, {"mode": "pairwise", "applied": False, "reason": "no_close_pairs"},
        None, None, None, set(), [],
    )
    assert stage["mode"] == "pairwise"
    assert stage["pairwise_expected_head_ids"] == stage["pairwise_swaps"] == []
    assert stage["diagnostics"]["reason"] == "no_close_pairs"


def test_pairwise_llm_order_replays_from_exact_ordered_head_without_network(database):
    from afterword_engine.llm_reranker import apply_pairwise_order_swaps

    with transaction() as con:
        con.execute("UPDATE candidates SET status='excluded'")
        first = _candidate(con, "Pairwise First", "A. Writer", score=82.0)
        second = _candidate(con, "Pairwise Second", "B. Writer", score=81.0)
        third = _candidate(con, "Pairwise Third", "C. Writer", score=79.0)
        pool = [first, second, third]
        vectors = {
            int(first["id"]): np.asarray([1.0, 0.0, 0.0], dtype=np.float32),
            int(second["id"]): np.asarray([0.0, 1.0, 0.0], dtype=np.float32),
            int(third["id"]): np.asarray([0.0, 0.0, 1.0], dtype=np.float32),
        }
        _set_embeddings(con, pool, vectors)

        expected_ids = [int(item["id"]) for item in pool]
        pairwise_swaps = [
            {
                "first_id": int(first["id"]),
                "second_id": int(second["id"]),
                "first_position": 0,
                "second_position": 1,
                "reason": "Supported by the reader's completed-book preferences.",
            }
        ]
        served, diag = apply_pairwise_order_swaps(
            pool,
            pairwise_swaps,
            expected_head_ids=expected_ids,
            top_k=3,
            max_score_gap=2.5,
        )
        diag.update({"compared_count": 1, "swapped_count": 1})
        slated, slate_diag = diversify_discovery_slate(
            served,
            vectors,
            legacy_author_keys=True,
        )
        assert [item["id"] for item in slated] == [item["id"] for item in served]
        evidence = build_decision_evidence(
            con,
            base_pool=pool,
            personalized_pool=pool,
            final_pool=slated,
            interaction_events=[],
            cached_vectors=vectors,
            ranking_metadata={"llm_rerank": diag},
            discovery_slate_metadata=slate_diag,
            request_context={
                "status": "recommended",
                "limit": 3,
                "offset": 0,
                "ranking_at": "2026-12-26T09:00:00-07:00",
                "exploration_enabled": False,
            },
            llm_rerank_settings={
                "enabled": True,
                "configured": True,
                "mode": "ollama",
                "provider": "ollama",
                "api_url": "http://localhost:11434",
                "model": "qwen2.5:7b",
                "top_k": 3,
                "max_delta": 1.2,
            },
            llm_rerank_output=diag,
        )

    assert evidence["capture_status"] == "complete", evidence
    stage = evidence["stage_inputs"]["llm_rerank"]
    assert stage["mode"] == "pairwise"
    assert stage["pairwise_expected_head_ids"] == expected_ids
    assert len(stage["pairwise_swaps"]) == 1
    replayed = replay_decision_evidence(evidence)
    assert replayed["verification"]["matches_archived"] is True
    assert [item["id"] for item in replayed["pools"]["served"]] == [
        item["id"] for item in slated
    ]


@pytest.mark.parametrize(
    "reason",
    [
        "no_close_pairs",
        "pairwise_requires_ollama",
        "stale_order",
        "malformed_pairwise_metadata",
    ],
)
def test_pairwise_noop_archives_base_order_reason_and_replays(
    database, reason: str
):
    with transaction() as con:
        con.execute("UPDATE candidates SET status='excluded'")
        pool = [
            _candidate(con, "No-op First", "A. Writer", score=82.0),
            _candidate(con, "No-op Second", "B. Writer", score=81.0),
            _candidate(con, "No-op Third", "C. Writer", score=79.0),
        ]
        expected_ids = [int(item["id"]) for item in pool]
        vectors = {
            int(item["id"]): np.eye(3, dtype=np.float32)[position]
            for position, item in enumerate(pool)
        }
        _set_embeddings(con, pool, vectors)
        outcome = {
            "mode": "pairwise",
            "applied": False,
            "reason": reason,
            "top_k": 3,
            "max_score_gap": 2.5,
            # An absent or malformed head must not make a safe no-op archive
            # incomplete; the actual personalized order is captured instead.
            "expected_head_ids": [],
            "swaps": [],
        }
        evidence = build_decision_evidence(
            con,
            base_pool=pool,
            personalized_pool=pool,
            final_pool=pool,
            interaction_events=[],
            cached_vectors=vectors,
            ranking_metadata={"llm_rerank": outcome},
            discovery_slate_metadata={
                "policy_version": "discovery-slate-v1",
                "applied": False,
                "reason": "no_qualifying_swaps",
            },
            request_context={
                "status": "recommended",
                "limit": 3,
                "offset": 0,
                "ranking_at": "2026-12-26T09:00:00-07:00",
                "exploration_enabled": False,
            },
            llm_rerank_settings={
                "enabled": True,
                "configured": True,
                "mode": "ollama",
                "provider": "ollama",
                "api_url": "http://localhost:11434",
                "model": "qwen2.5:7b",
                "top_k": 3,
                "max_delta": 1.2,
            },
            llm_rerank_output=outcome,
        )

    assert evidence["capture_status"] == "complete", evidence
    stage = evidence["stage_inputs"]["llm_rerank"]
    assert stage["mode"] == "pairwise"
    assert stage["pairwise_expected_head_ids"] == expected_ids
    assert stage["pairwise_swaps"] == []
    assert stage["diagnostics"]["reason"] == reason
    replayed = replay_decision_evidence(evidence)
    assert replayed["verification"]["matches_archived"] is True
    assert [item["id"] for item in replayed["pools"]["served"]] == expected_ids


def test_runtime_source_lineage_covers_ranking_modules_and_tracks_stage_edits(
    tmp_path: Path, monkeypatch
):
    import shutil

    decision_evidence_module._runtime_source_lineage.cache_clear()
    try:
        lineage = decision_evidence_module._runtime_source_lineage()
        assert len(lineage["source_hashes"]) == 36
        assert {
            "impression_fatigue.py",
            "llm_reranker.py",
            "read_profile.py",
            "rating_preferences.py",
            "book_reference.py",
            "catalog_ratings.py",
            "rating_picks.py",
            "similar_books.py",
            "quality.py",
            "llm_scoring.py",
            "lexical.py",
            "read_dates.py",
            "run_metadata.py",
            "evidence_archive.py",
            "decision_evidence.py",
            "scoring_evidence.py",
        }.issubset(lineage["source_hashes"])
        for digest in lineage["source_hashes"].values():
            assert len(digest) == 64

        pkg_copy = tmp_path / "afterword_engine_copy"
        shutil.copytree(Path(decision_evidence_module.__file__).resolve().parent, pkg_copy)
        monkeypatch.setattr(
            decision_evidence_module, "__file__", str(pkg_copy / "decision_evidence.py")
        )
        decision_evidence_module._runtime_source_lineage.cache_clear()
        baseline = decision_evidence_module._runtime_source_lineage()
        assert baseline == lineage

        (pkg_copy / "impression_fatigue.py").write_text(
            (pkg_copy / "impression_fatigue.py").read_text(encoding="utf-8")
            + "\n# fatigue version bump\n",
            encoding="utf-8",
        )
        decision_evidence_module._runtime_source_lineage.cache_clear()
        after_fatigue = decision_evidence_module._runtime_source_lineage()
        assert (
            after_fatigue["source_hashes"]["impression_fatigue.py"]
            != baseline["source_hashes"]["impression_fatigue.py"]
        )
        assert after_fatigue["runtime_code_id"] != baseline["runtime_code_id"]

        (pkg_copy / "llm_reranker.py").write_text(
            (pkg_copy / "llm_reranker.py").read_text(encoding="utf-8")
            + "\n# reranker version bump\n",
            encoding="utf-8",
        )
        decision_evidence_module._runtime_source_lineage.cache_clear()
        after_reranker = decision_evidence_module._runtime_source_lineage()
        assert (
            after_reranker["source_hashes"]["llm_reranker.py"]
            != after_fatigue["source_hashes"]["llm_reranker.py"]
        )
        assert after_reranker["runtime_code_id"] != after_fatigue["runtime_code_id"]

        (pkg_copy / "evidence_archive.py").write_text(
            (pkg_copy / "evidence_archive.py").read_text(encoding="utf-8")
            + "\n# archive version bump\n",
            encoding="utf-8",
        )
        decision_evidence_module._runtime_source_lineage.cache_clear()
        after_archive = decision_evidence_module._runtime_source_lineage()
        assert (
            after_archive["source_hashes"]["evidence_archive.py"]
            != after_reranker["source_hashes"]["evidence_archive.py"]
        )
        assert after_archive["runtime_code_id"] != after_reranker["runtime_code_id"]
    finally:
        decision_evidence_module._runtime_source_lineage.cache_clear()


def test_legacy_v1_decision_snapshot_loads_and_replays_and_rerank_cap_fails_open(database):
    vector = np.asarray([0.6, 0.8, 0.0], dtype=np.float32)
    with transaction() as con:
        candidate = _candidate(con, "Legacy V1 Candidate", "L. Author", score=80.0)
        _set_embeddings(con, [candidate], {candidate["id"]: vector})
        v2_evidence = _build(con, [candidate], [], {candidate["id"]: vector})

        # Convert to a legacy schema_version=1 payload without stage_inputs or v2 fields.
        v1_evidence = dict(v2_evidence)
        v1_evidence["schema_version"] = 1
        v1_evidence.pop("stage_inputs", None)
        v1_raw_payload = {
            k: v
            for k, v in v1_evidence.items()
            if not k.startswith("_")
        }
        v1_evidence["_raw_json"] = decision_evidence_module._canonical_json(v1_raw_payload)

        run_id = "legacy-v1-decision-run"
        con.execute(
            "INSERT INTO recommendation_runs(id,policy,policy_version,candidate_count) "
            "VALUES(?,?,?,1)",
            (run_id, "fixture", "v1",),
        )
        assert persist_run_evidence(con, run_id=run_id, evidence=v1_evidence) == "complete"

        over_cap = build_decision_evidence(
            con,
            base_pool=[candidate],
            personalized_pool=[candidate],
            final_pool=[candidate],
            interaction_events=[],
            cached_vectors={candidate["id"]: vector},
            ranking_metadata={},
            discovery_slate_metadata={},
            request_context={"ranking_at": "2026-10-02T19:37:00-07:00"},
            llm_rerank_adjustments=[{"id": candidate["id"], "delta": 0.1}] * 5_001,
        )
        assert over_cap["capture_status"] == "incomplete"
        assert over_cap["reason"] == "rerank_limit_exceeded"

    with connect() as con:
        loaded = load_decision_evidence(con, run_id)
    assert loaded["schema_version"] == 1
    assert loaded["capture_status"] == "complete"
    assert "stage_inputs" not in loaded["decision"]
    replayed = replay_decision_evidence(loaded)
    assert replayed["schema_version"] == 1
    assert replayed["verification"]["matches_archived"] is True
    assert replayed["verification"]["max_score_drift"] == 0.0


def test_replay_decision_evidence_falls_back_to_runtime_settings_for_missing_fatigue_knobs(
    database, monkeypatch
):
    monkeypatch.setattr(settings, "impression_fatigue_enabled", True)
    monkeypatch.setattr(settings, "impression_fatigue_grace_days", 2)
    monkeypatch.setattr(settings, "impression_fatigue_penalty_per_day", 2.0)
    monkeypatch.setattr(settings, "impression_fatigue_max_penalty", 6.0)

    vector = np.asarray([0.6, 0.8, 0.0], dtype=np.float32)
    with transaction() as con:
        base_candidate = _candidate(con, "Custom Fatigue Book", "F. Author", score=80.0)
        _set_embeddings(con, [base_candidate], {base_candidate["id"]: vector})
        # With grace_days=2 and penalty_per_day=2.0, 4 visible days -> penalty 4.0 -> score 76.0
        # (whereas hard-coded (3, 0.75, 4.5) would yield 79.25 and fail zero-drift replay).
        penalized = {
            **base_candidate,
            "pre_fatigue_score": 80.0,
            "fatigue_penalty": 4.0,
            "fatigue_visible_days": 4,
            "score": 76.0,
            # apply_impression_fatigue appends this reason to the explanation on replay.
            "explanation": [
                *(
                    base_candidate["explanation"]
                    if isinstance(base_candidate.get("explanation"), list)
                    else []
                ),
                "Lowered after appearing on several recent days without a decision",
            ],
        }
        evidence = build_decision_evidence(
            con,
            base_pool=[base_candidate],
            personalized_pool=[penalized],
            final_pool=[penalized],
            interaction_events=[],
            cached_vectors={base_candidate["id"]: vector},
            ranking_metadata={
                "impression_fatigue": {
                    "applied": True,
                    "adjusted_candidates": 1,
                    "max_penalty": 4.0,
                }
            },
            discovery_slate_metadata={},
            request_context={"ranking_at": "2026-10-02T19:37:00-07:00"},
            impression_fatigue_settings={"enabled": True},
            visible_day_counts={int(base_candidate["id"]): 4},
        )
        # Simulate a snapshot whose archived fatigue settings omitted numeric knobs.
        evidence["stage_inputs"]["impression_fatigue"]["settings"] = {
            "enabled": True,
            "grace_days": None,
            "penalty_per_day": None,
            "max_penalty": None,
        }
        raw_payload = {k: v for k, v in evidence.items() if not k.startswith("_")}
        evidence["_raw_json"] = decision_evidence_module._canonical_json(raw_payload)

        run_id = "fatigue-settings-fallback-run"
        con.execute(
            "INSERT INTO recommendation_runs(id,policy,policy_version,candidate_count) "
            "VALUES(?,?,?,1)",
            (run_id, "fixture", "v2"),
        )
        assert persist_run_evidence(con, run_id=run_id, evidence=evidence) == "complete"

    with connect() as con:
        loaded = load_decision_evidence(con, run_id)
    replayed = replay_decision_evidence(loaded)
    assert replayed["verification"]["matches_archived"] is True
    assert replayed["verification"]["max_score_drift"] == 0.0
    assert replayed["pools"]["personalized"][0]["score"] == 76.0


def test_tracked_recommendations_skips_llm_settings_lookup_when_recommended_empty(
    database, monkeypatch
):
    import afterword_engine.main as main_module

    def _forbidden_llm_settings(*args, **kwargs):
        raise AssertionError(
            "effective_llm_rerank_settings must not run when recommended is empty"
        )

    monkeypatch.setattr(
        main_module, "effective_llm_rerank_settings", _forbidden_llm_settings
    )

    with transaction() as con:
        con.execute("DELETE FROM candidates")
        saved = _candidate(con, "Saved Shelf Book", "S. Reader", score=81.0)
        con.execute("UPDATE candidates SET status='saved' WHERE id=?", (saved["id"],))
        saved["status"] = "saved"
        vector = np.asarray([0.5, 0.5, 0.0], dtype=np.float32)
        _set_embeddings(con, [saved], {saved["id"]: vector})

    with connect() as con:
        runs_before = con.execute("SELECT COUNT(*) count FROM recommendation_runs").fetchone()[
            "count"
        ]
        prepared = main_module._prepare_tracked_recommendations(
            status="recommended", limit=10, offset=0, connection=con
        )
        empty_evidence = build_decision_evidence(
            con,
            base_pool=prepared["base_pool"],
            personalized_pool=prepared["personalized_pool"],
            final_pool=[],
            interaction_events=prepared["interaction_events"],
            cached_vectors=prepared["cached_vectors"],
            ranking_metadata=prepared["learning_metadata"],
            discovery_slate_metadata=prepared["discovery_metadata"],
            request_context={"status": "recommended", "limit": 10, "offset": 0},
            visible_day_counts=prepared["visible_day_counts"],
            impression_fatigue_settings=prepared["fatigue_settings"],
            llm_rerank_settings=prepared["llm_cfg"],
        )
        empty_recommended, empty_run = tracked_recommendations(
            status="recommended", limit=10, offset=0, connection=con
        )
        saved_items, saved_run = tracked_recommendations(
            status="saved", limit=10, offset=0, connection=con
        )
        runs_after = con.execute("SELECT COUNT(*) count FROM recommendation_runs").fetchone()[
            "count"
        ]
        persisted_empty_evidence = load_decision_evidence(con, empty_run)

    assert empty_recommended == []
    assert empty_run == ""
    assert persisted_empty_evidence is None
    assert prepared["llm_cfg"] == {}
    assert empty_evidence["capture_status"] == "complete"
    assert (
        empty_evidence["stage_inputs"]["llm_rerank"]["settings"]["enabled"]
        is False
    )
    assert [item["id"] for item in saved_items] == [saved["id"]]
    assert saved_run == ""
    assert runs_after == runs_before


def test_llm_rerank_precedes_discovery_slate_diversification_in_replay(
    database, monkeypatch
):
    import socket

    import httpx

    from types import SimpleNamespace

    from afterword_engine import llm_reranker
    from afterword_engine.secrets import seal

    llm_reranker.clear_llm_rerank_cache()
    monkeypatch.setattr(
        llm_reranker, "_BACKGROUND_RERANK_EXECUTOR",
        SimpleNamespace(submit=lambda refresh: refresh()),
    )
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port or 443))
        ],
    )

    with transaction() as con:
        con.execute("UPDATE candidates SET status='excluded'")
        con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source) VALUES(?,?,?,?,?)",
            ("Anchor Read", "Anchor Author", 5.0, "2026-09-15", "test"),
        )
        a1 = _candidate(con, "Repeat One", "Repeat Author", score=84.0)
        a2 = _candidate(con, "Repeat Two", "Repeat Author", score=83.0)
        diverse = _candidate(con, "Fresh Voice", "Fresh Author", score=80.5)
        a3 = _candidate(con, "Repeat Three", "Repeat Author", score=80.0)
        vectors = {
            int(a1["id"]): np.asarray([1.0, 0.0, 0.0, 0.0], dtype=np.float32),
            int(a2["id"]): np.asarray([0.0, 1.0, 0.0, 0.0], dtype=np.float32),
            int(diverse["id"]): np.asarray([0.0, 0.0, 1.0, 0.0], dtype=np.float32),
            int(a3["id"]): np.asarray([0.0, 0.0, 0.0, 1.0], dtype=np.float32),
        }
        _set_embeddings(con, [a1, a2, diverse, a3], vectors)
        con.executemany(
            "INSERT INTO settings(key,value,secret) VALUES(?,?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value,secret=excluded.secret",
            [
                ("llm_rerank_enabled", "1", 0),
                ("llm_rerank_provider", "openai", 0),
                ("llm_rerank_api_url", "https://api.example.com/v1/chat/completions", 0),
                ("llm_rerank_api_key", seal("sk-test-rerank-order"), 1),
                ("llm_rerank_model", "gpt-4o-mini", 0),
            ],
        )

    class _FakeLLMResponse:
        status_code = 200
        headers: dict[str, str] = {}

        def raise_for_status(self) -> None:
            return None

        def iter_bytes(self):
            yield json.dumps(self.json()).encode("utf-8")

        def close(self) -> None:
            return None

        def json(self) -> dict:
            body = {
                "adjustments": [
                    {"id": a3["id"], "delta": 1.0, "reason": "Strong reader match"},
                ]
            }
            return {"choices": [{"message": {"content": json.dumps(body)}}]}

    class _ServingClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def build_request(self, method: str, url: str, **kwargs):
            return {"method": method, "url": str(url), **kwargs}

        def send(self, request, *, stream: bool = False, **kwargs):
            assert stream is True
            return _FakeLLMResponse()

    monkeypatch.setattr(httpx, "Client", _ServingClient)
    with connect() as con:
        tracked_recommendations(
            status="recommended", limit=10, offset=0, connection=con
        )
        served, run_id = tracked_recommendations(
            status="recommended", limit=10, offset=0, connection=con
        )
        record = load_decision_evidence(con, run_id)

    # LLM boosts a3 to 81.0 (ahead of diverse=80.5), then discovery_slate caps Repeat Author at 2
    # by swapping diverse (80.5) into rank 3 ahead of higher-scored a3 (81.0).
    assert [item["id"] for item in served] == [
        a1["id"],
        a2["id"],
        diverse["id"],
        a3["id"],
    ]
    assert served[2]["score"] == 80.5
    assert served[3]["score"] == 81.0
    assert record["decision"]["policy"]["discovery_slate"]["author_repeat_swaps"] == 1

    replayed = replay_decision_evidence(record)
    assert replayed["diagnostics"]["discovery_slate"]["author_repeat_swaps"] == 1
    assert replayed["verification"]["matches_archived"] is True
    assert replayed["verification"]["max_score_drift"] == 0.0
    assert [item["id"] for item in replayed["pools"]["served"]] == [
        item["id"] for item in served
    ]


def test_decision_evidence_replay_matches_archived_for_v3_and_legacy_v2_contributor_policies(
    database,
):
    from afterword_engine.decision_evidence import POLICY_VERSION
    from afterword_engine.discovery_slate import POLICY_VERSION as SLATE_POLICY_VERSION

    with transaction() as con:
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM candidate_quality")
        c1 = _candidate(con, "Excession", "Iain M. Banks", score=88.0)
        c2 = _candidate(con, "Use of Weapons", "Iain M Banks (Goodreads Author)", score=87.0)
        c3 = _candidate(con, "Surface Detail", "Iain M. Banks & Coauthor", score=86.0)
        alt = _candidate(con, "Ancillary Justice", "Ann Leckie", score=85.2)

    with connect() as con:
        served_v3, run_id_v3 = tracked_recommendations(
            status="recommended", limit=10, offset=0, connection=con
        )
        record_v3 = load_decision_evidence(con, run_id_v3)

    assert record_v3["decision"]["policy"]["version"] == POLICY_VERSION
    assert (
        record_v3["decision"]["policy"]["discovery_slate"]["policy_version"]
        == SLATE_POLICY_VERSION
    )
    # v3 contributor keys recognize all 3 Iain M. Banks variants and swap Ann Leckie into rank 3.
    assert [item["id"] for item in served_v3] == [
        c1["id"],
        c2["id"],
        alt["id"],
        c3["id"],
    ]
    verify_v3 = verify_decision_evidence_replay(record_v3)
    assert verify_v3["matches_archived"] is True
    assert verify_v3["max_score_drift"] == 0.0

    # Construct a legacy v2 decision archive where unsplit raw casefold keys did NOT swap c3.
    legacy_decision = json.loads(
        json.dumps(
            {
                k: v
                for k, v in record_v3["decision"].items()
                if k != "vectors" and not k.startswith("_")
            }
        )
    )
    legacy_decision["policy"]["version"] = (
        "rating-kernel-recency-era-confidence-interaction-installation-slate-v2"
    )
    legacy_decision["policy"]["discovery_slate"] = {
        **legacy_decision["policy"]["discovery_slate"],
        "policy_version": "discovery-slate-v1",
        "applied": False,
        "author_repeat_swaps": 0,
        "swaps": [],
    }
    legacy_pool = legacy_decision["pools"]["personalized"]
    legacy_decision["pools"]["final"] = json.loads(json.dumps(legacy_pool))
    legacy_decision["vectors"] = record_v3["decision"]["vectors"]

    verify_legacy = verify_decision_evidence_replay(legacy_decision)
    assert verify_legacy["matches_archived"] is True
    assert verify_legacy["max_score_drift"] == 0.0


def test_undo_feedback_archiving_unlinked_revisions_replay_parity_and_scoped_purge(
    database,
):
    from fastapi.testclient import TestClient
    from auth_helpers import authenticated_headers
    from afterword_engine.main import app

    assert "event_key" not in decision_evidence_module.PROFILE_FIELDS
    assert "source" not in decision_evidence_module.PROFILE_FIELDS

    previous_exploration = settings.exploration_enabled
    settings.exploration_enabled = False
    try:
        vec = np.asarray([0.6, 0.2, -0.4], dtype=np.float32)
        with transaction() as con:
            con.execute("UPDATE candidates SET status='excluded'")
            unexposed = _candidate(con, "Never Exposed Candidate", "U. Writer", score=65.0)
            con.execute(
                "UPDATE candidates SET status='saved' WHERE id=?", (unexposed["id"],)
            )
            # Unlinked undo-feedback on a candidate with zero archived run evidence is ignored.
            assert (
                decision_evidence_module.archive_recommendation_event(
                    con,
                    event_key="undo-feedback:999999",
                    run_id=None,
                    candidate_id=unexposed["id"],
                    event_type="save",
                    value=None,
                    source="ui_undo",
                    occurred_at="2026-10-01T00:00:00+00:00",
                )
                is None
            )

            # Seed 6 5-star reads on Solar myth and 6 1-star reads on Dark thriller so personalization applies,
            # then add an accidental shortlist + undo on each 1-star book to ensure PROFILE_FIELDS replay parity
            # keeps negative-id undo compensations strictly below the 1-star read signal.
            seeded_cands = []
            for idx in range(6):
                pos_cand = _candidate(con, f"Positive Read {idx}", f"Solar Writer {idx}", score=70.0)
                neg_cand = _candidate(con, f"Negative Read {idx}", f"Dark Writer {idx}", score=70.0)
                con.execute(
                    "UPDATE candidates SET status='excluded', genres=? WHERE id=?",
                    (json.dumps(["Solar myth"]), pos_cand["id"]),
                )
                con.execute(
                    "UPDATE candidates SET status='saved', genres=? WHERE id=?",
                    (json.dumps(["Dark thriller"]), neg_cand["id"]),
                )
                con.execute(
                    "INSERT INTO recommendation_events(event_key,candidate_id,event_type,value,source,occurred_at) "
                    "VALUES(?,?,'read',5.0,'read_import','2026-10-01T10:00:00+00:00')",
                    (f"seed-pos-read:{idx}", pos_cand["id"]),
                )
                con.execute(
                    "INSERT INTO recommendation_events(event_key,candidate_id,event_type,value,source,occurred_at) "
                    "VALUES(?,?,'read',1.0,'read_import','2026-10-01T10:00:00+00:00')",
                    (f"seed-neg-read:{idx}", neg_cand["id"]),
                )
                # Newer undo-feedback save compensation on the 1-star book must not flip Dark thriller positive!
                con.execute(
                    "INSERT INTO recommendation_events(event_key,candidate_id,event_type,value,source,occurred_at) "
                    "VALUES(?,?,'save',NULL,'ui_undo','2026-10-15T10:00:00+00:00')",
                    (f"undo-feedback:seed-{idx}", neg_cand["id"]),
                )
                seeded_cands.extend((pos_cand, neg_cand))

            live_dark = _candidate(con, "Live Dark Candidate", "L. Dark", score=80.0)
            live_solar = _candidate(con, "Live Solar Candidate", "L. Solar", score=79.5)
            shared_cand = _candidate(con, "Shared Undo Candidate", "S. Shared", score=78.0)
            con.execute(
                "UPDATE candidates SET genres=? WHERE id=?",
                (json.dumps(["Dark thriller"]), live_dark["id"]),
            )
            con.execute(
                "UPDATE candidates SET genres=? WHERE id=?",
                (json.dumps(["Solar myth"]), live_solar["id"]),
            )
            all_cands = [*seeded_cands, live_dark, live_solar, shared_cand]
            _set_embeddings(con, all_cands, {item["id"]: vec for item in all_cands})

        with connect() as con:
            served_one, run_one = tracked_recommendations(
                status="recommended", limit=10, offset=0, connection=con
            )
        # Solar myth outranks Dark thriller despite newer undo-feedback 'save' compensations on Dark thriller!
        assert served_one[0]["id"] == live_solar["id"]

        with connect() as con:
            record_one_initial = load_decision_evidence(con, run_one)
        replayed_one = replay_decision_evidence(record_one_initial)
        assert replayed_one["verification"]["matches_archived"] is True
        assert replayed_one["verification"]["max_score_drift"] == 0.0
        assert any(
            int(item["id"]) < 0
            for item in record_one_initial["decision"]["interaction_profile"]
        )

        # Also verify legacy pre-existing PROFILE_FIELDS snapshots (with positive ids) maintain exact replay parity.
        legacy_snapshot_events = [
            {
                "id": 900 + i,
                "candidate_id": seeded_cands[i]["id"],
                "event_type": "save" if i % 2 == 0 else "reject",
                "value": None,
                "occurred_at": "2026-10-05T12:00:00+00:00",
                "title": seeded_cands[i]["title"],
                "author": seeded_cands[i]["author"],
                "genres": json.dumps(["Solar myth" if i % 2 == 0 else "Dark thriller"]),
                "description": seeded_cands[i]["description"],
                "release_date": "2026-11-01",
            }
            for i in range(12)
        ]
        legacy_pool_in = [dict(live_dark), dict(live_solar)]
        legacy_pers, legacy_diag = personalize_recommendations(
            legacy_pool_in,
            legacy_snapshot_events,
            now=datetime.fromisoformat("2026-10-20T12:00:00+00:00"),
        )
        with connect() as con:
            legacy_ev = build_decision_evidence(
                con,
                base_pool=legacy_pool_in,
                personalized_pool=legacy_pers,
                final_pool=legacy_pers,
                interaction_events=legacy_snapshot_events,
                cached_vectors={live_dark["id"]: vec, live_solar["id"]: vec},
                ranking_metadata=legacy_diag,
                discovery_slate_metadata={"applied": False, "reason": "no_qualifying_swaps"},
                request_context={
                    "status": "recommended",
                    "limit": 10,
                    "offset": 0,
                    "ranking_at": "2026-10-20T12:00:00+00:00",
                    "exploration_enabled": False,
                },
            )
        legacy_run = create_recommendation_run(legacy_pers, decision_evidence=legacy_ev)
        with connect() as con:
            assert verify_decision_evidence_replay(load_decision_evidence(con, legacy_run))[
                "matches_archived"
            ] is True

        # Serve a second run exposing shared_cand and live_dark to test run-scoped vs shared unlinked undos.
        with transaction() as con:
            ev_two = _build(
                con,
                [shared_cand, live_dark],
                [],
                {shared_cand["id"]: vec, live_dark["id"]: vec},
            )
        run_two = create_recommendation_run([shared_cand, live_dark], decision_evidence=ev_two)

        with TestClient(app, headers=authenticated_headers()) as client:
            # 1. Run-linked save -> restore -> undo on live_dark in run_one
            save_one = client.post(
                f"/api/recommendations/{live_dark['id']}/feedback",
                json={"action": "save", "run_id": run_one},
            ).json()
            restore_one = client.post(
                f"/api/recommendations/{live_dark['id']}/feedback",
                json={"action": "restore"},
            ).json()
            assert (
                client.post(
                    f"/api/recommendations/{live_dark['id']}/undo",
                    json={"decision_id": restore_one["decision_id"]},
                ).status_code
                == 200
            )

            # 2. Unlinked save -> undo on shared_cand (exposed in both run_one and run_two)
            unlinked_save = client.post(
                f"/api/recommendations/{shared_cand['id']}/feedback",
                json={"action": "save"},
            ).json()
            assert (
                client.post(
                    f"/api/recommendations/{shared_cand['id']}/undo",
                    json={"decision_id": unlinked_save["decision_id"]},
                ).status_code
                == 200
            )

            # 3. Run-linked save in run_one -> unlinked undo recorded directly to verify targeted purge
            targeted_save = client.post(
                f"/api/recommendations/{live_solar['id']}/feedback",
                json={"action": "save", "run_id": run_one},
            ).json()
            with transaction() as con:
                record_event_in_connection(
                    con,
                    event_key=f"undo-feedback:{targeted_save['decision_id']}",
                    candidate_id=live_solar["id"],
                    event_type="restore",
                    run_id=None,
                    source="ui_undo",
                )

        undo_restore_key = f"undo-feedback:{restore_one['decision_id']}"
        undo_shared_key = f"undo-feedback:{unlinked_save['decision_id']}"
        undo_targeted_key = f"undo-feedback:{targeted_save['decision_id']}"
        save_one_key = f"feedback:{save_one['decision_id']}"

        with connect() as con:
            ev_run_one = load_decision_evidence(con, run_one)
            ev_run_two = load_decision_evidence(con, run_two)

        run_one_event_pairs = [
            (item["event_key"], item["revision"], item["source"])
            for item in ev_run_one["events"]
        ]
        # Includes run_one's save (rev 1), its run_id IS NULL retraction (rev 2), restored undo-feedback,
        # shared unlinked undo-feedback, and targeted unlinked undo-feedback.
        assert (save_one_key, 1, "ui") in run_one_event_pairs
        assert (save_one_key, 2, "ui") in run_one_event_pairs
        assert (undo_restore_key, 1, "ui_undo") in run_one_event_pairs
        assert (undo_shared_key, 1, "ui_undo") in run_one_event_pairs
        assert (undo_targeted_key, 1, "ui_undo") in run_one_event_pairs

        run_two_event_keys = {item["event_key"] for item in ev_run_two["events"]}
        assert undo_shared_key in run_two_event_keys
        assert undo_restore_key not in run_two_event_keys
        assert undo_targeted_key not in run_two_event_keys

        # Purging run_one removes run_one's targeted undo-feedback rows, keeps shared_cand's unlinked undo for run_two,
        # and purging the remaining runs returns recommendation_evidence_budget.used_bytes to 0.
        with transaction() as con:
            purge_recommendation_evidence(con, run_ids=[run_one])
            assert (
                con.execute(
                    "SELECT COUNT(*) FROM recommendation_evidence_events WHERE event_key IN (?,?)",
                    (undo_restore_key, undo_targeted_key),
                ).fetchone()[0]
                == 0
            )
            assert (
                con.execute(
                    "SELECT COUNT(*) FROM recommendation_evidence_events WHERE event_key=?",
                    (undo_shared_key,),
                ).fetchone()[0]
                == 1
            )
            purge_recommendation_evidence(
                con,
                run_ids=[run_two, legacy_run],
                clear_scoring_batches=True,
            )
            assert (
                con.execute(
                    "SELECT COUNT(*) FROM recommendation_evidence_events"
                ).fetchone()[0]
                == 0
            )
            assert (
                con.execute(
                    "SELECT used_bytes FROM recommendation_evidence_budget WHERE id=1"
                ).fetchone()["used_bytes"]
                == 0
            )
    finally:
        settings.exploration_enabled = previous_exploration


def test_unfiltered_requests_reuse_document_hashes_and_embedding_queries_with_direct_fallback(
    database, monkeypatch
):
    import afterword_engine.interaction_personalization as personalization_module
    from afterword_engine.main import overview_payload

    with transaction() as con:
        con.execute("DELETE FROM candidates")
        c1 = _candidate(con, "Reuse Hash One", "Author One", score=86.0)
        c2 = _candidate(con, "Reuse Hash Two", "Author Two", score=84.0)
        c3 = _candidate(con, "Missing Cache Row", "Author Three", score=82.0)
        acted = _candidate(con, "Saved Anchor", "Anchor Author", score=90.0)
        con.execute("UPDATE candidates SET status='saved' WHERE id=?", (acted["id"],))
        acted["status"] = "saved"
        vectors = {
            int(c1["id"]): np.asarray([0.8, 0.6, 0.0], dtype=np.float32),
            int(c2["id"]): np.asarray([0.6, 0.8, 0.0], dtype=np.float32),
            int(acted["id"]): np.asarray([0.7, 0.7, 0.0], dtype=np.float32),
        }
        # Deliberately omit c3 from embeddings to verify negative cache lookups are also reused.
        _set_embeddings(con, [c1, c2, acted], vectors)
        record_event_in_connection(
            con,
            event_key="reuse-hash-save-001",
            candidate_id=int(acted["id"]),
            event_type="save",
            label=1.0,
            label_kind="explicit_feedback",
            confidence=0.8,
        )

    hash_calls: list[str] = []
    real_content_hash = content_hash

    def _counting_hash(text: str) -> str:
        hash_calls.append(text)
        return real_content_hash(text)

    embedding_hash_queries: list[list[int]] = []
    real_embedding_hashes = decision_evidence_module._embedding_hashes

    def _counting_embedding_hashes(con, backend: str, model: str, candidate_ids: list[int]):
        embedding_hash_queries.append(list(candidate_ids))
        return real_embedding_hashes(con, backend, model, candidate_ids)

    config_queries: list[int] = []
    real_embedding_config = decision_evidence_module._embedding_configuration

    def _counting_embedding_config(con):
        config_queries.append(1)
        return real_embedding_config(con)

    monkeypatch.setattr(personalization_module, "content_hash", _counting_hash)
    monkeypatch.setattr(decision_evidence_module, "content_hash", _counting_hash)
    monkeypatch.setattr(
        decision_evidence_module, "_embedding_hashes", _counting_embedding_hashes
    )
    monkeypatch.setattr(
        decision_evidence_module,
        "_embedding_configuration",
        _counting_embedding_config,
    )

    # 1) Unfiltered overview_payload computes content_hash once per candidate and skips duplicate SQL.
    hash_calls.clear()
    embedding_hash_queries.clear()
    config_queries.clear()
    overview = overview_payload(
        include_api_tokens=False, recommendation_limit=10, decision_limit=10
    )
    overview_run_id = overview["recommendation_run_id"]
    assert overview_run_id is not None
    # 4 unique candidates in the pipeline (3 recommended + 1 saved interaction anchor).
    assert len(hash_calls) == 4
    assert embedding_hash_queries == []
    assert config_queries == []

    # 2) Unfiltered tracked_recommendations computes content_hash once per candidate and skips duplicate SQL.
    hash_calls.clear()
    embedding_hash_queries.clear()
    config_queries.clear()
    with connect() as con:
        served, tracked_run_id = tracked_recommendations(
            status="recommended", limit=8, offset=0, connection=con
        )
    assert len(served) == 3
    assert tracked_run_id is not None
    assert len(hash_calls) == 4
    assert embedding_hash_queries == []
    assert config_queries == []

    # 3) Direct build_decision_evidence callers without precomputed metadata fall back lazily.
    hash_calls.clear()
    embedding_hash_queries.clear()
    config_queries.clear()
    with connect() as con:
        direct = build_decision_evidence(
            con,
            base_pool=[c1, c2, c3],
            personalized_pool=[c1, c2, c3],
            final_pool=[c1, c2, c3],
            interaction_events=[],
            cached_vectors={
                int(c1["id"]): vectors[int(c1["id"])],
                int(c2["id"]): vectors[int(c2["id"])],
                int(c3["id"]): np.asarray([1.0, 0.0, 0.0], dtype=np.float32),
            },
            ranking_metadata={},
            discovery_slate_metadata={},
            request_context={"ranking_at": "2026-10-02T19:37:00-07:00"},
        )
    assert direct["capture_status"] == "complete"
    assert len(hash_calls) == 3
    assert len(config_queries) == 1
    assert embedding_hash_queries == [
        sorted([int(c1["id"]), int(c2["id"]), int(c3["id"])])
    ]
    by_entity = {
        int(item["entity_id"]): item for item in direct["_vector_artifacts"]
    }
    assert by_entity[int(c1["id"])]["source_hash_status"] == "cache_match"
    assert by_entity[int(c3["id"])]["source_hash_status"] == "cache_row_missing"


def test_identity_hash_computed_once_per_candidate_across_provenance_manifest_and_exposures(
    database, monkeypatch
):
    batch_id = "score-batch-dedupe-1"
    with transaction() as con:
        con.execute("DELETE FROM candidates")
        c1 = _candidate(con, "Identity Once A", "Writer A", score=88.0)
        c2 = _candidate(con, "Identity Once B", "Writer B", score=85.0)
        acted = _candidate(con, "Identity Anchor", "Writer C", score=91.0)
        con.execute("UPDATE candidates SET status='saved' WHERE id=?", (acted["id"],))
        acted["status"] = "saved"

        batch_payload = zlib.compress(b"{}", level=1)
        batch_sha = hashlib.sha256(b"{}").hexdigest()
        con.execute(
            "INSERT INTO scoring_batches("
            "id,schema_version,capture_status,captured_at,payload_encoding,"
            "payload,payload_sha256,payload_bytes,read_count,candidate_count,vector_count"
            ") VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                batch_id,
                1,
                "complete",
                "2026-10-02T18:00:05+00:00",
                "zlib-json",
                batch_payload,
                batch_sha,
                2,
                0,
                2,
                0,
            ),
        )
        for item in (c1, c2):
            cid = int(item["id"])
            id_hash = decision_evidence_module._identity_hash(
                item["title"], item["author"]
            )
            doc_hash = content_hash(document(item))
            con.execute(
                "UPDATE candidates SET score_batch_id=? WHERE id=?",
                (batch_id, cid),
            )
            item["score_batch_id"] = batch_id
            con.execute(
                "INSERT INTO scoring_batch_candidates("
                "batch_id,candidate_id,score,identity_hash,input_content_hash"
                ") VALUES(?,?,?,?,?)",
                (batch_id, cid, float(item["score"]), id_hash, doc_hash),
            )
        vectors = {
            int(c1["id"]): np.asarray([0.9, 0.1, 0.0], dtype=np.float32),
            int(c2["id"]): np.asarray([0.8, 0.2, 0.0], dtype=np.float32),
            int(acted["id"]): np.asarray([0.85, 0.15, 0.0], dtype=np.float32),
        }
        _set_embeddings(con, [c1, c2, acted], vectors)
        record_event_in_connection(
            con,
            event_key="identity-once-save-001",
            candidate_id=int(acted["id"]),
            event_type="save",
            label=1.0,
            label_kind="explicit_feedback",
            confidence=0.8,
        )

    identity_calls: list[tuple[str, str]] = []
    real_identity_hash = decision_evidence_module._identity_hash

    def _counting_identity_hash(title, author) -> str:
        identity_calls.append((str(title or ""), str(author or "")))
        return real_identity_hash(title, author)

    monkeypatch.setattr(
        decision_evidence_module, "_identity_hash", _counting_identity_hash
    )

    with connect() as con:
        served, run_id = tracked_recommendations(
            status="recommended", limit=10, offset=0, connection=con
        )
        loaded = load_decision_evidence(con, run_id)
        manifest_rows = con.execute(
            "SELECT candidate_id, identity_hash FROM recommendation_run_evidence_candidates WHERE run_id=?",
            (run_id,),
        ).fetchall()

    assert len(served) == 2
    # Exactly 3 unique candidates (c1, c2, acted) -> 3 total _identity_hash calls across
    # _base_score_provenance, _candidate_identities, and archive_served_exposures.
    assert len(identity_calls) == 3
    assert loaded["decision"]["base_score_provenance"]["replayable_candidate_count"] == 2
    assert len(manifest_rows) == 3
    assert len(loaded["served_exposures"]) == 2
    manifest_by_id = {int(r["candidate_id"]): str(r["identity_hash"]) for r in manifest_rows}
    for exposure in loaded["served_exposures"]:
        assert exposure["identity_hash"] == manifest_by_id[int(exposure["candidate_id"])]


def test_archived_exposures_skip_noop_rotation_setting_lookup_and_reuse_budget_result(
    database, monkeypatch
):
    run_id = "quota-fast-path-run"
    with transaction() as con:
        candidates = [
            _candidate(con, f"Quota Fast Path {index}", f"Author {index}")
            for index in range(3)
        ]
        con.execute(
            "INSERT INTO recommendation_runs(id,policy,policy_version,candidate_count,metadata) "
            "VALUES(?,?,?,?,?)",
            (run_id, "fixture", "fixture-v1", len(candidates), '{"status":"recommended","offset":0}'),
        )

    budget_reads = 0
    setting_reads = 0
    real_used_bytes = decision_evidence_module._evidence_used_bytes
    real_rotation_setting = decision_evidence_module.is_evidence_rotation_enabled

    def _count_rotation_setting(connection=None):
        nonlocal setting_reads
        setting_reads += 1
        return real_rotation_setting(connection)

    def _count_budget_reads(connection):
        nonlocal budget_reads
        budget_reads += 1
        return real_used_bytes(connection)

    monkeypatch.setattr(
        decision_evidence_module, "_evidence_used_bytes", _count_budget_reads
    )
    monkeypatch.setattr(
        decision_evidence_module,
        "is_evidence_rotation_enabled",
        _count_rotation_setting,
    )

    with connect() as con:
        archived = archive_served_exposures(
            con,
            run_id=run_id,
            recommendations=candidates,
            presented_at="2026-12-02T12:00:00+00:00",
        )

    assert archived == len(candidates)
    # Each check reads the trigger-maintained counter once. Under the high
    # watermark, rotation returns before checking the setting, and the caller
    # uses that returned counter without a second read.
    assert setting_reads == 0
    assert budget_reads == len(candidates)
    with connect() as con:
        rows = con.execute(
            "SELECT candidate_id FROM recommendation_evidence_exposures "
            "WHERE run_id=? ORDER BY rank",
            (run_id,),
        ).fetchall()
        assert [int(row["candidate_id"]) for row in rows] == [
            int(item["id"]) for item in candidates
        ]


def test_archived_exposures_still_rotate_at_high_watermark(database, monkeypatch):
    monkeypatch.setattr(
        decision_evidence_module, "MAX_STORED_EVIDENCE_BYTES", 10_000
    )
    monkeypatch.setattr(
        decision_evidence_module, "is_evidence_rotation_enabled", lambda _con=None: False
    )
    run_id = "quota-high-watermark-run"
    with transaction() as con:
        candidates = [
            _candidate(con, f"Quota Threshold {index}", f"Author {index}")
            for index in range(2)
        ]
        con.execute(
            "INSERT INTO recommendation_runs(id,policy,policy_version,candidate_count,metadata) "
            "VALUES(?,?,?,?,?)",
            (run_id, "fixture", "fixture-v1", len(candidates), '{"status":"recommended","offset":0}'),
        )
        con.execute(
            "UPDATE recommendation_evidence_budget SET used_bytes=? WHERE id=1",
            (decision_evidence_module.evidence_high_watermark_bytes(),),
        )

    rotation_calls = 0
    real_rotate = decision_evidence_module.rotate_recommendation_evidence_if_needed

    def _count_rotation(*args, **kwargs):
        nonlocal rotation_calls
        rotation_calls += 1
        return real_rotate(*args, **kwargs)

    monkeypatch.setattr(
        decision_evidence_module,
        "rotate_recommendation_evidence_if_needed",
        _count_rotation,
    )

    with connect() as con:
        archived = archive_served_exposures(
            con,
            run_id=run_id,
            recommendations=candidates,
            presented_at="2026-12-02T12:00:00+00:00",
        )

    assert archived == len(candidates)
    # With rotation disabled and usage at the high watermark, every exposure
    # still receives the same per-row rotation/quota decision as before.
    assert rotation_calls == len(candidates)


def test_raw_json_reused_once_when_unmodified_and_reencoded_on_mutation(
    database, monkeypatch
):
    canonical_calls: list[int] = []
    real_canonical_json = decision_evidence_module._canonical_json

    def _counting_canonical_json(value) -> bytes:
        encoded = real_canonical_json(value)
        canonical_calls.append(len(encoded))
        return encoded

    monkeypatch.setattr(
        decision_evidence_module, "_canonical_json", _counting_canonical_json
    )

    vector = np.asarray([0.6, 0.8, 0.0], dtype=np.float32)
    with transaction() as con:
        c1 = _candidate(con, "Single JSON One", "Author J1", score=83.0)
        c2 = _candidate(con, "Single JSON Two", "Author J2", score=79.0)
        _set_embeddings(
            con,
            [c1, c2],
            {int(c1["id"]): vector, int(c2["id"]): vector},
        )

        # 1) Unmodified complete snapshot executes _canonical_json once across build + persist.
        canonical_calls.clear()
        ev_clean = _build(
            con,
            [c1, c2],
            [],
            {int(c1["id"]): vector, int(c2["id"]): vector},
        )
        assert len(canonical_calls) == 1
        con.execute(
            "INSERT INTO recommendation_runs(id,policy,policy_version,candidate_count) VALUES('raw-clean','p','v1',2)"
        )
        assert persist_run_evidence(con, run_id="raw-clean", evidence=ev_clean) == "complete"
        assert len(canonical_calls) == 1

        # 2) Top-level field mutation triggers re-encoding in persist_run_evidence.
        canonical_calls.clear()
        ev_top = _build(
            con,
            [c1, c2],
            [],
            {int(c1["id"]): vector, int(c2["id"]): vector},
        )
        assert len(canonical_calls) == 1
        ev_top["captured_at"] = "2026-01-01T00:00:00+00:00"
        con.execute(
            "INSERT INTO recommendation_runs(id,policy,policy_version,candidate_count) VALUES('raw-top','p','v1',2)"
        )
        assert persist_run_evidence(con, run_id="raw-top", evidence=ev_top) == "complete"
        assert len(canonical_calls) == 2

        # 3) Nested dict/list mutation triggers re-encoding without touching top-level keys.
        canonical_calls.clear()
        ev_nested = _build(
            con,
            [c1, c2],
            [],
            {int(c1["id"]): vector, int(c2["id"]): vector},
        )
        assert len(canonical_calls) == 1
        ev_nested["request_context"]["limit"] = 5
        ev_nested["pools"]["final"].reverse()
        con.execute(
            "INSERT INTO recommendation_runs(id,policy,policy_version,candidate_count) VALUES('raw-nested','p','v1',2)"
        )
        assert persist_run_evidence(con, run_id="raw-nested", evidence=ev_nested) == "complete"
        assert len(canonical_calls) == 2

        # 4) Shallow-copied dict triggers re-encoding.
        canonical_calls.clear()
        ev_orig = _build(
            con,
            [c1, c2],
            [],
            {int(c1["id"]): vector, int(c2["id"]): vector},
        )
        assert len(canonical_calls) == 1
        ev_copy = dict(ev_orig)
        ev_copy["captured_at"] = "2026-02-02T00:00:00+00:00"
        con.execute(
            "INSERT INTO recommendation_runs(id,policy,policy_version,candidate_count) VALUES('raw-copy','p','v1',2)"
        )
        assert persist_run_evidence(con, run_id="raw-copy", evidence=ev_copy) == "complete"
        assert len(canonical_calls) == 2

    with connect() as con:
        loaded_top = load_decision_evidence(con, "raw-top")
        loaded_nested = load_decision_evidence(con, "raw-nested")
        loaded_copy = load_decision_evidence(con, "raw-copy")

    assert loaded_top["decision"]["captured_at"] == "2026-01-01T00:00:00+00:00"
    assert loaded_nested["decision"]["request_context"]["limit"] == 5
    assert [int(i["id"]) for i in loaded_nested["decision"]["pools"]["final"]] == [
        int(c2["id"]),
        int(c1["id"]),
    ]
    assert loaded_copy["decision"]["captured_at"] == "2026-02-02T00:00:00+00:00"


def test_base_snapshot_indexing_reuses_pool_pass_and_keeps_duplicate_ids(database, monkeypatch):
    with connect() as con:
        candidate = _candidate(con, "Duplicate Snapshot", "Same Writer", score=75.0)
        candidate_id = int(candidate["id"])
        first = {
            **candidate,
            "id": np.int64(candidate_id),
            "score_batch_id": "first-batch",
        }
        last = {
            **candidate,
            "id": str(candidate_id),
            "score": 74.0,
            "score_batch_id": "last-batch",
        }
        invalid = {
            **candidate,
            "id": "invalid-id",
            "title": "Invalid Snapshot",
            "score_batch_id": "ignored-invalid-batch",
        }

        observed = {}
        original_provenance = decision_evidence_module._base_score_provenance

        def capture_preindexed_base(
            connection, by_id, batch_ids, actual_document_hashes, **kwargs
        ):
            observed["by_id"] = by_id
            observed["batch_ids"] = batch_ids
            return original_provenance(
                connection, by_id, batch_ids, actual_document_hashes, **kwargs
            )

        monkeypatch.setattr(
            decision_evidence_module,
            "_base_score_provenance",
            capture_preindexed_base,
        )
        evidence = _build(con, [first, last, invalid], [], {})

    assert evidence["capture_status"] == "complete"
    assert observed["by_id"][int(candidate["id"])] is last
    assert observed["batch_ids"] == {"first-batch", "last-batch"}

    raw = json.loads(evidence["_raw_json"])
    pools = raw["pools"]
    assert [item["id"] for item in pools["base"]] == [
        candidate_id, str(candidate_id), "invalid-id"
    ]
    assert pools["personalized"][:2] == [
        {"id": candidate_id, "score": 75.0},
        {"id": str(candidate_id)},
    ]
    assert pools["personalized"][2]["id"] == "invalid-id"

    provenance = raw["base_score_provenance"]
    assert provenance["candidate_count"] == 1
    assert provenance["candidates"] == [
        {
            "candidate_id": candidate["id"],
            "score_batch_id": "last-batch",
            "status": "batch_missing",
            "score_matches_batch": False,
            "identity_matches_batch": False,
            "input_freshness": "unknown",
        }
    ]


def test_shelf_match_indexing_hydrates_compact_deltas_without_mutating_tracked_state_or_decompressing_on_purge(
    database, monkeypatch
):
    canonical_calls: list[int] = []
    real_canonical_json = decision_evidence_module._canonical_json

    def _counting_canonical_json(value) -> bytes:
        encoded = real_canonical_json(value)
        canonical_calls.append(len(encoded))
        return encoded

    identity_calls: list[tuple[str, str]] = []
    real_identity_hash = decision_evidence_module._identity_hash

    def _counting_identity_hash(title, author) -> str:
        identity_calls.append((str(title or ""), str(author or "")))
        return real_identity_hash(title, author)

    content_hash_calls: list[str] = []
    real_content_hash = decision_evidence_module.content_hash

    def _counting_content_hash(text: str) -> str:
        content_hash_calls.append(text)
        return real_content_hash(text)

    monkeypatch.setattr(decision_evidence_module, "_canonical_json", _counting_canonical_json)
    monkeypatch.setattr(decision_evidence_module, "_identity_hash", _counting_identity_hash)
    monkeypatch.setattr(decision_evidence_module, "content_hash", _counting_content_hash)

    vector = np.asarray([0.6, 0.8, 0.0], dtype=np.float32)
    with transaction() as con:
        shelf_cand = _candidate(
            con,
            "Compact Delta Shelf Book: The Hidden Chapters",
            "Delta Writer",
            score=89.0,
        )
        shelf_cand["explanation"] = json.dumps(
            ["Strong match", "On your Goodreads to-read shelf"]
        )
        shelf_cand["shelf_boost"] = 10.0
        shelf_cand["on_goodreads_to_read"] = True
        con.execute(
            "UPDATE candidates SET explanation=? WHERE id=?",
            (shelf_cand["explanation"], int(shelf_cand["id"])),
        )
        stage_only_cand = _candidate(
            con,
            "Stage Delta Hydrated Book: The Lost Notebooks",
            "Stage Writer",
            score=84.0,
        )
        other_cand = _candidate(con, "Non Shelf Companion", "Other Writer", score=81.0)
        _set_embeddings(
            con,
            [shelf_cand, stage_only_cand, other_cand],
            {
                int(shelf_cand["id"]): vector,
                int(stage_only_cand["id"]): vector,
                int(other_cand["id"]): vector,
            },
        )

        # Build v2 evidence where personalized & final pools have modified scores (compact stage deltas),
        # and stage_only_cand gains shelf explanation only in final_pool's compact stage delta.
        personalized_shelf = dict(shelf_cand, score=90.5)
        final_shelf = dict(shelf_cand, score=91.0)
        final_stage_only = dict(
            stage_only_cand,
            score=86.0,
            explanation=["On your Goodreads to-read shelf", "Stage boost"],
        )
        ev = decision_evidence_module.build_decision_evidence(
            con,
            base_pool=[shelf_cand, stage_only_cand, other_cand],
            personalized_pool=[personalized_shelf, stage_only_cand, other_cand],
            final_pool=[final_shelf, final_stage_only, other_cand],
            interaction_events=[],
            cached_vectors={
                int(shelf_cand["id"]): vector,
                int(stage_only_cand["id"]): vector,
                int(other_cand["id"]): vector,
            },
            ranking_metadata={},
            discovery_slate_metadata={},
            request_context={},
        )
        assert ev["schema_version"] == 2
        assert isinstance(ev["pools"], decision_evidence_module._TrackedDict)
        assert isinstance(ev["pools"]["final"], decision_evidence_module._TrackedList)
        assert "title" not in ev["pools"]["final"][0]
        assert "title" not in ev["pools"]["final"][1]
        assert ev["_raw_json_state"].dirty is False

        canonical_calls.clear()
        identity_calls.clear()
        content_hash_calls.clear()

        con.execute(
            "INSERT INTO recommendation_runs(id, policy, policy_version, candidate_count) "
            "VALUES('compact-shelf-run', 'p', 'v1', 3)"
        )
        decision_evidence_module.archive_served_exposures(
            con,
            run_id="compact-shelf-run",
            recommendations=[final_shelf, other_cand],
            presented_at="2026-10-02T19:37:00+00:00",
            identity_hashes=ev.get("_identity_hashes"),
        )
        # Exactly 2 _canonical_json calls for the 2 exposure snapshots, zero extra for shelf match keys.
        assert len(canonical_calls) == 2
        assert identity_calls == []
        assert content_hash_calls == []

        canonical_calls.clear()
        assert persist_run_evidence(con, run_id="compact-shelf-run", evidence=ev) == "complete"

        # Shelf-key indexing must not dirty _raw_json_state or invoke canonical/hash helpers.
        assert ev["_raw_json_state"].dirty is False
        assert canonical_calls == []
        assert identity_calls == []
        assert content_hash_calls == []

        run_kinds = {
            str(r[0])
            for r in con.execute(
                "SELECT DISTINCT key_kind FROM recommendation_run_shelf_matches WHERE run_id='compact-shelf-run'"
            ).fetchall()
        }
        exposure_kinds = {
            str(r[0])
            for r in con.execute(
                "SELECT DISTINCT key_kind FROM recommendation_exposure_shelf_matches WHERE run_id='compact-shelf-run'"
            ).fetchall()
        }
        from afterword_engine.shelf_evidence_index import encode_shelf_match_key

        assert run_kinds == {"exact", "prefix", "candidate"}
        assert exposure_kinds == {"exact", "prefix", "candidate"}
        assert {
            str(r[0])
            for r in con.execute(
                "SELECT DISTINCT shelf_provider FROM recommendation_run_shelf_matches "
                "WHERE run_id='compact-shelf-run'"
            ).fetchall()
        } == {"goodreads"}
        assert {
            str(r[0])
            for r in con.execute(
                "SELECT DISTINCT shelf_provider FROM recommendation_exposure_shelf_matches "
                "WHERE run_id='compact-shelf-run'"
            ).fetchall()
        } == {"goodreads"}

        # Verify stage_only_cand's compact delta in final_pool was hydrated from pools["base"]!
        stage_prefix_key = encode_shelf_match_key(
            ("set:stage writer", "stage delta hydrated book")
        )
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_run_shelf_matches "
                "WHERE run_id='compact-shelf-run' AND key_kind='prefix' AND match_key=?",
                (stage_prefix_key,),
            ).fetchone()
            is not None
        )

        # Delete candidates so purge relies solely on archived shelf match index keys (bare prefix match!).
        con.execute(
            "DELETE FROM candidates WHERE id IN (?, ?)",
            (int(shelf_cand["id"]), int(stage_only_cand["id"])),
        )

    monkeypatch.setattr(
        zlib,
        "decompress",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("zlib.decompress must not be called during indexed shelf purge")
        ),
    )
    with transaction() as con:
        purged = decision_evidence_module.purge_recommendation_evidence(
            con,
            shelf_items=[{"title": "Compact Delta Shelf Book", "author": "Delta Writer"}],
        )
        assert purged["runs_removed"] == 1
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_runs WHERE id='compact-shelf-run'"
            ).fetchone()
            is not None
        )
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_run_evidence WHERE run_id='compact-shelf-run'"
            ).fetchone()
            is None
        )
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_evidence_exposures "
                "WHERE run_id='compact-shelf-run' AND candidate_id=?",
                (int(shelf_cand["id"]),),
            ).fetchone()
            is None
        )
        assert (
            con.execute(
                "SELECT COUNT(*) FROM recommendation_exposure_shelf_matches "
                "WHERE run_id='compact-shelf-run'"
            ).fetchone()[0]
            == 0
        )


def test_compact_stage_deltas_and_legacy_v1_v2_replay_parity(database):
    with transaction() as con:
        con.execute("DELETE FROM candidates")
        b1 = _candidate(con, "Delta Repeat One", "Same Writer", score=85.0)
        b2 = _candidate(con, "Delta Repeat Two", "Same Writer", score=84.0)
        b3 = _candidate(con, "Delta Diverse", "Other Writer", score=81.0)
        b4 = _candidate(con, "Delta Repeat Three", "Same Writer", score=80.5)
        acted = _candidate(con, "Saved Reader Match", "Other Writer", score=92.0)
        con.execute("UPDATE candidates SET status='saved' WHERE id=?", (acted["id"],))
        acted["status"] = "saved"

        vectors = {
            int(b1["id"]): np.asarray([1.0, 0.0, 0.0, 0.0], dtype=np.float32),
            int(b2["id"]): np.asarray([0.9, 0.1, 0.0, 0.0], dtype=np.float32),
            int(b3["id"]): np.asarray([0.0, 1.0, 0.0, 0.0], dtype=np.float32),
            int(b4["id"]): np.asarray([0.8, 0.2, 0.0, 0.0], dtype=np.float32),
            int(acted["id"]): np.asarray([0.0, 1.0, 0.0, 0.0], dtype=np.float32),
        }
        _set_embeddings(con, [b1, b2, b3, b4, acted], vectors)
        record_event_in_connection(
            con,
            event_key="compact-delta-save-001",
            candidate_id=int(acted["id"]),
            event_type="save",
            label=1.0,
            label_kind="explicit_feedback",
            confidence=0.8,
        )

    with connect() as con:
        served, compact_run_id = tracked_recommendations(
            status="recommended", limit=10, offset=0, connection=con
        )
        raw_blob = con.execute(
            "SELECT payload FROM recommendation_run_evidence WHERE run_id=?",
            (compact_run_id,),
        ).fetchone()["payload"]
        raw_archived = json.loads(zlib.decompress(bytes(raw_blob)).decode("utf-8"))
        loaded_compact = load_decision_evidence(con, compact_run_id)

    assert len(served) == 4
    # Base pool retains full catalog snapshot fields, while stage pools store compact deltas.
    for entry in raw_archived["pools"]["base"]:
        assert "title" in entry and "author" in entry and "description" in entry
    allowed_delta_keys = {"id", "score", "explanation", "fatigue_penalty", "propensity"}
    for stage_name in ("personalized", "final"):
        for entry in raw_archived["pools"][stage_name]:
            assert set(entry).issubset(allowed_delta_keys)
            assert "title" not in entry
            assert "description" not in entry

    # load_decision_evidence hydrates compact deltas back into full candidate snapshots.
    for stage_name in ("personalized", "final"):
        for entry in loaded_compact["decision"]["pools"][stage_name]:
            assert "title" in entry and "author" in entry and "description" in entry

    # 1) Compact stage-delta archive replays with zero drift (both hydrated and raw unhydrated).
    compact_ver = verify_decision_evidence_replay(loaded_compact)
    assert compact_ver["matches_archived"] is True
    assert compact_ver["max_score_drift"] == 0.0

    raw_unhydrated_decision = {
        **loaded_compact["decision"],
        "pools": raw_archived["pools"],
    }
    raw_compact_ver = verify_decision_evidence_replay(raw_unhydrated_decision)
    assert raw_compact_ver["matches_archived"] is True
    assert raw_compact_ver["max_score_drift"] == 0.0

    # 2) Legacy v2 full-pool archive (28-field dicts in personalized & final) replays with zero drift.
    with transaction() as con:
        legacy_v2_payload = {
            **raw_archived,
            "pools": {
                "base": loaded_compact["decision"]["pools"]["base"],
                "personalized": loaded_compact["decision"]["pools"]["personalized"],
                "final": loaded_compact["decision"]["pools"]["final"],
            },
        }
        legacy_v2_raw = decision_evidence_module._canonical_json(legacy_v2_payload)
        legacy_v2_packed = zlib.compress(legacy_v2_raw, level=1)
        vector_count = con.execute(
            "SELECT COUNT(*) FROM recommendation_run_evidence_vectors WHERE run_id=?",
            (compact_run_id,),
        ).fetchone()[0]
        con.execute(
            "INSERT INTO recommendation_runs(id,policy,policy_version,candidate_count) VALUES('legacy-v2-full','p','v2',4)"
        )
        con.execute(
            "INSERT INTO recommendation_run_evidence("
            "run_id,schema_version,capture_status,captured_at,payload_encoding,"
            "payload,payload_sha256,payload_bytes,vector_count"
            ") VALUES(?,?,?,?,?,?,?,?,?)",
            (
                "legacy-v2-full",
                2,
                "complete",
                raw_archived["captured_at"],
                "zlib-json",
                legacy_v2_packed,
                hashlib.sha256(legacy_v2_raw).hexdigest(),
                len(legacy_v2_raw),
                int(vector_count),
            ),
        )
        con.execute(
            "INSERT INTO recommendation_run_evidence_vectors(run_id,entity_type,entity_id,artifact_hash) "
            "SELECT 'legacy-v2-full',entity_type,entity_id,artifact_hash "
            "FROM recommendation_run_evidence_vectors WHERE run_id=?",
            (compact_run_id,),
        )

        # 3) Legacy v1 full-pool archive (schema_version=1, no stage_inputs) replays with zero drift.
        legacy_v1_payload = {
            k: v for k, v in legacy_v2_payload.items() if k != "stage_inputs"
        }
        legacy_v1_payload["schema_version"] = 1
        legacy_v1_raw = decision_evidence_module._canonical_json(legacy_v1_payload)
        legacy_v1_packed = zlib.compress(legacy_v1_raw, level=1)
        con.execute(
            "INSERT INTO recommendation_runs(id,policy,policy_version,candidate_count) VALUES('legacy-v1-full','p','v1',4)"
        )
        con.execute(
            "INSERT INTO recommendation_run_evidence("
            "run_id,schema_version,capture_status,captured_at,payload_encoding,"
            "payload,payload_sha256,payload_bytes,vector_count"
            ") VALUES(?,?,?,?,?,?,?,?,?)",
            (
                "legacy-v1-full",
                1,
                "complete",
                raw_archived["captured_at"],
                "zlib-json",
                legacy_v1_packed,
                hashlib.sha256(legacy_v1_raw).hexdigest(),
                len(legacy_v1_raw),
                int(vector_count),
            ),
        )
        con.execute(
            "INSERT INTO recommendation_run_evidence_vectors(run_id,entity_type,entity_id,artifact_hash) "
            "SELECT 'legacy-v1-full',entity_type,entity_id,artifact_hash "
            "FROM recommendation_run_evidence_vectors WHERE run_id=?",
            (compact_run_id,),
        )

    with connect() as con:
        loaded_v2_full = load_decision_evidence(con, "legacy-v2-full")
        loaded_v1_full = load_decision_evidence(con, "legacy-v1-full")

    v2_ver = verify_decision_evidence_replay(loaded_v2_full)
    assert v2_ver["matches_archived"] is True
    assert v2_ver["max_score_drift"] == 0.0

    v1_ver = verify_decision_evidence_replay(loaded_v1_full)
    assert v1_ver["matches_archived"] is True
    assert v1_ver["max_score_drift"] == 0.0


def test_three_thousand_candidates_overview_and_tracked_recommendations_complete_under_cap(
    database,
):
    from afterword_engine.main import overview_payload

    rng = np.random.default_rng(42)
    dims = 64
    raw_vecs = rng.standard_normal((3_001, dims)).astype(np.float32)
    raw_vecs /= np.linalg.norm(raw_vecs, axis=1, keepdims=True)
    genre_pool = [
        json.dumps(["Literary fiction", "Contemporary"]),
        json.dumps(["Science fiction", "Space opera"]),
        json.dumps(["History", "Biography"]),
        json.dumps(["Mystery", "Noir"]),
    ]

    with transaction() as con:
        con.execute("DELETE FROM candidates")
        source_id = con.execute(
            "SELECT id FROM sources WHERE is_default=1 LIMIT 1"
        ).fetchone()[0]
        con.execute("UPDATE settings SET value='local' WHERE key='embedding_backend'")
        con.execute(
            "UPDATE settings SET value='hashing-768' WHERE key='embedding_model'"
        )

        candidate_rows = []
        for idx in range(3_000):
            title = f"Catalog Volume {idx:04d}: Chronicles of the Northern Archive"
            author = f"Author {(idx % 600):03d}"
            desc = (
                f"A richly detailed multi-sentence synopsis for {title} by {author}, "
                f"exploring memory, craft, and discovery across generation {(idx % 17) + 1} "
                f"with archival notes, critical context, and thematic resonance."
            )
            score = round(95.0 - (idx * 0.01), 4)
            candidate_rows.append(
                (
                    title,
                    author,
                    desc,
                    genre_pool[idx % len(genre_pool)],
                    score,
                    "recommended",
                    source_id,
                    f"vol-{idx:04d}",
                    "2026-10-01",
                    "day",
                )
            )
        con.executemany(
            "INSERT INTO candidates("
            "title,author,description,genres,score,status,source_id,normalized_key,"
            "release_date,date_kind"
            ") VALUES(?,?,?,?,?,?,?,?,?,?)",
            candidate_rows,
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.85,metadata_confidence=0.75"
        )
        acted = _candidate(con, "Saved Taste Anchor", "Author 001", score=96.0)
        con.execute("UPDATE candidates SET status='saved' WHERE id=?", (acted["id"],))
        record_event_in_connection(
            con,
            event_key="cap-3000-save-001",
            candidate_id=int(acted["id"]),
            event_type="save",
            label=1.0,
            label_kind="explicit_feedback",
            confidence=0.8,
        )

        inserted = con.execute(
            "SELECT id, title, author, genres, description FROM candidates ORDER BY id"
        ).fetchall()
        emb_rows = []
        for idx, row in enumerate(inserted):
            item_dict = {
                "title": row["title"],
                "author": row["author"],
                "genres": json.loads(row["genres"] or "[]"),
                "description": row["description"],
            }
            emb_rows.append(
                (
                    int(row["id"]),
                    vector_blob(raw_vecs[idx]),
                    dims,
                    content_hash(document(item_dict)),
                )
            )
        con.executemany(
            "INSERT INTO embeddings(entity_type,entity_id,backend,model,vector,dimensions,content_hash) "
            "VALUES('candidate',?,'local','hashing-768',?,?,?)",
            emb_rows,
        )

    overview = overview_payload(
        include_api_tokens=False, recommendation_limit=24, decision_limit=24
    )
    overview_run_id = overview["recommendation_run_id"]
    assert overview_run_id is not None

    with connect() as con:
        served, tracked_run_id = tracked_recommendations(
            status="recommended", limit=8, offset=0, connection=con
        )
        assert len(served) == 8
        assert tracked_run_id is not None

        for run_id in (overview_run_id, tracked_run_id):
            ev_row = con.execute(
                "SELECT capture_status, payload_bytes, reason "
                "FROM recommendation_run_evidence WHERE run_id=?",
                (run_id,),
            ).fetchone()
            assert ev_row["capture_status"] == "complete", ev_row["reason"]
            assert 0 < int(ev_row["payload_bytes"]) < decision_evidence_module.MAX_EVIDENCE_JSON_BYTES
            loaded = load_decision_evidence(con, run_id)
            verification = verify_decision_evidence_replay(loaded)
            assert verification["matches_archived"] is True
            assert verification["max_score_drift"] == 0.0


def test_one_star_shortlisted_read_keeps_negative_personalization_label_across_shelf_and_read_purges(
    database,
):
    from afterword_engine import interaction_personalization
    from afterword_engine.ingestion import purge_deleted_shelf_evidence

    vec = np.asarray([0.5, 0.25, -0.25], dtype=np.float32)
    with transaction() as con:
        cand_disliked = _candidate(con, "Shortlisted Disliked Book", "Author OneStar")
        cand_shelf = _candidate(con, "Unread Shelf Candidate", "Author Shelf")
        cand_deleted_read = _candidate(con, "Later Deleted Read", "Author Deleted")
        cand_librarr = _candidate(con, "Librarr Kept Candidate", "Author Librarr")
        con.execute(
            "UPDATE candidates SET explanation=? WHERE id=?",
            (
                json.dumps(["On your Goodreads to-read shelf", "Matches your sci-fi taste"]),
                cand_shelf["id"],
            ),
        )
        cand_shelf["explanation"] = json.dumps(
            ["On your Goodreads to-read shelf", "Matches your sci-fi taste"]
        )
        cands = [cand_disliked, cand_shelf, cand_deleted_read, cand_librarr]
        vec_map = {item["id"]: vec for item in cands}
        _set_embeddings(con, cands, vec_map)
        evidence = _build(con, cands, [], vec_map)

        disliked_read_id = int(
            con.execute(
                "INSERT INTO reads(title, author, rating, read_at, source) "
                "VALUES('Shortlisted Disliked Book', 'Author OneStar', 1.0, '2026-03-01', 'manual')"
            ).lastrowid
        )
        deleted_read_id = int(
            con.execute(
                "INSERT INTO reads(title, author, rating, read_at, source) "
                "VALUES('Later Deleted Read', 'Author Deleted', 4.0, '2026-03-02', 'goodreads_csv')"
            ).lastrowid
        )
        con.execute("UPDATE candidates SET status='read' WHERE id=?", (cand_disliked["id"],))
        con.execute(
            "INSERT INTO feedback(candidate_id, action, previous_status, created_at) "
            "VALUES(?, 'save', 'recommended', '2026-02-28T12:00:00+00:00')",
            (cand_disliked["id"],),
        )

    shared_run = create_recommendation_run(cands, decision_evidence=evidence)

    disliked_key = f"manual-read:{cand_disliked['id']}:{disliked_read_id:08d}"
    deleted_key = f"read:{deleted_read_id:08d}:{cand_deleted_read['id']}"
    librarr_key = f"librarr:{cand_librarr['id']}"

    with transaction() as con:
        record_event_in_connection(
            con,
            event_key=disliked_key,
            candidate_id=cand_disliked["id"],
            event_type="read",
            run_id=shared_run,
            value=1.0,
            source="manual_read",
            occurred_at="2026-03-01T12:00:00+00:00",
            label=0.0,
            label_kind="rating_negative",
            confidence=1.0,
            read_id=disliked_read_id,
        )
        record_event_in_connection(
            con,
            event_key=deleted_key,
            candidate_id=cand_deleted_read["id"],
            event_type="read",
            run_id=shared_run,
            value=4.0,
            source="read_import",
            occurred_at="2026-03-02T12:00:00+00:00",
            label=1.0,
            label_kind="rating_positive",
            confidence=0.85,
            read_id=deleted_read_id,
        )
        record_event_in_connection(
            con,
            event_key=librarr_key,
            candidate_id=cand_librarr["id"],
            event_type="librarr_import",
            run_id=shared_run,
            value=1.0,
            source="librarr",
            occurred_at="2026-03-02T13:00:00+00:00",
            label=1.0,
            label_kind="acquisition_intent",
            confidence=0.7,
        )

        # 1. Removing the unread shelf item keeps `shared_run`, outcomes, and the 1-star negative read event.
        purge_deleted_shelf_evidence(
            con,
            [
                {
                    "shelf": "to-read",
                    "source": "goodreads_csv",
                    "title": "Unread Shelf Candidate",
                    "author": "Author Shelf",
                }
            ],
        )
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_runs WHERE id=?", (shared_run,)
            ).fetchone()
            is not None
        )
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_run_evidence WHERE run_id=?", (shared_run,)
            ).fetchone()
            is None
        )
        assert json.loads(
            con.execute(
                "SELECT explanation FROM candidates WHERE id=?", (cand_shelf["id"],)
            ).fetchone()[0]
        ) == ["Matches your sci-fi taste"]

        eval_now = datetime(2026, 3, 5, tzinfo=UTC)
        events_after_shelf_purge = interaction_personalization.load_interaction_events(con)
        disliked_events = [
            ev
            for ev in events_after_shelf_purge
            if int(ev["candidate_id"]) == int(cand_disliked["id"])
            and ev["event_type"] == "read"
        ]
        assert len(disliked_events) == 1
        assert interaction_personalization._event_label(disliked_events[0]) == (0.0, 1.0)
        observations = {
            int(obs["candidate_id"]): (obs["label"], obs["reliability"])
            for obs in interaction_personalization._latest_observations(
                events_after_shelf_purge, now=eval_now
            )
        }
        assert observations[int(cand_disliked["id"])] == (0.0, 1.0)

        # 2. Deleting the unrelated completed read (`deleted_read_id`) removes its events/outcomes
        #    and `shared_run`, while detaching `recommendation_events.run_id` to NULL for
        #    `cand_disliked` and `cand_librarr` instead of deleting their event rows!
        purge_recommendation_evidence(con, read_ids=[deleted_read_id])
        con.execute("DELETE FROM reads WHERE id=?", (deleted_read_id,))

        assert (
            con.execute(
                "SELECT 1 FROM recommendation_runs WHERE id=?", (shared_run,)
            ).fetchone()
            is None
        )
        assert (
            con.execute(
                "SELECT COUNT(*) FROM recommendation_events WHERE event_key=?",
                (deleted_key,),
            ).fetchone()[0]
            == 0
        )
        disliked_row = con.execute(
            "SELECT run_id, event_type, value FROM recommendation_events WHERE event_key=?",
            (disliked_key,),
        ).fetchone()
        assert disliked_row is not None
        assert disliked_row["run_id"] is None
        assert disliked_row["event_type"] == "read"
        assert float(disliked_row["value"]) == 1.0

        librarr_row = con.execute(
            "SELECT run_id, event_type FROM recommendation_events WHERE event_key=?",
            (librarr_key,),
        ).fetchone()
        assert librarr_row is not None
        assert librarr_row["run_id"] is None
        assert librarr_row["event_type"] == "librarr_import"

        events_after_read_delete = interaction_personalization.load_interaction_events(con)
        observations_after_read_delete = {
            int(obs["candidate_id"]): (obs["label"], obs["reliability"])
            for obs in interaction_personalization._latest_observations(
                events_after_read_delete, now=eval_now
            )
        }
        assert observations_after_read_delete[int(cand_disliked["id"])] == (0.0, 1.0)
        assert observations_after_read_delete[int(cand_librarr["id"])] == (1.0, 0.7)


def test_delete_reading_history_scopes_preserved_runs_and_retains_untainted_batch_links(
    database,
):
    import asyncio
    from fastapi.testclient import TestClient
    from auth_helpers import authenticated_headers
    from afterword_engine import profiles
    from afterword_engine.main import app
    from afterword_engine.scoring import score_all

    profiles.initialize_auth()
    client = TestClient(app, headers=authenticated_headers())

    with transaction() as con:
        con.execute("DELETE FROM reads")
        con.execute("DELETE FROM candidates")
        anchor_read_id = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) "
                "VALUES('Foundation','Isaac Asimov',5,'2025-01-10','goodreads_csv')"
            ).lastrowid
        )
        unrelated_read_id = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) "
                "VALUES('Unrated Accidental Entry','Someone Else',NULL,'2025-01-11','goodreads_csv')"
            ).lastrowid
        )
        pos_title_read_id = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) "
                "VALUES('Solaris','Stanislaw Lem',5,'2025-01-12','goodreads_csv')"
            ).lastrowid
        )
        neg_dup_read_1 = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) "
                "VALUES('Bitter Orbit','Author One',1,'2025-01-13','goodreads_csv')"
            ).lastrowid
        )
        neg_dup_read_2 = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) "
                "VALUES('Bitter Orbit','Author Two',2,'2025-01-14','goodreads_csv')"
            ).lastrowid
        )
        promoted_shelf_read_id = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) "
                "VALUES('Shelf Promoted Novel','Shelf Author',4,'2025-01-15','goodreads_csv')"
            ).lastrowid
        )
        untainted_cand = _candidate(con, "Rendezvous with Rama", "Arthur C. Clarke", score=0.0)
        pos_cand = _candidate(con, "Eden", "Stanislaw Lem", score=0.0)
        neg_cand = _candidate(con, "Cold Drift", "Author Three", score=0.0)
        shelf_cand = _candidate(con, "Shelf Promoted Novel", "Shelf Author", score=0.0)
        for cid in (
            untainted_cand["id"],
            pos_cand["id"],
            neg_cand["id"],
            shelf_cand["id"],
        ):
            con.execute("UPDATE candidates SET status='new', score=0 WHERE id=?", (cid,))

    assert asyncio.run(score_all(backend="local", model="hashing-768")) >= 3

    with transaction() as con:
        batch_id = str(
            con.execute(
                "SELECT score_batch_id FROM candidates WHERE id=?",
                (untainted_cand["id"],),
            ).fetchone()[0]
        )
        assert batch_id
        batch_read_ids = {
            int(r[0])
            for r in con.execute(
                "SELECT read_id FROM scoring_batch_reads WHERE batch_id=?",
                (batch_id,),
            ).fetchall()
        }
        assert {
            anchor_read_id,
            unrelated_read_id,
            pos_title_read_id,
            neg_dup_read_1,
            neg_dup_read_2,
        }.issubset(batch_read_ids)

        # Serve an untainted Discover run via tracked_recommendations linked to batch_id.
        con.execute(
            "UPDATE candidates SET status='recommended', explanation=? WHERE id=?",
            (json.dumps(["Closest highly rated title: Foundation"]), untainted_cand["id"]),
        )
        con.execute(
            "UPDATE candidates SET status='saved' WHERE id IN (?,?)",
            (pos_cand["id"], neg_cand["id"]),
        )

    _, untainted_run_id = tracked_recommendations(
        status="recommended", limit=10, offset=0
    )
    assert untainted_run_id is not None

    # Serve a run whose pool explanation carries the deleted positive read's exact title.
    with transaction() as con:
        con.execute("UPDATE candidates SET status='saved' WHERE id=?", (untainted_cand["id"],))
        con.execute(
            "UPDATE candidates SET status='recommended', score=84.0, score_batch_id=?, explanation=? WHERE id=?",
            (
                batch_id,
                json.dumps(["Closest highly rated title: Solaris"]),
                pos_cand["id"],
            ),
        )
    _, pos_tainted_run_id = tracked_recommendations(
        status="recommended", limit=10, offset=0
    )
    assert pos_tainted_run_id is not None

    # Serve a run whose pool explanation carries a negative 1-2 star title shared by two reads.
    with transaction() as con:
        con.execute("UPDATE candidates SET status='saved' WHERE id=?", (pos_cand["id"],))
        con.execute(
            "UPDATE candidates SET status='recommended', score=61.0, score_batch_id=?, explanation=? WHERE id=?",
            (
                batch_id,
                json.dumps(["Reduced: similar to a 1–2★ book — Bitter Orbit"]),
                neg_cand["id"],
            ),
        )
    _, neg_tainted_run_id = tracked_recommendations(
        status="recommended", limit=10, offset=0
    )
    assert neg_tainted_run_id is not None

    # Create a run carrying pre-promotion shelf boost evidence for Shelf Promoted Novel.
    shelf_item_snapshot = {
        **shelf_cand,
        "score": 88.0,
        "score_batch_id": batch_id,
        "shelf_boost": 6.0,
        "on_goodreads_to_read": True,
        "explanation": ["Boosted: matches your Goodreads to-read shelf"],
    }
    with connect() as con:
        ev_shelf = _build(con, [shelf_item_snapshot], [], {})
    shelf_tainted_run_id = create_recommendation_run(
        [shelf_item_snapshot], decision_evidence=ev_shelf
    )
    with transaction() as con:
        con.execute(
            "UPDATE candidates SET status='read', score_batch_id=NULL WHERE id=?",
            (shelf_cand["id"],),
        )

    # 1. Deleting an unrated/unrelated read deletes the linked scoring_batches row while
    #    retaining recommendation_run_evidence_scoring_batches and complete replay on untainted runs.
    del_unrelated = client.delete(f"/api/reading-history/{unrelated_read_id}")
    assert del_unrelated.status_code == 200
    with connect() as con:
        assert (
            con.execute("SELECT 1 FROM scoring_batches WHERE id=?", (batch_id,)).fetchone()
            is None
        )
        assert (
            con.execute(
                "SELECT 1 FROM scoring_batch_reads WHERE batch_id=?", (batch_id,)
            ).fetchone()
            is None
        )
        assert (
            con.execute(
                "SELECT score_batch_id FROM recommendation_run_evidence_scoring_batches WHERE run_id=?",
                (untainted_run_id,),
            ).fetchone()[0]
            == batch_id
        )
        loaded_untainted = load_decision_evidence(con, untainted_run_id)
        assert loaded_untainted is not None
        assert loaded_untainted["capture_status"] == "complete"
        assert verify_decision_evidence_replay(loaded_untainted)["matches_archived"] is True
        assert load_decision_evidence(con, pos_tainted_run_id) is not None
        assert load_decision_evidence(con, neg_tainted_run_id) is not None
        assert load_decision_evidence(con, shelf_tainted_run_id) is not None

    # 2. Deleting a read whose exact title appears in "Closest highly rated title: Solaris"
    #    purges that tainted recommendation_run_evidence row while preserving recommendation_runs
    #    and keeping untainted_run_id's snapshot complete.
    del_pos = client.delete(f"/api/reading-history/{pos_title_read_id}")
    assert del_pos.status_code == 200
    with connect() as con:
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_runs WHERE id=?", (pos_tainted_run_id,)
            ).fetchone()
            is not None
        )
        assert load_decision_evidence(con, pos_tainted_run_id) is None
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_run_evidence_scoring_batches WHERE run_id=?",
                (pos_tainted_run_id,),
            ).fetchone()
            is None
        )
        assert load_decision_evidence(con, untainted_run_id) is not None

    # 3. Deleting one negative read when another remaining <=2 star read shares the same title
    #    keeps neg_tainted_run_id intact; deleting the last negative read with that title purges it.
    assert client.delete(f"/api/reading-history/{neg_dup_read_1}").status_code == 200
    with connect() as con:
        assert load_decision_evidence(con, neg_tainted_run_id) is not None

    assert client.delete(f"/api/reading-history/{neg_dup_read_2}").status_code == 200
    with connect() as con:
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_runs WHERE id=?", (neg_tainted_run_id,)
            ).fetchone()
            is not None
        )
        assert load_decision_evidence(con, neg_tainted_run_id) is None
        assert load_decision_evidence(con, untainted_run_id) is not None

    # 4. Deleting a read with pre-promotion shelf matches purges shelf_tainted_run_id's
    #    recommendation_run_evidence and tainted shelf exposure while preserving untainted_run_id.
    assert client.delete(f"/api/reading-history/{promoted_shelf_read_id}").status_code == 200
    with connect() as con:
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_runs WHERE id=?", (shelf_tainted_run_id,)
            ).fetchone()
            is not None
        )
        assert load_decision_evidence(con, shelf_tainted_run_id) is None
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_evidence_exposures WHERE run_id=? AND candidate_id=?",
                (shelf_tainted_run_id, shelf_cand["id"]),
            ).fetchone()
            is None
        )
        loaded_final = load_decision_evidence(con, untainted_run_id)
        assert loaded_final is not None
        assert loaded_final["capture_status"] == "complete"
        assert verify_decision_evidence_replay(loaded_final)["matches_archived"] is True


def test_replay_decision_evidence_legacy_v3_and_v4_explanation_and_post_clamp_parity(
    database, monkeypatch
) -> None:
    from afterword_engine.llm_reranker import (
        apply_llm_rerank_adjustments,
        apply_llm_rerank_order,
    )

    legacy_v3 = "rating-kernel-recency-era-confidence-interaction-installation-slate-v3"
    assert (
        decision_evidence_module.POLICY_VERSION
        == "rating-kernel-recency-era-confidence-interaction-installation-slate-v6"
    )

    with transaction() as con:
        ceiling_cand = _candidate(con, "Ceiling Star", "Ada Prime", score=100.0)
        rising_cand = _candidate(con, "Rising Orbit", "Beck Nova", score=82.0)
        falling_cand = _candidate(con, "Fading Echo", "Cora Vale", score=83.0)
        liked_anchor = _candidate(con, "Anchor Star", "Ada Prime", score=88.0)
        disliked_anchor = _candidate(con, "Anchor Drift", "Dax Thorn", score=65.0)
        pool = [ceiling_cand, falling_cand, rising_cand]
        all_items = [*pool, liked_anchor, disliked_anchor]

        vectors = {
            int(ceiling_cand["id"]): [1.0, 0.0, 0.0, 0.0],
            int(liked_anchor["id"]): [0.99, 0.05, 0.0, 0.0],
            int(rising_cand["id"]): [0.96, 0.1, 0.0, 0.0],
            int(falling_cand["id"]): [0.0, 1.0, 0.0, 0.0],
            int(disliked_anchor["id"]): [0.0, 1.0, 0.0, 0.0],
        }
        _set_embeddings(con, all_items, vectors)

    events = []
    for idx in range(12):
        ts = f"2026-09-{10 + idx:02d}T12:00:00+00:00"
        events.append(
            {
                "id": idx + 1,
                "candidate_id": int(liked_anchor["id"])
                if idx < 6
                else int(disliked_anchor["id"]),
                "event_type": "save" if idx < 6 else "reject",
                "value": 1.0,
                "occurred_at": ts,
                "created_at": ts,
                "title": f"Observed {idx + 1}",
                "author": "Ada Prime" if idx < 6 else "Dax Thorn",
                "genres": ["Science fiction"],
                "source_id": ceiling_cand["source_id"],
                "release_date": "2026-11-01",
                "first_publication_year": 2026,
            }
        )

    ranking_now = datetime.fromisoformat("2026-10-02T19:37:00-07:00")
    vec_arrays = {
        cid: np.asarray(vec, dtype=np.float32) for cid, vec in vectors.items()
    }
    llm_adjustments = [
        {
            "id": int(rising_cand["id"]),
            "delta": 0.9,
            "reason": "Strong contemporary thematic match",
        },
        {
            "id": int(falling_cand["id"]),
            "delta": -1.1,
            "reason": "Slower pacing than recent favorites",
        },
    ]

    # 1. Legacy v3 run: ceiling 100.0 candidate gets pre-clamp boost reason & negative LLM delta has no caveat prefix
    v3_personalized, v3_rank_meta = personalize_recommendations(
        [dict(item, explanation=list(item["explanation"])) for item in pool],
        events,
        now=ranking_now,
        interaction_vectors=vec_arrays,
        candidate_vectors=vec_arrays,
        legacy_pre_clamp_delta=True,
    )
    v3_ceiling = next(
        item for item in v3_personalized if int(item["id"]) == int(ceiling_cand["id"])
    )
    assert v3_ceiling["score"] == 100.0
    assert any(
        line.startswith("Raised using") for line in v3_ceiling["explanation"]
    )

    v3_reranked, v3_llm_meta = apply_llm_rerank_adjustments(
        v3_personalized,
        llm_adjustments,
        max_delta=1.2,
        legacy_explanations=True,
    )
    v3_falling = next(
        item for item in v3_reranked if int(item["id"]) == int(falling_cand["id"])
    )
    assert "LLM delta (-1.10): Slower pacing than recent favorites" in v3_falling["explanation"]

    v3_final, v3_slate_meta = diversify_discovery_slate(v3_reranked)
    with monkeypatch.context() as mp:
        mp.setattr(decision_evidence_module, "POLICY_VERSION", legacy_v3)
        with connect() as con:
            v3_evidence = build_decision_evidence(
                con,
                base_pool=pool,
                personalized_pool=v3_personalized,
                final_pool=v3_final,
                interaction_events=events,
                cached_vectors=vec_arrays,
                ranking_metadata=v3_rank_meta,
                discovery_slate_metadata=v3_slate_meta,
                llm_rerank_settings={
                    "enabled": True,
                    "configured": True,
                    "model": "gpt-4o-mini",
                    "top_k": 24,
                    "max_delta": 1.2,
                },
                llm_rerank_output=v3_llm_meta,
                llm_rerank_adjustments=llm_adjustments,
                request_context={
                    "status": "recommended",
                    "limit": 8,
                    "offset": 0,
                    "ranking_at": ranking_now.isoformat(),
                    "exploration_enabled": False,
                    "exploration_epsilon": 0.0,
                    "exploration_stable_top_k": 8,
                },
            )
    v3_run_id = create_recommendation_run(
        v3_final,
        status="recommended",
        limit=8,
        offset=0,
        decision_evidence=v3_evidence,
    )
    with connect() as con:
        loaded_v3 = load_decision_evidence(con, v3_run_id)
    assert loaded_v3 is not None
    assert loaded_v3["decision"]["policy"]["version"] == legacy_v3
    v3_replay = verify_decision_evidence_replay(loaded_v3)
    assert v3_replay["matches_archived"] is True
    assert v3_replay["max_score_drift"] == 0.0

    # 2. Current v4 run: ceiling 100.0 omits zero-movement personalization reason; negative LLM delta & nudge use Reduced: caveat
    v4_personalized, v4_rank_meta = personalize_recommendations(
        [dict(item, explanation=list(item["explanation"])) for item in pool],
        events,
        now=ranking_now,
        interaction_vectors=vec_arrays,
        candidate_vectors=vec_arrays,
    )
    v4_ceiling = next(
        item for item in v4_personalized if int(item["id"]) == int(ceiling_cand["id"])
    )
    assert v4_ceiling["score"] == 100.0
    assert not any(
        line.startswith(("Raised using", "Lowered using"))
        for line in v4_ceiling["explanation"]
    )
    assert v4_rank_meta["adjusted_candidates"] == v3_rank_meta["adjusted_candidates"] - 1

    v4_reranked, v4_llm_meta = apply_llm_rerank_adjustments(
        v4_personalized,
        llm_adjustments,
        max_delta=1.2,
    )
    v4_rising = next(
        item for item in v4_reranked if int(item["id"]) == int(rising_cand["id"])
    )
    v4_falling = next(
        item for item in v4_reranked if int(item["id"]) == int(falling_cand["id"])
    )
    assert v4_rising["explanation"].index(
        "LLM delta (+0.90): Strong contemporary thematic match"
    ) < v4_rising["explanation"].index("From the default source")
    assert (
        v4_falling["explanation"][-1]
        == "Reduced: LLM delta (-1.10): Slower pacing than recent favorites"
    )

    v4_final, v4_slate_meta = diversify_discovery_slate(v4_reranked)
    with connect() as con:
        v4_evidence = build_decision_evidence(
            con,
            base_pool=pool,
            personalized_pool=v4_personalized,
            final_pool=v4_final,
            interaction_events=events,
            cached_vectors=vec_arrays,
            ranking_metadata=v4_rank_meta,
            discovery_slate_metadata=v4_slate_meta,
            llm_rerank_settings={
                "enabled": True,
                "configured": True,
                "model": "gpt-4o-mini",
                "top_k": 24,
                "max_delta": 1.2,
            },
            llm_rerank_output=v4_llm_meta,
            llm_rerank_adjustments=llm_adjustments,
            request_context={
                "status": "recommended",
                "limit": 8,
                "offset": 0,
                "ranking_at": ranking_now.isoformat(),
                "exploration_enabled": False,
                "exploration_epsilon": 0.0,
                "exploration_stable_top_k": 8,
            },
        )
    v4_run_id = create_recommendation_run(
        v4_final,
        status="recommended",
        limit=8,
        offset=0,
        decision_evidence=v4_evidence,
    )
    with connect() as con:
        loaded_v4 = load_decision_evidence(con, v4_run_id)
    assert loaded_v4 is not None
    assert (
        loaded_v4["decision"]["policy"]["version"]
        == decision_evidence_module.POLICY_VERSION
    )
    v4_replay = verify_decision_evidence_replay(loaded_v4)
    assert v4_replay["matches_archived"] is True
    assert v4_replay["max_score_drift"] == 0.0

    # 3. Listwise rankings replay parity under v4 with negative rank-nudge caveat
    v4_rankings = [
        {"id": int(rising_cand["id"]), "reason": "Top momentum fit"},
        {"id": int(ceiling_cand["id"]), "reason": "High ceiling anchor"},
        {"id": int(falling_cand["id"]), "reason": "Lower priority tone"},
    ]
    v4_order_reranked, v4_order_meta = apply_llm_rerank_order(
        v4_personalized,
        v4_rankings,
        top_k=24,
        max_nudge=4.0,
    )
    v4_order_final, v4_order_slate_meta = diversify_discovery_slate(v4_order_reranked)
    with connect() as con:
        v4_order_evidence = build_decision_evidence(
            con,
            base_pool=pool,
            personalized_pool=v4_personalized,
            final_pool=v4_order_final,
            interaction_events=events,
            cached_vectors=vec_arrays,
            ranking_metadata=v4_rank_meta,
            discovery_slate_metadata=v4_order_slate_meta,
            llm_rerank_settings={
                "enabled": True,
                "configured": True,
                "model": "gpt-4o-mini",
                "top_k": 24,
                "max_delta": 4.0,
            },
            llm_rerank_output=v4_order_meta,
            llm_rerank_rankings=v4_rankings,
            request_context={
                "status": "recommended",
                "limit": 8,
                "offset": 0,
                "ranking_at": ranking_now.isoformat(),
                "exploration_enabled": False,
                "exploration_epsilon": 0.0,
                "exploration_stable_top_k": 8,
            },
        )
    v4_order_run_id = create_recommendation_run(
        v4_order_final,
        status="recommended",
        limit=8,
        offset=0,
        decision_evidence=v4_order_evidence,
    )
    with connect() as con:
        loaded_v4_order = load_decision_evidence(con, v4_order_run_id)
    assert loaded_v4_order is not None
    assert verify_decision_evidence_replay(loaded_v4_order)["matches_archived"] is True


@pytest.mark.parametrize(
    "epsilon,stable_top_k,limit,offset",
    [
        (1.0, 2, 4, 1),
        (0.0, 2, 4, 1),
        (1.0, 0, 4, 1),
        (1.0, 4, 4, 1),
    ],
    ids=["epsilon-1-paginated", "epsilon-0-paginated", "no-stable-prefix", "legacy-prefix"],
)
def test_tail_exploration_replay_reproduces_order_propensities_and_pagination(
    database, monkeypatch, epsilon, stable_top_k, limit, offset
):
    monkeypatch.setattr(settings, "exploration_enabled", True)
    monkeypatch.setattr(settings, "exploration_epsilon", epsilon)
    monkeypatch.setattr(settings, "exploration_stable_top_k", stable_top_k)

    with transaction() as con:
        con.execute("UPDATE candidates SET status='excluded'")
        visible = [
            _candidate(con, f"Explore Book {idx}", f"Author {idx}", score=90.0 - idx)
            for idx in range(1, 7)
        ]
        saved_item = _candidate(con, "Explore Saved", "Saved Author", score=15.0)
        con.execute("UPDATE candidates SET status='saved' WHERE id=?", (saved_item["id"],))
        all_items = visible + [saved_item]
        vectors = {
            int(item["id"]): np.asarray([index + 1, 3, 1], dtype=np.float32)
            for index, item in enumerate(all_items)
        }
        _set_embeddings(con, all_items, vectors)

    with connect() as con:
        served, run_id = tracked_recommendations(
            status=None,
            limit=limit,
            offset=offset,
            session_id="explore-replay-session",
            connection=con,
        )
    with connect() as con:
        record = load_decision_evidence(con, run_id)

    assert record is not None
    assert record["capture_status"] == "complete"
    request_context = record["decision"]["request_context"]
    assert request_context["exploration_enabled"] is True
    assert request_context["exploration_epsilon"] == epsilon
    assert request_context["exploration_stable_top_k"] == stable_top_k
    if stable_top_k == 4:
        # Standalone archives without an explicit prefix used four.
        del request_context["exploration_stable_top_k"]
    monkeypatch.setattr(settings, "exploration_stable_top_k", 8)
    assert isinstance(request_context.get("exploration_seed"), str)
    assert request_context["exploration_seed"]
    assert isinstance(request_context.get("exploration_scope"), str)
    assert request_context["exploration_scope"]

    replayed = replay_decision_evidence(record)
    assert replayed["diagnostics"]["exploration"] == {
        "applied": True,
        "replayable": True,
        "reason": "applied",
    }

    archived_final = decision_evidence_module._resolve_stage_pool(
        record["decision"]["pools"]["base"],
        record["decision"]["pools"]["final"],
    )
    replayed_final = replayed["pools"]["final"]
    assert [int(item["id"]) for item in replayed_final] == [
        int(item["id"]) for item in archived_final
    ]
    assert [item.get("propensity") for item in replayed_final] == [
        item.get("propensity") for item in archived_final
    ]

    # Stable top-k items always have propensity 1.0; tail items have exact marginal propensity;
    # non-recommended items are not explored and keep propensity None.
    replayed_recommended = [
        item for item in replayed_final if item.get("status") == "recommended"
    ]
    replayed_non_recommended = [
        item for item in replayed_final if item.get("status") != "recommended"
    ]
    assert all(
        item["propensity"] == pytest.approx(1.0)
        for item in replayed_recommended[:stable_top_k]
    )
    tail_size = len(replayed_recommended) - stable_top_k
    if epsilon == 1.0:
        assert all(
            item["propensity"] == pytest.approx(1.0 / tail_size)
            for item in replayed_recommended[stable_top_k:]
        )
    else:
        assert all(
            item["propensity"] == pytest.approx(1.0)
            for item in replayed_recommended[stable_top_k:]
        )
    assert replayed_non_recommended
    assert all(item.get("propensity") is None for item in replayed_non_recommended)

    replayed_served = replayed["pools"]["served"]
    assert [int(item["id"]) for item in replayed_served] == [
        int(item["id"]) for item in served
    ]
    assert [item.get("propensity") for item in replayed_served] == [
        item.get("propensity") for item in served
    ]

    verification = verify_decision_evidence_replay(record)
    assert verification["final_ids_match"] is True
    assert verification["final_propensities_match"] is True
    assert verification["max_final_score_drift"] == 0.0
    assert verification["matches_archived"] is True

    # Mutating an archived propensity must fail propensity parity and overall verification.
    tampered = copy.deepcopy(record)
    tampered["decision"]["pools"]["final"][0]["propensity"] = 0.123456
    tampered_ver = verify_decision_evidence_replay(tampered)
    assert tampered_ver["final_ids_match"] is True
    assert tampered_ver["final_propensities_match"] is False
    assert tampered_ver["matches_archived"] is False


@pytest.mark.parametrize(
    "missing_field",
    ["exploration_seed", "exploration_scope", "empty_seed"],
    ids=["missing-seed", "missing-scope", "empty-seed"],
)
def test_tail_exploration_replay_legacy_archive_missing_seed_or_scope_skips_system_random(
    database, monkeypatch, missing_field
):
    import random

    monkeypatch.setattr(settings, "exploration_enabled", True)
    monkeypatch.setattr(settings, "exploration_epsilon", 1.0)
    monkeypatch.setattr(settings, "exploration_stable_top_k", 2)

    with transaction() as con:
        con.execute("UPDATE candidates SET status='excluded'")
        visible = [
            _candidate(con, f"Legacy Explore {idx}", f"Legacy Author {idx}", score=85.0 - idx)
            for idx in range(1, 7)
        ]
        vectors = {
            int(item["id"]): np.asarray([index + 1, 2, 1], dtype=np.float32)
            for index, item in enumerate(visible)
        }
        _set_embeddings(con, visible, vectors)

    with connect() as con:
        _, run_id = tracked_recommendations(
            status="recommended",
            limit=6,
            offset=0,
            session_id="legacy-explore-session",
            connection=con,
        )
    with connect() as con:
        record = load_decision_evidence(con, run_id)

    assert record is not None
    legacy_record = copy.deepcopy(record)
    if missing_field == "empty_seed":
        legacy_record["decision"]["request_context"]["exploration_seed"] = ""
    else:
        legacy_record["decision"]["request_context"].pop(missing_field, None)

    def _forbid_system_random(*args, **kwargs):
        pytest.fail("random.SystemRandom must not be called during offline replay")

    monkeypatch.setattr(random, "SystemRandom", _forbid_system_random)

    first_replay = replay_decision_evidence(legacy_record)
    second_replay = replay_decision_evidence(legacy_record)
    assert [int(i["id"]) for i in first_replay["pools"]["final"]] == [
        int(i["id"]) for i in second_replay["pools"]["final"]
    ]
    assert first_replay["diagnostics"]["exploration"] == {
        "applied": False,
        "replayable": False,
        "reason": "missing_seed_or_scope",
    }
    assert first_replay["verification"]["final_propensities_match"] is False
    assert first_replay["verification"]["matches_archived"] is False


@pytest.mark.parametrize(
    "case_name,dnf_meta,metadata_as_json,expect_penalized,expected_archived_meta",
    [
        (
            "situational-explicit-false",
            {"dnf_reason": "wrong_mood", "affects_taste": False, "session_id": "private-dnf-session"},
            False,
            False,
            {"dnf_reason": "wrong_mood", "affects_taste": False},
        ),
        (
            "situational-explicit-false-json",
            {"dnf_reason": "wrong_mood", "affects_taste": False, "session_id": "private-dnf-session"},
            True,
            False,
            {"dnf_reason": "wrong_mood", "affects_taste": False},
        ),
        (
            "situational-reason-only",
            {"dnf_reason": "wrong_mood", "affects_taste": None, "session_id": "private-dnf-session"},
            True,
            False,
            {"dnf_reason": "wrong_mood"},
        ),
        (
            "explicit-override-true",
            {"dnf_reason": "wrong_mood", "affects_taste": True, "session_id": "private-dnf-session"},
            False,
            True,
            {"dnf_reason": "wrong_mood", "affects_taste": True},
        ),
    ],
    ids=[
        "situational-explicit-false",
        "situational-explicit-false-json",
        "situational-reason-only",
        "explicit-override-true",
    ],
)
def test_dnf_metadata_flags_preserved_in_evidence_and_replay_parity(
    database,
    case_name,
    dnf_meta,
    metadata_as_json,
    expect_penalized,
    expected_archived_meta,
):
    ranking_at_str = "2026-10-02T19:37:00+00:00"
    ranking_at = datetime.fromisoformat(ranking_at_str)
    vec = np.asarray([0.6, 0.2, -0.4], dtype=np.float32)

    with transaction() as con:
        dark_cand = _candidate(con, f"Dark Candidate {case_name}", "D. Noir", score=80.0)
        dark_cand["genres"] = ["Dark thriller"]
        neutral_cand = _candidate(con, f"Neutral Candidate {case_name}", "N. Cozy", score=79.5)
        neutral_cand["genres"] = ["Cozy baking"]
        base_pool = [dark_cand, neutral_cand]
        vectors = {
            int(dark_cand["id"]): vec,
            int(neutral_cand["id"]): vec,
        }
        _set_embeddings(con, base_pool, vectors)

        events = []
        for idx in range(8):
            events.append(
                {
                    "id": 1000 + idx,
                    "candidate_id": None,
                    "event_type": "save",
                    "value": None,
                    "occurred_at": "2026-10-01T10:00:00+00:00",
                    "title": f"Solar Positive {idx}",
                    "author": f"Solar Author {idx}",
                    "genres": json.dumps(["Solar myth"]),
                    "description": f"Positive baseline book {idx}.",
                    "metadata": {"session_id": "private-save-session"},
                }
            )
            events.append(
                {
                    "id": 2000 + idx,
                    "candidate_id": None,
                    "event_type": "dnf",
                    "value": None,
                    "occurred_at": "2026-10-01T12:00:00+00:00",
                    "title": f"Dark DNF {idx}",
                    "author": f"Dark Author {idx}",
                    "genres": json.dumps(["Dark thriller"]),
                    "description": f"DNF book {idx}.",
                    "metadata": json.dumps(dnf_meta) if metadata_as_json else dict(dnf_meta),
                }
            )

        personalized_pool, ranking_diag = personalize_recommendations(
            base_pool,
            events,
            now=ranking_at,
            interaction_vectors={},
            candidate_vectors=vectors,
        )
        expected_first_id = neutral_cand["id"] if expect_penalized else dark_cand["id"]
        assert personalized_pool[0]["id"] == expected_first_id
        dark_after = next(item for item in personalized_pool if item["id"] == dark_cand["id"])
        if expect_penalized:
            assert dark_after["score"] < 79.5
        else:
            assert dark_after["score"] == 80.0

        evidence = build_decision_evidence(
            con,
            base_pool=base_pool,
            personalized_pool=personalized_pool,
            final_pool=personalized_pool,
            interaction_events=events,
            cached_vectors=vectors,
            ranking_metadata=ranking_diag,
            discovery_slate_metadata={
                "policy_version": "discovery-slate-v4",
                "applied": False,
                "reason": "no_qualifying_swaps",
            },
            request_context={
                "status": "recommended",
                "limit": 24,
                "offset": 0,
                "ranking_at": ranking_at_str,
                "exploration_enabled": False,
                "exploration_epsilon": 0.0,
                "exploration_stable_top_k": 8,
            },
        )

    assert evidence["capture_status"] == "complete"
    archived_profile = evidence["interaction_profile"]
    dnf_snapshots = [item for item in archived_profile if item["event_type"] == "dnf"]
    save_snapshots = [item for item in archived_profile if item["event_type"] == "save"]
    assert len(dnf_snapshots) == 8
    for snap in dnf_snapshots:
        assert snap.get("metadata") == expected_archived_meta
        assert "session_id" not in (snap.get("metadata") or {})
    for snap in save_snapshots:
        assert "metadata" not in snap
        assert "exclude_from_recommendations" not in snap

    serialized = json.dumps(
        {key: value for key, value in evidence.items() if not key.startswith("_")}
    )
    assert "private-dnf-session" not in serialized
    assert "private-save-session" not in serialized

    run_id = create_recommendation_run(personalized_pool, decision_evidence=evidence)
    with connect() as con:
        loaded = load_decision_evidence(con, run_id)

    assert loaded is not None
    verification = verify_decision_evidence_replay(loaded)
    assert verification["matches_archived"] is True
    assert verification["max_score_drift"] == 0.0
    assert verification["max_final_score_drift"] == 0.0
    assert verification["final_ids_match"] is True

    # Confirm stripping the preserved DNF metadata flags breaks replay parity and flips rankings.
    stripped = copy.deepcopy(loaded)
    for item in stripped["decision"]["interaction_profile"]:
        if item["event_type"] == "dnf":
            if expect_penalized:
                item["metadata"].pop("affects_taste", None)
            else:
                item.pop("metadata", None)
    stripped_ver = verify_decision_evidence_replay(stripped)
    assert stripped_ver["final_ids_match"] is False
    assert stripped_ver["matches_archived"] is False


def test_excluded_read_flag_preserved_in_evidence_and_replay_parity(database):
    ranking_at_str = "2026-10-02T19:37:00+00:00"
    ranking_at = datetime.fromisoformat(ranking_at_str)
    vec = np.asarray([0.6, 0.2, -0.4], dtype=np.float32)

    with transaction() as con:
        dark_cand = _candidate(con, "Dark Candidate Excluded Read", "D. Noir", score=80.0)
        dark_cand["genres"] = ["Dark thriller"]
        neutral_cand = _candidate(con, "Neutral Candidate Excluded Read", "N. Cozy", score=79.5)
        neutral_cand["genres"] = ["Cozy baking"]
        base_pool = [dark_cand, neutral_cand]
        vectors = {
            int(dark_cand["id"]): vec,
            int(neutral_cand["id"]): vec,
        }
        _set_embeddings(con, base_pool, vectors)

        events = []
        for idx in range(8):
            events.append(
                {
                    "id": 3000 + idx,
                    "candidate_id": None,
                    "event_type": "read",
                    "value": 5.0,
                    "occurred_at": "2026-10-01T10:00:00+00:00",
                    "title": f"Solar Positive Read {idx}",
                    "author": f"Solar Author {idx}",
                    "genres": json.dumps(["Solar myth"]),
                    "description": f"Positive read {idx}.",
                    "metadata": {"read_source": "manual", "session_id": "private-read-session"},
                }
            )
            events.append(
                {
                    "id": 4000 + idx,
                    "candidate_id": None,
                    "event_type": "read",
                    "value": 1.0,
                    "exclude_from_recommendations": True,
                    "occurred_at": "2026-10-01T12:00:00+00:00",
                    "title": f"Dark Excluded Read {idx}",
                    "author": f"Dark Author {idx}",
                    "genres": json.dumps(["Dark thriller"]),
                    "description": f"Excluded 1-star read {idx}.",
                    "metadata": {"read_source": "manual", "session_id": "private-excluded-session"},
                }
            )

        personalized_pool, ranking_diag = personalize_recommendations(
            base_pool,
            events,
            now=ranking_at,
            interaction_vectors={},
            candidate_vectors=vectors,
        )
        # Excluded 1-star reads must stay neutral so dark_cand keeps its lead over neutral_cand.
        assert [item["id"] for item in personalized_pool] == [dark_cand["id"], neutral_cand["id"]]
        assert personalized_pool[0]["score"] == 80.0

        evidence = build_decision_evidence(
            con,
            base_pool=base_pool,
            personalized_pool=personalized_pool,
            final_pool=personalized_pool,
            interaction_events=events,
            cached_vectors=vectors,
            ranking_metadata=ranking_diag,
            discovery_slate_metadata={
                "policy_version": "discovery-slate-v4",
                "applied": False,
                "reason": "no_qualifying_swaps",
            },
            request_context={
                "status": "recommended",
                "limit": 24,
                "offset": 0,
                "ranking_at": ranking_at_str,
                "exploration_enabled": False,
                "exploration_epsilon": 0.0,
                "exploration_stable_top_k": 8,
            },
        )

    assert evidence["capture_status"] == "complete"
    archived_profile = evidence["interaction_profile"]
    excluded_snapshots = [item for item in archived_profile if int(item["id"]) >= 4000]
    included_snapshots = [item for item in archived_profile if int(item["id"]) < 4000]
    assert len(excluded_snapshots) == 8
    assert len(included_snapshots) == 8
    for snap in excluded_snapshots:
        assert snap.get("exclude_from_recommendations") is True
        assert snap.get("metadata") == {"read_source": "manual"}
        assert "session_id" not in (snap.get("metadata") or {})
    for snap in included_snapshots:
        assert "exclude_from_recommendations" not in snap
        assert snap.get("metadata") == {"read_source": "manual"}
        assert "session_id" not in (snap.get("metadata") or {})

    serialized = json.dumps(
        {key: value for key, value in evidence.items() if not key.startswith("_")}
    )
    assert "private-read-session" not in serialized
    assert "private-excluded-session" not in serialized

    run_id = create_recommendation_run(personalized_pool, decision_evidence=evidence)
    with connect() as con:
        loaded = load_decision_evidence(con, run_id)

    assert loaded is not None
    verification = verify_decision_evidence_replay(loaded)
    assert verification["matches_archived"] is True
    assert verification["max_score_drift"] == 0.0
    assert verification["max_final_score_drift"] == 0.0
    assert verification["final_ids_match"] is True

    # Confirm stripping exclude_from_recommendations from archived evidence flips rankings.
    stripped = copy.deepcopy(loaded)
    for item in stripped["decision"]["interaction_profile"]:
        item.pop("exclude_from_recommendations", None)
    stripped_ver = verify_decision_evidence_replay(stripped)
    assert stripped_ver["final_ids_match"] is False
    assert stripped_ver["matches_archived"] is False


def _live_outcomes_for_candidate_in_evidence_test(con, candidate_id: int) -> list[dict[str, object]]:
    rows = con.execute(
        "SELECT o.label, o.label_kind, o.confidence, e.event_key, e.event_type, i.run_id "
        "FROM recommendation_outcomes o "
        "JOIN recommendation_events e ON e.id = o.event_id "
        "JOIN recommendation_impressions i ON i.id = o.impression_id "
        "WHERE e.candidate_id = ? "
        "ORDER BY o.id ASC",
        (candidate_id,),
    ).fetchall()
    return [dict(row) for row in rows]


@pytest.mark.parametrize("use_bulk", [False, True])
@pytest.mark.parametrize(
    (
        "flow_name",
        "initial_shortlist",
        "dnf_reason",
        "dnf_affects_taste",
        "post_dnf_action",
        "expected_shortlist_kind",
        "expected_shortlist_confidence",
        "expect_dnf_outcome",
    ),
    [
        (
            "save_situational_dnf_restore_undo",
            "save",
            "wrong_mood",
            False,
            "restore",
            "explicit_feedback",
            0.8,
            False,
        ),
        (
            "save_situational_dnf_save_undo",
            "save",
            "wrong_mood",
            False,
            "save",
            "explicit_feedback",
            0.8,
            False,
        ),
        (
            "save_situational_dnf_maybe_later_undo",
            "save",
            "wrong_mood",
            False,
            "maybe_later",
            "explicit_feedback",
            0.8,
            False,
        ),
        (
            "save_taste_dnf_reject_undo",
            "save",
            "writing_style",
            True,
            "reject",
            "explicit_feedback",
            0.8,
            True,
        ),
        (
            "librarr_import_situational_dnf_restore_undo",
            "librarr_import",
            "wrong_mood",
            False,
            "restore",
            "librarr_import",
            0.7,
            False,
        ),
    ],
)
def test_undo_post_dnf_action_restores_preserved_shortlist_outcome_on_original_event_key(
    database,
    use_bulk: bool,
    flow_name: str,
    initial_shortlist: str,
    dnf_reason: str,
    dnf_affects_taste: bool,
    post_dnf_action: str,
    expected_shortlist_kind: str,
    expected_shortlist_confidence: float,
    expect_dnf_outcome: bool,
) -> None:
    from fastapi.testclient import TestClient
    from auth_helpers import authenticated_headers
    from afterword_engine import evaluation
    from afterword_engine.event_reversals import filter_active_interaction_events
    from afterword_engine.main import _record_librarr_import_in_connection, app

    vec = np.asarray([0.6, 0.2, -0.4], dtype=np.float32)
    with transaction() as con:
        cand = _candidate(
            con,
            f"Pre-DNF Shortlist {flow_name} bulk={use_bulk}",
            "Author Preserve",
            score=84.0,
        )
        _set_embeddings(con, [cand], {cand["id"]: vec})
        evidence = _build(con, [cand], [], {cand["id"]: vec})
    run_id = create_recommendation_run([cand], decision_evidence=evidence)
    cid = int(cand["id"])

    with TestClient(app, headers=authenticated_headers()) as client:
        if initial_shortlist == "save":
            save_res = client.post(
                f"/api/recommendations/{cid}/feedback",
                json={"action": "save", "run_id": run_id},
            )
            assert save_res.status_code == 200, save_res.text
            original_shortlist_key = f"feedback:{save_res.json()['decision_id']}"
        else:
            with transaction() as con:
                con.execute("UPDATE candidates SET status='imported' WHERE id=?", (cid,))
                import_result = _record_librarr_import_in_connection(con, cid, run_id=run_id)
                original_shortlist_key = str(
                    con.execute(
                        "SELECT event_key FROM recommendation_events WHERE id=?",
                        (int(import_result["id"]),),
                    ).fetchone()["event_key"]
                )

        dnf_res = client.post(
            f"/api/recommendations/{cid}/feedback",
            json={
                "action": "dnf",
                "run_id": run_id,
                "dnf_reason": dnf_reason,
                "affects_taste": dnf_affects_taste,
            },
        )
        assert dnf_res.status_code == 200, dnf_res.text

        post_payload: dict[str, object] = {"action": post_dnf_action}
        if post_dnf_action in {"save", "reject"}:
            post_payload["run_id"] = run_id
        if post_dnf_action == "maybe_later":
            post_payload["defer_until"] = "2199-01-01"
        post_res = client.post(
            f"/api/recommendations/{cid}/feedback",
            json=post_payload,
        )
        assert post_res.status_code == 200, post_res.text
        post_decision_id = int(post_res.json()["decision_id"])

        if use_bulk:
            undo_res = client.post(
                "/api/recommendations/bulk-undo",
                json={"decisions": [{"id": cid, "decision_id": post_decision_id}]},
            )
            assert undo_res.status_code == 200, undo_res.text
            assert undo_res.json()["items"][0]["status"] == "dnf"
        else:
            undo_res = client.post(
                f"/api/recommendations/{cid}/undo",
                json={"decision_id": post_decision_id},
            )
            assert undo_res.status_code == 200, undo_res.text
            assert undo_res.json()["status"] == "dnf"

    with connect() as con:
        live_outcomes = _live_outcomes_for_candidate_in_evidence_test(con, cid)
        loaded_evidence = load_decision_evidence(con, run_id)
        assert loaded_evidence is not None
        archived_outcomes = [
            item for item in loaded_evidence["outcomes"] if int(item["candidate_id"]) == cid
        ]
        all_events = [
            dict(row)
            for row in con.execute(
                "SELECT id, event_key, event_type, source FROM recommendation_events "
                "WHERE candidate_id=? ORDER BY id ASC",
                (cid,),
            ).fetchall()
        ]
        all_feedback = [
            dict(row)
            for row in con.execute(
                "SELECT id, action, undone_at FROM feedback WHERE candidate_id=? ORDER BY id ASC",
                (cid,),
            ).fetchall()
        ]
        archived_shortlist_revisions = [
            int(row["event_revision"])
            for row in con.execute(
                "SELECT event_revision FROM recommendation_evidence_outcomes "
                "WHERE event_key=? ORDER BY event_revision ASC",
                (original_shortlist_key,),
            ).fetchall()
        ]

    # No duplicate synthetic shortlist event was inserted into recommendation_events.
    active_events = filter_active_interaction_events(all_events, all_feedback)
    active_shortlist_events = [
        ev for ev in active_events if ev["event_type"] == initial_shortlist
    ]
    assert len(active_shortlist_events) == 1
    assert active_shortlist_events[0]["event_key"] == original_shortlist_key

    # Append-only archiving appended a higher revision instead of mutating or deleting rev 1.
    assert len(archived_shortlist_revisions) == 2
    assert archived_shortlist_revisions[0] == 1
    assert archived_shortlist_revisions[1] > archived_shortlist_revisions[0]

    expected_kinds = {expected_shortlist_kind}
    if expect_dnf_outcome:
        expected_kinds.add("dnf")

    live_by_kind = {str(item["label_kind"]): item for item in live_outcomes}
    archived_by_kind = {str(item["label_kind"]): item for item in archived_outcomes}
    assert set(live_by_kind) == expected_kinds
    assert set(archived_by_kind) == expected_kinds

    assert live_by_kind[expected_shortlist_kind]["event_key"] == original_shortlist_key
    assert live_by_kind[expected_shortlist_kind]["run_id"] == run_id
    assert float(live_by_kind[expected_shortlist_kind]["label"]) == 1.0
    assert float(live_by_kind[expected_shortlist_kind]["confidence"]) == expected_shortlist_confidence

    assert archived_by_kind[expected_shortlist_kind]["event_key"] == original_shortlist_key
    assert float(archived_by_kind[expected_shortlist_kind]["label"]) == 1.0
    assert float(archived_by_kind[expected_shortlist_kind]["confidence"]) == expected_shortlist_confidence
    assert int(archived_by_kind[expected_shortlist_kind]["event_revision"]) == archived_shortlist_revisions[-1]

    if expect_dnf_outcome:
        assert float(live_by_kind["dnf"]["label"]) == 0.0
        assert float(live_by_kind["dnf"]["confidence"]) == 0.8
        assert live_by_kind["dnf"]["run_id"] == run_id
        assert float(archived_by_kind["dnf"]["label"]) == 0.0
        assert float(archived_by_kind["dnf"]["confidence"]) == 0.8

    eval_rows = [
        row
        for row in evaluation.load_rows(settings.db)
        if int(row["candidate_id"]) == cid and str(row["run_id"]) == run_id
    ]
    assert len(eval_rows) == 1
    observed_kinds = {
        (str(item["label_kind"]), float(item["label"]))
        for item in eval_rows[0]["observed_outcomes"]
    }
    assert (expected_shortlist_kind, 1.0) in observed_kinds
    if expect_dnf_outcome:
        assert ("dnf", 0.0) in observed_kinds
    else:
        assert ("dnf", 0.0) not in observed_kinds


@pytest.mark.parametrize(
    ("case_name", "pre_dnf_steps", "post_dnf_action"),
    [
        ("direct_dnf_save_undo", (), "save"),
        ("save_restore_dnf_save_undo", (("save", False), ("restore", False)), "save"),
        ("save_reject_dnf_restore_undo", (("save", False), ("reject", False)), "restore"),
        ("save_undone_dnf_restore_undo", (("save", True),), "restore"),
    ],
)
def test_undo_post_dnf_action_without_active_pre_dnf_shortlist_creates_no_shortlist_outcome(
    database,
    case_name: str,
    pre_dnf_steps: tuple[tuple[str, bool], ...],
    post_dnf_action: str,
) -> None:
    from fastapi.testclient import TestClient
    from auth_helpers import authenticated_headers
    from afterword_engine.main import app

    vec = np.asarray([0.6, 0.2, -0.4], dtype=np.float32)
    with transaction() as con:
        cand = _candidate(con, f"No Pre-DNF Shortlist {case_name}", "Author None", score=82.0)
        _set_embeddings(con, [cand], {cand["id"]: vec})
        evidence = _build(con, [cand], [], {cand["id"]: vec})
    run_id = create_recommendation_run([cand], decision_evidence=evidence)
    cid = int(cand["id"])

    with TestClient(app, headers=authenticated_headers()) as client:
        for action, undo_immediately in pre_dnf_steps:
            payload: dict[str, object] = {"action": action}
            if action in {"save", "reject"}:
                payload["run_id"] = run_id
            step_res = client.post(f"/api/recommendations/{cid}/feedback", json=payload)
            assert step_res.status_code == 200, step_res.text
            if undo_immediately:
                undo_step = client.post(
                    f"/api/recommendations/{cid}/undo",
                    json={"decision_id": int(step_res.json()["decision_id"])},
                )
                assert undo_step.status_code == 200, undo_step.text

        dnf_res = client.post(
            f"/api/recommendations/{cid}/feedback",
            json={
                "action": "dnf",
                "run_id": run_id,
                "dnf_reason": "wrong_mood",
                "affects_taste": False,
            },
        )
        assert dnf_res.status_code == 200, dnf_res.text

        post_payload = {"action": post_dnf_action}
        if post_dnf_action in {"save", "reject"}:
            post_payload["run_id"] = run_id
        if post_dnf_action == "maybe_later":
            post_payload["defer_until"] = "2199-01-01"
        post_res = client.post(
            f"/api/recommendations/{cid}/feedback",
            json=post_payload,
        )
        assert post_res.status_code == 200, post_res.text

        undo_res = client.post(
            f"/api/recommendations/{cid}/undo",
            json={"decision_id": int(post_res.json()["decision_id"])},
        )
        assert undo_res.status_code == 200, undo_res.text
        assert undo_res.json()["status"] == "dnf"

    with connect() as con:
        live_outcomes = _live_outcomes_for_candidate_in_evidence_test(con, cid)
        loaded_evidence = load_decision_evidence(con, run_id)
        assert loaded_evidence is not None
        archived_outcomes = [
            item for item in loaded_evidence["outcomes"] if int(item["candidate_id"]) == cid
        ]

    assert live_outcomes == []
    assert archived_outcomes == []


def test_repeated_post_dnf_undo_and_subsequent_dnf_undo_preserve_shortlist_provenance(
    database,
) -> None:
    from fastapi.testclient import TestClient
    from auth_helpers import authenticated_headers
    from afterword_engine.main import app

    vec = np.asarray([0.6, 0.2, -0.4], dtype=np.float32)
    with transaction() as con:
        cand = _candidate(con, "Repeated Post-DNF Undo Book", "Author Cycle", score=86.0)
        _set_embeddings(con, [cand], {cand["id"]: vec})
        evidence = _build(con, [cand], [], {cand["id"]: vec})
    run_id = create_recommendation_run([cand], decision_evidence=evidence)
    cid = int(cand["id"])

    with TestClient(app, headers=authenticated_headers()) as client:
        save_res = client.post(
            f"/api/recommendations/{cid}/feedback",
            json={"action": "save", "run_id": run_id},
        )
        assert save_res.status_code == 200, save_res.text
        original_save_key = f"feedback:{save_res.json()['decision_id']}"

        dnf_res = client.post(
            f"/api/recommendations/{cid}/feedback",
            json={
                "action": "dnf",
                "run_id": run_id,
                "dnf_reason": "wrong_mood",
                "affects_taste": False,
            },
        )
        assert dnf_res.status_code == 200, dnf_res.text
        dnf_decision_id = int(dnf_res.json()["decision_id"])

        # First post-DNF cycle: restore -> undo
        restore_res = client.post(
            f"/api/recommendations/{cid}/feedback",
            json={"action": "restore"},
        )
        assert restore_res.status_code == 200, restore_res.text
        assert (
            client.post(
                f"/api/recommendations/{cid}/undo",
                json={"decision_id": int(restore_res.json()["decision_id"])},
            ).status_code
            == 200
        )

        # Second post-DNF cycle: save -> undo
        resave_res = client.post(
            f"/api/recommendations/{cid}/feedback",
            json={"action": "save", "run_id": run_id},
        )
        assert resave_res.status_code == 200, resave_res.text
        assert (
            client.post(
                f"/api/recommendations/{cid}/undo",
                json={"decision_id": int(resave_res.json()["decision_id"])},
            ).status_code
            == 200
        )

        # Finally undo the DNF itself back to saved.
        undo_dnf = client.post(
            f"/api/recommendations/{cid}/undo",
            json={"decision_id": dnf_decision_id},
        )
        assert undo_dnf.status_code == 200, undo_dnf.text
        assert undo_dnf.json()["status"] == "saved"

    with connect() as con:
        live_outcomes = _live_outcomes_for_candidate_in_evidence_test(con, cid)
        loaded_evidence = load_decision_evidence(con, run_id)
        assert loaded_evidence is not None
        archived_outcomes = [
            item for item in loaded_evidence["outcomes"] if int(item["candidate_id"]) == cid
        ]
        revisions = [
            int(row["event_revision"])
            for row in con.execute(
                "SELECT event_revision FROM recommendation_evidence_outcomes "
                "WHERE event_key=? ORDER BY event_revision ASC",
                (original_save_key,),
            ).fetchall()
        ]

    assert revisions == sorted(revisions)
    assert len(revisions) == 3
    assert len(live_outcomes) == 1
    assert live_outcomes[0]["event_key"] == original_save_key
    assert live_outcomes[0]["label_kind"] == "explicit_feedback"
    assert float(live_outcomes[0]["label"]) == 1.0
    assert float(live_outcomes[0]["confidence"]) == 0.8
    assert len(archived_outcomes) == 1
    assert archived_outcomes[0]["event_key"] == original_save_key
    assert archived_outcomes[0]["label_kind"] == "explicit_feedback"
    assert float(archived_outcomes[0]["label"]) == 1.0
    assert float(archived_outcomes[0]["confidence"]) == 0.8
    assert int(archived_outcomes[0]["event_revision"]) == revisions[-1]


@pytest.mark.parametrize("use_bulk", [False, True])
def test_undo_post_dnf_no_run_save_does_not_credit_later_impression(
    database,
    use_bulk: bool,
) -> None:
    from fastapi.testclient import TestClient
    from auth_helpers import authenticated_headers
    from afterword_engine.learning import restore_event_outcome_in_connection
    from afterword_engine.main import app

    vec = np.asarray([0.6, 0.2, -0.4], dtype=np.float32)
    with transaction() as con:
        cand = _candidate(
            con,
            f"No-Run Pre-DNF Save bulk={use_bulk}",
            "Author NoRun",
            score=83.0,
        )
        _set_embeddings(con, [cand], {cand["id"]: vec})
        later_evidence = _build(con, [cand], [], {cand["id"]: vec})
    cid = int(cand["id"])

    with TestClient(app, headers=authenticated_headers()) as client:
        save_res = client.post(
            f"/api/recommendations/{cid}/feedback",
            json={"action": "save"},
        )
        assert save_res.status_code == 200, save_res.text
        original_save_key = f"feedback:{save_res.json()['decision_id']}"

        dnf_res = client.post(
            f"/api/recommendations/{cid}/feedback",
            json={
                "action": "dnf",
                "dnf_reason": "wrong_mood",
                "affects_taste": False,
            },
        )
        assert dnf_res.status_code == 200, dnf_res.text

        restore_res = client.post(
            f"/api/recommendations/{cid}/feedback",
            json={"action": "restore"},
        )
        assert restore_res.status_code == 200, restore_res.text
        restore_decision_id = int(restore_res.json()["decision_id"])

        # A Discover impression created AFTER the original no-run save must not be credited.
        later_run_id = create_recommendation_run([cand], decision_evidence=later_evidence)

        if use_bulk:
            undo_res = client.post(
                "/api/recommendations/bulk-undo",
                json={"decisions": [{"id": cid, "decision_id": restore_decision_id}]},
            )
            assert undo_res.status_code == 200, undo_res.text
            assert undo_res.json()["items"][0]["status"] == "dnf"
        else:
            undo_res = client.post(
                f"/api/recommendations/{cid}/undo",
                json={"decision_id": restore_decision_id},
            )
            assert undo_res.status_code == 200, undo_res.text
            assert undo_res.json()["status"] == "dnf"

    with connect() as con:
        save_event = con.execute(
            "SELECT id, event_key, run_id FROM recommendation_events WHERE event_key=?",
            (original_save_key,),
        ).fetchone()
        assert save_event is not None
        assert save_event["run_id"] is None

        live_outcomes = _live_outcomes_for_candidate_in_evidence_test(con, cid)
        loaded_later = load_decision_evidence(con, later_run_id)
        assert loaded_later is not None
        archived_later = [
            item for item in loaded_later["outcomes"] if int(item["candidate_id"]) == cid
        ]
        archived_for_key = con.execute(
            "SELECT run_id FROM recommendation_evidence_outcomes WHERE event_key=?",
            (original_save_key,),
        ).fetchall()

    assert live_outcomes == []
    assert archived_later == []
    assert archived_for_key == []

    # Direct calls to restore_event_outcome_in_connection without a valid Discover run must also skip.
    with transaction() as con:
        assert (
            restore_event_outcome_in_connection(
                con,
                event_id=int(save_event["id"]),
                event_key=original_save_key,
                candidate_id=cid,
                event_type="save",
                run_id=None,
                label=1.0,
                label_kind="explicit_feedback",
                confidence=0.5,
            )
            == "none"
        )
        assert (
            restore_event_outcome_in_connection(
                con,
                event_id=int(save_event["id"]),
                event_key=original_save_key,
                candidate_id=cid,
                event_type="save",
                run_id="missing-run-id",
                label=1.0,
                label_kind="explicit_feedback",
                confidence=0.8,
            )
            == "none"
        )
        assert _live_outcomes_for_candidate_in_evidence_test(con, cid) == []
        loaded_later_after = load_decision_evidence(con, later_run_id)
        assert loaded_later_after is not None
        assert [
            item
            for item in loaded_later_after["outcomes"]
            if int(item["candidate_id"]) == cid
        ] == []


def test_undo_post_dnf_save_stays_tied_to_original_impression_when_later_impression_exists(
    database,
) -> None:
    from fastapi.testclient import TestClient
    from auth_helpers import authenticated_headers
    from afterword_engine.main import app

    vec = np.asarray([0.6, 0.2, -0.4], dtype=np.float32)
    with transaction() as con:
        cand = _candidate(
            con,
            "Original Impression Pre-DNF Save",
            "Author OriginalRun",
            score=85.0,
        )
        _set_embeddings(con, [cand], {cand["id"]: vec})
        early_evidence = _build(con, [cand], [], {cand["id"]: vec})
        later_evidence = _build(con, [cand], [], {cand["id"]: vec})
    early_run_id = create_recommendation_run([cand], decision_evidence=early_evidence)
    cid = int(cand["id"])

    with TestClient(app, headers=authenticated_headers()) as client:
        save_res = client.post(
            f"/api/recommendations/{cid}/feedback",
            json={"action": "save", "run_id": early_run_id},
        )
        assert save_res.status_code == 200, save_res.text
        original_save_key = f"feedback:{save_res.json()['decision_id']}"

        dnf_res = client.post(
            f"/api/recommendations/{cid}/feedback",
            json={
                "action": "dnf",
                "run_id": early_run_id,
                "dnf_reason": "wrong_mood",
                "affects_taste": False,
            },
        )
        assert dnf_res.status_code == 200, dnf_res.text

        restore_res = client.post(
            f"/api/recommendations/{cid}/feedback",
            json={"action": "restore"},
        )
        assert restore_res.status_code == 200, restore_res.text
        restore_decision_id = int(restore_res.json()["decision_id"])

        later_run_id = create_recommendation_run([cand], decision_evidence=later_evidence)

        undo_res = client.post(
            f"/api/recommendations/{cid}/undo",
            json={"decision_id": restore_decision_id},
        )
        assert undo_res.status_code == 200, undo_res.text
        assert undo_res.json()["status"] == "dnf"

    with connect() as con:
        live_outcomes = _live_outcomes_for_candidate_in_evidence_test(con, cid)
        loaded_early = load_decision_evidence(con, early_run_id)
        loaded_later = load_decision_evidence(con, later_run_id)
        assert loaded_early is not None
        assert loaded_later is not None
        archived_early = [
            item for item in loaded_early["outcomes"] if int(item["candidate_id"]) == cid
        ]
        archived_later = [
            item for item in loaded_later["outcomes"] if int(item["candidate_id"]) == cid
        ]

    assert len(live_outcomes) == 1
    assert live_outcomes[0]["event_key"] == original_save_key
    assert live_outcomes[0]["run_id"] == early_run_id
    assert live_outcomes[0]["label_kind"] == "explicit_feedback"
    assert float(live_outcomes[0]["label"]) == 1.0
    assert float(live_outcomes[0]["confidence"]) == 0.8

    assert len(archived_early) == 1
    assert archived_early[0]["event_key"] == original_save_key
    assert archived_early[0]["label_kind"] == "explicit_feedback"
    assert float(archived_early[0]["label"]) == 1.0
    assert float(archived_early[0]["confidence"]) == 0.8

    assert archived_later == []




