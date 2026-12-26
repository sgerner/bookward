#!/usr/bin/env python3
"""Replay rated reads against strictly earlier reading history.

This is a retrospective preference test among books the reader chose to read.
It does not measure retrieval of unread books. Only aggregate metrics are printed.
"""

import argparse
from bisect import bisect_left
from datetime import date
import json
from pathlib import Path
import sys

import numpy as np
from scipy.stats import spearmanr
from sklearn.isotonic import IsotonicRegression
from sklearn.linear_model import Ridge

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from afterword_engine.book_reference import REFERENCE_SHA256, configured_book_reference
from afterword_engine.identity import ReadIdentityIndex
from afterword_engine.lexical import uses_local_words, uses_semantic_model
from afterword_engine.ranking import rank_candidates
from evaluate_ranking import (
    HISTORY_MODES,
    baseline,
    load_corpus,
    ndcg_at_k,
    prepare,
    tail_metrics_at_k,
)

# The Goodbooks-10k v1.0 release was published on 2017-09-19 at 18:42 UTC.
# Hold out that entire day too. A current catalog snapshot cannot establish
# which read subjects were verified when each historical decision was made.
REFERENCE_RELEASE_DAY = date(2017, 9, 19)


def whole_day_cuts(records, min_history=100):
    dates = [row[0].date() for row in records]
    n = len(records)
    warmup_stop = 0
    if min_history > 0 and int(n * 0.6) <= min_history:
        warmup_stop = min(int(min_history), n)
        while 0 < warmup_stop < n and dates[warmup_stop] == dates[warmup_stop - 1]:
            warmup_stop += 1
        if warmup_stop >= n:
            warmup_stop = 0
    span = n - warmup_stop
    cuts = []
    for fraction in (0.6, 0.8):
        cut = warmup_stop + int(span * fraction)
        while 0 < cut < n and dates[cut] == dates[cut - 1]:
            cut += 1
        cuts.append(cut)
    if cuts[0] <= warmup_stop or cuts[0] >= cuts[1] or cuts[1] >= n:
        raise ValueError("Not enough distinct read dates for chronological validation and test")
    return dates, cuts


def replay(
    records, min_history=100, *, history_mode="expanding", cuts=None,
    exact_words=False, semantic_interests=False, book_reference=None,
):
    """A target day's reads and cross-split duplicate editions never enter its history."""
    if history_mode not in HISTORY_MODES:
        raise ValueError(f"Unsupported history_mode {history_mode!r}; expected one of {HISTORY_MODES}")
    if min_history < 1:
        raise ValueError("min_history must be at least 1")
    dates = [row[0].date() for row in records]
    items = [row[1] for row in records]
    vectors = np.stack([row[2] for row in records])
    n = len(records)
    if history_mode == "frozen-prefix" and cuts is None:
        _, cuts = whole_day_cuts(records, min_history=min_history)
    current = np.full(n, np.nan)
    earlier = np.full(n, np.nan)
    prior_mean = np.full(n, np.nan)
    prior_median = np.full(n, np.nan)
    ratings = np.array([float(item["rating"]) for item in items])
    start = 0
    while start < n:
        if history_mode == "frozen-prefix" and cuts is not None:
            train_stop, validation_stop = cuts
            if start < train_stop:
                history_end = bisect_left(dates, dates[start])
            elif start < validation_stop:
                history_end = train_stop
            else:
                history_end = validation_stop
        else:
            history_end = bisect_left(dates, dates[start])
        stop = start + 1
        while stop < n and dates[stop] == dates[start]:
            stop += 1
        if history_end >= min_history:
            history = items[:history_end]
            query = [
                {k: v for k, v in item.items() if k not in {"rating", "read_at"}}
                for item in items[start:stop]
            ]
            reference = book_reference if dates[start] > REFERENCE_RELEASE_DAY else None
            history_vectors, query_vectors = vectors[:history_end], vectors[start:stop]
            query_index = ReadIdentityIndex.from_reads(query)
            if not any(query_index.matches(item) for item in history):
                ranked = rank_candidates(
                    history, history_vectors, query, query_vectors,
                    exact_words=exact_words, semantic_interests=semantic_interests, book_reference=reference,
                )
                by_id = {row["id"]: float(row["score"]) for row in ranked}
                current[start:stop] = [by_id[item["id"]] for item in query]
                earlier[start:stop] = baseline(history, history_vectors, query, query_vectors)
                prior_mean[start:stop] = ratings[:history_end].mean()
                prior_median[start:stop] = np.median(ratings[:history_end])
            else:
                for offset, q_item in enumerate(query):
                    q_index = ReadIdentityIndex.from_reads([q_item])
                    keep = [i for i, h_item in enumerate(history) if not q_index.matches(h_item)]
                    if len(keep) >= min_history:
                        sub_history = [history[i] for i in keep]
                        sub_vectors = history_vectors[keep]
                        q_vec = query_vectors[offset : offset + 1]
                        ranked = rank_candidates(
                            sub_history, sub_vectors, [q_item], q_vec,
                            exact_words=exact_words, semantic_interests=semantic_interests, book_reference=reference,
                        )
                        current[start + offset] = float(ranked[0]["score"])
                        earlier[start + offset] = float(
                            baseline(sub_history, sub_vectors, [q_item], q_vec)[0]
                        )
                        prior_mean[start + offset] = float(ratings[keep].mean())
                        prior_median[start + offset] = float(np.median(ratings[keep]))
        start = stop
    return ratings, current, earlier, prior_mean, prior_median


def fit_calibrator(scores, ratings, method):
    if method == "linear":
        model = Ridge(alpha=10.0).fit(scores[:, None], ratings)
        return lambda values: np.clip(model.predict(values[:, None]), 1, 5)
    if method == "isotonic":
        model = IsotonicRegression(y_min=1, y_max=5, out_of_bounds="clip").fit(scores, ratings)
        return lambda values: model.predict(values)
    raise ValueError(f"Unknown calibration method: {method}")


def metrics(ratings, predictions):
    ratings = np.asarray(ratings, dtype=np.float64)
    predictions = np.asarray(predictions, dtype=np.float64)
    residual = predictions - ratings
    rho = spearmanr(ratings, predictions).statistic if len(np.unique(ratings)) > 1 and len(np.unique(predictions)) > 1 else None
    gain = np.maximum(0.0, 2 ** (ratings - 1) - 1)
    positive, negative = predictions[ratings >= 3.5], predictions[ratings < 3.5]
    auc = ((positive[:, None] > negative).sum() + .5 * (positive[:, None] == negative).sum()) / (len(positive) * len(negative)) if len(positive) and len(negative) else None
    return {
        "count": int(len(ratings)),
        "mae_stars": float(np.abs(residual).mean()),
        "rmse_stars": float(np.sqrt(np.mean(residual ** 2))),
        "spearman": float(rho) if rho is not None and np.isfinite(rho) else None,
        "graded_ndcg_at_20": ndcg_at_k(predictions, gain, k=20),
        "auc_four_or_five_stars": float(auc) if auc is not None else None,
    }


def _auc(labels: np.ndarray, scores: np.ndarray) -> float | None:
    """Compute tie-aware AUC, returning None when either class is absent."""
    labels = np.asarray(labels, dtype=bool)
    scores = np.asarray(scores, dtype=np.float64)
    positive, negative = scores[labels], scores[~labels]
    if not len(positive) or not len(negative):
        return None
    return float(
        ((positive[:, None] > negative).sum()
         + 0.5 * (positive[:, None] == negative).sum())
        / (len(positive) * len(negative))
    )


def _score_deciles(ratings: np.ndarray, scores: np.ndarray) -> list[dict[str, float | int | None]]:
    """Summarize equally sized ascending-score cohorts; ties keep input order."""
    ratings = np.asarray(ratings, dtype=np.float64)
    scores = np.asarray(scores, dtype=np.float64)
    order = np.argsort(scores, kind="stable")
    deciles = []
    for index, cohort in enumerate(np.array_split(order, 10), start=1):
        count = int(len(cohort))
        cohort_ratings = ratings[cohort]
        high_count = int(np.sum(cohort_ratings >= 3.5))
        low_count = int(np.sum((cohort_ratings > 0) & (cohort_ratings <= 2.5)))
        deciles.append({
            "decile": index,
            "count": count,
            "score_min": float(scores[cohort].min()) if count else None,
            "score_max": float(scores[cohort].max()) if count else None,
            "mean_rating": float(cohort_ratings.mean()) if count else None,
            "high_4_or_5_count": high_count,
            "high_4_or_5_fraction": float(high_count / count) if count else None,
            "low_1_or_2_count": low_count,
            "low_1_or_2_fraction": float(low_count / count) if count else None,
        })
    return deciles


def raw_ranking_metrics(ratings, scores):
    """Evaluate ordering directly from raw ranker scores, without calibration."""
    ratings = np.asarray(ratings, dtype=np.float64)
    scores = np.asarray(scores, dtype=np.float64)
    if len(ratings) != len(scores):
        raise ValueError("ratings and scores must have equal lengths")
    if not len(ratings):
        return {
            "count": 0,
            "spearman": None,
            "graded_ndcg_at_20": None,
            "auc_four_or_five_vs_one_to_three": None,
            "auc_one_or_two_vs_three_to_five": None,
            "auc_high_vs_low_excluding_neutral": None,
            "high_4_or_5_count": 0,
            "low_1_or_2_count": 0,
            "high_rated_in_top_20": 0,
            "low_rated_in_bottom_20": 0,
            "score_deciles": _score_deciles(ratings, scores),
        }

    gains = np.maximum(0.0, 2 ** (ratings - 1) - 1)
    rho = (
        spearmanr(ratings, scores).statistic
        if len(np.unique(ratings)) > 1 and len(np.unique(scores)) > 1
        else None
    )
    high = ratings >= 3.5
    low = (ratings > 0) & (ratings <= 2.5)
    non_neutral = high | low
    high_top_20, _ = tail_metrics_at_k(scores, high, k=20, lowest=False)
    low_bottom_20, _ = tail_metrics_at_k(scores, low, k=20, lowest=True)
    return {
        "count": int(len(ratings)),
        "spearman": float(rho) if rho is not None and np.isfinite(rho) else None,
        "graded_ndcg_at_20": ndcg_at_k(scores, gains, k=20),
        "auc_four_or_five_vs_one_to_three": _auc(high, scores),
        # Low preference means a low raw score, so reverse the score direction.
        "auc_one_or_two_vs_three_to_five": _auc(low, -scores),
        # Compare only clear high and low ratings, omitting the middle range.
        "auc_high_vs_low_excluding_neutral": _auc(high[non_neutral], scores[non_neutral]),
        "high_4_or_5_count": int(high.sum()),
        "low_1_or_2_count": int(low.sum()),
        "high_rated_in_top_20": high_top_20,
        "low_rated_in_bottom_20": low_bottom_20,
        "score_deciles": _score_deciles(ratings, scores),
    }


def evaluate(records, *, history_mode="expanding", min_history=100, exact_words=False, semantic_interests=False, book_reference=None):
    if history_mode not in HISTORY_MODES:
        raise ValueError(f"Unsupported history_mode {history_mode!r}; expected one of {HISTORY_MODES}")
    if min_history < 1:
        raise ValueError("min_history must be at least 1")
    _, (train_stop, validation_stop) = whole_day_cuts(records, min_history=min_history)
    ratings, current, earlier, prior_mean, prior_median = replay(
        records,
        min_history=min_history,
        history_mode=history_mode,
        cuts=(train_stop, validation_stop),
        exact_words=exact_words, semantic_interests=semantic_interests,
        book_reference=book_reference,
    )
    usable = np.isfinite(current)
    train = np.flatnonzero(usable & (np.arange(len(records)) < train_stop))
    validation = np.arange(train_stop, validation_stop)
    test = np.arange(validation_stop, len(records))
    if not len(train) or not np.isfinite(current[validation]).all() or not np.isfinite(current[test]).all():
        raise ValueError("The historical replay needs more dated training history")
    scores = {"current": current, "earlier": earlier}
    choices = []
    for name, values in scores.items():
        for method in ("linear", "isotonic"):
            predictor = fit_calibrator(values[train], ratings[train], method)
            choices.append((metrics(ratings[validation], predictor(values[validation]))["mae_stars"], name, method))
    # Validation chooses both the formula and its map from 0–100 to 1–5 stars.
    _, chosen_name, chosen_method = min(choices)
    fit = np.concatenate((train, validation))
    chosen = fit_calibrator(scores[chosen_name][fit], ratings[fit], chosen_method)
    raw_ranking = {
        "validation": {
            name: raw_ranking_metrics(ratings[validation], values[validation])
            for name, values in scores.items()
        },
        "test": {
            name: raw_ranking_metrics(ratings[test], values[test])
            for name, values in scores.items()
        },
        "cohort_definition": (
            "Top-20 and bottom-20 tail counts use order-invariant tie-aware expected slot weights; "
            "score deciles are ascending, equally sized rank cohorts where ties preserve input order. "
            "High means at least 3.5 stars. Low means a positive rating of at most 2.5 stars. "
            "Each primary AUC compares that group with all other ratings. The high-vs-low "
            "sensitivity omits ratings strictly between 2.5 and 3.5. Field names retain whole-star labels."
        ),
    }
    protocol = (
        "distinct rated works; chronological 60/20/20 whole-day split; per-book strictly earlier-day history"
        if history_mode == "expanding"
        else "distinct rated works; chronological 60/20/20 whole-day split; "
        "optional frozen-prefix split history (non-default sensitivity)"
    )
    return {
        "history_mode": history_mode,
        "protocol": protocol,
        "exact_word_similarity": exact_words,
        "semantic_interests": semantic_interests,
        "reference_sha256": REFERENCE_SHA256 if book_reference is not None else None,
        "reference_after_day": REFERENCE_RELEASE_DAY.isoformat() if book_reference is not None else None,
        "score_definitions": {
            "current": (
                "Current rank_candidates applied to historical read records, without present-day catalog "
                "enrichment, source weights, paid predictions, or later save and pass decisions."
            ),
            "earlier": "Original pre-neighborhood scorer from evaluate_ranking.baseline.",
        },
        "counts": {"train": int(len(train)), "validation": int(len(validation)), "test": int(len(test))},
        "validation": {
            "prior_mean": metrics(ratings[validation], prior_mean[validation]),
            "prior_median": metrics(ratings[validation], prior_median[validation]),
            "models": {name: {method: metrics(ratings[validation], fit_calibrator(values[train], ratings[train], method)(values[validation]))
                              for method in ("linear", "isotonic")}
                       for name, values in scores.items()},
        },
        "selected": {"formula": chosen_name, "calibration": chosen_method},
        "test": {
            "prior_mean": metrics(ratings[test], prior_mean[test]),
            "prior_median": metrics(ratings[test], prior_median[test]),
            "selected": metrics(ratings[test], chosen(scores[chosen_name][test])),
            "current_linear": metrics(ratings[test], fit_calibrator(current[fit], ratings[fit], "linear")(current[test])),
            "earlier_linear": metrics(ratings[test], fit_calibrator(earlier[fit], ratings[fit], "linear")(earlier[test])),
        },
        "raw_ranking": raw_ranking,
        "legacy_metrics_note": (
            "The existing validation/test model metrics are calculated on calibrated 1–5 star predictions. "
            "Use raw_ranking for discrimination and ordering from uncalibrated 0–100 scorer outputs."
        ),
        "limitations": (
            "One historical reader; the replay treats each eventual rating as available on its read date, "
            "although imports/upserts do not retain a reliable historical rating-availability timestamp. "
            "Current embeddings may postdate reads. Held-out books were chosen by the reader; NDCG and "
            "top/bottom cohorts compare synthetic time-block groups, not contemporaneous recommendation slates "
            "or unseen-candidate retrieval."
        ),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("corpus", type=Path)
    parser.add_argument("--backend")
    parser.add_argument("--model")
    parser.add_argument(
        "--without-community-ratings", action="store_true",
        help="Omit the bundled public reference even when enabled in the engine",
    )
    parser.add_argument(
        "--history-mode",
        choices=HISTORY_MODES,
        default="expanding",
        help="History window for held-out splits (default: strictly earlier-day expanding history)",
    )
    parser.add_argument(
        "--min-history",
        type=int,
        default=100,
        help="Minimum strictly earlier reads required before scoring a target (default: 100)",
    )
    args = parser.parse_args()
    if args.min_history < 1:
        parser.error("--min-history must be at least 1")
    records, pair, excluded = prepare(
        load_corpus(args.corpus), args.backend, args.model, min_history=args.min_history
    )
    result = evaluate(
        records, history_mode=args.history_mode, min_history=args.min_history,
        exact_words=uses_local_words(*pair), semantic_interests=uses_semantic_model(*pair),
        book_reference=None if args.without_community_ratings else configured_book_reference(),
    )
    result.update({"backend": pair[0], "model": pair[1], "works": len(records), "excluded": excluded})
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
