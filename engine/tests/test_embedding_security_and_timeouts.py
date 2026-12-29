from __future__ import annotations

import asyncio
import json
from pathlib import Path
import socket
import time

from fastapi.testclient import TestClient
import httpx
import pytest
import respx

from auth_helpers import authenticated_headers
from afterword_engine import embeddings, main
from afterword_engine.config import Settings, settings
from afterword_engine.database import initialize, transaction
from afterword_engine.embeddings import (
    OllamaEmbedder,
    OpenAICompatibleEmbedder,
    embedding_allowed_hosts,
)
from afterword_engine.main import EngineSettings, app, private_settings


PUBLIC_IP = "93.184.216.34"
REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture()
def database(tmp_path: Path):
    settings.db = str(tmp_path / "embedding-security.db")
    initialize()
    return settings.db


def _assert_no_saved_embedding_settings() -> None:
    stored = private_settings()
    for key in ("embedding_backend", "embedding_model", "embedding_url", "embedding_api_key"):
        assert key not in stored


def test_embedding_allowed_hosts_defaults_and_config_docs_contract(monkeypatch) -> None:
    monkeypatch.delenv("AFTERWORD_EMBEDDING_ALLOWED_HOSTS", raising=False)
    fresh = Settings(_env_file=None)
    assert fresh.embedding_allowed_hosts == "ollama"
    assert embedding_allowed_hosts(" ollama , INTERNAL.EMBED. , [::1] ") == {
        "ollama",
        "internal.embed",
        "::1",
    }

    compose_text = (REPO_ROOT / "compose.yaml").read_text(encoding="utf-8")
    env_example = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    config_text = (REPO_ROOT / "docs" / "configuration.md").read_text(encoding="utf-8")
    assert "AFTERWORD_EMBEDDING_ALLOWED_HOSTS: ${EMBEDDING_ALLOWED_HOSTS:-ollama}" in compose_text
    assert "EMBEDDING_ALLOWED_HOSTS=ollama" in env_example
    assert "`EMBEDDING_ALLOWED_HOSTS`" in config_text

    # Allowlisted default http://ollama:11434 passes validate_values without DNS resolution.
    def forbid_dns(*_args, **_kwargs):
        raise AssertionError("allowlisted host should not trigger public DNS resolution")

    monkeypatch.setattr(socket, "getaddrinfo", forbid_dns)
    EngineSettings(
        embedding_backend="ollama",
        embedding_model="qwen3-embedding:0.6b",
        embedding_url="http://ollama:11434",
    ).validate_values()


@pytest.mark.parametrize(
    "blocked_url",
    [
        "http://127.0.0.1:11434",
        "http://169.254.169.254",
        "http://169.254.169.254/latest/meta-data",
        "http://[::1]:11434",
        "http://localhost:11434",
        "http://10.0.0.8:11434",
        "http://metadata.google.internal/v1",
    ],
)
@respx.mock
def test_unallowlisted_private_loopback_link_local_and_metadata_targets_fail_with_zero_packets(
    database, monkeypatch, blocked_url: str
) -> None:
    monkeypatch.setattr(settings, "embedding_allowed_hosts", "ollama")
    catch_all = respx.route().mock(return_value=httpx.Response(200, json={"embeddings": [[1.0]]}))

    with TestClient(app, headers=authenticated_headers()) as client:
        for backend in ("ollama", "openai-compatible"):
            resp = client.put(
                "/api/settings",
                json={
                    "embedding_backend": backend,
                    "embedding_model": "qwen3-embedding:0.6b",
                    "embedding_url": blocked_url,
                },
            )
            assert resp.status_code == 400
            assert "allowed" in resp.json()["detail"].lower()

    assert catch_all.call_count == 0
    _assert_no_saved_embedding_settings()

    # Direct client calls also reject unallowlisted targets before opening any connection.
    with pytest.raises(ValueError, match="not allowed"):
        asyncio.run(OllamaEmbedder(blocked_url, "qwen3-embedding:0.6b").embed(["probe"]))
    with pytest.raises(ValueError, match="not allowed"):
        asyncio.run(
            OpenAICompatibleEmbedder(blocked_url, "text-embedding-3-small", "sk-test").embed(
                ["probe"]
            )
        )
    assert catch_all.call_count == 0


@pytest.mark.parametrize(
    ("target_backend", "target_model"),
    [
        ("local", "hashing-768"),
        ("fastembed", "BAAI/bge-small-en-v1.5"),
    ],
)
@pytest.mark.parametrize(
    "retained_url",
    [
        "http://127.0.0.1:11434",
        "http://broken-host.invalid:11434",
        "http://169.254.169.254/latest/meta-data",
        "ftp://malformed.example:21",
    ],
)
@respx.mock
def test_in_process_backends_allow_fallback_from_broken_or_blocked_remote_url_and_clear_url(
    database,
    monkeypatch,
    target_backend: str,
    target_model: str,
    retained_url: str,
) -> None:
    monkeypatch.setattr(settings, "embedding_allowed_hosts", "ollama")
    catch_all = respx.route().mock(return_value=httpx.Response(200, json={"embeddings": [[1.0]]}))

    def fail_dns(*_args, **_kwargs):
        raise socket.gaierror("DNS resolution failed")

    monkeypatch.setattr(socket, "getaddrinfo", fail_dns)

    # Seed a stored remote backend pointing at a broken/unallowlisted host.
    with transaction() as con:
        con.execute(
            "INSERT OR REPLACE INTO settings(key,value,secret) VALUES('embedding_backend','ollama',0)"
        )
        con.execute(
            "INSERT OR REPLACE INTO settings(key,value,secret) VALUES('embedding_model','qwen3-embedding:0.6b',0)"
        )
        con.execute(
            "INSERT OR REPLACE INTO settings(key,value,secret) VALUES('embedding_url',?,0)",
            (retained_url,),
        )

    if target_backend == "fastembed":
        class StubFastEmbedder:
            name = "fastembed"
            model = target_model

            async def health(self):
                return {"ok": True, "backend": self.name, "model": self.model, "dimensions": 384}

        monkeypatch.setattr(main, "get_embedder", lambda *_args, **_kwargs: StubFastEmbedder())

    # Direct EngineSettings validation skips scheme and host checks for in-process backends.
    EngineSettings(
        embedding_backend=target_backend,
        embedding_model=target_model,
        embedding_url=retained_url,
    ).validate_values(check_embedding_host=True)

    with TestClient(app, headers=authenticated_headers()) as client:
        resp = client.put(
            "/api/settings",
            json={
                "embedding_backend": target_backend,
                "embedding_model": target_model,
                "embedding_url": retained_url,
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["saved"] is True
        assert body["settings"]["embedding_backend"] == target_backend
        assert body["settings"]["embedding_model"] == target_model
        assert body["settings"]["embedding_url"] == ""

    assert catch_all.call_count == 0
    saved = private_settings()
    assert saved["embedding_backend"] == target_backend
    assert saved["embedding_model"] == target_model
    assert saved["embedding_url"] == ""


@respx.mock
def test_partial_embedding_url_update_still_validates_remote_backend_and_librarr_only_preserves_embedding(
    database, monkeypatch
) -> None:
    monkeypatch.setattr(settings, "embedding_allowed_hosts", "ollama")
    monkeypatch.setattr(settings, "librarr_allowed_hosts", "librarr")
    catch_all = respx.route().mock(return_value=httpx.Response(200, json={"embeddings": [[1.0]]}))

    with transaction() as con:
        con.execute(
            "INSERT OR REPLACE INTO settings(key,value,secret) VALUES('embedding_backend','ollama',0)"
        )
        con.execute(
            "INSERT OR REPLACE INTO settings(key,value,secret) VALUES('embedding_model','qwen3-embedding:0.6b',0)"
        )
        con.execute(
            "INSERT OR REPLACE INTO settings(key,value,secret) VALUES('embedding_url','http://ollama:11434',0)"
        )

    with TestClient(app, headers=authenticated_headers()) as client:
        # Partial update of only embedding_url while stored backend is remote must still reject blocked hosts.
        rejected = client.put(
            "/api/settings",
            json={"embedding_url": "http://127.0.0.1:11434"},
        )
        assert rejected.status_code == 400
        assert "allowed" in rejected.json()["detail"].lower()

        # Librarr-only update leaves stored embedding fields untouched.
        librarr_only = client.put(
            "/api/settings",
            json={
                "librarr_url": "http://librarr:8787",
                "librarr_api_key": "librarr-secret",
                "librarr_media_type": "ebook",
            },
        )
        assert librarr_only.status_code == 200
        assert librarr_only.json()["settings"]["embedding_backend"] == "ollama"
        assert librarr_only.json()["settings"]["embedding_url"] == "http://ollama:11434"

    assert catch_all.call_count == 0
    saved = private_settings()
    assert saved["embedding_backend"] == "ollama"
    assert saved["embedding_url"] == "http://ollama:11434"
    assert saved["librarr_url"] == "http://librarr:8787"


@respx.mock
def test_allowlisted_and_public_redirects_and_errors_fail_closed_and_scrub_upstream_details(
    database, monkeypatch
) -> None:
    monkeypatch.setattr(settings, "embedding_allowed_hosts", "ollama")
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *_a, **_kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (PUBLIC_IP, 443))],
    )

    ollama_route = respx.post("http://ollama:11434/api/embed").mock(
        side_effect=[
            httpx.Response(
                302,
                headers={"location": "http://169.254.169.254/latest/meta-data/iam"},
            ),
            httpx.Response(401, json={"error": "unauthorized secret backend"}),
            httpx.Response(503, text="upstream gateway 503"),
            httpx.Response(200, json={"embeddings": [[0.25, 0.75]]}),
        ]
    )
    metadata_route = respx.get("http://169.254.169.254/latest/meta-data/iam").mock(
        return_value=httpx.Response(200, text="leaked")
    )
    public_route = respx.post(f"https://{PUBLIC_IP}/v1/embeddings").mock(
        side_effect=[
            httpx.Response(
                302,
                headers={"location": "http://127.0.0.1:11434/api/tags"},
            ),
            httpx.Response(404, text="not found"),
        ]
    )
    loopback_route = respx.get("http://127.0.0.1:11434/api/tags").mock(
        return_value=httpx.Response(200, text="leaked")
    )

    with TestClient(app, headers=authenticated_headers()) as client:
        expected_ollama_Substrings = (
            "Redirects are not allowed",
            "HTTP 401: unauthorized secret backend",
            "HTTP 503",
        )
        for expected_msg in expected_ollama_Substrings:
            failed = client.put(
                "/api/settings",
                json={
                    "embedding_backend": "ollama",
                    "embedding_model": "qwen3-embedding:0.6b",
                    "embedding_url": "http://ollama:11434",
                },
            )
            assert failed.status_code == 400
            detail = failed.json()["detail"]
            assert expected_msg in detail
            for forbidden in (
                "302",
                "169.254.169.254",
                "meta-data",
                "Redirect location",
                "Unauthorized",
                "Service Unavailable",
                "upstream gateway",
            ):
                assert forbidden not in detail

        for expected_public_msg in ("Redirects are not allowed", "HTTP 404"):
            failed_public = client.put(
                "/api/settings",
                json={
                    "embedding_backend": "openai-compatible",
                    "embedding_model": "text-embedding-3-small",
                    "embedding_url": "https://embeddings.example/v1",
                    "embedding_api_key": "sk-example",
                },
            )
            assert failed_public.status_code == 400
            detail_public = failed_public.json()["detail"]
            assert expected_public_msg in detail_public
            for forbidden in (
                "302",
                "127.0.0.1",
                PUBLIC_IP,
                "Not Found",
                "not found",
                "Redirect location",
            ):
                assert forbidden not in detail_public

        _assert_no_saved_embedding_settings()

        succeeded = client.put(
            "/api/settings",
            json={
                "embedding_backend": "ollama",
                "embedding_model": "qwen3-embedding:0.6b",
                "embedding_url": "http://ollama:11434",
            },
        )
        assert succeeded.status_code == 200
        assert succeeded.json()["saved"] is True

    assert ollama_route.call_count == 4
    assert public_route.call_count == 2
    assert metadata_route.call_count == 0
    assert loopback_route.call_count == 0
    assert private_settings()["embedding_backend"] == "ollama"


def test_embedding_clients_disable_redirects_and_ignore_env_proxies(monkeypatch) -> None:
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9999")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9999")
    monkeypatch.setenv("ALL_PROXY", "http://127.0.0.1:9999")
    monkeypatch.setattr(settings, "embedding_allowed_hosts", "ollama")
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *_a, **_kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (PUBLIC_IP, 443))],
    )

    observed_client_kwargs: list[dict] = []
    real_async_client = httpx.AsyncClient

    def spy_async_client(*args, **kwargs):
        observed_client_kwargs.append(dict(kwargs))
        transport = httpx.MockTransport(
            lambda req: httpx.Response(
                200,
                json=(
                    {"embeddings": [[1.0, 0.0]]}
                    if req.url.path == "/api/embed"
                    else {"data": [{"index": 0, "embedding": [1.0, 0.0]}]}
                ),
                request=req,
            )
        )
        return real_async_client(*args, transport=transport, **kwargs)

    monkeypatch.setattr(embeddings.httpx, "AsyncClient", spy_async_client)

    assert asyncio.run(OllamaEmbedder("http://ollama:11434", "m1").embed(["a"])) == [[1.0, 0.0]]
    assert asyncio.run(
        OpenAICompatibleEmbedder("https://embeddings.example/v1", "m2", "k").embed(["a"])
    ) == [[1.0, 0.0]]

    assert len(observed_client_kwargs) == 2
    for kwargs in observed_client_kwargs:
        assert kwargs.get("follow_redirects") is False
        assert kwargs.get("trust_env") is False


@respx.mock
def test_dns_rebinding_fails_closed_and_pins_resolved_public_ip(database, monkeypatch) -> None:
    # Part 1: DNS resolves to a public IP during validate_values, then flips to 127.0.0.1 during embed.
    dns_answers = iter(
        [
            [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (PUBLIC_IP, 443))],
            [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))],
        ]
    )
    monkeypatch.setattr(socket, "getaddrinfo", lambda *_a, **_kw: next(dns_answers))
    any_http = respx.route().mock(
        return_value=httpx.Response(200, json={"data": [{"index": 0, "embedding": [1.0]}]})
    )

    with TestClient(app, headers=authenticated_headers()) as client:
        rebound = client.put(
            "/api/settings",
            json={
                "embedding_backend": "openai-compatible",
                "embedding_model": "text-embedding-3-small",
                "embedding_url": "https://rebind.example/v1",
                "embedding_api_key": "sk-rebind",
            },
        )

    assert rebound.status_code == 400
    assert "private, loopback, and link-local" in rebound.json()["detail"].lower()
    assert any_http.call_count == 0
    _assert_no_saved_embedding_settings()

    # Part 2: Even if DNS flips to 127.0.0.1 immediately after resolve_public_target inside embed,
    # outbound traffic stays pinned to PUBLIC_IP and sanitizes PUBLIC_IP from transport errors.
    post_resolve_calls = 0

    def flip_after_first_resolve(*_args, **_kwargs):
        nonlocal post_resolve_calls
        post_resolve_calls += 1
        if post_resolve_calls == 1:
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (PUBLIC_IP, 443))]
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))]

    monkeypatch.setattr(socket, "getaddrinfo", flip_after_first_resolve)
    respx.routes.clear()
    pinned_route = respx.post(f"https://{PUBLIC_IP}/v1/embeddings").mock(
        side_effect=httpx.ConnectTimeout(f"Timed out connecting to {PUBLIC_IP}:443")
    )
    loopback_post = respx.post("https://127.0.0.1/v1/embeddings").mock(
        return_value=httpx.Response(200, json={"data": [{"index": 0, "embedding": [1.0]}]})
    )

    embedder = OpenAICompatibleEmbedder("https://rebind.example/v1", "text-embedding-3-small", "sk")
    with pytest.raises(httpx.ConnectTimeout) as exc_info:
        asyncio.run(embedder.embed(["hello"]))

    assert pinned_route.call_count == 1
    assert loopback_post.call_count == 0
    sent_req = pinned_route.calls[0].request
    assert sent_req.url.host == PUBLIC_IP
    assert sent_req.headers["host"] == "rebind.example"
    assert sent_req.extensions["sni_hostname"] == "rebind.example"
    assert PUBLIC_IP not in str(exc_info.value)
    assert "rebind.example" in str(exc_info.value)


def test_update_settings_caps_verification_at_90s_and_allows_cold_warmup_within_budget(
    database, monkeypatch
) -> None:
    assert main.EMBEDDING_VERIFICATION_TIMEOUT_SECONDS == 90.0
    monkeypatch.setattr(main, "EMBEDDING_VERIFICATION_TIMEOUT_SECONDS", 0.08)

    class HangingEmbedder:
        name = "ollama"
        model = "qwen3-embedding:0.6b"

        async def health(self):
            await asyncio.sleep(0.3)
            return {"ok": True, "backend": self.name, "model": self.model, "dimensions": 4}

    monkeypatch.setattr(main, "get_embedder", lambda *_a, **_kw: HangingEmbedder())

    with TestClient(app, headers=authenticated_headers()) as client:
        timed_out = client.put(
            "/api/settings",
            json={
                "embedding_backend": "ollama",
                "embedding_model": "qwen3-embedding:0.6b",
                "embedding_url": "http://ollama:11434",
            },
        )
        assert timed_out.status_code == 400
        assert "timed out" in timed_out.json()["detail"].lower()
        _assert_no_saved_embedding_settings()

        # Cold FastEmbedder/Ollama warmup within budget succeeds and saves cleanly.
        class WarmupEmbedder:
            name = "fastembed"
            model = "BAAI/bge-small-en-v1.5"

            async def health(self):
                await asyncio.sleep(0.02)
                return {"ok": True, "backend": self.name, "model": self.model, "dimensions": 384}

        def slow_get_embedder(*_args, **_kwargs):
            time.sleep(0.01)
            return WarmupEmbedder()

        monkeypatch.setattr(main, "get_embedder", slow_get_embedder)
        warmed = client.put(
            "/api/settings",
            json={
                "embedding_backend": "fastembed",
                "embedding_model": "BAAI/bge-small-en-v1.5",
                "embedding_url": "http://ollama:11434",
            },
        )
        assert warmed.status_code == 200
        assert warmed.json()["saved"] is True

    saved = private_settings()
    assert saved["embedding_backend"] == "fastembed"
    assert saved["embedding_model"] == "BAAI/bge-small-en-v1.5"


def test_update_settings_discards_pending_changes_when_caller_disconnects(
    database, monkeypatch
) -> None:
    headers = authenticated_headers()
    with transaction() as con:
        con.execute(
            "INSERT OR REPLACE INTO settings(key,value,secret) VALUES('embedding_backend','local',0)"
        )
        con.execute(
            "INSERT OR REPLACE INTO settings(key,value,secret) VALUES('embedding_model','hashing-768',0)"
        )
        con.execute(
            "INSERT OR REPLACE INTO settings(key,value,secret) VALUES('embedding_url','http://ollama:11434',0)"
        )

    async def run() -> list[dict]:
        health_started = asyncio.Event()
        release_health = asyncio.Event()

        class PausingEmbedder:
            name = "ollama"
            model = "qwen3-embedding:0.6b"

            async def health(self):
                health_started.set()
                await release_health.wait()
                return {"ok": True, "backend": self.name, "model": self.model, "dimensions": 4}

        monkeypatch.setattr(main, "get_embedder", lambda *_a, **_kw: PausingEmbedder())

        body_bytes = json.dumps(
            {
                "embedding_backend": "ollama",
                "embedding_model": "qwen3-embedding:0.6b",
                "embedding_url": "http://ollama:11434",
            }
        ).encode("utf-8")
        raw_headers = [
            (key.lower().encode("latin-1"), value.encode("latin-1"))
            for key, value in {
                **headers,
                "content-type": "application/json",
                "host": "testserver",
            }.items()
        ]
        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "PUT",
            "scheme": "http",
            "path": "/api/settings",
            "raw_path": b"/api/settings",
            "query_string": b"",
            "headers": raw_headers,
            "client": ("127.0.0.1", 50000),
            "server": ("testserver", 80),
        }
        inbound: asyncio.Queue[dict] = asyncio.Queue()
        await inbound.put({"type": "http.request", "body": body_bytes, "more_body": False})
        sent_messages: list[dict] = []

        async def send(message: dict) -> None:
            sent_messages.append(message)

        task = asyncio.create_task(app(scope, inbound.get, send))
        await asyncio.wait_for(health_started.wait(), timeout=2.0)

        # Simulate client disconnect while health verification is in flight.
        await inbound.put({"type": "http.disconnect"})
        release_health.set()
        await asyncio.wait_for(task, timeout=2.0)
        return sent_messages

    messages = asyncio.run(run())
    start_msg = next(msg for msg in messages if msg["type"] == "http.response.start")
    assert start_msg["status"] == 499

    preserved = private_settings()
    assert preserved["embedding_backend"] == "local"
    assert preserved["embedding_model"] == "hashing-768"
    assert preserved["embedding_url"] == "http://ollama:11434"


@respx.mock
def test_embedding_discovery_test_and_save_enforce_origin_scoped_keys_and_skip_rebuilds(
    database, monkeypatch
) -> None:
    monkeypatch.setattr(settings, "embedding_allowed_hosts", "ollama")

    def fake_getaddrinfo(host, port, *_a, **_kw):
        ip = "192.168.65.254" if host == "host.docker.internal" else PUBLIC_IP
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port or 443))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)

    captured_auth: list[tuple[str, str, str | None]] = []

    def handle_public(req: httpx.Request) -> httpx.Response:
        logical_host = req.headers.get("host", "")
        auth = req.headers.get("authorization")
        captured_auth.append((logical_host, req.url.path, auth))
        if logical_host == "origin-a.example":
            if auth != "Bearer sk-origin-a-secret123":
                return httpx.Response(
                    401, json={"error": {"message": "Missing or invalid Origin A key"}}
                )
            if req.url.path.endswith("/models"):
                return httpx.Response(
                    200,
                    json={"data": [{"id": "bge-m3"}, {"id": "nomic-embed-text"}]},
                )
            return httpx.Response(
                200,
                json={"data": [{"index": 0, "embedding": [0.2, 0.4, 0.8]}]},
            )
        if logical_host == "origin-b.example":
            if auth is not None:
                raise AssertionError(
                    f"Saved Origin A Bearer token leaked to Origin B: {auth}"
                )
            if req.url.path.endswith("/models"):
                return httpx.Response(200, json={"data": [{"id": "bge-base"}]})
            return httpx.Response(
                200,
                json={"data": [{"index": 0, "embedding": [0.5, 0.5]}]},
            )
        if logical_host == "ratelimited.example":
            return httpx.Response(
                429, json={"error": {"message": "Too many embedding requests"}}
            )
        return httpx.Response(404, json={"error": "model not found"})

    respx.route(host=PUBLIC_IP).mock(side_effect=handle_public)

    with TestClient(app, headers=authenticated_headers()) as client:
        # 1. Local and FastEmbed presets via GET /api/embeddings/models
        fastembed_res = client.get("/api/embeddings/models?backend=fastembed")
        assert fastembed_res.status_code == 200
        preset_ids = [m["id"] for m in fastembed_res.json()["models"]]
        assert "BAAI/bge-small-en-v1.5" in preset_ids

        # 2. Unallowlisted local/container host surfaces AFTERWORD_EMBEDDING_ALLOWED_HOSTS guidance
        blocked_local = client.post(
            "/api/settings/embeddings/test",
            json={
                "backend": "ollama",
                "model": "qwen3-embedding:0.6b",
                "url": "http://host.docker.internal:11434",
            },
        )
        assert blocked_local.status_code == 400
        assert "AFTERWORD_EMBEDDING_ALLOWED_HOSTS" in blocked_local.json()["detail"]

        # 3. Save Origin A with API key
        saved_a = client.put(
            "/api/settings",
            json={
                "embedding_backend": "openai-compatible",
                "embedding_model": "bge-m3",
                "embedding_url": "https://origin-a.example/v1",
                "embedding_api_key": "sk-origin-a-secret123",
            },
        )
        assert saved_a.status_code == 200
        assert saved_a.json()["embedding"]["checked"] is True

        # Unchanged save skips probe and reports checked: False
        unchanged_a = client.put(
            "/api/settings",
            json={
                "embedding_backend": "openai-compatible",
                "embedding_model": "bge-m3",
                "embedding_url": "https://origin-a.example/v1",
                "embedding_api_key": "",
            },
        )
        assert unchanged_a.status_code == 200
        assert unchanged_a.json()["embedding"]["checked"] is False

        with transaction() as con:
            con.execute("DELETE FROM jobs WHERE kind='rebuild_embeddings'")
            gen_before = con.execute(
                "SELECT value FROM settings WHERE key='embedding_target_generation'"
            ).fetchone()[0]

        # 4. Standalone test on Origin A reuses saved key without queuing rebuild_embeddings
        test_a = client.post(
            "/api/settings/embeddings/test",
            json={
                "backend": "openai-compatible",
                "model": "bge-m3",
                "url": "https://origin-a.example/v1/embeddings",
            },
        )
        assert test_a.status_code == 200
        body_a = test_a.json()
        assert body_a["ok"] is True
        assert body_a["dimensions"] == 3
        assert isinstance(body_a["latency_ms"], int)

        # 5. Standalone test on rate-limited host surfaces HTTP 429 without queuing rebuilds
        test_429 = client.post(
            "/api/settings/embeddings/test",
            json={
                "backend": "openai-compatible",
                "model": "bge-m3",
                "url": "https://ratelimited.example/v1",
            },
        )
        assert test_429.status_code == 502
        assert "HTTP 429: Too many embedding requests" in test_429.json()["detail"]

        # 6. GET /api/embeddings/models ignores use_saved_key even on saved Origin A
        get_models_a = client.get(
            "/api/embeddings/models",
            params={
                "backend": "openai-compatible",
                "url": "https://origin-a.example/v1",
                "use_saved_key": "true",
            },
        )
        assert get_models_a.status_code == 502
        assert "HTTP 401" in get_models_a.json()["detail"]

        # 7. POST /api/embeddings/models defaults use_saved_key=False, allows True on Origin A, blocks Origin B
        post_default_false = client.post(
            "/api/embeddings/models",
            json={
                "backend": "openai-compatible",
                "url": "https://origin-a.example/v1",
            },
        )
        assert post_default_false.status_code == 502
        assert "HTTP 401" in post_default_false.json()["detail"]

        post_saved_ok = client.post(
            "/api/embeddings/models",
            json={
                "backend": "openai-compatible",
                "url": "https://origin-a.example/v1/embeddings",
                "use_saved_key": True,
            },
        )
        assert post_saved_ok.status_code == 200
        assert [m["id"] for m in post_saved_ok.json()["models"]] == [
            "bge-m3",
            "nomic-embed-text",
        ]

        post_cross_origin = client.post(
            "/api/embeddings/models",
            json={
                "backend": "openai-compatible",
                "url": "https://origin-b.example/v1",
                "use_saved_key": True,
            },
        )
        assert post_cross_origin.status_code == 400
        assert "origin match" in post_cross_origin.json()["detail"]

        # 8. Testing Origin B with blank key never forwards saved Origin A token and never queues rebuilds
        test_b = client.post(
            "/api/settings/embeddings/test",
            json={
                "backend": "openai-compatible",
                "model": "bge-base",
                "url": "https://origin-b.example/v1",
            },
        )
        assert test_b.status_code == 200
        assert test_b.json()["dimensions"] == 2

        with transaction() as con:
            rebuild_jobs = con.execute(
                "SELECT COUNT(*) FROM jobs WHERE kind='rebuild_embeddings'"
            ).fetchone()[0]
            gen_after = con.execute(
                "SELECT value FROM settings WHERE key='embedding_target_generation'"
            ).fetchone()[0]
        assert rebuild_jobs == 0
        assert gen_after == gen_before
        assert private_settings()["embedding_url"] == "https://origin-a.example/v1"
        assert private_settings()["embedding_api_key"] == "sk-origin-a-secret123"

        # 9. Saving Origin B with blank key never sends Origin A token and clears stored key
        saved_b = client.put(
            "/api/settings",
            json={
                "embedding_backend": "openai-compatible",
                "embedding_model": "bge-base",
                "embedding_url": "https://origin-b.example/v1",
                "embedding_api_key": "",
            },
        )
        assert saved_b.status_code == 200
        assert saved_b.json()["settings"]["embedding_api_key_set"] is False
        assert private_settings()["embedding_api_key"] == ""
