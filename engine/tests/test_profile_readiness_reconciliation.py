"""Regression tests for centralized profile-ready initialization and reconciliation."""

from __future__ import annotations

import json
import os
import time
import uuid

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
import pytest

from afterword_engine import backups
from afterword_engine import database as db_module
from afterword_engine import jobs as jobs_module
from afterword_engine import main as main_module
from afterword_engine import profiles as identity_store
from afterword_engine import secret_migration
from afterword_engine import source_fetch_state
from afterword_engine.config import settings
from afterword_engine.database import row, rows, transaction
from afterword_engine.main import app
from afterword_engine.profile_readiness import (
    has_due_quality_recovery,
    queue_post_upgrade_reconciliation,
)
from afterword_engine.secrets import (
    installation_key,
    installation_key_path,
    unseal_active_only,
)
from afterword_engine.tenancy import profile_scope

RECONCILIATION_KINDS = frozenset(
    {
        "score",
        "metadata",
        "candidate_quality_recovery",
        "read_work_identities",
        "read_metadata",
    }
)


def _fernet_token(key: bytes, plaintext: str) -> str:
    return "fernet:" + Fernet(key).encrypt(plaintext.encode("utf-8")).decode("utf-8")


def _seed_stale_reconciliation_state() -> None:
    """Seed local SQLite state so all 5 post-upgrade reconciliation checks are due."""
    with transaction() as con:
        con.execute("DELETE FROM jobs")
        con.execute("DELETE FROM candidate_quality")
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM reads")
        con.execute(
            "INSERT INTO reads(title,author,isbn,source,openlibrary_work_id) "
            "VALUES('Pre-upgrade Read','Archive Author','9780143127550','test','')"
        )
        con.execute("DELETE FROM sources WHERE url='https://example.com/archive'")
        source_id = con.execute(
            "INSERT INTO sources(name,kind,url,enabled) "
            "VALUES('Archive Feed','web','https://example.com/archive',1)"
        ).lastrowid
        accepted_candidate_id = con.execute(
            "INSERT INTO candidates(title,author,status,score,normalized_key,source_id) "
            "VALUES('Stale Scored Pick','Archive Author','recommended',64,'stale-scored-pick',?)",
            (source_id,),
        ).lastrowid
        con.execute(
            "INSERT OR REPLACE INTO candidate_quality("
            "candidate_id,quality_status,openlibrary_work_id,metadata_version"
            ") VALUES(?,'accepted','/works/OL99W',0)",
            (accepted_candidate_id,),
        )
        con.execute(
            "INSERT INTO candidates(title,author,status,normalized_key,source_id) "
            "VALUES('Unaudited Candidate','Policy Author','recommended','unaudited-candidate',?)",
            (source_id,),
        )
        con.execute(
            "INSERT OR REPLACE INTO settings(key,value,secret) VALUES"
            "('scores_refreshed_policy','legacy-v0-policy',0)"
        )

    assert source_fetch_state.stored_scores_need_new_policy()
    assert main_module.candidate_metadata_refresh_remaining() > 0
    assert has_due_quality_recovery()
    assert main_module.read_work_identities_refresh_remaining() > 0
    assert main_module.read_metadata_refresh_remaining() > 0


def _seed_current_up_to_date_state() -> None:
    """Ensure none of the 5 post-upgrade reconciliation checks are due."""
    with transaction() as con:
        con.execute("DELETE FROM jobs")
        con.execute("DELETE FROM candidate_quality")
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM reads")
        source_fetch_state.mark_scores_fresh(con)

    assert not source_fetch_state.stored_scores_need_new_policy()
    assert main_module.candidate_metadata_refresh_remaining() == 0
    assert not has_due_quality_recovery()
    assert main_module.read_work_identities_refresh_remaining() == 0
    assert main_module.read_metadata_refresh_remaining() == 0


def _seed_fallback_encrypted_secret(
    monkeypatch,
    *,
    setting_key: str = "nyt_api_key",
    plaintext: str = "legacy-fallback-secret-value",
) -> bytes:
    """Write a legacy on-disk key + configured root key and seal one secret with the fallback key."""
    fallback_key = Fernet.generate_key()
    key_path = installation_key_path()
    key_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    key_path.write_bytes(fallback_key)
    os.chmod(key_path, 0o600)

    root_key = Fernet.generate_key()
    monkeypatch.setenv("AFTERWORD_SECRET_KEY", root_key.decode("ascii"))
    assert installation_key() != fallback_key

    with transaction() as con:
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES(?,?,1) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value,secret=1",
            (setting_key, _fernet_token(fallback_key, plaintext)),
        )
    return fallback_key


def _write_interrupted_restore_journal(safety_backup_id: str) -> None:
    journal_path = backups._restore_journal_path()
    journal_path.write_text(
        json.dumps(
            {
                "safety_backup": safety_backup_id,
                "selected_backup": safety_backup_id,
                "had_key_file": False,
            }
        ),
        encoding="utf-8",
    )
    os.chmod(journal_path, 0o600)
    assert backups.has_restore_journal() is True


def _queued_job_counts() -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in rows("SELECT kind, COUNT(*) AS cnt FROM jobs WHERE status='queued' GROUP BY kind"):
        counts[str(item["kind"])] = int(item["cnt"])
    return counts


def _setup_admin_and_secondary_account(
    client: TestClient,
) -> tuple[dict[str, str], dict]:
    identity_store.initialize_auth()
    admin_pw = f"AdminPass-{uuid.uuid4().hex}"
    setup = client.post(
        "/auth/setup",
        json={"username": "admin", "password": admin_pw, "display_name": "Admin"},
    )
    assert setup.status_code == 200, setup.text
    admin_headers = {"x-bookward-session": setup.json()["session_token"]}

    user_pw = f"UserPass-{uuid.uuid4().hex}"
    created = client.post(
        "/admin/accounts",
        headers=admin_headers,
        json={
            "username": "alice",
            "password": user_pw,
            "display_name": "Alice",
            "role": "user",
        },
    )
    assert created.status_code == 200, created.text
    return admin_headers, created.json()


@pytest.fixture()
def initialized_legacy_db():
    identity_store.initialize_auth()
    with profile_scope("legacy"):
        db_module.initialize(seed_demo=False)


def test_admin_reenable_disabled_account_queues_all_five_reconciliation_jobs_and_dedupes(
    monkeypatch,
):
    client = TestClient(app)
    admin_headers, alice = _setup_admin_and_secondary_account(client)
    profile_id = alice["profile_id"]

    disabled = client.put(
        f"/admin/accounts/{alice['id']}/status",
        headers=admin_headers,
        json={"status": "disabled"},
    )
    assert disabled.status_code == 200, disabled.text

    with profile_scope(profile_id):
        _seed_stale_reconciliation_state()
        _seed_fallback_encrypted_secret(
            monkeypatch, plaintext="alice-disabled-secret"
        )

    reenabled = client.put(
        f"/admin/accounts/{alice['id']}/status",
        headers=admin_headers,
        json={"status": "active"},
    )
    assert reenabled.status_code == 200, reenabled.text

    with profile_scope(profile_id):
        assert _queued_job_counts() == {kind: 1 for kind in RECONCILIATION_KINDS}
        stored = row("SELECT value FROM settings WHERE key='nyt_api_key'")
        assert stored is not None
        assert unseal_active_only(stored["value"]) == "alice-disabled-secret"

    # Re-enabling again must not duplicate any queued reconciliation jobs.
    reenabled_again = client.put(
        f"/admin/accounts/{alice['id']}/status",
        headers=admin_headers,
        json={"status": "active"},
    )
    assert reenabled_again.status_code == 200, reenabled_again.text

    with profile_scope(profile_id):
        assert _queued_job_counts() == {kind: 1 for kind in RECONCILIATION_KINDS}


def test_recover_profile_for_request_migrates_secrets_and_queues_reconciliation_jobs(
    initialized_legacy_db,
    monkeypatch,
):
    profile_id = "legacy"
    with profile_scope(profile_id):
        _seed_stale_reconciliation_state()
        _seed_fallback_encrypted_secret(
            monkeypatch, plaintext="request-recovery-secret"
        )
        safety_backup = backups.create_backup()["id"]
        _write_interrupted_restore_journal(safety_backup)

    main_module._recover_profile_for_request(profile_id)

    with profile_scope(profile_id):
        assert backups.has_restore_journal() is False
        assert _queued_job_counts() == {kind: 1 for kind in RECONCILIATION_KINDS}
        stored = row("SELECT value FROM settings WHERE key='nyt_api_key'")
        assert stored is not None
        assert unseal_active_only(stored["value"]) == "request-recovery-secret"

        # Repeated recovery with already-queued jobs must stay deduplicated.
        second_backup = backups.create_backup(confirm_recovery_hold=True)["id"]
        _write_interrupted_restore_journal(second_backup)

    main_module._recover_profile_for_request(profile_id)

    with profile_scope(profile_id):
        assert backups.has_restore_journal() is False
        assert _queued_job_counts() == {kind: 1 for kind in RECONCILIATION_KINDS}


def test_worker_claim_profile_job_recovery_and_lazy_init_migrate_secrets_and_reconcile_under_epoch(
    initialized_legacy_db,
    monkeypatch,
):
    profile_id = "legacy"
    observed_epochs: list[int | None] = []

    def _recording_reconcile() -> None:
        observed_epochs.append(db_module.bound_restore_epoch())
        queue_post_upgrade_reconciliation()

    # Case 1: Worker recovers an interrupted restore under lock.try_shared() and bound epoch.
    with profile_scope(profile_id):
        _seed_stale_reconciliation_state()
        _seed_fallback_encrypted_secret(
            monkeypatch, plaintext="worker-recovery-secret"
        )
        safety_backup = backups.create_backup()["id"]
        _write_interrupted_restore_journal(safety_backup)

    ready_profiles: set[str] = {profile_id}
    ready_profile_epochs: dict[str, int] = {profile_id: 0}
    seen_restore_generations: dict[str, int] = {}
    last_reaped_at: dict[str, float] = {}
    profile_retry_after: dict[str, float] = {}
    fenced_profiles: set[str] = set()

    status, claimed_job, _lease, epoch = jobs_module._claim_profile_job(
        profile_id,
        time.monotonic(),
        ready_profiles,
        ready_profile_epochs,
        seen_restore_generations,
        last_reaped_at,
        profile_retry_after,
        fenced_profiles,
        on_profile_ready=_recording_reconcile,
    )
    assert status == "claimed"
    assert claimed_job is not None
    assert epoch is not None
    assert observed_epochs == [epoch]

    with profile_scope(profile_id):
        assert backups.has_restore_journal() is False
        all_jobs = {
            str(item["kind"]): int(item["cnt"])
            for item in rows(
                "SELECT kind, COUNT(*) AS cnt FROM jobs WHERE status IN ('queued','running') GROUP BY kind"
            )
        }
        assert all_jobs == {kind: 1 for kind in RECONCILIATION_KINDS}
        stored = row("SELECT value FROM settings WHERE key='nyt_api_key'")
        assert stored is not None
        assert unseal_active_only(stored["value"]) == "worker-recovery-secret"

    # Case 2: Worker lazily initializes a profile not yet in ready_profiles (no restore journal).
    observed_epochs.clear()
    with profile_scope(profile_id):
        _seed_stale_reconciliation_state()
        _seed_fallback_encrypted_secret(
            monkeypatch, plaintext="worker-lazy-init-secret"
        )

    lazy_ready: set[str] = set()
    lazy_epochs: dict[str, int] = {}
    status2, claimed_job2, _lease2, epoch2 = jobs_module._claim_profile_job(
        profile_id,
        time.monotonic(),
        lazy_ready,
        lazy_epochs,
        {},
        {},
        {},
        set(),
        on_profile_ready=_recording_reconcile,
    )
    assert status2 == "claimed"
    assert claimed_job2 is not None
    assert epoch2 is not None
    assert observed_epochs == [epoch2]

    with profile_scope(profile_id):
        all_jobs2 = {
            str(item["kind"]): int(item["cnt"])
            for item in rows(
                "SELECT kind, COUNT(*) AS cnt FROM jobs WHERE status IN ('queued','running') GROUP BY kind"
            )
        }
        assert all_jobs2 == {kind: 1 for kind in RECONCILIATION_KINDS}
        stored2 = row("SELECT value FROM settings WHERE key='nyt_api_key'")
        assert stored2 is not None
        assert unseal_active_only(stored2["value"]) == "worker-lazy-init-secret"

    # Repeated lazy initialization with jobs already active must not duplicate jobs.
    lazy_ready.discard(profile_id)
    status3, _claimed3, _lease3, _epoch3 = jobs_module._claim_profile_job(
        profile_id,
        time.monotonic(),
        lazy_ready,
        lazy_epochs,
        {},
        {},
        {},
        set(),
        on_profile_ready=_recording_reconcile,
    )
    assert status3 == "claimed"
    with profile_scope(profile_id):
        all_jobs3 = {
            str(item["kind"]): int(item["cnt"])
            for item in rows(
                "SELECT kind, COUNT(*) AS cnt FROM jobs WHERE status IN ('queued','running') GROUP BY kind"
            )
        }
        assert all_jobs3 == {kind: 1 for kind in RECONCILIATION_KINDS}


def test_up_to_date_profile_queues_zero_extra_jobs_across_all_three_paths():
    client = TestClient(app)
    admin_headers, alice = _setup_admin_and_secondary_account(client)
    profile_id = alice["profile_id"]

    disabled = client.put(
        f"/admin/accounts/{alice['id']}/status",
        headers=admin_headers,
        json={"status": "disabled"},
    )
    assert disabled.status_code == 200

    with profile_scope(profile_id):
        _seed_current_up_to_date_state()

    # Path 1: Re-enable up-to-date disabled account.
    reenabled = client.put(
        f"/admin/accounts/{alice['id']}/status",
        headers=admin_headers,
        json={"status": "active"},
    )
    assert reenabled.status_code == 200
    with profile_scope(profile_id):
        assert rows("SELECT kind,status FROM jobs") == []

    # Path 2: Request recovery on up-to-date profile.
    with profile_scope(profile_id):
        safety_backup = backups.create_backup()["id"]
        _write_interrupted_restore_journal(safety_backup)
    main_module._recover_profile_for_request(profile_id)
    with profile_scope(profile_id):
        assert rows("SELECT kind,status FROM jobs") == []

    # Path 3a: Worker lazy init on up-to-date profile.
    status, job, _lease, _epoch = jobs_module._claim_profile_job(
        profile_id,
        time.monotonic(),
        set(),
        {},
        {},
        {},
        {},
        set(),
        on_profile_ready=queue_post_upgrade_reconciliation,
    )
    assert status == "idle"
    assert job is None
    with profile_scope(profile_id):
        assert rows("SELECT kind,status FROM jobs") == []

    # Path 3b: Worker interrupted-restore recovery on up-to-date profile.
    with profile_scope(profile_id):
        safety_backup2 = backups.create_backup(confirm_recovery_hold=True)["id"]
        _write_interrupted_restore_journal(safety_backup2)
    status2, job2, _lease2, _epoch2 = jobs_module._claim_profile_job(
        profile_id,
        time.monotonic(),
        {profile_id},
        {},
        {},
        {},
        {},
        set(),
    )
    assert status2 == "idle"
    assert job2 is None
    with profile_scope(profile_id):
        assert rows("SELECT kind,status FROM jobs") == []


def test_profile_readiness_errors_are_non_fatal_across_all_paths(
    monkeypatch,
    caplog,
):
    client = TestClient(app)
    admin_headers, alice = _setup_admin_and_secondary_account(client)
    profile_id = alice["profile_id"]

    disabled = client.put(
        f"/admin/accounts/{alice['id']}/status",
        headers=admin_headers,
        json={"status": "disabled"},
    )
    assert disabled.status_code == 200

    def _secret_boom(*_args, **_kwargs):
        raise RuntimeError("secret migration exploded")

    def _reconcile_boom() -> None:
        raise RuntimeError("reconciliation exploded")

    monkeypatch.setattr(main_module, "migrate_profile_secrets", _secret_boom)
    monkeypatch.setattr(
        main_module, "_queue_post_upgrade_reconciliation", _reconcile_boom
    )
    monkeypatch.setattr(secret_migration, "migrate_profile_secrets", _secret_boom)

    with caplog.at_level("WARNING"):
        reenabled = client.put(
            f"/admin/accounts/{alice['id']}/status",
            headers=admin_headers,
            json={"status": "active"},
        )
    assert reenabled.status_code == 200
    assert any(
        "profile secret migration" in record.message.lower()
        for record in caplog.records
    )
    assert any(
        "post-upgrade reconciliation" in record.message.lower()
        for record in caplog.records
    )

    # Request recovery still clears the journal and keeps the profile usable despite both errors.
    with profile_scope(profile_id):
        safety_backup = backups.create_backup()["id"]
        _write_interrupted_restore_journal(safety_backup)
    caplog.clear()
    with caplog.at_level("WARNING"):
        main_module._recover_profile_for_request(profile_id)
    with profile_scope(profile_id):
        assert backups.has_restore_journal() is False
    assert any(
        "profile secret migration" in record.message.lower()
        for record in caplog.records
    )
    assert any(
        "post-upgrade reconciliation" in record.message.lower()
        for record in caplog.records
    )

    # Worker claim still transitions profile to ready and claims queued work despite both errors.
    caplog.clear()
    ready_profiles: set[str] = set()
    with caplog.at_level("WARNING"):
        status, job, _lease, _epoch = jobs_module._claim_profile_job(
            profile_id,
            time.monotonic(),
            ready_profiles,
            {},
            {},
            {},
            {},
            set(),
            on_profile_ready=_reconcile_boom,
        )
    assert profile_id in ready_profiles
    assert status == "claimed"
    assert job is not None
    assert any(
        "profile secret migration" in record.message.lower()
        for record in caplog.records
    )
    assert any(
        "post-upgrade reconciliation" in record.message.lower()
        for record in caplog.records
    )


def test_startup_with_background_loops_disabled_queues_no_reconciliation_jobs(
    tmp_path,
    monkeypatch,
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "no-loops.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.setattr(settings, "enable_background_loops", False)
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)

    identity_store.initialize_auth()
    with profile_scope("legacy"):
        db_module.initialize(seed_demo=False)
        _seed_stale_reconciliation_state()

    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200

    with profile_scope("legacy"):
        assert rows("SELECT kind,status FROM jobs") == []
