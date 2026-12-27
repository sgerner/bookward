import json
from pathlib import Path
import random
import sys
from types import SimpleNamespace

import httpx
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import evaluate_prompt_transfer as transfer
import evaluate_reader_prompts as prompts
from reader_model_data import Trial


def _goodbooks_trial():
    targets = [(None, f"target-{i}", float(i % 5 + 1)) for i in range(24)]
    unjudged = [f"unjudged-{i:03d}" for i in range(96)]
    return Trial([(None, "read-0", 5.0)], targets, [*targets_keys(targets), *unjudged])


def targets_keys(targets):
    return [key for _stamp, key, _rating in targets]


def _review_trial():
    history = [(1_000 + index, f"read-{index}", 5.0 if index % 2 else 2.0) for index in range(10)]
    pool = [f"candidate-{index}" for index in range(40)]
    target = [(None, key, 5.0 if index % 2 == 0 else 2.0) for index, key in enumerate(pool[:8])]
    return Trial(history, target, pool)


def _catalog(trial, *, tag="Science fiction"):
    catalog = {}
    for index, (_stamp, key, _rating) in enumerate(trial.history):
        catalog[key] = {
            "title": f"Space Read {index}",
            "author": f"Reader Author {index}",
            "genres": [tag],
            "description": "A reader history item.",
        }
    for index, key in enumerate(trial.pool):
        catalog[key] = {
            "title": f"Space Candidate {index}",
            "author": f"Candidate Author {index}",
            "genres": [tag],
            "description": "A public catalog candidate.",
        }
    return catalog


def test_goodbooks_pool_drop_is_seeded_position_independent_and_order_preserving():
    trial = _goodbooks_trial()
    reduced = transfer._trim_goodbooks_trial(trial, 712)
    reversed_trial = Trial(trial.history, trial.target, list(reversed(trial.pool)))
    reversed_reduced = transfer._trim_goodbooks_trial(reversed_trial, 712)

    assert len(reduced.target) == 24
    assert len(reduced.pool) == 100
    assert set(key for _, key, _ in reduced.target) <= set(reduced.pool)
    expected_drop = set(random.Random(712).sample(sorted(trial.pool[24:]), 20))
    assert set(trial.pool) - set(reduced.pool) == expected_drop
    assert set(reduced.pool) == set(reversed_reduced.pool)
    assert reduced.pool == [key for key in trial.pool if key in set(reduced.pool)]


def test_kindle25_masks_but_still_excludes_older_history_and_is_stable_with_skip(monkeypatch, tmp_path):
    # Each reader has seen another reader's target more than 25 works ago.
    trials = []
    catalog = {}
    for user in range(3):
        targets = [(1_000 + i, f"work-{user}-{i}", 5) for i in range(24)]
        older = [(1, f"work-{(user+1) % 3}-0", 2)]
        history = older + [(50 + i, f"prior-{user}-{i}", 4) for i in range(25)]
        trials.append(Trial(history, targets, targets_keys(targets)))
        for _, key, _ in history + targets:
            catalog[key] = {"title": key, "author": f"Author {key}"}

    def prepared(directory, phases):
        assert phases == ("validation",)
        return {"validation": trials}, catalog, {}

    monkeypatch.setattr(transfer, "prepare_judged_trials", prepared)
    kwargs = {"dataset": "kindle25", "phase": "validation", "seed": 42}
    selected, _ = transfer.load_trials(tmp_path, profiles=2, skip=0, **kwargs)
    second, _ = transfer.load_trials(tmp_path, profiles=1, skip=1, **kwargs)
    assert second == selected[1:]
    assert selected[0].history == trials[0].history[-25:]
    assert len(set(selected[0].pool)) == 40
    assert "work-1-0" not in selected[0].pool
    assert set(trials[0].pool) <= set(selected[0].pool)
    assert len(selected[0].target) == 24
    with pytest.raises(ValueError, match="development and validation"):
        transfer.load_trials(tmp_path, dataset="kindle25", phase="test", profiles=2, skip=0, seed=42)


def test_loaders_use_fixed_histories_and_default_validation_skip(monkeypatch, tmp_path):
    trial = _goodbooks_trial()
    calls = []

    def goodbooks(_directory, phase, *, history, limit):
        calls.append((phase, history, limit))
        return [trial] * limit, {key: {} for key in trial.pool}

    monkeypatch.setattr(transfer, "goodbooks_trials", goodbooks)
    selected, _catalog_rows = transfer.load_trials(
        tmp_path, dataset="goodbooks", phase="validation", profiles=2, skip=192, seed=4
    )
    assert calls == [("validation", 25, 194)]
    assert len(selected) == 2 and all(len(item.pool) == 100 for item in selected)
    assert transfer.resolve_skip("goodbooks", "validation", None) == 192
    assert transfer.resolve_skip("goodbooks", "development", None) == 0
    with pytest.raises(ValueError, match="first 192"):
        transfer.resolve_skip("goodbooks", "validation", 191)

    review = _review_trial()
    review_calls = []

    def reviews(_directory, *, kindle, phases, limit):
        review_calls.append((kindle, phases, limit))
        return {phases[0]: [review] * limit}, _catalog(review)

    monkeypatch.setattr(transfer, "review_trials", reviews)
    selected, _catalog_rows = transfer.load_trials(
        tmp_path, dataset="kindle", phase="development", profiles=1, skip=3, seed=4
    )
    assert review_calls == [(True, ("development",), 4)]
    assert len(selected) == 1
    assert len(selected[0].history) == 10 and len(selected[0].pool) == 40


def test_arm_order_rotation_is_deterministic_and_balanced():
    arms = ("full_history", "taste_v2", "shuffled_taste_v2")

    orders = [transfer.rotated_arm_order(arms, index, 8) for index in range(1, 4)]

    assert orders[0] == ("shuffled_taste_v2", "full_history", "taste_v2")
    assert orders[1] == ("full_history", "taste_v2", "shuffled_taste_v2")
    assert orders[2] == ("taste_v2", "shuffled_taste_v2", "full_history")


def test_local_prompt_runner_accepts_32768_without_weakening_byte_guard():
    captured = {}

    def respond(request):
        captured.update(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "message": {"content": '{"ok":true}'},
                "done_reason": "stop",
            },
        )

    with httpx.Client(transport=httpx.MockTransport(respond), trust_env=False) as client:
        ollama = prompts.LocalOllama(client, context_size=32768)
        result = ollama.chat([{"role": "user", "content": "small"}], schema={}, max_tokens=16, seed=1)
    assert result.content == '{"ok":true}'
    assert captured["options"]["num_ctx"] == 32768
    assert prompts.MAX_CONTEXT_SIZE == 16384
    assert prompts.SUPPORTED_CONTEXT_SIZES == (8192, 16384, 32768)

    with httpx.Client(
        transport=httpx.MockTransport(lambda _request: pytest.fail("oversize request sent")),
        trust_env=False,
    ) as client:
        result = prompts.LocalOllama(client, context_size=32768).chat(
            [{"role": "user", "content": "é" * 48_000}], schema={}, max_tokens=2048, seed=1
        )
    assert result.failure == "context_bound"


def test_locked_prompt_eval_accepts_explicit_context_without_changing_default(monkeypatch, tmp_path):
    trial = _goodbooks_trial()
    monkeypatch.setattr(
        prompts,
        "goodbooks_trials",
        lambda *_args, **_kwargs: ([trial], {key: {} for key in trial.pool}),
    )
    monkeypatch.setattr(
        prompts,
        "evaluate_trial",
        lambda _client, _trial, _catalog, **kwargs: {
            "phase": kwargs["phase"],
            "profile_number": kwargs["profile_number"],
            "arms": {},
            "call_stats": {},
            "failure_diagnostics": {},
            "historical_relevance": {},
        },
    )

    class Model:
        context_size = 32768
        timeout_seconds = 180.0

        @staticmethod
        def verify_model():
            return {"name": prompts.OLLAMA_MODEL, "digest": prompts.OLLAMA_DIGEST}

    report = prompts.run_evaluation(
        data_dir=tmp_path,
        phase="development",
        profiles=1,
        batch_size=20,
        seed=3,
        context_size=32768,
        ollama=Model(),
    )

    assert report["context_size"] == 32768
    assert prompts.MAX_CONTEXT_SIZE == 16384


def test_rating_adjustment_is_centered_rating_only_and_missing_stays_neutral():
    books = [{"id": 1, "status": "recommended"}, {"id": 2, "status": "recommended"}, {"id": 3}]
    predictions = {1: (5.0, 91.0), 2: (1.0, 8.0)}

    full = transfer._with_rating_adjustment(books, predictions, 1.0)
    half = transfer._with_rating_adjustment(books, predictions, 0.5)

    assert full[0]["llm_adjustment"] == 40
    assert full[1]["llm_adjustment"] == -40
    assert half[0]["llm_adjustment"] == 20
    assert half[1]["llm_adjustment"] == -20
    assert "llm_adjustment" not in full[2]
    assert "llm_save_adjustment" not in full[0]


def test_prediction_batch_summary_keeps_partial_ids_and_reports_coverage():
    books = [{"id": index} for index in range(1, 5)]
    out_of_order = {
        "ratings": [
            {"n": 4, "rating": 4.0, "save": 20},
            {"n": 2, "rating": 3.0, "save": 30},
            {"n": 1, "rating": 2.0, "save": 40},
            {"n": 3, "rating": 5.0, "save": 50},
        ]
    }
    values, diagnostics = prompts.parse_prediction_response(json.dumps(out_of_order), books)
    complete = transfer._prediction_batch_summary(values, diagnostics, len(books))
    assert complete["status"] == "complete"
    assert complete["valid_predictions"] == 4
    assert complete["coverage"] == 1

    missing = {"ratings": [out_of_order["ratings"][0], out_of_order["ratings"][1], out_of_order["ratings"][2]]}
    values, diagnostics = prompts.parse_prediction_response(json.dumps(missing), books)
    partial = transfer._prediction_batch_summary(values, diagnostics, len(books))
    assert partial["status"] == "partial"
    assert partial["valid_predictions"] == 3
    assert partial["missing_or_invalid_predictions"] == 1
    assert partial["coverage"] == 0.75

    duplicate = {
        "ratings": [
            {"n": 1, "rating": 2.0, "save": 20},
            {"n": 2, "rating": 3.0, "save": 30},
            {"n": 2, "rating": 4.0, "save": 40},
            {"n": 4, "rating": 5.0, "save": 50},
        ]
    }
    values, diagnostics = prompts.parse_prediction_response(json.dumps(duplicate), books)
    ambiguous = transfer._prediction_batch_summary(values, diagnostics, len(books))
    assert ambiguous["status"] == "partial"
    assert ambiguous["valid_predictions"] == 2
    assert ambiguous["missing_or_invalid_predictions"] == 2
    assert ambiguous["diagnostics"]["duplicate_number"] == 1

    invalid = {
        "ratings": [
            {"n": 1, "rating": 2.0, "save": 20},
            {"n": 2, "rating": 6.0, "save": 30},
            {"n": 3, "rating": 4.0, "save": 40},
            {"n": 4, "rating": 5.0, "save": 50},
        ]
    }
    values, diagnostics = prompts.parse_prediction_response(json.dumps(invalid), books)
    rejected = transfer._prediction_batch_summary(values, diagnostics, len(books))
    assert rejected["status"] == "partial"
    assert rejected["valid_predictions"] == 3
    assert rejected["diagnostics"]["invalid_prediction"] == 1

    values, diagnostics = prompts.parse_prediction_response('{"ratings": []}', books)
    none_valid = transfer._prediction_batch_summary(values, diagnostics, len(books))
    assert none_valid["status"] == "no_valid"
    assert none_valid["missing_or_invalid_predictions"] == 4


def test_matched_accuracy_excludes_unrated_books_and_different_partial_responses():
    outcomes = {1: 3.0, 2: 5.0, 3: 1.0}
    forecasts = {
        "full_history": {1: 3.0, 2: 1.5, 4: 4.0},
        "taste_v2": {1: 2.5, 3: 1.0, 4: 2.0},
        "shuffled_taste_v2": {1: 4.5, 4: 3.0},
    }
    assert transfer._matched_errors(outcomes, forecasts) == (
        1, {"full_history": 0.0, "taste_v2": 0.5, "shuffled_taste_v2": 1.5}
    )
    forecasts["taste_v2"] = {}
    assert transfer._matched_errors(outcomes, forecasts) == (0, dict.fromkeys(forecasts))


def test_selected_input_digest_is_deterministic_and_covers_metadata():
    trial = _review_trial()
    catalog = _catalog(trial)
    digest = transfer._selected_inputs_digest([trial], catalog)

    assert digest == transfer._selected_inputs_digest([trial], catalog)
    changed_catalog = {key: dict(item) for key, item in catalog.items()}
    changed_catalog[trial.pool[0]]["title"] = "Changed public title"
    assert digest != transfer._selected_inputs_digest([trial], changed_catalog)
    changed_trial = Trial(trial.history, trial.target, trial.pool[:-1] + ["different-item"])
    changed_catalog["different-item"] = catalog[trial.pool[0]]
    assert digest != transfer._selected_inputs_digest([changed_trial], changed_catalog)


class _MockOllama:
    context_size = transfer.LARGE_CONTEXT_SIZE
    timeout_seconds = 180.0

    def __init__(self):
        self.messages = []
        self.sizes = []

    def verify_model(self):
        return {"name": transfer.OLLAMA_MODEL, "digest": "test-digest"}

    def chat(self, messages, *, schema, max_tokens, seed):
        self.messages.append(messages)
        size = schema["properties"]["ratings"]["maxItems"]
        self.sizes.append((size, max_tokens, seed))
        body = {
            "ratings": [
                {"n": number, "rating": 5.0 if number % 2 else 1.0, "save": 50}
                for number in range(1, size + 1)
            ]
        }
        return prompts.ChatResult(json.dumps(body), 400, size * 10, 8.0, 6.0)


def _fake_vector_lookup(catalog, keys, *, query, model):
    return {
        key: np.asarray([1.0, 1.0 + index / 100, 0.5, 0.25], dtype=np.float32)
        for index, key in enumerate(sorted(set(keys)), 1)
    }


def test_large_pool_runs_one_shared_prompt_batch_per_rotated_arm(monkeypatch):
    trial = _review_trial()
    catalog = _catalog(trial)
    monkeypatch.setattr(transfer, "diversify_discovery_slate", lambda ordered, _vectors: (list(ordered), {}))

    def rank(_profile, candidates, _vectors, **_kwargs):
        return [
            {**candidate, "score": float(80 - candidate["id"]) + float(candidate.get("llm_adjustment") or 0)}
            for candidate in candidates
        ]

    monkeypatch.setattr(transfer, "rank_candidates_with_profile", rank)
    ollama = _MockOllama()
    record = transfer.evaluate_trial(
        ollama,
        trial,
        catalog,
        profile_number=1,
        seed=0,
        arms=transfer.PREDICTION_ARMS,
        reference=object(),
        reader_model=object(),
        open_catalog=SimpleNamespace(library=object()),
        vector_lookup=_fake_vector_lookup,
    )

    assert len(ollama.messages) == 3
    assert [item[0] for item in ollama.sizes] == [40, 40, 40]
    assert record["call_stats"]["taste_v2"]["calls"] == 1
    assert record["call_stats"]["taste_v2"]["input_bytes"] > 0
    assert record["call_stats"]["taste_v2"]["p95_latency_ms"] == 8
    assert any(
        "SHARED READER EXAMPLES" in message[1]["content"]
        for message in ollama.messages
    )
    assert record["prediction_quality"]["taste_v2"]["prediction_coverage_pool"] == 1
    assert "v6_no_llm" in record["arms"]
    assert "v6_taste_v2_half" in record["arms"]
    assert "v6_taste_v2_full" in record["arms"]
    assert "v7_taste_v2_full" in record["arms"]
    assert record["arms"]["v7_no_llm"] == record["arms"]["v6_no_llm"]
    assert "v5_no_llm" in record["arms"]
    assert "v5_full_history_full" in record["arms"]
    assert record["arms"]["v6_no_llm"]["auc"] is not None
    assert {"hits", "low", "new_author_hits", "new_author_books"} <= set(
        record["arms"]["v6_no_llm"]
    )
    assert record["prediction_quality"]["taste_v2"]["prediction_mae_judged"] is not None
    assert record["matched_judged_count"] == 8
    paired = transfer._aggregate([{**record, "phase": "development"}], phase="development", bootstrap=4)
    assert paired["matched_judged_count"] == 8
    assert paired["profiles_with_matches"] == 1
    contrast = paired["paired_differences"]["v6_taste_v2_full_vs_v6_full_history_full"]
    assert contrast["prediction_mae_matched"]["readers"] == 1
    assert "prediction_mae_judged" not in contrast
    topic_contrast = paired["paired_differences"]["v7_taste_v2_full_vs_v7_full_history_full"]
    assert topic_contrast["prediction_mae_matched"]["readers"] == 1


def test_paired_aggregate_uses_common_profiles_and_bootstrap_pairs():
    first = {
        "arms": {
            "v6_no_llm": {"hits": 2, "auc": 0.5},
            "v6_full_history_full": {"hits": 3, "auc": None},
            "v6_taste_v2_full": {"hits": 4, "auc": 0.75},
            "v6_shuffled_taste_v2_full": {"hits": 2, "auc": 0.25},
        },
        "prediction_quality": {},
        "call_stats": {},
        "failure_diagnostics": {},
    }
    second = {
        "arms": {
            "v6_no_llm": {"hits": 3, "auc": 0.6},
            "v6_full_history_full": {"hits": 4, "auc": 0.8},
            "v6_taste_v2_full": {"hits": 2, "auc": 0.4},
            "v6_shuffled_taste_v2_full": {"hits": 3, "auc": 0.6},
        },
        "prediction_quality": {},
        "call_stats": {},
        "failure_diagnostics": {},
    }

    result = transfer._aggregate([first, second], phase="validation", bootstrap=32)

    comparison = result["paired_differences"]["v6_taste_v2_full_vs_v6_no_llm"]
    assert comparison["hits"]["readers"] == 2
    assert comparison["hits"]["vs_v6_no_llm"]["delta"] == 0.5
    assert comparison["auc"]["readers"] == 2
    assert "ci95" in comparison["auc"]["vs_v6_no_llm"]
    full_vs_taste = result["paired_differences"][
        "v6_taste_v2_full_vs_v6_full_history_full"
    ]
    assert full_vs_taste["hits"]["vs_v6_full_history_full"]["delta"] == -0.5
    assert full_vs_taste["auc"]["readers"] == 1
    taste_vs_shuffle = result["paired_differences"][
        "v6_taste_v2_full_vs_v6_shuffled_taste_v2_full"
    ]
    assert taste_vs_shuffle["hits"]["vs_v6_shuffled_taste_v2_full"]["delta"] == 0.5


def test_aggregate_reports_prompt_bytes_latency_and_failures():
    stats = {
        "calls": 1,
        "successful_calls": 0,
        "input_bytes": 1200,
        "latencies_ms": [40.0],
        "failure_counts": {"http_status": 1},
    }
    record = {
        "arms": {},
        "prediction_quality": {},
        "call_stats": {"full_history": stats},
        "failure_diagnostics": {
            "full_history": {"provider_http_status": 1, "malformed_json": 1}
        },
    }

    result = transfer._aggregate([record], phase="development", bootstrap=0)

    assert result["call_stats"]["full_history"]["prompt_bytes"] == 1200
    assert result["call_stats"]["full_history"]["p95_latency_ms"] == 40
    assert result["call_stats"]["full_history"]["provider_failure_counts"] == {
        "http_status": 1
    }
    assert result["failure_diagnostics"]["full_history"] == {
        "provider_http_status": 1,
        "malformed_json": 1,
    }


def test_checkpoint_rejects_config_mismatch_and_contains_no_candidate_ids(tmp_path, monkeypatch):
    checkpoint = tmp_path / "prompt-transfer.jsonl"
    trial = _review_trial()
    catalog = _catalog(trial)
    fake = _MockOllama()
    monkeypatch.setattr(
        transfer,
        "rank_candidates_with_profile",
        lambda _profile, candidates, _vectors, **_kwargs: [
            {**item, "score": 50.0 + float(item.get("llm_adjustment") or 0)}
            for item in candidates
        ],
    )
    monkeypatch.setattr(transfer, "_vectors", _fake_vector_lookup)
    report = transfer.run_experiment(
        fake,
        [trial],
        catalog,
        dataset="books",
        phase="development",
        skip=0,
        seed=7,
        bootstrap=8,
        arms=("taste_v2",),
        checkpoint=checkpoint,
        reference=object(),
        reader_model=object(),
        open_catalog=SimpleNamespace(library=object()),
    )
    assert report["profiles_completed"] == 1
    assert report["source_pool_size"] == 40
    assert report["pool_size"] == 40
    assert report["judged_target_count"] == 8
    assert report["sampled_unjudged_count"] == 32
    assert "profile_number" not in report
    text = checkpoint.read_text(encoding="utf-8")
    assert "candidate-0" not in text and "read-0" not in text
    saved_record = json.loads(text)
    assert saved_record["profile_digest"]
    assert saved_record["prediction_batches"]["taste_v2"]["status"] == "complete"

    incomplete = dict(saved_record)
    incomplete["prediction_quality"] = dict(saved_record["prediction_quality"])
    incomplete["prediction_quality"].pop("taste_v2")
    checkpoint.write_text(json.dumps(incomplete) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="incomplete"):
        transfer.run_experiment(
            fake,
            [trial],
            catalog,
            dataset="books",
            phase="development",
            skip=0,
            seed=7,
            bootstrap=8,
            arms=("taste_v2",),
            checkpoint=checkpoint,
            reference=object(),
            reader_model=object(),
            open_catalog=SimpleNamespace(library=object()),
        )

    extra = {**saved_record, "profile_number": 2}
    checkpoint.write_text(text + json.dumps(extra) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="unexpected profile"):
        transfer.run_experiment(
            fake, [trial], catalog, dataset="books", phase="development", skip=0, seed=7,
            bootstrap=8, arms=("taste_v2",), checkpoint=checkpoint, reference=object(),
            reader_model=object(), open_catalog=SimpleNamespace(library=object()),
        )

    checkpoint.write_text(text, encoding="utf-8")
    fake.timeout_seconds = 240.0
    with pytest.raises(ValueError, match="fingerprint"):
        transfer.run_experiment(
            fake, [trial], catalog, dataset="books", phase="development", skip=0, seed=7,
            bootstrap=8, arms=("taste_v2",), checkpoint=checkpoint, reference=object(),
            reader_model=object(), open_catalog=SimpleNamespace(library=object()),
        )
    fake.timeout_seconds = 180.0
    with pytest.raises(ValueError, match="fingerprint"):
        transfer.run_experiment(
            fake,
            [trial],
            catalog,
            dataset="books",
            phase="development",
            skip=0,
            seed=8,
            bootstrap=8,
            arms=("taste_v2",),
            checkpoint=checkpoint,
            reference=object(),
            reader_model=object(),
            open_catalog=SimpleNamespace(library=object()),
        )


def test_fingerprint_covers_dataset_selection_model_and_prompt_policy():
    base = {
        "dataset": "books",
        "phase": "validation",
        "profiles": 2,
        "skip": 0,
        "seed": 9,
        "bootstrap": 2000,
        "arms": ("full_history", "taste_v2"),
        "model_digest": "digest-a",
        "selected_inputs_digest": "inputs-a",
    }
    baseline = transfer._fingerprint(**base)

    assert baseline != transfer._fingerprint(**{**base, "skip": 1})
    assert baseline != transfer._fingerprint(**{**base, "arms": ("taste_v2",)})
    assert baseline != transfer._fingerprint(**{**base, "model_digest": "digest-b"})
    assert baseline != transfer._fingerprint(**{**base, "selected_inputs_digest": "inputs-b"})
    assert baseline != transfer._fingerprint(**{**base, "timeout_seconds": 240.0})


def test_aggregate_counts_complete_partial_and_invalid_prediction_batches():
    def batch(status, valid, diagnostics=None):
        return {
            "status": status,
            "expected_predictions": 4,
            "valid_predictions": valid,
            "missing_or_invalid_predictions": 4 - valid,
            "coverage": valid / 4,
            "diagnostics": diagnostics or {},
        }

    records = [
        {"prediction_batches": {"taste_v2": batch("complete", 4)}},
        {"prediction_batches": {"taste_v2": batch("partial", 3, {"invalid_prediction": 1})}},
        {"prediction_batches": {"taste_v2": batch("no_valid", 0, {"provider_http_status": 1})}},
    ]

    result = transfer._aggregate(records, phase="validation", bootstrap=0)

    assert result["prediction_batches"]["taste_v2"] == {
        "complete_batches": 1,
        "partial_batches": 1,
        "no_valid_batches": 1,
        "expected_predictions": 12,
        "valid_predictions": 7,
        "missing_or_invalid_predictions": 5,
        "coverage": 7 / 12,
        "diagnostics": {"invalid_prediction": 1, "provider_http_status": 1},
    }
