"""Tests for offloading digest SQLite I/O onto fenced worker threads."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from afterword_engine import digest, jobs as jobs_module, profiles
from afterword_engine.config import settings
from afterword_engine.database import (
    JobClaimError,
    RestoreEpochError,
    database_lock,
    initialize,
    row,
    transaction,
)
from afterword_engine.tenancy import (
    ProfileDeletedError,
    profile_database_path,
    profile_scope,
)


@pytest.fixture()
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    monkeypatch.setattr(settings, "backup_dir", str(tmp_path / "backups"))
    monkeypatch.setattr(settings, "enable_background_loops", False)
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)
    profiles.initialize_auth()
    if profiles.account_count() == 0:
        profiles.create_first_admin("owner", f"cred-{uuid.uuid4().hex}")
    initialize(seed_demo=False)
    yield tmp_path


@contextmanager
def _hold_sqlite_write_lock(db_path: Path, *, hold_seconds: float = 0.25):
    """Hold a SQLite BEGIN IMMEDIATE write lock on a background thread."""

    acquired = threading.Event()
    errors: list[BaseException] = []

    def _holder():
        try:
            con = sqlite3.connect(str(db_path), timeout=5.0)
            try:
                con.execute("BEGIN IMMEDIATE")
                acquired.set()
                time.sleep(hold_seconds)
                con.rollback()
            finally:
                con.close()
        except BaseException as exc:
            errors.append(exc)
            acquired.set()

    thread = threading.Thread(target=_holder, daemon=True)
    thread.start()
    assert acquired.wait(timeout=5.0), "Timed out acquiring SQLite write lock"
    try:
        yield
    finally:
        thread.join(timeout=5.0)
        if errors:
            raise errors[0]


async def _run_with_heartbeat_probe(coro, *, interval: float = 0.005):
    """Run ``coro`` alongside a 5 ms asyncio heartbeat probe."""

    max_lag_ms = 0.0
    ticks = 0
    stop = False

    async def _probe():
        nonlocal max_lag_ms, ticks
        loop = asyncio.get_running_loop()
        while not stop:
            started = loop.time()
            await asyncio.sleep(interval)
            lag_ms = max(0.0, (loop.time() - started - interval) * 1000.0)
            if lag_ms > max_lag_ms:
                max_lag_ms = lag_ms
            ticks += 1

    probe_task = asyncio.create_task(_probe())
    await asyncio.sleep(0)
    try:
        result = await coro
    finally:
        stop = True
        await probe_task
    return result, max_lag_ms, ticks


def _seed_candidate(
    title: str = "Offload Book",
    author: str = "Offload Author",
    score: float = 95.0,
) -> int:
    with transaction() as con:
        source_id = con.execute(
            "INSERT INTO sources(name,url,enabled) VALUES('Feed','https://example.invalid/feed',1)"
        ).lastrowid
        cid = con.execute(
            "INSERT INTO candidates(source_id,title,author,normalized_key,score,genres,status) "
            "VALUES(?,?,?,?,?,?,'recommended')",
            (source_id, title, author, title.casefold(), score, json.dumps([])),
        ).lastrowid
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id=?",
            (cid,),
        )
    assert cid is not None
    return int(cid)


def _digest_values(channels: str = "webhook") -> dict[str, str]:
    return {
        "digest_channels": channels,
        "digest_minimum_score": "0",
        "digest_maximum_books": "5",
        "digest_webhook_format": "json",
        "digest_app_url": "https://example.invalid",
    }


def test_send_digest_does_not_stall_event_loop_under_write_lock(
    isolated_env, monkeypatch: pytest.MonkeyPatch
):
    cid = _seed_candidate()
    sent: list[dict] = []

    async def fake_webhook(_config, payload):
        sent.append(payload)

    monkeypatch.setattr(digest, "_send_webhook", fake_webhook)

    prepare_threads: list[int] = []
    real_prepare = digest._prepare_send_digest_state

    def _tracked_prepare(*args, **kwargs):
        prepare_threads.append(threading.get_ident())
        return real_prepare(*args, **kwargs)

    monkeypatch.setattr(digest, "_prepare_send_digest_state", _tracked_prepare)

    loop_thread_id: int | None = None

    async def _invoke():
        nonlocal loop_thread_id
        loop_thread_id = threading.get_ident()
        return await _run_with_heartbeat_probe(digest.send_digest(_digest_values()))

    db_path = profile_database_path()
    with _hold_sqlite_write_lock(db_path, hold_seconds=0.25):
        result, max_lag_ms, ticks = asyncio.run(_invoke())

    assert result["status"] == "sent"
    assert result["items"] == 1
    assert len(sent) == 1
    assert prepare_threads and prepare_threads[0] != loop_thread_id
    assert row("SELECT COUNT(*) AS count FROM digest_items WHERE candidate_id=?", (cid,))["count"] == 1
    assert ticks >= 15, f"Expected heartbeat to keep ticking while locked, got {ticks}"
    assert max_lag_ms < 80.0, f"Event loop stalled for {max_lag_ms:.2f} ms under write lock"


def test_retry_delivery_does_not_stall_event_loop_under_write_lock(
    isolated_env, monkeypatch: pytest.MonkeyPatch
):
    cid = _seed_candidate()
    values = _digest_values()

    async def fail_webhook(_config, _payload):
        raise RuntimeError("temporary transport error")

    monkeypatch.setattr(digest, "_send_webhook", fail_webhook)
    first = asyncio.run(digest.send_digest(values))
    assert first["status"] == "failed"
    delivery_id = first["deliveries"][0]["id"]

    sent: list[dict] = []

    async def ok_webhook(_config, payload):
        sent.append(payload)

    monkeypatch.setattr(digest, "_send_webhook", ok_webhook)

    loader_threads: list[int] = []
    real_loader = digest._load_retry_delivery_state

    def _tracked_loader(*args, **kwargs):
        loader_threads.append(threading.get_ident())
        return real_loader(*args, **kwargs)

    monkeypatch.setattr(digest, "_load_retry_delivery_state", _tracked_loader)

    loop_thread_id: int | None = None

    async def _invoke():
        nonlocal loop_thread_id
        loop_thread_id = threading.get_ident()
        return await _run_with_heartbeat_probe(digest.retry_delivery(delivery_id, values))

    db_path = profile_database_path()
    with _hold_sqlite_write_lock(db_path, hold_seconds=0.25):
        result, max_lag_ms, ticks = asyncio.run(_invoke())

    assert result == {"id": delivery_id, "status": "sent"}
    assert len(sent) == 1
    assert loader_threads and loader_threads[0] != loop_thread_id
    delivery_row = row("SELECT status, attempts FROM notification_deliveries WHERE id=?", (delivery_id,))
    assert delivery_row is not None
    assert delivery_row["status"] == "sent"
    assert delivery_row["attempts"] == 2
    assert row("SELECT COUNT(*) AS count FROM digest_items WHERE candidate_id=?", (cid,))["count"] == 1
    assert ticks >= 15, f"Expected heartbeat to keep ticking while locked, got {ticks}"
    assert max_lag_ms < 80.0, f"Event loop stalled for {max_lag_ms:.2f} ms under write lock"


def test_send_digest_rejects_lost_job_lease_without_recording_delivery_or_period(
    isolated_env, monkeypatch: pytest.MonkeyPatch
):
    _seed_candidate()
    now_iso = jobs_module.now()
    with transaction() as con:
        con.execute(
            "INSERT INTO jobs(id,kind,status,started_at,heartbeat_at,lease_token,attempts) "
            "VALUES('job-digest','digest','running',?,?,'lease-1',1)",
            (now_iso, now_iso),
        )

    async def lease_losing_webhook(_config, _payload):
        with transaction() as con:
            con.execute(
                "UPDATE jobs SET lease_token='lease-2' WHERE id='job-digest'"
            )

    monkeypatch.setattr(digest, "_send_webhook", lease_losing_webhook)

    async def _run():
        with jobs_module.bind_job_claim("job-digest", "lease-1"):
            return await digest.send_digest(_digest_values())

    with pytest.raises(JobClaimError):
        asyncio.run(_run())

    delivery_row = row(
        "SELECT status, attempts, error FROM notification_deliveries WHERE channel='webhook'"
    )
    assert delivery_row is not None
    assert delivery_row["status"] == "pending"
    assert delivery_row["attempts"] == 0
    assert delivery_row["error"] is None
    assert row("SELECT COUNT(*) AS count FROM digest_items")["count"] == 0
    last_period_row = row("SELECT value FROM settings WHERE key='digest_last_period'")
    assert (last_period_row["value"] if last_period_row else "") == ""


def test_retry_delivery_rejects_lost_job_lease_without_overwriting_status(
    isolated_env, monkeypatch: pytest.MonkeyPatch
):
    _seed_candidate()
    values = _digest_values()

    async def fail_webhook(_config, _payload):
        raise RuntimeError("initial failure")

    monkeypatch.setattr(digest, "_send_webhook", fail_webhook)
    first = asyncio.run(digest.send_digest(values))
    assert first["status"] == "failed"
    delivery_id = first["deliveries"][0]["id"]

    now_iso = jobs_module.now()
    with transaction() as con:
        con.execute(
            "INSERT INTO jobs(id,kind,status,started_at,heartbeat_at,lease_token,attempts) "
            "VALUES('job-retry','notification_retry:test','running',?,?,'lease-r1',1)",
            (now_iso, now_iso),
        )

    async def lease_losing_webhook(_config, _payload):
        with transaction() as con:
            con.execute(
                "UPDATE jobs SET lease_token='lease-r2' WHERE id='job-retry'"
            )

    monkeypatch.setattr(digest, "_send_webhook", lease_losing_webhook)

    async def _run():
        with jobs_module.bind_job_claim("job-retry", "lease-r1"):
            return await digest.retry_delivery(delivery_id, values)

    with pytest.raises(JobClaimError):
        asyncio.run(_run())

    delivery_row = row(
        "SELECT status, attempts, error FROM notification_deliveries WHERE id=?",
        (delivery_id,),
    )
    assert delivery_row is not None
    assert delivery_row["status"] == "failed"
    assert delivery_row["attempts"] == 1
    assert "initial failure" in str(delivery_row["error"])
    assert row("SELECT COUNT(*) AS count FROM digest_items")["count"] == 0


@pytest.mark.parametrize(
    "exc_cls",
    [RestoreEpochError, JobClaimError, ProfileDeletedError],
)
def test_send_digest_reraises_fence_errors_across_gather_without_marking_period_sent(
    isolated_env, monkeypatch: pytest.MonkeyPatch, exc_cls: type[Exception]
):
    _seed_candidate()
    result_calls: list[tuple[Any, ...]] = []
    mark_calls: list[tuple[Any, ...]] = []
    real_delivery_result = digest._delivery_result
    real_mark_period_sent = digest._mark_period_sent

    def _spy_delivery_result(*args, **kwargs):
        result_calls.append((args, kwargs))
        return real_delivery_result(*args, **kwargs)

    def _spy_mark_period_sent(*args, **kwargs):
        mark_calls.append((args, kwargs))
        return real_mark_period_sent(*args, **kwargs)

    monkeypatch.setattr(digest, "_delivery_result", _spy_delivery_result)
    monkeypatch.setattr(digest, "_mark_period_sent", _spy_mark_period_sent)

    async def ok_discord(_config, _payload):
        return None

    async def fenced_webhook(_config, _payload):
        raise exc_cls("fenced")

    monkeypatch.setattr(digest, "_send_discord", ok_discord)
    monkeypatch.setattr(digest, "_send_webhook", fenced_webhook)

    with pytest.raises(exc_cls):
        asyncio.run(digest.send_digest(_digest_values(channels="discord,webhook")))

    assert mark_calls == []
    assert not any(args[1] is False for args, _kwargs in result_calls)
    assert row("SELECT COUNT(*) AS count FROM digest_items")["count"] == 0


@pytest.mark.parametrize(
    "exc_cls",
    [RestoreEpochError, JobClaimError, ProfileDeletedError],
)
def test_send_digest_test_channel_reraises_fence_errors(
    isolated_env, monkeypatch: pytest.MonkeyPatch, exc_cls: type[Exception]
):
    async def fenced_webhook(_config, _payload):
        raise exc_cls("fenced")

    monkeypatch.setattr(digest, "_send_webhook", fenced_webhook)

    with pytest.raises(exc_cls):
        asyncio.run(digest.send_digest(_digest_values(), test_channel="webhook"))


@pytest.mark.parametrize(
    "exc_cls",
    [RestoreEpochError, JobClaimError, ProfileDeletedError],
)
def test_retry_delivery_reraises_fence_errors_without_recording_failure(
    isolated_env, monkeypatch: pytest.MonkeyPatch, exc_cls: type[Exception]
):
    _seed_candidate()
    values = _digest_values()

    async def fail_webhook(_config, _payload):
        raise RuntimeError("first error")

    monkeypatch.setattr(digest, "_send_webhook", fail_webhook)
    first = asyncio.run(digest.send_digest(values))
    assert first["status"] == "failed"
    delivery_id = first["deliveries"][0]["id"]

    result_calls: list[tuple[Any, ...]] = []
    mark_calls: list[tuple[Any, ...]] = []
    monkeypatch.setattr(
        digest, "_delivery_result", lambda *args, **kwargs: result_calls.append((args, kwargs))
    )
    monkeypatch.setattr(
        digest, "_mark_period_sent", lambda *args, **kwargs: mark_calls.append((args, kwargs))
    )

    async def fenced_webhook(_config, _payload):
        raise exc_cls("fenced")

    monkeypatch.setattr(digest, "_send_webhook", fenced_webhook)

    with pytest.raises(exc_cls):
        asyncio.run(digest.retry_delivery(delivery_id, values))

    assert result_calls == []
    assert mark_calls == []


def test_offloaded_digest_writes_preserve_profile_scope_isolation(
    isolated_env, monkeypatch: pytest.MonkeyPatch
):
    account_a = profiles.create_account("digest-a", f"cred-{uuid.uuid4().hex}")
    account_b = profiles.create_account("digest-b", f"cred-{uuid.uuid4().hex}")
    profile_a = account_a["profile_id"]
    profile_b = account_b["profile_id"]

    with profile_scope(profile_a):
        initialize(seed_demo=False)
        _seed_candidate(title="Profile A Pick", author="Author A")
    with profile_scope(profile_b):
        initialize(seed_demo=False)

    values = _digest_values()

    async def fail_once(_config, _payload):
        raise RuntimeError("temporary failure")

    monkeypatch.setattr(digest, "_send_webhook", fail_once)

    async def _run_send_in_profile_a():
        with profile_scope(profile_a):
            return await digest.send_digest(values)

    first = asyncio.run(_run_send_in_profile_a())
    assert first["status"] == "failed"
    delivery_id = first["deliveries"][0]["id"]

    async def ok_webhook(_config, _payload):
        return None

    monkeypatch.setattr(digest, "_send_webhook", ok_webhook)

    async def _run_retry_in_profile_a():
        with profile_scope(profile_a):
            return await digest.retry_delivery(delivery_id, values)

    retried = asyncio.run(_run_retry_in_profile_a())
    assert retried == {"id": delivery_id, "status": "sent"}

    with profile_scope(profile_a):
        assert row("SELECT COUNT(*) AS count FROM notification_deliveries WHERE status='sent'")["count"] == 1
        assert row("SELECT COUNT(*) AS count FROM digest_items")["count"] == 1

    with profile_scope(profile_b):
        assert row("SELECT COUNT(*) AS count FROM notification_deliveries")["count"] == 0
        assert row("SELECT COUNT(*) AS count FROM digest_items")["count"] == 0


def test_send_digest_drains_fenced_write_stage_cleanly_on_cancellation(
    isolated_env, monkeypatch: pytest.MonkeyPatch
):
    _seed_candidate()

    async def ok_webhook(_config, _payload):
        return None

    monkeypatch.setattr(digest, "_send_webhook", ok_webhook)

    entered_result = threading.Event()
    release_result = threading.Event()
    result_exited = threading.Event()
    real_delivery_result = digest._delivery_result

    def _slow_delivery_result(delivery_id: str, success: bool, error: str | None = None):
        entered_result.set()
        release_result.wait(timeout=5.0)
        try:
            return real_delivery_result(delivery_id, success, error)
        finally:
            result_exited.set()

    monkeypatch.setattr(digest, "_delivery_result", _slow_delivery_result)

    async def _exercise():
        task = asyncio.create_task(digest.send_digest(_digest_values()))
        assert await asyncio.to_thread(entered_result.wait, 5.0)
        task.cancel()
        await asyncio.sleep(0.02)
        assert not task.done()
        release_result.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert result_exited.is_set()
        assert len(database_lock()._active_write_stages) == 0

    asyncio.run(_exercise())


def test_send_digest_reads_anniversaries_off_the_event_loop(isolated_env, monkeypatch):
    _seed_candidate()
    reader_threads: list[threading.Thread] = []

    def record(_config, **_kwargs):
        reader_threads.append(threading.current_thread())
        return []

    async def fake_send(*_args, **_kwargs):
        return None

    monkeypatch.setattr(digest, "_reading_anniversaries", record)
    monkeypatch.setattr(digest, "_send_webhook", fake_send)

    asyncio.run(digest.send_digest(_digest_values()))

    assert reader_threads
    assert threading.main_thread() not in reader_threads
