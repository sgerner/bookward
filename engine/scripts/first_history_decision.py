"""Pair comparisons over whole shared inventories, weighting reader groups equally."""
from __future__ import annotations

from functools import partial

import numpy as np

from evaluate_semantic_transfer import paired_effect
from first_history_data import BLOCK, RAW_CAPS
from semantic_reader_data import POPULATIONS

DRAWS = 2000
STRESS = ("no-reference", "sparse", "masked", "permuted")
CONTROL_BLOCKS = 120
PRIMARY = (3, 4, 6)
SAFETY = 5
CONTRASTS = (
    "hits", "low", "net_hits", "personal_high", "auc", "avoid_low_auc", "five_star_auc",
    "new_author_hits", "filtered_high", "observed_mean", "blank_high", "blank",
)


def balanced(native, sizes=PRIMARY, draws=DRAWS, *, base="v10"):
    """Paired bootstrap with independent samples in each length and catalog."""
    rng = np.random.default_rng(11189)
    summary = {}
    metrics = CONTRASTS if base == "v10" else ("hits", "auc", "avoid_low_auc", "low")
    for metric in metrics:
        estimates = []
        readers = 0
        samples = []
        for source in POPULATIONS:
            for size in sizes:
                records = native[source, size]
                if len(records) % BLOCK:
                    raise ValueError("Partial inventory")
                pairs = np.asarray([
                    [r[base][metric], r["challenger"][metric]] for r in records
                ], dtype=float).reshape(-1, 2)
                valid = np.isfinite(pairs).all(axis=1)
                if not valid.any():
                    continue
                counts = valid.reshape(-1, BLOCK).sum(axis=1)
                differences = np.where(valid, pairs[:, 1] - pairs[:, 0], 0)
                sums = differences.reshape(-1, BLOCK).sum(axis=1)
                estimates.append(sums.sum() / counts.sum())
                readers += int(counts.sum())
                means = np.full(draws, np.nan)
                for start in range(0, draws, 128):
                    window = means[start:start + 128]
                    selected = rng.integers(len(counts), size=(len(window), len(counts)))
                    denominator = counts[selected].sum(axis=1)
                    np.divide(sums[selected].sum(axis=1), denominator, out=window, where=denominator > 0)
                samples.append(means)
        if len(samples) == len(POPULATIONS) * len(sizes):
            mixed = np.mean(samples, axis=0)
            observed = mixed[np.isfinite(mixed)]
            summary[metric] = {
                "readers": readers, f"vs_{base}": {
                    "delta": float(np.mean(estimates)), "draws": len(observed),
                    "ci95": np.quantile(observed, [0.025, 0.975]).tolist() if len(observed) else [],
                },
            }
    return summary


def contrasts(native, *, draws=DRAWS):
    """Give each of the six primary panels equal weight for every comparison."""
    result = balanced(native, draws=draws)
    for base in ("word", "personal"):
        for metric, stats in balanced(native, draws=draws, base=base).items():
            current = result.get(metric)
            if current is None or current["readers"] != stats["readers"]:
                raise ValueError("Inconsistent judged support across arms")
            current.update(stats)
    return result


def comparisons(phase):
    for source in POPULATIONS:
        for size in PRIMARY:
            for condition in ("native", *STRESS):
                yield source, size, condition
        yield source, SAFETY, "native"
    if phase == "test":
        for size in PRIMARY:
            yield "crossing", size, "transfer"


def check_cell(cell, phase):
    n, size, condition = cell["readers"], cell["raw"], cell["condition"]
    primary = size in PRIMARY and condition == "native"
    sampled = cell["sampling"]
    small = condition == "transfer" or size == SAFETY
    groups = sampled["selected_blocks"]
    if condition != "transfer":
        if sampled["selected_before_exclusions"] != min(sampled["eligible_before_cap"], RAW_CAPS[phase]):
            return ["incorrect raw cap"]
    if condition in STRESS:
        groups = min(groups, CONTROL_BLOCKS)
    counts = cell["counts"]
    targets = 3 if size == 6 else 2
    if (groups != cell["blocks"] or n != groups * BLOCK or cell["draws"] != DRAWS
            or groups < (8 if small else 80)):
        return ["insufficient or partial groups"]
    if (counts["history"] != n * (size - targets) or counts["targets"] != n * targets
            or counts["positions"] != n * targets * BLOCK):
        return ["unexpected history, targets or inventory"]
    if condition == "permuted":
        return []  # A diagnostic for dependence on correct stars, never a promotion metric.
    errors = []
    effect = partial(paired_effect, cell, errors, base="v10")
    hits, _, hi_hits = effect("hits")
    net, _, _ = effect("net_hits")
    low, lo_low, _ = effect("low")
    _, lo_rate, _ = effect("low", rate=True)
    personal, _, hi_personal = effect("personal_high")
    auc, _, hi_auc = effect("auc", support=20 if small else 200)
    avoid, _, hi_avoid = effect("avoid_low_auc", support=10 if small else 80)
    stars, _, hi_stars = effect("observed_mean")
    if primary:
        if min(hits, net, personal) <= 0:
            errors.append("no improvement in high, net or personal hits")
        if low > .008 or auc < -.006 or avoid < -.012 or stars < -.01:
            errors.append("missed individual safety margin")
    for key in ("new_author_hits", "filtered_high"):
        value, _, high = effect(key)
        if (primary and value < -.002) or high < -.005:
            errors.append(f"unfamiliar-author loss on {key}")
    if min(hi_hits, hi_personal) < -.005 or hi_stars < -.005:
        errors.append("loss in recovery or first judged stars")
    if min(hi_auc, hi_avoid) < -.002:
        errors.append("loss in rating discrimination")
    if lo_low > .005 or lo_rate > .003:
        errors.append("more low ratings")
    return errors


def decision(report, inputs, phase):
    """Recompute the gates, including for reports loaded from another run."""
    if phase not in ("validation", "test") or report.get("phase") != phase or report.get("inputs") != inputs:
        raise ValueError("Wrong phase or study fingerprint")
    keys = {(c["population"], c["raw"], c["condition"]) for c in report["cells"]}
    if len(keys) != len(report["cells"]) or keys != set(comparisons(phase)):
        raise ValueError("Missing, duplicate or unexpected comparisons")
    failures = []
    for cell in report["cells"]:
        prefix = f'{cell["population"]}/{cell["raw"]}/{cell["condition"]}'
        failures.extend(f"{prefix} {failure}" for failure in check_cell(cell, phase))
    effect = partial(paired_effect, {"metrics": report["balanced"]}, failures, base="v10")
    for metric, minimum in (
        ("hits", .012), ("personal_high", 0), ("auc", .002), ("net_hits", 0),
        ("new_author_hits", 0), ("filtered_high", 0),
    ):
        delta, lower, _ = effect(metric)
        if delta < minimum or lower <= 0:
            failures.append(f"insufficient combined benefit on {metric}")
    low, _, high_low = effect("low")
    avoid, lower_avoid, _ = effect("avoid_low_auc")
    stars, lower_stars, _ = effect("observed_mean")
    if low > .004 or high_low > .006 or avoid < 0 or lower_avoid < -.006 or stars < 0 or lower_stars < -.005:
        failures.append("combined safety margin missed")
    if effect("hits", base="word")[1] <= 0:
        failures.append("no gain over word adjustment alone")
    if effect("hits", base="personal")[0] < -.02:
        failures.append("too much recovery lost to reference adjustment")
    if effect("auc", base="personal")[0] <= 0 or effect("avoid_low_auc", base="personal")[0] < 0:
        failures.append("no additional discrimination from reference adjustment")
    return {"passed": not failures, "failures": failures}


def require_validation(report, inputs):
    if not decision(report, inputs, "validation")["passed"]:
        raise ValueError("Validation did not pass. Leave test judgments closed.")
