"""Byte-bounded, registry-scoped OpenID Connect client with typed HTTP errors."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
import hmac
import ipaddress
import json
import logging
import os
import time
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse
import weakref

from fastapi import HTTPException
import httpx
import jwt

from . import profiles as identity_store
from .config import settings
from .http_bounds import (
    InvalidContentLengthError,
    ResponseBoundsError,
    ResponseTooLargeError,
    UnsupportedContentTypeError,
    stream_json_async,
)
from .security import redact_url, resolve_public_target, sanitize_pinned_error_message

LOGGER = logging.getLogger(__name__)

OIDC_JSON_CONTENT_TYPES: tuple[str, ...] = ("json",)
ALLOWED_ID_TOKEN_ALGORITHMS: tuple[str, ...] = ("RS256", "ES256", "PS256", "EdDSA")
DISCOVERY_TIMEOUT_SECONDS = 10.0
TOKEN_TIMEOUT_SECONDS = 15.0
JWKS_TIMEOUT_SECONDS = 15.0
USERINFO_TIMEOUT_SECONDS = 10.0

RegistryScope = tuple[str, int, int]
IssuerCacheKey = tuple[RegistryScope, str]


class CodedHTTPException(HTTPException):
    """HTTPException carrying a machine-readable reason code for web routes."""

    def __init__(
        self,
        status_code: int,
        detail: str,
        *,
        code: str,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(status_code=status_code, detail=detail, headers=headers)
        self.code = code


@dataclass(frozen=True)
class OidcConfig:
    issuer: str
    discovery_url: str
    redirect_uri: str
    allow_local_http: bool


@dataclass(frozen=True)
class _CachedDiscovery:
    metadata: dict[str, Any]
    expires_at: float


@dataclass
class _CachedJwks:
    jwks_uri: str
    keys: tuple[dict[str, Any], ...]
    expires_at: float
    last_forced_refresh_at: float | None = None


def valid_oidc_url(value: str, *, allow_local_http: bool = False) -> bool:
    if any(character.isspace() for character in value):
        return False
    try:
        parsed = urlparse(value)
        hostname = parsed.hostname
        parsed.port
    except ValueError:
        return False
    secure = parsed.scheme == "https" or (
        allow_local_http and parsed.scheme == "http" and hostname in {"localhost", "127.0.0.1"}
    )
    return bool(
        parsed.netloc
        and hostname
        and secure
        and parsed.username is None
        and parsed.password is None
        and "#" not in value
    )


def resolve_oidc_config() -> OidcConfig:
    if not (settings.oidc_issuer and settings.oidc_client_id and settings.oidc_client_secret):
        raise CodedHTTPException(
            404,
            "Single sign-on is not configured",
            code="oidc_not_configured",
        )
    issuer = settings.oidc_issuer
    if not valid_oidc_url(issuer, allow_local_http=True) or "?" in issuer:
        raise CodedHTTPException(
            500,
            "The configured SSO issuer must use HTTPS",
            code="oidc_misconfigured",
        )
    parsed_issuer = urlparse(issuer)
    allow_local_http = (
        parsed_issuer.scheme == "http"
        and parsed_issuer.hostname in {"localhost", "127.0.0.1"}
    )
    discovery_url = f"{issuer.rstrip('/')}/.well-known/openid-configuration"
    redirect_uri = (
        settings.oidc_redirect_uri or f"{settings.public_url.rstrip('/')}/auth/oidc/callback"
    )
    if not valid_oidc_url(redirect_uri, allow_local_http=True):
        raise CodedHTTPException(
            500,
            "The SSO callback URL must use HTTPS",
            code="oidc_misconfigured",
        )
    return OidcConfig(
        issuer=issuer,
        discovery_url=discovery_url,
        redirect_uri=redirect_uri,
        allow_local_http=allow_local_http,
    )


def build_authorization_url(
    authorization_endpoint: str,
    *,
    redirect_uri: str,
    state: str,
    nonce: str,
    code_challenge: str,
    intent: str,
    prompt: str | None = None,
) -> str:
    query_values: dict[str, str] = {
        "client_id": settings.oidc_client_id,
        "response_type": "code",
        "scope": "openid profile email",
        "redirect_uri": redirect_uri,
        "state": state,
        "nonce": nonce,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    }
    if intent == "enroll":
        query_values["prompt"] = "login"
        query_values["max_age"] = str(identity_store.ENROLLMENT_VERIFICATION_MINUTES * 60)
    elif prompt == "select_account":
        query_values["prompt"] = "select_account"
    parsed_endpoint = urlparse(authorization_endpoint)
    query = urlencode(
        {**dict(parse_qsl(parsed_endpoint.query, keep_blank_values=True)), **query_values}
    )
    return urlunparse(parsed_endpoint._replace(query=query))


def _validate_discovery_payload(
    metadata: Any,
    *,
    issuer: str,
    allow_local_http: bool,
) -> dict[str, Any]:
    if not isinstance(metadata, dict) or metadata.get("issuer") != issuer or not all(
        isinstance(metadata.get(field), str) and metadata[field]
        for field in ("authorization_endpoint", "token_endpoint", "jwks_uri")
    ):
        raise CodedHTTPException(
            502,
            "The SSO provider returned invalid discovery metadata",
            code="oidc_provider_error",
        )
    for field in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
        if not valid_oidc_url(metadata[field], allow_local_http=allow_local_http):
            raise CodedHTTPException(
                502,
                "The SSO provider returned an insecure endpoint",
                code="oidc_provider_error",
            )
    if "userinfo_endpoint" in metadata and metadata["userinfo_endpoint"] is not None:
        userinfo_endpoint = metadata["userinfo_endpoint"]
        if not isinstance(userinfo_endpoint, str) or not userinfo_endpoint:
            raise CodedHTTPException(
                502,
                "The SSO provider returned invalid discovery metadata",
                code="oidc_provider_error",
            )
        if not valid_oidc_url(userinfo_endpoint, allow_local_http=allow_local_http):
            raise CodedHTTPException(
                502,
                "The SSO provider returned an insecure endpoint",
                code="oidc_provider_error",
            )
    if "token_endpoint_auth_methods_supported" in metadata:
        auth_methods = metadata["token_endpoint_auth_methods_supported"]
        if not isinstance(auth_methods, list) or not all(
            isinstance(method, str) for method in auth_methods
        ):
            raise CodedHTTPException(
                502,
                "The SSO provider returned invalid token authentication metadata",
                code="oidc_provider_error",
            )
    return dict(metadata)


def _resolve_token_client_auth(
    metadata: dict[str, Any],
) -> tuple[tuple[str, str] | None, dict[str, str]]:
    auth_methods = metadata.get(
        "token_endpoint_auth_methods_supported",
        ["client_secret_basic"],
    )
    if not isinstance(auth_methods, list) or not all(
        isinstance(method, str) for method in auth_methods
    ):
        raise CodedHTTPException(
            502,
            "The SSO provider returned invalid token authentication metadata",
            code="oidc_provider_error",
        )
    if "client_secret_basic" in auth_methods:
        return (settings.oidc_client_id, settings.oidc_client_secret), {}
    if "client_secret_post" in auth_methods:
        return None, {
            "client_id": settings.oidc_client_id,
            "client_secret": settings.oidc_client_secret,
        }
    raise CodedHTTPException(
        502,
        "The SSO provider does not support a configured client authentication method",
        code="oidc_provider_error",
    )


def _validate_jwks_payload(payload: Any) -> tuple[dict[str, Any], ...]:
    if not isinstance(payload, dict):
        raise CodedHTTPException(
            502,
            "The SSO provider returned invalid signing keys",
            code="oidc_provider_error",
        )
    keys = payload.get("keys")
    if not isinstance(keys, list) or any(not isinstance(entry, dict) for entry in keys):
        raise CodedHTTPException(
            502,
            "The SSO provider returned invalid signing keys",
            code="oidc_provider_error",
        )
    return tuple(dict(entry) for entry in keys)


class OidcClient:
    """In-memory cached, byte-bounded OIDC client scoped to the auth registry file."""

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
    ) -> None:
        self._clock = clock
        self._wall_clock = wall_clock
        self._registry_identity: RegistryScope | None = None
        self._discovery_cache: dict[IssuerCacheKey, _CachedDiscovery] = {}
        self._jwks_cache: dict[IssuerCacheKey, _CachedJwks] = {}
        self._discovery_locks: weakref.WeakKeyDictionary[
            asyncio.AbstractEventLoop, dict[IssuerCacheKey, asyncio.Lock]
        ] = weakref.WeakKeyDictionary()
        self._jwks_locks: weakref.WeakKeyDictionary[
            asyncio.AbstractEventLoop, dict[IssuerCacheKey, asyncio.Lock]
        ] = weakref.WeakKeyDictionary()

    def clear_cache(self) -> None:
        self._discovery_cache.clear()
        self._jwks_cache.clear()
        self._registry_identity = None

    def _active_cache_key(self, issuer: str) -> IssuerCacheKey:
        identity = identity_store.registry_file_identity()
        scope: RegistryScope = (
            identity
            if identity is not None
            else (os.path.abspath(identity_store.auth_path()), -1, -1)
        )
        if self._registry_identity != scope:
            self._discovery_cache.clear()
            self._jwks_cache.clear()
            self._registry_identity = scope
        return (scope, issuer)

    @staticmethod
    def _loop_lock(
        store: weakref.WeakKeyDictionary[
            asyncio.AbstractEventLoop, dict[IssuerCacheKey, asyncio.Lock]
        ],
        key: IssuerCacheKey,
    ) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        per_loop = store.get(loop)
        if per_loop is None:
            per_loop = {}
            store[loop] = per_loop
        lock = per_loop.get(key)
        if lock is None:
            lock = asyncio.Lock()
            per_loop[key] = lock
        return lock

    @staticmethod
    def _max_bytes() -> int:
        if settings.oidc_max_bytes < 0:
            raise CodedHTTPException(
                500,
                "Invalid OIDC maximum response size configuration",
                code="oidc_misconfigured",
            )
        return settings.oidc_max_bytes

    async def _request_json(
        self,
        method: str,
        url: str,
        *,
        timeout_seconds: float,
        endpoint_kind: str,
        auth: tuple[str, str] | None = None,
        data: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
        pin_public_target: bool = False,
        allow_local_http: bool = False,
    ) -> Any:
        max_bytes = self._max_bytes()
        target_url: httpx.URL | str = url
        request_headers: dict[str, str] | None = dict(headers) if headers else None
        extensions: dict[str, Any] | None = None
        pinned_address = ""
        pinned_hostname = ""
        original_url: httpx.URL | None = None

        if pin_public_target:
            parsed = urlparse(url)
            is_local_http = (
                allow_local_http
                and parsed.scheme == "http"
                and parsed.hostname in {"localhost", "127.0.0.1"}
            )
            if not is_local_http:
                original_url = httpx.URL(url)
                try:
                    _, pinned_address, pinned_hostname = await asyncio.to_thread(
                        resolve_public_target,
                        str(original_url),
                        allow_http=False,
                    )
                except ValueError as exc:
                    if str(exc) in {
                        "Host could not be resolved",
                        "Host did not resolve to an address",
                    }:
                        raise CodedHTTPException(
                            502,
                            "The SSO provider could not be reached",
                            code="oidc_provider_unavailable",
                        ) from exc
                    raise CodedHTTPException(
                        502,
                        "The SSO provider returned an insecure endpoint",
                        code="oidc_provider_error",
                    ) from exc
                connect_host = (
                    f"[{pinned_address}]"
                    if ":" in pinned_address and not pinned_address.startswith("[")
                    else pinned_address
                )
                target_url = original_url.copy_with(host=connect_host)
                default_port = 443 if original_url.scheme == "https" else 80
                host_display = (
                    f"[{pinned_hostname}]" if ":" in pinned_hostname else pinned_hostname
                )
                host_header = (
                    host_display
                    if original_url.port in (None, default_port)
                    else f"{host_display}:{original_url.port}"
                )
                request_headers = {**(request_headers or {}), "Host": host_header}
                try:
                    ipaddress.ip_address(pinned_hostname)
                    is_ip_literal = True
                except ValueError:
                    is_ip_literal = False
                if original_url.scheme == "https" and not is_ip_literal:
                    extensions = {"sni_hostname": pinned_hostname}

        try:
            async with httpx.AsyncClient(
                timeout=timeout_seconds,
                follow_redirects=False,
                trust_env=False,
            ) as client:
                request_kwargs: dict[str, Any] = {}
                if data is not None:
                    request_kwargs["data"] = data
                if request_headers is not None:
                    request_kwargs["headers"] = request_headers
                if extensions is not None:
                    request_kwargs["extensions"] = extensions
                stream_kwargs: dict[str, Any] = {}
                if auth is not None:
                    stream_kwargs["auth"] = auth
                public_request: httpx.Request | None = None
                if original_url is not None:
                    public_request = client.build_request(
                        method, redact_url(str(original_url))
                    )
                    stream_kwargs["public_request"] = public_request
                try:
                    _response, payload = await stream_json_async(
                        client,
                        method,
                        target_url,
                        max_bytes=max_bytes,
                        allowed_content_types=OIDC_JSON_CONTENT_TYPES,
                        allow_missing_content_type=False,
                        content_type_error="The SSO provider returned an unsupported content type",
                        size_error="The SSO provider response exceeded the maximum allowed size",
                        **stream_kwargs,
                        **request_kwargs,
                    )
                    return payload
                except httpx.RequestError as exc:
                    if public_request is not None:
                        sanitized = sanitize_pinned_error_message(
                            exc,
                            address=pinned_address,
                            hostname=pinned_hostname,
                        )
                        try:
                            rewritten = type(exc)(sanitized, request=public_request)
                        except TypeError:
                            rewritten = httpx.RequestError(
                                sanitized, request=public_request
                            )
                        raise rewritten from None
                    raise
        except ResponseTooLargeError as exc:
            raise CodedHTTPException(
                502,
                "The SSO provider response exceeded the maximum allowed size",
                code="oidc_provider_error",
            ) from exc
        except UnsupportedContentTypeError as exc:
            raise CodedHTTPException(
                502,
                "The SSO provider returned an unsupported content type",
                code="oidc_provider_error",
            ) from exc
        except (InvalidContentLengthError, ResponseBoundsError) as exc:
            raise CodedHTTPException(
                502,
                "The SSO provider returned an invalid response header",
                code="oidc_provider_error",
            ) from exc
        except json.JSONDecodeError as exc:
            raise CodedHTTPException(
                502,
                f"The SSO provider returned malformed {endpoint_kind} JSON",
                code="oidc_provider_error",
            ) from exc
        except httpx.HTTPStatusError as exc:
            status_code = exc.response.status_code
            if status_code == 429:
                raise CodedHTTPException(
                    429,
                    "Too many SSO requests. Try again shortly.",
                    code="rate_limited",
                ) from exc
            if (endpoint_kind == "token" and status_code in {400, 401}) or (
                endpoint_kind == "userinfo" and status_code in {400, 401, 403}
            ):
                raise CodedHTTPException(
                    401,
                    "The SSO provider could not verify this sign-in",
                    code="oidc_verification_failed",
                ) from exc
            raise CodedHTTPException(
                502,
                "The SSO provider could not be reached",
                code="oidc_provider_unavailable",
            ) from exc
        except httpx.RequestError as exc:
            raise CodedHTTPException(
                502,
                "The SSO provider could not be reached",
                code="oidc_provider_unavailable",
            ) from exc

    async def get_discovery_metadata(self) -> tuple[OidcConfig, dict[str, Any]]:
        config = resolve_oidc_config()
        cache_key = self._active_cache_key(config.issuer)
        now = self._clock()
        cached = self._discovery_cache.get(cache_key)
        if cached is not None and now < cached.expires_at:
            return config, cached.metadata

        lock = self._loop_lock(self._discovery_locks, cache_key)
        async with lock:
            cache_key = self._active_cache_key(config.issuer)
            now = self._clock()
            cached = self._discovery_cache.get(cache_key)
            if cached is not None and now < cached.expires_at:
                return config, cached.metadata

            raw_metadata = await self._request_json(
                "GET",
                config.discovery_url,
                timeout_seconds=DISCOVERY_TIMEOUT_SECONDS,
                endpoint_kind="discovery",
            )
            validated = _validate_discovery_payload(
                raw_metadata,
                issuer=config.issuer,
                allow_local_http=config.allow_local_http,
            )
            ttl = float(settings.oidc_cache_ttl_seconds)
            if ttl > 0:
                self._discovery_cache[cache_key] = _CachedDiscovery(
                    metadata=validated,
                    expires_at=self._clock() + ttl,
                )
            return config, validated

    @staticmethod
    def _match_jwk(keys: tuple[dict[str, Any], ...], kid: str | None) -> dict[str, Any] | None:
        return next((entry for entry in keys if entry.get("kid") == kid), None)

    async def _resolve_jwk(
        self,
        *,
        issuer: str,
        jwks_uri: str,
        kid: str | None,
    ) -> dict[str, Any]:
        cache_key = self._active_cache_key(issuer)
        now = self._clock()
        entry = self._jwks_cache.get(cache_key)
        if entry is not None and entry.jwks_uri == jwks_uri and now < entry.expires_at:
            matched = self._match_jwk(entry.keys, kid)
            if matched is not None:
                return matched

        lock = self._loop_lock(self._jwks_locks, cache_key)
        async with lock:
            cache_key = self._active_cache_key(issuer)
            now = self._clock()
            entry = self._jwks_cache.get(cache_key)

            if entry is not None and entry.jwks_uri == jwks_uri and now < entry.expires_at:
                matched = self._match_jwk(entry.keys, kid)
                if matched is not None:
                    return matched

                cooldown = max(0.0, float(settings.oidc_jwks_refresh_cooldown_seconds))
                if (
                    entry.last_forced_refresh_at is not None
                    and (now - entry.last_forced_refresh_at) < cooldown
                ):
                    raise CodedHTTPException(
                        401,
                        "The SSO provider could not verify this sign-in",
                        code="oidc_verification_failed",
                    )

                # Record the refresh attempt timestamp before issuing the network call
                # so repeated unknown kids cannot amplify requests even during errors.
                entry.last_forced_refresh_at = now
                raw_jwks = await self._request_json(
                    "GET",
                    jwks_uri,
                    timeout_seconds=JWKS_TIMEOUT_SECONDS,
                    endpoint_kind="JWKS",
                )
                keys = _validate_jwks_payload(raw_jwks)
                refreshed_at = self._clock()
                ttl = float(settings.oidc_cache_ttl_seconds)
                if ttl > 0:
                    self._jwks_cache[cache_key] = _CachedJwks(
                        jwks_uri=jwks_uri,
                        keys=keys,
                        expires_at=refreshed_at + ttl,
                        last_forced_refresh_at=refreshed_at,
                    )
            else:
                raw_jwks = await self._request_json(
                    "GET",
                    jwks_uri,
                    timeout_seconds=JWKS_TIMEOUT_SECONDS,
                    endpoint_kind="JWKS",
                )
                keys = _validate_jwks_payload(raw_jwks)
                ttl = float(settings.oidc_cache_ttl_seconds)
                if ttl > 0:
                    self._jwks_cache[cache_key] = _CachedJwks(
                        jwks_uri=jwks_uri,
                        keys=keys,
                        expires_at=self._clock() + ttl,
                        last_forced_refresh_at=None,
                    )

            matched = self._match_jwk(keys, kid)
            if matched is None:
                raise CodedHTTPException(
                    401,
                    "The SSO provider could not verify this sign-in",
                    code="oidc_verification_failed",
                )
            return matched

    async def exchange_code_and_verify(
        self,
        *,
        code: str,
        code_verifier: str,
        expected_nonce: str,
        purpose: str,
    ) -> tuple[str, dict[str, Any]]:
        config, metadata = await self.get_discovery_metadata()
        token_auth, token_client_fields = _resolve_token_client_auth(metadata)

        tokens = await self._request_json(
            "POST",
            metadata["token_endpoint"],
            timeout_seconds=TOKEN_TIMEOUT_SECONDS,
            endpoint_kind="token",
            auth=token_auth,
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": config.redirect_uri,
                "code_verifier": code_verifier,
                **token_client_fields,
            },
        )
        if not isinstance(tokens, dict):
            raise CodedHTTPException(
                502,
                "The SSO provider returned an invalid token response",
                code="oidc_provider_error",
            )

        id_token = tokens.get("id_token", "")
        if not isinstance(id_token, str) or not id_token.strip():
            LOGGER.info("Rejected OIDC callback: missing id_token")
            raise CodedHTTPException(
                401,
                "The SSO provider could not verify this sign-in",
                code="oidc_verification_failed",
            )

        try:
            header = jwt.get_unverified_header(id_token)
        except Exception as exc:
            LOGGER.info("Rejected OIDC callback: %s", type(exc).__name__)
            raise CodedHTTPException(
                401,
                "The SSO provider could not verify this sign-in",
                code="oidc_verification_failed",
            ) from exc

        alg = header.get("alg")
        raw_kid = header.get("kid")
        if alg not in ALLOWED_ID_TOKEN_ALGORITHMS or (
            raw_kid is not None and (not isinstance(raw_kid, str) or len(raw_kid) > 256)
        ):
            LOGGER.info("Rejected OIDC callback: unsupported token header")
            raise CodedHTTPException(
                401,
                "The SSO provider could not verify this sign-in",
                code="oidc_verification_failed",
            )

        jwk = await self._resolve_jwk(
            issuer=config.issuer,
            jwks_uri=metadata["jwks_uri"],
            kid=raw_kid,
        )

        try:
            signing_key = jwt.PyJWK.from_dict(jwk).key
            claims = jwt.decode(
                id_token,
                signing_key,
                algorithms=list(ALLOWED_ID_TOKEN_ALGORITHMS),
                audience=settings.oidc_client_id,
                issuer=config.issuer,
                leeway=60,
                options={"require": ["exp", "iat", "iss", "sub", "aud", "nonce"]},
            )
            if not hmac.compare_digest(str(claims.get("nonce", "")), expected_nonce):
                raise ValueError("Invalid nonce")
            audience = claims.get("aud")
            authorized_party = claims.get("azp")
            if authorized_party is not None and authorized_party != settings.oidc_client_id:
                raise ValueError("Invalid authorized party")
            if (
                isinstance(audience, list)
                and len(audience) > 1
                and authorized_party != settings.oidc_client_id
            ):
                raise ValueError("Invalid authorized party")
            subject = claims.get("sub")
            if not isinstance(subject, str) or not subject or len(subject) > 255:
                raise ValueError("Invalid subject")
        except Exception as exc:
            LOGGER.info("Rejected OIDC callback: %s", type(exc).__name__)
            raise CodedHTTPException(
                401,
                "The SSO provider could not verify this sign-in",
                code="oidc_verification_failed",
            ) from exc

        if purpose == "enroll":
            auth_time = claims.get("auth_time")
            now_epoch = self._wall_clock()
            max_age_seconds = identity_store.ENROLLMENT_VERIFICATION_MINUTES * 60 + 60
            if (
                auth_time is None
                or isinstance(auth_time, bool)
                or not isinstance(auth_time, (int, float))
                or not (now_epoch - max_age_seconds <= auth_time <= now_epoch + 60)
            ):
                LOGGER.info("Rejected OIDC enroll callback: missing or stale auth_time")
                raise CodedHTTPException(
                    401,
                    "The SSO provider did not confirm a recent sign-in",
                    code="stale_auth_time",
                )

        if purpose in {"login", "link"}:
            claims = await self._enrich_claims_from_userinfo(
                config=config,
                metadata=metadata,
                tokens=tokens,
                claims=claims,
                subject=subject,
            )

        return config.issuer, claims

    async def _enrich_claims_from_userinfo(
        self,
        *,
        config: OidcConfig,
        metadata: dict[str, Any],
        tokens: dict[str, Any],
        claims: dict[str, Any],
        subject: str,
    ) -> dict[str, Any]:
        has_email = isinstance(claims.get("email"), str) and bool(claims["email"].strip())
        has_display_name = any(
            isinstance(claims.get(field), str) and bool(claims[field].strip())
            for field in ("name", "preferred_username")
        )
        if has_email and has_display_name:
            return claims

        userinfo_endpoint = metadata.get("userinfo_endpoint")
        if not isinstance(userinfo_endpoint, str) or not userinfo_endpoint:
            return claims

        raw_access_token = tokens.get("access_token")
        if raw_access_token is None:
            return claims
        if not isinstance(raw_access_token, str):
            raise CodedHTTPException(
                502,
                "The SSO provider returned an invalid token response",
                code="oidc_provider_error",
            )
        access_token = raw_access_token.strip()
        if not access_token:
            return claims
        if any(ord(character) < 32 or ord(character) == 127 for character in access_token):
            raise CodedHTTPException(
                502,
                "The SSO provider returned an invalid token response",
                code="oidc_provider_error",
            )

        userinfo = await self._request_json(
            "GET",
            userinfo_endpoint,
            timeout_seconds=USERINFO_TIMEOUT_SECONDS,
            endpoint_kind="userinfo",
            headers={"Authorization": f"Bearer {access_token}"},
            pin_public_target=True,
            allow_local_http=config.allow_local_http,
        )
        if not isinstance(userinfo, dict):
            raise CodedHTTPException(
                502,
                "The SSO provider returned an invalid userinfo response",
                code="oidc_provider_error",
            )

        userinfo_sub = userinfo.get("sub")
        if (
            not isinstance(userinfo_sub, str)
            or not userinfo_sub
            or not hmac.compare_digest(
                userinfo_sub.encode("utf-8"), subject.encode("utf-8")
            )
        ):
            LOGGER.info("Rejected OIDC callback: invalid userinfo subject")
            raise CodedHTTPException(
                401,
                "The SSO provider could not verify this sign-in",
                code="oidc_verification_failed",
            )

        merged = dict(claims)
        for field in ("email", "name", "preferred_username"):
            existing = merged.get(field)
            if isinstance(existing, str) and existing.strip():
                continue
            candidate = userinfo.get(field)
            if isinstance(candidate, str) and candidate.strip():
                merged[field] = candidate
        if "email_verified" not in merged and isinstance(
            userinfo.get("email_verified"), bool
        ):
            merged["email_verified"] = userinfo["email_verified"]
        return merged


oidc_client = OidcClient()


def clear_oidc_cache() -> None:
    oidc_client.clear_cache()
