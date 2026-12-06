"""Verification of setup/bootstrap display names, profile & username controls, admin role controls, and CLI set-role."""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path
import uuid

from fastapi.testclient import TestClient
import pytest

from afterword_engine import auth_admin, backups, profiles
from afterword_engine.config import settings
from afterword_engine.database import initialize, row, transaction
from afterword_engine.main import app
from afterword_engine.tenancy import profile_scope


def _synthetic_input(label: str) -> str:
    return f"synthetic-{label}-{uuid.uuid4().hex}"


def _proxy_headers(service_secret: str, session_token: str | None = None, client_ip: str = "198.51.100.25") -> dict[str, str]:
    headers = {
        "x-bookward-service": service_secret,
        "x-bookward-client-ip": client_ip,
    }
    if session_token is not None:
        headers["x-bookward-session"] = session_token
    return headers


def _seed_profile_book(profile_id: str, title: str = "Station Eleven") -> int:
    with profile_scope(profile_id):
        initialize(seed_demo=False)
        with transaction() as con:
            cursor = con.execute(
                "INSERT INTO reads(title,author,rating,source) VALUES(?,?,?,?)",
                (title, "Emily St. John Mandel", 5.0, "manual"),
            )
            return int(cursor.lastrowid)


def _profile_read_count(profile_id: str) -> int:
    with profile_scope(profile_id):
        found = row("SELECT COUNT(*) AS n FROM reads")
        return int(found["n"] if found else 0)


def test_setup_and_bootstrap_accept_optional_display_name_and_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    svc_secret = _synthetic_input("svc")
    monkeypatch.setattr(settings, "service_secret", svc_secret)
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)

    # 1a. /auth/setup with custom display_name writes both accounts.display_name and profiles.display_name
    setup_db = tmp_path / "setup_custom.db"
    monkeypatch.setattr(settings, "db", str(setup_db))
    monkeypatch.setattr(settings, "auth_display_name", "")
    monkeypatch.delenv("AFTERWORD_AUTH_PASSWORD", raising=False)
    monkeypatch.delenv("AFTERWORD_AUTH_DISPLAY_NAME", raising=False)

    admin_cred = _synthetic_input("setup-admin")
    with TestClient(app) as client:
        res = client.post(
            "/auth/setup",
            headers=_proxy_headers(svc_secret),
            json={
                "username": "  owner  ",
                "display_name": "  Library Steward  ",
                "password": admin_cred,
            },
        )
        assert res.status_code == 200, res.text
        session_token = res.json()["session_token"]
        me = client.get("/auth/me", headers=_proxy_headers(svc_secret, session_token))
        assert me.status_code == 200
        assert me.json()["username"] == "owner"
        assert me.json()["display_name"] == "Library Steward"

    with profiles.auth_connect() as con:
        acct = con.execute("SELECT username,display_name FROM accounts WHERE profile_id='legacy'").fetchone()
        prof = con.execute("SELECT display_name FROM profiles WHERE id='legacy'").fetchone()
        assert acct["username"] == "owner"
        assert acct["display_name"] == "Library Steward"
        assert prof["display_name"] == "Library Steward"

    # 1b. /auth/setup with blank display_name falls back to trimmed username
    blank_db = tmp_path / "setup_blank.db"
    monkeypatch.setattr(settings, "db", str(blank_db))
    with TestClient(app) as client:
        res = client.post(
            "/auth/setup",
            headers=_proxy_headers(svc_secret),
            json={
                "username": "  curator  ",
                "display_name": "   ",
                "password": _synthetic_input("curator"),
            },
        )
        assert res.status_code == 200, res.text
        overlong = client.post(
            "/auth/setup",
            headers=_proxy_headers(svc_secret),
            json={
                "username": "second",
                "display_name": "x" * 161,
                "password": _synthetic_input("second"),
            },
        )
        assert overlong.status_code in {400, 403, 422}

    with profiles.auth_connect() as con:
        acct = con.execute("SELECT username,display_name FROM accounts WHERE profile_id='legacy'").fetchone()
        prof = con.execute("SELECT display_name FROM profiles WHERE id='legacy'").fetchone()
        assert acct["username"] == "curator"
        assert acct["display_name"] == "curator"
        assert prof["display_name"] == "curator"

    # 1c. initialize_auth() legacy bootstrap supports AFTERWORD_AUTH_DISPLAY_NAME and blank fallback
    boot_db = tmp_path / "boot_custom.db"
    monkeypatch.setattr(settings, "db", str(boot_db))
    monkeypatch.setenv("AFTERWORD_AUTH_USERNAME", "  bootadmin  ")
    monkeypatch.setenv("AFTERWORD_AUTH_DISPLAY_NAME", "  Bootstrap Keeper  ")
    monkeypatch.setenv("AFTERWORD_AUTH_PASSWORD", _synthetic_input("boot"))
    profiles.initialize_auth()
    with profiles.auth_connect() as con:
        acct = con.execute("SELECT username,display_name FROM accounts WHERE profile_id='legacy'").fetchone()
        prof = con.execute("SELECT display_name FROM profiles WHERE id='legacy'").fetchone()
        assert acct["username"] == "bootadmin"
        assert acct["display_name"] == "Bootstrap Keeper"
        assert prof["display_name"] == "Bootstrap Keeper"

    boot_fallback_db = tmp_path / "boot_fallback.db"
    monkeypatch.setattr(settings, "db", str(boot_fallback_db))
    monkeypatch.setenv("AFTERWORD_AUTH_USERNAME", "  bootplain  ")
    monkeypatch.setenv("AFTERWORD_AUTH_DISPLAY_NAME", "   ")
    monkeypatch.setenv("AFTERWORD_AUTH_PASSWORD", _synthetic_input("boot-plain"))
    profiles.initialize_auth()
    with profiles.auth_connect() as con:
        acct = con.execute("SELECT username,display_name FROM accounts WHERE profile_id='legacy'").fetchone()
        prof = con.execute("SELECT display_name FROM profiles WHERE id='legacy'").fetchone()
        assert acct["username"] == "bootplain"
        assert acct["display_name"] == "bootplain"
        assert prof["display_name"] == "bootplain"


def test_patch_account_profile_updates_and_clears_display_name_without_rotating_sessions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    svc_secret = _synthetic_input("svc")
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.setattr(settings, "service_secret", svc_secret)
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)

    profiles.initialize_auth()
    admin = profiles.create_first_admin("owner", _synthetic_input("owner"), "Initial Owner")
    initialize(seed_demo=False)

    reader = profiles.create_account("alice", _synthetic_input("alice-temp"), "Alice Reader")
    profiles.update_password(reader["id"], _synthetic_input("alice-personal"))
    sso_reader = profiles.create_oidc_account("https://idp.example", "sub-sso-1", "", "")

    session_a, _ = profiles.create_session(reader["id"])
    session_b, _ = profiles.create_session(reader["id"])
    sso_session, _ = profiles.create_session(sso_reader["id"], auth_method="oidc")

    forced_user = profiles.create_account("forced", _synthetic_input("forced-temp"), "Forced User")
    forced_session, _ = profiles.create_session(forced_user["id"])

    with TestClient(app) as client:
        # Forced-password accounts are blocked from profile edits until password is changed
        blocked = client.patch(
            "/auth/account/profile",
            headers=_proxy_headers(svc_secret, forced_session),
            json={"display_name": "Blocked Name"},
        )
        assert blocked.status_code == 403
        assert blocked.json()["code"] == "must_change_password"

        # Validation rejects control characters and >160 characters
        ctrl_res = client.patch(
            "/auth/account/profile",
            headers=_proxy_headers(svc_secret, session_a),
            json={"display_name": "Bad\x07Name"},
        )
        assert ctrl_res.status_code == 400

        # Update display_name without password prompt; both sessions stay active
        upd = client.patch(
            "/auth/account/profile",
            headers=_proxy_headers(svc_secret, session_a),
            json={"display_name": "  Alice M.  "},
        )
        assert upd.status_code == 200, upd.text
        assert upd.json() == {
            "updated": True,
            "display_name": "Alice M.",
            "profile_display_name": "Alice M.",
        }
        assert "session_token" not in upd.json()

        for tok in (session_a, session_b):
            sess = client.get("/auth/me", headers=_proxy_headers(svc_secret, tok))
            assert sess.status_code == 200
            assert sess.json()["display_name"] == "Alice M."

        # Clearing display_name sets accounts.display_name='' and profiles.display_name=username
        cleared = client.patch(
            "/auth/account/profile",
            headers=_proxy_headers(svc_secret, session_b),
            json={"display_name": "   "},
        )
        assert cleared.status_code == 200
        assert cleared.json() == {
            "updated": True,
            "display_name": "",
            "profile_display_name": "alice",
        }

        # Clearing display_name on an SSO-only account falls back profiles.display_name to 'SSO user'
        sso_cleared = client.patch(
            "/auth/account/profile",
            headers=_proxy_headers(svc_secret, sso_session),
            json={"display_name": ""},
        )
        assert sso_cleared.status_code == 200
        assert sso_cleared.json() == {
            "updated": True,
            "display_name": "",
            "profile_display_name": "SSO user",
        }

    assert admin["display_name"] == "Initial Owner"


def test_sso_local_username_enrollment_replaces_sso_placeholder_and_preserves_custom_oidc_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    svc_secret = _synthetic_input("svc")
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.setattr(settings, "service_secret", svc_secret)
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)

    profiles.initialize_auth()
    profiles.create_first_admin("owner", _synthetic_input("owner"))
    initialize(seed_demo=False)

    # Default SSO account without OIDC name/email gets 'SSO user'
    sso_default = profiles.create_oidc_account("https://idp.example", "sub-default", "", "")
    assert sso_default["display_name"] == "SSO user"
    default_session, _ = profiles.create_session(sso_default["id"], auth_method="oidc")
    profiles.mark_session_enrollment_verified(default_session)

    # Custom OIDC display name is preserved on enrollment
    sso_custom = profiles.create_oidc_account(
        "https://idp.example", "sub-custom", "casey@example.test", "Casey Custom"
    )
    assert sso_custom["display_name"] == "Casey Custom"
    custom_session, _ = profiles.create_session(sso_custom["id"], auth_method="oidc")
    profiles.mark_session_enrollment_verified(custom_session)

    with TestClient(app) as client:
        enrolled_default = client.post(
            "/auth/password/change",
            headers=_proxy_headers(svc_secret, default_session),
            json={
                "username": "alice",
                "current_password": "",
                "new_password": _synthetic_input("alice-pw"),
            },
        )
        assert enrolled_default.status_code == 200, enrolled_default.text
        payload_default = enrolled_default.json()
        assert payload_default["username"] == "alice"
        assert payload_default["has_local_username"] is True
        assert payload_default["display_name"] == "alice"

        enrolled_custom = client.post(
            "/auth/password/change",
            headers=_proxy_headers(svc_secret, custom_session),
            json={
                "username": "casey",
                "current_password": "",
                "new_password": _synthetic_input("casey-pw"),
            },
        )
        assert enrolled_custom.status_code == 200, enrolled_custom.text
        payload_custom = enrolled_custom.json()
        assert payload_custom["username"] == "casey"
        assert payload_custom["display_name"] == "Casey Custom"

    with profiles.auth_connect() as con:
        row_default_acct = con.execute(
            "SELECT display_name FROM accounts WHERE id=?", (sso_default["id"],)
        ).fetchone()
        row_default_prof = con.execute(
            "SELECT display_name FROM profiles WHERE id=?", (sso_default["profile_id"],)
        ).fetchone()
        assert row_default_acct["display_name"] == "alice"
        assert row_default_prof["display_name"] == "alice"

        row_custom_acct = con.execute(
            "SELECT display_name FROM accounts WHERE id=?", (sso_custom["id"],)
        ).fetchone()
        row_custom_prof = con.execute(
            "SELECT display_name FROM profiles WHERE id=?", (sso_custom["profile_id"],)
        ).fetchone()
        assert row_custom_acct["display_name"] == "Casey Custom"
        assert row_custom_prof["display_name"] == "Casey Custom"


def test_step_up_username_rename_validates_migrates_lockouts_rotates_sessions_and_preserves_tokens(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    svc_secret = _synthetic_input("svc")
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.setattr(settings, "service_secret", svc_secret)
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)

    profiles.initialize_auth()
    owner_pw = _synthetic_input("owner")
    profiles.create_first_admin("owner", owner_pw)
    initialize(seed_demo=False)

    alice_pw = _synthetic_input("alice")
    alice = profiles.create_account("alice", _synthetic_input("alice-init"), "")
    profiles.update_password(alice["id"], alice_pw)
    _seed_profile_book(alice["profile_id"], "Piranesi")
    api_tok = profiles.create_profile_api_token(alice["profile_id"], "koreader")["token"]

    bob_pw = _synthetic_input("bob")
    bob = profiles.create_account("BobReader", _synthetic_input("bob-init"), "Bob")
    profiles.update_password(bob["id"], bob_pw)

    sso_only = profiles.create_oidc_account("https://idp.example", "sub-only", "", "Only SSO")
    sso_session, _ = profiles.create_session(sso_only["id"], auth_method="oidc")

    session_1, _ = profiles.create_session(alice["id"])
    session_2, _ = profiles.create_session(alice["id"])

    # Seed failed login attempts and lockout notice under normalized username 'alice'
    with TestClient(app) as client:
        bad_login = client.post(
            "/auth/login",
            headers=_proxy_headers(svc_secret, client_ip="203.0.113.77"),
            json={"username": "alice", "password": _synthetic_input("wrong-login")},
        )
        assert bad_login.status_code == 401

    with profiles.auth_connect() as con:
        con.execute(
            "INSERT INTO auth_meta(key,value) VALUES(?,?)",
            (profiles._lockout_notice_key("alice", "login:203.0.113.77"), "2099-01-01T00:00:00+00:00"),
        )

    with TestClient(app) as client:
        # SSO-only account without local username cannot call /auth/account/username
        sso_attempt = client.post(
            "/auth/account/username",
            headers=_proxy_headers(svc_secret, sso_session),
            json={"username": "newname", "current_password": ""},
        )
        assert sso_attempt.status_code == 400

        # Wrong step-up password rejected with 401
        wrong_pw = client.post(
            "/auth/account/username",
            headers=_proxy_headers(svc_secret, session_1),
            json={"username": "alicia", "current_password": _synthetic_input("wrong-stepup")},
        )
        assert wrong_pw.status_code == 401

        # Case-insensitive collision with BobReader returns 409
        collision = client.post(
            "/auth/account/username",
            headers=_proxy_headers(svc_secret, session_1),
            json={"username": "bobreader", "current_password": alice_pw},
        )
        assert collision.status_code == 409

        # oidc: prefix rejected with 400
        oidc_prefix = client.post(
            "/auth/account/username",
            headers=_proxy_headers(svc_secret, session_1),
            json={"username": "oidc:alice", "current_password": alice_pw},
        )
        assert oidc_prefix.status_code == 400

        # Case-only update on the SAME account succeeds ('alice' -> 'Alice')
        case_only = client.post(
            "/auth/account/username",
            headers=_proxy_headers(svc_secret, session_1),
            json={"username": "Alice", "current_password": alice_pw},
        )
        assert case_only.status_code == 200, case_only.text
        rotated_1 = case_only.json()["session_token"]
        assert case_only.json()["username"] == "Alice"
        assert profiles.resolve_session(session_1) is None
        assert profiles.resolve_session(session_2) is None

        # Full rename ('Alice' -> 'alicia') migrates lockout rows + notices, rotates session, preserves data & token
        renamed = client.post(
            "/auth/account/username",
            headers=_proxy_headers(svc_secret, rotated_1),
            json={"username": "alicia", "current_password": alice_pw},
        )
        assert renamed.status_code == 200, renamed.text
        rotated_2 = renamed.json()["session_token"]
        assert renamed.json()["username"] == "alicia"
        assert profiles.resolve_session(rotated_1) is None
        assert profiles.resolve_session(rotated_2) is not None

        # Login works under new username and fails under old username
        old_login = client.post(
            "/auth/login",
            headers=_proxy_headers(svc_secret),
            json={"username": "alice", "password": alice_pw},
        )
        assert old_login.status_code == 401
        new_login = client.post(
            "/auth/login",
            headers=_proxy_headers(svc_secret),
            json={"username": "ALICIA", "password": alice_pw},
        )
        assert new_login.status_code == 200

    # Reading history and bkw_ API token remain intact
    assert _profile_read_count(alice["profile_id"]) == 1
    token_principal = profiles.authenticate_api_token(api_tok)
    assert token_principal is not None
    assert token_principal["profile_id"] == alice["profile_id"]
    assert profiles.account_by_id(alice["id"])["username"] == "alicia"

    with profiles.auth_connect() as con:
        old_attempts = con.execute(
            "SELECT COUNT(*) FROM login_attempts WHERE normalized_username='alice'"
        ).fetchone()[0]
        migrated_ip_attempts = con.execute(
            "SELECT COUNT(*) FROM login_attempts WHERE normalized_username='alicia' AND remote_address='203.0.113.77' AND succeeded=0"
        ).fetchone()[0]
        old_notice = con.execute(
            "SELECT value FROM auth_meta WHERE key=?",
            (profiles._lockout_notice_key("alice", "login:203.0.113.77"),),
        ).fetchone()
        new_notice = con.execute(
            "SELECT value FROM auth_meta WHERE key=?",
            (profiles._lockout_notice_key("alicia", "login:203.0.113.77"),),
        ).fetchone()
        prof = con.execute(
            "SELECT display_name FROM profiles WHERE id=?", (alice["profile_id"],)
        ).fetchone()
        assert old_attempts == 1  # Only the post-rename failed login attempt on 'alice'
        assert migrated_ip_attempts == 1
        assert old_notice is None
        assert new_notice is not None
        assert prof["display_name"] == "alicia"
        assert bob["id"] != alice["id"]


def test_admin_role_endpoint_and_cli_set_role_enforce_guards_and_preserve_profile_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
):
    svc_secret = _synthetic_input("svc")
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    monkeypatch.setattr(settings, "backup_dir", str(tmp_path / "backups"))
    monkeypatch.setattr(settings, "service_secret", svc_secret)
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)

    profiles.initialize_auth()
    owner_pw = _synthetic_input("owner")
    owner = profiles.create_first_admin("owner", owner_pw, "Bootstrap Owner")
    initialize(seed_demo=False)
    _seed_profile_book(owner["profile_id"], "The Left Hand of Darkness")
    owner_api_tok = profiles.create_profile_api_token(owner["profile_id"], "owner-cli")["token"]

    sso_user = profiles.create_oidc_account(
        "https://idp.example", "sub-admin-handoff", "steward@example.test", "SSO Steward"
    )
    _seed_profile_book(sso_user["profile_id"], "Kindred")
    sso_api_tok = profiles.create_profile_api_token(sso_user["profile_id"], "sso-cli")["token"]
    assert sso_user["role"] == "user"

    owner_session, _ = profiles.create_session(owner["id"])
    sso_session, _ = profiles.create_session(sso_user["id"], auth_method="oidc")
    profiles.mark_session_enrollment_verified(sso_session)

    with TestClient(app) as client:
        # Sole active administrator cannot demote self via API
        sole_demote = client.put(
            f"/admin/accounts/{owner['id']}/role",
            headers=_proxy_headers(svc_secret, owner_session),
            json={
                "role": "user",
                "current_password": owner_pw,
                "confirm_username": "owner",
            },
        )
        assert sole_demote.status_code == 400
        assert "retain an active administrator" in sole_demote.json()["detail"]

        # Step-up password verification is required to promote SSO reader to admin
        bad_pw_promote = client.put(
            f"/admin/accounts/{sso_user['id']}/role",
            headers=_proxy_headers(svc_secret, owner_session),
            json={"role": "admin", "current_password": _synthetic_input("wrong")},
        )
        assert bad_pw_promote.status_code == 401

        # Promote SSO reader to admin; SSO user's existing session stays active and gains admin access
        promoted = client.put(
            f"/admin/accounts/{sso_user['id']}/role",
            headers=_proxy_headers(svc_secret, owner_session),
            json={"role": "admin", "current_password": owner_pw},
        )
        assert promoted.status_code == 200, promoted.text
        assert promoted.json()["role"] == "admin"
        assert promoted.json()["previous_role"] == "user"
        assert promoted.json()["revoked_sessions"] == 0

        sso_admin_check = client.get("/admin/accounts", headers=_proxy_headers(svc_secret, sso_session))
        assert sso_admin_check.status_code == 200

        # Demoting another admin requires matching confirm_username
        missing_confirm = client.put(
            f"/admin/accounts/{owner['id']}/role",
            headers=_proxy_headers(svc_secret, sso_session),
            json={"role": "user", "current_password": ""},
        )
        assert missing_confirm.status_code == 400
        assert "confirm demoting this administrator" in missing_confirm.json()["detail"]

        # Owner self-demotes after handoff: old session revoked, new reader session issued
        self_demote = client.put(
            f"/admin/accounts/{owner['id']}/role",
            headers=_proxy_headers(svc_secret, owner_session),
            json={
                "role": "user",
                "current_password": owner_pw,
                "confirm_username": "owner",
            },
        )
        assert self_demote.status_code == 200, self_demote.text
        demote_body = self_demote.json()
        assert demote_body["role"] == "user"
        assert demote_body["previous_role"] == "admin"
        assert demote_body["revoked_sessions"] >= 1
        assert "session_token" in demote_body
        assert profiles.resolve_session(owner_session) is None
        rotated_reader_session = demote_body["session_token"]
        assert profiles.resolve_session(rotated_reader_session)["role"] == "user"

        # Demoted owner can no longer access /admin/accounts
        denied = client.get("/admin/accounts", headers=_proxy_headers(svc_secret, rotated_reader_session))
        assert denied.status_code == 403

    # CLI set-role requires --confirm
    with pytest.raises(SystemExit) as unconfirmed_exc:
        auth_admin.main(["set-role", "owner", "admin"])
    assert unconfirmed_exc.value.code != 0
    capsys.readouterr()

    # CLI set-role fails closed on sole active admin demotion
    with pytest.raises(SystemExit) as sole_cli_exc:
        auth_admin.main(["set-role", sso_user["id"], "user", "--confirm"])
    assert sole_cli_exc.value.code == 1
    err_out = capsys.readouterr().err
    assert "retain an active administrator" in err_out

    # CLI set-role promotes owner back to admin and logs audit message
    with caplog.at_level(logging.WARNING):
        auth_admin.main(["set-role", "owner", "admin", "--confirm"])
    out = capsys.readouterr().out
    assert "Updated account owner" in out
    assert "from user to admin" in out
    assert any("Updated account role" in rec.message for rec in caplog.records)

    # CLI set-role demotes SSO admin by account ID and revokes their active browser session
    auth_admin.main(["set-role", sso_user["id"], "user", "--confirm"])
    demote_out = capsys.readouterr().out
    assert "from admin to user" in demote_out
    assert "revoked 1 active sessions" in demote_out
    assert profiles.resolve_session(sso_session) is None

    # CLI set-role fails closed if an offline restore lock is held
    import fcntl

    lock_path = backups.auth_restore_lock_path()
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            with pytest.raises(SystemExit) as locked_exc:
                auth_admin.main(["set-role", "owner", "admin", "--confirm"])
            assert locked_exc.value.code != 0
            capsys.readouterr()
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)

    # Profile reading data and bkw_ API tokens remain intact across all promotions and demotions
    assert _profile_read_count(owner["profile_id"]) == 1
    assert _profile_read_count(sso_user["profile_id"]) == 1
    assert profiles.authenticate_api_token(owner_api_tok) is not None
    assert profiles.authenticate_api_token(sso_api_tok) is not None
