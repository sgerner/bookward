"""Paired, entirely offline semantic ranking study on public review histories."""
from __future__ import annotations

import argparse
from collections import Counter
from functools import partial
from hashlib import sha256
import json
from pathlib import Path
import random
import sys

import numpy as np
from threadpoolctl import threadpool_limits

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

from afterword_engine.book_reference import REFERENCE_SHA256, load_book_reference
from afterword_engine.open_catalog import CATALOG_SHA256, SUBJECTS_SHA256, load_open_catalog
from afterword_engine.ranking import rank_candidates_with_profile
from afterword_engine.read_profile import prepare_read_profile
from afterword_engine.reader_model import MODEL_SHA256, load_reader_model
import catalog_confidence_data
from evaluate_catalog_confidence import _metrics, _trial_inputs, select
from evaluate_reader_model import _extended_summary, judged_rates
from evaluate_reader_ranking import AMAZON_DIGESTS, _vectors
from reader_model_data import PHASES, REVIEW_DIGESTS
from semantic_embeddings import offline_model, runtime, validate_vectors
from semantic_reader_data import BLOCK, POPULATIONS, TARGETS, load

ARMS = ("v8", "challenger")
SHORT = ("native", "sparse", "no-reference", "shuffled")
CONDITIONS = (*SHORT, "transfer", "medium")
REQUIRED = ("native", "sparse", "no-reference", "transfer", "medium")
DRAWS = 2000
CONTROL_BLOCKS = 256


def code_digest():
    """Pin the study code and serving implementation across phases."""
    paths = [*sorted((ROOT / "afterword_engine").rglob("*.py")), *sorted((ROOT / "scripts").glob("*.py"))]
    digest = sha256()
    for path in paths:
        digest.update(path.relative_to(ROOT).as_posix().encode())
        digest.update(sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def version():
    return {
        "code": code_digest(), "embeddings": runtime(),
        "reviews": {**REVIEW_DIGESTS, "meta_Books.jsonl.gz": AMAZON_DIGESTS["meta_Books.jsonl.gz"]},
        "book_reference": REFERENCE_SHA256, "reader_model": MODEL_SHA256,
        "catalog": CATALOG_SHA256, "library": SUBJECTS_SHA256,
    }


def inputs(trials, catalog, cache):
    model = offline_model(cache)
    result = []
    for query in (False, True):
        keys = sorted(
            {key for trial in trials for key in trial.pool} if query else
            {key for trial in trials for _, key, _ in trial.history}
        )
        print(f"Embedding {len(keys)} {'catalog' if query else 'history'} records", file=sys.stderr, flush=True)
        vectors = _vectors(catalog, keys, query=query, model=model)
        matrix = validate_vectors([vectors[k] for k in keys], rows=len(keys))
        result.append(dict(zip(keys, matrix, strict=True)))
    return result


def vector_digests(trials, reads, queries):
    output = {}
    for role, keys, vectors in (
        ("history", {k for t in trials for _, k, _ in t.history}, reads),
        ("catalog", {k for t in trials for k in t.pool}, queries),
    ):
        digest = sha256()
        for key in sorted(keys):
            digest.update(sha256(key.encode()).digest())
            digest.update(np.ascontiguousarray(vectors[key], dtype="<f4").tobytes())
        output[role] = digest.hexdigest()
    return output


def select_blocks(trials, population, condition):
    size = catalog_confidence_data.BLOCK if condition == "transfer" else BLOCK
    if not trials or len(trials) % size:
        raise ValueError("Expected complete groups")
    if condition in ("native", "medium"):
        return trials
    if condition == "transfer":
        return select(trials, population, CONTROL_BLOCKS)
    # Use the same indices in every short-history diagnostic.
    starts = sorted(random.Random(2741).sample(range(0, len(trials), size), min(len(trials) // size, CONTROL_BLOCKS)))
    return [trial for start in starts for trial in trials[start:start + size]]


def _peer_metrics(cases, records, heads, *, block_size=BLOCK, targets=TARGETS, arms=ARMS):
    """Subtract how often peers found each target in exactly the same inventory."""
    pool = cases[0].pool
    if (
        block_size < 2 or len(cases) != block_size or len(pool) != block_size * targets
        or len(set(pool)) != len(pool)
        or any(t.pool != pool or len(t.target) != targets for t in cases)
        or {k for t in cases for _, k, _ in t.target} != set(pool)
    ):
        raise ValueError("Expected unique target ownership in a shared inventory")
    position = {k: i for i, k in enumerate(pool, 1)}
    for arm in arms:
        slates = [pair[arm] for pair in heads]
        if any(len(s) != 8 or not s <= set(position.values()) for s in slates):
            raise ValueError("Malformed recommendation page")
        counts = Counter(cid for slate in slates for cid in slate)
        for trial, slate, record in zip(cases, slates, records, strict=True):
            high = low = 0.0
            for _, key, rating in trial.target:
                cid = position[key]
                own = int(cid in slate)
                gain = own - (counts[cid] - own) / (block_size - 1)
                high += gain * (rating >= 4)
                low += gain * (rating <= 2)
            record[arm].update(personal_high=high, personal_low=low)


def options(condition):
    if condition == "no-reference":
        return {}
    reference, model, catalog = load_book_reference(), load_reader_model(), load_open_catalog()
    if reference is None or model is None or catalog is None or catalog.library is None:
        raise ValueError("Missing public reference")
    return dict(book_reference=reference, reader_model=model, open_catalog=catalog)


def evaluate_block(trials, catalog, reads, queries, configuration, condition, offset):
    records, heads, counts = [], [], Counter()
    for index, trial in enumerate(trials, offset):
        history, candidates, labels, new = _trial_inputs(trial, catalog, condition, index)
        size = len(history)
        if (condition in SHORT and not 6 <= size <= 13) or (condition == "medium" and not 14 <= size <= 24):
            raise ValueError("Unexpected history size")
        profile = prepare_read_profile(
            history, [reads[k] for _, k, _ in trial.history], exact_words=False, semantic_interests=True,
        )
        if profile.size != size:
            raise ValueError("A historical work was lost during scoring")
        matrix = np.stack([queries[k] for k in trial.pool])
        vectors = dict(enumerate(matrix, 1))
        record, pages = {}, {}
        for arm in ARMS:
            ranked = rank_candidates_with_profile(
                profile, candidates, matrix, publication_era=False, reader_interests=True,
                short_semantic_history=arm == "challenger", **configuration,
            )
            measures, pages[arm] = _metrics(ranked, vectors, labels, new)
            if condition == "transfer":
                for k in ("hits", "low", "new_author_hits", "auc", "avoid_low_auc"):
                    measures["medium_" + k] = measures[k] if 14 <= size < 25 else None
            record[arm] = measures
        counts.update(
            prior=size, targets=len(labels), high=sum(v >= 4 for v in labels.values()),
            low=sum(v <= 2 for v in labels.values()), positions=len(candidates),
            changed=len(pages["challenger"] - pages["v8"]), medium=int(14 <= size < 25),
        )
        records.append(record)
        heads.append(pages)
    if condition != "transfer":
        _peer_metrics(trials, records, heads)
    return records, counts


def evaluate(trials, catalog, reads, queries, condition, *, offset=0):
    if condition not in CONDITIONS:
        raise ValueError("Unknown condition")
    size = catalog_confidence_data.BLOCK if condition == "transfer" else BLOCK
    if not trials or len(trials) % size or offset % size:
        raise ValueError("Expected complete groups")
    config = options(condition)
    records, counts = [], Counter()
    with threadpool_limits(limits=1):
        for start in range(0, len(trials), size):
            if start % (size * 100) == 0:
                print(f"Scoring {condition} {start}/{len(trials)}", file=sys.stderr, flush=True)
            group, totals = evaluate_block(
                trials[start:start+size], catalog, reads, queries, config, condition, offset + start,
            )
            records.extend(group)
            counts.update(totals)
    return records, counts


def summarize(records, counts, condition, draws):
    size = catalog_confidence_data.BLOCK if condition == "transfer" else BLOCK
    if not records or len(records) % size or draws < 0:
        raise ValueError("Expected complete groups")
    return {
        "readers": len(records), "blocks": len(records) // size, "counts": dict(counts),
        "metrics": _extended_summary(records, draws, ARMS, size),
        "rates": judged_rates(records, draws, ARMS, block_size=size),
    }


def paired_effect(report, failures, name, *, support=1, rate=False, base="v8"):
    stats = report["rates" if rate else "metrics"].get(name, {})
    record = stats.get(f"vs_{base}", {})
    ci = record.get("ci95", [])
    if (
        stats.get("readers", 0) < (0 if rate else support) or record.get("draws", 0) < 1980
        or len(ci) != 2 or not np.isfinite([record.get("delta", np.nan), *ci]).all()
        or ci[0] > ci[1]
    ):
        failures.append(f"insufficient support for {name}")
        return 0.0, 0.0, 0.0
    # The in-memory bootstrap returns NumPy scalars. Keep the derived
    # decision flags JSON-compatible before the first report is written.
    return float(record["delta"]), float(ci[0]), float(ci[1])


def decision(report):
    """Return every failed requirement. An unsupported comparison cannot pass."""
    condition = report["condition"]
    if condition == "shuffled":
        return {"status": "diagnostic"}
    if condition not in REQUIRED:
        raise ValueError("Unknown condition")
    primary = condition == "native"
    medium = condition == "medium"
    failures = []
    required_groups = 400 if primary else 15 if medium else CONTROL_BLOCKS
    if report["blocks"] < required_groups:
        failures.append("insufficient complete groups")
    if (primary or medium) and report["sampling"]["selected_blocks"] != report["blocks"]:
        failures.append("incomplete population")

    effect = partial(paired_effect, report, failures)

    def require(ok, name):
        if not ok:
            failures.append(name)

    high, high_min, high_max = effect("hits")
    low, low_min, low_max = effect("low")
    new, new_min, new_max = effect("new_author_hits")
    high_auc = effect("auc", support=500 if primary else 30 if medium else 100)
    avoid = effect("avoid_low_auc", support=150 if primary else 10 if medium else 50)
    low_fraction = effect("low", rate=True)
    if primary:
        require(high >= 0.025 and high_min > 0 and effect("net_hits")[1] > 0, "high or net recovery")
        require(effect("personal_high")[1] > 0, "no confirmed gain over peer histories")
        require(new_min > 0 and effect("filtered_high")[1] > 0, "unfamiliar author recovery")
        require(low_max < 0.009 and low < 0.1 * high, "low hit increase")
        require(effect("hits", rate=True)[1] > -0.007 and low_fraction[2] < 0.004, "judged fractions")
        require(high_auc[0] >= -0.002 and high_auc[1] > -0.008 and avoid[1] > -0.012, "preference AUC")
    else:
        require(high >= -0.01 or high_max >= 0, "loss of high hits")
        require(new >= -0.02 or new_max >= 0, "loss of unfamiliar author hits")
        require(low <= 0.012 or low_fraction[1] <= 0 or low_min <= 0, "low hit increase")
        for name, (delta, _, upper) in (("auc", high_auc), ("avoid_low_auc", avoid)):
            require(delta >= -0.01 or upper >= 0, name)
        if condition == "transfer":
            for name, floor, needed in (
                ("hits", -0.01, 300), ("new_author_hits", -0.025, 300),
                ("auc", -0.01, 100), ("avoid_low_auc", -0.015, 50),
            ):
                delta, _, upper = effect("medium_" + name, support=needed)
                require(delta >= floor or upper >= 0, "medium " + name)
            delta, lower, _ = effect("medium_low", support=300)
            require(delta <= 0.015 or lower <= 0, "medium low hit increase")
    result = {"status": "pass", "failures": []}
    if medium:
        # A small independent safety sample alone cannot establish an effect.
        result["supports_extension"] = effect("personal_high")[0] > 0 and high > 0
    elif condition == "transfer":
        result["supports_extension"] = effect("medium_hits")[1] > 0
    if failures:
        return {"status": "hold", "failures": failures}
    return result


def require_phase(reports, inputs_version, phase):
    """Require a full pass and return the supported upper history limit."""
    required = {(population, condition) for population in POPULATIONS for condition in REQUIRED}
    upper = 24
    for report in reports:
        key = (report["population"], report["condition"])
        if (
            key not in required or report["phase"] != phase or report["version"] != inputs_version
            or report["draws"] != DRAWS or report["decision"] != decision(report)
            or report["decision"]["status"] != "pass"
        ):
            raise ValueError(f"Mismatched, failed, duplicate or incomplete {phase} comparison")
        if not report["decision"].get("supports_extension", True):
            upper = 13
        required.remove(key)
    if required:
        raise ValueError(f"Missing {phase} comparisons")
    return upper


def report_for(summary, *, phase, population, condition, sampling, digests, inputs_version, draws):
    result = {
        "phase": phase, "population": population, "condition": condition,
        "sampling": sampling, "vectors": digests, "version": inputs_version,
        "draws": draws, **summary,
    }
    if phase == "development":
        result["decision"] = {"status": "exploratory"}
    else:
        result["decision"] = decision(result)
    return result


def load_reports(paths):
    for path in paths:
        value = json.loads(path.read_text(encoding="utf-8"))
        for report in value if isinstance(value, list) else [value]:
            if report["condition"] != "shuffled":
                yield report


def main():
    if sys.argv[1:2] == ["--decide"]:
        parser = argparse.ArgumentParser(description="Check both phases and report the supported rating range")
        parser.add_argument("--decide", action="store_true")
        for phase in ("validation", "test"):
            parser.add_argument(f"--{phase}", nargs="+", type=Path, required=True)
        args = parser.parse_args()
        identity = version()
        upper = min(
            require_phase(load_reports(getattr(args, phase)), identity, phase)
            for phase in ("validation", "test")
        )
        print(json.dumps({"status": "pass", "minimum_history": 6, "maximum_history": upper}))
        return
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="Verified Amazon Reviews 2023 files")
    parser.add_argument("--cache", required=True, type=Path, help="Preexisting FastEmbed BGE-small cache")
    parser.add_argument("--population", required=True, choices=POPULATIONS)
    parser.add_argument("--phase", choices=PHASES, default="development")
    parser.add_argument(
        "--condition", choices=(*CONDITIONS, "short-suite"), default="native",
        help="Use short-suite to score the four short conditions from the same computed vectors",
    )
    parser.add_argument("--validation", nargs="+", type=Path, help="All required passing validation reports for test")
    args = parser.parse_args()
    identity = version()
    if args.phase == "test":
        require_phase(load_reports(args.validation or ()), identity, "validation")
    elif args.validation:
        parser.error("--validation applies only to test")
    transfer = args.condition == "transfer"
    if transfer:
        trials, catalog, sampling = catalog_confidence_data.load(args.directory, args.population, args.phase)
    else:
        trials, catalog, sampling = load(
            args.directory, args.population, args.phase, medium=args.condition == "medium",
        )
    print(f"Selected {len(trials)} readers in {args.population} {args.phase}", file=sys.stderr, flush=True)
    # Quantization can be batch-sensitive. Embed the same complete primary pools
    # in every condition, even when evaluating only a subset of groups.
    embedded = select_blocks(trials, args.population, args.condition) if transfer else trials
    reads, queries = inputs(embedded, catalog, args.cache)
    reports = []
    suite = args.condition == "short-suite"
    for condition in SHORT if suite else (args.condition,):
        selected = select_blocks(trials, args.population, condition)
        records, counts = evaluate(selected, catalog, reads, queries, condition)
        reports.append(report_for(
            summarize(records, counts, condition, DRAWS),
            phase=args.phase, population=args.population, condition=condition,
            sampling=sampling, digests=vector_digests(selected, reads, queries), inputs_version=identity, draws=DRAWS,
        ))
    print(json.dumps(reports if suite else reports[0], indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
