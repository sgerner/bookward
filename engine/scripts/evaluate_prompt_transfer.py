#!/usr/bin/env python3
"""Measure optional reader-prompt predictions on fixed public discovery pools.

The experiment is offline except for the pinned local Ollama model used by the
reused prompt runner. Checkpoints contain aggregate metrics and prompt telemetry,
never prompts, responses, or book data. Goodbooks source pools are trimmed from
120 to 100 candidates (24 judged targets plus 76 seeded distractors). Books and
Kindle pools have 40 candidates with 8 targets in the short-history test and
24 targets in the separate Kindle comparison with 25 prior ratings. The
public benchmark candidates intentionally omit release dates to avoid feeding
possibly post-cutoff publication metadata to the prompt.
"""

from __future__ import annotations

import argparse
from hashlib import sha256
import json
import math
from pathlib import Path
import random
import sys
from typing import Any, Mapping, NamedTuple, Sequence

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
    TASTE_ARM,
    LocalOllama,
    _aggregate as aggregate_prompt_records,
    _checkpoint_record_key,
    _outcomes,
    append_checkpoint,
    deterministic_shuffled_history,
    implementation_digest,
    prediction_output_schema,
    ranking_metrics,
    read_checkpoint,
    run_prediction_arm,
)
from evaluate_judged_transfer import prepare as prepare_judged_trials
from evaluate_reader_ranking import _mixed_pool, _vectors, summarize
from goodbooks_data import FILE_DIGESTS
from reader_model_data import REVIEW_DIGESTS, Trial, goodbooks_trials, review_trials


SCRIPT_POLICY = 5
POOL_POLICY = "goodbooks-first-24-plus-76-seeded-unjudged-v1"
REVIEW_POOL_POLICY = "reviews-first-8-plus-32-seeded-precutoff-inventory-v1"
KINDLE_HISTORY_POLICY = "kindle-last-25-first-24-plus-16-peer-choices-v1"
DEFAULT_SEED = 2612
DEFAULT_PROFILES = 2
DEFAULT_BOOTSTRAP = 2000
GOODBOOKS_TARGETS = 24
GOODBOOKS_SOURCE_POOL = 120
GOODBOOKS_POOL = 100
REVIEW_POOL = 40
PREDICTION_ARMS = ("full_history", "taste_v2", "shuffled_taste_v2")


class _Pool(NamedTuple):
    history: int
    targets: int
    size: int
    source_size: int
    policy: str


_REVIEW = _Pool(10, 8, REVIEW_POOL, REVIEW_POOL, REVIEW_POOL_POLICY)
POOLS = {
    "goodbooks": _Pool(25, GOODBOOKS_TARGETS, GOODBOOKS_POOL, GOODBOOKS_SOURCE_POOL, POOL_POLICY),
    "books": _REVIEW,
    "kindle": _REVIEW,
    "kindle25": _Pool(25, 24, REVIEW_POOL, REVIEW_POOL, KINDLE_HISTORY_POLICY),
}


def _trim_goodbooks_trial(trial: Trial, seed: int) -> Trial:
    """Keep 24 targets and 76 seeded distractors, preserving source pool order."""
    if (
        len(trial.target) != GOODBOOKS_TARGETS
        or len(trial.pool) != GOODBOOKS_SOURCE_POOL
        or len(set(trial.pool)) != len(trial.pool)
    ):
        raise ValueError("Goodbooks trials need 24 targets and a unique 120-book pool")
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
    if dataset not in POOLS:
        raise ValueError("Unknown transfer dataset")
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
    elif dataset == "kindle25":
        spec = POOLS[dataset]
        groups, catalog, _ = prepare_judged_trials(data_dir, (phase,))
        eligible = [t for t in groups[phase] if len(t.target) == spec.targets]
        population = [k for t in eligible for _, k, _ in t.target]
        selected = []
        for index, t in enumerate(eligible[skip:skip + profiles], start=skip + 1):
            # Exclude every prior work from the pool before masking older
            # history. Sampling does not use target ratings or the run limit.
            pool = _mixed_pool(
                t.history, t.target, catalog, population, random.Random(seed + index),
                extra=spec.size - spec.targets,
            )
            selected.append(Trial(t.history[-spec.history:], t.target, pool))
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
        helper_arm = TASTE_ARM
    elif name == "shuffled_taste_v2":
        history = deterministic_shuffled_history(history, seed)
        profile = build_taste_profile(history, [])
        helper_arm = TASTE_ARM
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


def _prediction_batch_summary(
    predictions: Mapping[int, tuple[float, float]],
    diagnostics: Mapping[str, int],
    expected: int,
) -> dict[str, Any]:
    valid = len(predictions)
    if valid > expected:
        raise ValueError("Prediction count exceeds the candidate pool")
    status = "complete" if valid == expected else "partial" if valid else "no_valid"
    return {
        "status": status,
        "expected_predictions": expected,
        "valid_predictions": valid,
        "missing_or_invalid_predictions": expected - valid,
        "coverage": valid / expected if expected else 0.0,
        "diagnostics": dict(diagnostics),
    }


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


def _matched_errors(
    outcomes: Mapping[int, float], forecasts: Mapping[str, Mapping[int, float]]
) -> tuple[int, dict[str, float | None]]:
    """Compare star errors on the same judged books, even after partial responses."""
    common = sorted(set(outcomes).intersection(*forecasts.values()))
    return len(common), {
        name: math.fsum(abs(values[i] - outcomes[i]) for i in common) / len(common) if common else None
        for name, values in forecasts.items()
    }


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
    forecasts: dict[str, dict[int, float]] = {}
    prediction_batches: dict[str, dict[str, Any]] = {}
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
        prediction_batches[name] = _prediction_batch_summary(
            values, parse_failures, len(candidates)
        )
        rating_values = {candidate_id: value[0] for candidate_id, value in values.items()}
        forecasts[name] = rating_values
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
    # Do not feed each arm's own (possibly different) MAE denominator
    # into a paired test. Retain those raw MAEs as descriptive diagnostics.
    matched, errors = _matched_errors(outcomes, forecasts)
    for name, error in errors.items():
        prediction_metrics[name]["prediction_mae_matched"] = error
        paired_quality = {
            k: v for k, v in prediction_metrics[name].items() if k != "prediction_mae_judged"
        }
        for strength in ("half", "full"):
            metrics[f"v6_{name}_{strength}"].update(paired_quality)
        if name == "full_history":
            metrics["v5_full_history_full"].update(paired_quality)
    return {
        "profile_number": profile_number,
        "pool_size": len(candidates),
        "judged_pool_size": len(outcomes),
        "matched_judged_count": matched,
        "arms": metrics,
        "prediction_quality": prediction_metrics,
        "prediction_batches": prediction_batches,
        "call_stats": call_stats,
        "failure_diagnostics": diagnostics,
    }


def _trial_input_payload(
    trial: Trial, catalog: Mapping[str, Mapping[str, Any]]
) -> dict[str, Any]:
    keys = sorted(
        set(trial.pool)
        | {key for _stamp, key, _rating in trial.history}
        | {key for _stamp, key, _rating in trial.target}
    )
    missing = [key for key in keys if key not in catalog]
    if missing:
        raise ValueError("Selected trial metadata is incomplete")
    return {
        "history": [list(event) for event in trial.history],
        "target": [list(event) for event in trial.target],
        "pool": list(trial.pool),
        "metadata": {key: catalog[key] for key in keys},
    }


def _trial_input_digest(
    trial: Trial, catalog: Mapping[str, Mapping[str, Any]]
) -> str:
    encoded = json.dumps(
        _trial_input_payload(trial, catalog),
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    ).encode()
    return sha256(encoded).hexdigest()


def _selected_inputs_digest(
    trials: Sequence[Trial], catalog: Mapping[str, Mapping[str, Any]]
) -> str:
    encoded = json.dumps(
        [_trial_input_payload(trial, catalog) for trial in trials],
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    ).encode()
    return sha256(encoded).hexdigest()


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
    selected_inputs_digest: str,
) -> str:
    files = FILE_DIGESTS if dataset == "goodbooks" else REVIEW_DIGESTS
    spec = POOLS[dataset]
    prompt_digest = sha256(
        (INSTRUCTIONS + "\n\0\n" + TASTE_INSTRUCTIONS).encode()
    ).hexdigest()
    schema_digest = sha256(
        json.dumps(OUTPUT_SCHEMA, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    payload = {
        "dataset": dataset,
        "dataset_files": files,
        "selected_inputs_sha256": selected_inputs_digest,
        "phase": phase,
        "profiles": profiles,
        "skip": skip,
        "seed": seed,
        "bootstrap": bootstrap,
        "prediction_arms": list(arms),
        "pool_policy": spec.policy,
        "history_size": spec.history,
        "source_pool_size": spec.source_size,
        "pool_size": spec.size,
        "batch_count_per_arm": 1,
        "context_size": LARGE_CONTEXT_SIZE,
        "output_schema": prediction_output_schema(spec.size),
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
        "implementation": implementation_digest(
            "evaluate_prompt_transfer.py", "evaluate_reader_model.py",
            "evaluate_judged_transfer.py", "evaluate_long_discovery.py",
        ),
    }
    return sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _validate_checkpoint_record(
    record: Mapping[str, Any],
    *,
    fingerprint: str,
    phase: str,
    profile_number: int,
    profile_digest: str,
    arms: Sequence[str],
    pool_size: int,
    judged_pool_size: int,
) -> None:
    """Reject matching-fingerprint checkpoint rows that are semantically incomplete."""
    matched = record.get("matched_judged_count")
    if (
        record.get("fingerprint") != fingerprint
        or record.get("phase") != phase
        or record.get("profile_number") != profile_number
        or record.get("profile_digest") != profile_digest
        or record.get("pool_size") != pool_size
        or record.get("judged_pool_size") != judged_pool_size
        or type(matched) is not int
        or not 0 <= matched <= judged_pool_size
    ):
        raise ValueError(
            f"Checkpoint record identity or counts are invalid for profile {profile_number}"
        )

    expected_metric_arms = {"v5_no_llm", "v6_no_llm"}
    for name in arms:
        expected_metric_arms.update(
            {f"v6_{name}_half", f"v6_{name}_full"}
        )
    if "full_history" in arms:
        expected_metric_arms.add("v5_full_history_full")
    metrics = record.get("arms")
    quality = record.get("prediction_quality")
    batches = record.get("prediction_batches")
    call_stats = record.get("call_stats")
    diagnostics = record.get("failure_diagnostics")
    if (
        not isinstance(metrics, Mapping)
        or not expected_metric_arms <= set(metrics)
        or any(
            not isinstance(metrics.get(name), Mapping)
            or not {
                "hits",
                "five_star_hits",
                "low",
                "judged",
                "net_hits",
                "new_author_books",
                "new_author_hits",
                "new_author_low",
                "outside_hits",
                "outside_books",
                "any_hit",
                "first_hit",
                "auc",
                "avoid_low_auc",
                "five_star_auc",
                "familiar_author_auc",
                "new_author_auc",
                "outside_auc",
            } <= set(metrics[name])
            for name in expected_metric_arms
            if isinstance(metrics, Mapping) and name in metrics
        )
        or not isinstance(quality, Mapping)
        or not set(arms) <= set(quality)
        or not isinstance(batches, Mapping)
        or not set(arms) <= set(batches)
        or not isinstance(call_stats, Mapping)
        or not set(arms) <= set(call_stats)
        or not isinstance(diagnostics, Mapping)
        or not set(arms) <= set(diagnostics)
    ):
        raise ValueError(
            f"Checkpoint record is incomplete for profile {profile_number}"
        )
    for name in arms:
        quality_row = quality[name]
        batch = batches[name]
        calls = call_stats[name]
        if (
            not isinstance(quality_row, Mapping)
            or not {
                "prediction_mae_judged",
                "prediction_mae_matched",
                "prediction_coverage_pool",
                "prediction_coverage_judged",
            } <= set(quality_row)
            or not isinstance(batch, Mapping)
            or not isinstance(batch.get("diagnostics"), Mapping)
            or not isinstance(calls, Mapping)
            or calls.get("calls") != 1
            or type(calls.get("successful_calls")) is not int
            or calls["successful_calls"] not in {0, 1}
            or not {
                "successful_calls",
                "failure_counts",
                "output_limit_count",
                "input_bytes",
                "latencies_ms",
            } <= set(calls)
            or not isinstance(calls.get("latencies_ms"), list)
            or len(calls["latencies_ms"]) != 1
            or type(calls.get("input_bytes")) is not int
            or calls["input_bytes"] < 0
            or not isinstance(diagnostics[name], Mapping)
        ):
            raise ValueError(
                f"Checkpoint arm data is incomplete for profile {profile_number}"
            )
        valid = batch.get("valid_predictions")
        expected = batch.get("expected_predictions")
        missing = batch.get("missing_or_invalid_predictions")
        error = quality_row["prediction_mae_matched"]
        if (
            (matched == 0 and error is not None)
            or (matched > 0 and (type(error) not in (float, int) or not 0 <= error <= 5))
            or any(
                metrics[f"v6_{name}_{strength}"].get("prediction_mae_matched", -1) != error
                for strength in ("full", "half")
            )
        ):
            raise ValueError(f"Invalid matched prediction error for profile {profile_number}")
        if (
            expected != pool_size
            or type(valid) is not int
            or not 0 <= valid <= expected
            or missing != expected - valid
            or batch.get("status")
            != ("complete" if valid == expected else "partial" if valid else "no_valid")
            or not isinstance(batch.get("coverage"), (int, float))
            or not isinstance(quality_row.get("prediction_coverage_pool"), (int, float))
            or not isinstance(quality_row.get("prediction_coverage_judged"), (int, float))
            or not 0 <= quality_row["prediction_coverage_judged"] <= 1
            or not matched <= round(quality_row["prediction_coverage_judged"] * judged_pool_size) <= valid
            or not math.isclose(batch["coverage"], valid / expected)
            or not math.isclose(
                float(quality_row["prediction_coverage_pool"]), valid / expected
            )
        ):
            raise ValueError(
                f"Checkpoint prediction counts are invalid for profile {profile_number}"
            )


def _aggregate(
    records: Sequence[Mapping[str, Any]], *, phase: str, bootstrap: int
) -> dict[str, Any]:
    summaries = aggregate_prompt_records(
        [
            {
                "phase": phase,
                "arms": record.get("arms", {}),
                "call_stats": record.get("call_stats", {}),
                "failure_diagnostics": record.get("failure_diagnostics", {}),
                "historical_relevance": {},
            }
            for record in records
        ],
        phase,
    )
    quality = aggregate_prompt_records(
        [
            {"phase": phase, "arms": record.get("prediction_quality", {})}
            for record in records
        ],
        phase,
    )["arms"]
    metrics = summaries["arms"]
    arm_names = sorted(metrics)
    for field, summary in (("arms", metrics), ("prediction_quality", quality)):
        for name in {
            key for record in records for key in (record.get(field) or {})
        }:
            keys = {
                key
                for record in records
                for key in (record.get(field) or {}).get(name, {})
            }
            summary.setdefault(name, {"profiles": 0})
            for key in keys:
                summary[name].setdefault(key, None)

    paired: dict[str, Any] = {}
    pairs = [
        ("v6_no_llm", name)
        for name in arm_names
        if name.startswith("v6_") and name != "v6_no_llm"
    ]
    for strength in ("half", "full"):
        full = f"v6_full_history_{strength}"
        taste = f"v6_taste_v2_{strength}"
        shuffled = f"v6_shuffled_taste_v2_{strength}"
        if full in arm_names and taste in arm_names:
            pairs.append((full, taste))
        if taste in arm_names and shuffled in arm_names:
            pairs.append((shuffled, taste))
    if "v5_no_llm" in arm_names and "v5_full_history_full" in arm_names:
        pairs.append(("v5_no_llm", "v5_full_history_full"))
    arm_records = [record.get("arms", {}) for record in records]
    for baseline, challenger in pairs:
        if not all(baseline in row and challenger in row for row in arm_records):
            continue
        paired[f"{challenger}_vs_{baseline}"] = summarize(
            arm_records, bootstrap, (baseline, challenger)
        )

    call_stats = summaries["call_totals"]
    for stats in call_stats.values():
        stats["prompt_bytes"] = stats.pop("input_bytes", 0)
        stats["provider_failure_counts"] = stats.pop("failure_counts", {})
    batch_summaries: dict[str, Any] = {}
    prediction_arm_names = sorted(
        {name for record in records for name in (record.get("prediction_batches") or {})}
    )
    for name in prediction_arm_names:
        batches = [
            (record.get("prediction_batches") or {})[name]
            for record in records
            if name in (record.get("prediction_batches") or {})
        ]
        diagnostic_counts: dict[str, int] = {}
        for batch in batches:
            for key, value in (batch.get("diagnostics") or {}).items():
                diagnostic_counts[key] = diagnostic_counts.get(key, 0) + int(value)
        expected_count = sum(int(batch.get("expected_predictions") or 0) for batch in batches)
        valid_count = sum(int(batch.get("valid_predictions") or 0) for batch in batches)
        batch_summaries[name] = {
            "complete_batches": sum(batch.get("status") == "complete" for batch in batches),
            "partial_batches": sum(batch.get("status") == "partial" for batch in batches),
            "no_valid_batches": sum(batch.get("status") == "no_valid" for batch in batches),
            "expected_predictions": expected_count,
            "valid_predictions": valid_count,
            "missing_or_invalid_predictions": sum(
                int(batch.get("missing_or_invalid_predictions") or 0) for batch in batches
            ),
            "coverage": valid_count / expected_count if expected_count else 0.0,
            "diagnostics": diagnostic_counts,
        }
    return {
        "phase": phase,
        "profiles_completed": len(records),
        "matched_judged_count": sum(record.get("matched_judged_count", 0) for record in records),
        "profiles_with_matches": sum(record.get("matched_judged_count", 0) > 0 for record in records),
        "arms": metrics,
        "prediction_quality": quality,
        "prediction_batches": batch_summaries,
        "paired_differences": paired,
        "call_stats": call_stats,
        "failure_diagnostics": summaries["failure_diagnostics"],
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
    if dataset not in POOLS:
        raise ValueError("Unknown transfer dataset")
    if not trials or not arms or len(set(arms)) != len(arms):
        raise ValueError("At least one trial and unique prediction arms are required")
    if TASTE_ARM != "taste_v2":
        raise ValueError("This study requires the taste-v2 prompt policy")
    if set(arms) - set(PREDICTION_ARMS):
        raise ValueError("Unsupported prediction arm")
    if phase not in {"development", "validation"} or bootstrap < 0 or skip < 0:
        raise ValueError("Invalid phase, bootstrap or skip")
    if ollama.context_size != LARGE_CONTEXT_SIZE:
        raise ValueError("Prompt transfer requires the explicit 32768 context")
    spec = POOLS[dataset]
    expected_history, expected_pool, expected_targets = spec.history, spec.size, spec.targets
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
    selected_inputs_digest = _selected_inputs_digest(trials, catalog)
    fingerprint = _fingerprint(
        dataset=dataset,
        phase=phase,
        profiles=len(trials),
        skip=skip,
        seed=seed,
        bootstrap=bootstrap,
        arms=arms,
        model_digest=model["digest"],
        selected_inputs_digest=selected_inputs_digest,
    )
    existing = read_checkpoint(checkpoint, fingerprint) if checkpoint else {}
    records = []
    for index, trial in enumerate(trials, 1):
        profile_number = skip + index
        key = _checkpoint_record_key(phase, profile_number, fingerprint)
        profile_digest = _trial_input_digest(trial, catalog)
        if key in existing:
            cached = existing[key]
            _validate_checkpoint_record(
                cached,
                fingerprint=fingerprint,
                phase=phase,
                profile_number=profile_number,
                profile_digest=profile_digest,
                arms=arms,
                pool_size=expected_pool,
                judged_pool_size=expected_targets,
            )
            records.append(cached)
            continue
        record = {
            "fingerprint": fingerprint,
            "profile_digest": profile_digest,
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
        _validate_checkpoint_record(
            record,
            fingerprint=fingerprint,
            phase=phase,
            profile_number=profile_number,
            profile_digest=profile_digest,
            arms=arms,
            pool_size=expected_pool,
            judged_pool_size=expected_targets,
        )
        records.append(record)
        if checkpoint:
            append_checkpoint(checkpoint, record)
    report = _aggregate(records, phase=phase, bootstrap=bootstrap)
    report.update(
        {
            "dataset": dataset,
            "model": model,
            "taste_policy": TASTE_POLICY_VERSION,
            "fingerprint": fingerprint,
            "history_size": spec.history,
            "pool_size": spec.size,
            "source_pool_size": spec.source_size,
            "pool_policy": spec.policy,
            "judged_target_count": expected_targets,
            "sampled_unjudged_count": expected_pool - expected_targets,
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
    parser.add_argument("--dataset", choices=tuple(POOLS), default="goodbooks")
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
