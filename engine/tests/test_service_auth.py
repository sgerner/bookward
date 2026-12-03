from pathlib import Path
import uuid

import pytest
from fastapi.testclient import TestClient

from afterword_engine import main, profiles
from afterword_engine.config import settings
from afterword_engine.main import app


OWNER_PASSWORD = f"owner-fixture-{uuid.uuid4().hex}"  # ggignore
WRONG_PASSWORD = f"wrong-fixture-{uuid.uuid4().hex}"  # ggignore


@pytest.fixture(autouse=True)
def reset_service_auth_warnings():
    main._reset_service_auth_warning_state()
    yield
    main._reset_service_auth_warning_state()


@pytest.fixture()
def isolated_auth_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)
    profiles.initialize_auth()
    admin = profiles.create_first_admin("owner", OWNER_PASSWORD)
    return admin


def test_engine_rejects_missing_unexpected_blank_repeated_and_mismatched_service_headers_with_403(
    isolated_auth_db, monkeypatch: pytest.MonkeyPatch
):
    configured_secret = f"engine-svc-{uuid.uuid4().hex}"
    web_secret = f"web-svc-{uuid.uuid4().hex}"
    client = TestClient(app)

    # 1. Engine has empty secret, web sends x-bookward-service -> HTTP 403 service_auth_mismatch.
    monkeypatch.setattr(settings, "service_secret", "")
    unexpected = client.get("/auth/config", headers={"x-bookward-service": web_secret})
    assert unexpected.status_code == 403
    assert unexpected.json() == {
        "detail": main.SERVICE_AUTH_MISMATCH_DETAIL,
        "code": "service_auth_mismatch",
    }
    assert unexpected.headers.get("x-bookward-error-code") == "service_auth_mismatch"
    assert unexpected.headers.get("cache-control") == "no-store"
    assert web_secret not in unexpected.text

    # 2. Engine has secret configured (with surrounding whitespace); missing, blank, repeated,
    #    or mismatched x-bookward-service headers all return HTTP 403 service_auth_mismatch.
    monkeypatch.setattr(settings, "service_secret", f"  {configured_secret}  ")
    missing = client.get("/auth/config")
    assert missing.status_code == 403
    assert missing.json()["code"] == "service_auth_mismatch"

    blank = client.get("/auth/config", headers={"x-bookward-service": "   "})
    assert blank.status_code == 403
    assert blank.json()["code"] == "service_auth_mismatch"

    repeated = client.get(
        "/auth/config",
        headers=[
            ("x-bookward-service", configured_secret),
            ("x-bookward-service", configured_secret),
        ],
    )
    assert repeated.status_code == 403
    assert repeated.json()["code"] == "service_auth_mismatch"

    mismatched = client.get("/auth/config", headers={"x-bookward-service": web_secret})
    assert mismatched.status_code == 403
    assert mismatched.json()["code"] == "service_auth_mismatch"
    assert configured_secret not in mismatched.text
    assert web_secret not in mismatched.text

    # 3. Matching header (even with surrounding whitespace) succeeds.
    matched = client.get("/auth/config", headers={"x-bookward-service": f"  {configured_secret}  "})
    assert matched.status_code == 200
    assert matched.json()["local_login_enabled"] is True


def test_health_endpoint_remains_unauthenticated_when_service_secret_is_set(
    isolated_auth_db, monkeypatch: pytest.MonkeyPatch
):
    configured_secret = f"health-svc-{uuid.uuid4().hex}"
    client = TestClient(app)

    monkeypatch.setattr(settings, "service_secret", "")
    unauth_empty = client.get("/api/health")
    assert unauth_empty.status_code == 200
    assert unauth_empty.json() == {"ok": True}

    monkeypatch.setattr(settings, "service_secret", configured_secret)
    unauth_configured = client.get("/api/health")
    assert unauth_configured.status_code == 200
    assert unauth_configured.json() == {"ok": True}


def test_expired_sessions_wrong_passwords_and_domain_403s_stay_distinct_from_service_auth_mismatch(
    isolated_auth_db, monkeypatch: pytest.MonkeyPatch
):
    configured_secret = f"auth-svc-{uuid.uuid4().hex}"
    monkeypatch.setattr(settings, "service_secret", configured_secret)
    headers = {"x-bookward-service": configured_secret}
    client = TestClient(app)

    expired_me = client.get(
        "/auth/me",
        headers={**headers, "x-bookward-session": "expired-or-unknown-session"},
    )
    assert expired_me.status_code == 401
    assert "code" not in expired_me.json()
    assert "service_auth_mismatch" not in expired_me.text

    bad_login = client.post(
        "/auth/login",
        json={"username": "owner", "password": WRONG_PASSWORD},
        headers=headers,
    )
    assert bad_login.status_code == 401
    assert "code" not in bad_login.json()
    assert "service_auth_mismatch" not in bad_login.text

    setup_locked = client.post(
        "/auth/setup",
        json={"username": "second-admin", "password": OWNER_PASSWORD},
        headers=headers,
    )
    assert setup_locked.status_code == 403
    assert setup_locked.json().get("code") != "service_auth_mismatch"
    assert setup_locked.headers.get("x-bookward-error-code") != "service_auth_mismatch"


def test_engine_rate_limits_mismatch_warnings_and_reports_suppressed_counts_without_secrets(
    isolated_auth_db, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    configured_secret = f"rate-engine-{uuid.uuid4().hex}"
    supplied_secret = f"rate-web-{uuid.uuid4().hex}"
    monkeypatch.setattr(settings, "service_secret", configured_secret)

    now = [1000.0]
    monkeypatch.setattr(main, "_service_auth_warn_clock", lambda: now[0])
    main._reset_service_auth_warning_state()

    client = TestClient(app)
    caplog.clear()

    for step in range(5):
        now[0] = 1000.0 + step * 5.0
        res = client.get(
            "/auth/me%0d%0ainjected",
            headers={"x-bookward-service": supplied_secret},
        )
        assert res.status_code == 403

    warnings = [
        record.getMessage()
        for record in caplog.records
        if record.name == "afterword_engine.main" and record.levelname == "WARNING"
    ]
    assert len(warnings) == 1
    assert "ENGINE_SERVICE_SECRET" in warnings[0]
    assert "AFTERWORD_SERVICE_SECRET" in warnings[0]
    assert "/auth/meinjected" in warnings[0]
    assert "suppressed" not in warnings[0]
    assert "\r" not in warnings[0]
    assert "\n" not in warnings[0]
    assert configured_secret not in warnings[0]
    assert supplied_secret not in warnings[0]

    # Advance past the cooldown window; the next mismatch logs once with 4 suppressed requests.
    now[0] = 1000.0 + main.SERVICE_AUTH_WARN_COOLDOWN_SECONDS + 1.0
    res_after = client.get(
        "/auth/config",
        headers={"x-bookward-service": supplied_secret},
    )
    assert res_after.status_code == 403

    warnings_after = [
        record.getMessage()
        for record in caplog.records
        if record.name == "afterword_engine.main" and record.levelname == "WARNING"
    ]
    assert len(warnings_after) == 2
    assert "(4 mismatched requests suppressed)" in warnings_after[1]
    assert configured_secret not in warnings_after[1]
    assert supplied_secret not in warnings_after[1]
