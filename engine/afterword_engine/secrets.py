import logging
import os
import re
import tempfile
import threading
from pathlib import Path
from cryptography.fernet import Fernet, InvalidToken
from .config import settings
from .tenancy import ProfileDeletedError, current_profile_id, profile_database_path

LOGGER = logging.getLogger(__name__)
AUTH_REGISTRY_KEY_FILENAME = "auth_registry.secret.key"

_AUTH_REGISTRY_KEY_LOCK = threading.Lock()
_AUTH_REGISTRY_KEY_CACHE: tuple[tuple[str, int, int, int, int, int], bytes] | None = None


def clear_auth_registry_key_cache() -> None:
    """Drop the cached local registry signing secret."""
    global _AUTH_REGISTRY_KEY_CACHE
    with _AUTH_REGISTRY_KEY_LOCK:
        _AUTH_REGISTRY_KEY_CACHE = None


def auth_registry_key_path() -> Path:
    """Return the dedicated signing-key file for the shared account registry."""
    return Path(settings.db).with_name(AUTH_REGISTRY_KEY_FILENAME)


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


def _read_valid_fernet_key(path: Path) -> bytes | None:
    try:
        if path.is_symlink() or not path.is_file():
            return None
        candidate = path.read_bytes().strip()
        if not candidate:
            return None
        Fernet(candidate)
        return candidate
    except (OSError, ValueError):
        return None


def _seed_bytes_for_auth_registry_key(database: Path) -> bytes:
    journal_key = database.parent / f".{database.stem}.restore-journal.key"
    journal = database.parent / f".{database.stem}.restore-journal"
    try:
        has_journal = os.lstat(journal) is not None
    except OSError:
        has_journal = False
    if has_journal:
        preserved = _read_valid_fernet_key(journal_key)
        if preserved is not None:
            return preserved
    existing_root = _read_valid_fernet_key(database.with_name("secret.key"))
    if existing_root is not None:
        return existing_root
    return Fernet.generate_key()


def _create_private_key_file(path: Path, key_bytes: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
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
            # Filesystems without hard-link support fall back to O_EXCL create.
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
        initial_bytes = (
            _seed_bytes_for_auth_registry_key(Path(settings.db))
            if path == auth_registry_key_path()
            else Fernet.generate_key()
        )
        _create_private_key_file(path, initial_bytes)
    else:
        try:
            path.chmod(0o600)
        except OSError:
            LOGGER.warning("Could not restrict permissions on existing key file %s", path.name)
    if path.is_symlink():
        raise RuntimeError("Secret key file cannot be a symlink")
    return path.read_bytes().strip()


def _generated_key(path: Path) -> bytes:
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
    configured = os.getenv("AFTERWORD_SECRET_KEY", "").encode()
    if configured: return configured
    return _generated_key(installation_key_path())


def _key_signature(path: Path) -> tuple[str, int, int, int, int, int] | None:
    try:
        st = path.stat(follow_symlinks=False)
    except OSError:
        return None
    if os.path.islink(path):
        return None
    return (
        os.path.abspath(path),
        st.st_dev,
        st.st_ino,
        st.st_mtime_ns,
        st.st_ctime_ns,
        st.st_size,
    )


def auth_registry_key():
    """Use a dedicated installation key for digests stored in the shared registry."""
    global _AUTH_REGISTRY_KEY_CACHE
    configured = os.getenv("AFTERWORD_SECRET_KEY", "").encode()
    if configured:
        return configured
    path = auth_registry_key_path()
    with _AUTH_REGISTRY_KEY_LOCK:
        signature = _key_signature(path)
        if (
            signature is not None
            and _AUTH_REGISTRY_KEY_CACHE is not None
            and _AUTH_REGISTRY_KEY_CACHE[0] == signature
        ):
            return _AUTH_REGISTRY_KEY_CACHE[1]
        key = _generated_key(path)
        signature = _key_signature(path)
        _AUTH_REGISTRY_KEY_CACHE = (signature, key) if signature is not None else None
        return key


def fallback_auth_registry_keys() -> tuple[bytes, ...]:
    """Return distinct legacy root keys for upgrade/fallback token verification."""
    if os.getenv("AFTERWORD_SECRET_KEY", ""):
        return ()
    primary = auth_registry_key()
    legacy_root = _read_valid_fernet_key(Path(settings.db).with_name("secret.key"))
    if legacy_root is not None and legacy_root != primary:
        return (legacy_root,)
    return ()

def _fernet(): return Fernet(installation_key())

def seal(value: str): return "fernet:" + _fernet().encrypt(value.encode()).decode()

def unseal(value: str):
    if not value.startswith("fernet:"): return value
    try: return _fernet().decrypt(value.removeprefix("fernet:").encode()).decode()
    except InvalidToken as exc: raise RuntimeError("Stored secret cannot be decrypted with the configured key") from exc
