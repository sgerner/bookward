"""Transactional profile-key migration and staged snapshot secret re-sealing."""

import json
import logging
import os
import sqlite3
import stat
from pathlib import Path
from cryptography.fernet import Fernet, InvalidToken
from .file_permissions import chmod_private_file
from .google_books_access import INSTALL_KEY_META
from .registry_keys import auth_registry_key_path, read_valid_fernet_key
from .secrets import (
    auth_registry_key,
    configured_secret_key,
    fallback_auth_registry_keys,
    fallback_profile_keys,
    installation_key,
    installation_key_path,
)
from .snapshot_manifests import (
    SNAPSHOT_KEY_CHECK_PLAINTEXT,
    read_snapshot_manifest_verification,
)
from .tenancy import profile_database_path

LOGGER = logging.getLogger(__name__)


class SnapshotSecretError(RuntimeError):
    """Raised when a snapshot encryption key sidecar is missing or mismatched."""


def _key_sidecar_for_snapshot(backup_path: Path) -> Path:
    return backup_path.with_name(f"{backup_path.stem}.secret.key")


def _decrypt_with_ciphers(token: bytes, ciphers: list[Fernet]) -> bytes:
    last_error: InvalidToken | None = None
    for cipher in ciphers:
        try:
            return cipher.decrypt(token)
        except InvalidToken as exc:
            last_error = exc
    if last_error is not None:
        raise last_error
    raise InvalidToken()


def resolve_snapshot_key_sidecar(
    backup_path: Path,
    *,
    error_cls: type[Exception] = SnapshotSecretError,
    require_when_unconfigured: bool = True,
) -> Path | None:
    """Validate and return a snapshot's .secret.key sidecar when present."""
    sidecar = _key_sidecar_for_snapshot(backup_path)
    if sidecar.is_symlink():
        raise error_cls(
            "This backup has no generated encryption key. Restore it with the original data volume or configured key."
        )
    if sidecar.is_file() or sidecar.exists():
        try:
            target_stat = os.lstat(sidecar)
            if stat.S_ISLNK(target_stat.st_mode) or not stat.S_ISREG(target_stat.st_mode):
                raise error_cls(
                    "This backup has no generated encryption key. Restore it with the original data volume or configured key."
                )
            raw_bytes = sidecar.read_bytes().strip()
            Fernet(raw_bytes)
        except error_cls:
            raise
        except (OSError, ValueError) as exc:
            raise error_cls("This backup's generated encryption key is invalid.") from exc
        chmod_private_file(
            sidecar,
            label=f"snapshot key file {sidecar.name}",
            logger=LOGGER,
            access_flags=0,
            verify_open=False,
            error_cls=error_cls,
            stat_error_message="This backup's generated encryption key is invalid.",
            symlink_error_message=(
                "This backup has no generated encryption key. "
                "Restore it with the original data volume or configured key."
            ),
            untolerated_error_message="This backup's generated encryption key is invalid.",
            include_error_in_warning=False,
        )
        return sidecar
    if not require_when_unconfigured or configured_secret_key() is not None:
        return None
    raise error_cls(
        "This backup has no generated encryption key. Restore it with the original data volume or configured key."
    )


def validate_snapshot_secrets(
    backup_path: Path,
    key_sidecar: Path | None,
    *,
    error_cls: type[Exception] = SnapshotSecretError,
    allow_unreadable: bool = False,
) -> None:
    """Verify stored snapshot secrets match the selected sidecar or active/fallback profile keys."""
    con = None
    try:
        sidecar_key_bytes: bytes | None = None
        if key_sidecar is not None:
            if key_sidecar.is_symlink():
                raise ValueError("Snapshot key sidecar cannot be a symlink")
            sidecar_key_bytes = key_sidecar.read_bytes().strip()
            ciphers = [Fernet(sidecar_key_bytes)]
        else:
            ciphers = [
                Fernet(installation_key()),
                *(Fernet(candidate) for candidate in fallback_profile_keys()),
            ]
        key_check, known_unreadable = read_snapshot_manifest_verification(backup_path)
        if key_check is not None:
            verified_payload = _decrypt_with_ciphers(
                key_check.removeprefix("fernet:").encode("utf-8"), ciphers
            )
            if verified_payload != SNAPSHOT_KEY_CHECK_PLAINTEXT:
                raise InvalidToken()
        uri = backup_path.resolve().as_uri() + "?mode=ro"
        con = sqlite3.connect(uri, uri=True, timeout=30)
        tables = {
            item[0]
            for item in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        encrypted_rows: list[tuple[str, bytes]] = []
        if "settings" in tables:
            for raw_key, raw_value in con.execute(
                "SELECT key, value FROM settings "
                "WHERE value LIKE 'fernet:%' AND (secret=1 OR key='goodreads_rss_url')"
            ):
                encrypted_rows.append(
                    (
                        str(raw_key),
                        str(raw_value).removeprefix("fernet:").encode("utf-8"),
                    )
                )
        if "llm_connections" in tables:
            for row_id, raw_secret in con.execute(
                "SELECT rowid, secret FROM llm_connections WHERE secret LIKE 'fernet:%'"
            ):
                encrypted_rows.append(
                    (
                        f"llm_connections:{int(row_id)}",
                        str(raw_secret).removeprefix("fernet:").encode("utf-8"),
                    )
                )
        readable_count = 0
        for identifier, ciphertext in encrypted_rows:
            try:
                _decrypt_with_ciphers(ciphertext, ciphers)
                readable_count += 1
            except InvalidToken:
                if not allow_unreadable:
                    raise
                if known_unreadable is not None and identifier not in known_unreadable:
                    raise
        if (
            allow_unreadable
            and key_check is None
            and len(encrypted_rows) > 0
            and readable_count == 0
        ):
            live_key_bytes = read_valid_fernet_key(installation_key_path())
            if (
                sidecar_key_bytes is None
                or live_key_bytes is None
                or sidecar_key_bytes != live_key_bytes
            ):
                raise InvalidToken()
    except (
        InvalidToken,
        ValueError,
        OSError,
        sqlite3.Error,
        UnicodeDecodeError,
        json.JSONDecodeError,
    ) as exc:
        raise error_cls(
            "The encryption key for this backup is missing or does not match its stored secrets."
        ) from exc
    finally:
        if con is not None:
            con.close()


def _reencrypt_connection_secrets(
    con: sqlite3.Connection,
    tables: set[str],
    *,
    target_cipher: Fernet,
    fallback_ciphers: list[Fernet],
    force_reseal_all: bool,
    allow_unreadable: bool,
) -> dict[str, int]:
    migrated_settings = 0
    migrated_llm_connections = 0
    skipped_unreadable = 0
    ordered_ciphers = (
        [*fallback_ciphers, target_cipher]
        if force_reseal_all
        else [target_cipher, *fallback_ciphers]
    )

    if "settings" in tables:
        setting_columns = {
            item[1] for item in con.execute("PRAGMA table_info(settings)")
        }
        has_updated_at = "updated_at" in setting_columns
        secret_rows = con.execute(
            "SELECT key, value, secret FROM settings "
            "WHERE value LIKE 'fernet:%' AND (secret=1 OR key='goodreads_rss_url')"
        ).fetchall()
        for raw_key, raw_value, secret_flag in secret_rows:
            key = str(raw_key)
            token = str(raw_value).removeprefix("fernet:").encode()
            if key != "goodreads_rss_url" and not force_reseal_all:
                try:
                    target_cipher.decrypt(token)
                    continue
                except InvalidToken:
                    pass
            try:
                plaintext = _decrypt_with_ciphers(token, ordered_ciphers)
            except InvalidToken:
                if allow_unreadable:
                    skipped_unreadable += 1
                    continue
                raise
            if key == "goodreads_rss_url":
                next_value = plaintext.decode("utf-8")
                next_secret = 0
            else:
                next_value = "fernet:" + target_cipher.encrypt(plaintext).decode("utf-8")
                next_secret = int(secret_flag or 1)
            if has_updated_at:
                con.execute(
                    "UPDATE settings SET value=?, secret=?, updated_at=CURRENT_TIMESTAMP WHERE key=?",
                    (next_value, next_secret, key),
                )
            else:
                con.execute(
                    "UPDATE settings SET value=?, secret=? WHERE key=?",
                    (next_value, next_secret, key),
                )
            migrated_settings += 1

    if "llm_connections" in tables:
        connection_rows = con.execute(
            "SELECT rowid, secret FROM llm_connections WHERE secret LIKE 'fernet:%'"
        ).fetchall()
        for row_id, raw_secret in connection_rows:
            token = str(raw_secret).removeprefix("fernet:").encode()
            if not force_reseal_all:
                try:
                    target_cipher.decrypt(token)
                    continue
                except InvalidToken:
                    pass
            try:
                plaintext = _decrypt_with_ciphers(token, ordered_ciphers)
            except InvalidToken:
                if allow_unreadable:
                    skipped_unreadable += 1
                    continue
                raise
            resealed = "fernet:" + target_cipher.encrypt(plaintext).decode("utf-8")
            con.execute(
                "UPDATE llm_connections SET secret=? WHERE rowid=?",
                (resealed, row_id),
            )
            migrated_llm_connections += 1

    return {
        "migrated_settings": migrated_settings,
        "migrated_llm_connections": migrated_llm_connections,
        "skipped_unreadable": skipped_unreadable,
    }


def reseal_staged_database(
    con: sqlite3.Connection,
    tables: set[str],
    source_key_sidecar: Path | None,
    *,
    allow_unreadable: bool = True,
) -> dict[str, int]:
    """Re-seal staged restore secrets under the active profile key without touching live key files."""
    if configured_secret_key() is None:
        return {
            "migrated_settings": 0,
            "migrated_llm_connections": 0,
            "skipped_unreadable": 0,
        }
    target_cipher = Fernet(installation_key())
    source_ciphers: list[Fernet] = []
    if source_key_sidecar is not None:
        source_ciphers.append(Fernet(source_key_sidecar.read_bytes().strip()))
    for candidate in fallback_profile_keys():
        source_ciphers.append(Fernet(candidate))
    return _reencrypt_connection_secrets(
        con,
        tables,
        target_cipher=target_cipher,
        fallback_ciphers=source_ciphers,
        force_reseal_all=source_key_sidecar is not None,
        allow_unreadable=allow_unreadable,
    )


def reseal_staged_auth_database(
    con: sqlite3.Connection,
    source_key_sidecar: Path | None,
    *,
    error_cls: type[Exception] = SnapshotSecretError,
) -> dict[str, bool]:
    """Re-seal staged auth_meta.google_books_api_key under the active registry key."""
    has_meta = con.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='auth_meta'"
    ).fetchone()
    if has_meta is None:
        return {"resealed_install_key": False, "unreadable_install_key": False}
    row = con.execute(
        "SELECT value FROM auth_meta WHERE key=?",
        (INSTALL_KEY_META,),
    ).fetchone()
    sealed = str(row[0]).strip() if row and row[0] is not None else ""
    if not sealed:
        return {"resealed_install_key": False, "unreadable_install_key": False}

    target_key = auth_registry_key()
    target_cipher = Fernet(target_key)
    token = sealed.encode("utf-8")
    try:
        target_cipher.decrypt(token).decode("utf-8")
        return {"resealed_install_key": False, "unreadable_install_key": False}
    except (InvalidToken, UnicodeDecodeError):
        pass

    candidate_keys: list[bytes] = []
    if source_key_sidecar is not None:
        try:
            if source_key_sidecar.is_symlink() or not source_key_sidecar.is_file():
                raise error_cls("This backup's generated encryption key is invalid.")
            sidecar_key = source_key_sidecar.read_bytes().strip()
            Fernet(sidecar_key)
        except error_cls:
            raise
        except (OSError, ValueError) as exc:
            raise error_cls("This backup's generated encryption key is invalid.") from exc
        if sidecar_key != target_key:
            candidate_keys.append(sidecar_key)

    generated_disk_key = read_valid_fernet_key(auth_registry_key_path())
    if (
        generated_disk_key is not None
        and generated_disk_key != target_key
        and generated_disk_key not in candidate_keys
    ):
        candidate_keys.append(generated_disk_key)

    for fallback_key in fallback_auth_registry_keys():
        if fallback_key != target_key and fallback_key not in candidate_keys:
            candidate_keys.append(fallback_key)

    plaintext: bytes | None = None
    for candidate_key in candidate_keys:
        try:
            decrypted = Fernet(candidate_key).decrypt(token)
            decrypted.decode("utf-8")
            plaintext = decrypted
            break
        except (InvalidToken, UnicodeDecodeError):
            continue

    if plaintext is None:
        return {"resealed_install_key": False, "unreadable_install_key": True}

    resealed = target_cipher.encrypt(plaintext).decode("utf-8")
    con.execute(
        "UPDATE auth_meta SET value=? WHERE key=?",
        (resealed, INSTALL_KEY_META),
    )
    return {"resealed_install_key": True, "unreadable_install_key": False}


def _connect_migration_db(target_path: Path) -> sqlite3.Connection:
    return sqlite3.connect(target_path, timeout=30, isolation_level=None)


def migrate_profile_secrets(db_path: Path | None = None) -> dict[str, int]:
    """Atomically migrate active-profile secrets from fallback keys to installation_key().

    Never deletes or modifies on-disk .secret.key files, skips databases fenced
    by an interrupted restore journal, and rolls back cleanly if interrupted so
    existing encrypted settings and older snapshots remain recoverable.
    """
    empty_summary = {
        "migrated_settings": 0,
        "migrated_llm_connections": 0,
        "skipped_unreadable": 0,
    }
    target_path = Path(db_path) if db_path is not None else profile_database_path()
    if not target_path.is_file() or target_path.is_symlink():
        return empty_summary

    from .backups import has_restore_journal
    from .database import database_lock

    if has_restore_journal(target_path):
        return empty_summary

    target_cipher = Fernet(installation_key())
    fallback_ciphers = [Fernet(key) for key in fallback_profile_keys()]

    with database_lock(target_path).shared():
        if not target_path.is_file() or has_restore_journal(target_path):
            return empty_summary
        con = _connect_migration_db(target_path)
        try:
            con.execute("PRAGMA foreign_keys=ON")
            con.execute("BEGIN IMMEDIATE")
            tables = {
                item[0]
                for item in con.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            summary = _reencrypt_connection_secrets(
                con,
                tables,
                target_cipher=target_cipher,
                fallback_ciphers=fallback_ciphers,
                force_reseal_all=False,
                allow_unreadable=True,
            )
            con.execute("COMMIT")
            return summary
        except BaseException:
            if con.in_transaction:
                try:
                    con.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
            raise
        finally:
            con.close()
