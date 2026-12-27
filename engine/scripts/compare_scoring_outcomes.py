#!/usr/bin/env python3
"""Compare successive scoring policies before shelf and serving adjustments on one offline profile snapshot.

Only replayable impressions with actual subsequent feedback enter the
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
from afterword_engine.run_metadata import is_discovery_exposure_snapshot
from afterword_engine.scoring_evidence import (
    V5_SCORING_POLICY_VERSION, V6_SCORING_POLICY_VERSION, V7_SCORING_POLICY_VERSION, V8_SCORING_POLICY_VERSION,
    V9_SCORING_POLICY_VERSION, V10_SCORING_POLICY_VERSION, load_scoring_batch, replay_scoring_batch,
)


PREVIOUS_POLICY = {"v5": "v4", "v6": "v5", "v7": "v6", "v8": "v7", "v9": "v8", "v10": "v9"}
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


def _summary(rows, excluded, old_key="v4", new_key="v5"):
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
        old = evaluation.ips_auc(rows, score_key=old_key)
        new = evaluation.ips_auc(rows, score_key=new_key)
        if old is not None and new is not None:
            result["ips_auc"] = {old_key: old, new_key: new, "delta": new - old}
            result["run_bootstrap"] = _paired_run_interval(rows, old_key, new_key)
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
                or not is_discovery_exposure_snapshot(card.get("candidate_snapshot_json"))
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
    version = decision.get("policy", {}).get("version")
    if version == V10_SCORING_POLICY_VERSION:
        old, current = "v9", "v10"
        replay = replay_scoring_batch(batch, compare_v9=True)
    elif version == V8_SCORING_POLICY_VERSION:
        old, current = "v7", "v8"
        replay = replay_scoring_batch(batch, compare_v7=True)
    elif version == V9_SCORING_POLICY_VERSION:
        old, current = "v8", "v9"
        replay = replay_scoring_batch(batch, compare_v8=True)
    elif version == V7_SCORING_POLICY_VERSION:
        old, current = "v6", "v7"
        replay = replay_scoring_batch(batch, compare_v6=True)
    elif version == V6_SCORING_POLICY_VERSION:
        old, current = "v5", "v6"
        replay = replay_scoring_batch(batch, compare_v5=True)
    elif version == V5_SCORING_POLICY_VERSION:
        old, current = "v4", "v5"
        replay = replay_scoring_batch(batch, compare_v4=True)
    else:
        return {}, "other_policy"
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
        endpoints = []
        for side in (-1, 1):
            changed = dict(decision)
            changed["candidate_inputs"] = []
            for item in decision["candidate_inputs"]:
                candidate = dict(item)
                rating, save = candidate.get("llm_rating_adjustment"), candidate.get("llm_save_adjustment")
                uncertainty = .00500001 * (int(keep_rating and valid(rating)) + int(keep_save and valid(save)))
                value = ((float(rating) if keep_rating and valid(rating) else 0)
                         + (float(save) if keep_save and valid(save) else 0) + side * uncertainty)
                candidate["llm_adjustment"] = round(max(-45.0, min(45.0, value)), 2)
                changed["candidate_inputs"].append(candidate)
            variant = replay_scoring_batch(changed)
            endpoints.append({r["candidate_id"]: r["base_score"] for r in variant["candidate_outputs"]})
        variants[name] = {cid: value if value == endpoints[1].get(cid) else None
                          for cid, value in endpoints[0].items()}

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
            old: replay[f"{old}_base_scores"][cid], current: output["base_score"],
            "scoring_captured_at": batch.get("captured_at"),
            **{name: scores[cid] for name, scores in variants.items()},
            "rating_available": has_rating and components_valid,
            "save_available": has_save and components_valid,
            "predicted_rating": item.get("llm_predicted_rating") if has_rating and components_valid else None,
            "save_chance": item.get("llm_save_chance") if has_save and components_valid else None,
        }
    return result, "identity_mismatch"


def _explicit_intent(row):
    """Accept only verified binary save/reject labels, including legacy feedback."""
    kind, label = row.get("label_kind"), row.get("label")
    if isinstance(label, bool) or label not in (0, 1):
        return False
    return ((kind == "save" and label == 1) or (kind == "reject" and label == 0)
            or kind == "explicit_feedback")


def _ordered(first, second, *, inclusive=False):
    left, right = evaluation._time(first), evaluation._time(second)
    if left is None or right is None:
        return False
    # A date-only earlier timestamp denotes an unknown time on that day.
    if isinstance(first, str) and len(first.strip()) == 10 and left.date() == right.date():
        return False
    return left <= right if inclusive else left < right


def extract_observations(con, rows, policy="v5"):
    """Return private verified per-facet event observations and exclusion counts.

    Returned rows contain identifiers and must not be published or persisted in reports.
    """
    if policy not in PREVIOUS_POLICY:
        raise ValueError("Unknown scoring policy")
    observations = defaultdict(list)
    excluded = {facet: Counter() for facet in FACETS}
    paired = {facet: {} for facet in FACETS}
    for facet, kinds in FACETS.items():
        for row in evaluation._facet_rows(rows, kinds):
            shown = evaluation._time(row.get("presented_at"))
            labeled = evaluation._time(row.get("attributed_at"))
            if shown is None or labeled is None or not _ordered(row.get("presented_at"), row.get("attributed_at")):
                excluded[facet]["unverified_timing"] += 1
                continue
            if not (math.isfinite(row["confidence"]) and math.isfinite(row["propensity"])
                    and row["confidence"] > 0 and 0 < row["propensity"] <= 1):
                excluded[facet]["unusable_weight"] += 1
                continue
            if facet == "save_vs_pass" and not _explicit_intent(row):
                excluded[facet]["ambiguous_intent"] += 1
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
                expected = {policy, PREVIOUS_POLICY[policy]}
                versions = {key for key in pair if key.startswith("v") and key[1:].isdigit()}
                if versions != expected:
                    excluded[facet]["other_policy"] += 1
                    continue
            elif policy != "v5":
                excluded[facet]["other_policy"] += 1
                continue
            if isinstance(pair, dict):
                captured = evaluation._time(pair.get("scoring_captured_at"))
                if captured is None or not _ordered(pair.get("scoring_captured_at"), row["presented_at"], inclusive=True):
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
    cohort = [row for row in rows if all(row.get(key + "_available") for key in required)
              and row.get(old) is not None and row.get(new) is not None]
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


def _facet_summary(rows, excluded, facet, policy="v5"):
    summary = _summary(rows, excluded, PREVIOUS_POLICY[policy], policy)
    summary["propensity_floor_count"] = sum(r["propensity"] < evaluation.DEFAULT_MIN_PROPENSITY for r in rows)
    summary["prediction_ablation"] = {
        "rating": _prediction_comparison(rows, ("rating",), "neither", "rating_only"),
        "save": _prediction_comparison(rows, ("save",), "neither", "save_only"),
        "joint": _prediction_comparison(rows, ("rating", "save"), "neither", policy),
        "rating_given_save": _prediction_comparison(rows, ("rating", "save"), "save_only", policy),
        "save_given_rating": _prediction_comparison(rows, ("rating", "save"), "rating_only", policy),
    }
    diagnostics = _prediction_diagnostics(rows, facet)
    if diagnostics is not None:
        summary["prediction_diagnostics"] = diagnostics
    return summary


def compare(con, rows, policy="v5"):
    """Aggregate verified observations without exposing individual records."""
    observations, excluded = extract_observations(con, rows, policy)
    return {
        "scope": f"Observed outcomes on served {policy} books only. No estimate of unshown books or causal effect.",
        "compared_policy": policy,
        "comparator_policy": PREVIOUS_POLICY[policy],
        "minimums": dict(evaluation.DEFAULT_MINIMUMS),
        "discovery_impressions": len(rows),
        "coverage_scope": "Snapshot-wide pre-verification counts across all scoring policies; not performance estimates.",
        "outcome_coverage": {
            facet: {"with_outcome": len(evaluation._facet_rows(rows, kinds)),
                    "without_outcome": len(rows) - len(evaluation._facet_rows(rows, kinds))}
            for facet, kinds in FACETS.items()
        },
        **{
            facet: _facet_summary(matched, excluded[facet], facet, policy)
            for facet, matched in observations.items()
        },
    }


def report(path, policy="v5"):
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
            return compare(con, rows, policy)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path, help="SQLite backup for one profile")
    parser.add_argument("--policy", choices=tuple(PREVIOUS_POLICY), default="v5", help="Policy used when books were scored")
    args = parser.parse_args()
    try:
        result = report(args.snapshot, args.policy)
    except (sqlite3.Error, ValueError, TypeError, KeyError, OSError):
        parser.error("Could not verify this profile snapshot. Use a complete SQLite backup with ranking evidence.")
    print(json.dumps(result, indent=2, sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()
