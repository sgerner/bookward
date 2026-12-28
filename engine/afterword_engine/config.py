from collections.abc import Mapping
import os
from typing import Any

from cryptography.fernet import Fernet
from pydantic import field_validator
from pydantic.fields import FieldInfo
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)

from .exploration import DEFAULT_STABLE_TOP_K

FERNET_KEY_VALIDATION_MESSAGE = (
    "AFTERWORD_SECRET_KEY must be a valid URL-safe base64-encoded 32-byte Fernet key. "
    "Generate one with: openssl rand -base64 32 | tr '+/' '-_'"
)
_INITIAL_ENV_SECRET_KEY = os.environ.get("AFTERWORD_SECRET_KEY")


def validate_fernet_secret_key(value: str | None) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError(FERNET_KEY_VALIDATION_MESSAGE)
    cleaned = value.strip()
    if not cleaned:
        return ""
    try:
        Fernet(cleaned.encode("ascii"))
    except (UnicodeEncodeError, ValueError):
        raise ValueError(FERNET_KEY_VALIDATION_MESSAGE) from None
    return cleaned


class _TrimmedSettingsSource(PydanticBaseSettingsSource):
    """Strip surrounding whitespace from string settings and ignore blank values."""

    def __init__(
        self,
        settings_cls: type[BaseSettings],
        source: PydanticBaseSettingsSource,
    ) -> None:
        super().__init__(settings_cls)
        self._source = source

    def get_field_value(
        self,
        field: FieldInfo,
        field_name: str,
    ) -> tuple[Any, str, bool]:
        return self._source.get_field_value(field, field_name)

    def __call__(self) -> dict[str, Any]:
        data: Mapping[str, Any] = self._source()
        normalized: dict[str, Any] = {}
        for key, value in data.items():
            if isinstance(value, str):
                trimmed = value.strip()
                if not trimmed:
                    continue
                normalized[key] = trimmed
            else:
                normalized[key] = value
        return normalized


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="AFTERWORD_",
        env_ignore_empty=True,
        str_strip_whitespace=True,
        extra="ignore",
    )
    db: str = "/data/afterword.db"
    auth_display_name: str = ""
    secret_key: str = ""
    backup_dir: str = ""
    backup_interval_hours: int = 24
    backup_retention_count: int = 7
    # Scheduled background row retention and 2 GiB replay-evidence watermark
    # rotation are opt-in by default; operators can enable them globally via env
    # or per profile in Settings -> Backup & recovery.
    retention_enabled: bool = False
    evidence_rotation_enabled: bool = False
    embedding_backend: str = "local"
    embedding_model: str = "hashing-768"
    embedding_url: str = "http://ollama:11434"
    embedding_api_key: str = ""
    model_cache: str = "/data/models"
    embedding_threads: int = 1
    local_embedder_cache_size: int = 1
    source_timeout_seconds: float = 15.0
    source_max_bytes: int = 2_000_000
    librarr_max_bytes: int = 2_000_000
    librarr_stream_max_bytes: int = 16_000_000
    models_dev_max_bytes: int = 10_000_000
    embedding_max_bytes: int = 16_000_000
    llm_rerank_max_bytes: int = 2_000_000
    discord_max_bytes: int = 1_000_000
    webhook_max_bytes: int = 1_000_000
    oidc_max_bytes: int = 1_000_000
    oidc_cache_ttl_seconds: float = 300.0
    oidc_jwks_refresh_cooldown_seconds: float = 10.0
    source_max_items: int = 250
    source_sync_interval_hours: int = 24
    enable_background_loops: bool = True
    worker_max_concurrency: int = 4
    # Contact address included in identified Open Library requests.  The
    # provider remains usable without one, but Open Library asks applications
    # making regular requests to identify themselves.
    openlibrary_contact: str = ""
    cors_origin: str = "http://localhost:3000"
    # Public origin used in digest links. It is deliberately separate from
    # the internal engine URL so Docker installs can link to the web service.
    public_url: str = "http://localhost:5173"
    embedding_allowed_hosts: str = "ollama"
    librarr_allowed_hosts: str = "librarr"
    smtp_allowed_hosts: str = ""
    webhook_allowed_hosts: str = ""
    # Exploration is deliberately opt-in.  The ranking path and response
    # order remain deterministic until an operator enables this flag.
    exploration_enabled: bool = False
    community_ratings_enabled: bool = True
    exploration_epsilon: float = 0.0
    exploration_stable_top_k: int = DEFAULT_STABLE_TOP_K
    impression_fatigue_enabled: bool = True
    impression_fatigue_window_days: int = 21
    impression_fatigue_grace_days: int = 3
    impression_fatigue_penalty_per_day: float = 0.75
    impression_fatigue_max_penalty: float = 4.5
    llm_rerank_enabled: bool = False
    llm_pairwise_enabled: bool = False
    llm_rerank_mode: str = ""
    llm_rerank_api_url: str = "https://api.openai.com/v1/chat/completions"
    llm_rerank_api_key: str = ""
    llm_rerank_model: str = "gpt-4o-mini"
    llm_rerank_allowed_hosts: str = ""
    llm_rerank_top_k: int = 24
    llm_rerank_timeout_seconds: float = 25.0
    llm_rerank_max_delta: float = 1.2
    # Saved full-history Claude predictions. Off until both are set.
    anthropic_api_key: str = ""
    llm_scoring_model: str = ""
    llm_taste_enabled: bool = False
    # Hard monthly limit shared by every profile.
    llm_scoring_monthly_budget_usd: float = 10.0
    # A shared secret between the SvelteKit server and engine. Leave blank only
    # when both containers communicate on a private network.
    service_secret: str = ""
    oidc_issuer: str = ""
    oidc_client_id: str = ""
    oidc_client_secret: str = ""
    oidc_redirect_uri: str = ""
    oidc_auto_provision: bool = False
    oidc_allowed_hosts: str = ""

    @field_validator("*", mode="before")
    @classmethod
    def _strip_string_inputs(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.strip()
        return value

    @field_validator("secret_key", mode="before")
    @classmethod
    def _validate_secret_key(cls, value: str | None) -> str:
        return validate_fernet_secret_key(value)

    @field_validator("worker_max_concurrency", mode="after")
    @classmethod
    def _clamp_worker_max_concurrency(cls, value: int) -> int:
        return max(1, value)

    @field_validator("embedding_threads", "local_embedder_cache_size", mode="after")
    @classmethod
    def _clamp_local_embedder_bounds(cls, value: int) -> int:
        return max(1, value)

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        return (
            init_settings,
            _TrimmedSettingsSource(settings_cls, env_settings),
            _TrimmedSettingsSource(settings_cls, dotenv_settings),
            _TrimmedSettingsSource(settings_cls, file_secret_settings),
        )


settings = Settings()


def configured_secret_key() -> bytes | None:
    """Return the validated root AFTERWORD_SECRET_KEY bytes when configured."""
    if "AFTERWORD_SECRET_KEY" in os.environ:
        raw = os.environ["AFTERWORD_SECRET_KEY"]
    elif (
        settings.secret_key
        and settings.secret_key != (_INITIAL_ENV_SECRET_KEY or "").strip()
    ):
        raw = settings.secret_key
    else:
        raw = ""
    cleaned = validate_fernet_secret_key(raw)
    return cleaned.encode("ascii") if cleaned else None
