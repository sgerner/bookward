from __future__ import annotations

import logging
import uuid
from datetime import timedelta

from fastapi.testclient import TestClient

from afterword_engine import profiles
from afterword_engine.config import settings
from afterword_engine.main import app


def _init_env(tmp_path, monkeypatch):
    db_path = tmp_path / "afterword.db"
    backup_dir = tmp_path / "backups"
    monkeypatch.setattr(settings, "db", str(db_path))
    monkeypatch.setattr(settings, "backup_dir", str(backup_dir))
    monkeypatch.setattr(settings, "service_secret", "")
    profiles.initialize_auth()


def test_accounts_list_computes_active_session_count_and_last_active_at(tmp_path, monkeypatch):
    _init_env(tmp_path, monkeypatch)
    admin = profiles.create_first_admin("owner", f"cred-{uuid.uuid4().hex}")
    reader = profiles.create_account("maya", f"cred-{uuid.uuid4().hex}", display_name="Maya Chen")
    never_used = profiles.create_account("newbie", f"cred-{uuid.uuid4().hex}", display_name="New Reader")

    # Active sessions for Maya
    s1, _ = profiles.create_session(
        reader["id"], client_label="Safari on iPhone", auth_method="password", client_address="192.168.1.42"
    )
    s2, _ = profiles.create_session(
        reader["id"], client_label="Chrome on macOS", auth_method="password", client_address="192.168.1.99"
    )
    # Revoked session should NOT count as active
    s_revoked, _ = profiles.create_session(reader["id"], client_label="Old iPad")
    profiles.revoke_session(s_revoked)

    # Expired session should NOT count as active
    s_expired, _ = profiles.create_session(reader["id"], client_label="Expired Browser")
    expired_info = profiles.resolve_session(s_expired)
    assert expired_info is not None
    past = profiles.iso(profiles.utc_now() - timedelta(hours=2))
    with profiles.auth_connect() as con:
        con.execute(
            "UPDATE auth_sessions SET idle_expires_at=? WHERE session_id=?",
            (past, expired_info["session_id"]),
        )

    # Mismatched auth_version session should NOT count as active
    s_stale_ver, _ = profiles.create_session(reader["id"], client_label="Stale Version")
    stale_ver_info = profiles.resolve_session(s_stale_ver)
    assert stale_ver_info is not None
    with profiles.auth_connect() as con:
        con.execute(
            "UPDATE auth_sessions SET auth_version=auth_version-1 WHERE session_id=?",
            (stale_ver_info["session_id"],),
        )

    # Admin has 1 active session
    admin_tok, _ = profiles.create_session(admin["id"], client_label="Admin Laptop")
    assert profiles.resolve_session(admin_tok) is not None
    assert profiles.resolve_session(s1) is not None
    assert profiles.resolve_session(s2) is not None

    listed = {item["id"]: item for item in profiles.accounts_list()}
    assert listed[admin["id"]]["active_session_count"] == 1
    assert listed[admin["id"]]["last_active_at"] is not None
    assert listed[reader["id"]]["active_session_count"] == 2
    assert listed[reader["id"]]["last_active_at"] is not None
    assert listed[never_used["id"]]["active_session_count"] == 0
    assert listed[never_used["id"]]["last_active_at"] is None


def test_admin_session_endpoints_list_revoke_single_and_revoke_all_with_step_up_and_audit(
    tmp_path, monkeypatch, caplog
):
    _init_env(tmp_path, monkeypatch)
    admin_cred = f"cred-{uuid.uuid4().hex}"
    reader_cred = f"cred-{uuid.uuid4().hex}"
    admin = profiles.create_first_admin("owner", admin_cred)
    reader = profiles.create_account("maya", reader_cred, display_name="Maya Chen")

    admin_tok, _ = profiles.create_session(admin["id"], client_label="Admin Desktop")
    # Age admin session beyond 10 minutes so step-up is required
    stale_created = profiles.iso(profiles.utc_now() - timedelta(minutes=20))
    admin_info = profiles.resolve_session(admin_tok)
    assert admin_info is not None
    with profiles.auth_connect() as con:
        con.execute(
            "UPDATE auth_sessions SET created_at=?, enrollment_verified_at=NULL WHERE session_id=?",
            (stale_created, admin_info["session_id"]),
        )

    reader_phone, _ = profiles.create_session(
        reader["id"],
        client_label="Safari on iPhone",
        auth_method="password",
        client_address="192.168.1.44",
    )
    reader_mac, _ = profiles.create_session(
        reader["id"],
        client_label="Chrome on macOS",
        auth_method="password",
        client_address="192.168.1.55",
    )
    reader_ipad, _ = profiles.create_session(
        reader["id"],
        client_label="Firefox on iPad",
        auth_method="oidc",
        client_address="10.0.0.17",
    )

    with TestClient(app) as client:
        # Non-admin gets 403
        non_admin_res = client.get(
            f"/admin/accounts/{reader['id']}/sessions",
            headers={"x-bookward-session": reader_phone},
        )
        assert non_admin_res.status_code == 403

        # Unknown account gets 404
        missing_res = client.get(
            "/admin/accounts/nonexistent-id/sessions",
            headers={"x-bookward-session": admin_tok},
        )
        assert missing_res.status_code == 404

        # Admin lists Maya's active sessions with masked ip_prefix
        list_res = client.get(
            f"/admin/accounts/{reader['id']}/sessions",
            headers={"x-bookward-session": admin_tok},
        )
        assert list_res.status_code == 200
        sessions = list_res.json()["sessions"]
        assert len(sessions) == 3
        by_label = {item["client_label"]: item for item in sessions}
        assert by_label["Safari on iPhone"]["ip_prefix"] == "192.168.1.0/24"
        assert by_label["Firefox on iPad"]["auth_method"] == "oidc"
        assert by_label["Firefox on iPad"]["ip_prefix"] == "10.0.0.0/24"
        for entry in sessions:
            assert "token_hash" not in entry
            assert "192.168.1.44" not in str(entry)

        # Self-lockout guard rejects revoking admin's own sessions via /admin
        self_revoke = client.delete(
            f"/admin/accounts/{admin['id']}/sessions/{admin_info['session_id']}",
            headers={"x-bookward-session": admin_tok},
        )
        assert self_revoke.status_code == 400
        self_revoke_all = client.post(
            f"/admin/accounts/{admin['id']}/sessions/revoke-all",
            headers={"x-bookward-session": admin_tok},
        )
        assert self_revoke_all.status_code == 400

        # Unconfirmed stale admin session gets 401
        unconfirmed = client.delete(
            f"/admin/accounts/{reader['id']}/sessions/{by_label['Chrome on macOS']['session_id']}",
            headers={"x-bookward-session": admin_tok},
        )
        assert unconfirmed.status_code == 401
        unconfirmed_all = client.post(
            f"/admin/accounts/{reader['id']}/sessions/revoke-all",
            headers={"x-bookward-session": admin_tok},
        )
        assert unconfirmed_all.status_code == 401

        # Confirm once via POST /auth/reauth
        reauth_res = client.post(
            "/auth/reauth",
            headers={"x-bookward-session": admin_tok},
            json={"current_password": admin_cred},
        )
        assert reauth_res.status_code == 200

        # Revoke single device without re-sending password (within 10-minute window)
        caplog.clear()
        with caplog.at_level(logging.INFO, logger="afterword_engine.profiles"):
            revoke_one = client.delete(
                f"/admin/accounts/{reader['id']}/sessions/{by_label['Chrome on macOS']['session_id']}",
                headers={"x-bookward-session": admin_tok},
            )
        assert revoke_one.status_code == 200
        assert revoke_one.json()["revoked"] is True
        assert revoke_one.json()["client_label"] == "Chrome on macOS"
        assert any(
            "audit action=admin_revoke_session" in rec.message
            and f"actor_id={admin['id']}" in rec.message
            and f"target_id={reader['id']}" in rec.message
            for rec in caplog.records
        )

        # Revoked device is immediately 401; other devices remain active
        assert client.get("/auth/me", headers={"x-bookward-session": reader_mac}).status_code == 401
        assert client.get("/auth/me", headers={"x-bookward-session": reader_phone}).status_code == 200
        assert client.get("/auth/me", headers={"x-bookward-session": reader_ipad}).status_code == 200

        # Account list reflects decremented count (2)
        after_one = {item["id"]: item for item in profiles.accounts_list()}
        assert after_one[reader["id"]]["active_session_count"] == 2

        # Revoke all remaining sessions in the same 10-minute window
        caplog.clear()
        with caplog.at_level(logging.INFO, logger="afterword_engine.profiles"):
            revoke_all = client.post(
                f"/admin/accounts/{reader['id']}/sessions/revoke-all",
                headers={"x-bookward-session": admin_tok},
            )
        assert revoke_all.status_code == 200
        assert revoke_all.json()["revoked_count"] == 2
        assert any(
            "audit action=admin_revoke_all_sessions" in rec.message
            and f"actor_id={admin['id']}" in rec.message
            and f"target_id={reader['id']}" in rec.message
            and "revoked_count=2" in rec.message
            for rec in caplog.records
        )

        # All reader sessions are now 401, account stays active and password intact
        assert client.get("/auth/me", headers={"x-bookward-session": reader_phone}).status_code == 401
        assert client.get("/auth/me", headers={"x-bookward-session": reader_ipad}).status_code == 401
        refreshed_reader = profiles.account_by_id(reader["id"])
        assert refreshed_reader is not None
        assert refreshed_reader["status"] == "active"
        assert profiles.authenticate_local("maya", reader_cred, "127.0.0.1") is not None


def test_admin_session_revocation_supports_sso_only_admin_step_up(tmp_path, monkeypatch):
    _init_env(tmp_path, monkeypatch)
    sso_admin = profiles.create_oidc_account(
        "https://idp.example.test",
        "sub-admin-1",
        email="admin@example.test",
        display_name="SSO Admin",
    )
    with profiles.auth_connect() as con:
        con.execute("UPDATE accounts SET role='admin' WHERE id=?", (sso_admin["id"],))
    reader = profiles.create_account("bob", f"cred-{uuid.uuid4().hex}", display_name="Bob")

    sso_tok, _ = profiles.create_session(sso_admin["id"], auth_method="oidc")
    sso_info = profiles.resolve_session(sso_tok)
    assert sso_info is not None
    stale_created = profiles.iso(profiles.utc_now() - timedelta(minutes=20))
    with profiles.auth_connect() as con:
        con.execute(
            "UPDATE auth_sessions SET created_at=?, enrollment_verified_at=NULL WHERE session_id=?",
            (stale_created, sso_info["session_id"]),
        )

    reader_tok, _ = profiles.create_session(reader["id"], client_label="Reader Laptop")
    reader_info = profiles.resolve_session(reader_tok)
    assert reader_info is not None

    with TestClient(app) as client:
        # Stale SSO-only admin without recent SSO confirmation gets 401
        denied = client.delete(
            f"/admin/accounts/{reader['id']}/sessions/{reader_info['session_id']}",
            headers={"x-bookward-session": sso_tok},
        )
        assert denied.status_code == 401

        # After SSO enrollment confirmation, revocation succeeds
        assert profiles.mark_session_enrollment_verified(sso_tok) is True
        allowed = client.delete(
            f"/admin/accounts/{reader['id']}/sessions/{reader_info['session_id']}",
            headers={"x-bookward-session": sso_tok},
        )
        assert allowed.status_code == 200
        assert allowed.json()["revoked"] is True
        assert client.get("/auth/me", headers={"x-bookward-session": reader_tok}).status_code == 401
