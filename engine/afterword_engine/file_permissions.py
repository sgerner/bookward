"""Shared private (0o600) file permission helpers and per-inode warning cache.

This stdlib-only leaf module centralizes tolerated chmod error handling and
bounded LRU warning deduplication across storage, backup, manifest, and key
sidecar modules without introducing internal import cycles.
"""

from __future__ import annotations

from collections import OrderedDict
import errno
import logging
import os
from pathlib import Path
import stat
import threading

MAX_CHMOD_WARNED_INODES = 4096
_GROUP_OR_OTHER_MODE_MASK = stat.S_IRWXG | stat.S_IRWXO
TOLERATED_CHMOD_ERRNOS: frozenset[int] = frozenset(
    {
        errno.EPERM,
        errno.EACCES,
        errno.ENOTSUP,
        getattr(errno, "EOPNOTSUPP", errno.ENOTSUP),
        errno.EROFS,
    }
)

_CHMOD_WARN_LOCK = threading.Lock()
_CHMOD_WARNED_INODES: OrderedDict[tuple[int, int], None] = OrderedDict()


def _has_group_or_other_access(mode: int) -> bool:
    """Return True when file mode bits grant any group or other access."""
    return bool(stat.S_IMODE(mode) & _GROUP_OR_OTHER_MODE_MASK)


def is_tolerated_chmod_error(exc: OSError) -> bool:
    """Return True when chmod/fchmod failed due to a tolerated host-mount errno."""
    return isinstance(exc, PermissionError) or exc.errno in TOLERATED_CHMOD_ERRNOS


def clear_chmod_warning_inode(identity: tuple[int, int]) -> None:
    """Remove an inode identity from the deduplicated warning cache."""
    if not _CHMOD_WARNED_INODES:
        return
    with _CHMOD_WARN_LOCK:
        _CHMOD_WARNED_INODES.pop(identity, None)


def record_chmod_warning_inode(identity: tuple[int, int]) -> bool:
    """Record an inode warning with LRU refresh; return True if newly recorded."""
    with _CHMOD_WARN_LOCK:
        if identity in _CHMOD_WARNED_INODES:
            _CHMOD_WARNED_INODES.move_to_end(identity)
            return False
        if len(_CHMOD_WARNED_INODES) >= MAX_CHMOD_WARNED_INODES:
            _CHMOD_WARNED_INODES.popitem(last=False)
        _CHMOD_WARNED_INODES[identity] = None
        return True


def clear_chmod_warning_cache() -> None:
    """Clear all recorded inode entries from the chmod warning cache."""
    with _CHMOD_WARN_LOCK:
        _CHMOD_WARNED_INODES.clear()


def fchmod_private_fd(
    descriptor: int,
    *,
    label: str,
    logger: logging.Logger,
    error_cls: type[Exception] = PermissionError,
    invalid_file_message: str | None = None,
    require_private_mode: bool = False,
    unsafe_mode_error_message: str | None = None,
) -> None:
    """Restrict an open regular file descriptor to mode 0o600 with tolerated-errno fallback."""
    try:
        os.fchmod(descriptor, 0o600)
        if _CHMOD_WARNED_INODES:
            fd_stat = os.fstat(descriptor)
            clear_chmod_warning_inode((fd_stat.st_dev, fd_stat.st_ino))
    except OSError as exc:
        if not is_tolerated_chmod_error(exc):
            raise
        fd_stat = os.fstat(descriptor)
        if invalid_file_message is not None and not stat.S_ISREG(fd_stat.st_mode):
            raise error_cls(invalid_file_message) from exc
        if require_private_mode and _has_group_or_other_access(fd_stat.st_mode):
            if unsafe_mode_error_message is not None:
                raise error_cls(unsafe_mode_error_message) from exc
            raise error_cls(
                f"Refusing to use {label} with insecure permissions "
                f"{oct(stat.S_IMODE(fd_stat.st_mode))}"
            ) from exc
        if record_chmod_warning_inode((fd_stat.st_dev, fd_stat.st_ino)):
            logger.warning(
                "Could not restrict permissions on %s: %s",
                label,
                exc,
            )


def chmod_private_file(
    target: Path,
    *,
    label: str,
    logger: logging.Logger,
    access_flags: int = os.R_OK,
    verify_open: bool = True,
    error_cls: type[Exception] = PermissionError,
    stat_error_message: str | None = None,
    symlink_error_message: str = "File cannot be a symlink",
    non_regular_error_message: str | None = None,
    access_error_message: str | None = None,
    untolerated_error_message: str | None = None,
    ignore_missing_initial: bool = False,
    ignore_missing_post: bool = False,
    include_error_in_warning: bool = True,
    require_private_mode: bool = False,
    unsafe_mode_error_message: str | None = None,
) -> None:
    """Restrict a regular non-symlink file to mode 0o600 with tolerated-errno fallback."""
    try:
        file_stat = os.lstat(target)
    except FileNotFoundError:
        if ignore_missing_initial:
            return
        if stat_error_message is not None:
            raise error_cls(stat_error_message)
        raise
    except OSError as exc:
        if stat_error_message is not None:
            raise error_cls(stat_error_message) from exc
        raise

    if stat.S_ISLNK(file_stat.st_mode):
        raise error_cls(symlink_error_message)
    if not stat.S_ISREG(file_stat.st_mode):
        raise error_cls(non_regular_error_message or symlink_error_message)

    identity = (file_stat.st_dev, file_stat.st_ino)
    try:
        target.chmod(0o600)
        clear_chmod_warning_inode(identity)
    except FileNotFoundError as exc:
        if ignore_missing_initial:
            return
        if untolerated_error_message is not None:
            raise error_cls(untolerated_error_message) from exc
        raise
    except OSError as exc:
        if not is_tolerated_chmod_error(exc):
            if untolerated_error_message is not None:
                raise error_cls(untolerated_error_message) from exc
            raise
        try:
            post_stat = os.lstat(target)
        except FileNotFoundError:
            if ignore_missing_post:
                return
            raise
        if stat.S_ISLNK(post_stat.st_mode):
            raise error_cls(symlink_error_message) from exc
        if not stat.S_ISREG(post_stat.st_mode):
            raise error_cls(non_regular_error_message or symlink_error_message) from exc
        if require_private_mode and _has_group_or_other_access(post_stat.st_mode):
            if unsafe_mode_error_message is not None:
                raise error_cls(unsafe_mode_error_message) from exc
            raise error_cls(
                f"Refusing to use {label} with insecure permissions "
                f"{oct(stat.S_IMODE(post_stat.st_mode))}"
            ) from exc
        if access_flags:
            if not os.access(target, access_flags):
                if access_error_message is not None:
                    raise error_cls(access_error_message) from exc
                raise
            if verify_open:
                open_mode = "r+b" if (access_flags & os.W_OK) else "rb"
                try:
                    with target.open(open_mode):
                        pass
                except FileNotFoundError:
                    if ignore_missing_post:
                        return
                    raise
                except OSError as access_exc:
                    if access_error_message is not None:
                        raise error_cls(access_error_message) from access_exc
                    raise
        warn_identity = (post_stat.st_dev, post_stat.st_ino)
        if record_chmod_warning_inode(warn_identity):
            if include_error_in_warning:
                logger.warning(
                    "Could not restrict permissions on %s: %s",
                    label,
                    exc,
                )
            else:
                logger.warning(
                    "Could not restrict permissions on %s",
                    label,
                )
