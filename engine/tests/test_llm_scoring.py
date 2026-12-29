import asyncio
import hashlib
import json
import logging

import anthropic
import httpx2
import numpy as np
import pytest

from afterword_engine import jobs, llm_scoring, profiles
from afterword_engine.config import settings
from afterword_engine.database import JobClaimError, connect, initialize, rows, transaction, upsert_settings
from afterword_engine.main import handle_job
from afterword_engine.profiles import auth_connect, initialize_auth
from afterword_engine.ranking import is_caveat_explanation, rank_candidates
from afterword_engine.scoring import score_all
from afterword_engine.scoring_evidence import (
    load_scoring_batch,
    verify_scoring_batch_replay,
)
from afterword_engine.tenancy import profile_scope

MODEL = "claude-sonnet-5-6"


class FlatEmbedder:
    name = "local"
    model = "flat"

    async def embed(self, texts):
        return np.ones((len(texts), 4), dtype=np.float32)


@pytest.fixture()
def library(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "llm.db"))
    monkeypatch.setattr(settings, "anthropic_api_key", "test-value")
    monkeypatch.setattr(settings, "llm_scoring_model", MODEL)
    monkeypatch.setattr(settings, "llm_scoring_monthly_budget_usd", 10.0)
    initialize()
    initialize_auth()
    with transaction() as con:
        con.execute("DELETE FROM candidates")
        source_id = con.execute(
            "SELECT id FROM sources WHERE url='builtin://upcoming'"
        ).fetchone()[0]
        for index in range(25):
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) VALUES(?,?,?,?,'test')",
                (f"Read {index}", f"Writer {index}", 1 + index % 5, f"2025-01-{index + 1:02d}"),
            )
        for name in ("Alpha", "Beta", "Gamma"):
            cursor = con.execute(
                "INSERT INTO candidates(title,author,description,genres,status,normalized_key,source_id) "
                "VALUES(?,?,?,?,'recommended',?,?)",
                (name, f"{name} Author", "A description.", '["Fiction"]', name, source_id),
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.85 "
                "WHERE candidate_id=?",
                (cursor.lastrowid,),
            )
    return {row["title"]: row["id"] for row in rows("SELECT id,title FROM candidates")}


def api(requests, ratings, *, status=200, stop_reason="end_turn", save=50, on_request=None):
    def respond(request):
        requests.append(json.loads(request.content))
        if on_request is not None:
            on_request(len(requests))
        # A list gives one status or exception per request; None drops the connection.
        code = status[len(requests) - 1] if isinstance(status, list) else status
        if code is None:
            raise httpx2.ConnectError("dropped")
        if isinstance(code, BaseException):
            raise code
        if isinstance(code, type) and issubclass(code, BaseException):
            raise code("dropped")
        if code != 200:
            return httpx2.Response(
                code, json={"type": "error", "error": {"type": "x", "message": "x"}}
            )
        text = json.dumps({"ratings": [{"n": n, "rating": r, "save": save} for n, r in ratings]})
        return httpx2.Response(
            200,
            json={
                "id": "msg_1", "type": "message", "role": "assistant", "model": MODEL,
                "stop_reason": stop_reason, "stop_sequence": None,
                "content": [{"type": "text", "text": text}],
                "usage": {
                    "input_tokens": 1000, "output_tokens": 1000,
                    "cache_creation_input_tokens": 1000, "cache_read_input_tokens": 1000,
                },
            },
        )

    return anthropic.AsyncAnthropic(
        api_key="test-value",
        max_retries=0,
        http_client=anthropic.DefaultAsyncHttpxClient(
            transport=httpx2.MockTransport(respond)
        ),
    )


def spent():
    with auth_connect() as con:
        row = con.execute("SELECT SUM(usd) FROM llm_spend").fetchone()
    return row[0] or 0.0


def refresh(client):
    return asyncio.run(llm_scoring.refresh_llm_scores(client))


def test_predictions_are_saved_once_and_history_is_the_cached_prefix(library, monkeypatch):
    monkeypatch.setattr(settings, "llm_taste_enabled", False, raising=False)
    requests = []
    result = refresh(api(requests, [(1, 4.5), (2, 3.0), (3, 9.0), (7, 4.0)]))

    # Out-of-range ratings and unknown numbers are dropped.
    assert result["scored"] == 2
    assert result["score_job_id"]
    history, books = requests[0]["messages"][0]["content"]
    assert history["cache_control"] == {"type": "ephemeral"}
    assert "1 | Read 0 | Writer 0\n2 | Read 1 | Writer 1" in history["text"]
    assert "cache_control" not in books
    assert requests[0]["system"] == llm_scoring.INSTRUCTIONS
    assert {row["model"] for row in rows("SELECT model FROM predicted_ratings")} == {MODEL}
    assert "temperature" not in requests[0]
    assert spent() == pytest.approx(0.002 + 0.0025 + 0.0001 + 0.010)

    # The book without a usable prediction is not paid for again right away.
    assert refresh(api(requests, []))["skipped"] == "nothing_to_score"
    assert llm_scoring.queue_llm_scoring_if_needed() is None
    assert len(requests) == 1

    # A week later only that book is retried, behind the same cached prefix.
    with transaction() as con:
        con.execute("UPDATE predicted_ratings SET scored_at=datetime('now','-8 days')")
    refresh(api(requests, [(1, 3.5)]))
    assert requests[1]["messages"][0]["content"][0] == history
    assert "2 | " not in requests[1]["messages"][0]["content"][1]["text"]


def test_taste_mode_uses_bounded_context_and_separate_cache_policy(library, monkeypatch):
    monkeypatch.setattr(settings, "llm_taste_enabled", True, raising=False)
    monkeypatch.setattr(llm_scoring, "BATCH_SIZE", 1)
    requests = []

    result = refresh(api(requests, [(1, 4.5)]))

    assert result["scored"] == 3
    assert len(requests) == 3
    assert requests[0]["model"] == MODEL  # The provider setting remains the configured model.
    assert requests[0]["max_tokens"] < llm_scoring.MAX_OUTPUT_TOKENS
    profile, books = requests[0]["messages"][0]["content"]
    assert profile["cache_control"] == {"type": "ephemeral"}
    assert "LOCAL READER TASTE PROFILE" in profile["text"]
    assert "PERSONAL_NOTES" not in profile["text"]
    assert "Read 20" not in profile["text"] + books["text"]
    assert "BOOKS TO PREDICT" in books["text"]
    assert all(
        request["messages"][0]["content"][0] == profile
        for request in requests
    )
    assert {
        row["model"] for row in rows("SELECT model FROM predicted_ratings")
    } == {f"{MODEL}:{llm_scoring.TASTE_POLICY_VERSION}"}

    # Returning to the legacy policy cannot serve taste-policy predictions.
    monkeypatch.setattr(settings, "llm_taste_enabled", False, raising=False)
    candidates = [{"id": library["Alpha"]}]
    llm_scoring.attach_llm_scores(candidates)
    assert "llm_adjustment" not in candidates[0]
    assert {book["title"] for book in llm_scoring._load_work(MODEL)[2]} == {
        "Alpha",
        "Beta",
        "Gamma",
    }

    monkeypatch.setattr(settings, "llm_taste_enabled", True, raising=False)
    assert llm_scoring._load_work(MODEL)[2] == []


def test_taste_mode_reserves_its_dynamic_maximum_before_any_request(library, monkeypatch):
    monkeypatch.setattr(settings, "llm_taste_enabled", True, raising=False)
    monkeypatch.setattr(settings, "llm_scoring_monthly_budget_usd", 0.00001)
    requests = []

    result = refresh(api(requests, [(1, 4.0)]))

    assert result["skipped"] == "monthly_budget_reached"
    assert requests == []
    assert spent() == 0.0


def test_maximum_cost_uses_the_adaptive_output_ceiling():
    low = {"model": MODEL, "max_tokens": 300, "system": "compact"}
    high = {"model": MODEL, "max_tokens": llm_scoring.MAX_OUTPUT_TOKENS, "system": "compact"}

    assert llm_scoring._maximum_cost(low) < llm_scoring._maximum_cost(high)


@pytest.mark.parametrize("model, cache_write, cache_read", [(MODEL, 2.5, 0.1), ("claude-opus-5-6", 5.0, 0.2)])
def test_shared_budget_accounts_for_ephemeral_cache_and_dense_input(model, cache_write, cache_read):
    from types import SimpleNamespace

    usage = SimpleNamespace(input_tokens=0, output_tokens=0,
                            cache_creation_input_tokens=1_000_000, cache_read_input_tokens=0)
    assert llm_scoring.usage_cost(model, usage) == pytest.approx(cache_write)
    usage.cache_creation_input_tokens = 0
    usage.cache_read_input_tokens = 1_000_000
    assert llm_scoring.usage_cost(model, usage) == pytest.approx(cache_read)

    text = "星空🌌@#~" * 2_000
    request = {"model": model, "system": text, "max_tokens": 4096}
    usage.cache_read_input_tokens = 0
    usage.cache_creation_input_tokens = len(text.encode("utf-8"))
    usage.output_tokens = request["max_tokens"]
    assert llm_scoring._maximum_cost(request) >= llm_scoring.usage_cost(model, usage)


def test_a_few_new_books_wait_but_a_large_group_does_not(library, monkeypatch):
    refresh(api([], [(1, 4.5), (2, 3.0), (3, 2.0)]))
    with transaction() as con:
        con.execute(
            "INSERT INTO candidates(title,author,status,normalized_key) "
            "VALUES('Delta','Delta Author','recommended','delta')"
        )
    assert llm_scoring.queue_llm_scoring_if_needed() is None
    monkeypatch.setattr(llm_scoring, "MIN_PENDING_BOOKS", 1)
    assert llm_scoring.queue_llm_scoring_if_needed()


def test_only_unchanged_books_receive_predictions_when_catalog_changes_in_flight(library):
    def correct_books(_):
        with transaction() as con:
            con.execute("UPDATE candidates SET author='Actual Author' WHERE title='Alpha'")
            con.execute("UPDATE candidates SET title='Different Book' WHERE title='Beta'")

    result = refresh(api([], [(1, 5.0), (2, 2.0), (3, 4.0)], on_request=correct_books))
    assert result["scored"] == 1
    assert result["score_job_id"]
    assert [r["candidate_id"] for r in rows("SELECT candidate_id FROM predicted_ratings")] == [library["Gamma"]]
    assert spent() > 0  # The provider still processed the batch.


def test_reused_ids_do_not_keep_or_receive_another_books_predictions(library):
    def replace_all(_):
        with transaction() as con:
            con.execute("DELETE FROM candidates")
            con.executemany(
                "INSERT INTO candidates(id,title,author,status,normalized_key) "
                "VALUES(?,?,'Another Writer','recommended',?)",
                [(i, f"Replacement {i}", str(i)) for i in library.values()],
            )

    result = refresh(api([], [(1, 5.0), (2, 1.0)], on_request=replace_all))
    assert result["scored"] == 0
    assert "score_job_id" not in result
    assert not rows("SELECT 1 FROM predicted_ratings")
    assert not rows("SELECT 1 FROM jobs WHERE kind='score'")
    assert spent() > 0


def test_catalog_identity_change_retires_prediction_but_metadata_and_case_edits_keep_it(library):
    refresh(api([], [(1, 5.0), (2, 2.0), (3, 4.0)]))
    with transaction() as con:
        con.execute("UPDATE candidates SET title='Corrected Title' WHERE title='Alpha'")
        con.execute("UPDATE candidates SET author='Different Author' WHERE title='Beta'")
        con.execute("UPDATE candidates SET title=' GAMMA ', author='Gamma author', description='New summary' "
                    "WHERE title='Gamma'")
    assert [r["candidate_id"] for r in rows("SELECT candidate_id FROM predicted_ratings")] == [library["Gamma"]]
    assert llm_scoring.queue_llm_scoring_if_needed() is None  # Keep the normal small-batch throttle.


def test_a_failed_refresh_keeps_the_earlier_prediction(library, monkeypatch):
    refresh(api([], [(1, 4.5), (2, 3.0), (3, 2.0)]))
    monkeypatch.setattr(llm_scoring, "REFRESH_AFTER_RATINGS", 0)
    monkeypatch.setattr(llm_scoring, "MIN_PENDING_BOOKS", 1)
    refresh(api([], [], stop_reason="refusal"))
    assert {
        r["predicted_rating"] for r in rows("SELECT predicted_rating FROM predicted_ratings")
    } == {4.5, 3.0, 2.0}


def test_the_client_never_retries_outside_the_ledger(library, monkeypatch):
    options = {}
    fake = api([], [(1, 4.0)])

    def client(**kwargs):
        options.update(kwargs)
        return fake

    monkeypatch.setattr(llm_scoring.anthropic, "AsyncAnthropic", client)
    refresh(None)
    assert options["max_retries"] == 0


def test_checking_a_book_uses_its_saved_prediction(library):
    from afterword_engine.scoring import score_single_book

    def check():
        return asyncio.run(
            score_single_book(
                title="Alpha", author="Alpha Author", enrich=False, embedder=FlatEmbedder()
            )
        )["score"]

    before = check()
    with transaction() as con:
        con.executemany(
            "INSERT INTO predicted_ratings(candidate_id,predicted_rating,model,history_size) "
            "VALUES(?,?,?,25)",
            [(library["Alpha"], 2.5, MODEL), (library["Beta"], 3.5, MODEL)],
        )
    assert check() == pytest.approx(before - 10, abs=0.11)


def test_predictions_refresh_after_enough_new_ratings(library, monkeypatch):
    refresh(api([], [(1, 4.5), (2, 3.0), (3, 2.0)]))
    monkeypatch.setattr(llm_scoring, "REFRESH_AFTER_RATINGS", 2)
    monkeypatch.setattr(llm_scoring, "MIN_PENDING_BOOKS", 1)
    assert llm_scoring.queue_llm_scoring_if_needed() is None
    with transaction() as con:
        con.execute("DELETE FROM reads WHERE title IN ('Read 1','Read 2')")
    assert llm_scoring.queue_llm_scoring_if_needed()


def test_budget_stops_requests_before_they_are_sent(library, monkeypatch):
    monkeypatch.setattr(settings, "llm_scoring_monthly_budget_usd", 0.01)
    requests = []
    assert refresh(api(requests, [(1, 4.0)]))["skipped"] == "monthly_budget_reached"
    assert requests == []
    assert spent() == 0


def test_budget_reservation_is_cumulative(library):
    assert llm_scoring.reserve_spend("2026-12", 6.0)
    assert not llm_scoring.reserve_spend("2026-12", 6.0)
    assert llm_scoring.reserve_spend("2027-01", 6.0)
    llm_scoring.adjust_spend("2026-12", -5.0)
    assert llm_scoring.reserve_spend("2026-12", 6.0)


def run_job(monkeypatch, client):
    """Run one queued scoring job through the worker and return its final row."""
    monkeypatch.setattr(llm_scoring.anthropic, "AsyncAnthropic", lambda **_: client)
    job_id = jobs.enqueue_job(llm_scoring.JOB_KIND)

    async def run():
        stop = asyncio.Event()
        worker = asyncio.create_task(jobs.worker_loop(handle_job, stop, max_concurrency=1))
        try:
            async with asyncio.timeout(10):
                while True:
                    job = rows("SELECT * FROM jobs WHERE id=?", (job_id,))[0]
                    if job["status"] in ("complete", "failed"):
                        return job
                    await asyncio.sleep(0.02)
        finally:
            stop.set()
            await worker

    return asyncio.run(run())


@pytest.mark.parametrize(
    ("status", "error", "refunded", "log_fragment"),
    [
        (529, "HTTP 529", True, "HTTP 529"),
        (
            httpx2.ConnectError,
            "connection error before request was sent",
            True,
            "reservation refunded",
        ),
        (
            httpx2.ConnectTimeout,
            "connection error before request was sent",
            True,
            "reservation refunded",
        ),
        (
            httpx2.PoolTimeout,
            "connection error before request was sent",
            True,
            "reservation refunded",
        ),
        (
            httpx2.ProxyError,
            "connection error before request was sent",
            True,
            "reservation refunded",
        ),
        (httpx2.ReadTimeout, "timeout", False, "budget reservation kept"),
        (httpx2.WriteTimeout, "timeout", False, "budget reservation kept"),
        (httpx2.ReadError, "connection error", False, "budget reservation kept"),
        (httpx2.RemoteProtocolError, "connection error", False, "budget reservation kept"),
    ],
)
def test_api_errors_fail_the_job_without_a_retry(
    library, monkeypatch, caplog, status, error, refunded, log_fragment
):
    requests = []
    with caplog.at_level(logging.WARNING, logger=llm_scoring.LOGGER.name):
        job = run_job(monkeypatch, api(requests, [], status=status))
    assert (job["status"], job["attempts"]) == ("failed", 1)
    assert error in job["error"]
    assert len(requests) == 1
    # Rejected and pre-transmission failures are refunded; post-transmission ones keep the hold.
    assert (spent() == 0) is refunded
    assert any(log_fragment in record.getMessage() for record in caplog.records)


@pytest.mark.parametrize(
    ("error_factory", "expected_error"),
    [
        (
            lambda req: anthropic.APIConnectionError(request=req),
            "connection error",
        ),
        (
            lambda req: anthropic.APITimeoutError(request=req),
            "timeout",
        ),
    ],
)
def test_unknown_cause_connection_errors_keep_reservation(
    library, caplog, error_factory, expected_error
):
    req = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")

    class UnknownCauseClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        class messages:
            @staticmethod
            async def create(**_kwargs):
                raise error_factory(req)

    with caplog.at_level(logging.WARNING, logger=llm_scoring.LOGGER.name):
        with pytest.raises(RuntimeError, match=expected_error):
            refresh(UnknownCauseClient())
    assert spent() > 0
    assert any("budget reservation kept" in record.getMessage() for record in caplog.records)


def test_cancelled_in_flight_request_keeps_reservation(library):
    class CancellingClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        class messages:
            @staticmethod
            async def create(**_kwargs):
                raise asyncio.CancelledError()

    with pytest.raises(asyncio.CancelledError):
        refresh(CancellingClient())
    assert spent() > 0


@pytest.mark.parametrize("exc_cls", [httpx2.ConnectError, httpx2.ConnectTimeout])
def test_repeated_pre_transmission_errors_do_not_exhaust_budget_for_other_profiles(
    library, monkeypatch, exc_cls
):
    monkeypatch.setattr(settings, "llm_scoring_monthly_budget_usd", 0.50)

    other_account = profiles.create_account("second-reader", "password-for-second-reader")
    other_profile_id = other_account["profile_id"]
    with profile_scope(other_profile_id):
        initialize()
        with transaction() as con:
            con.execute("DELETE FROM candidates")
            source_id = con.execute(
                "SELECT id FROM sources WHERE url='builtin://upcoming'"
            ).fetchone()[0]
            for index in range(25):
                con.execute(
                    "INSERT INTO reads(title,author,rating,read_at,source) VALUES(?,?,?,?,'test')",
                    (
                        f"Other Read {index}",
                        f"Other Writer {index}",
                        1 + index % 5,
                        f"2025-02-{index + 1:02d}",
                    ),
                )
            for name in ("Delta", "Epsilon", "Zeta"):
                cursor = con.execute(
                    "INSERT INTO candidates(title,author,description,genres,status,normalized_key,source_id) "
                    "VALUES(?,?,?,?,'recommended',?,?)",
                    (name, f"{name} Author", "A description.", '["Fiction"]', name, source_id),
                )
                con.execute(
                    "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.85 "
                    "WHERE candidate_id=?",
                    (cursor.lastrowid,),
                )

    for _ in range(3):
        with pytest.raises(RuntimeError, match="connection error before request was sent"):
            refresh(api([], [], status=exc_cls))
    assert spent() == 0.0

    with profile_scope(other_profile_id):
        requests = []
        result = refresh(api(requests, [(1, 4.5), (2, 3.5), (3, 2.5)]))
        assert result["scored"] == 3
        assert len(requests) == 1
        assert len(rows("SELECT 1 FROM predicted_ratings")) == 3
    assert spent() > 0


def test_refresh_stops_between_batches_when_worker_stop_requested(library, monkeypatch):
    monkeypatch.setattr(llm_scoring, "BATCH_SIZE", 1)
    requests = []
    reserve_calls = 0
    real_reserve_spend = llm_scoring.reserve_spend

    def counting_reserve(month, amount):
        nonlocal reserve_calls
        reserve_calls += 1
        return real_reserve_spend(month, amount)

    monkeypatch.setattr(llm_scoring, "reserve_spend", counting_reserve)

    async def run():
        stop = asyncio.Event()
        client = api(
            requests,
            [(1, 4.5)],
            on_request=lambda count: stop.set() if count == 1 else None,
        )
        monkeypatch.setattr(llm_scoring.anthropic, "AsyncAnthropic", lambda **_: client)
        job_id = jobs.enqueue_job(llm_scoring.JOB_KIND)
        worker = asyncio.create_task(jobs.worker_loop(handle_job, stop, max_concurrency=1))
        async with asyncio.timeout(10):
            await worker
        return rows("SELECT * FROM jobs WHERE id=?", (job_id,))[0]

    job = asyncio.run(run())
    assert job["status"] == "complete"
    payload = json.loads(job["result"])
    assert payload["stopped"] is True
    assert payload["scored"] == 1
    assert payload["score_job_id"]
    assert len(requests) == 1
    assert reserve_calls == 1
    assert len(rows("SELECT 1 FROM predicted_ratings")) == 1
    assert rows("SELECT 1 FROM jobs WHERE kind='score' AND status='queued'")


def test_refresh_stops_before_first_batch_when_already_stopped(library, monkeypatch):
    monkeypatch.setattr(llm_scoring, "current_job_stop_requested", lambda: True)
    requests = []
    result = refresh(api(requests, [(1, 4.5)]))
    assert result == {"scored": 0, "usd": 0.0, "stopped": True}
    assert requests == []
    assert spent() == 0.0


def test_a_later_batch_failure_keeps_the_earlier_batch(library, monkeypatch):
    monkeypatch.setattr(llm_scoring, "BATCH_SIZE", 2)
    with pytest.raises(RuntimeError, match="HTTP 401"):
        refresh(api([], [(1, 4.5), (2, 3.0)], status=[200, 401]))
    assert len(rows("SELECT 1 FROM predicted_ratings")) == 2
    assert rows("SELECT 1 FROM jobs WHERE kind='score' AND status='queued'")
    assert spent() == pytest.approx(0.002 + 0.0025 + 0.0001 + 0.010)


@pytest.mark.parametrize("taste", [False, True])
def test_later_batch_reloads_history_and_checks_candidates(library, monkeypatch, taste):
    monkeypatch.setattr(settings, "llm_taste_enabled", taste)
    monkeypatch.setattr(llm_scoring, "BATCH_SIZE", 1)
    with transaction() as con:
        con.execute("INSERT INTO candidates(title,author,status,normalized_key) "
                    "VALUES('Delta','Delta Author','recommended','delta')")

    def change(count):
        if count != 1:
            return
        with transaction() as con:
            con.execute("DELETE FROM reads WHERE title='Read 0'")
            con.execute("UPDATE reads SET exclude_from_recommendations=1 WHERE title='Read 1'")
            con.execute("UPDATE reads SET rating=1 WHERE title='Read 2'")
            con.execute("UPDATE candidates SET title='Renamed Beta' WHERE id=?", (library['Beta'],))
            con.execute("UPDATE candidates SET status='rejected' WHERE id=?", (library['Gamma'],))
            con.execute("UPDATE candidates SET description='Updated description' WHERE title='Delta'")

    requests = []
    refresh(api(requests, [(1, 4.0)], on_request=change))
    assert len(requests) == 2
    prompt = json.dumps(requests[1])
    assert 'Read 0' not in prompt and 'Read 1 |' not in prompt
    assert 'Renamed Beta' not in prompt and 'Gamma' not in prompt
    assert 'Delta' in prompt and 'Updated description' in prompt
    if not taste:
        assert '1 | Read 2 | Writer 2' in prompt
    assert len(rows("SELECT 1 FROM predicted_ratings")) == 2


@pytest.mark.parametrize("taste", [False, True])
def test_later_batch_stops_if_rated_history_falls_below_minimum(library, monkeypatch, taste):
    monkeypatch.setattr(settings, "llm_taste_enabled", taste)
    monkeypatch.setattr(llm_scoring, "BATCH_SIZE", 1)

    def change(count):
        if count == 1:
            with transaction() as con:
                con.execute("UPDATE reads SET exclude_from_recommendations=1 WHERE id IN "
                            "(SELECT id FROM reads WHERE rating>0 AND rating<=5 "
                            "AND COALESCE(exclude_from_recommendations,0)=0 "
                            "ORDER BY id LIMIT -1 OFFSET 19)")

    requests = []
    result = refresh(api(requests, [(1, 4.0)], on_request=change))
    assert len(requests) == 1
    assert result['scored'] == 1


@pytest.mark.parametrize("taste", [False, True])
def test_later_batch_drops_decisions_when_undo_crosses_threshold(library, monkeypatch, taste):
    monkeypatch.setattr(settings, "llm_taste_enabled", taste)
    monkeypatch.setattr(llm_scoring, "BATCH_SIZE", 1)
    monkeypatch.setattr(llm_scoring, "MAX_BATCHES_PER_JOB", 3)
    decide(10, saved=True)
    decide(10, saved=False)

    def change(count):
        if count == 1:
            with transaction() as con:
                con.execute("UPDATE feedback SET undone_at=CURRENT_TIMESTAMP WHERE id=("
                            "SELECT MIN(id) FROM feedback WHERE action='reject')")

    requests = []
    refresh(api(requests, [(1, 4.0)], on_request=change))
    assert len(requests) == 3
    if not taste:
        assert 'Rejected 0' in json.dumps(requests[0])
    assert 'Rejected 0' not in json.dumps(requests[1])
    assert 'Saved 0' not in json.dumps(requests[1])
    saved = rows("SELECT candidate_id,save_chance FROM predicted_ratings ORDER BY candidate_id")
    assert saved[0]['save_chance'] == 50
    assert all(row['save_chance'] is None for row in saved[1:])


def test_later_taste_batch_rechecks_verified_topics(library, monkeypatch):
    from afterword_engine.identity import read_metadata_identity_hash

    monkeypatch.setattr(settings, "llm_taste_enabled", True)
    monkeypatch.setattr(llm_scoring, "BATCH_SIZE", 1)
    genres = '["Art history"]'
    digest = hashlib.sha256(genres.encode()).hexdigest()
    with transaction() as con:
        for index in (3, 4):
            work = f"/works/OL{index}W"
            con.execute("UPDATE reads SET openlibrary_work_id=? WHERE title=?", (work, f"Read {index}"))
            read = dict(con.execute("SELECT * FROM reads WHERE title=?", (f"Read {index}",)).fetchone())
            evidence = json.dumps({"provider": "openlibrary", "provider_id": work, "kind": "verified_work_id"})
            provenance = json.dumps({"fields": {"genres": {"value_sha256": digest, "sources": [
                {"provider": "openlibrary", "provider_id": work},
            ]}}})
            con.execute("INSERT INTO read_metadata(read_id,verified_work_id,identity_provider,"
                        "identity_provider_id,identity_evidence,metadata_provenance,identity_hash,genres) "
                        "VALUES(?,?,'openlibrary',?,?,?,?,?)",
                        (read['id'], work, work, evidence, provenance, read_metadata_identity_hash(read), genres))
            con.execute("INSERT INTO metadata_field_provenance(entity_type,entity_id,field,provider,"
                        "provider_id,confidence) VALUES('read',?,'genres','openlibrary',?,1)",
                        (read['id'], work))

    def invalidate(count):
        if count == 1:
            with transaction() as con:
                con.execute("UPDATE metadata_field_provenance SET confidence=0 WHERE field='genres'")

    requests = []
    refresh(api(requests, [(1, 4.0)], on_request=invalidate))
    assert 'Art history' in json.dumps(requests[0])
    assert 'Art history' not in json.dumps(requests[1])


def test_batch_reads_one_snapshot_without_blocking_a_writer(library, monkeypatch):
    decide(10, saved=True)
    decide(10, saved=False)
    reads, initial, planned = llm_scoring._load_work(MODEL)
    original = llm_scoring.load_history

    def concurrent_change(connection=None):
        history = original(connection)
        if connection is not None:
            with transaction() as con:
                con.execute("UPDATE feedback SET undone_at=CURRENT_TIMESTAMP WHERE action='reject'")
                con.execute("UPDATE candidates SET status='rejected' WHERE id=?", (library['Alpha'],))
        return history

    monkeypatch.setattr(llm_scoring, "load_history", concurrent_change)
    _history, decisions, books = llm_scoring._load_batch_snapshot(
        planned[:1], MODEL, False, frozenset(r["id"] for r in reads), tuple(d["feedback_id"] for d in initial),
    )
    assert len(decisions) == 20
    assert [book['id'] for book in books] == [library['Alpha']]
    assert llm_scoring.load_decisions() == []
    assert rows("SELECT status FROM candidates WHERE id=?", (library['Alpha'],))[0]['status'] == 'rejected'


def test_decision_limit_keeps_newest_in_chronological_order(library, monkeypatch):
    monkeypatch.setattr(llm_scoring, "MAX_DECISIONS", 20)
    monkeypatch.setattr(llm_scoring, "MIN_DECISIONS_PER_KIND", 1)
    decide(12, saved=True)
    decide(12, saved=False)
    assert [item['title'] for item in llm_scoring.load_decisions()] == [
        *(f'Saved {index}' for index in range(4, 12)),
        *(f'Rejected {index}' for index in range(12)),
    ]


@pytest.mark.parametrize("taste", [False, True])
def test_later_batches_keep_the_cached_prefix_for_added_reads_and_decisions(library, monkeypatch, taste):
    monkeypatch.setattr(settings, "llm_taste_enabled", taste)
    monkeypatch.setattr(llm_scoring, "BATCH_SIZE", 1)
    monkeypatch.setattr(llm_scoring, "MAX_BATCHES_PER_JOB", 3)
    # The extra save would otherwise evict one of the ten original saves.
    monkeypatch.setattr(llm_scoring, "MAX_DECISIONS", 20)
    decide(10, saved=True)
    decide(10, saved=False)
    initial_size = len(llm_scoring.load_history())

    def add(count):
        if count == 1:
            decide(1, saved=True, start=10)
            with transaction() as con:
                con.execute("INSERT INTO reads(title,author,rating,source) VALUES('Added','New Author',5,'test')")

    requests = []
    result = refresh(api(requests, [(1, 4.0)], on_request=add))
    assert result["scored"] == len(requests) == 3
    prefixes = [request["messages"][0]["content"][0] for request in requests]
    assert prefixes[0] == prefixes[1] == prefixes[2]
    assert all("feedback_id" not in json.dumps(request) for request in requests)
    assert rows("SELECT DISTINCT history_size FROM predicted_ratings") == [{"history_size": initial_size + 40}]
    assert len(llm_scoring.load_history()) == initial_size + 1
    assert llm_scoring.load_decisions()[-1]["title"] == "Saved 10"


@pytest.mark.parametrize("when", ["during_snapshot", "during_reservation"])
def test_losing_the_job_before_transmission_blocks_the_next_batch(library, monkeypatch, when):
    monkeypatch.setattr(llm_scoring, "BATCH_SIZE", 1)
    job_id = jobs.enqueue_job(llm_scoring.JOB_KIND)
    with transaction() as con:
        con.execute("UPDATE jobs SET status='running',lease_token='original' WHERE id=?", (job_id,))
    requests = []
    original_history = llm_scoring.load_history
    original_reserve = llm_scoring.reserve_spend

    def revoke():
        # Profile reset removes this job. The heartbeat has not noticed yet.
        with connect() as writer:
            writer.execute("DELETE FROM jobs WHERE id=?", (job_id,))

    def history(connection=None):
        result = original_history(connection)
        if when == "during_snapshot" and connection is not None and len(requests) == 1:
            revoke()
        return result

    def reserve(month, amount):
        ok = original_reserve(month, amount)
        if when == "during_reservation" and len(requests) == 1:
            revoke()
        return ok

    monkeypatch.setattr(llm_scoring, "load_history", history)
    monkeypatch.setattr(llm_scoring, "reserve_spend", reserve)
    with jobs.bind_job_claim(job_id, "original"), pytest.raises(JobClaimError):
        refresh(api(requests, [(1, 4.5)]))
    assert len(requests) == 1
    assert len(rows("SELECT 1 FROM predicted_ratings")) == 1
    assert spent() == pytest.approx(0.0146)


def test_stop_during_reservation_refunds_unsent_batch(library, monkeypatch):
    stopped = False
    reserve = llm_scoring.reserve_spend

    def stop_after_reserve(month, amount):
        nonlocal stopped
        allowed = reserve(month, amount)
        stopped = True
        return allowed

    monkeypatch.setattr(llm_scoring, "current_job_stop_requested", lambda: stopped)
    monkeypatch.setattr(llm_scoring, "reserve_spend", stop_after_reserve)
    requests = []
    assert refresh(api(requests, []))["stopped"] is True
    assert not requests and spent() == pytest.approx(0.0)


def test_stop_requested_during_snapshot_never_reserves_or_calls(library, monkeypatch):
    stopped = False
    original = llm_scoring._load_batch_snapshot

    def stopping(*args, **kwargs):
        nonlocal stopped
        result = original(*args, **kwargs)
        stopped = True
        return result

    monkeypatch.setattr(llm_scoring, "_load_batch_snapshot", stopping)
    monkeypatch.setattr(llm_scoring, "current_job_stop_requested", lambda: stopped)
    requests = []
    assert refresh(api(requests, [])) == {"scored": 0, "usd": 0.0, "stopped": True}
    assert not requests
    assert spent() == 0


@pytest.mark.parametrize("when", ["before_selection", "before_snapshot", "below_threshold"])
def test_claimed_retry_with_no_remaining_work_does_not_stay_scheduled(library, monkeypatch, when):
    with pytest.raises(RuntimeError, match="HTTP 429"):
        refresh(api([], [], status=429))
    with transaction() as con:
        # A claimed retry has consumed its due time but still shows the last error.
        con.execute("UPDATE settings SET value='' WHERE key=?", (llm_scoring.NEXT_RETRY_AT_SETTING_KEY,))
        if when == "before_selection":
            con.execute("DELETE FROM candidates")
    original = llm_scoring._load_batch_snapshot

    def empty(*args, **kwargs):
        with transaction() as con:
            if when == "before_snapshot":
                con.execute("UPDATE candidates SET status='rejected'")
            else:
                con.execute("UPDATE reads SET exclude_from_recommendations=1")
        return original(*args, **kwargs)

    monkeypatch.setattr(llm_scoring, "_load_batch_snapshot", empty)
    requests = []
    outcome = refresh(api(requests, []))
    assert not requests and outcome["scored"] == 0
    state = llm_scoring.safe_llm_scoring_settings()
    assert (state["last_status"], state["next_retry_at"]) == ("failed", "")
    assert "429" in state["last_error"]


def test_a_failed_job_does_not_lift_the_weekly_throttle(library, monkeypatch):
    refresh(api([], [(1, 4.5), (2, 3.0), (3, 2.0)]))
    with transaction() as con:
        con.execute(
            "INSERT INTO candidates(title,author,status,normalized_key) "
            "VALUES('Delta','Delta Author','recommended','delta')"
        )
        con.execute(
            "INSERT INTO jobs(id,kind,status,finished_at) "
            "VALUES('failed','llm_scores','failed',CURRENT_TIMESTAMP)"
        )
    assert llm_scoring.queue_llm_scoring_if_needed() is None


def test_unusable_responses_are_paid_for_but_not_saved(library, caplog):
    result = refresh(api([], [(1, 4.0)], stop_reason="max_tokens"))
    assert result["scored"] == 0
    assert "score_job_id" not in result
    assert spent() > 0
    assert "max_tokens" in caplog.text
    assert "output_tokens=" in caplog.text
    assert "Alpha" not in caplog.text


def test_ambiguous_book_numbers_never_replace_another_prediction(library):
    requests = []
    # A boolean compares equal to the first book number in Python. Two
    # predictions for book two conflict, while book three is unambiguous.
    result = refresh(api(requests, [(True, 5), (2, 1), (3, 4.5), (2, 4)]))
    assert result["scored"] == 1
    assert rows("SELECT candidate_id,predicted_rating FROM predicted_ratings WHERE predicted_rating IS NOT NULL") == [
        {"candidate_id": library["Gamma"], "predicted_rating": 4.5}
    ]
    assert refresh(api(requests, []))["skipped"] == "nothing_to_score"
    assert len(requests) == 1


def test_new_rating_without_decision_history_replaces_an_old_save_estimate(library, monkeypatch):
    with transaction() as con:
        con.executemany(
            "INSERT INTO predicted_ratings(candidate_id,predicted_rating,save_chance,model,history_size) "
            "VALUES(?,2.5,85,?,250)", [(i, MODEL) for i in library.values()],
        )
    monkeypatch.setattr(llm_scoring, "MIN_PENDING_BOOKS", 1)
    requests = []
    assert refresh(api(requests, [(1, 4.5)]))["scored"] == 1
    assert "PAST DECISIONS" not in requests[0]["messages"][0]["content"][0]["text"]
    saved = rows("SELECT predicted_rating,save_chance FROM predicted_ratings ORDER BY candidate_id")
    assert saved[0] == {"predicted_rating": 4.5, "save_chance": None}
    # Unanswered requests retain their previous paired estimates.
    assert saved[1:] == [{"predicted_rating": 2.5, "save_chance": 85}] * 2


@pytest.mark.parametrize(
    ("field", "value"),
    [("anthropic_api_key", ""), ("llm_scoring_model", ""), ("llm_scoring_model", "other")],
)
def test_disabled_without_a_key_and_supported_model(library, monkeypatch, field, value):
    refresh(api([], [(1, 4.5), (2, 3.0), (3, 2.0)]))
    monkeypatch.setattr(settings, field, value)
    requests = []
    assert refresh(api(requests, [(1, 4.0)]))["skipped"] == "not_configured"
    assert requests == []
    candidates = [{"id": library["Alpha"]}]
    llm_scoring.attach_llm_scores(candidates)
    assert candidates == [{"id": library["Alpha"]}]


def test_saved_predictions_lead_the_score_and_replay_exactly(library):
    asyncio.run(score_all(embedder=FlatEmbedder()))
    before = {r["title"]: r["score"] for r in rows("SELECT title,score FROM candidates")}
    with transaction() as con:
        con.executemany(
            "INSERT INTO predicted_ratings(candidate_id,predicted_rating,model,history_size) "
            "VALUES(?,?,?,25)",
            [(library["Alpha"], 2.5, MODEL), (library["Beta"], 3.5, MODEL)],
        )
    asyncio.run(score_all(embedder=FlatEmbedder()))
    after = {r["title"]: r for r in rows("SELECT * FROM candidates")}

    assert after["Alpha"]["score"] == pytest.approx(before["Alpha"] - 10, abs=0.11)
    assert after["Beta"]["score"] == pytest.approx(before["Beta"] + 10, abs=0.11)
    assert after["Gamma"]["score"] == before["Gamma"]
    assert "Predicted 3.5 of 5 from your reading history" in json.loads(
        after["Beta"]["explanation"]
    )
    assert "Reduced: predicted 2.5 of 5 from your reading history" in json.loads(
        after["Alpha"]["explanation"]
    )
    with connect() as con:
        batch = load_scoring_batch(con, after["Beta"]["score_batch_id"])
    assert verify_scoring_batch_replay(batch)["matches_archived"] is True


def test_score_job_queues_scoring_and_the_job_runs_it(library, monkeypatch):
    from afterword_engine import main

    async def scored(*_args, **_kwargs):
        return 3

    monkeypatch.setattr(main, "score_all", scored)
    asyncio.run(handle_job("score"))
    assert rows("SELECT kind FROM jobs WHERE kind='llm_scores' AND status='queued'")

    client = api([], [(1, 4.0), (2, 3.0), (3, 2.0)])
    monkeypatch.setattr(llm_scoring.anthropic, "AsyncAnthropic", lambda **_: client)
    assert asyncio.run(handle_job("llm_scores"))["scored"] == 3


def decide(count, *, saved, start=0):
    with transaction() as con:
        for index in range(start, start + count):
            name = f"{'Saved' if saved else 'Rejected'} {index}"
            candidate_id = con.execute(
                "INSERT INTO candidates(title,author,status,normalized_key,release_date,"
                "genres,description) VALUES(?,?,?,?,'2024-05-01','[\"Fiction\",\"Space\"]',"
                "'<p>A | long</p>\nstory.')",
                (name, "Someone", "saved" if saved else "rejected", name),
            ).lastrowid
            con.execute(
                "INSERT INTO feedback(candidate_id,action) VALUES(?,?)",
                (candidate_id, "save" if saved else "reject"),
            )


def test_past_decisions_join_the_prompt_once_both_kinds_are_common(library):
    decide(10, saved=False)
    decide(9, saved=True)
    assert llm_scoring.load_decisions() == []
    requests = []
    refresh(api(requests, [(1, 4.0)]))
    assert "PAST DECISIONS" not in requests[0]["messages"][0]["content"][0]["text"]
    # A save chance with nothing to learn from is not kept.
    assert rows("SELECT 1 FROM predicted_ratings WHERE save_chance IS NOT NULL") == []

    decide(1, saved=True, start=9)
    with transaction() as con:
        con.execute("DELETE FROM predicted_ratings")
    refresh(api(requests, [(1, 4.0)]))
    history = requests[1]["messages"][0]["content"][0]["text"]
    assert "rejected | Rejected 0 | Someone | 2024 | Fiction, Space | A / long story." in history
    assert "saved | Saved 0 | Someone | 2024 | Fiction, Space | A / long story." in history
    books = requests[1]["messages"][0]["content"][1]["text"]
    assert "| Fiction | A description." in books
    assert rows("SELECT save_chance FROM predicted_ratings WHERE save_chance=50")


@pytest.mark.parametrize("status", ["saved", "imported"])
def test_snoozing_a_standing_save_keeps_the_decision_history(library, status):
    decide(10, saved=False)
    decide(10, saved=True)
    before = llm_scoring.load_decisions()
    assert len(before) == 20
    with transaction() as con:
        cid = con.execute("SELECT id FROM candidates WHERE title='Saved 0'").fetchone()[0]
        con.execute(
            "UPDATE candidates SET status='maybe_later',defer_return_status=? WHERE id=?",
            (status, cid),
        )
        con.execute("INSERT INTO feedback(candidate_id,action) VALUES(?,'pause')", (cid,))
    assert llm_scoring.load_decisions() == before
    with transaction() as con:
        con.execute(
            "UPDATE candidates SET status=defer_return_status,defer_return_status=NULL WHERE id=?",
            (cid,),
        )
    assert llm_scoring.load_decisions() == before
    # An ordinary deferral has no standing shortlist membership.
    with transaction() as con:
        con.execute("UPDATE candidates SET status='maybe_later',defer_return_status='recommended' WHERE id=?", (cid,))
    assert llm_scoring.load_decisions() == []


def test_undone_decisions_are_left_out(library):
    decide(11, saved=False)
    decide(10, saved=True)
    with transaction() as con:
        con.execute("UPDATE candidates SET status='recommended' WHERE title='Rejected 0'")
    titles = {item["title"] for item in llm_scoring.load_decisions()}
    assert "Rejected 1" in titles and "Rejected 0" not in titles


def test_save_chance_moves_the_score_except_for_saved_books(library):
    with transaction() as con:
        con.execute("UPDATE candidates SET status='saved' WHERE title='Gamma'")
        con.executemany(
            "INSERT INTO predicted_ratings"
            "(candidate_id,predicted_rating,save_chance,model,history_size) VALUES(?,3,?,?,25)",
            [
                (library["Alpha"], 20, MODEL),
                (library["Beta"], 60, MODEL),
                (library["Gamma"], 99, MODEL),
            ],
        )
    candidates = [{"id": library[name]} for name in ("Alpha", "Beta", "Gamma")]
    llm_scoring.attach_llm_scores(candidates)
    assert [item["llm_adjustment"] for item in candidates] == [-12.0, 12.0, 0.0]


def test_the_rating_counts_half_once_a_save_chance_exists(library):
    with transaction() as con:
        con.execute("UPDATE candidates SET status='saved' WHERE title='Gamma'")
        con.executemany(
            "INSERT INTO predicted_ratings"
            "(candidate_id,predicted_rating,save_chance,model,history_size) VALUES(?,?,50,?,25)",
            [
                (library["Alpha"], 2.0, MODEL),
                (library["Beta"], 3.0, MODEL),
                (library["Gamma"], 4.0, MODEL),
            ],
        )
    candidates = [{"id": library[name]} for name in ("Alpha", "Beta", "Gamma")]
    llm_scoring.attach_llm_scores(candidates)
    # Center is computed from active Discover books (Alpha=2.0, Beta=3.0 -> 2.5);
    # Gamma is saved and receives a rating-only adjustment at full POINTS_PER_STAR.
    assert [item["llm_adjustment"] for item in candidates] == [-5.0, 5.0, 30.0]


def test_centering_excludes_rejected_saved_and_non_discover_rows(library):
    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE url='builtin://upcoming'"
        ).fetchone()[0]
        # Keep Alpha and Beta as active recommended; convert Gamma to saved and add a second saved
        # plus an imported book, 10 rejected books, and read/hidden/dnf rows.
        con.execute("UPDATE candidates SET status='saved' WHERE title='Gamma'")
        saved_2_id = con.execute(
            "INSERT INTO candidates(title,author,status,normalized_key,source_id) "
            "VALUES('Saved 2','Author','saved','saved-2',?)",
            (source_id,),
        ).lastrowid
        imported_id = con.execute(
            "INSERT INTO candidates(title,author,status,normalized_key,source_id) "
            "VALUES('Imported 1','Author','imported','imported-1',?)",
            (source_id,),
        ).lastrowid
        rejected_ids = [
            con.execute(
                "INSERT INTO candidates(title,author,status,normalized_key,source_id) "
                "VALUES(?,'Author','rejected',?,?)",
                (f"Rejected {index}", f"rejected-{index}", source_id),
            ).lastrowid
            for index in range(10)
        ]
        other_ids = [
            con.execute(
                "INSERT INTO candidates(title,author,status,normalized_key,source_id) "
                "VALUES(?,'Author',?,?,?)",
                (f"Status {status}", status, f"status-{status}", source_id),
            ).lastrowid
            for status in ("read", "hidden", "dnf")
        ]
        con.executemany(
            "INSERT INTO predicted_ratings"
            "(candidate_id,predicted_rating,save_chance,model,history_size) VALUES(?,?,?,?,25)",
            [
                (library["Alpha"], 3.8, 50.0, MODEL),
                (library["Beta"], 3.8, 50.0, MODEL),
                (library["Gamma"], 4.5, 90.0, MODEL),
                (saved_2_id, 4.5, 90.0, MODEL),
                (imported_id, 4.3, 85.0, MODEL),
                *[(cid, 2.8, 10.0, MODEL) for cid in rejected_ids],
                *[(cid, 2.0, 5.0, MODEL) for cid in other_ids],
            ],
        )

    candidates = [
        {"id": library["Alpha"]},
        {"id": library["Beta"]},
        {"id": library["Gamma"]},
        {"id": saved_2_id},
        {"id": imported_id},
    ]
    llm_scoring.attach_llm_scores(candidates)
    # Active Discover center is (3.8, 50.0): both recommended books stay neutral at 0.0.
    assert candidates[0]["llm_adjustment"] == 0.0
    assert candidates[1]["llm_adjustment"] == 0.0
    # Saved and imported keep their predicted rating and rating-only adjustment (no save_chance).
    assert candidates[2]["llm_predicted_rating"] == 4.5
    assert candidates[2]["llm_adjustment"] == pytest.approx((4.5 - 3.8) * 20.0)
    assert candidates[3]["llm_predicted_rating"] == 4.5
    assert candidates[3]["llm_adjustment"] == pytest.approx((4.5 - 3.8) * 20.0)
    assert candidates[4]["llm_predicted_rating"] == 4.3
    assert candidates[4]["llm_adjustment"] == pytest.approx((4.3 - 3.8) * 20.0)


def test_snoozed_shortlist_keeps_prediction_eligibility_and_does_not_shift_discover(library):
    def pending():
        return {row["id"] for row in llm_scoring._pending_books(25, MODEL)}

    def scores():
        candidates = [{"id": library[name]} for name in ("Alpha", "Beta", "Gamma")]
        llm_scoring.attach_llm_scores(candidates)
        return candidates

    with transaction() as con:
        con.execute("UPDATE candidates SET status='saved' WHERE title='Beta'")
        con.execute("UPDATE candidates SET status='imported' WHERE title='Gamma'")
    expected = {library["Alpha"], library["Beta"]}
    assert pending() == expected
    with transaction() as con:
        con.execute(
            "UPDATE candidates SET defer_return_status=status,status='maybe_later' "
            "WHERE status IN ('saved','imported')"
        )
    assert pending() == expected
    with transaction() as con:
        con.executemany(
            "INSERT INTO predicted_ratings"
            "(candidate_id,predicted_rating,save_chance,model,history_size) VALUES(?,?,?,?,25)",
            [(library["Alpha"], 3.0, 40, MODEL), (library["Beta"], 4.0, 85, MODEL),
             (library["Gamma"], 4.5, 95, MODEL)],
        )
    snoozed = scores()
    with transaction() as con:
        con.execute(
            "UPDATE candidates SET status=defer_return_status,defer_return_status=NULL "
            "WHERE status='maybe_later'"
        )
    assert scores() == snoozed
    assert snoozed[0]["llm_adjustment"] == 0
    assert all("llm_save_chance" not in c for c in snoozed[1:])


def test_centering_includes_maybe_later_and_falls_back_to_all_when_no_discover(library):
    with transaction() as con:
        con.execute("UPDATE candidates SET status='maybe_later' WHERE title='Beta'")
        con.execute("UPDATE candidates SET status='rejected' WHERE title='Gamma'")
        con.executemany(
            "INSERT INTO predicted_ratings"
            "(candidate_id,predicted_rating,save_chance,model,history_size) VALUES(?,?,?,?,25)",
            [
                (library["Alpha"], 3.0, 40.0, MODEL),
                (library["Beta"], 4.0, 60.0, MODEL),
                (library["Gamma"], 1.5, 5.0, MODEL),
            ],
        )
    candidates = [{"id": library["Alpha"]}, {"id": library["Beta"]}]
    llm_scoring.attach_llm_scores(candidates)
    # rating_center=3.5, chance_center=50.0 from recommended + maybe_later only.
    assert [item["llm_adjustment"] for item in candidates] == [-11.0, 11.0]

    # Without scored Discover books, both averages use every saved prediction.
    with transaction() as con:
        con.execute("UPDATE candidates SET status='saved' WHERE title='Alpha'")
        con.execute("UPDATE candidates SET status='imported' WHERE title='Beta'")
    fallback = [{"id": library[name]} for name in ("Alpha", "Beta", "Gamma")]
    llm_scoring.attach_llm_scores(fallback)
    # rating_center=8.5/3; only rejected Gamma keeps a save chance, so it is its own center.
    assert [item["llm_adjustment"] for item in fallback] == [3.33, 23.33, -13.33]


def test_unscored_new_arrival_ties_average_scored_discover_book_and_replays(library):
    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE url='builtin://upcoming'"
        ).fetchone()[0]
        # Make Alpha and Beta identical metadata to the unscored arrival Gamma.
        con.execute(
            "UPDATE candidates SET author='Shared Author', description='Same description.', "
            "genres='[\"Fiction\"]' WHERE title IN ('Alpha', 'Beta', 'Gamma')"
        )
        # Add 10 rejected books with low predictions and 2 saved books with high predictions.
        rejected_ids = [
            con.execute(
                "INSERT INTO candidates(title,author,description,genres,status,normalized_key,source_id) "
                "VALUES(?,'Other','Desc','[\"Fiction\"]','rejected',?,?)",
                (f"Rejected {index}", f"rej-parity-{index}", source_id),
            ).lastrowid
            for index in range(10)
        ]
        saved_ids = [
            con.execute(
                "INSERT INTO candidates(title,author,description,genres,status,normalized_key,source_id) "
                "VALUES(?,'Other','Desc','[\"Fiction\"]','saved',?,?)",
                (f"Saved {index}", f"sav-parity-{index}", source_id),
            ).lastrowid
            for index in range(2)
        ]
        con.executemany(
            "INSERT INTO predicted_ratings"
            "(candidate_id,predicted_rating,save_chance,model,history_size) VALUES(?,?,?,?,25)",
            [
                (library["Alpha"], 3.8, 50.0, MODEL),
                (library["Beta"], 3.8, 50.0, MODEL),
                *[(cid, 2.8, 10.0, MODEL) for cid in rejected_ids],
                *[(cid, 4.5, 90.0, MODEL) for cid in saved_ids],
            ],
        )

    asyncio.run(score_all(embedder=FlatEmbedder()))
    scored = {r["title"]: r for r in rows("SELECT * FROM candidates")}
    assert scored["Alpha"]["score"] == pytest.approx(scored["Gamma"]["score"])
    assert scored["Beta"]["score"] == pytest.approx(scored["Gamma"]["score"])
    with connect() as con:
        batch = load_scoring_batch(con, scored["Alpha"]["score_batch_id"])
    assert verify_scoring_batch_replay(batch)["matches_archived"] is True


def test_undone_later_feedback_preserves_standing_decisions(library):
    decide(10, saved=False)
    decide(10, saved=True)
    with transaction() as con:
        saved_0_id = con.execute(
            "SELECT id FROM candidates WHERE title='Saved 0'"
        ).fetchone()[0]
        rejected_0_id = con.execute(
            "SELECT id FROM candidates WHERE title='Rejected 0'"
        ).fetchone()[0]
        # Reader accidentally rejected a saved book and undid it.
        con.execute(
            "INSERT INTO feedback(candidate_id,action,undone_at) "
            "VALUES(?,'reject','2026-01-02T00:00:00Z')",
            (saved_0_id,),
        )
        # Reader accidentally saved a rejected book and undid it.
        con.execute(
            "INSERT INTO feedback(candidate_id,action,undone_at) "
            "VALUES(?,'save','2026-01-02T00:00:00Z')",
            (rejected_0_id,),
        )

    decisions = llm_scoring.load_decisions()
    assert len(decisions) == 20
    by_title = {item["title"]: bool(item["saved"]) for item in decisions}
    assert by_title["Saved 0"] is True
    assert by_title["Rejected 0"] is False

    # Undoing the only decision on a candidate and returning it to recommended omits it.
    decide(1, saved=False, start=10)
    with transaction() as con:
        only_id = con.execute(
            "SELECT id FROM candidates WHERE title='Rejected 10'"
        ).fetchone()[0]
        con.execute(
            "UPDATE feedback SET undone_at='2026-01-03T00:00:00Z' WHERE candidate_id=?",
            (only_id,),
        )
        con.execute("UPDATE candidates SET status='recommended' WHERE id=?", (only_id,))
    titles = {item["title"] for item in llm_scoring.load_decisions()}
    assert "Rejected 10" not in titles
    assert len(titles) == 20


def test_upgrading_rescores_old_predictions_but_keeps_using_them(library):
    refresh(api([], [(1, 4.0), (2, 3.0), (3, 2.0)]))
    assert llm_scoring._load_work(MODEL)[2] == []
    with transaction() as con:
        con.execute("DELETE FROM schema_migrations WHERE version=73")
    initialize()
    candidates = [{"id": candidate_id} for candidate_id in library.values()]
    llm_scoring.attach_llm_scores(candidates)
    assert all("llm_adjustment" in item for item in candidates)
    with transaction() as con:
        con.execute("UPDATE predicted_ratings SET scored_at='2020-01-01'")
    assert len(llm_scoring._load_work(MODEL)[2]) == 3


def test_attach_llm_scores_skips_when_profile_has_no_eligible_rated_reads(library):
    with transaction() as con:
        con.executemany(
            "INSERT INTO predicted_ratings"
            "(candidate_id,predicted_rating,save_chance,model,history_size) VALUES(?,?,?,?,25)",
            [
                (library["Alpha"], 5.0, 100.0, MODEL),
                (library["Beta"], 1.0, 0.0, MODEL),
                (library["Gamma"], 3.0, 50.0, MODEL),
            ],
        )
        con.execute("DELETE FROM reads")

    # Empty reads table: leftover predictions must not modify candidates.
    candidates = [{"id": library[name]} for name in ("Alpha", "Beta", "Gamma")]
    llm_scoring.attach_llm_scores(candidates)
    assert candidates == [{"id": library[name]} for name in ("Alpha", "Beta", "Gamma")]

    # Unrated, out-of-range, and excluded reads still count as zero eligible rated reads.
    with transaction() as con:
        con.executemany(
            "INSERT INTO reads(title,author,rating,exclude_from_recommendations,source) "
            "VALUES(?,?,?,?,'test')",
            [
                ("Unrated", "Writer A", None, 0),
                ("Zero Rated", "Writer B", 0, 0),
                ("Over Rated", "Writer C", 6, 0),
                ("Excluded", "Writer D", 5, 1),
            ],
        )
    candidates = [{"id": library[name]} for name in ("Alpha", "Beta", "Gamma")]
    llm_scoring.attach_llm_scores(candidates)
    assert candidates == [{"id": library[name]} for name in ("Alpha", "Beta", "Gamma")]

    # Once an eligible rated read exists, saved predictions apply normally.
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,rating,exclude_from_recommendations,source) "
            "VALUES('Eligible','Writer E',4,0,'test')"
        )
    candidates = [{"id": library[name]} for name in ("Alpha", "Beta", "Gamma")]
    llm_scoring.attach_llm_scores(candidates)
    assert all("llm_adjustment" in item for item in candidates)


def test_reset_profile_history_purges_predictions_rescores_neutrally_and_allows_reimport(library):
    from afterword_engine.database import reset_profile_history

    with transaction() as con:
        con.execute("DELETE FROM reads")
        for index in range(30):
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) VALUES(?,?,?,?,'test')",
                (f"Read {index}", f"Writer {index}", 1 + index % 5, f"2025-01-{index + 1:02d}"),
            )
        con.executemany(
            "INSERT INTO predicted_ratings"
            "(candidate_id,predicted_rating,save_chance,model,history_size) VALUES(?,?,?,?,30)",
            [
                (library["Alpha"], 5.0, 100.0, MODEL),
                (library["Beta"], 1.0, 0.0, MODEL),
                (library["Gamma"], 3.0, 50.0, MODEL),
            ],
        )
        con.execute(
            "INSERT INTO jobs(id,kind,status,attempts,started_at) "
            "VALUES('llm-queued','llm_scores','queued',0,NULL),"
            "('llm-running','llm_scores','running',1,'2026-12-01T00:00:00+00:00')"
        )

    result = reset_profile_history("legacy")
    assert result["reset"] is True
    assert result["reads_removed"] == 30
    assert rows("SELECT * FROM predicted_ratings") == []
    assert rows("SELECT * FROM jobs WHERE kind='llm_scores' AND status IN ('queued','running')") == []

    # Rescoring immediately on an empty library produces neutral scores and no prediction explanations.
    asyncio.run(score_all(embedder=FlatEmbedder()))
    rescored = {r["title"]: r for r in rows("SELECT title,score,explanation FROM candidates")}
    scores = {rescored[name]["score"] for name in ("Alpha", "Beta", "Gamma")}
    assert len(scores) == 1
    for name in ("Alpha", "Beta", "Gamma"):
        explanations = json.loads(rescored[name]["explanation"])
        assert not any("from your reading history" in line for line in explanations)

    # Importing 25 new rated reads after resetting a 30-read history makes all candidates pending.
    with transaction() as con:
        for index in range(25):
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) VALUES(?,?,?,?,'test')",
                (f"New Read {index}", f"New Writer {index}", 1 + index % 5, f"2026-01-{index + 1:02d}"),
            )
    history, _decisions, pending = llm_scoring._load_work(MODEL)
    assert len(history) == 25
    assert {item["id"] for item in pending} == set(library.values())


def test_attach_llm_scores_attaches_component_deltas_and_omits_save_for_saved_books(library):
    with transaction() as con:
        con.execute("UPDATE candidates SET status='saved' WHERE title='Gamma'")
        con.executemany(
            "INSERT INTO predicted_ratings"
            "(candidate_id,predicted_rating,save_chance,model,history_size) VALUES(?,?,?,?,25)",
            [
                (library["Alpha"], 4.7, 15, MODEL),
                (library["Beta"], 2.5, 85, MODEL),
                (library["Gamma"], 3.6, 99, MODEL),
            ],
        )
    candidates = [{"id": library[name]} for name in ("Alpha", "Beta", "Gamma")]
    llm_scoring.attach_llm_scores(candidates)
    alpha, beta, gamma = candidates

    assert all(book["prediction_policy"] == MODEL for book in candidates)
    assert alpha["llm_predicted_rating"] == pytest.approx(4.7)
    assert alpha["llm_rating_adjustment"] == 11.0
    assert alpha["llm_save_chance"] == 15.0
    assert alpha["llm_save_adjustment"] == -21.0
    assert alpha["llm_adjustment"] == -10.0

    assert beta["llm_predicted_rating"] == pytest.approx(2.5)
    assert beta["llm_rating_adjustment"] == -11.0
    assert beta["llm_save_chance"] == 85.0
    assert beta["llm_save_adjustment"] == 21.0
    assert beta["llm_adjustment"] == 10.0

    assert gamma["llm_predicted_rating"] == pytest.approx(3.6)
    assert gamma["llm_rating_adjustment"] == 0.0
    assert gamma["llm_adjustment"] == 0.0
    assert "llm_save_chance" not in gamma
    assert "llm_save_adjustment" not in gamma


def test_opposing_rating_and_save_chance_explanations_and_replay_parity(library):
    asyncio.run(score_all(embedder=FlatEmbedder()))
    before_rows = {r["title"]: r for r in rows("SELECT title,score,explanation FROM candidates")}
    before = {title: r["score"] for title, r in before_rows.items()}
    before_exp = {title: json.loads(r["explanation"]) for title, r in before_rows.items()}
    with transaction() as con:
        con.executemany(
            "INSERT INTO predicted_ratings"
            "(candidate_id,predicted_rating,save_chance,model,history_size) VALUES(?,?,?,?,25)",
            [
                (library["Alpha"], 4.7, 15, MODEL),
                (library["Beta"], 2.5, 85, MODEL),
                (library["Gamma"], 3.6, 50, MODEL),
            ],
        )
    asyncio.run(score_all(embedder=FlatEmbedder()))
    after = {r["title"]: r for r in rows("SELECT * FROM candidates")}

    assert after["Alpha"]["score"] == pytest.approx(before["Alpha"] - 10.0, abs=0.11)
    assert after["Beta"]["score"] == pytest.approx(before["Beta"] + 10.0, abs=0.11)
    assert after["Gamma"]["score"] == pytest.approx(before["Gamma"], abs=0.11)

    alpha_exp = json.loads(after["Alpha"]["explanation"])
    assert "Predicted 4.7 of 5 from your reading history" in alpha_exp
    assert "Reduced: unlikely to save (15% chance from past decisions)" in alpha_exp
    assert is_caveat_explanation("Reduced: unlikely to save (15% chance from past decisions)")
    assert "Reduced: predicted 4.7 of 5 from your reading history" not in alpha_exp
    assert alpha_exp.index("Predicted 4.7 of 5 from your reading history") < alpha_exp.index(
        "Reduced: unlikely to save (15% chance from past decisions)"
    )

    beta_exp = json.loads(after["Beta"]["explanation"])
    assert "Likely to save (85% chance from past decisions)" in beta_exp
    assert not is_caveat_explanation("Likely to save (85% chance from past decisions)")
    assert "Reduced: predicted 2.5 of 5 from your reading history" in beta_exp
    assert "Predicted 2.5 of 5 from your reading history" not in beta_exp
    assert beta_exp.index("Likely to save (85% chance from past decisions)") < beta_exp.index(
        "Reduced: predicted 2.5 of 5 from your reading history"
    )

    gamma_exp = json.loads(after["Gamma"]["explanation"])
    assert not any("predicted" in item.casefold() for item in gamma_exp)
    assert not any("to save" in item.casefold() for item in gamma_exp)
    assert gamma_exp == before_exp["Gamma"]

    with connect() as con:
        batch = load_scoring_batch(con, after["Alpha"]["score_batch_id"])
    assert {q["prediction_policy"] for q in batch["decision"]["candidate_inputs"]} == {MODEL}
    assert verify_scoring_batch_replay(batch)["matches_archived"] is True


def test_saved_and_imported_books_omit_save_chance_explanation(library):
    with transaction() as con:
        con.execute("UPDATE candidates SET status='saved' WHERE title='Alpha'")
        con.execute("UPDATE candidates SET status='imported' WHERE title='Beta'")
        con.executemany(
            "INSERT INTO predicted_ratings"
            "(candidate_id,predicted_rating,save_chance,model,history_size) VALUES(?,?,?,?,25)",
            [
                (library["Alpha"], 4.6, 10, MODEL),
                (library["Beta"], 2.6, 90, MODEL),
                (library["Gamma"], 3.6, 50, MODEL),
            ],
        )
    asyncio.run(score_all(embedder=FlatEmbedder()))
    after = {r["title"]: json.loads(r["explanation"]) for r in rows("SELECT title,explanation FROM candidates")}

    assert "Predicted 4.6 of 5 from your reading history" in after["Alpha"]
    assert not any("to save" in item.casefold() for item in after["Alpha"])

    assert "Reduced: predicted 2.6 of 5 from your reading history" in after["Beta"]
    assert not any("to save" in item.casefold() for item in after["Beta"])

    assert not any("predicted" in item.casefold() for item in after["Gamma"])
    assert not any("to save" in item.casefold() for item in after["Gamma"])


def test_rank_candidates_legacy_fallback_and_near_zero_deltas():
    reads = [
        {"title": "Read A", "author": "Author A", "rating": 4, "genres": '["Fiction"]'},
    ]
    candidates = [
        {
            "id": 1,
            "title": "Legacy Positive",
            "author": "Writer 1",
            "genres": '["Fiction"]',
            "description": "A complete catalog description for testing.",
            "llm_predicted_rating": 4.2,
            "llm_adjustment": 8.0,
        },
        {
            "id": 2,
            "title": "Legacy Negative",
            "author": "Writer 2",
            "genres": '["Fiction"]',
            "description": "A complete catalog description for testing.",
            "llm_predicted_rating": 2.4,
            "llm_adjustment": -8.0,
        },
        {
            "id": 3,
            "title": "Legacy Neutral",
            "author": "Writer 3",
            "genres": '["Fiction"]',
            "description": "A complete catalog description for testing.",
            "llm_predicted_rating": 3.5,
            "llm_adjustment": 0.0,
        },
        {
            "id": 4,
            "title": "Zero Rating Positive Save",
            "author": "Writer 4",
            "genres": '["Fiction"]',
            "description": "A complete catalog description for testing.",
            "llm_predicted_rating": 3.5,
            "llm_rating_adjustment": 0.0,
            "llm_save_chance": 75.0,
            "llm_save_adjustment": 12.0,
            "llm_adjustment": 12.0,
        },
        {
            "id": 5,
            "title": "Near Zero Components",
            "author": "Writer 5",
            "genres": '["Fiction"]',
            "description": "A complete catalog description for testing.",
            "llm_predicted_rating": 3.5,
            "llm_rating_adjustment": 5e-7,
            "llm_save_chance": 50.0,
            "llm_save_adjustment": -5e-7,
            "llm_adjustment": 0.0,
        },
    ]
    # Above or below average, but the wording would contradict the chance itself.
    for number, title, chance, delta in (
        (6, "Above Average Unlikely", 30.0, 6.0),
        (7, "Below Average Likely", 70.0, -6.0),
    ):
        candidates.append(
            {**candidates[3], "id": number, "title": title,
             "llm_save_chance": chance, "llm_save_adjustment": delta}
        )
    read_vectors = [np.ones(4, dtype=np.float32)]
    candidate_vectors = [np.ones(4, dtype=np.float32) for _ in candidates]
    ranked = {
        item["title"]: item["explanation"]
        for item in rank_candidates(reads, read_vectors, candidates, candidate_vectors)
    }

    assert "Predicted 4.2 of 5 from your reading history" in ranked["Legacy Positive"]
    assert "Reduced: predicted 2.4 of 5 from your reading history" in ranked["Legacy Negative"]
    assert not any("predicted" in item.casefold() for item in ranked["Legacy Neutral"])
    assert not any("reduced: predicted" in item.casefold() for item in ranked["Legacy Neutral"])

    assert "Likely to save (75% chance from past decisions)" in ranked["Zero Rating Positive Save"]
    assert not any("predicted" in item.casefold() for item in ranked["Zero Rating Positive Save"])

    assert not any("predicted" in item.casefold() for item in ranked["Near Zero Components"])
    assert not any("to save" in item.casefold() for item in ranked["Near Zero Components"])

    for title in ("Above Average Unlikely", "Below Average Likely"):
        assert not any("to save" in item.casefold() for item in ranked[title])


def test_policy_cache_reuses_predictions_across_taste_and_model_switches(library, monkeypatch):
    requests = []
    assert refresh(api(requests, [(1, 5.0), (2, 3.0), (3, 2.0)]))["scored"] == 3
    legacy = {r["candidate_id"]: r["predicted_rating"] for r in rows(
        "SELECT candidate_id,predicted_rating FROM predicted_ratings_archive WHERE model=?", (MODEL,))}
    monkeypatch.setattr(settings, "llm_taste_enabled", True, raising=False)
    assert refresh(api(requests, [(1, 2.0), (2, 4.0), (3, 5.0)]))["scored"] == 3
    taste_policy = f"{MODEL}:{llm_scoring.TASTE_POLICY_VERSION}"
    assert len(rows("SELECT * FROM predicted_ratings_archive")) == 6
    assert {r["candidate_id"]: r["predicted_rating"] for r in rows(
        "SELECT candidate_id,predicted_rating FROM predicted_ratings_archive WHERE model=?", (MODEL,))} == legacy
    monkeypatch.setattr(settings, "llm_taste_enabled", False, raising=False)
    assert refresh(api(requests, []))["skipped"] == "nothing_to_score"
    candidates = [{"id": library["Alpha"]}]
    llm_scoring.attach_llm_scores(candidates)
    assert candidates[0]["llm_predicted_rating"] == legacy[library["Alpha"]]
    assert candidates[0]["prediction_policy"] == MODEL
    monkeypatch.setattr(settings, "llm_taste_enabled", True, raising=False)
    assert refresh(api(requests, []))["skipped"] == "nothing_to_score"
    candidates = [{"id": library["Alpha"]}]
    llm_scoring.attach_llm_scores(candidates)
    assert candidates[0]["prediction_policy"] == taste_policy
    assert candidates[0]["llm_predicted_rating"] != legacy[library["Alpha"]]
    monkeypatch.setattr(settings, "llm_scoring_model", "claude-opus-5-6")
    assert refresh(api(requests, [(1, 3.0), (2, 3.0), (3, 3.0)]))["scored"] == 3
    monkeypatch.setattr(settings, "llm_scoring_model", MODEL)
    assert refresh(api(requests, []))["skipped"] == "nothing_to_score"
    assert len(requests) == 3
    assert len(rows("SELECT * FROM predicted_ratings_archive")) == 9


def test_policy_cache_migration_preserves_rows_identity_trigger_and_cascade(library):
    from afterword_engine.database import PREDICTION_POLICY_CACHE_MIGRATION_VERSION

    with transaction() as con:
        con.execute("DROP TABLE predicted_ratings_archive")
        con.execute("DROP TRIGGER predicted_ratings_clear_on_identity_change")
        con.execute("DROP TABLE predicted_ratings")
        con.execute("CREATE TABLE predicted_ratings (candidate_id INTEGER PRIMARY KEY REFERENCES candidates(id) ON DELETE CASCADE, predicted_rating REAL, save_chance REAL, model TEXT NOT NULL, history_size INTEGER NOT NULL, scored_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)")
        con.execute("CREATE TRIGGER predicted_ratings_clear_on_identity_change AFTER UPDATE OF title,author ON candidates WHEN trim(OLD.title) != trim(NEW.title) COLLATE NOCASE OR trim(OLD.author) != trim(NEW.author) COLLATE NOCASE BEGIN DELETE FROM predicted_ratings WHERE candidate_id=OLD.id; END")
        con.executemany("INSERT INTO predicted_ratings VALUES(?,?,?,?,?,?)", [
            (library["Alpha"], 4.25, 63.0, MODEL, 37, "2024-02-03 04:05:06"),
            (library["Beta"], None, None, MODEL, -1000, "2020-01-02 03:04:05"),
        ])
        con.execute("INSERT INTO llm_pairwise_cache(cache_key,restore_epoch,created_at,expires_at,payload_json) VALUES(?,0,0,1,'{}')", ("a" * 64,))
        con.execute("DELETE FROM schema_migrations WHERE version=?", (PREDICTION_POLICY_CACHE_MIGRATION_VERSION,))
    initialize()
    assert [tuple(r.values()) for r in rows("SELECT candidate_id,predicted_rating,save_chance,model,history_size,scored_at FROM predicted_ratings ORDER BY candidate_id")] == [
        (library["Alpha"], 4.25, 63.0, MODEL, 37, "2024-02-03 04:05:06"),
        (library["Beta"], None, None, MODEL, -1000, "2020-01-02 03:04:05"),
    ]
    with transaction() as con:
        assert not con.execute("PRAGMA foreign_key_check").fetchall()
        assert con.execute("SELECT payload_json FROM llm_pairwise_cache WHERE cache_key=?", ("a" * 64,)).fetchone()[0] == "{}"
        con.execute("INSERT INTO predicted_ratings(candidate_id,predicted_rating,model,history_size) VALUES(?,?,?,?) ON CONFLICT(candidate_id) DO UPDATE SET predicted_rating=excluded.predicted_rating,model=excluded.model,history_size=excluded.history_size", (library["Alpha"], 3, MODEL + ":taste-v1", 37))
        con.execute("UPDATE candidates SET title=' ALPHA ', author='alpha author' WHERE id=?", (library["Alpha"],))
    assert len(rows("SELECT 1 FROM predicted_ratings_archive WHERE candidate_id=?", (library["Alpha"],))) == 2
    with transaction() as con:
        con.execute("UPDATE candidates SET author='Different Author' WHERE id=?", (library["Alpha"],))
        con.execute("DELETE FROM candidates WHERE id=?", (library["Beta"],))
    assert rows("SELECT * FROM predicted_ratings_archive") == []
    initialize()  # Migration remains idempotent.


def test_repeated_cache_migration_preserves_both_paid_policies(library):
    from afterword_engine.database import PREDICTION_POLICY_CACHE_MIGRATION_VERSION

    book = {"id": library["Alpha"], "title": "Alpha", "author": "Alpha Author"}
    taste = llm_scoring._prediction_model(MODEL, taste_enabled=True)
    for policy, rating in ((MODEL, 4.5), (taste, 3.25)):
        llm_scoring._save_batch([book], {book["id"]: (rating, None)}, policy, 25)
    before = rows("SELECT * FROM predicted_ratings_archive ORDER BY model")
    assert len(before) == 2
    with transaction() as con:
        con.execute("DELETE FROM schema_migrations WHERE version=?", (PREDICTION_POLICY_CACHE_MIGRATION_VERSION,))
    initialize()
    assert rows("SELECT * FROM predicted_ratings_archive ORDER BY model") == before


def test_legacy_upsert_after_downgrade_syncs_archive_on_reupgrade(library):
    cid = library["Alpha"]
    taste = MODEL + ":taste-v1"
    book = {"id": cid, "title": "Alpha", "author": "Alpha Author"}
    llm_scoring._save_batch([book], {cid: (4.0, 70.0)}, MODEL, 25)
    llm_scoring._save_batch([book], {cid: (2.0, 10.0)}, taste, 25)

    # This is the legacy binary's candidate-keyed upsert, including its
    # protection against carrying a different model's values into a NULL result.
    with transaction() as con:
        con.execute(
            "INSERT INTO predicted_ratings(candidate_id,predicted_rating,save_chance,model,history_size) "
            "VALUES(?,?,?,?,?) ON CONFLICT(candidate_id) DO UPDATE SET "
            "predicted_rating=COALESCE(excluded.predicted_rating,"
            "CASE WHEN model=excluded.model THEN predicted_rating END),"
            "save_chance=CASE WHEN excluded.predicted_rating IS NOT NULL THEN excluded.save_chance "
            "WHEN model=excluded.model THEN save_chance END,model=excluded.model,"
            "history_size=excluded.history_size,scored_at=CURRENT_TIMESTAMP",
            (cid, None, None, MODEL, 26),
        )
    initialize()  # Re-upgrading must see the old binary's write, not the old archive.
    result = rows("SELECT model,predicted_rating,save_chance,history_size FROM predicted_ratings_archive WHERE candidate_id=? ORDER BY model", (cid,))
    assert [tuple(row.values()) for row in result] == [(MODEL, 4.0, 70.0, 26), (taste, 2.0, 10.0, 25)]
    llm_scoring._activate_policy(MODEL)
    assert rows("SELECT model,predicted_rating FROM predicted_ratings WHERE candidate_id=?", (cid,)) == [{"model": MODEL, "predicted_rating": 4.0}]
    with transaction() as con:
        con.execute(
            "INSERT INTO predicted_ratings(candidate_id,predicted_rating,save_chance,model,history_size) "
            "VALUES(?,?,?,?,?) ON CONFLICT(candidate_id) DO UPDATE SET "
            "predicted_rating=excluded.predicted_rating,save_chance=excluded.save_chance,"
            "model=excluded.model,history_size=excluded.history_size",
            (cid, 3.0, 60.0, MODEL, 27),
        )
    initialize()
    assert rows("SELECT predicted_rating,save_chance,history_size FROM predicted_ratings_archive WHERE candidate_id=? AND model=?", (cid, MODEL)) == [{"predicted_rating": 3.0, "save_chance": 60.0, "history_size": 27}]
    llm_scoring._activate_policy(taste)
    assert rows("SELECT model,predicted_rating FROM predicted_ratings WHERE candidate_id=?", (cid,)) == [
        {"model": MODEL, "predicted_rating": 3.0}
    ]
    with transaction() as con:
        con.execute("DELETE FROM predicted_ratings WHERE candidate_id=?", (cid,))
    initialize()
    assert rows("SELECT * FROM predicted_ratings_archive WHERE candidate_id=?", (cid,)) == []


def test_taste_scoring_keeps_legacy_rows_ready_for_immediate_rollback(library, monkeypatch):
    requests = []
    monkeypatch.setattr(settings, "llm_taste_enabled", False)
    assert refresh(api(requests, [(1, 4.5), (2, 3.0), (3, 2.0)]))["scored"] == 3
    base = rows("SELECT * FROM predicted_ratings ORDER BY candidate_id")
    monkeypatch.setattr(settings, "llm_taste_enabled", True)
    assert refresh(api(requests, [(1, 2.0), (2, 3.5), (3, 4.5)]))["scored"] == 3
    assert rows("SELECT * FROM predicted_ratings ORDER BY candidate_id") == base
    candidates = [{"id": library["Alpha"]}]
    llm_scoring.attach_llm_scores(candidates)
    assert candidates[0]["llm_predicted_rating"] == 2.0
    assert candidates[0]["prediction_policy"] == llm_scoring._prediction_model(MODEL, True)
    assert llm_scoring.queue_llm_scoring_if_needed() is None
    # A legacy worker decides which books to pay for using only this table.
    assert rows("SELECT * FROM predicted_ratings ORDER BY candidate_id") == base
    assert len(requests) == 2


def test_taste_only_predictions_also_clear_on_legacy_identity_change(library, monkeypatch):
    monkeypatch.setattr(settings, "llm_taste_enabled", True)
    assert refresh(api([], [(1, 2.0), (2, 3.5), (3, 4.5)]))["scored"] == 3
    with transaction() as con:
        con.execute("UPDATE candidates SET title='Different book' WHERE id=?", (library["Alpha"],))
    assert not rows("SELECT 1 FROM predicted_ratings_archive WHERE candidate_id=?", (library["Alpha"],))


def test_policy_cache_refreshes_only_stale_active_policy(library, monkeypatch):
    monkeypatch.setattr(llm_scoring, "MIN_PENDING_BOOKS", 1)
    taste = MODEL + ":taste-v1"
    with transaction() as con:
        con.executemany("INSERT INTO predicted_ratings(candidate_id,predicted_rating,model,history_size) VALUES(?,?,?,?) ON CONFLICT(candidate_id) DO UPDATE SET predicted_rating=excluded.predicted_rating,model=excluded.model,history_size=excluded.history_size", [
            (library["Alpha"], 5, MODEL, 25), (library["Alpha"], 2, taste, 25),
            (library["Beta"], 4, MODEL, 25), (library["Beta"], 1, taste, -1000),
            (library["Gamma"], 3, MODEL, 25),
        ])
    assert llm_scoring._pending_books(25, MODEL) == []
    assert {book["id"] for book in llm_scoring._pending_books(25, taste)} == {library["Beta"], library["Gamma"]}
    assert {book["id"] for book in llm_scoring._pending_books(75, MODEL)} == set(library.values())


def test_policy_cache_reset_and_backup_restore_preserve_all_policies(library, monkeypatch, tmp_path):
    from afterword_engine import backups
    from afterword_engine.database import reset_profile_history

    monkeypatch.setattr(settings, "backup_dir", str(tmp_path / "backups"))
    entries = [(library["Alpha"], 5.0, 70.0, MODEL, 25),
               (library["Alpha"], 2.0, 20.0, MODEL + ":taste-v1", 25)]
    with transaction() as con:
        con.executemany("INSERT INTO predicted_ratings(candidate_id,predicted_rating,save_chance,model,history_size) VALUES(?,?,?,?,?) ON CONFLICT(candidate_id) DO UPDATE SET predicted_rating=excluded.predicted_rating,save_chance=excluded.save_chance,model=excluded.model,history_size=excluded.history_size", entries)
    snapshot = backups.create_backup()
    assert reset_profile_history("legacy")["reset"]
    assert rows("SELECT * FROM predicted_ratings_archive") == []
    backups.restore_backup(snapshot["id"])
    restored = rows("SELECT candidate_id,predicted_rating,save_chance,model,history_size FROM predicted_ratings_archive ORDER BY model")
    assert [tuple(row.values()) for row in restored] == entries
    # Identity correction after restore still removes every archived policy.
    with transaction() as con:
        con.execute("UPDATE candidates SET title='Changed after restore' WHERE id=?", (library["Alpha"],))
    assert rows("SELECT * FROM predicted_ratings_archive WHERE candidate_id=?", (library["Alpha"],)) == []


def test_candidate_deletion_clears_all_policies(library):
    cid = library["Alpha"]
    book = {"id": cid, "title": "Alpha", "author": "Alpha Author"}
    llm_scoring._save_batch([book], {cid: (4.0, 70.0)}, MODEL, 25)
    llm_scoring._save_batch([book], {cid: (2.0, 10.0)}, MODEL + ":taste-v1", 25)
    with transaction() as con:
        con.execute("DELETE FROM candidates WHERE id=?", (cid,))
    assert rows("SELECT * FROM predicted_ratings WHERE candidate_id=?", (cid,)) == []
    assert rows("SELECT * FROM predicted_ratings_archive WHERE candidate_id=?", (cid,)) == []


def test_policy_refresh_cannot_overwrite_other_policy_or_its_save_chance(library):
    cid = library["Alpha"]
    taste = MODEL + ":taste-v1"
    with transaction() as con:
        con.executemany("INSERT INTO predicted_ratings(candidate_id,predicted_rating,save_chance,model,history_size) VALUES(?,?,?,?,?) ON CONFLICT(candidate_id) DO UPDATE SET predicted_rating=excluded.predicted_rating,save_chance=excluded.save_chance,model=excluded.model,history_size=excluded.history_size", [
            (cid, 5, 80, MODEL, 25), (cid, 2, 10, taste, 25),
        ])
    book = {"id": cid, "title": "Alpha", "author": "Alpha Author"}
    llm_scoring._save_batch([book], {cid: (3.0, None)}, MODEL, 30)
    saved = rows("SELECT model,predicted_rating,save_chance,history_size FROM predicted_ratings_archive WHERE candidate_id=? ORDER BY model", (cid,))
    assert [tuple(row.values()) for row in saved] == [(MODEL, 3.0, None, 30), (taste, 2.0, 10.0, 25)]
    llm_scoring._save_batch([book], {}, taste, 31)
    saved = rows("SELECT model,predicted_rating,save_chance,history_size FROM predicted_ratings_archive WHERE candidate_id=? ORDER BY model", (cid,))
    assert [tuple(row.values()) for row in saved] == [(MODEL, 3.0, None, 30), (taste, 2.0, 10.0, 31)]


def test_scoring_freshness_tracks_active_prediction_policy(library, monkeypatch):
    from afterword_engine import source_fetch_state

    with transaction() as con:
        source_fetch_state.mark_scores_fresh(con)
    assert source_fetch_state.scores_are_fresh()
    monkeypatch.setattr(settings, "llm_taste_enabled", True, raising=False)
    assert not source_fetch_state.scores_are_fresh()
    with transaction() as con:
        source_fetch_state.mark_scores_fresh(con)
    assert source_fetch_state.scores_are_fresh()
    monkeypatch.setattr(settings, "llm_scoring_model", "claude-opus-5-6")
    assert not source_fetch_state.scores_are_fresh()
    monkeypatch.setattr(settings, "llm_scoring_model", MODEL)
    monkeypatch.setattr(settings, "llm_taste_enabled", False, raising=False)
    assert not source_fetch_state.scores_are_fresh()


def test_handle_job_queues_llm_scoring_across_all_scoring_paths(library, monkeypatch):
    from afterword_engine import main

    requests = []
    queue_predictions = main.queue_llm_scoring_if_needed

    def counted_request():
        requests.append(1)
        return queue_predictions()

    monkeypatch.setattr(main, "queue_llm_scoring_if_needed", counted_request)

    with transaction() as con:
        source_id = con.execute(
            "INSERT INTO sources(name,kind,url,enabled,lifecycle) "
            "VALUES('Test Feed','rss','https://example.com/feed',1,'permanent')"
        ).lastrowid

    async def fake_scan_source(_source):
        return 1

    async def fake_refresh_metadata():
        return 0

    async def fake_audit_candidates(**_kwargs):
        return {"audited": 1, "deduped": 0, "enriched": 0}

    async def fake_score_all(*_args, **_kwargs):
        return 3

    async def fake_rebuild_all_embeddings(*_args, **_kwargs):
        return {"embeddings": 3, "scored": 3, "backend": "local", "model": "hashing-768"}

    monkeypatch.setattr(main, "scan_source", fake_scan_source)
    monkeypatch.setattr(main, "refresh_missing_candidate_metadata", fake_refresh_metadata)
    monkeypatch.setattr(main, "_enqueue_metadata_if_remaining", lambda: None)
    monkeypatch.setattr(main, "audit_candidates", fake_audit_candidates)
    monkeypatch.setattr(
        main,
        "_enqueue_post_audit_jobs",
        lambda: {"metadata_job_id": None, "quality_job_id": None, "sources": []},
    )
    monkeypatch.setattr(main, "score_all", fake_score_all)
    monkeypatch.setattr(main, "queue_digest_if_due", lambda: None)
    monkeypatch.setattr(main, "rebuild_all_embeddings", fake_rebuild_all_embeddings)
    monkeypatch.setattr(main, "_prune_stale_embeddings", lambda *_args: None)
    monkeypatch.setattr(
        main,
        "_prepare_candidate_quality_recovery_job",
        lambda: ("legacy", 0.0, None),
    )
    monkeypatch.setattr(
        main,
        "_finish_candidate_quality_recovery_job",
        lambda *_args: (0, False, None, None, None, []),
    )
    monkeypatch.setattr(main, "quality_summary", lambda: {})
    monkeypatch.setattr(
        main,
        "source_sync_due_sources",
        lambda: [rows("SELECT * FROM sources WHERE id=?", (source_id,))[0]],
    )

    for kind in (
        "sync_due",
        "sync",
        f"source:{source_id}",
        "candidate_quality_recovery",
        "rebuild_embeddings",
        "score",
    ):
        requests.clear()
        with transaction() as con:
            con.execute("DELETE FROM jobs WHERE kind='llm_scores'")
        asyncio.run(handle_job(kind))
        assert len(requests) == 1, f"{kind} checked for missing predictions more than once"
        queued = rows("SELECT id FROM jobs WHERE kind='llm_scores' AND status='queued'")
        assert len(queued) == 1, f"{kind} did not queue exactly one llm_scores job"


def test_handle_job_skips_llm_scoring_when_score_superseded(library, monkeypatch):
    from afterword_engine import main

    with transaction() as con:
        source_id = con.execute(
            "INSERT INTO sources(name,kind,url,enabled,lifecycle) "
            "VALUES('Superseded Feed','rss','https://example.com/superseded',1,'permanent')"
        ).lastrowid

    async def fake_scan_source(_source):
        return 1

    async def fake_refresh_metadata():
        return 0

    async def fake_audit_candidates(**_kwargs):
        return {"audited": 1, "deduped": 0, "enriched": 0}

    async def fake_score_superseded():
        return 0, True

    async def fake_rebuild_superseded(*_args, **_kwargs):
        raise main.EmbeddingTargetSupersededError("changed")

    monkeypatch.setattr(main, "scan_source", fake_scan_source)
    monkeypatch.setattr(main, "refresh_missing_candidate_metadata", fake_refresh_metadata)
    monkeypatch.setattr(main, "_enqueue_metadata_if_remaining", lambda: None)
    monkeypatch.setattr(main, "audit_candidates", fake_audit_candidates)
    monkeypatch.setattr(
        main,
        "_enqueue_post_audit_jobs",
        lambda: {"metadata_job_id": None, "quality_job_id": None, "sources": []},
    )
    monkeypatch.setattr(main, "_score_all_for_current_settings", fake_score_superseded)
    monkeypatch.setattr(main, "queue_digest_if_due", lambda: None)
    monkeypatch.setattr(main, "rebuild_all_embeddings", fake_rebuild_superseded)
    monkeypatch.setattr(main, "ensure_superseded_job_followup", lambda *_args: "followup-1")
    monkeypatch.setattr(
        main,
        "_prepare_candidate_quality_recovery_job",
        lambda: ("legacy", 0.0, None),
    )
    monkeypatch.setattr(
        main,
        "_finish_candidate_quality_recovery_job",
        lambda *_args: (0, False, None, None, None, []),
    )
    monkeypatch.setattr(main, "quality_summary", lambda: {})

    for kind in ("sync", f"source:{source_id}", "candidate_quality_recovery", "rebuild_embeddings"):
        with transaction() as con:
            con.execute("DELETE FROM jobs WHERE kind='llm_scores'")
        asyncio.run(handle_job(kind))
        queued = rows("SELECT id FROM jobs WHERE kind='llm_scores' AND status='queued'")
        assert queued == [], f"{kind} should skip llm_scores when superseded"


@pytest.mark.parametrize(
    ("status", "expected_fragment", "refunded"),
    [
        (429, "HTTP 429", True),
        (503, "HTTP 503", True),
        (httpx2.ConnectError, "connection error before request was sent", True),
        (httpx2.ReadTimeout, "timeout", False),
    ],
)
def test_transient_failures_schedule_bounded_retries_and_stop_after_three(
    library, monkeypatch, status, expected_fragment, refunded
):
    from datetime import UTC, datetime, timedelta

    clock = [datetime(2026, 12, 26, 12, 0, 0, tzinfo=UTC)]
    monkeypatch.setattr(llm_scoring, "_utc_now", lambda: clock[0])

    expected_delays = llm_scoring.RETRY_BACKOFF_SECONDS
    for attempt in range(llm_scoring.MAX_AUTO_RETRIES):
        with pytest.raises(RuntimeError, match=expected_fragment):
            refresh(api([], [], status=status))
        if refunded:
            assert spent() == 0.0
        state = llm_scoring.safe_llm_scoring_settings()
        assert state["last_status"] == "retry_scheduled"
        assert expected_fragment in state["last_error"]
        assert state["last_attempt_at"] == clock[0].isoformat(timespec="seconds")
        assert state["retry_count"] == attempt + 1
        expected_due = (clock[0] + timedelta(seconds=expected_delays[attempt])).isoformat(
            timespec="seconds"
        )
        assert state["next_retry_at"] == expected_due

        # Not due yet just before the backoff window expires.
        clock[0] += timedelta(seconds=expected_delays[attempt] - 1)
        assert llm_scoring.queue_due_llm_scoring_retry() is None

        # Once elapsed, one deduplicated retry job is queued and next_retry_at is cleared.
        clock[0] += timedelta(seconds=1)
        job_id = llm_scoring.queue_due_llm_scoring_retry()
        assert job_id
        assert llm_scoring.queue_due_llm_scoring_retry() is None
        with transaction() as con:
            con.execute("DELETE FROM jobs WHERE id=?", (job_id,))

    # Fourth failure exhausts the 3 automatic retries and stops scheduling.
    with pytest.raises(RuntimeError, match=expected_fragment):
        refresh(api([], [], status=status))
    state = llm_scoring.safe_llm_scoring_settings()
    assert state["last_status"] == "failed"
    assert state["retry_count"] == llm_scoring.MAX_AUTO_RETRIES
    assert state["next_retry_at"] == ""
    clock[0] += timedelta(days=2)
    assert llm_scoring.queue_due_llm_scoring_retry() is None


def test_retry_recovery_clears_error_and_resets_retry_count(library, monkeypatch):
    from datetime import UTC, datetime, timedelta

    clock = [datetime(2026, 12, 26, 12, 0, 0, tzinfo=UTC)]
    monkeypatch.setattr(llm_scoring, "_utc_now", lambda: clock[0])

    with pytest.raises(RuntimeError, match="HTTP 429"):
        refresh(api([], [], status=429))
    failed_state = llm_scoring.safe_llm_scoring_settings()
    assert failed_state["last_status"] == "retry_scheduled"
    assert failed_state["retry_count"] == 1
    assert failed_state["next_retry_at"] != ""

    clock[0] += timedelta(seconds=llm_scoring.RETRY_BACKOFF_SECONDS[0])
    assert llm_scoring.queue_due_llm_scoring_retry()
    result = refresh(api([], [(1, 4.5), (2, 3.5), (3, 2.5)]))
    assert result["scored"] == 3

    recovered = llm_scoring.safe_llm_scoring_settings()
    assert recovered["last_status"] == "succeeded"
    assert recovered["last_error"] == ""
    assert recovered["last_attempt_at"] == clock[0].isoformat(timespec="seconds")
    assert recovered["last_success_at"] == clock[0].isoformat(timespec="seconds")
    assert recovered["retry_count"] == 0
    assert recovered["next_retry_at"] == ""
    assert recovered["month_spend_usd"] > 0


@pytest.mark.parametrize("status", [400, 401, 403, 404])
def test_permanent_client_errors_record_status_without_scheduling_retry(
    library, monkeypatch, status
):
    from datetime import UTC, datetime, timedelta

    clock = [datetime(2026, 12, 26, 12, 0, 0, tzinfo=UTC)]
    monkeypatch.setattr(llm_scoring, "_utc_now", lambda: clock[0])

    with pytest.raises(RuntimeError, match=f"HTTP {status}"):
        refresh(api([], [], status=status))
    assert spent() == 0.0
    state = llm_scoring.safe_llm_scoring_settings()
    assert state["last_status"] == "failed"
    assert state["last_error"] == f"LLM scoring request failed: HTTP {status}"
    assert state["last_attempt_at"] == clock[0].isoformat(timespec="seconds")
    assert state["retry_count"] == 0
    assert state["next_retry_at"] == ""

    clock[0] += timedelta(days=7)
    assert llm_scoring.queue_due_llm_scoring_retry() is None


def test_safe_settings_and_api_expose_llm_scoring_status_without_leaking_key(
    library, monkeypatch
):
    from datetime import UTC, datetime
    from fastapi.testclient import TestClient
    from afterword_engine.main import app, safe_settings
    from auth_helpers import authenticated_headers

    secret_key = "sk-ant-super-secret-value-12345"
    monkeypatch.setattr(settings, "anthropic_api_key", secret_key)
    clock = [datetime(2026, 12, 26, 14, 30, 0, tzinfo=UTC)]
    monkeypatch.setattr(llm_scoring, "_utc_now", lambda: clock[0])

    with pytest.raises(RuntimeError, match="HTTP 429"):
        refresh(api([], [], status=429))

    safe = safe_settings(include_api_tokens=False)
    llm_state = safe["llm_scoring"]
    assert llm_state["enabled"] is True
    assert llm_state["model"] == MODEL
    assert llm_state["api_key_set"] is True
    assert llm_state["monthly_budget_usd"] == 10.0
    assert llm_state["month_spend_usd"] == 0.0
    assert llm_state["last_status"] == "retry_scheduled"
    assert llm_state["last_error"] == "LLM scoring request failed: HTTP 429"
    assert llm_state["last_attempt_at"] == "2026-12-26T14:30:00+00:00"
    assert llm_state["last_success_at"] == ""
    assert llm_state["retry_count"] == 1
    assert llm_state["max_retries"] == 3
    assert llm_state["next_retry_at"] == "2026-12-26T14:45:00+00:00"
    assert secret_key not in json.dumps(safe)

    with TestClient(app) as client:
        response = client.get("/api/settings", headers=authenticated_headers())
    assert response.status_code == 200
    payload = response.json()
    assert payload["llm_scoring"] == llm_state
    assert secret_key not in response.text



def queued_llm_job():
    with transaction() as con:
        con.execute("DELETE FROM jobs")
    return llm_scoring.queue_llm_scoring_if_needed()


def test_ordinary_triggers_wait_out_backoff_and_exhausted_retries(library, monkeypatch):
    from datetime import UTC, datetime, timedelta

    clock = [datetime(2026, 12, 26, 12, 0, 0, tzinfo=UTC)]
    monkeypatch.setattr(llm_scoring, "_utc_now", lambda: clock[0])

    def fail():
        with pytest.raises(RuntimeError, match="timeout"):
            refresh(api([], [], status=httpx2.ReadTimeout))

    for delay in llm_scoring.RETRY_BACKOFF_SECONDS:
        fail()
        clock[0] += timedelta(seconds=delay - 1)
        assert queued_llm_job() is None
        clock[0] += timedelta(seconds=1)
        assert llm_scoring.queue_due_llm_scoring_retry()

    # Retries are used up: one attempt per longest backoff, and no new chain.
    for _ in range(2):
        fail()
        state = llm_scoring.safe_llm_scoring_settings()
        assert (state["last_status"], state["next_retry_at"]) == ("failed", "")
        clock[0] += timedelta(seconds=llm_scoring.RETRY_BACKOFF_SECONDS[-1] - 1)
        assert queued_llm_job() is None
        clock[0] += timedelta(seconds=1)
        assert queued_llm_job()


@pytest.mark.parametrize(
    "key",
    [llm_scoring.NEXT_RETRY_AT_SETTING_KEY, llm_scoring.LAST_ATTEMPT_AT_SETTING_KEY],
)
def test_unreadable_retry_timestamps_do_not_block_scoring(library, key):
    with transaction() as con:
        upsert_settings(
            {llm_scoring.RETRY_COUNT_SETTING_KEY: "3", key: "not a time"}, connection=con
        )
    assert queued_llm_job()


def test_partial_batch_failure_does_not_requeue_from_its_own_score_job(library, monkeypatch):
    monkeypatch.setattr(llm_scoring, "BATCH_SIZE", 2)
    monkeypatch.setattr(llm_scoring, "MIN_PENDING_BOOKS", 1)
    with pytest.raises(RuntimeError, match="HTTP 429"):
        refresh(api([], [(1, 4.0), (2, 3.0)], status=[200, 429]))
    assert rows("SELECT 1 FROM jobs WHERE kind='score' AND status='queued'")

    asyncio.run(handle_job("score"))

    assert rows("SELECT 1 FROM jobs WHERE kind='llm_scores'") == []


def test_budget_pause_keeps_the_retry_state(library, monkeypatch):
    with pytest.raises(RuntimeError, match="HTTP 429"):
        refresh(api([], [], status=429))
    before = llm_scoring.safe_llm_scoring_settings()
    monkeypatch.setattr(settings, "llm_scoring_monthly_budget_usd", 0.01)

    assert refresh(api([], []))["skipped"] == "monthly_budget_reached"

    after = llm_scoring.safe_llm_scoring_settings()
    assert after["last_status"] == "monthly_budget_reached"
    for key in ("last_error", "last_attempt_at", "retry_count", "next_retry_at"):
        assert after[key] == before[key]


def test_due_retry_with_nothing_to_score_ends_as_failed(library, monkeypatch):
    from datetime import UTC, datetime, timedelta

    with pytest.raises(RuntimeError, match="HTTP 429"):
        refresh(api([], [], status=429))
    with transaction() as con:
        con.execute("DELETE FROM candidates")
    monkeypatch.setattr(
        llm_scoring, "_utc_now", lambda: datetime.now(UTC) + timedelta(hours=1)
    )

    assert llm_scoring.queue_due_llm_scoring_retry() is None

    state = llm_scoring.safe_llm_scoring_settings()
    assert (state["last_status"], state["next_retry_at"]) == ("failed", "")


@pytest.mark.parametrize("status", [400, 401, 403, 404])
def test_permanent_client_errors_hold_ordinary_triggers_until_backoff_or_config_change(
    library, monkeypatch, status
):
    from datetime import UTC, datetime, timedelta

    configured_key = "test-anthropic-key-999"
    monkeypatch.setattr(settings, "anthropic_api_key", configured_key)
    clock = [datetime(2026, 12, 26, 12, 0, 0, tzinfo=UTC)]
    monkeypatch.setattr(llm_scoring, "_utc_now", lambda: clock[0])

    with pytest.raises(RuntimeError, match=f"HTTP {status}"):
        refresh(api([], [], status=status))

    stored = llm_scoring._load_llm_scoring_settings()
    config_hash = stored.get(llm_scoring.FAILURE_CONFIG_HASH_SETTING_KEY, "")
    assert len(config_hash) == 64
    assert configured_key not in config_hash

    # Ordinary triggers are held for the full longest backoff window; scheduled retries stay off.
    assert queued_llm_job() is None
    assert llm_scoring.queue_due_llm_scoring_retry() is None

    # Whitespace-only edits to the API key keep the same config fingerprint and stay held.
    monkeypatch.setattr(settings, "anthropic_api_key", f"  {configured_key}  ")
    assert queued_llm_job() is None
    monkeypatch.setattr(settings, "anthropic_api_key", configured_key)

    clock[0] += timedelta(seconds=llm_scoring.RETRY_BACKOFF_SECONDS[-1] - 1)
    assert queued_llm_job() is None
    assert llm_scoring.queue_due_llm_scoring_retry() is None

    # Rotating the API key or switching the model releases the hold immediately.
    monkeypatch.setattr(settings, "anthropic_api_key", "test-anthropic-rotated-key-000")
    assert queued_llm_job()
    monkeypatch.setattr(settings, "anthropic_api_key", configured_key)
    assert queued_llm_job() is None

    monkeypatch.setattr(settings, "llm_scoring_model", "claude-opus-5-6")
    assert queued_llm_job()
    monkeypatch.setattr(settings, "llm_scoring_model", MODEL)
    assert queued_llm_job() is None

    # Once the 4-hour cooldown expires, ordinary triggers resume while due retries stay None.
    clock[0] += timedelta(seconds=1)
    assert llm_scoring.queue_due_llm_scoring_retry() is None
    assert queued_llm_job()


def test_permanent_failure_config_hash_clears_on_transient_failure_and_success(
    library, monkeypatch
):
    from datetime import UTC, datetime

    clock = [datetime(2026, 12, 26, 12, 0, 0, tzinfo=UTC)]
    monkeypatch.setattr(llm_scoring, "_utc_now", lambda: clock[0])

    with pytest.raises(RuntimeError, match="HTTP 401"):
        refresh(api([], [], status=401))
    assert llm_scoring._load_llm_scoring_settings()[llm_scoring.FAILURE_CONFIG_HASH_SETTING_KEY]

    # A subsequent transient failure clears the permanent-failure config hash.
    with pytest.raises(RuntimeError, match="HTTP 429"):
        refresh(api([], [], status=429))
    assert llm_scoring._load_llm_scoring_settings()[llm_scoring.FAILURE_CONFIG_HASH_SETTING_KEY] == ""

    # A permanent failure followed by a successful scoring run also clears the hash.
    with pytest.raises(RuntimeError, match="HTTP 400"):
        refresh(api([], [], status=400))
    assert llm_scoring._load_llm_scoring_settings()[llm_scoring.FAILURE_CONFIG_HASH_SETTING_KEY]

    result = refresh(api([], [(1, 4.5), (2, 3.5), (3, 2.5)]))
    assert result["scored"] == 3
    assert llm_scoring._load_llm_scoring_settings()[llm_scoring.FAILURE_CONFIG_HASH_SETTING_KEY] == ""


def test_permanent_failure_hold_legacy_db_and_unreadable_timestamp(library, monkeypatch):
    from datetime import UTC, datetime, timedelta

    clock = [datetime(2026, 12, 26, 12, 0, 0, tzinfo=UTC)]
    monkeypatch.setattr(llm_scoring, "_utc_now", lambda: clock[0])

    # Legacy DB state: last_status='failed' with no stored config hash still holds for 4 hours.
    with transaction() as con:
        upsert_settings(
            {
                llm_scoring.LAST_STATUS_SETTING_KEY: "failed",
                llm_scoring.RETRY_COUNT_SETTING_KEY: "0",
                llm_scoring.NEXT_RETRY_AT_SETTING_KEY: "",
                llm_scoring.LAST_ATTEMPT_AT_SETTING_KEY: clock[0].isoformat(timespec="seconds"),
            },
            connection=con,
        )
        con.execute(
            "DELETE FROM settings WHERE key=?",
            (llm_scoring.FAILURE_CONFIG_HASH_SETTING_KEY,),
        )
    clock[0] += timedelta(seconds=llm_scoring.RETRY_BACKOFF_SECONDS[-1] - 1)
    assert queued_llm_job() is None
    clock[0] += timedelta(seconds=1)
    assert queued_llm_job()

    # Missing or unreadable last_attempt_at does not block ordinary triggers.
    for bad_ts in ("", "not a time"):
        with transaction() as con:
            upsert_settings(
                {
                    llm_scoring.LAST_STATUS_SETTING_KEY: "failed",
                    llm_scoring.RETRY_COUNT_SETTING_KEY: "0",
                    llm_scoring.NEXT_RETRY_AT_SETTING_KEY: "",
                    llm_scoring.LAST_ATTEMPT_AT_SETTING_KEY: bad_ts,
                    llm_scoring.FAILURE_CONFIG_HASH_SETTING_KEY: llm_scoring._config_fingerprint(),
                },
                connection=con,
            )
        assert queued_llm_job()


def test_permanent_failure_does_not_expose_key_or_config_hash_in_settings_api(
    library, monkeypatch
):
    from datetime import UTC, datetime
    from fastapi.testclient import TestClient
    from afterword_engine.main import app, safe_settings
    from auth_helpers import authenticated_headers

    configured_key = "test-anthropic-key-67890"
    monkeypatch.setattr(settings, "anthropic_api_key", configured_key)
    clock = [datetime(2026, 12, 26, 14, 30, 0, tzinfo=UTC)]
    monkeypatch.setattr(llm_scoring, "_utc_now", lambda: clock[0])

    with pytest.raises(RuntimeError, match="HTTP 401"):
        refresh(api([], [], status=401))

    config_hash = llm_scoring._load_llm_scoring_settings()[
        llm_scoring.FAILURE_CONFIG_HASH_SETTING_KEY
    ]
    assert config_hash

    safe = safe_settings(include_api_tokens=False)
    safe_json = json.dumps(safe)
    assert configured_key not in safe_json
    assert config_hash not in safe_json
    assert llm_scoring.FAILURE_CONFIG_HASH_SETTING_KEY not in safe_json
    assert "failure_config_hash" not in safe["llm_scoring"]

    with TestClient(app) as client:
        response = client.get("/api/settings", headers=authenticated_headers())
    assert response.status_code == 200
    assert configured_key not in response.text
    assert config_hash not in response.text
    assert llm_scoring.FAILURE_CONFIG_HASH_SETTING_KEY not in response.text


def test_retry_llm_scoring_clears_permanent_401_hold_and_queues_job(
    library, monkeypatch
):
    from datetime import UTC, datetime, timedelta
    from fastapi.testclient import TestClient
    from afterword_engine.main import app
    from auth_helpers import authenticated_headers

    clock = [datetime(2026, 12, 29, 10, 15, 0, tzinfo=UTC)]
    monkeypatch.setattr(llm_scoring, "_utc_now", lambda: clock[0])

    # Seed a prior success timestamp to verify audit history is preserved.
    prior_success = "2026-12-28T18:10:00+00:00"
    with transaction() as con:
        upsert_settings(
            {llm_scoring.LAST_SUCCESS_AT_SETTING_KEY: prior_success},
            connection=con,
        )

    with pytest.raises(RuntimeError, match="HTTP 401"):
        refresh(api([], [], status=401))

    before = llm_scoring.safe_llm_scoring_settings()
    expected_hold = (
        clock[0] + timedelta(seconds=llm_scoring.RETRY_BACKOFF_SECONDS[-1])
    ).isoformat(timespec="seconds")
    assert before["last_status"] == "failed"
    assert before["hold_until"] == expected_hold
    assert before["last_attempt_at"] == clock[0].isoformat(timespec="seconds")
    assert before["last_success_at"] == prior_success
    assert llm_scoring._held_after_failure() is True

    with TestClient(app) as client:
        response = client.post(
            "/api/settings/llm-scoring/retry",
            headers=authenticated_headers(),
        )
    assert response.status_code == 200
    payload = response.json()
    assert payload["queued"] is True
    assert payload["skipped"] is None
    assert payload["job_id"]
    state = payload["llm_scoring"]
    assert state["last_status"] == ""
    assert state["last_error"] == ""
    assert state["retry_count"] == 0
    assert state["next_retry_at"] == ""
    assert state["hold_until"] == ""
    assert state["last_attempt_at"] == clock[0].isoformat(timespec="seconds")
    assert state["last_success_at"] == prior_success
    assert llm_scoring._held_after_failure() is False

    # A second retry while the job is already queued deduplicates without creating another job.
    second = llm_scoring.retry_llm_scoring()
    assert second["queued"] is False
    assert second["skipped"] == "already_running"
    assert second["job_id"] == payload["job_id"]
    queued_jobs = rows("SELECT id FROM jobs WHERE kind='llm_scores' AND status IN ('queued','running')")
    assert len(queued_jobs) == 1


def test_retry_llm_scoring_clears_exhausted_retry_hold(library, monkeypatch):
    from datetime import UTC, datetime, timedelta

    clock = [datetime(2026, 12, 29, 10, 0, 0, tzinfo=UTC)]
    monkeypatch.setattr(llm_scoring, "_utc_now", lambda: clock[0])

    for _ in range(llm_scoring.MAX_AUTO_RETRIES + 1):
        with pytest.raises(RuntimeError, match="HTTP 503"):
            refresh(api([], [], status=503))

    before = llm_scoring.safe_llm_scoring_settings()
    expected_hold = (
        clock[0] + timedelta(seconds=llm_scoring.RETRY_BACKOFF_SECONDS[-1])
    ).isoformat(timespec="seconds")
    assert before["last_status"] == "failed"
    assert before["retry_count"] == llm_scoring.MAX_AUTO_RETRIES
    assert before["hold_until"] == expected_hold

    result = llm_scoring.retry_llm_scoring()
    assert result["queued"] is True
    assert result["skipped"] is None
    assert result["job_id"]
    assert result["llm_scoring"]["retry_count"] == 0
    assert result["llm_scoring"]["hold_until"] == ""
    assert result["llm_scoring"]["last_status"] == ""


def test_retry_llm_scoring_respects_budget_pause_empty_work_and_unconfigured(
    library, monkeypatch
):
    from datetime import UTC, datetime
    from fastapi.testclient import TestClient
    from afterword_engine.main import app
    from auth_helpers import authenticated_headers

    clock = [datetime(2026, 12, 29, 10, 0, 0, tzinfo=UTC)]
    monkeypatch.setattr(llm_scoring, "_utc_now", lambda: clock[0])

    # Budget reached: keep monthly_budget_reached status and do not enqueue a job.
    monkeypatch.setattr(settings, "llm_scoring_monthly_budget_usd", 0.0)
    budget_result = llm_scoring.retry_llm_scoring()
    assert budget_result["queued"] is False
    assert budget_result["job_id"] is None
    assert budget_result["skipped"] == "monthly_budget_reached"
    assert budget_result["llm_scoring"]["last_status"] == "monthly_budget_reached"
    assert rows("SELECT 1 FROM jobs WHERE kind='llm_scores'") == []

    # Restore budget, trigger a 401 hold, remove pending books: retry still clears stale hold.
    monkeypatch.setattr(settings, "llm_scoring_monthly_budget_usd", 10.0)
    with pytest.raises(RuntimeError, match="HTTP 401"):
        refresh(api([], [], status=401))
    assert llm_scoring.safe_llm_scoring_settings()["hold_until"] != ""

    with transaction() as con:
        con.execute("DELETE FROM candidates")

    empty_result = llm_scoring.retry_llm_scoring()
    assert empty_result["queued"] is False
    assert empty_result["job_id"] is None
    assert empty_result["skipped"] == "nothing_pending"
    assert empty_result["llm_scoring"]["last_status"] == ""
    assert empty_result["llm_scoring"]["last_error"] == ""
    assert empty_result["llm_scoring"]["hold_until"] == ""
    assert rows("SELECT 1 FROM jobs WHERE kind='llm_scores'") == []

    # Unconfigured scoring returns HTTP 400 on the FastAPI route.
    monkeypatch.setattr(settings, "anthropic_api_key", "")
    with TestClient(app) as client:
        unconfigured = client.post(
            "/api/settings/llm-scoring/retry",
            headers=authenticated_headers(),
        )
    assert unconfigured.status_code == 400
    assert "not configured" in unconfigured.json()["detail"].lower()


