from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

import pytest

from afterword_engine import profiles
from afterword_engine.config import Settings, settings

TYPED_FIELD_PADDED_SAMPLES: dict[str, tuple[str, int | float | bool]] = {
    "backup_interval_hours": ("  12  ", 12),
    "backup_retention_count": ("  5  ", 5),
    "retention_enabled": ("  true  ", True),
    "evidence_rotation_enabled": ("  true  ", True),
    "source_timeout_seconds": ("  20.5  ", 20.5),
    "source_max_bytes": ("  3000000  ", 3_000_000),
    "librarr_max_bytes": ("  3000000  ", 3_000_000),
    "librarr_stream_max_bytes": ("  18000000  ", 18_000_000),
    "models_dev_max_bytes": ("  12000000  ", 12_000_000),
    "embedding_max_bytes": ("  20000000  ", 20_000_000),
    "embedding_threads": ("  2  ", 2),
    "local_embedder_cache_size": ("  3  ", 3),
    "llm_rerank_max_bytes": ("  4000000  ", 4_000_000),
    "discord_max_bytes": ("  2000000  ", 2_000_000),
    "webhook_max_bytes": ("  2000000  ", 2_000_000),
    "oidc_max_bytes": ("  2000000  ", 2_000_000),
    "oidc_cache_ttl_seconds": ("  450.5  ", 450.5),
    "oidc_jwks_refresh_cooldown_seconds": ("  15.5  ", 15.5),
    "source_max_items": ("  300  ", 300),
    "source_sync_interval_hours": ("  12  ", 12),
    "enable_background_loops": ("  false  ", False),
    "worker_max_concurrency": ("  6  ", 6),
    "exploration_enabled": ("  true  ", True),
    "community_ratings_enabled": ("  false  ", False),
    "exploration_epsilon": ("  0.25  ", 0.25),
    "exploration_stable_top_k": ("  6  ", 6),
    "impression_fatigue_enabled": ("  false  ", False),
    "impression_fatigue_window_days": ("  14  ", 14),
    "impression_fatigue_grace_days": ("  2  ", 2),
    "impression_fatigue_penalty_per_day": ("  0.5  ", 0.5),
    "impression_fatigue_max_penalty": ("  3.5  ", 3.5),
    "llm_rerank_enabled": ("  true  ", True),
    "llm_pairwise_enabled": ("  true  ", True),
    "llm_taste_enabled": ("  true  ", True),
    "llm_rerank_top_k": ("  16  ", 16),
    "llm_rerank_timeout_seconds": ("  30.5  ", 30.5),
    "llm_rerank_max_delta": ("  1.5  ", 1.5),
    "llm_scoring_monthly_budget_usd": ("  5.5  ", 5.5),
    "oidc_auto_provision": ("  true  ", True),
}


def _typed_field_names() -> set[str]:
    return {
        name
        for name, info in Settings.model_fields.items()
        if info.annotation in (int, float, bool)
    }


def _clean_afterword_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in list(os.environ):
        if key.startswith("AFTERWORD_"):
            monkeypatch.delenv(key, raising=False)


@pytest.mark.parametrize("blank_value", ["", "   ", "\t\n  "])
def test_all_typed_and_string_settings_fields_use_defaults_when_blank_or_whitespace(
    monkeypatch: pytest.MonkeyPatch,
    blank_value: str,
) -> None:
    typed_names = _typed_field_names()
    assert len(typed_names) == 39
    assert set(TYPED_FIELD_PADDED_SAMPLES) == typed_names

    _clean_afterword_env(monkeypatch)
    baseline = Settings()

    for name in Settings.model_fields:
        monkeypatch.setenv(f"AFTERWORD_{name.upper()}", blank_value)

    loaded = Settings()
    for name in Settings.model_fields:
        assert getattr(loaded, name) == getattr(baseline, name), name


def test_all_typed_and_string_settings_fields_accept_space_padded_values(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _clean_afterword_env(monkeypatch)
    for name, (padded, _expected) in TYPED_FIELD_PADDED_SAMPLES.items():
        monkeypatch.setenv(f"AFTERWORD_{name.upper()}", padded)
    monkeypatch.setenv("AFTERWORD_PUBLIC_URL", "  https://books.example.com  ")
    monkeypatch.setenv("AFTERWORD_OIDC_ISSUER", "  https://idp.example.com  ")
    monkeypatch.setenv("AFTERWORD_OIDC_CLIENT_ID", "  bookward-client  ")
    monkeypatch.setenv("AFTERWORD_EMBEDDING_BACKEND", "  local  ")

    loaded = Settings()
    for name, (_padded, expected) in TYPED_FIELD_PADDED_SAMPLES.items():
        assert getattr(loaded, name) == expected, name
    assert loaded.public_url == "https://books.example.com"
    assert loaded.oidc_issuer == "https://idp.example.com"
    assert loaded.oidc_client_id == "bookward-client"
    assert loaded.embedding_backend == "local"

    monkeypatch.setenv("AFTERWORD_MODEL_CACHE", "  /tmp/custom-models  ")
    monkeypatch.setenv("AFTERWORD_EMBEDDING_THREADS", "0")
    monkeypatch.setenv("AFTERWORD_LOCAL_EMBEDDER_CACHE_SIZE", "-4")
    clamped = Settings()
    assert clamped.model_cache == "/tmp/custom-models"
    assert clamped.embedding_threads == 1
    assert clamped.local_embedder_cache_size == 1

    _clean_afterword_env(monkeypatch)
    direct_clamped = Settings(embedding_threads=0, local_embedder_cache_size=-2)
    assert direct_clamped.embedding_threads == 1
    assert direct_clamped.local_embedder_cache_size == 1
    assert direct_clamped.model_cache == "/data/models"

    dotenv_path = tmp_path / "padded.env"
    dotenv_path.write_text(
        "AFTERWORD_BACKUP_INTERVAL_HOURS=   \n"
        "AFTERWORD_RETENTION_ENABLED=  true  \n"
        "AFTERWORD_PUBLIC_URL=   \n",
        encoding="utf-8",
    )
    _clean_afterword_env(monkeypatch)
    from_dotenv = Settings(_env_file=dotenv_path)
    assert from_dotenv.backup_interval_hours == 24
    assert from_dotenv.retention_enabled is True
    assert from_dotenv.public_url == "http://localhost:5173"


@pytest.mark.parametrize("mode", ["empty", "whitespace", "padded"])
def test_importing_main_and_running_auth_admin_succeed_with_blank_or_padded_env(
    tmp_path: Path,
    mode: str,
) -> None:
    engine_root = Path(__file__).resolve().parents[1]
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("AFTERWORD_")
    }
    env["PYTHONPATH"] = str(engine_root)

    for name, (padded, _expected) in TYPED_FIELD_PADDED_SAMPLES.items():
        if mode == "empty":
            env[f"AFTERWORD_{name.upper()}"] = ""
        elif mode == "whitespace":
            env[f"AFTERWORD_{name.upper()}"] = "   "
        else:
            env[f"AFTERWORD_{name.upper()}"] = padded

    db_path = tmp_path / mode / "afterword.db"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    env["AFTERWORD_DB"] = f"  {db_path}  " if mode == "padded" else str(db_path)
    env["AFTERWORD_SECRET_KEY"] = "   " if mode == "whitespace" else ""

    import_proc = subprocess.run(
        [sys.executable, "-c", "import afterword_engine.main; print('ok')"],
        cwd=str(engine_root),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert import_proc.returncode == 0, import_proc.stderr
    assert import_proc.stdout.strip() == "ok"

    cli_proc = subprocess.run(
        [sys.executable, "-m", "afterword_engine.auth_admin", "list"],
        cwd=str(engine_root),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert cli_proc.returncode == 0, cli_proc.stderr


def test_initialize_auth_ignores_whitespace_only_bootstrap_password(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "db", str(tmp_path / "whitespace-pw.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)
    monkeypatch.setenv("AFTERWORD_AUTH_USERNAME", "bookward")
    monkeypatch.setenv("AFTERWORD_AUTH_PASSWORD", "     ")

    profiles.initialize_auth()
    assert profiles.setup_required() is True
    assert profiles.account_count() == 0


@pytest.mark.parametrize(
    "bad_username",
    [
        "oidc:admin",
        "OIDC:reader",
        "   ",
        "bad\x07user",
        "x" * 161,
    ],
)
def test_initialize_auth_validates_bootstrap_username(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    bad_username: str,
) -> None:
    safe_dir = tmp_path / f"case-{abs(hash(bad_username))}"
    safe_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(settings, "db", str(safe_dir / "afterword.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)
    monkeypatch.setenv("AFTERWORD_AUTH_USERNAME", bad_username)
    monkeypatch.setenv("AFTERWORD_AUTH_PASSWORD", "valid-bootstrap-password")

    with pytest.raises(ValueError):
        profiles.initialize_auth()


def test_initialize_auth_enforces_password_upper_bound_and_preserves_internal_spaces(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    overlong_dir = tmp_path / "overlong"
    overlong_dir.mkdir()
    monkeypatch.setattr(settings, "db", str(overlong_dir / "afterword.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)
    monkeypatch.setenv("AFTERWORD_AUTH_USERNAME", "admin")
    monkeypatch.setenv("AFTERWORD_AUTH_PASSWORD", "p" * 1025)

    with pytest.raises(ValueError, match="1024"):
        profiles.initialize_auth()

    spaced_dir = tmp_path / "spaced"
    spaced_dir.mkdir()
    monkeypatch.setattr(settings, "db", str(spaced_dir / "afterword.db"))
    spaced_phrase = "correct horse battery staple"
    monkeypatch.setenv("AFTERWORD_AUTH_USERNAME", "  admin_user  ")
    monkeypatch.setenv("AFTERWORD_AUTH_PASSWORD", spaced_phrase)

    profiles.initialize_auth()
    assert profiles.setup_required() is False
    account = profiles.authenticate_local("admin_user", spaced_phrase)
    assert account is not None
    assert account["username"] == "admin_user"
    assert profiles.authenticate_local("admin_user", "correcthorsebatterystaple") is None

    legacy_dir = tmp_path / "legacy-short"
    legacy_dir.mkdir()
    monkeypatch.setattr(settings, "db", str(legacy_dir / "afterword.db"))
    monkeypatch.setenv("AFTERWORD_AUTH_USERNAME", "legacyadmin")
    monkeypatch.setenv("AFTERWORD_AUTH_PASSWORD", "shortpass")

    profiles.initialize_auth()
    assert profiles.authenticate_local("legacyadmin", "shortpass") is not None
