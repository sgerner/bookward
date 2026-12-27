"""Which Google Books key to use, and whether Google may be called with it.

Google counts keyless requests from every application against one shared daily
quota that is always exhausted, so without a key Google Books is simply not
configured: never called, and never reported as an outage.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta
import json
import logging
import sqlite3
import time
from zoneinfo import ZoneInfo

from cryptography.fernet import Fernet, InvalidToken

from .registry_keys import auth_registry_key_path, read_valid_fernet_key
from .secrets import auth_registry_key, fallback_auth_registry_keys
from .tenancy import profile_database_path, profile_scope

LOGGER = logging.getLogger(__name__)

PROFILE_KEY_SETTING = "association_google_books_api_key"
INSTALL_KEY_META = "google_books_api_key"
# Trace statuses for a request skipped or refused for quota or burst rate limits.
# They are deliberately not provider failure statuses.
PAUSED_STATUS = "quota_paused"
PAUSED_RETRY_STATUS = "google_books_paused"
SHORT_PAUSED_STATUS = "rate_limit_paused"
SHORT_PAUSED_RETRY_STATUS = "google_books_rate_limited"
PAUSED_STATUSES = frozenset({PAUSED_STATUS, SHORT_PAUSED_STATUS})
PAUSED_RETRY_STATUSES = frozenset({PAUSED_RETRY_STATUS, SHORT_PAUSED_RETRY_STATUS})
SHORT_PAUSE_RETRY_MINUTES = 15
_QUOTA_TIMEZONE = ZoneInfo("America/Los_Angeles")
_SHORT_PAUSE_SECONDS = 60
_MAX_SHORT_PAUSE_SECONDS = 3600

# Kept in memory only, by API key.
_paused_until: dict[str, float] = {}
_paused_status: dict[str, str] = {}


# ``database`` and ``jobs`` import ``covers``, which imports this module, so
# they are imported where used.


def effective_api_key(
    connection=None, *, read_setting: Callable[..., str] | None = None
) -> tuple[str, str]:
    """Return ``(key, source)``: the profile's own key, else the install key."""

    from .database import private_setting

    read = read_setting or private_setting
    own = (
        read(PROFILE_KEY_SETTING, "", connection=connection)
        if connection is not None
        else read(PROFILE_KEY_SETTING, "")
    ).strip()
    if own:
        return own, "profile"
    shared, _unreadable = read_install_key()
    return (shared, "install") if shared else ("", "none")


def _sealed_install_key() -> str:
    from .profiles import auth_connect, auth_path

    if not auth_path().is_file():
        return ""
    try:
        with auth_connect() as con:
            found = con.execute(
                "SELECT value FROM auth_meta WHERE key=?", (INSTALL_KEY_META,)
            ).fetchone()
    except (sqlite3.Error, PermissionError):
        LOGGER.warning("Could not read the install-wide Google Books key")
        return ""
    return str(found[0]) if found else ""


def _registry_ciphers() -> Iterable[Fernet]:
    yield Fernet(auth_registry_key())
    # Setting AFTERWORD_SECRET_KEY later leaves values sealed by the generated file.
    generated = read_valid_fernet_key(auth_registry_key_path())
    if generated:
        yield Fernet(generated)
    for fallback in fallback_auth_registry_keys():
        yield Fernet(fallback)


def read_install_key() -> tuple[str, bool]:
    """Return ``(key, unreadable)`` for the install-wide key."""

    sealed = _sealed_install_key()
    if not sealed:
        return "", False
    try:
        for cipher in _registry_ciphers():
            try:
                return cipher.decrypt(sealed.encode()).decode(), False
            except InvalidToken:
                continue
    except (OSError, ValueError, RuntimeError):
        pass
    return "", True


def save_install_key(api_key: str) -> None:
    """Seal and store the install-wide key; an empty value removes it."""

    from .profiles import auth_connect

    with auth_connect() as con:
        if not api_key:
            con.execute("DELETE FROM auth_meta WHERE key=?", (INSTALL_KEY_META,))
            return
        con.execute(
            "INSERT INTO auth_meta(key,value) VALUES(?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (INSTALL_KEY_META, Fernet(auth_registry_key()).encrypt(api_key.encode()).decode()),
        )


def reseal_install_key() -> None:
    """Move an install key sealed by an older registry key to the active one."""

    sealed = _sealed_install_key()
    if not sealed:
        return
    try:
        Fernet(auth_registry_key()).decrypt(sealed.encode())
    except InvalidToken:
        api_key, _unreadable = read_install_key()
        if api_key:
            save_install_key(api_key)


def available(api_key: str) -> bool:
    return bool(api_key) and _paused_until.get(api_key, 0) <= time.time()


def pause_status(api_key: str) -> str:
    """Return the active pause trace status for ``api_key``, or ``""`` when available."""

    if not api_key or _paused_until.get(api_key, 0) <= time.time():
        return ""
    return _paused_status.get(api_key, PAUSED_STATUS)


def reset_pauses() -> None:
    _paused_until.clear()
    _paused_status.clear()


def last_quota_reset(now: datetime | None = None) -> datetime:
    """Google's daily quotas reset at midnight Pacific time."""

    local = (now or datetime.now(UTC)).astimezone(_QUOTA_TIMEZONE)
    return local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)


def short_pause_retry_before(now: datetime | None = None) -> datetime:
    """Cutoff before which short-burst rate-limited lookups may be retried."""

    reference_time = now or datetime.now(UTC)
    if reference_time.tzinfo is None:
        reference_time = reference_time.replace(tzinfo=UTC)
    return reference_time - timedelta(minutes=SHORT_PAUSE_RETRY_MINUTES)


def note_quota_response(api_key: str, response) -> bool:
    """Pause the key when Google refuses a request for quota; say whether it did."""

    status = response.status_code
    if status not in {403, 429}:
        return False
    try:
        detail = json.dumps(response.json().get("error") or {}).casefold()
    except Exception:
        detail = ""
    if status == 403 and not any(
        marker in detail for marker in ("dailylimit", "daily limit", "ratelimit", "rate_limit", "quota")
    ):
        return False
    now = datetime.now(UTC)
    is_daily = any(
        marker in detail
        for marker in ("per day", "perday", "daily limit", "dailylimit", "/d/")
    )
    if is_daily:
        local = now.astimezone(_QUOTA_TIMEZONE)
        until = (local + timedelta(days=1)).replace(
            hour=0, minute=0, second=0, microsecond=0
        ).timestamp()
        status_label = PAUSED_STATUS
    else:
        try:
            seconds = float(response.headers.get("retry-after", ""))
        except ValueError:
            seconds = _SHORT_PAUSE_SECONDS
        until = now.timestamp() + min(max(seconds, 1), _MAX_SHORT_PAUSE_SECONDS)
        status_label = SHORT_PAUSED_STATUS
    previous_until = _paused_until.get(api_key, 0)
    was_paused = previous_until > time.time()
    if not was_paused and bool(api_key):
        LOGGER.warning(
            "Google Books %s reached; pausing requests for this key until %s",
            "quota" if is_daily else "rate limit",
            datetime.fromtimestamp(until, UTC).isoformat(timespec="seconds"),
        )
    if (
        not was_paused
        or until >= previous_until
        or (is_daily and _paused_status.get(api_key) != PAUSED_STATUS)
    ):
        _paused_until[api_key] = max(until, previous_until)
        _paused_status[api_key] = (
            PAUSED_STATUS
            if (is_daily or (was_paused and _paused_status.get(api_key) == PAUSED_STATUS))
            else status_label
        )
    return True


def clear_metadata_lockouts(con, *, retry_sparse: bool) -> bool:
    """Make books a Google failure held back eligible again for the active profile.

    ``retry_sparse`` is for a newly saved key: books still missing fields are
    looked up again, because they have not been tried with it.
    """

    requeued_fallbacks = con.execute(
        """UPDATE candidate_quality
        SET audited_at=NULL,
            metadata_checked_at=NULL,
            metadata_retry_status='',
            updated_at=CURRENT_TIMESTAMP
        WHERE quality_status='accepted'
          AND flags_json LIKE '%catalog_primary_unavailable%'
          AND (
            metadata_retry_status IN ('google_books_transient', 'google_books_error')
            OR provider='apple_books'
          )
          AND candidate_id IN (
            SELECT id FROM candidates WHERE status!='rejected'
          )"""
    ).rowcount
    con.execute(
        """UPDATE candidate_quality
        SET metadata_checked_at=NULL,
            metadata_retry_status='',
            updated_at=CURRENT_TIMESTAMP
        WHERE metadata_checked_at IS NOT NULL
          AND metadata_retry_status IN (
            'google_books_transient', 'google_books_error', 'google_books_paused',
            'google_books_rate_limited'
          )
          AND candidate_id IN (
            SELECT id FROM candidates WHERE status!='rejected'
          )"""
    )
    requeued_quarantines = con.execute(
        """UPDATE candidate_quality
        SET quality_status='pending',
            metadata_retry_status='',
            updated_at=CURRENT_TIMESTAMP
        WHERE quality_status='quarantine'
          AND (
            (
              metadata_retry_status IN ('google_books_transient', 'google_books_error')
              AND (
                flags_json LIKE '%catalog_provider_unavailable%'
                OR flags_json LIKE '%catalog_provider_rate_limited%'
              )
            )
            OR metadata_retry_status IN ('google_books_paused', 'google_books_rate_limited')
          )
          AND candidate_id IN (
            SELECT id FROM candidates WHERE status!='rejected'
          )"""
    ).rowcount
    if retry_sparse:
        con.execute(
            """UPDATE candidate_quality
            SET metadata_checked_at=NULL,
                updated_at=CURRENT_TIMESTAMP
            WHERE quality_status='accepted'
              AND metadata_checked_at IS NOT NULL
              AND metadata_retry_status=''
              AND candidate_id IN (
                SELECT id FROM candidates WHERE status!='rejected'
                  AND (
                    description=''
                    OR cover_url='' OR cover_url LIKE '%/b/isbn/%'
                    OR cover_url LIKE 'https://placehold.co/%'
                    OR release_date IS NULL
                    OR CASE WHEN json_valid(genres) THEN json_array_length(genres) ELSE 0 END=0
                  )
              )"""
        )
    # A read is retried when Google failed for it, or when a new key has never
    # been asked about it and no other provider outage is pending.
    con.execute(
        """WITH traces AS (
            SELECT read_id,
              json_extract(value, '$.provider') AS provider,
              COALESCE(
                json_extract(value, '$.status') IN (
                  'credential_error', 'rate_limited', 'quota_paused', 'rate_limit_paused',
                  'server_error', 'request_error', 'timeout', 'provider_unavailable'
                )
                OR json_extract(value, '$.http_status') IN (400, 401, 403, 408, 429)
                OR (
                  json_type(value, '$.http_status')='integer'
                  AND json_extract(value, '$.http_status')>=500
                ), 0
              ) AS failed
            FROM read_metadata, json_each(
              CASE
                WHEN json_valid(metadata_provenance)
                  AND json_type(metadata_provenance, '$.last_attempt.fetch_trace')='array'
                THEN json_extract(metadata_provenance, '$.last_attempt.fetch_trace')
                WHEN json_valid(metadata_provenance)
                  AND json_type(metadata_provenance, '$.fetch_trace')='array'
                THEN json_extract(metadata_provenance, '$.fetch_trace')
                ELSE '[]'
              END
            )
        )
        UPDATE read_metadata
        SET metadata_checked_at=NULL
        WHERE metadata_checked_at IS NOT NULL
          AND (
            description=''
            OR cover_url='' OR cover_url LIKE '%/b/isbn/%'
            OR cover_url LIKE 'https://placehold.co/%'
            OR release_date=''
            OR CASE WHEN json_valid(genres) THEN json_array_length(genres) ELSE 0 END=0
          )
          AND (
            read_id IN (SELECT read_id FROM traces WHERE provider='google_books' AND failed)
            OR (
              ?=1 AND read_id NOT IN (
                SELECT read_id FROM traces WHERE provider='google_books' OR failed
              )
            )
          )""",
        (int(retry_sparse),),
    )
    return bool(requeued_fallbacks or requeued_quarantines)


def queue_recovery_jobs(requeued_quality: bool) -> None:
    from .jobs import enqueue_job

    enqueue_job("metadata", dedupe=True)
    enqueue_job("read_metadata", dedupe=True)
    if requeued_quality:
        enqueue_job("candidate_quality_recovery", dedupe=True)


def recover_profiles_using_install_key(
    *,
    retry_sparse: bool,
    queue: Callable[[bool], object] = queue_recovery_jobs,
    skip: Iterable[str] = (),
) -> None:
    """Run key-change recovery in every profile that has no key of its own."""

    from .database import private_setting, transaction
    from .profiles import profile_ids

    excluded = set(skip)
    for profile_id in profile_ids():
        if profile_id in excluded:
            continue
        try:
            with profile_scope(profile_id):
                if not profile_database_path().is_file():
                    continue
                if private_setting(PROFILE_KEY_SETTING, ""):
                    continue
                with transaction() as con:
                    requeued = clear_metadata_lockouts(con, retry_sparse=retry_sparse)
                queue(requeued)
        except Exception:
            LOGGER.warning(
                "Could not queue Google Books recovery for profile %s", profile_id
            )
