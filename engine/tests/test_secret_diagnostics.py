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

from afterword_engine import profiles
from afterword_engine.config import FERNET_KEY_VALIDATION_MESSAGE, Settings, settings
from afterword_engine.database import initialize, private_setting, row, transaction
from afterword_engine.main import (
    app,
    digest_scheduler_loop,
    goodreads_rss_scheduler_loop,
    handle_job,
    overview_payload,
    source_scheduler_loop,
)
from afterword_engine.secret_diagnostics import (
    decode_setting_value,
    diagnose_private_settings,
    filter_untouched_unreadable_writes,
    is_encoded_secret_setting,
)
from afterword_engine.secrets import seal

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


def test_secret_diagnostics_unit_helpers_are_pure_and_isolated():
    active_cipher = Fernet(Fernet.generate_key())
    stale_cipher = Fernet(Fernet.generate_key())

    def custom_unseal(value: str) -> str:
        if not value.startswith("fernet:"):
            return value
        return active_cipher.decrypt(value.removeprefix("fernet:").encode("utf-8")).decode(
            "utf-8"
        )

    valid_secret = "fernet:" + active_cipher.encrypt(b"live-api-key").decode("utf-8")
    stale_secret = "fernet:" + stale_cipher.encrypt(b"stale-api-key").decode("utf-8")
    legacy_rss = "fernet:" + stale_cipher.encrypt(b"https://goodreads.example/rss").decode(
        "utf-8"
    )

    assert is_encoded_secret_setting("nyt_api_key", valid_secret, 1) is True
    assert is_encoded_secret_setting("embedding_model", "hashing-768", 0) is False
    assert is_encoded_secret_setting("goodreads_rss_url", legacy_rss, 0) is True
    assert (
        is_encoded_secret_setting(
            "goodreads_rss_url", "https://www.goodreads.com/review/list_rss/1", 0
        )
        is False
    )

    assert decode_setting_value(
        "nyt_api_key", valid_secret, 1, unseal_fn=custom_unseal
    ) == ("live-api-key", False)
    assert decode_setting_value(
        "nyt_api_key", stale_secret, 1, default="fallback", unseal_fn=custom_unseal
    ) == ("fallback", True)
    assert decode_setting_value(
        "embedding_model", "hashing-768", 0, unseal_fn=custom_unseal
    ) == ("hashing-768", False)

    decoded, unreadable = diagnose_private_settings(
        [
            ("embedding_model", "hashing-768", 0),
            {"key": "nyt_api_key", "value": valid_secret, "secret": 1},
            {"key": "llm_rerank_api_key", "value": stale_secret, "secret": 1},
            ("goodreads_rss_url", legacy_rss, 0),
        ],
        unseal_fn=custom_unseal,
        log_warnings=False,
    )
    assert decoded == {
        "embedding_model": "hashing-768",
        "nyt_api_key": "live-api-key",
        "llm_rerank_api_key": "",
        "goodreads_rss_url": "",
    }
    assert unreadable == ["goodreads_rss_url", "llm_rerank_api_key"]

    filtered = filter_untouched_unreadable_writes(
        {
            "embedding_backend": "local",
            "embedding_api_key": "",
            "librarr_api_key": "new-librarr-key",
        },
        unreadable_keys=["embedding_api_key", "librarr_api_key"],
        untouched_keys=["embedding_api_key"],
    )
    assert filtered == {
        "embedding_backend": "local",
        "librarr_api_key": "new-librarr-key",
    }


def test_startup_rejects_malformed_secret_key_and_strips_whitespace(
    isolated_env, monkeypatch
):
    hex_64 = "a" * 64
    with pytest.raises(
        ValidationError, match="URL-safe base64-encoded 32-byte Fernet key"
    ):
        Settings(secret_key=hex_64)

    valid_key = Fernet.generate_key().decode("ascii")
    padded_settings = Settings(secret_key=f"  \n{valid_key}\t\n ")
    assert padded_settings.secret_key == valid_key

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

    assert private_setting("nyt_api_key", "fallback-val") == "fallback-val"
    assert private_setting("goodreads_rss_url", "") == ""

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

        overview_res = client.get("/api/overview", headers=headers)
        assert overview_res.status_code == 200
        assert overview_res.json()["settings"]["unreadable_secrets"] == sorted(
            unreadable_values.keys()
        )

        # Partial saves return 200 and leave untouched unreadable ciphertexts intact in SQLite.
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

        # Explicit clear/replace actions across all 7 PUT endpoints recover every secret.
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
