import json
import math
import time

import pytest

from afterword_engine import evaluation
import random
import subprocess
import sys
from pathlib import Path

from afterword_engine.evaluation import (
    build_report,
    cluster_bootstrap,
    ips_auc,
    ips_grade_concordance,
    ips_ndcg_at_k,
    ips_precision_at_k,
    load_rows,
    promotion_gate,
    signal_diagnostics,
    temporal_split,
)
from afterword_engine.exploration import epsilon_tail_explore
from afterword_engine.config import Settings, settings
from afterword_engine.database import initialize
from afterword_engine.main import recommendation_list, tracked_recommendations


def _rows():
    values = []
    for run_number, day in enumerate((1, 2, 3, 4, 5), 1):
        for rank, (candidate_id, label, score, signal) in enumerate(
            ((run_number * 10, 1, 1.0, "rating_positive"), (run_number * 10 + 1, 0, 0.0, "rating_negative")),
            1,
        ):
            values.append({
                "run_id": f"run-{run_number}",
                "run_created_at": f"2026-01-0{day}T00:00:00+00:00",
                "presented_at": f"2026-01-0{day}T00:00:00+00:00",
                "candidate_id": candidate_id,
                "rank": rank,
                "score": score,
                "propensity": 0.5,
                "label": label,
                "confidence": 1.0,
                "label_kind": signal,
            })
    return values


def _pairwise_ips_auc_reference(
    rows,
    *,
    score_key: str = "score",
    positive_threshold: float = 0.5,
) -> float | None:
    usable = evaluation._weighted_rows(rows, score_key=score_key)
    positives = [(score, weight) for _, score, label, weight in usable if label > positive_threshold]
    negatives = [(score, weight) for _, score, label, weight in usable if label < positive_threshold]
    denominator = sum(left_weight * right_weight for _, left_weight in positives for _, right_weight in negatives)
    if not positives or not negatives or denominator <= 0:
        return None
    numerator = 0.0
    for positive, positive_weight in positives:
        for negative, negative_weight in negatives:
            pair_weight = positive_weight * negative_weight
            if positive > negative:
                numerator += pair_weight
            elif positive == negative:
                numerator += pair_weight * 0.5
    return numerator / denominator


def test_ips_metrics_weight_propensity_and_ignore_censored_rows():
    rows = _rows()[:2] + [{"run_id": "censored", "rank": 1, "score": 100, "propensity": 0.01, "label": None}]
    assert ips_auc(rows) == 1
    assert ips_precision_at_k(rows, 20) == 0.5
    assert ips_ndcg_at_k(rows, 20) == 1


def test_ips_auc_matches_pairwise_reference_across_ties_zero_weights_and_neutral_labels():
    # Empty, single-class, neutral-only, and zero-denominator cases return None
    assert ips_auc([]) is None
    assert ips_auc([{"score": 1.0, "label": 1.0}]) is None
    assert ips_auc([{"score": 0.0, "label": 0.0}]) is None
    assert ips_auc([{"score": 1.0, "label": 0.5}, {"score": 0.0, "label": 0.5}]) is None
    assert ips_auc([
        {"score": 1.0, "label": 1.0, "confidence": 0.0},
        {"score": 0.0, "label": 0.0, "confidence": 1.0},
    ]) is None

    # Signed-zero ties (-0.0 and +0.0) and input-order invariance
    signed_zero_rows = [
        {"score": -0.0, "label": 1.0, "propensity": 0.4, "confidence": 0.8},
        {"score": 0.0, "label": 0.0, "propensity": 0.5, "confidence": 1.0},
        {"score": -1.0, "label": 0.0, "propensity": 0.25, "confidence": 0.5},
        {"score": 0.0, "label": 0.5, "propensity": 0.5, "confidence": 1.0},
    ]
    ref_zero = _pairwise_ips_auc_reference(signed_zero_rows)
    assert ref_zero is not None
    assert abs(ips_auc(signed_zero_rows) - ref_zero) <= 1e-12
    assert abs(ips_auc(list(reversed(signed_zero_rows))) - ref_zero) <= 1e-12

    # Mixed ties, zero-confidence rows alongside positive weights, neutral labels, and censored rows
    rng = random.Random(20261121)
    mixed_rows = []
    for index in range(300):
        mixed_rows.append({
            "run_id": f"run-{index // 15}",
            "rank": (index % 15) + 1,
            "score": rng.choice([-0.0, 0.0, 0.25, 0.5, 0.75, 1.0]),
            "alt_score": round(rng.uniform(-2.0, 2.0), 1),
            "propensity": rng.choice([0.1, 0.25, 0.5, 1.0]),
            "confidence": rng.choice([0.0, 0.25, 0.5, 1.0]),
            "label": rng.choice([None, 0.0, 0.2, 0.5, 0.7, 1.0]),
        })
    ref_default = _pairwise_ips_auc_reference(mixed_rows)
    actual_default = ips_auc((row for row in mixed_rows))
    assert ref_default is not None and actual_default is not None
    assert abs(actual_default - ref_default) <= 1e-12

    ref_custom = _pairwise_ips_auc_reference(mixed_rows, score_key="alt_score", positive_threshold=0.7)
    actual_custom = ips_auc(mixed_rows, score_key="alt_score", positive_threshold=0.7)
    assert ref_custom is not None and actual_custom is not None
    assert abs(actual_custom - ref_custom) <= 1e-12

    # Verify cluster_bootstrap matches reference pairwise bootstrap within 1e-12
    boot_actual = cluster_bootstrap(mixed_rows, iterations=40, seed=99)
    orig_ips_auc = evaluation.ips_auc
    try:
        evaluation.ips_auc = _pairwise_ips_auc_reference
        boot_ref = cluster_bootstrap(mixed_rows, iterations=40, seed=99)
    finally:
        evaluation.ips_auc = orig_ips_auc
    assert boot_actual["iterations"] == boot_ref["iterations"]
    assert boot_actual["clusters"] == boot_ref["clusters"]
    assert abs(boot_actual["estimate"] - boot_ref["estimate"]) <= 1e-12
    assert abs(boot_actual["lower"] - boot_ref["lower"]) <= 1e-12
    assert abs(boot_actual["upper"] - boot_ref["upper"]) <= 1e-12


def test_ips_auc_sorted_groups_scales_sublinearly_vs_quadratic_pairs():
    rows_20k = [
        {
            "run_id": f"run-{index // 20}",
            "rank": (index % 20) + 1,
            "score": float((index * 37) % 500),
            "propensity": 0.5,
            "confidence": 1.0,
            "label": 1.0 if index % 2 == 0 else 0.0,
        }
        for index in range(20_000)
    ]
    started = time.perf_counter()
    auc_value = ips_auc(rows_20k)
    elapsed = time.perf_counter() - started
    assert auc_value is not None and 0.0 <= auc_value <= 1.0
    # 20,000 binary rows represent 100M pairs (~15-20s with nested O(P * N) loops, <0.1s with sorted groups)
    assert elapsed < 1.0


def test_cluster_bootstrap_is_run_clustered_and_seeded():
    first = cluster_bootstrap(_rows(), iterations=50, seed=7)
    second = cluster_bootstrap(_rows(), iterations=50, seed=7)
    assert first == second
    assert first["clusters"] == 5
    assert first["estimate"] == 1


def test_temporal_split_keeps_each_run_whole():
    splits = temporal_split(_rows())
    assert {row["run_id"] for row in splits["train"]} == {"run-1", "run-2", "run-3"}
    assert {row["run_id"] for row in splits["validation"]} == {"run-4"}
    assert {row["run_id"] for row in splits["test"]} == {"run-5"}


def test_signal_diagnostics_and_promotion_gate_have_sample_guards():
    diagnostics = signal_diagnostics(_rows())
    assert diagnostics["rating_positive"]["labeled_impressions"] == 5
    gate = promotion_gate(
        {"auc": 0.7, "precision_at_20": 0.6, "ndcg_at_20": 0.8},
        {"auc": 0.6, "precision_at_20": 0.6, "ndcg_at_20": 0.7},
        sample={"runs": 30, "labeled_impressions": 300, "positive_impressions": 30, "negative_impressions": 30},
    )
    assert gate["eligible"] is True
    assert promotion_gate(
        {"auc": 0.7, "precision_at_20": 0.6, "ndcg_at_20": 0.8},
        {"auc": 0.6, "precision_at_20": 0.6, "ndcg_at_20": 0.7},
        sample={"runs": 1, "labeled_impressions": 2, "positive_impressions": 1, "negative_impressions": 1},
    )["eligible"] is False


def test_tail_exploration_protects_the_first_eight_by_default(monkeypatch):
    monkeypatch.delenv("AFTERWORD_EXPLORATION_STABLE_TOP_K", raising=False)
    assert Settings(_env_file=None).exploration_stable_top_k == 8
    recommendations = [{"id": number, "score": 100 - number} for number in range(1, 13)]
    disabled = epsilon_tail_explore(recommendations, epsilon=0)
    assert [item["id"] for item in disabled] == list(range(1, 13))
    assert all(item["propensity"] == 1 for item in disabled)

    explored = epsilon_tail_explore(recommendations, epsilon=1, rng=random.Random(2))
    assert explored[:8] == disabled[:8]
    assert sorted(item["id"] for item in explored[8:]) == [9, 10, 11, 12]
    assert all(item["propensity"] == 0.25 for item in explored[8:])


def test_disabled_exploration_preserves_tracked_order(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "disabled.db"))
    monkeypatch.setattr(settings, "exploration_enabled", False)
    initialize()
    expected = [item["id"] for item in recommendation_list(limit=8)]
    actual = [item["id"] for item in tracked_recommendations(limit=8)[0]]
    assert actual == expected


def test_report_loads_json_join_and_cli_emits_json(tmp_path: Path):
    corpus = {
        "recommendation_runs": [{"id": "run-1", "created_at": "2026-01-01T00:00:00Z"}],
        "recommendation_impressions": [
            {"id": 1, "run_id": "run-1", "candidate_id": 1, "rank": 1, "score": 2, "propensity": 1, "presented_at": "2026-01-01T00:00:00Z"},
            {"id": 2, "run_id": "run-1", "candidate_id": 2, "rank": 2, "score": 1, "propensity": 1, "presented_at": "2026-01-01T00:00:00Z"},
        ],
        "recommendation_outcomes": [
            {"impression_id": 1, "label": 1, "confidence": 1, "label_kind": "save", "attributed_at": "2026-01-02T00:00:00Z"},
            {"impression_id": 2, "label": 0, "confidence": 1, "label_kind": "reject", "attributed_at": "2026-01-02T00:00:00Z"},
        ],
    }
    path = tmp_path / "export.json"
    path.write_text(json.dumps(corpus))
    rows = load_rows(path)
    report = build_report(rows, bootstrap_iterations=3, minimums={"runs": 0, "labeled_impressions": 0, "positive_impressions": 0, "negative_impressions": 0})
    assert report["protocol"].startswith("temporal run split")
    assert set(report["splits"]["test"]) == {"champion", "facets", "signal_diagnostics"}
    assert set(report["splits"]["test"]["facets"]) == {
        "interest",
        "shortlist_intent",
        "completion",
        "enjoyment",
    }
    result = subprocess.run(
        [sys.executable, "engine/scripts/evaluate_recommendations.py", str(path), "--bootstrap-iterations", "1", "--minimum-runs", "0", "--minimum-labeled-impressions", "0", "--minimum-positive-impressions", "0", "--minimum-negative-impressions", "0"],
        check=True,
        capture_output=True,
        text=True,
        cwd=Path(__file__).parents[2],
    )
    assert json.loads(result.stdout)["protocol"].startswith("temporal run split")


def row(run, rank, label, *, candidate_id=None, impression_id=None):
    return {
        "run_id": run,
        "rank": rank,
        "candidate_id": candidate_id if candidate_id is not None else f"{run}-{rank}",
        "impression_id": impression_id if impression_id is not None else f"{run}-{rank}",
        "score": float(100 - rank),
        "propensity": 1.0,
        "confidence": 1.0,
        "label": label,
    }


def test_top_k_metrics_are_macro_by_run_and_keep_logged_slots():
    rows = [row("a", 1, 1), row("b", 1, 0)]
    assert evaluation.ips_precision_at_k(rows, 1) == pytest.approx(0.5)

    rows = [row("one", 1, None), row("one", 2, 1)]
    expected = 1 / math.log2(3)
    assert evaluation.ips_precision_at_k(rows, 2) == 1
    assert evaluation.ips_ndcg_at_k(rows, 2) == pytest.approx(expected)


def test_rank_cutoff_uses_actual_positive_integer_rank():
    assert evaluation.ips_precision_at_k([row("late", 25, 1)], 20) is None
    assert evaluation.ips_ndcg_at_k([row("late", 20, 1)], 20) == pytest.approx(1 / math.log2(21))
    assert evaluation.ips_ndcg_at_k([row("late", 25, 1)], 20) is None
    assert evaluation.ips_precision_at_k([row("bad", 1.5, 1)], 20) is None
    assert evaluation.ips_precision_at_k([row("bad", 0, 1)], 20) is None
    assert evaluation.ips_precision_at_k([row("bad", True, 1)], 20) is None


def test_input_order_does_not_change_metrics_and_duplicates_do_not_add_evidence():
    values = [row("a", 1, 1), row("a", 2, 0), row("b", 1, 0), row("b", 2, 1)]
    assert evaluation.ips_ndcg_at_k(values, 2) == evaluation.ips_ndcg_at_k(list(reversed(values)), 2)
    duplicate = values + [dict(values[0])]
    assert evaluation.ips_precision_at_k(duplicate, 2) == evaluation.ips_precision_at_k(values, 2)


def test_conflicting_duplicate_and_duplicate_rank_exports_are_rejected():
    conflicting = [row("a", 1, 1, candidate_id="c", impression_id="i"), row("a", 1, 0, candidate_id="c", impression_id="i")]
    with pytest.raises(ValueError, match="Conflicting duplicate"):
        evaluation.ips_precision_at_k(conflicting, 1)
    same_impression = [row("a", 1, 1, candidate_id="c1", impression_id="i"), row("a", 1, 1, candidate_id="c2", impression_id="i")]
    assert evaluation.ips_precision_at_k(same_impression, 1) == 1
    duplicate_rank = [row("a", 1, 1, candidate_id="c1", impression_id="i1"), row("a", 1, 1, candidate_id="c2", impression_id="i2")]
    with pytest.raises(ValueError, match="Duplicate logged rank"):
        evaluation.ips_ndcg_at_k(duplicate_rank, 2)


def test_bootstrap_remaps_repeated_run_draws():
    values = [row("positive", 1, 1), row("negative", 1, 0)]
    result = evaluation.cluster_bootstrap(values, metric="precision_at_20", iterations=200, seed=7)
    assert result["estimate"] == pytest.approx(0.5)
    assert result["lower"] == 0
    assert result["upper"] == 1


def test_enjoyment_report_excludes_unrated_completions_and_intent():
    rows = _rows() + [
        {"run_id": "intent", "rank": 1, "score": 100, "label": 1, "label_kind": "save"},
        {"run_id": "unrated", "rank": 1, "score": 100, "label": .75, "label_kind": "completed_unrated"},
    ]
    report = build_report(rows, bootstrap_iterations=0)
    assert report["enjoyment"]["labeled_impressions"] == 10
    assert report["sample"]["labeled_impressions"] == 12


def test_load_rows_preserves_earlier_intent_alongside_rated_outcome():
    outcomes = [
        {"impression_id": 1, "label": 1, "label_kind": "save", "confidence": .5},
        {"impression_id": 1, "label": 0, "label_kind": "rating_negative", "confidence": 1},
    ]
    rows = load_rows({"recommendation_impressions": [{"id": 1, "run_id": "r", "rank": 1, "score": 90}],
                      "recommendation_outcomes": outcomes})
    assert rows[0]["label_kind"] == "rating_negative"
    assert rows[0]["observed_outcomes"] == outcomes
    diagnostics = signal_diagnostics(rows)
    assert diagnostics["save"]["labeled_impressions"] == 1
    assert diagnostics["rating_negative"]["labeled_impressions"] == 1


def test_load_rows_filters_non_discovery_runs_and_keeps_unlabeled_impressions_censored():
    dataset = {
        "recommendation_runs": [
            {
                "id": "run-discover",
                "created_at": "2026-02-01T00:00:00Z",
                "metadata": json.dumps({"status": "recommended", "offset": 0}),
            },
            {
                "id": "run-legacy-all",
                "created_at": "2026-02-02T00:00:00Z",
                "metadata": json.dumps({"status": "all"}),
            },
            {
                "id": "run-saved",
                "created_at": "2026-02-03T00:00:00Z",
                "metadata": json.dumps({"status": "saved"}),
            },
            {
                "id": "run-decisions",
                "created_at": "2026-02-04T00:00:00Z",
                "metadata": json.dumps({"status": "decisions"}),
            },
            {
                "id": "run-rejected",
                "created_at": "2026-02-05T00:00:00Z",
                "metadata": json.dumps({"status": "rejected"}),
            },
            {
                "id": "run-maybe-later",
                "created_at": "2026-02-06T00:00:00Z",
                "metadata": json.dumps({"status": "maybe_later"}),
            },
        ],
        "recommendation_impressions": [
            {"id": 1, "run_id": "run-discover", "candidate_id": 10, "rank": 1, "score": 95},
            {"id": 2, "run_id": "run-discover", "candidate_id": 11, "rank": 2, "score": 90},
            {"id": 3, "run_id": "run-legacy-all", "candidate_id": 12, "rank": 1, "score": 88},
            {"id": 4, "run_id": "run-saved", "candidate_id": 10, "rank": 1, "score": 95},
            {"id": 5, "run_id": "run-decisions", "candidate_id": 13, "rank": 1, "score": 60},
            {"id": 6, "run_id": "run-rejected", "candidate_id": 14, "rank": 1, "score": 55},
            {"id": 7, "run_id": "run-maybe-later", "candidate_id": 15, "rank": 1, "score": 65},
        ],
        "recommendation_outcomes": [
            {"impression_id": 1, "label": 1.0, "label_kind": "rating_positive", "confidence": 1.0},
            {"impression_id": 4, "label": 0.0, "label_kind": "rating_negative", "confidence": 1.0},
        ],
    }

    rows = load_rows(dataset)
    assert [item["impression_id"] for item in rows] == [1, 2, 3]
    assert {item["run_id"] for item in rows} == {"run-discover", "run-legacy-all"}
    # Unlabeled discovery impressions must remain censored (label=None), never converted to 0.
    assert rows[1]["label"] is None
    assert rows[2]["label"] is None


def test_ips_rank_concordance_aligns_with_ndcg_after_diversify_discovery_slate_swap():
    import numpy as np
    from afterword_engine.discovery_slate import diversify_discovery_slate

    candidates = [
        {"id": 1, "title": "Anchor Book", "author": "Author A", "score": 95.0, "status": "recommended"},
        {"id": 2, "title": "Near Duplicate", "author": "Author B", "score": 93.0, "status": "recommended"},
        {"id": 3, "title": "Distinct Choice", "author": "Author C", "score": 90.0, "status": "recommended"},
    ]
    vectors = {
        1: np.asarray([1.0, 0.0], dtype=np.float32),
        # Cosine similarity 0.80 >= NEAR_DUPLICATE_COSINE (0.75) with Anchor Book:
        2: np.asarray([0.8, 0.6], dtype=np.float32),
        3: np.asarray([0.0, 1.0], dtype=np.float32),
    }

    diversified, diagnostics = diversify_discovery_slate(candidates, vectors)
    assert diagnostics["similarity_swaps"] == 1
    assert [item["id"] for item in diversified] == [1, 3, 2]
    # Raw ranker scores remain untouched on cards (90.0 precedes 93.0 at rank 2 vs rank 3).
    assert [item["score"] for item in diversified] == [95.0, 90.0, 93.0]

    logged_rows = [
        {
            "run_id": "run-slate-swap",
            "created_at": "2026-03-01T00:00:00Z",
            "impression_id": rank,
            "candidate_id": item["id"],
            "rank": rank,
            "score": item["score"],
            "propensity": 1.0,
            # Anchor at rank 1 stays unlabeled (censored); swapped Distinct Choice at
            # rank 2 earns positive label while displaced Near Duplicate at rank 3 is negative.
            "label": 1.0 if item["id"] == 3 else 0.0 if item["id"] == 2 else None,
            "confidence": 1.0 if item["id"] in {2, 3} else None,
            "label_kind": (
                "rating_positive"
                if item["id"] == 3
                else "rating_negative"
                if item["id"] == 2
                else None
            ),
        }
        for rank, item in enumerate(diversified, 1)
    ]

    pre_swap_rows = [
        {
            "run_id": "run-before-swap",
            "created_at": "2026-03-01T00:00:00Z",
            "impression_id": rank,
            "candidate_id": item["id"],
            "rank": rank,
            "score": item["score"],
            "propensity": 1.0,
            "label": 1.0 if item["id"] == 3 else 0.0 if item["id"] == 2 else None,
            "confidence": 1.0 if item["id"] in {2, 3} else None,
            "label_kind": (
                "rating_positive"
                if item["id"] == 3
                else "rating_negative"
                if item["id"] == 2
                else None
            ),
        }
        for rank, item in enumerate(candidates, 1)
    ]

    assert ips_auc(logged_rows) == pytest.approx(0.0)
    assert evaluation.ips_rank_concordance(pre_swap_rows) == pytest.approx(0.0)
    assert evaluation.ips_rank_concordance(logged_rows) == pytest.approx(1.0)
    assert ips_ndcg_at_k(pre_swap_rows, 8) == pytest.approx(1.0 / math.log2(4))
    assert ips_ndcg_at_k(logged_rows, 8) == pytest.approx(1.0 / math.log2(3))
    assert ips_ndcg_at_k(logged_rows, 8) > ips_ndcg_at_k(pre_swap_rows, 8)

    report = build_report(logged_rows, bootstrap_iterations=10)
    assert report["sample"]["rank_concordance"] == pytest.approx(1.0)
    assert report["sample"]["labeled_impressions"] == 2
    assert report["splits"]["train"]["champion"]["rank_concordance"] == pytest.approx(1.0)
    assert "rank_concordance_bootstrap" in report["splits"]["train"]["champion"]


def test_load_rows_prioritizes_neutral_ratings_and_completions_over_explicit_feedback():
    corpus = {
        "recommendation_runs": [{"id": "run-1", "created_at": "2026-01-01T00:00:00Z"}],
        "recommendation_impressions": [
            {"id": 1, "run_id": "run-1", "candidate_id": 101, "rank": 1, "score": 95.0, "propensity": 1.0},
            {"id": 2, "run_id": "run-1", "candidate_id": 102, "rank": 2, "score": 90.0, "propensity": 1.0},
            {"id": 3, "run_id": "run-1", "candidate_id": 103, "rank": 3, "score": 85.0, "propensity": 1.0},
        ],
        "recommendation_outcomes": [
            {
                "impression_id": 1,
                "label": 1.0,
                "confidence": 0.9,
                "label_kind": "explicit_feedback",
                "attributed_at": "2026-01-02T00:00:00Z",
            },
            {
                "impression_id": 1,
                "label": 0.5,
                "confidence": 0.25,
                "label_kind": "rating_neutral",
                "attributed_at": "2026-01-05T00:00:00Z",
            },
            {
                "impression_id": 2,
                "label": 1.0,
                "confidence": 0.8,
                "label_kind": "explicit_feedback",
                "attributed_at": "2026-01-02T00:00:00Z",
            },
            {
                "impression_id": 2,
                "label": 0.75,
                "confidence": 0.4,
                "label_kind": "completed_unrated",
                "attributed_at": "2026-01-04T00:00:00Z",
            },
        ],
    }
    rows = load_rows(corpus)
    assert rows[0]["label_kind"] == "rating_neutral"
    assert rows[0]["label"] == 0.5
    assert rows[0]["attributed_at"] == "2026-01-05T00:00:00Z"
    assert rows[1]["label_kind"] == "completed_unrated"
    assert rows[1]["label"] == 0.75
    assert rows[1]["attributed_at"] == "2026-01-04T00:00:00Z"
    assert rows[2]["label"] is None
    assert rows[2]["attributed_at"] is None


def test_build_report_retains_shortlisted_neutral_reads_in_enjoyment_at_full_weight():
    corpus = {
        "recommendation_runs": [{"id": "run-1", "created_at": "2026-01-01T00:00:00Z"}],
        "recommendation_impressions": [
            {"id": 1, "run_id": "run-1", "candidate_id": 1, "rank": 1, "score": 99.0, "propensity": 1.0},
            {"id": 2, "run_id": "run-1", "candidate_id": 2, "rank": 2, "score": 90.0, "propensity": 1.0},
            {"id": 3, "run_id": "run-1", "candidate_id": 3, "rank": 3, "score": 80.0, "propensity": 1.0},
            {"id": 4, "run_id": "run-1", "candidate_id": 4, "rank": 4, "score": 70.0, "propensity": 1.0},
        ],
        "recommendation_outcomes": [
            {"impression_id": 1, "label": 1.0, "confidence": 0.8, "label_kind": "explicit_feedback", "attributed_at": "2026-01-01T01:00:00Z"},
            {"impression_id": 1, "label": 1.0, "confidence": 1.0, "label_kind": "rating_positive", "attributed_at": "2026-01-03T00:00:00Z"},
            {"impression_id": 2, "label": 1.0, "confidence": 0.9, "label_kind": "explicit_feedback", "attributed_at": "2026-01-01T02:00:00Z"},
            {"impression_id": 2, "label": 0.5, "confidence": 0.25, "label_kind": "rating_neutral", "attributed_at": "2026-01-04T00:00:00Z"},
            {"impression_id": 3, "label": 1.0, "confidence": 0.8, "label_kind": "explicit_feedback", "attributed_at": "2026-01-01T03:00:00Z"},
            {"impression_id": 4, "label": 0.75, "confidence": 0.4, "label_kind": "completed_unrated", "attributed_at": "2026-01-04T00:00:00Z"},
        ],
    }
    rows = load_rows(corpus)
    # Even if a caller supplies an overwritten top-level label, enjoyment projects from observed_outcomes.
    overwritten = [
        {**rows[0]},
        {**rows[1], "label": 1.0, "confidence": 0.9, "label_kind": "explicit_feedback"},
        {**rows[2]},
        {**rows[3]},
    ]
    report = build_report(overwritten, bootstrap_iterations=0)
    enjoyment = report["enjoyment"]
    assert enjoyment["impressions"] == 2
    assert enjoyment["labeled_impressions"] == 2
    assert enjoyment["positive_impressions"] == 1
    assert enjoyment["neutral_impressions"] == 1
    assert enjoyment["negative_impressions"] == 0
    # Binary AUC excludes neutral 0.5 ties, so with no < 0.5 negatives it is None;
    # multi-grade concordance reports 5★ > 3★ under its separate key.
    assert enjoyment["auc"] is None
    assert enjoyment["grade_concordance"] == pytest.approx(1.0)
    # Full certainty (1.0) on rating_neutral in enjoyment means 1 positive + 1 neutral => precision 0.5, not 1 / 1.25 = 0.8.
    assert enjoyment["precision_at_20"] == pytest.approx(0.5)


def test_ips_auc_honors_positive_threshold_and_raw_confidence_against_hand_computed_values():
    # Independent hand-computed fixture (does not call _weighted_rows):
    # row A: score=10, label=1.0,  conf=1.0,  prop=0.5  -> weight = 1.0 / 0.5  = 2.0
    # row B: score=30, label=0.75, conf=0.5,  prop=1.0  -> weight = 0.5 / 1.0  = 0.5
    # row C: score=20, label=0.5,  conf=0.25, prop=0.5  -> weight = 0.25 / 0.5 = 0.5 (label_kind=None: NOT overridden to 1.0!)
    # row D: score=15, label=0.2,  conf=0.4,  prop=0.05 -> weight = 0.4 / 0.2  = 2.0 (propensity clipped to 0.2)
    rows = [
        {"score": 10.0, "label": 1.0, "confidence": 1.0, "propensity": 0.5},
        {"score": 30.0, "label": 0.75, "confidence": 0.5, "propensity": 1.0},
        {"score": 20.0, "label": 0.5, "confidence": 0.25, "propensity": 0.5},
        {"score": 15.0, "label": 0.2, "confidence": 0.4, "propensity": 0.05},
    ]

    # At positive_threshold=0.5:
    # - row C (label == 0.5) is excluded as a threshold tie.
    # - positives: A (score=10, w=2.0), B (score=30, w=0.5); total_pos = 2.5
    # - negatives: D (score=15, w=2.0); total_neg = 2.0; denominator = 5.0
    # - pairs: (A vs D: 10 < 15 -> 0) + (B vs D: 30 > 15 -> 0.5 * 2.0 = 1.0) => AUC = 1.0 / 5.0 = 0.20
    assert ips_auc(rows, positive_threshold=0.5) == pytest.approx(0.20, abs=1e-12)

    # At positive_threshold=0.75:
    # - row B (label == 0.75) is excluded as a threshold tie.
    # - positives: A (score=10, w=2.0); total_pos = 2.0
    # - negatives: C (score=20, w=0.5), D (score=15, w=2.0); total_neg = 2.5; denominator = 5.0
    #   (if C's confidence had been forced to 1.0, C's weight would be 2.0 and denominator would be 8.0)
    # - both negatives outscore A (20 > 10, 15 > 10) => AUC = 0.0
    assert ips_auc(rows, positive_threshold=0.75) == pytest.approx(0.0, abs=1e-12)

    # Raising A's score to 18.0 at positive_threshold=0.75:
    # - A beats D (18 > 15 -> 2.0 * 2.0 = 4.0) and loses to C (18 < 20 -> 0)
    # - Hand-computed AUC = 4.0 / (2.0 * (0.5 + 2.0)) = 4.0 / 5.0 = 0.80
    #   (would be 4.0 / (2.0 * (2.0 + 2.0)) = 0.50 if label=0.5 forced confidence=1.0)
    raised = [{**rows[0], "score": 18.0}, *rows[1:]]
    assert ips_auc(raised, positive_threshold=0.75) == pytest.approx(0.80, abs=1e-12)


def test_ips_grade_concordance_evaluates_distinct_grades_without_changing_binary_auc():
    five_over_three = [
        {"run_id": "r1", "rank": 1, "score": 95.0, "label": 1.0, "confidence": 1.0, "label_kind": "rating_positive"},
        {"run_id": "r1", "rank": 2, "score": 80.0, "label": 0.5, "confidence": 0.25, "label_kind": "rating_neutral"},
    ]
    assert ips_auc(five_over_three) is None
    assert ips_grade_concordance(five_over_three) == pytest.approx(1.0)

    three_over_one = [
        {"run_id": "r1", "rank": 1, "score": 80.0, "label": 0.5, "confidence": 0.25, "label_kind": "rating_neutral"},
        {"run_id": "r1", "rank": 2, "score": 60.0, "label": 0.0, "confidence": 1.0, "label_kind": "rating_negative"},
    ]
    assert ips_auc(three_over_one) is None
    assert ips_grade_concordance(three_over_one) == pytest.approx(1.0)

    three_grades_partial_inversion = [
        {"run_id": "r1", "rank": 1, "score": 80.0, "label": 1.0, "confidence": 1.0, "label_kind": "rating_positive"},
        {"run_id": "r1", "rank": 2, "score": 90.0, "label": 0.5, "confidence": 0.25, "label_kind": "rating_neutral"},
        {"run_id": "r1", "rank": 3, "score": 60.0, "label": 0.0, "confidence": 1.0, "label_kind": "rating_negative"},
    ]
    # Binary AUC compares only 1.0 (score 80) vs 0.0 (score 60) => 1.0.
    assert ips_auc(three_grades_partial_inversion) == pytest.approx(1.0)
    # Raw weights: w(1.0)=1.0, w(0.5)=0.25, w(0.0)=1.0.
    # Pairs: (1.0 vs 0.5: 80 < 90, w=0.25 -> 0), (1.0 vs 0.0: 80 > 60, w=1.0 -> 1.0), (0.5 vs 0.0: 90 > 60, w=0.25 -> 0.25)
    # Concordance = (1.0 + 0.25) / (0.25 + 1.0 + 0.25) = 1.25 / 1.50 = 5 / 6.
    assert ips_grade_concordance(three_grades_partial_inversion) == pytest.approx(5 / 6)
    # With full_rating_certainty=True (all ratings weight 1.0): 2 / 3.
    assert ips_grade_concordance(three_grades_partial_inversion, full_rating_certainty=True) == pytest.approx(2 / 3)

    single_grade_only = [
        {"run_id": "r1", "rank": 1, "score": 90.0, "label": 0.5, "confidence": 0.25, "label_kind": "rating_neutral"},
        {"run_id": "r1", "rank": 2, "score": 70.0, "label": 0.5, "confidence": 0.25, "label_kind": "rating_neutral"},
    ]
    assert ips_grade_concordance(single_grade_only) is None


def test_scoped_full_rating_certainty_and_zero_neutral_ndcg_gain():
    one_five_above_four_threes = [
        {"run_id": "r1", "rank": 1, "score": 99.0, "propensity": 1.0, "label": 1.0, "confidence": 1.0, "label_kind": "rating_positive"},
        *[
            {
                "run_id": "r1",
                "rank": rank,
                "score": float(100 - rank),
                "propensity": 1.0,
                "label": 0.5,
                "confidence": 0.25,
                "label_kind": "rating_neutral",
            }
            for rank in range(2, 6)
        ],
    ]
    # Default (full_rating_certainty=False) preserves raw confidence=0.25: 1.0 / (1.0 + 4 * 0.25) = 0.50.
    assert ips_precision_at_k(one_five_above_four_threes, 5) == pytest.approx(0.50)
    # Scoped enjoyment certainty (full_rating_certainty=True) weights all explicit ratings at 1.0: 1.0 / 5.0 = 0.20.
    assert ips_precision_at_k(one_five_above_four_threes, 5, full_rating_certainty=True) == pytest.approx(0.20)
    # Neutral rows without a rating label_kind never have confidence overridden even when full_rating_certainty=True.
    untyped_neutrals = [
        {k: v for k, v in item.items() if k != "label_kind"}
        for item in one_five_above_four_threes
    ]
    assert ips_precision_at_k(untyped_neutrals, 5, full_rating_certainty=True) == pytest.approx(0.50)
    assert ips_ndcg_at_k(one_five_above_four_threes, 5) == pytest.approx(1.0)

    neutral_above_five = [
        {"run_id": "r2", "rank": 1, "score": 95.0, "propensity": 1.0, "label": 0.5, "confidence": 0.25, "label_kind": "rating_neutral"},
        {"run_id": "r2", "rank": 2, "score": 90.0, "propensity": 1.0, "label": 1.0, "confidence": 1.0, "label_kind": "rating_positive"},
    ]
    assert ips_ndcg_at_k(neutral_above_five, 5) == pytest.approx(1 / math.log2(3))

    no_positive_outcomes = [
        {"run_id": "r3", "rank": 1, "score": 95.0, "propensity": 1.0, "label": 0.5, "confidence": 0.25, "label_kind": "rating_neutral"},
        {"run_id": "r3", "rank": 2, "score": 85.0, "propensity": 1.0, "label": 0.0, "confidence": 1.0, "label_kind": "rating_negative"},
    ]
    assert ips_ndcg_at_k(no_positive_outcomes, 5) is None


def test_ips_ndcg_at_k_matches_hand_computed_gain_only_ideal_without_clamping():
    # Two relevant items at ranks 2 and 3 (rank 1 censored) with skewed propensities:
    # DCG  = 1.0 / log2(3) + 1.0 / log2(4)
    # IDCG = 1.0 / log2(2) + 1.0 / log2(3)  (from gains alone, independent of propensities)
    two_relevant_ranks_2_and_3 = [
        {"run_id": "r1", "rank": 1, "score": 99.0, "propensity": 1.0, "confidence": 1.0, "label": None},
        {"run_id": "r1", "rank": 2, "score": 95.0, "propensity": 0.2, "confidence": 0.9, "label": 1.0},
        {"run_id": "r1", "rank": 3, "score": 90.0, "propensity": 1.0, "confidence": 0.5, "label": 1.0},
    ]
    expected_ranks_2_3 = (1.0 / math.log2(3) + 1.0 / math.log2(4)) / (1.0 / math.log2(2) + 1.0 / math.log2(3))
    assert ips_ndcg_at_k(two_relevant_ranks_2_and_3, 5) == pytest.approx(expected_ranks_2_3, abs=1e-12)

    # Swapping propensities leaves NDCG unchanged because IDCG and DCG depend symmetrically on gains alone.
    swapped_propensity = [
        two_relevant_ranks_2_and_3[0],
        {**two_relevant_ranks_2_and_3[1], "propensity": 1.0, "confidence": 0.5},
        {**two_relevant_ranks_2_and_3[2], "propensity": 0.2, "confidence": 0.9},
    ]
    assert ips_ndcg_at_k(swapped_propensity, 5) == pytest.approx(expected_ranks_2_3, abs=1e-12)

    # Suboptimal order where rank 1 has lower gain (0.75) and much larger IPS weight than rank 2 (gain 1.0):
    # Previously, attaching item weights to sorted gains made dcg > idcg (~1.40) and relied on clamping to 1.0.
    # Hand-computed: DCG = 0.75 / log2(2) + 1.0 / log2(3); IDCG = 1.0 / log2(2) + 0.75 / log2(3) => ~0.937369 < 1.0.
    suboptimal_weighted = [
        {"run_id": "r2", "rank": 1, "score": 95.0, "propensity": 0.2, "confidence": 1.0, "label": 0.75},
        {"run_id": "r2", "rank": 2, "score": 90.0, "propensity": 1.0, "confidence": 0.2, "label": 1.0},
    ]
    expected_suboptimal = (0.75 / math.log2(2) + 1.0 / math.log2(3)) / (1.0 / math.log2(2) + 0.75 / math.log2(3))
    assert expected_suboptimal < 1.0
    assert ips_ndcg_at_k(suboptimal_weighted, 5) == pytest.approx(expected_suboptimal, abs=1e-12)


def test_signal_diagnostics_reports_multiclass_facets_and_per_kind_counts():
    corpus = {
        "recommendation_runs": [{"id": "run-1", "created_at": "2026-01-01T00:00:00Z"}],
        "recommendation_impressions": [
            {"id": 1, "run_id": "run-1", "candidate_id": 1, "rank": 1, "score": 95.0, "propensity": 1.0},
            {"id": 2, "run_id": "run-1", "candidate_id": 2, "rank": 2, "score": 85.0, "propensity": 1.0},
            {"id": 3, "run_id": "run-1", "candidate_id": 3, "rank": 3, "score": 75.0, "propensity": 1.0},
            {"id": 4, "run_id": "run-1", "candidate_id": 4, "rank": 4, "score": 65.0, "propensity": 1.0},
        ],
        "recommendation_outcomes": [
            {"impression_id": 1, "label": 1.0, "confidence": 0.8, "label_kind": "save", "attributed_at": "2026-01-01T01:00:00Z"},
            {"impression_id": 1, "label": 1.0, "confidence": 1.0, "label_kind": "rating_positive", "attributed_at": "2026-01-03T00:00:00Z"},
            {"impression_id": 2, "label": 1.0, "confidence": 0.8, "label_kind": "explicit_feedback", "attributed_at": "2026-01-01T02:00:00Z"},
            {"impression_id": 2, "label": 0.5, "confidence": 0.25, "label_kind": "rating_neutral", "attributed_at": "2026-01-04T00:00:00Z"},
            {"impression_id": 3, "label": 0.0, "confidence": 0.8, "label_kind": "reject", "attributed_at": "2026-01-01T03:00:00Z"},
            {"impression_id": 3, "label": 0.0, "confidence": 1.0, "label_kind": "rating_negative", "attributed_at": "2026-01-05T00:00:00Z"},
            {"impression_id": 4, "label": 0.75, "confidence": 0.4, "label_kind": "completed_unrated", "attributed_at": "2026-01-06T00:00:00Z"},
        ],
    }
    diagnostics = signal_diagnostics(load_rows(corpus))
    assert diagnostics["shortlist_intent"]["labeled_impressions"] == 3
    assert diagnostics["shortlist_intent"]["auc"] == pytest.approx(1.0)
    assert diagnostics["explicit_ratings"]["labeled_impressions"] == 3
    assert diagnostics["explicit_ratings"]["auc"] == pytest.approx(1.0)
    assert diagnostics["enjoyment"] == diagnostics["explicit_ratings"]
    assert diagnostics["completion"]["labeled_impressions"] == 4
    assert diagnostics["completion"]["positive_impressions"] == 4
    assert diagnostics["completion"]["auc"] is None
    assert diagnostics["save"]["labeled_impressions"] == 1
    assert diagnostics["explicit_feedback"]["labeled_impressions"] == 1
    assert diagnostics["reject"]["labeled_impressions"] == 1
    assert diagnostics["rating_positive"]["labeled_impressions"] == 1
    assert diagnostics["rating_neutral"]["labeled_impressions"] == 1
    assert diagnostics["rating_negative"]["labeled_impressions"] == 1
    assert diagnostics["completed_unrated"]["labeled_impressions"] == 1


def test_clipped_snips_bounds_explored_slates_and_excludes_out_of_window_idcg():
    # Experiment E3 configuration: 24-item slate, stable_top_k=8, epsilon=0.15 -> moved propensity = 0.15 / 16 = 0.009375.
    base_slate = [{"id": idx, "score": float(100 - idx)} for idx in range(1, 25)]
    explored = epsilon_tail_explore(base_slate, epsilon=0.15, stable_top_k=8, rng=random.Random(1))
    assert any(item["propensity"] == pytest.approx(0.15 / 16) for item in explored[8:])

    all_five_stars = [
        {
            "run_id": "all-five",
            "rank": rank,
            "candidate_id": item["id"],
            "impression_id": rank,
            "score": item["score"],
            "propensity": item["propensity"],
            "confidence": 1.0,
            "label": 1.0,
            "label_kind": "rating_positive",
        }
        for rank, item in enumerate(explored, 1)
    ]
    assert ips_ndcg_at_k(all_five_stars, 20) == pytest.approx(1.0)
    assert ips_precision_at_k(all_five_stars, 20) == pytest.approx(1.0)

    # Out-of-window (rank > k) moved tail positives must not enter idcg and collapse top-k NDCG.
    out_of_window = [
        {
            "run_id": "window-check",
            "rank": 1,
            "candidate_id": 1,
            "impression_id": 1,
            "score": 99.0,
            "propensity": 1.0,
            "confidence": 1.0,
            "label": 1.0,
            "label_kind": "rating_positive",
        },
        *[
            {
                "run_id": "window-check",
                "rank": rank,
                "candidate_id": rank,
                "impression_id": rank,
                "score": float(100 - rank),
                "propensity": 0.15 / 16,
                "confidence": 1.0,
                "label": 1.0,
                "label_kind": "rating_positive",
            }
            for rank in range(21, 25)
        ],
    ]
    assert ips_ndcg_at_k(out_of_window, 20) == pytest.approx(1.0)

    # One shuffled tail slot (propensity 0.009375) must not overpower eight top-slot outcomes.
    eight_top_vs_one_tail = [
        *[
            {
                "run_id": "top-vs-tail",
                "rank": rank,
                "candidate_id": rank,
                "impression_id": rank,
                "score": float(100 - rank),
                "propensity": 1.0,
                "confidence": 1.0,
                "label": 1.0,
                "label_kind": "rating_positive",
            }
            for rank in range(1, 9)
        ],
        {
            "run_id": "top-vs-tail",
            "rank": 9,
            "candidate_id": 24,
            "impression_id": 9,
            "score": 76.0,
            "propensity": 0.15 / 16,
            "confidence": 1.0,
            "label": 0.0,
            "label_kind": "rating_negative",
        },
    ]
    precision = ips_precision_at_k(eight_top_vs_one_tail, 20)
    ndcg = ips_ndcg_at_k(eight_top_vs_one_tail, 20)
    auc = ips_auc(eight_top_vs_one_tail)
    # Clipped weight on tail slot is 1 / 0.2 = 5.0 vs eight 1.0 top slots => 8 / (8 + 5) = 8 / 13.
    assert precision == pytest.approx(8 / 13, abs=1e-12)
    assert ndcg == pytest.approx(1.0, abs=1e-12)
    assert auc == pytest.approx(1.0, abs=1e-12)


def test_temporal_split_censors_post_cutoff_outcomes_without_mutating_inputs():
    def make_corpus(late_test_label: float) -> list[dict]:
        return load_rows({
            "recommendation_runs": [
                {"id": f"run-{day}", "created_at": f"2026-01-0{day}T00:00:00Z"}
                for day in (1, 2, 3, 4, 5)
            ],
            "recommendation_impressions": [
                {"id": 1, "run_id": "run-1", "candidate_id": 11, "rank": 1, "score": 95.0, "propensity": 1.0},
                {"id": 2, "run_id": "run-1", "candidate_id": 12, "rank": 2, "score": 85.0, "propensity": 1.0},
                {"id": 3, "run_id": "run-2", "candidate_id": 21, "rank": 1, "score": 90.0, "propensity": 1.0},
                {"id": 4, "run_id": "run-3", "candidate_id": 31, "rank": 1, "score": 88.0, "propensity": 1.0},
                {"id": 5, "run_id": "run-4", "candidate_id": 41, "rank": 1, "score": 92.0, "propensity": 1.0},
                {"id": 6, "run_id": "run-4", "candidate_id": 42, "rank": 2, "score": 82.0, "propensity": 1.0},
                {"id": 7, "run_id": "run-5", "candidate_id": 51, "rank": 1, "score": 96.0, "propensity": 1.0},
                {"id": 8, "run_id": "run-5", "candidate_id": 52, "rank": 2, "score": 76.0, "propensity": 1.0},
            ],
            "recommendation_outcomes": [
                # Pre-cutoff train outcomes (< 2026-01-04T00:00:00Z)
                {"impression_id": 1, "label": 1.0, "confidence": 0.8, "label_kind": "explicit_feedback", "attributed_at": "2026-01-02T00:00:00Z"},
                {"impression_id": 2, "label": 0.0, "confidence": 0.8, "label_kind": "explicit_feedback", "attributed_at": "2026-01-02T00:00:00Z"},
                # Exact boundary outcome (== validation start 2026-01-04T00:00:00Z) and test-era outcome on train impressions
                {"impression_id": 1, "label": late_test_label, "confidence": 1.0, "label_kind": "rating_positive" if late_test_label > 0.5 else "rating_negative", "attributed_at": "2026-01-05T12:00:00Z"},
                {"impression_id": 3, "label": 1.0, "confidence": 1.0, "label_kind": "rating_positive", "attributed_at": "2026-01-04T00:00:00Z"},
                # Validation outcomes: one before test start (< 2026-01-05T00:00:00Z) and one at/after test start
                {"impression_id": 5, "label": 1.0, "confidence": 1.0, "label_kind": "rating_positive", "attributed_at": "2026-01-04T12:00:00Z"},
                {"impression_id": 6, "label": late_test_label, "confidence": 1.0, "label_kind": "rating_positive" if late_test_label > 0.5 else "rating_negative", "attributed_at": "2026-01-05T00:00:00Z"},
                # Test outcomes
                {"impression_id": 7, "label": 1.0, "confidence": 1.0, "label_kind": "rating_positive", "attributed_at": "2026-01-06T00:00:00Z"},
                {"impression_id": 8, "label": 0.0, "confidence": 1.0, "label_kind": "rating_negative", "attributed_at": "2026-01-06T00:00:00Z"},
            ],
        })

    rows_positive = make_corpus(1.0)
    rows_negative = make_corpus(0.0)
    splits = temporal_split(rows_negative)

    # Impression 1 in train falls back to its pre-cutoff explicit_feedback outcome; impression 3 (at cutoff) is censored to None.
    by_impression_train = {row["impression_id"]: row for row in splits["train"]}
    assert by_impression_train[1]["label_kind"] == "explicit_feedback"
    assert by_impression_train[1]["label"] == 1.0
    assert len(by_impression_train[1]["observed_outcomes"]) == 1
    assert by_impression_train[3]["label"] is None
    assert by_impression_train[3]["label_kind"] is None
    assert by_impression_train[3]["observed_outcomes"] == []

    # Impression 6 in validation (attributed at exact test start) is censored to None, never turned into a negative.
    by_impression_val = {row["impression_id"]: row for row in splits["validation"]}
    assert by_impression_val[5]["label"] == 1.0
    assert by_impression_val[6]["label"] is None
    assert by_impression_val[6]["observed_outcomes"] == []

    # Input rows remain unmutated.
    assert len(rows_negative[0]["observed_outcomes"]) == 2
    assert rows_negative[0]["label_kind"] == "rating_negative"

    # Mutating test-period ratings on train/validation impressions never alters train or validation metrics.
    report_pos = build_report(rows_positive, bootstrap_iterations=5, bootstrap_seed=11)
    report_neg = build_report(rows_negative, bootstrap_iterations=5, bootstrap_seed=11)
    assert report_pos["splits"]["train"] == report_neg["splits"]["train"]
    assert report_pos["splits"]["validation"] == report_neg["splits"]["validation"]


def test_temporal_split_fails_closed_on_missing_or_unparseable_attributed_at():
    rows = load_rows({
        "recommendation_runs": [
            {"id": "run-1", "created_at": "2026-01-01T00:00:00Z"},
            {"id": "run-2", "created_at": "2026-01-02T00:00:00Z"},
            {"id": "run-3", "created_at": "2026-01-03T00:00:00Z"},
            {"id": "run-4", "created_at": "2026-01-04T00:00:00Z"},
            {"id": "run-5", "created_at": "2026-01-05T00:00:00Z"},
        ],
        "recommendation_impressions": [
            {"id": 1, "run_id": "run-1", "candidate_id": 11, "rank": 1, "score": 95.0, "propensity": 1.0},
            {"id": 2, "run_id": "run-1", "candidate_id": 12, "rank": 2, "score": 85.0, "propensity": 1.0},
            {"id": 3, "run_id": "run-2", "candidate_id": 21, "rank": 1, "score": 90.0, "propensity": 1.0},
            {"id": 4, "run_id": "run-4", "candidate_id": 41, "rank": 1, "score": 92.0, "propensity": 1.0},
            {"id": 5, "run_id": "run-5", "candidate_id": 51, "rank": 1, "score": 96.0, "propensity": 1.0},
        ],
        "recommendation_outcomes": [
            # Impression 1: unparseable timestamp on rating_positive, valid pre-cutoff timestamp on explicit_feedback -> falls back to explicit_feedback.
            {"impression_id": 1, "label": 1.0, "confidence": 0.8, "label_kind": "explicit_feedback", "attributed_at": "2026-01-01T12:00:00Z"},
            {"impression_id": 1, "label": 0.0, "confidence": 1.0, "label_kind": "rating_negative", "attributed_at": "not-a-timestamp"},
            # Impression 2: only an unparseable attributed_at -> must be censored to None in train.
            {"impression_id": 2, "label": 1.0, "confidence": 1.0, "label_kind": "rating_positive", "attributed_at": "2026-13-99"},
            # Impression 3: missing attributed_at (None) -> must be censored to None in train.
            {"impression_id": 3, "label": 1.0, "confidence": 1.0, "label_kind": "rating_positive", "attributed_at": None},
            # Impression 4 (validation, cutoff=run-5 start): whitespace attributed_at -> must be censored to None in validation.
            {"impression_id": 4, "label": 1.0, "confidence": 1.0, "label_kind": "rating_positive", "attributed_at": "   "},
            # Impression 5 (test, cutoff=None): unparseable attributed_at in final test split has no future cutoff and stays observed.
            {"impression_id": 5, "label": 1.0, "confidence": 1.0, "label_kind": "rating_positive", "attributed_at": "unknown-date"},
        ],
    })
    # Also include a flat synthetic train row with an unparseable top-level attributed_at.
    flat_unparseable = {
        "run_id": "run-3",
        "run_created_at": "2026-01-03T00:00:00Z",
        "impression_id": 99,
        "candidate_id": 31,
        "rank": 1,
        "score": 88.0,
        "propensity": 1.0,
        "label": 1.0,
        "confidence": 1.0,
        "label_kind": "rating_positive",
        "attributed_at": "corrupt-timestamp",
    }
    splits = temporal_split([*rows, flat_unparseable])
    by_train = {row["impression_id"]: row for row in splits["train"]}
    assert by_train[1]["label_kind"] == "explicit_feedback"
    assert by_train[1]["label"] == 1.0
    assert len(by_train[1]["observed_outcomes"]) == 1
    assert by_train[2]["label"] is None
    assert by_train[2]["observed_outcomes"] == []
    assert by_train[3]["label"] is None
    assert by_train[3]["observed_outcomes"] == []
    assert by_train[99]["label"] is None
    assert by_train[99]["attributed_at"] is None

    by_val = {row["impression_id"]: row for row in splits["validation"]}
    assert by_val[4]["label"] is None
    assert by_val[4]["observed_outcomes"] == []

    by_test = {row["impression_id"]: row for row in splits["test"]}
    assert by_test[5]["label"] == 1.0


def test_sqlite_cli_preserves_report_contract_with_shortlisted_neutral_reads(tmp_path: Path):
    import sqlite3

    db_path = tmp_path / "snapshot.sqlite"
    with sqlite3.connect(db_path) as con:
        con.executescript(
            """
            CREATE TABLE recommendation_runs (id TEXT PRIMARY KEY, created_at TEXT);
            CREATE TABLE recommendation_impressions (
                id INTEGER PRIMARY KEY,
                run_id TEXT,
                candidate_id INTEGER,
                rank INTEGER,
                score REAL,
                propensity REAL,
                presented_at TEXT
            );
            CREATE TABLE recommendation_outcomes (
                id INTEGER PRIMARY KEY,
                impression_id INTEGER,
                label REAL,
                label_kind TEXT,
                confidence REAL,
                attributed_at TEXT
            );
            """
        )
        for day in range(1, 6):
            run_id = f"run-{day}"
            ts = f"2026-02-0{day}T00:00:00Z"
            con.execute("INSERT INTO recommendation_runs(id, created_at) VALUES(?, ?)", (run_id, ts))
            con.execute(
                "INSERT INTO recommendation_impressions VALUES(?,?,?,?,?,?,?)",
                (day * 10 + 1, run_id, day * 100 + 1, 1, 95.0, 1.0, ts),
            )
            con.execute(
                "INSERT INTO recommendation_impressions VALUES(?,?,?,?,?,?,?)",
                (day * 10 + 2, run_id, day * 100 + 2, 2, 85.0, 1.0, ts),
            )
            con.execute(
                "INSERT INTO recommendation_outcomes(impression_id, label, label_kind, confidence, attributed_at) VALUES(?,?,?,?,?)",
                (day * 10 + 1, 1.0, "explicit_feedback", 0.9, ts),
            )
            con.execute(
                "INSERT INTO recommendation_outcomes(impression_id, label, label_kind, confidence, attributed_at) VALUES(?,?,?,?,?)",
                (day * 10 + 1, 1.0, "rating_positive", 1.0, ts),
            )
            con.execute(
                "INSERT INTO recommendation_outcomes(impression_id, label, label_kind, confidence, attributed_at) VALUES(?,?,?,?,?)",
                (day * 10 + 2, 1.0, "explicit_feedback", 0.8, ts),
            )
            con.execute(
                "INSERT INTO recommendation_outcomes(impression_id, label, label_kind, confidence, attributed_at) VALUES(?,?,?,?,?)",
                (day * 10 + 2, 0.5, "rating_neutral", 0.25, ts),
            )
    result = subprocess.run(
        [
            sys.executable,
            "engine/scripts/evaluate_recommendations.py",
            str(db_path),
            "--bootstrap-iterations",
            "5",
        ],
        check=True,
        capture_output=True,
        text=True,
        cwd=Path(__file__).parents[2],
    )
    report = json.loads(result.stdout)
    assert set(report) == {
        "enjoyment",
        "metric_scope",
        "minimums",
        "protocol",
        "sample",
        "signal_diagnostics",
        "splits",
    }
    assert report["enjoyment"]["labeled_impressions"] == 10
    assert report["enjoyment"]["neutral_impressions"] == 5
    assert report["enjoyment"]["auc"] is None
    assert report["enjoyment"]["grade_concordance"] == pytest.approx(1.0)
    assert report["enjoyment"]["precision_at_20"] == pytest.approx(0.5)
    assert report["signal_diagnostics"]["explicit_ratings"]["auc"] is None
    assert report["signal_diagnostics"]["explicit_ratings"]["grade_concordance"] == pytest.approx(1.0)
    assert (
        report["signal_diagnostics"]["explicit_ratings"]["precision_at_20"]
        == report["enjoyment"]["precision_at_20"]
    )


def test_load_rows_reconstructs_legacy_interest_events_and_scores_interest_facet():
    corpus = {
        "recommendation_runs": [
            {"id": "run-1", "created_at": "2026-01-01T00:00:00Z"},
        ],
        "recommendation_impressions": [
            {"id": 1, "run_id": "run-1", "candidate_id": 101, "rank": 1, "score": 98.0, "propensity": 1.0, "presented_at": "2026-01-01T00:00:00Z"},
            {"id": 2, "run_id": "run-1", "candidate_id": 102, "rank": 2, "score": 94.0, "propensity": 1.0, "presented_at": "2026-01-01T00:00:00Z"},
            {"id": 3, "run_id": "run-1", "candidate_id": 103, "rank": 3, "score": 90.0, "propensity": 1.0, "presented_at": "2026-01-01T00:00:00Z"},
            {"id": 4, "run_id": "run-1", "candidate_id": 104, "rank": 4, "score": 80.0, "propensity": 1.0, "presented_at": "2026-01-01T00:00:00Z"},
            {"id": 5, "run_id": "run-1", "candidate_id": 105, "rank": 5, "score": 70.0, "propensity": 1.0, "presented_at": "2026-01-01T00:00:00Z"},
            {"id": 6, "run_id": "run-1", "candidate_id": 106, "rank": 6, "score": 60.0, "propensity": 1.0, "presented_at": "2026-01-01T00:00:00Z"},
        ],
        "recommendation_outcomes": [],
        "recommendation_events": [
            {"id": 11, "event_key": "evt-detail-101", "run_id": "run-1", "candidate_id": 101, "event_type": "detail_open", "occurred_at": "2026-01-01T01:00:00Z"},
            {"id": 12, "event_key": "evt-source-102", "run_id": None, "candidate_id": 102, "event_type": "source_open", "occurred_at": "2026-01-01T02:00:00Z"},
            {"id": 13, "event_key": "evt-search-103", "run_id": "run-1", "candidate_id": 103, "event_type": "librarr_search", "occurred_at": "2026-01-01T03:00:00Z"},
            # Inspected then explicitly rejected -> explicit rejection wins in interest
            {"id": 14, "event_key": "evt-detail-104", "run_id": "run-1", "candidate_id": 104, "event_type": "detail_open", "occurred_at": "2026-01-01T04:00:00Z"},
            {"id": 15, "event_key": "feedback:1", "run_id": "run-1", "candidate_id": 104, "event_type": "reject", "occurred_at": "2026-01-01T05:00:00Z"},
            # Saved without card inspection -> excluded from interest, unacted 106 stays censored
            {"id": 16, "event_key": "feedback:2", "run_id": "run-1", "candidate_id": 105, "event_type": "save", "occurred_at": "2026-01-01T06:00:00Z"},
        ],
    }
    rows = load_rows(corpus)
    by_cand = {item["candidate_id"]: item for item in rows}
    assert by_cand[101]["label_kind"] == "detail_open"
    assert by_cand[101]["label"] == 1.0
    assert by_cand[102]["label_kind"] == "source_open"
    assert by_cand[102]["label"] == 1.0
    assert by_cand[103]["label_kind"] == "librarr_search"
    assert by_cand[103]["label"] == 1.0
    assert by_cand[104]["label_kind"] == "explicit_feedback"
    assert by_cand[104]["label"] == 0.0
    assert by_cand[106]["label"] is None

    diagnostics = signal_diagnostics(rows)
    interest = diagnostics["interest"]
    assert interest["labeled_impressions"] == 4
    assert interest["positive_impressions"] == 3
    assert interest["negative_impressions"] == 1
    assert interest["auc"] == pytest.approx(1.0)


def test_completion_facet_scores_all_rated_and_unrated_reads_positive_and_rejections_negative():
    assert evaluation._read_label_from_value(0.0) == (0.75, "completed_unrated", 0.4)
    assert evaluation._read_label_from_value(-1.0) == (0.75, "completed_unrated", 0.4)
    assert evaluation._read_label_from_value(float("nan")) == (0.75, "completed_unrated", 0.4)
    assert evaluation._read_label_from_value(0.25) == (0.0, "rating_negative", 1.0)
    assert set(evaluation.FACET_SIGNAL_KINDS) == {
        "interest",
        "shortlist_intent",
        "completion",
        "enjoyment",
    }
    corpus = {
        "recommendation_runs": [{"id": "run-1", "created_at": "2026-01-01T00:00:00Z"}],
        "recommendation_impressions": [
            {"id": 1, "run_id": "run-1", "candidate_id": 1, "rank": 1, "score": 99.0, "propensity": 1.0},
            {"id": 2, "run_id": "run-1", "candidate_id": 2, "rank": 2, "score": 95.0, "propensity": 1.0},
            {"id": 3, "run_id": "run-1", "candidate_id": 3, "rank": 3, "score": 90.0, "propensity": 1.0},
            {"id": 4, "run_id": "run-1", "candidate_id": 4, "rank": 4, "score": 85.0, "propensity": 1.0},
            {"id": 5, "run_id": "run-1", "candidate_id": 5, "rank": 5, "score": 70.0, "propensity": 1.0},
            {"id": 6, "run_id": "run-1", "candidate_id": 6, "rank": 6, "score": 60.0, "propensity": 1.0},
            {"id": 7, "run_id": "run-1", "candidate_id": 7, "rank": 7, "score": 50.0, "propensity": 1.0},
        ],
        "recommendation_outcomes": [
            {"impression_id": 1, "label": 1.0, "confidence": 1.0, "label_kind": "rating_positive", "attributed_at": "2026-01-02T00:00:00Z"},
            {"impression_id": 2, "label": 0.5, "confidence": 0.25, "label_kind": "rating_neutral", "attributed_at": "2026-01-02T00:00:00Z"},
            {"impression_id": 3, "label": 0.0, "confidence": 1.0, "label_kind": "rating_negative", "attributed_at": "2026-01-02T00:00:00Z"},
            {"impression_id": 4, "label": 0.75, "confidence": 0.4, "label_kind": "completed_unrated", "attributed_at": "2026-01-02T00:00:00Z"},
            {"impression_id": 5, "label": 0.0, "confidence": 0.8, "label_kind": "explicit_feedback", "attributed_at": "2026-01-02T00:00:00Z"},
            # Unread save and unacted impression must remain censored in completion
            {"impression_id": 6, "label": 1.0, "confidence": 0.8, "label_kind": "explicit_feedback", "attributed_at": "2026-01-02T00:00:00Z"},
        ],
    }
    rows = load_rows(corpus)
    completion_rows = evaluation._facet_rows(rows, "completion")
    assert [item["impression_id"] for item in completion_rows] == [1, 2, 3, 4, 5]
    assert [item["label"] for item in completion_rows] == [1.0, 1.0, 1.0, 1.0, 0.0]

    diagnostics = signal_diagnostics(rows)
    completion = diagnostics["completion"]
    assert completion["labeled_impressions"] == 5
    assert completion["positive_impressions"] == 4
    assert completion["negative_impressions"] == 1
    assert completion["auc"] == pytest.approx(1.0)


def test_select_primary_outcome_prefers_newer_decision_within_equal_priority_tier():
    selected_reject = evaluation._select_primary_outcome(
        [
            {
                "label": 1.0,
                "confidence": 0.8,
                "label_kind": "explicit_feedback",
                "attributed_at": "2026-01-01T10:00:00Z",
            },
            {
                "label": 0.0,
                "confidence": 0.5,
                "label_kind": "explicit_feedback",
                "attributed_at": "2026-01-02T10:00:00Z",
            },
        ]
    )
    assert selected_reject is not None
    assert selected_reject["label"] == 0.0

    selected_save = evaluation._select_primary_outcome(
        [
            {
                "label": 0.0,
                "confidence": 0.8,
                "label_kind": "reject",
                "attributed_at": "2026-01-01T10:00:00Z",
            },
            {
                "label": 1.0,
                "confidence": 0.5,
                "label_kind": "save",
                "attributed_at": "2026-01-02T10:00:00Z",
            },
        ]
    )
    assert selected_save is not None
    assert selected_save["label"] == 1.0


def test_cutoff_event_log_reconstruction_preserves_precutoff_saves_and_unrated_reads():
    corpus = {
        "recommendation_runs": [
            {"id": f"run-{day}", "created_at": f"2026-01-0{day}T00:00:00Z"}
            for day in range(1, 6)
        ],
        "recommendation_impressions": [
            # Train runs (run-1..run-3, cutoff = 2026-01-04T00:00:00Z)
            {"id": 11, "run_id": "run-1", "candidate_id": 101, "rank": 1, "score": 98.0, "propensity": 1.0, "presented_at": "2026-01-01T00:00:00Z"},
            {"id": 12, "run_id": "run-1", "candidate_id": 102, "rank": 2, "score": 94.0, "propensity": 1.0, "presented_at": "2026-01-01T00:00:00Z"},
            {"id": 13, "run_id": "run-1", "candidate_id": 103, "rank": 3, "score": 88.0, "propensity": 1.0, "presented_at": "2026-01-01T00:00:00Z"},
            {"id": 14, "run_id": "run-1", "candidate_id": 104, "rank": 4, "score": 70.0, "propensity": 1.0, "presented_at": "2026-01-01T00:00:00Z"},
            {"id": 21, "run_id": "run-2", "candidate_id": 201, "rank": 1, "score": 92.0, "propensity": 1.0, "presented_at": "2026-01-02T00:00:00Z"},
            {"id": 31, "run_id": "run-3", "candidate_id": 301, "rank": 1, "score": 91.0, "propensity": 1.0, "presented_at": "2026-01-03T00:00:00Z"},
            # Validation run (run-4, cutoff = 2026-01-05T00:00:00Z)
            {"id": 41, "run_id": "run-4", "candidate_id": 401, "rank": 1, "score": 96.0, "propensity": 1.0, "presented_at": "2026-01-04T00:00:00Z"},
            {"id": 42, "run_id": "run-4", "candidate_id": 402, "rank": 2, "score": 72.0, "propensity": 1.0, "presented_at": "2026-01-04T00:00:00Z"},
            # Test run (run-5, cutoff = None)
            {"id": 51, "run_id": "run-5", "candidate_id": 501, "rank": 1, "score": 97.0, "propensity": 1.0, "presented_at": "2026-01-05T00:00:00Z"},
            {"id": 52, "run_id": "run-5", "candidate_id": 502, "rank": 2, "score": 75.0, "propensity": 1.0, "presented_at": "2026-01-05T00:00:00Z"},
        ],
        # Current DB outcomes reflect post-cutoff test mutations (101 flipped to reject, 102 restored, 103 rated 2★)
        "recommendation_outcomes": [
            {"id": 1, "impression_id": 11, "event_id": 1002, "label": 0.0, "confidence": 0.5, "label_kind": "explicit_feedback", "attributed_at": "2026-01-06T00:00:00Z"},
            {"id": 2, "impression_id": 13, "event_id": 1005, "read_id": 7, "label": 0.0, "confidence": 1.0, "label_kind": "rating_negative", "attributed_at": "2026-01-06T02:00:00Z"},
            {"id": 3, "impression_id": 14, "event_id": 1007, "label": 0.0, "confidence": 0.8, "label_kind": "explicit_feedback", "attributed_at": "2026-01-02T06:00:00Z"},
            {"id": 4, "impression_id": 41, "event_id": 1008, "label": 1.0, "confidence": 1.0, "label_kind": "rating_positive", "attributed_at": "2026-01-04T12:00:00Z"},
            {"id": 5, "impression_id": 42, "event_id": 1009, "label": 0.5, "confidence": 0.25, "label_kind": "rating_neutral", "attributed_at": "2026-01-04T13:00:00Z"},
            {"id": 6, "impression_id": 51, "event_id": 1010, "label": 1.0, "confidence": 1.0, "label_kind": "rating_positive", "attributed_at": "2026-01-05T12:00:00Z"},
            {"id": 7, "impression_id": 52, "event_id": 1011, "label": 0.5, "confidence": 0.25, "label_kind": "rating_neutral", "attributed_at": "2026-01-05T13:00:00Z"},
        ],
        "recommendation_events": [
            # Candidate 101: saved in train, flipped to reject from Shortlist in test
            {"id": 1001, "event_key": "feedback:1", "run_id": "run-1", "candidate_id": 101, "event_type": "save", "occurred_at": "2026-01-02T01:00:00Z"},
            {"id": 1002, "event_key": "feedback:2", "run_id": None, "candidate_id": 101, "event_type": "reject", "occurred_at": "2026-01-06T00:00:00Z"},
            # Candidate 102: saved in train, restored from Shortlist in test
            {"id": 1003, "event_key": "feedback:3", "run_id": "run-1", "candidate_id": 102, "event_type": "save", "occurred_at": "2026-01-02T02:00:00Z"},
            {"id": 1004, "event_key": "feedback:4", "run_id": None, "candidate_id": 102, "event_type": "restore", "occurred_at": "2026-01-06T01:00:00Z"},
            # Candidate 103: completed unrated in train, rated 2★ in test
            {"id": 1005, "event_key": "read:00000007", "run_id": "run-1", "candidate_id": 103, "event_type": "read", "value": 2.0, "occurred_at": "2026-01-02T05:00:00Z"},
            {
                "id": 1006,
                "event_key": "read:00000007:rating:00000001",
                "run_id": "run-1",
                "candidate_id": 103,
                "event_type": "read_rating_edit",
                "value": 2.0,
                "occurred_at": "2026-01-06T02:00:00Z",
                "metadata": json.dumps({"previous_value": None, "read_event_id": 1005, "read_id": 7}),
            },
            # Candidate 104: rejected in train
            {"id": 1007, "event_key": "feedback:5", "run_id": "run-1", "candidate_id": 104, "event_type": "reject", "occurred_at": "2026-01-02T06:00:00Z"},
            # Validation and test reads
            {"id": 1008, "event_key": "read:00000008", "run_id": "run-4", "candidate_id": 401, "event_type": "read", "value": 5.0, "occurred_at": "2026-01-04T12:00:00Z"},
            {"id": 1009, "event_key": "read:00000009", "run_id": "run-4", "candidate_id": 402, "event_type": "read", "value": 3.0, "occurred_at": "2026-01-04T13:00:00Z"},
            {"id": 1010, "event_key": "read:00000010", "run_id": "run-5", "candidate_id": 501, "event_type": "read", "value": 5.0, "occurred_at": "2026-01-05T12:00:00Z"},
            {"id": 1011, "event_key": "read:00000011", "run_id": "run-5", "candidate_id": 502, "event_type": "read", "value": 3.0, "occurred_at": "2026-01-05T13:00:00Z"},
        ],
    }
    rows = load_rows(corpus)
    by_sample = {item["candidate_id"]: item for item in rows}
    assert by_sample[101]["label"] == 0.0
    assert by_sample[102]["label"] is None
    assert by_sample[103]["label_kind"] == "rating_negative"

    splits = temporal_split(rows)
    by_train = {item["candidate_id"]: item for item in splits["train"]}
    assert by_train[101]["label"] == 1.0
    assert by_train[101]["label_kind"] == "explicit_feedback"
    assert by_train[102]["label"] == 1.0
    assert by_train[102]["label_kind"] == "explicit_feedback"
    assert by_train[103]["label"] == 0.75
    assert by_train[103]["label_kind"] == "completed_unrated"

    report = build_report(rows, bootstrap_iterations=0)
    assert set(report["sample"]["facets"]) == {
        "interest",
        "shortlist_intent",
        "completion",
        "enjoyment",
    }
    for split_name in ("train", "validation", "test"):
        split = report["splits"][split_name]
        assert set(split["facets"]) == {
            "interest",
            "shortlist_intent",
            "completion",
            "enjoyment",
        }
        assert (
            split["facets"]["enjoyment"]["precision_at_20"]
            == split["signal_diagnostics"]["explicit_ratings"]["precision_at_20"]
        )
        assert (
            split["facets"]["enjoyment"]["grade_concordance"]
            == split["signal_diagnostics"]["explicit_ratings"]["grade_concordance"]
        )

    assert report["splits"]["train"]["facets"]["shortlist_intent"]["positive_impressions"] == 2
    assert report["splits"]["train"]["facets"]["shortlist_intent"]["negative_impressions"] == 1
    assert report["splits"]["train"]["facets"]["completion"]["positive_impressions"] == 1
    assert report["splits"]["train"]["facets"]["enjoyment"]["labeled_impressions"] == 0
    assert (
        report["enjoyment"]["precision_at_20"]
        == report["signal_diagnostics"]["explicit_ratings"]["precision_at_20"]
    )
    assert (
        report["enjoyment"]["grade_concordance"]
        == report["signal_diagnostics"]["explicit_ratings"]["grade_concordance"]
    )


def test_replay_cutoff_before_and_after_undo_reconciles_reversal_semantics():
    corpus = {
        "recommendation_runs": [
            {"id": f"run-{day}", "created_at": f"2026-01-0{day}T00:00:00Z"}
            for day in range(1, 6)
        ],
        "recommendation_impressions": [
            {"id": 101, "run_id": "run-1", "candidate_id": 1001, "rank": 1, "score": 98.0, "propensity": 1.0, "presented_at": "2026-01-01T00:00:00Z"},
            {"id": 102, "run_id": "run-1", "candidate_id": 1002, "rank": 2, "score": 95.0, "propensity": 1.0, "presented_at": "2026-01-01T00:00:00Z"},
            {"id": 103, "run_id": "run-1", "candidate_id": 1003, "rank": 3, "score": 92.0, "propensity": 1.0, "presented_at": "2026-01-01T00:00:00Z"},
            {"id": 104, "run_id": "run-1", "candidate_id": 1004, "rank": 4, "score": 89.0, "propensity": 1.0, "presented_at": "2026-01-01T00:00:00Z"},
            {"id": 105, "run_id": "run-1", "candidate_id": 1005, "rank": 5, "score": 84.0, "propensity": 1.0, "presented_at": "2026-01-01T00:00:00Z"},
            {"id": 106, "run_id": "run-1", "candidate_id": 1006, "rank": 6, "score": 80.0, "propensity": 1.0, "presented_at": "2026-01-01T00:00:00Z"},
            {"id": 107, "run_id": "run-1", "candidate_id": 1007, "rank": 7, "score": 76.0, "propensity": 1.0, "presented_at": "2026-01-01T00:00:00Z"},
            {"id": 201, "run_id": "run-2", "candidate_id": 2001, "rank": 1, "score": 90.0, "propensity": 1.0, "presented_at": "2026-01-02T00:00:00Z"},
            {"id": 301, "run_id": "run-3", "candidate_id": 3001, "rank": 1, "score": 91.0, "propensity": 1.0, "presented_at": "2026-01-03T00:00:00Z"},
            {"id": 401, "run_id": "run-4", "candidate_id": 4001, "rank": 1, "score": 93.0, "propensity": 1.0, "presented_at": "2026-01-04T00:00:00Z"},
            {"id": 501, "run_id": "run-5", "candidate_id": 5001, "rank": 1, "score": 94.0, "propensity": 1.0, "presented_at": "2026-01-05T00:00:00Z"},
        ],
        # Live outcomes after all undos have settled (e.g. undone feedback:1 deleted, imported outcome preserved)
        "recommendation_outcomes": [
            {"id": 1, "impression_id": 104, "event_id": 40, "label": 1.0, "confidence": 0.7, "label_kind": "librarr_import", "attributed_at": "2026-01-01T12:00:00Z"},
        ],
        "feedback": [
            # 1001: save at Jan 2 01:00, undone at Jan 4 00:00 (exact train/validation boundary)
            {"id": 1, "candidate_id": 1001, "action": "save", "previous_status": "recommended", "created_at": "2026-01-02T01:00:00Z", "undone_at": "2026-01-04 00:00:00"},
            # 1002: save (d=2) -> reject (d=3) -> undo d=3 at Jan 4 12:00
            {"id": 2, "candidate_id": 1002, "action": "save", "previous_status": "recommended", "created_at": "2026-01-02T02:00:00Z", "undone_at": None},
            {"id": 3, "candidate_id": 1002, "action": "reject", "previous_status": "saved", "created_at": "2026-01-03T02:00:00Z", "undone_at": "2026-01-04 12:00:00"},
            # 1003: stacked decisions: save (d=4) -> restore (d=5, undone at Jan 3 12:00) -> reject (d=6, undone at Jan 5 12:00)
            {"id": 4, "candidate_id": 1003, "action": "save", "previous_status": "recommended", "created_at": "2026-01-01T06:00:00Z", "undone_at": None},
            {"id": 5, "candidate_id": 1003, "action": "restore", "previous_status": "saved", "created_at": "2026-01-02T06:00:00Z", "undone_at": "2026-01-03 12:00:00"},
            {"id": 6, "candidate_id": 1003, "action": "reject", "previous_status": "saved", "created_at": "2026-01-04T06:00:00Z", "undone_at": "2026-01-05 12:00:00"},
            # 1004: librarr_import -> reject (d=7, undone at Jan 4 08:00)
            {"id": 7, "candidate_id": 1004, "action": "reject", "previous_status": "imported", "created_at": "2026-01-02T08:00:00Z", "undone_at": "2026-01-04 08:00:00"},
            # 1005: legacy feedback-table-only row (no recommendation_events entry), undone at Jan 4 15:00
            {"id": 8, "candidate_id": 1005, "action": "reject", "previous_status": "recommended", "created_at": "2026-01-02T10:00:00Z", "undone_at": "2026-01-04T15:00:00Z"},
            # 1006: legacy pre-telemetry saved candidate -> reject (d=9) -> undo d=9 (fallback save) -> restore (d=10)
            {"id": 9, "candidate_id": 1006, "action": "reject", "previous_status": "saved", "created_at": "2026-01-02T04:00:00Z", "undone_at": "2026-01-03T04:00:00Z"},
            {"id": 10, "candidate_id": 1006, "action": "restore", "previous_status": "saved", "created_at": "2026-01-05T04:00:00Z", "undone_at": None},
            # 1007: corrupt undone_at timestamp must fail closed under dated cutoffs
            {"id": 11, "candidate_id": 1007, "action": "save", "previous_status": "recommended", "created_at": "2026-01-02T05:00:00Z", "undone_at": "not-a-timestamp"},
        ],
        "recommendation_events": [
            {"id": 10, "event_key": "feedback:1", "run_id": "run-1", "candidate_id": 1001, "event_type": "save", "source": "ui", "occurred_at": "2026-01-02T01:00:00Z"},
            {"id": 11, "event_key": "undo-feedback:1", "run_id": None, "candidate_id": 1001, "event_type": "restore", "source": "ui_undo", "occurred_at": "2026-01-04T00:00:00Z"},
            {"id": 20, "event_key": "feedback:2", "run_id": "run-1", "candidate_id": 1002, "event_type": "save", "source": "ui", "occurred_at": "2026-01-02T02:00:00Z"},
            {"id": 21, "event_key": "feedback:3", "run_id": None, "candidate_id": 1002, "event_type": "reject", "source": "ui", "occurred_at": "2026-01-03T02:00:00Z"},
            {"id": 22, "event_key": "undo-feedback:3", "run_id": None, "candidate_id": 1002, "event_type": "save", "source": "ui_undo", "occurred_at": "2026-01-04T12:00:00Z"},
            {"id": 30, "event_key": "feedback:4", "run_id": "run-1", "candidate_id": 1003, "event_type": "save", "source": "ui", "occurred_at": "2026-01-01T06:00:00Z"},
            {"id": 31, "event_key": "feedback:5", "run_id": None, "candidate_id": 1003, "event_type": "restore", "source": "ui", "occurred_at": "2026-01-02T06:00:00Z"},
            {"id": 32, "event_key": "undo-feedback:5", "run_id": "run-1", "candidate_id": 1003, "event_type": "save", "source": "ui_undo", "occurred_at": "2026-01-03T12:00:00Z"},
            {"id": 33, "event_key": "feedback:6", "run_id": None, "candidate_id": 1003, "event_type": "reject", "source": "ui", "occurred_at": "2026-01-04T06:00:00Z"},
            {"id": 34, "event_key": "undo-feedback:6", "run_id": "run-1", "candidate_id": 1003, "event_type": "save", "source": "ui_undo", "occurred_at": "2026-01-05T12:00:00Z"},
            {"id": 40, "event_key": "librarr-import:1004", "run_id": "run-1", "candidate_id": 1004, "event_type": "librarr_import", "source": "librarr", "occurred_at": "2026-01-01T12:00:00Z"},
            {"id": 41, "event_key": "feedback:7", "run_id": None, "candidate_id": 1004, "event_type": "reject", "source": "ui", "occurred_at": "2026-01-02T08:00:00Z"},
            {"id": 42, "event_key": "undo-feedback:7", "run_id": "run-1", "candidate_id": 1004, "event_type": "librarr_import", "source": "ui_undo", "occurred_at": "2026-01-04T08:00:00Z"},
            {"id": 60, "event_key": "feedback:9", "run_id": None, "candidate_id": 1006, "event_type": "reject", "source": "ui", "occurred_at": "2026-01-02T04:00:00Z"},
            {"id": 61, "event_key": "undo-feedback:9", "run_id": "run-1", "candidate_id": 1006, "event_type": "save", "source": "ui_undo", "occurred_at": "2026-01-03T04:00:00Z"},
            {"id": 62, "event_key": "feedback:10", "run_id": None, "candidate_id": 1006, "event_type": "restore", "source": "ui", "occurred_at": "2026-01-05T04:00:00Z"},
            {"id": 70, "event_key": "feedback:11", "run_id": "run-1", "candidate_id": 1007, "event_type": "save", "source": "ui", "occurred_at": "2026-01-02T05:00:00Z"},
        ],
    }

    with pytest.raises(ValueError, match="Invalid cutoff"):
        load_rows(corpus, cutoff="invalid-cutoff")

    # 1. Early cutoff (2026-01-02T12:00:00Z): before d=3 (reject on 1002), during d=5 (restore on 1003), during d=7 (reject on 1004), before undo on 1001/1005/1006
    early = {r["candidate_id"]: r for r in load_rows(corpus, cutoff="2026-01-02T12:00:00Z")}
    assert set(early) == {1001, 1002, 1003, 1004, 1005, 1006, 1007, 2001}
    assert early[1001]["label"] == 1.0
    assert early[1001]["confidence"] == 0.8
    assert early[1002]["label"] == 1.0
    assert early[1002]["confidence"] == 0.8
    assert early[1003]["label"] is None  # restore d=5 not undone yet
    assert early[1004]["label"] == 0.0  # reject d=7 supersedes earlier librarr_import
    assert early[1005]["label"] == 0.0  # legacy feedback row active before undo
    assert early[1006]["label"] == 0.0  # reject d=9 active before undo
    assert early[1007]["label"] is None  # corrupt undone_at fails closed

    # 2. Train split cutoff (2026-01-04T00:00:00Z):
    # - 1001 undo is at exact 2026-01-04T00:00:00Z -> still active in train (< cutoff)
    # - 1002 reject d=3 active (undo is at Jan 4 12:00)
    # - 1003 restore d=5 was undone at Jan 3 12:00 -> reverts to original save d=4 (T1 = Jan 1 06:00)
    # - 1004 reject d=7 still active (undo is at Jan 4 08:00)
    # - 1005 legacy reject still active (undo is at Jan 4 15:00)
    # - 1006 reject d=9 undone at Jan 3 04:00 -> fallback undo-feedback:9 save active before Jan 5 restore
    all_rows = load_rows(corpus)
    splits = temporal_split(all_rows)
    by_train = {r["candidate_id"]: r for r in splits["train"]}
    assert by_train[1001]["label"] == 1.0
    assert by_train[1001]["confidence"] == 0.8
    assert by_train[1001]["attributed_at"] == "2026-01-02T01:00:00Z"
    assert by_train[1002]["label"] == 0.0
    assert by_train[1002]["confidence"] == 0.5
    assert by_train[1003]["label"] == 1.0
    assert by_train[1003]["confidence"] == 0.8
    assert by_train[1003]["attributed_at"] == "2026-01-01T06:00:00Z"
    assert by_train[1004]["label"] == 0.0
    assert by_train[1005]["label"] == 0.0
    assert by_train[1006]["label"] == 1.0
    assert by_train[1007]["label"] is None

    # 3. Mid-validation cutoff (2026-01-05T00:00:00Z):
    # - 1001 undo (Jan 4 00:00 < Jan 5) has occurred -> censored None
    # - 1002 reject d=3 undone (Jan 4 12:00 < Jan 5) -> restores d=2 save with original 0.8 confidence & Jan 2 timestamp
    # - 1003 reject d=6 active (Jan 4 06:00 < Jan 5 <= Jan 5 12:00 undo) -> 0.0
    # - 1004 reject d=7 undone (Jan 4 08:00 < Jan 5) -> preserves single 0.7 librarr_import at Jan 1 12:00
    # - 1005 legacy reject undone (Jan 4 15:00 < Jan 5) -> censored None
    mid = {r["candidate_id"]: r for r in load_rows(corpus, cutoff="2026-01-05T00:00:00Z")}
    assert mid[1001]["label"] is None
    assert mid[1001]["observed_outcomes"] == []
    assert mid[1002]["label"] == 1.0
    assert mid[1002]["confidence"] == 0.8
    assert mid[1002]["attributed_at"] == "2026-01-02T02:00:00Z"
    assert mid[1003]["label"] == 0.0
    assert mid[1004]["label"] == 1.0
    assert mid[1004]["label_kind"] == "librarr_import"
    assert mid[1004]["confidence"] == 0.7
    assert mid[1004]["attributed_at"] == "2026-01-01T12:00:00Z"
    assert len(mid[1004]["observed_outcomes"]) == 1
    assert mid[1005]["label"] is None
    assert mid[1006]["label"] == 1.0

    # 4. Final state after all undos and restores (cutoff=None):
    final = {r["candidate_id"]: r for r in all_rows}
    assert final[1001]["label"] is None
    assert final[1002]["label"] == 1.0
    assert final[1002]["confidence"] == 0.8
    assert final[1002]["attributed_at"] == "2026-01-02T02:00:00Z"
    assert final[1003]["label"] == 1.0
    assert final[1003]["confidence"] == 0.8
    assert final[1003]["attributed_at"] == "2026-01-01T06:00:00Z"
    assert final[1004]["label"] == 1.0
    assert final[1004]["label_kind"] == "librarr_import"
    assert final[1004]["confidence"] == 0.7
    assert len(final[1004]["observed_outcomes"]) == 1
    assert final[1005]["label"] is None
    assert final[1006]["label"] is None  # fallback save cleared by later restore d=10
    assert final[1007]["label"] is None


def test_reading_attribution_reconciles_with_409_and_rejects_same_day_historical_reads():
    from afterword_engine.identity import read_metadata_identity_hash

    work_read = {
        "id": 5,
        "title": "The Shadow of the Torturer",
        "author": "Gene Wolfe",
        "isbn": "9780671540661",
        "rating": 5.0,
        "read_at": "2026-01-08",
        "source": "goodreads_csv",
        "created_at": "2026-01-10T00:00:00Z",
    }

    corpus = {
        "recommendation_runs": [
            {"id": "run-1", "created_at": "2026-01-01T10:00:00Z"},
            {"id": "run-2", "created_at": "2026-01-02T10:00:00Z"},
            {"id": "run-3", "created_at": "2026-01-05T09:00:00Z"},
        ],
        "candidates": [
            # 1. Candidate with NO impressions
            {"id": 10, "title": "Unserved Overlap", "author": "Ursula K. Le Guin", "status": "rejected", "score": 88.0},
            # 2. Punctuation + subtitle variant with multiple impressions (COALESCE(visible_at, presented_at))
            {"id": 20, "title": "The Fifth Season: A Novel", "author": "N.K. Jemisin", "status": "read", "score": 95.0},
            # 3. Co-author match via reads.additional_authors
            {"id": 30, "title": "Good Omens", "author": "Neil Gaiman", "status": "rejected", "score": 91.0},
            # 4. Verified work_id match via read_metadata (non-quarantine candidate_quality vs quarantined 41)
            {"id": 40, "title": "L'Ombre du bourreau", "author": "Gene Wolfe", "status": "recommended", "score": 90.0},
            {"id": 41, "title": "Quarantined Clone", "author": "Other", "status": "recommended", "score": 99.0},
            # 5. Historical read with ONLY later exposures
            {"id": 50, "title": "Read Years Ago", "author": "Octavia E. Butler", "status": "recommended", "score": 85.0},
            # 6. Same-day historical reads with NO defensible exposure:
            # 6a: Same-day Goodreads CSV date == presented_at date (even with stale outcome & run_id)
            {"id": 60, "title": "Same Day Goodreads", "author": "Susanna Clarke", "status": "read", "score": 84.0},
            # 6b: Pre-midnight presented_at, same-day visible_at == StoryGraph slash date
            {"id": 61, "title": "Same Day Visible", "author": "Ted Chiang", "status": "read", "score": 83.0},
            # 6c: Undated manual_history & goodreads_csv imported later on the same day as exposure
            {"id": 62, "title": "Undated Manual History", "author": "Kazuo Ishiguro", "status": "read", "score": 82.0},
            {"id": 63, "title": "Undated Goodreads Import", "author": " Liu Cixin", "status": "read", "score": 81.0},
            # 6d: Historical triage ("Already read") logged on the same day after exposure
            {"id": 64, "title": "Historical Triage Card", "author": "Ann Leckie", "status": "read", "score": 80.0},
            # 7. Candidate with BOTH an earlier defensible exposure (run-1) and a same-day exposure (run-3)
            {"id": 70, "title": "Earlier And Same Day", "author": "Adrian Tchaikovsky", "status": "read", "score": 87.0},
        ],
        "candidate_quality": [
            {"candidate_id": 20, "quality_status": "accepted"},
            {"candidate_id": 30, "quality_status": "rejected"},
            {"candidate_id": 40, "quality_status": "accepted", "work_id": "/works/OL14872900W", "provider": "openlibrary", "provider_id": "/works/OL14872900W"},
            {"candidate_id": 41, "quality_status": "quarantine", "work_id": "/works/OL14872900W", "provider": "openlibrary", "provider_id": "/works/OL14872900W"},
        ],
        "recommendation_impressions": [
            # Candidate 20: run-1 visible_at (Jan 3 18:00) is newer than run-2 presented_at (Jan 2 10:00)
            {"id": 201, "run_id": "run-1", "candidate_id": 20, "rank": 1, "score": 95.0, "propensity": 1.0, "presented_at": "2026-01-01T10:00:00Z", "visible_at": "2026-01-03T18:00:00Z"},
            {"id": 202, "run_id": "run-2", "candidate_id": 20, "rank": 1, "score": 89.0, "propensity": 1.0, "presented_at": "2026-01-02T10:00:00Z", "visible_at": None},
            # Candidate 30, 40, 41
            {"id": 301, "run_id": "run-1", "candidate_id": 30, "rank": 2, "score": 91.0, "propensity": 1.0, "presented_at": "2026-01-01T10:00:00Z"},
            {"id": 401, "run_id": "run-2", "candidate_id": 40, "rank": 2, "score": 90.0, "propensity": 1.0, "presented_at": "2026-01-02T10:00:00Z"},
            {"id": 411, "run_id": "run-3", "candidate_id": 41, "rank": 1, "score": 99.0, "propensity": 1.0, "presented_at": "2026-01-05T09:00:00Z"},
            # Candidate 50: exposed on Jan 5, read was Jan 1 (only later exposures)
            {"id": 501, "run_id": "run-3", "candidate_id": 50, "rank": 2, "score": 85.0, "propensity": 1.0, "presented_at": "2026-01-05T09:00:00Z"},
            # Same-day historical read impressions on 2026-01-05
            {"id": 601, "run_id": "run-3", "candidate_id": 60, "rank": 3, "score": 84.0, "propensity": 1.0, "presented_at": "2026-01-05T00:00:00Z"},
            {"id": 611, "run_id": "run-3", "candidate_id": 61, "rank": 4, "score": 83.0, "propensity": 1.0, "presented_at": "2026-01-04T23:55:00Z", "visible_at": "2026-01-05T08:00:00Z"},
            {"id": 621, "run_id": "run-3", "candidate_id": 62, "rank": 5, "score": 82.0, "propensity": 1.0, "presented_at": "2026-01-05T09:00:00Z"},
            {"id": 631, "run_id": "run-3", "candidate_id": 63, "rank": 6, "score": 81.0, "propensity": 1.0, "presented_at": "2026-01-05T09:00:00Z"},
            {"id": 641, "run_id": "run-3", "candidate_id": 64, "rank": 7, "score": 80.0, "propensity": 1.0, "presented_at": "2026-01-05T09:00:00Z"},
            # Candidate 70: exposed on Jan 1 (imp 701) AND on Jan 5 (imp 702)
            {"id": 701, "run_id": "run-1", "candidate_id": 70, "rank": 3, "score": 87.0, "propensity": 1.0, "presented_at": "2026-01-01T10:00:00Z"},
            {"id": 702, "run_id": "run-3", "candidate_id": 70, "rank": 8, "score": 86.0, "propensity": 1.0, "presented_at": "2026-01-05T09:00:00Z"},
        ],
        "reads": [
            {"id": 1, "title": "Unserved Overlap", "author": "Ursula K. Le Guin", "rating": 5.0, "read_at": "2026-01-08", "source": "goodreads_csv", "created_at": "2026-01-10T00:00:00Z"},
            {"id": 2, "title": "The Fifth Season", "author": "N. K. Jemisin", "rating": 5.0, "read_at": "2026-01-06", "source": "manual", "created_at": "2026-01-06T12:00:00Z"},
            {"id": 3, "title": "Good Omens: A Novel", "author": "Terry Pratchett", "additional_authors": "Neil Gaiman", "rating": 4.0, "read_at": "2026-01-06", "source": "goodreads_csv", "created_at": "2026-01-10T00:00:00Z"},
            work_read,
            {"id": 6, "title": "Read Years Ago", "author": "Octavia E. Butler", "rating": 5.0, "read_at": "2026-01-01", "source": "goodreads_csv", "created_at": "2026-01-06T00:00:00Z"},
            {"id": 7, "title": "Same Day Goodreads", "author": "Susanna Clarke", "rating": 5.0, "read_at": "2026-01-05", "source": "goodreads_csv", "created_at": "2026-01-05T18:00:00Z"},
            {"id": 8, "title": "Same Day Visible", "author": "Ted Chiang", "rating": 4.5, "read_at": "2026/01/05", "source": "storygraph_csv", "created_at": "2026-01-05T18:00:00Z"},
            {"id": 9, "title": "Undated Manual History", "author": "Kazuo Ishiguro", "rating": 4.0, "read_at": None, "source": "manual_history", "created_at": "2026-01-05T15:00:00Z"},
            {"id": 10, "title": "Undated Goodreads Import", "author": "Liu Cixin", "rating": 5.0, "read_at": "", "source": "goodreads_csv", "created_at": "2026-01-05T15:00:00Z"},
            {"id": 11, "title": "Historical Triage Card", "author": "Ann Leckie", "rating": 5.0, "read_at": "2026-01-05", "source": "manual_history", "created_at": "2026-01-05T16:00:00Z"},
            {"id": 12, "title": "Earlier And Same Day", "author": "Adrian Tchaikovsky", "rating": 5.0, "read_at": "2026-01-05", "source": "goodreads_csv", "created_at": "2026-01-05T19:00:00Z"},
        ],
        "read_metadata": [
            {
                "read_id": 5,
                "verified_work_id": "/works/OL14872900W",
                "identity_provider": "openlibrary",
                "identity_provider_id": "/works/OL14872900W",
                "identity_hash": read_metadata_identity_hash(work_read),
            }
        ],
        # Include stale/erroneous links on same-day historical reads to verify evaluation rejects them
        "recommendation_outcomes": [
            {"id": 900, "impression_id": 601, "event_id": 800, "read_id": 7, "label": 1.0, "confidence": 1.0, "label_kind": "rating_positive", "attributed_at": "2026-01-05T18:00:00Z"},
        ],
        "recommendation_events": [
            {"id": 800, "event_key": "read:00000007", "run_id": "run-3", "candidate_id": 60, "event_type": "read", "value": 5.0, "source": "read_import", "occurred_at": "2026-01-05", "metadata": json.dumps({"read_source": "goodreads_csv", "time_precision": "day"})},
            {"id": 801, "event_key": "manual-read:64:00000011", "run_id": None, "candidate_id": 64, "event_type": "read", "value": 5.0, "source": "manual_read", "occurred_at": "2026-01-05T16:00:00Z", "metadata": json.dumps({"read_source": "manual_history", "time_precision": "day", "historical": True})},
        ],
    }

    rows = load_rows(corpus)
    by_imp = {r["impression_id"]: r for r in rows}

    # Candidate 10 has no impressions -> absent from impression rows
    assert all(r["candidate_id"] != 10 for r in rows)

    # Candidate 20 attributes to imp 201 (newest COALESCE(visible_at, presented_at) = Jan 3 18:00), not imp 202
    assert by_imp[201]["label"] == 1.0
    assert by_imp[201]["label_kind"] == "rating_positive"
    assert by_imp[201]["attributed_at"] == "2026-01-06"
    assert by_imp[202]["label"] is None

    # Co-author (301) and verified read_metadata work_id (401) match asymmetrically; quarantined 411 stays None
    assert by_imp[301]["label"] == 1.0
    assert by_imp[301]["label_kind"] == "rating_positive"
    assert by_imp[401]["label"] == 1.0
    assert by_imp[401]["label_kind"] == "rating_positive"
    assert by_imp[411]["label"] is None

    # Historical read with only later exposure (501) and all same-day historical reads (601..641) stay censored
    for unattributable_imp in (501, 601, 611, 621, 631, 641):
        assert by_imp[unattributable_imp]["label"] is None, f"expected {unattributable_imp} to stay censored"
        assert by_imp[unattributable_imp]["observed_outcomes"] == []

    # Candidate 70 rejects same-day exposure 702 and attributes to earlier preceding exposure 701
    assert by_imp[702]["label"] is None
    assert by_imp[701]["label"] == 1.0
    assert by_imp[701]["label_kind"] == "rating_positive"
    assert by_imp[701]["attributed_at"] == "2026-01-05"

    # Before the Jan 5 read date (cutoff = 2026-01-05T00:00:00Z), 701 is also censored
    before_jan5 = {r["impression_id"]: r for r in load_rows(corpus, cutoff="2026-01-05T00:00:00Z")}
    assert before_jan5[701]["label"] is None


def test_sqlite_live_pipeline_replays_cutoffs_across_undo_rating_edits_and_same_day_historical_reads(
    tmp_path,
    monkeypatch,
):
    import csv
    import io
    import time
    from datetime import UTC, datetime
    from fastapi.testclient import TestClient
    from auth_helpers import authenticated_headers
    from afterword_engine.config import settings
    from afterword_engine.database import initialize, row, transaction
    from afterword_engine.ingestion import import_goodreads_csv
    from afterword_engine.learning import sync_read_rating_in_connection
    from afterword_engine.main import app, tracked_recommendations

    database = tmp_path / "eval_live.db"
    monkeypatch.setattr(settings, "db", str(database))
    initialize()

    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE is_default=1 LIMIT 1"
        ).fetchone()[0]
        for idx, (title, author) in enumerate(
            [
                ("Replay Undo Save Novel", "Author One"),
                ("Replay Flip Undo Novel", "Author Two"),
                ("Replay Read Edit Novel", "Author Three"),
                ("Replay Same Day Novel", "Author Four"),
                ("Replay Undated Triage Novel", "Author Five"),
            ]
        ):
            cid = con.execute(
                "INSERT INTO candidates(title,author,genres,score,status,source_id,normalized_key) "
                "VALUES(?,?,?,?,?,?,?)",
                (
                    title,
                    author,
                    json.dumps(["Literary fiction"]),
                    95 - idx,
                    "recommended",
                    source_id,
                    f"{title.casefold()}::{author.casefold()}",
                ),
            ).lastrowid
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',metadata_confidence=1 "
                "WHERE candidate_id=?",
                (cid,),
            )

    recommendations, run_id = tracked_recommendations()
    cand_undo_save = recommendations[0]
    cand_flip_undo = recommendations[1]
    cand_read_edit = recommendations[2]
    cand_same_day = recommendations[3]
    cand_undated_hist = recommendations[4]

    with transaction() as con:
        con.execute(
            "UPDATE recommendation_runs SET created_at='2026-01-01T10:00:00Z' WHERE id=?",
            (run_id,),
        )
        con.execute(
            "UPDATE recommendation_impressions "
            "SET presented_at='2026-01-01T10:00:00Z', visible_at='2026-01-01T10:05:00Z' "
            "WHERE run_id=?",
            (run_id,),
        )
        # Put cand_same_day and cand_undated_hist exposures on 2026-01-02
        con.execute(
            "UPDATE recommendation_impressions "
            "SET presented_at='2026-01-02T09:00:00Z', visible_at='2026-01-02T09:05:00Z' "
            "WHERE run_id=? AND candidate_id IN (?,?)",
            (run_id, cand_same_day["id"], cand_undated_hist["id"]),
        )

    # Import Goodreads CSV with:
    # - cand_read_edit completed unrated on 2026-01-03 (strictly after 2026-01-01 exposure)
    # - cand_same_day completed 5★ on 2026-01-02 (same calendar day as its 2026-01-02 exposure -> no defensible exposure)
    csv_buf = io.StringIO()
    writer = csv.writer(csv_buf)
    writer.writerow(["Title", "Author", "My Rating", "Date Read", "Exclusive Shelf"])
    writer.writerow([cand_read_edit["title"], cand_read_edit["author"], "0", "2026/01/03", "read"])
    writer.writerow([cand_same_day["title"], cand_same_day["author"], "5", "2026/01/02", "read"])
    assert import_goodreads_csv(csv_buf.getvalue().encode("utf-8")) == 2

    with TestClient(app, headers=authenticated_headers()) as client:
        # Undated historical triage ("Already read") on cand_undated_hist
        hist_resp = client.post(
            f"/api/recommendations/{cand_undated_hist['id']}/read",
            json={"historical": True, "rating": 5},
        )
        assert hist_resp.status_code == 200

        # Save cand_undo_save and cand_flip_undo
        save_1 = client.post(
            f"/api/recommendations/{cand_undo_save['id']}/feedback",
            json={"action": "save", "run_id": run_id},
        ).json()
        save_2 = client.post(
            f"/api/recommendations/{cand_flip_undo['id']}/feedback",
            json={"action": "save", "run_id": run_id},
        ).json()
        assert "decision_id" in save_1 and "decision_id" in save_2

        time.sleep(0.01)
        cutoff_after_saves = datetime.now(UTC).isoformat()
        time.sleep(0.01)

        # Flip cand_flip_undo to reject (unlinked, from Shortlist)
        reject_2 = client.post(
            f"/api/recommendations/{cand_flip_undo['id']}/feedback",
            json={"action": "reject"},
        ).json()
        assert "decision_id" in reject_2

        time.sleep(0.01)
        cutoff_before_undo_and_rating_edit = datetime.now(UTC).isoformat()
        time.sleep(0.01)

        # Undo save on cand_undo_save and undo reject on cand_flip_undo
        assert (
            client.post(
                f"/api/recommendations/{cand_undo_save['id']}/undo",
                json={"decision_id": save_1["decision_id"]},
            ).status_code
            == 200
        )
        assert (
            client.post(
                f"/api/recommendations/{cand_flip_undo['id']}/undo",
                json={"decision_id": reject_2["decision_id"]},
            ).status_code
            == 200
        )

    # Inline rating edit on cand_read_edit (unrated -> 2★) using untouched origin/main sync_read_rating_in_connection
    read_row = row(
        "SELECT * FROM reads WHERE title=? AND author=?",
        (cand_read_edit["title"], cand_read_edit["author"]),
    )
    with transaction() as con:
        con.execute("UPDATE reads SET rating=2.0 WHERE id=?", (read_row["id"],))
        updated_read = dict(
            con.execute("SELECT * FROM reads WHERE id=?", (read_row["id"],)).fetchone()
        )
        sync_read_rating_in_connection(con, updated_read)

    time.sleep(0.01)
    cutoff_after_undo_and_rating_edit = datetime.now(UTC).isoformat()

    # 1. Replay at cutoff_after_saves: both saves active, read is unrated 0.75, same-day & historical reads censored
    by_cand_saves = {
        r["candidate_id"]: r
        for r in load_rows(database, cutoff=cutoff_after_saves)
        if r["run_id"] == run_id
    }
    assert by_cand_saves[cand_undo_save["id"]]["label"] == 1.0
    assert by_cand_saves[cand_undo_save["id"]]["confidence"] == 0.8
    assert by_cand_saves[cand_flip_undo["id"]]["label"] == 1.0
    assert by_cand_saves[cand_flip_undo["id"]]["confidence"] == 0.8
    assert by_cand_saves[cand_read_edit["id"]]["label"] == 0.75
    assert by_cand_saves[cand_read_edit["id"]]["label_kind"] == "completed_unrated"
    assert by_cand_saves[cand_same_day["id"]]["label"] is None
    assert by_cand_saves[cand_undated_hist["id"]]["label"] is None

    # 2. Replay BEFORE undo & rating edit: cand_undo_save is 1.0, cand_flip_undo is 0.0 (reject), cand_read_edit is still unrated 0.75
    by_cand_before_undo = {
        r["candidate_id"]: r
        for r in load_rows(database, cutoff=cutoff_before_undo_and_rating_edit)
        if r["run_id"] == run_id
    }
    assert by_cand_before_undo[cand_undo_save["id"]]["label"] == 1.0
    assert by_cand_before_undo[cand_flip_undo["id"]]["label"] == 0.0
    assert by_cand_before_undo[cand_flip_undo["id"]]["confidence"] == 0.5
    assert by_cand_before_undo[cand_read_edit["id"]]["label"] == 0.75
    assert by_cand_before_undo[cand_read_edit["id"]]["label_kind"] == "completed_unrated"
    assert by_cand_before_undo[cand_same_day["id"]]["label"] is None
    assert by_cand_before_undo[cand_undated_hist["id"]]["label"] is None

    # 3. Replay AFTER undo & rating edit (and full sample):
    # - cand_undo_save reversed to None
    # - cand_flip_undo restored to original 0.8-confidence save
    # - cand_read_edit upgraded to rating_negative (0.0)
    # - same-day historical & undated triage reads remain censored
    for rows_after in (
        load_rows(database, cutoff=cutoff_after_undo_and_rating_edit),
        load_rows(database),
    ):
        by_cand_after = {
            r["candidate_id"]: r for r in rows_after if r["run_id"] == run_id
        }
        assert by_cand_after[cand_undo_save["id"]]["label"] is None
        assert by_cand_after[cand_undo_save["id"]]["observed_outcomes"] == []
        assert by_cand_after[cand_flip_undo["id"]]["label"] == 1.0
        assert by_cand_after[cand_flip_undo["id"]]["confidence"] == 0.8
        assert by_cand_after[cand_read_edit["id"]]["label"] == 0.0
        assert by_cand_after[cand_read_edit["id"]]["label_kind"] == "rating_negative"
        assert by_cand_after[cand_same_day["id"]]["label"] is None
        assert by_cand_after[cand_undated_hist["id"]]["label"] is None
