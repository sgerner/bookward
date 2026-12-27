"""The public comparison keeps the same inventory and censoring in each arm."""

import json
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import evaluate_reader_model as evaluation
from reader_model_data import Trial


def _data():
    books = evaluation.load_book_reference().books
    catalog = {
        str(i): {"title": book.title, "author": book.author, "genres": ["Dragons"], "description": ""}
        for i, book in enumerate(books[:22])
    }
    history = [(None, str(i), x) for i, x in enumerate((5, 4, 2, 4, 5, 2, 5, 4))]
    targets = [(None, "9", 4), (None, "10", 1), (None, "11", 3)]
    trial = Trial(history, targets, list(catalog)[8:])
    vectors = {k: np.asarray([1.0, int(k) % 3, int(k) % 5]) for k in catalog}
    return trial, catalog, vectors


def test_metrics_censor_unknowns_and_auc_counts_ties():
    slate = [{"id": i, "score": 3} for i in range(10)]
    m = evaluation._measures(slate, slate, {0: 5, 6: 1, 8: 4}, {0, 3}, {1, 6, 8})
    assert (m["hits"], m["low"], m["judged"], m["net_hits"]) == (1, 1, 2, 0)
    assert m["new_author_books"] == 2 and m["new_author_hits"] == 1
    assert m["outside_books"] == 2 and m["outside_hits"] == 0
    assert m["new_author_auc"] is None and m["auc"] == 0.5
    assert m["five_star_hits"] == 1 and m["avoid_low_auc"] == m["five_star_auc"] == 0.5


def test_judged_share_is_pooled_with_paired_resampling_and_missing_denominators():
    empty = {"hits": 0, "low": 0, "judged": 0}
    bad = {"hits": 0, "low": 1, "judged": 1}
    good = {"hits": 2, "low": 0, "judged": 2}
    records = [
        {"v5": empty, "v6": empty},
        {"v5": bad, "v6": good},
        {"v5": good, "v6": good},
    ]
    data = evaluation.judged_rates(records, 200, ("v5", "v6"))
    assert data["judged"] == {"v5": 3, "v6": 4}
    assert data["hits"]["v5"] == pytest.approx(2 / 3)
    assert data["hits"]["vs_v5"]["delta"] == pytest.approx(1 / 3)
    assert data["low"]["vs_v5"]["delta"] == pytest.approx(-1 / 3)
    assert 0 < data["low"]["vs_v5"]["draws"] < 200
    assert data["low"]["vs_v5"]["ci95"] == [-1.0, 0.0]
    assert data == evaluation.judged_rates(records, 200, ("v5", "v6"))
    assert evaluation.judged_rates(records[:1], 10, ("v5", "v6"))["hits"] == {"v5": None, "v6": None}
    assert "ci95" not in evaluation.judged_rates(records, 0, ("v5", "v6"))["hits"]["vs_v5"]


def test_accept_bookcrossing_half_stars_and_reject_implicit_feedback():
    trial, catalog, vectors = _data()
    trial.target[1] = (None, "10", 0.5)
    result = evaluation.compare([trial], catalog, vectors, vectors, local=True, bootstrap=0)
    assert result["metrics"]["avoid_low_auc"]["readers"] == 1
    trial.target[1] = (None, "10", 0)
    with pytest.raises(ValueError, match="rated item"):
        evaluation.compare([trial], catalog, vectors, vectors, local=True, bootstrap=0)


def test_contemporary_intervals_resample_complete_blocks():
    liked = {"hits": 1, "judged": 1, "low": 0}
    missed = {"hits": 0, "judged": 1, "low": 1}
    records = [{"v5": missed, "v6": liked}, {"v5": liked, "v6": missed}] * 8
    arms = ("v5", "v6")
    for summarize in (evaluation.summarize, evaluation.judged_rates):
        grouped = summarize(records, 200, arms, block_size=2)
        assert grouped["hits"]["vs_v5"]["ci95"] == [0, 0]
        assert summarize(records, 200, arms)["hits"]["vs_v5"]["ci95"][1] > 0
    with pytest.raises(ValueError, match="complete reader blocks"):
        evaluation.summarize(records, 200, arms, block_size=3)


def test_rejects_hidden_identity_overlap_and_bad_targets():
    trial, catalog, vectors = _data()
    catalog["9"]["isbn13"] = catalog["2"]["isbn13"] = "9780306406157"
    with pytest.raises(ValueError, match="Repeated book"):
        evaluation.compare([trial], catalog, vectors, vectors, local=True)
    catalog["9"].pop("isbn13")
    trial.target.append(trial.target[0])
    with pytest.raises(ValueError, match="unique targets"):
        evaluation.compare([trial], catalog, vectors, vectors, local=True)
    trial.target[-1] = (None, "not-in-pool", 3)
    with pytest.raises(ValueError, match="candidate pool"):
        evaluation.compare([trial], catalog, vectors, vectors, local=True)


def test_mask_is_nested_deterministic_and_does_not_change_author_signals():
    reference = evaluation.load_book_reference()
    quarter = evaluation.masked_reference(reference, 25)
    half = evaluation.masked_reference(reference, 50)
    assert 0 < len(quarter.works) < len(half.works) < len(reference.works)
    assert quarter.works.items() <= half.works.items() <= reference.works.items()
    assert quarter.authors is half.authors is reference.authors
    assert evaluation.masked_reference(reference, 100) is reference
    with pytest.raises(ValueError, match="reference coverage"):
        evaluation.masked_reference(reference, 92)


def test_comparison_reproducible_and_cold_suppresses_all_direct_work_evidence():
    trial, catalog, vectors = _data()

    def report(**options):
        return evaluation.compare(
            [trial], catalog, vectors, vectors, local=True, bootstrap=50, controls=True, **options,
        )

    base = report()
    assert json.dumps(base, allow_nan=False) == json.dumps(report(), allow_nan=False)
    comparison = report(compare_v7=True)
    updated = comparison.pop("v7")
    assert comparison == base
    assert updated["hits"]["v6"] == base["metrics"]["hits"]["v6"]
    assert "vs_v6" in updated["hits"]
    both = report(compare_v7=True, compare_v8=True)
    assert both.pop("v7") == updated
    # Only eight prior ratings, so the new confidence rule is inactive.
    assert both.pop("v8")["hits"]["vs_v7"]["delta"] == 0
    assert both == base
    semantic = evaluation.compare(
        [trial], catalog, vectors, vectors, local=False, compare_v7=True, compare_v8=True, bootstrap=0,
    )
    assert semantic["v7"]["hits"]["vs_v6"]["delta"] == 0
    assert semantic["v8"]["hits"]["vs_v7"]["delta"] == 0
    assert base["coverage"]["calibrated"] > 0
    controls = base["metrics"]["hits"]
    for arm in (
        "v5", "model_only", "interests_only", "store_filter_only", "without_catalog", "without_library",
        "direct_subjects", "without_lists", "uniform_ratings", "shuffled",
    ):
        assert f"vs_{arm}" in controls
    for name in ("interest_slate", "vector_interest_slate"):
        assert base[name]["hits"]["v6"] == controls["v6"]
    cold = report(cold=True)
    assert cold["coverage"]["calibrated"] == 0
    assert cold["coverage"]["outside_candidates"] == len(trial.pool)
    assert cold["metrics"]["hits"]["model_only"] == cold["metrics"]["hits"]["v5"]
    assert cold["metrics"]["hits"]["interests_only"] == cold["metrics"]["hits"]["v6"]
    with pytest.raises(ValueError, match="cannot also mask"):
        report(cold=True, reference_percent=25)


def test_extended_report_keeps_primary_and_counts_added_ratings():
    trial, catalog, vectors = _data()
    plain = evaluation.compare([trial], catalog, vectors, vectors, local=True, bootstrap=20)
    trial.extra_judgments = [(None, "12", 1), (None, "13", 5)]
    result = evaluation.compare(
        [trial], catalog, vectors, vectors, local=True, bootstrap=20, extended_judgments=True,
    )
    extended = result.pop("extended_judgments")
    assert result == plain
    assert extended["added"] == {"ratings": 2, "readers": 1, "high": 1, "low": 1}
    assert extended["metrics"]["auc"]["readers"] == 1
    trial.extra_judgments = []
    result = evaluation.compare(
        [trial], catalog, vectors, vectors, local=True, bootstrap=0, extended_judgments=True, compare_v8=True,
    )
    assert result["extended_judgments"]["added"] == {"ratings": 0, "readers": 0, "high": 0, "low": 0}
    assert result["extended_judgments"]["v8"] == result["v8"]
    trial.extra_judgments = [(None, "9", 1)]
    with pytest.raises(ValueError, match="Invalid extended judgment"):
        evaluation.compare([trial], catalog, vectors, vectors, local=True, extended_judgments=True)


def test_extended_summary_resamples_blocks_with_partially_defined_auc():
    records = [
        {"v5": {"auc": 0.0}, "v6": {"auc": 1.0}},
        {"v5": {"auc": None}, "v6": {"auc": None}},
        {"v5": {"auc": 1.0}, "v6": {"auc": 0.0}},
        {"v5": {"auc": None}, "v6": {"auc": None}},
    ]
    result = evaluation._extended_summary(records, 200, ("v5", "v6"), 2)["auc"]
    assert result["readers"] == 2
    assert result["vs_v5"]["delta"] == 0
    assert result["vs_v5"]["ci95"] == [-1.0, 1.0]


@pytest.mark.parametrize("arguments", [
    ["bookcrossing", ".", "--extended-judgments"],
    ["goodbooks", ".", "--inventory", "large", "--extended-judgments"],
    ["goodbooks", ".", "--history", "5", "--extended-judgments"],
    ["books", ".", "--inventory", "topics", "--extended-judgments"],
])
def test_extended_rejects_unsupported_combinations(monkeypatch, arguments):
    monkeypatch.setattr(sys, "argv", ["evaluate_reader_model.py", *arguments])
    with pytest.raises(SystemExit) as exc:
        evaluation.main()
    assert exc.value.code == 2

def test_matched_histories_separate_common_appeal_from_personalization():
    trial, catalog, vectors = _data()
    pool = trial.pool[:10]
    trials = [Trial(trial.history, [(None, key, 4 if i < 8 else 1)], pool) for i, key in enumerate(pool)]
    common = [pool[:8]] * 10
    # Same eight universally popular books. All eight observed positives
    # would be recovered, even if nobody saw their own recommendations.
    summary = evaluation.matched_summary(trials, {"v5": common, "v6": common}, 50, 10)
    assert summary["v6"]["hits"]["v6_own"] == pytest.approx(0.8)
    assert summary["v6"]["hits"]["vs_v6_other"]["delta"] == 0
    assert summary["difference"]["hits"]["vs_v5_gain"]["ci95"] == [0, 0]
    rotating = [(pool[i:] + pool[:i])[:8] for i in range(10)]
    changed = evaluation.matched_summary(trials, {"v5": common, "v6": rotating}, 50, 10)
    assert changed["v6"]["judged"]["v6_own"] == 1
    assert changed["v6"]["judged"]["v6_other"] == pytest.approx(7 / 9)
    assert changed["difference"]["hits"]["vs_v5_gain"]["delta"] == pytest.approx(0.8 * 2 / 9)
    assert changed["difference"]["low"]["vs_v5_gain"]["delta"] == pytest.approx(0.2 * 2 / 9)
    result = evaluation.compare(trials, catalog, vectors, vectors, local=True, matched=True, block_size=10, bootstrap=20)
    for policy in ("v5", "v6"):
        assert result["matched"][policy]["hits"][policy + "_own"] == result["metrics"]["hits"][policy]
    with pytest.raises(ValueError, match="shared pool"):
        evaluation.matched_summary(trials[:-1] + trials[:1], {"v5": common, "v6": common}, 50, 10)
    with pytest.raises(ValueError, match="distinct pool"):
        evaluation.matched_summary(trials, {"v5": common, "v6": [[pool[0]] * 8] * 10}, 50, 10)
