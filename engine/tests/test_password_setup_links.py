import hashlib
import threading
import uuid
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from afterword_engine import backups, database, profiles
from afterword_engine.config import settings
from afterword_engine.main import app


def _setup_env(tmp_path, monkeypatch):
    db_path = tmp_path / "afterword.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    profiles.invalidate_auth_caches(clear_all=True)
    profiles.initialize_auth()
    return db_path


def _admin_headers(client: TestClient):
    cred = f"AdminPass-{uuid.uuid4().hex}"
    setup = client.post(
        "/auth/setup",
        json={"username": "owner", "display_name": "Owner", "password": cred},
    )
    assert setup.status_code == 200, setup.text
    token = setup.json()["session_token"]
    return {"x-bookward-session": token}, cred


def test_initialize_auth_migrates_existing_db_without_losing_accounts_or_sessions(tmp_path, monkeypatch):
    db_path = tmp_path / "legacy-auth.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    profiles.invalidate_auth_caches(clear_all=True)
    profiles.initialize_auth()
    admin = profiles.create_first_admin("owner", f"AdminPass-{uuid.uuid4().hex}")
    session_token, _ = profiles.create_session(admin["id"])

    # Simulate an older auth database without password_setup_tokens.
    with profiles.auth_connect() as con:
        con.execute("DROP TABLE password_setup_tokens")
        tables = {
            row[0]
            for row in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        assert "password_setup_tokens" not in tables

    profiles.initialize_auth()

    with profiles.auth_connect() as con:
        tables = {
            row[0]
            for row in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        assert "password_setup_tokens" in tables
    assert profiles.account_by_id(admin["id"]) is not None
    assert profiles.resolve_session(session_token) is not None


def test_passwordless_invite_creation_lookup_and_redemption(tmp_path, monkeypatch):
    _setup_env(tmp_path, monkeypatch)
    with TestClient(app) as client:
        headers, _ = _admin_headers(client)

        created = client.post(
            "/admin/accounts",
            json={"username": "maya", "display_name": "Maya Reader", "role": "user"},
            headers=headers,
        )
        assert created.status_code == 200, created.text
        body = created.json()
        assert body["username"] == "maya"
        assert body["display_name"] == "Maya Reader"
        assert body["status"] == "active"
        setup_link = body["setup_link"]
        raw_token = setup_link["token"]
        assert setup_link["purpose"] == "invite"
        assert setup_link["expires_at"]
        assert len(raw_token) >= 32

        # Profile database must be initialized.
        assert database.profile_database_path(body["profile_id"]).exists()

        # Only SHA-256 hash is stored in SQLite, never plaintext token.
        expected_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
        with profiles.auth_connect() as con:
            row = con.execute(
                "SELECT token_hash, purpose, used_at, revoked_at FROM password_setup_tokens WHERE account_id=?",
                (body["id"],),
            ).fetchone()
            assert row is not None
            assert row["token_hash"] == expected_hash
            assert row["token_hash"] != raw_token
            assert row["purpose"] == "invite"
            assert row["used_at"] is None
            assert row["revoked_at"] is None
            acct_row = con.execute(
                "SELECT password_hash, must_change_password FROM accounts WHERE id=?",
                (body["id"],),
            ).fetchone()
            assert acct_row["password_hash"] is None
            assert acct_row["must_change_password"] == 0

        # Accounts list exposes pending link metadata and has_password without leaking token or hash.
        listed = client.get("/admin/accounts", headers=headers)
        assert listed.status_code == 200
        maya = next(a for a in listed.json()["accounts"] if a["id"] == body["id"])
        assert maya["has_password"] is False
        assert maya["pending_setup_link"]["purpose"] == "invite"
        assert maya["pending_setup_link"]["expires_at"] == setup_link["expires_at"]
        assert raw_token not in listed.text
        assert expected_hash not in listed.text

        # Public GET validates the token and sets no-store + no-referrer headers.
        inspected = client.get(f"/auth/setup-link/{raw_token}")
        assert inspected.status_code == 200, inspected.text
        assert inspected.headers.get("cache-control") == "no-store"
        assert inspected.headers.get("referrer-policy") == "no-referrer"
        assert inspected.json()["valid"] is True
        assert inspected.json()["username"] == "maya"
        assert inspected.json()["purpose"] == "invite"

        # Short password rejected (12-1024 char policy).
        too_short = client.post(f"/auth/setup-link/{raw_token}", json={"password": "short"})
        assert too_short.status_code == 422

        # Valid redemption sets password, consumes token, clears must_change_password, opens session.
        new_cred = f"ReaderPass-{uuid.uuid4().hex}"
        redeemed = client.post(f"/auth/setup-link/{raw_token}", json={"password": new_cred})
        assert redeemed.status_code == 200, redeemed.text
        assert redeemed.headers.get("cache-control") == "no-store"
        assert redeemed.headers.get("referrer-policy") == "no-referrer"
        redeem_data = redeemed.json()
        assert redeem_data["session_token"]
        assert redeem_data["account"]["username"] == "maya"
        assert redeem_data["account"]["must_change_password"] is False

        # Session works immediately without forced password change.
        me = client.get("/auth/me", headers={"x-bookward-session": redeem_data["session_token"]})
        assert me.status_code == 200
        assert me.json()["username"] == "maya"
        assert me.json()["must_change_password"] is False

        # Reusing consumed token fails with 410 and does not change the password.
        reused = client.post(
            f"/auth/setup-link/{raw_token}",
            json={"password": f"OtherPass-{uuid.uuid4().hex}"},
        )
        assert reused.status_code == 410
        assert reused.json()["code"] == "used"

        # Original password still authenticates, and accounts list now reports has_password=True.
        login = client.post("/auth/login", json={"username": "maya", "password": new_cred})
        assert login.status_code == 200
        listed_after = client.get("/admin/accounts", headers=headers)
        assert listed_after.status_code == 200
        maya_after = next(a for a in listed_after.json()["accounts"] if a["id"] == body["id"])
        assert maya_after["has_password"] is True


def test_reissue_invite_for_uninitialized_account_preserves_invite_purpose_without_reauth(
    tmp_path, monkeypatch
):
    _setup_env(tmp_path, monkeypatch)
    with TestClient(app) as client:
        headers, _ = _admin_headers(client)

        created = client.post(
            "/admin/accounts",
            json={"username": "nora", "display_name": "Nora", "role": "user"},
            headers=headers,
        )
        assert created.status_code == 200
        account_id = created.json()["id"]
        first_token = created.json()["setup_link"]["token"]

        # Reissuing a link for an uninitialized account does NOT require current_password
        # and infers purpose="invite".
        reissued = client.post(f"/admin/accounts/{account_id}/setup-link", headers=headers)
        assert reissued.status_code == 200, reissued.text
        reissue_body = reissued.json()
        assert reissue_body["purpose"] == "invite"
        assert reissue_body["token"] != first_token

        # Prior unused invite link is revoked; new invite link is valid with purpose="invite".
        stale = client.get(f"/auth/setup-link/{first_token}")
        assert stale.status_code == 410
        assert stale.json()["code"] == "revoked"

        inspected = client.get(f"/auth/setup-link/{reissue_body['token']}")
        assert inspected.status_code == 200
        assert inspected.json()["purpose"] == "invite"


def test_reset_link_revokes_sessions_and_prior_links_and_supports_revoke_endpoint(tmp_path, monkeypatch):
    _setup_env(tmp_path, monkeypatch)
    with TestClient(app) as client:
        headers, admin_cred = _admin_headers(client)

        created = client.post(
            "/admin/accounts",
            json={"username": "alex", "display_name": "Alex", "role": "user"},
            headers=headers,
        )
        assert created.status_code == 200
        account_id = created.json()["id"]
        invite_token = created.json()["setup_link"]["token"]

        # Redeem invite so Alex has an active session.
        first_cred = f"FirstPass-{uuid.uuid4().hex}"
        redeem = client.post(f"/auth/setup-link/{invite_token}", json={"password": first_cred})
        assert redeem.status_code == 200
        alex_session = redeem.json()["session_token"]
        assert client.get("/auth/me", headers={"x-bookward-session": alex_session}).status_code == 200

        # Missing or wrong admin password is rejected without revoking Alex's session.
        missing_pw = client.post(f"/admin/accounts/{account_id}/setup-link", headers=headers)
        assert missing_pw.status_code in (400, 401)
        wrong_pw = client.post(
            f"/admin/accounts/{account_id}/setup-link",
            json={"current_password": f"WrongPass-{uuid.uuid4().hex}"},
            headers=headers,
        )
        assert wrong_pw.status_code in (400, 401)
        assert client.get("/auth/me", headers={"x-bookward-session": alex_session}).status_code == 200

        # Admin issues reset link with current_password -> active session is revoked.
        reset1 = client.post(
            f"/admin/accounts/{account_id}/setup-link",
            json={"current_password": admin_cred},
            headers=headers,
        )
        assert reset1.status_code == 200, reset1.text
        token1 = reset1.json()["token"]
        assert reset1.json()["purpose"] == "reset"
        assert client.get("/auth/me", headers={"x-bookward-session": alex_session}).status_code == 401

        # Issuing a second reset link revokes the first unused reset link.
        reset2 = client.post(
            f"/admin/accounts/{account_id}/setup-link",
            json={"current_password": admin_cred},
            headers=headers,
        )
        assert reset2.status_code == 200
        token2 = reset2.json()["token"]
        assert token2 != token1

        stale = client.get(f"/auth/setup-link/{token1}")
        assert stale.status_code == 410
        assert stale.json()["code"] == "revoked"
        assert client.get(f"/auth/setup-link/{token2}").status_code == 200

        # Admin revokes pending link explicitly.
        revoked = client.delete(f"/admin/accounts/{account_id}/setup-link", headers=headers)
        assert revoked.status_code == 200
        assert revoked.json()["revoked"] is True
        assert revoked.json()["revoked_count"] == 1

        after_revoke = client.post(
            f"/auth/setup-link/{token2}",
            json={"password": f"SecondPass-{uuid.uuid4().hex}"},
        )
        assert after_revoke.status_code == 410
        assert after_revoke.json()["code"] == "revoked"

        # Self-reset is forbidden.
        me = client.get("/auth/me", headers=headers).json()
        self_reset = client.post(f"/admin/accounts/{me['id']}/setup-link", headers=headers)
        assert self_reset.status_code == 400


def test_expired_token_and_concurrent_single_use_redemption(tmp_path, monkeypatch):
    _setup_env(tmp_path, monkeypatch)
    invited = profiles.create_account("sam", password=None, display_name="Sam", role="user")
    raw_token = invited["setup_link"]["token"]
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()

    # Expired token is rejected without modifying password.
    past = profiles.iso(profiles.utc_now() - timedelta(minutes=5))
    with profiles.auth_connect() as con:
        con.execute(
            "UPDATE password_setup_tokens SET expires_at=? WHERE token_hash=?",
            (past, token_hash),
        )
    with pytest.raises(profiles.SetupTokenError) as exc_info:
        profiles.redeem_password_setup_token(raw_token, f"ValidPass-{uuid.uuid4().hex}")
    assert exc_info.value.code == "expired"

    # Issue a fresh link and race two concurrent redemptions.
    fresh = profiles.issue_password_setup_link(invited["id"], purpose="invite")
    fresh_token = fresh["token"]
    barrier = threading.Barrier(2)
    results: list[tuple[str, str]] = []
    lock = threading.Lock()

    def worker(label: str):
        cred = f"RacePass-{label}-{uuid.uuid4().hex}"
        barrier.wait()
        try:
            profiles.redeem_password_setup_token(fresh_token, cred, remote_address="198.51.100.10")
            with lock:
                results.append(("ok", cred))
        except profiles.SetupTokenError as err:
            with lock:
                results.append((err.code, cred))

    t1 = threading.Thread(target=worker, args=("one",))
    t2 = threading.Thread(target=worker, args=("two",))
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    successes = [r for r in results if r[0] == "ok"]
    failures = [r for r in results if r[0] != "ok"]
    assert len(successes) == 1
    assert len(failures) == 1
    assert failures[0][0] == "used"
    # Winning password works; losing password does not.
    assert profiles.authenticate_local("sam", successes[0][1], "198.51.100.10") is not None
    assert profiles.authenticate_local("sam", failures[0][1], "198.51.100.10") is None


def test_setup_link_rate_limits_per_client_ip(tmp_path, monkeypatch):
    _setup_env(tmp_path, monkeypatch)
    svc_key = f"svc-{uuid.uuid4().hex}"
    monkeypatch.setattr(settings, "service_secret", svc_key)
    with TestClient(app) as client:
        service_headers = {"x-bookward-service": svc_key}
        for i in range(profiles.LOGIN_FAILURE_LIMIT):
            resp = client.get(
                f"/auth/setup-link/nonexistent-token-value-{i:04d}-abcdefghij",
                headers={**service_headers, "x-bookward-client-ip": "203.0.113.9"},
            )
            assert resp.status_code == 404, (i, resp.status_code)

        blocked = client.get(
            "/auth/setup-link/nonexistent-token-value-9999-abcdefghij",
            headers={**service_headers, "x-bookward-client-ip": "203.0.113.9"},
        )
        assert blocked.status_code == 429
        assert int(blocked.headers.get("retry-after", "0")) > 0

        # A different IP is not rate-limited.
        other_ip = client.get(
            "/auth/setup-link/nonexistent-token-value-9999-abcdefghij",
            headers={**service_headers, "x-bookward-client-ip": "198.51.100.22"},
        )
        assert other_ip.status_code == 404


def test_uvicorn_access_log_redacts_setup_link_tokens(caplog):
    import logging

    from afterword_engine.main import install_access_log_redaction

    install_access_log_redaction()
    install_access_log_redaction()  # idempotent
    access_logger = logging.getLogger("uvicorn.access")
    assert len([f for f in access_logger.filters if type(f).__name__ == "RedactSetupLinkTokensFilter"]) == 1

    access_logger.propagate = True
    if True:
        with caplog.at_level(logging.INFO, logger="uvicorn.access"):
            access_logger.info(
                '%s - "%s %s HTTP/%s" %d',
                "127.0.0.1:1234",
                "GET",
                "/auth/setup-link/secret-token_123?next=%2F",
                "1.1",
                200,
            )
            access_logger.info('%s - "%s %s HTTP/%s" %d', "127.0.0.1:1234", "GET", "/api/health", "1.1", 200)
    messages = [record.getMessage() for record in caplog.records]
    assert "secret-token_123" not in "\n".join(messages)
    assert "/auth/setup-link/[redacted]?next=%2F" in messages[0]
    assert "/api/health" in messages[1]


def test_setup_link_issuance_rejects_stale_password_state(tmp_path, monkeypatch):
    _setup_env(tmp_path, monkeypatch)
    invited = profiles.create_account("pending", password=None, role="user")
    account_id = invited["id"]
    with pytest.raises(ValueError, match="Account password state changed"):
        profiles.issue_password_setup_link(account_id, purpose="reset")

    profiles.redeem_password_setup_token(
        invited["setup_link"]["token"], f"ValidPass-{uuid.uuid4().hex}"
    )
    profiles.issue_password_setup_link(account_id, purpose="reset")
    with pytest.raises(ValueError, match="Account password state changed"):
        profiles.issue_password_setup_link(account_id, purpose="invite")

    with profiles.auth_connect() as connection:
        pending = connection.execute(
            "SELECT purpose FROM password_setup_tokens "
            "WHERE account_id=? AND used_at IS NULL AND revoked_at IS NULL",
            (account_id,),
        ).fetchall()
    assert [token["purpose"] for token in pending] == ["reset"]


def test_auth_restore_revokes_unredeemed_setup_links_and_blocks_resurrection(tmp_path, monkeypatch):
    _setup_env(tmp_path, monkeypatch)
    monkeypatch.setattr(settings, "backup_dir", str(tmp_path / "backups"))
    with TestClient(app) as client:
        headers, _ = _admin_headers(client)

        def _create_invited(uname: str):
            resp = client.post(
                "/admin/accounts",
                json={"username": uname, "display_name": uname.title(), "role": "user"},
                headers=headers,
            )
            assert resp.status_code == 200, resp.text
            return resp.json()

        pre_redeemed = _create_invited("pre-redeemed")
        pre_revoked = _create_invited("pre-revoked")
        post_redeemed = _create_invited("post-redeemed")
        post_revoked = _create_invited("post-revoked")
        still_pending = _create_invited("still-pending")

        pre_redeemed_token = pre_redeemed["setup_link"]["token"]
        pre_revoked_token = pre_revoked["setup_link"]["token"]
        post_redeemed_token = post_redeemed["setup_link"]["token"]
        post_revoked_token = post_revoked["setup_link"]["token"]
        still_pending_token = still_pending["setup_link"]["token"]

        # Redeem one link and revoke another BEFORE taking the snapshot.
        assert (
            client.post(
                f"/auth/setup-link/{pre_redeemed_token}",
                json={"password": f"PreCred-{uuid.uuid4().hex}"},
            ).status_code
            == 200
        )
        assert (
            client.delete(
                f"/admin/accounts/{pre_revoked['id']}/setup-link", headers=headers
            ).status_code
            == 200
        )

        with profiles.auth_connect() as con:
            pre_redeemed_before = con.execute(
                "SELECT used_at, revoked_at FROM password_setup_tokens WHERE token_hash=?",
                (hashlib.sha256(pre_redeemed_token.encode("utf-8")).hexdigest(),),
            ).fetchone()
            pre_revoked_before = con.execute(
                "SELECT used_at, revoked_at FROM password_setup_tokens WHERE token_hash=?",
                (hashlib.sha256(pre_revoked_token.encode("utf-8")).hexdigest(),),
            ).fetchone()
        assert pre_redeemed_before["used_at"] is not None
        assert pre_redeemed_before["revoked_at"] is None
        assert pre_revoked_before["revoked_at"] is not None

        snapshot = backups.create_auth_backup()

        # After the snapshot: redeem one link and revoke another.
        assert (
            client.post(
                f"/auth/setup-link/{post_redeemed_token}",
                json={"password": f"PostCred-{uuid.uuid4().hex}"},
            ).status_code
            == 200
        )
        assert (
            client.delete(
                f"/admin/accounts/{post_revoked['id']}/setup-link", headers=headers
            ).status_code
            == 200
        )

    # Offline restore runs with the engine stopped.
    restored = backups.restore_auth_backup(snapshot["id"])
    assert restored == {
        "restored": True,
        "sessions_revoked": True,
        "api_tokens_revoked": True,
        "feed_tokens_revoked": True,
        "setup_links_revoked": True,
    }

    # Pre-snapshot redeemed link keeps its used_at timestamp and stays unusable ("used").
    with profiles.auth_connect() as con:
        pre_redeemed_after = con.execute(
            "SELECT used_at, revoked_at FROM password_setup_tokens WHERE token_hash=?",
            (hashlib.sha256(pre_redeemed_token.encode("utf-8")).hexdigest(),),
        ).fetchone()
        pre_revoked_after = con.execute(
            "SELECT used_at, revoked_at FROM password_setup_tokens WHERE token_hash=?",
            (hashlib.sha256(pre_revoked_token.encode("utf-8")).hexdigest(),),
        ).fetchone()
        for tok in (post_redeemed_token, post_revoked_token, still_pending_token):
            row = con.execute(
                "SELECT used_at, revoked_at FROM password_setup_tokens WHERE token_hash=?",
                (hashlib.sha256(tok.encode("utf-8")).hexdigest(),),
            ).fetchone()
            assert row is not None
            assert row["used_at"] is None
            assert row["revoked_at"] is not None

    assert pre_redeemed_after["used_at"] == pre_redeemed_before["used_at"]
    assert pre_redeemed_after["revoked_at"] is None
    assert pre_revoked_after["revoked_at"] == pre_revoked_before["revoked_at"]

    # None of the links can be redeemed via POST /auth/setup-link/{token} after restart.
    with TestClient(app) as client:
        resp_used = client.post(
            f"/auth/setup-link/{pre_redeemed_token}",
            json={"password": f"Attempt-{uuid.uuid4().hex}"},
        )
        assert resp_used.status_code == 410
        assert resp_used.json()["code"] == "used"

        for tok in (pre_revoked_token, post_redeemed_token, post_revoked_token, still_pending_token):
            resp = client.post(
                f"/auth/setup-link/{tok}",
                json={"password": f"Attempt-{uuid.uuid4().hex}"},
            )
            assert resp.status_code == 410
            assert resp.json()["code"] == "revoked"
            assert "session_token" not in resp.json()


def test_disable_and_reenable_revokes_pending_invite_setup_link(tmp_path, monkeypatch):
    _setup_env(tmp_path, monkeypatch)
    with TestClient(app) as client:
        headers, _ = _admin_headers(client)

        created = client.post(
            "/admin/accounts",
            json={"username": "claire", "display_name": "Claire", "role": "user"},
            headers=headers,
        )
        assert created.status_code == 200, created.text
        account_id = created.json()["id"]
        invite_token = created.json()["setup_link"]["token"]

        listed_before = client.get("/admin/accounts", headers=headers)
        assert listed_before.status_code == 200
        claire_before = next(a for a in listed_before.json()["accounts"] if a["id"] == account_id)
        assert claire_before["pending_setup_link"]["purpose"] == "invite"

        disabled = client.put(
            f"/admin/accounts/{account_id}/status",
            json={"status": "disabled"},
            headers=headers,
        )
        assert disabled.status_code == 200, disabled.text

        listed_disabled = client.get("/admin/accounts", headers=headers)
        assert listed_disabled.status_code == 200
        claire_disabled = next(
            a for a in listed_disabled.json()["accounts"] if a["id"] == account_id
        )
        assert claire_disabled["pending_setup_link"] is None

        # Pre-disable invite link is revoked while disabled.
        inspect_disabled = client.get(f"/auth/setup-link/{invite_token}")
        assert inspect_disabled.status_code == 410
        assert inspect_disabled.json()["code"] == "revoked"

        # Re-enable the account; the pre-disable invite link must stay revoked.
        reenabled = client.put(
            f"/admin/accounts/{account_id}/status",
            json={"status": "active"},
            headers=headers,
        )
        assert reenabled.status_code == 200, reenabled.text

        listed_reenabled = client.get("/admin/accounts", headers=headers)
        assert listed_reenabled.status_code == 200
        claire_reenabled = next(
            a for a in listed_reenabled.json()["accounts"] if a["id"] == account_id
        )
        assert claire_reenabled["pending_setup_link"] is None

        inspect_after = client.get(f"/auth/setup-link/{invite_token}")
        assert inspect_after.status_code == 410
        assert inspect_after.json()["code"] == "revoked"

        redeem_after = client.post(
            f"/auth/setup-link/{invite_token}",
            json={"password": f"Attempt-{uuid.uuid4().hex}"},
        )
        assert redeem_after.status_code == 410
        assert redeem_after.json()["code"] == "revoked"
        assert "session_token" not in redeem_after.json()

        # Re-issuing a new invite link after re-enabling works and can be redeemed.
        reissued = client.post(f"/admin/accounts/{account_id}/setup-link", headers=headers)
        assert reissued.status_code == 200, reissued.text
        new_token = reissued.json()["token"]
        assert reissued.json()["purpose"] == "invite"
        redeemed = client.post(
            f"/auth/setup-link/{new_token}",
            json={"password": f"ValidPass-{uuid.uuid4().hex}"},
        )
        assert redeemed.status_code == 200, redeemed.text

        # Disabling an account with no pending setup links succeeds cleanly.
        disable_again = client.put(
            f"/admin/accounts/{account_id}/status",
            json={"status": "disabled"},
            headers=headers,
        )
        assert disable_again.status_code == 200, disable_again.text


def test_disable_and_reenable_revokes_pending_reset_link_and_preserves_prior_timestamps(
    tmp_path, monkeypatch
):
    _setup_env(tmp_path, monkeypatch)
    with TestClient(app) as client:
        headers, admin_cred = _admin_headers(client)

        created = client.post(
            "/admin/accounts",
            json={"username": "devon", "display_name": "Devon", "role": "user"},
            headers=headers,
        )
        assert created.status_code == 200, created.text
        account_id = created.json()["id"]
        used_invite_token = created.json()["setup_link"]["token"]

        # Redeem invite so the account has a used setup token row.
        redeemed = client.post(
            f"/auth/setup-link/{used_invite_token}",
            json={"password": f"InitialPass-{uuid.uuid4().hex}"},
        )
        assert redeemed.status_code == 200, redeemed.text

        # Issue a reset link and explicitly revoke it so the account has a pre-revoked row.
        first_reset = client.post(
            f"/admin/accounts/{account_id}/setup-link",
            json={"current_password": admin_cred},
            headers=headers,
        )
        assert first_reset.status_code == 200, first_reset.text
        prior_revoked_token = first_reset.json()["token"]
        revoke_resp = client.delete(f"/admin/accounts/{account_id}/setup-link", headers=headers)
        assert revoke_resp.status_code == 200, revoke_resp.text

        # Issue a second reset link that remains pending before disable.
        second_reset = client.post(
            f"/admin/accounts/{account_id}/setup-link",
            json={"current_password": admin_cred},
            headers=headers,
        )
        assert second_reset.status_code == 200, second_reset.text
        pending_reset_token = second_reset.json()["token"]
        assert second_reset.json()["purpose"] == "reset"

        used_hash = hashlib.sha256(used_invite_token.encode("utf-8")).hexdigest()
        prior_revoked_hash = hashlib.sha256(prior_revoked_token.encode("utf-8")).hexdigest()
        pending_reset_hash = hashlib.sha256(pending_reset_token.encode("utf-8")).hexdigest()

        with profiles.auth_connect() as con:
            used_before = con.execute(
                "SELECT used_at, revoked_at FROM password_setup_tokens WHERE token_hash=?",
                (used_hash,),
            ).fetchone()
            prior_revoked_before = con.execute(
                "SELECT used_at, revoked_at FROM password_setup_tokens WHERE token_hash=?",
                (prior_revoked_hash,),
            ).fetchone()
            pending_before = con.execute(
                "SELECT used_at, revoked_at FROM password_setup_tokens WHERE token_hash=?",
                (pending_reset_hash,),
            ).fetchone()
        assert used_before["used_at"] is not None
        assert used_before["revoked_at"] is None
        assert prior_revoked_before["revoked_at"] is not None
        assert pending_before["used_at"] is None
        assert pending_before["revoked_at"] is None

        # Disable and re-enable via set_account_status.
        profiles.set_account_status(account_id, "disabled")
        disabled_account = next(a for a in profiles.accounts_list() if a["id"] == account_id)
        assert disabled_account["pending_setup_link"] is None

        profiles.set_account_status(account_id, "active")
        reenabled_account = next(a for a in profiles.accounts_list() if a["id"] == account_id)
        assert reenabled_account["pending_setup_link"] is None

        # Verify database timestamps: pending row is revoked, used/prior-revoked rows are untouched.
        with profiles.auth_connect() as con:
            used_after = con.execute(
                "SELECT used_at, revoked_at FROM password_setup_tokens WHERE token_hash=?",
                (used_hash,),
            ).fetchone()
            prior_revoked_after = con.execute(
                "SELECT used_at, revoked_at FROM password_setup_tokens WHERE token_hash=?",
                (prior_revoked_hash,),
            ).fetchone()
            pending_after = con.execute(
                "SELECT used_at, revoked_at FROM password_setup_tokens WHERE token_hash=?",
                (pending_reset_hash,),
            ).fetchone()
        assert used_after["used_at"] == used_before["used_at"]
        assert used_after["revoked_at"] is None
        assert prior_revoked_after["revoked_at"] == prior_revoked_before["revoked_at"]
        assert pending_after["used_at"] is None
        assert pending_after["revoked_at"] is not None

        # Pre-disable reset link returns 410 revoked on GET and POST even after re-enable.
        inspect_reset = client.get(f"/auth/setup-link/{pending_reset_token}")
        assert inspect_reset.status_code == 410
        assert inspect_reset.json()["code"] == "revoked"

        redeem_reset = client.post(
            f"/auth/setup-link/{pending_reset_token}",
            json={"password": f"AttemptReset-{uuid.uuid4().hex}"},
        )
        assert redeem_reset.status_code == 410
        assert redeem_reset.json()["code"] == "revoked"
        assert "session_token" not in redeem_reset.json()

        # Previously used invite link still reports 410 used.
        inspect_used = client.get(f"/auth/setup-link/{used_invite_token}")
        assert inspect_used.status_code == 410
        assert inspect_used.json()["code"] == "used"

        # Issuing a fresh reset link after re-enabling works normally.
        fresh_reset = client.post(
            f"/admin/accounts/{account_id}/setup-link",
            json={"current_password": admin_cred},
            headers=headers,
        )
        assert fresh_reset.status_code == 200, fresh_reset.text
        fresh_redeem = client.post(
            f"/auth/setup-link/{fresh_reset.json()['token']}",
            json={"password": f"FreshResetPass-{uuid.uuid4().hex}"},
        )
        assert fresh_redeem.status_code == 200, fresh_redeem.text

