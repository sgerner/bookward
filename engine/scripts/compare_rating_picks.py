#!/usr/bin/env python3
"""Evaluate full-backlist rating-pick retrieval on public development/validation readers.

No personal data, external calls, or held-out test readers. Outputs aggregates only.
"""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import sys

import numpy as np
from threadpoolctl import threadpool_limits

ENGINE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ENGINE), str(ENGINE / "scripts")]

from afterword_engine.book_reference import REFERENCE_SHA256, ReaderProjection, load_book_reference
from afterword_engine.identity import (
    BookRowIdentityMatcher, book_identity, book_row_author_identity_keys_readonly,
    canonical_series_key, derive_series_metadata,
)
from afterword_engine.rating_picks import PICK_LIMIT, _retrieval_scores, preview_matcher, select_books
from afterword_engine.read_profile import prepare_read_profile
from afterword_engine.reader_model import MODEL_SHA256, CalibratedReader, load_reader_model
from goodbooks_data import FILE_DIGESTS
from reader_model_data import goodbooks_trials

SEED = 2612
ARMS = ("bpr_only", "blend_010", "blend_025", "blend_050")


def candidate_scores(base, calibrated, model, size, *, chunk=1024):
    """Hold all existing -inf exclusions fixed; score one reader in bounded chunks."""
    base = np.asarray(base, dtype=np.float64)
    if base.shape != (size,) or chunk < 1 or np.isnan(base).any() or np.isposinf(base).any():
        raise ValueError("Invalid baseline scores or chunk size")
    result = {name: base.copy() for name in ARMS}
    finite = np.isfinite(base)
    if calibrated is None or not finite.any():
        return result, False
    signal = np.empty(size, dtype=np.float64)
    for start in range(0, size, chunk):
        stop = min(size, start + chunk)
        signal[start:stop] = model.factors[start:stop] @ calibrated.direction
    if not np.isfinite(signal[finite]).all():
        return result, False
    spread = float(np.std(signal[finite]))
    scale = float(np.std(base[finite]))
    if spread <= 1e-12 or not np.isfinite(scale) or scale <= 1e-12:
        return result, False
    normalized = (signal - signal[finite].mean()) / spread
    result["bpr_only"][finite] = normalized[finite]
    for name, alpha in (("blend_010", .10), ("blend_025", .25), ("blend_050", .50)):
        result[name][finite] = base[finite] + alpha * scale * normalized[finite]
    return result, True


def pick_metrics(picks, outcomes, authors, reference=None):
    matches = BookRowIdentityMatcher()
    duplicates = 0
    series = Counter()
    seen_authors = set()
    high = low = new_high = new_low = new_picks = 0
    for item in picks:
        identity = book_identity(item["title"], item["author"])
        index = reference.works.get(identity) if reference is not None else None
        candidate = {**item, "isbn13": reference.books[index].isbn13} if index is not None else item
        duplicates += int(matches.matches(candidate))
        matches.add(candidate)
        author = book_row_author_identity_keys_readonly(item)
        new_author = bool(author) and not author & authors
        new_picks += int(new_author)
        seen_authors.add(identity.rpartition("\x1f")[2])
        series_key = canonical_series_key(derive_series_metadata(item["title"]).series_name)
        if series_key:
            series[series_key] += 1
        rating = outcomes.get(identity)
        if rating is not None and rating >= 4:
            high += 1
            new_high += int(new_author)
        if rating is not None and rating <= 2:
            low += 1
            new_low += int(new_author)
    return {"high": high, "low": low, "new_author_high": new_high, "list_size": len(picks),
            "new_author_low": new_low, "new_author_picks": new_picks,
            "unique_authors": len(seen_authors), "duplicate_works": duplicates,
            "duplicate_series": sum(count - 1 for count in series.values())}


def trial_result(trial, catalog, reference, model, *, arms=ARMS):
    rated, _ = trial.rows(catalog)
    profile = prepare_read_profile(rated, [(0.0,)] * len(rated), retain_full_rows=False)
    base = _retrieval_scores(profile, reference)
    if base is None:
        return {name: pick_metrics([], {}, set()) for name in ("current", *arms)}, False
    reader = ReaderProjection.from_history(reference, profile.history_identities, profile.rating_values)
    calibrated = CalibratedReader.fit(reader, model)
    variants, supported = candidate_scores(base, calibrated, model, len(reference.books))
    known = preview_matcher(rated)
    disliked = {author for author, indices in profile.author_history_indices.items()
                if all(profile.rating_values[i] <= 2.5 for i in indices)}
    def eligible(item):
        return not known(item) and not (book_row_author_identity_keys_readonly(item) & disliked)
    outcomes = {book_identity(catalog[key]["title"], catalog[key]["author"]): rating
                for _, key, rating in trial.target}
    authors = set().union(*(book_row_author_identity_keys_readonly(item) for item in rated))
    results = {}
    for name, scores in {"current": base, **{arm: variants[arm] for arm in arms}}.items():
        picks = select_books(reference, scores, eligible=eligible, limit=PICK_LIMIT)
        results[name] = pick_metrics(picks, outcomes, authors, reference)
    return results, supported


def summarize(rows, arms, bootstrap):
    result = {}
    rng = np.random.default_rng(SEED)
    for metric in ("high", "low", "new_author_high", "new_author_low", "new_author_picks", "list_size",
                   "unique_authors", "duplicate_works", "duplicate_series"):
        report = {}
        baseline = np.array([row["current"][metric] for row in rows], dtype=float)
        report["current"] = float(baseline.mean())
        for arm in arms:
            values = np.array([row[arm][metric] for row in rows], dtype=float)
            delta = values - baseline
            record = {"mean": float(values.mean()), "delta": float(delta.mean()),
                      "increased": int(np.sum(delta > 0)), "decreased": int(np.sum(delta < 0))}
            if bootstrap:
                draws = np.array([rng.choice(delta, size=len(delta), replace=True).mean() for _ in range(bootstrap)])
                record["paired_ci95"] = np.quantile(draws, [.025, .975]).tolist()
            report[arm] = record
        result[metric] = report
    return result


def choose_development(summary):
    """Pick one frozen challenger on development; never inspect validation here."""
    eligible = [arm for arm in ARMS if summary["low"][arm]["delta"] <= .05
                and summary["new_author_high"][arm]["delta"] >= -.02]
    pool = eligible or list(ARMS)
    chosen = max(pool, key=lambda arm: (summary["high"][arm]["delta"], -ARMS.index(arm)))
    return chosen, bool(eligible)


def compare(directory, readers, bootstrap, *, locked_arm=None):
    if locked_arm is not None and locked_arm not in ARMS:
        raise ValueError("Unknown locked challenger")
    reference, model = load_book_reference(), load_reader_model()
    if reference is None or model is None:
        raise ValueError("Pinned public reference and reader model required")
    if len(model.factors) != len(reference.books):
        raise ValueError("Reader model and reference do not align")
    results = {}
    chosen = locked_arm
    passed = None
    with threadpool_limits(limits=1):
        for phase in ("development", "validation"):
            trials, catalog = goodbooks_trials(directory, phase, history=25, limit=readers)
            if not trials:
                raise ValueError(f"No {phase} trials")
            rows, supported = [], 0
            arms = ARMS if phase == "development" and locked_arm is None else (chosen,)
            for trial in trials:
                row, used = trial_result(trial, catalog, reference, model, arms=arms)
                rows.append(row)
                supported += int(used)
            summary = summarize(rows, arms, bootstrap)
            if phase == "development" and locked_arm is None:
                chosen, passed = choose_development(summary)
            results[phase] = {"readers": len(rows), "calibrated_readers": supported, "metrics": summary}
    return {"scope": "Public held-out readers, full reference, post-filtered top 20; not a live utility estimate.",
            "seed": SEED, "bootstrap": bootstrap, "goodbooks_sha256": FILE_DIGESTS,
            "reference_sha256": REFERENCE_SHA256, "reader_model_sha256": MODEL_SHA256,
            "development_selected": chosen, "development_guardrails_met": passed,
            "selection_mode": "locked" if locked_arm is not None else "development_grid", "phases": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--readers", type=int, default=500, help="Readers per phase; zero means all")
    parser.add_argument("--bootstrap", type=int, default=2000)
    parser.add_argument("--locked-arm", choices=ARMS, help="Evaluate a previously selected challenger only")
    args = parser.parse_args()
    if args.readers < 0 or args.bootstrap < 0:
        parser.error("Counts must be nonnegative")
    try:
        report = compare(args.directory, args.readers, args.bootstrap, locked_arm=args.locked_arm)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2, sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()
