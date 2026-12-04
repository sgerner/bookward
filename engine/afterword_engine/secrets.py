import logging
import os
import re
import tempfile
from pathlib import Path
from cryptography.fernet import Fernet, InvalidToken
from .config import settings
from .registry_keys import (
    AUTH_REGISTRY_KEY_FILENAME,
    auth_registry_key_path,
    clear_auth_registry_key_cache,
    ensure_auth_registry_key_file,
    fallback_auth_registry_keys,
    get_auth_registry_key,
    migrate_auth_registry_key as _migrate_auth_registry_key,
    register_cache_mirror,
)
from .tenancy import ProfileDeletedError, current_profile_id, profile_database_path

LOGGER = logging.getLogger(__name__)
_AUTH_REGISTRY_KEY_CACHE: tuple[tuple[str, int, int, int, int, int], bytes] | None = None


def _sync_registry_cache_mirror(
    entry: tuple[tuple[str, int, int, int, int, int], bytes] | None,
) -> None:
    global _AUTH_REGISTRY_KEY_CACHE
    _AUTH_REGISTRY_KEY_CACHE = entry


register_cache_mirror(_sync_registry_cache_mirror)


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
    return database.with_name("secret.key")


def _profile_database_for_key(path: Path) -> Path | None:
    root_key = Path(settings.db).with_name("secret.key")
    if path == root_key or path == auth_registry_key_path():
        return None
    if path.parent.name == "profiles" and path.name.endswith(".sqlite3.secret.key"):
        return path.with_name(path.name.removesuffix(".secret.key"))
    profile_id = current_profile_id()
    if profile_id and profile_id != "legacy":
        return profile_database_path(profile_id)
    return None


def _create_private_key_file(path: Path, key_bytes: bytes) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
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
            LOGGER.warning("Could not restrict permissions on existing key file %s", path.name)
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


def installation_key():
    configured = os.getenv("AFTERWORD_SECRET_KEY", "").strip().encode()
    if configured: return configured
    return _generated_key(installation_key_path())


def auth_registry_key():
    """Use a dedicated installation key for digests stored in the shared registry."""
    return get_auth_registry_key(load_key=_generated_key)


def migrate_auth_registry_key() -> bytes:
    """Ensure the dedicated account-registry key is migrated and cached."""
    return _migrate_auth_registry_key(load_key=_generated_key)


__all__ = [
    "AUTH_REGISTRY_KEY_FILENAME",
    "auth_registry_key",
    "auth_registry_key_path",
    "clear_auth_registry_key_cache",
    "fallback_auth_registry_keys",
    "installation_key",
    "installation_key_path",
    "migrate_auth_registry_key",
    "seal",
    "unseal",
]

def _fernet(): return Fernet(installation_key())

def seal(value: str): return "fernet:" + _fernet().encrypt(value.encode()).decode()

def unseal(value: str):
    if not value.startswith("fernet:"): return value
    try: return _fernet().decrypt(value.removeprefix("fernet:").encode()).decode()
    except InvalidToken as exc: raise RuntimeError("Stored secret cannot be decrypted with the configured key") from exc
