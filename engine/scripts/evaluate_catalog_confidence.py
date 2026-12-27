"""Compare sparse-catalog scoring policies on withheld public review histories."""

from __future__ import annotations

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import random
import sys

import numpy as np
from threadpoolctl import threadpool_limits

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from afterword_engine.book_reference import REFERENCE_SHA256, load_book_reference
from afterword_engine.discovery_slate import diversify_discovery_slate
from afterword_engine.embeddings import LocalHashingEmbedder
from afterword_engine.identity import BookRowIdentityMatcher, book_row_author_identity_keys_readonly
from afterword_engine.open_catalog import CATALOG_SHA256, SUBJECTS_SHA256, load_open_catalog
from afterword_engine.ranking import rank_candidates_with_profile
from afterword_engine.read_profile import prepare_read_profile
from afterword_engine.reader_model import MODEL_SHA256, load_reader_model
from catalog_confidence_data import BLOCK, COHORTS, COLD_BLOCK, load
from evaluate_reader_model import _check_rows, _extended_summary, _measures, judged_rates
from evaluate_reader_ranking import AMAZON_DIGESTS, BOOKCROSSING_DIGESTS, DAY_MS, _shuffle_ratings, _vectors
from reader_model_data import CUTOFF, PHASES, REVIEW_DIGESTS, Trial

CONDITIONS = ("native", "masked", "sparse", "shuffled", "no-reference", "single")
ARMS = ("v7", "challenger")
SEED = 2741


def prepared_catalog(catalog, condition):
    if condition != "masked":
        return catalog
    return {
        k: ({**row, "description": ""} if sha256(f"hide-v1:{k}".encode()).digest()[0] < 128 else row)
        for k, row in catalog.items()
    }


def _trial_inputs(trial, catalog, condition, index, *, timed=True):
    history, candidates = trial.rows(catalog, subjects=condition != "sparse")
    _check_rows(history, candidates)
    keys = {k: cid for cid, k in enumerate(trial.pool, 1)}
    labels = {keys[k]: stars for _, k, stars in trial.target}
    if (len(labels) != len(trial.target) or trial.extra_judgments
            or not labels or not history):
        raise ValueError("Invalid trial size")
    for when, _, stars in (*trial.history, *trial.target):
        if timed and (when is None or stars not in (1, 2, 3, 4, 5)):
            raise ValueError("Unexpected Amazon review")
        if not timed and (when is not None or stars * 2 not in range(1, 11)):
            raise ValueError("Unexpected Book-Crossing rating")
    if timed and max(e[0] for e in trial.history) // DAY_MS >= min(e[0] for e in trial.target) // DAY_MS:
        raise ValueError("Invalid temporal comparison")
    if condition == "single":
        history = history[-1:]
    if condition == "sparse":
        for candidate in candidates:
            candidate["catalog_confidence"] = 0.85
    if condition == "shuffled":
        history = _shuffle_ratings(history, random.Random(SEED + index))
    known = set().union(*(book_row_author_identity_keys_readonly(r) for r in history))
    new = {r["id"] for r in candidates if not book_row_author_identity_keys_readonly(r) & known}
    return history, candidates, labels, new


def _metrics(ranked, vectors, labels, new):
    ordered = sorted(ranked, key=lambda r: (-r["score"], r["id"]))
    outside = {r["id"] for r in ranked if (r.get("book_reference") or {}).get("match") != "work"}
    slate, _ = diversify_discovery_slate(ordered, vectors)
    result = _measures(slate, ranked, labels, new, outside)
    unfamiliar, _ = diversify_discovery_slate([r for r in ordered if r["id"] in new], vectors)
    observed, _ = diversify_discovery_slate([r for r in ordered if r["id"] in labels], vectors)
    # A page containing all three judged titles cannot distinguish the
    # policies. The short-history studies compare their first choice.
    first = 1 if len(labels) <= 3 else 3
    stars = [labels[r["id"]] for r in observed[:first]]
    result.update(
        filtered_high=sum(labels.get(r["id"], 0) >= 4 for r in unfamiliar[:8]),
        filtered_low=sum(0 < labels.get(r["id"], 0) <= 2 for r in unfamiliar[:8]),
        observed_high=sum(r >= 4 for r in stars),
        observed_low=sum(r <= 2 for r in stars),
        observed_mean=sum(stars) / first,
        blank=sum(not r.get("description") for r in slate[:8]),
        blank_high=sum(not r.get("description") and labels.get(r["id"], 0) >= 4 for r in slate[:8]),
        blank_low=sum(not r.get("description") and 0 < labels.get(r["id"], 0) <= 2 for r in slate[:8]),
    )
    return result, {r["id"] for r in slate[:8]}


def evaluate_trial(trial, catalog, reads, queries, options, condition, index, *, timed=True):
    history, candidates, labels, new = _trial_inputs(trial, catalog, condition, index, timed=timed)
    profile = prepare_read_profile(
        history, [reads[k] for _, k, _ in trial.history[-len(history):]],
        exact_words=True, semantic_interests=False,
    )
    matrix = np.stack([queries[k] for k in trial.pool])
    vectors = dict(enumerate(matrix, 1))
    record = {}
    heads = []
    for name in ARMS:
        ranked = rank_candidates_with_profile(
            profile, candidates, matrix, publication_era=False, reader_interests=True,
            # Reproduce the study's cold-reader arms as originally registered.
            calibrated_topics=True, min_personal_ratings=1 if name == "challenger" else None, **options,
        )
        record[name], head = _metrics(ranked, vectors, labels, new)
        heads.append(head)
    before = sum(when is not None and when < CUTOFF for when, _, _ in trial.target)
    counts = Counter(
        histories=len(history), targets=len(labels), high=sum(r >= 4 for r in labels.values()),
        low=sum(r <= 2 for r in labels.values()), pool=len(candidates), unfamiliar=len(new),
        blank=sum(not item.get("description") for item in candidates),
        short=sum(len(item.get("description", "")) < 400 for item in candidates),
        changed=len(heads[1] - heads[0]), over_100=int(len(history) > 100),
        over_250=int(len(history) > 250), entirely_before=int(before == len(labels)),
        entirely_after=int(timed and not before), mixed=int(0 < before < len(labels)),
    )
    return record, counts


def evaluate(trials, catalog, condition, *, offset=0, timed=True):
    if condition not in CONDITIONS:
        raise ValueError("Unknown input condition")
    catalog = prepared_catalog(catalog, condition)
    ref, model, metadata = load_book_reference(), load_reader_model(), load_open_catalog()
    if ref is None or model is None or metadata is None or metadata.library is None:
        raise ValueError("Missing pinned references")
    options = {} if condition == "no-reference" else dict(
        book_reference=ref, reader_model=model, open_catalog=metadata,
    )
    records, counts = [], Counter()
    embedder = LocalHashingEmbedder()
    with threadpool_limits(limits=1):
        for start in range(0, len(trials), 32):
            group = trials[start:start + 32]
            reads = _vectors(catalog, (k for t in group for _, k, _ in t.history), query=False, model=embedder)
            queries = _vectors(catalog, (k for t in group for k in t.pool), query=True, model=embedder)
            for i, trial in enumerate(group, start + offset):
                report, totals = evaluate_trial(trial, catalog, reads, queries, options, condition, i, timed=timed)
                records.append(report)
                counts.update(totals)
    return records, counts


def summarize(records, counts, group, bootstrap):
    size = COLD_BLOCK if group.startswith("cold-") else BLOCK
    if not records or len(records) % size or bootstrap < 0:
        raise ValueError("Expected complete reader groups and a nonnegative bootstrap count")
    return {
        "readers": len(records), "blocks": len(records) // size, "counts": counts,
        "metrics": _extended_summary(records, bootstrap, ARMS, size),
        "rates": judged_rates(records, bootstrap, ARMS, block_size=size),
    }


def select(trials, group, max_blocks):
    size = COLD_BLOCK if group.startswith("cold-") else BLOCK
    if max_blocks < 0 or len(trials) % size:
        raise ValueError("Invalid block selection")
    if not max_blocks or len(trials) <= max_blocks * size:
        return trials
    starts = sorted(random.Random(SEED).sample(range(0, len(trials), size), max_blocks))
    return [r for start in starts for r in trials[start:start + size]]


def _swap_block(block, catalog, rng):
    """Each reader keeps the same pool and labels. Use each other history once."""
    if len(block) != BLOCK:
        raise ValueError("Expected a complete inventory block")
    pools = [BookRowIdentityMatcher(catalog[k] for k in t.pool) for t in block]
    cutoff = [min(when for when, _, _ in t.target) // DAY_MS for t in block]
    for shift in rng.sample(range(1, BLOCK), BLOCK - 1):
        peers = block[shift:] + block[:shift]
        if all(
            when // DAY_MS < cutoff[i] and not pools[i].matches(catalog[key])
            for i, peer in enumerate(peers) for when, key, _ in peer.history
        ):
            return [
                Trial(p.history, t.target, t.pool)
                for p, t in zip(peers, block, strict=True)
            ]
    return []


def history_controls(trials, catalog, bootstrap):
    """Estimate what changes when only the prior reader or their stars are wrong."""
    rng = random.Random(SEED)
    original, swapped = [], []
    for i in range(0, len(trials), BLOCK):
        block = trials[i:i + BLOCK]
        peers = _swap_block(block, catalog, rng)
        if peers:
            original.extend(block)
            swapped.extend(peers)
    if not original:
        raise ValueError("No complete groups with compatible histories")
    native, _ = evaluate(original, catalog, "native")
    result = {
        "readers": len(original), "blocks": len(original) // BLOCK,
        "skipped_blocks": (len(trials) - len(original)) // BLOCK,
    }
    # Use only measures defined by fixed outcomes. A 'new author' for one
    # reader can be a familiar author under the swapped history.
    measures = ("hits", "low", "net_hits", "judged", "observed_low", "auc", "avoid_low_auc")
    for key, sample, condition in (("other_reader", swapped, "native"), ("shuffled_stars", original, "shuffled")):
        control, _ = evaluate(sample, catalog, condition)
        changes = []
        for real, other in zip(native, control, strict=True):
            changes.append({arm: {
                m: (real[arm][m] - other[arm][m]
                    if real[arm][m] is not None and other[arm][m] is not None else None)
                for m in measures
            } for arm in ARMS})
        result[key] = _extended_summary(changes, bootstrap, ARMS, BLOCK)
    return result


def decision(report, group, condition, *, max_blocks=0):
    """One cell of the predeclared decision. An unavailable bound cannot pass."""
    if condition in {"shuffled", "single", "history-controls"}:
        return {"role": "diagnostic"}
    if condition == "native":
        if max_blocks:
            return {"role": "diagnostic", "reason": "native comparisons require all blocks"}
    elif group not in {"books", "kindle"} or max_blocks != 256:
        return {"role": "diagnostic", "reason": "unregistered control sample"}
    primary = group in {"books", "kindle"} and condition == "native"
    metrics = report["metrics"]
    rates = report["rates"]
    required = ["hits", "low", "net_hits", "new_author_hits", "filtered_high", "auc", "avoid_low_auc"]
    values = {key: metrics[key] for key in required}
    values.update(high_fraction=rates["hits"], low_fraction=rates["low"])
    if report["blocks"] < (200 if primary else 50) or any(
        metrics[name]["readers"] < (500 if primary else 50) for name in ("auc", "avoid_low_auc")
    ) or any((item.get("vs_v7") or {}).get("draws", 0) < 1980 for item in values.values()):
        return {"role": "primary" if primary else "safety", "status": "insufficient support"}
    delta = {name: item["vs_v7"]["delta"] for name, item in values.items()}
    lo = {name: item["vs_v7"]["ci95"][0] for name, item in values.items()}
    hi = {name: item["vs_v7"]["ci95"][1] for name, item in values.items()}
    if primary:
        tests = {
            "more_high": delta["hits"] >= 0.04 and lo["hits"] > 0,
            "more_net": lo["net_hits"] > 0,
            "more_unfamiliar": lo["new_author_hits"] > 0 and lo["filtered_high"] > 0,
            "few_extra_low": hi["low"] < 0.012 and 10 * delta["low"] < delta["hits"],
            "judged_fractions": lo["high_fraction"] > -0.0035 and hi["low_fraction"] < 0.0025,
            "preference": lo["auc"] > -0.004 and lo["avoid_low_auc"] > -0.004,
        }
    else:
        # Safety checks veto clear adverse changes. They cannot establish improvement.
        tests = {
            "high": not (delta["hits"] < -0.01 and hi["hits"] < 0),
            "low": not (delta["low"] > 0.01 and lo["low"] > 0 and lo["low_fraction"] > 0),
            "unfamiliar": not (delta["new_author_hits"] < -0.03 and hi["new_author_hits"] < 0),
            "preference": not any(delta[k] < -0.01 and hi[k] < 0 for k in ("auc", "avoid_low_auc")),
        }
    return {
        "role": "primary" if primary else "safety", "status": "pass" if all(tests.values()) else "hold",
        "failed": [name for name, ok in tests.items() if not ok],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--group", choices=COHORTS, required=True)
    parser.add_argument("--phase", choices=PHASES, required=True)
    parser.add_argument("--condition", choices=(*CONDITIONS, "history-controls"), default="native")
    parser.add_argument("--max-blocks", type=int, default=0)
    parser.add_argument("--bootstrap", type=int, default=2000)
    args = parser.parse_args()
    if args.max_blocks < 0 or args.bootstrap < 0:
        parser.error("Counts cannot be negative")
    if args.condition == "single" and not args.group.startswith("cold-"):
        parser.error("One-book histories are only evaluated for the cold populations")
    if args.condition == "history-controls" and args.group not in {"books", "kindle"}:
        parser.error("History controls require one of the primary Amazon groups")
    trials, catalog, sampling = load(args.directory, args.group, args.phase)
    trials = select(trials, args.group, args.max_blocks)
    if args.condition == "history-controls":
        summary = history_controls(trials, catalog, args.bootstrap)
    else:
        records, counts = evaluate(trials, catalog, args.condition, timed=args.group != "crossing")
        summary = summarize(records, counts, args.group, args.bootstrap)
    releases = BOOKCROSSING_DIGESTS if args.group == "crossing" else {**AMAZON_DIGESTS, **REVIEW_DIGESTS}
    print(json.dumps({
        "phase": args.phase, "group": args.group, "condition": args.condition, "sampling": sampling,
        "max_blocks": args.max_blocks, "bootstrap": args.bootstrap, "seed": SEED,
        "digests": {**releases, "reference": REFERENCE_SHA256,
                    "reader_model": MODEL_SHA256, "catalog": CATALOG_SHA256, "library": SUBJECTS_SHA256},
        "decision": decision(summary, args.group, args.condition, max_blocks=args.max_blocks), **summary,
    }, indent=2, sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()
