import json
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from afterword_engine import llm_reranker
from afterword_engine import pairwise_cache
from afterword_engine.config import settings
from afterword_engine.database import initialize


def _candidates() -> list[dict[str, object]]:
    return [
        {
            "id": candidate_id,
            "title": f"Book {candidate_id}",
            "author": f"Author {candidate_id}",
            "genres": ["Literary Fiction"],
            "description": f"A distinct story for book {candidate_id}.",
            "score": 90.0 - candidate_id / 10,
            "explanation": [],
        }
        for candidate_id in range(1, 11)
    ]


def _pairwise_decisions(
    pairs: list[dict[str, object]], *, choose_second: set[str] | None = None
) -> list[dict[str, str]]:
    selected = choose_second or set()
    decisions: list[dict[str, str]] = []
    for pair in pairs:
        pair_id = str(pair["pair_id"])
        decisions.extend(
            [
                {
                    "comparison_id": str(pair["forward_comparison_id"]),
                    "choice": "B" if pair_id in selected else "uncertain",
                    "reason": "Matches the reader's completed-book preferences.",
                },
                {
                    "comparison_id": str(pair["reverse_comparison_id"]),
                    "choice": "A" if pair_id in selected else "uncertain",
                    "reason": "Matches the reader's completed-book preferences.",
                },
            ]
        )
    return decisions


def test_pair_selection_is_small_disjoint_and_includes_visible_boundary() -> None:
    pairs = llm_reranker.select_pairwise_comparisons(
        _candidates(), top_k=10, max_pairs=4, max_score_gap=2.5
    )

    assert len(pairs) == 4
    assert (pairs[0]["first_position"], pairs[0]["second_position"]) == (7, 8)
    used = [candidate_id for pair in pairs for candidate_id in (pair["first_id"], pair["second_id"])]
    assert len(used) == len(set(used))
    assert all(pair["second_position"] == pair["first_position"] + 1 for pair in pairs)


def test_pairwise_prompt_is_score_free_balanced_and_excludes_slate_feedback() -> None:
    candidates = _candidates()
    reads = [{"title": "Enjoyed Novel", "author": "Reader Favorite", "rating": 5.0}]
    events = [
        {
            "id": 1,
            "candidate_id": 1,
            "title": "Book 1",
            "author": "Author 1",
            "event_type": "save",
            "occurred_at": "2026-12-01T10:00:00Z",
        },
        {
            "id": 2,
            "candidate_id": 99,
            "title": "Saved Elsewhere",
            "author": "Other Author",
            "event_type": "save",
            "occurred_at": "2026-12-02T10:00:00Z",
        },
    ]
    messages, pairs, evidence_count = llm_reranker._build_pairwise_prompt_data(
        reads, candidates, interaction_events=events, top_k=10, max_pairs=2
    )
    payload = json.loads(messages[1]["content"])

    assert evidence_count >= 1
    assert len(pairs) == 2
    assert len(payload["comparisons"]) == 4
    assert "candidates" not in payload
    assert "Saved Elsewhere" in json.dumps(payload)
    assert "Book 1" not in json.dumps(payload["recent_discovery_saved_books"])
    serialized = json.dumps(payload)
    assert "base_score" not in serialized
    assert '"score"' not in serialized
    assert '"id": 1' not in serialized

    first = pairs[0]
    forward = next(
        comparison
        for comparison in payload["comparisons"]
        if comparison["comparison_id"] == first["forward_comparison_id"]
    )
    reverse = next(
        comparison
        for comparison in payload["comparisons"]
        if comparison["comparison_id"] == first["reverse_comparison_id"]
    )
    assert forward["A"]["title"] == reverse["B"]["title"]
    assert forward["B"]["title"] == reverse["A"]["title"]


def test_pairwise_apply_requires_reversed_agreement_and_preserves_scores() -> None:
    candidates = _candidates()
    pairs = llm_reranker.select_pairwise_comparisons(candidates, top_k=10, max_pairs=2)
    decisions = _pairwise_decisions(pairs, choose_second={str(pairs[0]["pair_id"])})

    reranked, diag = llm_reranker.apply_pairwise_preferences(
        candidates, pairs, decisions, top_k=10
    )

    assert diag["mode"] == "pairwise"
    assert diag["swapped_count"] == 1
    expected_order = [item["id"] for item in candidates]
    first_position = int(pairs[0]["first_position"])
    expected_order[first_position], expected_order[first_position + 1] = (
        expected_order[first_position + 1],
        expected_order[first_position],
    )
    assert [item["id"] for item in reranked] == expected_order
    assert {item["id"]: item["score"] for item in reranked} == {
        item["id"]: item["score"] for item in candidates
    }

    disagreement = [dict(item) for item in decisions]
    disagreement[1]["choice"] = "B"
    no_op, disagreement_diag = llm_reranker.apply_pairwise_preferences(
        candidates, pairs, disagreement, top_k=10
    )
    assert [item["id"] for item in no_op] == [item["id"] for item in candidates]
    assert disagreement_diag["swapped_count"] == 0


def test_pairwise_apply_rejects_stale_order_and_over_gap_swaps() -> None:
    candidates = _candidates()
    pairs = llm_reranker.select_pairwise_comparisons(candidates, top_k=10, max_pairs=1)
    decisions = _pairwise_decisions(pairs, choose_second={str(pairs[0]["pair_id"])})
    reversed_candidates = list(reversed(candidates))

    stale, stale_diag = llm_reranker.apply_pairwise_preferences(
        reversed_candidates, pairs, decisions, top_k=10
    )
    assert stale_diag["reason"] == "stale_order"
    assert [item["id"] for item in stale] == [item["id"] for item in reversed_candidates]

    far_apart = [dict(candidate) for candidate in candidates]
    far_apart[int(pairs[0]["second_position"])]["score"] = 80.0
    unchanged, gap_diag = llm_reranker.apply_pairwise_preferences(
        far_apart, pairs, decisions, top_k=10
    )
    assert gap_diag["swapped_count"] == 0
    assert [item["id"] for item in unchanged] == [item["id"] for item in far_apart]


def test_pairwise_local_request_caps_output_without_changing_other_modes(monkeypatch) -> None:
    requests: list[dict[str, object]] = []

    def fake_send(**kwargs):
        requests.append(kwargs)
        return {"comparisons": []}

    monkeypatch.setattr(llm_reranker, "send_pinned_llm_json_request", fake_send)
    messages = [{"role": "user", "content": "{}"}]
    kind, comparisons = llm_reranker._dispatch_chat_completion_payload(
        "http://localhost:11434",
        "",
        "qwen2.5:7b",
        messages,
        mode="ollama",
        max_output_tokens=llm_reranker.PAIRWISE_MAX_OUTPUT_TOKENS,
    )
    assert kind == "pairwise" and not comparisons
    assert requests[0]["json_body"]["options"]["num_predict"] == 768
    assert requests[0]["fallback_json_body"]["options"]["num_predict"] == 768

    llm_reranker._dispatch_chat_completion_payload(
        "http://localhost:11434", "", "qwen2.5:7b", messages, mode="ollama"
    )
    assert "num_predict" not in requests[1]["json_body"]["options"]


def test_pairwise_cache_ignores_score_jitter_and_uses_one_local_call(monkeypatch, tmp_path) -> None:
    llm_reranker.clear_llm_rerank_cache()
    monkeypatch.setattr(settings, "llm_pairwise_enabled", True)
    monkeypatch.setattr(settings, "llm_rerank_enabled", True)
    monkeypatch.setattr(settings, "llm_rerank_allowed_hosts", "localhost")
    candidates = _candidates()
    reads = [{"title": "Enjoyed Novel", "author": "Reader Favorite", "rating": 5.0}]
    calls: list[list[dict[str, str]]] = []

    def fake_request(_url, _key, _model, _timeout, messages, *_args, **_kwargs):
        calls.append(messages)
        payload = json.loads(messages[1]["content"])
        decisions = []
        for comparison in payload["comparisons"]:
            decisions.append(
                {
                    "comparison_id": comparison["comparison_id"],
                    "choice": "uncertain",
                    "reason": "",
                }
            )
        first_pair_id = str(payload["comparisons"][0]["comparison_id"]).removesuffix(
            "_forward"
        )
        for decision in decisions:
            if decision["comparison_id"] == f"{first_pair_id}_forward":
                decision["choice"] = "B"
                decision["reason"] = "Supported by completed reading history."
            elif decision["comparison_id"] == f"{first_pair_id}_reverse":
                decision["choice"] = "A"
                decision["reason"] = "Supported by completed reading history."
        return "pairwise", decisions

    monkeypatch.setattr(llm_reranker, "_request_rerank_payload", fake_request)
    first, first_diag = llm_reranker.rerank_with_llm_sync(
        reads,
        candidates,
        profile_id="pairwise-cache-test",
        database_path=tmp_path / "pairwise-cache.db",
        mode="ollama",
        api_url="http://localhost:11434",
        api_key="",
        model="qwen2.5:7b",
        rerank_enabled=True,
        allowed_hosts={"localhost"},
    )
    jittered = [{**candidate, "score": float(candidate["score"]) + 0.1} for candidate in candidates]
    second, second_diag = llm_reranker.rerank_with_llm_sync(
        reads,
        jittered,
        profile_id="pairwise-cache-test",
        database_path=tmp_path / "pairwise-cache.db",
        mode="ollama",
        api_url="http://localhost:11434",
        api_key="",
        model="qwen2.5:7b",
        rerank_enabled=True,
        allowed_hosts={"localhost"},
    )

    assert len(calls) == 1
    assert first_diag["mode"] == "pairwise"
    assert second_diag["cached"] is True
    assert [item["id"] for item in first] == [item["id"] for item in second]
    assert {item["id"]: item["score"] for item in second} == {
        item["id"]: item["score"] for item in jittered
    }
    assert '"score"' not in calls[0][1]["content"]
    llm_reranker.clear_llm_rerank_cache()


def test_pairwise_durable_cache_writes_only_in_background_and_replays_after_restart(
    monkeypatch, tmp_path
) -> None:
    llm_reranker.clear_llm_rerank_cache()
    monkeypatch.setattr(settings, "db", str(tmp_path / "pairwise-durable.sqlite3"))
    initialize(seed_demo=False)
    monkeypatch.setattr(settings, "llm_pairwise_enabled", True)
    monkeypatch.setattr(settings, "llm_rerank_enabled", True)
    monkeypatch.setattr(settings, "llm_rerank_allowed_hosts", "localhost")
    candidates = _candidates()
    reads = [{"title": "Enjoyed Novel", "author": "Reader Favorite", "rating": 5.0}]
    calls: list[list[dict[str, str]]] = []

    def fake_request(_url, _key, _model, _timeout, messages, *_args, **_kwargs):
        calls.append(messages)
        payload = json.loads(messages[1]["content"])
        first_pair = payload["comparisons"][0]["comparison_id"].removesuffix("_forward")
        decisions = []
        for comparison in payload["comparisons"]:
            choice = "uncertain"
            if comparison["comparison_id"] == f"{first_pair}_forward":
                choice = "B"
            elif comparison["comparison_id"] == f"{first_pair}_reverse":
                choice = "A"
            decisions.append(
                {"comparison_id": comparison["comparison_id"], "choice": choice, "reason": ""}
            )
        return "pairwise", decisions

    class ImmediateExecutor:
        @staticmethod
        def submit(callback):
            callback()

    monkeypatch.setattr(llm_reranker, "_request_rerank_payload", fake_request)
    db_path = tmp_path / "pairwise-durable.sqlite3"
    original_store = pairwise_cache.store
    attempted_stores: list[Path] = []

    def observe_store(path, *args, **kwargs):
        attempted_stores.append(Path(path))
        return False

    monkeypatch.setattr(pairwise_cache, "store", observe_store)
    direct, direct_diag = llm_reranker.rerank_with_llm_sync(
        reads,
        candidates,
        profile_id="pairwise-durable-test",
        database_path=db_path,
        mode="ollama",
        api_url="http://localhost:11434",
        api_key="",
        model="qwen2.5:7b",
        rerank_enabled=True,
        allowed_hosts={"localhost"},
    )
    assert direct_diag["applied"] is True
    assert not attempted_stores
    with sqlite3.connect(db_path) as con:
        assert con.execute("SELECT count(*) FROM llm_pairwise_cache").fetchone()[0] == 0

    monkeypatch.setattr(pairwise_cache, "store", original_store)
    monkeypatch.setattr(llm_reranker, "_BACKGROUND_RERANK_EXECUTOR", ImmediateExecutor())
    llm_reranker.clear_llm_rerank_cache("pairwise-durable-test")
    base_order, queued_diag = llm_reranker.rerank_with_llm_sync(
        reads,
        candidates,
        profile_id="pairwise-durable-test",
        database_path=db_path,
        mode="ollama",
        api_url="http://localhost:11434",
        api_key="",
        model="qwen2.5:7b",
        rerank_enabled=True,
        allowed_hosts={"localhost"},
        background_on_miss=True,
    )
    assert queued_diag["queued"] is True
    assert [item["id"] for item in base_order] == [item["id"] for item in candidates]
    with sqlite3.connect(db_path) as con:
        rows = con.execute(
            "SELECT payload_json FROM llm_pairwise_cache"
        ).fetchall()
    assert len(rows) == 1
    assert "Book " not in rows[0][0] and "Enjoyed Novel" not in rows[0][0]

    llm_reranker.clear_llm_rerank_cache("pairwise-durable-test")
    jittered = [
        {**candidate, "score": float(candidate["score"]) + 0.1}
        for candidate in candidates
    ]
    replayed, replay_diag = llm_reranker.rerank_with_llm_sync(
        reads,
        jittered,
        profile_id="pairwise-durable-test",
        database_path=db_path,
        mode="ollama",
        api_url="http://localhost:11434",
        api_key="",
        model="qwen2.5:7b",
        rerank_enabled=True,
        allowed_hosts={"localhost"},
    )
    assert replay_diag["durable_cached"] is True
    assert len(calls) == 2
    assert [item["id"] for item in replayed] != [item["id"] for item in jittered]


def test_pairwise_fails_closed_outside_allowlisted_local_ollama(monkeypatch) -> None:
    monkeypatch.setattr(settings, "llm_pairwise_enabled", True)
    monkeypatch.setattr(settings, "llm_rerank_enabled", True)
    candidates = _candidates()
    reads = [{"title": "Enjoyed Novel", "author": "Reader Favorite", "rating": 5.0}]
    monkeypatch.setattr(
        llm_reranker,
        "_request_rerank_payload",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("network must not run")),
    )

    unchanged, diag = llm_reranker.rerank_with_llm_sync(
        reads,
        candidates,
        mode="cloud",
        api_url="https://api.openai.com/v1/chat/completions",
        api_key="configured-cloud-key",
        model="gpt-4o-mini",
        rerank_enabled=True,
    )

    assert diag["reason"] == "pairwise_requires_ollama"
    assert [item["id"] for item in unchanged] == [item["id"] for item in candidates]

    assert llm_reranker._pairwise_config_error(
        mode="ollama",
        api_url="http://localhost:11434",
        api_key="",
        model="qwen-cloud",
        rerank_enabled=True,
        allowed_hosts={"localhost"},
    ) == "pairwise_cloud_model_blocked"
    assert llm_reranker._pairwise_config_error(
        mode="ollama",
        api_url="http://localhost:11434",
        api_key="unexpected-key",
        model="qwen2.5:7b",
        rerank_enabled=True,
        allowed_hosts={"localhost"},
    ) == "pairwise_api_key_not_allowed"

    unchanged, local_diag = llm_reranker.rerank_with_llm_sync(
        reads,
        candidates,
        mode="ollama",
        api_url="http://localhost:11434",
        api_key="",
        model="qwen2.5:7b",
        rerank_enabled=True,
        allowed_hosts=set(),
    )
    assert local_diag["reason"] == "pairwise_requires_allowlisted_local_endpoint"
    assert [item["id"] for item in unchanged] == [item["id"] for item in candidates]
