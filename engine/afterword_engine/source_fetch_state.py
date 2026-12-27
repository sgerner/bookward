"""What each source returned last time, so scheduled syncs can skip unchanged ones.

A row is written only after a scan has stored its items. It is trusted while the
source URL, filters, parser code and stored memberships are all unchanged, and
never for longer than ``FULL_SCAN_AFTER``. Manual syncs always store in full.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from .database import connect, rows, transaction

FULL_SCAN_AFTER = timedelta(days=7)
# Scores have time-dependent inputs, so an idle sync still rescores once a day.
RESCORE_AFTER = timedelta(hours=23)
_SCORED_AT = "scores_refreshed_at"
_SCORED_POLICY = "scores_refreshed_policy"
# Any change to the parsing or storing code invalidates what it produced before.
_CODE_VERSION = hashlib.sha256(
    b"".join(
        Path(__file__).with_name(name).read_bytes()
        for name in ("ingestion.py", "author_releases.py")
    )
).hexdigest()


def _digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def items_digest(items: list[dict]) -> str:
    """Digest parsed items, ignoring their order, which some catalogs shuffle."""
    return _digest(sorted(json.dumps(item, sort_keys=True, default=str) for item in items))


def _key(source: dict) -> str:
    return _digest([_CODE_VERSION, source.get("url"), source.get("filters")])


def _members(con, source_id: int) -> str:
    found = con.execute(
        "SELECT candidate_id FROM candidate_sources WHERE source_id=? ORDER BY candidate_id",
        (source_id,),
    )
    return _digest([row[0] for row in found])


def load(source: dict) -> dict[str, Any] | None:
    """Return the stored state only while it still describes what is in the database."""
    with connect() as con:
        found = con.execute(
            "SELECT state FROM source_fetch_state WHERE source_id=?", (source["id"],)
        ).fetchone()
        if found is None:
            return None
        state = json.loads(found[0])
        stale = datetime.now(UTC) - datetime.fromisoformat(state["stored_at"]) >= FULL_SCAN_AFTER
        if stale or state["key"] != _key(source) or state["members"] != _members(con, source["id"]):
            return None
    return state


def forget(source_id: int) -> None:
    """Make scheduled syncs fetch in full until another scan stores this source."""
    with transaction() as con:
        con.execute("DELETE FROM source_fetch_state WHERE source_id=?", (source_id,))


def _write(con, source_id: int, state: dict[str, Any]) -> None:
    con.execute(
        "INSERT INTO source_fetch_state(source_id,state) VALUES(?,?) "
        "ON CONFLICT(source_id) DO UPDATE SET state=excluded.state",
        (source_id, json.dumps(state)),
    )


def save(con, source: dict, fetched: dict[str, Any], count: int) -> None:
    """Record a fetch in the transaction that finished storing its items."""
    _write(
        con,
        source["id"],
        {
            **fetched,
            "count": count,
            "key": _key(source),
            "members": _members(con, source["id"]),
            "stored_at": datetime.now(UTC).isoformat(),
        },
    )


def record_unchanged(source: dict, state: dict[str, Any]) -> int:
    """Complete a successful sync that found nothing new."""
    with transaction() as con:
        con.execute(
            "UPDATE sources SET last_status=?, last_scanned_at=CURRENT_TIMESTAMP, "
            "last_attempted_at=CURRENT_TIMESTAMP WHERE id=?",
            (f"ok:{state['count']}", source["id"]),
        )
        con.execute(
            "UPDATE candidate_sources SET last_seen_at=CURRENT_TIMESTAMP WHERE source_id=?",
            (source["id"],),
        )
        _write(con, source["id"], state)
    return state["count"]


def _score_policy() -> str:
    # A scheduled sync must not reuse rankings made with an older policy,
    # or with a public reference that is now disabled or unavailable.
    from .book_reference import REFERENCE_SHA256, configured_book_reference
    from .config import settings
    from .llm_scoring import configured_prediction_policy
    from .open_catalog import CATALOG_SHA256, SUBJECTS_SHA256, configured_open_catalog
    from .reader_model import MODEL_SHA256, configured_reader_model
    from .scoring_evidence import SCORING_POLICY_VERSION

    versions = [SCORING_POLICY_VERSION, configured_prediction_policy() or "no-predictions"]
    if settings.community_ratings_enabled:
        versions.append("community")
        if configured_book_reference() is not None:
            versions.append(REFERENCE_SHA256)
            if configured_reader_model() is not None:
                versions.append(MODEL_SHA256)
        if (catalog := configured_open_catalog()) is not None:
            versions.append(CATALOG_SHA256)
            if catalog.library is not None:
                versions.append(SUBJECTS_SHA256)
    return ":".join(versions)


def mark_scores_stale(con) -> None:
    con.execute("DELETE FROM settings WHERE key IN (?,?)", (_SCORED_AT, _SCORED_POLICY))


def mark_scores_fresh(con) -> None:
    con.executemany(
        "INSERT OR REPLACE INTO settings(key,value,secret) VALUES(?,?,0)",
        [(_SCORED_AT, datetime.now(UTC).isoformat()), (_SCORED_POLICY, _score_policy())],
    )


def stored_scores_need_new_policy() -> bool:
    """Refresh existing recommendations on upgrade even without a polling source.

    An expired timestamp alone should not trigger work on every restart.
    Profiles that only scored manually can have scores without a policy marker.
    """
    if not rows(
        "SELECT 1 FROM candidates WHERE status IN ('recommended','saved','imported','maybe_later') "
        "AND (score_batch_id IS NOT NULL OR score<>0 OR COALESCE(explanation,'[]') NOT IN ('','[]')) LIMIT 1"
    ):
        return False
    previous = rows("SELECT value FROM settings WHERE key=?", (_SCORED_POLICY,))
    return not previous or previous[0]["value"] != _score_policy()


def scores_are_fresh() -> bool:
    state = {
        entry["key"]: entry["value"]
        for entry in rows("SELECT key,value FROM settings WHERE key IN (?,?)", (_SCORED_AT, _SCORED_POLICY))
    }
    if not state.get(_SCORED_AT) or state.get(_SCORED_POLICY) != _score_policy():
        return False
    try:
        age = datetime.now(UTC) - datetime.fromisoformat(state[_SCORED_AT])
    except (TypeError, ValueError):
        return False
    return timedelta(0) <= age < RESCORE_AFTER
