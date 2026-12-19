"""Admin account-registry backup endpoint tests, isolated from profile key migration."""

from __future__ import annotations

from pathlib import Path
import stat
import uuid

from fastapi.testclient import TestClient
import pytest

from afterword_engine import backups, profiles
from afterword_engine.config import settings
from afterword_engine.database import initialize
from afterword_engine.main import app
from afterword_engine.tenancy import profile_scope


@pytest.fixture()
def admin_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)
    profiles.initialize_auth()
    admin = profiles.create_first_admin("owner", f"admin-login-{uuid.uuid4().hex}")
    with profile_scope("legacy"):
        initialize(seed_demo=False)
    return admin


def test_admin_auth_backup_create_endpoint_enforces_admin_and_creates_snapshot(
    admin_env,
):
    reader = profiles.create_account(
        "regular-reader", f"reader-login-{uuid.uuid4().hex}"
    )
    with profile_scope(reader["profile_id"]):
        initialize(seed_demo=False)
    admin_session, _ = profiles.create_session(admin_env["id"])
    reader_session, _ = profiles.create_session(reader["id"])

    with TestClient(app) as client:
        unauthenticated = client.post("/admin/auth-backups/create")
        assert unauthenticated.status_code == 401

        forbidden = client.post(
            "/admin/auth-backups/create",
            headers={"x-bookward-session": reader_session},
        )
        assert forbidden.status_code == 403

        created = client.post(
            "/admin/auth-backups/create",
            headers={"x-bookward-session": admin_session},
        )
        assert created.status_code == 200
        payload = created.json()
        assert payload["backup"]["id"].startswith("bookward-auth-")
        assert payload["backup"]["size_bytes"] > 0
        assert any(
            item["id"] == payload["backup"]["id"]
            for item in payload["status"]["backups"]
        )
        assert str(Path(settings.db).parent) not in created.text

        snapshot_file = (
            backups.auth_backup_directory() / f"{payload['backup']['id']}.sqlite3"
        )
        assert snapshot_file.is_file()
        assert stat.S_IMODE(snapshot_file.stat().st_mode) == 0o600


def test_admin_auth_backup_create_surfaces_safe_error_without_leaking_paths(
    admin_env, monkeypatch: pytest.MonkeyPatch
):
    import errno

    admin_session, _ = profiles.create_session(admin_env["id"])

    with TestClient(app) as client:
        monkeypatch.setattr(
            "afterword_engine.main.create_auth_backup",
            lambda: (_ for _ in ()).throw(
                backups.BackupError("Could not scrub all identity-registry snapshots.")
            ),
        )
        blocked = client.post(
            "/admin/auth-backups/create",
            headers={"x-bookward-session": admin_session},
        )
        assert blocked.status_code == 400
        assert str(Path(settings.db).parent) not in blocked.text
        assert "scrub" in blocked.json()["detail"].lower()

        monkeypatch.setattr(
            "afterword_engine.main.create_auth_backup",
            lambda: (_ for _ in ()).throw(
                OSError(
                    errno.ENOSPC,
                    "No space left on device",
                    str(profiles.auth_path()),
                )
            ),
        )
        os_failed = client.post(
            "/admin/auth-backups/create",
            headers={"x-bookward-session": admin_session},
        )
        assert os_failed.status_code == 500
        assert str(Path(settings.db).parent) not in os_failed.text
        assert os_failed.json()["detail"] == (
            "The identity-registry backup could not be completed."
        )

        import sqlite3

        monkeypatch.setattr(
            "afterword_engine.main.create_auth_backup",
            lambda: (_ for _ in ()).throw(
                sqlite3.OperationalError(
                    f"unable to open database file: {profiles.auth_path()}"
                )
            ),
        )
        sqlite_failed = client.post(
            "/admin/auth-backups/create",
            headers={"x-bookward-session": admin_session},
        )
        assert sqlite_failed.status_code == 500
        assert str(Path(settings.db).parent) not in sqlite_failed.text
        assert "sqlite" not in sqlite_failed.text.lower()
        assert "operationalerror" not in sqlite_failed.text.lower()
        assert sqlite_failed.json()["detail"] == (
            "The identity-registry backup could not be completed."
        )
