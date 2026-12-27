#!/usr/bin/env python3
"""Evaluate the contribution of nearest-neighbor stars on the first few ratings."""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256
from importlib.metadata import version
from itertools import batched
import json
import multiprocessing
from pathlib import Path
import random
import sys

import numpy as np
from threadpoolctl import threadpool_limits

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

from afterword_engine.book_reference import REFERENCE_SHA256
from afterword_engine.embeddings import LocalHashingEmbedder
from afterword_engine.isbn import canonical_isbn
from afterword_engine.open_catalog import CATALOG_SHA256, SUBJECTS_SHA256
from afterword_engine.ranking import rank_candidates_with_profile
from afterword_engine.read_profile import prepare_read_profile
from afterword_engine.reader_model import MODEL_SHA256
from evaluate_catalog_confidence import _metrics, _trial_inputs, prepared_catalog
from evaluate_reader_model import _extended_summary, judged_rates
from evaluate_reader_ranking import AMAZON_DIGESTS, BOOKCROSSING_DIGESTS, _vectors, bookcrossing_by_size
from evaluate_semantic_transfer import _peer_metrics, code_digest, options
from first_history_data import BLOCK, RAW_CAPS, SIZES, load
from first_history_decision import (
    CONTROL_BLOCKS, DRAWS, PRIMARY, SAFETY, STRESS, contrasts, decision, require_validation,
)
from reader_model_data import PHASES, REVIEW_DIGESTS
from semantic_reader_data import POPULATIONS, prepare

ARMS = ("v10", "word", "personal", "challenger")
POLICY = {"v10": None, "word": "word", "personal": "personal", "challenger": "full"}


def inputs_version():
    return {
        "code": code_digest(),
        "protocol": sha256((ROOT.parent / "docs/first-history-study.md").read_bytes()).hexdigest(),
        "packages": {p: version(p) for p in ("numpy", "scipy", "scikit-learn")},
        "reviews": {**REVIEW_DIGESTS, **AMAZON_DIGESTS}, "raw_caps": RAW_CAPS,
        "crossing": BOOKCROSSING_DIGESTS,
        "book_reference": REFERENCE_SHA256, "reader_model": MODEL_SHA256,
        "catalog": CATALOG_SHA256, "library": SUBJECTS_SHA256,
    }


def _block(trials, catalog, size, condition):
    """Use identical inventory, neighbors and evidence for the two rankers."""
    targets = 3 if size == 6 else 2
    if len(trials) != BLOCK or size not in SIZES:
        raise ValueError("Invalid first-history group")
    if any(len(t.history) != size - targets for t in trials):
        raise ValueError("Unexpected earlier history")
    model = LocalHashingEmbedder()
    settings = options(condition)
    arms = ARMS if condition == "native" else ("v10", "challenger")
    reads = _vectors(catalog, (k for t in trials for _, k, _ in t.history), query=False, model=model)
    queries = _vectors(catalog, trials[0].pool, query=True, model=model)
    matrix = np.stack([queries[k] for k in trials[0].pool])
    vectors = dict(enumerate(matrix, 1))
    records, pages, counts = [], [], Counter()
    for index, trial in enumerate(trials):
        history, candidates, labels, new = _trial_inputs(
            trial, catalog, condition, index, timed=condition != "transfer",
        )
        if condition == "permuted":
            # A one-rating history has no nontrivial within-reader shuffle.
            other = trials[(index + 1) % BLOCK].history
            history = [{**r, "rating": e[2]} for r, e in zip(history, other, strict=True)]
        profile = prepare_read_profile(
            history, [reads[k] for _, k, _ in trial.history], exact_words=True, semantic_interests=False,
        )
        if profile.size != len(history) or profile.words is None:
            raise ValueError("Expected distinct rated works and an exact-word profile")
        observed, heads, scores = {}, {}, {}
        for name in arms:
            ranked = rank_candidates_with_profile(
                profile, candidates, matrix, publication_era=False, reader_interests=True,
                calibrated_topics=True, min_personal_ratings=10,
                first_local_history=POLICY[name], **settings,
            )
            observed[name], heads[name] = _metrics(ranked, vectors, labels, new)
            scores[name] = {row["id"]: row["score"] for row in ranked}
        records.append(observed)
        pages.append(heads)
        differences = [scores["challenger"][k] - s for k, s in scores["v10"].items()]
        counts.update(
            history=len(history), targets=len(labels), high=sum(r >= 4 for r in labels.values()),
            low=sum(r <= 2 for r in labels.values()), positions=len(candidates),
            promoted=sum(d > 0 for d in differences), demoted=sum(d < 0 for d in differences),
            changed=len(heads["challenger"] - heads["v10"]),
        )
    _peer_metrics(trials, records, pages, block_size=BLOCK, targets=targets, arms=arms)
    return records, counts


def _worker(task):
    trials, catalog, size, condition = task
    records, counts = [], Counter()
    with threadpool_limits(limits=1):
        for start in range(0, len(trials), BLOCK):
            values, support = _block(trials[start:start + BLOCK], catalog, size, condition)
            records.extend(values)
            counts.update(support)
    return records, counts


def _tasks(trials, catalog, size, condition):
    step = 4 * BLOCK
    for start in range(0, len(trials), step):
        group = trials[start:start + step]
        keys = {k for t in group for _, k, _ in (*t.history, *t.target)}
        data = {k: catalog[k] for k in keys}
        yield group, prepared_catalog(data, condition), size, condition


def evaluate(population, size, trials, catalog, sampling, condition, *, pool=None, draws=DRAWS):
    transfer = population == "crossing" and condition == "transfer"
    amazon = population in POPULATIONS and condition in ("native", *STRESS)
    if not (amazon or transfer) or size not in SIZES or len(trials) % BLOCK:
        raise ValueError("Invalid first-history comparison")
    arms = ARMS if condition == "native" else ("v10", "challenger")
    if condition in STRESS:
        indices = list(range(0, len(trials), BLOCK))
        random.Random(19621).shuffle(indices)
        trials = [t for start in sorted(indices[:CONTROL_BLOCKS]) for t in trials[start:start + BLOCK]]
    tasks = _tasks(trials, catalog, size, condition)
    records, counts = [], Counter()
    # Python 3.12's executor.map eagerly consumes its input. Bound queued
    # catalog copies even on the largest panel, preserving submission order.
    for batch in batched(tasks, 64 if pool else 1):
        for values, support in (pool.map(_worker, batch) if pool else map(_worker, batch)):
            records.extend(values)
            counts.update(support)
    return {
        "population": population, "raw": size, "condition": condition, "sampling": dict(sampling),
        "readers": len(records), "blocks": len(records) // BLOCK,
        "counts": dict(counts), "draws": draws,
        "metrics": _extended_summary(records, draws, arms, BLOCK) if records else {},
        "rates": judged_rates(records, draws, arms, block_size=BLOCK) if records else {},
    }, records


def _transfer(directory):
    """Book-Crossing is undated. The loader gives each reader an independent order."""
    histories, catalog = bookcrossing_by_size(directory, "test", min(PRIMARY), max(PRIMARY))
    for key, row in catalog.items():
        if isbn := canonical_isbn(key):
            row["isbn13"] = isbn
    for size in PRIMARY:
        accounts = [
            (index.to_bytes(8, "big"), events) for index, events in enumerate(histories) if len(events) == size
        ]
        trials, selection = prepare(
            accounts, catalog, minimum=size, block_size=BLOCK, targets=3 if size == 6 else 2, timed=False,
        )
        yield size, trials, catalog, selection


def study(args, inputs):
    phase = args.phase
    if phase == "test":
        if not args.validation or not args.crossing:
            raise ValueError("Testing requires validation and the Book-Crossing release")
        require_validation(json.loads(args.validation.read_bytes()), inputs)
    elif phase not in PHASES or args.validation or args.crossing:
        raise ValueError("Unexpected phase or test inputs")
    report = {"phase": phase, "inputs": inputs, "cells": []}
    native = {}
    with ProcessPoolExecutor(max_workers=args.workers, mp_context=multiprocessing.get_context("spawn")) as pool:
        for source in POPULATIONS:
            print(f"Preparing {source}", file=sys.stderr, flush=True)
            panels, catalog = load(args.amazon, source, phase)
            for size in (*PRIMARY, SAFETY):
                trials, sampling = panels[size]
                for condition in (("native", *STRESS) if size in PRIMARY else ("native",)):
                    print(f"Scoring {source}/{size}/{condition}", file=sys.stderr, flush=True)
                    cell, values = evaluate(source, size, trials, catalog, sampling, condition, pool=pool)
                    report["cells"].append(cell)
                    if condition == "native" and size in PRIMARY:
                        native[source, size] = values
            del panels, catalog
        if phase == "test":
            for size, trials, catalog, sampling in _transfer(args.crossing):
                print(f"Scoring transfer/{size}", file=sys.stderr, flush=True)
                cell, _ = evaluate("crossing", size, trials, catalog, sampling, "transfer", pool=pool)
                report["cells"].append(cell)
    report["balanced"] = contrasts(native)
    if phase != "development":
        report["decision"] = decision(report, inputs, phase)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--phase", choices=PHASES)
    mode.add_argument("--decide", action="store_true", help="Recompute gates from aggregate reports")
    parser.add_argument("--amazon", type=Path)
    parser.add_argument("--crossing", type=Path)
    parser.add_argument("--validation", type=Path)
    parser.add_argument("--test", type=Path)
    parser.add_argument("--workers", type=int, default=2)
    args = parser.parse_args()
    inputs = inputs_version()
    if args.decide:
        if not args.validation or args.amazon or args.crossing:
            parser.error("Use --decide with --validation and optionally --test")
        valid = decision(json.loads(args.validation.read_bytes()), inputs, "validation")
        report = {"validation": valid, "adopt": False}
        if args.test:
            if not valid["passed"]:
                parser.error("Validation failed. Leave test judgments closed.")
            result = decision(json.loads(args.test.read_bytes()), inputs, "test")
            report.update(test=result, adopt=result["passed"])
    else:
        if not args.amazon or args.workers < 1 or args.test:
            parser.error("Supply --amazon, positive workers and no --test report when scoring")
        report = study(args, inputs)
    print(json.dumps(report, sort_keys=True, indent=2, allow_nan=False))
    if args.decide and not (report["adopt"] if args.test else report["validation"]["passed"]):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
