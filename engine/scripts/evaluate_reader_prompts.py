#!/usr/bin/env python3
"""Compare reader-prompt arms on public Goodbooks data via one pinned local Ollama model.

This evaluation is intentionally separate from serving and provider configuration.
It sends requests only to the fixed loopback Ollama URL and never writes prompt or
book text to disk. Optional checkpoints contain aggregate per-profile metrics only.
"""

from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import random
import statistics
import sys
import tempfile
import time
from typing import Any, Mapping, Sequence

import httpx

ENGINE = Path(__file__).resolve().parents[1]
SCRIPTS = Path(__file__).resolve().parent
sys.path[:0] = [str(SCRIPTS), str(ENGINE)]

from afterword_engine.book_reference import REFERENCE_SHA256, load_book_reference
from afterword_engine.embeddings import LocalHashingEmbedder
from afterword_engine.lexical import document
from afterword_engine.read_profile import prepare_read_profile
from afterword_engine.ranking import rank_candidates_with_profile
from afterword_engine import llm_reranker, llm_scoring, llm_taste
from goodbooks_data import FILE_DIGESTS
from reader_model_data import Trial, goodbooks_trials
from evaluate_reader_ranking import summarize


OLLAMA_URL = "http://127.0.0.1:11434"
OLLAMA_MODEL = "qwen3.5:9b"
OLLAMA_DIGEST = "6488c96fa5faab64bb65cbd30d4289e20e6130ef535a93ef9a49f42eda893ea7"
PREDICTION_PROMPT_MODEL = "claude-sonnet-5-6"
TASTE_ARM = llm_scoring.TASTE_POLICY_VERSION.replace("-", "_")
MAX_BATCH_SIZE = llm_scoring.BATCH_SIZE
MIN_CONTEXT_SIZE = 8192
MAX_CONTEXT_SIZE = 16384
LARGE_CONTEXT_SIZE = 32768
SUPPORTED_CONTEXT_SIZES = (MIN_CONTEXT_SIZE, MAX_CONTEXT_SIZE, LARGE_CONTEXT_SIZE)
DEFAULT_BATCH_SIZE = 20
DEFAULT_TIMEOUT_SECONDS = 180.0
MAX_ITEM_OUTPUT_TOKENS = 96
OUTPUT_TOKEN_MARGIN = 256
DEFAULT_SEED = 2612
PAIR_SEED_OFFSET = 91_003


def _progress(message: str) -> None:
    print(f"[reader-prompt-eval] {message}", file=sys.stderr, flush=True)


@dataclass(frozen=True)
class ChatResult:
    content: str
    prompt_tokens: int | None
    completion_tokens: int | None
    elapsed_ms: float
    model_elapsed_ms: float | None
    failure: str = ""
    http_status: int | None = None
    done_reason: str | None = None


class LocalOllama:
    """Minimal client with a hard loopback URL and no environment proxy support."""

    def __init__(
        self,
        client: httpx.Client | None = None,
        *,
        url: str = OLLAMA_URL,
        context_size: int = MIN_CONTEXT_SIZE,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        if url != OLLAMA_URL:
            raise ValueError("Only the pinned 127.0.0.1 Ollama endpoint is allowed")
        if context_size not in SUPPORTED_CONTEXT_SIZES:
            raise ValueError("context_size must be 8192, 16384 or 32768")
        if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be finite and positive")
        self.url = OLLAMA_URL
        self.context_size = context_size
        self.timeout_seconds = float(timeout_seconds)
        self._owns_client = client is None
        self.client = client or httpx.Client(
            timeout=timeout_seconds,
            trust_env=False,
            follow_redirects=False,
        )

    def close(self) -> None:
        if self._owns_client:
            self.client.close()

    def verify_model(self) -> dict[str, str]:
        try:
            response = self.client.get(f"{self.url}/api/tags", timeout=self.timeout_seconds)
        except httpx.HTTPError:
            raise RuntimeError("Loopback Ollama is unavailable") from None
        if response.status_code != 200:
            raise RuntimeError(
                f"Ollama model check failed with HTTP {response.status_code}"
            )
        try:
            payload = response.json()
        except ValueError:
            raise RuntimeError("Ollama returned malformed model metadata") from None
        models = payload.get("models") if isinstance(payload, dict) else None
        if not isinstance(models, list):
            raise RuntimeError("Ollama returned malformed model metadata")
        matching = [
            model
            for model in models
            if isinstance(model, dict) and model.get("name") == OLLAMA_MODEL
        ]
        if len(matching) != 1:
            raise RuntimeError(
                "The required installed Ollama model is missing or ambiguous"
            )
        digest = str(matching[0].get("digest") or "").removeprefix("sha256:").casefold()
        if digest != OLLAMA_DIGEST:
            raise RuntimeError(
                "The installed Ollama model digest does not match the pinned model"
            )
        return {"name": OLLAMA_MODEL, "digest": digest}

    def chat(
        self,
        messages: Sequence[Mapping[str, str]],
        *,
        schema: Mapping[str, Any],
        max_tokens: int,
        seed: int,
    ) -> ChatResult:
        if not 1 <= int(max_tokens) <= 16_000:
            raise ValueError("max_tokens is outside the evaluation bound")
        # Refuse possible left truncation. One token per input byte is a
        # conservative bound for the pinned model, plus chat template room.
        if _input_bytes(messages) + max_tokens + 256 > self.context_size:
            return ChatResult("", None, None, 0.0, None, failure="context_bound")
        payload = {
            "model": OLLAMA_MODEL,
            "messages": [dict(message) for message in messages],
            "stream": False,
            "format": dict(schema),
            # Qwen3.5 may emit hidden thought text unless thinking is disabled.
            "think": False,
            "options": {
                "temperature": 0.0,
                "seed": int(seed),
                "num_predict": int(max_tokens),
                "num_ctx": self.context_size,
            },
        }
        started = time.perf_counter()
        try:
            response = self.client.post(f"{self.url}/api/chat", json=payload, timeout=self.timeout_seconds)
        except httpx.HTTPError as exc:
            return ChatResult(
                "",
                None,
                None,
                (time.perf_counter() - started) * 1000,
                None,
                failure=type(exc).__name__,
            )
        elapsed_ms = (time.perf_counter() - started) * 1000
        if response.status_code != 200:
            return ChatResult(
                "",
                None,
                None,
                elapsed_ms,
                None,
                failure="http_status",
                http_status=response.status_code,
            )
        try:
            body = response.json()
        except ValueError:
            return ChatResult(
                "", None, None, elapsed_ms, None, failure="malformed_http_json"
            )
        message = body.get("message") if isinstance(body, dict) else None
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, str):
            return ChatResult(
                "", None, None, elapsed_ms, None, failure="missing_message_content"
            )
        reason = str(body["done_reason"]) if body.get("done_reason") is not None else None
        truncated = reason in {"length", "max_tokens", "max_output_tokens", "incomplete"}
        return ChatResult(
            content="" if truncated else content,
            prompt_tokens=_optional_int(body.get("prompt_eval_count")),
            completion_tokens=_optional_int(body.get("eval_count")),
            elapsed_ms=elapsed_ms,
            model_elapsed_ms=_duration_ms(body.get("total_duration")),
            done_reason=reason,
            failure="truncated" if truncated else "",
        )


def _optional_int(value: Any) -> int | None:
    return (
        int(value)
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0
        else None
    )


def _duration_ms(value: Any) -> float | None:
    return (
        float(value) / 1_000_000
        if isinstance(value, (int, float)) and value >= 0
        else None
    )


def flatten_prediction_request(request: Mapping[str, Any]) -> list[dict[str, str]]:
    blocks = request["messages"][0]["content"]
    user_text = "\n\n".join(
        str(block.get("text") or "") for block in blocks if isinstance(block, Mapping)
    )
    return [
        {"role": "system", "content": str(request["system"])},
        {"role": "user", "content": user_text},
    ]


def deterministic_shuffled_history(
    history: Sequence[Mapping[str, Any]], seed: int
) -> list[dict[str, Any]]:
    """Break only the item-rating association while preserving the history rows."""
    output = [dict(item) for item in history]
    ratings = [item.get("rating") for item in output]
    shuffled = ratings.copy()
    random.Random(seed).shuffle(shuffled)
    if len(shuffled) > 1 and shuffled == ratings:
        shuffled = shuffled[1:] + shuffled[:1]
    return [
        {**item, "rating": rating}
        for item, rating in zip(output, shuffled, strict=True)
    ]


def parse_prediction_response(
    content: str, books: Sequence[Mapping[str, Any]]
) -> tuple[dict[int, tuple[float, float]], dict[str, int]]:
    diagnostics: Counter[str] = Counter()
    try:
        payload = json.loads(content)
    except (TypeError, ValueError):
        return {}, {"malformed_json": 1}
    entries = payload.get("ratings") if isinstance(payload, dict) else None
    if not isinstance(entries, list):
        return {}, {"missing_ratings_array": 1}
    found: dict[int, tuple[float, float]] = {}
    seen: set[int] = set()
    ambiguous: set[int] = set()
    for entry in entries:
        if not isinstance(entry, dict):
            diagnostics["non_object_entry"] += 1
            continue
        number = entry.get("n")
        rating = entry.get("rating")
        save = entry.get("save")
        if type(number) is not int or not 1 <= number <= len(books):
            diagnostics["invalid_number"] += 1
            continue
        if number in seen:
            ambiguous.add(number)
            continue
        seen.add(number)
        if (
            isinstance(rating, bool)
            or not isinstance(rating, (int, float))
            or not 1 <= rating <= 5
            or isinstance(save, bool)
            or not isinstance(save, (int, float))
            or not 0 <= save <= 100
        ):
            diagnostics["invalid_prediction"] += 1
            continue
        found[int(books[number - 1]["id"])] = float(rating), float(save)
    for number in ambiguous:
        found.pop(int(books[number - 1]["id"]), None)
        diagnostics["duplicate_number"] += 1
    if not found and not diagnostics:
        diagnostics["no_predictions"] = 1
    return found, dict(diagnostics)


def parse_pairwise_response(
    content: str, comparisons: Sequence[Mapping[str, Any]]
) -> tuple[list[dict[str, str]], dict[str, int]]:
    diagnostics: Counter[str] = Counter()
    expected = {
        str(key)
        for pair in comparisons
        for key in (
            pair.get("forward_comparison_id"),
            pair.get("reverse_comparison_id"),
        )
        if key
    }
    try:
        payload = json.loads(content)
    except (TypeError, ValueError):
        return [], {"malformed_json": 1}
    entries = payload.get("comparisons") if isinstance(payload, dict) else None
    if not isinstance(entries, list):
        return [], {"missing_comparisons_array": 1}
    decisions: dict[str, dict[str, str]] = {}
    duplicate: set[str] = set()
    for entry in entries:
        if not isinstance(entry, dict):
            diagnostics["non_object_entry"] += 1
            continue
        comparison_id = str(entry.get("comparison_id") or "")
        choice = str(entry.get("choice") or "").casefold()
        if comparison_id not in expected:
            diagnostics["unknown_comparison"] += 1
            continue
        if comparison_id in decisions:
            duplicate.add(comparison_id)
            continue
        if choice not in {"a", "b", "uncertain"}:
            diagnostics["invalid_choice"] += 1
            continue
        decisions[comparison_id] = {
            "comparison_id": comparison_id,
            "choice": choice.upper(),
            "reason": " ".join(str(entry.get("reason") or "").split()[:llm_reranker.PAIRWISE_MAX_REASON_WORDS]),
        }
    for comparison_id in duplicate:
        decisions.pop(comparison_id, None)
        diagnostics["duplicate_comparison"] += 1
    if len(decisions) < len(expected):
        diagnostics["missing_comparison"] += len(expected) - len(decisions)
    return list(decisions.values()), dict(diagnostics)


def pairwise_output_schema(comparisons: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    ids = sorted(
        str(key)
        for pair in comparisons
        for key in (
            pair.get("forward_comparison_id"),
            pair.get("reverse_comparison_id"),
        )
        if key
    )
    return {
        "type": "object",
        "properties": {
            "comparisons": {
                "type": "array",
                "minItems": len(ids),
                "maxItems": len(ids),
                "items": {
                    "type": "object",
                    "properties": {
                        "comparison_id": {"type": "string", "enum": ids},
                        "choice": {"type": "string", "enum": ["A", "B", "uncertain"]},
                        "reason": {"type": "string"},
                    },
                    "required": ["comparison_id", "choice", "reason"],
                    "additionalProperties": False,
                },
            }
        },
        "required": ["comparisons"],
        "additionalProperties": False,
    }


def prediction_output_schema(batch_size: int) -> dict[str, Any]:
    """Keep the production prediction schema, with local exact batch length."""
    if batch_size < 1:
        raise ValueError("batch_size must be positive")
    schema = json.loads(json.dumps(llm_scoring.OUTPUT_SCHEMA))
    ratings = schema["properties"]["ratings"]
    ratings["minItems"] = batch_size
    ratings["maxItems"] = batch_size
    return schema


def v5_local_ranking(
    reads: Sequence[Mapping[str, Any]], candidates: Sequence[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    embedder = LocalHashingEmbedder()
    read_vectors = embedder._embed_numpy_sync([document(item) for item in reads])
    candidate_vectors = embedder._embed_numpy_sync(
        [document(item) for item in candidates]
    )
    profile = prepare_read_profile(
        reads,
        read_vectors,
        exact_words=True,
        semantic_interests=False,
    )
    reference = load_book_reference()
    return rank_candidates_with_profile(
        profile,
        [dict(item) for item in candidates],
        candidate_vectors,
        publication_era=False,
        book_reference=reference,
    )


def order_with_v5_fallback(
    candidates: Sequence[Mapping[str, Any]],
    predictions: Mapping[int, float],
    v5_order: Sequence[int],
) -> list[dict[str, Any]]:
    # Never reward an arm for a missing or malformed batch. Only rerank
    # the slots with valid predictions, breaking ties in the original order.
    by_id = {int(item["id"]): dict(item) for item in candidates}
    ordered = iter(sorted((i for i in v5_order if i in predictions), key=lambda i: -predictions[i]))
    return [by_id[next(ordered) if i in predictions else i] for i in v5_order]


def _auc(labels: Sequence[bool], scores: Sequence[float]) -> float | None:
    positives = [score for label, score in zip(labels, scores, strict=True) if label]
    negatives = [
        score for label, score in zip(labels, scores, strict=True) if not label
    ]
    if not positives or not negatives:
        return None
    wins = sum(
        (positive > negative) + 0.5 * (positive == negative)
        for positive in positives
        for negative in negatives
    )
    return float(wins / (len(positives) * len(negatives)))


def ranking_metrics(
    order: Sequence[Mapping[str, Any]],
    outcomes: Mapping[int, float],
    *,
    predictions: Mapping[int, float] | None = None,
) -> dict[str, Any]:
    ranked_ids = [int(item["id"]) for item in order]
    positions = {
        candidate_id: position for position, candidate_id in enumerate(ranked_ids)
    }
    top_ids = ranked_ids[:8]
    top_known = [
        (candidate_id, outcomes[candidate_id])
        for candidate_id in top_ids
        if candidate_id in outcomes
    ]
    top_likes = sum(rating >= 4 for _, rating in top_known)
    top_lows = sum(rating <= 2 for _, rating in top_known)
    gains = [2**rating - 1 for _, rating in top_known]
    dcg = sum(
        gain / math.log2(2 + positions[candidate_id])
        for (candidate_id, _), gain in zip(top_known, gains, strict=True)
    )
    ideal_ratings = sorted(outcomes.values(), reverse=True)[:8]
    ideal = sum(
        (2**rating - 1) / math.log2(position + 2)
        for position, rating in enumerate(ideal_ratings)
    )
    judged_ids = list(outcomes)
    rank_scores = [
        float(len(ranked_ids) - positions[candidate_id]) for candidate_id in judged_ids
    ]
    labels = [outcomes[candidate_id] >= 4 for candidate_id in judged_ids]
    prediction_scores = [
        predictions[candidate_id]
        for candidate_id in judged_ids
        if predictions and candidate_id in predictions
    ]
    prediction_labels = [
        outcomes[candidate_id] >= 4
        for candidate_id in judged_ids
        if predictions and candidate_id in predictions
    ]
    errors = [
        abs(predictions[candidate_id] - outcomes[candidate_id])
        for candidate_id in judged_ids
        if predictions and candidate_id in predictions
    ]
    return {
        "heldout_4plus_in_first8": top_likes,
        "heldout_1_2_in_first8": top_lows,
        "judged_in_first8": len(top_known),
        "unjudged_in_first8": len(top_ids) - len(top_known),
        "4plus_share_among_judged_first8": top_likes / len(top_known)
        if top_known
        else None,
        "1_2_share_among_judged_first8": top_lows / len(top_known)
        if top_known
        else None,
        "ndcg8_observed_only": dcg / ideal if ideal else None,
        "auc_4plus_judged_only": _auc(labels, rank_scores),
        "auc_4plus_prediction_only": _auc(prediction_labels, prediction_scores),
        "prediction_mae_judged": statistics.mean(errors) if errors else None,
        "prediction_coverage_pool": len(predictions or {}) / len(order)
        if order
        else 0.0,
        "prediction_coverage_judged": len(errors) / len(outcomes) if outcomes else 0.0,
    }


def select_random_pairs(
    candidates: Sequence[Mapping[str, Any]], *, seed: int, max_pairs: int = 4
) -> list[dict[str, Any]]:
    indexes = list(range(len(candidates)))
    random.Random(seed).shuffle(indexes)
    pairs = []
    head_ids = [int(item["id"]) for item in candidates]
    for offset in range(min(max_pairs, len(indexes) // 2)):
        first_position, second_position = indexes[2 * offset : 2 * offset + 2]
        pair_id = f"random_{offset + 1}"
        pairs.append(
            {
                "pair_id": pair_id,
                "first_id": head_ids[first_position],
                "second_id": head_ids[second_position],
                "first_position": first_position,
                "second_position": second_position,
                "expected_head_ids": head_ids,
                "forward_comparison_id": f"{pair_id}_forward",
                "reverse_comparison_id": f"{pair_id}_reverse",
            }
        )
    return pairs


def _paired_winner(
    pair: Mapping[str, Any], decisions: Sequence[Mapping[str, Any]]
) -> int | None:
    by_id = {str(item.get("comparison_id")): item for item in decisions}
    forward = by_id.get(str(pair.get("forward_comparison_id")))
    reverse = by_id.get(str(pair.get("reverse_comparison_id")))
    if not forward or not reverse:
        return None
    a, b = (
        str(forward.get("choice", "")).upper(),
        str(reverse.get("choice", "")).upper(),
    )
    if a not in {"A", "B"} or b not in {"A", "B"}:
        return None
    first = int(pair["first_id"])
    second = int(pair["second_id"])
    if pair.get("forward_first_is_a", True) is False:
        first, second = second, first
    forward_winner = first if a == "A" else second
    reverse_winner = second if b == "A" else first
    return forward_winner if forward_winner == reverse_winner else None


def _pair_metrics(
    pairs: Sequence[Mapping[str, Any]],
    decisions: Sequence[Mapping[str, Any]],
    outcomes: Mapping[int, float],
) -> dict[str, Any]:
    eligible = correct = consistent = 0
    for pair in pairs:
        winner = _paired_winner(pair, decisions)
        if winner is None:
            continue
        consistent += 1
        first, second = int(pair["first_id"]), int(pair["second_id"])
        if (
            first in outcomes
            and second in outcomes
            and outcomes[first] != outcomes[second]
        ):
            eligible += 1
            correct += int(
                winner == (first if outcomes[first] > outcomes[second] else second)
            )
    choices = Counter(d["choice"] for d in decisions)
    return {
        "pair_count": len(pairs),
        "a_count": choices["A"],
        "b_count": choices["B"],
        "uncertain_count": choices["UNCERTAIN"],
        "missing_count": 2 * len(pairs) - len(decisions),
        "orientation_consistent_count": consistent,
        "judged_unequal_pair_count": eligible,
        "higher_rating_correct_count": correct,
        "higher_rating_preference_accuracy": correct / eligible if eligible else None,
    }


def _input_bytes(messages: Sequence[Mapping[str, str]]) -> int:
    return sum(len(msg["content"].encode("utf-8")) for msg in messages)


def _percentile95(values: Sequence[float]) -> float | None:
    return sorted(values)[math.ceil(0.95 * len(values)) - 1] if values else None


def _call_stats(records: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    latencies = [float(item["elapsed_ms"]) for item in records]
    prompt_tokens = [
        int(item["prompt_tokens"])
        for item in records
        if item.get("prompt_tokens") is not None
    ]
    completion_tokens = [
        int(item["completion_tokens"])
        for item in records
        if item.get("completion_tokens") is not None
    ]
    failures = Counter(str(item["failure"]) for item in records if item.get("failure"))
    output_limit_count = sum(
        item.get("done_reason") in {"length", "max_tokens", "max_output_tokens", "incomplete"}
        for item in records
    )
    near_limit_count = sum(
        (
            isinstance(item.get("completion_tokens"), int)
            and isinstance(item.get("max_tokens"), int)
            and item["completion_tokens"] >= item["max_tokens"] * 0.95
        )
        for item in records
    )
    return {
        "calls": len(records),
        "successful_calls": len(records) - sum(failures.values()),
        "failure_counts": dict(failures),
        "output_limit_count": output_limit_count,
        "near_limit_count": near_limit_count,
        "input_bytes": sum(item.get("input_bytes", 0) for item in records),
        "prompt_tokens": sum(prompt_tokens) if len(prompt_tokens) == len(records) else None,
        "completion_tokens": sum(completion_tokens) if len(completion_tokens) == len(records) else None,
        "token_usage_known_calls": sum(
            item.get("prompt_tokens") is not None and item.get("completion_tokens") is not None
            for item in records
        ),
        "latencies_ms": latencies,
        "mean_latency_ms": statistics.mean(latencies) if latencies else None,
        "p95_latency_ms": _percentile95(latencies),
        "mean_model_duration_ms": statistics.mean(
            [
                float(item["model_elapsed_ms"])
                for item in records
                if item.get("model_elapsed_ms") is not None
            ]
        )
        if any(item.get("model_elapsed_ms") is not None for item in records)
        else None,
        "external_cost_usd": 0.0,
    }


def _chat_record(
    result: ChatResult, messages: Sequence[Mapping[str, str]], *, max_tokens: int
) -> dict[str, Any]:
    return {
        "input_bytes": _input_bytes(messages),
        "prompt_tokens": result.prompt_tokens,
        "completion_tokens": result.completion_tokens,
        "elapsed_ms": round(result.elapsed_ms, 2),
        "model_elapsed_ms": round(result.model_elapsed_ms, 2)
        if result.model_elapsed_ms is not None
        else None,
        "failure": result.failure,
        "http_status": result.http_status,
        "done_reason": result.done_reason,
        "max_tokens": max_tokens,
    }


def run_prediction_arm(
    ollama: LocalOllama,
    *,
    arm: str,
    history: Sequence[Mapping[str, Any]],
    books: Sequence[Mapping[str, Any]],
    seed: int,
    batch_size: int,
    taste_profile: llm_taste.ReaderTasteProfile | None = None,
) -> tuple[dict[int, tuple[float, float]], dict[str, Any], Counter[str]]:
    if arm not in {"full_history", TASTE_ARM, "shuffled_ratings"}:
        raise ValueError("Unknown prediction arm")
    predictions: dict[int, tuple[float, float]] = {}
    telemetry: list[dict[str, Any]] = []
    parse_failures: Counter[str] = Counter()
    batch_count = math.ceil(len(books) / batch_size)
    for start in range(0, len(books), batch_size):
        batch = list(books[start : start + batch_size])
        _progress(f"arm={arm} batch={start // batch_size + 1}/{batch_count}")
        profile = taste_profile if arm == TASTE_ARM else None
        request = llm_scoring.build_request(
            PREDICTION_PROMPT_MODEL,
            [dict(item) for item in history],
            [],
            [dict(item) for item in batch],
            profile,
        )
        max_tokens = prediction_output_budget(int(request["max_tokens"]), len(batch))
        # The local chat endpoint can emit natural language even when
        # given a schema. Supply the same explicit contract to every arm.
        messages = flatten_prediction_request(request)
        messages[0]["content"] += (
            ' Return only compact valid JSON. Use one top-level object with key "ratings",'
            f' an array of exactly {len(batch)} objects in input order. Each object has only'
            ' three fields: n (integer book number), rating (number from 1 to 5 to two decimal'
            ' places), save (integer percent). No reasoning, markdown, or other text.'
        )
        messages[1]["content"] += "\n\nReturn only the ratings JSON, starting with { and ending with }."
        result = ollama.chat(
            messages,
            schema=prediction_output_schema(len(batch)),
            max_tokens=max_tokens,
            seed=seed,
        )
        telemetry.append(_chat_record(result, messages, max_tokens=max_tokens))
        if result.failure:
            parse_failures[f"provider_{result.failure}"] += 1
            if result.http_status is not None:
                parse_failures[f"http_{result.http_status}"] += 1
            continue
        parsed, diagnostics = parse_prediction_response(result.content, batch)
        predictions.update(parsed)
        parse_failures.update(diagnostics)
    return predictions, _call_stats(telemetry), parse_failures


def prediction_output_budget(requested_tokens: int, batch_size: int) -> int:
    """Bound local generation while leaving room for a rating and save per item."""
    if requested_tokens < 1 or batch_size < 1:
        raise ValueError("requested_tokens and batch_size must be positive")
    per_batch = OUTPUT_TOKEN_MARGIN + MAX_ITEM_OUTPUT_TOKENS * batch_size
    return min(16_000, requested_tokens, per_batch)


def _outcomes(trial: Trial, candidate_ids: Mapping[str, int]) -> dict[int, float]:
    return {
        candidate_ids[key]: float(rating)
        for _stamp, key, rating in trial.target
        if key in candidate_ids
    }


def _prepare_candidates(
    trial: Trial, catalog: Mapping[str, Mapping[str, Any]]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, int]]:
    rated, raw_candidates = trial.rows(dict(catalog))  # type: ignore[arg-type]
    candidates = []
    candidate_ids = {}
    for item, key in zip(raw_candidates, trial.pool, strict=True):
        candidate_ids[key] = int(item["id"])
        candidates.append(
            {
                **item,
                "release_date": "",
                "genres": json.dumps(item.get("genres") or [], ensure_ascii=False),
                "description": str(item.get("description") or ""),
            }
        )
    return rated, candidates, candidate_ids


def historical_relevance_metrics(
    profile: llm_taste.ReaderTasteProfile,
    candidates: Sequence[Mapping[str, Any]],
    *, batch_size: int = MAX_BATCH_SIZE,
) -> dict[str, float]:
    """Measure how much candidate-specific history reaches the taste prompt."""
    contexts = [
        context
        for start in range(0, len(candidates), batch_size)
        for context in llm_taste.context_for_books(profile, candidates[start : start + batch_size])
    ]
    count = len(candidates)
    if not count:
        return {
            "candidate_history_evidence_coverage": 0.0,
            "mean_history_evidence_items_per_candidate": 0.0,
            "candidate_topic_match_coverage": 0.0,
        }
    evidence_candidates = sum(bool(context.lines) for context in contexts)
    evidence_lines = sum(len(context.lines) for context in contexts)
    topic_matched_candidates = sum(bool(context.matched_topics) for context in contexts)
    return {
        "candidate_history_evidence_coverage": evidence_candidates / count,
        "mean_history_evidence_items_per_candidate": evidence_lines / count,
        "candidate_topic_match_coverage": topic_matched_candidates / count,
    }


def evaluate_trial(
    ollama: LocalOllama,
    trial: Trial,
    catalog: Mapping[str, Mapping[str, Any]],
    *,
    phase: str,
    profile_number: int,
    seed: int,
    batch_size: int,
) -> dict[str, Any]:
    reads, candidates, candidate_ids = _prepare_candidates(trial, catalog)
    outcomes = _outcomes(trial, candidate_ids)
    v5_ranked = v5_local_ranking(reads, candidates)
    v5_order = [
        int(item["id"])
        for item in sorted(
            v5_ranked, key=lambda item: (-float(item["score"]), int(item["id"]))
        )
    ]
    v5_by_id = {int(item["id"]): item for item in v5_ranked}
    v5_candidates = [dict(v5_by_id[candidate_id]) for candidate_id in v5_order]
    arm_metrics: dict[str, dict[str, Any]] = {
        "v5_local": ranking_metrics(v5_candidates, outcomes)
    }
    arm_stats: dict[str, dict[str, Any]] = {}
    arm_diagnostics: dict[str, dict[str, int]] = {}

    profile = llm_taste.build_taste_profile(reads, [])
    historical_relevance = historical_relevance_metrics(profile, candidates, batch_size=batch_size)
    arm_histories = {
        "full_history": reads,
        TASTE_ARM: reads,
        "shuffled_ratings": deterministic_shuffled_history(reads, seed),
    }
    for arm, history in arm_histories.items():
        values, stats, diagnostics = run_prediction_arm(
            ollama,
            arm=arm,
            history=history,
            books=candidates,
            seed=seed,
            batch_size=batch_size,
            taste_profile=profile if arm == TASTE_ARM else None,
        )
        parsed = {cid: value[0] for cid, value in values.items()}
        arm_stats[arm] = stats
        arm_diagnostics[arm] = dict(diagnostics)
        order = order_with_v5_fallback(candidates, parsed, v5_order)
        metrics = ranking_metrics(order, outcomes, predictions=parsed)
        metrics["fallback_count"] = len(candidates) - len(parsed)
        metrics["fallback_in_first8"] = sum(
            int(item["id"]) not in parsed for item in order[:8]
        )
        arm_metrics[arm] = metrics
        # Use the production centering, clipping, and score composition on
        # this common inventory. Unknown predictions carry zero adjustment.
        for use_save in (False, True):
            items = [dict(item) for item in candidates]
            llm_scoring.apply_predictions(
                items, {cid: (rating, save if use_save else None, "recommended")
                        for cid, (rating, save) in values.items()}, arm,
            )
            combined = v5_local_ranking(reads, items)
            ordered = sorted(combined, key=lambda row: -row["score"])
            name = f"{arm}_plus_v5" if use_save else f"{arm}_rating_plus_v5"
            arm_metrics[name] = ranking_metrics(ordered, outcomes)

    ordered_base = [dict(v5_by_id[candidate_id]) for candidate_id in v5_order]
    selected_pairs = llm_reranker.select_pairwise_comparisons(
        ordered_base,
        top_k=min(24, len(ordered_base)),
        max_pairs=4,
        max_score_gap=llm_reranker.PAIRWISE_MAX_SCORE_GAP,
    )
    pair_seed = seed + PAIR_SEED_OFFSET + profile_number
    selected_pairs = llm_reranker.shuffle_pairwise_comparisons(selected_pairs, seed=pair_seed)
    pairwise_metrics: dict[str, Any] = {
        "selected_pair_count": len(selected_pairs),
        "orientation_consistent_count": 0,
        "swapped_count": 0,
    }
    if selected_pairs:
        _progress(f"arm=selective_adjacent_pairwise comparisons={len(selected_pairs)}")
        pair_messages = llm_reranker.build_pairwise_rerank_prompt(
            reads,
            ordered_base,
            top_k=min(24, len(ordered_base)),
            max_history_items=15,
            comparisons=selected_pairs,
        )
        pairwise_max_tokens = llm_reranker.PAIRWISE_MAX_OUTPUT_TOKENS
        pair_result = ollama.chat(
            pair_messages,
            schema=pairwise_output_schema(selected_pairs),
            max_tokens=pairwise_max_tokens,
            seed=seed,
        )
        arm_stats["selective_adjacent_pairwise"] = _call_stats(
            [_chat_record(pair_result, pair_messages, max_tokens=pairwise_max_tokens)]
        )
        decisions, pair_diagnostics = (
            parse_pairwise_response(pair_result.content, selected_pairs)
            if not pair_result.failure
            else ([], {f"provider_{pair_result.failure}": 1})
        )
        if pair_result.failure and pair_result.http_status is not None:
            pair_diagnostics[f"http_{pair_result.http_status}"] = 1
        reranked, apply_diagnostics = llm_reranker.apply_pairwise_preferences(
            ordered_base,
            selected_pairs,
            decisions,
            top_k=min(24, len(ordered_base)),
        )
        pairwise_metrics.update(_pair_metrics(selected_pairs, decisions, outcomes))
        pairwise_metrics["swapped_count"] = int(
            apply_diagnostics.get("swapped_count") or 0
        )
        pairwise_metrics["apply_reason"] = str(
            apply_diagnostics.get("reason") or "applied"
        )
        arm_diagnostics["selective_adjacent_pairwise"] = pair_diagnostics
        arm_metrics["selective_adjacent_pairwise"] = ranking_metrics(reranked, outcomes)
        arm_metrics["selective_adjacent_pairwise"].update(pairwise_metrics)
    else:
        arm_stats["selective_adjacent_pairwise"] = _call_stats([])
        arm_diagnostics["selective_adjacent_pairwise"] = {"no_close_pairs": 1}
        arm_metrics["selective_adjacent_pairwise"] = {
            **ranking_metrics(ordered_base, outcomes),
            **pairwise_metrics,
        }

    random_pairs = select_random_pairs(
        ordered_base,
        seed=pair_seed,
        max_pairs=4,
    )
    random_pairs = llm_reranker.shuffle_pairwise_comparisons(random_pairs, seed=pair_seed + 1)
    random_metrics: dict[str, Any] = {"random_pair_count": len(random_pairs)}
    if random_pairs:
        _progress(f"arm=random_pair_diagnostic comparisons={len(random_pairs)}")
        random_messages = llm_reranker.build_pairwise_rerank_prompt(
            reads,
            ordered_base,
            top_k=len(ordered_base),
            max_history_items=15,
            comparisons=random_pairs,
        )
        random_max_tokens = llm_reranker.PAIRWISE_MAX_OUTPUT_TOKENS
        random_result = ollama.chat(
            random_messages,
            schema=pairwise_output_schema(random_pairs),
            max_tokens=random_max_tokens,
            seed=seed,
        )
        arm_stats["random_pair_diagnostic"] = _call_stats(
            [_chat_record(random_result, random_messages, max_tokens=random_max_tokens)]
        )
        random_decisions, random_diagnostics = (
            parse_pairwise_response(random_result.content, random_pairs)
            if not random_result.failure
            else ([], {f"provider_{random_result.failure}": 1})
        )
        if random_result.failure and random_result.http_status is not None:
            random_diagnostics[f"http_{random_result.http_status}"] = 1
        random_metrics.update(_pair_metrics(random_pairs, random_decisions, outcomes))
        random_metrics["random_pair_count"] = random_metrics.pop("pair_count")
        arm_diagnostics["random_pair_diagnostic"] = random_diagnostics
    else:
        arm_stats["random_pair_diagnostic"] = _call_stats([])
        arm_diagnostics["random_pair_diagnostic"] = {"no_pairs": 1}

    return {
        "phase": phase,
        "profile_number": profile_number,
        "pool_size": len(candidates),
        "judged_pool_size": len(outcomes),
        "arms": arm_metrics,
        "pair_diagnostics": random_metrics,
        "historical_relevance": historical_relevance,
        "call_stats": arm_stats,
        "failure_diagnostics": arm_diagnostics,
    }


def _checkpoint_record_key(
    phase: str, profile_number: int, fingerprint: str
) -> tuple[str, str, int]:
    return fingerprint, phase, profile_number


def _validate_reader_checkpoint(record: Mapping[str, Any], phase: str, profile_number: int) -> None:
    """Reject incomplete reader records before using them in aggregate results."""
    prediction_arms = ("full_history", TASTE_ARM, "shuffled_ratings")
    metric_arms = {"v5_local", "selective_adjacent_pairwise", *prediction_arms}
    for arm in prediction_arms:
        metric_arms.update((f"{arm}_plus_v5", f"{arm}_rating_plus_v5"))
    call_arms = {*prediction_arms, "selective_adjacent_pairwise", "random_pair_diagnostic"}
    metrics = record.get("arms")
    stats = record.get("call_stats")
    diagnostics = record.get("failure_diagnostics")
    if (
        record.get("phase") != phase or record.get("profile_number") != profile_number
        or record.get("pool_size") != 120 or record.get("judged_pool_size") != 24
        or not isinstance(metrics, Mapping) or not metric_arms <= set(metrics)
        or any(not isinstance(metrics[name], Mapping) or not {
            "heldout_4plus_in_first8", "heldout_1_2_in_first8", "judged_in_first8",
            "unjudged_in_first8", "4plus_share_among_judged_first8", "1_2_share_among_judged_first8",
            "ndcg8_observed_only", "auc_4plus_judged_only", "auc_4plus_prediction_only",
            "prediction_mae_judged", "prediction_coverage_pool", "prediction_coverage_judged",
        } <= set(metrics[name]) for name in metric_arms if name in metrics)
        or not isinstance(stats, Mapping) or not call_arms <= set(stats)
        or any(not isinstance(stats[name], Mapping) or not {
            "calls", "failure_counts", "latencies_ms", "input_bytes", "output_limit_count", "near_limit_count",
            "prompt_tokens", "completion_tokens", "token_usage_known_calls",
        } <= set(stats[name]) for name in call_arms if name in stats)
        or not isinstance(diagnostics, Mapping) or not call_arms <= set(diagnostics)
        or any(not isinstance(diagnostics[name], Mapping) for name in call_arms if name in diagnostics)
        or not isinstance(record.get("historical_relevance"), Mapping)
        or not isinstance(record.get("pair_diagnostics"), Mapping)
    ):
        raise ValueError(f"Incomplete checkpoint record for profile {profile_number}")
    for name in metric_arms:
        values = metrics[name]
        counts = (values["heldout_4plus_in_first8"], values["heldout_1_2_in_first8"],
                  values["judged_in_first8"], values["unjudged_in_first8"])
        proportions = (values[key] for key in (
            "4plus_share_among_judged_first8", "1_2_share_among_judged_first8", "ndcg8_observed_only",
            "auc_4plus_judged_only", "auc_4plus_prediction_only", "prediction_coverage_pool",
            "prediction_coverage_judged"))
        error = values["prediction_mae_judged"]
        if (any(type(value) is not int or not 0 <= value <= 8 for value in counts)
                or any(value is not None and (type(value) not in (int, float) or not 0 <= value <= 1)
                       for value in proportions)
                or (error is not None and (type(error) not in (int, float) or not 0 <= error <= 4))):
            raise ValueError(f"Invalid checkpoint metrics for profile {profile_number}")
    for name in call_arms:
        values = stats[name]
        calls, latencies = values["calls"], values["latencies_ms"]
        if (type(calls) is not int or calls < 0 or not isinstance(latencies, list) or len(latencies) != calls
                or any(type(ms) not in (int, float) or not 0 <= ms < math.inf for ms in latencies)
                or not isinstance(values["failure_counts"], Mapping)
                or any(type(n) is not int or n < 0 for n in values["failure_counts"].values())
                or any(type(values[key]) is not int or values[key] < 0 for key in (
                    "input_bytes", "output_limit_count", "near_limit_count", "token_usage_known_calls"))
                or any(values[key] is not None and (type(values[key]) is not int or values[key] < 0)
                       for key in ("prompt_tokens", "completion_tokens"))):
            raise ValueError(f"Invalid checkpoint call stats for profile {profile_number}")


def _ensure_private(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.parent.stat().st_mode & 0o077:
        raise ValueError("Checkpoint parent directory must be private (mode 0700)")
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError("Checkpoint must be a regular file")


def read_checkpoint(
    path: Path, fingerprint: str
) -> dict[tuple[str, str, int], dict[str, Any]]:
    records: dict[tuple[str, str, int], dict[str, Any]] = {}
    _ensure_private(path)
    if not path.exists():
        return records
    with path.open(encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            if not line.endswith("\n"):
                raise ValueError(f"Malformed checkpoint line {line_number}")
            try:
                item = json.loads(line, parse_constant=_reject_json_constant,
                                  parse_float=_finite_json_float, object_pairs_hook=_unique_json_object)
            except ValueError:
                raise ValueError(f"Malformed checkpoint line {line_number}") from None
            if not isinstance(item, dict):
                raise ValueError(f"Malformed checkpoint record at line {line_number}")
            if item.get("fingerprint") != fingerprint:
                raise ValueError(
                    "Checkpoint fingerprint does not match this evaluation"
                )
            if not isinstance(item.get("phase"), str) or item["phase"] not in {"development", "validation"}:
                raise ValueError(f"Invalid checkpoint phase at line {line_number}")
            if (
                type(item.get("profile_number")) is not int
                or item["profile_number"] < 1
            ):
                raise ValueError(
                    f"Invalid checkpoint profile number at line {line_number}"
                )
            key = _checkpoint_record_key(
                str(item.get("phase") or ""),
                int(item.get("profile_number") or 0),
                fingerprint,
            )
            if key in records:
                raise ValueError(f"Duplicate checkpoint record at line {line_number}")
            records[key] = item
    return records


def _reject_json_constant(_value: str) -> None:
    raise ValueError("Non-finite JSON value")


def _unique_json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def _finite_json_float(value: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("Non-finite JSON value")
    return number


def append_checkpoint(path: Path, record: Mapping[str, Any]) -> None:
    """Atomically replace a private checkpoint; callers must use one writer."""
    _ensure_private(path)
    fingerprint = record.get("fingerprint")
    phase, number = record.get("phase"), record.get("profile_number")
    if (
        not isinstance(fingerprint, str) or not fingerprint
        or not isinstance(phase, str) or phase not in {"development", "validation"}
        or type(number) is not int or number < 1
    ):
        raise ValueError("Invalid checkpoint record identity")
    existing = read_checkpoint(path, fingerprint)
    if _checkpoint_record_key(phase, number, fingerprint) in existing:
        raise ValueError("Duplicate checkpoint record")
    payload = (json.dumps(record, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n").encode()
    previous = b""
    if path.exists():
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(descriptor, "rb") as source:
            previous = source.read()
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(previous)
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def implementation_digest(*additional_scripts: str) -> str:
    """Prevent a resumed study from mixing different scorers or prompt builders."""
    paths = [
        *(ENGINE / "afterword_engine").glob("*.py"),
        *(SCRIPTS / name for name in (
            "evaluate_reader_prompts.py", "evaluate_reader_ranking.py", "reader_model_data.py",
            "goodbooks_data.py", *additional_scripts,
        )),
    ]
    digest = sha256()
    for path in sorted(paths):
        digest.update(path.relative_to(ENGINE).as_posix().encode() + b"\0")
        digest.update(sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def _fingerprint(
    phase: str, seed: int, batch_size: int, context_size: int, digest: str,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
) -> str:
    payload = {
        "dataset": "Goodbooks-10k-v1",
        "files": FILE_DIGESTS,
        "phase": phase,
        "history": 25,
        "pool": 120,
        "seed": seed,
        "batch_size": batch_size,
        "context_size": context_size,
        "timeout_seconds": timeout_seconds,
        "max_item_output_tokens": MAX_ITEM_OUTPUT_TOKENS,
        "output_token_margin": OUTPUT_TOKEN_MARGIN,
        "prediction_schema_policy": 1,
        "model": OLLAMA_MODEL,
        "model_digest": digest,
        "script_policy": 7,
        "implementation": implementation_digest(),
        "taste_policy": llm_scoring.TASTE_POLICY_VERSION,
        "reference": REFERENCE_SHA256,
    }
    return sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _aggregate(records: Sequence[Mapping[str, Any]], phase: str) -> dict[str, Any]:
    selected = [item for item in records if item.get("phase") == phase]
    arm_names = sorted({name for item in selected for name in (item.get("arms") or {})})
    arm_metrics: dict[str, Any] = {}
    for name in arm_names:
        keys = sorted(
            {
                key
                for item in selected
                for key in ((item.get("arms") or {}).get(name) or {})
                if isinstance(
                    ((item.get("arms") or {}).get(name) or {}).get(key), (int, float)
                )
            }
        )
        arm_metrics[name] = {
            key: statistics.mean(
                float(item["arms"][name][key])
                for item in selected
                if isinstance(
                    (item.get("arms") or {}).get(name, {}).get(key), (int, float)
                )
            )
            for key in keys
        }
        arm_metrics[name]["profiles"] = sum(
            name in (item.get("arms") or {}) for item in selected
        )
    call_totals: dict[str, Any] = {}
    for name in sorted(
        {key for item in selected for key in (item.get("call_stats") or {})}
    ):
        calls = [
            item["call_stats"][name]
            for item in selected
            if name in item.get("call_stats", {})
        ]
        latencies = [ms for call in calls for ms in call["latencies_ms"]]
        call_totals[name] = {
            "calls": sum(int(call.get("calls") or 0) for call in calls),
            "successful_calls": sum(
                int(call.get("successful_calls") or 0) for call in calls
            ),
            "failure_counts": dict(
                sum(
                    (Counter(call.get("failure_counts") or {}) for call in calls),
                    Counter(),
                )
            ),
            "output_limit_count": sum(
                int(call.get("output_limit_count") or 0) for call in calls
            ),
            "near_limit_count": sum(int(call.get("near_limit_count") or 0) for call in calls),
            **{
                key: sum(call[key] for call in calls) if all(call.get(key) is not None for call in calls) else None
                for key in ("input_bytes", "prompt_tokens", "completion_tokens", "token_usage_known_calls")
            },
            "external_cost_usd": 0.0,
            "mean_latency_ms": statistics.mean(latencies) if latencies else None,
            "p95_latency_ms": _percentile95(latencies),
        }
    failures: dict[str, Any] = {}
    for name in sorted(
        {key for item in selected for key in (item.get("failure_diagnostics") or {})}
    ):
        failures[name] = dict(
            sum(
                (
                    Counter((item.get("failure_diagnostics") or {}).get(name, {}))
                    for item in selected
                ),
                Counter(),
            )
        )
    random_rows = [item.get("pair_diagnostics", {}) for item in selected]
    random_pair_count = sum(
        int(item.get("random_pair_count") or 0) for item in random_rows
    )
    consistent_count = sum(
        int(item.get("orientation_consistent_count") or 0) for item in random_rows
    )
    judged_pair_count = sum(
        int(item.get("judged_unequal_pair_count") or 0) for item in random_rows
    )
    correct_pair_count = sum(
        int(item.get("higher_rating_correct_count") or 0) for item in random_rows
    )
    relevance_rows = [item.get("historical_relevance", {}) for item in selected]
    relevance_keys = sorted(
        {
            key
            for row in relevance_rows
            for key, value in row.items()
            if isinstance(value, (int, float))
        }
    )
    historical_relevance = {
        key: statistics.mean(
            float(row[key])
            for row in relevance_rows
            if isinstance(row.get(key), (int, float))
        )
        for key in relevance_keys
    }
    return {
        "phase": phase,
        "profiles_completed": len(selected),
        "arms": arm_metrics,
        "paired_differences": _paired_differences([item["arms"] for item in selected]),
        "call_totals": call_totals,
        "failure_diagnostics": failures,
        "random_pair_diagnostics": {
            "random_pair_count": random_pair_count,
            **{
                key: sum(int(item.get(key, 0)) for item in random_rows)
                for key in ("a_count", "b_count", "uncertain_count", "missing_count")
            },
            "orientation_consistent_count": consistent_count,
            "judged_unequal_pair_count": judged_pair_count,
            "higher_rating_correct_count": correct_pair_count,
            "higher_rating_preference_accuracy": (
                correct_pair_count / judged_pair_count if judged_pair_count else None
            ),
        },
        "historical_relevance": historical_relevance,
    }


def _paired_differences(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Resample whole readers, keeping a common denominator within each contrast."""
    comparisons = [
        ("full_history", TASTE_ARM),
        ("full_history_rating_plus_v5", f"{TASTE_ARM}_rating_plus_v5"),
        ("shuffled_ratings", "full_history"),
        ("v5_local", "full_history_rating_plus_v5"),
        ("v5_local", f"{TASTE_ARM}_rating_plus_v5"),
        ("v5_local", "selective_adjacent_pairwise"),
    ]
    metrics = (
        "heldout_4plus_in_first8", "heldout_1_2_in_first8", "judged_in_first8",
        "auc_4plus_judged_only", "prediction_mae_judged",
    )
    result = {}
    for baseline, challenger in comparisons:
        arms = (baseline, challenger)
        both = [
            {name: {k: row[name].get(k) for k in metrics} for name in arms}
            for row in rows if all(name in row for name in arms)
        ]
        if both:
            result[f"{challenger}_vs_{baseline}"] = summarize(both, 2000, arms)
    return result


def run_evaluation(
    *,
    data_dir: Path,
    phase: str,
    profiles: int,
    batch_size: int,
    seed: int,
    context_size: int,
    ollama: LocalOllama,
    checkpoint: Path | None = None,
) -> dict[str, Any]:
    if phase not in {"development", "validation"}:
        raise ValueError("Only Goodbooks development or validation is allowed")
    if profiles < 1:
        raise ValueError("profiles must be at least one")
    if not 1 <= batch_size <= MAX_BATCH_SIZE:
        raise ValueError(f"batch_size must be between 1 and {MAX_BATCH_SIZE}")
    if context_size not in SUPPORTED_CONTEXT_SIZES:
        raise ValueError("context_size must be 8192, 16384 or 32768")
    if ollama.context_size != context_size:
        raise ValueError("Ollama client context size does not match evaluation")
    model = ollama.verify_model()
    fingerprint = _fingerprint(phase, seed, batch_size, context_size, model["digest"], ollama.timeout_seconds)
    existing = read_checkpoint(checkpoint, fingerprint) if checkpoint else {}
    for (_fingerprint_value, _record_phase, number), record in existing.items():
        _validate_reader_checkpoint(record, phase, number)
    trials, catalog = goodbooks_trials(data_dir, phase, history=25, limit=profiles)
    if len(trials) != profiles:
        raise ValueError(
            f"Expected {profiles} public {phase} profiles, found {len(trials)}"
        )
    records = []
    for profile_number, trial in enumerate(trials, 1):
        key = _checkpoint_record_key(phase, profile_number, fingerprint)
        if key in existing:
            records.append(existing[key])
            continue
        _progress(f"phase={phase} profile={profile_number}/{profiles} started")
        result = evaluate_trial(
            ollama,
            trial,
            catalog,
            phase=phase,
            profile_number=profile_number,
            seed=seed + profile_number,
            batch_size=batch_size,
        )
        record = {"fingerprint": fingerprint, **result}
        if checkpoint:
            _validate_reader_checkpoint(record, phase, profile_number)
            append_checkpoint(checkpoint, record)
        records.append(record)
        _progress(f"phase={phase} profile={profile_number}/{profiles} checkpointed")
    report = _aggregate(records, phase)
    report.update(
        {
            "dataset": "Goodbooks-10k-v1",
            "model": model,
            "taste_policy": llm_scoring.TASTE_POLICY_VERSION,
            "fingerprint": fingerprint,
            "history_size": 25,
            "common_pool_size": 120,
            "batch_size": batch_size,
            "context_size": context_size,
            "max_prediction_output_tokens_per_item": MAX_ITEM_OUTPUT_TOKENS,
            "prediction_output_token_margin": OUTPUT_TOKEN_MARGIN,
            "exact_prediction_batch_length": True,
            "seed": seed,
            "temperature": 0.0,
            "checkpoint_enabled": checkpoint is not None,
            "provider_cost_usd": 0.0,
            "raw_prompts_persisted": False,
            "reader_identifiers_persisted": False,
        }
    )
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--data-dir",
        type=Path,
        required=True,
        help="Directory with pinned public Goodbooks v1 CSV files",
    )
    parser.add_argument(
        "--phase", choices=("development", "validation"), default="development"
    )
    parser.add_argument(
        "--profiles",
        type=int,
        default=2,
        help="Number of deterministic profiles from this partition",
    )
    parser.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE)
    parser.add_argument(
        "--context-size",
        type=int,
        choices=SUPPORTED_CONTEXT_SIZES,
        default=MAX_CONTEXT_SIZE,
    )
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--timeout-seconds", type=float, default=DEFAULT_TIMEOUT_SECONDS)
    parser.add_argument(
        "--checkpoint", type=Path, help="Optional private JSONL aggregate checkpoint"
    )
    args = parser.parse_args()
    if args.profiles < 1:
        parser.error("--profiles must be at least 1")
    try:
        ollama = LocalOllama(
            context_size=args.context_size, timeout_seconds=args.timeout_seconds
        )
        try:
            report = run_evaluation(
                data_dir=args.data_dir,
                phase=args.phase,
                profiles=args.profiles,
                batch_size=args.batch_size,
                context_size=args.context_size,
                seed=args.seed,
                ollama=ollama,
                checkpoint=args.checkpoint,
            )
        finally:
            ollama.close()
    except (OSError, RuntimeError, ValueError) as exc:
        parser.exit(2, f"evaluation stopped: {type(exc).__name__}: {exc}\n")
    print(json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
