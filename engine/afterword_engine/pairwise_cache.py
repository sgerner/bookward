"""Small durable cache for validated pairwise comparison outcomes."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
import json
from pathlib import Path
import re
import sqlite3
import threading
import time
from typing import Any

MAX_PAIRWISE_CACHE_ENTRIES = 32
PAIRWISE_CACHE_TTL_SECONDS = 24 * 60 * 60
PAIRWISE_CACHE_MAX_PAYLOAD_BYTES = 2048
MAX_PAIRWISE_CACHE_PAIRS = 4
_CACHE_KEY_RE = re.compile(r"^[0-9a-f]{64}$")


def normalize_decisions(
    pairs: Sequence[Mapping[str, Any]], decisions: Sequence[Mapping[str, Any]]
) -> dict[str, Any]:
    """Reduce model output to pair identities, positions, and validated winner IDs."""
    by_comparison: dict[str, Mapping[str, Any]] = {}
    duplicates: set[str] = set()
    for decision in decisions:
        if not isinstance(decision, Mapping):
            continue
        comparison_id = str(decision.get("comparison_id") or "").strip()
        if not comparison_id:
            continue
        if comparison_id in by_comparison:
            duplicates.add(comparison_id)
        else:
            by_comparison[comparison_id] = decision

    normalized_pairs: list[dict[str, int]] = []
    used_ids: set[int] = set()
    used_positions: set[int] = set()
    for pair in pairs[:MAX_PAIRWISE_CACHE_PAIRS]:
        first_id = _positive_int(pair.get("first_id"))
        second_id = _positive_int(pair.get("second_id"))
        position = _nonnegative_int(pair.get("first_position"))
        if (
            first_id is None
            or second_id is None
            or first_id == second_id
            or position is None
            or position in used_positions
            or first_id in used_ids
            or second_id in used_ids
        ):
            continue

        forward_id = str(pair.get("forward_comparison_id") or "")
        reverse_id = str(pair.get("reverse_comparison_id") or "")
        forward = by_comparison.get(forward_id)
        reverse = by_comparison.get(reverse_id)
        winner_id = 0
        if forward is not None and reverse is not None and not {
            forward_id,
            reverse_id,
        }.intersection(duplicates):
            forward_choice = str(forward.get("choice") or "").strip().upper()
            reverse_choice = str(reverse.get("choice") or "").strip().upper()
            if forward_choice in {"A", "B"} and reverse_choice in {"A", "B"}:
                forward_first_is_a = pair.get("forward_first_is_a") is not False
                forward_winner = (
                    first_id
                    if (forward_choice == "A") == forward_first_is_a
                    else second_id
                )
                reverse_winner = (
                    first_id
                    if (reverse_choice == "A") != forward_first_is_a
                    else second_id
                )
                if forward_winner == reverse_winner:
                    winner_id = forward_winner
        normalized_pairs.append(
            {
                "first_id": first_id,
                "second_id": second_id,
                "position": position,
                "winner_id": winner_id,
            }
        )
        used_ids.update((first_id, second_id))
        used_positions.add(position)

    return {"version": 1, "pairs": normalized_pairs}


def decisions_for_pairs(
    pairs: Sequence[Mapping[str, Any]], payload: Mapping[str, Any]
) -> list[dict[str, Any]] | None:
    """Validate persisted outcomes against current pair identities and positions."""
    normalized = validate_payload(payload)
    if normalized is None or len(normalized["pairs"]) != len(pairs):
        return None
    decisions: list[dict[str, Any]] = []
    for pair, outcome in zip(pairs, normalized["pairs"], strict=True):
        first_id = _positive_int(pair.get("first_id"))
        second_id = _positive_int(pair.get("second_id"))
        position = _nonnegative_int(pair.get("first_position"))
        if (
            first_id != outcome["first_id"]
            or second_id != outcome["second_id"]
            or position != outcome["position"]
        ):
            return None
        winner_id = outcome["winner_id"]
        first_won = winner_id == first_id
        forward_first_is_a = pair.get("forward_first_is_a") is not False
        forward_choice = (
            "A" if first_won == forward_first_is_a else "B"
        ) if winner_id else "uncertain"
        reverse_choice = (
            "A" if first_won != forward_first_is_a else "B"
        ) if winner_id else "uncertain"
        decisions.extend(
            [
                {
                    "comparison_id": str(pair.get("forward_comparison_id") or ""),
                    "choice": forward_choice,
                    "reason": "",
                },
                {
                    "comparison_id": str(pair.get("reverse_comparison_id") or ""),
                    "choice": reverse_choice,
                    "reason": "",
                },
            ]
        )
    return decisions


def load(
    database_path: str | Path,
    cache_key: str,
    *,
    restore_epoch: int,
    now: float | None = None,
) -> dict[str, Any] | None:
    """Read an unexpired profile-local cache row without creating or writing a database."""
    path = Path(database_path)
    if (
        not _CACHE_KEY_RE.fullmatch(str(cache_key or ""))
        or isinstance(restore_epoch, bool)
        or int(restore_epoch) < 0
        or path.is_symlink()
        or not path.is_file()
    ):
        return None
    from .database import ProfileDeletedError, database_lock, read_restore_epoch

    try:
        lock = database_lock(path)
        with lock.try_shared() as acquired:
            if not acquired:
                return None
            con = sqlite3.connect(path, timeout=0.05)
            try:
                con.row_factory = sqlite3.Row
                con.execute("PRAGMA busy_timeout=50")
                row = con.execute(
                    "SELECT restore_epoch,payload_json FROM llm_pairwise_cache "
                    "WHERE cache_key=? AND restore_epoch=? AND expires_at>?",
                    (cache_key, int(restore_epoch), time.time() if now is None else float(now)),
                ).fetchone()
                if row is None or read_restore_epoch(con) != int(restore_epoch):
                    return None
                raw = str(row["payload_json"] or "")
                if len(raw.encode("utf-8")) > PAIRWISE_CACHE_MAX_PAYLOAD_BYTES:
                    return None
                try:
                    return validate_payload(json.loads(raw))
                except (TypeError, ValueError, json.JSONDecodeError):
                    return None
            finally:
                con.close()
    except (OSError, sqlite3.Error, ProfileDeletedError, ValueError, TypeError):
        return None


def read_generation(con: sqlite3.Connection) -> int | None:
    """Read the profile's rerank fence before loading settings or evidence."""
    try:
        record = con.execute(
            "SELECT generation FROM llm_pairwise_cache_generation WHERE id=1"
        ).fetchone()
        return int(record[0]) if record is not None else None
    except (sqlite3.Error, ValueError, TypeError):
        return None


def capture_generation(
    database_path: str | Path,
    *,
    matches_settings: Callable[[sqlite3.Connection], bool] | None = None,
) -> int | None:
    """Capture the reader and settings generation in one short read snapshot."""
    path = Path(database_path)
    if path.is_symlink() or not path.is_file():
        return None
    from .database import ProfileDeletedError, database_lock

    try:
        with database_lock(path).try_shared() as acquired:
            if not acquired:
                return None
            con = sqlite3.connect(path, timeout=0.05)
            try:
                con.row_factory = sqlite3.Row
                con.execute("BEGIN")
                generation = read_generation(con)
                if generation is None or (matches_settings is not None and not matches_settings(con)):
                    return None
                return generation
            finally:
                con.close()
    except (OSError, sqlite3.Error, ProfileDeletedError, ValueError, TypeError):
        return None


def store(
    database_path: str | Path,
    cache_key: str,
    payload: Mapping[str, Any],
    *,
    restore_epoch: int,
    expected_generation: int | None = None,
    now: float | None = None,
    cancelled: threading.Event | None = None,
) -> bool:
    """Persist a bounded, validated outcome from a background worker only."""
    path = Path(database_path)
    normalized = validate_payload(payload)
    if (
        normalized is None
        or not _CACHE_KEY_RE.fullmatch(str(cache_key or ""))
        or isinstance(restore_epoch, bool)
        or int(restore_epoch) < 0
        or expected_generation is None
        or isinstance(expected_generation, bool)
        or int(expected_generation) < 0
        or path.is_symlink()
        or not path.is_file()
    ):
        return False
    encoded = json.dumps(normalized, sort_keys=True, separators=(",", ":"))
    if len(encoded.encode("utf-8")) > PAIRWISE_CACHE_MAX_PAYLOAD_BYTES:
        return False

    from .database import ProfileDeletedError, database_lock, read_restore_epoch

    created_at = time.time() if now is None else float(now)
    expires_at = created_at + PAIRWISE_CACHE_TTL_SECONDS
    try:
        lock = database_lock(path)
        with lock.try_shared() as acquired:
            if not acquired or (cancelled is not None and cancelled.is_set()):
                return False
            con = sqlite3.connect(path, timeout=0.1)
            try:
                con.execute("PRAGMA busy_timeout=100")
                con.execute("BEGIN IMMEDIATE")
                generation = con.execute(
                    "SELECT generation FROM llm_pairwise_cache_generation WHERE id=1"
                ).fetchone()
                if (
                    read_restore_epoch(con) != int(restore_epoch)
                    or generation is None
                    or int(generation[0]) != int(expected_generation)
                ):
                    con.rollback()
                    return False
                if cancelled is not None and cancelled.is_set():
                    con.rollback()
                    return False
                con.execute("DELETE FROM llm_pairwise_cache WHERE expires_at<=?", (created_at,))
                con.execute(
                    "INSERT INTO llm_pairwise_cache(cache_key,restore_epoch,created_at,expires_at,payload_json) "
                    "VALUES(?,?,?,?,?) ON CONFLICT(cache_key) DO UPDATE SET "
                    "restore_epoch=excluded.restore_epoch,created_at=excluded.created_at,"
                    "expires_at=excluded.expires_at,payload_json=excluded.payload_json",
                    (cache_key, int(restore_epoch), created_at, expires_at, encoded),
                )
                con.execute(
                    "DELETE FROM llm_pairwise_cache WHERE cache_key IN ("
                    "SELECT cache_key FROM llm_pairwise_cache "
                    "ORDER BY created_at DESC,cache_key DESC LIMIT -1 OFFSET ?)",
                    (MAX_PAIRWISE_CACHE_ENTRIES,),
                )
                if read_restore_epoch(con) != int(restore_epoch):
                    con.rollback()
                    return False
                if cancelled is not None and cancelled.is_set():
                    con.rollback()
                    return False
                con.commit()
                return True
            finally:
                con.close()
    except (OSError, sqlite3.Error, ProfileDeletedError, ValueError, TypeError):
        return False


def clear(database_path: str | Path) -> bool:
    """Delete durable pairwise rows for one profile database, tolerating legacy schemas."""
    path = Path(database_path)
    if path.is_symlink() or not path.is_file():
        return False
    from .database import ProfileDeletedError, database_lock

    try:
        lock = database_lock(path)
        with lock.try_shared() as acquired:
            if not acquired:
                return False
            con = sqlite3.connect(path, timeout=0.1)
            try:
                con.execute("PRAGMA busy_timeout=100")
                con.execute("PRAGMA secure_delete=ON")
                con.execute("DELETE FROM llm_pairwise_cache")
                con.commit()
                con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                return True
            finally:
                con.close()
    except (OSError, sqlite3.Error, ProfileDeletedError):
        return False


def validate_payload(value: Any) -> dict[str, Any] | None:
    """Accept only the small versioned outcome format; discard corrupt/legacy content."""
    if not isinstance(value, Mapping) or value.get("version") != 1:
        return None
    raw_pairs = value.get("pairs")
    if not isinstance(raw_pairs, list) or len(raw_pairs) > MAX_PAIRWISE_CACHE_PAIRS:
        return None
    pairs: list[dict[str, int]] = []
    used_ids: set[int] = set()
    used_positions: set[int] = set()
    for item in raw_pairs:
        if not isinstance(item, Mapping):
            return None
        first_id = _positive_int(item.get("first_id"))
        second_id = _positive_int(item.get("second_id"))
        position = _nonnegative_int(item.get("position"))
        winner_id = _nonnegative_int(item.get("winner_id"))
        if (
            first_id is None
            or second_id is None
            or first_id == second_id
            or position is None
            or position > 23
            or winner_id is None
            or winner_id not in {0, first_id, second_id}
            or first_id in used_ids
            or second_id in used_ids
            or position in used_positions
        ):
            return None
        pairs.append(
            {
                "first_id": first_id,
                "second_id": second_id,
                "position": position,
                "winner_id": winner_id,
            }
        )
        used_ids.update((first_id, second_id))
        used_positions.add(position)
    return {"version": 1, "pairs": pairs}


def _positive_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return parsed if parsed > 0 else None


def _nonnegative_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return parsed if parsed >= 0 else None
