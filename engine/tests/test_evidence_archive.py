"""Focused tests for shared evidence archive helpers and caller integration invariants."""

from __future__ import annotations

import ast
import hashlib
import json
import logging
import shutil
import sqlite3
import zlib
from pathlib import Path

import afterword_engine.decision_evidence as decision_evidence_module
import afterword_engine.scoring_evidence as scoring_evidence_module
import numpy as np
import pytest
from afterword_engine import evidence_archive
from afterword_engine.config import settings
from afterword_engine.database import connect, initialize, transaction
from afterword_engine.decision_evidence import (
    build_decision_evidence,
    evidence_budget_summary,
    load_decision_evidence,
    persist_run_evidence,
    replay_decision_evidence,
    verify_decision_evidence_replay,
)
from afterword_engine.embeddings import content_hash, vector_blob
from afterword_engine.learning import (
    create_recommendation_run,
    record_event_in_connection,
)
from afterword_engine.ranking import rank_candidates
from afterword_engine.scoring import SCORING_BATCH_SIZE, document
from afterword_engine.scoring_evidence import (
    build_scoring_batch_evidence,
    load_scoring_batch,
    persist_scoring_batch,
    replay_scoring_batch,
    verify_scoring_batch_replay,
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
    with monkeypatch.context() as mp:
        mp.setattr(scoring_evidence_module, "MAX_SCORING_VECTOR_BYTES", 8)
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


def _expected_evidence_budget_bytes(con) -> int:
    run_payload = int(
        con.execute(
            "SELECT COALESCE(SUM(COALESCE(length(payload), 0)), 0) FROM recommendation_run_evidence"
        ).fetchone()[0]
    )
    vectors = int(
        con.execute(
            "SELECT COALESCE(SUM(length(vector)), 0) FROM recommendation_evidence_vectors"
        ).fetchone()[0]
    )
    run_vec_links = 96 * int(
        con.execute("SELECT COUNT(*) FROM recommendation_run_evidence_vectors").fetchone()[0]
    )
    run_cand_links = int(
        con.execute(
            "SELECT COALESCE(SUM(72 + length(identity_hash)), 0) "
            "FROM recommendation_run_evidence_candidates"
        ).fetchone()[0]
    )
    exposures = int(
        con.execute(
            "SELECT COALESCE(SUM(160 + length(CAST(candidate_snapshot_json AS BLOB))), 0) "
            "FROM recommendation_evidence_exposures"
        ).fetchone()[0]
    )
    events = int(
        con.execute(
            "SELECT COALESCE(SUM("
            "128 + length(CAST(event_key AS BLOB)) + length(CAST(event_type AS BLOB)) "
            "+ length(CAST(source AS BLOB)) + length(CAST(occurred_at AS BLOB))"
            "), 0) FROM recommendation_evidence_events"
        ).fetchone()[0]
    )
    outcomes = int(
        con.execute(
            "SELECT COALESCE(SUM("
            "192 + length(CAST(event_key AS BLOB)) + length(CAST(label_kind AS BLOB)) "
            "+ length(CAST(presented_at AS BLOB)) + length(CAST(attributed_at AS BLOB)) "
            "+ COALESCE(length(CAST(visible_at AS BLOB)), 0)"
            "), 0) FROM recommendation_evidence_outcomes"
        ).fetchone()[0]
    )
    batches = int(
        con.execute(
            "SELECT COALESCE(SUM("
            "192 + length(CAST(reason AS BLOB)) + length(CAST(captured_at AS BLOB)) "
            "+ COALESCE(length(payload), 0)"
            "), 0) FROM scoring_batches"
        ).fetchone()[0]
    )
    batch_vec_links = 96 * int(
        con.execute("SELECT COUNT(*) FROM scoring_batch_vectors").fetchone()[0]
    )
    batch_cand_links = int(
        con.execute(
            "SELECT COALESCE(SUM(96 + length(identity_hash) + length(input_content_hash)), 0) "
            "FROM scoring_batch_candidates"
        ).fetchone()[0]
    )
    batch_read_links = 64 * int(
        con.execute("SELECT COUNT(*) FROM scoring_batch_reads").fetchone()[0]
    )
    run_batch_links = 64 * int(
        con.execute("SELECT COUNT(*) FROM recommendation_run_evidence_scoring_batches").fetchone()[0]
    )
    return (
        run_payload
        + vectors
        + run_vec_links
        + run_cand_links
        + exposures
        + events
        + outcomes
        + batches
        + batch_vec_links
        + batch_cand_links
        + batch_read_links
        + run_batch_links
    )


def test_runtime_source_lineage_includes_evidence_archive_in_decision_and_scoring(
    database, tmp_path: Path, monkeypatch
):
    decision_evidence_module._runtime_source_lineage.cache_clear()
    try:
        lineage = decision_evidence_module._runtime_source_lineage()
        assert len(lineage["source_hashes"]) == 36
        assert "evidence_archive.py" in lineage["source_hashes"]
        assert "read_profile.py" in lineage["source_hashes"]
        assert "run_metadata.py" in lineage["source_hashes"]
        expected_archive_sha = hashlib.sha256(
            Path(evidence_archive.__file__).read_bytes()
        ).hexdigest()
        assert lineage["source_hashes"]["evidence_archive.py"] == expected_archive_sha

        read_item = {
            "id": 1,
            "title": "Lineage Read",
            "author": "L. Reader",
            "rating": 5.0,
            "read_at": "2026-06-01",
            "genres": "[]",
            "description": "Anchor read.",
        }
        cand_item = {
            "id": 2,
            "title": "Lineage Candidate",
            "author": "L. Writer",
            "description": "Candidate book.",
            "genres": "[]",
            "status": "recommended",
            "score": 85.0,
            "source_weight": 1.0,
            "catalog_confidence": 0.9,
        }
        vec = np.asarray([0.6, 0.8, 0.0], dtype=np.float32)
        ranked = rank_candidates([read_item], [vec], [cand_item], [vec])

        with connect() as con:
            decision_ev = build_decision_evidence(
                con,
                base_pool=[cand_item],
                personalized_pool=[cand_item],
                final_pool=[cand_item],
                interaction_events=[],
                cached_vectors={2: vec},
                ranking_metadata={},
                discovery_slate_metadata={},
                request_context={"ranking_at": "2026-12-01T12:00:00+00:00"},
            )
            scoring_ev = build_scoring_batch_evidence(
                con,
                captured_at="2026-12-01T12:00:00+00:00",
                read_history=[read_item],
                rated_reads=[read_item],
                candidates=[cand_item],
                ranked=ranked,
                read_vectors=[vec],
                candidate_vectors={2: vec},
                backend="local",
                model="hashing-768",
                scoring_batch_size=SCORING_BATCH_SIZE,
            )

        for ev in (decision_ev, scoring_ev):
            assert ev["capture_status"] == "complete"
            hashes = ev["policy"]["source_hashes"]
            assert len(hashes) == 36
            assert hashes["evidence_archive.py"] == expected_archive_sha
            assert ev["policy"]["runtime_code_id"] == lineage["runtime_code_id"]

        pkg_copy = tmp_path / "pkg_lineage_copy"
        shutil.copytree(Path(decision_evidence_module.__file__).resolve().parent, pkg_copy)
        monkeypatch.setattr(
            decision_evidence_module, "__file__", str(pkg_copy / "decision_evidence.py")
        )
        (pkg_copy / "evidence_archive.py").write_text(
            (pkg_copy / "evidence_archive.py").read_text(encoding="utf-8")
            + "\n# reconcile #460 lineage edit\n",
            encoding="utf-8",
        )
        decision_evidence_module._runtime_source_lineage.cache_clear()
        updated_lineage = decision_evidence_module._runtime_source_lineage()
        assert (
            updated_lineage["source_hashes"]["evidence_archive.py"]
            != lineage["source_hashes"]["evidence_archive.py"]
        )
        assert updated_lineage["runtime_code_id"] != lineage["runtime_code_id"]
        for name, digest in lineage["source_hashes"].items():
            if name != "evidence_archive.py":
                assert updated_lineage["source_hashes"][name] == digest
    finally:
        decision_evidence_module._runtime_source_lineage.cache_clear()


def test_legacy_pre_extraction_20_module_payloads_load_and_replay_cleanly(database):
    vec_read = np.asarray([0.8, 0.6, 0.0, 0.0], dtype=np.float32)
    vec_cand_a = np.asarray([0.8, 0.6, 0.0, 0.0], dtype=np.float32)
    vec_cand_b = np.asarray([0.0, 0.6, 0.8, 0.0], dtype=np.float32)

    with transaction() as con:
        source_id = int(
            con.execute("SELECT id FROM sources WHERE is_default=1 LIMIT 1").fetchone()[0]
        )
        con.execute("UPDATE settings SET value='local' WHERE key='embedding_backend'")
        con.execute("UPDATE settings SET value='hashing-768' WHERE key='embedding_model'")
        read_cur = con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source) "
            "VALUES('Legacy Read','A. Reader',5.0,'2026-04-10','fixture')",
        )
        read_id = int(read_cur.lastrowid)
        read_row = dict(con.execute("SELECT * FROM reads WHERE id=?", (read_id,)).fetchone())

        cand_ids = []
        for idx, (title, author, score) in enumerate(
            (("Legacy Alpha", "Writer One", 88.0), ("Legacy Beta", "Writer Two", 81.0)),
            start=1,
        ):
            cur = con.execute(
                "INSERT INTO candidates(source_id,normalized_key,title,author,description,genres,score,status) "
                "VALUES(?,?,?,?,?,'[]',?,'recommended')",
                (source_id, f"legacy-key-{idx}", title, author, f"Synopsis {idx}", score),
            )
            cid = int(cur.lastrowid)
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.9,metadata_confidence=0.8 "
                "WHERE candidate_id=?",
                (cid,),
            )
            cand_ids.append(cid)

        cands = [
            {
                **dict(con.execute("SELECT * FROM candidates WHERE id=?", (cid,)).fetchone()),
                "genres": [],
                "source_weight": 1.0,
                "catalog_confidence": 0.9,
            }
            for cid in cand_ids
        ]
        cand_vecs = {cand_ids[0]: vec_cand_a, cand_ids[1]: vec_cand_b}
        for kind, eid, item, vec in (
            ("read", read_id, read_row, vec_read),
            ("candidate", cand_ids[0], cands[0], vec_cand_a),
            ("candidate", cand_ids[1], cands[1], vec_cand_b),
        ):
            con.execute(
                "INSERT INTO embeddings(entity_type,entity_id,backend,model,vector,dimensions,content_hash) "
                "VALUES(?,?,'local','hashing-768',?,?,?)",
                (kind, eid, vector_blob(vec), int(vec.size), content_hash(document(item))),
            )

        ranked = rank_candidates([read_row], [vec_read], cands, [vec_cand_a, vec_cand_b])
        modern_batch = build_scoring_batch_evidence(
            con,
            captured_at="2026-10-15T00:00:00+00:00",
            read_history=[read_row],
            rated_reads=[read_row],
            candidates=cands,
            ranked=ranked,
            read_vectors=[vec_read],
            candidate_vectors=cand_vecs,
            backend="local",
            model="hashing-768",
            scoring_batch_size=SCORING_BATCH_SIZE,
        )
        modern_decision = build_decision_evidence(
            con,
            base_pool=cands,
            personalized_pool=cands,
            final_pool=cands,
            interaction_events=[],
            cached_vectors=cand_vecs,
            ranking_metadata={},
            discovery_slate_metadata={},
            request_context={"ranking_at": "2026-10-15T00:05:00+00:00"},
        )

        # Strip post-#340 modules from policy.source_hashes to emulate pre-#340 20-module lineage.
        legacy_hashes = {
            k: v
            for k, v in modern_decision["policy"]["source_hashes"].items()
            if k not in {
                "evidence_archive.py", "read_profile.py", "run_metadata.py", "rating_preferences.py",
                "book_reference.py", "lexical.py", "catalog_ratings.py", "rating_picks.py",
                "similar_books.py", "quality.py", "llm_scoring.py",
                "open_catalog.py", "reader_model.py", "reader_interests.py", "llm_taste.py", "pairwise_cache.py",
            }
        }
        assert len(legacy_hashes) == 20
        assert "evidence_archive.py" not in legacy_hashes
        legacy_code_id = "source:" + hashlib.sha256(
            "".join(f"{k}:{v}\n" for k, v in legacy_hashes.items()).encode("utf-8")
        ).hexdigest()

        # 1) Pre-extraction v2 scoring batch & v1 scoring batch (without v2 shelf-boost fields).
        v2_batch = {
            **modern_batch,
            "policy": {
                **modern_batch["policy"],
                "source_hashes": dict(legacy_hashes),
                "runtime_code_id": legacy_code_id,
            },
        }
        v2_batch_public = {k: v for k, v in v2_batch.items() if not k.startswith("_")}
        v2_batch["_raw_json"] = evidence_archive.canonical_json(v2_batch_public)
        assert persist_scoring_batch(con, batch_id="legacy-20mod-batch-v2", evidence=v2_batch) == "complete"

        v1_batch_public = {
            **v2_batch_public,
            "schema_version": 1,
            "input_selection": {
                k: v
                for k, v in v2_batch_public["input_selection"].items()
                if k != "to_read_candidate_ids"
            },
            "candidate_outputs": [
                {
                    k: v
                    for k, v in item.items()
                    if k not in {"base_score", "shelf_boost", "on_goodreads_to_read"}
                }
                for item in v2_batch_public["candidate_outputs"]
            ],
        }
        v1_batch = {
            **v2_batch,
            "schema_version": 1,
            "input_selection": v1_batch_public["input_selection"],
            "candidate_outputs": v1_batch_public["candidate_outputs"],
            "_raw_json": evidence_archive.canonical_json(v1_batch_public),
        }
        assert persist_scoring_batch(con, batch_id="legacy-20mod-batch-v1", evidence=v1_batch) == "complete"

        # 2) Pre-extraction v2 compact decision run, v2 full-pool decision run, and v1 decision run.
        raw_modern_decision = json.loads(modern_decision["_raw_json"])
        v2_compact_payload = {
            **raw_modern_decision,
            "policy": {
                **raw_modern_decision["policy"],
                "source_hashes": dict(legacy_hashes),
                "runtime_code_id": legacy_code_id,
            },
        }
        v2_compact_ev = {
            **dict(modern_decision),
            "policy": v2_compact_payload["policy"],
            "_raw_json": evidence_archive.canonical_json(v2_compact_payload),
        }
        v2_compact_ev.pop("_raw_json_state", None)

        v2_full_payload = {
            **v2_compact_payload,
            "pools": {
                "base": v2_compact_payload["pools"]["base"],
                "personalized": v2_compact_payload["pools"]["base"],
                "final": v2_compact_payload["pools"]["base"],
            },
        }
        v2_full_ev = {
            **v2_compact_ev,
            "pools": v2_full_payload["pools"],
            "_raw_json": evidence_archive.canonical_json(v2_full_payload),
        }

        v1_full_payload = {k: v for k, v in v2_full_payload.items() if k != "stage_inputs"}
        v1_full_payload["schema_version"] = 1
        v1_full_ev = {
            **v2_full_ev,
            "schema_version": 1,
            "_raw_json": evidence_archive.canonical_json(v1_full_payload),
        }
        v1_full_ev.pop("stage_inputs", None)

        for run_id, schema_tag, ev_obj in (
            ("legacy-20mod-run-v2-compact", "v2", v2_compact_ev),
            ("legacy-20mod-run-v2-full", "v2", v2_full_ev),
            ("legacy-20mod-run-v1-full", "v1", v1_full_ev),
        ):
            con.execute(
                "INSERT INTO recommendation_runs(id,policy,policy_version,candidate_count) "
                "VALUES(?,?,?,?)",
                (run_id, "fixture", schema_tag, len(cands)),
            )
            assert persist_run_evidence(con, run_id=run_id, evidence=ev_obj) == "complete"

    with connect() as con:
        for batch_id in ("legacy-20mod-batch-v2", "legacy-20mod-batch-v1"):
            loaded_batch = load_scoring_batch(con, batch_id)
            assert loaded_batch is not None
            assert "evidence_archive.py" not in loaded_batch["decision"]["policy"]["source_hashes"]
            assert len(loaded_batch["decision"]["policy"]["source_hashes"]) == 20
            batch_ver = verify_scoring_batch_replay(loaded_batch)
            assert batch_ver["matches_archived"] is True
            assert batch_ver["max_score_drift"] == 0.0

        for run_id in (
            "legacy-20mod-run-v2-compact",
            "legacy-20mod-run-v2-full",
            "legacy-20mod-run-v1-full",
        ):
            loaded_run = load_decision_evidence(con, run_id)
            assert loaded_run is not None
            assert "evidence_archive.py" not in loaded_run["decision"]["policy"]["source_hashes"]
            assert len(loaded_run["decision"]["policy"]["source_hashes"]) == 20
            run_ver = verify_decision_evidence_replay(loaded_run)
            assert run_ver["matches_archived"] is True
            assert run_ver["max_score_drift"] == 0.0


def test_persist_run_and_scoring_batch_reuse_rotation_budget_counter_per_pr460(
    database, monkeypatch
):
    monkeypatch.setattr(settings, "evidence_rotation_enabled", True)
    vec = np.asarray([0.6, 0.8, 0.0], dtype=np.float32)
    read_item = {
        "id": 1,
        "title": "Fast Path Read",
        "author": "F. Reader",
        "rating": 5.0,
        "read_at": "2026-07-01",
        "genres": "[]",
        "description": "Fast path.",
    }
    cand_item = {
        "id": 2,
        "title": "Fast Path Candidate",
        "author": "F. Writer",
        "description": "Fast path candidate.",
        "genres": "[]",
        "status": "recommended",
        "score": 84.0,
        "source_weight": 1.0,
        "catalog_confidence": 0.9,
    }
    ranked = rank_candidates([read_item], [vec], [cand_item], [vec])

    with connect() as con:
        decision_ev = build_decision_evidence(
            con,
            base_pool=[cand_item],
            personalized_pool=[cand_item],
            final_pool=[cand_item],
            interaction_events=[],
            cached_vectors={2: vec},
            ranking_metadata={},
            discovery_slate_metadata={},
            request_context={"ranking_at": "2026-12-02T00:00:00+00:00"},
        )
        scoring_ev = build_scoring_batch_evidence(
            con,
            captured_at="2026-12-02T00:00:00+00:00",
            read_history=[read_item],
            rated_reads=[read_item],
            candidates=[cand_item],
            ranked=ranked,
            read_vectors=[vec],
            candidate_vectors={2: vec},
            backend="local",
            model="hashing-768",
            scoring_batch_size=SCORING_BATCH_SIZE,
        )

    budget_reads = 0
    setting_reads = 0
    real_used_bytes = decision_evidence_module._evidence_used_bytes
    real_rotation_setting = decision_evidence_module.is_evidence_rotation_enabled

    def _count_budget(connection):
        nonlocal budget_reads
        budget_reads += 1
        return real_used_bytes(connection)

    def _count_setting(connection=None):
        nonlocal setting_reads
        setting_reads += 1
        return real_rotation_setting(connection)

    monkeypatch.setattr(decision_evidence_module, "_evidence_used_bytes", _count_budget)
    monkeypatch.setattr(
        decision_evidence_module, "is_evidence_rotation_enabled", _count_setting
    )

    with transaction() as con:
        assert persist_scoring_batch(con, batch_id="fast-path-batch", evidence=scoring_ev) == "complete"
        assert setting_reads == 0
        assert budget_reads == 1

        con.execute(
            "INSERT INTO recommendation_runs(id,policy,policy_version,candidate_count) "
            "VALUES('fast-path-run','fixture','v2',1)"
        )
        assert persist_run_evidence(con, run_id="fast-path-run", evidence=decision_ev) == "complete"
        assert setting_reads == 0
        assert budget_reads == 2


def test_vector_checksums_and_exact_quota_accounting_after_watermark_rotation(
    database, tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "evidence_rotation_enabled", True)
    rng = np.random.default_rng(7)
    shared_vec = np.asarray([1.0, 0.0, 0.0, 0.0], dtype=np.float32)
    active_read_vec = np.asarray([0.0, 1.0, 0.0, 0.0], dtype=np.float32)
    evicted_batch_vec = np.asarray([0.0, 0.0, 1.0, 0.0], dtype=np.float32)

    with transaction() as con:
        source_id = int(
            con.execute("SELECT id FROM sources WHERE is_default=1 LIMIT 1").fetchone()[0]
        )
        con.execute("UPDATE settings SET value='local' WHERE key='embedding_backend'")
        con.execute("UPDATE settings SET value='hashing-768' WHERE key='embedding_model'")

        read_cur = con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source) "
            "VALUES('Rotation Read','R. Author',5.0,'2026-03-01','fixture')",
        )
        read_id = int(read_cur.lastrowid)
        read_row = dict(con.execute("SELECT * FROM reads WHERE id=?", (read_id,)).fetchone())

        cand_rows = []
        for idx in range(8):
            cur = con.execute(
                "INSERT INTO candidates(source_id,normalized_key,title,author,description,genres,score,status) "
                "VALUES(?,?,?,?,?,'[]',?,'recommended')",
                (
                    source_id,
                    f"rot-cand-{idx}",
                    f"Rotation Book {idx}",
                    f"Author {idx}",
                    f"Detailed synopsis {idx} " * 8,
                    round(90.0 - idx, 2),
                ),
            )
            cid = int(cur.lastrowid)
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.9,metadata_confidence=0.85 "
                "WHERE candidate_id=?",
                (cid,),
            )
            cand_rows.append(
                {
                    **dict(con.execute("SELECT * FROM candidates WHERE id=?", (cid,)).fetchone()),
                    "genres": [],
                    "source_weight": 1.0,
                    "catalog_confidence": 0.9,
                }
            )

        # Unreferenced old scoring batch with its own unique read vector -> should rotate out.
        evicted_ranked = rank_candidates(
            [read_row], [evicted_batch_vec], [cand_rows[0]], [shared_vec]
        )
        evicted_batch_ev = build_scoring_batch_evidence(
            con,
            captured_at="2026-01-01T00:00:00+00:00",
            read_history=[read_row],
            rated_reads=[read_row],
            candidates=[cand_rows[0]],
            ranked=evicted_ranked,
            read_vectors=[evicted_batch_vec],
            candidate_vectors={int(cand_rows[0]["id"]): shared_vec},
            backend="local",
            model="hashing-768",
            scoring_batch_size=SCORING_BATCH_SIZE,
        )
        assert (
            persist_scoring_batch(con, batch_id="evicted-old-batch", evidence=evicted_batch_ev)
            == "complete"
        )
        evicted_only_hash = next(
            item["artifact_hash"]
            for item in evicted_batch_ev["_vector_artifacts"]
            if item["entity_type"] == "read"
        )
        shared_hash = next(
            item["artifact_hash"]
            for item in evicted_batch_ev["_vector_artifacts"]
            if item["entity_type"] == "candidate"
        )

        # Active scoring batch linked from candidates.score_batch_id -> must survive rotation.
        active_ranked = rank_candidates(
            [read_row], [active_read_vec], [cand_rows[0]], [shared_vec]
        )
        active_batch_ev = build_scoring_batch_evidence(
            con,
            captured_at="2026-02-01T00:00:00+00:00",
            read_history=[read_row],
            rated_reads=[read_row],
            candidates=[cand_rows[0]],
            ranked=active_ranked,
            read_vectors=[active_read_vec],
            candidate_vectors={int(cand_rows[0]["id"]): shared_vec},
            backend="local",
            model="hashing-768",
            scoring_batch_size=SCORING_BATCH_SIZE,
        )
        assert (
            persist_scoring_batch(con, batch_id="active-linked-batch", evidence=active_batch_ev)
            == "complete"
        )
        con.execute(
            "UPDATE candidates SET score_batch_id='active-linked-batch' WHERE id=?",
            (int(cand_rows[0]["id"]),),
        )
        cand_rows[0]["score_batch_id"] = "active-linked-batch"

        # Tampered decision vector digest fails open to an explicit incomplete marker.
        tampered_run_ev = build_decision_evidence(
            con,
            base_pool=[cand_rows[0]],
            personalized_pool=[cand_rows[0]],
            final_pool=[cand_rows[0]],
            interaction_events=[],
            cached_vectors={int(cand_rows[0]["id"]): shared_vec},
            ranking_metadata={},
            discovery_slate_metadata={},
            request_context={"ranking_at": "2026-02-02T00:00:00+00:00"},
        )
        con.execute(
            "INSERT INTO recommendation_runs(id,policy,policy_version,candidate_count) "
            "VALUES('tampered-digest-run','fixture','v2',1)"
        )
        assert (
            persist_run_evidence(
                con,
                run_id="tampered-digest-run",
                evidence={
                    **dict(tampered_run_ev),
                    "_vector_artifacts": [
                        {**tampered_run_ev["_vector_artifacts"][0], "vector_sha256": "f" * 64}
                    ],
                },
            )
            == "incomplete"
        )
        assert (
            con.execute(
                "SELECT reason FROM recommendation_run_evidence WHERE run_id='tampered-digest-run'"
            ).fetchone()["reason"]
            == "invalid_vector_checksum"
        )

    # Attributed run sharing `shared_vec` -> must survive watermark rotation intact.
    with connect() as con:
        attr_ev = build_decision_evidence(
            con,
            base_pool=[cand_rows[0]],
            personalized_pool=[cand_rows[0]],
            final_pool=[cand_rows[0]],
            interaction_events=[],
            cached_vectors={int(cand_rows[0]["id"]): shared_vec},
            ranking_metadata={},
            discovery_slate_metadata={},
            request_context={"ranking_at": "2026-02-10T00:00:00+00:00"},
        )
        attr_ev["captured_at"] = "2026-02-10T00:00:00+00:00"
    attributed_run_id = create_recommendation_run([cand_rows[0]], decision_evidence=attr_ev)
    with transaction() as con:
        record_event_in_connection(
            con,
            event_key="rot-attributed-save",
            candidate_id=int(cand_rows[0]["id"]),
            event_type="save",
            run_id=attributed_run_id,
            label=1.0,
            label_kind="save",
            confidence=0.9,
            occurred_at="2026-02-10T00:05:00+00:00",
        )

    # Unattributed runs each carrying `shared_vec` + a unique vector + exposures + visible events.
    unattributed_runs: list[str] = []
    unattributed_unique_hashes: list[str] = []
    for idx in range(1, 7):
        unique_vec = rng.standard_normal(4).astype(np.float32)
        unique_vec /= np.linalg.norm(unique_vec)
        cand = cand_rows[idx]
        ts = f"2026-03-0{idx}T00:00:00+00:00"
        with connect() as con:
            run_ev = build_decision_evidence(
                con,
                base_pool=[cand_rows[0], cand],
                personalized_pool=[cand_rows[0], cand],
                final_pool=[cand_rows[0], cand],
                interaction_events=[],
                cached_vectors={int(cand_rows[0]["id"]): shared_vec, int(cand["id"]): unique_vec},
                ranking_metadata={},
                discovery_slate_metadata={},
                request_context={"ranking_at": ts},
            )
            run_ev["captured_at"] = ts
        unique_art_hash = next(
            item["artifact_hash"]
            for item in run_ev["_vector_artifacts"]
            if int(item["entity_id"]) == int(cand["id"])
        )
        run_id = create_recommendation_run([cand_rows[0], cand], decision_evidence=run_ev)
        with transaction() as con:
            record_event_in_connection(
                con,
                event_key=f"rot-visible-{idx}",
                candidate_id=int(cand["id"]),
                event_type="visible",
                run_id=run_id,
                occurred_at=ts,
            )
        unattributed_runs.append(run_id)
        unattributed_unique_hashes.append(unique_art_hash)

    with connect() as con:
        used_before = evidence_archive.archive_used_bytes(con)
        assert used_before == _expected_evidence_budget_bytes(con)

    # Set quota so incoming artifacts cross the 80% high watermark and force rotation to <= 65%.
    tight_quota = int(used_before / 0.84)
    monkeypatch.setattr(decision_evidence_module, "MAX_STORED_EVIDENCE_BYTES", tight_quota)

    newest_vec = np.asarray([0.5, 0.5, 0.5, 0.5], dtype=np.float32)
    newest_cand = cand_rows[7]
    with connect() as con:
        newest_ev = build_decision_evidence(
            con,
            base_pool=[cand_rows[0], newest_cand],
            personalized_pool=[cand_rows[0], newest_cand],
            final_pool=[cand_rows[0], newest_cand],
            interaction_events=[],
            cached_vectors={
                int(cand_rows[0]["id"]): shared_vec,
                int(newest_cand["id"]): newest_vec,
            },
            ranking_metadata={},
            discovery_slate_metadata={},
            request_context={"ranking_at": "2026-04-01T00:00:00+00:00"},
        )
        newest_ev["captured_at"] = "2026-04-01T00:00:00+00:00"
    newest_run_id = create_recommendation_run([cand_rows[0], newest_cand], decision_evidence=newest_ev)

    with connect() as con:
        used_after = evidence_archive.archive_used_bytes(con)
        expected_after = _expected_evidence_budget_bytes(con)
        summary = evidence_budget_summary(con)
        assert used_after == expected_after
        assert summary["used_bytes"] == expected_after
        assert used_after <= tight_quota

        # Unreferenced batch, incomplete marker, and oldest unattributed runs rotated out.
        assert load_scoring_batch(con, "evicted-old-batch") is None
        assert load_decision_evidence(con, "tampered-digest-run") is None
        assert load_decision_evidence(con, unattributed_runs[0]) is None

        # Unique vector blobs belonging only to rotated artifacts were pruned; shared vector survived.
        stored_vector_hashes = {
            str(row["artifact_hash"])
            for row in con.execute(
                "SELECT artifact_hash FROM recommendation_evidence_vectors"
            ).fetchall()
        }
        assert evicted_only_hash not in stored_vector_hashes
        assert unattributed_unique_hashes[0] not in stored_vector_hashes
        assert shared_hash in stored_vector_hashes

        # Every stored vector row is still referenced by at least one live run or batch link.
        orphan_vectors = int(
            con.execute(
                """
                SELECT COUNT(*) FROM recommendation_evidence_vectors v
                WHERE NOT EXISTS (
                    SELECT 1 FROM recommendation_run_evidence_vectors rv
                    WHERE rv.artifact_hash = v.artifact_hash
                )
                  AND NOT EXISTS (
                    SELECT 1 FROM scoring_batch_vectors bv
                    WHERE bv.artifact_hash = v.artifact_hash
                )
                """
            ).fetchone()[0]
        )
        assert orphan_vectors == 0

        # Surviving active batch, attributed run, and newest run pass vector checksum + zero-drift replay.
        loaded_active_batch = load_scoring_batch(con, "active-linked-batch")
        assert loaded_active_batch is not None
        batch_replay = verify_scoring_batch_replay(loaded_active_batch)
        assert batch_replay["matches_archived"] is True
        assert batch_replay["max_score_drift"] == 0.0

        for surviving_run_id in (attributed_run_id, newest_run_id):
            loaded_run = load_decision_evidence(con, surviving_run_id)
            assert loaded_run is not None
            assert loaded_run["capture_status"] == "complete"
            run_replay = verify_decision_evidence_replay(loaded_run)
            assert run_replay["matches_archived"] is True
            assert run_replay["max_score_drift"] == 0.0

    # Verify corrupting a surviving shared vector blob on disk fails closed on checksum verification.
    corrupt_db = tmp_path / "corrupt-post-rotation.db"
    shutil.copy2(database, corrupt_db)
    raw_con = sqlite3.connect(corrupt_db)
    raw_con.row_factory = sqlite3.Row
    try:
        raw_con.execute("DROP TRIGGER recommendation_evidence_vectors_immutable")
        raw_con.execute(
            "UPDATE recommendation_evidence_vectors SET vector = ? WHERE artifact_hash = ?",
            (b"\x00" * 16, shared_hash),
        )
        raw_con.commit()
        with pytest.raises(ValueError, match="Recommendation evidence vector checksum does not match"):
            load_decision_evidence(raw_con, attributed_run_id)
        with pytest.raises(ValueError, match="Scoring batch vector checksum does not match"):
            load_scoring_batch(raw_con, "active-linked-batch")
    finally:
        raw_con.close()


def test_raw_json_state_avoids_reference_cycles_and_preserves_root_identity(database):
    import gc
    import weakref

    vec_read = np.asarray([1.0, 0.0, 0.0], dtype=np.float32)
    vec_cand = np.asarray([0.8, 0.6, 0.0], dtype=np.float32)
    read_row = {
        "id": 1,
        "title": "Cycle Check Read",
        "author": "R. Author",
        "rating": 5.0,
        "read_at": "2026-01-01",
        "genres": '["Fiction"]',
        "description": "Read description.",
    }
    cand_row = {
        "id": 2,
        "title": "Cycle Check Candidate",
        "author": "C. Author",
        "description": "Candidate description.",
        "genres": '["Fiction"]',
        "status": "recommended",
        "score": 82.0,
        "source_weight": 1.0,
        "catalog_confidence": 0.85,
    }
    ranked = rank_candidates([read_row], [vec_read], [cand_row], [vec_cand])

    with connect() as con:
        gc.collect()
        was_enabled = gc.isenabled()
        gc.disable()
        try:
            scoring_ev = build_scoring_batch_evidence(
                con,
                captured_at="2026-11-28T00:00:00+00:00",
                read_history=[read_row],
                rated_reads=[read_row],
                candidates=[cand_row],
                ranked=ranked,
                read_vectors=[vec_read],
                candidate_vectors={2: vec_cand},
                backend="local",
                model="hashing-768",
                scoring_batch_size=SCORING_BATCH_SIZE,
            )
            scoring_state = scoring_ev["_raw_json_state"]
            assert scoring_ev is scoring_state.root
            assert dict(scoring_ev) is not scoring_state.root
            scoring_ref = weakref.ref(scoring_ev)
            cand_list_ref = weakref.ref(scoring_ev["candidate_inputs"])
            del scoring_ev
            assert scoring_ref() is None
            assert cand_list_ref() is None
            assert scoring_state.root is None

            decision_ev = build_decision_evidence(
                con,
                base_pool=[cand_row],
                personalized_pool=[cand_row],
                final_pool=[cand_row],
                interaction_events=[],
                cached_vectors={2: vec_cand},
                ranking_metadata={},
                discovery_slate_metadata={},
                request_context={"ranking_at": "2026-11-28T00:00:00+00:00"},
            )
            decision_state = decision_ev["_raw_json_state"]
            assert decision_ev is decision_state.root
            assert dict(decision_ev) is not decision_state.root
            decision_ref = weakref.ref(decision_ev)
            del decision_ev
            assert decision_ref() is None
            assert decision_state.root is None
        finally:
            if was_enabled:
                gc.enable()


class _CountingConnectionProxy:
    def __init__(self, con: sqlite3.Connection, on_executemany=None):
        self._con = con
        self._on_executemany = on_executemany
        self.execute_calls: list[str] = []
        self.executemany_calls: list[tuple[str, int]] = []

    def execute(self, sql: str, params=()):
        self.execute_calls.append(sql)
        return self._con.execute(sql, params)

    def executemany(self, sql: str, seq_of_parameters):
        rows = list(seq_of_parameters)
        self.executemany_calls.append((sql, len(rows)))
        if self._on_executemany is not None:
            self._on_executemany(self._con, sql, rows)
        return self._con.executemany(sql, rows)


def _make_vector_record(entity_type: str, entity_id: int, raw: bytes):
    backend = "local"
    model = "hashing-768"
    dimensions = len(raw) // 4
    artifact_hash, vector_sha256 = evidence_archive.compute_vector_digests(
        backend=backend,
        model=model,
        dimensions=dimensions,
        raw=raw,
    )
    descriptor = {
        "entity_type": entity_type,
        "entity_id": entity_id,
        "backend": backend,
        "model": model,
        "dimensions": dimensions,
        "encoding": "float32-le",
        "source_content_hash": f"src-{entity_id}",
        "artifact_hash": artifact_hash,
        "vector_sha256": vector_sha256,
    }
    return descriptor, raw, artifact_hash


def test_persist_and_load_vectors_use_batched_queries_and_cache_digests(
    database, monkeypatch
):
    import threading

    rng = np.random.default_rng(42)
    unique_raws = [
        rng.standard_normal(16).astype(np.float32).tobytes() for _ in range(750)
    ]
    records = []
    descriptors = []
    # 750 unique vectors + 100 duplicate-hash links = 850 total links across 2 chunks (400 + 350)
    for idx in range(850):
        raw = unique_raws[idx if idx < 750 else idx - 750]
        descriptor, raw_bytes, artifact_hash = _make_vector_record(
            "candidate", idx + 1, raw
        )
        records.append((descriptor, raw_bytes, artifact_hash))
        descriptors.append(descriptor)

    sleep_calls: list[float] = []
    monkeypatch.setattr(
        evidence_archive.time,
        "sleep",
        lambda seconds: sleep_calls.append(seconds),
    )

    with transaction() as con:
        for batch_id in ("batch-cold", "batch-warm"):
            con.execute(
                "INSERT INTO scoring_batches("
                "id,schema_version,capture_status,reason,captured_at,"
                "payload_encoding,payload,payload_sha256,payload_bytes,"
                "read_count,candidate_count,vector_count) "
                "VALUES(?,2,'complete','','2026-12-01T00:00:00+00:00','zlib-json',X'00','stub-sha',1,0,0,?)",
                (batch_id, len(records)),
            )

    # Cold write on a worker thread: 2 chunked SELECTs, 2 executemany calls, 0 sleeps.
    cold_execute_calls: list[str] = []
    cold_executemany_calls: list[tuple[str, int]] = []
    worker_exc: list[BaseException] = []

    def _run_cold_write():
        try:
            with transaction() as worker_con:
                cold_proxy = _CountingConnectionProxy(worker_con)
                evidence_archive.persist_vector_artifacts(
                    cold_proxy,
                    owner_id="batch-cold",
                    vector_records=records,
                    link_table="scoring_batch_vectors",
                    owner_column="batch_id",
                    collision_label="Scoring",
                )
                cold_execute_calls.extend(cold_proxy.execute_calls)
                cold_executemany_calls.extend(cold_proxy.executemany_calls)
        except BaseException as exc:
            worker_exc.append(exc)

    worker = threading.Thread(target=_run_cold_write)
    worker.start()
    worker.join()
    assert not worker_exc
    assert sleep_calls == []
    assert len(cold_execute_calls) == 2
    assert all("WHERE artifact_hash IN (" in sql for sql in cold_execute_calls)
    assert len(cold_executemany_calls) == 2
    assert cold_executemany_calls[0][1] == 750
    assert cold_executemany_calls[1][1] == 850

    with transaction() as con:
        # Warm write reusing existing hashes: 2 chunked SELECTs, 1 executemany (links only).
        warm_proxy = _CountingConnectionProxy(con)
        evidence_archive.persist_vector_artifacts(
            warm_proxy,
            owner_id="batch-warm",
            vector_records=records,
            link_table="scoring_batch_vectors",
            owner_column="batch_id",
            collision_label="Scoring",
        )
        assert len(warm_proxy.execute_calls) == 2
        assert len(warm_proxy.executemany_calls) == 1
        assert warm_proxy.executemany_calls[0][1] == 850

        # Batched read: 2 chunked SELECT JOINs, 750 digest computations (cached per artifact_hash).
        digest_calls = 0
        orig_compute_digests = evidence_archive.compute_vector_digests

        def _counting_compute_digests(**kwargs):
            nonlocal digest_calls
            digest_calls += 1
            return orig_compute_digests(**kwargs)

        monkeypatch.setattr(
            evidence_archive, "compute_vector_digests", _counting_compute_digests
        )
        read_proxy = _CountingConnectionProxy(con)
        loaded = evidence_archive.load_verified_vectors(
            read_proxy,
            owner_id="batch-cold",
            descriptors=descriptors,
            expected_count=len(descriptors),
            link_table="scoring_batch_vectors",
            owner_column="batch_id",
            artifact_label="scoring batch",
        )
        assert len(read_proxy.execute_calls) == 2
        assert digest_calls == 750
        assert len(loaded) == 850
        assert loaded[0]["vector_bytes"] == unique_raws[0]
        assert loaded[750]["vector_bytes"] == unique_raws[0]


def test_persist_vector_artifacts_edge_cases_and_concurrent_race(database):
    raw_a = np.asarray([1.0, 0.0, 0.0, 0.0], dtype=np.float32).tobytes()
    raw_b = np.asarray([0.0, 1.0, 0.0, 0.0], dtype=np.float32).tobytes()
    desc_1, _, hash_a = _make_vector_record("candidate", 1, raw_a)
    desc_2, _, _ = _make_vector_record("candidate", 2, raw_a)

    with transaction() as con:
        for batch_id in ("empty-batch", "race-ok-batch", "race-collision-batch"):
            con.execute(
                "INSERT INTO scoring_batches("
                "id,schema_version,capture_status,reason,captured_at,"
                "payload_encoding,payload,payload_sha256,payload_bytes,"
                "read_count,candidate_count,vector_count) "
                "VALUES(?,2,'complete','','2026-12-01T00:00:00+00:00','zlib-json',X'00','stub-sha',1,0,0,0)",
                (batch_id,),
            )

        # Empty vector_records executes no SQL and still validates link_table.
        empty_proxy = _CountingConnectionProxy(con)
        evidence_archive.persist_vector_artifacts(
            empty_proxy,
            owner_id="empty-batch",
            vector_records=[],
            link_table="scoring_batch_vectors",
            owner_column="batch_id",
            collision_label="Scoring",
        )
        assert empty_proxy.execute_calls == []
        assert empty_proxy.executemany_calls == []

        with pytest.raises(KeyError):
            evidence_archive.persist_vector_artifacts(
                empty_proxy,
                owner_id="empty-batch",
                vector_records=[],
                link_table="unknown_table",
                owner_column="batch_id",
                collision_label="Scoring",
            )

        # Empty load_verified_vectors executes no SQL when expected_count == 0.
        assert (
            evidence_archive.load_verified_vectors(
                empty_proxy,
                owner_id="empty-batch",
                descriptors=[],
                expected_count=0,
                link_table="scoring_batch_vectors",
                owner_column="batch_id",
                artifact_label="scoring batch",
            )
            == []
        )
        assert empty_proxy.execute_calls == []

        # In-batch byte mismatch for the same artifact_hash fails immediately without SQL.
        mismatch_proxy = _CountingConnectionProxy(con)
        with pytest.raises(ValueError, match="Scoring vector artifact hash collision"):
            evidence_archive.persist_vector_artifacts(
                mismatch_proxy,
                owner_id="empty-batch",
                vector_records=[
                    (desc_1, raw_a, hash_a),
                    (desc_2, raw_b, hash_a),
                ],
                link_table="scoring_batch_vectors",
                owner_column="batch_id",
                collision_label="Scoring",
            )
        assert mismatch_proxy.execute_calls == []
        assert mismatch_proxy.executemany_calls == []

        # Simulated concurrent insert with identical bytes: rowcount mismatch triggers verification and succeeds.
        def _inject_identical(inner_con, sql, _rows):
            if "INSERT OR IGNORE INTO recommendation_evidence_vectors" in sql:
                inner_con.execute(
                    "INSERT INTO recommendation_evidence_vectors("
                    "artifact_hash,backend,model,dimensions,encoding,vector) "
                    "VALUES(?,?,?,?,?,?)",
                    (hash_a, "local", "hashing-768", 4, "float32-le", raw_a),
                )

        race_ok_proxy = _CountingConnectionProxy(con, on_executemany=_inject_identical)
        evidence_archive.persist_vector_artifacts(
            race_ok_proxy,
            owner_id="race-ok-batch",
            vector_records=[(desc_1, raw_a, hash_a)],
            link_table="scoring_batch_vectors",
            owner_column="batch_id",
            collision_label="Scoring",
        )
        # 1 pre-check SELECT + 1 post-INSERT verification SELECT after rowcount == 0
        assert len(race_ok_proxy.execute_calls) == 2

        # Simulated concurrent insert with conflicting bytes: verification detects hash collision.
        desc_b, _, hash_b = _make_vector_record("candidate", 3, raw_b)

        def _inject_conflicting(inner_con, sql, _rows):
            if "INSERT OR IGNORE INTO recommendation_evidence_vectors" in sql:
                inner_con.execute(
                    "INSERT INTO recommendation_evidence_vectors("
                    "artifact_hash,backend,model,dimensions,encoding,vector) "
                    "VALUES(?,?,?,?,?,?)",
                    (hash_b, "local", "hashing-768", 4, "float32-le", raw_a),
                )

        race_bad_proxy = _CountingConnectionProxy(
            con, on_executemany=_inject_conflicting
        )
        with pytest.raises(ValueError, match="Scoring vector artifact hash collision"):
            evidence_archive.persist_vector_artifacts(
                race_bad_proxy,
                owner_id="race-collision-batch",
                vector_records=[(desc_b, raw_b, hash_b)],
                link_table="scoring_batch_vectors",
                owner_column="batch_id",
                collision_label="Scoring",
            )


def test_load_decision_evidence_include_vectors_false_skips_vector_queries_and_verifies_manifest(
    database, tmp_path
):
    vec_cand = np.asarray([0.8, 0.6, 0.0, 0.0], dtype=np.float32)
    cand_row = {
        "id": 2,
        "title": "Rerank Replay Candidate",
        "author": "C. Author",
        "description": "Candidate description.",
        "genres": '["Fiction"]',
        "status": "recommended",
        "score": 82.0,
        "source_weight": 1.0,
        "catalog_confidence": 0.85,
    }
    run_id = "run-include-vectors-false"
    with transaction() as con:
        con.execute(
            "INSERT INTO recommendation_runs(id,policy,policy_version,candidate_count) "
            "VALUES(?,?,?,?)",
            (run_id, "fixture", "v2", 1),
        )
        decision_ev = build_decision_evidence(
            con,
            base_pool=[cand_row],
            personalized_pool=[cand_row],
            final_pool=[cand_row],
            interaction_events=[],
            cached_vectors={2: vec_cand},
            ranking_metadata={},
            discovery_slate_metadata={},
            request_context={"ranking_at": "2026-12-01T00:00:00+00:00"},
            llm_rerank_settings={"enabled": True, "top_k": 5, "max_delta": 10.0},
            llm_rerank_output={"status": "applied"},
            llm_rerank_rankings=[{"id": 2, "reason": "Top pick"}],
        )
        assert persist_run_evidence(con, run_id=run_id, evidence=decision_ev) == "complete"

    with connect() as con:
        traced_sql: list[str] = []
        con.set_trace_callback(traced_sql.append)
        try:
            meta_only = load_decision_evidence(con, run_id, include_vectors=False)
        finally:
            con.set_trace_callback(None)

        assert meta_only is not None
        assert meta_only["capture_status"] == "complete"
        assert meta_only["decision"]["stage_inputs"]["llm_rerank"]["mode"] == "listwise"
        assert len(meta_only["decision"]["vectors"]) == 1
        assert "vector_bytes" not in meta_only["decision"]["vectors"][0]
        assert not any(
            "recommendation_run_evidence_vectors" in sql
            or "recommendation_evidence_vectors" in sql
            for sql in traced_sql
        )

    # Verify corrupting vector_count or payload_sha256 still fails closed with include_vectors=False.
    corrupt_db = tmp_path / "corrupt-include-vectors-false.db"
    shutil.copy2(database, corrupt_db)
    raw_con = sqlite3.connect(corrupt_db)
    raw_con.row_factory = sqlite3.Row
    try:
        raw_con.execute("DROP TRIGGER recommendation_run_evidence_immutable")
        raw_con.execute(
            "UPDATE recommendation_run_evidence SET vector_count = 99 WHERE run_id = ?",
            (run_id,),
        )
        raw_con.commit()
        with pytest.raises(
            ValueError, match="Recommendation evidence vector count does not match"
        ):
            load_decision_evidence(raw_con, run_id, include_vectors=False)

        raw_con.execute(
            "UPDATE recommendation_run_evidence SET vector_count = 1, payload_sha256 = 'bad' WHERE run_id = ?",
            (run_id,),
        )
        raw_con.commit()
        with pytest.raises(
            ValueError, match="Recommendation evidence checksum does not match"
        ):
            load_decision_evidence(raw_con, run_id, include_vectors=False)
    finally:
        raw_con.close()
