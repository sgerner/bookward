#!/usr/bin/env python3
"""Compare cached semantic retrieval with exact evidence on disjoint public readers."""
from __future__ import annotations

import argparse
from collections import defaultdict
from hashlib import sha256
from itertools import batched
import json
from pathlib import Path
import sys

import numpy as np
from threadpoolctl import threadpool_limits

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

from afterword_engine.identity import book_row_author_identity_keys_readonly
from afterword_engine.read_profile import normalized_vector_matrix
from afterword_engine.similar_books import (
    _community_scores, _features, hybrid_similarities, local_similarities, typical_similarity,
)
from evaluate_semantic_transfer import options
from evaluate_similar_retrieval import _Index, _measures, inputs_version
from reader_model_data import PHASES, Trial
from semantic_reader_data import POPULATIONS, prepare
from semantic_retrieval_decision import ARMS, CELLS, LARGE, SEEDS, decision, require_validation
from semantic_retrieval_vectors import BACKENDS, embeddings, encoder
from similar_retrieval_data import BLOCK, sample
from similar_retrieval_decision import summarize


def _version(backend, model):
    plan = ROOT.parent / "docs" / "semantic-retrieval.md"
    return {
        **inputs_version(), "backend": backend, "embedding": model,
        "semantic_protocol": sha256(plan.read_bytes()).hexdigest(),
    }


def _page(values, *, positive=False):
    """Neutral Discover fit. Break exact ties by descending pool identifier."""
    if not np.isfinite(values).all():
        raise ValueError("Nonfinite scores")
    size = values.shape[1]
    order = size - 1 - np.argsort(-values[:, ::-1], kind="stable", axis=1)[:, :8]
    positions = np.arange(len(values))[:, None]
    result = np.zeros(values.shape)
    result[positions, order] = 1 / np.arange(1, order.shape[1] + 1)
    if positive:
        result[values <= 0] = 0
    return result


def _compare(cosines, typical, lexical, obs):
    proposed = hybrid_similarities(cosines, typical, lexical)
    for i in (0, len(obs) - 1):
        np.testing.assert_allclose(
            proposed[i], hybrid_similarities(cosines[i], typical, lexical[i]), atol=1e-12, rtol=1e-12,
        )
    pages = np.stack([
        _page(cosines), _page(lexical, positive=True), _page(cosines - 0.5 * typical),
        _page(hybrid_similarities(cosines, np.zeros_like(typical), lexical)), _page(proposed),
    ], axis=1)
    return _measures(pages, obs)


def _seeds(trial, catalog):
    # Construct each read directly to avoid rebuilding its entire shared pool.
    if len(trial.history) != 1 or len(trial.target) != 1:
        raise ValueError("Expected one seed and one held-out work")
    _, key, rating = trial.history[0]
    listing = catalog[key]
    bare = {
        "rating": rating, "title": listing["title"], "author": listing["author"],
        "isbn13": listing.get("isbn13"), "catalog_subjects": [],
    }
    tagged = {**bare, "catalog_subjects": listing["genres"]}
    return {
        "bare": bare, "tags": tagged, "candidate": listing,
        "read": {**tagged, "catalog_synopsis": listing["description"]},
    }


def _lexical(group, candidates, catalog, kinds, reference, library):
    index = _Index(candidates, lambda row: _features(row, library))
    values = {kind: np.empty((len(group), len(group))) for kind in kinds}
    for i, trial in enumerate(group):
        inputs = _seeds(trial, catalog)
        links = _community_scores([inputs["candidate"]], candidates, reference) if reference else 0.
        for kind in kinds:
            row = inputs[kind]
            result = index.scores(row) + links
            if i == 0:
                # Compare the fast index against the per-query word matcher.
                direct = local_similarities([row], candidates, reference, catalog=library)
                np.testing.assert_array_equal(result, direct)
            values[kind][i] = result
    return values


def _group(group, catalog, reads, listings, native, *, scope):
    keys = group[0].pool
    n = len(keys)
    if len(group) != n or any(t.pool != keys for t in group):
        raise ValueError("Expected one independent group sharing a single inventory")
    index = {k: i for i, k in enumerate(keys)}
    targets = [t.target[0][1] for t in group]
    if len(index) != n or set(targets) != set(keys):
        raise ValueError("Expected a different target per reader")
    anchors = [t.history[0][1] for t in group]
    candidates = [catalog[k] for k in keys]
    observations = []
    for t, a, b in zip(group, anchors, targets, strict=True):
        seed, target = catalog[a], catalog[b]
        novel = not (book_row_author_identity_keys_readonly(seed) & book_row_author_identity_keys_readonly(target))
        observations.append((
            index[b], t.target[0][2], int(novel), t.history[0][2],
            int(bool(seed["description"].strip())), int(bool(target["description"].strip())),
        ))

    def matrix(table, names):
        return normalized_vector_matrix(np.stack([table[k] for k in names]))

    pool = matrix(listings, keys)
    typical = typical_similarity(pool)
    # Same float32 matrix-by-vector operation as a reader request.
    cosines = [
        np.stack([pool @ unit for unit in matrix(table, anchors)]) for table in (reads, listings)
    ]
    kinds = SEEDS[:2] if scope == "small" else SEEDS
    cells = {}
    for condition in (("native", "off") if scope == "native" else (scope,)):
        reference = None if condition == "off" else native["book_reference"]
        library = None if condition == "off" else native["open_catalog"]
        scores = _lexical(group, candidates, catalog, kinds, reference, library)
        for kind, lexical in scores.items():
            raw = cosines[int(kind == "candidate")]
            cells[f"{condition}/{kind}"] = _compare(raw, typical, lexical, observations)
    return cells


def _halves(group):
    """Keep original hash order among the sixty owners' targets."""
    if len(group) != BLOCK:
        raise ValueError("Expected a complete shared inventory")
    for half in batched(group, BLOCK // 2):
        keys = {t.target[0][1] for t in half}
        pool = [k for k in group[0].pool if k in keys]
        yield [Trial(t.history, t.target, pool) for t in half]


def _wide(trials, catalog):
    # Preserve the sampler's chronological order even at timestamp ties.
    pairs = [(i.to_bytes(8, "big"), t.history + t.target) for i, t in enumerate(trials)]
    return prepare(pairs, catalog, minimum=2, targets=1, block_size=LARGE)


def evaluate(trials, catalog, sampling, fingerprint, reads, listings):
    native = options("native")
    results = defaultdict(list)
    wide, wide_counts = _wide(trials, catalog)
    wide_digest = sha256()
    for t in wide:
        wide_digest.update(repr((t.history, t.target)).encode("ascii") + b"\n")
    for source, size, scope in ((trials, BLOCK, "native"), (wide, LARGE, "large")):
        if len(source) % size:
            raise ValueError("Incomplete inventory")
        for i, group in enumerate(batched(source, size), 1):
            cells = _group(group, catalog, reads, listings, native, scope=scope)
            for kind, values in cells.items():
                results[kind].append(values)
            if scope == "native":
                parts = [
                    _group(half, catalog, reads, listings, native, scope="small")
                    for half in _halves(group)
                ]
                for kind in parts[0]:
                    results[kind].append({
                        k: np.add(parts[0][kind][k], parts[1][kind][k]).tolist()
                        for k in parts[0][kind]
                    })
            if i % 25 == 0 or scope == "large":
                print(f"{scope} inventories finished {i} of {len(source) // size}", flush=True)
    return {
        "sample": fingerprint, "sampling": sampling, "large_sampling": dict(wide_counts),
        "large_sample": wide_digest.hexdigest(),
        "cells": {key: summarize(results[key], arms=ARMS) for key in CELLS},
    }


def study(args):
    with encoder(args.backend, args.bge_cache, args.ollama_port) as (model, encode):
        inputs = _version(args.backend, model)
        if args.phase == "test":
            if not args.validation:
                raise ValueError("A passing validation report is required")
            require_validation(json.loads(args.validation.read_text()), inputs)
        elif args.validation is not None:
            raise ValueError("Validation report only accepted for test")
        report = {"phase": args.phase, "inputs": inputs, "arms": list(ARMS), "populations": {}}
        for population in POPULATIONS:
            print(population, args.phase, args.backend, flush=True)
            trials, catalog, sampling, fingerprint = sample(args.amazon, population, args.phase, semantic=True)
            cache = args.cache / args.backend / args.phase / population
            reads, listings = embeddings(cache, inputs, fingerprint, trials, catalog, encode)
            with threadpool_limits(limits=1):
                report["populations"][population] = evaluate(
                    trials, catalog, sampling, fingerprint, reads, listings,
                )
            del trials, catalog, reads, listings
        if _version(args.backend, model) != inputs:
            raise ValueError("Study version changed during the run")
    report["decision"] = decision(report, inputs, args.phase)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--amazon", type=Path, required=True)
    parser.add_argument("--backend", choices=BACKENDS, required=True)
    parser.add_argument("--phase", choices=PHASES, required=True)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--bge-cache", type=Path)
    parser.add_argument("--ollama-port", type=int, default=11434)
    parser.add_argument("--validation", type=Path)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Choose a new output file")
    result = study(args)
    with args.output.open("x") as out:
        json.dump(result, out, sort_keys=True, allow_nan=False, indent=2)
        out.write("\n")
    print(json.dumps(result["decision"], sort_keys=True))
    if not result["decision"]["pass"] and args.phase != "development":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
