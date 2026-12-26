"""Prolific public study uses only day-safe prior history and inventory."""
from copy import deepcopy
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import evaluate_prolific_transfer as study


def _catalog(n):
    return {str(i): {"title": f"Title {i}", "author": f"Author {i}", "genres": [], "description": ""}
            for i in range(n)}


def _sample():
    catalog = _catalog(180)
    history = [(study.START + i * 1000, str(i), 5) for i in range(25)]
    target = [(study.CUTOFF + i * 1000, str(i), 4) for i in range(25, 49)]
    # Inventory exists in 2019, independently of the future target labels.
    inventory = [(study.START + i * 1000, str(i), 3) for i in range(25, 170)]
    return [history + target, inventory], catalog


def test_fixed_cutoff_prior_inventory_and_pool_are_deterministic():
    histories, catalog = _sample()
    stage = study.prepare(histories, catalog)
    assert stage == study.prepare(histories, catalog)
    assert stage["phase"] == "validation" and stage["counts"]["eligible_25"] == 1
    sample = stage["trials"][0]
    assert len(sample["history"]) == 25 and len(sample["target"]) == study.TARGETS
    assert len(sample["pool"]) == 120
    assert all(e[0] < study.CUTOFF for e in sample["history"])
    assert all(e[0] >= study.CUTOFF for e in sample["target"])
    assert {e[1] for e in sample["target"]} <= set(sample["pool"])
    assert not {e[1] for e in sample["history"]} & set(sample["pool"])
    study._validate(stage)


def test_temporal_manifest_rejects_leakage_and_wrong_partition():
    histories, catalog = _sample()
    stage = study.prepare(histories, catalog)
    for mutate in (
        lambda s: s.update(phase="test"),
        lambda s: s["trials"][0]["history"].__setitem__(0, (study.CUTOFF, "0", 5)),
        lambda s: s["trials"][0]["pool"].__setitem__(0, "0"),
        lambda s: s["trials"][0]["target"].__setitem__(0, (study.START, "25", 4)),
    ):
        modified = deepcopy(stage)
        mutate(modified)
        with pytest.raises(ValueError):
            study._validate(modified)


def test_insufficient_history_and_inventory_are_never_labeled_negative():
    histories, catalog = _sample()
    assert not study.prepare([histories[0]], catalog)["trials"]
    limited = study.prepare(histories, catalog, limit=1)
    assert len(limited["trials"]) == 1
    with pytest.raises(ValueError):
        study.prepare(histories, catalog, limit=-1)


def test_targets_must_exist_before_boundary_and_same_day_history_is_censored():
    histories, catalog = _sample()
    histories[1] = [event for event in histories[1] if event[1] != "48"]
    assert study.prepare(histories, catalog)["trials"] == []
    histories, catalog = _sample()
    histories[0].append((study.CUTOFF, "170", 5))
    histories[0].sort()
    stage = study.prepare(histories, catalog)
    assert stage["counts"]["same_day_prior_censored"] == 1
    sample = stage["trials"][0]
    assert all(day < sample["cutoff_day"] for day in sample["inventory_first_day"].values())
    broken = deepcopy(stage)
    broken["trials"][0]["inventory_first_day"][broken["trials"][0]["pool"][0]] = sample["cutoff_day"]
    with pytest.raises(ValueError, match="temporal trial"):
        study._validate(broken)


def test_author_scope_includes_all_older_history_and_counts_candidates():
    catalog = _catalog(29)
    catalog["27"]["author"] = catalog["0"]["author"]
    catalog["28"]["author"] = catalog["1"]["author"]
    history = [(study.START + i, str(i), 5) for i in range(27)]
    sample = {"history": history, "pool": ["27", "28", "26"],
              "target": [(study.CUTOFF, "27", 4)]}
    full, counts = study.author_scope(sample, catalog)
    older = study.book_row_author_identity_keys_readonly(catalog["27"])
    assert older & full
    assert counts == {"older_known_author_candidate_slots": 2, "older_known_author_target_slots": 1}


def test_v5_and_v6_share_the_same_history_profile_reference_and_vectors(monkeypatch):
    import numpy as np
    catalog = _catalog(3)
    trial = study.Trial([(study.START, "0", 5), (study.START + 1, "1", 4)],
                        [(study.CUTOFF, "2", 5)], ["2"])
    reads = {"0": np.array([1., 0.]), "1": np.array([0., 1.])}
    queries = {"2": np.array([.5, .5])}
    reference, model, metadata = object(), object(), object()
    profile = object()
    calls = []
    monkeypatch.setattr(study, "_check_rows", lambda *_: None)
    def prepare(rated, vectors, **_kwargs):
        assert [r["rating"] for r in rated] == [5, 4]
        assert vectors[0] is reads["0"] and vectors[1] is reads["1"]
        return profile
    monkeypatch.setattr(study, "prepare_read_profile", prepare)
    def rank(p, candidates, vectors, **options):
        calls.append((p, vectors, options["book_reference"]))
        return [{**candidate, "score": 50} for candidate in candidates]
    monkeypatch.setattr(study, "rank_candidates_with_profile", rank)
    monkeypatch.setattr(study, "diversify_discovery_slate", lambda items, _vectors: (items, {}))
    monkeypatch.setattr(study, "_measures", lambda *_: {"hits": 0})
    result = study.score_one(trial, catalog, reads, queries, reference, model, metadata, subjects=True)
    assert set(result) == {"v5", "v6"}
    assert len(calls) == 2
    assert calls[0][0] is calls[1][0] is profile
    assert calls[0][1] is calls[1][1]
    assert calls[0][2] is calls[1][2] is reference
