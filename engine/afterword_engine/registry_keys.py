"""Dedicated account-registry signing key ownership and crash-safe migration.

The central account registry (`auth.sqlite3`) owns `auth_registry.secret.key`
independently of per-profile Fernet keys (`secret.key` for `legacy` and
`profiles/<id>.sqlite3.secret.key` for secondary profiles). Restoring or
rotating any profile database never mutates `auth_registry.secret.key`.
"""

from __future__ import annotations

from collections.abc import Callable
import json
import logging
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import threading

from cryptography.fernet import Fernet

from .config import configured_secret_key, settings
from .file_permissions import chmod_private_file, fchmod_private_fd

LOGGER = logging.getLogger(__name__)
AUTH_REGISTRY_KEY_FILENAME = "auth_registry.secret.key"
AUTH_REGISTRY_KEY_MIGRATED_KEY = "auth_registry_key_migrated"
LEGACY_RESTORE_JOURNAL_SUFFIX = ".bookward-restore-in-progress.json"
_BACKUP_ID_RE = re.compile(r"^bookward-(\d{8}T\d{6}Z)-([0-9a-f]{8})$")

_AUTH_REGISTRY_KEY_LOCK = threading.RLock()
_PRIVATE_KEY_FILE_LOCK = threading.RLock()
_AUTH_REGISTRY_KEY_CACHE: tuple[tuple[str, int, int, int, int, int], bytes] | None = (
    None
)
_CACHE_MIRRORS: list[Callable[[tuple[tuple[str, int, int, int, int, int], bytes] | None], None]] = []


def register_cache_mirror(
    callback: Callable[[tuple[tuple[str, int, int, int, int, int], bytes] | None], None],
) -> None:
    with _AUTH_REGISTRY_KEY_LOCK:
        _CACHE_MIRRORS.append(callback)
        callback(_AUTH_REGISTRY_KEY_CACHE)


def _set_cached_entry(
    entry: tuple[tuple[str, int, int, int, int, int], bytes] | None,
) -> None:
    global _AUTH_REGISTRY_KEY_CACHE
    _AUTH_REGISTRY_KEY_CACHE = entry
    for callback in tuple(_CACHE_MIRRORS):
        callback(entry)


def clear_auth_registry_key_cache() -> None:
    """Drop the cached local registry signing secret."""

    with _AUTH_REGISTRY_KEY_LOCK:
        _set_cached_entry(None)


def auth_registry_key_path() -> Path:
    """Return the dedicated signing-key file for the shared account registry."""

    return Path(settings.db).with_name(AUTH_REGISTRY_KEY_FILENAME)


def read_valid_fernet_key(path: Path) -> bytes | None:
    """Return validated Fernet key bytes from a regular non-symlink file, or None."""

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


def _key_signature(path: Path) -> tuple[str, int, int, int, int, int] | None:
    try:
        st = path.stat(follow_symlinks=False)
    except OSError:
        return None
    if os.path.islink(path) or st.st_size <= 0:
        return None
    return (
        os.path.abspath(path),
        st.st_dev,
        st.st_ino,
        st.st_mtime_ns,
        st.st_ctime_ns,
        st.st_size,
    )


def _cleanup_stale_temp_files(path: Path) -> None:
    parent = path.parent
    if not parent.is_dir() or parent.is_symlink():
        return
    prefix = f".{path.name}."
    try:
        entries = list(parent.iterdir())
    except OSError:
        return
    for entry in entries:
        if (
            entry.name.startswith(prefix)
            and entry.name.endswith(".tmp")
            and not entry.is_symlink()
            and entry.is_file()
        ):
            try:
                entry.unlink(missing_ok=True)
            except OSError:
                pass


def _fsync_parent_directory(directory: Path) -> None:
    try:
        directory_fd = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(directory_fd)
    except OSError:
        pass
    finally:
        os.close(directory_fd)


def _legacy_restore_journal_path(database: Path) -> Path:
    return database.parent / f".{database.stem}{LEGACY_RESTORE_JOURNAL_SUFFIX}"


def _has_legacy_restore_journal(database: Path) -> bool:
    journal = _legacy_restore_journal_path(database)
    try:
        os.lstat(journal)
        return True
    except FileNotFoundError:
        return False
    except OSError:
        return True


def _legacy_backup_directory(database: Path) -> Path:
    configured = str(settings.backup_dir or "").strip()
    return Path(configured) if configured else database.parent / "backups"


def _read_legacy_restore_preserved_key(database: Path) -> bytes | None:
    """Resolve the pre-swap legacy key when an interrupted restore journal exists."""

    journal = _legacy_restore_journal_path(database)
    journal_key = journal.with_name(f"{journal.name}.key")
    preserved = read_valid_fernet_key(journal_key)
    if preserved is not None:
        return preserved
    try:
        if journal.is_symlink() or not journal.is_file():
            return None
        payload = json.loads(journal.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    safety_id = payload.get("safety_backup")
    if not isinstance(safety_id, str) or not _BACKUP_ID_RE.fullmatch(safety_id):
        return None
    safety_key = _legacy_backup_directory(database) / f"{safety_id}.secret.key"
    return read_valid_fernet_key(safety_key)


def _auth_registry_db_path(database: Path) -> Path:
    return Path(f"{database}.auth.sqlite3")


def _is_registry_key_migration_recorded(database: Path) -> bool:
    registry = _auth_registry_db_path(database)
    con = None
    try:
        if registry.is_symlink() or not registry.is_file() or registry.stat().st_size == 0:
            return False
        con = sqlite3.connect(
            registry.resolve().as_uri() + "?mode=ro", uri=True, timeout=10
        )
        has_meta = con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='auth_meta'"
        ).fetchone()
        if not has_meta:
            return False
        found = con.execute(
            "SELECT value FROM auth_meta WHERE key=?",
            (AUTH_REGISTRY_KEY_MIGRATED_KEY,),
        ).fetchone()
        return bool(found and str(found[0]).strip() == "1")
    except (OSError, sqlite3.Error):
        return False
    finally:
        if con is not None:
            con.close()


def _record_registry_key_migrated(database: Path) -> None:
    if _is_registry_key_migration_recorded(database):
        return
    registry = _auth_registry_db_path(database)
    try:
        if registry.is_symlink() or not registry.is_file() or registry.stat().st_size == 0:
            return
    except OSError:
        return
    from .database import database_lock

    con = None
    with database_lock(registry):
        try:
            if registry.is_symlink() or not registry.is_file() or registry.stat().st_size == 0:
                return
            con = sqlite3.connect(registry, timeout=10)
            con.execute("PRAGMA busy_timeout=5000")
            con.execute("BEGIN IMMEDIATE")
            has_meta = con.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='auth_meta'"
            ).fetchone()
            if not has_meta:
                con.rollback()
                return
            con.execute(
                "INSERT INTO auth_meta(key,value) VALUES(?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (AUTH_REGISTRY_KEY_MIGRATED_KEY, "1"),
            )
            con.commit()
        except (OSError, sqlite3.Error):
            if con is not None and con.in_transaction:
                try:
                    con.rollback()
                except sqlite3.Error:
                    pass
        finally:
            if con is not None:
                con.close()


def _seed_bytes_for_registry_key(database: Path) -> tuple[bytes, bool]:
    """Determine initial bytes for `auth_registry.secret.key` and whether migration finalized.

    Once `auth_registry_key_migrated='1'` is recorded in `auth_meta`, `secret.key`
    belongs strictly to the `legacy` profile and is never copied again.
    Before migration is finalized, if `legacy` has an active interrupted-restore
    journal, only the preserved pre-swap key (`.bookward-restore-in-progress.json.key`
    or `<safety_backup>.secret.key`) is trusted—never a potentially mid-swap `secret.key`.
    """

    if _is_registry_key_migration_recorded(database):
        return Fernet.generate_key(), True
    if _has_legacy_restore_journal(database):
        preserved = _read_legacy_restore_preserved_key(database)
        if preserved is not None:
            return preserved, True
        return Fernet.generate_key(), False
    existing_root = read_valid_fernet_key(database.with_name("secret.key"))
    if existing_root is not None:
        return existing_root, True
    return Fernet.generate_key(), True


def _reject_symlink(path: Path) -> None:
    if path.is_symlink():
        raise RuntimeError("Secret key file cannot be a symlink")


def _restrict_existing_key_permissions(
    path: Path, *, logger: logging.Logger = LOGGER
) -> None:
    try:
        path.chmod(0o600)
    except OSError:
        logger.warning(
            "Could not restrict permissions on existing key file %s",
            path.name,
        )


def write_private_key_atomic(
    path: Path,
    key_bytes: bytes,
    *,
    replace_existing: bool,
    restrict_parent_mode: bool = False,
    logger: logging.Logger = LOGGER,
) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if restrict_parent_mode:
        try:
            path.parent.chmod(0o700)
        except OSError:
            pass
    descriptor, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    tmp_path = Path(tmp_name)
    descriptor_open = True
    try:
        fchmod_private_fd(
            descriptor,
            label=f"key temporary file {path.name}",
            logger=logger,
            require_private_mode=True,
        )
        with os.fdopen(descriptor, "wb") as handle:
            descriptor_open = False
            handle.write(key_bytes)
            handle.flush()
            os.fsync(handle.fileno())
        if replace_existing:
            os.replace(tmp_path, path)
            chmod_private_file(
                path,
                label=f"key file {path.name}",
                logger=logger,
                access_flags=os.R_OK,
                symlink_error_message="Secret key file cannot be a symlink",
                require_private_mode=True,
            )
        else:
            try:
                os.link(tmp_path, path)
            except FileExistsError:
                pass
            except OSError:
                try:
                    excl_fd: int | None = os.open(
                        path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600
                    )
                except FileExistsError:
                    excl_fd = None
                if excl_fd is not None:
                    excl_fd_open = True
                    try:
                        fchmod_private_fd(
                            excl_fd,
                            label=f"key file {path.name}",
                            logger=logger,
                            require_private_mode=True,
                        )
                        with os.fdopen(excl_fd, "wb") as excl_handle:
                            excl_fd_open = False
                            excl_handle.write(key_bytes)
                            excl_handle.flush()
                            os.fsync(excl_handle.fileno())
                    except BaseException:
                        if excl_fd_open:
                            os.close(excl_fd)
                        path.unlink(missing_ok=True)
                        raise
        _fsync_parent_directory(path.parent)
    finally:
        if descriptor_open:
            os.close(descriptor)
        tmp_path.unlink(missing_ok=True)


def read_or_create_private_key_file(
    path: Path,
    *,
    restrict_parent_mode: bool = False,
    logger: logging.Logger = LOGGER,
) -> bytes:
    """Read an existing key file or atomically create a new 0600 Fernet key file."""

    with _PRIVATE_KEY_FILE_LOCK:
        _reject_symlink(path)
        _cleanup_stale_temp_files(path)
        if not path.exists():
            write_private_key_atomic(
                path,
                Fernet.generate_key(),
                replace_existing=False,
                restrict_parent_mode=restrict_parent_mode,
                logger=logger,
            )
        else:
            _restrict_existing_key_permissions(path, logger=logger)
        _reject_symlink(path)
        return path.read_bytes().strip()


def ensure_auth_registry_key_file(path: Path | None = None) -> bytes:
    """Create, validate, or repair `auth_registry.secret.key` with 0600 permissions."""

    target = path if path is not None else auth_registry_key_path()
    configured_path = auth_registry_key_path()
    database = (
        Path(settings.db)
        if target == configured_path
        else target.with_name(Path(settings.db).name)
    )
    should_finalize = False
    with _AUTH_REGISTRY_KEY_LOCK:
        _reject_symlink(target)
        _cleanup_stale_temp_files(target)
        existing = read_valid_fernet_key(target)
        if existing is not None:
            _restrict_existing_key_permissions(target, logger=LOGGER)
            repaired = existing
            should_finalize = not _has_legacy_restore_journal(database) or (
                _read_legacy_restore_preserved_key(database) is not None
            )
        else:
            seed_bytes, should_finalize = _seed_bytes_for_registry_key(database)
            had_damaged_file = target.exists()
            write_private_key_atomic(
                target, seed_bytes, replace_existing=had_damaged_file
            )
            _reject_symlink(target)
            repaired = read_valid_fernet_key(target)
            if repaired is None:
                raise RuntimeError(
                    "Auth registry secret key file could not be initialized"
                )
    if should_finalize:
        _record_registry_key_migrated(database)
    return repaired


def get_auth_registry_key(
    *, load_key: Callable[[Path], bytes] | None = None
) -> bytes:
    """Return the active registry signing key, caching validated disk reads."""

    configured = configured_secret_key()
    if configured is not None:
        return configured
    path = auth_registry_key_path()
    reader = load_key if load_key is not None else ensure_auth_registry_key_file
    with _AUTH_REGISTRY_KEY_LOCK:
        signature = _key_signature(path)
        if (
            signature is not None
            and _AUTH_REGISTRY_KEY_CACHE is not None
            and _AUTH_REGISTRY_KEY_CACHE[0] == signature
        ):
            return _AUTH_REGISTRY_KEY_CACHE[1]
    key = reader(path)
    with _AUTH_REGISTRY_KEY_LOCK:
        signature = _key_signature(path)
        _set_cached_entry((signature, key) if signature is not None and key else None)
        return key


def migrate_auth_registry_key(
    *, load_key: Callable[[Path], bytes] | None = None
) -> bytes:
    """Explicit startup/upgrade migration for the dedicated account-registry key."""

    configured = configured_secret_key()
    path = auth_registry_key_path()
    if configured is not None:
        _cleanup_stale_temp_files(path)
        return configured
    key = get_auth_registry_key(load_key=load_key)
    database = Path(settings.db)
    if not _has_legacy_restore_journal(database) or (
        _read_legacy_restore_preserved_key(database) is not None
    ):
        _record_registry_key_migrated(database)
    return key


def fallback_auth_registry_keys() -> tuple[bytes, ...]:
    """Return distinct pre-isolation keys for read-only token verification and upgrade."""

    if configured_secret_key() is not None:
        return ()
    primary = get_auth_registry_key()
    database = Path(settings.db)
    candidates: list[bytes] = []
    if _has_legacy_restore_journal(database):
        preserved = _read_legacy_restore_preserved_key(database)
        if preserved is not None and preserved != primary:
            candidates.append(preserved)
    legacy_root = read_valid_fernet_key(database.with_name("secret.key"))
    if (
        legacy_root is not None
        and legacy_root != primary
        and legacy_root not in candidates
    ):
        candidates.append(legacy_root)
    return tuple(candidates)
