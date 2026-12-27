"""Collaborative comparisons stay reader-disjoint and use exact work identities."""
from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import compare_reader_factors as comparison
from afterword_engine.identity import book_identity
from reader_model_data import Trial


def test_fit_public_checks_reader_partition_and_reference_alignment(monkeypatch):
    records = [["A", "B", "a|b"], ["C", "D", "c|d"]]
    votes = np.array([[11, 1, 4], [22, 2, 5]], dtype=np.int32)
    ref = SimpleNamespace(books=[SimpleNamespace(identity=r[2]) for r in records])
    monkeypatch.setattr(comparison, "reference_data", lambda _: (records, votes))
    monkeypatch.setattr(comparison, "partition", lambda _: "train")
    monkeypatch.setattr(comparison, "bayesian_pairs", lambda v, size: np.ones((size, 2)))
    monkeypatch.setattr(comparison, "rating_interactions", lambda v, size: (np.ones((size, 2)), np.ones((size, 2))))
    monkeypatch.setattr(comparison, "next_work", lambda v, size: (np.zeros((size, 1), dtype=int), np.zeros((size, 1))))
    result = comparison.fit_public(Path("unused"), ref)
    np.testing.assert_array_equal(result["counts"], [1, 1])
    ref.books.reverse()
    with pytest.raises(ValueError, match="identities"):
        comparison.fit_public(Path("unused"), ref)
    ref.books.reverse()
    monkeypatch.setattr(comparison, "partition", lambda _: "test")
    with pytest.raises(ValueError, match="held-out"):
        comparison.fit_public(Path("unused"), ref)


def test_exact_bpr_inference_and_neutral_unmatched_candidates(monkeypatch):
    catalog = {str(i): {"title": f"Title {i}", "author": f"Author {i}"} for i in range(1, 5)}
    identities = [book_identity(catalog[str(i)]["title"], catalog[str(i)]["author"]) for i in range(1, 4)]
    reference = SimpleNamespace(works={key: i for i, key in enumerate(identities)},
                                offsets=np.array([3., 4., 3.5]), choice=np.eye(3))
    factors = {"bpr": np.array([[1., 0.], [0., 1.], [.6, .8]]), "left": np.eye(3),
               "right": np.eye(3), "counts": np.array([10, 20, 30]),
               "columns": np.array([[2], [2], [0]]), "weights": np.array([[.5], [.2], [0.]])}
    monkeypatch.setattr(comparison.ReaderProjection, "from_history", lambda *_: object())
    monkeypatch.setattr(comparison.CalibratedReader, "fit", lambda *_: None)
    trial = Trial([(None, "1", 5), (None, "2", 3)], [(None, "3", 4)], ["3", "4"])
    result = comparison.score_trial(trial, catalog, reference, None, factors)
    direction = np.linalg.solve(np.eye(2) * 4, np.array([1., .35]))
    assert result["scores"]["bpr"][0] == pytest.approx(np.array([.6, .8]) @ direction)
    assert result["scores"]["bpr"][1] == 0
    assert result["scores"]["next_work"][0] == pytest.approx(.5 + .2 * .35)
    assert result["adjacent_edges"] == 2
    assert result["labels"].tolist() == [4, 0]
    assert result["matched"].tolist() == [True, False]
    with pytest.raises(ValueError, match="target in history"):
        comparison.score_trial(Trial(trial.history, trial.target, ["1", "3"]), catalog, reference, None, factors)
    catalog["different-raw-id"] = dict(catalog["1"])
    with pytest.raises(ValueError, match="target in history"):
        comparison.score_trial(Trial(trial.history, trial.target, ["different-raw-id", "3"]), catalog, reference, None, factors)
    catalog["duplicate-target"] = dict(catalog["3"])
    with pytest.raises(ValueError, match="Duplicate"):
        comparison.score_trial(Trial(trial.history, trial.target, ["3", "duplicate-target"]), catalog, reference, None, factors)


def test_metrics_keep_unjudged_out_of_auc_and_dislikes():
    labels = np.array([0, 1, 5, 3])
    scores = np.array([100, 40, 50, 30])
    result = comparison.metrics(labels, scores)
    assert result == {"hits_4plus": 1, "hits_1_2": 1, "judged_top8": 3, "judged_auc": 1}
    assert comparison.metrics(np.array([5, 0]), np.array([1, 2]))["judged_auc"] is None


def test_compare_requests_only_development_and_validation(monkeypatch):
    calls = []
    monkeypatch.setattr(comparison, "load_book_reference", lambda: object())
    monkeypatch.setattr(comparison, "load_reader_model", lambda: object())
    monkeypatch.setattr(comparison, "fit_public", lambda *_: {"training_readers": 1, "counts": np.array([2])})
    def trials(_, phase, **kwargs):
        calls.append(phase)
        return [object()], {}
    monkeypatch.setattr(comparison, "goodbooks_trials", trials)
    def score(*args, **kwargs):
        return {"scores": {"bpr": np.array([1., 0.]), "fm": np.array([0., 1.])},
                "labels": np.array([5, 1]), "matched": np.array([True, True]),
                "feature_valid": np.array([False, False]), "adjacent_edges": 0}
    monkeypatch.setattr(comparison, "score_trial", score)
    report = comparison.compare(Path("unused"), readers=1, bootstrap=0)
    assert calls == ["development", "validation"]
    assert set(report["phases"]) == set(calls)


def test_optional_trees_keep_selection_and_judged_response_separate(monkeypatch):
    fits = []
    class FakeRanker:
        def __init__(self, **kwargs):
            assert kwargs["objective"] == "lambdarank"
        def fit(self, x, y, *, group):
            fits.append((x.copy(), y.copy(), list(group)))
    monkeypatch.setitem(sys.modules, "lightgbm", SimpleNamespace(__version__="4.7.0", LGBMRanker=FakeRanker))
    row = {"labels": np.array([5, 2, 0]), "feature_valid": np.array([True, True, True]),
           "selection": np.arange(24).reshape(3, 8), "response": np.arange(39).reshape(3, 13)}
    trees = comparison._train_trees([row])
    assert set(trees) == {"selection", "response"}
    assert fits[0][0].shape == (3, 8) and fits[0][1].tolist() == [1, 1, 0]
    assert fits[1][0].shape == (2, 13) and fits[1][1].tolist() == [1, 0]
    assert fits[0][2] == [3] and fits[1][2] == [2]
