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
