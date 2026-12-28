"""Score a shared inventory and summarize matched comparisons by inventory."""

from __future__ import annotations

from dataclasses import replace
from math import isfinite

import numpy as np
from threadpoolctl import threadpool_limits

from afterword_engine.embeddings import LocalHashingEmbedder
from afterword_engine.ranking import (
    LOCAL_CONFIDENCE_MIN_RATINGS, SHORT_LOCAL_HISTORY_THROUGH, rank_candidates_with_profile,
)
from afterword_engine.read_profile import prepare_read_profile
from afterword_engine.short_neighbors import ShortNeighbors
from dual_format_data import BLOCK, TARGETS
from evaluate_catalog_confidence import _metrics, _trial_inputs
from evaluate_reader_ranking import _vectors
from evaluate_semantic_transfer import _peer_metrics, options

ARMS = ("v10", "direct", "rotated", "neutral", "challenger")
ENDPOINTS = (ARMS[0], ARMS[-1])
METRICS = (
    "hits", "low", "net_hits", "judged", "five_star_hits", "personal_high", "personal_low",
    "new_author_hits", "new_author_low", "new_author_books", "filtered_high", "filtered_low",
    "observed_high", "observed_low", "observed_mean", "outside_hits", "blank",
    "auc", "avoid_low_auc", "new_author_auc",
    "books_high", "kindle_high", "books_low", "kindle_low",
    "same_high", "switched_high", "same_low", "switched_low",
)
RATES = {"high_share": "hits", "low_share": "low"}


def _replay_inputs(candidates, ranked, model):
    """Change just the new support term. Preserve every other reader signal."""
    sources = {r["id"]: r for r in ranked}
    rows = []
    for c in candidates:
        row = dict(c)
        source = sources[c["id"]]
        for key in ("book_reference", "reader_interest"):
            if key in source:
                row[key] = source[key]
        row["neighbor_signal"] = model.signal(c, ())
        rows.append(row)
    return rows


def _controls(neighbors):
    # Shift by one after profile preparation. Keep each reader's actual
    # rating distribution. Do not shuffle scores used by earlier policies.
    seeds = neighbors.seeds
    yield "direct", replace(neighbors, seeds=tuple(
        replace(seed, reference_index=None) for seed in seeds
    ))
    yield "rotated", replace(neighbors, seeds=tuple(
        replace(seed, weight=seeds[i-1].weight) for i, seed in enumerate(seeds)
    ))
    yield "neutral", replace(neighbors, seeds=tuple(
        replace(seed, weight=.75) for seed in seeds
    ))


def _rankings(profile, candidates, matrix, backend, configuration, *, controls):
    local = backend == "local"
    settings = dict(
        publication_era=False, reader_interests=True, calibrated_topics=local,
        min_personal_ratings=LOCAL_CONFIDENCE_MIN_RATINGS if local else None,
        short_local_history_through=SHORT_LOCAL_HISTORY_THROUGH if local else None,
        short_semantic_history=backend == "bge",
    )
    for name in ENDPOINTS:
        ranked = rank_candidates_with_profile(
            profile, candidates, matrix, **settings, **configuration, short_neighbors=name == "challenger",
        )
        yield name, ranked
    if controls:
        neighbors = ShortNeighbors.fit(profile, configuration["book_reference"], configuration["open_catalog"])
        for arm, variant in _controls(neighbors):
            replay = _replay_inputs(candidates, ranked, variant)
            yield arm, rank_candidates_with_profile(
                profile, replay, matrix, **settings, short_neighbors=True, replay_reference_signals=True,
            )


def _slices(trial, ids, head):
    last = trial.history[-1][1][0]
    result = {f"{group}_{quality}": 0 for group in ("books", "kindle", "same", "switched")
              for quality in ("high", "low")}
    for _, key, rating in trial.target:
        if ids[key] in head and rating != 3:
            quality = "high" if rating >= 4 else "low"
            result[("books" if key[0] == "0" else "kindle") + "_" + quality] += 1
            result[("same" if last == key[0] else "switched") + "_" + quality] += 1
    return result


def _sums(records, arms):
    """A sufficient statistic for the paired block bootstrap, including missing judgments."""
    values = np.array([[[r[a][k] for k in METRICS] for a in arms] for r in records], dtype=float)
    finite = np.isfinite(values)
    if not (finite == finite[:, :1]).all():
        raise ValueError("An arm lost a judgment")
    return np.vstack([finite[:, 0].sum(axis=0), np.nansum(values, axis=0)])


def score_block(task):
    with threadpool_limits(limits=1):
        return _score_block(*task)


def _score_block(trials, catalog, backend, condition, reads, queries):
    arms = ARMS if condition == "both" else ENDPOINTS
    keys = trials[0].pool
    ids = {k: i for i, k in enumerate(keys, 1)}
    configuration = options("native")
    local = backend == "local"
    if local:
        model = LocalHashingEmbedder()
        anchor_keys = {key for t in trials for _, key, _ in t.history}
        reads = _vectors(catalog, anchor_keys, query=False, model=model)
        queries = _vectors(catalog, keys, query=True, model=model)
    matrix = np.stack([queries[k] for k in keys])
    vectors = dict(enumerate(matrix, 1))
    h = len(trials[0].history)
    records, heads = [], []
    for index, trial in enumerate(trials):
        history, candidates, ratings, new = _trial_inputs(
            trial, catalog, "sparse" if condition == "sparse" else "native", index,
        )
        profile = prepare_read_profile(
            history, [reads[k] for _, k, _ in trial.history], exact_words=local, semantic_interests=not local,
        )
        if len(history) != h or profile.size != h or not 2 <= h <= 6:
            raise ValueError("A prior work was lost or assigned to the wrong group")
        measures, pages = {}, {}
        for arm, ranked in _rankings(
            profile, candidates, matrix, backend, configuration, controls=arms == ARMS,
        ):
            if arm != "v10" and any("neighbor_signal" not in row for row in ranked):
                raise ValueError("Missing challenger evidence")
            if any(not isfinite(row["score"]) for row in ranked):
                raise ValueError("Invalid score")
            measures[arm], pages[arm] = _metrics(ranked, vectors, ratings, new)
            measures[arm].update(_slices(trial, ids, pages[arm]))
        records.append(measures)
        heads.append(pages)
    _peer_metrics(trials, records, heads, block_size=BLOCK, targets=TARGETS, arms=arms)
    return _sums(records, arms)


def summarize(blocks, arms, draws):
    """One fixed set of whole-inventory resamples for every metric and contrast."""
    x = np.asarray(blocks, dtype=float)
    if (x.shape != (len(blocks), 1 + len(arms), len(METRICS)) or not len(blocks)
            or not np.isfinite(x).all() or not (x[:, 0, 0] == BLOCK).all()):
        raise ValueError("Missing or invalid block results")
    rng = np.random.default_rng(3738)
    weights = rng.multinomial(len(x), [1 / len(x)] * len(x), size=draws).astype(float)
    totals = x.sum(axis=0)
    sampled = (weights @ x.reshape(len(x), -1)).reshape(draws, *totals.shape)
    result = {}
    for name in (*METRICS, *RATES):
        i = METRICS.index(RATES.get(name, name))
        if name in RATES:
            denominator = totals[1:, METRICS.index("judged")]
            ds = sampled[:, 1:, METRICS.index("judged")]
        else:
            denominator = totals[0, i]
            ds = sampled[:, :1, i]
        if np.any(denominator <= 0):
            continue
        means = totals[1:, i] / denominator
        valid = (ds > 0).all(axis=1)
        values = sampled[valid, 1:, i] / ds[valid]
        entry = {k: float(m) for k, m in zip(arms, means, strict=True)}
        entry["readers"] = int(totals[0, i])
        for j, arm in enumerate(arms[:-1]):
            change = values[:, -1] - values[:, j]
            entry["vs_" + arm] = {
                "delta": float(means[-1] - means[j]),
                "ci95": np.quantile(change, [.025, .975]).tolist() if len(change) else [],
                "draws": len(change),
            }
        result[name] = entry
    return {"metrics": result, "groups": len(x), "readers": int(totals[0, 0]), "draws": draws}
