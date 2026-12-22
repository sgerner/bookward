"""Regression tests for migrating staged auth backups and offline auth_admin databases."""

from __future__ import annotations

import io
import os
from pathlib import Path
import sqlite3
import uuid

import pytest

from afterword_engine import auth_admin, backups, profiles
from afterword_engine.config import settings


def _synthetic_credential(label: str) -> str:
    return f"synthetic-{label}-{uuid.uuid4().hex}"


def _setup_isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    db_path = tmp_path / "data" / "afterword.db"
    backup_dir = tmp_path / "backups"
    monkeypatch.setattr(settings, "db", str(db_path))
    monkeypatch.setattr(settings, "backup_dir", str(backup_dir))
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)
    monkeypatch.delenv("AFTERWORD_AUTH_PASSWORD", raising=False)
    monkeypatch.delenv("AFTERWORD_AUTH_USERNAME", raising=False)
    return db_path


def _create_legacy_six_table_auth_db(path: Path, *, include_login_attempts: bool = False) -> dict[str, str]:
    """Create a historical auth.sqlite3 with only the 6 core tables (and optional old login_attempts)."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    admin_id = uuid.uuid4().hex
    reader_id = uuid.uuid4().hex
    admin_profile_id = uuid.uuid4().hex
    reader_profile_id = uuid.uuid4().hex
    admin_pw_hash = profiles.PASSWORD_HASHER.hash(_synthetic_credential("admin-orig"))
    reader_pw_hash = profiles.PASSWORD_HASHER.hash(_synthetic_credential("reader-orig"))
    now_iso = profiles.iso(profiles.utc_now())

    con = sqlite3.connect(path)
    try:
        con.execute("PRAGMA foreign_keys=ON")
        con.executescript(
            """
            CREATE TABLE auth_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE profiles (
                id TEXT PRIMARY KEY,
                display_name TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','disabled')),
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE accounts (
                id TEXT PRIMARY KEY,
                profile_id TEXT NOT NULL UNIQUE REFERENCES profiles(id) ON DELETE CASCADE,
                username TEXT NOT NULL,
                normalized_username TEXT NOT NULL UNIQUE,
                display_name TEXT NOT NULL DEFAULT '',
                role TEXT NOT NULL DEFAULT 'user' CHECK(role IN ('admin','user')),
                password_hash TEXT,
                status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','disabled')),
                auth_version INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE oidc_identities (
                id INTEGER PRIMARY KEY,
                account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
                issuer TEXT NOT NULL,
                subject TEXT NOT NULL,
                email TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(issuer, subject)
            );
            CREATE TABLE auth_sessions (
                token_hash TEXT PRIMARY KEY,
                account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
                auth_version INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL,
                idle_expires_at TEXT NOT NULL,
                absolute_expires_at TEXT NOT NULL,
                revoked_at TEXT
            );
            CREATE TABLE api_tokens (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                profile_id TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
                name TEXT NOT NULL,
                token_prefix TEXT NOT NULL,
                token_hash TEXT NOT NULL UNIQUE,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                last_used_at TEXT,
                revoked_at TEXT
            );
            """
        )
        if include_login_attempts:
            con.executescript(
                """
                CREATE TABLE login_attempts (
                    id INTEGER PRIMARY KEY,
                    normalized_username TEXT NOT NULL,
                    remote_address TEXT NOT NULL,
                    succeeded INTEGER NOT NULL CHECK(succeeded IN (0,1)),
                    attempted_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                """
            )
            con.execute(
                "INSERT INTO login_attempts(normalized_username,remote_address,succeeded,attempted_at) "
                "VALUES(?,?,0,?)",
                ("reader", "session:legacy-bucket-1", now_iso),
            )
        con.execute(
            "INSERT INTO profiles(id,display_name,status) VALUES(?,?,'active')",
            (admin_profile_id, "Admin Profile"),
        )
        con.execute(
            "INSERT INTO profiles(id,display_name,status) VALUES(?,?,'active')",
            (reader_profile_id, "Reader Profile"),
        )
        con.execute(
            "INSERT INTO accounts(id,profile_id,username,normalized_username,display_name,role,password_hash) "
            "VALUES(?,?,?,?,?,'admin',?)",
            (admin_id, admin_profile_id, "owner", "owner", "Owner", admin_pw_hash),
        )
        con.execute(
            "INSERT INTO accounts(id,profile_id,username,normalized_username,display_name,role,password_hash) "
            "VALUES(?,?,?,?,?,'user',?)",
            (reader_id, reader_profile_id, "reader", "reader", "Reader", reader_pw_hash),
        )
        con.execute(
            "INSERT INTO auth_sessions(token_hash,account_id,auth_version,created_at,last_seen_at,idle_expires_at,absolute_expires_at) "
            "VALUES(?,?,1,?,?,?,?)",
            ("tok-hash-1", admin_id, now_iso, now_iso, now_iso, now_iso),
        )
        con.execute(
            "INSERT INTO api_tokens(profile_id,name,token_prefix,token_hash) VALUES(?,?,?,?)",
            (admin_profile_id, "legacy-cli", "bwk_legacy", "api-tok-hash-1"),
        )
        con.commit()
    finally:
        con.close()
    os.chmod(path, 0o600)
    return {
        "admin_id": admin_id,
        "reader_id": reader_id,
        "admin_profile_id": admin_profile_id,
        "reader_profile_id": reader_profile_id,
    }


def test_mode_a_restore_six_table_snapshot_migrates_schema_and_passes_integrity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    _setup_isolated_env(tmp_path, monkeypatch)
    monkeypatch.setenv("AFTERWORD_AUTH_PASSWORD", _synthetic_credential("bootstrap-ignored"))
    monkeypatch.setenv("AFTERWORD_AUTH_USERNAME", "should-not-bootstrap")

    snapshot_id = "bookward-auth-20250101T000000Z-abcdef01"
    snapshot_dir = backups.auth_backup_directory()
    snapshot_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    snapshot_path = snapshot_dir / f"{snapshot_id}.sqlite3"
    seeded = _create_legacy_six_table_auth_db(snapshot_path, include_login_attempts=False)

    result = backups.restore_auth_backup(snapshot_id)
    assert result["restored"] is True
    assert result["sessions_revoked"] is True
    assert result["api_tokens_revoked"] is True
    assert result["feed_tokens_revoked"] is True

    live = profiles.auth_path()
    assert live.is_file()
    con = sqlite3.connect(live)
    try:
        con.execute("PRAGMA foreign_keys=ON")
        assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert con.execute("PRAGMA foreign_key_check").fetchone() is None

        tables = {
            row[0]
            for row in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        }
        assert {
            "auth_transactions",
            "login_attempts",
            "feed_tokens",
            "password_setup_tokens",
        } <= tables

        # Sessions purged and API tokens revoked during restore.
        assert con.execute("SELECT COUNT(*) FROM auth_sessions").fetchone()[0] == 0
        revoked_at = con.execute(
            "SELECT revoked_at FROM api_tokens WHERE token_hash='api-tok-hash-1'"
        ).fetchone()[0]
        assert revoked_at is not None

        # Startup-only side effects must not have run during staged migration.
        usernames = {row[0] for row in con.execute("SELECT normalized_username FROM accounts")}
        assert usernames == {"owner", "reader"}
        profile_rows = {row[0] for row in con.execute("SELECT id FROM profiles")}
        assert "legacy" not in profile_rows
        assert profile_rows == {seeded["admin_profile_id"], seeded["reader_profile_id"]}
        init_row = con.execute(
            "SELECT value FROM auth_meta WHERE key=?",
            (profiles.AUTH_SCHEMA_INITIALIZED_KEY,),
        ).fetchone()
        assert init_row is not None and init_row[0] == "1"
    finally:
        con.close()


def test_migrate_auth_schema_does_not_insert_backup_hold_seed_legacy_or_bootstrap_admin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    _setup_isolated_env(tmp_path, monkeypatch)
    monkeypatch.setenv("AFTERWORD_AUTH_PASSWORD", _synthetic_credential("bootstrap-ignored"))
    monkeypatch.setenv("AFTERWORD_AUTH_USERNAME", "should-not-bootstrap")

    # Place a valid backup on disk so backups.has_auth_backups() is True.
    snapshot_dir = backups.auth_backup_directory()
    snapshot_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    _create_legacy_six_table_auth_db(
        snapshot_dir / "bookward-auth-20250101T000000Z-abcdef02.sqlite3"
    )
    assert backups.has_auth_backups() is True

    # Create an empty existing SQLite file and run migrate_auth_schema directly.
    target = tmp_path / "empty-auth.sqlite3"
    sqlite3.connect(target).close()
    os.chmod(target, 0o600)

    profiles.migrate_auth_schema(target)

    con = sqlite3.connect(target)
    try:
        assert con.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] == 0
        assert con.execute("SELECT COUNT(*) FROM profiles").fetchone()[0] == 0
        hold_row = con.execute(
            "SELECT value FROM auth_meta WHERE key=?",
            (backups.AUTH_BACKUP_HOLD_KEY,),
        ).fetchone()
        assert hold_row is None
    finally:
        con.close()


def test_mode_b_post_restore_offline_auth_admin_commands_succeed_without_engine_restart(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
):
    _setup_isolated_env(tmp_path, monkeypatch)

    snapshot_id = "bookward-auth-20250102T000000Z-12345678"
    snapshot_dir = backups.auth_backup_directory()
    snapshot_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    snapshot_path = snapshot_dir / f"{snapshot_id}.sqlite3"
    _create_legacy_six_table_auth_db(snapshot_path, include_login_attempts=True)

    # Confirm the historical snapshot truly lacks the newer columns.
    snap_con = sqlite3.connect(snapshot_path)
    try:
        acct_cols = {row[1] for row in snap_con.execute("PRAGMA table_info(accounts)")}
        attempt_cols = {row[1] for row in snap_con.execute("PRAGMA table_info(login_attempts)")}
        assert "must_change_password" not in acct_cols
        assert "has_local_username" not in acct_cols
        assert "session_bucket" not in attempt_cols
    finally:
        snap_con.close()

    # Restore via offline CLI without ever calling profiles.initialize_auth().
    auth_admin.main(["restore", snapshot_id, "--confirm"])
    out, err = capsys.readouterr()
    assert err == ""
    assert "Identity registry restored." in out

    # Offline set-role succeeds immediately after restore.
    auth_admin.main(["set-role", "reader", "admin", "--confirm"])
    out, err = capsys.readouterr()
    assert err == ""
    assert "role from user to admin" in out

    # Offline reset-password --password-stdin succeeds immediately after restore.
    new_temp_pw = _synthetic_credential("post-restore-temp")
    monkeypatch.setattr(auth_admin.sys, "stdin", io.StringIO(f"{new_temp_pw}\n"))
    auth_admin.main(["reset-password", "reader", "--confirm", "--password-stdin"])
    out, err = capsys.readouterr()
    assert err == ""
    assert "Reset password for account reader." in out

    # Seed a session lockout on the restored DB and verify offline unlock --sessions succeeds.
    now_iso = profiles.iso(profiles.utc_now())
    with profiles.auth_connect() as con:
        con.execute(
            "INSERT INTO login_attempts(normalized_username,remote_address,session_bucket,succeeded,attempted_at) "
            "VALUES(?,?,?,0,?)",
            ("reader", "session:post-restore-1", "session:post-restore-1", now_iso),
        )
    auth_admin.main(["unlock", "reader", "--sessions"])
    out, err = capsys.readouterr()
    assert err == ""
    assert "Unlocked account reader (session buckets)" in out


def test_direct_offline_auth_admin_migrates_unmigrated_db_without_bootstrap_accounts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
):
    _setup_isolated_env(tmp_path, monkeypatch)
    monkeypatch.setenv("AFTERWORD_AUTH_PASSWORD", _synthetic_credential("bootstrap-ignored"))
    monkeypatch.setenv("AFTERWORD_AUTH_USERNAME", "bootstrap-admin")

    live = profiles.auth_path()
    seeded = _create_legacy_six_table_auth_db(live, include_login_attempts=True)

    # 1. unlock --sessions migrates login_attempts, backfills session_bucket, and clears the legacy row.
    auth_admin.main(["unlock", "reader", "--sessions"])
    out, err = capsys.readouterr()
    assert err == ""
    assert "Unlocked account reader (session buckets)" in out

    # 2. set-role succeeds on the directly upgraded DB.
    auth_admin.main(["set-role", "reader", "admin", "--confirm"])
    out, err = capsys.readouterr()
    assert err == ""
    assert "role from user to admin" in out

    # 3. reset-password --password-stdin succeeds on the directly upgraded DB.
    new_temp_pw = _synthetic_credential("direct-upgrade-temp")
    monkeypatch.setattr(auth_admin.sys, "stdin", io.StringIO(f"{new_temp_pw}\n"))
    auth_admin.main(["reset-password", "reader", "--confirm", "--password-stdin"])
    out, err = capsys.readouterr()
    assert err == ""
    assert "Reset password for account reader." in out

    with profiles.auth_connect() as con:
        usernames = {row[0] for row in con.execute("SELECT normalized_username FROM accounts")}
        assert usernames == {"owner", "reader"}
        assert "bootstrap-admin" not in usernames
        profile_rows = {row[0] for row in con.execute("SELECT id FROM profiles")}
        assert "legacy" not in profile_rows
        assert profile_rows == {seeded["admin_profile_id"], seeded["reader_profile_id"]}
        reader_row = con.execute(
            "SELECT role, must_change_password, has_local_username FROM accounts WHERE normalized_username='reader'"
        ).fetchone()
        assert reader_row["role"] == "admin"
        assert reader_row["must_change_password"] == 1
        assert reader_row["has_local_username"] == 1


def test_offline_auth_admin_missing_db_exits_1_and_does_not_create_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
):
    _setup_isolated_env(tmp_path, monkeypatch)
    live = profiles.auth_path()
    assert not live.exists()

    with pytest.raises(FileNotFoundError):
        profiles.migrate_auth_schema(live)
    assert not live.exists()

    with pytest.raises(SystemExit) as unlock_exc:
        auth_admin.main(["unlock", "owner", "--sessions"])
    assert unlock_exc.value.code == 1
    assert "not found" in capsys.readouterr().err.lower()
    assert not live.exists()

    with pytest.raises(SystemExit) as role_exc:
        auth_admin.main(["set-role", "owner", "admin", "--confirm"])
    assert role_exc.value.code == 1
    assert "not found" in capsys.readouterr().err.lower()
    assert not live.exists()

    monkeypatch.setattr(
        auth_admin.sys, "stdin", io.StringIO(f"{_synthetic_credential('missing-db')}\n")
    )
    with pytest.raises(SystemExit) as reset_exc:
        auth_admin.main(["reset-password", "owner", "--confirm", "--password-stdin"])
    assert reset_exc.value.code == 1
    assert "not found" in capsys.readouterr().err.lower()
    assert not live.exists()


def test_restore_migration_failure_leaves_live_db_untouched_and_cleans_staged_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    _setup_isolated_env(tmp_path, monkeypatch)
    profiles.initialize_auth()
    admin = profiles.create_first_admin("live-owner", _synthetic_credential("live-owner"))

    snapshot_id = "bookward-auth-20250103T000000Z-deadbeef"
    snapshot_dir = backups.auth_backup_directory()
    snapshot_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    snapshot_path = snapshot_dir / f"{snapshot_id}.sqlite3"
    _create_legacy_six_table_auth_db(snapshot_path)

    def _boom(_target):
        raise sqlite3.OperationalError("simulated migration failure")

    monkeypatch.setattr(profiles, "migrate_auth_schema", _boom)

    with pytest.raises(sqlite3.OperationalError, match="simulated migration failure"):
        backups.restore_auth_backup(snapshot_id)

    # Live auth.sqlite3 must remain intact and unmodified.
    assert profiles.account_by_id(admin["id"]) is not None
    # No staged restore temp files or sidecars should remain.
    live_dir = profiles.auth_path().parent
    leftovers = [p for p in live_dir.iterdir() if p.name.startswith(".bookward-auth-restore-")]
    assert leftovers == []
