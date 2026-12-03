"""Scoring-batch embedding lineage persistence, legacy fallback, and staleness checks."""

from __future__ import annotations

import hashlib
import json
import zlib
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from .config import settings
from .evidence_archive import (
    identity_hash as _lineage_identity_hash,
    safe_identifier as safe_lineage_identifier,
)

SCORING_BATCH_LINEAGE_MIGRATION_VERSION = 40
SCORING_BATCH_LINEAGE_MIGRATION_MARKER = "-- DYNAMIC_SCORING_BATCH_LINEAGE_COLUMNS"

__all__ = [
    "SCORING_BATCH_LINEAGE_MIGRATION_MARKER",
    "SCORING_BATCH_LINEAGE_MIGRATION_VERSION",
    "active_scoring_embedding_lineage",
    "apply_scoring_batch_lineage_columns_migration",
    "batch_embedding_lineage_columns",
    "candidates_need_scoring_lineage_refresh",
    "inspect_legacy_batch_policy_lineage",
    "legacy_batch_policy_lineage",
    "load_batch_embedding_lineage_map",
    "resolve_stored_batch_embedding_lineage",
    "safe_lineage_identifier",
]


def apply_scoring_batch_lineage_columns_migration(connection) -> None:
    """Idempotently add scoring-batch embedding lineage columns."""

    table_exists = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='scoring_batches'"
    ).fetchone()
    if not table_exists:
        return
    existing_cols = {
        str(col[1])
        for col in connection.execute("PRAGMA table_info(scoring_batches)").fetchall()
    }
    if "embedding_backend" not in existing_cols:
        connection.execute(
            "ALTER TABLE scoring_batches ADD COLUMN embedding_backend TEXT NOT NULL DEFAULT ''"
        )
    if "embedding_model" not in existing_cols:
        connection.execute(
            "ALTER TABLE scoring_batches ADD COLUMN embedding_model TEXT NOT NULL DEFAULT ''"
        )


def active_scoring_embedding_lineage(connection) -> tuple[str, str]:
    """Return the active sanitized ``(embedding_backend, embedding_model)`` pair."""

    from .embeddings import resolve_embedding_target

    configured = {
        str(item["key"]): str(item["value"])
        for item in connection.execute(
            "SELECT key,value FROM settings WHERE key IN ('embedding_backend','embedding_model')"
        ).fetchall()
    }
    resolved_backend, resolved_model = resolve_embedding_target(
        configured.get("embedding_backend", settings.embedding_backend),
        configured.get("embedding_model", settings.embedding_model),
    )
    return (
        safe_lineage_identifier(resolved_backend),
        safe_lineage_identifier(resolved_model),
    )


def batch_embedding_lineage_columns(evidence: Mapping[str, Any]) -> tuple[str, str]:
    """Extract ``(embedding_backend, embedding_model)`` columns for ``scoring_batches``."""

    policy = evidence.get("policy")
    raw_backend = (
        evidence.get("embedding_backend")
        or getattr(evidence, "_embedding_backend", "")
        or (policy.get("embedding_backend") if isinstance(policy, Mapping) else "")
    )
    raw_model = (
        evidence.get("embedding_model")
        or getattr(evidence, "_embedding_model", "")
        or (policy.get("embedding_model") if isinstance(policy, Mapping) else "")
    )
    return (
        safe_lineage_identifier(raw_backend, fallback="") if raw_backend else "",
        safe_lineage_identifier(raw_model, fallback="") if raw_model else "",
    )


def inspect_legacy_batch_policy_lineage(
    payload_encoding: Any,
    payload: Any,
    payload_bytes: Any = None,
    payload_sha256: Any = None,
) -> tuple[str, str, bool]:
    """Inspect a pre-migration compressed scoring-batch payload for policy lineage.

    Returns ``(backend, model, enforced)``. ``enforced`` is ``False`` only for
    synthetic legacy fixtures that omitted ``policy`` altogether.
    """

    if str(payload_encoding or "") != "zlib-json" or payload is None:
        return "", "", True
    try:
        raw_json = zlib.decompress(bytes(payload))
        if payload_bytes is not None and int(payload_bytes) != len(raw_json):
            return "", "", True
        if (
            payload_sha256
            and hashlib.sha256(raw_json).hexdigest() != str(payload_sha256)
        ):
            return "", "", True
        parsed = json.loads(raw_json)
    except Exception:
        return "", "", True
    if not isinstance(parsed, Mapping):
        return "", "", True
    if "policy" not in parsed:
        return "", "", False
    policy = parsed.get("policy")
    if not isinstance(policy, Mapping):
        return "", "", True
    return (
        safe_lineage_identifier(policy.get("embedding_backend"), fallback=""),
        safe_lineage_identifier(policy.get("embedding_model"), fallback=""),
        True,
    )


def legacy_batch_policy_lineage(
    payload_encoding: Any,
    payload: Any,
    payload_bytes: Any = None,
    payload_sha256: Any = None,
) -> tuple[str, str]:
    backend, model, _ = inspect_legacy_batch_policy_lineage(
        payload_encoding, payload, payload_bytes, payload_sha256
    )
    return backend, model


def _scoring_batches_has_lineage_columns(connection) -> bool:
    cols = {
        str(col[1])
        for col in connection.execute("PRAGMA table_info(scoring_batches)").fetchall()
    }
    return "embedding_backend" in cols and "embedding_model" in cols


def resolve_stored_batch_embedding_lineage(row_mapping: Mapping[str, Any]) -> tuple[str, str]:
    """Resolve stored or legacy-fallback ``(embedding_backend, embedding_model)`` for replay."""

    row_keys = set(row_mapping.keys())
    raw_backend = (
        str(row_mapping["embedding_backend"] or "")
        if "embedding_backend" in row_keys
        else ""
    )
    raw_model = (
        str(row_mapping["embedding_model"] or "")
        if "embedding_model" in row_keys
        else ""
    )
    stored_backend = (
        safe_lineage_identifier(raw_backend, fallback="") if raw_backend else ""
    )
    stored_model = (
        safe_lineage_identifier(raw_model, fallback="") if raw_model else ""
    )
    if str(row_mapping["capture_status"] or "") != "complete":
        return stored_backend, stored_model
    if not stored_backend or not stored_model:
        legacy_backend, legacy_model = legacy_batch_policy_lineage(
            row_mapping["payload_encoding"],
            row_mapping["payload"],
            row_mapping["payload_bytes"],
            row_mapping["payload_sha256"],
        )
        stored_backend = stored_backend or legacy_backend
        stored_model = stored_model or legacy_model
    return stored_backend, stored_model


def load_batch_embedding_lineage_map(
    connection,
    batch_ids: Iterable[str],
) -> tuple[
    dict[str, str],
    dict[str, tuple[str, str]],
    dict[str, bool],
    dict[tuple[str, int], dict[str, Any]],
]:
    """Load batch capture statuses, embedding targets, enforcement flags, and candidate links."""

    batch_rows: dict[tuple[str, int], dict[str, Any]] = {}
    batch_status: dict[str, str] = {}
    batch_targets: dict[str, tuple[str, str]] = {}
    batch_target_enforced: dict[str, bool] = {}
    legacy_complete_batch_ids: set[str] = set()

    ordered_batch_ids = sorted({str(bid) for bid in batch_ids if bid})
    lineage_select = (
        "b.embedding_backend,b.embedding_model,"
        if ordered_batch_ids and _scoring_batches_has_lineage_columns(connection)
        else "'' AS embedding_backend,'' AS embedding_model,"
    )
    for start in range(0, len(ordered_batch_ids), 400):
        batch = ordered_batch_ids[start : start + 400]
        if not batch:
            continue
        marks = ",".join("?" for _ in batch)
        found_rows = connection.execute(
            f"SELECT b.id,b.capture_status,{lineage_select}"
            "c.candidate_id,c.score,c.identity_hash,"
            "c.input_content_hash FROM scoring_batches b "
            "LEFT JOIN scoring_batch_candidates c ON c.batch_id=b.id "
            f"WHERE b.id IN ({marks})",
            batch,
        ).fetchall()
        for row in found_rows:
            batch_id = str(row["id"])
            status_val = str(row["capture_status"])
            batch_status[batch_id] = status_val
            if batch_id not in batch_targets:
                raw_backend = str(row["embedding_backend"] or "")
                raw_model = str(row["embedding_model"] or "")
                parsed_backend = (
                    safe_lineage_identifier(raw_backend, fallback="")
                    if raw_backend
                    else ""
                )
                parsed_model = (
                    safe_lineage_identifier(raw_model, fallback="")
                    if raw_model
                    else ""
                )
                batch_targets[batch_id] = (parsed_backend, parsed_model)
                batch_target_enforced[batch_id] = bool(raw_backend or raw_model)
                if status_val == "complete" and (
                    not parsed_backend or not parsed_model
                ):
                    legacy_complete_batch_ids.add(batch_id)
            if row["candidate_id"] is not None:
                batch_rows[(batch_id, int(row["candidate_id"]))] = dict(row)

    ordered_legacy_ids = sorted(legacy_complete_batch_ids)
    for start in range(0, len(ordered_legacy_ids), 100):
        batch = ordered_legacy_ids[start : start + 100]
        if not batch:
            continue
        marks = ",".join("?" for _ in batch)
        legacy_rows = connection.execute(
            "SELECT id,payload_encoding,payload,payload_bytes,payload_sha256 "
            f"FROM scoring_batches WHERE id IN ({marks})",
            batch,
        ).fetchall()
        for row in legacy_rows:
            batch_id = str(row["id"])
            existing_backend, existing_model = batch_targets.get(batch_id, ("", ""))
            legacy_backend, legacy_model, legacy_enforced = (
                inspect_legacy_batch_policy_lineage(
                    row["payload_encoding"],
                    row["payload"],
                    row["payload_bytes"],
                    row["payload_sha256"],
                )
            )
            batch_targets[batch_id] = (
                existing_backend or legacy_backend,
                existing_model or legacy_model,
            )
            batch_target_enforced[batch_id] = (
                batch_target_enforced.get(batch_id, False) or legacy_enforced
            )

    return batch_status, batch_targets, batch_target_enforced, batch_rows


def candidates_need_scoring_lineage_refresh(
    connection,
    candidate_ids: Sequence[int],
    *,
    active_backend: str | None = None,
    active_model: str | None = None,
) -> bool:
    """Return True when any candidate lacks a current-target replayable scoring batch."""

    unique_ids = sorted({int(cid) for cid in candidate_ids if cid is not None})
    if not unique_ids:
        return False
    if active_backend is None or active_model is None:
        resolved_backend, resolved_model = active_scoring_embedding_lineage(connection)
        active_backend = active_backend or resolved_backend
        active_model = active_model or resolved_model

    lineage_select = (
        "b.embedding_backend, b.embedding_model, "
        if _scoring_batches_has_lineage_columns(connection)
        else "'' AS embedding_backend, '' AS embedding_model, "
    )
    for start in range(0, len(unique_ids), 400):
        chunk = unique_ids[start : start + 400]
        placeholders = ",".join("?" for _ in chunk)
        rows_found = connection.execute(
            "SELECT c.id, c.status, c.title, c.author, c.score, c.score_batch_id, "
            f"b.capture_status, {lineage_select}"
            "b.payload_encoding, b.payload, b.payload_bytes, b.payload_sha256, "
            "sbc.candidate_id AS linked_candidate_id, sbc.score AS batch_score, "
            "sbc.identity_hash AS batch_identity_hash "
            "FROM candidates c "
            "LEFT JOIN scoring_batches b ON b.id=c.score_batch_id "
            "LEFT JOIN scoring_batch_candidates sbc "
            "  ON sbc.batch_id=b.id AND sbc.candidate_id=c.id "
            f"WHERE c.id IN ({placeholders})",
            chunk,
        ).fetchall()
        if len(rows_found) != len(chunk):
            return True
        for item in rows_found:
            if str(item["status"]) == "new":
                return True
            batch_id = item["score_batch_id"]
            if not isinstance(batch_id, str) or not batch_id:
                return True
            if str(item["capture_status"] or "") != "complete":
                return True
            if item["linked_candidate_id"] is None:
                return True
            try:
                if float(item["score"]) != float(item["batch_score"]):
                    return True
            except (TypeError, ValueError, OverflowError):
                return True
            if _lineage_identity_hash(item["title"], item["author"]) != str(
                item["batch_identity_hash"] or ""
            ):
                return True
            batch_backend, batch_model = resolve_stored_batch_embedding_lineage(item)
            if (batch_backend, batch_model) != (active_backend, active_model):
                return True
    return False
