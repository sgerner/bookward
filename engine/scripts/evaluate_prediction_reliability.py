#!/usr/bin/env python3
"""Evaluate local prediction discounts on a private, standalone profile backup.

Read-only, no providers. All output is aggregate. Prediction policy provenance
is required in each archived candidate; older archives without it cannot fit.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from contextlib import closing
import json
import math
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import compare_scoring_outcomes as audit
from afterword_engine import evaluation
from afterword_engine.prediction_reliability import SCORING_POLICIES, ObservationSnapshot, evaluate_forward
from afterword_engine.scoring_evidence import (
    V6_SCORING_POLICY_VERSION, V7_SCORING_POLICY_VERSION, V8_SCORING_POLICY_VERSION,
    load_scoring_batch, replay_scoring_batch,
)


def _num(value):
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    try:
        return value if math.isfinite(value) else None
    except OverflowError:
        return None


def _batch_arms(con, batch_id, scoring_policy_version=V8_SCORING_POLICY_VERSION):
    if scoring_policy_version not in SCORING_POLICIES:
        raise ValueError("Unsupported scoring policy version")
    batch = load_scoring_batch(con, batch_id) or {}
    if batch.get("capture_status") != "complete":
        return {}, "missing_batch"
    if batch.get("decision", {}).get("policy", {}).get("version") != scoring_policy_version:
        return {}, "other_policy"
    replay = replay_scoring_batch(batch)
    if not replay["verification"]["matches_archived"]:
        return {}, "replay_mismatch"
    decision = batch["decision"]
    inputs = {int(item["id"]): item for item in decision["candidate_inputs"]}
    identities = {int(item["candidate_id"]): item["identity_hash"] for item in batch["candidate_links"]}
    full = {int(row["candidate_id"]): row["base_score"] for row in replay["candidate_outputs"]}
    valid = {}
    for cid, item in inputs.items():
        rating = _num(item.get("llm_rating_adjustment"))
        save = _num(item.get("llm_save_adjustment"))
        total = _num(item.get("llm_adjustment"))
        predicted = _num(item.get("llm_predicted_rating"))
        chance = _num(item.get("llm_save_chance"))
        policy = item.get("prediction_policy")
        if not isinstance(policy, str) or not policy.strip():
            continue
        if rating is None or predicted is None or not 0 < predicted <= 5 or total is None:
            continue
        if item.get("llm_save_adjustment") is not None and save is None:
            continue
        if item.get("llm_save_chance") is not None and (chance is None or not 0 <= chance <= 100 or save is None):
            continue
        if save is not None and chance is None:
            continue
        combined = round(max(-45.0, min(45.0, rating + (save or 0))), 2)
        if abs(combined - total) > 0.011:
            continue
        valid[cid] = (rating, save, predicted, chance, policy)

    if not valid:
        return {}, "missing_or_ambiguous_prediction"

    # The archive stores components rounded to two decimals. Evaluate both
    # ends of their possible pre-rounding ranges; accept an arm only when the
    # final replayed, rounded scores agree. Never invent unavailable precision.
    arms = {}
    for signal in ("rating", "save"):
        for factor, label in ((0.5, "half"), (0.0, "zero")):
            for side in (-1, 1):
                changed = dict(decision)
                changed["candidate_inputs"] = []
                for original in decision["candidate_inputs"]:
                    item = dict(original)
                    cid = int(item["id"])
                    if cid in valid:
                        rating, save, _, _, _ = valid[cid]
                        r_factor = factor if signal == "rating" else 1.0
                        s_factor = factor if signal == "save" else 1.0
                        uncertainty = 0.00500001 * (r_factor + (s_factor if save is not None else 0))
                        value = r_factor * rating + s_factor * (save or 0) + side * uncertainty
                        item["llm_adjustment"] = round(max(-45.0, min(45.0, value)), 2)
                    changed["candidate_inputs"].append(item)
                scores = replay_scoring_batch(changed)["candidate_outputs"]
                arms[(signal, label, side)] = {int(row["candidate_id"]): row["base_score"] for row in scores}
    result = {}
    for cid, (rating, save, predicted, chance, policy) in valid.items():
        for signal in ("rating", "save"):
            if signal == "save" and (save is None or chance is None):
                continue
            half_lo, half_hi = arms[(signal, "half", -1)][cid], arms[(signal, "half", 1)][cid]
            zero_lo, zero_hi = arms[(signal, "zero", -1)][cid], arms[(signal, "zero", 1)][cid]
            if half_lo != half_hi or zero_lo != zero_hi:
                continue
            result[(cid, identities[cid], signal)] = {
                "prediction_policy": policy, "prediction": predicted if signal == "rating" else chance,
                "scoring_policy_version": scoring_policy_version,
                "full": full[cid], "half": half_lo, "zero": zero_lo,
                "scored_at": batch.get("captured_at"),
            }
    return result, "missing_or_ambiguous_prediction"


def _make_snapshot(con, source, cutoff, scoring_policy_version=V8_SCORING_POLICY_VERSION):
    if scoring_policy_version not in SCORING_POLICIES:
        raise ValueError("Unsupported scoring policy version")
    rows = evaluation.load_rows(source, cutoff=cutoff)
    exclusions = defaultdict(Counter)
    all_by_run = defaultdict(list)
    for row in rows:
        all_by_run[row["run_id"]].append(("exposures", row))
    first = {}
    for items in audit._linked_batches(con, all_by_run, exclusions).values():
        for _, row, identity in items:
            shown = evaluation._time(row.get("presented_at"))
            if shown is None:
                continue
            order = (shown, str(row["run_id"]), str(row["impression_id"]))
            previous = first.get(identity)
            if previous is None or order[0] < previous[0][0]:
                first[identity] = (order, False)
            elif order[0] == previous[0][0] and order != previous[0]:
                first[identity] = (previous[0], True)

    observations = defaultdict(list)
    for signal, kinds in (("save", audit.FACETS["save_vs_pass"]), ("rating", evaluation.RATING_KINDS)):
        for row in evaluation._facet_rows(rows, kinds):
            label = row["label"]
            if signal == "save" and not audit._explicit_intent(row):
                exclusions[signal]["ambiguous_intent"] += 1
                continue
            row["label"] = int(label == 1) if signal == "rating" else int(label > .5)
            observations[row["run_id"]].append((signal, row))
    result = []
    for batch_id, items in audit._linked_batches(con, observations, exclusions).items():
        try:
            scores, reason = _batch_arms(con, batch_id, scoring_policy_version)
        except (ValueError, TypeError, KeyError, OverflowError):
            scores, reason = {}, "invalid_batch"
        for signal, row, identity in items:
            shown = evaluation._time(row.get("presented_at"))
            order = (shown, str(row["run_id"]), str(row["impression_id"]))
            if identity not in first or first[identity] != (order, False):
                exclusions[signal]["not_first_verified_exposure"] += 1
                continue
            score = scores.get((row["candidate_id"], identity, signal))
            if score is None:
                exclusions[signal][reason] += 1
                continue
            result.append({**row, **score, "identity": identity, "signal": signal})
    return ObservationSnapshot(cutoff, tuple(result), frozenset(first)), {
        name: dict(counts) for name, counts in exclusions.items()
    }


def report(path, train_at, end_at, policy, scoring_policy_version=V8_SCORING_POLICY_VERSION):
    if scoring_policy_version not in SCORING_POLICIES:
        raise ValueError("Unsupported scoring policy version")
    if Path(str(path) + "-wal").exists() and Path(str(path) + "-wal").stat().st_size:
        raise ValueError("Standalone backup required")
    with tempfile.TemporaryDirectory(prefix="bookward-reliability-") as directory:
        snapshot = Path(directory) / "snapshot.sqlite"
        shutil.copyfile(path, snapshot)
        with closing(sqlite3.connect(snapshot.resolve().as_uri() + "?mode=ro", uri=True)) as con:
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA query_only=ON")
            training, train_excluded = _make_snapshot(con, snapshot, train_at, scoring_policy_version)
            holdout, test_excluded = _make_snapshot(con, snapshot, end_at, scoring_policy_version)
            result = evaluate_forward(training, holdout, policy, scoring_policy_version=scoring_policy_version)
            result["adapter_exclusions"] = {"train": train_excluded, "holdout_snapshot": test_excluded}
            return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path, help="standalone SQLite backup for one profile")
    parser.add_argument("--train-cutoff", required=True, help="UTC ISO timestamp, exclusive")
    parser.add_argument("--holdout-cutoff", required=True, help="UTC ISO timestamp, exclusive")
    parser.add_argument("--prediction-policy", required=True, help="exact archived prediction policy identifier")
    parser.add_argument("--scoring-policy", choices=("v6", "v7", "v8"), default="v8",
                        help="archived scoring policy to analyze (default: v8)")
    args = parser.parse_args()
    train_at, end_at = evaluation._time(args.train_cutoff), evaluation._time(args.holdout_cutoff)
    if train_at is None or end_at is None or len(args.train_cutoff.strip()) <= 10 or len(args.holdout_cutoff.strip()) <= 10:
        parser.error("Use precise ISO timestamps for both cutoffs.")
    try:
        scoring_policy_version = {"v6": V6_SCORING_POLICY_VERSION, "v7": V7_SCORING_POLICY_VERSION,
                                  "v8": V8_SCORING_POLICY_VERSION}[args.scoring_policy]
        result = report(args.snapshot, train_at, end_at, args.prediction_policy, scoring_policy_version)
    except (sqlite3.Error, ValueError, TypeError, KeyError, OSError):
        parser.error("Could not verify this standalone profile backup and cutoffs.")
    print(json.dumps(result, indent=2, sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()
