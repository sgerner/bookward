"""Paired group intervals and the predeclared local retrieval decision."""
from __future__ import annotations

import math

import numpy as np

from semantic_reader_data import POPULATIONS
from similar_retrieval_data import BLOCK

ARMS = ("previous", "same_support", "challenger")
CELLS = (
    "native/candidate", "native/read", "native/tags", "native/bare",
    "off/candidate", "off/read", "off/tags", "off/bare", "fit/read", "mixed/list",
)
DRAWS = 2_000
FIT_BLOCKS = 40


def summarize(rows, *, draws=DRAWS, arms=ARMS):
    """Resample entire shared inventories. Use eligible readers as each denominator."""
    count = len(rows)
    if not rows:
        return {"blocks": 0, "draws": draws, "metrics": {}}
    names = tuple(rows[0])
    values = np.array([[row[k] for k in names] for row in rows], dtype=float)
    if values.shape != (count, len(names), len(arms) + 1) or not np.isfinite(values).all():
        raise ValueError("Unexpected grouped retrieval measures")
    sums = values.sum(axis=0)
    weights = np.random.default_rng(317).multinomial(count, np.full(count, 1/count), size=draws)
    samples = (weights @ values.reshape(count, -1)).reshape(draws, *sums.shape)
    metrics = {}
    for i, name in enumerate(names):
        n, *totals = sums[i]
        entry = metrics[name] = {"readers": int(n)}
        if not n:
            continue
        entry.update({arm: float(v/n) for arm, v in zip(arms, totals, strict=True)})
        valid = samples[:, i, 0] > 0
        sample = samples[valid, i]
        for j, arm in enumerate(arms[:-1], 1):
            difference = (sample[:, -1] - sample[:, j]) / sample[:, 0]
            entry["vs_" + arm] = {
                "delta": entry[arms[-1]] - entry[arm],
                "ci95": np.quantile(difference, [0.025, 0.975]).tolist() if len(sample) else [],
                "draws": len(sample),
            }
    return {"blocks": count, "draws": draws, "metrics": metrics}


def _check(cell, key, blocks):
    failures = []
    fit = key == "fit/read"
    n = FIT_BLOCKS if fit else blocks
    size = n * BLOCK
    if cell["blocks"] != n or cell["draws"] != DRAWS:
        failures.append("incomplete sample")

    def effect(metric, *, against="previous", minimum=None):
        result = cell["metrics"][metric]
        readers = result["readers"]
        if readers < (minimum or size) or readers > size:
            failures.append("insufficient " + metric)
        if not readers:
            return 0.0, 0.0, 0.0
        difference = result["vs_" + against]
        delta = difference["delta"]
        low, high = difference["ci95"]
        if (
            difference["draws"] < 1980 or not all(math.isfinite(x) for x in (low, high, delta))
            or low > high or abs(delta - (result["challenger"] - result[against])) > 1e-10
        ):
            failures.append("invalid interval for " + metric)
        return delta, low, high

    high_n = 3_000 if fit else 15_000
    mrr, mrr_lower, mrr_upper = effect("high_mrr", minimum=high_n)
    same, _, same_upper = effect("high_mrr", minimum=high_n, against="same_support")
    if same_upper < 0:
        failures.append("worse ranking on the same support")
    high, _, _ = effect("high")
    low, low_lower, _ = effect("low")
    effect("low_recall", minimum=150 if fit else 700)
    if low_lower > .004:
        failures.append("increased exposure to low ratings")
    primary = key in ("native/candidate", "native/read")
    if primary:
        peer, peer_lower, _ = effect("peer_high_mrr", minimum=high_n)
        if mrr < .005 or mrr_lower <= 0 or peer <= 0 or peer_lower <= 0 or same <= 0:
            failures.append("insufficient reciprocal rank improvement")
        if high <= 0 or low > .004 or low > high * .25:
            failures.append("weak balance of high and low hits")
        if effect("new_author_mrr", minimum=8_000)[2] < 0:
            failures.append("worse retrieval for unfamiliar authors")
    if key.endswith(("/read", "/candidate", "/list")):
        if mrr_upper < 0 or mrr_lower < (-.015 if fit else -.005):
            failures.append("loss on full records")
    elif mrr_lower < -.015:
        failures.append("excessive loss on sparse records")
    effect("empty")
    if cell["metrics"]["empty"]["challenger"] > (.20 if key.endswith(("/bare", "/tags")) else .05):
        failures.append("too many empty searches")
    return failures


def decision(report, inputs, phase):
    if (
        report["phase"] != phase or report["inputs"] != inputs or report["arms"] != list(ARMS)
        or set(report["populations"]) != set(POPULATIONS)
    ):
        raise ValueError("Unexpected study version, phase, arms, or populations")
    failures = {}
    for population, result in report["populations"].items():
        sampling = result["sampling"]
        blocks = sampling["selected_blocks"]
        if set(result["cells"]) != set(CELLS) or len(result["sample"]) != 64:
            raise ValueError("Missing retrieval panel")
        if blocks < 170 or sampling["selected_readers"] != blocks * BLOCK:
            failures[population] = ["insufficient or incomplete groups"]
        for key, cell in result["cells"].items():
            reasons = _check(cell, key, blocks) if cell["blocks"] else ["empty sample"]
            if reasons:
                failures[f"{population}/{key}"] = reasons
    return {"pass": phase != "development" and not failures, "failures": failures}


def require_validation(report, inputs):
    verdict = decision(report, inputs, "validation")
    if not verdict["pass"] or report["decision"] != verdict:
        raise ValueError("Matching passing validation is required before test")
