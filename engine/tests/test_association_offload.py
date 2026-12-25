"""Tests for offloading association SQLite I/O onto fenced worker threads."""

from __future__ import annotations

import asyncio
import socket
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest

from afterword_engine import associations, main, profiles
from afterword_engine.association_sources import common as assoc_common
from afterword_engine.association_sources.librarything import (
    LibraryThingClient,
    librarything_requests_today,
)
from afterword_engine.association_sources.openlibrary import (
    OPEN_LIBRARY_LISTS_PROVIDER,
    OpenLibraryClient,
)
from afterword_engine.associations import (
    Association,
    AssociationCache,
    RateLimiter,
    run_association_provider,
)
from afterword_engine.config import settings
from afterword_engine.database import (
    JobClaimError,
    RestoreEpochError,
    bind_restore_epoch,
    current_restore_epoch,
    database_lock,
    initialize,
    record_restore_epoch,
    row,
    rows,
    transaction,
)
from afterword_engine.tenancy import ProfileDeletedError, profile_database_path, profile_scope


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


class _DummyAsyncClient:
    def __init__(self, **_kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False


def _patch_pinned_http(monkeypatch: pytest.MonkeyPatch, payload_factory) -> None:
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )
    monkeypatch.setattr(assoc_common.httpx, "AsyncClient", _DummyAsyncClient)

    async def fake_send(_method, target, *, client=None, params=None, **_kwargs):
        response, payload = payload_factory(target, params or {})
        return response, payload

    monkeypatch.setattr(assoc_common, "send_pinned_json_async", fake_send)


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


def test_run_association_provider_does_not_stall_event_loop_under_write_lock(isolated_env):
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(id,title,author,rating,read_at,source) VALUES(1,'Seed','Author',5,'2025-01-01','goodreads')"
        )
    reads = [{"id": 1, "title": "Seed", "author": "Author", "rating": 5}]

    class SingleEdgeProvider:
        provider = "lock_test_provider"

        async def collect(self, _reads):
            return [
                Association(
                    provider=self.provider,
                    seed_read_id=1,
                    external_id="/works/OL999W",
                    title="Unblocked Book",
                    author="Unblocked Author",
                    source_url="https://openlibrary.org/works/OL999W",
                    rank=1,
                )
            ]

    db_path = profile_database_path()
    with _hold_sqlite_write_lock(db_path, hold_seconds=0.25):
        result, max_lag_ms, ticks = asyncio.run(
            _run_with_heartbeat_probe(
                run_association_provider(SingleEdgeProvider(), reads)
            )
        )

    assert result.status == "complete"
    assert result.persisted == 1
    assert ticks >= 15, f"Expected heartbeat to keep ticking while locked, got {ticks}"
    assert max_lag_ms < 80.0, f"Event loop stalled for {max_lag_ms:.2f} ms under write lock"


def test_openlibrary_client_get_json_does_not_stall_event_loop_under_write_lock(
    isolated_env, monkeypatch: pytest.MonkeyPatch
):
    _patch_pinned_http(
        monkeypatch,
        lambda _target, _params: (
            httpx.Response(200),
            {"docs": [{"key": "/works/OL1W", "title": "Found"}]},
        ),
    )
    cache = AssociationCache(max_entries=2)
    with transaction() as con:
        # Expired entry forces cache.get() to run a DELETE transaction;
        # extra rows force cache.put() to run eviction DELETEs.
        con.execute(
            "INSERT INTO association_cache(provider,cache_key,payload,fetched_at,expires_at) "
            "VALUES(?,?,?,?,?)",
            (
                OPEN_LIBRARY_LISTS_PROVIDER,
                "/search.json?q=test",
                '{"docs":[]}',
                "2020-01-01T00:00:00+00:00",
                "2020-01-02T00:00:00+00:00",
            ),
        )
        for idx in range(5):
            con.execute(
                "INSERT INTO association_cache(provider,cache_key,payload,fetched_at,expires_at) "
                "VALUES(?,?,?,?,?)",
                (
                    OPEN_LIBRARY_LISTS_PROVIDER,
                    f"/search.json?q=old-{idx}",
                    '{"docs":[]}',
                    f"2025-01-01T00:00:0{idx}+00:00",
                    "2099-01-01T00:00:00+00:00",
                ),
            )

    client = OpenLibraryClient(cache=cache, rate_limiter=RateLimiter(0), cache_ttl_seconds=3600)
    db_path = profile_database_path()
    with _hold_sqlite_write_lock(db_path, hold_seconds=0.25):
        payload, max_lag_ms, ticks = asyncio.run(
            _run_with_heartbeat_probe(client.get_json("/search.json", {"q": "test"}))
        )

    assert payload == {"docs": [{"key": "/works/OL1W", "title": "Found"}]}
    assert row(
        "SELECT COUNT(*) AS count FROM association_requests WHERE provider=? AND status='ok'",
        (OPEN_LIBRARY_LISTS_PROVIDER,),
    )["count"] == 1
    assert ticks >= 15, f"Expected heartbeat to keep ticking while locked, got {ticks}"
    assert max_lag_ms < 80.0, f"Event loop stalled for {max_lag_ms:.2f} ms under write lock"


def test_librarything_recommendations_does_not_stall_event_loop_under_write_lock(
    isolated_env, monkeypatch: pytest.MonkeyPatch
):
    _patch_pinned_http(
        monkeypatch,
        lambda _target, _params: (
            httpx.Response(200),
            {
                "request": [{"isbn": "9781111111111", "work": "w1"}],
                "recommendations": [{"rank": 1, "work": "w2", "isbns": ["9782222222222"]}],
            },
        ),
    )
    client = LibraryThingClient("lt-test-key", rate_limiter=RateLimiter(0))
    db_path = profile_database_path()
    with _hold_sqlite_write_lock(db_path, hold_seconds=0.25):
        payload, max_lag_ms, ticks = asyncio.run(
            _run_with_heartbeat_probe(client.recommendations(["9781111111111"]))
        )

    assert payload["recommendations"][0]["work"] == "w2"
    assert librarything_requests_today() == 1
    assert ticks >= 15, f"Expected heartbeat to keep ticking while locked, got {ticks}"
    assert max_lag_ms < 80.0, f"Event loop stalled for {max_lag_ms:.2f} ms under write lock"


@pytest.mark.usefixtures("google_books_key")
def test_preview_google_book_associations_does_not_stall_event_loop_under_write_lock(
    isolated_env, monkeypatch: pytest.MonkeyPatch
):
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(id,title,author,rating,read_at,source,isbn) "
            "VALUES(1,'Seed Book','Seed Author',5,'2025-01-01','goodreads','9781111111111')"
        )

    def _google_payload(target, _params):
        if target.original.path.endswith("/volumes"):
            return (
                httpx.Response(200, headers={"Cache-Control": "no-store"}),
                {
                    "items": [
                        {
                            "id": "seed-vol",
                            "volumeInfo": {
                                "title": "Seed Book",
                                "authors": ["Seed Author"],
                            },
                        }
                    ]
                },
            )
        return (
            httpx.Response(200, headers={"Cache-Control": "no-store"}),
            {
                "items": [
                    {
                        "id": "rec-vol",
                        "volumeInfo": {
                            "title": "Preview Recommendation",
                            "authors": ["Preview Author"],
                        },
                    }
                ]
            },
        )

    _patch_pinned_http(monkeypatch, _google_payload)

    input_loader_threads: list[int] = []
    real_loader = main._load_google_books_preview_inputs

    def _tracked_loader():
        input_loader_threads.append(threading.get_ident())
        return real_loader()

    monkeypatch.setattr(main, "_load_google_books_preview_inputs", _tracked_loader)

    loop_thread_id: int | None = None

    async def _invoke():
        nonlocal loop_thread_id
        loop_thread_id = threading.get_ident()
        return await _run_with_heartbeat_probe(main.preview_google_book_associations())

    db_path = profile_database_path()
    with _hold_sqlite_write_lock(db_path, hold_seconds=0.25):
        response, max_lag_ms, ticks = asyncio.run(_invoke())

    assert response["persistent"] is False
    assert response["count"] == 1
    assert response["results"][0]["title"] == "Preview Recommendation"
    assert input_loader_threads and input_loader_threads[0] != loop_thread_id
    assert ticks >= 15, f"Expected heartbeat to keep ticking while locked, got {ticks}"
    assert max_lag_ms < 80.0, f"Event loop stalled for {max_lag_ms:.2f} ms under write lock"


def test_offloaded_association_writes_preserve_profile_scope_isolation(
    isolated_env, monkeypatch: pytest.MonkeyPatch
):
    account_a = profiles.create_account("reader-a", f"cred-{uuid.uuid4().hex}")
    account_b = profiles.create_account("reader-b", f"cred-{uuid.uuid4().hex}")
    profile_a = account_a["profile_id"]
    profile_b = account_b["profile_id"]

    with profile_scope(profile_a):
        initialize(seed_demo=False)
        with transaction() as con:
            con.execute(
                "INSERT INTO reads(id,title,author,rating,read_at,source,isbn) "
                "VALUES(1,'Profile A Book','Author A',5,'2025-01-01','goodreads','9781111111111')"
            )
    with profile_scope(profile_b):
        initialize(seed_demo=False)

    _patch_pinned_http(
        monkeypatch,
        lambda target, _params: (
            httpx.Response(200),
            (
                {"request": [], "recommendations": []}
                if "multirecommendations" in target.original.path
                else {"docs": [{"key": "/works/OL1W"}]}
            ),
        ),
    )

    class ScopedProvider:
        provider = "scoped_provider"

        async def collect(self, _reads):
            ol = OpenLibraryClient(rate_limiter=RateLimiter(0))
            await ol.get_json("/search.json", {"q": "profile-a"})
            lt = LibraryThingClient("lt-key", rate_limiter=RateLimiter(0))
            await lt.recommendations(["9781111111111"])
            return [
                Association(
                    provider=self.provider,
                    seed_read_id=1,
                    external_id="/works/OL-A",
                    title="Profile A Recommendation",
                    author="Scoped Author",
                    source_url="https://openlibrary.org/works/OL-A",
                    rank=1,
                )
            ]

    async def _run_in_profile_a():
        with profile_scope(profile_a):
            reads = rows("SELECT * FROM reads ORDER BY id")
            return await run_association_provider(ScopedProvider(), reads)

    result = asyncio.run(_run_in_profile_a())
    assert result.persisted == 1

    with profile_scope(profile_a):
        assert row("SELECT COUNT(*) AS count FROM association_runs")["count"] == 1
        assert row("SELECT COUNT(*) AS count FROM association_evidence")["count"] == 1
        assert row("SELECT COUNT(*) AS count FROM association_cache")["count"] == 2
        assert row("SELECT COUNT(*) AS count FROM association_requests")["count"] == 2

    with profile_scope(profile_b):
        assert row("SELECT COUNT(*) AS count FROM association_runs")["count"] == 0
        assert row("SELECT COUNT(*) AS count FROM association_evidence")["count"] == 0
        assert row("SELECT COUNT(*) AS count FROM association_cache")["count"] == 0
        assert row("SELECT COUNT(*) AS count FROM association_requests")["count"] == 0


def test_run_association_provider_rejects_stale_restore_epoch_without_stale_finish(
    isolated_env,
):
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(id,title,author,rating,read_at,source) VALUES(1,'Seed','Author',5,'2025-01-01','goodreads')"
        )
    reads = [{"id": 1, "title": "Seed", "author": "Author", "rating": 5}]
    db_path = profile_database_path()
    initial_epoch = current_restore_epoch()

    class EpochBumpingProvider:
        provider = "epoch_provider"

        async def collect(self, _reads):
            record_restore_epoch(initial_epoch + 1, db_path)
            return [
                Association(
                    provider=self.provider,
                    seed_read_id=1,
                    external_id="/works/OL-STALE",
                    title="Stale Candidate",
                    author="Stale Author",
                    source_url="https://openlibrary.org/works/OL-STALE",
                    rank=1,
                )
            ]

    async def _run():
        with bind_restore_epoch(initial_epoch):
            return await run_association_provider(EpochBumpingProvider(), reads)

    with pytest.raises(RestoreEpochError):
        asyncio.run(_run())

    # No candidate or evidence persisted, and finish_association_run was NOT attempted.
    assert row("SELECT COUNT(*) AS count FROM association_evidence")["count"] == 0
    run_row = row("SELECT status, error FROM association_runs WHERE provider='epoch_provider'")
    assert run_row is not None
    assert run_row["status"] == "running"
    assert run_row["error"] is None


@pytest.mark.parametrize(
    "exc_cls",
    [RestoreEpochError, JobClaimError, ProfileDeletedError],
)
def test_run_association_provider_reraises_fence_errors_without_finish(
    isolated_env, monkeypatch: pytest.MonkeyPatch, exc_cls: type[Exception]
):
    finish_calls: list[Any] = []
    real_finish = associations.finish_association_run

    def _spy_finish(*args, **kwargs):
        finish_calls.append((args, kwargs))
        return real_finish(*args, **kwargs)

    monkeypatch.setattr(associations, "finish_association_run", _spy_finish)

    class FenceRaisingProvider:
        provider = "fence_provider"

        async def collect(self, _reads):
            raise exc_cls("fenced")

    with pytest.raises(exc_cls):
        asyncio.run(run_association_provider(FenceRaisingProvider(), []))

    assert finish_calls == []


def test_run_association_provider_records_failed_status_for_provider_errors(isolated_env):
    class FailingProvider:
        provider = "failing_provider"

        async def collect(self, _reads):
            raise RuntimeError("provider exploded")

    with pytest.raises(RuntimeError, match="provider exploded"):
        asyncio.run(run_association_provider(FailingProvider(), []))

    run_row = row("SELECT status, error FROM association_runs WHERE provider='failing_provider'")
    assert run_row is not None
    assert run_row["status"] == "failed"
    assert "provider exploded" in str(run_row["error"])


def test_run_association_provider_drains_write_stage_cleanly_on_cancellation(
    isolated_env, monkeypatch: pytest.MonkeyPatch
):
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(id,title,author,rating,read_at,source) VALUES(1,'Seed','Author',5,'2025-01-01','goodreads')"
        )
    reads = [{"id": 1, "title": "Seed", "author": "Author", "rating": 5}]

    entered_persist = threading.Event()
    release_persist = threading.Event()
    persist_exited = threading.Event()
    real_persist = associations.persist_associations

    def _slow_persist(items, *, run_id=None):
        entered_persist.set()
        release_persist.wait(timeout=5.0)
        try:
            return real_persist(items, run_id=run_id)
        finally:
            persist_exited.set()

    monkeypatch.setattr(associations, "persist_associations", _slow_persist)

    class SlowProvider:
        provider = "cancel_provider"

        async def collect(self, _reads):
            return [
                Association(
                    provider=self.provider,
                    seed_read_id=1,
                    external_id="/works/OL-CANCEL",
                    title="Drained Book",
                    author="Drained Author",
                    source_url="https://openlibrary.org/works/OL-CANCEL",
                    rank=1,
                )
            ]

    async def _exercise():
        task = asyncio.create_task(run_association_provider(SlowProvider(), reads))
        assert await asyncio.to_thread(entered_persist.wait, 5.0)
        task.cancel()
        await asyncio.sleep(0.02)
        # Task must still be draining while the worker thread has not exited.
        assert not task.done()
        release_persist.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert persist_exited.is_set()
        assert len(database_lock()._active_write_stages) == 0

    asyncio.run(_exercise())
