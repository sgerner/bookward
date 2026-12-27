"""Offline collaborative baselines must honor reader and target boundaries."""
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import reader_factor_experiments as model


def test_step_accumulates_duplicate_gradients():
    actual = np.zeros((4, 2), dtype=np.float32)
    indices = np.array([2, 1, 2])
    change = np.array([[1, 2], [3, 4], [5, 6]], dtype=np.float32)
    model._step(actual, indices, change)
    np.testing.assert_array_equal(actual, [[0, 0], [3, 4], [6, 8], [0, 0]])


def test_leave_target_out_reader_mean_and_item_intercept():
    votes = np.array([[10, 1, 5], [10, 4, 2], [20, 1, 1], [20, 7, 4]])
    users, works, ratings = model._training_arrays(votes, 9)
    values, means = model._signed_ratings(users, works, ratings, 9)
    modified = ratings.copy()
    modified[0] = 3
    changed_values, changed_means = model._signed_ratings(users, works, modified, 9)
    # The target changes its own signed residual, but not the target's
    # leave-target-out baseline. A peer's residual uses only the other vote.
    assert means[0] == pytest.approx(changed_means[0])
    assert changed_values[0] - values[0] == pytest.approx(-2)
    assert changed_values[2] != values[2]


def test_reader_baselines_are_independent_and_leave_out_each_target():
    votes = np.array([[10, 1, 5], [10, 2, 3], [90, 4, 1], [90, 7, 5]])
    users, works, ratings = model._training_arrays(votes, 7)
    _, means = model._signed_ratings(users, works, ratings, 7)
    np.testing.assert_allclose(means, [-.5, 1.5, 1.5, -2.5])


def test_bpr_does_not_treat_observed_books_as_negative_alternatives():
    # Every reader observed every work, even the lower rating. No valid pair
    # remains, so optimization cannot change the seeded initialization.
    votes = np.array([[10, 1, 5], [10, 3, 1], [90, 1, 1], [90, 3, 5]])
    baseline = model.bayesian_pairs(votes, 5, width=4, epochs=0)
    trained = model.bayesian_pairs(votes, 5, width=4, epochs=4)
    np.testing.assert_allclose(trained, baseline)
    different_dislike = votes.copy()
    different_dislike[votes[:, 2] == 1, 2] = 2
    np.testing.assert_allclose(model.bayesian_pairs(different_dislike, 5, width=4, epochs=4), trained)


def test_models_are_deterministic_and_support_noncontiguous_ids():
    votes = np.array([[10, 1, 5], [10, 4, 2], [20, 4, 5], [20, 7, 4],
                      [99, 7, 5], [99, 1, 1]])
    a = model.bayesian_pairs(votes, 9, width=3, epochs=2)
    assert a.shape == (9, 3) and np.isfinite(a).all()
    np.testing.assert_array_equal(a, model.bayesian_pairs(votes, 9, width=3, epochs=2))
    left, right = model.rating_interactions(votes, 9, width=3, epochs=2)
    assert left.shape == right.shape == (9, 3)
    assert np.isfinite(left).all() and np.isfinite(right).all()
    again = model.rating_interactions(votes, 9, width=3, epochs=2)
    np.testing.assert_array_equal(left, again[0])
    np.testing.assert_array_equal(right, again[1])


def test_interleaved_users_keep_within_reader_transition_order():
    # The file order is chronological within each user, but users interleave.
    votes = np.array([[10, 1, 5], [20, 4, 5], [10, 2, 5],
                      [20, 5, 5], [10, 3, 5], [20, 6, 5]])
    cols, weights = model.next_work(votes, 8, limit=4)
    edges = [{int(c) + 1: float(w) for c, w in zip(row, vals, strict=True) if w > 0}
             for row, vals in zip(cols, weights, strict=True)]
    assert set(edges[0]) == {2, 3}
    assert edges[0][2] > edges[0][3]
    assert set(edges[3]) == {5, 6}
    assert 4 not in edges[0] and 1 not in edges[3]
    assert cols.shape == weights.shape == (8, 4)
    assert not edges[2] and not edges[5]


def test_rating_interactions_reject_duplicate_user_work():
    votes = np.array([[10, 1, 5], [10, 1, 4], [10, 3, 2]])
    with pytest.raises(ValueError, match="one rating"):
        model.rating_interactions(votes, 3, width=2, epochs=1)


@pytest.mark.parametrize("function", [model.bayesian_pairs, model.rating_interactions, model.next_work])
@pytest.mark.parametrize("votes", [
    np.array([[1, 1, 5], [1, 1, 4]]),
    np.array([[1, 0, 5]]), np.array([[1, 4, 5]]),
    np.array([[0, 1, 5]]), np.array([[1, 1, 0]]),
    np.array([[1., 1., 5.]]), np.empty((0, 3), dtype=int),
])
def test_all_factor_models_reject_invalid_training_votes(function, votes):
    with pytest.raises(ValueError):
        function(votes, 3)


def test_bpr_all_unliked_returns_neutral_factors():
    votes = np.array([[1, 1, 1], [1, 2, 2], [2, 2, 3]])
    np.testing.assert_array_equal(model.bayesian_pairs(votes, 3, width=3), np.zeros((3, 3)))
