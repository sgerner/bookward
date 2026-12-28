"""Tests for bounded concurrent per-profile dispatching in worker_loop."""

from __future__ import annotations

import asyncio
from pathlib import Path
import threading
import time

from fastapi.testclient import TestClient
import pytest

from afterword_engine import jobs as jobs_module
from afterword_engine import main as main_module
from afterword_engine import profiles
from afterword_engine.config import Settings, settings
from afterword_engine.database import (
    RestoreEpochError,
    _CURRENT_WRITE_STAGE,
    connect,
    database_lock,
    initialize,
)
from afterword_engine.jobs import (
    DEFAULT_WORKER_MAX_CONCURRENCY,
    enqueue_job,
    run_fenced_write_stage,
    worker_loop,
)
from afterword_engine.main import app
from afterword_engine.tenancy import current_profile_id, profile_scope


def _setup_profiles(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, count: int
) -> list[str]:
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)
    profiles.initialize_auth()
    profiles.create_first_admin("admin", "admin-password-long-enough")
    created: list[str] = []
    for idx in range(count):
        account = profiles.create_account(
            f"user_{idx}", f"user-password-{idx}-long-enough"
        )
        created.append(account["profile_id"])
    ordered = [pid for pid in profiles.profile_ids() if pid in created]
    for pid in profiles.profile_ids():
        with profile_scope(pid):
            initialize(seed_demo=False)
    return ordered


def _job_statuses(profile_id: str) -> dict[str, str]:
    with profile_scope(profile_id), connect() as con:
        rows = con.execute("SELECT id, status FROM jobs").fetchall()
    return {str(r["id"]): str(r["status"]) for r in rows}


def test_worker_max_concurrency_setting_defaults_reads_env_and_clamps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("AFTERWORD_WORKER_MAX_CONCURRENCY", raising=False)
    assert DEFAULT_WORKER_MAX_CONCURRENCY == 4
    assert Settings().worker_max_concurrency == 4

    monkeypatch.setenv("AFTERWORD_WORKER_MAX_CONCURRENCY", "7")
    assert Settings().worker_max_concurrency == 7

    monkeypatch.setenv("AFTERWORD_WORKER_MAX_CONCURRENCY", "0")
    assert Settings().worker_max_concurrency == 1

    monkeypatch.setenv("AFTERWORD_WORKER_MAX_CONCURRENCY", "-5")
    assert Settings().worker_max_concurrency == 1

    # Verify _engine_lifespan passes settings.worker_max_concurrency to worker_loop.
    monkeypatch.setattr(settings, "db", str(tmp_path / "lifespan.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.setattr(settings, "enable_background_loops", True)
    monkeypatch.setattr(settings, "worker_max_concurrency", 3)
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)

    captured_max_concurrency: list[int | None] = []

    async def fake_worker_loop(
        _handler, stop: asyncio.Event, *, max_concurrency: int | None = None
    ) -> None:
        captured_max_concurrency.append(max_concurrency)
        await stop.wait()

    async def noop_scheduler(stop: asyncio.Event) -> None:
        await stop.wait()

    monkeypatch.setattr(main_module, "worker_loop", fake_worker_loop)
    for name in (
        "source_scheduler_loop",
        "digest_scheduler_loop",
        "goodreads_rss_scheduler_loop",
        "backup_scheduler_loop",
    ):
        monkeypatch.setattr(main_module, name, noop_scheduler)

    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200

    assert captured_max_concurrency == [3]


def test_worker_loop_runs_fast_profile_concurrently_with_slow_profile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    profile_a, profile_b = _setup_profiles(tmp_path, monkeypatch, count=2)
    with profile_scope(profile_a):
        job_a = enqueue_job("sync", dedupe=False)
    with profile_scope(profile_b):
        job_b = enqueue_job("score", dedupe=False)

    async def run() -> None:
        stop = asyncio.Event()
        slow_started = asyncio.Event()
        fast_finished = asyncio.Event()
        events: list[tuple[str, str]] = []
        completed = 0

        async def handler(kind: str):
            nonlocal completed
            pid = current_profile_id()
            assert pid in (profile_a, profile_b)
            events.append((pid, f"start:{kind}"))
            if pid == profile_a:
                slow_started.set()
                await asyncio.wait_for(fast_finished.wait(), timeout=5.0)
            else:
                await asyncio.wait_for(slow_started.wait(), timeout=5.0)
                await asyncio.sleep(0.01)
                fast_finished.set()
            events.append((pid, f"end:{kind}"))
            completed += 1
            if completed == 2:
                stop.set()
            return {"profile": pid}

        await asyncio.wait_for(worker_loop(handler, stop), timeout=10.0)
        assert events.index((profile_b, "end:score")) < events.index(
            (profile_a, "end:sync")
        )

    asyncio.run(run())
    assert _job_statuses(profile_a)[job_a] == "complete"
    assert _job_statuses(profile_b)[job_b] == "complete"


def test_worker_loop_serializes_jobs_within_same_profile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (profile_a,) = _setup_profiles(tmp_path, monkeypatch, count=1)
    with profile_scope(profile_a):
        job_1 = enqueue_job("sync", dedupe=False)
        job_2 = enqueue_job("score", dedupe=False)

    async def run() -> None:
        stop = asyncio.Event()
        active_for_profile = 0
        peak_for_profile = 0
        timeline: list[tuple[str, str]] = []
        completed = 0

        async def handler(kind: str):
            nonlocal active_for_profile, peak_for_profile, completed
            assert current_profile_id() == profile_a
            active_for_profile += 1
            peak_for_profile = max(peak_for_profile, active_for_profile)
            timeline.append(("start", kind))
            await asyncio.sleep(0.05)
            timeline.append(("end", kind))
            active_for_profile -= 1
            completed += 1
            if completed == 2:
                stop.set()
            return {"ok": True}

        await asyncio.wait_for(
            worker_loop(handler, stop, max_concurrency=4), timeout=10.0
        )
        assert peak_for_profile == 1
        assert len(timeline) == 4
        assert timeline[0][0] == "start"
        assert timeline[1] == ("end", timeline[0][1])
        assert timeline[2][0] == "start"
        assert timeline[3] == ("end", timeline[2][1])

    asyncio.run(run())
    statuses = _job_statuses(profile_a)
    assert statuses[job_1] == "complete"
    assert statuses[job_2] == "complete"


def test_worker_loop_enforces_global_cap_and_round_robin_fairness(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    profile_list = _setup_profiles(tmp_path, monkeypatch, count=4)
    # Give every profile a job, plus a second job on the first profile so we
    # verify round-robin dispatches profiles 3 and 4 rather than starving them.
    job_ids: dict[str, list[str]] = {}
    for idx, pid in enumerate(profile_list):
        with profile_scope(pid):
            j1 = enqueue_job("sync", dedupe=False)
            job_ids[pid] = [j1]
            if idx == 0:
                j2 = enqueue_job("score", dedupe=False)
                job_ids[pid].append(j2)

    async def run() -> None:
        stop = asyncio.Event()
        active_total = 0
        peak_total = 0
        start_order: list[str] = []
        completed = 0
        total_jobs = sum(len(ids) for ids in job_ids.values())
        first_pair = asyncio.Event()

        async def handler(_kind: str):
            nonlocal active_total, peak_total, completed
            pid = current_profile_id()
            assert pid is not None
            active_total += 1
            peak_total = max(peak_total, active_total)
            start_order.append(pid)
            # Wait for the second profile to start before freeing either
            # worker. A slow database claim should not serialize the test.
            if active_total == 2:
                first_pair.set()
            try:
                await asyncio.wait_for(first_pair.wait(), timeout=5)
            except TimeoutError:
                stop.set()
                raise
            finally:
                active_total -= 1
            completed += 1
            if completed >= total_jobs:
                stop.set()
            return {"ok": True}

        await asyncio.wait_for(
            worker_loop(handler, stop, max_concurrency=2), timeout=10.0
        )
        assert peak_total == 2
        # All four distinct profiles must start before the first profile runs its second job.
        assert set(start_order[:4]) == set(profile_list)

    asyncio.run(run())
    for pid, ids in job_ids.items():
        statuses = _job_statuses(pid)
        for jid in ids:
            assert statuses[jid] == "complete"


def test_worker_loop_fencing_isolation_quiesce_and_restore_epoch_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    profile_a, profile_b = _setup_profiles(tmp_path, monkeypatch, count=2)
    monkeypatch.setattr(jobs_module, "JOB_STOP_GRACE_SECONDS", 0.05)
    with profile_scope(profile_a):
        job_a = enqueue_job("sync", dedupe=False)
    with profile_scope(profile_b):
        job_b = enqueue_job("score", dedupe=False)

    # Part 1: database_lock().quiesce() on Profile A cancels and drains Profile A's
    # write stage while Profile B continues and completes uninterrupted.
    async def run_quiesce_isolation() -> None:
        stop = asyncio.Event()
        a_in_stage = asyncio.Event()
        b_started = asyncio.Event()
        stage_cancelled = threading.Event()
        b_completed = asyncio.Event()
        quiesce_done = asyncio.Event()

        async def handler(_kind: str):
            pid = current_profile_id()
            if pid == profile_a:
                loop = asyncio.get_running_loop()

                def blocking_write_stage() -> None:
                    stage = _CURRENT_WRITE_STAGE.get()
                    assert stage is not None
                    loop.call_soon_threadsafe(a_in_stage.set)
                    stage.cancelled.wait(timeout=5.0)
                    stage_cancelled.set()

                await run_fenced_write_stage(blocking_write_stage)
                return {"profile": pid}
            b_started.set()
            await asyncio.wait_for(quiesce_done.wait(), timeout=5.0)
            b_completed.set()
            return {"profile": pid}

        worker = asyncio.create_task(worker_loop(handler, stop, max_concurrency=2))
        try:
            await asyncio.wait_for(a_in_stage.wait(), timeout=5.0)
            await asyncio.wait_for(b_started.wait(), timeout=5.0)

            def quiesce_profile_a() -> None:
                with profile_scope(profile_a), database_lock().quiesce(timeout=5.0):
                    assert stage_cancelled.is_set()

            await asyncio.to_thread(quiesce_profile_a)
            quiesce_done.set()
            await asyncio.wait_for(b_completed.wait(), timeout=5.0)
            # Wait briefly for Profile B's completion write to commit before stopping.
            for _ in range(50):
                if _job_statuses(profile_b)[job_b] == "complete":
                    break
                await asyncio.sleep(0.02)
        finally:
            stop.set()
            await asyncio.wait_for(worker, timeout=5.0)

    asyncio.run(run_quiesce_isolation())
    assert _job_statuses(profile_b)[job_b] == "complete"
    assert _job_statuses(profile_a)[job_a] == "queued"

    # Part 2: RestoreEpochError on Profile A does not disrupt Profile B.
    with profile_scope(profile_b):
        job_b2 = enqueue_job("score", dedupe=False)

    async def run_restore_epoch_isolation() -> None:
        stop = asyncio.Event()
        a_raised = asyncio.Event()
        b_finished = asyncio.Event()

        async def handler(_kind: str):
            pid = current_profile_id()
            if pid == profile_a:
                a_raised.set()
                raise RestoreEpochError("simulated restore epoch mismatch")
            await asyncio.wait_for(a_raised.wait(), timeout=5.0)
            await asyncio.sleep(0.02)
            b_finished.set()
            return {"profile": pid}

        worker = asyncio.create_task(worker_loop(handler, stop, max_concurrency=2))
        try:
            await asyncio.wait_for(b_finished.wait(), timeout=5.0)
            for _ in range(50):
                if _job_statuses(profile_b)[job_b2] == "complete":
                    break
                await asyncio.sleep(0.02)
        finally:
            stop.set()
            await asyncio.wait_for(worker, timeout=5.0)

    asyncio.run(run_restore_epoch_isolation())
    assert _job_statuses(profile_b)[job_b2] == "complete"


def test_worker_loop_drains_multiple_profiles_in_parallel_on_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    profile_list = _setup_profiles(tmp_path, monkeypatch, count=3)
    monkeypatch.setattr(jobs_module, "JOB_STOP_GRACE_SECONDS", 0.2)
    job_ids: dict[str, str] = {}
    for pid in profile_list:
        with profile_scope(pid):
            job_ids[pid] = enqueue_job("sync", dedupe=False)

    async def run() -> float:
        stop = asyncio.Event()
        started_profiles: set[str] = set()
        all_started = asyncio.Event()

        async def handler(_kind: str):
            pid = current_profile_id()
            assert pid is not None
            started_profiles.add(pid)
            if len(started_profiles) == 3:
                all_started.set()
            await asyncio.Event().wait()

        worker = asyncio.create_task(worker_loop(handler, stop, max_concurrency=4))
        await asyncio.wait_for(all_started.wait(), timeout=5.0)
        stop_started = time.monotonic()
        stop.set()
        await asyncio.wait_for(worker, timeout=5.0)
        return time.monotonic() - stop_started

    elapsed = asyncio.run(run())
    # Three sequential 0.2s grace windows would take >= 0.6s; parallel drain completes in ~0.2s.
    assert elapsed < 0.6
    for pid, jid in job_ids.items():
        assert _job_statuses(pid)[jid] == "queued"


def test_worker_loop_forced_cancellation_drains_all_active_profiles(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    profile_list = _setup_profiles(tmp_path, monkeypatch, count=2)
    job_ids: dict[str, str] = {}
    for pid in profile_list:
        with profile_scope(pid):
            job_ids[pid] = enqueue_job("sync", dedupe=False)

    async def run() -> None:
        stop = asyncio.Event()
        started: set[str] = set()
        all_started = asyncio.Event()
        cancelled_profiles: set[str] = set()

        async def handler(_kind: str):
            pid = current_profile_id()
            assert pid is not None
            started.add(pid)
            if len(started) == 2:
                all_started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled_profiles.add(pid)
                raise

        worker = asyncio.create_task(worker_loop(handler, stop, max_concurrency=2))
        await asyncio.wait_for(all_started.wait(), timeout=5.0)
        worker.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(worker, timeout=5.0)
        assert cancelled_profiles == set(profile_list)

    asyncio.run(run())
    for pid, jid in job_ids.items():
        assert _job_statuses(pid)[jid] == "queued"
