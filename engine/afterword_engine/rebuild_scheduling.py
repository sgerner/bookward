"""Eager embedding rebuild and background rescore scheduling."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any

from .database import transaction, upsert_setting
from .embeddings import (
    EMBEDDING_TARGET_GENERATION_KEY,
    embedding_target_fence_from_settings,
    resolve_embedding_target_spec,
)
from .jobs import fenced_write_transaction
from .source_fetch_state import mark_scores_stale

SCORE_INPUT_REVISION_KEY = "score_input_revision"


def score_input_revision(con) -> int:
    """Return the revision of inputs that should be reflected in scores."""
    row = con.execute(
        "SELECT value FROM settings WHERE key=?", (SCORE_INPUT_REVISION_KEY,)
    ).fetchone()
    if row is None:
        return 0
    try:
        return max(0, int(row[0]))
    except (TypeError, ValueError, OverflowError):
        return 0


def _advance_score_input_revision(con) -> None:
    """Retire published and in-flight scores even when the queued job is reused."""
    mark_scores_stale(con)
    con.execute(
        "INSERT INTO settings(key,value,secret) VALUES(?, '1', 0) "
        "ON CONFLICT(key) DO UPDATE SET "
        "value=CAST(CAST(settings.value AS INTEGER)+1 AS TEXT), secret=0",
        (SCORE_INPUT_REVISION_KEY,),
    )


def queued_score_job_id(con) -> str | None:
    """Identify the pending continuation while a prior job may be running."""
    pending = con.execute(
        "SELECT id FROM jobs WHERE kind='score' AND status='queued' ORDER BY rowid DESC LIMIT 1"
    ).fetchone()
    return str(pending[0]) if pending else None


def enqueue_followup_job(kind: str, connection=None) -> str:
    """Keep at most one queued continuation while a prior job may be running."""

    def _enqueue(con) -> str:
        if kind == "score":
            _advance_score_input_revision(con)
        existing = con.execute(
            "SELECT id FROM jobs WHERE kind=? AND status='queued' ORDER BY created_at ASC LIMIT 1",
            (kind,),
        ).fetchone()
        if existing:
            return str(existing[0])
        job_id = str(uuid.uuid4())
        con.execute(
            "INSERT INTO jobs(id,kind,status) VALUES(?,?,'queued')",
            (job_id, kind),
        )
        return job_id

    if connection is not None:
        return _enqueue(connection)
    with transaction() as con:
        return _enqueue(con)


def should_schedule_embedding_rebuild(
    previous_settings: Mapping[str, Any],
    next_settings: Mapping[str, Any],
) -> bool:
    """Return True when the resolved ``(backend, model, normalized_url)`` target changed."""

    return resolve_embedding_target_spec(
        previous_settings
    ) != resolve_embedding_target_spec(next_settings)


def schedule_embedding_rebuild_for_target_change(
    connection,
    *,
    stored_before: Mapping[str, Any],
    previous_settings: Mapping[str, Any],
    next_settings: Mapping[str, Any],
    enqueue_fn=enqueue_followup_job,
) -> str | None:
    """Atomically advance the target generation and deduplicate ``rebuild_embeddings``."""

    if not should_schedule_embedding_rebuild(previous_settings, next_settings):
        return None
    before_fence = embedding_target_fence_from_settings(stored_before)
    next_generation = before_fence.generation + 1
    upsert_setting(
        EMBEDDING_TARGET_GENERATION_KEY,
        str(next_generation),
        connection=connection,
    )
    return enqueue_fn("rebuild_embeddings", connection=connection)


def schedule_eager_rescore_if_needed(connection=None) -> str:
    """Queue a deduplicated ``score`` job unless ``score`` or ``rebuild_embeddings`` is already queued."""

    def _schedule(con) -> str:
        _advance_score_input_revision(con)
        existing = con.execute(
            "SELECT id FROM jobs "
            "WHERE kind IN ('score','rebuild_embeddings') AND status='queued' "
            "ORDER BY CASE WHEN kind='rebuild_embeddings' THEN 0 ELSE 1 END, created_at ASC "
            "LIMIT 1"
        ).fetchone()
        if existing:
            return str(existing[0])
        job_id = str(uuid.uuid4())
        con.execute(
            "INSERT INTO jobs(id,kind,status) VALUES(?,'score','queued')",
            (job_id,),
        )
        return job_id

    if connection is not None:
        return _schedule(connection)
    with transaction() as con:
        return _schedule(con)


def ensure_superseded_job_followup(kind: str) -> str:
    """Ensure a single queued continuation exists when embedding settings supersede a running job."""

    with fenced_write_transaction(check_embedding_target=False) as con:
        if kind == "score":
            existing_rebuild = con.execute(
                "SELECT id FROM jobs WHERE kind='rebuild_embeddings' "
                "AND status IN ('queued','running') "
                "ORDER BY created_at ASC LIMIT 1"
            ).fetchone()
            if existing_rebuild:
                return str(existing_rebuild[0])
        existing = con.execute(
            "SELECT id FROM jobs WHERE kind=? AND status='queued' "
            "ORDER BY created_at ASC LIMIT 1",
            (kind,),
        ).fetchone()
        if existing:
            return str(existing[0])
        job_id = str(uuid.uuid4())
        con.execute(
            "INSERT INTO jobs(id,kind,status) VALUES(?,?,'queued')",
            (job_id, kind),
        )
        return job_id
