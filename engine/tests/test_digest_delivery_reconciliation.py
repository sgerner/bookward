import asyncio
import json
from datetime import UTC, datetime, timedelta

import pytest

from afterword_engine import digest, jobs as jobs_module, maintenance
from afterword_engine.database import (
    RestoreEpochError,
    current_restore_epoch,
    initialize,
    private_settings,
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


def test_parse_period_key_and_monotonic_upsert_iso_week_ordering():
    initialize(seed_demo=False)

    assert digest._parse_period_key("2025-W52") == (2025, 52)
    assert digest._parse_period_key("2026-W01") == (2026, 1)
    assert digest._parse_period_key("2026-W53") == (2026, 53)
    assert digest._parse_period_key("2027-W01") == (2027, 1)

    for invalid in (
        None,
        "",
        "2026-W00",
        "2026-W54",
        "2025-W53",
        "0000-W01",
        "2026-W1",
        "2026-w01",
        " 2026-W01",
        "2026-W01\n",
        "test-abcdef123456",
        "legacy-period",
        "\u0662\u0660\u0662\u0666-W01",
    ):
        assert digest._parse_period_key(invalid) is None

    def current_last_period() -> str:
        stored = row("SELECT value FROM settings WHERE key='digest_last_period'")
        return str(stored["value"]) if stored is not None else ""

    # Malformed or test keys never overwrite an empty stored value.
    upsert_setting("digest_last_period", "")
    with transaction() as con:
        assert digest._upsert_last_period_if_newer("test-abcdef123456", con) is False
        assert digest._upsert_last_period_if_newer("not-a-period", con) is False
    assert current_last_period() == ""

    # Missing row is populated by a valid incoming key.
    with transaction() as con:
        con.execute("DELETE FROM settings WHERE key='digest_last_period'")
        assert digest._upsert_last_period_if_newer("2025-W52", con) is True
    assert current_last_period() == "2025-W52"

    # Malformed stored values, including an impossible ISO week, are replaced by a valid key.
    for malformed in ("legacy-unparseable", "2025-W53"):
        upsert_setting("digest_last_period", malformed)
        with transaction() as con:
            assert digest._upsert_last_period_if_newer("2025-W52", con) is True
        assert current_last_period() == "2025-W52"

    # An impossible incoming ISO week is rejected without changing a valid stored key.
    with transaction() as con:
        assert digest._upsert_last_period_if_newer("2025-W53", con) is False
    assert current_last_period() == "2025-W52"

    # Year boundary progression (2025-W52 -> 2026-W01) succeeds; reverse is blocked.
    with transaction() as con:
        assert digest._upsert_last_period_if_newer("2026-W01", con) is True
        assert digest._upsert_last_period_if_newer("2025-W52", con) is False
    assert current_last_period() == "2026-W01"

    # Normal forward progression and equal-period no-op.
    with transaction() as con:
        assert digest._upsert_last_period_if_newer("2026-W52", con) is True
        assert digest._upsert_last_period_if_newer("2026-W52", con) is False
        assert digest._upsert_last_period_if_newer("2026-W53", con) is True
    assert current_last_period() == "2026-W53"

    # 53-week ISO year boundary (2026-W53 -> 2027-W01) succeeds; reverse is blocked.
    with transaction() as con:
        assert digest._upsert_last_period_if_newer("2027-W01", con) is True
        assert digest._upsert_last_period_if_newer("2026-W53", con) is False
    assert current_last_period() == "2027-W01"

    # Malformed or test keys never overwrite an existing valid period.
    with transaction() as con:
        assert digest._upsert_last_period_if_newer("test-abcdef123456", con) is False
        assert digest._upsert_last_period_if_newer("2028-W99", con) is False
        assert digest._upsert_last_period_if_newer("", con) is False
    assert current_last_period() == "2027-W01"


def test_retry_historical_delivery_preserves_newer_digest_last_period(monkeypatch):
    initialize(seed_demo=False)
    due_at = datetime(2026, 12, 21, 9, 30, tzinfo=UTC)  # Monday of 2026-W52
    assert digest.period_key(due_at, "UTC") == "2026-W52"

    upsert_setting("digest_enabled", "true")
    upsert_setting("digest_channels", "discord,webhook")
    upsert_setting("digest_day", "1")
    upsert_setting("digest_time", "09:00")
    upsert_setting("digest_timezone", "UTC")
    upsert_setting("digest_webhook_url", "https://example.com/hook")
    upsert_setting("digest_last_period", "2026-W52")

    with transaction() as con:
        cand_51_id = int(
            con.execute(
                "INSERT INTO candidates(title,author,normalized_key) VALUES(?,?,?)",
                ("Book Fifty-One", "Author A", "book-fifty-one::author-a"),
            ).lastrowid
        )
        cand_50_id = int(
            con.execute(
                "INSERT INTO candidates(title,author,normalized_key) VALUES(?,?,?)",
                ("Book Fifty", "Author B", "book-fifty::author-b"),
            ).lastrowid
        )
        # These earlier picks are still eligible for their stored retries.
        con.execute(
            "UPDATE candidates SET status='recommended' WHERE id IN (?,?)",
            (cand_51_id, cand_50_id),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id IN (?,?)",
            (cand_51_id, cand_50_id),
        )
        read_id = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) VALUES(?,?,?,?,?)",
                ("Read Book", "Author R", 5, "2026-01-01", "manual"),
            ).lastrowid
        )
        quote_51_id = int(
            con.execute(
                "INSERT INTO book_quotes(read_id,quote_text) VALUES(?,?)",
                (read_id, "Quote from week 51"),
            ).lastrowid
        )
        quote_50_id = int(
            con.execute(
                "INSERT INTO book_quotes(read_id,quote_text) VALUES(?,?)",
                (read_id, "Quote from week 50"),
            ).lastrowid
        )

        # Current week 2026-W52 has discord sent but webhook absent so digest_is_due
        # would flip to True if digest_last_period regressed.
        _insert_delivery(
            con,
            "del-w52-discord",
            period_key="2026-W52",
            channel="discord",
            status="sent",
            attempts=1,
            sent_at="2026-12-21 09:05:00",
        )

        # Historical weeks 2026-W51 and 2026-W50 have discord sent and webhook failed.
        for period, cand_id, quote_id, suffix in (
            ("2026-W51", cand_51_id, quote_51_id, "w51"),
            ("2026-W50", cand_50_id, quote_50_id, "w50"),
        ):
            _insert_delivery(
                con,
                f"del-{suffix}-discord",
                period_key=period,
                channel="discord",
                status="sent",
                attempts=1,
                sent_at="2026-12-14 09:05:00",
            )
            stored_payload = {
                "period": period,
                digest._DELIVERY_PAYLOAD_RESURFACED_QUOTE_ID_KEY: quote_id,
            }
            con.execute(
                "INSERT INTO notification_deliveries("
                "id,period_key,channel,status,recipient,payload,candidate_ids,attempts,error"
                ") VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    f"del-{suffix}-webhook",
                    period,
                    "webhook",
                    "failed",
                    "https://example.com/hook",
                    json.dumps(stored_payload),
                    json.dumps([cand_id]),
                    1,
                    "Temporary outage",
                ),
            )

    sent_payloads: list[dict] = []

    async def fake_send_webhook(_config: dict, payload: dict) -> None:
        sent_payloads.append(payload)

    monkeypatch.setattr(digest, "_send_webhook", fake_send_webhook)

    assert digest.digest_is_due(private_settings(), at=due_at) is False

    for delivery_id in ("del-w51-webhook", "del-w50-webhook"):
        result = asyncio.run(digest.retry_delivery(delivery_id, values=private_settings()))
        assert result == {"id": delivery_id, "status": "sent"}
        assert row("SELECT value FROM settings WHERE key='digest_last_period'")["value"] == "2026-W52"
        assert digest.safe_digest_settings(private_settings())["last_period"] == "2026-W52"
        assert digest.digest_is_due(private_settings(), at=due_at) is False

    assert len(sent_payloads) == 2
    assert row("SELECT first_period FROM digest_items WHERE candidate_id=?", (cand_51_id,)) == {
        "first_period": "2026-W51"
    }
    assert row("SELECT first_period FROM digest_items WHERE candidate_id=?", (cand_50_id,)) == {
        "first_period": "2026-W50"
    }
    assert row("SELECT last_surfaced_at FROM book_quotes WHERE id=?", (quote_51_id,))[
        "last_surfaced_at"
    ] is not None
    assert row("SELECT last_surfaced_at FROM book_quotes WHERE id=?", (quote_50_id,))[
        "last_surfaced_at"
    ] is not None


def test_automatic_send_digest_no_new_recommendations_is_monotonic(monkeypatch):
    initialize(seed_demo=False)
    upsert_setting("digest_last_period", "2026-W52")
    values = {
        "digest_enabled": "true",
        "digest_channels": "webhook",
        "digest_webhook_url": "https://example.com/hook",
    }

    monkeypatch.setattr(digest, "period_key", lambda **_kwargs: "2026-W51")
    older_result = asyncio.run(digest.send_digest(values, automatic=True))
    assert older_result["status"] == "skipped"
    assert older_result["reason"] == "no_new_recommendations"
    assert row("SELECT value FROM settings WHERE key='digest_last_period'")["value"] == "2026-W52"

    monkeypatch.setattr(digest, "period_key", lambda **_kwargs: "2026-W53")
    newer_result = asyncio.run(digest.send_digest(values, automatic=True))
    assert newer_result["status"] == "skipped"
    assert newer_result["reason"] == "no_new_recommendations"
    assert row("SELECT value FROM settings WHERE key='digest_last_period'")["value"] == "2026-W53"
