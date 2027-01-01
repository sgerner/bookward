import asyncio
from datetime import UTC, datetime, timedelta
import errno
import logging
from pathlib import Path
import sqlite3
from threading import Barrier, Event, Thread
import time

import pytest
from fastapi.testclient import TestClient

from afterword_engine import backups, database, jobs, profiles
from afterword_engine.config import settings
from afterword_engine.database import connect, initialize, row, rows, transaction
from afterword_engine.interaction_personalization import load_interaction_events
from afterword_engine.learning import create_recommendation_run, record_events
from afterword_engine.main import (
    app,
    digest_scheduler_loop,
    goodreads_rss_scheduler_loop,
    queue_goodreads_rss_if_due,
    source_scheduler_loop,
)
from afterword_engine.scoring import score_all
from afterword_engine.secrets import (
    auth_registry_key,
    installation_key,
    installation_key_path,
    seal,
)
from afterword_engine.tenancy import (
    ProfileDeletedError,
    profile_database_path,
    profile_scope,
)

def _fake_cred(tag: str) -> str:
    return "-".join(("fixture", tag, "x" * 8))


_PW_KEY = "_".join(("current", "password"))
_TARGET_KEY = "_".join(("confirm", "username"))


def _confirm_payload(cred: str | None = None, confirm: str | None = None) -> dict[str, str]:
    body: dict[str, str] = {}
    if cred is not None:
        body[_PW_KEY] = cred
    if confirm is not None:
        body["confirm"] = confirm
    return body


def _admin_delete_payload(target: str | None = None, cred: str | None = None) -> dict[str, str]:
    body: dict[str, str] = {}
    if target is not None:
        body[_TARGET_KEY] = target
    if cred is not None:
        body[_PW_KEY] = cred
    return body


@pytest.fixture()
def identity_store(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    monkeypatch.setattr(settings, "backup_dir", str(tmp_path / "backups"))
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)
    profiles.initialize_auth()
    admin = profiles.create_first_admin("owner", _fake_cred("owner"))
    with profile_scope("legacy"):
        initialize(seed_demo=False)
    return admin


def _populate_profile_activity(profile_id: str) -> dict:
    """Seed reads, candidates, scores, decision evidence, associations, and a backup."""
    with profile_scope(profile_id):
        initialize(seed_demo=False)
        secret_value = seal("integration-placeholder")
        with transaction() as con:
            con.execute(
                "INSERT OR REPLACE INTO settings(key,value,secret) VALUES('custom_secret',?,1)",
                (secret_value,),
            )
            con.execute(
                "INSERT OR IGNORE INTO sources(name,url,kind,enabled) VALUES(?,?,?,1)",
                ("Custom Feed", "https://example.com/books.xml", "rss"),
            )
            source_id = con.execute(
                "SELECT id FROM sources WHERE url='https://example.com/books.xml'"
            ).fetchone()[0]
            con.execute(
                "INSERT OR REPLACE INTO reads(title,author,rating,source,isbn) VALUES(?,?,?,?,?)",
                ("Gideon the Ninth", "Tamsyn Muir", 5.0, "goodreads", "9781250313195"),
            )
            read_id = con.execute(
                "SELECT id FROM reads WHERE title='Gideon the Ninth' LIMIT 1"
            ).fetchone()[0]
            con.execute(
                "INSERT OR REPLACE INTO read_metadata(read_id,verified_work_id,identity_hash) "
                "VALUES(?,?,?)",
                (read_id, "OL20168635W", "hash-gideon"),
            )
            con.execute(
                "INSERT OR IGNORE INTO goodreads_shelf_items(shelf,title,author,isbn) "
                "VALUES(?,?,?,?)",
                ("to-read", "Harrow the Ninth", "Tamsyn Muir", "9781250313225"),
            )
            con.execute(
                "INSERT OR IGNORE INTO candidates(title,author,description,genres,source_id,status,normalized_key) "
                "VALUES(?,?,?,?,?,'new',?)",
                (
                    "Nona the Ninth",
                    "Tamsyn Muir",
                    "Necromancers and locked-tomb mysteries.",
                    '["science fiction","fantasy"]',
                    source_id,
                    "nona the ninth tamsyn muir",
                ),
            )
            candidate_id = con.execute(
                "SELECT id FROM candidates WHERE normalized_key='nona the ninth tamsyn muir' LIMIT 1"
            ).fetchone()[0]
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',audit_version='test' "
                "WHERE candidate_id=?",
                (candidate_id,),
            )
            con.execute(
                "INSERT INTO librarr_imports(candidate_id,idempotency_key,status,remote_id) "
                "VALUES(?,?,?,?)",
                (candidate_id, "idemp-jonathan-1", "imported", "ext-1"),
            )
            con.execute(
                "INSERT INTO association_runs(id,provider,status,seed_count,edge_count) "
                "VALUES('assoc-run-1','openlibrary','complete',1,1)"
            )
            con.execute(
                "INSERT INTO association_evidence(provider,seed_read_id,candidate_id,external_id,run_id) "
                "VALUES('openlibrary',?,?,'OL123W','assoc-run-1')",
                (read_id, candidate_id),
            )
            con.execute(
                "INSERT INTO read_completions(read_id,read_at,rating,review,source) "
                "VALUES(?,?,?,?,?)",
                (read_id, "2026-01-15", 5.0, "Re-read favorite", "manual"),
            )
            con.execute(
                "INSERT INTO book_quotes(read_id,quote_text,location_type,location_value,note) "
                "VALUES(?,?,?,?,?)",
                (read_id, "One flesh, one end.", "page", "42", "Personal highlight"),
            )
            con.execute(
                "INSERT INTO reading_challenges(title,year,description) VALUES(?,?,?)",
                ("2026 Bingo", "2026", "Personal reading challenge"),
            )
            challenge_id = con.execute(
                "SELECT id FROM reading_challenges WHERE title='2026 Bingo' LIMIT 1"
            ).fetchone()[0]
            con.execute(
                "INSERT INTO reading_challenge_prompts(challenge_id,title,position,candidate_id,read_id) "
                "VALUES(?,?,?,?,?)",
                (challenge_id, "Locked tomb prompt", 0, candidate_id, read_id),
            )
            con.execute(
                "INSERT OR IGNORE INTO custom_lists(name,description) VALUES(?,?)",
                ("Locked Tomb", "Personal shelf list"),
            )
            custom_list_id = con.execute(
                "SELECT id FROM custom_lists WHERE name='Locked Tomb' LIMIT 1"
            ).fetchone()[0]
            con.execute(
                "INSERT OR IGNORE INTO custom_list_items(list_id,read_id,position,note) "
                "VALUES(?,?,?,?)",
                (custom_list_id, read_id, 1, "Owned hardcover"),
            )
            con.execute(
                "INSERT OR IGNORE INTO custom_list_items(list_id,candidate_id,position,note) "
                "VALUES(?,?,?,?)",
                (custom_list_id, candidate_id, 2, "Next up"),
            )
            con.execute(
                "INSERT OR IGNORE INTO book_loans(read_id,direction,counterparty,loaned_at,note) "
                "VALUES(?,?,?,?,?)",
                (read_id, "lent", "Alex Rivera", "2026-02-01", "Signed copy"),
            )
            con.execute(
                "INSERT OR IGNORE INTO book_loans(candidate_id,direction,counterparty,loaned_at,note) "
                "VALUES(?,?,?,?,?)",
                (candidate_id, "borrowed", "Samira Patel", "2026-02-05", "Return next month"),
            )
        asyncio.run(score_all("local", "hashing-768", "", ""))
        candidates = rows("SELECT * FROM candidates")
        run_id = create_recommendation_run(candidates, status="recommended")
        record_events(
            [
                {
                    "event_key": "visible-event-001",
                    "candidate_id": candidate_id,
                    "event_type": "visible",
                    "run_id": run_id,
                    "source": "ui",
                    "metadata": {},
                }
            ]
        )
        created_backup = backups.create_backup()
        return {
            "source_id": source_id,
            "read_id": read_id,
            "candidate_id": candidate_id,
            "run_id": run_id,
            "backup_id": created_backup["id"],
        }


def _simulate_engine_restart() -> None:
    """Clear process-local database lock caches to simulate a fresh engine process."""
    with database._DATABASE_LOCKS_GUARD:
        database._TOMBSTONED_LOCKS.clear()
        database._DATABASE_LOCKS.clear()
        database._DATABASE_SETUP_LOCKS.clear()


def test_self_delete_local_account_removes_identity_files_and_allows_username_and_oidc_reuse(
    identity_store, caplog
):
    reader_cred = _fake_cred("alice-01")
    reader = profiles.create_account("alice", reader_cred, "Alice Reader")
    profiles.link_oidc_identity(
        reader["id"], "https://idp.example.test", "alice-oidc-subject", "alice@example.test"
    )
    session_token, _ = profiles.create_session(reader["id"])
    api_token = profiles.create_profile_api_token(reader["profile_id"], "cli-token")
    profiles.create_oidc_transaction(
        state="state-alice-1",
        csrf="csrf-alice-1",
        nonce="nonce-alice-1",
        verifier="verifier-alice-1",
        purpose="link",
        account_id=reader["id"],
        session_token=session_token,
    )
    # Record a failed login attempt to verify login_attempts cleanup.
    assert profiles.authenticate_local("alice", _fake_cred("wrong-01"), "127.0.0.1") is None

    _populate_profile_activity(reader["profile_id"])
    db_path = profile_database_path(reader["profile_id"])
    with profile_scope(reader["profile_id"]):
        key_path = installation_key_path()
        backup_dir = backups.backup_directory()
    assert db_path.is_file()
    assert key_path.is_file()
    assert backup_dir.is_dir() and any(backup_dir.iterdir())

    caplog.set_level(logging.INFO, logger="afterword_engine.profiles")
    with TestClient(app) as client:
        missing_confirm = client.request(
            "DELETE",
            "/auth/account",
            headers={"x-bookward-session": session_token},
            json=_confirm_payload(reader_cred, "WRONG"),
        )
        assert missing_confirm.status_code == 400

        wrong_pw = client.request(
            "DELETE",
            "/auth/account",
            headers={"x-bookward-session": session_token},
            json=_confirm_payload(_fake_cred("wrong-02"), "DELETE"),
        )
        assert wrong_pw.status_code == 401
        assert db_path.is_file()

        deleted = client.request(
            "DELETE",
            "/auth/account",
            headers={"x-bookward-session": session_token},
            json=_confirm_payload(reader_cred, "DELETE"),
        )
        assert deleted.status_code == 200
        assert deleted.json()["deleted"] is True

        # Revoked session and API token are immediately rejected.
        assert (
            client.get("/auth/me", headers={"x-bookward-session": session_token}).status_code
            == 401
        )
        assert (
            client.get(
                "/api/v1/me",
                headers={"Authorization": f"Bearer {api_token['token']}"},
            ).status_code
            == 401
        )

    assert any(
        "audit action=delete_account "
        f"actor_id={reader['id']} actor_username=alice "
        f"target_id={reader['id']} target_username=alice "
        f"profile_id={reader['profile_id']}" in record.getMessage()
        for record in caplog.records
    )

    with profiles.auth_connect() as con:
        assert con.execute("SELECT 1 FROM accounts WHERE id=?", (reader["id"],)).fetchone() is None
        assert (
            con.execute(
                "SELECT 1 FROM oidc_identities WHERE subject='alice-oidc-subject'"
            ).fetchone()
            is None
        )
        assert (
            con.execute(
                "SELECT 1 FROM auth_sessions WHERE account_id=?", (reader["id"],)
            ).fetchone()
            is None
        )
        assert (
            con.execute(
                "SELECT 1 FROM auth_transactions WHERE account_id=?", (reader["id"],)
            ).fetchone()
            is None
        )
        assert (
            con.execute(
                "SELECT 1 FROM api_tokens WHERE profile_id=?", (reader["profile_id"],)
            ).fetchone()
            is None
        )
        assert (
            con.execute(
                "SELECT 1 FROM login_attempts WHERE normalized_username='alice'"
            ).fetchone()
            is None
        )
        assert (
            con.execute("SELECT 1 FROM profiles WHERE id=?", (reader["profile_id"],)).fetchone()
            is None
        )

    assert not db_path.exists()
    assert not Path(f"{db_path}-wal").exists()
    assert not Path(f"{db_path}-shm").exists()
    assert not key_path.exists()
    assert not backup_dir.exists()
    assert database._tombstone_marker_path(db_path).is_file()

    # Auth registry backup was updated after deletion.
    auth_backups = backups.identity_backup_status()["backups"]
    assert len(auth_backups) >= 1

    # Recreating the same username succeeds cleanly with a fresh profile.
    recreated = profiles.create_account("alice", _fake_cred("alice-02"))
    assert recreated["profile_id"] != reader["profile_id"]
    profiles.delete_account(recreated["id"])

    # Auto-provisioning the deleted OIDC subject also succeeds cleanly.
    reprovisioned = profiles.create_oidc_account(
        "https://idp.example.test",
        "alice-oidc-subject",
        "alice@example.test",
        "Alice Rejoined",
    )
    assert reprovisioned["status"] == "active"
    assert reprovisioned["profile_id"] not in {reader["profile_id"], recreated["profile_id"]}


def test_endpoints_reject_missing_or_empty_confirm_payloads(identity_store):
    owner_session, _ = profiles.create_session(identity_store["id"])
    reader_cred = _fake_cred("confirm-1")
    reader = profiles.create_account("confirmcheck", reader_cred, "Confirm Check")
    _populate_profile_activity(reader["profile_id"])
    reader_session, _ = profiles.create_session(reader["id"])

    with TestClient(app) as client:
        # Body-less and confirm-omitted DELETE /auth/account are rejected with 400.
        assert (
            client.request(
                "DELETE",
                "/auth/account",
                headers={"x-bookward-session": reader_session},
            ).status_code
            == 400
        )
        assert (
            client.request(
                "DELETE",
                "/auth/account",
                headers={"x-bookward-session": reader_session},
                json=_confirm_payload(reader_cred),
            ).status_code
            == 400
        )

        # Body-less and confirm-omitted POST /auth/account/reset-history are rejected with 400.
        assert (
            client.post(
                "/auth/account/reset-history",
                headers={"x-bookward-session": reader_session},
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/auth/account/reset-history",
                headers={"x-bookward-session": reader_session},
                json=_confirm_payload(reader_cred),
            ).status_code
            == 400
        )

        # Body-less and target-confirmation-omitted DELETE /admin/accounts/{id} are rejected with 400.
        assert (
            client.request(
                "DELETE",
                f"/admin/accounts/{reader['id']}",
                headers={"x-bookward-session": owner_session},
            ).status_code
            == 400
        )
        assert (
            client.request(
                "DELETE",
                f"/admin/accounts/{reader['id']}",
                headers={"x-bookward-session": owner_session},
                json=_admin_delete_payload(cred=_fake_cred("owner")),
            ).status_code
            == 400
        )

    # Reader account and reading history remain untouched.
    assert profiles.account_by_id(reader["id"]) is not None
    with profile_scope(reader["profile_id"]):
        assert row("SELECT COUNT(*) AS count FROM reads")["count"] == 1


def test_self_delete_oidc_only_account_enforces_recent_authentication(identity_store):
    sso_user = profiles.create_oidc_account(
        "https://idp.example.test", "sso-reader-sub", "sso@example.test", "SSO Reader"
    )
    _populate_profile_activity(sso_user["profile_id"])
    session_token, _ = profiles.create_session(sso_user["id"])

    stale_created_at = (datetime.now(UTC) - timedelta(minutes=15)).isoformat(
        timespec="seconds"
    )
    with profiles.auth_connect() as con:
        con.execute(
            "UPDATE auth_sessions SET created_at=? WHERE account_id=?",
            (stale_created_at, sso_user["id"]),
        )

    with TestClient(app) as client:
        stale = client.request(
            "DELETE",
            "/auth/account",
            headers={"x-bookward-session": session_token},
            json={"confirm": "DELETE"},
        )
        assert stale.status_code == 401
        assert "Sign in again" in stale.json()["detail"]

        fresh_token, _ = profiles.create_session(sso_user["id"])
        ok = client.request(
            "DELETE",
            "/auth/account",
            headers={"x-bookward-session": fresh_token},
            json={"confirm": "DELETE"},
        )
        assert ok.status_code == 200

    assert profiles.account_by_id(sso_user["id"]) is None
    assert not profile_database_path(sso_user["profile_id"]).exists()


def test_admin_delete_requires_reauth_and_guards_sole_admin_self_delete_and_audit_log(
    identity_store, caplog
):
    owner_cred = _fake_cred("owner")
    owner_session, _ = profiles.create_session(identity_store["id"])
    bob = profiles.create_account("bob", _fake_cred("bob-01"), "Bob")
    carol = profiles.create_account("carol", _fake_cred("carol-01"), "Carol")
    _populate_profile_activity(bob["profile_id"])
    _populate_profile_activity(carol["profile_id"])

    caplog.set_level(logging.INFO, logger="afterword_engine.profiles")
    with TestClient(app) as client:
        # Sole active admin cannot delete via /account or /admin.
        sole_self = client.request(
            "DELETE",
            "/auth/account",
            headers={"x-bookward-session": owner_session},
            json=_confirm_payload(owner_cred, "DELETE"),
        )
        assert sole_self.status_code == 400
        assert sole_self.json()["detail"] == "The installation must retain an active administrator"

        sole_admin_route = client.request(
            "DELETE",
            f"/admin/accounts/{identity_store['id']}",
            headers={"x-bookward-session": owner_session},
            json=_admin_delete_payload("owner", owner_cred),
        )
        assert sole_admin_route.status_code == 400
        assert (
            sole_admin_route.json()["detail"]
            == "The installation must retain an active administrator"
        )

        # Reversible Disable and Enable remain intact on /admin.
        disabled = client.put(
            f"/admin/accounts/{bob['id']}/status",
            headers={"x-bookward-session": owner_session},
            json={"status": "disabled"},
        )
        assert disabled.status_code == 200
        reenabled = client.put(
            f"/admin/accounts/{bob['id']}/status",
            headers={"x-bookward-session": owner_session},
            json={"status": "active"},
        )
        assert reenabled.status_code == 200
        client.put(
            f"/admin/accounts/{bob['id']}/status",
            headers={"x-bookward-session": owner_session},
            json={"status": "disabled"},
        )

        # Wrong username confirmation is rejected with 400.
        wrong_confirm = client.request(
            "DELETE",
            f"/admin/accounts/{bob['id']}",
            headers={"x-bookward-session": owner_session},
            json=_admin_delete_payload("not-bob", owner_cred),
        )
        assert wrong_confirm.status_code == 400

        # Missing or wrong acting-admin password is rejected with 401.
        missing_admin_pw = client.request(
            "DELETE",
            f"/admin/accounts/{bob['id']}",
            headers={"x-bookward-session": owner_session},
            json=_admin_delete_payload("bob"),
        )
        assert missing_admin_pw.status_code == 401

        wrong_admin_pw = client.request(
            "DELETE",
            f"/admin/accounts/{bob['id']}",
            headers={"x-bookward-session": owner_session},
            json=_admin_delete_payload("bob", _fake_cred("wrong-admin")),
        )
        assert wrong_admin_pw.status_code == 401
        assert profiles.account_by_id(bob["id"]) is not None

        # Admin can permanently delete a disabled account (bob) and an active account (carol) with password.
        del_bob = client.request(
            "DELETE",
            f"/admin/accounts/{bob['id']}",
            headers={"x-bookward-session": owner_session},
            json=_admin_delete_payload("bob", owner_cred),
        )
        assert del_bob.status_code == 200
        del_carol = client.request(
            "DELETE",
            f"/admin/accounts/{carol['id']}",
            headers={"x-bookward-session": owner_session},
            json=_admin_delete_payload("carol", owner_cred),
        )
        assert del_carol.status_code == 200

        # SSO-only accounts confirm with display_name (or DELETE when blank) without leaking oidc: hashes.
        sso_named = profiles.create_oidc_account(
            "https://idp.example.test",
            "sso-admin-del-named",
            "named@example.test",
            "SSO Admin Target",
        )
        wrong_sso = client.request(
            "DELETE",
            f"/admin/accounts/{sso_named['id']}",
            headers={"x-bookward-session": owner_session},
            json=_admin_delete_payload("wrong-name", owner_cred),
        )
        assert wrong_sso.status_code == 400
        assert "oidc:" not in wrong_sso.json()["detail"]
        assert wrong_sso.json()["detail"] == "Type SSO Admin Target to confirm deleting this account"

        del_sso_named = client.request(
            "DELETE",
            f"/admin/accounts/{sso_named['id']}",
            headers={"x-bookward-session": owner_session},
            json=_admin_delete_payload("SSO Admin Target", owner_cred),
        )
        assert del_sso_named.status_code == 200
        assert del_sso_named.json()["has_local_username"] is False
        assert del_sso_named.json()["display_name"] == "SSO Admin Target"

        sso_unnamed = profiles.create_oidc_account(
            "https://idp.example.test",
            "sso-admin-del-unnamed",
            "",
            "",
        )
        with profiles.auth_connect() as con:
            con.execute("UPDATE accounts SET display_name='' WHERE id=?", (sso_unnamed["id"],))
        del_sso_unnamed = client.request(
            "DELETE",
            f"/admin/accounts/{sso_unnamed['id']}",
            headers={"x-bookward-session": owner_session},
            json=_admin_delete_payload("DELETE", owner_cred),
        )
        assert del_sso_unnamed.status_code == 200
        assert del_sso_unnamed.json()["has_local_username"] is False

        # Promote a second admin: /admin still blocks self-deletion and directs to /account.
        co_admin = profiles.create_account(
            "coadmin", _fake_cred("coadmin-1"), "Co-admin", role="admin"
        )
        _populate_profile_activity(co_admin["profile_id"])
        self_on_admin = client.request(
            "DELETE",
            f"/admin/accounts/{identity_store['id']}",
            headers={"x-bookward-session": owner_session},
            json=_admin_delete_payload("owner", owner_cred),
        )
        assert self_on_admin.status_code == 400
        assert "Account settings" in self_on_admin.json()["detail"]

    assert profiles.account_by_id(bob["id"]) is None
    assert profiles.account_by_id(carol["id"]) is None
    assert not profile_database_path(bob["profile_id"]).exists()
    assert not profile_database_path(carol["profile_id"]).exists()
    assert any(
        "audit action=delete_account "
        f"actor_id={identity_store['id']} actor_username=owner "
        f"target_id={bob['id']} target_username=bob "
        f"profile_id={bob['profile_id']}" in record.getMessage()
        for record in caplog.records
    )


def test_old_auth_snapshots_exclude_erased_account_and_vacuum_freed_pages(
    identity_store, monkeypatch
):
    monkeypatch.setattr(settings, "backup_retention_count", 5)

    alice = profiles.create_account("eraseduser", _fake_cred("erase-01"), "Erased Reader")
    profiles.link_oidc_identity(
        alice["id"],
        "https://idp.example.test",
        "erased-unique-oidc-subject",
        "erased-unique@example.test",
    )
    alice_session, _ = profiles.create_session(alice["id"])
    profiles.create_profile_api_token(alice["profile_id"], "erased-token")
    assert profiles.authenticate_local("eraseduser", _fake_cred("wrong-erase"), "127.0.0.1") is None
    with profiles.auth_connect() as con:
        alice_hash = con.execute(
            "SELECT password_hash FROM accounts WHERE id=?", (alice["id"],)
        ).fetchone()[0]

    bob = profiles.create_account("keptuser", _fake_cred("kept-001"), "Kept Reader")
    _populate_profile_activity(alice["profile_id"])
    _populate_profile_activity(bob["profile_id"])

    snap1 = backups.create_auth_backup(prune=True)
    carol = profiles.create_account("carolkept", _fake_cred("carol-02"), "Carol Kept")
    snap2 = backups.create_auth_backup(prune=True)

    auth_dir = backups.auth_backup_directory()
    snap1_path = auth_dir / f"{snap1['id']}.sqlite3"
    snap2_path = auth_dir / f"{snap2['id']}.sqlite3"
    assert b"erased-unique@example.test" in snap1_path.read_bytes()
    assert b"erased-unique@example.test" in snap2_path.read_bytes()

    owner_session, _ = profiles.create_session(identity_store["id"])
    with TestClient(app) as client:
        res = client.request(
            "DELETE",
            f"/admin/accounts/{alice['id']}",
            headers={"x-bookward-session": owner_session},
            json=_admin_delete_payload("eraseduser", _fake_cred("owner")),
        )
        assert res.status_code == 200
        assert (
            client.get("/auth/me", headers={"x-bookward-session": alice_session}).status_code
            == 401
        )

    # Live auth.sqlite3 itself was vacuumed and retains zero erased credential bytes.
    live_auth_bytes = profiles.auth_path().read_bytes()
    assert b"eraseduser" not in live_auth_bytes
    assert b"Erased Reader" not in live_auth_bytes
    assert b"erased-unique-oidc-subject" not in live_auth_bytes
    assert b"erased-unique@example.test" not in live_auth_bytes
    assert alice_hash.encode("utf-8") not in live_auth_bytes
    assert database.read_tombstone_marker(alice["profile_id"])["scrub_pending"] is False
    assert not backups.has_pending_auth_backup_scrubs()

    # Pre-existing snapshots remain present alongside the new post-deletion snapshot.
    assert snap1_path.is_file()
    assert snap2_path.is_file()
    snapshot_files = sorted(auth_dir.glob("bookward-auth-*.sqlite3"))
    assert len(snapshot_files) == 3

    for snapshot in snapshot_files:
        raw_bytes = snapshot.read_bytes()
        assert b"eraseduser" not in raw_bytes
        assert b"Erased Reader" not in raw_bytes
        assert b"erased-unique-oidc-subject" not in raw_bytes
        assert b"erased-unique@example.test" not in raw_bytes
        assert alice_hash.encode("utf-8") not in raw_bytes

        con = sqlite3.connect(snapshot.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            assert con.execute("PRAGMA foreign_key_check").fetchall() == []
            assert (
                con.execute("SELECT 1 FROM accounts WHERE id=?", (alice["id"],)).fetchone()
                is None
            )
            assert (
                con.execute(
                    "SELECT 1 FROM profiles WHERE id=?", (alice["profile_id"],)
                ).fetchone()
                is None
            )
            assert (
                con.execute(
                    "SELECT 1 FROM oidc_identities WHERE account_id=?", (alice["id"],)
                ).fetchone()
                is None
            )
            assert (
                con.execute(
                    "SELECT 1 FROM api_tokens WHERE profile_id=?", (alice["profile_id"],)
                ).fetchone()
                is None
            )
            assert (
                con.execute(
                    "SELECT 1 FROM login_attempts WHERE normalized_username='eraseduser'"
                ).fetchone()
                is None
            )
            # Remaining accounts are preserved in historical snapshots.
            assert (
                con.execute("SELECT 1 FROM accounts WHERE id=?", (bob["id"],)).fetchone()
                is not None
            )
        finally:
            con.close()

    # snap2 and the post-deletion snapshot still retain carol.
    con = sqlite3.connect(snap2_path.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        assert (
            con.execute("SELECT 1 FROM accounts WHERE id=?", (carol["id"],)).fetchone()
            is not None
        )
    finally:
        con.close()


def test_partial_erasure_oserror_persists_durable_tombstone_across_restart_and_retries_cleanly(
    identity_store, monkeypatch
):
    victim = profiles.create_account("flakyunlink", _fake_cred("flaky-01"), "Flaky Unlink")
    profile_id = victim["profile_id"]
    _populate_profile_activity(profile_id)
    victim_session, _ = profiles.create_session(victim["id"])
    victim_token = profiles.create_profile_api_token(profile_id, "flaky-cli")
    owner_session, _ = profiles.create_session(identity_store["id"])

    db_path = profile_database_path(profile_id)
    with profile_scope(profile_id):
        key_path = installation_key_path()
    marker_path = database._tombstone_marker_path(db_path)
    assert db_path.is_file()
    assert key_path.is_file()
    assert not marker_path.exists()

    original_unlink = Path.unlink
    fail_key_unlink = True

    def faulty_unlink(self: Path, *args, **kwargs):
        if fail_key_unlink and self == key_path:
            raise OSError("Simulated I/O error unlinking profile secret key")
        return original_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", faulty_unlink)

    # First deletion attempt unlinks db_path, then raises OSError on key_path.unlink.
    with pytest.raises(OSError, match="Simulated I/O error"):
        profiles.delete_account(
            victim["id"],
            actor_account_id=identity_store["id"],
            require_active_admin_actor=True,
        )

    assert not db_path.exists()
    assert key_path.is_file()
    assert marker_path.is_file()
    # Account row still exists (disabled) until retry completes Phase 3, while sessions/tokens are revoked.
    assert profiles.account_by_id(victim["id"])["status"] == "disabled"
    assert profiles.resolve_session(victim_session) is None
    assert profiles.authenticate_api_token(victim_token["token"]) is None

    # Simulate a full engine restart (clearing _TOMBSTONED_LOCKS and _DATABASE_LOCKS).
    _simulate_engine_restart()

    # Direct connect(), initialize(), and installation_key() reject the tombstoned profile
    # from the on-disk marker without recreating .sqlite3 or sidecars.
    with profile_scope(profile_id):
        with pytest.raises(ProfileDeletedError):
            connect()
        with pytest.raises(ProfileDeletedError):
            initialize(seed_demo=False)
        with pytest.raises(ProfileDeletedError):
            installation_key()
    assert not db_path.exists()
    assert not Path(f"{db_path}-wal").exists()
    assert not Path(f"{db_path}-shm").exists()

    with TestClient(app) as client:
        # Attempting to re-enable an incompletely deleted account is cleanly rejected with 400.
        reenable = client.put(
            f"/admin/accounts/{victim['id']}/status",
            headers={"x-bookward-session": owner_session},
            json={"status": "active"},
        )
        assert reenable.status_code == 400
        assert "retry deleting" in reenable.json()["detail"]

        # Clear the injected fault and retry via DELETE /admin/accounts/{id}.
        fail_key_unlink = False
        retried = client.request(
            "DELETE",
            f"/admin/accounts/{victim['id']}",
            headers={"x-bookward-session": owner_session},
            json=_admin_delete_payload("flakyunlink", _fake_cred("owner")),
        )
        assert retried.status_code == 200
        assert retried.json()["deleted"] is True

    assert profiles.account_by_id(victim["id"]) is None
    assert not db_path.exists()
    assert not key_path.exists()
    assert not (Path(settings.backup_dir) / profile_id).exists()
    assert marker_path.is_file()

    # Simulate another restart after full deletion: direct connect() still refuses to recreate files.
    _simulate_engine_restart()
    with profile_scope(profile_id):
        with pytest.raises(ProfileDeletedError):
            connect()
    assert not db_path.exists()


def test_two_admins_deleting_each_other_concurrently_retains_active_admin_and_blocks_revoked_actor(
    identity_store,
):
    owner_cred = _fake_cred("owner")
    admin2_cred = _fake_cred("admin2-01")
    admin2 = profiles.create_account("admin2", admin2_cred, "Admin Two", role="admin")
    profiles.update_password(admin2["id"], admin2_cred)
    _populate_profile_activity(admin2["profile_id"])

    owner_session, _ = profiles.create_session(identity_store["id"])
    admin2_session, _ = profiles.create_session(admin2["id"])

    barrier = Barrier(2)
    outcomes: list[tuple[str, int, dict]] = []

    with TestClient(app) as client:

        def delete_peer(label: str, session: str, cred: str, target_id: str, target_user: str):
            barrier.wait(timeout=5)
            response = client.request(
                "DELETE",
                f"/admin/accounts/{target_id}",
                headers={"x-bookward-session": session},
                json=_admin_delete_payload(target_user, cred),
            )
            outcomes.append((label, response.status_code, response.json()))

        t1 = Thread(
            target=delete_peer,
            args=("owner->admin2", owner_session, owner_cred, admin2["id"], "admin2"),
        )
        t2 = Thread(
            target=delete_peer,
            args=("admin2->owner", admin2_session, admin2_cred, identity_store["id"], "owner"),
        )
        t1.start()
        t2.start()
        t1.join(timeout=10)
        t2.join(timeout=10)

    statuses = sorted(code for _, code, _ in outcomes)
    assert statuses[0] == 200
    assert statuses[1] in {400, 401}

    remaining_admins = [
        acct
        for acct in profiles.accounts_list()
        if acct["role"] == "admin" and acct["status"] == "active"
    ]
    assert len(remaining_admins) == 1

    # Also verify the 3-admin case: once an acting admin is disabled/deleted, an in-flight
    # delete_account call by that revoked actor is rejected inside BEGIN IMMEDIATE.
    survivor = remaining_admins[0]
    admin_a = profiles.create_account("admin_a", _fake_cred("admina-1"), "Admin A", role="admin")
    admin_b = profiles.create_account("admin_b", _fake_cred("adminb-1"), "Admin B", role="admin")
    _populate_profile_activity(admin_a["profile_id"])
    _populate_profile_activity(admin_b["profile_id"])

    profiles.delete_account(
        admin_b["id"],
        actor_account_id=admin_a["id"],
        require_active_admin_actor=True,
    )
    with pytest.raises(PermissionError, match="Authentication required"):
        profiles.delete_account(
            admin_a["id"],
            actor_account_id=admin_b["id"],
            require_active_admin_actor=True,
        )
    assert profiles.account_by_id(admin_a["id"])["status"] == "active"
    assert profiles.account_by_id(survivor["id"])["status"] == "active"


def test_admin_deleted_before_password_confirmation_gets_401(identity_store, monkeypatch):
    owner_cred = _fake_cred("owner")
    admin2 = profiles.create_account(
        "admin2", _fake_cred("admin2-01"), "Admin Two", role="admin"
    )
    owner_session, _ = profiles.create_session(identity_store["id"])
    original_auth_methods = profiles.auth_methods

    def delete_actor_first(account_id: str):
        profiles.delete_account(account_id)
        return original_auth_methods(account_id)

    monkeypatch.setattr(profiles, "auth_methods", delete_actor_first)
    with TestClient(app) as client:
        response = client.request(
            "DELETE",
            f"/admin/accounts/{admin2['id']}",
            headers={"x-bookward-session": owner_session},
            json=_admin_delete_payload("admin2", owner_cred),
        )

    assert response.status_code == 401
    assert profiles.account_by_id(admin2["id"])["status"] == "active"


def test_erasing_legacy_wipes_personal_rows_and_snapshots_while_preserving_shared_key_and_auth_backups(
    identity_store,
):
    _populate_profile_activity("legacy")
    with profile_scope("legacy"):
        generation_before = row(
            "SELECT generation FROM llm_pairwise_cache_generation WHERE id=1"
        )["generation"]
        with transaction() as con:
            con.execute(
                """
                INSERT INTO llm_pairwise_cache
                    (cache_key, restore_epoch, created_at, expires_at, payload_json)
                VALUES (?, 0, 100, 200, '{}')
                """,
                ("a" * 64,),
            )
    co_admin = profiles.create_account(
        "second-admin", _fake_cred("second-1"), "Second Admin", role="admin"
    )
    profiles.update_password(co_admin["id"], _fake_cred("second-1"))
    _populate_profile_activity(co_admin["profile_id"])
    pre_snap = backups.create_auth_backup(prune=True)

    root_secret_path = Path(settings.db).with_name("secret.key")
    registry_key_before = auth_registry_key()
    backup_root = Path(settings.backup_dir)
    auth_registry_dir = backup_root / "auth-registry"
    co_admin_backup_dir = backup_root / co_admin["profile_id"]

    assert root_secret_path.is_file()
    assert any(backup_root.glob("bookward-2*"))
    assert auth_registry_dir.is_dir() and any(auth_registry_dir.iterdir())
    assert co_admin_backup_dir.is_dir() and any(co_admin_backup_dir.iterdir())

    owner_session, _ = profiles.create_session(identity_store["id"])
    co_admin_session, _ = profiles.create_session(co_admin["id"])

    with TestClient(app) as client:
        response = client.request(
            "DELETE",
            "/auth/account",
            headers={"x-bookward-session": owner_session},
            json=_confirm_payload(_fake_cred("owner"), "DELETE"),
        )
        assert response.status_code == 200

    # Root secret.key, auth-registry backups, and other profile directories remain intact.
    assert root_secret_path.is_file()
    assert auth_registry_key() == registry_key_before
    assert backup_root.is_dir()
    assert auth_registry_dir.is_dir() and any(auth_registry_dir.iterdir())
    assert co_admin_backup_dir.is_dir() and any(co_admin_backup_dir.iterdir())
    assert profile_database_path(co_admin["profile_id"]).is_file()

    # Older auth-registry snapshot was scrubbed of the erased legacy owner while keeping second-admin.
    pre_snap_path = auth_registry_dir / f"{pre_snap['id']}.sqlite3"
    assert pre_snap_path.is_file()
    con = sqlite3.connect(pre_snap_path.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        assert (
            con.execute(
                "SELECT 1 FROM accounts WHERE id=?", (identity_store["id"],)
            ).fetchone()
            is None
        )
        assert (
            con.execute(
                "SELECT 1 FROM accounts WHERE id=?", (co_admin["id"],)
            ).fetchone()
            is not None
        )
        assert (
            con.execute("SELECT status FROM profiles WHERE id='legacy'").fetchone()[0]
            == "disabled"
        )
    finally:
        con.close()

    # Root legacy bookward-* snapshots and sidecars were removed.
    root_legacy_files = [
        item
        for item in backup_root.iterdir()
        if item.is_file() and item.name.startswith("bookward-")
    ]
    assert root_legacy_files == []

    # Legacy profile row remains disabled and personal tables in settings.db are wiped.
    with profiles.auth_connect() as con:
        legacy_profile = con.execute(
            "SELECT status FROM profiles WHERE id='legacy'"
        ).fetchone()
        assert legacy_profile is not None
        assert legacy_profile["status"] == "disabled"
    assert "legacy" not in profiles.profile_ids()

    with profile_scope("legacy"):
        for table in (
            "reads",
            "candidates",
            "settings",
            "sources",
            "recommendation_runs",
            "scoring_batches",
            "recommendation_evidence_vectors",
            "custom_lists",
            "custom_list_items",
            "reading_challenges",
            "reading_challenge_prompts",
            "book_loans",
            "book_quotes",
            "read_completions",
        ):
            assert row(f"SELECT COUNT(*) AS count FROM {table}")["count"] == 0
        assert row("SELECT COUNT(*) AS count FROM llm_pairwise_cache")["count"] == 0
        generation = row(
            "SELECT generation FROM llm_pairwise_cache_generation WHERE id=1"
        )
        assert generation is not None
        assert generation["generation"] >= generation_before

    # Restarting lifespan works cleanly and does not re-seed demo books into disabled legacy.
    with TestClient(app) as restarted_client:
        overview = restarted_client.get(
            "/api/overview", headers={"x-bookward-session": co_admin_session}
        )
        assert overview.status_code == 200
    with profile_scope("legacy"):
        for table in (
            "reads",
            "candidates",
            "settings",
            "sources",
            "custom_lists",
            "custom_list_items",
            "reading_challenges",
            "reading_challenge_prompts",
            "book_loans",
            "book_quotes",
            "read_completions",
        ):
            assert row(f"SELECT COUNT(*) AS count FROM {table}")["count"] == 0


def test_legacy_personal_tables_cover_latest_schema(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "schema-guard.db"))
    monkeypatch.setattr(settings, "backup_dir", str(tmp_path / "backups"))
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)
    initialize(seed_demo=False)

    non_personal_and_evidence_purged_tables = {
        "schema_migrations",
        # Operational invalidation state; cache payload rows are erased separately.
        "llm_pairwise_cache_generation",
        "recommendation_evidence_budget",
        # Cleared by purge_recommendation_evidence(..., clear_all_evidence=True)
        # and/or cascading deletes from recommendation_runs / recommendation_run_evidence.
        "recommendation_evidence_events",
        "recommendation_evidence_exposures",
        "recommendation_evidence_outcomes",
        "recommendation_run_evidence",
        "recommendation_run_evidence_candidates",
        "recommendation_run_evidence_scoring_batches",
        "recommendation_run_evidence_vectors",
    }

    legacy_tables = database._LEGACY_PERSONAL_TABLES
    assert len(legacy_tables) == len(set(legacy_tables)), "Duplicate entries in _LEGACY_PERSONAL_TABLES"

    with connect() as con:
        schema_tables = {
            str(item[0])
            for item in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        }
        assert set(legacy_tables) <= schema_tables
        uncovered = schema_tables - set(legacy_tables) - non_personal_and_evidence_purged_tables
        assert uncovered == set(), (
            f"Tables missing from _LEGACY_PERSONAL_TABLES or explicit non-personal allowlist: {sorted(uncovered)}"
        )

        # Verify child-before-parent ordering for all foreign keys within _LEGACY_PERSONAL_TABLES.
        positions = {table: idx for idx, table in enumerate(legacy_tables)}
        for table in legacy_tables:
            for fk in con.execute(f"PRAGMA foreign_key_list({table})").fetchall():
                parent = str(fk[2])
                if parent in positions and parent != table:
                    assert positions[table] < positions[parent], (
                        f"Child table {table!r} must appear before parent table {parent!r} "
                        "in _LEGACY_PERSONAL_TABLES"
                    )


def test_deleting_profile_during_concurrent_scoring_and_heartbeat_leaves_zero_resurrected_files(
    identity_store, monkeypatch
):
    target = profiles.create_account("concurrent", _fake_cred("conc-001"))
    profile_id = target["profile_id"]
    _populate_profile_activity(profile_id)

    db_path = profile_database_path(profile_id)
    with profile_scope(profile_id):
        key_path = installation_key_path()
        jobs.enqueue_job("score", dedupe=False)

    monkeypatch.setattr(jobs, "JOB_HEARTBEAT_SECONDS", 0.01)
    handler_entered = Event()
    release_handler = Event()

    async def slow_worker_handler(kind: str):
        assert kind == "score"
        await asyncio.to_thread(
            lambda: asyncio.run(score_all("local", "hashing-768", "", ""))
        )
        handler_entered.set()
        await asyncio.to_thread(release_handler.wait, 5)
        # Continue calling score_all and installation_key as deletion completes.
        await score_all("local", "hashing-768", "", "")
        installation_key()
        return {"scored": 1}

    def run_worker():
        async def _driver():
            stop = asyncio.Event()
            worker_task = asyncio.create_task(jobs.worker_loop(slow_worker_handler, stop))
            while not deleter_finished.is_set():
                await asyncio.sleep(0.01)
            await asyncio.sleep(0.05)
            stop.set()
            await worker_task

        asyncio.run(_driver())

    deleter_finished = Event()
    worker_thread = Thread(target=run_worker)
    worker_thread.start()
    assert handler_entered.wait(timeout=5)
    # Allow several 10ms _heartbeat ticks while the job is running.
    time.sleep(0.05)

    def run_delete():
        profiles.delete_account(target["id"])
        deleter_finished.set()

    deleter = Thread(target=run_delete)
    deleter.start()
    time.sleep(0.03)
    release_handler.set()

    deleter.join(timeout=10)
    worker_thread.join(timeout=10)
    assert deleter_finished.is_set()

    # Verify schedulers also exit cleanly if handed a tombstoned profile ID.
    monkeypatch.setattr(profiles, "profile_ids", lambda active_only=True: [profile_id])
    monkeypatch.setattr("afterword_engine.main.SCHEDULER_INITIAL_DELAY_SECONDS", 0)

    async def run_schedulers_once():
        stop = asyncio.Event()

        async def stop_soon():
            await asyncio.sleep(0.05)
            stop.set()

        await asyncio.gather(
            stop_soon(),
            source_scheduler_loop(stop),
            digest_scheduler_loop(stop),
            goodreads_rss_scheduler_loop(stop),
        )

    asyncio.run(run_schedulers_once())

    with profile_scope(profile_id):
        with pytest.raises(ProfileDeletedError):
            connect()
        with pytest.raises(ProfileDeletedError):
            installation_key()

    assert not db_path.exists()
    assert not Path(f"{db_path}-wal").exists()
    assert not Path(f"{db_path}-shm").exists()
    assert not Path(f"{db_path}-journal").exists()
    assert not key_path.exists()


def test_reset_reading_history_enforces_password_and_oidc_window_and_preserves_backups(
    identity_store,
):
    reader_pass = _fake_cred("dana-001")
    reader = profiles.create_account("dana", reader_pass, "Dana")
    seeded = _populate_profile_activity(reader["profile_id"])
    session_token, _ = profiles.create_session(reader["id"])

    with profile_scope(reader["profile_id"]):
        backup_dir = backups.backup_directory()
        assert backup_dir.is_dir() and any(backup_dir.iterdir())
        assert row("SELECT COUNT(*) AS count FROM reads")["count"] == 1
        assert row("SELECT COUNT(*) AS count FROM scoring_batches")["count"] >= 1
        assert row("SELECT COUNT(*) AS count FROM recommendation_runs")["count"] >= 1
        assert row("SELECT COUNT(*) AS count FROM recommendation_evidence_vectors")["count"] >= 1

    with TestClient(app) as client:
        bad_confirm = client.post(
            "/auth/account/reset-history",
            headers={"x-bookward-session": session_token},
            json=_confirm_payload(reader_pass, "NOPE"),
        )
        assert bad_confirm.status_code == 400

        missing_pw = client.post(
            "/auth/account/reset-history",
            headers={"x-bookward-session": session_token},
            json=_confirm_payload(confirm="RESET"),
        )
        assert missing_pw.status_code == 401

        bad_pw = client.post(
            "/auth/account/reset-history",
            headers={"x-bookward-session": session_token},
            json=_confirm_payload(_fake_cred("wrong-dana"), "RESET"),
        )
        assert bad_pw.status_code == 401

        reset_res = client.post(
            "/auth/account/reset-history",
            headers={"x-bookward-session": session_token},
            json=_confirm_payload(reader_pass, "RESET"),
        )
        assert reset_res.status_code == 200
        payload = reset_res.json()
        assert payload["reset"] is True
        assert payload["reads_removed"] == 1
        assert payload["job_id"]
        assert "backups_removed" not in payload

        # Account and session remain active.
        me = client.get("/auth/me", headers={"x-bookward-session": session_token})
        assert me.status_code == 200
        assert me.json()["username"] == "dana"

    with profile_scope(reader["profile_id"]):
        for table in (
            "reads",
            "read_metadata",
            "goodreads_shelf_items",
            "embeddings",
            "association_evidence",
            "association_runs",
            "scoring_batches",
            "recommendation_runs",
            "recommendation_evidence_vectors",
            "recommendation_events",
            "feedback",
        ):
            assert row(f"SELECT COUNT(*) AS count FROM {table}")["count"] == 0, table
        assert row("SELECT COUNT(*) AS count FROM librarr_imports")["count"] == 1
        queued_score = row("SELECT kind, status FROM jobs WHERE id=?", (payload["job_id"],))
        assert queued_score is not None
        assert queued_score["kind"] == "score"
        assert queued_score["status"] == "queued"

        # Configured sources, candidate catalog (with zeroed scores), AND profile backups remain intact.
        custom_source = row("SELECT * FROM sources WHERE id=?", (seeded["source_id"],))
        assert custom_source is not None
        candidate = row("SELECT * FROM candidates WHERE id=?", (seeded["candidate_id"],))
        assert candidate is not None
        assert candidate["score"] == 0
        assert candidate["explanation"] == "[]"
        assert candidate["score_batch_id"] is None
        retained_backups = backups.backup_status()["backups"]
        assert [item["id"] for item in retained_backups] == [seeded["backup_id"]]

    # Also verify SSO-only account 10-minute recent-authentication window on /auth/account/reset-history.
    sso_reader = profiles.create_oidc_account(
        "https://idp.example.test",
        "sso-reset-sub",
        "sso-reset@example.test",
        "SSO Reset Reader",
    )
    sso_seeded = _populate_profile_activity(sso_reader["profile_id"])
    stale_token, _ = profiles.create_session(sso_reader["id"])
    stale_created_at = (datetime.now(UTC) - timedelta(minutes=15)).isoformat(
        timespec="seconds"
    )
    with profiles.auth_connect() as con:
        con.execute(
            "UPDATE auth_sessions SET created_at=? WHERE account_id=?",
            (stale_created_at, sso_reader["id"]),
        )

    with TestClient(app) as client:
        stale_reset = client.post(
            "/auth/account/reset-history",
            headers={"x-bookward-session": stale_token},
            json={"confirm": "RESET"},
        )
        assert stale_reset.status_code == 401
        assert "Sign in again" in stale_reset.json()["detail"]

        fresh_token, _ = profiles.create_session(sso_reader["id"])
        fresh_reset = client.post(
            "/auth/account/reset-history",
            headers={"x-bookward-session": fresh_token},
            json={"confirm": "RESET"},
        )
        assert fresh_reset.status_code == 200
        assert fresh_reset.json()["reads_removed"] == 1

    with profile_scope(sso_reader["profile_id"]):
        assert row("SELECT COUNT(*) AS count FROM reads")["count"] == 0
        assert [item["id"] for item in backups.backup_status()["backups"]] == [
            sso_seeded["backup_id"]
        ]


def test_backup_scheduler_prunes_expired_snapshots_for_disabled_profiles(
    identity_store, monkeypatch
):
    reader = profiles.create_account("paused", _fake_cred("paused-1"))
    profile_id = reader["profile_id"]
    with profile_scope(profile_id):
        initialize(seed_demo=False)

    monkeypatch.setattr(settings, "backup_retention_count", 2)
    monkeypatch.setattr(settings, "backup_interval_hours", 24)
    monkeypatch.setattr(backups, "BACKUP_INITIAL_DELAY_SECONDS", 0)
    monkeypatch.setattr(backups, "BACKUP_POLL_SECONDS", 0.05)

    base = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    with profile_scope(profile_id):
        first_created = backups.create_backup()
        second_created = backups.create_backup()
        backup_dir = backups.backup_directory()
        old_id = "bookward-20260101T000000Z-11111111"
        recent_id = "bookward-20260105T120000Z-22222222"
        (backup_dir / f"{first_created['id']}.sqlite3").rename(backup_dir / f"{old_id}.sqlite3")
        (backup_dir / f"{first_created['id']}.secret.key").rename(
            backup_dir / f"{old_id}.secret.key"
        )
        (backup_dir / f"{second_created['id']}.sqlite3").rename(
            backup_dir / f"{recent_id}.sqlite3"
        )
        (backup_dir / f"{second_created['id']}.secret.key").rename(
            backup_dir / f"{recent_id}.secret.key"
        )

    # Disable the account before the retention window elapses.
    profiles.set_account_status(reader["id"], "disabled")
    assert profile_id not in profiles.profile_ids()

    # Advance current time past retention window (2 * 24h = 48h): old_id is expired, recent_id is not.
    scheduler_now = base + timedelta(days=5)
    monkeypatch.setattr(backups, "_utc_now", lambda: scheduler_now)

    async def run_backup_scheduler_once():
        stop = asyncio.Event()

        async def stop_soon():
            await asyncio.sleep(0.03)
            stop.set()

        await asyncio.gather(stop_soon(), backups.backup_scheduler_loop(stop))

    asyncio.run(run_backup_scheduler_once())

    remaining_ids = {
        path.stem
        for path in backup_dir.glob("bookward-*.sqlite3")
    }
    assert old_id not in remaining_ids
    assert not (backup_dir / f"{old_id}.secret.key").exists()
    assert recent_id in remaining_ids


def test_auth_backup_scrub_failure_records_pending_marker_and_retries_cleanly(
    identity_store, monkeypatch
):
    survivor = profiles.create_account(
        "survivorscrub", _fake_cred("survivor-scrub"), "Survivor Scrub"
    )
    erased_pass = _fake_cred("erased-scrub")
    erased = profiles.create_account("erasedscrub", erased_pass, "Erased Scrub")
    profiles.link_oidc_identity(
        erased["id"],
        "https://idp.example.test",
        "scrub-sub-1",
        "erasedscrub@example.test",
    )
    assert (
        profiles.authenticate_local("erasedscrub", _fake_cred("bad-scrub"), "127.0.0.1")
        is None
    )
    with profile_scope(erased["profile_id"]):
        initialize(seed_demo=False)

    with profiles.auth_connect() as con:
        hash_row = con.execute(
            "SELECT password_hash FROM accounts WHERE id=?",
            (erased["id"],),
        ).fetchone()
        erased_hash_bytes = hash_row["password_hash"].encode("utf-8")

    pre_snapshot = backups.create_auth_backup()
    auth_dir = backups.auth_backup_directory()
    pre_snapshot_path = auth_dir / f"{pre_snapshot['id']}.sqlite3"
    assert b"erasedscrub" in pre_snapshot_path.read_bytes()

    real_scrub = backups.scrub_account_from_auth_backups

    def fail_scrub(*_args, **_kwargs):
        raise backups.BackupError("simulated scrub failure")

    monkeypatch.setattr(backups, "scrub_account_from_auth_backups", fail_scrub)
    summary = profiles.delete_account(erased["id"], actor_account_id=identity_store["id"])
    assert summary["deleted"] is True

    tombstone_file = database._tombstone_marker_path(
        profile_database_path(erased["profile_id"])
    )
    tombstone_meta = database.read_tombstone_marker(erased["profile_id"])
    assert tombstone_meta is not None
    assert tombstone_meta["scrub_pending"] is True
    assert b"erasedscrub" not in tombstone_file.read_bytes()

    pending_path = backups._pending_auth_scrubs_path()
    assert pending_path.is_file()
    assert b"erasedscrub" not in pending_path.read_bytes()
    assert backups.has_pending_auth_backup_scrubs() is True

    status_after_fail = backups.identity_backup_status()
    assert status_after_fail["last_error"] is not None
    assert "simulated scrub failure" in status_after_fail["last_error"]

    monkeypatch.setattr(backups, "scrub_account_from_auth_backups", real_scrub)
    post_snapshot = backups.create_auth_backup()
    post_snapshot_path = auth_dir / f"{post_snapshot['id']}.sqlite3"

    assert backups.has_pending_auth_backup_scrubs() is False
    assert not pending_path.exists()
    assert database.read_tombstone_marker(erased["profile_id"])["scrub_pending"] is False
    assert backups.identity_backup_status()["last_error"] is None

    for snap_path in (pre_snapshot_path, post_snapshot_path):
        raw = snap_path.read_bytes()
        assert b"erasedscrub" not in raw
        assert b"Erased Scrub" not in raw
        assert b"erasedscrub@example.test" not in raw
        assert erased_hash_bytes not in raw
        assert b"survivorscrub" in raw
        assert survivor["id"].encode("utf-8") in raw


def test_auth_backup_scrub_enospc_in_copyfile_preserves_snapshot_and_recovers_on_retry(
    identity_store, monkeypatch
):
    survivor = profiles.create_account(
        "survivorenospc", _fake_cred("survivor-enospc"), "Survivor Enospc"
    )
    erased = profiles.create_account(
        "erasedenospc", _fake_cred("erased-enospc"), "Erased Enospc"
    )
    with profile_scope(erased["profile_id"]):
        initialize(seed_demo=False)

    pre_snapshot = backups.create_auth_backup()
    auth_dir = backups.auth_backup_directory()
    pre_snapshot_path = auth_dir / f"{pre_snapshot['id']}.sqlite3"
    assert b"erasedenospc" in pre_snapshot_path.read_bytes()

    real_copyfile = backups.shutil.copyfile

    def fail_enospc(src, dst, *args, **kwargs):
        raise OSError(errno.ENOSPC, "No space left on device", str(dst))

    monkeypatch.setattr(backups.shutil, "copyfile", fail_enospc)
    summary = profiles.delete_account(erased["id"], actor_account_id=identity_store["id"])
    assert summary["deleted"] is True

    assert pre_snapshot_path.is_file()
    assert list(auth_dir.glob("*.tmp")) == []
    assert backups.has_pending_auth_backup_scrubs() is True
    assert database.read_tombstone_marker(erased["profile_id"])["scrub_pending"] is True

    status_after_fail = backups.identity_backup_status()
    assert status_after_fail["last_error"] is not None
    assert "No space left on device" in status_after_fail["last_error"]
    assert str(auth_dir) not in status_after_fail["last_error"]

    monkeypatch.setattr(backups.shutil, "copyfile", real_copyfile)
    retried = backups.retry_pending_auth_backup_scrubs()
    assert retried == 1
    assert backups.has_pending_auth_backup_scrubs() is False
    assert database.read_tombstone_marker(erased["profile_id"])["scrub_pending"] is False
    assert backups.identity_backup_status()["last_error"] is None
    assert pre_snapshot_path.is_file()
    raw = pre_snapshot_path.read_bytes()
    assert b"erasedenospc" not in raw
    assert b"survivorenospc" in raw
    assert survivor["id"].encode("utf-8") in raw


@pytest.mark.parametrize(
    ("error_factory", "expected_snippet"),
    [
        (
            lambda target: PermissionError(
                errno.EACCES, "Permission denied", str(target)
            ),
            "Permission denied",
        ),
        (
            lambda _target: backups.BackupError(
                "The backup file permissions do not allow required access."
            ),
            "permissions do not allow required access",
        ),
    ],
)
def test_auth_backup_scrub_eacces_in_chmod_preserves_snapshot_and_recovers_on_retry(
    identity_store, monkeypatch, error_factory, expected_snippet
):
    survivor = profiles.create_account(
        "survivoreacces", _fake_cred("survivor-eacces"), "Survivor Eacces"
    )
    erased = profiles.create_account(
        "erasedeacces", _fake_cred("erased-eacces"), "Erased Eacces"
    )
    with profile_scope(erased["profile_id"]):
        initialize(seed_demo=False)

    pre_snapshot = backups.create_auth_backup()
    auth_dir = backups.auth_backup_directory()
    pre_snapshot_path = auth_dir / f"{pre_snapshot['id']}.sqlite3"
    assert b"erasedeacces" in pre_snapshot_path.read_bytes()

    real_chmod = backups._chmod_private_file

    def fail_chmod(target, *, require_write=False):
        if target.parent == auth_dir and target.suffix == ".tmp":
            raise error_factory(target)
        return real_chmod(target, require_write=require_write)

    monkeypatch.setattr(backups, "_chmod_private_file", fail_chmod)
    summary = profiles.delete_account(erased["id"], actor_account_id=identity_store["id"])
    assert summary["deleted"] is True

    assert pre_snapshot_path.is_file()
    assert list(auth_dir.glob("*.tmp")) == []
    assert backups.has_pending_auth_backup_scrubs() is True
    assert database.read_tombstone_marker(erased["profile_id"])["scrub_pending"] is True

    status_after_fail = backups.identity_backup_status()
    assert status_after_fail["last_error"] is not None
    assert expected_snippet in status_after_fail["last_error"]
    assert str(auth_dir) not in status_after_fail["last_error"]

    monkeypatch.setattr(backups, "_chmod_private_file", real_chmod)
    retried = backups.retry_pending_auth_backup_scrubs()
    assert retried == 1
    assert backups.has_pending_auth_backup_scrubs() is False
    assert database.read_tombstone_marker(erased["profile_id"])["scrub_pending"] is False
    assert backups.identity_backup_status()["last_error"] is None
    assert pre_snapshot_path.is_file()
    raw = pre_snapshot_path.read_bytes()
    assert b"erasedeacces" not in raw
    assert b"survivoreacces" in raw
    assert survivor["id"].encode("utf-8") in raw


@pytest.mark.parametrize(
    ("sqlite_code", "sqlite_msg"),
    [
        (sqlite3.SQLITE_BUSY, "database is locked"),
        (sqlite3.SQLITE_FULL, "database or disk is full"),
    ],
)
def test_auth_backup_scrub_sqlite_transient_vacuum_errors_preserve_snapshot_and_recover(
    identity_store, monkeypatch, sqlite_code, sqlite_msg
):
    survivor = profiles.create_account(
        "survivorvac", _fake_cred("survivor-vac"), "Survivor Vac"
    )
    erased = profiles.create_account(
        "erasedvac", _fake_cred("erased-vac"), "Erased Vac"
    )
    with profile_scope(erased["profile_id"]):
        initialize(seed_demo=False)

    pre_snapshot = backups.create_auth_backup()
    auth_dir = backups.auth_backup_directory()
    pre_snapshot_path = auth_dir / f"{pre_snapshot['id']}.sqlite3"
    assert b"erasedvac" in pre_snapshot_path.read_bytes()

    real_connect = backups.sqlite3.connect

    class _FailingVacuumConnection:
        def __init__(self, inner):
            self._inner = inner

        def execute(self, sql, *args, **kwargs):
            if str(sql).strip().upper() == "VACUUM":
                err = sqlite3.OperationalError(sqlite_msg)
                err.sqlite_errorcode = sqlite_code
                raise err
            return self._inner.execute(sql, *args, **kwargs)

        def __getattr__(self, name):
            return getattr(self._inner, name)

    def connect_with_vacuum_fault(database_target, *args, **kwargs):
        con = real_connect(database_target, *args, **kwargs)
        if kwargs.get("isolation_level", "DEFERRED") is None and str(
            database_target
        ).endswith(".tmp"):
            return _FailingVacuumConnection(con)
        return con

    monkeypatch.setattr(backups.sqlite3, "connect", connect_with_vacuum_fault)
    summary = profiles.delete_account(erased["id"], actor_account_id=identity_store["id"])
    assert summary["deleted"] is True

    assert pre_snapshot_path.is_file()
    assert list(auth_dir.glob("*.tmp")) == []
    assert backups.has_pending_auth_backup_scrubs() is True
    assert database.read_tombstone_marker(erased["profile_id"])["scrub_pending"] is True

    status_after_fail = backups.identity_backup_status()
    assert status_after_fail["last_error"] is not None
    assert sqlite_msg in status_after_fail["last_error"]

    monkeypatch.setattr(backups.sqlite3, "connect", real_connect)
    retried = backups.retry_pending_auth_backup_scrubs()
    assert retried == 1
    assert backups.has_pending_auth_backup_scrubs() is False
    assert database.read_tombstone_marker(erased["profile_id"])["scrub_pending"] is False
    assert backups.identity_backup_status()["last_error"] is None
    assert pre_snapshot_path.is_file()
    raw = pre_snapshot_path.read_bytes()
    assert b"erasedvac" not in raw
    assert b"survivorvac" in raw
    assert survivor["id"].encode("utf-8") in raw


def test_auth_backup_scrub_staged_copy_corruption_rechecks_original_and_preserves_healthy_snapshot(
    identity_store, monkeypatch
):
    survivor = profiles.create_account(
        "survivorstage", _fake_cred("survivor-stage"), "Survivor Stage"
    )
    erased = profiles.create_account(
        "erasedstage", _fake_cred("erased-stage"), "Erased Stage"
    )
    with profile_scope(erased["profile_id"]):
        initialize(seed_demo=False)

    pre_snapshot = backups.create_auth_backup()
    auth_dir = backups.auth_backup_directory()
    pre_snapshot_path = auth_dir / f"{pre_snapshot['id']}.sqlite3"
    assert b"erasedstage" in pre_snapshot_path.read_bytes()

    real_copyfile = backups.shutil.copyfile

    def corrupt_staged_copy(src, dst, *args, **kwargs):
        Path(dst).write_bytes(b"corrupted staged copy bytes")
        return dst

    monkeypatch.setattr(backups.shutil, "copyfile", corrupt_staged_copy)
    summary = profiles.delete_account(erased["id"], actor_account_id=identity_store["id"])
    assert summary["deleted"] is True

    # Original snapshot is healthy so read-only re-check must preserve it.
    assert pre_snapshot_path.is_file()
    assert list(auth_dir.glob("*.tmp")) == []
    assert backups.has_pending_auth_backup_scrubs() is True
    assert backups.identity_backup_status()["last_error"] is not None

    monkeypatch.setattr(backups.shutil, "copyfile", real_copyfile)
    retried = backups.retry_pending_auth_backup_scrubs()
    assert retried == 1
    assert backups.has_pending_auth_backup_scrubs() is False
    assert backups.identity_backup_status()["last_error"] is None
    raw = pre_snapshot_path.read_bytes()
    assert b"erasedstage" not in raw
    assert b"survivorstage" in raw
    assert survivor["id"].encode("utf-8") in raw


def test_auth_backup_scrub_corrupt_snapshot_respects_recovery_hold_and_scrubs_healthy_siblings(
    identity_store,
):
    survivor = profiles.create_account(
        "survivorhold", _fake_cred("survivor-hold"), "Survivor Hold"
    )
    erased = profiles.create_account(
        "erasedhold", _fake_cred("erased-hold"), "Erased Hold"
    )
    with profile_scope(erased["profile_id"]):
        initialize(seed_demo=False)

    pre_snapshot = backups.create_auth_backup()
    auth_dir = backups.auth_backup_directory()
    healthy_path = auth_dir / f"{pre_snapshot['id']}.sqlite3"
    corrupt_path = auth_dir / "bookward-auth-20260101T000000Z-deadbeef.sqlite3"
    corrupt_path.write_bytes(b"not a valid sqlite database")
    assert b"erasedhold" in healthy_path.read_bytes()

    with profiles.auth_connect() as con:
        con.execute(
            "INSERT INTO auth_meta(key,value) VALUES(?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (backups.AUTH_BACKUP_HOLD_KEY, "2026-01-01T00:00:00Z"),
        )
        con.commit()
    assert backups.auth_recovery_hold_active() is True

    summary = profiles.delete_account(erased["id"], actor_account_id=identity_store["id"])
    assert summary["deleted"] is True

    # Under active recovery hold, corrupt snapshot is preserved and scrub is deferred,
    # while healthy sibling snapshots are still scrubbed.
    assert corrupt_path.is_file()
    assert healthy_path.is_file()
    assert list(auth_dir.glob("*.tmp")) == []
    healthy_raw = healthy_path.read_bytes()
    assert b"erasedhold" not in healthy_raw
    assert b"survivorhold" in healthy_raw
    assert survivor["id"].encode("utf-8") in healthy_raw
    assert backups.has_pending_auth_backup_scrubs() is True
    assert database.read_tombstone_marker(erased["profile_id"])["scrub_pending"] is True

    status_under_hold = backups.identity_backup_status()
    assert status_under_hold["last_error"] is not None
    assert "recovery hold" in status_under_hold["last_error"].casefold()

    # Once recovery hold is released, retry unlinks the genuinely corrupt snapshot
    # and clears pending scrub markers.
    backups.dismiss_auth_recovery_hold(confirm=True)
    assert backups.auth_recovery_hold_active() is False

    retried = backups.retry_pending_auth_backup_scrubs()
    assert retried == 1
    assert not corrupt_path.exists()
    assert healthy_path.is_file()
    assert backups.has_pending_auth_backup_scrubs() is False
    assert database.read_tombstone_marker(erased["profile_id"])["scrub_pending"] is False
    assert backups.identity_backup_status()["last_error"] is None


def test_offline_auth_restore_succeeds_under_hold_with_pending_scrub_and_corrupt_snapshot(
    identity_store, capsys
):
    from afterword_engine import auth_admin

    survivor = profiles.create_account(
        "survivorrestorehold",
        _fake_cred("survivor-restore-hold"),
        "Survivor Restore Hold",
    )
    erased = profiles.create_account(
        "erasedrestorehold",
        _fake_cred("erased-restore-hold"),
        "Erased Restore Hold",
    )
    with profile_scope(erased["profile_id"]):
        initialize(seed_demo=False)

    pre_snapshot = backups.create_auth_backup()
    auth_dir = backups.auth_backup_directory()
    healthy_path = auth_dir / f"{pre_snapshot['id']}.sqlite3"
    corrupt_path = auth_dir / "bookward-auth-20260101T000000Z-deadbeef.sqlite3"
    corrupt_path.write_bytes(b"not a valid sqlite database")

    with profiles.auth_connect() as con:
        con.execute(
            "INSERT INTO auth_meta(key,value) VALUES(?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (backups.AUTH_BACKUP_HOLD_KEY, "2026-01-01T00:00:00Z"),
        )
        con.commit()
    assert backups.auth_recovery_hold_active() is True

    summary = profiles.delete_account(erased["id"], actor_account_id=identity_store["id"])
    assert summary["deleted"] is True
    assert corrupt_path.is_file()
    assert backups.has_pending_auth_backup_scrubs() is True
    assert database.read_tombstone_marker(erased["profile_id"])["scrub_pending"] is True

    # Non-restore backups still retry pending scrubs and fail while hold defers corrupt removal.
    with pytest.raises(backups.BackupError, match="(?i)recovery hold"):
        backups.create_auth_backup()

    # Direct restore_auth_backup succeeds despite pending scrub + corrupt snapshot under hold.
    later_one = profiles.create_account(
        "laterrestoreone", _fake_cred("later-restore-one"), "Later Restore One"
    )
    before_direct_ids = {p.stem for p in auth_dir.glob("bookward-auth-*.sqlite3")}
    result = backups.restore_auth_backup(pre_snapshot["id"])
    assert result["restored"] is True

    after_direct_ids = {p.stem for p in auth_dir.glob("bookward-auth-*.sqlite3")}
    direct_safety_ids = after_direct_ids - before_direct_ids
    assert len(direct_safety_ids) == 1
    direct_safety_path = auth_dir / f"{next(iter(direct_safety_ids))}.sqlite3"
    assert b"laterrestoreone" in direct_safety_path.read_bytes()
    assert profiles.account_by_id(later_one["id"]) is None
    assert profiles.account_by_id(survivor["id"]) is not None
    assert profiles.account_by_id(erased["id"]) is None
    assert backups.auth_recovery_hold_active() is True
    assert corrupt_path.is_file()
    assert backups.has_pending_auth_backup_scrubs() is True
    assert database.read_tombstone_marker(erased["profile_id"])["scrub_pending"] is True

    # CLI auth_admin restore also succeeds under the same hold/pending-scrub conditions.
    later_two = profiles.create_account(
        "laterrestoretwo", _fake_cred("later-restore-two"), "Later Restore Two"
    )
    before_cli_ids = {p.stem for p in auth_dir.glob("bookward-auth-*.sqlite3")}
    auth_admin.main(["restore", pre_snapshot["id"], "--confirm"])
    assert "Identity registry restored." in capsys.readouterr().out

    after_cli_ids = {p.stem for p in auth_dir.glob("bookward-auth-*.sqlite3")}
    cli_safety_ids = after_cli_ids - before_cli_ids
    assert len(cli_safety_ids) == 1
    cli_safety_path = auth_dir / f"{next(iter(cli_safety_ids))}.sqlite3"
    assert b"laterrestoretwo" in cli_safety_path.read_bytes()
    assert profiles.account_by_id(later_two["id"]) is None
    assert profiles.account_by_id(survivor["id"]) is not None
    assert profiles.account_by_id(erased["id"]) is None
    assert backups.auth_recovery_hold_active() is True
    assert corrupt_path.is_file()
    assert backups.has_pending_auth_backup_scrubs() is True
    assert database.read_tombstone_marker(erased["profile_id"])["scrub_pending"] is True

    # Releasing the hold via auth_admin allows pending scrubs to finish and remove the corrupt snapshot.
    auth_admin.main(["release-hold", "auth-registry", "--confirm"])
    assert "Released recovery hold for auth-registry." in capsys.readouterr().out
    assert backups.auth_recovery_hold_active() is False

    retried = backups.retry_pending_auth_backup_scrubs()
    assert retried == 1
    assert not corrupt_path.exists()
    assert healthy_path.is_file()
    assert direct_safety_path.is_file()
    assert cli_safety_path.is_file()
    assert backups.has_pending_auth_backup_scrubs() is False
    assert database.read_tombstone_marker(erased["profile_id"])["scrub_pending"] is False
    for snap_file in auth_dir.glob("bookward-auth-*.sqlite3"):
        assert b"erasedrestorehold" not in snap_file.read_bytes()


def test_interrupted_self_delete_cleans_restore_journal_key_and_completes_via_scheduler(
    identity_store, monkeypatch
):
    self_pass = _fake_cred("self-retry")
    reader = profiles.create_account("selfretry", self_pass, "Self Retry")
    profile_id = reader["profile_id"]
    _populate_profile_activity(profile_id)
    pre_snapshot = backups.create_auth_backup()
    pre_snapshot_path = backups.auth_backup_directory() / f"{pre_snapshot['id']}.sqlite3"
    session_token, _ = profiles.create_session(reader["id"])

    # Simulate an interrupted #290 restore journal + key sidecar on the profile.
    journal = backups._restore_journal_path(profile_id)
    journal_key = backups._restore_journal_key_path(journal)
    journal.write_text(
        '{"backup_id": "bookward-20260101T000000Z-deadbeef", "started_at": "2026-01-01T00:00:00Z"}',
        encoding="utf-8",
    )
    journal_key.write_text(f"{_fake_cred('journal-sidecar')}\n", encoding="utf-8")
    backups._RESTORE_JOURNAL_ERRORS[str(journal)] = "simulated interrupted restore"
    assert backups.has_restore_journal(profile_id) is True

    real_purge = backups.purge_profile_backups
    fail_once = {"active": True}

    def flaky_purge(pid: str):
        if fail_once["active"]:
            fail_once["active"] = False
            raise OSError("transient filesystem busy during backup purge")
        return real_purge(pid)

    monkeypatch.setattr(backups, "purge_profile_backups", flaky_purge)

    with TestClient(app) as client:
        res = client.request(
            "DELETE",
            "/auth/account",
            headers={"x-bookward-session": session_token},
            json=_confirm_payload(self_pass, "DELETE"),
        )
        assert res.status_code == 503

        # Session was already revoked in Phase 1 before the filesystem error,
        # and the profile is already fenced by its tombstone.
        me = client.get("/auth/me", headers={"x-bookward-session": session_token})
        assert me.status_code == 401
        assert database.is_profile_tombstoned(profile_id) is True

    # Background scheduler completes the interrupted deletion automatically from the tombstone
    # without needing the user to have an active session.
    monkeypatch.setattr(backups, "BACKUP_INITIAL_DELAY_SECONDS", 0)
    monkeypatch.setattr(backups, "BACKUP_POLL_SECONDS", 0.05)

    async def run_scheduler_once():
        stop = asyncio.Event()

        async def stop_soon():
            await asyncio.sleep(0.03)
            stop.set()

        await asyncio.gather(stop_soon(), backups.backup_scheduler_loop(stop))

    asyncio.run(run_scheduler_once())

    assert not profile_database_path(profile_id).exists()
    assert not journal.exists()
    assert not journal_key.exists()
    assert backups.has_restore_journal(profile_id) is False
    assert str(journal) not in backups._RESTORE_JOURNAL_ERRORS
    with profile_scope(profile_id):
        assert not backups.backup_directory().exists()
    assert database.read_tombstone_marker(profile_id)["scrub_pending"] is False
    assert b"selfretry" not in pre_snapshot_path.read_bytes()
    with profiles.auth_connect() as con:
        remaining = con.execute(
            "SELECT id FROM accounts WHERE id=?", (reader["id"],)
        ).fetchone()
    assert remaining is None


def test_backup_file_unlink_error_and_interrupted_legacy_erasure_recover_on_startup(
    identity_store, monkeypatch
):
    # 1. Real per-file unlink OSError inside backups/<profile_id>/ triggers 503,
    #    keeps scrub_pending=True across an intervening create_auth_backup(),
    #    and finishes cleanly on engine startup.
    reader_cred = _fake_cred("startup-rec")
    reader = profiles.create_account("startuprec", reader_cred, "Startup Recovery")
    profile_id = reader["profile_id"]
    seeded = _populate_profile_activity(profile_id)
    session_token, _ = profiles.create_session(reader["id"])

    with profile_scope(profile_id):
        snap_file = backups.backup_directory() / f"{seeded['backup_id']}.sqlite3"
    assert snap_file.is_file()

    original_unlink = Path.unlink
    block_backup_unlink = {"enabled": True}

    def flaky_unlink(self: Path, *args, **kwargs):
        if block_backup_unlink["enabled"] and self == snap_file:
            raise OSError("Simulated permission error unlinking profile backup snapshot")
        return original_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", flaky_unlink)

    with TestClient(app) as client:
        res = client.request(
            "DELETE",
            "/auth/account",
            headers={"x-bookward-session": session_token},
            json=_confirm_payload(reader_cred, "DELETE"),
        )
        assert res.status_code == 503

    # Intervening auth backup before Phase 3 finishes must NOT clear scrub_pending.
    intervening_snap = backups.create_auth_backup()
    intervening_path = backups.auth_backup_directory() / f"{intervening_snap['id']}.sqlite3"
    assert backups.has_pending_auth_backup_scrubs() is True
    assert database.read_tombstone_marker(profile_id)["scrub_pending"] is True

    # Clear the filesystem fault and start the engine: lifespan finishes deletion & scrubs snapshots.
    block_backup_unlink["enabled"] = False
    _simulate_engine_restart()
    with TestClient(app):
        pass

    assert profiles.account_by_id(reader["id"]) is None
    assert not snap_file.exists()
    assert backups.has_pending_auth_backup_scrubs() is False
    assert database.read_tombstone_marker(profile_id)["scrub_pending"] is False
    assert b"startuprec" not in profiles.auth_path().read_bytes()
    assert b"startuprec" not in intervening_path.read_bytes()
    assert reader["id"].encode("utf-8") not in intervening_path.read_bytes()

    # 2. Interrupted legacy self-deletion (which has no .bookward-deleted file)
    #    persists erasure_pending in auth_meta and finishes automatically on startup.
    co_admin = profiles.create_account(
        "coadmin-rec", _fake_cred("coadmin-rec"), "Co-admin Recovery", role="admin"
    )
    _populate_profile_activity("legacy")
    _populate_profile_activity(co_admin["profile_id"])
    owner_session, _ = profiles.create_session(identity_store["id"])

    real_erase = database.erase_profile_database
    fail_legacy_once = {"enabled": True}

    def flaky_legacy_erase(pid: str, **kwargs):
        if pid == "legacy" and fail_legacy_once["enabled"]:
            fail_legacy_once["enabled"] = False
            raise OSError("Simulated I/O failure wiping legacy profile")
        return real_erase(pid, **kwargs)

    monkeypatch.setattr(database, "erase_profile_database", flaky_legacy_erase)

    with TestClient(app) as client:
        legacy_res = client.request(
            "DELETE",
            "/auth/account",
            headers={"x-bookward-session": owner_session},
            json=_confirm_payload(_fake_cred("owner"), "DELETE"),
        )
        assert legacy_res.status_code == 503

    with profiles.auth_connect() as con:
        pending_row = con.execute(
            "SELECT value FROM auth_meta WHERE key=?",
            (f"{profiles.ERASURE_PENDING_PREFIX}{identity_store['id']}",),
        ).fetchone()
    assert pending_row is not None
    assert "owner" not in pending_row["value"]

    # Engine startup completes the interrupted legacy erasure and removes erasure_pending.
    _simulate_engine_restart()
    with TestClient(app):
        pass

    assert profiles.account_by_id(identity_store["id"]) is None
    with profiles.auth_connect() as con:
        assert (
            con.execute(
                "SELECT 1 FROM auth_meta WHERE key=?",
                (f"{profiles.ERASURE_PENDING_PREFIX}{identity_store['id']}",),
            ).fetchone()
            is None
        )
    with profile_scope("legacy"):
        assert row("SELECT COUNT(*) AS count FROM reads")["count"] == 0
    assert b"owner" not in profiles.auth_path().read_bytes()


def test_auth_admin_restore_and_cli_recovery_enforce_lock_ownership(
    identity_store, capsys
):
    import fcntl
    import os
    import stat
    import subprocess
    import sys
    from afterword_engine import auth_admin
    from afterword_engine.secrets import auth_registry_key

    locked_cred = _fake_cred("locked-user")
    locked_user = profiles.create_account("lockedreader", locked_cred, "Locked Reader")
    _populate_profile_activity(locked_user["profile_id"])
    snap = backups.create_auth_backup()

    later_user = profiles.create_account("postsnap", _fake_cred("post-snap"), "Post Snap")
    later_pid = later_user["profile_id"]
    _populate_profile_activity(later_pid)
    later_journal = backups._restore_journal_path(later_pid)
    later_journal.write_text(
        '{"safety_backup": "bookward-20260101T000000Z-deadbeef"}',
        encoding="utf-8",
    )
    later_journal.chmod(0o600)

    for _ in range(profiles.LOGIN_FAILURE_LIMIT):
        assert (
            profiles.authenticate_local("lockedreader", _fake_cred("wrong-lock"), "127.0.0.1")
            is None
        )
    with pytest.raises(profiles.LoginRateLimitError):
        profiles.authenticate_local("lockedreader", locked_cred, "127.0.0.1")

    subprocess_env = os.environ.copy()
    subprocess_env["AFTERWORD_DB"] = str(settings.db)
    subprocess_env["AFTERWORD_BACKUP_DIR"] = str(settings.backup_dir)
    subprocess_env["AFTERWORD_SECRET_KEY"] = auth_registry_key().decode("ascii")

    with TestClient(app):
        lock_file = backups.engine_lock_path()
        assert lock_file.is_file()
        assert stat.S_IMODE(lock_file.stat().st_mode) == 0o600

        # A non-owner pid closing a duplicated lock fd must not release the owner's flock.
        with lock_file.open("rb") as observer:
            dup_fd = os.dup(observer.fileno())
        backups._release_advisory_lock_fd(dup_fd, owner_pid=os.getpid() + 100_000)
        probe_fd = os.open(lock_file, os.O_RDONLY)
        try:
            with pytest.raises(BlockingIOError):
                fcntl.flock(probe_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            os.close(probe_fd)

        auth_file = profiles.auth_path()
        stat_before = auth_file.stat()
        bytes_before = auth_file.read_bytes()
        capsys.readouterr()

        with pytest.raises(SystemExit) as exc_info:
            auth_admin.main(["restore", snap["id"], "--confirm"])
        assert exc_info.value.code != 0
        err_output = capsys.readouterr().err
        assert "Stop the engine service first" in err_output

        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "afterword_engine.auth_admin",
                "restore",
                snap["id"],
                "--confirm",
            ],
            env=subprocess_env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode != 0
        assert "Stop the engine service first" in proc.stderr

        stat_after = auth_file.stat()
        assert stat_after.st_ino == stat_before.st_ino
        assert stat_after.st_size == stat_before.st_size
        assert stat_after.st_mtime_ns == stat_before.st_mtime_ns
        assert auth_file.read_bytes() == bytes_before
        assert profiles.account_by_id(later_user["id"]) is not None

        # Online CLI commands (list, fenced, unlock, clear-journal) work while service runs,
        # except clear-journal must refuse if an in-flight profile restore holds profile_restore_lock.
        auth_admin.main(["list"])
        listed_stdout = capsys.readouterr().out
        assert snap["id"] in listed_stdout

        auth_admin.main(["fenced"])
        fenced_stdout = capsys.readouterr().out
        assert f"{later_pid}\tstatus=active\taccount=postsnap\tfenced" in fenced_stdout

        with backups.profile_restore_lock(
            profile_database_path(later_pid), purpose="restore"
        ):
            busy_clear = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "afterword_engine.auth_admin",
                    "clear-journal",
                    later_pid,
                    "--confirm",
                ],
                env=subprocess_env,
                capture_output=True,
                text=True,
                check=False,
            )
            assert busy_clear.returncode != 0
            assert (
                "Another restore or journal recovery operation is currently running"
                in busy_clear.stderr
            )
            assert backups.has_restore_journal(later_pid) is True

        auth_admin.main(["clear-journal", later_pid, "--confirm"])
        assert "Cleared restore journal" in capsys.readouterr().out
        assert backups.has_restore_journal(later_pid) is False

        auth_admin.main(["unlock", "lockedreader"])
        capsys.readouterr()
        unlocked = profiles.authenticate_local("lockedreader", locked_cred, "127.0.0.1")
        assert unlocked is not None
        assert unlocked["id"] == locked_user["id"]

    # While an offline identity-registry restore holds engine_process_lock(purpose='restore'),
    # concurrent engine startup, concurrent restore, unlock, and clear-journal all fail closed.
    later_journal.write_text(
        '{"safety_backup": "bookward-20260101T000000Z-deadbeef"}',
        encoding="utf-8",
    )
    later_journal.chmod(0o600)
    with backups.engine_process_lock(purpose="restore"):
        with pytest.raises(
            backups.BackupError,
            match="An offline identity-registry restore is currently running",
        ):
            with TestClient(app):
                pass

        for cli_args in (
            ["restore", snap["id"], "--confirm"],
            ["unlock", "lockedreader"],
            ["clear-journal", later_pid, "--confirm"],
        ):
            sub = subprocess.run(
                [sys.executable, "-m", "afterword_engine.auth_admin", *cli_args],
                env=subprocess_env,
                capture_output=True,
                text=True,
                check=False,
            )
            assert sub.returncode != 0
            assert "An offline identity-registry restore is currently running" in sub.stderr
        assert backups.has_restore_journal(later_pid) is True

    # Conversely, while a CLI recovery command holds guard_against_offline_auth_restore(),
    # starting an offline identity-registry restore fails closed without touching auth.sqlite3.
    with backups.guard_against_offline_auth_restore():
        busy_restore = subprocess.run(
            [
                sys.executable,
                "-m",
                "afterword_engine.auth_admin",
                "restore",
                snap["id"],
                "--confirm",
            ],
            env=subprocess_env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert busy_restore.returncode != 0
        assert (
            "Another Bookward recovery command is currently running"
            in busy_restore.stderr
        )
        assert profiles.account_by_id(later_user["id"]) is not None


def test_offline_auth_restore_preserves_live_profiles_and_interrupted_restore_journals(
    identity_store, monkeypatch, capsys
):
    import stat
    from cryptography.fernet import Fernet
    from afterword_engine import auth_admin
    from afterword_engine.secrets import unseal

    kept = profiles.create_account("kept-member", _fake_cred("kept-member"), "Kept Member")
    _populate_profile_activity(kept["profile_id"])
    kept_session, _ = profiles.create_session(kept["id"])
    kept_token = profiles.create_profile_api_token(kept["profile_id"], "kept-cli")["token"]
    snap = backups.create_auth_backup()

    # Create two newer profiles after snap: one healthy with encrypted data + backup,
    # and one fenced by an interrupted restore journal.
    newer_live = profiles.create_account(
        "newer-live", _fake_cred("newer-live"), "Newer Live"
    )
    newer_live_pid = newer_live["profile_id"]
    with profile_scope(newer_live_pid):
        initialize(seed_demo=False)
        encrypted_marker = seal("preserved-live-profile-payload")
        with transaction() as con:
            con.execute(
                "INSERT OR REPLACE INTO settings(key,value,secret) VALUES('live_note',?,1)",
                (encrypted_marker,),
            )
            con.execute(
                "INSERT INTO reads(title,author,rating,source) VALUES(?,?,?,?)",
                ("Preserved Live Book", "Ursula K. Le Guin", 5.0, "goodreads"),
            )
        newer_live_key_path = installation_key_path()
        newer_live_snap = backups.create_backup()
    newer_live_db_path = profile_database_path(newer_live_pid)
    newer_live_backup_dir = Path(settings.backup_dir) / newer_live_pid
    assert stat.S_IMODE(newer_live_db_path.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(newer_live_key_path.stat().st_mode) == 0o600
    newer_live_session, _ = profiles.create_session(newer_live["id"])
    newer_live_token = profiles.create_profile_api_token(
        newer_live_pid, "newer-live-cli"
    )["token"]

    fenced_newer = profiles.create_account(
        "newer-fenced", _fake_cred("newer-fenced"), "Newer Fenced"
    )
    fenced_pid = fenced_newer["profile_id"]
    _populate_profile_activity(fenced_pid)
    fenced_db_path = profile_database_path(fenced_pid)
    with profile_scope(fenced_pid):
        fenced_key_path = installation_key_path()
    fenced_backup_dir = Path(settings.backup_dir) / fenced_pid
    journal = backups._restore_journal_path(fenced_pid)
    journal_key = backups._restore_journal_key_path(journal)
    journal_payload = (
        '{"safety_backup": "bookward-20260101T000000Z-aaaa1111", '
        '"selected_backup": "bookward-20260101T000000Z-bbbb2222"}'
    )
    journal.write_text(journal_payload, encoding="utf-8")
    journal.chmod(0o600)
    saved_journal_key = Fernet.generate_key()
    journal_key.write_bytes(saved_journal_key)
    journal_key.chmod(0o600)
    fenced_db_bytes_before = fenced_db_path.read_bytes()

    # Simulated swap failure leaves auth.sqlite3, live profile DBs, keys, journals, and backups untouched.
    real_replace = backups._replace_auth_registry
    fail_once = {"active": True}

    def fail_first_replace(staged, live, on_replace=None):
        if fail_once["active"]:
            fail_once["active"] = False
            raise OSError("simulated swap failure")
        return real_replace(staged, live, on_replace=on_replace)

    monkeypatch.setattr(backups, "_replace_auth_registry", fail_first_replace)
    with pytest.raises(OSError, match="simulated swap failure"):
        backups.restore_auth_backup(snap["id"])

    assert profiles.account_by_id(newer_live["id"]) is not None
    assert newer_live_db_path.is_file()
    assert newer_live_key_path.is_file()
    assert journal.is_file()
    assert journal_key.read_bytes() == saved_journal_key
    assert fenced_db_path.read_bytes() == fenced_db_bytes_before

    # Offline restore succeeds once swap succeeds: revokes sessions/tokens while preserving all live profile data & journals.
    capsys.readouterr()
    auth_admin.main(["restore", snap["id"], "--confirm"])
    assert "Identity registry restored." in capsys.readouterr().out
    pre_restore_safety_ids = [
        item["id"]
        for item in backups.identity_backup_status()["backups"]
        if item["id"] != snap["id"]
    ]
    assert len(pre_restore_safety_ids) == 2
    pre_restore_safety_id = pre_restore_safety_ids[0]

    assert profiles.resolve_session(kept_session) is None
    assert profiles.resolve_session(newer_live_session) is None
    assert profiles.authenticate_api_token(kept_token) is None
    assert profiles.authenticate_api_token(newer_live_token) is None
    assert profiles.account_by_id(newer_live["id"]) is None
    assert profiles.account_by_id(fenced_newer["id"]) is None
    assert profiles.account_by_id(kept["id"]) is not None

    assert newer_live_db_path.is_file()
    assert newer_live_key_path.is_file()
    assert (newer_live_backup_dir / f"{newer_live_snap['id']}.sqlite3").is_file()
    assert fenced_db_path.is_file()
    assert fenced_db_path.read_bytes() == fenced_db_bytes_before
    assert fenced_key_path.is_file()
    assert any(fenced_backup_dir.glob("bookward-*.sqlite3"))
    assert journal.is_file()
    assert journal.read_text(encoding="utf-8") == journal_payload
    assert journal_key.read_bytes() == saved_journal_key

    # Scheduled backup ticks must not prune or delete preserved unattached profile backups,
    # and while fenced_pid has an active restore journal, scheduled auth-registry backups
    # continue while retention=1 pruning stays paused so pre_restore_safety_id survives.
    monkeypatch.setattr(settings, "backup_retention_count", 1)
    monkeypatch.setattr(settings, "backup_interval_hours", 1)
    monkeypatch.setattr(backups, "BACKUP_INITIAL_DELAY_SECONDS", 0)
    monkeypatch.setattr(backups, "BACKUP_POLL_SECONDS", 0.05)

    class _SingleTickStopEvent(asyncio.Event):
        def __init__(self) -> None:
            super().__init__()
            self._tick_started = False

        def is_set(self) -> bool:
            if not super().is_set():
                self._tick_started = True
                return False
            return True

        async def wait(self) -> bool:
            if self._tick_started:
                self.set()
            return await super().wait()

    monkeypatch.setattr(
        backups,
        "_utc_now",
        lambda: datetime.now(UTC) + timedelta(days=30),
    )
    asyncio.run(
        asyncio.wait_for(backups.backup_scheduler_loop(_SingleTickStopEvent()), timeout=10)
    )
    assert (newer_live_backup_dir / f"{newer_live_snap['id']}.sqlite3").is_file()
    assert any(fenced_backup_dir.glob("bookward-*.sqlite3"))
    post_tick_auth_status = backups.identity_backup_status()
    assert post_tick_auth_status["retention_paused"] is True
    post_tick_auth_ids = {item["id"] for item in post_tick_auth_status["backups"]}
    assert {snap["id"], *pre_restore_safety_ids} < post_tick_auth_ids
    assert len(post_tick_auth_ids) == 4

    # #437 CLI 'fenced' and /admin/accounts surface the preserved unattached fenced profile,
    # and 'clear-journal --confirm' can clear it while protecting existing snapshots.
    capsys.readouterr()
    auth_admin.main(["fenced"])
    fenced_out = capsys.readouterr().out
    assert f"{fenced_pid}\tstatus=unattached\taccount=-\tfenced" in fenced_out
    assert newer_live_pid not in fenced_out

    owner_session, _ = profiles.create_session(identity_store["id"])
    with TestClient(app) as client:
        admin_listing = client.get(
            "/admin/accounts", headers={"x-bookward-session": owner_session}
        )
        assert admin_listing.status_code == 200
        assert [
            item["profile_id"]
            for item in admin_listing.json()["unattached_fenced_profiles"]
        ] == [fenced_pid]

        with sqlite3.connect(fenced_db_path) as con:
            reads_before_clear = con.execute("SELECT * FROM reads ORDER BY id").fetchall()
        auth_admin.main(["clear-journal", fenced_pid, "--confirm"])
        assert f"Cleared restore journal for profile {fenced_pid}." in capsys.readouterr().out
        assert not journal.exists()
        assert not journal_key.exists()
        with profile_scope(fenced_pid):
            assert backups.recovery_hold_active()
        with sqlite3.connect(fenced_db_path) as con:
            assert con.execute("SELECT * FROM reads ORDER BY id").fetchall() == reads_before_clear

    # Restoring the pre-restore safety auth-registry snapshot reconnects newer_live to its intact live DB & secret key.
    assert pre_restore_safety_id in {
        item["id"] for item in backups.identity_backup_status()["backups"]
    }
    auth_admin.main(["restore", pre_restore_safety_id, "--confirm"])
    capsys.readouterr()

    assert profiles.account_by_id(newer_live["id"]) is not None
    with profile_scope(newer_live_pid):
        assert (
            unseal(row("SELECT value FROM settings WHERE key='live_note'")["value"])
            == "preserved-live-profile-payload"
        )
        assert (
            row("SELECT title FROM reads WHERE title='Preserved Live Book'")["title"]
            == "Preserved Live Book"
        )
    with profile_scope(kept["profile_id"]):
        assert (
            unseal(row("SELECT value FROM settings WHERE key='custom_secret'")["value"])
            == "integration-placeholder"
        )


def test_interrupted_restores_preserve_account_tombstones_and_scrub_obligations(
    identity_store, tmp_path, monkeypatch, capsys
):
    from cryptography.fernet import Fernet
    from afterword_engine import auth_admin

    survivor = profiles.create_account("tomb-survivor", _fake_cred("tomb-surv"))
    _populate_profile_activity(survivor["profile_id"])

    erased = profiles.create_account("tomberased", _fake_cred("tomb-erased"), "Tomb Erased")
    erased_pid = erased["profile_id"]
    _populate_profile_activity(erased_pid)
    with profile_scope(erased_pid):
        erased_safety = backups.create_backup()
        erased_backup_dir = backups.backup_directory()
    saved_profile_snap = tmp_path / f"{erased_safety['id']}.sqlite3"
    saved_profile_key = tmp_path / f"{erased_safety['id']}.secret.key"
    saved_profile_snap.write_bytes(
        (erased_backup_dir / f"{erased_safety['id']}.sqlite3").read_bytes()
    )
    saved_profile_key.write_bytes(
        (erased_backup_dir / f"{erased_safety['id']}.secret.key").read_bytes()
    )

    pre_erase_auth_snap = backups.create_auth_backup()
    auth_dir = backups.auth_backup_directory()
    saved_auth_bytes = (auth_dir / f"{pre_erase_auth_snap['id']}.sqlite3").read_bytes()

    # Permanently delete the account so .bookward-deleted tombstone is on disk and initial scrub completes.
    profiles.delete_account(erased["id"], actor_account_id=identity_store["id"])
    assert database.is_profile_tombstoned(erased_pid) is True
    assert backups.has_pending_auth_backup_scrubs() is False

    # 1. Interrupted profile restore colliding with a tombstone must never resurrect the profile DB or clear the tombstone.
    erased_backup_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    restored_snap_copy = erased_backup_dir / f"{erased_safety['id']}.sqlite3"
    restored_key_copy = erased_backup_dir / f"{erased_safety['id']}.secret.key"
    restored_snap_copy.write_bytes(saved_profile_snap.read_bytes())
    restored_snap_copy.chmod(0o600)
    restored_key_copy.write_bytes(saved_profile_key.read_bytes())
    restored_key_copy.chmod(0o600)

    journal = backups._restore_journal_path(erased_pid)
    journal_key = backups._restore_journal_key_path(journal)
    journal.write_text(
        f'{{"safety_backup": "{erased_safety["id"]}", "had_key_file": true}}',
        encoding="utf-8",
    )
    journal.chmod(0o600)
    journal_key.write_bytes(Fernet.generate_key())
    journal_key.chmod(0o600)

    with profile_scope(erased_pid):
        with pytest.raises(database.ProfileDeletedError):
            backups.recover_interrupted_restore()
    assert not profile_database_path(erased_pid).exists()
    assert database.is_profile_tombstoned(erased_pid) is True

    with pytest.raises(SystemExit) as clear_err:
        auth_admin.main(["clear-journal", erased_pid, "--confirm"])
    assert clear_err.value.code == 2
    assert "Account deletion is incomplete" in capsys.readouterr().err

    # 2. Interrupted offline auth restore crashing right after swapping auth.sqlite3
    # still cleans tombstoned artifacts and preserves pending auth-backup scrub obligations.
    imported_id = "bookward-auth-20260103T000000Z-feedface"
    imported_path = auth_dir / f"{imported_id}.sqlite3"
    imported_path.write_bytes(saved_auth_bytes)
    imported_path.chmod(0o600)
    assert b"tomberased" in imported_path.read_bytes()

    real_record_state = backups._record_auth_backup_state

    def crash_post_swap(*, attempted_at=None, success_at=None, restore_at=None, error=None):
        if restore_at is not None:
            raise RuntimeError("simulated post-swap crash")
        return real_record_state(
            attempted_at=attempted_at,
            success_at=success_at,
            restore_at=restore_at,
            error=error,
        )

    monkeypatch.setattr(backups, "_record_auth_backup_state", crash_post_swap)
    with pytest.raises(RuntimeError, match="simulated post-swap crash"):
        backups.restore_auth_backup(imported_id)

    assert database.is_profile_tombstoned(erased_pid) is True
    assert not profile_database_path(erased_pid).exists()
    assert not journal.exists()
    assert not journal_key.exists()
    assert not erased_backup_dir.exists()
    assert backups.has_pending_auth_backup_scrubs() is True

    # Next engine startup finishes scrubbing the imported snapshot in backups/auth-registry/.
    monkeypatch.setattr(backups, "_record_auth_backup_state", real_record_state)
    with TestClient(app):
        pass

    assert backups.has_pending_auth_backup_scrubs() is False
    assert profiles.account_by_id(erased["id"]) is None
    assert database.is_profile_tombstoned(erased_pid) is True
    for snap_file in auth_dir.glob("bookward-auth-*.sqlite3"):
        assert b"tomberased" not in snap_file.read_bytes()


def test_restore_off_host_snapshot_scrubs_tombstoned_active_and_disabled_accounts(
    identity_store, tmp_path, capsys
):
    from afterword_engine import auth_admin

    survivor = profiles.create_account("survivor-offhost", _fake_cred("surv-off"), "Survivor")
    _populate_profile_activity(survivor["profile_id"])

    erased_active = profiles.create_account(
        "erasedactive", _fake_cred("erase-act"), "Erased Active"
    )
    profiles.link_oidc_identity(
        erased_active["id"],
        "https://idp.example.test",
        "offhost-sub-active",
        "erasedactive@example.test",
    )
    profiles.create_profile_api_token(erased_active["profile_id"], "active-tok")
    assert (
        profiles.authenticate_local("erasedactive", _fake_cred("bad-act"), "127.0.0.1") is None
    )
    _populate_profile_activity(erased_active["profile_id"])

    erased_disabled = profiles.create_account(
        "eraseddisabled", _fake_cred("erase-dis"), "Erased Disabled"
    )
    _populate_profile_activity(erased_disabled["profile_id"])
    profiles.set_account_status(erased_disabled["id"], "disabled")

    off_host_snap = backups.create_auth_backup()
    auth_dir = backups.auth_backup_directory()
    off_host_src = auth_dir / f"{off_host_snap['id']}.sqlite3"
    saved_off_host_bytes = tmp_path / "off-host-copy.sqlite3"
    saved_off_host_bytes.write_bytes(off_host_src.read_bytes())

    # Permanently delete both accounts on this host, leaving .bookward-deleted tombstones.
    profiles.delete_account(erased_active["id"], actor_account_id=identity_store["id"])
    profiles.delete_account(erased_disabled["id"], actor_account_id=identity_store["id"])
    assert database.is_profile_tombstoned(erased_active["profile_id"]) is True
    assert database.is_profile_tombstoned(erased_disabled["profile_id"]) is True

    # Operator copies the older off-host snapshot back into backups/auth-registry/ and restores.
    off_host_id = "bookward-auth-20260102T000000Z-abcd1234"
    imported_snap_path = auth_dir / f"{off_host_id}.sqlite3"
    imported_snap_path.write_bytes(saved_off_host_bytes.read_bytes())
    imported_snap_path.chmod(0o600)
    assert b"erasedactive" in imported_snap_path.read_bytes()
    assert b"eraseddisabled" in imported_snap_path.read_bytes()

    auth_admin.main(["restore", off_host_id, "--confirm"])
    assert "Identity registry restored." in capsys.readouterr().out

    # Restored live auth.sqlite3 immediately excludes both tombstoned accounts and their PII bytes.
    assert profiles.account_by_id(erased_active["id"]) is None
    assert profiles.account_by_id(erased_disabled["id"]) is None
    assert profiles.account_by_id(survivor["id"]) is not None
    live_bytes = profiles.auth_path().read_bytes()
    for forbidden in (
        b"erasedactive",
        b"Erased Active",
        b"offhost-sub-active",
        b"erasedactive@example.test",
        b"eraseddisabled",
        b"Erased Disabled",
    ):
        assert forbidden not in live_bytes

    assert not profile_database_path(erased_active["profile_id"]).exists()
    assert not profile_database_path(erased_disabled["profile_id"]).exists()
    assert backups.has_pending_auth_backup_scrubs() is True

    # Starting the engine scrubs the imported snapshot in backups/auth-registry/ too.
    with TestClient(app):
        pass

    assert backups.has_pending_auth_backup_scrubs() is False
    for snap_file in auth_dir.glob("bookward-auth-*.sqlite3"):
        raw = snap_file.read_bytes()
        assert b"erasedactive" not in raw
        assert b"eraseddisabled" not in raw
        assert b"survivor-offhost" in raw


def test_startup_recovery_and_auth_endpoints_reject_tombstoned_profiles(identity_store):
    import hashlib

    active_cred = _fake_cred("tomb-active")
    tomb_active = profiles.create_account("tombactive", active_cred, "Tomb Active")
    tomb_disabled = profiles.create_account(
        "tombdisabled", _fake_cred("tomb-disabled"), "Tomb Disabled"
    )
    _populate_profile_activity(tomb_active["profile_id"])
    _populate_profile_activity(tomb_disabled["profile_id"])

    profiles.link_oidc_identity(
        tomb_active["id"],
        "https://idp.example.test",
        "tomb-oidc-sub",
        "tombactive@example.test",
    )
    active_session, _ = profiles.create_session(tomb_active["id"])
    cached_token = profiles.create_profile_api_token(tomb_active["profile_id"], "cached")["token"]
    uncached_token = profiles.create_profile_api_token(
        tomb_active["profile_id"], "uncached"
    )["token"]
    assert profiles.authenticate_api_token(cached_token) is not None
    assert profiles.has_cached_api_token(cached_token) is True

    profiles.set_account_status(tomb_disabled["id"], "disabled")

    # Simulate pre-existing on-disk .bookward-deleted tombstones while accounts remain in auth.sqlite3.
    database.erase_profile_database(
        tomb_active["profile_id"], tombstone_metadata={"scrub_pending": True}
    )
    database.erase_profile_database(
        tomb_disabled["profile_id"], tombstone_metadata={"scrub_pending": True}
    )
    backups.purge_profile_backups(tomb_active["profile_id"])
    backups.purge_profile_backups(tomb_disabled["profile_id"])

    # Before startup recovery runs, all session, login, OIDC, and token checks reject as unauthenticated.
    assert profiles.resolve_session(active_session) is None
    assert (
        profiles.list_account_sessions(
            tomb_active["id"],
            current_token_hash=hashlib.sha256(active_session.encode()).hexdigest(),
        )
        == []
    )
    assert profiles.authenticate_local("tombactive", active_cred, "127.0.0.1") is None
    assert (
        profiles.resolve_oidc_identity("https://idp.example.test", "tomb-oidc-sub").status
        == "disabled"
    )
    assert (
        profiles.account_for_oidc_identity("https://idp.example.test", "tomb-oidc-sub") is None
    )
    assert profiles.authenticate_api_token(cached_token) is None
    assert profiles.authenticate_api_token(uncached_token) is None
    with pytest.raises(LookupError):
        profiles.create_session(tomb_active["id"])

    # Also verify HTTP /auth/me, /auth/login, and /api/v1/me return 401 when tombstoned at runtime.
    runtime_cred = _fake_cred("runtime-tomb")
    runtime_user = profiles.create_account("runtimetomb", runtime_cred, "Runtime Tomb")
    _populate_profile_activity(runtime_user["profile_id"])
    runtime_session, _ = profiles.create_session(runtime_user["id"])
    runtime_api_token = profiles.create_profile_api_token(
        runtime_user["profile_id"], "runtime-tok"
    )["token"]

    with TestClient(app) as client:
        # Startup lifespan reconciled both tomb_active ('active') and tomb_disabled ('disabled').
        assert profiles.account_by_id(tomb_active["id"]) is None
        assert profiles.account_by_id(tomb_disabled["id"]) is None

        # Mark runtime_user's profile tombstoned mid-run while its account/session row is still 'active'.
        database.erase_profile_database(
            runtime_user["profile_id"], tombstone_metadata={"scrub_pending": False}
        )

        me_res = client.get("/auth/me", headers={"x-bookward-session": runtime_session})
        assert me_res.status_code == 401
        assert "no-store" in me_res.headers.get("cache-control", "")

        login_res = client.post(
            "/auth/login",
            json={"username": "runtimetomb", "".join(("pass", "word")): runtime_cred},
        )
        assert login_res.status_code == 401

        token_res = client.get(
            "/api/v1/me",
            headers={"Authorization": f"Bearer {runtime_api_token}"},
        )
        assert token_res.status_code == 401


def test_reset_history_preserves_shortlist_clears_feedback_disconnects_rss_and_rescores_discover(
    identity_store,
):
    reader_pass = _fake_cred("shortlist-reset-1")
    reader = profiles.create_account("shortlist-reader", reader_pass, "Shortlist Reader")
    profile_id = reader["profile_id"]
    seeded = _populate_profile_activity(profile_id)
    session_token, _ = profiles.create_session(reader["id"])

    with profile_scope(profile_id):
        source_id = seeded["source_id"]
        rss_secret = seal("https://www.goodreads.com/review/list_rss/12345?key=secret")
        with transaction() as con:
            con.execute(
                "INSERT OR REPLACE INTO settings(key,value,secret) VALUES('goodreads_rss_url',?,1)",
                (rss_secret,),
            )
            for key, value in (
                ("goodreads_rss_last_sync_at", "2026-11-28T01:00:00+00:00"),
                ("goodreads_rss_last_status", "complete"),
                ("goodreads_rss_last_attempt_at", "2026-11-28T01:00:00+00:00"),
                ("goodreads_rss_last_error", ""),
                ("goodreads_rss_last_scheduled_date", "2026-11-28"),
            ):
                con.execute(
                    "INSERT OR REPLACE INTO settings(key,value,secret) VALUES(?,?,0)",
                    (key, value),
                )

            def _insert_candidate(title: str, status: str, quality_status: str = "accepted") -> int:
                norm = f"{title.lower()} tamsyn muir"
                con.execute(
                    "INSERT INTO candidates("
                    "title,author,description,genres,source_id,status,score,explanation,normalized_key"
                    ") VALUES(?,?,?,?,?,?,42.5,'[\"Prior reason\"]',?)",
                    (
                        title,
                        "Tamsyn Muir",
                        f"{title} space necromancy adventure.",
                        '["science fiction","fantasy"]',
                        source_id,
                        status,
                        norm,
                    ),
                )
                cid = int(
                    con.execute(
                        "SELECT id FROM candidates WHERE normalized_key=?", (norm,)
                    ).fetchone()[0]
                )
                con.execute(
                    "UPDATE candidate_quality SET quality_status=?,audit_version='test' "
                    "WHERE candidate_id=?",
                    (quality_status, cid),
                )
                return cid

            saved_id = _insert_candidate("Alecto Saved", "saved")
            imported_id = _insert_candidate("Alecto Imported", "imported")
            deferred_id = _insert_candidate("Alecto Deferred", "maybe_later")
            user_passed_id = _insert_candidate("Alecto Passed", "rejected")
            quality_rejected_id = _insert_candidate(
                "Unverified Pamphlet", "rejected", quality_status="rejected"
            )
            con.execute(
                "INSERT INTO librarr_imports(candidate_id,idempotency_key,status,remote_id) "
                "VALUES(?,?,?,?)",
                (imported_id, "idemp-shortlist-imported", "queued", "ext-shortlist"),
            )
            con.execute(
                "INSERT INTO feedback(candidate_id,action,previous_status) VALUES(?,?,?)",
                (saved_id, "save", "recommended"),
            )
            con.execute(
                "INSERT INTO feedback(candidate_id,action,previous_status) VALUES(?,?,?)",
                (user_passed_id, "reject", "recommended"),
            )

    with TestClient(app) as client:
        res = client.post(
            "/auth/account/reset-history",
            headers={"x-bookward-session": session_token},
            json=_confirm_payload(reader_pass, "RESET"),
        )
        assert res.status_code == 200
        payload = res.json()
        assert payload["reset"] is True
        assert payload["job_id"]

    with profile_scope(profile_id):
        assert row("SELECT COUNT(*) AS count FROM feedback")["count"] == 0
        assert (
            row(
                "SELECT COUNT(*) AS count FROM settings "
                "WHERE key='goodreads_rss_url' OR key GLOB 'goodreads_rss_last_*'"
            )["count"]
            == 0
        )
        assert (
            queue_goodreads_rss_if_due(datetime(2026, 11, 29, 3, 0, tzinfo=UTC))
            is None
        )
        assert row("SELECT COUNT(*) AS count FROM librarr_imports")["count"] == 2

        for cid, expected_status in (
            (saved_id, "saved"),
            (imported_id, "imported"),
            (seeded["candidate_id"], "new"),
            (deferred_id, "new"),
            (user_passed_id, "new"),
            (quality_rejected_id, "rejected"),
        ):
            cand = row(
                "SELECT status, score, explanation, score_batch_id FROM candidates WHERE id=?",
                (cid,),
            )
            assert cand is not None
            assert cand["status"] == expected_status
            assert cand["score"] == 0
            assert cand["explanation"] == "[]"
            assert cand["score_batch_id"] is None

        # Running the queued post-reset score job repopulates Discover without overwriting Shortlist items.
        scored_count = asyncio.run(score_all("local", "hashing-768", "", ""))
        assert scored_count >= 3
        assert row("SELECT status FROM candidates WHERE id=?", (saved_id,))["status"] == "saved"
        assert (
            row("SELECT status FROM candidates WHERE id=?", (imported_id,))["status"]
            == "imported"
        )
        assert (
            row("SELECT status FROM candidates WHERE id=?", (seeded["candidate_id"],))[
                "status"
            ]
            == "recommended"
        )
        assert (
            row("SELECT status FROM candidates WHERE id=?", (deferred_id,))["status"]
            == "recommended"
        )
        assert (
            row("SELECT status FROM candidates WHERE id=?", (user_passed_id,))["status"]
            == "recommended"
        )
        assert (
            row("SELECT status FROM candidates WHERE id=?", (quality_rejected_id,))[
                "status"
            ]
            == "rejected"
        )


def test_reset_profile_history_fences_prior_fenced_async_jobs_with_restore_epoch_error(
    identity_store,
):
    reader = profiles.create_account("fenced-reset", _fake_cred("fenced-reset-1"))
    profile_id = reader["profile_id"]
    _populate_profile_activity(profile_id)

    epoch_bound = Event()
    proceed_to_commit = Event()

    @database.fenced_async
    async def stale_background_mutation():
        with connect() as con:
            assert database.read_restore_epoch(con) == 0
        epoch_bound.set()
        await asyncio.to_thread(proceed_to_commit.wait, 5)
        with transaction() as con:
            con.execute(
                "INSERT INTO reads(title,author,rating,source) VALUES(?,?,?,?)",
                ("Stale Read", "Ghost Worker", 5.0, "goodreads"),
            )

    errors: list[BaseException] = []

    def run_stale_task():
        with profile_scope(profile_id):
            try:
                asyncio.run(stale_background_mutation())
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)

    worker = Thread(target=run_stale_task)
    worker.start()
    assert epoch_bound.wait(timeout=5)

    database.reset_profile_history(profile_id)
    proceed_to_commit.set()
    worker.join(timeout=5)

    assert len(errors) == 1
    assert isinstance(errors[0], database.RestoreEpochError)
    with profile_scope(profile_id):
        with connect() as con:
            assert database.read_restore_epoch(con) >= 1
        assert row("SELECT COUNT(*) AS count FROM reads")["count"] == 0


def test_interaction_personalization_and_score_all_ignore_undone_feedback_when_events_empty(
    identity_store,
):
    reader = profiles.create_account("undone-fb", _fake_cred("undone-fb-1"))
    profile_id = reader["profile_id"]
    seeded = _populate_profile_activity(profile_id)

    with profile_scope(profile_id):
        source_id = seeded["source_id"]
        with transaction() as con:
            con.execute("DELETE FROM recommendation_events")
            con.execute(
                "INSERT INTO candidates("
                "title,author,description,genres,source_id,status,normalized_key"
                ") VALUES(?,?,?,?,?,'saved',?)",
                (
                    "Active Saved Book",
                    "Becky Chambers",
                    "Hopeful spacefarer novella.",
                    '["science fiction"]',
                    source_id,
                    "active saved book becky chambers",
                ),
            )
            active_saved_id = int(
                con.execute(
                    "SELECT id FROM candidates WHERE normalized_key='active saved book becky chambers'"
                ).fetchone()[0]
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',audit_version='test' "
                "WHERE candidate_id=?",
                (active_saved_id,),
            )
            con.execute(
                "INSERT INTO candidates("
                "title,author,description,genres,source_id,status,normalized_key"
                ") VALUES(?,?,?,?,?,'recommended',?)",
                (
                    "Undone Passed Book",
                    "Tamsyn Muir",
                    "Necromancers and locked-tomb mysteries.",
                    '["science fiction","fantasy"]',
                    source_id,
                    "undone passed book tamsyn muir",
                ),
            )
            undone_passed_id = int(
                con.execute(
                    "SELECT id FROM candidates WHERE normalized_key='undone passed book tamsyn muir'"
                ).fetchone()[0]
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',audit_version='test' "
                "WHERE candidate_id=?",
                (undone_passed_id,),
            )
            con.execute(
                "INSERT INTO feedback(candidate_id,action,previous_status,undone_at) "
                "VALUES(?,?,?,NULL)",
                (active_saved_id, "save", "recommended"),
            )
            con.execute(
                "INSERT INTO feedback(candidate_id,action,previous_status,undone_at) "
                "VALUES(?,?,?,?)",
                (undone_passed_id, "reject", "recommended", "2026-11-28T00:00:00+00:00"),
            )

        events = load_interaction_events()
        assert [(item["candidate_id"], item["event_type"]) for item in events] == [
            (active_saved_id, "save")
        ]

        # Also verify score_all does not pull an undone-rejected non-servable candidate into embeddings
        # or penalize similar candidates via undone feedback.
        with transaction() as con:
            con.execute(
                "UPDATE candidates SET status='rejected' WHERE id=?",
                (undone_passed_id,),
            )
            con.execute("DELETE FROM embeddings")
        asyncio.run(score_all("local", "hashing-768", "", ""))
        embedded_ids = {
            int(item["entity_id"])
            for item in rows(
                "SELECT entity_id FROM embeddings WHERE entity_type='candidate'"
            )
        }
        assert active_saved_id in embedded_ids
        assert undone_passed_id not in embedded_ids


def test_reset_history_cancels_derived_jobs_and_resets_digest_cursor(identity_store):
    reader = profiles.create_account("reset-job-cleanup", _fake_cred("reset-job-cleanup"))
    profile_id = reader["profile_id"]
    with profile_scope(profile_id):
        initialize(seed_demo=False)
        with transaction() as con:
            con.execute(
                "INSERT OR REPLACE INTO settings(key,value,secret) VALUES(?,?,0)",
                ("digest_last_period", "2026-W48"),
            )
            active_kinds = (
                "score",
                "rebuild_embeddings",
                "read_work_identities",
                "read_metadata",
                "digest",
                "digest:manual",
                "digest:force",
                "digest:test:periodic",
                "notification_retry:17",
                "association:openlibrary",
            )
            active_job_ids = []
            for index, kind in enumerate(active_kinds):
                job_id = f"reset-derived-{index}"
                status = "running" if index % 2 else "queued"
                started_at = (
                    "2026-11-30T12:00:00+00:00" if status == "running" else None
                )
                con.execute(
                    "INSERT INTO jobs(id,kind,status,attempts,started_at) VALUES(?,?,?,?,?)",
                    (job_id, kind, status, 2, started_at),
                )
                active_job_ids.append(job_id)
            rss_job_ids = []
            for index, status in enumerate(("queued", "running", "complete")):
                job_id = f"reset-rss-{index}"
                con.execute(
                    "INSERT INTO jobs(id,kind,status) VALUES(?,?,?)",
                    (job_id, "goodreads_rss", status),
                )
                rss_job_ids.append(job_id)
            con.execute(
                "INSERT INTO jobs(id,kind,status,attempts,started_at) VALUES(?,?,?,?,?)",
                ("reset-preserved-complete", "digest", "complete", 1, None),
            )
            con.execute(
                "INSERT INTO jobs(id,kind,status,attempts,started_at) VALUES(?,?,?,?,?)",
                ("reset-requeue-sync", "sync", "running", 2, "2026-11-30T12:00:00+00:00"),
            )

        result = database.reset_profile_history(profile_id)
        assert result["reset"] is True
        assert row("SELECT value FROM settings WHERE key='digest_last_period'") is None
        for job_id in (*active_job_ids, *rss_job_ids):
            assert row("SELECT id FROM jobs WHERE id=?", (job_id,)) is None
        assert row("SELECT id FROM jobs WHERE id='reset-preserved-complete'") is not None
        sync_job = row(
            "SELECT status,attempts,started_at,heartbeat_at,lease_token "
            "FROM jobs WHERE id='reset-requeue-sync'"
        )
        assert sync_job is not None
        assert sync_job["status"] == "queued"
        assert sync_job["attempts"] == 1
        assert sync_job["started_at"] is None
        assert sync_job["heartbeat_at"] is None
        assert sync_job["lease_token"] is None


def test_reset_profile_history_deletes_predicted_ratings_and_cancels_llm_scores_jobs(
    identity_store,
):
    reader = profiles.create_account("reset-llm-cleanup", _fake_cred("reset-llm-cleanup"))
    profile_id = reader["profile_id"]
    seeded = _populate_profile_activity(profile_id)
    with profile_scope(profile_id):
        with transaction() as con:
            con.execute(
                "INSERT INTO predicted_ratings"
                "(candidate_id,predicted_rating,save_chance,model,history_size) "
                "VALUES(?,?,?,?,?)",
                (seeded["candidate_id"], 4.8, 92.0, "claude-sonnet-5-6", 30),
            )
            con.execute(
                "INSERT INTO llm_pairwise_cache(cache_key,restore_epoch,created_at,expires_at,payload_json) "
                "VALUES(?,0,100,200,'{}')",
                ("a" * 64,),
            )
            assert con.execute("SELECT COUNT(*) FROM predicted_ratings_archive").fetchone()[0] == 1
            con.execute(
                "INSERT INTO jobs(id,kind,status,attempts,started_at) VALUES(?,?,?,?,?)",
                ("reset-llm-queued", "llm_scores", "queued", 0, None),
            )
            con.execute(
                "INSERT INTO jobs(id,kind,status,attempts,started_at) VALUES(?,?,?,?,?)",
                (
                    "reset-llm-running",
                    "llm_scores",
                    "running",
                    1,
                    "2026-11-30T12:00:00+00:00",
                ),
            )
            con.execute(
                "INSERT INTO jobs(id,kind,status,attempts,started_at) VALUES(?,?,?,?,?)",
                ("reset-llm-complete", "llm_scores", "complete", 1, None),
            )

        result = database.reset_profile_history(profile_id)
        assert result["reset"] is True
        assert row("SELECT COUNT(*) AS count FROM predicted_ratings")["count"] == 0
        assert row("SELECT COUNT(*) AS count FROM predicted_ratings_archive")["count"] == 0
        assert row("SELECT COUNT(*) AS count FROM llm_pairwise_cache")["count"] == 0
        assert row("SELECT id FROM jobs WHERE id='reset-llm-queued'") is None
        assert row("SELECT id FROM jobs WHERE id='reset-llm-running'") is None
        assert row("SELECT id FROM jobs WHERE id='reset-llm-complete'") is not None
        # Backups remain preserved across history reset.
        assert any(
            item["id"] == seeded["backup_id"] for item in backups.list_backups()
        )


def test_account_erasure_scrubs_session_metadata_from_live_registry_and_backups(
    identity_store, monkeypatch
):
    import hashlib

    monkeypatch.setattr(settings, "backup_retention_count", 5)
    reader = profiles.create_account("sessionwipe", _fake_cred("wipe-001"), "Session Wipe")
    _populate_profile_activity(reader["profile_id"])
    raw_token, _ = profiles.create_session(
        reader["id"],
        client_label="Kobo e-reader",
        auth_method="oidc",
        ip_prefix="198.51.100.0/24",
    )
    sessions = profiles.list_account_sessions(
        reader["id"],
        current_token_hash=hashlib.sha256(raw_token.encode()).hexdigest(),
    )
    assert len(sessions) == 1
    opaque_session_id = sessions[0]["session_id"]

    snap = backups.create_auth_backup(prune=True)
    snap_path = backups.auth_backup_directory() / f"{snap['id']}.sqlite3"
    assert opaque_session_id.encode("utf-8") in snap_path.read_bytes()
    assert b"198.51.100.0/24" in snap_path.read_bytes()

    owner_session, _ = profiles.create_session(identity_store["id"])
    with TestClient(app) as client:
        res = client.request(
            "DELETE",
            f"/admin/accounts/{reader['id']}",
            headers={"x-bookward-session": owner_session},
            json=_admin_delete_payload("sessionwipe", _fake_cred("owner")),
        )
        assert res.status_code == 200

    live_bytes = profiles.auth_path().read_bytes()
    assert opaque_session_id.encode("utf-8") not in live_bytes
    assert b"198.51.100.0/24" not in live_bytes
    assert opaque_session_id.encode("utf-8") not in snap_path.read_bytes()
    assert b"198.51.100.0/24" not in snap_path.read_bytes()


def test_reset_profile_history_queues_score_and_immediately_promotes_accepted_candidates(
    identity_store,
):
    from afterword_engine.main import handle_job

    reader_pass = _fake_cred("rescore-001")
    reader = profiles.create_account("rescorer", reader_pass, "Rescorer")
    profiles.update_password(reader["id"], reader_pass)
    seeded = _populate_profile_activity(reader["profile_id"])
    session_token, _ = profiles.create_session(reader["id"])

    recent_scan_ts = datetime.now(UTC).isoformat(timespec="seconds")
    with profile_scope(reader["profile_id"]):
        with transaction() as con:
            # Mark all sources recently scanned so the 24-hour scheduler gate would skip them.
            con.execute("UPDATE sources SET last_scanned_at=?", (recent_scan_ts,))
            # Also insert a rejected-quality candidate to ensure it stays rejected and isn't promoted.
            con.execute(
                "INSERT INTO candidates(title,author,description,genres,source_id,status,normalized_key) "
                "VALUES(?,?,?,?,?,'rejected',?)",
                (
                    "Box Set Bundle",
                    "Various",
                    "Collected omnibus.",
                    '["fantasy"]',
                    seeded["source_id"],
                    "box set bundle various",
                ),
            )
            rejected_cid = con.execute(
                "SELECT id FROM candidates WHERE normalized_key='box set bundle various'"
            ).fetchone()[0]
            con.execute(
                "UPDATE candidate_quality SET quality_status='rejected',audit_version='test' "
                "WHERE candidate_id=?",
                (rejected_cid,),
            )
        # Seed a stale queued score job before reset to verify old queued score jobs are replaced cleanly.
        stale_score_job_id = jobs.enqueue_job("score", dedupe=True)

    with TestClient(app) as client:
        reset_res = client.post(
            "/auth/account/reset-history",
            headers={"x-bookward-session": session_token},
            json=_confirm_payload(reader_pass, "RESET"),
        )
        assert reset_res.status_code == 200
        reset_payload = reset_res.json()
        assert reset_payload["reset"] is True
        assert reset_payload["reads_removed"] == 1
        assert reset_payload["score_job_id"]
        assert reset_payload["score_job_id"] != stale_score_job_id

        # Immediately after reset (before worker runs), overview reports scoring preparation active.
        pre_worker_overview = client.get(
            "/api/overview",
            headers={"x-bookward-session": session_token},
        )
        assert pre_worker_overview.status_code == 200
        pre_overview_json = pre_worker_overview.json()
        assert pre_overview_json["preparation"] == {
            "active": True,
            "scanning": False,
            "scoring": True,
        }
        assert pre_overview_json["counts"]["reads"] == 0
        assert pre_overview_json["counts"]["accepted_candidates"] == 1
        assert pre_overview_json["counts"]["recommended_candidates"] == 0
        assert pre_overview_json["counts"]["decision_candidates"] == 0
        assert [
            item["id"]
            for item in pre_overview_json["recommendations"]
            if item["status"] == "recommended"
        ] == []

        with profile_scope(reader["profile_id"]):
            queued_scores = rows(
                "SELECT id, status FROM jobs WHERE kind='score' AND status='queued'"
            )
            assert len(queued_scores) == 1
            assert queued_scores[0]["id"] == reset_payload["score_job_id"]
            assert (
                row("SELECT status FROM candidates WHERE id=?", (seeded["candidate_id"],))[
                    "status"
                ]
                == "new"
            )

            # Execute the queued score job; accepted status='new' candidates promote immediately
            # to status='recommended' with neutral baseline scores without waiting 24 hours.
            score_result = asyncio.run(handle_job("score"))
            assert score_result["scored"] == 1
            with transaction() as con:
                con.execute(
                    "UPDATE jobs SET status='done' WHERE id=?",
                    (reset_payload["score_job_id"],),
                )

            promoted = row(
                "SELECT status, score FROM candidates WHERE id=?",
                (seeded["candidate_id"],),
            )
            assert promoted["status"] == "recommended"
            assert promoted["score"] > 0
            still_rejected = row(
                "SELECT status FROM candidates WHERE id=?",
                (rejected_cid,),
            )
            assert still_rejected["status"] == "rejected"

        post_worker_overview = client.get(
            "/api/overview",
            headers={"x-bookward-session": session_token},
        )
        assert post_worker_overview.status_code == 200
        post_json = post_worker_overview.json()
        assert post_json["preparation"] == {
            "active": False,
            "scanning": False,
            "scoring": False,
        }
        assert [item["id"] for item in post_json["recommendations"]] == [
            seeded["candidate_id"]
        ]

    # Profile with zero accepted candidates does not enqueue a no-op score job on reset.
    empty_reader = profiles.create_account("empty-rescorer", _fake_cred("empty-001"))
    with profile_scope(empty_reader["profile_id"]):
        initialize(seed_demo=False)
        empty_summary = database.reset_profile_history(empty_reader["profile_id"])
        assert empty_summary["score_job_id"] is None
        assert row("SELECT COUNT(*) AS count FROM jobs WHERE kind='score'")["count"] == 0


def test_reset_reading_history_clears_feedback_unlocks_overlaps_and_populates_discover(
    identity_store,
):
    from afterword_engine.interaction_personalization import load_interaction_events
    from afterword_engine.main import handle_job
    from afterword_engine.quality import QUALITY_VERSION, _dedupe_and_hide

    reader_pass = _fake_cred("reset-discover")
    reader = profiles.create_account("resetdiscover", reader_pass, "Reset Discover")
    seeded = _populate_profile_activity(reader["profile_id"])
    session_token, _ = profiles.create_session(reader["id"])

    with profile_scope(reader["profile_id"]):
        with transaction() as con:
            disabled_sid = con.execute(
                "INSERT INTO sources(name,url,kind,enabled) VALUES('Disabled Feed','https://example.com/off','rss',0) RETURNING id"
            ).fetchone()[0]

            # Shortlisted candidate stays preserved on Shortlist while its duplicate stays hidden.
            saved_cid = seeded["candidate_id"]
            con.execute("UPDATE candidates SET status='saved' WHERE id=?", (saved_cid,))
            con.execute("INSERT INTO feedback(candidate_id,action) VALUES(?,'save')", (saved_cid,))

            read_overlap_cid = con.execute(
                "INSERT INTO candidates(title,author,description,source_id,status,score,normalized_key) "
                "VALUES('Gideon the Ninth','Tamsyn Muir','Read overlap book.',?,'recommended',91.0,'gideon overlap') RETURNING id",
                (seeded["source_id"],),
            ).fetchone()[0]
            con.execute(
                "INSERT OR IGNORE INTO candidate_sources(candidate_id,source_id,source_url) VALUES(?,?,?)",
                (read_overlap_cid, seeded["source_id"], "https://example.com/gideon"),
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.93,"
                "provider='openlibrary',work_id='/works/OLGIDEON',audit_version=? WHERE candidate_id=?",
                (QUALITY_VERSION, read_overlap_cid),
            )

            passed_cid = con.execute(
                "INSERT INTO candidates(title,author,description,source_id,status,score,normalized_key) "
                "VALUES('Alecto the Ninth','Tamsyn Muir','Passed book.',?,'rejected',75.0,'alecto pass') RETURNING id",
                (seeded["source_id"],),
            ).fetchone()[0]
            con.execute(
                "INSERT OR IGNORE INTO candidate_sources(candidate_id,source_id,source_url) VALUES(?,?,?)",
                (passed_cid, seeded["source_id"], "https://example.com/alecto"),
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.92,"
                "provider='openlibrary',work_id='/works/OLALECTO',audit_version=? WHERE candidate_id=?",
                (QUALITY_VERSION, passed_cid),
            )
            con.execute("INSERT INTO feedback(candidate_id,action) VALUES(?,'reject')", (passed_cid,))

            passed_dup_cid = con.execute(
                "INSERT INTO candidates(title,author,description,source_id,status,score,normalized_key) "
                "VALUES('Alecto the Ninth (Paperback)','Tamsyn Muir','Duplicate unlocked edition.',?,'recommended',68.0,'alecto dup') RETURNING id",
                (seeded["source_id"],),
            ).fetchone()[0]
            con.execute(
                "INSERT OR IGNORE INTO candidate_sources(candidate_id,source_id,source_url) VALUES(?,?,?)",
                (passed_dup_cid, seeded["source_id"], "https://example.com/alecto-dup"),
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.79,"
                "provider='openlibrary',work_id='/works/OLALECTO',audit_version=? WHERE candidate_id=?",
                (QUALITY_VERSION, passed_dup_cid),
            )

            dup_low_cid = con.execute(
                "INSERT INTO candidates(title,author,description,source_id,status,score,normalized_key) "
                "VALUES('Nona the Ninth (Paperback)','Tamsyn Muir','Duplicate shortlisted edition.',?,'recommended',70.0,'nona dup') RETURNING id",
                (seeded["source_id"],),
            ).fetchone()[0]
            con.execute(
                "INSERT OR IGNORE INTO candidate_sources(candidate_id,source_id,source_url) VALUES(?,?,?)",
                (dup_low_cid, seeded["source_id"], "https://example.com/nona-dup"),
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.80,"
                "provider='openlibrary',work_id='/works/OLNONA',audit_version=? WHERE candidate_id=?",
                (QUALITY_VERSION, dup_low_cid),
            )
            con.execute(
                "UPDATE candidate_quality SET quality_score=0.95,provider='openlibrary',work_id='/works/OLNONA' "
                "WHERE candidate_id=?",
                (saved_cid,),
            )

            intrinsic_bad_cid = con.execute(
                "INSERT INTO candidates(title,author,description,source_id,status,score,normalized_key) "
                "VALUES('Summary of Gideon','Unknown author','Spam guide.',?,'rejected',0,'bad summary') RETURNING id",
                (seeded["source_id"],),
            ).fetchone()[0]
            con.execute(
                "UPDATE candidate_quality SET quality_status='rejected',flags_json='[\"missing_author\",\"study_guide\"]' "
                "WHERE candidate_id=?",
                (intrinsic_bad_cid,),
            )
            hidden_local_bad_cid = con.execute(
                "INSERT INTO candidates(title,author,description,source_id,status,score,normalized_key) "
                "VALUES('Locked Tomb Complete Box Set','Tamsyn Muir','Bundle.',?,'hidden',0,'bad hidden bundle') RETURNING id",
                (seeded["source_id"],),
            ).fetchone()[0]
            con.execute(
                "UPDATE candidate_quality SET quality_status='pending',flags_json='[\"read_overlap\"]' "
                "WHERE candidate_id=?",
                (hidden_local_bad_cid,),
            )

            disabled_src_cid = con.execute(
                "INSERT INTO candidates(title,author,description,source_id,status,score,normalized_key) "
                "VALUES('Disabled Source Gem','Author Off','From disabled feed.',?,'new',0,'disabled gem') RETURNING id",
                (disabled_sid,),
            ).fetchone()[0]
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.91,"
                "provider='openlibrary',work_id='/works/OLOFF',audit_version=? WHERE candidate_id=?",
                (QUALITY_VERSION, disabled_src_cid),
            )

            _dedupe_and_hide(con)
            # Simulate passed_dup_cid having been hidden while passed_cid was dismissed.
            con.execute("UPDATE candidates SET status='hidden' WHERE id=?", (passed_dup_cid,))
            assert len(load_interaction_events(con)) >= 2

        assert row("SELECT status FROM candidates WHERE id=?", (read_overlap_cid,))["status"] == "hidden"
        assert row("SELECT status FROM candidates WHERE id=?", (dup_low_cid,))["status"] == "hidden"

    with TestClient(app) as client:
        rotated_pass = _fake_cred("reset-discover-rotated")
        rotated = client.post(
            "/auth/password/change",
            headers={"x-bookward-session": session_token},
            json={"current_password": reader_pass, "new_password": rotated_pass},
        )
        assert rotated.status_code == 200
        session_token = rotated.json()["session_token"]
        reader_pass = rotated_pass
        reset_res = client.post(
            "/auth/account/reset-history",
            headers={"x-bookward-session": session_token},
            json=_confirm_payload(reader_pass, "RESET"),
        )
        assert reset_res.status_code == 200
        reset_payload = reset_res.json()
        assert reset_payload["reset"] is True
        assert reset_payload["score_job_id"]

        with profile_scope(reader["profile_id"]):
            assert row("SELECT COUNT(*) AS count FROM feedback")["count"] == 0
            assert row("SELECT COUNT(*) AS count FROM embeddings")["count"] == 0
            assert row("SELECT COUNT(*) AS count FROM scoring_batches")["count"] == 0
            with connect() as con:
                assert load_interaction_events(con) == []
            assert row("SELECT status FROM candidates WHERE id=?", (saved_cid,))["status"] == "saved"
            for unlocked_cid in (read_overlap_cid, passed_cid):
                unlocked = row(
                    "SELECT status, score, explanation, score_batch_id FROM candidates WHERE id=?",
                    (unlocked_cid,),
                )
                assert unlocked["status"] == "new"
                assert unlocked["score"] == 0
                assert unlocked["explanation"] == "[]"
                assert unlocked["score_batch_id"] is None
            # Shortlisted overlap and lower-ranked duplicate stay hidden; intrinsic rejection stays rejected; disabled source stays new.
            assert row("SELECT status FROM candidates WHERE id=?", (dup_low_cid,))["status"] == "hidden"
            assert row("SELECT status FROM candidates WHERE id=?", (passed_dup_cid,))["status"] == "hidden"
            assert row("SELECT status FROM candidates WHERE id=?", (intrinsic_bad_cid,))["status"] == "rejected"
            assert row("SELECT status FROM candidates WHERE id=?", (hidden_local_bad_cid,))["status"] == "rejected"
            assert row(
                "SELECT quality_status FROM candidate_quality WHERE candidate_id=?",
                (hidden_local_bad_cid,),
            )["quality_status"] == "rejected"
            assert row("SELECT status FROM candidates WHERE id=?", (disabled_src_cid,))["status"] == "new"

            score_result = asyncio.run(handle_job("score"))
            # Rebuild scores the two unlocked books and the preserved Shortlist book.
            assert score_result["scored"] == 3
            assert row("SELECT status FROM candidates WHERE id=?", (saved_cid,))["status"] == "saved"
            with transaction() as con:
                con.execute(
                    "UPDATE jobs SET status='done' WHERE id=?",
                    (reset_payload["score_job_id"],),
                )

        overview = client.get(
            "/api/overview",
            headers={"x-bookward-session": session_token},
        )
        assert overview.status_code == 200
        overview_data = overview.json()

    discover_items = [
        item for item in overview_data["recommendations"] if item["status"] == "recommended"
    ]
    discover_ids = {item["id"] for item in discover_items}
    assert discover_ids == {read_overlap_cid, passed_cid}
    for item in discover_items:
        assert item["score"] > 0

    with profile_scope(reader["profile_id"]):
        assert row("SELECT status FROM candidates WHERE id=?", (saved_cid,))["status"] == "saved"
        assert row("SELECT status FROM candidates WHERE id=?", (dup_low_cid,))["status"] == "hidden"
        assert row("SELECT status FROM candidates WHERE id=?", (passed_dup_cid,))["status"] == "hidden"
        assert row("SELECT status FROM candidates WHERE id=?", (intrinsic_bad_cid,))["status"] == "rejected"
        assert row("SELECT status FROM candidates WHERE id=?", (disabled_src_cid,))["status"] == "new"


@pytest.mark.parametrize(
    "err_code",
    [errno.EPERM, getattr(errno, "EOPNOTSUPP", errno.ENOTSUP)],
)
def test_delete_account_tolerates_host_mount_chmod_errors(
    identity_store, monkeypatch, err_code: int
):
    from afterword_engine import file_permissions

    file_permissions.clear_chmod_warning_cache()
    try:
        reader = profiles.create_account("chmod-delete-reader", _fake_cred("reader"))
        token = profiles.create_profile_api_token(reader["profile_id"], "reader-token")["token"]
        assert profiles.authenticate_api_token(token) is not None
        assert profiles.has_cached_api_token(token) is True

        auth_db = profiles.auth_path()
        real_chmod = Path.chmod

        def fake_chmod(self: Path, mode: int, *, follow_symlinks: bool = True):
            if str(self).startswith(str(auth_db)):
                raise OSError(err_code, "chmod blocked on host mount")
            return real_chmod(self, mode, follow_symlinks=follow_symlinks)

        monkeypatch.setattr(Path, "chmod", fake_chmod)
        result = profiles.delete_account(reader["id"])
        assert result["deleted"] is True
        assert profiles.account_by_id(reader["id"]) is None
        assert profiles.has_cached_api_token(token) is False
        assert profiles.authenticate_api_token(token) is None
    finally:
        file_permissions.clear_chmod_warning_cache()


def test_scrub_account_from_auth_backups_deletes_legacy_feed_tokens_and_tolerates_missing_table(
    identity_store, monkeypatch
):
    monkeypatch.setattr(settings, "backup_retention_count", 5)
    assert identity_store["profile_id"] == "legacy"

    api_token = profiles.create_profile_api_token("legacy", "Legacy API token")
    feed_token = profiles.create_profile_feed_token("legacy", "Legacy Feed token")

    modern_snap = backups.create_auth_backup(prune=False)
    pre_feed_snap = backups.create_auth_backup(prune=False)
    modern_path = backups.auth_backup_directory() / f"{modern_snap['id']}.sqlite3"
    pre_feed_path = backups.auth_backup_directory() / f"{pre_feed_snap['id']}.sqlite3"

    with sqlite3.connect(pre_feed_path) as con:
        con.execute("DROP TABLE feed_tokens")
        con.commit()

    scrubbed = backups.scrub_account_from_auth_backups(
        identity_store["id"],
        "legacy",
        "owner",
    )
    assert scrubbed == 2

    with sqlite3.connect(modern_path) as con:
        assert con.execute(
            "SELECT status, display_name FROM profiles WHERE id='legacy'"
        ).fetchone() == ("disabled", "My profile")
        assert (
            con.execute(
                "SELECT COUNT(*) FROM api_tokens WHERE profile_id='legacy'"
            ).fetchone()[0]
            == 0
        )
        assert (
            con.execute(
                "SELECT COUNT(*) FROM feed_tokens WHERE profile_id='legacy'"
            ).fetchone()[0]
            == 0
        )
    modern_bytes = modern_path.read_bytes()
    assert api_token["token_prefix"].encode("utf-8") not in modern_bytes
    assert feed_token["token_prefix"].encode("utf-8") not in modern_bytes

    with sqlite3.connect(pre_feed_path) as con:
        assert con.execute(
            "SELECT status, display_name FROM profiles WHERE id='legacy'"
        ).fetchone() == ("disabled", "My profile")
        assert (
            con.execute(
                "SELECT COUNT(*) FROM api_tokens WHERE profile_id='legacy'"
            ).fetchone()[0]
            == 0
        )

