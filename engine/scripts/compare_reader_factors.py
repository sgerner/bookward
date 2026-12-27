#!/usr/bin/env python3
"""Compare fixed collaborative models on public development and validation readers.

Only the Goodbooks training partition fits item models; no test phase is exposed.
The output is aggregate JSON. Unjudged alternatives are not negative ratings.
"""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import sys

import numpy as np
from threadpoolctl import threadpool_limits

ENGINE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ENGINE), str(ENGINE / "scripts")]

from afterword_engine.book_reference import REFERENCE_SHA256, ReaderProjection, load_book_reference
from afterword_engine.identity import book_identity
from afterword_engine.reader_model import MODEL_SHA256, CalibratedReader, load_reader_model
from build_book_reference import reference_data
from goodbooks_data import FILE_DIGESTS, partition
from reader_factor_experiments import bayesian_pairs, next_work, rating_interactions
from reader_model_data import goodbooks_trials

SEED = 2612


def fit_public(directory, reference):
    """Fail closed if public training votes or filtered reference identities differ."""
    records, votes = reference_data(directory)
    if any(partition(str(int(user))) != "train" for user in np.unique(votes[:, 0])):
        raise ValueError("Reference training votes include a held-out reader")
    identities = [record[2] for record in records]
    if identities != [book.identity for book in reference.books] or len(set(identities)) != len(identities):
        raise ValueError("Training identities do not match the pinned reference")
    size = len(identities)
    bpr = bayesian_pairs(votes, size)
    left, right = rating_interactions(votes, size)
    columns, weights = next_work(votes, size)
    counts = np.bincount(votes[:, 1] - 1, minlength=size)
    return {"bpr": bpr, "left": left, "right": right, "columns": columns,
            "weights": weights, "counts": counts, "training_readers": len(np.unique(votes[:, 0]))}


def _indices(keys, catalog, reference):
    return np.array([reference.works.get(book_identity(catalog[k]["title"], catalog[k]["author"]), -1)
                     for k in keys], dtype=np.int64)


def score_trial(trial, catalog, reference, reader_model, factors, *, shuffled=False, shuffle_seed=SEED + 919):
    """Score exact work matches only; unmatched candidates are neutral zeros."""
    history_keys = [key for _, key, _ in trial.history]
    ratings = np.asarray([rating for _, _, rating in trial.history], dtype=np.float64)
    if shuffled:
        ratings = np.random.default_rng(shuffle_seed).permutation(ratings)
    hist = _indices(history_keys, catalog, reference)
    candidate = _indices(trial.pool, catalog, reference)
    valid = candidate >= 0
    valid_history = hist >= 0
    q, r = hist[valid_history], ratings[valid_history]
    if (len(set(trial.pool)) != len(trial.pool)
            or len(set(candidate[valid].tolist())) != int(valid.sum())
            or len({key for _, key, _ in trial.target}) != len(trial.target)
            or not {key for _, key, _ in trial.target} <= set(trial.pool)
            or len(set(q.tolist())) != len(q) or set(q.tolist()) & set(candidate[valid].tolist())):
        raise ValueError("Duplicate work or target in history")
    n = len(trial.pool)
    scores = {key: np.zeros(n, dtype=np.float64) for key in
              ("popularity", "coread", "bpr", "fm", "next_work")}
    selection = np.zeros((n, 8))
    response = np.zeros((n, 13))
    feature_valid = np.zeros(n, dtype=bool)
    adjacent = 0
    if valid.any():
        idx = candidate[valid]
        scores["popularity"][valid] = np.log1p(factors["counts"][idx])
        if len(q):
            approval = np.where(r >= 3.5, 1.0, np.where(r >= 3.0, .35, 0.0))
            b = factors["bpr"][q].astype(np.float64)
            direction = np.linalg.solve(b.T @ b + 3 * np.eye(b.shape[1]), b.T @ approval)
            scores["bpr"][valid] = factors["bpr"][idx] @ direction
            centered = r - reference.offsets[q]
            centered -= centered.mean()
            scores["fm"][valid] = factors["right"][idx] @ (centered @ factors["left"][q]) / np.sqrt(len(q))
            scores["coread"][valid] = (reference.choice[idx] @ reference.choice[q].T).mean(axis=1)
            position = {work: i for i, work in enumerate(idx)}
            values = np.zeros(len(idx))
            for source, endorsement in zip(q, approval, strict=True):
                for dest, weight in zip(factors["columns"][source], factors["weights"][source], strict=True):
                    if weight > 0 and int(dest) in position:
                        values[position[int(dest)]] += float(weight) * endorsement
                        adjacent += 1
            scores["next_work"][valid] = values
        identities = [book_identity(catalog[k]["title"], catalog[k]["author"]) for k in history_keys]
        projection = ReaderProjection.from_history(reference, identities, ratings)
        calibrated = CalibratedReader.fit(projection, reader_model)
        if calibrated is not None:
            selection[valid], response[valid] = calibrated.features(idx)
            feature_valid[valid] = True
    labels_by_key = {key: rating for _, key, rating in trial.target}
    labels = np.array([labels_by_key.get(key, 0) for key in trial.pool], dtype=np.int8)
    return {"scores": scores, "labels": labels, "selection": selection, "response": response,
            "feature_valid": feature_valid, "matched": valid, "adjacent_edges": adjacent}


def metrics(labels, scores):
    """Per-reader top-eight observed counts and AUC among judged books only."""
    order = np.argsort(-scores, kind="stable")[:8]
    chosen = labels[order]
    judged = labels > 0
    pos = scores[judged & (labels >= 4)]
    neg = scores[judged & (labels < 4)]
    auc = float(((pos[:, None] > neg) + .5 * (pos[:, None] == neg)).mean()) if len(pos) and len(neg) else None
    return {"hits_4plus": int(np.sum(chosen >= 4)), "hits_1_2": int(np.sum((chosen > 0) & (chosen <= 2))),
            "judged_top8": int(np.sum(chosen > 0)), "judged_auc": auc}


def summarize(rows, bootstrap):
    result = {}
    for arm in rows[0]:
        result[arm] = {}
        for metric in ("hits_4plus", "hits_1_2", "judged_top8", "judged_auc"):
            values = np.array([row[arm][metric] for row in rows if row[arm][metric] is not None], dtype=float)
            if not len(values):
                result[arm][metric] = {"readers": 0}
                continue
            item = {"readers": len(values), "mean": float(values.mean())}
            if bootstrap:
                rng = np.random.default_rng(SEED)
                draws = np.array([rng.choice(values, len(values), replace=True).mean() for _ in range(bootstrap)])
                item["ci95"] = np.quantile(draws, [.025, .975]).tolist()
            if arm != "bpr":
                paired = np.array([row[arm][metric] - row["bpr"][metric] for row in rows
                                   if row[arm][metric] is not None and row["bpr"][metric] is not None])
                if len(paired):
                    delta = {"readers": len(paired), "mean": float(paired.mean())}
                    if bootstrap:
                        rng = np.random.default_rng(SEED)
                        draws = np.array([rng.choice(paired, len(paired), replace=True).mean() for _ in range(bootstrap)])
                        delta["ci95"] = np.quantile(draws, [.025, .975]).tolist()
                    item["vs_bpr"] = delta
            result[arm][metric] = item
    return result


def _train_trees(development):
    try:
        import lightgbm as lgb
    except ImportError as exc:
        raise ValueError("--lightgbm requires the optional lightgbm 4.7.0 package") from exc
    if lgb.__version__ != "4.7.0":
        raise ValueError("--lightgbm requires exactly lightgbm 4.7.0")
    models = {}
    for arm in ("selection", "response"):
        matrices, labels, groups = [], [], []
        for row in development:
            mask = row["feature_valid"].copy()
            if arm == "response":
                mask &= row["labels"] > 0
                y = (row["labels"][mask] >= 4).astype(int)
            else:
                y = (row["labels"][mask] > 0).astype(int)
            if len(y) < 2 or len(np.unique(y)) < 2:
                continue
            matrices.append(row[arm][mask]); labels.append(y); groups.append(len(y))
        if not groups:
            raise ValueError(f"No comparable development groups for {arm}")
        model = lgb.LGBMRanker(objective="lambdarank", n_estimators=70, num_leaves=15,
            learning_rate=.075, min_child_samples=160, reg_lambda=12, random_state=SEED,
            deterministic=True, force_col_wise=True, max_bin=95, n_jobs=1, verbosity=-1)
        model.fit(np.concatenate(matrices), np.concatenate(labels), group=groups)
        models[arm] = model
    return models


def compare(directory, *, readers=100, bootstrap=500, trees=False):
    reference, reader_model = load_book_reference(), load_reader_model()
    if reference is None or reader_model is None:
        raise ValueError("Pinned public reference and reader model are required")
    with threadpool_limits(limits=1):
        factors = fit_public(directory, reference)
        datasets = {}
        for phase in ("development", "validation"):
            trials, catalog = goodbooks_trials(directory, phase, history=25, limit=readers)
            if not trials:
                raise ValueError(f"No {phase} trials")
            datasets[phase] = [(score_trial(t, catalog, reference, reader_model, factors),
                                score_trial(t, catalog, reference, reader_model, factors, shuffled=True,
                                            shuffle_seed=SEED + 919 + i)) for i, t in enumerate(trials)]
        trees_fit = _train_trees([real for real, _ in datasets["development"]]) if trees else {}
        report = {}
        for phase, pairs in datasets.items():
            rows = []
            coverage = Counter()
            for real, shuffled in pairs:
                labels = real["labels"]
                scores = dict(real["scores"])
                scores.update({"bpr_shuffled": shuffled["scores"]["bpr"], "fm_shuffled": shuffled["scores"]["fm"]})
                for name, tree in trees_fit.items():
                    output = np.zeros(len(labels))
                    valid = real["feature_valid"]
                    if valid.any():
                        output[valid] = tree.predict(real[name][valid], raw_score=True)
                    scores[f"tree_{name}"] = output
                rows.append({name: metrics(labels, values) for name, values in scores.items()})
                coverage["candidates"] += len(labels)
                coverage["matched_candidates"] += int(real["matched"].sum())
                coverage["feature_candidates"] += int(real["feature_valid"].sum())
                coverage["adjacent_edges"] += real["adjacent_edges"]
            report[phase] = {"readers": len(rows), "coverage": dict(coverage), "metrics": summarize(rows, bootstrap)}
    return {"seed": SEED, "history": 25, "bootstrap": bootstrap,
            "lightgbm": "4.7.0" if trees else None, "goodbooks_sha256": FILE_DIGESTS,
            "reference_sha256": REFERENCE_SHA256, "reader_model_sha256": MODEL_SHA256,
            "training": {"readers": factors["training_readers"], "votes": int(factors["counts"].sum()),
                         "works": len(factors["counts"])},
            "scope": "Pre-slate public held-out readers; unjudged alternatives are not dislikes.", "phases": report}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="Verified Goodbooks-10k release directory")
    parser.add_argument("--readers", type=int, default=100, help="Maximum per phase; zero means all")
    parser.add_argument("--bootstrap", type=int, default=500)
    parser.add_argument("--lightgbm", action="store_true", help="Enable optional LightGBM 4.7.0 rankers")
    args = parser.parse_args()
    if args.readers < 0 or args.bootstrap < 0:
        parser.error("Counts must be nonnegative")
    try:
        report = compare(args.directory, readers=args.readers, bootstrap=args.bootstrap, trees=args.lightgbm)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2, sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()
