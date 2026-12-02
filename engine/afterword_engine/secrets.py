import base64
import logging
import os
import re
import tempfile
import threading
from pathlib import Path
from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from .config import FERNET_KEY_VALIDATION_MESSAGE, settings, validate_fernet_secret_key
from .tenancy import ProfileDeletedError, current_profile_id, profile_database_path

LOGGER = logging.getLogger(__name__)
AUTH_REGISTRY_KEY_FILENAME = "auth_registry.secret.key"

_AUTH_REGISTRY_KEY_LOCK = threading.Lock()
_AUTH_REGISTRY_KEY_CACHE: tuple[tuple[str, int, int, int, int, int], bytes] | None = None
_INITIAL_ENV_SECRET_KEY = os.environ.get("AFTERWORD_SECRET_KEY")
_PROFILE_HKDF_SALT = b"bookward-profile-fernet-v1"


class SecretDecryptionError(InvalidToken, RuntimeError):
    """Raised when a stored secret token cannot be decrypted by active or fallback keys."""


def clear_auth_registry_key_cache() -> None:
    """Drop the cached local registry signing secret."""
    global _AUTH_REGISTRY_KEY_CACHE
    with _AUTH_REGISTRY_KEY_LOCK:
        _AUTH_REGISTRY_KEY_CACHE = None


def root_profile_key_path() -> Path:
    """Return the generated key-file path for the legacy profile."""
    return Path(settings.db).with_name("secret.key")


def auth_registry_key_path() -> Path:
    """Return the dedicated signing-key file path for the shared account registry (#372)."""
    return Path(settings.db).with_name(AUTH_REGISTRY_KEY_FILENAME)


def active_auth_registry_key_path() -> Path:
    """Return the on-disk registry key path, preferring auth_registry.secret.key when present."""
    dedicated = auth_registry_key_path()
    try:
        if os.path.islink(dedicated) or dedicated.is_file():
            return dedicated
    except OSError:
        pass
    return root_profile_key_path()


def configured_secret_key() -> bytes | None:
    """Return the validated root AFTERWORD_SECRET_KEY bytes when configured."""
    if "AFTERWORD_SECRET_KEY" in os.environ:
        raw = os.environ["AFTERWORD_SECRET_KEY"]
    elif (
        settings.secret_key
        and settings.secret_key != (_INITIAL_ENV_SECRET_KEY or "").strip()
    ):
        raw = settings.secret_key
    else:
        raw = ""
    cleaned = validate_fernet_secret_key(raw)
    return cleaned.encode("ascii") if cleaned else None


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


def _create_private_key_file(path: Path, key_bytes: bytes) -> None:
    if path.parent.name == "profiles":
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            path.parent.chmod(0o700)
        except OSError:
            pass
    else:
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
        legacy_disk = _read_valid_fernet_key(path)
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
        return _read_valid_fernet_key(path)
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
    if (
        disk_key is not None
        and disk_key != active
        and disk_key not in candidates
    ):
        candidates.append(disk_key)
    return tuple(candidates)


def installation_key():
    configured = configured_secret_key()
    if configured is not None:
        profile_id = current_profile_id()
        if profile_id and profile_id != "legacy":
            return derive_profile_key(configured, profile_id)
        return configured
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
    """Use a stable installation key for digests stored in the shared registry."""
    global _AUTH_REGISTRY_KEY_CACHE
    configured = configured_secret_key()
    if configured is not None:
        return configured
    path = active_auth_registry_key_path()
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
    """Return distinct legacy root keys for upgrade/fallback token verification (#372)."""
    if configured_secret_key() is not None:
        return ()
    primary = auth_registry_key()
    legacy_root = _read_valid_fernet_key(root_profile_key_path())
    if legacy_root is not None and legacy_root != primary:
        return (legacy_root,)
    return ()


def _fernet():
    return Fernet(installation_key())


def seal(value: str):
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


def unseal(value: str):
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
