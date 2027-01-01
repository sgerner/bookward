"""Weekly recommendation digests and notification channel adapters.

The digest is deliberately an engine concern rather than a SvelteKit concern:
it keeps running when the browser is closed, stores idempotent delivery
records, and never exposes provider credentials to the web application.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import ipaddress
import json
import re
import smtplib
import sqlite3
import ssl
import time
import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from email.message import EmailMessage
from email.utils import formatdate, parseaddr
from urllib.parse import quote, urlparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx

from .book_quotes import format_quote_location
from .book_awards import fetch_awards_by_candidate_ids
from .calendar_export import (
    fetch_active_hold_pickup_rows,
    fetch_active_loan_due_rows,
    fetch_pending_deferral_rows,
    parse_iso_calendar_day,
)
from .config import settings
from .contrast import load_contrast_read_rows, rank_contrast_recommendations
from .database import (
    SAVED_FILTER_PRESETS_SETTING_KEY,
    JobClaimError,
    RestoreEpochError,
    connect,
    content_warning_mode,
    content_warning_terms_list,
    fenced_async,
    fetch_reading_anniversaries,
    followed_author_keys,
    is_book_author_muted,
    is_book_genre_muted,
    is_book_series_muted,
    mark_quote_surfaced,
    matched_content_warnings,
    matched_personal_rule_labels,
    mute_rule_mode,
    muted_authors_list,
    muted_genres_list,
    muted_series_list,
    row,
    rows,
    saved_filter_presets_list,
    select_resurfaced_quote,
    upsert_setting,
)
from .digest_email import render_digest_email
from .identity import (
    ReadIdentityIndex,
    StartedSeriesIndex,
    WorkIdentityIndex,
    book_row_exact_and_prefix_match_keys,
)
from .ingestion import (
    apply_eligible_source_attribution,
    read_identity_rows_with_current_verified_work_ids,
    resolve_eligible_candidate_sources,
)
from .interaction_personalization import load_cached_candidate_vectors
from .jobs import fenced_write_transaction, run_fenced_write_stage
from .publication_year_metadata import attach_publication_years
from .quality import (
    _projected_verified_identity_row,
    active_decision_identity_index,
    suppressed_shelf_identity_index,
    with_read_candidate_isbns,
)
from .recommendation_filters import (
    _matches_recommendation_filter,
    _normalize_series_mode,
    hydrate_recommendation_series_labels,
    rank_neutral_recommendations,
    release_date_sort_key,
)
from .security import (
    BLOCKED_HOSTS,
    PINNED_MAX_CONNECT_ATTEMPTS,
    PinnedRequestTarget,
    PublicTarget,
    parse_allowed_hosts,
    pinned_attempt_connect_timeout,
    resolve_pinned_target,
    resolve_pinned_target_async,
    resolve_public_target_addresses,
    safe_error_message,
    sanitize_pinned_error_message,
    send_pinned_bytes_async,
    validate_public_url,
)
from .tenancy import ProfileDeletedError


_FENCE_ERRORS = (RestoreEpochError, JobClaimError, ProfileDeletedError)
CHANNELS = {"discord", "email", "webhook"}
WEBHOOK_FORMATS = {"json", "text"}
DISCORD_WEBHOOK_HOSTS = frozenset(
    {"discord.com", "discordapp.com", "canary.discord.com", "ptb.discord.com"}
)
SMTP_SECURITY = {"none", "starttls", "ssl"}
SMTP_TIMEOUT_SECONDS = 20.0
MAX_DELIVERY_ATTEMPTS = 3
_TIME_RE = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")


def _bool(value, default=False):
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def _int(value, default, minimum=None, maximum=None):
    try:
        result = int(value)
    except (TypeError, ValueError):
        result = default
    if minimum is not None:
        result = max(minimum, result)
    if maximum is not None:
        result = min(maximum, result)
    return result


def _float(value, default, minimum=None, maximum=None):
    try:
        result = float(value)
    except (TypeError, ValueError):
        result = default
    if minimum is not None:
        result = max(minimum, result)
    if maximum is not None:
        result = min(maximum, result)
    return result


def parse_channels(value) -> list[str]:
    if isinstance(value, (list, tuple, set)):
        values = value
    else:
        values = str(value or "").split(",")
    result = []
    for channel in values:
        channel = str(channel).strip().lower()
        if channel in CHANNELS and channel not in result:
            result.append(channel)
    return result


def digest_config(values: dict | None = None) -> dict:
    """Return typed internal config from persisted settings."""

    values = values or {}
    timezone_name = str(values.get("digest_timezone") or "UTC").strip() or "UTC"
    # Invalid zones are rejected on write. A bad legacy value should not take
    # down the scheduler, so normalize it to UTC here.
    try:
        ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, ValueError):
        timezone_name = "UTC"
    time_value = str(values.get("digest_time") or "09:00")
    if not _TIME_RE.fullmatch(time_value):
        time_value = "09:00"
    webhook_format = str(values.get("digest_webhook_format") or "json").strip().lower()
    if webhook_format not in WEBHOOK_FORMATS:
        webhook_format = "json"
    return {
        "enabled": _bool(values.get("digest_enabled")),
        "channels": parse_channels(values.get("digest_channels")),
        "day": _int(values.get("digest_day"), 1, 1, 7),
        "time": time_value,
        "timezone": timezone_name,
        "minimum_score": _float(values.get("digest_minimum_score"), 80, 0, 100),
        "maximum_books": _int(values.get("digest_maximum_books"), 5, 1, 20),
        "only_new": _bool(values.get("digest_only_new"), True),
        "include_quote_resurface": _bool(
            values.get("digest_include_quote_resurface"), False
        ),
        "include_deadlines": _bool(
            values.get("digest_include_deadlines"), False
        ),
        "deadline_lookahead_days": _int(
            values.get("digest_deadline_lookahead_days"), 14, 1, 90
        ),
        "include_reading_anniversaries": _bool(
            values.get("digest_include_reading_anniversaries"), False
        ),
        "filter_preset_id": str(values.get("digest_filter_preset_id") or "").strip(),
        "app_url": str(
            values.get("digest_app_url") or settings.public_url or "http://localhost:5173"
        ).rstrip("/"),
        "discord_webhook_url": str(values.get("digest_discord_webhook_url") or ""),
        "email_to": str(values.get("digest_email_to") or ""),
        "email_from": str(values.get("digest_email_from") or ""),
        "smtp_host": str(values.get("digest_smtp_host") or ""),
        "smtp_port": _int(values.get("digest_smtp_port"), 587, 1, 65535),
        "smtp_security": str(values.get("digest_smtp_security") or "starttls").lower(),
        "smtp_username": str(values.get("digest_smtp_username") or ""),
        "smtp_password": str(values.get("digest_smtp_password") or ""),
        "webhook_url": str(values.get("digest_webhook_url") or ""),
        "webhook_format": webhook_format,
        "webhook_auth_header": str(values.get("digest_webhook_auth_header") or ""),
        "webhook_secret": str(values.get("digest_webhook_secret") or ""),
        "last_period": str(values.get("digest_last_period") or ""),
    }


def is_digest_unsupported_semantic_preset(
    preset: Mapping[str, object] | None,
) -> bool:
    """Return True when a preset uses semantic search with a non-empty query."""

    if not isinstance(preset, Mapping):
        return False
    raw_filters = preset.get("filters")
    if not isinstance(raw_filters, Mapping):
        return False
    search_mode = str(raw_filters.get("search_mode") or "literal").strip().lower()
    query = str(raw_filters.get("q") or "").strip()
    return search_mode == "semantic" and bool(query)


def resolve_digest_filter_preset(
    config: dict,
    *,
    values: dict | None = None,
    connection=None,
    presets: list[dict[str, object]] | None = None,
) -> tuple[dict[str, object] | None, bool]:
    """Resolve the configured Discover saved view for a digest.

    Returns ``(preset, missing)``. When no ``filter_preset_id`` is configured,
    returns ``(None, False)``. When a configured ID no longer exists, does not
    target ``discover``, or uses an unsupported semantic search query, returns
    ``(None, True)`` so callers can fall back safely without crashing scheduled
    runs.
    """

    preset_id = str(config.get("filter_preset_id") or "").strip()
    if not preset_id:
        return None, False
    if presets is None:
        if values is not None and SAVED_FILTER_PRESETS_SETTING_KEY in values:
            presets = saved_filter_presets_list(private=values)
        else:
            presets = saved_filter_presets_list(connection=connection)
    for item in presets:
        if (
            str(item.get("id") or "") == preset_id
            and str(item.get("view") or "") == "discover"
            and not is_digest_unsupported_semantic_preset(item)
        ):
            return dict(item), False
    return None, True


def validate_digest_config(
    config: dict,
    *,
    previous: dict | None = None,
    presets: list[dict[str, object]] | None = None,
) -> None:
    """Validate user-provided settings before they are persisted."""

    try:
        ZoneInfo(config["timezone"])
    except (ZoneInfoNotFoundError, KeyError, ValueError, TypeError) as exc:
        raise ValueError("Digest timezone is not recognized") from exc
    if not _TIME_RE.fullmatch(str(config.get("time", ""))):
        raise ValueError("Digest time must be HH:MM")
    raw_channels = config.get("channels")
    if isinstance(raw_channels, (list, tuple, set)):
        raw_channel_values = raw_channels
    else:
        raw_channel_values = str(raw_channels or "").split(",")
    normalized_channel_values = [str(channel).strip().lower() for channel in raw_channel_values if str(channel).strip()]
    if any(channel not in CHANNELS for channel in normalized_channel_values):
        raise ValueError("Unsupported digest channel")
    channels = parse_channels(normalized_channel_values)
    # Turning an active schedule off is a one-step kill switch: do not make an
    # operator repair a stale webhook or SMTP credential before stopping
    # automatic delivery. When saving channels directly (even while scheduling
    # stays off), validate every active channel.
    enabled = _bool(config.get("enabled"), True)
    if previous is None:
        channels_to_validate = set(channels) if enabled else set()
    else:
        prev_enabled = _bool(previous.get("enabled"), False)
        prev_channels = set(parse_channels(previous.get("channels")))
        if prev_enabled and not enabled:
            channels_to_validate = set(channels) - prev_channels
        else:
            channels_to_validate = set(channels)
    app_url = str(config.get("app_url") or "")
    parsed_app = urlparse(app_url)
    if (
        parsed_app.scheme not in {"http", "https"}
        or not parsed_app.hostname
        or parsed_app.username
        or parsed_app.password
        or parsed_app.query
        or parsed_app.fragment
        or any(c in app_url for c in "\r\n")
    ):
        raise ValueError("Digest app URL must use HTTP or HTTPS")
    prev_webhook = (
        str(previous.get("discord_webhook_url") or "").strip()
        if previous is not None
        else None
    )
    prev_smtp_host = (
        str(previous.get("smtp_host") or "").strip()
        if previous is not None
        else None
    )
    webhook = str(config.get("discord_webhook_url") or "").strip()
    if "discord" in channels_to_validate:
        validate_digest_channel_credentials(config, "discord")
    elif webhook and (previous is None or webhook != prev_webhook):
        # Validate newly provided or edited webhooks so operators cannot save
        # an unverified host, while allowing unchanged saved credentials when
        # disabling the schedule or channel during DNS/allowlist failures.
        validate_discord_webhook_url(webhook)
    if config.get("smtp_security") not in SMTP_SECURITY:
        raise ValueError("SMTP security must be none, starttls, or ssl")
    if "email" in channels_to_validate:
        validate_digest_channel_credentials(config, "email")
    else:
        for label in ("email_to", "email_from"):
            raw_email = str(config.get(label) or "").strip()
            if raw_email and not _valid_email(raw_email):
                raise ValueError(f"Valid {label.replace('_', ' ')} is required when email is enabled")
        raw_smtp_host = str(config.get("smtp_host") or "").strip()
        if raw_smtp_host and (previous is None or raw_smtp_host != prev_smtp_host):
            validate_smtp_host(raw_smtp_host)
    raw_webhook_format = str(config.get("webhook_format") or "json").strip().lower()
    if raw_webhook_format not in WEBHOOK_FORMATS:
        raise ValueError("Webhook format must be json or text")
    raw_webhook_auth_header = str(config.get("webhook_auth_header") or "")
    if any(c in raw_webhook_auth_header for c in "\r\n"):
        raise ValueError("Webhook authorization header must not contain newlines")
    generic_webhook = str(config.get("webhook_url") or "").strip()
    if "webhook" in channels_to_validate or generic_webhook:
        validate_digest_channel_credentials(config, "webhook")
    filter_preset_id = str(config.get("filter_preset_id") or "").strip()
    if filter_preset_id:
        prev_preset_id = (
            str(previous.get("filter_preset_id") or "").strip()
            if previous is not None
            else ""
        )
        disabling_schedule = (
            previous is not None
            and _bool(previous.get("enabled"), False)
            and not enabled
        )
        if not (disabling_schedule and filter_preset_id == prev_preset_id):
            available_presets = (
                presets if presets is not None else saved_filter_presets_list()
            )
            matched = next(
                (
                    item
                    for item in available_presets
                    if str(item.get("id") or "") == filter_preset_id
                    and str(item.get("view") or "") == "discover"
                ),
                None,
            )
            if matched is None:
                raise ValueError(
                    "Digest saved view must match an existing Discover saved view"
                )
            if is_digest_unsupported_semantic_preset(matched):
                raise ValueError(
                    "Weekly digests do not support Discover saved views with semantic search queries"
                )


def validate_digest_channel_credentials(config: dict, channel: str) -> None:
    """Validate that saved credentials for a single channel are complete and safe."""

    normalized = str(channel or "").strip().lower()
    if normalized not in CHANNELS:
        raise ValueError("Unsupported digest channel")
    if normalized == "discord":
        webhook = str(config.get("discord_webhook_url") or "").strip()
        if not webhook:
            raise ValueError("Discord webhook URL is required when Discord is enabled")
        validate_discord_webhook_url(webhook)
        return
    if normalized == "webhook":
        raw_webhook_format = str(config.get("webhook_format") or "json").strip().lower()
        if raw_webhook_format not in WEBHOOK_FORMATS:
            raise ValueError("Webhook format must be json or text")
        raw_webhook_auth_header = str(config.get("webhook_auth_header") or "")
        if any(c in raw_webhook_auth_header for c in "\r\n"):
            raise ValueError("Webhook authorization header must not contain newlines")
        generic_webhook = str(config.get("webhook_url") or "").strip()
        if not generic_webhook:
            raise ValueError("Webhook URL is required when Webhook is enabled")
        validate_webhook_url(generic_webhook)
        if not _has_webhook_auth(config):
            raise ValueError(
                "Webhook requires an authorization header or signing secret"
            )
        return
    if config.get("smtp_security") not in SMTP_SECURITY:
        raise ValueError("SMTP security must be none, starttls, or ssl")
    try:
        port = int(config.get("smtp_port", 587))
    except (TypeError, ValueError) as exc:
        raise ValueError("SMTP port must be between 1 and 65535") from exc
    if port < 1 or port > 65535:
        raise ValueError("SMTP port must be between 1 and 65535")
    for label in ("email_to", "email_from"):
        raw_email = str(config.get(label) or "").strip()
        if not raw_email or not _valid_email(raw_email):
            raise ValueError(f"Valid {label.replace('_', ' ')} is required when email is enabled")
    raw_smtp_host = str(config.get("smtp_host") or "").strip()
    if not raw_smtp_host:
        raise ValueError("SMTP host is required when email is enabled")
    validate_smtp_host(raw_smtp_host)


def has_digest_channel_credentials(config: dict, channel: str) -> bool:
    normalized = str(channel or "").strip().lower()
    if normalized == "discord":
        return bool(str(config.get("discord_webhook_url") or "").strip())
    if normalized == "webhook":
        return (
            bool(str(config.get("webhook_url") or "").strip())
            and _has_webhook_auth(config)
        )
    if normalized == "email":
        if config.get("smtp_security") not in SMTP_SECURITY:
            return False
        try:
            port = int(config.get("smtp_port", 587))
        except (TypeError, ValueError):
            return False
        if port < 1 or port > 65535:
            return False
        return (
            _valid_email(str(config.get("email_to") or "").strip())
            and _valid_email(str(config.get("email_from") or "").strip())
            and bool(str(config.get("smtp_host") or "").strip())
        )
    return False


def _validate_discord_webhook_syntax(webhook: str) -> str:
    url = str(webhook or "").strip()
    if not url:
        raise ValueError("Discord webhook URL is required when Discord is enabled")
    parsed = urlparse(url)
    if parsed.scheme != "https" or not url.startswith("https://"):
        raise ValueError("Discord webhook URL must use HTTPS")
    if parsed.username or parsed.password or parsed.fragment or any(c in url for c in "\r\n"):
        raise ValueError("Discord webhook URL is invalid")
    hostname = (parsed.hostname or "").lower().rstrip(".")
    if hostname not in DISCORD_WEBHOOK_HOSTS:
        raise ValueError("Discord webhook URL must point to Discord")
    return url


def validate_discord_webhook_url(webhook: str) -> str:
    url = _validate_discord_webhook_syntax(webhook)
    validate_public_url(url)
    return url


_DEFAULT_VALIDATE_DISCORD_WEBHOOK_URL = validate_discord_webhook_url


def _resolve_discord_webhook_target(webhook: str) -> PinnedRequestTarget:
    if validate_discord_webhook_url is not _DEFAULT_VALIDATE_DISCORD_WEBHOOK_URL:
        url = validate_discord_webhook_url(webhook)
    else:
        url = _validate_discord_webhook_syntax(webhook)
    return resolve_pinned_target(url, allow_http=False)


def _allowed_webhook_hosts() -> set[str]:
    return parse_allowed_hosts(settings.webhook_allowed_hosts)


def _has_webhook_auth(config: dict) -> bool:
    auth_header = str(config.get("webhook_auth_header") or "").strip()
    signing_secret = str(config.get("webhook_secret") or "").strip()
    return bool(auth_header or signing_secret)


def _validate_webhook_url_syntax(webhook_url: str) -> str:
    url = str(webhook_url or "").strip()
    if not url:
        raise ValueError("Webhook URL is required when Webhook is enabled")
    if any(c in url for c in "\r\n") or any(c.isspace() for c in url):
        raise ValueError("Webhook URL is invalid")
    try:
        parsed = urlparse(url)
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Webhook URL is invalid") from exc
    if parsed.scheme != "https" or not url.lower().startswith("https://"):
        raise ValueError("Webhook URL must use HTTPS")
    if (
        not parsed.hostname
        or port == 0
        or parsed.username is not None
        or parsed.password is not None
        or "#" in url
    ):
        raise ValueError("Webhook URL is invalid")
    return url


def validate_webhook_url(
    webhook_url: str,
    allowed_hosts: set[str] | None = None,
) -> str:
    url = _validate_webhook_url_syntax(webhook_url)
    allowed = (
        _allowed_webhook_hosts()
        if allowed_hosts is None
        else parse_allowed_hosts(allowed_hosts)
    )
    resolve_pinned_target(
        url,
        allow_http=False,
        allow_allowlisted_http=False,
        allowed_hosts=allowed,
    )
    return url


_DEFAULT_VALIDATE_WEBHOOK_URL = validate_webhook_url


async def _resolve_webhook_target_async(webhook_url: str) -> PinnedRequestTarget:
    if validate_webhook_url is not _DEFAULT_VALIDATE_WEBHOOK_URL:
        url = await asyncio.to_thread(validate_webhook_url, webhook_url)
    else:
        url = _validate_webhook_url_syntax(webhook_url)
    return await resolve_pinned_target_async(
        url,
        allow_http=False,
        allow_allowlisted_http=False,
        allowed_hosts=_allowed_webhook_hosts(),
    )


def _allowed_smtp_hosts() -> set[str]:
    return parse_allowed_hosts(settings.smtp_allowed_hosts)


def _resolve_smtp_targets(
    host: str,
    *,
    port: int = 587,
    allowed_hosts: set[str] | None = None,
) -> tuple[tuple[str, ...], str]:
    cleaned = str(host or "").strip()
    if not cleaned:
        raise ValueError("SMTP host is required when email is enabled")
    if "://" in cleaned or any(c.isspace() or ord(c) < 32 or c in "/\\@?#" for c in cleaned):
        raise ValueError("SMTP host must be a hostname or IP address")
    candidate = (
        cleaned[1:-1]
        if cleaned.startswith("[") and cleaned.endswith("]")
        else cleaned
    )
    if not candidate:
        raise ValueError("SMTP host must be a hostname or IP address")
    normalized = candidate.lower().rstrip(".")
    if not normalized:
        raise ValueError("SMTP host must be a hostname or IP address")
    allowed = (
        _allowed_smtp_hosts()
        if allowed_hosts is None
        else parse_allowed_hosts(allowed_hosts)
    )
    if normalized in allowed:
        return (candidate,), normalized
    if (
        normalized in BLOCKED_HOSTS
        or normalized.endswith(".localhost")
        or normalized.endswith(".local")
    ):
        raise ValueError("SMTP host cannot target loopback, private, or local addresses")
    ip_candidate = candidate.partition("%")[0] if "%" in candidate else candidate
    try:
        ip = ipaddress.ip_address(ip_candidate)
    except ValueError:
        if ":" in candidate:
            raise ValueError("SMTP host must not include a port") from None
        try:
            resolved_ips = resolve_public_target_addresses(
                PublicTarget("https", normalized, int(port))
            )
        except ValueError as exc:
            detail = str(exc)
            if "could not be resolved" in detail:
                raise ValueError("SMTP host could not be resolved") from exc
            if "did not resolve" in detail:
                raise ValueError("SMTP host did not resolve to an address") from exc
            raise ValueError(
                "SMTP host cannot target loopback, private, or local addresses"
            ) from exc
        return resolved_ips, normalized
    if "%" in candidate:
        raise ValueError("SMTP host cannot target loopback, private, or local addresses")
    effective_ip = ip.ipv4_mapped if getattr(ip, "ipv4_mapped", None) is not None else ip
    if not effective_ip.is_global:
        raise ValueError("SMTP host cannot target loopback, private, or local addresses")
    return (str(ip),), str(ip)


def _resolve_smtp_target(
    host: str,
    *,
    port: int = 587,
    allowed_hosts: set[str] | None = None,
) -> tuple[str, str]:
    addresses, server_hostname = _resolve_smtp_targets(
        host,
        port=port,
        allowed_hosts=allowed_hosts,
    )
    return addresses[0], server_hostname


def validate_smtp_host(host: str, allowed_hosts: set[str] | None = None) -> str:
    cleaned = str(host or "").strip()
    _resolve_smtp_target(cleaned, allowed_hosts=allowed_hosts)
    return cleaned


_DEFAULT_VALIDATE_SMTP_HOST = validate_smtp_host
_STDLIB_SMTP_SSL = smtplib.SMTP_SSL


class _PinnedSMTP_SSL(smtplib.SMTP_SSL):
    def __init__(
        self,
        connect_host: str,
        port: int,
        *,
        server_hostname: str,
        timeout: float,
        context: ssl.SSLContext,
    ) -> None:
        self._tls_server_hostname = server_hostname
        super().__init__(connect_host, port, timeout=timeout, context=context)
        self._host = server_hostname

    def _get_socket(self, host, port, timeout):
        new_socket = smtplib.SMTP._get_socket(self, host, port, timeout)
        return self.context.wrap_socket(
            new_socket,
            server_hostname=self._tls_server_hostname,
        )


def _valid_email(value: str) -> bool:
    raw = str(value or "")
    if any(c in raw for c in "\r\n"):
        return False
    _name, address = parseaddr(raw)
    local, sep, domain = address.partition("@")
    return bool(sep and local and domain and not any(c.isspace() for c in address))


_ISO_WEEK_PERIOD_RE = re.compile(r"\A([0-9]{4})-W([0-9]{2})\Z")


def period_key(at: datetime | None = None, timezone_name: str = "UTC") -> str:
    at = at or datetime.now(UTC)
    try:
        local = at.astimezone(ZoneInfo(timezone_name))
    except (ZoneInfoNotFoundError, ValueError):
        local = at.astimezone(UTC)
    year, week, _ = local.isocalendar()
    return f"{year}-W{week:02d}"


def _parse_period_key(value: str | None) -> tuple[int, int] | None:
    """Parse a strict ISO-week period key (YYYY-Www, weeks 01..53) into (year, week)."""

    if not isinstance(value, str):
        return None
    match = _ISO_WEEK_PERIOD_RE.match(value)
    if not match:
        return None
    year = int(match.group(1))
    week = int(match.group(2))
    try:
        datetime.fromisocalendar(year, week, 1)
    except ValueError:
        return None
    return (year, week)


def _upsert_last_period_if_newer(key: str, connection: sqlite3.Connection) -> bool:
    """Advance digest_last_period monotonically when key is a newer valid ISO week."""

    incoming = _parse_period_key(key)
    if incoming is None:
        return False
    current_row = connection.execute(
        "SELECT value FROM settings WHERE key='digest_last_period'"
    ).fetchone()
    current_value = str(current_row[0] or "") if current_row is not None else ""
    current = _parse_period_key(current_value)
    if current is not None and incoming <= current:
        return False
    upsert_setting("digest_last_period", key, connection=connection)
    return True


def digest_is_due(values: dict | None = None, at: datetime | None = None) -> bool:
    config = digest_config(values)
    if not config["enabled"] or not config["channels"]:
        return False
    at = at or datetime.now(UTC)
    if at.tzinfo is None:
        at = at.replace(tzinfo=UTC)
    try:
        local = at.astimezone(ZoneInfo(config["timezone"]))
    except ZoneInfoNotFoundError:
        local = at.astimezone(UTC)
    hour, minute = (int(part) for part in config["time"].split(":"))
    if local.isoweekday() != config["day"] or (local.hour, local.minute) < (hour, minute):
        return False
    current_period = period_key(at, config["timezone"])
    if config["last_period"] == current_period:
        return False
    # Failed providers are retried by the scheduler, but a short backoff keeps
    # a bad webhook or unavailable SMTP host from being hammered once a minute.
    deliveries = {
        item["channel"]: item
        for item in rows(
            "SELECT channel,status,updated_at,attempts FROM notification_deliveries "
            "WHERE period_key=?",
            (current_period,),
        )
    }
    pending_channels = [
        channel
        for channel in config["channels"]
        if deliveries.get(channel, {}).get("status") != "sent"
        and int(deliveries.get(channel, {}).get("attempts") or 0)
        < MAX_DELIVERY_ATTEMPTS
    ]
    if not pending_channels:
        return False
    cooldown_deliveries = [
        deliveries[channel]
        for channel in pending_channels
        if deliveries.get(channel, {}).get("status") in {"failed", "pending"}
    ]
    for delivery in cooldown_deliveries:
        updated_at = delivery.get("updated_at")
        if not updated_at:
            continue
        try:
            updated = datetime.fromisoformat(str(updated_at))
        except ValueError:
            continue
        if updated.tzinfo is None:
            updated = updated.replace(tzinfo=UTC)
        if at - updated < timedelta(minutes=15):
            return False
    return True


def _preset_filters(preset: dict[str, object] | None) -> dict[str, object] | None:
    raw_filters = preset.get("filters") if isinstance(preset, dict) else None
    return raw_filters if isinstance(raw_filters, dict) else None


def _preset_source_id(preset_filters: dict[str, object] | None) -> int | None:
    if preset_filters is None:
        return None
    raw_source_id = preset_filters.get("source_id")
    if isinstance(raw_source_id, int) and not isinstance(raw_source_id, bool):
        return int(raw_source_id)
    return None


def _candidate_rows(
    config: dict,
    include_seen: bool = False,
    *,
    preset: dict[str, object] | None = None,
    retry_ids: Sequence[int] | None = None,
) -> list[dict]:
    """Retry the original picks in order, subject to the same safety filters."""
    if retry_ids is not None and not retry_ids:
        return []
    try:
        has_candidate_sources = bool(
            row(
                "SELECT 1 AS present FROM sqlite_master WHERE type='table' AND name='candidate_sources'"
            )
        )
    except sqlite3.OperationalError:
        has_candidate_sources = False
    enabled_clause = (
        "(COALESCE(s.enabled, 0)=1 OR EXISTS ("
        "SELECT 1 FROM candidate_sources cs "
        "JOIN sources s2 ON s2.id=cs.source_id "
        "WHERE cs.candidate_id=c.id AND s2.enabled=1"
        "))"
        if has_candidate_sources
        else "COALESCE(s.enabled, 0)=1"
    )
    query = (
        "SELECT c.*, s.name AS source_name,"
        "COALESCE(s.enabled, 0) AS source_enabled,"
        "q.metadata_confidence,"
        "q.openlibrary_work_id quality_openlibrary_work_id,"
        "q.work_id quality_work_id,"
        "q.provider quality_provider,q.provider_id AS quality_provider_id,"
        "q.isbn13 quality_isbn13,"
        "q.isbn10 quality_isbn10,"
        "COALESCE(q.isbn_verified,0) quality_isbn_verified,"
        "COALESCE(q.flags_json,'[]') AS flags_json,"
        "q.quality_status quality_status,q.audit_version quality_audit_version FROM candidates c "
        "LEFT JOIN sources s ON s.id=c.source_id "
        "JOIN candidate_quality q ON q.candidate_id=c.id "
        "WHERE c.status='recommended' AND q.quality_status='accepted' "
    )
    if retry_ids is None:
        query += f"AND c.score>=? AND {enabled_clause} "
        if not include_seen and config["only_new"]:
            query += " AND NOT EXISTS (SELECT 1 FROM digest_items d WHERE d.candidate_id=c.id)"
        query += (
            " ORDER BY c.score DESC, "
            "COALESCE((SELECT f.id FROM feedback f WHERE f.candidate_id=c.id ORDER BY f.id DESC LIMIT 1), 0) DESC, "
            "c.updated_at DESC, c.id DESC"
        )
        if is_digest_unsupported_semantic_preset(preset):
            raise ValueError(
                "Weekly digests do not support Discover saved views with semantic search queries"
            )
        raw_result = rows(query, [config["minimum_score"]])
    else:
        query += "AND c.id IN (" + ",".join("?" for _ in retry_ids) + ")"
        by_id = {int(item["id"]): item for item in rows(query, list(retry_ids))}
        raw_result = [by_id[key] for key in dict.fromkeys(retry_ids) if key in by_id]
    preset_filters = _preset_filters(preset)
    preset_source_id = _preset_source_id(preset_filters)
    if retry_ids is not None:
        # Preserve prior channel selection and source attribution even after
        # settings changes. Never substitute a different pick on a retry.
        preset_filters = None
    eligible_sources = resolve_eligible_candidate_sources(
        raw_result,
        source_id=preset_source_id,
    )
    result = [
        apply_eligible_source_attribution(dict(item), eligible_sources[int(item["id"])])
        if int(item["id"]) in eligible_sources else dict(item)
        for item in raw_result
        if retry_ids is not None or int(item["id"]) in eligible_sources
    ]
    read_rows = rows("SELECT * FROM reads")
    try:
        read_metadata = rows(
            "SELECT read_id,verified_work_id,identity_provider,identity_provider_id,identity_hash "
            "FROM read_metadata WHERE verified_work_id!=''"
        )
    except sqlite3.OperationalError as exc:
        if "no such table: read_metadata" not in str(exc).casefold():
            raise
        read_metadata = []
    projected_reads = read_identity_rows_with_current_verified_work_ids(
        read_rows, read_metadata
    )
    read_index = with_read_candidate_isbns(ReadIdentityIndex.from_reads(projected_reads))
    all_muted_series = muted_series_list()
    muted_series = [
        item for item in all_muted_series if mute_rule_mode(item) == "hide"
    ]
    label_series = [
        item for item in all_muted_series if mute_rule_mode(item) == "label"
    ]
    preset_series_mode = (
        _normalize_series_mode(str(preset_filters.get("series_mode") or ""))
        if preset_filters is not None
        else None
    )
    preset_search = (
        str(preset_filters.get("q") or "").strip()
        if preset_filters is not None
        else ""
    )
    preset_sort = (
        str(preset_filters.get("sort") or "").strip().lower()
        if preset_filters is not None
        else ""
    )
    started_series: StartedSeriesIndex | None = None
    if preset_series_mode in {"standalone", "started_series"}:
        started_series = StartedSeriesIndex.from_reads(
            projected_reads, muted_series=muted_series
        )
    series_labels_hydrated = False
    if result and (all_muted_series or preset_series_mode is not None or preset_search):
        hydrate_recommendation_series_labels(
            result,
            started_series=started_series,
        )
        series_labels_hydrated = True
    read_author_keys = read_index.read_author_keys
    publication_years_attached = False
    if (
        preset_filters is not None
        and result
        and (
            preset_filters.get("published_after") is not None
            or preset_filters.get("published_before") is not None
            or str(preset_filters.get("release_status") or "all").strip().lower()
            in {"published", "upcoming"}
        )
    ):
        try:
            with connect() as pub_con:
                attach_publication_years(pub_con, [], result)
            publication_years_attached = True
        except sqlite3.OperationalError:
            pass
    if (
        preset_filters is not None
        and result
        and (
            str(preset_filters.get("award") or "").strip()
            or str(preset_filters.get("honor_level") or "").strip()
        )
    ):
        try:
            with connect() as awards_con:
                awards_by_cid = fetch_awards_by_candidate_ids(
                    awards_con,
                    [
                        int(item["id"])
                        for item in result
                        if item.get("id") is not None
                    ],
                )
            for item in result:
                cid = int(item["id"]) if item.get("id") is not None else None
                item["awards"] = awards_by_cid.get(cid, []) if cid is not None else []
        except sqlite3.OperationalError:
            pass
    shortlist_index = WorkIdentityIndex()
    for srow in rows(
        "SELECT c.*,q.openlibrary_work_id quality_openlibrary_work_id,"
        "q.work_id quality_work_id,q.provider quality_provider,"
        "q.provider_id AS quality_provider_id,"
        "q.isbn13 quality_isbn13,q.isbn10 quality_isbn10,"
        "COALESCE(q.isbn_verified,0) quality_isbn_verified,"
        "COALESCE(q.flags_json,'[]') AS flags_json,"
        "q.quality_status quality_status,q.audit_version quality_audit_version "
        "FROM candidates c LEFT JOIN candidate_quality q ON q.candidate_id=c.id "
        "WHERE c.status IN ('saved','imported')"
    ):
        projected_srow = _projected_verified_identity_row(srow)
        s_keys = book_row_exact_and_prefix_match_keys(projected_srow)
        if not read_index.matches(projected_srow, candidate_keys=s_keys):
            shortlist_index.add_keys(*s_keys)
    decision_index = active_decision_identity_index()
    suppressed_shelf_index = suppressed_shelf_identity_index()
    all_muted_authors = muted_authors_list()
    all_muted_genres = muted_genres_list()
    muted_keys = frozenset(
        item["key"] for item in all_muted_authors if mute_rule_mode(item) == "hide"
    )
    muted_genres = frozenset(
        item["key"] for item in all_muted_genres if mute_rule_mode(item) == "hide"
    )
    label_authors = [
        item for item in all_muted_authors if mute_rule_mode(item) == "label"
    ]
    label_genres = [
        item for item in all_muted_genres if mute_rule_mode(item) == "label"
    ]
    has_personal_label_rules = bool(label_authors or label_series or label_genres)
    cw_terms = content_warning_terms_list()
    cw_mode = content_warning_mode()
    followed_keys = followed_author_keys()
    selected = []
    seen_candidates = WorkIdentityIndex()
    for item in result:
        cw_matches = matched_content_warnings(item, cw_terms) if cw_terms else []
        if (
            (muted_keys and is_book_author_muted(item, muted_keys))
            or (muted_series and is_book_series_muted(item, muted_series))
            or (muted_genres and is_book_genre_muted(item, muted_genres))
            or (cw_mode == "hide" and cw_matches)
        ):
            continue
        item["matched_content_warnings"] = cw_matches
        item["matched_personal_labels"] = (
            matched_personal_rule_labels(
                item,
                muted_authors=label_authors,
                muted_series=label_series,
                muted_genres=label_genres,
            )
            if has_personal_label_rules
            else []
        )
        projected_item = _projected_verified_identity_row(item)
        exact_keys, prefix_keys = book_row_exact_and_prefix_match_keys(projected_item)
        if (
            read_index.matches(projected_item, candidate_keys=(exact_keys, prefix_keys))
            or shortlist_index.matches_keys(exact_keys, prefix_keys)
            or decision_index.matches_keys(exact_keys, prefix_keys)
            or suppressed_shelf_index.matches_keys(exact_keys, prefix_keys)
            or seen_candidates.matches_keys(exact_keys, prefix_keys)
        ):
            continue
        if preset_filters is not None:
            raw_after = preset_filters.get("published_after")
            preset_after = (
                int(raw_after)
                if isinstance(raw_after, int) and not isinstance(raw_after, bool)
                else None
            )
            raw_before = preset_filters.get("published_before")
            preset_before = (
                int(raw_before)
                if isinstance(raw_before, int) and not isinstance(raw_before, bool)
                else None
            )
            raw_included = preset_filters.get("genres")
            if isinstance(raw_included, list):
                preset_included = [
                    str(g).strip()
                    for g in raw_included
                    if isinstance(g, str) and str(g).strip()
                ]
            else:
                legacy_genre = str(preset_filters.get("genre") or "").strip()
                preset_included = [legacy_genre] if legacy_genre else []
            raw_excluded = preset_filters.get("exclude_genres")
            preset_excluded = (
                [str(g) for g in raw_excluded if isinstance(g, str)]
                if isinstance(raw_excluded, list)
                else None
            )
            if not _matches_recommendation_filter(
                item,
                search=str(preset_filters.get("q") or "") or None,
                genres=preset_included or None,
                exclude_genres=preset_excluded,
                source_id=preset_source_id,
                published_after=preset_after,
                published_before=preset_before,
                release_status=str(preset_filters.get("release_status") or "") or None,
                length=str(preset_filters.get("length") or "") or None,
                series_mode=str(preset_filters.get("series_mode") or "") or None,
                started_series=started_series,
                author_familiarity=str(preset_filters.get("author_familiarity") or "") or None,
                read_author_keys=read_author_keys,
                followed_author_keys=followed_keys,
                award=str(preset_filters.get("award") or "") or None,
                honor_level=str(preset_filters.get("honor_level") or "") or None,
            ):
                continue
        selected.append(item)
        seen_candidates.add_keys(exact_keys, prefix_keys)
        if (
            retry_ids is None
            and preset_sort not in {"release_asc", "contrast", "neutral"}
            and len(selected) >= config["maximum_books"]
        ):
            break
    if preset_sort == "release_asc":
        selected.sort(key=release_date_sort_key)
        selected = selected[: config["maximum_books"]]
    elif preset_sort == "contrast":
        if selected:
            if not series_labels_hydrated:
                hydrate_recommendation_series_labels(
                    selected,
                    started_series=started_series,
                )
            if not publication_years_attached:
                try:
                    with connect() as pub_con:
                        attach_publication_years(pub_con, [], selected)
                except sqlite3.OperationalError:
                    pass
            contrast_reads = load_contrast_read_rows()
            try:
                with connect() as vector_con:
                    cached_vectors = load_cached_candidate_vectors(selected, vector_con)
            except sqlite3.OperationalError:
                # Older or unavailable caches must not prevent digest delivery.
                cached_vectors = None
            selected = rank_contrast_recommendations(
                selected,
                contrast_reads,
                cached_vectors=cached_vectors,
                slate_size=config["maximum_books"],
            )[: config["maximum_books"]]
    elif preset_sort == "neutral":
        if selected:
            if not publication_years_attached:
                try:
                    with connect() as pub_con:
                        attach_publication_years(pub_con, [], selected)
                except sqlite3.OperationalError:
                    pass
            selected = rank_neutral_recommendations(
                selected,
                search=preset_search or None,
            )[: config["maximum_books"]]
    result = selected
    for item in result:
        try:
            item["genres"] = json.loads(item.get("genres") or "[]")
        except (TypeError, json.JSONDecodeError):
            item["genres"] = []
        raw_explanation_value = item.get("explanation")
        if isinstance(raw_explanation_value, list):
            raw_explanation = raw_explanation_value
        else:
            try:
                raw_explanation = json.loads(raw_explanation_value or "[]")
            except (TypeError, json.JSONDecodeError):
                raw_explanation = []
        from .ranking import normalize_explanation_items

        item["explanation"] = normalize_explanation_items(
            raw_explanation,
            genres=item["genres"],
            author=item.get("author"),
            release_date=item.get("release_date"),
        )
    return result


def _preview_resurfaced_quote(config: dict) -> dict | None:
    if not config.get("include_quote_resurface"):
        return None
    with connect() as con:
        selected, _ = select_resurfaced_quote(con)
    return selected


_DEADLINE_KIND_ORDER = {
    "hold_pickup": 0,
    "loan_due": 1,
    "deferral_wakeup": 2,
}


def _digest_today(config: dict) -> date:
    timezone_name = str(config.get("timezone") or "UTC").strip() or "UTC"
    try:
        zone = ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        zone = ZoneInfo("UTC")
    return datetime.now(zone).date()


def _upcoming_deadlines(
    config: dict,
    *,
    today: date | None = None,
) -> list[dict]:
    if not config.get("include_deadlines"):
        return []
    reference_day = today or _digest_today(config)
    lookahead_days = _int(config.get("deadline_lookahead_days"), 14, 1, 90)
    cutoff_day = reference_day + timedelta(days=lookahead_days)

    with connect() as con:
        loan_rows = fetch_active_loan_due_rows(con)
        hold_rows = fetch_active_hold_pickup_rows(con)
        deferral_rows = fetch_pending_deferral_rows(con)

    deadlines: list[dict] = []

    for entry in loan_rows:
        due_day = parse_iso_calendar_day(entry.get("due_at"))
        if due_day is None or due_day > cutoff_day:
            continue
        days_until = (due_day - reference_day).days
        deadlines.append(
            {
                "kind": "loan_due",
                "id": int(entry["id"]),
                "title": str(entry.get("title") or "Untitled book"),
                "author": str(entry.get("author") or ""),
                "date": due_day.isoformat(),
                "days_until": days_until,
                "overdue": days_until < 0,
                "counterparty": str(entry.get("counterparty") or "").strip() or None,
                "direction": str(entry.get("direction") or "").strip().lower() or None,
                "hold_status": None,
            }
        )

    for entry in hold_rows:
        expires_day = parse_iso_calendar_day(entry.get("pickup_expires_at"))
        if expires_day is None or expires_day > cutoff_day:
            continue
        days_until = (expires_day - reference_day).days
        deadlines.append(
            {
                "kind": "hold_pickup",
                "id": int(entry["id"]),
                "title": str(entry.get("title") or "Untitled book"),
                "author": str(entry.get("author") or ""),
                "date": expires_day.isoformat(),
                "days_until": days_until,
                "overdue": days_until < 0,
                "counterparty": str(entry.get("counterparty") or "").strip() or None,
                "direction": "hold",
                "hold_status": str(entry.get("hold_status") or "").strip().lower() or None,
            }
        )

    for entry in deferral_rows:
        defer_day = parse_iso_calendar_day(entry.get("defer_until"))
        if defer_day is None or defer_day > cutoff_day:
            continue
        days_until = (defer_day - reference_day).days
        deadlines.append(
            {
                "kind": "deferral_wakeup",
                "id": int(entry["id"]),
                "title": str(entry.get("title") or "Untitled book"),
                "author": str(entry.get("author") or ""),
                "date": defer_day.isoformat(),
                "days_until": days_until,
                "overdue": days_until < 0,
                "counterparty": None,
                "direction": None,
                "hold_status": None,
            }
        )

    deadlines.sort(
        key=lambda item: (
            not item["overdue"],
            item["date"],
            _DEADLINE_KIND_ORDER.get(str(item["kind"]), 9),
            str(item["title"]).casefold(),
            int(item["id"]),
        )
    )
    return deadlines


MAX_DIGEST_ANNIVERSARIES = 10


def _reading_anniversaries(
    config: dict,
    *,
    today: date | None = None,
) -> list[dict]:
    if not config.get("include_reading_anniversaries"):
        return []
    reference_day = today or _digest_today(config)
    with connect() as con:
        return fetch_reading_anniversaries(
            con,
            reference_date=reference_day,
            window="week",
        )[:MAX_DIGEST_ANNIVERSARIES]


def digest_preview(values: dict | None = None) -> dict:
    config = digest_config(values)
    preset, preset_missing = resolve_digest_filter_preset(config, values=values)
    items = _candidate_rows(config, preset=preset)
    resurfaced_quote = _preview_resurfaced_quote(config)
    upcoming_deadlines = _upcoming_deadlines(config)
    reading_anniversaries = _reading_anniversaries(config)
    return {
        "period": period_key(timezone_name=config["timezone"]),
        "items": items,
        "count": len(items),
        "channels": config["channels"],
        "minimum_score": config["minimum_score"],
        "maximum_books": config["maximum_books"],
        "filter_preset_id": config["filter_preset_id"],
        "filter_preset_name": str(preset["name"]) if preset else None,
        "filter_preset_missing": preset_missing,
        "include_quote_resurface": config["include_quote_resurface"],
        "resurfaced_quote": resurfaced_quote,
        "include_deadlines": config["include_deadlines"],
        "deadline_lookahead_days": config["deadline_lookahead_days"],
        "upcoming_deadlines": upcoming_deadlines,
        "include_reading_anniversaries": config["include_reading_anniversaries"],
        "reading_anniversaries": reading_anniversaries,
    }


def _link(config: dict, key: str) -> str:
    # Keep the public link intentionally simple. The period is useful for
    # support/debugging, while the boolean digest flag activates the review
    # affordance in the Svelte app.
    return f"{config['app_url']}?view=discover&digest=1&digest_period={quote(key)}"


def _select_digest_reason(item: dict) -> str:
    from .ranking import is_caveat_explanation, normalize_explanation_items

    normalized = normalize_explanation_items(
        item.get("explanation") or [],
        genres=item.get("genres"),
        author=item.get("author"),
        release_date=item.get("release_date"),
    )
    positive_matches = [
        text
        for text in normalized
        if not is_caveat_explanation(text)
        and not text.casefold().startswith("from ")
        and not text.casefold().startswith("moved up ")
    ]
    if positive_matches:
        return positive_matches[0]
    source_matches = [
        text for text in normalized if text.casefold().startswith("from ")
    ]
    if source_matches:
        return source_matches[0]
    source_name = str(item.get("source_name") or "").strip()
    if source_name:
        return f"From {source_name}"
    return ""


def _normalized_matched_warnings(item: dict) -> list[str]:
    raw_warnings = item.get("matched_content_warnings")
    if not isinstance(raw_warnings, (list, tuple)):
        return []
    return [text for value in raw_warnings if (text := str(value).strip())]


def _normalized_matched_personal_labels(item: dict) -> list[dict[str, str]]:
    raw_labels = item.get("matched_personal_labels")
    if not isinstance(raw_labels, (list, tuple)):
        return []
    normalized: list[dict[str, str]] = []
    for entry in raw_labels:
        if not isinstance(entry, Mapping):
            continue
        kind = str(entry.get("kind") or "").strip()
        key = str(entry.get("key") or "").strip()
        name = str(entry.get("name") or "").strip()
        label = str(entry.get("label") or "").strip() or name or key
        if not label:
            continue
        normalized.append(
            {
                "kind": kind,
                "key": key,
                "name": name,
                "label": label,
            }
        )
    return normalized


def _normalized_personal_label_texts(item: dict) -> list[str]:
    raw_labels = item.get("matched_personal_labels")
    if not isinstance(raw_labels, (list, tuple)):
        return []
    labels: list[str] = []
    seen: set[str] = set()
    for entry in raw_labels:
        if isinstance(entry, Mapping):
            text = str(
                entry.get("label") or entry.get("name") or entry.get("key") or ""
            ).strip()
        elif isinstance(entry, str):
            text = entry.strip()
        else:
            continue
        if not text:
            continue
        folded = text.casefold()
        if folded in seen:
            continue
        seen.add(folded)
        labels.append(text)
    return labels


def _resurfaced_quote_parts(
    resurfaced_quote: Mapping[str, object] | None,
) -> tuple[str, str, str] | None:
    """Return the quote's ``(text, attribution, note)``, or ``None`` without a quote."""

    if not isinstance(resurfaced_quote, Mapping):
        return None
    quote_text = str(resurfaced_quote.get("quote_text") or "").strip()
    if not quote_text:
        return None
    book_title = str(resurfaced_quote.get("book_title") or "").strip()
    book_author = str(resurfaced_quote.get("book_author") or "").strip()
    raw_loc_type = resurfaced_quote.get("location_type")
    raw_loc_value = resurfaced_quote.get("location_value")
    location_label = format_quote_location(
        str(raw_loc_type) if raw_loc_type is not None else None,
        str(raw_loc_value) if raw_loc_value is not None else None,
    )
    note = str(resurfaced_quote.get("note") or "").strip()

    attribution_parts = [part for part in (book_title, book_author) if part]
    attribution = " — ".join(attribution_parts)
    if location_label:
        attribution = f"{attribution} ({location_label})" if attribution else location_label
    return quote_text, attribution, note


def _format_resurfaced_quote_lines(
    resurfaced_quote: Mapping[str, object] | None,
) -> list[str]:
    parts = _resurfaced_quote_parts(resurfaced_quote)
    if parts is None:
        return []
    quote_text, attribution, note = parts
    quote_lines = ["", "From your saved quotes", f"“{quote_text}”"]
    if attribution:
        quote_lines.append(f"— {attribution}")
    if note:
        quote_lines.append(f"Note: {note}")
    return quote_lines


def _deadline_kind_label(deadline: Mapping[str, object]) -> str:
    kind = str(deadline.get("kind") or "")
    direction = str(deadline.get("direction") or "")
    if kind == "loan_due":
        return "Lent book due" if direction == "lent" else "Loan due"
    if kind == "hold_pickup":
        return "Hold pickup expires"
    if kind == "deferral_wakeup":
        return "Snoozed book wakes"
    return "Reading deadline"


def _format_deadline_line(deadline: Mapping[str, object]) -> str:
    prefix = "[OVERDUE] " if bool(deadline.get("overdue")) else ""
    kind_label = _deadline_kind_label(deadline)
    title = str(deadline.get("title") or "Untitled book")
    author = str(deadline.get("author") or "").strip()
    date_str = str(deadline.get("date") or "").strip()
    counterparty = str(deadline.get("counterparty") or "").strip()
    book_label = f"{title} — {author}" if author else title
    meta_parts = [kind_label]
    if date_str:
        meta_parts.append(date_str)
    if counterparty:
        meta_parts.append(counterparty)
    return f"• {prefix}{book_label} ({' · '.join(meta_parts)})"


def _format_deadlines_lines(
    upcoming_deadlines: Sequence[Mapping[str, object]],
    *,
    max_items: int | None = None,
) -> list[str]:
    if not upcoming_deadlines:
        return []
    visible = (
        list(upcoming_deadlines[:max_items])
        if max_items is not None
        else list(upcoming_deadlines)
    )
    remaining = len(upcoming_deadlines) - len(visible)
    deadline_lines = ["Upcoming deadlines"]
    deadline_lines.extend(_format_deadline_line(item) for item in visible)
    if remaining > 0:
        deadline_lines.append(
            f"… and {remaining} more upcoming deadline{'s' if remaining != 1 else ''}"
        )
    return deadline_lines


def _format_anniversary_line(entry: Mapping[str, object]) -> str:
    title = str(entry.get("title") or "Untitled book")
    author = str(entry.get("author") or "").strip()
    raw_years = entry.get("years_ago")
    years_ago = int(raw_years) if isinstance(raw_years, (int, float)) else 0
    raw_rating = entry.get("rating")
    rating = float(raw_rating) if isinstance(raw_rating, (int, float)) else None
    excerpt = str(entry.get("review_excerpt") or "").strip()

    book_label = f"{title} — {author}" if author else title
    meta_parts: list[str] = []
    if years_ago > 0:
        meta_parts.append(f"{years_ago} year{'s' if years_ago != 1 else ''} ago")
    if rating is not None:
        meta_parts.append(f"{rating:g}/5")
    meta = f" ({' · '.join(meta_parts)})" if meta_parts else ""
    excerpt_suffix = f" — “{excerpt}”" if excerpt else ""
    return f"• {book_label}{meta}{excerpt_suffix}"


def _format_anniversaries_lines(
    reading_anniversaries: Sequence[Mapping[str, object]],
    *,
    max_items: int | None = None,
) -> list[str]:
    if not reading_anniversaries:
        return []
    visible = (
        list(reading_anniversaries[:max_items])
        if max_items is not None
        else list(reading_anniversaries)
    )
    remaining = len(reading_anniversaries) - len(visible)
    anniversary_lines = ["On this week in your reading history"]
    anniversary_lines.extend(_format_anniversary_line(item) for item in visible)
    if remaining > 0:
        anniversary_lines.append(
            f"… and {remaining} more reading anniversar{'y' if remaining == 1 else 'ies'}"
        )
    return anniversary_lines


def _lines(
    items: list[dict],
    config: dict,
    key: str,
    test: bool = False,
    *,
    preset_name: str | None = None,
    resurfaced_quote: Mapping[str, object] | None = None,
    upcoming_deadlines: Sequence[Mapping[str, object]] = (),
    max_deadlines: int | None = None,
    reading_anniversaries: Sequence[Mapping[str, object]] = (),
    max_anniversaries: int | None = None,
) -> str:
    if test:
        return (
            "Bookward weekly digest test\n\n"
            "This is a test notification. Your digest channel is configured correctly.\n"
            f"Open Bookward: {config['app_url']}"
        )
    if not items and upcoming_deadlines:
        heading = f"Bookward · upcoming deadlines ({key})"
    elif preset_name:
        heading = f"Bookward · {preset_name} ({key})"
    else:
        heading = f"Bookward · new recommendations ({key})"
    lines = [heading, ""]
    for item in items:
        selected_reason = _select_digest_reason(item)
        reason = f" — {selected_reason}" if selected_reason else ""
        personal_labels = _normalized_personal_label_texts(item)
        personal_label_text = (
            f" [Labels: {', '.join(personal_labels)}]" if personal_labels else ""
        )
        warnings = _normalized_matched_warnings(item)
        warning_label = (
            f" [Content warnings: {', '.join(warnings)}]" if warnings else ""
        )
        lines.append(
            f"• {item['title']} — {item['author']} (ranking score {float(item['score']):.0f}){reason}{personal_label_text}{warning_label}"
        )
    if upcoming_deadlines:
        if items:
            lines.append("")
        lines.extend(
            _format_deadlines_lines(upcoming_deadlines, max_items=max_deadlines)
        )
    if reading_anniversaries:
        if items or upcoming_deadlines:
            lines.append("")
        lines.extend(
            _format_anniversaries_lines(
                reading_anniversaries,
                max_items=max_anniversaries,
            )
        )
    if resurfaced_quote:
        lines.extend(_format_resurfaced_quote_lines(resurfaced_quote))
    if not items and upcoming_deadlines:
        lines += ["", f"Review your reading deadlines in Bookward: {_link(config, key)}"]
    else:
        lines += ["", f"Review and shortlist these books in Bookward: {_link(config, key)}"]
    return "\n".join(lines)


def _email_html(
    items: list[dict],
    config: dict,
    key: str,
    test: bool = False,
    *,
    preset_name: str | None = None,
    resurfaced_quote: Mapping[str, object] | None = None,
    upcoming_deadlines: Sequence[Mapping[str, object]] = (),
    reading_anniversaries: Sequence[Mapping[str, object]] = (),
) -> str:
    if test:
        return render_digest_email(
            heading="Your digest email works",
            intro="This is a test notification. Your digest channel is configured correctly.",
            period="",
            button_label="Open Bookward",
            link=config["app_url"],
        )
    count = len(items)
    deadline_count = len(upcoming_deadlines)
    year, week = key.split("-W")
    if count == 0 and deadline_count > 0:
        overdue_count = sum(1 for item in upcoming_deadlines if bool(item.get("overdue")))
        titles = [str(item.get("title") or "Untitled book") for item in upcoming_deadlines[:2]]
        remaining = deadline_count - len(titles)
        if remaining > 0:
            titles_text = f"{', '.join(titles)} and {remaining} more."
        else:
            titles_text = f"{' and '.join(titles)}."
        intro = (
            f"{overdue_count} overdue. {titles_text}"
            if overdue_count > 0
            else titles_text
        )
        return render_digest_email(
            heading=f"{deadline_count} upcoming reading deadline{'s' if deadline_count != 1 else ''}",
            intro=intro,
            period=f"Week {int(week)}, {year}",
            button_label="Open Bookward",
            link=_link(config, key),
            books=[],
            quote=_resurfaced_quote_parts(resurfaced_quote),
            deadlines=upcoming_deadlines,
            anniversaries=reading_anniversaries,
        )
    titles = [str(item["title"]) for item in items[:2]]
    remaining = count - len(titles)
    if remaining:
        intro = f"{', '.join(titles)} and {remaining} more."
    else:
        intro = f"{' and '.join(titles)}."
    return render_digest_email(
        heading=f"{count} new book{'s' if count != 1 else ''} for you",
        intro=f"From your {preset_name} view: {intro}" if preset_name else intro,
        period=f"Week {int(week)}, {year}",
        button_label="Review your picks",
        link=_link(config, key),
        books=[
            {
                **item,
                "reason": _select_digest_reason(item),
                "labels": _normalized_personal_label_texts(item),
                "warnings": _normalized_matched_warnings(item),
            }
            for item in items
        ],
        quote=_resurfaced_quote_parts(resurfaced_quote),
        deadlines=upcoming_deadlines,
        anniversaries=reading_anniversaries,
    )


def _discord_payload(
    items: list[dict],
    config: dict,
    key: str,
    test=False,
    *,
    preset_name: str | None = None,
    resurfaced_quote: Mapping[str, object] | None = None,
    upcoming_deadlines: Sequence[Mapping[str, object]] = (),
    reading_anniversaries: Sequence[Mapping[str, object]] = (),
) -> dict:
    max_anniversaries: int | None = None
    content = _lines(
        items,
        config,
        key,
        test,
        preset_name=preset_name,
        resurfaced_quote=resurfaced_quote,
        upcoming_deadlines=upcoming_deadlines,
        reading_anniversaries=reading_anniversaries,
    )
    # Discord rejects content over 2,000 characters. When anniversaries or
    # deadlines push the message past the budget, reduce rendered rows cleanly
    # first before falling back to the hard 1,990-character guard.
    if len(content) > 1990 and reading_anniversaries:
        for cap in range(len(reading_anniversaries) - 1, -1, -1):
            candidate_content = _lines(
                items,
                config,
                key,
                test,
                preset_name=preset_name,
                resurfaced_quote=resurfaced_quote,
                upcoming_deadlines=upcoming_deadlines,
                reading_anniversaries=reading_anniversaries,
                max_anniversaries=cap,
            )
            max_anniversaries = cap
            content = candidate_content
            if len(content) <= 1990:
                break
    if len(content) > 1990 and upcoming_deadlines:
        for cap in range(len(upcoming_deadlines) - 1, 0, -1):
            candidate_content = _lines(
                items,
                config,
                key,
                test,
                preset_name=preset_name,
                resurfaced_quote=resurfaced_quote,
                upcoming_deadlines=upcoming_deadlines,
                max_deadlines=cap,
                reading_anniversaries=reading_anniversaries,
                max_anniversaries=max_anniversaries,
            )
            if len(candidate_content) <= 1990:
                content = candidate_content
                break
        else:
            content = _lines(
                items,
                config,
                key,
                test,
                preset_name=preset_name,
                resurfaced_quote=resurfaced_quote,
                upcoming_deadlines=upcoming_deadlines,
                max_deadlines=0,
                reading_anniversaries=reading_anniversaries,
                max_anniversaries=max_anniversaries,
            )
    return {"username": "Bookward", "content": content[:1990], "allowed_mentions": {"parse": []}}


def _format_webhook_request_error(
    prefix: str,
    exc: Exception,
    target: PinnedRequestTarget,
    *,
    secrets: Sequence[str] = (),
) -> str:
    raw_detail = str(exc or "").strip()
    if not raw_detail or raw_detail == "Request failed":
        detail = type(exc).__name__
    else:
        detail = raw_detail

    path_candidates: set[str] = set()
    raw_path_bytes = getattr(target.original, "raw_path", b"") or b""
    raw_path_only = raw_path_bytes.split(b"?", 1)[0].decode("ascii", errors="ignore")
    for candidate in (
        target.original.path,
        target.original.path.rstrip("/"),
        raw_path_only,
        raw_path_only.rstrip("/"),
    ):
        if candidate and candidate != "/":
            path_candidates.add(candidate)
    for path_secret in sorted(path_candidates, key=len, reverse=True):
        detail = detail.replace(path_secret, "/[redacted]")

    secret_candidates: set[str] = set()
    for secret in secrets:
        if not secret:
            continue
        secret_candidates.add(secret)
        stripped = secret.strip()
        if stripped:
            secret_candidates.add(stripped)
            parts = stripped.split(None, 1)
            if len(parts) == 2 and len(parts[1].strip()) >= 4:
                secret_candidates.add(parts[1].strip())
    for secret_value in sorted(secret_candidates, key=len, reverse=True):
        detail = detail.replace(secret_value, "[redacted]")

    addresses: list[str] = []
    for addr in (*target.addresses, target.address):
        if addr and addr not in addresses:
            addresses.append(addr)
    for addr in addresses:
        detail = sanitize_pinned_error_message(
            detail,
            address=addr,
            hostname=target.hostname,
            limit=max(400, len(detail) + 64),
        )

    detail = safe_error_message(detail).strip()
    if not detail or detail == "Request failed":
        detail = type(exc).__name__
    if not detail:
        return prefix
    return safe_error_message(f"{prefix}: {detail}")


async def _send_discord(config: dict, payload: dict) -> str:
    target = await asyncio.to_thread(
        _resolve_discord_webhook_target,
        config.get("discord_webhook_url", ""),
    )
    try:
        async with httpx.AsyncClient(
            timeout=15,
            follow_redirects=False,
            trust_env=False,
        ) as client:
            # Enforce this at delivery too, including retries of old payloads.
            await send_pinned_bytes_async(
                "POST",
                target,
                client=client,
                json={
                    **payload,
                    "allowed_mentions": {"parse": []},
                },
                max_bytes=settings.discord_max_bytes,
                size_error="Discord webhook response is too large",
            )
    except httpx.HTTPStatusError as exc:
        raise RuntimeError(f"Discord webhook returned HTTP {exc.response.status_code}") from exc
    except (httpx.HTTPError, ValueError) as exc:
        raise RuntimeError(
            _format_webhook_request_error(
                "Discord webhook request failed",
                exc,
                target,
            )
        ) from exc
    return "discord webhook"


def _webhook_title(
    items: list[dict],
    test: bool = False,
    *,
    preset_name: str | None = None,
    upcoming_deadlines: Sequence[Mapping[str, object]] = (),
) -> str:
    if test:
        return "Bookward weekly digest test"
    count = len(items)
    if count == 0 and upcoming_deadlines:
        deadline_count = len(upcoming_deadlines)
        return (
            f"Bookward: {deadline_count} upcoming reading "
            f"deadline{'s' if deadline_count != 1 else ''}"
        )
    if preset_name:
        return (
            f"Bookward ({preset_name}): {count} new book "
            f"recommendation{'s' if count != 1 else ''}"
        )
    return f"Bookward: {count} new book recommendation{'s' if count != 1 else ''}"


def _webhook_payload(
    items: list[dict],
    config: dict,
    key: str,
    test: bool = False,
    *,
    preset_name: str | None = None,
    resurfaced_quote: Mapping[str, object] | None = None,
    upcoming_deadlines: Sequence[Mapping[str, object]] = (),
    reading_anniversaries: Sequence[Mapping[str, object]] = (),
) -> dict:
    fmt = str(config.get("webhook_format") or "json").strip().lower()
    if fmt not in WEBHOOK_FORMATS:
        fmt = "json"
    title = _webhook_title(
        items,
        test=test,
        preset_name=preset_name,
        upcoming_deadlines=upcoming_deadlines,
    )
    if fmt == "text":
        return {
            "format": "text",
            "title": title,
            "body": _lines(
                items,
                config,
                key,
                test,
                preset_name=preset_name,
                resurfaced_quote=resurfaced_quote,
                upcoming_deadlines=upcoming_deadlines,
                reading_anniversaries=reading_anniversaries,
            ),
        }
    body: dict = {
        "event": "digest.test" if test else "digest.weekly",
        "period": key,
        "generated_at": datetime.now(UTC).isoformat(),
        "app_url": config["app_url"],
        "review_url": config["app_url"] if test else _link(config, key),
        "count": len(items),
        "books": [
            {
                "id": int(item["id"]),
                "title": item["title"],
                "author": item["author"],
                "score": round(float(item["score"]), 2),
                "reason": _select_digest_reason(item),
                "source_name": str(item.get("source_name") or ""),
                "release_date": item.get("release_date") or "",
                "genres": item.get("genres") or [],
                "matched_content_warnings": _normalized_matched_warnings(item),
                "matched_personal_labels": _normalized_matched_personal_labels(item),
            }
            for item in items
        ],
    }
    if not test and preset_name:
        body["filter_preset_id"] = config.get("filter_preset_id") or ""
        body["filter_preset_name"] = preset_name
    if not test and upcoming_deadlines:
        body["upcoming_deadlines"] = [
            {
                "kind": str(deadline.get("kind") or ""),
                "id": int(str(deadline.get("id") or 0)),
                "title": str(deadline.get("title") or ""),
                "author": str(deadline.get("author") or ""),
                "date": str(deadline.get("date") or ""),
                "days_until": int(str(deadline.get("days_until") or 0)),
                "overdue": bool(deadline.get("overdue")),
                "counterparty": deadline.get("counterparty"),
                "direction": deadline.get("direction"),
                "hold_status": deadline.get("hold_status"),
            }
            for deadline in upcoming_deadlines
        ]
    if not test and reading_anniversaries:
        body["reading_anniversaries"] = [
            {
                "completion_id": int(str(entry.get("completion_id") or 0)),
                "read_id": int(str(entry.get("read_id") or 0)),
                "title": str(entry.get("title") or ""),
                "author": str(entry.get("author") or ""),
                "read_at": str(entry.get("read_at") or ""),
                "anniversary_date": str(entry.get("anniversary_date") or ""),
                "day_offset": int(str(entry.get("day_offset") or 0)),
                "years_ago": int(str(entry.get("years_ago") or 0)),
                "rating": (
                    float(entry["rating"])
                    if isinstance(entry.get("rating"), (int, float))
                    else None
                ),
                "review_excerpt": str(entry.get("review_excerpt") or ""),
            }
            for entry in reading_anniversaries
        ]
    if not test and isinstance(resurfaced_quote, Mapping):
        quote_text = str(resurfaced_quote.get("quote_text") or "").strip()
        if quote_text:
            body["resurfaced_quote"] = {
                "id": int(resurfaced_quote["id"]),
                "read_id": int(resurfaced_quote["read_id"]),
                "quote_text": quote_text,
                "book_title": str(resurfaced_quote.get("book_title") or ""),
                "book_author": str(resurfaced_quote.get("book_author") or ""),
                "location_type": resurfaced_quote.get("location_type"),
                "location_value": resurfaced_quote.get("location_value"),
                "note": str(resurfaced_quote.get("note") or ""),
            }
    if test:
        body["message"] = _lines([], config, key, True)
    return {
        "format": "json",
        "title": title,
        "body": body,
    }


def _sign_webhook_body(secret: str, body_bytes: bytes) -> str:
    digest = hmac.new(secret.encode("utf-8"), body_bytes, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


async def _send_webhook(config: dict, payload: dict) -> str:
    raw_auth_header = str(config.get("webhook_auth_header") or "")
    if any(c in raw_auth_header for c in "\r\n"):
        raise ValueError("Webhook authorization header must not contain newlines")
    auth_header = raw_auth_header.strip()
    signing_secret = str(config.get("webhook_secret") or "")
    if not auth_header and not signing_secret.strip():
        raise ValueError("Webhook requires an authorization header or signing secret")
    target = await _resolve_webhook_target_async(config.get("webhook_url", ""))
    fmt = str(payload.get("format") or config.get("webhook_format") or "json").strip().lower()
    if fmt not in WEBHOOK_FORMATS:
        fmt = "json"
    headers: dict[str, str] = {}
    if fmt == "text":
        body_text = str(payload.get("body") or "")
        body_bytes = body_text.encode("utf-8")
        headers["Content-Type"] = "text/plain; charset=utf-8"
        raw_title = str(payload.get("title") or "Bookward weekly digest").strip()
        ascii_title = raw_title.encode("ascii", errors="ignore").decode("ascii").strip()
        if ascii_title and not any(c in ascii_title for c in "\r\n"):
            headers["Title"] = ascii_title
    else:
        body_obj = (
            payload.get("body")
            if isinstance(payload, dict) and "body" in payload
            else payload
        )
        body_bytes = json.dumps(
            body_obj, separators=(",", ":"), ensure_ascii=False
        ).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    if auth_header:
        headers["Authorization"] = auth_header
    if signing_secret.strip():
        headers["X-Bookward-Signature-256"] = _sign_webhook_body(
            signing_secret, body_bytes
        )
    try:
        async with httpx.AsyncClient(
            timeout=15,
            follow_redirects=False,
            trust_env=False,
        ) as client:
            await send_pinned_bytes_async(
                "POST",
                target,
                client=client,
                content=body_bytes,
                headers=headers,
                max_bytes=settings.webhook_max_bytes,
                size_error="Webhook response is too large",
            )
    except httpx.HTTPStatusError as exc:
        raise RuntimeError(f"Webhook returned HTTP {exc.response.status_code}") from exc
    except (httpx.HTTPError, ValueError) as exc:
        raise RuntimeError(
            _format_webhook_request_error(
                "Webhook request failed",
                exc,
                target,
                secrets=(auth_header, signing_secret),
            )
        ) from exc
    return "Webhook"


def _smtp_send(config: dict, subject: str, body: str, html: str | None = None) -> str:
    raw_host = config.get("smtp_host", "")
    port = int(config["smtp_port"])
    if validate_smtp_host is not _DEFAULT_VALIDATE_SMTP_HOST:
        raw_host = validate_smtp_host(raw_host)
    connect_hosts, server_hostname = _resolve_smtp_targets(raw_host, port=port)
    security_mode = config["smtp_security"]
    context = ssl.create_default_context()
    attempts = connect_hosts[:PINNED_MAX_CONNECT_ATTEMPTS]
    connect_start = time.monotonic()
    deadline = connect_start + SMTP_TIMEOUT_SECONDS
    client = None
    last_failure: tuple[OSError, str] | None = None

    def _raise_smtp_error(exc: OSError, failed_host: str) -> None:
        if failed_host != server_hostname:
            sanitized = sanitize_pinned_error_message(
                exc,
                address=failed_host,
                hostname=server_hostname,
            )
            try:
                rewritten = type(exc)(sanitized)
            except TypeError:
                rewritten = OSError(sanitized)
            raise rewritten from None
        raise exc

    for index, connect_host in enumerate(attempts):
        attempt_timeout = pinned_attempt_connect_timeout(
            deadline,
            remaining_attempts=len(attempts) - index,
            now=connect_start if index == 0 else None,
        )
        if attempt_timeout is not None and attempt_timeout <= 0:
            if last_failure is not None:
                _raise_smtp_error(last_failure[0], last_failure[1])
            attempt_timeout = SMTP_TIMEOUT_SECONDS
        elif attempt_timeout is None:
            attempt_timeout = SMTP_TIMEOUT_SECONDS
        try:
            if security_mode == "ssl":
                if smtplib.SMTP_SSL is _STDLIB_SMTP_SSL and connect_host != server_hostname:
                    client = _PinnedSMTP_SSL(
                        connect_host,
                        port,
                        server_hostname=server_hostname,
                        timeout=attempt_timeout,
                        context=context,
                    )
                else:
                    client = smtplib.SMTP_SSL(
                        connect_host,
                        port,
                        timeout=attempt_timeout,
                        context=context,
                    )
                    client._host = server_hostname
            else:
                client = smtplib.SMTP(connect_host, port, timeout=attempt_timeout)
                client._host = server_hostname
            break
        except OSError as exc:
            can_retry = (
                not isinstance(exc, ssl.SSLError)
                and index + 1 < len(attempts)
                and time.monotonic() < deadline
            )
            if can_retry:
                last_failure = (exc, connect_host)
                continue
            _raise_smtp_error(exc, connect_host)
    assert client is not None
    with client:
        client.timeout = SMTP_TIMEOUT_SECONDS
        sock = getattr(client, "sock", None)
        if sock is not None and hasattr(sock, "settimeout"):
            sock.settimeout(SMTP_TIMEOUT_SECONDS)
        client.ehlo()
        if security_mode == "starttls":
            client.starttls(context=context)
            client.ehlo()
        if config["smtp_username"]:
            client.login(config["smtp_username"], config["smtp_password"])
        message = EmailMessage()
        message["From"] = config["email_from"]
        message["To"] = config["email_to"]
        message["Subject"] = subject
        message["Date"] = formatdate(localtime=False)
        message.set_content(body)
        if html:
            message.add_alternative(html, subtype="html")
        client.send_message(message)
    return config["email_to"]


async def _send_email(config: dict, subject: str, body: str, html: str | None = None) -> str:
    return await asyncio.to_thread(_smtp_send, config, subject, body, html)


_DELIVERY_PAYLOAD_RESURFACED_QUOTE_ID_KEY = "_resurfaced_quote_id"
_DELIVERY_PICKS_KEY = "_digest_picks_v1"


def _pick_fingerprint(item: Mapping) -> str:
    # SQLite can reuse a deleted candidate's ID. Do not substitute another
    # work or resend stale rendered text after a title/author correction.
    identity = [int(item["id"]), item["title"], item["author"]]
    return hashlib.sha256(json.dumps(identity).encode()).hexdigest()


def _matching_picks(items: list[dict], stored: dict) -> list[dict]:
    if _DELIVERY_PICKS_KEY not in stored:
        return items  # Older deliveries only recorded candidate IDs.
    keys = stored[_DELIVERY_PICKS_KEY]
    if not isinstance(keys, list) or not all(isinstance(value, str) for value in keys):
        return []
    allowed = set(keys)
    return [item for item in items if _pick_fingerprint(item) in allowed]


def _delivery_candidate_ids(raw: object) -> list[int] | None:
    """Keep a valid deadline-only delivery distinct from a damaged pick list."""
    if not isinstance(raw, str):
        return None
    try:
        ids = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(ids, list) or any(
        type(value) is not int or not 0 < value <= 2**63 - 1 for value in ids
    ):
        return None
    return ids


def _stored_delivery_payload(
    payload: dict,
    resurfaced_quote_id: int | None,
    items: Sequence[dict] = (),
) -> dict:
    stored = dict(payload)
    if items:
        stored[_DELIVERY_PICKS_KEY] = [_pick_fingerprint(item) for item in items]
    if (
        resurfaced_quote_id is not None
        and not isinstance(resurfaced_quote_id, bool)
        and resurfaced_quote_id > 0
    ):
        stored[_DELIVERY_PAYLOAD_RESURFACED_QUOTE_ID_KEY] = int(resurfaced_quote_id)
    return stored


def _extract_delivery_payload(stored: dict) -> tuple[dict, int | None]:
    payload = dict(stored)
    payload.pop(_DELIVERY_PICKS_KEY, None)
    raw_quote_id = payload.pop(_DELIVERY_PAYLOAD_RESURFACED_QUOTE_ID_KEY, None)
    if isinstance(raw_quote_id, bool) or raw_quote_id is None:
        return payload, None
    try:
        parsed_quote_id = int(raw_quote_id)
    except (TypeError, ValueError):
        return payload, None
    return payload, (parsed_quote_id if parsed_quote_id > 0 else None)


def _insert_delivery(key: str, channel: str, recipient: str, payload: dict, candidate_ids: list[int]) -> str:
    delivery_id = str(uuid.uuid4())
    with fenced_write_transaction() as con:
        con.execute(
            "INSERT INTO notification_deliveries(id,period_key,channel,status,recipient,payload,candidate_ids) "
            "VALUES(?,?,?,'pending',?,?,?) ON CONFLICT(period_key,channel) DO UPDATE SET "
            "status='pending',payload=excluded.payload,candidate_ids=excluded.candidate_ids,error=NULL,updated_at=CURRENT_TIMESTAMP",
            (delivery_id, key, channel, recipient, json.dumps(payload), json.dumps(candidate_ids)),
        )
        existing = con.execute(
            "SELECT id FROM notification_deliveries WHERE period_key=? AND channel=?", (key, channel)
        ).fetchone()
    return existing[0]


def _delivery_result(delivery_id: str, success: bool, error: str | None = None) -> None:
    with fenced_write_transaction() as con:
        if success:
            con.execute(
                "UPDATE notification_deliveries SET status='sent',attempts=attempts+1,error=NULL,sent_at=CURRENT_TIMESTAMP,updated_at=CURRENT_TIMESTAMP WHERE id=?",
                (delivery_id,),
            )
        else:
            con.execute(
                "UPDATE notification_deliveries SET status='failed',attempts=attempts+1,error=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
                (safe_error_message(error, limit=2000), delivery_id),
            )


def _mark_period_sent(
    key: str,
    resurfaced_quote_id: int | None = None,
) -> None:
    """Close the period using the union of picks actually sent on its channels."""

    with fenced_write_transaction() as con:
        # An earlier successful channel may include books the reader blocked
        # before recovery. Keep those seen unless their row disappeared or
        # became a different book.
        seen: set[int] = set()
        for delivery in con.execute(
            "SELECT candidate_ids,payload FROM notification_deliveries WHERE period_key=? AND status='sent'",
            (key,),
        ).fetchall():
            ids = _delivery_candidate_ids(delivery["candidate_ids"])
            if not ids:
                continue
            try:
                stored = json.loads(delivery["payload"])
            except (TypeError, ValueError):
                continue
            if not isinstance(stored, dict):
                continue
            picks = [
                dict(item) for item in con.execute(
                    "SELECT id,title,author FROM candidates WHERE id IN (" + ",".join("?" for _ in ids) + ")",
                    ids,
                )
            ]
            seen.update(int(item["id"]) for item in _matching_picks(picks, stored))
        con.executemany(
            "INSERT OR IGNORE INTO digest_items(candidate_id,first_period) VALUES(?,?)",
            [(candidate_id, key) for candidate_id in seen],
        )
        if resurfaced_quote_id is not None and resurfaced_quote_id > 0:
            mark_quote_surfaced(con, resurfaced_quote_id)
        _upsert_last_period_if_newer(key, con)


def _prepare_send_digest_state(
    config: dict,
    values: dict | None,
    key: str,
    configured_channels: list[str],
    *,
    automatic: bool,
) -> dict:
    """Load pre-network digest inputs and existing deliveries on a worker thread."""

    preset, _ = resolve_digest_filter_preset(config, values=values)
    preset_name = str(preset["name"]) if preset else None
    existing_deliveries = {
        item["channel"]: item
        for item in rows(
            "SELECT channel,status,candidate_ids,attempts,payload FROM notification_deliveries WHERE period_key=? "
            "ORDER BY created_at, rowid",
            (key,),
        )
    }
    # A retry may omit blocked books but must never replace them. Preserve
    # the original order, including the empty list for deadline-only mail.
    retry_ids: list[int] | None = None
    for delivery in existing_deliveries.values():
        previous = _delivery_candidate_ids(delivery["candidate_ids"])
        if previous is None:
            return {
                "invalid_delivery_items": True,
                "preset_name": preset_name,
                "existing_deliveries": existing_deliveries,
                "items": [],
                "channels": [],
                "upcoming_deadlines": [],
                "resurfaced_quote": None,
                "reading_anniversaries": [],
            }
        if retry_ids is None:
            retry_ids = previous
        else:
            retained = set(previous)
            retry_ids = [key_id for key_id in retry_ids if key_id in retained]
    # An empty saved list is a deadline-only digest. Never consult the
    # current recommendations when retrying a message that had no books.
    items = [] if retry_ids == [] else _candidate_rows(config, preset=preset, retry_ids=retry_ids)
    for delivery in existing_deliveries.values():
        try:
            stored = json.loads(delivery["payload"])
        except (TypeError, ValueError):
            stored = None
        items = _matching_picks(items, stored) if isinstance(stored, dict) else []
    channels = [
        channel
        for channel in configured_channels
        if existing_deliveries.get(channel, {}).get("status") != "sent"
        and (
            not automatic
            or int(existing_deliveries.get(channel, {}).get("attempts") or 0)
            < MAX_DELIVERY_ATTEMPTS
        )
    ]
    upcoming_deadlines = _upcoming_deadlines(config)
    resurfaced_quote = (
        _preview_resurfaced_quote(config)
        if (items or upcoming_deadlines) and channels
        else None
    )
    return {
        "invalid_delivery_items": False,
        "preset_name": preset_name,
        "existing_deliveries": existing_deliveries,
        "items": items,
        "channels": channels,
        "upcoming_deadlines": upcoming_deadlines,
        "resurfaced_quote": resurfaced_quote,
        "reading_anniversaries": (
            _reading_anniversaries(config)
            if (items or upcoming_deadlines) and channels
            else []
        ),
    }


def _load_retry_delivery_state(delivery_id: str, config: dict) -> dict:
    """Load and validate stored delivery state for retry on a worker thread."""

    delivery = row("SELECT * FROM notification_deliveries WHERE id=?", (delivery_id,))
    if not delivery:
        raise ValueError("Delivery not found")
    if delivery["status"] == "sent":
        return {"status": "duplicate"}
    try:
        raw_payload = json.loads(delivery["payload"] or "{}")
    except (TypeError, json.JSONDecodeError):
        return {"status": "invalid_payload"}
    if not isinstance(raw_payload, dict):
        return {"status": "invalid_payload"}
    candidate_ids = _delivery_candidate_ids(delivery["candidate_ids"])
    # Manual retry promises the stored payload, including rendered HTML.
    # Refuse a stale payload instead of silently changing its contents.
    items = _candidate_rows(config, retry_ids=candidate_ids) if candidate_ids else []
    if candidate_ids != [int(item["id"]) for item in items] or (
        _DELIVERY_PICKS_KEY in raw_payload
        and raw_payload[_DELIVERY_PICKS_KEY] != [_pick_fingerprint(item) for item in items]
    ):
        return {"status": "stale_picks"}
    payload, retry_quote_id = _extract_delivery_payload(raw_payload)
    return {
        "status": "ready",
        "delivery": dict(delivery),
        "payload": payload,
        "retry_quote_id": retry_quote_id,
    }


def _complete_retry_delivery(
    delivery_id: str,
    period: str,
    configured_channels: set[str],
    *,
    resurfaced_quote_id: int | None = None,
) -> None:
    """Record a successful retry delivery and close the period when all channels are sent."""

    _delivery_result(delivery_id, True)
    if not configured_channels:
        return
    delivered = rows(
        "SELECT channel,status FROM notification_deliveries WHERE period_key=?",
        (period,),
    )
    if configured_channels.issubset(
        {item["channel"] for item in delivered if item["status"] == "sent"}
    ):
        _mark_period_sent(
            period,
            resurfaced_quote_id=resurfaced_quote_id,
        )


@fenced_async
async def send_digest(
    values: dict | None = None,
    *,
    test_channel: str | None = None,
    automatic: bool = False,
) -> dict:
    config = digest_config(values)
    channels = [test_channel] if test_channel else config["channels"]
    channels = [channel for channel in channels if channel in CHANNELS]
    key = f"test-{uuid.uuid4().hex[:12]}" if test_channel else period_key(timezone_name=config["timezone"])
    test = bool(test_channel)
    if test:
        if not channels:
            return {"status": "skipped", "reason": "no_channels", "period": key, "items": 0, "deliveries": []}
        body = _lines([], config, key, True)
        subject = "Bookward weekly digest test"

        async def deliver_test(channel: str) -> dict:
            try:
                if channel == "discord":
                    payload = _discord_payload([], config, key, True)
                    await _send_discord(config, payload)
                elif channel == "webhook":
                    payload = _webhook_payload([], config, key, True)
                    await _send_webhook(config, payload)
                else:
                    await _send_email(
                        config, subject, body, _email_html([], config, key, True)
                    )
                return {"channel": channel, "status": "sent"}
            except _FENCE_ERRORS:
                raise
            except Exception as exc:
                return {
                    "channel": channel,
                    "status": "failed",
                    "error": safe_error_message(exc),
                }

        test_deliveries = list(
            await asyncio.gather(*(deliver_test(channel) for channel in channels))
        )
        all_sent = bool(test_deliveries) and all(
            item["status"] == "sent" for item in test_deliveries
        )
        return {
            "status": "sent" if all_sent else "failed",
            "period": key,
            "items": 0,
            "deliveries": test_deliveries,
        }
    configured_channels = list(channels)
    prepared = await asyncio.to_thread(
        _prepare_send_digest_state,
        config,
        values,
        key,
        configured_channels,
        automatic=automatic,
    )
    if prepared["invalid_delivery_items"]:
        if automatic:
            # An invalid saved list cannot recover from a provider retry.
            await run_fenced_write_stage(_mark_period_sent, key)
        return {
            "status": "failed",
            "reason": "invalid_delivery_items",
            "period": key,
            "items": 0,
            "deliveries": [],
        }
    preset_name = prepared["preset_name"]
    existing_deliveries = prepared["existing_deliveries"]
    items = prepared["items"]
    channels = prepared["channels"]
    upcoming_deadlines = prepared["upcoming_deadlines"]
    resurfaced_quote = prepared["resurfaced_quote"]
    if not items and not upcoming_deadlines:
        # The scheduler records the period even when the threshold produced no
        # matches. An empty manual run leaves the schedule armed unless an
        # earlier channel already delivered and every remaining pick is blocked.
        if automatic or any(d["status"] == "sent" for d in existing_deliveries.values()):
            await run_fenced_write_stage(_mark_period_sent, key)
        return {"status": "skipped", "reason": "no_new_recommendations", "period": key, "items": 0, "deliveries": []}
    if not channels:
        if (
            not test
            and (items or upcoming_deadlines)
            and configured_channels
            and all(existing_deliveries.get(channel, {}).get("status") == "sent" for channel in configured_channels)
        ):
            await run_fenced_write_stage(_mark_period_sent, key)
            return {"status": "skipped", "reason": "already_delivered", "period": key, "items": len(items), "deliveries": []}
        if automatic and any(
            int(existing_deliveries.get(channel, {}).get("attempts") or 0)
            >= MAX_DELIVERY_ATTEMPTS
            for channel in configured_channels
        ):
            return {"status": "failed", "reason": "retry_limit_reached", "period": key, "items": len(items), "deliveries": []}
        return {"status": "skipped", "reason": "no_channels", "period": key, "items": len(items), "deliveries": []}
    candidate_ids = [int(item["id"]) for item in items]
    resurfaced_quote_id = (
        int(resurfaced_quote["id"]) if resurfaced_quote is not None else None
    )
    reading_anniversaries = prepared["reading_anniversaries"]
    body = _lines(
        items,
        config,
        key,
        test,
        preset_name=preset_name,
        resurfaced_quote=resurfaced_quote,
        upcoming_deadlines=upcoming_deadlines,
        reading_anniversaries=reading_anniversaries,
    )
    if test:
        subject = "Bookward weekly digest test"
    elif not items and upcoming_deadlines:
        deadline_count = len(upcoming_deadlines)
        subject = (
            f"Bookward · {deadline_count} upcoming reading "
            f"deadline{'s' if deadline_count != 1 else ''}"
        )
    elif preset_name:
        subject = (
            f"Bookward · {preset_name}: {len(items)} new book "
            f"recommendation{'s' if len(items) != 1 else ''}"
        )
    else:
        subject = f"Bookward · {len(items)} new book recommendations"
    pending = []
    for channel in channels:
        if channel == "discord":
            payload = _discord_payload(
                items,
                config,
                key,
                test,
                preset_name=preset_name,
                resurfaced_quote=resurfaced_quote,
                upcoming_deadlines=upcoming_deadlines,
                reading_anniversaries=reading_anniversaries,
            )
            recipient = "Discord webhook"
        elif channel == "webhook":
            payload = _webhook_payload(
                items,
                config,
                key,
                test,
                preset_name=preset_name,
                resurfaced_quote=resurfaced_quote,
                upcoming_deadlines=upcoming_deadlines,
                reading_anniversaries=reading_anniversaries,
            )
            recipient = "Webhook"
        else:
            payload = {
                "subject": subject,
                "body": body,
                "html": _email_html(
                    items,
                    config,
                    key,
                    preset_name=preset_name,
                    resurfaced_quote=resurfaced_quote,
                    upcoming_deadlines=upcoming_deadlines,
                    reading_anniversaries=reading_anniversaries,
                ),
            }
            recipient = config["email_to"]
        stored_payload = _stored_delivery_payload(payload, resurfaced_quote_id, items)
        delivery_id = await run_fenced_write_stage(
            _insert_delivery,
            key,
            channel,
            recipient,
            stored_payload,
            candidate_ids,
        )

        pending.append((channel, payload, delivery_id))

    async def deliver(channel, payload, delivery_id):
        try:
            if channel == "discord":
                await _send_discord(config, payload)
            elif channel == "webhook":
                await _send_webhook(config, payload)
            else:
                await _send_email(config, subject, body, payload["html"])
            await run_fenced_write_stage(_delivery_result, delivery_id, True)
            return {"id": delivery_id, "channel": channel, "status": "sent"}
        except _FENCE_ERRORS:
            raise
        except Exception as exc:
            error = safe_error_message(exc)
            await run_fenced_write_stage(_delivery_result, delivery_id, False, error)
            return {"id": delivery_id, "channel": channel, "status": "failed", "error": error}

    deliveries = await asyncio.gather(
        *(deliver(channel, payload, delivery_id) for channel, payload, delivery_id in pending)
    )
    successful = {
        item["channel"]
        for item in deliveries
        if item["status"] == "sent"
    }
    successful.update(
        channel
        for channel, delivery in existing_deliveries.items()
        if delivery.get("status") == "sent"
    )
    # A recommendation is considered seen only after every configured channel
    # received the message. Failed channels remain retryable independently.
    fully_delivered = bool(configured_channels) and set(configured_channels).issubset(successful)
    if not test and fully_delivered:
        await run_fenced_write_stage(
            _mark_period_sent,
            key,
            resurfaced_quote_id=resurfaced_quote_id,
        )
    return {
        "status": "sent" if (test and successful) or (not test and fully_delivered) else "failed",
        "period": key,
        "items": len(items),
        "deliveries": deliveries,
    }


@fenced_async
async def retry_delivery(delivery_id: str, values: dict | None = None) -> dict:
    config = digest_config(values)
    state = await asyncio.to_thread(_load_retry_delivery_state, delivery_id, config)
    state_status = state["status"]
    if state_status == "duplicate":
        return {"id": delivery_id, "status": "sent", "duplicate": True}
    if state_status == "invalid_payload":
        error = "Stored delivery payload is invalid"
        await run_fenced_write_stage(_delivery_result, delivery_id, False, error)
        return {"id": delivery_id, "status": "failed", "error": error}
    if state_status == "stale_picks":
        # No attempt was made. Preserve the scheduler's remaining retry budget.
        error = "Some books in the stored digest are no longer eligible for delivery."
        return {"id": delivery_id, "status": "failed", "error": error}
    delivery = state["delivery"]
    channel = delivery["channel"]
    payload = state["payload"]
    retry_quote_id = state["retry_quote_id"]
    try:
        if channel == "discord":
            await _send_discord(config, payload)
        elif channel == "webhook":
            await _send_webhook(config, payload)
        elif channel == "email":
            await _send_email(
                config,
                payload.get("subject", "Bookward digest"),
                payload.get("body", ""),
                payload.get("html"),
            )
        else:
            raise ValueError("Unsupported delivery channel")
        await run_fenced_write_stage(
            _complete_retry_delivery,
            delivery_id,
            delivery["period_key"],
            set(config["channels"]),
            resurfaced_quote_id=retry_quote_id,
        )
        return {"id": delivery_id, "status": "sent"}
    except _FENCE_ERRORS:
        raise
    except Exception as exc:
        error = safe_error_message(exc)
        await run_fenced_write_stage(_delivery_result, delivery_id, False, error)
        return {"id": delivery_id, "status": "failed", "error": error}


def safe_digest_settings(values: dict | None = None, connection=None) -> dict:
    config = digest_config(values)
    preset, preset_missing = resolve_digest_filter_preset(
        config, values=values, connection=connection
    )
    query = (
        "SELECT id,period_key,channel,status,error,created_at,updated_at,sent_at "
        "FROM notification_deliveries WHERE period_key NOT LIKE 'test-%' "
        "ORDER BY created_at DESC, rowid DESC LIMIT 1"
    )
    channel_query = (
        "SELECT id,period_key,channel,status,error,created_at,updated_at,sent_at "
        "FROM notification_deliveries WHERE channel=? AND period_key NOT LIKE 'test-%' "
        "ORDER BY created_at DESC, rowid DESC LIMIT 1"
    )
    if connection is not None:
        latest_row = connection.execute(query).fetchone()
        latest = dict(latest_row) if latest_row else None
        channel_deliveries = {}
        for channel_name in ("discord", "email", "webhook"):
            channel_row = connection.execute(channel_query, (channel_name,)).fetchone()
            channel_deliveries[channel_name] = dict(channel_row) if channel_row else None
    else:
        latest_row = row(query)
        latest = dict(latest_row) if latest_row else None
        channel_deliveries = {}
        for channel_name in ("discord", "email", "webhook"):
            channel_row = row(channel_query, (channel_name,))
            channel_deliveries[channel_name] = dict(channel_row) if channel_row else None
    return {
        "enabled": config["enabled"],
        "channels": config["channels"],
        "day": config["day"],
        "time": config["time"],
        "timezone": config["timezone"],
        "minimum_score": config["minimum_score"],
        "maximum_books": config["maximum_books"],
        "only_new": config["only_new"],
        "include_quote_resurface": config["include_quote_resurface"],
        "include_deadlines": config["include_deadlines"],
        "deadline_lookahead_days": config["deadline_lookahead_days"],
        "include_reading_anniversaries": config["include_reading_anniversaries"],
        "filter_preset_id": config["filter_preset_id"],
        "filter_preset_name": str(preset["name"]) if preset else None,
        "filter_preset_missing": preset_missing,
        "app_url": config["app_url"],
        "discord_webhook_set": bool(config["discord_webhook_url"]),
        "email_to": config["email_to"],
        "email_from": config["email_from"],
        "smtp_host": config["smtp_host"],
        "smtp_port": config["smtp_port"],
        "smtp_security": config["smtp_security"],
        "smtp_username_set": bool(config["smtp_username"]),
        "smtp_password_set": bool(config["smtp_password"]),
        "webhook_url_set": bool(config["webhook_url"].strip()),
        "webhook_format": config["webhook_format"],
        "webhook_auth_header_set": bool(config["webhook_auth_header"].strip()),
        "webhook_secret_set": bool(config["webhook_secret"].strip()),
        "last_period": config["last_period"],
        "last_delivery": latest,
        "channel_deliveries": channel_deliveries,
    }
