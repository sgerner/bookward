"""Unit tests for shared private file permission helpers and LRU warning cache."""

from __future__ import annotations

import ast
import errno
import logging
import os
from pathlib import Path
import stat
import tempfile

from cryptography.fernet import Fernet
import pytest

from afterword_engine import (
    backups,
    database as db_module,
    file_permissions,
    profiles,
    registry_keys,
    secret_migration,
    snapshot_manifests,
)
from afterword_engine.config import settings


@pytest.fixture(autouse=True)
def _reset_chmod_warning_cache():
    file_permissions.clear_chmod_warning_cache()
    yield
    file_permissions.clear_chmod_warning_cache()


def test_file_permissions_is_stdlib_only_leaf_module():
    source_path = Path(file_permissions.__file__)
    tree = ast.parse(source_path.read_text(encoding="utf-8"), filename=str(source_path))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            assert node.level == 0, "file_permissions.py must not have relative imports"
            assert not (node.module or "").startswith("afterword_engine")
        elif isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith("afterword_engine")


@pytest.mark.parametrize(
    "err",
    [
        PermissionError(errno.EPERM, "Operation not permitted"),
        OSError(errno.EPERM, "Operation not permitted"),
        OSError(errno.EACCES, "Permission denied"),
        OSError(errno.ENOTSUP, "Operation not supported"),
        OSError(getattr(errno, "EOPNOTSUPP", errno.ENOTSUP), "Operation not supported"),
        OSError(errno.EROFS, "Read-only file system"),
    ],
)
def test_is_tolerated_chmod_error_accepts_tolerated_errors(err: OSError):
    assert file_permissions.is_tolerated_chmod_error(err) is True


@pytest.mark.parametrize(
    "err",
    [
        OSError(errno.EIO, "I/O error"),
        FileNotFoundError(errno.ENOENT, "No such file or directory"),
        OSError(errno.EBADF, "Bad file descriptor"),
    ],
)
def test_is_tolerated_chmod_error_rejects_untolerated_errors(err: OSError):
    assert file_permissions.is_tolerated_chmod_error(err) is False


def test_record_chmod_warning_inode_lru_refresh_and_4096_eviction():
    limit = file_permissions.MAX_CHMOD_WARNED_INODES
    assert limit == 4096

    # Fill cache to capacity: (1, 0) .. (1, 4095)
    for idx in range(limit):
        assert file_permissions.record_chmod_warning_inode((1, idx)) is True

    # Refresh (1, 0) via cache hit so (1, 1) becomes the least-recently used entry.
    assert file_permissions.record_chmod_warning_inode((1, 0)) is False

    # Inserting one new entry evicts (1, 1), NOT (1, 0).
    assert file_permissions.record_chmod_warning_inode((1, limit)) is True
    assert len(file_permissions._CHMOD_WARNED_INODES) == limit

    # (1, 0) is still present (cache hit -> False).
    assert file_permissions.record_chmod_warning_inode((1, 0)) is False
    # (1, 1) was evicted (cache miss -> True).
    assert file_permissions.record_chmod_warning_inode((1, 1)) is True

    # Clearing a single inode allows it to warn again.
    file_permissions.clear_chmod_warning_inode((1, 0))
    assert file_permissions.record_chmod_warning_inode((1, 0)) is True

    # Clearing the entire cache resets all entries.
    file_permissions.clear_chmod_warning_cache()
    assert len(file_permissions._CHMOD_WARNED_INODES) == 0


def test_chmod_private_file_rejects_symlinks_and_directories(tmp_path: Path):
    logger = logging.getLogger("test.file_permissions")
    real_file = tmp_path / "real.dat"
    real_file.write_bytes(b"hello")
    symlink = tmp_path / "link.dat"
    symlink.symlink_to(real_file)

    with pytest.raises(PermissionError, match="cannot be a symlink"):
        file_permissions.chmod_private_file(
            symlink,
            label="test file",
            logger=logger,
            error_cls=PermissionError,
            symlink_error_message="Test file cannot be a symlink",
        )

    subdir = tmp_path / "dir"
    subdir.mkdir()
    with pytest.raises(PermissionError, match="must be a regular file"):
        file_permissions.chmod_private_file(
            subdir,
            label="test dir",
            logger=logger,
            error_cls=PermissionError,
            symlink_error_message="Test file cannot be a symlink",
            non_regular_error_message="Test path must be a regular file",
        )


def test_chmod_private_file_tolerated_fallback_deduplicates_and_clears_on_success(
    tmp_path: Path, monkeypatch, caplog
):
    logger = logging.getLogger("test.file_permissions.fallback")
    target = tmp_path / "private.dat"
    target.write_bytes(b"secret")

    real_chmod = Path.chmod
    fail_chmod = True

    def fake_chmod(self: Path, mode: int, *, follow_symlinks: bool = True):
        if self == target and fail_chmod:
            raise OSError(errno.ENOTSUP, "Operation not supported")
        return real_chmod(self, mode, follow_symlinks=follow_symlinks)

    monkeypatch.setattr(Path, "chmod", fake_chmod)
    caplog.set_level(logging.WARNING, logger=logger.name)

    file_permissions.chmod_private_file(target, label=f"file {target.name}", logger=logger)
    file_permissions.chmod_private_file(target, label=f"file {target.name}", logger=logger)
    assert len(caplog.records) == 1
    assert f"Could not restrict permissions on file {target.name}:" in caplog.records[0].getMessage()

    # Once chmod succeeds, the inode is cleared so a later failure warns again.
    fail_chmod = False
    file_permissions.chmod_private_file(target, label=f"file {target.name}", logger=logger)
    fail_chmod = True
    file_permissions.chmod_private_file(target, label=f"file {target.name}", logger=logger)
    assert len(caplog.records) == 2


def test_chmod_private_file_reraises_untolerated_errno(tmp_path: Path, monkeypatch):
    logger = logging.getLogger("test.file_permissions.untolerated")
    target = tmp_path / "ioerr.dat"
    target.write_bytes(b"data")

    def fail_eio(self: Path, mode: int, *, follow_symlinks: bool = True):
        if self == target:
            raise OSError(errno.EIO, "Input/output error")
        return None

    monkeypatch.setattr(Path, "chmod", fail_eio)
    with pytest.raises(OSError) as exc_info:
        file_permissions.chmod_private_file(target, label="ioerr", logger=logger)
    assert exc_info.value.errno == errno.EIO


def test_fchmod_private_fd_tolerates_eperm_and_deduplicates(
    tmp_path: Path, monkeypatch, caplog
):
    logger = logging.getLogger("test.file_permissions.fchmod")
    target = tmp_path / "fd.dat"
    target.write_bytes(b"payload")

    real_fchmod = os.fchmod
    fail_fchmod = True

    def fake_fchmod(fd: int, mode: int):
        if fail_fchmod:
            raise OSError(errno.EPERM, "Operation not permitted")
        return real_fchmod(fd, mode)

    monkeypatch.setattr(os, "fchmod", fake_fchmod)
    caplog.set_level(logging.WARNING, logger=logger.name)

    with target.open("r+b") as handle:
        fd = handle.fileno()
        file_permissions.fchmod_private_fd(fd, label="temp file", logger=logger)
        file_permissions.fchmod_private_fd(fd, label="temp file", logger=logger)
        assert len(caplog.records) == 1
        assert "Could not restrict permissions on temp file:" in caplog.records[0].getMessage()

        fail_fchmod = False
        file_permissions.fchmod_private_fd(fd, label="temp file", logger=logger)
        fail_fchmod = True
        file_permissions.fchmod_private_fd(fd, label="temp file", logger=logger)
        assert len(caplog.records) == 2


def test_secret_migration_refreshes_lru_on_cache_hit(tmp_path: Path, monkeypatch, caplog):
    backup_path = tmp_path / "20260101T000000Z.sqlite3"
    backup_path.write_bytes(b"sqlite")
    sidecar = backup_path.with_name("20260101T000000Z.secret.key")
    sidecar.write_bytes(Fernet.generate_key())
    sidecar_stat = os.lstat(sidecar)
    sidecar_id = (sidecar_stat.st_dev, sidecar_stat.st_ino)

    # Pre-populate cache with sidecar_id as oldest, then fill remaining slots.
    assert file_permissions.record_chmod_warning_inode(sidecar_id) is True
    for idx in range(file_permissions.MAX_CHMOD_WARNED_INODES - 1):
        assert file_permissions.record_chmod_warning_inode((999_999, idx)) is True

    real_chmod = Path.chmod

    def fake_chmod(self: Path, mode: int, *, follow_symlinks: bool = True):
        if self == sidecar:
            raise PermissionError(errno.EPERM, "Operation not permitted")
        return real_chmod(self, mode, follow_symlinks=follow_symlinks)

    monkeypatch.setattr(Path, "chmod", fake_chmod)
    caplog.set_level(logging.WARNING)

    # Cache hit via secret_migration must call move_to_end so sidecar_id survives eviction.
    resolved = secret_migration.resolve_snapshot_key_sidecar(backup_path)
    assert resolved == sidecar
    assert not any(
        "Could not restrict permissions on snapshot key file" in rec.getMessage()
        for rec in caplog.records
    )

    # Evict one entry; (999_999, 0) should be evicted, while sidecar_id remains cached.
    assert file_permissions.record_chmod_warning_inode((999_999, 999_999)) is True
    assert sidecar_id in file_permissions._CHMOD_WARNED_INODES
    assert (999_999, 0) not in file_permissions._CHMOD_WARNED_INODES


def test_warning_deduplication_shared_across_all_four_callers(
    tmp_path: Path, monkeypatch, caplog
):
    shared_file = tmp_path / "shared.sqlite3"
    shared_file.write_bytes(b"sqlite")
    key_sidecar = tmp_path / "shared.secret.key"
    key_sidecar.write_bytes(Fernet.generate_key())

    monkeypatch.setattr(settings, "db", str(shared_file))

    real_chmod = Path.chmod

    def fake_chmod(self: Path, mode: int, *, follow_symlinks: bool = True):
        if self.parent == tmp_path:
            raise PermissionError(errno.EPERM, "Operation not permitted")
        return real_chmod(self, mode, follow_symlinks=follow_symlinks)

    def fake_fchmod(fd: int, mode: int):
        raise PermissionError(errno.EPERM, "Operation not permitted")

    monkeypatch.setattr(Path, "chmod", fake_chmod)
    monkeypatch.setattr(os, "fchmod", fake_fchmod)
    caplog.set_level(logging.WARNING)

    # 1. backups warns on shared_file
    backups._chmod_private_file(shared_file)
    # 2. database sees the exact same inode -> suppressed by shared cache
    db_module._restrict_database_files()
    assert len([r for r in caplog.records if "Could not restrict permissions" in r.getMessage()]) == 1

    # 3. snapshot_manifests writes manifest -> warns once despite both fchmod and chmod failing
    snapshot_manifests.write_snapshot_manifest(
        shared_file,
        trigger="manual",
        created_at="2026-01-01T00:00:00Z",
        counts={"reads_count": 1, "shortlist_count": 0, "sources_count": 0},
    )
    manifest_warnings = [
        r for r in caplog.records if "Could not restrict permissions on snapshot manifest" in r.getMessage()
    ]
    assert len(manifest_warnings) == 1

    # 4. secret_migration warns once on key_sidecar and deduplicates repeat calls
    secret_migration.resolve_snapshot_key_sidecar(shared_file)
    secret_migration.resolve_snapshot_key_sidecar(shared_file)
    key_warnings = [
        r for r in caplog.records if "Could not restrict permissions on snapshot key file" in r.getMessage()
    ]
    assert len(key_warnings) == 1


def test_restrict_database_files_skips_vanishing_sidecar_but_raises_on_vanishing_primary(
    tmp_path: Path, monkeypatch
):
    db_path = tmp_path / "profile.db"
    wal_path = Path(f"{db_path}-wal")
    db_path.write_bytes(b"db")
    wal_path.write_bytes(b"wal")
    monkeypatch.setattr(settings, "db", str(db_path))

    real_chmod = Path.chmod

    # Sidecar vanishes between chmod(EPERM) and post_stat -> skipped without error.
    def vanish_wal_on_chmod(self: Path, mode: int, *, follow_symlinks: bool = True):
        if self == wal_path:
            wal_path.unlink()
            raise PermissionError(errno.EPERM, "Operation not permitted")
        return real_chmod(self, mode, follow_symlinks=follow_symlinks)

    monkeypatch.setattr(Path, "chmod", vanish_wal_on_chmod)
    db_module._restrict_database_files()
    assert not wal_path.exists()

    # Primary DB vanishes between chmod(EPERM) and post_stat -> must raise FileNotFoundError.
    def vanish_primary_on_chmod(self: Path, mode: int, *, follow_symlinks: bool = True):
        if self == db_path:
            db_path.unlink()
            raise PermissionError(errno.EPERM, "Operation not permitted")
        return real_chmod(self, mode, follow_symlinks=follow_symlinks)

    monkeypatch.setattr(Path, "chmod", vanish_primary_on_chmod)
    with pytest.raises(FileNotFoundError):
        db_module._restrict_database_files()


@pytest.mark.parametrize("private_mode", [0o600, 0o400])
@pytest.mark.parametrize(
    "err_code",
    [errno.EPERM, getattr(errno, "EOPNOTSUPP", errno.ENOTSUP)],
)
def test_chmod_private_file_require_private_mode_allows_already_private_file(
    tmp_path: Path, monkeypatch, caplog, private_mode: int, err_code: int
):
    logger = logging.getLogger("test.file_permissions.private_ok")
    target = tmp_path / "already-private.dat"
    target.write_bytes(b"secret")
    target.chmod(private_mode)

    real_chmod = Path.chmod

    def deny_chmod(self: Path, mode: int, *, follow_symlinks: bool = True):
        if self == target:
            raise OSError(err_code, "chmod blocked on restricted mount")
        return real_chmod(self, mode, follow_symlinks=follow_symlinks)

    monkeypatch.setattr(Path, "chmod", deny_chmod)
    caplog.set_level(logging.WARNING, logger=logger.name)

    file_permissions.chmod_private_file(
        target,
        label="private test file",
        logger=logger,
        require_private_mode=True,
    )
    assert len(caplog.records) == 1


@pytest.mark.parametrize("unsafe_mode", [0o640, 0o644, 0o604, 0o660, 0o601])
@pytest.mark.parametrize(
    "err_code",
    [errno.EPERM, getattr(errno, "EOPNOTSUPP", errno.ENOTSUP)],
)
def test_chmod_private_file_require_private_mode_rejects_group_or_other_access(
    tmp_path: Path, monkeypatch, caplog, unsafe_mode: int, err_code: int
):
    logger = logging.getLogger("test.file_permissions.private_reject")
    target = tmp_path / "too-broad.dat"
    target.write_bytes(b"secret")
    target.chmod(unsafe_mode)

    real_chmod = Path.chmod

    def deny_chmod(self: Path, mode: int, *, follow_symlinks: bool = True):
        if self == target:
            raise OSError(err_code, "chmod blocked on restricted mount")
        return real_chmod(self, mode, follow_symlinks=follow_symlinks)

    monkeypatch.setattr(Path, "chmod", deny_chmod)
    caplog.set_level(logging.WARNING, logger=logger.name)

    with pytest.raises(PermissionError, match="must not grant group or other access"):
        file_permissions.chmod_private_file(
            target,
            label="private test file",
            logger=logger,
            require_private_mode=True,
            unsafe_mode_error_message="File permissions must not grant group or other access",
        )
    assert not caplog.records
    assert len(file_permissions._CHMOD_WARNED_INODES) == 0


def test_fchmod_private_fd_require_private_mode_allows_private_and_rejects_broad(
    tmp_path: Path, monkeypatch, caplog
):
    logger = logging.getLogger("test.file_permissions.fchmod_private")
    private_file = tmp_path / "private-fd.dat"
    private_file.write_bytes(b"secret")
    private_file.chmod(0o600)

    broad_file = tmp_path / "broad-fd.dat"
    broad_file.write_bytes(b"secret")
    broad_file.chmod(0o640)

    monkeypatch.setattr(
        os,
        "fchmod",
        lambda fd, mode: (_ for _ in ()).throw(
            OSError(errno.EPERM, "Operation not permitted")
        ),
    )
    caplog.set_level(logging.WARNING, logger=logger.name)

    with private_file.open("r+b") as handle:
        file_permissions.fchmod_private_fd(
            handle.fileno(),
            label="private temp file",
            logger=logger,
            require_private_mode=True,
            unsafe_mode_error_message="Temp file permissions must not grant group or other access",
        )
    assert len(caplog.records) == 1

    with broad_file.open("r+b") as handle:
        with pytest.raises(PermissionError, match="must not grant group or other access"):
            file_permissions.fchmod_private_fd(
                handle.fileno(),
                label="broad temp file",
                logger=logger,
                require_private_mode=True,
                unsafe_mode_error_message="Temp file permissions must not grant group or other access",
            )
    assert len(caplog.records) == 1


def _open_fd_count() -> int | None:
    fd_dir = Path("/proc/self/fd")
    if not fd_dir.is_dir():
        return None
    return len(os.listdir(fd_dir))


def _assert_fd_closed(fd: int) -> None:
    with pytest.raises(OSError) as exc_info:
        os.fstat(fd)
    assert exc_info.value.errno == errno.EBADF


@pytest.mark.parametrize(
    "err_code",
    [errno.EPERM, getattr(errno, "EOPNOTSUPP", errno.ENOTSUP)],
)
def test_read_or_create_private_key_file_tolerates_host_mount_chmod_when_private(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, err_code: int
):
    key_path = tmp_path / "secret.key"
    real_chmod = Path.chmod

    def deny_fchmod(fd: int, mode: int) -> None:
        raise OSError(err_code, "fchmod blocked on restricted mount")

    def deny_chmod(self: Path, mode: int, *, follow_symlinks: bool = True) -> None:
        if self.parent == tmp_path:
            raise OSError(err_code, "chmod blocked on restricted mount")
        real_chmod(self, mode, follow_symlinks=follow_symlinks)

    monkeypatch.setattr(os, "fchmod", deny_fchmod)
    monkeypatch.setattr(Path, "chmod", deny_chmod)

    before_fds = _open_fd_count()
    created = registry_keys.read_or_create_private_key_file(key_path)
    assert _open_fd_count() == before_fds

    Fernet(created)
    assert key_path.read_bytes().strip() == created
    assert stat.S_IMODE(key_path.stat().st_mode) == 0o600
    assert [p.name for p in tmp_path.iterdir()] == ["secret.key"]


@pytest.mark.parametrize(
    "err_code",
    [errno.EPERM, getattr(errno, "EOPNOTSUPP", errno.ENOTSUP)],
)
def test_read_or_create_private_key_file_rejects_permissive_temp_mode_without_leaking_fd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, err_code: int
):
    key_path = tmp_path / "secret.key"
    real_mkstemp = tempfile.mkstemp
    real_fchmod = os.fchmod
    captured_fds: list[int] = []

    def permissive_mkstemp(*args, **kwargs):
        fd, name = real_mkstemp(*args, **kwargs)
        real_fchmod(fd, 0o644)
        captured_fds.append(fd)
        return fd, name

    def deny_fchmod(fd: int, mode: int) -> None:
        raise OSError(err_code, "fchmod blocked on restricted mount")

    monkeypatch.setattr(tempfile, "mkstemp", permissive_mkstemp)
    monkeypatch.setattr(os, "fchmod", deny_fchmod)

    before_fds = _open_fd_count()
    with pytest.raises(PermissionError, match="insecure permissions"):
        registry_keys.read_or_create_private_key_file(key_path)
    assert _open_fd_count() == before_fds

    assert len(captured_fds) == 1
    _assert_fd_closed(captured_fds[0])
    assert not key_path.exists()
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "err_code",
    [errno.EPERM, getattr(errno, "EOPNOTSUPP", errno.ENOTSUP)],
)
def test_ensure_auth_registry_key_file_create_and_repair_tolerates_host_mount_chmod(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, err_code: int
):
    db_path = tmp_path / "afterword.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    registry_keys.clear_auth_registry_key_cache()
    key_path = registry_keys.auth_registry_key_path()
    real_chmod = Path.chmod

    def deny_fchmod(fd: int, mode: int) -> None:
        raise OSError(err_code, "fchmod blocked on restricted mount")

    def deny_chmod(self: Path, mode: int, *, follow_symlinks: bool = True) -> None:
        if self.parent == tmp_path:
            raise OSError(err_code, "chmod blocked on restricted mount")
        real_chmod(self, mode, follow_symlinks=follow_symlinks)

    monkeypatch.setattr(os, "fchmod", deny_fchmod)
    monkeypatch.setattr(Path, "chmod", deny_chmod)

    before_fds = _open_fd_count()
    created = registry_keys.ensure_auth_registry_key_file(key_path)
    assert _open_fd_count() == before_fds
    Fernet(created)
    assert key_path.read_bytes().strip() == created
    assert stat.S_IMODE(key_path.stat().st_mode) == 0o600

    # Repairing a damaged 0-byte key file takes the replace_existing=True + chmod_private_file path.
    key_path.write_bytes(b"")
    repaired = registry_keys.ensure_auth_registry_key_file(key_path)
    assert _open_fd_count() == before_fds
    Fernet(repaired)
    assert key_path.read_bytes().strip() == repaired
    assert stat.S_IMODE(key_path.stat().st_mode) == 0o600
    assert [p.name for p in tmp_path.iterdir()] == [key_path.name]


def test_ensure_auth_registry_key_file_repair_rejects_permissive_mode_and_untolerated_errno(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    db_path = tmp_path / "afterword.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    registry_keys.clear_auth_registry_key_cache()
    key_path = registry_keys.auth_registry_key_path()

    # Case 1: post-replace chmod fails with EOPNOTSUPP while file has permissive mode 0o640.
    key_path.write_bytes(b"")
    key_path.chmod(0o600)
    real_chmod = Path.chmod
    eopnotsupp = getattr(errno, "EOPNOTSUPP", errno.ENOTSUP)

    def permissive_and_deny_chmod(
        self: Path, mode: int, *, follow_symlinks: bool = True
    ) -> None:
        if self == key_path:
            real_chmod(self, 0o640, follow_symlinks=follow_symlinks)
            raise OSError(eopnotsupp, "chmod blocked on restricted mount")
        real_chmod(self, mode, follow_symlinks=follow_symlinks)

    with monkeypatch.context() as ctx:
        ctx.setattr(Path, "chmod", permissive_and_deny_chmod)
        before_fds = _open_fd_count()
        with pytest.raises(PermissionError, match="insecure permissions"):
            registry_keys.ensure_auth_registry_key_file(key_path)
        assert _open_fd_count() == before_fds

    # Case 2: untolerated EIO on fchmod re-raises without leaking the temp FD.
    key_path.write_bytes(b"")
    real_mkstemp = tempfile.mkstemp
    captured_fds: list[int] = []

    def tracking_mkstemp(*args, **kwargs):
        fd, name = real_mkstemp(*args, **kwargs)
        captured_fds.append(fd)
        return fd, name

    with monkeypatch.context() as ctx:
        ctx.setattr(tempfile, "mkstemp", tracking_mkstemp)
        ctx.setattr(
            os,
            "fchmod",
            lambda fd, mode: (_ for _ in ()).throw(OSError(errno.EIO, "I/O error")),
        )
        before_fds = _open_fd_count()
        with pytest.raises(OSError) as exc_info:
            registry_keys.ensure_auth_registry_key_file(key_path)
        assert exc_info.value.errno == errno.EIO
        assert _open_fd_count() == before_fds

    assert len(captured_fds) == 1
    _assert_fd_closed(captured_fds[0])
    assert [p.name for p in tmp_path.iterdir()] == [key_path.name]


@pytest.mark.parametrize(
    "err_code",
    [errno.EPERM, getattr(errno, "EOPNOTSUPP", errno.ENOTSUP)],
)
def test_write_private_key_atomic_o_excl_fallback_private_mode_succeeds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, err_code: int
):
    key_path = tmp_path / "secret.key"
    key_bytes = Fernet.generate_key()

    def deny_link(src, dst) -> None:
        raise OSError(errno.EPERM, "hard link not supported")

    def deny_fchmod(fd: int, mode: int) -> None:
        raise OSError(err_code, "fchmod blocked on restricted mount")

    monkeypatch.setattr(os, "link", deny_link)
    monkeypatch.setattr(os, "fchmod", deny_fchmod)

    before_fds = _open_fd_count()
    registry_keys.write_private_key_atomic(
        key_path, key_bytes, replace_existing=False
    )
    assert _open_fd_count() == before_fds

    assert key_path.read_bytes() == key_bytes
    assert stat.S_IMODE(key_path.stat().st_mode) == 0o600
    assert [p.name for p in tmp_path.iterdir()] == ["secret.key"]


@pytest.mark.parametrize(
    ("err_code", "file_mode", "expected_exc"),
    [
        (errno.EPERM, 0o644, PermissionError),
        (getattr(errno, "EOPNOTSUPP", errno.ENOTSUP), 0o640, PermissionError),
        (errno.EIO, 0o600, OSError),
    ],
)
def test_write_private_key_atomic_o_excl_fallback_cleans_up_fd_and_empty_file_on_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    err_code: int,
    file_mode: int,
    expected_exc: type[Exception],
):
    key_path = tmp_path / "secret.key"
    key_bytes = Fernet.generate_key()
    real_open = os.open
    real_fchmod = os.fchmod
    captured_excl_fds: list[int] = []

    def deny_link(src, dst) -> None:
        raise OSError(errno.EPERM, "hard link not supported")

    def tracking_open(path, flags, *args, **kwargs):
        fd = real_open(path, flags, *args, **kwargs)
        if Path(path) == key_path and (flags & os.O_EXCL):
            real_fchmod(fd, file_mode)
            captured_excl_fds.append(fd)
        return fd

    def selective_fchmod(fd: int, mode: int) -> None:
        if fd in captured_excl_fds:
            raise OSError(err_code, "fchmod failed in O_EXCL fallback")
        real_fchmod(fd, mode)

    monkeypatch.setattr(os, "link", deny_link)
    monkeypatch.setattr(os, "open", tracking_open)
    monkeypatch.setattr(os, "fchmod", selective_fchmod)

    before_fds = _open_fd_count()
    with pytest.raises(expected_exc) as exc_info:
        registry_keys.write_private_key_atomic(
            key_path, key_bytes, replace_existing=False
        )
    assert _open_fd_count() == before_fds

    if expected_exc is OSError:
        assert isinstance(exc_info.value, OSError)
        assert exc_info.value.errno == err_code
    assert len(captured_excl_fds) == 1
    _assert_fd_closed(captured_excl_fds[0])
    assert not key_path.exists()
    assert list(tmp_path.iterdir()) == []


def test_write_private_key_atomic_o_excl_fallback_preserves_existing_file_on_file_exists(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    key_path = tmp_path / "secret.key"
    existing_key = Fernet.generate_key()
    key_path.write_bytes(existing_key)
    key_path.chmod(0o600)

    def deny_link(src, dst) -> None:
        raise OSError(errno.EPERM, "hard link not supported")

    monkeypatch.setattr(os, "link", deny_link)

    before_fds = _open_fd_count()
    registry_keys.write_private_key_atomic(
        key_path, Fernet.generate_key(), replace_existing=False
    )
    assert _open_fd_count() == before_fds

    assert key_path.is_file()
    assert key_path.read_bytes() == existing_key
    assert [p.name for p in tmp_path.iterdir()] == ["secret.key"]


@pytest.mark.parametrize(
    "err_code",
    [errno.EPERM, getattr(errno, "EOPNOTSUPP", errno.ENOTSUP)],
)
def test_auth_initialize_and_connect_first_boot_tolerates_restricted_mount_chmod(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog, err_code: int
):
    db_path = tmp_path / "first-boot" / "afterword.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    registry = profiles.auth_path()
    real_chmod = Path.chmod

    def deny_chmod(self: Path, mode: int, *, follow_symlinks: bool = True) -> None:
        if self == registry:
            raise OSError(err_code, "chmod blocked on restricted mount")
        real_chmod(self, mode, follow_symlinks=follow_symlinks)

    monkeypatch.setattr(Path, "chmod", deny_chmod)
    caplog.set_level(logging.WARNING, logger="afterword_engine.profiles")

    profiles.initialize_auth()
    with profiles.auth_connect() as con:
        assert con.execute("SELECT 1").fetchone()[0] == 1

    assert registry.is_file()
    assert stat.S_IMODE(registry.stat().st_mode) == 0o600
    warnings = [
        record.message
        for record in caplog.records
        if "Could not restrict permissions on auth registry" in record.message
    ]
    assert len(warnings) == 1


@pytest.mark.parametrize(
    "err_code",
    [errno.EPERM, getattr(errno, "EOPNOTSUPP", errno.ENOTSUP)],
)
def test_auth_connect_first_boot_rejects_and_unlinks_permissive_new_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog, err_code: int
):
    db_path = tmp_path / "permissive-new" / "afterword.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    registry = profiles.auth_path()
    real_chmod = Path.chmod

    def permissive_and_deny_chmod(
        self: Path, mode: int, *, follow_symlinks: bool = True
    ) -> None:
        if self == registry:
            real_chmod(self, 0o644, follow_symlinks=follow_symlinks)
            raise OSError(err_code, "chmod blocked on restricted mount")
        real_chmod(self, mode, follow_symlinks=follow_symlinks)

    monkeypatch.setattr(Path, "chmod", permissive_and_deny_chmod)
    caplog.set_level(logging.WARNING, logger="afterword_engine.profiles")

    with pytest.raises(PermissionError, match="must not grant group or other access"):
        profiles.auth_connect()

    assert not registry.exists()
    assert not caplog.records


def test_auth_connect_propagates_untolerated_eio_and_unlinks_only_new_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    real_chmod = Path.chmod

    # First boot: untolerated EIO propagates and unlinks the newly created registry file.
    new_db = tmp_path / "eio-new" / "afterword.db"
    monkeypatch.setattr(settings, "db", str(new_db))
    new_registry = profiles.auth_path()

    def raise_eio_new(self: Path, mode: int, *, follow_symlinks: bool = True) -> None:
        if self == new_registry:
            raise OSError(errno.EIO, "I/O error")
        real_chmod(self, mode, follow_symlinks=follow_symlinks)

    with monkeypatch.context() as ctx:
        ctx.setattr(Path, "chmod", raise_eio_new)
        with pytest.raises(OSError) as exc_info:
            profiles.auth_connect()
        assert exc_info.value.errno == errno.EIO
    assert not new_registry.exists()

    # Existing registry: untolerated EIO propagates without deleting the existing file.
    existing_db = tmp_path / "eio-existing" / "afterword.db"
    monkeypatch.setattr(settings, "db", str(existing_db))
    profiles.initialize_auth()
    existing_registry = profiles.auth_path()

    def raise_eio_existing(self: Path, mode: int, *, follow_symlinks: bool = True) -> None:
        if self == existing_registry:
            raise OSError(errno.EIO, "I/O error")
        real_chmod(self, mode, follow_symlinks=follow_symlinks)

    with monkeypatch.context() as ctx:
        ctx.setattr(Path, "chmod", raise_eio_existing)
        with pytest.raises(OSError) as exc_info:
            profiles.auth_connect()
        assert exc_info.value.errno == errno.EIO
    assert existing_registry.is_file()


@pytest.mark.parametrize(
    "err_code",
    [errno.EPERM, getattr(errno, "EOPNOTSUPP", errno.ENOTSUP)],
)
def test_auth_connect_rejects_existing_permissive_registry_fail_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog, err_code: int
):
    db_path = tmp_path / "permissive-existing" / "afterword.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    profiles.initialize_auth()
    registry = profiles.auth_path()
    registry.chmod(0o640)
    real_chmod = Path.chmod

    def deny_chmod(self: Path, mode: int, *, follow_symlinks: bool = True) -> None:
        if self == registry:
            raise OSError(err_code, "chmod blocked on restricted mount")
        real_chmod(self, mode, follow_symlinks=follow_symlinks)

    monkeypatch.setattr(Path, "chmod", deny_chmod)
    caplog.set_level(logging.WARNING, logger="afterword_engine.profiles")

    with pytest.raises(PermissionError, match="must not grant group or other access"):
        profiles.auth_connect()

    assert registry.is_file()
    assert not caplog.records


def test_auth_connect_rejects_symlink_and_dangling_symlink_without_creating_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    # Symlink to an existing regular file is rejected.
    db_existing = tmp_path / "symlink-existing" / "afterword.db"
    monkeypatch.setattr(settings, "db", str(db_existing))
    registry = profiles.auth_path()
    registry.parent.mkdir(parents=True, exist_ok=True)
    real_target = tmp_path / "real-auth.sqlite3"
    real_target.write_bytes(b"")
    real_target.chmod(0o600)
    registry.symlink_to(real_target)

    with pytest.raises(PermissionError, match="Auth registry file cannot be a symlink"):
        profiles.auth_connect()

    # Dangling symlink is rejected before sqlite3.connect can create its target file.
    db_dangling = tmp_path / "symlink-dangling" / "afterword.db"
    monkeypatch.setattr(settings, "db", str(db_dangling))
    dangling_registry = profiles.auth_path()
    dangling_registry.parent.mkdir(parents=True, exist_ok=True)
    missing_target = tmp_path / "should-not-be-created.sqlite3"
    dangling_registry.symlink_to(missing_target)

    with pytest.raises(PermissionError, match="Auth registry file cannot be a symlink"):
        profiles.auth_connect()
    assert not missing_target.exists()


def test_auth_connect_rejects_non_regular_existing_registry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    db_path = tmp_path / "non-regular" / "afterword.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    registry = profiles.auth_path()
    registry.mkdir(parents=True, exist_ok=True)

    with pytest.raises(PermissionError, match="Auth registry path must be a regular file"):
        profiles.auth_connect()

