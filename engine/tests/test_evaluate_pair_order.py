"""Synthetic checks for the offline pair-order comparison."""

from __future__ import annotations

import json
from pathlib import Path
import sys
from types import SimpleNamespace

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import evaluate_pair_order as study


def test_validation_window_skips_reserved_prefix_and_is_bounded():
    trials = list(range(study.VALIDATION_START + 3))
    assert study._validation_window(trials, 3) == [432, 433, 434]
    with pytest.raises(ValueError):
        study._validation_window(trials, 4)
    with pytest.raises(ValueError):
        study._validation_window(trials, study.VALIDATION_READERS + 1)


def test_registration_pins_v7_inputs_offsets_and_call_caps():
    registered = study.registration(8, {"ratings.csv": "a" * 64}, "b" * 64, "c" * 64)
    assert registered["policy"] == "ab-cpu-pair-order-v1"
    assert registered["sample"]["start"] == 432
    assert registered["sample"]["screened_prior_validation_readers"] == 432
    assert registered["sample"]["earlier_prompt_readers"] == 192
    assert registered["sample"]["prior_prediction_readers"] == 240
    assert registered["sample"]["profiles"] == 8
    assert registered["ranker"]["exact_words"] is True
    assert registered["ranker"]["personal_confidence_recovery"] is False
    assert registered["pairs"]["max_pairs"] == 4
    assert registered["prompt"]["paired_tokens"] == 768
    assert registered["prompt"]["split_tokens_each"] == 384
    assert registered["model"]["id"] == "qwen3.5:9b"
    assert registered["model"]["file_sha256"] == "b" * 64
    assert len(registered["source_sha256"]) == 64


def test_preparation_uses_all_references_and_hides_target_ratings(monkeypatch):
    trial = SimpleNamespace(
        history=[(None, i, 4) for i in range(25)],
        target=[(None, i, 1 + i % 5) for i in range(25, 49)],
        pool=list(range(49, 24, -1)),
    )
    catalog = {i: {"title": f"Title {i}", "author": f"Author {i}", "genres": [],
                   "description": ""} for i in range(50)}
    reference, model, public_catalog = object(), object(), object()

    def rank(profile, candidates, vectors, **kwargs):
        assert kwargs == {
            "publication_era": False, "book_reference": reference,
            "reader_model": model, "reader_interests": True,
            "open_catalog": public_catalog, "calibrated_topics": True,
        }
        assert len(candidates) == len(vectors) == 24
        assert all("rating" not in item for item in candidates)
        assert [item["title"] for item in candidates] == [f"Title {i}" for i in range(48, 24, -1)]
        return [dict(item, score=100 - 3 * item["id"]) for item in candidates]

    monkeypatch.setattr(study.ranking, "rank_candidates_with_profile", rank)
    case = study._prepare_case(
        trial, catalog, study.LocalHashingEmbedder(), reference, model, public_catalog, 432,
    )
    assert case["outcomes"] == {i: 1 + (49 - i) % 5 for i in range(1, 25)}
    # Large gaps mean no calls. All 24 books are still eligible for the slate.
    result = study._run_reader(None, case)
    study._validate_record(result)
    assert result["selected_pairs"] == 0
    assert result["base"]["hits"] == result["paired"]["hits"] == result["split"]["hits"]
    assert result["paired"]["calls"]["count"] == result["split"]["calls"]["count"] == 0
    assert study._calls([result], "paired")["request_latency_ms_mean"] is None
    trial.pool.pop()
    with pytest.raises(ValueError, match="distinct"):
        study._prepare_case(
            trial, catalog, study.LocalHashingEmbedder(), reference, model, public_catalog, 432,
        )


def test_production_pair_selector_caps_and_boundary_are_preserved():
    ordered = [
        {"id": index + 1, "score": 80 - index * 0.1}
        for index in range(24)
    ]
    selected = study.select_pairwise_comparisons(ordered)
    assert len(selected) == 4
    assert (selected[0]["first_position"], selected[0]["second_position"]) == (7, 8)
    assert all(abs(
        ordered[pair["first_position"]]["score"]
        - ordered[pair["second_position"]]["score"]
    ) <= 2.5 for pair in selected)
    opaque = study.shuffle_pairwise_comparisons(selected, seed=91_435)
    assert opaque == study.shuffle_pairwise_comparisons(selected, seed=91_435)
    assert all(
        pair["forward_comparison_id"] != pair["reverse_comparison_id"]
        and pair["_pairwise_opaque_version"] == 1
        for pair in opaque
    )


def test_pair_diagnostics_keep_base_fallbacks_in_unequal_denominator():
    pairs = [
        {
            "first_id": 1, "second_id": 2, "forward_first_is_a": True,
            "forward_comparison_id": "p1f", "reverse_comparison_id": "p1r",
        },
        {
            "first_id": 3, "second_id": 4, "forward_first_is_a": False,
            "forward_comparison_id": "p2f", "reverse_comparison_id": "p2r",
        },
        {
            "first_id": 5, "second_id": 6, "forward_first_is_a": True,
            "forward_comparison_id": "p3f", "reverse_comparison_id": "p3r",
        },
        {
            "first_id": 7, "second_id": 8, "forward_first_is_a": True,
            "forward_comparison_id": "p4f", "reverse_comparison_id": "p4r",
        },
        {
            "first_id": 9, "second_id": 10, "forward_first_is_a": True,
            "forward_comparison_id": "p5f", "reverse_comparison_id": "p5r",
        },
    ]
    decisions = [
        {"comparison_id": "p1f", "choice": "A"},
        {"comparison_id": "p1r", "choice": "B"},
        {"comparison_id": "p2f", "choice": "A"},
        {"comparison_id": "p2r", "choice": "B"},
        {"comparison_id": "p4f", "choice": "UNCERTAIN"},
        {"comparison_id": "p4r", "choice": "A"},
        {"comparison_id": "p5f", "choice": "A"},
        {"comparison_id": "p5r", "choice": "A"},
    ]
    outcomes = {1: 5, 2: 2, 3: 1, 4: 4, 5: 5, 6: 2, 7: 1, 8: 5, 9: 3, 10: 3}
    result = study._pair_diagnostics(pairs, decisions, outcomes)
    assert result["base_order_agreement"] == 1
    assert result["reversal_agreement"] == 1
    assert result["orientation_disagreement"] == 1
    assert result["missing"] == 1
    assert result["abstain"] == 1
    assert result["same_label_A"] == 1
    assert result["unequal_star_pairs"] == 4
    assert result["base_higher_rating_correct"] == 2
    assert result["higher_rating_correct_with_base_fallback"] == 3
    assert result["confirmed_unequal_pairs"] == 2
    assert result["confirmed_higher_rating_correct"] == 2


def test_orientation_prompt_keeps_only_one_opaque_id_per_pair():
    messages = [
        {"role": "system", "content": "rules"},
        {"role": "user", "content": json.dumps({
            "comparisons": [
                {"comparison_id": "opaque-forward", "A": "first"},
                {"comparison_id": "opaque-reverse", "A": "second"},
            ],
        })},
    ]
    pair = {
        "forward_comparison_id": "opaque-forward",
        "reverse_comparison_id": "opaque-reverse",
    }
    forward = study._orientation_messages(messages, [pair], "forward")
    assert [item["comparison_id"] for item in json.loads(forward[1]["content"])["comparisons"]] == [
        "opaque-forward"
    ]
    assert [item["comparison_id"] for item in json.loads(
        study._orientation_messages(messages, [pair], "reverse")[1]["content"]
    )["comparisons"]] == ["opaque-reverse"]


def test_malformed_verdict_does_not_discard_other_valid_comparisons():
    pairs = [{
        "forward_comparison_id": "good",
        "reverse_comparison_id": "also-good",
    }]
    content = json.dumps({"comparisons": [
            {"comparison_id": "good", "choice": "A", "reason": ""},
            {"comparison_id": "also-good", "choice": "maybe", "reason": ""},
        ]})

    class Response:
        status_code = 200

        def json(self):
            return {"choices": [{"finish_reason": "stop", "message": {"content": content}}]}

    class Client:
        def post(self, route, *, json, timeout):
            return Response()

    decisions, stats, errors = study._call(
        Client(), [{"role": "user", "content": "small"}], pairs, None, 8, 384,
    )
    assert decisions == [{"comparison_id": "good", "choice": "A", "reason": ""}]
    assert stats["failure"] == "parse_diagnostic"
    assert errors == {"parse_invalid_choice": 1, "parse_missing_comparison": 1}


def test_call_caps_model_id_and_does_not_return_response_text():
    class Response:
        status_code = 200

        def json(self):
            return {
                "usage": {"prompt_tokens": 31, "completion_tokens": 4},
                "choices": [{
                    "finish_reason": "stop",
                    "message": {"content": '{"comparisons":[]}'},
                }],
            }

    class Client:
        request = None

        def post(self, route, *, json, timeout):
            self.request = (route, json, timeout)
            return Response()

    pairs = [{
        "forward_comparison_id": "forward",
        "reverse_comparison_id": "reverse",
    }]

    class PairResponse(Response):
        def json(self):
            return {
                "usage": {"prompt_tokens": 31, "completion_tokens": 4},
                "choices": [{
                    "finish_reason": "stop",
                    "message": {"content": json.dumps({"comparisons": [
                        {"comparison_id": "forward", "choice": "A", "reason": ""},
                        {"comparison_id": "reverse", "choice": "B", "reason": ""},
                    ]})},
                }],
            }

    class PairClient(Client):
        def post(self, route, *, json, timeout):
            self.request = (route, json, timeout)
            return PairResponse()

    client = PairClient()
    decisions, stats, errors = study._call(
        client,
        [{"role": "user", "content": "small"}],
        pairs, None, 91_435, study.SPLIT_TOKENS,
    )
    assert errors == {}
    assert len(decisions) == 2
    assert client.request[0] == "/v1/chat/completions"
    assert client.request[1]["model"] == "qwen3.5:9b"
    assert client.request[1]["max_tokens"] == 384
    assert client.request[1]["seed"] == 91_435
    assert stats["prompt_tokens"] == 31
    assert stats["completion_tokens"] == 4
    assert "content" not in stats


def test_service_model_check_accepts_only_the_pinned_local_alias():
    class Response:
        status_code = 200

        def __init__(self, model_id):
            self.model_id = model_id

        def json(self):
            return {"data": [{"id": self.model_id}]}

    class Client:
        def __init__(self, model_id):
            self.model_id = model_id

        def get(self, route, *, timeout):
            assert route == "/v1/models" and timeout == 10
            return Response(self.model_id)

    study._verify_service(Client(study.MODEL_ID))
    with pytest.raises(ValueError, match="pinned model ID"):
        study._verify_service(Client("different-model"))


def test_checkpoint_is_aggregate_only_private_and_fingerprint_bound(tmp_path):
    path = tmp_path / "private"
    checkpoint = path / "metrics.jsonl"
    pair = {"selected_pairs": 1, "unequal_star_pairs": 1,
            "base_higher_rating_correct": 0, "higher_rating_correct_with_base_fallback": 0}
    record = {
        "sample_index": 432,
        "selected_pairs": 1,
        "arm_execution_order": ["paired", "split"],
        "base": {"hits": {"high_at8": 1, "low_at8": 1, "judged_at8": 8}, "pair": pair},
        "paired": {
            "hits": {"high_at8": 2, "low_at8": 1, "judged_at8": 8},
            "pair": dict(pair),
            "calls": {"count": 1},
        },
        "split": {
            "hits": {"high_at8": 3, "low_at8": 0, "judged_at8": 8},
            "pair": dict(pair),
            "calls": {"count": 2},
        },
        "fingerprint": "pinned",
    }
    assert study._checkpoint(checkpoint, "pinned", {"protocol": 1}) == {}
    study._atomic_json(checkpoint, {432: record}, lines=True)
    assert checkpoint.stat().st_mode & 0o777 == 0o600
    assert study._checkpoint(checkpoint, "pinned", {"protocol": 1}) == {432: record}
    assert (path / "metrics.jsonl.manifest.json").stat().st_mode & 0o777 == 0o600
    with pytest.raises(ValueError, match="Manifest differs"):
        study._checkpoint(checkpoint, "pinned", {"protocol": 2})
    wire = checkpoint.read_text(encoding="utf-8")
    assert "title" not in wire and "author" not in wire
    assert "comparison_id" not in wire and "reason" not in wire
    with pytest.raises(ValueError, match="fingerprint"):
        study._load(checkpoint, "other")
    (path / "metrics.jsonl.manifest.json").unlink()
    with pytest.raises(ValueError, match="Missing checkpoint manifest"):
        study._checkpoint(checkpoint, "pinned", {"protocol": 1})
    record["split"]["pair"]["unequal_star_pairs"] = 0
    study._atomic_json(checkpoint, {432: record}, lines=True)
    with pytest.raises(ValueError, match="share the same base"):
        study._load(checkpoint, "pinned")


def test_summary_reports_missing_token_counts_separately_from_known_zeros():
    records = [{"paired": {"calls": {
        "count": 1, "prompt_tokens": 0, "known_prompt_token_calls": known,
        "known_completion_token_calls": 0, "failures": {"truncated": 1},
        "parse_diagnostics": {"bad_choice": 2},
    }}} for known in (0, 1)]
    report = study._calls(records, "paired")
    assert report["calls"] == 2
    assert report["prompt_tokens"] == 0
    assert report["prompt_token_known_calls"] == 1
    assert report["completion_token_known_calls"] == 0
    assert report["failures"] == {"truncated": 2}
    assert report["parse_diagnostics"] == {"bad_choice": 4}


def test_damaged_checkpoint_fails_before_model_calls(tmp_path):
    path = tmp_path / "metrics.jsonl"
    path.write_text("[]\n")
    path.chmod(0o600)
    with pytest.raises(ValueError, match="Malformed"):
        study._load(path, "pinned")


@pytest.mark.parametrize("failure", ["timeout", "unavailable"])
def test_service_interruption_restarts_only_the_incomplete_reader(tmp_path, failure):
    checkpoint = tmp_path / "metrics.jsonl"
    books = [{"id": i, "title": f"Book {i}", "author": f"Author {i}", "score": 91 - i}
             for i in range(1, 25)]
    cases = [{
        "sample_index": i, "ordered": books, "base": books,
        "outcomes": {book["id"]: 1 + book["id"] % 5 for book in books},
        "rated": [{"title": "Earlier", "author": "Writer", "rating": 4}],
        "vectors": {},
    } for i in (432, 433)]
    seeds = []

    def respond(request):
        payload = json.loads(request.content)
        seeds.append(payload["seed"])
        if len(seeds) == 5:
            if failure == "timeout":
                raise httpx.ReadTimeout("sensitive transport detail")
            return httpx.Response(503)
        return httpx.Response(200, json={"choices": [{"finish_reason": "length"}]})

    options = {"checkpoint": checkpoint, "run_id": "same", "inputs": {}, "profiles": 2}
    with httpx.Client(transport=httpx.MockTransport(respond), base_url="http://localhost") as client:
        with pytest.raises(RuntimeError, match="Local inference interrupted"):
            study._execute(client, cases, **options)
        assert list(study._load(checkpoint, "same")) == [432]
        summary = study._execute(client, cases, **options)
    first_seed = study.SEED + study.PAIR_SEED_OFFSET + 432
    assert seeds == [first_seed] * 3 + [first_seed + 1] * 5
    assert list(study._load(checkpoint, "same")) == [432, 433]
    assert summary["cost_latency"]["paired"]["failures"] == {"truncated": 2}
    assert summary["cost_latency"]["split"]["failures"] == {"truncated": 4}
    assert summary["pair_diagnostics"]["split"]["missing"] == 8
    assert summary["larger_split_study_gate"]["eligible_to_consider"] is False


def test_accuracy_estimand_is_pooled_ratio_and_summary_gate_is_conservative():
    def record(index, correct_base, correct_paired, correct_split, pairs=2):
        def pair(base, corrected):
            return {
                "unequal_star_pairs": pairs,
                "base_higher_rating_correct": base,
                "higher_rating_correct_with_base_fallback": corrected,
            }
        def arm(base, corrected):
            return {"pair": pair(base, corrected), "hits": {
                "high_at8": corrected, "low_at8": 0, "judged_at8": 8,
            }, "calls": {"count": 0, "elapsed_ms": 0, "request_latency_ms": []}}
        return {
            "sample_index": index,
            "arm_execution_order": ["paired", "split"],
            "base": arm(correct_base, correct_base),
            "paired": arm(correct_base, correct_paired),
            "split": arm(correct_base, correct_split),
        }

    records = [
        record(432, 1, 1, 2),
        record(433, 0, 1, 2),
    ]
    delta = study._bootstrap_accuracy(records, "paired", "split", seed=12, draws=40)
    assert delta["left_pooled_accuracy"] == 0.5
    assert delta["right_pooled_accuracy"] == 1.0
    assert delta["delta"] == 0.5
    assert delta["ratio"] == "pooled correct / pooled unequal-star pairs; readers resampled as clusters"
    summary = study._summarize(records, "synthetic")
    assert summary["unequal_pair_accuracy_bootstrap_deltas"]["split_minus_paired"]["delta"] == 0.5
    assert summary["pair_diagnostics"]["split"]["unequal_star_pairs"] == 4
    assert summary["larger_split_study_gate"]["completed_registered_sample"] is False
    assert summary["larger_split_study_gate"]["unequal_star_pairs_minimum_met"] is False
    assert summary["larger_split_study_gate"]["eligible_to_consider"] is False
