"""Focused tests for shared evidence archive helpers and caller integration invariants."""

from __future__ import annotations

import ast
import json
import logging
import zlib
from pathlib import Path

import numpy as np
import pytest

import afterword_engine.decision_evidence as decision_evidence_module
import afterword_engine.evidence_archive as evidence_archive
import afterword_engine.scoring_evidence as scoring_evidence_module
from afterword_engine.config import settings
from afterword_engine.database import connect, initialize, transaction
from afterword_engine.decision_evidence import (
    build_decision_evidence,
    load_decision_evidence,
    persist_run_evidence,
    replay_decision_evidence,
)
from afterword_engine.embeddings import content_hash, vector_blob
from afterword_engine.ranking import rank_candidates
from afterword_engine.scoring import SCORING_BATCH_SIZE, document
from afterword_engine.scoring_evidence import (
    build_scoring_batch_evidence,
    load_scoring_batch,
    persist_scoring_batch,
    replay_scoring_batch,
)


@pytest.fixture()
def database(tmp_path: Path):
    settings.db = str(tmp_path / "evidence-archive.db")
    initialize(seed_demo=False)
    return settings.db


def test_scoring_evidence_does_not_import_private_codec_helpers_and_has_no_dead_branches():
    scoring_src = Path(scoring_evidence_module.__file__).read_text(encoding="utf-8")
    decision_src = Path(decision_evidence_module.__file__).read_text(encoding="utf-8")
    scoring_tree = ast.parse(scoring_src)

    imported_from_decision: set[str] = set()
    for node in ast.walk(scoring_tree):
        if isinstance(node, ast.ImportFrom) and node.module == "decision_evidence":
            imported_from_decision.update(alias.name for alias in node.names)

    assert imported_from_decision == set()
    assert "MAX_SCORING_FIELD_BYTES" not in scoring_src
    assert "counted_new_hashes" not in scoring_src
    assert "counted_new_artifacts" not in decision_src
    assert decision_evidence_module._canonical_json is evidence_archive.canonical_json
    assert scoring_evidence_module._canonical_json is evidence_archive.canonical_json


def test_exception_routing_parity_between_decision_and_scoring_snapshots(
    database, caplog
):
    oversized_text = "x" * (evidence_archive.MAX_FIELD_BYTES + 10)
    valid_read = {
        "id": 1,
        "title": "Read Title",
        "author": "R. Author",
        "rating": 5.0,
        "read_at": "2026-01-01",
        "genres": "[]",
        "description": "Short description.",
    }
    valid_candidate = {
        "id": 2,
        "title": "Candidate Title",
        "author": "C. Author",
        "description": "Short candidate description.",
        "genres": "[]",
        "status": "recommended",
        "score": 82.0,
        "source_weight": 1.0,
        "catalog_confidence": 0.85,
    }
    vec = np.asarray([0.6, 0.8, 0.0], dtype=np.float32)
    ranked = rank_candidates([valid_read], [vec], [valid_candidate], [vec])

    with connect() as con:
        decision_field_cap = build_decision_evidence(
            con,
            base_pool=[{**valid_candidate, "description": oversized_text}],
            personalized_pool=[valid_candidate],
            final_pool=[valid_candidate],
            interaction_events=[],
            cached_vectors={2: vec},
            ranking_metadata={},
            discovery_slate_metadata={},
            request_context={},
        )
        assert decision_field_cap["capture_status"] == "incomplete"
        assert decision_field_cap["reason"] == "field_limit_exceeded"

        decision_bad_row = build_decision_evidence(
            con,
            base_pool=["not-a-mapping"],
            personalized_pool=[],
            final_pool=[],
            interaction_events=[],
            cached_vectors={},
            ranking_metadata={},
            discovery_slate_metadata={},
            request_context={},
        )
        assert decision_bad_row["capture_status"] == "incomplete"
        assert decision_bad_row["reason"] == "invalid_record"

        scoring_bad_row = build_scoring_batch_evidence(
            con,
            captured_at="2026-11-28T00:00:00+00:00",
            read_history=["not-a-mapping"],
            rated_reads=[],
            candidates=[valid_candidate],
            ranked=ranked,
            read_vectors=[],
            candidate_vectors={2: vec},
            backend="local",
            model="test-model",
            scoring_batch_size=SCORING_BATCH_SIZE,
        )
        assert scoring_bad_row["capture_status"] == "incomplete"
        assert scoring_bad_row["reason"] == "invalid_input_row"

        caplog.clear()
        with caplog.at_level(logging.WARNING, logger="afterword_engine.scoring_evidence"):
            scoring_field_cap = build_scoring_batch_evidence(
                con,
                captured_at="2026-11-28T00:00:00+00:00",
                read_history=[{**valid_read, "description": oversized_text}],
                rated_reads=[valid_read],
                candidates=[valid_candidate],
                ranked=ranked,
                read_vectors=[vec],
                candidate_vectors={2: vec},
                backend="local",
                model="test-model",
                scoring_batch_size=SCORING_BATCH_SIZE,
            )
        assert scoring_field_cap["capture_status"] == "incomplete"
        assert scoring_field_cap["reason"] == "capture_failed"
        assert any(
            "Scoring batch evidence capture failed" in rec.message
            for rec in caplog.records
        )


def test_persist_skips_pre_rotation_vector_queries_and_honors_dynamic_quota_monkeypatch(
    database, monkeypatch
):
    vec_read = np.asarray([1.0, 0.0, 0.0], dtype=np.float32)
    vec_cand = np.asarray([0.8, 0.6, 0.0], dtype=np.float32)
    vec_inter = np.asarray([0.0, 1.0, 0.0], dtype=np.float32)

    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE url='builtin://upcoming'"
        ).fetchone()[0]
        read_id = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) "
                "VALUES('Favorite Read','R. Author',5,'2026-01-01','fixture')"
            ).lastrowid
        )
        cand_id = int(
            con.execute(
                "INSERT INTO candidates(title,author,description,genres,status,normalized_key,source_id,score) "
                "VALUES('Served Book','S. Author','Desc','[]','recommended','served book s author',?,84.0)",
                (source_id,),
            ).lastrowid
        )
        inter_id = int(
            con.execute(
                "INSERT INTO candidates(title,author,description,genres,status,normalized_key,source_id,score) "
                "VALUES('Interacted Book','I. Author','Desc','[]','saved','interacted book i author',?,75.0)",
                (source_id,),
            ).lastrowid
        )
        read_row = dict(con.execute("SELECT * FROM reads WHERE id=?", (read_id,)).fetchone())
        cand_row = {
            **dict(con.execute("SELECT * FROM candidates WHERE id=?", (cand_id,)).fetchone()),
            "source_weight": 1.0,
            "catalog_confidence": 0.85,
        }
        inter_row = dict(con.execute("SELECT * FROM candidates WHERE id=?", (inter_id,)).fetchone())
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES('embedding_backend','local',0) "
            "ON CONFLICT(key) DO UPDATE SET value='local'"
        )
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES('embedding_model','hashing-768',0) "
            "ON CONFLICT(key) DO UPDATE SET value='hashing-768'"
        )
        for etype, eid, item, arr in (
            ("read", read_id, read_row, vec_read),
            ("candidate", cand_id, cand_row, vec_cand),
            ("candidate", inter_id, inter_row, vec_inter),
        ):
            con.execute(
                "INSERT INTO embeddings(entity_type,entity_id,backend,model,vector,dimensions,content_hash) "
                "VALUES(?,?,'local','hashing-768',?,?,?)",
                (etype, eid, vector_blob(arr), int(arr.size), content_hash(document(item))),
            )

        ranked = rank_candidates([read_row], [vec_read], [cand_row], [vec_cand])
        scoring_ev = build_scoring_batch_evidence(
            con,
            captured_at="2026-11-28T00:00:00+00:00",
            read_history=[read_row],
            rated_reads=[read_row],
            candidates=[cand_row],
            ranked=ranked,
            read_vectors=[vec_read],
            candidate_vectors={cand_id: vec_cand},
            backend="local",
            model="hashing-768",
            scoring_batch_size=SCORING_BATCH_SIZE,
        )
        decision_ev = build_decision_evidence(
            con,
            base_pool=[cand_row],
            personalized_pool=[cand_row],
            final_pool=[cand_row],
            interaction_events=[
                {
                    "id": 10,
                    "candidate_id": inter_id,
                    "event_type": "save",
                    "value": 1.0,
                    "occurred_at": "2026-11-27T00:00:00+00:00",
                    "title": inter_row["title"],
                    "author": inter_row["author"],
                    "genres": inter_row["genres"],
                    "description": inter_row["description"],
                }
            ],
            cached_vectors={cand_id: vec_cand, inter_id: vec_inter},
            ranking_metadata={},
            discovery_slate_metadata={},
            request_context={"ranking_at": "2026-11-28T00:00:00+00:00"},
        )

    # Verify interaction vector descriptor includes pre-persistence digests and matches cache row.
    by_type = {item["entity_type"]: item for item in decision_ev["_vector_artifacts"]}
    assert set(by_type) == {"candidate", "interaction"}
    assert by_type["interaction"]["source_hash_status"] == "cache_match"
    assert len(by_type["interaction"]["artifact_hash"]) == 64
    assert len(by_type["interaction"]["vector_sha256"]) == 64
    assert "artifact_hash" in scoring_ev["_vector_artifacts"][0]
    assert "vector_sha256" in scoring_ev["_vector_artifacts"][0]

    # Verify zero recommendation_evidence_vectors queries occur BEFORE rotation callback.
    events: list[str] = []
    real_rotate = decision_evidence_module.rotate_recommendation_evidence_if_needed

    def _spy_rotate(con, **kwargs):
        events.append(f"rotate:{kwargs.get('exclude_run_ids', ())}")
        return real_rotate(con, **kwargs)

    monkeypatch.setattr(
        decision_evidence_module,
        "rotate_recommendation_evidence_if_needed",
        _spy_rotate,
    )

    with transaction() as con:
        con.set_trace_callback(
            lambda sql: events.append("vec_select")
            if "SELECT" in sql and "recommendation_evidence_vectors" in sql and "INSERT" not in sql
            else None
        )
        try:
            events.clear()
            assert (
                persist_scoring_batch(con, batch_id="batch-no-prerotate", evidence=scoring_ev)
                == "complete"
            )
            assert events[0] == "rotate:()"

            con.execute(
                "INSERT INTO recommendation_runs(id,policy,policy_version,candidate_count) "
                "VALUES('run-no-prerotate','fixture','v2',1)"
            )
            events.clear()
            assert (
                persist_run_evidence(con, run_id="run-no-prerotate", evidence=decision_ev)
                == "complete"
            )
            assert events[0] == "rotate:('run-no-prerotate',)"
        finally:
            con.set_trace_callback(None)

        loaded_batch = load_scoring_batch(con, "batch-no-prerotate")
        loaded_run = load_decision_evidence(con, "run-no-prerotate")
        assert replay_scoring_batch(loaded_batch)["verification"]["matches_archived"] is True
        assert replay_decision_evidence(loaded_run)["verification"]["matches_archived"] is True

        # Dynamic monkeypatch of decision_evidence.MAX_STORED_EVIDENCE_BYTES governs scoring_evidence too.
        monkeypatch.setattr(decision_evidence_module, "MAX_STORED_EVIDENCE_BYTES", 500)
        assert (
            persist_scoring_batch(con, batch_id="batch-quota-tight", evidence=scoring_ev)
            == "unavailable"
        )


def test_read_zlib_json_mapping_is_tolerant_of_invalid_inputs():
    valid = zlib.compress(json.dumps({"schema_version": 2, "ok": True}).encode("utf-8"))
    list_payload = zlib.compress(json.dumps([1, 2, 3]).encode("utf-8"))
    assert evidence_archive.read_zlib_json_mapping("zlib-json", valid) == {
        "schema_version": 2,
        "ok": True,
    }
    assert evidence_archive.read_zlib_json_mapping("plain", valid) is None
    assert evidence_archive.read_zlib_json_mapping("zlib-json", None) is None
    assert evidence_archive.read_zlib_json_mapping("zlib-json", b"not-zlib") is None
    assert evidence_archive.read_zlib_json_mapping("zlib-json", list_payload) is None


def test_archive_verification_collision_and_replay_error_parity(
    database, monkeypatch, caplog
):
    vec1 = np.asarray([1.0, 0.0], dtype=np.float32)
    vec2 = np.asarray([0.0, 1.0], dtype=np.float32)
    valid_read = {
        "id": 1,
        "title": "Read One",
        "author": "R. One",
        "rating": 5.0,
        "read_at": "2026-01-01",
        "genres": "[]",
        "description": "",
    }
    valid_cand = {
        "id": 2,
        "title": "Candidate Two",
        "author": "C. Two",
        "description": "",
        "genres": "[]",
        "source_weight": 1.0,
        "catalog_confidence": 0.8,
    }
    ranked = rank_candidates([valid_read], [vec1], [valid_cand], [vec2])

    # Partial vector_count is preserved when vector_bytes_exceeded triggers on the 2nd vector.
    monkeypatch.setattr(scoring_evidence_module, "MAX_SCORING_VECTOR_BYTES", 8)
    with connect() as con:
        over_bytes = build_scoring_batch_evidence(
            con,
            captured_at="2026-11-28T00:00:00+00:00",
            read_history=[valid_read],
            rated_reads=[valid_read],
            candidates=[valid_cand],
            ranked=ranked,
            read_vectors=[vec1],
            candidate_vectors={2: vec2},
            backend="local",
            model="test-model",
            scoring_batch_size=SCORING_BATCH_SIZE,
        )
    assert over_bytes == {
        "schema_version": 2,
        "capture_status": "incomplete",
        "reason": "vector_bytes_exceeded",
        "captured_at": "2026-11-28T00:00:00+00:00",
        "read_count": 1,
        "candidate_count": 1,
        "vector_count": 2,
    }
    monkeypatch.undo()

    with transaction() as con:
        full_ev = build_scoring_batch_evidence(
            con,
            captured_at="2026-11-28T00:00:00+00:00",
            read_history=[valid_read],
            rated_reads=[valid_read],
            candidates=[valid_cand],
            ranked=ranked,
            read_vectors=[vec1],
            candidate_vectors={2: vec2},
            backend="local",
            model="test-model",
            scoring_batch_size=SCORING_BATCH_SIZE,
        )
        tampered_checksum_ev = {
            **full_ev,
            "_vector_artifacts": [
                {**full_ev["_vector_artifacts"][0], "vector_sha256": "0" * 64},
                full_ev["_vector_artifacts"][1],
            ],
        }
        assert (
            persist_scoring_batch(con, batch_id="bad-checksum-batch", evidence=tampered_checksum_ev)
            == "incomplete"
        )
        assert (
            con.execute(
                "SELECT reason FROM scoring_batches WHERE id='bad-checksum-batch'"
            ).fetchone()["reason"]
            == "invalid_vector_checksum"
        )

        caplog.clear()
        with caplog.at_level(logging.WARNING, logger="afterword_engine.scoring_evidence"):
            assert (
                persist_scoring_batch(
                    con,
                    batch_id="non-mapping-vec-batch",
                    evidence={**full_ev, "_vector_artifacts": [None]},
                )
                == "incomplete"
            )
        assert (
            con.execute(
                "SELECT reason FROM scoring_batches WHERE id='non-mapping-vec-batch'"
            ).fetchone()["reason"]
            == "validation_failed"
        )
        assert any(
            "Scoring batch evidence validation failed" in rec.message
            for rec in caplog.records
        )

        # Simulate pre-existing conflicting bytes under the same artifact_hash to verify collision guard.
        target_art = full_ev["_vector_artifacts"][0]
        con.execute(
            "INSERT INTO recommendation_evidence_vectors("
            "artifact_hash,backend,model,dimensions,encoding,vector) VALUES(?,?,?,?,?,?)",
            (
                target_art["artifact_hash"],
                target_art["backend"],
                target_art["model"],
                target_art["dimensions"],
                "float32-le",
                b"\xff" * len(target_art["vector_bytes"]),
            ),
        )
        with pytest.raises(ValueError, match="Scoring vector artifact hash collision"):
            evidence_archive.persist_vector_artifacts(
                con,
                owner_id="collision-batch",
                vector_records=[
                    (target_art, target_art["vector_bytes"], target_art["artifact_hash"])
                ],
                link_table="scoring_batch_vectors",
                owner_column="batch_id",
                collision_label="Scoring",
            )
        with pytest.raises(ValueError, match="Recommendation vector artifact hash collision"):
            evidence_archive.persist_vector_artifacts(
                con,
                owner_id="collision-run",
                vector_records=[
                    (target_art, target_art["vector_bytes"], target_art["artifact_hash"])
                ],
                link_table="recommendation_run_evidence_vectors",
                owner_column="run_id",
                collision_label="Recommendation",
            )

    # Verify unpack_verified_zlib_json and unwrap_replay_decision error messages and vector keys.
    raw = evidence_archive.canonical_json({"schema_version": 2})
    packed, sha = evidence_archive.pack_zlib_payload(raw)
    base_row = {
        "schema_version": 2,
        "payload_encoding": "zlib-json",
        "payload": packed,
        "payload_bytes": len(raw),
        "payload_sha256": sha,
    }
    for label, cap in (
        ("recommendation evidence", "Recommendation evidence"),
        ("scoring batch", "Scoring batch"),
    ):
        with pytest.raises(ValueError, match=f"Unsupported {label} encoding"):
            evidence_archive.unpack_verified_zlib_json(
                {**base_row, "payload_encoding": "raw"}, artifact_label=label
            )
        with pytest.raises(ValueError, match=f"{cap} size does not match"):
            evidence_archive.unpack_verified_zlib_json(
                {**base_row, "payload_bytes": len(raw) + 1}, artifact_label=label
            )
        with pytest.raises(ValueError, match=f"{cap} checksum does not match"):
            evidence_archive.unpack_verified_zlib_json(
                {**base_row, "payload_sha256": "0" * 64}, artifact_label=label
            )
        with pytest.raises(ValueError, match=f"{cap} payload is unreadable"):
            evidence_archive.unpack_verified_zlib_json(
                {**base_row, "payload": b"corrupt"}, artifact_label=label
            )
        with pytest.raises(ValueError, match=f"Unsupported {label} schema"):
            evidence_archive.unpack_verified_zlib_json(
                {**base_row, "schema_version": 99}, artifact_label=label
            )
        with pytest.raises(ValueError, match=f"{cap} record must be a mapping"):
            evidence_archive.unwrap_replay_decision(
                "bad", artifact_label=label, key_by_entity_type=False
            )
        with pytest.raises(ValueError, match=f"Incomplete {label} cannot be replayed"):
            evidence_archive.unwrap_replay_decision(
                {"capture_status": "incomplete", "decision": {"schema_version": 2}},
                artifact_label=label,
                key_by_entity_type=False,
            )

    _, _, keyed_by_id = evidence_archive.unwrap_replay_decision(
        full_ev, artifact_label="recommendation evidence", key_by_entity_type=False
    )
    _, _, keyed_by_pair = evidence_archive.unwrap_replay_decision(
        full_ev, artifact_label="scoring batch", key_by_entity_type=True
    )
    assert set(keyed_by_id) == {1, 2}
    assert set(keyed_by_pair) == {("read", 1), ("candidate", 2)}

