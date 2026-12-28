"""Predeclared decisions for a single semantic Find similar query."""

from __future__ import annotations

import math

from semantic_reader_data import POPULATIONS
from similar_retrieval_data import BLOCK, SEMANTIC_CAPS
from similar_retrieval_decision import DRAWS

ARMS = ("cosine", "lexical", "adjusted_cosine", "uncentered", "hybrid")
SEEDS = ("candidate", "read", "tags", "bare")
PRIMARY = ("native/candidate", "native/read")
LARGE = 960
CELLS = {
    **{f"{scope}/{seed}": BLOCK for scope in ("native", "off") for seed in SEEDS},
    "small/candidate": BLOCK // 2, "small/read": BLOCK // 2,
    **{f"large/{seed}": LARGE for seed in SEEDS},
}


def _check(cell, key, expected_groups, phase):
    failures = []
    large = key.startswith("large/")
    support = 2 if phase == "test" else 1
    groups = cell["blocks"]
    # Two 60-title halves are resampled together as one original group.
    size = groups * (LARGE if large else BLOCK)
    if groups != expected_groups or cell["draws"] != DRAWS:
        failures.append("incomplete sample")
    if groups < (11 if large else 95) * support:
        failures.append("insufficient inventories")
    if not groups:
        return failures

    def change(metric, arm="cosine", *, minimum=None):
        row = cell["metrics"][metric]
        if not (minimum or size) <= row["readers"] <= size:
            failures.append("insufficient " + metric)
        if not row["readers"]:
            return 0., 0., 0.
        entry = row["vs_" + arm]
        d = entry["delta"]
        lo, hi = entry["ci95"]
        values = [lo, hi, d, row["hybrid"], row[arm]]
        if (entry["draws"] < 1980 or lo > hi or not all(map(math.isfinite, values))
                or abs(row["hybrid"] - row[arm] - d) > 1e-10):
            raise ValueError("Invalid interval or point estimate")
        return d, lo, hi

    highs, lows = 8500 * support, 600 * support
    delta, lower, _ = change("high_mrr", minimum=highs)
    high, _, high_upper = change("high")
    low, low_lower, _ = change("low")
    change("low_recall", minimum=lows)
    new, _, new_upper = change("new_author_mrr", minimum=7000 * support)
    change("shown")
    if cell["metrics"]["shown"]["hybrid"] != 8:
        failures.append("incomplete dense results")
    if lower < (-.01 if large else -.005) or delta < 0 or high_upper < 0 or new_upper < 0:
        failures.append("lost retrieval quality")
    if low_lower > .006:
        failures.append("excess low hits")
    if key in PRIMARY:
        peer_lower = change("peer_high_mrr", minimum=highs)[1]
        lexical = change("high_mrr", "lexical", minimum=highs)[0]
        adjusted = change("high_mrr", "adjusted_cosine", minimum=highs)[0]
        if delta < .01 or lower <= 0 or peer_lower <= 0 or min(lexical, adjusted, new) <= 0:
            failures.append("insufficient benefit over controls")
        if high < .01 or low > .007 or low > .25 * high:
            failures.append("weak high and low hit balance")
    return failures


def decision(report, inputs, phase):
    """One independent decision per provider, requiring both public catalogs."""
    if (report["inputs"] != inputs or report["phase"] != phase
            or report["arms"] != list(ARMS) or set(report["populations"]) != set(POPULATIONS)):
        raise ValueError("Wrong study version, phase, arms or populations")
    failures = {}
    for pop, result in report["populations"].items():
        if (set(result["cells"]) != set(CELLS)
                or len(result["sample"]) != 64 or len(result["large_sample"]) != 64):
            raise ValueError("Missing retrieval panel")
        counts, wide = result["sampling"], result["large_sampling"]
        if (counts["before_exclusions"] != SEMANTIC_CAPS[phase]
                or counts["selected_readers"] != BLOCK * counts["selected_blocks"]
                or wide["selected_raw_readers"] != counts["selected_readers"]
                or wide["selected_readers"] != LARGE * wide["selected_blocks"]):
            failures[pop] = ["incomplete account sample"]
        for key, cell in result["cells"].items():
            groups = (wide if key.startswith("large/") else counts)["selected_blocks"]
            errors = _check(cell, key, groups, phase)
            if errors:
                failures[f"{pop}/{key}"] = errors
    return {"pass": phase != "development" and not failures, "failures": failures}


def require_validation(report, inputs):
    outcome = decision(report, inputs, "validation")
    if not outcome["pass"] or report.get("decision") != outcome:
        raise ValueError("A complete passing validation is required before test")
