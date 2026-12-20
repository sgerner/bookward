"""Creation and verification helpers for Bookward API tokens.

The token value is intentionally only available at creation time.  The
database keeps a one-way digest and a short prefix that is safe to display in
the Settings screen when a user needs to identify a token later.
"""

import hashlib
import secrets
from .registry_keys import fallback_auth_registry_keys
from .secrets import auth_registry_key


TOKEN_PREFIX = "bkw_"
FEED_TOKEN_PREFIX = "bkf_"
TOKEN_MAX_LENGTH = 128
TOKEN_HASH_SALT = b"bookward-api-token-v1:"
TOKEN_HASH_ITERATIONS = 600_000


def generate_api_token() -> str:
    """Return a high-entropy token suitable for the Authorization header."""

    return TOKEN_PREFIX + secrets.token_urlsafe(32)


def generate_feed_token() -> str:
    """Return a high-entropy revocable token scoped exclusively to Atom feeds."""

    return FEED_TOKEN_PREFIX + secrets.token_urlsafe(32)


def hash_api_token(token: str, *, key: bytes | None = None) -> str:
    """Derive a slow, installation-bound digest without retaining the token."""

    signing_key = auth_registry_key() if key is None else key
    return hashlib.pbkdf2_hmac(
        "sha256",
        token.encode("utf-8"),
        TOKEN_HASH_SALT + signing_key,
        TOKEN_HASH_ITERATIONS,
    ).hex()


def fallback_api_token_hashes(token: str) -> tuple[str, ...]:
    """Derive compatibility PBKDF2 digests from pre-isolation installation keys."""

    return tuple(
        hash_api_token(token, key=candidate_key)
        for candidate_key in fallback_auth_registry_keys()
    )


def legacy_hash_api_token(token: str) -> str:
    """Return the SHA-256 digest used before installation-bound hashing.

    This deliberately weak digest is retained only to recognize tokens stored
    by pre-PBKDF2 releases; successful legacy authentication is upgraded to
    ``hash_api_token`` immediately.
    """

    # This compatibility digest is only used to recognize pre-PBKDF2 records;
    # successful authentication upgrades the stored value immediately.
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def token_prefix(token: str) -> str:
    """Return the stable, non-secret identifier shown in token listings."""

    return token[:12]
