import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import evaluate_reader_prompts as evaluation
from afterword_engine import llm_reranker, llm_scoring, llm_taste


def _history():
    return [
        {
            "id": 1,
            "title": "Orbital Gardens",
            "author": "A. Known",
            "rating": 5,
            "catalog_subjects": ["Science fiction", "Space"],
        },
        {
            "id": 2,
            "title": "Alien Harvest",
            "author": "B. Writer",
            "rating": 1.5,
            "catalog_subjects": ["Science fiction", "Space"],
        },
        {
            "id": 3,
            "title": "Winter Archive",
            "author": "C. Writer",
            "rating": 4,
            "catalog_subjects": ["History"],
        },
    ]


def _books(count=12):
    return [
        {
            "id": index,
            "title": f"Book {index}",
            "author": f"Author {index}",
            "release_date": "",
            "genres": '["Science fiction"]',
            "description": f"A public catalog description for book {index}.",
            "score": 90.0 - index / 10,
            "status": "recommended",
            "explanation": [],
        }
        for index in range(1, count + 1)
    ]


def _mock_client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler), trust_env=False)


def test_local_client_refuses_non_loopback_endpoint_and_checks_exact_digest():
    try:
        evaluation.LocalOllama(url="http://localhost:11434")
    except ValueError as exc:
        assert "pinned 127.0.0.1" in str(exc)
    else:
        raise AssertionError("non-pinned endpoint was accepted")

    client = _mock_client(
        lambda request: httpx.Response(
            200,
            json={
                "models": [
                    {
                        "name": evaluation.OLLAMA_MODEL,
                        "digest": evaluation.OLLAMA_DIGEST,
                    },
                    {"name": "unrelated-local-model:tag", "digest": "private"},
                ]
            },
        )
    )
    ollama = evaluation.LocalOllama(client)
    assert ollama.verify_model() == {
        "name": evaluation.OLLAMA_MODEL,
        "digest": evaluation.OLLAMA_DIGEST,
    }

    wrong = evaluation.LocalOllama(
        _mock_client(
            lambda request: httpx.Response(
                200,
                json={"models": [{"name": evaluation.OLLAMA_MODEL, "digest": "wrong"}]},
            )
        )
    )
    try:
        wrong.verify_model()
    except RuntimeError as exc:
        assert "digest" in str(exc)
    else:
        raise AssertionError("wrong model digest was accepted")


def test_chat_is_local_schema_constrained_think_off_and_temperature_stable():
    captured = {}
    timeouts = []

    def respond(request):
        captured.update(json.loads(request.content))
        timeouts.append(request.extensions["timeout"])
        return httpx.Response(
            200,
            json={
                "message": {"role": "assistant", "content": '{"ok":true}'},
                "prompt_eval_count": 123,
                "eval_count": 8,
                "total_duration": 25_000_000,
                "done_reason": "stop",
            },
        )

    ollama = evaluation.LocalOllama(_mock_client(respond), context_size=16384, timeout_seconds=240)
    result = ollama.chat(
        [{"role": "user", "content": "public test"}],
        schema={"type": "object"},
        max_tokens=256,
        seed=2613,
    )

    assert result.content == '{"ok":true}'
    assert (result.prompt_tokens, result.completion_tokens) == (123, 8)
    assert result.model_elapsed_ms == 25.0
    assert result.done_reason == "stop"
    assert captured["model"] == evaluation.OLLAMA_MODEL
    assert captured["think"] is False
    assert captured["options"] == {
        "temperature": 0.0,
        "seed": 2613,
        "num_predict": 256,
        "num_ctx": 16384,
    }
    assert captured["format"] == {"type": "object"}
    assert timeouts[0]["read"] == 240


def test_truncated_response_counts_usage_and_never_supplies_predictions():
    def respond(_request):
        return httpx.Response(200, json={
            "message": {"content": '{"ratings":[]}'}, "done_reason": "length",
            "prompt_eval_count": 45, "eval_count": 32,
        })

    with _mock_client(respond) as client:
        result = evaluation.LocalOllama(client).chat([], schema={}, max_tokens=32, seed=0)
    assert result.failure == "truncated"
    assert not result.content and result.completion_tokens == 32


def test_prompt_arms_use_same_candidate_pool_and_shuffled_control_only_changes_ratings():
    history = _history()
    books = _books(3)
    taste = llm_taste.build_taste_profile(history, [])
    full = llm_scoring.build_request(
        evaluation.PREDICTION_PROMPT_MODEL, history, [], books
    )
    taste_request = llm_scoring.build_request(
        evaluation.PREDICTION_PROMPT_MODEL, history, [], books, taste
    )
    shuffled = evaluation.deterministic_shuffled_history(history, 500)
    shuffled_request = llm_scoring.build_request(
        evaluation.PREDICTION_PROMPT_MODEL, shuffled, [], books
    )

    full_text = evaluation.flatten_prediction_request(full)[1]["content"]
    taste_text = evaluation.flatten_prediction_request(taste_request)[1]["content"]
    shuffled_text = evaluation.flatten_prediction_request(shuffled_request)[1][
        "content"
    ]
    assert "READING HISTORY" in full_text
    assert "LOCAL READER TASTE PROFILE" in taste_text
    for candidate in books:
        assert candidate["title"] in full_text and candidate["title"] in taste_text
        assert candidate["title"] in shuffled_text
    assert [item["title"] for item in shuffled] == [item["title"] for item in history]
    assert sorted(item["rating"] for item in shuffled) == sorted(
        item["rating"] for item in history
    )
    assert [item["rating"] for item in shuffled] != [item["rating"] for item in history]


def test_prediction_parser_and_v5_fallback_keep_invalid_outputs_out_of_metrics():
    books = _books(3)
    parsed, diagnostic = evaluation.parse_prediction_response(
        json.dumps(
            {
                "ratings": [
                    {"n": 1, "rating": 4.5, "save": 51},
                    {"n": 2, "rating": 9, "save": 52},
                    {"n": 3, "rating": 3, "save": 80},
                ]
            }
        ),
        books,
    )
    ratings = {k: pair[0] for k, pair in parsed.items()}
    order = evaluation.order_with_v5_fallback(books, ratings, [3, 2, 1])

    assert parsed == {1: (4.5, 51), 3: (3.0, 80)}
    assert diagnostic == {"invalid_prediction": 1}
    assert [item["id"] for item in order] == [1, 2, 3]
    metrics = evaluation.ranking_metrics(
        order,
        {1: 5, 2: 1, 3: 4},
        predictions=ratings,
    )
    assert metrics["heldout_4plus_in_first8"] == 2
    assert metrics["auc_4plus_judged_only"] == 0.5
    assert metrics["prediction_coverage_pool"] == 2 / 3


def test_prediction_output_budget_is_shared_and_scales_with_batch_size():
    assert evaluation.prediction_output_budget(16_000, 4) == 640
    assert evaluation.prediction_output_budget(16_000, 16) == 1792
    assert evaluation.prediction_output_budget(256, 16) == 256

    try:
        evaluation.prediction_output_budget(0, 4)
    except ValueError as exc:
        assert "positive" in str(exc)
    else:
        raise AssertionError("zero output budget was accepted")


def test_prediction_schema_requires_exact_local_batch_length():
    schema = evaluation.prediction_output_schema(7)

    assert schema["properties"]["ratings"]["minItems"] == 7
    assert schema["properties"]["ratings"]["maxItems"] == 7
    assert "minItems" not in llm_scoring.OUTPUT_SCHEMA["properties"]["ratings"]

    try:
        evaluation.prediction_output_schema(0)
    except ValueError as exc:
        assert "positive" in str(exc)
    else:
        raise AssertionError("empty batch schema was accepted")


def test_historical_relevance_metrics_cover_candidate_selected_evidence(monkeypatch):
    profile = llm_taste.build_taste_profile(_history(), [])
    monkeypatch.setattr(
        llm_taste,
        "context_for_books",
        lambda _profile, _candidates: [
            SimpleNamespace(
                lines=("liked evidence", "counterexample"), matched_topics=("space",)
            ),
            SimpleNamespace(lines=(), matched_topics=()),
            SimpleNamespace(lines=("history evidence",), matched_topics=()),
            SimpleNamespace(lines=(), matched_topics=()),
        ],
    )

    metrics = evaluation.historical_relevance_metrics(profile, _books(4))

    assert metrics == {
        "candidate_history_evidence_coverage": 0.5,
        "mean_history_evidence_items_per_candidate": 0.75,
        "candidate_topic_match_coverage": 0.25,
    }


def test_prediction_arm_uses_shared_per_item_cap_for_every_batch():
    class CaptureOllama:
        def __init__(self):
            self.budgets = []
            self.schemas = []

        def chat(self, messages, *, schema, max_tokens, seed):
            self.budgets.append(max_tokens)
            self.schemas.append(schema)
            return evaluation.ChatResult('{"ratings":[]}', 100, 3, 1.0, 1.0)

    ollama = CaptureOllama()
    predictions, stats, diagnostics = evaluation.run_prediction_arm(
        ollama,
        arm="full_history",
        history=_history(),
        books=_books(9),
        seed=50,
        batch_size=4,
    )

    assert predictions == {}
    assert ollama.budgets == [640, 640, 352]
    assert [
        schema["properties"]["ratings"]["maxItems"] for schema in ollama.schemas
    ] == [4, 4, 1]
    assert stats["calls"] == 3
    assert diagnostics == {"no_predictions": 3}


def test_call_stats_detect_output_limit_reached():
    stats = evaluation._call_stats(
        [
            {
                "elapsed_ms": 10,
                "prompt_tokens": 100,
                "completion_tokens": 950,
                "max_tokens": 1000,
                "done_reason": "length",
            }
        ]
    )

    assert stats["output_limit_count"] == 1


def test_partial_usage_is_unknown_and_latency_uses_all_requests():
    stats = evaluation._call_stats([
        {"elapsed_ms": 2, "prompt_tokens": None, "completion_tokens": 80},
        {"elapsed_ms": 20, "prompt_tokens": 100, "completion_tokens": None},
    ])
    summary = evaluation._aggregate(
        [{"phase": "validation", "arms": {}, "call_stats": {"test": stats}}], "validation",
    )["call_totals"]["test"]
    assert summary["token_usage_known_calls"] == 0
    assert summary["prompt_tokens"] is summary["completion_tokens"] is None
    assert summary["mean_latency_ms"] == 11
    assert summary["p95_latency_ms"] == 20


def test_context_bound_fails_closed_before_sending():
    with httpx.Client(transport=httpx.MockTransport(lambda _: pytest.fail("oversize"))) as client:
        result = evaluation.LocalOllama(client=client).chat(
            [{"role": "user", "content": "é" * 4000}], schema={}, max_tokens=512, seed=0,
        )
    assert result.failure == "context_bound"


def test_paired_differences_exclude_unknown_judgements_only_for_that_metric():
    rows = [
        {
            "full_history": {"heldout_4plus_in_first8": 2, "auc_4plus_judged_only": 0.5},
            evaluation.TASTE_ARM: {"heldout_4plus_in_first8": 3, "auc_4plus_judged_only": auc},
        }
        for auc in (None, 0.75)
    ]
    stats = evaluation._paired_differences(rows)[f"{evaluation.TASTE_ARM}_vs_full_history"]
    assert stats["heldout_4plus_in_first8"]["vs_full_history"]["ci95"] == [1, 1]
    assert stats["heldout_4plus_in_first8"]["readers"] == 2
    assert stats["auc_4plus_judged_only"]["readers"] == 1
    assert stats["prediction_mae_judged"]["readers"] == 0


def test_random_and_adjacent_pair_prompts_reverse_a_b_without_scores():
    candidates = _books(12)
    reads = _history()
    random_pairs = llm_reranker.shuffle_pairwise_comparisons(
        evaluation.select_random_pairs(candidates, seed=718, max_pairs=4), seed=719,
    )
    messages = llm_reranker.build_pairwise_rerank_prompt(
        reads,
        candidates,
        top_k=len(candidates),
        comparisons=random_pairs,
    )
    payload = json.loads(messages[1]["content"])
    comparisons = payload["comparisons"]

    assert len(comparisons) == 2 * len(random_pairs)
    assert "score" not in json.dumps(payload).casefold()
    for pair in random_pairs:
        forward = next(
            item
            for item in comparisons
            if item["comparison_id"] == pair["forward_comparison_id"]
        )
        reverse = next(
            item
            for item in comparisons
            if item["comparison_id"] == pair["reverse_comparison_id"]
        )
        assert forward["A"] == reverse["B"]
        assert forward["B"] == reverse["A"]

    decisions = [
        {
            "comparison_id": pair["forward_comparison_id"],
            "choice": "B",
            "reason": "evidence",
        }
        for pair in random_pairs
    ] + [
        {
            "comparison_id": pair["reverse_comparison_id"],
            "choice": "A",
            "reason": "evidence",
        }
        for pair in random_pairs
    ]
    parsed, diagnostics = evaluation.parse_pairwise_response(
        json.dumps({"comparisons": decisions}), random_pairs
    )
    assert not diagnostics
    for pair in random_pairs:
        winner = pair["second_id"] if pair["forward_first_is_a"] else pair["first_id"]
        assert evaluation._paired_winner(pair, parsed) == winner
        assert evaluation._paired_winner({**pair, "forward_first_is_a": True}, parsed) == pair["second_id"]
        assert evaluation._paired_winner({**pair, "forward_first_is_a": False}, parsed) == pair["first_id"]


def test_metric_uses_judged_only_auc_and_does_not_count_unjudged_as_low():
    ordered = _books(8)
    metrics = evaluation.ranking_metrics(
        ordered,
        {2: 5, 3: 2, 4: 4},
    )

    assert metrics["heldout_4plus_in_first8"] == 2
    assert metrics["heldout_1_2_in_first8"] == 1
    assert metrics["judged_in_first8"] == 3
    assert metrics["unjudged_in_first8"] == 5
    assert metrics["auc_4plus_judged_only"] == 0.5


def test_checkpoint_is_private_and_contains_no_prompt_or_raw_identity_fields(tmp_path):
    private = tmp_path / "private"
    private.mkdir(mode=0o700)
    private.chmod(0o700)
    checkpoint = private / "metrics.jsonl"
    record = {
        "fingerprint": "fingerprint",
        "phase": "development",
        "profile_number": 1,
        "arms": {"full_history": {"heldout_4plus_in_first8": 2}},
        "call_stats": {"full_history": {"prompt_tokens": 3000}},
    }

    evaluation.append_checkpoint(checkpoint, record)
    loaded = evaluation.read_checkpoint(checkpoint, "fingerprint")
    content = checkpoint.read_text(encoding="utf-8")

    assert loaded[("fingerprint", "development", 1)] == record
    assert os.stat(checkpoint).st_mode & 0o077 == 0
    assert "title" not in content.casefold()
    assert "reader_id" not in content.casefold()


def test_checkpoint_replacement_is_durable_and_failed_replace_preserves_previous(tmp_path, monkeypatch):
    checkpoint = tmp_path / "metrics.jsonl"
    first = {"fingerprint": "f", "phase": "development", "profile_number": 1}
    second = {**first, "profile_number": 2}
    evaluation.append_checkpoint(checkpoint, first)
    before = checkpoint.read_bytes()
    calls = []
    original_fsync = evaluation.os.fsync
    original_replace = evaluation.os.replace

    def fsync(fd):
        calls.append("fsync")
        original_fsync(fd)

    def fail_replace(source, destination):
        assert calls == ["fsync"]
        raise OSError("interrupted replacement")

    monkeypatch.setattr(evaluation.os, "fsync", fsync)
    monkeypatch.setattr(evaluation.os, "replace", fail_replace)
    with pytest.raises(OSError, match="interrupted"):
        evaluation.append_checkpoint(checkpoint, second)
    assert checkpoint.read_bytes() == before
    assert evaluation.read_checkpoint(checkpoint, "f")[("f", "development", 1)] == first
    assert sorted(path.name for path in tmp_path.iterdir()) == ["metrics.jsonl"]

    calls.clear()
    monkeypatch.setattr(evaluation.os, "replace", original_replace)
    evaluation.append_checkpoint(checkpoint, second)
    assert calls == ["fsync", "fsync"]  # replacement file, then parent directory
    assert len(evaluation.read_checkpoint(checkpoint, "f")) == 2
    assert os.stat(checkpoint).st_mode & 0o077 == 0
    with pytest.raises(ValueError, match="Duplicate"):
        evaluation.append_checkpoint(checkpoint, second)
    intact = checkpoint.read_bytes()
    with pytest.raises(ValueError, match="JSON"):
        evaluation.append_checkpoint(checkpoint, {**first, "profile_number": 3, "metric": float("nan")})
    assert checkpoint.read_bytes() == intact


@pytest.mark.parametrize("suffix", [b'{"broken":', b'{"fingerprint":"f"}',
                                    b'{"value":NaN}\n', b'{"value":1e999}\n',
                                    b'{"value":1,"value":2}\n'])
def test_checkpoint_rejects_malformed_or_incomplete_existing_records(tmp_path, suffix):
    checkpoint = tmp_path / "metrics.jsonl"
    first = {"fingerprint": "f", "phase": "development", "profile_number": 1}
    evaluation.append_checkpoint(checkpoint, first)
    with checkpoint.open("ab") as handle:
        handle.write(suffix)
    before = checkpoint.read_bytes()
    with pytest.raises(ValueError, match="Malformed"):
        evaluation.read_checkpoint(checkpoint, "f")
    with pytest.raises(ValueError, match="Malformed"):
        evaluation.append_checkpoint(checkpoint, {**first, "profile_number": 2})
    assert checkpoint.read_bytes() == before


def test_checkpoint_rejects_public_directory_and_symlink_at_start(tmp_path):
    private = tmp_path / "checks"
    private.mkdir()
    private.chmod(0o755)
    checkpoint = private / "metrics.jsonl"
    with pytest.raises(ValueError, match="private"):
        evaluation.read_checkpoint(checkpoint, "current-policy")
    private.chmod(0o700)
    checkpoint.symlink_to(tmp_path / "different")
    with pytest.raises(ValueError, match="regular file"):
        evaluation.append_checkpoint(checkpoint, {})
    assert not checkpoint.exists()


def test_real_evaluation_record_passes_checkpoint_validation_without_model_calls(monkeypatch):
    from reader_model_data import Trial

    history = [(None, f"history-{i}", float(i % 5 + 1)) for i in range(25)]
    pool = [f"candidate-{i}" for i in range(120)]
    target = [(None, key, float(i % 5 + 1)) for i, key in enumerate(pool[:24])]
    catalog = {key: {"title": key, "author": f"author-{key}", "genres": [], "description": ""}
               for key in [*(item[1] for item in history), *pool]}
    monkeypatch.setattr(evaluation, "v5_local_ranking", lambda _reads, books: [
        {**book, "score": 50.0} for book in books
    ])
    monkeypatch.setattr(evaluation, "run_prediction_arm", lambda *_args, **_kwargs: (
        {}, evaluation._call_stats([]), {},
    ))
    monkeypatch.setattr(evaluation.llm_reranker, "select_pairwise_comparisons", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(evaluation, "select_random_pairs", lambda *_args, **_kwargs: [])
    record = evaluation.evaluate_trial(object(), Trial(history, target, pool), catalog,
                                       phase="development", profile_number=1, seed=1, batch_size=20)
    evaluation._validate_reader_checkpoint(record, "development", 1)


def test_prediction_policy_and_serving_code_bind_checkpoint(monkeypatch):
    def fingerprint():
        return evaluation._fingerprint("validation", 2612, 20, 16384, "model")

    assert evaluation.TASTE_ARM == llm_scoring.TASTE_POLICY_VERSION.replace("-", "_")
    saved = fingerprint()
    assert saved == fingerprint()
    assert saved != evaluation._fingerprint("validation", 2612, 20, 16384, "model", 240)
    with monkeypatch.context() as patch:
        patch.setattr(llm_scoring, "TASTE_POLICY_VERSION", "new-policy")
        assert saved != fingerprint()
    monkeypatch.setattr(evaluation, "implementation_digest", lambda: "new-scorer")
    assert saved != fingerprint()


def test_checkpoint_rejects_incompatible_fingerprint(tmp_path):
    checkpoint = tmp_path / "metrics.jsonl"
    checkpoint.write_text(
        json.dumps(
            {
                "fingerprint": "other-policy",
                "phase": "development",
                "profile_number": 1,
            }
        )
        + "\n",
        encoding="utf-8",
    )

    try:
        evaluation.read_checkpoint(checkpoint, "current-policy")
    except ValueError as exc:
        assert "fingerprint" in str(exc)
    else:
        raise AssertionError("incompatible checkpoint was silently accepted")


def test_checkpoint_resumes_incrementally_beyond_five_profiles(tmp_path, monkeypatch):
    private = tmp_path / "private"
    private.mkdir(mode=0o700)
    private.chmod(0o700)
    checkpoint = private / "metrics.jsonl"

    class StubOllama:
        context_size = 8192
        timeout_seconds = 180.0

        def verify_model(self):
            return {"name": evaluation.OLLAMA_MODEL, "digest": evaluation.OLLAMA_DIGEST}

    trials = [object() for _ in range(6)]
    monkeypatch.setattr(
        evaluation,
        "goodbooks_trials",
        lambda directory, phase, *, history, limit: (trials[:limit], {}),
    )
    evaluated = []

    def fake_evaluate(
        _ollama, _trial, _catalog, *, phase, profile_number, seed, batch_size
    ):
        evaluated.append(profile_number)
        prediction_arms = ("full_history", evaluation.TASTE_ARM, "shuffled_ratings")
        arms = {"v5_local", "selective_adjacent_pairwise", *prediction_arms}
        for arm in prediction_arms:
            arms.update((f"{arm}_plus_v5", f"{arm}_rating_plus_v5"))
        call_arms = {*prediction_arms, "selective_adjacent_pairwise", "random_pair_diagnostic"}
        metrics = evaluation.ranking_metrics([{"id": i} for i in range(1, 121)], {})
        metrics["heldout_4plus_in_first8"] = profile_number
        return {
            "phase": phase,
            "profile_number": profile_number,
            "pool_size": 120,
            "judged_pool_size": 24,
            "arms": {name: dict(metrics) for name in arms},
            "historical_relevance": {
                "candidate_history_evidence_coverage": profile_number / 10
            },
            "pair_diagnostics": {},
            "call_stats": {name: evaluation._call_stats([]) for name in call_arms},
            "failure_diagnostics": {name: {} for name in call_arms},
        }

    monkeypatch.setattr(evaluation, "evaluate_trial", fake_evaluate)
    shared = {
        "data_dir": tmp_path,
        "phase": "development",
        "batch_size": 16,
        "seed": 99,
        "context_size": 8192,
        "ollama": StubOllama(),
        "checkpoint": checkpoint,
    }
    first = evaluation.run_evaluation(profiles=2, **shared)
    second = evaluation.run_evaluation(profiles=6, **shared)

    assert first["profiles_completed"] == 2
    assert second["profiles_completed"] == 6
    assert second["historical_relevance"]["candidate_history_evidence_coverage"] == 0.35
    assert evaluated == [1, 2, 3, 4, 5, 6]
    intact = checkpoint.read_text(encoding="utf-8")
    records = [json.loads(line) for line in intact.splitlines()]
    del records[0]["arms"][evaluation.TASTE_ARM]
    checkpoint.write_text("".join(json.dumps(record) + "\n" for record in records), encoding="utf-8")
    with pytest.raises(ValueError, match="Incomplete checkpoint"):
        evaluation.run_evaluation(profiles=6, **shared)
    checkpoint.write_text(intact, encoding="utf-8")
    shared["ollama"].timeout_seconds = 240.0
    with pytest.raises(ValueError, match="fingerprint"):
        evaluation.run_evaluation(profiles=6, **shared)
