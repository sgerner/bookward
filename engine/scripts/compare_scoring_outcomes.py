#!/usr/bin/env python3
"""Compare v4 and v5 before shelf and serving adjustments on one offline profile snapshot.

Only replayable v5 impressions with actual subsequent feedback enter the
comparison. Nothing is sent, rescored in storage, or read from a live model.
The output contains counts and aggregate metrics only.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from contextlib import closing
import json
import math
from pathlib import Path
import random
import shutil
import sqlite3
import sys
import tempfile

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from afterword_engine import evaluation
from afterword_engine.decision_evidence import load_decision_evidence
from afterword_engine.scoring_evidence import (
    V5_SCORING_POLICY_VERSION, load_scoring_batch, replay_scoring_batch,
)


FACETS = {
    "rating_4plus": evaluation.RATING_KINDS,
    "save_vs_pass": frozenset({"save", "reject", "explicit_feedback"}),
    "completion_vs_dnf": evaluation.READ_COMPLETION_KINDS | evaluation.NON_COMPLETION_KINDS,
}


def _paired_run_interval(rows, old_key="v4", new_key="v5"):
    """Resample whole recommendation runs and compare on the same books in each draw."""
    clusters = defaultdict(list)
    for row in rows:
        clusters[row["run_id"]].append(row)
    groups = list(clusters.values())
    draws = evaluation.DEFAULT_BOOTSTRAP_ITERATIONS
    rng = random.Random(2612)
    deltas = []
    for _ in range(draws):
        sample = [row for group in rng.choices(groups, k=len(groups)) for row in group]
        old = evaluation.ips_auc(sample, score_key=old_key)
        new = evaluation.ips_auc(sample, score_key=new_key)
        if old is not None and new is not None:
            deltas.append(new - old)
    # Many books can come from a single unusual run. Withhold the interval
    # if more than 5% of the draws have no comparable pair of outcomes.
    interval = None
    if deltas and len(deltas) >= 0.95 * draws:
        interval = np.quantile(deltas, [0.025, 0.975]).tolist()
    return {"draws": draws, "valid": len(deltas), "delta_ci95": interval}


def _summary(rows, excluded):
    positives = sum(row["label"] == 1 for row in rows)
    counts = {
        "runs": len({row["run_id"] for row in rows}),
        "labeled_impressions": len(rows),
        "positive_impressions": positives,
        "negative_impressions": len(rows) - positives,
    }
    below = [key for key, minimum in evaluation.DEFAULT_MINIMUMS.items() if counts[key] < minimum]
    # Keep the existing evaluation floors. Very small personal samples
    # should not turn into a seemingly precise preference for either rule.
    result = {**counts, "excluded": dict(excluded), "below_minimum": below}
    if not below:
        old = evaluation.ips_auc(rows, score_key="v4")
        new = evaluation.ips_auc(rows, score_key="v5")
        if old is not None and new is not None:
            result["ips_auc"] = {"v4": old, "v5": new, "delta": new - old}
            result["run_bootstrap"] = _paired_run_interval(rows)
    return result


def _linked_batches(con, observations, excluded):
    batches = defaultdict(list)
    for run_id, items in observations.items():
        try:
            run = load_decision_evidence(con, run_id, include_vectors=False) or {}
        except ValueError:
            run = {}
        provenance = run.get("decision", {}).get("base_score_provenance") or {}
        links = {r["candidate_id"]: r for r in provenance.get("candidates", [])}
        served = {r["candidate_id"]: r for r in run.get("served_exposures", [])}
        for facet, row in items:
            candidate = row["candidate_id"]
            link = links.get(candidate, {})
            card = served.get(candidate, {})
            if (
                link.get("status") != "replayable" or not link.get("score_batch_id")
                or not link.get("score_matches_batch") or not link.get("identity_matches_batch")
                or link.get("embedding_freshness") == "embedding_model_mismatch"
                or link.get("input_freshness") != "matches_batch_input"
                or card.get("snapshot_status") != "complete" or not card.get("identity_hash")
                or any(card.get(k) != row[k] for k in ("score", "rank", "presented_at", "propensity"))
            ):
                excluded[facet]["unverified_exposure"] += 1
                continue
            batches[link["score_batch_id"]].append((facet, row, card["identity_hash"]))
    return batches


def _batch_scores(con, batch_id):
    batch = load_scoring_batch(con, batch_id) or {}
    decision = batch.get("decision", {})
    if batch.get("capture_status") != "complete":
        return {}, "missing_batch"
    if decision.get("policy", {}).get("version") != V5_SCORING_POLICY_VERSION:
        return {}, "other_policy"
    replay = replay_scoring_batch(batch, compare_v4=True)
    if not replay["verification"]["matches_archived"]:
        return {}, "replay_mismatch"
    identities = {r["candidate_id"]: r["identity_hash"] for r in batch["candidate_links"]}
    inputs = {int(item["id"]): item for item in decision["candidate_inputs"]}
    def valid(value):
        return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)

    variants = {}
    for name, keep_rating, keep_save in (
        ("neither", False, False), ("rating_only", True, False), ("save_only", False, True),
    ):
        changed = dict(decision)
        changed["candidate_inputs"] = []
        for item in decision["candidate_inputs"]:
            candidate = dict(item)
            rating, save = candidate.get("llm_rating_adjustment"), candidate.get("llm_save_adjustment")
            candidate["llm_adjustment"] = round(max(-45.0, min(45.0,
                (float(rating) if keep_rating and valid(rating) else 0)
                + (float(save) if keep_save and valid(save) else 0))), 2)
            changed["candidate_inputs"].append(candidate)
        variant = replay_scoring_batch(changed)
        variants[name] = {r["candidate_id"]: r["base_score"] for r in variant["candidate_outputs"]}

    result = {}
    for output in replay["candidate_outputs"]:
        cid = output["candidate_id"]
        item = inputs[cid]
        rating, save, total = (item.get(k) for k in (
            "llm_rating_adjustment", "llm_save_adjustment", "llm_adjustment"))
        has_rating = valid(rating) and valid(item.get("llm_predicted_rating")) and 0 < item["llm_predicted_rating"] <= 5
        has_save = valid(save) and valid(item.get("llm_save_chance")) and 0 <= item["llm_save_chance"] <= 100
        components_valid = (
            valid(total) and (rating is None or valid(rating)) and (save is None or valid(save))
            and abs(total - round(max(-45.0, min(45.0, float(rating or 0) + float(save or 0))), 2)) <= 0.011
        )
        result[(cid, identities[cid])] = {
            "v4": replay["v4_base_scores"][cid], "v5": output["base_score"],
            "scoring_captured_at": batch.get("captured_at"),
            **{name: scores[cid] for name, scores in variants.items()},
            "rating_available": has_rating and components_valid,
            "save_available": has_save and components_valid,
            "predicted_rating": item.get("llm_predicted_rating") if has_rating and components_valid else None,
            "save_chance": item.get("llm_save_chance") if has_save and components_valid else None,
        }
    return result, "identity_mismatch"


def extract_observations(con, rows):
    """Return private verified per-facet event observations and exclusion counts.

    Returned rows contain identifiers and must not be published or persisted in reports.
    """
    observations = defaultdict(list)
    excluded = {facet: Counter() for facet in FACETS}
    paired = {facet: {} for facet in FACETS}
    for facet, kinds in FACETS.items():
        for row in evaluation._facet_rows(rows, kinds):
            shown = evaluation._time(row.get("presented_at"))
            labeled = evaluation._time(row.get("attributed_at"))
            if shown is None or labeled is None or labeled <= shown:
                excluded[facet]["unverified_timing"] += 1
                continue
            if not (math.isfinite(row["confidence"]) and math.isfinite(row["propensity"])
                    and row["confidence"] > 0 and 0 < row["propensity"] <= 1):
                excluded[facet]["unusable_weight"] += 1
                continue
            if facet == "save_vs_pass" and row["label"] == 0.5:
                excluded[facet]["neutral"] += 1
                continue
            # Live completion labels give partial credit for 3½ stars,
            # while reconstructed records can call that neutral. Only a
            # full positive label represents at least four stars in both.
            if facet == "rating_4plus":
                row["label"] = int(row["label"] == 1)
            elif facet == "completion_vs_dnf":
                row["label"] = int(row["label_kind"] in evaluation.READ_COMPLETION_KINDS)
            else:
                row["label"] = int(row["label"] > 0.5)
            observations[row["run_id"]].append((facet, row))

    for batch_id, items in _linked_batches(con, observations, excluded).items():
        try:
            scores, reason = _batch_scores(con, batch_id)
        except ValueError:
            scores, reason = {}, "invalid_batch"
        for facet, row, identity in items:
            pair = scores.get((row["candidate_id"], identity))
            if pair is None:
                excluded[facet][reason] += 1
                continue
            if isinstance(pair, dict):
                captured = evaluation._time(pair.get("scoring_captured_at"))
                if captured is None or captured > evaluation._time(row["presented_at"]):
                    excluded[facet]["unverified_scoring_time"] += 1
                    continue
            # Choose by time, never by score or by the sign of feedback.
            order = (evaluation._time(row["presented_at"]), str(row["impression_id"]))
            if identity in paired[facet]:
                excluded[facet]["repeat"] += 1
                if order >= paired[facet][identity][0]:
                    continue
            row_scores = pair if isinstance(pair, dict) else {"v4": pair[0], "v5": pair[1]}
            paired[facet][identity] = order, {**row, **row_scores}

    return {facet: [row for _, row in matches.values()] for facet, matches in paired.items()}, excluded


def _counts(rows):
    positives = sum(row["label"] == 1 for row in rows)
    counts = {"runs": len({row["run_id"] for row in rows}), "labeled_impressions": len(rows),
              "positive_impressions": positives, "negative_impressions": len(rows) - positives}
    return {**counts, "below_minimum": [k for k, v in evaluation.DEFAULT_MINIMUMS.items() if counts[k] < v]}


def _prediction_comparison(rows, required, old, new):
    cohort = [row for row in rows if all(row.get(key + "_available") for key in required)]
    result = _counts(cohort)
    if not result["below_minimum"]:
        before = evaluation.ips_auc(cohort, score_key=old)
        after = evaluation.ips_auc(cohort, score_key=new)
        if before is not None and after is not None:
            result["ips_auc"] = {"without": before, "with": after, "delta": after - before}
            result["run_bootstrap"] = _paired_run_interval(cohort, old, new)
    return result


def _prediction_diagnostics(rows, facet):
    if facet == "save_vs_pass":
        cohort = [r for r in rows if r.get("save_available")]
        key = "save_chance"
    elif facet == "rating_4plus":
        cohort = [r for r in rows if r.get("rating_available")]
        key = "predicted_rating"
    else:
        return None
    result = _counts(cohort)
    if not result["below_minimum"]:
        weights = [r["confidence"] / max(evaluation.DEFAULT_MIN_PROPENSITY, r["propensity"]) for r in cohort]
        weight_sum = sum(weights)
        result["effective_sample_size"] = weight_sum ** 2 / sum(w * w for w in weights)
        result["mean_prediction"] = sum(w * r[key] for w, r in zip(weights, cohort, strict=True)) / weight_sum
        result["observed_positive_rate"] = sum(w * r["label"] for w, r in zip(weights, cohort, strict=True)) / weight_sum
        if key == "save_chance":
            result["brier"] = sum(w * (r[key] / 100 - r["label"]) ** 2 for w, r in zip(weights, cohort, strict=True)) / weight_sum
        else:
            for label, name in ((0, "mean_prediction_negative"), (1, "mean_prediction_positive")):
                result[name] = sum(w * r[key] for w, r in zip(weights, cohort, strict=True) if r["label"] == label) / sum(w for w, r in zip(weights, cohort, strict=True) if r["label"] == label)
    return result


def _facet_summary(rows, excluded, facet):
    summary = _summary(rows, excluded)
    summary["propensity_floor_count"] = sum(r["propensity"] < evaluation.DEFAULT_MIN_PROPENSITY for r in rows)
    summary["prediction_ablation"] = {
        "rating": _prediction_comparison(rows, ("rating",), "neither", "rating_only"),
        "save": _prediction_comparison(rows, ("save",), "neither", "save_only"),
        "joint": _prediction_comparison(rows, ("rating", "save"), "neither", "v5"),
        "rating_given_save": _prediction_comparison(rows, ("rating", "save"), "save_only", "v5"),
        "save_given_rating": _prediction_comparison(rows, ("rating", "save"), "rating_only", "v5"),
    }
    diagnostics = _prediction_diagnostics(rows, facet)
    if diagnostics is not None:
        summary["prediction_diagnostics"] = diagnostics
    return summary


def compare(con, rows):
    """Aggregate verified observations without exposing individual records."""
    observations, excluded = extract_observations(con, rows)
    return {
        "scope": "Observed outcomes on served v5 books only. No estimate of unshown books or causal effect.",
        "minimums": dict(evaluation.DEFAULT_MINIMUMS),
        "discovery_impressions": len(rows),
        "outcome_coverage": {
            facet: {"with_outcome": len(evaluation._facet_rows(rows, kinds)),
                    "without_outcome": len(rows) - len(evaluation._facet_rows(rows, kinds))}
            for facet, kinds in FACETS.items()
        },
        **{
            facet: _facet_summary(matched, excluded[facet], facet)
            for facet, matched in observations.items()
        },
    }


def report(path):
    # A standalone SQLite backup is copied to a private temporary directory:
    # even SQLite's read-only WAL bookkeeping then cannot touch the source.
    wal = Path(str(path) + "-wal")
    if wal.exists() and wal.stat().st_size:
        raise ValueError("A standalone SQLite backup is required")
    with tempfile.TemporaryDirectory(prefix="bookward-outcomes-") as directory:
        snapshot = Path(directory) / "snapshot.sqlite"
        shutil.copyfile(path, snapshot)
        rows = evaluation.load_rows(snapshot)
        with closing(sqlite3.connect(snapshot.resolve().as_uri() + "?mode=ro", uri=True)) as con:
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA query_only=ON")
            return compare(con, rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path, help="SQLite backup for one profile")
    args = parser.parse_args()
    try:
        result = report(args.snapshot)
    except (sqlite3.Error, ValueError, TypeError, KeyError, OSError):
        parser.error("Could not verify this profile snapshot. Use a complete SQLite backup with ranking evidence.")
    print(json.dumps(result, indent=2, sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()
