"""Private sidecar manifests and dual-bucket retention helpers for profile snapshots.

Snapshot manifests store non-sensitive origin (`scheduled`, `manual`, `safety`)
and item counts (`reads_count`, `shortlist_count`, `sources_count`) beside each
profile `.sqlite3` backup with `0600` permissions so backup listings never open
SQLite files and pre-manifest snapshots degrade cleanly to `trigger="unknown"`
with `None` counts.
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Mapping, Sequence, Set as AbstractSet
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


def manifest_sidecar_path(backup_path: Path) -> Path:
    return backup_path.with_name(f"{backup_path.stem}.manifest.json")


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
) -> None:
    """Write snapshot origin and content counts beside the snapshot, mode 0600."""

    normalized_trigger = trigger if trigger in BACKUP_TRIGGERS else "manual"
    sidecar = manifest_sidecar_path(backup_path)
    payload = json.dumps(
        {
            "version": 1,
            "trigger": normalized_trigger,
            "created_at": created_at,
            "reads_count": int(counts.get("reads_count", 0)),
            "shortlist_count": int(counts.get("shortlist_count", 0)),
            "sources_count": int(counts.get("sources_count", 0)),
        },
        separators=(",", ":"),
    ).encode("utf-8")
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


def read_snapshot_manifest(backup_path: Path) -> dict[str, str | int | None]:
    """Read manifest metadata without touching SQLite; degrade safely if missing/corrupt."""

    defaults: dict[str, str | int | None] = {
        "trigger": "unknown",
        "reads_count": None,
        "shortlist_count": None,
        "sources_count": None,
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
    return {
        "trigger": trigger,
        "reads_count": _parse_manifest_count(raw.get("reads_count")),
        "shortlist_count": _parse_manifest_count(raw.get("shortlist_count")),
        "sources_count": _parse_manifest_count(raw.get("sources_count")),
    }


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
