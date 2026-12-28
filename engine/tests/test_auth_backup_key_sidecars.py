"""Regression tests for identity-registry key sidecars and install-key resealing on restore."""

from __future__ import annotations

import os
from pathlib import Path
import sqlite3
import stat
import uuid

from cryptography.fernet import Fernet
import pytest

from afterword_engine import auth_admin, backups, google_books_access, profiles
from afterword_engine.config import settings
from afterword_engine.database import initialize
from afterword_engine.registry_keys import (
    auth_registry_key_path,
    clear_auth_registry_key_cache,
)
from afterword_engine.secrets import auth_registry_key
from afterword_engine.tenancy import profile_scope


def _configure_isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "db", str(tmp_path / "data" / "afterword.db"))
    monkeypatch.setattr(settings, "backup_dir", str(tmp_path / "backups"))
    monkeypatch.setattr(settings, "secret_key", "")
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)
    clear_auth_registry_key_cache()


def _bootstrap_admin_and_legacy() -> dict:
    profiles.initialize_auth()
    auth_registry_key()
    admin = profiles.create_first_admin("owner", f"cred-{uuid.uuid4().hex}")
    with profile_scope("legacy"):
        initialize(seed_demo=False)
    return admin


def test_create_auth_backup_writes_private_sidecar_only_when_secret_key_unset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_isolated_env(tmp_path, monkeypatch)
    _bootstrap_admin_and_legacy()

    generated_snap = backups.create_auth_backup()
    auth_dir = backups.auth_backup_directory()
    sidecar = auth_dir / f"{generated_snap['id']}.secret.key"
    assert (auth_dir / f"{generated_snap['id']}.sqlite3").is_file()
    assert sidecar.is_file()
    assert stat.S_IMODE(sidecar.stat().st_mode) == 0o600
    assert sidecar.read_bytes().strip() == auth_registry_key()

    configured_key = Fernet.generate_key().decode("ascii")
    monkeypatch.setenv("AFTERWORD_SECRET_KEY", configured_key)
    monkeypatch.setattr(settings, "secret_key", configured_key)
    clear_auth_registry_key_cache()

    configured_snap = backups.create_auth_backup()
    assert (auth_dir / f"{configured_snap['id']}.sqlite3").is_file()
    assert not (auth_dir / f"{configured_snap['id']}.secret.key").exists()


def test_create_auth_backup_cleans_up_sidecar_when_creation_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_isolated_env(tmp_path, monkeypatch)
    _bootstrap_admin_and_legacy()

    real_replace = backups.os.replace

    def fail_sqlite_replace(src, dst):
        if str(dst).endswith(".sqlite3"):
            raise OSError("simulated replace failure")
        return real_replace(src, dst)

    monkeypatch.setattr(backups.os, "replace", fail_sqlite_replace)

    with pytest.raises(OSError, match="simulated replace failure"):
        backups.create_auth_backup()

    auth_dir = backups.auth_backup_directory()
    assert list(auth_dir.glob("bookward-auth-*.sqlite3")) == []
    assert list(auth_dir.glob("bookward-auth-*.secret.key")) == []


def test_auth_backup_pruning_and_listing_handle_sidecars_and_orphans(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _configure_isolated_env(tmp_path, monkeypatch)
    _bootstrap_admin_and_legacy()
    monkeypatch.setattr(settings, "backup_retention_count", 2)

    auth_dir = backups.auth_backup_directory()
    auth_dir.mkdir(parents=True, exist_ok=True, mode=0o700)

    orphan_sidecar = auth_dir / "bookward-auth-20250101T000000Z-deadbeef.secret.key"
    orphan_sidecar.write_bytes(Fernet.generate_key())
    non_sqlite = auth_dir / "bookward-auth-20250102T000000Z-cafebabe.bak"
    non_sqlite.write_text("not a sqlite snapshot", encoding="utf-8")
    symlink_target = tmp_path / "external.key"
    symlink_target.write_bytes(Fernet.generate_key())
    symlink_sidecar = auth_dir / "bookward-auth-20250103T000000Z-feedface.secret.key"
    symlink_sidecar.symlink_to(symlink_target)

    snap1 = backups.create_auth_backup(prune=False)
    snap2 = backups.create_auth_backup(prune=False)
    snap3 = backups.create_auth_backup(prune=False)

    # Ensure snap1 is oldest by mtime before a pruning pass.
    base_ns = 1_700_000_000_000_000_000
    for idx, snap in enumerate((snap1, snap2, snap3), start=1):
        snap_file = auth_dir / f"{snap['id']}.sqlite3"
        os.utime(snap_file, ns=(base_ns + idx * 1_000_000_000, base_ns + idx * 1_000_000_000))

    snap4 = backups.create_auth_backup(prune=True)
    retained_ids = {snap3["id"], snap4["id"]}

    for expired_id in (snap1["id"], snap2["id"]):
        assert not (auth_dir / f"{expired_id}.sqlite3").exists()
        assert not (auth_dir / f"{expired_id}.secret.key").exists()
    for kept_id in retained_ids:
        assert (auth_dir / f"{kept_id}.sqlite3").is_file()
        assert (auth_dir / f"{kept_id}.secret.key").is_file()

    assert not orphan_sidecar.exists()
    # Symlinked files are never followed or deleted by orphan pruning.
    assert symlink_sidecar.is_symlink()
    assert symlink_target.is_file()

    status = backups.identity_backup_status()
    assert {item["id"] for item in status["backups"]} == retained_ids

    auth_admin.main(["list"])
    listed_lines = [line for line in capsys.readouterr().out.splitlines() if line.strip()]
    listed_ids = {line.split("\t", 1)[0] for line in listed_lines}
    assert listed_ids == retained_ids


def test_fresh_volume_restore_reseals_install_key_when_registry_key_lost(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_isolated_env(tmp_path, monkeypatch)
    _bootstrap_admin_and_legacy()

    install_api_key = f"gb-install-{uuid.uuid4().hex[:12]}"
    google_books_access.save_install_key(install_api_key)
    assert google_books_access.read_install_key() == (install_api_key, False)

    snapshot = backups.create_auth_backup()

    # Simulate fresh volume: delete auth_registry.secret.key and auth.sqlite3.
    registry_key_file = auth_registry_key_path()
    original_key_bytes = registry_key_file.read_bytes().strip()
    registry_key_file.unlink()
    profiles.auth_path().unlink()
    clear_auth_registry_key_cache()

    result = backups.restore_auth_backup(snapshot["id"])
    assert result == {
        "restored": True,
        "sessions_revoked": True,
        "api_tokens_revoked": True,
        "feed_tokens_revoked": True,
        "setup_links_revoked": True,
    }
    assert registry_key_file.is_file()
    assert registry_key_file.read_bytes().strip() != original_key_bytes
    assert google_books_access.read_install_key() == (install_api_key, False)
    with profile_scope("legacy"):
        assert google_books_access.effective_api_key() == (install_api_key, "install")


def test_restore_leaves_existing_live_registry_key_untouched_while_resealing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_isolated_env(tmp_path, monkeypatch)
    _bootstrap_admin_and_legacy()

    install_api_key = f"gb-existing-{uuid.uuid4().hex[:12]}"
    google_books_access.save_install_key(install_api_key)
    snapshot = backups.create_auth_backup()

    # Replace live auth_registry.secret.key with a newly generated key (simulating
    # a fresh volume that already initialized a new key before restore).
    registry_key_file = auth_registry_key_path()
    new_live_key = Fernet.generate_key()
    registry_key_file.write_bytes(new_live_key)
    registry_key_file.chmod(0o600)
    clear_auth_registry_key_cache()
    before_stat = registry_key_file.stat()

    result = backups.restore_auth_backup(snapshot["id"])
    assert result["restored"] is True
    assert "warnings" not in result

    after_stat = registry_key_file.stat()
    assert after_stat.st_ino == before_stat.st_ino
    assert registry_key_file.read_bytes().strip() == new_live_key
    assert google_books_access.read_install_key() == (install_api_key, False)
    with profile_scope("legacy"):
        assert google_books_access.effective_api_key() == (install_api_key, "install")


def test_cross_mode_restore_reseals_under_configured_key_without_touching_disk_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_isolated_env(tmp_path, monkeypatch)
    _bootstrap_admin_and_legacy()

    install_api_key = f"gb-cross-{uuid.uuid4().hex[:12]}"
    google_books_access.save_install_key(install_api_key)
    snapshot = backups.create_auth_backup()

    # Move to a configured-key host with no auth_registry.secret.key on disk.
    registry_key_file = auth_registry_key_path()
    registry_key_file.unlink()
    configured_key = Fernet.generate_key().decode("ascii")
    monkeypatch.setenv("AFTERWORD_SECRET_KEY", configured_key)
    monkeypatch.setattr(settings, "secret_key", configured_key)
    clear_auth_registry_key_cache()

    result = backups.restore_auth_backup(snapshot["id"])
    assert result["restored"] is True
    assert "warnings" not in result
    assert not registry_key_file.exists()
    assert google_books_access.read_install_key() == (install_api_key, False)
    with profile_scope("legacy"):
        assert google_books_access.effective_api_key() == (install_api_key, "install")

    # Verify stored ciphertext in auth.sqlite3 is directly decryptable by AFTERWORD_SECRET_KEY.
    with sqlite3.connect(profiles.auth_path()) as con:
        sealed = con.execute(
            "SELECT value FROM auth_meta WHERE key=?",
            (google_books_access.INSTALL_KEY_META,),
        ).fetchone()[0]
    assert Fernet(configured_key.encode("ascii")).decrypt(sealed.encode("utf-8")).decode("utf-8") == install_api_key


def test_restore_rejects_symlink_invalid_and_unreadable_sidecar_before_staging(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_isolated_env(tmp_path, monkeypatch)
    _bootstrap_admin_and_legacy()
    snapshot = backups.create_auth_backup()
    later = profiles.create_account("later-reader", f"cred-{uuid.uuid4().hex}")

    sidecar = backups.auth_backup_directory() / f"{snapshot['id']}.secret.key"

    # 1. Symlinked sidecar rejected.
    target = tmp_path / "linked-key.key"
    target.write_bytes(Fernet.generate_key())
    sidecar.unlink()
    sidecar.symlink_to(target)
    with pytest.raises(backups.BackupError):
        backups.restore_auth_backup(snapshot["id"])
    assert profiles.account_by_id(later["id"]) is not None

    # 2. Invalid Fernet key rejected.
    sidecar.unlink()
    sidecar.write_text("not-a-valid-fernet-key", encoding="utf-8")
    with pytest.raises(backups.BackupError):
        backups.restore_auth_backup(snapshot["id"])
    assert profiles.account_by_id(later["id"]) is not None

    # 3. Directory at sidecar path rejected.
    sidecar.unlink()
    sidecar.mkdir()
    with pytest.raises(backups.BackupError):
        backups.restore_auth_backup(snapshot["id"])
    assert profiles.account_by_id(later["id"]) is not None
    sidecar.rmdir()

    # 4. Unreadable sidecar rejected (skip only if running as root where 0o000 is readable).
    if os.geteuid() != 0:
        sidecar.write_bytes(Fernet.generate_key())
        sidecar.chmod(0o000)
        try:
            with pytest.raises(backups.BackupError):
                backups.restore_auth_backup(snapshot["id"])
            assert profiles.account_by_id(later["id"]) is not None
        finally:
            sidecar.chmod(0o600)


def test_legacy_snapshot_without_sidecar_warns_clearly_on_unreadable_install_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _configure_isolated_env(tmp_path, monkeypatch)
    admin = _bootstrap_admin_and_legacy()

    install_api_key = f"gb-legacy-{uuid.uuid4().hex[:12]}"
    google_books_access.save_install_key(install_api_key)
    snapshot = backups.create_auth_backup()

    # Simulate a pre-fix snapshot without a .secret.key sidecar on a fresh volume.
    sidecar = backups.auth_backup_directory() / f"{snapshot['id']}.secret.key"
    sidecar.unlink()
    registry_key_file = auth_registry_key_path()
    old_key_text = registry_key_file.read_text(encoding="utf-8").strip()
    registry_key_file.unlink()
    clear_auth_registry_key_cache()

    result = backups.restore_auth_backup(snapshot["id"])
    assert result["restored"] is True
    assert result.get("google_books_api_key_unreadable") is True
    warnings = result.get("warnings") or []
    assert warnings and any("Google Books" in msg for msg in warnings)
    assert install_api_key not in str(result)
    assert old_key_text not in str(result)
    assert profiles.account_by_id(admin["id"]) is not None
    assert google_books_access.read_install_key() == ("", True)

    # Verify CLI output prints clear recovery guidance without leaking secrets.
    auth_admin.main(["restore", snapshot["id"], "--confirm"])
    captured = capsys.readouterr()
    assert "Identity registry restored." in captured.out
    assert "Warning:" in captured.out
    assert "Google Books" in captured.out
    assert install_api_key not in captured.out
    assert install_api_key not in captured.err
    assert old_key_text not in captured.out
    assert old_key_text not in captured.err


def test_prune_failure_keeps_newly_published_snapshot_and_sidecar(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_isolated_env(tmp_path, monkeypatch)
    _bootstrap_admin_and_legacy()
    auth_dir = backups.auth_backup_directory()
    old = backups.create_auth_backup()
    monkeypatch.setattr(settings, "backup_retention_count", 1)
    real_unlink = Path.unlink

    def fail_old_unlink(self, *args, **kwargs):
        if self.name.startswith(old["id"]):
            raise PermissionError("simulated prune failure")
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", fail_old_unlink)

    with pytest.raises(PermissionError, match="simulated prune failure"):
        backups.create_auth_backup()

    snapshots = {path.stem for path in auth_dir.glob("bookward-auth-*.sqlite3")}
    new_ids = snapshots - {old["id"]}
    assert len(new_ids) == 1
    assert (auth_dir / f"{new_ids.pop()}.secret.key").is_file()
