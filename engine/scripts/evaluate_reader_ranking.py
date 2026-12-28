#!/usr/bin/env python3
"""Compare the local rankers on reader-disjoint, offline public rating histories.

Only aggregate measurements leave the process. An unobserved book is never
treated as a bad rating. See docs/reader-ranking.md for the study limitations.
"""
from __future__ import annotations

import argparse
import asyncio
from bisect import bisect_left
from collections import Counter, defaultdict
import csv
from dataclasses import replace
from datetime import UTC, datetime
import gzip
from hashlib import sha256
from itertools import groupby
import json
from pathlib import Path
import random
import sys

import numpy as np
from threadpoolctl import threadpool_limits

ENGINE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ENGINE), str(ENGINE / "scripts")]

from afterword_engine.book_reference import REFERENCE_SHA256, ReaderProjection, load_book_reference
from afterword_engine.catalog_ratings import parse_catalog_rating
from afterword_engine.discovery_slate import diversify_discovery_slate
from afterword_engine.embeddings import LocalHashingEmbedder
from afterword_engine.identity import (
    BookRowIdentityMatcher, ReadIdentityIndex,
    book_canonical_author_key, book_identity, book_row_author_identity_keys_readonly,
    derive_series_metadata,
)
from afterword_engine.open_catalog import load_open_catalog
from afterword_engine.ranking import _metadata_confidence, rank_candidates_with_profile
from afterword_engine.rating_picks import PICK_LIMIT, preview_matcher, select_books, suggest_books
from afterword_engine.read_profile import prepare_read_profile
from afterword_engine.recommendation_filters import _matches_recommendation_filter
from afterword_engine.scoring import document
from afterword_engine.similar_books import adjust_for_fit, local_similarities
from afterword_engine.subjects import normalize_subjects
from evaluate_historical_ratings import _auc
from goodbooks_data import books as reference_books, edition_topics, partition, reader_key, verify_file

TARGETS = 24
DEFAULT_POOL = 120
TOP = 8
DAY_MS = 86_400_000
AMAZON_MIN_REVIEWS = 49
AMAZON_DIGESTS = {
    "Books.csv.gz": "28c5104d0c2f7a7e842da3431606e21a245d8fb317e3434cd20b5c5a7b521615",
    "meta_Books.jsonl.gz": "d41f2348d3e0f3099d2a7ee45b304970282199f92a7ccdfe8ba4b1f753009a10",
}
AMAZON_UNFILTERED = "0core/Books.csv.gz"
AMAZON_UNFILTERED_SHA256 = "752e144c1d3804619711a6b21bd68a5505825064723bfcd5008ac26067abe04b"
BOOKCROSSING_DIGESTS = {
    "Books.csv": "8a406befc83452ab2dded8050dec47bccb6aa8110edb2512b62d8402f1a3d8dd",
    "Ratings.csv": "fbb819408aa8d42e7675200b26d48d66660b6e712bbd82585e5b564053d29de9",
}


def goodbooks(directory, phase):
    topics = edition_topics(directory)
    catalog = {
        str(key): {"title": title, "author": author, "genres": topics.get(edition, []), "description": ""}
        for key, edition, title, author, _ in reference_books(directory)
    }
    histories = defaultdict(list)
    included = {str(i) for i in range(1, 53425) if partition(str(i)) == phase}
    with verify_file(directory, "ratings.csv").open(encoding="utf-8", newline="") as handle:
        rows = csv.reader(handle)
        next(rows)
        for reader, key, rating in rows:
            if reader in included and len(histories[reader]) < 160:
                histories[reader].append((None, key, int(rating)))
    return [histories[i] for i in sorted(histories, key=reader_key) if len(histories[i]) >= 49], catalog


def amazon_phase(identifier: str) -> str:
    bucket = reader_key(identifier)[0]
    return "development" if bucket < 51 else "validation" if bucket < 102 else "test"


def _verify_release(directory, digests):
    for name, digest in digests.items():
        with (directory / name).open("rb") as handle:
            value = sha256()
            for block in iter(lambda: handle.read(1024 * 1024), b""):
                value.update(block)
        if value.hexdigest() != digest:
            raise ValueError(f"Unexpected public dataset release for {name}")


def bookcrossing(directory, phase, *, shorter=False):
    if shorter:
        return bookcrossing_by_size(directory, phase, 18, 48)
    return bookcrossing_by_size(directory, phase, 49)


def bookcrossing_by_size(directory, phase, minimum, maximum=None):
    """External test only. Zero marks implicit feedback. There are no review dates."""
    if phase != "test":
        raise ValueError("Book-Crossing is reserved for testing")
    _verify_release(directory, BOOKCROSSING_DIGESTS)
    histories = defaultdict(list)
    with (directory / "Ratings.csv").open(encoding="utf-8", newline="") as handle:
        rows = csv.reader(handle)
        next(rows)
        for identifier, key, rating in rows:
            if 1 <= int(rating) <= 10:
                histories[identifier].append((None, key, int(rating) / 2))
    # Shuffle each reader's history independently of the scores, ISBN
    # order in the file, and tie-breaking order in the candidate pool.
    selected = []
    for reader in sorted(histories, key=reader_key):
        size = len(histories[reader])
        if size >= minimum and (maximum is None or size <= maximum):
            selected.append(sorted(histories[reader], key=lambda e: reader_key(f"bx:{reader}:{e[1]}")))
    wanted = {key for history in selected for _, key, _ in history}
    catalog = {}
    with (directory / "Books.csv").open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            key = row["ISBN"]
            title, author = row["Book-Title"].strip(), row["Book-Author"].strip()
            if key in wanted and title and author:
                catalog[key] = {"title": title, "author": author, "genres": [], "description": ""}
    return selected, catalog


def _filtered_amazon_readers(directory, filename="Books.csv.gz"):
    """Every possible participant in an earlier ranking study, across all phases."""
    with gzip.open(directory / filename, "rt", encoding="utf-8", newline="") as handle:
        rows = csv.reader(handle)
        next(rows)
        return {
            reader for reader, group in groupby(rows, key=lambda r: r[0])
            if sum(1 for _ in group) >= AMAZON_MIN_REVIEWS
        }


def amazon(directory, phase, *, confirmation=False, long_history=False):
    digests = dict(AMAZON_DIGESTS)
    if confirmation:
        digests[AMAZON_UNFILTERED] = AMAZON_UNFILTERED_SHA256
    _verify_release(directory, digests)
    previous = _filtered_amazon_readers(directory) if confirmation else set()
    ratings = AMAZON_UNFILTERED if confirmation else "Books.csv.gz"
    histories = {}
    with gzip.open(directory / ratings, "rt", encoding="utf-8", newline="") as handle:
        rows = csv.reader(handle)
        next(rows)
        for identifier, group in groupby(rows, key=lambda r: r[0]):
            if identifier in previous or (not confirmation and amazon_phase(identifier) != phase):
                continue
            records = sorted((int(t), key, int(float(rating))) for _, key, rating, t in group)
            if long_history:
                # Keep the whole chronology. With at least 250 distinct
                # prior books all targets follow the main 240-event prefix.
                if len(records) >= 250 + TARGETS:
                    histories[identifier] = records
            elif len(records) >= AMAZON_MIN_REVIEWS:
                histories[identifier] = records[:240]
    selected = [histories[i] for i in sorted(histories, key=reader_key)]
    wanted = {key for history in selected for _, key, _ in history}
    return selected, _amazon_catalog(directory / "meta_Books.jsonl.gz", wanted)


def _amazon_catalog(path, wanted):
    catalog = {}
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        for line in handle:
            item = json.loads(line)
            key = item.get("parent_asin")
            if key not in wanted:
                continue
            author = item.get("author") or {}
            name = author.get("name") if isinstance(author, dict) else None
            title = (item.get("title") or "").strip()
            if name and title:
                catalog[key] = {
                    "title": title[:512], "author": str(name)[:160],
                    "genres": normalize_subjects([x for x in item.get("categories") or [] if x != "Books"]),
                    "description": " ".join(str(s) for s in item.get("description") or [])[:600],
                }
    return catalog


def kindle(directory, limit, *, pool_size=DEFAULT_POOL):
    """Independent test with a single inventory and cutoff for every reader."""
    ratings = "0core/Kindle_Store.csv.gz"
    metadata = "meta_Kindle_Store.jsonl.gz"
    _verify_release(directory, {
        "Books.csv.gz": AMAZON_DIGESTS["Books.csv.gz"],
        AMAZON_UNFILTERED: AMAZON_UNFILTERED_SHA256,
        ratings: "ff546c451edfb403d10099912b816b11600e689a599621167d4847331fdc0a0d",
        metadata: "743be77d95e16cc341e9b3a005325a89ec327e93ff86255b32232967d7f8a9ca",
    })
    previous = _filtered_amazon_readers(directory) | _filtered_amazon_readers(directory, AMAZON_UNFILTERED)
    start = int(datetime(2021, 1, 1, tzinfo=UTC).timestamp() * 1000)
    cutoff = int(datetime(2022, 1, 1, tzinfo=UTC).timestamp() * 1000)
    frequency = Counter()
    histories = {}
    with gzip.open(directory / ratings, "rt", encoding="utf-8", newline="") as handle:
        rows = csv.reader(handle)
        next(rows)
        for reader, group in groupby(rows, key=lambda r: r[0]):
            records = []
            prior = 0
            for _, key, rating, stamp in group:
                when = int(stamp)
                if start <= when < cutoff:
                    frequency[key] += 1
                if reader not in previous:
                    records.append((when, key, int(float(rating))))
                    prior += when < cutoff
            if prior >= 25 and len(records) - prior >= TARGETS:
                histories[reader] = sorted(records)
    wanted = set(frequency)
    wanted.update(k for events in histories.values() for t, k, _ in events if t < cutoff)
    catalog = _amazon_catalog(directory / metadata, wanted)
    population = [k for k in frequency.elements() if k in catalog]
    rng = random.Random(2612)
    samples, pools = [], []
    for reader in sorted(histories, key=reader_key):
        distinct = _distinct_works(histories[reader], catalog)
        early = [r for r in distinct if r[0] < cutoff]
        later = [r for r in distinct if r[0] >= cutoff and r[1] in frequency][:TARGETS]
        if len(early) >= 25 and len(later) == TARGETS:
            target = sorted(later, key=lambda event: reader_key(event[1]))
            # Exclude all known titles even though only the latest 25
            # ratings contribute to the score. No future frequency enters
            # the distribution of unjudged alternatives.
            pools.append(_mixed_pool(early, target, catalog, population, rng, extra=pool_size - TARGETS))
            samples.append((early[-25:], target))
            if len(samples) == limit:
                break
    return samples, pools, catalog


def catalog_proxy(directory, samples):
    """Simulate an aggregate available before a reader's first held-out day.

    The pinned CSV groups each reader contiguously. Only readers ineligible
    for *all* evaluation groups contribute votes. Never use the all-time
    average in the metadata file, which includes future and target reviews.
    """
    # Discovery alternatives are drawn from the same set, but a different
    # reader can have a different cutoff for the very same work.
    wanted = {key for _, target in samples for _, key, _ in target}
    votes = defaultdict(list)
    with gzip.open(directory / "Books.csv.gz", "rt", encoding="utf-8", newline="") as handle:
        rows = csv.reader(handle)
        next(rows)
        for _, group in groupby(rows, key=lambda r: r[0]):
            records = list(group)
            if len(records) >= AMAZON_MIN_REVIEWS:
                continue
            for _, key, rating, stamp in records:
                if key in wanted:
                    votes[key].append((int(stamp) // DAY_MS, int(float(rating))))
    prefixes = {}
    for key, events in votes.items():
        if len(events) < 5:
            continue
        events.sort()
        days, stars = zip(*events)
        prefixes[key] = (days, np.cumsum(stars))

    def lookup(key, day):
        if key not in prefixes:
            return None
        days, totals = prefixes[key]
        count = bisect_left(days, day)
        if count == 0:
            return None
        pair = parse_catalog_rating(float(totals[count - 1]) / count, count)
        return (round(pair[0], 4), pair[1]) if pair else None

    return lookup


def _simulate_ratings(proxy, target, keys, candidates, ranked):
    """Apply the 4.4-centered scale to earlier Amazon votes, without an Apple lookup."""
    cutoff = min(stamp for stamp, _, _ in target) // DAY_MS
    simulated = []
    hits = 0
    for key, candidate, score in zip(keys, candidates, ranked, strict=True):
        pair = proxy(key, cutoff)
        if pair is None or (score.get("book_reference") or {}).get("match") == "work":
            simulated.append(candidate)
            continue
        hits += 1
        simulated.append({**candidate, "catalog_rating": {
            "provider": "apple_books", "average": pair[0], "count": pair[1],
        }})
    return simulated, hits


def _proxy_report(observations, bootstrap, hits):
    return {
        "source": "earlier Amazon reviews from ineligible readers",
        "eligible_targets": hits,
        "metrics": summarize(observations, bootstrap, ("combined", "with_proxy")),
    }


def _distinct_works(history, catalog, first=None):
    matcher = BookRowIdentityMatcher()
    distinct = []
    for event in history:
        item = catalog.get(event[1])
        if not item or matcher.matches(item):
            continue
        matcher.add(item)
        distinct.append(event)
        if len(distinct) == first:
            break
    return distinct


def _window(distinct, size, since):
    count = size + TARGETS
    if len(distinct) < count:
        return None
    window = distinct[:count] if since is None else distinct[-count:]
    start = window[size][0]
    if since is not None and (start is None or start < since):
        return None
    if start is not None and window[size - 1][0] // DAY_MS == start // DAY_MS:
        return None
    # Tie order must reveal neither the held-out sequence nor popularity.
    return window[:size], sorted(window[size:], key=lambda event: reader_key(event[1]))


def cases(histories, catalog, size, limit, since=None):
    """Resolve editions before splitting. Never split a UTC day across history and targets."""
    count = 0
    for history in histories:
        if len(history) < size + TARGETS:
            continue
        distinct = _distinct_works(history, catalog, size + TARGETS if since is None else None)
        sample = _window(distinct, size, since)
        if sample is None:
            continue
        yield sample
        count += 1
        if count == limit:
            break


def audit_cases(histories, catalog, limit, since, previous_limit):
    """Withhold everyone used by any history size of the main study."""
    taken = Counter()
    count = 0
    for history in histories:
        distinct = _distinct_works(history, catalog, 100 + TARGETS if since is None else None)
        used = False
        for size in (1, 5, 25, 100):
            if taken[size] < previous_limit and _window(distinct, size, since) is not None:
                taken[size] += 1
                used = True
        if used:
            continue
        sample = _window(distinct, 25, since)
        if sample is not None:
            yield sample
            count += 1
            if count == limit:
                break


def _vectors(catalog, keys, *, query, model):
    """Embed only the text a serving call would receive. History subjects stay separate."""
    unique = sorted(set(keys))
    output = {}
    for start in range(0, len(unique), 512):
        batch = unique[start:start + 512]
        texts = [
            document(catalog[key] if query else {
                "title": catalog[key]["title"], "author": catalog[key]["author"], "rating": None,
            }) for key in batch
        ]
        if isinstance(model, LocalHashingEmbedder):
            vectors = model._embed_numpy_sync(texts)
        elif model == "qwen":
            from evaluate_embedding_representations import QWEN_DIGEST, QWEN_MODEL, ollama_vectors

            vectors, runtime = asyncio.run(ollama_vectors(texts, model=QWEN_MODEL, expected_digest=QWEN_DIGEST))
            if runtime["digest"] != QWEN_DIGEST:
                raise ValueError("Qwen model changed during evaluation")
        else:
            vectors = model.embed(texts, batch_size=64)
        output.update(zip(batch, vectors, strict=True))
    return output


def _rows(history, target, catalog, use_subjects):
    rated = []
    for i, (stamp, key, rating) in enumerate(history, 1):
        item = catalog[key]
        rated.append({
            "id": i, "title": item["title"], "author": item["author"],
            "rating": rating, "catalog_subjects": item["genres"] if use_subjects else [],
            "read_at": datetime.fromtimestamp(stamp / 1000, UTC).date().isoformat() if stamp else None,
        })
    candidates = []
    for i, (_, key, _) in enumerate(target, 1):
        item = catalog[key]
        candidates.append({
            "id": i, "title": item["title"], "author": item["author"],
            "genres": item["genres"], "description": item["description"],
            "series_name": derive_series_metadata(item["title"]).series_name,
            "catalog_confidence": 1.0, "status": "recommended",
        })
    return rated, candidates


def ordering_metrics(labels, ranked, vectors, unfamiliar, unsupported):
    scores = np.array([row["score"] for row in ranked])
    ordered = sorted(ranked, key=lambda r: -r["score"])
    slate, _ = diversify_discovery_slate(ordered, vectors)
    weights = 1 / np.log2(np.arange(2, TOP + 2))
    gain = 2.0 ** labels - 1
    ideal = np.sort(gain)[::-1][:TOP] @ weights
    metrics = {
        "auc_4plus": _auc(labels >= 4, scores),
        "auc_avoid_1_2": _auc(labels > 2, scores),
        "auc_5": _auc(labels == 5, scores),
        "auc_4plus_new_author": _auc(labels[unfamiliar] >= 4, scores[unfamiliar]),
        "auc_4plus_no_reference": _auc(labels[unsupported] >= 4, scores[unsupported]),
    }
    for prefix, result in (("raw", ordered), ("slate", slate)):
        first = [r["id"] - 1 for r in result[:TOP]]
        metrics.update({
            f"{prefix}_ndcg8": (gain[first] @ weights) / ideal,
            f"{prefix}_4plus_at8": np.mean(labels[first] >= 4),
            f"{prefix}_5_at8": np.mean(labels[first] == 5),
            f"{prefix}_1_2_at8": np.mean(labels[first] <= 2),
        })
    return metrics


def summarize(rows, bootstrap, arms=("v4", "local", "combined"), *, block_size=1):
    """Macro-average per reader, pairing arms before sampling whole readers or equal blocks."""
    if block_size < 1 or len(rows) % block_size:
        raise ValueError("Expected complete reader blocks")
    rng = np.random.default_rng(2612)
    result = {}
    for metric in rows[0][arms[0]]:
        values = np.array([
            [row[name][metric] for name in arms] for row in rows
        ], dtype=np.float64)
        values = values[np.isfinite(values).all(axis=1)]
        if not len(values):
            result[metric] = {"readers": 0}
            continue
        data = dict(zip(arms, values.mean(axis=0), strict=True))
        data["readers"] = len(values)
        for compare, base in enumerate(arms[:-1]):
            delta = values[:, -1] - values[:, compare]
            stats = {
                "delta": delta.mean(), "increased": int((delta > 0).sum()),
                "decreased": int((delta < 0).sum()),
            }
            if bootstrap:
                if block_size > 1:
                    if len(delta) != len(rows):
                        raise ValueError("Cannot drop observations from reader blocks")
                    delta = delta.reshape(-1, block_size).mean(axis=1)
                draws = np.concatenate([
                    rng.choice(delta, size=(min(128, bootstrap - i), len(delta))).mean(axis=1)
                    for i in range(0, bootstrap, 128)
                ])
                stats["ci95"] = np.quantile(draws, [0.025, 0.975]).tolist()
            data[f"vs_{base}"] = stats
        result[metric] = data
    return result


def retrieval_metrics(picks, outcomes, seen_authors):
    """Count only observed hits. A missing review carries no preference label."""
    positions = []
    new_author_hits = low_hits = 0
    for rank, pick in enumerate(picks, start=1):
        rating = outcomes.get(book_identity(pick["title"], pick["author"]))
        if rating is None:
            continue
        if rating >= 4:
            positions.append(rank)
            if not (book_row_author_identity_keys_readonly(pick) & seen_authors):
                new_author_hits += 1
        if rating <= 2:
            low_hits += 1
    return {
        "hits_4plus": len(positions), "hits_1_2": low_hits,
        "hits_4plus_new_author": new_author_hits, "any_4plus": int(bool(positions)),
        "reciprocal_rank_4plus": 1.0 / positions[0] if positions else 0.0,
        "list_size": len(picks),
    }


def full_ease(directory):
    """Fit the uncompressed comparator in memory using exactly the production training split."""
    from scipy.sparse import csr_matrix
    from build_book_reference import approval_weights, ease_rows, reference_data

    reference = load_book_reference()
    records, votes = reference_data(directory)
    if reference is None or [row[2] for row in records] != [book.identity for book in reference.books]:
        raise ValueError("The training catalog must match the bundled reference")
    _, readers = np.unique(votes[:, 0], return_inverse=True)
    interactions = csr_matrix(
        (approval_weights(votes[:, 2]), (readers, votes[:, 1] - 1)),
        shape=(int(readers.max()) + 1, len(records)), dtype=np.float32,
    )
    coefficients = np.empty((len(records), len(records)), dtype=np.float32)
    for i, weights in enumerate(ease_rows(interactions)):
        coefficients[i] = weights
    return coefficients


def ease_scores(profile, reference, coefficients):
    """Use known works only. Fall back to popularity when there is no input."""
    from build_book_reference import approval_weights

    weights = approval_weights(profile.rating_values)
    rows, values = [], []
    for identity, weight in zip(profile.history_identities, weights, strict=True):
        if weight and identity in reference.works:
            rows.append(reference.works[identity])
            values.append(weight)
    return np.asarray(values) @ coefficients[rows] if rows else reference.counts


def retrieve(samples, catalog, use_subjects, bootstrap, ease=None):
    """Search the whole reference without revealing which works were rated later."""
    reference = load_book_reference()
    if not samples or reference is None:
        raise ValueError("Retrieval requires eligible readers and the pinned public reference")
    observations = []
    coverage = Counter(total=0, in_reference=0, liked=0, liked_in_reference=0, readers_with_liked_match=0)
    baseline = "popular" if ease is None else "ease"
    exposures = {baseline: Counter(), "personal": Counter()}
    for history, target in samples:
        rated, _ = _rows(history, [], catalog, use_subjects)
        profile = prepare_read_profile(rated, [(0.0,)] * len(rated), retain_full_rows=False)
        known = preview_matcher(rated)
        disliked = {
            author for author, indices in profile.author_history_indices.items()
            if all(profile.rating_values[i] <= 2.5 for i in indices)
        }

        def eligible(item):
            return not known(item) and not (book_row_author_identity_keys_readonly(item) & disliked)

        scores = reference.counts if ease is None else ease_scores(profile, reference, ease)
        choices = {
            baseline: select_books(reference, scores, eligible=eligible, limit=PICK_LIMIT),
            "personal": suggest_books(profile, reference, eligible=eligible, limit=PICK_LIMIT),
        }
        for name, picks in choices.items():
            exposures[name].update(book_identity(p["title"], p["author"]) for p in picks)
        outcomes = {
            book_identity(catalog[key]["title"], catalog[key]["author"]): rating
            for _, key, rating in target
        }
        # A fixed backlist has limited reach on newer catalogs. Report this
        # ceiling before eligibility filters, without conditioning who counts
        # in the comparison on the presence of a future hit.
        matched = outcomes.keys() & reference.works.keys()
        matched_likes = sum(outcomes[key] >= 4 for key in matched)
        coverage.update(
            total=len(outcomes), in_reference=len(matched),
            liked=sum(rating >= 4 for rating in outcomes.values()), liked_in_reference=matched_likes,
            readers_with_liked_match=int(matched_likes > 0),
        )
        observations.append({
            name: retrieval_metrics(picks, outcomes, profile.author_history_indices.keys())
            for name, picks in choices.items()
        })
    # Retain abstentions in the headline result. For small histories also
    # report the paired comparison when the reader had usable favorites.
    supported = [r for r in observations if r["personal"]["list_size"]]
    return {
        "readers": len(samples), "catalog": len(reference.books), "limit": PICK_LIMIT,
        "target_coverage": dict(coverage),
        "metrics": summarize(observations, bootstrap, (baseline, "personal")),
        "readers_with_picks": len(supported),
        "when_supported": summarize(supported, bootstrap, (baseline, "personal")) if supported else {},
        "exposure": {
            name: {
                "distinct_works": len(counts),
                "share_from_top20": (
                    sum(n for _, n in counts.most_common(20)) / counts.total() if counts else None
                ),
            } for name, counts in exposures.items()
        },
    }


class InsufficientPool(ValueError):
    """There were not enough distinct works after identity exclusions."""


def _mixed_pool(history, target, catalog, population, rng, extra=DEFAULT_POOL - TARGETS):
    """Add distinct, unjudged works sampled at their observed frequency."""
    if extra < 1:
        raise ValueError("A mixed pool needs at least one unjudged book")
    matcher = BookRowIdentityMatcher()
    for _, key, _ in (*history, *target):
        matcher.add(catalog[key])
    keys = [key for _, key, _ in target]
    # Usually only a small sample is needed. Exhaust small or repetitive
    # pools before deciding there are too few distinct candidates.
    remaining = population
    while remaining:
        draw = rng.sample(remaining, min(len(remaining), extra * 4))
        for key in draw:
            if not matcher.matches(catalog[key]):
                keys.append(key)
                matcher.add(catalog[key])
                if len(keys) == len(target) + extra:
                    # Break ties independently of which books are observed.
                    return sorted(keys, key=reader_key)
        tried = set(draw)
        remaining = [k for k in remaining if k not in tried]
    raise InsufficientPool("Too few distinct works for the mixed pool. Reduce --pool-size or increase --readers.")


def _history_groups(rated):
    """Two independent groupings, determined only by the 25 supplied ratings."""
    likes = sum(book["rating"] >= 4 for book in rated)
    authors = {book_canonical_author_key(book["author"]) for book in rated}
    return (
        "likes_0_12" if likes <= 12 else "likes_13_22" if likes <= 22 else "likes_23_25",
        "authors_1_17" if len(authors) <= 17 else "authors_18_25",
    )


def _shuffle_ratings(rated, rng):
    labels = [book["rating"] for book in rated]
    rng.shuffle(labels)
    return [{**book, "rating": rating} for book, rating in zip(rated, labels, strict=True)]


def mixed_ranking(
    samples, catalog, model, use_subjects, bootstrap, seed_count=None, proxy=None, *,
    audit=False, semantic_interests=True, compare_initial=False, long_history=False, pools=None,
    pool_size=DEFAULT_POOL,
):
    """Compare Discover or Find similar in a wider pool of unjudged alternatives."""
    reference = load_book_reference()
    if not samples or reference is None:
        raise ValueError("Mixed ranking requires eligible readers and the book reference")
    library = load_open_catalog() if seed_count else None
    if pools is not None and (len(pools) != len(samples) or any(len(p) != pool_size for p in pools)):
        raise ValueError("Expected one complete candidate pool per reader")
    population = [key for _, target in samples for _, key, _ in target]
    query_keys = set(population) if pools is None else {key for pool in pools for key in pool}
    vectors = _vectors(catalog, query_keys, query=True, model=model)
    reads = _vectors(
        catalog, {k for history, _ in samples for _, k, _ in history}, query=False, model=model,
    )
    rng = random.Random(2612)
    shuffle = random.Random(8181)
    cohorts = defaultdict(list)
    observations = []
    proxy_matches = 0

    def reader_profile(rated, events):
        return prepare_read_profile(
            rated, [reads[k] for _, k, _ in events], exact_words=isinstance(model, LocalHashingEmbedder),
            semantic_interests=semantic_interests and not isinstance(model, LocalHashingEmbedder),
        )

    for i, (history, target) in enumerate(samples):
        if seed_count:
            favorites = [event for event in history if event[2] >= 4][-seed_count:]
            if len(favorites) < seed_count:
                continue
            seeds, _ = _rows(favorites, [], catalog, use_subjects)
            anchor = np.stack([reads[k] for _, k, _ in favorites]).mean(axis=0)
            if not np.any(anchor):
                continue
        keys = (
            _mixed_pool(history, target, catalog, population, rng, extra=pool_size - TARGETS)
            if pools is None else pools[i]
        )
        rated, candidates = _rows(history, [(None, k, None) for k in keys], catalog, use_subjects)
        profile = reader_profile(rated, history)
        query_vectors = np.stack([vectors[k] for k in keys])
        old = rank_candidates_with_profile(
            profile, candidates, query_vectors, publication_era=False, rating_preferences=False,
        )
        current = rank_candidates_with_profile(
            profile, candidates, query_vectors, publication_era=False, book_reference=reference,
        )
        seen = set().union(*(book_row_author_identity_keys_readonly(catalog[k]) for _, k, _ in history))
        outcomes = {
            book_identity(catalog[k]["title"], catalog[k]["author"]): rating
            for _, k, rating in target
        }
        positions = [keys.index(k) for _, k, _ in target]
        liked = np.array([rating >= 4 for _, _, rating in target])
        result = {}
        if not seed_count:
            vector_map = dict(enumerate(query_vectors, 1))
            comparisons = {"v4": old, "combined": current}
            if compare_initial:
                comparisons["initial"] = rank_candidates_with_profile(
                    replace(profile, semantic_interests=False), candidates, query_vectors,
                    publication_era=False, book_reference=reference,
                )
            if long_history:
                # Keep the same alternatives, author novelty definition and
                # known-book exclusions. Vary only the scorer's memory.
                comparisons["recent25"] = rank_candidates_with_profile(
                    reader_profile(rated[-25:], history[-25:]), candidates, query_vectors,
                    publication_era=False, book_reference=reference,
                )
                author_keys = ReadIdentityIndex.from_reads(rated).read_author_keys
                unfamiliar = {
                    item["id"] for item in candidates
                    if _matches_recommendation_filter(
                        item, author_familiarity="new_authors", read_author_keys=author_keys,
                    )
                }
            if audit:
                # Keep the exact same books, dates, subjects, rating distribution,
                # community evidence and alternatives. Break only the link between
                # a reader's books and the ratings they assigned to those books.
                shuffled = reader_profile(_shuffle_ratings(rated, shuffle), history)
                comparisons["shuffled"] = rank_candidates_with_profile(
                    shuffled, candidates, query_vectors, publication_era=False, book_reference=reference,
                )
            if proxy is not None:
                simulated, hits = _simulate_ratings(proxy, target, keys, candidates, current)
                proxy_matches += hits
                comparisons["with_proxy"] = rank_candidates_with_profile(
                    profile, simulated, query_vectors, publication_era=False, book_reference=reference,
                )
            for name, ranked in comparisons.items():
                ordered = sorted(ranked, key=lambda r: -r["score"])
                slate, _ = diversify_discovery_slate(ordered, vector_map)
                result[name] = retrieval_metrics(slate[:TOP], outcomes, seen)
                result[name]["auc_4plus_rated_only"] = _auc(
                    liked, np.array([ranked[p]["score"] for p in positions]),
                )
                if long_history:
                    filtered, _ = diversify_discovery_slate(
                        [item for item in ordered if item["id"] in unfamiliar], vector_map,
                    )
                    metrics = retrieval_metrics(filtered[:TOP], outcomes, seen)
                    for key in ("hits_4plus", "hits_1_2", "list_size"):
                        result[name][f"new_authors_filter_{key}"] = metrics[key]
            observations.append(result)
            if audit:
                for cohort in _history_groups(rated):
                    cohorts[cohort].append(result)
            continue
        raw = local_similarities(seeds, candidates, reference, catalog=library)
        # Use each version's serving score as its secondary sort key. The
        # old centroid length is constant across the entire query.
        arms = {
            "cosine": (query_vectors @ anchor, old),
            "unadjusted": (raw, current),
            "combined": (adjust_for_fit(raw, current), current),
        }
        for name, (similarities, scores) in arms.items():
            # Preserve ties on both keys when measuring AUC on rated books.
            order_keys = np.column_stack((similarities, [r["score"] for r in scores]))
            _, ranks = np.unique(order_keys, axis=0, return_inverse=True)
            # Keep omitted books tied below all matches for judged AUC, with
            # no fallback to Discover for an empty exact-word result.
            if name != "cosine":
                ranks[similarities <= 0] = -1
            order = sorted(
                np.flatnonzero(ranks >= 0),
                key=lambda i: (ranks[i], candidates[i]["id"]),
                reverse=True,
            )
            picks = [candidates[i] for i in order[:TOP]]
            result[name] = retrieval_metrics(picks, outcomes, seen)
            result[name]["auc_4plus_rated_only"] = _auc(liked, ranks[positions])
        observations.append(result)
    if not observations:
        raise ValueError("No readers with enough liked works")
    if seed_count:
        arms = ("cosine", "unadjusted", "combined")
    elif audit:
        arms = ("v4", "shuffled", "combined")
    elif compare_initial:
        arms = ("v4", "initial", "combined")
    elif long_history:
        arms = ("v4", "recent25", "combined")
    else:
        arms = ("v4", "combined")
    group = {
        "readers": len(observations), "seeds": seed_count, "limit": TOP, "pool": pool_size,
        "metrics": summarize(observations, bootstrap, arms),
    }
    if audit:
        group["cohorts"] = {
            name: {"readers": len(rows), "metrics": summarize(rows, bootstrap, arms)}
            for name, rows in sorted(cohorts.items())
        }
    if proxy is not None:
        group["catalog_proxy"] = _proxy_report(observations, bootstrap, proxy_matches)
    return group


def evaluate(
    samples, catalog, model, use_subjects, bootstrap, proxy=None, *,
    semantic_interests=True, compare_initial=False,
):
    if not samples:
        raise ValueError("No eligible readers at this cutoff")
    reference = load_book_reference()
    if reference is None:
        raise ValueError("Evaluation requires the pinned public reference")
    history_vectors = _vectors(
        catalog, {k for history, _ in samples for _, k, _ in history}, query=False, model=model
    )
    target_vectors = _vectors(
        catalog, {k for _, target in samples for _, k, _ in target}, query=True, model=model
    )
    observations = []
    coverage = Counter()
    proxy_matches = 0
    prior = ReaderProjection.from_history(reference, (), np.empty(0))
    arms = ("v4", "local", "public", "initial", "combined") if compare_initial else ("v4", "local", "public", "combined")
    for history, target in samples:
        rated, candidates = _rows(history, target, catalog, use_subjects)
        profile = prepare_read_profile(
            rated, [history_vectors[key] for _, key, _ in history],
            exact_words=isinstance(model, LocalHashingEmbedder),
            semantic_interests=semantic_interests and not isinstance(model, LocalHashingEmbedder),
        )
        if profile.size != len(rated):
            raise ValueError("Unexpected duplicate history work")
        vectors = {i: target_vectors[k] for i, (_, k, _) in enumerate(target, 1)}
        unfamiliar = np.array([
            not (book_row_author_identity_keys_readonly(c) & profile.author_history_indices.keys())
            for c in candidates
        ])
        results = {
            name: rank_candidates_with_profile(
                profile, candidates, vectors, publication_era=False, rating_preferences=name != "v4",
                book_reference=reference if name == "combined" else None,
            )
            for name in ("v4", "local", "combined")
        }
        if compare_initial:
            results["initial"] = rank_candidates_with_profile(
                replace(profile, semantic_interests=False), candidates, vectors,
                publication_era=False, book_reference=reference,
            )
        # How much does the private history add beyond public offsets alone?
        # The study has a verified title and primary author for every item.
        results["public"] = []
        for candidate in candidates:
            signal = prior.signal(candidate, ())
            points = signal["points"] if signal else 0.0
            if signal and signal["match"] == "author":
                points *= _metadata_confidence(candidate)
            results["public"].append({**candidate, "score": round(50 + points, 1)})
        matches = [(c.get("book_reference") or {}).get("match", "none") for c in results["combined"]]
        coverage.update(matches)
        if proxy is not None:
            simulated, hits = _simulate_ratings(
                proxy, target, [key for _, key, _ in target], candidates, results["combined"],
            )
            proxy_matches += hits
            results["with_proxy"] = rank_candidates_with_profile(
                profile, simulated, vectors, publication_era=False, book_reference=reference,
            )
        labels = np.array([rating for _, _, rating in target])
        observations.append({
            name: ordering_metrics(labels, ranked, vectors, unfamiliar, np.array(matches) == "none")
            for name, ranked in results.items()
        })
    group = {
        "readers": len(samples), "matches": dict(coverage),
        "metrics": summarize(observations, bootstrap, arms),
    }
    if proxy is not None:
        group["catalog_proxy"] = _proxy_report(observations, bootstrap, proxy_matches)
    return group


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    loaders = {"goodbooks": goodbooks, "amazon": amazon, "bookcrossing": bookcrossing}
    parser.add_argument("dataset", choices=[*loaders, "kindle"])
    parser.add_argument("directory", type=Path)
    parser.add_argument("--phase", choices=["development", "validation", "test"], default="development")
    parser.add_argument("--history", type=int, nargs="+", default=[5, 25, 100])
    parser.add_argument("--readers", type=int, default=1000)
    parser.add_argument("--bootstrap", type=int, default=2000)
    parser.add_argument("--no-read-subjects", action="store_true")
    tasks = parser.add_mutually_exclusive_group()
    tasks.add_argument("--retrieval", action="store_true", help="Compare full backlist retrieval")
    parser.add_argument("--compare-ease", action="store_true", help="Use full EASE instead of popularity")
    tasks.add_argument("--discovery", action="store_true", help="Mix rated and unjudged books in Discover")
    tasks.add_argument("--similar", type=int, metavar="N", help="Test local Find similar from N past favorites")
    tasks.add_argument("--reader-audit", action="store_true", help="Audit shuffled ratings on separate test readers")
    parser.add_argument(
        "--pool-size", type=int,
        help=f"Books per reader for discovery, similarity or audit, including {TARGETS} rated (default {DEFAULT_POOL})",
    )
    parser.add_argument(
        "--confirmation", action="store_true",
        help="Test on remaining Goodbooks readers or readers unique to the unfiltered Amazon study",
    )
    parser.add_argument(
        "--long-history", action="store_true",
        help="Use later Amazon targets and compare at least 250 rated works against the most recent 25",
    )
    parser.add_argument("--catalog-proxy", action="store_true", help="Simulate dated aggregates on Amazon")
    parser.add_argument(
        "--no-semantic-interests", action="store_true",
        help="Reproduce the initial embedding comparison without signed interest signals",
    )
    providers = parser.add_mutually_exclusive_group()
    providers.add_argument("--bge-cache", type=Path, help="Use a local FastEmbed BGE-small cache, offline")
    providers.add_argument("--qwen", action="store_true", help="Use the pinned Qwen 4B model on local Ollama")
    parser.add_argument("--since-year", type=int, help="Amazon only, use the last 24 eligible reviews from this year onward")
    args = parser.parse_args()
    if args.readers < 1 or args.bootstrap < 0 or min(args.history) < 1:
        parser.error("Invalid reader, history or bootstrap count")
    if args.pool_size is None:
        args.pool_size = DEFAULT_POOL
    elif args.pool_size <= TARGETS or not (args.discovery or args.similar or args.reader_audit):
        parser.error(f"--pool-size must exceed {TARGETS} and requires --discovery, --similar or --reader-audit")
    if args.dataset == "bookcrossing":
        if args.phase != "test":
            parser.error("Book-Crossing requires --phase test")
        args.no_read_subjects = True
    if args.dataset == "kindle" and (
        args.phase != "test" or args.history != [25] or args.confirmation or args.since_year is not None
    ):
        parser.error("Kindle requires --phase test --history 25 with its fixed January 2022 cutoff")
    if args.no_semantic_interests and not (args.bge_cache or args.qwen):
        parser.error("--no-semantic-interests requires --bge-cache or --qwen")
    if args.no_semantic_interests and args.confirmation:
        parser.error("--confirmation already includes the initial embedding policy")
    if args.retrieval and (args.bge_cache or args.qwen):
        parser.error("--retrieval does not use an embedding model")
    if args.compare_ease and (args.dataset != "goodbooks" or not args.retrieval):
        parser.error("--compare-ease requires goodbooks and --retrieval")
    if args.reader_audit and (
        args.phase != "test" or args.history != [25] or args.catalog_proxy
        or (args.dataset == "amazon" and args.since_year != 2018)
    ):
        parser.error("--reader-audit requires --phase test --history 25, no proxy and --since-year 2018 on Amazon")
    if args.confirmation and (
        args.phase != "test" or args.history != [25] or args.dataset == "bookcrossing"
        or args.catalog_proxy or args.retrieval or args.similar is not None or args.reader_audit
        or (args.dataset == "amazon" and args.since_year != 2018)
    ):
        parser.error("--confirmation requires ranking or discovery at --phase test --history 25, "
                     "no proxy and --since-year 2018 on Amazon")
    if args.catalog_proxy and (args.dataset != "amazon" or args.similar is not None or args.retrieval):
        parser.error("--catalog-proxy requires Amazon ranking or discovery")
    if args.long_history and (
        args.dataset != "amazon" or args.phase != "test" or min(args.history) < 250 or not args.discovery
        or args.since_year != 2018 or args.catalog_proxy or args.confirmation
    ):
        parser.error("--long-history requires Amazon --phase test --discovery --history 250 or more, "
                     "--since-year 2018, no proxy or confirmation")
    if args.similar is not None and (args.bge_cache or args.qwen or not 1 <= args.similar <= min(args.history)):
        parser.error("--similar requires local word matching and 1 to --history seeds")
    since = None
    if args.since_year is not None:
        if args.dataset != "amazon" or not 1970 <= args.since_year <= 2023:
            parser.error("--since-year requires Amazon and a year in 1970 through 2023")
        since = int(datetime(args.since_year, 1, 1, tzinfo=UTC).timestamp() * 1000)
    if args.qwen:
        from evaluate_embedding_representations import QWEN_DIGEST, QWEN_MODEL

        model = "qwen"
        embedding = QWEN_MODEL
    elif args.bge_cache is None:
        model = LocalHashingEmbedder()
        embedding = model.model
    else:
        from fastembed import TextEmbedding
        embedding = "bge-small-en-v1.5"
        model = TextEmbedding(
            model_name="BAAI/bge-small-en-v1.5", cache_dir=str(args.bge_cache),
            local_files_only=True, threads=2,
        )
    pools = None
    if args.dataset == "kindle":
        kindle_samples, pools, catalog = kindle(args.directory, args.readers, pool_size=args.pool_size)
    elif args.confirmation and args.dataset == "amazon":
        histories, catalog = amazon(args.directory, args.phase, confirmation=True)
    elif args.long_history:
        histories, catalog = amazon(args.directory, args.phase, long_history=True)
    else:
        histories, catalog = loaders[args.dataset](args.directory, args.phase)
    result = {
        "dataset": args.dataset, "phase": args.phase, "since_year": args.since_year,
        "embedding": None if args.retrieval else embedding,
        "task": (
            "retrieval" if args.retrieval else "similar" if args.similar
            else "discovery" if args.discovery else "reader_audit" if args.reader_audit else "ranking"
        ),
        "history_subjects": not args.no_read_subjects, "bootstrap": args.bootstrap,
        "book_reference_sha256": REFERENCE_SHA256, "targets_per_reader": TARGETS, "groups": {},
    }
    if (args.qwen or args.bge_cache) and not args.no_semantic_interests:
        result["semantic_interests"] = True
    if args.qwen:
        result["embedding_digest"] = QWEN_DIGEST
    if args.confirmation:
        result["confirmation"] = True
    if args.long_history:
        result["long_history"] = True
    if args.dataset == "kindle":
        result["inventory_year"] = 2021
        result["target_start"] = "2022-01-01"
    compare_initial = args.confirmation and bool(args.qwen or args.bge_cache)
    with threadpool_limits(limits=1):
        ease = full_ease(args.directory) if args.compare_ease else None
        if args.dataset == "kindle":
            groups = {25: kindle_samples}
        elif args.confirmation and args.dataset == "goodbooks":
            # The earlier shuffled-ratings check used the first 2,000
            # eligible readers left after excluding all four main groups.
            remaining = audit_cases(histories, catalog, 2000 + args.readers, since, 3000)
            groups = {25: list(remaining)[2000:]}
        elif args.reader_audit and args.dataset != "bookcrossing":
            previous_limit = 3000 if args.dataset == "goodbooks" else 2500
            groups = {25: list(audit_cases(histories, catalog, args.readers, since, previous_limit))}
        else:
            groups = {
                size: list(cases(histories, catalog, size, args.readers, since)) for size in args.history
            }
        proxy = (
            catalog_proxy(args.directory, (sample for group in groups.values() for sample in group))
            if args.catalog_proxy else None
        )
        for size, samples in groups.items():
            if args.retrieval:
                group = retrieve(samples, catalog, not args.no_read_subjects, args.bootstrap, ease)
            elif args.similar or args.discovery or args.reader_audit:
                group = mixed_ranking(
                    samples, catalog, model, not args.no_read_subjects, args.bootstrap, args.similar, proxy,
                    audit=args.reader_audit, semantic_interests=not args.no_semantic_interests,
                    compare_initial=compare_initial, long_history=args.long_history, pools=pools,
                    pool_size=args.pool_size,
                )
            else:
                group = evaluate(
                    samples, catalog, model, not args.no_read_subjects, args.bootstrap, proxy,
                    semantic_interests=not args.no_semantic_interests,
                    compare_initial=compare_initial,
                )
            result["groups"][size] = group
            print(f"Scored {group['readers']} readers at history {size}", file=sys.stderr)
    print(json.dumps(result, allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
