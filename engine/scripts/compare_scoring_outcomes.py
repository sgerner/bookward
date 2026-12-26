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
from pathlib import Path
import random
import sqlite3
import sys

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
}


def _paired_run_interval(rows):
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
        old = evaluation.ips_auc(sample, score_key="v4")
        new = evaluation.ips_auc(sample, score_key="v5")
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
    return {
        (r["candidate_id"], identities[r["candidate_id"]]): (
            replay["v4_base_scores"][r["candidate_id"]], r["base_score"],
        )
        for r in replay["candidate_outputs"]
    }, "identity_mismatch"


def compare(con, rows):
    """Use only feedback linked to the original served book and score inputs."""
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
            if not (row["confidence"] > 0 and 0 < row["propensity"] <= 1):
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
            # Choose by time, never by score or by the sign of feedback.
            order = (evaluation._time(row["presented_at"]), str(row["impression_id"]))
            if identity in paired[facet]:
                excluded[facet]["repeat"] += 1
                if order >= paired[facet][identity][0]:
                    continue
            paired[facet][identity] = order, {**row, "v4": pair[0], "v5": pair[1]}

    return {
        "scope": "Observed outcomes on served v5 books only. No estimate of unshown books or causal effect.",
        "minimums": dict(evaluation.DEFAULT_MINIMUMS),
        "discovery_impressions": len(rows),
        **{
            facet: _summary([row for _, row in matches.values()], excluded[facet])
            for facet, matches in paired.items()
        },
    }


def report(path):
    rows = evaluation.load_rows(path)
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as con:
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
