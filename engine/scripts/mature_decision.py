"""Predeclared offline gates for the mature reader study."""
from __future__ import annotations

import math

PANELS = ("earlier", "incomplete", "books", "books-blocked", "kindle-blocked")
ARMS = ("v10", "syn", "sub", "perm", "choice")
PRIMARY_BLOCKS = 70
TRANSFER_BLOCKS = {"incomplete": 8, "books": 10, "books-blocked": 10, "kindle-blocked": 55}
DRAWS = 2000


def _effect(row, metric, control):
    try:
        value = row["metrics"][metric]["vs_" + control]
        delta, lower, upper = value["delta"], *value["ci95"]
        draws = value["draws"]
    except (KeyError, TypeError, ValueError):
        raise ValueError(f"Missing {metric} comparison against {control}") from None
    if (not all(math.isfinite(x) for x in (delta, lower, upper)) or lower > upper
            or type(draws) is not int or draws < DRAWS * 0.99):
        raise ValueError(f"Invalid {metric} interval against {control}")
    if type(value.get("readers")) is not int or value["readers"] < 1:
        raise ValueError(f"Invalid {metric} reader support against {control}")
    return delta, lower, upper


def _panel_failures(panel, row, phase):
    failures = []
    support = 2 if phase == "test" else 1
    blocks = row.get("blocks", 0)
    minimum = PRIMARY_BLOCKS if panel == "earlier" else TRANSFER_BLOCKS.get(panel, 0)
    if type(blocks) is not int or blocks < minimum * support:
        failures.append("insufficient complete blocks")
        return failures
    if row.get("readers") != blocks * (10 if panel in ("earlier", "incomplete") else 8):
        failures.append("incomplete reader support")

    hit, hit_lo, hit_hi = _effect(row, "hits", "v10")
    personal, personal_lo, _ = _effect(row, "personal_high", "v10")
    new, _, new_hi = _effect(row, "new_author_hits", "v10")
    low, low_lo, low_hi = _effect(row, "low", "v10")
    auc, auc_lo, auc_hi = _effect(row, "auc", "v10")
    avoid, avoid_lo, avoid_hi = _effect(row, "avoid_low_auc", "v10")
    if panel == "earlier":
        if (row["metrics"]["auc"]["vs_v10"]["readers"] < 450 * support
                or row["metrics"]["avoid_low_auc"]["vs_v10"]["readers"] < 250 * support):
            failures.append("insufficient AUC support")
        filtered, _, _ = _effect(row, "filtered_high", "v10")
        if hit < .04 or hit_lo <= 0 or personal < .04 or personal_lo <= 0:
            failures.append("insufficient primary high-rating gains")
        if new < 0 or filtered < 0:
            failures.append("lost new-author or filtered high hits")
        if low > min(.012, hit / 8) or low_hi > .025:
            failures.append("low-rating harm")
        if auc < 0 or auc_lo < -.015 or avoid < 0 or avoid_lo < -.015:
            failures.append("AUC or low-avoidance regression")
        for control in ("perm", "choice"):
            perm_auc, _, _ = _effect(row, "auc", control)
            perm_avoid, _, _ = _effect(row, "avoid_low_auc", control)
            if max(perm_auc, perm_avoid) <= 0 or min(perm_auc, perm_avoid) < -.005:
                failures.append("controls explain quality change")
                break
        sub_hits, _, _ = _effect(row, "hits", "sub")
        if sub_hits <= 0:
            failures.append("no gain over substitution control")
    else:
        if hit_hi < 0 or new_hi < 0:
            failures.append("significant transfer harm")
        if low_lo > .012:
            failures.append("transfer low-rating harm")
        if (auc_hi < 0 and auc < -.01) or (avoid_hi < 0 and avoid < -.01):
            failures.append("transfer AUC harm")
    return failures


def decision(report, inputs, phase):
    """Evaluate one backend's report; local and BGE are independent decisions."""
    if (phase not in ("development", "validation", "test") or report.get("phase") != phase
            or report.get("inputs") != inputs or report.get("arms") != list(ARMS)
            or set(report.get("populations", {})) != set(PANELS)):
        raise ValueError("Wrong mature-study inputs, phase, arms or panels")
    failures = {}
    for panel, row in report["populations"].items():
        try:
            errors = _panel_failures(panel, row, phase)
        except ValueError as error:
            errors = [str(error)]
        if errors:
            failures[panel] = errors
    if any(name in failures for name in TRANSFER_BLOCKS):
        return {"pass": False, "failures": failures}
    transfer = [report["populations"][name] for name in TRANSFER_BLOCKS]
    if sum(_effect(row, "hits", "v10")[0] * row["readers"] for row in transfer) <= 0:
        failures["transfer/aggregate"] = ["no aggregate transfer hit gain"]
    if sum(_effect(row, "new_author_hits", "v10")[0] * row["readers"] for row in transfer) <= 0:
        failures["transfer/new-author"] = ["no aggregate transfer new-author gain"]
    return {"pass": phase != "development" and not failures, "failures": failures}


def require_validation(report, inputs):
    outcome = decision(report, inputs, "validation")
    if not outcome["pass"] or report.get("decision") != outcome:
        raise ValueError("A complete passing validation report is required before test")
