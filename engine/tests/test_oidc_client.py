from __future__ import annotations

import asyncio
import base64
import logging
from pathlib import Path
import secrets
import socket
import time
from typing import Any
from urllib.parse import parse_qs, urlparse

from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
import httpx
import jwt
import pytest
import respx

from afterword_engine import backups, main, profiles
from afterword_engine.config import settings
from afterword_engine.database import initialize
from afterword_engine.main import app
from afterword_engine.oidc import (
    CodedHTTPException,
    OidcClient,
    clear_oidc_cache,
    resolve_oidc_config,
)


class CountingAsyncStream(httpx.AsyncByteStream):
    def __init__(self, chunk: bytes, count: int) -> None:
        self._chunk = chunk
        self._count = count
        self.chunks_yielded = 0
        self.bytes_yielded = 0
        self.closed = False

    async def __aiter__(self):
        for _ in range(self._count):
            self.chunks_yielded += 1
            self.bytes_yielded += len(self._chunk)
            yield self._chunk

    async def aclose(self) -> None:
        self.closed = True


def _encoded_integer(value: int) -> str:
    raw = value.to_bytes((value.bit_length() + 7) // 8, "big")
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _make_rsa_jwk(kid: str) -> tuple[rsa.RSAPrivateKey, dict[str, str]]:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = private_key.public_key().public_numbers()
    return private_key, {
        "kty": "RSA",
        "use": "sig",
        "alg": "RS256",
        "kid": kid,
        "n": _encoded_integer(public.n),
        "e": _encoded_integer(public.e),
    }


def _sign_id_token(
    private_key: rsa.RSAPrivateKey,
    *,
    kid: str | None,
    issuer: str = "https://identity.example",
    client_id: str = "bookward-client",
    subject: str = "subject-1",
    nonce: str = "nonce-1",
    email: str = "reader@example.test",
    name: str = "Reader",
    now: int | None = None,
    extra_claims: dict[str, Any] | None = None,
) -> str:
    issued_at = int(time.time()) if now is None else now
    claims: dict[str, Any] = {
        "iss": issuer,
        "sub": subject,
        "aud": client_id,
        "iat": issued_at,
        "exp": issued_at + 600,
        "nonce": nonce,
        "email": email,
        "email_verified": True,
        "name": name,
    }
    if extra_claims:
        claims.update(extra_claims)
    headers = {"kid": kid} if kid is not None else None
    return jwt.encode(claims, private_key, algorithm="RS256", headers=headers)


def _sign_minimal_id_token(
    private_key: rsa.RSAPrivateKey,
    *,
    kid: str,
    issuer: str = "https://identity.example",
    client_id: str = "bookward-client",
    subject: str = "subject-1",
    nonce: str = "nonce-1",
    now: int | None = None,
    extra_claims: dict[str, Any] | None = None,
) -> str:
    issued_at = int(time.time()) if now is None else now
    claims: dict[str, Any] = {
        "iss": issuer,
        "sub": subject,
        "aud": client_id,
        "iat": issued_at,
        "exp": issued_at + 600,
        "nonce": nonce,
    }
    if extra_claims:
        claims.update(extra_claims)
    return jwt.encode(claims, private_key, algorithm="RS256", headers={"kid": kid})


@pytest.fixture()
def oidc_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setattr(settings, "db", str(data_dir / "afterword.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)
    monkeypatch.setattr(settings, "oidc_issuer", "https://identity.example")
    monkeypatch.setattr(settings, "oidc_allowed_hosts", "identity.example")
    monkeypatch.setattr(settings, "oidc_client_id", "bookward-client")
    monkeypatch.setattr(settings, "oidc_client_secret", "test-client-secret")
    monkeypatch.setattr(
        settings, "oidc_redirect_uri", "https://bookward.example/auth/oidc/callback"
    )
    monkeypatch.setattr(settings, "oidc_auto_provision", False)
    monkeypatch.setattr(settings, "oidc_max_bytes", 1_000_000)
    monkeypatch.setattr(settings, "oidc_cache_ttl_seconds", 300.0)
    monkeypatch.setattr(settings, "oidc_jwks_refresh_cooldown_seconds", 10.0)
    profiles.initialize_auth()
    if profiles.account_count() == 0:
        profiles.create_first_admin("owner", "owner-password-with-enough-length")
    initialize(seed_demo=False)
    clear_oidc_cache()
    yield data_dir
    clear_oidc_cache()


def _mock_standard_provider(
    issuer: str,
    jwk: dict[str, str],
) -> tuple[respx.Route, respx.Route]:
    discovery_route = respx.get(f"{issuer}/.well-known/openid-configuration").mock(
        return_value=httpx.Response(
            200,
            json={
                "issuer": issuer,
                "authorization_endpoint": f"{issuer}/authorize",
                "token_endpoint": f"{issuer}/token",
                "jwks_uri": f"{issuer}/jwks",
            },
        )
    )
    jwks_route = respx.get(f"{issuer}/jwks").mock(
        return_value=httpx.Response(200, json={"keys": [jwk]})
    )
    return discovery_route, jwks_route


@pytest.mark.parametrize("auto_provision", [False, True])
@pytest.mark.parametrize("disable_mode", ["account", "profile"])
@respx.mock
def test_disabled_sso_account_or_profile_returns_account_disabled_code(
    oidc_env: Path,
    monkeypatch: pytest.MonkeyPatch,
    auto_provision: bool,
    disable_mode: str,
) -> None:
    issuer = settings.oidc_issuer
    monkeypatch.setattr(settings, "oidc_auto_provision", auto_provision)
    private_key, jwk = _make_rsa_jwk("disabled-key")
    _mock_standard_provider(issuer, jwk)

    account = profiles.create_oidc_account(
        issuer, "disabled-subject", "disabled@example.test", "Disabled Reader"
    )
    if disable_mode == "account":
        with profiles.auth_connect() as con:
            con.execute("UPDATE accounts SET status='disabled' WHERE id=?", (account["id"],))
            con.commit()
    else:
        with profiles.auth_connect() as con:
            con.execute(
                "UPDATE profiles SET status='disabled' WHERE id=?",
                (account["profile_id"],),
            )
            con.commit()

    nonces: dict[str, str] = {}

    def issue_token(request: httpx.Request) -> httpx.Response:
        code = parse_qs(request.content.decode())["code"][0]
        return httpx.Response(
            200,
            json={
                "id_token": _sign_id_token(
                    private_key,
                    kid="disabled-key",
                    subject="disabled-subject",
                    nonce=nonces[code],
                )
            },
        )

    respx.post(f"{issuer}/token").mock(side_effect=issue_token)

    with TestClient(app) as client:
        start = client.get("/auth/oidc/start")
        assert start.status_code == 200
        query = parse_qs(urlparse(start.json()["authorization_url"]).query)
        nonces["code-disabled"] = query["nonce"][0]
        callback = client.get(
            "/auth/oidc/callback",
            params={"code": "code-disabled", "state": query["state"][0]},
            headers={"x-oidc-state": start.json()["csrf"]},
        )

    assert callback.status_code == 403
    assert callback.json() == {
        "detail": "This SSO account is disabled",
        "code": "account_disabled",
    }


@respx.mock
def test_unlinked_sso_login_returns_identity_unlinked_code_when_auto_provision_off(
    oidc_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    issuer = settings.oidc_issuer
    monkeypatch.setattr(settings, "oidc_auto_provision", False)
    private_key, jwk = _make_rsa_jwk("unlinked-key")
    _mock_standard_provider(issuer, jwk)
    nonces: dict[str, str] = {}

    def issue_token(request: httpx.Request) -> httpx.Response:
        code = parse_qs(request.content.decode())["code"][0]
        return httpx.Response(
            200,
            json={
                "id_token": _sign_id_token(
                    private_key,
                    kid="unlinked-key",
                    subject="fresh-unlinked-subject",
                    nonce=nonces[code],
                )
            },
        )

    respx.post(f"{issuer}/token").mock(side_effect=issue_token)

    with TestClient(app) as client:
        start = client.get("/auth/oidc/start")
        query = parse_qs(urlparse(start.json()["authorization_url"]).query)
        nonces["code-unlinked"] = query["nonce"][0]
        callback = client.get(
            "/auth/oidc/callback",
            params={"code": "code-unlinked", "state": query["state"][0]},
            headers={"x-oidc-state": start.json()["csrf"]},
        )

    assert callback.status_code == 403
    assert callback.json() == {
        "detail": "This SSO identity is not linked to a Bookward account",
        "code": "identity_unlinked",
    }


@respx.mock
def test_oidc_start_and_callback_emit_machine_readable_error_codes(
    oidc_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    issuer = settings.oidc_issuer
    private_key, jwk = _make_rsa_jwk("typed-key")
    _mock_standard_provider(issuer, jwk)

    alice = profiles.create_account("alice", "alice-password-1234", role="admin")
    bob = profiles.create_account("bob", "bob-password-123456")
    profiles.link_oidc_identity(bob["id"], issuer, "bob-subject", "bob@example.test")
    alice_session, _ = profiles.create_session(alice["id"])
    alice_headers = {"x-bookward-session": alice_session}

    with TestClient(app) as client:
        # Unauthenticated link/enroll start -> session_required
        unauth_link = client.get("/auth/oidc/start?intent=link")
        assert unauth_link.status_code == 401
        assert unauth_link.json()["code"] == "session_required"

        unauth_enroll = client.get("/auth/oidc/start?intent=enroll")
        assert unauth_enroll.status_code == 401
        assert unauth_enroll.json()["code"] == "session_required"

        # Enroll without linked identity -> no_linked_identity
        no_identity = client.get("/auth/oidc/start?intent=enroll", headers=alice_headers)
        assert no_identity.status_code == 400
        assert no_identity.json()["code"] == "no_linked_identity"

        # Stale authentication on link start -> reauth_required
        stale_created_at = time.strftime(
            "%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(time.time() - 1800)
        )
        with profiles.auth_connect() as con:
            con.execute(
                "UPDATE auth_sessions SET created_at=? WHERE account_id=?",
                (stale_created_at, alice["id"]),
            )
            con.commit()
        stale_link = client.get("/auth/oidc/start?intent=link", headers=alice_headers)
        assert stale_link.status_code == 401
        assert stale_link.json()["code"] == "reauth_required"

        # Refresh Alice session and test conflict on link callback
        fresh_session, _ = profiles.create_session(alice["id"])
        fresh_headers = {"x-bookward-session": fresh_session}

        link_start = client.get("/auth/oidc/start?intent=link", headers=fresh_headers)
        assert link_start.status_code == 200
        link_query = parse_qs(urlparse(link_start.json()["authorization_url"]).query)

        issued_tokens: dict[str, dict[str, Any]] = {
            "conflict-code": {
                "subject": "bob-subject",
                "nonce": link_query["nonce"][0],
                "extra": {},
            }
        }

        def issue_token(request: httpx.Request) -> httpx.Response:
            code = parse_qs(request.content.decode())["code"][0]
            spec = issued_tokens[code]
            return httpx.Response(
                200,
                json={
                    "id_token": _sign_id_token(
                        private_key,
                        kid="typed-key",
                        subject=spec["subject"],
                        nonce=spec["nonce"],
                        extra_claims=spec["extra"],
                    )
                },
            )

        respx.post(f"{issuer}/token").mock(side_effect=issue_token)

        conflict = client.get(
            "/auth/oidc/callback",
            params={"code": "conflict-code", "state": link_query["state"][0]},
            headers={**fresh_headers, "x-oidc-state": link_start.json()["csrf"]},
        )
        assert conflict.status_code == 409
        assert conflict.json()["code"] == "identity_conflict"

        # Invalid state -> invalid_state
        bad_state = client.get(
            "/auth/oidc/callback",
            params={"code": "any", "state": "expired-or-unknown"},
            headers={**fresh_headers, "x-oidc-state": "csrf"},
        )
        assert bad_state.status_code == 400
        assert bad_state.json()["code"] == "invalid_state"

        # Link Alice's own identity so we can test enroll stale_auth_time and identity_mismatch
        profiles.link_oidc_identity(alice["id"], issuer, "alice-subject", "alice@example.test")

        enroll_stale = client.get("/auth/oidc/start?intent=enroll", headers=fresh_headers)
        enroll_stale_q = parse_qs(urlparse(enroll_stale.json()["authorization_url"]).query)
        issued_tokens["stale-auth-code"] = {
            "subject": "alice-subject",
            "nonce": enroll_stale_q["nonce"][0],
            "extra": {},  # missing auth_time
        }
        stale_cb = client.get(
            "/auth/oidc/callback",
            params={"code": "stale-auth-code", "state": enroll_stale_q["state"][0]},
            headers={**fresh_headers, "x-oidc-state": enroll_stale.json()["csrf"]},
        )
        assert stale_cb.status_code == 401
        assert stale_cb.json()["code"] == "stale_auth_time"

        enroll_mismatch = client.get("/auth/oidc/start?intent=enroll", headers=fresh_headers)
        enroll_mismatch_q = parse_qs(
            urlparse(enroll_mismatch.json()["authorization_url"]).query
        )
        issued_tokens["mismatch-code"] = {
            "subject": "bob-subject",
            "nonce": enroll_mismatch_q["nonce"][0],
            "extra": {"auth_time": int(time.time())},
        }
        mismatch_cb = client.get(
            "/auth/oidc/callback",
            params={"code": "mismatch-code", "state": enroll_mismatch_q["state"][0]},
            headers={**fresh_headers, "x-oidc-state": enroll_mismatch.json()["csrf"]},
        )
        assert mismatch_cb.status_code == 403
        assert mismatch_cb.json()["code"] == "identity_mismatch"

        # Pending transaction cap -> rate_limited
        monkeypatch.setattr(
            profiles,
            "create_oidc_transaction",
            lambda **_kwargs: (_ for _ in ()).throw(RuntimeError("cap reached")),
        )
        throttled = client.get("/auth/oidc/start?intent=link", headers=fresh_headers)
        assert throttled.status_code == 429
        assert throttled.json()["code"] == "rate_limited"

        # Configuration errors -> oidc_misconfigured / oidc_not_configured
        monkeypatch.setattr(settings, "oidc_issuer", "http://insecure.example")
        misconfigured = client.get("/auth/oidc/start")
        assert misconfigured.status_code == 500
        assert misconfigured.json()["code"] == "oidc_misconfigured"

        monkeypatch.setattr(settings, "oidc_issuer", "")
        unconfigured = client.get("/auth/oidc/start")
        assert unconfigured.status_code == 404
        assert unconfigured.json()["code"] == "oidc_not_configured"


@pytest.mark.parametrize("endpoint", ["discovery", "token", "jwks", "userinfo"])
@pytest.mark.parametrize(
    ("headers", "chunk", "chunk_count", "expected_max_chunks"),
    [
        (
            {"content-type": "text/html; charset=utf-8"},
            b"<html>error</html>",
            20,
            0,
        ),
        (
            {},
            b'{"issuer":"https://identity.example"}',
            10,
            0,
        ),
        (
            {"content-type": "application/json", "content-length": "5000"},
            b"x" * 500,
            10,
            0,
        ),
        (
            {"content-type": "application/json"},
            b"x" * 600,
            20,
            4,
        ),
    ],
)
@respx.mock
def test_oidc_client_enforces_streaming_byte_bounds_and_json_content_types(
    oidc_env: Path,
    monkeypatch: pytest.MonkeyPatch,
    endpoint: str,
    headers: dict[str, str],
    chunk: bytes,
    chunk_count: int,
    expected_max_chunks: int,
) -> None:
    issuer = settings.oidc_issuer
    monkeypatch.setattr(settings, "oidc_max_bytes", 2048)
    private_key, jwk = _make_rsa_jwk("bounds-key")
    stream = CountingAsyncStream(chunk, chunk_count)
    public_ip = "93.184.216.34"

    discovery_doc: dict[str, Any] = {
        "issuer": issuer,
        "authorization_endpoint": f"{issuer}/authorize",
        "token_endpoint": f"{issuer}/token",
        "jwks_uri": f"{issuer}/jwks",
    }
    if endpoint == "userinfo":
        discovery_doc["userinfo_endpoint"] = f"{issuer}/userinfo"
        monkeypatch.setattr(settings, "oidc_allowed_hosts", "")
        monkeypatch.setattr(
            socket,
            "getaddrinfo",
            lambda *_a, **_kw: [
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", (public_ip, 443))
            ],
        )

    if endpoint == "discovery":
        respx.get(f"{issuer}/.well-known/openid-configuration").mock(
            side_effect=lambda req: httpx.Response(
                200, headers=headers, stream=stream, request=req
            )
        )
    else:
        discovery_host = public_ip if endpoint == "userinfo" else issuer.removeprefix("https://")
        respx.get(f"https://{discovery_host}/.well-known/openid-configuration").mock(
            return_value=httpx.Response(200, json=discovery_doc)
        )

    if endpoint == "token":
        respx.post(f"{issuer}/token").mock(
            side_effect=lambda req: httpx.Response(
                200, headers=headers, stream=stream, request=req
            )
        )
    elif endpoint == "jwks":
        respx.post(f"{issuer}/token").mock(
            side_effect=lambda req: httpx.Response(
                200,
                json={
                    "id_token": _sign_id_token(
                        private_key,
                        kid="bounds-key",
                        nonce=nonces["bounds-code"],
                    )
                },
                request=req,
            )
        )
        respx.get(f"{issuer}/jwks").mock(
            side_effect=lambda req: httpx.Response(
                200, headers=headers, stream=stream, request=req
            )
        )
    elif endpoint == "userinfo":
        respx.post(f"https://{public_ip}/token").mock(
            side_effect=lambda req: httpx.Response(
                200,
                json={
                    "id_token": _sign_minimal_id_token(
                        private_key,
                        kid="bounds-key",
                        nonce=nonces["bounds-code"],
                    ),
                    "access_token": "tok-bounds",
                },
                request=req,
            )
        )
        respx.get(f"https://{public_ip}/jwks").mock(
            return_value=httpx.Response(200, json={"keys": [jwk]})
        )
        respx.get(f"https://{public_ip}/userinfo").mock(
            side_effect=lambda req: httpx.Response(
                200, headers=headers, stream=stream, request=req
            )
        )

    nonces: dict[str, str] = {}
    with TestClient(app) as client:
        if endpoint == "discovery":
            response = client.get("/auth/oidc/start")
        else:
            start = client.get("/auth/oidc/start")
            assert start.status_code == 200
            query = parse_qs(urlparse(start.json()["authorization_url"]).query)
            nonces["bounds-code"] = query["nonce"][0]
            response = client.get(
                "/auth/oidc/callback",
                params={"code": "bounds-code", "state": query["state"][0]},
                headers={"x-oidc-state": start.json()["csrf"]},
            )

    assert response.status_code == 502
    assert response.json()["code"] == "oidc_provider_error"
    assert stream.chunks_yielded <= expected_max_chunks
    assert stream.closed is True


def test_oidc_client_ignores_ambient_proxy_environment_variables(
    oidc_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # conftest.py blocks non-loopback sockets; if trust_env were True, httpx would
    # route https://identity.example through 198.51.100.99:8888 instead of respx or
    # expose proxy configuration on the client.
    monkeypatch.setenv("HTTPS_PROXY", "http://198.51.100.99:8888")
    monkeypatch.setenv("HTTP_PROXY", "http://198.51.100.99:8888")
    monkeypatch.setenv("ALL_PROXY", "http://198.51.100.99:8888")

    observed_trust_env: list[bool] = []
    original_async_client = httpx.AsyncClient

    def inspecting_client(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        observed_trust_env.append(bool(kwargs.get("trust_env", True)))
        return original_async_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", inspecting_client)

    issuer = settings.oidc_issuer
    with respx.mock:
        respx.get(f"{issuer}/.well-known/openid-configuration").mock(
            return_value=httpx.Response(
                200,
                json={
                    "issuer": issuer,
                    "authorization_endpoint": f"{issuer}/authorize",
                    "token_endpoint": f"{issuer}/token",
                    "jwks_uri": f"{issuer}/jwks",
                },
            )
        )
        client = OidcClient()
        _config, metadata = asyncio.run(client.get_discovery_metadata())

    assert metadata["token_endpoint"] == f"{issuer}/token"
    assert observed_trust_env == [False]


@respx.mock
def test_oidc_client_reuses_warm_discovery_and_jwks_caches_until_ttl(
    oidc_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    issuer = settings.oidc_issuer
    monkeypatch.setattr(settings, "oidc_auto_provision", True)
    monkeypatch.setattr(settings, "oidc_cache_ttl_seconds", 300.0)

    clock_now = [1000.0]
    custom_client = OidcClient(clock=lambda: clock_now[0])
    monkeypatch.setattr("afterword_engine.main.oidc_client", custom_client)

    private_key, jwk = _make_rsa_jwk("warm-key")
    discovery_route, jwks_route = _mock_standard_provider(issuer, jwk)
    nonces: dict[str, str] = {}

    def issue_token(request: httpx.Request) -> httpx.Response:
        code = parse_qs(request.content.decode())["code"][0]
        return httpx.Response(
            200,
            json={
                "id_token": _sign_id_token(
                    private_key,
                    kid="warm-key",
                    subject="warm-subject",
                    nonce=nonces[code],
                )
            },
        )

    token_route = respx.post(f"{issuer}/token").mock(side_effect=issue_token)

    with TestClient(app) as client:
        for index in range(3):
            code = f"warm-code-{index}"
            start = client.get("/auth/oidc/start")
            assert start.status_code == 200
            query = parse_qs(urlparse(start.json()["authorization_url"]).query)
            nonces[code] = query["nonce"][0]
            callback = client.get(
                "/auth/oidc/callback",
                params={"code": code, "state": query["state"][0]},
                headers={"x-oidc-state": start.json()["csrf"]},
            )
            assert callback.status_code == 200
            clock_now[0] += 30.0

        # Zero extra discovery or JWKS calls across 3 complete sign-ins within TTL
        assert discovery_route.call_count == 1
        assert jwks_route.call_count == 1
        assert token_route.call_count == 3

        # Advance past TTL -> next sign-in refreshes discovery and JWKS once
        clock_now[0] += 301.0
        start = client.get("/auth/oidc/start")
        query = parse_qs(urlparse(start.json()["authorization_url"]).query)
        nonces["post-ttl"] = query["nonce"][0]
        callback = client.get(
            "/auth/oidc/callback",
            params={"code": "post-ttl", "state": query["state"][0]},
            headers={"x-oidc-state": start.json()["csrf"]},
        )
        assert callback.status_code == 200
        assert discovery_route.call_count == 2
        assert jwks_route.call_count == 2
        assert token_route.call_count == 4


def test_oidc_client_coalesces_concurrent_discovery_and_throttles_jwks_kid_miss_refreshes(
    oidc_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    issuer = settings.oidc_issuer
    monkeypatch.setattr(settings, "oidc_cache_ttl_seconds", 300.0)
    monkeypatch.setattr(settings, "oidc_jwks_refresh_cooldown_seconds", 10.0)

    clock_now = [500.0]
    client = OidcClient(clock=lambda: clock_now[0])

    key_v1, jwk_v1 = _make_rsa_jwk("kid-v1")
    key_v2, jwk_v2 = _make_rsa_jwk("kid-v2")
    active_jwks: list[dict[str, str]] = [jwk_v1]
    discovery_calls = 0
    jwks_calls = 0

    async def discovery_handler(_request: httpx.Request) -> httpx.Response:
        nonlocal discovery_calls
        discovery_calls += 1
        await asyncio.sleep(0.02)
        return httpx.Response(
            200,
            json={
                "issuer": issuer,
                "authorization_endpoint": f"{issuer}/authorize",
                "token_endpoint": f"{issuer}/token",
                "jwks_uri": f"{issuer}/jwks",
            },
        )

    async def jwks_handler(_request: httpx.Request) -> httpx.Response:
        nonlocal jwks_calls
        jwks_calls += 1
        await asyncio.sleep(0.02)
        return httpx.Response(200, json={"keys": list(active_jwks)})

    def token_handler(request: httpx.Request) -> httpx.Response:
        code = parse_qs(request.content.decode())["code"][0]
        if code == "v1":
            signed = _sign_id_token(key_v1, kid="kid-v1", nonce="nonce-v1")
        elif code == "v2":
            signed = _sign_id_token(key_v2, kid="kid-v2", nonce="nonce-v2")
        else:
            signed = _sign_id_token(key_v2, kid=f"forged-{code}", nonce=f"nonce-{code}")
        return httpx.Response(200, json={"id_token": signed})

    async def scenario() -> None:
        with respx.mock:
            respx.get(f"{issuer}/.well-known/openid-configuration").mock(
                side_effect=discovery_handler
            )
            respx.get(f"{issuer}/jwks").mock(side_effect=jwks_handler)
            respx.post(f"{issuer}/token").mock(side_effect=token_handler)

            # 8 concurrent cold discovery calls coalesce into 1 upstream fetch
            results = await asyncio.gather(
                *(client.get_discovery_metadata() for _ in range(8))
            )
            assert len(results) == 8
            assert discovery_calls == 1

            # Initial login populates JWKS cache with kid-v1
            _iss, claims_v1 = await client.exchange_code_and_verify(
                code="v1",
                code_verifier="verifier",
                expected_nonce="nonce-v1",
                purpose="login",
            )
            assert claims_v1["sub"] == "subject-1"
            assert jwks_calls == 1

            # Provider rotates to kid-v2: 6 concurrent verifications with kid-v2
            # coalesce into 1 forced JWKS refresh and all succeed.
            active_jwks[:] = [jwk_v1, jwk_v2]
            rotated = await asyncio.gather(
                *(
                    client.exchange_code_and_verify(
                        code="v2",
                        code_verifier="verifier",
                        expected_nonce="nonce-v2",
                        purpose="login",
                    )
                    for _ in range(6)
                )
            )
            assert len(rotated) == 6
            assert jwks_calls == 2

            # Forged unknown kids within the 10s cooldown perform ZERO extra JWKS calls
            clock_now[0] += 3.0
            for attempt in range(4):
                with pytest.raises(CodedHTTPException) as exc_info:
                    await client.exchange_code_and_verify(
                        code=f"bad-{attempt}",
                        code_verifier="verifier",
                        expected_nonce=f"nonce-bad-{attempt}",
                        purpose="login",
                    )
                assert exc_info.value.status_code == 401
                assert exc_info.value.code == "oidc_verification_failed"
            assert jwks_calls == 2

            # Once cooldown elapses, a single refresh is allowed, then throttled again
            clock_now[0] += 11.0
            for attempt in range(3):
                with pytest.raises(CodedHTTPException):
                    await client.exchange_code_and_verify(
                        code=f"after-cooldown-{attempt}",
                        code_verifier="verifier",
                        expected_nonce=f"nonce-after-cooldown-{attempt}",
                        purpose="login",
                    )
            assert jwks_calls == 3

    asyncio.run(scenario())


@respx.mock
def test_oidc_cache_invalidates_when_auth_registry_file_identity_changes(
    oidc_env: Path,
) -> None:
    issuer = settings.oidc_issuer
    client = OidcClient()
    _key_a, jwk_a = _make_rsa_jwk("kid-before-restore")
    key_b, jwk_b = _make_rsa_jwk("kid-after-restore")
    current_jwk = [jwk_a]

    discovery_route = respx.get(f"{issuer}/.well-known/openid-configuration").mock(
        return_value=httpx.Response(
            200,
            json={
                "issuer": issuer,
                "authorization_endpoint": f"{issuer}/authorize",
                "token_endpoint": f"{issuer}/token",
                "jwks_uri": f"{issuer}/jwks",
            },
        )
    )
    jwks_route = respx.get(f"{issuer}/jwks").mock(
        side_effect=lambda _req: httpx.Response(200, json={"keys": list(current_jwk)})
    )
    respx.post(f"{issuer}/token").mock(
        side_effect=lambda _req: httpx.Response(
            200,
            json={
                "id_token": _sign_id_token(
                    key_b, kid="kid-after-restore", nonce="nonce-restored"
                )
            },
        )
    )

    # Seed an auth backup, warm discovery & JWKS caches on original auth.sqlite3
    profiles.create_account("admin", "admin-password-1234", role="admin")
    backup = backups.create_auth_backup()

    asyncio.run(client.get_discovery_metadata())
    asyncio.run(
        client._resolve_jwk(
            issuer=issuer, jwks_uri=f"{issuer}/jwks", kid="kid-before-restore"
        )
    )
    assert discovery_route.call_count == 1
    assert jwks_route.call_count == 1

    # Replace auth.sqlite3 via restore_auth_backup (new inode) and switch JWK
    current_jwk[:] = [jwk_b]
    backups.restore_auth_backup(backup["id"])

    _iss, claims = asyncio.run(
        client.exchange_code_and_verify(
            code="restored",
            code_verifier="verifier",
            expected_nonce="nonce-restored",
            purpose="login",
        )
    )
    assert claims["sub"] == "subject-1"
    assert discovery_route.call_count == 2
    assert jwks_route.call_count == 2


def test_valid_oidc_url_restricts_http_to_loopback_or_allowed_hosts() -> None:
    from afterword_engine.oidc import valid_oidc_url

    assert valid_oidc_url("https://sso.example/realms/books") is True
    assert valid_oidc_url("http://sso.example/realms/books", allow_local_http=True) is False
    assert valid_oidc_url("http://127.0.0.1:9000", allow_local_http=True) is True
    assert valid_oidc_url("http://[::1]:9000", allow_local_http=True) is True
    assert valid_oidc_url("http://127.0.0.1:9000", allow_local_http=False) is False
    assert (
        valid_oidc_url(
            "http://127.0.0.1:9000",
            allow_local_http=False,
            allowed_hosts={"127.0.0.1"},
        )
        is True
    )
    assert (
        valid_oidc_url(
            "http://keycloak:8080/realms/books",
            allow_local_http=False,
            allowed_hosts={"keycloak"},
        )
        is True
    )
    assert valid_oidc_url("http://10.0.0.5:8080", allow_local_http=True) is False


@respx.mock
def test_oidc_client_rejects_unallowlisted_private_discovery_token_and_jwks_with_502(
    oidc_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import socket

    public_ip = "93.184.216.34"
    dns_map = {
        "sso.example": public_ip,
        "host.docker.internal": "192.168.65.2",
        "127.0.0.1.nip.io": "127.0.0.1",
        "rebind-token.example": "127.0.0.1",
        "rebind-jwks.example": "10.0.0.8",
    }

    def fake_getaddrinfo(host: str, port: int, *_args: Any, **_kwargs: Any):
        normalized = str(host).lower().rstrip(".")
        if normalized in dns_map:
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (dns_map[normalized], port))]
        raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    monkeypatch.setattr(settings, "oidc_allowed_hosts", "")
    client = OidcClient()

    # 1. Unallowlisted private/loopback discovery URLs fail closed with HTTP 502.
    for blocked_issuer in (
        "https://127.0.0.1:9000",
        "https://10.0.0.5",
        "https://host.docker.internal",
        "https://127.0.0.1.nip.io",
    ):
        clear_oidc_cache()
        monkeypatch.setattr(settings, "oidc_issuer", blocked_issuer)
        private_probe = respx.route().mock(return_value=httpx.Response(200, json={}))
        with pytest.raises(CodedHTTPException) as exc_info:
            asyncio.run(client.get_discovery_metadata())
        assert exc_info.value.status_code == 502
        assert private_probe.call_count == 0
        respx.routes.clear()

    # 2. Discovery succeeds on public issuer, but private token_endpoint (literal or DNS-rebound) fails with 502.
    issuer = "https://sso.example"
    monkeypatch.setattr(settings, "oidc_issuer", issuer)
    private_key, jwk = _make_rsa_jwk("kid-guard")

    for bad_token_endpoint in ("https://10.0.0.5/token", "https://rebind-token.example/token"):
        clear_oidc_cache()
        respx.routes.clear()
        respx.get(f"https://{public_ip}/.well-known/openid-configuration").mock(
            return_value=httpx.Response(
                200,
                json={
                    "issuer": issuer,
                    "authorization_endpoint": f"{issuer}/authorize",
                    "token_endpoint": bad_token_endpoint,
                    "jwks_uri": f"{issuer}/jwks",
                },
            )
        )
        token_probe = respx.post(url__regex=r".*").mock(
            return_value=httpx.Response(200, json={"id_token": "unused"})
        )
        with pytest.raises(CodedHTTPException) as token_exc:
            asyncio.run(
                client.exchange_code_and_verify(
                    code="auth-code",
                    code_verifier="verifier",
                    expected_nonce="nonce-1",
                    purpose="login",
                )
            )
        assert token_exc.value.status_code == 502
        assert token_probe.call_count == 0

    # 3. Private jwks_uri (literal or DNS-rebound) fails with HTTP 502 without hitting private network.
    for bad_jwks_uri in ("https://169.254.169.254/jwks", "https://rebind-jwks.example/jwks"):
        clear_oidc_cache()
        respx.routes.clear()
        respx.get(f"https://{public_ip}/.well-known/openid-configuration").mock(
            return_value=httpx.Response(
                200,
                json={
                    "issuer": issuer,
                    "authorization_endpoint": f"{issuer}/authorize",
                    "token_endpoint": f"{issuer}/token",
                    "jwks_uri": bad_jwks_uri,
                },
            )
        )
        respx.post(f"https://{public_ip}/token").mock(
            return_value=httpx.Response(
                200,
                json={
                    "id_token": _sign_id_token(
                        private_key,
                        kid="kid-guard",
                        issuer=issuer,
                        nonce="nonce-1",
                    )
                },
            )
        )
        jwks_probe = respx.get(url__regex=r"https://(169\.254\.169\.254|10\.0\.0\.8)/.*").mock(
            return_value=httpx.Response(200, json={"keys": [jwk]})
        )
        with pytest.raises(CodedHTTPException) as jwks_exc:
            asyncio.run(
                client.exchange_code_and_verify(
                    code="auth-code",
                    code_verifier="verifier",
                    expected_nonce="nonce-1",
                    purpose="login",
                )
            )
        assert jwks_exc.value.status_code == 502
        assert jwks_probe.call_count == 0


@respx.mock
def test_oidc_client_pins_public_endpoints_off_loop_and_honors_oidc_allowed_hosts(
    oidc_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import socket
    import threading

    public_ip = "93.184.216.34"
    dns_threads: list[int] = []

    def offloop_getaddrinfo(host: str, port: int, *_args: Any, **_kwargs: Any):
        dns_threads.append(threading.get_ident())
        assert host == "sso.example"
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (public_ip, port))]

    monkeypatch.setattr(socket, "getaddrinfo", offloop_getaddrinfo)
    monkeypatch.setattr(settings, "oidc_allowed_hosts", "")
    issuer = "https://sso.example"
    monkeypatch.setattr(settings, "oidc_issuer", issuer)

    observed_client_kwargs: list[dict[str, Any]] = []
    real_async_client = httpx.AsyncClient

    def spy_client(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        observed_client_kwargs.append(dict(kwargs))
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", spy_client)

    private_key, jwk = _make_rsa_jwk("kid-pinned")
    disc_route = respx.get(f"https://{public_ip}/.well-known/openid-configuration").mock(
        return_value=httpx.Response(
            200,
            json={
                "issuer": issuer,
                "authorization_endpoint": f"{issuer}/authorize",
                "token_endpoint": f"{issuer}/token",
                "jwks_uri": f"{issuer}/jwks",
            },
        )
    )
    token_route = respx.post(f"https://{public_ip}/token").mock(
        return_value=httpx.Response(
            200,
            json={
                "id_token": _sign_id_token(
                    private_key,
                    kid="kid-pinned",
                    issuer=issuer,
                    nonce="nonce-pinned",
                )
            },
        )
    )
    jwks_route = respx.get(f"https://{public_ip}/jwks").mock(
        return_value=httpx.Response(200, json={"keys": [jwk]})
    )

    client = OidcClient()

    async def verify_pinned() -> tuple[int, dict[str, Any]]:
        loop_tid = threading.get_ident()
        _iss, claims = await client.exchange_code_and_verify(
            code="code-pinned",
            code_verifier="verifier",
            expected_nonce="nonce-pinned",
            purpose="login",
        )
        return loop_tid, claims

    loop_tid, claims = asyncio.run(verify_pinned())
    assert claims["sub"] == "subject-1"
    assert len(dns_threads) == 3
    assert all(tid != loop_tid for tid in dns_threads)
    for route in (disc_route, token_route, jwks_route):
        assert route.call_count == 1
        sent = route.calls[0].request
        assert sent.url.host == public_ip
        assert sent.headers["host"] == "sso.example"
        assert sent.extensions["sni_hostname"] == "sso.example"
    assert len(observed_client_kwargs) == 3
    for kwargs in observed_client_kwargs:
        assert kwargs.get("follow_redirects") is False
        assert kwargs.get("trust_env") is False

    # Allowlisted private SSO host preserves direct hostname connections without DNS resolution.
    clear_oidc_cache()
    respx.routes.clear()
    dns_threads.clear()
    private_issuer = "http://keycloak:8080/realms/books"
    monkeypatch.setattr(settings, "oidc_issuer", private_issuer)
    monkeypatch.setattr(settings, "oidc_allowed_hosts", "keycloak")

    allow_disc = respx.get(f"{private_issuer}/.well-known/openid-configuration").mock(
        return_value=httpx.Response(
            200,
            json={
                "issuer": private_issuer,
                "authorization_endpoint": f"{private_issuer}/protocol/openid-connect/auth",
                "token_endpoint": f"{private_issuer}/protocol/openid-connect/token",
                "jwks_uri": f"{private_issuer}/protocol/openid-connect/certs",
            },
        )
    )
    allow_token = respx.post(f"{private_issuer}/protocol/openid-connect/token").mock(
        return_value=httpx.Response(
            200,
            json={
                "id_token": _sign_id_token(
                    private_key,
                    kid="kid-pinned",
                    issuer=private_issuer,
                    nonce="nonce-allow",
                )
            },
        )
    )
    allow_jwks = respx.get(f"{private_issuer}/protocol/openid-connect/certs").mock(
        return_value=httpx.Response(200, json={"keys": [jwk]})
    )

    _iss2, claims2 = asyncio.run(
        client.exchange_code_and_verify(
            code="code-allow",
            code_verifier="verifier",
            expected_nonce="nonce-allow",
            purpose="login",
        )
    )
    assert claims2["sub"] == "subject-1"
    assert dns_threads == []
    assert allow_disc.call_count == 1
    assert allow_token.call_count == 1
    assert allow_jwks.call_count == 1
    assert allow_disc.calls[0].request.url.host == "keycloak"


def test_resolve_oidc_config_rejects_local_http_callback_when_issuer_uses_https(
    oidc_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "oidc_issuer", "  https://idp.example.com  ")
    monkeypatch.setattr(settings, "oidc_client_id", "  bookward-client  ")
    monkeypatch.setattr(settings, "oidc_client_secret", "  super-secret-value  ")
    monkeypatch.setattr(settings, "oidc_redirect_uri", "   ")
    monkeypatch.setattr(settings, "public_url", "  http://127.0.0.1:3000  ")

    with pytest.raises(CodedHTTPException) as exc_info:
        resolve_oidc_config()
    assert exc_info.value.status_code == 500
    assert exc_info.value.code == "oidc_misconfigured"
    assert exc_info.value.detail == "The SSO callback URL must use HTTPS"

    # Local loopback HTTP issuer continues to allow local HTTP callback for dev/tests
    monkeypatch.setattr(settings, "oidc_issuer", "http://127.0.0.1:9000")
    local_config = resolve_oidc_config()
    assert local_config.redirect_uri == "http://127.0.0.1:3000/auth/oidc/callback"
    assert local_config.allow_local_http is True


def test_resolve_oidc_config_allows_http_callbacks_for_allowlisted_http_issuer(
    oidc_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "oidc_issuer", "http://keycloak:8080/realms/main")
    monkeypatch.setattr(settings, "oidc_allowed_hosts", "keycloak")
    monkeypatch.setattr(settings, "oidc_redirect_uri", "")
    monkeypatch.setattr(settings, "public_url", "http://127.0.0.1:3000")

    # Allowlisted HTTP issuer accepts loopback HTTP callbacks without enabling allow_local_http.
    loopback_config = resolve_oidc_config()
    assert loopback_config.redirect_uri == "http://127.0.0.1:3000/auth/oidc/callback"
    assert loopback_config.allow_local_http is False

    # Allowlisted HTTP issuer rejects un-allowlisted non-loopback HTTP callbacks.
    monkeypatch.setattr(settings, "public_url", "http://bookward.internal:3000")
    with pytest.raises(CodedHTTPException) as exc_info:
        resolve_oidc_config()
    assert exc_info.value.status_code == 500
    assert exc_info.value.code == "oidc_misconfigured"
    assert exc_info.value.detail == "The SSO callback URL must use HTTPS"

    # Allowlisted HTTP issuer accepts allowlisted non-loopback HTTP callbacks without enabling allow_local_http.
    monkeypatch.setattr(settings, "oidc_allowed_hosts", "keycloak,bookward.internal")
    allowlisted_config = resolve_oidc_config()
    assert allowlisted_config.redirect_uri == "http://bookward.internal:3000/auth/oidc/callback"
    assert allowlisted_config.allow_local_http is False


def test_resolve_oidc_config_rejects_http_callbacks_for_https_issuer_with_allowed_hosts(
    oidc_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "oidc_issuer", "https://idp.example.com")
    monkeypatch.setattr(settings, "oidc_allowed_hosts", "keycloak,bookward.internal")
    monkeypatch.setattr(settings, "oidc_redirect_uri", "")

    for public_url in ("http://127.0.0.1:3000", "http://bookward.internal:3000"):
        monkeypatch.setattr(settings, "public_url", public_url)
        with pytest.raises(CodedHTTPException) as exc_info:
            resolve_oidc_config()
        assert exc_info.value.status_code == 500
        assert exc_info.value.code == "oidc_misconfigured"
        assert exc_info.value.detail == "The SSO callback URL must use HTTPS"


def test_auth_config_treats_whitespace_only_oidc_fields_as_disabled(
    oidc_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "oidc_issuer", "   ")
    monkeypatch.setattr(settings, "oidc_client_id", "bookward-client")
    monkeypatch.setattr(settings, "oidc_client_secret", "secret")

    with TestClient(app) as http_client:
        res = http_client.get("/auth/config")
    assert res.status_code == 200
    assert res.json()["oidc_enabled"] is False


@pytest.mark.parametrize(
    ("configured_issuer", "metadata_issuer", "token_issuer"),
    [
        (
            "https://identity.example/application/o/bookward",
            "https://identity.example/application/o/bookward/",
            "https://identity.example/application/o/bookward/",
        ),
        (
            "https://identity.example/application/o/bookward/",
            "https://identity.example/application/o/bookward",
            "https://identity.example/application/o/bookward",
        ),
    ],
)
@respx.mock
def test_discovery_and_token_validation_tolerate_trailing_issuer_slash(
    oidc_env: Path,
    monkeypatch: pytest.MonkeyPatch,
    configured_issuer: str,
    metadata_issuer: str,
    token_issuer: str,
) -> None:
    monkeypatch.setattr(settings, "oidc_issuer", configured_issuer)
    canonical = configured_issuer.rstrip("/")
    private_key, jwk = _make_rsa_jwk("kid-slash")

    respx.get(f"{canonical}/.well-known/openid-configuration").mock(
        return_value=httpx.Response(
            200,
            json={
                "issuer": metadata_issuer,
                "authorization_endpoint": f"{canonical}/authorize",
                "token_endpoint": f"{canonical}/token",
                "jwks_uri": f"{canonical}/jwks",
            },
        )
    )
    respx.get(f"{canonical}/jwks").mock(
        return_value=httpx.Response(200, json={"keys": [jwk]})
    )
    respx.post(f"{canonical}/token").mock(
        return_value=httpx.Response(
            200,
            json={
                "id_token": _sign_id_token(
                    private_key,
                    kid="kid-slash",
                    issuer=token_issuer,
                    nonce="nonce-slash",
                )
            },
        )
    )

    client = OidcClient()
    verified_issuer, claims = asyncio.run(
        client.exchange_code_and_verify(
            code="slash-code",
            code_verifier="verifier",
            expected_nonce="nonce-slash",
            purpose="login",
        )
    )
    assert verified_issuer == configured_issuer.strip()
    assert claims["sub"] == "subject-1"


@respx.mock
def test_oidc_coded_exceptions_emit_rate_limited_sanitized_warnings(
    oidc_env: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    fake_now = [1_000.0]
    monkeypatch.setattr(main, "_oidc_warn_clock", lambda: fake_now[0])
    secret_marker = "oidc-super-secret-do-not-log"
    monkeypatch.setattr(settings, "oidc_client_secret", secret_marker)
    monkeypatch.setattr(settings, "oidc_redirect_uri", "")
    monkeypatch.setattr(settings, "public_url", "http://127.0.0.1:3000")

    caplog.set_level(logging.WARNING, logger="afterword_engine.main")
    with TestClient(app) as http_client:
        first = http_client.get(
            "/auth/oidc/start?intent=login&code=secret-code&nonce=secret-nonce"
        )
        second = http_client.get(
            "/auth/oidc/start?intent=login&code=secret-code-2&nonce=secret-nonce-2"
        )
        assert first.status_code == 500
        assert first.json() == {
            "detail": "The SSO callback URL must use HTTPS",
            "code": "oidc_misconfigured",
        }
        assert second.status_code == 500

        warnings = [
            rec.getMessage()
            for rec in caplog.records
            if rec.name == "afterword_engine.main"
            and rec.levelno >= logging.WARNING
            and rec.getMessage().startswith("OIDC request failed")
        ]
        assert len(warnings) == 1
        assert "code=oidc_misconfigured" in warnings[0]
        assert "on /auth/oidc/start:" in warnings[0]
        assert "The SSO callback URL must use HTTPS" in warnings[0]

        # Advance past 60s cooldown -> logs suppressed count
        fake_now[0] += 61.0
        third = http_client.get("/auth/oidc/start?intent=login&token=secret-token")
        assert third.status_code == 500

        # Also verify oidc_provider_error and oidc_provider_unavailable log warnings
        monkeypatch.setattr(
            settings,
            "oidc_redirect_uri",
            "https://bookward.example/auth/oidc/callback",
        )
        clear_oidc_cache()
        respx.get("https://identity.example/.well-known/openid-configuration").mock(
            return_value=httpx.Response(200, json={"issuer": "https://wrong.example"})
        )
        provider_err = http_client.get("/auth/oidc/start?intent=login&state=secret-state")
        assert provider_err.status_code == 502
        assert provider_err.json()["code"] == "oidc_provider_error"

        clear_oidc_cache()
        respx.get("https://identity.example/.well-known/openid-configuration").mock(
            side_effect=httpx.ConnectError("connection refused")
        )
        unavail_err = http_client.get("/auth/oidc/start?intent=login&nonce=secret-nonce-3")
        assert unavail_err.status_code == 502
        assert unavail_err.json()["code"] == "oidc_provider_unavailable"

    oidc_warnings = [
        rec.getMessage()
        for rec in caplog.records
        if rec.name == "afterword_engine.main"
        and rec.levelno >= logging.WARNING
        and rec.getMessage().startswith("OIDC request failed")
    ]
    assert len(oidc_warnings) == 4
    assert "(1 similar OIDC failures suppressed)." in oidc_warnings[1]
    assert any("code=oidc_provider_error" in msg for msg in oidc_warnings)
    assert any("code=oidc_provider_unavailable" in msg for msg in oidc_warnings)
    combined = "\n".join(
        rec.getMessage()
        for rec in caplog.records
        if rec.name.startswith("afterword_engine")
    )
    for forbidden in (
        secret_marker,
        "secret-code",
        "secret-nonce",
        "secret-token",
        "secret-state",
        "?intent=",
    ):
        assert forbidden not in combined


@respx.mock
def test_oidc_userinfo_fetches_missing_claims_and_skips_when_id_token_complete_or_enroll(
    oidc_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    issuer = settings.oidc_issuer
    monkeypatch.setattr(settings, "oidc_allowed_hosts", "")
    public_ip = "93.184.216.34"
    monkeypatch.setattr(settings, "oidc_auto_provision", True)
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *_a, **_kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (public_ip, 443))],
    )
    private_key, jwk = _make_rsa_jwk("userinfo-key")

    respx.get(f"https://{public_ip}/.well-known/openid-configuration").mock(
        return_value=httpx.Response(
            200,
            json={
                "issuer": issuer,
                "authorization_endpoint": f"{issuer}/authorize",
                "token_endpoint": f"{issuer}/token",
                "jwks_uri": f"{issuer}/jwks",
                "userinfo_endpoint": f"{issuer}/userinfo",
            },
        )
    )
    respx.get(f"https://{public_ip}/jwks").mock(return_value=httpx.Response(200, json={"keys": [jwk]}))

    token_specs: dict[str, dict[str, Any]] = {}
    userinfo_payloads: dict[str, dict[str, Any]] = {}

    def issue_token(request: httpx.Request) -> httpx.Response:
        code = parse_qs(request.content.decode())["code"][0]
        spec = token_specs[code]
        return httpx.Response(200, json=spec)

    def serve_userinfo(request: httpx.Request) -> httpx.Response:
        bearer = request.headers.get("authorization", "")
        return httpx.Response(200, json=userinfo_payloads[bearer])

    respx.post(f"https://{public_ip}/token").mock(side_effect=issue_token)
    userinfo_route = respx.get(f"https://{public_ip}/userinfo").mock(side_effect=serve_userinfo)

    local_reader = profiles.create_account("local-reader", secrets.token_urlsafe(24))
    local_session, _ = profiles.create_session(local_reader["id"])
    local_headers = {"x-bookward-session": local_session}

    with TestClient(app) as client:
        # 1. Login with Authelia-style minimal id_token fetches UserInfo with pinned IP + Host + SNI.
        start_login = client.get("/auth/oidc/start")
        q_login = parse_qs(urlparse(start_login.json()["authorization_url"]).query)
        token_specs["authelia-login"] = {
            "id_token": _sign_minimal_id_token(
                private_key,
                kid="userinfo-key",
                subject="authelia-sub-1",
                nonce=q_login["nonce"][0],
            ),
            "access_token": "at-login-1",
        }
        userinfo_payloads["Bearer at-login-1"] = {
            "sub": "authelia-sub-1",
            "email": "authelia.reader@example.test",
            "preferred_username": "authelia_reader",
            "name": "Authelia Reader",
        }
        cb_login = client.get(
            "/auth/oidc/callback",
            params={"code": "authelia-login", "state": q_login["state"][0]},
            headers={"x-oidc-state": start_login.json()["csrf"]},
        )
        assert cb_login.status_code == 200
        assert cb_login.json()["account"]["display_name"] == "Authelia Reader"
        assert userinfo_route.call_count == 1
        sent = userinfo_route.calls[0].request
        assert sent.url.host == public_ip
        assert sent.headers["host"] == "identity.example"
        assert sent.headers["authorization"] == "Bearer at-login-1"
        assert sent.extensions["sni_hostname"] == "identity.example"
        methods = profiles.auth_methods(cb_login.json()["account"]["id"])
        assert methods["oidc_identities"][0]["email"] == "authelia.reader@example.test"

        # 2. Link with minimal id_token fetches UserInfo and stores email.
        start_link = client.get("/auth/oidc/start?intent=link", headers=local_headers)
        q_link = parse_qs(urlparse(start_link.json()["authorization_url"]).query)
        token_specs["authelia-link"] = {
            "id_token": _sign_minimal_id_token(
                private_key,
                kid="userinfo-key",
                subject="authelia-linked-sub",
                nonce=q_link["nonce"][0],
            ),
            "access_token": "at-link-1",
        }
        userinfo_payloads["Bearer at-link-1"] = {
            "sub": "authelia-linked-sub",
            "email": "linked@example.test",
            "preferred_username": "linked_user",
        }
        cb_link = client.get(
            "/auth/oidc/callback",
            params={"code": "authelia-link", "state": q_link["state"][0]},
            headers={**local_headers, "x-oidc-state": start_link.json()["csrf"]},
        )
        assert cb_link.status_code == 200
        assert userinfo_route.call_count == 2
        assert profiles.auth_methods(local_reader["id"])["oidc_identities"][0]["email"] == (
            "linked@example.test"
        )

        # 3. Complete id_token (email + name present) skips UserInfo (zero extra HTTP calls).
        start_full = client.get("/auth/oidc/start")
        q_full = parse_qs(urlparse(start_full.json()["authorization_url"]).query)
        token_specs["full-id-token"] = {
            "id_token": _sign_id_token(
                private_key,
                kid="userinfo-key",
                subject="full-sub",
                nonce=q_full["nonce"][0],
                email="complete@example.test",
                name="Complete Reader",
            ),
            "access_token": "at-unused",
        }
        cb_full = client.get(
            "/auth/oidc/callback",
            params={"code": "full-id-token", "state": q_full["state"][0]},
            headers={"x-oidc-state": start_full.json()["csrf"]},
        )
        assert cb_full.status_code == 200
        assert userinfo_route.call_count == 2

        # 4. intent=enroll with minimal id_token skips UserInfo even when access_token is present.
        start_enroll = client.get("/auth/oidc/start?intent=enroll", headers=local_headers)
        q_enroll = parse_qs(urlparse(start_enroll.json()["authorization_url"]).query)
        token_specs["enroll-minimal"] = {
            "id_token": _sign_minimal_id_token(
                private_key,
                kid="userinfo-key",
                subject="authelia-linked-sub",
                nonce=q_enroll["nonce"][0],
                extra_claims={"auth_time": int(time.time())},
            ),
            "access_token": "at-enroll-unused",
        }
        cb_enroll = client.get(
            "/auth/oidc/callback",
            params={"code": "enroll-minimal", "state": q_enroll["state"][0]},
            headers={**local_headers, "x-oidc-state": start_enroll.json()["csrf"]},
        )
        assert cb_enroll.status_code == 200
        assert cb_enroll.json()["enroll_verified"] is True
        assert userinfo_route.call_count == 2

        # 5. Missing access_token falls back cleanly to verified id_token claims.
        start_no_at = client.get("/auth/oidc/start")
        q_no_at = parse_qs(urlparse(start_no_at.json()["authorization_url"]).query)
        token_specs["no-access-token"] = {
            "id_token": _sign_minimal_id_token(
                private_key,
                kid="userinfo-key",
                subject="fallback-sub",
                nonce=q_no_at["nonce"][0],
            )
        }
        cb_no_at = client.get(
            "/auth/oidc/callback",
            params={"code": "no-access-token", "state": q_no_at["state"][0]},
            headers={"x-oidc-state": start_no_at.json()["csrf"]},
        )
        assert cb_no_at.status_code == 200
        assert cb_no_at.json()["account"]["display_name"] == "SSO user"
        assert userinfo_route.call_count == 2


@pytest.mark.parametrize(
    ("userinfo_body", "userinfo_status", "expected_status", "expected_code"),
    [
        ({"sub": "wrong-subject", "email": "attacker@example.test"}, 200, 401, "oidc_verification_failed"),
        ({"email": "missing-sub@example.test"}, 200, 401, "oidc_verification_failed"),
        ({"sub": "", "email": "blank-sub@example.test"}, 200, 401, "oidc_verification_failed"),
        (["not-an-object"], 200, 502, "oidc_provider_error"),
        ({"error": "invalid_token"}, 401, 401, "oidc_verification_failed"),
        ({"error": "insufficient_scope"}, 403, 401, "oidc_verification_failed"),
    ],
)
@respx.mock
def test_oidc_userinfo_rejects_missing_or_mismatched_sub_and_invalid_responses(
    oidc_env: Path,
    monkeypatch: pytest.MonkeyPatch,
    userinfo_body: Any,
    userinfo_status: int,
    expected_status: int,
    expected_code: str,
) -> None:
    issuer = settings.oidc_issuer
    monkeypatch.setattr(settings, "oidc_allowed_hosts", "")
    public_ip = "93.184.216.34"
    monkeypatch.setattr(settings, "oidc_auto_provision", True)
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *_a, **_kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (public_ip, 443))],
    )
    private_key, jwk = _make_rsa_jwk("sub-check-key")

    respx.get(f"https://{public_ip}/.well-known/openid-configuration").mock(
        return_value=httpx.Response(
            200,
            json={
                "issuer": issuer,
                "authorization_endpoint": f"{issuer}/authorize",
                "token_endpoint": f"{issuer}/token",
                "jwks_uri": f"{issuer}/jwks",
                "userinfo_endpoint": f"{issuer}/userinfo",
            },
        )
    )
    respx.get(f"https://{public_ip}/jwks").mock(return_value=httpx.Response(200, json={"keys": [jwk]}))
    nonces: dict[str, str] = {}
    respx.post(f"https://{public_ip}/token").mock(
        side_effect=lambda req: httpx.Response(
            200,
            json={
                "id_token": _sign_minimal_id_token(
                    private_key,
                    kid="sub-check-key",
                    subject="expected-subject",
                    nonce=nonces[parse_qs(req.content.decode())["code"][0]],
                ),
                "access_token": "at-sub-check",
            },
        )
    )
    respx.get(f"https://{public_ip}/userinfo").mock(
        return_value=httpx.Response(userinfo_status, json=userinfo_body)
    )

    with TestClient(app) as client:
        start = client.get("/auth/oidc/start")
        query = parse_qs(urlparse(start.json()["authorization_url"]).query)
        nonces["sub-code"] = query["nonce"][0]
        callback = client.get(
            "/auth/oidc/callback",
            params={"code": "sub-code", "state": query["state"][0]},
            headers={"x-oidc-state": start.json()["csrf"]},
        )

    assert callback.status_code == expected_status
    assert callback.json()["code"] == expected_code


@respx.mock
def test_oidc_userinfo_validates_discovery_url_and_pins_public_dns_against_rebinding(
    oidc_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    issuer = settings.oidc_issuer
    private_key, jwk = _make_rsa_jwk("dns-key")

    # 1. Unallowlisted HTTP userinfo_endpoint in discovery metadata is rejected for HTTPS issuer.
    respx.get(f"{issuer}/.well-known/openid-configuration").mock(
        return_value=httpx.Response(
            200,
            json={
                "issuer": issuer,
                "authorization_endpoint": f"{issuer}/authorize",
                "token_endpoint": f"{issuer}/token",
                "jwks_uri": f"{issuer}/jwks",
                "userinfo_endpoint": "http://unallowlisted.example/userinfo",
            },
        )
    )
    with TestClient(app) as client:
        insecure_start = client.get("/auth/oidc/start")
        assert insecure_start.status_code == 502
        assert insecure_start.json()["code"] == "oidc_provider_error"

    clear_oidc_cache()
    respx.get(f"{issuer}/.well-known/openid-configuration").mock(
        return_value=httpx.Response(
            200,
            json={
                "issuer": issuer,
                "authorization_endpoint": f"{issuer}/authorize",
                "token_endpoint": f"{issuer}/token",
                "jwks_uri": f"{issuer}/jwks",
                "userinfo_endpoint": "https://rebind.example:8443/userinfo",
            },
        )
    )
    respx.get(f"{issuer}/jwks").mock(return_value=httpx.Response(200, json={"keys": [jwk]}))
    nonces: dict[str, str] = {}
    respx.post(f"{issuer}/token").mock(
        side_effect=lambda req: httpx.Response(
            200,
            json={
                "id_token": _sign_minimal_id_token(
                    private_key,
                    kid="dns-key",
                    subject="dns-sub",
                    nonce=nonces[parse_qs(req.content.decode())["code"][0]],
                ),
                "access_token": "at-dns",
            },
        )
    )

    # 2. Private/loopback/metadata DNS answers fail closed before issuing any UserInfo request.
    private_userinfo = respx.get("https://127.0.0.1:8443/userinfo").mock(
        return_value=httpx.Response(200, json={"sub": "dns-sub"})
    )
    for blocked_ip in ("127.0.0.1", "10.0.0.8", "169.254.169.254"):
        monkeypatch.setattr(
            socket,
            "getaddrinfo",
            lambda *_a, _ip=blocked_ip, **_kw: [
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", (_ip, 8443))
            ],
        )
        with TestClient(app) as client:
            start = client.get("/auth/oidc/start")
            q = parse_qs(urlparse(start.json()["authorization_url"]).query)
            code = f"priv-{blocked_ip}"
            nonces[code] = q["nonce"][0]
            cb = client.get(
                "/auth/oidc/callback",
                params={"code": code, "state": q["state"][0]},
                headers={"x-oidc-state": start.json()["csrf"]},
            )
            assert cb.status_code == 502
            assert cb.json()["code"] == "oidc_provider_error"
    assert private_userinfo.call_count == 0

    # 3. Even if DNS flips to 127.0.0.1 after resolve_public_target, traffic stays pinned to PUBLIC_IP.
    public_ip = "93.184.216.34"
    resolve_calls = 0

    def flip_dns(*_args: Any, **_kwargs: Any):
        nonlocal resolve_calls
        resolve_calls += 1
        target_ip = public_ip if resolve_calls == 1 else "127.0.0.1"
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (target_ip, 8443))]

    monkeypatch.setattr(socket, "getaddrinfo", flip_dns)
    pinned_userinfo = respx.get(f"https://{public_ip}:8443/userinfo").mock(
        side_effect=httpx.ConnectTimeout(f"Timed out connecting to {public_ip}:8443")
    )
    with TestClient(app) as client:
        start = client.get("/auth/oidc/start")
        q = parse_qs(urlparse(start.json()["authorization_url"]).query)
        nonces["rebind-timeout"] = q["nonce"][0]
        cb = client.get(
            "/auth/oidc/callback",
            params={"code": "rebind-timeout", "state": q["state"][0]},
            headers={"x-oidc-state": start.json()["csrf"]},
        )
        assert cb.status_code == 502
        assert cb.json()["code"] == "oidc_provider_unavailable"
        assert public_ip not in cb.text
    assert pinned_userinfo.call_count == 1
    assert private_userinfo.call_count == 0
    pinned_req = pinned_userinfo.calls[0].request
    assert pinned_req.headers["host"] == "rebind.example:8443"
    assert pinned_req.extensions["sni_hostname"] == "rebind.example"

    # 4. IPv6 public DNS answers bracket the authority and preserve Host + SNI.
    ipv6_addr = "2606:4700:4700::1111"
    monkeypatch.setattr(settings, "oidc_auto_provision", True)
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *_a, **_kw: [
            (socket.AF_INET6, socket.SOCK_STREAM, 6, "", (ipv6_addr, 8443, 0, 0))
        ],
    )
    ipv6_userinfo = respx.get(f"https://[{ipv6_addr}]:8443/userinfo").mock(
        return_value=httpx.Response(
            200,
            json={"sub": "dns-sub", "email": "v6@example.test", "name": "IPv6 Reader"},
        )
    )
    with TestClient(app) as client:
        start = client.get("/auth/oidc/start")
        q = parse_qs(urlparse(start.json()["authorization_url"]).query)
        nonces["ipv6-ok"] = q["nonce"][0]
        cb = client.get(
            "/auth/oidc/callback",
            params={"code": "ipv6-ok", "state": q["state"][0]},
            headers={"x-oidc-state": start.json()["csrf"]},
        )
        assert cb.status_code == 200
        assert cb.json()["account"]["display_name"] == "IPv6 Reader"
    assert ipv6_userinfo.call_count == 1
    assert ipv6_userinfo.calls[0].request.headers["host"] == "rebind.example:8443"
    assert ipv6_userinfo.calls[0].request.extensions["sni_hostname"] == "rebind.example"

    # 5. Local HTTP issuer (allow_local_http=True) allows loopback HTTP userinfo_endpoint.
    local_issuer = "http://127.0.0.1:18080"
    monkeypatch.setattr(settings, "oidc_issuer", local_issuer)
    monkeypatch.setattr(settings, "oidc_allowed_hosts", "127.0.0.1")
    clear_oidc_cache()
    respx.get(f"{local_issuer}/.well-known/openid-configuration").mock(
        return_value=httpx.Response(
            200,
            json={
                "issuer": local_issuer,
                "authorization_endpoint": f"{local_issuer}/authorize",
                "token_endpoint": f"{local_issuer}/token",
                "jwks_uri": f"{local_issuer}/jwks",
                "userinfo_endpoint": f"{local_issuer}/userinfo",
            },
        )
    )
    respx.get(f"{local_issuer}/jwks").mock(
        return_value=httpx.Response(200, json={"keys": [jwk]})
    )
    respx.post(f"{local_issuer}/token").mock(
        side_effect=lambda req: httpx.Response(
            200,
            json={
                "id_token": _sign_minimal_id_token(
                    private_key,
                    kid="dns-key",
                    issuer=local_issuer,
                    subject="local-sub",
                    nonce=nonces[parse_qs(req.content.decode())["code"][0]],
                ),
                "access_token": "at-local",
            },
        )
    )
    local_userinfo = respx.get(f"{local_issuer}/userinfo").mock(
        return_value=httpx.Response(
            200,
            json={"sub": "local-sub", "email": "local@example.test", "name": "Local Dev Reader"},
        )
    )
    with TestClient(app) as client:
        start = client.get("/auth/oidc/start")
        q = parse_qs(urlparse(start.json()["authorization_url"]).query)
        nonces["local-ok"] = q["nonce"][0]
        cb = client.get(
            "/auth/oidc/callback",
            params={"code": "local-ok", "state": q["state"][0]},
            headers={"x-oidc-state": start.json()["csrf"]},
        )
        assert cb.status_code == 200
        assert cb.json()["account"]["display_name"] == "Local Dev Reader"
    assert local_userinfo.call_count == 1


@respx.mock
def test_oidc_allowlisted_non_loopback_http_userinfo_and_unallowlisted_rejection(
    oidc_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    private_key, jwk = _make_rsa_jwk("keycloak-key")
    private_issuer = "http://keycloak:8080/realms/main"
    monkeypatch.setattr(settings, "oidc_issuer", private_issuer)
    monkeypatch.setattr(settings, "oidc_allowed_hosts", "keycloak")
    monkeypatch.setattr(settings, "oidc_auto_provision", True)
    clear_oidc_cache()

    nonces: dict[str, str] = {}
    respx.get(f"{private_issuer}/.well-known/openid-configuration").mock(
        return_value=httpx.Response(
            200,
            json={
                "issuer": private_issuer,
                "authorization_endpoint": f"{private_issuer}/protocol/openid-connect/auth",
                "token_endpoint": f"{private_issuer}/protocol/openid-connect/token",
                "jwks_uri": f"{private_issuer}/protocol/openid-connect/certs",
                "userinfo_endpoint": f"{private_issuer}/protocol/openid-connect/userinfo",
            },
        )
    )
    respx.get(f"{private_issuer}/protocol/openid-connect/certs").mock(
        return_value=httpx.Response(200, json={"keys": [jwk]})
    )
    respx.post(f"{private_issuer}/protocol/openid-connect/token").mock(
        side_effect=lambda req: httpx.Response(
            200,
            json={
                "id_token": _sign_minimal_id_token(
                    private_key,
                    kid="keycloak-key",
                    issuer=private_issuer,
                    subject="keycloak-sub",
                    nonce=nonces[parse_qs(req.content.decode())["code"][0]],
                ),
                "access_token": "at-keycloak",
            },
        )
    )
    keycloak_userinfo = respx.get(
        f"{private_issuer}/protocol/openid-connect/userinfo"
    ).mock(
        return_value=httpx.Response(
            200,
            json={
                "sub": "keycloak-sub",
                "email": "reader@keycloak.internal",
                "name": "Keycloak Reader",
            },
        )
    )

    with TestClient(app) as client:
        start = client.get("/auth/oidc/start")
        assert start.status_code == 200
        q = parse_qs(urlparse(start.json()["authorization_url"]).query)
        nonces["keycloak-ok"] = q["nonce"][0]
        cb = client.get(
            "/auth/oidc/callback",
            params={"code": "keycloak-ok", "state": q["state"][0]},
            headers={"x-oidc-state": start.json()["csrf"]},
        )
        assert cb.status_code == 200
        assert cb.json()["account"]["display_name"] == "Keycloak Reader"
    assert keycloak_userinfo.call_count == 1

    # Unallowlisted HTTP userinfo_endpoint must still fail closed with 502 oidc_provider_error.
    clear_oidc_cache()
    respx.routes.clear()
    respx.get(f"{private_issuer}/.well-known/openid-configuration").mock(
        return_value=httpx.Response(
            200,
            json={
                "issuer": private_issuer,
                "authorization_endpoint": f"{private_issuer}/protocol/openid-connect/auth",
                "token_endpoint": f"{private_issuer}/protocol/openid-connect/token",
                "jwks_uri": f"{private_issuer}/protocol/openid-connect/certs",
                "userinfo_endpoint": "http://auth.example/userinfo",
            },
        )
    )
    with TestClient(app) as client:
        rejected = client.get("/auth/oidc/start")
        assert rejected.status_code == 502
        assert rejected.json()["code"] == "oidc_provider_error"


@respx.mock
@pytest.mark.parametrize(
    "local_issuer",
    [
        "http://localhost:18080",
        "http://127.0.0.1:18080",
        "http://[::1]:18080",
    ],
)
def test_oidc_loopback_http_issuer_succeeds_with_blank_allowed_hosts(
    oidc_env: Path,
    monkeypatch: pytest.MonkeyPatch,
    local_issuer: str,
) -> None:
    private_key, jwk = _make_rsa_jwk("loopback-key")
    monkeypatch.setattr(settings, "oidc_issuer", local_issuer)
    monkeypatch.setattr(settings, "oidc_allowed_hosts", "")
    monkeypatch.setattr(settings, "oidc_redirect_uri", f"{local_issuer}/callback")
    monkeypatch.setattr(settings, "oidc_auto_provision", True)
    clear_oidc_cache()

    nonces: dict[str, str] = {}
    respx.get(f"{local_issuer}/.well-known/openid-configuration").mock(
        return_value=httpx.Response(
            200,
            json={
                "issuer": local_issuer,
                "authorization_endpoint": f"{local_issuer}/authorize",
                "token_endpoint": f"{local_issuer}/token",
                "jwks_uri": f"{local_issuer}/jwks",
                "userinfo_endpoint": f"{local_issuer}/userinfo",
            },
        )
    )
    respx.get(f"{local_issuer}/jwks").mock(
        return_value=httpx.Response(200, json={"keys": [jwk]})
    )
    respx.post(f"{local_issuer}/token").mock(
        side_effect=lambda req: httpx.Response(
            200,
            json={
                "id_token": _sign_minimal_id_token(
                    private_key,
                    kid="loopback-key",
                    issuer=local_issuer,
                    subject="loopback-sub",
                    nonce=nonces[parse_qs(req.content.decode())["code"][0]],
                ),
                "access_token": "at-loopback",
            },
        )
    )
    userinfo_route = respx.get(f"{local_issuer}/userinfo").mock(
        return_value=httpx.Response(
            200,
            json={
                "sub": "loopback-sub",
                "email": "loopback@example.test",
                "name": "Loopback Reader",
            },
        )
    )

    with TestClient(app) as client:
        start = client.get("/auth/oidc/start")
        assert start.status_code == 200
        q = parse_qs(urlparse(start.json()["authorization_url"]).query)
        nonces["loopback-ok"] = q["nonce"][0]
        cb = client.get(
            "/auth/oidc/callback",
            params={"code": "loopback-ok", "state": q["state"][0]},
            headers={"x-oidc-state": start.json()["csrf"]},
        )
        assert cb.status_code == 200
        assert cb.json()["account"]["display_name"] == "Loopback Reader"
    assert userinfo_route.call_count == 1


@respx.mock
def test_oidc_callback_refreshes_placeholder_sso_claims_and_preserves_custom_names(
    oidc_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    issuer = settings.oidc_issuer
    monkeypatch.setattr(settings, "oidc_allowed_hosts", "")
    public_ip = "93.184.216.34"
    monkeypatch.setattr(settings, "oidc_auto_provision", True)
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *_a, **_kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (public_ip, 443))],
    )
    private_key, jwk = _make_rsa_jwk("refresh-key")

    respx.get(f"https://{public_ip}/.well-known/openid-configuration").mock(
        return_value=httpx.Response(
            200,
            json={
                "issuer": issuer,
                "authorization_endpoint": f"{issuer}/authorize",
                "token_endpoint": f"{issuer}/token",
                "jwks_uri": f"{issuer}/jwks",
                "userinfo_endpoint": f"{issuer}/userinfo",
            },
        )
    )
    respx.get(f"https://{public_ip}/jwks").mock(return_value=httpx.Response(200, json={"keys": [jwk]}))

    # Existing placeholder SSO account created before UserInfo support (blank email + 'SSO user')
    placeholder_acct = profiles.create_oidc_account(issuer, "placeholder-sub", "", "")
    assert placeholder_acct["display_name"] == "SSO user"
    issued_token = profiles.create_profile_api_token(
        placeholder_acct["profile_id"], "refresh-cache-check"
    )["token"]
    assert profiles.authenticate_api_token(issued_token) is not None
    assert profiles.has_cached_api_token(issued_token) is True

    # Existing blank display_name account/profile
    blank_acct = profiles.create_oidc_account(issuer, "blank-sub", "old@example.test", "Temp")
    with profiles.auth_connect() as con:
        con.execute("UPDATE accounts SET display_name='' WHERE id=?", (blank_acct["id"],))
        con.execute(
            "UPDATE profiles SET display_name='' WHERE id=?", (blank_acct["profile_id"],)
        )
        con.commit()

    # Existing account with a custom reader-chosen display name and blank linked email
    custom_acct = profiles.create_account(
        "bookworm", secrets.token_urlsafe(24), display_name="Custom Bookworm"
    )
    profiles.link_oidc_identity(custom_acct["id"], issuer, "custom-sub", "")
    # Backfill blank email on repeat link_oidc_identity call, then verify login email refresh keeps custom name
    profiles.link_oidc_identity(
        custom_acct["id"], issuer, "custom-sub", "initial-custom@example.test"
    )
    assert profiles.auth_methods(custom_acct["id"])["oidc_identities"][0]["email"] == (
        "initial-custom@example.test"
    )
    # Subsequent link_oidc_identity does not overwrite an already populated email
    profiles.link_oidc_identity(
        custom_acct["id"], issuer, "custom-sub", "ignored-relink@example.test"
    )
    assert profiles.auth_methods(custom_acct["id"])["oidc_identities"][0]["email"] == (
        "initial-custom@example.test"
    )

    nonces: dict[str, tuple[str, str]] = {}
    userinfo_by_token: dict[str, dict[str, Any]] = {}

    def issue_token(request: httpx.Request) -> httpx.Response:
        code = parse_qs(request.content.decode())["code"][0]
        sub, nonce = nonces[code]
        return httpx.Response(
            200,
            json={
                "id_token": _sign_minimal_id_token(
                    private_key, kid="refresh-key", subject=sub, nonce=nonce
                ),
                "access_token": f"at-{code}",
            },
        )

    respx.post(f"https://{public_ip}/token").mock(side_effect=issue_token)
    respx.get(f"https://{public_ip}/userinfo").mock(
        side_effect=lambda req: httpx.Response(
            200, json=userinfo_by_token[req.headers["authorization"]]
        )
    )

    with TestClient(app) as client:
        # 1. Placeholder 'SSO user' account refreshes display_name, profile display_name, email, and flushes cache
        s1 = client.get("/auth/oidc/start")
        q1 = parse_qs(urlparse(s1.json()["authorization_url"]).query)
        nonces["c-placeholder"] = ("placeholder-sub", q1["nonce"][0])
        userinfo_by_token["Bearer at-c-placeholder"] = {
            "sub": "placeholder-sub",
            "email": "claire@example.test",
            "name": "Claire Reader",
        }
        cb1 = client.get(
            "/auth/oidc/callback",
            params={"code": "c-placeholder", "state": q1["state"][0]},
            headers={"x-oidc-state": s1.json()["csrf"]},
        )
        assert cb1.status_code == 200
        assert cb1.json()["account"]["display_name"] == "Claire Reader"
        assert profiles.has_cached_api_token(issued_token) is False
        with profiles.auth_connect() as con:
            prof_row = con.execute(
                "SELECT display_name FROM profiles WHERE id=?",
                (placeholder_acct["profile_id"],),
            ).fetchone()
            id_row = con.execute(
                "SELECT email FROM oidc_identities WHERE issuer=? AND subject=?",
                (issuer, "placeholder-sub"),
            ).fetchone()
        assert prof_row["display_name"] == "Claire Reader"
        assert id_row["email"] == "claire@example.test"

        # 2. Blank display_name refreshes from preferred_username and updates changed email
        s2 = client.get("/auth/oidc/start")
        q2 = parse_qs(urlparse(s2.json()["authorization_url"]).query)
        nonces["c-blank"] = ("blank-sub", q2["nonce"][0])
        userinfo_by_token["Bearer at-c-blank"] = {
            "sub": "blank-sub",
            "email": "new@example.test",
            "preferred_username": "marcus_r",
        }
        cb2 = client.get(
            "/auth/oidc/callback",
            params={"code": "c-blank", "state": q2["state"][0]},
            headers={"x-oidc-state": s2.json()["csrf"]},
        )
        assert cb2.status_code == 200
        assert cb2.json()["account"]["display_name"] == "marcus_r"
        with profiles.auth_connect() as con:
            blank_prof = con.execute(
                "SELECT display_name FROM profiles WHERE id=?",
                (blank_acct["profile_id"],),
            ).fetchone()
            blank_id = con.execute(
                "SELECT email FROM oidc_identities WHERE issuer=? AND subject=?",
                (issuer, "blank-sub"),
            ).fetchone()
        assert blank_prof["display_name"] == "marcus_r"
        assert blank_id["email"] == "new@example.test"

        # 3. Custom display_name is preserved while oidc_identities.email refreshes
        s3 = client.get("/auth/oidc/start")
        q3 = parse_qs(urlparse(s3.json()["authorization_url"]).query)
        nonces["c-custom"] = ("custom-sub", q3["nonce"][0])
        userinfo_by_token["Bearer at-c-custom"] = {
            "sub": "custom-sub",
            "email": "updated-custom@example.test",
            "name": "IdP Override Attempt",
        }
        cb3 = client.get(
            "/auth/oidc/callback",
            params={"code": "c-custom", "state": q3["state"][0]},
            headers={"x-oidc-state": s3.json()["csrf"]},
        )
        assert cb3.status_code == 200
        assert cb3.json()["account"]["display_name"] == "Custom Bookworm"
        with profiles.auth_connect() as con:
            custom_prof = con.execute(
                "SELECT display_name FROM profiles WHERE id=?",
                (custom_acct["profile_id"],),
            ).fetchone()
            custom_id = con.execute(
                "SELECT email FROM oidc_identities WHERE issuer=? AND subject=?",
                (issuer, "custom-sub"),
            ).fetchone()
        assert custom_prof["display_name"] == "Custom Bookworm"
        assert custom_id["email"] == "updated-custom@example.test"


@respx.mock
def test_oidc_start_forwards_allowlisted_select_account_prompt_without_overriding_enroll(
    oidc_env: Path,
) -> None:
    issuer = settings.oidc_issuer
    _private_key, jwk = _make_rsa_jwk("prompt-key")
    _mock_standard_provider(issuer, jwk)

    reader = profiles.create_account("prompt-reader", secrets.token_urlsafe(24))
    profiles.link_oidc_identity(reader["id"], issuer, "prompt-sub", "prompt@example.test")
    session_tok, _ = profiles.create_session(reader["id"])
    auth_headers = {"x-bookward-session": session_tok}

    with TestClient(app) as client:
        default_start = client.get("/auth/oidc/start?intent=login")
        assert default_start.status_code == 200
        assert "prompt" not in parse_qs(urlparse(default_start.json()["authorization_url"]).query)

        select_start = client.get("/auth/oidc/start?intent=login&prompt=select_account")
        assert select_start.status_code == 200
        select_query = parse_qs(urlparse(select_start.json()["authorization_url"]).query)
        assert select_query["prompt"] == ["select_account"]

        disallowed_start = client.get("/auth/oidc/start?intent=login&prompt=none")
        assert disallowed_start.status_code == 200
        assert "prompt" not in parse_qs(
            urlparse(disallowed_start.json()["authorization_url"]).query
        )

        enroll_start = client.get(
            "/auth/oidc/start?intent=enroll&prompt=select_account",
            headers=auth_headers,
        )
        assert enroll_start.status_code == 200
        enroll_query = parse_qs(urlparse(enroll_start.json()["authorization_url"]).query)
        assert enroll_query["prompt"] == ["login"]
        assert enroll_query["max_age"] == ["600"]


def test_match_jwk_filters_signing_keys_and_supports_single_key_fallback() -> None:
    enc_key: dict[str, Any] = {"kty": "RSA", "kid": "shared", "use": "enc", "alg": "RS256"}
    sig_key: dict[str, Any] = {"kty": "RSA", "kid": "shared", "use": "sig", "alg": "RS256"}
    non_verify_ops: dict[str, Any] = {
        "kty": "RSA",
        "kid": "ops-kid",
        "key_ops": ["encrypt", "wrapKey"],
    }
    invalid_ops_type: dict[str, Any] = {
        "kty": "RSA",
        "kid": "ops-kid",
        "key_ops": "verify",
    }
    verify_ops: dict[str, Any] = {
        "kty": "RSA",
        "kid": "ops-kid",
        "key_ops": ["verify"],
    }
    es256_key: dict[str, Any] = {"kty": "EC", "kid": "alg-kid", "use": "sig", "alg": "ES256"}
    rs256_key: dict[str, Any] = {"kty": "RSA", "kid": "alg-kid", "use": "sig", "alg": "RS256"}
    minimal_key: dict[str, Any] = {"kty": "RSA", "kid": "minimal-kid"}

    # Skips use="enc" listed before use="sig" with the same kid.
    assert OidcClient._match_jwk((enc_key, sig_key), "shared", alg="RS256") == sig_key
    assert OidcClient._match_jwk((enc_key,), "shared", alg="RS256") is None

    # Excludes non-verify and non-list key_ops entries.
    assert (
        OidcClient._match_jwk((non_verify_ops, invalid_ops_type, verify_ops), "ops-kid")
        == verify_ops
    )
    assert OidcClient._match_jwk((non_verify_ops, invalid_ops_type), "ops-kid") is None

    # Excludes mismatched alg when both token alg and JWK alg are present.
    assert OidcClient._match_jwk((es256_key, rs256_key), "alg-kid", alg="RS256") == rs256_key
    assert OidcClient._match_jwk((es256_key,), "alg-kid", alg="RS256") is None
    assert OidcClient._match_jwk((es256_key,), "alg-kid", alg=None) == es256_key

    # Keys omitting use, key_ops, and alg stay eligible.
    assert OidcClient._match_jwk((minimal_key,), "minimal-kid", alg="RS256") == minimal_key

    # Single-key fallback when token omits kid: succeeds only with exactly one eligible signing key.
    assert OidcClient._match_jwk((enc_key, sig_key), None, alg="RS256") == sig_key
    assert OidcClient._match_jwk((minimal_key,), None, alg="RS256") == minimal_key
    assert OidcClient._match_jwk((enc_key,), None, alg="RS256") is None
    assert OidcClient._match_jwk((sig_key, minimal_key), None, alg="RS256") is None
    assert OidcClient._match_jwk((), None, alg="RS256") is None


@respx.mock
def test_oidc_exchange_filters_mixed_use_key_ops_and_alg_jwks(
    oidc_env: Path,
) -> None:
    issuer = settings.oidc_issuer
    client = OidcClient()
    _enc_private, enc_jwk = _make_rsa_jwk("shared-kid")
    enc_jwk["use"] = "enc"
    sig_private, sig_jwk = _make_rsa_jwk("shared-kid")

    _bad_ops_private, bad_ops_jwk = _make_rsa_jwk("ops-kid")
    bad_ops_jwk.pop("use")
    bad_ops_jwk["key_ops"] = ["encrypt"]
    ops_private, ops_jwk = _make_rsa_jwk("ops-kid")
    ops_jwk.pop("use")
    ops_jwk["key_ops"] = ["verify"]

    _wrong_alg_private, wrong_alg_jwk = _make_rsa_jwk("alg-kid")
    wrong_alg_jwk["alg"] = "ES256"
    alg_private, alg_jwk = _make_rsa_jwk("alg-kid")
    alg_jwk["alg"] = "RS256"

    active_jwks: list[dict[str, Any]] = [enc_jwk, sig_jwk]
    active_token = [
        _sign_id_token(sig_private, kid="shared-kid", nonce="nonce-shared")
    ]

    respx.get(f"{issuer}/.well-known/openid-configuration").mock(
        return_value=httpx.Response(
            200,
            json={
                "issuer": issuer,
                "authorization_endpoint": f"{issuer}/authorize",
                "token_endpoint": f"{issuer}/token",
                "jwks_uri": f"{issuer}/jwks",
            },
        )
    )
    respx.get(f"{issuer}/jwks").mock(
        side_effect=lambda _req: httpx.Response(200, json={"keys": list(active_jwks)})
    )
    respx.post(f"{issuer}/token").mock(
        side_effect=lambda _req: httpx.Response(200, json={"id_token": active_token[0]})
    )

    # 1. Mixed use="enc" before use="sig" with shared kid verifies using the signing key.
    _iss, claims = asyncio.run(
        client.exchange_code_and_verify(
            code="code-shared",
            code_verifier="verifier",
            expected_nonce="nonce-shared",
            purpose="login",
        )
    )
    assert claims["sub"] == "subject-1"

    # 2. Non-verify key_ops before verify key_ops selects the verify key.
    client.clear_cache()
    active_jwks[:] = [bad_ops_jwk, ops_jwk]
    active_token[0] = _sign_id_token(ops_private, kid="ops-kid", nonce="nonce-ops")
    _iss, claims = asyncio.run(
        client.exchange_code_and_verify(
            code="code-ops",
            code_verifier="verifier",
            expected_nonce="nonce-ops",
            purpose="login",
        )
    )
    assert claims["sub"] == "subject-1"

    # 3. Only non-verify key_ops key fails closed with HTTP 401.
    client.clear_cache()
    active_jwks[:] = [bad_ops_jwk]
    with pytest.raises(CodedHTTPException) as exc_info:
        asyncio.run(
            client.exchange_code_and_verify(
                code="code-ops-fail",
                code_verifier="verifier",
                expected_nonce="nonce-ops",
                purpose="login",
            )
        )
    assert exc_info.value.status_code == 401
    assert exc_info.value.code == "oidc_verification_failed"

    # 4. Mismatched JWK alg is skipped in favor of matching alg, and rejected when alone.
    client.clear_cache()
    active_jwks[:] = [wrong_alg_jwk, alg_jwk]
    active_token[0] = _sign_id_token(alg_private, kid="alg-kid", nonce="nonce-alg")
    _iss, claims = asyncio.run(
        client.exchange_code_and_verify(
            code="code-alg",
            code_verifier="verifier",
            expected_nonce="nonce-alg",
            purpose="login",
        )
    )
    assert claims["sub"] == "subject-1"

    client.clear_cache()
    active_jwks[:] = [wrong_alg_jwk]
    with pytest.raises(CodedHTTPException) as exc_info:
        asyncio.run(
            client.exchange_code_and_verify(
                code="code-alg-fail",
                code_verifier="verifier",
                expected_nonce="nonce-alg",
                purpose="login",
            )
        )
    assert exc_info.value.status_code == 401
    assert exc_info.value.code == "oidc_verification_failed"


@respx.mock
def test_oidc_exchange_single_signing_key_fallback_and_multi_key_rejection_without_kid(
    oidc_env: Path,
) -> None:
    issuer = settings.oidc_issuer
    client = OidcClient()
    sig_private, sig_jwk = _make_rsa_jwk("only-sig")
    _other_sig_private, other_sig_jwk = _make_rsa_jwk("second-sig")
    _enc_private, enc_jwk = _make_rsa_jwk("enc-only")
    enc_jwk["use"] = "enc"

    token_without_kid = _sign_id_token(sig_private, kid=None, nonce="nonce-no-kid")
    active_jwks: list[dict[str, Any]] = [sig_jwk]

    respx.get(f"{issuer}/.well-known/openid-configuration").mock(
        return_value=httpx.Response(
            200,
            json={
                "issuer": issuer,
                "authorization_endpoint": f"{issuer}/authorize",
                "token_endpoint": f"{issuer}/token",
                "jwks_uri": f"{issuer}/jwks",
            },
        )
    )
    respx.get(f"{issuer}/jwks").mock(
        side_effect=lambda _req: httpx.Response(200, json={"keys": list(active_jwks)})
    )
    respx.post(f"{issuer}/token").mock(
        return_value=httpx.Response(200, json={"id_token": token_without_kid})
    )

    # 1. Single-key JWKS succeeds when ID token omits kid.
    _iss, claims = asyncio.run(
        client.exchange_code_and_verify(
            code="code-single",
            code_verifier="verifier",
            expected_nonce="nonce-no-kid",
            purpose="login",
        )
    )
    assert claims["sub"] == "subject-1"

    # 2. One signing key + one encryption key leaves a single eligible signing key and succeeds.
    client.clear_cache()
    active_jwks[:] = [enc_jwk, sig_jwk]
    _iss, claims = asyncio.run(
        client.exchange_code_and_verify(
            code="code-single-with-enc",
            code_verifier="verifier",
            expected_nonce="nonce-no-kid",
            purpose="login",
        )
    )
    assert claims["sub"] == "subject-1"

    # 3. Multiple eligible signing keys fail closed with HTTP 401 when ID token omits kid.
    client.clear_cache()
    active_jwks[:] = [sig_jwk, other_sig_jwk]
    with pytest.raises(CodedHTTPException) as exc_info:
        asyncio.run(
            client.exchange_code_and_verify(
                code="code-multi-fail",
                code_verifier="verifier",
                expected_nonce="nonce-no-kid",
                purpose="login",
            )
        )
    assert exc_info.value.status_code == 401
    assert exc_info.value.code == "oidc_verification_failed"


def test_match_jwk_filters_by_key_type_for_token_alg() -> None:
    keys: tuple[dict[str, Any], ...] = (
        {"kty": "RSA"},
        {"kty": "EC", "kid": "ec"},
        {"kty": "OKP", "kid": "okp"},
    )

    for alg, expected in (("RS256", 0), ("PS256", 0), ("ES256", 1), ("EdDSA", 2)):
        assert OidcClient._match_jwk(keys, None, alg=alg) == keys[expected]


@respx.mock
def test_oidc_exchange_refetches_after_signature_failure_without_kid(
    oidc_env: Path,
) -> None:
    issuer = settings.oidc_issuer
    client = OidcClient()
    old_private, old_jwk = _make_rsa_jwk("old")
    new_private, new_jwk = _make_rsa_jwk("new")
    active_jwks: list[dict[str, Any]] = [old_jwk]
    active_token = [_sign_id_token(old_private, kid=None, nonce="nonce")]

    respx.get(f"{issuer}/.well-known/openid-configuration").mock(
        return_value=httpx.Response(
            200,
            json={
                "issuer": issuer,
                "authorization_endpoint": f"{issuer}/authorize",
                "token_endpoint": f"{issuer}/token",
                "jwks_uri": f"{issuer}/jwks",
            },
        )
    )
    jwks_route = respx.get(f"{issuer}/jwks").mock(
        side_effect=lambda _req: httpx.Response(200, json={"keys": list(active_jwks)})
    )
    respx.post(f"{issuer}/token").mock(
        side_effect=lambda _req: httpx.Response(200, json={"id_token": active_token[0]})
    )

    def sign_in(expected_nonce: str = "nonce") -> None:
        asyncio.run(
            client.exchange_code_and_verify(
                code="code",
                code_verifier="verifier",
                expected_nonce=expected_nonce,
                purpose="login",
            )
        )

    sign_in()
    # A non-signature failure keeps the cached keys.
    with pytest.raises(CodedHTTPException):
        sign_in("other-nonce")
    sign_in()
    assert jwks_route.call_count == 1

    active_jwks[:] = [new_jwk]
    active_token[0] = _sign_id_token(new_private, kid=None, nonce="nonce")
    with pytest.raises(CodedHTTPException) as exc_info:
        sign_in()
    assert exc_info.value.status_code == 401
    sign_in()
    assert jwks_route.call_count == 2
