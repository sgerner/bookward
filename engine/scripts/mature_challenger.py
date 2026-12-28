"""Offline comparison of v10 and bounded adjustments for longer histories.

All arms use the same candidate order and supplied embeddings. The synopsis
experiment uses catalog descriptions, never review text or future ratings.
"""
from hashlib import sha256
import re

import numpy as np
from scipy.linalg import cho_factor, cho_solve
from sklearn.feature_extraction.text import ENGLISH_STOP_WORDS
from sklearn.preprocessing import MultiLabelBinarizer, normalize

from afterword_engine.lexical import _TITLE_NOISE
from afterword_engine.ranking import LOCAL_CONFIDENCE_MIN_RATINGS, rank_candidates_with_profile
from afterword_engine.read_profile import prepare_read_profile
from mature_reader_data import MINIMUM

ARMS = ("v10", "syn", "sub", "perm", "choice")
_TOKEN = re.compile(r"\b[^\W_\d]{4,24}\b")
_SKIP = ENGLISH_STOP_WORDS | _TITLE_NOISE | frozenset(
    "reader readers author authors award prize publishing publisher bestsellers true books fiction "
    "book novels mystery bestseller adventure thriller classic romance stories series novel pages "
    "edition fantasy memoir introduction history story volume guide life audiobook paperback amazon "
    "kindle welcome characters finally until chapter illustrated titles language years world coming "
    "fans review reviews bestselling".split()
)


def _terms(description):
    if len(description.strip()) < 150:
        return ()
    return sorted(set(_TOKEN.findall(description[:600].lower())) - _SKIP)


def synopsis_index(catalog):
    """Binary cosine vectors. Hide a fixed subset of historical summaries only."""
    ids = {k: i for i, k in enumerate(sorted(catalog))}
    raw = MultiLabelBinarizer(sparse_output=True).fit_transform(
        _terms(catalog[key]["description"]) for key in ids
    )
    raw.sort_indices()
    visible = (np.diff(raw.indptr) >= 8) & np.array([
        sha256(("devsyn41:" + key).encode()).digest()[0] >= 90 for key in ids
    ], dtype=bool)
    return ids, normalize(raw) if raw.shape[1] else raw.astype(float), visible


def _labels(stars):
    high, low = (stars >= 4).astype(float), (stars <= 2).astype(float)
    utility = .5 * high + .3 * stars - .2 * low
    ordinal = np.sign(stars[:, None] - stars[None, :]).sum(axis=1) / (len(stars) - 1)
    return np.column_stack((high - low, utility - utility.mean(), ordinal))


def _synopsis_points(trial, history, index, seed, confidence, unmatched):
    ids, vectors, visible = index
    order = sorted(
        range(len(history)), key=lambda i: history[i].get("read_at") or "", reverse=True,
    )[:128]
    rows = [ids[trial.history[i][1]] for i in order]
    reads = vectors[rows].multiply(visible[rows, None]).tocsr()
    queries = vectors[[ids[key] for key in trial.pool]]
    similarity = (queries @ reads.T).toarray()
    nearest = similarity.argmax(axis=1)
    peak = similarity.max(axis=1)

    # Keep unseen rows in the reader's rating distribution. Only their
    # contribution to similarity is zero. Permute ratings within this prefix.
    stars = np.array([history[i]["rating"] for i in order], dtype=float)
    shuffled = np.random.default_rng(41078 + seed).permutation(stars)
    labels = np.column_stack((_labels(stars), _labels(shuffled), np.ones(len(stars))))
    gram = (reads @ reads.T).toarray()
    gram.flat[::len(stars) + 1] += 1.5
    fit = similarity @ cho_solve(cho_factor(gram), labels)
    # Match the float32 feature table used to choose the development formula.
    fitted = (np.clip((peak - .05) / .18, 0, 1)[:, None] * fit).astype(np.float32)
    strong = (np.clip((peak - .08) / .2, 0, 1)[:, None] * labels[nearest]).astype(np.float32)

    def response(matrix, start):
        tilt, utility, ordinal = matrix[:, start:start + 3].T
        return .45 * tilt + 2.6 * utility + .75 * ordinal

    def rated(start):
        near = np.tanh(3 * (response(strong, start) / 3))
        ridge = np.tanh(3 * response(fitted, start))
        return 4 * (confidence * unmatched).astype(np.float32) * (.5 * near + .5 * ridge)

    # The final, constant column uses only the fact that the book was read.
    choice = unmatched * confidence * 2 * (
        np.tanh(.45 * strong[:, -1]) + np.tanh(1.35 * fitted[:, -1])
    )
    return {"syn": rated(0), "sub": 0., "perm": rated(3), "choice": choice}


def _base_adjustment(values, local_raw, dense):
    confidence = values["confidence"]
    direct = (1 - values["personal"]) * values["direct"] * (1 - values["matched"])
    neutral = 4.
    if dense:
        typical = np.clip(values["typical"], 0, 1)
        neutral = np.clip(
            -8 + (48 - 24 * (values["negative"] > 0)) * typical
            + 3.5 * (values["global_mean"] - 3), 0, 18,
        )
    center = np.clip((1 - confidence) * neutral + .5 * direct, -6, 6)
    mild = (.7 if dense else .45) * center + .5 * np.minimum(values["reference"], 0)
    return .3 * (local_raw - values["raw"]) + mild


def rank_arms(trial, history, candidates, index, seed, configuration,
              local_reads, local_queries, dense_reads=None, dense_queries=None):
    """Return candidate rows for each arm, ready for the unchanged slate policy.

    Use the trial's position in its panel as seed. BGE needs both sets of
    vectors because its adjustment includes 30% of the local score difference.
    """
    dense = dense_reads is not None
    if dense != (dense_queries is not None):
        raise ValueError("Supply both dense vector mappings or neither")
    if len(trial.history) != len(history) or len(trial.pool) != len(candidates) or not candidates:
        raise ValueError("Expected complete trial inputs")

    def score(reads, queries, *, semantic):
        profile = prepare_read_profile(
            history, [reads[k] for _, k, _ in trial.history],
            exact_words=not semantic, semantic_interests=semantic,
        )
        if profile.size != len(history):
            raise ValueError("A historical work was lost during scoring")
        parts: list[dict[str, float]] = []
        ranked = rank_candidates_with_profile(
            profile, candidates, [queries[k] for k in trial.pool],
            publication_era=False, reader_interests=True, calibrated_topics=not semantic,
            min_personal_ratings=None if semantic else LOCAL_CONFIDENCE_MIN_RATINGS,
            short_semantic_history=semantic, _observe_score=parts.append, **configuration,
        )
        if len(parts) != len(candidates) or [r["id"] for r in ranked] != list(range(1, len(candidates) + 1)):
            raise ValueError("Candidate order changed during scoring")
        return ranked, {k: np.array([p[k] for p in parts], dtype=np.float64) for k in parts[0]}

    ranked, local = score(local_reads, local_queries, semantic=False)
    values = local
    if dense:
        ranked, values = score(dense_reads, dense_queries, semantic=True)
    if len(history) < MINIMUM:
        return {arm: ranked for arm in ARMS}

    base = _base_adjustment(values, local["raw"], dense)
    adjustments = _synopsis_points(
        trial, history, index, seed, values["confidence"], 1 - values["matched"],
    )
    result = {"v10": ranked}
    for arm, points in adjustments.items():
        scores = np.clip(values["raw"] + np.clip(base + points, -6, 6), 0, 100)
        result[arm] = [
            {**row, "score": round(float(value), 1)}
            for row, value in zip(ranked, scores, strict=True)
        ]
    return result
