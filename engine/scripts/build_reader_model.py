"""Fit the compact stage-two reader model. No Bookward or Amazon records enter this fit."""

from __future__ import annotations

import argparse
from hashlib import sha256
from pathlib import Path
import sys

import numpy as np
from scipy.optimize import minimize
from scipy.special import expit
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

ENGINE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ENGINE), str(ENGINE / "scripts")]

from afterword_engine.book_reference import REFERENCE_SHA256, ReaderProjection, load_book_reference
from afterword_engine.identity import book_identity
from afterword_engine.reader_model import CalibratedReader, ReaderModel
from build_book_reference import reference_data
from goodbooks_data import partition
from reader_factor_experiments import bayesian_pairs
from reader_model_data import goodbooks_trials


def _threshold_effect(users, works, labels, size, regularizer):
    """Logistic book effect with a separate intercept for each training reader."""
    prior = float(np.log(labels.mean() / (1 - labels.mean())))
    baseline = np.full(users.max() + 1, prior)
    effect = np.zeros(size)
    for _ in range(10):
        p = expit(baseline[users] + effect[works])
        baseline += (np.bincount(users, labels - p) - (baseline - prior)) / (
            np.bincount(users, p * (1 - p)) + 1
        )
        p = expit(baseline[users] + effect[works])
        effect += (np.bincount(works, labels - p, minlength=size) - regularizer * effect) / (
            np.bincount(works, p * (1 - p), minlength=size) + regularizer
        )
    return effect


def response_features(votes, reference):
    """Two ordinal cut points plus reader severity and rating dispersion."""
    _, users, counts = np.unique(votes[:, 0], return_inverse=True, return_counts=True)
    works = votes[:, 1] - 1
    size = len(reference.books)
    stars = votes[:, 2].astype(np.float64)
    high = _threshold_effect(users, works, stars >= 4, size, 6)
    avoid_low = _threshold_effect(users, works, stars >= 3, size, 8)
    # Estimate the reader's generosity from their other ratings. The
    # target must not enter both sides of the style interaction. Each
    # work has at most one rating from a given reader.
    centered = stars - reference.offsets[works] - stars.mean()
    style = (np.bincount(users, centered)[users] - centered) / (counts[users] - 1 + 4)
    errors = centered - style
    slope = np.bincount(works, style * errors, minlength=size) / (
        np.bincount(works, style ** 2, minlength=size) + 25
    )
    dispersion = np.bincount(works, errors**2, minlength=size) / (
        np.bincount(works, minlength=size) + 30
    )
    dispersion -= dispersion.mean()
    return np.column_stack((high, avoid_low, slope, dispersion))


def _pair_weights(features, outcomes, threshold):
    """Equal total weight per informative reader. Only observed ratings form pairs."""
    rows = []
    weights = []
    scale = StandardScaler().fit(np.concatenate(features)).scale_
    for matrix, ratings in zip(features, outcomes, strict=True):
        high = matrix[ratings >= threshold]
        low = matrix[(ratings > 0) & (ratings < threshold)]
        n = len(high) * len(low)
        if n:
            rows.append((high[:, None] - low[None, :]).reshape(n, -1))
            weights.extend([80.0 / n] * n)
    if not rows:
        raise ValueError("Need readers with contrasting observed ratings")
    diff = np.concatenate(rows) / scale
    w = np.array(weights)

    def objective(beta):
        margin = diff @ beta
        loss = w @ np.logaddexp(0, -margin) + 50 * (beta @ beta)
        gradient = diff.T @ (-expit(-margin) * w) + 100 * beta
        return loss, gradient

    fit = minimize(objective, np.zeros(len(scale)), jac=True, method="L-BFGS-B")
    if not fit.success:
        raise ValueError("Pairwise fit did not converge")
    return fit.x / scale


def _fit_weights(reference, model, trials, catalog):
    identities = {k: book_identity(r["title"], r["author"]) for k, r in catalog.items()}
    choice, response, ratings = [], [], []
    for trial in trials:
        reader = ReaderProjection.from_history(
            reference, [identities[k] for _, k, _ in trial.history],
            np.array([stars for _, _, stars in trial.history], dtype=np.float64),
        )
        projected = CalibratedReader.fit(reader, model)
        if projected is None:
            continue
        # Remapping by identity is essential. The reference builder drops
        # thin and ambiguous works before assigning its contiguous row IDs.
        keys = [k for k in trial.pool if identities[k] in reference.works]
        judged = {k: score for _, k, score in trial.target}
        matrix, z = projected.features(np.array([reference.works[identities[k]] for k in keys]))
        choice.append(matrix)
        response.append(z)
        ratings.append(np.array([judged.get(k, 0) for k in keys]))
    # The unjudged sample only models selection into the set of reviewed
    # works. The pairwise enjoyment and avoidance losses mask it entirely.
    matrix = np.concatenate(choice)
    scale = StandardScaler().fit(matrix)
    regression = LogisticRegression(alpha=100, max_iter=200).fit(
        scale.transform(matrix), np.concatenate(ratings) > 0,
    )
    return {
        "choice": regression.coef_[0] / scale.scale_,
        "enjoyment": _pair_weights(response, ratings, 4),
        "avoidance": _pair_weights(response, ratings, 3),
    }


def _quantize(values, scale, dtype):
    rounded = np.rint(scale * values)
    limits = np.iinfo(dtype)
    if not np.isfinite(rounded).all() or rounded.min() < limits.min or rounded.max() > limits.max:
        raise ValueError("Values outside the quantized range")
    return rounded.astype(dtype)


def fit(directory):
    reference = load_book_reference()
    records, votes = reference_data(directory)
    if reference is None or [r[2] for r in records] != [b.identity for b in reference.books]:
        raise ValueError("Training data and published reference identities differ")
    if any(partition(str(i)) != "train" for i in np.unique(votes[:, 0])):
        raise ValueError("Non-training voter in the collaborative fit")
    factors = _quantize(bayesian_pairs(votes, len(records)), 127, np.int8)
    response = _quantize(response_features(votes, reference), 1000, "<i2")
    model = ReaderModel(
        factors.astype(np.float64) / 127, response.astype(np.float64) / 1000,
        np.zeros(8), np.zeros(13), np.zeros(13),
    )
    trials, catalog = goodbooks_trials(directory, "development")
    weights = _fit_weights(reference, model, trials, catalog)
    return {
        "reference": np.frombuffer(REFERENCE_SHA256.encode("ascii"), dtype=np.uint8),
        "factors": factors,
        "response": response,
        **{k: np.round(v, 6).astype("<f8") for k, v in weights.items()},
    }


def build(directory, target):
    with threadpool_limits(limits=1):
        arrays = fit(directory)
    with target.open("xb") as handle:
        np.savez_compressed(handle, **arrays)
    print(f"{len(arrays['factors']):,} work rows, {target.stat().st_size:,} bytes")
    print(f"SHA-256 {sha256(target.read_bytes()).hexdigest()}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("target", type=Path)
    args = parser.parse_args()
    build(args.directory, args.target)
