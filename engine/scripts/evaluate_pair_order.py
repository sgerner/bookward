#!/usr/bin/env python3
"""Compare one versus two local requests for the two orders of a book pair."""

from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import platform
import random
import statistics
import sys
import tempfile
import time
from typing import Any, Mapping, Sequence

import httpx
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

import afterword_engine.book_reference as book_reference
import afterword_engine.llm_reranker as pairwise
import afterword_engine.open_catalog as open_catalog
import afterword_engine.ranking as ranking
import afterword_engine.reader_model as reader_model
from afterword_engine.book_reference import load_book_reference
from afterword_engine.discovery_slate import diversify_discovery_slate
from afterword_engine.embeddings import LocalHashingEmbedder
from afterword_engine.lexical import document
from afterword_engine.llm_reranker import (
    apply_pairwise_preferences, build_pairwise_rerank_prompt,
    select_pairwise_comparisons, shuffle_pairwise_comparisons,
)
from afterword_engine.open_catalog import load_open_catalog
from afterword_engine.read_profile import prepare_read_profile
from afterword_engine.reader_model import load_reader_model
from evaluate_reader_prompts import implementation_digest, pairwise_output_schema, parse_pairwise_response
from evaluate_reader_ranking import _rows
from goodbooks_data import FILE_DIGESTS, verify_file
from reader_model_data import goodbooks_trials

POLICY, MODEL_ID = "ab-cpu-pair-order-v1", "qwen3.5:9b"
MODEL_MANIFEST_SHA256 = "6488c96fa5faab64bb65cbd30d4289e20e6130ef535a93ef9a49f42eda893ea7"
MODEL_FILE_SHA256 = "dec52a44569a2a25341c4e4d3fee25846eed4f6f0b936278e3a3c900bb99d37c"
EARLIER_PROMPT_READERS, PRIOR_PREDICTION_READERS = 192, 240
VALIDATION_START, VALIDATION_READERS = EARLIER_PROMPT_READERS + PRIOR_PREDICTION_READERS, 192
HISTORY, TARGETS, TOP, MAX_HISTORY = 25, 24, 24, 15
SEED, PAIR_SEED_OFFSET, BOOTSTRAP_DRAWS = 2612, 91_003, 2_000
CONTEXT, OUTPUT_MARGIN = 8192, 256
PAIRED_TOKENS = pairwise.PAIRWISE_MAX_OUTPUT_TOKENS
SPLIT_TOKENS = PAIRED_TOKENS // 2
PAIR_FIELDS = (
    "selected_pairs", "base_order_agreement", "reversal_agreement",
    "orientation_disagreement", "abstain", "missing", "same_label_A", "same_label_B",
    "unequal_star_pairs", "base_higher_rating_correct",
    "higher_rating_correct_with_base_fallback", "confirmed_unequal_pairs",
    "confirmed_higher_rating_correct", "forward_a", "forward_b", "forward_uncertain",
    "forward_missing", "reverse_a", "reverse_b", "reverse_uncertain", "reverse_missing",
    "applied_swaps", "variety_reordered_items",
)


def _sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False).encode("utf-8")


def registration(profiles: int, data: Mapping[str, str], model_sha: str,
                 server_sha: str) -> dict[str, Any]:
    return {
        "policy": POLICY,
        "data": {"release": "Goodbooks-10k-v1", "sha256": dict(data)},
        "sample": {"phase": "validation", "start": VALIDATION_START,
                   "profiles": profiles, "history": HISTORY, "targets": TARGETS,
                   "screened_prior_validation_readers": VALIDATION_START,
                   "earlier_prompt_readers": EARLIER_PROMPT_READERS,
                   "prior_prediction_readers": PRIOR_PREDICTION_READERS},
        "ranker": {"embedding": "hashing-768", "exact_words": True,
                   "semantic_interests": False, "reader_interests": True,
                   "calibrated_topics": True, "publication_era": False,
                   "personal_confidence_recovery": False},
        "pairs": {"top_k": TOP, "visible_k": pairwise.PAIRWISE_VISIBLE_K,
                  "max_pairs": pairwise.PAIRWISE_MAX_PAIRS,
                  "max_score_gap": pairwise.PAIRWISE_MAX_SCORE_GAP},
        "prompt": {"history_items": MAX_HISTORY, "context_tokens": CONTEXT,
                   "paired_tokens": PAIRED_TOKENS, "split_tokens_each": SPLIT_TOKENS,
                   "opaque_ids": True, "split_uses_separate_contexts": True},
        "randomization": {"seed": SEED, "pair_seed_offset": PAIR_SEED_OFFSET,
                          "reader_counterbalanced_arm_order": True,
                          "randomized_split_request_order": True},
        "model": {"id": MODEL_ID, "manifest_sha256": MODEL_MANIFEST_SHA256,
                  "file_sha256": model_sha},
        "service": {"transport": "local Unix socket", "runtime": "llama.cpp",
                    "server_file_sha256": server_sha, "device": "cpu",
                    "threads": 6, "context": CONTEXT, "parallel": 1,
                    "timeout_seconds": 600, "temperature": 0},
        "references": {"book": book_reference.REFERENCE_SHA256,
                       "reader_model": reader_model.MODEL_SHA256,
                       "open_catalog": open_catalog.CATALOG_SHA256,
                       "library_subjects": open_catalog.SUBJECTS_SHA256},
        "estimand": {"primary": "split-minus-paired pooled unequal-star accuracy",
                     "fallback": "base order remains in denominator",
                     "reader_cluster_bootstrap_draws": BOOTSTRAP_DRAWS,
                     "larger_study_gate": ">=100 unequal pairs, gain >=0.02, both lower bounds >0"},
        "runtime": {"python": sys.version, "platform": platform.platform(),
                    "machine": platform.machine(), "numpy": np.__version__,
                    "httpx": httpx.__version__},
        # Identity changes alone can alter the pool and selected comparisons.
        "source_sha256": implementation_digest(Path(__file__).name),
        "runner_sha256": _sha(Path(__file__)),
    }


def _data_fingerprints(directory: Path) -> dict[str, str]:
    for name in FILE_DIGESTS:
        verify_file(directory, name)
    return dict(FILE_DIGESTS)


def _validation_window(trials: Sequence[Any], profiles: int) -> list[Any]:
    if type(profiles) is not int or not 1 <= profiles <= VALIDATION_READERS:
        raise ValueError("Validation profiles must be between 1 and 192")
    stop = VALIDATION_START + profiles
    if len(trials) < stop:
        raise ValueError("Pinned validation cohort is shorter than the registered window")
    return list(trials[VALIDATION_START:stop])


def _prepare_case(trial: Any, catalog: Mapping[str, Mapping[str, Any]], embedder: Any,
                  reference: Any, model: Any, public_catalog: Any, index: int) -> dict[str, Any]:
    if len(trial.history) != HISTORY or len(trial.target) != TARGETS:
        raise ValueError("Expected 25 prior ratings and 24 held-out targets")
    labels = {key: float(rating) for _, key, rating in trial.target}
    keys = [key for key in trial.pool if key in labels]
    if len(labels) != TARGETS or len(keys) != TARGETS or set(keys) != set(labels):
        raise ValueError("Held-out works must be distinct and present in the mixed pool")
    rated, candidates = _rows(
        trial.history, [(None, key, None) for key in keys], catalog, True,
    )
    read_vectors = embedder._embed_numpy_sync([
        document({"title": row["title"], "author": row["author"], "rating": None})
        for row in rated
    ])
    candidate_vectors = embedder._embed_numpy_sync([document(catalog[key]) for key in keys])
    profile = prepare_read_profile(rated, read_vectors, exact_words=True, semantic_interests=False)
    ranked = ranking.rank_candidates_with_profile(
        profile, candidates, candidate_vectors, publication_era=False,
        book_reference=reference, reader_model=model, reader_interests=True,
        open_catalog=public_catalog, calibrated_topics=True,
    )
    ordered = sorted(ranked, key=lambda item: -float(item["score"]))
    if len(ordered) != TARGETS or len({int(item["id"]) for item in ordered}) != TARGETS:
        raise ValueError("v7 ranker returned an incomplete judged slate")
    outcomes = {i: labels[key] for i, key in enumerate(keys, 1)}
    vectors = {i: candidate_vectors[i - 1] for i in range(1, TARGETS + 1)}
    base, _ = diversify_discovery_slate(ordered, vectors)
    return {"sample_index": index, "rated": rated, "ordered": ordered,
            "outcomes": outcomes, "vectors": vectors, "base": base}


def _hits(order: Sequence[Mapping[str, Any]], labels: Mapping[int, float]) -> dict[str, int]:
    ratings = [labels[int(item["id"])] for item in order[:8] if int(item["id"]) in labels]
    return {"high_at8": sum(value >= 4 for value in ratings),
            "low_at8": sum(value <= 2 for value in ratings), "judged_at8": len(ratings)}


def _decision_map(decisions: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    return {str(item["comparison_id"]): str(item["choice"]).upper() for item in decisions
            if item.get("comparison_id") and str(item.get("choice", "")).upper()
            in {"A", "B", "UNCERTAIN"}}


def _pair_diagnostics(pairs: Sequence[Mapping[str, Any]],
                      decisions: Sequence[Mapping[str, Any]],
                      labels: Mapping[int, float]) -> dict[str, int]:
    by_id = _decision_map(decisions)
    counts: Counter[str] = Counter()
    unequal = correct = base_correct = confirmed = confirmed_correct = 0
    for pair in pairs:
        f_id, r_id = str(pair.get("forward_comparison_id") or ""), str(pair.get("reverse_comparison_id") or "")
        forward, reverse = by_id.get(f_id), by_id.get(r_id)
        first, second = int(pair["first_id"]), int(pair["second_id"])
        status, winner = "missing", first
        if forward is not None and reverse is not None:
            if "UNCERTAIN" in {forward, reverse}:
                status = "abstain"
            else:
                a_id = first if pair.get("forward_first_is_a", True) else second
                b_id = second if a_id == first else first
                f_winner = a_id if forward == "A" else b_id
                r_winner = b_id if reverse == "A" else a_id
                if f_winner != r_winner:
                    status = "orientation_disagreement"
                elif f_winner == first:
                    status = "base_order_agreement"
                else:
                    status, winner = "reversal_agreement", second
        counts[status] += 1
        if forward in {"A", "B"} and reverse == forward:
            counts["same_label_" + forward] += 1
        left, right = labels.get(first), labels.get(second)
        if left is None or right is None or left == right:
            continue
        unequal += 1
        correct += int(winner == (first if left > right else second))
        base_correct += int(left > right)
        if status in {"base_order_agreement", "reversal_agreement"}:
            confirmed += 1
            confirmed_correct += int(winner == (first if left > right else second))
    result = {name: counts[name] for name in (
        "base_order_agreement", "reversal_agreement", "orientation_disagreement",
        "abstain", "missing", "same_label_A", "same_label_B",
    )}
    result.update({
        "selected_pairs": len(pairs), "unequal_star_pairs": unequal,
        "base_higher_rating_correct": base_correct,
        "higher_rating_correct_with_base_fallback": correct,
        "confirmed_unequal_pairs": confirmed,
        "confirmed_higher_rating_correct": confirmed_correct,
        "base_higher_rating_accuracy": base_correct / unequal if unequal else None,
        "higher_rating_accuracy_with_base_fallback": correct / unequal if unequal else None,
        "confirmed_higher_rating_accuracy": confirmed_correct / confirmed if confirmed else None,
    })
    for orientation in ("forward", "reverse"):
        for choice in ("A", "B", "UNCERTAIN"):
            result[orientation + "_" + choice.lower()] = sum(
                by_id.get(str(pair.get(orientation + "_comparison_id") or "")) == choice
                for pair in pairs
            )
        result[orientation + "_missing"] = sum(
            str(pair.get(orientation + "_comparison_id") or "") not in by_id for pair in pairs
        )
    return result


def _orient(pair: Mapping[str, Any], orientation: str) -> dict[str, Any]:
    result = dict(pair)
    result.pop("reverse_comparison_id" if orientation == "forward" else "forward_comparison_id", None)
    return result


def _orientation_messages(messages: Sequence[Mapping[str, str]],
                          pairs: Sequence[Mapping[str, Any]], orientation: str) -> list[dict[str, str]]:
    if orientation not in {"forward", "reverse"} or len(messages) != 2:
        raise ValueError("Unexpected production prompt shape")
    try:
        payload = json.loads(messages[1]["content"])
    except (KeyError, TypeError, ValueError):
        raise ValueError("Production prompt is not JSON") from None
    field = orientation + "_comparison_id"
    ids = {str(pair.get(field) or "") for pair in pairs}
    entries = payload.get("comparisons") if isinstance(payload, dict) else None
    kept = [item for item in entries or [] if isinstance(item, dict) and item.get("comparison_id") in ids]
    if "" in ids or len(kept) != len(ids):
        raise ValueError("Production prompt lacks an orientation")
    payload = {**payload, "comparisons": kept}
    return [dict(messages[0]), {"role": "user", "content": json.dumps(payload, ensure_ascii=False)}]


def _call(client: Any, messages: Sequence[Mapping[str, str]],
          pairs: Sequence[Mapping[str, Any]], orientation: str | None,
          seed: int, max_tokens: int) -> tuple[list[dict[str, str]], dict[str, Any], dict[str, int]]:
    size = sum(len(message["content"].encode("utf-8")) for message in messages)
    stats = {"input_bytes": size, "max_tokens": max_tokens, "prompt_tokens": None,
             "completion_tokens": None, "elapsed_ms": 0.0, "failure": ""}
    if size + max_tokens + OUTPUT_MARGIN > CONTEXT:
        stats["failure"] = "context_bound"
        return [], stats, {"context_bound": 1}
    expected = list(pairs) if orientation is None else [_orient(pair, orientation) for pair in pairs]
    request = {
        "model": MODEL_ID, "temperature": 0, "seed": seed,
        "messages": [dict(message) for message in messages], "max_tokens": max_tokens,
        "response_format": {"type": "json_schema", "json_schema": {
            "name": "pairwise_comparisons", "strict": True,
            "schema": pairwise_output_schema(expected),
        }},
    }
    started = time.perf_counter()
    try:
        response = client.post("/v1/chat/completions", json=request, timeout=600)
    except httpx.HTTPError as error:
        stats["elapsed_ms"] = (time.perf_counter() - started) * 1000
        stats["failure"] = "transport_" + type(error).__name__
        return [], stats, {stats["failure"]: 1}
    stats["elapsed_ms"] = (time.perf_counter() - started) * 1000
    if response.status_code != 200:
        stats["failure"] = "http_" + str(int(response.status_code))
        return [], stats, {stats["failure"]: 1}
    try:
        body = response.json()
    except (TypeError, ValueError):
        stats["failure"] = "invalid_response_json"
        return [], stats, {"invalid_response_json": 1}
    if not isinstance(body, Mapping):
        stats["failure"] = "invalid_response_shape"
        return [], stats, {"invalid_response_shape": 1}
    usage = body.get("usage") if isinstance(body.get("usage"), Mapping) else {}
    for field in ("prompt_tokens", "completion_tokens"):
        value = usage.get(field)
        if type(value) is int and value >= 0:
            stats[field] = value
    choices = body.get("choices") if isinstance(body, Mapping) else None
    choice = choices[0] if isinstance(choices, list) and choices else None
    if not isinstance(choice, Mapping):
        stats["failure"] = "missing_choice"
        return [], stats, {"missing_choice": 1}
    if choice.get("finish_reason") in ("length", "max_tokens"):
        stats["failure"] = "truncated"
        return [], stats, {"truncated": 1}
    message = choice.get("message")
    content = message.get("content") if isinstance(message, Mapping) else None
    if not isinstance(content, str):
        stats["failure"] = "missing_content"
        return [], stats, {"missing_content": 1}
    decisions, diagnostics = parse_pairwise_response(content, expected)
    # Preserve valid answers to other comparisons. Each swap still requires
    # two valid orientations agreeing on the same book.
    if diagnostics:
        stats["failure"] = "parse_diagnostic"
    return decisions, stats, {"parse_" + key: value for key, value in diagnostics.items()}


def _arm(ordered: Sequence[Mapping[str, Any]], vectors: Mapping[int, Any],
         labels: Mapping[int, float], pairs: Sequence[Mapping[str, Any]],
         decisions: Sequence[Mapping[str, Any]], calls: Sequence[Mapping[str, Any]],
         errors: Mapping[str, int]) -> dict[str, Any]:
    reranked, apply_info = apply_pairwise_preferences(
        ordered, pairs, decisions, top_k=TOP, max_score_gap=pairwise.PAIRWISE_MAX_SCORE_GAP,
    )
    slate, variety_info = diversify_discovery_slate(reranked, vectors)
    counts = _pair_diagnostics(pairs, decisions, labels)
    counts["applied_swaps"] = int(apply_info.get("swapped_count") or 0)
    counts["variety_reordered_items"] = int(variety_info.get("reordered_items") or 0)
    return {
        "hits": _hits(slate, labels), "pair": counts,
        "calls": {
            "count": len(calls),
            "input_bytes": sum(int(call.get("input_bytes") or 0) for call in calls),
            "prompt_tokens": sum(int(call.get("prompt_tokens") or 0) for call in calls),
            "completion_tokens": sum(int(call.get("completion_tokens") or 0) for call in calls),
            "known_prompt_token_calls": sum(call.get("prompt_tokens") is not None for call in calls),
            "known_completion_token_calls": sum(call.get("completion_tokens") is not None for call in calls),
            "elapsed_ms": sum(float(call.get("elapsed_ms") or 0) for call in calls),
            "request_latency_ms": [float(call.get("elapsed_ms") or 0) for call in calls],
            "failures": dict(Counter(call["failure"] for call in calls if call.get("failure"))),
            "parse_diagnostics": dict(errors),
        },
    }


def _run_reader(client: Any, case: Mapping[str, Any]) -> dict[str, Any]:
    pairs = select_pairwise_comparisons(
        case["ordered"], top_k=TOP, max_pairs=pairwise.PAIRWISE_MAX_PAIRS,
        max_score_gap=pairwise.PAIRWISE_MAX_SCORE_GAP, visible_k=pairwise.PAIRWISE_VISIBLE_K,
    )
    seed = SEED + PAIR_SEED_OFFSET + int(case["sample_index"])
    pairs = shuffle_pairwise_comparisons(pairs, seed=seed)
    arm_order = (["split", "paired"] if random.Random(str(seed) + ":arm-order").getrandbits(1)
                 else ["paired", "split"])
    labels, ordered, vectors = case["outcomes"], case["ordered"], case["vectors"]
    base = {"hits": _hits(case["base"], labels), "pair": _pair_diagnostics(pairs, [], labels)}
    results: dict[str, Any] = {}
    if not pairs:
        for name in ("paired", "split"):
            results[name] = _arm(ordered, vectors, labels, [], [], [], {})
    else:
        messages = build_pairwise_rerank_prompt(
            case["rated"], ordered, top_k=TOP, max_history_items=MAX_HISTORY,
            max_pairs=pairwise.PAIRWISE_MAX_PAIRS, comparisons=pairs,
        )
        orientations = [
            ("forward", _orientation_messages(messages, pairs, "forward")),
            ("reverse", _orientation_messages(messages, pairs, "reverse")),
        ]
        if random.Random(str(seed) + ":split-request-order").getrandbits(1):
            orientations.reverse()
        for arm in arm_order:
            if arm == "paired":
                decisions, stats, errors = _call(client, messages, pairs, None, seed, PAIRED_TOKENS)
                results[arm] = _arm(ordered, vectors, labels, pairs, decisions, [stats], errors)
            else:
                decisions, stats, errors = [], [], Counter()
                for orientation, prompt in orientations:
                    answer, usage, rejected = _call(
                        client, prompt, pairs, orientation, seed, SPLIT_TOKENS,
                    )
                    decisions.extend(answer)
                    stats.append(usage)
                    errors.update(rejected)
                results[arm] = _arm(ordered, vectors, labels, pairs, decisions, stats, errors)
    return {"sample_index": int(case["sample_index"]), "arm_execution_order": arm_order,
            "selected_pairs": len(pairs),
            "base": base, **results}


def _validate_record(record: Mapping[str, Any]) -> None:
    index = record.get("sample_index")
    if type(index) is not int or not VALIDATION_START <= index < VALIDATION_START + VALIDATION_READERS:
        raise ValueError("Invalid validation index")
    if record.get("arm_execution_order") not in (["paired", "split"], ["split", "paired"]):
        raise ValueError("Invalid arm order")
    selected = record.get("selected_pairs")
    if type(selected) is not int or not 0 <= selected <= pairwise.PAIRWISE_MAX_PAIRS:
        raise ValueError("Invalid selected pair count")
    for arm in ("base", "paired", "split"):
        result = record.get(arm)
        if not isinstance(result, Mapping) or not isinstance(result.get("hits"), Mapping):
            raise ValueError("Incomplete aggregate")
        pairs = result.get("pair")
        if not isinstance(pairs, Mapping) or pairs.get("selected_pairs") != selected:
            raise ValueError("Inconsistent pair count")
        unequal = pairs.get("unequal_star_pairs")
        if type(unequal) is not int or not 0 <= unequal <= selected:
            raise ValueError("Invalid unequal-pair denominator")
        for key in ("base_higher_rating_correct", "higher_rating_correct_with_base_fallback"):
            correct = pairs.get(key)
            if type(correct) is not int or not 0 <= correct <= unequal:
                raise ValueError("Invalid pair accuracy count")
        if arm != "base":
            base = record["base"]["pair"]
            if any(pairs[key] != base[key] for key in ("unequal_star_pairs", "base_higher_rating_correct")):
                raise ValueError("Arms must share the same base and denominator")
            calls = result.get("calls")
            expected = (1 if arm == "paired" else 2) if selected else 0
            if not isinstance(calls, Mapping) or calls.get("count") != expected:
                raise ValueError("Inconsistent call metrics")
        for name in ("high_at8", "low_at8", "judged_at8"):
            value = result["hits"].get(name)
            if type(value) is not int or not 0 <= value <= 8:
                raise ValueError("Invalid hit count")
        hits = result["hits"]
        if hits["judged_at8"] != 8 or hits["high_at8"] + hits["low_at8"] > 8:
            raise ValueError("Inconsistent counts for a fully judged slate")


def _private(path: Path) -> None:
    if not path.parent.exists():
        path.parent.mkdir(mode=0o700)
    if path.parent.is_symlink() or not path.parent.is_dir() or path.parent.stat().st_mode & 0o077:
        raise PermissionError("Checkpoint directory must have mode 0700")
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError("Checkpoint must be a regular file")
    if path.exists() and path.stat().st_mode & 0o077:
        raise PermissionError("Checkpoint must have mode 0600")


def _load(path: Path, run_id: str) -> dict[int, dict[str, Any]]:
    _private(path)
    records: dict[int, dict[str, Any]] = {}
    if not path.exists():
        return records
    with path.open(encoding="utf-8") as source:
        for line in source:
            if not line.endswith("\n"):
                raise ValueError("Incomplete checkpoint line")
            try:
                record = json.loads(line, parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))
            except (TypeError, ValueError):
                raise ValueError("Malformed checkpoint line") from None
            if not isinstance(record, dict):
                raise ValueError("Malformed checkpoint line")
            index = record.get("sample_index")
            if record.get("fingerprint") != run_id or type(index) is not int or index in records:
                raise ValueError("Checkpoint fingerprint, index, or uniqueness error")
            _validate_record(record)
            records[index] = record
    return records


def _atomic_json(path: Path, value: Any, *, lines: bool = False) -> None:
    _private(path)
    wire = "".join(
        json.dumps(value[index], sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"
        for index in sorted(value)
    ) if lines else json.dumps(value, sort_keys=True, indent=2, allow_nan=False) + "\n"
    fd, temporary_name = tempfile.mkstemp(prefix=".pair-order.", dir=path.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as target:
            target.write(wire)
            target.flush()
            os.fsync(target.fileno())
        os.replace(temporary_name, path)
    finally:
        try:
            Path(temporary_name).unlink()
        except FileNotFoundError:
            pass


def _checkpoint(path: Path, run_id: str, inputs: Mapping[str, Any]) -> dict[int, dict[str, Any]]:
    manifest = path.with_name(path.name + ".manifest.json")
    registration_value = {"fingerprint": run_id, "inputs": dict(inputs)}
    saved = _load(path, run_id)
    _private(manifest)
    if manifest.exists():
        try:
            existing = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise ValueError("Malformed checkpoint manifest") from None
        if existing != registration_value:
            raise ValueError("Manifest differs from this run")
    elif saved:
        raise ValueError("Missing checkpoint manifest")
    else:
        _atomic_json(manifest, registration_value)
    return saved


def _quantile(values: Sequence[float], q: float) -> float | None:
    if not len(values):
        return None
    return float(np.quantile(np.asarray(values, dtype=np.float64), q))


def _accuracy(record: Mapping[str, Any], arm: str) -> tuple[int, int]:
    pair = record[arm]["pair"]
    numerator = "base_higher_rating_correct" if arm == "base" else "higher_rating_correct_with_base_fallback"
    return int(pair.get(numerator) or 0), int(pair.get("unequal_star_pairs") or 0)


def _bootstrap_accuracy(records: Sequence[Mapping[str, Any]], left: str, right: str,
                        seed: int, draws: int = BOOTSTRAP_DRAWS) -> dict[str, Any]:
    counts = {arm: [_accuracy(record, arm) for record in records] for arm in (left, right)}
    den = {arm: sum(item[1] for item in counts[arm]) for arm in (left, right)}
    if not records or not all(den.values()):
        return {"delta": None, "ci95": None, "readers": len(records), "valid_draws": 0}
    pooled = {arm: sum(item[0] for item in counts[arm]) / den[arm] for arm in (left, right)}
    rng, values = np.random.default_rng(seed), []
    for _ in range(draws):
        sample = rng.integers(0, len(records), size=len(records))
        ratios = []
        for arm in (left, right):
            numerator = sum(counts[arm][int(i)][0] for i in sample)
            denominator = sum(counts[arm][int(i)][1] for i in sample)
            ratios.append(numerator / denominator if denominator else None)
        if None not in ratios:
            values.append(ratios[1] - ratios[0])
    return {"delta": pooled[right] - pooled[left],
            "ci95": [_quantile(values, .025), _quantile(values, .975)] if values else None,
            "readers": len(records), "draws": draws, "valid_draws": len(values),
            "left_pooled_accuracy": pooled[left], "right_pooled_accuracy": pooled[right],
            "ratio": "pooled correct / pooled unequal-star pairs; readers resampled as clusters"}


def _reader_mean(records: Sequence[Mapping[str, Any]], left: str, right: str,
                 metric: str, seed: int) -> dict[str, Any]:
    differences = np.asarray([
        record[right]["hits"][metric] - record[left]["hits"][metric] for record in records
    ], dtype=np.float64)
    if not len(differences):
        return {"delta": None, "ci95": None, "readers": 0}
    rng, samples = np.random.default_rng(seed), np.empty(BOOTSTRAP_DRAWS, dtype=np.float64)
    for index in range(BOOTSTRAP_DRAWS):
        sample = rng.integers(0, len(records), size=len(records))
        samples[index] = float(np.mean(differences[sample]))
    return {"delta": float(np.mean(differences)),
            "ci95": [_quantile(samples, .025), _quantile(samples, .975)],
            "readers": len(records), "draws": BOOTSTRAP_DRAWS}


def _pair_totals(records: Sequence[Mapping[str, Any]], arm: str) -> dict[str, Any]:
    result = {field: sum(int(record[arm]["pair"].get(field) or 0) for record in records)
              for field in PAIR_FIELDS}
    result["unresolved_pairs"] = sum(
        result[name] for name in ("orientation_disagreement", "abstain", "missing")
    )
    for name, numerator, denominator in (
        ("base_higher_rating_accuracy", "base_higher_rating_correct", "unequal_star_pairs"),
        ("higher_rating_accuracy_with_base_fallback", "higher_rating_correct_with_base_fallback", "unequal_star_pairs"),
        ("confirmed_higher_rating_accuracy", "confirmed_higher_rating_correct", "confirmed_unequal_pairs"),
        ("resolution_rate", None, "selected_pairs"),
    ):
        if name == "resolution_rate":
            top = result["base_order_agreement"] + result["reversal_agreement"]
        else:
            top = result[numerator]
        bottom = result[denominator]
        result[name] = top / bottom if bottom else None
    choices = sum(result[name] for name in ("forward_a", "reverse_a", "forward_b", "reverse_b"))
    result["display_A_choice_share"] = (
        (result["forward_a"] + result["reverse_a"]) / choices if choices else None
    )
    return result


def _calls(records: Sequence[Mapping[str, Any]], arm: str) -> dict[str, Any]:
    calls = [record[arm]["calls"] for record in records]
    latencies = [float(value) for call in calls for value in call.get("request_latency_ms", [])]
    totals = [float(call.get("elapsed_ms") or 0) for call in calls]
    totals_by_field = {
        "calls": "count",
        "input_bytes": "input_bytes",
        "prompt_tokens": "prompt_tokens",
        "completion_tokens": "completion_tokens",
        "prompt_token_known_calls": "known_prompt_token_calls",
        "completion_token_known_calls": "known_completion_token_calls",
    }
    result = {name: sum(int(call.get(key) or 0) for call in calls)
              for name, key in totals_by_field.items()}
    result.update({"request_latency_ms_mean": statistics.mean(latencies) if latencies else None,
                   "request_latency_ms_p95": _quantile(latencies, .95),
                   "reader_total_latency_ms_mean": statistics.mean(totals) if totals else None,
                   "reader_total_latency_ms_p95": _quantile(totals, .95)})
    for field in ("failures", "parse_diagnostics"):
        diagnostics: Counter[str] = Counter()
        for call in calls:
            diagnostics.update(call.get(field, {}))
        result[field] = dict(diagnostics)
    return result


def _summarize(records: Sequence[Mapping[str, Any]], run_id: str) -> dict[str, Any]:
    means = {
        arm: {metric: statistics.mean(record[arm]["hits"][metric] for record in records) if records else None
              for metric in ("high_at8", "low_at8", "judged_at8")}
        for arm in ("base", "paired", "split")
    }
    accuracy = {
        f"{right}_minus_{left}": _bootstrap_accuracy(
            records, left, right, SEED + 17_021 + len(left) * 37 + len(right),
        )
        for left, right in (("base", "paired"), ("base", "split"), ("paired", "split"))
    }
    hits = {
        f"{right}_minus_{left}_{metric}": _reader_mean(
            records, left, right, metric,
            SEED + sum(metric.encode("ascii")) + len(f"{right}_minus_{left}_{metric}"),
        )
        for metric in ("high_at8", "low_at8")
        for left, right in (("base", "paired"), ("base", "split"), ("paired", "split"))
    }
    pairs = {arm: _pair_totals(records, arm) for arm in ("paired", "split")}
    delta = accuracy["split_minus_paired"]["delta"]
    split_ci, base_ci = accuracy["split_minus_paired"]["ci95"], accuracy["split_minus_base"]["ci95"]
    enough = pairs["split"]["unequal_star_pairs"] >= 100
    complete = len(records) == VALIDATION_READERS and {
        record["sample_index"] for record in records
    } == set(range(VALIDATION_START, VALIDATION_START + VALIDATION_READERS))
    gate = bool(complete and enough and delta is not None and delta >= .02
                and split_ci and split_ci[0] > 0 and base_ci and base_ci[0] > 0)
    return {
        "fingerprint": run_id, "policy": POLICY, "phase": "validation",
        "sample_start": VALIDATION_START, "readers_completed": len(records),
        "requested_profiles": len(records),
        "means_per_reader": means, "paired_reader_bootstrap_deltas": hits,
        "unequal_pair_accuracy_bootstrap_deltas": accuracy, "pair_diagnostics": pairs,
        "arm_execution_order_counts": {
            "paired_then_split": sum(record["arm_execution_order"] == ["paired", "split"] for record in records),
            "split_then_paired": sum(record["arm_execution_order"] == ["split", "paired"] for record in records),
        },
        "cost_latency": {arm: _calls(records, arm) for arm in ("paired", "split")},
        "larger_split_study_gate": {
            "completed_registered_sample": complete,
            "unequal_star_pairs_minimum_met": enough,
            "split_gain_at_least_two_points": delta is not None and delta >= .02,
            "positive_lower_bound_vs_paired": bool(split_ci and split_ci[0] > 0),
            "positive_lower_bound_vs_base": bool(base_ci and base_ci[0] > 0),
            "eligible_to_consider": gate,
        },
        "limits": {"inconclusive_pair": "base order remains in denominator",
                   "malformed_orientation": "retain valid answers and leave unresolved pairs in base order",
                   "model": MODEL_ID, "context_tokens": CONTEXT},
    }


def _execute(client: Any, cases: Sequence[Mapping[str, Any]], *, checkpoint: Path,
             run_id: str, inputs: Mapping[str, Any], profiles: int) -> dict[str, Any]:
    wanted = set(range(VALIDATION_START, VALIDATION_START + profiles))
    if len(cases) != profiles or {case["sample_index"] for case in cases} != wanted:
        raise ValueError("Prepared cases differ from the registered window")
    saved = _checkpoint(checkpoint, run_id, inputs)
    if not set(saved) <= wanted:
        raise ValueError("Checkpoint contains indices outside its registered window")
    for case in cases:
        index = int(case["sample_index"])
        if index in saved:
            continue
        result = _run_reader(client, case)
        _validate_record(result)
        saved[index] = {**result, "fingerprint": run_id}
        _atomic_json(checkpoint, saved, lines=True)
    ordered = [saved[index] for index in sorted(wanted)]
    if len(ordered) != profiles:
        raise ValueError("Run ended without all registered reader aggregates")
    summary = _summarize(ordered, run_id)
    print(json.dumps(summary, sort_keys=True, indent=2, allow_nan=False))
    return summary


def _verify_service(client: Any) -> None:
    try:
        response = client.get("/v1/models", timeout=10)
        body = response.json() if response.status_code == 200 else None
    except (httpx.HTTPError, TypeError, ValueError):
        raise ValueError("Could not verify the local model service") from None
    models = body.get("data") if isinstance(body, Mapping) else None
    ids = {str(item.get("id") or "") for item in models if isinstance(item, Mapping)} if isinstance(models, list) else set()
    if MODEL_ID not in ids:
        raise ValueError("Local service does not report the pinned model ID")


def _args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("data-dir", "checkpoint", "socket", "model-file", "server-file"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--profiles", type=int, default=VALIDATION_READERS)
    parser.add_argument("--server-file-sha256", required=True)
    args = parser.parse_args(argv)
    if not 1 <= args.profiles <= VALIDATION_READERS:
        parser.error("--profiles must be between 1 and 192")
    value = args.server_file_sha256
    if len(value) != 64 or any(char not in "0123456789abcdefABCDEF" for char in value):
        parser.error("Expected SHA-256 value must contain 64 hexadecimal digits")
    return args


def main(argv: Sequence[str] | None = None) -> int:
    args = _args(argv)
    if not args.socket.is_socket():
        raise FileNotFoundError("Supplied local Unix socket is unavailable")
    model_sha, server_sha = _sha(args.model_file), _sha(args.server_file)
    if model_sha != MODEL_FILE_SHA256 or server_sha != args.server_file_sha256.lower():
        raise ValueError("Model or server file digest mismatch")
    data = _data_fingerprints(args.data_dir)
    inputs = registration(args.profiles, data, model_sha, server_sha)
    run_id = hashlib.sha256(_canonical(inputs)).hexdigest()
    reference, model, public_catalog = load_book_reference(), load_reader_model(), load_open_catalog()
    if reference is None or model is None or public_catalog is None or public_catalog.library is None:
        raise ValueError("Pinned public ranking references are unavailable")
    trials, catalog = goodbooks_trials(
        args.data_dir, "validation", history=HISTORY, limit=VALIDATION_START + args.profiles,
    )
    selected = _validation_window(trials, args.profiles)
    embedder = LocalHashingEmbedder()
    cases = [
        _prepare_case(trial, catalog, embedder, reference, model, public_catalog,
                      VALIDATION_START + offset)
        for offset, trial in enumerate(selected)
    ]
    with httpx.Client(
        transport=httpx.HTTPTransport(uds=str(args.socket)), base_url="http://localhost", trust_env=False,
    ) as client:
        _verify_service(client)
        _execute(client, cases, checkpoint=args.checkpoint, run_id=run_id,
                 inputs=inputs, profiles=args.profiles)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
