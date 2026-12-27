"""Short local histories, including the leave-one-work-out historical path."""
from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np
import pytest

from afterword_engine.ranking import (
    SHORT_LOCAL_HISTORY_THROUGH,
    _short_word_confirmation,
    rank_candidates,
    rank_candidates_with_profile,
    short_local_history_limit,
)
from afterword_engine.read_profile import prepare_read_profile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import evaluate_short_history as study


def _reads(n, first=5):
    return [
        {"id": i + 1, "title": "Distant Lanterns" if i == 0 else f"Atlas {i}",
         "author": f"Writer {i}", "rating": first if i == 0 else 3}
        for i in range(n)
    ]


def _compare(history, *, local=True, preferences=True, **fields):
    profile = prepare_read_profile(
        history, [[1., 0.]] * len(history), exact_words=local, semantic_interests=not local,
    )
    candidate = {"id": 80, "author": "Writer 0", "title": "Fallen Lanterns", "catalog_confidence": 1.0,
                 **fields}
    return [
        rank_candidates_with_profile(
            profile, [candidate.copy()], np.array([[0., 1.]]), publication_era=False,
            rating_preferences=preferences, reader_interests=True, replay_reference_signals=True,
            min_personal_ratings=10, short_local_history=flag, calibrated_topics=local,
            exclude_candidate_identity=True,
        )[0]["score"] for flag in (False, True)
    ]


def _compare_production_cap(history, *, cap=SHORT_LOCAL_HISTORY_THROUGH, **fields):
    profile = prepare_read_profile(history, [[1., 0.]] * len(history), exact_words=True)
    candidate = {
        "id": 80, "author": "Writer 0", "title": "Fallen Lanterns",
        "catalog_confidence": 1.0, **fields,
    }
    return [
        rank_candidates_with_profile(
            profile, [candidate.copy()], np.array([[0., 1.]]), publication_era=False,
            rating_preferences=True, reader_interests=True, calibrated_topics=True,
            min_personal_ratings=10, short_local_history_through=limit,
            exclude_candidate_identity=True,
        )[0]["score"]
        for limit in (None, cap)
    ]


@pytest.mark.parametrize("n", [1, 3, 4, 6, 7, 9, 10, 15])
@pytest.mark.parametrize("stars", [1, 5])
def test_only_eligible_local_histories_change(n, stars):
    reads = _reads(n, stars)
    base, score = _compare(reads)
    if 4 <= n <= 9:
        assert (score - base) * (stars - 3) > 0
    else:
        assert score == base
    for before, after in (
        _compare(reads, local=False), _compare(reads, preferences=False),
        _compare(reads, catalog_confidence=0),
        _compare(reads, book_reference={"match": "work", "points": 2}),
        _compare(reads, title="Distant Lanterns"),
        _compare(reads, title="Antique Clocks", author="Other Person"),
    ):
        assert before == after


@pytest.mark.parametrize("n", [3, 4, 6, 7, 9, 10])
@pytest.mark.parametrize("stars", [1, 5])
def test_production_cap_changes_only_four_to_six_distinct_local_works(n, stars):
    base, capped = _compare_production_cap(_reads(n, stars))
    if 4 <= n <= SHORT_LOCAL_HISTORY_THROUGH:
        assert (capped - base) * (stars - 3) > 0
    else:
        assert capped == base


def test_production_cap_is_gated_by_local_mode_and_full_reference_stack():
    reference, model = object(), object()
    catalog = SimpleNamespace(library=object())
    assert short_local_history_limit(
        local=True, book_reference=reference, reader_model=model, open_catalog=catalog,
    ) == SHORT_LOCAL_HISTORY_THROUGH
    assert short_local_history_limit(
        local=False, book_reference=reference, reader_model=model, open_catalog=catalog,
    ) is None
    for missing in (
        {"book_reference": None, "reader_model": model, "open_catalog": catalog},
        {"book_reference": reference, "reader_model": None, "open_catalog": catalog},
        {"book_reference": reference, "reader_model": model, "open_catalog": None},
        {"book_reference": reference, "reader_model": model, "open_catalog": SimpleNamespace()},
        {"book_reference": reference, "reader_model": model,
         "open_catalog": SimpleNamespace(library=None)},
    ):
        assert short_local_history_limit(local=True, **missing) is None


def test_rank_candidates_wrapper_forwards_production_cap():
    history = _reads(4)
    candidate = {"id": 80, "author": "Writer 0", "title": "Fallen Lanterns", "catalog_confidence": 1.0}
    base = rank_candidates(
        history, [[1., 0.]] * len(history), [candidate], [[0., 1.]],
        publication_era=False, rating_preferences=True, reader_interests=True,
        exact_words=True, calibrated_topics=True, min_personal_ratings=10,
        exclude_candidate_identity=True,
    )[0]["score"]
    capped = rank_candidates(
        history, [[1., 0.]] * len(history), [candidate], [[0., 1.]],
        publication_era=False, rating_preferences=True, reader_interests=True,
        exact_words=True, calibrated_topics=True, min_personal_ratings=10,
        short_local_history_through=SHORT_LOCAL_HISTORY_THROUGH,
        exclude_candidate_identity=True,
    )[0]["score"]
    assert capped > base


def test_gate_and_similarity_ignore_excluded_duplicate_and_unrated_works():
    for n in (3, 4, 9, 10):
        reads = _reads(n)
        padded = [
            *reads, {**reads[1], "id": 101}, {"title": "Another", "id": 102, "rating": None},
            {"title": "Fallen Lanterns", "author": "Writer 0", "id": 103, "rating": 1},
        ]
        assert _compare(padded) == _compare(reads)


def test_shrink_weak_matches_and_bound_dislikes():
    ratings = np.array([3.5, 2.5, 3, 1])
    words = np.array([.5, .1, .4, 1])
    assert _short_word_confirmation(words, ratings, [3], [3.5, 2.5]) == pytest.approx(.6)
    assert _short_word_confirmation(words, ratings, [3], [3.5]) == pytest.approx(2.1)
    assert _short_word_confirmation(words, ratings, [3], [2.5]) == pytest.approx(-.9)
    assert _short_word_confirmation(np.zeros(4), ratings, [], []) == 0
    assert _short_word_confirmation(np.ones(9), np.ones(9), [], [1]) == -5


@pytest.mark.parametrize("size,expected", [(3, 0), (4, 4), (6, 4), (7, 3), (8, 2), (9, 1), (10, 0)])
def test_word_confirmation_fades_with_identity_and_history(monkeypatch, size, expected):
    from afterword_engine import ranking

    monkeypatch.setattr(ranking, "_short_word_confirmation", lambda *args: 4.)
    for strength in (1., .8):
        before, after = _compare(
            _reads(size, first=3), title="Antique Clocks", author="Other Person",
            catalog_confidence=strength,
        )
        assert after - before == pytest.approx(expected * strength)


def test_control_selection_keeps_whole_groups_without_replacement():
    n = study.BLOCK
    groups = [i for i in range(study.CONTROL_BLOCKS + 2) for _ in range(n)]
    chosen = study.control_sample(groups)
    assert chosen == study.control_sample(groups)
    assert len(set(chosen)) == study.CONTROL_BLOCKS
    assert all(chosen.count(i) == n for i in set(chosen))
    with pytest.raises(ValueError, match="complete"):
        study.control_sample(groups[1:])


def test_observed_first_choice_for_three_targets():
    labels = {1: 1, 2: 5, 3: 3}
    pool = [{"id": i, "title": f"Story {i}", "author": f"Writer {i}", "score": i} for i in range(1, 9)]
    metrics, _ = study._metrics(pool, {}, labels, set(range(1, 9)))
    assert metrics["observed_mean"] == 3
    assert metrics["observed_high"] == metrics["observed_low"] == 0
    assert metrics["low"] == metrics["hits"] == 1


def _report(population, condition, phase="validation"):
    blocks = study.CONTROL_BLOCKS if condition in study.CONTROLS else 500
    readers = blocks * study.BLOCK
    summary = {
        "population": population, "condition": condition, "phase": phase, "version": {"code": "locked"},
        "draws": 2000, "blocks": blocks, "readers": readers,
        "sampling": {"selected_readers": 8000, "selected_blocks": 500, "choices_per_pool": 48},
        "counts": {"positions": readers * 48, "targets": readers * 3},
        "metrics": {}, "rates": {}, "additional_high": {"delta": .03, "variance": .000004},
    }
    for key in ("hits", "net_hits", "low", "new_author_hits", "filtered_high", "auc",
                "personal_high", "avoid_low_auc", "observed_mean"):
        value = .03 if key.endswith("hits") or key in ("filtered_high", "personal_high") else 0
        pair = {"draws": 2000, "ci95": [value - .002, value + .002], "delta": np.float64(value)}
        summary["metrics"][key] = {"readers": readers, "vs_v8": pair, "vs_support": pair.copy()}
        if key in ("hits", "low"):
            summary["rates"][key] = {"vs_v8": pair.copy()}
    summary["decision"] = study.decision(summary)
    return summary


def _reports(phase, *, upper=9):
    conditions = ["native", *study.CONTROLS]
    if upper == 9:
        conditions += ["extension", "reused"]
    cases = [_report(p, c, phase) for c in conditions for p in study.POPULATIONS]
    if phase == "test":
        cases.append(_report("crossing", "crossing", phase))
        if upper == 9:
            cases.append(_report("crossing", "crossing-long", phase))
    return cases


@pytest.mark.parametrize("metric,comparison,delta", [
    ("hits", "vs_v8", .0099), ("hits", "vs_support", -.004),
    ("low", "vs_v8", .004), ("personal_high", "vs_v8", -.001),
    ("filtered_high", "vs_v8", 0), ("new_author_hits", "vs_v8", .001),
    ("auc", "vs_v8", -.0026), ("avoid_low_auc", "vs_v8", -.02), ("observed_mean", "vs_v8", -.006),
])
def test_primary_safety_and_incremental_value_are_required(metric, comparison, delta):
    report = _report("books", "native")
    assert report["decision"]["status"] == "pass"
    report["metrics"][metric][comparison].update(delta=delta, ci95=[delta - .002, delta + .002])
    assert study.decision(report)["status"] == "hold"


def test_incomplete_or_modified_inputs_cannot_unlock_testing():
    inputs = {"code": "locked"}
    reports = _reports("validation")
    assert study.require_phase(reports, inputs, "validation") == 9
    for values in [reports[1:], reports + reports[:1], _reports("test")]:
        with pytest.raises(ValueError):
            study.require_phase(values, inputs, "validation")
    with pytest.raises(ValueError):
        study.require_phase(reports, {"code": "different"}, "validation")
    reports[0]["metrics"]["hits"]["vs_v8"]["draws"] = 1000
    with pytest.raises(ValueError, match="mismatched"):
        study.require_phase(reports, inputs, "validation")
    reports[0]["decision"] = study.decision(reports[0])
    with pytest.raises(ValueError, match="Failed"):
        study.require_phase(reports, inputs, "validation")


def test_incomplete_native_or_control_sampling_is_rejected():
    for condition in ("native", *study.CONTROLS):
        item = _report("books", condition)
        item["sampling"]["excluded_raw_limit"] = 1
        assert study.decision(item)["status"] == "hold"
    records = _reports("validation")
    records[2]["sampling"]["catalog_records"] = 555
    with pytest.raises(ValueError, match="Control"):
        study.require_phase(records, {"code": "locked"}, "validation")


@pytest.mark.parametrize("phase,condition", [
    ("validation", "extension"), ("validation", "reused"),
    ("test", "extension"), ("test", "reused"), ("test", "crossing-long"),
])
def test_extension_is_bounded_by_every_confirmation(phase, condition):
    records = _reports(phase)
    inputs = {"code": "locked"}
    assert study.require_phase(records, inputs, phase) == 9
    item = next(r for r in records if r["condition"] == condition)
    item["metrics"]["hits"]["vs_v8"].update(delta=-.1, ci95=[-.13, -.07])
    item["decision"] = study.decision(item)
    assert study.require_phase(records, inputs, phase) == 6
    assert study.require_phase(_reports("test", upper=6), inputs, "test", upper=6) == 6
    with pytest.raises(ValueError):
        study.require_phase(_reports("test"), inputs, "test", upper=6)


def test_empty_extension_cannot_block_the_initial_comparison():
    reports = _reports("validation")
    item = next(r for r in reports if r["condition"] == "extension")
    item.update(study.evaluate([], {}, "extension"))
    item["sampling"].update(selected_blocks=0, selected_readers=0)
    item["decision"] = study.decision(item)
    assert item["decision"]["status"] == "hold"
    assert study.require_phase(reports, {"code": "locked"}, "validation") == 6
    with pytest.raises(ValueError, match="No complete"):
        study.evaluate([], {}, "native")


def test_cli_validation_guard_precedes_test_data(monkeypatch, tmp_path, capsys):
    import json

    frozen = {"code": "locked"}
    monkeypatch.setattr(study, "inputs_version", lambda: frozen)
    monkeypatch.setattr(study, "load", lambda *a, **kw: pytest.fail("unexpected data access"))
    monkeypatch.setattr(sys, "argv", ["study", str(tmp_path), "--phase", "test", "--population", "books"])
    with pytest.raises(SystemExit):
        study.main()
    assert "Missing validation" in capsys.readouterr().err
    first, last = tmp_path / "validation.json", tmp_path / "test.json"
    first.write_text(json.dumps(_reports("validation")))
    last.write_text(json.dumps(_reports("test")))
    monkeypatch.setattr(sys, "argv", ["study", "--decide", "--validation", str(first)])
    study.main()
    assert json.loads(capsys.readouterr().out)["test_through"] == 9
    monkeypatch.setattr(sys, "argv", ["study", "--decide", "--validation", str(first), "--test", str(last)])
    study.main()
    result = json.loads(capsys.readouterr().out)
    assert (result["adopt_from"], result["through"]) == (4, 9)
    assert result["test"]["average"]["delta"] == .03
    assert result["validation"]["kindle_minus_books"]["delta"] == 0


def test_confirmation_comparison_clusters_by_block_and_weights_each_catalog_equally():
    sample = [
        {"challenger": {"hits": int(i < 16)}, "support": {"hits": 0}}
        for i in range(study.BLOCK * 2)
    ]
    assert study._confirmation_gain(sample) == {"delta": .5, "variance": .25}
    reports = _reports("validation")
    books, kindle = reports[:2]
    assert (books["population"], kindle["population"]) == ("books", "kindle")
    books["additional_high"]["delta"] = .001
    books["metrics"]["hits"]["vs_support"].update(delta=.001, ci95=[-.001, .003])
    assert study.stratified_gain(reports)["average"]["delta"] == pytest.approx(.0155)
    assert study.stratified_gain(reports)["kindle_minus_books"]["delta"] == pytest.approx(.029)
    assert study.require_phase(reports, {"code": "locked"}, "validation") == 9
    kindle["additional_high"]["delta"] = .001
    kindle["metrics"]["hits"]["vs_support"].update(delta=.001, ci95=[-.001, .003])
    with pytest.raises(ValueError, match="additional"):
        study.require_phase(reports, {"code": "locked"}, "validation")


@pytest.mark.parametrize("condition", ["sparse", "crossing", "mixed-confidence", "reused", "extension"])
def test_wide_intervals_cannot_establish_safety(condition):
    report = _report("books", condition)
    report["metrics"]["auc"]["vs_v8"].update(delta=.001, ci95=[-.031, .032])
    assert study.decision(report)["status"] == "hold"


def test_star_interaction_subtracts_confirmation_with_wrong_stars():
    def pair(x, y):
        def arm(value):
            return dict.fromkeys(("hits", "low", "new_author_hits", "observed_mean", "personal_high"), value)
        return {"support": arm(x), "challenger": arm(y)}

    row, = study._interaction([pair(1, 3)], [pair(0, 1)])
    assert row["actual"]["hits"] - row["shuffled"]["hits"] == 1
    with pytest.raises(ValueError):
        study._interaction([pair(1, 2)], [])



def test_full_comparison_emits_all_paired_contrasts_and_preserves_inputs(monkeypatch):
    from copy import deepcopy
    import json

    from reader_model_data import Trial
    from evaluate_reader_ranking import DAY_MS

    catalog, rows = {}, []
    for reader in range(study.BLOCK):
        events = []
        for i in range(7):
            key = f"r{reader}work{i}"
            catalog[key] = {
                "title": f"Landscapes {key}", "author": f"Writer {reader} {i % 4}",
                "genres": ["Gardening"], "description": "Gardening in the mountains",
            }
            events.append(((16000 + i) * DAY_MS, key, i % 5 + 1))
        rows.append(events)
    pool = [k for events in rows for _, k, _ in events[-3:]]
    trials = [Trial(events[:4], events[-3:], pool) for events in rows]
    saved = deepcopy((trials, catalog))
    monkeypatch.setattr(study, "options", lambda *_: {})
    for mode in ("native", *study.CONTROLS):
        report = study.evaluate(trials, catalog, mode, draws=10)
        assert (trials, catalog) == saved
        assert report["counts"]["positions"] == 16 * 48
        full = report["metrics"]["hits"]
        delta = report["support_only"]["metrics"]["hits"]["vs_v8"]["delta"]
        assert full["vs_v8"]["delta"] == pytest.approx(delta + full["vs_support"]["delta"])
        assert full["vs_support"]["delta"] == report["additional_high"]["delta"]
        assert ("rating_interaction" in report) is (mode == "shuffled")
        json.dumps(report, allow_nan=False)
