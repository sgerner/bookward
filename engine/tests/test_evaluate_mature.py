"""Synthetic checks for the mature study's paired gates and bootstrap."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from evaluate_mature import _paired_summary
from mature_decision import ARMS, DRAWS, PANELS, decision, require_validation


def _comparison(delta, lo=None, hi=None, readers=800):
    return {"delta": delta, "ci95": [delta if lo is None else lo, delta if hi is None else hi],
            "draws": DRAWS, "readers": readers, "arm_mean": 1., "control_mean": 0.}


def _row(panel, phase):
    blocks = (140 if phase == "test" else 70) if panel == "earlier" else (
        {"incomplete": 16, "books": 20, "books-blocked": 20, "kindle-blocked": 110}[panel]
        if phase == "test" else
        {"incomplete": 8, "books": 10, "books-blocked": 10, "kindle-blocked": 55}[panel]
    )
    width = 10 if panel in ("earlier", "incomplete") else 8
    metrics = {}
    for name in ("hits", "low", "new_author_hits", "filtered_high", "personal_high", "auc", "avoid_low_auc"):
        metrics[name] = {"vs_" + control: _comparison(.05, .01, .08, 800)
                         for control in ("v10", "perm", "choice", "sub")}
    metrics["low"]["vs_v10"] = _comparison(.001, -.002, .01)
    support = 1000 if phase == "test" else 500
    metrics["auc"]["vs_v10"] = _comparison(.01, .001, .02, support)
    metrics["avoid_low_auc"]["vs_v10"] = _comparison(.01, .001, .02, support * 3 // 5)
    if panel != "earlier":
        metrics["hits"]["vs_v10"] = _comparison(.01, -.01, .03)
        metrics["new_author_hits"]["vs_v10"] = _comparison(.01, -.01, .03)
        metrics["auc"]["vs_v10"] = _comparison(.01, -.01, .03)
        metrics["avoid_low_auc"]["vs_v10"] = _comparison(.01, -.01, .03)
    return {"blocks": blocks, "readers": blocks * width, "metrics": metrics,
            "sample": "a" * 64, "sampling": {}}


def _report(phase="validation"):
    inputs = {"fingerprint": "frozen"}
    report = {"phase": phase, "inputs": inputs, "arms": list(ARMS),
              "populations": {panel: _row(panel, phase) for panel in PANELS}}
    report["decision"] = decision(report, inputs, phase)
    return report, inputs


def test_predeclared_gates_accept_valid_synthetic_validation():
    report, inputs = _report()
    assert report["decision"] == {"pass": True, "failures": {}}


def test_test_phase_requires_matching_passing_validation():
    validation, inputs = _report()
    require_validation(validation, inputs)
    test, _ = _report("test")
    assert decision(test, inputs, "test")["pass"]
    test["inputs"] = {"fingerprint": "different"}
    with pytest.raises(ValueError, match="Wrong mature-study"):
        decision(test, inputs, "test")


def test_safety_veto_rejects_significant_low_rating_harm():
    report, inputs = _report()
    report["populations"]["earlier"]["metrics"]["low"]["vs_v10"] = _comparison(.02, .013, .03)
    assert "low-rating harm" in decision(report, inputs, "validation")["failures"]["earlier"]


def test_paired_bootstrap_weights_by_finite_reader_support():
    rows = [
        {"syn": {"auc": .8}, "v10": {"auc": .7}},
        {"syn": {"auc": .6}, "v10": {"auc": .5}},
        {"syn": {"auc": None}, "v10": {"auc": None}},
        {"syn": {"auc": .2}, "v10": {"auc": .1}},
    ]
    result = _paired_summary(rows, [2, 2], "auc", "syn", "v10", seed=1)
    assert result["delta"] == pytest.approx(.1)
    assert result["readers"] == 3
    assert result["draws"] == DRAWS
    assert result["ci95"][0] <= .1 <= result["ci95"][1]


def test_sparse_draws_remain_serializable_and_fail_closed():
    rows = [{"syn": {"auc": x}, "v10": {"auc": x}} for x in (.5, None)]
    effect = _paired_summary(rows, [1, 1], "auc", "syn", "v10", seed=1)
    assert effect["ci95"] == [0., 0.]
    assert 0 < effect["draws"] < .99 * DRAWS
    report, inputs = _report()
    report["populations"]["books"]["metrics"]["auc"]["vs_v10"] = effect
    assert not decision(report, inputs, "validation")["pass"]
    report["populations"]["books"] = {"blocks": 0}
    assert not decision(report, inputs, "validation")["pass"]


def test_control_threshold_is_on_point_estimates():
    report, inputs = _report()
    control = report["populations"]["earlier"]["metrics"]["auc"]
    control["vs_perm"] = _comparison(.001, -.01, .01)
    assert decision(report, inputs, "validation")["pass"]
    control["vs_perm"] = _comparison(-.006, -.01, .01)
    assert not decision(report, inputs, "validation")["pass"]
