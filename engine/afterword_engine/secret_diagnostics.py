"""Read/write-time secret decode diagnostics isolated from key migration and backups."""

from collections.abc import Callable, Iterable, Mapping
import logging
from typing import Any
from cryptography.fernet import InvalidToken
from .secrets import unseal

LOGGER = logging.getLogger(__name__)


def is_encoded_secret_setting(
    key: str, raw_value: str, secret_flag: int | bool
) -> bool:
    """Return True when a stored settings row carries a Fernet-encoded secret."""
    return bool(secret_flag) or (
        key == "goodreads_rss_url" and raw_value.startswith("fernet:")
    )


def decode_setting_value(
    key: str,
    raw_value: object,
    secret_flag: int | bool,
    *,
    default: str = "",
    unseal_fn: Callable[[str], str] = unseal,
) -> tuple[str, bool]:
    """Decode one stored settings row without mutating SQLite or key files.

    Returns ``(decoded_value, is_unreadable)``.
    """
    text_value = str(raw_value if raw_value is not None else "")
    if not is_encoded_secret_setting(key, text_value, secret_flag):
        return text_value, False
    try:
        return unseal_fn(text_value), False
    except InvalidToken:
        return default, True


def diagnose_private_settings(
    items: Iterable[Any],
    *,
    unseal_fn: Callable[[str], str] = unseal,
    log_warnings: bool = True,
) -> tuple[dict[str, str], list[str]]:
    """Decode stored settings rows and collect sorted unreadable secret setting keys."""
    decoded: dict[str, str] = {}
    unreadable: set[str] = set()
    for item in items:
        if isinstance(item, Mapping):
            raw_key, value, secret = item["key"], item["value"], item["secret"]
        else:
            raw_key, value, secret = item[0], item[1], item[2]
        key = str(raw_key)
        text_value, failed = decode_setting_value(
            key,
            value,
            secret,
            default="",
            unseal_fn=unseal_fn,
        )
        decoded[key] = text_value
        if failed:
            if log_warnings:
                LOGGER.warning(
                    "Stored setting %s could not be decrypted with the active profile key",
                    key,
                )
            unreadable.add(key)
    return decoded, sorted(unreadable)


def filter_untouched_unreadable_writes(
    values: Mapping[str, str],
    unreadable_keys: Iterable[str],
    untouched_keys: Iterable[str],
) -> dict[str, str]:
    """Omit untouched unreadable secret keys so partial settings updates preserve stored ciphertexts."""
    blocked = set(unreadable_keys) & set(untouched_keys)
    if not blocked:
        return dict(values)
    return {key: value for key, value in values.items() if key not in blocked}
