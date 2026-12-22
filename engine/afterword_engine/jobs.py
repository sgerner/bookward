import json
import uuid
import asyncio
from collections.abc import Mapping
import contextvars
from contextlib import contextmanager
from contextvars import ContextVar
import logging
from datetime import UTC, datetime, timedelta
from threading import Event, Thread, get_ident
import time
from typing import Any

from . import database as _db_module
from .database import (
    JobClaimError,
    RestoreEpochError,
    _ACTIVE_JOB_CLAIM,
    _ActiveJobClaim,
    _ActiveWriteStage,
    _CURRENT_WRITE_STAGE,
    _verify_active_write_context,
    bind_restore_epoch,
    current_restore_epoch,
    database_lock,
    profile_restore_generation,
    rows,
    transaction,
    upsert_settings,
    verify_restore_fence,
)
from .embeddings import EmbeddingTargetFence, verify_embedding_target_fence
from .security import safe_error_message
from .tenancy import ProfileDeletedError, current_profile_id, profile_database_path

LOGGER = logging.getLogger(__name__)
JOB_LEASE_SECONDS = 300
JOB_HEARTBEAT_SECONDS = 30
JOB_DEFERRED_HEARTBEAT_RETRY_SECONDS = 1.0
JOB_REAPER_SECONDS = 30
JOB_MAX_ATTEMPTS = 3
JOB_RETRY_BACKOFF_SECONDS = 5.0
JOB_STOP_GRACE_SECONDS = 5.0
DEFAULT_WORKER_MAX_CONCURRENCY = 4
PROFILE_RETRY_SECONDS = 60
QUALITY_RECOVERY_COOLDOWN_SECONDS = 60
QUALITY_RETRY_QUARANTINED_BEFORE_KEY = "candidate_quality_retry_quarantined_before"
QUALITY_RECOVERY_MANUAL_KEY = "candidate_quality_recovery_manual"
_ASSOCIATION_JOB_PROVIDERS: dict[str, str] = {
    "association:openlibrary": "openlibrary_lists",
    "association:librarything": "librarything_multirecommendations",
    "association:google_books": "google_books_associated",
}
_INTERRUPTED_ASSOCIATION_RUN_ERROR = "Interrupted before completion"
_DIGEST_DELIVERY_JOB_KINDS: frozenset[str] = frozenset(
    {"digest", "digest:manual", "digest:force"}
)
_NOTIFICATION_RETRY_JOB_PREFIX = "notification_retry:"
_INTERRUPTED_DELIVERY_ERROR = "Interrupted before completion"
_ACTIVE_JOB_CONTEXT: ContextVar[tuple[str, str, Any] | None] = ContextVar(
    "afterword_active_job", default=None
)


class JobExecutionError(RuntimeError):
    """Typed job error that can request worker retries and carry partial results."""

    def __init__(
        self,
        message: str,
        *,
        retryable: bool = False,
        result: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.retryable = bool(retryable)
        self.result = dict(result) if result is not None else None


def _retry_backoff_seconds(attempts: int) -> float:
    base = max(0.0, float(JOB_RETRY_BACKOFF_SECONDS))
    if base <= 0:
        return 0.0
    return base * (2 ** max(0, int(attempts) - 1))


def _merge_partial_result(
    existing_raw: str | None, new_result: Any
) -> Any:
    existing: dict[str, Any] | None = None
    if isinstance(existing_raw, str) and existing_raw.strip():
        try:
            loaded = json.loads(existing_raw)
            if isinstance(loaded, dict):
                existing = dict(loaded)
        except ValueError:
            existing = None
    if new_result is None:
        return existing
    if existing is None or not isinstance(new_result, dict):
        return dict(new_result) if isinstance(new_result, dict) else new_result
    merged = dict(existing)
    for key, value in new_result.items():
        if (
            key == "scored"
            and isinstance(value, int)
            and not isinstance(value, bool)
            and isinstance(merged.get(key), int)
            and not isinstance(merged.get(key), bool)
        ):
            merged[key] = merged[key] + value
        elif (
            key == "usd"
            and isinstance(value, (int, float))
            and not isinstance(value, bool)
            and isinstance(merged.get(key), (int, float))
            and not isinstance(merged.get(key), bool)
        ):
            merged[key] = round(float(merged[key]) + float(value), 4)
        elif value is not None:
            merged[key] = value
    return merged


def active_job_claim() -> _ActiveJobClaim | None:
    return _ACTIVE_JOB_CLAIM.get()


@contextmanager
def bind_job_claim(
    job_id: str,
    lease_token: str,
    *,
    profile_id: str | None = None,
    epoch: int | None = None,
    stop_event: Any = None,
    cancelled: Event | None = None,
    lease_lost: Event | None = None,
):
    db_path = str(profile_database_path())
    resolved_profile_id = (
        profile_id if profile_id is not None else (current_profile_id() or "legacy")
    )
    resolved_epoch = current_restore_epoch() if epoch is None else max(0, int(epoch))
    claim = _ActiveJobClaim(
        profile_id=resolved_profile_id,
        db_path=db_path,
        job_id=job_id,
        lease_token=lease_token,
        epoch=resolved_epoch,
        generation=profile_restore_generation(db_path),
        stop_event=stop_event,
        cancelled=cancelled if cancelled is not None else Event(),
        lease_lost=lease_lost if lease_lost is not None else Event(),
    )
    ctx_stop = stop_event if stop_event is not None else claim.cancelled
    ctx_token = _ACTIVE_JOB_CONTEXT.set((job_id, lease_token, ctx_stop))
    claim_token = _ACTIVE_JOB_CLAIM.set(claim)
    try:
        yield claim
    finally:
        claim.mark_closed()
        _ACTIVE_JOB_CLAIM.reset(claim_token)
        _ACTIVE_JOB_CONTEXT.reset(ctx_token)


def verify_active_job_claim(con=None) -> _ActiveJobClaim | None:
    """Raise ``JobClaimError`` or ``RestoreEpochError`` if the write stage or job claim is invalid."""

    _verify_active_write_context()
    claim = _ACTIVE_JOB_CLAIM.get()
    if claim is None:
        return None
    if con is None:
        return claim
    owned = con.execute(
        "SELECT 1 FROM jobs WHERE id=? AND status='running' AND lease_token=?",
        (claim.job_id, claim.lease_token),
    ).fetchone()
    if owned is None:
        claim.mark_cancelled(lease_lost=True)
        raise JobClaimError(
            f"Job {claim.job_id} no longer owns running lease {claim.lease_token}"
        )
    return claim


@contextmanager
def fenced_write_transaction(
    *,
    expected_fence: EmbeddingTargetFence | None = None,
    check_embedding_target: bool = False,
):
    """Open ``BEGIN IMMEDIATE`` fenced against restore epoch, active job lease ownership, and optional embedding target."""

    verify_restore_fence(for_write=True)
    verify_active_job_claim()
    with transaction() as con:
        verify_active_job_claim(con)
        if check_embedding_target or expected_fence is not None:
            verify_embedding_target_fence(con, expected_fence)
        yield con
        verify_restore_fence(for_write=True)
        verify_active_job_claim(con)
        if check_embedding_target or expected_fence is not None:
            verify_embedding_target_fence(con, expected_fence)


async def run_fenced_write_stage(
    fn,
    /,
    *args,
    **kwargs,
):
    """Run a synchronous write stage on a worker thread with transactional cancellation fencing."""

    verify_restore_fence(for_write=True)
    verify_active_job_claim()

    stage = _ActiveWriteStage(
        cancelled=Event(),
        done=Event(),
    )
    claim = _ACTIVE_JOB_CLAIM.get()
    lock = database_lock()
    if claim is not None:
        claim.register_write_stage(stage)
    lock.register_write_stage(stage)

    def _run_in_thread():
        stage.owner_thread_id = get_ident()
        token = _CURRENT_WRITE_STAGE.set(stage)
        try:
            verify_restore_fence(for_write=True)
            verify_active_job_claim()
            return fn(*args, **kwargs)
        finally:
            _CURRENT_WRITE_STAGE.reset(token)
            if claim is not None:
                claim.unregister_write_stage(stage)
            lock.unregister_write_stage(stage)
            stage.done.set()

    loop = asyncio.get_running_loop()
    ctx = contextvars.copy_context()
    future = loop.run_in_executor(None, ctx.run, _run_in_thread)
    future.add_done_callback(
        lambda done_future: (
            None if done_future.cancelled() else done_future.exception()
        )
    )
    try:
        return await asyncio.shield(future)
    except asyncio.CancelledError:
        stage.cancel()
        if claim is not None:
            claim.mark_cancelled()
        lock.notify_waiters()
        await _drain_write_stage(stage)
        raise


def _default_write_stage_drain_timeout() -> float:
    grace = max(0.0, float(JOB_STOP_GRACE_SECONDS))
    if database_lock().is_restoring():
        return min(
            0.005,
            max(0.0, float(_db_module.RESTORE_QUIESCENCE_TIMEOUT_SECONDS)) * 0.1,
            grace,
        )
    return grace


async def _drain_write_stage(
    stage: _ActiveWriteStage,
    timeout: float | None = None,
) -> bool:
    stage.cancel()
    database_lock().notify_waiters()
    if stage.done.is_set() or stage.owner_thread_id == get_ident():
        return True
    now_mono = time.monotonic()
    effective_timeout = (
        _default_write_stage_drain_timeout()
        if timeout is None
        else max(0.0, float(timeout))
    )
    requested_deadline = now_mono + effective_timeout
    if stage.drain_deadline is None:
        stage.drain_deadline = requested_deadline
    elif timeout is not None:
        stage.drain_deadline = min(stage.drain_deadline, requested_deadline)
    remaining = stage.drain_deadline - now_mono
    if remaining <= 0:
        return stage.done.is_set()
    wait_task = asyncio.ensure_future(
        asyncio.to_thread(stage.done.wait, max(0.0, remaining))
    )
    wait_task.add_done_callback(
        lambda done_future: (
            None if done_future.cancelled() else done_future.exception()
        )
    )
    await asyncio.shield(wait_task)
    return stage.done.is_set()


async def _drain_job_write_stages(
    claim: _ActiveJobClaim,
    timeout: float | None = None,
) -> bool:
    effective_timeout = (
        _default_write_stage_drain_timeout()
        if timeout is None
        else max(0.0, float(timeout))
    )
    deadline = time.monotonic() + effective_timeout
    current_thread = get_ident()
    while True:
        stages = [
            stage
            for stage in claim.active_write_stages()
            if not stage.done.is_set() and stage.owner_thread_id != current_thread
        ]
        if not stages:
            return True
        for stage in stages:
            stage.cancel()
        database_lock().notify_waiters()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        target = stages[0]
        if (
            target.drain_deadline is not None
            and target.drain_deadline <= time.monotonic()
        ):
            return False
        await _drain_write_stage(target, timeout=remaining)

def now(): return datetime.now(UTC).isoformat()


def current_job_context() -> tuple[str, str, Any] | None:
    """Return the active (job_id, lease_token, stop_event) in this worker task."""

    return _ACTIVE_JOB_CONTEXT.get()


def current_job_stop_requested(stop: Any = None) -> bool:
    """Return whether the caller's or worker's stop signal is set."""

    if stop is not None:
        return bool(stop.is_set())
    context = _ACTIVE_JOB_CONTEXT.get()
    return bool(context and context[2] is not None and context[2].is_set())


def update_job_progress(
    progress: float,
    *,
    job_id: str | None = None,
    con=None,
) -> int:
    """Persist fractional job progress, reusing an open transaction when given."""

    bounded = max(0.0, min(1.0, float(progress)))
    context = _ACTIVE_JOB_CONTEXT.get()

    def _apply(connection) -> int:
        if job_id is not None:
            return connection.execute(
                "UPDATE jobs SET progress=? WHERE id=? AND status='running'",
                (bounded, job_id),
            ).rowcount
        if context is not None:
            return connection.execute(
                "UPDATE jobs SET progress=? WHERE id=? AND status='running' AND lease_token=?",
                (bounded, context[0], context[1]),
            ).rowcount
        return connection.execute(
            "UPDATE jobs SET progress=? WHERE id=("
            "SELECT id FROM jobs WHERE kind IN ('candidate_quality','candidate_quality_recovery') "
            "AND status='running' ORDER BY rowid DESC LIMIT 1)",
            (bounded,),
        ).rowcount

    if con is not None:
        return _apply(con)
    if job_id is None:
        claim = _ACTIVE_JOB_CLAIM.get()
        if claim is not None and (claim.cancelled.is_set() or claim.closed.is_set()):
            return 0
    with transaction() as managed:
        return _apply(managed)


def _coalesced_skip_payload_if_queued(con, *, job_id: str, kind: str) -> str | None:
    """Return a skip result JSON when an interrupted job is already covered by a queued job."""

    if kind == "rebuild_embeddings":
        covered = con.execute(
            "SELECT id FROM jobs WHERE kind='rebuild_embeddings' AND status='queued' AND id!=? "
            "ORDER BY created_at ASC, rowid ASC LIMIT 1",
            (job_id,),
        ).fetchone()
        if covered is not None:
            return json.dumps(
                {
                    "embeddings": 0,
                    "scored": 0,
                    "skipped": "superseded_by_queued_job",
                    "followup_job_id": str(covered["id"]),
                }
            )
    elif kind == "score":
        covered = con.execute(
            "SELECT id FROM jobs "
            "WHERE ((kind='score' AND status='queued') OR (kind='rebuild_embeddings' AND status='queued')) "
            "AND id!=? "
            "ORDER BY CASE WHEN kind='rebuild_embeddings' THEN 0 ELSE 1 END, created_at ASC, rowid ASC LIMIT 1",
            (job_id,),
        ).fetchone()
        if covered is not None:
            return json.dumps(
                {
                    "scored": 0,
                    "digest_job_id": None,
                    "skipped": "superseded_by_queued_job",
                    "followup_job_id": str(covered["id"]),
                }
            )
    return None


def _reconcile_interrupted_association_runs(
    con,
    kind: str,
    *,
    error_message: str = _INTERRUPTED_ASSOCIATION_RUN_ERROR,
    stale_before: str | None = None,
) -> int:
    """Mark orphaned ``running`` association_runs rows failed when no job of ``kind`` is running."""

    resolved_kind = str(kind or "")
    provider = _ASSOCIATION_JOB_PROVIDERS.get(resolved_kind)
    if not provider:
        return 0
    resolved_error = (
        str(error_message or "").strip() or _INTERRUPTED_ASSOCIATION_RUN_ERROR
    )[:1000]
    if stale_before is None:
        return int(
            con.execute(
                "UPDATE association_runs "
                "SET status='failed',"
                "error=COALESCE(NULLIF(error, ''), ?),"
                "finished_at=COALESCE(finished_at, CURRENT_TIMESTAMP) "
                "WHERE provider=? AND status='running' "
                "AND NOT EXISTS ("
                "SELECT 1 FROM jobs WHERE kind=? AND status='running'"
                ")",
                (resolved_error, provider, resolved_kind),
            ).rowcount
        )
    return int(
        con.execute(
            "UPDATE association_runs "
            "SET status='failed',"
            "error=COALESCE(NULLIF(error, ''), ?),"
            "finished_at=COALESCE(finished_at, CURRENT_TIMESTAMP) "
            "WHERE provider=? AND status='running' "
            "AND (started_at IS NULL OR julianday(started_at) IS NULL "
            "OR julianday(started_at) < julianday(?)) "
            "AND NOT EXISTS ("
            "SELECT 1 FROM jobs WHERE kind=? AND status='running'"
            ")",
            (resolved_error, provider, stale_before, resolved_kind),
        ).rowcount
    )


def _reconcile_interrupted_digest_deliveries(
    con,
    kind: str | None = None,
    *,
    error_message: str = _INTERRUPTED_DELIVERY_ERROR,
    stale_before: str | None = None,
) -> int:
    """Mark orphaned ``pending`` notification_deliveries failed when no active digest job owns them."""

    resolved_error = (
        str(error_message or "").strip() or _INTERRUPTED_DELIVERY_ERROR
    )[:1000]
    if stale_before is not None:
        return int(
            con.execute(
                "UPDATE notification_deliveries "
                "SET status='failed',"
                "attempts=COALESCE(attempts, 0)+1,"
                "error=COALESCE(NULLIF(error, ''), ?),"
                "updated_at=CURRENT_TIMESTAMP "
                "WHERE status='pending' "
                "AND (updated_at IS NULL OR julianday(updated_at) IS NULL "
                "OR julianday(updated_at) < julianday(?)) "
                "AND NOT EXISTS ("
                "SELECT 1 FROM jobs WHERE status='running' "
                "AND (kind IN ('digest','digest:manual','digest:force') "
                "OR kind = 'notification_retry:' || notification_deliveries.id)"
                ")",
                (resolved_error, stale_before),
            ).rowcount
        )
    resolved_kind = str(kind or "")
    if resolved_kind in _DIGEST_DELIVERY_JOB_KINDS:
        return int(
            con.execute(
                "UPDATE notification_deliveries "
                "SET status='failed',"
                "attempts=COALESCE(attempts, 0)+1,"
                "error=COALESCE(NULLIF(error, ''), ?),"
                "updated_at=CURRENT_TIMESTAMP "
                "WHERE status='pending' "
                "AND NOT EXISTS ("
                "SELECT 1 FROM jobs WHERE status='running' "
                "AND (kind IN ('digest','digest:manual','digest:force') "
                "OR kind = 'notification_retry:' || notification_deliveries.id)"
                ")",
                (resolved_error,),
            ).rowcount
        )
    if resolved_kind.startswith(_NOTIFICATION_RETRY_JOB_PREFIX):
        delivery_id = resolved_kind[len(_NOTIFICATION_RETRY_JOB_PREFIX) :]
        if not delivery_id:
            return 0
        return int(
            con.execute(
                "UPDATE notification_deliveries "
                "SET status='failed',"
                "attempts=COALESCE(attempts, 0)+1,"
                "error=COALESCE(NULLIF(error, ''), ?),"
                "updated_at=CURRENT_TIMESTAMP "
                "WHERE id=? AND status='pending' "
                "AND NOT EXISTS ("
                "SELECT 1 FROM jobs WHERE status='running' "
                "AND (kind IN ('digest','digest:manual','digest:force') OR kind=?)"
                ")",
                (resolved_error, delivery_id, resolved_kind),
            ).rowcount
        )
    return 0


def _reap_abandoned_jobs() -> int:
    """Recover expired leases, failing jobs after bounded attempts."""

    stale_before = (
        datetime.now(UTC) - timedelta(seconds=JOB_LEASE_SECONDS)
    ).isoformat()
    running = rows(
        "SELECT id,kind,lease_token,attempts,"
        "CASE WHEN COALESCE(heartbeat_at,started_at) IS NULL "
        "OR julianday(COALESCE(heartbeat_at,started_at)) IS NULL "
        "OR julianday(COALESCE(heartbeat_at,started_at)) < julianday(?) "
        "THEN 1 ELSE 0 END AS expired "
        "FROM jobs WHERE status='running'",
        (stale_before,),
    )
    abandoned = [item for item in running if item["expired"]]
    active_running_kinds = {
        str(item["kind"] or "") for item in running if not item["expired"]
    }
    stale_association_providers = {
        str(item["provider"] or "")
        for item in rows(
            "SELECT DISTINCT provider FROM association_runs "
            "WHERE status='running' "
            "AND (started_at IS NULL OR julianday(started_at) IS NULL "
            "OR julianday(started_at) < julianday(?))",
            (stale_before,),
        )
    }
    stale_association_kinds = [
        kind
        for kind, provider in _ASSOCIATION_JOB_PROVIDERS.items()
        if provider in stale_association_providers and kind not in active_running_kinds
    ]
    has_stale_pending_deliveries = False
    if not (_DIGEST_DELIVERY_JOB_KINDS & active_running_kinds):
        stale_pending_deliveries = rows(
            "SELECT id FROM notification_deliveries "
            "WHERE status='pending' "
            "AND (updated_at IS NULL OR julianday(updated_at) IS NULL "
            "OR julianday(updated_at) < julianday(?))",
            (stale_before,),
        )
        has_stale_pending_deliveries = any(
            f"{_NOTIFICATION_RETRY_JOB_PREFIX}{item['id']}"
            not in active_running_kinds
            for item in stale_pending_deliveries
        )
    if (
        not abandoned
        and not stale_association_kinds
        and not has_stale_pending_deliveries
    ):
        return 0

    recovered = 0
    with transaction() as con:
        for item in abandoned:
            item_kind = str(item["kind"] or "")
            reconcile_error = _INTERRUPTED_ASSOCIATION_RUN_ERROR
            if int(item["attempts"] or 0) >= JOB_MAX_ATTEMPTS:
                reconcile_error = "Job lease expired after maximum attempts"
                updated = con.execute(
                    "UPDATE jobs SET status='failed',error=?,finished_at=?,"
                    "heartbeat_at=NULL,lease_token=NULL "
                    "WHERE id=? AND status='running' AND lease_token IS ? "
                    "AND (COALESCE(heartbeat_at,started_at) IS NULL "
                    "OR julianday(COALESCE(heartbeat_at,started_at)) IS NULL "
                    "OR julianday(COALESCE(heartbeat_at,started_at)) < julianday(?))",
                    (
                        reconcile_error,
                        now(),
                        item["id"],
                        item["lease_token"],
                        stale_before,
                    ),
                ).rowcount
                if updated and item_kind == "candidate_quality_recovery":
                    upsert_settings({QUALITY_RECOVERY_MANUAL_KEY: ""}, connection=con)
            else:
                skip_payload = _coalesced_skip_payload_if_queued(
                    con,
                    job_id=str(item["id"]),
                    kind=item_kind,
                )
                if skip_payload is not None:
                    updated = con.execute(
                        "UPDATE jobs SET status='complete',progress=1,result=?,error=NULL,"
                        "finished_at=?,heartbeat_at=NULL,lease_token=NULL "
                        "WHERE id=? AND status='running' AND lease_token IS ? "
                        "AND (COALESCE(heartbeat_at,started_at) IS NULL "
                        "OR julianday(COALESCE(heartbeat_at,started_at)) IS NULL "
                        "OR julianday(COALESCE(heartbeat_at,started_at)) < julianday(?))",
                        (
                            skip_payload,
                            now(),
                            item["id"],
                            item["lease_token"],
                            stale_before,
                        ),
                    ).rowcount
                else:
                    updated = con.execute(
                        "UPDATE jobs SET status='queued',started_at=NULL,"
                        "heartbeat_at=NULL,lease_token=NULL "
                        "WHERE id=? AND status='running' AND lease_token IS ? "
                        "AND (COALESCE(heartbeat_at,started_at) IS NULL "
                        "OR julianday(COALESCE(heartbeat_at,started_at)) IS NULL "
                        "OR julianday(COALESCE(heartbeat_at,started_at)) < julianday(?))",
                        (item["id"], item["lease_token"], stale_before),
                    ).rowcount
            if updated:
                _reconcile_interrupted_association_runs(
                    con,
                    item_kind,
                    error_message=reconcile_error,
                )
                _reconcile_interrupted_digest_deliveries(
                    con,
                    item_kind,
                    error_message=reconcile_error,
                )
            recovered += updated
        for kind in stale_association_kinds:
            _reconcile_interrupted_association_runs(
                con,
                kind,
                stale_before=stale_before,
            )
        if has_stale_pending_deliveries:
            _reconcile_interrupted_digest_deliveries(
                con,
                stale_before=stale_before,
            )
    return recovered


def recover_orphaned_running_jobs() -> int:
    """Recover expired running job leases during engine startup."""

    with database_lock().shared():
        epoch = current_restore_epoch()
        with bind_restore_epoch(epoch):
            return _reap_abandoned_jobs()


def enqueue_job(kind: str, dedupe: bool = False, *, connection=None):
    def _apply(con):
        if dedupe:
            existing = con.execute(
                "SELECT id FROM jobs WHERE kind=? AND status IN ('queued','running') LIMIT 1",
                (kind,),
            ).fetchone()
            if existing:
                return existing[0]
        job_id = str(uuid.uuid4())
        con.execute("INSERT INTO jobs(id,kind,status) VALUES(?,?,'queued')", (job_id, kind))
        return job_id

    if connection is not None:
        return _apply(connection)
    with transaction() as con:
        return _apply(con)


_JOB_CLAIM_PRIORITY_SQL = (
    "CASE "
    "WHEN kind IN ('score','rebuild_embeddings','digest:manual','digest:force','sync','candidate_quality') "
    "OR kind GLOB 'digest:test:*' "
    "OR kind GLOB 'notification_retry:*' "
    "OR kind GLOB 'source:*' "
    "OR kind GLOB 'association:*' THEN 0 "
    "WHEN kind='candidate_quality_recovery' THEN 2 "
    "ELSE 1 END"
)


def _claim_profile_job(
    profile_id: str,
    current: float,
    ready_profiles: set[str],
    ready_profile_epochs: dict[str, int],
    seen_restore_generations: dict[str, int],
    last_reaped_at: dict[str, float],
    profile_retry_after: dict[str, float],
    fenced_profiles: set[str],
    last_quality_recovery_at: Mapping[str, float] | float | None = None,
    job_retry_after: dict[str, float] | None = None,
):
    from .backups import has_restore_journal, recover_interrupted_restore
    from .database import initialize, row
    from .tenancy import profile_scope

    with profile_scope(profile_id):
        lock = database_lock()
        if lock.is_deleted:
            raise ProfileDeletedError("Profile has been deleted")
        if lock.is_locked():
            return ("busy", None, None, None)
        recovered = False
        if has_restore_journal():
            recovered = recover_interrupted_restore()
            if recovered:
                fenced_profiles.discard(profile_id)
                ready_profiles.discard(profile_id)
                ready_profile_epochs.pop(profile_id, None)
                last_reaped_at.pop(profile_id, None)
        else:
            fenced_profiles.discard(profile_id)
        with lock.try_shared() as acquired:
            if not acquired:
                return ("busy", None, None, None)
            generation = profile_restore_generation()
            if seen_restore_generations.get(profile_id, 0) != generation:
                seen_restore_generations[profile_id] = generation
                ready_profiles.discard(profile_id)
                ready_profile_epochs.pop(profile_id, None)
                last_reaped_at.pop(profile_id, None)
                profile_retry_after.pop(profile_id, None)
            if current < profile_retry_after.get(profile_id, 0):
                return ("backoff", None, None, None)
            epoch = (
                current_restore_epoch()
                if (not recovered and profile_id in ready_profiles)
                else None
            )
            if (
                profile_id in ready_profiles
                and ready_profile_epochs.get(profile_id) != epoch
            ):
                ready_profiles.discard(profile_id)
                ready_profile_epochs.pop(profile_id, None)
                last_reaped_at.pop(profile_id, None)
            if recovered or profile_id not in ready_profiles:
                initialize(seed_demo=False)
                epoch = current_restore_epoch()
                ready_profiles.add(profile_id)
                ready_profile_epochs[profile_id] = epoch
                seen_restore_generations[profile_id] = profile_restore_generation()
            assert epoch is not None
            with bind_restore_epoch(epoch):
                if (
                    profile_id not in last_reaped_at
                    or current - last_reaped_at[profile_id] >= JOB_REAPER_SECONDS
                ):
                    _reap_abandoned_jobs()
                    last_reaped_at[profile_id] = current
                delayed_job_ids: list[str] = []
                if job_retry_after:
                    expired_ids = [
                        jid
                        for jid, retry_at in job_retry_after.items()
                        if retry_at <= current
                    ]
                    for jid in expired_ids:
                        job_retry_after.pop(jid, None)
                    delayed_job_ids = list(job_retry_after.keys())
                if delayed_job_ids:
                    placeholders = ",".join("?" for _ in delayed_job_ids)
                    job = row(
                        f"SELECT * FROM jobs WHERE status='queued' "
                        f"AND id NOT IN ({placeholders}) "
                        f"ORDER BY {_JOB_CLAIM_PRIORITY_SQL}, created_at, rowid LIMIT 1",
                        tuple(delayed_job_ids),
                    )
                else:
                    job = row(
                        f"SELECT * FROM jobs WHERE status='queued' "
                        f"ORDER BY {_JOB_CLAIM_PRIORITY_SQL}, created_at, rowid LIMIT 1"
                    )
                if not job:
                    return ("idle", None, None, None)
                is_manual_recovery = False
                if job["kind"] == "candidate_quality_recovery":
                    manual_setting = row(
                        "SELECT value FROM settings WHERE key=?",
                        (QUALITY_RECOVERY_MANUAL_KEY,),
                    )
                    is_manual_recovery = (
                        str((manual_setting or {}).get("value") or "").strip() == "1"
                    )
                    if not is_manual_recovery:
                        cooldown = max(0.0, float(QUALITY_RECOVERY_COOLDOWN_SECONDS))
                        profile_last_recovery_at = (
                            last_quality_recovery_at.get(profile_id)
                            if isinstance(last_quality_recovery_at, Mapping)
                            else last_quality_recovery_at
                        )
                        recovery_throttled = bool(
                            cooldown > 0
                            and profile_last_recovery_at is not None
                            and current - profile_last_recovery_at < cooldown
                        )
                        if not recovery_throttled and cooldown > 0:
                            cutoff = (
                                datetime.now(UTC) - timedelta(seconds=cooldown)
                            ).isoformat()
                            recovery_throttled = bool(
                                row(
                                    "SELECT 1 FROM jobs WHERE kind='candidate_quality_recovery' "
                                    "AND status='complete' AND finished_at IS NOT NULL "
                                    "AND julianday(finished_at) > julianday(?) LIMIT 1",
                                    (cutoff,),
                                )
                            )
                        if recovery_throttled:
                            return ("idle", None, None, None)
                lease_token = uuid.uuid4().hex
                claimed_at = now()
                with transaction() as con:
                    if job["kind"] == "candidate_quality_recovery":
                        manual_row = con.execute(
                            "SELECT value FROM settings WHERE key=?",
                            (QUALITY_RECOVERY_MANUAL_KEY,),
                        ).fetchone()
                        is_manual_recovery = bool(
                            manual_row and str(manual_row["value"] or "").strip() == "1"
                        )
                    claimed = con.execute(
                        "UPDATE jobs SET status='running',started_at=?,heartbeat_at=?,"
                        "lease_token=?,attempts=attempts+1 "
                        "WHERE id=? AND status='queued'",
                        (claimed_at, claimed_at, lease_token, job["id"]),
                    ).rowcount
                if not claimed:
                    return ("idle", None, None, None)
                if job["kind"] == "candidate_quality_recovery":
                    job = {**job, "_manual_recovery": is_manual_recovery}
                return ("claimed", job, lease_token, epoch)


def _complete_claimed_job(
    profile_id: str, job_id: str, lease_token: str, epoch: int, result
) -> bool:
    from .tenancy import profile_scope

    with profile_scope(profile_id), bind_restore_epoch(epoch), transaction() as con:
        claimed = con.execute(
            "SELECT kind, result FROM jobs WHERE id=? AND status='running' AND lease_token=?",
            (job_id, lease_token),
        ).fetchone()
        if claimed is None:
            return False
        if isinstance(result, dict):
            result = _merge_partial_result(claimed["result"], result)
        kind = str(claimed["kind"] or "")
        followup = None
        if kind in {"sync", "rebuild_embeddings"}:
            followup = con.execute(
                "SELECT id FROM jobs WHERE kind=? AND status='queued' AND id!=? "
                "ORDER BY created_at ASC, rowid ASC LIMIT 1",
                (kind, job_id),
            ).fetchone()
        elif kind == "score":
            followup = con.execute(
                "SELECT id FROM jobs WHERE kind IN ('rebuild_embeddings','score') "
                "AND status='queued' AND id!=? "
                "ORDER BY CASE WHEN kind='rebuild_embeddings' THEN 0 ELSE 1 END, "
                "created_at ASC, rowid ASC LIMIT 1",
                (job_id,),
            ).fetchone()
        if followup is not None:
            followup_id = str(followup["id"])
            if isinstance(result, dict):
                if not result.get("followup_job_id"):
                    result = {**result, "followup_job_id": followup_id}
            elif result is None:
                result = {"followup_job_id": followup_id}
        updated = con.execute(
            "UPDATE jobs SET status='complete',progress=1,result=?,error=NULL,"
            "finished_at=?,heartbeat_at=NULL,lease_token=NULL "
            "WHERE id=? AND status='running' AND lease_token=?",
            (json.dumps(result), now(), job_id, lease_token),
        ).rowcount
    return bool(updated)


def _fail_claimed_job(
    profile_id: str,
    job_id: str,
    lease_token: str,
    epoch: int,
    error_message: str,
    *,
    partial_result: dict[str, Any] | None = None,
) -> bool:
    from .tenancy import profile_scope

    with profile_scope(profile_id), bind_restore_epoch(epoch), transaction() as con:
        owned = con.execute(
            "SELECT kind, result FROM jobs WHERE id=? AND status='running' AND lease_token=?",
            (job_id, lease_token),
        ).fetchone()
        if owned is None:
            return False
        merged_result = _merge_partial_result(owned["result"], partial_result)
        if merged_result is not None:
            updated = con.execute(
                "UPDATE jobs SET status='failed',result=?,error=?,finished_at=?,"
                "heartbeat_at=NULL,lease_token=NULL "
                "WHERE id=? AND status='running' AND lease_token=?",
                (json.dumps(merged_result), error_message, now(), job_id, lease_token),
            ).rowcount
        else:
            updated = con.execute(
                "UPDATE jobs SET status='failed',error=?,finished_at=?,"
                "heartbeat_at=NULL,lease_token=NULL "
                "WHERE id=? AND status='running' AND lease_token=?",
                (error_message, now(), job_id, lease_token),
            ).rowcount
        if updated:
            owned_kind = str(owned["kind"] or "")
            if owned_kind == "candidate_quality_recovery":
                upsert_settings({QUALITY_RECOVERY_MANUAL_KEY: ""}, connection=con)
            _reconcile_interrupted_association_runs(
                con,
                owned_kind,
                error_message=error_message,
            )
            _reconcile_interrupted_digest_deliveries(
                con,
                owned_kind,
                error_message=error_message,
            )
    return bool(updated)


def _requeue_retryable_job(
    profile_id: str,
    job_id: str,
    lease_token: str,
    epoch: int,
    error_message: str,
    *,
    partial_result: dict[str, Any] | None = None,
) -> tuple[str, int]:
    """Requeue a job after a retryable error, or fail it once attempts are exhausted."""

    from .tenancy import profile_scope

    with profile_scope(profile_id), bind_restore_epoch(epoch), transaction() as con:
        owned = con.execute(
            "SELECT kind, attempts, result FROM jobs WHERE id=? AND status='running' AND lease_token=?",
            (job_id, lease_token),
        ).fetchone()
        if owned is None:
            return ("lost", 0)
        attempts = int(owned["attempts"] or 0)
        merged_result = _merge_partial_result(owned["result"], partial_result)
        serialized_result = (
            json.dumps(merged_result)
            if merged_result is not None
            else owned["result"]
        )
        if attempts < JOB_MAX_ATTEMPTS:
            updated = con.execute(
                "UPDATE jobs SET status='queued',result=?,error=?,started_at=NULL,"
                "heartbeat_at=NULL,lease_token=NULL "
                "WHERE id=? AND status='running' AND lease_token=?",
                (serialized_result, error_message, job_id, lease_token),
            ).rowcount
            return ("requeued", attempts) if updated else ("lost", 0)
        if serialized_result is not None:
            updated = con.execute(
                "UPDATE jobs SET status='failed',result=?,error=?,finished_at=?,"
                "heartbeat_at=NULL,lease_token=NULL "
                "WHERE id=? AND status='running' AND lease_token=?",
                (serialized_result, error_message, now(), job_id, lease_token),
            ).rowcount
        else:
            updated = con.execute(
                "UPDATE jobs SET status='failed',error=?,finished_at=?,"
                "heartbeat_at=NULL,lease_token=NULL "
                "WHERE id=? AND status='running' AND lease_token=?",
                (error_message, now(), job_id, lease_token),
            ).rowcount
        if updated:
            owned_kind = str(owned["kind"] or "")
            if owned_kind == "candidate_quality_recovery":
                upsert_settings({QUALITY_RECOVERY_MANUAL_KEY: ""}, connection=con)
            _reconcile_interrupted_association_runs(
                con,
                owned_kind,
                error_message=error_message,
            )
            _reconcile_interrupted_digest_deliveries(
                con,
                owned_kind,
                error_message=error_message,
            )
        return ("failed", attempts) if updated else ("lost", 0)


def _requeue_aborted_job(
    profile_id: str, job_id: str, lease_token: str, epoch: int
) -> bool:
    """Return a cancelled job to ``queued`` without waiting on an exclusive lock."""

    from .tenancy import profile_scope

    with (
        profile_scope(profile_id),
        database_lock().try_shared(allow_during_quiesce=True) as acquired,
    ):
        if not acquired:
            return False
        with bind_restore_epoch(epoch), transaction() as con:
            owned = con.execute(
                "SELECT kind FROM jobs WHERE id=? AND status='running' AND lease_token=?",
                (job_id, lease_token),
            ).fetchone()
            if owned is None:
                return False
            skip_payload = _coalesced_skip_payload_if_queued(
                con,
                job_id=job_id,
                kind=str(owned["kind"] or ""),
            )
            if skip_payload is not None:
                updated = con.execute(
                    "UPDATE jobs SET status='complete',progress=1,result=?,error=NULL,"
                    "finished_at=?,heartbeat_at=NULL,lease_token=NULL "
                    "WHERE id=? AND status='running' AND lease_token=?",
                    (skip_payload, now(), job_id, lease_token),
                ).rowcount
            else:
                updated = con.execute(
                    "UPDATE jobs SET status='queued',started_at=NULL,heartbeat_at=NULL,"
                    "lease_token=NULL,attempts=CASE WHEN attempts>0 THEN attempts-1 ELSE 0 END "
                    "WHERE id=? AND status='running' AND lease_token=?",
                    (job_id, lease_token),
                ).rowcount
            if updated:
                owned_kind = str(owned["kind"] or "")
                _reconcile_interrupted_association_runs(
                    con,
                    owned_kind,
                )
                _reconcile_interrupted_digest_deliveries(
                    con,
                    owned_kind,
                )
        return bool(updated)


def _expire_aborted_job(
    profile_id: str, job_id: str, lease_token: str, epoch: int
) -> bool:
    """Release an expired lease without refunding ``attempts``."""

    from .tenancy import profile_scope

    with (
        profile_scope(profile_id),
        database_lock().try_shared() as acquired,
    ):
        if not acquired:
            return False
        with bind_restore_epoch(epoch), transaction() as con:
            current_row = con.execute(
                "SELECT kind, attempts FROM jobs WHERE id=? AND status='running' AND lease_token=?",
                (job_id, lease_token),
            ).fetchone()
            if not current_row:
                return False
            current_kind = str(current_row["kind"] or "")
            reconcile_error = _INTERRUPTED_ASSOCIATION_RUN_ERROR
            if int(current_row["attempts"] or 0) >= JOB_MAX_ATTEMPTS:
                reconcile_error = "Job lease expired after maximum attempts"
                updated = con.execute(
                    "UPDATE jobs SET status='failed',error=?,finished_at=?,"
                    "heartbeat_at=NULL,lease_token=NULL "
                    "WHERE id=? AND status='running' AND lease_token=?",
                    (
                        reconcile_error,
                        now(),
                        job_id,
                        lease_token,
                    ),
                ).rowcount
                if updated and current_kind == "candidate_quality_recovery":
                    upsert_settings({QUALITY_RECOVERY_MANUAL_KEY: ""}, connection=con)
            else:
                skip_payload = _coalesced_skip_payload_if_queued(
                    con,
                    job_id=job_id,
                    kind=current_kind,
                )
                if skip_payload is not None:
                    updated = con.execute(
                        "UPDATE jobs SET status='complete',progress=1,result=?,error=NULL,"
                        "finished_at=?,heartbeat_at=NULL,lease_token=NULL "
                        "WHERE id=? AND status='running' AND lease_token=?",
                        (skip_payload, now(), job_id, lease_token),
                    ).rowcount
                else:
                    updated = con.execute(
                        "UPDATE jobs SET status='queued',started_at=NULL,"
                        "heartbeat_at=NULL,lease_token=NULL "
                        "WHERE id=? AND status='running' AND lease_token=?",
                        (job_id, lease_token),
                    ).rowcount
            if updated:
                _reconcile_interrupted_association_runs(
                    con,
                    current_kind,
                    error_message=reconcile_error,
                )
                _reconcile_interrupted_digest_deliveries(
                    con,
                    current_kind,
                    error_message=reconcile_error,
                )
        return bool(updated)


async def _run_claimed_profile_job(
    *,
    profile_id: str,
    job: dict[str, Any],
    lease_token: str,
    epoch: int,
    lease_started_monotonic: float,
    lock,
    handler,
    stop,
    loop: asyncio.AbstractEventLoop,
    loop_thread_id: int,
    reset_profile_ready,
    seen_restore_generations: dict[str, int],
    fenced_profiles: set[str],
    profile_retry_after: dict[str, float],
    last_quality_recovery_at: dict[str, float],
    job_retry_after: dict[str, float] | None = None,
) -> None:
    from .backups import has_restore_journal
    from .tenancy import profile_scope

    try:
        with profile_scope(profile_id), bind_restore_epoch(epoch):
            heartbeat_stop = Event()
            job_aborted = Event()
            lease_lost = Event()
            lease_expired = Event()
            db_path = str(profile_database_path())
            claim = _ActiveJobClaim(
                profile_id=profile_id,
                db_path=db_path,
                job_id=job["id"],
                lease_token=lease_token,
                epoch=epoch,
                generation=profile_restore_generation(db_path),
                stop_event=stop,
            )
            job_token = _ACTIVE_JOB_CONTEXT.set((job["id"], lease_token, stop))
            claim_token = _ACTIVE_JOB_CLAIM.set(claim)
            try:
                handler_task = asyncio.create_task(handler(job["kind"]))
            finally:
                _ACTIVE_JOB_CLAIM.reset(claim_token)

            def _schedule_handler_cancel(*, lost_lease: bool = False) -> None:
                if lost_lease:
                    lease_lost.set()
                job_aborted.set()
                claim.mark_cancelled(lease_lost=lost_lease)
                lock.notify_waiters()
                if get_ident() == loop_thread_id:
                    handler_task.cancel()
                    return
                try:
                    loop.call_soon_threadsafe(handler_task.cancel)
                except RuntimeError:
                    pass

            def cancel_handler() -> None:
                _schedule_handler_cancel(lost_lease=False)

            def cancel_on_lost_lease() -> None:
                _schedule_handler_cancel(lost_lease=True)

            async def _cleanup_aborted_claim(outer_cancelling: bool) -> bool:
                cleanup_fn = (
                    _expire_aborted_job
                    if lease_expired.is_set()
                    else (
                        _requeue_aborted_job
                        if not (lease_lost.is_set() or claim.lease_lost.is_set())
                        else None
                    )
                )
                if cleanup_fn is None:
                    return outer_cancelling
                requeue_task = asyncio.ensure_future(
                    asyncio.to_thread(
                        cleanup_fn,
                        profile_id,
                        job["id"],
                        lease_token,
                        epoch,
                    )
                )
                requeue_task.add_done_callback(
                    lambda done_future: (
                        None
                        if done_future.cancelled()
                        else done_future.exception()
                    )
                )
                try:
                    await asyncio.shield(requeue_task)
                except ProfileDeletedError:
                    raise
                except RestoreEpochError:
                    pass
                except asyncio.CancelledError:
                    outer_cancelling = True
                    try:
                        await requeue_task
                    except (
                        ProfileDeletedError,
                        RestoreEpochError,
                        asyncio.CancelledError,
                    ):
                        pass
                    except Exception:
                        LOGGER.debug(
                            "Could not immediately requeue cancelled job %s",
                            job["id"],
                            exc_info=True,
                        )
                except Exception:
                    LOGGER.debug(
                        "Could not immediately requeue cancelled job %s",
                        job["id"],
                        exc_info=True,
                    )
                return outer_cancelling

            def cancel_on_lease_expired() -> None:
                lease_expired.set()
                _schedule_handler_cancel(lost_lease=True)

            try:
                with lock.track_worker_job(cancel_handler, loop_thread_id):
                    heartbeat = Thread(
                        target=_heartbeat,
                        args=(
                            profile_id,
                            job["id"],
                            lease_token,
                            heartbeat_stop,
                            cancel_on_lost_lease,
                            epoch,
                        ),
                        kwargs={
                            "lease_started_monotonic": lease_started_monotonic,
                            "on_lease_expired": cancel_on_lease_expired,
                        },
                        name=f"job-heartbeat-{job['id'][:8]}",
                        daemon=True,
                    )
                    heartbeat.start()
                    heartbeat_joined = False

                    async def stop_heartbeat() -> None:
                        nonlocal heartbeat_joined
                        heartbeat_stop.set()
                        if heartbeat_joined:
                            return
                        outer = asyncio.current_task()
                        if outer is not None and outer.cancelling() > 0:
                            heartbeat.join(timeout=1.0)
                            heartbeat_joined = not heartbeat.is_alive()
                        else:
                            try:
                                await asyncio.to_thread(heartbeat.join)
                                heartbeat_joined = True
                            except asyncio.CancelledError:
                                heartbeat.join(timeout=1.0)
                                heartbeat_joined = not heartbeat.is_alive()
                                raise

                    async def cancel_after_stop_grace() -> None:
                        await stop.wait()
                        await asyncio.sleep(
                            max(0.0, float(JOB_STOP_GRACE_SECONDS))
                        )
                        if not handler_task.done():
                            cancel_handler()

                    stop_watcher = asyncio.create_task(
                        cancel_after_stop_grace()
                    )
                    should_record_recovery_cooldown = False
                    try:
                        result = await handler_task
                        stop_watcher.cancel()
                        await asyncio.gather(
                            stop_watcher, return_exceptions=True
                        )
                        claim.mark_closed()
                        await _drain_job_write_stages(claim)
                        if lease_lost.is_set() or claim.lease_lost.is_set():
                            completed = False
                            reset_profile_ready(profile_id)
                        else:
                            completed = await asyncio.to_thread(
                                _complete_claimed_job,
                                profile_id,
                                job["id"],
                                lease_token,
                                epoch,
                                result,
                            )
                            if job_retry_after is not None:
                                job_retry_after.pop(job["id"], None)
                            if job_aborted.is_set():
                                reset_profile_ready(profile_id)
                            elif completed and not bool(
                                job.get("_manual_recovery")
                            ):
                                should_record_recovery_cooldown = True
                    except asyncio.CancelledError:
                        outer = asyncio.current_task()
                        outer_cancelling = (
                            outer is not None and outer.cancelling() > 0
                        )
                        stop_watcher.cancel()
                        claim.mark_cancelled()
                        lock.notify_waiters()
                        if (
                            not job_aborted.is_set()
                            or outer_cancelling
                            or not handler_task.done()
                        ):
                            handler_task.cancel()
                            gather_task = asyncio.ensure_future(
                                asyncio.gather(
                                    handler_task, return_exceptions=True
                                )
                            )
                            try:
                                await asyncio.shield(gather_task)
                            except asyncio.CancelledError:
                                outer_cancelling = True
                        await _drain_job_write_stages(claim)
                        try:
                            await stop_heartbeat()
                        except asyncio.CancelledError:
                            outer_cancelling = True
                        reset_profile_ready(profile_id)
                        outer_cancelling = await _cleanup_aborted_claim(
                            outer_cancelling
                        )
                        if not job_aborted.is_set() or outer_cancelling:
                            raise
                    except ProfileDeletedError:
                        stop_watcher.cancel()
                        claim.mark_cancelled()
                        lock.notify_waiters()
                        await _drain_job_write_stages(claim)
                        raise
                    except RestoreEpochError:
                        stop_watcher.cancel()
                        claim.mark_cancelled()
                        lock.notify_waiters()
                        await _drain_job_write_stages(claim)
                        reset_profile_ready(profile_id)
                    except JobClaimError:
                        outer = asyncio.current_task()
                        outer_cancelling = (
                            outer is not None and outer.cancelling() > 0
                        )
                        stop_watcher.cancel()
                        claim.mark_cancelled()
                        lock.notify_waiters()
                        await _drain_job_write_stages(claim)
                        try:
                            await stop_heartbeat()
                        except asyncio.CancelledError:
                            outer_cancelling = True
                        reset_profile_ready(profile_id)
                        outer_cancelling = await _cleanup_aborted_claim(
                            outer_cancelling
                        )
                        if outer_cancelling:
                            raise asyncio.CancelledError
                    except Exception as exc:
                        stop_watcher.cancel()
                        claim.mark_closed()
                        await _drain_job_write_stages(claim)
                        if lease_lost.is_set() or claim.lease_lost.is_set():
                            reset_profile_ready(profile_id)
                        else:
                            if job_aborted.is_set():
                                reset_profile_ready(profile_id)
                            error_message = safe_error_message(exc, limit=2000)
                            partial_result = (
                                exc.result
                                if isinstance(exc, JobExecutionError)
                                else None
                            )
                            retryable = (
                                isinstance(exc, JobExecutionError)
                                and exc.retryable
                            )
                            try:
                                if retryable:
                                    outcome, attempt_count = await asyncio.to_thread(
                                        _requeue_retryable_job,
                                        profile_id,
                                        job["id"],
                                        lease_token,
                                        epoch,
                                        error_message,
                                        partial_result=partial_result,
                                    )
                                    if job_retry_after is not None:
                                        if outcome == "requeued":
                                            delay = _retry_backoff_seconds(attempt_count)
                                            if delay > 0:
                                                job_retry_after[job["id"]] = (
                                                    time.monotonic() + delay
                                                )
                                            else:
                                                job_retry_after.pop(job["id"], None)
                                        else:
                                            job_retry_after.pop(job["id"], None)
                                else:
                                    if job_retry_after is not None:
                                        job_retry_after.pop(job["id"], None)
                                    await asyncio.to_thread(
                                        _fail_claimed_job,
                                        profile_id,
                                        job["id"],
                                        lease_token,
                                        epoch,
                                        error_message,
                                        partial_result=partial_result,
                                    )
                            except ProfileDeletedError:
                                raise
                            except RestoreEpochError:
                                reset_profile_ready(profile_id)
                    finally:
                        claim.mark_closed()
                        lock.notify_waiters()
                        try:
                            await _drain_job_write_stages(claim)
                        except asyncio.CancelledError:
                            pass
                        if (
                            should_record_recovery_cooldown
                            and job["kind"] == "candidate_quality_recovery"
                        ):
                            last_quality_recovery_at[profile_id] = time.monotonic()
                        stop_watcher.cancel()
                        heartbeat_stop.set()
                        outer = asyncio.current_task()
                        if not (outer is not None and outer.cancelling() > 0):
                            await asyncio.gather(
                                stop_watcher, return_exceptions=True
                            )
                        await stop_heartbeat()
            finally:
                _ACTIVE_JOB_CONTEXT.reset(job_token)
    except ProfileDeletedError:
        reset_profile_ready(profile_id)
        seen_restore_generations.pop(profile_id, None)
        fenced_profiles.discard(profile_id)
        profile_retry_after.pop(profile_id, None)
        last_quality_recovery_at.pop(profile_id, None)
    except RestoreEpochError:
        reset_profile_ready(profile_id)
    except Exception:
        reset_profile_ready(profile_id)
        try:
            has_journal = await asyncio.to_thread(
                has_restore_journal, profile_id
            )
        except Exception:
            has_journal = False
        if has_journal:
            fenced_profiles.add(profile_id)
        profile_retry_after[profile_id] = time.monotonic() + PROFILE_RETRY_SECONDS
        LOGGER.exception("Worker skipped unavailable profile %s", profile_id)


async def worker_loop(handler, stop, *, max_concurrency: int | None = None):
    from .backups import has_restore_journal
    from .profiles import profile_ids
    from .tenancy import profile_scope

    loop = asyncio.get_running_loop()
    loop_thread_id = get_ident()
    resolved_max_concurrency = max(
        1,
        int(
            DEFAULT_WORKER_MAX_CONCURRENCY
            if max_concurrency is None
            else max_concurrency
        ),
    )
    last_reaped_at: dict[str, float] = {}
    ready_profiles: set[str] = set()
    ready_profile_epochs: dict[str, int] = {}
    seen_restore_generations: dict[str, int] = {}
    profile_retry_after: dict[str, float] = {}
    fenced_profiles: set[str] = set()
    last_quality_recovery_at: dict[str, float] = {}
    job_retry_after: dict[str, float] = {}
    active_profile_tasks: dict[str, asyncio.Task[None]] = {}
    next_profile_index = 0

    def reset_profile_ready(profile_id: str) -> None:
        ready_profiles.discard(profile_id)
        ready_profile_epochs.pop(profile_id, None)
        last_reaped_at.pop(profile_id, None)

    def reap_finished_tasks() -> bool:
        finished_profile_ids = [
            pid for pid, task in active_profile_tasks.items() if task.done()
        ]
        for finished_profile_id in finished_profile_ids:
            task = active_profile_tasks.pop(finished_profile_id)
            if not task.cancelled():
                exc = task.exception()
                if exc is not None:
                    raise exc
        return bool(finished_profile_ids)

    stop_wait_task = asyncio.create_task(stop.wait())
    try:
        while not stop.is_set():
            reap_finished_tasks()
            if len(active_profile_tasks) < resolved_max_concurrency:
                try:
                    active_profiles = await asyncio.to_thread(profile_ids)
                except Exception:
                    LOGGER.exception("Worker could not enumerate active profiles")
                    active_profiles = []
                if active_profiles:
                    profile_count = len(active_profiles)
                    start_index = next_profile_index % profile_count
                    for offset in range(profile_count):
                        if (
                            stop.is_set()
                            or len(active_profile_tasks) >= resolved_max_concurrency
                        ):
                            break
                        idx = (start_index + offset) % profile_count
                        next_profile_index = (idx + 1) % profile_count
                        profile_id = active_profiles[idx]
                        if profile_id in active_profile_tasks:
                            continue
                        current = time.monotonic()
                        try:
                            with profile_scope(profile_id):
                                lock = database_lock()
                                if lock.is_deleted:
                                    raise ProfileDeletedError("Profile has been deleted")
                                if lock.is_locked():
                                    continue
                                generation = profile_restore_generation()
                                if (
                                    seen_restore_generations.get(profile_id, 0)
                                    != generation
                                ):
                                    seen_restore_generations[profile_id] = generation
                                    reset_profile_ready(profile_id)
                                    profile_retry_after.pop(profile_id, None)
                                    fenced_profiles.discard(profile_id)
                            if current < profile_retry_after.get(profile_id, 0):
                                if profile_id in fenced_profiles:
                                    has_journal = await asyncio.to_thread(
                                        has_restore_journal, profile_id
                                    )
                                    if not has_journal:
                                        profile_retry_after.pop(profile_id, None)
                                        fenced_profiles.discard(profile_id)
                                    else:
                                        continue
                                else:
                                    continue
                            status, job, lease_token, epoch = await asyncio.to_thread(
                                _claim_profile_job,
                                profile_id,
                                current,
                                ready_profiles,
                                ready_profile_epochs,
                                seen_restore_generations,
                                last_reaped_at,
                                profile_retry_after,
                                fenced_profiles,
                                last_quality_recovery_at,
                                job_retry_after,
                            )
                            if status != "claimed":
                                continue
                            assert (
                                job is not None
                                and lease_token is not None
                                and epoch is not None
                            )
                            lease_started_monotonic = time.monotonic()
                            with profile_scope(profile_id), bind_restore_epoch(epoch):
                                active_profile_tasks[profile_id] = asyncio.create_task(
                                    _run_claimed_profile_job(
                                        profile_id=profile_id,
                                        job=job,
                                        lease_token=lease_token,
                                        epoch=epoch,
                                        lease_started_monotonic=lease_started_monotonic,
                                        lock=lock,
                                        handler=handler,
                                        stop=stop,
                                        loop=loop,
                                        loop_thread_id=loop_thread_id,
                                        reset_profile_ready=reset_profile_ready,
                                        seen_restore_generations=seen_restore_generations,
                                        fenced_profiles=fenced_profiles,
                                        profile_retry_after=profile_retry_after,
                                        last_quality_recovery_at=last_quality_recovery_at,
                                        job_retry_after=job_retry_after,
                                    )
                                )
                        except ProfileDeletedError:
                            reset_profile_ready(profile_id)
                            seen_restore_generations.pop(profile_id, None)
                            fenced_profiles.discard(profile_id)
                            profile_retry_after.pop(profile_id, None)
                            last_quality_recovery_at.pop(profile_id, None)
                        except RestoreEpochError:
                            reset_profile_ready(profile_id)
                        except Exception:
                            reset_profile_ready(profile_id)
                            try:
                                has_journal = await asyncio.to_thread(
                                    has_restore_journal, profile_id
                                )
                            except Exception:
                                has_journal = False
                            if has_journal:
                                fenced_profiles.add(profile_id)
                            profile_retry_after[profile_id] = (
                                current + PROFILE_RETRY_SECONDS
                            )
                            LOGGER.exception(
                                "Worker skipped unavailable profile %s", profile_id
                            )
            if stop.is_set():
                break
            if reap_finished_tasks():
                continue
            wait_tasks: set[asyncio.Task[Any]] = {
                stop_wait_task,
                *active_profile_tasks.values(),
            }
            wait_timeout = 0.5
            if job_retry_after:
                soonest_retry = min(job_retry_after.values())
                wait_timeout = min(0.5, max(0.01, soonest_retry - time.monotonic()))
            await asyncio.wait(
                wait_tasks,
                timeout=wait_timeout,
                return_when=asyncio.FIRST_COMPLETED,
            )

        reap_finished_tasks()
        if active_profile_tasks:
            results = await asyncio.gather(
                *active_profile_tasks.values(), return_exceptions=True
            )
            active_profile_tasks.clear()
            for result in results:
                if isinstance(result, BaseException) and not isinstance(
                    result, asyncio.CancelledError
                ):
                    raise result
    except asyncio.CancelledError:
        for task in active_profile_tasks.values():
            if not task.done():
                task.cancel()
        if active_profile_tasks:
            await asyncio.gather(
                *active_profile_tasks.values(), return_exceptions=True
            )
            active_profile_tasks.clear()
        raise
    finally:
        if not stop_wait_task.done():
            stop_wait_task.cancel()
        await asyncio.gather(stop_wait_task, return_exceptions=True)


def _heartbeat(
    profile_id: str,
    job_id: str,
    lease_token: str,
    stop: Event,
    on_lost_lease=None,
    expected_epoch: int | None = None,
    *,
    lease_started_monotonic: float | None = None,
    on_lease_expired=None,
) -> None:
    """Keep a live job leased so another worker cannot mistake it for a crash.

    When an exclusive profile lock defers renewal, ``try_shared()`` avoids
    piling up blocked SQLite connections and retries every
    ``JOB_DEFERRED_HEARTBEAT_RETRY_SECONDS`` so normal restores renew as soon
    as cutover finishes.  If the lock outlives ``JOB_LEASE_SECONDS``, the lease
    can no longer be guaranteed against ``_reap_abandoned_jobs()``, so
    ``on_lost_lease`` cancels the in-flight handler before another worker can
    execute a duplicate copy.
    """

    from .tenancy import profile_scope

    last_renewed_monotonic = (
        time.monotonic()
        if lease_started_monotonic is None
        else lease_started_monotonic
    )
    last_deferred_log_monotonic: float | None = None
    wait_seconds: float = min(JOB_HEARTBEAT_SECONDS, max(0.0, JOB_LEASE_SECONDS))

    while not stop.wait(wait_seconds):
        try:
            with profile_scope(profile_id), database_lock().try_shared() as acquired:
                if not acquired:
                    now_monotonic = time.monotonic()
                    if now_monotonic - last_renewed_monotonic >= JOB_LEASE_SECONDS:
                        LOGGER.warning(
                            "Lease expired for job %s while profile database lock was held; cancelling active handler",
                            job_id,
                        )
                        callback = (
                            on_lease_expired
                            if on_lease_expired is not None
                            else on_lost_lease
                        )
                        if callback is not None:
                            callback()
                        return
                    if (
                        last_deferred_log_monotonic is None
                        or now_monotonic - last_deferred_log_monotonic
                        >= JOB_HEARTBEAT_SECONDS
                    ):
                        LOGGER.info(
                            "Deferred lease renewal for job %s while profile database lock is held",
                            job_id,
                        )
                        last_deferred_log_monotonic = now_monotonic
                    remaining_lease = max(
                        0.0,
                        JOB_LEASE_SECONDS - (now_monotonic - last_renewed_monotonic),
                    )
                    wait_seconds = min(
                        JOB_HEARTBEAT_SECONDS,
                        JOB_DEFERRED_HEARTBEAT_RETRY_SECONDS,
                        remaining_lease,
                    )
                    continue
                with bind_restore_epoch(expected_epoch), transaction() as con:
                    updated = con.execute(
                        "UPDATE jobs SET heartbeat_at=? "
                        "WHERE id=? AND status='running' AND lease_token=?",
                        (now(), job_id, lease_token),
                    ).rowcount
        except (ProfileDeletedError, RestoreEpochError):
            if on_lost_lease is not None:
                on_lost_lease()
            return
        except Exception:
            now_monotonic = time.monotonic()
            if now_monotonic - last_renewed_monotonic >= JOB_LEASE_SECONDS:
                LOGGER.warning(
                    "Lease expired for job %s after renewal errors; cancelling active handler",
                    job_id,
                )
                callback = (
                    on_lease_expired
                    if on_lease_expired is not None
                    else on_lost_lease
                )
                if callback is not None:
                    callback()
                return
            LOGGER.exception("Could not renew lease for job %s", job_id)
            wait_seconds = min(
                JOB_HEARTBEAT_SECONDS,
                JOB_DEFERRED_HEARTBEAT_RETRY_SECONDS,
                max(0.0, JOB_LEASE_SECONDS - (now_monotonic - last_renewed_monotonic)),
            )
            continue
        if not updated:
            if on_lost_lease is not None:
                on_lost_lease()
            return
        last_renewed_monotonic = time.monotonic()
        last_deferred_log_monotonic = None
        wait_seconds = min(JOB_HEARTBEAT_SECONDS, max(0.0, JOB_LEASE_SECONDS))
