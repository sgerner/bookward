"""Registry-key ownership, restore-order coordination, and crash-recovery tests."""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import stat
import uuid

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
import pytest

from afterword_engine import backups, profiles, registry_keys
from afterword_engine.api_tokens import (
    fallback_api_token_hashes,
    generate_api_token,
    hash_api_token,
    legacy_hash_api_token,
    token_prefix,
)
from afterword_engine.config import settings
from afterword_engine.database import (
    erase_profile_database,
    initialize,
    private_setting,
    transaction,
)
from afterword_engine.main import app
import afterword_engine.secrets as engine_secrets
from afterword_engine.secrets import (
    auth_registry_key,
    auth_registry_key_path,
    clear_auth_registry_key_cache,
    installation_key_path,
    migrate_auth_registry_key,
    seal,
)
from afterword_engine.tenancy import profile_database_path, profile_scope


@pytest.fixture()
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    db_file = tmp_path / "data" / "afterword.db"
    monkeypatch.setattr(settings, "db", str(db_file))
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)
    clear_auth_registry_key_cache()
    profiles.invalidate_auth_caches(clear_all=True)
    return db_file


def _auth_meta_value(key: str) -> str | None:
    with profiles.auth_connect() as con:
        row = con.execute(
            "SELECT value FROM auth_meta WHERE key=?", (key,)
        ).fetchone()
    return str(row["value"]) if row is not None else None


def test_upgrade_seeds_dedicated_registry_key_and_verifies_fallback_token_digests(
    isolated_env: Path,
):
    isolated_env.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    pre_upgrade_key = Fernet.generate_key()
    root_key_path = isolated_env.with_name("secret.key")
    root_key_path.write_bytes(pre_upgrade_key)
    root_key_path.chmod(0o600)
    assert not auth_registry_key_path().exists()

    profiles.initialize_auth()
    pre_upgrade_token = generate_api_token()
    pre_upgrade_digest = hash_api_token(pre_upgrade_token, key=pre_upgrade_key)
    with profiles.auth_connect() as con:
        con.execute(
            "INSERT INTO api_tokens(profile_id,name,token_prefix,token_hash) VALUES(?,?,?,?)",
            (
                "legacy",
                "Pre-upgrade token",
                token_prefix(pre_upgrade_token),
                pre_upgrade_digest,
            ),
        )

    verified = profiles.authenticate_api_token(pre_upgrade_token)
    assert verified is not None
    assert verified["profile_id"] == "legacy"

    dedicated_path = auth_registry_key_path()
    assert dedicated_path.is_file()
    assert stat.S_IMODE(dedicated_path.stat().st_mode) == 0o600
    assert dedicated_path.read_bytes().strip() == pre_upgrade_key
    assert _auth_meta_value(registry_keys.AUTH_REGISTRY_KEY_MIGRATED_KEY) == "1"

    # If auth_registry.secret.key holds a newer key while token rows still carry
    # pre-isolation root PBKDF2 or legacy SHA-256 digests, authentication verifies
    # and atomically upgrades stored digests to auth_registry_key().
    rotated_registry_key = Fernet.generate_key()
    dedicated_path.write_bytes(rotated_registry_key)
    dedicated_path.chmod(0o600)
    clear_auth_registry_key_cache()
    profiles.invalidate_auth_caches(clear_all=True)

    fallback_token = generate_api_token()
    fallback_digest = hash_api_token(fallback_token, key=pre_upgrade_key)
    assert fallback_digest in fallback_api_token_hashes(fallback_token)
    with profiles.auth_connect() as con:
        cursor = con.execute(
            "INSERT INTO api_tokens(profile_id,name,token_prefix,token_hash) VALUES(?,?,?,?)",
            (
                "legacy",
                "Fallback digest token",
                token_prefix(fallback_token),
                fallback_digest,
            ),
        )
        fallback_id = int(cursor.lastrowid)

    upgraded_auth = profiles.authenticate_api_token(fallback_token)
    assert upgraded_auth is not None
    assert upgraded_auth["id"] == fallback_id
    with profiles.auth_connect() as con:
        stored_hash = con.execute(
            "SELECT token_hash FROM api_tokens WHERE id=?", (fallback_id,)
        ).fetchone()["token_hash"]
    assert stored_hash == hash_api_token(fallback_token)
    assert stored_hash != fallback_digest


def test_key_ownership_isolates_registry_key_from_legacy_and_secondary_profile_lifecycle(
    isolated_env: Path, monkeypatch: pytest.MonkeyPatch
):
    profiles.initialize_auth()
    profiles.create_first_admin("owner", f"owner-login-{uuid.uuid4().hex}")
    bob = profiles.create_account("bob", f"bob-login-{uuid.uuid4().hex}")
    carol = profiles.create_account("carol", f"carol-login-{uuid.uuid4().hex}")

    for pid in ("legacy", bob["profile_id"], carol["profile_id"]):
        with profile_scope(pid):
            initialize(seed_demo=False)

    migrate_auth_registry_key()
    registry_key_initial = auth_registry_key()
    assert auth_registry_key_path().is_file()
    assert _auth_meta_value(registry_keys.AUTH_REGISTRY_KEY_MIGRATED_KEY) == "1"

    # Snapshot both legacy and Bob with encrypted settings, then rotate their profile keys.
    with profile_scope("legacy"):
        with transaction() as con:
            con.execute(
                "INSERT INTO settings(key,value,secret) VALUES(?,?,1) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value,secret=1",
                ("integration_token", seal("legacy-older-value")),
            )
        older_legacy_snap = backups.create_backup()
        older_legacy_key = installation_key_path().read_bytes().strip()

        isolated_env.unlink()
        Path(f"{isolated_env}-wal").unlink(missing_ok=True)
        Path(f"{isolated_env}-shm").unlink(missing_ok=True)
        installation_key_path().unlink()
        initialize(seed_demo=False)
        with transaction() as con:
            con.execute(
                "INSERT INTO settings(key,value,secret) VALUES(?,?,1) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value,secret=1",
                ("integration_token", seal("legacy-newer-value")),
            )
        newer_legacy_key = installation_key_path().read_bytes().strip()
    assert newer_legacy_key != older_legacy_key

    with profile_scope(bob["profile_id"]):
        with transaction() as con:
            con.execute(
                "INSERT INTO settings(key,value,secret) VALUES(?,?,1) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value,secret=1",
                ("integration_token", seal("bob-older-value")),
            )
        older_bob_snap = backups.create_backup()
        older_bob_key = installation_key_path().read_bytes().strip()

        bob_db = Path(profile_database_path(bob["profile_id"]))
        bob_db.unlink()
        Path(f"{bob_db}-wal").unlink(missing_ok=True)
        Path(f"{bob_db}-shm").unlink(missing_ok=True)
        installation_key_path().unlink()
        initialize(seed_demo=False)
        with transaction() as con:
            con.execute(
                "INSERT INTO settings(key,value,secret) VALUES(?,?,1) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value,secret=1",
                ("integration_token", seal("bob-newer-value")),
            )
        newer_bob_key = installation_key_path().read_bytes().strip()
    assert newer_bob_key != older_bob_key

    legacy_token = profiles.create_profile_api_token("legacy", "Legacy CLI")["token"]
    bob_token = profiles.create_profile_api_token(bob["profile_id"], "Bob CLI")["token"]

    # Restoring legacy swaps root secret.key without touching auth_registry.secret.key or Bob.
    with profile_scope("legacy"):
        backups.restore_backup(older_legacy_snap["id"])
        assert installation_key_path().read_bytes().strip() == older_legacy_key
        assert private_setting("integration_token") == "legacy-older-value"
    assert auth_registry_key() == registry_key_initial

    # Restoring Bob swaps Bob's profile key without touching root secret.key or auth_registry.secret.key.
    with profile_scope(bob["profile_id"]):
        backups.restore_backup(older_bob_snap["id"])
        assert installation_key_path().read_bytes().strip() == older_bob_key
        assert private_setting("integration_token") == "bob-older-value"
    assert isolated_env.with_name("secret.key").read_bytes().strip() == older_legacy_key
    assert auth_registry_key() == registry_key_initial

    # Erasing Carol's profile database removes only Carol's key, leaving registry & legacy keys intact.
    with profile_scope(carol["profile_id"]):
        _ = seal("carol-ephemeral")
        carol_key_path = installation_key_path()
        assert carol_key_path.is_file()
    erase_profile_database(carol["profile_id"])
    assert not carol_key_path.exists()
    assert auth_registry_key_path().is_file()
    assert auth_registry_key() == registry_key_initial

    profiles.invalidate_auth_caches(clear_all=True)
    with TestClient(app) as client:
        assert (
            client.get(
                "/api/v1/me", headers={"Authorization": f"Bearer {legacy_token}"}
            ).status_code
            == 200
        )
        assert (
            client.get(
                "/api/v1/me", headers={"Authorization": f"Bearer {bob_token}"}
            ).status_code
            == 200
        )

    # Once auth_registry_key_migrated='1' is recorded, recreating a lost auth_registry.secret.key
    # generates an independent key rather than copying legacy's secret.key again.
    auth_registry_key_path().unlink()
    clear_auth_registry_key_cache()
    regenerated = migrate_auth_registry_key()
    assert regenerated != older_legacy_key
    assert auth_registry_key_path().read_bytes().strip() == regenerated

    # Configured AFTERWORD_SECRET_KEY (including surrounding whitespace) takes precedence
    # without writing or mutating disk key files.
    auth_registry_key_path().unlink()
    clear_auth_registry_key_cache()
    external_key = Fernet.generate_key().decode()
    monkeypatch.setenv("AFTERWORD_SECRET_KEY", f"  {external_key}\n")
    assert migrate_auth_registry_key() == external_key.encode()
    assert not auth_registry_key_path().exists()


def test_restore_order_recovers_interrupted_legacy_restore_before_registry_key_migration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    # Case A: Recoverable interrupted legacy restore before first upgrade.
    db_recoverable = tmp_path / "recoverable" / "afterword.db"
    monkeypatch.setattr(settings, "db", str(db_recoverable))
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)
    clear_auth_registry_key_cache()
    profiles.invalidate_auth_caches(clear_all=True)

    profiles.initialize_auth()
    profiles.create_first_admin("owner", f"owner-login-{uuid.uuid4().hex}")
    bob = profiles.create_account("bob", f"bob-login-{uuid.uuid4().hex}")
    with profile_scope(bob["profile_id"]):
        initialize(seed_demo=False)

    with profile_scope("legacy"):
        initialize(seed_demo=False)
        with transaction() as con:
            con.execute(
                "INSERT INTO settings(key,value,secret) VALUES(?,?,1)",
                ("cred_key", seal("snapshot-one-value")),
            )
        older_snap = backups.create_backup()
        older_snap_key = installation_key_path().read_bytes().strip()

        # Rotate legacy's live key (simulating pre-isolation installation state before crash).
        live_pre_restore_key = Fernet.generate_key()
        installation_key_path().write_bytes(live_pre_restore_key)
        with transaction() as con:
            con.execute(
                "UPDATE settings SET value=? WHERE key='cred_key'",
                (seal("live-before-crash-value"),),
            )
        safety_snap = backups.create_backup()
        assert (
            (db_recoverable.parent / "backups" / f"{safety_snap['id']}.secret.key")
            .read_bytes()
            .strip()
            == live_pre_restore_key
        )

    # Pre-upgrade tokens were hashed with live_pre_restore_key when auth_registry.secret.key
    # did not exist yet.
    auth_registry_key_path().unlink(missing_ok=True)
    with profiles.auth_connect() as con:
        con.execute(
            "DELETE FROM auth_meta WHERE key=?",
            (registry_keys.AUTH_REGISTRY_KEY_MIGRATED_KEY,),
        )
    clear_auth_registry_key_cache()

    legacy_tok = generate_api_token()
    bob_tok = generate_api_token()
    with profiles.auth_connect() as con:
        con.execute(
            "INSERT INTO api_tokens(profile_id,name,token_prefix,token_hash) VALUES(?,?,?,?),(?,?,?,?)",
            (
                "legacy",
                "Legacy pre-upgrade",
                token_prefix(legacy_tok),
                hash_api_token(legacy_tok, key=live_pre_restore_key),
                bob["profile_id"],
                "Bob pre-upgrade",
                token_prefix(bob_tok),
                hash_api_token(bob_tok, key=live_pre_restore_key),
            ),
        )

    # Simulate crash mid-way through legacy restore_backup:
    # restore journal + .json.key hold live_pre_restore_key, while live secret.key
    # was already swapped to older_snap_key!
    with profile_scope("legacy"):
        backups._write_restore_journal(
            db_recoverable.parent / "backups" / f"{safety_snap['id']}.sqlite3",
            db_recoverable.parent / "backups" / f"{older_snap['id']}.sqlite3",
            preserve_live_key=True,
        )
        installation_key_path().write_bytes(older_snap_key)

    assert not auth_registry_key_path().exists()
    assert backups.has_restore_journal("legacy")

    with TestClient(app) as client:
        assert not backups.has_restore_journal("legacy")
        assert auth_registry_key_path().is_file()
        assert auth_registry_key() == live_pre_restore_key
        assert (
            client.get(
                "/api/v1/me", headers={"Authorization": f"Bearer {legacy_tok}"}
            ).status_code
            == 200
        )
        assert (
            client.get(
                "/api/v1/me", headers={"Authorization": f"Bearer {bob_tok}"}
            ).status_code
            == 200
        )

    # Case B: Unrecoverable/fenced legacy restore journal on startup (e.g. safety SQLite missing),
    # with preserved key in .bookward-restore-in-progress.json.key OR <safety_backup>.secret.key.
    for subcase in ("journal_key", "safety_sidecar_only"):
        db_fenced = tmp_path / f"fenced-{subcase}" / "afterword.db"
        monkeypatch.setattr(settings, "db", str(db_fenced))
        clear_auth_registry_key_cache()
        profiles.invalidate_auth_caches(clear_all=True)

        profiles.initialize_auth()
        profiles.create_first_admin("owner", f"owner-login-{uuid.uuid4().hex}")
        reader = profiles.create_account("reader", f"reader-login-{uuid.uuid4().hex}")
        for pid in ("legacy", reader["profile_id"]):
            with profile_scope(pid):
                initialize(seed_demo=False)

        preserved_key = Fernet.generate_key()
        mid_swap_wrong_key = Fernet.generate_key()
        safety_id = "bookward-20261128T120000Z-aaaa1111"
        selected_id = "bookward-20261127T120000Z-bbbb2222"

        backup_dir = db_fenced.parent / "backups"
        backup_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        # Write safety key sidecar WITHOUT safety .sqlite3 so recover_interrupted_restore fails
        # and leaves legacy restore-fenced.
        safety_key_file = backup_dir / f"{safety_id}.secret.key"
        safety_key_file.write_bytes(preserved_key)
        safety_key_file.chmod(0o600)

        journal = backups._restore_journal_path("legacy")
        journal.write_text(
            json.dumps(
                {
                    "safety_backup": safety_id,
                    "selected_backup": selected_id,
                    "had_key_file": True,
                }
            ),
            encoding="utf-8",
        )
        journal.chmod(0o600)
        if subcase == "journal_key":
            jkey = backups._restore_journal_key_path(journal)
            jkey.write_bytes(preserved_key)
            jkey.chmod(0o600)

        # Live root secret.key has the WRONG mid-swap snapshot key!
        db_fenced.with_name("secret.key").write_bytes(mid_swap_wrong_key)
        db_fenced.with_name("secret.key").chmod(0o600)
        auth_registry_key_path().unlink(missing_ok=True)
        with profiles.auth_connect() as con:
            con.execute(
                "DELETE FROM auth_meta WHERE key=?",
                (registry_keys.AUTH_REGISTRY_KEY_MIGRATED_KEY,),
            )
        clear_auth_registry_key_cache()

        reader_tok = generate_api_token()
        with profiles.auth_connect() as con:
            con.execute(
                "INSERT INTO api_tokens(profile_id,name,token_prefix,token_hash) VALUES(?,?,?,?)",
                (
                    reader["profile_id"],
                    "Reader CLI",
                    token_prefix(reader_tok),
                    hash_api_token(reader_tok, key=preserved_key),
                ),
            )

        with TestClient(app) as client:
            # Legacy remains restore-fenced because safety .sqlite3 is missing,
            # YET auth_registry.secret.key seeded from preserved_key—never mid_swap_wrong_key!
            assert backups.has_restore_journal("legacy")
            assert auth_registry_key() == preserved_key
            assert auth_registry_key() != mid_swap_wrong_key
            res = client.get(
                "/api/v1/me", headers={"Authorization": f"Bearer {reader_tok}"}
            )
            assert res.status_code == 200
            assert res.json()["profile_id"] == reader["profile_id"]


def test_crash_during_registry_key_and_legacy_token_migration_recovers_idempotently(
    isolated_env: Path, monkeypatch: pytest.MonkeyPatch
):
    isolated_env.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    pre_upgrade_key = Fernet.generate_key()
    root_key = isolated_env.with_name("secret.key")
    root_key.write_bytes(pre_upgrade_key)
    root_key.chmod(0o600)

    profiles.initialize_auth()
    profiles.create_first_admin("owner", f"owner-login-{uuid.uuid4().hex}")
    with profile_scope("legacy"):
        initialize(seed_demo=False)

    # Clear migration marker and simulate two crash states during key file creation:
    # (1) 0-byte auth_registry.secret.key + leftover .tmp file, and
    # (2) truncated/corrupt partial bytes in auth_registry.secret.key.
    tok_pre = generate_api_token()
    with profiles.auth_connect() as con:
        con.execute(
            "DELETE FROM auth_meta WHERE key=?",
            (registry_keys.AUTH_REGISTRY_KEY_MIGRATED_KEY,),
        )
        con.execute(
            "INSERT INTO api_tokens(profile_id,name,token_prefix,token_hash) VALUES(?,?,?,?)",
            (
                "legacy",
                "Crash pre-upgrade token",
                token_prefix(tok_pre),
                hash_api_token(tok_pre, key=pre_upgrade_key),
            ),
        )

    for crashed_payload in (b"", b"truncated-partial-write"):
        with profiles.auth_connect() as con:
            con.execute(
                "DELETE FROM auth_meta WHERE key=?",
                (registry_keys.AUTH_REGISTRY_KEY_MIGRATED_KEY,),
            )
        clear_auth_registry_key_cache()
        profiles.invalidate_auth_caches(clear_all=True)

        key_file = auth_registry_key_path()
        stale_tmp = key_file.parent / f".{key_file.name}.crashed99.tmp"
        stale_tmp.write_bytes(b"interrupted-tmp")
        key_file.write_bytes(crashed_payload)
        key_file.chmod(0o600)

        repaired = migrate_auth_registry_key()
        assert repaired == pre_upgrade_key
        assert not stale_tmp.exists()
        assert key_file.read_bytes().strip() == pre_upgrade_key
        assert stat.S_IMODE(key_file.stat().st_mode) == 0o600
        assert _auth_meta_value(registry_keys.AUTH_REGISTRY_KEY_MIGRATED_KEY) == "1"
        assert profiles.authenticate_api_token(tok_pre) is not None

    # Crash Point 2: Crash mid-way through migrate_legacy_api_tokens() rolls back cleanly
    # and succeeds without duplicate or lost tokens on retry.
    with profiles.auth_connect() as con:
        con.execute("DELETE FROM api_tokens")
        con.execute("DELETE FROM auth_meta WHERE key='legacy_api_tokens_migrated'")

    legacy_tok_1 = generate_api_token()
    legacy_tok_2 = generate_api_token()
    legacy_rows = [
        {
            "id": 101,
            "name": "Legacy Row 1",
            "token_prefix": token_prefix(legacy_tok_1),
            "token_hash": hash_api_token(legacy_tok_1, key=pre_upgrade_key),
            "created_at": "2026-11-01T00:00:00+00:00",
            "last_used_at": None,
            "revoked_at": None,
        },
        {
            "id": 102,
            "name": "Legacy Row 2",
            "token_prefix": token_prefix(legacy_tok_2),
            "token_hash": legacy_hash_api_token(legacy_tok_2),
            "created_at": "2026-11-02T00:00:00+00:00",
            "last_used_at": None,
            "revoked_at": None,
        },
    ]

    # Inject malformed second row to simulate mid-transaction crash after row 101 inserted.
    broken_rows = [legacy_rows[0], {"id": 102}]
    with pytest.raises(KeyError):
        profiles.migrate_legacy_api_tokens(broken_rows)

    assert _auth_meta_value("legacy_api_tokens_migrated") is None
    with profiles.auth_connect() as con:
        assert con.execute("SELECT COUNT(*) FROM api_tokens").fetchone()[0] == 0

    profiles.migrate_legacy_api_tokens(legacy_rows)
    assert _auth_meta_value("legacy_api_tokens_migrated") == "1"

    # Crash Point 3: Diverged registry key where one token already upgraded before a crash,
    # one still holds a pre-isolation PBKDF2 digest, and one holds a legacy SHA-256 digest.
    diverged_key = Fernet.generate_key()
    auth_registry_key_path().write_bytes(diverged_key)
    auth_registry_key_path().chmod(0o600)
    clear_auth_registry_key_cache()
    profiles.invalidate_auth_caches(clear_all=True)

    already_upgraded_tok = generate_api_token()
    with profiles.auth_connect() as con:
        con.execute(
            "INSERT INTO api_tokens(id,profile_id,name,token_prefix,token_hash) VALUES(?,?,?,?,?)",
            (
                103,
                "legacy",
                "Already Upgraded",
                token_prefix(already_upgraded_tok),
                hash_api_token(already_upgraded_tok, key=diverged_key),
            ),
        )

    for tok, expected_id in (
        (already_upgraded_tok, 103),
        (legacy_tok_1, 101),
        (legacy_tok_2, 102),
    ):
        verified = profiles.authenticate_api_token(tok)
        assert verified is not None
        assert verified["id"] == expected_id
        with profiles.auth_connect() as con:
            stored = con.execute(
                "SELECT token_hash FROM api_tokens WHERE id=?", (expected_id,)
            ).fetchone()["token_hash"]
        assert stored == hash_api_token(tok, key=diverged_key)

    # Random invalid tokens whose prefix does not match any active row must not
    # trigger fallback PBKDF2 derivations even when secret.key != auth_registry.secret.key.
    fallback_calls = 0
    real_fallback = profiles.fallback_api_token_hashes

    def counting_fallback(raw_token: str) -> tuple[str, ...]:
        nonlocal fallback_calls
        fallback_calls += 1
        return real_fallback(raw_token)

    monkeypatch.setattr(profiles, "fallback_api_token_hashes", counting_fallback)
    assert profiles.authenticate_api_token(generate_api_token()) is None
    assert fallback_calls == 0

    # Crash Point 4: Crash right after writing valid auth_registry.secret.key
    # before auth_meta['auth_registry_key_migrated']='1' commits.
    with profiles.auth_connect() as con:
        con.execute(
            "DELETE FROM auth_meta WHERE key=?",
            (registry_keys.AUTH_REGISTRY_KEY_MIGRATED_KEY,),
        )
    clear_auth_registry_key_cache()
    assert _auth_meta_value(registry_keys.AUTH_REGISTRY_KEY_MIGRATED_KEY) is None
    assert auth_registry_key() == diverged_key
    assert _auth_meta_value(registry_keys.AUTH_REGISTRY_KEY_MIGRATED_KEY) == "1"


def test_lifespan_legacy_token_crash_retry_disabled_legacy_gate_and_offline_auth_restore_coordination(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    # 1. End-to-end lifespan() crash during migrate_legacy_api_tokens() retries cleanly on next boot.
    db_lifespan = tmp_path / "lifespan-crash" / "afterword.db"
    monkeypatch.setattr(settings, "db", str(db_lifespan))
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.setattr(settings, "enable_background_loops", False)
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)
    clear_auth_registry_key_cache()
    profiles.invalidate_auth_caches(clear_all=True)

    db_lifespan.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    legacy_root_key = Fernet.generate_key()
    db_lifespan.with_name("secret.key").write_bytes(legacy_root_key)
    db_lifespan.with_name("secret.key").chmod(0o600)

    profiles.initialize_auth()
    profiles.create_first_admin("owner", f"owner-login-{uuid.uuid4().hex}")
    pre_registry_snap = backups.create_auth_backup()

    single_user_token = generate_api_token()
    with profile_scope("legacy"):
        initialize(seed_demo=False)
        with transaction() as con:
            con.execute(
                "INSERT INTO api_tokens(id,name,token_prefix,token_hash) VALUES(?,?,?,?)",
                (
                    77,
                    "Legacy DB Token",
                    token_prefix(single_user_token),
                    hash_api_token(single_user_token, key=legacy_root_key),
                ),
            )

    real_migrate_tokens = profiles.migrate_legacy_api_tokens

    def fail_once_mid_startup(_rows: list[dict]):
        raise sqlite3.OperationalError("simulated crash during legacy token migration")

    with monkeypatch.context() as crash_ctx:
        crash_ctx.setattr(
            profiles, "migrate_legacy_api_tokens", fail_once_mid_startup
        )
        with TestClient(app):
            assert auth_registry_key() == legacy_root_key
            assert _auth_meta_value("legacy_api_tokens_migrated") is None

    with TestClient(app) as client:
        assert _auth_meta_value("legacy_api_tokens_migrated") == "1"
        me_resp = client.get(
            "/api/v1/me", headers={"Authorization": f"Bearer {single_user_token}"}
        )
        assert me_resp.status_code == 200
        assert me_resp.json()["profile_id"] == "legacy"

    # 2. Offline restore_auth_backup (#368) of a pre-migration registry snapshot revokes
    # sessions/tokens and preserves auth_registry.secret.key without re-seeding from legacy's rotated secret.key.
    rotated_legacy_key = Fernet.generate_key()
    db_lifespan.with_name("secret.key").write_bytes(rotated_legacy_key)
    db_lifespan.with_name("secret.key").chmod(0o600)
    outcome = backups.restore_auth_backup(pre_registry_snap["id"])
    assert outcome["restored"] is True
    assert outcome["api_tokens_revoked"] is True
    assert auth_registry_key_path().read_bytes().strip() == legacy_root_key
    assert db_lifespan.with_name("secret.key").read_bytes().strip() == rotated_legacy_key
    assert migrate_auth_registry_key() == legacy_root_key
    assert _auth_meta_value(registry_keys.AUTH_REGISTRY_KEY_MIGRATED_KEY) == "1"

    # 3. Disabled legacy profile (#269 legacy_active gate): a stale legacy restore journal
    # must NOT resurrect afterword.db, while secondary profiles still migrate and serve cleanly.
    db_disabled_legacy = tmp_path / "disabled-legacy" / "afterword.db"
    monkeypatch.setattr(settings, "db", str(db_disabled_legacy))
    clear_auth_registry_key_cache()
    profiles.invalidate_auth_caches(clear_all=True)

    profiles.initialize_auth()
    admin = profiles.create_first_admin("admin", f"admin-login-{uuid.uuid4().hex}")
    alice = profiles.create_account(
        "alice", f"alice-login-{uuid.uuid4().hex}", role="admin"
    )
    profiles.delete_account(admin["id"])
    assert "legacy" not in profiles.profile_ids()

    stale_journal = backups._restore_journal_path("legacy")
    stale_journal.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    stale_journal.write_text(
        json.dumps({"safety_backup": "bookward-20261101T000000Z-12345678"}),
        encoding="utf-8",
    )
    stale_journal.chmod(0o600)
    alice_key_seed = Fernet.generate_key()
    backups._restore_journal_key_path(stale_journal).write_bytes(alice_key_seed)
    backups._restore_journal_key_path(stale_journal).chmod(0o600)

    alice_tok = generate_api_token()
    with profiles.auth_connect() as con:
        con.execute(
            "INSERT INTO api_tokens(profile_id,name,token_prefix,token_hash) VALUES(?,?,?,?)",
            (
                alice["profile_id"],
                "Alice Token",
                token_prefix(alice_tok),
                hash_api_token(alice_tok, key=alice_key_seed),
            ),
        )

    with TestClient(app) as client:
        assert not db_disabled_legacy.exists()
        assert auth_registry_key() == alice_key_seed
        res = client.get(
            "/api/v1/me", headers={"Authorization": f"Bearer {alice_tok}"}
        )
        assert res.status_code == 200
        assert res.json()["profile_id"] == alice["profile_id"]

    # 4. Non-destructive profile key handling (#384 coordination): an unreadable/corrupt
    # profile secret.key file is never overwritten by secrets.installation_key().
    with profile_scope(alice["profile_id"]):
        alice_key_file = installation_key_path()
        alice_key_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        alice_key_file.write_bytes(b"corrupt-non-fernet-profile-key")
        alice_key_file.chmod(0o600)
        with pytest.raises(ValueError):
            engine_secrets.seal("must-not-clobber-corrupt-profile-key")
        assert alice_key_file.read_bytes() == b"corrupt-non-fernet-profile-key"
    assert real_migrate_tokens is not None
