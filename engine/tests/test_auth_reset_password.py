"""Tests for host-level `auth_admin reset-password` CLI and `profiles.reset_password_by_target`."""

from __future__ import annotations

import fcntl
import io
import logging
import os
from pathlib import Path
import subprocess
import sys
import uuid

import pytest

from afterword_engine import auth_admin, backups, profiles
from afterword_engine.config import settings
from afterword_engine.database import initialize


def _synthetic_secret(label: str) -> str:
    return f"synthetic-{label}-{uuid.uuid4().hex}"


def _setup_auth_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    db_path = tmp_path / "data" / "afterword.db"
    backup_dir = tmp_path / "backups"
    monkeypatch.setattr(settings, "db", str(db_path))
    monkeypatch.setattr(settings, "backup_dir", str(backup_dir))
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)
    return db_path


def _seed_lockout(username: str, ip: str = "198.51.100.42") -> None:
    norm = profiles.normalize_username(username)
    now_iso = profiles.iso(profiles.utc_now())
    with profiles.auth_connect() as con:
        for _ in range(3):
            con.execute(
                "INSERT INTO login_attempts(normalized_username,remote_address,session_bucket,succeeded,attempted_at) "
                "VALUES(?,?,NULL,0,?)",
                (norm, ip, now_iso),
            )
        con.execute(
            "INSERT OR REPLACE INTO auth_meta(key,value) VALUES(?,?)",
            (profiles._lockout_notice_key(norm, f"login:{ip}"), "2099-01-01T00:00:00+00:00"),
        )


def test_cli_reset_password_interactive_updates_hash_revokes_sessions_clears_lockouts_and_preserves_tokens(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
):
    _setup_auth_env(tmp_path, monkeypatch)
    profiles.initialize_auth()
    initial_pw = _synthetic_secret("admin-initial")
    admin = profiles.create_first_admin("SoleAdmin", initial_pw, "Sole Admin")
    initialize(seed_demo=False)

    session_1, _ = profiles.create_session(admin["id"])
    session_2, _ = profiles.create_session(admin["id"])
    api_token = profiles.create_profile_api_token(admin["profile_id"], "operator-token")["token"]
    _seed_lockout("SoleAdmin")

    with profiles.auth_connect() as con:
        old_hash = con.execute(
            "SELECT password_hash FROM accounts WHERE id=?", (admin["id"],)
        ).fetchone()["password_hash"]

    # Interactive mismatch fails cleanly without changing password
    mismatch_answers = iter([_synthetic_secret("first"), _synthetic_secret("different")])
    monkeypatch.setattr(auth_admin.getpass, "getpass", lambda _prompt="": next(mismatch_answers))
    with pytest.raises(SystemExit) as mismatch_exc:
        auth_admin.main(["reset-password", "soleadmin", "--confirm"])
    assert mismatch_exc.value.code == 1
    assert "do not match" in capsys.readouterr().err.lower()

    # Interactive EOF cancels cleanly
    def _raise_eof(_prompt: str = "") -> str:
        raise EOFError

    monkeypatch.setattr(auth_admin.getpass, "getpass", _raise_eof)
    with pytest.raises(SystemExit) as eof_exc:
        auth_admin.main(["reset-password", "soleadmin", "--confirm"])
    assert eof_exc.value.code == 1
    assert "cancelled" in capsys.readouterr().err.lower()

    # Interactive matching masked entry succeeds (case-insensitive username lookup)
    new_temp_pw = _synthetic_secret("admin-temp")
    matching_answers = iter([new_temp_pw, new_temp_pw])
    monkeypatch.setattr(auth_admin.getpass, "getpass", lambda _prompt="": next(matching_answers))

    with caplog.at_level(logging.WARNING):
        auth_admin.main(["reset-password", "SOLEADMIN", "--confirm"])

    out, err = capsys.readouterr()
    assert err == ""
    assert "Reset password for account SoleAdmin" in out
    assert new_temp_pw not in out

    with profiles.auth_connect() as con:
        acct_row = con.execute(
            "SELECT password_hash, must_change_password FROM accounts WHERE id=?",
            (admin["id"],),
        ).fetchone()
        new_hash = acct_row["password_hash"]
        assert new_hash.startswith("$argon2id$")
        assert new_hash != old_hash
        assert acct_row["must_change_password"] == 1

        failed_attempts = con.execute(
            "SELECT COUNT(*) FROM login_attempts WHERE normalized_username='soleadmin' AND succeeded=0"
        ).fetchone()[0]
        assert failed_attempts == 0

        notice = con.execute(
            "SELECT value FROM auth_meta WHERE key=?",
            (profiles._lockout_notice_key("soleadmin", "login:198.51.100.42"),),
        ).fetchone()
        assert notice is None

    # Active browser sessions revoked; personal API token preserved
    assert profiles.resolve_session(session_1) is None
    assert profiles.resolve_session(session_2) is None
    token_principal = profiles.authenticate_api_token(api_token)
    assert token_principal is not None
    assert token_principal["profile_id"] == admin["profile_id"]

    # Old password fails; new temporary password authenticates with must_change_password=True
    assert profiles.authenticate_local("SoleAdmin", initial_pw, "198.51.100.42") is None
    authed = profiles.authenticate_local("SoleAdmin", new_temp_pw, "198.51.100.42")
    assert authed is not None
    assert authed["id"] == admin["id"]
    assert authed["must_change_password"] is True

    # Audit log recorded without leaking plaintext password or hash
    log_messages = "\n".join(rec.getMessage() for rec in caplog.records)
    assert "Reset account password" in log_messages
    assert new_temp_pw not in log_messages
    assert new_hash not in log_messages


def test_cli_reset_password_stdin_and_generate_support_non_interactive_recovery(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
):
    db_path = _setup_auth_env(tmp_path, monkeypatch)
    profiles.initialize_auth()
    admin = profiles.create_first_admin("owner", _synthetic_secret("owner-init"))
    initialize(seed_demo=False)
    api_token = profiles.create_profile_api_token(admin["profile_id"], "sync-client")["token"]

    # 1. --password-stdin by account ID with CRLF line ending
    stdin_pw = _synthetic_secret("stdin-reset")
    monkeypatch.setattr(sys, "stdin", io.StringIO(f"{stdin_pw}\r\n"))
    auth_admin.main(["reset-password", admin["id"], "--confirm", "--password-stdin"])
    out, err = capsys.readouterr()
    assert err == ""
    assert "Reset password for account owner" in out
    assert stdin_pw not in out
    authed = profiles.authenticate_local("owner", stdin_pw, "198.51.100.10")
    assert authed is not None
    assert authed["must_change_password"] is True

    # 2. --password-stdin with empty stdin fails cleanly
    monkeypatch.setattr(sys, "stdin", io.StringIO("\n"))
    with pytest.raises(SystemExit) as empty_exc:
        auth_admin.main(["reset-password", "owner", "--confirm", "--password-stdin"])
    assert empty_exc.value.code == 1
    assert "no password provided on stdin" in capsys.readouterr().err.lower()

    # 3. --generate prints one-time temporary password once to stdout and never logs it
    session_id, _ = profiles.create_session(admin["id"])
    _seed_lockout("owner", "198.51.100.55")
    with caplog.at_level(logging.WARNING):
        auth_admin.main(["reset-password", "owner", "--confirm", "--generate"])
    gen_out, gen_err = capsys.readouterr()
    assert gen_err == ""
    assert "Reset password for account owner" in gen_out
    pw_lines = [
        line.removeprefix("Temporary password: ").strip()
        for line in gen_out.splitlines()
        if line.startswith("Temporary password: ")
    ]
    assert len(pw_lines) == 1
    generated_pw = pw_lines[0]
    assert len(generated_pw) >= 12
    assert profiles.resolve_session(session_id) is None
    assert profiles.authenticate_api_token(api_token) is not None
    authed_gen = profiles.authenticate_local("owner", generated_pw, "198.51.100.55")
    assert authed_gen is not None
    assert authed_gen["must_change_password"] is True

    with profiles.auth_connect() as con:
        gen_hash = con.execute(
            "SELECT password_hash FROM accounts WHERE id=?", (admin["id"],)
        ).fetchone()["password_hash"]
    log_messages = "\n".join(rec.getMessage() for rec in caplog.records)
    assert generated_pw not in log_messages
    assert gen_hash not in log_messages

    # 4. Non-TTY subprocess execution for both --password-stdin and --generate
    env = {k: v for k, v in os.environ.items() if k != "AFTERWORD_SECRET_KEY"}
    env["AFTERWORD_DB"] = str(db_path)
    env["AFTERWORD_BACKUP_DIR"] = str(tmp_path / "backups")

    sub_pw = _synthetic_secret("subproc-stdin")
    sub_stdin = subprocess.run(
        [
            sys.executable,
            "-m",
            "afterword_engine.auth_admin",
            "reset-password",
            "owner",
            "--confirm",
            "--password-stdin",
        ],
        input=f"{sub_pw}\n",
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "Reset password for account owner" in sub_stdin.stdout
    assert sub_pw not in sub_stdin.stdout
    assert profiles.authenticate_local("owner", sub_pw, "198.51.100.60") is not None

    sub_gen = subprocess.run(
        [
            sys.executable,
            "-m",
            "afterword_engine.auth_admin",
            "reset-password",
            "owner",
            "--confirm",
            "--generate",
        ],
        stdin=subprocess.DEVNULL,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    sub_pw_lines = [
        line.removeprefix("Temporary password: ").strip()
        for line in sub_gen.stdout.splitlines()
        if line.startswith("Temporary password: ")
    ]
    assert len(sub_pw_lines) == 1
    assert profiles.authenticate_local("owner", sub_pw_lines[0], "198.51.100.61") is not None


def test_cli_reset_password_rejects_invalid_args_missing_registry_short_pw_unknown_sso_disabled_and_locked(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
):
    _setup_auth_env(tmp_path, monkeypatch)

    # 1. Missing identity registry database fails with exit code 1
    with pytest.raises(SystemExit) as missing_db_exc:
        auth_admin.main(["reset-password", "owner", "--confirm", "--generate"])
    assert missing_db_exc.value.code == 1
    assert "Identity registry database not found." in capsys.readouterr().err

    # Initialize registry with an admin, an SSO-only account, and a disabled account
    profiles.initialize_auth()
    owner = profiles.create_first_admin("owner", _synthetic_secret("owner-init"))
    sso_only = profiles.create_oidc_account(
        "https://idp.example", "sub-sso-only", "sso@example.test", "SSO Only"
    )
    disabled_user = profiles.create_account("disabledreader", _synthetic_secret("disabled-init"))
    profiles.set_account_status(disabled_user["id"], "disabled")

    # 2. Missing --confirm fails with non-zero exit code
    with pytest.raises(SystemExit) as no_confirm_exc:
        auth_admin.main(["reset-password", "owner", "--generate"])
    assert no_confirm_exc.value.code != 0
    assert "--confirm" in capsys.readouterr().err

    # 3. Plaintext password via CLI flag or extra positional argument is forbidden
    for forbidden_argv in (
        ["reset-password", "owner", "--confirm", "--password", "some-long-password-123"],
        ["reset-password", "owner", "some-long-password-123", "--confirm"],
        ["reset-password", "owner", "--confirm", "--password-stdin", "--generate"],
        ["reset-password", "   ", "--confirm", "--generate"],
    ):
        with pytest.raises(SystemExit) as bad_arg_exc:
            auth_admin.main(forbidden_argv)
        assert bad_arg_exc.value.code != 0
        assert capsys.readouterr().err != ""

    # 4. Short password (< 12 characters) fails with exit code 1 and clear stderr
    monkeypatch.setattr(sys, "stdin", io.StringIO("too-short\n"))
    with pytest.raises(SystemExit) as short_exc:
        auth_admin.main(["reset-password", "owner", "--confirm", "--password-stdin"])
    assert short_exc.value.code == 1
    assert "12 and 1024 characters" in capsys.readouterr().err

    # 5. Unknown target fails with exit code 1
    with pytest.raises(SystemExit) as unknown_exc:
        auth_admin.main(["reset-password", "does-not-exist", "--confirm", "--generate"])
    assert unknown_exc.value.code == 1
    assert "Account not found" in capsys.readouterr().err

    # 6. SSO-only account (has_local_username=0) is rejected without enrolling a local username
    with pytest.raises(SystemExit) as sso_exc:
        auth_admin.main(["reset-password", sso_only["id"], "--confirm", "--generate"])
    assert sso_exc.value.code == 1
    assert "SSO-only accounts" in capsys.readouterr().err
    sso_after = profiles.account_by_id(sso_only["id"])
    assert sso_after is not None
    assert sso_after["has_local_username"] is False

    # 7. Disabled account is rejected
    with pytest.raises(SystemExit) as disabled_exc:
        auth_admin.main(["reset-password", "disabledreader", "--confirm", "--generate"])
    assert disabled_exc.value.code == 1
    assert "Account not found" in capsys.readouterr().err

    # 8. Offline auth restore lock blocks CLI reset-password
    lock_path = backups.auth_restore_lock_path()
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            with pytest.raises(SystemExit) as locked_exc:
                auth_admin.main(["reset-password", owner["username"], "--confirm", "--generate"])
            assert locked_exc.value.code != 0
            assert capsys.readouterr().err != ""
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
