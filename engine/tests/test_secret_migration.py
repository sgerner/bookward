import json
import os
import socket
import sqlite3
import uuid
from pathlib import Path

import pytest
from cryptography.fernet import Fernet, InvalidToken
from fastapi.testclient import TestClient

from afterword_engine import backups, profiles, secret_migration
from afterword_engine.api_tokens import hash_api_token
from afterword_engine.config import settings
from afterword_engine.database import (
    erase_profile_database,
    initialize,
    row,
    transaction,
)
from afterword_engine.main import app, private_settings, safe_settings
from afterword_engine.secret_migration import migrate_profile_secrets
from afterword_engine.secrets import (
    SecretDecryptionError,
    active_auth_registry_key_path,
    auth_registry_key,
    auth_registry_key_path,
    clear_auth_registry_key_cache,
    derive_profile_key,
    fallback_auth_registry_keys,
    fallback_profile_keys,
    installation_key,
    installation_key_path,
    root_profile_key_path,
    seal,
    unseal,
    unseal_active_only,
)
from afterword_engine.tenancy import profile_database_path, profile_scope

OWNER_PASSWORD = f"owner-fixture-{uuid.uuid4().hex}"  # ggignore


def _login_headers(client: TestClient, username: str, password: str) -> dict[str, str]:
    response = client.post(
        "/auth/login", json={"username": username, "password": password}
    )
    assert response.status_code == 200
    return {"x-bookward-session": response.json()["session_token"]}


def _fernet_token(key: bytes, plaintext: str) -> str:
    return "fernet:" + Fernet(key).encrypt(plaintext.encode("utf-8")).decode("utf-8")


@pytest.fixture()
def isolated_env(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.setattr(settings, "secret_key", "")
    monkeypatch.setattr(settings, "enable_background_loops", False)
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)
    clear_auth_registry_key_cache()
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )
    profiles.initialize_auth()
    if profiles.account_count() == 0:
        admin = profiles.create_first_admin("owner", OWNER_PASSWORD)
    else:
        with profiles.auth_connect() as con:
            admin_row = con.execute(
                "SELECT id FROM accounts WHERE profile_id='legacy' AND role='admin' "
                "AND status='active' ORDER BY created_at,id LIMIT 1"
            ).fetchone()
        assert admin_row is not None
        admin = profiles.account_by_id(admin_row["id"])
    initialize(seed_demo=False)
    yield {"tmp_path": tmp_path, "admin": admin}
    clear_auth_registry_key_cache()


def test_registry_and_profile_key_ownership_coordinates_with_pr_372(
    isolated_env, monkeypatch
):
    alice_pw = f"alice-pw-{uuid.uuid4().hex}"  # ggignore
    bob_pw = f"bob-pw-{uuid.uuid4().hex}"  # ggignore
    alice = profiles.create_account("alice", alice_pw)
    bob = profiles.create_account("bob", bob_pw)

    for account in (alice, bob):
        with profile_scope(account["profile_id"]):
            initialize(seed_demo=False)

    # 1. Generated-key mode with dedicated auth_registry.secret.key (#372 coordination):
    # Restoring a legacy snapshot swaps secret.key without mutating auth_registry.secret.key
    # or invalidating API token digests across legacy and secondary profiles.
    dedicated_registry_key = Fernet.generate_key()
    reg_path = auth_registry_key_path()
    reg_path.write_bytes(dedicated_registry_key)
    os.chmod(reg_path, 0o600)
    clear_auth_registry_key_cache()

    assert active_auth_registry_key_path() == reg_path
    assert auth_registry_key() == dedicated_registry_key

    with transaction() as con:
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES('nyt_api_key',?,1) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value,secret=1",
            (seal("legacy-before-key-rotation"),),
        )
    snap_old_legacy = backups.create_backup()
    old_legacy_profile_key = root_profile_key_path().read_bytes().strip()
    assert fallback_auth_registry_keys() == (old_legacy_profile_key,)

    token_digest_before = hash_api_token("bkw_shared_registry_token_372")

    # Rotate legacy profile secret.key and re-seal legacy setting, then restore old legacy snapshot.
    rotated_legacy_key = Fernet.generate_key()
    root_profile_key_path().write_bytes(rotated_legacy_key)
    with transaction() as con:
        con.execute(
            "UPDATE settings SET value=? WHERE key='nyt_api_key'",
            (seal("legacy-after-key-rotation"),),
        )

    backups.restore_backup(snap_old_legacy["id"])
    assert private_settings()["nyt_api_key"] == "legacy-before-key-rotation"
    assert reg_path.read_bytes().strip() == dedicated_registry_key
    assert auth_registry_key() == dedicated_registry_key
    assert hash_api_token("bkw_shared_registry_token_372") == token_digest_before

    # Profile erasure removes only the secondary profile key and never deletes
    # secret.key or auth_registry.secret.key.
    with profile_scope(bob["profile_id"]):
        bob_key_path = installation_key_path()
        _ = seal("bob-ephemeral-secret")
        assert bob_key_path.is_file()
    erase_profile_database(bob["profile_id"])
    assert not bob_key_path.exists()
    assert root_profile_key_path().is_file()
    assert reg_path.is_file()

    # 2. Configured AFTERWORD_SECRET_KEY mode:
    # Registry and legacy profile use raw AFTERWORD_SECRET_KEY; secondary profiles
    # derive isolated HKDF-SHA256 keys while retaining compatibility fallbacks.
    with profile_scope(alice["profile_id"]):
        alice_disk_key_path = installation_key_path()
        alice_disk_token = seal("alice-preexisting-disk-secret")
        assert alice_disk_key_path.is_file()

    root_key = Fernet.generate_key()
    monkeypatch.setenv("AFTERWORD_SECRET_KEY", f" {root_key.decode('ascii')} \n")

    assert auth_registry_key() == root_key
    assert fallback_auth_registry_keys() == ()
    with profile_scope("legacy"):
        assert installation_key() == root_key
        assert old_legacy_profile_key in fallback_profile_keys()

    configured_token_digest = hash_api_token("bkw_configured_registry_token")
    with profile_scope(alice["profile_id"]):
        assert hash_api_token("bkw_configured_registry_token") == configured_token_digest
        alice_hkdf_key = installation_key()
        assert alice_hkdf_key == derive_profile_key(root_key, alice["profile_id"])
        assert alice_hkdf_key != root_key
        # Both pre-HKDF shared AFTERWORD_SECRET_KEY and pre-existing .secret.key
        # are available as read-only compatibility fallbacks before migration.
        alice_pre_hkdf_token = _fernet_token(root_key, "alice-pre-hkdf-shared-secret")
        assert unseal(alice_pre_hkdf_token) == "alice-pre-hkdf-shared-secret"
        assert unseal(alice_disk_token) == "alice-preexisting-disk-secret"

    cathy = profiles.create_account("cathy", f"cathy-pw-{uuid.uuid4().hex}")  # ggignore
    with profile_scope(cathy["profile_id"]):
        initialize(seed_demo=False)
        assert installation_key() != alice_hkdf_key
        with pytest.raises(SecretDecryptionError):
            unseal(_fernet_token(alice_hkdf_key, "alice-only"))
        with pytest.raises(InvalidToken):
            unseal(alice_disk_token)


def test_atomic_migrate_profile_secrets_across_legacy_secondary_and_legacy_llm_table(
    isolated_env, monkeypatch
):
    alice = profiles.create_account("alice", f"alice-pw-{uuid.uuid4().hex}")  # ggignore
    with profile_scope(alice["profile_id"]):
        initialize(seed_demo=False)

    # Seed legacy profile under generated secret.key before AFTERWORD_SECRET_KEY is configured,
    # including a pre-migration-12 llm_connections table to verify legacy table handling.
    legacy_key_path = root_profile_key_path()
    with profile_scope("legacy"):
        legacy_nyt_token = seal("legacy-disk-nyt-secret")
        legacy_llm_token = seal("legacy-disk-llm-secret")
        legacy_rss_token = seal("https://www.goodreads.com/review/list_rss/111?shelf=read")
        with transaction() as con:
            con.execute(
                "CREATE TABLE IF NOT EXISTS llm_connections ("
                "id INTEGER PRIMARY KEY, name TEXT NOT NULL, secret TEXT NOT NULL DEFAULT '')"
            )
            con.execute(
                "INSERT INTO llm_connections(id,name,secret) VALUES(1,'Legacy LLM',?)",
                (legacy_llm_token,),
            )
            con.execute(
                "INSERT INTO settings(key,value,secret) VALUES('nyt_api_key',?,1) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value,secret=1",
                (legacy_nyt_token,),
            )
            con.execute(
                "INSERT INTO settings(key,value,secret) VALUES('goodreads_rss_url',?,1) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value,secret=1",
                (legacy_rss_token,),
            )
    original_legacy_disk_key = legacy_key_path.read_bytes()

    # Seed Alice with a mix of:
    # - pre-existing profiles/<alice>.sqlite3.secret.key ciphertext
    # - pre-HKDF shared AFTERWORD_SECRET_KEY ciphertext
    with profile_scope(alice["profile_id"]):
        alice_key_path = installation_key_path()
        alice_disk_embed_token = seal("alice-disk-embed-secret")
        assert alice_key_path.is_file()
        original_alice_disk_key = alice_key_path.read_bytes()

    root_key = Fernet.generate_key()
    monkeypatch.setenv("AFTERWORD_SECRET_KEY", root_key.decode("ascii"))

    with profile_scope(alice["profile_id"]):
        alice_pre_hkdf_nyt = _fernet_token(root_key, "alice-pre-hkdf-nyt")
        alice_pre_hkdf_librarr = _fernet_token(root_key, "alice-pre-hkdf-librarr")
        alice_pre_hkdf_rss = _fernet_token(
            root_key, "https://www.goodreads.com/review/list_rss/222?shelf=read"
        )
        with transaction() as con:
            con.execute(
                "INSERT INTO settings(key,value,secret) VALUES('embedding_api_key',?,1) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value,secret=1",
                (alice_disk_embed_token,),
            )
            con.execute(
                "INSERT INTO settings(key,value,secret) VALUES('nyt_api_key',?,1) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value,secret=1",
                (alice_pre_hkdf_nyt,),
            )
            con.execute(
                "INSERT INTO settings(key,value,secret) VALUES('librarr_api_key',?,1) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value,secret=1",
                (alice_pre_hkdf_librarr,),
            )
            con.execute(
                "INSERT INTO settings(key,value,secret) VALUES('goodreads_rss_url',?,1) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value,secret=1",
                (alice_pre_hkdf_rss,),
            )

        summary = migrate_profile_secrets()
        assert summary == {
            "migrated_settings": 4,
            "migrated_llm_connections": 0,
            "skipped_unreadable": 0,
        }
        # Re-running is a no-op and preserves .secret.key untouched on disk.
        assert migrate_profile_secrets() == {
            "migrated_settings": 0,
            "migrated_llm_connections": 0,
            "skipped_unreadable": 0,
        }
        assert alice_key_path.read_bytes() == original_alice_disk_key

        # Every secret now decrypts directly with Alice's active HKDF key (no fallback needed).
        assert (
            unseal_active_only(
                row("SELECT value FROM settings WHERE key='embedding_api_key'")["value"]
            )
            == "alice-disk-embed-secret"
        )
        assert (
            unseal_active_only(
                row("SELECT value FROM settings WHERE key='nyt_api_key'")["value"]
            )
            == "alice-pre-hkdf-nyt"
        )
        assert (
            unseal_active_only(
                row("SELECT value FROM settings WHERE key='librarr_api_key'")["value"]
            )
            == "alice-pre-hkdf-librarr"
        )
        rss_row = row("SELECT value,secret FROM settings WHERE key='goodreads_rss_url'")
        assert rss_row["secret"] == 0
        assert rss_row["value"] == "https://www.goodreads.com/review/list_rss/222?shelf=read"

    with profile_scope("legacy"):
        legacy_summary = migrate_profile_secrets()
        assert legacy_summary == {
            "migrated_settings": 2,
            "migrated_llm_connections": 1,
            "skipped_unreadable": 0,
        }
        assert legacy_key_path.read_bytes() == original_legacy_disk_key
        assert (
            unseal_active_only(
                row("SELECT value FROM settings WHERE key='nyt_api_key'")["value"]
            )
            == "legacy-disk-nyt-secret"
        )
        assert (
            unseal_active_only(
                row("SELECT secret FROM llm_connections WHERE id=1")["secret"]
            )
            == "legacy-disk-llm-secret"
        )
        legacy_rss_row = row(
            "SELECT value,secret FROM settings WHERE key='goodreads_rss_url'"
        )
        assert legacy_rss_row["secret"] == 0
        assert (
            legacy_rss_row["value"]
            == "https://www.goodreads.com/review/list_rss/111?shelf=read"
        )


def test_failed_or_interrupted_migration_keeps_encrypted_settings_and_older_snapshots_recoverable(
    isolated_env, monkeypatch
):
    alice_pw = f"alice-pw-{uuid.uuid4().hex}"  # ggignore
    alice = profiles.create_account("alice", alice_pw)
    with profile_scope(alice["profile_id"]):
        initialize(seed_demo=False)

        # 1. Older snapshot #1: created BEFORE AFTERWORD_SECRET_KEY (with .secret.key sidecar).
        alice_key_path = installation_key_path()
        with transaction() as con:
            con.execute(
                "INSERT INTO settings(key,value,secret) VALUES('embedding_api_key',?,1) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value,secret=1",
                (seal("alice-sidecar-snapshot-embed"),),
            )
            con.execute(
                "INSERT INTO settings(key,value,secret) VALUES('librarr_api_key',?,1) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value,secret=1",
                (seal("alice-sidecar-snapshot-librarr"),),
            )
        older_sidecar_snap = backups.create_backup()
        sidecar_file = (
            Path(settings.db).parent
            / "backups"
            / alice["profile_id"]
            / f"{older_sidecar_snap['id']}.secret.key"
        )
        assert sidecar_file.is_file()
        original_alice_disk_key = alice_key_path.read_bytes()

    # 2. Configure AFTERWORD_SECRET_KEY and create pre-HKDF shared-key state + older snapshot #2
    # (sidecar-less snapshot whose rows were encrypted with raw root AFTERWORD_SECRET_KEY on pre-PR main).
    root_key = Fernet.generate_key()
    monkeypatch.setenv("AFTERWORD_SECRET_KEY", root_key.decode("ascii"))

    with profile_scope(alice["profile_id"]):
        pre_hkdf_nyt = _fernet_token(root_key, "alice-pre-hkdf-snapshot-nyt")
        pre_hkdf_google = _fernet_token(root_key, "alice-pre-hkdf-snapshot-google")
        with transaction() as con:
            con.execute(
                "INSERT INTO settings(key,value,secret) VALUES('nyt_api_key',?,1) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value,secret=1",
                (pre_hkdf_nyt,),
            )
            con.execute(
                "INSERT INTO settings(key,value,secret) VALUES('association_google_books_api_key',?,1) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value,secret=1",
                (pre_hkdf_google,),
            )
        older_pre_hkdf_snap = backups.create_backup()
        pre_hkdf_sidecar = (
            Path(settings.db).parent
            / "backups"
            / alice["profile_id"]
            / f"{older_pre_hkdf_snap['id']}.secret.key"
        )
        assert not pre_hkdf_sidecar.exists()

        # Capture exact raw ciphertexts before simulated mid-migration failure.
        before_embed_cipher = row(
            "SELECT value FROM settings WHERE key='embedding_api_key'"
        )["value"]
        before_librarr_cipher = row(
            "SELECT value FROM settings WHERE key='librarr_api_key'"
        )["value"]
        before_nyt_cipher = row("SELECT value FROM settings WHERE key='nyt_api_key'")[
            "value"
        ]
        before_google_cipher = row(
            "SELECT value FROM settings WHERE key='association_google_books_api_key'"
        )["value"]

        # 3. Simulate a crash/exception mid-way through migrate_profile_secrets()
        # AFTER mutating the first two settings rows and BEFORE finishing / COMMIT!
        real_connect_migration_db = secret_migration._connect_migration_db

        class CrashMidSettingsUpdateConnection:
            def __init__(self, inner: sqlite3.Connection):
                self._inner = inner
                self.setting_updates = 0

            def execute(self, sql: str, *args):
                if sql.startswith("UPDATE settings SET"):
                    self.setting_updates += 1
                    if self.setting_updates >= 3:
                        raise sqlite3.OperationalError("simulated mid-migration crash")
                return self._inner.execute(sql, *args)

            def __getattr__(self, name: str):
                return getattr(self._inner, name)

        monkeypatch.setattr(
            secret_migration,
            "_connect_migration_db",
            lambda path: CrashMidSettingsUpdateConnection(
                real_connect_migration_db(path)
            ),
        )

        with pytest.raises(sqlite3.OperationalError, match="simulated mid-migration crash"):
            migrate_profile_secrets()

        # Verify atomic SQLite rollback + preserved .secret.key on disk:
        assert alice_key_path.read_bytes() == original_alice_disk_key
        assert (
            row("SELECT value FROM settings WHERE key='embedding_api_key'")["value"]
            == before_embed_cipher
        )
        assert (
            row("SELECT value FROM settings WHERE key='librarr_api_key'")["value"]
            == before_librarr_cipher
        )
        assert (
            row("SELECT value FROM settings WHERE key='nyt_api_key'")["value"]
            == before_nyt_cipher
        )
        assert (
            row(
                "SELECT value FROM settings WHERE key='association_google_books_api_key'"
            )["value"]
            == before_google_cipher
        )

        # Even while migrate_profile_secrets continues to fail during app startup / request entry,
        # existing encrypted settings remain completely readable and /api/overview succeeds!
        with TestClient(app) as client:
            alice_headers = _login_headers(client, "alice", alice_pw)
            overview = client.get("/api/overview", headers=alice_headers)
            assert overview.status_code == 200
            assert overview.json()["settings"]["unreadable_secrets"] == []
            assert overview.json()["settings"]["embedding_api_key_set"] is True
            assert overview.json()["settings"]["librarr_api_key_set"] is True
            assert overview.json()["settings"]["nyt_api_key_set"] is True
            assert overview.json()["settings"]["google_books_api_key_set"] is True

        monkeypatch.setattr(
            secret_migration, "_connect_migration_db", real_connect_migration_db
        )
        assert private_settings()["embedding_api_key"] == "alice-sidecar-snapshot-embed"
        assert private_settings()["librarr_api_key"] == "alice-sidecar-snapshot-librarr"
        assert private_settings()["nyt_api_key"] == "alice-pre-hkdf-snapshot-nyt"
        assert (
            private_settings()["association_google_books_api_key"]
            == "alice-pre-hkdf-snapshot-google"
        )

        # 4. Verify BOTH older snapshots remain recoverable after the failed migration
        # and re-seal cleanly under Alice's active HKDF profile key!
        backups.restore_backup(older_sidecar_snap["id"])
        assert alice_key_path.read_bytes() == original_alice_disk_key
        assert private_settings()["embedding_api_key"] == "alice-sidecar-snapshot-embed"
        assert private_settings()["librarr_api_key"] == "alice-sidecar-snapshot-librarr"
        assert (
            unseal_active_only(
                row("SELECT value FROM settings WHERE key='embedding_api_key'")["value"]
            )
            == "alice-sidecar-snapshot-embed"
        )
        assert (
            unseal_active_only(
                row("SELECT value FROM settings WHERE key='librarr_api_key'")["value"]
            )
            == "alice-sidecar-snapshot-librarr"
        )

        backups.restore_backup(older_pre_hkdf_snap["id"])
        assert alice_key_path.read_bytes() == original_alice_disk_key
        assert private_settings()["embedding_api_key"] == "alice-sidecar-snapshot-embed"
        assert private_settings()["nyt_api_key"] == "alice-pre-hkdf-snapshot-nyt"
        assert (
            private_settings()["association_google_books_api_key"]
            == "alice-pre-hkdf-snapshot-google"
        )
        assert (
            unseal_active_only(
                row("SELECT value FROM settings WHERE key='embedding_api_key'")["value"]
            )
            == "alice-sidecar-snapshot-embed"
        )
        assert (
            unseal_active_only(
                row("SELECT value FROM settings WHERE key='nyt_api_key'")["value"]
            )
            == "alice-pre-hkdf-snapshot-nyt"
        )
        assert (
            unseal_active_only(
                row(
                    "SELECT value FROM settings WHERE key='association_google_books_api_key'"
                )["value"]
            )
            == "alice-pre-hkdf-snapshot-google"
        )


def test_partially_migrated_state_and_interrupted_restore_remain_recoverable(
    isolated_env, monkeypatch
):
    # 1. Create an older snapshot on legacy profile before AFTERWORD_SECRET_KEY is set.
    legacy_key_path = root_profile_key_path()
    with transaction() as con:
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES('nyt_api_key',?,1) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value,secret=1",
            (seal("snapshot-nyt-from-sidecar"),),
        )
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES('goodreads_rss_url',?,1) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value,secret=1",
            (seal("https://www.goodreads.com/review/list_rss/777?shelf=read"),),
        )
    older_sidecar_snap = backups.create_backup()
    original_disk_key = legacy_key_path.read_bytes()

    # 2. Configure AFTERWORD_SECRET_KEY and create a mixed live state:
    # - embedding_api_key already sealed with configured root_key
    # - nyt_api_key still sealed with pre-existing secret.key
    # - librarr_api_key unreadable (stale key) to ensure rollback never deadlocks
    root_key = Fernet.generate_key()
    stale_key = Fernet.generate_key()
    monkeypatch.setenv("AFTERWORD_SECRET_KEY", root_key.decode("ascii"))

    with transaction() as con:
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES('embedding_api_key',?,1) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value,secret=1",
            (_fernet_token(root_key, "live-configured-embed-key"),),
        )
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES('librarr_api_key',?,1) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value,secret=1",
            (_fernet_token(stale_key, "stale-unreadable-librarr-key"),),
        )

    assert private_settings()["embedding_api_key"] == "live-configured-embed-key"
    assert private_settings()["nyt_api_key"] == "snapshot-nyt-from-sidecar"
    assert safe_settings(include_api_tokens=False)["unreadable_secrets"] == [
        "librarr_api_key"
    ]

    safety_backup = backups.create_backup()["id"]
    journal_path = backups._restore_journal_path()
    journal_key_path = backups._restore_journal_key_path(journal_path)

    # Case A: Valid restore journal interrupted mid-swap rolls back cleanly to safety_backup
    # even when live DB contained an unreadable secret row AND preserves secret.key!
    journal_key_path.write_bytes(original_disk_key)
    os.chmod(journal_key_path, 0o600)
    journal_path.write_text(
        json.dumps(
            {
                "safety_backup": safety_backup,
                "selected_backup": older_sidecar_snap["id"],
                "had_key_file": True,
            }
        ),
        encoding="utf-8",
    )
    os.chmod(journal_path, 0o600)

    # While restore journal exists, migrate_profile_secrets() fences itself off cleanly.
    assert migrate_profile_secrets() == {
        "migrated_settings": 0,
        "migrated_llm_connections": 0,
        "skipped_unreadable": 0,
    }

    # Simulate mid-swap damage directly to live DB file before recovery runs.
    raw_con = sqlite3.connect(profile_database_path())
    try:
        raw_con.execute("UPDATE settings SET value='' WHERE key='embedding_api_key'")
        raw_con.commit()
    finally:
        raw_con.close()

    recovered = backups.recover_interrupted_restore()
    assert recovered is True
    assert not journal_path.exists()
    assert legacy_key_path.read_bytes() == original_disk_key
    assert private_settings()["embedding_api_key"] == "live-configured-embed-key"
    assert private_settings()["nyt_api_key"] == "snapshot-nyt-from-sidecar"
    assert safe_settings(include_api_tokens=False)["unreadable_secrets"] == [
        "librarr_api_key"
    ]
    # Rollback staging already re-sealed readable fallback rows under root_key while
    # preserving the unreadable row intact; seed one more fallback row to verify
    # migrate_profile_secrets() finishes partial migrations while skipping unreadable rows.
    assert (
        unseal_active_only(
            row("SELECT value FROM settings WHERE key='nyt_api_key'")["value"]
        )
        == "snapshot-nyt-from-sidecar"
    )
    with transaction() as con:
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES('association_google_books_api_key',?,1) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value,secret=1",
            (_fernet_token(original_disk_key.strip(), "partial-fallback-google-key"),),
        )

    mig_summary = migrate_profile_secrets()
    assert mig_summary == {
        "migrated_settings": 1,
        "migrated_llm_connections": 0,
        "skipped_unreadable": 1,
    }
    assert (
        unseal_active_only(
            row(
                "SELECT value FROM settings WHERE key='association_google_books_api_key'"
            )["value"]
        )
        == "partial-fallback-google-key"
    )

    # Case B: Corrupt/unrecoverable restore journal fences migrate_profile_secrets(),
    # and explicit restore_backup() recovers from the unrecoverable journal WITHOUT
    # deleting the pre-existing secret.key fallback file while re-sealing the older snapshot!
    journal_path.write_text("{corrupt-json", encoding="utf-8")
    os.chmod(journal_path, 0o600)
    assert migrate_profile_secrets() == {
        "migrated_settings": 0,
        "migrated_llm_connections": 0,
        "skipped_unreadable": 0,
    }
    with pytest.raises(backups.BackupError):
        backups.recover_interrupted_restore()
    assert legacy_key_path.read_bytes() == original_disk_key

    restored = backups.restore_backup(older_sidecar_snap["id"])
    assert restored["restored_backup"] == older_sidecar_snap["id"]
    assert not journal_path.exists()
    assert legacy_key_path.read_bytes() == original_disk_key
    assert private_settings()["nyt_api_key"] == "snapshot-nyt-from-sidecar"
    assert (
        unseal_active_only(
            row("SELECT value FROM settings WHERE key='nyt_api_key'")["value"]
        )
        == "snapshot-nyt-from-sidecar"
    )
    rss_row = row("SELECT value,secret FROM settings WHERE key='goodreads_rss_url'")
    assert rss_row["secret"] == 0
    assert rss_row["value"] == "https://www.goodreads.com/review/list_rss/777?shelf=read"
    assert safe_settings(include_api_tokens=False)["unreadable_secrets"] == []


def test_failed_staged_sidecar_resealing_leaves_live_settings_keys_and_snapshots_recoverable(
    isolated_env, monkeypatch
):
    alice = profiles.create_account("alice-reseal", f"alice-pw-{uuid.uuid4().hex}")  # ggignore
    with profile_scope(alice["profile_id"]):
        initialize(seed_demo=False)
        alice_key_path = installation_key_path()
        with transaction() as con:
            con.execute(
                "INSERT INTO settings(key,value,secret) VALUES('nyt_api_key',?,1) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value,secret=1",
                (seal("snapshot-sidecar-nyt"),),
            )
        older_sidecar_snap = backups.create_backup()
        original_alice_disk_key = alice_key_path.read_bytes()

    reg_path = auth_registry_key_path()
    dedicated_registry_key = Fernet.generate_key()
    reg_path.write_bytes(dedicated_registry_key)
    os.chmod(reg_path, 0o600)
    clear_auth_registry_key_cache()

    root_key = Fernet.generate_key()
    monkeypatch.setenv("AFTERWORD_SECRET_KEY", root_key.decode("ascii"))

    with profile_scope(alice["profile_id"]):
        with transaction() as con:
            con.execute(
                "INSERT INTO settings(key,value,secret) VALUES('embedding_api_key',?,1) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value,secret=1",
                (seal("live-hkdf-embed"),),
            )
            con.execute(
                "UPDATE settings SET value=? WHERE key='nyt_api_key'",
                (_fernet_token(original_alice_disk_key.strip(), "live-fallback-nyt"),),
            )

        real_reseal = backups.reseal_staged_database

        def crash_during_staged_reseal(con, tables, source_key_sidecar, **kwargs):
            con.execute(
                "UPDATE settings SET value='corrupted-staged-write' WHERE key='nyt_api_key'"
            )
            raise sqlite3.OperationalError("simulated staged reseal interruption")

        monkeypatch.setattr(backups, "reseal_staged_database", crash_during_staged_reseal)
        with pytest.raises(backups.BackupError):
            backups.restore_backup(older_sidecar_snap["id"])

        # Live DB, fallback .secret.key, auth_registry.secret.key, and snapshot sidecar remain untouched.
        assert not backups.has_restore_journal()
        assert alice_key_path.read_bytes() == original_alice_disk_key
        assert reg_path.read_bytes().strip() == dedicated_registry_key
        assert private_settings()["embedding_api_key"] == "live-hkdf-embed"
        assert private_settings()["nyt_api_key"] == "live-fallback-nyt"
        assert safe_settings(include_api_tokens=False)["unreadable_secrets"] == []

        # Retrying restore after transient failure succeeds and re-seals cleanly under active HKDF key.
        monkeypatch.setattr(backups, "reseal_staged_database", real_reseal)
        restored = backups.restore_backup(older_sidecar_snap["id"])
        assert restored["restored_backup"] == older_sidecar_snap["id"]
        assert alice_key_path.read_bytes() == original_alice_disk_key
        assert reg_path.read_bytes().strip() == dedicated_registry_key
        assert private_settings()["nyt_api_key"] == "snapshot-sidecar-nyt"
        assert (
            unseal_active_only(
                row("SELECT value FROM settings WHERE key='nyt_api_key'")["value"]
            )
            == "snapshot-sidecar-nyt"
        )

