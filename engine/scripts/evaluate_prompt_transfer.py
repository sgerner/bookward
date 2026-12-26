#!/usr/bin/env python3
"""Measure optional reader-prompt predictions on fixed public discovery pools.

The experiment is offline except for the pinned local Ollama model used by the
reused prompt runner. Checkpoints contain aggregate metrics and prompt telemetry,
never prompts, responses, or book data.
"""

from __future__ import annotations

import argparse
from collections import Counter
from hashlib import sha256
import json
import math
from pathlib import Path
import random
import statistics
import sys
from typing import Any, Mapping, Sequence

import numpy as np
from threadpoolctl import threadpool_limits

ENGINE = Path(__file__).resolve().parents[1]
SCRIPTS = Path(__file__).resolve().parent
sys.path[:0] = [str(SCRIPTS), str(ENGINE)]

from afterword_engine.book_reference import REFERENCE_SHA256, load_book_reference
from afterword_engine.discovery_slate import diversify_discovery_slate
from afterword_engine.embeddings import LocalHashingEmbedder
from afterword_engine.identity import book_row_author_identity_keys_readonly
from afterword_engine.llm_scoring import (
    INSTRUCTIONS,
    MAX_ADJUSTMENT,
    OUTPUT_SCHEMA,
    POINTS_PER_STAR,
    TASTE_INSTRUCTIONS,
    TASTE_POLICY_VERSION,
    apply_predictions,
)
from afterword_engine.llm_taste import build_taste_profile
from afterword_engine.open_catalog import (
    CATALOG_SHA256,
    SUBJECTS_SHA256,
    load_open_catalog,
)
from afterword_engine.ranking import rank_candidates_with_profile
from afterword_engine.read_profile import prepare_read_profile
from afterword_engine.reader_model import MODEL_SHA256, load_reader_model
from evaluate_reader_model import _measures
from evaluate_reader_prompts import (
    LARGE_CONTEXT_SIZE,
    MAX_ITEM_OUTPUT_TOKENS,
    OLLAMA_MODEL,
    OUTPUT_TOKEN_MARGIN,
    PREDICTION_PROMPT_MODEL,
    LocalOllama,
    _checkpoint_record_key,
    _outcomes,
    _percentile95,
    append_checkpoint,
    deterministic_shuffled_history,
    prediction_output_schema,
    ranking_metrics,
    read_checkpoint,
    run_prediction_arm,
)
from evaluate_reader_ranking import _vectors, summarize
from goodbooks_data import FILE_DIGESTS
from reader_model_data import REVIEW_DIGESTS, Trial, goodbooks_trials, review_trials


SCRIPT_POLICY = 1
POOL_POLICY = "goodbooks-first-24-plus-76-seeded-unjudged-v1"
DEFAULT_SEED = 2612
DEFAULT_PROFILES = 2
DEFAULT_BOOTSTRAP = 2000
GOODBOOKS_TARGETS = 24
GOODBOOKS_POOL = 100
REVIEW_POOL = 40
PREDICTION_ARMS = ("full_history", "taste_v2", "shuffled_taste_v2")


def _trim_goodbooks_trial(trial: Trial, seed: int) -> Trial:
    """Keep 24 targets and 76 seeded distractors, preserving source pool order."""
    if len(trial.target) < GOODBOOKS_TARGETS or len(set(trial.pool)) != len(trial.pool):
        raise ValueError("Goodbooks trials need 24 targets and a unique candidate pool")
    target = trial.target[:GOODBOOKS_TARGETS]
    all_target_keys = {key for _stamp, key, _rating in trial.target}
    selected_target_keys = {key for _stamp, key, _rating in target}
    if not selected_target_keys <= set(trial.pool):
        raise ValueError("Goodbooks target is absent from its candidate pool")
    unjudged = [key for key in trial.pool if key not in all_target_keys]
    if len(unjudged) < GOODBOOKS_POOL - GOODBOOKS_TARGETS:
        raise ValueError("Goodbooks trial has fewer than 76 unjudged candidates")
    drop = len(unjudged) - (GOODBOOKS_POOL - GOODBOOKS_TARGETS)
    dropped = set(random.Random(seed).sample(sorted(unjudged), drop)) if drop else set()
    kept = selected_target_keys | (set(unjudged) - dropped)
    pool = [key for key in trial.pool if key in kept]
    if len(pool) != GOODBOOKS_POOL:
        raise ValueError("Could not form the fixed 100-book Goodbooks pool")
    return Trial(list(trial.history), list(target), pool)


def load_trials(
    data_dir: Path,
    *,
    dataset: str,
    phase: str,
    profiles: int,
    skip: int,
    seed: int,
) -> tuple[list[Trial], dict[str, dict[str, Any]]]:
    if dataset not in {"goodbooks", "books", "kindle"}:
        raise ValueError("dataset must be goodbooks, books or kindle")
    if phase not in {"development", "validation"}:
        raise ValueError("Only development and validation phases are allowed")
    if profiles < 1 or skip < 0:
        raise ValueError("profiles must be positive and skip must be nonnegative")
    if dataset == "goodbooks":
        trials, catalog = goodbooks_trials(
            data_dir, phase, history=25, limit=skip + profiles
        )
        selected = trials[skip : skip + profiles]
        selected = [
            _trim_goodbooks_trial(trial, seed + skip + index + 1)
            for index, trial in enumerate(selected)
        ]
    else:
        splits, catalog = review_trials(
            data_dir,
            kindle=dataset == "kindle",
            phases=(phase,),
            limit=skip + profiles,
        )
        selected = splits[phase][skip : skip + profiles]
        if any(len(trial.history) != 10 or len(trial.pool) != REVIEW_POOL for trial in selected):
            raise ValueError("Books and Kindle trials must have 10 reads and 40 candidates")
    if len(selected) != profiles:
        raise ValueError(f"Expected {profiles} public {phase} profiles after skip")
    return selected, catalog


def resolve_skip(dataset: str, phase: str, requested: int | None) -> int:
    skip = (
        192
        if requested is None and dataset == "goodbooks" and phase == "validation"
        else requested if requested is not None else 0
    )
    if skip < 0:
        raise ValueError("skip must be nonnegative")
    if dataset == "goodbooks" and phase == "validation" and skip < 192:
        raise ValueError("Goodbooks validation must skip at least the first 192 profiles")
    return skip


def rotated_arm_order(arms: Sequence[str], profile_number: int, seed: int) -> tuple[str, ...]:
    if not arms or profile_number < 1:
        raise ValueError("At least one arm and a positive profile number are required")
    offset = (profile_number - 1 + seed) % len(arms)
    return tuple(arms[offset:]) + tuple(arms[:offset])


def _call_prediction_arm(
    ollama: LocalOllama,
    *,
    name: str,
    reads: Sequence[Mapping[str, Any]],
    books: Sequence[Mapping[str, Any]],
    seed: int,
) -> tuple[dict[int, tuple[float, float]], dict[str, Any], dict[str, int]]:
    profile = None
    history = [dict(read) for read in reads]
    helper_arm = "full_history"
    if name == "taste_v2":
        profile = build_taste_profile(history, [])
        helper_arm = "taste_v1"  # Reuse the locked prediction path with today's shared-context policy.
    elif name == "shuffled_taste_v2":
        history = deterministic_shuffled_history(history, seed)
        profile = build_taste_profile(history, [])
        helper_arm = "taste_v1"
    elif name != "full_history":
        raise ValueError("Unknown prediction arm")
    return run_prediction_arm(
        ollama,
        arm=helper_arm,
        history=history,
        books=[dict(book) for book in books],
        seed=seed,
        batch_size=len(books),
        taste_profile=profile,
    )


def _rank(
    profile: Any,
    candidates: Sequence[dict[str, Any]],
    candidate_vectors: np.ndarray,
    *,
    reference: Any,
    reader_model: Any,
    open_catalog: Any,
    v6: bool,
) -> list[dict[str, Any]]:
    return rank_candidates_with_profile(
        profile,
        [dict(candidate) for candidate in candidates],
        candidate_vectors,
        publication_era=False,
        book_reference=reference,
        reader_model=reader_model if v6 else None,
        reader_interests=v6,
        open_catalog=open_catalog if v6 else None,
    )


def _with_rating_adjustment(
    candidates: Sequence[Mapping[str, Any]],
    predictions: Mapping[int, tuple[float, float]],
    strength: float,
) -> list[dict[str, Any]]:
    if strength not in {0.5, 1.0}:
        raise ValueError("Rating strength must be 0.5 or 1.0")
    adjusted = [dict(candidate) for candidate in candidates]
    rating_only = {
        candidate_id: (rating, None, "recommended")
        for candidate_id, (rating, _save) in predictions.items()
    }
    apply_predictions(adjusted, rating_only, "offline-prompt-transfer")
    if strength != 1.0:
        for candidate in adjusted:
            if "llm_adjustment" in candidate:
                candidate["llm_adjustment"] = round(
                    float(candidate["llm_adjustment"]) * strength, 2
                )
                candidate["llm_rating_adjustment"] = candidate["llm_adjustment"]
    return adjusted


def _slate_metrics(
    ranked: Sequence[dict[str, Any]],
    vectors: Mapping[int, Sequence[float]],
    outcomes: Mapping[int, float],
    new_authors: set[int],
    outside_reference: set[int],
) -> dict[str, float | int | None]:
    ordered = sorted(ranked, key=lambda row: -float(row["score"]))
    slate, _diagnostics = diversify_discovery_slate(ordered, vectors)
    return _measures(slate, ranked, outcomes, new_authors, outside_reference)


def evaluate_trial(
    ollama: LocalOllama,
    trial: Trial,
    catalog: Mapping[str, Mapping[str, Any]],
    *,
    profile_number: int,
    seed: int,
    arms: Sequence[str],
    reference: Any,
    reader_model: Any,
    open_catalog: Any,
    vector_lookup: Any = None,
) -> dict[str, Any]:
    vector_lookup = _vectors if vector_lookup is None else vector_lookup
    rated, candidates = trial.rows(dict(catalog))
    for candidate in candidates:
        candidate["release_date"] = ""
        candidate["genres"] = json.dumps(candidate.get("genres") or [], ensure_ascii=False)
        candidate["description"] = str(candidate.get("description") or "")
    embedder = LocalHashingEmbedder()
    read_vectors_by_key = vector_lookup(
        catalog, (key for _stamp, key, _rating in trial.history), query=False, model=embedder
    )
    candidate_vectors_by_key = vector_lookup(
        catalog, trial.pool, query=True, model=embedder
    )
    read_vectors = np.stack([read_vectors_by_key[key] for _stamp, key, _rating in trial.history])
    candidate_vectors = np.stack([candidate_vectors_by_key[key] for key in trial.pool])
    vector_map = dict(enumerate(candidate_vectors, 1))
    candidate_ids = {key: index for index, key in enumerate(trial.pool, 1)}
    outcomes = _outcomes(trial, candidate_ids)
    new_author_keys = set().union(
        *(book_row_author_identity_keys_readonly(read) for read in rated)
    )
    new_authors = {
        int(book["id"])
        for book in candidates
        if not book_row_author_identity_keys_readonly(book) & new_author_keys
    }
    reader_profile = prepare_read_profile(
        rated, read_vectors, exact_words=True, semantic_interests=False
    )
    v5_ranked = _rank(
        reader_profile,
        candidates,
        candidate_vectors,
        reference=reference,
        reader_model=None,
        open_catalog=None,
        v6=False,
    )
    v6_ranked = _rank(
        reader_profile,
        candidates,
        candidate_vectors,
        reference=reference,
        reader_model=reader_model,
        open_catalog=open_catalog,
        v6=True,
    )
    outside_reference = {
        int(row["id"])
        for row in v5_ranked
        if (row.get("book_reference") or {}).get("match") != "work"
    }
    metrics: dict[str, dict[str, float | int | None]] = {
        "v5_no_llm": _slate_metrics(
            v5_ranked, vector_map, outcomes, new_authors, outside_reference
        ),
        "v6_no_llm": _slate_metrics(
            v6_ranked, vector_map, outcomes, new_authors, outside_reference
        ),
    }
    prediction_metrics: dict[str, dict[str, float | int | None]] = {}
    call_stats: dict[str, dict[str, Any]] = {}
    diagnostics: dict[str, dict[str, int]] = {}
    ordered_arms = rotated_arm_order(arms, profile_number, seed)
    for name in ordered_arms:
        values, stats, parse_failures = _call_prediction_arm(
            ollama,
            name=name,
            reads=rated,
            books=candidates,
            seed=seed + profile_number,
        )
        if stats["calls"] != 1:
            raise RuntimeError("Each prediction arm must score one complete pool batch")
        call_stats[name] = stats
        diagnostics[name] = parse_failures
        rating_values = {candidate_id: value[0] for candidate_id, value in values.items()}
        prediction_metrics[name] = {
            key: value
            for key, value in ranking_metrics(
                candidates, outcomes, predictions=rating_values
            ).items()
            if key in {
                "prediction_mae_judged",
                "prediction_coverage_pool",
                "prediction_coverage_judged",
            }
        }
        for strength, label in ((0.5, "half"), (1.0, "full")):
            adjusted = _with_rating_adjustment(candidates, values, strength)
            ranked = _rank(
                reader_profile,
                adjusted,
                candidate_vectors,
                reference=reference,
                reader_model=reader_model,
                open_catalog=open_catalog,
                v6=True,
            )
            arm_name = f"v6_{name}_{label}"
            metrics[arm_name] = _slate_metrics(
                ranked, vector_map, outcomes, new_authors, outside_reference
            )
            metrics[arm_name].update(prediction_metrics[name])
        if name == "full_history":
            adjusted = _with_rating_adjustment(candidates, values, 1.0)
            ranked = _rank(
                reader_profile,
                adjusted,
                candidate_vectors,
                reference=reference,
                reader_model=None,
                open_catalog=None,
                v6=False,
            )
            metrics["v5_full_history_full"] = _slate_metrics(
                ranked, vector_map, outcomes, new_authors, outside_reference
            )
            metrics["v5_full_history_full"].update(prediction_metrics[name])
    return {
        "profile_number": profile_number,
        "pool_size": len(candidates),
        "judged_pool_size": len(outcomes),
        "arms": metrics,
        "prediction_quality": prediction_metrics,
        "call_stats": call_stats,
        "failure_diagnostics": diagnostics,
    }


def _fingerprint(
    *,
    dataset: str,
    phase: str,
    profiles: int,
    skip: int,
    seed: int,
    bootstrap: int,
    arms: Sequence[str],
    model_digest: str,
) -> str:
    files = FILE_DIGESTS if dataset == "goodbooks" else REVIEW_DIGESTS
    prompt_digest = sha256(
        (INSTRUCTIONS + "\n\0\n" + TASTE_INSTRUCTIONS).encode()
    ).hexdigest()
    schema_digest = sha256(
        json.dumps(OUTPUT_SCHEMA, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    payload = {
        "dataset": dataset,
        "dataset_files": files,
        "phase": phase,
        "profiles": profiles,
        "skip": skip,
        "seed": seed,
        "bootstrap": bootstrap,
        "prediction_arms": list(arms),
        "goodbooks_pool_policy": POOL_POLICY,
        "history_size": 25 if dataset == "goodbooks" else 10,
        "pool_size": GOODBOOKS_POOL if dataset == "goodbooks" else REVIEW_POOL,
        "batch_count_per_arm": 1,
        "context_size": LARGE_CONTEXT_SIZE,
        "output_schema": prediction_output_schema(
            GOODBOOKS_POOL if dataset == "goodbooks" else REVIEW_POOL
        ),
        "output_max_per_item": MAX_ITEM_OUTPUT_TOKENS,
        "output_margin": OUTPUT_TOKEN_MARGIN,
        "prediction_model": PREDICTION_PROMPT_MODEL,
        "taste_policy": TASTE_POLICY_VERSION,
        "prompt_digest": prompt_digest,
        "output_schema_digest": schema_digest,
        "rating_points_per_star": POINTS_PER_STAR,
        "maximum_adjustment": MAX_ADJUSTMENT,
        "ollama_model": OLLAMA_MODEL,
        "ollama_digest": model_digest,
        "embedding_model": LocalHashingEmbedder.model,
        "reference": REFERENCE_SHA256,
        "reader_model": MODEL_SHA256,
        "open_catalog": CATALOG_SHA256,
        "library_subjects": SUBJECTS_SHA256,
        "script_policy": SCRIPT_POLICY,
    }
    return sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _aggregate_call_stats(records: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    calls = [record for record in records]
    latencies = [float(value) for record in calls for value in record.get("latencies_ms", [])]
    failures = Counter()
    for record in calls:
        failures.update(record.get("failure_counts") or {})
    return {
        "calls": sum(int(record.get("calls") or 0) for record in calls),
        "successful_calls": sum(
            int(record.get("successful_calls") or 0) for record in calls
        ),
        "prompt_bytes": sum(int(record.get("input_bytes") or 0) for record in calls),
        "mean_prompt_bytes_per_call": (
            statistics.mean(
                int(record.get("input_bytes") or 0) / max(1, int(record.get("calls") or 0))
                for record in calls
                if record.get("calls")
            )
            if any(record.get("calls") for record in calls)
            else None
        ),
        "p95_latency_ms": _percentile95(latencies),
        "provider_failure_counts": dict(failures),
    }


def _mean_metrics(
    records: Sequence[Mapping[str, Any]], field: str
) -> dict[str, dict[str, float | int | None]]:
    names = sorted({name for record in records for name in (record.get(field) or {})})
    result = {}
    for name in names:
        keys = sorted(
            {
                key
                for record in records
                for key in (record.get(field) or {}).get(name, {})
            }
        )
        means = {}
        for key in keys:
            values = [
                float(record[field][name][key])
                for record in records
                if isinstance(record.get(field, {}).get(name, {}).get(key), (int, float))
                and not isinstance(record[field][name][key], bool)
                and math.isfinite(float(record[field][name][key]))
            ]
            means[key] = statistics.mean(values) if values else None
        means["profiles"] = sum(name in record.get(field, {}) for record in records)
        result[name] = means
    return result


def _aggregate(
    records: Sequence[Mapping[str, Any]], *, phase: str, bootstrap: int
) -> dict[str, Any]:
    metrics = _mean_metrics(records, "arms")
    arm_names = sorted(metrics)

    paired: dict[str, Any] = {}
    pairs = [
        ("v6_no_llm", name)
        for name in arm_names
        if name.startswith("v6_") and name != "v6_no_llm"
    ]
    for strength in ("half", "full"):
        full = f"v6_full_history_{strength}"
        taste = f"v6_taste_v2_{strength}"
        if full in arm_names and taste in arm_names:
            pairs.append((full, taste))
    if "v5_no_llm" in arm_names and "v5_full_history_full" in arm_names:
        pairs.append(("v5_no_llm", "v5_full_history_full"))
    arm_records = [record.get("arms", {}) for record in records]
    for baseline, challenger in pairs:
        if not all(baseline in row and challenger in row for row in arm_records):
            continue
        paired[f"{challenger}_vs_{baseline}"] = summarize(
            arm_records, bootstrap, (baseline, challenger)
        )

    prediction_quality = _mean_metrics(records, "prediction_quality")

    call_stats = {}
    failure_diagnostics = {}
    for name in sorted({key for record in records for key in record.get("call_stats", {})}):
        call_stats[name] = _aggregate_call_stats(
            [record["call_stats"][name] for record in records if name in record["call_stats"]]
        )
        failures = Counter()
        for record in records:
            failures.update(record.get("failure_diagnostics", {}).get(name, {}))
        failure_diagnostics[name] = dict(failures)
    return {
        "phase": phase,
        "profiles_completed": len(records),
        "arms": metrics,
        "prediction_quality": prediction_quality,
        "paired_differences": paired,
        "call_stats": call_stats,
        "failure_diagnostics": failure_diagnostics,
    }


def run_experiment(
    ollama: LocalOllama,
    trials: Sequence[Trial],
    catalog: Mapping[str, Mapping[str, Any]],
    *,
    dataset: str,
    phase: str,
    skip: int,
    seed: int,
    bootstrap: int = DEFAULT_BOOTSTRAP,
    arms: Sequence[str] = PREDICTION_ARMS,
    checkpoint: Path | None = None,
    reference: Any = None,
    reader_model: Any = None,
    open_catalog: Any = None,
) -> dict[str, Any]:
    if dataset not in {"goodbooks", "books", "kindle"}:
        raise ValueError("dataset must be goodbooks, books or kindle")
    if not trials or not arms or len(set(arms)) != len(arms):
        raise ValueError("At least one trial and unique prediction arms are required")
    if set(arms) - set(PREDICTION_ARMS):
        raise ValueError("Unsupported prediction arm")
    if phase not in {"development", "validation"} or bootstrap < 0 or skip < 0:
        raise ValueError("Invalid phase, bootstrap or skip")
    if ollama.context_size != LARGE_CONTEXT_SIZE:
        raise ValueError("Prompt transfer requires the explicit 49152 context")
    expected_history = 25 if dataset == "goodbooks" else 10
    expected_pool = GOODBOOKS_POOL if dataset == "goodbooks" else REVIEW_POOL
    expected_targets = GOODBOOKS_TARGETS if dataset == "goodbooks" else 8
    if any(
        len(trial.history) != expected_history
        or len(trial.pool) != expected_pool
        or len(trial.target) != expected_targets
        for trial in trials
    ):
        raise ValueError("Trials do not match the selected fixed history and pool policy")
    model = ollama.verify_model()
    reference = load_book_reference() if reference is None else reference
    reader_model = load_reader_model() if reader_model is None else reader_model
    open_catalog = load_open_catalog() if open_catalog is None else open_catalog
    if reference is None or open_catalog is None or open_catalog.library is None:
        raise ValueError("Pinned public ranking references are required")
    fingerprint = _fingerprint(
        dataset=dataset,
        phase=phase,
        profiles=len(trials),
        skip=skip,
        seed=seed,
        bootstrap=bootstrap,
        arms=arms,
        model_digest=model["digest"],
    )
    existing = read_checkpoint(checkpoint, fingerprint) if checkpoint else {}
    records = []
    for index, trial in enumerate(trials, 1):
        profile_number = skip + index
        key = _checkpoint_record_key(phase, profile_number, fingerprint)
        if key in existing:
            records.append(existing[key])
            continue
        record = {
            "fingerprint": fingerprint,
            **evaluate_trial(
                ollama,
                trial,
                catalog,
                profile_number=profile_number,
                seed=seed,
                arms=arms,
                reference=reference,
                reader_model=reader_model,
                open_catalog=open_catalog,
            ),
        }
        record["phase"] = phase
        records.append(record)
        if checkpoint:
            append_checkpoint(checkpoint, record)
    report = _aggregate(records, phase=phase, bootstrap=bootstrap)
    report.update(
        {
            "dataset": dataset,
            "model": model,
            "history_size": 25 if dataset == "goodbooks" else 10,
            "pool_size": GOODBOOKS_POOL if dataset == "goodbooks" else REVIEW_POOL,
            "prediction_arms": list(arms),
            "arm_order_rotation": "seeded by global profile number",
            "context_size": LARGE_CONTEXT_SIZE,
            "batch_count_per_arm": 1,
            "bootstrap_iterations": bootstrap,
            "seed": seed,
            "skip": skip,
            "checkpoint_enabled": checkpoint is not None,
            "raw_prompts_persisted": False,
            "raw_responses_persisted": False,
            "reader_identifiers_persisted": False,
            "book_identifiers_persisted": False,
        }
    )
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--dataset", choices=("goodbooks", "books", "kindle"), default="goodbooks")
    parser.add_argument("--phase", choices=("development", "validation"), default="development")
    parser.add_argument("--profiles", type=int, default=DEFAULT_PROFILES)
    parser.add_argument("--skip", type=int)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--bootstrap", type=int, default=DEFAULT_BOOTSTRAP)
    parser.add_argument("--arms", nargs="+", choices=PREDICTION_ARMS, default=list(PREDICTION_ARMS))
    parser.add_argument("--timeout-seconds", type=float, default=180.0)
    parser.add_argument("--checkpoint", type=Path, help="Optional private aggregate JSONL checkpoint")
    args = parser.parse_args()
    try:
        skip = resolve_skip(args.dataset, args.phase, args.skip)
    except ValueError as exc:
        parser.error(str(exc))
    if args.profiles < 1 or skip < 0 or args.bootstrap < 0:
        parser.error("profiles must be positive; skip and bootstrap must be nonnegative")
    if not math.isfinite(args.timeout_seconds) or args.timeout_seconds <= 0:
        parser.error("timeout-seconds must be finite and positive")
    try:
        trials, catalog = load_trials(
            args.data_dir,
            dataset=args.dataset,
            phase=args.phase,
            profiles=args.profiles,
            skip=skip,
            seed=args.seed,
        )
        ollama = LocalOllama(
            context_size=LARGE_CONTEXT_SIZE,
            timeout_seconds=args.timeout_seconds,
        )
        try:
            with threadpool_limits(limits=1):
                report = run_experiment(
                    ollama,
                    trials,
                    catalog,
                    dataset=args.dataset,
                    phase=args.phase,
                    skip=skip,
                    seed=args.seed,
                    bootstrap=args.bootstrap,
                    arms=args.arms,
                    checkpoint=args.checkpoint,
                )
        finally:
            ollama.close()
    except (OSError, RuntimeError, ValueError) as exc:
        parser.exit(2, f"evaluation stopped: {type(exc).__name__}: {exc}\n")
    print(json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
