"""Private, WAL-safe SQLite backups and guarded in-place recovery."""

import asyncio
import errno
import fcntl
import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import stat
import tempfile
import threading
import uuid
import weakref
from collections.abc import Callable
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta
from pathlib import Path
from time import monotonic
from typing import Any, Literal
from cryptography.fernet import Fernet, InvalidToken

from . import scoring_archive
from .config import settings
from .librarr_deliveries import FAILED_ATTEMPT_STATUS_SQL
from .database import (
    MIGRATIONS,
    RESTORE_EPOCH_KEY,
    TOMBSTONE_SUFFIX,
    _LockedConnection,
    _is_tombstoned_on_disk,
    _restrict_database_files,
    connect,
    database_lock,
    erase_profile_database,
    is_database_deleted,
    read_restore_epoch,
    read_tombstone_marker,
    record_restore_epoch,
    recorded_restore_epoch,
    transaction,
    update_tombstone_marker,
    upsert_setting,
)
from .decision_evidence import (
    EVIDENCE_HIGH_WATERMARK_RATIO,
    EVIDENCE_LOW_WATERMARK_RATIO,
    MAX_STORED_EVIDENCE_BYTES,
    evidence_budget_summary,
    is_evidence_rotation_enabled,
    is_storage_retention_enabled,
)
from .file_permissions import (
    chmod_private_file,
    clear_chmod_warning_inode,
    fchmod_private_fd,
    is_tolerated_chmod_error,
    record_chmod_warning_inode,
)
from .maintenance import (
    MAINTENANCE_INTERVAL_HOURS,
    MAINTENANCE_LAST_RUN_KEY,
    run_storage_maintenance,
)
from .registry_keys import auth_registry_key_path, read_valid_fernet_key
from .secret_migration import (
    reseal_staged_auth_database,
    reseal_staged_database,
    resolve_snapshot_key_sidecar,
    validate_snapshot_secrets,
)
from .secrets import (
    clear_auth_registry_key_cache,
    configured_secret_key,
    fallback_profile_keys,
    installation_key,
    installation_key_path,
)
from .security import safe_error_message
from .snapshot_manifests import (
    BACKUP_TRIGGERS,
    MANIFEST_TEMP_PREFIX,
    SAFETY_BACKUP_RETENTION_COUNT,
    collect_snapshot_counts as _collect_snapshot_counts,
    collect_snapshot_unreadable_secrets as _collect_snapshot_unreadable_secrets,
    create_snapshot_key_check as _create_snapshot_key_check,
    manifest_sidecar_path as _manifest_sidecar,
    non_safety_backups,
    partition_backups_for_retention,
    read_snapshot_manifest as _read_snapshot_manifest,
    remove_orphan_manifests,
    write_snapshot_manifest as _write_snapshot_manifest,
)
from .tenancy import (
    ProfileDeletedError,
    allow_restore_database_access,
    current_profile_id,
    profile_database_path,
    profile_scope,
    unbind_restore_epoch,
)

LOGGER = logging.getLogger(__name__)
BACKUP_ID = re.compile(r"^bookward-(\d{8}T\d{6}Z)-([0-9a-f]{8})$")
AUTH_BACKUP_ID = re.compile(r"^bookward-auth-(\d{8}T\d{6}Z)-([0-9a-f]{8})$")
BACKUP_INTERVAL_MAX_HOURS = 24 * 30
BACKUP_RETENTION_MAX = 100
_SNAPSHOT_TRIGGER: ContextVar[str] = ContextVar("bookward_snapshot_trigger", default="manual")
PROFILE_BACKUP_FAILURE_RETRY_SECONDS = 3600
LAST_ERROR_KEY = "backup_last_error"
RECOVERY_HOLD_KEY = "backup_recovery_hold"
RESTORE_JOURNAL_NAME = ".bookward-restore-in-progress.json"
AUTH_BACKUP_ERROR_KEY = "auth_backup_last_error"
AUTH_BACKUP_ATTEMPT_KEY = "auth_backup_last_attempt_at"
AUTH_BACKUP_SUCCESS_KEY = "auth_backup_last_success_at"
AUTH_BACKUP_RESTORE_KEY = "auth_backup_last_restore_at"
AUTH_BACKUP_HOLD_KEY = "auth_backup_recovery_hold"
BACKUP_INITIAL_DELAY_SECONDS = 5
BACKUP_POLL_SECONDS = 60
_AUTH_BACKUP_LOCK = threading.RLock()
INCREMENTAL_VACUUM_STEP_PAGES = 4_096
INCREMENTAL_VACUUM_MAX_STEPS = 64
ARCHIVE_COMPACT_MIN_FREE_BYTES = 64 * 1024 * 1024
MIN_VACUUM_FREE_SPACE_BYTES = 16 * 1024 * 1024
RESTORE_FENCE_DETAIL = (
    "Profile database is unavailable because an interrupted restore has not been "
    "recovered. Restore a valid backup or ask an administrator to clear the "
    "restore journal."
)
_RESTORE_JOURNAL_ERRORS: dict[str, str] = {}
_ACTIVE_BACKUP_STOP: ContextVar[Any] = ContextVar(
    "afterword_backup_stop", default=None
)
_LAST_LIST_BACKUPS_ERROR: ContextVar[str | None] = ContextVar(
    "bookward_list_backups_error", default=None
)
BACKUP_DIRECTORY_READ_ERROR = (
    "Could not read the private Bookward backup directory. "
    "Check container read and execute permissions on the mounted backup path."
)
BACKUP_DIRECTORY_WRITE_ERROR = (
    "Could not write to the private Bookward backup directory. "
    "Check container write permissions on the mounted backup path."
)
BACKUP_DIRECTORY_SYMLINK_ERROR = "The backup directory path cannot be a symlink."
_SAFE_DIRECTORY_LIST_ERRORS: frozenset[str] = frozenset(
    {
        BACKUP_DIRECTORY_READ_ERROR,
        BACKUP_DIRECTORY_WRITE_ERROR,
        BACKUP_DIRECTORY_SYMLINK_ERROR,
        "The backup directory permissions could not be secured.",
    }
)
def _fchmod_private_fd(
    descriptor: int,
    *,
    label: str = "backup temporary file",
    require_private_mode: bool = False,
) -> None:
    fchmod_private_fd(
        descriptor,
        label=label,
        logger=LOGGER,
        error_cls=BackupError,
        invalid_file_message="The backup file path is invalid.",
        require_private_mode=require_private_mode,
        unsafe_mode_error_message=(
            "The backup file permissions must not grant group or other access."
        ),
    )


def _chmod_private_file(
    target: Path,
    *,
    require_write: bool = False,
    require_private_mode: bool = False,
) -> None:
    chmod_private_file(
        target,
        label=f"backup file {target.name}",
        logger=LOGGER,
        access_flags=os.R_OK | (os.W_OK if require_write else 0),
        error_cls=BackupError,
        stat_error_message="The backup file could not be verified.",
        symlink_error_message="The backup file path cannot be a symlink.",
        access_error_message="The backup file permissions do not allow required access.",
        require_private_mode=require_private_mode,
        unsafe_mode_error_message=(
            "The backup file permissions must not grant group or other access."
        ),
    )


def _backup_stop_requested(stop: Any = None) -> bool:
    if stop is not None:
        return bool(stop.is_set())
    active = _ACTIVE_BACKUP_STOP.get()
    return bool(active is not None and active.is_set())


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _sha256_hex(value: object) -> str:
    return hashlib.sha256(str(value).encode("utf-8")).hexdigest()


def _lockout_notice_username_sha256(key: object) -> str:
    raw = str(key)
    if not raw.startswith("lockout_notice:"):
        return ""
    rest = raw[len("lockout_notice:") :]
    length_str, sep, remainder = rest.partition(":")
    if not sep or not length_str.isdigit():
        return ""
    length = int(length_str)
    if len(remainder) <= length or remainder[length] != ":":
        return ""
    return _sha256_hex(remainder[:length])


class BackupError(ValueError):
    """A backup or restore could not be completed safely."""


class RecoveryHoldError(BackupError):
    """Clearing or overriding an active recovery hold requires confirmation."""


class _ProfileBackupLock:
    """Serialize backup, restore, and retention pruning for one profile DB.

    Note: ``installation_key_path()`` resolves to a per-profile
    ``profiles/<id>.sqlite3.secret.key`` for secondary profiles and the root
    ``secret.key`` only for ``legacy``; key-file reads and swaps are also
    guarded by ``_key_file_lock`` on the resolved key path.
    """

    def __init__(self):
        self._lock = threading.RLock()

    def __enter__(self):
        self._lock.acquire()
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self._lock.release()

    @contextmanager
    def try_acquire(self):
        acquired = self._lock.acquire(blocking=False)
        try:
            yield acquired
        finally:
            if acquired:
                self._lock.release()


_BACKUP_LOCKS: weakref.WeakValueDictionary[str, _ProfileBackupLock] = (
    weakref.WeakValueDictionary()
)
_KEY_FILE_LOCKS: weakref.WeakValueDictionary[str, threading.RLock] = (
    weakref.WeakValueDictionary()
)
_BACKUP_LOCKS_GUARD = threading.Lock()


def _profile_backup_lock(path: str | Path | None = None) -> _ProfileBackupLock:
    key = str(Path(path) if path is not None else profile_database_path())
    with _BACKUP_LOCKS_GUARD:
        return _BACKUP_LOCKS.setdefault(key, _ProfileBackupLock())


def _key_file_lock(path: Path) -> threading.RLock:
    key = str(path.resolve(strict=False))
    with _BACKUP_LOCKS_GUARD:
        return _KEY_FILE_LOCKS.setdefault(key, threading.RLock())


ENGINE_RUNNING_RESTORE_ERROR = (
    "The Bookward engine is currently running. Stop the engine service first "
    "(for example: docker compose stop engine) before restoring the identity registry."
)
ENGINE_ALREADY_RUNNING_ERROR = (
    "Another Bookward engine process or offline restore is already using this data directory."
)
OFFLINE_RESTORE_ALREADY_RUNNING_ERROR = (
    "An offline identity-registry restore is currently running against this data directory."
)
RECOVERY_COMMAND_RUNNING_ERROR = (
    "Another Bookward recovery command is currently running against this data directory."
)
PROFILE_RESTORE_LOCK_BUSY_ERROR = (
    "Another restore or journal recovery operation is currently running for this profile."
)
PROFILE_COMPACT_LOCK_BUSY_ERROR = (
    "Storage compaction cannot run while another backup, restore, or "
    "compaction operation is in progress for this profile."
)
_HELD_PROFILE_RESTORE_LOCKS = threading.local()


def engine_lock_path() -> Path:
    database = Path(settings.db)
    return database.with_name(f".{database.name}.lock")


def auth_restore_lock_path() -> Path:
    database = Path(settings.db)
    return database.with_name(f".{database.name}.auth.restore.lock")


def profile_restore_lock_path(live_path: str | Path | None = None) -> Path:
    target = Path(live_path) if live_path is not None else profile_database_path()
    return target.with_name(f".{target.name}.restore.lock")


def _read_advisory_lock_owner_fd(fd: int) -> dict[str, Any]:
    try:
        raw = os.pread(fd, 512, 0)
    except (AttributeError, OSError):
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            raw = os.read(fd, 512)
        except OSError:
            return {}
    if not raw:
        return {}
    try:
        parsed = json.loads(raw.decode("utf-8").strip())
    except (UnicodeDecodeError, json.JSONDecodeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _write_advisory_lock_owner_fd(fd: int, *, purpose: str) -> None:
    payload = json.dumps(
        {
            "pid": os.getpid(),
            "purpose": purpose,
            "acquired_at": datetime.now(UTC).isoformat(timespec="seconds"),
        },
        sort_keys=True,
    ).encode("utf-8")
    os.ftruncate(fd, 0)
    os.lseek(fd, 0, os.SEEK_SET)
    os.write(fd, payload)
    os.fsync(fd)


def _acquire_advisory_lock_file(
    lock_path: Path,
    *,
    lock_mode: int = fcntl.LOCK_EX,
    invalid_path_message: str,
    busy_message_for_owner,
) -> int:
    lock_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    open_flags = (
        os.O_RDWR
        | os.O_CREAT
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )
    for _ in range(3):
        if lock_path.is_symlink():
            raise BackupError(invalid_path_message)
        try:
            candidate_fd = os.open(lock_path, open_flags, 0o600)
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                raise BackupError(invalid_path_message) from exc
            raise
        try:
            fd_stat = os.fstat(candidate_fd)
            if not stat.S_ISREG(fd_stat.st_mode):
                raise BackupError(invalid_path_message)
            try:
                fcntl.flock(candidate_fd, lock_mode | fcntl.LOCK_NB)
            except OSError as exc:
                if exc.errno in {errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK}:
                    owner = _read_advisory_lock_owner_fd(candidate_fd)
                    raise BackupError(busy_message_for_owner(owner, candidate_fd)) from exc
                raise
            try:
                path_stat = os.lstat(lock_path)
            except FileNotFoundError:
                fcntl.flock(candidate_fd, fcntl.LOCK_UN)
                os.close(candidate_fd)
                continue
            if not stat.S_ISREG(path_stat.st_mode):
                fcntl.flock(candidate_fd, fcntl.LOCK_UN)
                raise BackupError(invalid_path_message)
            if (fd_stat.st_dev, fd_stat.st_ino) != (
                path_stat.st_dev,
                path_stat.st_ino,
            ):
                fcntl.flock(candidate_fd, fcntl.LOCK_UN)
                os.close(candidate_fd)
                continue
            _fchmod_private_fd(candidate_fd, label="Bookward lockfile")
            return candidate_fd
        except Exception:
            os.close(candidate_fd)
            raise
    raise BackupError("Could not acquire the Bookward lockfile.")


def _release_advisory_lock_fd(
    fd: int, *, owner_pid: int, clear_metadata: bool = True
) -> None:
    try:
        if os.getpid() == owner_pid:
            if clear_metadata:
                try:
                    os.ftruncate(fd, 0)
                except OSError:
                    pass
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _is_auth_restore_lock_exclusively_held() -> bool:
    restore_lock = auth_restore_lock_path()
    if restore_lock.is_symlink():
        raise BackupError("The Bookward engine lockfile path is invalid.")
    open_flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )
    try:
        probe_fd = os.open(restore_lock, open_flags)
    except FileNotFoundError:
        return False
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise BackupError("The Bookward engine lockfile path is invalid.") from exc
        return False
    try:
        fd_stat = os.fstat(probe_fd)
        if not stat.S_ISREG(fd_stat.st_mode):
            raise BackupError("The Bookward engine lockfile path is invalid.")
        try:
            fcntl.flock(probe_fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except OSError as exc:
            if exc.errno in {errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK}:
                return True
            return False
        else:
            fcntl.flock(probe_fd, fcntl.LOCK_UN)
            return False
    finally:
        os.close(probe_fd)


@contextmanager
def engine_process_lock(
    *, purpose: Literal["service", "restore"] = "service"
):
    """Hold an exclusive OS advisory lock across the engine lifetime or offline restore."""

    lock_path = engine_lock_path()
    owner_pid = os.getpid()
    restore_fd: int | None = None
    if purpose == "restore":
        def _restore_gate_busy(_owner: dict[str, Any], candidate_fd: int) -> str:
            try:
                fcntl.flock(candidate_fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except OSError:
                return OFFLINE_RESTORE_ALREADY_RUNNING_ERROR
            else:
                fcntl.flock(candidate_fd, fcntl.LOCK_UN)
                return RECOVERY_COMMAND_RUNNING_ERROR

        restore_fd = _acquire_advisory_lock_file(
            auth_restore_lock_path(),
            invalid_path_message="The Bookward engine lockfile path is invalid.",
            busy_message_for_owner=_restore_gate_busy,
        )
        _write_advisory_lock_owner_fd(restore_fd, purpose="restore")

    def _busy_message(owner: dict[str, Any], _candidate_fd: int) -> str:
        owner_purpose = owner.get("purpose")
        if purpose == "restore":
            if owner_purpose == "restore":
                return OFFLINE_RESTORE_ALREADY_RUNNING_ERROR
            return ENGINE_RUNNING_RESTORE_ERROR
        if owner_purpose == "restore" or _is_auth_restore_lock_exclusively_held():
            return OFFLINE_RESTORE_ALREADY_RUNNING_ERROR
        return ENGINE_ALREADY_RUNNING_ERROR

    try:
        fd = _acquire_advisory_lock_file(
            lock_path,
            invalid_path_message="The Bookward engine lockfile path is invalid.",
            busy_message_for_owner=_busy_message,
        )
        try:
            _write_advisory_lock_owner_fd(fd, purpose=purpose)
            yield lock_path
        finally:
            _release_advisory_lock_fd(fd, owner_pid=owner_pid)
    finally:
        if restore_fd is not None:
            _release_advisory_lock_fd(restore_fd, owner_pid=owner_pid)


@contextmanager
def guard_against_offline_auth_restore():
    """Hold a shared lock blocking concurrent offline registry restores during CLI recovery."""

    restore_lock = auth_restore_lock_path()
    owner_pid = os.getpid()
    fd = _acquire_advisory_lock_file(
        restore_lock,
        lock_mode=fcntl.LOCK_SH,
        invalid_path_message="The Bookward engine lockfile path is invalid.",
        busy_message_for_owner=lambda _owner, _fd: OFFLINE_RESTORE_ALREADY_RUNNING_ERROR,
    )
    try:
        yield restore_lock
    finally:
        _release_advisory_lock_fd(fd, owner_pid=owner_pid, clear_metadata=False)


def ensure_no_offline_auth_restore() -> None:
    """Reject online recovery CLI mutations while an offline registry restore holds the lock."""

    with guard_against_offline_auth_restore():
        return


@contextmanager
def profile_restore_lock(
    live_path: str | Path | None = None,
    *,
    purpose: Literal["restore", "recover", "clear-journal", "release-hold"] = "restore",
):
    """Serialize profile restore and CLI journal recovery across processes."""

    target = Path(live_path) if live_path is not None else profile_database_path()
    lock_path = profile_restore_lock_path(target)
    key = str(lock_path.resolve(strict=False))
    held: dict[str, list[int]] | None = getattr(
        _HELD_PROFILE_RESTORE_LOCKS, "locks", None
    )
    if held is None:
        held = {}
        _HELD_PROFILE_RESTORE_LOCKS.locks = held
    current_pid = os.getpid()
    existing = held.get(key)
    if existing is not None and existing[0] == current_pid:
        existing[2] += 1
        try:
            yield lock_path
        finally:
            existing[2] -= 1
        return

    fd = _acquire_advisory_lock_file(
        lock_path,
        invalid_path_message="The profile restore lockfile path is invalid.",
        busy_message_for_owner=lambda _owner, _fd: PROFILE_RESTORE_LOCK_BUSY_ERROR,
    )
    held[key] = [current_pid, fd, 1]
    try:
        _write_advisory_lock_owner_fd(fd, purpose=purpose)
        yield lock_path
    finally:
        held.pop(key, None)
        _release_advisory_lock_fd(fd, owner_pid=current_pid)


def _has_restore_journal(journal: Path | None = None) -> bool:
    target = journal if journal is not None else _restore_journal_path()
    try:
        os.lstat(target)
        return True
    except FileNotFoundError:
        return False
    except OSError:
        return True


def has_restore_journal(profile_id: str | None = None) -> bool:
    return _has_restore_journal(_restore_journal_path(profile_id))


def backup_directory() -> Path:
    configured = str(settings.backup_dir or "").strip()
    base = Path(configured) if configured else Path(settings.db).parent / "backups"
    profile_id = current_profile_id() or "legacy"
    return base if profile_id == "legacy" else base / profile_id


def auth_backup_directory() -> Path:
    configured = str(settings.backup_dir or "").strip()
    base = Path(configured) if configured else Path(settings.db).parent / "backups"
    return base / "auth-registry"


def backup_interval_hours() -> int:
    try:
        value = int(settings.backup_interval_hours)
    except (TypeError, ValueError):
        value = 24
    return max(0, min(BACKUP_INTERVAL_MAX_HOURS, value))


def backup_retention_count() -> int:
    try:
        value = int(settings.backup_retention_count)
    except (TypeError, ValueError):
        value = 7
    return max(1, min(BACKUP_RETENTION_MAX, value))


def _ensure_private_directory(
    directory: Path, *, require_write: bool = True
) -> None:
    try:
        dir_stat = os.lstat(directory)
    except FileNotFoundError as exc:
        if not require_write:
            raise BackupError(BACKUP_DIRECTORY_READ_ERROR) from exc
        try:
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            dir_stat = os.lstat(directory)
        except OSError as mkdir_exc:
            raise BackupError(BACKUP_DIRECTORY_WRITE_ERROR) from mkdir_exc
    except OSError as exc:
        raise BackupError(
            BACKUP_DIRECTORY_READ_ERROR
            if not os.access(directory, os.R_OK | os.X_OK)
            else BACKUP_DIRECTORY_WRITE_ERROR
        ) from exc

    if stat.S_ISLNK(dir_stat.st_mode):
        raise BackupError(BACKUP_DIRECTORY_SYMLINK_ERROR)
    if not stat.S_ISDIR(dir_stat.st_mode):
        raise BackupError("The backup directory permissions could not be secured.")

    identity = (dir_stat.st_dev, dir_stat.st_ino)
    chmod_error: OSError | None = None
    try:
        directory.chmod(0o700)
        clear_chmod_warning_inode(identity)
    except OSError as exc:
        if not is_tolerated_chmod_error(exc):
            raise BackupError(
                "The backup directory permissions could not be secured."
            ) from exc
        chmod_error = exc

    try:
        post_stat = os.lstat(directory)
    except OSError as exc:
        raise BackupError(BACKUP_DIRECTORY_READ_ERROR) from exc
    if stat.S_ISLNK(post_stat.st_mode):
        raise BackupError(BACKUP_DIRECTORY_SYMLINK_ERROR)
    if not stat.S_ISDIR(post_stat.st_mode):
        raise BackupError("The backup directory permissions could not be secured.")

    if not os.access(directory, os.R_OK | os.X_OK):
        raise BackupError(BACKUP_DIRECTORY_READ_ERROR)
    try:
        with os.scandir(directory):
            pass
    except OSError as exc:
        raise BackupError(BACKUP_DIRECTORY_READ_ERROR) from exc
    if require_write and not os.access(directory, os.W_OK | os.X_OK):
        raise BackupError(BACKUP_DIRECTORY_WRITE_ERROR)

    if chmod_error is not None:
        warn_identity = (post_stat.st_dev, post_stat.st_ino)
        if record_chmod_warning_inode(warn_identity):
            LOGGER.warning(
                "Could not restrict permissions on backup directory %s: %s",
                directory,
                chmod_error,
            )


def _id_time(backup_id: str) -> datetime | None:
    match = BACKUP_ID.fullmatch(backup_id)
    if not match:
        return None
    try:
        return datetime.strptime(match.group(1), "%Y%m%dT%H%M%SZ").replace(
            tzinfo=UTC
        )
    except ValueError:
        return None


def _auth_id_time(backup_id: str) -> datetime | None:
    match = AUTH_BACKUP_ID.fullmatch(backup_id)
    if not match:
        return None
    try:
        return datetime.strptime(match.group(1), "%Y%m%dT%H%M%SZ").replace(
            tzinfo=UTC
        )
    except ValueError:
        return None


def has_auth_backups() -> bool:
    directory = auth_backup_directory()
    try:
        if directory.is_symlink():
            return True
        if not directory.exists():
            return False
        if not directory.is_dir():
            return True
        for path in directory.iterdir():
            if path.is_symlink() or path.suffix != ".sqlite3":
                continue
            if _auth_id_time(path.stem) and path.is_file():
                return True
    except OSError:
        LOGGER.exception("Could not inspect the identity-registry backup directory")
        return True
    return False


def has_profile_backups() -> bool:
    directory = backup_directory()
    try:
        if directory.is_symlink():
            return True
        if not directory.exists():
            return False
        if not directory.is_dir():
            return True
        for path in directory.iterdir():
            if path.is_symlink() or path.suffix != ".sqlite3":
                continue
            if _id_time(path.stem) and path.is_file():
                return True
    except OSError:
        LOGGER.exception("Could not inspect the private Bookward backup directory")
        return True
    return False


def _backup_path(backup_id: str) -> Path:
    if not _id_time(backup_id):
        raise BackupError("Choose a valid Bookward backup.")
    directory = backup_directory()
    try:
        if not directory.is_symlink() and not directory.exists():
            raise BackupError("That backup is no longer available.")
    except BackupError:
        raise
    except OSError as exc:
        raise BackupError(BACKUP_DIRECTORY_READ_ERROR) from exc
    _ensure_private_directory(directory, require_write=False)
    try:
        resolved_directory = directory.resolve(strict=True)
        # Resolve requests against directory entries instead of turning the
        # request value into a filesystem path. This keeps malformed or
        # manipulated IDs from influencing path traversal, even if the ID
        # validation above is changed in the future.
        for candidate in directory.iterdir():
            if candidate.name != f"{backup_id}.sqlite3":
                continue
            if candidate.is_symlink() or not candidate.is_file():
                break
            resolved = candidate.resolve(strict=True)
            if resolved.parent != resolved_directory:
                break
            return resolved
    except OSError:
        pass
    raise BackupError("That backup is no longer available.")


def _key_sidecar(backup_path: Path) -> Path:
    return backup_path.with_name(f"{backup_path.stem}.secret.key")


def _has_configured_key() -> bool:
    return configured_secret_key() is not None


def _write_generated_key_sidecar(
    backup_path: Path, *, key_bytes: bytes | None = None
) -> None:
    """Keep the generated Fernet key beside its snapshot, mode 0600."""

    if _has_configured_key():
        return
    sidecar = _key_sidecar(backup_path)
    if sidecar.is_symlink():
        raise BackupError("This backup's generated encryption key is invalid.")
    if key_bytes is not None:
        key = key_bytes
    else:
        key_path = installation_key_path()
        with _key_file_lock(key_path):
            key = installation_key()
    Fernet(key)
    descriptor, name = tempfile.mkstemp(
        prefix=".bookward-key-", suffix=".tmp", dir=sidecar.parent
    )
    temporary = Path(name)
    descriptor_open = True
    try:
        _fchmod_private_fd(descriptor, label="snapshot key recovery file")
        descriptor_open = False
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(key)
            handle.flush()
            os.fsync(handle.fileno())
        if sidecar.is_symlink():
            raise BackupError("This backup's generated encryption key is invalid.")
        os.replace(temporary, sidecar)
        _chmod_private_file(sidecar)
    except Exception:
        if descriptor_open:
            os.close(descriptor)
        temporary.unlink(missing_ok=True)
        raise


def list_backups() -> list[dict]:
    _LAST_LIST_BACKUPS_ERROR.set(None)
    directory = backup_directory()
    try:
        if directory.is_symlink():
            _LAST_LIST_BACKUPS_ERROR.set(BACKUP_DIRECTORY_SYMLINK_ERROR)
            LOGGER.warning("Backup directory path is a symlink: %s", directory)
            return []
        if not directory.exists():
            return []
        if not directory.is_dir():
            _LAST_LIST_BACKUPS_ERROR.set(BACKUP_DIRECTORY_READ_ERROR)
            LOGGER.warning("Backup directory path is not a directory: %s", directory)
            return []
        _ensure_private_directory(directory, require_write=False)
        paths = list(directory.iterdir())
    except BackupError as exc:
        message = str(exc)
        _LAST_LIST_BACKUPS_ERROR.set(
            message if message in _SAFE_DIRECTORY_LIST_ERRORS else BACKUP_DIRECTORY_READ_ERROR
        )
        LOGGER.exception("Could not inspect the private Bookward backup directory")
        return []
    except OSError:
        _LAST_LIST_BACKUPS_ERROR.set(BACKUP_DIRECTORY_READ_ERROR)
        LOGGER.exception("Could not inspect the private Bookward backup directory")
        return []
    found = []
    for path in paths:
        if path.is_symlink() or path.suffix != ".sqlite3":
            continue
        backup_id = path.stem
        created_at = _id_time(backup_id)
        if not created_at or not path.is_file():
            continue
        try:
            stat_result = path.stat()
            created_iso = created_at.isoformat()
            details = {
                "id": backup_id,
                "created_at": created_iso,
                "size_bytes": stat_result.st_size,
                **_read_snapshot_manifest(path),
            }
            found.append(
                (
                    created_iso,
                    stat_result.st_mtime_ns,
                    backup_id,
                    details,
                )
            )
        except OSError:
            continue
    found.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
    return [item[3] for item in found]


def _set_last_error(message: str) -> None:
    journal = _restore_journal_path()
    if _has_restore_journal(journal):
        if message:
            _RESTORE_JOURNAL_ERRORS[str(journal)] = message[:300]
        else:
            _RESTORE_JOURNAL_ERRORS.pop(str(journal), None)
        return
    live_path = profile_database_path()
    if not live_path.is_file() or _file_size(live_path) == 0:
        return
    try:
        with database_lock(live_path).try_shared() as acquired:
            if not acquired:
                LOGGER.warning(
                    "Skipped persisting backup status while profile database is locked"
                )
                return
            with unbind_restore_epoch():
                upsert_setting(LAST_ERROR_KEY, message[:300])
    except ProfileDeletedError:
        return
    except Exception:
        LOGGER.exception("Could not persist backup status")


def _read_profile_restore_hold(
    path: Path, *, treat_uninitialized_as_held: bool = True
) -> str | bool | None:
    con = None
    try:
        if path.is_symlink():
            return True
        if not path.is_file() or path.stat().st_size == 0:
            return (
                _utc_now().isoformat(timespec="seconds")
                if treat_uninitialized_as_held
                else None
            )
        con = sqlite3.connect(
            path.resolve().as_uri() + "?mode=ro", uri=True, timeout=30
        )
        tables = {
            row[0]
            for row in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        }
        if "settings" in tables:
            found = con.execute(
                "SELECT value FROM settings WHERE key=?", (RECOVERY_HOLD_KEY,)
            ).fetchone()
            value = (found[0] or "").strip() if found else ""
            if value:
                return value
        if treat_uninitialized_as_held:
            applied = (
                "schema_migrations" in tables
                and con.execute(
                    "SELECT 1 FROM schema_migrations LIMIT 1"
                ).fetchone()
                is not None
            )
            has_legacy_rows = any(
                table in tables
                and con.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone()
                is not None
                for table in ("reads", "candidates", "sources")
            )
            if not applied and not has_legacy_rows:
                return _utc_now().isoformat(timespec="seconds")
        return None
    except (sqlite3.Error, OSError):
        return True
    finally:
        if con is not None:
            con.close()


def _read_auth_restore_hold(path: Path) -> str | bool | None:
    from .profiles import AUTH_SCHEMA_INITIALIZED_KEY

    con = None
    try:
        if not path.is_file() or path.stat().st_size == 0:
            return _utc_now().isoformat(timespec="seconds")
        con = sqlite3.connect(
            path.resolve().as_uri() + "?mode=ro", uri=True, timeout=30
        )
        tables = {
            row[0]
            for row in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        }
        if "auth_meta" in tables:
            found = con.execute(
                "SELECT value FROM auth_meta WHERE key=?", (AUTH_BACKUP_HOLD_KEY,)
            ).fetchone()
            value = (found[0] or "").strip() if found else ""
            if value:
                return value
        schema_initialized = (
            "auth_meta" in tables
            and con.execute(
                "SELECT 1 FROM auth_meta WHERE key=?",
                (AUTH_SCHEMA_INITIALIZED_KEY,),
            ).fetchone()
            is not None
        )
        has_existing_identities = any(
            table in tables
            and con.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone()
            is not None
            for table in ("accounts", "profiles")
        )
        if not schema_initialized and not has_existing_identities:
            return _utc_now().isoformat(timespec="seconds")
        return None
    except (sqlite3.Error, OSError):
        return True
    finally:
        if con is not None:
            con.close()


def _recovery_hold_value() -> str | bool | None:
    if _has_restore_journal():
        return True
    path = profile_database_path()
    if not path.is_file():
        return True if has_profile_backups() else None
    try:
        with connect() as con:
            found = con.execute(
                "SELECT value FROM settings WHERE key=?", (RECOVERY_HOLD_KEY,)
            ).fetchone()
            value = (found["value"] or "").strip() if found else ""
            return value or None
    except (sqlite3.Error, OSError):
        LOGGER.warning(
            "Could not read profile recovery hold status; failing closed",
            exc_info=True,
        )
        return True


def recovery_hold_active() -> bool:
    return bool(_recovery_hold_value())


def dismiss_recovery_hold(*, confirm: bool = False) -> dict:
    if not confirm:
        raise RecoveryHoldError(
            "Confirm keeping the current database before resuming scheduled backups."
        )
    with guard_against_offline_auth_restore():
        live_path = profile_database_path()
        lock = database_lock(live_path)
        if lock.is_deleted:
            raise ProfileDeletedError("Profile has been deleted")
        released = False
        with (
            _profile_backup_lock(live_path),
            profile_restore_lock(live_path, purpose="release-hold"),
            lock,
        ):
            if _has_restore_journal():
                raise BackupError(RESTORE_FENCE_DETAIL)
            if not live_path.is_file() or _file_size(live_path) == 0:
                raise BackupError(
                    "The profile database is not initialized; restore a snapshot or start Bookward before releasing the recovery hold."
                )
            try:
                with unbind_restore_epoch(), transaction() as con:
                    has_settings = (
                        con.execute(
                            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='settings'"
                        ).fetchone()
                        is not None
                    )
                    if not has_settings:
                        raise BackupError(
                            "The profile database is not initialized; restore a snapshot or start Bookward before releasing the recovery hold."
                        )
                    cursor = con.execute(
                        "DELETE FROM settings WHERE key=?", (RECOVERY_HOLD_KEY,)
                    )
                    released = cursor.rowcount > 0
            except BackupError:
                raise
            except (sqlite3.Error, OSError) as exc:
                raise BackupError(
                    "The profile database is unavailable; restore a snapshot before releasing the recovery hold."
                ) from exc
    return {**backup_status(), "released": released}


def _auth_recovery_hold_value() -> str | bool | None:
    from .profiles import auth_path

    registry = auth_path()
    if not registry.is_file():
        return True if has_auth_backups() else None
    con = None
    try:
        con = sqlite3.connect(
            registry.resolve().as_uri() + "?mode=ro", uri=True, timeout=30
        )
        found = con.execute(
            "SELECT value FROM auth_meta WHERE key=?", (AUTH_BACKUP_HOLD_KEY,)
        ).fetchone()
        value = (found[0] or "").strip() if found else ""
        return value or None
    except (sqlite3.Error, OSError):
        LOGGER.warning(
            "Could not read identity-registry recovery hold status; failing closed",
            exc_info=True,
        )
        return True
    finally:
        if con is not None:
            con.close()


def auth_recovery_hold_active() -> bool:
    return bool(_auth_recovery_hold_value())


def _profile_holds_pause_auth_retention() -> bool:
    from .profiles import profiles_journal_summary

    profiles_dir = Path(settings.db).parent / "profiles"
    try:
        if profiles_dir.exists():
            if profiles_dir.is_symlink() or not profiles_dir.is_dir():
                return True
            next(profiles_dir.iterdir(), None)
    except OSError:
        LOGGER.warning(
            "Could not inspect profile directory for recovery holds; failing closed",
            exc_info=True,
        )
        return True
    configured_backup = str(settings.backup_dir or "").strip()
    backup_base = (
        Path(configured_backup)
        if configured_backup
        else Path(settings.db).parent / "backups"
    )
    try:
        if backup_base.exists():
            if backup_base.is_symlink() or not backup_base.is_dir():
                return True
            next(backup_base.iterdir(), None)
    except OSError:
        LOGGER.warning(
            "Could not inspect backup directory for profile recovery holds; failing closed",
            exc_info=True,
        )
        return True
    try:
        summary = profiles_journal_summary(include_recovery_hold=True)
    except (sqlite3.Error, OSError, BackupError):
        LOGGER.warning(
            "Could not inspect profile recovery holds; failing closed",
            exc_info=True,
        )
        return True
    return any(
        bool(item.get("has_recovery_hold") or item.get("has_restore_journal"))
        for item in summary
    )


def auth_backup_retention_paused() -> bool:
    return auth_recovery_hold_active() or _profile_holds_pause_auth_retention()


def dismiss_auth_recovery_hold(*, confirm: bool = False) -> dict:
    if not confirm:
        raise RecoveryHoldError(
            "Confirm keeping the current account registry before resuming scheduled backups."
        )
    from .profiles import auth_path

    with guard_against_offline_auth_restore():
        path = auth_path()
        released = False
        with (
            _AUTH_BACKUP_LOCK,
            _profile_backup_lock(path),
            profile_restore_lock(path, purpose="release-hold"),
            database_lock(path),
        ):
            if not path.is_file() or _file_size(path) == 0:
                raise BackupError("The Bookward identity registry is not available.")
            try:
                con = sqlite3.connect(path, timeout=30)
            except sqlite3.Error as exc:
                raise BackupError("The Bookward identity registry is not available.") from exc
            try:
                con.execute("BEGIN IMMEDIATE")
                has_meta = (
                    con.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='auth_meta'"
                    ).fetchone()
                    is not None
                )
                if not has_meta:
                    raise BackupError("The Bookward identity registry is not available.")
                cursor = con.execute(
                    "DELETE FROM auth_meta WHERE key=?", (AUTH_BACKUP_HOLD_KEY,)
                )
                released = cursor.rowcount > 0
                con.commit()
            except BackupError:
                if con.in_transaction:
                    con.rollback()
                raise
            except (sqlite3.Error, OSError) as exc:
                if con.in_transaction:
                    con.rollback()
                raise BackupError("The Bookward identity registry is not available.") from exc
            except Exception:
                if con.in_transaction:
                    con.rollback()
                raise
            finally:
                con.close()
    return {**identity_backup_status(), "released": released}


def _file_size(path: Path) -> int:
    try:
        return path.stat().st_size if not path.is_symlink() and path.is_file() else 0
    except OSError:
        return 0


def database_storage_metrics(
    backups: list[dict] | None = None,
    *,
    skip_database: bool = False,
) -> dict:
    db_path = profile_database_path()
    if is_database_deleted(db_path):
        raise ProfileDeletedError("Profile has been deleted")
    wal_path = Path(f"{db_path}-wal")
    database_bytes = _file_size(db_path)
    wal_bytes = _file_size(wal_path)
    live_bytes = database_bytes + wal_bytes
    items = list_backups() if backups is None else backups
    backup_total_bytes = sum(int(item.get("size_bytes") or 0) for item in items)
    quota_bytes = int(MAX_STORED_EVIDENCE_BYTES)
    default_metrics = {
        "retention_enabled": False,
        "evidence_rotation_enabled": False,
        "database_size_bytes": database_bytes,
        "wal_size_bytes": wal_bytes,
        "live_size_bytes": live_bytes,
        "reclaimable_bytes": 0,
        "backup_total_size_bytes": backup_total_bytes,
        "auto_vacuum_mode": "none",
        "evidence_used_bytes": 0,
        "evidence_quota_bytes": quota_bytes,
        "evidence_high_watermark_bytes": int(quota_bytes * EVIDENCE_HIGH_WATERMARK_RATIO),
        "evidence_low_watermark_bytes": int(quota_bytes * EVIDENCE_LOW_WATERMARK_RATIO),
        "evidence_usage_ratio": 0.0,
        "evidence_status": "healthy",
        "evidence_complete_runs": 0,
        "evidence_incomplete_runs": 0,
    }
    if skip_database or not db_path.is_file() or _has_restore_journal():
        return default_metrics
    try:
        with connect() as con:
            page_size = int(con.execute("PRAGMA page_size").fetchone()[0] or 4096)
            freelist_count = int(con.execute("PRAGMA freelist_count").fetchone()[0] or 0)
            auto_vacuum_raw = int(con.execute("PRAGMA auto_vacuum").fetchone()[0] or 0)
            auto_vacuum_mode = {
                0: "none",
                1: "full",
                2: "incremental",
            }.get(auto_vacuum_raw, "none")
            evidence = evidence_budget_summary(con)
            return {
                "retention_enabled": is_storage_retention_enabled(con),
                "evidence_rotation_enabled": is_evidence_rotation_enabled(con),
                "database_size_bytes": database_bytes,
                "wal_size_bytes": wal_bytes,
                "live_size_bytes": live_bytes,
                "reclaimable_bytes": max(0, freelist_count * page_size),
                "backup_total_size_bytes": backup_total_bytes,
                "auto_vacuum_mode": auto_vacuum_mode,
                "evidence_used_bytes": int(evidence["used_bytes"]),
                "evidence_quota_bytes": int(evidence["quota_bytes"]),
                "evidence_high_watermark_bytes": int(evidence["high_watermark_bytes"]),
                "evidence_low_watermark_bytes": int(evidence["low_watermark_bytes"]),
                "evidence_usage_ratio": float(evidence["usage_ratio"]),
                "evidence_status": str(evidence["status"]),
                "evidence_complete_runs": int(evidence["complete_runs"]),
                "evidence_incomplete_runs": int(evidence["incomplete_runs"]),
            }
    except (sqlite3.Error, OSError):
        return default_metrics


def backup_status() -> dict:
    _LAST_LIST_BACKUPS_ERROR.set(None)
    backups = list_backups()
    directory_error = _LAST_LIST_BACKUPS_ERROR.get()
    last_error = None
    hold_value = None
    hold_active = False
    status_read_failed = False
    path = profile_database_path()
    journal = _restore_journal_path()
    fenced = _has_restore_journal(journal)
    if fenced:
        last_error = _RESTORE_JOURNAL_ERRORS.get(str(journal)) or RESTORE_FENCE_DETAIL
    else:
        try:
            if path.is_file():
                with connect() as con:
                    stored = dict(
                        con.execute(
                            "SELECT key,value FROM settings WHERE key IN (?,?)",
                            (LAST_ERROR_KEY, RECOVERY_HOLD_KEY),
                        ).fetchall()
                    )
                    last_error = stored.get(LAST_ERROR_KEY) or None
                    hold_value = (stored.get(RECOVERY_HOLD_KEY) or "").strip() or None
                    hold_active = bool(hold_value)
        except (sqlite3.Error, OSError):
            last_error = "Backup status is temporarily unavailable."
            hold_active = True
            status_read_failed = True
        if not last_error and directory_error:
            last_error = directory_error
    retention_paused = bool(
        hold_active
        or fenced
        or (not path.is_file() and has_profile_backups())
        or auth_recovery_hold_active()
    )
    storage = database_storage_metrics(
        backups, skip_database=fenced or status_read_failed
    )
    interval = backup_interval_hours()
    regular_backups = non_safety_backups(backups)
    last_success = (
        regular_backups[0]["created_at"]
        if regular_backups
        else (backups[0]["created_at"] if backups else None)
    )
    next_backup = None
    if interval and last_success and not hold_active and not fenced:
        parsed = datetime.fromisoformat(last_success)
        next_backup = (parsed + timedelta(hours=interval)).isoformat()
    return {
        "enabled": interval > 0,
        "interval_hours": interval,
        "retention_count": backup_retention_count(),
        "recovery_hold": hold_active,
        "recovery_hold_at": hold_value,
        "retention_paused": retention_paused,
        "last_success_at": last_success,
        "last_error": last_error,
        "next_backup_at": next_backup,
        "backups": backups,
        **storage,
    }


def maintenance_is_due(now: datetime | None = None) -> bool:
    db_path = profile_database_path()
    if is_database_deleted(db_path):
        raise ProfileDeletedError("Profile has been deleted")
    if not db_path.is_file() or _has_restore_journal():
        return False
    current = now or datetime.now(UTC)
    if current.tzinfo is None:
        current = current.replace(tzinfo=UTC)
    try:
        with connect() as con:
            hold_row = con.execute(
                "SELECT value FROM settings WHERE key=?",
                (RECOVERY_HOLD_KEY,),
            ).fetchone()
            if hold_row and (hold_row["value"] or "").strip():
                return False
            if not is_storage_retention_enabled(con):
                return False
            row = con.execute(
                "SELECT value FROM settings WHERE key=?",
                (MAINTENANCE_LAST_RUN_KEY,),
            ).fetchone()
            if not row or not row["value"]:
                return True
            last_run = datetime.fromisoformat(str(row["value"]))
            if last_run.tzinfo is None:
                last_run = last_run.replace(tzinfo=UTC)
    except (sqlite3.Error, OSError, ValueError):
        LOGGER.warning(
            "Could not inspect storage maintenance schedule; failing closed",
            exc_info=True,
        )
        return False
    return current.astimezone(UTC) - last_run.astimezone(UTC) >= timedelta(
        hours=MAINTENANCE_INTERVAL_HOURS
    )


def backup_is_due(now: datetime | None = None) -> bool:
    interval = backup_interval_hours()
    if interval <= 0:
        return False
    if recovery_hold_active():
        return False
    backups = non_safety_backups(list_backups())
    if not backups:
        return True
    latest = datetime.fromisoformat(backups[0]["created_at"])
    current = now or _utc_now()
    if current.tzinfo is None:
        current = current.replace(tzinfo=UTC)
    return current.astimezone(UTC) - latest >= timedelta(hours=interval)


def auth_backup_is_due(now: datetime | None = None) -> bool:
    interval = backup_interval_hours()
    if interval <= 0:
        return False
    if auth_recovery_hold_active():
        return False
    directory = auth_backup_directory()
    if not directory.is_dir():
        return True
    snapshots = []
    for path in directory.iterdir():
        if path.is_symlink() or path.suffix != ".sqlite3" or not path.is_file():
            continue
        created = _auth_id_time(path.stem)
        if created is not None:
            snapshots.append(created)
    if not snapshots:
        return True
    latest = max(snapshots)
    from .profiles import auth_path

    registry = auth_path()
    if registry.is_file():
        con = None
        try:
            con = sqlite3.connect(
                registry.resolve().as_uri() + "?mode=ro", uri=True, timeout=30
            )
            restored = con.execute(
                "SELECT value FROM auth_meta WHERE key=?",
                (AUTH_BACKUP_RESTORE_KEY,),
            ).fetchone()
            if restored and restored[0]:
                restored_at = datetime.fromisoformat(restored[0])
                if restored_at.tzinfo is None:
                    restored_at = restored_at.replace(tzinfo=UTC)
                latest = max(latest, restored_at.astimezone(UTC))
        except (sqlite3.Error, ValueError):
            pass
        finally:
            if con is not None:
                con.close()
    current = now or _utc_now()
    if current.tzinfo is None:
        current = current.replace(tzinfo=UTC)
    return current.astimezone(UTC) - latest >= timedelta(hours=interval)


def _record_auth_backup_state(*, attempted_at=None, success_at=None, restore_at=None, error=None) -> None:
    """Persist safe backup telemetry without making it part of profile data."""

    from .profiles import auth_path

    path = auth_path()
    if not path.is_file():
        return
    values = {}
    if attempted_at is not None:
        values[AUTH_BACKUP_ATTEMPT_KEY] = attempted_at
    if success_at is not None:
        values[AUTH_BACKUP_SUCCESS_KEY] = success_at
        values[AUTH_BACKUP_ERROR_KEY] = ""
    if restore_at is not None:
        values[AUTH_BACKUP_RESTORE_KEY] = restore_at
        values[AUTH_BACKUP_ERROR_KEY] = ""
    elif error is not None:
        values[AUTH_BACKUP_ERROR_KEY] = safe_error_message(error, limit=300)
    try:
        con = sqlite3.connect(path, timeout=30)
        try:
            for key, value in values.items():
                con.execute(
                    "INSERT INTO auth_meta(key,value) VALUES(?,?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (key, value),
                )
            con.commit()
        finally:
            con.close()
    except sqlite3.Error:
        LOGGER.exception("Could not persist identity-registry backup status")


def identity_backup_status() -> dict:
    """Return identity-registry backup metadata without exposing its contents."""

    from .profiles import auth_path

    state = {}
    registry = auth_path()
    hold_read_failed = False
    try:
        if registry.is_file():
            con = sqlite3.connect(registry.resolve().as_uri() + "?mode=ro", uri=True, timeout=30)
            try:
                state = dict(
                    con.execute(
                        "SELECT key,value FROM auth_meta WHERE key IN (?,?,?,?,?)",
                        (
                            AUTH_BACKUP_ERROR_KEY,
                            AUTH_BACKUP_ATTEMPT_KEY,
                            AUTH_BACKUP_SUCCESS_KEY,
                            AUTH_BACKUP_RESTORE_KEY,
                            AUTH_BACKUP_HOLD_KEY,
                        ),
                    ).fetchall()
                )
            finally:
                con.close()
    except (sqlite3.Error, OSError):
        state[AUTH_BACKUP_ERROR_KEY] = "Identity backup status is temporarily unavailable."
        hold_read_failed = True

    directory = auth_backup_directory()
    found_backups = []
    try:
        if directory.is_dir():
            for path in directory.iterdir():
                if (
                    path.is_symlink()
                    or not path.is_file()
                    or path.suffix != ".sqlite3"
                    or not AUTH_BACKUP_ID.fullmatch(path.stem)
                ):
                    continue
                match = AUTH_BACKUP_ID.fullmatch(path.stem)
                try:
                    stat_result = path.stat()
                    created = datetime.strptime(
                        match.group(1), "%Y%m%dT%H%M%SZ"
                    ).replace(tzinfo=UTC)
                    created_iso = created.isoformat()
                    details = {
                        "id": path.stem,
                        "created_at": created_iso,
                        "size_bytes": stat_result.st_size,
                    }
                    found_backups.append(
                        (
                            created_iso,
                            stat_result.st_mtime_ns,
                            path.stem,
                            details,
                        )
                    )
                except (OSError, ValueError):
                    continue
    except OSError:
        if not state.get(AUTH_BACKUP_ERROR_KEY):
            state[AUTH_BACKUP_ERROR_KEY] = "Identity backup files are temporarily unavailable."
    found_backups.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
    backups = [item[3] for item in found_backups]
    hold_value = (state.get(AUTH_BACKUP_HOLD_KEY) or "").strip() or None
    auth_hold_active = bool(
        hold_read_failed or bool(hold_value) or auth_recovery_hold_active()
    )
    retention_paused = bool(
        auth_hold_active or _profile_holds_pause_auth_retention()
    )
    return {
        "enabled": backup_interval_hours() > 0,
        "interval_hours": backup_interval_hours(),
        "retention_count": backup_retention_count(),
        "recovery_hold": auth_hold_active,
        "recovery_hold_at": hold_value,
        "retention_paused": retention_paused,
        "last_success_at": state.get(AUTH_BACKUP_SUCCESS_KEY)
        or (backups[0]["created_at"] if backups else None),
        "last_attempt_at": state.get(AUTH_BACKUP_ATTEMPT_KEY),
        "last_restore_at": state.get(AUTH_BACKUP_RESTORE_KEY),
        "last_error": state.get(AUTH_BACKUP_ERROR_KEY) or None,
        "backups": backups,
    }


def _pending_auth_scrubs_path() -> Path:
    from .profiles import auth_path

    registry = auth_path()
    return registry.with_name(f".{registry.name}.scrub-pending.json")


def _load_pending_auth_backup_scrubs_unlocked() -> list[dict[str, str]]:
    by_account: dict[str, dict[str, str]] = {}
    journal = _pending_auth_scrubs_path()
    if journal.is_file() and not journal.is_symlink():
        try:
            raw = json.loads(journal.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                for item in raw:
                    if not isinstance(item, dict):
                        continue
                    acct = str(item.get("account_id") or "").strip()
                    prof = str(item.get("profile_id") or "").strip()
                    uhash = str(item.get("username_sha256") or "").strip()
                    if acct and prof:
                        by_account[acct] = {
                            "account_id": acct,
                            "profile_id": prof,
                            "username_sha256": uhash,
                        }
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            LOGGER.warning("Could not read pending auth-backup scrub journal")

    profiles_dir = Path(settings.db).parent / "profiles"
    if profiles_dir.is_dir() and not profiles_dir.is_symlink():
        try:
            for marker in profiles_dir.iterdir():
                if (
                    marker.is_symlink()
                    or not marker.is_file()
                    or not marker.name.endswith(f".sqlite3{TOMBSTONE_SUFFIX}")
                ):
                    continue
                try:
                    payload = json.loads(marker.read_text(encoding="utf-8"))
                except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                    continue
                if not isinstance(payload, dict) or not payload.get("scrub_pending"):
                    continue
                acct = str(payload.get("account_id") or "").strip()
                prof = str(payload.get("profile_id") or "").strip()
                uhash = str(payload.get("username_sha256") or "").strip()
                if acct and prof and acct not in by_account:
                    by_account[acct] = {
                        "account_id": acct,
                        "profile_id": prof,
                        "username_sha256": uhash,
                    }
        except OSError:
            pass
    return list(by_account.values())


def _save_pending_auth_backup_scrubs_unlocked(entries: list[dict[str, str]]) -> None:
    journal = _pending_auth_scrubs_path()
    if not entries:
        journal.unlink(missing_ok=True)
        return
    journal.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    descriptor, temp_name = tempfile.mkstemp(
        prefix=".bookward-auth-scrub-pending-", suffix=".tmp", dir=journal.parent
    )
    temporary = Path(temp_name)
    descriptor_open = True
    try:
        _fchmod_private_fd(descriptor, label="pending auth scrub journal")
        descriptor_open = False
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(json.dumps(entries, sort_keys=True).encode("utf-8"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, journal)
        _chmod_private_file(journal)
    except Exception:
        if descriptor_open:
            os.close(descriptor)
        temporary.unlink(missing_ok=True)
        raise


def has_pending_auth_backup_scrubs() -> bool:
    with _AUTH_BACKUP_LOCK:
        return bool(_load_pending_auth_backup_scrubs_unlocked())


def pending_auth_backup_scrub_account_ids() -> set[str]:
    with _AUTH_BACKUP_LOCK:
        return {
            item["account_id"]
            for item in _load_pending_auth_backup_scrubs_unlocked()
        }


def record_pending_auth_backup_scrub(
    account_id: str,
    profile_id: str,
    normalized_username: str = "",
    *,
    username_sha256: str = "",
) -> str:
    resolved_hash = username_sha256 or (
        _sha256_hex(normalized_username) if normalized_username else ""
    )
    with _AUTH_BACKUP_LOCK:
        entries = [
            item
            for item in _load_pending_auth_backup_scrubs_unlocked()
            if item["account_id"] != account_id
        ]
        entries.append(
            {
                "account_id": account_id,
                "profile_id": profile_id,
                "username_sha256": resolved_hash,
            }
        )
        _save_pending_auth_backup_scrubs_unlocked(entries)
        if profile_id != "legacy":
            update_tombstone_marker(
                profile_id,
                scrub_pending=True,
                account_id=account_id,
                username_sha256=resolved_hash,
            )
    return resolved_hash


def complete_auth_backup_scrub(
    account_id: str,
    profile_id: str,
    normalized_username: str = "",
    *,
    username_sha256: str = "",
    create_snapshot: bool = True,
) -> None:
    from .profiles import auth_path

    with _AUTH_BACKUP_LOCK, _profile_backup_lock(auth_path()):
        scrub_account_from_auth_backups(
            account_id,
            profile_id,
            normalized_username,
            username_sha256=username_sha256,
        )
        if create_snapshot and not auth_recovery_hold_active():
            _create_auth_backup_unlocked(prune=True)
        remaining = [
            item
            for item in _load_pending_auth_backup_scrubs_unlocked()
            if item["account_id"] != account_id
        ]
        _save_pending_auth_backup_scrubs_unlocked(remaining)
        if profile_id != "legacy":
            update_tombstone_marker(profile_id, scrub_pending=False)


def retry_pending_auth_backup_scrubs(*, create_snapshot: bool = True) -> int:
    from .profiles import auth_path

    registry = auth_path()
    with _AUTH_BACKUP_LOCK, _profile_backup_lock(registry):
        entries = _load_pending_auth_backup_scrubs_unlocked()
        if not entries:
            return 0
        live_account_ids: set[str] = set()
        if registry.is_file():
            con = sqlite3.connect(
                registry.resolve().as_uri() + "?mode=ro", uri=True, timeout=30
            )
            try:
                placeholders = ",".join("?" for _ in entries)
                live_account_ids = {
                    str(row[0])
                    for row in con.execute(
                        f"SELECT id FROM accounts WHERE id IN ({placeholders})",
                        [item["account_id"] for item in entries],
                    )
                }
            except sqlite3.Error:
                pass
            finally:
                con.close()
        ready_entries = [
            item for item in entries if item["account_id"] not in live_account_ids
        ]
        still_pending = [
            item for item in entries if item["account_id"] in live_account_ids
        ]
        if not ready_entries:
            return 0
        try:
            for item in ready_entries:
                scrub_account_from_auth_backups(
                    item["account_id"],
                    item["profile_id"],
                    username_sha256=item.get("username_sha256", ""),
                )
            if create_snapshot and not still_pending and not auth_recovery_hold_active():
                _create_auth_backup_unlocked(prune=True)
        except (BackupError, OSError) as exc:
            _record_auth_backup_state(error=exc)
            raise
        _save_pending_auth_backup_scrubs_unlocked(still_pending)
        for item in ready_entries:
            if item["profile_id"] != "legacy":
                update_tombstone_marker(item["profile_id"], scrub_pending=False)
        return len(ready_entries)


def create_auth_backup(*, prune: bool = True) -> dict:
    """Snapshot the account/profile registry alongside personal database backups."""
    from .profiles import auth_path

    with _AUTH_BACKUP_LOCK, _profile_backup_lock(auth_path()):
        if _load_pending_auth_backup_scrubs_unlocked():
            retry_pending_auth_backup_scrubs(create_snapshot=False)
        return _create_auth_backup_unlocked(prune=prune)


def _create_auth_backup_unlocked(*, prune: bool = True) -> dict:
    from .profiles import auth_path

    source_path = auth_path()
    if not source_path.is_file():
        raise BackupError("The Bookward identity registry is not available for backup.")
    attempted_at = datetime.now(UTC).isoformat(timespec="seconds")
    _record_auth_backup_state(attempted_at=attempted_at)
    directory = auth_backup_directory()
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    backup_id = f"bookward-auth-{stamp}-{uuid.uuid4().hex[:8]}"
    destination = directory / f"{backup_id}.sqlite3"
    temporary = None
    source = target = None
    sidecar_written = False
    destination_written = False
    try:
        _ensure_private_directory(directory)
        descriptor, name = tempfile.mkstemp(prefix=".bookward-auth-", suffix=".tmp", dir=directory)
        temporary = Path(name)
        try:
            _fchmod_private_fd(descriptor, label="identity-registry backup")
        finally:
            os.close(descriptor)
        source = sqlite3.connect(source_path.resolve().as_uri() + "?mode=ro", uri=True, timeout=30)
        target = sqlite3.connect(temporary, timeout=30)
        source.backup(target)
        integrity = target.execute("PRAGMA integrity_check").fetchone()
        if not integrity or integrity[0] != "ok" or target.execute("PRAGMA foreign_key_check").fetchone():
            raise BackupError("The identity registry backup could not be verified.")
        target.commit()
        target.close(); target = None
        source.close(); source = None
        with temporary.open("rb") as handle:
            os.fsync(handle.fileno())
        if not _has_configured_key():
            registry_key_path = auth_registry_key_path()
            if registry_key_path.is_symlink():
                raise BackupError(
                    "The identity-registry encryption key file cannot be a symlink."
                )
            registry_key_bytes = read_valid_fernet_key(registry_key_path)
            if registry_key_bytes is not None:
                _write_generated_key_sidecar(destination, key_bytes=registry_key_bytes)
                sidecar_written = True
        os.replace(temporary, destination)
        destination_written = True
        _chmod_private_file(destination)
        directory_fd = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
        # The snapshot is published; a later pruning failure must not remove it.
        destination_written = sidecar_written = False
        if prune and not auth_backup_retention_paused():
            retention = backup_retention_count()
            snapshots = sorted(
                (
                    path
                    for path in directory.iterdir()
                    if path.is_file()
                    and not path.is_symlink()
                    and path.suffix == ".sqlite3"
                    and AUTH_BACKUP_ID.fullmatch(path.stem)
                ),
                key=lambda path: path.stat().st_mtime_ns,
                reverse=True,
            )
            retained_ids = {path.stem for path in snapshots[:retention]}
            for old in snapshots[retention:]:
                old.unlink(missing_ok=True)
                old_sidecar = _key_sidecar(old)
                if not old_sidecar.is_symlink():
                    old_sidecar.unlink(missing_ok=True)
            for sidecar in directory.glob("bookward-auth-*.secret.key"):
                sidecar_id = sidecar.name.removesuffix(".secret.key")
                if sidecar_id not in retained_ids and not sidecar.is_symlink():
                    try:
                        sidecar.unlink(missing_ok=True)
                    except OSError:
                        LOGGER.warning(
                            "Could not remove an orphaned identity-registry key recovery file"
                        )
        created_at = datetime.now(UTC).isoformat(timespec="seconds")
        _record_auth_backup_state(success_at=created_at)
        return {"id": backup_id, "created_at": created_at, "size_bytes": destination.stat().st_size}
    except Exception as exc:
        _record_auth_backup_state(error=exc)
        if destination_written:
            try:
                destination.unlink(missing_ok=True)
            except OSError:
                LOGGER.exception("Could not remove an incomplete identity-registry backup")
        if sidecar_written:
            try:
                sidecar_path = _key_sidecar(destination)
                if not sidecar_path.is_symlink():
                    sidecar_path.unlink(missing_ok=True)
            except OSError:
                LOGGER.exception(
                    "Could not remove an incomplete identity-registry key recovery file"
                )
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                LOGGER.exception("Could not remove an incomplete identity-registry backup")
        raise
    finally:
        if target is not None:
            target.close()
        if source is not None:
            source.close()


def _register_auth_scrub_functions(con: sqlite3.Connection) -> None:
    con.create_function("sha256_hex", 1, _sha256_hex, deterministic=True)
    con.create_function(
        "lockout_username_sha256",
        1,
        _lockout_notice_username_sha256,
        deterministic=True,
    )


def _scrub_account_rows_in_connection(
    con: sqlite3.Connection,
    *,
    account_id: str = "",
    profile_id: str = "",
    normalized_username: str = "",
    username_sha256: str = "",
    tables: set[str] | None = None,
) -> int:
    target_hash = username_sha256 or (
        _sha256_hex(normalized_username) if normalized_username else ""
    )
    resolved_tables = (
        tables
        if tables is not None
        else {
            item[0]
            for item in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
    )
    changed = 0
    if "login_attempts" in resolved_tables:
        if normalized_username:
            changed += max(
                0,
                con.execute(
                    "DELETE FROM login_attempts WHERE normalized_username=?",
                    (normalized_username,),
                ).rowcount,
            )
        elif target_hash:
            changed += max(
                0,
                con.execute(
                    "DELETE FROM login_attempts WHERE sha256_hex(normalized_username)=?",
                    (target_hash,),
                ).rowcount,
            )
    if account_id:
        if "oidc_identities" in resolved_tables:
            changed += max(
                0,
                con.execute(
                    "DELETE FROM oidc_identities WHERE account_id=?",
                    (account_id,),
                ).rowcount,
            )
        if "auth_sessions" in resolved_tables:
            changed += max(
                0,
                con.execute(
                    "DELETE FROM auth_sessions WHERE account_id=?",
                    (account_id,),
                ).rowcount,
            )
        if "auth_transactions" in resolved_tables:
            changed += max(
                0,
                con.execute(
                    "DELETE FROM auth_transactions WHERE account_id=?",
                    (account_id,),
                ).rowcount,
            )
        if "accounts" in resolved_tables:
            changed += max(
                0,
                con.execute(
                    "DELETE FROM accounts WHERE id=?",
                    (account_id,),
                ).rowcount,
            )
    if "auth_meta" in resolved_tables:
        if account_id:
            changed += max(
                0,
                con.execute(
                    "DELETE FROM auth_meta WHERE key=?",
                    (f"erasure_pending:{account_id}",),
                ).rowcount,
            )
        if normalized_username:
            notice_prefix = (
                f"lockout_notice:{len(normalized_username)}:{normalized_username}:"
            )
            notice_end = (
                f"lockout_notice:{len(normalized_username)}:{normalized_username};"
            )
            changed += max(
                0,
                con.execute(
                    "DELETE FROM auth_meta WHERE key>=? AND key<?",
                    (notice_prefix, notice_end),
                ).rowcount,
            )
        elif target_hash:
            changed += max(
                0,
                con.execute(
                    "DELETE FROM auth_meta WHERE key>='lockout_notice:' AND key<'lockout_notice;' "
                    "AND lockout_username_sha256(key)=?",
                    (target_hash,),
                ).rowcount,
            )
    if profile_id and "api_tokens" in resolved_tables:
        changed += max(
            0,
            con.execute(
                "DELETE FROM api_tokens WHERE profile_id=?",
                (profile_id,),
            ).rowcount,
        )
    if profile_id and "feed_tokens" in resolved_tables:
        changed += max(
            0,
            con.execute(
                "DELETE FROM feed_tokens WHERE profile_id=?",
                (profile_id,),
            ).rowcount,
        )
    if profile_id and "profiles" in resolved_tables:
        if profile_id != "legacy":
            has_other_account = (
                "accounts" in resolved_tables
                and con.execute(
                    "SELECT 1 FROM accounts WHERE profile_id=? LIMIT 1",
                    (profile_id,),
                ).fetchone()
                is not None
            )
            if not has_other_account:
                changed += max(
                    0,
                    con.execute(
                        "DELETE FROM profiles WHERE id=?",
                        (profile_id,),
                    ).rowcount,
                )
        else:
            has_legacy_account = (
                "accounts" in resolved_tables
                and con.execute(
                    "SELECT 1 FROM accounts WHERE profile_id='legacy' LIMIT 1"
                ).fetchone()
                is not None
            )
            if not has_legacy_account:
                row_state = con.execute(
                    "SELECT status,display_name FROM profiles WHERE id='legacy'"
                ).fetchone()
                if row_state and (
                    row_state[0] != "disabled"
                    or row_state[1] != "My profile"
                ):
                    changed += max(
                        0,
                        con.execute(
                            "UPDATE profiles SET status='disabled',display_name='My profile' WHERE id='legacy'"
                        ).rowcount,
                    )
    return changed


def scrub_account_from_auth_backups(
    account_id: str,
    profile_id: str,
    normalized_username: str = "",
    *,
    username_sha256: str = "",
) -> int:
    """Remove an erased account's rows and vacuum older auth-registry snapshots."""

    from .profiles import auth_path

    target_hash = username_sha256 or (
        _sha256_hex(normalized_username) if normalized_username else ""
    )
    with _AUTH_BACKUP_LOCK, _profile_backup_lock(auth_path()):
        directory = auth_backup_directory()
        if directory.is_symlink():
            raise BackupError("The identity-registry backup directory is invalid.")
        if not directory.exists():
            return 0
        _ensure_private_directory(directory)
        entries = list(directory.iterdir())

        scrubbed = 0
        deferred_error: Exception | None = None
        for snapshot_path in entries:
            if (
                snapshot_path.is_symlink()
                or not snapshot_path.is_file()
                or snapshot_path.suffix != ".sqlite3"
                or not AUTH_BACKUP_ID.fullmatch(snapshot_path.stem)
            ):
                continue
            staged = None
            con = None
            vacuum_con = None
            try:
                orig_stat = snapshot_path.stat()
                descriptor, temp_name = tempfile.mkstemp(
                    prefix=".bookward-auth-scrub-", suffix=".tmp", dir=directory
                )
                try:
                    _fchmod_private_fd(descriptor, label="identity-registry scrub copy")
                finally:
                    os.close(descriptor)
                staged = Path(temp_name)
                shutil.copyfile(snapshot_path, staged)
                _chmod_private_file(staged, require_write=True)

                con = sqlite3.connect(staged, timeout=30)
                _register_auth_scrub_functions(con)
                con.execute("PRAGMA foreign_keys=ON")
                con.execute("PRAGMA busy_timeout=5000")
                con.execute("PRAGMA secure_delete=ON")
                tables = {
                    item[0]
                    for item in con.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    )
                }
                con.execute("BEGIN IMMEDIATE")
                changed = _scrub_account_rows_in_connection(
                    con,
                    account_id=account_id,
                    profile_id=profile_id,
                    normalized_username=normalized_username,
                    username_sha256=target_hash,
                    tables=tables,
                )
                con.commit()
                con.close()
                con = None

                if changed > 0:
                    vacuum_con = sqlite3.connect(staged, timeout=30, isolation_level=None)
                    vacuum_con.execute("PRAGMA busy_timeout=5000")
                    vacuum_con.execute("VACUUM")
                    vacuum_con.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
                    integrity = vacuum_con.execute("PRAGMA integrity_check").fetchone()
                    if (
                        not integrity
                        or integrity[0] != "ok"
                        or vacuum_con.execute("PRAGMA foreign_key_check").fetchone()
                    ):
                        raise BackupError("Scrubbed identity-registry snapshot failed integrity check.")
                    vacuum_con.close()
                    vacuum_con = None
                    with staged.open("rb") as handle:
                        os.fsync(handle.fileno())
                    _chmod_private_file(staged)
                    os.utime(staged, ns=(orig_stat.st_atime_ns, orig_stat.st_mtime_ns))
                    os.replace(staged, snapshot_path)
                    staged = None
                    scrubbed += 1
            except Exception as exc:
                is_confirmed_corrupt = _is_sqlite_corruption_error(
                    exc
                ) and _is_auth_snapshot_corrupt_readonly(snapshot_path)
                if is_confirmed_corrupt:
                    if auth_recovery_hold_active():
                        LOGGER.warning(
                            "Deferring removal of corrupt identity-registry snapshot %s while recovery hold is active",
                            snapshot_path.name,
                        )
                        if deferred_error is None:
                            deferred_error = BackupError(
                                "Recovery hold is active; corrupt snapshot removal is deferred."
                            )
                    else:
                        LOGGER.warning(
                            "Removing unreadable identity-registry snapshot %s during account erasure",
                            snapshot_path.name,
                        )
                        try:
                            snapshot_path.unlink(missing_ok=True)
                            _remove_sidecars(snapshot_path)
                        except OSError as unlink_exc:
                            LOGGER.exception(
                                "Could not remove damaged identity-registry snapshot %s",
                                snapshot_path.name,
                            )
                            if deferred_error is None:
                                deferred_error = unlink_exc
                        else:
                            if snapshot_path.exists() and deferred_error is None:
                                deferred_error = exc
                else:
                    LOGGER.warning(
                        "Deferring scrub of identity-registry snapshot %s after retryable error: %s",
                        snapshot_path.name,
                        _safe_scrub_error_reason(exc),
                    )
                    if deferred_error is None:
                        deferred_error = exc
            finally:
                if con is not None:
                    con.close()
                if vacuum_con is not None:
                    vacuum_con.close()
                if staged is not None:
                    staged.unlink(missing_ok=True)
                    _remove_sidecars(staged)

        if scrubbed > 0:
            try:
                directory_fd = os.open(directory, os.O_RDONLY)
                try:
                    os.fsync(directory_fd)
                finally:
                    os.close(directory_fd)
            except OSError:
                pass
        if deferred_error is not None:
            reason = _safe_scrub_error_reason(deferred_error)
            raise BackupError(
                f"Could not scrub all identity-registry snapshots: {reason}"
            ) from deferred_error
        return scrubbed


def _validate_auth_snapshot(path: Path) -> None:
    con = None
    try:
        con = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=30)
        integrity = con.execute("PRAGMA integrity_check").fetchone()
        if not integrity or integrity[0] != "ok" or con.execute("PRAGMA foreign_key_check").fetchone():
            raise BackupError("That identity-registry snapshot is damaged.")
        tables = {
            item[0]
            for item in con.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        required = {"auth_meta", "profiles", "accounts", "oidc_identities", "auth_sessions", "api_tokens"}
        if not required <= tables:
            raise BackupError("That file is not a Bookward identity-registry backup.")
    except BackupError:
        raise
    except (OSError, sqlite3.Error) as exc:
        raise BackupError("That identity-registry snapshot is damaged.") from exc
    finally:
        if con is not None:
            con.close()


def _replace_auth_registry(staged: Path, live: Path, on_replace=None) -> None:
    from .profiles import invalidate_auth_caches

    if live.is_file():
        checkpoint = None
        try:
            checkpoint = sqlite3.connect(live, timeout=30)
            result = checkpoint.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            if result and result[0] != 0:
                raise BackupError(
                    "The active identity registry could not be safely closed for restore."
                )
        except BackupError:
            raise
        except sqlite3.DatabaseError as exc:
            if _is_sqlite_lock_error(exc):
                raise BackupError(
                    "The active identity registry could not be safely closed for restore."
                ) from exc
            if _is_sqlite_corruption_error(exc):
                LOGGER.warning(
                    "Skipping WAL checkpoint for corrupt identity registry before restore: %s",
                    safe_error_message(exc, limit=160),
                )
            else:
                raise BackupError(
                    "The active identity registry could not be safely closed for restore."
                ) from exc
        except sqlite3.Error as exc:
            raise BackupError(
                "The active identity registry could not be safely closed for restore."
            ) from exc
        finally:
            if checkpoint is not None:
                checkpoint.close()
    _remove_sidecars(live)
    os.replace(staged, live)
    invalidate_auth_caches(clear_all=True)
    clear_auth_registry_key_cache()
    if on_replace is not None:
        on_replace()
    _chmod_private_file(live, require_write=True)
    directory_fd = os.open(live.parent, os.O_RDONLY)
    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)


def _scrub_tombstoned_entries_from_staged_auth(
    staged: Path,
) -> list[dict[str, str]]:
    pending_by_account = {
        item["account_id"]: item
        for item in _load_pending_auth_backup_scrubs_unlocked()
    }
    scrubbed_entries: list[dict[str, str]] = []
    changed = 0
    con = sqlite3.connect(staged, timeout=30)
    try:
        _register_auth_scrub_functions(con)
        con.execute("PRAGMA foreign_keys=ON")
        con.execute("PRAGMA busy_timeout=5000")
        con.execute("PRAGMA secure_delete=ON")
        tables = {
            item[0]
            for item in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        con.execute("BEGIN IMMEDIATE")
        staged_pending_ids: set[str] = set()
        if "auth_meta" in tables:
            for (meta_key,) in con.execute(
                "SELECT key FROM auth_meta WHERE key LIKE 'erasure_pending:%'"
            ):
                acct_id = str(meta_key).removeprefix("erasure_pending:").strip()
                if acct_id:
                    staged_pending_ids.add(acct_id)

        handled_profiles: set[str] = set()
        if "accounts" in tables:
            account_rows = [
                (str(r[0]), str(r[1]), str(r[2] or ""))
                for r in con.execute(
                    "SELECT id, profile_id, normalized_username FROM accounts"
                )
            ]
            for acct_id, prof_id, norm_user in account_rows:
                tombstoned = (
                    prof_id != "legacy"
                    and _is_tombstoned_on_disk(profile_database_path(prof_id))
                )
                if (
                    not tombstoned
                    and acct_id not in pending_by_account
                    and acct_id not in staged_pending_ids
                ):
                    continue
                pending_info = pending_by_account.get(acct_id, {})
                marker = read_tombstone_marker(prof_id) or {}
                uhash = (
                    (_sha256_hex(norm_user) if norm_user else "")
                    or str(pending_info.get("username_sha256") or "").strip()
                    or str(marker.get("username_sha256") or "").strip()
                )
                changed += _scrub_account_rows_in_connection(
                    con,
                    account_id=acct_id,
                    profile_id=prof_id,
                    normalized_username=norm_user,
                    username_sha256=uhash,
                    tables=tables,
                )
                handled_profiles.add(prof_id)
                scrubbed_entries.append(
                    {
                        "account_id": acct_id,
                        "profile_id": prof_id,
                        "normalized_username": norm_user,
                        "username_sha256": uhash,
                    }
                )

        if "profiles" in tables:
            orphan_prof_ids = [
                str(r[0])
                for r in con.execute("SELECT id FROM profiles WHERE id!='legacy'")
                if str(r[0]) not in handled_profiles
            ]
            for prof_id in orphan_prof_ids:
                if not _is_tombstoned_on_disk(profile_database_path(prof_id)):
                    continue
                marker = read_tombstone_marker(prof_id) or {}
                marker_acct = str(marker.get("account_id") or "").strip()
                marker_hash = str(marker.get("username_sha256") or "").strip()
                changed += _scrub_account_rows_in_connection(
                    con,
                    account_id=marker_acct,
                    profile_id=prof_id,
                    normalized_username="",
                    username_sha256=marker_hash,
                    tables=tables,
                )
                scrubbed_entries.append(
                    {
                        "account_id": marker_acct,
                        "profile_id": prof_id,
                        "normalized_username": "",
                        "username_sha256": marker_hash,
                    }
                )

        con.commit()
    finally:
        con.close()

    if changed > 0:
        vacuum_con = sqlite3.connect(staged, timeout=30, isolation_level=None)
        try:
            vacuum_con.execute("PRAGMA busy_timeout=5000")
            vacuum_con.execute("VACUUM")
            vacuum_con.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        finally:
            vacuum_con.close()
    return scrubbed_entries


def _profile_id_from_profiles_entry(name: str) -> str | None:
    if name.startswith(".") and name.endswith(f".sqlite3{TOMBSTONE_SUFFIX}"):
        candidate = name[1:].removesuffix(f".sqlite3{TOMBSTONE_SUFFIX}")
        return candidate if re.fullmatch(r"[0-9a-f]{32}", candidate) else None
    for suffix in (
        ".sqlite3.secret.key",
        ".sqlite3-wal",
        ".sqlite3-shm",
        ".sqlite3-journal",
        ".sqlite3",
    ):
        if name.endswith(suffix):
            candidate = name.removesuffix(suffix)
            return candidate if re.fullmatch(r"[0-9a-f]{32}", candidate) else None
    for suffix in (
        f"{RESTORE_JOURNAL_NAME}.key",
        RESTORE_JOURNAL_NAME,
        ".sqlite3.restore.lock",
    ):
        if name.startswith(".") and name.endswith(suffix):
            candidate = name[1:].removesuffix(suffix)
            return candidate if re.fullmatch(r"[0-9a-f]{32}", candidate) else None
    return None


def _collect_tombstoned_profile_ids() -> list[str]:
    profiles_dir = Path(settings.db).parent / "profiles"
    if not profiles_dir.exists():
        return []
    if profiles_dir.is_symlink() or not profiles_dir.is_dir():
        raise BackupError("The profile database directory is invalid.")
    _ensure_private_directory(profiles_dir, require_write=False)
    tombstoned: set[str] = set()
    for entry in profiles_dir.iterdir():
        pid = _profile_id_from_profiles_entry(entry.name)
        if pid and _is_tombstoned_on_disk(profile_database_path(pid)):
            tombstoned.add(pid)
    return sorted(tombstoned)


def restore_auth_backup(backup_id: str) -> dict:
    """Restore a staged registry, retaining a pre-restore safety snapshot.

    This is an operator recovery action and must only run with the engine
    stopped. It is intentionally not exposed as a browser route.
    """
    from .profiles import auth_path

    with (
        engine_process_lock(purpose="restore"),
        _AUTH_BACKUP_LOCK,
        _profile_backup_lock(auth_path()),
    ):
        return _restore_auth_backup_unlocked(backup_id)


def _restore_auth_backup_unlocked(backup_id: str) -> dict:
    if not AUTH_BACKUP_ID.fullmatch(backup_id):
        raise BackupError("Choose a valid identity-registry snapshot.")
    directory = auth_backup_directory()
    path = directory / f"{backup_id}.sqlite3"
    if path.is_symlink() or not path.is_file() or path.resolve().parent != directory.resolve():
        raise BackupError("That identity-registry snapshot is unavailable.")
    _validate_auth_snapshot(path)
    source_key_sidecar = resolve_snapshot_key_sidecar(
        path,
        error_cls=BackupError,
        require_when_unconfigured=False,
    )
    from .auth_retention import prune_auth_registry
    from .profiles import (
        AUTH_SCHEMA_INITIALIZED_KEY,
        auth_path,
        iso,
        migrate_auth_schema,
        utc_now,
    )

    live = auth_path()
    live_hold = _read_auth_restore_hold(live)
    live.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    descriptor, name = tempfile.mkstemp(
        prefix=".bookward-auth-restore-", suffix=".sqlite3", dir=live.parent
    )
    try:
        _fchmod_private_fd(descriptor, label="staged identity registry")
    finally:
        os.close(descriptor)
    staged = Path(name)
    replaced = False
    safety_backup = None

    def mark_replaced():
        nonlocal replaced
        replaced = True

    try:
        shutil.copyfile(path, staged)
        _chmod_private_file(staged, require_write=True)
        migrate_auth_schema(staged)
        now_dt = utc_now()
        now_iso = iso(now_dt)
        con = sqlite3.connect(staged, timeout=30)
        try:
            con.execute("PRAGMA foreign_keys=ON")
            con.execute("BEGIN IMMEDIATE")
            staged_hold_row = con.execute(
                "SELECT value FROM auth_meta WHERE key=?",
                (AUTH_BACKUP_HOLD_KEY,),
            ).fetchone()
            staged_hold = (
                (staged_hold_row[0] or "").strip() if staged_hold_row else ""
            )
            hold_to_keep: str | None = None
            if isinstance(live_hold, str):
                hold_to_keep = live_hold
            elif live_hold is True:
                hold_to_keep = staged_hold or now_iso
            con.execute("UPDATE api_tokens SET revoked_at=COALESCE(revoked_at,?)", (now_iso,))
            if (
                con.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='feed_tokens'"
                ).fetchone()
                is not None
            ):
                con.execute(
                    "UPDATE feed_tokens SET revoked_at=COALESCE(revoked_at,?)",
                    (now_iso,),
                )
            # A link redeemed or revoked after the snapshot looks unused in it.
            if (
                con.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='password_setup_tokens'"
                ).fetchone()
                is not None
            ):
                con.execute(
                    "UPDATE password_setup_tokens SET revoked_at=COALESCE(revoked_at,?) WHERE used_at IS NULL",
                    (now_iso,),
                )
            con.execute("DELETE FROM auth_transactions")
            con.execute("DELETE FROM login_attempts")
            con.execute(
                "DELETE FROM auth_meta WHERE key='setup_token_hash' OR (key>='lockout_notice:' AND key<'lockout_notice;')"
            )
            if hold_to_keep is not None:
                con.execute(
                    "INSERT INTO auth_meta(key,value) VALUES(?,?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (AUTH_BACKUP_HOLD_KEY, hold_to_keep),
                )
            else:
                con.execute(
                    "DELETE FROM auth_meta WHERE key=?",
                    (AUTH_BACKUP_HOLD_KEY,),
                )
            con.execute(
                "INSERT OR IGNORE INTO auth_meta(key,value) VALUES(?,?)",
                (AUTH_SCHEMA_INITIALIZED_KEY, "1"),
            )
            reseal_summary = reseal_staged_auth_database(
                con,
                source_key_sidecar,
                error_cls=BackupError,
            )
            install_key_unreadable = reseal_summary["unreadable_install_key"]
            con.commit()
        finally:
            con.close()
        prune_auth_registry(now=now_dt, db_path=staged, purge_all_sessions=True)
        scrubbed_tombstones = _scrub_tombstoned_entries_from_staged_auth(staged)
        check_con = sqlite3.connect(staged, timeout=30)
        try:
            check_con.execute("PRAGMA foreign_keys=ON")
            integrity = check_con.execute("PRAGMA integrity_check").fetchone()
            if (
                not integrity
                or integrity[0] != "ok"
                or check_con.execute("PRAGMA foreign_key_check").fetchone()
            ):
                raise BackupError("The restored identity registry failed integrity checks.")
        finally:
            check_con.close()
        with staged.open("rb") as handle:
            os.fsync(handle.fileno())
        tombstoned_on_disk = _collect_tombstoned_profile_ids()
        # Protect the selected snapshot from retention pruning before taking
        # the safety copy, and preserve the operator safety copy itself.
        can_snapshot_live = (
            live.is_file() and _file_size(live) > 0 and live_hold is not True
        )
        if can_snapshot_live:
            try:
                safety_backup = _create_auth_backup_unlocked(prune=False)
            except Exception as exc:
                if _is_sqlite_corruption_error(exc) or (
                    isinstance(exc, BackupError)
                    and str(exc) in _AUTH_SNAPSHOT_INTEGRITY_ERRORS
                ):
                    LOGGER.warning(
                        "Skipping pre-restore safety snapshot for corrupt identity registry: %s",
                        safe_error_message(exc, limit=160),
                    )
                    safety_backup = None
                elif isinstance(exc, sqlite3.Error):
                    raise BackupError(
                        "Could not create a pre-restore identity-registry safety snapshot."
                    ) from exc
                else:
                    raise
        else:
            safety_backup = None
        # Persist account tombstones and pending auth-backup scrub obligations
        # before swapping auth.sqlite3 so an interrupted restore never loses
        # tombstone markers or leaves imported snapshots unscrubbed; live
        # non-tombstoned profile databases, keys, restore journals, and backups
        # stay untouched on disk.
        tombstone_meta_by_profile: dict[str, dict[str, Any]] = {}
        for item in scrubbed_tombstones:
            prof_id = item["profile_id"]
            if prof_id and prof_id != "legacy" and item["account_id"]:
                tombstone_meta_by_profile[prof_id] = {
                    "scrub_pending": True,
                    "account_id": item["account_id"],
                    "profile_id": prof_id,
                    "username_sha256": item["username_sha256"],
                }
        tombstoned_profiles_to_clean = set(tombstoned_on_disk) | {
            item["profile_id"]
            for item in scrubbed_tombstones
            if item["profile_id"] and item["profile_id"] != "legacy"
        }
        for profile_id in sorted(tombstoned_profiles_to_clean):
            erase_profile_database(
                profile_id,
                tombstone_metadata=tombstone_meta_by_profile.get(profile_id),
            )
            purge_profile_backups(profile_id)
        for item in scrubbed_tombstones:
            if item["account_id"]:
                record_pending_auth_backup_scrub(
                    item["account_id"],
                    item["profile_id"],
                    item["normalized_username"],
                    username_sha256=item["username_sha256"],
                )
        _replace_auth_registry(staged, live, on_replace=mark_replaced)
        _record_auth_backup_state(restore_at=datetime.now(UTC).isoformat(timespec="seconds"))
        result: dict[str, Any] = {
            "restored": True,
            "sessions_revoked": True,
            "api_tokens_revoked": True,
            "feed_tokens_revoked": True,
            "setup_links_revoked": True,
        }
        if install_key_unreadable:
            result["google_books_api_key_unreadable"] = True
            result["warnings"] = [
                "The shared Google Books API key in this snapshot could not be decrypted "
                "with the available registry keys. Re-save it in Bookward admin settings "
                "after starting the engine."
            ]
        return result
    except Exception as exc:
        if replaced and safety_backup:
            safety_path = directory / f"{safety_backup['id']}.sqlite3"
            rollback = None
            try:
                rollback = _copy_to_stage(safety_path, live.parent)
                _replace_auth_registry(rollback, live)
                rollback = None
            except Exception:
                LOGGER.exception("Failed to roll back an unsuccessful identity-registry restore")
            finally:
                if rollback is not None:
                    rollback.unlink(missing_ok=True)
        _record_auth_backup_state(error=exc)
        raise
    finally:
        staged.unlink(missing_ok=True)
        _remove_sidecars(staged)


@contextmanager
def _snapshot_trigger_scope(trigger: str):
    token = _SNAPSHOT_TRIGGER.set(trigger)
    try:
        yield
    finally:
        _SNAPSHOT_TRIGGER.reset(token)


def _create_snapshot_unlocked(*, trigger: str | None = None) -> Path:
    resolved_trigger = _SNAPSHOT_TRIGGER.get() if trigger is None else trigger
    if resolved_trigger not in BACKUP_TRIGGERS:
        raise ValueError(f"Unsupported backup trigger: {resolved_trigger}")
    if _has_restore_journal():
        raise BackupError(
            "Backup cannot run while an interrupted restore is awaiting recovery."
        )
    source_path = profile_database_path()
    if not source_path.is_file():
        raise BackupError("The Bookward database is not available for backup.")
    directory = backup_directory()
    _ensure_private_directory(directory)
    created_dt = datetime.now(UTC).replace(microsecond=0)
    stamp = created_dt.strftime("%Y%m%dT%H%M%SZ")
    backup_id = f"bookward-{stamp}-{uuid.uuid4().hex[:8]}"
    destination = directory / f"{backup_id}.sqlite3"
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=".bookward-backup-", suffix=".tmp", dir=directory
    )
    temporary = Path(temporary_name)
    try:
        _fchmod_private_fd(descriptor, label="profile snapshot")
    except Exception:
        os.close(descriptor)
        temporary.unlink(missing_ok=True)
        raise
    os.close(descriptor)
    source = target = None
    try:
        source_uri = source_path.resolve().as_uri() + "?mode=ro"
        source = sqlite3.connect(source_uri, uri=True, timeout=30)
        target = sqlite3.connect(temporary, timeout=30)
        source.backup(target)
        target.execute(_INTEGRITY_CHECK_CACHE_PRAGMA)
        integrity = target.execute("PRAGMA integrity_check").fetchone()
        if not integrity or integrity[0] != "ok":
            raise BackupError("SQLite could not verify the completed backup.")
        if target.execute("PRAGMA foreign_key_check").fetchone():
            raise BackupError("The database has unresolved references; backup stopped.")
        table = target.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
        ).fetchone()
        if not table:
            raise BackupError(
                "The database is missing Bookward schema metadata; backup stopped."
            )
        versions = [
            item[0]
            for item in target.execute("SELECT version FROM schema_migrations")
        ]
        if not versions:
            raise BackupError(
                "The database has no Bookward schema version; backup stopped."
            )
        counts = _collect_snapshot_counts(target)
        if _has_configured_key():
            active_key = installation_key()
            snapshot_ciphers = [
                Fernet(active_key),
                *(Fernet(candidate) for candidate in fallback_profile_keys()),
            ]
            unreadable_secrets = _collect_snapshot_unreadable_secrets(
                target, snapshot_ciphers
            )
            key_check = _create_snapshot_key_check(active_key)
        else:
            unreadable_secrets = None
            key_check = None
        target.commit()
        target.close()
        target = None
        source.close()
        source = None
        _chmod_private_file(temporary)
        with temporary.open("rb") as handle:
            os.fsync(handle.fileno())
        _write_generated_key_sidecar(destination)
        if not _has_configured_key():
            sidecar_path = _key_sidecar(destination)
            if sidecar_path.is_file() and not sidecar_path.is_symlink():
                active_key = sidecar_path.read_bytes().strip()
            else:
                key_path = installation_key_path()
                with _key_file_lock(key_path):
                    active_key = installation_key()
            snapshot_ciphers = [Fernet(active_key)]
            ro_target = sqlite3.connect(
                temporary.resolve().as_uri() + "?mode=ro", uri=True, timeout=30
            )
            try:
                unreadable_secrets = _collect_snapshot_unreadable_secrets(
                    ro_target, snapshot_ciphers
                )
            finally:
                ro_target.close()
            key_check = _create_snapshot_key_check(active_key)
        _write_snapshot_manifest(
            destination,
            trigger=resolved_trigger,
            created_at=created_dt.isoformat(),
            counts=counts,
            unreadable_secrets=unreadable_secrets,
            key_check=key_check,
        )
        os.replace(temporary, destination)
        _chmod_private_file(destination)
        directory_fd = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
        return destination
    except Exception:
        LOGGER.exception("SQLite backup creation failed")
        destination.unlink(missing_ok=True)
        _key_sidecar(destination).unlink(missing_ok=True)
        _manifest_sidecar(destination).unlink(missing_ok=True)
        raise
    finally:
        if target is not None:
            target.close()
        if source is not None:
            source.close()
        temporary.unlink(missing_ok=True)


def _backup_record(path: Path) -> dict:
    backup_id = path.stem
    created_at = _id_time(backup_id)
    if not created_at:
        raise BackupError("The completed backup name is invalid.")
    return {
        "id": backup_id,
        "created_at": created_at.isoformat(),
        "size_bytes": path.stat().st_size,
        **_read_snapshot_manifest(path),
    }


def _prune_backups(
    *,
    preserve_ids: set[str] | None = None,
    expire_before: datetime | None = None,
) -> None:
    journal = _restore_journal_path()
    protected_ids: set[str] = set()
    if _has_restore_journal(journal):
        try:
            safety_id, selected_id, _ = _read_restore_journal_meta(journal)
        except Exception:
            # Never prune snapshots when an active restore journal cannot be
            # inspected; retaining extra files is safer than losing rollback data.
            return
        protected_ids.add(safety_id)
        if selected_id:
            protected_ids.add(selected_id)
    if recovery_hold_active() or auth_recovery_hold_active():
        return
    if preserve_ids:
        protected_ids.update(preserve_ids)
    _LAST_LIST_BACKUPS_ERROR.set(None)
    retained = list_backups()
    if _LAST_LIST_BACKUPS_ERROR.get() is not None:
        return
    keep, expired = partition_backups_for_retention(
        retained,
        regular_limit=backup_retention_count(),
        safety_limit=SAFETY_BACKUP_RETENTION_COUNT,
        protected_ids=protected_ids,
        expire_before=expire_before,
    )
    retained_ids = {item["id"] for item in keep} | protected_ids
    for old in expired:
        if old["id"] in retained_ids:
            continue
        try:
            path = _backup_path(old["id"])
            path.unlink()
            _remove_sidecars(path)
            _key_sidecar(path).unlink(missing_ok=True)
            _manifest_sidecar(path).unlink(missing_ok=True)
        except (OSError, BackupError):
            LOGGER.warning("Could not remove an expired Bookward backup")
    directory = backup_directory()
    if not directory.is_dir():
        return
    for suffix in ("-wal", "-shm", "-journal"):
        for wal_sidecar in directory.glob(f"bookward-*.sqlite3{suffix}"):
            backup_id = wal_sidecar.name.removesuffix(f".sqlite3{suffix}")
            if (
                BACKUP_ID.fullmatch(backup_id)
                and backup_id not in retained_ids
                and not wal_sidecar.is_symlink()
            ):
                try:
                    wal_sidecar.unlink(missing_ok=True)
                except OSError:
                    LOGGER.warning("Could not remove an orphaned Bookward SQLite sidecar")
    for sidecar in directory.glob("bookward-*.secret.key"):
        backup_id = sidecar.name.removesuffix(".secret.key")
        if backup_id not in retained_ids and not sidecar.is_symlink():
            try:
                sidecar.unlink(missing_ok=True)
            except OSError:
                LOGGER.warning("Could not remove an orphaned Bookward key recovery file")
    remove_orphan_manifests(directory, retained_ids)


def purge_profile_backups(profile_id: str | None = None) -> int:
    """Remove all snapshots and generated-key sidecars for one profile."""

    configured = str(settings.backup_dir or "").strip()
    base = Path(configured) if configured else Path(settings.db).parent / "backups"
    selected = profile_id if profile_id is not None else (current_profile_id() or "legacy")
    removed = 0
    first_error: OSError | None = None
    if selected == "legacy":
        with _profile_backup_lock(profile_database_path("legacy")):
            if not base.is_dir() or base.is_symlink():
                return 0
            for entry in list(base.iterdir()):
                if entry.is_dir() and not entry.is_symlink():
                    continue
                name = entry.name
                if (
                    (name.startswith("bookward-") and not name.startswith("bookward-auth-"))
                    or name.startswith(".bookward-backup-")
                    or name.startswith(".bookward-key-")
                    or name.startswith(MANIFEST_TEMP_PREFIX)
                ):
                    try:
                        entry.unlink(missing_ok=True)
                        removed += 1
                    except OSError as exc:
                        LOGGER.warning("Could not remove a legacy backup file")
                        if first_error is None:
                            first_error = exc
            if first_error is not None:
                raise first_error
            return removed

    if not re.fullmatch(r"[0-9a-f]{32}", selected):
        raise ValueError("Invalid profile identifier")
    with _profile_backup_lock(profile_database_path(selected)):
        directory = base / selected
        if directory.is_symlink():
            directory.unlink(missing_ok=True)
            return 1
        if not directory.is_dir():
            return 0
        try:
            if directory.resolve(strict=True).parent != base.resolve(strict=True):
                raise BackupError("Profile backup directory resolved outside backup root.")
        except FileNotFoundError:
            return 0
        for entry in list(directory.iterdir()):
            if entry.is_dir() and not entry.is_symlink():
                try:
                    shutil.rmtree(entry)
                except OSError as exc:
                    LOGGER.warning("Could not remove a profile backup subdirectory")
                    if first_error is None:
                        first_error = exc
            else:
                try:
                    entry.unlink(missing_ok=True)
                    removed += 1
                except OSError as exc:
                    LOGGER.warning("Could not remove a profile backup file")
                    if first_error is None:
                        first_error = exc
        if first_error is not None:
            raise first_error
        try:
            directory.rmdir()
        except FileNotFoundError:
            pass
        except OSError:
            shutil.rmtree(directory)
        return removed


def _reclaim_incremental_pages_step(
    live_path: Path,
    *,
    max_pages: int = INCREMENTAL_VACUUM_STEP_PAGES,
) -> int:
    """Reclaim up to `max_pages` free pages online without exclusive `database_lock`."""

    if is_database_deleted(live_path):
        raise ProfileDeletedError("Profile has been deleted")
    if not live_path.is_file() or live_path.is_symlink() or _has_restore_journal():
        return 0
    con = None
    try:
        con = sqlite3.connect(
            live_path,
            timeout=10,
            isolation_level=None,
            factory=_LockedConnection,
        )
        con.execute("PRAGMA busy_timeout=5000")
        auto_vacuum = int(con.execute("PRAGMA auto_vacuum").fetchone()[0] or 0)
        if auto_vacuum != 2:
            return 0
        before_free = int(con.execute("PRAGMA freelist_count").fetchone()[0] or 0)
        if before_free <= 0:
            return 0
        con.execute(f"PRAGMA incremental_vacuum({max(1, int(max_pages))})").fetchall()
        after_free = int(con.execute("PRAGMA freelist_count").fetchone()[0] or 0)
        return max(0, before_free - after_free)
    finally:
        if con is not None:
            con.close()
        if not is_database_deleted(live_path):
            try:
                _restrict_database_files()
            except OSError:
                LOGGER.warning(
                    "Could not restrict database file permissions after page reclamation",
                    exc_info=True,
                )


def _checkpoint_wal_unlocked(live_path: Path, *, mode: str = "PASSIVE") -> None:
    if is_database_deleted(live_path):
        raise ProfileDeletedError("Profile has been deleted")
    if not live_path.is_file() or live_path.is_symlink() or _has_restore_journal():
        return
    checkpoint_mode = mode if mode in {"PASSIVE", "TRUNCATE"} else "PASSIVE"
    raw = None
    try:
        raw = sqlite3.connect(
            live_path,
            timeout=30,
            isolation_level=None,
            factory=_LockedConnection,
        )
        raw.execute(f"PRAGMA wal_checkpoint({checkpoint_mode})").fetchone()
    finally:
        if raw is not None:
            raw.close()
        if not is_database_deleted(live_path):
            try:
                _restrict_database_files()
            except OSError:
                LOGGER.warning(
                    "Could not restrict database file permissions after WAL checkpoint",
                    exc_info=True,
                )


def _run_maintenance_if_initialized(*, now: datetime | None = None) -> dict | None:
    live_path = profile_database_path()
    if is_database_deleted(live_path):
        raise ProfileDeletedError("Profile has been deleted")
    if not live_path.is_file() or live_path.is_symlink() or _has_restore_journal():
        return None
    with connect() as con:
        has_table = con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='recommendation_evidence_budget'"
        ).fetchone()
    if not has_table:
        return None
    return run_storage_maintenance(now=now)


def run_scheduled_maintenance(*, now: datetime | None = None) -> dict:
    """Run batched retention outside `database_lock` and reclaim bounded free pages."""

    live_path = profile_database_path()
    if is_database_deleted(live_path):
        raise ProfileDeletedError("Profile has been deleted")
    if _has_restore_journal():
        return {}
    maintenance = _run_maintenance_if_initialized(now=now) or {}
    if maintenance and not maintenance.get("skipped") and not maintenance.get("truncated"):
        reclaimed_pages = _reclaim_incremental_pages_step(
            live_path, max_pages=INCREMENTAL_VACUUM_STEP_PAGES
        )
        if reclaimed_pages > 0:
            _checkpoint_wal_unlocked(live_path, mode="PASSIVE")
    return maintenance


def _compact_after_archiving(*, stop: Any = None) -> None:
    """Shrink a file that cannot vacuum incrementally, once the backlog is archived.

    Databases created before incremental vacuum keep freed pages forever. When
    most of the file is free, rewriting the little that is left is quick, and it
    switches the database to incremental vacuum so this does not happen again.
    """

    live_path = profile_database_path()
    if is_database_deleted(live_path):
        raise ProfileDeletedError("Profile has been deleted")
    lock = database_lock(live_path)
    if (
        not live_path.is_file()
        or live_path.is_symlink()
        or _backup_stop_requested(stop)
        or lock.is_locked()
        or _has_restore_journal()
        or _recovery_hold_value() is not None
    ):
        return
    with connect() as con:
        if not scoring_archive.has_archive_tables(con):
            return
        pragma = lambda name: int(con.execute(f"PRAGMA {name}").fetchone()[0] or 0)
        free = pragma("freelist_count")
        if (
            pragma("auto_vacuum") == 2
            or free * pragma("page_size") < ARCHIVE_COMPACT_MIN_FREE_BYTES
            or free * 2 < pragma("page_count")
            or con.execute("SELECT 1 FROM scoring_batch_archives LIMIT 1").fetchone() is None
        ):
            return
    # Compaction refuses without this much room; wait quietly rather than log an
    # error on every poll. The freed pages are reused in the meantime.
    file_bytes = _file_size(live_path) + _file_size(Path(f"{live_path}-wal"))
    if shutil.disk_usage(live_path.parent).free < file_bytes * 2:
        return
    if (
        _backup_stop_requested(stop)
        or lock.is_locked()
        or _has_restore_journal()
        or _recovery_hold_value() is not None
    ):
        return
    try:
        compact_database()
    except BackupError as exc:
        if str(exc) == PROFILE_COMPACT_LOCK_BUSY_ERROR:
            return
        raise


def run_scoring_archive_step(*, stop: Any = None, compact: bool = True) -> int:
    """Compress one group of old scoring batches, then shrink the file."""

    live_path = profile_database_path()
    lock = database_lock(live_path)
    if is_database_deleted(live_path) or lock.is_deleted:
        raise ProfileDeletedError("Profile has been deleted")

    def should_stop() -> bool:
        return (
            _backup_stop_requested(stop)
            or lock.is_locked()
            or _has_restore_journal()
        )

    if not live_path.is_file() or live_path.is_symlink() or should_stop():
        return 0
    with connect() as con:
        if not scoring_archive.has_archive_tables(con):
            return 0
    archived = scoring_archive.pack_next_group(should_stop=should_stop)
    if not archived:
        if compact and not should_stop():
            _compact_after_archiving(stop=stop)
        return 0
    for _ in range(INCREMENTAL_VACUUM_MAX_STEPS):
        if should_stop():
            return archived
        reclaimed = _reclaim_incremental_pages_step(live_path)
        if reclaimed < INCREMENTAL_VACUUM_STEP_PAGES:
            break
    if should_stop():
        return archived
    _checkpoint_wal_unlocked(live_path, mode="PASSIVE")
    return archived


def compact_database() -> dict:
    """Compact unused SQLite pages and truncate the WAL without deleting rows."""

    live_path = profile_database_path()
    lock = database_lock(live_path)
    try:
        if is_database_deleted(live_path):
            raise ProfileDeletedError("Profile has been deleted")
        with _profile_backup_lock(live_path).try_acquire() as acquired:
            if not acquired:
                raise BackupError(PROFILE_COMPACT_LOCK_BUSY_ERROR)
            if is_database_deleted(live_path):
                raise ProfileDeletedError("Profile has been deleted")
            if _has_restore_journal():
                raise BackupError(
                    "Storage compaction cannot run while an interrupted restore is awaiting recovery."
                )
            if not live_path.is_file() or live_path.is_symlink():
                raise BackupError(
                    "The Bookward database is not available for compaction."
                )
            before_bytes = _file_size(live_path) + _file_size(Path(f"{live_path}-wal"))
            with connect() as con:
                auto_vacuum = int(con.execute("PRAGMA auto_vacuum").fetchone()[0] or 0)

            migrated_auto_vacuum = False
            if auto_vacuum == 2:
                # Drain free pages in bounded steps outside `database_lock` so
                # concurrent read/write requests can interleave freely.
                max_steps = max(1, int(INCREMENTAL_VACUUM_MAX_STEPS))
                steps = 0
                interrupted = False
                while steps < max_steps:
                    if is_database_deleted(live_path):
                        raise ProfileDeletedError("Profile has been deleted")
                    if (
                        _backup_stop_requested()
                        or lock.is_locked()
                        or _has_restore_journal()
                    ):
                        interrupted = True
                        break
                    reclaimed_pages = _reclaim_incremental_pages_step(
                        live_path, max_pages=INCREMENTAL_VACUUM_STEP_PAGES
                    )
                    steps += 1
                    if reclaimed_pages < INCREMENTAL_VACUUM_STEP_PAGES:
                        break
                if is_database_deleted(live_path):
                    raise ProfileDeletedError("Profile has been deleted")
                if (
                    not interrupted
                    and not _backup_stop_requested()
                    and not lock.is_locked()
                    and not _has_restore_journal()
                ):
                    with lock:
                        if is_database_deleted(live_path):
                            raise ProfileDeletedError("Profile has been deleted")
                        if _has_restore_journal():
                            raise BackupError(
                                "Storage compaction cannot run while an interrupted restore is awaiting recovery."
                            )
                        raw = None
                        try:
                            raw = sqlite3.connect(
                                live_path, timeout=30, isolation_level=None
                            )
                            if steps < max_steps:
                                raw.execute(
                                    f"PRAGMA incremental_vacuum({INCREMENTAL_VACUUM_STEP_PAGES})"
                                ).fetchall()
                            raw.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
                        finally:
                            if raw is not None:
                                raw.close()
                            if not is_database_deleted(live_path):
                                try:
                                    _restrict_database_files()
                                except OSError:
                                    LOGGER.warning(
                                        "Could not restrict database file permissions after compaction",
                                        exc_info=True,
                                    )
            else:
                with lock:
                    if is_database_deleted(live_path):
                        raise ProfileDeletedError("Profile has been deleted")
                    if _has_restore_journal():
                        raise BackupError(
                            "Storage compaction cannot run while an interrupted restore is awaiting recovery."
                        )
                    if not live_path.is_file() or live_path.is_symlink():
                        raise BackupError(
                            "The Bookward database is not available for compaction."
                        )
                    raw = None
                    try:
                        raw = sqlite3.connect(
                            live_path, timeout=30, isolation_level=None
                        )
                        current_auto_vacuum = int(
                            raw.execute("PRAGMA auto_vacuum").fetchone()[0] or 0
                        )
                        if current_auto_vacuum != 2:
                            current_bytes = _file_size(live_path) + _file_size(
                                Path(f"{live_path}-wal")
                            )
                            required_free = max(
                                MIN_VACUUM_FREE_SPACE_BYTES, current_bytes * 2
                            )
                            available_free = shutil.disk_usage(live_path.parent).free
                            if available_free < required_free:
                                raise BackupError(
                                    "Not enough free disk space to migrate this database to incremental compaction."
                                )
                            raw.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
                            raw.execute("PRAGMA auto_vacuum=INCREMENTAL")
                            raw.execute("VACUUM")
                            raw.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
                            migrated_auto_vacuum = True
                        else:
                            raw.execute("PRAGMA incremental_vacuum").fetchall()
                            raw.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
                    finally:
                        if raw is not None:
                            raw.close()
                        if not is_database_deleted(live_path):
                            try:
                                _restrict_database_files()
                            except OSError:
                                LOGGER.warning(
                                    "Could not restrict database file permissions after compaction",
                                    exc_info=True,
                                )
            status = backup_status()
            after_bytes = int(status.get("live_size_bytes", 0))
            return {
                "before_bytes": before_bytes,
                "after_bytes": after_bytes,
                "reclaimed_bytes": max(0, before_bytes - after_bytes),
                "migrated_auto_vacuum": migrated_auto_vacuum,
                "auto_vacuum_mode": status.get("auto_vacuum_mode", "incremental"),
                "status": status,
            }
    except ProfileDeletedError:
        raise
    except BackupError:
        raise
    except Exception as exc:
        detail = safe_error_message(exc, limit=200)
        LOGGER.exception("Bookward storage compaction failed")
        raise BackupError(f"Storage compaction failed: {detail}") from exc


def create_backup(
    *,
    trigger: str = "manual",
    confirm_clear_hold: bool = False,
    confirm_recovery_hold: bool = False,
) -> dict:
    if trigger not in {"manual", "scheduled"}:
        raise ValueError(f"Unsupported backup trigger: {trigger}")
    live_path = profile_database_path()
    confirmed_hold = bool(confirm_recovery_hold or confirm_clear_hold)
    try:
        with _profile_backup_lock(live_path):
            if _has_restore_journal():
                raise BackupError(
                    "Backup cannot run while an interrupted restore is awaiting recovery."
                )
            with database_lock(live_path).shared():
                if _has_restore_journal():
                    raise BackupError(
                        "Backup cannot run while an interrupted restore is awaiting recovery."
                    )
                if not live_path.is_file():
                    raise BackupError(
                        "The Bookward database is not available for backup."
                    )
                hold_was_active = recovery_hold_active()
                if hold_was_active and not confirmed_hold:
                    raise RecoveryHoldError(
                        "Scheduled backups are paused to protect existing snapshots. Confirm creating a manual backup while recovery hold remains active, or release the recovery hold first."
                    )
                with _snapshot_trigger_scope(trigger):
                    path = _create_snapshot_unlocked()
            _set_last_error("")
            record = _backup_record(path)
            if not hold_was_active:
                _prune_backups()
        return record
    except (RecoveryHoldError, ProfileDeletedError):
        raise
    except BackupError as exc:
        if not _has_restore_journal():
            _set_last_error(f"Backup failed: {safe_error_message(exc, limit=240)}")
        raise
    except Exception as exc:
        detail = safe_error_message(exc, limit=200)
        LOGGER.exception("Bookward backup failed")
        if not _has_restore_journal():
            _set_last_error(f"Backup failed: {detail}")
        raise BackupError(f"Backup failed: {detail}") from exc


# integrity_check revisits index pages constantly. With SQLite's 2 MB default
# cache it read a 2.2 GB profile database about 13 times over.
_INTEGRITY_CHECK_CACHE_PRAGMA = "PRAGMA cache_size=-65536"


def _validate_snapshot(path: Path) -> int:
    con = None
    try:
        uri = path.resolve().as_uri() + "?mode=ro"
        con = sqlite3.connect(uri, uri=True, timeout=30)
        con.execute(_INTEGRITY_CHECK_CACHE_PRAGMA)
        integrity = con.execute("PRAGMA integrity_check").fetchone()
        if not integrity or integrity[0] != "ok":
            raise BackupError("This file is not a valid Bookward database backup.")
        if con.execute("PRAGMA foreign_key_check").fetchone():
            raise BackupError("This backup contains unresolved database references.")
        table = con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
        ).fetchone()
        if not table:
            raise BackupError("This file is not a Bookward database backup.")
        versions = [
            item[0]
            for item in con.execute("SELECT version FROM schema_migrations")
        ]
        if not versions:
            raise BackupError("This backup has no Bookward schema version.")
        version = max(versions)
        if version > MIGRATIONS[-1][0]:
            raise BackupError(
                "This backup was made by a newer Bookward version. Upgrade Bookward before restoring it."
            )
        return version
    except BackupError:
        raise
    except (OSError, sqlite3.Error) as exc:
        raise BackupError("This file is not a readable Bookward database backup.") from exc
    finally:
        if con is not None:
            con.close()


def _remove_sidecars(path: Path) -> None:
    for suffix in ("-wal", "-shm", "-journal"):
        Path(f"{path}{suffix}").unlink(missing_ok=True)


def _restore_journal_path(target: str | Path | None = None) -> Path:
    if target is None:
        path = profile_database_path()
    elif isinstance(target, Path):
        path = target
    else:
        path = profile_database_path(target)
    return path.parent / f".{path.stem}{RESTORE_JOURNAL_NAME}"


def _restore_journal_key_path(journal: Path | None = None) -> Path:
    target = journal if journal is not None else _restore_journal_path()
    return target.with_name(f"{target.name}.key")


def _write_restore_journal(
    safety_backup: Path,
    selected_backup: Path,
    preserve_live_key: bool = True,
    preserved_key_bytes: bytes | None = None,
) -> None:
    journal = _restore_journal_path()
    journal.parent.mkdir(parents=True, exist_ok=True)
    journal_key = _restore_journal_key_path(journal)
    live_key = installation_key_path()
    live_key_bytes: bytes | None = None
    if preserved_key_bytes is not None:
        had_key_file = bool(preserve_live_key)
        if had_key_file:
            live_key_bytes = preserved_key_bytes
    else:
        with _key_file_lock(live_key):
            had_key_file = bool(
                preserve_live_key and live_key.is_file() and not live_key.is_symlink()
            )
            if had_key_file:
                live_key_bytes = live_key.read_bytes()
    if had_key_file and live_key_bytes is not None:
        key_fd, key_tmp_name = tempfile.mkstemp(
            prefix=".bookward-restore-key-", suffix=".tmp", dir=journal.parent
        )
        key_tmp = Path(key_tmp_name)
        key_fd_open = True
        try:
            _fchmod_private_fd(key_fd, label="restore journal key")
            key_fd_open = False
            with os.fdopen(key_fd, "wb") as handle:
                handle.write(live_key_bytes)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(key_tmp, journal_key)
            _chmod_private_file(journal_key)
        except Exception:
            if key_fd_open:
                os.close(key_fd)
            key_tmp.unlink(missing_ok=True)
            raise
    else:
        journal_key.unlink(missing_ok=True)
    payload = json.dumps(
        {
            "safety_backup": safety_backup.stem,
            "selected_backup": selected_backup.stem,
            "had_key_file": had_key_file,
        }
    ).encode()
    descriptor, name = tempfile.mkstemp(prefix=".bookward-restore-", suffix=".tmp", dir=journal.parent)
    temporary = Path(name)
    descriptor_open = True
    try:
        _fchmod_private_fd(descriptor, label="restore journal")
        descriptor_open = False
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, journal)
        _chmod_private_file(journal)
        _RESTORE_JOURNAL_ERRORS.pop(str(journal), None)
        directory_fd = os.open(journal.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    except Exception:
        if descriptor_open:
            os.close(descriptor)
        temporary.unlink(missing_ok=True)
        journal_key.unlink(missing_ok=True)
        raise


def _clear_restore_journal() -> None:
    journal = _restore_journal_path()
    journal.unlink(missing_ok=True)
    _restore_journal_key_path(journal).unlink(missing_ok=True)
    _RESTORE_JOURNAL_ERRORS.pop(str(journal), None)
    if journal.parent.is_dir():
        directory_fd = os.open(journal.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)


def _count_decryptable_connection_secrets(
    con: sqlite3.Connection, tables: set[str], cipher: Fernet
) -> int:
    decrypted = 0
    if "settings" in tables:
        for (raw_value,) in con.execute(
            "SELECT value FROM settings "
            "WHERE value LIKE 'fernet:%' AND (secret=1 OR key='goodreads_rss_url')"
        ):
            try:
                cipher.decrypt(str(raw_value).removeprefix("fernet:").encode("utf-8"))
                decrypted += 1
            except InvalidToken:
                continue
    if "llm_connections" in tables:
        for (raw_secret,) in con.execute(
            "SELECT secret FROM llm_connections WHERE secret LIKE 'fernet:%'"
        ):
            try:
                cipher.decrypt(str(raw_secret).removeprefix("fernet:").encode("utf-8"))
                decrypted += 1
            except InvalidToken:
                continue
    return decrypted


def _write_atomic_profile_key_file(key_path: Path, key_bytes: bytes) -> None:
    if key_path.is_symlink():
        raise OSError("Secret key file cannot be a symlink")
    key_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    descriptor, tmp_name = tempfile.mkstemp(
        prefix=".bookward-key-journal-restore-", suffix=".tmp", dir=key_path.parent
    )
    tmp_path = Path(tmp_name)
    descriptor_open = True
    try:
        _fchmod_private_fd(
            descriptor,
            label="profile key temporary file",
            require_private_mode=True,
        )
        descriptor_open = False
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(key_bytes)
            handle.flush()
            os.fsync(handle.fileno())
        if key_path.is_symlink():
            raise OSError("Secret key file cannot be a symlink")
        os.replace(tmp_path, key_path)
        _chmod_private_file(
            key_path,
            require_write=False,
            require_private_mode=True,
        )
    except Exception:
        if descriptor_open:
            os.close(descriptor)
        tmp_path.unlink(missing_ok=True)
        raise


def clear_interrupted_restore_journal() -> bool:
    with guard_against_offline_auth_restore():
        live_path = profile_database_path()
        lock = database_lock(live_path)
        if lock.is_deleted:
            raise ProfileDeletedError("Profile has been deleted")
        with _profile_backup_lock(live_path).try_acquire() as acquired:
            if not acquired:
                raise BackupError(PROFILE_RESTORE_LOCK_BUSY_ERROR)
            with (
                profile_restore_lock(live_path, purpose="clear-journal"),
                unbind_restore_epoch(),
                lock.quiesce() as deadline,
                lock.exclusive(deadline),
            ):
                existed = _has_restore_journal()
                has_backups = has_profile_backups() if existed else False
                journal_key = _restore_journal_key_path()
                journal_key_bytes = (
                    _read_valid_key_bytes_if_present(journal_key)
                    if existed
                    else None
                )
                valid_journal_key = (
                    journal_key if journal_key_bytes is not None else None
                )
                if (
                    existed
                    and _file_size(live_path) > 0
                    and (
                        has_backups
                        or _has_configured_key()
                        or journal_key_bytes is not None
                    )
                ):
                    try:
                        with allow_restore_database_access(), transaction() as con:
                            tables = {
                                row[0]
                                for row in con.execute(
                                    "SELECT name FROM sqlite_master WHERE type='table'"
                                )
                            }
                            if has_backups and "settings" in tables:
                                con.execute(
                                    "INSERT OR IGNORE INTO settings(key,value,secret) VALUES(?,?,0)",
                                    (
                                        RECOVERY_HOLD_KEY,
                                        _utc_now().isoformat(timespec="seconds"),
                                    ),
                                )
                            if _has_configured_key():
                                reseal_staged_database(
                                    con,
                                    tables,
                                    valid_journal_key,
                                    allow_unreadable=True,
                                )
                            elif journal_key_bytes is not None:
                                key_path = installation_key_path()
                                with _key_file_lock(key_path):
                                    if key_path.is_symlink():
                                        raise OSError(
                                            "Secret key file cannot be a symlink"
                                        )
                                    live_key_bytes = _read_valid_key_bytes_if_present(
                                        key_path
                                    )
                                    should_restore_key = live_key_bytes is None
                                    if (
                                        live_key_bytes is not None
                                        and journal_key_bytes.strip()
                                        != live_key_bytes.strip()
                                    ):
                                        journal_decrypted = (
                                            _count_decryptable_connection_secrets(
                                                con,
                                                tables,
                                                Fernet(journal_key_bytes.strip()),
                                            )
                                        )
                                        live_decrypted = (
                                            _count_decryptable_connection_secrets(
                                                con,
                                                tables,
                                                Fernet(live_key_bytes.strip()),
                                            )
                                        )
                                        should_restore_key = (
                                            journal_decrypted > live_decrypted
                                        )
                                    if should_restore_key:
                                        _write_atomic_profile_key_file(
                                            key_path, journal_key_bytes
                                        )
                    except (sqlite3.Error, OSError, BackupError) as exc:
                        raise BackupError(
                            "Could not safely update profile recovery state. The restore journal was retained."
                        ) from exc
                _clear_restore_journal()
                return existed


def _read_restore_journal_meta(journal: Path) -> tuple[str, str | None, bool]:
    if journal.is_symlink() or not journal.is_file():
        raise BackupError("The interrupted restore journal is invalid.")
    try:
        payload = json.loads(journal.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BackupError("The interrupted restore journal is invalid.") from exc
    if not isinstance(payload, dict):
        raise BackupError("The interrupted restore journal is invalid.")
    safety_id = payload.get("safety_backup")
    if not isinstance(safety_id, str) or not safety_id.strip():
        raise BackupError("The interrupted restore journal is invalid.")
    selected_id = payload.get("selected_backup")
    had_key_file = bool(payload.get("had_key_file", False))
    return (
        safety_id,
        selected_id if isinstance(selected_id, str) and selected_id else None,
        had_key_file,
    )


def _validate_key_file(path: Path) -> Path:
    try:
        key = path.read_bytes().strip()
        Fernet(key)
    except (OSError, ValueError) as exc:
        raise BackupError("This backup's generated encryption key is invalid.") from exc
    return path


def _rollback_key_for_snapshot(
    safety_path: Path, journal: Path, had_key_file: bool
) -> tuple[Path | None, bool]:
    sidecar = _key_sidecar(safety_path)
    if not sidecar.is_symlink() and sidecar.is_file():
        _validate_key_file(sidecar)
        _validate_snapshot_key(safety_path, sidecar, allow_unreadable=True)
        return sidecar, _has_configured_key() and not had_key_file
    journal_key = _restore_journal_key_path(journal)
    if not journal_key.is_symlink() and journal_key.is_file():
        _validate_key_file(journal_key)
        if _has_configured_key():
            try:
                _validate_snapshot_key(safety_path, journal_key, allow_unreadable=True)
            except BackupError:
                _validate_snapshot_key(safety_path, None, allow_unreadable=True)
            return journal_key, not had_key_file
        _validate_snapshot_key(safety_path, journal_key, allow_unreadable=True)
        return journal_key, False
    key_source = _restore_key_sidecar(safety_path)
    _validate_snapshot_key(
        safety_path,
        key_source,
        allow_unreadable=True,
    )
    return key_source, (key_source is None or _has_configured_key()) and not had_key_file


def _clear_active_llm_rerank_cache() -> None:
    from .llm_reranker import clear_llm_rerank_cache

    clear_llm_rerank_cache(current_profile_id() or "legacy")


def recover_interrupted_restore() -> bool:
    """Roll back a database/key pair if the engine stopped during restore."""

    journal = _restore_journal_path()
    if not _has_restore_journal(journal):
        return False
    live_path = profile_database_path()
    lock = database_lock(live_path)
    if lock.is_deleted:
        raise ProfileDeletedError("Profile has been deleted")
    with (
        _profile_backup_lock(live_path),
        profile_restore_lock(live_path, purpose="recover"),
    ):
        try:
            with (
                unbind_restore_epoch(),
                lock.quiesce() as deadline,
                lock.exclusive(deadline),
            ):
                _clear_active_llm_rerank_cache()
                journal = _restore_journal_path()
                if not _has_restore_journal(journal):
                    return False
                safety_id, _, had_key_file = _read_restore_journal_meta(journal)
                safety_path = _backup_path(safety_id)
                _validate_snapshot(safety_path)
                safety_key, clear_key = _rollback_key_for_snapshot(
                    safety_path, journal, had_key_file
                )
                existing_live_hold = _read_profile_restore_hold(
                    live_path, treat_uninitialized_as_held=False
                )
                safety_hold = _read_profile_restore_hold(
                    safety_path, treat_uninitialized_as_held=False
                )
                if isinstance(existing_live_hold, str):
                    rollback_hold_at = existing_live_hold
                elif isinstance(safety_hold, str):
                    rollback_hold_at = safety_hold
                else:
                    rollback_hold_at = _utc_now().isoformat(timespec="seconds")
                live_parent = live_path.parent
                live_parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                staged, next_epoch = _stage_restored_database(
                    safety_path,
                    live_parent,
                    minimum_epoch=_read_file_restore_epoch(live_path),
                    migrate=True,
                    source_key_sidecar=safety_key,
                    allow_unreadable_secrets=True,
                    recovery_hold_at=rollback_hold_at,
                )
                live_safety_key = (
                    None
                    if (clear_key or (_has_configured_key() and not had_key_file))
                    else safety_key
                )
                try:
                    if clear_key:
                        _replace_live_database(
                            staged,
                            live_safety_key,
                            rollback=True,
                            clear_generated_key=True,
                        )
                    else:
                        _replace_live_database(staged, live_safety_key, rollback=True)
                    staged = None
                finally:
                    if staged is not None:
                        staged.unlink(missing_ok=True)
                        _remove_sidecars(staged)
                record_restore_epoch(next_epoch, live_path)
                _clear_active_llm_rerank_cache()
                with allow_restore_database_access():
                    _clear_restore_journal()
                    _set_last_error(
                        "An interrupted restore was rolled back to its safety backup."
                    )
            return True
        except ProfileDeletedError:
            raise
        except BackupError as exc:
            _set_last_error(safe_error_message(exc, limit=200))
            LOGGER.exception("Could not recover an interrupted Bookward restore")
            raise
        except Exception as exc:
            message = (
                "An interrupted restore needs its safety backup and matching encryption key."
            )
            _set_last_error(message)
            LOGGER.exception("Could not recover an interrupted Bookward restore")
            raise BackupError(message) from exc


def _restore_key_sidecar(backup_path: Path) -> Path | None:
    return resolve_snapshot_key_sidecar(backup_path, error_cls=BackupError)


def _validate_snapshot_key(
    backup_path: Path,
    key_sidecar: Path | None,
    *,
    allow_unreadable: bool = False,
) -> None:
    """Catch mismatched recovery keys before touching the live installation."""

    validate_snapshot_secrets(
        backup_path,
        key_sidecar,
        error_cls=BackupError,
        allow_unreadable=allow_unreadable,
    )


def _is_sqlite_lock_error(exc: sqlite3.Error) -> bool:
    code = getattr(exc, "sqlite_errorcode", None)
    if isinstance(code, int) and (code & 0xFF) in {
        sqlite3.SQLITE_BUSY,
        sqlite3.SQLITE_LOCKED,
    }:
        return True
    lowered = str(exc).casefold()
    return "locked" in lowered or "busy" in lowered


_SQLITE_TRANSIENT_PRIMARY_CODES = frozenset(
    {
        sqlite3.SQLITE_BUSY,
        sqlite3.SQLITE_LOCKED,
        sqlite3.SQLITE_FULL,
        sqlite3.SQLITE_IOERR,
        sqlite3.SQLITE_PERM,
        sqlite3.SQLITE_READONLY,
        sqlite3.SQLITE_NOMEM,
        sqlite3.SQLITE_CANTOPEN,
    }
)

_SQLITE_CORRUPTION_PRIMARY_CODES = frozenset(
    {
        sqlite3.SQLITE_CORRUPT,
        sqlite3.SQLITE_NOTADB,
    }
)

_SQLITE_CORRUPTION_MESSAGES = (
    "database disk image is malformed",
    "file is not a database",
    "file is encrypted or is not a database",
    "malformed database schema",
)

_INTEGRITY_CORRUPTION_BACKUP_ERRORS = frozenset(
    {
        "Scrubbed identity-registry snapshot failed integrity check.",
        "That identity-registry snapshot is damaged.",
    }
)

_AUTH_SNAPSHOT_INTEGRITY_ERRORS = frozenset(
    {
        "The identity registry backup could not be verified.",
    }
)

_LIVE_SNAPSHOT_INTEGRITY_ERRORS = frozenset(
    {
        "SQLite could not verify the completed backup.",
        "The database has unresolved references; backup stopped.",
        "The database is missing Bookward schema metadata; backup stopped.",
        "The database has no Bookward schema version; backup stopped.",
    }
)


def _is_sqlite_corruption_error(exc: Exception) -> bool:
    if isinstance(exc, sqlite3.Error):
        code = getattr(exc, "sqlite_errorcode", None)
        if isinstance(code, int):
            primary = code & 0xFF
            if primary in _SQLITE_CORRUPTION_PRIMARY_CODES:
                return True
            if primary in _SQLITE_TRANSIENT_PRIMARY_CODES:
                return False
        lowered = str(exc).casefold()
        return any(marker in lowered for marker in _SQLITE_CORRUPTION_MESSAGES)
    if isinstance(exc, BackupError):
        return str(exc) in _INTEGRITY_CORRUPTION_BACKUP_ERRORS
    return False


def _is_auth_snapshot_corrupt_readonly(snapshot_path: Path) -> bool:
    """Re-check the original snapshot read-only before classifying it as corrupt."""
    con = None
    try:
        con = sqlite3.connect(
            snapshot_path.resolve().as_uri() + "?mode=ro",
            uri=True,
            timeout=30,
        )
        con.execute("PRAGMA busy_timeout=5000")
        integrity = con.execute("PRAGMA integrity_check").fetchone()
        if (
            not integrity
            or integrity[0] != "ok"
            or con.execute("PRAGMA foreign_key_check").fetchone()
        ):
            return True
        return False
    except sqlite3.Error as exc:
        return _is_sqlite_corruption_error(exc)
    except OSError:
        return False
    finally:
        if con is not None:
            con.close()


def _safe_scrub_error_reason(exc: Exception) -> str:
    """Return a path-free, actionable error reason for deferred scrub telemetry."""
    if isinstance(exc, OSError):
        if exc.strerror:
            return safe_error_message(exc.strerror, limit=160)
        if exc.errno is not None:
            try:
                return safe_error_message(os.strerror(exc.errno), limit=160)
            except (ValueError, OverflowError):
                pass
        message = safe_error_message(exc, limit=160)
        if "/" not in message and "\\" not in message:
            return message
        return "filesystem error"
    if isinstance(exc, sqlite3.Error):
        message = safe_error_message(exc, limit=160)
        if "/" not in message and "\\" not in message:
            return message
        code = getattr(exc, "sqlite_errorcode", None)
        if isinstance(code, int):
            primary = code & 0xFF
            if primary in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}:
                return "database is locked"
            if primary == sqlite3.SQLITE_FULL:
                return "database or disk is full"
            if primary == sqlite3.SQLITE_IOERR:
                return "disk I/O error"
        return "database error"
    if isinstance(exc, BackupError):
        return safe_error_message(exc, limit=160)
    return type(exc).__name__


def _is_lock_backup_error(exc: BackupError) -> bool:
    return str(exc) in {
        "The active database could not be safely closed for restore.",
        PROFILE_RESTORE_LOCK_BUSY_ERROR,
        "The profile restore lockfile path is invalid.",
    }


def _replace_live_database(
    staged: Path,
    key_source: Path | None = None,
    *,
    rollback: bool = False,
    clear_generated_key: bool = False,
    before_swap: Callable[[], None] | None = None,
) -> None:
    live = profile_database_path()
    staged_key = None
    if key_source is not None:
        descriptor, name = tempfile.mkstemp(
            prefix=".bookward-key-restore-", suffix=".tmp", dir=live.parent
        )
        staged_key = Path(name)
        descriptor_open = True
        try:
            _fchmod_private_fd(descriptor, label="staged installation key")
            descriptor_open = False
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(key_source.read_bytes())
                handle.flush()
                os.fsync(handle.fileno())
        except Exception:
            if descriptor_open:
                os.close(descriptor)
            staged_key.unlink(missing_ok=True)
            raise
    key_path = installation_key_path()
    previous_key: bytes | None = None
    had_existing_key = False
    key_mutated = False
    db_replaced = False
    try:
        if live.is_symlink():
            raise BackupError("The active database path is invalid.")
        if live.exists():
            checkpoint = None
            try:
                checkpoint = sqlite3.connect(live, timeout=0.1 if rollback else 30)
                result = checkpoint.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
                if result and result[0] != 0:
                    raise BackupError(
                        "The active database could not be safely closed for restore."
                    )
            except BackupError:
                raise
            except sqlite3.DatabaseError as exc:
                if _is_sqlite_lock_error(exc):
                    raise BackupError(
                        "The active database could not be safely closed for restore."
                    ) from exc
                if _is_sqlite_corruption_error(exc):
                    LOGGER.warning(
                        "Skipping WAL checkpoint for corrupt profile database before restore: %s",
                        safe_error_message(exc, limit=160),
                    )
                elif not rollback:
                    raise
            finally:
                if checkpoint is not None:
                    checkpoint.close()
        if before_swap is not None:
            before_swap()
        _remove_sidecars(live)
        if staged_key is not None or (rollback and clear_generated_key):
            # Secondary profiles resolve to `profiles/<id>.sqlite3.secret.key`
            # while `legacy` resolves to the root `secret.key`; guard swaps on
            # the resolved key path so concurrent readers never observe a race.
            with _key_file_lock(key_path):
                if key_path.is_symlink():
                    raise BackupError("The active database path is invalid.")
                if key_path.is_file():
                    had_existing_key = True
                    previous_key = key_path.read_bytes()
                if staged_key is not None:
                    os.replace(staged_key, key_path)
                    staged_key = None
                    key_mutated = True
                    _chmod_private_file(key_path)
                elif rollback and clear_generated_key:
                    key_path.unlink(missing_ok=True)
                    key_mutated = True
        os.replace(staged, live)
        db_replaced = True
        _chmod_private_file(live, require_write=True)
        directory_fd = os.open(live.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    except Exception:
        if key_mutated and not db_replaced:
            try:
                with _key_file_lock(key_path):
                    if had_existing_key and previous_key is not None:
                        restore_fd, restore_name = tempfile.mkstemp(
                            prefix=".bookward-key-rollback-",
                            suffix=".tmp",
                            dir=live.parent,
                        )
                        restore_tmp = Path(restore_name)
                        restore_fd_open = True
                        try:
                            _fchmod_private_fd(restore_fd, label="rollback installation key")
                            restore_fd_open = False
                            with os.fdopen(restore_fd, "wb") as handle:
                                handle.write(previous_key)
                                handle.flush()
                                os.fsync(handle.fileno())
                            os.replace(restore_tmp, key_path)
                            _chmod_private_file(key_path)
                        except Exception:
                            if restore_fd_open:
                                os.close(restore_fd)
                            restore_tmp.unlink(missing_ok=True)
                    else:
                        key_path.unlink(missing_ok=True)
            except OSError:
                LOGGER.exception("Failed to restore previous installation key")
        raise
    finally:
        if staged_key is not None:
            staged_key.unlink(missing_ok=True)


def _copy_to_stage(source: Path, directory: Path) -> Path:
    descriptor, name = tempfile.mkstemp(prefix=".bookward-restore-", suffix=".sqlite3", dir=directory)
    try:
        _fchmod_private_fd(descriptor, label="staged restore database")
    finally:
        os.close(descriptor)
    staged = Path(name)
    try:
        shutil.copyfile(source, staged)
        _chmod_private_file(staged, require_write=True)
        with staged.open("rb") as handle:
            os.fsync(handle.fileno())
        return staged
    except Exception:
        staged.unlink(missing_ok=True)
        _remove_sidecars(staged)
        raise


def _read_file_restore_epoch(path: Path) -> int:
    baseline = recorded_restore_epoch(path)
    if not path.is_file():
        return baseline
    con = None
    try:
        con = sqlite3.connect(
            path.resolve().as_uri() + "?mode=ro", uri=True, timeout=30
        )
        return max(baseline, read_restore_epoch(con))
    except (OSError, sqlite3.Error):
        return baseline
    finally:
        if con is not None:
            con.close()


def _stage_restored_database(
    source: Path,
    directory: Path,
    *,
    minimum_epoch: int,
    migrate: bool = True,
    source_key_sidecar: Path | None = None,
    allow_unreadable_secrets: bool = False,
    recovery_hold_at: str | None = None,
    preserve_recovery_hold: bool = True,
) -> tuple[Path, int]:
    staged = _copy_to_stage(source, directory)
    try:
        if migrate:
            from .database import initialize
            from .tenancy import database_path_override

            with database_path_override(staged):
                initialize(seed_demo=False)
        con = sqlite3.connect(staged, timeout=30)
        try:
            con.execute("PRAGMA foreign_keys=ON")
            con.execute("BEGIN IMMEDIATE")
            tables = {
                item[0]
                for item in con.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            if "jobs" in tables:
                job_columns = {
                    item[1] for item in con.execute("PRAGMA table_info(jobs)")
                }
                if {"started_at", "heartbeat_at", "lease_token", "attempts"} <= job_columns:
                    con.execute(
                        "UPDATE jobs SET status='queued', started_at=NULL, "
                        "heartbeat_at=NULL, lease_token=NULL, "
                        "attempts=CASE WHEN COALESCE(attempts, 0) > 0 THEN attempts - 1 ELSE 0 END "
                        "WHERE status='running'"
                    )
                elif "started_at" in job_columns:
                    con.execute(
                        "UPDATE jobs SET status='queued', started_at=NULL "
                        "WHERE status='running'"
                    )
                else:
                    con.execute("UPDATE jobs SET status='queued' WHERE status='running'")
            if "association_runs" in tables:
                assoc_run_columns = {
                    item[1]
                    for item in con.execute("PRAGMA table_info(association_runs)")
                }
                if "status" in assoc_run_columns:
                    assignments = ["status='failed'"]
                    params: list[object] = []
                    if "error" in assoc_run_columns:
                        assignments.append("error=COALESCE(NULLIF(error, ''), ?)")
                        params.append("Interrupted before backup restore")
                    if "finished_at" in assoc_run_columns:
                        assignments.append(
                            "finished_at=COALESCE(finished_at, CURRENT_TIMESTAMP)"
                        )
                    con.execute(
                        f"UPDATE association_runs SET {', '.join(assignments)} "
                        "WHERE status='running'",
                        params,
                    )
            if "notification_deliveries" in tables:
                delivery_columns = {
                    item[1]
                    for item in con.execute(
                        "PRAGMA table_info(notification_deliveries)"
                    )
                }
                if "status" in delivery_columns:
                    delivery_assignments = ["status='failed'"]
                    delivery_params: list[object] = []
                    if "attempts" in delivery_columns:
                        delivery_assignments.append("attempts=COALESCE(attempts, 0)+1")
                    if "error" in delivery_columns:
                        delivery_assignments.append(
                            "error=COALESCE(NULLIF(error, ''), ?)"
                        )
                        delivery_params.append("Interrupted before backup restore")
                    if "updated_at" in delivery_columns:
                        delivery_assignments.append("updated_at=CURRENT_TIMESTAMP")
                    con.execute(
                        f"UPDATE notification_deliveries SET {', '.join(delivery_assignments)} "
                        "WHERE status='pending'",
                        delivery_params,
                    )
            if "librarr_imports" in tables:
                librarr_columns = {
                    item[1]
                    for item in con.execute("PRAGMA table_info(librarr_imports)")
                }
                if "status" in librarr_columns:
                    status_expr = (
                        FAILED_ATTEMPT_STATUS_SQL
                        if "delivery_status" in librarr_columns
                        else "'failed'"
                    )
                    librarr_assignments = [f"status={status_expr}"]
                    librarr_params: list[object] = []
                    if "error" in librarr_columns:
                        librarr_assignments.append(
                            "error=COALESCE(NULLIF(error, ''), ?)"
                        )
                        librarr_params.append("Interrupted before backup restore")
                    if "updated_at" in librarr_columns:
                        librarr_assignments.append("updated_at=CURRENT_TIMESTAMP")
                    con.execute(
                        f"UPDATE librarr_imports SET {', '.join(librarr_assignments)} "
                        "WHERE status='pending'",
                        librarr_params,
                    )
            con.execute(
                "CREATE TABLE IF NOT EXISTS settings ("
                "key TEXT PRIMARY KEY, value TEXT NOT NULL, "
                "secret INTEGER NOT NULL DEFAULT 0, "
                "updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
            )
            tables.add("settings")
            reseal_staged_database(
                con,
                tables,
                source_key_sidecar,
                allow_unreadable=allow_unreadable_secrets,
            )
            staged_epoch = read_restore_epoch(con)
            next_epoch = max(minimum_epoch, staged_epoch) + 1
            setting_columns = {
                item[1] for item in con.execute("PRAGMA table_info(settings)")
            }
            include_updated_at = "updated_at" in setting_columns
            upsert_setting(
                RESTORE_EPOCH_KEY,
                str(next_epoch),
                connection=con,
                include_updated_at=include_updated_at,
            )
            if recovery_hold_at is not None:
                upsert_setting(
                    RECOVERY_HOLD_KEY,
                    recovery_hold_at,
                    connection=con,
                    include_updated_at=include_updated_at,
                )
            elif not preserve_recovery_hold:
                con.execute(
                    "DELETE FROM settings WHERE key=?",
                    (RECOVERY_HOLD_KEY,),
                )
            con.commit()
            mode = con.execute("PRAGMA journal_mode").fetchone()
            if mode and str(mode[0]).lower() == "wal":
                con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                con.execute("PRAGMA journal_mode=DELETE")
        finally:
            con.close()
        _remove_sidecars(staged)
        _chmod_private_file(staged, require_write=True)
        with staged.open("rb") as handle:
            os.fsync(handle.fileno())
        _validate_snapshot(staged)
        return staged, next_epoch
    except Exception:
        staged.unlink(missing_ok=True)
        _remove_sidecars(staged)
        raise


def _read_valid_key_bytes_if_present(path: Path) -> bytes | None:
    if path.is_symlink() or not path.is_file():
        return None
    try:
        raw = path.read_bytes()
        Fernet(raw.strip())
        return raw
    except (OSError, ValueError):
        return None


def restore_backup(backup_id: str) -> dict:
    selected_key = None
    safety_backup = None
    safety_record = None
    staged = None
    replaced = False
    rollback_failed = False
    had_unrecoverable_journal = False
    live_path = profile_database_path()
    lock = database_lock(live_path)
    with _profile_backup_lock(live_path):
        source = _backup_path(backup_id)
        try:
            _validate_snapshot(source)
            selected_key = _restore_key_sidecar(source)
            _validate_snapshot_key(source, selected_key, allow_unreadable=True)
            with (
                profile_restore_lock(live_path, purpose="restore"),
                unbind_restore_epoch(),
                lock.quiesce() as deadline,
                lock.exclusive(deadline),
            ):
                _clear_active_llm_rerank_cache()
                hold_timestamp: str | None = None
                try:
                    prior_had_key_file = False
                    prior_fallback_key_bytes: bytes | None = None
                    had_journal_before = _has_restore_journal()
                    pre_hold = _read_profile_restore_hold(
                        live_path,
                        treat_uninitialized_as_held=not had_journal_before,
                    )
                    if had_journal_before and pre_hold is True:
                        pre_hold = None
                    if had_journal_before:
                        journal_path = _restore_journal_path()
                        journal_key = _restore_journal_key_path(journal_path)
                        prior_safety_id: str | None = None
                        try:
                            prior_safety_id, _, prior_had_key_file = (
                                _read_restore_journal_meta(journal_path)
                            )
                        except BackupError:
                            with _key_file_lock(installation_key_path()):
                                live_key = installation_key_path()
                                prior_had_key_file = (
                                    live_key.is_file() and not live_key.is_symlink()
                                ) or (
                                    journal_key.is_file()
                                    and not journal_key.is_symlink()
                                )
                        if _has_configured_key() and prior_had_key_file:
                            prior_fallback_key_bytes = _read_valid_key_bytes_if_present(
                                journal_key
                            )
                            if (
                                prior_fallback_key_bytes is None
                                and prior_safety_id is not None
                            ):
                                try:
                                    prior_safety_sidecar = _key_sidecar(
                                        _backup_path(prior_safety_id)
                                    )
                                except BackupError:
                                    prior_safety_sidecar = None
                                if prior_safety_sidecar is not None:
                                    prior_fallback_key_bytes = (
                                        _read_valid_key_bytes_if_present(
                                            prior_safety_sidecar
                                        )
                                    )
                            if prior_fallback_key_bytes is None:
                                with _key_file_lock(installation_key_path()):
                                    prior_fallback_key_bytes = (
                                        _read_valid_key_bytes_if_present(
                                            installation_key_path()
                                        )
                                    )
                        try:
                            recover_interrupted_restore()
                        except BackupError as exc:
                            if _is_lock_backup_error(exc):
                                raise
                            had_unrecoverable_journal = True
                    source = _backup_path(backup_id)
                    _validate_snapshot(source)
                    selected_key = _restore_key_sidecar(source)
                    _validate_snapshot_key(source, selected_key, allow_unreadable=True)
                    live_hold = (
                        None
                        if had_unrecoverable_journal
                        else _read_profile_restore_hold(live_path)
                    )
                    source_hold = _read_profile_restore_hold(
                        source, treat_uninitialized_as_held=False
                    )
                    if isinstance(pre_hold, str):
                        hold_timestamp = pre_hold
                    elif isinstance(live_hold, str):
                        hold_timestamp = live_hold
                    elif had_unrecoverable_journal:
                        hold_timestamp = (
                            source_hold
                            if isinstance(source_hold, str)
                            else _utc_now().isoformat(timespec="seconds")
                        )
                    elif pre_hold is True or live_hold is True:
                        hold_timestamp = (
                            source_hold
                            if isinstance(source_hold, str)
                            else _utc_now().isoformat(timespec="seconds")
                        )
                    live_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                    # Apply this release's migrations, requeue any orphaned running
                    # jobs while keeping queued work intact, and advance
                    # restore_epoch on the staged copy first. If staging fails,
                    # neither the live database nor key is touched.
                    staged, next_epoch = _stage_restored_database(
                        source,
                        live_path.parent,
                        minimum_epoch=_read_file_restore_epoch(live_path),
                        migrate=True,
                        source_key_sidecar=selected_key,
                        allow_unreadable_secrets=True,
                        recovery_hold_at=hold_timestamp,
                        preserve_recovery_hold=False,
                    )
                    live_selected_key = None if _has_configured_key() else selected_key

                    if had_unrecoverable_journal:
                        safety_backup = source
                        _write_restore_journal(
                            safety_backup,
                            source,
                            prior_had_key_file,
                            preserved_key_bytes=prior_fallback_key_bytes,
                        )
                        unfence_journal_key = _restore_journal_key_path()
                        unfence_live_key = (
                            unfence_journal_key
                            if (
                                _has_configured_key()
                                and prior_had_key_file
                                and unfence_journal_key.is_file()
                                and not unfence_journal_key.is_symlink()
                            )
                            else live_selected_key
                        )
                        replaced = True
                        if unfence_live_key is None and not prior_had_key_file:
                            _replace_live_database(
                                staged,
                                unfence_live_key,
                                rollback=True,
                                clear_generated_key=True,
                            )
                        else:
                            _replace_live_database(
                                staged, unfence_live_key, rollback=True
                            )
                    else:
                        if not live_path.exists() and not live_path.is_symlink():
                            LOGGER.warning(
                                "Live profile database is missing before restore; "
                                "skipping safety snapshot and using selected backup as fallback."
                            )
                            safety_backup = source
                        elif (
                            live_path.is_file()
                            and not live_path.is_symlink()
                            and _file_size(live_path) == 0
                        ):
                            LOGGER.warning(
                                "Live profile database is empty before restore; "
                                "skipping safety snapshot and using selected backup as fallback."
                            )
                            safety_backup = source
                        else:
                            try:
                                with _snapshot_trigger_scope("safety"):
                                    safety_backup = _create_snapshot_unlocked()
                            except Exception as exc:
                                if _is_sqlite_corruption_error(exc) or (
                                    isinstance(exc, BackupError)
                                    and str(exc) in _LIVE_SNAPSHOT_INTEGRITY_ERRORS
                                ):
                                    LOGGER.warning(
                                        "Skipping pre-restore safety snapshot for corrupt live profile database: %s",
                                        safe_error_message(exc, limit=160),
                                    )
                                    safety_backup = source
                                else:
                                    raise

                        def _begin_live_swap() -> None:
                            nonlocal replaced
                            _write_restore_journal(safety_backup, source)
                            replaced = True

                        _replace_live_database(
                            staged,
                            live_selected_key,
                            before_swap=_begin_live_swap,
                        )
                    staged = None
                    record_restore_epoch(next_epoch, live_path)
                    _clear_active_llm_rerank_cache()
                    with allow_restore_database_access():
                        with transaction() as con:
                            con.execute(
                                "DELETE FROM settings WHERE key=?",
                                (LAST_ERROR_KEY,),
                            )
                        _clear_restore_journal()
                    replaced = False
                except Exception:
                    if replaced:
                        if safety_backup:
                            rollback = None
                            try:
                                journal = _restore_journal_path()
                                had_key_file = False
                                if _has_restore_journal(journal):
                                    try:
                                        _, _, had_key_file = (
                                            _read_restore_journal_meta(journal)
                                        )
                                    except BackupError:
                                        had_key_file = False
                                safety_key, clear_key = _rollback_key_for_snapshot(
                                    safety_backup, journal, had_key_file
                                )
                                rollback, rollback_epoch = _stage_restored_database(
                                    safety_backup,
                                    live_path.parent,
                                    minimum_epoch=_read_file_restore_epoch(live_path),
                                    migrate=True,
                                    source_key_sidecar=safety_key,
                                    allow_unreadable_secrets=True,
                                    recovery_hold_at=hold_timestamp,
                                )
                                live_safety_key = (
                                    None
                                    if (
                                        clear_key
                                        or (_has_configured_key() and not had_key_file)
                                    )
                                    else safety_key
                                )
                                if clear_key:
                                    _replace_live_database(
                                        rollback,
                                        live_safety_key,
                                        rollback=True,
                                        clear_generated_key=True,
                                    )
                                else:
                                    _replace_live_database(
                                        rollback,
                                        live_safety_key,
                                        rollback=True,
                                    )
                                rollback = None
                                record_restore_epoch(rollback_epoch, live_path)
                                _clear_active_llm_rerank_cache()
                                _clear_restore_journal()
                            except Exception:
                                rollback_failed = True
                                LOGGER.exception(
                                    "Failed to roll back an unsuccessful Bookward restore"
                                )
                            finally:
                                if rollback is not None:
                                    rollback.unlink(missing_ok=True)
                                    _remove_sidecars(rollback)
                        else:
                            rollback_failed = True
                    raise
            safety_record = _backup_record(safety_backup)
            if hold_timestamp is None:
                _prune_backups(preserve_ids={backup_id, safety_backup.stem})
            return {
                "restored_backup": backup_id,
                "safety_backup": safety_record,
            }
        except ProfileDeletedError:
            raise
        except Exception as exc:
            if isinstance(exc, BackupError) and str(exc) in {
                PROFILE_RESTORE_LOCK_BUSY_ERROR,
                "The profile restore lockfile path is invalid.",
            }:
                raise
            if not isinstance(exc, BackupError):
                LOGGER.exception("Bookward restore failed")
            detail = safe_error_message(exc, limit=200)
            if rollback_failed:
                message = (
                    f"Restore failed; automatic rollback did not complete. {detail}"
                )
            else:
                message = (
                    f"Restore failed; the previous database remains active. {detail}"
                )
            _set_last_error(message)
            if rollback_failed or not isinstance(exc, BackupError):
                raise BackupError(message) from exc
            raise exc
        finally:
            if staged is not None:
                staged.unlink(missing_ok=True)
                _remove_sidecars(staged)


def _run_scheduled_auth_backup(stop: Any = None) -> dict | None:
    from .auth_retention import prune_auth_registry
    from .profiles import auth_path

    if _backup_stop_requested(stop):
        return None
    auth_hold: str | bool | None = False
    if auth_path().is_file():
        auth_hold = _auth_recovery_hold_value()
        if not auth_hold and not auth_recovery_hold_active():
            try:
                prune_auth_registry()
            except Exception:
                LOGGER.exception("Scheduled Bookward identity-registry pruning failed")
    if _backup_stop_requested(stop):
        return None
    scrubbed_pending = False
    if has_pending_auth_backup_scrubs():
        retry_pending_auth_backup_scrubs()
        scrubbed_pending = True
    if backup_interval_hours() <= 0:
        return None
    if auth_hold is False:
        auth_hold = _auth_recovery_hold_value()
    if isinstance(auth_hold, str):
        LOGGER.warning(
            "Scheduled identity-registry backup skipped while recovery hold is active; "
            "new account-registry changes are not backed up until the recovery hold is released"
        )
        return None
    if auth_hold is True or auth_recovery_hold_active():
        LOGGER.warning(
            "Scheduled identity-registry backup skipped because recovery hold status could not be read"
        )
        return None
    if scrubbed_pending:
        return None
    if _backup_stop_requested(stop):
        return None
    if not auth_backup_is_due():
        return None
    return create_auth_backup()


def _run_scheduled_profile_backup(
    profile_id: str, stop: Any = None
) -> dict | None:
    if _backup_stop_requested(stop):
        return None
    with profile_scope(profile_id):
        live_path = profile_database_path()
        lock = database_lock(live_path)
        if lock.is_deleted:
            raise ProfileDeletedError("Profile has been deleted")
        if _has_restore_journal() or lock.is_locked():
            return None
        interval_enabled = backup_interval_hours() > 0
        should_compact_after_archiving = False
        with lock.scheduler_guard() as can_schedule:
            if (
                not can_schedule
                or _backup_stop_requested(stop)
                or _has_restore_journal()
                or lock.is_locked()
            ):
                return None
            profile_hold = _recovery_hold_value()
            if isinstance(profile_hold, str):
                LOGGER.warning(
                    "Scheduled Bookward backup skipped for profile %s while recovery hold is active; "
                    "its maintenance and new backups are paused until the recovery hold is released",
                    profile_id,
                )
                return None
            if profile_hold is True:
                LOGGER.warning(
                    "Scheduled Bookward backup skipped for profile %s because recovery hold status could not be read",
                    profile_id,
                )
                return None
            try:
                if maintenance_is_due():
                    run_scheduled_maintenance()
            except ProfileDeletedError:
                raise
            except Exception:
                LOGGER.exception(
                    "Scheduled Bookward storage maintenance failed for profile %s",
                    profile_id,
                )
            try:
                # One group per poll keeps a large backlog from crowding out requests.
                if not _backup_stop_requested(stop):
                    archived = run_scoring_archive_step(stop=stop, compact=False)
                    should_compact_after_archiving = (
                        archived == 0
                        and not _backup_stop_requested(stop)
                        and not lock.is_locked()
                        and not _has_restore_journal()
                    )
            except ProfileDeletedError:
                raise
            except Exception:
                LOGGER.exception(
                    "Compressing old scoring evidence failed for profile %s",
                    profile_id,
                )
        if should_compact_after_archiving and not _backup_stop_requested(stop):
            try:
                _compact_after_archiving(stop=stop)
            except ProfileDeletedError:
                raise
            except Exception:
                LOGGER.exception(
                    "Compacting storage after scoring archive failed for profile %s",
                    profile_id,
                )
        if not interval_enabled or _backup_stop_requested(stop):
            return None
        with _profile_backup_lock(live_path).try_acquire() as acquired:
            if not acquired:
                return None
            if lock.is_deleted:
                raise ProfileDeletedError("Profile has been deleted")
            if (
                _backup_stop_requested(stop)
                or _has_restore_journal()
                or lock.is_locked()
                or not backup_is_due()
            ):
                return None
            try:
                return create_backup(trigger="scheduled")
            except RecoveryHoldError:
                LOGGER.info(
                    "Scheduled Bookward backup skipped for profile %s while recovery hold is active",
                    profile_id,
                )
                return None


def _prune_disabled_profile_backups(
    profile_id: str, expire_before: datetime | None
) -> None:
    from .profiles import disabled_profile_ids

    with profile_scope(profile_id):
        live_path = profile_database_path()
        if is_database_deleted(live_path):
            raise ProfileDeletedError("Profile has been deleted")
        if not backup_directory().is_dir():
            return
        with _profile_backup_lock(live_path).try_acquire() as acquired:
            if not acquired:
                return
            with database_lock(live_path).try_shared() as db_shared:
                if not db_shared or _has_restore_journal():
                    return
                if is_database_deleted(live_path):
                    raise ProfileDeletedError("Profile has been deleted")
                try:
                    db_missing = (
                        not live_path.is_file() or live_path.stat().st_size == 0
                    )
                except OSError:
                    LOGGER.warning(
                        "Scheduled Bookward backup pruning skipped for disabled profile %s "
                        "because profile database status could not be read",
                        profile_id,
                    )
                    return
                if db_missing:
                    if list_backups():
                        LOGGER.warning(
                            "Scheduled Bookward backup pruning skipped for disabled profile %s "
                            "while profile database is missing and surviving snapshots exist",
                            profile_id,
                        )
                    return
                if recovery_hold_active() or auth_recovery_hold_active():
                    return
                # The account can be re-enabled while earlier profiles are pruned.
                if profile_id not in disabled_profile_ids():
                    return
                _prune_backups(expire_before=expire_before)


async def backup_scheduler_loop(stop: asyncio.Event) -> None:
    """Poll for due backups and back off after a failed profile backup."""
    profile_retry_at: dict[str, float] = {}

    stop_token = _ACTIVE_BACKUP_STOP.set(stop)
    try:
        try:
            await asyncio.wait_for(stop.wait(), timeout=BACKUP_INITIAL_DELAY_SECONDS)
        except TimeoutError:
            pass
        while not stop.is_set():
            from .profiles import (
                disabled_profile_ids,
                profile_ids,
                recover_incomplete_account_erasures,
            )

            try:
                await asyncio.to_thread(recover_incomplete_account_erasures)
            except Exception:
                LOGGER.exception("Scheduled completion of tombstoned account erasure failed")
            try:
                await asyncio.to_thread(_run_scheduled_auth_backup)
            except Exception:
                LOGGER.exception("Scheduled identity-registry backup failed")
            active_profiles_ok = False
            try:
                active_profiles = await asyncio.to_thread(profile_ids)
                active_profiles_ok = True
            except Exception:
                LOGGER.exception("Could not enumerate profiles for scheduled backups")
                active_profiles = []
            now = monotonic()
            profile_retry_at = {
                profile_id: retry_at
                for profile_id, retry_at in profile_retry_at.items()
                if retry_at > now
            }
            for profile_id in active_profiles:
                if stop.is_set():
                    break
                try:
                    if profile_id not in profile_retry_at:
                        await asyncio.to_thread(_run_scheduled_profile_backup, profile_id)
                except ProfileDeletedError:
                    continue
                except RecoveryHoldError:
                    LOGGER.info(
                        "Scheduled Bookward backup skipped for profile %s while recovery hold is active",
                        profile_id,
                    )
                except Exception:
                    profile_retry_at[profile_id] = monotonic() + PROFILE_BACKUP_FAILURE_RETRY_SECONDS
                    LOGGER.exception("Scheduled Bookward backup failed for profile %s", profile_id)
            if active_profiles_ok:
                try:
                    disabled_profiles = await asyncio.to_thread(disabled_profile_ids)
                except Exception:
                    LOGGER.exception("Could not enumerate disabled profiles for backup pruning")
                    disabled_profiles = []
                if disabled_profiles:
                    interval = backup_interval_hours()
                    expire_before = (
                        _utc_now()
                        - timedelta(hours=interval * backup_retention_count())
                        if interval > 0
                        else None
                    )
                    for profile_id in disabled_profiles:
                        try:
                            await asyncio.to_thread(
                                _prune_disabled_profile_backups, profile_id, expire_before
                            )
                        except ProfileDeletedError:
                            continue
                        except Exception:
                            LOGGER.exception(
                                "Scheduled Bookward backup pruning failed for disabled profile %s",
                                profile_id,
                            )
            try:
                await asyncio.wait_for(stop.wait(), timeout=BACKUP_POLL_SECONDS)
            except TimeoutError:
                pass
    finally:
        _ACTIVE_BACKUP_STOP.reset(stop_token)
