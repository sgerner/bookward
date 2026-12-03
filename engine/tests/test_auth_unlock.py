"""Verification of account unlock filters, shared session reauthentication buckets, and CLI recovery."""

from __future__ import annotations

import hashlib
from pathlib import Path
import sqlite3
import uuid

from fastapi.testclient import TestClient
import pytest

from afterword_engine import auth_admin, profiles
from afterword_engine.config import settings
from afterword_engine.database import initialize
from afterword_engine.main import app
from afterword_engine.tenancy import profile_scope


def _synthetic_input(label: str) -> str:
    return f"synthetic-{label}-{uuid.uuid4().hex}"


def _login_payload(username: str, password_value: str) -> dict[str, str]:
    return {
        "username": username,
        "password": password_value,
    }


def _password_change_payload(
    current_password_value: str, new_password_value: str
) -> dict[str, str]:
    return {
        "current_password": current_password_value,
        "new_password": new_password_value,
    }


def _confirm_action_payload(
    action_confirm: str, current_password_value: str
) -> dict[str, str]:
    return {
        "confirm": action_confirm,
        "current_password": current_password_value,
    }


OWNER_INPUT = _synthetic_input("owner")
WRONG_INPUT = _synthetic_input("wrong")


@pytest.fixture()
def identity_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)
    profiles.initialize_auth()
    admin = profiles.create_first_admin("owner", OWNER_INPUT)
    initialize(seed_demo=False)
    return admin


def test_single_row_session_attempts_shared_reauth_and_legacy_schema_upgrade(
    identity_store, monkeypatch, tmp_path
):
    proxy_header_value = _synthetic_input("svc")
    monkeypatch.setattr(settings, "service_secret", proxy_header_value)
    reader_input = _synthetic_input("reader")
    next_input = _synthetic_input("next")

    reader = profiles.create_account("single-row-reader", reader_input)
    with profile_scope(reader["profile_id"]):
        initialize(seed_demo=False)
    session_1, _ = profiles.create_session(reader["id"])
    session_2, _ = profiles.create_session(reader["id"])
    session_1_hash = hashlib.sha256(session_1.encode()).hexdigest()
    admin_session, _ = profiles.create_session(identity_store["id"])

    with TestClient(app) as client:
        # Exercise shared _verify_account_confirmation across change_password, reset-history, and delete-account:
        # all 3 endpoints share the same session:<token_hash> and pwchange:<ip> bucket.
        reauth_calls = (
            (
                "POST",
                "/auth/password/change",
                _password_change_payload(WRONG_INPUT, next_input),
            ),
            (
                "POST",
                "/auth/account/reset-history",
                _confirm_action_payload("RESET", WRONG_INPUT),
            ),
            (
                "DELETE",
                "/auth/account",
                _confirm_action_payload("DELETE", WRONG_INPUT),
            ),
        )
        for idx in range(profiles.LOGIN_FAILURE_LIMIT):
            method, route_path, body = reauth_calls[idx % len(reauth_calls)]
            resp = client.request(
                method,
                route_path,
                json=body,
                headers={
                    "x-bookward-service": proxy_header_value,
                    "x-bookward-client-ip": "[::ffff:203.0.113.44]:51234",
                    "x-bookward-session": session_1,
                },
            )
            assert resp.status_code == 401

        with profiles.auth_connect() as con:
            stored = con.execute(
                "SELECT remote_address, session_bucket, succeeded FROM login_attempts "
                "WHERE normalized_username='single-row-reader'"
            ).fetchall()
        assert len(stored) == 10
        assert all(row["remote_address"] == "pwchange:203.0.113.44" for row in stored)
        assert all(row["session_bucket"] == f"session:{session_1_hash}" for row in stored)

        # Both session_1 (even from a new IP) and IP 203.0.113.44 (even on session_2) are rate-limited.
        assert (
            client.post(
                "/auth/password/change",
                json=_password_change_payload(reader_input, next_input),
                headers={
                    "x-bookward-service": proxy_header_value,
                    "x-bookward-client-ip": "198.51.100.200",
                    "x-bookward-session": session_1,
                },
            ).status_code
            == 429
        )
        assert (
            client.post(
                "/auth/password/change",
                json=_password_change_payload(reader_input, next_input),
                headers={
                    "x-bookward-service": proxy_header_value,
                    "x-bookward-client-ip": "203.0.113.44",
                    "x-bookward-session": session_2,
                },
            ).status_code
            == 429
        )

        # /admin/accounts reports 1 locked source and 10 failed attempts instead of 2 / 20.
        accounts = client.get(
            "/admin/accounts",
            headers={
                "x-bookward-service": proxy_header_value,
                "x-bookward-session": admin_session,
            },
        ).json()["accounts"]
        entry = next(item for item in accounts if item["id"] == reader["id"])
        assert entry["locked_bucket_count"] == 1
        assert entry["recent_failed_attempts"] == 10
        assert entry["lockout_retry_after_seconds"] > 0

    # Verify upgrade path on a pre-existing auth.sqlite3 without session_bucket column.
    legacy_db = tmp_path / "upgrade_test.sqlite"
    monkeypatch.setattr(settings, "db", str(legacy_db))
    legacy_auth = profiles.auth_path()
    with sqlite3.connect(legacy_auth) as con:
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
            CREATE TABLE auth_transactions (
                state_hash TEXT PRIMARY KEY,
                csrf_hash TEXT NOT NULL,
                nonce TEXT NOT NULL,
                code_verifier TEXT NOT NULL,
                purpose TEXT NOT NULL CHECK(purpose IN ('login','link','enroll')),
                account_id TEXT REFERENCES accounts(id) ON DELETE CASCADE,
                session_hash TEXT,
                expires_at TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE login_attempts (
                id INTEGER PRIMARY KEY,
                normalized_username TEXT NOT NULL,
                remote_address TEXT NOT NULL,
                succeeded INTEGER NOT NULL CHECK(succeeded IN (0,1)),
                attempted_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            INSERT INTO login_attempts(normalized_username, remote_address, succeeded, attempted_at)
            VALUES ('legacy-user', 'session:deadbeef', 0, '2026-11-29T00:00:00+00:00');
            """
        )
    profiles.initialize_auth()
    with profiles.auth_connect() as con:
        cols = {row[1] for row in con.execute("PRAGMA table_info(login_attempts)")}
        assert "session_bucket" in cols
        indexes = {
            row[1] for row in con.execute("PRAGMA index_list(login_attempts)")
        }
        assert "idx_login_attempts_session_lookup" in indexes
        assert "idx_login_attempts_attempted_at" in indexes
        upgraded = con.execute(
            "SELECT session_bucket FROM login_attempts WHERE normalized_username='legacy-user'"
        ).fetchone()
        assert upgraded["session_bucket"] == "session:deadbeef"


def test_auth_admin_unlock_ip_formats_cidrs_paired_sessions_and_exit_codes(
    identity_store, monkeypatch, capsys
):
    proxy_header_value = _synthetic_input("svc")
    monkeypatch.setattr(settings, "service_secret", proxy_header_value)
    reader_input = _synthetic_input("cli-reader")
    reader = profiles.create_account("cli-unlock-reader", reader_input)
    with profile_scope(reader["profile_id"]):
        initialize(seed_demo=False)

    with TestClient(app) as client:
        # 1) Raw IPv6, ::ffff: IPv4-mapped, ip:port, /24 CIDR, and /48 CIDR login unlocks:
        cases = [
            ("2001:db8::42", "2001:0DB8:0000:0000:0000:0000:0000:0042"),
            ("203.0.113.51", "::ffff:203.0.113.51"),
            ("203.0.113.52", "203.0.113.52:54321"),
            ("203.0.113.99", "203.0.113.0/24"),
            ("2001:db8:abcd:1234::9", "2001:db8:abcd::/48"),
        ]
        for request_ip, cli_ip in cases:
            headers = {
                "x-bookward-service": proxy_header_value,
                "x-bookward-client-ip": request_ip,
            }
            for _ in range(profiles.LOGIN_FAILURE_LIMIT):
                assert (
                    client.post(
                        "/auth/login",
                        json=_login_payload("cli-unlock-reader", WRONG_INPUT),
                        headers=headers,
                    ).status_code
                    == 401
                )
            assert (
                client.post(
                    "/auth/login",
                    json=_login_payload("cli-unlock-reader", reader_input),
                    headers=headers,
                ).status_code
                == 429
            )
            capsys.readouterr()
            auth_admin.main(["unlock", "cli-unlock-reader", "--ip", cli_ip])
            out = capsys.readouterr().out
            assert "Unlocked account cli-unlock-reader" in out
            recovered = client.post(
                "/auth/login",
                json=_login_payload("cli-unlock-reader", reader_input),
                headers=headers,
            )
            assert recovered.status_code == 200

        # 2) Paired session_bucket + lockout_notice cleared when unlocking /account lockout by CIDR:
        active_session, _ = profiles.create_session(reader["id"])
        acct_headers = {
            "x-bookward-service": proxy_header_value,
            "x-bookward-client-ip": "198.51.100.73",
            "x-bookward-session": active_session,
        }
        for _ in range(profiles.LOGIN_FAILURE_LIMIT):
            assert (
                client.post(
                    "/auth/account/reset-history",
                    json=_confirm_action_payload("RESET", WRONG_INPUT),
                    headers=acct_headers,
                ).status_code
                == 401
            )
        assert (
            client.post(
                "/auth/account/reset-history",
                json=_confirm_action_payload("RESET", reader_input),
                headers=acct_headers,
            ).status_code
            == 429
        )
        auth_admin.main(["unlock", "cli-unlock-reader", "--ip", "198.51.100.0/24"])
        assert (
            client.post(
                "/auth/account/reset-history",
                json=_confirm_action_payload("RESET", reader_input),
                headers=acct_headers,
            ).status_code
            == 200
        )

        # 3) --sessions clears only session lockouts while leaving public login IP lockouts intact:
        login_headers = {
            "x-bookward-service": proxy_header_value,
            "x-bookward-client-ip": "198.51.100.88",
        }
        for _ in range(profiles.LOGIN_FAILURE_LIMIT):
            assert (
                client.post(
                    "/auth/login",
                    json=_login_payload("cli-unlock-reader", WRONG_INPUT),
                    headers=login_headers,
                ).status_code
                == 401
            )
            assert (
                client.post(
                    "/auth/account/reset-history",
                    json=_confirm_action_payload("RESET", WRONG_INPUT),
                    headers=acct_headers,
                ).status_code
                == 401
            )
        auth_admin.main(["unlock", "cli-unlock-reader", "--sessions"])
        assert (
            client.post(
                "/auth/account/reset-history",
                json=_confirm_action_payload("RESET", reader_input),
                headers=acct_headers,
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/auth/login",
                json=_login_payload("cli-unlock-reader", reader_input),
                headers=login_headers,
            ).status_code
            == 429
        )

        # 4) Exit code 1 with shared-bucket guidance when 0 rows match and ENGINE_SERVICE_SECRET is unset:
        monkeypatch.setattr(settings, "service_secret", "")
        monkeypatch.delenv("ENGINE_SERVICE_SECRET", raising=False)
        capsys.readouterr()
        with pytest.raises(SystemExit) as zero_match_exc:
            auth_admin.main(["unlock", "cli-unlock-reader", "--ip", "203.0.113.250"])
        assert zero_match_exc.value.code == 1
        err_out = capsys.readouterr().err
        assert "ENGINE_SERVICE_SECRET" in err_out
        assert "peer IP bucket" in err_out

        # 5) Exit code 2 on invalid --ip syntax or conflicting flags:
        for bad_args in (
            ["unlock", "cli-unlock-reader", "--ip", "not-an-ip"],
            ["unlock", "cli-unlock-reader", "--ip", "203.0.113.0/16"],
            ["unlock", "cli-unlock-reader", "--ip", "2001:db8::/64"],
            ["unlock", "cli-unlock-reader", "--ip", "203.0.113.1:99999"],
            ["unlock", "cli-unlock-reader", "--sessions", "--ip", "203.0.113.1"],
        ):
            with pytest.raises(SystemExit) as syntax_exc:
                auth_admin.main(bad_args)
            assert syntax_exc.value.code == 2
