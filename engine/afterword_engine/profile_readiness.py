"""Shared profile-ready initialization and post-upgrade reconciliation lifecycle."""

from __future__ import annotations

from collections.abc import Callable
import logging
import math
import time

from . import database as _db_module
from . import secret_migration as _secret_migration_module
from . import source_fetch_state
from .database import (
    RestoreEpochError,
    bind_restore_epoch,
    current_restore_epoch,
    private_setting,
    row,
)
from .tenancy import ProfileDeletedError, current_profile_id

LOGGER = logging.getLogger(__name__)

ENRICHMENT_RETRY_POLL_SECONDS = 300
QUALITY_RECOVERY_CHAIN_DEFERRED_UNTIL_KEY = "candidate_quality_recovery_deferred_until"


def _quality_recovery_setting_float(key: str) -> float | None:
    raw = private_setting(key, "").strip()
    if not raw:
        return None
    try:
        value = float(raw)
    except ValueError:
        return None
    if not math.isfinite(value):
        return None
    return value


def is_quality_recovery_deferred(
    now: float | None = None,
    *,
    clock: Callable[[], float] = time.time,
) -> bool:
    deferred_until = _quality_recovery_setting_float(
        QUALITY_RECOVERY_CHAIN_DEFERRED_UNTIL_KEY
    )
    if deferred_until is None:
        return False
    current = clock() if now is None else now
    return current < deferred_until and (deferred_until - current) <= (
        ENRICHMENT_RETRY_POLL_SECONDS * 2
    )


def has_due_quality_recovery() -> bool:
    from .jobs import QUALITY_RETRY_QUARANTINED_BEFORE_KEY
    from .quality import has_candidate_quality_audit_candidates

    retry_cutoff = private_setting(QUALITY_RETRY_QUARANTINED_BEFORE_KEY, "").strip()
    if retry_cutoff:
        return has_candidate_quality_audit_candidates(
            include_quarantined=True,
            quarantine_before=retry_cutoff,
        )
    return has_candidate_quality_audit_candidates()


def _active_job(kind: str):
    return row(
        "SELECT 1 FROM jobs WHERE kind=? AND status IN ('queued','running') LIMIT 1",
        (kind,),
    )


def queue_score_policy_upgrade() -> None:
    from .jobs import enqueue_job

    if not _active_job("score") and source_fetch_state.stored_scores_need_new_policy():
        enqueue_job("score", dedupe=True)


def queue_post_upgrade_reconciliation(
    *,
    is_quality_recovery_deferred_fn: Callable[[], bool] | None = None,
    has_due_quality_recovery_fn: Callable[[], bool] | None = None,
) -> None:
    """Inspect local SQLite state and enqueue any due post-upgrade reconciliation jobs."""
    from .ingestion import (
        candidate_metadata_refresh_remaining,
        read_metadata_refresh_remaining,
        read_work_identities_refresh_remaining,
    )
    from .jobs import enqueue_job

    deferred_fn = is_quality_recovery_deferred_fn or is_quality_recovery_deferred
    has_due_fn = has_due_quality_recovery_fn or has_due_quality_recovery

    queue_score_policy_upgrade()
    if not _active_job("metadata") and candidate_metadata_refresh_remaining():
        enqueue_job("metadata", dedupe=True)
    if (
        not _active_job("candidate_quality")
        and not _active_job("candidate_quality_recovery")
        and not deferred_fn()
        and has_due_fn()
    ):
        enqueue_job("candidate_quality_recovery", dedupe=True)
    if (
        not _active_job("read_work_identities")
        and read_work_identities_refresh_remaining()
    ):
        enqueue_job("read_work_identities", dedupe=True)
    if not _active_job("read_metadata") and read_metadata_refresh_remaining():
        enqueue_job("read_metadata", dedupe=True)


def prepare_profile_ready(
    *,
    profile_id: str | None = None,
    seed_demo: bool = False,
    reconcile: bool = True,
    reconcile_fn: Callable[[], None] | None = None,
    initialize_fn: Callable[..., object] | None = None,
    migrate_secrets_fn: Callable[[], object] | None = None,
    logger: logging.Logger | None = None,
) -> int:
    """Run schema migration, best-effort secret migration, and reconciliation.

    Caller must already be inside ``profile_scope(profile_id)``. Returns the
    profile's restore epoch observed after ``initialize()`` completes.
    """
    resolved_profile_id = profile_id or current_profile_id()
    log = logger or LOGGER

    (initialize_fn or _db_module.initialize)(seed_demo=seed_demo)
    epoch = current_restore_epoch()
    with bind_restore_epoch(epoch):
        try:
            (migrate_secrets_fn or _secret_migration_module.migrate_profile_secrets)()
        except (ProfileDeletedError, RestoreEpochError):
            raise
        except Exception:
            log.warning(
                "Could not complete profile secret migration for %s; compatibility fallback keys remain active",
                resolved_profile_id,
            )
        if reconcile:
            try:
                (reconcile_fn or queue_post_upgrade_reconciliation)()
            except (ProfileDeletedError, RestoreEpochError):
                raise
            except Exception:
                log.exception(
                    "Could not queue post-upgrade reconciliation work for profile %s",
                    resolved_profile_id,
                )
    return epoch
