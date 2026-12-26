"""Small collaborative comparators fitted only to the Goodbooks training partition.

These routines are for offline model selection. No training or gradient update
runs in the engine. Reader factors and individual interactions are discarded.
"""

from __future__ import annotations

import numpy as np
from scipy.sparse import csr_matrix
from scipy.special import expit
from sklearn.preprocessing import normalize


def _step(matrix, indices, change):
    """Sum gradients for duplicate keys before writing a mini-batch."""
    order = np.argsort(indices, kind="stable")
    keys = indices[order]
    first = np.r_[0, np.flatnonzero(keys[1:] != keys[:-1]) + 1]
    matrix[keys[first]] += np.add.reduceat(change[order], first, axis=0)


def _training_arrays(votes, size):
    if (
        not isinstance(votes, np.ndarray) or votes.ndim != 2 or votes.shape[1] != 3
        or not len(votes) or not np.issubdtype(votes.dtype, np.integer)
        or type(size) is not int or size < 1
        or votes[:, 0].min() < 1 or votes[:, 1].min() < 1 or votes[:, 1].max() > size
        or votes[:, 2].min() < 1 or votes[:, 2].max() > 5
    ):
        raise ValueError("Expected positive reader and work IDs and 1–5 star ratings")
    _, users = np.unique(votes[:, 0], return_inverse=True)
    works = votes[:, 1] - 1
    if len(np.unique(users * size + works)) != len(votes):
        raise ValueError("Expected one rating per work and reader")
    return users, works, votes[:, 2].astype(np.float32)


def bayesian_pairs(votes, size, *, width=32, epochs=12):
    """BPR on approved books versus frequency-matched unobserved alternatives.

    The loss concerns which work was selected. An alternative is never given
    a low star rating. Discard pairs where both books occur in the history.
    """
    users, works, ratings = _training_arrays(votes, size)
    rng = np.random.default_rng(2612)
    init = lambda n: rng.normal(0, 0.06, (n, width)).astype(np.float32)
    readers = init(users.max() + 1)
    items = init(size)
    present = csr_matrix((np.ones(len(works), dtype=bool), (users, works)), shape=(len(readers), size))
    liked = np.flatnonzero(ratings >= 4)
    if not len(liked):
        return np.zeros_like(items)
    for epoch in range(epochs):
        chosen = rng.permutation(liked)
        others = works[rng.choice(liked, len(chosen))]
        valid = ~np.asarray(present[users[chosen], others]).reshape(-1)
        chosen, others = chosen[valid], others[valid]
        rate = np.float32(0.08 / (1 + epoch * 0.08))
        for start in range(0, len(chosen), 2048):
            row = chosen[start:start + 2048]
            u, i, j = users[row], works[row], others[start:start + 2048]
            x, a, b = readers[u], items[i], items[j]
            margin = np.sum(x * (a - b), axis=1)
            g = expit(-margin)[:, None]
            _step(readers, u, rate * (g * (a - b) - 0.005 * x))
            _step(items, i, rate * (g * x - 0.005 * a))
            _step(items, j, rate * (-g * x - 0.005 * b))
    return normalize(items)


def _signed_ratings(users, works, ratings, size):
    """Calculate cross-fitted book offsets and leave-target-out reader means.

    The pinned training file has one vote per reader/work. Neither the item
    intercept for an observation nor its reader baseline uses that vote.
    """
    centered = ratings.astype(np.float64) - 3.5
    count = np.bincount(works, minlength=size)
    total = np.bincount(works, centered, minlength=size)
    values = centered - (total[works] - centered) / (count[works] - 1 + 15)
    others = np.bincount(users, values)[users] - values
    mean = others / np.maximum(1, np.bincount(users)[users] - 1)
    return values.astype(np.float32), mean.astype(np.float32)


def rating_interactions(votes, size, *, width=24, epochs=8):
    """Two-field factorization machine with only cross-field interactions.

    Predict a rating residual from the target work and the signed residuals
    of the same reader's other works. A reader's own target is removed from
    every context. Use synchronous gradients over all training votes.
    """
    users, works, ratings = _training_arrays(votes, size)
    value, mean = _signed_ratings(users, works, ratings, size)
    shape = (users.max() + 1, size)
    counts = np.maximum(1, np.bincount(users) - 1)
    scale_by_reader = 1 / np.sqrt(counts[users]).astype(np.float32)
    target = value - mean
    weights = target * scale_by_reader
    context = csr_matrix((value * scale_by_reader, (users, works)), shape=shape)
    membership = csr_matrix((scale_by_reader, (users, works)), shape=shape)
    rng = np.random.default_rng(2612)
    left = rng.normal(0, 0.04, (size, width)).astype(np.float32)
    right = left.copy()
    scale = np.sqrt(np.bincount(works, minlength=size) + 25).astype(np.float32)[:, None]
    for _ in range(epochs):
        combined = context @ left
        total = membership @ left
        self_match = np.sum(left * right, axis=1)
        error = np.empty_like(value)
        for start in range(0, len(value), 32768):
            block = slice(start, start + 32768)
            centered = combined[users[block]] - mean[block, None] * total[users[block]]
            prediction = np.sum(centered * right[works[block]], axis=1)
            error[block] = target[block] - prediction + weights[block] * self_match[works[block]]
        residual = csr_matrix((error, (users, works)), shape=shape)
        correction = csr_matrix((error * mean, (users, works)), shape=shape)
        diagonal = np.bincount(works, error * weights, minlength=size).astype(np.float32)[:, None]
        dleft = context.T @ (residual @ right) - membership.T @ (correction @ right) - diagonal * right
        dright = residual.T @ combined - correction.T @ total - diagonal * left
        for field, gradient in ((left, dleft), (right, dright)):
            delta = gradient / scale
            field += 0.2 * (delta / np.maximum(1, np.linalg.norm(delta, axis=1, keepdims=True)) - 0.1 * field)
    return left, right


def next_work(votes, size, *, limit=32):
    """Short-range directed transitions in the release's approximate reading order."""
    users, works, ratings = _training_arrays(votes, size)
    # Events for different readers are interleaved in the public file.
    order = np.argsort(users, kind="stable")
    users, works, ratings = users[order], works[order], ratings[order]
    counts = np.bincount(works, minlength=size)
    pairs = csr_matrix((size, size), dtype=np.float32)
    for lag in (1, 2, 3):
        keep = (users[:-lag] == users[lag:]) & (ratings[:-lag] >= 4) & (ratings[lag:] >= 4)
        src, dest = works[:-lag][keep], works[lag:][keep]
        pairs += csr_matrix((np.full(len(src), 1 / lag, dtype=np.float32), (src, dest)), shape=pairs.shape)
    columns = np.zeros((size, limit), dtype=np.int32)
    weights = np.zeros((size, limit), dtype=np.float32)
    for key in range(size):
        span = slice(pairs.indptr[key], pairs.indptr[key + 1])
        targets, values = pairs.indices[span], pairs.data[span]
        support = values / np.sqrt((counts[key] + 20) * (counts[targets] + 20))
        order = np.argsort(-support, kind="stable")[:limit]
        columns[key, :len(order)] = targets[order]
        weights[key, :len(order)] = support[order]
    return columns, weights
