"""Offline paired comparison of local ranking with four to nine earlier reviews."""
from __future__ import annotations

import argparse
from collections import Counter
from functools import partial
from hashlib import sha256
from importlib.metadata import version
import json
import math
from pathlib import Path
import random
import sys

import numpy as np
from threadpoolctl import threadpool_limits

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

from afterword_engine.book_reference import REFERENCE_SHA256
from afterword_engine.embeddings import LocalHashingEmbedder
from afterword_engine.open_catalog import CATALOG_SHA256, SUBJECTS_SHA256
from afterword_engine.ranking import rank_candidates_with_profile
from afterword_engine.read_profile import prepare_read_profile
from afterword_engine.reader_model import MODEL_SHA256
from evaluate_catalog_confidence import _metrics, _trial_inputs, prepared_catalog
from evaluate_reader_model import _extended_summary, judged_rates
from evaluate_reader_ranking import AMAZON_DIGESTS, BOOKCROSSING_DIGESTS, _vectors
from evaluate_semantic_transfer import _peer_metrics, code_digest, options, paired_effect
from reader_model_data import PHASES, REVIEW_DIGESTS
from short_history_data import BLOCK, POPULATIONS, TARGETS, load

ARMS = ("v8", "support", "challenger")
CONTROLS = ("sparse", "masked", "mixed-confidence", "no-reference", "shuffled")
DIAGNOSTICS = ("no-reference", "shuffled")
EXTENSION = ("extension", "reused", "crossing-long")
CONTROL_BLOCKS = 192
DRAWS = 2000


def inputs_version():
    return {
        "code": code_digest(),
        "protocol": sha256((ROOT.parent / "docs/short-history-study.md").read_bytes()).hexdigest(),
        "packages": {p: version(p) for p in ("numpy", "scipy", "scikit-learn")},
        "reviews": {**REVIEW_DIGESTS, "meta_Books.jsonl.gz": AMAZON_DIGESTS["meta_Books.jsonl.gz"]},
        "crossing": BOOKCROSSING_DIGESTS,
        "book_reference": REFERENCE_SHA256, "reader_model": MODEL_SHA256,
        "catalog": CATALOG_SHA256, "library": SUBJECTS_SHA256,
    }


def control_sample(trials):
    """The same complete groups in all controls. Sample before inspecting any labels."""
    if len(trials) % BLOCK:
        raise ValueError("Expected complete groups")
    n = len(trials) // BLOCK
    blocks = sorted(random.Random(2712).sample(range(n), min(n, CONTROL_BLOCKS)))
    return [t for i in blocks for t in trials[i * BLOCK:(i + 1) * BLOCK]]


def evaluate_block(trials, catalog, reads, queries, settings, condition, offset):
    records, pages, counts = [], [], Counter()
    for index, trial in enumerate(trials, offset):
        history, candidates, labels, new = _trial_inputs(
            trial, catalog, condition, index, timed=not condition.startswith("crossing"),
        )
        if condition == "mixed-confidence":
            for row, key in zip(candidates, trial.pool, strict=True):
                bucket = sha256(f"identity-v1:{key}".encode()).digest()[0] % 4
                row["catalog_confidence"] = (0., .8, .85, 1.)[bucket]
        size = len(history)
        lower, upper = (7, 9) if condition in EXTENSION else (4, 6)
        if not lower <= size <= upper:
            raise ValueError("Unexpected prior history length")
        profile = prepare_read_profile(
            history, [reads[key] for _, key, _ in trial.history], exact_words=True, semantic_interests=False,
        )
        if profile.size != size or profile.words is None:
            raise ValueError("Scoring requires all distinct rated works and the exact-word matcher")
        matrix = np.stack([queries[k] for k in trial.pool])
        vectors = dict(enumerate(matrix, 1))
        observed, heads = {}, {}
        for name in ARMS:
            ranked = rank_candidates_with_profile(
                profile, candidates, matrix, publication_era=False, reader_interests=True,
                calibrated_topics=True, min_personal_ratings=4 if name == "support" else 10,
                short_local_history=name == "challenger", **settings,
            )
            observed[name], heads[name] = _metrics(ranked, vectors, labels, new)
        records.append(observed)
        pages.append(heads)
        counts.update(
            prior=size, targets=len(labels), high=sum(v >= 4 for v in labels.values()),
            low=sum(v <= 2 for v in labels.values()), positions=len(candidates),
            changed=len(heads["challenger"] - heads["v8"]),
        )
        counts[f"prior_{size}"] += 1
    _peer_metrics(trials, records, pages, block_size=BLOCK, targets=TARGETS, arms=ARMS)
    return records, counts


def _interaction(actual, shuffled):
    """Pair the effect of confirmation on the same history with and without correct stars."""
    comparisons = []
    for left, right in zip(actual, shuffled, strict=True):
        comparison = {}
        for label, record in (("actual", left), ("shuffled", right)):
            comparison[label] = {
                k: record["challenger"][k] - record["support"][k]
                for k in ("hits", "low", "new_author_hits", "observed_mean", "personal_high")
            }
        comparisons.append(comparison)
    return comparisons


def _confirmation_gain(records):
    """Sampling uncertainty of the additional high hits per reader, clustered by inventory."""
    gains = np.array([r["challenger"]["hits"] - r["support"]["hits"] for r in records])
    blocks = gains.reshape(-1, BLOCK).mean(axis=1)
    return {
        "delta": float(blocks.mean()),
        "variance": float(blocks.var(ddof=1) / len(blocks)) if len(blocks) > 1 else None,
    }


def evaluate(trials, catalog, condition, *, draws=DRAWS):
    if len(trials) % BLOCK or draws < 0:
        raise ValueError("Expected complete groups and nonnegative bootstrap size")
    if condition not in ("native", "crossing", *EXTENSION, *CONTROLS):
        raise ValueError("Invalid comparison")
    if not trials:
        if condition not in EXTENSION:
            raise ValueError("No complete groups")
        # An unsupported extension leaves the four-to-six decision intact.
        return {
            "readers": 0, "blocks": 0, "counts": {"positions": 0, "targets": 0},
            "metrics": {}, "rates": {}, "draws": draws,
        }
    catalog = prepared_catalog(catalog, condition)
    records, counts, interactions = [], Counter(), []
    embedder, settings = LocalHashingEmbedder(), options(condition)
    with threadpool_limits(limits=1):
        for start in range(0, len(trials), BLOCK):
            if start % (BLOCK * 100) == 0:
                print(f"Scoring {condition} {start}/{len(trials)}", file=sys.stderr, flush=True)
            block = trials[start:start + BLOCK]
            reads = _vectors(catalog, (k for t in block for _, k, _ in t.history), query=False, model=embedder)
            queries = _vectors(catalog, block[0].pool, query=True, model=embedder)
            scores, totals = evaluate_block(block, catalog, reads, queries, settings, condition, start)
            if condition == "shuffled":
                actual, _ = evaluate_block(block, catalog, reads, queries, settings, "native", start)
                interactions.extend(_interaction(actual, scores))
            records.extend(scores)
            counts.update(totals)
    result = {
        "readers": len(records), "blocks": len(records) // BLOCK, "counts": dict(counts),
        "metrics": _extended_summary(records, draws, ARMS, BLOCK),
        "rates": judged_rates(records, draws, ARMS, block_size=BLOCK), "draws": draws,
        "support_only": {
            "metrics": _extended_summary(records, draws, ARMS[:2], BLOCK),
            "rates": judged_rates(records, draws, ARMS[:2], block_size=BLOCK),
        },
        "additional_high": _confirmation_gain(records),
    }
    if interactions:
        result["rating_interaction"] = _extended_summary(interactions, draws, ("shuffled", "actual"), BLOCK)
    return result


def decision(report):
    """Check each comparison independently, including evidence against the simpler arm."""
    condition = report["condition"]
    if condition not in ("native", "crossing", *CONTROLS, *EXTENSION):
        raise ValueError("Unknown condition")
    primary = condition == "native"
    failures = []

    def require(ok, name):
        if not ok:
            failures.append(name)

    groups = report["blocks"]
    sampling = report["sampling"]
    require(report["readers"] == BLOCK * groups, "incomplete groups")
    require(report["draws"] == DRAWS and not sampling.get("excluded_raw_limit"), "partial run")
    require(sampling["choices_per_pool"] == BLOCK * TARGETS, "inventory size")
    require(sampling["selected_readers"] == BLOCK * sampling["selected_blocks"], "population size")
    if condition in CONTROLS:
        require(groups == CONTROL_BLOCKS and groups <= sampling["selected_blocks"], "control sample")
    else:
        minimum = {"native": 350, "reused": 80, "extension": 16}.get(condition, 80)
        require(groups >= minimum and groups == sampling["selected_blocks"], "population coverage")
    totals = report["counts"]
    require(totals["targets"] == TARGETS * report["readers"], "incomplete observations")
    require(totals["positions"] == BLOCK * totals["targets"], "incomplete inventory")
    if failures:
        return {"status": "hold", "failures": failures}
    if condition in DIAGNOSTICS:
        return {"status": "diagnostic"}

    effect = partial(paired_effect, report, failures)
    high, high_lower, _ = effect("hits")
    low, _, low_upper = effect("low")
    new, new_lower, _ = effect("new_author_hits")
    _, filtered_lower, _ = effect("filtered_high")
    low_fraction = effect("low", rate=True)
    small = condition == "extension"
    auc = effect("auc", support=800 if primary else 30 if small else 150)
    avoid = effect("avoid_low_auc", support=250 if primary else 10 if small else 60)
    first = effect("observed_mean")

    if primary:
        require(high >= .01 and high_lower > 0 and effect("net_hits")[1] > 0, "high or net recovery")
        require(effect("hits", base="support")[1] > -.005, "loss against support alone")
        require(effect("personal_high")[1] > 0, "no gain over peers")
        require(new_lower > 0 and filtered_lower > 0, "unfamiliar authors")
        require(low_upper < .007 and low <= .1 * high, "increased low hits")
        require(low_fraction[2] < .004 and effect("hits", rate=True)[1] > -.007, "judged fractions")
        require(auc[0] >= -.0025 and auc[1] > -.010 and avoid[1] > -.017, "rating discrimination")
        require(first[0] >= -.005 and first[1] > -.02, "first observed choice")
    else:
        # An inconclusive comparison does not establish the absence of harm.
        require(high_lower > -.01, "fewer high hits")
        require(new_lower > -.015 and filtered_lower > -.015, "unfamiliar authors")
        require(low_upper < .012 and low_fraction[2] < .008, "increased low hits")
        require(first[1] > -.025, "first observed choice")
        require(auc[1] > -.02 and avoid[1] > -.03, "rating discrimination")
        if small:
            require(high_lower > 0 and effect("personal_high")[1] > 0, "independent extension")
        if condition == "reused":
            require(high >= .01 and high_lower > 0 and effect("personal_high")[1] > 0, "extension transfer")
            require(new > 0 and auc[0] >= -.005, "extension safety")
    return {"status": "hold" if failures else "pass", "failures": failures}


def stratified_gain(reports):
    """Equal-weight catalog mean and Kindle minus Books, using independent inventory blocks."""
    native = {r["population"]: r for r in reports if r["condition"] == "native"}
    values, variances = [], []
    for p in POPULATIONS:
        report = native[p]
        stats = report["additional_high"]
        expected = report["metrics"]["hits"]["vs_support"]["delta"]
        if (not math.isclose(stats["delta"], expected, abs_tol=1e-12)
                or not math.isfinite(stats["variance"]) or stats["variance"] < 0):
            raise ValueError("Invalid additional confirmation estimate")
        values.append(expected)
        variances.append(stats["variance"])
    books, kindle = values
    width = 1.96 * math.sqrt(sum(variances))
    mean, contrast = (books + kindle) / 2, kindle - books
    return {
        "average": {"delta": mean, "ci95": [mean - width / 2, mean + width / 2]},
        "kindle_minus_books": {"delta": contrast, "ci95": [contrast - width, contrast + width]},
    }


def require_phase(reports, inputs, phase, *, upper=9):
    """A failed extension never unlocks more extension data or changes the primary verdict."""
    if phase not in ("validation", "test") or upper not in (6, 9):
        raise ValueError("Invalid decision scope")
    conditions = ["native", *CONTROLS]
    if upper == 9:
        conditions.extend(["extension", "reused"])
    pending = {(p, c) for p in POPULATIONS for c in conditions}
    if phase == "test":
        pending.add(("crossing", "crossing"))
        if upper == 9:
            pending.add(("crossing", "crossing-long"))
    checks = {}
    for report in reports:
        key = report["population"], report["condition"]
        if (key not in pending or report["phase"] != phase or report["version"] != inputs
                or report["decision"] != decision(report)):
            raise ValueError(f"Duplicate, unexpected or mismatched {phase} report")
        pending.remove(key)
        checks[key] = report
    if pending:
        raise ValueError(f"Missing {phase} reports")
    for (population, condition), record in checks.items():
        if condition in CONTROLS and record["sampling"] != checks[population, "native"]["sampling"]:
            raise ValueError("Control population changed")
        expected = "diagnostic" if condition in DIAGNOSTICS else "pass"
        if record["decision"]["status"] != expected:
            if condition not in EXTENSION:
                raise ValueError(f"Failed {phase} comparison for {population} {condition}")
            upper = 6
    if stratified_gain(checks.values())["average"]["ci95"][0] <= .0025:
        raise ValueError(f"Insufficient additional confirmation benefit in {phase}")
    return upper


def load_reports(paths):
    for path in paths:
        items = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(items, list):
            raise ValueError("Expected a report list")
        yield from items


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, nargs="?")
    parser.add_argument("--population", choices=(*POPULATIONS, "crossing"))
    parser.add_argument("--phase", choices=PHASES)
    parser.add_argument("--suite", choices=("initial", "extension", "reused"), default="initial")
    parser.add_argument("--raw-limit", type=int, default=0, help="Development only")
    parser.add_argument("--validation", type=Path, nargs="+", default=[])
    parser.add_argument("--test", type=Path, nargs="+", default=[])
    parser.add_argument("--decide", action="store_true")
    args = parser.parse_args()
    inputs = inputs_version()
    try:
        if args.decide or args.phase == "test":
            validation = list(load_reports(args.validation))
            upper = require_phase(validation, inputs, "validation")
            if args.decide:
                if not args.test:
                    print(json.dumps({"test_through": upper, "validation": stratified_gain(validation)}))
                    return
                test = list(load_reports(args.test))
                result = require_phase(test, inputs, "test", upper=upper)
                print(json.dumps({
                    "adopt_from": 4, "through": result, "validation": stratified_gain(validation),
                    "test": stratified_gain(test),
                }))
                return
            if upper == 6 and args.suite != "initial":
                raise ValueError("Validation did not authorize extension testing")
        elif args.validation:
            raise ValueError("Use validation reports only for testing or the final decision")
        if args.test or not (args.phase and args.directory and args.population):
            raise ValueError("Specify a directory, population and phase, or use --decide")
        extended = args.suite != "initial"
        trials, catalog, sampling = load(
            args.directory, args.population, args.phase, extension=extended,
            reused=args.suite == "reused", raw_limit=args.raw_limit,
        )
        if args.population == "crossing":
            conditions = ["crossing-long" if extended else "crossing"]
        else:
            conditions = [args.suite] if extended else ["native", *CONTROLS]
        reports = []
        for condition in conditions:
            selected = control_sample(trials) if condition in CONTROLS else trials
            report = {
                "version": inputs, "phase": args.phase, "population": args.population,
                "condition": condition, "sampling": sampling,
                **evaluate(selected, catalog, condition),
            }
            report["decision"] = (
                {"status": "exploratory"} if args.phase == "development" else decision(report)
            )
            reports.append(report)
        print(json.dumps(reports, sort_keys=True, allow_nan=False, indent=2))
    except (OSError, KeyError, TypeError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
