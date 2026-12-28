"""Synthetic checks for the offline longer-history comparison."""
from pathlib import Path
import sys

import numpy as np
import pytest

from afterword_engine.ranking import rank_candidates_with_profile
from afterword_engine.read_profile import prepare_read_profile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import mature_challenger as experiment
from reader_model_data import Trial

OCEAN = "ocean sailor storm coral lagoon navigator dolphin anchor maritime tidal " * 3
WOODS = "forest maple cedar acorn pine squirrel fern river blossom willow " * 3
VALLEY = "mountain valley ridge summit glacier avalanche boulder cliff stone granite " * 3


def _sample(size=25):
    history = [(i * 86400000, f"r{i}", (5, 1, 3, 4, 2)[i % 5]) for i in range(size)]
    pool = [f"q{i}" for i in range(5)]
    trial = Trial(history, [], pool)
    catalog = {
        key: {"title": f"Cloud {key}", "author": f"Writer {key}", "genres": [], "description": ""}
        for key in [k for _, k, _ in history] + pool
    }
    for key, summary in {
        "r0": OCEAN, "r1": WOODS, "r3": VALLEY,
        "q0": OCEAN, "q1": WOODS, "q2": VALLEY, "q3": OCEAN,
    }.items():
        catalog[key]["description"] = summary
    reads, candidates = trial.rows(catalog)
    candidates[3]["book_reference"] = {"match": "work", "points": -3.}
    vectors = {k: np.array([1., i % 4, i % 3]) for i, k in enumerate(catalog)}
    return trial, catalog, reads, candidates, vectors


def _rank(sample, *, dense=False, seed=0):
    trial, catalog, reads, candidates, vectors = sample
    return experiment.rank_arms(
        trial, reads, candidates, experiment.synopsis_index(catalog), seed,
        {"replay_reference_signals": True}, vectors, vectors,
        *([vectors, vectors] if dense else []),
    )


@pytest.mark.parametrize("dense", [False, True])
def test_baseline_uses_unmodified_ranker_and_same_candidate_order(dense):
    sample = _sample()
    trial, _, reads, candidates, vectors = sample
    arms = _rank(sample, dense=dense)
    profile = prepare_read_profile(
        reads, [vectors[k] for _, k, _ in trial.history],
        exact_words=not dense, semantic_interests=dense,
    )
    baseline = rank_candidates_with_profile(
        profile, candidates, np.stack([vectors[k] for k in trial.pool]),
        reader_interests=True, replay_reference_signals=True, publication_era=False,
        short_semantic_history=dense, calibrated_topics=not dense,
        min_personal_ratings=None if dense else 10,
    )
    assert arms["v10"] == baseline
    assert tuple(arms) == experiment.ARMS
    for rows in arms.values():
        assert [r["id"] for r in rows] == [1, 2, 3, 4, 5]
        assert all(abs(a["score"] - b["score"]) <= 6.01 for a, b in zip(rows, baseline))
        assert rows[3]["book_reference"] == candidates[3]["book_reference"]
    assert arms["syn"][0]["score"] > arms["sub"][0]["score"]
    assert arms["syn"][1]["score"] < arms["sub"][1]["score"]
    # r3 is masked, q3 has a work match and q4 has no description.
    for arm in ("syn", "perm", "choice"):
        assert arms[arm][2:] == arms["sub"][2:]


def test_seed_only_affects_permuted_synopsis_ratings_and_targets_never_enter_scores():
    sample = _sample()
    a = _rank(sample)
    sample[0].target = [(99 * 86400000, "q0", 1)]
    assert a == _rank(sample)
    b = _rank(sample, seed=4)
    assert a["perm"] != b["perm"]
    for arm in ("v10", "syn", "sub", "choice"):
        assert a[arm] == b[arm]


def test_partial_dense_inputs_rejected():
    trial, catalog, reads, candidates, vectors = _sample()
    with pytest.raises(ValueError, match="both dense"):
        experiment.rank_arms(
            trial, reads, candidates, experiment.synopsis_index(catalog), 0, {}, vectors, vectors, vectors,
        )


def test_no_synopsis_vocabulary_and_short_histories():
    sample = _sample()
    for item in sample[1].values():
        item["description"] = "book fiction story edition " * 8
    arms = _rank(sample)
    assert arms["syn"] == arms["sub"] == arms["perm"] == arms["choice"]
    for dense in (False, True):
        arms = _rank(_sample(24), dense=dense)
        assert all(rows == arms["v10"] for rows in arms.values())


@pytest.mark.parametrize(("dense", "expected"), [
    (False, {
        "v10": [53.0, 52.9, 53.0, 50.0, 52.8],
        "syn": [56.2, 50.9, 53.6, 49.1, 53.8],
        "sub": [53.6, 53.5, 53.6, 49.1, 53.8],
        "perm": [50.9, 56.1, 53.6, 49.1, 53.8],
        "choice": [54.8, 54.7, 53.6, 49.1, 53.8],
    }),
    (True, {
        "v10": [58.1, 56.2, 60.4, 54.0, 56.1],
        "syn": [62.0, 55.4, 60.1, 53.1, 58.9],
        "sub": [59.3, 58.0, 60.1, 53.1, 58.9],
        "perm": [56.7, 60.5, 60.1, 53.1, 58.9],
        "choice": [60.6, 59.1, 60.1, 53.1, 58.9],
    }),
])
def test_slate_scores_match_development_formula(dense, expected):
    # Calculated independently with the original development feature tables.
    arms = _rank(_sample(), dense=dense)
    assert {arm: [r["score"] for r in rows] for arm, rows in arms.items()} == expected


def test_only_recent_128_summaries_enter_fit_and_choice_ignores_rating_values():
    trial, catalog, reads, _, _ = _sample(129)
    index = experiment.synopsis_index(catalog)

    def points():
        ones = np.ones(len(trial.pool))
        return experiment._synopsis_points(trial, reads, index, 0, ones, ones)

    first = points()
    assert first["choice"][0] == 0 and first["choice"][1] > 0
    reads[1]["rating"] = 5
    second = points()
    assert first["syn"][1] < 0 < second["syn"][1]
    np.testing.assert_array_equal(first["choice"], second["choice"])
