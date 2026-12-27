"""Paired v5 and v6 evaluation on fixed pools of public review histories."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from dataclasses import replace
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
from afterword_engine.identity import BookRowIdentityMatcher, book_identity, book_row_author_identity_keys_readonly
from afterword_engine.interest_coverage import rerank_interest_coverage, rerank_vector_interest_coverage
from afterword_engine.open_catalog import CATALOG_SHA256, SUBJECTS_SHA256, catalog_key, load_open_catalog
from afterword_engine.ranking import LOCAL_CONFIDENCE_MIN_RATINGS, rank_candidates_with_profile
from afterword_engine.read_profile import prepare_read_profile
from afterword_engine.reader_model import MODEL_SHA256, load_reader_model
from afterword_engine.subjects import preference_subjects
from evaluate_historical_ratings import _auc
from evaluate_reader_ranking import _mixed_pool, _shuffle_ratings, _vectors, summarize
from goodbooks_data import TOPICS
from reader_model_data import LIGHT_BLOCK, PHASES, Trial, bookcrossing_trials, goodbooks_trials, light_trials, review_trials
from recent_reader_data import BLOCK as RECENT_BLOCK, recent_trials


def alternate_inventory(trials, catalog, inventory):
    """Stress tests that draw no alternatives from a held-out reader's future."""
    if inventory not in ("topics", "large"):
        raise ValueError("Unknown inventory")
    reference = load_book_reference()
    if reference is None:
        raise ValueError("Missing training inventory")
    by_label, by_author = defaultdict(list), defaultdict(list)
    population = []
    for key, book in catalog.items():
        for label in preference_subjects(book["genres"]):
            by_label[label].append(key)
        for author in book_row_author_identity_keys_readonly(book):
            by_author[author].append(key)
        if inventory == "large":
            index = reference.works.get(book_identity(book["title"], book["author"]))
            n = int(reference.counts[index]) if index is not None else 1
            population.extend([key] * n)
    rng = random.Random(902)
    results = []
    for sample in trials:
        if inventory == "topics":
            # Upweight related distractors using information available
            # before the targets. Keep a small general fallback.
            topics = Counter(
                label for _, k, stars in sample.history if stars >= 4
                for label in preference_subjects(catalog[k]["genres"])
            )
            population = list(catalog)
            for label, _ in topics.most_common(4):
                population.extend(by_label[label] * 4)
            authors = {a for _, k, _ in sample.history for a in book_row_author_identity_keys_readonly(catalog[k])}
            for author in sorted(authors):
                population.extend(by_author[author] * 20)
        size = 120 if inventory == "topics" else 1000
        pool = _mixed_pool(
            sample.history, sample.target, catalog, population, rng, extra=size - len(sample.target),
        )
        results.append(Trial(sample.history, sample.target, pool))
    return results


def _check_rows(rated, candidates):
    matcher = BookRowIdentityMatcher()
    for row in (*rated, *candidates):
        if matcher.matches(row):
            raise ValueError("Repeated book across the supplied history and pool")
        matcher.add(row)


def _measures(slate, ranked, ratings, new, outside):
    head = [r["id"] for r in slate[:8]]
    liked = [cid for cid in head if ratings.get(cid, 0) >= 4]
    judged = sum(cid in ratings for cid in head)
    low = sum(0 < ratings.get(cid, 0) <= 2 for cid in head)
    scores = {row["id"]: row["score"] for row in ranked}

    def auc(keys, threshold=4):
        return _auc(
            np.array([ratings[cid] >= threshold for cid in keys]),
            np.array([scores[cid] for cid in keys]),
        )

    return {
        "hits": len(liked),
        "five_star_hits": sum(ratings[cid] == 5 for cid in liked),
        "low": low,
        "judged": judged,
        "net_hits": len(liked) - low,
        "new_author_books": sum(cid in new for cid in head),
        "new_author_hits": sum(cid in new for cid in liked),
        "new_author_low": sum(cid in new and 0 < ratings.get(cid, 0) <= 2 for cid in head),
        "outside_hits": sum(cid in outside for cid in liked),
        "outside_books": sum(cid in outside for cid in head),
        "any_hit": int(bool(liked)),
        "first_hit": 1 / (head.index(liked[0]) + 1) if liked else 0,
        "auc": auc(ratings),
        "avoid_low_auc": auc(ratings, threshold=2.5),
        "five_star_auc": auc(ratings, threshold=5),
        "familiar_author_auc": auc(ratings.keys() - new),
        "new_author_auc": auc(ratings.keys() & new),
        "outside_auc": auc(ratings.keys() & outside),
    }


def judged_rates(records, bootstrap, arms, *, block_size=1):
    """Among all observed head ratings, how many were high or low?

    Include readers with zero observations in the paired reader bootstrap.
    A ratio is undefined if no selected reader contributes any judgments.
    """
    metrics = ("judged", "hits", "low")
    counts = np.array([
        [record[name][key] for name in arms for key in metrics] for record in records
    ], dtype=np.int64)
    if block_size > 1:
        counts = counts.reshape(-1, block_size, counts.shape[1]).sum(axis=1)
    totals = counts.sum(axis=0).reshape(len(arms), len(metrics))
    result = {"judged": {name: int(row[0]) for name, row in zip(arms, totals, strict=True)}}
    draws = np.empty((bootstrap, len(arms), len(metrics)), dtype=np.int64)
    rng = np.random.default_rng(2612)
    for i in range(bootstrap):
        weights = np.bincount(rng.integers(len(counts), size=len(counts)), minlength=len(counts))
        draws[i] = (weights @ counts).reshape(totals.shape)
    for column, key in enumerate(metrics[1:], 1):
        rates = {
            name: float(row[column] / row[0]) if row[0] else None
            for name, row in zip(arms, totals, strict=True)
        }
        for i, base in enumerate(arms[:-1]):
            if rates[base] is None or rates[arms[-1]] is None:
                continue
            difference = {"delta": rates[arms[-1]] - rates[base]}
            if bootstrap:
                paired = draws[(draws[:, i, 0] > 0) & (draws[:, -1, 0] > 0)]
                difference["draws"] = len(paired)
                if len(paired):
                    delta = paired[:, -1, column] / paired[:, -1, 0] - paired[:, i, column] / paired[:, i, 0]
                    difference["ci95"] = np.quantile(delta, (0.025, 0.975)).tolist()
            rates[f"vs_{base}"] = difference
        result[key] = rates
    return result


def masked_reference(reference, percent):
    """Mask exact lookups for the same works in history and pool, retaining author fallback."""
    if percent not in (25, 50, 75, 100):
        raise ValueError("Invalid reference coverage")
    if percent == 100:
        return reference
    return replace(reference, works={
        identity: index for identity, index in reference.works.items()
        if catalog_key(identity) % 100 < percent
    })


def _extended_summary(records, bootstrap, arms, block_size):
    """Paired intervals over whole blocks, including partially observed AUCs."""
    result = summarize(records, 0, arms)
    if not bootstrap:
        return result
    rng = np.random.default_rng(2612)
    for metric, stats in result.items():
        values = np.asarray([[row[name][metric] for name in arms] for row in records], dtype=float)
        valid = np.isfinite(values).all(axis=1)
        if not valid.any():
            continue
        for i, base in enumerate(arms[:-1]):
            delta = np.where(valid, values[:, -1] - values[:, i], 0).reshape(-1, block_size).sum(axis=1)
            counts = valid.reshape(-1, block_size).sum(axis=1)
            draws = []
            for start in range(0, bootstrap, 128):
                indices = rng.integers(len(counts), size=(min(128, bootstrap - start), len(counts)))
                denominator = counts[indices].sum(axis=1)
                numer = delta[indices].sum(axis=1)
                draws.extend((numer[denominator > 0] / denominator[denominator > 0]).tolist())
            stats[f"vs_{base}"]["draws"] = len(draws)
            if draws:
                stats[f"vs_{base}"]["ci95"] = np.quantile(draws, (0.025, 0.975)).tolist()
    return result


def matched_summary(trials, heads, bootstrap, block_size):
    """Contrast each reviewer's slate with every other history for the same books."""
    if block_size < 2 or not trials or len(trials) % block_size:
        raise ValueError("Expected complete matched groups")
    policies = ("v5", "v6")
    if any(len(heads[name]) != len(trials) for name in policies):
        raise ValueError("Missing matched slates")
    rows = []
    for offset in range(0, len(trials), block_size):
        group = trials[offset:offset + block_size]
        pool = group[0].pool
        if (
            len(pool) != block_size or len(set(pool)) != block_size
            or any(t.pool != pool or len(t.target) != 1 for t in group)
            or {t.target[0][1] for t in group} != set(pool)
        ):
            raise ValueError("Each candidate must be the single target of one reader in the shared pool")
        totals = {}
        for name in policies:
            slates = heads[name][offset:offset + block_size]
            if any(len(s) != 8 or len(set(s)) != 8 or not set(s) <= set(pool) for s in slates):
                raise ValueError("Matched slates must contain eight distinct pool items")
            totals[name] = Counter(k for slate in slates for k in slate)
        for index, trial in enumerate(group, offset):
            _, key, stars = trial.target[0]
            record = {}
            for name in policies:
                own = int(key in heads[name][index])
                other = (totals[name][key] - own) / (block_size - 1)
                for kind, weight in (("own", own), ("other", other), ("gain", own - other)):
                    record[f"{name}_{kind}"] = {
                        "judged": weight,
                        "hits": weight * (stars >= 4),
                        "low": weight * (stars <= 2),
                        "net_hits": weight * ((stars >= 4) - (stars <= 2)),
                    }
            rows.append(record)
    return {
        **{name: summarize(rows, bootstrap, (f"{name}_other", f"{name}_own"), block_size=block_size)
           for name in policies},
        "difference": summarize(rows, bootstrap, ("v5_gain", "v6_gain"), block_size=block_size),
    }


def compare(
    trials, catalog, reads, queries, *, local, bootstrap=2000, subjects=True,
    controls=False, cold=False, reference_percent=100, block_size=1, extended_judgments=False,
    matched=False, compare_v7=False, compare_v8=False,
):
    reference, model, metadata = load_book_reference(), load_reader_model(), load_open_catalog()
    if not trials or reference is None or model is None or metadata is None or metadata.library is None:
        raise ValueError("Trials and all pinned public references are required")
    if block_size < 1 or len(trials) % block_size:
        raise ValueError("Expected complete reader blocks")
    if cold and reference_percent != 100:
        raise ValueError("A cold trial cannot also mask part of the reference")
    reference = masked_reference(reference, reference_percent)
    no_lists = replace(metadata, links=metadata.links[:, :0])
    no_library = replace(metadata, library=None)
    no_inference = replace(metadata, library=replace(metadata.library, cue_keys=metadata.library.cue_keys[:0]))
    records, slices = [], defaultdict(list)
    heads = {"v5": [], "v6": []}
    extended_records = []
    additions = {"ratings": 0, "readers": 0, "high": 0, "low": 0}
    rng = random.Random(8181)
    counts = Counter()
    for trial in trials:
        rated, candidates = trial.rows(catalog, subjects=subjects)
        _check_rows(rated, candidates)
        rv = [reads[k] for _, k, _ in trial.history]
        vec = np.stack([queries[k] for k in trial.pool])
        vectors = dict(enumerate(vec, 1))
        positions = {k: i for i, k in enumerate(trial.pool, 1)}
        if len(positions) != len(trial.pool):
            raise ValueError("Duplicate in candidate pool")
        if not trial.history or not trial.target or len({k for _, k, _ in trial.target}) != len(trial.target):
            raise ValueError("Histories and unique targets are required")
        if any(k not in positions or not 0.5 <= v <= 5 or v * 2 % 1 for _, k, v in trial.target):
            raise ValueError("Each target must be a rated item in the candidate pool")
        ratings = {positions[k]: v for _, k, v in trial.target}
        extra_ratings = {}
        if extended_judgments:
            if trial.extra_judgments is None:
                raise ValueError("Extended judgments were not constructed for this trial")
            for _, key, value in trial.extra_judgments:
                if (key not in positions or positions[key] in ratings or positions[key] in extra_ratings
                        or not 0.5 <= value <= 5 or value * 2 % 1):
                    raise ValueError("Invalid extended judgment")
                extra_ratings[positions[key]] = value
            additions["ratings"] += len(extra_ratings)
            additions["readers"] += bool(extra_ratings)
            additions["high"] += sum(v >= 4 for v in extra_ratings.values())
            additions["low"] += sum(v <= 2 for v in extra_ratings.values())
        extended_ratings = ratings | extra_ratings
        counts["high_targets"] += sum(stars >= 4 for stars in ratings.values())
        counts["low_targets"] += sum(stars <= 2 for stars in ratings.values())
        seen = set().union(*(book_row_author_identity_keys_readonly(r) for r in rated))
        new = {c["id"] for c in candidates if not book_row_author_identity_keys_readonly(c) & seen}

        def profile(history):
            return prepare_read_profile(history, rv, exact_words=local, semantic_interests=not local)

        reader = profile(rated)

        def rank(p, **options):
            return rank_candidates_with_profile(
                p, candidates, vec, publication_era=False,
                book_reference=None if cold else reference, **options,
            )

        options = {"reader_model": model, "reader_interests": True, "open_catalog": metadata}
        arms = {"v5": rank(reader)}
        if controls:
            arms["model_only"] = rank(reader, reader_model=model)
            arms["interests_only"] = rank(reader, reader_interests=True, open_catalog=metadata)
            arms["store_filter_only"] = rank(reader, exclude_store_labels=True)
            arms["without_catalog"] = rank(reader, **{**options, "open_catalog": None})
            arms["without_library"] = rank(reader, **{**options, "open_catalog": no_library})
            arms["direct_subjects"] = rank(reader, **{**options, "open_catalog": no_inference})
            arms["without_lists"] = rank(reader, **{**options, "open_catalog": no_lists})
            arms["uniform_ratings"] = rank(profile([{**r, "rating": 4} for r in rated]), **options)
            arms["shuffled"] = rank(profile(_shuffle_ratings(rated, rng)), **options)
        arms["v6"] = rank(reader, **options)
        if compare_v7 or compare_v8:
            arms["v7"] = rank(reader, **options, calibrated_topics=local)
        if compare_v8:
            arms["v8"] = rank(
                reader, **options, calibrated_topics=local,
                min_personal_ratings=LOCAL_CONFIDENCE_MIN_RATINGS if local else None,
            )
        outside = {r["id"] for r in arms["v5"] if r.get("book_reference", {}).get("match") != "work"}
        counts["candidates"] += len(candidates)
        counts["outside_candidates"] += len(outside)
        counts["calibrated"] += sum("v5_points" in row.get("book_reference", {}) for row in arms["v6"])
        counts["interest_signals"] += sum("reader_interest" in row for row in arms["v6"])
        for candidate in candidates:
            work = metadata.match(candidate)
            if work:
                counts["open_catalog"] += work.index is not None
                counts["library_subjects"] += bool(work.library_topics)
        counts["library_subject_signals"] += sum(
            bool(row.get("reader_interest", {}).get("library")) for row in arms["v6"]
        )
        counts["inferred_subject_signals"] += sum(
            bool(row.get("reader_interest", {}).get("inferred")) for row in arms["v6"]
        )
        counts["open_catalog_signals"] += sum(
            bool(row.get("reader_interest", {}).get("catalog")) for row in arms["v6"]
        )
        record, extended_record = {}, {}
        for name, scored in arms.items():
            ordered = sorted(scored, key=lambda r: -r["score"])
            slate, _ = diversify_discovery_slate(ordered, vectors)
            if matched and name in heads:
                heads[name].append([trial.pool[r["id"] - 1] for r in slate[:8]])
            record[name] = _measures(slate, scored, ratings, new, outside)
            if extended_judgments:
                extended_record[name] = _measures(slate, scored, extended_ratings, new, outside)
            if controls and name == "v6":
                positions_before_slate = {r["id"]: i for i, r in enumerate(ordered)}
                variant, diag = rerank_interest_coverage(
                    slate, rated, vetted_subjects=TOPICS, candidate_vectors=vectors,
                    original_positions=positions_before_slate,
                )
                counts["multiple_interests"] += diag.get("supported_interests", 0) >= 2
                counts["interest_swaps"] += int(diag["applied"])
                record["coverage"] = _measures(variant, scored, ratings, new, outside)
                if extended_judgments:
                    extended_record["coverage"] = _measures(variant, scored, extended_ratings, new, outside)
                variant, diag = rerank_vector_interest_coverage(
                    slate, rated, dict(enumerate(rv, 1)), vectors, original_positions=positions_before_slate,
                )
                counts["multiple_vector_interests"] += diag.get("supported_interests", 0) >= 2
                counts["vector_interest_swaps"] += int(diag["applied"])
                record["vector_coverage"] = _measures(variant, scored, ratings, new, outside)
                if extended_judgments:
                    extended_record["vector_coverage"] = _measures(variant, scored, extended_ratings, new, outside)
        records.append(record)
        if extended_judgments:
            extended_records.append(extended_record)
        matches = sum(k in reference.works for k in reader.history_identities)
        coverage = matches / len(rated) if not cold else 0
        slices["limited" if coverage <= 0.30 else "partial" if coverage < 0.90 else "high_coverage"].append(record)
        slices["many_authors" if len(seen) >= len(rated) * 0.75 else "repeat_authors"].append(record)
        slices["selective" if sum(r["rating"] >= 4 for r in rated) <= len(rated) / 2 else "mostly_high"].append(record)

    # Preserve every original v6 comparison when requesting later policies.
    names = tuple(name for name in arms if name not in ("v7", "v8"))
    diagnostics = {}
    if compare_v7:
        diagnostics["v7"] = ("v5", "v6", "v7")
    if compare_v8:
        diagnostics["v8"] = ("v5", "v6", "v7", "v8")
    report = {
        "readers": len(records),
        "readers_per_resampling_unit": block_size,
        "coverage": dict(counts),
        "metrics": summarize(records, bootstrap, names, block_size=block_size),
        "among_judged": judged_rates(records, bootstrap, names, block_size=block_size),
        "slices": {key: summarize(group, 0, ("v5", "v6")) for key, group in slices.items()},
    }
    for key, policies in diagnostics.items():
        report[key] = _extended_summary(records, bootstrap, policies, block_size)
    if matched:
        report["matched"] = matched_summary(trials, heads, bootstrap, block_size)
    if controls:
        report["interest_slate"] = summarize(records, bootstrap, ("v6", "coverage"), block_size=block_size)
        report["vector_interest_slate"] = summarize(records, bootstrap, ("v6", "vector_coverage"), block_size=block_size)
    if extended_judgments:
        extended = {
            "added": additions,
            "metrics": _extended_summary(extended_records, bootstrap, names, block_size),
            "among_judged": judged_rates(extended_records, bootstrap, names, block_size=block_size),
        }
        for key, policies in diagnostics.items():
            extended[key] = _extended_summary(extended_records, bootstrap, policies, block_size)
        if controls:
            extended["interest_slate"] = _extended_summary(
                extended_records, bootstrap, ("v6", "coverage"), block_size,
            )
            extended["vector_interest_slate"] = _extended_summary(
                extended_records, bootstrap, ("v6", "vector_coverage"), block_size,
            )
        report["extended_judgments"] = extended
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", choices=("goodbooks", "books", "kindle", "bookcrossing"))
    parser.add_argument("directory", type=Path)
    parser.add_argument("--phase", choices=PHASES, default="validation")
    parser.add_argument("--readers", type=int, default=0, help="Maximum readers, zero for all")
    parser.add_argument("--history", type=int)
    parser.add_argument("--bootstrap", type=int, default=2000)
    parser.add_argument("--controls", action="store_true")
    parser.add_argument("--compare-v7", action="store_true", help="Also report the specific-topic policy")
    parser.add_argument("--compare-v8", action="store_true", help="Compare personal confidence against v5 through v7")
    parser.add_argument("--extended-judgments", action="store_true",
                        help="Report additional later ratings joined to the frozen pools")
    coverage = parser.add_mutually_exclusive_group()
    coverage.add_argument("--cold", action="store_true", help="Withhold the collaborative reference from both arms")
    coverage.add_argument(
        "--reference-percent", type=int, choices=(25, 50, 75, 100), default=100,
        help="Diagnostic fraction of exact work lookups retained, keeping author averages",
    )
    parser.add_argument("--inventory", choices=("mixed", "topics", "large", "contemporary", "recent"), default="mixed")
    parser.add_argument("--no-read-subjects", action="store_true")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--qwen", action="store_true", help="Use the pinned local Ollama embedding model")
    group.add_argument("--bge-cache", type=Path)
    args = parser.parse_args()
    if args.readers < 0 or args.bootstrap < 0:
        parser.error("Reader and bootstrap counts must be nonnegative")
    if args.extended_judgments and (
        args.dataset == "bookcrossing" or args.inventory in ("topics", "large", "recent")
        or (args.dataset == "goodbooks" and args.history not in (None, 25))
    ):
        parser.error("Extended judgments require Goodbooks mixed or Amazon mixed/contemporary pools")
    sampling = {}
    block_size = 1
    if args.inventory == "recent":
        if args.dataset not in ("books", "kindle") or args.history not in (None, 5) or args.readers % RECENT_BLOCK:
            parser.error("Recent Books and Kindle pools use five reviews and complete groups of 40")
        block_size = RECENT_BLOCK
        trials, catalog, sampling = recent_trials(
            args.directory, args.phase, kindle=args.dataset == "kindle", limit=args.readers,
        )
    elif args.dataset == "goodbooks":
        if args.inventory == "contemporary":
            parser.error("Contemporary pools require Amazon Books or Kindle")
        trials, catalog = goodbooks_trials(
            args.directory, args.phase, history=25 if args.history is None else args.history, limit=args.readers,
            extended_judgments=args.extended_judgments,
        )
        if args.inventory != "mixed":
            trials = alternate_inventory(trials, catalog, args.inventory)
    elif args.dataset == "bookcrossing":
        if args.phase != "test" or args.history not in (None, 25) or args.inventory != "mixed":
            parser.error("Book-Crossing repeats the v5 test with 25 prior ratings and mixed pools")
        trials, catalog = bookcrossing_trials(args.directory, limit=args.readers)
    elif args.inventory == "contemporary":
        block_size = LIGHT_BLOCK
        if args.history not in (None, 5) or args.readers % LIGHT_BLOCK:
            parser.error("Contemporary pools use five reviews and complete blocks of 80 readers")
        trials, catalog = light_trials(args.directory, args.phase, kindle=args.dataset == "kindle", limit=args.readers,
                                       extended_judgments=args.extended_judgments)
    else:
        if args.history not in (None, 10) or args.inventory != "mixed":
            parser.error("Fixed-inventory trials use ten prior reviews and a mixed pool")
        splits, catalog = review_trials(
            args.directory, kindle=args.dataset == "kindle", phases=(args.phase,), limit=args.readers,
            extended_judgments=args.extended_judgments,
        )
        trials = splits[args.phase]
    model = LocalHashingEmbedder()
    name = model.model
    if args.qwen:
        from evaluate_embedding_representations import QWEN_MODEL
        model, name = "qwen", QWEN_MODEL
    if args.bge_cache:
        from fastembed import TextEmbedding
        name = "BAAI/bge-small-en-v1.5"
        model = TextEmbedding(model_name=name, cache_dir=str(args.bge_cache), local_files_only=True, threads=2)
    reads = _vectors(catalog, (k for t in trials for _, k, _ in t.history), query=False, model=model)
    queries = _vectors(catalog, (k for t in trials for k in t.pool), query=True, model=model)
    with threadpool_limits(limits=1):
        result = compare(
            trials, catalog, reads, queries, local=isinstance(model, LocalHashingEmbedder),
            bootstrap=args.bootstrap, subjects=not args.no_read_subjects, controls=args.controls, cold=args.cold,
            reference_percent=args.reference_percent,
            block_size=block_size, matched=args.inventory == "recent",
            extended_judgments=args.extended_judgments, compare_v7=args.compare_v7, compare_v8=args.compare_v8,
        )
    print(json.dumps({
        "dataset": args.dataset, "phase": args.phase, "embedding": name,
        "in_sample": args.dataset == "goodbooks" and args.phase == "development",
        "previously_evaluated_test": args.dataset == "bookcrossing",
        "history": len(trials[0].history), "pool": len(trials[0].pool),
        "subjects": not args.no_read_subjects, "bootstrap": args.bootstrap,
        "inventory": args.inventory, "cold": args.cold, "reference_percent": 0 if args.cold else args.reference_percent,
        "reference": REFERENCE_SHA256, "reader_model": MODEL_SHA256, "catalog": CATALOG_SHA256,
        "library_subjects": SUBJECTS_SHA256,
        **({"sampling": sampling} if sampling else {}), **result,
    }, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
