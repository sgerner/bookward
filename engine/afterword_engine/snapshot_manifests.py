"""Private sidecar manifests and dual-bucket retention helpers for profile snapshots.

Snapshot manifests store non-sensitive origin (`scheduled`, `manual`, `safety`)
and item counts (`reads_count`, `shortlist_count`, `sources_count`) beside each
profile `.sqlite3` backup with `0600` permissions so backup listings never open
SQLite files and pre-manifest snapshots degrade cleanly to `trigger="unknown"`
with `None` counts.
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Iterable, Mapping, Sequence, Set as AbstractSet
from datetime import datetime
import errno
import json
import logging
import os
from pathlib import Path
import sqlite3
import stat
import tempfile
import threading
from typing import Any
from cryptography.fernet import Fernet, InvalidToken

LOGGER = logging.getLogger(__name__)
_CHMOD_WARN_LOCK = threading.Lock()
_CHMOD_WARNED_INODES: OrderedDict[tuple[int, int], None] = OrderedDict()
_TOLERATED_CHMOD_ERRNOS: frozenset[int] = frozenset(
    {
        errno.EPERM,
        errno.EACCES,
        errno.ENOTSUP,
        getattr(errno, "EOPNOTSUPP", errno.ENOTSUP),
        errno.EROFS,
    }
)


def _record_manifest_chmod_warning(identity: tuple[int, int]) -> bool:
    with _CHMOD_WARN_LOCK:
        if identity in _CHMOD_WARNED_INODES:
            _CHMOD_WARNED_INODES.move_to_end(identity)
            return False
        if len(_CHMOD_WARNED_INODES) >= 4096:
            _CHMOD_WARNED_INODES.popitem(last=False)
        _CHMOD_WARNED_INODES[identity] = None
        return True
BACKUP_TRIGGERS: tuple[str, ...] = ("scheduled", "manual", "safety")
SAFETY_BACKUP_RETENTION_COUNT = 3
MANIFEST_MAX_BYTES = 64 * 1024
MANIFEST_TEMP_PREFIX = ".bookward-manifest-"
SNAPSHOT_KEY_CHECK_PLAINTEXT = b"bookward-snapshot-key-check-v1"


def manifest_sidecar_path(backup_path: Path) -> Path:
    return backup_path.with_name(f"{backup_path.stem}.manifest.json")


def create_snapshot_key_check(fernet_key: bytes) -> str:
    """Create an encrypted verification value without storing raw Fernet keys."""
    return "fernet:" + Fernet(fernet_key).encrypt(SNAPSHOT_KEY_CHECK_PLAINTEXT).decode(
        "utf-8"
    )


def _can_decrypt_ciphertext(ciphertext: bytes, ciphers: Sequence[Fernet]) -> bool:
    for cipher in ciphers:
        try:
            cipher.decrypt(ciphertext)
            return True
        except InvalidToken:
            continue
    return False


def collect_snapshot_unreadable_secrets(
    con: sqlite3.Connection, ciphers: Sequence[Fernet]
) -> list[str]:
    """Return sorted identifiers of encrypted rows in snapshot SQLite that fail decryption."""
    tables = {
        str(item[0])
        for item in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    }
    unreadable: set[str] = set()
    if "settings" in tables:
        for raw_key, raw_value in con.execute(
            "SELECT key, value FROM settings "
            "WHERE value LIKE 'fernet:%' AND (secret=1 OR key='goodreads_rss_url')"
        ):
            encoded = str(raw_value).removeprefix("fernet:").encode("utf-8")
            if not _can_decrypt_ciphertext(encoded, ciphers):
                unreadable.add(str(raw_key))
    if "llm_connections" in tables:
        for row_id, raw_secret in con.execute(
            "SELECT rowid, secret FROM llm_connections WHERE secret LIKE 'fernet:%'"
        ):
            encoded = str(raw_secret).removeprefix("fernet:").encode("utf-8")
            if not _can_decrypt_ciphertext(encoded, ciphers):
                unreadable.add(f"llm_connections:{int(row_id)}")
    return sorted(unreadable)


def collect_snapshot_counts(con: sqlite3.Connection) -> dict[str, int]:
    tables = {
        str(item[0])
        for item in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    }
    reads_count = (
        int(con.execute("SELECT COUNT(*) FROM reads").fetchone()[0] or 0)
        if "reads" in tables
        else 0
    )
    shortlist_count = 0
    if "candidates" in tables:
        candidate_columns = {
            str(item[1]) for item in con.execute("PRAGMA table_info(candidates)")
        }
        if "status" in candidate_columns:
            shortlist_count = int(
                con.execute(
                    "SELECT COUNT(*) FROM candidates WHERE status IN ('saved', 'imported')"
                ).fetchone()[0]
                or 0
            )
        else:
            shortlist_count = int(
                con.execute("SELECT COUNT(*) FROM candidates").fetchone()[0] or 0
            )
    sources_count = (
        int(con.execute("SELECT COUNT(*) FROM sources").fetchone()[0] or 0)
        if "sources" in tables
        else 0
    )
    return {
        "reads_count": max(0, reads_count),
        "shortlist_count": max(0, shortlist_count),
        "sources_count": max(0, sources_count),
    }


def write_snapshot_manifest(
    backup_path: Path,
    *,
    trigger: str,
    created_at: str,
    counts: Mapping[str, int],
    unreadable_secrets: Iterable[str] | None = None,
    key_check: str | None = None,
) -> None:
    """Write snapshot origin, content counts, and secret verification metadata, mode 0600."""

    normalized_trigger = trigger if trigger in BACKUP_TRIGGERS else "manual"
    sidecar = manifest_sidecar_path(backup_path)
    if sidecar.is_symlink():
        raise ValueError("Snapshot manifest file cannot be a symlink")
    document: dict[str, Any] = {
        "version": 1,
        "trigger": normalized_trigger,
        "created_at": created_at,
        "reads_count": int(counts.get("reads_count", 0)),
        "shortlist_count": int(counts.get("shortlist_count", 0)),
        "sources_count": int(counts.get("sources_count", 0)),
    }
    if unreadable_secrets is not None:
        document["unreadable_secrets"] = sorted(
            {str(item) for item in unreadable_secrets if str(item)}
        )
    if key_check is not None:
        document["key_check"] = str(key_check)
    payload = json.dumps(document, separators=(",", ":")).encode("utf-8")
    descriptor, name = tempfile.mkstemp(
        prefix=MANIFEST_TEMP_PREFIX, suffix=".tmp", dir=sidecar.parent
    )
    temporary = Path(name)
    descriptor_open = True
    try:
        try:
            os.fchmod(descriptor, 0o600)
        except OSError as exc:
            if not (isinstance(exc, PermissionError) or exc.errno in _TOLERATED_CHMOD_ERRNOS):
                raise
            fd_stat = os.fstat(descriptor)
            if _record_manifest_chmod_warning((fd_stat.st_dev, fd_stat.st_ino)):
                LOGGER.warning(
                    "Could not restrict permissions on snapshot manifest %s: %s",
                    sidecar.name,
                    exc,
                )
        descriptor_open = False
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        if sidecar.is_symlink():
            raise ValueError("Snapshot manifest file cannot be a symlink")
        os.replace(temporary, sidecar)
        sidecar_stat = os.lstat(sidecar)
        if stat.S_ISLNK(sidecar_stat.st_mode) or not stat.S_ISREG(sidecar_stat.st_mode):
            raise PermissionError("Snapshot manifest cannot be a symlink")
        identity = (sidecar_stat.st_dev, sidecar_stat.st_ino)
        try:
            sidecar.chmod(0o600)
            if _CHMOD_WARNED_INODES:
                with _CHMOD_WARN_LOCK:
                    _CHMOD_WARNED_INODES.pop(identity, None)
        except OSError as exc:
            if not (isinstance(exc, PermissionError) or exc.errno in _TOLERATED_CHMOD_ERRNOS):
                raise
            if sidecar.is_symlink() or not os.access(sidecar, os.R_OK):
                raise
            if _record_manifest_chmod_warning(identity):
                LOGGER.warning(
                    "Could not restrict permissions on snapshot manifest %s: %s",
                    sidecar.name,
                    exc,
                )
    except Exception:
        if descriptor_open:
            os.close(descriptor)
        temporary.unlink(missing_ok=True)
        raise


def _parse_manifest_count(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _parse_manifest_unreadable_list(value: object) -> list[str] | None:
    if not isinstance(value, list):
        return None
    parsed: set[str] = set()
    for item in value:
        if not isinstance(item, str) or not item:
            return None
        parsed.add(item)
    return sorted(parsed)


def read_snapshot_manifest(backup_path: Path) -> dict[str, str | int | None]:
    """Read manifest metadata without touching SQLite; degrade safely if missing/corrupt."""

    defaults: dict[str, str | int | None] = {
        "trigger": "unknown",
        "reads_count": None,
        "shortlist_count": None,
        "sources_count": None,
        "unreadable_secrets_count": None,
    }
    sidecar = manifest_sidecar_path(backup_path)
    try:
        if sidecar.is_symlink() or not sidecar.is_file():
            return defaults
        stat_result = sidecar.stat()
        if stat_result.st_size <= 0 or stat_result.st_size > MANIFEST_MAX_BYTES:
            return defaults
        raw = json.loads(sidecar.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return defaults
    if not isinstance(raw, dict):
        return defaults
    raw_trigger = raw.get("trigger")
    trigger = (
        raw_trigger
        if isinstance(raw_trigger, str) and raw_trigger in BACKUP_TRIGGERS
        else "unknown"
    )
    unreadable_list = _parse_manifest_unreadable_list(raw.get("unreadable_secrets"))
    return {
        "trigger": trigger,
        "reads_count": _parse_manifest_count(raw.get("reads_count")),
        "shortlist_count": _parse_manifest_count(raw.get("shortlist_count")),
        "sources_count": _parse_manifest_count(raw.get("sources_count")),
        "unreadable_secrets_count": (
            len(unreadable_list) if unreadable_list is not None else None
        ),
    }


def read_snapshot_manifest_verification(
    backup_path: Path,
) -> tuple[str | None, frozenset[str] | None]:
    """Read key-check and unreadable-secret identifiers for snapshot validation."""

    sidecar = manifest_sidecar_path(backup_path)
    if sidecar.is_symlink():
        raise ValueError("Snapshot manifest file cannot be a symlink")
    if not sidecar.exists():
        return None, None
    if not sidecar.is_file():
        raise ValueError("Snapshot manifest path is invalid")
    stat_result = sidecar.stat()
    if stat_result.st_size <= 0 or stat_result.st_size > MANIFEST_MAX_BYTES:
        raise ValueError("Snapshot manifest size is invalid")
    raw = json.loads(sidecar.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("Snapshot manifest must be a JSON object")
    raw_unreadable = raw.get("unreadable_secrets")
    parsed_unreadable: frozenset[str] | None = None
    if raw_unreadable is not None:
        normalized_list = _parse_manifest_unreadable_list(raw_unreadable)
        if normalized_list is None:
            raise ValueError("Snapshot manifest unreadable_secrets is invalid")
        parsed_unreadable = frozenset(normalized_list)
    if "key_check" not in raw or raw.get("key_check") is None:
        return None, parsed_unreadable
    raw_key_check = raw.get("key_check")
    if not isinstance(raw_key_check, str) or not raw_key_check.startswith("fernet:"):
        raise ValueError("Snapshot manifest key_check is invalid")
    return (
        raw_key_check,
        parsed_unreadable if parsed_unreadable is not None else frozenset(),
    )


def non_safety_backups(backups: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Return scheduled, manual, and pre-manifest (`unknown`) backups in order."""

    return [dict(item) for item in backups if item.get("trigger") != "safety"]


def partition_backups_for_retention(
    backups: Sequence[Mapping[str, Any]],
    *,
    regular_limit: int,
    safety_limit: int = SAFETY_BACKUP_RETENTION_COUNT,
    protected_ids: AbstractSet[str] = frozenset(),
    expire_before: datetime | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Split sorted backups into `(keep, expired)` across independent regular and safety buckets."""

    keep: list[dict[str, Any]] = []
    expired: list[dict[str, Any]] = []
    regular_index = 0
    safety_index = 0
    for raw_item in backups:
        item = dict(raw_item)
        is_safety = item.get("trigger") == "safety"
        bucket_index = safety_index if is_safety else regular_index
        bucket_limit = safety_limit if is_safety else regular_limit
        if is_safety:
            safety_index += 1
        else:
            regular_index += 1
        if item["id"] in protected_ids:
            keep.append(item)
            continue
        created_at = datetime.fromisoformat(str(item["created_at"]))
        if bucket_index >= bucket_limit or (
            expire_before is not None and created_at <= expire_before
        ):
            expired.append(item)
        else:
            keep.append(item)
    return keep, expired


def remove_orphan_manifests(directory: Path, retained_ids: AbstractSet[str]) -> None:
    if not directory.is_dir():
        return
    for manifest_file in directory.glob("bookward-*.manifest.json"):
        backup_id = manifest_file.name.removesuffix(".manifest.json")
        if backup_id not in retained_ids and not manifest_file.is_symlink():
            try:
                manifest_file.unlink(missing_ok=True)
            except OSError:
                LOGGER.warning("Could not remove an orphaned Bookward backup manifest")
