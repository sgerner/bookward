import base64
import logging
import os
import re
import tempfile
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from .config import (
    FERNET_KEY_VALIDATION_MESSAGE,
    configured_secret_key,
    settings,
    validate_fernet_secret_key,
)
from .registry_keys import (
    AUTH_REGISTRY_KEY_FILENAME,
    auth_registry_key_path,
    clear_auth_registry_key_cache,
    ensure_auth_registry_key_file,
    fallback_auth_registry_keys,
    get_auth_registry_key,
    migrate_auth_registry_key as _migrate_auth_registry_key,
    read_valid_fernet_key,
    register_cache_mirror,
)
from .tenancy import ProfileDeletedError, current_profile_id, profile_database_path

LOGGER = logging.getLogger(__name__)
_AUTH_REGISTRY_KEY_CACHE: tuple[tuple[str, int, int, int, int, int], bytes] | None = None
_PROFILE_HKDF_SALT = b"bookward-profile-fernet-v1"


class SecretDecryptionError(InvalidToken, RuntimeError):
    """Raised when a stored secret token cannot be decrypted by active or fallback keys."""


def _sync_registry_cache_mirror(
    entry: tuple[tuple[str, int, int, int, int, int], bytes] | None,
) -> None:
    global _AUTH_REGISTRY_KEY_CACHE
    _AUTH_REGISTRY_KEY_CACHE = entry


register_cache_mirror(_sync_registry_cache_mirror)


def root_profile_key_path() -> Path:
    """Return the generated key-file path for the legacy profile."""
    return Path(settings.db).with_name("secret.key")


def validate_startup_secret_key() -> None:
    """Validate AFTERWORD_SECRET_KEY before accepting requests."""
    configured_secret_key()
    if settings.secret_key:
        validate_fernet_secret_key(settings.secret_key)


def derive_profile_key(root_fernet_key: bytes, profile_id: str) -> bytes:
    """Derive a deterministic Fernet key for a secondary profile via HKDF-SHA256."""
    try:
        Fernet(root_fernet_key)
        raw_material = base64.urlsafe_b64decode(root_fernet_key)
    except (TypeError, ValueError):
        raise ValueError(FERNET_KEY_VALIDATION_MESSAGE) from None
    if not profile_id or profile_id == "legacy":
        return root_fernet_key
    if not re.fullmatch(r"[0-9a-f]{32}", profile_id):
        raise ValueError("Invalid profile identifier")
    derived = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=_PROFILE_HKDF_SALT,
        info=f"profile:{profile_id}".encode("utf-8"),
    ).derive(raw_material)
    return base64.urlsafe_b64encode(derived)


def installation_key_path() -> Path:
    """Return the generated key path for the active profile.

    The legacy profile keeps the pre-profile ``secret.key`` location so an
    upgrade can still decrypt existing secrets. Additional profiles have a
    distinct key beside their database.
    """
    profile_id = current_profile_id()
    database = Path(settings.db)
    if profile_id and profile_id != "legacy":
        if not re.fullmatch(r"[0-9a-f]{32}", profile_id):
            raise ValueError("Invalid profile identifier")
        database = database.parent / "profiles" / f"{profile_id}.sqlite3"
        return database.with_name(f"{database.name}.secret.key")
    return root_profile_key_path()


def _profile_database_for_key(path: Path) -> Path | None:
    if path == root_profile_key_path() or path == auth_registry_key_path():
        return None
    if path.parent.name == "profiles" and path.name.endswith(".sqlite3.secret.key"):
        return path.with_name(path.name.removesuffix(".secret.key"))
    profile_id = current_profile_id()
    if profile_id and profile_id != "legacy":
        return profile_database_path(profile_id)
    return None


def _create_private_key_file(path: Path, key_bytes: bytes) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.parent.name == "profiles":
        try:
            path.parent.chmod(0o700)
        except OSError:
            pass
    descriptor, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    tmp_path = Path(tmp_name)
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(key_bytes)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.link(tmp_path, path)
        except FileExistsError:
            pass
        except OSError:
            try:
                excl_fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                os.fchmod(excl_fd, 0o600)
                with os.fdopen(excl_fd, "wb") as excl_handle:
                    excl_handle.write(key_bytes)
                    excl_handle.flush()
                    os.fsync(excl_handle.fileno())
            except FileExistsError:
                pass
    finally:
        tmp_path.unlink(missing_ok=True)


def _read_or_create_key_file(path: Path) -> bytes:
    if path.is_symlink():
        raise RuntimeError("Secret key file cannot be a symlink")
    if not path.exists():
        _create_private_key_file(path, Fernet.generate_key())
    else:
        try:
            path.chmod(0o600)
        except OSError:
            LOGGER.warning(
                "Could not restrict permissions on existing key file %s", path.name
            )
    if path.is_symlink():
        raise RuntimeError("Secret key file cannot be a symlink")
    return path.read_bytes().strip()


def _generated_key(path: Path) -> bytes:
    if path == auth_registry_key_path():
        return ensure_auth_registry_key_file(path)
    db_path = _profile_database_for_key(path)
    if db_path is None:
        return _read_or_create_key_file(path)
    from .database import database_lock

    lock = database_lock(db_path)
    if lock.is_deleted:
        raise ProfileDeletedError("Profile has been deleted")
    owner = lock.acquire_connection()
    try:
        return _read_or_create_key_file(path)
    finally:
        lock.release_connection(owner)


def existing_profile_fallback_key() -> bytes | None:
    """Return an existing on-disk profile .secret.key when AFTERWORD_SECRET_KEY was added later."""
    configured = configured_secret_key()
    if configured is None:
        return None
    profile_id = current_profile_id()
    path = installation_key_path()
    if not profile_id or profile_id == "legacy":
        legacy_disk = read_valid_fernet_key(path)
        if legacy_disk is not None and legacy_disk != configured:
            return legacy_disk
        return None
    db_path = _profile_database_for_key(path)
    from .database import database_lock

    owner = None
    lock = database_lock(db_path) if db_path is not None else None
    if lock is not None:
        if lock.is_deleted:
            raise ProfileDeletedError("Profile has been deleted")
        owner = lock.acquire_connection()
    try:
        return read_valid_fernet_key(path)
    finally:
        if lock is not None and owner is not None:
            lock.release_connection(owner)


def fallback_profile_keys() -> tuple[bytes, ...]:
    """Return ordered read-only compatibility keys for the active profile without mutating disk."""
    configured = configured_secret_key()
    if configured is None:
        return ()
    active = installation_key()
    candidates: list[bytes] = []
    profile_id = current_profile_id()
    if profile_id and profile_id != "legacy" and configured != active:
        # Recover secondary-profile ciphertexts and snapshots sealed under the
        # pre-HKDF shared AFTERWORD_SECRET_KEY before or during migration.
        candidates.append(configured)
    disk_key = existing_profile_fallback_key()
    if disk_key is not None and disk_key != active and disk_key not in candidates:
        candidates.append(disk_key)
    return tuple(candidates)


def installation_key() -> bytes:
    configured = configured_secret_key()
    if configured is not None:
        profile_id = current_profile_id()
        if profile_id and profile_id != "legacy":
            return derive_profile_key(configured, profile_id)
        return configured
    return _generated_key(installation_key_path())


def auth_registry_key() -> bytes:
    """Use a dedicated installation key for digests stored in the shared registry."""
    return get_auth_registry_key(load_key=_generated_key)


def migrate_auth_registry_key() -> bytes:
    """Ensure the dedicated account-registry key is migrated and cached."""
    return _migrate_auth_registry_key(load_key=_generated_key)


def _fernet() -> Fernet:
    return Fernet(installation_key())


def seal(value: str) -> str:
    return "fernet:" + _fernet().encrypt(value.encode()).decode()


def unseal_active_only(value: str) -> str:
    """Decrypt using only the active profile key without compatibility fallbacks."""
    if not value.startswith("fernet:"):
        return value
    token = value.removeprefix("fernet:").encode()
    try:
        return _fernet().decrypt(token).decode()
    except InvalidToken as exc:
        raise SecretDecryptionError(
            "Stored integration secret could not be decrypted with the active key"
        ) from exc


def unseal(value: str) -> str:
    if not value.startswith("fernet:"):
        return value
    token = value.removeprefix("fernet:").encode()
    try:
        return _fernet().decrypt(token).decode()
    except InvalidToken as exc:
        for fallback in fallback_profile_keys():
            try:
                return Fernet(fallback).decrypt(token).decode()
            except InvalidToken:
                continue
        raise SecretDecryptionError(
            "Stored integration secret could not be decrypted with the active key"
        ) from exc


__all__ = [
    "AUTH_REGISTRY_KEY_FILENAME",
    "SecretDecryptionError",
    "auth_registry_key",
    "auth_registry_key_path",
    "clear_auth_registry_key_cache",
    "configured_secret_key",
    "derive_profile_key",
    "existing_profile_fallback_key",
    "fallback_auth_registry_keys",
    "fallback_profile_keys",
    "installation_key",
    "installation_key_path",
    "migrate_auth_registry_key",
    "root_profile_key_path",
    "seal",
    "unseal",
    "unseal_active_only",
    "validate_startup_secret_key",
]
