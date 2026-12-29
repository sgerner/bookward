"""Installation-wide identity, session, and API-token registry.

Recommendation data lives in a separate SQLite file per profile. This module
stores only login identity and the opaque mapping that selects that file.
"""

from collections import OrderedDict, defaultdict
from dataclasses import dataclass
import asyncio
import hashlib
import hmac
import ipaddress
import json
import logging
import math
import os
import re
import secrets
import sqlite3
import threading
import uuid
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Literal

from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.hmac import HMAC

from .api_tokens import (
    FEED_TOKEN_PREFIX,
    TOKEN_MAX_LENGTH,
    TOKEN_PREFIX,
    fallback_api_token_hashes,
    generate_api_token,
    generate_feed_token,
    hash_api_token,
    legacy_hash_api_token,
    token_prefix,
)
from .auth_retention import (
    AUTH_SESSION_RETENTION as AUTH_SESSION_RETENTION,
    LOGIN_ATTEMPT_RETENTION,
    LOGIN_ATTEMPTS_MAX_ROWS,
    REVOKED_API_TOKEN_RETENTION as REVOKED_API_TOKEN_RETENTION,
    cap_login_attempts,
    prune_expired_auth_transactions,
    prune_expired_lockout_notices,
    prune_expired_login_attempts,
)
from .auth_unlock import (
    LOCKOUT_NOTICE_PREFIX,
    clear_account_lockout_notices as _clear_account_lockout_notices,
    lockout_notice_key as _lockout_notice_key,
    normalize_ip as _normalize_ip,
    sanitize_log_field as _sanitize_log_field,
    unlock_account as unlock_account,
)
from .config import settings
from .file_permissions import chmod_private_file
from .password_hasher import (
    DUMMY_PASSWORD_HASH,
    PASSWORD_HASHER,
    PASSWORD_HASHER_CONCURRENCY,
    PASSWORD_HASHER_WAIT_SECONDS,
    DisconnectChecker,
    PasswordHasherBusyError as PasswordHasherBusyError,
    PasswordRequestAbortedError as PasswordRequestAbortedError,
    run_password_hasher,
)
from .secrets import auth_registry_key

LOGGER = logging.getLogger(__name__)
SESSION_IDLE_HOURS = 24
SESSION_RENEWAL_INTERVAL = timedelta(minutes=1)
SESSION_ABSOLUTE_DAYS = 7
SETUP_LINK_TTL = timedelta(hours=24)
SETUP_TOKEN_MAX_LENGTH = 256
SETUP_LINK_RATE_LIMIT_KEY = "oidc:setup_link"
ENROLLMENT_VERIFICATION_MINUTES = 10
LOGIN_FAILURE_LIMIT = 10
LOGIN_LOCKOUT_WINDOW = timedelta(minutes=15)
AUTH_SCHEMA_INITIALIZED_KEY = "schema_initialized"
AUTH_BUSY_TIMEOUT_MS = 5000
TOKEN_CACHE_MAX_ENTRIES = 1024
TOKEN_DERIVATION_CONCURRENCY = max(1, min(2, (os.cpu_count() or 2) // 2))
TOKEN_DERIVATION_WAIT_SECONDS = 5.0
ERASURE_PENDING_PREFIX = "erasure_pending:"
_DEFAULT_HASHER_CONCURRENCY = PASSWORD_HASHER_CONCURRENCY
_DEFAULT_HASHER_WAIT_SECONDS = PASSWORD_HASHER_WAIT_SECONDS
_cap_login_attempts = cap_login_attempts


async def _run_password_hasher(
    fn,
    *args,
    is_disconnected: DisconnectChecker | None = None,
):
    wait_override = (
        PASSWORD_HASHER_WAIT_SECONDS
        if PASSWORD_HASHER_WAIT_SECONDS != _DEFAULT_HASHER_WAIT_SECONDS
        else None
    )
    concurrency_override = (
        PASSWORD_HASHER_CONCURRENCY
        if PASSWORD_HASHER_CONCURRENCY != _DEFAULT_HASHER_CONCURRENCY
        else None
    )
    return await run_password_hasher(
        fn,
        *args,
        wait_seconds=wait_override,
        concurrency=concurrency_override,
        is_disconnected=is_disconnected,
    )


def format_lockout_message(retry_after_seconds: int) -> str:
    seconds = max(1, int(retry_after_seconds))
    if seconds >= 60:
        minutes = (seconds + 59) // 60
        unit = "minute" if minutes == 1 else "minutes"
        wait = f"{minutes} {unit}"
    else:
        unit = "second" if seconds == 1 else "seconds"
        wait = f"{seconds} {unit}"
    return f"Too many failed password attempts. Wait {wait} before trying again."


class LoginRateLimitError(PermissionError):
    """Raised when a username and client/session bucket has reached the failure limit."""

    def __init__(self, retry_after_seconds: int):
        self.retry_after_seconds = max(1, int(retry_after_seconds))
        super().__init__(format_lockout_message(self.retry_after_seconds))


class SetupTokenError(ValueError):
    """Raised when a password setup or reset link is invalid, expired, used, or revoked."""

    def __init__(self, code: Literal["invalid", "expired", "used", "revoked"], message: str):
        self.code = code
        self.status_code = 404 if code == "invalid" else 410
        super().__init__(message)

AUTH_SCHEMA = """
CREATE TABLE IF NOT EXISTS auth_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS llm_spend (month TEXT PRIMARY KEY, usd REAL NOT NULL);
CREATE TABLE IF NOT EXISTS profiles (
    id TEXT PRIMARY KEY,
    display_name TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','disabled')),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS accounts (
    id TEXT PRIMARY KEY,
    profile_id TEXT NOT NULL UNIQUE REFERENCES profiles(id) ON DELETE CASCADE,
    username TEXT NOT NULL,
    normalized_username TEXT NOT NULL UNIQUE,
    has_local_username INTEGER NOT NULL DEFAULT 1 CHECK(has_local_username IN (0,1)),
    display_name TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT 'user' CHECK(role IN ('admin','user')),
    password_hash TEXT,
    must_change_password INTEGER NOT NULL DEFAULT 0 CHECK(must_change_password IN (0,1)),
    status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','disabled')),
    auth_version INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS oidc_identities (
    id INTEGER PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    issuer TEXT NOT NULL,
    subject TEXT NOT NULL,
    email TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(issuer, subject)
);
CREATE TABLE IF NOT EXISTS auth_sessions (
    token_hash TEXT PRIMARY KEY,
    session_id TEXT,
    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    auth_version INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    idle_expires_at TEXT NOT NULL,
    absolute_expires_at TEXT NOT NULL,
    revoked_at TEXT,
    enrollment_verified_at TEXT,
    client_label TEXT NOT NULL DEFAULT 'Web browser',
    auth_method TEXT NOT NULL DEFAULT 'password',
    ip_prefix TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_auth_sessions_account ON auth_sessions(account_id, revoked_at);
CREATE TABLE IF NOT EXISTS auth_transactions (
    state_hash TEXT PRIMARY KEY,
    csrf_hash TEXT NOT NULL,
    nonce TEXT NOT NULL,
    code_verifier TEXT NOT NULL,
    purpose TEXT NOT NULL CHECK(purpose IN ('login','link','enroll')),
    account_id TEXT REFERENCES accounts(id) ON DELETE CASCADE,
    session_hash TEXT,
    expires_at TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS login_attempts (
    id INTEGER PRIMARY KEY,
    normalized_username TEXT NOT NULL,
    remote_address TEXT NOT NULL,
    session_bucket TEXT,
    succeeded INTEGER NOT NULL CHECK(succeeded IN (0,1)),
    attempted_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_login_attempts_lookup
    ON login_attempts(normalized_username, remote_address, attempted_at);
CREATE INDEX IF NOT EXISTS idx_login_attempts_attempted_at
    ON login_attempts(attempted_at);
CREATE TABLE IF NOT EXISTS api_tokens (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    token_prefix TEXT NOT NULL,
    token_hash TEXT NOT NULL UNIQUE,
    scope TEXT NOT NULL DEFAULT 'read_write' CHECK(scope IN ('read','read_write')),
    expires_at TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_used_at TEXT,
    revoked_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_profile_api_tokens
    ON api_tokens(profile_id, revoked_at, created_at DESC);
CREATE TABLE IF NOT EXISTS feed_tokens (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    token_prefix TEXT NOT NULL,
    token_hash TEXT NOT NULL UNIQUE,
    expires_at TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_used_at TEXT,
    revoked_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_profile_feed_tokens
    ON feed_tokens(profile_id, revoked_at, created_at DESC);
CREATE TABLE IF NOT EXISTS password_setup_tokens (
    token_hash TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    purpose TEXT NOT NULL CHECK(purpose IN ('invite','reset')),
    expires_at TEXT NOT NULL,
    used_at TEXT,
    revoked_at TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_password_setup_tokens_account
    ON password_setup_tokens(account_id, used_at, revoked_at, expires_at);
"""


def auth_path() -> Path:
    return Path(f"{settings.db}.auth.sqlite3")


def _restrict_auth_files(target: Path | None = None) -> None:
    path = target if target is not None else auth_path()
    for candidate in (
        path,
        Path(f"{path}-wal"),
        Path(f"{path}-shm"),
        Path(f"{path}-journal"),
    ):
        chmod_private_file(
            candidate,
            label=f"existing auth registry file {candidate}",
            logger=LOGGER,
            error_cls=PermissionError,
            symlink_error_message="Auth registry file cannot be a symlink",
            non_regular_error_message="Auth registry path must be a regular file",
            access_error_message="Auth registry file is not readable",
            ignore_missing_initial=True,
            ignore_missing_post=(candidate != path),
            require_private_mode=True,
            unsafe_mode_error_message=(
                "Auth registry file permissions must not grant group or other access"
            ),
        )


def _vacuum_auth_registry() -> None:
    path = auth_path()
    if not path.is_file():
        return
    con = sqlite3.connect(path, timeout=30, isolation_level=None)
    try:
        con.execute("PRAGMA busy_timeout=5000")
        con.execute("VACUUM")
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
    finally:
        con.close()
    _restrict_auth_files()


class _AuthConnection(sqlite3.Connection):
    """Close identity-registry connections deterministically on context exit."""

    def __exit__(self, exc_type, exc_value, traceback):
        try:
            return super().__exit__(exc_type, exc_value, traceback)
        finally:
            self.close()


def auth_connect(*, timeout: float = 10):
    path = auth_path()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    created = False
    if not path.exists():
        try:
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            os.close(descriptor)
            created = True
        except FileExistsError:
            pass
    busy_ms = max(1, int(AUTH_BUSY_TIMEOUT_MS))
    connect_timeout = timeout if AUTH_BUSY_TIMEOUT_MS == 5000 else max(0.001, busy_ms / 1000)
    con: _AuthConnection | None = None
    try:
        chmod_private_file(
            path,
            label=f"auth registry {path}" if created else f"existing auth registry {path}",
            logger=LOGGER,
            error_cls=PermissionError,
            symlink_error_message="Auth registry file cannot be a symlink",
            non_regular_error_message="Auth registry path must be a regular file",
            access_error_message="Auth registry file is not readable",
            require_private_mode=True,
            unsafe_mode_error_message=(
                "Auth registry file permissions must not grant group or other access"
            ),
        )
        con = sqlite3.connect(path, timeout=connect_timeout, factory=_AuthConnection)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys=ON")
        con.execute(f"PRAGMA busy_timeout={busy_ms}")
        return con
    except Exception:
        if con is not None:
            con.close()
        if created:
            try:
                path.unlink()
            except OSError:
                pass
        raise


@dataclass(frozen=True)
class _CachedTokenDigest:
    token_hash: str
    token_id: int
    profile_id: str
    account_id: str | None
    scope: str = "read_write"
    expires_at: str | None = None


_AUTH_CACHE_LOCK = threading.Lock()
_CACHE_REGISTRY_IDENTITY: tuple[str, int, int] | None = None
_VERIFIED_TOKEN_DIGESTS: OrderedDict[str, _CachedTokenDigest] = OrderedDict()
_VERIFIED_FEED_TOKEN_DIGESTS: OrderedDict[str, _CachedTokenDigest] = OrderedDict()


def _registry_file_identity(path: Path | None = None) -> tuple[str, int, int] | None:
    target = path if path is not None else auth_path()
    try:
        st = target.stat()
    except OSError:
        return None
    return (os.path.abspath(target), st.st_dev, st.st_ino)


def registry_file_identity(path: Path | None = None) -> tuple[str, int, int] | None:
    """Return the (abspath, st_dev, st_ino) identity of the active auth registry file."""
    return _registry_file_identity(path)


def _sync_cache_registry_identity_unlocked() -> None:
    global _CACHE_REGISTRY_IDENTITY
    identity = _registry_file_identity()
    if identity != _CACHE_REGISTRY_IDENTITY:
        _VERIFIED_TOKEN_DIGESTS.clear()
        _VERIFIED_FEED_TOKEN_DIGESTS.clear()
        _CACHE_REGISTRY_IDENTITY = identity


def is_valid_api_token_format(token: str | None) -> bool:
    return bool(
        token
        and len(token) <= TOKEN_MAX_LENGTH
        and token.startswith(TOKEN_PREFIX)
        and not any(character.isspace() for character in token)
    )


def is_valid_feed_token_format(token: str | None) -> bool:
    return bool(
        token
        and len(token) <= TOKEN_MAX_LENGTH
        and token.startswith(FEED_TOKEN_PREFIX)
        and not any(character.isspace() for character in token)
    )


def _token_cache_key(token: str) -> str:
    mac = HMAC(auth_registry_key(), hashes.SHA256())
    mac.update(token.encode("utf-8"))
    return mac.finalize().hex()


def has_cached_api_token(token: str | None) -> bool:
    """Return True if a token's HMAC key is currently in the verified digest cache."""
    if not is_valid_api_token_format(token):
        return False
    cache_key = _token_cache_key(token)
    with _AUTH_CACHE_LOCK:
        _sync_cache_registry_identity_unlocked()
        return cache_key in _VERIFIED_TOKEN_DIGESTS


def has_cached_feed_token(token: str | None) -> bool:
    """Return True if a feed token's HMAC key is currently in the verified digest cache."""
    if not is_valid_feed_token_format(token):
        return False
    cache_key = _token_cache_key(token)
    with _AUTH_CACHE_LOCK:
        _sync_cache_registry_identity_unlocked()
        return cache_key in _VERIFIED_FEED_TOKEN_DIGESTS


def _get_cached_token_digest(cache_key: str) -> _CachedTokenDigest | None:
    with _AUTH_CACHE_LOCK:
        _sync_cache_registry_identity_unlocked()
        entry = _VERIFIED_TOKEN_DIGESTS.get(cache_key)
        if entry is not None:
            _VERIFIED_TOKEN_DIGESTS.move_to_end(cache_key)
        return entry


def _store_cached_token_digest(cache_key: str, entry: _CachedTokenDigest) -> None:
    with _AUTH_CACHE_LOCK:
        _sync_cache_registry_identity_unlocked()
        _VERIFIED_TOKEN_DIGESTS[cache_key] = entry
        _VERIFIED_TOKEN_DIGESTS.move_to_end(cache_key)
        while len(_VERIFIED_TOKEN_DIGESTS) > TOKEN_CACHE_MAX_ENTRIES:
            _VERIFIED_TOKEN_DIGESTS.popitem(last=False)


def _get_cached_feed_token_digest(cache_key: str) -> _CachedTokenDigest | None:
    with _AUTH_CACHE_LOCK:
        _sync_cache_registry_identity_unlocked()
        entry = _VERIFIED_FEED_TOKEN_DIGESTS.get(cache_key)
        if entry is not None:
            _VERIFIED_FEED_TOKEN_DIGESTS.move_to_end(cache_key)
        return entry


def _store_cached_feed_token_digest(cache_key: str, entry: _CachedTokenDigest) -> None:
    with _AUTH_CACHE_LOCK:
        _sync_cache_registry_identity_unlocked()
        _VERIFIED_FEED_TOKEN_DIGESTS[cache_key] = entry
        _VERIFIED_FEED_TOKEN_DIGESTS.move_to_end(cache_key)
        while len(_VERIFIED_FEED_TOKEN_DIGESTS) > TOKEN_CACHE_MAX_ENTRIES:
            _VERIFIED_FEED_TOKEN_DIGESTS.popitem(last=False)


def invalidate_auth_caches(
    *,
    account_id: str | None = None,
    profile_id: str | None = None,
    token_id: int | None = None,
    feed_token_id: int | None = None,
    cache_key: str | None = None,
    clear_all: bool = False,
) -> None:
    """Immediately drop cached API and feed token digests matching the invalidated scope."""
    global _CACHE_REGISTRY_IDENTITY
    with _AUTH_CACHE_LOCK:
        if clear_all:
            _VERIFIED_TOKEN_DIGESTS.clear()
            _VERIFIED_FEED_TOKEN_DIGESTS.clear()
            _CACHE_REGISTRY_IDENTITY = _registry_file_identity()
            return
        if cache_key is not None:
            _VERIFIED_TOKEN_DIGESTS.pop(cache_key, None)
            _VERIFIED_FEED_TOKEN_DIGESTS.pop(cache_key, None)
        if token_id is not None or profile_id is not None or account_id is not None:
            stale_keys = [
                key
                for key, item in _VERIFIED_TOKEN_DIGESTS.items()
                if (token_id is not None and item.token_id == token_id)
                or (profile_id is not None and item.profile_id == profile_id)
                or (account_id is not None and item.account_id == account_id)
            ]
            for key in stale_keys:
                _VERIFIED_TOKEN_DIGESTS.pop(key, None)
        if feed_token_id is not None or profile_id is not None or account_id is not None:
            stale_feed_keys = [
                key
                for key, item in _VERIFIED_FEED_TOKEN_DIGESTS.items()
                if (feed_token_id is not None and item.token_id == feed_token_id)
                or (profile_id is not None and item.profile_id == profile_id)
                or (account_id is not None and item.account_id == account_id)
            ]
            for key in stale_feed_keys:
                _VERIFIED_FEED_TOKEN_DIGESTS.pop(key, None)


def utc_now() -> datetime:
    return datetime.now(UTC)


def iso(value: datetime) -> str:
    return value.isoformat(timespec="seconds")


RESERVED_USERNAME_PREFIX = "oidc:"


def normalize_username(value: str) -> str:
    return value.strip().casefold()


def oidc_surrogate_username(issuer: str, subject: str) -> str:
    return RESERVED_USERNAME_PREFIX + hashlib.sha256(f"{issuer}\0{subject}".encode()).hexdigest()[:40]


def has_local_username(username: str | None) -> bool:
    if not username:
        return False
    normalized = normalize_username(username)
    return bool(normalized) and not normalized.startswith(RESERVED_USERNAME_PREFIX)


def _row_has_local_username(row) -> bool:
    if "has_local_username" in row.keys():
        return bool(row["has_local_username"])
    return has_local_username(row["username"])


def is_enrollment_verified(value: str | None, *, now: datetime | None = None) -> bool:
    if not value:
        return False
    try:
        verified_at = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return False
    if verified_at.tzinfo is None:
        verified_at = verified_at.replace(tzinfo=UTC)
    reference = now or utc_now()
    age = reference - verified_at
    return timedelta(seconds=-60) <= age <= timedelta(minutes=ENROLLMENT_VERIFICATION_MINUTES)


DEFAULT_CLIENT_LABEL = "Web browser"
ALLOWED_AUTH_METHODS: frozenset[str] = frozenset({"password", "oidc"})
_EREADER_LABELS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bKobo\b", re.IGNORECASE), "Kobo e-reader"),
    (re.compile(r"\b(?:Kindle|Silk|KF[A-Z]{2,})\b", re.IGNORECASE), "Kindle"),
    (re.compile(r"\bPocketBook\b", re.IGNORECASE), "PocketBook e-reader"),
    (re.compile(r"\bTolino\b", re.IGNORECASE), "Tolino e-reader"),
    (re.compile(r"\b(?:BOOX|Onyx)\b", re.IGNORECASE), "Boox e-reader"),
    (re.compile(r"\b(?:Ebook|eReader)\b", re.IGNORECASE), "e-Reader"),
)
_BROWSER_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(?:Edg|EdgiOS|EdgA|Edge)/", re.IGNORECASE), "Edge"),
    (re.compile(r"\b(?:OPR|Opera)/", re.IGNORECASE), "Opera"),
    (re.compile(r"\bVivaldi/", re.IGNORECASE), "Vivaldi"),
    (re.compile(r"\bSamsungBrowser/", re.IGNORECASE), "Samsung Internet"),
    (re.compile(r"\b(?:Firefox|FxiOS)/", re.IGNORECASE), "Firefox"),
    (re.compile(r"\b(?:CriOS|Chrome|Chromium)/", re.IGNORECASE), "Chrome"),
    (re.compile(r"\bSafari/", re.IGNORECASE), "Safari"),
)
_PLATFORM_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(?:iPhone|iPod)\b", re.IGNORECASE), "iPhone"),
    (re.compile(r"\biPad\b", re.IGNORECASE), "iPad"),
    (re.compile(r"\bAndroid\b", re.IGNORECASE), "Android"),
    (re.compile(r"\bCrOS\b", re.IGNORECASE), "ChromeOS"),
    (re.compile(r"\b(?:Macintosh|Mac OS X)\b", re.IGNORECASE), "macOS"),
    (re.compile(r"\bWindows\b", re.IGNORECASE), "Windows"),
    (re.compile(r"\bLinux\b", re.IGNORECASE), "Linux"),
)
ALLOWED_CLIENT_LABELS: frozenset[str] = frozenset(
    {
        DEFAULT_CLIENT_LABEL,
        *(label for _, label in _EREADER_LABELS),
        *(browser for _, browser in _BROWSER_PATTERNS),
        *(f"Browser on {platform}" for _, platform in _PLATFORM_PATTERNS),
        *(
            f"{browser} on {platform}"
            for _, browser in _BROWSER_PATTERNS
            for _, platform in _PLATFORM_PATTERNS
        ),
    }
)
_CANONICAL_LABELS: dict[str, str] = {label: label for label in ALLOWED_CLIENT_LABELS}


def normalize_client_label(value: str | None) -> str:
    if not value:
        return DEFAULT_CLIENT_LABEL
    return _CANONICAL_LABELS.get(value.strip(), DEFAULT_CLIENT_LABEL)


def parse_client_label(user_agent: str | None) -> str:
    if not user_agent:
        return DEFAULT_CLIENT_LABEL
    direct = _CANONICAL_LABELS.get(user_agent.strip())
    if direct is not None:
        return direct
    bounded = user_agent[:512]
    for pattern, label in _EREADER_LABELS:
        if pattern.search(bounded):
            return label
    browser = ""
    for pattern, candidate in _BROWSER_PATTERNS:
        if pattern.search(bounded):
            browser = candidate
            break
    platform = ""
    for pattern, candidate in _PLATFORM_PATTERNS:
        if pattern.search(bounded):
            platform = candidate
            break
    if browser and platform:
        return _CANONICAL_LABELS[f"{browser} on {platform}"]
    if browser:
        return _CANONICAL_LABELS[browser]
    if platform:
        return _CANONICAL_LABELS[f"Browser on {platform}"]
    return DEFAULT_CLIENT_LABEL


def _backfill_session_ids(con) -> None:
    missing = con.execute(
        "SELECT rowid FROM auth_sessions WHERE session_id IS NULL OR session_id = ''"
    ).fetchall()
    for item in missing:
        con.execute(
            "UPDATE auth_sessions SET session_id=? WHERE rowid=?",
            (uuid.uuid4().hex, item["rowid"]),
        )


def _backfill_has_local_username(con) -> None:
    candidates = con.execute(
        "SELECT id,normalized_username,password_hash FROM accounts WHERE normalized_username LIKE 'oidc:%'"
    ).fetchall()
    for candidate in candidates:
        identities = con.execute(
            "SELECT issuer,subject FROM oidc_identities WHERE account_id=?",
            (candidate["id"],),
        ).fetchall()
        matches_surrogate = any(
            candidate["normalized_username"]
            == oidc_surrogate_username(identity["issuer"], identity["subject"])
            for identity in identities
        )
        if candidate["password_hash"] is None or matches_surrogate:
            con.execute(
                "UPDATE accounts SET has_local_username=0 WHERE id=?",
                (candidate["id"],),
            )


def validate_username(username: str) -> str:
    clean_username = username.strip()
    if not clean_username or len(clean_username) > 160 or any(ord(ch) < 32 or ord(ch) == 127 for ch in clean_username):
        raise ValueError("Enter a valid username.")
    if not has_local_username(clean_username):
        raise ValueError("Usernames cannot start with 'oidc:'.")
    return clean_username


def validate_display_name(display_name: str | None) -> str:
    clean_display = (display_name or "").strip()
    if len(clean_display) > 160:
        raise ValueError("Use 160 characters or fewer.")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in clean_display):
        raise ValueError("Enter a valid display name.")
    return clean_display


def _validate_password_length(password: str) -> None:
    if len(password) < 12 or len(password) > 1024:
        raise ValueError("Use a password between 12 and 1024 characters.")


def _hash_password_sync(password: str) -> str:
    return PASSWORD_HASHER.hash(password)


def validate_credentials(username: str, password: str) -> tuple[str, str]:
    clean_username = validate_username(username)
    _validate_password_length(password)
    return clean_username, _hash_password_sync(password)


def _migrate_auth_schema_connection(con: sqlite3.Connection) -> None:
    """Apply idempotent identity-registry schema, column, index, and row migrations."""
    restore_row_factory = isinstance(con, sqlite3.Connection)
    previous_row_factory = con.row_factory if restore_row_factory else None
    if restore_row_factory:
        con.row_factory = sqlite3.Row
    try:
        con.executescript(AUTH_SCHEMA)
        account_columns = {row[1] for row in con.execute("PRAGMA table_info(accounts)")}
        if "must_change_password" not in account_columns:
            con.execute(
                "ALTER TABLE accounts ADD COLUMN must_change_password INTEGER NOT NULL DEFAULT 0"
            )
        if "has_local_username" not in account_columns:
            con.execute(
                "ALTER TABLE accounts ADD COLUMN has_local_username INTEGER NOT NULL DEFAULT 1 "
                "CHECK(has_local_username IN (0,1))"
            )
        # Idempotent; runs every start so a crash between ALTER and backfill self-heals.
        _backfill_has_local_username(con)
        session_columns = {
            row[1] for row in con.execute("PRAGMA table_info(auth_sessions)")
        }
        if "enrollment_verified_at" not in session_columns:
            con.execute(
                "ALTER TABLE auth_sessions ADD COLUMN enrollment_verified_at TEXT"
            )
        if "session_id" not in session_columns:
            con.execute("ALTER TABLE auth_sessions ADD COLUMN session_id TEXT")
        if "client_label" not in session_columns:
            con.execute(
                "ALTER TABLE auth_sessions ADD COLUMN client_label TEXT NOT NULL DEFAULT 'Web browser'"
            )
        if "auth_method" not in session_columns:
            con.execute(
                "ALTER TABLE auth_sessions ADD COLUMN auth_method TEXT NOT NULL DEFAULT 'password'"
            )
            con.execute(
                "UPDATE auth_sessions SET auth_method='oidc' "
                "WHERE account_id IN (SELECT id FROM accounts WHERE password_hash IS NULL)"
            )
        if "ip_prefix" not in session_columns:
            con.execute(
                "ALTER TABLE auth_sessions ADD COLUMN ip_prefix TEXT NOT NULL DEFAULT ''"
            )
        # Idempotent; runs every start so a crash between ALTER and backfill self-heals.
        _backfill_session_ids(con)
        con.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_auth_sessions_session_id "
            "ON auth_sessions(session_id)"
        )
        attempt_columns = {
            row[1] for row in con.execute("PRAGMA table_info(login_attempts)")
        }
        if "session_bucket" not in attempt_columns:
            con.execute("ALTER TABLE login_attempts ADD COLUMN session_bucket TEXT")
        con.execute(
            "UPDATE login_attempts SET session_bucket=remote_address "
            "WHERE session_bucket IS NULL AND remote_address>='session:' AND remote_address<'session;'"
        )
        con.execute(
            "CREATE INDEX IF NOT EXISTS idx_login_attempts_session_lookup "
            "ON login_attempts(normalized_username, session_bucket, attempted_at)"
        )
        con.execute(
            "CREATE INDEX IF NOT EXISTS idx_login_attempts_attempted_at "
            "ON login_attempts(attempted_at)"
        )
        token_columns = {row[1] for row in con.execute("PRAGMA table_info(api_tokens)")}
        if "scope" not in token_columns:
            con.execute(
                "ALTER TABLE api_tokens ADD COLUMN scope TEXT NOT NULL DEFAULT 'read_write' "
                "CHECK(scope IN ('read','read_write'))"
            )
        if "expires_at" not in token_columns:
            con.execute("ALTER TABLE api_tokens ADD COLUMN expires_at TEXT")
        transaction_sql = con.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='auth_transactions'"
        ).fetchone()
        transaction_columns = {
            row[1] for row in con.execute("PRAGMA table_info(auth_transactions)")
        }
        if transaction_sql and (
            "'enroll'" not in (transaction_sql[0] or "")
            or "session_hash" not in transaction_columns
        ):
            session_expr = (
                "session_hash" if "session_hash" in transaction_columns else "NULL"
            )
            if con.in_transaction:
                con.commit()
            con.execute("BEGIN IMMEDIATE")
            try:
                con.execute("DROP TABLE IF EXISTS auth_transactions_legacy")
                con.execute(
                    "ALTER TABLE auth_transactions RENAME TO auth_transactions_legacy"
                )
                con.execute(
                    """
                    CREATE TABLE auth_transactions (
                        state_hash TEXT PRIMARY KEY,
                        csrf_hash TEXT NOT NULL,
                        nonce TEXT NOT NULL,
                        code_verifier TEXT NOT NULL,
                        purpose TEXT NOT NULL CHECK(purpose IN ('login','link','enroll')),
                        account_id TEXT REFERENCES accounts(id) ON DELETE CASCADE,
                        session_hash TEXT,
                        expires_at TEXT NOT NULL,
                        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                    )
                    """
                )
                con.execute(
                    f"""
                    INSERT INTO auth_transactions(
                        state_hash, csrf_hash, nonce, code_verifier, purpose, account_id, session_hash, expires_at, created_at
                    )
                    SELECT state_hash, csrf_hash, nonce, code_verifier, purpose, account_id, {session_expr}, expires_at, created_at
                    FROM auth_transactions_legacy
                    WHERE purpose IN ('login', 'link', 'enroll')
                      AND (account_id IS NULL OR account_id IN (SELECT id FROM accounts))
                    """
                )
                con.execute("DROP TABLE auth_transactions_legacy")
                con.commit()
            except Exception:
                con.rollback()
                raise
        if con.in_transaction:
            con.commit()
    finally:
        if restore_row_factory:
            con.row_factory = previous_row_factory


def migrate_auth_schema(target: sqlite3.Connection | Path | str) -> None:
    """Apply idempotent identity-registry schema migrations to an existing DB or connection.

    Never creates a missing database file, inserts backup holds, seeds profiles,
    or bootstraps accounts from environment variables.
    """
    if not isinstance(target, (str, os.PathLike)):
        _migrate_auth_schema_connection(target)
        return
    path = Path(target)
    if path.is_symlink():
        raise PermissionError("Auth registry file cannot be a symlink")
    if not path.is_file():
        raise FileNotFoundError(f"Identity registry database not found: {path}")
    busy_ms = max(1, int(AUTH_BUSY_TIMEOUT_MS))
    connect_timeout = 30.0 if AUTH_BUSY_TIMEOUT_MS == 5000 else max(0.001, busy_ms / 1000)
    with sqlite3.connect(
        f"{path.resolve().as_uri()}?mode=rw",
        uri=True,
        timeout=connect_timeout,
        factory=_AuthConnection,
    ) as con:
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys=ON")
        con.execute(f"PRAGMA busy_timeout={busy_ms}")
        _migrate_auth_schema_connection(con)


def initialize_auth(display_name: str | None = None) -> None:
    """Create the identity store and establish the existing-data profile."""
    with auth_connect() as con:
        con.execute("BEGIN IMMEDIATE")
        try:
            existing_tables = {
                row[0]
                for row in con.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                )
            }
            schema_initialized = (
                "auth_meta" in existing_tables
                and con.execute(
                    "SELECT 1 FROM auth_meta WHERE key=?",
                    (AUTH_SCHEMA_INITIALIZED_KEY,),
                ).fetchone()
                is not None
            )
            has_existing_identities = any(
                table in existing_tables
                and con.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone() is not None
                for table in ("accounts", "profiles")
            )
            if not schema_initialized and not has_existing_identities:
                from . import backups

                if backups.has_auth_backups():
                    con.execute(
                        "CREATE TABLE IF NOT EXISTS auth_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
                    )
                    con.execute(
                        "INSERT OR IGNORE INTO auth_meta(key,value) VALUES(?,?)",
                        (backups.AUTH_BACKUP_HOLD_KEY, iso(utc_now())),
                    )
            con.commit()
        except Exception:
            if con.in_transaction:
                con.rollback()
            raise
        migrate_auth_schema(con)
        con.execute(
            "INSERT OR IGNORE INTO profiles(id,display_name) VALUES('legacy','My profile')"
        )
        count = con.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]
        supplied_password = os.getenv("AFTERWORD_AUTH_PASSWORD", "")
        supplied_username = os.getenv("AFTERWORD_AUTH_USERNAME", "bookward")
        supplied_display_name = (
            display_name
            if display_name is not None
            else os.getenv("AFTERWORD_AUTH_DISPLAY_NAME", settings.auth_display_name)
        )
        if count == 0:
            if supplied_password.strip():
                # Existing Basic-auth deployments may already use a shorter
                # password. Preserve that credential during migration; new local
                # passwords still follow the stronger minimum.
                clean = validate_username(supplied_username)
                if len(supplied_password) > 1024:
                    raise ValueError("AFTERWORD_AUTH_PASSWORD must not exceed 1024 characters.")
                try:
                    clean_display = validate_display_name(supplied_display_name)
                except ValueError as exc:
                    raise ValueError("The existing Basic-auth credentials are invalid.") from exc
                resolved_display = clean_display or clean
                encoded = PASSWORD_HASHER.hash(supplied_password)
                con.execute(
                    "UPDATE profiles SET display_name=? WHERE id='legacy'",
                    (resolved_display,),
                )
                con.execute(
                    "INSERT INTO accounts(id,profile_id,username,normalized_username,display_name,role,password_hash) "
                    "VALUES(?,?,?,?,?,'admin',?)",
                    (uuid.uuid4().hex, "legacy", clean, normalize_username(clean), resolved_display, encoded),
                )
            elif supplied_username.strip():
                validate_username(supplied_username)
        # Older releases stored a setup-token digest here. First-admin setup
        # is now an atomic first-visitor claim, so remove any obsolete digest.
        con.execute("DELETE FROM auth_meta WHERE key='setup_token_hash'")
        con.execute(
            "INSERT OR IGNORE INTO auth_meta(key,value) VALUES(?,?)",
            (AUTH_SCHEMA_INITIALIZED_KEY, "1"),
        )


def setup_required() -> bool:
    with auth_connect() as con:
        return con.execute("SELECT 1 FROM accounts LIMIT 1").fetchone() is None


def _precheck_first_admin(
    username: str, password: str, display_name: str = ""
) -> tuple[str, str]:
    with auth_connect() as con:
        if con.execute("SELECT 1 FROM accounts LIMIT 1").fetchone():
            raise PermissionError("Initial account setup has already completed.")
    clean = validate_username(username)
    clean_display = validate_display_name(display_name)
    _validate_password_length(password)
    return clean, (clean_display or clean)


def _commit_first_admin(clean: str, password_hash: str, display: str | None = None):
    resolved_display = (display.strip() if display else "") or clean
    with auth_connect() as con:
        con.execute("BEGIN IMMEDIATE")
        if con.execute("SELECT 1 FROM accounts LIMIT 1").fetchone():
            con.rollback()
            raise PermissionError("Initial account setup has already completed.")
        account_id = uuid.uuid4().hex
        con.execute(
            "UPDATE profiles SET display_name=? WHERE id='legacy'",
            (resolved_display,),
        )
        con.execute(
            "INSERT INTO accounts(id,profile_id,username,normalized_username,display_name,role,password_hash) "
            "VALUES(?,?,?,?,?,'admin',?)",
            (
                account_id,
                "legacy",
                clean,
                normalize_username(clean),
                resolved_display,
                password_hash,
            ),
        )
    invalidate_auth_caches(profile_id="legacy")
    return account_by_id(account_id)


def create_first_admin(username: str, password: str, display_name: str = ""):
    # Avoid an expensive Argon2 hash on every setup request after the account
    # exists, then re-check under a write lock to make concurrent first visits
    # mutually exclusive.
    with auth_connect() as con:
        if con.execute("SELECT 1 FROM accounts LIMIT 1").fetchone():
            raise PermissionError("Initial account setup has already completed.")
    clean_display = validate_display_name(display_name)
    clean, password_hash = validate_credentials(username, password)
    return _commit_first_admin(clean, password_hash, clean_display or clean)


async def create_first_admin_async(
    username: str,
    password: str,
    display_name: str = "",
    *,
    is_disconnected: DisconnectChecker | None = None,
):
    if validate_credentials is not _DEFAULT_VALIDATE_CREDENTIALS:
        _, resolved_display = await asyncio.to_thread(
            _precheck_first_admin, username, "x" * 12, display_name
        )
        clean, password_hash = await _run_password_hasher(
            validate_credentials,
            username,
            password,
            is_disconnected=is_disconnected,
        )
        clean_display = validate_display_name(display_name) or clean
        _ = resolved_display
    else:
        clean, clean_display = await asyncio.to_thread(
            _precheck_first_admin, username, password, display_name
        )
        password_hash = await _run_password_hasher(
            _hash_password_sync,
            password,
            is_disconnected=is_disconnected,
        )
    return await asyncio.to_thread(_commit_first_admin, clean, password_hash, clean_display)


def _precheck_create_account(
    username: str, password: str | None, display_name: str = "", role: str = "user"
) -> tuple[str, str]:
    if role not in {"user", "admin"}:
        raise ValueError("Choose a valid account role.")
    clean = validate_username(username)
    if password is not None:
        _validate_password_length(password)
    normalized = normalize_username(clean)
    with auth_connect() as con:
        if con.execute(
            "SELECT 1 FROM accounts WHERE normalized_username=?", (normalized,)
        ).fetchone():
            raise sqlite3.IntegrityError("UNIQUE constraint failed: accounts.normalized_username")
    display = (validate_display_name(display_name) or clean)[:160]
    return clean, display


def _hash_setup_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _commit_create_account(clean: str, display: str, role: str, password_hash: str | None):
    account_id = uuid.uuid4().hex
    profile_id = uuid.uuid4().hex
    setup_link: dict | None = None
    with auth_connect() as con:
        con.execute("BEGIN IMMEDIATE")
        con.execute(
            "INSERT INTO profiles(id,display_name) VALUES(?,?)", (profile_id, display)
        )
        must_change = 1 if password_hash is not None else 0
        con.execute(
            "INSERT INTO accounts(id,profile_id,username,normalized_username,display_name,role,password_hash,must_change_password) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (account_id, profile_id, clean, normalize_username(clean), display, role, password_hash, must_change),
        )
        if password_hash is None:
            now_dt = utc_now()
            expires_at = iso(now_dt + SETUP_LINK_TTL)
            raw_token = secrets.token_urlsafe(32)
            con.execute(
                "INSERT INTO password_setup_tokens(token_hash,account_id,purpose,expires_at,created_at) "
                "VALUES(?,?,?,?,?)",
                (_hash_setup_token(raw_token), account_id, "invite", expires_at, iso(now_dt)),
            )
            setup_link = {
                "token": raw_token,
                "expires_at": expires_at,
                "purpose": "invite",
            }
    account = account_by_id(account_id)
    if account is not None and setup_link is not None:
        account["setup_link"] = setup_link
    return account


def create_account(
    username: str,
    password: str | None = None,
    display_name: str = "",
    role: str = "user",
):
    if role not in {"user", "admin"}:
        raise ValueError("Choose a valid account role.")
    if password is None:
        clean, display = _precheck_create_account(username, None, display_name, role)
        return _commit_create_account(clean, display, role, None)
    clean, password_hash = validate_credentials(username, password)
    display = (validate_display_name(display_name) or clean)[:160]
    return _commit_create_account(clean, display, role, password_hash)


async def create_account_async(
    username: str,
    password: str | None = None,
    display_name: str = "",
    role: str = "user",
    *,
    is_disconnected: DisconnectChecker | None = None,
):
    if password is None:
        clean, display = await asyncio.to_thread(
            _precheck_create_account, username, None, display_name, role
        )
        return await asyncio.to_thread(_commit_create_account, clean, display, role, None)
    if validate_credentials is not _DEFAULT_VALIDATE_CREDENTIALS:
        if role not in {"user", "admin"}:
            raise ValueError("Choose a valid account role.")
        clean, password_hash = await _run_password_hasher(
            validate_credentials,
            username,
            password,
            is_disconnected=is_disconnected,
        )
        display = (validate_display_name(display_name) or clean)[:160]
    else:
        clean, display = await asyncio.to_thread(
            _precheck_create_account, username, password, display_name, role
        )
        password_hash = await _run_password_hasher(
            _hash_password_sync,
            password,
            is_disconnected=is_disconnected,
        )
    return await asyncio.to_thread(_commit_create_account, clean, display, role, password_hash)


def _resolve_password_target(
    con,
    account_id: str,
    *,
    raw_username: str = "",
    allow_enrollment: bool,
) -> tuple[sqlite3.Row, str | None]:
    current = con.execute(
        "SELECT profile_id,username,normalized_username,has_local_username,display_name,status "
        "FROM accounts WHERE id=?",
        (account_id,),
    ).fetchone()
    if not current or current["status"] != "active":
        raise LookupError("Account not found.")
    if _row_has_local_username(current):
        if raw_username and normalize_username(raw_username) != normalize_username(
            current["username"]
        ):
            raise ValueError("Username cannot be changed once set.")
        return current, None
    if not allow_enrollment:
        raise ValueError(
            "SSO-only accounts must choose a local username before a password can be reset."
        )
    if not raw_username:
        raise ValueError("Choose a username for local sign-in.")
    return current, validate_username(raw_username)


def _precheck_account_password(
    account_id: str,
    password: str,
    *,
    username: str | None = None,
    allow_enrollment: bool,
) -> str:
    _validate_password_length(password)
    raw_username = username.strip() if username is not None else ""
    with auth_connect() as con:
        _, claimed_username = _resolve_password_target(
            con,
            account_id,
            raw_username=raw_username,
            allow_enrollment=allow_enrollment,
        )
        if claimed_username is not None and con.execute(
            "SELECT 1 FROM accounts WHERE normalized_username=? AND id<>?",
            (normalize_username(claimed_username), account_id),
        ).fetchone():
            raise sqlite3.IntegrityError("UNIQUE constraint failed: accounts.normalized_username")
    return raw_username


def _commit_account_password(
    account_id: str,
    password_hash: str,
    *,
    raw_username: str,
    must_change_password: bool,
    allow_enrollment: bool,
    password_change_only: bool,
) -> None:
    must_change_flag = int(must_change_password)
    now_iso = iso(utc_now())
    with auth_connect() as con:
        con.execute("BEGIN IMMEDIATE")
        try:
            current, claimed_username = _resolve_password_target(
                con,
                account_id,
                raw_username=raw_username,
                allow_enrollment=allow_enrollment,
            )
            if claimed_username is None:
                con.execute(
                    "UPDATE accounts SET password_hash=?,must_change_password=?,auth_version=auth_version+1,updated_at=CURRENT_TIMESTAMP "
                    "WHERE id=? AND status='active'",
                    (password_hash, must_change_flag, account_id),
                )
                cleared_usernames = [current["normalized_username"]]
            else:
                claimed_normalized = normalize_username(claimed_username)
                if con.execute(
                    "SELECT 1 FROM accounts WHERE normalized_username=? AND id<>?",
                    (claimed_normalized, account_id),
                ).fetchone():
                    raise sqlite3.IntegrityError(
                        "UNIQUE constraint failed: accounts.normalized_username"
                    )
                existing_display = str(current["display_name"] or "").strip()
                enrolled_display = (
                    claimed_username
                    if existing_display in {"", "SSO user"}
                    else str(current["display_name"])
                )
                con.execute(
                    "UPDATE accounts SET username=?,normalized_username=?,has_local_username=1,display_name=?,password_hash=?,must_change_password=?,auth_version=auth_version+1,updated_at=CURRENT_TIMESTAMP "
                    "WHERE id=? AND status='active'",
                    (
                        claimed_username,
                        claimed_normalized,
                        enrolled_display,
                        password_hash,
                        must_change_flag,
                        account_id,
                    ),
                )
                con.execute(
                    "UPDATE profiles SET display_name=? WHERE id=? AND TRIM(display_name) IN ('', 'SSO user')",
                    (claimed_username, current["profile_id"]),
                )
                cleared_usernames = list(
                    dict.fromkeys([current["normalized_username"], claimed_normalized])
                )
            con.execute(
                "UPDATE auth_sessions SET revoked_at=? WHERE account_id=? AND revoked_at IS NULL",
                (now_iso, account_id),
            )
            con.execute(
                "UPDATE password_setup_tokens SET revoked_at=? "
                "WHERE account_id=? AND used_at IS NULL AND revoked_at IS NULL",
                (now_iso, account_id),
            )
            for norm_username in cleared_usernames:
                if password_change_only:
                    con.execute(
                        "DELETE FROM login_attempts WHERE normalized_username=? AND ("
                        "session_bucket IS NOT NULL OR "
                        "(remote_address>='session:' AND remote_address<'session;') OR "
                        "(remote_address>='pwchange:' AND remote_address<'pwchange;')"
                        ") AND succeeded=0",
                        (norm_username,),
                    )
                else:
                    con.execute(
                        "DELETE FROM login_attempts WHERE normalized_username=? AND succeeded=0",
                        (norm_username,),
                    )
                _clear_account_lockout_notices(
                    con, norm_username, password_change_only=password_change_only
                )
        except Exception:
            con.rollback()
            raise
    invalidate_auth_caches(account_id=account_id)


def _set_account_password(
    account_id: str,
    password: str,
    *,
    username: str | None = None,
    must_change_password: bool,
    allow_enrollment: bool,
    password_change_only: bool,
) -> None:
    raw_username = _precheck_account_password(
        account_id,
        password,
        username=username,
        allow_enrollment=allow_enrollment,
    )
    password_hash = _hash_password_sync(password)
    _commit_account_password(
        account_id,
        password_hash,
        raw_username=raw_username,
        must_change_password=must_change_password,
        allow_enrollment=allow_enrollment,
        password_change_only=password_change_only,
    )


async def _set_account_password_async(
    account_id: str,
    password: str,
    *,
    username: str | None = None,
    must_change_password: bool,
    allow_enrollment: bool,
    password_change_only: bool,
    is_disconnected: DisconnectChecker | None = None,
) -> None:
    raw_username = await asyncio.to_thread(
        _precheck_account_password,
        account_id,
        password,
        username=username,
        allow_enrollment=allow_enrollment,
    )
    password_hash = await _run_password_hasher(
        _hash_password_sync,
        password,
        is_disconnected=is_disconnected,
    )
    await asyncio.to_thread(
        _commit_account_password,
        account_id,
        password_hash,
        raw_username=raw_username,
        must_change_password=must_change_password,
        allow_enrollment=allow_enrollment,
        password_change_only=password_change_only,
    )


def update_password(account_id: str, password: str, username: str | None = None) -> None:
    _set_account_password(
        account_id,
        password,
        username=username,
        must_change_password=False,
        allow_enrollment=True,
        password_change_only=True,
    )


async def update_password_async(
    account_id: str,
    password: str,
    username: str | None = None,
    *,
    is_disconnected: DisconnectChecker | None = None,
) -> None:
    await _set_account_password_async(
        account_id,
        password,
        username=username,
        must_change_password=False,
        allow_enrollment=True,
        password_change_only=True,
        is_disconnected=is_disconnected,
    )


def reset_password(account_id: str, password: str) -> None:
    _set_account_password(
        account_id,
        password,
        must_change_password=True,
        allow_enrollment=False,
        password_change_only=False,
    )


async def reset_password_async(
    account_id: str,
    password: str,
    *,
    is_disconnected: DisconnectChecker | None = None,
) -> None:
    await _set_account_password_async(
        account_id,
        password,
        must_change_password=True,
        allow_enrollment=False,
        password_change_only=False,
        is_disconnected=is_disconnected,
    )


_DEFAULT_VALIDATE_CREDENTIALS = validate_credentials


def update_account_display_name(account_id: str, display_name: str) -> dict:
    clean_display = validate_display_name(display_name)
    with auth_connect() as con:
        con.execute("BEGIN IMMEDIATE")
        try:
            row = con.execute(
                "SELECT id,profile_id,username,has_local_username,display_name,status "
                "FROM accounts WHERE id=?",
                (account_id,),
            ).fetchone()
            if not row or row["status"] != "active":
                raise LookupError("Account not found.")
            has_local = _row_has_local_username(row)
            profile_display = clean_display or (
                str(row["username"]) if has_local else "SSO user"
            )
            con.execute(
                "UPDATE accounts SET display_name=?,updated_at=CURRENT_TIMESTAMP WHERE id=? AND status='active'",
                (clean_display, account_id),
            )
            con.execute(
                "UPDATE profiles SET display_name=? WHERE id=?",
                (profile_display, row["profile_id"]),
            )
        except Exception:
            if con.in_transaction:
                con.rollback()
            raise
    invalidate_auth_caches(account_id=account_id, profile_id=row["profile_id"])
    LOGGER.info(
        "Updated account display name account_id=%s profile_id=%s cleared=%s",
        _sanitize_log_field(account_id),
        _sanitize_log_field(row["profile_id"]),
        not bool(clean_display),
    )
    return {
        "id": str(row["id"]),
        "profile_id": str(row["profile_id"]),
        "display_name": clean_display,
        "profile_display_name": profile_display,
    }


def _migrate_username_lockouts(con, old_norm: str, new_norm: str) -> None:
    if not old_norm or not new_norm or old_norm == new_norm:
        return
    con.execute(
        "DELETE FROM login_attempts WHERE normalized_username=?",
        (new_norm,),
    )
    _clear_account_lockout_notices(con, new_norm)
    con.execute(
        "UPDATE login_attempts SET normalized_username=? WHERE normalized_username=?",
        (new_norm, old_norm),
    )
    old_prefix = f"{LOCKOUT_NOTICE_PREFIX}{len(old_norm)}:{old_norm}:"
    old_upper = f"{LOCKOUT_NOTICE_PREFIX}{len(old_norm)}:{old_norm};"
    notice_rows = con.execute(
        "SELECT key,value FROM auth_meta WHERE key>=? AND key<?",
        (old_prefix, old_upper),
    ).fetchall()
    con.execute(
        "DELETE FROM auth_meta WHERE key>=? AND key<?",
        (old_prefix, old_upper),
    )
    for notice in notice_rows:
        bucket = str(notice["key"])[len(old_prefix) :]
        con.execute(
            "INSERT INTO auth_meta(key,value) VALUES(?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (_lockout_notice_key(new_norm, bucket), notice["value"]),
        )


def update_account_username(account_id: str, username: str) -> dict:
    clean_username = validate_username(username)
    new_norm = normalize_username(clean_username)
    now_iso = iso(utc_now())
    with auth_connect() as con:
        con.execute("BEGIN IMMEDIATE")
        try:
            current = con.execute(
                "SELECT id,profile_id,username,normalized_username,has_local_username,display_name,status "
                "FROM accounts WHERE id=?",
                (account_id,),
            ).fetchone()
            if not current or current["status"] != "active":
                raise LookupError("Account not found.")
            if not _row_has_local_username(current):
                raise ValueError(
                    "Set a local username and password before renaming your username."
                )
            if clean_username == str(current["username"]):
                raise ValueError("Enter a different username.")
            if con.execute(
                "SELECT 1 FROM accounts WHERE normalized_username=? AND id<>?",
                (new_norm, account_id),
            ).fetchone():
                raise sqlite3.IntegrityError(
                    "UNIQUE constraint failed: accounts.normalized_username"
                )
            old_username = str(current["username"])
            old_norm = str(current["normalized_username"])
            existing_display = str(current["display_name"] or "")
            trimmed_display = existing_display.strip()
            next_account_display = (
                clean_username
                if trimmed_display == old_username
                else existing_display
            )
            _migrate_username_lockouts(con, old_norm, new_norm)
            con.execute(
                "UPDATE accounts SET username=?,normalized_username=?,display_name=?,auth_version=auth_version+1,updated_at=CURRENT_TIMESTAMP "
                "WHERE id=? AND status='active'",
                (clean_username, new_norm, next_account_display, account_id),
            )
            revoked_sessions = con.execute(
                "UPDATE auth_sessions SET revoked_at=? WHERE account_id=? AND revoked_at IS NULL",
                (now_iso, account_id),
            ).rowcount
            if trimmed_display in {"", old_username}:
                con.execute(
                    "UPDATE profiles SET display_name=? WHERE id=?",
                    (clean_username, current["profile_id"]),
                )
        except Exception:
            if con.in_transaction:
                con.rollback()
            raise
    invalidate_auth_caches(account_id=account_id, profile_id=current["profile_id"])
    LOGGER.warning(
        "Renamed local account username account_id=%s old_username=%s new_username=%s revoked_sessions=%s",
        _sanitize_log_field(account_id),
        _sanitize_log_field(old_username),
        _sanitize_log_field(clean_username),
        revoked_sessions,
    )
    return {
        "id": str(current["id"]),
        "profile_id": str(current["profile_id"]),
        "username": clean_username,
        "has_local_username": True,
        "display_name": next_account_display,
        "revoked_sessions": revoked_sessions,
    }


def _account(row) -> dict:
    return {
        "id": row["id"],
        "profile_id": row["profile_id"],
        "username": row["username"],
        "has_local_username": _row_has_local_username(row),
        "display_name": row["display_name"],
        "role": row["role"],
        "status": row["status"],
        "auth_version": row["auth_version"],
        "must_change_password": bool(row["must_change_password"]),
    }


def account_by_id(account_id: str):
    with auth_connect() as con:
        found = con.execute("SELECT * FROM accounts WHERE id=?", (account_id,)).fetchone()
        return _account(found) if found else None


def account_has_password(account_id: str) -> bool | None:
    with auth_connect() as con:
        found = con.execute(
            "SELECT password_hash FROM accounts WHERE id=?",
            (account_id,),
        ).fetchone()
        if not found:
            return None
        return found["password_hash"] is not None


def _login_bucket(remote_address: str, scope: Literal["login", "session"] = "login") -> str:
    if scope == "session":
        session_digest = (remote_address or "").removeprefix("session:").strip()[:64] or "unknown"
        return f"session:{session_digest}"
    cleaned = (remote_address or "").strip()
    while cleaned.lower().startswith(("session:", "pwchange:")):
        prefix_len = 8 if cleaned.lower().startswith("session:") else 9
        cleaned = cleaned[prefix_len:].strip()
    normalized_ip = _normalize_ip(cleaned)
    if normalized_ip is not None:
        return normalized_ip
    return cleaned[:80] or "unknown"


def _password_change_ip_bucket(client_address: str) -> str | None:
    if not (client_address or "").strip():
        return None
    return f"pwchange:{_login_bucket(client_address, 'login')}"


def _log_rate_limited_verification(
    scope: Literal["login", "session"],
    normalized_username: str,
    bucket_label: str,
    retry_after: int,
) -> None:
    safe_username = _sanitize_log_field(normalized_username)
    safe_bucket = _sanitize_log_field(bucket_label)
    LOGGER.warning(
        "Rate-limited %s password verification for username=%r bucket=%r after %d failed attempts (retry_after=%ds)",
        scope,
        safe_username,
        safe_bucket,
        LOGIN_FAILURE_LIMIT,
        retry_after,
    )


def _redact_ip_for_log(raw_address: str) -> str:
    candidate = _login_bucket(raw_address, "login")
    if candidate == "unknown":
        return "unknown"
    normalized_ip = _normalize_ip(candidate)
    if normalized_ip is None:
        return "non-ip-peer"
    parsed = ipaddress.ip_address(normalized_ip)
    if isinstance(parsed, ipaddress.IPv4Address):
        return str(ipaddress.ip_network(f"{parsed}/24", strict=False))
    return str(ipaddress.ip_network(f"{parsed}/48", strict=False))


def mask_session_ip_prefix(raw_address: str | None) -> str:
    cleaned = (raw_address or "").strip()
    if not cleaned or len(cleaned) > 80:
        return ""
    if "/" in cleaned:
        try:
            net = ipaddress.ip_network(cleaned, strict=False)
        except ValueError:
            return ""
        if isinstance(net, ipaddress.IPv4Network) and net.prefixlen == 24:
            return str(ipaddress.ip_network(f"{net.network_address}/24", strict=False))
        if isinstance(net, ipaddress.IPv6Network) and net.prefixlen == 48:
            if net.network_address.ipv4_mapped is not None:
                return str(
                    ipaddress.ip_network(f"{net.network_address.ipv4_mapped}/24", strict=False)
                )
            return str(ipaddress.ip_network(f"{net.network_address}/48", strict=False))
        return ""
    redacted = _redact_ip_for_log(cleaned)
    if redacted in {"unknown", "non-ip-peer"}:
        return ""
    return redacted


def _emit_rate_limit_warning(
    scope: Literal["login", "session"],
    normalized_username: str,
    log_bucket_index: int,
    remote_address: str,
    client_address: str,
    retry_after: int,
) -> None:
    if scope == "session":
        bucket_label = (
            "authenticated-session"
            if log_bucket_index == 0
            else f"pwchange:{_redact_ip_for_log(client_address)}"
        )
    else:
        bucket_label = _redact_ip_for_log(remote_address)
    _log_rate_limited_verification(scope, normalized_username, bucket_label, retry_after)


def _parse_attempt_time(raw: str, fallback: datetime) -> datetime:
    try:
        parsed = datetime.fromisoformat(str(raw))
    except ValueError:
        return fallback
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def _retry_after_from_attempt(tenth_attempt_raw: str, now_dt: datetime) -> tuple[int, str]:
    tenth_dt = _parse_attempt_time(tenth_attempt_raw, now_dt)
    unlock_at = tenth_dt + LOGIN_LOCKOUT_WINDOW
    remaining = math.ceil((unlock_at - now_dt).total_seconds())
    retry_after = max(1, min(int(LOGIN_LOCKOUT_WINDOW.total_seconds()), remaining))
    return retry_after, iso(unlock_at)


def _safe_has_restore_journal(profile_id: str) -> bool:
    from . import backups

    try:
        return backups.has_restore_journal(profile_id)
    except ValueError:
        return False


def _safe_has_recovery_hold(profile_id: str) -> bool:
    from . import backups
    from .tenancy import profile_database_path, profile_scope

    try:
        db_path = profile_database_path(profile_id)
    except ValueError:
        return False
    with profile_scope(profile_id):
        has_backups = backups.has_profile_backups()
    return bool(
        backups._read_profile_restore_hold(
            db_path, treat_uninitialized_as_held=has_backups
        )
    )


def accounts_list():
    from .database import is_profile_tombstoned

    now_dt = utc_now()
    cutoff_dt = now_dt - LOGIN_LOCKOUT_WINDOW
    cutoff = iso(cutoff_dt)
    cutoff_index_lower = cutoff_dt.strftime("%Y-%m-%d %H:%M:%S")
    with auth_connect() as con:
        account_rows = con.execute("SELECT * FROM accounts ORDER BY created_at,username").fetchall()
        attempt_rows = con.execute(
            "SELECT normalized_username,remote_address,session_bucket,attempted_at FROM login_attempts "
            "WHERE succeeded=0 AND attempted_at>=? AND COALESCE(julianday(attempted_at) > julianday(?), 0) "
            "ORDER BY COALESCE(julianday(attempted_at), 0.0) DESC,id DESC",
            (cutoff_index_lower, cutoff),
        ).fetchall()
        setup_token_rows = con.execute(
            "SELECT account_id,purpose,expires_at,created_at FROM password_setup_tokens "
            "WHERE used_at IS NULL AND revoked_at IS NULL "
            "ORDER BY COALESCE(julianday(created_at), 0.0) DESC,rowid DESC"
        ).fetchall()
        session_rows = con.execute(
            "SELECT s.account_id,s.session_id,s.auth_version,s.last_seen_at,"
            "s.idle_expires_at,s.absolute_expires_at,s.revoked_at,"
            "a.auth_version AS current_auth_version,a.status AS account_status,"
            "a.profile_id,p.status AS profile_status "
            "FROM auth_sessions s "
            "JOIN accounts a ON a.id=s.account_id "
            "JOIN profiles p ON p.id=a.profile_id"
        ).fetchall()
    active_sessions_by_account: dict[str, int] = defaultdict(int)
    last_active_by_account: dict[str, tuple[datetime, str]] = {}
    tombstoned_by_profile: dict[str, bool] = {}
    for session_row in session_rows:
        acct_id = str(session_row["account_id"])
        raw_last_seen = session_row["last_seen_at"]
        parsed_last_seen = _parse_session_timestamp(raw_last_seen)
        if parsed_last_seen is not None:
            existing_last = last_active_by_account.get(acct_id)
            if existing_last is None or parsed_last_seen > existing_last[0]:
                last_active_by_account[acct_id] = (parsed_last_seen, str(raw_last_seen))
        if (
            session_row["revoked_at"] is not None
            or not session_row["session_id"]
            or session_row["auth_version"] != session_row["current_auth_version"]
            or session_row["account_status"] != "active"
            or session_row["profile_status"] != "active"
        ):
            continue
        if not _session_timestamp_active(session_row["idle_expires_at"], now_dt):
            continue
        if not _session_timestamp_active(session_row["absolute_expires_at"], now_dt):
            continue
        prof_id = str(session_row["profile_id"])
        if prof_id not in tombstoned_by_profile:
            tombstoned_by_profile[prof_id] = is_profile_tombstoned(prof_id)
        if tombstoned_by_profile[prof_id]:
            continue
        active_sessions_by_account[acct_id] += 1
    pending_setup_by_account: dict[str, dict] = {}
    for token_row in setup_token_rows:
        acct_id = str(token_row["account_id"])
        if acct_id in pending_setup_by_account:
            continue
        if _session_timestamp_active(token_row["expires_at"], now_dt):
            pending_setup_by_account[acct_id] = {
                "purpose": str(token_row["purpose"]),
                "expires_at": str(token_row["expires_at"]),
                "created_at": str(token_row["created_at"]),
            }
    remote_buckets_by_user: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    session_buckets_by_user: dict[str, dict[str, list[tuple[str, str]]]] = defaultdict(
        lambda: defaultdict(list)
    )
    total_by_user: dict[str, int] = defaultdict(int)
    for attempt in attempt_rows:
        uname = attempt["normalized_username"]
        rem = attempt["remote_address"]
        sess = attempt["session_bucket"]
        ts = attempt["attempted_at"]
        total_by_user[uname] += 1
        remote_buckets_by_user[uname][rem].append(ts)
        if sess:
            session_buckets_by_user[uname][sess].append((ts, rem))
    result = []
    for row in account_rows:
        item = {key: value for key, value in _account(row).items() if key != "auth_version"}
        uname = row["normalized_username"]
        user_remote_buckets = remote_buckets_by_user.get(uname, {})
        user_session_buckets = session_buckets_by_user.get(uname, {})
        locked_remote_keys: set[str] = set()
        locked_count = 0
        max_retry_after = 0
        for rem_key, attempts in user_remote_buckets.items():
            if len(attempts) >= LOGIN_FAILURE_LIMIT:
                locked_remote_keys.add(rem_key)
                locked_count += 1
                retry_after, _ = _retry_after_from_attempt(
                    attempts[LOGIN_FAILURE_LIMIT - 1], now_dt
                )
                max_retry_after = max(max_retry_after, retry_after)
        for sess_entries in user_session_buckets.values():
            if len(sess_entries) >= LOGIN_FAILURE_LIMIT:
                retry_after, _ = _retry_after_from_attempt(
                    sess_entries[LOGIN_FAILURE_LIMIT - 1][0], now_dt
                )
                max_retry_after = max(max_retry_after, retry_after)
                if not any(rem_key in locked_remote_keys for _, rem_key in sess_entries):
                    locked_count += 1
        item["has_password"] = row["password_hash"] is not None
        acct_id = str(item["id"])
        item["recent_failed_attempts"] = total_by_user.get(uname, 0)
        item["locked_bucket_count"] = locked_count
        item["lockout_retry_after_seconds"] = max_retry_after
        item["has_restore_journal"] = _safe_has_restore_journal(str(item["profile_id"]))
        item["has_recovery_hold"] = _safe_has_recovery_hold(str(item["profile_id"]))
        item["pending_setup_link"] = pending_setup_by_account.get(acct_id)
        item["active_session_count"] = active_sessions_by_account.get(acct_id, 0)
        last_active_entry = last_active_by_account.get(acct_id)
        item["last_active_at"] = last_active_entry[1] if last_active_entry is not None else None
        result.append(item)
    return result


def _rate_limit_bucket_specs(
    remote_address: str,
    scope: Literal["login", "session"],
    client_address: str,
) -> tuple[list[tuple[Literal["remote_address", "session_bucket"], str]], str, str | None]:
    if scope == "session":
        sess_bucket = _login_bucket(remote_address, "session")
        pwchange_bucket = _password_change_ip_bucket(client_address)
        specs: list[tuple[Literal["remote_address", "session_bucket"], str]] = [
            ("session_bucket", sess_bucket)
        ]
        if pwchange_bucket:
            specs.append(("remote_address", pwchange_bucket))
        stored_remote = pwchange_bucket or sess_bucket
        return specs, stored_remote, sess_bucket
    ip_bucket = _login_bucket(remote_address, "login")
    return [("remote_address", ip_bucket)], ip_bucket, None


def _inspect_rate_limit_buckets(
    con,
    normalized: str,
    bucket_specs: list[tuple[Literal["remote_address", "session_bucket"], str]],
    cutoff: str,
    now_dt: datetime,
    now: str,
) -> tuple[dict[str, list], tuple[int, int | None] | None]:
    rows_by_bucket: dict[str, list] = {}
    locked_retry_after = 0
    first_unlogged_index: int | None = None
    is_locked = False
    cutoff_index_lower = (now_dt - LOGIN_LOCKOUT_WINDOW).strftime("%Y-%m-%d %H:%M:%S")
    for idx, (column, bucket_key) in enumerate(bucket_specs):
        if column == "session_bucket":
            recent_rows = con.execute(
                "SELECT attempted_at FROM login_attempts WHERE normalized_username=? AND session_bucket=? "
                "AND succeeded=0 AND attempted_at>=? AND COALESCE(julianday(attempted_at) > julianday(?), 0) "
                "ORDER BY COALESCE(julianday(attempted_at), 0.0) DESC,id DESC LIMIT ?",
                (normalized, bucket_key, cutoff_index_lower, cutoff, LOGIN_FAILURE_LIMIT),
            ).fetchall()
        else:
            recent_rows = con.execute(
                "SELECT attempted_at FROM login_attempts WHERE normalized_username=? AND remote_address=? "
                "AND succeeded=0 AND attempted_at>=? AND COALESCE(julianday(attempted_at) > julianday(?), 0) "
                "ORDER BY COALESCE(julianday(attempted_at), 0.0) DESC,id DESC LIMIT ?",
                (normalized, bucket_key, cutoff_index_lower, cutoff, LOGIN_FAILURE_LIMIT),
            ).fetchall()
        rows_by_bucket[bucket_key] = recent_rows
        if len(recent_rows) >= LOGIN_FAILURE_LIMIT:
            is_locked = True
            retry_after, unlock_iso = _retry_after_from_attempt(
                recent_rows[LOGIN_FAILURE_LIMIT - 1]["attempted_at"], now_dt
            )
            locked_retry_after = max(locked_retry_after, retry_after)
            notice_key = _lockout_notice_key(normalized, bucket_key)
            existing_notice = con.execute(
                "SELECT value FROM auth_meta WHERE key=?", (notice_key,)
            ).fetchone()
            notice_expired = existing_notice is None or (
                _parse_attempt_time(
                    existing_notice["value"], datetime.min.replace(tzinfo=UTC)
                )
                <= now_dt
            )
            if notice_expired:
                con.execute(
                    "INSERT INTO auth_meta(key,value) VALUES(?,?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (notice_key, unlock_iso),
                )
                if first_unlogged_index is None:
                    first_unlogged_index = idx
    if is_locked:
        return rows_by_bucket, (locked_retry_after, first_unlogged_index)
    return rows_by_bucket, None


def _prepare_local_authentication(
    username: str,
    remote_address: str,
    scope: Literal["login", "session"],
    client_address: str,
):
    normalized = normalize_username(username)
    bucket_specs, stored_remote, stored_session = _rate_limit_bucket_specs(
        remote_address, scope, client_address
    )
    now_dt = utc_now()
    now = iso(now_dt)
    cutoff = iso(now_dt - LOGIN_LOCKOUT_WINDOW)
    with auth_connect() as con:
        con.execute("BEGIN IMMEDIATE")
        prune_expired_login_attempts(con, now_dt, retention=LOGIN_ATTEMPT_RETENTION)
        prune_expired_lockout_notices(con, now)
        _, locked_info = _inspect_rate_limit_buckets(
            con, normalized, bucket_specs, cutoff, now_dt, now
        )
        if locked_info is not None:
            retry_after, log_bucket_index = locked_info
            con.commit()
            if log_bucket_index is not None:
                _emit_rate_limit_warning(
                    scope, normalized, log_bucket_index, remote_address, client_address, retry_after
                )
            raise LoginRateLimitError(retry_after)
        found = con.execute(
            "SELECT a.* FROM accounts a JOIN profiles p ON p.id=a.profile_id "
            "WHERE a.normalized_username=? AND a.status='active' AND p.status='active' AND a.has_local_username=1",
            (normalized,),
        ).fetchone()
        con.commit()
    from .database import is_profile_tombstoned

    row_dict = dict(found) if found else None
    if row_dict is not None and is_profile_tombstoned(str(row_dict["profile_id"])):
        row_dict = None
    return normalized, bucket_specs, stored_remote, stored_session, row_dict


def _verify_local_password_sync(found: dict | None, password: str) -> tuple[bool, str | None]:
    valid = False
    rehashed: str | None = None
    if found and found["password_hash"]:
        try:
            valid = PASSWORD_HASHER.verify(found["password_hash"], password)
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            valid = False
        if valid and PASSWORD_HASHER.check_needs_rehash(found["password_hash"]):
            rehashed = PASSWORD_HASHER.hash(password)
    else:
        try:
            PASSWORD_HASHER.verify(DUMMY_PASSWORD_HASH, password)
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            pass
    return valid, rehashed


def _finalize_local_authentication(
    normalized: str,
    bucket_specs: list[tuple[Literal["remote_address", "session_bucket"], str]],
    stored_remote: str,
    stored_session: str | None,
    found: dict | None,
    valid: bool,
    rehashed: str | None,
    scope: Literal["login", "session"],
    remote_address: str,
    client_address: str,
):
    now_dt = utc_now()
    now = iso(now_dt)
    cutoff = iso(now_dt - LOGIN_LOCKOUT_WINDOW)
    log_bucket_index: int | None = None
    retry_after = 0
    with auth_connect() as con:
        con.execute("BEGIN IMMEDIATE")
        rows_by_bucket, locked_info = _inspect_rate_limit_buckets(
            con, normalized, bucket_specs, cutoff, now_dt, now
        )
        if locked_info is not None:
            retry_after, log_bucket_index = locked_info
            con.commit()
            if log_bucket_index is not None:
                _emit_rate_limit_warning(
                    scope, normalized, log_bucket_index, remote_address, client_address, retry_after
                )
            raise LoginRateLimitError(retry_after)

        current_found = None
        if valid and found is not None:
            from .database import is_profile_tombstoned

            current_found = con.execute(
                "SELECT a.* FROM accounts a JOIN profiles p ON p.id=a.profile_id "
                "WHERE a.id=? AND a.status='active' AND p.status='active'",
                (found["id"],),
            ).fetchone()
            if (
                not current_found
                or current_found["auth_version"] != found["auth_version"]
                or is_profile_tombstoned(str(current_found["profile_id"]))
            ):
                valid = False

        if valid and current_found is not None:
            if rehashed is not None:
                con.execute(
                    "UPDATE accounts SET password_hash=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (rehashed, current_found["id"]),
                )
            for column, bucket_key in bucket_specs:
                if column == "session_bucket":
                    con.execute(
                        "DELETE FROM login_attempts WHERE normalized_username=? AND session_bucket=? AND succeeded=0",
                        (normalized, bucket_key),
                    )
                else:
                    con.execute(
                        "DELETE FROM login_attempts WHERE normalized_username=? AND remote_address=? AND succeeded=0",
                        (normalized, bucket_key),
                    )
                con.execute(
                    "DELETE FROM auth_meta WHERE key=?",
                    (_lockout_notice_key(normalized, bucket_key),),
                )
            con.execute(
                "INSERT INTO login_attempts(normalized_username,remote_address,session_bucket,succeeded,attempted_at) "
                "VALUES(?,?,?,1,?)",
                (normalized, stored_remote, stored_session, now),
            )
            cap_login_attempts(
                con,
                LOGIN_ATTEMPTS_MAX_ROWS,
                now_dt=now_dt,
                lockout_window=LOGIN_LOCKOUT_WINDOW,
            )
            con.commit()
            return _account(current_found)

        con.execute(
            "INSERT INTO login_attempts(normalized_username,remote_address,session_bucket,succeeded,attempted_at) "
            "VALUES(?,?,?,0,?)",
            (normalized, stored_remote, stored_session, now),
        )
        cap_login_attempts(
            con,
            LOGIN_ATTEMPTS_MAX_ROWS,
            now_dt=now_dt,
            lockout_window=LOGIN_LOCKOUT_WINDOW,
        )
        for idx, (_, bucket_key) in enumerate(bucket_specs):
            recent_rows = rows_by_bucket[bucket_key]
            if len(recent_rows) + 1 >= LOGIN_FAILURE_LIMIT:
                tenth_raw = (
                    recent_rows[LOGIN_FAILURE_LIMIT - 2]["attempted_at"]
                    if LOGIN_FAILURE_LIMIT >= 2 and len(recent_rows) >= LOGIN_FAILURE_LIMIT - 1
                    else now
                )
                bucket_retry_after, unlock_iso = _retry_after_from_attempt(tenth_raw, now_dt)
                retry_after = max(retry_after, bucket_retry_after)
                con.execute(
                    "INSERT INTO auth_meta(key,value) VALUES(?,?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (_lockout_notice_key(normalized, bucket_key), unlock_iso),
                )
                if log_bucket_index is None:
                    log_bucket_index = idx
        con.commit()
    if log_bucket_index is not None:
        _emit_rate_limit_warning(
            scope, normalized, log_bucket_index, remote_address, client_address, retry_after
        )
    return None


def authenticate_local(
    username: str,
    password: str,
    remote_address: str = "",
    *,
    scope: Literal["login", "session"] = "login",
    client_address: str = "",
):
    normalized, bucket_specs, stored_remote, stored_session, found = _prepare_local_authentication(
        username, remote_address, scope, client_address
    )
    valid, rehashed = _verify_local_password_sync(found, password)
    return _finalize_local_authentication(
        normalized,
        bucket_specs,
        stored_remote,
        stored_session,
        found,
        valid,
        rehashed,
        scope,
        remote_address,
        client_address,
    )


async def authenticate_local_async(
    username: str,
    password: str,
    remote_address: str = "",
    *,
    scope: Literal["login", "session"] = "login",
    client_address: str = "",
    is_disconnected: DisconnectChecker | None = None,
):
    normalized, bucket_specs, stored_remote, stored_session, found = await asyncio.to_thread(
        _prepare_local_authentication, username, remote_address, scope, client_address
    )
    valid, rehashed = await _run_password_hasher(
        _verify_local_password_sync,
        found,
        password,
        is_disconnected=is_disconnected,
    )
    return await asyncio.to_thread(
        _finalize_local_authentication,
        normalized,
        bucket_specs,
        stored_remote,
        stored_session,
        found,
        valid,
        rehashed,
        scope,
        remote_address,
        client_address,
    )


def create_session(
    account_id: str,
    *,
    client_label: str = DEFAULT_CLIENT_LABEL,
    auth_method: Literal["password", "oidc"] = "password",
    client_address: str = "",
    ip_prefix: str = "",
) -> tuple[str, dict]:
    from .database import is_profile_tombstoned
    raw = secrets.token_urlsafe(48)
    session_id = uuid.uuid4().hex
    safe_label = parse_client_label(client_label)
    safe_method = auth_method if auth_method in ALLOWED_AUTH_METHODS else "password"
    safe_ip_prefix = (
        mask_session_ip_prefix(ip_prefix)
        if ip_prefix
        else mask_session_ip_prefix(client_address)
    )
    now = utc_now()
    with auth_connect() as con:
        found = con.execute(
            "SELECT a.* FROM accounts a JOIN profiles p ON p.id=a.profile_id "
            "WHERE a.id=? AND a.status='active' AND p.status='active'",
            (account_id,),
        ).fetchone()
        if not found or is_profile_tombstoned(str(found["profile_id"])):
            raise LookupError("Account is unavailable.")
        con.execute(
            "INSERT INTO auth_sessions("
            "token_hash,session_id,account_id,auth_version,created_at,last_seen_at,"
            "idle_expires_at,absolute_expires_at,client_label,auth_method,ip_prefix"
            ") VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                hashlib.sha256(raw.encode()).hexdigest(),
                session_id,
                account_id,
                found["auth_version"],
                iso(now),
                iso(now),
                iso(now + timedelta(hours=SESSION_IDLE_HOURS)),
                iso(now + timedelta(days=SESSION_ABSOLUTE_DAYS)),
                safe_label,
                safe_method,
                safe_ip_prefix,
            ),
        )
        return raw, _account(found)


def resolve_session(raw: str | None):
    if not raw or len(raw) > 256:
        return None
    from .database import is_profile_tombstoned

    digest = hashlib.sha256(raw.encode()).hexdigest()
    query = (
        "SELECT a.*,s.token_hash,s.session_id,s.created_at session_created_at,s.last_seen_at,s.idle_expires_at,"
        "s.absolute_expires_at,s.auth_version session_auth_version,s.enrollment_verified_at "
        "FROM auth_sessions s JOIN accounts a ON a.id=s.account_id "
        "JOIN profiles p ON p.id=a.profile_id "
        "WHERE s.token_hash=? AND s.revoked_at IS NULL AND a.status='active' AND p.status='active'"
    )
    with auth_connect() as con:
        while True:
            found = con.execute(query, (digest,)).fetchone()
            if not found or found["auth_version"] != found["session_auth_version"]:
                return None
            if is_profile_tombstoned(str(found["profile_id"])):
                return None
            now = utc_now()
            if now.isoformat() >= min(found["idle_expires_at"], found["absolute_expires_at"]):
                return None
            session_id = found["session_id"]
            if session_id and now - datetime.fromisoformat(found["last_seen_at"]) < SESSION_RENEWAL_INTERVAL:
                break
            if not con.in_transaction:
                con.execute("BEGIN IMMEDIATE")
                # Recheck after waiting for another writer to finish.
                continue
            session_id = session_id or uuid.uuid4().hex
            absolute_expiry = datetime.fromisoformat(found["absolute_expires_at"])
            con.execute(
                "UPDATE auth_sessions SET session_id=?,last_seen_at=?,idle_expires_at=? WHERE token_hash=?",
                (session_id, iso(now), iso(min(now + timedelta(hours=SESSION_IDLE_HOURS), absolute_expiry)), digest),
            )
            break
        account = _account(found)
        account["session_id"] = session_id
        account["session_created_at"] = found["session_created_at"]
        account["session_token_hash"] = found["token_hash"]
        account["enrollment_verified_at"] = found["enrollment_verified_at"]
        account["enrollment_verified"] = is_enrollment_verified(found["enrollment_verified_at"], now=now)
        return account


def _parse_session_timestamp(raw_timestamp: str | None) -> datetime | None:
    if not raw_timestamp:
        return None
    try:
        parsed = datetime.fromisoformat(str(raw_timestamp))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


def _session_timestamp_active(raw_expiry: str | None, now: datetime) -> bool:
    parsed = _parse_session_timestamp(raw_expiry)
    return parsed is not None and now < parsed


def list_account_sessions(account_id: str, *, current_token_hash: str | None = None) -> list[dict]:
    from .database import is_profile_tombstoned

    now = utc_now()
    with auth_connect() as con:
        rows = con.execute(
            "SELECT a.profile_id,s.token_hash,s.session_id,s.created_at,s.last_seen_at,"
            "s.idle_expires_at,s.absolute_expires_at,s.client_label,s.auth_method,s.ip_prefix "
            "FROM auth_sessions s "
            "JOIN accounts a ON a.id=s.account_id "
            "JOIN profiles p ON p.id=a.profile_id "
            "WHERE s.account_id=? AND s.revoked_at IS NULL "
            "AND s.auth_version=a.auth_version AND a.status='active' AND p.status='active' "
            "ORDER BY s.last_seen_at DESC,s.created_at DESC",
            (account_id,),
        ).fetchall()
    if rows and is_profile_tombstoned(str(rows[0]["profile_id"])):
        return []
    active: list[dict] = []
    for item in rows:
        if not item["session_id"]:
            continue
        if not _session_timestamp_active(item["idle_expires_at"], now):
            continue
        if not _session_timestamp_active(item["absolute_expires_at"], now):
            continue
        is_current = bool(
            current_token_hash and hmac.compare_digest(item["token_hash"], current_token_hash)
        )
        method = item["auth_method"] if item["auth_method"] in ALLOWED_AUTH_METHODS else "password"
        active.append(
            {
                "session_id": str(item["session_id"]),
                "client_label": normalize_client_label(item["client_label"]),
                "auth_method": method,
                "ip_prefix": mask_session_ip_prefix(item["ip_prefix"]),
                "created_at": str(item["created_at"]),
                "last_seen_at": str(item["last_seen_at"]),
                "idle_expires_at": str(item["idle_expires_at"]),
                "absolute_expires_at": str(item["absolute_expires_at"]),
                "is_current": is_current,
            }
        )
    active.sort(key=lambda entry: (0 if entry["is_current"] else 1))
    return active


def revoke_account_session(
    account_id: str, session_id: str, *, current_token_hash: str
) -> None:
    if not current_token_hash:
        raise PermissionError("Authentication required.")
    clean_id = (session_id or "").strip()
    if not clean_id or len(clean_id) > 128 or any(ord(ch) < 32 for ch in clean_id):
        raise LookupError("Session not found.")
    now = iso(utc_now())
    with auth_connect() as con:
        con.execute("BEGIN IMMEDIATE")
        target = con.execute(
            "SELECT token_hash,client_label FROM auth_sessions "
            "WHERE account_id=? AND session_id=?",
            (account_id, clean_id),
        ).fetchone()
        if not target:
            con.rollback()
            raise LookupError("Session not found.")
        if hmac.compare_digest(target["token_hash"], current_token_hash):
            con.rollback()
            raise ValueError("Use Sign out to end your current session.")
        con.execute(
            "UPDATE auth_sessions SET revoked_at=COALESCE(revoked_at,?) "
            "WHERE account_id=? AND session_id=?",
            (now, account_id, clean_id),
        )
        con.commit()
    LOGGER.info(
        "audit action=revoke_session account_id=%s client=%s",
        _sanitize_log_field(account_id),
        _sanitize_log_field(normalize_client_label(target["client_label"])),
    )


def revoke_other_sessions(account_id: str, *, current_token_hash: str) -> int:
    if not current_token_hash:
        raise PermissionError("Authentication required.")
    now_dt = utc_now()
    now = iso(now_dt)
    with auth_connect() as con:
        con.execute("BEGIN IMMEDIATE")
        candidates = con.execute(
            "SELECT s.idle_expires_at,s.absolute_expires_at,s.auth_version,a.auth_version AS current_auth_version "
            "FROM auth_sessions s JOIN accounts a ON a.id=s.account_id "
            "WHERE s.account_id=? AND s.token_hash!=? AND s.revoked_at IS NULL",
            (account_id, current_token_hash),
        ).fetchall()
        active_count = sum(
            1
            for item in candidates
            if item["auth_version"] == item["current_auth_version"]
            and _session_timestamp_active(item["idle_expires_at"], now_dt)
            and _session_timestamp_active(item["absolute_expires_at"], now_dt)
        )
        con.execute(
            "UPDATE auth_sessions SET revoked_at=? "
            "WHERE account_id=? AND token_hash!=? AND revoked_at IS NULL",
            (now, account_id, current_token_hash),
        )
        con.commit()
    LOGGER.info(
        "audit action=revoke_other_sessions account_id=%s revoked_count=%d",
        _sanitize_log_field(account_id),
        int(active_count),
    )
    return int(active_count)


def admin_revoke_account_session(
    account_id: str,
    session_id: str,
    *,
    actor_account_id: str,
    actor_username: str,
) -> dict:
    if not actor_account_id:
        raise PermissionError("Authentication required.")
    if account_id == actor_account_id:
        raise ValueError("Use Account settings to manage your own sessions.")
    clean_id = (session_id or "").strip()
    if not clean_id or len(clean_id) > 128 or any(ord(ch) < 32 for ch in clean_id):
        raise LookupError("Session not found.")
    now = iso(utc_now())
    with auth_connect() as con:
        con.execute("BEGIN IMMEDIATE")
        target_account = con.execute(
            "SELECT id,username FROM accounts WHERE id=?",
            (account_id,),
        ).fetchone()
        if not target_account:
            con.rollback()
            raise LookupError("Account not found")
        target_session = con.execute(
            "SELECT client_label FROM auth_sessions "
            "WHERE account_id=? AND session_id=?",
            (account_id, clean_id),
        ).fetchone()
        if not target_session:
            con.rollback()
            raise LookupError("Session not found.")
        con.execute(
            "UPDATE auth_sessions SET revoked_at=COALESCE(revoked_at,?) "
            "WHERE account_id=? AND session_id=?",
            (now, account_id, clean_id),
        )
        con.commit()
    client_label = normalize_client_label(target_session["client_label"])
    LOGGER.info(
        "audit action=admin_revoke_session actor_id=%s actor_username=%s target_id=%s target_username=%s session_id=%s client=%s",
        _sanitize_log_field(actor_account_id),
        _sanitize_log_field(actor_username),
        _sanitize_log_field(account_id),
        _sanitize_log_field(str(target_account["username"])),
        _sanitize_log_field(clean_id),
        _sanitize_log_field(client_label),
    )
    return {
        "revoked": True,
        "account_id": account_id,
        "session_id": clean_id,
        "client_label": client_label,
    }


def admin_revoke_all_account_sessions(
    account_id: str,
    *,
    actor_account_id: str,
    actor_username: str,
) -> dict:
    if not actor_account_id:
        raise PermissionError("Authentication required.")
    if account_id == actor_account_id:
        raise ValueError("Use Account settings to manage your own sessions.")
    now_dt = utc_now()
    now = iso(now_dt)
    with auth_connect() as con:
        con.execute("BEGIN IMMEDIATE")
        target_account = con.execute(
            "SELECT id,username,auth_version,status FROM accounts WHERE id=?",
            (account_id,),
        ).fetchone()
        if not target_account:
            con.rollback()
            raise LookupError("Account not found")
        candidates = con.execute(
            "SELECT session_id,idle_expires_at,absolute_expires_at,auth_version "
            "FROM auth_sessions WHERE account_id=? AND revoked_at IS NULL",
            (account_id,),
        ).fetchall()
        active_count = sum(
            1
            for item in candidates
            if item["session_id"]
            and target_account["status"] == "active"
            and item["auth_version"] == target_account["auth_version"]
            and _session_timestamp_active(item["idle_expires_at"], now_dt)
            and _session_timestamp_active(item["absolute_expires_at"], now_dt)
        )
        con.execute(
            "UPDATE auth_sessions SET revoked_at=? "
            "WHERE account_id=? AND revoked_at IS NULL",
            (now, account_id),
        )
        con.commit()
    LOGGER.info(
        "audit action=admin_revoke_all_sessions actor_id=%s actor_username=%s target_id=%s target_username=%s revoked_count=%d",
        _sanitize_log_field(actor_account_id),
        _sanitize_log_field(actor_username),
        _sanitize_log_field(account_id),
        _sanitize_log_field(str(target_account["username"])),
        int(active_count),
    )
    return {
        "revoked": True,
        "account_id": account_id,
        "revoked_count": int(active_count),
    }


def mark_session_enrollment_verified(raw: str | None) -> bool:
    if not raw or len(raw) > 256:
        return False
    digest = hashlib.sha256(raw.encode()).hexdigest()
    now = iso(utc_now())
    with auth_connect() as con:
        updated = con.execute(
            "UPDATE auth_sessions SET enrollment_verified_at=? WHERE token_hash=? AND revoked_at IS NULL",
            (now, digest),
        ).rowcount
        return bool(updated)


def revoke_session(raw: str | None):
    if raw:
        digest = hashlib.sha256(raw.encode()).hexdigest()
        now_iso = iso(utc_now())
        with auth_connect() as con:
            con.execute(
                "UPDATE auth_sessions SET revoked_at=COALESCE(revoked_at,?) WHERE token_hash=?",
                (now_iso, digest),
            )


def _is_valid_setup_token_format(raw_token: str | None) -> bool:
    return bool(
        raw_token
        and 16 <= len(raw_token) <= SETUP_TOKEN_MAX_LENGTH
        and not any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in raw_token)
    )


def _check_setup_link_rate_limit(
    con,
    remote_address: str,
    now_dt: datetime,
    now_iso: str,
):
    bucket_specs, stored_remote, stored_session = _rate_limit_bucket_specs(
        remote_address, "login", remote_address
    )
    cutoff = iso(now_dt - LOGIN_LOCKOUT_WINDOW)
    prune_expired_login_attempts(con, now_dt, retention=LOGIN_ATTEMPT_RETENTION)
    prune_expired_lockout_notices(con, now_iso)
    rows_by_bucket, locked_info = _inspect_rate_limit_buckets(
        con, SETUP_LINK_RATE_LIMIT_KEY, bucket_specs, cutoff, now_dt, now_iso
    )
    if locked_info is not None:
        retry_after, _ = locked_info
        con.commit()
        raise LoginRateLimitError(retry_after)
    return rows_by_bucket, bucket_specs, stored_remote, stored_session


def _record_setup_link_failure(
    con,
    rows_by_bucket: dict[str, list],
    bucket_specs: list[tuple[Literal["remote_address", "session_bucket"], str]],
    stored_remote: str,
    stored_session: str | None,
    now_dt: datetime,
    now_iso: str,
) -> None:
    con.execute(
        "INSERT INTO login_attempts(normalized_username,remote_address,session_bucket,succeeded,attempted_at) "
        "VALUES(?,?,?,0,?)",
        (SETUP_LINK_RATE_LIMIT_KEY, stored_remote, stored_session, now_iso),
    )
    cap_login_attempts(
        con,
        LOGIN_ATTEMPTS_MAX_ROWS,
        now_dt=now_dt,
        lockout_window=LOGIN_LOCKOUT_WINDOW,
    )
    for _, bucket_key in bucket_specs:
        recent_rows = rows_by_bucket[bucket_key]
        if len(recent_rows) + 1 >= LOGIN_FAILURE_LIMIT:
            tenth_raw = (
                recent_rows[LOGIN_FAILURE_LIMIT - 2]["attempted_at"]
                if LOGIN_FAILURE_LIMIT >= 2 and len(recent_rows) >= LOGIN_FAILURE_LIMIT - 1
                else now_iso
            )
            _, unlock_iso = _retry_after_from_attempt(tenth_raw, now_dt)
            con.execute(
                "INSERT INTO auth_meta(key,value) VALUES(?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (_lockout_notice_key(SETUP_LINK_RATE_LIMIT_KEY, bucket_key), unlock_iso),
            )


def _classify_setup_token_row(row, now_dt: datetime) -> tuple[Literal["invalid", "expired", "used", "revoked"], str] | None:
    if row is None:
        return ("invalid", "This setup link is invalid or no longer exists.")
    if row["used_at"] is not None:
        return ("used", "This setup link has already been used.")
    if row["revoked_at"] is not None:
        return ("revoked", "This setup link was revoked by an administrator.")
    if not _session_timestamp_active(row["expires_at"], now_dt):
        return ("expired", "This setup link has expired. Ask an administrator for a new link.")
    from .database import is_profile_tombstoned

    if (
        row["account_status"] != "active"
        or row["profile_status"] != "active"
        or is_profile_tombstoned(str(row["profile_id"]))
    ):
        return ("invalid", "This setup link is no longer valid.")
    return None


def issue_password_setup_link(
    account_id: str,
    *,
    purpose: Literal["invite", "reset"],
) -> dict:
    if purpose not in {"invite", "reset"}:
        raise ValueError("Invalid setup link purpose.")
    now_dt = utc_now()
    now_iso = iso(now_dt)
    expires_at = iso(now_dt + SETUP_LINK_TTL)
    raw_token = secrets.token_urlsafe(32)
    token_hash = _hash_setup_token(raw_token)
    with auth_connect() as con:
        con.execute("BEGIN IMMEDIATE")
        try:
            current = con.execute(
                "SELECT id,profile_id,username,has_local_username,display_name,status,password_hash "
                "FROM accounts WHERE id=?",
                (account_id,),
            ).fetchone()
            if not current or current["status"] != "active":
                raise LookupError("Account not found.")
            if not _row_has_local_username(current):
                raise ValueError(
                    "SSO-only accounts must choose a local username before a password link can be created."
                )
            expected_purpose = "reset" if current["password_hash"] is not None else "invite"
            if purpose != expected_purpose:
                raise ValueError("Account password state changed. Request a new setup link.")
            con.execute(
                "UPDATE password_setup_tokens SET revoked_at=? "
                "WHERE account_id=? AND used_at IS NULL AND revoked_at IS NULL",
                (now_iso, account_id),
            )
            if purpose == "reset":
                con.execute(
                    "UPDATE accounts SET auth_version=auth_version+1,updated_at=CURRENT_TIMESTAMP "
                    "WHERE id=? AND status='active'",
                    (account_id,),
                )
                con.execute(
                    "UPDATE auth_sessions SET revoked_at=? "
                    "WHERE account_id=? AND revoked_at IS NULL",
                    (now_iso, account_id),
                )
            con.execute(
                "INSERT INTO password_setup_tokens(token_hash,account_id,purpose,expires_at,created_at) "
                "VALUES(?,?,?,?,?)",
                (token_hash, account_id, purpose, expires_at, now_iso),
            )
            con.commit()
        except Exception:
            if con.in_transaction:
                con.rollback()
            raise
    invalidate_auth_caches(account_id=account_id)
    LOGGER.info(
        "audit action=issue_setup_link account_id=%s purpose=%s",
        _sanitize_log_field(account_id),
        _sanitize_log_field(purpose),
    )
    return {
        "account_id": str(current["id"]),
        "username": str(current["username"]),
        "display_name": str(current["display_name"]),
        "purpose": purpose,
        "token": raw_token,
        "expires_at": expires_at,
    }


def revoke_password_setup_links(account_id: str) -> dict:
    now_iso = iso(utc_now())
    with auth_connect() as con:
        con.execute("BEGIN IMMEDIATE")
        try:
            current = con.execute(
                "SELECT id FROM accounts WHERE id=?",
                (account_id,),
            ).fetchone()
            if not current:
                raise LookupError("Account not found.")
            revoked_count = int(
                con.execute(
                    "UPDATE password_setup_tokens SET revoked_at=? "
                    "WHERE account_id=? AND used_at IS NULL AND revoked_at IS NULL",
                    (now_iso, account_id),
                ).rowcount
            )
            con.commit()
        except Exception:
            if con.in_transaction:
                con.rollback()
            raise
    LOGGER.info(
        "audit action=revoke_setup_link account_id=%s revoked_count=%d",
        _sanitize_log_field(account_id),
        revoked_count,
    )
    return {"account_id": account_id, "revoked": True, "revoked_count": revoked_count}


def inspect_password_setup_token(raw_token: str, remote_address: str = "") -> dict:
    now_dt = utc_now()
    now_iso = iso(now_dt)
    with auth_connect() as con:
        con.execute("BEGIN IMMEDIATE")
        rows_by_bucket, bucket_specs, stored_remote, stored_session = _check_setup_link_rate_limit(
            con, remote_address, now_dt, now_iso
        )
        if not _is_valid_setup_token_format(raw_token):
            _record_setup_link_failure(
                con, rows_by_bucket, bucket_specs, stored_remote, stored_session, now_dt, now_iso
            )
            con.commit()
            raise SetupTokenError("invalid", "This setup link is invalid or no longer exists.")
        digest = _hash_setup_token(raw_token)
        row = con.execute(
            "SELECT t.token_hash,t.account_id,t.purpose,t.expires_at,t.used_at,t.revoked_at,"
            "a.profile_id,a.username,a.display_name,a.status AS account_status,"
            "p.status AS profile_status "
            "FROM password_setup_tokens t "
            "JOIN accounts a ON a.id=t.account_id "
            "JOIN profiles p ON p.id=a.profile_id "
            "WHERE t.token_hash=?",
            (digest,),
        ).fetchone()
        problem = _classify_setup_token_row(row, now_dt)
        if problem is not None:
            _record_setup_link_failure(
                con, rows_by_bucket, bucket_specs, stored_remote, stored_session, now_dt, now_iso
            )
            con.commit()
            raise SetupTokenError(problem[0], problem[1])
        con.commit()
        return {
            "valid": True,
            "username": str(row["username"]),
            "display_name": str(row["display_name"]),
            "purpose": str(row["purpose"]),
            "expires_at": str(row["expires_at"]),
        }


def _commit_setup_token_redemption(
    raw_token: str,
    password_hash: str,
    remote_address: str = "",
) -> dict:
    now_dt = utc_now()
    now_iso = iso(now_dt)
    with auth_connect() as con:
        con.execute("BEGIN IMMEDIATE")
        rows_by_bucket, bucket_specs, stored_remote, stored_session = _check_setup_link_rate_limit(
            con, remote_address, now_dt, now_iso
        )
        if not _is_valid_setup_token_format(raw_token):
            _record_setup_link_failure(
                con, rows_by_bucket, bucket_specs, stored_remote, stored_session, now_dt, now_iso
            )
            con.commit()
            raise SetupTokenError("invalid", "This setup link is invalid or no longer exists.")
        digest = _hash_setup_token(raw_token)
        row = con.execute(
            "SELECT t.token_hash,t.account_id,t.purpose,t.expires_at,t.used_at,t.revoked_at,"
            "a.profile_id,a.username,a.normalized_username,a.display_name,a.status AS account_status,"
            "p.status AS profile_status "
            "FROM password_setup_tokens t "
            "JOIN accounts a ON a.id=t.account_id "
            "JOIN profiles p ON p.id=a.profile_id "
            "WHERE t.token_hash=?",
            (digest,),
        ).fetchone()
        problem = _classify_setup_token_row(row, now_dt)
        if problem is not None:
            _record_setup_link_failure(
                con, rows_by_bucket, bucket_specs, stored_remote, stored_session, now_dt, now_iso
            )
            con.commit()
            raise SetupTokenError(problem[0], problem[1])
        consumed = con.execute(
            "UPDATE password_setup_tokens SET used_at=? "
            "WHERE token_hash=? AND used_at IS NULL AND revoked_at IS NULL",
            (now_iso, digest),
        ).rowcount
        if consumed != 1:
            _record_setup_link_failure(
                con, rows_by_bucket, bucket_specs, stored_remote, stored_session, now_dt, now_iso
            )
            con.commit()
            raise SetupTokenError("used", "This setup link has already been used.")
        account_id = str(row["account_id"])
        con.execute(
            "UPDATE password_setup_tokens SET revoked_at=? "
            "WHERE account_id=? AND token_hash<>? AND used_at IS NULL AND revoked_at IS NULL",
            (now_iso, account_id, digest),
        )
        con.execute(
            "UPDATE accounts SET password_hash=?,must_change_password=0,auth_version=auth_version+1,"
            "updated_at=CURRENT_TIMESTAMP WHERE id=? AND status='active'",
            (password_hash, account_id),
        )
        con.execute(
            "UPDATE auth_sessions SET revoked_at=? WHERE account_id=? AND revoked_at IS NULL",
            (now_iso, account_id),
        )
        norm_username = str(row["normalized_username"])
        con.execute(
            "DELETE FROM login_attempts WHERE normalized_username=? AND succeeded=0",
            (norm_username,),
        )
        _clear_account_lockout_notices(con, norm_username, password_change_only=False)
        con.execute(
            "INSERT INTO login_attempts(normalized_username,remote_address,session_bucket,succeeded,attempted_at) "
            "VALUES(?,?,?,1,?)",
            (SETUP_LINK_RATE_LIMIT_KEY, stored_remote, stored_session, now_iso),
        )
        cap_login_attempts(
            con,
            LOGIN_ATTEMPTS_MAX_ROWS,
            now_dt=now_dt,
            lockout_window=LOGIN_LOCKOUT_WINDOW,
        )
        updated = con.execute("SELECT * FROM accounts WHERE id=?", (account_id,)).fetchone()
        con.commit()
    invalidate_auth_caches(account_id=account_id)
    LOGGER.info(
        "audit action=redeem_setup_link account_id=%s purpose=%s",
        _sanitize_log_field(account_id),
        _sanitize_log_field(str(row["purpose"])),
    )
    return _account(updated)


def redeem_password_setup_token(
    raw_token: str,
    password: str,
    remote_address: str = "",
) -> dict:
    _validate_password_length(password)
    inspect_password_setup_token(raw_token, remote_address=remote_address)
    password_hash = _hash_password_sync(password)
    return _commit_setup_token_redemption(raw_token, password_hash, remote_address=remote_address)


async def redeem_password_setup_token_async(
    raw_token: str,
    password: str,
    remote_address: str = "",
    *,
    is_disconnected: DisconnectChecker | None = None,
) -> dict:
    _validate_password_length(password)
    await asyncio.to_thread(inspect_password_setup_token, raw_token, remote_address)
    password_hash = await _run_password_hasher(
        _hash_password_sync,
        password,
        is_disconnected=is_disconnected,
    )
    return await asyncio.to_thread(
        _commit_setup_token_redemption, raw_token, password_hash, remote_address
    )


def set_account_status(account_id: str, status: str):
    if status not in {"active", "disabled"}:
        raise ValueError("Invalid account status.")
    from .database import is_profile_tombstoned

    with auth_connect() as con:
        con.execute("BEGIN IMMEDIATE")
        target = con.execute(
            "SELECT profile_id,role,status FROM accounts WHERE id=?", (account_id,)
        ).fetchone()
        if not target:
            con.rollback()
            raise LookupError("Account not found.")
        if status == "active":
            pending_erasure = (
                con.execute(
                    "SELECT 1 FROM auth_meta WHERE key=?",
                    (f"{ERASURE_PENDING_PREFIX}{account_id}",),
                ).fetchone()
                is not None
            )
            if pending_erasure or is_profile_tombstoned(str(target["profile_id"])):
                con.rollback()
                raise ValueError("Account deletion is incomplete; retry deleting this account")
        if target["role"] == "admin" and target["status"] == "active" and status == "disabled":
            active_admins = con.execute(
                "SELECT COUNT(*) FROM accounts WHERE role='admin' AND status='active'"
            ).fetchone()[0]
            if active_admins <= 1:
                con.rollback()
                raise ValueError("The installation must retain an active administrator")
        changed = con.execute(
            "UPDATE accounts SET status=?,auth_version=auth_version+1,updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (status, account_id),
        ).rowcount
        if not changed:
            con.rollback()
            raise LookupError("Account not found.")
        con.execute("UPDATE profiles SET status=? WHERE id=?", (status, target["profile_id"]))
        con.execute("UPDATE auth_sessions SET revoked_at=CURRENT_TIMESTAMP WHERE account_id=? AND revoked_at IS NULL", (account_id,))
        if status == "disabled":
            con.execute(
                "UPDATE api_tokens SET revoked_at=COALESCE(revoked_at,CURRENT_TIMESTAMP) "
                "WHERE profile_id=?",
                (target["profile_id"],),
            )
            con.execute(
                "UPDATE feed_tokens SET revoked_at=COALESCE(revoked_at,CURRENT_TIMESTAMP) "
                "WHERE profile_id=?",
                (target["profile_id"],),
            )
            con.execute(
                "UPDATE password_setup_tokens SET revoked_at=? "
                "WHERE account_id=? AND used_at IS NULL AND revoked_at IS NULL",
                (iso(utc_now()), account_id),
            )
    invalidate_auth_caches(account_id=account_id, profile_id=target["profile_id"])


def set_account_role(
    account_id: str,
    role: str,
    *,
    actor_account_id: str | None = None,
    actor_label: str = "admin",
) -> dict:
    if role not in {"user", "admin"}:
        raise ValueError("Choose a valid account role.")
    from .database import is_profile_tombstoned

    now_iso = iso(utc_now())
    resolved_actor = _sanitize_log_field(actor_label or "admin")
    with auth_connect() as con:
        con.execute("BEGIN IMMEDIATE")
        try:
            target = con.execute(
                "SELECT * FROM accounts WHERE id=?", (account_id,)
            ).fetchone()
            if not target:
                raise LookupError("Account not found.")
            pending_erasure = (
                con.execute(
                    "SELECT 1 FROM auth_meta WHERE key=?",
                    (f"{ERASURE_PENDING_PREFIX}{account_id}",),
                ).fetchone()
                is not None
            )
            if pending_erasure or is_profile_tombstoned(str(target["profile_id"])):
                raise ValueError(
                    "Account deletion is incomplete; retry deleting this account"
                )
            if actor_account_id is not None:
                actor = con.execute(
                    "SELECT a.id,a.username,a.role,a.status,p.status AS profile_status "
                    "FROM accounts a JOIN profiles p ON p.id=a.profile_id WHERE a.id=?",
                    (actor_account_id,),
                ).fetchone()
                if (
                    not actor
                    or actor["status"] != "active"
                    or actor["profile_status"] != "active"
                    or actor["role"] != "admin"
                ):
                    raise PermissionError("Administrator access required")
                resolved_actor = _sanitize_log_field(actor["username"] or actor["id"])
            previous_role = str(target["role"])
            if (
                previous_role == "admin"
                and role == "user"
                and target["status"] == "active"
            ):
                remaining_active_admins = con.execute(
                    "SELECT COUNT(*) FROM accounts WHERE role='admin' AND status='active' AND id<>?",
                    (account_id,),
                ).fetchone()[0]
                if remaining_active_admins == 0:
                    raise ValueError(
                        "The installation must retain an active administrator"
                    )
            revoked_sessions = 0
            if previous_role == "admin" and role == "user":
                con.execute(
                    "UPDATE accounts SET role='user',auth_version=auth_version+1,updated_at=CURRENT_TIMESTAMP "
                    "WHERE id=?",
                    (account_id,),
                )
                revoked_sessions = con.execute(
                    "UPDATE auth_sessions SET revoked_at=? WHERE account_id=? AND revoked_at IS NULL",
                    (now_iso, account_id),
                ).rowcount
            elif previous_role != role:
                con.execute(
                    "UPDATE accounts SET role=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (role, account_id),
                )
            updated_row = con.execute(
                "SELECT * FROM accounts WHERE id=?", (account_id,)
            ).fetchone()
        except Exception:
            if con.in_transaction:
                con.rollback()
            raise
    invalidate_auth_caches(account_id=account_id, profile_id=target["profile_id"])
    updated_account = _account(updated_row)
    target_label = (
        updated_account["username"]
        if updated_account["has_local_username"]
        else (updated_account["display_name"].strip() or updated_account["id"])
    )
    LOGGER.warning(
        "Updated account role actor=%s account_id=%s target=%s old_role=%s new_role=%s revoked_sessions=%s",
        resolved_actor,
        _sanitize_log_field(account_id),
        _sanitize_log_field(target_label),
        _sanitize_log_field(previous_role),
        _sanitize_log_field(role),
        revoked_sessions,
    )
    return {
        **updated_account,
        "previous_role": previous_role,
        "revoked_sessions": revoked_sessions,
    }


def set_account_role_by_target(
    target: str,
    role: str,
    *,
    actor_label: str = "cli",
) -> dict:
    raw = (target or "").strip()
    if not raw:
        raise ValueError("Provide an account username or ID.")
    normalized = normalize_username(raw)
    with auth_connect() as con:
        found = con.execute(
            "SELECT id FROM accounts WHERE normalized_username=? OR id=? ORDER BY CASE WHEN normalized_username=? THEN 0 ELSE 1 END LIMIT 1",
            (normalized, raw, normalized),
        ).fetchone()
    if not found:
        raise LookupError(f"Account not found: {raw}")
    return set_account_role(str(found["id"]), role, actor_label=actor_label)


def reset_password_by_target(
    target: str,
    password: str,
    *,
    actor_label: str = "cli",
) -> dict:
    raw = (target or "").strip()
    if not raw:
        raise ValueError("Provide an account username or ID.")
    normalized = normalize_username(raw)
    with auth_connect() as con:
        found = con.execute(
            "SELECT id FROM accounts WHERE normalized_username=? OR id=? ORDER BY CASE WHEN normalized_username=? THEN 0 ELSE 1 END LIMIT 1",
            (normalized, raw, normalized),
        ).fetchone()
    if not found:
        raise LookupError(f"Account not found: {raw}")
    account_id = str(found["id"])
    reset_password(account_id, password)
    updated = account_by_id(account_id)
    if not updated:
        raise LookupError(f"Account not found: {raw}")
    # Host-level recovery assumes possible credential compromise, like a registry restore.
    with auth_connect() as con:
        profile_row = con.execute(
            "SELECT profile_id FROM accounts WHERE id=?", (account_id,)
        ).fetchone()
        if profile_row:
            now_revoke = iso(utc_now())
            con.execute(
                "UPDATE api_tokens SET revoked_at=COALESCE(revoked_at,?) WHERE profile_id=?",
                (now_revoke, profile_row["profile_id"]),
            )
            con.execute(
                "UPDATE feed_tokens SET revoked_at=COALESCE(revoked_at,?) WHERE profile_id=?",
                (now_revoke, profile_row["profile_id"]),
            )
    if profile_row:
        invalidate_auth_caches(profile_id=profile_row["profile_id"])
    resolved_actor = _sanitize_log_field(actor_label or "cli")
    target_label = (
        updated["username"]
        if updated["has_local_username"]
        else (updated["display_name"].strip() or updated["id"])
    )
    LOGGER.warning(
        "Reset account password actor=%s account_id=%s target=%s",
        resolved_actor,
        _sanitize_log_field(account_id),
        _sanitize_log_field(target_label),
    )
    return updated


def delete_account(
    account_id: str,
    *,
    actor_account_id: str | None = None,
    require_active_admin_actor: bool = False,
    allow_sole_admin_erasure: bool = False,
) -> dict:
    """Erase an account, its sessions/tokens, personal database, keys, and backups."""

    from . import backups
    from .database import erase_profile_database

    actor_id_log = (actor_account_id or "direct").replace("\r", "").replace("\n", "")
    actor_username = "direct"

    with auth_connect() as con:
        con.execute("PRAGMA secure_delete=ON")
        con.execute("BEGIN IMMEDIATE")
        target = con.execute(
            "SELECT * FROM accounts WHERE id=?", (account_id,)
        ).fetchone()
        if not target:
            con.rollback()
            raise LookupError("Account not found.")
        target_id = str(target["id"]).replace("\r", "").replace("\n", "")
        if target["role"] == "admin" and not allow_sole_admin_erasure:
            remaining_active_admins = con.execute(
                "SELECT COUNT(*) FROM accounts WHERE role='admin' AND status='active' AND id!=?",
                (target_id,),
            ).fetchone()[0]
            if remaining_active_admins == 0:
                con.rollback()
                raise ValueError("The installation must retain an active administrator")
        if actor_account_id is not None:
            actor = con.execute(
                "SELECT a.id,a.username,a.role,a.status,p.status AS profile_status "
                "FROM accounts a JOIN profiles p ON p.id=a.profile_id WHERE a.id=?",
                (actor_account_id,),
            ).fetchone()
            if (
                not actor
                or actor["status"] != "active"
                or actor["profile_status"] != "active"
                or (require_active_admin_actor and actor["role"] != "admin")
            ):
                con.rollback()
                raise PermissionError("Authentication required")
            actor_id_log = str(actor["id"]).replace("\r", "").replace("\n", "")
            actor_username = str(actor["username"]).replace("\r", "").replace("\n", "")
        profile_id = str(target["profile_id"])
        username = str(target["username"])
        target_has_local = bool(target["has_local_username"])
        target_display_name = str(target["display_name"] or "")
        normalized_username = str(target["normalized_username"])
        username_sha256 = hashlib.sha256(
            normalized_username.encode("utf-8")
        ).hexdigest()
        safe_username = username.replace("\r", "").replace("\n", "")
        safe_profile_id = profile_id.replace("\r", "").replace("\n", "")
        con.execute(
            "INSERT INTO auth_meta(key,value) VALUES(?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (
                f"{ERASURE_PENDING_PREFIX}{target_id}",
                json.dumps(
                    {
                        "account_id": target_id,
                        "profile_id": profile_id,
                        "username_sha256": username_sha256,
                    },
                    sort_keys=True,
                ),
            ),
        )
        con.execute(
            "UPDATE accounts SET status='disabled',auth_version=auth_version+1,"
            "updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (target_id,),
        )
        con.execute(
            "UPDATE profiles SET status='disabled' WHERE id=?",
            (profile_id,),
        )
        con.execute(
            "UPDATE auth_sessions SET revoked_at=COALESCE(revoked_at,CURRENT_TIMESTAMP) "
            "WHERE account_id=? AND revoked_at IS NULL",
            (target_id,),
        )
        con.execute(
            "UPDATE api_tokens SET revoked_at=COALESCE(revoked_at,CURRENT_TIMESTAMP) "
            "WHERE profile_id=? AND revoked_at IS NULL",
            (profile_id,),
        )
        con.execute(
            "UPDATE feed_tokens SET revoked_at=COALESCE(revoked_at,CURRENT_TIMESTAMP) "
            "WHERE profile_id=? AND revoked_at IS NULL",
            (profile_id,),
        )
        con.commit()
    invalidate_auth_caches(account_id=target_id, profile_id=profile_id)

    backups.record_pending_auth_backup_scrub(
        target_id, profile_id, normalized_username
    )
    tombstone_meta = (
        {
            "scrub_pending": True,
            "account_id": target_id,
            "profile_id": profile_id,
            "username_sha256": username_sha256,
        }
        if profile_id != "legacy"
        else None
    )

    try:
        erase_profile_database(profile_id, tombstone_metadata=tombstone_meta)
        backups.purge_profile_backups(profile_id)
    except Exception:
        LOGGER.warning(
            "audit action=delete_account_failed actor_id=%s actor_username=%s target_id=%s target_username=%s profile_id=%s",
            actor_id_log,
            actor_username,
            target_id,
            safe_username,
            safe_profile_id,
        )
        raise

    with backups._AUTH_BACKUP_LOCK:
        with auth_connect() as con:
            con.execute("PRAGMA secure_delete=ON")
            con.execute("BEGIN IMMEDIATE")
            con.execute(
                "DELETE FROM login_attempts WHERE normalized_username=?",
                (normalized_username,),
            )
            _clear_account_lockout_notices(con, normalized_username)
            con.execute("DELETE FROM accounts WHERE id=?", (target_id,))
            if profile_id != "legacy":
                con.execute("DELETE FROM profiles WHERE id=?", (profile_id,))
            else:
                con.execute(
                    "UPDATE profiles SET status='disabled',display_name='My profile' WHERE id='legacy'"
                )
                con.execute("DELETE FROM api_tokens WHERE profile_id='legacy'")
                con.execute("DELETE FROM feed_tokens WHERE profile_id='legacy'")
            con.execute(
                "DELETE FROM auth_meta WHERE key=?",
                (f"{ERASURE_PENDING_PREFIX}{target_id}",),
            )
            con.commit()
        _vacuum_auth_registry()
        invalidate_auth_caches(account_id=target_id, profile_id=profile_id)

        try:
            backups.complete_auth_backup_scrub(
                target_id,
                profile_id,
                normalized_username,
                username_sha256=username_sha256,
                create_snapshot=True,
            )
        except (backups.BackupError, OSError) as exc:
            backups._record_auth_backup_state(error=exc)
            LOGGER.exception(
                "Could not update identity-registry backup after account deletion; queued for retry"
            )

    LOGGER.info(
        "audit action=delete_account actor_id=%s actor_username=%s target_id=%s target_username=%s profile_id=%s",
        actor_id_log,
        actor_username,
        target_id,
        safe_username,
        safe_profile_id,
    )

    return {
        "deleted": True,
        "account_id": target_id,
        "profile_id": profile_id,
        "username": username,
        "has_local_username": target_has_local,
        "display_name": target_display_name,
    }


def recover_incomplete_account_erasures() -> int:
    """Finish any account deletions interrupted after Phase 1 or restored from snapshots."""

    from . import backups
    from .database import erase_profile_database, is_profile_tombstoned

    path = auth_path()
    if not path.is_file():
        return 0
    pending_account_ids = backups.pending_auth_backup_scrub_account_ids()
    with auth_connect() as con:
        candidates = [
            (str(row["id"]), str(row["profile_id"]))
            for row in con.execute(
                "SELECT id,profile_id FROM accounts WHERE status IN ('active','disabled')"
            )
        ]
        candidate_id_set = {account_id for account_id, _ in candidates}
        candidate_profile_set = {profile_id for _, profile_id in candidates}
        orphan_profiles = [
            str(row["id"])
            for row in con.execute("SELECT id FROM profiles WHERE id!='legacy'")
            if str(row["id"]) not in candidate_profile_set
        ]
        meta_keys = [
            str(row["key"])
            for row in con.execute(
                "SELECT key FROM auth_meta WHERE key LIKE ?",
                (f"{ERASURE_PENDING_PREFIX}%",),
            )
        ]
        stale_meta_keys: list[str] = []
        for meta_key in meta_keys:
            acct_id = meta_key.removeprefix(ERASURE_PENDING_PREFIX)
            if acct_id in candidate_id_set:
                pending_account_ids.add(acct_id)
            else:
                stale_meta_keys.append(meta_key)
        if stale_meta_keys:
            con.execute("PRAGMA secure_delete=ON")
            con.execute("BEGIN IMMEDIATE")
            for meta_key in stale_meta_keys:
                con.execute("DELETE FROM auth_meta WHERE key=?", (meta_key,))
            con.commit()
    completed = 0
    for account_id, profile_id in candidates:
        if account_id not in pending_account_ids and not is_profile_tombstoned(profile_id):
            continue
        try:
            delete_account(account_id, allow_sole_admin_erasure=True)
            completed += 1
        except LookupError:
            continue
        except Exception:
            LOGGER.warning("Could not finish an incomplete profile deletion")
    for profile_id in orphan_profiles:
        if not is_profile_tombstoned(profile_id):
            continue
        try:
            erase_profile_database(profile_id)
            backups.purge_profile_backups(profile_id)
            with backups._AUTH_BACKUP_LOCK, backups._profile_backup_lock(path):
                with auth_connect() as con:
                    con.execute("PRAGMA secure_delete=ON")
                    con.execute("BEGIN IMMEDIATE")
                    con.execute("DELETE FROM api_tokens WHERE profile_id=?", (profile_id,))
                    con.execute("DELETE FROM feed_tokens WHERE profile_id=?", (profile_id,))
                    con.execute("DELETE FROM profiles WHERE id=?", (profile_id,))
                    con.commit()
                _vacuum_auth_registry()
                invalidate_auth_caches(profile_id=profile_id)
            completed += 1
        except Exception:
            LOGGER.warning("Could not finish cleanup of tombstoned profile row")
    return completed


def reset_profile_history(profile_id: str | None = None) -> dict:
    from .database import reset_profile_history as _reset_profile_history

    return _reset_profile_history(profile_id)


def link_oidc_identity(account_id: str, issuer: str, subject: str, email: str = "") -> None:
    clean_email = email.strip()[:320]
    changed = False
    with auth_connect() as con:
        con.execute("BEGIN IMMEDIATE")
        existing = con.execute(
            "SELECT id, account_id, email FROM oidc_identities WHERE issuer=? AND subject=?",
            (issuer, subject),
        ).fetchone()
        if existing and existing["account_id"] != account_id:
            con.rollback()
            raise PermissionError("This identity is already linked to another account.")
        if existing:
            if clean_email and not str(existing["email"] or "").strip():
                con.execute(
                    "UPDATE oidc_identities SET email=? WHERE id=?",
                    (clean_email, existing["id"]),
                )
                changed = True
        else:
            con.execute(
                "INSERT INTO oidc_identities(account_id,issuer,subject,email) VALUES(?,?,?,?)",
                (account_id, issuer, subject, clean_email),
            )
            changed = True
    if changed:
        invalidate_auth_caches(account_id=account_id)


def auth_methods(account_id: str):
    with auth_connect() as con:
        account = con.execute("SELECT username,has_local_username,password_hash FROM accounts WHERE id=?", (account_id,)).fetchone()
        if not account:
            raise LookupError("Account not found.")
        identities = [dict(row) for row in con.execute(
            "SELECT id,issuer,email,created_at FROM oidc_identities WHERE account_id=? ORDER BY id",
            (account_id,),
        )]
        return {
            "password_enabled": bool(account["password_hash"]),
            "has_local_username": _row_has_local_username(account),
            "oidc_identities": identities,
        }


def unlink_oidc_identity(account_id: str, identity_id: int):
    with auth_connect() as con:
        con.execute("BEGIN IMMEDIATE")
        account = con.execute("SELECT username,has_local_username,password_hash FROM accounts WHERE id=?", (account_id,)).fetchone()
        identity = con.execute(
            "SELECT id FROM oidc_identities WHERE id=? AND account_id=?", (identity_id, account_id)
        ).fetchone()
        others = con.execute(
            "SELECT COUNT(*) FROM oidc_identities WHERE account_id=? AND id!=?", (account_id, identity_id)
        ).fetchone()[0]
        if not account or not identity:
            con.rollback()
            raise LookupError("Login method not found.")
        local_login_ready = bool(account["password_hash"]) and _row_has_local_username(account)
        if not local_login_ready and not others:
            con.rollback()
            raise ValueError("Add another login method before removing this one.")
        con.execute("DELETE FROM oidc_identities WHERE id=? AND account_id=?", (identity_id, account_id))


@dataclass(frozen=True)
class OidcIdentityResolution:
    status: str  # "active" | "disabled" | "unlinked"
    account: dict | None = None


def resolve_oidc_identity(issuer: str, subject: str) -> OidcIdentityResolution:
    from .database import is_profile_tombstoned

    with auth_connect() as con:
        found = con.execute(
            "SELECT a.*, p.status AS profile_status FROM oidc_identities i "
            "JOIN accounts a ON a.id=i.account_id "
            "JOIN profiles p ON p.id=a.profile_id "
            "WHERE i.issuer=? AND i.subject=?",
            (issuer, subject),
        ).fetchone()
        if not found:
            return OidcIdentityResolution(status="unlinked", account=None)
        if (
            found["status"] != "active"
            or found["profile_status"] != "active"
            or is_profile_tombstoned(str(found["profile_id"]))
        ):
            return OidcIdentityResolution(status="disabled", account=None)
        return OidcIdentityResolution(status="active", account=_account(found))


def account_for_oidc_identity(issuer: str, subject: str):
    resolution = resolve_oidc_identity(issuer, subject)
    return resolution.account if resolution.status == "active" else None


_PLACEHOLDER_OIDC_DISPLAY_NAMES: frozenset[str] = frozenset({"", "SSO user"})


def refresh_oidc_identity(
    issuer: str,
    subject: str,
    email: str = "",
    display_name: str = "",
) -> OidcIdentityResolution:
    from .database import is_profile_tombstoned

    clean_email = email.strip()[:320]
    clean_display = display_name.strip()[:160]
    if clean_display in _PLACEHOLDER_OIDC_DISPLAY_NAMES:
        clean_display = ""
    candidate_display = (clean_display or clean_email)[:160]
    mutated_account_id: str | None = None
    mutated_profile_id: str | None = None

    with auth_connect() as con:
        con.execute("BEGIN IMMEDIATE")
        found = con.execute(
            "SELECT a.*, p.status AS profile_status, p.display_name AS profile_display_name, "
            "i.id AS identity_id, i.email AS identity_email "
            "FROM oidc_identities i "
            "JOIN accounts a ON a.id=i.account_id "
            "JOIN profiles p ON p.id=a.profile_id "
            "WHERE i.issuer=? AND i.subject=?",
            (issuer, subject),
        ).fetchone()
        if not found:
            con.rollback()
            return OidcIdentityResolution(status="unlinked", account=None)
        profile_id = str(found["profile_id"])
        if (
            found["status"] != "active"
            or found["profile_status"] != "active"
            or is_profile_tombstoned(profile_id)
        ):
            con.rollback()
            return OidcIdentityResolution(status="disabled", account=None)

        stored_email = str(found["identity_email"] or "")
        email_changed = bool(clean_email) and stored_email != clean_email
        stored_account_display = str(found["display_name"] or "")
        account_display_changed = (
            bool(candidate_display)
            and stored_account_display.strip() in _PLACEHOLDER_OIDC_DISPLAY_NAMES
            and stored_account_display != candidate_display
        )
        stored_profile_display = str(found["profile_display_name"] or "")
        profile_display_changed = (
            bool(candidate_display)
            and stored_profile_display.strip() in _PLACEHOLDER_OIDC_DISPLAY_NAMES
            and stored_profile_display != candidate_display
        )

        if not (email_changed or account_display_changed or profile_display_changed):
            con.rollback()
            return OidcIdentityResolution(status="active", account=_account(found))

        if email_changed:
            con.execute(
                "UPDATE oidc_identities SET email=? WHERE id=?",
                (clean_email, found["identity_id"]),
            )
        if account_display_changed:
            con.execute(
                "UPDATE accounts SET display_name=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                (candidate_display, found["id"]),
            )
        if profile_display_changed:
            con.execute(
                "UPDATE profiles SET display_name=? WHERE id=?",
                (candidate_display, profile_id),
            )
        refreshed = con.execute("SELECT * FROM accounts WHERE id=?", (found["id"],)).fetchone()
        con.commit()
        mutated_account_id = str(found["id"])
        mutated_profile_id = profile_id
        account = _account(refreshed)

    invalidate_auth_caches(account_id=mutated_account_id, profile_id=mutated_profile_id)
    return OidcIdentityResolution(status="active", account=account)


def create_oidc_account(issuer: str, subject: str, email: str = "", display_name: str = ""):
    from .database import is_profile_tombstoned

    profile_id = uuid.uuid4().hex
    account_id = uuid.uuid4().hex
    clean_email = email.strip()[:320]
    clean_display = display_name.strip()[:160]
    if clean_display in _PLACEHOLDER_OIDC_DISPLAY_NAMES:
        clean_display = ""
    display = (clean_display or clean_email or "SSO user")[:160]
    stable_login = oidc_surrogate_username(issuer, subject)
    with auth_connect() as con:
        con.execute("BEGIN IMMEDIATE")
        existing = con.execute(
            "SELECT a.*,p.status profile_status FROM oidc_identities i "
            "JOIN accounts a ON a.id=i.account_id JOIN profiles p ON p.id=a.profile_id "
            "WHERE i.issuer=? AND i.subject=?", (issuer, subject)
        ).fetchone()
        if existing:
            con.rollback()
            if (
                existing["status"] != "active"
                or existing["profile_status"] != "active"
                or is_profile_tombstoned(str(existing["profile_id"]))
            ):
                raise PermissionError("This account is disabled.")
            return _account(existing)
        con.execute("INSERT INTO profiles(id,display_name) VALUES(?,?)", (profile_id, display))
        con.execute(
            "INSERT INTO accounts(id,profile_id,username,normalized_username,has_local_username,display_name,role,password_hash) "
            "VALUES(?,?,?,?,0,?,'user',NULL)",
            (account_id, profile_id, stable_login, stable_login, display),
        )
        con.execute(
            "INSERT INTO oidc_identities(account_id,issuer,subject,email) VALUES(?,?,?,?)",
            (account_id, issuer, subject, clean_email),
        )
        found = con.execute("SELECT * FROM accounts WHERE id=?", (account_id,)).fetchone()
        return _account(found)


def create_oidc_transaction(*, state: str, csrf: str, nonce: str, verifier: str,
                            purpose: str, account_id: str | None,
                            session_token: str | None = None):
    session_bound = purpose in {"link", "enroll"}
    if (purpose not in {"login", "link", "enroll"} or session_bound != bool(account_id)
            or session_bound != bool(session_token)):
        raise ValueError("Invalid identity transaction.")
    session_hash = hashlib.sha256(session_token.encode()).hexdigest() if session_token else None
    with auth_connect() as con:
        prune_expired_auth_transactions(con, iso(utc_now()))
        if con.execute("SELECT COUNT(*) FROM auth_transactions").fetchone()[0] >= 1000:
            raise RuntimeError("Too many pending SSO sign-ins")
        con.execute(
            "INSERT INTO auth_transactions(state_hash,csrf_hash,nonce,code_verifier,purpose,account_id,session_hash,expires_at) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (
                hashlib.sha256(state.encode()).hexdigest(),
                hashlib.sha256(csrf.encode()).hexdigest(), nonce, verifier,
                purpose, account_id, session_hash, iso(utc_now() + timedelta(minutes=10)),
            ),
        )


def consume_oidc_transaction(state: str, csrf: str, session_token: str | None = None):
    state_hash = hashlib.sha256(state.encode()).hexdigest()
    csrf_hash = hashlib.sha256(csrf.encode()).hexdigest()
    with auth_connect() as con:
        con.execute("BEGIN IMMEDIATE")
        found = con.execute(
            "SELECT * FROM auth_transactions WHERE state_hash=? AND csrf_hash=? "
            "AND COALESCE(julianday(expires_at) > julianday(?), 0)",
            (state_hash, csrf_hash, iso(utc_now())),
        ).fetchone()
        if not found:
            con.rollback()
            return None
        if found["purpose"] in {"link", "enroll"}:
            presented = hashlib.sha256(session_token.encode()).hexdigest() if session_token else ""
            if not found["session_hash"] or not hmac.compare_digest(found["session_hash"], presented):
                con.rollback()
                return None
        con.execute("DELETE FROM auth_transactions WHERE state_hash=?", (state_hash,))
        con.commit()
        return dict(found)


DEFAULT_API_TOKEN_SCOPE = "read"
ALLOWED_API_TOKEN_SCOPES: frozenset[str] = frozenset({"read", "read_write"})
DEFAULT_API_TOKEN_EXPIRATION = "90d"
API_TOKEN_EXPIRATION_PRESET_DAYS: dict[str, int | None] = {
    "7d": 7,
    "30d": 30,
    "90d": 90,
    "1y": 365,
    "never": None,
}
MIN_CUSTOM_API_TOKEN_DAYS = 1
MAX_CUSTOM_API_TOKEN_DAYS = 366
_UNSET = object()


def validate_api_token_scope(scope: str | None) -> str:
    if scope is None:
        return DEFAULT_API_TOKEN_SCOPE
    clean = str(scope).strip()
    if clean not in ALLOWED_API_TOKEN_SCOPES:
        raise ValueError("Token scope must be 'read' or 'read_write'.")
    return clean


def is_api_token_expired(expires_at: str | None, *, now: datetime | None = None) -> bool:
    if expires_at is None:
        return False
    cleaned = str(expires_at).strip()
    if not cleaned:
        return True
    try:
        parsed = datetime.fromisoformat(cleaned.replace(" ", "T").replace("Z", "+00:00"))
    except ValueError:
        return True
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    else:
        parsed = parsed.astimezone(UTC)
    ref_now = utc_now() if now is None else (
        now.replace(tzinfo=UTC) if now.tzinfo is None else now.astimezone(UTC)
    )
    return parsed <= ref_now


def resolve_api_token_expires_at(
    *,
    expiration: str | None = None,
    expires_at: str | None | object = _UNSET,
    now: datetime | None = None,
) -> str | None:
    ref_now = utc_now() if now is None else (
        now.replace(tzinfo=UTC) if now.tzinfo is None else now.astimezone(UTC)
    )
    has_explicit_expires = expires_at is not _UNSET
    clean_preset = (
        expiration.strip()
        if isinstance(expiration, str) and expiration.strip()
        else None
    )
    if clean_preset is None and not has_explicit_expires:
        return iso(ref_now + timedelta(days=90))
    if clean_preset in API_TOKEN_EXPIRATION_PRESET_DAYS:
        if has_explicit_expires and expires_at is not None and str(expires_at).strip():
            raise ValueError(
                "Preset token expirations cannot also specify a custom expiration date."
            )
        days = API_TOKEN_EXPIRATION_PRESET_DAYS[clean_preset]
        return None if days is None else iso(ref_now + timedelta(days=days))
    if clean_preset is None and has_explicit_expires and expires_at is None:
        return None
    if clean_preset not in (None, "custom"):
        raise ValueError("Choose a valid token expiration preset.")
    if (
        not has_explicit_expires
        or expires_at is None
        or not isinstance(expires_at, str)
        or not expires_at.strip()
    ):
        raise ValueError("Choose a custom expiration date between 1 and 366 days from today.")
    raw_expires = expires_at.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw_expires):
        try:
            parsed_date = date.fromisoformat(raw_expires)
        except ValueError as exc:
            raise ValueError(
                "Choose a custom expiration date between 1 and 366 days from today."
            ) from exc
        delta_days = (parsed_date - ref_now.date()).days
        if delta_days < MIN_CUSTOM_API_TOKEN_DAYS or delta_days > MAX_CUSTOM_API_TOKEN_DAYS:
            raise ValueError(
                "Choose a custom expiration date between 1 and 366 days from today."
            )
        return iso(
            datetime(
                parsed_date.year,
                parsed_date.month,
                parsed_date.day,
                23,
                59,
                59,
                tzinfo=UTC,
            )
        )
    try:
        parsed_dt = datetime.fromisoformat(
            raw_expires.replace(" ", "T").replace("Z", "+00:00")
        )
    except ValueError as exc:
        raise ValueError(
            "Choose a custom expiration date between 1 and 366 days from today."
        ) from exc
    if parsed_dt.tzinfo is None:
        parsed_dt = parsed_dt.replace(tzinfo=UTC)
    else:
        parsed_dt = parsed_dt.astimezone(UTC)
    min_dt = ref_now + timedelta(days=MIN_CUSTOM_API_TOKEN_DAYS) - timedelta(minutes=1)
    max_dt = ref_now + timedelta(
        days=MAX_CUSTOM_API_TOKEN_DAYS, hours=23, minutes=59, seconds=59
    )
    if parsed_dt < min_dt or parsed_dt > max_dt:
        raise ValueError(
            "Choose a custom expiration date between 1 and 366 days from today."
        )
    return iso(parsed_dt)


def create_profile_api_token(
    profile_id: str,
    name: str,
    *,
    scope: str = DEFAULT_API_TOKEN_SCOPE,
    expiration: str | None = None,
    expires_at: str | None | object = _UNSET,
    now: datetime | None = None,
):
    clean_name = name.strip()
    if not clean_name or len(clean_name) > 120:
        raise ValueError("Token name must contain 1 to 120 characters.")
    clean_scope = validate_api_token_scope(scope)
    resolved_expires_at = resolve_api_token_expires_at(
        expiration=expiration,
        expires_at=expires_at,
        now=now,
    )
    raw = generate_api_token()
    with auth_connect() as con:
        cursor = con.execute(
            "INSERT INTO api_tokens(profile_id,name,token_prefix,token_hash,scope,expires_at) "
            "VALUES(?,?,?,?,?,?)",
            (
                profile_id,
                clean_name,
                token_prefix(raw),
                hash_api_token(raw),
                clean_scope,
                resolved_expires_at,
            ),
        )
        found = con.execute(
            "SELECT id,name,token_prefix,scope,expires_at,created_at,last_used_at,revoked_at "
            "FROM api_tokens WHERE id=?",
            (cursor.lastrowid,),
        ).fetchone()
    return {**dict(found), "token": raw}


def list_profile_api_tokens(profile_id: str):
    with auth_connect() as con:
        return [
            dict(row)
            for row in con.execute(
                "SELECT id,name,token_prefix,scope,expires_at,created_at,last_used_at,revoked_at "
                "FROM api_tokens "
                "WHERE profile_id=? AND revoked_at IS NULL "
                "ORDER BY created_at DESC,id DESC",
                (profile_id,),
            )
        ]


def revoke_profile_api_token(profile_id: str, token_id: int):
    now_iso = iso(utc_now())
    with auth_connect() as con:
        changed = con.execute(
            "UPDATE api_tokens SET revoked_at=COALESCE(revoked_at,?) "
            "WHERE id=? AND profile_id=?", (now_iso, token_id, profile_id)
        ).rowcount
    if not changed:
        raise LookupError("API token not found.")
    invalidate_auth_caches(profile_id=profile_id, token_id=token_id)


_ACTIVE_TOKEN_QUERY = (
    "SELECT t.id,t.name,t.profile_id,t.token_hash,t.scope,t.expires_at,a.id AS account_id "
    "FROM api_tokens t "
    "JOIN profiles p ON p.id=t.profile_id "
    "LEFT JOIN accounts a ON a.profile_id=p.id "
    "WHERE t.token_hash=? AND t.revoked_at IS NULL "
    "AND (t.expires_at IS NULL OR COALESCE(julianday(t.expires_at) > julianday(?), 0)) "
    "AND p.status='active' AND COALESCE(a.status,'active')='active'"
)

_ACTIVE_PREFIX_QUERY = (
    "SELECT 1 FROM api_tokens "
    "WHERE token_prefix=? AND revoked_at IS NULL "
    "AND (expires_at IS NULL OR COALESCE(julianday(expires_at) > julianday(?), 0)) "
    "LIMIT 1"
)


def authenticate_api_token(token: str):
    """Verify a personal API token against live registry state.

    Verified PBKDF2 digests are cached in memory by ``HMAC-SHA256`` so repeat
    requests avoid recomputing the 600,000-iteration derivation, while every
    call still queries ``auth.sqlite3`` to enforce immediate token revocation,
    token expiration, active profile status, and active owning-account status
    (when an account exists for the profile).
    """
    if not is_valid_api_token_format(token):
        return None
    now_dt = utc_now()
    now_iso = iso(now_dt)
    cache_key = _token_cache_key(token)
    cached = _get_cached_token_digest(cache_key)
    current_hash: str | None = cached.token_hash if cached is not None else None
    legacy_hash: str | None = None

    if cached is not None and current_hash is not None:
        if is_api_token_expired(cached.expires_at, now=now_dt):
            invalidate_auth_caches(
                cache_key=cache_key,
                token_id=cached.token_id,
                profile_id=cached.profile_id,
            )
            return None
        with auth_connect() as con:
            found = con.execute(_ACTIVE_TOKEN_QUERY, (current_hash, now_iso)).fetchone()
            if found is not None:
                return _complete_api_token_auth(
                    con,
                    found=found,
                    cache_key=cache_key,
                    resolved_hash=current_hash,
                    expected_hash=current_hash,
                    needs_upgrade=False,
                    now_iso=now_iso,
                )
            invalidate_auth_caches(
                cache_key=cache_key,
                token_id=cached.token_id,
                profile_id=cached.profile_id,
            )
            if (
                con.execute(
                    "SELECT 1 FROM api_tokens WHERE token_hash=? LIMIT 1",
                    (current_hash,),
                ).fetchone()
                is not None
            ):
                return None
            legacy_candidate = legacy_hash_api_token(token)
            has_legacy = (
                con.execute(_ACTIVE_TOKEN_QUERY, (legacy_candidate, now_iso)).fetchone()
                is not None
            )
            has_active_prefix = (
                con.execute(_ACTIVE_PREFIX_QUERY, (token_prefix(token), now_iso)).fetchone()
                is not None
            )
            if not has_legacy and not has_active_prefix:
                return None
            current_hash = None

    current_hash = hash_api_token(token)
    legacy_hash = legacy_hash_api_token(token)
    should_check_fallback = False

    with auth_connect() as con:
        found = con.execute(_ACTIVE_TOKEN_QUERY, (current_hash, now_iso)).fetchone()
        needs_upgrade = False
        expected_hash = current_hash
        if found is None:
            found = con.execute(_ACTIVE_TOKEN_QUERY, (legacy_hash, now_iso)).fetchone()
            if found is not None:
                expected_hash = legacy_hash
                needs_upgrade = legacy_hash != current_hash
            else:
                # A concurrent legacy upgrade may have committed between the two
                # lookups, so look for the upgraded hash once more before failing.
                found = con.execute(_ACTIVE_TOKEN_QUERY, (current_hash, now_iso)).fetchone()
                if found is None:
                    if (
                        con.execute(
                            "SELECT 1 FROM api_tokens WHERE token_hash=? LIMIT 1",
                            (current_hash,),
                        ).fetchone()
                        is not None
                    ):
                        return None
                    should_check_fallback = (
                        con.execute(
                            _ACTIVE_PREFIX_QUERY, (token_prefix(token), now_iso)
                        ).fetchone()
                        is not None
                    )
                    if not should_check_fallback:
                        return None
        if found is not None:
            return _complete_api_token_auth(
                con,
                found=found,
                cache_key=cache_key,
                resolved_hash=current_hash,
                expected_hash=expected_hash,
                needs_upgrade=needs_upgrade,
                now_iso=now_iso,
            )

    fallback_hashes = fallback_api_token_hashes(token)
    if not fallback_hashes:
        return None
    with auth_connect() as con:
        found = con.execute(_ACTIVE_TOKEN_QUERY, (current_hash, now_iso)).fetchone()
        expected_hash = current_hash
        needs_upgrade = False
        if found is None:
            for candidate_hash in fallback_hashes:
                found = con.execute(_ACTIVE_TOKEN_QUERY, (candidate_hash, now_iso)).fetchone()
                if found is not None:
                    expected_hash = candidate_hash
                    needs_upgrade = candidate_hash != current_hash
                    break
            if found is None:
                found = con.execute(_ACTIVE_TOKEN_QUERY, (current_hash, now_iso)).fetchone()
                if found is None:
                    return None
        return _complete_api_token_auth(
            con,
            found=found,
            cache_key=cache_key,
            resolved_hash=current_hash,
            expected_hash=expected_hash,
            needs_upgrade=needs_upgrade,
            now_iso=now_iso,
        )


def _complete_api_token_auth(
    con: sqlite3.Connection,
    *,
    found: sqlite3.Row,
    cache_key: str,
    resolved_hash: str,
    expected_hash: str,
    needs_upgrade: bool,
    now_iso: str,
) -> dict | None:
    from .database import is_profile_tombstoned

    if is_profile_tombstoned(str(found["profile_id"])):
        invalidate_auth_caches(
            cache_key=cache_key,
            token_id=int(found["id"]),
            profile_id=found["profile_id"],
        )
        return None
    con.execute("BEGIN IMMEDIATE")
    if needs_upgrade:
        updated = con.execute(
            "UPDATE api_tokens SET token_hash=?,last_used_at=CURRENT_TIMESTAMP "
            "WHERE id=? AND token_hash=? AND revoked_at IS NULL "
            "AND (expires_at IS NULL OR COALESCE(julianday(expires_at) > julianday(?), 0)) "
            "AND EXISTS ("
            "SELECT 1 FROM profiles p LEFT JOIN accounts a ON a.profile_id=p.id "
            "WHERE p.id=? AND p.status='active' AND COALESCE(a.status,'active')='active'"
            ")",
            (resolved_hash, found["id"], expected_hash, now_iso, found["profile_id"]),
        ).rowcount
        if not updated:
            # Another caller may have completed the identical legacy upgrade
            # between the read SELECT and BEGIN IMMEDIATE.
            updated = con.execute(
                "UPDATE api_tokens SET last_used_at=CURRENT_TIMESTAMP "
                "WHERE id=? AND token_hash=? AND revoked_at IS NULL "
                "AND (expires_at IS NULL OR COALESCE(julianday(expires_at) > julianday(?), 0)) "
                "AND EXISTS ("
                "SELECT 1 FROM profiles p LEFT JOIN accounts a ON a.profile_id=p.id "
                "WHERE p.id=? AND p.status='active' AND COALESCE(a.status,'active')='active'"
                ")",
                (found["id"], resolved_hash, now_iso, found["profile_id"]),
            ).rowcount
    else:
        updated = con.execute(
            "UPDATE api_tokens SET last_used_at=CURRENT_TIMESTAMP "
            "WHERE id=? AND token_hash=? AND revoked_at IS NULL "
            "AND (expires_at IS NULL OR COALESCE(julianday(expires_at) > julianday(?), 0)) "
            "AND EXISTS ("
            "SELECT 1 FROM profiles p LEFT JOIN accounts a ON a.profile_id=p.id "
            "WHERE p.id=? AND p.status='active' AND COALESCE(a.status,'active')='active'"
            ")",
            (found["id"], expected_hash, now_iso, found["profile_id"]),
        ).rowcount
    if not updated:
        con.rollback()
        invalidate_auth_caches(
            cache_key=cache_key,
            token_id=int(found["id"]),
            profile_id=found["profile_id"],
        )
        return None
    account_id = found["account_id"]
    if account_id is None:
        owner = con.execute(
            "SELECT id FROM accounts WHERE profile_id=?", (found["profile_id"],)
        ).fetchone()
        account_id = owner["id"] if owner is not None else None
    con.commit()
    token_scope = (
        found["scope"]
        if found["scope"] in ALLOWED_API_TOKEN_SCOPES
        else "read_write"
    )
    token_expires_at = found["expires_at"]
    _store_cached_token_digest(
        cache_key,
        _CachedTokenDigest(
            token_hash=resolved_hash,
            token_id=int(found["id"]),
            profile_id=found["profile_id"],
            account_id=account_id,
            scope=token_scope,
            expires_at=token_expires_at,
        ),
    )
    return {
        "id": found["id"],
        "name": found["name"],
        "profile_id": found["profile_id"],
        "token_hash": resolved_hash,
        "scope": token_scope,
        "expires_at": token_expires_at,
    }


def create_profile_feed_token(
    profile_id: str,
    name: str,
    *,
    expiration: str | None = None,
    expires_at: str | None | object = _UNSET,
    now: datetime | None = None,
) -> dict:
    clean_name = name.strip()
    if not clean_name or len(clean_name) > 120:
        raise ValueError("Feed token name must contain 1 to 120 characters.")
    resolved_expiration = (
        "never" if expiration is None and expires_at is _UNSET else expiration
    )
    resolved_expires_at = resolve_api_token_expires_at(
        expiration=resolved_expiration,
        expires_at=expires_at,
        now=now,
    )
    raw = generate_feed_token()
    with auth_connect() as con:
        cursor = con.execute(
            "INSERT INTO feed_tokens(profile_id,name,token_prefix,token_hash,expires_at) "
            "VALUES(?,?,?,?,?)",
            (
                profile_id,
                clean_name,
                token_prefix(raw),
                hash_api_token(raw),
                resolved_expires_at,
            ),
        )
        found = con.execute(
            "SELECT id,name,token_prefix,expires_at,created_at,last_used_at,revoked_at "
            "FROM feed_tokens WHERE id=?",
            (cursor.lastrowid,),
        ).fetchone()
    return {**dict(found), "token": raw}


def list_profile_feed_tokens(profile_id: str) -> list[dict]:
    with auth_connect() as con:
        return [
            dict(row)
            for row in con.execute(
                "SELECT id,name,token_prefix,expires_at,created_at,last_used_at,revoked_at "
                "FROM feed_tokens "
                "WHERE profile_id=? AND revoked_at IS NULL "
                "ORDER BY created_at DESC,id DESC",
                (profile_id,),
            )
        ]


def revoke_profile_feed_token(profile_id: str, token_id: int) -> None:
    now_iso = iso(utc_now())
    with auth_connect() as con:
        changed = con.execute(
            "UPDATE feed_tokens SET revoked_at=COALESCE(revoked_at,?) "
            "WHERE id=? AND profile_id=?",
            (now_iso, token_id, profile_id),
        ).rowcount
    if not changed:
        raise LookupError("Feed token not found.")
    invalidate_auth_caches(profile_id=profile_id, feed_token_id=token_id)


_ACTIVE_FEED_TOKEN_QUERY = (
    "SELECT t.id,t.name,t.profile_id,t.token_hash,t.expires_at,a.id AS account_id "
    "FROM feed_tokens t "
    "JOIN profiles p ON p.id=t.profile_id "
    "LEFT JOIN accounts a ON a.profile_id=p.id "
    "WHERE t.token_hash=? AND t.revoked_at IS NULL "
    "AND (t.expires_at IS NULL OR COALESCE(julianday(t.expires_at) > julianday(?), 0)) "
    "AND p.status='active' AND COALESCE(a.status,'active')='active'"
)

_ACTIVE_FEED_PREFIX_QUERY = (
    "SELECT 1 FROM feed_tokens "
    "WHERE token_prefix=? AND revoked_at IS NULL "
    "AND (expires_at IS NULL OR COALESCE(julianday(expires_at) > julianday(?), 0)) "
    "LIMIT 1"
)


def authenticate_feed_token(token: str) -> dict | None:
    """Verify a revocable Atom feed token against live registry state."""
    if not is_valid_feed_token_format(token):
        return None
    now_dt = utc_now()
    now_iso = iso(now_dt)
    cache_key = _token_cache_key(token)
    cached = _get_cached_feed_token_digest(cache_key)
    current_hash: str | None = cached.token_hash if cached is not None else None

    if cached is not None and current_hash is not None:
        if is_api_token_expired(cached.expires_at, now=now_dt):
            invalidate_auth_caches(
                cache_key=cache_key,
                feed_token_id=cached.token_id,
                profile_id=cached.profile_id,
            )
            return None
        with auth_connect() as con:
            found = con.execute(
                _ACTIVE_FEED_TOKEN_QUERY, (current_hash, now_iso)
            ).fetchone()
            if found is not None:
                return _complete_feed_token_auth(
                    con,
                    found=found,
                    cache_key=cache_key,
                    resolved_hash=current_hash,
                    expected_hash=current_hash,
                    needs_upgrade=False,
                    now_iso=now_iso,
                )
            invalidate_auth_caches(
                cache_key=cache_key,
                feed_token_id=cached.token_id,
                profile_id=cached.profile_id,
            )
            if (
                con.execute(
                    "SELECT 1 FROM feed_tokens WHERE token_hash=? LIMIT 1",
                    (current_hash,),
                ).fetchone()
                is not None
            ):
                return None
            has_active_prefix = (
                con.execute(
                    _ACTIVE_FEED_PREFIX_QUERY, (token_prefix(token), now_iso)
                ).fetchone()
                is not None
            )
            if not has_active_prefix:
                return None

    current_hash = hash_api_token(token)
    should_check_fallback = False

    with auth_connect() as con:
        found = con.execute(
            _ACTIVE_FEED_TOKEN_QUERY, (current_hash, now_iso)
        ).fetchone()
        if found is None:
            if (
                con.execute(
                    "SELECT 1 FROM feed_tokens WHERE token_hash=? LIMIT 1",
                    (current_hash,),
                ).fetchone()
                is not None
            ):
                return None
            should_check_fallback = (
                con.execute(
                    _ACTIVE_FEED_PREFIX_QUERY, (token_prefix(token), now_iso)
                ).fetchone()
                is not None
            )
            if not should_check_fallback:
                return None
        else:
            return _complete_feed_token_auth(
                con,
                found=found,
                cache_key=cache_key,
                resolved_hash=current_hash,
                expected_hash=current_hash,
                needs_upgrade=False,
                now_iso=now_iso,
            )

    fallback_hashes = fallback_api_token_hashes(token)
    if not fallback_hashes:
        return None
    with auth_connect() as con:
        found = con.execute(
            _ACTIVE_FEED_TOKEN_QUERY, (current_hash, now_iso)
        ).fetchone()
        expected_hash = current_hash
        needs_upgrade = False
        if found is None:
            for candidate_hash in fallback_hashes:
                found = con.execute(
                    _ACTIVE_FEED_TOKEN_QUERY, (candidate_hash, now_iso)
                ).fetchone()
                if found is not None:
                    expected_hash = candidate_hash
                    needs_upgrade = candidate_hash != current_hash
                    break
            if found is None:
                found = con.execute(
                    _ACTIVE_FEED_TOKEN_QUERY, (current_hash, now_iso)
                ).fetchone()
                if found is None:
                    return None
        return _complete_feed_token_auth(
            con,
            found=found,
            cache_key=cache_key,
            resolved_hash=current_hash,
            expected_hash=expected_hash,
            needs_upgrade=needs_upgrade,
            now_iso=now_iso,
        )


def _complete_feed_token_auth(
    con: sqlite3.Connection,
    *,
    found: sqlite3.Row,
    cache_key: str,
    resolved_hash: str,
    expected_hash: str,
    needs_upgrade: bool,
    now_iso: str,
) -> dict | None:
    from .database import is_profile_tombstoned

    if is_profile_tombstoned(str(found["profile_id"])):
        invalidate_auth_caches(
            cache_key=cache_key,
            feed_token_id=int(found["id"]),
            profile_id=found["profile_id"],
        )
        return None
    con.execute("BEGIN IMMEDIATE")
    if needs_upgrade:
        updated = con.execute(
            "UPDATE feed_tokens SET token_hash=?,last_used_at=CURRENT_TIMESTAMP "
            "WHERE id=? AND token_hash=? AND revoked_at IS NULL "
            "AND (expires_at IS NULL OR COALESCE(julianday(expires_at) > julianday(?), 0)) "
            "AND EXISTS ("
            "SELECT 1 FROM profiles p LEFT JOIN accounts a ON a.profile_id=p.id "
            "WHERE p.id=? AND p.status='active' AND COALESCE(a.status,'active')='active'"
            ")",
            (resolved_hash, found["id"], expected_hash, now_iso, found["profile_id"]),
        ).rowcount
        if not updated:
            updated = con.execute(
                "UPDATE feed_tokens SET last_used_at=CURRENT_TIMESTAMP "
                "WHERE id=? AND token_hash=? AND revoked_at IS NULL "
                "AND (expires_at IS NULL OR COALESCE(julianday(expires_at) > julianday(?), 0)) "
                "AND EXISTS ("
                "SELECT 1 FROM profiles p LEFT JOIN accounts a ON a.profile_id=p.id "
                "WHERE p.id=? AND p.status='active' AND COALESCE(a.status,'active')='active'"
                ")",
                (found["id"], resolved_hash, now_iso, found["profile_id"]),
            ).rowcount
    else:
        updated = con.execute(
            "UPDATE feed_tokens SET last_used_at=CURRENT_TIMESTAMP "
            "WHERE id=? AND token_hash=? AND revoked_at IS NULL "
            "AND (expires_at IS NULL OR COALESCE(julianday(expires_at) > julianday(?), 0)) "
            "AND EXISTS ("
            "SELECT 1 FROM profiles p LEFT JOIN accounts a ON a.profile_id=p.id "
            "WHERE p.id=? AND p.status='active' AND COALESCE(a.status,'active')='active'"
            ")",
            (found["id"], expected_hash, now_iso, found["profile_id"]),
        ).rowcount
    if not updated:
        con.rollback()
        invalidate_auth_caches(
            cache_key=cache_key,
            feed_token_id=int(found["id"]),
            profile_id=found["profile_id"],
        )
        return None
    account_id = found["account_id"]
    if account_id is None:
        owner = con.execute(
            "SELECT id FROM accounts WHERE profile_id=?", (found["profile_id"],)
        ).fetchone()
        account_id = owner["id"] if owner is not None else None
    con.commit()
    token_expires_at = found["expires_at"]
    _store_cached_feed_token_digest(
        cache_key,
        _CachedTokenDigest(
            token_hash=resolved_hash,
            token_id=int(found["id"]),
            profile_id=found["profile_id"],
            account_id=account_id,
            scope="read",
            expires_at=token_expires_at,
        ),
    )
    return {
        "id": found["id"],
        "name": found["name"],
        "profile_id": found["profile_id"],
        "token_hash": resolved_hash,
        "expires_at": token_expires_at,
    }


def migrate_legacy_api_tokens(legacy_rows: list[dict]):
    with auth_connect() as con:
        con.execute("BEGIN IMMEDIATE")
        if con.execute("SELECT 1 FROM auth_meta WHERE key='legacy_api_tokens_migrated'").fetchone():
            con.rollback()
            return
        for token in legacy_rows:
            raw_scope = token.get("scope")
            migrated_scope = (
                raw_scope if raw_scope in ALLOWED_API_TOKEN_SCOPES else "read_write"
            )
            con.execute(
                "INSERT OR IGNORE INTO api_tokens("
                "id,profile_id,name,token_prefix,token_hash,scope,expires_at,created_at,last_used_at,revoked_at"
                ") VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    token["id"],
                    "legacy",
                    token["name"],
                    token["token_prefix"],
                    token["token_hash"],
                    migrated_scope,
                    token.get("expires_at"),
                    token["created_at"],
                    token["last_used_at"],
                    token["revoked_at"],
                ),
            )
        con.execute(
            "INSERT INTO auth_meta(key,value) VALUES('legacy_api_tokens_migrated','1') "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value"
        )
        con.commit()


def account_count() -> int:
    with auth_connect() as con:
        return int(con.execute("SELECT COUNT(*) FROM accounts").fetchone()[0])


def profile_ids(active_only: bool = True) -> list[str]:
    with auth_connect() as con:
        where = "WHERE status='active'" if active_only else ""
        return [row[0] for row in con.execute(f"SELECT id FROM profiles {where} ORDER BY created_at,id")]


def disabled_profile_ids() -> list[str]:
    with auth_connect() as con:
        return [
            row[0]
            for row in con.execute(
                "SELECT id FROM profiles WHERE status='disabled' ORDER BY created_at,id"
            )
        ]


def profiles_journal_summary(*, include_recovery_hold: bool = True) -> list[dict]:
    from .backups import _profile_id_from_profiles_entry
    from .database import is_profile_tombstoned
    from .tenancy import profile_database_path

    rows: list[dict] = []
    seen_ids: set[str] = set()
    if auth_path().is_file():
        with auth_connect() as con:
            query_rows = con.execute(
                "SELECT p.id AS profile_id, p.display_name AS profile_display_name, p.status AS profile_status, "
                "a.id AS account_id, a.username AS username, a.display_name AS account_display_name, a.status AS account_status "
                "FROM profiles p LEFT JOIN accounts a ON a.profile_id = p.id "
                "ORDER BY CASE WHEN p.id='legacy' THEN 0 ELSE 1 END, p.created_at, p.id"
            ).fetchall()
        for row in query_rows:
            pid = str(row["profile_id"])
            if pid in seen_ids:
                continue
            seen_ids.add(pid)
            if row["profile_status"] == "deleted":
                continue
            try:
                if pid != "legacy" and is_profile_tombstoned(pid):
                    continue
            except ValueError:
                pass
            entry = {
                "profile_id": pid,
                "profile_display_name": str(row["profile_display_name"] or ""),
                "profile_status": str(row["profile_status"] or "active"),
                "account_id": str(row["account_id"]) if row["account_id"] else None,
                "username": str(row["username"]) if row["username"] else None,
                "account_display_name": str(row["account_display_name"]) if row["account_display_name"] else None,
                "account_status": str(row["account_status"]) if row["account_status"] else None,
                "has_restore_journal": _safe_has_restore_journal(pid),
            }
            if include_recovery_hold:
                entry["has_recovery_hold"] = _safe_has_recovery_hold(pid)
            rows.append(entry)
    if "legacy" not in seen_ids:
        legacy_entry = {
            "profile_id": "legacy",
            "profile_display_name": "My profile",
            "profile_status": "active",
            "account_id": None,
            "username": None,
            "account_display_name": None,
            "account_status": None,
            "has_restore_journal": _safe_has_restore_journal("legacy"),
        }
        if include_recovery_hold:
            legacy_entry["has_recovery_hold"] = _safe_has_recovery_hold("legacy")
        rows.insert(0, legacy_entry)
        seen_ids.add("legacy")
    unattached_ids: set[str] = set()
    profiles_dir = Path(settings.db).parent / "profiles"
    if profiles_dir.is_dir() and not profiles_dir.is_symlink():
        try:
            for entry in profiles_dir.iterdir():
                if entry.is_symlink() or not entry.is_file():
                    continue
                pid = _profile_id_from_profiles_entry(entry.name)
                if pid and pid not in seen_ids:
                    unattached_ids.add(pid)
        except OSError:
            pass
    if include_recovery_hold:
        configured_backup = str(settings.backup_dir or "").strip()
        backup_base = (
            Path(configured_backup)
            if configured_backup
            else Path(settings.db).parent / "backups"
        )
        if backup_base.is_dir() and not backup_base.is_symlink():
            try:
                for entry in backup_base.iterdir():
                    if entry.is_symlink() or not entry.is_dir():
                        continue
                    if re.fullmatch(r"[0-9a-f]{32}", entry.name) and entry.name not in seen_ids:
                        unattached_ids.add(entry.name)
            except OSError:
                pass
    for pid in sorted(unattached_ids):
        try:
            if is_profile_tombstoned(pid):
                continue
        except ValueError:
            continue
        has_journal = _safe_has_restore_journal(pid)
        has_hold = _safe_has_recovery_hold(pid) if include_recovery_hold else False
        if not has_journal and not has_hold and not profile_database_path(pid).is_file():
            continue
        seen_ids.add(pid)
        unattached_entry = {
            "profile_id": pid,
            "profile_display_name": "",
            "profile_status": "unattached",
            "account_id": None,
            "username": None,
            "account_display_name": None,
            "account_status": None,
            "has_restore_journal": has_journal,
        }
        if include_recovery_hold:
            unattached_entry["has_recovery_hold"] = has_hold
        rows.append(unattached_entry)
    return rows
