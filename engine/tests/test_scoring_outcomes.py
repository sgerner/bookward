"""Keep the paired comparison retrospective, private and conservative."""

import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import compare_scoring_outcomes as audit


def _row(i):
    return {
        "run_id": f"private-run-{i}", "candidate_id": i, "impression_id": i,
        "score": 88, "rank": 1, "presented_at": "2026-01-01", "propensity": 1,
        "observed_outcomes": [
            {"label_kind": "explicit_feedback", "label": i % 2, "attributed_at": "2026-01-02"},
            {"label_kind": "rating_positive" if i % 2 == 0 else "rating_neutral",
             "label": 1 if i % 2 == 0 else 0.5, "attributed_at": "2026-01-12"},
        ],
    }


def _run(i):
    row = _row(i)
    return {
        "capture_status": "complete",
        "decision": {"base_score_provenance": {"candidates": [{
            "candidate_id": i, "score_batch_id": "private-batch", "status": "replayable",
            "score_matches_batch": True, "identity_matches_batch": True,
            "input_freshness": "matches_batch_input",
        }]}},
        "served_exposures": [{
            **row, "identity_hash": f"private-key-{i}", "snapshot_status": "complete",
        }],
    }


def test_outcomes_are_paired_per_work_with_distinct_ratings_and_intent(monkeypatch):
    calls = []
    rows = [_row(i) for i in range(1, 201)]

    def load(con, run, include_vectors):
        assert include_vectors is False
        return _run(int(run.split("-")[-1]))

    def score(con, batch):
        calls.append(batch)
        return {(i, f"private-key-{i}"): (50, i % 2) for i in range(1, 201)}, "missing"

    monkeypatch.setattr(audit, "load_decision_evidence", load)
    monkeypatch.setattr(audit, "_batch_scores", score)
    monkeypatch.setattr(audit.evaluation, "DEFAULT_BOOTSTRAP_ITERATIONS", 50)
    small = audit.compare(None, rows[:-1])
    assert "ips_auc" not in small["rating_4plus"]
    assert "run_bootstrap" not in small["rating_4plus"]
    assert small["save_vs_pass"]["below_minimum"] == ["labeled_impressions"]
    calls.clear()
    result = audit.compare(None, rows + rows[:10])
    assert calls == ["private-batch"]
    assert result["rating_4plus"]["ips_auc"] == {"v4": 0.5, "v5": 0, "delta": -0.5}
    assert result["save_vs_pass"]["ips_auc"] == {"v4": 0.5, "v5": 1, "delta": 0.5}
    assert result["rating_4plus"]["run_bootstrap"]["delta_ci95"] == [-0.5, -0.5]
    assert result["save_vs_pass"]["run_bootstrap"]["delta_ci95"] == [0.5, 0.5]
    assert result["save_vs_pass"]["excluded"] == {"repeat": 10}
    assert result["rating_4plus"]["negative_impressions"] == 100
    assert "private-" not in json.dumps(result)


def test_intervals_use_paired_whole_runs_and_withhold_unstable_comparisons(monkeypatch):
    monkeypatch.setattr(audit.evaluation, "DEFAULT_BOOTSTRAP_ITERATIONS", 200)
    rows = [
        {
            "run_id": i // 10, "label": i % 2, "confidence": 1, "propensity": 0.5,
            "v4": (i % 7) / 7, "v5": (i % 7) / 7,
        }
        for i in range(200)
    ]
    result = audit._summary(rows, {})
    assert result["run_bootstrap"] == {"draws": 200, "valid": 200, "delta_ci95": [0, 0]}
    # Twenty positives meet the count floor, but all are in just two runs.
    for i, row in enumerate(rows):
        row["label"] = int(i < 20)
    concentrated = audit._summary(rows, {})
    assert concentrated["below_minimum"] == []
    assert 0 < concentrated["run_bootstrap"]["valid"] < 190
    assert concentrated["run_bootstrap"]["delta_ci95"] is None
    assert concentrated == audit._summary(rows, {})


def test_four_star_threshold_matches_live_and_reconstructed_fractional_ratings(monkeypatch):
    from afterword_engine.learning import _read_label

    ratings = [1, 2.5, 3, 3.5, 3.75, 4, 4.5, 5, None]
    rows = [_row(i) for i in range(1, len(ratings) + 1)]
    monkeypatch.setattr(audit, "load_decision_evidence", lambda con, run, **kw: _run(int(run.split("-")[-1])))
    scores = {(i, f"private-key-{i}"): (30, 40) for i in range(1, len(rows) + 1)}
    monkeypatch.setattr(audit, "_batch_scores", lambda *_: (scores, "missing"))
    for make_label in (lambda value: _read_label({"rating": value}), audit.evaluation._read_label_from_value):
        for row, rating in zip(rows, ratings, strict=True):
            label, kind, confidence = make_label(rating)
            row["observed_outcomes"] = [{
                "label": label, "label_kind": kind, "confidence": confidence, "attributed_at": "2026-01-09",
            }]
        report = audit.compare(None, rows)["rating_4plus"]
        assert report["positive_impressions"] == 3
        assert report["negative_impressions"] == 5


@pytest.mark.parametrize("problem", [
    "wrong_score", "wrong_identity", "missing_link", "stale", "different_model",
    "changed_rank", "damaged_run", "damaged_batch", "unknown_work",
])
def test_unverified_links_never_contribute_labels(monkeypatch, problem):
    run = _run(1)
    link = run["decision"]["base_score_provenance"]["candidates"][0]
    if problem == "wrong_score":
        link["score_matches_batch"] = False
    if problem == "wrong_identity":
        link["identity_matches_batch"] = False
    if problem == "missing_link":
        link["score_batch_id"] = ""
    if problem == "stale":
        link["input_freshness"] = "stale_batch_input"
    if problem == "different_model":
        link["embedding_freshness"] = "embedding_model_mismatch"
    if problem == "changed_rank":
        run["served_exposures"][0]["rank"] += 1

    def load(*args, **kwargs):
        if problem == "damaged_run":
            raise ValueError("irreproducible")
        return run

    def score(con, batch):
        if problem == "damaged_batch":
            raise ValueError("bad digest")
        assert problem == "unknown_work"
        return {(1, "other-key"): (1, 1)}, "identity_mismatch"

    monkeypatch.setattr(audit, "load_decision_evidence", load)
    monkeypatch.setattr(audit, "_batch_scores", score)
    result = audit.compare(None, [_row(1)])
    for facet in audit.FACETS:
        assert result[facet]["labeled_impressions"] == 0
        assert sum(result[facet]["excluded"].values()) == 1


def test_only_verified_later_outcomes_can_trigger_a_replay(monkeypatch):
    monkeypatch.setattr(audit, "load_decision_evidence", lambda *_: pytest.fail("loaded a run"))
    rows = [_row(i) for i in range(4)]
    rows[0]["presented_at"] = "2026-02-01"
    rows[1]["presented_at"] = None
    rows[2]["observed_outcomes"] = []
    rows[3]["observed_outcomes"] = [{"label_kind": "detail_open", "label": 1, "attributed_at": "2026-02-01"}]
    report = audit.compare(None, rows)
    for facet in audit.FACETS:
        assert report[facet]["excluded"] == {"unverified_timing": 2}
        assert report[facet]["labeled_impressions"] == 0


def test_prediction_ablations_replay_verified_components_without_mutating_archive(monkeypatch):
    decision = {"policy": {"version": audit.V5_SCORING_POLICY_VERSION}, "candidate_inputs": [
        {"id": 1, "llm_predicted_rating": 4.2, "llm_save_chance": 75,
         "llm_rating_adjustment": 30, "llm_save_adjustment": 25, "llm_adjustment": 45},
        {"id": 2, "llm_predicted_rating": 4, "llm_adjustment": 12},
    ]}
    batch = {"capture_status": "complete", "decision": decision, "candidate_links": [
        {"candidate_id": 1, "identity_hash": "one"}, {"candidate_id": 2, "identity_hash": "two"},
    ]}
    monkeypatch.setattr(audit, "load_scoring_batch", lambda *_: batch)
    seen = []

    def replay(record, **kwargs):
        if "decision" in record:
            return {"verification": {"matches_archived": True}, "v4_base_scores": {1: 40, 2: 40},
                    "candidate_outputs": [{"candidate_id": 1, "base_score": 95}, {"candidate_id": 2, "base_score": 62}]}
        seen.append([item["llm_adjustment"] for item in record["candidate_inputs"]])
        return {"candidate_outputs": [{"candidate_id": item["id"], "base_score": round(min(100, 50 + item["llm_adjustment"]), 1)} for item in record["candidate_inputs"]]}

    monkeypatch.setattr(audit, "replay_scoring_batch", replay)
    scores, _ = audit._batch_scores(None, "batch")
    assert seen == [[0, 0], [0, 0], [29.99, 0], [30.01, 0], [24.99, 0], [25.01, 0]]
    assert scores[(1, "one")]["rating_available"] and scores[(1, "one")]["save_available"]
    assert not scores[(2, "two")]["rating_available"]
    assert scores[(1, "one")]["rating_only"] == 80
    assert decision["candidate_inputs"][0]["llm_adjustment"] == 45


def test_completion_is_not_a_pass_and_missing_outcomes_are_not_negative(monkeypatch):
    rows = [_row(i) for i in range(1, 5)]
    rows[0]["observed_outcomes"] = [{"label_kind": "completed_unrated", "label": .75, "attributed_at": "2026-01-02"}]
    rows[1]["observed_outcomes"] = [{"label_kind": "dnf", "label": 0, "attributed_at": "2026-01-02"}]
    rows[2]["observed_outcomes"] = [{"label_kind": "reject", "label": 0, "attributed_at": "2026-01-02"}]
    rows[3]["observed_outcomes"] = []
    monkeypatch.setattr(audit, "load_decision_evidence", lambda con, run, **kw: _run(int(run.split("-")[-1])))
    monkeypatch.setattr(audit, "_batch_scores", lambda *_: ({(i, f"private-key-{i}"): (30, 40) for i in range(1, 5)}, "missing"))
    observations, _ = audit.extract_observations(None, rows)
    assert [r["label"] for r in observations["completion_vs_dnf"]] == [1, 0]
    assert len(observations["save_vs_pass"]) == 1
    assert not observations["rating_4plus"]


def test_prediction_comparisons_use_paired_coverage_and_guard_small_samples(monkeypatch):
    monkeypatch.setattr(audit.evaluation, "DEFAULT_BOOTSTRAP_ITERATIONS", 20)
    rows = [{"run_id": i, "label": i % 2, "confidence": 1, "propensity": 1,
             "rating_available": True, "save_available": i < 100,
             "neither": 50, "rating_only": i % 2, "save_only": 50, "v5": i % 2,
             "predicted_rating": 4, "save_chance": 50} for i in range(200)]
    summary = audit._facet_summary(rows, {}, "rating_4plus")
    assert summary["prediction_ablation"]["rating"]["ips_auc"]["delta"] == .5
    assert summary["prediction_ablation"]["joint"]["labeled_impressions"] == 100
    assert "ips_auc" not in summary["prediction_ablation"]["joint"]
    assert summary["prediction_diagnostics"]["mean_prediction"] == 4
    assert "brier" not in summary["prediction_diagnostics"]


@pytest.mark.parametrize(("old", "new"), [("v6", "v7"), ("v7", "v8")])
def test_summary_uses_selected_policy_and_predecessor_for_prediction_ablations(monkeypatch, old, new):
    monkeypatch.setattr(audit.evaluation, "DEFAULT_BOOTSTRAP_ITERATIONS", 20)
    rows = [{"run_id": i // 10, "label": i % 2, "confidence": 1, "propensity": 1,
             old: i % 2, new: 1 - i % 2, "neither": .5,
             "rating_only": i % 2, "save_only": .5,
             "rating_available": True, "save_available": True,
             "predicted_rating": 4, "save_chance": 50} for i in range(200)]
    summary = audit._facet_summary(rows, {}, "rating_4plus", new)
    assert summary["ips_auc"] == {old: 1, new: 0, "delta": -1}
    assert summary["prediction_ablation"]["joint"]["ips_auc"]["delta"] == -.5
    assert summary["prediction_ablation"]["save_given_rating"]["ips_auc"]["delta"] == -1


def test_scoring_capture_must_precede_the_exposure(monkeypatch):
    row = _row(1)
    monkeypatch.setattr(audit, "load_decision_evidence", lambda *_args, **_kw: _run(1))
    pair = {"v4": 40, "v5": 50, "scoring_captured_at": "2026-01-02"}
    monkeypatch.setattr(audit, "_batch_scores", lambda *_: ({(1, "private-key-1"): pair}, "missing"))
    result = audit.compare(None, [row])
    assert result["rating_4plus"]["excluded"] == {"unverified_scoring_time": 1}
    pair["scoring_captured_at"] = "2025-12-31"
    result = audit.compare(None, [row])
    assert result["rating_4plus"]["labeled_impressions"] == 1


def test_save_probability_calibration_is_weighted(monkeypatch):
    rows = [{"run_id": i, "label": i % 2, "confidence": 1, "propensity": 1,
             "save_available": True, "save_chance": 80 if i % 2 else 20} for i in range(200)]
    result = audit._prediction_diagnostics(rows, "save_vs_pass")
    assert result["effective_sample_size"] == 200
    assert result["mean_prediction"] == 50
    assert result["observed_positive_rate"] == .5
    assert result["brier"] == pytest.approx(.04)


def test_report_reads_a_private_copy_and_cleans_it(tmp_path, monkeypatch):
    import sqlite3

    source = tmp_path / "backup.sqlite"
    with sqlite3.connect(source) as con:
        con.execute("CREATE TABLE example (value INTEGER)")
    original = source.read_bytes()
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr(audit.tempfile, "tempdir", str(scratch))
    result = audit.report(source)
    assert result["discovery_impressions"] == 0
    assert source.read_bytes() == original
    assert list(scratch.iterdir()) == []
    assert sorted(p.name for p in tmp_path.iterdir()) == ["backup.sqlite", "scratch"]


def test_actual_scoring_archive_can_be_replayed_for_ablations(tmp_path):
    import asyncio
    from afterword_engine.config import settings
    from afterword_engine.database import connect, initialize
    from afterword_engine.scoring import score_all
    from test_scoring_evidence import _CachedEmbedder, _create_production_shape

    settings.db = str(tmp_path / "archive.sqlite")
    initialize()
    _, _, _, candidate = _create_production_shape(settings.db)
    assert asyncio.run(score_all(embedder=_CachedEmbedder())) == 1
    with connect() as con:
        batch = con.execute("SELECT score_batch_id FROM candidates WHERE id=?", (candidate,)).fetchone()[0]
        archive = audit.load_scoring_batch(con, batch)
        assert archive["decision"]["policy"]["version"] == audit.V10_SCORING_POLICY_VERSION
        scores, _ = audit._batch_scores(con, batch)
    result = next(iter(scores.values()))
    assert result["neither"] == result["v10"]
    assert {k for k in result if k.startswith("v") and k[1:].isdigit()} == {"v9", "v10"}
    assert not result["rating_available"] and not result["save_available"]


def test_served_v10_and_legacy_archives_have_the_right_counterfactuals(tmp_path, monkeypatch):
    import asyncio
    import copy

    import numpy as np

    from afterword_engine import ingestion, llm_scoring
    from afterword_engine.config import settings
    from afterword_engine.database import connect, initialize, transaction
    from afterword_engine.embeddings import LocalHashingEmbedder
    from afterword_engine.ranking import LOCAL_CONFIDENCE_MIN_RATINGS, rank_candidates
    from afterword_engine.scoring import score_all

    monkeypatch.setattr(settings, "db", str(tmp_path / "scoring.sqlite"))
    monkeypatch.setattr(settings, "community_ratings_enabled", False)

    def subjects(_con, reads):
        for read in reads:
            read["catalog_subjects"] = ["Mystery"]

    def attach(candidates):
        for candidate in candidates:
            candidate.update(llm_predicted_rating=4.2, llm_save_chance=75,
                             llm_rating_adjustment=3.0, llm_save_adjustment=2.0,
                             llm_adjustment=5.0)

    monkeypatch.setattr(ingestion, "attach_verified_read_subjects", subjects)
    monkeypatch.setattr(llm_scoring, "attach_llm_scores", attach)
    initialize(seed_demo=False)
    with transaction() as con:
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM reads")
        con.executemany(
            "INSERT INTO reads(title,author,rating,source) VALUES(?,?,4,'test')",
            [("Silent Harbor" if i == 0 else f"Riverside Orchard {i}", f"Author {i}") for i in range(40)],
        )
        source = con.execute("SELECT id FROM sources WHERE url='builtin://upcoming'").fetchone()[0]
        candidate = con.execute(
            "INSERT INTO candidates(title,author,genres,description,status,normalized_key,source_id) "
            "VALUES('Silent Marsh','New Writer',?,'A boat goes missing.','new','marsh',?)",
            (json.dumps(["Mystery"]), source),
        ).lastrowid
        con.execute("UPDATE candidate_quality SET quality_status='accepted',quality_score=1")
    assert asyncio.run(score_all(embedder=LocalHashingEmbedder())) == 1
    with connect() as con:
        batch_id = con.execute("SELECT score_batch_id FROM candidates WHERE id=?", (candidate,)).fetchone()[0]
        archive = audit.load_scoring_batch(con, batch_id)
        scores, _ = audit._batch_scores(con, batch_id)

    decision = archive["decision"]
    assert decision["policy"]["version"] == audit.V10_SCORING_POLICY_VERSION
    current = next(iter(scores.values()))
    assert current["v10"] == decision["candidate_outputs"][0]["base_score"]
    assert current["rating_available"] and current["save_available"]
    assert current["neither"] < current["rating_only"] < current["v10"]
    assert current["neither"] < current["save_only"] < current["v10"]
    vectors = {(v["entity_type"], v["entity_id"]): np.frombuffer(v["vector_bytes"], dtype="<f4")
               for v in decision["vectors"]}
    previous = rank_candidates(
        decision["rated_read_inputs"], [vectors["read", item["id"]] for item in decision["rated_read_inputs"]],
        decision["candidate_inputs"], [vectors["candidate", candidate]], exact_words=True, reader_interests=True,
    )[0]
    v7_actual = rank_candidates(
        decision["rated_read_inputs"], [vectors["read", item["id"]] for item in decision["rated_read_inputs"]],
        decision["candidate_inputs"], [vectors["candidate", candidate]], exact_words=True, reader_interests=True,
        calibrated_topics=True,
    )[0]
    v8_actual = rank_candidates(
        decision["rated_read_inputs"],
        [vectors["read", item["id"]] for item in decision["rated_read_inputs"]],
        decision["candidate_inputs"], [vectors["candidate", candidate]],
        exact_words=True, reader_interests=True, calibrated_topics=True,
        min_personal_ratings=LOCAL_CONFIDENCE_MIN_RATINGS,
    )[0]
    assert current["v9"] == v8_actual["score"]
    assert current["v9"] != previous["score"]
    assert current["v9"] == current["v10"]
    damaged = copy.deepcopy(archive)
    damaged["decision"]["candidate_outputs"][0]["base_score"] += 1
    monkeypatch.setattr(audit, "load_scoring_batch", lambda *_: damaged)
    assert audit._batch_scores(None, "damaged") == ({}, "replay_mismatch")

    # Synthetic older archives use independently ranked outputs from the same
    # frozen inputs; replay must verify before comparing their predecessors.
    v5_actual = rank_candidates(
        decision["rated_read_inputs"], [vectors["read", item["id"]] for item in decision["rated_read_inputs"]],
        decision["candidate_inputs"], [vectors["candidate", candidate]], exact_words=True,
    )[0]
    v4_actual = rank_candidates(
        decision["rated_read_inputs"], [vectors["read", item["id"]] for item in decision["rated_read_inputs"]],
        decision["candidate_inputs"], [vectors["candidate", candidate]], exact_words=True, rating_preferences=False,
    )[0]
    for version, name, predecessor, flag in (
        (audit.V9_SCORING_POLICY_VERSION, "v9", "v8", "compare_v8"),
        (audit.V8_SCORING_POLICY_VERSION, "v8", "v7", "compare_v7"),
        (audit.V7_SCORING_POLICY_VERSION, "v7", "v6", "compare_v6"),
        (audit.V6_SCORING_POLICY_VERSION, "v6", "v5", "compare_v5"),
        (audit.V5_SCORING_POLICY_VERSION, "v5", "v4", "compare_v4"),
    ):
        legacy = copy.deepcopy(archive)
        legacy["decision"]["policy"]["version"] = version
        independent = {"v9": v8_actual, "v8": v8_actual, "v7": v7_actual, "v6": previous, "v5": v5_actual}[name]
        output = legacy["decision"]["candidate_outputs"][0]
        output.update(base_score=independent["score"], score=independent["score"],
                      explanation=independent["explanation"], metadata_confidence=independent["metadata_confidence"])
        verified = audit.replay_scoring_batch(legacy, **{flag: True})
        assert verified["verification"]["matches_archived"]
        monkeypatch.setattr(audit, "load_scoring_batch", lambda *_: legacy)
        legacy_scores, _ = audit._batch_scores(None, "synthetic")
        row = next(iter(legacy_scores.values()))
        assert row[name] == verified["candidate_outputs"][0]["base_score"]
        assert row[predecessor] == verified[f"{predecessor}_base_scores"][candidate]
        assert row[predecessor] == {
            "v9": v8_actual, "v8": v7_actual, "v7": previous, "v6": v5_actual, "v5": v4_actual,
        }[name]["score"]
        assert {key for key in row if key.startswith("v") and key[1:].isdigit()} == {name, predecessor}
        assert row["rating_available"] and row["save_available"]
        legacy["decision"]["candidate_outputs"][0]["base_score"] += 1
        assert audit._batch_scores(None, "synthetic") == ({}, "replay_mismatch")


def test_unlabeled_coverage_and_nonempty_wal_are_not_silently_ignored(tmp_path, monkeypatch):
    rows = [_row(1), _row(2)]
    rows[1]["observed_outcomes"] = []
    monkeypatch.setattr(audit, "load_decision_evidence", lambda con, run, **kw: _run(int(run.split("-")[-1])))
    monkeypatch.setattr(audit, "_batch_scores", lambda *_: ({(1, "private-key-1"): (30, 40)}, "missing"))
    result = audit.compare(None, rows)
    assert result["outcome_coverage"]["rating_4plus"] == {"with_outcome": 1, "without_outcome": 1}
    snapshot = tmp_path / "snapshot.sqlite"
    snapshot.write_bytes(b"snapshot")
    wal = tmp_path / "snapshot.sqlite-wal"
    wal.write_bytes(b"uncheckpointed")
    with pytest.raises(ValueError, match="standalone"):
        audit.report(snapshot)
    assert snapshot.read_bytes() == b"snapshot"
    assert wal.read_bytes() == b"uncheckpointed"
