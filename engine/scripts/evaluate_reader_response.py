"""Paired, chronological study for readers with at least 25 rated works.

Use pinned public files only. A complete passing validation report from the
same policy and backend is required before loading that backend's test split.
"""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from hashlib import sha256
from importlib.metadata import version
from itertools import batched
import json
import multiprocessing
from pathlib import Path
import sys
from unittest.mock import patch

import numpy as np
from threadpoolctl import threadpool_limits

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from afterword_engine.embeddings import LocalHashingEmbedder
from afterword_engine.ranking import rank_candidates_with_profile
from afterword_engine.read_profile import prepare_read_profile
from afterword_engine.reader_response import MAX_HISTORY, MIN_HISTORY, ReaderResponse
from established_reader_data import BLOCK, PANELS, TARGETS, load
from evaluate_catalog_confidence import _metrics, _trial_inputs
from evaluate_reader_model import _extended_summary, judged_rates
from evaluate_reader_ranking import _vectors
from evaluate_semantic_transfer import (
    _peer_metrics, inputs, options, vector_digests, version as pinned_inputs,
)
from reader_model_data import PHASES
from reader_response_decision import BACKENDS, CELLS, DRAWS, SHUFFLES, decision, require_validation
from semantic_embeddings import offline_model, validate_vectors


def inputs_version(backend):
    protocol = ROOT.parent / "docs" / "established-reader-study.md"
    return {
        **pinned_inputs(), "backend": backend,
        "protocol": sha256(protocol.read_bytes()).hexdigest(),
        "dependencies": {key: version(key) for key in ("scikit-learn", "scipy")},
    }


def _masked(catalog):
    """Systematically incomplete catalog, independent of reader, order and labels."""
    return {
        key: {
            **item, "genres": [],
            "description": "" if sha256(("masked-response:" + key).encode()).digest()[0] < 128
            else item["description"],
        }
        for key, item in catalog.items()
    }


def _permuted_response(profile, seed, semantic):
    # Permute only the input to the additional model. The existing ranker
    # and every other stage keep the correct ratings for the correct books.
    selected = [i for i, _ in profile.recent_titles[:MAX_HISTORY]]
    ratings = profile.rating_values.copy()
    ratings[selected] = np.random.default_rng(seed).permutation(ratings[selected])
    return ReaderResponse.fit(replace(profile, rating_values=ratings), (), semantic=semantic)


def _block(task):
    group, trials, catalog, reads, queries, condition, primary, singletons = task
    semantic = reads is not None
    if len(trials) != BLOCK or ((queries is None) != (reads is None)):
        raise ValueError("Expected a complete group and one vector source")
    if not semantic:
        model = LocalHashingEmbedder()
        reads = _vectors(catalog, (k for t in trials for _, k, _ in t.history), query=False, model=model)
        queries = _vectors(catalog, trials[0].pool, query=True, model=model)
    matrix = np.stack([queries[k] for k in trials[0].pool])
    vectors = dict(enumerate(matrix, 1))
    settings = dict(
        publication_era=False, reader_interests=True, calibrated_topics=not semantic,
        min_personal_ratings=None if semantic else 10, **options(condition),
    )
    shuffles = tuple(f"permutation_{i}" for i in range(SHUFFLES)) if primary else ()
    arms = ("v10", *shuffles, "challenger")
    records, pages, counts = [], [], Counter()
    for i, trial in enumerate(trials):
        index = group * BLOCK + i
        history, candidates, labels, unfamiliar = _trial_inputs(trial, catalog, "native", index)
        if condition == "masked":
            for candidate in candidates:
                candidate["catalog_confidence"] = 0.85
        profile = prepare_read_profile(
            history, [reads[k] for _, k, _ in trial.history],
            exact_words=not semantic, semantic_interests=semantic,
        )
        if profile.size != len(history) or len(profile.recent_titles) != len(history) or len(history) < MIN_HISTORY:
            raise ValueError("Unexpected profile support")
        counts["history"] += len(history)
        counts["over_window"] += len(history) > MAX_HISTORY
        counts["targets"] += len(labels)
        counts["target_high"] += sum(r >= 4 for r in labels.values())
        counts["target_low"] += sum(r <= 2 for r in labels.values())
        counts["target_new"] += len(unfamiliar.intersection(labels))
        counts["target_new_high"] += sum(cid in unfamiliar and r >= 4 for cid, r in labels.items())
        once = [r for cid, r in labels.items() if trial.pool[cid - 1] in singletons]
        counts["singleton_targets"] += len(once)
        counts["singleton_high"] += sum(r >= 4 for r in once)
        counts["empty_synopses"] += sum(not row["description"] for row in candidates)
        record, page = {}, {}
        for arm in arms:
            if arm in shuffles:
                # The ranker fits once per reader here, with no exclusions
                # because _trial_inputs has already checked all the identities.
                seed = 2612 + SHUFFLES * index + shuffles.index(arm)
                fitted = _permuted_response(profile, seed, semantic)
                with patch.object(ReaderResponse, "fit", return_value=fitted) as fit:
                    ranked = rank_candidates_with_profile(profile, candidates, matrix, reader_response=True, **settings)
                    fit.assert_called_once()
            else:
                ranked = rank_candidates_with_profile(
                    profile, candidates, matrix, reader_response=arm == "challenger", **settings,
                )
            stats, page[arm] = _metrics(ranked, vectors, labels, unfamiliar)
            stats["changed"] = len(page[arm] - page["v10"])
            stats["singleton_hits"] = sum(
                labels.get(cid, 0) >= 4 and trial.pool[cid - 1] in singletons
                for cid in page[arm]
            )
            stats["lifted_high"] = stats["hits"] - stats["judged"] * np.mean([r >= 4 for r in labels.values()])
            for key in ("hits", "low", "auc"):
                stats["long_" + key] = stats[key] if len(history) > MAX_HISTORY else None
            record[arm] = stats
        records.append(record)
        pages.append(page)
    _peer_metrics(trials, records, pages, block_size=BLOCK, targets=TARGETS, arms=arms)
    for row in records:
        if shuffles:
            row["shuffled"] = {
                k: None if row["v10"][k] is None else float(np.mean([row[a][k] for a in shuffles]))
                for k in row["v10"]
            }
            for a in shuffles:
                del row[a]
    return records, counts


def _tasks(trials, catalog, reads, queries, condition, primary):
    # Retain the actual slate. This secondary outcome counts only high
    # choices whose catalog ID was not a target in any other group.
    frequency = Counter(key for trial in trials for _, key, _ in trial.target)
    for group, cases in enumerate(batched(trials, BLOCK)):
        prior = {k for t in cases for _, k, _ in t.history}
        pool = cases[0].pool
        yield (
            group, cases, {k: catalog[k] for k in prior.union(pool)},
            None if reads is None else {k: reads[k] for k in prior},
            None if queries is None else {k: queries[k] for k in pool}, condition, primary,
            {key for key in pool if frequency[key] == 1},
        )


def evaluate(panel, condition, trials, catalog, counts, *, pool=None, vectors=(None, None), draws=DRAWS):
    primary = (panel, condition) == CELLS[0]
    arms = ("v10", "shuffled", "challenger") if primary else ("v10", "challenger")
    support, rows = Counter(), []
    reads, queries = vectors
    tasks = _tasks(trials, catalog, reads, queries, condition, primary)
    for batch in batched(tasks, 32 if pool else 1):
        for records, group_counts in (pool.map(_block, batch) if pool else map(_block, batch)):
            rows.extend(records)
            support.update(group_counts)
    return {
        "panel": panel, "condition": condition, "sampling": counts, "counts": dict(support),
        "shuffles": SHUFFLES if primary else 0,
        "blocks": len(rows) // BLOCK, "readers": len(rows), "draws": draws,
        "vectors": vector_digests(trials, reads, queries) if reads is not None else {},
        "metrics": _extended_summary(rows, draws, arms, BLOCK) if rows else {},
        # Pooled rates require integer counts. The shuffled arm is an
        # average over permutations and is compared only in paired metrics.
        "rates": judged_rates(rows, draws, ("v10", "challenger"), block_size=BLOCK) if rows else {},
    }


def study(args):
    expected = inputs_version(args.backend)
    if args.phase == "test":
        if args.validation is None:
            raise ValueError("A passing validation report is required")
        require_validation(json.loads(args.validation.read_bytes()), expected)
    elif args.validation is not None or args.phase not in PHASES:
        raise ValueError("Unexpected phase or validation file")
    if (args.backend == "bge") != (args.cache is not None):
        raise ValueError("Specify the pinned offline cache for BGE only")
    panels = load(args.amazon, args.phase)
    report = {"inputs": expected, "phase": args.phase, "cells": []}
    with ProcessPoolExecutor(max_workers=args.workers, mp_context=multiprocessing.get_context("spawn")) as pool:
        for panel in PANELS:
            trials, catalog, counts = panels[panel]
            native = inputs(trials, catalog, args.cache) if args.cache and trials else (None, None)
            for selected, condition in CELLS:
                if selected != panel:
                    continue
                print(f"{panel}/{condition} with {len(trials)} readers", file=sys.stderr, flush=True)
                data = _masked(catalog) if condition == "masked" else catalog
                vectors = native
                if data is not catalog and args.cache and trials:
                    # Only query documents change. Read vectors use the same
                    # title and author in both conditions.
                    keys = sorted(native[1])
                    values = _vectors(data, keys, query=True, model=offline_model(args.cache))
                    matrix = validate_vectors([values[k] for k in keys], rows=len(keys))
                    vectors = native[0], dict(zip(keys, matrix, strict=True))
                    del values, matrix
                report["cells"].append(evaluate(
                    panel, condition, trials, data, counts, pool=pool, vectors=vectors,
                ))
                del vectors
            del native
    report["decision"] = decision(report, expected, args.phase)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--amazon", required=True, type=Path)
    parser.add_argument("--phase", choices=PHASES, required=True)
    parser.add_argument("--backend", choices=BACKENDS, required=True)
    parser.add_argument("--cache", type=Path)
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--validation", type=Path)
    args = parser.parse_args()
    if args.workers < 1 or args.output.exists():
        parser.error("Use a positive worker count and a new report path")
    with threadpool_limits(limits=1):
        report = study(args)
    payload = json.dumps(report, sort_keys=True, indent=2, allow_nan=False)
    with args.output.open("x", encoding="utf-8") as handle:
        handle.write(payload + "\n")
    print(json.dumps(report["decision"], sort_keys=True))
    if args.phase != "development" and not report["decision"]["pass"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
