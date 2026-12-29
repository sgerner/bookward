"""Unit tests for consolidated profile scheduler fence and loop helpers in main.py."""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
import logging
from pathlib import Path
from typing import Any
import uuid

import pytest

from afterword_engine import main as main_module
from afterword_engine import profiles
from afterword_engine.config import settings
from afterword_engine.database import (
    RestoreEpochError,
    database_lock,
    initialize,
)
from afterword_engine.tenancy import (
    ProfileDeletedError,
    active_restore_epoch_binding,
    current_profile_id,
    profile_database_path,
    profile_scope,
)


@pytest.fixture()
def scheduler_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[str, str]:
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    monkeypatch.setattr(settings, "backup_dir", str(tmp_path / "backups"))
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)
    profiles.initialize_auth()
    owner = profiles.create_first_admin("sched-owner", f"cred-{uuid.uuid4().hex}")
    reader = profiles.create_account("sched-reader", f"cred-{uuid.uuid4().hex}")
    for pid in (owner["profile_id"], reader["profile_id"]):
        with profile_scope(pid):
            initialize(seed_demo=False)
    return owner["profile_id"], reader["profile_id"]


def test_profile_scheduler_fence_binds_scope_and_epoch_and_respects_skips(
    scheduler_env: tuple[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    owner_pid, _ = scheduler_env
    observed: list[tuple[str | None, Any]] = []

    main_module._run_with_profile_scheduler_fence(
        owner_pid,
        lambda: observed.append(
            (
                current_profile_id(),
                active_restore_epoch_binding(),
            )
        ),
    )
    assert len(observed) == 1
    assert observed[0][0] == owner_pid
    assert observed[0][1] is not None
    assert observed[0][1].generation is not None
    assert active_restore_epoch_binding(profile_database_path(owner_pid)) is None

    # Skip when try_shared yields False.
    real_lock = database_lock(profile_database_path(owner_pid))

    @contextmanager
    def denied_try_shared(**_kwargs: Any):
        yield False

    monkeypatch.setattr(real_lock, "try_shared", denied_try_shared)
    main_module._run_with_profile_scheduler_fence(
        owner_pid, lambda: observed.append(("unexpected-shared", None))
    )
    assert len(observed) == 1

    # Skip when restore journal is present before entering try_shared.
    try_shared_entered = False

    @contextmanager
    def tracking_try_shared(**_kwargs: Any):
        nonlocal try_shared_entered
        try_shared_entered = True
        yield True

    monkeypatch.setattr(real_lock, "try_shared", tracking_try_shared)
    monkeypatch.setattr(main_module, "has_restore_journal", lambda: True)
    main_module._run_with_profile_scheduler_fence(
        owner_pid, lambda: observed.append(("unexpected-journal", None))
    )
    assert not try_shared_entered
    assert len(observed) == 1

    # Skip when scheduler_guard yields False without checking has_restore_journal.
    journal_checked = False

    def fail_if_journal_checked() -> bool:
        nonlocal journal_checked
        journal_checked = True
        return False

    @contextmanager
    def denied_scheduler_guard():
        yield False

    monkeypatch.setattr(main_module, "has_restore_journal", fail_if_journal_checked)
    monkeypatch.setattr(real_lock, "scheduler_guard", denied_scheduler_guard)
    main_module._run_with_profile_scheduler_fence(
        owner_pid, lambda: observed.append(("unexpected-guard", None))
    )
    assert not journal_checked
    assert len(observed) == 1


@pytest.mark.parametrize(
    ("loop_fn", "expected_offset"),
    [
        (main_module.source_scheduler_loop, 0),
        (main_module.digest_scheduler_loop, 2),
        (main_module.goodreads_rss_scheduler_loop, 3),
    ],
)
def test_scheduler_loops_preserve_startup_offsets_and_dynamic_wait_constants(
    scheduler_env: tuple[str, str],
    monkeypatch: pytest.MonkeyPatch,
    loop_fn: Any,
    expected_offset: int,
) -> None:
    timeouts: list[float] = []
    monkeypatch.setattr(main_module, "SCHEDULER_INITIAL_DELAY_SECONDS", 10)
    monkeypatch.setattr(main_module, "SCHEDULER_POLL_SECONDS", 25)
    monkeypatch.setattr(profiles, "profile_ids", lambda active_only=True: [])

    async def run_two_ticks() -> None:
        stop = asyncio.Event()

        async def fake_wait_for(awaitable: Any, timeout: float) -> Any:
            awaitable.close()
            timeouts.append(timeout)
            if len(timeouts) == 2:
                # Mutate SCHEDULER_POLL_SECONDS mid-loop to verify dynamic lookup.
                monkeypatch.setattr(main_module, "SCHEDULER_POLL_SECONDS", 42)
            elif len(timeouts) >= 3:
                stop.set()
                return None
            raise TimeoutError

        monkeypatch.setattr(main_module.asyncio, "wait_for", fake_wait_for)
        await loop_fn(stop)

    asyncio.run(run_two_ticks())
    assert timeouts == [10 + expected_offset, 25, 42]


def test_source_scheduler_loop_gates_enrichment_retries_per_tick_across_profiles(
    scheduler_env: tuple[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    owner_pid, reader_pid = scheduler_env
    sync_checks: list[str] = []
    retry_checks: list[str] = []
    fake_now = [100.0]

    monkeypatch.setattr(main_module, "SCHEDULER_INITIAL_DELAY_SECONDS", 0)
    monkeypatch.setattr(main_module, "SCHEDULER_POLL_SECONDS", 1)
    monkeypatch.setattr(main_module, "ENRICHMENT_RETRY_POLL_SECONDS", 300)
    monkeypatch.setattr(
        main_module,
        "source_sync_is_due",
        lambda: sync_checks.append(current_profile_id() or "") or False,
    )
    monkeypatch.setattr(
        main_module,
        "_queue_due_enrichment_retries",
        lambda: retry_checks.append(current_profile_id() or "") or {},
    )

    async def run_three_ticks() -> None:
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        monkeypatch.setattr(loop, "time", lambda: fake_now[0])
        wait_calls = 0

        async def fake_wait_for(awaitable: Any, timeout: float) -> Any:
            nonlocal wait_calls
            awaitable.close()
            wait_calls += 1
            if wait_calls == 1:
                # Initial startup delay expires at t=100.0 (due).
                raise TimeoutError
            if wait_calls == 2:
                # Next tick at t=250.0 (< 400.0, enrichment retry NOT due).
                fake_now[0] = 250.0
                raise TimeoutError
            if wait_calls == 3:
                # Third tick at t=400.0 (>= 400.0, enrichment retry due again).
                fake_now[0] = 400.0
                raise TimeoutError
            stop.set()
            return None

        monkeypatch.setattr(main_module.asyncio, "wait_for", fake_wait_for)
        await main_module.source_scheduler_loop(stop)

    asyncio.run(run_three_ticks())
    expected_order = profiles.profile_ids()
    assert set(expected_order) == {owner_pid, reader_pid}
    assert sync_checks == expected_order * 3
    assert retry_checks == expected_order * 2


@pytest.mark.parametrize(
    ("loop_fn", "poll_attr", "expected_prefix"),
    [
        (
            main_module.source_scheduler_loop,
            "_poll_source_schedule_for_profile",
            "Source scheduler",
        ),
        (
            main_module.digest_scheduler_loop,
            "_poll_digest_schedule_for_profile",
            "Digest scheduler",
        ),
        (
            main_module.goodreads_rss_scheduler_loop,
            "_poll_goodreads_rss_schedule_for_profile",
            "Goodreads RSS scheduler",
        ),
    ],
)
def test_scheduler_loops_skip_deleted_and_epoch_errors_and_preserve_log_prefixes(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    loop_fn: Any,
    poll_attr: str,
    expected_prefix: str,
) -> None:
    polled: list[str] = []
    enum_calls = 0

    def fake_profile_ids(active_only: bool = True) -> list[str]:
        nonlocal enum_calls
        enum_calls += 1
        if enum_calls == 1:
            raise RuntimeError("transient auth db error")
        return ["deleted-p", "epoch-p", "broken-p", "healthy-p"]

    def fake_poll(profile_id: str, *_args: Any) -> None:
        polled.append(profile_id)
        if profile_id == "deleted-p":
            raise ProfileDeletedError("deleted")
        if profile_id == "epoch-p":
            raise RestoreEpochError("restoring")
        if profile_id == "broken-p":
            raise RuntimeError("boom")

    monkeypatch.setattr(profiles, "profile_ids", fake_profile_ids)
    monkeypatch.setattr(main_module, poll_attr, fake_poll)

    async def run_two_ticks() -> None:
        stop = asyncio.Event()
        waits = 0

        async def fake_wait_for(awaitable: Any, timeout: float) -> Any:
            nonlocal waits
            awaitable.close()
            waits += 1
            if waits <= 2:
                raise TimeoutError
            stop.set()
            return None

        monkeypatch.setattr(main_module.asyncio, "wait_for", fake_wait_for)
        await loop_fn(stop)

    with caplog.at_level(logging.ERROR, logger="afterword_engine.main"):
        asyncio.run(run_two_ticks())

    assert polled == ["deleted-p", "epoch-p", "broken-p", "healthy-p"]
    messages = [record.getMessage() for record in caplog.records]
    assert messages == [
        f"{expected_prefix} could not enumerate profiles",
        f"{expected_prefix} failed for profile broken-p",
    ]


def test_source_scheduler_loop_polls_due_llm_scoring_retries_per_profile(
    scheduler_env: tuple[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    owner_pid, reader_pid = scheduler_env
    llm_retry_checks: list[str] = []

    monkeypatch.setattr(main_module, "source_sync_is_due", lambda: False)
    monkeypatch.setattr(main_module, "_queue_due_enrichment_retries", lambda: {})
    monkeypatch.setattr(
        main_module,
        "queue_due_llm_scoring_retry",
        lambda: llm_retry_checks.append(current_profile_id() or "") or None,
    )

    main_module._poll_source_schedule_for_profile(owner_pid, False)
    main_module._poll_source_schedule_for_profile(reader_pid, False)

    assert llm_retry_checks == [owner_pid, reader_pid]


def test_source_scheduler_loop_polls_due_embedding_retries_per_profile(
    scheduler_env: tuple[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    owner_pid, reader_pid = scheduler_env
    embedding_retry_checks: list[str] = []

    monkeypatch.setattr(main_module, "source_sync_is_due", lambda: False)
    monkeypatch.setattr(main_module, "_queue_due_enrichment_retries", lambda: {})
    monkeypatch.setattr(main_module, "queue_due_llm_scoring_retry", lambda: None)
    monkeypatch.setattr(
        main_module,
        "_queue_due_embedding_retry",
        lambda: embedding_retry_checks.append(current_profile_id() or "") or None,
    )

    main_module._poll_source_schedule_for_profile(owner_pid, False)
    main_module._poll_source_schedule_for_profile(reader_pid, False)

    assert embedding_retry_checks == [owner_pid, reader_pid]


def test_queue_due_embedding_retry_gates_on_due_time_freshness_active_jobs_and_backend(
    scheduler_env: tuple[str, str]
) -> None:
    from datetime import UTC, datetime, timedelta

    from afterword_engine import source_fetch_state
    from afterword_engine.database import private_settings, rows, transaction, upsert_settings

    owner_pid, _ = scheduler_env
    now = datetime(2026, 12, 29, 12, 0, 0, tzinfo=UTC)

    with profile_scope(owner_pid):
        # 1. Not due yet -> no job queued
        with transaction() as con:
            source_fetch_state.mark_scores_stale(con)
            upsert_settings(
                {
                    "embedding_backend": "ollama",
                    "embedding_model": "qwen3-embedding:0.6b",
                    "embedding_url": "http://ollama:11434",
                    "embedding_last_status": "failed",
                    "embedding_last_failed_job_kind": "rebuild_embeddings",
                    "embedding_next_retry_at": (now + timedelta(minutes=5)).isoformat(
                        timespec="seconds"
                    ),
                },
                connection=con,
            )

        assert main_module._queue_due_embedding_retry(now=now) is None
        assert rows("SELECT kind FROM jobs WHERE kind IN ('score','rebuild_embeddings')") == []

        # 2. Due -> enqueues rebuild_embeddings and clears embedding_next_retry_at
        queued_id = main_module._queue_due_embedding_retry(
            now=now + timedelta(minutes=5)
        )
        assert queued_id is not None
        jobs_after = rows(
            "SELECT id, kind, status FROM jobs WHERE kind='rebuild_embeddings'"
        )
        assert len(jobs_after) == 1
        assert jobs_after[0]["id"] == queued_id
        assert private_settings().get("embedding_next_retry_at", "") == ""

        # 3. Active embedding job suppresses another retry even if next_retry_at is due
        with transaction() as con:
            upsert_settings(
                {
                    "embedding_next_retry_at": now.isoformat(timespec="seconds"),
                    "embedding_last_failed_job_kind": "score",
                },
                connection=con,
            )
        assert main_module._queue_due_embedding_retry(now=now + timedelta(minutes=10)) is None

        # Clear active jobs for next checks
        with transaction() as con:
            con.execute("DELETE FROM jobs")

        # 4. Fresh scores suppress retry and clear embedding_next_retry_at
        with transaction() as con:
            source_fetch_state.mark_scores_fresh(con)
            upsert_settings(
                {"embedding_next_retry_at": now.isoformat(timespec="seconds")},
                connection=con,
            )
        assert main_module._queue_due_embedding_retry(now=now + timedelta(minutes=10)) is None
        assert private_settings().get("embedding_next_retry_at", "") == ""
        assert rows("SELECT id FROM jobs") == []

        # 5. Switching to local skips retry and clears embedding_next_retry_at
        with transaction() as con:
            source_fetch_state.mark_scores_stale(con)
            upsert_settings(
                {
                    "embedding_backend": "local",
                    "embedding_model": "hashing-768",
                    "embedding_next_retry_at": now.isoformat(timespec="seconds"),
                },
                connection=con,
            )
        assert main_module._queue_due_embedding_retry(now=now + timedelta(minutes=10)) is None
        assert private_settings().get("embedding_next_retry_at", "") == ""
        assert rows("SELECT id FROM jobs") == []


