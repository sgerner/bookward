#!/usr/bin/env python3
"""Stage and compare long Kindle histories on shared, blocked public review pools."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import UTC, datetime
from hashlib import sha256
import json
from pathlib import Path
import random
import sys

import numpy as np
from threadpoolctl import threadpool_limits

ENGINE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ENGINE), str(ENGINE / "scripts")]

from afterword_engine.book_reference import REFERENCE_SHA256, load_book_reference
from afterword_engine.discovery_slate import diversify_discovery_slate
from afterword_engine.embeddings import LocalHashingEmbedder
from afterword_engine.identity import ReadIdentityIndex
from afterword_engine.open_catalog import CATALOG_SHA256, SUBJECTS_SHA256, load_open_catalog
from afterword_engine.ranking import rank_candidates_with_profile
from afterword_engine.read_profile import prepare_read_profile
from afterword_engine.reader_model import MODEL_SHA256, load_reader_model
from afterword_engine.recommendation_filters import _matches_recommendation_filter
from evaluate_reader_model import _check_rows, _extended_summary, _measures
from evaluate_reader_ranking import InsufficientPool, _distinct_works, _mixed_pool, _vectors, amazon_phase
from goodbooks_data import reader_key
from reader_model_data import (AMAZON_UNFILTERED, CUTOFF, KINDLE, PHASES, REVIEW_DIGESTS,
                               Trial, _catalog, _groups, _review_metadata)

BLOCK = 16
TARGETS = 8
EXTRA = 32
V5_CUTOFF = int(datetime(2022, 1, 1, tzinfo=UTC).timestamp() * 1000)
SEED = 2612
SCHEMA = 1


def eligible_events(records):
    """Apply raw-event exclusions before using metadata or resolving editions."""
    events = []
    for row in records:
        _, key, rating, stamp = row.split(b",")
        events.append((int(stamp), key.decode("ascii"), int(float(rating))))
    before_2020 = sum(t < CUTOFF for t, _, _ in events)
    from_2020 = len(events) - before_2020
    before_2022 = sum(t < V5_CUTOFF for t, _, _ in events)
    from_2022 = len(events) - before_2022
    if before_2020 < 100 or from_2020 < 8 or (before_2022 >= 25 and from_2022 >= 24):
        return None
    return sorted(events)


def load_public(directory, phase):
    """Read pinned releases; no current test outcomes are evaluated here."""
    metadata = _review_metadata(directory, True)
    excluded = set()
    for name in ("Books.csv.gz", AMAZON_UNFILTERED):
        excluded.update(reader for reader, rows in _groups(directory / name) if len(rows) >= 49)
    histories = {}
    for reader, rows in _groups(directory / KINDLE):
        identifier = reader.decode("ascii")
        if reader in excluded or amazon_phase(identifier) != phase:
            continue
        if events := eligible_events(rows):
            histories[identifier] = events
    wanted = {key for events in histories.values() for _, key, _ in events}
    return histories, _catalog(metadata, wanted)


def prepare(histories, catalog, phase, *, max_blocks=0):
    """Resolve works, form size strata, and freeze 40-item pools by block."""
    if phase not in PHASES or max_blocks < 0:
        raise ValueError("Invalid phase or block limit")
    groups = {"100": [], "250": []}
    counts = Counter(input_readers=len(histories))
    for identifier, events in histories.items():
        if amazon_phase(identifier) != phase:
            continue
        distinct = _distinct_works(events, catalog)
        early = [e for e in distinct if e[0] < CUTOFF]
        later = [e for e in distinct if e[0] >= CUTOFF]
        if len(early) < 100 or len(later) < TARGETS:
            counts["insufficient_distinct"] += 1
            continue
        target = later[:TARGETS]
        time = datetime.fromtimestamp(target[0][0] / 1000, UTC)
        quarter = time.year * 4 + (time.month - 1) // 3
        size = "250" if len(early) >= 250 else "100"
        groups[size].append((quarter, reader_key(identifier), early,
                             sorted(target, key=lambda e: reader_key(e[1]))))
    rng = random.Random(SEED)
    staged = {"100": [], "250": []}
    for size, readers in groups.items():
        readers.sort(key=lambda item: (item[0], item[1]))
        counts[f"eligible_{size}"] = len(readers)
        counts[f"incomplete_{size}"] = len(readers) % BLOCK
        for start in range(0, len(readers) - BLOCK + 1, BLOCK):
            block = readers[start:start + BLOCK]
            population = [key for _, _, _, target in block for _, key, _ in target]
            try:
                samples = [
                    {"history": early, "target": target,
                     "pool": _mixed_pool(early, target, catalog, population, rng, extra=EXTRA)}
                    for _, _, early, target in block
                ]
            except InsufficientPool:
                counts[f"insufficient_pool_blocks_{size}"] += 1
                continue
            counts[f"cross_quarter_blocks_{size}"] += int(block[0][0] != block[-1][0])
            staged[size].extend(samples)
            if max_blocks and len(staged[size]) >= max_blocks * BLOCK:
                break
    needed = {key for group in staged.values() for sample in group for key in sample["pool"]}
    needed.update(key for group in staged.values() for sample in group for _, key, _ in sample["history"])
    return {"schema": SCHEMA, "phase": phase, "seed": SEED, "source_sha256": REVIEW_DIGESTS,
            "counts": dict(counts), "groups": staged, "catalog": {key: catalog[key] for key in sorted(needed)}}


def validate(stage):
    if (stage.get("schema") != SCHEMA or stage.get("phase") not in PHASES
            or stage.get("seed") != SEED or stage.get("source_sha256") != REVIEW_DIGESTS
            or set(stage.get("groups", {})) != {"100", "250"}):
        raise ValueError("Invalid trial manifest")
    catalog = stage["catalog"]
    for size, samples in stage["groups"].items():
        if len(samples) % BLOCK:
            raise ValueError("Expected complete reader blocks")
        for index, sample in enumerate(samples):
            history, target, pool = sample["history"], sample["target"], sample["pool"]
            block = samples[index // BLOCK * BLOCK:(index // BLOCK + 1) * BLOCK]
            population = {e[1] for peer in block for e in peer["target"]}
            if (len(history) < int(size) or (size == "100" and len(history) >= 250)
                    or len(target) != TARGETS or len(pool) != TARGETS + EXTRA
                    or any(e[0] >= CUTOFF for e in history) or any(e[0] < CUTOFF for e in target)
                    or [e[0] for e in history] != sorted(e[0] for e in history)
                    or [e[1] for e in target] != sorted((e[1] for e in target), key=reader_key)
                    or len({e[1] for e in target}) != TARGETS or not set(pool) <= population
                    or len(set(pool)) != len(pool) or not {e[1] for e in target} <= set(pool)
                    or set(pool) & {e[1] for e in history}
                    or any(key not in catalog for key in pool)
                    or any(e[1] not in catalog or not 1 <= e[2] <= 5 for e in (*history, *target))):
                raise ValueError("Invalid frozen trial")
            combined = [*history, *((None, key, 0) for key in pool)]
            if len(_distinct_works(combined, catalog)) != len(combined):
                raise ValueError("Repeated work in history or pool")


def score_one(sample, size, catalog, reads, queries, reference, model, metadata):
    history, target, pool = sample["history"], sample["target"], sample["pool"]
    full_rows, candidates = Trial(history, target, pool).rows(catalog)
    _check_rows(full_rows, candidates)
    known = ReadIdentityIndex.from_reads(full_rows).read_author_keys
    unfamiliar = {item["id"] for item in candidates if _matches_recommendation_filter(
        item, author_familiarity="new_authors", read_author_keys=known,
    )}
    positions = {key: i for i, key in enumerate(pool, 1)}
    outcomes = {positions[key]: rating for _, key, rating in target}
    vec = np.stack([queries[key] for key in pool])
    vectors = dict(enumerate(vec, 1))
    profiles = {}
    for n in (25, int(size)):
        rows, _ = Trial(history[-n:], target, pool).rows(catalog)
        profiles[n] = prepare_read_profile(rows, [reads[key] for _, key, _ in history[-n:]],
                                           exact_words=True, semantic_interests=False)
    arms = {}
    for name, n, opts in (
        ("v5_long", int(size), {}),
        ("v6_recent25", 25, {"reader_model": model, "reader_interests": True, "open_catalog": metadata}),
        ("v6_long", int(size), {"reader_model": model, "reader_interests": True, "open_catalog": metadata}),
    ):
        ranked = rank_candidates_with_profile(profiles[n], candidates, vec, publication_era=False,
                                               book_reference=reference, **opts)
        ordered = sorted(ranked, key=lambda row: -row["score"])
        slate, _ = diversify_discovery_slate(ordered, vectors)
        outside = {row["id"] for row in ranked if row.get("book_reference", {}).get("match") != "work"}
        metrics = _measures(slate, ranked, outcomes, unfamiliar, outside)
        filtered, _ = diversify_discovery_slate([row for row in ordered if row["id"] in unfamiliar], vectors)
        filtered_metrics = _measures(filtered, ranked, outcomes, unfamiliar, outside)
        metrics.update({"filtered_high": filtered_metrics["hits"], "filtered_low": filtered_metrics["low"],
                        "filtered_slots": len(filtered[:8])})
        arms[name] = metrics
    return arms


def score(stage, *, chunk=16, bootstrap=2000):
    validate(stage)
    if chunk < 1 or bootstrap < 0:
        raise ValueError("Invalid chunk or bootstrap count")
    reference, model, metadata = load_book_reference(), load_reader_model(), load_open_catalog()
    if reference is None or model is None or metadata is None or metadata.library is None:
        raise ValueError("All pinned public references are required")
    catalog, embedder = stage["catalog"], LocalHashingEmbedder()
    reports = {}
    with threadpool_limits(limits=1):
        for size, samples in stage["groups"].items():
            records = []
            for start in range(0, len(samples), chunk):
                batch = samples[start:start + chunk]
                reads = _vectors(catalog, (key for s in batch for _, key, _ in s["history"][-int(size):]),
                                 query=False, model=embedder)
                queries = _vectors(catalog, (key for s in batch for key in s["pool"]),
                                   query=True, model=embedder)
                records.extend(score_one(s, size, catalog, reads, queries, reference, model, metadata) for s in batch)
            reports[size] = {"readers": len(records), "blocks": len(records) // BLOCK}
            if records:
                reports[size]["metrics"] = _extended_summary(
                    records, bootstrap, ("v5_long", "v6_recent25", "v6_long"), BLOCK,
                )
    return {"phase": stage["phase"], "source_sha256": REVIEW_DIGESTS,
            "reference_sha256": REFERENCE_SHA256, "reader_model_sha256": MODEL_SHA256,
            "open_catalog_sha256": CATALOG_SHA256, "library_subjects_sha256": SUBJECTS_SHA256,
            "embedding": embedder.model, "chunk": chunk, "bootstrap": bootstrap,
            "counts": stage["counts"], "groups": reports}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    build = sub.add_parser("prepare")
    build.add_argument("directory", type=Path)
    build.add_argument("output", type=Path)
    build.add_argument("--phase", choices=PHASES, default="validation")
    build.add_argument("--max-blocks", type=int, default=0, help="Maximum complete blocks per size; zero means all")
    run = sub.add_parser("score")
    run.add_argument("stage", type=Path)
    run.add_argument("--stage-sha256", required=True)
    run.add_argument("--chunk", type=int, default=16)
    run.add_argument("--bootstrap", type=int, default=2000)
    args = parser.parse_args()
    try:
        if args.command == "prepare":
            histories, catalog = load_public(args.directory, args.phase)
            stage = prepare(histories, catalog, args.phase, max_blocks=args.max_blocks)
            validate(stage)
            with args.output.open("x", encoding="utf-8") as out:
                json.dump(stage, out, separators=(",", ":"), allow_nan=False)
            digest = sha256(args.output.read_bytes()).hexdigest()
            print(json.dumps({"counts": stage["counts"], "stage_sha256": digest}))
        else:
            wire = args.stage.read_bytes()
            if sha256(wire).hexdigest() != args.stage_sha256:
                raise ValueError("Staged trial digest does not match prepare")
            result = score(json.loads(wire), chunk=args.chunk, bootstrap=args.bootstrap)
            result["stage_sha256"] = args.stage_sha256
            print(json.dumps(result, indent=2, allow_nan=False))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
