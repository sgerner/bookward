"""Predeclared criteria for the established-reader study, per backend."""
from __future__ import annotations

from functools import partial

from established_reader_data import BLOCK, TARGETS
from evaluate_semantic_transfer import paired_effect

DRAWS = 2000
SHUFFLES = 8
BACKENDS = ("local", "bge")
CELLS = (("earlier", "native"), ("earlier", "masked"), ("earlier", "no-reference"), ("incomplete", "native"))


def check_cell(cell, primary):
    failures: list[str] = []
    effect = partial(paired_effect, cell, failures, base="v10")
    small = cell["panel"] == "incomplete"
    minimum = 12 if small else 100
    readers = cell["readers"]
    sampling = cell["sampling"]
    if (
        cell["draws"] != DRAWS or cell["blocks"] < minimum
        or cell["shuffles"] != (SHUFFLES if primary else 0)
        or readers != cell["blocks"] * BLOCK
        or cell["blocks"] != sampling["selected_blocks"] or readers != sampling["selected_readers"]
        or cell["counts"].get("targets") != readers * TARGETS
    ):
        failures.append("incomplete groups or insufficient readers")
    support = 30 if small else 300
    high, high_lower, high_upper = effect("hits", support=readers)
    low, _, _ = effect("low", support=readers)
    new, new_lower, new_upper = effect("new_author_hits", support=readers)
    filtered, filtered_lower, filtered_upper = effect("filtered_high", support=readers)
    auc, auc_lower, auc_upper = effect("auc", support=support)
    safe, _, safe_upper = effect("avoid_low_auc", support=support // 2)
    mean, _, mean_upper = effect("observed_mean", support=readers)
    if high_upper < 0 or new_upper < 0 or filtered_upper < 0:
        failures.append("loss of high choices overall or for unfamiliar authors")
    if min(auc_upper, safe_upper, effect("five_star_auc", support=support)[2], mean_upper) < 0:
        failures.append("worse ordering of judged books")
    if effect("low", rate=True)[1] > 0:
        failures.append("higher low-rating share among judged slots")
    # In the small transfer panel a lack of significance can hide a
    # large loss. Bound the plausible downside as well as testing its sign.
    if min(high_lower, new_lower, filtered_lower) < (-.15 if small else -.05):
        failures.append("cannot rule out material loss of high choices")
    if auc_lower < (-.03 if small else -.01):
        failures.append("cannot rule out material loss of judged accuracy")
    if not primary:
        return failures
    personal, personal_lower, _ = effect("personal_high", support=readers)
    if effect("singleton_hits", support=readers)[0] <= 0:
        failures.append("no high-choice gain on non-repeated targets")
    if min(personal, high) < .06 or min(personal_lower, high_lower) <= 0:
        failures.append("insufficient high-choice gain before or after peer subtraction")
    if low > .02 or low > .25 * high:
        failures.append("too many extra low ratings")
    if min(new, filtered) < 0:
        failures.append("fewer unfamiliar-author highs")
    if auc < 0 or safe < -.004 or mean < -.01:
        failures.append("weak judged accuracy")
    if effect("hits", base="shuffled", support=readers)[0] <= 0 or effect(
        "auc", base="shuffled", support=support,
    )[0] <= 0:
        failures.append("actual ratings did not beat shuffled ratings on both endpoints")
    if effect("long_hits", support=100)[2] < 0 or effect("long_auc", support=30)[2] < 0:
        failures.append("loss for histories beyond the fitted window")
    return failures


def decision(report, expected, phase):
    if report["inputs"] != expected or report["phase"] != phase or expected["backend"] not in BACKENDS:
        raise ValueError("Incompatible study inputs or phase")
    cells = report["cells"]
    if tuple((c["panel"], c["condition"]) for c in cells) != CELLS:
        raise ValueError("Missing, reordered or repeated cells")
    if any(c["sampling"] != cells[0]["sampling"] for c in cells[1:3]):
        raise ValueError("Mismatched stress sample")
    if expected["backend"] == "bge":
        if any(set(c["vectors"]) != {"history", "catalog"} for c in cells if c["readers"]):
            raise ValueError("Missing semantic vector digests")
        if cells[2]["vectors"] != cells[0]["vectors"] or (
            cells[0]["readers"] and cells[1]["vectors"]["history"] != cells[0]["vectors"]["history"]
        ):
            raise ValueError("Mismatched semantic inputs")
    failures = {
        f"{cell['panel']}/{cell['condition']}": check_cell(cell, i == 0)
        for i, cell in enumerate(cells)
    }
    return {"pass": phase != "development" and not any(failures.values()), "failures": failures}


def require_validation(report, expected):
    actual = decision(report, expected, "validation")
    if not actual["pass"] or actual != report.get("decision"):
        raise ValueError("Matching validation did not pass all checks")
