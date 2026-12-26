"""The public retrieval experiment keeps production filters and split boundaries."""
from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import compare_rating_picks as experiment
from afterword_engine.identity import book_identity, book_row_author_identity_keys_readonly


def test_challengers_preserve_exclusions_fallback_and_chunk_equivalence():
    base = np.array([1., 2., -np.inf, 4., 5.])
    model = SimpleNamespace(factors=np.arange(10).reshape(5, 2))
    calibrated = SimpleNamespace(direction=np.array([.5, -.2]))
    scores, supported = experiment.candidate_scores(base, calibrated, model, 5, chunk=2)
    all_at_once, _ = experiment.candidate_scores(base, calibrated, model, 5, chunk=20)
    assert supported
    for arm in experiment.ARMS:
        np.testing.assert_allclose(scores[arm], all_at_once[arm], atol=1e-12)
        assert scores[arm][2] == -np.inf
    assert np.isneginf(base[2])
    fallback, supported = experiment.candidate_scores(base, None, model, 5)
    assert not supported
    for values in fallback.values():
        np.testing.assert_array_equal(values, base)
    with pytest.raises(ValueError):
        experiment.candidate_scores(np.array([1., np.nan]), calibrated, model, 2)


def test_actual_picks_metrics_exclude_unjudged_from_likes_and_dislikes():
    books = [{"title": "Alpha", "author": "A. First"},
             {"title": "Beta", "author": "B. Second"},
             {"title": "Gamma", "author": "C. Third"}]
    outcomes = {book_identity("Alpha", "A. First"): 5, book_identity("Beta", "B. Second"): 1}
    existing = set(book_row_author_identity_keys_readonly(books[0]))
    metrics = experiment.pick_metrics(books, outcomes, existing)
    assert metrics["high"] == metrics["low"] == 1
    assert metrics["new_author_high"] == 0
    assert metrics["list_size"] == metrics["unique_authors"] == 3
    assert metrics["duplicate_works"] == 0
    assert experiment.pick_metrics([books[0], books[0]], outcomes, set())["duplicate_works"] == 1
    reference = SimpleNamespace(
        works={book_identity(item["title"], item["author"]): i for i, item in enumerate(books)},
        books=[SimpleNamespace(isbn13="9780306406157"), SimpleNamespace(isbn13="9780306406157"),
               SimpleNamespace(isbn13="")],
    )
    assert experiment.pick_metrics(books, outcomes, set(), reference)["duplicate_works"] == 1


def test_development_selection_obeys_guardrails_and_is_deterministic():
    summary = {key: {arm: {"delta": 0.0} for arm in experiment.ARMS}
               for key in ("high", "low", "new_author_high")}
    summary["high"]["bpr_only"]["delta"] = 3
    summary["low"]["bpr_only"]["delta"] = .1
    summary["high"]["blend_025"]["delta"] = .3
    assert experiment.choose_development(summary) == ("blend_025", True)
    for arm in experiment.ARMS:
        summary["low"][arm]["delta"] = 1
    assert experiment.choose_development(summary) == ("bpr_only", False)


def test_paired_statistics_and_validation_only_frozen_arm():
    rows = []
    for i in range(4):
        current = {"high": i, "low": 0, "new_author_high": 0, "list_size": 20,
                   "unique_authors": 20, "duplicate_works": 0, "duplicate_series": 0, "new_author_picks": 10, "new_author_low": 0}
        challenger = {**current, "high": i + 1}
        rows.append({"current": current, "blend_025": challenger})
    summary = experiment.summarize(rows, ("blend_025",), 50)
    assert summary["high"]["blend_025"]["delta"] == 1
    assert summary["high"]["blend_025"]["paired_ci95"] == [1, 1]
    assert "bpr_only" not in summary["high"]


def test_validation_uses_only_the_frozen_development_challenger(monkeypatch):
    phases, arm_calls = [], []
    ref = SimpleNamespace(books=[1])
    monkeypatch.setattr(experiment, "load_book_reference", lambda: ref)
    monkeypatch.setattr(experiment, "load_reader_model", lambda: SimpleNamespace(factors=np.ones((1, 1))))
    def load(_, phase, **kwargs):
        phases.append(phase)
        return [phase], {}
    monkeypatch.setattr(experiment, "goodbooks_trials", load)
    def trial_result(trial, catalog, reference, model, *, arms):
        arm_calls.append((trial, arms))
        zero = {"high": 0, "low": 0, "new_author_high": 0, "list_size": 20,
                "unique_authors": 20, "duplicate_works": 0, "duplicate_series": 0, "new_author_picks": 10, "new_author_low": 0}
        return {name: dict(zero) for name in ("current", *arms)}, True
    monkeypatch.setattr(experiment, "trial_result", trial_result)
    report = experiment.compare(Path("unused"), 1, 0)
    assert phases == ["development", "validation"]
    assert arm_calls[0][1] == experiment.ARMS
    assert arm_calls[1][1] == (report["development_selected"],)
    arm_calls.clear()
    report = experiment.compare(Path("unused"), 1, 0, locked_arm="blend_010")
    assert report["selection_mode"] == "locked"
    assert [call[1] for call in arm_calls] == [("blend_010",), ("blend_010",)]


def test_production_selector_keeps_known_books_and_later_volumes_out():
    from afterword_engine.rating_picks import preview_matcher, select_books
    def book(title, author, volume=None):
        return SimpleNamespace(title=title, author=author, identity=book_identity(title, author),
                               volume=volume, subjects=(), isbn13="")
    reference = SimpleNamespace(books=[book("Known work", "A. Reader"),
                                       book("Continuation (Example Book 2)", "B. Author", "2"),
                                       book("An Eligible Work", "C. Author")])
    known = preview_matcher([{"title": "Known work", "author": "A. Reader"}])
    picks = select_books(reference, np.array([10., 9., 8.]), eligible=lambda item: not known(item), limit=20)
    assert [item["title"] for item in picks] == ["An Eligible Work"]
