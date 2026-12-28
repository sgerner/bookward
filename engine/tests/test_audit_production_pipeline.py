import base64
import hashlib
import importlib.util
import json
from pathlib import Path

import numpy as np
import pytest

from afterword_engine.embeddings import content_hash
from afterword_engine.scoring import document

SPEC = importlib.util.spec_from_file_location("audit_production_pipeline", Path(__file__).resolve().parents[1] / "scripts" / "audit_production_pipeline.py")
audit = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(audit)


def fixture_snapshot():
    reads = [
        {"id": 1, "title": "Loved", "author": "One", "rating": 5},
        {"id": 2, "title": "Disliked", "author": "Two", "rating": 1},
    ]
    candidates = [
        {"id": 10, "title": "Better match", "author": "Three", "source_id": 1, "genres": "[]", "description": "", "status": "recommended", "score": 10},
        {"id": 11, "title": "Other match", "author": "Four", "source_id": 1, "genres": "[]", "description": "", "status": "recommended", "score": 90},
    ]
    vectors = {}
    for kind, items, values in (("read", reads, [[1, 0], [1, 0]]), ("candidate", candidates, [[.8, .6], [.2, np.sqrt(.96)]])):
        for item, value in zip(items, values):
            vectors[kind, item["id"]] = {"entity_type": kind, "entity_id": item["id"], "backend": "local", "model": "hashing-768", "vector": base64.b64encode(np.asarray(value, dtype=np.float32).tobytes()).decode(), "dimensions": 2, "content_hash": content_hash(document(item))}
    return {
        "reads": reads, "candidates": candidates,
        "sources": [{"id": 1, "name": "Source", "enabled": 1, "weight": 1}],
        "candidate_quality": [{"candidate_id": item["id"], "quality_status": "accepted", "quality_score": 1, "metadata_confidence": .45} for item in candidates],
        "embeddings": list(vectors.values()),
        "settings": [{"key": "embedding_backend", "value": "local"}, {"key": "embedding_model", "value": "hashing-768"}],
    }


def test_source_removal_precedes_confidence_and_neutralization_is_pure():
    snapshot = fixture_snapshot()
    reads = snapshot["reads"]
    read_vectors = [np.array([1, 0], dtype=np.float32)] * 2
    candidate = {"id": 3, "title": "Target", "author": "Other", "description": "", "genres": "[]", "catalog_confidence": 1, "source_weight": .6}
    query = np.array([.5, np.sqrt(.75)], dtype=np.float32)
    scores = {arm: audit._rank_recomputed(arm, reads=reads, read_vectors=read_vectors, candidate_rows=[candidate], candidate_vectors=[query])[0] for arm in ("current", "source_neutral", "metadata_neutral")}
    # Raw preference score=54, source penalty=-2, confidence=.45.
    assert scores["current"]["score"] == 50.9
    assert scores["source_neutral"]["score"] == 51.8
    assert scores["metadata_neutral"]["score"] == 52.0
    assert candidate["catalog_confidence"] == 1
    assert candidate["source_weight"] == .6


@pytest.mark.parametrize("context,protected", [
    ({"exploration_stable_top_k": 0}, 0),
    ({"exploration_stable_top_k": 8}, 8),
    ({}, 4),
])
def test_audit_uses_recorded_exploration_prefix(context, protected):
    rows, _, _ = audit._apply_serving_stages(
        [{"id": i} for i in range(12)], [], {},
        now=audit._as_datetime("2026-10-02T00:00:00Z"),
        runtime={"exploration_enabled": True, "exploration_epsilon": 1.0, **context},
        interaction_enabled=False, slate_enabled=False,
    )
    assert [item["id"] for item in rows[:protected]] == list(range(protected))
    assert all(item["propensity"] == 1 for item in rows[:protected])
    assert all(item["propensity"] == pytest.approx(1 / (12 - protected)) for item in rows[protected:])


def test_inactive_interaction_ablation_preserves_recomputed_sql_order():
    snapshot = fixture_snapshot()
    with audit._fixture_connection(snapshot) as con:
        base = audit.recommendation_list(con, status="recommended", limit=None)
        assert [row["id"] for row in base] == [11, 10]
        report, coverage = audit._recomputed_arms(snapshot, con, scope="recommended", persisted_base=base, events=[], now=audit._as_datetime("2026-10-02T00:00:00Z"), backend="local", model="hashing-768", runtime={})
    assert coverage["common_complete_recompute_candidates"] == 2
    assert report["persisted_to_recomputed_drift"]["changed_candidates"] == 2
    assert report["arms"]["interaction_off"]["rank_movement_vs_recomputed_current"]["moved_candidates"] == 0
    assert report["arms"]["slate_off"]["rank_movement_vs_recomputed_current"]["moved_candidates"] == 0


def test_stale_cache_omitted_equally_and_never_promotes_new_rows():
    snapshot = fixture_snapshot()
    snapshot["embeddings"][-1]["content_hash"] = "stale"
    snapshot["candidates"][0]["status"] = "new"
    with audit._fixture_connection(snapshot) as con:
        base = audit.recommendation_list(con, status="recommended", limit=None)
        report, coverage = audit._recomputed_arms(snapshot, con, scope="recommended", persisted_base=base, events=[], now=audit._as_datetime("2026-10-02T00:00:00Z"), backend="local", model="hashing-768", runtime={})
    assert coverage["new_candidates_not_promoted"] == 1
    assert coverage["dropped_recommended_candidates"] == 1
    assert report["status"] == "unidentifiable_from_cached_vectors"
    assert report["arms"] == {}


def test_reference_requires_identical_order_not_just_identical_scores():
    rows = [{"id": 1, "score": 50, "status": "recommended"}, {"id": 2, "score": 50, "status": "recommended"}]
    generated = {"base": rows, "personalized": rows, "final": list(reversed(rows)), "learning": {}, "slate": {}}
    reference = {"base": rows, "personalized": rows, "final": rows, "interaction_diagnostics": {}, "slate_diagnostics": {}}
    result = audit._compare_reference(generated, reference)
    assert result["exact"] is False
    assert result["stages"]["final"]["mismatched_rows"] == 2


def test_score_changes_join_by_candidate_id_after_reranking():
    left = [{"id": 1, "score": 50}, {"id": 2, "score": 49}]
    right = [{"id": 2, "score": 51}, {"id": 1, "score": 50}]
    result = audit._score_change_summary(left, right)
    assert result["changed_candidates"] == 1
    assert result["maximum_absolute_delta"] == 2


def test_metadata_slices_use_original_confidence():
    left = [{"id": 1, "score": 50, "metadata_confidence": .3}]
    right = [{"id": 1, "score": 52, "metadata_confidence": 1}]
    assert audit._metadata_slices(left, right) == {"0.25-0.50": {"candidates": 1, "mean_score_delta": 2, "changed_candidates": 1}}


def test_cache_correction_keeps_original_event_id_for_supersession():
    snapshot = fixture_snapshot()
    event = {"id": 10, "candidate_id": 11, **{key: snapshot["candidates"][1][key] for key in ("title", "author", "description", "genres")}}
    with audit._fixture_connection(snapshot) as con:
        base = audit.recommendation_list(con, status="recommended", limit=None)
        buggy, _ = audit._cache_items(base, [event], con, corrected_event_key=False)
        corrected, _ = audit._cache_items(base, [event], con)
    assert 10 not in buggy
    assert set(corrected) == {10, 11}
    assert event["id"] == 10


def test_current_rank_uses_embedding_provenance_and_optional_references(monkeypatch):
    marker = object()
    monkeypatch.setattr(audit, "load_book_reference", lambda: marker)
    monkeypatch.setattr(audit, "load_reader_model", lambda: marker)
    monkeypatch.setattr(audit, "load_open_catalog", lambda: marker)
    seen = {}
    monkeypatch.setattr(audit, "rank_candidates", lambda *args, **kwargs: seen.update(kwargs) or [])
    context = audit._current_scoring_context({}, "local", "hashing-768")
    assert context["policy"] == "v10" and context["policy_source"] == "current_policy_assumed"
    audit._rank_recomputed("current", reads=[], read_vectors=[], candidate_rows=[], candidate_vectors=[], context=context)
    assert seen["exact_words"] is True and seen["semantic_interests"] is False
    assert seen["calibrated_topics"] is True
    assert seen["book_reference"] is marker and seen["reader_model"] is marker
    assert seen["open_catalog"] is marker and seen["reader_interests"] is True
    assert seen["min_personal_ratings"] == audit.LOCAL_CONFIDENCE_MIN_RATINGS
    assert seen["short_local_history_through"] is None  # Catalog marker has no library supplement.
    from types import SimpleNamespace
    monkeypatch.setattr(audit, "load_open_catalog", lambda: SimpleNamespace(library=marker))
    context = audit._current_scoring_context({}, "local", "hashing-768")
    audit._rank_recomputed("current", reads=[], read_vectors=[], candidate_rows=[], candidate_vectors=[], context=context)
    assert seen["short_local_history_through"] == 6
    assert context["local_bundle_sha256"]["library_subjects"] == audit.SUBJECTS_SHA256
    context = audit._current_scoring_context({"runtime": {"scoring_policy": "v9"}}, "local", "hashing-768")
    audit._rank_recomputed("current", reads=[], read_vectors=[], candidate_rows=[], candidate_vectors=[], context=context)
    assert seen["short_local_history_through"] is None
    context = audit._current_scoring_context({"runtime": {"community_ratings_enabled": False}}, "ollama", "qwen")
    audit._rank_recomputed("current", reads=[], read_vectors=[], candidate_rows=[], candidate_vectors=[], context=context)
    assert seen["semantic_interests"] is True and seen["exact_words"] is False
    assert seen["calibrated_topics"] is False
    assert seen["book_reference"] is None and seen["reader_model"] is None
    assert seen["min_personal_ratings"] is None
    context = audit._current_scoring_context({"runtime": {"scoring_policy": "v6"}}, "local", "hashing-768")
    audit._rank_recomputed("current", reads=[], read_vectors=[], candidate_rows=[], candidate_vectors=[], context=context)
    assert seen["reader_interests"] is True and seen["calibrated_topics"] is False
    assert seen["min_personal_ratings"] is None
    context = audit._current_scoring_context(
        {"runtime": {"scoring_policy": "rank-candidates-topic-calibration-v7"}}, "local", "hashing-768"
    )
    audit._rank_recomputed("current", reads=[], read_vectors=[], candidate_rows=[], candidate_vectors=[], context=context)
    assert seen["reader_interests"] is True and seen["calibrated_topics"] is True
    assert seen["min_personal_ratings"] is None
    context = audit._current_scoring_context(
        {"runtime": {"scoring_policy": "rank-candidates-personal-confidence-v8"}}, "local", "hashing-768"
    )
    audit._rank_recomputed("current", reads=[], read_vectors=[], candidate_rows=[], candidate_vectors=[], context=context)
    assert context["policy"] == "v8" and context["policy_source"] == "snapshot_runtime"
    assert seen["calibrated_topics"] is True
    assert seen["min_personal_ratings"] == audit.LOCAL_CONFIDENCE_MIN_RATINGS
    context = audit._current_scoring_context({"runtime": {"scoring_policy": "v5"}}, "local", "hashing-768")
    audit._rank_recomputed("current", reads=[], read_vectors=[], candidate_rows=[], candidate_vectors=[], context=context)
    assert seen["book_reference"] is marker and seen["reader_model"] is None
    assert seen["reader_interests"] is False and context["policy_source"] == "snapshot_runtime"


def test_missing_embedding_settings_use_unique_cache_target_and_disclose_assumption():
    snapshot = fixture_snapshot()
    snapshot["settings"] = []
    assert audit._snapshot_embedding_target(snapshot) == ("local", "hashing-768", "unique_cache_target_assumed")
    with audit._fixture_connection(snapshot, embedding_target=("local", "hashing-768")) as con:
        base = audit.recommendation_list(con, status="recommended", limit=None)
        cached, _ = audit._cache_items(base, [], con)
    assert set(cached) == {10, 11}
    snapshot["embeddings"].append({**snapshot["embeddings"][0], "backend": "ollama", "model": "other"})
    assert audit._snapshot_embedding_target(snapshot) == ("local", "hashing-768", "current_default_assumed")


def test_prediction_inputs_require_identity_policy_and_finite_components(monkeypatch):
    snapshot = fixture_snapshot()
    selected = snapshot["candidates"]
    assert audit._captured_llm_inputs(snapshot, selected) == ({}, "unknown_or_not_captured")
    snapshot["runtime"] = {"prediction_policy": "model:taste-v1"}
    snapshot["scoring_inputs"] = [{**selected[0], "prediction_policy": "model:taste-v1", "llm_adjustment": 4.0}]
    inputs, status = audit._captured_llm_inputs(snapshot, selected)
    assert status == "identity_checked_supplied_components_not_archive_verified"
    assert inputs[10]["llm_adjustment"] == 4.0
    seen = []
    monkeypatch.setattr(audit, "rank_candidates", lambda _r, _rv, candidates, _cv, **_kw: seen.extend(candidates) or [])
    audit._rank_recomputed("current", reads=[], read_vectors=[], candidate_rows=selected, candidate_vectors=[], llm_inputs=inputs)
    assert seen[0]["llm_adjustment"] == 4.0 and "llm_adjustment" not in seen[1]
    for patch in ({"author": "Wrong"}, {"prediction_policy": "other"}, {"llm_adjustment": float("nan")},
                  {"llm_predicted_rating": 9}, {"llm_rating_adjustment": 20}):
        snapshot["scoring_inputs"] = [{**selected[0], "prediction_policy": "model:taste-v1", "llm_adjustment": 4.0, **patch}]
        with pytest.raises(ValueError):
            audit._captured_llm_inputs(snapshot, selected)


def test_prediction_components_stay_fixed_across_current_ablation_arms():
    snapshot = fixture_snapshot()
    candidate = {**snapshot["candidates"][0], "catalog_confidence": 1.0, "source_weight": .6}
    reads = snapshot["reads"]
    rv = [np.array([1.0, 0.0], dtype=np.float32)] * 2
    cv = [np.array([.8, .6], dtype=np.float32)]
    context = {"exact_words": True, "semantic_interests": False, "book_reference": None,
               "reader_model": None, "open_catalog": None, "reader_interests": True}
    base = audit._rank_recomputed("current", reads=reads, read_vectors=rv, candidate_rows=[candidate], candidate_vectors=cv, context=context)[0]
    scores = [audit._rank_recomputed(arm, reads=reads, read_vectors=rv, candidate_rows=[candidate], candidate_vectors=cv,
              context=context, llm_inputs={10: {"llm_adjustment": 4.0}})[0]
              for arm in ("current", "source_neutral")]
    assert scores[0]["score"] == pytest.approx(base["score"] + 4.0)
    assert scores[0]["llm_adjustment"] == scores[1]["llm_adjustment"] == 4.0


def test_current_report_does_not_claim_complete_serving_parity(monkeypatch):
    monkeypatch.setattr(audit, "load_book_reference", lambda: None)
    monkeypatch.setattr(audit, "load_reader_model", lambda: None)
    monkeypatch.setattr(audit, "load_open_catalog", lambda: None)
    snapshot = fixture_snapshot()
    snapshot.update(exported_at_utc="2026-10-02T16:43:58Z", serving_reference={}, runtime={})
    report = audit._run_snapshot(snapshot)
    assert report["protocol"] == "current-policy-base-only-v2"
    assert report["recomputed_score_view"]["coverage"]["recommended"]["llm_inputs"] == "unknown_or_not_captured"
    assert not report["persisted_score_serving"]["scopes"]["recommended"]["parity"]["exact"]


def test_judgment_audit_uses_snapshot_model_and_discloses_missing_stages(tmp_path, monkeypatch):
    import sys

    scripts = str(Path(audit.__file__).parent)
    monkeypatch.syspath_prepend(scripts)
    monkeypatch.setitem(sys.modules, "audit_production_pipeline", audit)
    monkeypatch.setattr(audit, "load_book_reference", lambda: None)
    monkeypatch.setattr(audit, "load_reader_model", lambda: None)
    monkeypatch.setattr(audit, "load_open_catalog", lambda: None)
    spec = importlib.util.spec_from_file_location("test_pipeline_judgments_script", Path(scripts) / "evaluate_pipeline_judgments.py")
    judgments = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(judgments)
    snapshot = fixture_snapshot()
    snapshot.update(exported_at_utc="2026-10-02T16:43:58Z", runtime={})
    snapshot_path = tmp_path / "snapshot.json"
    snapshot_path.write_text(json.dumps(snapshot))
    (tmp_path / "pilot-manifest-private.json").write_text(json.dumps({"sample": [{"blind_id": "a", "id": 10}]}))
    (tmp_path / "judgments-original-private.json").write_text(json.dumps({"judgments": [{"blind_id": "a", "judgment": "interested"}]}))
    report = judgments.run(snapshot_path, tmp_path)
    assert report["protocol"] == "current-policy-base-only-v2"
    assert report["scoring_context"]["policy"] == "v10"
    assert report["scoring_context"]["embedding_model"] == "hashing-768"
    assert report["scoring_context"]["llm_inputs"] == "unknown_or_not_captured"
    assert any("fatigue" in text for text in report["limitations"])
    assert (tmp_path / "pipeline-arm-pools-private.json").exists()
    assert (tmp_path / "pipeline-judgment-aggregate.json").exists()


def test_identity_and_quality_gates_survive_score_ablation():
    snapshot = fixture_snapshot()
    snapshot["candidates"][0].update(title="Loved", author="One")
    snapshot["candidate_quality"][1]["quality_status"] = "pending"
    with audit._fixture_connection(snapshot) as con:
        assert audit._score_eligible_candidates(con) == []



def test_source_hash_guard_requires_all_allowlisted_v1_files_and_rejects_paths():
    package = Path(audit.__file__).resolve().parents[1] / "afterword_engine"
    complete = {
        name: hashlib.sha256((package / name).read_bytes()).hexdigest()
        for name in audit.RUNTIME_SOURCE_FILES_V1
    }
    assert audit._source_hash_status(complete) == {
        "exact": True,
        "provided_count": 10,
        "expected_count": 10,
        "key_set_exact": True,
    }

    partial = dict(list(complete.items())[:-1])
    partial_status = audit._source_hash_status(partial)
    assert partial_status["exact"] is False
    assert partial_status["key_set_exact"] is False
    assert partial_status["provided_count"] == 9

    traversal = {**complete, "../../etc/passwd": complete["main.py"]}
    traversal_status = audit._source_hash_status(traversal)
    assert traversal_status["exact"] is False
    assert traversal_status["key_set_exact"] is False
    assert traversal_status["provided_count"] == 11


def test_report_uses_only_explicit_captured_commit_or_unknown():
    snapshot = fixture_snapshot()
    snapshot.update(
        exported_at_utc="2026-10-02T16:43:58.094Z",
        serving_reference={},
        runtime={},
        source_hashes={},
    )
    assert audit._run_snapshot(snapshot)["production_commit"] == "unknown"

    future_commit = "a" * 40
    snapshot["production_commit"] = future_commit
    assert audit._run_snapshot(snapshot)["production_commit"] == future_commit

    del snapshot["production_commit"]
    snapshot["runtime"] = {"git_commit": "b" * 64}
    assert audit._run_snapshot(snapshot)["production_commit"] == "b" * 64

    snapshot["runtime"] = {"git_commit": "not-a-commit"}
    assert audit._run_snapshot(snapshot)["production_commit"] == "unknown"


def test_score_eligible_candidates_matches_live_score_all_asymmetric_and_metadata_gates():
    from afterword_engine.identity import read_metadata_identity_hash

    snapshot = fixture_snapshot()
    verified_read = {
        "id": 4,
        "title": "Northern Lights",
        "author": "Philip Pullman",
        "rating": None,
        "isbn": "9781407130221",
    }
    snapshot["reads"] = [
        {"id": 1, "title": "The Dark Tower: The Gunslinger", "author": "Stephen King", "rating": 5},
        {
            "id": 2,
            "title": "This Is How You Lose the Time War",
            "author": "Amal El-Mohtar",
            "additional_authors": "Max Gladstone",
            "rating": 5,
        },
        verified_read,
    ]
    snapshot["read_metadata"] = [
        {
            "read_id": 4,
            "verified_work_id": "/works/OL111W",
            "identity_provider": "openlibrary",
            "identity_provider_id": "/works/OL111W",
            "identity_hash": read_metadata_identity_hash(verified_read),
        }
    ]
    snapshot["candidates"] = [
        {
            "id": 10,
            "title": "The Dark Tower: The Drawing of the Three",
            "author": "Stephen King",
            "source_id": 1,
            "status": "recommended",
        },
        {
            "id": 11,
            "title": "This Is How You Lose the Time War",
            "author": "Max Gladstone",
            "source_id": 1,
            "status": "new",
        },
        {
            "id": 12,
            "title": "The Golden Compass",
            "author": "Philip Pullman",
            "source_id": 1,
            "status": "new",
        },
        {
            "id": 13,
            "title": "Deferred Candidate",
            "author": "Fresh Author",
            "source_id": 1,
            "status": "maybe_later",
        },
    ]
    snapshot["candidate_quality"] = [
        {"candidate_id": 10, "quality_status": "accepted", "quality_score": 0.9},
        {"candidate_id": 11, "quality_status": "accepted", "quality_score": 0.9},
        {
            "candidate_id": 12,
            "quality_status": "accepted",
            "quality_score": 0.9,
            "provider": "openlibrary",
            "work_id": "/works/OL111W",
        },
        {"candidate_id": 13, "quality_status": "accepted", "quality_score": 0.9},
    ]
    with audit._fixture_connection(snapshot) as con:
        eligible_ids = {row["id"] for row in audit._score_eligible_candidates(con)}
    assert eligible_ids == {10, 13}


def test_purge_recommendation_evidence_handles_partial_in_memory_fixture_ddl():
    from afterword_engine.decision_evidence import purge_recommendation_evidence

    snapshot = fixture_snapshot()
    snapshot["feedback"] = [{"id": 1, "candidate_id": 10, "action": "save"}]
    with audit._fixture_connection(snapshot) as con:
        con.execute(
            "INSERT INTO recommendation_events("
            "id, event_key, candidate_id, event_type, value, occurred_at"
            ") VALUES(1, 'read:00000001:cand:10', 10, 'save', 1.0, '2026-10-02T00:00:00Z')"
        )
        con.execute(
            "INSERT INTO recommendation_events("
            "id, event_key, candidate_id, event_type, value, occurred_at"
            ") VALUES(2, 'vis:11', 11, 'visible', 0.0, '2026-10-02T00:00:00Z')"
        )
        shelf_res = purge_recommendation_evidence(
            con,
            shelf_items=[{"title": "Better match", "author": "Three"}],
        )
        assert shelf_res["runs_removed"] == 0
        assert shelf_res["scoring_batches_removed"] == 0

        read_res = purge_recommendation_evidence(con, read_ids=[1])
        assert read_res == {"runs_removed": 0, "scoring_batches_removed": 0, "vectors_removed": 0}
        assert con.execute("SELECT COUNT(*) FROM recommendation_events").fetchone()[0] == 1

        cand_res = purge_recommendation_evidence(con, candidate_ids=[11])
        assert cand_res == {"runs_removed": 0, "scoring_batches_removed": 0, "vectors_removed": 0}
        assert con.execute("SELECT COUNT(*) FROM recommendation_events").fetchone()[0] == 0

        con.execute(
            "INSERT INTO recommendation_events("
            "id, event_key, candidate_id, event_type, value, occurred_at"
            ") VALUES(3, 'vis:10', 10, 'visible', 0.0, '2026-10-02T00:00:00Z')"
        )
        clear_res = purge_recommendation_evidence(con, clear_all_evidence=True)
        assert clear_res == {"runs_removed": 0, "scoring_batches_removed": 0, "vectors_removed": 0}
        assert con.execute("SELECT COUNT(*) FROM recommendation_events").fetchone()[0] == 0
        assert con.execute("SELECT COUNT(*) FROM feedback").fetchone()[0] == 1
