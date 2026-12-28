"""Validation, normalization, and SQLite persistence helpers for per-book companion web links."""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Collection, Mapping
from typing import Any
from urllib.parse import urlparse, urlunparse

MAX_COMPANION_LINK_TITLE_LENGTH = 200
MAX_COMPANION_LINK_URL_LENGTH = 2000
MAX_COMPANION_LINK_NOTE_LENGTH = 500

_ALLOWED_URL_SCHEMES = frozenset({"http", "https"})
_WHITESPACE_RE = re.compile(r"\s+")


def _collapse_whitespace(value: str) -> str:
    return _WHITESPACE_RE.sub(" ", value).strip()


def normalize_companion_link_title(value: Any) -> str:
    """Validate and trim a required non-empty companion link title."""
    if not isinstance(value, str):
        raise ValueError("title must be a non-empty string.")
    cleaned = _collapse_whitespace(value)
    if not cleaned:
        raise ValueError("title is required.")
    if len(cleaned) > MAX_COMPANION_LINK_TITLE_LENGTH:
        raise ValueError(
            f"title must be {MAX_COMPANION_LINK_TITLE_LENGTH} characters or fewer."
        )
    return cleaned


def normalize_companion_link_url(value: Any) -> str:
    """Validate an http(s) companion link URL without making any network requests."""
    if not isinstance(value, str):
        raise ValueError("url must be an http(s) URL.")
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("url is required.")
    if len(cleaned) > MAX_COMPANION_LINK_URL_LENGTH:
        raise ValueError(
            f"url must be {MAX_COMPANION_LINK_URL_LENGTH} characters or fewer."
        )
    if any(ch.isspace() or ord(ch) < 32 for ch in cleaned):
        raise ValueError("url must not contain spaces or control characters.")
    parsed = urlparse(cleaned)
    if parsed.scheme.lower() not in _ALLOWED_URL_SCHEMES or not parsed.hostname:
        raise ValueError("url must be an http(s) URL with a valid host.")
    return cleaned


def normalize_companion_link_note(value: Any) -> str:
    """Validate and trim an optional companion link note."""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError("note must be a string.")
    cleaned = _collapse_whitespace(value)
    if len(cleaned) > MAX_COMPANION_LINK_NOTE_LENGTH:
        raise ValueError(
            f"note must be {MAX_COMPANION_LINK_NOTE_LENGTH} characters or fewer."
        )
    return cleaned


def companion_link_dedupe_key(link_or_url: Mapping[str, Any] | str) -> str:
    """Canonical normalized URL key used to deduplicate companion links per book."""
    raw_url = (
        link_or_url
        if isinstance(link_or_url, str)
        else str(link_or_url.get("url") or "")
    )
    cleaned = raw_url.strip()
    if not cleaned:
        return ""
    parsed = urlparse(cleaned)
    scheme = parsed.scheme.lower()
    hostname = (parsed.hostname or "").lower()
    if not scheme or not hostname:
        return cleaned.casefold()
    try:
        port = parsed.port
    except ValueError:
        port = None
    default_port = (scheme == "http" and port == 80) or (
        scheme == "https" and port == 443
    )
    host_display = f"[{hostname}]" if ":" in hostname else hostname
    netloc = (
        host_display
        if port is None or default_port
        else f"{host_display}:{port}"
    )
    if parsed.username:
        userinfo = (
            f"{parsed.username}:{parsed.password}"
            if parsed.password is not None
            else parsed.username
        )
        netloc = f"{userinfo}@{netloc}"
    path = parsed.path or ""
    if path.endswith("/") and path != "/":
        path = path.rstrip("/")
    elif path == "/":
        path = ""
    return urlunparse((scheme, netloc, path, parsed.params, parsed.query, parsed.fragment))


def _book_companion_links_table_exists(con: sqlite3.Connection) -> bool:
    row = con.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='book_companion_links'"
    ).fetchone()
    return row is not None


def serialize_book_companion_link(row: Mapping[str, Any]) -> dict[str, Any]:
    """Serialize a book_companion_links row into a JSON-ready dictionary."""
    return {
        "id": int(row["id"]),
        "candidate_id": (
            int(row["candidate_id"]) if row["candidate_id"] is not None else None
        ),
        "read_id": int(row["read_id"]) if row["read_id"] is not None else None,
        "title": str(row["title"]),
        "url": str(row["url"]),
        "note": str(row["note"] or ""),
        "created_at": str(row["created_at"] or ""),
        "updated_at": str(row["updated_at"] or ""),
    }


def fetch_companion_links_by_candidate_ids(
    con: sqlite3.Connection,
    candidate_ids: Collection[int],
) -> dict[int, list[dict[str, Any]]]:
    """Batch-load companion web links keyed by candidate_id."""
    if not _book_companion_links_table_exists(con):
        return {}
    unique_ids = sorted({int(cid) for cid in candidate_ids if int(cid) > 0})
    if not unique_ids:
        return {}
    result: dict[int, list[dict[str, Any]]] = {}
    chunk_size = 500
    for start in range(0, len(unique_ids), chunk_size):
        chunk = unique_ids[start : start + chunk_size]
        placeholders = ",".join("?" for _ in chunk)
        rows = con.execute(
            "SELECT id, candidate_id, read_id, title, url, note, created_at, updated_at "
            "FROM book_companion_links "
            f"WHERE candidate_id IN ({placeholders}) "
            "ORDER BY created_at ASC, id ASC",
            chunk,
        ).fetchall()
        for row in rows:
            serialized = serialize_book_companion_link(dict(row))
            cid = serialized["candidate_id"]
            if cid is not None:
                result.setdefault(cid, []).append(serialized)
    return result


def fetch_companion_links_by_read_ids(
    con: sqlite3.Connection,
    read_ids: Collection[int],
) -> dict[int, list[dict[str, Any]]]:
    """Batch-load companion web links keyed by read_id."""
    if not _book_companion_links_table_exists(con):
        return {}
    unique_ids = sorted({int(rid) for rid in read_ids if int(rid) > 0})
    if not unique_ids:
        return {}
    result: dict[int, list[dict[str, Any]]] = {}
    chunk_size = 500
    for start in range(0, len(unique_ids), chunk_size):
        chunk = unique_ids[start : start + chunk_size]
        placeholders = ",".join("?" for _ in chunk)
        rows = con.execute(
            "SELECT id, candidate_id, read_id, title, url, note, created_at, updated_at "
            "FROM book_companion_links "
            f"WHERE read_id IN ({placeholders}) "
            "ORDER BY created_at ASC, id ASC",
            chunk,
        ).fetchall()
        for row in rows:
            serialized = serialize_book_companion_link(dict(row))
            rid = serialized["read_id"]
            if rid is not None:
                result.setdefault(rid, []).append(serialized)
    return result


def list_book_companion_links(
    con: sqlite3.Connection,
    *,
    candidate_id: int | None = None,
    read_id: int | None = None,
) -> list[dict[str, Any]]:
    """Return all companion web links attached to a candidate or read."""
    if candidate_id is None and read_id is None:
        raise ValueError("Either candidate_id or read_id must be provided.")
    if candidate_id is not None:
        return fetch_companion_links_by_candidate_ids(con, [int(candidate_id)]).get(
            int(candidate_id), []
        )
    assert read_id is not None
    return fetch_companion_links_by_read_ids(con, [int(read_id)]).get(int(read_id), [])


def create_book_companion_link(
    con: sqlite3.Connection,
    *,
    candidate_id: int | None = None,
    read_id: int | None = None,
    title: str,
    url: str,
    note: str | None = "",
) -> dict[str, Any]:
    """Create a per-book companion web link, deduplicating by normalized URL per book."""
    if candidate_id is None and read_id is None:
        raise ValueError("Either candidate_id or read_id must be provided.")
    clean_title = normalize_companion_link_title(title)
    clean_url = normalize_companion_link_url(url)
    clean_note = normalize_companion_link_note(note)

    existing_links = list_book_companion_links(
        con,
        candidate_id=int(candidate_id) if candidate_id is not None else None,
        read_id=int(read_id) if read_id is not None else None,
    )
    target_key = companion_link_dedupe_key(clean_url)
    for existing in existing_links:
        if companion_link_dedupe_key(existing) == target_key:
            return existing

    cursor = con.execute(
        "INSERT INTO book_companion_links "
        "(candidate_id, read_id, title, url, note) "
        "VALUES (?, ?, ?, ?, ?)",
        (
            int(candidate_id) if candidate_id is not None else None,
            int(read_id) if read_id is not None else None,
            clean_title,
            clean_url,
            clean_note,
        ),
    )
    assert cursor.lastrowid is not None
    link_id = int(cursor.lastrowid)
    row = con.execute(
        "SELECT id, candidate_id, read_id, title, url, note, created_at, updated_at "
        "FROM book_companion_links WHERE id=?",
        (link_id,),
    ).fetchone()
    assert row is not None
    return serialize_book_companion_link(dict(row))


def update_book_companion_link(
    con: sqlite3.Connection,
    link_id: int,
    *,
    candidate_id: int | None = None,
    read_id: int | None = None,
    title: str | None = None,
    url: str | None = None,
    note: str | None = None,
) -> dict[str, Any] | None:
    """Update an existing companion web link scoped to a candidate or read."""
    if candidate_id is None and read_id is None:
        raise ValueError("Either candidate_id or read_id must be provided.")
    if title is None and url is None and note is None:
        raise ValueError("Provide at least one field to update.")

    if candidate_id is not None:
        existing = con.execute(
            "SELECT id, title, url, note FROM book_companion_links "
            "WHERE id=? AND candidate_id=?",
            (int(link_id), int(candidate_id)),
        ).fetchone()
    else:
        assert read_id is not None
        existing = con.execute(
            "SELECT id, title, url, note FROM book_companion_links "
            "WHERE id=? AND read_id=?",
            (int(link_id), int(read_id)),
        ).fetchone()
    if existing is None:
        return None

    next_title = (
        normalize_companion_link_title(title)
        if title is not None
        else str(existing["title"])
    )
    next_url = (
        normalize_companion_link_url(url)
        if url is not None
        else str(existing["url"])
    )
    next_note = (
        normalize_companion_link_note(note)
        if note is not None
        else str(existing["note"] or "")
    )

    if url is not None:
        target_key = companion_link_dedupe_key(next_url)
        siblings = list_book_companion_links(
            con,
            candidate_id=int(candidate_id) if candidate_id is not None else None,
            read_id=int(read_id) if read_id is not None else None,
        )
        for sibling in siblings:
            if (
                int(sibling["id"]) != int(link_id)
                and companion_link_dedupe_key(sibling) == target_key
            ):
                raise ValueError(
                    "A companion link with that URL is already saved for this book."
                )

    con.execute(
        "UPDATE book_companion_links "
        "SET title=?, url=?, note=?, updated_at=CURRENT_TIMESTAMP "
        "WHERE id=?",
        (
            next_title,
            next_url,
            next_note,
            int(link_id),
        ),
    )
    row = con.execute(
        "SELECT id, candidate_id, read_id, title, url, note, created_at, updated_at "
        "FROM book_companion_links WHERE id=?",
        (int(link_id),),
    ).fetchone()
    assert row is not None
    return serialize_book_companion_link(dict(row))


def delete_book_companion_link(
    con: sqlite3.Connection,
    link_id: int,
    *,
    candidate_id: int | None = None,
    read_id: int | None = None,
) -> bool:
    """Delete a companion web link scoped to a candidate or read."""
    if candidate_id is None and read_id is None:
        raise ValueError("Either candidate_id or read_id must be provided.")
    if candidate_id is not None:
        cur = con.execute(
            "DELETE FROM book_companion_links WHERE id=? AND candidate_id=?",
            (int(link_id), int(candidate_id)),
        )
    else:
        assert read_id is not None
        cur = con.execute(
            "DELETE FROM book_companion_links WHERE id=? AND read_id=?",
            (int(link_id), int(read_id)),
        )
    return int(cur.rowcount or 0) > 0
