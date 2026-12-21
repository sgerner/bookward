"""Verification of auth registry retention, active-session preservation, and unexpired auth state."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import errno
import hashlib
from pathlib import Path
import uuid

import pytest

from afterword_engine import auth_retention, backups, profiles
from afterword_engine.config import settings
from afterword_engine.database import initialize


def _synthetic_input(label: str) -> str:
    return f"synthetic-{label}-{uuid.uuid4().hex}"


OWNER_INPUT = _synthetic_input("owner")
WRONG_INPUT = _synthetic_input("wrong")


@pytest.fixture()
def identity_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)
    profiles.initialize_auth()
    admin = profiles.create_first_admin("owner", OWNER_INPUT)
    initialize(seed_demo=False)
    return admin


def test_login_attempts_index_query_plan_and_row_cap_preserves_active_lockouts(
    identity_store, monkeypatch
):
    now_dt = datetime(2026, 12, 2, 12, 0, 0, tzinfo=UTC)
    monkeypatch.setattr(profiles, "utc_now", lambda: now_dt)
    reader_input = _synthetic_input("reader")
    profiles.create_account("retention-reader", reader_input)
    locked_input = _synthetic_input("locked")
    profiles.create_account("locked-victim", locked_input)

    # 1) EXPLAIN QUERY PLAN confirms idx_login_attempts_attempted_at is used by age pruning.
    cutoff_dt = now_dt - auth_retention.LOGIN_ATTEMPT_RETENTION
    index_bound = f"{cutoff_dt.strftime('%Y-%m-%dT%H:%M:%S')}~"
    with profiles.auth_connect() as con:
        plan_rows = con.execute(
            "EXPLAIN QUERY PLAN DELETE FROM login_attempts "
            "WHERE attempted_at < ? AND COALESCE(julianday(attempted_at) < julianday(?), 0)",
            (index_bound, profiles.iso(cutoff_dt)),
        ).fetchall()
    plan_text = " ".join(" ".join(str(col) for col in row) for row in plan_rows)
    assert "idx_login_attempts_attempted_at" in plan_text

    # 2) Trigger an active 10-failure lockout on locked-victim, including SQLite CURRENT_TIMESTAMP
    # space-delimited format, then flood >10,000 succeeded and >15m-expired rows.
    for idx in range(profiles.LOGIN_FAILURE_LIMIT):
        ts = (
            (now_dt - timedelta(minutes=4, seconds=idx)).strftime("%Y-%m-%d %H:%M:%S")
            if idx % 2 == 0
            else profiles.iso(now_dt - timedelta(minutes=4, seconds=idx))
        )
        with profiles.auth_connect() as con:
            con.execute(
                "INSERT INTO login_attempts(normalized_username, remote_address, succeeded, attempted_at) "
                "VALUES ('locked-victim', '203.0.113.77', 0, ?)",
                (ts,),
            )

    # Same-day SQLite CURRENT_TIMESTAMP row (<24h old: 2026-12-01 23:30:00 vs cutoff 2026-12-01T12:00:00+00:00)
    # must NOT be evicted prematurely due to ' ' < 'T' ASCII ordering.
    same_day_recent_space = "2026-12-01 23:30:00"
    with profiles.auth_connect() as con:
        con.execute("BEGIN IMMEDIATE")
        con.execute(
            "INSERT INTO login_attempts(normalized_username, remote_address, succeeded, attempted_at) "
            "VALUES ('space-ts-recent', '198.51.100.5', 0, ?)",
            (same_day_recent_space,),
        )
        con.executemany(
            "INSERT INTO login_attempts(normalized_username, remote_address, succeeded, attempted_at) "
            "VALUES (?, ?, ?, ?)",
            [
                # 5,025 succeeded=1 rows (2 minutes ago — newer than locked-victim, still evicted first!)
                (
                    f"succeeded-{i % 50}",
                    f"198.51.100.{(i % 200) + 1}",
                    1,
                    profiles.iso(now_dt - timedelta(seconds=120 - (i % 60))),
                )
                for i in range(5_025)
            ]
            + [
                # 5,030 expired (>15m, <24h) succeeded=0 rows
                (
                    f"expired-{i % 50}",
                    f"198.51.100.{(i % 200) + 1}",
                    0,
                    profiles.iso(now_dt - timedelta(hours=2, seconds=i)),
                )
                for i in range(5_030)
            ]
            + [
                # >24h rows in both ISO and SQLite CURRENT_TIMESTAMP formats
                ("aged-iso", "192.0.2.9", 0, profiles.iso(now_dt - timedelta(days=2))),
                ("aged-space", "192.0.2.10", 0, "2026-11-30 08:00:00"),
            ],
        )
        con.commit()

    # Authenticate retention-reader and verify cap <= 10,000, >24h rows pruned,
    # same-day <24h space-delimited row preserved, and locked-victim's active lockout stays enforced!
    assert (
        profiles.authenticate_local("retention-reader", reader_input, "203.0.113.60")
        is not None
    )
    with pytest.raises(profiles.LoginRateLimitError):
        profiles.authenticate_local("locked-victim", locked_input, "203.0.113.77")

    with profiles.auth_connect() as con:
        count_after_auth = con.execute("SELECT COUNT(*) FROM login_attempts").fetchone()[0]
        aged_remaining = con.execute(
            "SELECT COUNT(*) FROM login_attempts WHERE normalized_username IN ('aged-iso', 'aged-space')"
        ).fetchone()[0]
        space_recent_remaining = con.execute(
            "SELECT COUNT(*) FROM login_attempts WHERE normalized_username='space-ts-recent'"
        ).fetchone()[0]
        victim_remaining = con.execute(
            "SELECT COUNT(*) FROM login_attempts WHERE normalized_username='locked-victim' AND succeeded=0"
        ).fetchone()[0]
    assert count_after_auth == auth_retention.LOGIN_ATTEMPTS_MAX_ROWS
    assert aged_remaining == 0
    assert space_recent_remaining == 1
    assert victim_remaining == profiles.LOGIN_FAILURE_LIMIT


def test_prune_auth_registry_preserves_active_sessions_and_unexpired_auth_state(
    identity_store, monkeypatch
):
    now_dt = datetime(2026, 12, 2, 12, 0, 0, tzinfo=UTC)
    monkeypatch.setattr(profiles, "utc_now", lambda: now_dt)

    reader_input = _synthetic_input("active-reader")
    reader = profiles.create_account(
        "active-reader", reader_input, display_name="Active Reader"
    )
    sso_reader = profiles.create_oidc_account(
        "https://idp.example.test",
        "sso-subject-keep",
        "sso-keep@example.test",
        "SSO Reader",
    )

    # 1) Seed active sessions (password + OIDC with #437 metadata + SSO enrollment verification)
    # alongside <7d and >7d revoked/expired sessions (including SQLite CURRENT_TIMESTAMP format).
    active_pw_session, _ = profiles.create_session(
        reader["id"],
        client_label="Firefox on macOS",
        auth_method="password",
        ip_prefix="198.51.100.0/24",
    )
    active_sso_session, _ = profiles.create_session(
        sso_reader["id"],
        client_label="Safari on iPad",
        auth_method="oidc",
        ip_prefix="2001:db8:abcd::/48",
    )
    profiles.mark_session_enrollment_verified(active_sso_session)

    recent_revoked_iso, _ = profiles.create_session(reader["id"], client_label="Recent ISO")
    recent_revoked_space, _ = profiles.create_session(reader["id"], client_label="Recent Space")
    recent_expired_session, _ = profiles.create_session(reader["id"], client_label="Recent Expired")
    old_revoked_session, _ = profiles.create_session(reader["id"], client_label="Old Revoked")
    old_expired_session, _ = profiles.create_session(reader["id"], client_label="Old Expired")

    with profiles.auth_connect() as con:
        con.execute(
            "UPDATE auth_sessions SET revoked_at=? WHERE token_hash=?",
            (
                profiles.iso(now_dt - timedelta(days=3)),
                hashlib.sha256(recent_revoked_iso.encode()).hexdigest(),
            ),
        )
        con.execute(
            "UPDATE auth_sessions SET revoked_at=? WHERE token_hash=?",
            (
                (now_dt - timedelta(days=2)).strftime("%Y-%m-%d %H:%M:%S"),
                hashlib.sha256(recent_revoked_space.encode()).hexdigest(),
            ),
        )
        con.execute(
            "UPDATE auth_sessions SET idle_expires_at=? WHERE token_hash=?",
            (
                profiles.iso(now_dt - timedelta(hours=6)),
                hashlib.sha256(recent_expired_session.encode()).hexdigest(),
            ),
        )
        con.execute(
            "UPDATE auth_sessions SET revoked_at=? WHERE token_hash=?",
            (
                (now_dt - timedelta(days=8)).strftime("%Y-%m-%d %H:%M:%S"),
                hashlib.sha256(old_revoked_session.encode()).hexdigest(),
            ),
        )
        con.execute(
            "UPDATE auth_sessions SET idle_expires_at=? WHERE token_hash=?",
            (
                profiles.iso(now_dt - timedelta(days=9)),
                hashlib.sha256(old_expired_session.encode()).hexdigest(),
            ),
        )

    # 2) Seed unexpired and expired OIDC auth_transactions (login, link, enroll),
    # including space-delimited and Z-suffixed unexpired timestamps on the same UTC date.
    profiles.create_oidc_transaction(
        state="state-login-live",
        csrf="csrf-login-live",
        nonce="nonce-login-live",
        verifier="verifier-login-live",
        purpose="login",
        account_id=None,
    )
    profiles.create_oidc_transaction(
        state="state-link-live",
        csrf="csrf-link-live",
        nonce="nonce-link-live",
        verifier="verifier-link-live",
        purpose="link",
        account_id=reader["id"],
        session_token=active_pw_session,
    )
    profiles.create_oidc_transaction(
        state="state-enroll-live",
        csrf="csrf-enroll-live",
        nonce="nonce-enroll-live",
        verifier="verifier-enroll-live",
        purpose="enroll",
        account_id=sso_reader["id"],
        session_token=active_sso_session,
    )
    profiles.create_oidc_transaction(
        state="state-expired",
        csrf="csrf-expired",
        nonce="nonce-expired",
        verifier="verifier-expired",
        purpose="login",
        account_id=None,
    )
    with profiles.auth_connect() as con:
        # Format unexpired link/enroll timestamps with space and Z to prove format-agnostic preservation.
        con.execute(
            "UPDATE auth_transactions SET expires_at=? WHERE state_hash=?",
            (
                (now_dt + timedelta(minutes=8)).strftime("%Y-%m-%d %H:%M:%S"),
                hashlib.sha256(b"state-link-live").hexdigest(),
            ),
        )
        con.execute(
            "UPDATE auth_transactions SET expires_at=? WHERE state_hash=?",
            (
                (now_dt + timedelta(minutes=9)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                hashlib.sha256(b"state-enroll-live").hexdigest(),
            ),
        )
        con.execute(
            "UPDATE auth_transactions SET expires_at=? WHERE state_hash=?",
            (
                profiles.iso(now_dt - timedelta(seconds=1)),
                hashlib.sha256(b"state-expired").hexdigest(),
            ),
        )

    # 3) Seed unexpired & expired lockout_notice:* entries plus operational auth_meta keys.
    active_notice_key = profiles._lockout_notice_key("active-reader", "203.0.113.55")
    active_space_notice_key = profiles._lockout_notice_key("active-reader", "203.0.113.56")
    expired_notice_key = profiles._lockout_notice_key("active-reader", "203.0.113.57")
    erasure_meta_key = f"{profiles.ERASURE_PENDING_PREFIX}dangling-acct"
    with profiles.auth_connect() as con:
        con.executemany(
            "INSERT OR REPLACE INTO auth_meta(key, value) VALUES (?, ?)",
            [
                (active_notice_key, profiles.iso(now_dt + timedelta(minutes=12))),
                (
                    active_space_notice_key,
                    (now_dt + timedelta(minutes=10)).strftime("%Y-%m-%d %H:%M:%S"),
                ),
                (expired_notice_key, profiles.iso(now_dt - timedelta(minutes=1))),
                ("legacy_api_tokens_migrated", "1"),
                (erasure_meta_key, '{"profile_id":"orphan"}'),
            ],
        )

    # 4) Seed active, <=30d revoked, and >30d revoked API and feed tokens, and warm active caches.
    active_token = profiles.create_profile_api_token(reader["profile_id"], "Active token")
    recent_revoked_token = profiles.create_profile_api_token(
        reader["profile_id"], "Recent revoked"
    )
    old_revoked_token = profiles.create_profile_api_token(
        reader["profile_id"], "Old revoked"
    )
    active_feed_token = profiles.create_profile_feed_token(
        reader["profile_id"], "Active feed token"
    )
    recent_revoked_feed_token = profiles.create_profile_feed_token(
        reader["profile_id"], "Recent revoked feed"
    )
    old_revoked_feed_token = profiles.create_profile_feed_token(
        reader["profile_id"], "Old revoked feed"
    )
    assert profiles.authenticate_api_token(active_token["token"]) is not None
    assert profiles.has_cached_api_token(active_token["token"]) is True
    assert profiles.authenticate_feed_token(active_feed_token["token"]) is not None
    assert profiles.has_cached_feed_token(active_feed_token["token"]) is True

    with profiles.auth_connect() as con:
        con.execute(
            "UPDATE api_tokens SET revoked_at=? WHERE id=?",
            (profiles.iso(now_dt - timedelta(days=5)), recent_revoked_token["id"]),
        )
        con.execute(
            "UPDATE api_tokens SET revoked_at=? WHERE id=?",
            (profiles.iso(now_dt - timedelta(days=31)), old_revoked_token["id"]),
        )
        con.execute(
            "UPDATE feed_tokens SET revoked_at=? WHERE id=?",
            (profiles.iso(now_dt - timedelta(days=5)), recent_revoked_feed_token["id"]),
        )
        con.execute(
            "UPDATE feed_tokens SET revoked_at=? WHERE id=?",
            (profiles.iso(now_dt - timedelta(days=31)), old_revoked_feed_token["id"]),
        )

    # Take pre-prune snapshot for disaster-recovery verification, then run scheduled prune.
    pre_prune_snapshot = backups.create_auth_backup()
    summary = auth_retention.prune_auth_registry(now=now_dt)

    assert summary["pruned_sessions"] == 2
    assert summary["pruned_api_tokens"] == 1
    assert summary["pruned_feed_tokens"] == 1
    assert summary["pruned_transactions"] == 1
    assert summary["pruned_lockout_notices"] == 1
    assert (profiles.auth_path().stat().st_mode & 0o777) == 0o600

    # Active sessions & metadata & enrollment_verified_at remain 100% live and valid!
    resolved_pw = profiles.resolve_session(active_pw_session)
    assert resolved_pw is not None and resolved_pw["id"] == reader["id"]
    listed_pw = profiles.list_account_sessions(
        reader["id"],
        current_token_hash=hashlib.sha256(active_pw_session.encode()).hexdigest(),
    )
    assert len(listed_pw) == 1
    assert listed_pw[0]["client_label"] == "Firefox on macOS"
    assert listed_pw[0]["ip_prefix"] == "198.51.100.0/24"
    assert listed_pw[0]["is_current"] is True

    resolved_sso = profiles.resolve_session(active_sso_session)
    assert resolved_sso is not None and resolved_sso["id"] == sso_reader["id"]
    assert resolved_sso["enrollment_verified"] is True

    with profiles.auth_connect() as con:
        remaining_session_hashes = {
            row["token_hash"]
            for row in con.execute("SELECT token_hash FROM auth_sessions").fetchall()
        }
        remaining_meta = {
            row["key"]: row["value"]
            for row in con.execute("SELECT key, value FROM auth_meta").fetchall()
        }
        remaining_token_ids = {
            row["id"] for row in con.execute("SELECT id FROM api_tokens").fetchall()
        }
        remaining_feed_token_ids = {
            row["id"] for row in con.execute("SELECT id FROM feed_tokens").fetchall()
        }
        oidc_count = con.execute(
            "SELECT COUNT(*) FROM oidc_identities WHERE account_id=?",
            (sso_reader["id"],),
        ).fetchone()[0]

    assert hashlib.sha256(active_pw_session.encode()).hexdigest() in remaining_session_hashes
    assert hashlib.sha256(active_sso_session.encode()).hexdigest() in remaining_session_hashes
    assert hashlib.sha256(recent_revoked_iso.encode()).hexdigest() in remaining_session_hashes
    assert hashlib.sha256(recent_revoked_space.encode()).hexdigest() in remaining_session_hashes
    assert hashlib.sha256(recent_expired_session.encode()).hexdigest() in remaining_session_hashes
    assert hashlib.sha256(old_revoked_session.encode()).hexdigest() not in remaining_session_hashes
    assert hashlib.sha256(old_expired_session.encode()).hexdigest() not in remaining_session_hashes

    # Unexpired OIDC transactions (login, link, enroll) remain consumable; expired one is gone.
    assert (
        profiles.consume_oidc_transaction("state-login-live", "csrf-login-live")
        is not None
    )
    assert (
        profiles.consume_oidc_transaction(
            "state-link-live", "csrf-link-live", session_token=active_pw_session
        )
        is not None
    )
    assert (
        profiles.consume_oidc_transaction(
            "state-enroll-live", "csrf-enroll-live", session_token=active_sso_session
        )
        is not None
    )
    assert profiles.consume_oidc_transaction("state-expired", "csrf-expired") is None

    # Unexpired lockout notices and operational auth_meta keys remain intact.
    assert active_notice_key in remaining_meta
    assert active_space_notice_key in remaining_meta
    assert expired_notice_key not in remaining_meta
    assert remaining_meta.get("legacy_api_tokens_migrated") == "1"
    assert erasure_meta_key in remaining_meta
    assert oidc_count == 1

    # Active API and feed tokens and their digest caches remain intact, and <=30d revoked tokens stay visible.
    assert active_token["id"] in remaining_token_ids
    assert recent_revoked_token["id"] in remaining_token_ids
    assert old_revoked_token["id"] not in remaining_token_ids
    assert profiles.has_cached_api_token(active_token["token"]) is True
    assert profiles.authenticate_api_token(active_token["token"]) is not None
    assert active_feed_token["id"] in remaining_feed_token_ids
    assert recent_revoked_feed_token["id"] in remaining_feed_token_ids
    assert old_revoked_feed_token["id"] not in remaining_feed_token_ids
    assert profiles.has_cached_feed_token(active_feed_token["token"]) is True
    assert profiles.authenticate_feed_token(active_feed_token["token"]) is not None

    # 5) Disaster-recovery restore purges all sessions, flushes token digest caches, revokes active tokens,
    # preserves <=30d revoked tokens, and prunes >30d revoked tokens.
    backups.restore_auth_backup(pre_prune_snapshot["id"])
    assert profiles.has_cached_api_token(active_token["token"]) is False
    assert profiles.has_cached_feed_token(active_feed_token["token"]) is False
    with profiles.auth_connect() as con:
        restored_sessions = con.execute("SELECT COUNT(*) FROM auth_sessions").fetchone()[0]
        restored_tokens = {
            row["id"]: row["revoked_at"]
            for row in con.execute("SELECT id, revoked_at FROM api_tokens").fetchall()
        }
        restored_feed_tokens = {
            row["id"]: row["revoked_at"]
            for row in con.execute("SELECT id, revoked_at FROM feed_tokens").fetchall()
        }
    assert restored_sessions == 0
    assert active_token["id"] in restored_tokens
    assert restored_tokens[active_token["id"]] is not None
    assert recent_revoked_token["id"] in restored_tokens
    assert restored_tokens[recent_revoked_token["id"]] is not None
    assert old_revoked_token["id"] not in restored_tokens
    assert active_feed_token["id"] in restored_feed_tokens
    assert restored_feed_tokens[active_feed_token["id"]] is not None
    assert recent_revoked_feed_token["id"] in restored_feed_tokens
    assert restored_feed_tokens[recent_revoked_feed_token["id"]] is not None
    assert old_revoked_feed_token["id"] not in restored_feed_tokens


def test_prune_auth_registry_deletes_expired_api_tokens_after_30_days(
    identity_store, monkeypatch
):
    now_dt = datetime(2026, 12, 6, 12, 0, 0, tzinfo=UTC)
    monkeypatch.setattr(profiles, "utc_now", lambda: now_dt)

    reader = profiles.create_account("expiry-retention-reader", _synthetic_input("expiry"))
    never_token = profiles.create_profile_api_token(
        reader["profile_id"], "Never expires", expiration="never"
    )
    future_token = profiles.create_profile_api_token(
        reader["profile_id"], "Future expiry", expiration="30d"
    )
    recent_expired = profiles.create_profile_api_token(
        reader["profile_id"], "Recently expired", expiration="7d"
    )
    old_expired_iso = profiles.create_profile_api_token(
        reader["profile_id"], "Old expired ISO", expiration="7d"
    )
    old_expired_space = profiles.create_profile_api_token(
        reader["profile_id"], "Old expired SQLite", expiration="7d"
    )

    assert profiles.authenticate_api_token(never_token["token"]) is not None
    assert profiles.authenticate_api_token(old_expired_iso["token"]) is not None
    assert profiles.has_cached_api_token(old_expired_iso["token"]) is True

    with profiles.auth_connect() as con:
        con.execute(
            "UPDATE api_tokens SET expires_at=? WHERE id=?",
            (profiles.iso(now_dt - timedelta(days=10)), recent_expired["id"]),
        )
        con.execute(
            "UPDATE api_tokens SET expires_at=? WHERE id=?",
            (profiles.iso(now_dt - timedelta(days=31)), old_expired_iso["id"]),
        )
        con.execute(
            "UPDATE api_tokens SET expires_at=? WHERE id=?",
            (
                (now_dt - timedelta(days=32)).strftime("%Y-%m-%d %H:%M:%S"),
                old_expired_space["id"],
            ),
        )

    summary = auth_retention.prune_auth_registry(now=now_dt)
    assert summary["pruned_api_tokens"] == 2
    assert profiles.has_cached_api_token(old_expired_iso["token"]) is False
    assert profiles.has_cached_api_token(never_token["token"]) is True

    with profiles.auth_connect() as con:
        remaining_ids = {
            row["id"] for row in con.execute("SELECT id FROM api_tokens").fetchall()
        }
    assert never_token["id"] in remaining_ids
    assert future_token["id"] in remaining_ids
    assert recent_expired["id"] in remaining_ids
    assert old_expired_iso["id"] not in remaining_ids
    assert old_expired_space["id"] not in remaining_ids


def test_prune_auth_registry_deletes_expired_feed_tokens_after_30_days_and_tolerates_missing_table(
    identity_store, monkeypatch, tmp_path: Path
):
    import shutil
    import sqlite3

    now_dt = datetime(2026, 12, 6, 12, 0, 0, tzinfo=UTC)
    monkeypatch.setattr(profiles, "utc_now", lambda: now_dt)

    reader = profiles.create_account("feed-expiry-reader", _synthetic_input("feed-expiry"))
    never_token = profiles.create_profile_feed_token(
        reader["profile_id"], "Never expires", expiration="never"
    )
    future_token = profiles.create_profile_feed_token(
        reader["profile_id"], "Future expiry", expiration="30d"
    )
    recent_expired = profiles.create_profile_feed_token(
        reader["profile_id"], "Recently expired", expiration="7d"
    )
    old_expired_iso = profiles.create_profile_feed_token(
        reader["profile_id"], "Old expired ISO", expiration="7d"
    )
    old_expired_space = profiles.create_profile_feed_token(
        reader["profile_id"], "Old expired SQLite", expiration="7d"
    )

    assert profiles.authenticate_feed_token(never_token["token"]) is not None
    assert profiles.authenticate_feed_token(old_expired_iso["token"]) is not None
    assert profiles.has_cached_feed_token(old_expired_iso["token"]) is True

    with profiles.auth_connect() as con:
        con.execute(
            "UPDATE feed_tokens SET expires_at=? WHERE id=?",
            (profiles.iso(now_dt - timedelta(days=10)), recent_expired["id"]),
        )
        con.execute(
            "UPDATE feed_tokens SET expires_at=? WHERE id=?",
            (profiles.iso(now_dt - timedelta(days=31)), old_expired_iso["id"]),
        )
        con.execute(
            "UPDATE feed_tokens SET expires_at=? WHERE id=?",
            (
                (now_dt - timedelta(days=32)).strftime("%Y-%m-%d %H:%M:%S"),
                old_expired_space["id"],
            ),
        )

    summary = auth_retention.prune_auth_registry(now=now_dt)
    assert summary["pruned_feed_tokens"] == 2
    assert profiles.has_cached_feed_token(old_expired_iso["token"]) is False
    assert profiles.has_cached_feed_token(never_token["token"]) is True

    with profiles.auth_connect() as con:
        remaining_ids = {
            row["id"] for row in con.execute("SELECT id FROM feed_tokens").fetchall()
        }
    assert never_token["id"] in remaining_ids
    assert future_token["id"] in remaining_ids
    assert recent_expired["id"] in remaining_ids
    assert old_expired_iso["id"] not in remaining_ids
    assert old_expired_space["id"] not in remaining_ids

    # Pre-62835283 snapshots without a feed_tokens table prune cleanly.
    legacy_auth_copy = tmp_path / "legacy-auth-copy.sqlite3"
    shutil.copyfile(profiles.auth_path(), legacy_auth_copy)
    legacy_auth_copy.chmod(0o600)
    with sqlite3.connect(legacy_auth_copy) as con:
        con.execute("DROP TABLE feed_tokens")
        con.commit()
    legacy_summary = auth_retention.prune_auth_registry(
        now=now_dt, db_path=legacy_auth_copy
    )
    assert legacy_summary["pruned_feed_tokens"] == 0


@pytest.mark.parametrize(
    "err_code",
    [errno.EPERM, getattr(errno, "EOPNOTSUPP", errno.ENOTSUP)],
)
def test_prune_auth_registry_tolerates_host_mount_chmod_errors(
    identity_store, monkeypatch, err_code: int
):
    from afterword_engine import file_permissions

    file_permissions.clear_chmod_warning_cache()
    try:
        now_dt = datetime(2026, 12, 2, 12, 0, 0, tzinfo=UTC)
        old_ts = profiles.iso(now_dt - timedelta(days=3))
        with profiles.auth_connect() as con:
            con.execute(
                "INSERT INTO login_attempts(normalized_username, remote_address, succeeded, attempted_at) "
                "VALUES ('old-user', '203.0.113.10', 0, ?)",
                (old_ts,),
            )

        auth_db = profiles.auth_path()
        real_chmod = Path.chmod

        def fake_chmod(self: Path, mode: int, *, follow_symlinks: bool = True):
            if str(self).startswith(str(auth_db)):
                raise OSError(err_code, "chmod blocked on host mount")
            return real_chmod(self, mode, follow_symlinks=follow_symlinks)

        monkeypatch.setattr(Path, "chmod", fake_chmod)
        summary = auth_retention.prune_auth_registry(now=now_dt)
        assert summary["pruned_login_attempts"] == 1

        # If the auth registry has group/other access and chmod is denied, fail closed.
        real_chmod(auth_db, 0o644)
        with pytest.raises(PermissionError, match="group or other access"):
            auth_retention.prune_auth_registry(now=now_dt)
    finally:
        file_permissions.clear_chmod_warning_cache()
