import base64
import os
import re
import threading
from pathlib import Path
from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from .config import FERNET_KEY_VALIDATION_MESSAGE, settings, validate_fernet_secret_key
from .tenancy import ProfileDeletedError, current_profile_id, profile_database_path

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
    return database.with_name("secret.key")


def _profile_database_for_key(path: Path) -> Path | None:
    root_key = Path(settings.db).with_name("secret.key")
    if path == root_key:
        return None
    if path.parent.name == "profiles" and path.name.endswith(".sqlite3.secret.key"):
        return path.with_name(path.name.removesuffix(".secret.key"))
    profile_id = current_profile_id()
    if profile_id and profile_id != "legacy":
        return profile_database_path(profile_id)
    return None


def _read_or_create_key_file(path: Path) -> bytes:
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(Fernet.generate_key())
        except FileExistsError:
            pass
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
    """Return an existing per-profile .secret.key when AFTERWORD_SECRET_KEY was added later."""
    if configured_secret_key() is None:
        return None
    profile_id = current_profile_id()
    if not profile_id or profile_id == "legacy":
        return None
    path = installation_key_path()
    db_path = _profile_database_for_key(path)
    from .database import database_lock

    owner = None
    lock = database_lock(db_path) if db_path is not None else None
    if lock is not None:
        if lock.is_deleted:
            raise ProfileDeletedError("Profile has been deleted")
        owner = lock.acquire_connection()
    try:
        if path.is_symlink() or not path.is_file():
            return None
        try:
            raw = path.read_bytes().strip()
            Fernet(raw)
        except (OSError, ValueError):
            return None
        return raw
    finally:
        if lock is not None and owner is not None:
            lock.release_connection(owner)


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
        st = path.stat()
    except OSError:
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
    path = Path(settings.db).with_name("secret.key")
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


def _fernet():
    return Fernet(installation_key())


def seal(value: str):
    return "fernet:" + _fernet().encrypt(value.encode()).decode()


def unseal(value: str):
    if not value.startswith("fernet:"):
        return value
    token = value.removeprefix("fernet:").encode()
    try:
        return _fernet().decrypt(token).decode()
    except InvalidToken as exc:
        fallback = existing_profile_fallback_key()
        if fallback is not None:
            try:
                return Fernet(fallback).decrypt(token).decode()
            except InvalidToken:
                pass
        raise SecretDecryptionError(
            "Stored integration secret could not be decrypted with the active key"
        ) from exc
