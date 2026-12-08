import asyncio
import uuid

import pytest

from afterword_engine import backups, profiles
from afterword_engine.config import settings
from afterword_engine.database import (
    current_restore_epoch,
    database_lock,
    initialize,
    row,
    transaction,
)
from afterword_engine.jobs import enqueue_job, worker_loop
from afterword_engine.tenancy import current_profile_id, profile_scope


def _fresh_cred() -> str:
    return f"cred-{uuid.uuid4().hex}"


@pytest.fixture
def isolated_env(tmp_path, monkeypatch):
    db_path = tmp_path / "data" / "afterword.db"
    backup_dir = tmp_path / "backups"
    monkeypatch.setattr(settings, "db", str(db_path))
    monkeypatch.setattr(settings, "backup_dir", str(backup_dir))
    monkeypatch.setattr(settings, "source_sync_interval_hours", 24)
    profiles.initialize_auth()
    return tmp_path


@pytest.mark.parametrize("invalid_limit", [0, -1, False, True])
def test_worker_loop_rejects_invalid_max_concurrent_profiles(invalid_limit):
    """Passing 0, negative, or boolean values to max_concurrent_profiles fails
    explicitly instead of falling back to the default via truthiness.
    """
    async def noop_handler(kind: str):
        return {"kind": kind}

    async def run():
        stop = asyncio.Event()
        stop.set()
        with pytest.raises(ValueError, match="worker_max_concurrent_profiles must be >= 1"):
            await worker_loop(
                noop_handler, stop, max_concurrent_profiles=invalid_limit
            )

    asyncio.run(run())


def test_worker_loop_rejects_zero_from_settings(monkeypatch):
    """Setting settings.worker_max_concurrent_profiles = 0 fails explicitly in
    worker_loop instead of silently mapping 0 to 4.
    """
    monkeypatch.setattr(settings, "worker_max_concurrent_profiles", 0)

    async def noop_handler(kind: str):
        return {"kind": kind}

    async def run():
        stop = asyncio.Event()
        stop.set()
        with pytest.raises(ValueError, match="worker_max_concurrent_profiles must be >= 1"):
            await worker_loop(noop_handler, stop)

    asyncio.run(run())


def test_worker_loop_runs_multiple_profiles_concurrently_with_per_profile_serialization(
    isolated_env, monkeypatch
):
    """Profile B completes its queued jobs without waiting for Profile A's long sync,
    while Profile A's own two queued jobs still execute strictly sequentially and
    overall concurrency respects max_concurrent_profiles.
    """
    alice = profiles.create_account("conc-alice", _fresh_cred())
    bob = profiles.create_account("conc-bob", _fresh_cred())
    carol = profiles.create_account("conc-carol", _fresh_cred())

    for acct in (alice, bob, carol):
        with profile_scope(acct["profile_id"]):
            initialize(seed_demo=False)

    with profile_scope(alice["profile_id"]):
        alice_sync_id = enqueue_job("sync")
        alice_score_id = enqueue_job("score")
    with profile_scope(bob["profile_id"]):
        bob_digest_id = enqueue_job("digest")
    with profile_scope(carol["profile_id"]):
        carol_score_id = enqueue_job("score")

    monkeypatch.setattr(
        profiles,
        "profile_ids",
        lambda: [alice["profile_id"], bob["profile_id"], carol["profile_id"]],
    )

    alice_sync_started = asyncio.Event()
    alice_sync_release = asyncio.Event()
    bob_digest_done = asyncio.Event()
    carol_score_done = asyncio.Event()
    alice_score_done = asyncio.Event()

    active_by_profile: dict[str, int] = {}
    max_per_profile: dict[str, int] = {}
    total_active = 0
    peak_total_active = 0
    events: list[str] = []

    async def handler(kind: str):
        nonlocal total_active, peak_total_active
        pid = current_profile_id()
        assert pid is not None
        active_by_profile[pid] = active_by_profile.get(pid, 0) + 1
        max_per_profile[pid] = max(max_per_profile.get(pid, 0), active_by_profile[pid])
        total_active += 1
        peak_total_active = max(peak_total_active, total_active)
        try:
            events.append(f"start:{pid}:{kind}")
            if pid == alice["profile_id"] and kind == "sync":
                alice_sync_started.set()
                await alice_sync_release.wait()
            elif pid == bob["profile_id"] and kind == "digest":
                await asyncio.sleep(0.02)
                bob_digest_done.set()
            elif pid == carol["profile_id"] and kind == "score":
                await asyncio.sleep(0.02)
                carol_score_done.set()
            elif pid == alice["profile_id"] and kind == "score":
                alice_score_done.set()
            events.append(f"done:{pid}:{kind}")
            return {"profile": pid, "kind": kind}
        finally:
            active_by_profile[pid] -= 1
            total_active -= 1

    async def run():
        stop = asyncio.Event()
        worker = asyncio.create_task(
            worker_loop(handler, stop, max_concurrent_profiles=2)
        )
        try:
            await asyncio.wait_for(alice_sync_started.wait(), timeout=2.0)
            # Bob and Carol MUST both finish while Alice's long sync is still blocked!
            await asyncio.wait_for(bob_digest_done.wait(), timeout=2.0)
            await asyncio.wait_for(carol_score_done.wait(), timeout=2.0)
            # Alice's second job (score) must NOT have started while Alice's sync is still active.
            assert not alice_score_done.is_set()
            assert f"start:{alice['profile_id']}:score" not in events

            alice_sync_release.set()
            await asyncio.wait_for(alice_score_done.wait(), timeout=2.0)
        finally:
            stop.set()
            await asyncio.wait_for(worker, timeout=3.0)

    asyncio.run(run())

    assert peak_total_active == 2
    assert all(count == 1 for count in max_per_profile.values())
    with profile_scope(alice["profile_id"]):
        assert row("SELECT status FROM jobs WHERE id=?", (alice_sync_id,))["status"] == "complete"
        assert row("SELECT status FROM jobs WHERE id=?", (alice_score_id,))["status"] == "complete"
    with profile_scope(bob["profile_id"]):
        assert row("SELECT status FROM jobs WHERE id=?", (bob_digest_id,))["status"] == "complete"
    with profile_scope(carol["profile_id"]):
        assert row("SELECT status FROM jobs WHERE id=?", (carol_score_id,))["status"] == "complete"


def test_single_worker_loop_restore_epoch_aborts_only_target_profile(
    isolated_env, monkeypatch
):
    """Inside a single concurrent worker_loop, quiescing/restoring Profile A aborts
    only Profile A's active task and releases its database_lock() and heartbeat thread
    without disrupting Profile B's active job.
    """
    alice = profiles.create_account("iso-alice", _fresh_cred())
    bob = profiles.create_account("iso-bob", _fresh_cred())
    with profile_scope(alice["profile_id"]):
        initialize(seed_demo=False)
        alice_backup = backups.create_backup()
        alice_job_id = enqueue_job("sync")
    with profile_scope(bob["profile_id"]):
        initialize(seed_demo=False)
        bob_job_id = enqueue_job("digest")

    monkeypatch.setattr(
        profiles,
        "profile_ids",
        lambda: [alice["profile_id"], bob["profile_id"]],
    )

    alice_started = asyncio.Event()
    alice_cancelled = asyncio.Event()
    alice_hold = asyncio.Event()
    bob_started = asyncio.Event()
    bob_release = asyncio.Event()
    bob_finished = asyncio.Event()

    async def handler(kind: str):
        pid = current_profile_id()
        if pid == alice["profile_id"]:
            alice_started.set()
            try:
                await alice_hold.wait()
            except asyncio.CancelledError:
                alice_cancelled.set()
                raise
            return {"owner": "alice"}
        assert pid == bob["profile_id"]
        bob_started.set()
        await bob_release.wait()
        with transaction() as con:
            con.execute(
                "INSERT INTO reads(title,author,source) VALUES('Bob Intact','Bob','test')"
            )
        bob_finished.set()
        return {"owner": "bob"}

    async def run():
        stop = asyncio.Event()
        worker = asyncio.create_task(
            worker_loop(handler, stop, max_concurrent_profiles=2)
        )
        try:
            await asyncio.wait_for(alice_started.wait(), timeout=2.0)
            await asyncio.wait_for(bob_started.wait(), timeout=2.0)

            with profile_scope(alice["profile_id"]):
                pre_epoch = current_restore_epoch()
                await asyncio.to_thread(backups.restore_backup, alice_backup["id"])
                assert current_restore_epoch() > pre_epoch

            await asyncio.wait_for(alice_cancelled.wait(), timeout=2.0)
            # Bob's task is completely unaffected and completes cleanly after Alice restores.
            bob_release.set()
            await asyncio.wait_for(bob_finished.wait(), timeout=2.0)
        finally:
            stop.set()
            alice_hold.set()
            bob_release.set()
            await asyncio.wait_for(worker, timeout=3.0)

    asyncio.run(run())

    with profile_scope(bob["profile_id"]):
        assert row("SELECT status FROM jobs WHERE id=?", (bob_job_id,))["status"] == "complete"
        assert row("SELECT title FROM reads WHERE title='Bob Intact'") is not None
    with profile_scope(alice["profile_id"]):
        assert not database_lock().is_locked()
