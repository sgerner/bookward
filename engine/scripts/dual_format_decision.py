"""Adoption criteria for the short-history experiment, one backend at a time."""

from __future__ import annotations

import math

from dual_format_data import BLOCK, SINGLE_LIMITS

DRAWS = 2000
STRESS_GROUPS = {"development": 90, "validation": 90, "test": 180}
HISTORIES = tuple(f"history_{h}" for h in range(2, 7))
MIN_GROUPS = {"both": 450, "single": 150, "sparse": 90, "first": 260, "later": 160}


def sample_failures(counts, phase):
    """Stop before vector preparation or scoring when the draw cannot qualify."""
    multiple = 2 if phase == "test" else 1
    failures = {}
    for panel in ("both", "single"):
        groups = sum(v for k, v in counts.items() if k.startswith(panel + "_") and k.endswith("_blocks"))
        if groups < MIN_GROUPS[panel] * multiple:
            failures[panel] = ["insufficient complete groups"]
    if counts["single_raw"] < SINGLE_LIMITS[phase]:
        failures.setdefault("single", []).append("incomplete secondary draw")
    lengths = {
        key: sum(counts.get(f"both_{key[-1]}_{i}_blocks", 0) for i in range(3)) for key in HISTORIES
    }
    lengths["first"] = sum(lengths[k] for k in HISTORIES[:2])
    lengths["later"] = sum(lengths[k] for k in HISTORIES[2:])
    for name, groups in lengths.items():
        if groups < MIN_GROUPS.get(name, 8) * multiple:
            failures[name] = ["insufficient complete groups"]
    return failures


def _check_cell(label, row, phase):
    multiple = 2 if phase == "test" else 1
    n = row["readers"]
    if (n != BLOCK * row["groups"] or row["draws"] != DRAWS
            or row["groups"] < MIN_GROUPS.get(label, 8) * multiple):
        return ["insufficient complete groups"]
    metrics = row["metrics"]
    failures = []

    def effect(metric, arm="v10", minimum=None):
        entry = metrics.get(metric)
        if not entry or not (minimum or n) <= entry["readers"] <= n:
            failures.append(f"insufficient support for {metric}")
            return 0., 0., 0.
        change = entry["vs_" + arm]
        d = change["delta"]
        lo, hi = change["ci95"]
        if (not all(map(math.isfinite, (lo, hi, d, entry[arm], entry["challenger"])))
                or lo > hi or abs(entry["challenger"] - entry[arm] - d) > 1e-10
                or not 1980 <= change["draws"] <= DRAWS):
            raise ValueError(f"Invalid {label}/{metric} comparison")
        return d, lo, hi

    high, high_lo, high_hi = effect("hits")
    net, net_lo, _ = effect("net_hits")
    personal, personal_lo, _ = effect("personal_high")
    low, low_lo, low_hi = effect("low")
    new, new_lo, new_hi = effect("new_author_hits")
    if label in HISTORIES:
        # Sparse strata are vetoes only. They never establish a benefit.
        if high_hi < 0 or new_hi < 0 or low_lo > .010:
            failures.append("history length veto")
        return failures

    primary = label == "both"
    minimum = (4500 if primary else 400) * multiple
    auc = effect("auc", minimum=minimum)
    avoid = effect("avoid_low_auc", minimum=minimum // 2)
    observed = effect("observed_mean")
    low_share = effect("low_share")
    if min(high, personal, net, new) <= 0:
        failures.append("no gain across discovery measures")
    if low_lo > .008 or low_share[1] > .005:
        failures.append("low-rating veto")
    if any(d < -.01 and upper < 0 for d, _, upper in (auc, avoid, observed)):
        failures.append("preference veto")
    if not primary:
        if label == "single" and min(high_lo, personal_lo) <= 0:
            failures.append("independent transfer not established")
        return failures

    if min(high, personal) < .020 or min(high_lo, net_lo, personal_lo, new_lo) <= 0:
        failures.append("insufficient primary gain")
    if min(effect(key)[0] for key in (
        "filtered_high", "same_high", "switched_high", "books_high", "kindle_high",
    )) <= 0:
        failures.append("gain does not transfer across formats or unfamiliar authors")
    if low > min(.008, high / 6) or low_hi > .012 or low_share[2] > .010:
        failures.append("too many low-rated hits")
    if (min(auc[0], avoid[0]) < -.003 or max(auc[0], avoid[0]) < 0
            or min(auc[1], avoid[1], observed[1]) < -.012):
        failures.append("preference margin missed")
    if min(effect("hits", "direct")[1], effect("personal_high", "direct")[1]) <= 0:
        failures.append("no additional contribution from community evidence")
    for arm in ("rotated", "neutral"):
        comparisons = (effect("auc", arm, minimum), effect("avoid_low_auc", arm, minimum // 2))
        more_low, _, upper = effect("low", arm)
        if (max(pair[0] for pair in comparisons) < .002 or min(pair[0] for pair in comparisons) < -.003
                or more_low > (.001 if arm == "rotated" else 0) or upper > .004):
            failures.append(f"no rating advantage over {arm}")
    return failures


def decision(report, inputs, phase):
    if phase not in ("validation", "test"):
        raise ValueError("Development cannot qualify a policy")
    if report["phase"] != phase or report["inputs"] != inputs:
        raise ValueError("Different phase, study inputs, or backend")
    counts = report["sampling"]
    if failures := sample_failures(counts, phase):
        return {"pass": False, "failures": failures}
    cells = report["panels"]
    if set(cells) != set(MIN_GROUPS) | set(HISTORIES):
        raise ValueError("Missing or unexpected comparison")
    if cells["sparse"]["groups"] != STRESS_GROUPS[phase]:
        raise ValueError("Incomplete sparse-history stress sample")
    for label in ("both", "single"):
        grouped = sum(v for k, v in counts.items() if k.startswith(label + "_") and k.endswith("_blocks"))
        if grouped != cells[label]["groups"]:
            raise ValueError("Incomplete sample")
    for key in HISTORIES:
        h = key[-1]
        if cells[key]["groups"] != sum(counts.get(f"both_{h}_{i}_blocks", 0) for i in range(3)):
            raise ValueError("History support differs from sampling")
    for label, keys in (("first", HISTORIES[:2]), ("later", HISTORIES[2:])):
        if cells[label]["groups"] != sum(cells[k]["groups"] for k in keys):
            raise ValueError("Invalid history split")
    failed = {}
    for label, row in cells.items():
        if problems := _check_cell(label, row, phase):
            failed[label] = problems
    return {"pass": not failed, "failures": failed}


def require_validation(report, inputs):
    if not decision(report, inputs, "validation")["pass"]:
        raise ValueError("Validation failed. Leave test unopened.")
