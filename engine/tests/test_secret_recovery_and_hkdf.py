import asyncio
import json
import socket
import uuid
from pathlib import Path

import httpx
import pytest
import respx
from cryptography.fernet import Fernet, InvalidToken
from fastapi.testclient import TestClient
from pydantic import ValidationError

from afterword_engine import backups, profiles
from afterword_engine.api_tokens import hash_api_token
from afterword_engine.config import FERNET_KEY_VALIDATION_MESSAGE, Settings, settings
from afterword_engine.database import initialize, private_setting, row, transaction
from afterword_engine.main import (
    app,
    digest_scheduler_loop,
    goodreads_rss_scheduler_loop,
    handle_job,
    overview_payload,
    private_settings,
    safe_settings,
    source_scheduler_loop,
)
from afterword_engine.secrets import (
    SecretDecryptionError,
    auth_registry_key,
    derive_profile_key,
    installation_key,
    installation_key_path,
    seal,
    unseal,
)
from afterword_engine.tenancy import profile_scope

OWNER_PASSWORD = f"owner-fixture-{uuid.uuid4().hex}"  # ggignore


def _login_headers(client: TestClient, username: str, password: str) -> dict[str, str]:
    response = client.post(
        "/auth/login", json={"username": username, "password": password}
    )
    assert response.status_code == 200
    return {"x-bookward-session": response.json()["session_token"]}


@pytest.fixture()
def isolated_env(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.setattr(settings, "secret_key", "")
    monkeypatch.setattr(settings, "enable_background_loops", False)
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)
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
    return {"tmp_path": tmp_path, "admin": admin}


def test_startup_rejects_malformed_secret_key_and_strips_whitespace(
    isolated_env, monkeypatch
):
    hex_64 = "a" * 64
    with pytest.raises(ValidationError, match="URL-safe base64-encoded 32-byte Fernet key"):
        Settings(secret_key=hex_64)

    valid_key = Fernet.generate_key().decode("ascii")
    padded_settings = Settings(secret_key=f"  \n{valid_key}\t\n ")
    assert padded_settings.secret_key == valid_key

    # Lifespan startup and /api/health fail fast before reporting {"ok": True}
    # when AFTERWORD_SECRET_KEY is malformed (such as a 64-character hex string).
    monkeypatch.setenv("AFTERWORD_SECRET_KEY", hex_64)
    with pytest.raises(ValueError, match="URL-safe base64-encoded 32-byte Fernet key"):
        with TestClient(app):
            pass

    direct_client = TestClient(app)
    health_bad = direct_client.get("/api/health")
    assert health_bad.status_code == 503
    assert FERNET_KEY_VALIDATION_MESSAGE in health_bad.json()["detail"]

    monkeypatch.setenv("AFTERWORD_SECRET_KEY", f"  {valid_key}\n")
    with TestClient(app) as client:
        health_ok = client.get("/api/health")
        assert health_ok.status_code == 200
        assert health_ok.json() == {"ok": True}


def test_hkdf_profile_key_isolation_and_existing_profile_key_fallback(
    isolated_env, monkeypatch
):
    alice_pw = f"alice-pw-{uuid.uuid4().hex}"  # ggignore
    bob_pw = f"bob-pw-{uuid.uuid4().hex}"  # ggignore
    alice = profiles.create_account("alice", alice_pw)
    bob = profiles.create_account("bob", bob_pw)

    for account in (alice, bob):
        with profile_scope(account["profile_id"]):
            initialize(seed_demo=False)

    # Encrypt a secret for Alice BEFORE AFTERWORD_SECRET_KEY is configured,
    # creating profiles/<alice>.sqlite3.secret.key on disk.
    with profile_scope(alice["profile_id"]):
        alice_disk_key_path = installation_key_path()
        alice_legacy_token = seal("alice-preexisting-secret")
        assert alice_disk_key_path.is_file()

    # Create an API token hash before AFTERWORD_SECRET_KEY vs with raw key:
    root_key = Fernet.generate_key()
    monkeypatch.setenv("AFTERWORD_SECRET_KEY", f" {root_key.decode('ascii')} \n")

    # Raw AFTERWORD_SECRET_KEY is preserved for legacy profile and auth_registry_key().
    assert auth_registry_key() == root_key
    with profile_scope("legacy"):
        assert installation_key() == root_key
    token_digest = hash_api_token("bkw_test_registry_token_value")
    with profile_scope(alice["profile_id"]):
        assert hash_api_token("bkw_test_registry_token_value") == token_digest

    # Secondary profiles derive distinct HKDF-SHA256 Fernet keys.
    with profile_scope(alice["profile_id"]):
        alice_hkdf_key = installation_key()
        assert alice_hkdf_key == derive_profile_key(root_key, alice["profile_id"])
        assert alice_hkdf_key != root_key
        # Fallback decrypts Alice's pre-existing .secret.key ciphertext cleanly!
        assert unseal(alice_legacy_token) == "alice-preexisting-secret"
        # New seals under Alice use Alice's HKDF-derived profile key.
        alice_new_token = seal("alice-hkdf-secret")
        assert unseal(alice_new_token) == "alice-hkdf-secret"

    with profile_scope(bob["profile_id"]):
        bob_hkdf_key = installation_key()
        assert bob_hkdf_key == derive_profile_key(root_key, bob["profile_id"])
        assert bob_hkdf_key != root_key
        assert bob_hkdf_key != alice_hkdf_key
        # Cross-profile decryption fails with SecretDecryptionError (also an InvalidToken).
        with pytest.raises(SecretDecryptionError):
            unseal(alice_new_token)
        with pytest.raises(InvalidToken):
            unseal(alice_legacy_token)


def test_restore_with_sidecar_and_configured_secret_key_reseals_staged_secrets(
    isolated_env, monkeypatch
):
    # 1. Create a backup when using a generated installation key (creating <id>.secret.key).
    live_disk_key_path = installation_key_path()
    with transaction() as con:
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES('nyt_api_key',?,1) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value,secret=1",
            (seal("nyt-backed-up-secret"),),
        )
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES('goodreads_rss_url',?,1) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value,secret=1",
            (seal("https://www.goodreads.com/review/list_rss/12345?shelf=read"),),
        )
    original_disk_key = live_disk_key_path.read_bytes()
    snap = backups.create_backup()
    sidecar_path = (
        Path(settings.db).parent / "backups" / f"{snap['id']}.secret.key"
    )
    assert sidecar_path.is_file()

    # Overwrite live settings before restoring.
    with transaction() as con:
        con.execute("UPDATE settings SET value='' WHERE key='nyt_api_key'")

    # 2. Operator configures a brand-new AFTERWORD_SECRET_KEY and restores the snapshot.
    configured_root = Fernet.generate_key()
    monkeypatch.setenv("AFTERWORD_SECRET_KEY", configured_root.decode("ascii"))
    live_disk_key_path.unlink()

    restored = backups.restore_backup(snap["id"])
    assert restored["restored_backup"] == snap["id"]
    # Live secret.key file was NOT recreated/overwritten when AFTERWORD_SECRET_KEY is active.
    assert not live_disk_key_path.exists()

    # Restored secrets were re-sealed under configured_root (and Goodreads RSS normalized to secret=0).
    assert private_settings()["nyt_api_key"] == "nyt-backed-up-secret"
    nyt_row = row("SELECT value,secret FROM settings WHERE key='nyt_api_key'")
    assert nyt_row["secret"] == 1
    assert (
        Fernet(configured_root)
        .decrypt(nyt_row["value"].removeprefix("fernet:").encode("utf-8"))
        .decode("utf-8")
        == "nyt-backed-up-secret"
    )
    rss_row = row("SELECT value,secret FROM settings WHERE key='goodreads_rss_url'")
    assert rss_row["secret"] == 0
    assert rss_row["value"] == "https://www.goodreads.com/review/list_rss/12345?shelf=read"
    assert safe_settings(include_api_tokens=False)["unreadable_secrets"] == []
    assert original_disk_key.strip() != configured_root

    # 3. Secondary profile backup + restore under AFTERWORD_SECRET_KEY (no sidecar) validates HKDF key.
    reader_pw = f"reader-pw-{uuid.uuid4().hex}"  # ggignore
    reader = profiles.create_account("reader", reader_pw)
    with profile_scope(reader["profile_id"]):
        initialize(seed_demo=False)
        with transaction() as con:
            con.execute(
                "INSERT INTO settings(key,value,secret) VALUES('nyt_api_key',?,1) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value,secret=1",
                (seal("reader-hkdf-nyt-key"),),
            )
        secondary_snap = backups.create_backup()
        secondary_sidecar = (
            Path(settings.db).parent
            / "backups"
            / reader["profile_id"]
            / f"{secondary_snap['id']}.secret.key"
        )
        assert not secondary_sidecar.exists()
        with transaction() as con:
            con.execute("UPDATE settings SET value='' WHERE key='nyt_api_key'")
        backups.restore_backup(secondary_snap["id"])
        assert private_settings()["nyt_api_key"] == "reader-hkdf-nyt-key"


def test_goodreads_rss_stores_plaintext_and_decodes_legacy_fernet_rows(isolated_env):
    rss_url = "https://www.goodreads.com/review/list_rss/98765?shelf=read"
    with TestClient(app) as client:
        headers = _login_headers(client, "owner", OWNER_PASSWORD)
        save_res = client.put(
            "/api/settings/goodreads-rss",
            headers=headers,
            json={"url": rss_url},
        )
        assert save_res.status_code == 200
        stored_row = row(
            "SELECT value,secret FROM settings WHERE key='goodreads_rss_url'"
        )
        assert stored_row["secret"] == 0
        assert stored_row["value"] == rss_url
        assert not str(stored_row["value"]).startswith("fernet:")

        # Legacy encrypted row with secret=1 or secret=0 still decodes when valid.
        encrypted_rss = seal(rss_url)
        with transaction() as con:
            con.execute(
                "UPDATE settings SET value=?,secret=0 WHERE key='goodreads_rss_url'",
                (encrypted_rss,),
            )
        assert private_setting("goodreads_rss_url") == rss_url
        overview = client.get("/api/overview", headers=headers)
        assert overview.status_code == 200
        assert overview.json()["settings"]["goodreads_rss_url"] == rss_url
        assert overview.json()["settings"]["unreadable_secrets"] == []


@respx.mock
def test_unreadable_secrets_keep_overview_schedulers_and_put_recovery_working(
    isolated_env, monkeypatch
):
    respx.get("https://www.googleapis.com/books/v1/volumes").mock(
        return_value=httpx.Response(
            200,
            json={"kind": "books#volumes", "totalItems": 1, "items": [{"id": "ok"}]},
        )
    )
    stale_cipher = Fernet(Fernet.generate_key())

    def stale_token(plaintext: str) -> str:
        return "fernet:" + stale_cipher.encrypt(plaintext.encode("utf-8")).decode("utf-8")

    unreadable_values = {
        "embedding_api_key": stale_token("old-embed-secret"),
        "librarr_api_key": stale_token("old-librarr-secret"),
        "nyt_api_key": stale_token("old-nyt-secret"),
        "association_google_books_api_key": stale_token("old-google-secret"),
        "association_librarything_api_key": stale_token("old-lt-secret"),
        "llm_rerank_api_key": stale_token("old-llm-secret"),
        "digest_discord_webhook_url": stale_token(
            "https://discord.com/api/webhooks/111/old-hook"
        ),
        "digest_smtp_username": stale_token("old-smtp-user"),
        "digest_smtp_password": stale_token("old-smtp-pass"),
        "goodreads_rss_url": stale_token(
            "https://www.goodreads.com/review/list_rss/555?shelf=read"
        ),
    }

    with transaction() as con:
        for key, token_val in unreadable_values.items():
            secret_flag = 0 if key == "goodreads_rss_url" else 1
            con.execute(
                "INSERT INTO settings(key,value,secret) VALUES(?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value,secret=excluded.secret",
                (key, token_val, secret_flag),
            )

    # private_setting() returns fallback default instead of raising InvalidToken.
    assert private_setting("nyt_api_key", "fallback-val") == "fallback-val"
    assert private_setting("goodreads_rss_url", "") == ""

    # Single-connection invariant preserved on overview_payload() even with unreadable rows.
    import afterword_engine.main as main_module

    opened_connections = []
    original_connect = main_module.connect

    def track_connect():
        con = original_connect()
        opened_connections.append(con)
        return con

    monkeypatch.setattr(main_module, "connect", track_connect)
    payload = overview_payload(include_api_tokens=False)
    assert len(opened_connections) == 1
    monkeypatch.setattr(main_module, "connect", original_connect)

    assert payload["settings"]["unreadable_secrets"] == sorted(unreadable_values.keys())
    serialized = json.dumps(payload)
    for token_val in unreadable_values.values():
        assert token_val not in serialized
    assert "fernet:" not in serialized
    assert ".secret.key" not in serialized

    # Background jobs & schedulers continue running unaffected work without crashing.
    score_res = asyncio.run(handle_job("score"))
    assert "scored" in score_res

    async def _run_scheduler_ticks():
        stop = asyncio.Event()
        stop.set()
        await asyncio.gather(
            source_scheduler_loop(stop),
            digest_scheduler_loop(stop),
            goodreads_rss_scheduler_loop(stop),
        )

    asyncio.run(_run_scheduler_ticks())

    with TestClient(app) as client:
        headers = _login_headers(client, "owner", OWNER_PASSWORD)

        # GET /api/overview returns 200 with unreadable_secrets populated.
        overview_res = client.get("/api/overview", headers=headers)
        assert overview_res.status_code == 200
        assert overview_res.json()["settings"]["unreadable_secrets"] == sorted(
            unreadable_values.keys()
        )

        # 1. Saving untouched settings on each PUT endpoint returns 200 AND keeps
        # untouched unreadable ciphertexts intact in SQLite!
        assert (
            client.put(
                "/api/settings",
                headers=headers,
                json={"embedding_backend": "local", "embedding_model": "hashing-768"},
            ).status_code
            == 200
        )
        assert (
            row("SELECT value FROM settings WHERE key='embedding_api_key'")["value"]
            == unreadable_values["embedding_api_key"]
        )
        assert (
            row("SELECT value FROM settings WHERE key='librarr_api_key'")["value"]
            == unreadable_values["librarr_api_key"]
        )

        assert client.put("/api/settings/nyt", headers=headers, json={}).status_code == 200
        assert (
            row("SELECT value FROM settings WHERE key='nyt_api_key'")["value"]
            == unreadable_values["nyt_api_key"]
        )

        assert (
            client.put(
                "/api/settings/google-books",
                headers=headers,
                json={"api_key": None, "clear": False},
            ).status_code
            == 200
        )
        assert (
            row(
                "SELECT value FROM settings WHERE key='association_google_books_api_key'"
            )["value"]
            == unreadable_values["association_google_books_api_key"]
        )

        assert (
            client.put(
                "/api/settings/llm-rerank",
                headers=headers,
                json={
                    "enabled": False,
                    "provider": "openai",
                    "api_url": "https://api.openai.com/v1/chat/completions",
                    "model": "gpt-4o-mini",
                    "api_key": None,
                    "clear_api_key": False,
                },
            ).status_code
            == 200
        )
        assert (
            row("SELECT value FROM settings WHERE key='llm_rerank_api_key'")["value"]
            == unreadable_values["llm_rerank_api_key"]
        )

        assert (
            client.put(
                "/api/digest/settings",
                headers=headers,
                json={
                    "enabled": False,
                    "channels": [],
                    "app_url": "https://books.example.com",
                },
            ).status_code
            == 200
        )
        for digest_key in (
            "digest_discord_webhook_url",
            "digest_smtp_username",
            "digest_smtp_password",
        ):
            assert (
                row("SELECT value FROM settings WHERE key=?", (digest_key,))["value"]
                == unreadable_values[digest_key]
            )

        assert (
            client.put(
                "/api/associations/settings",
                headers=headers,
                json={
                    "openlibrary_enabled": True,
                    "openlibrary_contact": "ops@example.com",
                    "librarything_enabled": False,
                },
            ).status_code
            == 200
        )
        assert (
            row(
                "SELECT value FROM settings WHERE key='association_librarything_api_key'"
            )["value"]
            == unreadable_values["association_librarything_api_key"]
        )
        assert (
            row(
                "SELECT value FROM settings WHERE key='association_google_books_api_key'"
            )["value"]
            == unreadable_values["association_google_books_api_key"]
        )

        # 2. Clearing or replacing each unreadable secret across all 7 PUT endpoints returns 200
        # and removes every cleared/replaced key from unreadable_secrets!
        assert (
            client.put(
                "/api/settings",
                headers=headers,
                json={
                    "clear_embedding_api_key": True,
                    "clear_librarr_api_key": True,
                },
            ).status_code
            == 200
        )
        assert (
            client.put(
                "/api/settings/goodreads-rss",
                headers=headers,
                json={"url": ""},
            ).status_code
            == 200
        )
        assert (
            client.put(
                "/api/settings/nyt",
                headers=headers,
                json={"api_key": "fresh-nyt-key"},
            ).status_code
            == 200
        )
        assert (
            client.put(
                "/api/settings/google-books",
                headers=headers,
                json={"api_key": "fresh-google-key", "clear": False},
            ).status_code
            == 200
        )
        assert (
            client.put(
                "/api/settings/llm-rerank",
                headers=headers,
                json={
                    "enabled": False,
                    "provider": "openai",
                    "api_url": "https://api.openai.com/v1/chat/completions",
                    "model": "gpt-4o-mini",
                    "clear_api_key": True,
                },
            ).status_code
            == 200
        )
        assert (
            client.put(
                "/api/digest/settings",
                headers=headers,
                json={
                    "enabled": False,
                    "channels": [],
                    "app_url": "https://books.example.com",
                    "discord_webhook_url": "",
                    "smtp_username": "",
                    "smtp_password": "",
                },
            ).status_code
            == 200
        )
        assert (
            client.put(
                "/api/associations/settings",
                headers=headers,
                json={
                    "openlibrary_enabled": True,
                    "openlibrary_contact": "ops@example.com",
                    "librarything_enabled": False,
                    "librarything_api_key": "",
                },
            ).status_code
            == 200
        )

        recovered = client.get("/api/overview", headers=headers)
        assert recovered.status_code == 200
        assert recovered.json()["settings"]["unreadable_secrets"] == []
        assert recovered.json()["settings"]["nyt_api_key_set"] is True
        assert recovered.json()["settings"]["google_books_api_key_set"] is True
