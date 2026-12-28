"""The held-out study must fail closed before loading any test histories."""
from copy import deepcopy
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import evaluate_reader_response as study
from reader_response_decision import CELLS, DRAWS, SHUFFLES, decision, require_validation


def _effect(x):
    return {"delta": x, "ci95": [x - .01, x + .01], "draws": DRAWS}


def _report(backend="local"):
    cells = []
    for panel, condition in CELLS:
        metrics = {}
        for metric in (
            "hits", "personal_high", "new_author_hits", "filtered_high", "low", "auc", "five_star_auc",
            "avoid_low_auc", "observed_mean", "long_hits", "long_auc", "singleton_hits",
        ):
            metrics[metric] = {
                "readers": 1200, "vs_v10": _effect(0 if metric == "low" else .08),
                "vs_shuffled": _effect(.02),
            }
        cells.append({
            "panel": panel, "condition": condition, "readers": 1200, "blocks": 120, "draws": DRAWS,
            "shuffles": SHUFFLES if (panel, condition) == CELLS[0] else 0,
            "sampling": {"selected_blocks": 120, "selected_readers": 1200},
            "metrics": metrics, "rates": {"low": {"vs_v10": _effect(0)}},
            "counts": {"targets": 14400},
            "vectors": {"history": "a", "catalog": "b"} if backend == "bge" else {},
        })
    expected = {"code": "frozen", "backend": backend}
    report = {"phase": "validation", "inputs": expected, "cells": cells}
    report["decision"] = decision(report, expected, "validation")
    return report


def test_change_to_registered_criteria_invalidates_validation(tmp_path, monkeypatch):
    monkeypatch.setattr(study, "ROOT", tmp_path / "engine")
    monkeypatch.setattr(study, "pinned_inputs", lambda: {"code": "same"})
    plan = tmp_path / "docs" / "established-reader-study.md"
    plan.parent.mkdir()
    plan.write_text("Frozen decision")
    report = _report()
    report["inputs"] = study.inputs_version("local")
    require_validation(report, study.inputs_version("local"))
    plan.write_text("Different decision")
    with pytest.raises(ValueError, match="Incompatible"):
        require_validation(report, study.inputs_version("local"))


@pytest.mark.parametrize("backend", ["local", "bge"])
def test_requires_matching_validation_with_every_group(backend):
    report = json.loads(json.dumps(_report(backend), allow_nan=False))
    expected = report["inputs"]
    require_validation(report, expected)
    with pytest.raises(ValueError):
        require_validation(report, {**expected, "code": "changed"})
    with pytest.raises(ValueError):
        require_validation({**report, "phase": "development"}, expected)
    with pytest.raises(ValueError):
        require_validation({**report, "cells": report["cells"][:-1]}, expected)
    report["cells"][0]["blocks"] = 119
    with pytest.raises(ValueError):
        require_validation(report, expected)


def test_cannot_use_different_history_vectors_for_stress():
    report = _report("bge")
    report["cells"][1]["vectors"]["history"] = "changed"
    with pytest.raises(ValueError, match="Mismatched"):
        require_validation(report, report["inputs"])


@pytest.mark.parametrize("index,metric,base,value", [
    (0, "hits", "v10", .05), (0, "low", "v10", .021),
    (0, "personal_high", "v10", .059), (0, "auc", "v10", -.0001),
    (0, "hits", "shuffled", 0), (0, "auc", "shuffled", 0),
    (0, "singleton_hits", "v10", 0),
    (0, "avoid_low_auc", "v10", -.005), (0, "observed_mean", "v10", -.011),
    (0, "new_author_hits", "v10", -.001), (0, "filtered_high", "v10", -.001),
    (0, "long_hits", "v10", -.02), (0, "long_auc", "v10", -.02),
    (1, "hits", "v10", -.02), (2, "five_star_auc", "v10", -.02), (3, "filtered_high", "v10", -.02),
])
def test_decision_is_recomputed_instead_of_trusting_pass_flag(index, metric, base, value):
    report = _report()
    report["cells"][index]["metrics"][metric]["vs_" + base] = _effect(value)
    with pytest.raises(ValueError):
        require_validation(report, report["inputs"])


@pytest.mark.parametrize("index,metric,lower", [
    (0, "new_author_hits", -.051), (1, "filtered_high", -.051),
    (2, "hits", -.051), (1, "auc", -.011),
    (3, "new_author_hits", -.151), (3, "auc", -.031),
])
def test_uncertainty_can_veto_a_positive_point_estimate(index, metric, lower):
    report = _report()
    report["cells"][index]["metrics"][metric]["vs_v10"]["ci95"][0] = lower
    result = decision(report, report["inputs"], "validation")
    assert not result["pass"]
    assert "cannot rule out material loss" in str(result["failures"])


def test_fails_closed_on_empty_transfer_or_unsupported_comparison():
    for change in ("empty", "auc", "draws", "long", "share"):
        report = _report()
        transfer = report["cells"][-1]
        if change == "empty":
            transfer.update(readers=0, blocks=0, counts={}, metrics={}, rates={})
        elif change == "auc":
            transfer["metrics"]["auc"]["readers"] = 29
        elif change == "long":
            report["cells"][0]["metrics"]["long_hits"]["readers"] = 99
        elif change == "share":
            transfer["rates"]["low"]["vs_v10"] = _effect(.03)
        else:
            transfer["metrics"]["hits"]["vs_v10"]["draws"] = 20
        assert not decision(report, report["inputs"], "validation")["pass"]


def test_no_test_loading_if_validation_failed(monkeypatch, tmp_path):
    report = _report()
    report["cells"][0]["metrics"]["hits"]["vs_v10"]["delta"] = 0
    validation = tmp_path / "validation.json"
    validation.write_text(json.dumps(report))
    monkeypatch.setattr(study, "inputs_version", lambda backend: report["inputs"])
    monkeypatch.setattr(study, "load", lambda *_: pytest.fail("Loaded the test phase"))
    args = SimpleNamespace(phase="test", backend="local", cache=None, validation=validation)
    with pytest.raises(ValueError):
        study.study(args)


def test_actual_block_is_deterministic_with_no_unobserved_negatives():
    from test_established_reader_data import _examples
    from established_reader_data import prepare_panel

    raw, catalog = _examples(10)
    for item in catalog.values():
        item.update(genres=["Nature"], description="A landscape. " * 20)
    trials, counts = prepare_panel(raw, catalog, "earlier")
    original = deepcopy(trials)
    masked = study._masked(catalog)
    assert all(not row["genres"] for row in masked.values())
    assert 0 < sum(not row["description"] for row in masked.values()) < len(catalog)
    assert all(row["genres"] and row["description"] for row in catalog.values())
    one = study.evaluate("earlier", "native", trials, catalog, counts, draws=12)
    two = study.evaluate("earlier", "native", trials, catalog, counts, draws=12)
    assert one == two and trials == original
    assert one["counts"]["targets"] == 120
    assert one["counts"]["singleton_targets"] == 120
    assert one["counts"]["singleton_high"] == one["counts"]["target_high"]
    assert one["metrics"]["hits"]["readers"] == 10
    assert one["metrics"]["singleton_hits"] == one["metrics"]["hits"]
    assert one["metrics"]["long_hits"]["readers"] == 0
    assert "vs_shuffled" in one["metrics"]["personal_high"]
    assert "vs_shuffled" not in one["rates"]["low"]
    json.dumps(one, allow_nan=False)
