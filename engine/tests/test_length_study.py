"""Offline tests of the length comparison. Only synthetic titles and ratings."""
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import evaluate_length as study
import length_study_decision as gate
from evaluate_reader_ranking import DAY_MS
from length_preference import LengthPreference
from length_study_data import BLOCK, TARGETS
from reader_model_data import Trial


@pytest.mark.parametrize(("rated", "pages", "usable"), [
    (9, 9, False), (10, 7, False), (10, 8, True), (16, 8, True),
    (17, 8, False), (40, 20, True), (41, 41, False),
])
def test_eligibility_limits(rated, pages, usable):
    reader = LengthPreference.fit((120 if i < pages else None, 4) for i in range(rated))
    assert (reader is not None) == usable


def test_evidence_is_bounded_reader_relative_and_shrunk_by_coverage():
    examples = [(80, 5)] * 5 + [(500, 1)] * 5
    own = LengthPreference.fit(examples)
    opposite = LengthPreference.fit((p, 6 - r) for p, r in examples)
    partial = LengthPreference.fit(examples + [(None, 4)] * 10)
    no_response = LengthPreference.fit((p, 3) for p, _ in examples)
    assert own and opposite and partial and no_response
    assert own.adjustment(80, 1) > no_response.adjustment(80, 1) > opposite.adjustment(80, 1)
    assert own.adjustment(500, 1) < no_response.adjustment(500, 1) < opposite.adjustment(500, 1)
    assert abs(own.adjustment(80, 1)) <= 3
    assert abs(own.adjustment(500, 0.8)) <= 2.4
    assert partial.adjustment(180, 1) == pytest.approx(own.adjustment(180, 0.5), abs=0.0001)
    for value in (None, 0, False, "120", 11, 2049, 18.5):
        assert own.adjustment(value, 1) == 0.0
    for confidence in (None, -1, 0, 1.1, float("nan")):
        assert own.adjustment(80, confidence) == 0.0
    # Uniformly high or low stars carry identical choice evidence.
    for stars in (1, 5):
        constant = LengthPreference.fit((p, stars) for p, _ in examples)
        assert constant == no_response


def test_apply_does_not_stack_on_already_counted_length_or_work_match():
    reader = LengthPreference.fit([(80, 5), (500, 1)] * 5)
    baseline = [{"id": i, "score": 99.0, "catalog_confidence": 1.0} for i in range(1, 6)]
    baseline[2]["book_reference"] = {"match": "work"}
    baseline[3]["catalog_confidence"] = 0
    sizes = dict(a=80, b=80, c=80, d=80, e=None)
    adjusted = study._apply(baseline, reader, sizes, list(sizes), {"b"})
    assert adjusted[0]["score"] == 100.0
    assert baseline[0]["score"] == 99.0
    assert adjusted[1:] == baseline[1:]
    assert study._apply(baseline, None, sizes, list(sizes), set()) == baseline


def _inventory():
    catalog, events = {}, []
    for reader in range(BLOCK):
        rows = []
        for i in range(10 + TARGETS):
            key = f"work{reader}part{i}"
            catalog[key] = dict(
                title=f"Tales of {key}", author=f"Author {key}", genres=["Mystery"], description="",
                page_count=80 if i % 2 else 500,
            )
            rows.append((DAY_MS * (10000 + i), key, 5 if i % 2 else 1))
        events.append(rows)
    pool = sorted(k for rows in events for _, k, _ in rows[-TARGETS:])
    return [Trial(rows[:-TARGETS], rows[-TARGETS:], pool) for rows in events], catalog, {"blocks": 1}


def test_real_scorer_compares_the_same_inventory_with_and_without_lengths():
    data = _inventory()
    cell, rows = study.evaluate("books", "native", data, draws=32)
    assert cell["counts"]["eligible"] == BLOCK
    assert cell["counts"]["with_target_length"] == BLOCK * TARGETS
    assert cell["counts"]["adjusted"] > 0
    assert set(rows[0]) == set(gate.NATIVE_ARMS)
    assert cell["metrics"]["auc"]["vs_v10"]["draws"] == 32
    assert all(r["v10"]["known_length"] == 8 for r in rows)
    assert any(r["v10"]["auc"] != r["challenger"]["auc"] for r in rows)
    for work in data[1].values():
        work.pop("page_count")
    no_length, other = study.evaluate("books", "native", data, draws=10)
    assert no_length["counts"]["eligible"] == no_length["counts"]["adjusted"] == 0
    for before, after in zip(rows, other, strict=True):
        assert before["v10"]["auc"] == after["v10"]["auc"]
        assert after["v10"]["hits"] == after["challenger"]["hits"]
        assert after["v10"]["auc"] == after["challenger"]["auc"]


def test_stress_conditions_use_stable_catalog_masks_and_complete_groups():
    keys = [str(i) for i in range(400)]
    for condition in ("partial", "skew", "noise", "candidates"):
        counts = {k: study._pages(k, 175, condition) for k in keys}
        assert counts == {k: study._pages(k, 175, condition) for k in reversed(keys)}
        assert study._pages("missing", None, condition) is None
    assert sum(study._pages(k, 800, "skew") is not None for k in keys) > sum(
        study._pages(k, 80, "skew") is not None for k in keys
    )
    rows = list(range((gate.MAX_CONTROL_BLOCKS + 40) * BLOCK))
    selected = study._controls(rows)
    assert selected == study._controls(rows)
    assert len(set(selected)) == gate.MAX_CONTROL_BLOCKS * BLOCK
    for i in range(0, len(selected), BLOCK):
        assert selected[i] % BLOCK == 0
        assert selected[i:i + BLOCK] == list(range(selected[i], selected[i] + BLOCK))


def test_balanced_comparison_weights_catalogs_equally_and_keeps_blocks():
    def block(delta):
        return [{
            name: {m: (delta if name == "challenger" else 0.0) for m in gate.CONTRASTS}
            for name in gate.NATIVE_ARMS
        } for _ in range(BLOCK)]

    records = {"books": block(1.0), "kindle-blocked": block(0) + block(0.4) + block(0.2)}
    summary = gate.equal_catalogs(records)
    paired = summary["hits"]["vs_v10"]
    assert paired["delta"] == pytest.approx(0.6)
    assert paired["draws"] == gate.DRAWS
    assert paired["ci95"] == pytest.approx([0.5, 0.7])
    assert summary["hits"]["readers"] == 4 * BLOCK
    assert json.loads(json.dumps(summary, allow_nan=False)) == summary
    assert not gate.equal_catalogs({"books": records["books"]})


def _stat(delta=0, base="v10"):
    return {"readers": 800, f"vs_{base}": {
        "delta": delta, "ci95": [delta - 0.001, delta + 0.001], "draws": gate.DRAWS,
    }}


def _pass(phase="validation"):
    cells = []
    for panel in (*gate.PANELS, "crossing"):
        if panel == "crossing" and phase != "test":
            continue
        conditions = (("native", *gate.STRESS) if panel in gate.PRIMARY
                      else ("crossing",) if panel == "crossing" else ("native",))
        for condition in conditions:
            cells.append({
                "panel": panel, "condition": condition, "blocks": 100, "readers": BLOCK * 100,
                "draws": gate.DRAWS, "sampling": {"blocks": 100}, "counts": {"eligible": 600},
                "metrics": {
                    name: _stat(0.02 if name in ("hits", "net_hits", "personal_high") else 0)
                    for name in ("hits", "low", "net_hits", "auc", "avoid_low_auc", "observed_mean",
                                 "personal_high", "new_author_hits", "filtered_high", "known_length")
                },
                "rates": {"low": _stat()},
            })
    balance = {
        name: {key: value for control in controls for key, value in _stat(0.02, control).items()}
        for name, controls in gate.CONTRASTS.items()
    }
    return {"phase": phase, "inputs": {"code": "frozen"}, "cells": cells, "balanced": balance}


@pytest.mark.parametrize("phase", ["validation", "test"])
def test_gate_recomputes_verdict_and_requires_every_report(phase):
    report = _pass(phase)
    assert gate.decision(report, report["inputs"], phase)["passed"]
    with pytest.raises(ValueError, match="fingerprint"):
        gate.decision(report, {}, phase)
    report["cells"].pop()
    with pytest.raises(ValueError, match="Missing"):
        gate.decision(report, report["inputs"], phase)


@pytest.mark.parametrize(("metric", "base", "delta"), [
    ("auc", "v10", 0.0019), ("hits", "v10", 0.011), ("personal_high", "v10", 0),
    ("auc", "mean_shuffle", 0), ("auc", "choice", -0.01),
    ("hits", "peer", 0.014), ("hits", "choice", -0.02),
])
def test_combined_minimum_and_control_gates(metric, base, delta):
    report = _pass()
    report["balanced"][metric].update(_stat(delta, base))
    assert not gate.decision(report, report["inputs"], "validation")["passed"]


@pytest.mark.parametrize(("condition", "metric", "delta"), [
    ("native", "low", 0.009), ("partial", "known_length", 0.16), ("skew", "known_length", -0.2),
    ("sparse", "filtered_high", -0.02), ("noise", "new_author_hits", -0.02),
    ("no-reference", "avoid_low_auc", -0.01), ("candidates", "observed_mean", -0.02),
])
def test_no_compensation_for_safety_failures(condition, metric, delta):
    report = _pass()
    cell = next(c for c in report["cells"] if c["condition"] == condition)
    cell["metrics"][metric] = _stat(delta)
    assert not gate.decision(report, report["inputs"], "validation")["passed"]


def test_validation_must_pass_before_test_files_are_opened(tmp_path, monkeypatch):
    report = _pass()
    report["decision"] = {"passed": True}
    report["cells"][0]["metrics"]["auc"]["readers"] = 0
    saved = tmp_path / "validation.json"
    saved.write_text(json.dumps(report))
    monkeypatch.setattr(study, "load", lambda *_: pytest.fail("Test data opened"))
    with pytest.raises(ValueError, match="Validation did not pass"):
        study._study(SimpleNamespace(phase="test", validation=saved), report["inputs"])
    with pytest.raises(ValueError, match="passing validation"):
        study._study(SimpleNamespace(phase="test", validation=None), report["inputs"])


def test_edition_index_rejects_modified_input(tmp_path):
    path = tmp_path / "pages.json"
    path.write_bytes(b"{}")
    with pytest.raises(ValueError, match="edition index"):
        study._edition_index(None, None, path)


@pytest.mark.parametrize("eligible", [0, 1, 3, BLOCK])
def test_peer_controls_never_change_profile_eligibility(eligible):
    trials, catalog, _ = _inventory()
    lengths = {key: book["page_count"] for key, book in catalog.items()}
    for trial in trials[eligible:]:
        for _, key, _ in trial.history:
            lengths[key] = None
    owners, peers = study._profiles(trials, lengths)
    assert owners[eligible:] == peers[eligible:] == [None] * (BLOCK - eligible)
    assert all(peers[i] is owners[(i + 1) % eligible] for i in range(eligible))


def test_shuffle_average_is_paired_before_resampling():
    rows = [{
        name: {m: (i / 10 if name in gate.SHUFFLES else 0.9) for m in gate.CONTRASTS}
        for i, name in enumerate(gate.NATIVE_ARMS)
    } for _ in range(BLOCK)]
    aggregate = gate.equal_catalogs({panel: rows for panel in gate.PRIMARY})
    expected = 0.9 - sum(rows[0][c]["auc"] for c in gate.SHUFFLES) / len(gate.SHUFFLES)
    assert aggregate["auc"]["vs_mean_shuffle"]["delta"] == pytest.approx(expected)


def test_decide_prints_recomputed_failure_and_exits_nonzero(tmp_path, monkeypatch, capsys):
    report = _pass()
    report["cells"][0]["counts"] = {}
    saved = tmp_path / "validation.json"
    saved.write_text(json.dumps(report))
    monkeypatch.setattr(study, "inputs_version", lambda: report["inputs"])
    monkeypatch.setattr(sys, "argv", ["evaluate_length", "--decide", "--validation", str(saved)])
    with pytest.raises(SystemExit) as stopped:
        study.main()
    assert stopped.value.code == 1
    verdict = json.loads(capsys.readouterr().out)
    assert not verdict["validation"]["passed"] and not verdict["adopt"]
