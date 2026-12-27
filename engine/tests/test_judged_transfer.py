"""Regression checks for the all-judged public transfer evaluation."""

from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import evaluate_judged_transfer as study


def _raw(prior, later, recent=0):
    return (
        [f"u,b{i},4,{study.CUTOFF - 1000 + i}\n".encode() for i in range(prior)]
        + [f"u,t{i},3,{study.CUTOFF + i}\n".encode() for i in range(later)]
        + [f"u,r{i},5,{study.V5_CUTOFF + i}\n".encode() for i in range(recent)]
    )


def _trial():
    events = study.eligible_history(_raw(25, 25))
    catalog = {
        key: {"title": f"Volume title {key}", "author": f"Writer {key}", "genres": ["Mystery"], "description": ""}
        for _, key, _ in events
    }
    return study.trial_for(events, catalog), catalog


def test_eligibility_excludes_all_previous_raw_kindle_groups_and_time_ties():
    assert study.eligible_history(_raw(25, 23)) is None
    assert study.eligible_history(_raw(24, 25)) is None
    assert study.eligible_history(_raw(42, 7)) is None
    assert study.eligible_history(_raw(100, 9)) is None
    assert study.eligible_history(_raw(25, 0, 24)) is None
    assert len(study.eligible_history(_raw(25, 1, 23))) == 49
    records = _raw(26, 25) + [f"u,another,2,{study.CUTOFF}\n".encode()]
    assert study.eligible_history(records) == study.eligible_history(records[::-1])


def test_duplicates_and_target_ratings_do_not_determine_inventory():
    trial, catalog = _trial()
    assert len(trial.history) == 25 and len(trial.pool) == 24
    events = study.eligible_history(_raw(25, 25))
    catalog["t0"] = catalog["b2"]
    catalog["t1"] = catalog["t4"]
    current = study.trial_for(events, catalog)
    assert len(current.pool) == 23 and "t0" not in current.pool and "t4" not in current.pool
    changed = study.trial_for([(t, k, 1 if t >= study.CUTOFF else v) for t, k, v in events], catalog)
    assert current.pool == changed.pool
    assert current.rows(catalog) == changed.rows(catalog)
    assert study.trial_for(events[:32], catalog) is None


def test_proxy_requires_five_distinct_earlier_short_accounts_for_each_work():
    votes = [
        (i, [f"{i},a,5,{study.CUTOFF - 4}".encode(), f"{i},b,1,{study.CUTOFF - 2}".encode()])
        for i in range(4)
    ]
    votes.extend([
        (4, [f"4,a,3,{study.CUTOFF - 2}".encode(), f"4,a,1,{study.CUTOFF - 3}".encode()]),
        (5, [f"5,b,1,{study.CUTOFF}".encode()]),
        (6, [f"6,b,2,{study.CUTOFF - 12}".encode()] * 49),
    ])
    assert study.prior_ratings(votes, {b"a", b"b"}) == {"a": (4.6, 5)}
    assert not study.prior_ratings(votes, set())


def test_judged_metrics_handle_ties_and_pair_only_the_same_primary_author(monkeypatch):
    monkeypatch.setattr(study, "diversify_discovery_slate", lambda ordered, vectors: (ordered, {}))
    scored = [{"id": 3, "score": 60}, {"id": 1, "score": 90}, {"id": 2, "score": 60}]
    values = study.measures(
        scored, {}, np.array([4, 1, 5]), np.array(["other", "writer", "writer"]), np.array([False, True, True]),
    )
    assert values["auc"] == values["avoid_low_auc"] == 0.75
    assert values["same_author_auc"] == values["new_author_auc"] == 0.5
    assert values["familiar_author_auc"] is None
    assert values["top3_high"] == 2 and values["top3_low"] == 1
    assert values["top3_mean_stars"] == pytest.approx(10 / 3)


def test_public_comparison_scores_all_judgments_and_rejects_time_leakage():
    trial, catalog = _trial()
    trial.target = [(t, k, i % 5 + 1) for i, (t, k, _) in enumerate(trial.target)]
    result = study.evaluate([trial], catalog, {k: (4.5, 12) for k in trial.pool}, subjects=False, bootstrap=10)
    assert result["readers"] == 1
    assert result["coverage"]["prior_coverage"] == len(trial.pool)
    assert result["base"]["auc"]["readers"] == 1
    assert result["base"]["auc"]["vs_v5"]["ci95"]
    assert result["simulated"]["auc"]["vs_v5_prior"]["ci95"]
    trial.history[0] = study.CUTOFF, "b0", 5
    with pytest.raises(ValueError, match="2020 cutoff"):
        study.evaluate([trial], catalog, {}, subjects=True, bootstrap=0)
