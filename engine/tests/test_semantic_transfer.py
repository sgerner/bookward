"""Public, synthetic tests for the BGE-small comparison. No provider or model download."""
from copy import deepcopy
import json
from pathlib import Path
import sys

import numpy as np
import pytest

from afterword_engine.ranking import rank_candidates_with_profile
from afterword_engine.read_profile import prepare_read_profile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import evaluate_semantic_transfer as study
from reader_model_data import Trial
from semantic_embeddings import DIGESTS, REPOSITORY, REVISION, validate_vectors, verified_snapshot


def _reader(length, *, local=False, stars=5):
    reads = [
        {"id": i + 1, "author": "Prior Author" if not i else f"Person {i}",
         "title": "Whispering Mountains" if not i else f"Magazine {i}", "rating": stars if not i else 3}
        for i in range(length)
    ]
    return prepare_read_profile(
        reads, [[1.0, 0.0]] * len(reads), exact_words=local, semantic_interests=not local,
    )


def _pair(profile, **overrides):
    book = {
        "id": 1, "author": "Prior Author", "title": "Whispering Forests",
        "catalog_confidence": 1.0, "description": "", **overrides,
    }
    return [
        rank_candidates_with_profile(
            profile, [book.copy()], np.array([[0.0, 1.0]]), publication_era=False,
            reader_interests=True, short_semantic_history=flag, replay_reference_signals=True,
            exclude_candidate_identity=True,
        )[0]["score"] for flag in (False, True)
    ]


@pytest.mark.parametrize("size", [1, 5, 6, 10, 14, 24, 25, 100])
@pytest.mark.parametrize("stars", [1, 5])
def test_short_history_support_respects_direction_scope_and_identity(size, stars):
    profile = _reader(size, stars=stars)
    base, trial = _pair(profile)
    if 6 <= size < 25:
        assert (trial - base) * (stars - 3) > 0
    else:
        assert base == trial
    for pair in (
        _pair(_reader(size, local=True, stars=stars)),
        _pair(profile, book_reference={"match": "work", "points": 3}),
        _pair(profile, catalog_confidence=0),
        _pair(profile, title="Whispering Mountains"),
    ):
        assert pair[0] == pair[1]


def test_cues_are_normalized_and_do_not_use_excluded_or_neutral_books():
    reader = _reader(10)
    confirm = reader.preferences.semantic_confirmation
    args = ("Whispering Forests", reader.rating_values, (0,))
    assert confirm(*args, (), stronger_dislike=False) == pytest.approx(2.5)
    assert confirm(*args, (0,), stronger_dislike=False) == 0.0
    assert confirm(*args, (), stronger_dislike=True) == 0.0
    assert confirm("Magazine", reader.rating_values, (), (), stronger_dislike=False) == 0.0
    assert confirm("...", reader.rating_values, (), (), stronger_dislike=False) == 0.0
    # Several liked books by one author cannot increase the author bonus.
    liked = np.full(10, 5.0)
    assert confirm("", liked, (0, 1, 2), (), stronger_dislike=False) == 1.0
    liked[0] = 1
    assert confirm("", liked, (0, 1, 2), (), stronger_dislike=False) == 0.0
    assert confirm(*("Whispering Forests", liked, (0,), ()), stronger_dislike=True) == pytest.approx(-2.5)


def _group():
    keys = [str(i) for i in range(study.BLOCK * study.TARGETS)]
    return [
        Trial([], [(None, k, 5) for k in keys[i:i + study.TARGETS]], keys.copy())
        for i in range(0, len(keys), study.TARGETS)
    ]


def test_peer_gap_rewards_own_choices_and_cancels_history_independent_effects():
    trials = _group()
    same = set(range(1, 9))
    pages = []
    records = []
    for i in range(study.BLOCK):
        own = {1 + (i * study.TARGETS + j) % len(trials[0].pool) for j in range(8)}
        pages.append(dict(v8=same, challenger=own))
        records.append(dict(v8={}, challenger={}))
    study._peer_metrics(trials, records, pages)
    assert sum(r["v8"]["personal_high"] for r in records) == 0
    assert all(r["challenger"]["personal_high"] == pytest.approx(4 - 4 / 11) for r in records)
    assert all(r["challenger"]["personal_low"] == 0 for r in records)
    trials[1].target = trials[0].target
    with pytest.raises(ValueError, match="unique target"):
        study._peer_metrics(trials, records, pages)


def test_diagnostics_use_identical_groups():
    groups = list(range(study.BLOCK * (study.CONTROL_BLOCKS + 3)))
    assert study.select_blocks(groups, "books", "native") == groups
    sub = study.select_blocks(groups, "books", "shuffled")
    assert 0 < len(sub) == study.CONTROL_BLOCKS * study.BLOCK < len(groups)
    for condition in ("no-reference", "sparse"):
        assert study.select_blocks(groups, "books", condition) == sub
    assert all(index % study.BLOCK == value % study.BLOCK for index, value in enumerate(sub))
    with pytest.raises(ValueError, match="groups"):
        study.select_blocks(groups[:-1], "books", "native")


def test_snapshot_rejects_wrong_digest_and_bad_embeddings(tmp_path):
    root = tmp_path / ("models--" + REPOSITORY.replace("/", "--")) / "snapshots" / REVISION
    root.mkdir(parents=True)
    (root / next(iter(DIGESTS))).write_bytes(b"different model")
    with pytest.raises(ValueError, match="Different embedding file"):
        verified_snapshot(tmp_path)
    unit = np.eye(2, 384)
    assert validate_vectors(unit, rows=2).dtype == np.float32
    for bad in (unit[:1], unit[:, :-1], unit * 2, unit * np.nan):
        with pytest.raises(ValueError, match="normalized"):
            validate_vectors(bad, rows=2)


def _example(condition, population="books"):
    def metric(v):
        return {"readers": 1300, "vs_v8": {"delta": v, "draws": 2000, "ci95": [v-0.001, v+0.001]}}
    good = ("hits", "net_hits", "personal_high", "new_author_hits", "filtered_high")
    metrics = {k: metric(0.04) for k in good}
    metrics.update({k: metric(0) for k in ("low", "auc", "avoid_low_auc")})
    metrics.update({"medium_"+k: deepcopy(v) for k, v in metrics.items()})
    report = dict(
        version={"code": "fixed"}, condition=condition, phase="validation", population=population,
        sampling={"selected_blocks": 500},
        metrics=metrics, rates={"hits": metric(0), "low": metric(0)}, blocks=500, draws=2000,
    )
    report["decision"] = study.decision(report)
    return report


def test_all_gates_are_recomputed_before_test():
    evidence = [_example(c, g) for c in study.REQUIRED for g in study.POPULATIONS]
    version = evidence[0]["version"]
    assert study.require_phase(evidence, version, "validation") == 24
    for reports in (evidence[:-1], evidence + [evidence[0]], [dict(evidence[0], phase="development")] + evidence[1:]):
        with pytest.raises(ValueError):
            study.require_phase(reports, version, "validation")
    with pytest.raises(ValueError):
        study.require_phase(evidence, {"code": "changed"}, "validation")
    evidence[0]["metrics"]["personal_high"]["vs_v8"]["ci95"][0] = 0
    with pytest.raises(ValueError):
        study.require_phase(evidence, version, "validation")


@pytest.mark.parametrize("condition,metric", [
    ("native", "new_author_hits"), ("native", "avoid_low_auc"),
    ("transfer", "medium_low"), ("transfer", "medium_auc"), ("sparse", "hits"), ("medium", "personal_high"),
])
def test_unsupported_intervals_block_promotion(condition, metric):
    report = _example(condition)
    report["metrics"][metric]["vs_v8"]["draws"] = 1979
    assert study.decision(report)["status"] == "hold"
    report["condition"] = "shuffled"
    assert study.decision(report)["status"] == "diagnostic"


@pytest.mark.parametrize("condition", ["native", "medium"])
def test_incomplete_primary_or_medium_sample_blocks_rollout(condition):
    case = _example(condition)
    case["sampling"]["selected_blocks"] += 1
    assert study.decision(case)["status"] == "hold"


@pytest.mark.parametrize("gain", [0.0, 0.04])
def test_medium_decision_serializes_in_memory_bootstrap_values(gain):
    case = _example("medium")
    for key in ("hits", "personal_high"):
        case["metrics"][key]["vs_v8"].update(delta=np.float64(gain), ci95=[gain - 0.01, gain + 0.01])
    decision = json.loads(json.dumps(study.decision(case), allow_nan=False))
    assert decision["status"] == "pass" and decision["supports_extension"] == (gain > 0)


@pytest.mark.parametrize("condition,metric", [("medium", "personal_high"), ("transfer", "medium_hits")])
def test_medium_history_extension_needs_both_phases_and_populations(condition, metric):
    evidence = [_example(c, g) for c in study.REQUIRED for g in study.POPULATIONS]
    weaker = next(case for case in evidence if case["condition"] == condition)
    weaker["metrics"][metric]["vs_v8"].update(delta=0.0, ci95=[-0.01, 0.01])
    weaker["decision"] = study.decision(weaker)
    assert study.require_phase(evidence, weaker["version"], "validation") == 13


def test_decide_combines_suites_without_loading_reviews(monkeypatch, tmp_path, capsys):
    argv = ["script", "--decide"]
    for phase in ("validation", "test"):
        evidence = [dict(_example(c, g), phase=phase) for c in study.CONDITIONS for g in study.POPULATIONS]
        if phase == "validation":
            evidence[-1]["metrics"]["hits"]["vs_v8"].update(delta=0.0, ci95=[-0.01, 0.01])
            evidence[-1]["decision"] = study.decision(evidence[-1])
        path = tmp_path / (phase + ".json")
        path.write_text(json.dumps(evidence))
        argv.extend([f"--{phase}", str(path)])
    monkeypatch.setattr(study, "version", lambda: {"code": "fixed"})
    monkeypatch.setattr(sys, "argv", argv)
    study.main()
    assert json.loads(capsys.readouterr().out) == {"status": "pass", "minimum_history": 6, "maximum_history": 13}


def test_short_suite_reuses_every_vector_and_runs_all_conditions(monkeypatch, capsys):
    calls = []
    groups = list(range(study.BLOCK * (study.CONTROL_BLOCKS + 1)))
    monkeypatch.setattr(study, "load", lambda *args, **kwargs: (groups, {}, {}))
    monkeypatch.setattr(study, "version", lambda: {})
    monkeypatch.setattr(study, "inputs", lambda *args: (calls.append(len(args[0])), {}))
    monkeypatch.setattr(study, "evaluate", lambda rows, *args: (rows, {}))
    monkeypatch.setattr(study, "summarize", lambda rows, *args: {"readers": len(rows)})
    monkeypatch.setattr(study, "vector_digests", lambda *args: {})
    monkeypatch.setattr(sys, "argv", [
        "script", "data", "--cache", "cache", "--population", "books", "--condition", "short-suite",
    ])
    study.main()
    reports = json.loads(capsys.readouterr().out)
    assert calls == [len(groups)]
    assert [r["condition"] for r in reports] == list(study.SHORT)
    assert [r["readers"] for r in reports] == [len(groups)] + [study.CONTROL_BLOCKS * study.BLOCK] * 3
