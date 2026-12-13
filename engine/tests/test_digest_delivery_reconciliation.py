from datetime import UTC, datetime, timedelta

import pytest

from afterword_engine import digest, jobs as jobs_module, maintenance
from afterword_engine.database import (
    RestoreEpochError,
    current_restore_epoch,
    initialize,
    row,
    transaction,
    upsert_setting,
)


def _insert_delivery(
    con,
    delivery_id: str,
    *,
    period_key: str = "2026-W20",
    channel: str = "discord",
    status: str = "pending",
    attempts: int = 0,
    error: str | None = None,
    updated_at: str | None = None,
    sent_at: str | None = None,
) -> None:
    if updated_at is None:
        con.execute(
            "INSERT INTO notification_deliveries("
            "id,period_key,channel,status,recipient,payload,candidate_ids,"
            "attempts,error,sent_at"
            ") VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                delivery_id,
                period_key,
                channel,
                status,
                channel,
                "{}",
                "[]",
                attempts,
                error,
                sent_at,
            ),
        )
    else:
        con.execute(
            "INSERT INTO notification_deliveries("
            "id,period_key,channel,status,recipient,payload,candidate_ids,"
            "attempts,error,created_at,updated_at,sent_at"
            ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                delivery_id,
                period_key,
                channel,
                status,
                channel,
                "{}",
                "[]",
                attempts,
                error,
                updated_at,
                updated_at,
                sent_at,
            ),
        )


def test_aborted_and_failed_digest_jobs_reconcile_pending_deliveries():
    initialize(seed_demo=False)
    epoch = current_restore_epoch()
    now_iso = jobs_module.now()
    old_ts = "2026-01-01 00:00:00"

    # 1. _requeue_aborted_job on `digest` reconciles pending rows, preserves non-empty errors,
    #    leaves sent/failed rows untouched, and respects RestoreEpochError.
    with transaction() as con:
        con.execute(
            "INSERT INTO jobs(id,kind,status,started_at,heartbeat_at,lease_token,attempts) "
            "VALUES('job-digest','digest','running',?,?,'lease-digest',1)",
            (now_iso, now_iso),
        )
        _insert_delivery(
            con,
            "del-blank",
            period_key="2026-W20",
            channel="discord",
            status="pending",
            attempts=0,
            error=None,
            updated_at=old_ts,
        )
        _insert_delivery(
            con,
            "del-existing-err",
            period_key="2026-W20",
            channel="email",
            status="pending",
            attempts=1,
            error="Existing transport error",
            updated_at=old_ts,
        )
        _insert_delivery(
            con,
            "del-sent",
            period_key="2026-W19",
            channel="discord",
            status="sent",
            attempts=1,
            updated_at=old_ts,
            sent_at=old_ts,
        )

    with pytest.raises(RestoreEpochError):
        jobs_module._requeue_aborted_job("legacy", "job-digest", "lease-digest", epoch + 1)
    assert row("SELECT status FROM notification_deliveries WHERE id='del-blank'")["status"] == "pending"

    assert jobs_module._requeue_aborted_job("legacy", "job-digest", "lease-digest", epoch) is True

    del_blank = row(
        "SELECT status,attempts,error,updated_at FROM notification_deliveries WHERE id='del-blank'"
    )
    assert del_blank["status"] == "failed"
    assert del_blank["attempts"] == 1
    assert del_blank["error"] == "Interrupted before completion"
    assert del_blank["updated_at"] != old_ts

    del_existing = row(
        "SELECT status,attempts,error,updated_at FROM notification_deliveries WHERE id='del-existing-err'"
    )
    assert del_existing["status"] == "failed"
    assert del_existing["attempts"] == 2
    assert del_existing["error"] == "Existing transport error"
    assert del_existing["updated_at"] != old_ts

    del_sent = row(
        "SELECT status,attempts,error,updated_at FROM notification_deliveries WHERE id='del-sent'"
    )
    assert del_sent == {
        "status": "sent",
        "attempts": 1,
        "error": None,
        "updated_at": old_ts,
    }

    # 2. _expire_aborted_job at JOB_MAX_ATTEMPTS on `digest:manual` records max-attempts error.
    with transaction() as con:
        con.execute(
            "INSERT INTO jobs(id,kind,status,started_at,heartbeat_at,lease_token,attempts) "
            "VALUES('job-manual','digest:manual','running',?,?,'lease-manual',?)",
            (now_iso, now_iso, jobs_module.JOB_MAX_ATTEMPTS),
        )
        _insert_delivery(
            con,
            "del-manual",
            period_key="2026-W21",
            channel="webhook",
            status="pending",
            attempts=0,
            updated_at=old_ts,
        )

    assert jobs_module._expire_aborted_job("legacy", "job-manual", "lease-manual", epoch) is True
    del_manual = row(
        "SELECT status,attempts,error,updated_at FROM notification_deliveries WHERE id='del-manual'"
    )
    assert del_manual["status"] == "failed"
    assert del_manual["attempts"] == 1
    assert del_manual["error"] == "Job lease expired after maximum attempts"
    assert del_manual["updated_at"] != old_ts

    # 3. _fail_claimed_job on `digest:force` records the job failure error.
    with transaction() as con:
        con.execute(
            "INSERT INTO jobs(id,kind,status,started_at,heartbeat_at,lease_token,attempts) "
            "VALUES('job-force','digest:force','running',?,?,'lease-force',1)",
            (now_iso, now_iso),
        )
        _insert_delivery(
            con,
            "del-force",
            period_key="2026-W22",
            channel="discord",
            status="pending",
            attempts=0,
            updated_at=old_ts,
        )

    assert (
        jobs_module._fail_claimed_job(
            "legacy", "job-force", "lease-force", epoch, "SMTP relay unreachable"
        )
        is True
    )
    del_force = row(
        "SELECT status,attempts,error FROM notification_deliveries WHERE id='del-force'"
    )
    assert del_force == {
        "status": "failed",
        "attempts": 1,
        "error": "SMTP relay unreachable",
    }

    # 4. `notification_retry:<id>` reconciles only its target pending row and leaves others alone.
    #    `digest:test:discord` never reconciles notification_deliveries.
    with transaction() as con:
        con.execute(
            "INSERT INTO jobs(id,kind,status,started_at,heartbeat_at,lease_token,attempts) "
            "VALUES('job-test','digest:test:discord','running',?,?,'lease-test',1),"
            "      ('job-retry','notification_retry:del-target','running',?,?,'lease-retry',1)",
            (now_iso, now_iso, now_iso, now_iso),
        )
        _insert_delivery(
            con,
            "del-target",
            period_key="2026-W23",
            channel="discord",
            status="pending",
            attempts=1,
            updated_at=old_ts,
        )
        _insert_delivery(
            con,
            "del-other",
            period_key="2026-W23",
            channel="email",
            status="pending",
            attempts=0,
            updated_at=old_ts,
        )

    assert (
        jobs_module._fail_claimed_job(
            "legacy", "job-test", "lease-test", epoch, "Test webhook failed"
        )
        is True
    )
    assert row("SELECT status FROM notification_deliveries WHERE id='del-target'")["status"] == "pending"
    assert row("SELECT status FROM notification_deliveries WHERE id='del-other'")["status"] == "pending"

    assert (
        jobs_module._fail_claimed_job(
            "legacy", "job-retry", "lease-retry", epoch, "Retry transport failed"
        )
        is True
    )
    assert row(
        "SELECT status,attempts,error FROM notification_deliveries WHERE id='del-target'"
    ) == {
        "status": "failed",
        "attempts": 2,
        "error": "Retry transport failed",
    }
    assert row(
        "SELECT status,attempts FROM notification_deliveries WHERE id='del-other'"
    ) == {"status": "pending", "attempts": 0}


def test_reconcile_respects_concurrent_running_digest_and_retry_jobs():
    initialize(seed_demo=False)
    epoch = current_restore_epoch()
    now_iso = jobs_module.now()

    with transaction() as con:
        con.execute(
            "INSERT INTO jobs(id,kind,status,started_at,heartbeat_at,lease_token,attempts) "
            "VALUES('job-digest-1','digest','running',?,?,'lease-1',1),"
            "      ('job-digest-2','digest:manual','running',?,?,'lease-2',1),"
            "      ('job-retry-a','notification_retry:del-retry-owned','running',?,?,'lease-ra',1)",
            (now_iso, now_iso, now_iso, now_iso, now_iso, now_iso),
        )
        _insert_delivery(
            con,
            "del-retry-owned",
            period_key="2026-W24",
            channel="discord",
            status="pending",
        )
        _insert_delivery(
            con,
            "del-orphan",
            period_key="2026-W24",
            channel="email",
            status="pending",
        )

    # Stopping job-digest-1 while job-digest-2 is still running leaves all pending rows untouched.
    assert jobs_module._requeue_aborted_job("legacy", "job-digest-1", "lease-1", epoch) is True
    assert row("SELECT status FROM notification_deliveries WHERE id='del-retry-owned'")["status"] == "pending"
    assert row("SELECT status FROM notification_deliveries WHERE id='del-orphan'")["status"] == "pending"

    # Stopping job-digest-2 reconciles del-orphan, but keeps del-retry-owned untouched because
    # notification_retry:del-retry-owned is still running.
    assert jobs_module._requeue_aborted_job("legacy", "job-digest-2", "lease-2", epoch) is True
    assert row("SELECT status FROM notification_deliveries WHERE id='del-retry-owned'")["status"] == "pending"
    orphan = row(
        "SELECT status,attempts,error FROM notification_deliveries WHERE id='del-orphan'"
    )
    assert orphan == {
        "status": "failed",
        "attempts": 1,
        "error": "Interrupted before completion",
    }


def test_reap_and_startup_recovery_respect_foreign_lease_and_sweep_stale_pending():
    initialize(seed_demo=False)
    stale_ts = (
        datetime.now(UTC) - timedelta(seconds=jobs_module.JOB_LEASE_SECONDS + 60)
    ).isoformat()
    fresh_ts = datetime.now(UTC).isoformat()

    # 1. Active foreign digest lease protects pending rows during startup recovery and reaping.
    with transaction() as con:
        con.execute(
            "INSERT INTO jobs(id,kind,status,started_at,heartbeat_at,lease_token,attempts) "
            "VALUES('job-foreign','digest','running',?,?,'lease-foreign',1)",
            (stale_ts, fresh_ts),
        )
        _insert_delivery(
            con,
            "del-foreign",
            period_key="2026-W25",
            channel="discord",
            status="pending",
            updated_at=stale_ts,
        )

    assert jobs_module.recover_orphaned_running_jobs() == 0
    assert row("SELECT status,attempts FROM notification_deliveries WHERE id='del-foreign'") == {
        "status": "pending",
        "attempts": 0,
    }

    # 2. Once the foreign digest lease expires, reaping reconciles its pending delivery.
    with transaction() as con:
        con.execute(
            "UPDATE jobs SET heartbeat_at=? WHERE id='job-foreign'",
            (stale_ts,),
        )

    assert jobs_module.recover_orphaned_running_jobs() == 1
    foreign = row(
        "SELECT status,attempts,error FROM notification_deliveries WHERE id='del-foreign'"
    )
    assert foreign == {
        "status": "failed",
        "attempts": 1,
        "error": "Interrupted before completion",
    }

    # 3. With no running digest job, stale/invalid pending rows are swept while fresh rows
    #    and rows owned by an active notification_retry job remain untouched.
    with transaction() as con:
        con.execute(
            "INSERT INTO jobs(id,kind,status,started_at,heartbeat_at,lease_token,attempts) "
            "VALUES('job-active-retry','notification_retry:del-active-retry','running',?,?,'lease-ar',1)",
            (stale_ts, fresh_ts),
        )
        _insert_delivery(
            con,
            "del-stale-orphan",
            period_key="2026-W26",
            channel="discord",
            status="pending",
            updated_at=stale_ts,
        )
        _insert_delivery(
            con,
            "del-invalid-ts",
            period_key="2026-W26",
            channel="email",
            status="pending",
            updated_at="not-a-valid-timestamp",
        )
        _insert_delivery(
            con,
            "del-fresh-orphan",
            period_key="2026-W26",
            channel="webhook",
            status="pending",
            updated_at=fresh_ts,
        )
        _insert_delivery(
            con,
            "del-active-retry",
            period_key="2026-W27",
            channel="discord",
            status="pending",
            updated_at=stale_ts,
        )

    assert jobs_module._reap_abandoned_jobs() == 0

    assert row(
        "SELECT status,attempts,error FROM notification_deliveries WHERE id='del-stale-orphan'"
    ) == {
        "status": "failed",
        "attempts": 1,
        "error": "Interrupted before completion",
    }
    assert row(
        "SELECT status,attempts,error FROM notification_deliveries WHERE id='del-invalid-ts'"
    ) == {
        "status": "failed",
        "attempts": 1,
        "error": "Interrupted before completion",
    }
    assert row(
        "SELECT status,attempts FROM notification_deliveries WHERE id='del-fresh-orphan'"
    ) == {"status": "pending", "attempts": 0}
    assert row(
        "SELECT status,attempts FROM notification_deliveries WHERE id='del-active-retry'"
    ) == {"status": "pending", "attempts": 0}


def test_digest_is_due_applies_cooldown_to_pending_and_stops_at_max_attempts():
    initialize(seed_demo=False)
    due_at = datetime(2026, 5, 18, 9, 30, tzinfo=UTC)  # Monday
    current_period = digest.period_key(due_at, "UTC")
    values = {
        "digest_enabled": "true",
        "digest_channels": "discord,email",
        "digest_day": "1",
        "digest_time": "09:00",
        "digest_timezone": "UTC",
        "digest_last_period": "",
    }

    # Recent pending row triggers 15-minute cooldown even if another channel has invalid updated_at.
    with transaction() as con:
        _insert_delivery(
            con,
            "del-invalid",
            period_key=current_period,
            channel="email",
            status="pending",
            attempts=0,
            updated_at="invalid-timestamp",
        )
        _insert_delivery(
            con,
            "del-pending-recent",
            period_key=current_period,
            channel="discord",
            status="pending",
            attempts=0,
            updated_at=(due_at - timedelta(minutes=5)).isoformat(),
        )
    assert digest.digest_is_due(values, at=due_at) is False

    # After 15 minutes pass, pending rows are no longer in cooldown.
    with transaction() as con:
        con.execute(
            "UPDATE notification_deliveries SET updated_at=? WHERE id='del-pending-recent'",
            ((due_at - timedelta(minutes=16)).isoformat(),),
        )
    assert digest.digest_is_due(values, at=due_at) is True

    # Recent failed row also triggers 15-minute cooldown.
    with transaction() as con:
        con.execute(
            "UPDATE notification_deliveries SET status='failed', updated_at=? WHERE id='del-pending-recent'",
            ((due_at - timedelta(minutes=5)).isoformat(),),
        )
    assert digest.digest_is_due(values, at=due_at) is False

    # Once all configured channels reach MAX_DELIVERY_ATTEMPTS, digest_is_due returns False
    # even after cooldown elapses.
    with transaction() as con:
        con.execute(
            "UPDATE notification_deliveries SET status='failed', attempts=?, updated_at=?",
            (digest.MAX_DELIVERY_ATTEMPTS, (due_at - timedelta(hours=1)).isoformat()),
        )
    assert digest.digest_is_due(values, at=due_at) is False


def test_prune_operational_tables_prunes_reconciled_failed_deliveries():
    initialize(seed_demo=False)
    now = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)
    old_ts = (now - timedelta(days=200)).strftime("%Y-%m-%d %H:%M:%S")
    recent_ts = (now - timedelta(days=5)).strftime("%Y-%m-%d %H:%M:%S")
    protected_period = "2026-W01"
    upsert_setting("digest_last_period", protected_period)

    with transaction() as con:
        # Protected period (even if old and failed) must be kept.
        _insert_delivery(
            con,
            "del-protected",
            period_key=protected_period,
            channel="discord",
            status="failed",
            attempts=1,
            error="Interrupted before completion",
            updated_at=old_ts,
        )
        # Keep DELIVERIES_KEEP_PER_CHANNEL recent rows for discord so older rows are eligible.
        for idx in range(maintenance.DELIVERIES_KEEP_PER_CHANNEL):
            _insert_delivery(
                con,
                f"del-recent-{idx}",
                period_key=f"2026-W{20 + idx:02d}",
                channel="discord",
                status="sent",
                attempts=1,
                updated_at=recent_ts,
                sent_at=recent_ts,
            )
        # Old reconciled failed row beyond DELIVERIES_KEEP_PER_CHANNEL should be pruned.
        _insert_delivery(
            con,
            "del-old-reconciled",
            period_key="2025-W10",
            channel="discord",
            status="failed",
            attempts=1,
            error="Interrupted before completion",
            updated_at=old_ts,
        )

    result = maintenance.prune_operational_tables(now=now)
    assert result["pruned_notification_deliveries"] == 1
    assert row("SELECT id FROM notification_deliveries WHERE id='del-old-reconciled'") is None
    assert row("SELECT id FROM notification_deliveries WHERE id='del-protected'") is not None
