"""Offline contracts for the first-history comparison, using artificial readers only."""
from __future__ import annotations

import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import evaluate_first_history as study
import first_history_decision as gate
from evaluate_reader_ranking import DAY_MS
from first_history_data import BLOCK
from reader_model_data import Trial


def _inventory(size, *, timed=True):
    targets = 3 if size == 6 else 2
    books = {}
    pool = [f"Choice{i}y{j}" for i in range(BLOCK) for j in range(targets)]
    trials = []
    for i in range(BLOCK):
        history = []
        for j in range(size - targets):
            key = f"Prior{i}b{j}"
            history.append((DAY_MS * (j + 1) if timed else None, key, (5 if i % 2 == j % 2 else 1)))
            books[key] = dict(title=f"{key} sailing", author=f"Sailor{i}", genres=["Adventure"], description="")
        target = []
        for j in range(targets):
            key = pool[targets * i + j]
            books[key] = dict(
                title=f"Coast {key}", author=f"Sailor{i}" if not j else f"Poet{key}",
                genres=["Adventure"] if j else [], description="sailing " + "buoy " * (j + 12),
            )
            target.append((DAY_MS * (j + 8) if timed else None, key, (5, 1, 3)[j]))
        trials.append(Trial(history, target, pool))
    return trials, books


@pytest.mark.parametrize(("size", "condition"), [
    (3, "native"), (4, "sparse"), (5, "native"), (6, "masked"),
    (6, "no-reference"), (3, "transfer"), (4, "permuted"),
])
def test_paired_inventory_and_serializable_aggregate(size, condition):
    transfer = condition == "transfer"
    trials, catalog = _inventory(size, timed=not transfer)
    cell, records = study.evaluate(
        "crossing" if transfer else "books", size, trials, catalog, {}, condition, draws=32,
    )
    targets = len(trials[0].target)
    assert cell["counts"]["targets"] == BLOCK * targets
    assert cell["counts"]["positions"] == BLOCK * BLOCK * targets
    assert cell["counts"]["history"] == BLOCK * (size - targets)
    assert len(records) == BLOCK
    assert cell["metrics"]["auc"]["vs_v10"]["draws"] == 32
    assert "personal_high" in records[0]["challenger"]
    if condition == "native":
        assert set(records[0]) == set(study.ARMS)
        assert cell["counts"]["demoted"] + cell["counts"]["promoted"] > 0
    else:
        assert set(records[0]) == {"v10", "challenger"}
    assert "Sailor" not in json.dumps(cell, allow_nan=False)


def test_permuted_preserves_books_and_uses_next_readers_stars(monkeypatch):
    trials, catalog = _inventory(3)
    before = [list(t.history) for t in trials]
    seen = []
    original = study.prepare_read_profile

    def observed(history, *args, **kwargs):
        seen.append((history[0]["title"], history[0]["rating"]))
        return original(history, *args, **kwargs)

    monkeypatch.setattr(study, "prepare_read_profile", observed)
    study.evaluate("kindle", 3, trials, catalog, {}, "permuted", draws=5)
    assert seen == [
        (catalog[earlier[0][1]]["title"], before[(i + 1) % BLOCK][0][2])
        for i, earlier in enumerate(before)
    ]
    assert [t.history for t in trials] == before


def test_incomplete_group_or_misaligned_pool_is_rejected():
    trials, catalog = _inventory(4)
    with pytest.raises(ValueError, match="Invalid first-history"):
        study.evaluate("books", 4, trials[1:], catalog, {}, "native")
    trials[0].pool = list(reversed(trials[0].pool))
    with pytest.raises(ValueError, match="ownership"):
        study.evaluate("books", 4, trials, catalog, {}, "no-reference")


def test_transfer_assigns_isbn_before_grouping_and_keeps_sizes_separate(monkeypatch):
    def samples(directory, phase, minimum, maximum):
        assert phase == "test" and (minimum, maximum) == (3, 6)
        return [[(None, str(i), 4) for i in range(n)] for n in (3, 4, 5, 6)], {"0306406152": {}}

    def prepare(accounts, catalog, **kwargs):
        assert catalog["0306406152"]["isbn13"] == "9780306406157"
        assert len(accounts) == 1 and len(accounts[0][1]) == kwargs["minimum"]
        assert not kwargs["timed"]
        return [], {}

    monkeypatch.setattr(study, "bookcrossing_by_size", samples)
    monkeypatch.setattr(study, "prepare", prepare)
    assert [row[0] for row in study._transfer(None)] == [3, 4, 6]


def test_equal_panels_and_comparable_auc_denominators():
    def row(gain):
        return {
            name: dict.fromkeys(gate.CONTRASTS, gain if name == "challenger" else 0)
            for name in study.ARMS
        }

    data = {
        (source, size): [row(1 if source == "books" else 0) for _ in range(BLOCK * size)]
        for source in study.POPULATIONS for size in gate.PRIMARY
    }
    result = gate.contrasts(data, draws=40)
    for control in ("v10", "word", "personal"):
        assert result["hits"][f"vs_{control}"] == {"delta": .5, "draws": 40, "ci95": [.5, .5]}
    data["books", 3][0]["personal"]["auc"] = None
    with pytest.raises(ValueError, match="Inconsistent"):
        gate.contrasts(data, draws=10)
    data["books", 3].pop()
    with pytest.raises(ValueError, match="Partial"):
        gate.contrasts(data, draws=10)


def _effect(delta):
    return {"draws": 2000, "delta": delta, "ci95": [delta - .001, delta + .001]}


def _pass(phase="validation"):
    def metrics():
        return {
            key: {"vs_v10": _effect(0 if key == "low" else .02), "readers": 2000}
            for key in gate.CONTRASTS
        }

    cells = []
    for source, size, condition in gate.comparisons(phase):
        targets = 3 if size == 6 else 2
        cells.append({
            "raw": size, "population": source, "condition": condition, "readers": 2000,
            "blocks": 100, "draws": 2000, "metrics": metrics(), "rates": {"low": {"vs_v10": _effect(0)}},
            "sampling": {"selected_blocks": 100, "selected_before_exclusions": 3000, "eligible_before_cap": 3000},
            "counts": {"history": 2000 * (size - targets), "targets": 2000 * targets,
                       "positions": 2000 * BLOCK * targets},
        })
    balanced = metrics()
    balanced["hits"].update(vs_word=_effect(.015), vs_personal=_effect(-.01))
    balanced["auc"]["vs_personal"] = _effect(.003)
    balanced["avoid_low_auc"]["vs_personal"] = _effect(.002)
    return {"phase": phase, "inputs": {}, "cells": cells, "balanced": balanced}


@pytest.mark.parametrize("phase", ["validation", "test"])
def test_complete_panel_roster_and_phase_lock(phase):
    report = _pass(phase)
    assert gate.decision(report, {}, phase)["passed"]
    with pytest.raises(ValueError, match="fingerprint"):
        gate.decision(report, {"code": "changed"}, phase)
    report["cells"][-1] = report["cells"][0]
    with pytest.raises(ValueError, match="duplicate"):
        gate.decision(report, {}, phase)


@pytest.mark.parametrize(("key", "base", "delta"), [
    ("hits", "v10", .011), ("low", "v10", .005), ("auc", "v10", .0019),
    ("observed_mean", "v10", -.001), ("avoid_low_auc", "v10", -.001),
    ("hits", "word", .001), ("hits", "personal", -.021),
    ("auc", "personal", 0), ("avoid_low_auc", "personal", -.001),
])
def test_aggregate_or_attribution_failure_overrides_claimed_pass(key, base, delta):
    report = _pass()
    report["decision"] = {"passed": True}
    report["balanced"][key][f"vs_{base}"] = _effect(delta)
    assert not gate.decision(report, {}, "validation")["passed"]


@pytest.mark.parametrize(("condition", "metric", "delta"), [
    ("native", "net_hits", 0), ("masked", "low", .01),
    ("sparse", "filtered_high", -.01), ("no-reference", "auc", -.004),
    ("transfer", "observed_mean", -.01),
])
def test_primary_and_safety_vetoes(condition, metric, delta):
    report = _pass("test")
    cell = next(c for c in report["cells"] if c["condition"] == condition)
    cell["metrics"][metric]["vs_v10"] = _effect(delta)
    assert not gate.decision(report, {}, "test")["passed"]


def test_validation_fails_before_test_inputs_are_opened(tmp_path, monkeypatch, capsys):
    report = _pass()
    report["cells"][0]["sampling"]["selected_before_exclusions"] = 2999
    path = tmp_path / "validation.json"
    path.write_text(json.dumps(report))
    monkeypatch.setattr(study, "load", lambda *_: pytest.fail("opened test data"))
    args = SimpleNamespace(phase="test", validation=path, amazon=tmp_path, crossing=tmp_path)
    with pytest.raises(ValueError, match="Validation did not pass"):
        study.study(args, {})
    monkeypatch.setattr(study, "inputs_version", lambda: {})
    monkeypatch.setattr(sys, "argv", ["study", "--decide", "--validation", str(path)])
    with pytest.raises(SystemExit) as error:
        study.main()
    assert error.value.code == 1
    assert not json.loads(capsys.readouterr().out)["validation"]["passed"]
