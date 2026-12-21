"""Bounded retention and scheduled/restore pruning for the Bookward identity registry."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
import sqlite3

LOGIN_ATTEMPT_RETENTION = timedelta(days=1)
LOGIN_ATTEMPTS_MAX_ROWS = 10_000
AUTH_SESSION_RETENTION = timedelta(days=7)
REVOKED_API_TOKEN_RETENTION = timedelta(days=30)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _iso_utc(value: datetime) -> str:
    return _as_utc(value).isoformat(timespec="seconds")


def prune_expired_login_attempts(
    con: sqlite3.Connection,
    now_dt: datetime,
    *,
    retention: timedelta = LOGIN_ATTEMPT_RETENTION,
) -> int:
    """Delete login_attempts strictly older than ``now_dt - retention``.

    Combines an upper-bounded index range scan on ``idx_login_attempts_attempted_at``
    with ``julianday()`` UTC comparison so SQLite ``CURRENT_TIMESTAMP`` rows
    (``YYYY-MM-DD HH:MM:SS`` with a space separator) on the cutoff date are never
    evicted prematurely ahead of ``T``-delimited ISO timestamps.
    """
    cutoff_dt = _as_utc(now_dt) - retention
    cutoff_iso = _iso_utc(cutoff_dt)
    index_upper_bound = f"{cutoff_dt.strftime('%Y-%m-%dT%H:%M:%S')}~"
    return int(
        con.execute(
            "DELETE FROM login_attempts "
            "WHERE attempted_at < ? AND COALESCE(julianday(attempted_at) < julianday(?), 0)",
            (index_upper_bound, cutoff_iso),
        ).rowcount
    )


def prune_expired_lockout_notices(con: sqlite3.Connection, now_iso: str) -> int:
    """Delete expired lockout_notice:* entries while preserving unexpired notices and other auth_meta keys."""
    return int(
        con.execute(
            "DELETE FROM auth_meta "
            "WHERE key >= 'lockout_notice:' AND key < 'lockout_notice;' "
            "AND COALESCE(julianday(value) <= julianday(?), 0)",
            (now_iso,),
        ).rowcount
    )


def prune_expired_auth_transactions(con: sqlite3.Connection, now_iso: str) -> int:
    """Delete expired OIDC auth_transactions while preserving unexpired in-flight flows."""
    return int(
        con.execute(
            "DELETE FROM auth_transactions "
            "WHERE COALESCE(julianday(expires_at) <= julianday(?), 0)",
            (now_iso,),
        ).rowcount
    )


def cap_login_attempts(
    con: sqlite3.Connection,
    max_rows: int = LOGIN_ATTEMPTS_MAX_ROWS,
    *,
    now_dt: datetime | None = None,
    lockout_window: timedelta | None = None,
) -> int:
    """Bound ``login_attempts`` to ``max_rows`` while preserving active lockouts.

    Evicts ``succeeded = 1`` rows first, then expired ``succeeded = 0`` rows older
    than the active lockout window, before ever evicting unexpired failed attempts.
    """
    total = int(con.execute("SELECT COUNT(*) FROM login_attempts").fetchone()[0])
    overflow = total - max_rows
    if overflow <= 0:
        return 0
    from . import profiles

    effective_now = _as_utc(now_dt or profiles.utc_now())
    effective_window = (
        profiles.LOGIN_LOCKOUT_WINDOW if lockout_window is None else lockout_window
    )
    lockout_cutoff_iso = _iso_utc(effective_now - effective_window)
    return int(
        con.execute(
            "DELETE FROM login_attempts WHERE id IN ("
            "SELECT id FROM login_attempts "
            "ORDER BY "
            "CASE "
            "WHEN succeeded = 1 THEN 0 "
            "WHEN COALESCE(julianday(attempted_at) <= julianday(?), 1) THEN 1 "
            "ELSE 2 "
            "END ASC, "
            "COALESCE(julianday(attempted_at), 0.0) ASC, "
            "id ASC "
            "LIMIT ?"
            ")",
            (lockout_cutoff_iso, overflow),
        ).rowcount
    )


def prune_auth_registry(
    *,
    now: datetime | None = None,
    db_path: Path | None = None,
    purge_all_sessions: bool = False,
) -> dict:
    """Prune aged login attempts, expired auth state, aged sessions, and >30d expired/revoked API and feed tokens.

    Preserves all active sessions (unless ``purge_all_sessions=True`` for disaster
    recovery), recently revoked/expired sessions within 7 days, unexpired OIDC
    transactions, unexpired lockout notices, operational ``auth_meta`` entries,
    active API and feed tokens (and their in-memory digest caches), and recently
    expired or revoked API and feed tokens within 30 days.
    """
    from . import profiles
    from .backups import _AUTH_BACKUP_LOCK

    now_dt = _as_utc(now or profiles.utc_now())
    now_iso = _iso_utc(now_dt)
    session_cutoff = _iso_utc(now_dt - profiles.AUTH_SESSION_RETENTION)
    token_cutoff = _iso_utc(now_dt - profiles.REVOKED_API_TOKEN_RETENTION)
    target = db_path if db_path is not None else profiles.auth_path()
    pruned_token_ids: list[int] = []
    pruned_feed_token_ids: list[int] = []

    with _AUTH_BACKUP_LOCK:
        if not target.is_file():
            return {
                "pruned_login_attempts": 0,
                "pruned_sessions": 0,
                "pruned_api_tokens": 0,
                "pruned_feed_tokens": 0,
                "pruned_transactions": 0,
                "pruned_lockout_notices": 0,
            }
        busy_ms = max(1, int(profiles.AUTH_BUSY_TIMEOUT_MS))
        con = sqlite3.connect(target, timeout=30, factory=profiles._AuthConnection)
        try:
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA foreign_keys=ON")
            con.execute(f"PRAGMA busy_timeout={busy_ms}")
            con.execute("BEGIN IMMEDIATE")
            try:
                pruned_attempts = prune_expired_login_attempts(
                    con, now_dt, retention=profiles.LOGIN_ATTEMPT_RETENTION
                )
                pruned_attempts += cap_login_attempts(
                    con,
                    profiles.LOGIN_ATTEMPTS_MAX_ROWS,
                    now_dt=now_dt,
                    lockout_window=profiles.LOGIN_LOCKOUT_WINDOW,
                )
                pruned_transactions = prune_expired_auth_transactions(con, now_iso)
                pruned_notices = prune_expired_lockout_notices(con, now_iso)
                if purge_all_sessions:
                    pruned_sessions = int(
                        con.execute("DELETE FROM auth_sessions").rowcount
                    )
                else:
                    pruned_sessions = int(
                        con.execute(
                            "DELETE FROM auth_sessions WHERE "
                            "(revoked_at IS NOT NULL AND COALESCE(julianday(revoked_at) < julianday(?), 0)) "
                            "OR COALESCE(julianday(idle_expires_at) < julianday(?), 0) "
                            "OR COALESCE(julianday(absolute_expires_at) < julianday(?), 0)",
                            (session_cutoff, session_cutoff, session_cutoff),
                        ).rowcount
                    )
                token_columns = {
                    row[1] for row in con.execute("PRAGMA table_info(api_tokens)")
                }
                if "expires_at" in token_columns:
                    pruned_token_ids = [
                        int(row[0])
                        for row in con.execute(
                            "SELECT id FROM api_tokens "
                            "WHERE (revoked_at IS NOT NULL AND COALESCE(julianday(revoked_at) < julianday(?), 0)) "
                            "OR (expires_at IS NOT NULL AND COALESCE(julianday(expires_at) < julianday(?), 0))",
                            (token_cutoff, token_cutoff),
                        ).fetchall()
                    ]
                    pruned_tokens = int(
                        con.execute(
                            "DELETE FROM api_tokens "
                            "WHERE (revoked_at IS NOT NULL AND COALESCE(julianday(revoked_at) < julianday(?), 0)) "
                            "OR (expires_at IS NOT NULL AND COALESCE(julianday(expires_at) < julianday(?), 0))",
                            (token_cutoff, token_cutoff),
                        ).rowcount
                    )
                else:
                    pruned_token_ids = [
                        int(row[0])
                        for row in con.execute(
                            "SELECT id FROM api_tokens "
                            "WHERE revoked_at IS NOT NULL "
                            "AND COALESCE(julianday(revoked_at) < julianday(?), 0)",
                            (token_cutoff,),
                        ).fetchall()
                    ]
                    pruned_tokens = int(
                        con.execute(
                            "DELETE FROM api_tokens "
                            "WHERE revoked_at IS NOT NULL "
                            "AND COALESCE(julianday(revoked_at) < julianday(?), 0)",
                            (token_cutoff,),
                        ).rowcount
                    )
                feed_token_columns = {
                    row[1] for row in con.execute("PRAGMA table_info(feed_tokens)")
                }
                if feed_token_columns:
                    if "expires_at" in feed_token_columns:
                        pruned_feed_token_ids = [
                            int(row[0])
                            for row in con.execute(
                                "SELECT id FROM feed_tokens "
                                "WHERE (revoked_at IS NOT NULL AND COALESCE(julianday(revoked_at) < julianday(?), 0)) "
                                "OR (expires_at IS NOT NULL AND COALESCE(julianday(expires_at) < julianday(?), 0))",
                                (token_cutoff, token_cutoff),
                            ).fetchall()
                        ]
                        pruned_feed_tokens = int(
                            con.execute(
                                "DELETE FROM feed_tokens "
                                "WHERE (revoked_at IS NOT NULL AND COALESCE(julianday(revoked_at) < julianday(?), 0)) "
                                "OR (expires_at IS NOT NULL AND COALESCE(julianday(expires_at) < julianday(?), 0))",
                                (token_cutoff, token_cutoff),
                            ).rowcount
                        )
                    else:
                        pruned_feed_token_ids = [
                            int(row[0])
                            for row in con.execute(
                                "SELECT id FROM feed_tokens "
                                "WHERE revoked_at IS NOT NULL "
                                "AND COALESCE(julianday(revoked_at) < julianday(?), 0)",
                                (token_cutoff,),
                            ).fetchall()
                        ]
                        pruned_feed_tokens = int(
                            con.execute(
                                "DELETE FROM feed_tokens "
                                "WHERE revoked_at IS NOT NULL "
                                "AND COALESCE(julianday(revoked_at) < julianday(?), 0)",
                                (token_cutoff,),
                            ).rowcount
                        )
                else:
                    pruned_feed_tokens = 0
                con.commit()
            except Exception:
                if con.in_transaction:
                    con.rollback()
                raise
        finally:
            con.close()
        profiles._restrict_auth_files(target)
        if db_path is None:
            if purge_all_sessions:
                profiles.invalidate_auth_caches(clear_all=True)
            else:
                for pruned_id in pruned_token_ids:
                    profiles.invalidate_auth_caches(token_id=pruned_id)
                for pruned_id in pruned_feed_token_ids:
                    profiles.invalidate_auth_caches(feed_token_id=pruned_id)
        return {
            "pruned_login_attempts": pruned_attempts,
            "pruned_sessions": pruned_sessions,
            "pruned_api_tokens": pruned_tokens,
            "pruned_feed_tokens": pruned_feed_tokens,
            "pruned_transactions": pruned_transactions,
            "pruned_lockout_notices": pruned_notices,
        }
