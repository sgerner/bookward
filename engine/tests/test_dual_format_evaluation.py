"""Scoring, checkpoint, bootstrap and phase gates on synthetic inventories."""

from __future__ import annotations

from argparse import Namespace
import json
from pathlib import Path
import sys

import numpy as np
import pytest

from afterword_engine.ranking import rank_candidates_with_profile
from afterword_engine.read_profile import prepare_read_profile
from afterword_engine.short_neighbors import ShortNeighbors

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import dual_format_evaluation as comparison
import evaluate_dual_format as study
from dual_format_decision import DRAWS, decision, require_validation
from dual_format_evaluation import ARMS, ENDPOINTS, METRICS
from reader_model_data import Trial


def _examples():
    catalog, trials = {}, []
    keys = [f"{i % 2}:work{i}" for i in range(10)]
    for i, key in enumerate(keys):
        catalog[key] = {
            "title": f"Crimson Lanterns {i}", "author": f"New Writer {i}",
            "description": "Magical rivers", "genres": ["Fantasy"],
        }
    for i in range(5):
        h = []
        for j in range(2):
            key = f"{j}:past{i}_{j}"
            catalog[key] = {
                "title": f"Earlier Stories {j}", "author": f"Earlier Writer {i}",
                "description": "", "genres": [],
            }
            h.append(((j + 1) * 86400000, key, 5 - 4 * j))
        trials.append(Trial(h, [(4 * 86400000, keys[2*i+j], 1 + 4*j) for j in range(2)], keys))
    return trials, catalog


@pytest.mark.parametrize("local", [True, False])
def test_controls_modify_only_the_new_evidence(local):
    history = [
        {"title": "Red Lantern", "author": "Ann East", "rating": 5, "id": 5},
        {"title": "Green River", "author": "Billy West", "rating": 1, "id": 6},
    ]
    candidates = [
        {"title": "River", "author": "Billy West", "catalog_confidence": 1., "id": 1},
        {"title": "Red Returns", "author": "Ann East", "catalog_confidence": 1., "id": 2},
    ]
    matrix = np.eye(2)
    profile = prepare_read_profile(history, matrix, exact_words=local, semantic_interests=not local)
    config = comparison.options("native")
    by_name = dict(comparison._rankings(
        profile, candidates, matrix, "local" if local else "bge", config, controls=True,
    ))
    assert set(by_name) == set(ARMS)
    assert all("neighbor_signal" not in r for r in candidates)
    assert all("neighbor_signal" not in r for r in by_name["v10"])
    actual, rotated = by_name["challenger"], by_name["rotated"]
    assert [r["score"] for r in actual] != [r["score"] for r in rotated]
    for current, control in zip(actual, rotated, strict=True):
        for key in ("metadata_confidence", "book_reference", "reader_interest"):
            assert current.get(key) == control.get(key)
    neighbors = ShortNeighbors.fit(profile, config["book_reference"], config["open_catalog"])
    same = comparison._replay_inputs(candidates, actual, neighbors)
    replayed = rank_candidates_with_profile(
        profile, same, matrix, publication_era=False, reader_interests=True, calibrated_topics=local,
        short_local_history_through=6 if local else None, short_semantic_history=not local,
        replay_reference_signals=True, short_neighbors=True,
    )
    assert [r["score"] for r in actual] == [r["score"] for r in replayed]


def test_complete_block_and_resumable_checkpoint(tmp_path, monkeypatch):
    monkeypatch.setattr(comparison, "BLOCK", 5)
    trials, catalog = _examples()
    args = ([trials], catalog, "local", "both", None, None, None, 1, tmp_path, "frozen")
    expected = study._run(*args)
    assert expected[0].shape == (len(ARMS) + 1, len(METRICS))
    info = comparison.summarize(expected, ARMS, 10)
    assert info["readers"] == 5 and info["metrics"]["auc"]["readers"] == 5
    for arm in ARMS:
        row = info["metrics"]
        assert row["books_low"][arm] == row["low"][arm]
        assert row["kindle_high"][arm] == row["hits"][arm]
        assert row["switched_high"][arm] == 0
    monkeypatch.setattr(study, "score_block", lambda *_: pytest.fail("Recomputed a checkpoint"))
    assert np.array_equal(expected, study._run(*args))
    with pytest.raises(ValueError, match="Changed protocol"):
        study._run(*args[:-1], "other")


def test_paired_bootstrap_uses_judged_denominators_not_pool_size(monkeypatch):
    monkeypatch.setattr(comparison, "BLOCK", 2)
    x = np.zeros((2, 3, len(METRICS)))
    x[:, 0] = 2
    x[:, 1:, METRICS.index("hits")] = [[1, 2], [0, 1]]
    x[:, 1:, METRICS.index("judged")] = [[2, 2], [1, 3]]
    result = comparison.summarize(x, ENDPOINTS, 100)["metrics"]
    assert result["hits"]["vs_v10"]["ci95"] == [.5, .5]
    assert result["high_share"]["v10"] == pytest.approx(1/3)
    assert result["high_share"]["challenger"] == pytest.approx(3/5)
    assert result["high_share"]["vs_v10"]["delta"] == pytest.approx(3/5 - 1/3)


def _passing():
    inputs = {"backend": "local", "code": "a"}
    def cell(groups):
        metrics = {}
        for k in (*METRICS, *comparison.RATES):
            benefit = k not in ("low", "low_share")
            value = .04 if benefit else -.001
            entry = {a: .3 for a in ARMS}
            entry.update(challenger=.3 + value, readers=groups * 60)
            for arm in ARMS[:-1]:
                entry[f"vs_{arm}"] = {
                    "delta": value, "ci95": [value - .002, value + .002], "draws": DRAWS,
                }
            metrics[k] = entry
        return {"metrics": metrics, "groups": groups, "readers": groups * 60, "draws": DRAWS}

    counts = {"single_raw": 30_000, "single_3_1_blocks": 180}
    panels = {"single": cell(180), "sparse": cell(90), "both": cell(540), "first": cell(280), "later": cell(260)}
    for h, n in zip(range(2, 7), (140, 140, 140, 100, 20), strict=True):
        panels[f"history_{h}"] = cell(n)
        counts[f"both_{h}_1_blocks"] = n
    return {"phase": "validation", "sampling": counts, "panels": panels, "inputs": inputs}


def test_recompute_validation_and_refuse_incomplete_or_different_backends():
    report = _passing()
    inputs = report["inputs"]
    assert decision(report, inputs, "validation")["pass"] is True
    require_validation(report, inputs)
    with pytest.raises(ValueError, match="Different"):
        require_validation(report, dict(inputs, backend="small"))
    report["panels"]["both"]["metrics"]["auc"]["vs_v10"]["ci95"][0] = -.02
    report["decision"] = {"pass": True}
    with pytest.raises(ValueError, match="Validation failed"):
        require_validation(report, inputs)
    del report["panels"]["single"]
    with pytest.raises(ValueError, match="Missing"):
        require_validation(report, inputs)


def test_failed_gate_keeps_test_accounts_closed(tmp_path, monkeypatch):
    report = _passing()
    report["panels"]["both"]["metrics"]["low"]["vs_v10"]["ci95"][1] = .02
    path = tmp_path / "report.json"
    path.write_text(json.dumps(report))
    monkeypatch.setattr(study, "sample", lambda *_: pytest.fail("Opened test data"))
    monkeypatch.setattr(study, "inputs_version", lambda *_: report["inputs"])
    with pytest.raises(ValueError, match="Validation failed"):
        study.study(Namespace(backend="local", phase="test", validation=path, amazon=tmp_path))


@pytest.mark.parametrize(("key", "value", "panel"), [
    ("single_raw", 23999, "single"),
    ("both_6_1_blocks", 7, "history_6"),
    ("both_4_1_blocks", 0, "both"),
])
def test_short_sample_records_a_failure_before_scoring(tmp_path, monkeypatch, key, value, panel):
    report = _passing()
    counts = dict(report["sampling"], **{key: value})
    monkeypatch.setattr(study, "sample", lambda *_: ({}, {}, counts, "sample"))
    monkeypatch.setattr(study, "inputs_version", lambda *_: report["inputs"])
    monkeypatch.setattr(study, "_evaluate", lambda *_: pytest.fail("Scored an incomplete sample"))
    result = study.study(Namespace(backend="local", phase="validation", validation=None, amazon=tmp_path))
    assert result["panels"] == {} and result["decision"]["pass"] is False
    assert panel in result["decision"]["failures"]
    with pytest.raises(ValueError, match="Validation failed"):
        require_validation(json.loads(json.dumps(result, allow_nan=False)), report["inputs"])


@pytest.mark.parametrize(("arm", "low", "upper", "qualifies"), [
    ("neutral", .0001, .001, False),
    ("rotated", .0001, .001, True),
    ("rotated", .0011, .003, False),
    ("rotated", .0005, .0041, False),
])
def test_rating_control_limits(arm, low, upper, qualifies):
    report = _passing()
    metric = report["panels"]["both"]["metrics"]["low"]
    metric[arm] = metric["challenger"] - low
    metric["vs_" + arm].update(delta=low, ci95=[-.001, upper])
    result = decision(report, report["inputs"], "validation")
    assert json.loads(json.dumps(result, allow_nan=False))["pass"] is qualifies


def test_missing_preference_support_cannot_pass():
    report = _passing()
    del report["panels"]["both"]["metrics"]["avoid_low_auc"]
    result = decision(report, report["inputs"], "validation")
    assert not result["pass"] and "insufficient support for avoid_low_auc" in result["failures"]["both"]
