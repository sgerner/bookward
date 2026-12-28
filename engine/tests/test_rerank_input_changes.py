"""Regressions for reader changes between rerank input capture and use."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from afterword_engine import llm_reranker, main, profiles
from afterword_engine.config import settings
from afterword_engine.database import connect, initialize, row, transaction
from afterword_engine.tenancy import profile_scope


@pytest.fixture
def rerank_library(monkeypatch):
    llm_reranker.clear_llm_rerank_state(clear_all=True)
    monkeypatch.setattr(settings, "llm_rerank_enabled", True)
    monkeypatch.setattr(settings, "llm_rerank_mode", "ollama")
    monkeypatch.setattr(settings, "llm_rerank_api_url", "http://localhost:11434")
    monkeypatch.setattr(settings, "llm_rerank_api_key", "")
    monkeypatch.setattr(settings, "llm_rerank_model", "test-model")
    monkeypatch.setattr(settings, "llm_rerank_allowed_hosts", "localhost")
    monkeypatch.setattr(settings, "llm_rerank_top_k", 12)
    monkeypatch.setattr(settings, "impression_fatigue_enabled", False)
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)

    profiles.initialize_auth()
    owner = profiles.create_first_admin("reader", "reader-password-with-enough-length")
    token, _ = profiles.create_session(owner["id"])
    with profile_scope("legacy"):
        initialize(seed_demo=False)
        with transaction() as con:
            read_id = int(con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) "
                "VALUES('Hyperion','Dan Simmons',5,'2026-10-01','test')"
            ).lastrowid)
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) "
                "VALUES('Dune','Frank Herbert',4,'2026-09-01','test')"
            )
            source_id = int(con.execute("SELECT id FROM sources LIMIT 1").fetchone()[0])
            con.execute("UPDATE sources SET enabled=1 WHERE id=?", (source_id,))
            candidate_ids = []
            for index in range(24):
                cid = int(con.execute(
                    "INSERT INTO candidates(title,author,score,status,source_id,normalized_key,genres,explanation) "
                    "VALUES(?,?,?,'recommended',?,?,?,?)",
                    (f"Chronicle {index:02d} Atlas", f"Author {index:02d}",
                     round(90.0 - 0.08 * index, 2), source_id,
                     f"rerank-input-{index}", json.dumps(["Science Fiction"]), "[]"),
                ).lastrowid)
                candidate_ids.append(cid)
                con.execute(
                    "INSERT OR REPLACE INTO candidate_quality(candidate_id,quality_status,quality_score) "
                    "VALUES(?,'accepted',0.9)", (cid,),
                )

    # Execute submitted refreshes deterministically; no socket or provider is used.
    class InlineExecutor:
        def submit(self, work):
            work()
            return None

    monkeypatch.setattr(llm_reranker, "_BACKGROUND_RERANK_EXECUTOR", InlineExecutor())
    with TestClient(main.app, headers={"x-bookward-session": token}) as client:
        yield client, read_id, candidate_ids
    llm_reranker.clear_llm_rerank_state(clear_all=True)


def _fake_provider(calls):
    def request(_url, _key, _model, _timeout, messages, *_args, **_kwargs):
        payload = json.loads(messages[1]["content"])
        calls.append(payload)
        if "comparisons" not in payload:
            candidates = payload["candidates"]
            return "adjustments", [{
                "id": candidates[1]["id"], "delta": 1.0, "reason": "Profile match",
            }]
        decisions = []
        for pair in payload["comparisons"]:
            a_title, b_title = pair["A"]["title"], pair["B"]["title"]
            if {a_title, b_title} == {"Chronicle 07 Atlas", "Chronicle 08 Atlas"}:
                choice = "A" if a_title == "Chronicle 08 Atlas" else "B"
                reason = "Profile match"
            else:
                choice, reason = "uncertain", ""
            decisions.append({"comparison_id": pair["comparison_id"], "choice": choice, "reason": reason})
        return "pairwise", decisions
    return request


@pytest.mark.parametrize("pairwise", [False, True], ids=["listwise", "pairwise"])
@pytest.mark.parametrize("change", ["exclude", "undo"])
def test_rerank_snapshot_change_before_submit_never_sends_stale_evidence(
    rerank_library, monkeypatch, pairwise, change,
):
    client, read_id, candidate_ids = rerank_library
    monkeypatch.setattr(settings, "llm_pairwise_enabled", pairwise)
    calls = []
    monkeypatch.setattr(llm_reranker, "_request_rerank_payload", _fake_provider(calls))

    decision_id = None
    if change == "undo":
        response = client.post(
            f"/api/recommendations/{candidate_ids[-1]}/feedback", json={"action": "reject"}
        )
        assert response.status_code == 200
        decision_id = response.json()["decision_id"]

    with profile_scope("legacy"):
        with connect() as con:
            prepared = main._prepare_tracked_recommendations(
                connection=con, status="recommended", limit=8, session_id="test-session"
            )
        assert prepared["llm_needs_network"]
        assert any(item["title"] == "Hyperion" for item in prepared["read_rows"])
        if change == "undo":
            assert any(item.get("event_type") == "reject" for item in prepared["llm_events"])

        if change == "exclude":
            response = client.put(
                f"/api/reading-history/{read_id}", json={"exclude_from_recommendations": True}
            )
        else:
            response = client.post(
                f"/api/recommendations/{candidate_ids[-1]}/undo", json={"decision_id": decision_id}
            )
        assert response.status_code == 200
        main._complete_tracked_recommendations(prepared)

    assert calls == [], "A refresh sent the prompt captured before the reader changed it"


@pytest.mark.parametrize("change", [
    "exclude", "add", "mark_read", "fill_identity", "save", "reject", "maybe_later",
    "saved_import", "saved_read", "saved_low_rating", "save_after_undo",
])
def test_pairwise_seed_continuity_after_reader_change(rerank_library, monkeypatch, change):
    client, read_id, candidate_ids = rerank_library
    monkeypatch.setattr(settings, "llm_pairwise_enabled", True)
    calls = []
    monkeypatch.setattr(llm_reranker, "_request_rerank_payload", _fake_provider(calls))

    if change.startswith("saved_") or change == "save_after_undo":
        saved = client.post(
            f"/api/recommendations/{candidate_ids[-1]}/feedback", json={"action": "save"}
        )
        assert saved.status_code == 200
        if change == "save_after_undo":
            undone = client.post(
                f"/api/recommendations/{candidate_ids[-1]}/undo",
                json={"decision_id": saved.json()["decision_id"]},
            )
            assert undone.status_code == 200
    cold = client.get("/api/recommendations", params={"status": "recommended", "limit": 8})
    assert cold.status_code == 200
    assert len(calls) == 1
    warm = client.get("/api/recommendations", params={"status": "recommended", "limit": 8})
    assert warm.status_code == 200
    seed = warm.headers["X-Bookward-Recommendation-Run"]
    assert candidate_ids[8] in [item["id"] for item in warm.json()]
    assert candidate_ids[7] not in [item["id"] for item in warm.json()]

    if change == "exclude":
        excluded = client.put(
            f"/api/reading-history/{read_id}", json={"exclude_from_recommendations": True}
        )
        assert excluded.status_code == 200
    elif change == "saved_import":
        with profile_scope("legacy"), transaction() as con:
            main._record_librarr_import_in_connection(con, candidate_ids[-1])
        llm_reranker.clear_llm_rerank_cache("legacy")
    elif change in {"mark_read", "saved_read", "saved_low_rating"}:
        marked = client.post(
            f"/api/recommendations/{candidate_ids[-1]}/read",
            json={"rating": 1 if change == "saved_low_rating" else 4},
        )
        assert marked.status_code == 200
        with profile_scope("legacy"):
            assert row(
                "SELECT id FROM recommendation_events WHERE event_type='read' AND candidate_id=?",
                (candidate_ids[-1],),
            )
    elif change == "fill_identity":
        with profile_scope("legacy"), transaction() as con:
            # An ISBN change first resets work identity. A later lookup fills it.
            con.execute("UPDATE reads SET isbn='9780553283686' WHERE id=?", (read_id,))
            con.execute("UPDATE reads SET openlibrary_work_id='OL123W' WHERE id=?", (read_id,))
        llm_reranker.clear_llm_rerank_cache("legacy")
    elif change in {"save", "reject", "maybe_later", "save_after_undo"}:
        payload = {"action": "save" if change == "save_after_undo" else change}
        if change == "maybe_later":
            payload["defer_until"] = "2199-01-01"
        saved = client.post(
            f"/api/recommendations/{candidate_ids[-1]}/feedback", json=payload
        )
        assert saved.status_code == 200
    else:
        # Existing pagination behavior keeps a pinned ordering when a reader
        # adds a new book without withdrawing prior evidence.
        with profile_scope("legacy"), transaction() as con:
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) "
                "VALUES('New Read','New Author',5,'2026-10-02','test')"
            )
        llm_reranker.clear_llm_rerank_cache("legacy")
    page2 = client.get(
        "/api/recommendations",
        params={"status": "recommended", "limit": 8, "offset": 8, "seed_run_id": seed},
    )
    assert page2.status_code == 200
    with profile_scope("legacy"):
        record = row("SELECT metadata FROM recommendation_runs WHERE id=?", (
            page2.headers["X-Bookward-Recommendation-Run"],
        ))
    state = json.loads(record["metadata"])["interaction_learning"].get("llm_rerank", {})
    if change in {"exclude", "saved_low_rating"}:
        assert not state.get("applied"), f"{change} left superseded evidence in use"
    else:
        assert state.get("applied"), f"{change} unexpectedly broke pinned pagination"


@pytest.mark.parametrize("pairwise", [False, True], ids=["listwise", "pairwise"])
def test_rerank_drops_response_after_exclusion_during_provider_call(
    rerank_library, monkeypatch, pairwise,
):
    client, read_id, _candidate_ids = rerank_library
    monkeypatch.setattr(settings, "llm_pairwise_enabled", pairwise)
    calls = []
    fake_response = _fake_provider(calls)

    def exclude_before_response(*args, **kwargs):
        # The fake provider has already received the prompt. We cannot unsend
        # it, but its response must not become the current result or cache.
        excluded = client.put(
            f"/api/reading-history/{read_id}", json={"exclude_from_recommendations": True}
        )
        assert excluded.status_code == 200
        return fake_response(*args, **kwargs)

    monkeypatch.setattr(llm_reranker, "_request_rerank_payload", exclude_before_response)
    with profile_scope("legacy"):
        with connect() as con:
            prepared = main._prepare_tracked_recommendations(
                connection=con, status="recommended", limit=8, session_id="test-session"
            )
        assert prepared["llm_needs_network"]
        candidates = [
            dict(item) for item in prepared["ranked"] if item.get("status") == "recommended"
        ]
        cfg = prepared["llm_cfg"]
        result, diagnostics = llm_reranker.rerank_with_llm_sync(
            prepared["read_rows"], candidates,
            interaction_events=prepared["llm_events"],
            profile_id=prepared["llm_profile_id"],
            database_path=prepared["llm_database_path"],
            api_url=cfg["api_url"], api_key=cfg["api_key"], model=cfg["model"],
            rerank_enabled=cfg["enabled"], mode=cfg["mode"],
            background_on_miss=False,
        )

    assert len(calls) == 1
    assert any(item["title"] == "Hyperion" for item in calls[0]["rated_reads_liked"])
    assert not diagnostics.get("applied"), "A result based on an excluded read was applied"
    assert [item["id"] for item in result] == [item["id"] for item in candidates]
    assert [item["score"] for item in result] == [item["score"] for item in candidates]


@pytest.mark.parametrize("pairwise", [False, True], ids=["listwise", "pairwise"])
def test_rerank_reads_generation_when_queued_worker_starts(rerank_library, monkeypatch, pairwise):
    client, read_id, _ = rerank_library
    monkeypatch.setattr(settings, "llm_pairwise_enabled", pairwise)
    calls, waiting = [], []
    monkeypatch.setattr(llm_reranker, "_request_rerank_payload", _fake_provider(calls))

    class DeferredExecutor:
        def submit(self, work):
            waiting.append(work)

    monkeypatch.setattr(llm_reranker, "_BACKGROUND_RERANK_EXECUTOR", DeferredExecutor())
    params = {"status": "recommended", "limit": 8}
    assert client.get("/api/recommendations", params=params).status_code == 200
    assert len(waiting) == 1
    # Another process would not signal this worker's in-memory cancellation event.
    with profile_scope("legacy"), transaction() as con:
        con.execute("UPDATE reads SET rating=1 WHERE id=?", (read_id,))
    waiting.pop()()
    assert calls == []

    # Suppressing the obsolete request does not trip the circuit breaker.
    assert client.get("/api/recommendations", params=params).status_code == 200
    assert len(waiting) == 1
    waiting.pop()()
    assert len(calls) == 1
    assert any(r["title"] == "Hyperion" for r in calls[0]["rated_reads_disliked"])


@pytest.mark.parametrize("pairwise", [False, True], ids=["listwise", "pairwise"])
def test_prepared_cache_hit_cannot_survive_deletion(rerank_library, monkeypatch, pairwise):
    client, read_id, _ = rerank_library
    monkeypatch.setattr(settings, "llm_pairwise_enabled", pairwise)
    calls = []
    monkeypatch.setattr(llm_reranker, "_request_rerank_payload", _fake_provider(calls))
    params = {"status": "recommended", "limit": 8}
    assert client.get("/api/recommendations", params=params).status_code == 200
    with profile_scope("legacy"):
        with connect() as con:
            prepared = main._prepare_tracked_recommendations(
                connection=con, status="recommended", limit=8, session_id="test-session"
            )
        assert prepared["cached_llm_result"][1]["applied"]
        with transaction() as con:
            con.execute("DELETE FROM reads WHERE id=?", (read_id,))
        main._complete_tracked_recommendations(prepared)
        assert prepared["learning_metadata"]["llm_rerank"] == {
            "applied": False, "reason": "stale_rerank_inputs",
        }
    assert len(calls) == 1


def test_rerank_fence_tracks_evidence_changes_transactionally(rerank_library):
    from afterword_engine import pairwise_cache

    _, read_id, candidate_ids = rerank_library
    with profile_scope("legacy"), connect() as con:
        start = pairwise_cache.read_generation(con)
        assert start is not None
        con.execute("UPDATE reads SET rating=rating,review='unshared' WHERE id=?", (read_id,))
        con.execute(
            "INSERT INTO recommendation_events(event_key,candidate_id,event_type,source) "
            "VALUES('not-a-decision',?,'impression','test')", (candidate_ids[0],),
        )
        assert pairwise_cache.read_generation(con) == start
        con.execute("UPDATE reads SET rating=NULL WHERE id=?", (read_id,))
        assert pairwise_cache.read_generation(con) > start
        con.rollback()
        assert pairwise_cache.read_generation(con) == start
        decision_id = con.execute(
            "INSERT INTO recommendation_events(event_key,candidate_id,event_type,source) "
            "VALUES('test-acquire',?,'librarr_import','test')", (candidate_ids[0],),
        ).lastrowid
        after_import = pairwise_cache.read_generation(con)
        assert after_import == start
        con.execute("UPDATE recommendation_events SET event_type='restore' WHERE id=?", (decision_id,))
        after_restore = pairwise_cache.read_generation(con)
        assert after_restore > after_import
        con.execute("DELETE FROM recommendation_events WHERE id=?", (decision_id,))
        assert pairwise_cache.read_generation(con) > after_restore
