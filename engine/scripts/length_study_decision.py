"""Predeclared joint gates for the offline page-count comparison."""
from __future__ import annotations

from functools import partial
from typing import Any

import numpy as np

from evaluate_semantic_transfer import paired_effect
from length_study_data import BLOCK, PANELS

DRAWS = 2000
PRIMARY = ("books", "kindle-blocked")
STRESS = ("partial", "skew", "candidates", "noise", "sparse", "no-reference")
SHUFFLES = tuple(f"shuffle_{i}" for i in range(8))
NATIVE_ARMS = ("v10", "choice", *SHUFFLES, "peer", "challenger")
MAX_CONTROL_BLOCKS = 128
CONTRASTS = {
    "hits": ("v10", "peer", "choice"),
    "personal_high": ("v10",),
    "auc": ("v10", "choice", "mean_shuffle"),
    "avoid_low_auc": ("v10",),
}


def equal_catalogs(records, draws=DRAWS):
    """Bootstrap whole groups independently, then average the two catalog effects."""
    result = {}
    rng = np.random.default_rng(1112)
    if not all(records.get(p) for p in PRIMARY):
        return result
    for metric, controls in CONTRASTS.items():
        estimates: dict[str, Any] = {}
        for control in controls:
            effects, bootstrap, sizes = [], [], []
            for name in PRIMARY:
                actual = [r["challenger"][metric] for r in records[name]]
                if control == "mean_shuffle":
                    base = np.asarray([
                        [r[arm][metric] for arm in SHUFFLES] for r in records[name]
                    ], dtype=float).mean(axis=1)
                else:
                    base = [r[control][metric] for r in records[name]]
                diff = np.asarray([actual, base], dtype=float).T
                valid = np.isfinite(diff).all(axis=1)
                delta = np.where(valid, diff[:, 0] - diff[:, 1], 0.0)
                sums = delta.reshape(-1, BLOCK).sum(axis=1)
                counts = valid.reshape(-1, BLOCK).sum(axis=1)
                if not counts.sum():
                    break
                sizes.append(int(counts.sum()))
                effects.append(float(sums.sum() / counts.sum()))
                sampled = np.empty(draws)
                for start in range(0, draws, 128):
                    part = sampled[start:start + 128]
                    indices = rng.integers(len(sums), size=(len(part), len(sums)))
                    denominator = counts[indices].sum(axis=1)
                    part.fill(np.nan)
                    np.divide(sums[indices].sum(axis=1), denominator, where=denominator > 0, out=part)
                bootstrap.append(sampled)
            if len(effects) != len(PRIMARY):
                continue
            combined = np.mean(bootstrap, axis=0)
            finite = combined[np.isfinite(combined)]
            estimates["readers"] = sum(sizes)
            estimates[f"vs_{control}"] = {
                "delta": float(np.mean(effects)), "draws": len(finite),
                "ci95": np.quantile(finite, [0.025, 0.975]).tolist() if len(finite) else None,
            }
        result[metric] = estimates
    return result


def _check_panel(report):
    panel, condition = report["panel"], report["condition"]
    primary = panel in PRIMARY and condition == "native"
    safety_only = panel not in PRIMARY
    minimum = 32 if safety_only else 80
    blocks = report["blocks"]
    if blocks < minimum or report["readers"] != BLOCK * blocks or report["draws"] != DRAWS:
        return ["insufficient or incomplete groups"]
    sampled = report["sampling"]["blocks"]
    if blocks != (min(sampled, MAX_CONTROL_BLOCKS) if condition in STRESS else sampled):
        return ["inconsistent group count"]
    if report["counts"].get("eligible", 0) < (100 if condition != "native" else minimum * 4):
        return ["insufficient length coverage"]
    failures = []
    effect = partial(paired_effect, report, failures, base="v10")
    high, _, upper_high = effect("hits")
    low, lower_low, _ = effect("low")
    net, _, _ = effect("net_hits")
    _, lower_rate, _ = effect("low", rate=True)
    auc, _, upper_auc = effect("auc", support=80 if safety_only else 220)
    avoid, _, upper_avoid = effect("avoid_low_auc", support=30 if safety_only else 80)
    stars, _, upper_stars = effect("observed_mean")
    personal, _, upper_personal = effect("personal_high")
    if primary:
        if min(high, net, personal) <= 0 or auc < -0.002:
            failures.append("no individual recovery or lower judged accuracy")
        if low > 0.008 or avoid < -0.005 or stars < -0.010:
            failures.append("primary safety margin missed")
    if upper_high < -0.005 or upper_personal < -0.005:
        failures.append("recovery loss")
    if lower_low > 0.005 or lower_rate > 0.003:
        failures.append("more low ratings")
    if upper_auc < -0.002 or upper_avoid < -0.002 or upper_stars < -0.005:
        failures.append("loss among judged books")
    if condition in ("partial", "skew", "candidates"):
        if abs(effect("known_length")[0]) > 0.15:
            failures.append("large shift toward or away from books with page counts")
    for metric in ("new_author_hits", "filtered_high"):
        unfamiliar, _, upper = effect(metric)
        if upper < -0.005 or (primary and unfamiliar < -0.002):
            failures.append(f"unfamiliar author loss on {metric}")
    return failures


def decision(report, inputs, phase):
    """Verify report completeness and recompute every decision from the estimates."""
    if phase not in ("validation", "test") or report.get("phase") != phase or report.get("inputs") != inputs:
        raise ValueError("Wrong phase or study fingerprint")
    required = {(panel, "native") for panel in PANELS}
    required.update((p, c) for p in PRIMARY for c in STRESS)
    if phase == "test":
        required.add(("crossing", "crossing"))
    observed = {(row["panel"], row["condition"]) for row in report["cells"]}
    if observed != required or len(report["cells"]) != len(required):
        raise ValueError("Missing, duplicate or unexpected comparisons")
    failures = []
    for cell in report["cells"]:
        failures.extend(f'{cell["panel"]}/{cell["condition"]} {reason}' for reason in _check_panel(cell))
    effect = partial(paired_effect, {"metrics": report["balanced"]}, failures)
    for metric, minimum in (("hits", 0.012), ("personal_high", 0.0), ("auc", 0.002)):
        delta, lower, _ = effect(metric, base="v10")
        if delta < minimum or lower <= 0:
            failures.append(f"insufficient combined benefit on {metric}")
    alternate, lower, _ = effect("hits", base="peer")
    if alternate < 0.015 or lower <= 0:
        failures.append("own history does not beat another reader")
    if effect("hits", base="choice")[0] < -0.010:
        failures.append("loss against choices alone")
    for control in ("choice", "mean_shuffle"):
        if effect("auc", base=control)[0] <= 0:
            failures.append(f"no additional judged benefit against {control}")
    return {"passed": not failures, "failures": failures}


def require_validation(report, inputs):
    if not decision(report, inputs, "validation")["passed"]:
        raise ValueError("Validation did not pass. Leave test judgments closed.")
