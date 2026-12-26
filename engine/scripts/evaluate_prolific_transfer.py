#!/usr/bin/env python3
"""Validation-only temporal transfer on public Amazon 5-core prolific readers.

Prepare a fixed, public anonymous trial set; score only after the caller has
confirmed the pinned model versions. No provider or test partition is accessed.
"""
from __future__ import annotations

import argparse
from bisect import bisect_left
from collections import Counter
from datetime import UTC, datetime
import hashlib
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
from afterword_engine.identity import book_row_author_identity_keys_readonly
from afterword_engine.open_catalog import CATALOG_SHA256, SUBJECTS_SHA256, load_open_catalog
from afterword_engine.ranking import rank_candidates_with_profile
from afterword_engine.read_profile import prepare_read_profile
from afterword_engine.reader_model import MODEL_SHA256, load_reader_model
from evaluate_reader_model import _check_rows, _measures
from evaluate_reader_ranking import AMAZON_DIGESTS, DAY_MS, TARGETS, _distinct_works, _mixed_pool, _vectors, amazon, summarize
from goodbooks_data import reader_key
from reader_model_data import Trial

START = int(datetime(2019, 1, 1, tzinfo=UTC).timestamp() * 1000)
CUTOFF = int(datetime(2020, 1, 1, tzinfo=UTC).timestamp() * 1000)
SEED = 2612
SIZES = (25, 100, 250)
SCHEMA = 2


def prepare(histories, catalog, *, limit=0):
    """Build per-reader last-24 windows from inventory observed before their target day."""
    if limit < 0:
        raise ValueError("limit must be nonnegative")
    inventory = sorted((stamp // DAY_MS, key) for history in histories for stamp, key, _ in history
                       if stamp is not None and key in catalog)
    days = [day for day, _ in inventory]
    first_day: dict[str, int] = {}
    for day, key in inventory:
        first_day.setdefault(key, day)
    rng = random.Random(SEED)
    staged = []
    counts = Counter(input_readers=len(histories), inventory_works=len({key for _, key in inventory}))
    for history in histories:
        distinct = _distinct_works(history, catalog)
        if len(distinct) < 25 + TARGETS:
            counts["insufficient_history_or_targets"] += 1
            continue
        chosen = None
        for boundary in range(len(distinct) - TARGETS, 24, -1):
            target_time = distinct[boundary][0]
            if target_time is None:
                continue
            target_day = target_time // DAY_MS
            prior = [event for event in distinct[:boundary] if event[0] is not None and event[0] // DAY_MS < target_day]
            if len(prior) < 25:
                break
            available = [event for event in distinct[boundary:] if first_day.get(event[1], target_day) < target_day]
            if len(available) >= TARGETS:
                chosen = (boundary, target_day, prior, available[:TARGETS])
                break
        if chosen is None:
            counts["insufficient_history_or_targets"] += 1
            continue
        boundary, target_day, prior, target_events = chosen
        counts["same_day_prior_censored"] += len(distinct[:boundary]) - len(prior)
        target = sorted(target_events, key=lambda event: reader_key(event[1]))
        population = [key for _, key in inventory[:bisect_left(days, target_day)]]
        # Full prior history excludes earlier known works from every pool, even
        # when a scoring arm is intentionally limited to its last 25 ratings.
        try:
            pool = _mixed_pool(prior, target, catalog, population, rng, extra=120 - TARGETS)
        except ValueError:
            counts["insufficient_inventory"] += 1
            continue
        staged.append({"history": prior, "target": target, "pool": pool, "cutoff_day": target_day,
                       "inventory_first_day": {key: first_day[key] for key in pool}})
        for n in SIZES:
            counts[f"eligible_{n}"] += int(len(prior) >= n)
        if limit and len(staged) >= limit:
            break
    needed = {key for sample in staged for _, key, _ in (*sample["history"], *sample["target"])}
    needed.update(key for sample in staged for key in sample["pool"])
    return {"schema": SCHEMA, "phase": "validation", "protocol": "latest-24-available-before-boundary-day",
            "seed": SEED, "source_sha256": AMAZON_DIGESTS, "counts": dict(counts),
            "trials": staged, "catalog": {key: catalog[key] for key in sorted(needed)}}


def _validate(stage):
    if (stage.get("schema") != SCHEMA or stage.get("phase") != "validation"
            or stage.get("protocol") != "latest-24-available-before-boundary-day"
            or stage.get("source_sha256") != AMAZON_DIGESTS):
        raise ValueError("Invalid validation trial manifest")
    catalog = stage["catalog"]
    for sample in stage["trials"]:
        prior, target, pool = sample["history"], sample["target"], sample["pool"]
        cutoff_day, available = sample.get("cutoff_day"), sample.get("inventory_first_day")
        if (len(prior) < 25 or len(target) != TARGETS or len(pool) != 120
                or type(cutoff_day) is not int or not isinstance(available, dict)
                or set(available) != set(pool)
                or any(type(day) is not int or day >= cutoff_day for day in available.values())
                or any(type(e[0]) is not int or type(e[2]) is not int or not 1 <= e[2] <= 5 for e in (*prior, *target))
                or [e[0] for e in prior] != sorted(e[0] for e in prior)
                or max(e[0] // DAY_MS for e in prior) >= cutoff_day
                or min(e[0] // DAY_MS for e in target) < cutoff_day
                or len(set(pool)) != len(pool) or not {e[1] for e in target} <= set(pool)
                or len({e[1] for e in target}) != len(target)
                or set(pool) & {e[1] for e in prior}
                or any(e[1] not in catalog for e in (*prior, *target))
                or any(key not in catalog for key in pool)):
            raise ValueError("Invalid staged temporal trial")
        identities = [*prior, *((0, key, 0) for key in pool)]
        if len(_distinct_works(identities, catalog)) != len(identities):
            raise ValueError("Repeated work in staged history or pool")


def score_one(trial, catalog, reads, queries, reference, model, metadata, *, subjects, seen_authors=None):
    rated, candidates = trial.rows(catalog, subjects=subjects)
    _check_rows(rated, candidates)
    read_vec = [reads[key] for _, key, _ in trial.history]
    vectors = np.stack([queries[key] for key in trial.pool])
    profile = prepare_read_profile(rated, read_vec, exact_words=True, semantic_interests=False)
    choices = {key: index for index, key in enumerate(trial.pool, 1)}
    outcomes = {choices[key]: value for _, key, value in trial.target}
    seen = (seen_authors if seen_authors is not None else
            set().union(*(book_row_author_identity_keys_readonly(item) for item in rated)))
    unfamiliar = {item["id"] for item in candidates if not book_row_author_identity_keys_readonly(item) & seen}
    arms = {}
    for name, options in (("v5", {}), ("v6", {"reader_model": model, "reader_interests": True, "open_catalog": metadata})):
        ranked = rank_candidates_with_profile(profile, candidates, vectors, publication_era=False,
                                               book_reference=reference, **options)
        outside = {item["id"] for item in ranked if item.get("book_reference", {}).get("match") != "work"}
        slate, _ = diversify_discovery_slate(sorted(ranked, key=lambda item: -item["score"]), dict(enumerate(vectors, 1)))
        arms[name] = _measures(slate, ranked, outcomes, unfamiliar, outside)
    return arms


def author_scope(sample, catalog):
    """Full available history fixes unfamiliar-author status for both arms."""
    history = sample["history"]
    full = set().union(*(book_row_author_identity_keys_readonly(catalog[key]) for _, key, _ in history))
    recent = set().union(*(book_row_author_identity_keys_readonly(catalog[key]) for _, key, _ in history[-25:]))
    def older_author(key):
        author = book_row_author_identity_keys_readonly(catalog[key])
        return bool(author & full) and not bool(author & recent)
    return full, {
        "older_known_author_candidate_slots": sum(older_author(key) for key in sample["pool"]),
        "older_known_author_target_slots": sum(older_author(key) for _, key, _ in sample["target"]),
    }


def score(stage, *, chunk=16, bootstrap=2000):
    _validate(stage)
    if chunk < 1 or bootstrap < 0:
        raise ValueError("Invalid chunk or bootstrap count")
    reference, model, metadata = load_book_reference(), load_reader_model(), load_open_catalog()
    if reference is None or model is None or metadata is None:
        raise ValueError("All pinned local public references are required")
    embedder = LocalHashingEmbedder()
    catalog = stage["catalog"]
    report = {}
    with threadpool_limits(limits=1):
        for n in SIZES:
            eligible = [sample for sample in stage["trials"] if len(sample["history"]) >= n]
            if not eligible:
                report[str(n)] = {"readers": 0}
                continue
            records = {"native": [], "no_history_subjects": []}
            author_counts = Counter()
            for start in range(0, len(eligible), chunk):
                batch = eligible[start:start + chunk]
                reads = _vectors(catalog, (key for sample in batch for _, key, _ in sample["history"][-n:]), query=False, model=embedder)
                queries = _vectors(catalog, (key for sample in batch for key in sample["pool"]), query=True, model=embedder)
                for sample in batch:
                    target, pool = sample["target"], sample["pool"]
                    history = sample["history"][-n:]
                    seen, author_diagnostics = author_scope(sample, catalog)
                    author_counts.update(author_diagnostics)
                    author_counts["readers_with_older_author_candidates"] += int(author_diagnostics["older_known_author_candidate_slots"] > 0)
                    for mode, subjects in (("native", True), ("no_history_subjects", False)):
                        full = score_one(Trial(history, target, pool), catalog, reads, queries, reference, model, metadata, subjects=subjects, seen_authors=seen)
                        if n > 25:
                            recent = score_one(Trial(history[-25:], target, pool), catalog, reads, queries, reference, model, metadata, subjects=subjects, seen_authors=seen)
                            full.update({f"recent25_{name}": value for name, value in recent.items()})
                        records[mode].append(full)
            modes = {}
            for mode, rows in records.items():
                modes[mode] = {"policy": summarize(rows, bootstrap, ("v5", "v6"))}
                if n > 25:
                    modes[mode]["history_v6"] = summarize(rows, bootstrap, ("recent25_v6", "v6"))
                    modes[mode]["history_v5"] = summarize(rows, bootstrap, ("recent25_v5", "v5"))
            subject_effects = {}
            for name in ("v5", "v6"):
                subject_pairs = [{"without": stripped[name], "native": native[name]}
                                 for native, stripped in zip(records["native"], records["no_history_subjects"], strict=True)]
                subject_effects[name] = summarize(subject_pairs, bootstrap, ("without", "native"))
            report[str(n)] = {"readers": len(eligible), "author_scope": dict(author_counts),
                              "modes": modes, "history_subjects": subject_effects}
    return {"scope": "Retrospective 5-core validation with current catalog metadata, including later lists.",
            "reference_sha256": REFERENCE_SHA256, "reader_model_sha256": MODEL_SHA256,
            "open_catalog_sha256": CATALOG_SHA256, "chunk": chunk, "bootstrap": bootstrap,
            "library_subjects_sha256": SUBJECTS_SHA256 if metadata.library is not None else None,
            "stage_counts": stage["counts"], "sizes": report}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    build = sub.add_parser("prepare", help="Stage validation trial rows from the verified public release")
    build.add_argument("directory", type=Path)
    build.add_argument("output", type=Path)
    build.add_argument("--limit", type=int, default=0)
    run = sub.add_parser("score", help="Score previously staged trials using confirmed local references")
    run.add_argument("stage", type=Path)
    run.add_argument("--stage-sha256", required=True, help="SHA-256 printed by prepare")
    run.add_argument("--chunk", type=int, default=16)
    run.add_argument("--bootstrap", type=int, default=2000)
    args = parser.parse_args()
    try:
        if args.command == "prepare":
            histories, catalog = amazon(args.directory, "validation", long_history=True)
            stage = prepare(histories, catalog, limit=args.limit)
            _validate(stage)
            with args.output.open("x", encoding="utf-8") as out:
                json.dump(stage, out, separators=(",", ":"), allow_nan=False)
            print(json.dumps({"counts": stage["counts"], "stage_sha256": hashlib.sha256(args.output.read_bytes()).hexdigest()}))
        else:
            wire = args.stage.read_bytes()
            if hashlib.sha256(wire).hexdigest() != args.stage_sha256:
                raise ValueError("Staged trial digest does not match prepare")
            result = score(json.loads(wire), chunk=args.chunk, bootstrap=args.bootstrap)
            result["stage_sha256"] = hashlib.sha256(wire).hexdigest()
            print(json.dumps(result, indent=2, sort_keys=True, allow_nan=False))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
