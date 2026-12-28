#!/usr/bin/env python3
"""Measure Find similar against the second of two public reviews on distinct days."""
from __future__ import annotations

import argparse
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256
from importlib.metadata import version
from itertools import batched
import json
import math
from pathlib import Path
import sys

import numpy as np
from threadpoolctl import threadpool_limits

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

from afterword_engine.book_reference import REFERENCE_SHA256
from afterword_engine.embeddings import LocalHashingEmbedder
from afterword_engine.identity import book_row_author_identity_keys_readonly
from afterword_engine.lexical import document, word_weights
from afterword_engine.open_catalog import CATALOG_SHA256, SUBJECTS_SHA256
from afterword_engine.ranking import rank_candidates_with_profile
from afterword_engine.read_profile import prepare_read_profile
from afterword_engine.reader_model import MODEL_SHA256
from afterword_engine.similar_books import (
    _community_scores, _features, _overlap_scores, adjust_for_fit, local_similarities,
)
from afterword_engine.subjects import preference_subjects
from evaluate_catalog_confidence import _trial_inputs
from evaluate_reader_ranking import AMAZON_DIGESTS, _vectors
from evaluate_semantic_transfer import code_digest, options
from reader_model_data import PHASES, REVIEW_DIGESTS
from semantic_reader_data import POPULATIONS
from similar_retrieval_data import BLOCK, sample
from similar_retrieval_decision import (
    ARMS, CELLS, FIT_BLOCKS, decision, require_validation, summarize,
)


def inputs_version():
    return {
        "code": code_digest(),
        "protocol": sha256((ROOT.parent / "docs" / "similar-retrieval.md").read_bytes()).hexdigest(),
        "reviews": {**REVIEW_DIGESTS, "meta_Books.jsonl.gz": AMAZON_DIGESTS["meta_Books.jsonl.gz"]},
        "reference": REFERENCE_SHA256, "model": MODEL_SHA256,
        "catalog": CATALOG_SHA256, "library": SUBJECTS_SHA256,
        "dependencies": {key: version(key) for key in ("numpy", "scikit-learn", "scipy")},
    }


def _previous(row):
    """Frozen local feature weights from d7f12738, before synopsis enrichment."""
    for key, weight in word_weights(document(row)).items():
        yield ("text", key), weight
    for key, weight in word_weights(str(row.get("title") or "")).items():
        yield ("title", key), math.sqrt(0.7) * weight
    subjects = preference_subjects(row.get("catalog_subjects") or row.get("genres"))
    for key in subjects:
        yield ("subject", key), math.sqrt(0.35 / len(subjects))
    authors = book_row_author_identity_keys_readonly(row)
    for key in authors:
        yield ("author", key), math.sqrt(0.25 / len(authors))


class _Index:
    """Reuse a pool's feature postings for all 120 single-book searches."""

    def __init__(self, candidates, features):
        self.size = len(candidates)
        self.features = features
        self.postings = defaultdict(list)
        for index, row in enumerate(candidates):
            for feature, value in features(row):
                self.postings[feature].append((index, value))
        self.order = {feature: i for i, feature in enumerate(self.postings)}

    def scores(self, seed, *others):
        keys = dict(self.features(seed))
        for row in others:
            for key, value in self.features(row):
                keys[key] = keys.get(key, 0.0) + value
        common = keys.keys() & self.postings.keys()
        postings = {k: self.postings[k] for k in sorted(common, key=self.order.__getitem__)}
        if self.features is _previous:
            result = np.zeros(self.size)
            for key, rows in postings.items():
                for i, value in rows:
                    result[i] += keys[key] * value
            return result
        return _overlap_scores(self.size, keys, postings)


def _page(scores, candidates, eligible):
    """Reciprocal ranks in the first eight, zero for every omitted target."""
    adjusted = adjust_for_fit(scores, candidates)
    order = sorted(
        np.flatnonzero(eligible),
        key=lambda i: (float(adjusted[i]), float(candidates[i].get("score") or 0), candidates[i]["id"]),
        reverse=True,
    )[:8]
    ranks = np.zeros(len(candidates))
    ranks[order] = 1 / np.arange(1, len(order) + 1)
    return ranks


def _compare(previous, proposed, candidates):
    keep = proposed > 0
    return np.stack([
        _page(previous, candidates, np.ones_like(keep)),
        _page(previous, candidates, keep),
        _page(proposed, candidates, keep),
    ])


def _fit_inputs(group, catalog):
    model = LocalHashingEmbedder()
    reads = _vectors(catalog, [t.history[0][1] for t in group], query=False, model=model)
    pool = group[0].pool
    queries = _vectors(catalog, pool, query=True, model=model)
    return reads, np.stack([queries[k] for k in pool])


def _scored(read, vector, candidates, matrix, settings):
    profile = prepare_read_profile([read], [vector], exact_words=True, semantic_interests=False)
    ranked = rank_candidates_with_profile(
        profile, candidates, matrix, publication_era=False, reader_interests=True,
        calibrated_topics=True, min_personal_ratings=10, **settings,
    )
    scores = {row["id"]: row["score"] for row in ranked}
    return [{"id": c["id"], "score": scores[c["id"]]} for c in candidates]


def _measures(pages, observations):
    """Count each owner's held-out judgment just once. Unknown books have no rating."""
    index, stars, unfamiliar, anchor, description, target_text = np.asarray(observations).T
    if sorted(index) != list(range(len(index))) or len(pages) != len(index):
        raise ValueError("Expected one distinct target per reader")
    rows = np.stack(pages, axis=1)
    own = rows[:, np.arange(len(index)), index]
    peers = (rows.sum(axis=1)[:, index] - own) / (len(index) - 1)
    high, low = stars >= 4, stars <= 2
    hit = own > 0
    shown = (rows > 0).sum(axis=2)
    all_rows = np.ones_like(stars, dtype=bool)
    values = {}

    def add(name, y, mask=all_rows):
        values[name] = [int(mask.sum()), *y[:, mask].sum(axis=1).tolist()]

    add("high_mrr", own, high)
    add("peer_high_mrr", own - peers, high)
    add("first_high", own == 1, high)
    add("high_recall", hit, high)
    add("low_recall", hit, low)
    add("high", hit & high)
    add("low", hit & low)
    add("judged", hit)
    add("shown", shown)
    add("empty", shown == 0)
    for name, mask in (
        ("new_author", unfamiliar == 1), ("same_author", unfamiliar == 0),
        ("liked_anchor", anchor >= 4), ("low_anchor", anchor <= 2),
        ("description", description == 1), ("blank", description == 0),
        ("target_description", target_text == 1), ("target_blank", target_text == 0),
    ):
        add(name + "_mrr", own, high & mask)
        add(name + "_high", hit, high & mask)
        add(name + "_low", hit, low & mask)
    return values


def evaluate_block(task):
    group, catalog, use_fit = task
    if len(group) != BLOCK or len(group[0].pool) != BLOCK or any(
        t.pool != group[0].pool or len(t.history) != 1 or len(t.target) != 1 for t in group
    ):
        raise ValueError("Expected a complete shared pool with two events per reader")
    settings = options("native")
    reference, library = settings["book_reference"], settings["open_catalog"]
    candidates = group[0].rows(catalog)[1]
    baseline = _Index(candidates, _previous)
    indexes = {
        "native": _Index(candidates, lambda row: _features(row, library)),
        "off": _Index(candidates, lambda row: _features(row, None)),
    }
    if use_fit:
        vectors, matrix = _fit_inputs(group, catalog)
    results, observations = defaultdict(list), []
    for i, trial in enumerate(group):
        history, rows, labels, new = _trial_inputs(trial, catalog, "native", i)
        target, stars = next(iter(labels.items()))
        key = trial.history[0][1]
        read = history[0]
        candidate = catalog[key]
        has_text = bool(candidate["description"].strip())
        observations.append((
            target - 1, int(stars), int(target in new), int(read["rating"]),
            int(has_text), int(bool(rows[target - 1]["description"].strip())),
        ))
        bare = {**read, "catalog_subjects": []}
        rich = {**read, "catalog_synopsis": candidate["description"]}
        if use_fit:
            scored = _scored(read, vectors[key], rows, matrix, settings)
        community = _community_scores([candidate], candidates, reference)
        for kind, before, after in (
            ("candidate", candidate, candidate), ("read", read, rich),
            ("tags", read, read), ("bare", bare, bare),
        ):
            old = baseline.scores(before)
            for label, index in indexes.items():
                current, change = old, index.scores(after)
                if label == "native":
                    current = current + community
                    change += community
                if i == 0 and kind == "read" and label == "native":
                    # Assert that the amortized index and ordinary single query agree.
                    direct = local_similarities([after], candidates, reference, catalog=library)
                    np.testing.assert_array_equal(change, direct)
                results[f"{label}/{kind}"].append(_compare(current, change, candidates))
                if use_fit and kind == "read" and label == "native":
                    results["fit/read"].append(_compare(current, change, scored))
        # A synthetic mixed list places one other reader's seed next to
        # the owner's read. Community cosines rectify the joint direction.
        partner = catalog[group[(i + 1) % BLOCK].history[0][1]]
        links = _community_scores([read, partner], candidates, reference)
        previous = (baseline.scores(read, partner) + links) / 2
        proposed = (indexes["native"].scores(rich, partner) + links) / 2
        if i == 0:
            direct = local_similarities([rich, partner], candidates, reference, catalog=library)
            np.testing.assert_array_equal(proposed, direct)
        results["mixed/list"].append(_compare(previous, proposed, candidates))
    return {name: _measures(pages, observations) for name, pages in results.items()}


def _tasks(trials, catalog):
    # Spread the fit sample over the full time range.
    count = len(trials) // BLOCK
    selected = set(np.linspace(0, count - 1, min(FIT_BLOCKS, count), dtype=int))
    for i, group in enumerate(batched(trials, BLOCK)):
        keys = {*group[0].pool, *(t.history[0][1] for t in group)}
        yield group, {k: catalog[k] for k in sorted(keys)}, i in selected


def evaluate(trials, catalog, sampling, fingerprint, pool=None):
    batches = _tasks(trials, catalog)
    groups = map(evaluate_block, batches) if pool is None else pool.map(evaluate_block, batches)
    rows = defaultdict(list)
    for i, group in enumerate(groups, 1):
        if i % 50 == 0:
            print(f"Completed {i} groups of {BLOCK}", flush=True)
        for name, block in group.items():
            rows[name].append(block)
    return {
        "sample": fingerprint, "sampling": sampling,
        "cells": {k: summarize(rows[k]) for k in CELLS},
    }


def study(args):
    inputs = inputs_version()
    if args.phase == "test":
        if not args.validation:
            raise ValueError("A passing validation report is required")
        require_validation(json.loads(args.validation.read_text()), inputs)
    elif args.validation is not None:
        raise ValueError("Validation report only accepted for a test run")
    report = {"phase": args.phase, "inputs": inputs, "arms": list(ARMS), "populations": {}}
    with threadpool_limits(limits=1), ProcessPoolExecutor(max_workers=args.workers) as pool:
        for population in POPULATIONS:
            print(population, args.phase, flush=True)
            args_for_panel = sample(args.amazon, population, args.phase)
            report["populations"][population] = evaluate(*args_for_panel, pool=pool)
            del args_for_panel
    report["decision"] = decision(report, inputs, args.phase)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--amazon", type=Path, required=True)
    parser.add_argument("--phase", choices=PHASES, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--validation", type=Path)
    args = parser.parse_args()
    if args.workers < 1 or args.output.exists():
        parser.error("Use a positive worker count and a new report path")
    report = study(args)
    with args.output.open("x") as out:
        json.dump(report, out, sort_keys=True, allow_nan=False, indent=2)
        out.write("\n")
    print(json.dumps(report["decision"], sort_keys=True))
    if args.phase != "development" and not report["decision"]["pass"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
