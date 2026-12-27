#!/usr/bin/env python3
"""Measure star discrimination among later choices on disjoint public Kindle readers."""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import random
import sys

import numpy as np
from threadpoolctl import threadpool_limits

ENGINE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ENGINE), str(ENGINE / "scripts")]

from afterword_engine.book_reference import REFERENCE_SHA256, load_book_reference
from afterword_engine.catalog_ratings import parse_catalog_rating
from afterword_engine.discovery_slate import diversify_discovery_slate
from afterword_engine.embeddings import LocalHashingEmbedder
from afterword_engine.identity import book_canonical_author_key, book_row_author_identity_keys_readonly
from afterword_engine.open_catalog import CATALOG_SHA256, SUBJECTS_SHA256, load_open_catalog
from afterword_engine.ranking import rank_candidates_with_profile
from afterword_engine.read_profile import prepare_read_profile
from afterword_engine.reader_model import MODEL_SHA256, load_reader_model
from evaluate_long_discovery import V5_CUTOFF
from evaluate_historical_ratings import _auc
from evaluate_reader_model import _check_rows
from evaluate_reader_ranking import _distinct_works, _shuffle_ratings, _simulate_ratings, _vectors, amazon_phase, summarize
from goodbooks_data import reader_key
from reader_model_data import (
    AMAZON_UNFILTERED, CUTOFF, KINDLE, PHASES, REVIEW_DIGESTS, Trial, _catalog, _groups, _review_metadata,
)

SEED = 2612


def eligible_history(records):
    """Exclude all earlier studies by raw counts, before resolving work identity."""
    if len(records) < 49:
        return None
    events = []
    for row in records:
        _, key, rating, stamp = row.split(b",")
        events.append((int(stamp), key.decode("ascii"), int(float(rating))))
    earlier = sum(t < CUTOFF for t, _, _ in events)
    if not 25 <= earlier < 100 or len(events) - earlier < 8:
        return None
    # We already have >=25 pre-2020 events, so 24 from 2022 on would
    # make a possible participant in the previous Kindle comparison.
    if sum(t >= V5_CUTOFF for t, _, _ in events) >= 24:
        return None
    return sorted(events, key=lambda event: (event[0], reader_key(event[1])))


def trial_for(events, catalog):
    distinct = _distinct_works(events, catalog)
    history = [e for e in distinct if e[0] < CUTOFF]
    target = [e for e in distinct if e[0] >= CUTOFF][:24]
    if len(history) < 25 or len(target) < 8:
        return None
    # Presentation order is independent of time, labels and review frequency.
    target.sort(key=lambda event: reader_key(event[1]))
    return Trial(history, target, [event[1] for event in target])


def prior_ratings(groups, wanted):
    """Anonymous item averages from other accounts, strictly before 2020."""
    counts, totals = Counter(), Counter()
    for _, records in groups:
        if len(records) >= 49:
            continue
        latest = {}
        for row in records:
            _, key, stars, stamp = row.split(b",")
            if key not in wanted:
                continue
            time = int(stamp)
            if time < CUTOFF and (key not in latest or time > latest[key][0]):
                latest[key] = time, int(float(stars))
        for key, (_, rating) in latest.items():
            totals[key] += rating
            counts[key] += 1
    return {
        key.decode("ascii"): (round(totals[key] / n, 4), n)
        for key, n in counts.items() if parse_catalog_rating(totals[key] / n, n)
    }


def prepare(directory, phases, limit=0):
    if not phases or not set(phases) <= set(PHASES) or limit < 0:
        raise ValueError("Invalid phase or limit")
    metadata = _review_metadata(directory, True)
    excluded = set()
    for name in ("Books.csv.gz", AMAZON_UNFILTERED):
        excluded.update(reader for reader, rows in _groups(directory / name) if len(rows) >= 49)
    histories = {}
    for reader, records in _groups(directory / KINDLE):
        if reader in excluded or len(records) < 49:
            continue
        identifier = reader.decode("ascii")
        if amazon_phase(identifier) in phases and (events := eligible_history(records)):
            histories[identifier] = events
    wanted = {key for history in histories.values() for _, key, _ in history}
    catalog = _catalog(metadata, wanted)
    trials = {phase: [] for phase in phases}
    for identifier in sorted(histories, key=reader_key):
        phase = amazon_phase(identifier)
        if limit and len(trials[phase]) >= limit:
            continue
        if trial := trial_for(histories[identifier], catalog):
            trials[phase].append(trial)
    targets = {k.encode("ascii") for group in trials.values() for trial in group for k in trial.pool}
    proxy = prior_ratings(_groups(directory / KINDLE), targets)
    return trials, catalog, proxy


def measures(scored, vectors, labels, authors, new_author):
    # The full score vector is in pool order, even when an arm changes the slate.
    by_id = {item["id"]: item for item in scored}
    if set(by_id) != set(range(1, len(labels) + 1)) or len(scored) != len(labels):
        raise ValueError("Scored books differ from the target set")
    scores = np.asarray([by_id[i]["score"] for i in range(1, len(labels) + 1)])
    ordered = sorted(by_id.values(), key=lambda item: (-item["score"], item["id"]))
    slate, _ = diversify_discovery_slate(ordered, vectors)
    top = labels[[item["id"] - 1 for item in slate[:3]]]
    high = labels >= 4
    same_author = (
        (authors[:, None] == authors[None, :]) & (authors[:, None] != "")
        & high[:, None] & ~high[None, :]
    )
    wins = None
    if same_author.any():
        delta = (scores[:, None] - scores[None, :])[same_author]
        wins = float(np.mean((delta > 0) + 0.5 * (delta == 0)))
    return {
        "auc": _auc(high, scores),
        "avoid_low_auc": _auc(labels > 2, scores),
        "five_star_auc": _auc(labels == 5, scores),
        "new_author_auc": _auc(high[new_author], scores[new_author]),
        "familiar_author_auc": _auc(high[~new_author], scores[~new_author]),
        "same_author_auc": wins,
        "top3_mean_stars": float(top.mean()),
        "top3_high": int((top >= 4).sum()),
        "top3_low": int((top <= 2).sum()),
    }


def score_one(trial, catalog, proxy, reads, queries, reference, options, rng, subjects):
    rated, candidates = trial.rows(catalog, subjects=subjects)
    _check_rows(rated, candidates)
    if not 25 <= len(rated) < 100 or not 8 <= len(candidates) <= 24:
        raise ValueError("Invalid history or target count")
    if (any(t is None or t >= CUTOFF for t, _, _ in trial.history)
            or any(t is None or t < CUTOFF for t, _, _ in trial.target)):
        raise ValueError("History and targets must obey the 2020 cutoff")
    if trial.pool != [k for _, k, _ in trial.target] or len(set(trial.pool)) != len(trial.pool):
        raise ValueError("All and only the target works must be ranked")
    seen = set().union(*(book_row_author_identity_keys_readonly(row) for row in rated))
    authors = np.asarray([book_canonical_author_key(row["author"]) for row in candidates])
    new = np.asarray([not bool(book_row_author_identity_keys_readonly(row) & seen) for row in candidates])
    rv = [reads[k] for _, k, _ in trial.history]
    vec = np.stack([queries[k] for k in trial.pool])
    vectors = dict(enumerate(vec, 1))

    def rank(history, *, policy, pool=candidates):
        profile = prepare_read_profile(history, rv, exact_words=True)
        return rank_candidates_with_profile(
            profile, pool, vec, publication_era=False, book_reference=reference,
            **(options if policy == "v6" else {}),
        )

    previous = rank(rated, policy="v5")
    current = rank(rated, policy="v6")
    # Same rating projection used by the v5 simulator. Only pre-2020
    # aggregates from disjoint readers are available, for all targeting dates.
    simulated, covered = _simulate_ratings(
        lambda key, day: proxy.get(key), trial.target, trial.pool, candidates, current,
    )
    arms = {
        "v5": previous,
        "shuffled": rank(_shuffle_ratings(rated, rng), policy="v6"),
        "uniform": rank([{**row, "rating": 4} for row in rated], policy="v6"),
        "v6": current,
        "v5_prior": rank(rated, policy="v5", pool=simulated) if covered else previous,
        "v6_prior": rank(rated, policy="v6", pool=simulated) if covered else current,
    }
    labels = np.asarray([v for _, _, v in trial.target], dtype=float)
    if not np.isin(labels, (1, 2, 3, 4, 5)).all():
        raise ValueError("Invalid target rating")
    result = {k: measures(data, vectors, labels, authors, new) for k, data in arms.items()}
    return result, Counter(
        prior_coverage=covered, histories=len(rated), targets=len(labels), new_author=int(new.sum()),
        high=int((labels >= 4).sum()), low=int((labels <= 2).sum()),
        no_low_history=int(not any(book["rating"] <= 2 for book in rated)),
    )


def evaluate(trials, catalog, proxy, *, subjects, bootstrap, chunk=32):
    reference = load_book_reference()
    model = load_reader_model()
    metadata = load_open_catalog()
    if not trials or reference is None or model is None or metadata is None or metadata.library is None:
        raise ValueError("Trials and all pinned public references are required")
    if chunk < 1 or bootstrap < 0:
        raise ValueError("Expected a positive chunk size and nonnegative bootstrap count")
    options = {"reader_model": model, "reader_interests": True, "open_catalog": metadata}
    embedder, rng = LocalHashingEmbedder(), random.Random(SEED)
    records, coverage = [], Counter()
    with threadpool_limits(limits=1):
        for start in range(0, len(trials), chunk):
            batch = trials[start:start + chunk]
            rv = _vectors(catalog, (k for t in batch for _, k, _ in t.history), query=False, model=embedder)
            cv = _vectors(catalog, (k for t in batch for k in t.pool), query=True, model=embedder)
            for trial in batch:
                record, counts = score_one(trial, catalog, proxy, rv, cv, reference, options, rng, subjects)
                records.append(record)
                coverage.update(counts)
    return {
        "readers": len(records), "coverage": dict(coverage), "history_subjects": subjects,
        "base": summarize(records, bootstrap, ("v5", "shuffled", "uniform", "v6")),
        "simulated": summarize(records, bootstrap, ("v5_prior", "v6", "v6_prior")),
        "bootstrap": bootstrap, "seed": SEED, "source_sha256": REVIEW_DIGESTS,
        "reference_sha256": REFERENCE_SHA256, "reader_model_sha256": MODEL_SHA256,
        "open_catalog_sha256": CATALOG_SHA256, "library_subjects_sha256": SUBJECTS_SHA256,
        "embedding": embedder.model,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--phase", choices=PHASES, default="validation")
    parser.add_argument("--readers", type=int, default=0, help="Maximum readers, zero for all")
    parser.add_argument("--no-read-subjects", action="store_true")
    parser.add_argument("--bootstrap", type=int, default=2000)
    args = parser.parse_args()
    if args.readers < 0 or args.bootstrap < 0:
        parser.error("Reader and bootstrap counts must be nonnegative")
    trials, catalog, proxy = prepare(args.directory, (args.phase,), args.readers)
    result = evaluate(
        trials[args.phase], catalog, proxy, subjects=not args.no_read_subjects, bootstrap=args.bootstrap,
    )
    print(json.dumps({"phase": args.phase, **result}, allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
