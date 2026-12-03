"""Account lockout recovery, IP/CIDR filter parsing, and CLI unlock helpers."""

from __future__ import annotations

import ipaddress
import logging
import os
import sqlite3

from .config import settings

LOGGER = logging.getLogger("afterword_engine.profiles")
LOCKOUT_NOTICE_PREFIX = "lockout_notice:"


def sanitize_log_field(value: object) -> str:
    return str(value).replace("\r", "").replace("\n", "")


def log_account_unlock(
    admin_id: str, target_account_id: str, cleared_attempts: int
) -> None:
    LOGGER.warning(
        "Account unlock completed: admin_id=%s target_account_id=%s cleared_attempts=%d",
        sanitize_log_field(admin_id),
        sanitize_log_field(target_account_id),
        int(cleared_attempts),
    )


def lockout_notice_key(normalized_username: str, bucket: str) -> str:
    return f"{LOCKOUT_NOTICE_PREFIX}{len(normalized_username)}:{normalized_username}:{bucket}"


def clear_account_lockout_notices(
    con: sqlite3.Connection,
    normalized_username: str,
    *,
    password_change_only: bool = False,
) -> None:
    prefix = f"{LOCKOUT_NOTICE_PREFIX}{len(normalized_username)}:{normalized_username}:"
    if password_change_only:
        con.execute(
            "DELETE FROM auth_meta WHERE (key>=? AND key<?) OR (key>=? AND key<?)",
            (f"{prefix}session:", f"{prefix}session;", f"{prefix}pwchange:", f"{prefix}pwchange;"),
        )
    else:
        end = f"{LOCKOUT_NOTICE_PREFIX}{len(normalized_username)}:{normalized_username};"
        con.execute("DELETE FROM auth_meta WHERE key>=? AND key<?", (prefix, end))


def clear_all_lockout_notices(con: sqlite3.Connection) -> None:
    con.execute("DELETE FROM auth_meta WHERE key>='lockout_notice:' AND key<'lockout_notice;'")


def normalize_ip(value: str | None) -> str | None:
    candidate = (value or "").strip()
    if not candidate or len(candidate) > 80:
        return None
    if candidate.startswith("["):
        if "]" not in candidate:
            return None
        host_part, _, remainder = candidate[1:].partition("]")
        if remainder:
            if not (remainder.startswith(":") and remainder[1:].isdigit()):
                return None
            port = int(remainder[1:])
            if port < 1 or port > 65535:
                return None
        candidate = host_part
    elif candidate.count(":") == 1:
        host_part, port_part = candidate.split(":", 1)
        if not port_part.isdigit():
            return None
        port = int(port_part)
        if port < 1 or port > 65535:
            return None
        candidate = host_part
    if "%" in candidate:
        zone_stripped, zone_id = candidate.split("%", 1)
        if not zone_id:
            return None
    else:
        zone_stripped = candidate
    try:
        parsed = ipaddress.ip_address(zone_stripped)
    except ValueError:
        return None
    if isinstance(parsed, ipaddress.IPv6Address) and parsed.ipv4_mapped is not None:
        parsed = parsed.ipv4_mapped
    return str(parsed)


def parse_unlock_ip_filter(
    raw_value: str,
) -> ipaddress.IPv4Address | ipaddress.IPv6Address | ipaddress.IPv4Network | ipaddress.IPv6Network:
    candidate = (raw_value or "").strip()
    if not candidate or len(candidate) > 80:
        raise ValueError("Enter a valid IP address or /24 or /48 CIDR.")
    if "/" in candidate:
        if candidate.count("/") != 1:
            raise ValueError("Enter a valid IP address or /24 or /48 CIDR.")
        addr_part, prefix_part = candidate.split("/", 1)
        if not prefix_part.isdigit():
            raise ValueError("Enter a valid IP address or /24 or /48 CIDR.")
        prefix = int(prefix_part)
        try:
            parsed_addr = ipaddress.ip_address(addr_part.strip())
        except ValueError as exc:
            raise ValueError("Enter a valid IP address or /24 or /48 CIDR.") from exc
        if isinstance(parsed_addr, ipaddress.IPv6Address) and parsed_addr.ipv4_mapped is not None:
            parsed_addr = parsed_addr.ipv4_mapped
        if isinstance(parsed_addr, ipaddress.IPv4Address):
            if prefix != 24:
                raise ValueError("IPv4 CIDR unlocks only support /24 networks.")
            return ipaddress.ip_network(f"{parsed_addr}/24", strict=False)
        if prefix != 48:
            raise ValueError("IPv6 CIDR unlocks only support /48 networks.")
        return ipaddress.ip_network(f"{parsed_addr}/48", strict=False)
    normalized_ip = normalize_ip(candidate)
    if normalized_ip is None:
        raise ValueError("Enter a valid IP address or /24 or /48 CIDR.")
    return ipaddress.ip_address(normalized_ip)


def extract_attempt_ip(
    remote_address: str | None,
) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    cleaned = (remote_address or "").strip()
    if not cleaned or cleaned.startswith("session:"):
        return None
    if cleaned.startswith("pwchange:"):
        cleaned = cleaned[9:].strip()
    normalized = normalize_ip(cleaned)
    if normalized is None:
        return None
    return ipaddress.ip_address(normalized)


def attempt_ip_matches_filter(
    parsed_ip: ipaddress.IPv4Address | ipaddress.IPv6Address | None,
    ip_filter: ipaddress.IPv4Address | ipaddress.IPv6Address | ipaddress.IPv4Network | ipaddress.IPv6Network,
) -> bool:
    if parsed_ip is None:
        return False
    if isinstance(ip_filter, (ipaddress.IPv4Network, ipaddress.IPv6Network)):
        return parsed_ip.version == ip_filter.version and parsed_ip in ip_filter
    return parsed_ip == ip_filter


def format_zero_match_guidance(
    username: str,
    normalized_target: str | None,
    *,
    sessions_only: bool,
) -> str:
    safe_user = sanitize_log_field(username)
    if normalized_target is not None:
        base = (
            f"No failed sign-in attempts matched {sanitize_log_field(normalized_target)} "
            f"for account {safe_user}."
        )
    elif sessions_only:
        base = f"No failed session password confirmation attempts matched account {safe_user}."
    else:
        base = f"No failed sign-in attempts matched account {safe_user}."
    has_service_secret = bool(
        settings.service_secret.strip() or os.environ.get("ENGINE_SERVICE_SECRET", "").strip()
    )
    if not has_service_secret:
        return (
            f"{base} ENGINE_SERVICE_SECRET is not set, so forwarded client IPs are ignored "
            "and password rate limiting shares the caller peer IP bucket (for example a reverse "
            "proxy, Docker bridge, or 127.0.0.1). Set ENGINE_SERVICE_SECRET (and ADDRESS_HEADER "
            "behind a reverse proxy) for per-client IP buckets, pass --sessions for /account "
            "session lockouts, or omit --ip to unlock all buckets for this account."
        )
    if normalized_target is not None:
        return (
            f"{base} Check the client IP or /24 or /48 CIDR logged by the engine, pass --sessions "
            "for session-only /account lockouts, or omit --ip to unlock all buckets for this account."
        )
    return base


def unlock_account(account_id: str, *, admin_id: str = "cli") -> dict:
    from . import profiles

    with profiles.auth_connect() as con:
        con.execute("BEGIN IMMEDIATE")
        target = con.execute(
            "SELECT id,username,normalized_username,has_local_username,display_name FROM accounts WHERE id=?",
            (account_id,),
        ).fetchone()
        if not target:
            con.rollback()
            raise LookupError("Account not found.")
        cleared = con.execute(
            "DELETE FROM login_attempts WHERE normalized_username=? AND succeeded=0",
            (target["normalized_username"],),
        ).rowcount
        clear_account_lockout_notices(con, target["normalized_username"])
        con.commit()
    log_account_unlock(admin_id, target["id"], int(cleared))
    return {
        "unlocked": True,
        "account_id": target["id"],
        "username": target["username"],
        "has_local_username": profiles._row_has_local_username(target),
        "display_name": target["display_name"],
        "cleared_attempts": int(cleared),
    }


def unlock_username(
    username: str,
    remote_address: str | None = None,
    *,
    sessions_only: bool = False,
    admin_id: str = "cli",
) -> dict:
    from . import profiles

    clean = username.strip()
    if not clean:
        raise ValueError("Enter a valid username.")
    if sessions_only and remote_address is not None:
        raise ValueError("Cannot combine --sessions with --ip.")
    ip_filter = parse_unlock_ip_filter(remote_address) if remote_address is not None else None
    normalized = profiles.normalize_username(clean)
    with profiles.auth_connect() as con:
        con.execute("BEGIN IMMEDIATE")
        target = con.execute(
            "SELECT id,username,normalized_username FROM accounts WHERE normalized_username=? OR id=?",
            (normalized, clean),
        ).fetchone()
        if not target:
            con.rollback()
            raise LookupError(f"Account not found: {clean}")
        account_norm = target["normalized_username"]
        if ip_filter is not None:
            candidate_rows = con.execute(
                "SELECT id,remote_address,session_bucket FROM login_attempts "
                "WHERE normalized_username=? AND succeeded=0",
                (account_norm,),
            ).fetchall()
            matched_ids: set[int] = set()
            matched_buckets: set[str] = set()
            paired_sessions: set[str] = set()
            for row in candidate_rows:
                parsed_ip = extract_attempt_ip(row["remote_address"])
                if attempt_ip_matches_filter(parsed_ip, ip_filter):
                    matched_ids.add(int(row["id"]))
                    matched_buckets.add(row["remote_address"])
                    if row["session_bucket"]:
                        paired_sessions.add(row["session_bucket"])
            if paired_sessions:
                for row in candidate_rows:
                    if row["session_bucket"] in paired_sessions:
                        matched_ids.add(int(row["id"]))
                        matched_buckets.add(row["remote_address"])
            if matched_ids:
                placeholders = ",".join("?" for _ in matched_ids)
                cleared = con.execute(
                    f"DELETE FROM login_attempts WHERE id IN ({placeholders})",
                    tuple(sorted(matched_ids)),
                ).rowcount
            else:
                cleared = 0
            notice_buckets = set(matched_buckets) | set(paired_sessions)
            if isinstance(ip_filter, (ipaddress.IPv4Address, ipaddress.IPv6Address)):
                canonical_ip = str(ip_filter)
                notice_buckets.add(canonical_ip)
                notice_buckets.add(f"pwchange:{canonical_ip}")
            else:
                prefix = f"{LOCKOUT_NOTICE_PREFIX}{len(account_norm)}:{account_norm}:"
                end = f"{LOCKOUT_NOTICE_PREFIX}{len(account_norm)}:{account_norm};"
                existing_notices = con.execute(
                    "SELECT key FROM auth_meta WHERE key>=? AND key<?", (prefix, end)
                ).fetchall()
                for notice_row in existing_notices:
                    bucket_suffix = str(notice_row["key"])[len(prefix) :]
                    if attempt_ip_matches_filter(extract_attempt_ip(bucket_suffix), ip_filter):
                        notice_buckets.add(bucket_suffix)
            if notice_buckets:
                notice_keys = tuple(
                    lockout_notice_key(account_norm, b) for b in sorted(notice_buckets)
                )
                placeholders = ",".join("?" for _ in notice_keys)
                con.execute(
                    f"DELETE FROM auth_meta WHERE key IN ({placeholders})",
                    notice_keys,
                )
        elif sessions_only:
            cleared = con.execute(
                "DELETE FROM login_attempts WHERE normalized_username=? AND succeeded=0 AND ("
                "session_bucket IS NOT NULL OR "
                "(remote_address>='session:' AND remote_address<'session;') OR "
                "(remote_address>='pwchange:' AND remote_address<'pwchange;')"
                ")",
                (account_norm,),
            ).rowcount
            clear_account_lockout_notices(con, account_norm, password_change_only=True)
        else:
            cleared = con.execute(
                "DELETE FROM login_attempts WHERE normalized_username=? AND succeeded=0",
                (account_norm,),
            ).rowcount
            clear_account_lockout_notices(con, account_norm)
        con.commit()
    log_account_unlock(admin_id, target["id"], int(cleared))
    return {
        "unlocked": True,
        "account_id": target["id"],
        "username": target["username"],
        "cleared_attempts": int(cleared),
    }


def unlock_all_accounts(*, admin_id: str = "cli") -> dict:
    from . import profiles

    with profiles.auth_connect() as con:
        con.execute("BEGIN IMMEDIATE")
        cleared = con.execute("DELETE FROM login_attempts WHERE succeeded=0").rowcount
        clear_all_lockout_notices(con)
        con.commit()
    log_account_unlock(admin_id, "all", int(cleared))
    return {"unlocked": True, "cleared_attempts": int(cleared)}
