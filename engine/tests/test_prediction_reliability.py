"""Reader-specific prediction gates use prior, paired and replayed evidence only."""
from datetime import UTC, datetime

import pytest

from afterword_engine import prediction_reliability as reliability


CUTOFF = datetime(2026, 4, 1, tzinfo=UTC)
POLICY = "model-example|taste-v1"


def _rows(signal="save", prefix="train", scored="2026-01-01T00:00:00Z",
          shown="2026-01-02T00:00:00Z", observed="2026-01-03T00:00:00Z",
          scoring_policy_version=reliability.SCORING_POLICY_VERSION):
    result = []
    for run in range(20):
        for i in range(10):
            label = int(i >= 5)
            # Full has AUC .6; both weaker arms rank perfectly, despite the
            # original prediction retaining positive discrimination.
            result.append({"identity": f"{prefix}-work-{run}-{i}", "run_id": f"{prefix}-run-{run}",
                "prediction_policy": POLICY, "scoring_policy_version": scoring_policy_version, "signal": signal,
                "presented_at": shown, "attributed_at": observed, "scored_at": scored,
                "label_kind": ("save" if label else "reject") if signal == "save" else
                              ("rating_positive" if label else "rating_negative"),
                "label": label, "propensity": 1, "confidence": 1,
                "prediction": (80 if label else 20) if signal == "save" else (4.5 if label else 2),
                "full": 60 if i in (5, 6, 7) else 40 if label else 50,
                "half": 60 if label else 40, "zero": 60 if label else 40})
    return result


def _snapshot(rows, at=CUTOFF):
    return reliability.ObservationSnapshot(at, tuple(rows))


@pytest.fixture(autouse=True)
def fast_bootstrap(monkeypatch):
    monkeypatch.setattr(reliability, "_BOOTSTRAP", 40)


def test_strong_paired_evidence_discounts_independently_and_prefers_half():
    save = _rows()
    rating = _rows("rating")
    for row in rating:
        row["half"] = row["full"]
        row["zero"] = row["full"]
    policy, report = reliability.fit_policy(_snapshot(save + rating), POLICY)
    assert policy.save_factor == .5
    assert policy.rating_factor == 1
    assert report["save"]["half"]["full_auc"] == pytest.approx(.6)
    assert report["save"]["half"]["delta"] == pytest.approx(.4)
    assert report["save"]["half"]["delta_ci95"] == pytest.approx([.4, .4])
    assert report["rating"]["half"]["insufficient_variation"]
    assert "train-work" not in str(report)


def test_sparse_and_variance_gates_preserve_original_factors():
    policy, report = reliability.fit_policy(_snapshot(_rows()[:-1]), POLICY)
    assert policy.save_factor == 1
    assert "paired_works" in report["save"]["below_minimum"]
    rows = _rows()
    for row in rows:
        row["half"] = row["full"] + 1
        row["zero"] = row["full"] + 1
    policy, report = reliability.fit_policy(_snapshot(rows), POLICY)
    assert policy.save_factor == 1
    assert report["save"]["zero"]["insufficient_variation"]


def test_outcome_policy_and_time_checks_fail_closed():
    rows = _rows()
    for i, row in enumerate(rows):
        if i % 4 == 0:
            row["prediction_policy"] = None
        elif i % 4 == 1:
            row["attributed_at"] = "2026-04-01T00:00:00Z"
        elif i % 4 == 2:
            row["label_kind"] = "dnf"
        else:
            row["scored_at"] = "2026-01-04T00:00:00Z"
    policy, report = reliability.fit_policy(_snapshot(rows), POLICY)
    assert policy.save_factor == 1
    assert report["save"]["eligible_works"] == 0
    assert report["save"]["excluded"] == {"other_or_missing_policy": 50, "unverified_timing": 100, "invalid_outcome": 50}
    with pytest.raises(ValueError):
        reliability.fit_policy(_snapshot(rows), "")


def test_identity_dedup_and_self_exclusion_do_not_use_score_or_label():
    rows = _rows()
    duplicate = dict(rows[0], presented_at="2026-02-01T00:00:00Z", attributed_at="2026-02-02T00:00:00Z", label=1, label_kind="explicit_feedback")
    tie = dict(rows[1], label=1, label_kind="explicit_feedback")
    policy, report = reliability.fit_policy(_snapshot(rows + [duplicate, tie]), POLICY, exclude_identity=rows[2]["identity"])
    assert policy.save_factor == 1
    assert report["save"]["eligible_works"] == 198
    assert report["save"]["excluded"]["repeated_work"] == 1
    assert report["save"]["excluded"]["ambiguous_first_exposure"] == 2
    assert report["save"]["excluded"]["excluded_identity"] == 1


def test_rating_missing_and_neutral_are_never_negative_labels():
    rows = _rows("rating")
    rows[0]["label_kind"] = "completed_unrated"
    rows[1]["label"] = .5
    policy, report = reliability.fit_policy(_snapshot(rows), POLICY)
    assert policy.rating_factor == 1
    assert report["rating"]["excluded"]["invalid_outcome"] == 2


def test_forward_holdout_is_frozen_temporal_and_distinct():
    train = _snapshot(_rows())
    later = _rows(prefix="later", scored="2026-04-02T00:00:00Z", shown="2026-04-03T00:00:00Z", observed="2026-04-04T00:00:00Z")
    holdout = _snapshot(later, datetime(2026, 6, 1, tzinfo=UTC))
    report = reliability.evaluate_forward(train, holdout, POLICY)
    assert report["training"]["save"]["selected_factor"] == .5
    assert report["holdout"]["save"]["selected_factor"] == .5
    assert report["holdout"]["save"]["half"]["delta"] == pytest.approx(.4)
    assert report["holdout"]["save"]["brier"] == pytest.approx(.04)
    assert "later-work" not in str(report)
    later[0]["identity"] = "train-work-0-0"
    later[1]["scored_at"] = "2026-03-31T00:00:00Z"
    report = reliability.evaluate_forward(train, _snapshot(later, holdout.as_of), POLICY)
    assert report["holdout"]["save"]["excluded"]["excluded_identity"] == 1
    assert report["holdout"]["save"]["excluded"]["before_holdout"] == 1
    assert "half" not in report["holdout"]["save"]
    with pytest.raises(ValueError):
        reliability.evaluate_forward(train, train, POLICY)


@pytest.mark.parametrize("version", [reliability.V6_SCORING_POLICY_VERSION, reliability.V7_SCORING_POLICY_VERSION,
                                   reliability.V8_SCORING_POLICY_VERSION, reliability.V9_SCORING_POLICY_VERSION])
def test_adapter_replays_exact_identity_and_excludes_ambiguous_rounding(monkeypatch, version):
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import evaluate_prediction_reliability as adapter

    decision = {"policy": {"version": version}, "candidate_inputs": [
        {"id": 1, "prediction_policy": POLICY, "llm_predicted_rating": 4.2,
         "llm_save_chance": 75, "llm_rating_adjustment": 3.0,
         "llm_save_adjustment": 2.0, "llm_adjustment": 5.0},
        {"id": 2, "llm_predicted_rating": 4, "llm_rating_adjustment": 3, "llm_adjustment": 3},
        {"id": 3, "prediction_policy": POLICY, "llm_predicted_rating": 4,
         "llm_save_chance": 70, "llm_rating_adjustment": 3.05,
         "llm_save_adjustment": 2, "llm_adjustment": 5.05},
    ]}
    batch = {"capture_status": "complete", "captured_at": "2026-01-01T00:00:00Z", "decision": decision,
             "candidate_links": [{"candidate_id": i, "identity_hash": f"key-{i}"} for i in (1, 2, 3)]}
    monkeypatch.setattr(adapter, "load_scoring_batch", lambda *_: batch)

    def replay(record):
        if "decision" in record:
            return {"verification": {"matches_archived": True}, "candidate_outputs": [
                {"candidate_id": i["id"], "base_score": round(50 + i["llm_adjustment"], 1)}
                for i in record["decision"]["candidate_inputs"]]}
        return {"candidate_outputs": [{"candidate_id": i["id"], "base_score": round(50 + i["llm_adjustment"], 1)}
                                      for i in record["candidate_inputs"]]}

    monkeypatch.setattr(adapter, "replay_scoring_batch", replay)
    for other in reliability.SCORING_POLICIES - {version}:
        assert adapter._batch_arms(None, "batch", other) == ({}, "other_policy")
    scores, _ = adapter._batch_arms(None, "batch", version)
    if version == reliability.SCORING_POLICY_VERSION:
        assert adapter._batch_arms(None, "batch")[0] == scores
    else:
        assert adapter._batch_arms(None, "batch") == ({}, "other_policy")
    assert scores[(1, "key-1", "save")]["half"] == 54
    assert scores[(1, "key-1", "save")]["zero"] == 53
    assert scores[(1, "key-1", "rating")]["half"] == 53.5
    assert scores[(1, "key-1", "rating")]["scoring_policy_version"] == version
    assert not any(key[0] == 2 for key in scores)  # no archived policy
    assert (3, "key-3", "save") not in scores  # score can vary with rounding
    assert decision["candidate_inputs"][0]["llm_adjustment"] == 5
    monkeypatch.setattr(adapter, "replay_scoring_batch", lambda *_: {"verification": {"matches_archived": False}})
    assert adapter._batch_arms(None, "batch", version) == ({}, "replay_mismatch")


@pytest.mark.parametrize("version", [reliability.V6_SCORING_POLICY_VERSION, reliability.V7_SCORING_POLICY_VERSION,
                                   reliability.V8_SCORING_POLICY_VERSION, reliability.V9_SCORING_POLICY_VERSION])
def test_full_evidence_reproducibly_fits_each_supported_version(version):
    policy, report = reliability.fit_policy(_snapshot(_rows(scoring_policy_version=version)), POLICY,
                                            scoring_policy_version=version)
    assert policy.save_factor == .5
    assert policy.scoring_policy_version == version
    assert report["save"]["half"]["delta"] == pytest.approx(.4)


@pytest.mark.parametrize("version", [reliability.V6_SCORING_POLICY_VERSION, reliability.V7_SCORING_POLICY_VERSION,
                                   reliability.V8_SCORING_POLICY_VERSION, reliability.V9_SCORING_POLICY_VERSION])
def test_versions_are_selected_separately_for_training_and_holdout(version):
    others = sorted(reliability.SCORING_POLICIES - {version})
    rows = _rows(scoring_policy_version=version)[:100] + [
        row for other in others for row in _rows(prefix=other, scoring_policy_version=other)[:50]]
    policy, stats = reliability.fit_policy(_snapshot(rows), POLICY, scoring_policy_version=version)
    assert policy.scoring_policy_version == version
    assert policy.save_factor == 1
    assert stats["save"]["eligible_works"] == 100
    assert stats["save"]["excluded"]["other_or_missing_scoring_policy"] == 150

    later_args = {"scored": "2026-04-02T00:00:00Z", "shown": "2026-04-03T00:00:00Z",
                  "observed": "2026-04-04T00:00:00Z"}
    later = (_rows(prefix="later", scoring_policy_version=version, **later_args)[:100]
             + [row for other in others for row in
                _rows(prefix=f"later-{other}", scoring_policy_version=other, **later_args)[:50]])
    report = reliability.evaluate_forward(_snapshot(rows), _snapshot(later, datetime(2026, 6, 1, tzinfo=UTC)),
                                          POLICY, scoring_policy_version=version)
    assert report["scoring_policy_version"] == version
    assert report["holdout"]["save"]["eligible_works"] == 100
    assert report["holdout"]["save"]["excluded"]["other_or_missing_scoring_policy"] == 150


def test_scoring_policy_defaults_to_current_and_rejects_unknown_versions():
    old = _rows(scoring_policy_version=reliability.V6_SCORING_POLICY_VERSION)
    policy, stats = reliability.fit_policy(_snapshot(old), POLICY)
    assert policy.scoring_policy_version == reliability.SCORING_POLICY_VERSION
    assert stats["save"]["eligible_works"] == 0
    with pytest.raises(ValueError, match="scoring policy"):
        reliability.fit_policy(_snapshot([]), POLICY, scoring_policy_version="unknown")


@pytest.mark.parametrize(("option", "version"), [
    ([], reliability.SCORING_POLICY_VERSION),
    (["--scoring-policy", "v6"], reliability.V6_SCORING_POLICY_VERSION),
    (["--scoring-policy", "v7"], reliability.V7_SCORING_POLICY_VERSION),
    (["--scoring-policy", "v8"], reliability.V8_SCORING_POLICY_VERSION),
    (["--scoring-policy", "v9"], reliability.V9_SCORING_POLICY_VERSION),
])
def test_adapter_cli_selects_exact_policy(monkeypatch, capsys, option, version):
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import evaluate_prediction_reliability as adapter

    monkeypatch.setattr(sys, "argv", ["adapter", "snapshot.sqlite", "--train-cutoff", "2026-01-01T00:00:00Z",
                                     "--holdout-cutoff", "2026-02-01T00:00:00Z", "--prediction-policy", POLICY,
                                     *option])
    monkeypatch.setattr(adapter, "report", lambda _path, _train, _end, _policy, selected: {"version": selected})
    adapter.main()
    import json
    assert json.loads(capsys.readouterr().out) == {"version": version}


def test_adapter_refuses_pre_policy_archives_and_source_snapshot_is_untouched(tmp_path):
    import asyncio
    import sqlite3
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import evaluate_prediction_reliability as adapter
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
        assert adapter._batch_arms(con, batch)[0] == {}
    source = tmp_path / "empty.sqlite"
    with sqlite3.connect(source) as con:
        con.execute("CREATE TABLE example (value INTEGER)")
    before = source.read_bytes()
    result = adapter.report(source, CUTOFF, datetime(2026, 6, 1, tzinfo=UTC), POLICY)
    assert result["training"]["save"]["selected_factor"] == 1
    assert result["scoring_policy_version"] == reliability.SCORING_POLICY_VERSION
    legacy = adapter.report(source, CUTOFF, datetime(2026, 6, 1, tzinfo=UTC), POLICY,
                            reliability.V6_SCORING_POLICY_VERSION)
    assert legacy["scoring_policy_version"] == reliability.V6_SCORING_POLICY_VERSION
    assert source.read_bytes() == before
    assert not Path(str(source) + "-wal").exists()


def test_adapter_verifies_all_version_replays_without_model_calls(tmp_path, monkeypatch):
    import asyncio
    import copy
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import evaluate_prediction_reliability as adapter
    from afterword_engine import llm_scoring
    from afterword_engine.config import settings
    from afterword_engine.database import connect, initialize
    from afterword_engine.scoring import score_all
    from test_scoring_evidence import _CachedEmbedder, _create_production_shape

    def attach(candidates):
        for item in candidates:
            item.update(prediction_policy=POLICY, llm_predicted_rating=4.2, llm_save_chance=75,
                        llm_rating_adjustment=3.0, llm_save_adjustment=2.0, llm_adjustment=5.0)

    monkeypatch.setattr(llm_scoring, "attach_llm_scores", attach)
    settings.db = str(tmp_path / "current.sqlite")
    initialize()
    _, _, _, candidate = _create_production_shape(settings.db)
    assert asyncio.run(score_all(embedder=_CachedEmbedder())) == 1
    with connect() as con:
        batch = con.execute("SELECT score_batch_id FROM candidates WHERE id=?", (candidate,)).fetchone()[0]
        scores, reason = adapter._batch_arms(con, batch)
        assert reason == "missing_or_ambiguous_prediction"
        assert any(key[0] == candidate for key in scores)
        assert all(row["scoring_policy_version"] == reliability.SCORING_POLICY_VERSION for row in scores.values())
        assert adapter._batch_arms(con, batch, reliability.V6_SCORING_POLICY_VERSION) == ({}, "other_policy")
        assert adapter._batch_arms(con, batch, reliability.V8_SCORING_POLICY_VERSION) == ({}, "other_policy")
        original = adapter.load_scoring_batch(con, batch)
        damaged = copy.deepcopy(original)
        damaged["decision"]["candidate_outputs"][0]["base_score"] += 1
        monkeypatch.setattr(adapter, "load_scoring_batch", lambda *_: damaged)
        assert adapter._batch_arms(con, batch) == ({}, "replay_mismatch")
        # Verify older synthetic archives from the same frozen inputs.
        for version in reliability.SCORING_POLICIES - {reliability.SCORING_POLICY_VERSION}:
            legacy = copy.deepcopy(original)
            legacy["decision"]["policy"]["version"] = version
            legacy["decision"]["candidate_outputs"] = adapter.replay_scoring_batch(legacy)["candidate_outputs"]
            monkeypatch.setattr(adapter, "load_scoring_batch", lambda *_, archive=legacy: archive)
            scores, _ = adapter._batch_arms(con, batch, version)
            assert any(key[0] == candidate for key in scores)
            assert all(row["scoring_policy_version"] == version for row in scores.values())
            assert adapter._batch_arms(con, batch) == ({}, "other_policy")
            legacy["decision"]["candidate_outputs"][0]["base_score"] += 1
            assert adapter._batch_arms(con, batch, version) == ({}, "replay_mismatch")


def test_simultaneous_discounts_are_withheld_without_joint_evidence():
    policy, report = reliability.fit_policy(_snapshot(_rows() + _rows("rating")), POLICY)
    assert policy.save_factor == policy.rating_factor == 1
    assert report["save"]["simultaneous_discount_withheld"]
    assert report["rating"]["simultaneous_discount_withheld"]


def test_pure_boundary_rejects_inconsistent_actions_invalid_numbers_and_other_versions():
    rows = _rows()
    rows[0]["label_kind"], rows[0]["label"] = "reject", 1
    rows[1]["label_kind"], rows[1]["label"] = "save", 0
    rows[2]["label_kind"], rows[2]["label"] = "explicit_feedback", .75
    rows[3]["scoring_policy_version"] = "rank-candidates-rating-preferences-v5"
    del rows[4]["scoring_policy_version"]
    rows[5]["confidence"] = float("inf")
    rows[6]["propensity"] = float("nan")
    rows[7]["full"] = float("inf")
    policy, result = reliability.fit_policy(_snapshot(rows), POLICY)
    assert policy.save_factor == 1
    assert result["save"]["excluded"]["invalid_outcome"] == 3
    assert result["save"]["excluded"]["other_or_missing_scoring_policy"] == 2
    assert result["save"]["excluded"]["invalid_scores_or_weights"] == 3
