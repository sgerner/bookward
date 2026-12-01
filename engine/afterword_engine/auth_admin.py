"""Operator commands for identity-registry and restore-journal disaster recovery."""

import argparse
import logging
import os
import sys

from .backups import (
    AUTH_BACKUP_ID,
    auth_backup_directory,
    clear_interrupted_restore_journal,
    restore_auth_backup,
)
from .config import settings
from .database import is_profile_tombstoned
from .profiles import (
    _parse_unlock_ip_filter,
    _sanitize_log_field,
    auth_path,
    profile_ids,
    profiles_journal_summary,
    unlock_all_accounts,
    unlock_username,
)
from .tenancy import ProfileDeletedError, profile_scope

LOGGER = logging.getLogger(__name__)


def _format_zero_match_guidance(
    username: str,
    normalized_target: str | None,
    *,
    sessions_only: bool,
) -> str:
    safe_user = _sanitize_log_field(username)
    if normalized_target is not None:
        base = f"No failed sign-in attempts matched {_sanitize_log_field(normalized_target)} for account {safe_user}."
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


def main(argv: list[str] | None = None):
    parser = argparse.ArgumentParser(description="Bookward account-registry recovery and restore-journal controls")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="List identity-registry snapshots")
    unlock = commands.add_parser(
        "unlock",
        help="Clear failed sign-in attempts without restoring snapshots or revoking sessions",
    )
    unlock.add_argument(
        "username",
        nargs="?",
        help="Username or account ID to unlock (omit with --all to clear all accounts)",
    )
    unlock.add_argument(
        "--ip",
        dest="remote_address",
        default=None,
        help="Optional client IP address or /24 (IPv4) / /48 (IPv6) CIDR to unlock",
    )
    unlock.add_argument(
        "--sessions",
        action="store_true",
        dest="sessions_only",
        help="Clear only authenticated session password-confirmation lockouts for the account",
    )
    unlock.add_argument(
        "--all",
        action="store_true",
        dest="unlock_all",
        help="Clear failed sign-in attempts across all accounts",
    )
    restore = commands.add_parser("restore", help="Restore a snapshot and revoke every session and API token")
    restore.add_argument("snapshot_id")
    restore.add_argument("--confirm", action="store_true", help="Confirm this operator recovery")
    fenced = commands.add_parser(
        "fenced",
        aliases=["journals", "list-fenced"],
        help="List profiles fenced by an interrupted restore journal",
    )
    fenced.add_argument(
        "--all",
        action="store_true",
        dest="show_all",
        help="Show restore-journal status for all profiles, including unfenced ones",
    )
    clear_journal = commands.add_parser(
        "clear-journal",
        aliases=["clear-restore-journal"],
        help="Clear a profile restore journal without rolling back the database",
    )
    clear_journal.add_argument(
        "profile_id",
        help="Profile ID to unfence (for example 'legacy' or a user profile ID)",
    )
    clear_journal.add_argument(
        "--confirm",
        action="store_true",
        help="Confirm clearing the restore journal without automatic rollback",
    )
    args = parser.parse_args(argv)
    if args.command == "list":
        directory = auth_backup_directory()
        if not directory.is_dir():
            print("No identity-registry snapshots found.")
            return
        for path in sorted(directory.iterdir(), key=lambda item: item.name):
            if path.is_file() and not path.is_symlink() and AUTH_BACKUP_ID.fullmatch(path.stem):
                print(f"{path.stem}\t{path.stat().st_size} bytes")
        return
    if args.command == "unlock":
        if args.unlock_all and (
            args.username or args.remote_address is not None or args.sessions_only
        ):
            parser.error("Do not combine --all with a username, --ip, or --sessions filter")
        if not args.unlock_all and not (args.username and args.username.strip()):
            parser.error("Provide a username to unlock or pass --all")
        if args.sessions_only and args.remote_address is not None:
            parser.error("Do not combine --sessions with --ip")
        parsed_target = None
        if args.remote_address is not None:
            try:
                parsed_target = _parse_unlock_ip_filter(args.remote_address)
            except ValueError as exc:
                parser.error(str(exc))
        if not auth_path().is_file():
            print("Identity registry database not found.", file=sys.stderr)
            raise SystemExit(1)
        if args.unlock_all:
            result = unlock_all_accounts()
            print(f"Cleared {result['cleared_attempts']} failed sign-in attempts across all accounts.")
            return
        try:
            result = unlock_username(
                args.username,
                args.remote_address,
                sessions_only=args.sessions_only,
            )
        except ValueError as exc:
            parser.error(str(exc))
        except LookupError as exc:
            print(_sanitize_log_field(exc), file=sys.stderr)
            raise SystemExit(1) from exc
        normalized_target_str = str(parsed_target) if parsed_target is not None else None
        if result["cleared_attempts"] == 0:
            print(
                _format_zero_match_guidance(
                    result["username"],
                    normalized_target_str,
                    sessions_only=args.sessions_only,
                ),
                file=sys.stderr,
            )
            raise SystemExit(1)
        if normalized_target_str is not None:
            scope_note = f" from {normalized_target_str}"
        elif args.sessions_only:
            scope_note = " (session buckets)"
        else:
            scope_note = ""
        print(
            f"Unlocked account {_sanitize_log_field(result['username'])}{scope_note} "
            f"(cleared {result['cleared_attempts']} failed sign-in attempts)."
        )
        return
    if args.command in {"fenced", "journals", "list-fenced"}:
        entries = profiles_journal_summary()
        visible = entries if args.show_all else [item for item in entries if item["has_restore_journal"]]
        if not visible:
            print("No fenced profiles.")
            return
        for item in visible:
            owner = item["username"] or "-"
            journal_state = "fenced" if item["has_restore_journal"] else "clear"
            print(
                f"{item['profile_id']}\tstatus={item['profile_status']}\taccount={owner}\t{journal_state}"
            )
        return
    if args.command in {"clear-journal", "clear-restore-journal"}:
        target_profile = args.profile_id.strip()
        known_profiles = {"legacy"}
        if auth_path().is_file():
            known_profiles.update(profile_ids(active_only=False))
        if target_profile not in known_profiles:
            if target_profile != "legacy" and is_profile_tombstoned(target_profile):
                parser.error("Account deletion is incomplete; retry deleting this account")
            parser.error(f"Profile not found: {target_profile}")
        if not args.confirm:
            parser.error(
                "Clearing a restore journal skips automatic rollback and leaves the current profile database in place; pass --confirm to proceed"
            )
        try:
            with profile_scope(target_profile):
                cleared = clear_interrupted_restore_journal()
        except ProfileDeletedError as exc:
            parser.error(str(exc))
        except ValueError as exc:
            parser.error(str(exc))
        safe_profile = target_profile.replace("\r", "").replace("\n", "")
        LOGGER.warning(
            "Operator cleared restore journal without automatic rollback actor=cli profile_id=%s cleared=%s",
            safe_profile,
            cleared,
        )
        if cleared:
            print(
                f"Cleared restore journal for profile {target_profile}. "
                "Warning: automatic rollback was skipped and current database files remain in place."
            )
        else:
            print(f"No restore journal found for profile {target_profile}.")
        return
    if not args.confirm:
        parser.error("Restoring replaces the account registry; pass --confirm after stopping the engine")
    restore_auth_backup(args.snapshot_id)
    print("Identity registry restored. All sessions and API tokens were revoked.")


if __name__ == "__main__":
    main()
