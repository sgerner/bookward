"""Shared offline defaults, DB isolation, lightweight KDF fixtures, and socket guard for engine tests."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator
import inspect
import ipaddress
from pathlib import Path
import secrets
import socket
import sys
import threading
from typing import Any

import anyio
import anyio._core._sockets as anyio_sockets
from argon2 import PasswordHasher
import httpcore._backends.anyio as httpcore_anyio
import httpcore._backends.sync as httpcore_sync
import pytest

from afterword_engine import api_tokens, covers, google_books_access, profiles, quality
from afterword_engine.association_sources import google_books
from afterword_engine.config import settings

pytest_plugins = ("pytester",)

_ROOT_CONFTEST = sys.modules.get("conftest")
PRODUCTION_PASSWORD_HASHER = getattr(
    _ROOT_CONFTEST, "PRODUCTION_PASSWORD_HASHER", profiles.PASSWORD_HASHER
)
PRODUCTION_DUMMY_PASSWORD_HASH = getattr(
    _ROOT_CONFTEST, "PRODUCTION_DUMMY_PASSWORD_HASH", profiles.DUMMY_PASSWORD_HASH
)
PRODUCTION_TOKEN_HASH_ITERATIONS = getattr(
    _ROOT_CONFTEST, "PRODUCTION_TOKEN_HASH_ITERATIONS", api_tokens.TOKEN_HASH_ITERATIONS
)

FAST_PASSWORD_HASHER = PasswordHasher(time_cost=1, memory_cost=1024, parallelism=1)
FAST_DUMMY_PASSWORD_HASH = FAST_PASSWORD_HASHER.hash(secrets.token_urlsafe(32))
FAST_TOKEN_HASH_ITERATIONS = 1_000


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers",
        "production_kdf: run test with unpatched production Argon2id and PBKDF2 KDF parameters.",
    )


class ExternalSocketBlockedError(pytest.fail.Exception):
    """Raised immediately when a test attempts an unmocked external connection."""


def _is_loopback_host(host: str | bytes | None) -> bool:
    if host is None:
        return False
    if isinstance(host, bytes):
        try:
            text = host.decode("ascii")
        except UnicodeDecodeError:
            return False
    else:
        text = str(host)
    normalized = text.strip().lower().rstrip(".")
    if normalized.startswith("[") and normalized.endswith("]"):
        normalized = normalized[1:-1]
    if "%" in normalized:
        normalized = normalized.split("%", 1)[0]
    if not normalized:
        return False
    if normalized == "localhost":
        return True
    try:
        parsed = ipaddress.ip_address(normalized)
    except ValueError:
        return False
    if parsed.is_loopback:
        return True
    if isinstance(parsed, ipaddress.IPv6Address) and parsed.ipv4_mapped is not None:
        return parsed.ipv4_mapped.is_loopback
    return False


def _is_allowed_socket_address(family: int, address: Any) -> bool:
    if hasattr(socket, "AF_UNIX") and family == socket.AF_UNIX:
        return True
    if isinstance(address, tuple) and len(address) >= 1:
        return _is_loopback_host(address[0])
    return False


def _format_target(target: Any) -> str:
    if isinstance(target, tuple) and len(target) >= 2:
        return f"{target[0]}:{target[1]}"
    return repr(target)


@pytest.fixture(autouse=True)
def isolate_database_paths(tmp_path: Path) -> Iterator[None]:
    """Isolate SQLite and backup paths per test without altering Settings defaults."""
    with pytest.MonkeyPatch.context() as mp:
        mp.delenv("AFTERWORD_DB", raising=False)
        mp.delenv("AFTERWORD_BACKUP_DIR", raising=False)
        mp.setattr(settings, "db", str(tmp_path / "afterword.db"))
        mp.setattr(settings, "backup_dir", "")
        yield


@pytest.fixture(autouse=True)
def reset_google_books_pauses() -> Iterator[None]:
    google_books_access.reset_pauses()
    yield
    google_books_access.reset_pauses()


@pytest.fixture
def google_books_key(monkeypatch: pytest.MonkeyPatch) -> str:
    """Configure Google Books, which is never called without a key."""
    key = "test-google-books-key"
    resolve = google_books_access.effective_api_key

    def _effective(*args: Any, **kwargs: Any) -> tuple[str, str]:
        found, source = resolve(*args, **kwargs)
        return (found, source) if found else (key, "profile")

    monkeypatch.setattr(google_books_access, "effective_api_key", _effective)
    for function in (
        covers._lookup_google_books_record,
        covers._search_google_books_matches,
        covers.search_catalog_books,
        quality._google_books_match,
        quality.resolve_catalog_match,
    ):
        monkeypatch.setitem(function.__kwdefaults__, "google_books_api_key", key)
    monkeypatch.setattr(google_books.GoogleBooksClient.__init__, "__defaults__", (key,))
    monkeypatch.setattr(quality._audit_one, "__defaults__", (key, None))
    parameters = inspect.signature(covers.resolve_book_metadata).parameters.values()
    monkeypatch.setattr(
        covers.resolve_book_metadata,
        "__defaults__",
        tuple(
            key if parameter.name == "google_books_api_key" else parameter.default
            for parameter in parameters
            if parameter.kind is parameter.POSITIONAL_OR_KEYWORD
            and parameter.default is not parameter.empty
        ),
    )
    return key


@pytest.fixture(autouse=True)
def disable_background_loops() -> Iterator[None]:
    """Keep TestClient startup synchronous and worker-free unless opted in."""
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(settings, "enable_background_loops", False)
        yield


@pytest.fixture(autouse=True)
def fast_kdf_defaults(request: pytest.FixtureRequest) -> Iterator[None]:
    """Use lightweight Argon2id and PBKDF2 work factors unless @pytest.mark.production_kdf is set."""
    profiles.invalidate_auth_caches(clear_all=True)
    try:
        with pytest.MonkeyPatch.context() as mp:
            if request.node.get_closest_marker("production_kdf") is not None:
                if profiles.PASSWORD_HASHER is not PRODUCTION_PASSWORD_HASHER:
                    mp.setattr(profiles, "PASSWORD_HASHER", PRODUCTION_PASSWORD_HASHER)
                if profiles.DUMMY_PASSWORD_HASH != PRODUCTION_DUMMY_PASSWORD_HASH:
                    mp.setattr(
                        profiles, "DUMMY_PASSWORD_HASH", PRODUCTION_DUMMY_PASSWORD_HASH
                    )
                if api_tokens.TOKEN_HASH_ITERATIONS != PRODUCTION_TOKEN_HASH_ITERATIONS:
                    mp.setattr(
                        api_tokens, "TOKEN_HASH_ITERATIONS", PRODUCTION_TOKEN_HASH_ITERATIONS
                    )
            else:
                mp.setattr(profiles, "PASSWORD_HASHER", FAST_PASSWORD_HASHER)
                mp.setattr(profiles, "DUMMY_PASSWORD_HASH", FAST_DUMMY_PASSWORD_HASH)
                mp.setattr(
                    api_tokens, "TOKEN_HASH_ITERATIONS", FAST_TOKEN_HASH_ITERATIONS
                )
            yield
    finally:
        profiles.invalidate_auth_caches(clear_all=True)


@pytest.fixture
def restore_production_kdf(monkeypatch: pytest.MonkeyPatch) -> Callable[[], None]:
    """Restore production Argon2id and PBKDF2 parameters mid-test and flush cached token digests."""

    def _restore() -> None:
        monkeypatch.setattr(profiles, "PASSWORD_HASHER", PRODUCTION_PASSWORD_HASHER)
        monkeypatch.setattr(
            profiles, "DUMMY_PASSWORD_HASH", PRODUCTION_DUMMY_PASSWORD_HASH
        )
        monkeypatch.setattr(
            api_tokens, "TOKEN_HASH_ITERATIONS", PRODUCTION_TOKEN_HASH_ITERATIONS
        )
        profiles.invalidate_auth_caches(clear_all=True)

    return _restore


@pytest.fixture(autouse=True)
def no_real_rate_limit_wait() -> Iterator[None]:
    """Skip real Open Library sleeps unless a test installs its own fake clock."""

    async def advance_without_wait(delay: float) -> None:
        return None

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(covers, "_openlibrary_rate_sleep", advance_without_wait)
        yield


def install_non_loopback_socket_guard(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Patch socket/asyncio/anyio/httpcore connect entrypoints to reject non-loopback hosts."""
    main_thread = threading.current_thread()
    background_failures: list[str] = []

    def fail_external(target: Any) -> None:
        message = (
            f"Blocked unmocked non-loopback network connection to {_format_target(target)}. "
            "Mock outbound HTTP requests with respx/httpx.MockTransport or connect only to "
            "loopback (127.0.0.1, ::1, localhost)."
        )
        if threading.current_thread() is not main_thread:
            background_failures.append(message)
        raise ExternalSocketBlockedError(message, pytrace=True)

    original_connect = socket.socket.connect
    original_connect_ex = socket.socket.connect_ex
    original_sendto = socket.socket.sendto
    original_create_connection = socket.create_connection
    original_loop_create_connection = asyncio.BaseEventLoop.create_connection
    original_loop_sock_connect = asyncio.BaseEventLoop.sock_connect
    original_anyio_connect_tcp = anyio_sockets.connect_tcp
    original_httpcore_sync_connect = httpcore_sync.SyncBackend.connect_tcp
    original_httpcore_anyio_connect = httpcore_anyio.AnyIOBackend.connect_tcp

    def guarded_connect(self: socket.socket, address: Any) -> Any:
        if not _is_allowed_socket_address(self.family, address):
            fail_external(address)
        return original_connect(self, address)

    def guarded_connect_ex(self: socket.socket, address: Any) -> int:
        if not _is_allowed_socket_address(self.family, address):
            fail_external(address)
        return original_connect_ex(self, address)

    def guarded_sendto(self: socket.socket, data: Any, *args: Any) -> int:
        if args and not _is_allowed_socket_address(self.family, args[-1]):
            fail_external(args[-1])
        return original_sendto(self, data, *args)

    def guarded_create_connection(address: Any, *args: Any, **kwargs: Any) -> socket.socket:
        if not (isinstance(address, tuple) and len(address) >= 1 and _is_loopback_host(address[0])):
            fail_external(address)
        return original_create_connection(address, *args, **kwargs)

    async def guarded_loop_create_connection(
        self: asyncio.BaseEventLoop,
        protocol_factory: Any,
        host: Any = None,
        port: Any = None,
        *args: Any,
        **kwargs: Any,
    ) -> Any:
        if host is not None and not _is_loopback_host(host):
            fail_external((host, port))
        return await original_loop_create_connection(
            self, protocol_factory, host, port, *args, **kwargs
        )

    async def guarded_loop_sock_connect(
        self: asyncio.BaseEventLoop, sock: socket.socket, address: Any
    ) -> Any:
        if not _is_allowed_socket_address(sock.family, address):
            fail_external(address)
        return await original_loop_sock_connect(self, sock, address)

    async def guarded_anyio_connect_tcp(
        remote_host: Any, remote_port: int, *args: Any, **kwargs: Any
    ) -> Any:
        if not _is_loopback_host(remote_host):
            fail_external((remote_host, remote_port))
        return await original_anyio_connect_tcp(remote_host, remote_port, *args, **kwargs)

    def guarded_httpcore_sync_connect(
        self: Any, host: str, port: int, *args: Any, **kwargs: Any
    ) -> Any:
        if not _is_loopback_host(host):
            fail_external((host, port))
        return original_httpcore_sync_connect(self, host, port, *args, **kwargs)

    async def guarded_httpcore_anyio_connect(
        self: Any, host: str, port: int, *args: Any, **kwargs: Any
    ) -> Any:
        if not _is_loopback_host(host):
            fail_external((host, port))
        return await original_httpcore_anyio_connect(self, host, port, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", guarded_connect_ex)
    monkeypatch.setattr(socket.socket, "sendto", guarded_sendto)
    monkeypatch.setattr(socket, "create_connection", guarded_create_connection)
    monkeypatch.setattr(
        asyncio.BaseEventLoop, "create_connection", guarded_loop_create_connection
    )
    monkeypatch.setattr(asyncio.BaseEventLoop, "sock_connect", guarded_loop_sock_connect)
    monkeypatch.setattr(anyio_sockets, "connect_tcp", guarded_anyio_connect_tcp)
    monkeypatch.setattr(anyio, "connect_tcp", guarded_anyio_connect_tcp)
    monkeypatch.setattr(
        httpcore_sync.SyncBackend, "connect_tcp", guarded_httpcore_sync_connect
    )
    monkeypatch.setattr(
        httpcore_anyio.AnyIOBackend, "connect_tcp", guarded_httpcore_anyio_connect
    )

    return background_failures


@pytest.fixture(autouse=True)
def block_non_loopback_sockets() -> Iterator[None]:
    """Fail immediately on unmocked non-loopback TCP/UDP socket traffic."""
    with pytest.MonkeyPatch.context() as mp:
        background_failures = install_non_loopback_socket_guard(mp)
        yield

    if background_failures:
        raise ExternalSocketBlockedError(background_failures[0], pytrace=False)
