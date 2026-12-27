#!/usr/bin/env python3
"""Test whether page counts improve ranking on a shared public catalog."""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256
from importlib.metadata import version
import json
import math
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
from afterword_engine.ranking import _catalog_identity_confidence, rank_candidates_with_profile
from afterword_engine.read_profile import prepare_read_profile
from afterword_engine.reader_model import MODEL_SHA256
from build_open_catalog import SHA256
from evaluate_catalog_confidence import _metrics, _trial_inputs
from evaluate_reader_model import _extended_summary, judged_rates
from evaluate_reader_ranking import AMAZON_DIGESTS, BOOKCROSSING_DIGESTS, _vectors, bookcrossing_by_size
from evaluate_semantic_transfer import _peer_metrics, code_digest, options
from length_crossing import edition_lengths
from length_preference import LengthPreference
from length_study_decision import (
    DRAWS, MAX_CONTROL_BLOCKS, NATIVE_ARMS, PRIMARY, SHUFFLES, STRESS, decision, equal_catalogs, require_validation,
)
from length_study_data import BLOCK, PANELS, TARGETS, load
from reader_model_data import PHASES, REVIEW_DIGESTS
from semantic_reader_data import prepare as group_trials

EDITION_INDEX_SHA256 = "397b2285e446e2f8853874ef927f9ed24b232e7eb37c3321877e715ee7880293"


def inputs_version():
    return {
        "code": code_digest(),
        "protocol": sha256((ROOT.parent / "docs/length-study.md").read_bytes()).hexdigest(),
        "packages": {p: version(p) for p in ("numpy", "scipy", "scikit-learn")},
        "reviews": {**REVIEW_DIGESTS, **AMAZON_DIGESTS},
        "crossing": BOOKCROSSING_DIGESTS, "editions": SHA256["editions"],
        "edition_index": EDITION_INDEX_SHA256,
        "book_reference": REFERENCE_SHA256, "reader_model": MODEL_SHA256,
        "catalog": CATALOG_SHA256, "library": SUBJECTS_SHA256,
    }


def _pages(key, value, condition):
    """Perturb or hide a book consistently across all readers in a group."""
    if type(value) is not int or not 12 <= value <= 2048:
        return None
    if condition in ("partial", "skew", "noise", "candidates"):
        seed = int.from_bytes(sha256(f"length-v1:{key}".encode()).digest()[:8], "big")
        rng = random.Random(seed)
        if condition == "noise":
            return round(value * 2 ** rng.gauss(0, 0.25))
        if condition == "candidates":
            return value if rng.random() < 0.25 else None
        chance = 0.5 if condition == "partial" else min(0.95, max(0.08, 0.2 + math.log2(value / 128) / 3))
        if rng.random() >= chance:
            return None
    return value


def _reader(trial, lengths, variant, index):
    sizes = [lengths[key] for _, key, _ in trial.history]
    ratings = [value for _, _, value in trial.history]
    if variant == "choice":
        ratings = [3.0] * len(ratings)
    elif variant in SHUFFLES:
        random.Random(911 + index + 1_000_000 * SHUFFLES.index(variant)).shuffle(ratings)
    return LengthPreference.fit(zip(sizes, ratings, strict=True))


def _profiles(trials, lengths):
    owners = [_reader(t, lengths, "challenger", i) for i, t in enumerate(trials)]
    eligible = [i for i, reader in enumerate(owners) if reader is not None]
    # Match eligibility in both arms. A sole eligible reader has no
    # substitute and contributes a zero contrast against the peer arm.
    peers = list(owners)
    for i, j in zip(eligible, eligible[1:] + eligible[:1], strict=True):
        peers[i] = owners[j]
    return owners, peers


def _apply(baseline, reader, lengths, keys, duplicate):
    """Add bounded points to the served one-decimal score. Change no other field."""
    if reader is None:
        return baseline
    adjusted = []
    for book in baseline:
        key = keys[book["id"] - 1]
        if key in duplicate or (book.get("book_reference") or {}).get("match") == "work":
            adjusted.append(book)
            continue
        points = reader.adjustment(lengths[key], _catalog_identity_confidence(book))
        score = round(max(0.0, min(100.0, book["score"] + points)), 1)
        adjusted.append({**book, "score": score})
    return adjusted


def _block(trials, catalog, condition, start):
    if len(trials) != BLOCK:
        raise ValueError("Incomplete inventory")
    embedder = LocalHashingEmbedder()
    histories = [k for t in trials for _, k, _ in t.history]
    pool = trials[0].pool
    read_vectors = _vectors(catalog, histories, query=False, model=embedder)
    query_vectors = _vectors(catalog, pool, query=True, model=embedder)
    matrix = np.stack([query_vectors[k] for k in pool])
    vectors = dict(enumerate(matrix, 1))
    settings = options(condition)
    library = settings.get("open_catalog")
    duplicate = {
        k for k in pool if library is not None and (work := library.match(catalog[k])) and work.length
    }
    lengths = {
        k: _pages(k, catalog[k].get("page_count"), "native" if condition == "candidates" else condition)
        for k in histories
    }
    lengths.update({k: _pages(k, catalog[k].get("page_count"), condition) for k in pool})
    arms = NATIVE_ARMS if condition == "native" else ("v10", "challenger")
    results, heads, counts = [], [], Counter()
    owners, peers = _profiles(trials, lengths)
    for i, trial in enumerate(trials):
        history, candidates, labels, new = _trial_inputs(
            trial, catalog, condition, start + i, timed=condition != "crossing",
        )
        if condition == "sparse":
            for row, key in zip(candidates, trial.pool, strict=True):
                bucket = sha256(f"quality-length:{key}".encode()).digest()[0] % 4
                row["catalog_confidence"] = (0.0, 0.8, 0.85, 1.0)[bucket]
        profile = prepare_read_profile(
            history, [read_vectors[k] for _, k, _ in trial.history], exact_words=True,
        )
        if profile.size != len(history) or not 10 <= profile.size <= 40 or not profile.uses_local_topics:
            raise ValueError("Requires 10–40 distinct local ratings")
        # Neither v9's semantic rule nor v10's 4–6 extension applies.
        ranked = rank_candidates_with_profile(
            profile, candidates, matrix, publication_era=False, calibrated_topics=True,
            min_personal_ratings=10, reader_interests=True, **settings,
        )
        record, page = {}, {}
        fixed = {"challenger": owners[i], "peer": peers[i], "v10": None}
        for name in arms:
            reader = fixed[name] if name in fixed else _reader(trial, lengths, name, start + i)
            ordered = _apply(ranked, reader, lengths, pool, duplicate)
            if reader is None and name != "v10":
                record[name], page[name] = dict(record["v10"]), page["v10"]
            else:
                record[name], page[name] = _metrics(ordered, vectors, labels, new)
            record[name]["known_length"] = sum(lengths[pool[cid - 1]] is not None for cid in page[name])
            if name == "challenger":
                counts["eligible"] += int(reader is not None)
                counts["adjusted"] += sum(a["score"] != b["score"] for a, b in zip(ordered, ranked, strict=True))
            if name == "peer":
                counts["with_peer"] += int(owners[i] is not peers[i])
        results.append(record)
        heads.append(page)
        counts.update(
            history=len(history), with_history_length=sum(lengths[k] is not None for _, k, _ in trial.history),
            targets=len(labels), with_target_length=sum(lengths[k] is not None for _, k, _ in trial.target),
            displayed_changes=len(page["challenger"] - page["v10"]),
            pool=len(pool), with_length=sum(lengths[k] is not None for k in pool),
            catalog_length=len(duplicate),
        )
    _peer_metrics(trials, results, heads, block_size=BLOCK, targets=TARGETS, arms=arms)
    return results, counts


def _worker(chunk):
    trials, catalog, condition, offset = chunk
    observations, totals = [], Counter()
    with threadpool_limits(limits=1):
        for start in range(0, len(trials), BLOCK):
            rows, counts = _block(trials[start:start + BLOCK], catalog, condition, offset + start)
            observations.extend(rows)
            totals.update(counts)
    return observations, totals


def _chunks(trials, catalog, condition):
    step = 16 * BLOCK
    for start in range(0, len(trials), step):
        chunk = trials[start:start + step]
        keys = {key for t in chunk for _, key, _ in (*t.history, *t.target)}
        yield chunk, {k: catalog[k] for k in keys}, condition, start


def _controls(trials):
    selected = list(range(0, len(trials), BLOCK))
    random.Random(2703).shuffle(selected)
    return [trial for i in sorted(selected[:MAX_CONTROL_BLOCKS]) for trial in trials[i:i + BLOCK]]


def evaluate(panel, condition, data, *, pool=None, draws=DRAWS):
    trials, catalog, sampling = data
    if condition in STRESS:
        trials = _controls(trials)
    if len(trials) % BLOCK:
        raise ValueError("Incomplete group")
    arms = NATIVE_ARMS if condition == "native" else ("v10", "challenger")
    records, support = [], Counter()
    tasks = _chunks(trials, catalog, condition)
    for rows, counts in (pool.map(_worker, tasks) if pool else map(_worker, tasks)):
        records.extend(rows)
        support.update(counts)
    report = {
        "panel": panel, "condition": condition,
        "readers": len(records), "blocks": len(records) // BLOCK, "draws": draws,
        "sampling": dict(sampling), "counts": dict(support),
        "metrics": _extended_summary(records, draws, arms, BLOCK) if records else {},
        "rates": judged_rates(records, draws, arms, block_size=BLOCK) if records else {},
    }
    return report, records


def _edition_index(crossing, library, path):
    if path is not None:
        raw = path.read_bytes()
    else:
        index = edition_lengths(crossing, library)
        raw = json.dumps(index, sort_keys=True, separators=(",", ":")).encode()
    if sha256(raw).hexdigest() != EDITION_INDEX_SHA256:
        raise ValueError("Unexpected Book-Crossing edition index")
    return json.loads(raw)


def _crossing(crossing, library, path):
    lengths = _edition_index(crossing, library, path)
    histories, catalog = bookcrossing_by_size(crossing, "test", 18, 48)
    for key, book in catalog.items():
        if isbn := canonical_isbn(key):
            book["isbn13"] = isbn
        if key in lengths:
            book["page_count"] = lengths[key]
    trials, counts = group_trials(
        [(i.to_bytes(8, "big"), rows) for i, rows in enumerate(histories)], catalog,
        minimum=18, block_size=BLOCK, targets=TARGETS, timed=False,
    )
    counts["blocks"] = counts["selected_blocks"]
    return trials, catalog, counts


def _study(args, inputs):
    phase = args.phase
    if phase == "test":
        if not args.validation:
            raise ValueError("A passing validation report is required before testing")
        require_validation(json.loads(args.validation.read_bytes()), inputs)
        if not args.crossing or not (args.edition_index or args.library):
            raise ValueError("Testing also requires Book-Crossing and an edition index or dump")
    elif phase not in PHASES or args.validation or args.crossing or args.edition_index or args.library:
        raise ValueError("Unexpected phase or test inputs")
    panels = load(args.amazon, phase)
    report = {"phase": phase, "inputs": inputs, "cells": []}
    native = {}
    with ProcessPoolExecutor(max_workers=args.workers, mp_context=multiprocessing.get_context("spawn")) as pool:
        for name in PANELS:
            for condition in (("native", *STRESS) if name in PRIMARY else ("native",)):
                print(f"Scoring {name}/{condition}", file=sys.stderr, flush=True)
                cell, records = evaluate(name, condition, panels[name], pool=pool)
                if condition == "native" and name in PRIMARY:
                    native[name] = records
                report["cells"].append(cell)
        if phase == "test":
            print("Scoring Book-Crossing", file=sys.stderr, flush=True)
            crossing = _crossing(args.crossing, args.library, args.edition_index)
            cell, _ = evaluate("crossing", "crossing", crossing, pool=pool)
            report["cells"].append(cell)
    report["balanced"] = equal_catalogs(native)
    if phase != "development":
        report["decision"] = decision(report, inputs, phase)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--phase", choices=PHASES)
    mode.add_argument("--decide", action="store_true", help="Recompute the gates from aggregate reports")
    parser.add_argument("--amazon", type=Path)
    parser.add_argument("--crossing", type=Path)
    books = parser.add_mutually_exclusive_group()
    books.add_argument("--library", type=Path, help="Open Library dump directory")
    books.add_argument("--edition-index", type=Path, help="Existing pinned edition lengths")
    parser.add_argument("--validation", type=Path, help="Complete validation report")
    parser.add_argument("--test", type=Path, help="Complete test report")
    parser.add_argument("--workers", type=int, default=2)
    args = parser.parse_args()
    inputs = inputs_version()
    if args.decide:
        if not args.validation or args.amazon or args.crossing or args.library or args.edition_index:
            parser.error("Use --decide with --validation and optionally --test only")
        verdict = decision(json.loads(args.validation.read_bytes()), inputs, "validation")
        report = {"validation": verdict, "adopt": False}
        if args.test:
            if not verdict["passed"]:
                parser.error("Validation failed. Leave test judgments closed.")
            result = decision(json.loads(args.test.read_bytes()), inputs, "test")
            report.update(test=result, adopt=result["passed"])
    else:
        if not args.amazon or args.workers < 1 or args.test:
            parser.error("Scoring requires --amazon and positive workers. Supply --test only to --decide.")
        report = _study(args, inputs)
    print(json.dumps(report, sort_keys=True, indent=2, allow_nan=False))
    if args.decide and not (report["adopt"] if args.test else report["validation"]["passed"]):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
