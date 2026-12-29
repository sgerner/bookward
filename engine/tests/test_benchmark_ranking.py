"""A fixed reader panel and a paired PR comparison, without a Git or network dependency."""

from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from benchmark_ranking import LENGTHS, METRICS, ROOT, paired, panel, score


def test_panel_shape_and_labels():
    data = panel()
    for size in LENGTHS:
        assert sum(len(r["history"]) == size for r in data["readers"]) == 128
    for row in data["readers"]:
        history = {k for k, _ in row["history"]}
        pool = set(row["pool"])
        assert len(history) == len(row["history"])
        assert history.isdisjoint(pool)
        assert len(pool) == len(row["pool"]) == 120
        assert history | pool <= data["catalog"].keys()
        assert len(row["ratings"]) == 24
        assert row["ratings"].keys() <= pool
        assert set(row["ratings"].values()) <= {1, 2, 3, 4, 5}


def test_paired_intervals_and_missing_support():
    base = [[1, 0, 0, 1, None, .5], [3, 1, 2, 4, .7, .6]]
    head = [[2, 0, 1, 2, None, .5], [4, 0, 3, 5, .6, .6]]
    report = paired(base, head)
    assert report["hits"]["ci95"] == [1., 1.]
    assert report["low"]["delta"] == -.5
    assert report["auc"]["n"] == 1
    assert report["auc"]["delta"] == pytest.approx(-.1)
    assert paired(base[:1], head[:1])["auc"] == {"n": 0}
    with pytest.raises(ValueError, match="support"):
        paired(base, head[::-1])


@pytest.mark.parametrize("references", [True, False])
def test_local_panel_runs(references, monkeypatch):
    monkeypatch.setattr(sys, "path", sys.path.copy())
    rows = score(ROOT / "engine", references, 1, False)
    assert len(rows) == len(LENGTHS)
    for row in rows:
        assert len(row) == len(METRICS)
        high, low, new, judged, *_ = row
        assert 0 <= new <= high <= high + low <= judged <= 8


def test_paired_gate_direction_noise_and_diagnostics():
    base = [[3, 1, 2, 5, .8, .7]] * 128
    worse = [[2, 2, 1, 4, .6, .5]] * 128
    for name, metric in paired(base, worse, test_quality=True).items():
        if name == "judged":
            assert "adjusted_p" not in metric
        else:
            assert metric["adjusted_p"] < .05
    # Seven unanimous losses have unadjusted p ~ 0.008, above the family cut-off.
    for other in [base, worse[:1] + base[1:], worse[:7] + base[7:]]:
        assert all(row.get("adjusted_p", 1) > .05 for row in paired(base, other, test_quality=True).values())
    assert all(row.get("adjusted_p", 1) == 1 for row in paired(worse, base, test_quality=True).values())
    assert all("adjusted_p" not in row for row in paired(base, worse).values())
