import asyncio
import errno
import json
import logging
import sqlite3
import stat
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from auth_helpers import authenticated_headers
from cryptography.fernet import Fernet

from afterword_engine import backups, database as db_module, profiles, scoring
from afterword_engine.config import settings
from afterword_engine.database import (
    MIGRATIONS,
    RestoreEpochError,
    bind_restore_epoch,
    connect,
    current_restore_epoch,
    database_lock,
    initialize,
    private_setting,
    row,
    rows,
    transaction,
)
from afterword_engine.embeddings import content_hash, vector_blob
from afterword_engine.jobs import enqueue_job, worker_loop
from afterword_engine.main import app, handle_job, lifespan, queue_goodreads_rss_if_due
from afterword_engine.secrets import installation_key_path, seal
from afterword_engine.tenancy import profile_database_path, profile_scope


@pytest.fixture()
def database(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.setattr(settings, "backup_interval_hours", 24)
    monkeypatch.setattr(settings, "backup_retention_count", 7)
    initialize()
    return tmp_path


def test_backup_is_wal_safe_private_and_excludes_the_key(database):
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,source) VALUES(?,?,?)",
            ("WAL snapshot", "Reader", "test"),
        )
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES(?,?,1)",
            ("backup_test_secret", seal("keep this encrypted")),
        )

    wal_connection = sqlite3.connect(settings.db)
    wal_connection.execute("PRAGMA journal_mode=WAL")
    wal_connection.execute(
        "INSERT INTO reads(title,author,source) VALUES(?,?,?)",
        ("Committed in WAL", "Reader", "test"),
    )
    wal_connection.commit()
    assert Path(f"{settings.db}-wal").exists()
    try:
        backup = backups.create_backup()
    finally:
        wal_connection.close()
    snapshot = database / "backups" / f"{backup['id']}.sqlite3"
    assert snapshot.is_file()
    assert stat.S_IMODE(snapshot.stat().st_mode) == 0o600
    assert stat.S_IMODE(snapshot.parent.stat().st_mode) == 0o700
    assert not (database / "backups" / "secret.key").exists()
    key_sidecar = snapshot.with_name(f"{backup['id']}.secret.key")
    assert key_sidecar.is_file()
    assert stat.S_IMODE(key_sidecar.stat().st_mode) == 0o600
    with sqlite3.connect(snapshot) as con:
        assert con.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert con.execute("SELECT title FROM reads WHERE title='WAL snapshot'").fetchone() == ("WAL snapshot",)
        assert con.execute("SELECT title FROM reads WHERE title='Committed in WAL'").fetchone() == ("Committed in WAL",)
        encrypted = con.execute(
            "SELECT value FROM settings WHERE key='backup_test_secret'"
        ).fetchone()[0]
        assert encrypted.startswith("fernet:")
        assert "keep this encrypted" not in encrypted

    assert private_setting("backup_test_secret") == "keep this encrypted"


def test_backup_failure_keeps_a_specific_safe_diagnostic(database, monkeypatch):
    monkeypatch.setattr(
        backups,
        "_create_snapshot_unlocked",
        lambda: (_ for _ in ()).throw(OSError("backup disk is full")),
    )

    with pytest.raises(backups.BackupError, match="backup disk is full"):
        backups.create_backup()

    assert backups.backup_status()["last_error"] == "Backup failed: backup disk is full"


def test_restore_makes_a_safety_snapshot_and_recovers_all_rows(database):
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,source) VALUES(?,?,?)",
            ("Saved before restore", "Reader", "test"),
        )
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES(?,?,1)",
            ("restore_test_secret", seal("same installation key")),
        )
    selected = backups.create_backup()

    # Simulate losing the application-data volume while retaining the separate
    # backup volume. A new install gets a different generated Fernet key.
    Path(settings.db).unlink()
    Path(f"{settings.db}-wal").unlink(missing_ok=True)
    Path(f"{settings.db}-shm").unlink(missing_ok=True)
    (database / "secret.key").unlink()
    initialize()
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,source) VALUES(?,?,?)",
            ("New installation", "Reader", "test"),
        )
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES(?,?,1)",
            ("fresh_install_secret", seal("new installation key")),
        )

    result = backups.restore_backup(selected["id"])

    assert result["restored_backup"] == selected["id"]
    assert result["safety_backup"]["id"] != selected["id"]
    assert row("SELECT 1 FROM reads WHERE title='Saved before restore'") is not None
    assert row("SELECT 1 FROM reads WHERE title='New installation'") is None
    assert private_setting("restore_test_secret") == "same installation key"
    with sqlite3.connect(database / "backups" / f"{result['safety_backup']['id']}.sqlite3") as con:
        assert con.execute(
            "SELECT 1 FROM reads WHERE title='New installation'"
        ).fetchone() == (1,)


def test_restore_rejects_a_non_bookward_file_without_changing_live_data(database, caplog):
    (database / "backups").mkdir(exist_ok=True)
    invalid_id = "bookward-20260101T000000Z-deadbeef"
    invalid = database / "backups" / f"{invalid_id}.sqlite3"
    with sqlite3.connect(invalid) as con:
        con.execute("CREATE TABLE unrelated (value TEXT)")
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,source) VALUES(?,?,?)",
            ("Keep me", "Reader", "test"),
        )

    with caplog.at_level(logging.ERROR, logger="afterword_engine.backups"):
        with pytest.raises(backups.BackupError, match="not a Bookward database backup") as exc_info:
            backups.restore_backup(invalid_id)

    assert exc_info.value.__cause__ is None
    assert caplog.records == []
    assert backups.backup_status()["last_error"] == (
        "Restore failed; the previous database remains active. "
        "This file is not a Bookward database backup."
    )
    assert row("SELECT 1 FROM reads WHERE title='Keep me'") is not None


def test_backup_id_traversal_cannot_select_a_file_outside_backup_directory(database):
    outside = database / "outside.sqlite3"
    outside.write_bytes(b"do not open")

    with pytest.raises(backups.BackupError, match="valid Bookward backup"):
        backups._backup_path("../outside")

    assert outside.read_bytes() == b"do not open"


def test_restore_rejects_symlinked_snapshot_and_key_files(database):
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,source) VALUES(?,?,?)",
            ("Preserve live state", "Reader", "test"),
        )
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES(?,?,1)",
            ("symlink_test_secret", seal("expected key")),
        )
    backup = backups.create_backup()
    snapshot = database / "backups" / f"{backup['id']}.sqlite3"
    key_sidecar = snapshot.with_name(f"{backup['id']}.secret.key")

    outside_snapshot = database / "outside.sqlite3"
    outside_snapshot.write_bytes(snapshot.read_bytes())
    snapshot.unlink()
    snapshot.symlink_to(outside_snapshot)
    assert backup["id"] not in {item["id"] for item in backups.list_backups()}
    with pytest.raises(backups.BackupError, match="no longer available"):
        backups.restore_backup(backup["id"])

    snapshot.unlink()
    snapshot.write_bytes(outside_snapshot.read_bytes())
    snapshot.chmod(0o600)
    outside_key = database / "outside.key"
    original_key = key_sidecar.read_bytes()
    outside_key.write_bytes(original_key)
    key_sidecar.unlink()
    key_sidecar.symlink_to(outside_key)
    with pytest.raises(backups.BackupError, match="no generated encryption key"):
        backups.restore_backup(backup["id"])

    assert outside_key.read_bytes() == original_key
    assert row("SELECT 1 FROM reads WHERE title='Preserve live state'") is not None
    assert private_setting("symlink_test_secret") == "expected key"


def test_restore_rejects_a_mismatched_generated_key_before_replacement(database):
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,source) VALUES(?,?,?)",
            ("Live data", "Reader", "test"),
        )
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES(?,?,1)",
            ("key_check_secret", seal("expected key")),
        )
    backup = backups.create_backup()
    snapshot = database / "backups" / f"{backup['id']}.sqlite3"
    key_sidecar = snapshot.with_name(f"{backup['id']}.secret.key")
    original_key = key_sidecar.read_bytes()
    key_sidecar.write_bytes(Fernet.generate_key())
    key_sidecar.chmod(0o600)

    with pytest.raises(backups.BackupError, match="does not match"):
        backups.restore_backup(backup["id"])

    assert row("SELECT 1 FROM reads WHERE title='Live data'") is not None
    key_sidecar.write_bytes(original_key)


def _prepare_distinct_backup_and_live_state(database: Path) -> dict:
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,source) VALUES(?,?,?)",
            ("Selected snapshot", "Reader", "test"),
        )
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES(?,?,1)",
            ("selected_secret", seal("selected key")),
        )
    selected = backups.create_backup()

    Path(settings.db).unlink()
    Path(f"{settings.db}-wal").unlink(missing_ok=True)
    Path(f"{settings.db}-shm").unlink(missing_ok=True)
    (database / "secret.key").unlink()
    initialize()
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,source) VALUES(?,?,?)",
            ("Live before restore", "Reader", "test"),
        )
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES(?,?,1)",
            ("live_secret", seal("live key")),
        )
    return selected


def test_restore_rolls_back_snapshot_and_key_on_post_swap_backup_error(
    database, monkeypatch, caplog
):
    selected = _prepare_distinct_backup_and_live_state(database)
    real_clear_journal = backups._clear_restore_journal
    primary_error = backups.BackupError("post-swap check failed")
    calls = 0

    def fail_once_after_swap():
        nonlocal calls
        calls += 1
        if calls == 1:
            assert row("SELECT 1 FROM reads WHERE title='Selected snapshot'") is not None
            assert private_setting("selected_secret") == "selected key"
            raise primary_error
        real_clear_journal()

    monkeypatch.setattr(backups, "_clear_restore_journal", fail_once_after_swap)

    with caplog.at_level(logging.ERROR, logger="afterword_engine.backups"):
        with pytest.raises(backups.BackupError) as exc_info:
            backups.restore_backup(selected["id"])

    assert exc_info.value is primary_error
    assert exc_info.value.__cause__ is None
    assert caplog.records == []
    assert not backups._restore_journal_path().exists()
    assert row("SELECT 1 FROM reads WHERE title='Live before restore'") is not None
    assert row("SELECT 1 FROM reads WHERE title='Selected snapshot'") is None
    assert private_setting("live_secret") == "live key"
    assert backups.backup_status()["last_error"] == (
        "Restore failed; the previous database remains active. post-swap check failed"
    )


def test_restore_rolls_back_and_chains_unexpected_post_swap_exception(
    database, monkeypatch, caplog
):
    selected = _prepare_distinct_backup_and_live_state(database)
    real_clear_journal = backups._clear_restore_journal
    unexpected = RuntimeError("journal sync boom")
    calls = 0

    def fail_once_after_swap():
        nonlocal calls
        calls += 1
        if calls == 1:
            assert row("SELECT 1 FROM reads WHERE title='Selected snapshot'") is not None
            assert private_setting("selected_secret") == "selected key"
            raise unexpected
        real_clear_journal()

    monkeypatch.setattr(backups, "_clear_restore_journal", fail_once_after_swap)

    with caplog.at_level(logging.ERROR, logger="afterword_engine.backups"):
        with pytest.raises(backups.BackupError) as exc_info:
            backups.restore_backup(selected["id"])

    expected_message = (
        "Restore failed; the previous database remains active. journal sync boom"
    )
    assert str(exc_info.value) == expected_message
    assert exc_info.value.__cause__ is unexpected
    assert [record.getMessage() for record in caplog.records] == [
        "Bookward restore failed"
    ]
    assert caplog.records[0].exc_info[1] is unexpected
    assert not backups._restore_journal_path().exists()
    assert row("SELECT 1 FROM reads WHERE title='Live before restore'") is not None
    assert row("SELECT 1 FROM reads WHERE title='Selected snapshot'") is None
    assert private_setting("live_secret") == "live key"
    assert backups.backup_status()["last_error"] == expected_message


def test_restore_secondary_rollback_failure_chains_error_and_cleans_unswapped_stage(
    database, monkeypatch, caplog
):
    selected = _prepare_distinct_backup_and_live_state(database)
    real_copy_to_stage = backups._copy_to_stage
    primary_error = backups.BackupError("active database could not close")
    staged_paths: list[Path] = []
    copy_calls = 0

    def copy_or_fail_rollback(source: Path, directory: Path) -> Path:
        nonlocal copy_calls
        copy_calls += 1
        if copy_calls == 1:
            staged = real_copy_to_stage(source, directory)
            staged_paths.append(staged)
            return staged
        raise OSError("rollback stage copy failed")

    def fail_live_swap(
        staged: Path,
        key_source: Path | None = None,
        *,
        before_swap=None,
    ) -> None:
        if before_swap is not None:
            before_swap()
        Path(f"{staged}-wal").write_bytes(b"unswapped wal")
        raise primary_error

    monkeypatch.setattr(backups, "_copy_to_stage", copy_or_fail_rollback)
    monkeypatch.setattr(backups, "_replace_live_database", fail_live_swap)

    with caplog.at_level(logging.ERROR, logger="afterword_engine.backups"):
        with pytest.raises(backups.BackupError) as exc_info:
            backups.restore_backup(selected["id"])

    expected_message = (
        "Restore failed; automatic rollback did not complete. "
        "active database could not close"
    )
    assert exc_info.value is not primary_error
    assert str(exc_info.value) == expected_message
    assert exc_info.value.__cause__ is primary_error
    assert [record.getMessage() for record in caplog.records] == [
        "Failed to roll back an unsuccessful Bookward restore"
    ]
    assert backups.backup_status()["last_error"] == expected_message
    assert len(staged_paths) == 1
    assert not staged_paths[0].exists()
    assert not Path(f"{staged_paths[0]}-wal").exists()


def test_restore_missing_safety_backup_marks_rollback_failed(
    database, monkeypatch, caplog
):
    selected = _prepare_distinct_backup_and_live_state(database)
    primary_error = backups.BackupError("post-swap check failed")

    monkeypatch.setattr(backups, "_create_snapshot_unlocked", lambda: None)
    monkeypatch.setattr(backups, "_write_restore_journal", lambda *_args: None)
    monkeypatch.setattr(
        backups,
        "_clear_restore_journal",
        lambda: (_ for _ in ()).throw(primary_error),
    )

    with caplog.at_level(logging.ERROR, logger="afterword_engine.backups"):
        with pytest.raises(backups.BackupError) as exc_info:
            backups.restore_backup(selected["id"])

    expected_message = (
        "Restore failed; automatic rollback did not complete. post-swap check failed"
    )
    assert exc_info.value is not primary_error
    assert str(exc_info.value) == expected_message
    assert exc_info.value.__cause__ is primary_error
    assert caplog.records == []
    assert backups.backup_status()["last_error"] == expected_message


class _SimulatedCrash(BaseException):
    """Bypass except Exception blocks to model an abrupt process crash."""


@pytest.mark.parametrize("damage_mode", ["torn_bytes", "missing_file"])
def test_startup_recovery_rolls_back_an_interrupted_database_and_key_swap(
    database, damage_mode
):
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,source) VALUES(?,?,?)",
            ("Safety state", "Reader", "test"),
        )
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES(?,?,1)",
            ("recovery_test_secret", seal("safety key")),
        )
    safety = backups.create_backup()

    Path(settings.db).unlink()
    Path(f"{settings.db}-wal").unlink(missing_ok=True)
    Path(f"{settings.db}-shm").unlink(missing_ok=True)
    (database / "secret.key").unlink()
    initialize()
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,source) VALUES(?,?,?)",
            ("Partial restore", "Reader", "test"),
        )
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES(?,?,1)",
            ("partial_secret", seal("partial key")),
        )

    live_db = Path(settings.db)
    if damage_mode == "torn_bytes":
        live_db.write_bytes(b"SQLite format 3\x00torn-header-and-corrupt-pages")
        Path(f"{settings.db}-wal").write_bytes(b"corrupt-wal-frames")
        Path(f"{settings.db}-shm").write_bytes(b"corrupt-shm")
    else:
        live_db.unlink()
        Path(f"{settings.db}-wal").write_bytes(b"orphaned-wal")
        Path(f"{settings.db}-shm").unlink(missing_ok=True)

    backups._write_restore_journal(
        database / "backups" / f"{safety['id']}.sqlite3",
        database / "backups" / f"{safety['id']}.sqlite3",
    )
    journal_path = backups._restore_journal_path()
    assert journal_path.is_file()
    assert stat.S_IMODE(journal_path.stat().st_mode) == 0o600
    (database / "secret.key").unlink()

    assert backups.recover_interrupted_restore() is True
    assert not journal_path.exists()
    assert not backups._restore_journal_key_path(journal_path).exists()
    assert stat.S_IMODE(live_db.stat().st_mode) == 0o600
    assert stat.S_IMODE((database / "secret.key").stat().st_mode) == 0o600
    assert row("SELECT 1 FROM reads WHERE title='Safety state'") is not None
    assert row("SELECT 1 FROM reads WHERE title='Partial restore'") is None
    assert private_setting("recovery_test_secret") == "safety key"
    assert (
        backups.backup_status()["last_error"]
        == "An interrupted restore was rolled back to its safety backup."
    )


@pytest.mark.parametrize(
    "crash_step",
    [
        "before_journal",
        "after_journal_before_swap",
        "mid_swap",
        "after_swap_before_journal_clear",
    ],
)
def test_restore_backup_crash_injection_across_each_step(
    database, monkeypatch, crash_step
):
    from afterword_engine.database import connect

    # Create a target backup under a distinct generated key.
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,source) VALUES(?,?,?)",
            ("Target backup read", "Reader", "test"),
        )
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES(?,?,1)",
            ("restore_step_secret", seal("target-secret-value")),
        )
    target = backups.create_backup()

    # Reinitialize live profile with a new key and live state before restoring.
    Path(settings.db).unlink()
    Path(f"{settings.db}-wal").unlink(missing_ok=True)
    Path(f"{settings.db}-shm").unlink(missing_ok=True)
    (database / "secret.key").unlink()
    initialize()
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,source) VALUES(?,?,?)",
            ("Live pre-restore read", "Reader", "test"),
        )
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES(?,?,1)",
            ("restore_step_secret", seal("live-secret-value")),
        )
    expected_live_key = (database / "secret.key").read_bytes()

    with monkeypatch.context() as mp:
        if crash_step == "before_journal":
            mp.setattr(
                backups,
                "_write_restore_journal",
                lambda *_args, **_kwargs: (_ for _ in ()).throw(
                    _SimulatedCrash("before journal")
                ),
            )
        elif crash_step == "after_journal_before_swap":
            original_write_journal = backups._write_restore_journal

            def write_then_crash(*args, **kwargs):
                original_write_journal(*args, **kwargs)
                raise _SimulatedCrash("after journal before swap")

            mp.setattr(backups, "_write_restore_journal", write_then_crash)
        elif crash_step == "mid_swap":
            def crash_mid_swap(staged, key_source=None, *, before_swap=None, **_kwargs):
                if before_swap is not None:
                    before_swap()
                assert key_source is not None
                (database / "secret.key").write_bytes(key_source.read_bytes())
                Path(settings.db).write_bytes(b"SQLite format 3\x00torn-mid-swap-pages")
                Path(f"{settings.db}-wal").write_bytes(b"corrupt-mid-swap-wal")
                staged.unlink(missing_ok=True)
                raise _SimulatedCrash("mid swap after key replace")

            mp.setattr(backups, "_replace_live_database", crash_mid_swap)
        elif crash_step == "after_swap_before_journal_clear":
            mp.setattr(
                backups,
                "_clear_restore_journal",
                lambda: (_ for _ in ()).throw(
                    _SimulatedCrash("after swap before clear")
                ),
            )

        with pytest.raises(_SimulatedCrash):
            backups.restore_backup(target["id"])

    if crash_step == "before_journal":
        assert backups.has_restore_journal() is False
        assert backups.recover_interrupted_restore() is False
    else:
        assert backups.has_restore_journal() is True
        with pytest.raises(sqlite3.OperationalError, match="interrupted restore"):
            connect()
        assert backups.recover_interrupted_restore() is True
        assert backups.has_restore_journal() is False

    assert (database / "secret.key").read_bytes() == expected_live_key
    assert row("SELECT 1 FROM reads WHERE title='Live pre-restore read'") is not None
    assert row("SELECT 1 FROM reads WHERE title='Target backup read'") is None
    assert private_setting("restore_step_secret") == "live-secret-value"


def test_mid_swap_crash_without_safety_key_sidecar_prevents_key_database_mismatch(
    database, monkeypatch
):
    # Case 1: safety snapshot's .secret.key sidecar is missing, so rollback falls
    # back to the pre-swap key staged alongside the restore journal.
    with transaction() as con:
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES(?,?,1)",
            ("sidecar_fallback_secret", seal("target-key-secret")),
        )
    target = backups.create_backup()

    Path(settings.db).unlink()
    Path(f"{settings.db}-wal").unlink(missing_ok=True)
    Path(f"{settings.db}-shm").unlink(missing_ok=True)
    (database / "secret.key").unlink()
    initialize()
    with transaction() as con:
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES(?,?,1)",
            ("sidecar_fallback_secret", seal("original-live-secret")),
        )
    original_key_bytes = (database / "secret.key").read_bytes()

    def crash_after_losing_safety_sidecar(
        staged, key_source=None, *, before_swap=None, **_kwargs
    ):
        if before_swap is not None:
            before_swap()
        journal = backups._restore_journal_path()
        safety_id, _, _ = backups._read_restore_journal_meta(journal)
        safety_sidecar = database / "backups" / f"{safety_id}.secret.key"
        safety_sidecar.unlink()
        assert key_source is not None
        (database / "secret.key").write_bytes(key_source.read_bytes())
        Path(settings.db).write_bytes(b"corrupt-mid-swap-db")
        staged.unlink(missing_ok=True)
        raise _SimulatedCrash("mid swap with missing safety sidecar")

    with monkeypatch.context() as mp:
        mp.setattr(backups, "_replace_live_database", crash_after_losing_safety_sidecar)
        with pytest.raises(_SimulatedCrash):
            backups.restore_backup(target["id"])

    assert (database / "secret.key").read_bytes() != original_key_bytes
    assert backups.recover_interrupted_restore() is True
    assert (database / "secret.key").read_bytes() == original_key_bytes
    assert private_setting("sidecar_fallback_secret") == "original-live-secret"

    # Case 2: configured AFTERWORD_SECRET_KEY means _restore_key_sidecar returns None
    # (no sidecar on safety snapshot); rollback clears any stray generated secret.key.
    configured_key = Fernet.generate_key().decode()
    with monkeypatch.context() as mp:
        mp.setenv("AFTERWORD_SECRET_KEY", configured_key)
        (database / "secret.key").unlink(missing_ok=True)
        with transaction() as con:
            con.execute(
                "INSERT INTO settings(key,value,secret) VALUES(?,?,1) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                ("sidecar_fallback_secret", seal("configured-env-secret")),
            )
        assert backups.recovery_hold_active() is True
        env_safety = backups.create_backup(confirm_clear_hold=True)
        env_safety_path = database / "backups" / f"{env_safety['id']}.sqlite3"
        assert not (database / "backups" / f"{env_safety['id']}.secret.key").exists()

        backups._write_restore_journal(env_safety_path, env_safety_path)
        (database / "secret.key").write_bytes(Fernet.generate_key())
        Path(settings.db).write_bytes(b"corrupt-env-key-db")

        assert backups.recover_interrupted_restore() is True
        assert not (database / "secret.key").exists()
        assert private_setting("sidecar_fallback_secret") == "configured-env-secret"


@pytest.mark.parametrize(
    ("error_message", "error_code"),
    [
        ("disk I/O error", sqlite3.SQLITE_IOERR),
        ("unable to open database file", sqlite3.SQLITE_CANTOPEN),
    ],
)
def test_rollback_mode_tolerates_non_lock_sqlite_operational_errors(
    database, monkeypatch, error_message, error_code
):
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,source) VALUES(?,?,?)",
            ("Rollback operational error row", "Reader", "test"),
        )
    safety = backups.create_backup()
    safety_path = database / "backups" / f"{safety['id']}.sqlite3"
    backups._write_restore_journal(safety_path, safety_path)
    Path(f"{settings.db}-wal").write_bytes(b"damaged-wal")

    real_connect = backups.sqlite3.connect
    live_resolved = Path(settings.db).resolve()

    def connect_failing_live(target, *args, **kwargs):
        if not kwargs.get("uri") and Path(target).resolve() == live_resolved:
            err = sqlite3.OperationalError(error_message)
            err.sqlite_errorcode = error_code
            raise err
        return real_connect(target, *args, **kwargs)

    monkeypatch.setattr(backups.sqlite3, "connect", connect_failing_live)
    assert backups.recover_interrupted_restore() is True
    assert not backups.has_restore_journal()
    assert not Path(f"{settings.db}-wal").exists()
    monkeypatch.setattr(backups.sqlite3, "connect", real_connect)
    assert row("SELECT 1 FROM reads WHERE title='Rollback operational error row'") is not None


def test_interrupted_restore_rejects_corrupt_journal_locks_and_missing_safety_snapshot(
    database,
):
    safety = backups.create_backup()
    safety_snapshot = database / "backups" / f"{safety['id']}.sqlite3"
    journal_path = backups._restore_journal_path()

    # 1. Corrupt journal JSON surfaces a journal error and keeps the fence.
    journal_path.write_text("{corrupt-json", encoding="utf-8")
    journal_path.chmod(0o600)
    with pytest.raises(backups.BackupError, match="journal is invalid"):
        backups.recover_interrupted_restore()
    assert journal_path.is_file()
    assert backups.backup_status()["last_error"] == "The interrupted restore journal is invalid."

    # 2. Active external SQLite lock is rejected even in rollback mode.
    backups._write_restore_journal(safety_snapshot, safety_snapshot)
    external_lock = sqlite3.connect(settings.db)
    external_lock.execute("BEGIN IMMEDIATE")
    external_lock.execute(
        "INSERT INTO reads(title,author,source) VALUES('Locked row','External','test')"
    )
    try:
        with pytest.raises(
            backups.BackupError, match="could not be safely closed for restore"
        ):
            backups.recover_interrupted_restore()
        assert journal_path.is_file()
        assert (
            backups.backup_status()["last_error"]
            == "The active database could not be safely closed for restore."
        )
    finally:
        external_lock.rollback()
        external_lock.close()

    # 3. Missing safety snapshot preserves availability BackupError and keeps the fence.
    safety_snapshot.unlink()
    with pytest.raises(backups.BackupError, match="no longer available"):
        backups.recover_interrupted_restore()
    assert backups.backup_status()["last_error"] == "That backup is no longer available."
    backups._clear_restore_journal()


def test_fenced_profile_blocks_sqlite_access_and_recovers_by_restoring_another_backup_via_middleware(
    database,
):
    import asyncio
    from afterword_engine.database import connect
    from afterword_engine.tenancy import database_path_override

    headers = authenticated_headers()
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,source) VALUES(?,?,?)",
            ("Recoverable alternate snapshot", "Reader", "test"),
        )
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES(?,?,1)",
            ("alternate_backup_secret", seal("alternate-backup-key")),
        )
    visible_backup = backups.create_backup()

    missing_safety_id = "bookward-20260101T000000Z-12345678"
    journal_path = backups._restore_journal_path()
    journal_path.write_text(
        f'{{"safety_backup": "{missing_safety_id}", "selected_backup": "{visible_backup["id"]}"}}',
        encoding="utf-8",
    )
    journal_path.chmod(0o600)

    live_db = Path(settings.db)
    sentinel = b"SQLite format 3\x00unrecovered-partial-bytes"
    live_db.write_bytes(sentinel)
    (database / "secret.key").write_bytes(Fernet.generate_key())
    Path(f"{settings.db}-wal").unlink(missing_ok=True)
    Path(f"{settings.db}-shm").unlink(missing_ok=True)

    with pytest.raises(sqlite3.OperationalError, match="interrupted restore"):
        connect()
    with pytest.raises(sqlite3.OperationalError, match="interrupted restore"):
        transaction().__enter__()
    with pytest.raises(backups.BackupError, match="interrupted restore"):
        backups.create_backup()

    # Staged migrations under database_path_override still bypass the journal fence.
    staged = database / "staged-migration.sqlite3"
    with database_path_override(staged):
        initialize(seed_demo=False)
    assert staged.is_file()

    # Scheduled backup loop must not create snapshots while fenced.
    stop = asyncio.Event()

    async def stop_soon():
        await asyncio.sleep(0.05)
        stop.set()

    async def run_scheduler():
        stopper = asyncio.create_task(stop_soon())
        await backups.backup_scheduler_loop(stop)
        await stopper

    asyncio.run(run_scheduler())
    assert [item["id"] for item in backups.list_backups()] == [visible_backup["id"]]

    client = TestClient(app, headers=headers)
    assert client.get("/api/health").status_code == 200
    assert client.get("/auth/config").status_code == 200
    assert client.get("/auth/me").status_code == 200

    overview_resp = client.get("/api/overview")
    assert overview_resp.status_code == 503
    assert overview_resp.json()["detail"] == backups.RESTORE_FENCE_DETAIL
    assert str(database) not in overview_resp.text

    sync_resp = client.post("/api/sync", json={})
    assert sync_resp.status_code == 503

    create_resp = client.post("/api/backups/create", json={})
    assert create_resp.status_code == 503

    backups_resp = client.get("/api/backups")
    assert backups_resp.status_code == 200
    payload = backups_resp.json()
    assert [item["id"] for item in payload["backups"]] == [visible_backup["id"]]
    assert payload["last_error"] == "That backup is no longer available."
    assert str(database) not in backups_resp.text
    assert "secret.key" not in backups_resp.text

    # Zero bytes or sidecars were written to the fenced live database before restore.
    assert live_db.read_bytes() == sentinel
    assert not Path(f"{settings.db}-wal").exists()

    # Restoring a missing backup fails closed and leaves the fence intact.
    bad_restore = client.post(
        "/api/backups/bookward-20260101T000000Z-ffffffff/restore", json={}
    )
    assert bad_restore.status_code == 400
    assert backups.has_restore_journal() is True
    assert client.get("/api/overview").status_code == 503

    # Restoring a valid backup passes through the middleware fence and recovers the profile.
    recover_resp = client.post(f"/api/backups/{visible_backup['id']}/restore", json={})
    assert recover_resp.status_code == 200
    assert recover_resp.json()["restored_backup"] == visible_backup["id"]
    assert backups.has_restore_journal() is False

    recovered_overview = client.get("/api/overview")
    assert recovered_overview.status_code == 200
    assert "Recoverable alternate snapshot" in {
        item["title"] for item in recovered_overview.json()["history"]
    }
    assert private_setting("alternate_backup_secret") == "alternate-backup-key"


def test_restore_journal_clear_is_cli_only_and_middleware_skips_thread_hop_when_clear(
    database, monkeypatch
):
    from afterword_engine import auth_admin, main as main_module, profiles

    admin_headers = authenticated_headers()
    reader = profiles.create_account("journal-reader", "journal-reader-password-long")
    profiles.update_password(reader["id"], f"cred-{uuid.uuid4().hex}")
    reader_session, _ = profiles.create_session(reader["id"])
    reader_headers = {"x-bookward-session": reader_session}

    journal_path = backups._restore_journal_path()
    journal_path.write_text(
        '{"safety_backup": "bookward-20260101T000000Z-deadbeef"}', encoding="utf-8"
    )
    journal_path.chmod(0o600)

    client = TestClient(app)
    assert client.get("/api/overview", headers=admin_headers).status_code == 503

    # Browser/API admin surfaces can inspect the fence, but no HTTP route can clear it.
    listing = client.get("/admin/accounts", headers=admin_headers)
    assert listing.status_code == 200
    assert any(
        item["profile_id"] == "legacy" and item["has_restore_journal"]
        for item in listing.json()["fenced_profiles"]
    )
    assert "/admin/profiles/{profile_id}/restore-journal" not in app.openapi()["paths"]
    assert client.delete(
        "/admin/profiles/legacy/restore-journal", headers=reader_headers
    ).status_code == 404
    assert client.delete(
        "/admin/profiles/legacy/restore-journal", headers=admin_headers
    ).status_code == 404
    assert backups.has_restore_journal("legacy") is True

    # A host operator can still clear through the explicitly confirmed CLI command.
    auth_admin.main(["clear-journal", "legacy", "--confirm"])
    assert backups.has_restore_journal("legacy") is False

    # When no journal exists, session and API-token requests must not hop via asyncio.to_thread.
    api_token = profiles.create_profile_api_token("legacy", "Fast path check")["token"]
    real_to_thread = main_module.asyncio.to_thread
    recovery_thread_calls = 0

    async def spy_to_thread(func, /, *args, **kwargs):
        nonlocal recovery_thread_calls
        if func is main_module._recover_profile_for_request:
            recovery_thread_calls += 1
        return await real_to_thread(func, *args, **kwargs)

    monkeypatch.setattr(main_module.asyncio, "to_thread", spy_to_thread)
    assert client.get("/api/overview", headers=admin_headers).status_code == 200
    assert (
        client.get(
            "/api/v1/overview", headers={"authorization": f"Bearer {api_token}"}
        ).status_code
        == 200
    )
    assert recovery_thread_calls == 0


def test_prune_backups_retains_safety_snapshot_referenced_by_restore_journal(
    database, monkeypatch
):
    monkeypatch.setattr(settings, "backup_retention_count", 1)
    safety = backups.create_backup()
    newer_one = backups.create_backup()
    newer_two = backups.create_backup()
    # Re-create safety snapshot as an older timestamped entry to verify retention protection.
    old_id = "bookward-20200101T000000Z-abcdef01"
    old_snapshot = database / "backups" / f"{old_id}.sqlite3"
    old_sidecar = database / "backups" / f"{old_id}.secret.key"
    latest_id = backups.list_backups()[0]["id"]
    latest_snapshot = database / "backups" / f"{latest_id}.sqlite3"
    latest_sidecar = database / "backups" / f"{latest_id}.secret.key"
    old_snapshot.write_bytes(latest_snapshot.read_bytes())
    old_snapshot.chmod(0o600)
    old_sidecar.write_bytes(latest_sidecar.read_bytes())
    old_sidecar.chmod(0o600)

    backups._write_restore_journal(old_snapshot, latest_snapshot)
    try:
        backups._prune_backups()
        remaining_ids = {item["id"] for item in backups.list_backups()}
        assert old_id in remaining_ids
        assert latest_id in remaining_ids
        assert old_snapshot.is_file()
        assert old_sidecar.is_file()
    finally:
        backups._clear_restore_journal()

    backups._prune_backups()
    assert len(backups.list_backups()) == 1
    assert not old_snapshot.exists()
    assert not old_sidecar.exists()
    _ = (safety, newer_one, newer_two)


def test_restore_backup_in_process_rollback_replaces_damaged_live_database(
    database, monkeypatch
):
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,source) VALUES(?,?,?)",
            ("Target snapshot row", "Reader", "test"),
        )
    target = backups.create_backup()

    with transaction() as con:
        con.execute("DELETE FROM reads WHERE title='Target snapshot row'")
        con.execute(
            "INSERT INTO reads(title,author,source) VALUES(?,?,?)",
            ("Pre-restore live row", "Reader", "test"),
        )

    original_replace = backups._replace_live_database
    calls = 0

    def corrupt_on_initial_swap(
        staged,
        key_source=None,
        *,
        rollback=False,
        clear_generated_key=False,
        before_swap=None,
    ):
        nonlocal calls
        calls += 1
        if calls == 1:
            assert rollback is False
            if before_swap is not None:
                before_swap()
            Path(settings.db).write_bytes(b"corrupt-mid-swap-bytes")
            raise OSError(28, "No space left on device")
        assert rollback is True
        return original_replace(
            staged,
            key_source,
            rollback=rollback,
            clear_generated_key=clear_generated_key,
            before_swap=before_swap,
        )

    monkeypatch.setattr(backups, "_replace_live_database", corrupt_on_initial_swap)
    with pytest.raises(backups.BackupError, match="previous database remains active"):
        backups.restore_backup(target["id"])

    assert calls == 2
    assert not backups._restore_journal_path().exists()
    assert row("SELECT 1 FROM reads WHERE title='Pre-restore live row'") is not None


def test_backup_scheduler_interval_and_retention(database, monkeypatch):
    monkeypatch.setattr(settings, "backup_retention_count", 2)
    assert backups.backup_is_due()
    first = backups.create_backup()
    latest = datetime.fromisoformat(first["created_at"])
    assert not backups.backup_is_due(latest + timedelta(hours=23, minutes=59))
    assert backups.backup_is_due(latest + timedelta(hours=24))

    backups.create_backup()
    backups.create_backup()
    assert len(backups.list_backups()) == 2
    monkeypatch.setattr(settings, "backup_interval_hours", 0)
    assert not backups.backup_is_due(datetime.now(UTC) + timedelta(days=5))


def test_upgrade_repairs_orphaned_quality_rows_and_backup_succeeds(database):
    with sqlite3.connect(settings.db) as con:
        con.execute("PRAGMA foreign_keys=OFF")
        con.execute("DROP TRIGGER candidate_quality_after_delete")
        con.execute("DELETE FROM schema_migrations WHERE version=36")
        con.execute(
            "INSERT INTO candidates(id,title,author,normalized_key) VALUES(?,?,?,?)",
            (12345, "Retained candidate", "Author", "retained"),
        )
        con.execute("INSERT INTO candidate_quality(candidate_id) VALUES(12346)")
        assert len(con.execute("PRAGMA foreign_key_check").fetchall()) == 1

    initialize()
    with sqlite3.connect(settings.db) as con:
        assert con.execute("PRAGMA foreign_key_check").fetchall() == []
        assert con.execute(
            "SELECT candidate_id FROM candidate_quality WHERE candidate_id=12345"
        ).fetchone() == (12345,)
    assert backups.create_backup()["id"]

    with sqlite3.connect(settings.db) as con:
        con.execute("PRAGMA foreign_keys=OFF")
        con.execute("DELETE FROM candidates WHERE id=12345")
        assert con.execute(
            "SELECT candidate_id FROM candidate_quality WHERE candidate_id=12345"
        ).fetchone() is None


def test_scheduler_backs_off_only_the_failed_profile(monkeypatch):
    now = 0
    attempts = []

    def run_profile_backup(profile_id):
        attempts.append((profile_id, now))
        if profile_id == "legacy":
            raise backups.BackupError("test failure")

    async def run_scheduler():
        stop = asyncio.Event()

        async def advance_clock(wait, timeout):
            nonlocal now
            wait.close()
            now += timeout
            if now > 125:
                stop.set()
            raise TimeoutError

        monkeypatch.setattr(backups.asyncio, "wait_for", advance_clock)
        await backups.backup_scheduler_loop(stop)

    monkeypatch.setattr(backups, "monotonic", lambda: now)
    monkeypatch.setattr(backups, "BACKUP_INITIAL_DELAY_SECONDS", 5)
    monkeypatch.setattr(backups, "BACKUP_POLL_SECONDS", 60)
    monkeypatch.setattr(backups, "PROFILE_BACKUP_FAILURE_RETRY_SECONDS", 120)
    monkeypatch.setattr(backups, "_run_scheduled_auth_backup", lambda: None)
    monkeypatch.setattr(backups, "_run_scheduled_profile_backup", run_profile_backup)
    monkeypatch.setattr(profiles, "profile_ids", lambda active_only=True: ["legacy", "other"])
    monkeypatch.setattr(profiles, "disabled_profile_ids", lambda: [])
    monkeypatch.setattr(profiles, "recover_incomplete_account_erasures", lambda: None)
    asyncio.run(run_scheduler())

    assert attempts == [
        ("legacy", 5), ("other", 5), ("other", 65), ("legacy", 125), ("other", 125),
    ]


def test_backup_api_lists_only_safe_metadata_and_restores_selected_snapshot(database):
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,source) VALUES(?,?,?)",
            ("API recovery", "Reader", "test"),
        )
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES(?,?,1)",
            ("api_recovery_secret", seal("api secret")),
        )

    client = TestClient(app, headers=authenticated_headers())
    created = client.post("/api/backups/create", json={})
    assert created.status_code == 200
    backup = created.json()["backup"]
    status_response = client.get("/api/backups")
    assert status_response.status_code == 200
    status_payload = status_response.json()
    assert status_payload["last_success_at"]
    assert status_payload["backups"][0]["id"] == backup["id"]
    assert "secret.key" not in status_response.text
    assert "api secret" not in status_response.text

    with transaction() as con:
        con.execute("DELETE FROM reads WHERE title='API recovery'")
    restored = client.post(f"/api/backups/{backup['id']}/restore", json={})
    assert restored.status_code == 200
    assert restored.json()["restored_backup"] == backup["id"]
    assert row("SELECT 1 FROM reads WHERE title='API recovery'") is not None
    assert private_setting("api_recovery_secret") == "api secret"


def _backdate_profile_snapshot(backup_id: str, target_time: datetime) -> str:
    stamp = target_time.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    suffix = backup_id.rsplit("-", 1)[-1]
    aged_id = f"bookward-{stamp}-{suffix}"
    directory = backups.backup_directory()
    old_db = directory / f"{backup_id}.sqlite3"
    new_db = directory / f"{aged_id}.sqlite3"
    old_db.rename(new_db)
    old_key = directory / f"{backup_id}.secret.key"
    if old_key.exists():
        old_key.rename(directory / f"{aged_id}.secret.key")
    return aged_id


def _backdate_auth_snapshot(backup_id: str, target_time: datetime) -> str:
    stamp = target_time.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    suffix = backup_id.rsplit("-", 1)[-1]
    aged_id = f"bookward-auth-{stamp}-{suffix}"
    directory = backups.auth_backup_directory()
    (directory / f"{backup_id}.sqlite3").rename(directory / f"{aged_id}.sqlite3")
    return aged_id


def _wipe_live_data_volume(data_root: Path) -> None:
    for item in list(data_root.iterdir()):
        if item.name == "backups":
            continue
        if item.is_dir():
            for nested in list(item.rglob("*")):
                if nested.is_file() or nested.is_symlink():
                    nested.unlink()
            for nested in sorted(item.rglob("*"), reverse=True):
                if nested.is_dir():
                    nested.rmdir()
            item.rmdir()
        else:
            item.unlink()


@pytest.mark.parametrize("retention", [1, 7, 100])
def test_fresh_volume_boot_with_25h_snapshots_pauses_scheduler_across_retention(
    tmp_path: Path, monkeypatch, caplog, retention: int
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.setattr(settings, "backup_interval_hours", 24)
    monkeypatch.setattr(settings, "backup_retention_count", retention)
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)
    monkeypatch.delenv("AFTERWORD_AUTH_PASSWORD", raising=False)

    profiles.initialize_auth()
    profiles.create_first_admin("owner", "owner-password-with-enough-length")
    alice = profiles.create_account("alice", "alice-password-with-enough-length")

    aged_at = datetime.now(UTC) - timedelta(hours=25)
    with profile_scope("legacy"):
        initialize(seed_demo=False)
        with transaction() as con:
            con.execute(
                "INSERT INTO reads(title,author,source) VALUES(?,?,?)",
                ("Owner real book", "Author", "test"),
            )
        legacy_snap = _backdate_profile_snapshot(
            backups.create_backup()["id"], aged_at
        )

    with profile_scope(alice["profile_id"]):
        initialize(seed_demo=False)
        with transaction() as con:
            con.execute(
                "INSERT INTO reads(title,author,source) VALUES(?,?,?)",
                ("Alice real book", "Author", "test"),
            )
        alice_snap = _backdate_profile_snapshot(
            backups.create_backup()["id"], aged_at
        )

    auth_snap = _backdate_auth_snapshot(backups.create_auth_backup()["id"], aged_at)

    # Simulate starting on an empty /data mount before restoring auth.sqlite3.
    _wipe_live_data_volume(tmp_path)

    backups_root = (tmp_path / "backups").resolve()
    real_connect = sqlite3.connect
    opened_snapshots = []

    def tracking_connect(database_arg, *args, **kwargs):
        text = str(database_arg)
        if str(backups_root) in text:
            opened_snapshots.append(text)
        return real_connect(database_arg, *args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", tracking_connect)
    profiles.initialize_auth()
    with profile_scope("legacy"):
        initialize()
    assert opened_snapshots == []
    monkeypatch.setattr(sqlite3, "connect", real_connect)

    assert backups.auth_recovery_hold_active() is True
    assert backups.auth_backup_is_due() is False
    with profile_scope("legacy"):
        assert backups.recovery_hold_active() is True
        assert backups.backup_is_due() is False
        assert backups.backup_status()["next_backup_at"] is None
        assert [item["id"] for item in backups.list_backups()] == [legacy_snap]

    # Run backup_scheduler_loop through two poll cycles: verify warnings log each cycle and nothing is pruned.
    real_wait_for = asyncio.wait_for

    async def fast_scheduler_cycles():
        stop = asyncio.Event()
        waits = 0

        async def quick_wait(coro, timeout):
            nonlocal waits
            waits += 1
            if waits in (1, 2):
                coro.close()
                raise TimeoutError
            stop.set()
            return await real_wait_for(coro, timeout=1)

        monkeypatch.setattr(asyncio, "wait_for", quick_wait)
        try:
            await backups.backup_scheduler_loop(stop)
        finally:
            monkeypatch.setattr(asyncio, "wait_for", real_wait_for)

    with caplog.at_level(logging.WARNING, logger="afterword_engine.backups"):
        asyncio.run(fast_scheduler_cycles())

    warning_messages = [
        record.getMessage()
        for record in caplog.records
        if record.levelno == logging.WARNING
    ]
    assert (
        sum(
            "Scheduled identity-registry backup skipped while recovery hold is active"
            in msg
            for msg in warning_messages
        )
        == 2
    )
    assert (
        sum(
            "Scheduled Bookward backup skipped for profile legacy while recovery hold is active"
            in msg
            for msg in warning_messages
        )
        == 2
    )

    # Simulate repeated container restarts against the already-initialized /data volume.
    profiles.initialize_auth()
    with profile_scope("legacy"):
        initialize()
    assert backups.auth_backup_is_due() is False
    with profile_scope("legacy"):
        assert backups.backup_is_due() is False
        assert [item["id"] for item in backups.list_backups()] == [legacy_snap]
    with profile_scope(alice["profile_id"]):
        assert [item["id"] for item in backups.list_backups()] == [alice_snap]
    assert [
        item["id"] for item in backups.identity_backup_status()["backups"]
    ] == [auth_snap]


def test_multi_profile_recovery_hold_restore_and_dismissal_preserve_retention_one(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.setattr(settings, "backup_interval_hours", 24)
    monkeypatch.setattr(settings, "backup_retention_count", 1)
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)
    monkeypatch.delenv("AFTERWORD_AUTH_PASSWORD", raising=False)

    profiles.initialize_auth()
    profiles.create_first_admin("owner", "owner-password-with-enough-length")
    alice = profiles.create_account("alice", "alice-password-with-enough-length")
    bob = profiles.create_account("bob", "bob-password-with-enough-length")

    aged_at = datetime.now(UTC) - timedelta(hours=25)
    older_at = datetime.now(UTC) - timedelta(hours=50)

    monkeypatch.setattr(settings, "backup_retention_count", 7)
    with profile_scope(alice["profile_id"]):
        initialize(seed_demo=False)
        with transaction() as con:
            con.execute(
                "INSERT INTO reads(title,author,source) VALUES(?,?,?)",
                ("Alice older snapshot", "Author", "test"),
            )
        alice_older = _backdate_profile_snapshot(
            backups.create_backup()["id"], older_at
        )
        with transaction() as con:
            con.execute(
                "INSERT INTO reads(title,author,source) VALUES(?,?,?)",
                ("Alice newest snapshot", "Author", "test"),
            )
            con.execute(
                "INSERT INTO settings(key,value,secret) VALUES(?,?,1)",
                ("alice_secret", seal("alice-secret-value")),
            )
        alice_newest = _backdate_profile_snapshot(
            backups.create_backup()["id"], aged_at
        )

    with profile_scope(bob["profile_id"]):
        initialize(seed_demo=False)
        with transaction() as con:
            con.execute(
                "INSERT INTO reads(title,author,source) VALUES(?,?,?)",
                ("Bob surviving snapshot", "Author", "test"),
            )
        bob_snap = _backdate_profile_snapshot(
            backups.create_backup()["id"], aged_at
        )

    auth_snap = _backdate_auth_snapshot(backups.create_auth_backup()["id"], aged_at)
    monkeypatch.setattr(settings, "backup_retention_count", 1)

    # Lose /data completely, restore auth registry offline, then boot profiles.
    _wipe_live_data_volume(tmp_path)
    auth_restore = backups.restore_auth_backup(auth_snap)
    assert auth_restore["restored"] is True
    assert backups.auth_recovery_hold_active() is True
    assert (backups.auth_backup_directory() / f"{auth_snap}.sqlite3").is_file()
    # Offline restore onto empty /data keeps the identity recovery hold active until explicit release.
    assert backups.auth_backup_is_due() is False
    assert (
        backups.auth_backup_is_due(
            datetime.now(UTC) + timedelta(hours=24, seconds=1)
        )
        is False
    )

    profiles.initialize_auth()
    carol = profiles.create_account("carol", "carol-password-with-enough-length")
    for pid in profiles.profile_ids():
        with profile_scope(pid):
            initialize(seed_demo=pid == "legacy")

    # Carol has no prior snapshots, so scheduled backups work immediately without a hold.
    with profile_scope(carol["profile_id"]):
        assert backups.recovery_hold_active() is False
        assert backups.backup_is_due() is True

    # Alice sees newest pre-disaster snapshot at backups[0]; restore keeps hold active and retains ALL snapshots + sidecars under retention=1.
    with profile_scope(alice["profile_id"]):
        alice_status = backups.backup_status()
        assert alice_status["recovery_hold"] is True
        assert [item["id"] for item in alice_status["backups"]] == [
            alice_newest,
            alice_older,
        ]
        restored = backups.restore_backup(alice_newest)
        assert restored["restored_backup"] == alice_newest
        assert backups.recovery_hold_active() is True
        retained_ids = {item["id"] for item in backups.list_backups()}
        assert {
            alice_newest,
            alice_older,
            restored["safety_backup"]["id"],
        } <= retained_ids
        assert (
            backups.backup_directory() / f"{alice_newest}.secret.key"
        ).is_file()
        assert (
            backups.backup_directory() / f"{alice_older}.secret.key"
        ).is_file()
        assert private_setting("alice_secret") == "alice-secret-value"
        assert (
            row("SELECT 1 FROM reads WHERE title='Alice newest snapshot'")
            is not None
        )
        assert (
            backups.backup_is_due(
                datetime.now(UTC) + timedelta(hours=24, seconds=1)
            )
            is False
        )
        released_alice = backups.dismiss_recovery_hold(confirm=True)
        assert released_alice["recovery_hold"] is False
        assert backups.backup_is_due(
            datetime.now(UTC) + timedelta(hours=24, seconds=1)
        ) is True

    released_auth = backups.dismiss_auth_recovery_hold(confirm=True)
    assert released_auth["recovery_hold"] is False
    assert backups.auth_backup_is_due(
        datetime.now(UTC) + timedelta(hours=24, seconds=1)
    ) is True

    # Bob's hold remains active until Bob explicitly confirms dismissal or manual backup.
    with profile_scope(bob["profile_id"]):
        assert backups.recovery_hold_active() is True
        assert backups.backup_is_due() is False
        with pytest.raises(backups.RecoveryHoldError):
            backups.create_backup()
        with pytest.raises(backups.RecoveryHoldError):
            backups.dismiss_recovery_hold(confirm=False)
        assert backups.backup_status()["last_error"] is None
        assert [item["id"] for item in backups.list_backups()] == [bob_snap]

        dismissed = backups.dismiss_recovery_hold(confirm=True)
        assert dismissed["recovery_hold"] is False
        assert backups.backup_is_due() is True


def test_recovery_hold_api_is_read_only_for_release_and_cli_releases_holds(
    tmp_path: Path, monkeypatch, capsys, caplog
):
    import subprocess
    import sys
    from afterword_engine import auth_admin

    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.setattr(settings, "backup_interval_hours", 24)
    monkeypatch.setattr(settings, "backup_retention_count", 1)
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)
    monkeypatch.delenv("AFTERWORD_AUTH_PASSWORD", raising=False)

    owner_cred = f"pw-{uuid.uuid4().hex}"
    secret_val = f"tok-{uuid.uuid4().hex}"
    profiles.initialize_auth()
    profiles.create_first_admin("owner", owner_cred)
    with profile_scope("legacy"):
        initialize(seed_demo=False)
        with transaction() as con:
            con.execute(
                "INSERT INTO settings(key,value,secret) VALUES(?,?,1)",
                ("api_hold_secret", seal(secret_val)),
            )
        aged = _backdate_profile_snapshot(
            backups.create_backup()["id"],
            datetime.now(UTC) - timedelta(hours=25),
        )
    aged_auth = _backdate_auth_snapshot(
        backups.create_auth_backup()["id"],
        datetime.now(UTC) - timedelta(hours=25),
    )

    _wipe_live_data_volume(tmp_path)
    profiles.initialize_auth()
    admin_cred = f"pw-{uuid.uuid4().hex}"
    reader_cred = f"pw-{uuid.uuid4().hex}"
    admin = profiles.create_first_admin("new-admin", admin_cred)
    reader = profiles.create_account("new-reader", reader_cred)
    profiles.update_password(reader["id"], reader_cred)
    with profile_scope("legacy"):
        initialize()
    with profile_scope(reader["profile_id"]):
        initialize(seed_demo=False)

    admin_session, _ = profiles.create_session(admin["id"])
    reader_session, _ = profiles.create_session(reader["id"])

    client = TestClient(app)
    admin_headers = {"x-bookward-session": admin_session}
    reader_headers = {"x-bookward-session": reader_session}

    # Reconciled with #437: recovery-hold dismissal is CLI-only, not exposed over HTTP.
    openapi_paths = app.openapi()["paths"]
    assert "/api/backups/recovery-hold/dismiss" not in openapi_paths
    assert "/admin/auth-backups/recovery-hold/dismiss" not in openapi_paths
    for headers in (reader_headers, admin_headers):
        assert (
            client.post(
                "/api/backups/recovery-hold/dismiss",
                json={"confirm": True},
                headers=headers,
            ).status_code
            == 404
        )
        assert (
            client.post(
                "/admin/auth-backups/recovery-hold/dismiss",
                json={"confirm": True},
                headers=headers,
            ).status_code
            == 404
        )

    profile_status = client.get("/api/backups", headers=admin_headers)
    assert profile_status.status_code == 200
    payload = profile_status.json()
    assert payload["recovery_hold"] is True
    assert payload["backups"][0]["id"] == aged
    assert str(tmp_path) not in profile_status.text
    assert "secret.key" not in profile_status.text
    assert secret_val not in profile_status.text

    auth_status = client.get("/admin/auth-backups", headers=admin_headers)
    assert auth_status.status_code == 200
    auth_payload = auth_status.json()
    assert auth_payload["recovery_hold"] is True
    assert auth_payload["backups"][0]["id"] == aged_auth
    assert str(tmp_path) not in auth_status.text
    assert client.get("/admin/auth-backups", headers=reader_headers).status_code == 403

    blocked_create = client.post("/api/backups/create", json={}, headers=admin_headers)
    assert blocked_create.status_code == 409
    assert [item["id"] for item in backups.list_backups()] == [aged]

    confirmed_create = client.post(
        "/api/backups/create",
        json={"confirm_recovery_hold": True},
        headers=admin_headers,
    )
    assert confirmed_create.status_code == 200
    confirmed_payload = confirmed_create.json()
    assert confirmed_payload["status"]["recovery_hold"] is True
    assert [item["id"] for item in confirmed_payload["status"]["backups"]] == [
        confirmed_payload["backup"]["id"],
        aged,
    ]
    assert (backups.backup_directory() / f"{aged}.secret.key").is_file()

    # Legacy alias confirm_clear_hold remains accepted and also keeps recovery_hold=True.
    alias_create = client.post(
        "/api/backups/create",
        json={"confirm_clear_hold": True},
        headers=admin_headers,
    )
    assert alias_create.status_code == 200
    assert alias_create.json()["status"]["recovery_hold"] is True
    assert len(alias_create.json()["status"]["backups"]) == 3

    # Unconfirmed create is still blocked until the hold is explicitly released via CLI.
    assert (
        client.post("/api/backups/create", json={}, headers=admin_headers).status_code
        == 409
    )

    # CLI holds lists active holds by default, and --all includes clear profiles.
    capsys.readouterr()
    auth_admin.main(["holds"])
    holds_out = capsys.readouterr().out
    assert "auth-registry\tstatus=active\taccount=-\theld" in holds_out
    assert "legacy\tstatus=active\taccount=new-admin\theld" in holds_out
    assert reader["profile_id"] not in holds_out

    auth_admin.main(["holds", "--all"])
    holds_all_out = capsys.readouterr().out
    assert (
        f"{reader['profile_id']}\tstatus=active\taccount=new-reader\tclear"
        in holds_all_out
    )

    # CLI release-hold requires --confirm and rejects unknown/tombstoned/fenced targets.
    with pytest.raises(SystemExit) as missing_confirm:
        auth_admin.main(["release-hold", "legacy"])
    assert missing_confirm.value.code == 2
    assert "--confirm" in capsys.readouterr().err
    assert backups.recovery_hold_active() is True

    with pytest.raises(SystemExit) as bad_target:
        auth_admin.main(["release-hold", "bad\r\ntarget", "--confirm"])
    assert bad_target.value.code == 2
    capsys.readouterr()

    with pytest.raises(SystemExit) as missing_profile:
        auth_admin.main(
            ["release-hold", "00000000000000000000000000000000", "--confirm"]
        )
    assert missing_profile.value.code == 2
    capsys.readouterr()

    tomb_cred = f"pw-{uuid.uuid4().hex}"
    tomb_acct = profiles.create_account("tomb-reader", tomb_cred)
    tomb_pid = tomb_acct["profile_id"]
    profiles.delete_account(tomb_acct["id"], actor_account_id=admin["id"])
    with pytest.raises(SystemExit) as tomb_err:
        auth_admin.main(["release-hold", tomb_pid, "--confirm"])
    assert tomb_err.value.code == 2
    tomb_err_text = capsys.readouterr().err
    assert (
        "Account deletion is incomplete" in tomb_err_text
        or "Profile not found" in tomb_err_text
    )

    # Release profile hold via CLI and verify audit log + HTTP status update.
    caplog.set_level(logging.WARNING, logger="afterword_engine.auth_admin")
    caplog.clear()
    auth_admin.main(["release-hold", "legacy", "--confirm"])
    release_legacy_out = capsys.readouterr().out
    assert "Released recovery hold for profile legacy." in release_legacy_out
    assert client.get("/api/backups", headers=admin_headers).json()["recovery_hold"] is False

    # Re-running release-hold on an already clear profile is idempotent.
    auth_admin.main(["release-hold", "legacy", "--confirm"])
    assert "No active recovery hold found for profile legacy." in capsys.readouterr().out

    # Subprocess CLI invocation works for holds and release-hold auth --confirm.
    engine_dir = Path(__file__).resolve().parents[1]
    env = {
        **{k: v for k, v in __import__("os").environ.items() if not k.startswith("AFTERWORD_")},
        "AFTERWORD_DB": str(tmp_path / "afterword.db"),
    }
    sub_holds = subprocess.run(
        [sys.executable, "-m", "afterword_engine.auth_admin", "holds"],
        cwd=engine_dir,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "auth-registry\tstatus=active\taccount=-\theld" in sub_holds.stdout
    assert "legacy" not in sub_holds.stdout

    sub_release_auth = subprocess.run(
        [
            sys.executable,
            "-m",
            "afterword_engine.auth_admin",
            "release-hold",
            "auth",
            "--confirm",
        ],
        cwd=engine_dir,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "Released recovery hold for auth-registry." in sub_release_auth.stdout
    assert (
        client.get("/admin/auth-backups", headers=admin_headers).json()["recovery_hold"]
        is False
    )

    audit_warnings = [
        rec.getMessage()
        for rec in caplog.records
        if rec.name == "afterword_engine.auth_admin" and rec.levelname == "WARNING"
    ]
    assert any("profile_id=legacy" in msg and "actor=cli" in msg for msg in audit_warnings)


def test_confirmed_create_skips_prune_when_clearing_hold_and_prunes_oldest_on_next_backup(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.setattr(settings, "backup_interval_hours", 24)
    monkeypatch.setattr(settings, "backup_retention_count", 1)
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)
    monkeypatch.delenv("AFTERWORD_AUTH_PASSWORD", raising=False)

    initialize(seed_demo=False)
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,source) VALUES(?,?,?)",
            ("Pre-disaster read", "Author", "test"),
        )
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES(?,?,1)",
            ("pre_hold_secret", seal("pre-disaster-key-check")),
        )
    pre_disaster = _backdate_profile_snapshot(
        backups.create_backup()["id"],
        datetime.now(UTC) - timedelta(hours=25),
    )

    _wipe_live_data_volume(tmp_path)
    initialize(seed_demo=False)
    assert backups.recovery_hold_active() is True

    # Verify create_backup checks recovery_hold_active() only once (under database_lock).
    hold_checks = 0
    real_hold_active = backups.recovery_hold_active

    def counting_hold_active():
        nonlocal hold_checks
        hold_checks += 1
        return real_hold_active()

    monkeypatch.setattr(backups, "recovery_hold_active", counting_hold_active)
    with pytest.raises(backups.RecoveryHoldError):
        backups.create_backup()
    assert hold_checks == 1

    hold_checks = 0
    # Under retention=1, confirming Create backup now keeps the hold active and skips pruning.
    clearing = backups.create_backup(confirm_clear_hold=True)
    assert hold_checks == 1
    monkeypatch.setattr(backups, "recovery_hold_active", real_hold_active)
    assert backups.recovery_hold_active() is True
    assert [item["id"] for item in backups.list_backups()] == [
        clearing["id"],
        pre_disaster,
    ]
    assert (backups.backup_directory() / f"{pre_disaster}.secret.key").is_file()
    assert (backups.backup_directory() / f"{clearing['id']}.secret.key").is_file()
    with pytest.raises(backups.RecoveryHoldError):
        backups.create_backup()

    # After explicit operator release, normal retention=2 pruning evicts only the oldest snapshot (pre_disaster).
    clearing_aged = _backdate_profile_snapshot(
        clearing["id"],
        datetime.now(UTC) - timedelta(hours=1),
    )
    assert backups.dismiss_recovery_hold(confirm=True)["recovery_hold"] is False
    monkeypatch.setattr(settings, "backup_retention_count", 2)
    subsequent = backups.create_backup()
    assert [item["id"] for item in backups.list_backups()] == [
        subsequent["id"],
        clearing_aged,
    ]
    assert not (backups.backup_directory() / f"{pre_disaster}.sqlite3").exists()
    assert not (backups.backup_directory() / f"{pre_disaster}.secret.key").exists()
    assert (backups.backup_directory() / f"{clearing_aged}.secret.key").is_file()
    assert (backups.backup_directory() / f"{subsequent['id']}.secret.key").is_file()


def test_recovery_hold_checks_fail_closed_on_sqlite_errors(
    tmp_path: Path, monkeypatch, caplog
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.setattr(settings, "backup_interval_hours", 24)
    monkeypatch.setattr(settings, "backup_retention_count", 1)
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)
    monkeypatch.delenv("AFTERWORD_AUTH_PASSWORD", raising=False)

    profiles.initialize_auth()
    profiles.create_first_admin("owner", "owner-password-with-enough-length")
    with profile_scope("legacy"):
        initialize(seed_demo=False)
        legacy_snap = _backdate_profile_snapshot(
            backups.create_backup()["id"],
            datetime.now(UTC) - timedelta(hours=25),
        )
    auth_snap = _backdate_auth_snapshot(
        backups.create_auth_backup()["id"],
        datetime.now(UTC) - timedelta(hours=25),
    )

    assert backups.backup_is_due() is True
    assert backups.auth_backup_is_due() is True
    healthy_profile_status = backups.backup_status()
    assert healthy_profile_status["recovery_hold"] is False
    assert healthy_profile_status["next_backup_at"] is not None
    assert backups.identity_backup_status()["recovery_hold"] is False

    real_profile_connect = backups.connect
    real_sqlite_connect = sqlite3.connect

    def locked_profile_connect(*_args, **_kwargs):
        raise sqlite3.OperationalError("database is locked")

    auth_file_resolved = str(profiles.auth_path().resolve())

    def locked_auth_sqlite_connect(target, *args, **kwargs):
        if auth_file_resolved in str(target):
            raise sqlite3.OperationalError("database is locked")
        return real_sqlite_connect(target, *args, **kwargs)

    monkeypatch.setattr(backups, "connect", locked_profile_connect)
    monkeypatch.setattr(sqlite3, "connect", locked_auth_sqlite_connect)

    assert backups._recovery_hold_value() is True
    assert backups.recovery_hold_active() is True
    assert backups.backup_is_due() is False
    locked_profile_status = backups.backup_status()
    assert locked_profile_status["recovery_hold"] is True
    assert locked_profile_status["recovery_hold_at"] is None
    assert locked_profile_status["next_backup_at"] is None
    assert locked_profile_status["last_error"] == "Backup status is temporarily unavailable."

    assert backups._auth_recovery_hold_value() is True
    assert backups.auth_recovery_hold_active() is True
    assert backups.auth_backup_is_due() is False
    locked_auth_status = backups.identity_backup_status()
    assert locked_auth_status["recovery_hold"] is True
    assert locked_auth_status["recovery_hold_at"] is None
    assert (
        locked_auth_status["last_error"]
        == "Identity backup status is temporarily unavailable."
    )

    real_wait_for = asyncio.wait_for

    async def locked_scheduler_cycle():
        stop = asyncio.Event()
        waits = 0

        async def quick_wait(coro, timeout):
            nonlocal waits
            waits += 1
            if waits == 1:
                coro.close()
                raise TimeoutError
            stop.set()
            return await real_wait_for(coro, timeout=1)

        monkeypatch.setattr(asyncio, "wait_for", quick_wait)
        try:
            await backups.backup_scheduler_loop(stop)
        finally:
            monkeypatch.setattr(asyncio, "wait_for", real_wait_for)

    # Allow profile_ids() to return ["legacy"] so both auth and profile transient-lock log paths execute.
    monkeypatch.setattr(profiles, "profile_ids", lambda: ["legacy"])
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="afterword_engine.backups"):
        asyncio.run(locked_scheduler_cycle())

    transient_messages = [record.getMessage() for record in caplog.records]
    assert any(
        "Scheduled identity-registry backup skipped because recovery hold status could not be read"
        in msg
        for msg in transient_messages
    )
    assert any(
        "Scheduled Bookward backup skipped for profile legacy because recovery hold status could not be read"
        in msg
        for msg in transient_messages
    )
    assert not any("recovery hold is active" in msg for msg in transient_messages)

    monkeypatch.setattr(backups, "connect", real_profile_connect)
    monkeypatch.setattr(sqlite3, "connect", real_sqlite_connect)
    assert [item["id"] for item in backups.list_backups()] == [legacy_snap]
    assert [
        item["id"] for item in backups.identity_backup_status()["backups"]
    ] == [auth_snap]

    # Also verify real on-disk SQLite corruption fails closed in both predicates and status readers.
    for suffix in ("", "-wal", "-shm"):
        Path(f"{settings.db}{suffix}").unlink(missing_ok=True)
        Path(f"{profiles.auth_path()}{suffix}").unlink(missing_ok=True)
    Path(settings.db).write_bytes(b"not a valid sqlite file")
    profiles.auth_path().write_bytes(b"not a valid sqlite file")

    assert backups._recovery_hold_value() is True
    assert backups._auth_recovery_hold_value() is True
    assert backups.backup_is_due() is False
    assert backups.auth_backup_is_due() is False
    corrupt_profile_status = backups.backup_status()
    assert corrupt_profile_status["recovery_hold"] is True
    assert corrupt_profile_status["recovery_hold_at"] is None
    assert corrupt_profile_status["next_backup_at"] is None
    corrupt_auth_status = backups.identity_backup_status()
    assert corrupt_auth_status["recovery_hold"] is True
    assert corrupt_auth_status["recovery_hold_at"] is None


def test_populated_databases_without_meta_tables_do_not_trip_recovery_hold(
    tmp_path: Path, monkeypatch
):
    from afterword_engine.database import SCHEMA

    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)
    monkeypatch.delenv("AFTERWORD_AUTH_PASSWORD", raising=False)

    profiles.initialize_auth()
    profiles.create_first_admin("owner", "owner-password-with-enough-length")
    initialize(seed_demo=False)
    backups.create_backup()
    backups.create_auth_backup()

    # Replace live profile DB with a populated v1 database that predates schema_migrations.
    for suffix in ("", "-wal", "-shm"):
        Path(f"{settings.db}{suffix}").unlink(missing_ok=True)
    with sqlite3.connect(settings.db) as con:
        con.executescript(SCHEMA)
        con.execute(
            "INSERT INTO reads(title,author,source) VALUES(?,?,?)",
            ("Existing book", "Author", "test"),
        )
        con.commit()
    with sqlite3.connect(profiles.auth_path()) as con:
        con.execute("DROP TABLE auth_meta")
        con.commit()

    profiles.initialize_auth()
    initialize(seed_demo=False)

    assert backups.auth_recovery_hold_active() is False
    assert backups.recovery_hold_active() is False
    assert row("SELECT 1 FROM reads WHERE title='Existing book'") is not None


def test_recovery_hold_lock_order_and_lifespan_legacy_active_gate(
    tmp_path: Path, monkeypatch
):
    import uuid
    import afterword_engine.main as main_mod

    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)
    monkeypatch.delenv("AFTERWORD_AUTH_PASSWORD", raising=False)

    profiles.initialize_auth()
    owner_cred = f"owner-{uuid.uuid4().hex}"
    profiles.create_first_admin("owner", owner_cred)
    initialize(seed_demo=False)
    legacy_snap = backups.create_backup()["id"]
    auth_snap = backups.create_auth_backup()["id"]
    _wipe_live_data_volume(tmp_path)

    # 1. When legacy is active, initialize_auth() runs first, then legacy
    # recover_interrupted_restore() runs before initialize(); if recovery fails,
    # legacy initialize() is skipped while startup isolation lets auth boot.
    fail_events: list[tuple[str, str | None]] = []
    real_init_auth = profiles.initialize_auth
    real_init_db = main_mod.initialize

    async def noop_worker(_handler, stop):
        await stop.wait()

    async def noop_loop(stop):
        await stop.wait()

    def fail_interrupted_restore():
        from afterword_engine.tenancy import current_profile_id

        fail_events.append(("recover", current_profile_id()))
        raise backups.BackupError("simulated interrupted restore failure")

    def record_fail_init_auth():
        fail_events.append(("initialize_auth", None))
        return real_init_auth()

    def record_fail_init_db(*args, **kwargs):
        from afterword_engine.tenancy import current_profile_id

        fail_events.append(("initialize_db", current_profile_id()))
        return real_init_db(*args, **kwargs)

    monkeypatch.setattr(main_mod, "worker_loop", noop_worker)
    monkeypatch.setattr(main_mod, "source_scheduler_loop", noop_loop)
    monkeypatch.setattr(main_mod, "digest_scheduler_loop", noop_loop)
    monkeypatch.setattr(main_mod, "goodreads_rss_scheduler_loop", noop_loop)
    monkeypatch.setattr(main_mod, "backup_scheduler_loop", noop_loop)
    monkeypatch.setattr(
        main_mod, "recover_interrupted_restore", fail_interrupted_restore
    )
    monkeypatch.setattr(profiles, "initialize_auth", record_fail_init_auth)
    monkeypatch.setattr(main_mod, "initialize", record_fail_init_db)

    async def run_lifespan():
        async with lifespan(app):
            pass

    asyncio.run(run_lifespan())
    assert fail_events == [("initialize_auth", None), ("recover", "legacy")]
    assert not (tmp_path / "afterword.db").exists()
    assert backups.auth_recovery_hold_active() is True
    assert [
        item["id"] for item in backups.identity_backup_status()["backups"]
    ] == [auth_snap]

    # 2. If legacy storage is inactive (e.g. legacy account disabled/erased) and a
    # stale legacy restore journal sits on disk, lifespan must NOT run
    # recover_interrupted_restore("legacy") or resurrect afterword.db.
    _wipe_live_data_volume(tmp_path)
    monkeypatch.setattr(profiles, "initialize_auth", real_init_auth)
    monkeypatch.setattr(main_mod, "initialize", real_init_db)
    profiles.initialize_auth()
    legacy_owner = profiles.create_first_admin("legacy-owner", f"lo-{uuid.uuid4().hex}")
    profiles.create_account(
        "second-admin", f"sa-{uuid.uuid4().hex}", role="admin"
    )
    profiles.set_account_status(legacy_owner["id"], "disabled")
    assert "legacy" not in profiles.profile_ids()
    stale_journal = backups._restore_journal_path("legacy")
    stale_journal.write_text(
        json.dumps(
            {
                "safety_backup": legacy_snap,
                "selected_backup": legacy_snap,
                "had_key_file": False,
            }
        ),
        encoding="utf-8",
    )

    inactive_events: list[tuple[str, str | None]] = []

    def record_recover():
        from afterword_engine.tenancy import current_profile_id

        inactive_events.append(("recover", current_profile_id()))
        return backups.recover_interrupted_restore()

    monkeypatch.setattr(main_mod, "recover_interrupted_restore", record_recover)
    asyncio.run(run_lifespan())
    assert ("recover", "legacy") not in inactive_events
    assert not (tmp_path / "afterword.db").exists()
    stale_journal.unlink(missing_ok=True)

    # 3. Verify lock acquisition ordering: _profile_backup_lock -> database_lock
    # across create_backup(confirm_clear_hold=True), dismiss_recovery_hold, and
    # dismiss_auth_recovery_hold, with hold check + clear inside shared DB lock.
    _wipe_live_data_volume(tmp_path)
    profiles.initialize_auth()
    initialize(seed_demo=False)
    assert backups.recovery_hold_active() is True
    assert backups.auth_recovery_hold_active() is True

    lock_events: list[tuple[str, str, Path]] = []
    real_backup_lock = backups._profile_backup_lock
    real_database_lock = backups.database_lock
    real_recovery_hold_active = backups.recovery_hold_active
    active_holds: set[tuple[str, Path]] = set()
    hold_checked_under_locks: list[tuple[bool, bool]] = []

    class TrackingBackupLockWrapper:
        def __init__(self, path=None):
            resolved = Path(path) if path is not None else backups.profile_database_path()
            self._path = resolved
            self._lock = real_backup_lock(resolved)

        def __enter__(self):
            self._lock.__enter__()
            lock_events.append(("enter_backup_lock", "exclusive", self._path))
            active_holds.add(("backup", self._path))
            return self._lock

        def __exit__(self, exc_type, exc_val, exc_tb):
            active_holds.discard(("backup", self._path))
            lock_events.append(("exit_backup_lock", "exclusive", self._path))
            return self._lock.__exit__(exc_type, exc_val, exc_tb)

        def try_acquire(self):
            return self._lock.try_acquire()

    class TrackingDatabaseLockWrapper:
        def __init__(self, path=None):
            resolved = Path(path) if path is not None else backups.profile_database_path()
            self._path = resolved
            self._lock = real_database_lock(resolved)

        def __enter__(self):
            self._lock.__enter__()
            lock_events.append(("enter_db_lock", "exclusive", self._path))
            active_holds.add(("db_exclusive", self._path))
            return self._lock

        def __exit__(self, exc_type, exc_val, exc_tb):
            active_holds.discard(("db_exclusive", self._path))
            lock_events.append(("exit_db_lock", "exclusive", self._path))
            return self._lock.__exit__(exc_type, exc_val, exc_tb)

        @contextmanager
        def shared(self):
            with self._lock.shared() as inner:
                lock_events.append(("enter_db_lock", "shared", self._path))
                active_holds.add(("db_shared", self._path))
                try:
                    yield inner
                finally:
                    active_holds.discard(("db_shared", self._path))
                    lock_events.append(("exit_db_lock", "shared", self._path))

        def try_shared(self, **kwargs):
            return self._lock.try_shared(**kwargs)

        def __getattr__(self, name):
            return getattr(self._lock, name)

    def spy_recovery_hold_active():
        db_path = backups.profile_database_path()
        hold_checked_under_locks.append(
            (("backup", db_path) in active_holds, ("db_shared", db_path) in active_holds)
        )
        return real_recovery_hold_active()

    monkeypatch.setattr(backups, "_profile_backup_lock", TrackingBackupLockWrapper)
    monkeypatch.setattr(backups, "database_lock", TrackingDatabaseLockWrapper)
    monkeypatch.setattr(backups, "recovery_hold_active", spy_recovery_hold_active)

    live_db = backups.profile_database_path()
    DismissedProfile = backups.dismiss_recovery_hold(confirm=True)
    assert DismissedProfile["recovery_hold"] is False
    assert lock_events[:4] == [
        ("enter_backup_lock", "exclusive", live_db),
        ("enter_db_lock", "exclusive", live_db),
        ("exit_db_lock", "exclusive", live_db),
        ("exit_backup_lock", "exclusive", live_db),
    ]

    # Re-arm profile hold and verify create_backup(confirm_clear_hold=True) checks
    # the hold inside both _profile_backup_lock and database_lock.shared() while keeping it active.
    with transaction() as con:
        con.execute(
            "INSERT OR REPLACE INTO settings(key,value,secret) VALUES(?,?,0)",
            (backups.RECOVERY_HOLD_KEY, "2026-01-10T00:00:00+00:00"),
        )
    lock_events.clear()
    hold_checked_under_locks.clear()
    backups.create_backup(confirm_clear_hold=True)
    assert hold_checked_under_locks[0] == (True, True)
    assert lock_events[:2] == [
        ("enter_backup_lock", "exclusive", live_db),
        ("enter_db_lock", "shared", live_db),
    ]
    assert real_recovery_hold_active() is True
    assert backups.dismiss_recovery_hold(confirm=True)["recovery_hold"] is False

    # Verify dismiss_auth_recovery_hold acquires _profile_backup_lock(auth_path()) before database_lock(auth_path()).
    lock_events.clear()
    auth_db = profiles.auth_path()
    dismissed_auth = backups.dismiss_auth_recovery_hold(confirm=True)
    assert dismissed_auth["recovery_hold"] is False
    assert lock_events == [
        ("enter_backup_lock", "exclusive", auth_db),
        ("enter_db_lock", "exclusive", auth_db),
        ("exit_db_lock", "exclusive", auth_db),
        ("exit_backup_lock", "exclusive", auth_db),
    ]


def test_restore_while_rebuild_embeddings_awaits_vectors_preserves_restored_embeddings(
    database, monkeypatch
):
    profiles.initialize_auth()
    reads_list = rows("SELECT * FROM reads ORDER BY id")
    candidates_list = rows("SELECT * FROM candidates ORDER BY id")
    expected_total = len(reads_list) + len(candidates_list)
    assert expected_total >= 8

    with transaction() as con:
        con.execute("DELETE FROM embeddings")
        con.execute(
            "INSERT OR REPLACE INTO settings(key,value,secret) VALUES('embedding_backend','ollama',0)"
        )
        con.execute(
            "INSERT OR REPLACE INTO settings(key,value,secret) VALUES('embedding_model','nomic-embed-text',0)"
        )
        for entity_type, items in (("read", reads_list), ("candidate", candidates_list)):
            for item in items:
                vector = [0.25] * 4
                con.execute(
                    "INSERT INTO embeddings(entity_type,entity_id,backend,model,vector,dimensions,content_hash) "
                    "VALUES(?,?,?,?,?,?,?)",
                    (
                        entity_type,
                        item["id"],
                        "ollama",
                        "nomic-embed-text",
                        vector_blob(vector),
                        len(vector),
                        content_hash(scoring.document(item)),
                    ),
                )
    snapshot = backups.create_backup()

    with transaction() as con:
        con.execute(
            "INSERT OR REPLACE INTO settings(key,value,secret) VALUES('embedding_backend','openai',0)"
        )
        con.execute(
            "INSERT OR REPLACE INTO settings(key,value,secret) VALUES('embedding_model','text-embedding-3-small',0)"
        )

    awaiting_vectors = asyncio.Event()
    release_vectors = asyncio.Event()

    class SlowEmbedder:
        name = "openai"
        model = "text-embedding-3-small"

        async def embed(self, texts):
            awaiting_vectors.set()
            await release_vectors.wait()
            return [[0.75] * 4 for _ in texts]

    monkeypatch.setattr(scoring, "get_embedder", lambda *_args, **_kwargs: SlowEmbedder())

    # 1. Worker-managed rebuild_embeddings is canceled during restore quiescence.
    enqueue_job("rebuild_embeddings", dedupe=True)
    stop = asyncio.Event()

    async def run_worker_restore():
        worker = asyncio.create_task(worker_loop(handle_job, stop))
        await asyncio.wait_for(awaiting_vectors.wait(), timeout=2)
        await asyncio.to_thread(backups.restore_backup, snapshot["id"])
        stop.set()
        release_vectors.set()
        await asyncio.wait_for(worker, timeout=2)

    asyncio.run(run_worker_restore())

    stored = rows("SELECT entity_type,entity_id,backend,model FROM embeddings")
    assert len(stored) == expected_total
    assert {(item["backend"], item["model"]) for item in stored} == {
        ("ollama", "nomic-embed-text")
    }
    assert private_setting("embedding_backend") == "ollama"
    assert current_restore_epoch() == 1
    assert rows("SELECT id FROM jobs WHERE status IN ('queued','running')") == []

    # 2. Even if an unfenced coroutine/thread resumes from await after restore swaps
    #    an older snapshot (epoch 0 -> 2), transaction() blocks all writes by epoch.
    awaiting_vectors = asyncio.Event()
    release_vectors = asyncio.Event()
    with transaction() as con:
        con.execute(
            "INSERT OR REPLACE INTO settings(key,value,secret) VALUES('embedding_backend','openai',0)"
        )
        con.execute(
            "INSERT OR REPLACE INTO settings(key,value,secret) VALUES('embedding_model','text-embedding-3-small',0)"
        )

    async def run_late_resumed_rebuild():
        rebuild_task = asyncio.create_task(handle_job("rebuild_embeddings"))
        await asyncio.wait_for(awaiting_vectors.wait(), timeout=2)
        await asyncio.to_thread(backups.restore_backup, snapshot["id"])
        release_vectors.set()
        with pytest.raises(RestoreEpochError):
            await asyncio.wait_for(rebuild_task, timeout=2)

    asyncio.run(run_late_resumed_rebuild())

    stored_after = rows("SELECT entity_type,entity_id,backend,model FROM embeddings")
    assert len(stored_after) == expected_total
    assert {(item["backend"], item["model"]) for item in stored_after} == {
        ("ollama", "nomic-embed-text")
    }
    assert current_restore_epoch() == 2


def test_restore_and_startup_recovery_preserve_queued_jobs_and_requeue_running_rows(database):
    today = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)
    created_iso = today.isoformat()
    with transaction() as con:
        con.execute(
            "INSERT OR REPLACE INTO settings(key,value,secret) VALUES('goodreads_rss_url','https://www.goodreads.com/review/list_rss/1',0)"
        )
        con.execute(
            "INSERT INTO jobs(id,kind,status,created_at) VALUES('job-queued','digest:manual','queued',?)",
            (created_iso,),
        )
        con.execute(
            "INSERT INTO jobs(id,kind,status,started_at,heartbeat_at,lease_token,attempts,created_at) "
            "VALUES('job-running','goodreads_rss','running',?,?,?,1,?)",
            (created_iso, created_iso, "stale-lease", created_iso),
        )
        con.execute(
            "INSERT INTO jobs(id,kind,status,result,finished_at,created_at) "
            "VALUES('job-complete','score','complete','{\"scored\": 4}',?,?)",
            (created_iso, created_iso),
        )
        con.execute(
            "INSERT INTO jobs(id,kind,status,error,attempts,finished_at,created_at) "
            "VALUES('job-failed','sync','failed','network timeout',3,?,?)",
            (created_iso, created_iso),
        )
    snapshot = backups.create_backup()

    with transaction() as con:
        con.execute("DELETE FROM jobs")
        con.execute(
            "INSERT INTO jobs(id,kind,status,created_at) VALUES('safety-queued','sync','queued',?)",
            (created_iso,),
        )
        con.execute(
            "INSERT INTO jobs(id,kind,status,started_at,lease_token,attempts,created_at) "
            "VALUES('safety-running','score','running',?,'live-lease',1,?)",
            (created_iso, created_iso),
        )
        con.execute(
            "INSERT INTO jobs(id,kind,status,result,finished_at,created_at) "
            "VALUES('safety-complete','goodreads_rss','complete','{}',?,?)",
            (created_iso, created_iso),
        )
        con.execute(
            "INSERT INTO jobs(id,kind,status,error,attempts,finished_at,created_at) "
            "VALUES('safety-failed','digest','failed','smtp down',3,?,?)",
            (created_iso, created_iso),
        )

    result = backups.restore_backup(snapshot["id"])
    assert current_restore_epoch() == 1
    restored_jobs = {
        item["id"]: item
        for item in rows(
            "SELECT id,status,started_at,heartbeat_at,lease_token,attempts FROM jobs"
        )
    }
    assert {job_id: item["status"] for job_id, item in restored_jobs.items()} == {
        "job-queued": "queued",
        "job-running": "queued",
        "job-complete": "complete",
        "job-failed": "failed",
    }
    assert restored_jobs["job-running"]["started_at"] is None
    assert restored_jobs["job-running"]["heartbeat_at"] is None
    assert restored_jobs["job-running"]["lease_token"] is None
    assert restored_jobs["job-running"]["attempts"] == 0
    # Requeuing the interrupted goodreads_rss row preserves pending work without
    # waiting for a dead lease to expire.
    scheduled_job_id = queue_goodreads_rss_if_due(today)
    assert scheduled_job_id == "job-running"

    # Simulate an interrupted restore rolling back to safety_backup on startup.
    safety_path = database / "backups" / f"{result['safety_backup']['id']}.sqlite3"
    backups._write_restore_journal(safety_path, safety_path)
    assert backups.recover_interrupted_restore() is True
    assert current_restore_epoch() == 2
    recovered_jobs = {
        item["id"]: item
        for item in rows(
            "SELECT id,status,started_at,heartbeat_at,lease_token,attempts FROM jobs"
        )
    }
    assert {job_id: item["status"] for job_id, item in recovered_jobs.items()} == {
        "safety-queued": "queued",
        "safety-running": "queued",
        "safety-complete": "complete",
        "safety-failed": "failed",
    }
    assert recovered_jobs["safety-running"]["started_at"] is None
    assert recovered_jobs["safety-running"]["heartbeat_at"] is None
    assert recovered_jobs["safety-running"]["lease_token"] is None
    assert recovered_jobs["safety-running"]["attempts"] == 0


def test_failed_restore_prechecks_preserve_active_jobs_and_restore_epoch(database):
    profiles.initialize_auth()
    with transaction() as con:
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES(?,?,1)",
            ("precheck_secret", seal("live secret")),
        )
    valid_backup = backups.create_backup()
    key_sidecar = database / "backups" / f"{valid_backup['id']}.secret.key"
    original_key = key_sidecar.read_bytes()
    key_sidecar.write_bytes(Fernet.generate_key())
    key_sidecar.chmod(0o600)

    corrupt_id = "bookward-20260102T000000Z-badbad00"
    corrupt_snapshot = database / "backups" / f"{corrupt_id}.sqlite3"
    with sqlite3.connect(corrupt_snapshot) as con:
        con.execute("CREATE TABLE not_bookward (id INTEGER)")

    job_id = enqueue_job("keep_running")
    started = asyncio.Event()
    release = asyncio.Event()
    stop = asyncio.Event()
    cancelled = False

    async def active_handler(kind):
        nonlocal cancelled
        assert kind == "keep_running"
        started.set()
        try:
            await release.wait()
            stop.set()
            return {"preserved": True}
        except asyncio.CancelledError:
            cancelled = True
            raise

    async def run():
        worker = asyncio.create_task(worker_loop(active_handler, stop))
        await asyncio.wait_for(started.wait(), timeout=2)
        try:
            for bad_id in ("../invalid", corrupt_id, valid_backup["id"]):
                with pytest.raises(backups.BackupError):
                    await asyncio.to_thread(backups.restore_backup, bad_id)
            assert cancelled is False
            assert current_restore_epoch() == 0
        finally:
            release.set()
            await asyncio.wait_for(worker, timeout=2)
            key_sidecar.write_bytes(original_key)

    asyncio.run(run())

    assert cancelled is False
    assert current_restore_epoch() == 0
    finished = row("SELECT status,result FROM jobs WHERE id=?", (job_id,))
    assert finished == {"status": "complete", "result": '{"preserved": true}'}


def test_restore_lock_acquire_timeout_on_stuck_connection_clears_restoring_state(
    database, monkeypatch
):
    profiles.initialize_auth()
    monkeypatch.setattr(db_module, "RESTORE_QUIESCENCE_TIMEOUT_SECONDS", 0.05)
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,source) VALUES('Live read','Reader','test')"
        )
    snapshot = backups.create_backup()
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,source) VALUES('After snapshot','Reader','test')"
        )

    # Direct acquire(deadline) timeout raises BackupError and wakes waiting readers.
    lock = database_lock()
    held_ready = threading.Event()
    release_held = threading.Event()

    def hold_open_connection():
        con = connect()
        try:
            held_ready.set()
            release_held.wait(timeout=5)
        finally:
            con.close()

    holder = threading.Thread(target=hold_open_connection, daemon=True)
    holder.start()
    assert held_ready.wait(timeout=2)
    try:
        with pytest.raises(
            backups.BackupError, match="could not be safely closed for restore"
        ):
            lock.acquire(time.monotonic() + 0.03)
        assert not lock.is_locked()

        # Full restore_backup times out at quiesce's deadline, resets _restoring_count,
        # and leaves worker_loop able to process jobs once the stuck connection closes.
        stop = asyncio.Event()
        job_done = asyncio.Event()

        async def handler(kind):
            assert kind == "post_timeout_job"
            job_done.set()
            stop.set()
            return {"ok": True}

        async def run():
            worker = asyncio.create_task(worker_loop(handler, stop))
            try:
                started_at = time.monotonic()
                with pytest.raises(
                    backups.BackupError, match="could not be safely closed for restore"
                ):
                    await asyncio.to_thread(backups.restore_backup, snapshot["id"])
                assert time.monotonic() - started_at < 1.5
                assert not lock.is_restoring()
                assert not lock.is_locked()
                assert current_restore_epoch() == 0

                release_held.set()
                await asyncio.to_thread(holder.join, 2.0)
                job_id = enqueue_job("post_timeout_job")
                await asyncio.wait_for(job_done.wait(), timeout=2)
                await asyncio.wait_for(worker, timeout=2)
                return job_id
            finally:
                stop.set()
                release_held.set()

        completed_job_id = asyncio.run(run())
    finally:
        release_held.set()
        holder.join(timeout=2)

    assert row("SELECT 1 FROM reads WHERE title='After snapshot'") is not None
    assert row("SELECT status FROM jobs WHERE id=?", (completed_job_id,)) == {
        "status": "complete"
    }


def test_quiesce_timeout_with_live_jobs_finalizes_status_or_fences_post_swap_writes(
    database, monkeypatch
):
    profiles.initialize_auth()
    monkeypatch.setattr(db_module, "RESTORE_QUIESCENCE_TIMEOUT_SECONDS", 0.05)
    snapshot = backups.create_backup()

    # 1 & 2: Handler outlives quiesce while holding an open connection so restore fails
    #        with BackupError; once the handler finishes (complete or exception) after
    #        job_aborted was set, worker_loop records terminal status instead of leaving
    #        the row stuck in 'running'.
    for mode in ("complete", "fail"):
        job_id = enqueue_job(f"uninterruptible_{mode}")
        in_handler = asyncio.Event()
        finish_handler = threading.Event()
        stop = asyncio.Event()

        def blocking_db_work():
            with connect() as con:
                con.execute("SELECT 1").fetchone()
                finish_handler.wait(timeout=5)

        async def uninterruptible_handler(kind):
            in_handler.set()
            try:
                await asyncio.shield(asyncio.to_thread(blocking_db_work))
            except asyncio.CancelledError:
                await asyncio.to_thread(finish_handler.wait, 5.0)
            stop.set()
            if kind.endswith("_fail"):
                raise RuntimeError("boom after abort")
            return {"mode": mode}

        async def run_case():
            worker = asyncio.create_task(worker_loop(uninterruptible_handler, stop))
            try:
                await asyncio.wait_for(in_handler.wait(), timeout=2)
                with pytest.raises(backups.BackupError):
                    await asyncio.to_thread(backups.restore_backup, snapshot["id"])
                finish_handler.set()
                await asyncio.wait_for(worker, timeout=2)
            finally:
                finish_handler.set()
                stop.set()

        asyncio.run(run_case())
        recorded = row("SELECT status,result,error FROM jobs WHERE id=?", (job_id,))
        if mode == "complete":
            assert recorded["status"] == "complete"
            assert recorded["result"] == '{"mode": "complete"}'
        else:
            assert recorded["status"] == "failed"
            assert "boom after abort" in (recorded["error"] or "")

    # 3: Connectionless handler ignores cancellation past quiesce(0.05) so restore swaps
    #    the DB to epoch 1 while the job is still running; late writes raise
    #    RestoreEpochError and completion does not touch the restored DB.
    job_id = enqueue_job("late_after_swap")
    started = asyncio.Event()
    allow_resume = asyncio.Event()
    late_epoch_error = asyncio.Event()
    stop = asyncio.Event()

    async def connectionless_uninterruptible(kind):
        started.set()
        try:
            await allow_resume.wait()
        except asyncio.CancelledError:
            await allow_resume.wait()
        try:
            with transaction() as con:
                con.execute(
                    "INSERT INTO reads(title,author,source) VALUES('Stale post-quiesce','Reader','test')"
                )
        except RestoreEpochError:
            late_epoch_error.set()
        stop.set()
        return {"late": True}

    async def run_post_swap():
        worker = asyncio.create_task(worker_loop(connectionless_uninterruptible, stop))
        try:
            await asyncio.wait_for(started.wait(), timeout=2)
            await asyncio.to_thread(backups.restore_backup, snapshot["id"])
            assert current_restore_epoch() == 1
            allow_resume.set()
            await asyncio.wait_for(worker, timeout=2)
        finally:
            allow_resume.set()
            stop.set()

    asyncio.run(run_post_swap())
    assert late_epoch_error.is_set()
    assert row("SELECT 1 FROM reads WHERE title='Stale post-quiesce'") is None
    assert row("SELECT id FROM jobs WHERE id=?", (job_id,)) is None

    # 4: Connectionless handler outlives quiesce(0.05) while restore fails in
    #    _replace_live_database and rolls back to safety_backup: the job's row
    #    (captured as 'running' in safety_backup) is requeued instead of deleted,
    #    the stale run's write/completion is fenced, and worker_loop completes
    #    the requeued job on the rolled-back epoch.
    rollback_job_id = enqueue_job("outlived_rollback")
    first_run_started = asyncio.Event()
    release_first_run = asyncio.Event()
    stale_write_fenced = asyncio.Event()
    requeued_run_done = asyncio.Event()
    stop = asyncio.Event()
    run_number = 0
    real_replace = backups._replace_live_database
    swap_calls = 0

    def fail_primary_swap(
        staged: Path, key_source: Path | None = None, *, before_swap=None, **kwargs
    ) -> None:
        nonlocal swap_calls
        swap_calls += 1
        if swap_calls == 1:
            if before_swap is not None:
                before_swap()
            raise OSError("simulated swap failure after quiesce timeout")
        real_replace(staged, key_source, before_swap=before_swap, **kwargs)

    monkeypatch.setattr(backups, "_replace_live_database", fail_primary_swap)

    async def rollback_outliving_handler(kind):
        nonlocal run_number
        assert kind == "outlived_rollback"
        run_number += 1
        if run_number == 1:
            first_run_started.set()
            try:
                await release_first_run.wait()
            except asyncio.CancelledError:
                await release_first_run.wait()
            try:
                with transaction() as con:
                    con.execute(
                        "INSERT INTO reads(title,author,source) VALUES('Stale rollback write','Reader','test')"
                    )
            except RestoreEpochError:
                stale_write_fenced.set()
            return {"stale": True}
        with transaction() as con:
            con.execute(
                "INSERT INTO reads(title,author,source) VALUES('Requeued after rollback','Reader','test')"
            )
        requeued_run_done.set()
        stop.set()
        return {"requeued": True}

    async def run_rollback_outlived():
        worker = asyncio.create_task(worker_loop(rollback_outliving_handler, stop))
        try:
            await asyncio.wait_for(first_run_started.wait(), timeout=2)
            with pytest.raises(backups.BackupError, match="previous database remains active"):
                await asyncio.to_thread(backups.restore_backup, snapshot["id"])
            assert swap_calls == 2
            assert current_restore_epoch() == 2
            requeued_state = row(
                "SELECT status,lease_token,attempts FROM jobs WHERE id=?",
                (rollback_job_id,),
            )
            assert requeued_state == {
                "status": "queued",
                "lease_token": None,
                "attempts": 0,
            }
            release_first_run.set()
            await asyncio.wait_for(requeued_run_done.wait(), timeout=2)
            await asyncio.wait_for(worker, timeout=2)
        finally:
            release_first_run.set()
            stop.set()

    try:
        asyncio.run(run_rollback_outlived())
    finally:
        monkeypatch.setattr(backups, "_replace_live_database", real_replace)

    assert stale_write_fenced.is_set()
    assert row("SELECT 1 FROM reads WHERE title='Stale rollback write'") is None
    assert row("SELECT 1 FROM reads WHERE title='Requeued after rollback'") is not None
    final_job = row("SELECT status,result,attempts FROM jobs WHERE id=?", (rollback_job_id,))
    assert final_job == {
        "status": "complete",
        "result": '{"requeued": true}',
        "attempts": 1,
    }


def test_rollback_after_replace_failure_advances_epoch_migrates_schema_and_preserves_queued_jobs(
    database, monkeypatch
):
    selected = _prepare_distinct_backup_and_live_state(database)
    created_iso = datetime(2026, 11, 21, 12, 0, tzinfo=UTC).isoformat()
    with transaction() as con:
        con.execute(
            "INSERT INTO jobs(id,kind,status,created_at) VALUES('live-queued','sync','queued',?)",
            (created_iso,),
        )
        con.execute(
            "INSERT INTO jobs(id,kind,status,started_at,lease_token,attempts,created_at) "
            "VALUES('live-running','score','running',?,'stale-lease',1,?)",
            (created_iso, created_iso),
        )

    pre_restore_epoch = current_restore_epoch()
    assert pre_restore_epoch == 0

    # Simulate an older-schema safety snapshot and a pre-rename swap failure.
    real_create_snapshot = backups._create_snapshot_unlocked
    real_replace = backups._replace_live_database

    def create_older_schema_safety_snapshot() -> Path:
        safety_path = real_create_snapshot()
        with sqlite3.connect(safety_path) as con:
            con.execute("DROP INDEX IF EXISTS idx_goodreads_shelf_items_title_author")
            con.execute("DROP INDEX IF EXISTS idx_goodreads_shelf_items_shelf")
            con.execute("DROP TABLE IF EXISTS goodreads_shelf_items")
            con.execute("DELETE FROM schema_migrations WHERE version IN (24, 25, 26)")
            con.commit()
        return safety_path

    calls = 0

    def fail_first_swap(
        staged: Path, key_source: Path | None = None, *, before_swap=None, **kwargs
    ) -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            if before_swap is not None:
                before_swap()
            raise OSError("simulated pre-rename swap failure")
        real_replace(staged, key_source, before_swap=before_swap, **kwargs)

    monkeypatch.setattr(
        backups, "_create_snapshot_unlocked", create_older_schema_safety_snapshot
    )
    monkeypatch.setattr(backups, "_replace_live_database", fail_first_swap)

    with pytest.raises(backups.BackupError, match="previous database remains active"):
        backups.restore_backup(selected["id"])

    assert calls == 2
    assert current_restore_epoch() == 1
    with bind_restore_epoch(pre_restore_epoch):
        with pytest.raises(RestoreEpochError):
            with transaction() as con:
                con.execute(
                    "INSERT INTO reads(title,author,source) VALUES('Fenced pre-rollback','Reader','test')"
                )
    assert row("SELECT 1 FROM reads WHERE title='Live before restore'") is not None
    assert row("SELECT 1 FROM reads WHERE title='Fenced pre-rollback'") is None
    rolled_back_jobs = {
        item["id"]: item
        for item in rows("SELECT id,status,lease_token,attempts FROM jobs")
    }
    assert {job_id: item["status"] for job_id, item in rolled_back_jobs.items()} == {
        "live-queued": "queued",
        "live-running": "queued",
    }
    assert rolled_back_jobs["live-running"]["lease_token"] is None
    assert rolled_back_jobs["live-running"]["attempts"] == 0
    assert row("SELECT MAX(version) AS v FROM schema_migrations")["v"] == MIGRATIONS[-1][0]
    assert (
        row(
            "SELECT 1 AS ok FROM sqlite_master WHERE type='table' AND name='goodreads_shelf_items'"
        )
        is not None
    )

    # Also verify post-rename failure inside _replace_live_database advances rollback
    # epoch past the staged snapshot's epoch.
    selected_path = backups._backup_path(selected["id"])
    con = sqlite3.connect(selected_path)
    try:
        con.execute(
            "INSERT OR REPLACE INTO settings(key,value,secret) VALUES('restore_epoch','4',0)"
        )
        con.commit()
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        con.close()

    post_rename_calls = 0

    def fail_after_rename(
        staged: Path, key_source: Path | None = None, **kwargs
    ) -> None:
        nonlocal post_rename_calls
        post_rename_calls += 1
        real_replace(staged, key_source, **kwargs)
        if post_rename_calls == 1:
            raise OSError("simulated post-rename directory fsync failure")

    monkeypatch.setattr(backups, "_create_snapshot_unlocked", real_create_snapshot)
    monkeypatch.setattr(backups, "_replace_live_database", fail_after_rename)

    with pytest.raises(backups.BackupError, match="previous database remains active"):
        backups.restore_backup(selected["id"])

    assert post_rename_calls == 2
    # Staged snapshot carried epoch 5 (max(1, 4) + 1), so rollback advances to epoch 6.
    assert current_restore_epoch() == 6
    for stale_epoch in (1, 5):
        with bind_restore_epoch(stale_epoch):
            with pytest.raises(RestoreEpochError):
                with transaction() as con:
                    con.execute(
                        "INSERT INTO reads(title,author,source) VALUES('Stale epoch write','Reader','test')"
                    )


def test_in_flight_api_writes_during_restore_return_conflict_without_mutating_restored_db(
    database, monkeypatch
):
    headers = authenticated_headers()
    with transaction() as con:
        con.execute(
            "INSERT OR REPLACE INTO settings(key,value,secret) "
            "VALUES('librarr_url','http://snapshot.librarr.local:8080',0)"
        )
        con.execute(
            "INSERT OR REPLACE INTO settings(key,value,secret) "
            "VALUES('embedding_backend','ollama',0)"
        )
        con.execute(
            "INSERT OR REPLACE INTO settings(key,value,secret) "
            "VALUES('embedding_model','nomic-embed-text',0)"
        )
    snapshot = backups.create_backup()

    with transaction() as con:
        con.execute(
            "INSERT OR REPLACE INTO settings(key,value,secret) "
            "VALUES('librarr_url','http://stale-live.librarr.local:8080',0)"
        )

    from afterword_engine import main as main_module

    async def run():
        health_entered = asyncio.Event()
        release_health = asyncio.Event()

        class PausingEmbedder:
            model = "mxbai-embed-large"

            async def health(self):
                health_entered.set()
                await release_health.wait()
                return {"ok": True, "checked": True, "model": self.model}

        monkeypatch.setattr(
            main_module, "get_embedder", lambda *_args, **_kwargs: PausingEmbedder()
        )

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver", headers=headers
        ) as client:
            settings_task = asyncio.create_task(
                client.put(
                    "/api/settings",
                    json={
                        "embedding_backend": "ollama",
                        "embedding_model": "mxbai-embed-large",
                        "embedding_url": "http://ollama:11434",
                    },
                )
            )
            await asyncio.wait_for(health_entered.wait(), timeout=2)

            restore_resp = await client.post(
                f"/api/backups/{snapshot['id']}/restore", json={}
            )
            assert restore_resp.status_code == 200

            release_health.set()
            conflict_resp = await asyncio.wait_for(settings_task, timeout=2)
            assert conflict_resp.status_code == 409
            assert "restored" in conflict_resp.json()["detail"].lower()

            # A fresh post-restore write succeeds on the new epoch.
            fresh_resp = await client.put(
                "/api/settings",
                json={"librarr_media_type": "ebook"},
            )
            assert fresh_resp.status_code == 200

    asyncio.run(run())

    assert private_setting("librarr_url") == "http://snapshot.librarr.local:8080"
    assert private_setting("embedding_backend") == "ollama"
    assert private_setting("librarr_media_type") == "ebook"
    assert current_restore_epoch() == 1


def test_stage_restored_database_omits_updated_at_when_column_absent(
    database, tmp_path: Path
):
    import uuid

    legacy_snapshot = tmp_path / "pre_migration_snapshot.sqlite3"
    sample_nyt = f"val-{uuid.uuid4().hex[:8]}"
    con = sqlite3.connect(legacy_snapshot)
    try:
        con.execute(
            "CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY)"
        )
        con.execute("INSERT INTO schema_migrations(version) VALUES(1)")
        con.execute(
            "CREATE TABLE settings ("
            "key TEXT PRIMARY KEY, value TEXT NOT NULL, "
            "secret INTEGER NOT NULL DEFAULT 0)"
        )
        db_module.upsert_setting(
            "restore_epoch", "3", connection=con, include_updated_at=False
        )
        db_module.upsert_settings(
            {"librarr_media_type": "ebook", "nyt_api_key": sample_nyt},
            connection=con,
            include_updated_at=False,
        )
        con.commit()
    finally:
        con.close()

    staged, next_epoch = backups._stage_restored_database(
        legacy_snapshot,
        tmp_path,
        minimum_epoch=5,
        migrate=False,
    )
    try:
        assert next_epoch == 6
        check = sqlite3.connect(staged)
        try:
            columns = {
                item[1] for item in check.execute("PRAGMA table_info(settings)")
            }
            assert "updated_at" not in columns
            epoch_row = check.execute(
                "SELECT value, secret FROM settings WHERE key='restore_epoch'"
            ).fetchone()
            assert epoch_row == ("6", 0)
            nyt_row = check.execute(
                "SELECT value, secret FROM settings WHERE key='nyt_api_key'"
            ).fetchone()
            assert nyt_row[1] == 1
            assert nyt_row[0].startswith("fernet:")
            assert db_module.private_setting("nyt_api_key", connection=check) == sample_nyt
            assert (
                db_module.private_settings(check)["librarr_media_type"] == "ebook"
            )
        finally:
            check.close()
    finally:
        staged.unlink(missing_ok=True)


def test_unexpected_recovery_error_returns_static_503_detail(database, monkeypatch):
    headers = authenticated_headers()
    journal_path = backups._restore_journal_path()
    journal_path.write_text(
        '{"safety_backup": "bookward-20260101T000000Z-deadbeef"}', encoding="utf-8"
    )
    journal_path.chmod(0o600)
    try:
        monkeypatch.setattr(
            "afterword_engine.main.recover_interrupted_restore",
            lambda: (_ for _ in ()).throw(
                RuntimeError("unexpected internal traceback detail")
            ),
        )
        client = TestClient(app, headers=headers)
        resp = client.get("/api/overview")
        assert resp.status_code == 503
        assert resp.json()["detail"] == backups.RESTORE_FENCE_DETAIL
        assert "unexpected internal traceback detail" not in resp.text
    finally:
        journal_path.unlink(missing_ok=True)


def test_backups_and_restores_never_delay_health_or_other_profiles_while_same_profile_waits(
    database, monkeypatch
):
    import asyncio
    from threading import Event

    import httpx

    from afterword_engine import profiles
    from afterword_engine.database import database_lock
    from afterword_engine.jobs import worker_loop
    from afterword_engine.tenancy import profile_database_path, profile_scope

    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)
    profiles.initialize_auth()
    if profiles.account_count() == 0:
        profiles.create_first_admin("backup-owner", "backup-owner-password-long")
    alice = profiles.create_account("backup-alice", "backup-alice-password-long")
    bob = profiles.create_account("backup-bob", "backup-bob-password-long")
    profiles.update_password(alice["id"], f"cred-{uuid.uuid4().hex}")
    profiles.update_password(bob["id"], f"cred-{uuid.uuid4().hex}")
    alice_session, _ = profiles.create_session(alice["id"])
    bob_session, _ = profiles.create_session(bob["id"])
    alice_headers = {"x-bookward-session": alice_session}
    bob_headers = {"x-bookward-session": bob_session}

    with profile_scope(alice["profile_id"]):
        initialize(seed_demo=False)
        with transaction() as con:
            con.execute(
                "INSERT INTO reads(title,author,rating,source) VALUES(?,?,?,?)",
                ("Alice snapshot book", "Ursula K. Le Guin", 5, "test"),
            )
            con.execute(
                "INSERT INTO settings(key,value,secret) VALUES(?,?,1)",
                ("alice_secret", seal("alice-key-material")),
            )
            alice_source_id = con.execute(
                "INSERT INTO sources(name,url,enabled,weight) VALUES(?,?,1,1)",
                ("Alice Source", "https://example.test/alice-feed"),
            ).lastrowid
            alice_candidate_id = con.execute(
                "INSERT INTO candidates(source_id,title,author,normalized_key,status) "
                "VALUES(?,?,?,?,?)",
                (
                    alice_source_id,
                    "Write during staging",
                    "Concurrent Reader",
                    "write during staging::concurrent reader",
                    "saved",
                ),
            ).lastrowid
            alice_discovery_id = con.execute(
                "INSERT INTO candidates(source_id,title,author,normalized_key,status,score) "
                "VALUES(?,?,?,?,?,?)",
                (
                    alice_source_id,
                    "Discovery slate pick",
                    "Ursula K. Le Guin",
                    "discovery slate pick::ursula k. le guin",
                    "recommended",
                    88.0,
                ),
            ).lastrowid
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.9,"
                "metadata_confidence=0.85 WHERE candidate_id=?",
                (alice_discovery_id,),
            )

    with profile_scope(bob["profile_id"]):
        initialize(seed_demo=False)
        with transaction() as con:
            con.execute(
                "INSERT INTO reads(title,author,rating,source) VALUES(?,?,?,?)",
                ("Bob independent book", "Octavia E. Butler", 5, "test"),
            )
            bob_source_id = con.execute(
                "INSERT INTO sources(name,url,enabled,weight) VALUES(?,?,1,1)",
                ("Bob Source", "https://example.test/bob-feed"),
            ).lastrowid
            bob_candidate_id = con.execute(
                "INSERT INTO candidates(source_id,title,author,normalized_key,status) "
                "VALUES(?,?,?,?,?)",
                (
                    bob_source_id,
                    "Bob concurrent write",
                    "Octavia E. Butler",
                    "bob concurrent write::octavia e. butler",
                    "saved",
                ),
            ).lastrowid

    alice_path = profile_database_path(alice["profile_id"])
    original_snapshot = backups._create_snapshot_unlocked
    original_copy_to_stage = backups._copy_to_stage
    original_replace_live = backups._replace_live_database

    pause_backup = False
    backup_entered = Event()
    release_backup = Event()

    def controlled_snapshot():
        if pause_backup and profile_database_path() == alice_path:
            backup_entered.set()
            assert release_backup.wait(timeout=5)
        return original_snapshot()

    pause_staging = False
    staging_entered = Event()
    release_staging = Event()

    def controlled_copy_to_stage(source, directory):
        staged = original_copy_to_stage(source, directory)
        if pause_staging and directory == alice_path.parent:
            staging_entered.set()
            assert release_staging.wait(timeout=5)
        return staged

    pause_cutover = False
    cutover_entered = Event()
    release_cutover = Event()

    def controlled_replace_live(staged, key_source=None, **kwargs):
        if pause_cutover and profile_database_path() == alice_path:
            cutover_entered.set()
            assert release_cutover.wait(timeout=5)
        return original_replace_live(staged, key_source, **kwargs)

    async def fake_resolve_book_metadata(*_args, **_kwargs):
        return {}

    monkeypatch.setattr(
        "afterword_engine.ingestion.resolve_book_metadata",
        fake_resolve_book_metadata,
    )
    monkeypatch.setattr(backups, "_create_snapshot_unlocked", controlled_snapshot)
    monkeypatch.setattr(backups, "_copy_to_stage", controlled_copy_to_stage)
    monkeypatch.setattr(backups, "_replace_live_database", controlled_replace_live)

    from afterword_engine import main as main_module
    from afterword_engine.main import handle_job

    rater_loads = 0
    original_rater_inputs = main_module._load_reading_history_rater_inputs

    def counting_rater_inputs(connection=None):
        nonlocal rater_loads
        rater_loads += 1
        return original_rater_inputs(connection)

    monkeypatch.setattr(
        main_module, "_load_reading_history_rater_inputs", counting_rater_inputs
    )

    async def run_integration():
        nonlocal pause_backup, pause_staging, pause_cutover, rater_loads
        stop = asyncio.Event()
        worker = asyncio.create_task(worker_loop(handle_job, stop))
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as client:
            try:
                # 1. Shared-read backup on Alice must not block health, Bob, or Alice reads.
                pause_backup = True
                create_task = asyncio.create_task(
                    client.post("/api/backups/create", json={}, headers=alice_headers)
                )
                assert await asyncio.to_thread(backup_entered.wait, 3)
                assert not database_lock(alice_path).is_locked()

                (
                    health_res,
                    bob_overview,
                    alice_overview,
                    alice_scores,
                    empty_page_scores,
                ) = await asyncio.wait_for(
                    asyncio.gather(
                        client.get("/api/health"),
                        client.get("/api/overview", headers=bob_headers),
                        client.get("/api/overview", headers=alice_headers),
                        client.get(
                            "/api/reading-history/scores", headers=alice_headers
                        ),
                        client.get(
                            "/api/reading-history/scores?offset=100",
                            headers=alice_headers,
                        ),
                    ),
                    timeout=2,
                )
                assert health_res.status_code == 200
                assert health_res.json() == {"ok": True}
                assert bob_overview.status_code == 200
                assert alice_overview.status_code == 200
                assert alice_scores.status_code == 200
                assert len(alice_scores.json()) == 1
                assert empty_page_scores.status_code == 200
                assert empty_page_scores.json() == []
                # Only the non-empty page should load rated_reads / embedder inputs.
                assert rater_loads == 1

                pause_backup = False
                release_backup.set()
                created = await asyncio.wait_for(create_task, timeout=5)
                assert created.status_code == 200
                backup_id = created.json()["backup"]["id"]

                with profile_scope(alice["profile_id"]), transaction() as con:
                    con.execute(
                        "INSERT INTO reads(title,author,rating,source) VALUES(?,?,?,?)",
                        ("Transient post-backup book", "Temporary Author", 4, "test"),
                    )

                # 2. Restore on Alice holds the exclusive profile lock across staging
                #    and cutover so live requests on Alice wait off the event loop;
                #    pre-cutover writes are fenced with 409 on the new restore epoch
                #    while post-restore retries commit cleanly onto the restored DB.
                pause_staging = True
                pause_cutover = True
                restore_task = asyncio.create_task(
                    client.post(
                        f"/api/backups/{backup_id}/restore",
                        json={},
                        headers=alice_headers,
                    )
                )
                assert await asyncio.to_thread(staging_entered.wait, 3)
                assert database_lock(alice_path).is_locked()

                # Start a live write, pure reads (including untracked overview),
                # and tracked discovery overview (which records a recommendation_runs
                # row via transaction()) on Alice during staging.
                staged_alice_write = asyncio.create_task(
                    client.post(
                        f"/api/recommendations/{alice_candidate_id}/read",
                        json={"rating": 5},
                        headers=alice_headers,
                    )
                )
                contended_scores = asyncio.create_task(
                    client.get("/api/reading-history/scores", headers=alice_headers)
                )
                contended_history = asyncio.create_task(
                    client.get("/api/reading-history", headers=alice_headers)
                )
                contended_untracked_overview = asyncio.create_task(
                    client.get(
                        "/api/overview?track_impressions=false", headers=alice_headers
                    )
                )
                contended_overview = asyncio.create_task(
                    client.get("/api/overview", headers=alice_headers)
                )

                staged_health, staged_bob, staged_bob_write = await asyncio.wait_for(
                    asyncio.gather(
                        client.get("/api/health"),
                        client.get("/api/overview", headers=bob_headers),
                        client.post(
                            f"/api/recommendations/{bob_candidate_id}/read",
                            json={"rating": 4},
                            headers=bob_headers,
                        ),
                    ),
                    timeout=2,
                )
                assert staged_health.status_code == 200
                assert staged_bob.status_code == 200
                assert staged_bob_write.status_code == 200
                assert not staged_alice_write.done()
                assert not contended_scores.done()
                assert not contended_history.done()
                assert not contended_untracked_overview.done()
                assert not contended_overview.done()

                pause_staging = False
                release_staging.set()
                assert await asyncio.to_thread(cutover_entered.wait, 5)
                assert database_lock(alice_path).is_locked()

                # Let worker_loop complete a 0.5s poll while Alice is exclusively locked.
                await asyncio.sleep(0.6)
                assert not staged_alice_write.done()
                assert not contended_scores.done()
                assert not contended_history.done()
                assert not contended_untracked_overview.done()
                assert not contended_overview.done()

                loop = asyncio.get_running_loop()
                started = loop.time()
                cutover_health, cutover_bob_overview, cutover_bob_scores = (
                    await asyncio.wait_for(
                        asyncio.gather(
                            client.get("/api/health"),
                            client.get("/api/overview", headers=bob_headers),
                            client.get(
                                "/api/reading-history/scores", headers=bob_headers
                            ),
                        ),
                        timeout=2,
                    )
                )
                elapsed = loop.time() - started
                assert elapsed < 2.0
                assert cutover_health.status_code == 200
                assert cutover_bob_overview.status_code == 200
                assert cutover_bob_scores.status_code == 200
                assert {
                    item["title"] for item in cutover_bob_overview.json()["history"]
                } == {"Bob independent book", "Bob concurrent write"}

                pause_cutover = False
                release_cutover.set()
                (
                    restored_res,
                    write_res,
                    scores_res,
                    history_res,
                    untracked_overview_res,
                    overview_res,
                ) = await asyncio.wait_for(
                    asyncio.gather(
                        restore_task,
                        staged_alice_write,
                        contended_scores,
                        contended_history,
                        contended_untracked_overview,
                        contended_overview,
                    ),
                    timeout=5,
                )
                assert restored_res.status_code == 200
                assert write_res.status_code == 409
                assert "restored" in write_res.json()["detail"].lower()
                assert scores_res.status_code == 200
                assert history_res.status_code == 200
                assert {item["title"] for item in history_res.json()} == {
                    "Alice snapshot book"
                }
                assert untracked_overview_res.status_code == 200
                assert untracked_overview_res.json()["recommendation_run_id"] == ""
                assert {
                    item["title"] for item in untracked_overview_res.json()["history"]
                } == {"Alice snapshot book"}
                assert overview_res.status_code == 409
                assert "restored" in overview_res.json()["detail"].lower()

                fenced_overview = await asyncio.wait_for(
                    client.get("/api/overview", headers=alice_headers),
                    timeout=2,
                )
                assert fenced_overview.status_code == 200
                assert {
                    item["title"] for item in fenced_overview.json()["history"]
                } == {"Alice snapshot book"}

                retried_write = await asyncio.wait_for(
                    client.post(
                        f"/api/recommendations/{alice_candidate_id}/read",
                        json={"rating": 5},
                        headers=alice_headers,
                    ),
                    timeout=2,
                )
                assert retried_write.status_code == 200

                final_overview = await asyncio.wait_for(
                    client.get("/api/overview", headers=alice_headers),
                    timeout=2,
                )
                assert final_overview.status_code == 200
                final_titles = {
                    item["title"] for item in final_overview.json()["history"]
                }
                assert "Transient post-backup book" not in final_titles
                assert final_titles == {
                    "Alice snapshot book",
                    "Write during staging",
                }
            finally:
                release_backup.set()
                release_staging.set()
                release_cutover.set()
                stop.set()
                await asyncio.gather(worker, return_exceptions=True)

    asyncio.run(run_integration())
    with profile_scope(alice["profile_id"]):
        assert private_setting("alice_secret") == "alice-key-material"


def test_backup_and_restore_failures_leave_profile_unlocked_and_writable(
    database, monkeypatch
):
    from afterword_engine.database import database_lock
    from afterword_engine.tenancy import profile_database_path

    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)
    live_path = profile_database_path()
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,rating,source) VALUES(?,?,?,?)",
            ("Baseline book", "Ursula K. Le Guin", 5, "test"),
        )
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES(?,?,1)",
            ("failure_test_secret", seal("keep-writable")),
        )

    baseline = backups.create_backup()

    def assert_unlocked_and_writable(marker_title: str) -> None:
        assert not database_lock(live_path).is_locked()
        with backups._profile_backup_lock(live_path).try_acquire() as acquired:
            assert acquired is True
        with transaction() as con:
            con.execute(
                "INSERT INTO reads(title,author,rating,source) VALUES(?,?,?,?)",
                (marker_title, "Recovery Check", 4, "test"),
            )
        assert row("SELECT 1 FROM reads WHERE title=?", (marker_title,)) is not None

    # 1. Failure inside create_backup releases both backup and shared DB locks.
    original_snapshot = backups._create_snapshot_unlocked
    monkeypatch.setattr(
        backups,
        "_create_snapshot_unlocked",
        lambda: (_ for _ in ()).throw(RuntimeError("injected snapshot failure")),
    )
    with pytest.raises(backups.BackupError, match="injected snapshot failure"):
        backups.create_backup()
    monkeypatch.setattr(backups, "_create_snapshot_unlocked", original_snapshot)
    assert_unlocked_and_writable("Writable after backup failure")

    # 2. Failure during restore staging releases exclusive DB lock and leaves live DB intact.
    original_stage = backups._stage_restored_database
    monkeypatch.setattr(
        backups,
        "_stage_restored_database",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            backups.BackupError("injected staging failure")
        ),
    )
    with pytest.raises(backups.BackupError, match="injected staging failure"):
        backups.restore_backup(baseline["id"])
    monkeypatch.setattr(backups, "_stage_restored_database", original_stage)
    assert (
        row("SELECT 1 FROM reads WHERE title='Writable after backup failure'")
        is not None
    )
    assert_unlocked_and_writable("Writable after staging failure")

    # 3. Failure during cutover after replacing live DB rolls back inside the lock
    #    and leaves the profile unlocked and writable.
    original_clear_journal = backups._clear_restore_journal
    clear_calls = 0

    def fail_first_journal_clear():
        nonlocal clear_calls
        clear_calls += 1
        if clear_calls == 1:
            raise OSError("injected cutover failure")
        original_clear_journal()

    monkeypatch.setattr(backups, "_clear_restore_journal", fail_first_journal_clear)
    with pytest.raises(backups.BackupError, match="previous database remains active"):
        backups.restore_backup(baseline["id"])
    monkeypatch.setattr(backups, "_clear_restore_journal", original_clear_journal)

    assert clear_calls == 2
    assert (
        row("SELECT 1 FROM reads WHERE title='Writable after staging failure'")
        is not None
    )
    assert private_setting("failure_test_secret") == "keep-writable"
    assert_unlocked_and_writable("Writable after cutover rollback")
    assert backups.create_backup()["id"]


def test_cross_profile_restore_key_swap_does_not_corrupt_concurrent_backup_sidecar(
    database, monkeypatch
):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from cryptography.fernet import Fernet

    from afterword_engine import profiles
    from afterword_engine.secrets import installation_key, installation_key_path
    from afterword_engine.tenancy import profile_scope

    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)
    profiles.initialize_auth()
    if profiles.account_count() == 0:
        profiles.create_first_admin("key-owner", "key-owner-password-long")
    bob = profiles.create_account("key-bob", "key-bob-password-long")

    with profile_scope("legacy"):
        legacy_key_path = installation_key_path()
        with transaction() as con:
            con.execute(
                "INSERT INTO settings(key,value,secret) VALUES(?,?,1) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value,secret=1",
                ("legacy_secret", seal("legacy-secret-value")),
            )

    with profile_scope(bob["profile_id"]):
        initialize(seed_demo=False)
        bob_key_path = installation_key_path()
        assert bob_key_path != legacy_key_path
        assert bob_key_path.name == f"{bob['profile_id']}.sqlite3.secret.key"
        with transaction() as con:
            con.execute(
                "INSERT INTO settings(key,value,secret) VALUES(?,?,1)",
                ("bob_secret", seal("bob-original-secret")),
            )
        bob_v1 = backups.create_backup()

        # Rotate Bob's per-profile key and secret so restoring bob_v1 swaps Bob's key file.
        rotated_key = Fernet.generate_key()
        bob_key_path.write_bytes(rotated_key)
        assert installation_key() == rotated_key
        with transaction() as con:
            con.execute(
                "UPDATE settings SET value=? WHERE key='bob_secret'",
                (seal("bob-rotated-secret"),),
            )

    original_write_sidecar = backups._write_generated_key_sidecar
    legacy_sidecar_ready = Event()
    allow_legacy_sidecar = Event()

    def coordinated_write_sidecar(backup_path):
        if installation_key_path() == legacy_key_path:
            legacy_sidecar_ready.set()
            assert allow_legacy_sidecar.wait(timeout=5)
        return original_write_sidecar(backup_path)

    monkeypatch.setattr(
        backups, "_write_generated_key_sidecar", coordinated_write_sidecar
    )

    def backup_legacy():
        with profile_scope("legacy"):
            return backups.create_backup()

    def restore_bob():
        with profile_scope(bob["profile_id"]):
            return backups.restore_backup(bob_v1["id"])

    with ThreadPoolExecutor(max_workers=2) as executor:
        legacy_future = executor.submit(backup_legacy)
        assert legacy_sidecar_ready.wait(timeout=3)
        bob_future = executor.submit(restore_bob)
        assert bob_future.result(timeout=5)["restored_backup"] == bob_v1["id"]
        allow_legacy_sidecar.set()
        legacy_backup = legacy_future.result(timeout=5)

    with profile_scope("legacy"):
        assert private_setting("legacy_secret") == "legacy-secret-value"
        sidecar = backups.backup_directory() / f"{legacy_backup['id']}.secret.key"
        assert sidecar.read_bytes().strip() == installation_key()

    with profile_scope(bob["profile_id"]):
        assert private_setting("bob_secret") == "bob-original-secret"


def test_concurrent_backups_and_restores_serialize_per_profile(database, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    from afterword_engine.database import database_lock
    from afterword_engine.tenancy import profile_database_path

    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,rating,source) VALUES(?,?,?,?)",
            ("Serialized state", "Author", 5, "test"),
        )
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES(?,?,1)",
            ("serialized_secret", seal("keep-sidecar-aligned")),
        )
    baseline = backups.create_backup()

    monkeypatch.setattr(settings, "backup_retention_count", 6)

    def run_mixed_op(index: int):
        if index % 3 == 0:
            return backups.create_backup()["id"]
        if index % 3 == 1:
            return backups.restore_backup(baseline["id"])["restored_backup"]
        for write_idx in range(3):
            with transaction() as con:
                con.execute(
                    "INSERT INTO reads(title,author,rating,source) VALUES(?,?,?,?)",
                    (f"Concurrent write {index}-{write_idx}", "Writer", 4, "test"),
                )
        return f"writes-{index}"

    with ThreadPoolExecutor(max_workers=6) as executor:
        futures = [executor.submit(run_mixed_op, idx) for idx in range(6)]
        for future in futures:
            assert future.result(timeout=15)

    monkeypatch.setattr(settings, "backup_retention_count", 2)

    def run_prune_or_write(index: int):
        if index % 2 == 0:
            return backups.create_backup()["id"]
        with transaction() as con:
            con.execute(
                "INSERT INTO reads(title,author,rating,source) VALUES(?,?,?,?)",
                (f"Prune concurrent write {index}", "Writer", 5, "test"),
            )
        return f"prune-write-{index}"

    with ThreadPoolExecutor(max_workers=6) as executor:
        prune_futures = [executor.submit(run_prune_or_write, idx) for idx in range(6)]
        for future in prune_futures:
            assert future.result(timeout=15)

    assert not database_lock(profile_database_path()).is_locked()
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,rating,source) VALUES(?,?,?,?)",
            ("Final post-concurrency write", "Author", 5, "test"),
        )
    assert (
        row("SELECT 1 FROM reads WHERE title='Final post-concurrency write'")
        is not None
    )

    retained = backups.list_backups()
    regular_retained = [item for item in retained if item.get("trigger") != "safety"]
    safety_retained = [item for item in retained if item.get("trigger") == "safety"]
    assert len(regular_retained) == 2
    assert len(safety_retained) == 2
    retained_ids = {item["id"] for item in retained}
    backup_dir = database / "backups"
    sidecar_ids = {
        path.name.removesuffix(".secret.key")
        for path in backup_dir.glob("bookward-*.secret.key")
    }
    assert sidecar_ids == retained_ids
    assert private_setting("serialized_secret") == "keep-sidecar-aligned"


def test_job_trigger_routes_run_off_event_loop_during_restore_cutover(
    database, monkeypatch
):
    import asyncio
    from threading import Event

    import httpx

    from afterword_engine import profiles
    from afterword_engine.database import database_lock
    from afterword_engine.tenancy import profile_database_path, profile_scope

    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)
    profiles.initialize_auth()
    if profiles.account_count() == 0:
        profiles.create_first_admin("route-owner", "route-owner-password-long")
    alice = profiles.create_account("route-alice", "route-alice-password-long")
    bob = profiles.create_account("route-bob", "route-bob-password-long")
    profiles.update_password(alice["id"], f"cred-{uuid.uuid4().hex}")
    profiles.update_password(bob["id"], f"cred-{uuid.uuid4().hex}")
    alice_session, _ = profiles.create_session(alice["id"])
    bob_session, _ = profiles.create_session(bob["id"])
    alice_headers = {"x-bookward-session": alice_session}
    bob_headers = {"x-bookward-session": bob_session}

    for account in (alice, bob):
        with profile_scope(account["profile_id"]):
            initialize(seed_demo=False)

    with profile_scope(alice["profile_id"]):
        backup = backups.create_backup()

    alice_path = profile_database_path(alice["profile_id"])
    original_stage_restored = backups._stage_restored_database
    cutover_entered = Event()
    release_cutover = Event()

    def pause_during_locked_stage(source, directory, **kwargs):
        staged, next_epoch = original_stage_restored(source, directory, **kwargs)
        if profile_database_path() == alice_path:
            cutover_entered.set()
            assert release_cutover.wait(timeout=5)
        return staged, next_epoch

    monkeypatch.setattr(
        backups, "_stage_restored_database", pause_during_locked_stage
    )

    async def run_scenario():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as client:
            restore_task = asyncio.create_task(
                client.post(
                    f"/api/backups/{backup['id']}/restore",
                    json={},
                    headers=alice_headers,
                )
            )
            try:
                assert await asyncio.to_thread(cutover_entered.wait, 3)
                assert database_lock(alice_path).is_locked()

                alice_job_tasks = [
                    asyncio.create_task(
                        client.post(route, json={}, headers=alice_headers)
                    )
                    for route in (
                        "/api/sync",
                        "/api/score",
                        "/api/candidates/audit",
                        "/api/embeddings/rebuild",
                    )
                ]
                await asyncio.sleep(0.05)
                assert all(not task.done() for task in alice_job_tasks)

                # If any of the 4 routes ran enqueue_job() synchronously on the
                # event loop, health and Bob's job triggers would stall until cutover.
                loop = asyncio.get_running_loop()
                started = loop.time()
                health_res, bob_sync_res, bob_score_res = await asyncio.wait_for(
                    asyncio.gather(
                        client.get("/api/health"),
                        client.post("/api/sync", json={}, headers=bob_headers),
                        client.post("/api/score", json={}, headers=bob_headers),
                    ),
                    timeout=1.5,
                )
                assert loop.time() - started < 1.5
                assert health_res.status_code == 200
                assert bob_sync_res.status_code == 200
                assert bob_score_res.status_code == 200
                assert all(not task.done() for task in alice_job_tasks)

                release_cutover.set()
                restore_res, *alice_responses = await asyncio.wait_for(
                    asyncio.gather(restore_task, *alice_job_tasks),
                    timeout=5,
                )
                assert restore_res.status_code == 200
                for response in alice_responses:
                    assert response.status_code == 409
                    assert "restored" in response.json()["detail"].lower()

                retried_responses = await asyncio.wait_for(
                    asyncio.gather(
                        *(
                            client.post(route, json={}, headers=alice_headers)
                            for route in (
                                "/api/sync",
                                "/api/score",
                                "/api/candidates/audit",
                                "/api/embeddings/rebuild",
                            )
                        )
                    ),
                    timeout=5,
                )
                for response in retried_responses:
                    assert response.status_code == 200
                    assert response.json()["job_id"]
            finally:
                release_cutover.set()
                await asyncio.gather(restore_task, return_exceptions=True)

    asyncio.run(run_scenario())


def test_backup_scheduler_offloads_maintenance_and_skips_locked_profiles(
    database, monkeypatch, caplog
):
    import asyncio
    from threading import Event, Thread, get_ident

    from afterword_engine import profiles
    from afterword_engine.database import connect, database_lock
    from afterword_engine.tenancy import (
        current_profile_id,
        profile_database_path,
        profile_scope,
    )

    monkeypatch.setattr(settings, "retention_enabled", True)
    monkeypatch.setattr(settings, "backup_interval_hours", 24)
    profiles.initialize_auth()
    if profiles.account_count() == 0:
        profiles.create_first_admin("maint-owner", "maint-owner-password-with-enough-length")
    alice = profiles.create_account("maint-alice", "maint-alice-password-with-enough-length")
    bob = profiles.create_account("maint-bob", "maint-bob-password-with-enough-length")
    carol = profiles.create_account("maint-carol", "maint-carol-password-with-enough-length")

    for account in (alice, bob, carol):
        with profile_scope(account["profile_id"]):
            initialize(seed_demo=False)
            with transaction() as con:
                con.execute(
                    "INSERT INTO jobs(id, kind, status, created_at, finished_at) "
                    "VALUES('aged-job', 'refresh', 'complete', '2025-01-01 00:00:00', '2025-01-01 00:01:00')"
                )

    alice_path = profile_database_path(alice["profile_id"])
    lock_acquired = Event()
    release_lock = Event()

    def hold_alice_lock() -> None:
        with database_lock(alice_path):
            lock_acquired.set()
            release_lock.wait(timeout=10)

    observed_threads: dict[str, list[int]] = {"due": [], "run": []}
    original_due = backups.maintenance_is_due
    original_run = backups.run_scheduled_maintenance
    stop = asyncio.Event()

    def tracked_due(*args, **kwargs):
        observed_threads["due"].append(get_ident())
        return original_due(*args, **kwargs)

    def tracked_run(*args, **kwargs):
        observed_threads["run"].append(get_ident())
        if current_profile_id() == carol["profile_id"]:
            raise RuntimeError("simulated carol maintenance failure")
        return original_run(*args, **kwargs)

    monkeypatch.setattr(backups, "maintenance_is_due", tracked_due)
    monkeypatch.setattr(backups, "run_scheduled_maintenance", tracked_run)

    original_profile_backup = backups._run_scheduled_profile_backup
    target_profiles = {
        alice["profile_id"],
        bob["profile_id"],
        carol["profile_id"],
    }
    visited_profiles: set[str] = set()

    def tracked_profile_backup(profile_id: str):
        result = original_profile_backup(profile_id)
        visited_profiles.add(profile_id)
        if target_profiles.issubset(visited_profiles):
            stop.set()
        return result

    monkeypatch.setattr(backups, "_run_scheduled_profile_backup", tracked_profile_backup)

    async def run_scheduler():
        loop_thread_id = get_ident()
        lock_thread = Thread(target=hold_alice_lock, daemon=True)
        lock_thread.start()
        try:
            assert await asyncio.to_thread(lock_acquired.wait, 2)
            await asyncio.wait_for(backups.backup_scheduler_loop(stop), timeout=10)
            return loop_thread_id
        finally:
            release_lock.set()
            stop.set()
            await asyncio.to_thread(lock_thread.join, 2)

    caplog.set_level(logging.ERROR)
    loop_tid = asyncio.run(run_scheduler())

    assert observed_threads["due"]
    assert observed_threads["run"]
    assert all(tid != loop_tid for tid in observed_threads["due"])
    assert all(tid != loop_tid for tid in observed_threads["run"])

    # Locked Alice was skipped without pruning or blocking; unlocked Bob had aged job pruned;
    # Carol logged maintenance failure yet still received her scheduled backup.
    with profile_scope(alice["profile_id"]), connect() as con:
        assert con.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 1
        assert backups.list_backups() == []
    with profile_scope(bob["profile_id"]), connect() as con:
        assert con.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 0
        assert len(backups.list_backups()) == 1
    with profile_scope(carol["profile_id"]), connect() as con:
        assert con.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 1
        assert len(backups.list_backups()) == 1
    assert any(
        f"Scheduled Bookward storage maintenance failed for profile {carol['profile_id']}"
        in record.message
        for record in caplog.records
    )


def test_backup_scheduler_loop_runs_due_checks_off_event_loop_thread(
    database, monkeypatch
):
    profiles.initialize_auth()
    alice = profiles.create_account("sched-alice", "sched-alice-password-with-length")
    bob = profiles.create_account("sched-bob", "sched-bob-password-with-length")
    from afterword_engine.tenancy import profile_scope

    for profile_id in ("legacy", alice["profile_id"], bob["profile_id"]):
        with profile_scope(profile_id):
            initialize(seed_demo=False)

    loop_thread_id: int | None = None
    observed_threads: dict[str, set[int]] = {
        "auth_due": set(),
        "profile_ids": set(),
        "profile_due": set(),
    }
    checked_profiles: list[str] = []
    stop = asyncio.Event()

    orig_profile_ids = profiles.profile_ids

    def spy_auth_due(now=None):
        observed_threads["auth_due"].add(threading.get_ident())
        return False

    def spy_profile_ids(*args, **kwargs):
        observed_threads["profile_ids"].add(threading.get_ident())
        return orig_profile_ids(*args, **kwargs)

    def spy_backup_is_due(now=None):
        observed_threads["profile_due"].add(threading.get_ident())
        from afterword_engine.tenancy import current_profile_id

        checked_profiles.append(current_profile_id() or "legacy")
        if len(checked_profiles) >= 2:
            stop.set()
        return False

    monkeypatch.setattr(backups, "auth_backup_is_due", spy_auth_due)
    monkeypatch.setattr(profiles, "profile_ids", spy_profile_ids)
    monkeypatch.setattr(backups, "backup_is_due", spy_backup_is_due)

    # Hold an exclusive lock on Alice so backup_scheduler_loop skips Alice without blocking.
    alice_lock = database_lock(backups.profile_database_path(alice["profile_id"]))
    locked_ready = threading.Event()
    release_lock = threading.Event()

    def hold_alice():
        with alice_lock:
            locked_ready.set()
            release_lock.wait(timeout=5)

    holder = threading.Thread(target=hold_alice, daemon=True)
    holder.start()
    assert locked_ready.wait(timeout=2)

    orig_wait_for = asyncio.wait_for

    async def fast_initial_wait(coro, timeout):
        return await orig_wait_for(coro, 0.01 if timeout == 5 else timeout)

    monkeypatch.setattr(backups.asyncio, "wait_for", fast_initial_wait)

    async def run():
        nonlocal loop_thread_id
        loop_thread_id = threading.get_ident()
        await orig_wait_for(backups.backup_scheduler_loop(stop), timeout=2)

    try:
        asyncio.run(run())
    finally:
        stop.set()
        release_lock.set()
        holder.join(timeout=2)

    assert loop_thread_id is not None
    assert observed_threads["auth_due"] and loop_thread_id not in observed_threads["auth_due"]
    assert observed_threads["profile_ids"] and loop_thread_id not in observed_threads["profile_ids"]
    assert observed_threads["profile_due"] and loop_thread_id not in observed_threads["profile_due"]
    assert alice["profile_id"] not in checked_profiles
    assert set(checked_profiles) == {"legacy", bob["profile_id"]}


def test_scheduler_preserves_disabled_profile_snapshots_on_missing_data_volume_and_warns_during_auth_scrub(
    database, monkeypatch, caplog
):
    import uuid
    from afterword_engine.tenancy import profile_scope

    profiles.initialize_auth()
    profiles.create_account(
        "owner-dr", f"owner-dr-{uuid.uuid4().hex}", role="admin"
    )
    disabled_reader = profiles.create_account(
        "disabled-dr", f"disabled-dr-{uuid.uuid4().hex}"
    )
    disabled_pid = disabled_reader["profile_id"]
    with profile_scope(disabled_pid):
        initialize(seed_demo=False)

    monkeypatch.setattr(settings, "backup_retention_count", 1)
    monkeypatch.setattr(settings, "backup_interval_hours", 24)
    monkeypatch.setattr(backups, "BACKUP_INITIAL_DELAY_SECONDS", 0)
    monkeypatch.setattr(backups, "BACKUP_POLL_SECONDS", 0.05)

    with profile_scope(disabled_pid):
        snap = backups.create_backup()
        bdir = backups.backup_directory()
        surviving_id = "bookward-20260101T000000Z-aaaa1111"
        (bdir / f"{snap['id']}.sqlite3").rename(bdir / f"{surviving_id}.sqlite3")
        (bdir / f"{snap['id']}.secret.key").rename(bdir / f"{surviving_id}.secret.key")

    profiles.set_account_status(disabled_reader["id"], "disabled")
    auth_snap = backups.create_auth_backup()

    # Simulate disaster recovery: wipe /data profile DBs and restore auth.sqlite3
    # while leaving disabled_pid's SQLite file missing (since lifespan only boots active profiles).
    disabled_db = backups.profile_database_path(disabled_pid)
    disabled_db.unlink()
    backups.restore_auth_backup(auth_snap["id"])
    assert not disabled_db.exists()

    # Also simulate an active auth recovery hold alongside a pending auth-backup scrub.
    with profiles.auth_connect() as con:
        con.execute(
            "INSERT OR REPLACE INTO auth_meta(key,value) VALUES(?,?)",
            (backups.AUTH_BACKUP_HOLD_KEY, "2026-01-10T00:00:00+00:00"),
        )
    backups.record_pending_auth_backup_scrub(
        uuid.uuid4().hex, uuid.uuid4().hex, "deleteduser"
    )

    monkeypatch.setattr(
        backups,
        "_utc_now",
        lambda: datetime(2026, 1, 10, 0, 0, tzinfo=UTC),
    )
    caplog.set_level("WARNING", logger="afterword_engine.backups")

    async def run_once():
        stop = asyncio.Event()

        async def stop_soon():
            await asyncio.sleep(0.03)
            stop.set()

        await asyncio.gather(stop_soon(), backups.backup_scheduler_loop(stop))

    asyncio.run(run_once())

    # Surviving snapshot and sidecar for disabled profile must NOT be pruned while DB is missing.
    assert (bdir / f"{surviving_id}.sqlite3").is_file()
    assert (bdir / f"{surviving_id}.secret.key").is_file()
    assert any(
        "Scheduled identity-registry backup skipped while recovery hold is active"
        in record.message
        for record in caplog.records
    )
    assert any(
        f"Scheduled Bookward backup pruning skipped for disabled profile {disabled_pid}"
        in record.message
        for record in caplog.records
    )

    # Once the disabled profile is re-enabled and initialized, it enters recovery hold automatically.
    with profile_scope(disabled_pid):
        initialize(seed_demo=False)
        assert backups.recovery_hold_active() is True


def test_recovery_hold_survives_prior_wal_connect_and_partial_init_crash(
    tmp_path: Path, monkeypatch
):
    import uuid
    import afterword_engine.database as db_mod

    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)
    monkeypatch.delenv("AFTERWORD_AUTH_PASSWORD", raising=False)

    profiles.initialize_auth()
    profiles.create_first_admin("owner", f"owner-{uuid.uuid4().hex}")
    initialize(seed_demo=False)
    backups.create_backup()
    backups.create_auth_backup()

    # Case A: opening connect() / auth_connect() (writing 4 KB WAL headers) BEFORE
    # initialize() / initialize_auth() must still activate recovery holds.
    _wipe_live_data_volume(tmp_path)
    with connect() as con:
        con.execute("SELECT 1").fetchone()
    with profiles.auth_connect() as con:
        con.execute("PRAGMA journal_mode=WAL").fetchone()

    assert Path(settings.db).stat().st_size > 0
    assert profiles.auth_path().stat().st_size > 0

    profiles.initialize_auth()
    initialize(seed_demo=False)
    assert backups.auth_recovery_hold_active() is True
    assert backups.recovery_hold_active() is True

    # Case B: crash right after migration 1 commits in initialize() and right after
    # executescript(AUTH_SCHEMA) commits in initialize_auth().
    _wipe_live_data_volume(tmp_path)

    real_exec_migration = db_mod._execute_migration_script
    seen_migrations = 0

    def fail_on_second_migration(con, script):
        nonlocal seen_migrations
        seen_migrations += 1
        if seen_migrations == 2:
            raise sqlite3.OperationalError("simulated crash during migration 2")
        return real_exec_migration(con, script)

    monkeypatch.setattr(db_mod, "_execute_migration_script", fail_on_second_migration)
    with pytest.raises(sqlite3.DatabaseError, match="Schema migration 2 failed"):
        initialize(seed_demo=False)

    with connect() as con:
        versions = [
            item[0]
            for item in con.execute("SELECT version FROM schema_migrations ORDER BY version")
        ]
    assert versions == [1]
    assert backups.recovery_hold_active() is True

    monkeypatch.setattr(db_mod, "_execute_migration_script", real_exec_migration)
    initialize(seed_demo=False)
    assert backups.recovery_hold_active() is True

    real_backfill = profiles._backfill_has_local_username

    def fail_after_auth_executescript(_con):
        raise sqlite3.OperationalError("simulated crash after executescript")

    monkeypatch.setattr(
        profiles, "_backfill_has_local_username", fail_after_auth_executescript
    )
    with pytest.raises(sqlite3.OperationalError, match="simulated crash after executescript"):
        profiles.initialize_auth()

    with profiles.auth_connect() as con:
        auth_tables = {
            item[0]
            for item in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
    assert {"auth_meta", "accounts", "profiles"}.issubset(auth_tables)
    assert backups.auth_recovery_hold_active() is True

    monkeypatch.setattr(profiles, "_backfill_has_local_username", real_backfill)
    profiles.initialize_auth()
    assert backups.auth_recovery_hold_active() is True


def test_scheduled_backup_logs_recovery_hold_race_as_info_skip(
    database, monkeypatch, caplog
):
    profiles.initialize_auth()
    monkeypatch.setattr(settings, "backup_interval_hours", 24)
    monkeypatch.setattr(backups, "BACKUP_INITIAL_DELAY_SECONDS", 0)
    monkeypatch.setattr(backups, "BACKUP_POLL_SECONDS", 0.05)

    def raise_hold_error(*args, **kwargs):
        raise backups.RecoveryHoldError("hold activated concurrently")

    monkeypatch.setattr(backups, "create_backup", raise_hold_error)
    monkeypatch.setattr(backups, "auth_backup_is_due", lambda now=None: False)
    monkeypatch.setattr(backups, "backup_is_due", lambda now=None: True)
    caplog.set_level("INFO", logger="afterword_engine.backups")

    assert backups._run_scheduled_profile_backup("legacy") is None

    async def run_once():
        stop = asyncio.Event()

        async def stop_soon():
            await asyncio.sleep(0.03)
            stop.set()

        await asyncio.gather(stop_soon(), backups.backup_scheduler_loop(stop))

    asyncio.run(run_once())

    info_messages = [
        record.message for record in caplog.records if record.levelname == "INFO"
    ]
    error_messages = [
        record.message for record in caplog.records if record.levelno >= 40
    ]
    assert any(
        "Scheduled Bookward backup skipped for profile legacy while recovery hold is active"
        in message
        for message in info_messages
    )
    assert error_messages == []


def test_recovery_retention_preserves_all_snapshots_and_sidecars_until_explicit_release(
    tmp_path: Path, monkeypatch
):
    import uuid
    from afterword_engine.secrets import installation_key_path
    from afterword_engine.tenancy import profile_scope

    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.setattr(settings, "backup_interval_hours", 24)
    monkeypatch.setattr(settings, "backup_retention_count", 7)
    monkeypatch.setattr(backups, "BACKUP_INITIAL_DELAY_SECONDS", 0)
    monkeypatch.setattr(backups, "BACKUP_POLL_SECONDS", 0.02)
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)
    monkeypatch.delenv("AFTERWORD_AUTH_PASSWORD", raising=False)

    base_now = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
    profiles.initialize_auth()
    profiles.create_first_admin("owner", f"owner-{uuid.uuid4().hex}")
    alice = profiles.create_account("alice", f"alice-{uuid.uuid4().hex}")
    disabled_acct = profiles.create_account(
        "disabled-user", f"disabled-{uuid.uuid4().hex}"
    )
    erased_acct = profiles.create_account(
        "erased-user", f"erased-{uuid.uuid4().hex}"
    )

    # Create 3 surviving snapshots + distinct rotated Fernet key sidecars for Alice.
    alice_snaps: list[str] = []
    alice_sidecar_bytes: dict[str, bytes] = {}
    alice_markers: dict[int, str] = {}
    with profile_scope(alice["profile_id"]):
        initialize(seed_demo=False)
        alice_bdir = backups.backup_directory()
        for idx, hours_ago in enumerate((75, 50, 25), start=1):
            rotated_key = Fernet.generate_key()
            installation_key_path().write_bytes(rotated_key)
            marker = f"alice-m{idx}-{uuid.uuid4().hex}"
            alice_markers[idx] = marker
            with transaction() as con:
                con.execute(
                    "INSERT INTO reads(title,author,source) VALUES(?,?,?)",
                    (f"Alice book {idx}", "Author", "test"),
                )
                con.execute(
                    "INSERT INTO settings(key,value,secret) VALUES(?,?,1) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value,secret=1",
                    ("alice_sealed_marker", seal(marker)),
                )
            snap_id = _backdate_profile_snapshot(
                backups.create_backup()["id"],
                base_now - timedelta(hours=hours_ago),
            )
            alice_snaps.append(snap_id)
            alice_sidecar_bytes[snap_id] = (
                alice_bdir / f"{snap_id}.secret.key"
            ).read_bytes()

    # Create 2 surviving expired snapshots + sidecars on disabled_acct, and 1 snapshot on erased_acct.
    disabled_snaps: list[str] = []
    with profile_scope(disabled_acct["profile_id"]):
        initialize(seed_demo=False)
        disabled_bdir = backups.backup_directory()
        for idx, hours_ago in enumerate((90, 60), start=1):
            with transaction() as con:
                con.execute(
                    "INSERT INTO reads(title,author,source) VALUES(?,?,?)",
                    (f"Disabled book {idx}", "Author", "test"),
                )
                con.execute(
                    "INSERT INTO settings(key,value,secret) VALUES(?,?,1) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value,secret=1",
                    ("disabled_sealed_marker", seal(f"disabled-m{idx}-{uuid.uuid4().hex}")),
                )
            snap_id = _backdate_profile_snapshot(
                backups.create_backup()["id"],
                base_now - timedelta(hours=hours_ago),
            )
            disabled_snaps.append(snap_id)

    with profile_scope(erased_acct["profile_id"]):
        initialize(seed_demo=False)
        erased_bdir = backups.backup_directory()
        erased_snap = backups.create_backup()["id"]
        assert (erased_bdir / f"{erased_snap}.sqlite3").is_file()

    # Create 3 surviving identity-registry snapshots.
    auth_snaps = [
        _backdate_auth_snapshot(
            backups.create_auth_backup()["id"],
            base_now - timedelta(hours=hours_ago),
        )
        for hours_ago in (75, 50, 25)
    ]

    # Now drop retention to 1 (strictly below the 3 surviving snapshots) and simulate /data loss.
    monkeypatch.setattr(settings, "backup_retention_count", 1)
    _wipe_live_data_volume(tmp_path)

    # Boot on empty /data: holds arm before restore, then restore identity registry & both profiles.
    profiles.initialize_auth()
    with profile_scope("legacy"):
        initialize(seed_demo=False)
    assert backups.auth_recovery_hold_active() is True

    # Restore middle auth snapshot (auth_snaps[1]): must keep auth hold active and retain all 3 + safety.
    backups.restore_auth_backup(auth_snaps[1])
    assert backups.auth_recovery_hold_active() is True
    auth_ids_after_restore = {
        item["id"] for item in backups.identity_backup_status()["backups"]
    }
    assert set(auth_snaps) <= auth_ids_after_restore
    assert len(auth_ids_after_restore) == 4  # 3 surviving + 1 safety snapshot

    # Before Alice's live DB is initialized on fresh /data, recovery_hold_active() and
    # profiles_journal_summary(include_recovery_hold=True) already treat Alice as held
    # because surviving snapshots exist, and _prune_backups() preserves all 3 snapshots + sidecars.
    summary_by_profile = {
        item["profile_id"]: item
        for item in profiles.profiles_journal_summary(include_recovery_hold=True)
    }
    assert summary_by_profile[alice["profile_id"]]["has_recovery_hold"] is True
    assert summary_by_profile[erased_acct["profile_id"]]["has_recovery_hold"] is True
    with profile_scope(alice["profile_id"]):
        assert not backups.profile_database_path().exists()
        assert backups.recovery_hold_active() is True
        with monkeypatch.context() as mp:
            mp.setattr(backups, "auth_recovery_hold_active", lambda: False)
            backups._prune_backups()
        assert {item["id"] for item in backups.list_backups()} == set(alice_snaps)
        initialize(seed_demo=False)
        assert backups.recovery_hold_active() is True
        alice_restore = backups.restore_backup(alice_snaps[1])
        alice_safety_id = alice_restore["safety_backup"]["id"]
        assert backups.recovery_hold_active() is True
        assert private_setting("alice_sealed_marker") == alice_markers[2]
        # All 3 pre-disaster snapshots + safety snapshot and all 4 key sidecars survive restore!
        expected_alice_after_restore = set(alice_snaps) | {alice_safety_id}
        assert {item["id"] for item in backups.list_backups()} == expected_alice_after_restore
        for sid in expected_alice_after_restore:
            assert (alice_bdir / f"{sid}.sqlite3").is_file()
            assert (alice_bdir / f"{sid}.secret.key").is_file()
        for orig_id, expected_key in alice_sidecar_bytes.items():
            assert (alice_bdir / f"{orig_id}.secret.key").read_bytes() == expected_key

        # Confirmed manual backup also keeps hold active and retains all 5 snapshots + sidecars!
        with pytest.raises(backups.RecoveryHoldError):
            backups.create_backup()
        manual = backups.create_backup(confirm_recovery_hold=True)
        assert backups.recovery_hold_active() is True
        expected_alice_after_manual = expected_alice_after_restore | {manual["id"]}
        assert {item["id"] for item in backups.list_backups()} == expected_alice_after_manual
        for sid in expected_alice_after_manual:
            assert (alice_bdir / f"{sid}.sqlite3").is_file()
            assert (alice_bdir / f"{sid}.secret.key").is_file()

    with profile_scope(disabled_acct["profile_id"]):
        initialize(seed_demo=False)
        assert backups.recovery_hold_active() is True
        disabled_restore = backups.restore_backup(disabled_snaps[0])
        disabled_safety_id = disabled_restore["safety_backup"]["id"]
        assert backups.recovery_hold_active() is True
    profiles.set_account_status(disabled_acct["id"], "disabled")

    # Manual/direct auth backup while held also retains all snapshots without pruning.
    manual_auth = backups.create_auth_backup(prune=True)
    assert backups.auth_recovery_hold_active() is True
    expected_auth_during_hold = auth_ids_after_restore | {manual_auth["id"]}
    assert {
        item["id"] for item in backups.identity_backup_status()["backups"]
    } == expected_auth_during_hold

    # Account erasure during recovery still purges the erased profile's backups immediately and scrubs
    # erased_acct in-place from all 5 surviving auth-registry snapshots without deleting any of them.
    with profile_scope(erased_acct["profile_id"]):
        initialize(seed_demo=False)
    profiles.delete_account(erased_acct["id"])
    assert not erased_bdir.exists()
    assert backups.auth_recovery_hold_active() is True
    assert {
        item["id"] for item in backups.identity_backup_status()["backups"]
    } == expected_auth_during_hold
    for auth_id in expected_auth_during_hold:
        with sqlite3.connect(
            backups.auth_backup_directory() / f"{auth_id}.sqlite3"
        ) as con:
            assert (
                con.execute(
                    "SELECT 1 FROM accounts WHERE id=?", (erased_acct["id"],)
                ).fetchone()
                is None
            )

    # Run scheduled cycles (first run immediately after restore AND +30h later past interval & expire_before).
    orig_wait_for = asyncio.wait_for

    async def run_one_scheduler_cycle():
        stop = asyncio.Event()
        wait_calls = 0

        async def stop_at_end_of_cycle(coro, timeout):
            nonlocal wait_calls
            wait_calls += 1
            if wait_calls >= 2:
                stop.set()
            return await orig_wait_for(coro, timeout)

        with monkeypatch.context() as mp:
            mp.setattr(backups.asyncio, "wait_for", stop_at_end_of_cycle)
            await orig_wait_for(backups.backup_scheduler_loop(stop), timeout=10)

    asyncio.run(run_one_scheduler_cycle())
    future_now = datetime.now(UTC) + timedelta(hours=30)
    monkeypatch.setattr(backups, "_utc_now", lambda: future_now)
    asyncio.run(run_one_scheduler_cycle())

    # Every snapshot and sidecar across Alice, disabled_acct, and auth-registry must STILL survive!
    with profile_scope(alice["profile_id"]):
        assert backups.recovery_hold_active() is True
        assert {item["id"] for item in backups.list_backups()} == expected_alice_after_manual
        for sid in expected_alice_after_manual:
            assert (alice_bdir / f"{sid}.secret.key").is_file()
    with profile_scope(disabled_acct["profile_id"]):
        assert backups.recovery_hold_active() is True
        expected_disabled_during_hold = set(disabled_snaps) | {disabled_safety_id}
        assert {item["id"] for item in backups.list_backups()} == expected_disabled_during_hold
        for sid in expected_disabled_during_hold:
            assert (disabled_bdir / f"{sid}.secret.key").is_file()
    assert {
        item["id"] for item in backups.identity_backup_status()["backups"]
    } == expected_auth_during_hold

    # Explicit CLI operator release: normal pruning resumes for Alice, disabled_acct, and auth-registry!
    from afterword_engine import auth_admin

    auth_admin.main(["release-hold", alice["profile_id"], "--confirm"])
    auth_admin.main(["release-hold", disabled_acct["profile_id"], "--confirm"])
    auth_admin.main(["release-hold", "auth", "--confirm"])
    with profile_scope(alice["profile_id"]):
        assert backups.recovery_hold_active() is False
    with profile_scope(disabled_acct["profile_id"]):
        assert backups.recovery_hold_active() is False
    assert backups.auth_recovery_hold_active() is False

    asyncio.run(run_one_scheduler_cycle())

    # Normal retention keeps the scheduled snapshot and the independent safety copy.
    with profile_scope(alice["profile_id"]):
        post_release_alice = {item["trigger"]: item["id"] for item in backups.list_backups()}
        assert set(post_release_alice) == {"scheduled", "safety"}
        assert post_release_alice["safety"] == alice_safety_id
        kept_alice_id = post_release_alice["scheduled"]
        assert kept_alice_id not in expected_alice_after_manual
        assert (alice_bdir / f"{kept_alice_id}.secret.key").is_file()
        assert (alice_bdir / f"{alice_safety_id}.secret.key").is_file()
        for old_id in expected_alice_after_manual - {alice_safety_id}:
            assert not (alice_bdir / f"{old_id}.sqlite3").exists()
            assert not (alice_bdir / f"{old_id}.secret.key").exists()
    with profile_scope(disabled_acct["profile_id"]):
        assert backups.list_backups() == []
        assert list(disabled_bdir.glob("bookward-*.secret.key")) == []
    post_release_auth = backups.identity_backup_status()["backups"]
    assert len(post_release_auth) == 1
    assert post_release_auth[0]["id"] not in expected_auth_during_hold


def test_list_backups_tie_breaks_identical_second_and_mtime_ns(database, monkeypatch):
    import os

    first = backups.create_backup()
    second = backups.create_backup()
    backup_dir = backups.backup_directory()
    shared_stamp = "20261128T224100Z"
    id_a = f"bookward-{shared_stamp}-aaaa1111"
    id_b = f"bookward-{shared_stamp}-bbbb2222"
    path_a = backup_dir / f"{id_a}.sqlite3"
    path_b = backup_dir / f"{id_b}.sqlite3"
    (backup_dir / f"{first['id']}.sqlite3").replace(path_a)
    (backup_dir / f"{second['id']}.sqlite3").replace(path_b)
    first_key = backup_dir / f"{first['id']}.secret.key"
    second_key = backup_dir / f"{second['id']}.secret.key"
    if first_key.exists():
        first_key.replace(backup_dir / f"{id_a}.secret.key")
    if second_key.exists():
        second_key.replace(backup_dir / f"{id_b}.secret.key")

    identical_ns = 1_795_905_660_000_000_000
    os.utime(path_a, ns=(identical_ns, identical_ns))
    os.utime(path_b, ns=(identical_ns, identical_ns))

    listed = backups.list_backups()
    assert [entry["id"] for entry in listed] == [id_b, id_a]

    monkeypatch.setattr(settings, "backup_retention_count", 1)
    backups._prune_backups()
    retained = backups.list_backups()
    assert [entry["id"] for entry in retained] == [id_b]


def test_scheduled_backup_skips_snapshot_when_stop_set_during_maintenance(
    database, monkeypatch
):
    profiles.initialize_auth()
    profiles.create_first_admin("sched-owner", "sched-owner-cred-long-enough")
    from afterword_engine.tenancy import profile_scope

    with profile_scope("legacy"):
        initialize(seed_demo=False)

    monkeypatch.setattr(backups, "BACKUP_INITIAL_DELAY_SECONDS", 0)
    monkeypatch.setattr(backups, "BACKUP_POLL_SECONDS", 0.05)

    stop = asyncio.Event()
    maintenance_runs: list[str] = []
    snapshot_calls: list[str] = []

    monkeypatch.setattr(backups, "auth_backup_is_due", lambda now=None: False)
    monkeypatch.setattr(backups, "maintenance_is_due", lambda now=None: True)
    monkeypatch.setattr(backups, "backup_is_due", lambda now=None: True)

    def maintenance_sets_stop():
        from afterword_engine.tenancy import current_profile_id

        maintenance_runs.append(current_profile_id() or "legacy")
        stop.set()
        return {"pruned": 0}

    def unexpected_create_backup(*args, **kwargs):
        from afterword_engine.tenancy import current_profile_id

        snapshot_calls.append(current_profile_id() or "legacy")
        return {"id": "unexpected"}

    monkeypatch.setattr(backups, "run_scheduled_maintenance", maintenance_sets_stop)
    monkeypatch.setattr(backups, "create_backup", unexpected_create_backup)

    asyncio.run(asyncio.wait_for(backups.backup_scheduler_loop(stop), timeout=2.0))

    assert len(maintenance_runs) == 1
    assert snapshot_calls == []

    # Direct helper calls with stop already set also skip auth and profile snapshots.
    auth_calls: list[int] = []
    monkeypatch.setattr(backups, "auth_backup_is_due", lambda now=None: True)
    monkeypatch.setattr(
        backups, "create_auth_backup", lambda *a, **kw: auth_calls.append(1)
    )
    assert backups._run_scheduled_auth_backup(stop=stop) is None
    assert backups._run_scheduled_profile_backup("legacy", stop=stop) is None
    assert auth_calls == []
    assert snapshot_calls == []


def test_scheduled_auth_backup_preserves_snapshots_during_profile_recovery(database, monkeypatch):
    monkeypatch.setattr(settings, "backup_interval_hours", 24)
    monkeypatch.setattr(settings, "backup_retention_count", 1)
    profiles.initialize_auth()
    profiles.create_first_admin("hold-owner", uuid.uuid4().hex)
    with profile_scope("legacy"):
        initialize(seed_demo=False)
        with transaction() as con:
            con.execute(
                "INSERT OR REPLACE INTO settings(key,value,secret) VALUES(?,?,0)",
                (backups.RECOVERY_HOLD_KEY, datetime.now(UTC).isoformat()),
            )
    aged = _backdate_auth_snapshot(
        backups.create_auth_backup()["id"], datetime.now(UTC) - timedelta(hours=25)
    )

    assert backups.auth_backup_is_due()
    status = backups.identity_backup_status()
    assert status["recovery_hold"] is False
    assert status["retention_paused"] is True
    scheduled = backups._run_scheduled_auth_backup()
    assert scheduled is not None
    assert scheduled["id"] != aged
    assert (backups.auth_backup_directory() / f"{aged}.sqlite3").is_file()
    assert (backups.auth_backup_directory() / f"{scheduled['id']}.sqlite3").is_file()


def test_admin_accounts_and_auth_admin_cli_list_and_clear_restore_journals(
    database, monkeypatch, capsys, caplog
):
    from afterword_engine import auth_admin, profiles
    from afterword_engine.tenancy import profile_scope

    profiles.initialize_auth()
    owner = profiles.create_first_admin("owner-admin", "owner-admin-password-long")
    active_reader = profiles.create_account(
        "active-fenced", "active-fenced-password-long", "Active Fenced"
    )
    disabled_reader = profiles.create_account(
        "disabled-fenced", "disabled-fenced-password-long", "Disabled Fenced"
    )
    healthy_admin = profiles.create_account(
        "healthy-admin", "healthy-admin-password-long", "Healthy Admin", "admin"
    )
    profiles.update_password(healthy_admin["id"], f"cred-{uuid.uuid4().hex}")
    profiles.set_account_status(disabled_reader["id"], "disabled")

    for pid in ("legacy", active_reader["profile_id"], disabled_reader["profile_id"]):
        with profile_scope(pid):
            journal = backups._restore_journal_path()
            journal.parent.mkdir(parents=True, exist_ok=True)
            journal.write_text(
                '{"safety_backup": "bookward-20260101T000000Z-deadbeef"}',
                encoding="utf-8",
            )
            journal.chmod(0o600)

    admin_session, _ = profiles.create_session(healthy_admin["id"])
    client = TestClient(app, headers={"x-bookward-session": admin_session})

    listing = client.get("/admin/accounts")
    assert listing.status_code == 200
    payload = listing.json()
    by_profile = {item["profile_id"]: item for item in payload["accounts"]}
    assert by_profile["legacy"]["has_restore_journal"] is True
    assert by_profile[active_reader["profile_id"]]["has_restore_journal"] is True
    assert by_profile[disabled_reader["profile_id"]]["has_restore_journal"] is True
    assert by_profile[healthy_admin["profile_id"]]["has_restore_journal"] is False
    assert {item["profile_id"] for item in payload["fenced_profiles"]} == {
        "legacy",
        active_reader["profile_id"],
        disabled_reader["profile_id"],
    }
    assert payload["unattached_fenced_profiles"] == []

    # Operator CLI lists fenced profiles across legacy, active, and disabled profiles.
    capsys.readouterr()
    auth_admin.main(["fenced"])
    fenced_out = capsys.readouterr().out
    assert "legacy\tstatus=active\taccount=owner-admin\tfenced" in fenced_out
    assert (
        f"{active_reader['profile_id']}\tstatus=active\taccount=active-fenced\tfenced"
        in fenced_out
    )
    assert (
        f"{disabled_reader['profile_id']}\tstatus=disabled\taccount=disabled-fenced\tfenced"
        in fenced_out
    )
    assert healthy_admin["profile_id"] not in fenced_out

    # Clearing without --confirm fails closed and warns that automatic rollback is skipped.
    with pytest.raises(SystemExit) as missing_confirm:
        auth_admin.main(["clear-journal", "legacy"])
    assert missing_confirm.value.code == 2
    err_out = capsys.readouterr().err
    assert "skips automatic rollback" in err_out
    assert backups.has_restore_journal("legacy") is True

    # Unknown profile fails cleanly.
    with pytest.raises(SystemExit) as missing_profile:
        auth_admin.main(
            ["clear-journal", "00000000000000000000000000000000", "--confirm"]
        )
    assert missing_profile.value.code == 2

    # Explicit --confirm clears legacy and disabled profile journals and emits audit warnings.
    caplog.clear()
    auth_admin.main(["clear-journal", "legacy", "--confirm"])
    clear_legacy_out = capsys.readouterr().out
    assert "Cleared restore journal for profile legacy." in clear_legacy_out
    assert "automatic rollback was skipped" in clear_legacy_out
    assert backups.has_restore_journal("legacy") is False

    auth_admin.main(["clear-journal", disabled_reader["profile_id"], "--confirm"])
    clear_disabled_out = capsys.readouterr().out
    assert (
        f"Cleared restore journal for profile {disabled_reader['profile_id']}."
        in clear_disabled_out
    )
    assert backups.has_restore_journal(disabled_reader["profile_id"]) is False

    audit_messages = [
        record.getMessage()
        for record in caplog.records
        if record.name == "afterword_engine.auth_admin" and record.levelname == "WARNING"
    ]
    assert len(audit_messages) == 2

    # If the original owner account is deleted while legacy becomes unattached and fenced,
    # /admin/accounts still surfaces legacy under unattached_fenced_profiles.
    profiles.delete_account(owner["id"], actor_account_id=healthy_admin["id"])
    with profile_scope("legacy"):
        legacy_journal = backups._restore_journal_path()
        legacy_journal.write_text(
            '{"safety_backup": "bookward-20260101T000000Z-deadbeef"}',
            encoding="utf-8",
        )
        legacy_journal.chmod(0o600)

    after_delete_listing = client.get("/admin/accounts").json()
    assert [
        item["profile_id"] for item in after_delete_listing["unattached_fenced_profiles"]
    ] == ["legacy"]


def test_interrupted_restore_fresh_registry_and_confirmed_manual_backup_retain_snapshots_until_cli_release(
    tmp_path: Path, monkeypatch, capsys
):
    """Validate retention=1 protection across an interrupted restore, a fresh identity
    registry, and a confirmed manual backup until explicit CLI release-hold."""
    from afterword_engine import auth_admin

    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.setattr(settings, "backup_interval_hours", 24)
    monkeypatch.setattr(settings, "backup_retention_count", 1)
    monkeypatch.setattr(backups, "BACKUP_INITIAL_DELAY_SECONDS", 0)
    monkeypatch.setattr(backups, "BACKUP_POLL_SECONDS", 0.05)
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)
    monkeypatch.delenv("AFTERWORD_AUTH_PASSWORD", raising=False)

    orig_wait_for = asyncio.wait_for

    async def run_one_scheduler_cycle() -> None:
        stop = asyncio.Event()
        wait_calls = 0

        async def stop_at_end_of_cycle(awaitable, timeout):
            nonlocal wait_calls
            wait_calls += 1
            if wait_calls >= 2:
                stop.set()
            return await orig_wait_for(awaitable, timeout=timeout)

        with monkeypatch.context() as mp:
            mp.setattr(backups.asyncio, "wait_for", stop_at_end_of_cycle)
            await orig_wait_for(backups.backup_scheduler_loop(stop), timeout=10)

    now = datetime.now(UTC)
    profiles.initialize_auth()
    owner = profiles.create_first_admin("owner", f"pw-{uuid.uuid4().hex}")
    reader_a = profiles.create_account("reader-a", f"pw-{uuid.uuid4().hex}")
    reader_b = profiles.create_account("reader-b", f"pw-{uuid.uuid4().hex}")
    reader_c = profiles.create_account("reader-c", f"pw-{uuid.uuid4().hex}")

    # Seed two historical auth snapshots (>24h old) and recover a 0-byte corrupt
    # auth.sqlite3 via CLI restore BEFORE future_t1 so the scheduler also exercises
    # auth-registry hold retention across future_t1!
    auth_bdir = backups.auth_backup_directory()
    extra_user = profiles.create_account("ephemeral", f"pw-{uuid.uuid4().hex}")
    created_auth = backups.create_auth_backup()["id"]
    shutil_copy = (auth_bdir / f"{created_auth}.sqlite3").read_bytes()
    synthetic_older_auth = "bookward-auth-20260101T000000Z-11112222"
    older_auth_path = auth_bdir / f"{synthetic_older_auth}.sqlite3"
    older_auth_path.write_bytes(shutil_copy)
    older_auth_path.chmod(0o600)
    second_auth_old = _backdate_auth_snapshot(created_auth, now - timedelta(hours=36))
    assert {p.stem for p in auth_bdir.glob("bookward-auth-*.sqlite3")} == {
        second_auth_old,
        synthetic_older_auth,
    }

    def _seed_profile_with_two_aged_snapshots_and_distinct_keys(pid: str) -> tuple[Path, list[str]]:
        with profile_scope(pid):
            initialize(seed_demo=False)
            bdir = backups.backup_directory()
            kpath = installation_key_path()
            assert kpath is not None
            with transaction() as con:
                con.execute(
                    "INSERT INTO settings(key,value,secret) VALUES(?,?,1)",
                    ("vault_tok", seal(f"tok-1-{uuid.uuid4().hex}")),
                )
            s1_raw = backups.create_backup()["id"]
            s1_db_bytes = (bdir / f"{s1_raw}.sqlite3").read_bytes()
            s1_key_bytes = (bdir / f"{s1_raw}.secret.key").read_bytes()

            # Rotate key + re-initialize to produce a second snapshot with a distinct .secret.key.
            live_db = profile_database_path()
            live_db.unlink()
            Path(f"{live_db}-wal").unlink(missing_ok=True)
            Path(f"{live_db}-shm").unlink(missing_ok=True)
            kpath.unlink()
            initialize(seed_demo=False)
            # Clear the fresh-init hold so we also test an interrupted restore that starts UNHELD!
            auth_admin.main(["release-hold", pid, "--confirm"])
            capsys.readouterr()
            with transaction() as con:
                con.execute(
                    "INSERT INTO settings(key,value,secret) VALUES(?,?,1)",
                    ("vault_tok", seal(f"tok-2-{uuid.uuid4().hex}")),
                )
            s2_raw = backups.create_backup()["id"]
            # Restore s1 alongside s2 so both aged snapshots + distinct .secret.key sidecars exist.
            (bdir / f"{s1_raw}.sqlite3").write_bytes(s1_db_bytes)
            (bdir / f"{s1_raw}.sqlite3").chmod(0o600)
            (bdir / f"{s1_raw}.secret.key").write_bytes(s1_key_bytes)
            (bdir / f"{s1_raw}.secret.key").chmod(0o600)
            s1 = _backdate_profile_snapshot(s1_raw, now - timedelta(hours=72))
            s2 = _backdate_profile_snapshot(s2_raw, now - timedelta(hours=48))
            assert (bdir / f"{s1}.secret.key").read_bytes() != (
                bdir / f"{s2}.secret.key"
            ).read_bytes()
            assert backups.recovery_hold_active() is False
            return bdir, [s1, s2]

    bdir_a, snaps_a = _seed_profile_with_two_aged_snapshots_and_distinct_keys(
        reader_a["profile_id"]
    )
    bdir_b, snaps_b = _seed_profile_with_two_aged_snapshots_and_distinct_keys(
        reader_b["profile_id"]
    )
    bdir_c, snaps_c = _seed_profile_with_two_aged_snapshots_and_distinct_keys(
        reader_c["profile_id"]
    )

    # --- 1. Interrupted restore retention validation ---
    # 1a) reader_a crashes mid-swap (with live DB unlinked!) from an UNHELD live DB.
    with profile_scope(reader_a["profile_id"]):
        live_a = profile_database_path()

        def crash_unlinking_live(
            staged, key_source=None, *, before_swap=None, **_kwargs
        ):
            if before_swap is not None:
                before_swap()
            assert key_source is not None
            live_a.unlink(missing_ok=True)
            staged.unlink(missing_ok=True)
            raise _SimulatedCrash("mid-swap crash with missing live db")

        with monkeypatch.context() as mp:
            mp.setattr(backups, "_replace_live_database", crash_unlinking_live)
            with pytest.raises(_SimulatedCrash):
                backups.restore_backup(snaps_a[0])

        assert backups.has_restore_journal() is True
        assert not live_a.exists()
        # Safety snapshot was created before crash; neither aged snapshot nor sidecar was pruned!
        fenced_ids_a = {item["id"] for item in backups.list_backups()}
        assert set(snaps_a).issubset(fenced_ids_a)
        assert len(fenced_ids_a) == 3
        # Direct _prune_backups() while fenced with missing live_a MUST fail closed (no deletion).
        backups._prune_backups()
        assert {item["id"] for item in backups.list_backups()} == fenced_ids_a
        for sid in fenced_ids_a:
            assert (bdir_a / f"{sid}.secret.key").is_file()

    # CLI release-hold refuses while fenced; CLI holds surfaces fenced state.
    with pytest.raises(SystemExit) as fenced_release_err:
        auth_admin.main(["release-hold", reader_a["profile_id"], "--confirm"])
    assert fenced_release_err.value.code == 2
    assert "interrupted restore" in capsys.readouterr().err
    auth_admin.main(["holds"])
    assert f"{reader_a['profile_id']}\tstatus=active\taccount=reader-a\tfenced" in capsys.readouterr().out

    # 1b) reader_b has an unrecoverable journal (missing safety_backup) -> recovered via alternate restore_backup().
    with profile_scope(reader_b["profile_id"]):
        journal_b = backups._restore_journal_path()
        journal_b.write_text(
            json.dumps(
                {
                    "safety_backup": "bookward-20260101T000000Z-deadbeef",
                    "selected_backup": snaps_b[0],
                }
            ),
            encoding="utf-8",
        )
        journal_b.chmod(0o600)

    # 1c) reader_c has a stuck restore journal -> operator runs CLI clear-journal --confirm.
    with profile_scope(reader_c["profile_id"]):
        journal_c = backups._restore_journal_path()
        journal_c.write_text(
            json.dumps({"safety_backup": "bookward-20260101T000000Z-cafebabe"}),
            encoding="utf-8",
        )
        journal_c.chmod(0o600)

    # Also corrupt auth.sqlite3 to 0 bytes and recover via CLI restore before future_t1:
    auth_live = profiles.auth_path()
    auth_live.write_bytes(b"")
    Path(f"{auth_live}-wal").unlink(missing_ok=True)
    Path(f"{auth_live}-shm").unlink(missing_ok=True)
    auth_admin.main(["restore", second_auth_old, "--confirm"])
    capsys.readouterr()
    assert backups.auth_recovery_hold_active() is True
    assert {p.stem for p in auth_bdir.glob("bookward-auth-*.sqlite3")} == {
        second_auth_old,
        synthetic_older_auth,
    }

    # Scheduler cycle while all three profiles are fenced and auth is held must preserve every snapshot and sidecar!
    future_t1 = now + timedelta(hours=30)
    monkeypatch.setattr(backups, "_utc_now", lambda: future_t1)
    asyncio.run(run_one_scheduler_cycle())
    with profile_scope(reader_a["profile_id"]):
        assert {item["id"] for item in backups.list_backups()} == fenced_ids_a
    with profile_scope(reader_b["profile_id"]):
        assert {item["id"] for item in backups.list_backups()} == set(snaps_b)
    with profile_scope(reader_c["profile_id"]):
        assert {item["id"] for item in backups.list_backups()} == set(snaps_c)
    assert {p.stem for p in auth_bdir.glob("bookward-auth-*.sqlite3")} == {
        second_auth_old,
        synthetic_older_auth,
    }

    # Now recover all three interrupted-restore paths:
    # reader_a: automatic recover_interrupted_restore() rollback
    with profile_scope(reader_a["profile_id"]):
        assert backups.recover_interrupted_restore() is True
        assert backups.has_restore_journal() is False
        assert backups.recovery_hold_active() is True
    # reader_b: alternate snapshot restore_backup() when safety_backup was missing
    with profile_scope(reader_b["profile_id"]):
        backups.restore_backup(snaps_b[0])
        assert backups.has_restore_journal() is False
        assert backups.recovery_hold_active() is True
    # reader_c: CLI clear-journal --confirm
    auth_admin.main(["clear-journal", reader_c["profile_id"], "--confirm"])
    capsys.readouterr()
    with profile_scope(reader_c["profile_id"]):
        assert backups.has_restore_journal() is False
        assert backups.recovery_hold_active() is True

    # Run a scheduler cycle (+45h) while reader_a, reader_b, and reader_c are active
    # accounts in the restored registry: none of their snapshots or sidecars may be pruned!
    future_t1b = now + timedelta(hours=45)
    monkeypatch.setattr(backups, "_utc_now", lambda: future_t1b)
    asyncio.run(run_one_scheduler_cycle())

    # --- 2. Fresh identity registry validation ---
    # Seed legacy with two aged snapshots (>60h old) BEFORE wiping auth.sqlite3 so we also
    # verify that when ONLY the identity registry is fresh (legacy DB still intact & unheld),
    # auth_recovery_hold_active() protects existing profile snapshots from retention=1 pruning!
    with profile_scope("legacy"):
        initialize(seed_demo=False)
        legacy_bdir = backups.backup_directory()
        legacy_first_raw = backups.create_backup()["id"]
        legacy_first_db = (legacy_bdir / f"{legacy_first_raw}.sqlite3").read_bytes()
        legacy_first_key = (legacy_bdir / f"{legacy_first_raw}.secret.key").read_bytes()
        legacy_second_raw = backups.create_backup()["id"]
        (legacy_bdir / f"{legacy_first_raw}.sqlite3").write_bytes(legacy_first_db)
        (legacy_bdir / f"{legacy_first_raw}.sqlite3").chmod(0o600)
        (legacy_bdir / f"{legacy_first_raw}.secret.key").write_bytes(legacy_first_key)
        (legacy_bdir / f"{legacy_first_raw}.secret.key").chmod(0o600)
        legacy_older = _backdate_profile_snapshot(
            legacy_first_raw, now - timedelta(hours=70)
        )
        legacy_aged = _backdate_profile_snapshot(
            legacy_second_raw, now - timedelta(hours=60)
        )
        assert backups.recovery_hold_active() is False

    # Simulate a completely fresh identity registry (auth.sqlite3 wiped while auth backups remain):
    auth_live.unlink()
    Path(f"{auth_live}-wal").unlink(missing_ok=True)
    Path(f"{auth_live}-shm").unlink(missing_ok=True)
    profiles.initialize_auth()
    assert backups.auth_recovery_hold_active() is True
    fresh_admin = profiles.create_first_admin("fresh-admin", f"pw-{uuid.uuid4().hex}")
    rebound_reader_a = profiles.create_account("rebound-a", f"pw-{uuid.uuid4().hex}")
    del owner, extra_user

    # Scheduler cycle while ONLY auth.sqlite3 is in recovery hold (legacy DB unheld) must NOT prune legacy_older or legacy_aged!
    future_t1c = now + timedelta(hours=50)
    monkeypatch.setattr(backups, "_utc_now", lambda: future_t1c)
    asyncio.run(run_one_scheduler_cycle())
    with profile_scope("legacy"):
        assert {legacy_older, legacy_aged}.issubset(
            {item["id"] for item in backups.list_backups()}
        )
        assert (legacy_bdir / f"{legacy_older}.secret.key").is_file()
        assert (legacy_bdir / f"{legacy_aged}.secret.key").is_file()

    # Manual/admin create_auth_backup() while held preserves hold and retains all prior auth snapshots!
    manual_auth = backups.create_auth_backup()["id"]
    expected_auth_ids = {second_auth_old, synthetic_older_auth, manual_auth}
    assert backups.auth_recovery_hold_active() is True
    assert {item["id"] for item in backups.identity_backup_status()["backups"]} == expected_auth_ids

    # Releasing a hold on a missing or 0-byte uninitialized profile DB fails cleanly via CLI
    # parser.error (exit 2) without writing a WAL header to the 0-byte file, and _prune_backups()
    # fails closed when the live DB is missing while surviving snapshots exist.
    with profile_scope(rebound_reader_a["profile_id"]):
        uninit_db = profile_database_path()
        assert not uninit_db.exists()
    with pytest.raises(SystemExit) as missing_db_release:
        auth_admin.main(["release-hold", rebound_reader_a["profile_id"], "--confirm"])
    assert missing_db_release.value.code == 2
    assert "not initialized" in capsys.readouterr().err
    with profile_scope(rebound_reader_a["profile_id"]):
        uninit_db.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        uninit_db.write_bytes(b"")
    with pytest.raises(SystemExit) as zero_byte_release:
        auth_admin.main(["release-hold", rebound_reader_a["profile_id"], "--confirm"])
    assert zero_byte_release.value.code == 2
    assert "not initialized" in capsys.readouterr().err
    assert uninit_db.stat().st_size == 0
    with profile_scope(rebound_reader_a["profile_id"]):
        uninit_db.unlink(missing_ok=True)

    # --- 3. Confirmed manual backup validation ---
    # Wipe legacy DB to arm fresh-DB hold over surviving snapshots and test confirmed manual backup.
    with profile_scope("legacy"):
        pre_wipe_legacy_ids = {item["id"] for item in backups.list_backups()}
        assert {legacy_older, legacy_aged}.issubset(pre_wipe_legacy_ids)
        legacy_live = profile_database_path()
        legacy_live.unlink()
        Path(f"{legacy_live}-wal").unlink(missing_ok=True)
        Path(f"{legacy_live}-shm").unlink(missing_ok=True)
        (tmp_path / "secret.key").unlink(missing_ok=True)
        initialize(seed_demo=False)
        assert backups.recovery_hold_active() is True

    fresh_session, _ = profiles.create_session(fresh_admin["id"])
    client = TestClient(app)
    headers = {"x-bookward-session": fresh_session}
    assert client.post("/api/backups/create", json={}, headers=headers).status_code == 409
    manual_resp = client.post(
        "/api/backups/create",
        json={"confirm_recovery_hold": True},
        headers=headers,
    )
    assert manual_resp.status_code == 200
    manual_legacy_id = manual_resp.json()["backup"]["id"]
    expected_legacy_ids = pre_wipe_legacy_ids | {manual_legacy_id}
    assert manual_resp.json()["status"]["recovery_hold"] is True
    assert {item["id"] for item in manual_resp.json()["status"]["backups"]} == expected_legacy_ids

    # Advance clock +60h and run scheduler cycles: EVERY snapshot + sidecar across
    # reader_a, reader_b, reader_c, legacy, and auth-registry MUST still be retained!
    future_t2 = now + timedelta(hours=60)
    monkeypatch.setattr(backups, "_utc_now", lambda: future_t2)
    asyncio.run(run_one_scheduler_cycle())

    with profile_scope(reader_a["profile_id"]):
        assert backups.recovery_hold_active() is True
        assert {item["id"] for item in backups.list_backups()} == fenced_ids_a
        for sid in fenced_ids_a:
            assert (bdir_a / f"{sid}.secret.key").is_file()
    with profile_scope(reader_b["profile_id"]):
        assert backups.recovery_hold_active() is True
        assert {item["id"] for item in backups.list_backups()} == set(snaps_b)
        for sid in snaps_b:
            assert (bdir_b / f"{sid}.secret.key").is_file()
    with profile_scope(reader_c["profile_id"]):
        assert backups.recovery_hold_active() is True
        assert {item["id"] for item in backups.list_backups()} == set(snaps_c)
        for sid in snaps_c:
            assert (bdir_c / f"{sid}.secret.key").is_file()
    with profile_scope("legacy"):
        assert backups.recovery_hold_active() is True
        assert {item["id"] for item in backups.list_backups()} == expected_legacy_ids
        for sid in expected_legacy_ids:
            assert (legacy_bdir / f"{sid}.secret.key").is_file()
    assert backups.auth_recovery_hold_active() is True
    assert {item["id"] for item in backups.identity_backup_status()["backups"]} == expected_auth_ids

    # Releasing legacy and auth permits legacy pruning. Unattached recovery journals still protect registry snapshots.
    auth_admin.main(["release-hold", "legacy", "--confirm"])
    auth_admin.main(["release-hold", "auth", "--confirm"])
    capsys.readouterr()

    future_t3 = now + timedelta(hours=90)
    monkeypatch.setattr(backups, "_utc_now", lambda: future_t3)
    asyncio.run(run_one_scheduler_cycle())

    with profile_scope("legacy"):
        kept_legacy = backups.list_backups()
        assert len(kept_legacy) == 1
        assert (legacy_bdir / f"{kept_legacy[0]['id']}.secret.key").is_file()
        assert not (legacy_bdir / f"{legacy_aged}.sqlite3").exists()
        assert not (legacy_bdir / f"{legacy_aged}.secret.key").exists()
    kept_auth = backups.identity_backup_status()["backups"]
    kept_auth_ids = {item["id"] for item in kept_auth}
    assert expected_auth_ids < kept_auth_ids
    assert len(kept_auth_ids) == len(expected_auth_ids) + 1

def test_validate_snapshot_rejects_post_39_migration_versions(database, tmp_path):
    import shutil
    import sqlite3

    from afterword_engine.database import MIGRATIONS

    latest_version = MIGRATIONS[-1][0]
    snap = backups.create_backup()
    source_snap = backups.backup_directory() / f"{snap['id']}.sqlite3"
    assert backups._validate_snapshot(source_snap) == latest_version

    for unmerged_version in (latest_version + 1, 387):
        unknown_branch_snap = tmp_path / f"future-migration-{unmerged_version}.sqlite3"
        shutil.copy2(source_snap, unknown_branch_snap)
        with sqlite3.connect(unknown_branch_snap) as con:
            con.execute("INSERT INTO schema_migrations(version) VALUES(?)", (unmerged_version,))
            con.commit()

        with pytest.raises(backups.BackupError, match="newer Bookward version"):
            backups._validate_snapshot(unknown_branch_snap)


def test_restore_backup_and_interrupted_recovery_clear_and_fence_llm_rerank_cache(
    database, monkeypatch
):
    from afterword_engine import llm_reranker
    from afterword_engine.database import recorded_restore_epoch
    from afterword_engine.tenancy import profile_database_path

    monkeypatch.setattr(settings, "llm_rerank_mode", "")
    llm_reranker.clear_llm_rerank_state(clear_all=True)
    try:
        live_path = profile_database_path()
        snap = backups.create_backup()

        reads = [{"id": 1, "title": "Seed Read", "author": "Author", "rating": 5.0}]
        candidates = [
            {"id": 11, "title": "Alpha", "author": "A", "score": 90.0, "explanation": []},
            {"id": 12, "title": "Beta", "author": "B", "score": 89.5, "explanation": []},
        ]
        messages, _payload, _evidence = llm_reranker._build_rerank_prompt_data(
            reads,
            candidates,
            interaction_events=None,
            top_k=24,
            max_delta=1.2,
        )
        scope = llm_reranker._profile_cache_scope(database_path=live_path)
        epoch_0 = recorded_restore_epoch(live_path)
        key_before = llm_reranker._build_cache_key(
            profile_scope=scope,
            url="https://api.openai.com/v1/chat/completions",
            model="gpt-4o-mini",
            top_k=24,
            max_delta=1.2,
            messages=messages,
            candidates=candidates,
            reads=reads,
            interaction_events=None,
            database_path=live_path,
            restore_epoch=epoch_0,
        )
        assert llm_reranker._cache_put(
            scope,
            key_before,
            "adjustments",
            [{"id": 12, "delta": 1.0, "reason": "Cached before restore"}],
            db_path=live_path,
            expected_restore_epoch=epoch_0,
        )
        cached_before = llm_reranker.try_cached_rerank(
            reads,
            candidates,
            api_url="https://api.openai.com/v1/chat/completions",
            api_key="sk-test",
            model="gpt-4o-mini",
            top_k=24,
            max_delta=1.2,
            database_path=live_path,
        )
        assert cached_before is not None
        hit_before, diag_before = cached_before
        assert diag_before["applied"] is True and diag_before["cached"] is True
        assert [item["id"] for item in hit_before] == [12, 11]

        # 1. Normal restore_backup clears active cache and advances restore_epoch so key_before cannot replay
        backups.restore_backup(snap["id"])
        epoch_1 = recorded_restore_epoch(live_path)
        assert epoch_1 > epoch_0
        cached_after = llm_reranker.try_cached_rerank(
            reads,
            candidates,
            api_url="https://api.openai.com/v1/chat/completions",
            api_key="sk-test",
            model="gpt-4o-mini",
            top_k=24,
            max_delta=1.2,
            database_path=live_path,
        )
        assert cached_after is None

        # Attempting to late-commit a stale E0 response into _cache_put is rejected
        assert (
            llm_reranker._cache_put(
                scope,
                key_before,
                "adjustments",
                [{"id": 12, "delta": 1.0, "reason": "Late stale write"}],
                db_path=live_path,
                expected_restore_epoch=epoch_0,
            )
            is False
        )
        assert scope not in llm_reranker._RERANK_CACHE_BY_PROFILE

        # 2. Interrupted restore recovery also clears and fences warm cache entries at the same path
        key_epoch_1 = llm_reranker._build_cache_key(
            profile_scope=scope,
            url="https://api.openai.com/v1/chat/completions",
            model="gpt-4o-mini",
            top_k=24,
            max_delta=1.2,
            messages=messages,
            candidates=candidates,
            reads=reads,
            interaction_events=None,
            database_path=live_path,
            restore_epoch=epoch_1,
        )
        assert llm_reranker._cache_put(
            scope,
            key_epoch_1,
            "adjustments",
            [{"id": 12, "delta": 1.0, "reason": "Cached at epoch 1"}],
            db_path=live_path,
            expected_restore_epoch=epoch_1,
        )
        assert scope in llm_reranker._RERANK_CACHE_BY_PROFILE

        bdir = backups.backup_directory()
        snap_path = bdir / f"{snap['id']}.sqlite3"
        backups._write_restore_journal(snap_path, snap_path)
        assert backups.recover_interrupted_restore() is True
        assert recorded_restore_epoch(live_path) > epoch_1
        assert scope not in llm_reranker._RERANK_CACHE_BY_PROFILE
    finally:
        llm_reranker.clear_llm_rerank_state(clear_all=True)


def test_profile_holds_pause_auth_pruning_across_manual_scrub_retry_and_fail_closed(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.setattr(settings, "backup_interval_hours", 24)
    monkeypatch.setattr(settings, "backup_retention_count", 1)
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)

    now = datetime.now(UTC)
    profiles.initialize_auth()
    admin = profiles.create_first_admin("admin-owner", f"cred-{uuid.uuid4().hex}")
    held_reader = profiles.create_account(
        "held-reader", f"cred-{uuid.uuid4().hex}", "Held Reader"
    )
    doomed_reader = profiles.create_account(
        "doomed-reader", f"cred-{uuid.uuid4().hex}", "Doomed Reader"
    )
    retry_reader = profiles.create_account(
        "retry-reader", f"cred-{uuid.uuid4().hex}", "Retry Reader"
    )
    unattached_account = profiles.create_account(
        "unattached-seed", f"cred-{uuid.uuid4().hex}", "Unattached Seed"
    )

    for pid in (
        "legacy",
        held_reader["profile_id"],
        doomed_reader["profile_id"],
        retry_reader["profile_id"],
        unattached_account["profile_id"],
    ):
        with profile_scope(pid):
            initialize(seed_demo=False)

    # Convert unattached_account's profile into an unattached profile on disk (without tombstoning).
    unattached_pid = unattached_account["profile_id"]
    with profiles.auth_connect() as con:
        con.execute("DELETE FROM accounts WHERE id=?", (unattached_account["id"],))
        con.execute("DELETE FROM profiles WHERE id=?", (unattached_pid,))
        con.commit()

    # Arm a recovery hold on held_reader first.
    with profile_scope(held_reader["profile_id"]):
        with transaction() as con:
            con.execute(
                "INSERT OR REPLACE INTO settings(key,value,secret) VALUES(?,?,0)",
                (backups.RECOVERY_HOLD_KEY, now.isoformat()),
            )

    snap_initial = _backdate_auth_snapshot(
        backups.create_auth_backup()["id"], now - timedelta(hours=50)
    )
    expected_ids = {snap_initial}

    # Scheduled auth backup runs despite attached profile hold and keeps snap_initial.
    snap_sched = backups._run_scheduled_auth_backup()
    assert snap_sched is not None
    snap_sched_aged = _backdate_auth_snapshot(
        snap_sched["id"], now - timedelta(hours=26)
    )
    expected_ids.add(snap_sched_aged)
    assert {item["id"] for item in backups.identity_backup_status()["backups"]} == expected_ids

    # Manual POST /admin/auth-backups/create creates a snapshot without pruning older ones.
    admin_session, _ = profiles.create_session(admin["id"])
    client = TestClient(app, headers={"x-bookward-session": admin_session})
    manual_resp = client.post("/admin/auth-backups/create")
    assert manual_resp.status_code == 200
    manual_payload = manual_resp.json()
    expected_ids.add(manual_payload["backup"]["id"])
    assert manual_payload["status"]["recovery_hold"] is False
    assert manual_payload["status"]["retention_paused"] is True
    assert {item["id"] for item in manual_payload["status"]["backups"]} == expected_ids

    # Account deletion scrubs doomed_reader from all retained snapshots and creates a new snapshot without pruning.
    profiles.delete_account(doomed_reader["id"], actor_account_id=admin["id"])
    post_delete_ids = {item["id"] for item in backups.identity_backup_status()["backups"]}
    assert expected_ids < post_delete_ids
    assert len(post_delete_ids) == len(expected_ids) + 1
    expected_ids = post_delete_ids
    for auth_id in expected_ids:
        with sqlite3.connect(
            backups.auth_backup_directory() / f"{auth_id}.sqlite3"
        ) as con:
            assert (
                con.execute(
                    "SELECT 1 FROM accounts WHERE id=?", (doomed_reader["id"],)
                ).fetchone()
                is None
            )

    # Switch from attached hold to unattached profile hold and test retry_pending_auth_backup_scrubs + /admin/accounts.
    from afterword_engine import auth_admin

    auth_admin.main(["release-hold", held_reader["profile_id"], "--confirm"])
    with profile_scope(unattached_pid):
        with transaction() as con:
            con.execute(
                "INSERT OR REPLACE INTO settings(key,value,secret) VALUES(?,?,0)",
                (backups.RECOVERY_HOLD_KEY, now.isoformat()),
            )

    listing = client.get("/admin/accounts")
    assert listing.status_code == 200
    listing_json = listing.json()
    accounts_by_id = {item["id"]: item for item in listing_json["accounts"]}
    assert accounts_by_id[admin["id"]]["has_recovery_hold"] is False
    assert accounts_by_id[held_reader["id"]]["has_recovery_hold"] is False
    assert [item["profile_id"] for item in listing_json["unattached_held_profiles"]] == [
        unattached_pid
    ]
    assert listing_json["unattached_held_profiles"][0]["has_recovery_hold"] is True

    # Simulate pending scrub replayed via retry_pending_auth_backup_scrubs while unattached hold is active.
    backups.record_pending_auth_backup_scrub(
        retry_reader["id"], retry_reader["profile_id"], "retry-reader"
    )
    with profiles.auth_connect() as con:
        con.execute("DELETE FROM accounts WHERE id=?", (retry_reader["id"],))
        con.commit()
    retried = backups.retry_pending_auth_backup_scrubs(create_snapshot=True)
    assert retried == 1
    post_retry_ids = {item["id"] for item in backups.identity_backup_status()["backups"]}
    assert expected_ids < post_retry_ids
    expected_ids = post_retry_ids

    # When auth_recovery_hold_active is true, scheduled auth backup skips creation and both flags are True;
    # backup_status on an unheld profile also reports retention_paused: True.
    with profiles.auth_connect() as con:
        con.execute(
            "INSERT OR REPLACE INTO auth_meta(key,value) VALUES(?,?)",
            (backups.AUTH_BACKUP_HOLD_KEY, now.isoformat()),
        )
        con.commit()
    monkeypatch.setattr(backups, "_utc_now", lambda: now + timedelta(hours=30))
    assert backups._run_scheduled_auth_backup() is None
    held_auth_status = backups.identity_backup_status()
    assert held_auth_status["recovery_hold"] is True
    assert held_auth_status["retention_paused"] is True
    with profile_scope("legacy"):
        legacy_status = backups.backup_status()
        assert legacy_status["recovery_hold"] is False
        assert legacy_status["retention_paused"] is True

    # Release both holds, then corrupt held_reader DB so hold state is unreadable -> pruning fails closed!
    auth_admin.main(["release-hold", "auth", "--confirm"])
    auth_admin.main(["release-hold", unattached_pid, "--confirm"])
    with profile_scope("legacy"):
        assert backups.backup_status()["retention_paused"] is False
    assert backups.identity_backup_status()["retention_paused"] is False

    with profile_scope(held_reader["profile_id"]):
        corrupt_path = profile_database_path()
    corrupt_path.write_bytes(b"corrupt-sqlite-header-bytes")
    assert backups.identity_backup_status()["recovery_hold"] is False
    assert backups.identity_backup_status()["retention_paused"] is True
    after_corrupt_manual = backups.create_auth_backup()["id"]
    expected_ids.add(after_corrupt_manual)
    assert {item["id"] for item in backups.identity_backup_status()["backups"]} == expected_ids


def test_auth_admin_release_hold_enforces_cross_process_restore_locks(
    tmp_path: Path, monkeypatch
):
    import os
    import subprocess
    import sys

    db_path = tmp_path / "data" / "afterword.db"
    backup_dir = tmp_path / "backups"
    monkeypatch.setattr(settings, "db", str(db_path))
    monkeypatch.setattr(settings, "backup_dir", str(backup_dir))
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)

    now_iso = datetime.now(UTC).isoformat()
    profiles.initialize_auth()
    profiles.create_first_admin("lock-admin", f"cred-{uuid.uuid4().hex}")
    reader = profiles.create_account("lock-reader", f"cred-{uuid.uuid4().hex}")

    for pid in ("legacy", reader["profile_id"]):
        with profile_scope(pid):
            initialize(seed_demo=False)
            with transaction() as con:
                con.execute(
                    "INSERT OR REPLACE INTO settings(key,value,secret) VALUES(?,?,0)",
                    (backups.RECOVERY_HOLD_KEY, now_iso),
                )
    with profiles.auth_connect() as con:
        con.execute(
            "INSERT OR REPLACE INTO auth_meta(key,value) VALUES(?,?)",
            (backups.AUTH_BACKUP_HOLD_KEY, now_iso),
        )
        con.commit()

    env = {k: v for k, v in os.environ.items() if k != "AFTERWORD_SECRET_KEY"}
    env["AFTERWORD_DB"] = str(db_path)
    env["AFTERWORD_BACKUP_DIR"] = str(backup_dir)

    locker_code = (
        "import fcntl, os, pathlib, sys\n"
        "p = pathlib.Path(sys.argv[1])\n"
        "p.parent.mkdir(parents=True, exist_ok=True, mode=0o700)\n"
        "fd = os.open(p, os.O_RDWR | os.O_CREAT, 0o600)\n"
        "fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)\n"
        "sys.stdout.write('LOCKED\\n')\n"
        "sys.stdout.flush()\n"
        "sys.stdin.readline()\n"
    )

    def _hold_exclusive_lock(lock_file: Path):
        proc = subprocess.Popen(
            [sys.executable, "-c", locker_code, str(lock_file)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        assert proc.stdout is not None
        assert proc.stdout.readline().strip() == "LOCKED"
        return proc

    def _stop_locker(proc: subprocess.Popen[str]) -> None:
        try:
            if proc.stdin is not None:
                proc.stdin.write("\n")
                proc.stdin.flush()
        finally:
            proc.wait(timeout=5)

    # 1) Exclusive auth_restore_lock blocks both profile and auth release-hold CLI invocations.
    auth_lock_proc = _hold_exclusive_lock(backups.auth_restore_lock_path())
    try:
        for target in (reader["profile_id"], "auth"):
            res = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "afterword_engine.auth_admin",
                    "release-hold",
                    target,
                    "--confirm",
                ],
                env=env,
                capture_output=True,
                text=True,
            )
            assert res.returncode != 0
            assert "offline identity-registry restore" in res.stderr.lower()
    finally:
        _stop_locker(auth_lock_proc)

    with profile_scope(reader["profile_id"]):
        assert backups.recovery_hold_active() is True
    assert backups.auth_recovery_hold_active() is True

    # 2) Exclusive profile_restore_lock blocks profile and auth release-hold CLI invocations.
    with profile_scope(reader["profile_id"]):
        reader_lock_path = backups.profile_restore_lock_path()
    prof_lock_proc = _hold_exclusive_lock(reader_lock_path)
    try:
        res = subprocess.run(
            [
                sys.executable,
                "-m",
                "afterword_engine.auth_admin",
                "release-hold",
                reader["profile_id"],
                "--confirm",
            ],
            env=env,
            capture_output=True,
            text=True,
        )
        assert res.returncode != 0
        assert "restore or journal recovery" in res.stderr.lower()
    finally:
        _stop_locker(prof_lock_proc)

    auth_prof_lock_proc = _hold_exclusive_lock(
        backups.profile_restore_lock_path(profiles.auth_path())
    )
    try:
        res_auth = subprocess.run(
            [
                sys.executable,
                "-m",
                "afterword_engine.auth_admin",
                "release-hold",
                "auth",
                "--confirm",
            ],
            env=env,
            capture_output=True,
            text=True,
        )
        assert res_auth.returncode != 0
        assert "restore or journal recovery" in res_auth.stderr.lower()
    finally:
        _stop_locker(auth_prof_lock_proc)

    with profile_scope(reader["profile_id"]):
        assert backups.recovery_hold_active() is True
    assert backups.auth_recovery_hold_active() is True

    # 3) Once locks are released, CLI release-hold succeeds cleanly.
    ok_prof = subprocess.run(
        [
            sys.executable,
            "-m",
            "afterword_engine.auth_admin",
            "release-hold",
            reader["profile_id"],
            "--confirm",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert f"Released recovery hold for profile {reader['profile_id']}." in ok_prof.stdout
    ok_auth = subprocess.run(
        [
            sys.executable,
            "-m",
            "afterword_engine.auth_admin",
            "release-hold",
            "auth",
            "--confirm",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "Released recovery hold for auth-registry." in ok_auth.stdout
    with profile_scope(reader["profile_id"]):
        assert backups.recovery_hold_active() is False
    assert backups.auth_recovery_hold_active() is False


def test_identity_backup_status_tie_breaks_identical_second_and_mtime_ns(
    tmp_path: Path, monkeypatch
):
    import os

    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)
    profiles.initialize_auth()
    profiles.create_first_admin("tie-admin", f"cred-{uuid.uuid4().hex}")

    first = backups.create_auth_backup()
    second = backups.create_auth_backup()
    auth_dir = backups.auth_backup_directory()
    shared_stamp = "20261206T091100Z"
    id_a = f"bookward-auth-{shared_stamp}-aaaa1111"
    id_b = f"bookward-auth-{shared_stamp}-bbbb2222"
    path_a = auth_dir / f"{id_a}.sqlite3"
    path_b = auth_dir / f"{id_b}.sqlite3"
    (auth_dir / f"{first['id']}.sqlite3").rename(path_a)
    (auth_dir / f"{second['id']}.sqlite3").rename(path_b)

    # Higher mtime_ns wins within the same 1-second timestamp.
    os.utime(path_a, ns=(1_800_000_000_000_000_100, 1_800_000_000_000_000_100))
    os.utime(path_b, ns=(1_800_000_000_000_000_200, 1_800_000_000_000_000_200))
    assert [item["id"] for item in backups.identity_backup_status()["backups"]] == [
        id_b,
        id_a,
    ]
    os.utime(path_a, ns=(1_800_000_000_000_000_300, 1_800_000_000_000_000_300))
    assert [item["id"] for item in backups.identity_backup_status()["backups"]] == [
        id_a,
        id_b,
    ]

    # Identical second and identical mtime_ns tie-breaks deterministically by ID.
    os.utime(path_a, ns=(1_800_000_000_000_000_300, 1_800_000_000_000_000_300))
    os.utime(path_b, ns=(1_800_000_000_000_000_300, 1_800_000_000_000_000_300))
    assert [item["id"] for item in backups.identity_backup_status()["backups"]] == [
        id_b,
        id_a,
    ]

@pytest.mark.parametrize(
    "chmod_errno",
    [1, 13, 95, 30],  # EPERM, EACCES, ENOTSUP/EOPNOTSUPP, EROFS
)
def test_host_owned_backup_mount_tolerates_chmod_errors_across_endpoints(
    database, monkeypatch, caplog, chmod_errno
):
    import os
    from afterword_engine import file_permissions

    mount_dir = database / f"host-backups-{chmod_errno}"
    mount_dir.mkdir(mode=0o775)
    monkeypatch.setattr(settings, "backup_dir", str(mount_dir))

    headers = authenticated_headers()
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,source) VALUES(?,?,?)",
            ("Mounted snapshot book", "Author", "test"),
        )
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES(?,?,1)",
            ("mounted_integration_token", seal("tok")),
        )

    file_permissions.clear_chmod_warning_cache()

    real_os_chmod = os.chmod
    real_path_chmod = Path.chmod
    real_fchmod = getattr(os, "fchmod", None)
    mount_resolved = mount_dir.resolve(strict=False)
    dir_chmod_attempts = 0

    def _is_under_mount(target: Path) -> bool:
        resolved = target.resolve(strict=False)
        return resolved == mount_resolved or mount_resolved in resolved.parents

    def fake_os_chmod(path, mode, *args, **kwargs):
        nonlocal dir_chmod_attempts
        if isinstance(path, int):
            raise PermissionError(chmod_errno, "chmod rejected on mounted fd")
        candidate = Path(os.fsdecode(path))
        if _is_under_mount(candidate):
            if candidate.resolve(strict=False) == mount_resolved:
                dir_chmod_attempts += 1
            raise PermissionError(chmod_errno, "chmod rejected on host-owned mount")
        return real_os_chmod(path, mode, *args, **kwargs)

    def fake_path_chmod(self: Path, mode: int, *, follow_symlinks: bool = True):
        nonlocal dir_chmod_attempts
        if _is_under_mount(self):
            if self.resolve(strict=False) == mount_resolved:
                dir_chmod_attempts += 1
            raise PermissionError(chmod_errno, "chmod rejected on host-owned mount")
        return real_path_chmod(self, mode, follow_symlinks=follow_symlinks)

    monkeypatch.setattr(os, "chmod", fake_os_chmod)
    monkeypatch.setattr(Path, "chmod", fake_path_chmod)
    if real_fchmod is not None:

        def fake_fchmod(fd: int, mode: int):
            fd_target = Path(f"/proc/self/fd/{fd}")
            if fd_target.exists() and _is_under_mount(fd_target):
                raise PermissionError(chmod_errno, "fchmod rejected on host-owned mount")
            return real_fchmod(fd, mode)

        monkeypatch.setattr(os, "fchmod", fake_fchmod)

    caplog.set_level(logging.WARNING)
    client = TestClient(app, headers=headers)

    created_resp = client.post("/api/backups/create")
    assert created_resp.status_code == 200, created_resp.text
    created_payload = created_resp.json()
    backup_id = created_payload["backup"]["id"]
    assert created_payload["status"]["last_error"] is None

    list_resp_1 = client.get("/api/backups")
    list_resp_2 = client.get("/api/backups")
    assert list_resp_1.status_code == 200
    assert list_resp_2.status_code == 200
    assert list_resp_1.json()["last_error"] is None
    assert [b["id"] for b in list_resp_1.json()["backups"]] == [backup_id]
    assert dir_chmod_attempts >= 3

    mount_inode = os.lstat(mount_dir)
    dir_warnings = [
        rec
        for rec in caplog.records
        if "Could not restrict permissions on backup directory" in rec.getMessage()
    ]
    assert len(dir_warnings) == 1
    assert mount_inode.st_ino > 0

    with transaction() as con:
        con.execute("DELETE FROM reads WHERE title='Mounted snapshot book'")

    restore_resp = client.post(f"/api/backups/{backup_id}/restore")
    assert restore_resp.status_code == 200, restore_resp.text
    assert restore_resp.json()["status"]["last_error"] is None
    assert (
        row("SELECT title FROM reads WHERE title='Mounted snapshot book'")["title"]
        == "Mounted snapshot book"
    )
    assert private_setting("mounted_integration_token") == "tok"

    auth_resp = client.post("/admin/auth-backups/create")
    assert auth_resp.status_code == 200, auth_resp.text
    assert auth_resp.json()["status"]["last_error"] is None
    assert len(auth_resp.json()["status"]["backups"]) == 1


def test_backup_directory_rejects_symlinks_and_inaccessible_paths_without_path_leaks(
    database, monkeypatch
):
    import errno
    import os

    real_target = database / "real-target"
    real_target.mkdir(mode=0o700)
    symlink_dir = database / "symlink-backups"
    symlink_dir.symlink_to(real_target)
    monkeypatch.setattr(settings, "backup_dir", str(symlink_dir))

    with pytest.raises(backups.BackupError) as sym_exc:
        backups._ensure_private_directory(symlink_dir)
    assert str(symlink_dir) not in str(sym_exc.value)
    assert str(real_target) not in str(sym_exc.value)

    if os.geteuid() != 0:
        readonly_dir = database / "readonly-backups"
        readonly_dir.mkdir(mode=0o500)
        readonly_resolved = readonly_dir.resolve(strict=False)
        monkeypatch.setattr(settings, "backup_dir", str(readonly_dir))
        headers = authenticated_headers()
        real_os_chmod = os.chmod
        real_path_chmod = Path.chmod

        def deny_readonly_chmod(path, mode, *args, **kwargs):
            if not isinstance(path, int) and Path(os.fsdecode(path)).resolve(strict=False) == readonly_resolved:
                raise PermissionError(errno.EPERM, "Operation not permitted")
            return real_os_chmod(path, mode, *args, **kwargs)

        def deny_readonly_path_chmod(self: Path, mode: int, *, follow_symlinks: bool = True):
            if self.resolve(strict=False) == readonly_resolved:
                raise PermissionError(errno.EPERM, "Operation not permitted")
            return real_path_chmod(self, mode, follow_symlinks=follow_symlinks)

        monkeypatch.setattr(os, "chmod", deny_readonly_chmod)
        monkeypatch.setattr(Path, "chmod", deny_readonly_path_chmod)
        client = TestClient(app, headers=headers)
        try:
            resp = client.post("/api/backups/create")
            assert resp.status_code == 400
            detail = resp.json()["detail"]
            assert detail == backups.BACKUP_DIRECTORY_WRITE_ERROR
            assert str(readonly_dir) not in detail
            assert "Errno" not in detail
        finally:
            real_os_chmod(readonly_dir, 0o700)


def test_database_and_wal_chmod_eperm_succeeds_and_deduplicates_per_inode(
    database, monkeypatch, caplog
):
    import errno
    import os

    headers = authenticated_headers()
    wal_conn = sqlite3.connect(settings.db)
    wal_conn.execute("PRAGMA journal_mode=WAL")
    wal_conn.execute(
        "INSERT INTO reads(title,author,source) VALUES(?,?,?)",
        ("WAL active row", "Author", "test"),
    )
    wal_conn.commit()
    db_file = Path(settings.db).resolve()
    wal_file = Path(f"{settings.db}-wal").resolve()
    assert wal_file.exists()

    from afterword_engine import file_permissions

    file_permissions.clear_chmod_warning_cache()
    real_path_chmod = Path.chmod
    chmod_calls = {db_file: 0, wal_file: 0}

    def fake_path_chmod(self: Path, mode: int, *, follow_symlinks: bool = True):
        resolved = self.resolve(strict=False)
        if resolved in chmod_calls:
            chmod_calls[resolved] += 1
            raise PermissionError(errno.EPERM, "Operation not permitted")
        return real_path_chmod(self, mode, follow_symlinks=follow_symlinks)

    monkeypatch.setattr(Path, "chmod", fake_path_chmod)
    caplog.set_level(logging.WARNING)
    try:
        con = connect()
        con.close()

        client = TestClient(app, headers=headers)
        overview_resp = client.get("/api/overview")
        assert overview_resp.status_code == 200, overview_resp.text

        retention_off = client.post("/api/backups/retention", json={"enabled": False})
        assert retention_off.status_code == 200, retention_off.text
        assert retention_off.json()["retention_enabled"] is False

        retention_on = client.post("/api/backups/retention", json={"enabled": True})
        assert retention_on.status_code == 200, retention_on.text
        assert retention_on.json()["retention_enabled"] is True

        # Every connection and transaction must still attempt chmod(0o600) without caching.
        assert chmod_calls[db_file] >= 4
        assert chmod_calls[wal_file] >= 4

        db_warnings = [
            rec
            for rec in caplog.records
            if f"Could not restrict permissions on existing database file {db_file}:"
            in rec.getMessage()
        ]
        wal_warnings = [
            rec
            for rec in caplog.records
            if f"Could not restrict permissions on existing database file {wal_file}:"
            in rec.getMessage()
        ]
        assert len(db_warnings) == 1
        assert len(wal_warnings) == 1
    finally:
        wal_conn.close()

    # Symlinked sidecars must still raise PermissionError rather than being tolerated.
    shm_target = database / "outside-shm"
    shm_target.write_bytes(b"x")
    shm_link = Path(f"{settings.db}-shm")
    shm_link.unlink(missing_ok=True)
    shm_link.symlink_to(shm_target)
    try:
        with pytest.raises(PermissionError):
            db_module._restrict_database_files()
    finally:
        shm_link.unlink(missing_ok=True)
        if os.geteuid() != 0:
            unreadable = database / "unreadable.db"
            unreadable.write_bytes(b"sqlite")
            chmod_calls[unreadable.resolve()] = 0
            os.chmod(unreadable, 0o000)
            monkeypatch.setattr(settings, "db", str(unreadable))
            try:
                with pytest.raises(PermissionError):
                    db_module._restrict_database_files()
            finally:
                os.chmod(unreadable, 0o600)


def test_finally_teardown_isolates_restrict_database_files_errors(
    database, monkeypatch, caplog
):
    import errno

    headers = authenticated_headers()
    real_restrict = db_module._restrict_database_files
    fail_next_teardown = False

    def flaky_restrict() -> None:
        nonlocal fail_next_teardown
        if fail_next_teardown:
            fail_next_teardown = False
            raise OSError(errno.EIO, "unexpected teardown io error")
        real_restrict()

    monkeypatch.setattr(db_module, "_restrict_database_files", flaky_restrict)
    monkeypatch.setattr(backups, "_restrict_database_files", flaky_restrict)
    caplog.set_level(logging.WARNING)

    orig_connect = db_module.connect

    def connect_then_arm_teardown_failure(*args, **kwargs):
        nonlocal fail_next_teardown
        con = orig_connect(*args, **kwargs)
        fail_next_teardown = True
        return con

    monkeypatch.setattr(db_module, "connect", connect_then_arm_teardown_failure)

    client = TestClient(app, headers=headers)
    resp = client.post("/api/backups/retention", json={"enabled": False})
    assert resp.status_code == 200, resp.text
    assert resp.json()["retention_enabled"] is False

    monkeypatch.setattr(db_module, "connect", orig_connect)
    monkeypatch.setattr(db_module, "_restrict_database_files", real_restrict)
    fail_next_teardown = True
    backups._checkpoint_wal_unlocked(Path(settings.db))

    fail_next_teardown = True
    compacted = backups.compact_database()
    assert compacted["auto_vacuum_mode"] == "incremental"
    assert any(
        "Could not restrict database file permissions after" in rec.getMessage()
        for rec in caplog.records
    )


def test_unreadable_backup_directory_under_recovery_hold_sets_sanitized_last_error(
    database, monkeypatch
):
    import errno
    import os

    if os.geteuid() == 0:
        pytest.skip("chmod 0000 read denial requires non-root UID")

    mount_dir = database / "private-mounted-backups"
    mount_dir.mkdir(mode=0o700)
    mount_resolved = mount_dir.resolve(strict=False)
    monkeypatch.setattr(settings, "backup_dir", str(mount_dir))

    headers = authenticated_headers()
    reader = profiles.create_account("hold-reader", f"cred-{uuid.uuid4().hex}")
    profiles.update_password(reader["id"], f"cred-{uuid.uuid4().hex}")
    reader_session, _ = profiles.create_session(reader["id"])
    reader_headers = {"x-bookward-session": reader_session}

    snap = backups.create_backup()
    with transaction() as con:
        con.execute(
            "INSERT OR REPLACE INTO settings(key,value,secret) VALUES(?,?,0)",
            (backups.RECOVERY_HOLD_KEY, "2026-11-21T20:00:00+00:00"),
        )

    real_os_chmod = os.chmod
    real_path_chmod = Path.chmod

    def deny_mount_chmod(path, mode, *args, **kwargs):
        if not isinstance(path, int) and Path(os.fsdecode(path)).resolve(strict=False) == mount_resolved:
            raise PermissionError(errno.EPERM, "Operation not permitted")
        return real_os_chmod(path, mode, *args, **kwargs)

    def deny_mount_path_chmod(self: Path, mode: int, *, follow_symlinks: bool = True):
        if self.resolve(strict=False) == mount_resolved:
            raise PermissionError(errno.EPERM, "Operation not permitted")
        return real_path_chmod(self, mode, follow_symlinks=follow_symlinks)

    real_os_chmod(mount_dir, 0o000)
    monkeypatch.setattr(os, "chmod", deny_mount_chmod)
    monkeypatch.setattr(Path, "chmod", deny_mount_path_chmod)
    try:
        client = TestClient(app)
        legacy_resp = client.get("/api/backups", headers=headers)
        assert legacy_resp.status_code == 200, legacy_resp.text
        legacy_body = legacy_resp.json()
        assert legacy_body["recovery_hold"] is True
        assert legacy_body["recovery_hold_at"] == "2026-11-21T20:00:00+00:00"
        assert legacy_body["backups"] == []
        assert legacy_body["last_error"] == backups.BACKUP_DIRECTORY_READ_ERROR
        assert str(mount_dir) not in legacy_resp.text
        assert "Permission denied" not in legacy_resp.text

        secondary_resp = client.get("/api/backups", headers=reader_headers)
        assert secondary_resp.status_code == 200, secondary_resp.text
        secondary_body = secondary_resp.json()
        assert secondary_body["backups"] == []
        assert secondary_body["last_error"] == backups.BACKUP_DIRECTORY_READ_ERROR
        assert str(mount_dir) not in secondary_resp.text
    finally:
        monkeypatch.setattr(os, "chmod", real_os_chmod)
        monkeypatch.setattr(Path, "chmod", real_path_chmod)
        real_os_chmod(mount_dir, 0o700)

    recovered_resp = TestClient(app, headers=headers).get("/api/backups")
    assert recovered_resp.status_code == 200
    recovered_body = recovered_resp.json()
    assert recovered_body["last_error"] is None
    assert [item["id"] for item in recovered_body["backups"]] == [snap["id"]]


@pytest.mark.parametrize(
    "err_code",
    [errno.EPERM, getattr(errno, "EOPNOTSUPP", errno.ENOTSUP)],
)
def test_restore_auth_backup_tolerates_host_mount_chmod_errors(
    tmp_path: Path, monkeypatch, err_code: int
):
    import os
    from afterword_engine import file_permissions

    file_permissions.clear_chmod_warning_cache()
    try:
        monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
        monkeypatch.setattr(settings, "backup_dir", str(tmp_path / "backups"))
        monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)
        profiles.initialize_auth()
        profiles.create_first_admin("owner", f"cred-{uuid.uuid4().hex}")
        snapshot = backups.create_auth_backup()
        later = profiles.create_account("later-user", f"cred-{uuid.uuid4().hex}")

        real_chmod = Path.chmod

        def fake_chmod(self: Path, mode: int, *, follow_symlinks: bool = True):
            if self.parent == tmp_path or tmp_path in self.parents:
                raise OSError(err_code, "chmod blocked on host mount")
            return real_chmod(self, mode, follow_symlinks=follow_symlinks)

        def fake_fchmod(fd: int, mode: int):
            raise OSError(err_code, "fchmod blocked on host mount")

        monkeypatch.setattr(Path, "chmod", fake_chmod)
        monkeypatch.setattr(os, "fchmod", fake_fchmod)

        restored = backups.restore_auth_backup(snapshot["id"])
        assert restored["restored"] is True
        assert profiles.account_by_id(later["id"]) is None
    finally:
        file_permissions.clear_chmod_warning_cache()


@pytest.mark.parametrize(
    "err_code",
    [errno.EPERM, getattr(errno, "EOPNOTSUPP", errno.ENOTSUP)],
)
def test_write_atomic_profile_key_file_tolerates_host_mount_chmod_and_deduplicates(
    tmp_path: Path, monkeypatch, caplog, err_code: int
):
    import os
    from afterword_engine import file_permissions

    file_permissions.clear_chmod_warning_cache()
    try:
        key_path = tmp_path / "secret.key"
        key_bytes = Fernet.generate_key()

        real_fchmod = os.fchmod
        real_chmod = Path.chmod

        def fake_fchmod(fd: int, mode: int):
            raise OSError(err_code, "fchmod blocked on host mount")

        def fake_chmod(self: Path, mode: int, *, follow_symlinks: bool = True):
            if self == key_path:
                raise OSError(err_code, "chmod blocked on host mount")
            return real_chmod(self, mode, follow_symlinks=follow_symlinks)

        monkeypatch.setattr(os, "fchmod", fake_fchmod)
        monkeypatch.setattr(Path, "chmod", fake_chmod)
        caplog.set_level(logging.WARNING, logger=backups.LOGGER.name)

        backups._write_atomic_profile_key_file(key_path, key_bytes)
        assert key_path.read_bytes() == key_bytes
        assert stat.S_IMODE(key_path.stat().st_mode) & (stat.S_IRWXG | stat.S_IRWXO) == 0
        # Both fchmod(tmp) and chmod(key_path) hit the exact same inode -> only 1 warning.
        key_warnings = [
            rec
            for rec in caplog.records
            if "Could not restrict permissions on" in rec.getMessage()
        ]
        assert len(key_warnings) == 1
        monkeypatch.setattr(os, "fchmod", real_fchmod)
    finally:
        file_permissions.clear_chmod_warning_cache()


@pytest.mark.parametrize("unsafe_mode", [0o640, 0o644, 0o604])
@pytest.mark.parametrize(
    "err_code",
    [errno.EPERM, getattr(errno, "EOPNOTSUPP", errno.ENOTSUP)],
)
def test_write_atomic_profile_key_file_rejects_unsafe_mode_when_chmod_denied(
    tmp_path: Path, monkeypatch, unsafe_mode: int, err_code: int
):
    import os
    from afterword_engine import file_permissions

    file_permissions.clear_chmod_warning_cache()
    try:
        key_bytes = Fernet.generate_key()
        real_fchmod = os.fchmod
        real_chmod = Path.chmod

        # 1. Temp file on a restricted mount with broader mode fails closed before writing/replacing.
        key_path_fd = tmp_path / "unsafe-fd.key"

        def broaden_and_deny_fchmod(fd: int, mode: int):
            real_fchmod(fd, unsafe_mode)
            raise OSError(err_code, "fchmod blocked on restricted mount")

        monkeypatch.setattr(os, "fchmod", broaden_and_deny_fchmod)
        with pytest.raises(backups.BackupError, match="group or other access"):
            backups._write_atomic_profile_key_file(key_path_fd, key_bytes)
        assert not key_path_fd.exists()
        assert not list(tmp_path.glob(".bookward-key-journal-restore-*.tmp"))
        monkeypatch.setattr(os, "fchmod", real_fchmod)

        # 2. Resulting key file after replace with broader mode fails closed when chmod is denied.
        key_path_post = tmp_path / "unsafe-post.key"

        def broaden_and_deny_chmod(self: Path, mode: int, *, follow_symlinks: bool = True):
            if self == key_path_post:
                real_chmod(self, unsafe_mode, follow_symlinks=follow_symlinks)
                raise OSError(err_code, "chmod blocked on restricted mount")
            return real_chmod(self, mode, follow_symlinks=follow_symlinks)

        monkeypatch.setattr(Path, "chmod", broaden_and_deny_chmod)
        with pytest.raises(backups.BackupError, match="group or other access"):
            backups._write_atomic_profile_key_file(key_path_post, key_bytes)
    finally:
        file_permissions.clear_chmod_warning_cache()


def test_write_atomic_profile_key_file_rejects_symlinks_and_unreadable_file(
    tmp_path: Path, monkeypatch
):
    import os
    from afterword_engine import file_permissions

    file_permissions.clear_chmod_warning_cache()
    try:
        real_file = tmp_path / "real.key"
        real_file.write_bytes(Fernet.generate_key())
        symlink_key = tmp_path / "symlink.key"
        symlink_key.symlink_to(real_file)
        with pytest.raises(OSError, match="cannot be a symlink"):
            backups._write_atomic_profile_key_file(symlink_key, Fernet.generate_key())

        # Symlink created between mkstemp and os.replace is also rejected.
        race_key = tmp_path / "race.key"
        real_fdopen = os.fdopen

        def inject_symlink_fdopen(fd, *args, **kwargs):
            race_key.symlink_to(real_file)
            return real_fdopen(fd, *args, **kwargs)

        monkeypatch.setattr(os, "fdopen", inject_symlink_fdopen)
        with pytest.raises(OSError, match="cannot be a symlink"):
            backups._write_atomic_profile_key_file(race_key, Fernet.generate_key())
        monkeypatch.setattr(os, "fdopen", real_fdopen)

        # Unreadable destination after tolerated chmod error raises BackupError.
        unreadable_key = tmp_path / "unreadable.key"
        real_chmod = Path.chmod

        def fail_eperm(self: Path, mode: int, *, follow_symlinks: bool = True):
            if self == unreadable_key:
                raise PermissionError(errno.EPERM, "Operation not permitted")
            return real_chmod(self, mode, follow_symlinks=follow_symlinks)

        monkeypatch.setattr(Path, "chmod", fail_eperm)
        monkeypatch.setattr(
            os, "access", lambda path, mode: False if Path(path) == unreadable_key else True
        )
        with pytest.raises(backups.BackupError, match="do not allow required access"):
            backups._write_atomic_profile_key_file(unreadable_key, Fernet.generate_key())
    finally:
        file_permissions.clear_chmod_warning_cache()


def test_clear_interrupted_restore_journal_tolerates_chmod_and_retains_journal_on_backup_error(
    database, monkeypatch
):
    import os
    from afterword_engine import file_permissions

    file_permissions.clear_chmod_warning_cache()
    try:
        with transaction() as con:
            con.execute(
                "INSERT INTO settings(key,value,secret) VALUES('embedding_api_key',?,1) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value,secret=1",
                (seal("journal-key-secret"),),
            )
        key_path = installation_key_path()
        original_key = key_path.read_bytes()
        backups._write_restore_journal(
            Path("missing-safety.db"), Path("selected.db")
        )
        assert backups.has_restore_journal()

        # Remove live key so clear_interrupted_restore_journal restores it from the journal.
        key_path.unlink()

        # 1. If _chmod_private_file raises BackupError, the restore journal MUST be retained.
        def fail_chmod_backup_error(
            target: Path,
            *,
            require_write: bool = False,
            require_private_mode: bool = False,
        ):
            raise backups.BackupError("The backup file permissions do not allow required access.")

        monkeypatch.setattr(backups, "_chmod_private_file", fail_chmod_backup_error)
        with pytest.raises(backups.BackupError, match="restore journal was retained"):
            backups.clear_interrupted_restore_journal()
        assert backups.has_restore_journal()

        # 2. If _fchmod_private_fd raises BackupError, the restore journal MUST also be retained.
        monkeypatch.undo()
        monkeypatch.setattr(settings, "db", str(database / "afterword.db"))
        monkeypatch.setattr(settings, "backup_dir", "")
        key_path.unlink(missing_ok=True)

        real_fchmod_helper = backups._fchmod_private_fd

        def fail_fchmod_backup_error(
            descriptor: int,
            *,
            label: str = "backup temporary file",
            require_private_mode: bool = False,
        ):
            if label == "profile key temporary file":
                raise backups.BackupError("The backup file path is invalid.")
            return real_fchmod_helper(
                descriptor, label=label, require_private_mode=require_private_mode
            )

        monkeypatch.setattr(backups, "_fchmod_private_fd", fail_fchmod_backup_error)
        with pytest.raises(backups.BackupError, match="restore journal was retained"):
            backups.clear_interrupted_restore_journal()
        assert backups.has_restore_journal()

        # 3. If the recovery key temp file has an unsafe mode and fchmod is denied, fail closed and retain journal.
        monkeypatch.undo()
        monkeypatch.setattr(settings, "db", str(database / "afterword.db"))
        monkeypatch.setattr(settings, "backup_dir", "")
        key_path.unlink(missing_ok=True)
        real_fchmod = os.fchmod

        def broaden_and_deny_fchmod(fd: int, mode: int):
            real_fchmod(fd, 0o644)
            raise OSError(errno.EPERM, "Operation not permitted")

        monkeypatch.setattr(os, "fchmod", broaden_and_deny_fchmod)
        with pytest.raises(backups.BackupError, match="restore journal was retained"):
            backups.clear_interrupted_restore_journal()
        assert backups.has_restore_journal()
        assert not key_path.exists()

        # 4. Under tolerated EPERM on fchmod/chmod for an already-private key file, recovery succeeds and clears the journal.
        monkeypatch.undo()
        monkeypatch.setattr(settings, "db", str(database / "afterword.db"))
        monkeypatch.setattr(settings, "backup_dir", "")
        key_path.unlink(missing_ok=True)
        real_chmod = Path.chmod

        monkeypatch.setattr(
            os,
            "fchmod",
            lambda fd, mode: (_ for _ in ()).throw(OSError(errno.EPERM, "Operation not permitted")),
        )
        monkeypatch.setattr(
            Path,
            "chmod",
            lambda self, mode, *, follow_symlinks=True: (
                (_ for _ in ()).throw(OSError(errno.EPERM, "Operation not permitted"))
                if self == key_path
                else real_chmod(self, mode, follow_symlinks=follow_symlinks)
            ),
        )

        assert backups.clear_interrupted_restore_journal() is True
        assert not backups.has_restore_journal()
        assert key_path.read_bytes() == original_key
    finally:
        file_permissions.clear_chmod_warning_cache()


def test_stage_restored_database_reconciles_running_association_runs(
    database, tmp_path: Path
):
    import shutil

    snapshot = tmp_path / "running_assoc_snapshot.sqlite3"
    with db_module.transaction() as con:
        con.execute(
            "INSERT INTO association_runs(id,provider,status,seed_count,edge_count,error,finished_at) "
            "VALUES('assoc-running','openlibrary_lists','running',4,0,NULL,NULL), "
            "      ('assoc-complete','openlibrary_lists','complete',4,3,NULL,'2026-01-01 00:00:00'), "
            "      ('assoc-failed','librarything','failed',2,0,'boom','2026-01-02 00:00:00')"
        )
    shutil.copy2(settings.db, snapshot)

    staged, _ = backups._stage_restored_database(
        snapshot,
        tmp_path,
        minimum_epoch=1,
        migrate=False,
    )
    try:
        con = sqlite3.connect(staged)
        con.row_factory = sqlite3.Row
        try:
            running = dict(
                con.execute(
                    "SELECT status,error,finished_at FROM association_runs WHERE id='assoc-running'"
                ).fetchone()
            )
            assert running["status"] == "failed"
            assert running["error"] == "Interrupted before backup restore"
            assert running["finished_at"] is not None

            complete = dict(
                con.execute(
                    "SELECT status,error,finished_at FROM association_runs WHERE id='assoc-complete'"
                ).fetchone()
            )
            assert complete == {
                "status": "complete",
                "error": None,
                "finished_at": "2026-01-01 00:00:00",
            }

            failed = dict(
                con.execute(
                    "SELECT status,error,finished_at FROM association_runs WHERE id='assoc-failed'"
                ).fetchone()
            )
            assert failed == {
                "status": "failed",
                "error": "boom",
                "finished_at": "2026-01-02 00:00:00",
            }
        finally:
            con.close()
    finally:
        staged.unlink(missing_ok=True)


def test_stage_restored_database_handles_legacy_association_runs_schema(
    database, tmp_path: Path
):
    legacy_snapshot = tmp_path / "legacy_assoc_schema.sqlite3"
    con = sqlite3.connect(legacy_snapshot)
    try:
        con.execute("CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY)")
        con.execute("INSERT INTO schema_migrations(version) VALUES(7)")
        con.execute(
            "CREATE TABLE association_runs ("
            "id TEXT PRIMARY KEY, provider TEXT NOT NULL, status TEXT NOT NULL)"
        )
        con.execute(
            "INSERT INTO association_runs(id,provider,status) "
            "VALUES('legacy-running','openlibrary_lists','running'), "
            "      ('legacy-complete','openlibrary_lists','complete')"
        )
        con.commit()
    finally:
        con.close()

    staged, _ = backups._stage_restored_database(
        legacy_snapshot,
        tmp_path,
        minimum_epoch=1,
        migrate=False,
    )
    try:
        check = sqlite3.connect(staged)
        try:
            rows_map = dict(
                check.execute("SELECT id,status FROM association_runs").fetchall()
            )
            assert rows_map == {
                "legacy-running": "failed",
                "legacy-complete": "complete",
            }
        finally:
            check.close()
    finally:
        staged.unlink(missing_ok=True)


def test_stage_restored_database_reconciles_pending_notification_deliveries(
    database, tmp_path: Path
):
    import shutil

    snapshot = tmp_path / "pending_deliveries_snapshot.sqlite3"
    old_ts = "2026-01-01 00:00:00"
    with db_module.transaction() as con:
        con.execute(
            "INSERT INTO notification_deliveries("
            "id,period_key,channel,status,recipient,payload,candidate_ids,"
            "attempts,error,created_at,updated_at,sent_at"
            ") VALUES"
            "('del-pending','2026-W02','discord','pending','Discord webhook','{}','[1]',0,NULL,?,?,NULL),"
            "('del-sent','2026-W01','discord','sent','Discord webhook','{}','[1]',1,NULL,?,?,?),"
            "('del-failed','2026-W01','email','failed','reader@example.com','{}','[1]',2,'SMTP 550',?,?,NULL)",
            (old_ts, old_ts, old_ts, old_ts, old_ts, old_ts, old_ts),
        )
    shutil.copy2(settings.db, snapshot)

    staged, _ = backups._stage_restored_database(
        snapshot,
        tmp_path,
        minimum_epoch=1,
        migrate=False,
    )
    try:
        con = sqlite3.connect(staged)
        con.row_factory = sqlite3.Row
        try:
            pending = dict(
                con.execute(
                    "SELECT status,attempts,error,updated_at "
                    "FROM notification_deliveries WHERE id='del-pending'"
                ).fetchone()
            )
            assert pending["status"] == "failed"
            assert pending["attempts"] == 1
            assert pending["error"] == "Interrupted before backup restore"
            assert pending["updated_at"] != old_ts

            sent = dict(
                con.execute(
                    "SELECT status,attempts,error,updated_at,sent_at "
                    "FROM notification_deliveries WHERE id='del-sent'"
                ).fetchone()
            )
            assert sent == {
                "status": "sent",
                "attempts": 1,
                "error": None,
                "updated_at": old_ts,
                "sent_at": old_ts,
            }

            failed = dict(
                con.execute(
                    "SELECT status,attempts,error,updated_at "
                    "FROM notification_deliveries WHERE id='del-failed'"
                ).fetchone()
            )
            assert failed == {
                "status": "failed",
                "attempts": 2,
                "error": "SMTP 550",
                "updated_at": old_ts,
            }
        finally:
            con.close()
    finally:
        staged.unlink(missing_ok=True)


def test_stage_restored_database_handles_legacy_notification_deliveries_schema(
    database, tmp_path: Path
):
    legacy_snapshot = tmp_path / "legacy_deliveries_schema.sqlite3"
    con = sqlite3.connect(legacy_snapshot)
    try:
        con.execute("CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY)")
        con.execute("INSERT INTO schema_migrations(version) VALUES(3)")
        con.execute(
            "CREATE TABLE notification_deliveries ("
            "id TEXT PRIMARY KEY, period_key TEXT NOT NULL, "
            "channel TEXT NOT NULL, status TEXT NOT NULL)"
        )
        con.execute(
            "INSERT INTO notification_deliveries(id,period_key,channel,status) "
            "VALUES('legacy-pending','2026-W02','discord','pending'), "
            "      ('legacy-sent','2026-W01','discord','sent')"
        )
        con.commit()
    finally:
        con.close()

    staged, _ = backups._stage_restored_database(
        legacy_snapshot,
        tmp_path,
        minimum_epoch=1,
        migrate=False,
    )
    try:
        check = sqlite3.connect(staged)
        try:
            rows_map = dict(
                check.execute("SELECT id,status FROM notification_deliveries").fetchall()
            )
            assert rows_map == {
                "legacy-pending": "failed",
                "legacy-sent": "sent",
            }
        finally:
            check.close()
    finally:
        staged.unlink(missing_ok=True)


@pytest.mark.parametrize("lock_mode", ["wal_read_transaction", "write_lock"])
def test_restore_checkpoint_lock_leaves_live_db_unfenced_and_skips_rollback(
    database, monkeypatch, lock_mode: str
):
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,source) VALUES(?,?,?)",
            ("Snapshot only book", "Reader", "test"),
        )
    selected = backups.create_backup()
    with transaction() as con:
        con.execute("DELETE FROM reads WHERE title='Snapshot only book'")
        con.execute(
            "INSERT INTO reads(title,author,source) VALUES(?,?,?)",
            ("Live before restore", "Reader", "test"),
        )
    live_path = Path(settings.db)
    assert backups.recovery_hold_active() is False

    real_sqlite_connect = sqlite3.connect

    def clamped_sqlite_connect(*args, **kwargs):
        if "timeout" in kwargs and kwargs["timeout"] > 0.05:
            kwargs["timeout"] = 0.05
        return real_sqlite_connect(*args, **kwargs)

    monkeypatch.setattr(backups.sqlite3, "connect", clamped_sqlite_connect)

    replace_calls = 0
    real_replace = backups._replace_live_database

    def counting_replace(*args, **kwargs):
        nonlocal replace_calls
        replace_calls += 1
        return real_replace(*args, **kwargs)

    monkeypatch.setattr(backups, "_replace_live_database", counting_replace)

    external = real_sqlite_connect(live_path, timeout=5, isolation_level=None)
    try:
        if lock_mode == "wal_read_transaction":
            external.execute("BEGIN")
            external.execute("SELECT COUNT(*) FROM reads").fetchone()
            with transaction() as con:
                con.execute(
                    "INSERT INTO reads(title,author,source) VALUES(?,?,?)",
                    ("Uncheckpointed WAL row", "Reader", "test"),
                )
        else:
            external.execute("BEGIN IMMEDIATE")

        with pytest.raises(
            backups.BackupError,
            match=r"The active database could not be safely closed for restore\.",
        ):
            backups.restore_backup(selected["id"])
    finally:
        external.execute("ROLLBACK")
        external.close()

    assert replace_calls == 1
    assert backups.has_restore_journal() is False
    assert not backups._restore_journal_path().exists()
    assert backups.recovery_hold_active() is False
    assert row("SELECT value FROM settings WHERE key='backup_recovery_hold'") is None
    if lock_mode == "wal_read_transaction":
        assert (
            backups.backup_status()["last_error"]
            == "Restore failed; the previous database remains active. "
            "The active database could not be safely closed for restore."
        )
    else:
        assert backups.backup_status()["last_error"] is None
    with connect() as con:
        titles = {
            item["title"]
            for item in con.execute("SELECT title FROM reads").fetchall()
        }
    assert "Live before restore" in titles
    if lock_mode == "wal_read_transaction":
        assert "Uncheckpointed WAL row" in titles
    assert "Snapshot only book" not in titles


def _damage_sqlite_file(path: Path, mode: str) -> None:
    if mode == "corrupt":
        path.write_bytes(b"not a valid sqlite database payload" * 16)
    elif mode == "truncated_64":
        raw = path.read_bytes()
        assert len(raw) >= 64
        path.write_bytes(raw[:64])
    elif mode == "missing":
        path.unlink(missing_ok=True)
    else:
        raise ValueError(f"Unknown damage mode: {mode}")
    backups._remove_sidecars(path)


@pytest.mark.parametrize("damage_mode", ["corrupt", "truncated_64", "missing"])
def test_restore_auth_backup_tolerates_corrupt_truncated_and_missing_live_db(
    database, damage_mode: str
):
    profiles.initialize_auth()
    admin = profiles.create_first_admin("restore-admin", f"cred-{uuid.uuid4().hex}")
    snapshot = backups.create_auth_backup()
    later = profiles.create_account("later-user", f"cred-{uuid.uuid4().hex}")
    before_files = {p.name for p in backups.auth_backup_directory().glob("*.sqlite3")}

    live_auth = profiles.auth_path()
    _damage_sqlite_file(live_auth, damage_mode)

    result = backups.restore_auth_backup(snapshot["id"])

    assert result == {
        "restored": True,
        "sessions_revoked": True,
        "api_tokens_revoked": True,
        "feed_tokens_revoked": True,
        "setup_links_revoked": True,
    }
    assert profiles.account_by_id(admin["id"]) is not None
    assert profiles.account_by_id(later["id"]) is None
    assert {p.name for p in backups.auth_backup_directory().glob("*.sqlite3")} == before_files


def test_restore_auth_backup_skips_safety_snapshot_on_corruption_and_fails_closed_on_transient_errors(
    database, monkeypatch, caplog
):
    profiles.initialize_auth()
    admin = profiles.create_first_admin("snap-admin", f"cred-{uuid.uuid4().hex}")
    snapshot = backups.create_auth_backup()
    later = profiles.create_account("snap-later", f"cred-{uuid.uuid4().hex}")

    # Lock and disk-space errors during safety snapshot must fail closed with BackupError.
    def fail_locked(*, prune: bool = True):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(backups, "_create_auth_backup_unlocked", fail_locked)
    with pytest.raises(backups.BackupError, match="safety snapshot"):
        backups.restore_auth_backup(snapshot["id"])
    assert profiles.account_by_id(later["id"]) is not None

    def fail_disk_full(*, prune: bool = True):
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(backups, "_create_auth_backup_unlocked", fail_disk_full)
    with pytest.raises(backups.BackupError, match="safety snapshot"):
        backups.restore_auth_backup(snapshot["id"])
    assert profiles.account_by_id(later["id"]) is not None

    def fail_permission(*, prune: bool = True):
        raise PermissionError(errno.EACCES, "Permission denied")

    monkeypatch.setattr(backups, "_create_auth_backup_unlocked", fail_permission)
    with pytest.raises(PermissionError):
        backups.restore_auth_backup(snapshot["id"])
    assert profiles.account_by_id(later["id"]) is not None

    # Corruption error during safety snapshot logs a warning and continues with safety_backup=None.
    def fail_corrupt(*, prune: bool = True):
        raise sqlite3.DatabaseError("database disk image is malformed")

    monkeypatch.setattr(backups, "_create_auth_backup_unlocked", fail_corrupt)
    caplog.set_level(logging.WARNING, logger="afterword_engine.backups")
    result = backups.restore_auth_backup(snapshot["id"])
    assert result["restored"] is True
    assert profiles.account_by_id(admin["id"]) is not None
    assert profiles.account_by_id(later["id"]) is None
    assert any(
        "Skipping pre-restore safety snapshot for corrupt identity registry" in rec.message
        for rec in caplog.records
    )


@pytest.mark.parametrize("damage_mode", ["corrupt", "truncated_64", "missing"])
def test_auth_admin_restore_succeeds_on_corrupt_truncated_and_missing_auth_db(
    database, capsys, damage_mode: str
):
    from afterword_engine import auth_admin

    profiles.initialize_auth()
    admin = profiles.create_first_admin("cli-admin", f"cred-{uuid.uuid4().hex}")
    snapshot = backups.create_auth_backup()
    later = profiles.create_account("cli-later", f"cred-{uuid.uuid4().hex}")

    _damage_sqlite_file(profiles.auth_path(), damage_mode)

    auth_admin.main(["restore", snapshot["id"], "--confirm"])

    captured = capsys.readouterr()
    assert "Identity registry restored." in captured.out
    assert "Traceback" not in captured.err
    assert profiles.account_by_id(admin["id"]) is not None
    assert profiles.account_by_id(later["id"]) is None


def test_auth_admin_restore_never_exits_with_raw_sqlite_traceback(
    database, monkeypatch, capsys
):
    from afterword_engine import auth_admin

    profiles.initialize_auth()
    profiles.create_first_admin("cli-err-admin", f"cred-{uuid.uuid4().hex}")
    snapshot = backups.create_auth_backup()

    def raise_raw_sqlite(*_args, **_kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(backups, "_replace_auth_registry", raise_raw_sqlite)

    with pytest.raises(SystemExit) as exc_info:
        auth_admin.main(["restore", snapshot["id"], "--confirm"])

    assert exc_info.value.code == 2
    captured = capsys.readouterr()
    assert "Traceback" not in captured.err
    assert "Identity registry restore failed" in captured.err


@pytest.mark.parametrize("damage_mode", ["corrupt", "truncated_64", "missing"])
def test_restore_backup_tolerates_corrupt_truncated_and_missing_live_profile_db(
    database, caplog, damage_mode: str
):
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,rating,source) VALUES(?,?,?,?)",
            ("Restored Anchor Book", "Anchor Author", 5, "test"),
        )
    selected = backups.create_backup()
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,rating,source) VALUES(?,?,?,?)",
            ("Diverged Live Book", "Diverged Author", 3, "test"),
        )

    live_path = profile_database_path()
    _damage_sqlite_file(live_path, damage_mode)

    caplog.set_level(logging.WARNING, logger="afterword_engine.backups")
    result = backups.restore_backup(selected["id"])

    assert result["restored_backup"] == selected["id"]
    assert result["safety_backup"]["id"] == selected["id"]
    assert backups.has_restore_journal() is False
    with connect() as con:
        titles = {
            item["title"]
            for item in con.execute("SELECT title FROM reads").fetchall()
        }
    assert "Restored Anchor Book" in titles
    assert "Diverged Live Book" not in titles
    assert any(
        "skipping safety snapshot" in rec.message.lower()
        or "skipping pre-restore safety snapshot" in rec.message.lower()
        for rec in caplog.records
    )


def test_restore_backup_healthy_live_db_still_creates_distinct_safety_snapshot(database):
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,rating,source) VALUES(?,?,?,?)",
            ("Baseline Book", "Author", 5, "test"),
        )
    selected = backups.create_backup()
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,rating,source) VALUES(?,?,?,?)",
            ("Pre-Restore Healthy Book", "Author", 4, "test"),
        )

    result = backups.restore_backup(selected["id"])

    assert result["restored_backup"] == selected["id"]
    assert result["safety_backup"]["id"] != selected["id"]
    assert result["safety_backup"]["trigger"] == "safety"


def test_restore_backup_tolerates_live_integrity_failure_and_fails_closed_on_transient_error(
    database, monkeypatch, caplog
):
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,rating,source) VALUES(?,?,?,?)",
            ("Integrity Anchor", "Author", 5, "test"),
        )
    selected = backups.create_backup()
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,rating,source) VALUES(?,?,?,?)",
            ("Unrestored Live Row", "Author", 4, "test"),
        )

    def fail_disk_full(*, trigger=None):
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(backups, "_create_snapshot_unlocked", fail_disk_full)
    with pytest.raises(backups.BackupError, match="database or disk is full"):
        backups.restore_backup(selected["id"])
    assert row("SELECT 1 FROM reads WHERE title='Unrestored Live Row'") is not None

    def fail_integrity(*, trigger=None):
        raise backups.BackupError("SQLite could not verify the completed backup.")

    monkeypatch.setattr(backups, "_create_snapshot_unlocked", fail_integrity)
    caplog.set_level(logging.WARNING, logger="afterword_engine.backups")
    result = backups.restore_backup(selected["id"])

    assert result["restored_backup"] == selected["id"]
    assert result["safety_backup"]["id"] == selected["id"]
    assert row("SELECT 1 FROM reads WHERE title='Integrity Anchor'") is not None
    assert row("SELECT 1 FROM reads WHERE title='Unrestored Live Row'") is None


def test_replace_live_database_and_auth_registry_corruption_and_lock_handling(
    database, monkeypatch, caplog
):
    # --- _replace_live_database(rollback=False) ---
    live_profile = profile_database_path()
    backup_snap = backups.create_backup()
    backup_path = backups._backup_path(backup_snap["id"])

    # Missing live profile DB: skips WAL checkpoint and swaps cleanly.
    live_profile.unlink()
    backups._remove_sidecars(live_profile)
    staged_missing = backups._copy_to_stage(backup_path, live_profile.parent)
    backups._replace_live_database(staged_missing, rollback=False)
    assert live_profile.is_file()

    # Corrupt live profile DB: logs warning, ignores corruption with rollback=False, swaps cleanly.
    _damage_sqlite_file(live_profile, "corrupt")
    staged_corrupt = backups._copy_to_stage(backup_path, live_profile.parent)
    caplog.set_level(logging.WARNING, logger="afterword_engine.backups")
    backups._replace_live_database(staged_corrupt, rollback=False)
    assert any(
        "Skipping WAL checkpoint for corrupt profile database" in rec.message
        for rec in caplog.records
    )

    # Locked live profile DB: raises BackupError and leaves live file intact.
    real_connect = sqlite3.connect

    def clamped_connect(*args, **kwargs):
        if "timeout" in kwargs and kwargs["timeout"] > 0.05:
            kwargs["timeout"] = 0.05
        return real_connect(*args, **kwargs)

    monkeypatch.setattr(backups.sqlite3, "connect", clamped_connect)
    staged_locked = backups._copy_to_stage(backup_path, live_profile.parent)
    locker = real_connect(live_profile, timeout=5, isolation_level=None)
    try:
        locker.execute("BEGIN IMMEDIATE")
        with pytest.raises(
            backups.BackupError,
            match=r"The active database could not be safely closed for restore\.",
        ):
            backups._replace_live_database(staged_locked, rollback=False)
    finally:
        locker.execute("ROLLBACK")
        locker.close()
        staged_locked.unlink(missing_ok=True)

    # --- _replace_auth_registry ---
    profiles.initialize_auth()
    profiles.create_first_admin("replace-admin", f"cred-{uuid.uuid4().hex}")
    auth_snap = backups.create_auth_backup()
    auth_snap_path = backups.auth_backup_directory() / f"{auth_snap['id']}.sqlite3"
    live_auth = profiles.auth_path()

    # Corrupt live auth DB: logs warning, ignores corruption, swaps cleanly.
    _damage_sqlite_file(live_auth, "corrupt")
    staged_auth_corrupt = backups._copy_to_stage(auth_snap_path, live_auth.parent)
    backups._replace_auth_registry(staged_auth_corrupt, live_auth)
    assert any(
        "Skipping WAL checkpoint for corrupt identity registry" in rec.message
        for rec in caplog.records
    )

    # Locked live auth DB: raises BackupError.
    staged_auth_locked = backups._copy_to_stage(auth_snap_path, live_auth.parent)
    auth_locker = real_connect(live_auth, timeout=5, isolation_level=None)
    try:
        auth_locker.execute("PRAGMA journal_mode=WAL")
        auth_locker.execute("BEGIN IMMEDIATE")
        with pytest.raises(
            backups.BackupError,
            match=r"The active identity registry could not be safely closed for restore\.",
        ):
            backups._replace_auth_registry(staged_auth_locked, live_auth)
    finally:
        auth_locker.execute("ROLLBACK")
        auth_locker.close()
        staged_auth_locked.unlink(missing_ok=True)

    # Non-corruption sqlite3.Error during auth checkpoint: wraps in BackupError.
    staged_auth_io = backups._copy_to_stage(auth_snap_path, live_auth.parent)

    def fail_io_connect(*_args, **_kwargs):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(backups.sqlite3, "connect", fail_io_connect)
    try:
        with pytest.raises(
            backups.BackupError,
            match=r"The active identity registry could not be safely closed for restore\.",
        ):
            backups._replace_auth_registry(staged_auth_io, live_auth)
    finally:
        staged_auth_io.unlink(missing_ok=True)


def test_restore_backup_skips_zero_byte_safety_snapshot_and_recovers_interrupted_swap(
    database, monkeypatch, caplog
):
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,rating,source) VALUES(?,?,?,?)",
            ("Zero-Byte Anchor Book", "Anchor Author", 5, "test"),
        )
    selected = backups.create_backup()

    live_path = profile_database_path()
    live_path.write_bytes(b"")
    backups._remove_sidecars(live_path)
    assert live_path.stat().st_size == 0

    caplog.set_level(logging.WARNING, logger="afterword_engine.backups")
    result = backups.restore_backup(selected["id"])

    assert result["restored_backup"] == selected["id"]
    assert result["safety_backup"]["id"] == selected["id"]
    assert [item["id"] for item in backups.list_backups()] == [selected["id"]]
    assert backups.has_restore_journal() is False
    assert row("SELECT 1 FROM reads WHERE title='Zero-Byte Anchor Book'") is not None
    assert any(
        "empty before restore" in rec.message.lower()
        and "skipping safety snapshot" in rec.message.lower()
        for rec in caplog.records
    )

    # Simulate an interrupted swap on a 0-byte live DB so the restore journal remains active.
    live_path.write_bytes(b"")
    backups._remove_sidecars(live_path)

    def crash_during_swap(
        staged: Path,
        key_source: Path | None = None,
        *,
        rollback: bool = False,
        clear_generated_key: bool = False,
        before_swap=None,
    ) -> None:
        if before_swap is not None:
            before_swap()
        raise SystemExit(1)

    real_replace = backups._replace_live_database
    monkeypatch.setattr(backups, "_replace_live_database", crash_during_swap)
    with pytest.raises(SystemExit):
        backups.restore_backup(selected["id"])

    monkeypatch.setattr(backups, "_replace_live_database", real_replace)
    assert backups.has_restore_journal() is True
    assert backups.recover_interrupted_restore() is True
    assert backups.has_restore_journal() is False
    assert row("SELECT 1 FROM reads WHERE title='Zero-Byte Anchor Book'") is not None


@pytest.mark.parametrize("mode", ["zero_byte", "tableless_sqlite", "empty_schema_migrations"])
def test_create_backup_rejects_empty_and_tableless_databases(database, mode: str):
    baseline = backups.create_backup()
    live_path = profile_database_path()
    backups._remove_sidecars(live_path)
    live_path.unlink(missing_ok=True)

    if mode == "zero_byte":
        live_path.write_bytes(b"")
    elif mode == "tableless_sqlite":
        con = sqlite3.connect(live_path)
        try:
            con.execute("CREATE TABLE scratch (id INTEGER PRIMARY KEY)")
            con.execute("DROP TABLE scratch")
            con.commit()
        finally:
            con.close()
        assert live_path.stat().st_size > 0
    elif mode == "empty_schema_migrations":
        con = sqlite3.connect(live_path)
        try:
            con.execute("CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY)")
            con.commit()
        finally:
            con.close()
    else:
        raise ValueError(f"Unknown mode: {mode}")
    backups._remove_sidecars(live_path)

    expected_match = (
        r"no Bookward schema version"
        if mode == "empty_schema_migrations"
        else r"missing Bookward schema metadata"
    )
    with pytest.raises(backups.BackupError, match=expected_match):
        backups.create_backup(confirm_recovery_hold=True)

    assert [item["id"] for item in backups.list_backups()] == [baseline["id"]]


@pytest.mark.parametrize("mode", ["tableless_sqlite", "empty_schema_migrations"])
def test_restore_backup_falls_back_to_source_for_tableless_live_db(
    database, caplog, mode: str
):
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,rating,source) VALUES(?,?,?,?)",
            ("Tableless Fallback Anchor", "Anchor Author", 5, "test"),
        )
    selected = backups.create_backup()

    live_path = profile_database_path()
    backups._remove_sidecars(live_path)
    live_path.unlink(missing_ok=True)
    con = sqlite3.connect(live_path)
    try:
        if mode == "tableless_sqlite":
            con.execute("CREATE TABLE scratch (id INTEGER PRIMARY KEY)")
            con.execute("DROP TABLE scratch")
        else:
            con.execute("CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY)")
        con.commit()
    finally:
        con.close()
    backups._remove_sidecars(live_path)
    assert live_path.stat().st_size > 0

    caplog.set_level(logging.WARNING, logger="afterword_engine.backups")
    result = backups.restore_backup(selected["id"])

    assert result["restored_backup"] == selected["id"]
    assert result["safety_backup"]["id"] == selected["id"]
    assert [item["id"] for item in backups.list_backups()] == [selected["id"]]
    assert row("SELECT 1 FROM reads WHERE title='Tableless Fallback Anchor'") is not None
    assert any(
        "skipping pre-restore safety snapshot" in rec.message.lower()
        for rec in caplog.records
    )


def test_restore_backup_preserves_symlink_protection_for_zero_byte_target(
    database, tmp_path: Path
):
    selected = backups.create_backup()
    zero_target = tmp_path / "zero-target.db"
    zero_target.write_bytes(b"")

    live_path = profile_database_path()
    backups._remove_sidecars(live_path)
    live_path.unlink(missing_ok=True)
    live_path.symlink_to(zero_target)

    with pytest.raises(backups.BackupError):
        backups.restore_backup(selected["id"])


def test_restore_auth_backup_handles_pre_feed_tokens_snapshot(database):
    profiles.initialize_auth()
    admin = profiles.create_first_admin("legacy-snap-admin", f"cred-{uuid.uuid4().hex}")
    api_token = profiles.create_profile_api_token(admin["profile_id"], "Pre-feed API token")[
        "token"
    ]
    session_token, _ = profiles.create_session(admin["id"])
    snapshot = backups.create_auth_backup()

    snapshot_path = backups.auth_backup_directory() / f"{snapshot['id']}.sqlite3"
    with sqlite3.connect(snapshot_path) as con:
        con.execute("DROP TABLE feed_tokens")
        con.commit()

    result = backups.restore_auth_backup(snapshot["id"])

    assert result == {
        "restored": True,
        "sessions_revoked": True,
        "api_tokens_revoked": True,
        "feed_tokens_revoked": True,
        "setup_links_revoked": True,
    }
    assert profiles.account_by_id(admin["id"]) is not None
    assert profiles.resolve_session(session_token) is None
    assert profiles.authenticate_api_token(api_token) is None




def test_profile_snapshot_checks_use_a_large_page_cache(database, monkeypatch):
    statements: list[str] = []
    real_connect = backups.sqlite3.connect

    def tracing_connect(*args, **kwargs):
        con = real_connect(*args, **kwargs)
        con.set_trace_callback(statements.append)
        return con

    monkeypatch.setattr(backups.sqlite3, "connect", tracing_connect)
    backups.create_backup()
    backups._validate_snapshot(Path(settings.db))

    checks = [i for i, sql in enumerate(statements) if sql == "PRAGMA integrity_check"]
    assert len(checks) >= 2
    for index in checks:
        assert statements[index - 1] == backups._INTEGRITY_CHECK_CACHE_PRAGMA


def test_stage_restored_database_reconciles_pending_librarr_imports(
    database, tmp_path: Path
):
    import shutil

    snapshot = tmp_path / "pending_librarr_snapshot.sqlite3"
    old_ts = "2026-01-01 00:00:00"
    with db_module.transaction() as con:
        candidate_id = con.execute(
            "INSERT INTO candidates(title,author,status,normalized_key) "
            "VALUES('Librarr Staging Book','Staging Author','saved','librarr-staging-book')"
        ).lastrowid
        con.execute(
            "INSERT INTO librarr_imports("
            "candidate_id,idempotency_key,status,delivery_status,error,created_at,updated_at"
            ") VALUES"
            "(?,'key-pending-fresh','pending','',NULL,?,?),"
            "(?,'key-pending-delivery-failed','pending','failed','',?,?),"
            "(?,'key-pending-delivery-missing','pending','missing','Prior timeout',?,?),"
            "(?,'key-complete','complete','waiting',NULL,?,?),"
            "(?,'key-failed','failed','','Upstream 500',?,?)",
            (
                candidate_id,
                old_ts,
                old_ts,
                candidate_id,
                old_ts,
                old_ts,
                candidate_id,
                old_ts,
                old_ts,
                candidate_id,
                old_ts,
                old_ts,
                candidate_id,
                old_ts,
                old_ts,
            ),
        )
    shutil.copy2(settings.db, snapshot)

    staged, _ = backups._stage_restored_database(
        snapshot,
        tmp_path,
        minimum_epoch=1,
        migrate=False,
    )
    try:
        con = sqlite3.connect(staged)
        con.row_factory = sqlite3.Row
        try:
            by_key = {
                item["idempotency_key"]: dict(item)
                for item in con.execute(
                    "SELECT idempotency_key,status,delivery_status,error,updated_at "
                    "FROM librarr_imports"
                ).fetchall()
            }
            assert by_key["key-pending-fresh"]["status"] == "failed"
            assert (
                by_key["key-pending-fresh"]["error"]
                == "Interrupted before backup restore"
            )
            assert by_key["key-pending-fresh"]["updated_at"] != old_ts

            assert by_key["key-pending-delivery-failed"]["status"] == "complete"
            assert (
                by_key["key-pending-delivery-failed"]["error"]
                == "Interrupted before backup restore"
            )
            assert by_key["key-pending-delivery-failed"]["updated_at"] != old_ts

            assert by_key["key-pending-delivery-missing"]["status"] == "complete"
            assert by_key["key-pending-delivery-missing"]["error"] == "Prior timeout"
            assert by_key["key-pending-delivery-missing"]["updated_at"] != old_ts

            assert by_key["key-complete"] == {
                "idempotency_key": "key-complete",
                "status": "complete",
                "delivery_status": "waiting",
                "error": None,
                "updated_at": old_ts,
            }
            assert by_key["key-failed"] == {
                "idempotency_key": "key-failed",
                "status": "failed",
                "delivery_status": "",
                "error": "Upstream 500",
                "updated_at": old_ts,
            }
        finally:
            con.close()
    finally:
        staged.unlink(missing_ok=True)


def test_stage_restored_database_handles_legacy_librarr_imports_schema(
    database, tmp_path: Path
):
    legacy_snapshot = tmp_path / "legacy_librarr_schema.sqlite3"
    con = sqlite3.connect(legacy_snapshot)
    try:
        con.execute("CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY)")
        con.execute("INSERT INTO schema_migrations(version) VALUES(3)")
        con.execute(
            "CREATE TABLE librarr_imports ("
            "id INTEGER PRIMARY KEY, candidate_id INTEGER NOT NULL, "
            "idempotency_key TEXT NOT NULL UNIQUE, status TEXT NOT NULL)"
        )
        con.execute(
            "INSERT INTO librarr_imports(candidate_id,idempotency_key,status) "
            "VALUES(1,'legacy-pending','pending'), "
            "      (1,'legacy-complete','complete')"
        )
        con.commit()
    finally:
        con.close()

    staged, _ = backups._stage_restored_database(
        legacy_snapshot,
        tmp_path,
        minimum_epoch=1,
        migrate=False,
    )
    try:
        check = sqlite3.connect(staged)
        try:
            rows_map = dict(
                check.execute(
                    "SELECT idempotency_key,status FROM librarr_imports"
                ).fetchall()
            )
            assert rows_map == {
                "legacy-pending": "failed",
                "legacy-complete": "complete",
            }
        finally:
            check.close()
    finally:
        staged.unlink(missing_ok=True)


def test_restore_api_reconciles_stale_policy_work_identities_and_pending_librarr_import(
    database,
):
    import httpx
    import respx
    from afterword_engine import main as main_module
    from afterword_engine import source_fetch_state
    from afterword_engine.librarr import normalize_media_type, wishlist_idempotency_key

    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,isbn,source,openlibrary_work_id) "
            "VALUES('Pre-upgrade Read','Archive Author','9780143127550','test','')"
        )
        source_id = con.execute(
            "INSERT INTO sources(name,kind,url,enabled) "
            "VALUES('Archive Feed','web','https://example.com/archive',1)"
        ).lastrowid
        work_candidate_id = con.execute(
            "INSERT INTO candidates(title,author,status,normalized_key,source_id) "
            "VALUES('Same Author Release','Archive Author','recommended','same-author-release',?)",
            (source_id,),
        ).lastrowid
        con.execute(
            "INSERT OR REPLACE INTO candidate_quality(candidate_id,quality_status,openlibrary_work_id) "
            "VALUES(?,'accepted','/works/OL99W')",
            (work_candidate_id,),
        )
        candidate_id = con.execute(
            "INSERT INTO candidates(title,author,status,score,normalized_key) "
            "VALUES('Stale Scored Pick','Policy Author','saved',64,'stale-scored-pick')"
        ).lastrowid
        con.execute(
            "INSERT OR REPLACE INTO settings(key,value,secret) VALUES"
            "('scores_refreshed_policy','legacy-v0-policy',0),"
            "('librarr_url','http://librarr:5050',0),"
            "('librarr_api_key',?,1)",
            (seal("test-key"),),
        )
        candidate = dict(
            con.execute("SELECT * FROM candidates WHERE id=?", (candidate_id,)).fetchone()
        )
        idempotency_key = wishlist_idempotency_key(
            book_key=main_module._librarr_book_key(candidate),
            media_type=normalize_media_type(None),
            service_url="http://librarr:5050",
        )
        con.execute(
            "INSERT INTO librarr_imports("
            "candidate_id,idempotency_key,status,media_type,handoff_kind,delivery_status,error"
            ") VALUES(?,?,'pending','ebook','wishlist','',NULL)",
            (candidate_id, idempotency_key),
        )
        con.execute("DELETE FROM jobs")

    assert source_fetch_state.stored_scores_need_new_policy()
    assert main_module.read_work_identities_refresh_remaining() > 0

    with respx.mock:
        wishlist_route = respx.post("http://librarr:5050/api/wishlist").mock(
            return_value=httpx.Response(200, json={"id": "wish-restored-1"})
        )
        client = TestClient(app, headers=authenticated_headers())
        created = client.post("/api/backups/create", json={})
        assert created.status_code == 200
        backup_id = created.json()["backup"]["id"]

        restored = client.post(f"/api/backups/{backup_id}/restore", json={})
        assert restored.status_code == 200
        assert restored.json()["restored_backup"] == backup_id

        score_jobs = rows("SELECT id,status FROM jobs WHERE kind='score'")
        assert len(score_jobs) == 1
        assert score_jobs[0]["status"] == "queued"

        work_id_jobs = rows(
            "SELECT id,status FROM jobs WHERE kind='read_work_identities'"
        )
        assert len(work_id_jobs) == 1
        assert work_id_jobs[0]["status"] == "queued"

        import_row = row(
            "SELECT status,error FROM librarr_imports WHERE idempotency_key=?",
            (idempotency_key,),
        )
        assert import_row is not None
        assert import_row["status"] == "failed"
        assert import_row["error"] == "Interrupted before backup restore"

        # Snapshot with queued jobs already present; restoring again must not duplicate them.
        queued_snapshot = client.post("/api/backups/create", json={})
        assert queued_snapshot.status_code == 200
        restored_again = client.post(
            f"/api/backups/{queued_snapshot.json()['backup']['id']}/restore",
            json={},
        )
        assert restored_again.status_code == 200
        assert len(rows("SELECT id FROM jobs WHERE kind='score' AND status='queued'")) == 1
        assert (
            len(
                rows(
                    "SELECT id FROM jobs WHERE kind='read_work_identities' AND status='queued'"
                )
            )
            == 1
        )

        # Immediately retrying the Librarr wishlist import must succeed instead of 409.
        retried = client.post(f"/api/recommendations/{candidate_id}/import", json={})
        assert retried.status_code == 200, retried.text
        assert retried.json()["remote_id"] == "wish-restored-1"
        assert wishlist_route.called


def test_restore_api_current_backup_queues_no_extra_jobs(database):
    from afterword_engine import main as main_module
    from afterword_engine import source_fetch_state

    with transaction() as con:
        con.execute("DELETE FROM jobs")
        con.execute("DELETE FROM candidates")
        con.execute("UPDATE reads SET isbn=NULL")
        source_fetch_state.mark_scores_fresh(con)

    assert not source_fetch_state.stored_scores_need_new_policy()
    assert main_module.candidate_metadata_refresh_remaining() == 0
    assert not main_module._has_due_quality_recovery()
    assert main_module.read_work_identities_refresh_remaining() == 0
    assert main_module.read_metadata_refresh_remaining() == 0

    client = TestClient(app, headers=authenticated_headers())
    created = client.post("/api/backups/create", json={})
    assert created.status_code == 200
    backup_id = created.json()["backup"]["id"]

    restored = client.post(f"/api/backups/{backup_id}/restore", json={})
    assert restored.status_code == 200
    assert rows("SELECT kind,status FROM jobs") == []


def test_restore_api_logs_and_succeeds_when_post_restore_reconciliation_fails(
    database, monkeypatch, caplog
):
    from afterword_engine import main as main_module

    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,source) VALUES('Reconcile Error Anchor','Reader','test')"
        )

    client = TestClient(app, headers=authenticated_headers())
    created = client.post("/api/backups/create", json={})
    assert created.status_code == 200
    backup_id = created.json()["backup"]["id"]

    with transaction() as con:
        con.execute("DELETE FROM reads WHERE title='Reconcile Error Anchor'")

    def _boom() -> None:
        raise RuntimeError("reconciliation exploded")

    monkeypatch.setattr(main_module, "_queue_post_upgrade_reconciliation", _boom)

    with caplog.at_level("ERROR"):
        restored = client.post(f"/api/backups/{backup_id}/restore", json={})

    assert restored.status_code == 200
    assert restored.json()["restored_backup"] == backup_id
    assert row("SELECT 1 FROM reads WHERE title='Reconcile Error Anchor'") is not None
    assert any(
        "post-restore reconciliation" in record.message.lower()
        for record in caplog.records
    )


def _run_scheduler_one_tick(monkeypatch) -> None:
    real_wait_for = asyncio.wait_for

    async def run_once():
        stop = asyncio.Event()
        waits = 0

        async def quick_wait(coro, timeout):
            nonlocal waits
            waits += 1
            if waits == 1:
                coro.close()
                raise TimeoutError
            stop.set()
            return await real_wait_for(coro, timeout=1)

        monkeypatch.setattr(backups.asyncio, "wait_for", quick_wait)
        await backups.backup_scheduler_loop(stop)

    asyncio.run(run_once())


def test_scheduler_fails_closed_on_profile_ids_error_and_preserves_aged_active_snapshots(
    database, monkeypatch, caplog
):
    profiles.initialize_auth()
    monkeypatch.setattr(settings, "backup_interval_hours", 24)
    monkeypatch.setattr(settings, "backup_retention_count", 2)

    scheduled_snap = backups.create_backup(trigger="scheduled")
    manual_snap = backups.create_backup(trigger="manual")
    expected_ids = {scheduled_snap["id"], manual_snap["id"]}
    assert {item["id"] for item in backups.list_backups()} == expected_ids

    future_now = datetime.now(UTC) + timedelta(days=30)
    monkeypatch.setattr(backups, "_utc_now", lambda: future_now)
    monkeypatch.setattr(backups, "_run_scheduled_auth_backup", lambda: None)
    monkeypatch.setattr(profiles, "recover_incomplete_account_erasures", lambda: None)

    def failing_profile_ids(active_only: bool = True) -> list[str]:
        if active_only:
            raise sqlite3.OperationalError("database is locked")
        return ["legacy"]

    disabled_called = False
    orig_disabled_profile_ids = profiles.disabled_profile_ids

    def spy_disabled_profile_ids() -> list[str]:
        nonlocal disabled_called
        disabled_called = True
        return orig_disabled_profile_ids()

    monkeypatch.setattr(profiles, "profile_ids", failing_profile_ids)
    monkeypatch.setattr(profiles, "disabled_profile_ids", spy_disabled_profile_ids)

    with caplog.at_level(logging.ERROR, logger="afterword_engine.backups"):
        _run_scheduler_one_tick(monkeypatch)

    assert disabled_called is False
    assert {item["id"] for item in backups.list_backups()} == expected_ids
    assert any(
        "Could not enumerate profiles for scheduled backups" in record.getMessage()
        for record in caplog.records
    )


def test_scheduler_prunes_disabled_profile_but_preserves_mid_tick_created_or_reenabled_profile(
    database, monkeypatch
):
    profiles.initialize_auth()
    profiles.create_account(
        "owner-prune", f"owner-prune-{uuid.uuid4().hex}", role="admin"
    )
    disabled_reader = profiles.create_account(
        "disabled-prune", f"disabled-prune-{uuid.uuid4().hex}"
    )
    reenabled_reader = profiles.create_account(
        "reenabled-prune", f"reenabled-prune-{uuid.uuid4().hex}"
    )
    disabled_pid = disabled_reader["profile_id"]
    reenabled_pid = reenabled_reader["profile_id"]

    for pid in (disabled_pid, reenabled_pid):
        with profile_scope(pid):
            initialize(seed_demo=False)

    monkeypatch.setattr(settings, "backup_interval_hours", 24)
    monkeypatch.setattr(settings, "backup_retention_count", 1)

    legacy_snap = backups.create_backup(trigger="scheduled")
    with profile_scope(disabled_pid):
        disabled_snap = backups.create_backup(trigger="scheduled")
    with profile_scope(reenabled_pid):
        reenabled_snap = backups.create_backup(trigger="scheduled")

    profiles.set_account_status(disabled_reader["id"], "disabled")
    profiles.set_account_status(reenabled_reader["id"], "disabled")
    assert set(profiles.disabled_profile_ids()) == {disabled_pid, reenabled_pid}

    created_mid_tick_pid: str | None = None
    created_mid_tick_snap: dict | None = None

    def mutate_profiles_mid_tick(profile_id: str) -> None:
        nonlocal created_mid_tick_pid, created_mid_tick_snap
        if profile_id != "legacy" or created_mid_tick_pid is not None:
            return
        # Re-enable a profile and create a brand-new active profile after profile_ids() ran.
        profiles.set_account_status(reenabled_reader["id"], "active")
        created_reader = profiles.create_account(
            "created-mid-tick", f"created-mid-tick-{uuid.uuid4().hex}"
        )
        created_mid_tick_pid = created_reader["profile_id"]
        with profile_scope(created_mid_tick_pid):
            initialize(seed_demo=False)
            created_mid_tick_snap = backups.create_backup(trigger="scheduled")

    future_now = datetime.now(UTC) + timedelta(days=30)
    monkeypatch.setattr(backups, "_utc_now", lambda: future_now)
    monkeypatch.setattr(backups, "_run_scheduled_auth_backup", lambda: None)
    monkeypatch.setattr(backups, "_run_scheduled_profile_backup", mutate_profiles_mid_tick)
    monkeypatch.setattr(profiles, "recover_incomplete_account_erasures", lambda: None)

    _run_scheduler_one_tick(monkeypatch)

    assert created_mid_tick_pid is not None and created_mid_tick_snap is not None
    # Genuinely disabled profile's aged snapshot is pruned on a healthy tick.
    with profile_scope(disabled_pid):
        assert backups.list_backups() == []
        assert disabled_snap["id"] not in {item["id"] for item in backups.list_backups()}
    # Active, re-enabled, and newly created profiles keep their aged snapshots.
    assert [item["id"] for item in backups.list_backups()] == [legacy_snap["id"]]
    with profile_scope(reenabled_pid):
        assert [item["id"] for item in backups.list_backups()] == [reenabled_snap["id"]]
    with profile_scope(created_mid_tick_pid):
        assert [item["id"] for item in backups.list_backups()] == [
            created_mid_tick_snap["id"]
        ]


def test_scheduler_handles_disabled_profile_ids_error_without_crashing(
    database, monkeypatch, caplog
):
    profiles.initialize_auth()
    profiles.create_account(
        "owner-err", f"owner-err-{uuid.uuid4().hex}", role="admin"
    )
    disabled_reader = profiles.create_account(
        "disabled-err", f"disabled-err-{uuid.uuid4().hex}"
    )
    disabled_pid = disabled_reader["profile_id"]
    with profile_scope(disabled_pid):
        initialize(seed_demo=False)

    monkeypatch.setattr(settings, "backup_interval_hours", 24)
    monkeypatch.setattr(settings, "backup_retention_count", 1)
    with profile_scope(disabled_pid):
        disabled_snap = backups.create_backup(trigger="scheduled")

    profiles.set_account_status(disabled_reader["id"], "disabled")

    future_now = datetime.now(UTC) + timedelta(days=30)
    monkeypatch.setattr(backups, "_utc_now", lambda: future_now)
    monkeypatch.setattr(backups, "_run_scheduled_auth_backup", lambda: None)
    monkeypatch.setattr(backups, "_run_scheduled_profile_backup", lambda _pid: None)
    monkeypatch.setattr(profiles, "recover_incomplete_account_erasures", lambda: None)

    def failing_disabled_profile_ids() -> list[str]:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(profiles, "disabled_profile_ids", failing_disabled_profile_ids)

    with caplog.at_level(logging.ERROR, logger="afterword_engine.backups"):
        _run_scheduler_one_tick(monkeypatch)

    with profile_scope(disabled_pid):
        assert [item["id"] for item in backups.list_backups()] == [disabled_snap["id"]]
    assert any(
        "Could not enumerate disabled profiles for backup pruning"
        in record.getMessage()
        for record in caplog.records
    )




def test_scheduler_does_not_prune_profile_reenabled_after_disabled_enumeration(
    database, monkeypatch
):
    profiles.initialize_auth()
    profiles.create_account("owner-late", f"owner-late-{uuid.uuid4().hex}", role="admin")
    reader = profiles.create_account("late-enable", f"late-enable-{uuid.uuid4().hex}")
    with profile_scope(reader["profile_id"]):
        initialize(seed_demo=False)
        snapshot = backups.create_backup(trigger="scheduled")
        aged = _backdate_profile_snapshot(
            snapshot["id"], datetime.now(UTC) - timedelta(days=30)
        )
    profiles.set_account_status(reader["id"], "disabled")
    monkeypatch.setattr(settings, "backup_interval_hours", 24)
    monkeypatch.setattr(settings, "backup_retention_count", 1)

    original = profiles.disabled_profile_ids
    calls = 0

    def reenable_after_enumeration() -> list[str]:
        nonlocal calls
        found = original()
        calls += 1
        if calls == 1:
            profiles.set_account_status(reader["id"], "active")
        return found

    monkeypatch.setattr(profiles, "disabled_profile_ids", reenable_after_enumeration)
    monkeypatch.setattr(backups, "_run_scheduled_profile_backup", lambda *a, **k: None)
    _run_scheduler_one_tick(monkeypatch)

    with profile_scope(reader["profile_id"]):
        assert aged in {item["id"] for item in backups.list_backups()}
