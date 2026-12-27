"""Versioned, observed-only comparisons must fail closed on ambiguous evidence."""
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import compare_scoring_outcomes as audit
import evaluate_prediction_reliability as reliability


@pytest.mark.parametrize(("kind", "label", "expected"), [
    ("save", 1, True), ("save", 0, False), ("reject", 0, True), ("reject", 1, False),
    ("explicit_feedback", 0, True), ("explicit_feedback", 1, True),
    ("explicit_feedback", .25, False), ("explicit_feedback", .75, False),
    ("explicit_feedback", .5, False), ("explicit_feedback", None, False),
    ("explicit_feedback", True, False), ("detail_open", 0, False),
])
def test_only_binary_explicit_save_and_pass(kind, label, expected):
    assert audit._explicit_intent({"label_kind": kind, "label": label}) is expected


def test_date_only_times_must_prove_order():
    assert not audit._ordered("2026-01-01", "2026-01-01T23:00:00Z")
    assert audit._ordered("2026-01-01", "2026-01-02T00:00:00Z")
    assert not audit._ordered("2026-01-01T12:00:00Z", "2026-01-01")
    assert audit._ordered("2026-01-01T12:00:00Z", "2026-01-01T12:00:00Z", inclusive=True)


def test_different_policy_observations_are_never_pooled(monkeypatch):
    rows = [{"run_id": "run", "candidate_id": i, "impression_id": i, "score": 50, "rank": i,
             "presented_at": "2026-01-01T12:00:00Z", "propensity": 1,
             "observed_outcomes": [{"label_kind": "explicit_feedback", "label": i % 2,
                                    "attributed_at": "2026-01-03T00:00:00Z"}]} for i in (1, 2, 3, 4, 5)]
    monkeypatch.setattr(audit, "_linked_batches", lambda con, obs, excluded: {
        "batch": [(facet, row, str(row["candidate_id"])) for items in obs.values() for facet, row in items]})
    scores = {(1, "1"): {"v4": 10, "v5": 11, "scoring_captured_at": "2026-01-01T10:00:00Z"},
              (2, "2"): {"v5": 20, "v6": 21, "scoring_captured_at": "2026-01-01T10:00:00Z"},
              (3, "3"): {"v4": 30, "v5": 31, "v6": 32, "scoring_captured_at": "2026-01-01T10:00:00Z"},
              (4, "4"): {"v6": 40, "v7": 41, "scoring_captured_at": "2026-01-01T10:00:00Z"},
              (5, "5"): {"v7": 50, "v8": 51, "scoring_captured_at": "2026-01-01T10:00:00Z"}}
    monkeypatch.setattr(audit, "_batch_scores", lambda *_: (scores, "missing"))
    for policy, old in (("v5", "v4"), ("v6", "v5"), ("v7", "v6"), ("v8", "v7")):
        result = audit.compare(None, rows, policy)
        assert result["save_vs_pass"]["labeled_impressions"] == 1
        assert result["save_vs_pass"]["excluded"] == {"other_policy": 4}
        assert result["compared_policy"] == policy
        assert result["comparator_policy"] == old
        assert "snapshot-wide" in result["coverage_scope"].lower()


def test_v6_comparison_requests_v5_replay_and_withholds_rounding_ambiguity(monkeypatch):
    batch = {"capture_status": "complete", "candidate_links": [{"candidate_id": 1, "identity_hash": "key"}],
             "decision": {"policy": {"version": audit.V6_SCORING_POLICY_VERSION}, "candidate_inputs": [
                 {"id": 1, "llm_predicted_rating": 4, "llm_rating_adjustment": 3.05, "llm_adjustment": 3.05}]}}
    monkeypatch.setattr(audit, "load_scoring_batch", lambda *_: batch)
    def replay(record, **kwargs):
        if "decision" in record:
            assert kwargs == {"compare_v5": True}
            return {"verification": {"matches_archived": True}, "v5_base_scores": {1: 40},
                    "candidate_outputs": [{"candidate_id": 1, "base_score": 53.1}]}
        return {"candidate_outputs": [{"candidate_id": 1, "base_score": round(50 + record["candidate_inputs"][0]["llm_adjustment"], 1)}]}
    monkeypatch.setattr(audit, "replay_scoring_batch", replay)
    scores, _ = audit._batch_scores(None, "batch")
    result = scores[(1, "key")]
    assert result["v5"] == 40 and result["v6"] == 53.1
    assert result["rating_available"] and result["rating_only"] is None
    assert audit._prediction_comparison([{"label": 1, "run_id": "r", **result}], ("rating",), "neither", "rating_only")["labeled_impressions"] == 0


def test_reliability_adapter_filters_ambiguous_intent_and_legacy_versions(monkeypatch):
    rows = [{"run_id": "r", "candidate_id": i, "impression_id": i, "presented_at": "2026-01-01T00:00:00Z",
             "observed_outcomes": [{"label_kind": kind, "label": label, "attributed_at": "2026-01-02T00:00:00Z"}]}
            for i, (kind, label) in enumerate((("reject", 1), ("save", 0), ("explicit_feedback", 0), ("save", 1)), 1)]
    monkeypatch.setattr(reliability.evaluation, "load_rows", lambda *_args, **_kw: rows)
    def linked(con, observations, excluded):
        return {"b": [(facet, row, str(row["candidate_id"])) for group in observations.values() for facet, row in group]}
    monkeypatch.setattr(audit, "_linked_batches", linked)
    original_arms = reliability._batch_arms
    monkeypatch.setattr(reliability, "_batch_arms", lambda *_: ({(i, str(i), "save"): {} for i in range(1, 5)}, "missing"))
    snapshot, excluded = reliability._make_snapshot(None, "unused", datetime(2026, 2, 1, tzinfo=UTC))
    assert len(snapshot.observations) == 2
    assert excluded["save"] == {"ambiguous_intent": 2}
    monkeypatch.setattr(reliability, "_batch_arms", original_arms)
    monkeypatch.setattr(reliability, "load_scoring_batch", lambda *_: {"capture_status": "complete", "decision": {"policy": {"version": audit.V5_SCORING_POLICY_VERSION}}})
    assert reliability._batch_arms(None, "old") == ({}, "other_policy")


def test_non_discovery_or_damaged_exposure_is_ineligible(monkeypatch):
    row = {"run_id": "r", "candidate_id": 1, "score": 50, "rank": 1,
           "presented_at": "2026-01-01T12:00:00Z", "propensity": 1}
    run = {"decision": {"base_score_provenance": {"candidates": [{
        "candidate_id": 1, "score_batch_id": "b", "status": "replayable", "score_matches_batch": True,
        "identity_matches_batch": True, "input_freshness": "matches_batch_input"}]}},
        "served_exposures": [{**row, "identity_hash": "key", "snapshot_status": "complete",
                              "candidate_snapshot_json": '{"status":"saved"}'}]}
    monkeypatch.setattr(audit, "load_decision_evidence", lambda *_args, **_kw: run)
    excluded = {"save_vs_pass": Counter()}
    assert not audit._linked_batches(None, {"r": [("save_vs_pass", row)]}, excluded)
    assert excluded["save_vs_pass"] == {"unverified_exposure": 1}
    run["served_exposures"][0]["candidate_snapshot_json"] = "{broken"
    assert not audit._linked_batches(None, {"r": [("save_vs_pass", row)]}, {"save_vs_pass": Counter()})
