"""Operator commands for identity-registry, restore-journal, and recovery-hold disaster recovery."""

import argparse
import getpass
import logging
import sqlite3
import sys

from . import google_books_access
from .auth_unlock import (
    format_zero_match_guidance as _format_zero_match_guidance,
    parse_unlock_ip_filter as _parse_unlock_ip_filter,
    sanitize_log_field as _sanitize_log_field,
    unlock_all_accounts,
    unlock_username,
)
from .backups import (
    AUTH_BACKUP_ID,
    BackupError,
    auth_backup_directory,
    clear_interrupted_restore_journal,
    dismiss_auth_recovery_hold,
    dismiss_recovery_hold,
    identity_backup_status,
    guard_against_offline_auth_restore,
    profile_restore_lock,
    restore_auth_backup,
)
from .database import (
    is_profile_tombstoned,
    private_setting,
    transaction,
    upsert_setting,
)
from .profiles import (
    auth_path,
    migrate_auth_schema,
    profile_ids,
    profiles_journal_summary,
    reset_password_by_target,
    set_account_role_by_target,
)
from .tenancy import ProfileDeletedError, profile_scope

LOGGER = logging.getLogger(__name__)
_AUTH_HOLD_TARGETS = {"auth", "auth-registry"}


def _promote_google_books_key(parser: argparse.ArgumentParser, profile_id: str) -> None:
    """Move one profile's key to the install. The key is never printed."""

    if not auth_path().is_file():
        parser.error("Identity registry database not found.")
    migrate_auth_schema(auth_path())
    if profile_id not in profile_ids():
        parser.error(f"Profile not found: {_sanitize_log_field(profile_id)}")
    setting = google_books_access.PROFILE_KEY_SETTING
    with profile_scope(profile_id):
        api_key = private_setting(setting, "").strip()
        if not api_key:
            parser.error("That profile has no readable Google Books key")
        google_books_access.save_install_key(api_key)
        if google_books_access.read_install_key() != (api_key, False):
            parser.error("The install key did not read back; the profile key was kept")
        with transaction() as con:
            upsert_setting(setting, "", connection=con)
    google_books_access.recover_profiles_using_install_key(
        retry_sparse=True, skip={profile_id}
    )
    print(
        f"Saved the Google Books key from profile {profile_id} as the install-wide key "
        "and removed the profile copy."
    )


def main(argv: list[str] | None = None):
    parser = argparse.ArgumentParser(
        description="Bookward account-registry recovery, restore-journal, and recovery-hold controls"
    )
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
    promote = commands.add_parser(
        "promote-google-books-key",
        help="Make a profile's Google Books key the install-wide key",
    )
    promote.add_argument(
        "profile_id",
        help="Profile ID that holds the key (for example 'legacy' or a user profile ID)",
    )
    promote.add_argument(
        "--confirm",
        action="store_true",
        help="Confirm sharing this key with every profile that has none of its own",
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
    holds = commands.add_parser(
        "holds",
        aliases=["list-holds", "recovery-holds"],
        help="List identity-registry and profile backup recovery holds",
    )
    holds.add_argument(
        "--all",
        action="store_true",
        dest="show_all",
        help="Show recovery-hold status for the identity registry and all profiles, including unheld ones",
    )
    release_hold = commands.add_parser(
        "release-hold",
        aliases=["clear-hold", "dismiss-hold"],
        help="Release an active backup recovery hold and resume scheduled backups and pruning",
    )
    release_hold.add_argument(
        "target",
        help="Target to release: 'auth' (or 'auth-registry') for the identity registry, or a profile ID",
    )
    release_hold.add_argument(
        "--confirm",
        action="store_true",
        help="Confirm keeping the current database or identity registry and resuming retention pruning",
    )
    set_role = commands.add_parser(
        "set-role",
        help="Promote or demote an account between user and admin roles",
    )
    set_role.add_argument(
        "username",
        help="Username or account ID to update",
    )
    set_role.add_argument(
        "role",
        choices=("user", "admin"),
        help="Target role ('user' or 'admin')",
    )
    set_role.add_argument(
        "--confirm",
        action="store_true",
        help="Confirm updating the account role (revoking active browser sessions upon demotion)",
    )
    reset_pw = commands.add_parser(
        "reset-password",
        help="Reset a local account's password to a temporary password and require a password change on next sign-in",
    )
    reset_pw.add_argument(
        "username",
        help="Username or account ID to reset",
    )
    reset_pw.add_argument(
        "--confirm",
        action="store_true",
        help="Confirm resetting the password (revoking active browser sessions and personal API tokens and clearing sign-in lockouts)",
    )
    reset_pw.add_argument(
        "--password-stdin",
        action="store_true",
        help="Read the new temporary password from standard input instead of prompting interactively",
    )
    args = parser.parse_args(argv)
    if args.command == "list":
        directory = auth_backup_directory()
        if not directory.is_dir():
            print("No identity-registry snapshots found.")
            return
        for path in sorted(directory.iterdir(), key=lambda item: item.name):
            if (
                path.is_file()
                and not path.is_symlink()
                and path.suffix == ".sqlite3"
                and AUTH_BACKUP_ID.fullmatch(path.stem)
            ):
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
        try:
            with guard_against_offline_auth_restore():
                db_path = auth_path()
                if not db_path.is_file():
                    print("Identity registry database not found.", file=sys.stderr)
                    raise SystemExit(1)
                migrate_auth_schema(db_path)
                if args.unlock_all:
                    result = unlock_all_accounts()
                    print(f"Cleared {result['cleared_attempts']} failed sign-in attempts across all accounts.")
                    return
                result = unlock_username(
                    args.username,
                    args.remote_address,
                    sessions_only=args.sessions_only,
                )
        except (BackupError, ValueError) as exc:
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
    if args.command == "promote-google-books-key":
        if not args.confirm:
            parser.error(
                "Promoting a key shares it with every profile that has none of its own; pass --confirm to proceed"
            )
        try:
            with guard_against_offline_auth_restore():
                _promote_google_books_key(parser, args.profile_id.strip())
        except (ProfileDeletedError, BackupError, ValueError) as exc:
            parser.error(str(exc))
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
        try:
            with guard_against_offline_auth_restore():
                if target_profile != "legacy":
                    try:
                        if is_profile_tombstoned(target_profile):
                            parser.error("Account deletion is incomplete; retry deleting this account")
                    except ValueError:
                        pass
                known_profiles = {"legacy"}
                if auth_path().is_file():
                    known_profiles.update(profile_ids(active_only=False))
                known_profiles.update(
                    item["profile_id"] for item in profiles_journal_summary()
                )
                if target_profile not in known_profiles:
                    parser.error(f"Profile not found: {target_profile}")
                if not args.confirm:
                    parser.error(
                        "Clearing a restore journal skips automatic rollback and leaves the current profile database in place; pass --confirm to proceed"
                    )
                with profile_scope(target_profile):
                    cleared = clear_interrupted_restore_journal()
        except (ProfileDeletedError, BackupError, ValueError) as exc:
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
    if args.command in {"holds", "list-holds", "recovery-holds"}:
        lines: list[str] = []
        if auth_path().is_file() or args.show_all:
            auth_status = identity_backup_status()
            auth_held = bool(auth_status["recovery_hold"])
            if args.show_all or auth_held:
                hold_state = "held" if auth_held else "clear"
                lines.append(f"auth-registry\tstatus=active\taccount=-\t{hold_state}")
        for item in profiles_journal_summary(include_recovery_hold=True):
            fenced_item = bool(item.get("has_restore_journal"))
            profile_held = fenced_item or bool(item.get("has_recovery_hold"))
            if not args.show_all and not profile_held:
                continue
            owner = item["username"] or "-"
            hold_state = (
                "fenced" if fenced_item else "held" if profile_held else "clear"
            )
            lines.append(
                f"{item['profile_id']}\tstatus={item['profile_status']}\taccount={owner}\t{hold_state}"
            )
        if not lines:
            print("No active recovery holds.")
            return
        for line in lines:
            print(line)
        return
    if args.command in {"release-hold", "clear-hold", "dismiss-hold"}:
        target = args.target.strip()
        if not args.confirm:
            parser.error(
                "Releasing a recovery hold resumes scheduled backups and retention pruning for the current database; pass --confirm to proceed"
            )
        try:
            with guard_against_offline_auth_restore():
                if target in _AUTH_HOLD_TARGETS:
                    with profile_restore_lock(auth_path(), purpose="release-hold"):
                        result = dismiss_auth_recovery_hold(confirm=True)
                        had_hold = bool(result.get("released"))
                else:
                    known_profiles = {"legacy"}
                    if auth_path().is_file():
                        known_profiles.update(profile_ids(active_only=False))
                    if target not in known_profiles:
                        known_profiles.update(
                            item["profile_id"]
                            for item in profiles_journal_summary(
                                include_recovery_hold=True
                            )
                        )
                    if target not in known_profiles:
                        safe_target = target.replace("\r", "").replace("\n", "")
                        if target != "legacy" and is_profile_tombstoned(target):
                            parser.error(
                                "Account deletion is incomplete; retry deleting this account"
                            )
                        parser.error(f"Profile not found: {safe_target}")
                    with (
                        profile_scope(target),
                        profile_restore_lock(purpose="release-hold"),
                    ):
                        result = dismiss_recovery_hold(confirm=True)
                        had_hold = bool(result.get("released"))
        except (ProfileDeletedError, BackupError, ValueError) as exc:
            parser.error(str(exc))
        if target in _AUTH_HOLD_TARGETS:
            LOGGER.warning(
                "Operator released identity-registry recovery hold actor=cli target=auth-registry released=%s",
                had_hold,
            )
            if had_hold:
                print(
                    "Released recovery hold for auth-registry. "
                    "Scheduled backups and retention pruning may resume."
                )
            else:
                print("No active recovery hold found for auth-registry.")
            return
        safe_profile = target.replace("\r", "").replace("\n", "")
        LOGGER.warning(
            "Operator released recovery hold actor=cli profile_id=%s released=%s",
            safe_profile,
            had_hold,
        )
        if had_hold:
            print(
                f"Released recovery hold for profile {target}. "
                "Scheduled backups and retention pruning may resume."
            )
        else:
            print(f"No active recovery hold found for profile {target}.")
        return
    if args.command == "set-role":
        target_account = args.username.strip()
        if not target_account:
            parser.error("Provide a username or account ID to update")
        if not args.confirm:
            parser.error(
                "Changing an account role updates administrative privileges (and revokes sessions upon demotion); pass --confirm to proceed"
            )
        try:
            with guard_against_offline_auth_restore():
                db_path = auth_path()
                if not db_path.is_file():
                    print("Identity registry database not found.", file=sys.stderr)
                    raise SystemExit(1)
                migrate_auth_schema(db_path)
                updated = set_account_role_by_target(
                    target_account,
                    args.role,
                    actor_label="cli",
                )
        except BackupError as exc:
            parser.error(str(exc))
        except (LookupError, ValueError) as exc:
            print(_sanitize_log_field(exc), file=sys.stderr)
            raise SystemExit(1) from exc
        label = (
            updated["username"]
            if updated["has_local_username"]
            else (updated["display_name"].strip() or updated["id"])
        )
        safe_label = _sanitize_log_field(label)
        if updated["previous_role"] == updated["role"]:
            print(
                f"Account {safe_label} ({updated['id']}) already has role {updated['role']}."
            )
        elif updated["role"] == "user":
            print(
                f"Updated account {safe_label} ({updated['id']}) role from "
                f"{updated['previous_role']} to {updated['role']} "
                f"(revoked {updated['revoked_sessions']} active sessions)."
            )
        else:
            print(
                f"Updated account {safe_label} ({updated['id']}) role from "
                f"{updated['previous_role']} to {updated['role']}."
            )
        return
    if args.command == "reset-password":
        target_account = args.username.strip()
        if not target_account:
            parser.error("Provide a username or account ID to reset")
        if not args.confirm:
            parser.error(
                "Resetting a password replaces the account's credentials, revokes active browser sessions, and requires a password change on next sign-in; pass --confirm to proceed"
            )
        if not auth_path().is_file():
            print("Identity registry database not found.", file=sys.stderr)
            raise SystemExit(1)
        if args.password_stdin:
            raw_password = sys.stdin.read(2049)
            if raw_password.endswith("\r\n"):
                password = raw_password[:-2]
            elif raw_password.endswith("\n"):
                password = raw_password[:-1]
            else:
                password = raw_password
            if not password:
                print("No password provided on stdin.", file=sys.stderr)
                raise SystemExit(1)
        else:
            try:
                password = getpass.getpass("New temporary password: ")
                confirm_password = getpass.getpass("Confirm new temporary password: ")
            except (EOFError, KeyboardInterrupt) as exc:
                print("Password reset cancelled.", file=sys.stderr)
                raise SystemExit(1) from exc
            if password != confirm_password:
                print("Passwords do not match.", file=sys.stderr)
                raise SystemExit(1)
        try:
            operator = getpass.getuser()
        except Exception:
            operator = "unknown"
        try:
            with guard_against_offline_auth_restore():
                db_path = auth_path()
                if not db_path.is_file():
                    print("Identity registry database not found.", file=sys.stderr)
                    raise SystemExit(1)
                migrate_auth_schema(db_path)
                reset_password_by_target(
                    target_account,
                    password,
                    actor_label=f"cli:{operator}",
                )
        except BackupError as exc:
            parser.error(str(exc))
        except (LookupError, ValueError) as exc:
            print(_sanitize_log_field(exc), file=sys.stderr)
            raise SystemExit(1) from exc
        print(
            f"Reset password for account {_sanitize_log_field(target_account)}. "
            "Active browser sessions and personal API tokens were revoked, failed sign-in lockouts were cleared, "
            "and a password change is required on next sign-in."
        )
        return
    if not args.confirm:
        parser.error("Restoring replaces the account registry; pass --confirm after stopping the engine")
    try:
        result = restore_auth_backup(args.snapshot_id)
    except BackupError as exc:
        parser.error(str(exc))
    except sqlite3.Error as exc:
        parser.error(f"Identity registry restore failed: {_sanitize_log_field(exc)}")
    print("Identity registry restored. All sessions, API tokens, feed tokens, and setup links were revoked.")
    for warning in result.get("warnings") or ():
        print(f"Warning: {warning}")


if __name__ == "__main__":
    main()
