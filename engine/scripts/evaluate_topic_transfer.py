"""Compare discovery and preference calibration on reader-disjoint Kindle and Books histories."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import UTC, datetime
import json
from pathlib import Path
import random
import sys

import numpy as np
from threadpoolctl import threadpool_limits

ENGINE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ENGINE / "scripts"), str(ENGINE)]

from afterword_engine.book_reference import REFERENCE_SHA256, load_book_reference
from afterword_engine.discovery_slate import diversify_discovery_slate
from afterword_engine.embeddings import LocalHashingEmbedder
from afterword_engine.identity import book_row_author_identity_keys_readonly
from afterword_engine.open_catalog import CATALOG_SHA256, SUBJECTS_SHA256, load_open_catalog
from afterword_engine.ranking import rank_candidates_with_profile
from afterword_engine.read_profile import prepare_read_profile
from afterword_engine.reader_model import MODEL_SHA256, load_reader_model
from evaluate_long_discovery import V5_CUTOFF
from evaluate_reader_model import _check_rows, _extended_summary, _measures, judged_rates
from evaluate_reader_ranking import AMAZON_DIGESTS, DAY_MS, _distinct_works, _mixed_pool, _vectors, amazon_phase
from goodbooks_data import reader_key
from reader_model_data import (
    AMAZON_UNFILTERED, CUTOFF, KINDLE, KINDLE_METADATA, PHASES, REVIEW_DIGESTS, Trial, _catalog, _groups,
    _review_metadata,
)

START = int(datetime(2021, 1, 1, tzinfo=UTC).timestamp() * 1000)
EARLY = int(datetime(2017, 1, 1, tzinfo=UTC).timestamp() * 1000)
BOOKS_CUTOFF = int(datetime(2018, 1, 1, tzinfo=UTC).timestamp() * 1000)
CUTS = {"earlier": EARLY, "recent": START, "active": V5_CUTOFF}
BLOCK = 16
HISTORY_LIMIT = 250
SEED = 2612


def _events(records):
    events = []
    for record in records:
        _, key, rating, time = record.split(b",")
        events.append((int(time), key.decode("ascii"), int(float(rating))))
    return events


def cohort(records, inventory):
    """Use raw event counts to exclude every previously eligible evaluation account."""
    if len(records) < 49:
        return None
    events = _events(records)
    # The old Kindle test required 24 post-2021 titles reviewed in 2021.
    # Even BEFORE deduplication these readers do not reach that count.
    n22 = sum(t >= V5_CUTOFF for t, _, _ in events)
    if len(events) - n22 >= 25 and n22 >= 24:
        if sum(t >= V5_CUTOFF and k in inventory for t, k, _ in events) >= 24:
            return None
        population = "active"
    else:
        n20 = sum(t >= CUTOFF for t, _, _ in events)
        if len(events) - n20 >= 25 and n20 >= 8:
            return None
        if n20 < 8:
            population = "earlier"
        else:
            population = "recent"
    prior = sum(t < CUTS[population] for t, _, _ in events)
    if prior < 25 or len(events) - prior < 8:
        return None
    return population, sorted(events, key=lambda e: (e[0], reader_key(e[1])))


def books_events(records):
    """Previous unfiltered Books tests required at least 24 events from 2018 onward."""
    if len(records) < 49:
        return None
    events = _events(records)
    if sum(t >= BOOKS_CUTOFF for t, _, _ in events) >= 24:
        return None
    return sorted(events, key=lambda e: (e[0], reader_key(e[1])))


def collect(directory, phases, *, books=False):
    if not phases or not set(phases) <= set(PHASES):
        raise ValueError("Invalid partition")
    metadata = _review_metadata(directory, not books)
    if books:
        previous = {reader for reader, rows in _groups(directory / "Books.csv.gz") if len(rows) >= 49}
        histories = {(phase, "books"): [] for phase in phases}
        for reader, records in _groups(directory / AMAZON_UNFILTERED):
            if reader in previous or len(records) < 49:
                continue
            identifier = reader.decode("ascii")
            phase = amazon_phase(identifier)
            if phase in phases and (events := books_events(records)):
                histories[phase, "books"].append((reader_key(identifier), events))
        wanted = {k for group in histories.values() for _, events in group for _, k, _ in events}
        return histories, _catalog(metadata, wanted)
    previous = set()
    for name in ("Books.csv.gz", AMAZON_UNFILTERED):
        previous.update(reader for reader, rows in _groups(directory / name) if len(rows) >= 49)
    inventory = set()
    for _, rows in _groups(directory / KINDLE):
        for line in rows:
            _, key, _, stamp = line.split(b",")
            if START <= int(stamp) < V5_CUTOFF:
                inventory.add(key.decode("ascii"))
    histories = {(phase, name): [] for phase in phases for name in CUTS}
    for reader, records in _groups(directory / KINDLE):
        if reader in previous or len(records) < 49:
            continue
        identifier = reader.decode("ascii")
        phase = amazon_phase(identifier)
        if phase in phases and (selected := cohort(records, inventory)):
            name, events = selected
            histories[phase, name].append((reader_key(identifier), events))
    wanted = {k for group in histories.values() for _, events in group for _, k, _ in events}
    return histories, _catalog(metadata, wanted)


def prepare(group, catalog, name):
    """Match the candidate inventory to nearby review dates in disjoint reader blocks."""
    eligible = []
    for identifier, events in group:
        distinct = _distinct_works(events, catalog)
        if name == "books":
            # Keep all earlier reviews, with up to 24 later choices. If a
            # day spans the split, move the whole day into the history.
            split = max(25, len(distinct) - 24)
            while split < len(distinct) and distinct[split][0] // DAY_MS == distinct[split - 1][0] // DAY_MS:
                split += 1
            history, future = distinct[:split], distinct[split:]
        else:
            date = CUTS[name]
            history = [e for e in distinct if e[0] < date]
            future = [e for e in distinct if e[0] >= date]
        if len(history) < 25 or len(future) < 8:
            continue
        eligible.append((future[0][0], identifier, history, future))
    eligible.sort()
    trials, rng = [], random.Random(SEED)
    for start in range(0, len(eligible) - BLOCK + 1, BLOCK):
        block = eligible[start:start + BLOCK]
        population = [k for _, _, _, later in block for _, k, _ in later[:24]]
        for _, _, history, later in block:
            targets = sorted(later[:24], key=lambda e: reader_key(e[1]))
            pool = _mixed_pool(history, targets, catalog, population, rng, extra=32)
            labels = [(t, k, r) for t, k, r in later[24:] if k in pool]
            trials.append(Trial(history, targets, pool, labels))
    return trials, {"eligible": len(eligible), "trials": len(trials), "excluded_tail": len(eligible) % BLOCK}


def sample_blocks(trials, limit):
    """Optionally subsample entire date-matched groups for slower embedding providers."""
    if limit < 0 or len(trials) % BLOCK:
        raise ValueError("Invalid block sample")
    if not limit or limit * BLOCK >= len(trials):
        return trials
    starts = sorted(random.Random(SEED).sample(range(0, len(trials), BLOCK), limit))
    return [trial for start in starts for trial in trials[start:start + BLOCK]]


def evaluate_trial(
    trial, catalog, reads, queries, reference, model, metadata, *, subjects, semantic=False, full_history=False,
):
    full, candidates = trial.rows(catalog, subjects=subjects)
    _check_rows(full, candidates)
    keys = {k: cid for cid, k in enumerate(trial.pool, 1)}
    labels = {keys[k]: rating for _, k, rating in trial.target}
    extra = {keys[k]: rating for _, k, rating in trial.extra_judgments or []}
    if len(trial.history) < 25 or not 8 <= len(labels) <= 24 or len(candidates) != len(labels) + 32:
        raise ValueError("Unexpected trial size")
    if (len(labels) != len(trial.target) or labels.keys() & extra.keys()
            or any(rating not in (1, 2, 3, 4, 5) for rating in (*labels.values(), *extra.values()))):
        raise ValueError("Invalid target ratings")
    known = set().union(*(book_row_author_identity_keys_readonly(r) for r in full))
    new = {r["id"] for r in candidates if not book_row_author_identity_keys_readonly(r) & known}
    rated = full if full_history else full[-HISTORY_LIMIT:]
    profile = prepare_read_profile(
        rated, [reads[k] for _, k, _ in trial.history[-len(rated):]],
        exact_words=not semantic, semantic_interests=semantic,
    )
    mat = np.stack([queries[k] for k in trial.pool])
    vectors = dict(enumerate(mat, 1))
    record = {}
    options = dict(reader_interests=True, reader_model=model, open_catalog=metadata)
    for name, opts in (
        ("v5", {}), ("v6", options), ("calibrated", {**options, "calibrated_topics": True}),
    ):
        ranked = rank_candidates_with_profile(
            profile, candidates, mat, publication_era=False, book_reference=reference, **opts
        )
        ordered = sorted(ranked, key=lambda r: (-r["score"], r["id"]))
        outside = {r["id"] for r in ranked if (r.get("book_reference") or {}).get("match") != "work"}
        slate, _ = diversify_discovery_slate(ordered, vectors)
        subset, _ = diversify_discovery_slate([r for r in ordered if r["id"] in new], vectors)
        scores = _measures(slate, ranked, labels, new, outside)
        filtered = _measures(subset, ranked, labels, new, outside)
        scores["filtered_high"] = filtered["hits"]
        scores["filtered_low"] = filtered["low"]
        # Remove the unobserved choices before diversification. The number
        # of judged books is then fixed for each arm, even for short pools.
        observed, _ = diversify_discovery_slate([r for r in ordered if r["id"] in labels], vectors)
        scores["observed_high3"] = sum(labels[r["id"]] >= 4 for r in observed[:3])
        scores["observed_low3"] = sum(labels[r["id"]] <= 2 for r in observed[:3])
        extended = _measures(slate, ranked, {**labels, **extra}, new, outside) if extra else scores
        scores["extended_high"] = extended["hits"]
        scores["extended_low"] = extended["low"]
        scores["extended_auc"] = extended["auc"]
        record[name] = scores
    return record, Counter(
        histories=len(rated), full_history=len(full), targets=len(labels), extra=len(extra),
        pool=len(candidates), known_authors=len(candidates) - len(new),
    )


def evaluate(trials, catalog, *, subjects=True, embedder=None, chunk=16, full_history=False):
    ref, model, metadata = load_book_reference(), load_reader_model(), load_open_catalog()
    if ref is None or model is None or metadata is None or metadata.library is None:
        raise ValueError("All four pinned references are required")
    if not trials or len(trials) % BLOCK or chunk < 1:
        raise ValueError("Need complete blocks and valid options")
    records, totals = [], Counter()
    embedder = embedder or LocalHashingEmbedder()
    semantic = not isinstance(embedder, LocalHashingEmbedder)
    window = slice(None) if full_history else slice(-HISTORY_LIMIT, None)
    with threadpool_limits(limits=1):
        for start in range(0, len(trials), chunk):
            group = trials[start:start + chunk]
            rv = _vectors(catalog, (k for t in group for _, k, _ in t.history[window]), query=False, model=embedder)
            cv = _vectors(catalog, (k for t in group for k in t.pool), query=True, model=embedder)
            for trial in group:
                report, counts = evaluate_trial(
                    trial, catalog, rv, cv, ref, model, metadata, subjects=subjects, semantic=semantic,
                    full_history=full_history,
                )
                records.append(report)
                totals.update(counts)
    return records, totals


def summarize_groups(records, totals, bootstrap):
    names = tuple(records[0])
    return {
        "readers": len(records), "block_size": BLOCK, "bootstrap": bootstrap, "counts": totals,
        "base": _extended_summary(records, bootstrap, names[:2], BLOCK),
        "challenger": _extended_summary(records, bootstrap, names, BLOCK),
        "rates": judged_rates(records, bootstrap, names, block_size=BLOCK),
    }


def long_history_summary(records, lengths, bootstrap):
    """Keep the original inventory blocks intact when restricting to long histories."""
    count = sum(n > HISTORY_LIMIT for n in lengths)
    if not count:
        return {"readers": 0}
    blank = {name: dict.fromkeys(metrics) for name, metrics in records[0].items()}
    masked = [
        row if size > HISTORY_LIMIT else blank
        for row, size in zip(records, lengths, strict=True)
    ]
    return {
        "readers": count,
        "max_history": max(lengths),
        "metrics": _extended_summary(masked, bootstrap, tuple(records[0]), BLOCK),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--phase", choices=PHASES, required=True)
    parser.add_argument("--books", action="store_true", help="Use a separate unfiltered Books transfer sample")
    parser.add_argument("--no-read-subjects", action="store_true")
    parser.add_argument("--full-history", action="store_true", help="Repeat without the 250-book history limit")
    parser.add_argument("--bootstrap", type=int, default=2000)
    parser.add_argument("--max-blocks", type=int, default=0, help="Sample up to this many blocks per cohort")
    models = parser.add_mutually_exclusive_group()
    models.add_argument("--bge-cache", type=Path, help="Use an existing BGE-small model cache")
    models.add_argument("--local-qwen", action="store_true", help="Use pinned local Qwen 4B via Ollama")
    args = parser.parse_args()
    if args.bootstrap < 0 or args.max_blocks < 0:
        parser.error("Expected nonnegative counts")
    embedder = LocalHashingEmbedder()
    name = embedder.model
    if args.local_qwen:
        name, embedder = "qwen3-embedding:4b", "qwen"
    elif args.bge_cache:
        from fastembed import TextEmbedding
        name = "BAAI/bge-small-en-v1.5"
        embedder = TextEmbedding(model_name=name, cache_dir=str(args.bge_cache), local_files_only=True, threads=2)
    inputs, catalog = collect(args.directory, (args.phase,), books=args.books)
    groups, combined, totals, lengths = {}, [], Counter(), []
    for key in (("books",) if args.books else CUTS):
        trials, counts = prepare(inputs[args.phase, key], catalog, key)
        trials = sample_blocks(trials, args.max_blocks)
        records, coverage = evaluate(
            trials, catalog, subjects=not args.no_read_subjects, embedder=embedder, full_history=args.full_history,
        )
        groups[key] = {"sampling": counts, **summarize_groups(records, coverage, args.bootstrap)}
        combined.extend(records)
        lengths.extend(len(t.history) for t in trials)
        totals.update(coverage)
    digests = dict(REVIEW_DIGESTS)
    if args.books:
        del digests[KINDLE_METADATA]
        digests["meta_Books.jsonl.gz"] = AMAZON_DIGESTS["meta_Books.jsonl.gz"]
    print(json.dumps({
        "phase": args.phase, "embedding": name, "history_subjects": not args.no_read_subjects,
        "seed": SEED, "max_blocks": args.max_blocks, "source_sha256": digests,
        "reference": REFERENCE_SHA256,
        "reader_model": MODEL_SHA256, "catalog": CATALOG_SHA256, "library_subjects": SUBJECTS_SHA256,
        "groups": groups, "pooled": summarize_groups(combined, totals, args.bootstrap),
        **({"full_history_over_250": long_history_summary(combined, lengths, args.bootstrap)}
           if args.full_history else {}),
    }, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
