"""Bounded immutable provenance for materialized base-score jobs."""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import platform
import re
import zlib
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from typing import Any

import numpy as np

from .decision_evidence import (
    MAX_STORED_EVIDENCE_BYTES,
    _canonical_json,
    _identity_hash,
    _json_value,
    _runtime_source_lineage,
    _safe_identifier,
    rotate_recommendation_evidence_if_needed,
)
from .embeddings import content_hash
from .scoring import (
    COMBINED_TO_READ_EXPLANATION,
    GOODREADS_TO_READ_EXPLANATION,
    STORYGRAPH_TO_READ_EXPLANATION,
    TO_READ_SHELF_EXPLANATIONS,
    VALID_TO_READ_SHELF_PROVIDERS,
    document,
    format_to_read_shelf_explanation,
)


LOGGER = logging.getLogger(__name__)
SCORING_BATCH_SCHEMA_VERSION = 2
SUPPORTED_SCORING_BATCH_SCHEMA_VERSIONS = frozenset({1, 2})
MAX_SCORING_READS = 10_000
MAX_SCORING_CANDIDATES = 5_000
MAX_SCORING_VECTORS = 15_000
MAX_SCORING_VECTOR_DIMENSIONS = 8_192
MAX_SCORING_VECTOR_BYTES = 64 * 1024 * 1024
MAX_SCORING_JSON_BYTES = 16 * 1024 * 1024
MAX_SCORING_FIELD_BYTES = 24 * 1024

READ_FIELDS = (
    "id", "title", "author", "additional_authors", "rating", "read_at", "isbn",
    "openlibrary_work_id", "genres", "description", "first_publication_year", "publication_work_id",
)
IDENTITY_READ_FIELDS = (
    "id", "title", "author", "additional_authors", "isbn", "openlibrary_work_id",
    "quality_work_id", "quality_provider",
    "read_metadata_work_id", "read_metadata_identity_provider",
    "read_metadata_identity_provider_id", "read_metadata_identity_hash",
)
CANDIDATE_FIELDS = (
    "id", "title", "author", "description", "genres", "status", "score",
    "source_id", "source_name", "source_weight", "source_url", "isbn13", "isbn10",
    "quality_status", "quality_score", "catalog_confidence", "quality_work_id",
    "quality_provider", "quality_provider_id", "quality_isbn13", "quality_isbn10", "score_batch_id",
    "first_publication_year", "publication_work_id",
)


class _LimitError(ValueError):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _snapshot(item: Mapping[str, Any], fields: Iterable[str]) -> dict[str, Any]:
    if not isinstance(item, Mapping):
        raise _LimitError("invalid_input_row")
    result = {}
    for field in fields:
        if field not in item:
            continue
        value = _json_value(item[field])
        if isinstance(value, str) and len(value.encode("utf-8")) > MAX_SCORING_FIELD_BYTES:
            raise _LimitError("field_limit_exceeded")
        result[field] = value
    return result


def _vector_values(vector: Any) -> tuple[bytes, int]:
    try:
        values = np.asarray(vector, dtype=np.float32)
    except (TypeError, ValueError, OverflowError) as exc:
        raise _LimitError("invalid_vector") from exc
    if (
        values.ndim != 1
        or not values.size
        or values.size > MAX_SCORING_VECTOR_DIMENSIONS
        or not np.isfinite(values).all()
    ):
        raise _LimitError("invalid_vector")
    raw = values.astype(np.dtype("<f4"), copy=False).tobytes(order="C")
    return raw, int(values.size)


def _vector_cache_rows(
    connection, *, backend: str, model: str, entities: list[tuple[str, int]]
):
    found = {}
    for entity_type in ("read", "candidate"):
        entity_ids = [entity_id for kind, entity_id in entities if kind == entity_type]
        for start in range(0, len(entity_ids), 400):
            batch = entity_ids[start : start + 400]
            if not batch:
                continue
            marks = ",".join("?" for _ in batch)
            rows = connection.execute(
                "SELECT entity_id,content_hash,dimensions FROM embeddings "
                "WHERE entity_type=? AND backend=? AND model=? "
                f"AND entity_id IN ({marks})",
                (entity_type, backend, model, *batch),
            ).fetchall()
            found.update(
                {
                    (entity_type, int(row["entity_id"])): (
                        str(row["content_hash"] or ""), int(row["dimensions"] or 0)
                    )
                    for row in rows
                }
            )
    return found


def _incomplete(
    reason: str,
    *,
    captured_at: str,
    read_count: int = 0,
    candidate_count: int = 0,
    vector_count: int = 0,
) -> dict[str, Any]:
    return {
        "schema_version": SCORING_BATCH_SCHEMA_VERSION,
        "capture_status": "incomplete",
        "reason": reason,
        "captured_at": captured_at,
        "read_count": max(0, int(read_count)),
        "candidate_count": max(0, int(candidate_count)),
        "vector_count": max(0, int(vector_count)),
    }


def _infer_to_read_providers_from_explanation(explanation: Any) -> list[str]:
    if isinstance(explanation, list):
        if COMBINED_TO_READ_EXPLANATION in explanation:
            return ["goodreads", "storygraph"]
        if STORYGRAPH_TO_READ_EXPLANATION in explanation:
            return ["storygraph"]
    return ["goodreads"]


def build_scoring_batch_evidence(
    connection,
    *,
    captured_at: str,
    read_history,
    rated_reads,
    candidates,
    ranked,
    read_vectors,
    candidate_vectors,
    backend: str,
    model: str,
    scoring_batch_size: int,
    to_read_candidate_ids: Iterable[int] | None = None,
    to_read_candidate_sources: Mapping[Any, Iterable[str]] | None = None,
) -> dict[str, Any]:
    """Build replay inputs for the exact inputs and outputs written by a scorer job.

    The active scorer's result is a materialized score. This artifact stores
    both the complete read identity projection used for eligibility and the
    rated reads, candidate inputs, exact vectors, and outputs passed/written
    by that particular invocation, plus candidate-scoped `to_read_candidate_ids`
    without copying raw Goodreads shelf contents.
    """

    read_count = len(read_history) if hasattr(read_history, "__len__") else 0
    candidate_count = len(candidates) if hasattr(candidates, "__len__") else 0
    vector_count = 0
    try:
        all_reads = _bounded_list(read_history, MAX_SCORING_READS, "read_limit_exceeded")
        reads = _bounded_list(rated_reads, MAX_SCORING_READS, "read_limit_exceeded")
        candidate_items = _bounded_list(candidates, MAX_SCORING_CANDIDATES, "candidate_limit_exceeded")
        ranked_items = _bounded_list(ranked, MAX_SCORING_CANDIDATES, "candidate_limit_exceeded")
        if len(all_reads) > MAX_SCORING_READS:
            raise _LimitError("read_limit_exceeded")
        if len(candidate_items) > MAX_SCORING_CANDIDATES or len(ranked_items) > MAX_SCORING_CANDIDATES:
            raise _LimitError("candidate_limit_exceeded")
        if len(reads) != len(read_vectors):
            raise _LimitError("read_vector_count_mismatch")
        by_candidate = {int(item["id"]): item for item in candidate_items}
        output_by_id = {int(item["id"]): item for item in ranked_items}
        if (
            len(by_candidate) != len(candidate_items)
            or len(output_by_id) != len(ranked_items)
            or set(by_candidate) != set(output_by_id)
        ):
            raise _LimitError("candidate_output_mismatch")
        candidate_ids = list(by_candidate)
        candidate_vector_ids = set(candidate_ids)
        if not candidate_vector_ids.issubset(candidate_vectors):
            raise _LimitError("candidate_vector_missing")

        read_snapshots = [_snapshot(item, READ_FIELDS) for item in all_reads]
        read_identity = [_snapshot(item, IDENTITY_READ_FIELDS) for item in all_reads]
        rated_read_ids = [int(item["id"]) for item in reads]
        rated_read_snapshots = [_snapshot(item, READ_FIELDS) for item in reads]
        candidate_snapshots = [_snapshot(item, CANDIDATE_FIELDS) for item in candidate_items]

        if to_read_candidate_ids is not None:
            raw_matched = _bounded_list(
                to_read_candidate_ids, MAX_SCORING_CANDIDATES, "candidate_limit_exceeded"
            )
            matched_to_read_set: set[int] = set()
            for raw_cid in raw_matched:
                if isinstance(raw_cid, bool):
                    raise _LimitError("invalid_shelf_match_manifest")
                try:
                    cid = int(raw_cid)
                except (TypeError, ValueError, OverflowError) as exc:
                    raise _LimitError("invalid_shelf_match_manifest") from exc
                if cid not in candidate_vector_ids:
                    raise _LimitError("invalid_shelf_match_manifest")
                matched_to_read_set.add(cid)
        else:
            matched_to_read_set = set()
            for cid in candidate_ids:
                out = output_by_id[cid]
                if bool(out.get("on_goodreads_to_read")):
                    matched_to_read_set.add(cid)
                    continue
                try:
                    if float(out.get("shelf_boost") or 0.0) > 0:
                        matched_to_read_set.add(cid)
                except (TypeError, ValueError, OverflowError):
                    pass
        matched_to_read_ids = sorted(matched_to_read_set)
        matched_to_read_sources: dict[str, list[str]] = {}
        if to_read_candidate_sources is not None:
            if not isinstance(to_read_candidate_sources, Mapping):
                raise _LimitError("invalid_shelf_match_manifest")
            for raw_cid, raw_providers in to_read_candidate_sources.items():
                if isinstance(raw_cid, bool):
                    raise _LimitError("invalid_shelf_match_manifest")
                try:
                    cid = int(raw_cid)
                except (TypeError, ValueError, OverflowError) as exc:
                    raise _LimitError("invalid_shelf_match_manifest") from exc
                if (
                    cid not in matched_to_read_set
                    or isinstance(raw_providers, (str, bytes))
                    or not isinstance(raw_providers, Iterable)
                ):
                    raise _LimitError("invalid_shelf_match_manifest")
                providers = sorted(
                    {
                        str(provider)
                        for provider in raw_providers
                        if isinstance(provider, str)
                        and provider in VALID_TO_READ_SHELF_PROVIDERS
                    }
                )
                raw_list = list(raw_providers)
                if not providers or any(
                    not isinstance(provider, str)
                    or provider not in VALID_TO_READ_SHELF_PROVIDERS
                    for provider in raw_list
                ):
                    raise _LimitError("invalid_shelf_match_manifest")
                matched_to_read_sources[str(cid)] = providers
        for cid in matched_to_read_ids:
            key = str(cid)
            if key not in matched_to_read_sources:
                matched_to_read_sources[key] = _infer_to_read_providers_from_explanation(
                    output_by_id[cid].get("explanation")
                )

        outputs = []
        candidate_descriptors = {}
        for candidate_id in candidate_ids:
            output = output_by_id[candidate_id]
            try:
                score = float(output["score"])
                base_score = float(output.get("base_score", score))
                shelf_boost = float(output.get("shelf_boost", round(score - base_score, 1)))
                metadata_confidence = float(output["metadata_confidence"])
            except (KeyError, TypeError, ValueError, OverflowError) as exc:
                raise _LimitError("invalid_candidate_output") from exc
            if (
                not math.isfinite(score)
                or not math.isfinite(base_score)
                or not math.isfinite(shelf_boost)
                or not math.isfinite(metadata_confidence)
            ):
                raise _LimitError("invalid_candidate_output")
            candidate_input = by_candidate[candidate_id]
            input_text_hash = content_hash(document(dict(candidate_input)))
            identity_hash = _identity_hash(candidate_input.get("title"), candidate_input.get("author"))
            candidate_descriptors[candidate_id] = {
                "score": score,
                "identity_hash": identity_hash,
                "input_content_hash": input_text_hash,
            }
            outputs.append(
                {
                    "candidate_id": candidate_id,
                    "base_score": base_score,
                    "score": score,
                    "shelf_boost": shelf_boost,
                    "on_goodreads_to_read": candidate_id in matched_to_read_set,
                    "metadata_confidence": metadata_confidence,
                    "explanation": _json_value(output.get("explanation") or []),
                    **({"publication_era": _json_value(output["publication_era"])}
                       if "publication_era" in output else {}),
                }
            )

        configured_backend = _safe_identifier(backend)
        configured_model = _safe_identifier(model)
        vector_artifacts = []
        vector_bytes_total = 0
        source_documents: dict[tuple[str, int], tuple[str, Mapping[str, Any]]] = {}
        for read in reads:
            read_id = int(read["id"])
            source_documents[("read", read_id)] = (content_hash(document(dict(read))), read)
        for candidate_id in candidate_ids:
            source_documents[("candidate", candidate_id)] = (
                content_hash(document(dict(by_candidate[candidate_id]))),
                by_candidate[candidate_id],
            )
        vector_entities = [
            *(('read', read_id) for read_id in rated_read_ids),
            *(("candidate", candidate_id) for candidate_id in candidate_ids),
        ]
        vector_rows = _vector_cache_rows(
            connection,
            backend=configured_backend,
            model=configured_model,
            entities=vector_entities,
        )
        vector_specs = [
            *(('read', read_id, read_vectors[position]) for position, read_id in enumerate(rated_read_ids)),
            *(("candidate", candidate_id, candidate_vectors[candidate_id]) for candidate_id in candidate_ids),
        ]
        if len(vector_specs) > MAX_SCORING_VECTORS:
            raise _LimitError("vector_count_exceeded")
        seen_vector_keys: set[tuple[str, int]] = set()
        for entity_type, entity_id, vector in vector_specs:
            key = (entity_type, int(entity_id))
            if key in seen_vector_keys:
                raise _LimitError("duplicate_vector_identity")
            seen_vector_keys.add(key)
            raw, dimensions = _vector_values(vector)
            vector_bytes_total += len(raw)
            vector_count += 1
            if vector_bytes_total > MAX_SCORING_VECTOR_BYTES:
                raise _LimitError("vector_bytes_exceeded")
            source_hash, _source_item = source_documents[key]
            stored_hash, stored_dimensions = vector_rows.get(key, ("", 0))
            artifact_spec = _canonical_json(
                {
                    "backend": configured_backend,
                    "model": configured_model,
                    "dimensions": dimensions,
                    "encoding": "float32-le",
                }
            )
            vector_artifacts.append(
                {
                    "entity_type": entity_type,
                    "entity_id": int(entity_id),
                    "backend": configured_backend,
                    "model": configured_model,
                    "dimensions": dimensions,
                    "encoding": "float32-le",
                    "source_content_hash": source_hash,
                    "stored_cache_content_hash": stored_hash,
                    "source_hash_status": (
                        "cache_match" if stored_hash and stored_hash == source_hash
                        else "cache_mismatch" if stored_hash
                        else "cache_row_missing"
                    ),
                    "stored_cache_dimensions": stored_dimensions,
                    "artifact_hash": hashlib.sha256(artifact_spec + b"\0" + raw).hexdigest(),
                    "vector_sha256": hashlib.sha256(raw).hexdigest(),
                    "dimension_status": (
                        "cache_match" if stored_dimensions == dimensions
                        else "cache_mismatch" if stored_dimensions
                        else "cache_row_missing"
                    ),
                    "vector_bytes": raw,
                }
            )

        lineage = _runtime_source_lineage()
        try:
            import sklearn
            sklearn_version = str(sklearn.__version__)
        except Exception:
            sklearn_version = "unavailable"
        evidence = {
            "schema_version": SCORING_BATCH_SCHEMA_VERSION,
            "capture_status": "complete",
            "captured_at": captured_at,
            "policy": {
                "name": "materialized_base_score",
                "version": "rank-candidates-source-confidence-era-gated-v2",
                "runtime_code_id": lineage["runtime_code_id"],
                "source_hashes": lineage["source_hashes"],
                "deployment_build_id": _safe_identifier(os.environ.get("BOOKWARD_BUILD_ID")),
                "build_id_source": (
                    "environment"
                    if _safe_identifier(os.environ.get("BOOKWARD_BUILD_ID")) != "unknown"
                    else "runtime_source_hash"
                ),
                "embedding_backend": configured_backend,
                "embedding_model": configured_model,
                "scoring_batch_size": int(scoring_batch_size),
                "python_version": platform.python_version(),
                "numpy_version": str(np.__version__),
                "scikit_learn_version": sklearn_version,
            },
            "input_selection": {
                "rated_read_ids": rated_read_ids,
                "candidate_filter": (
                    "active_new_or_recommended_accepted_enabled_not_in_any_read_identity_or_"
                    "current_verified_openlibrary_read_work_id"
                ),
                "candidate_count": len(candidate_items),
                "to_read_candidate_ids": matched_to_read_ids,
                "to_read_candidate_sources": {
                    str(cid): matched_to_read_sources[str(cid)]
                    for cid in matched_to_read_ids
                },
            },
            "read_history": read_snapshots,
            "read_identity_projection": read_identity,
            # Preserve the exact records passed to rank_candidates separately
            # from the full-history identity exclusion projection.
            "rated_read_inputs": rated_read_snapshots,
            "candidate_inputs": candidate_snapshots,
            "candidate_outputs": outputs,
            "vectors": [
                {key: value for key, value in item.items() if key != "vector_bytes"}
                for item in vector_artifacts
            ],
        }
        raw_json = _canonical_json(evidence)
        if len(raw_json) > MAX_SCORING_JSON_BYTES:
            raise _LimitError("evidence_json_bytes_exceeded")
        evidence["_raw_json"] = raw_json
        evidence["_vector_artifacts"] = vector_artifacts
        evidence["_candidate_descriptors"] = [
            {"candidate_id": candidate_id, **candidate_descriptors[candidate_id]}
            for candidate_id in candidate_ids
        ]
        evidence["_vector_bytes"] = vector_bytes_total
        return evidence
    except _LimitError as exc:
        return _incomplete(
            exc.reason,
            captured_at=captured_at,
            read_count=read_count,
            candidate_count=candidate_count,
            vector_count=vector_count,
        )
    except Exception:
        LOGGER.warning("Scoring batch evidence capture failed")
        return _incomplete(
            "capture_failed",
            captured_at=captured_at,
            read_count=read_count,
            candidate_count=candidate_count,
            vector_count=vector_count,
        )


def _bounded_list(values, limit: int, reason: str) -> list[Any]:
    result = []
    for value in values:
        if len(result) >= limit:
            raise _LimitError(reason)
        result.append(value)
    return result


def _insert_incomplete(connection, *, batch_id: str, evidence: Mapping[str, Any], reason: str) -> str:
    bounded_reason = str(reason)[:80]
    captured_at = str(evidence.get("captured_at") or _utc_now())
    marker_bytes = 192 + len(bounded_reason.encode("utf-8")) + len(captured_at.encode("utf-8"))
    budget = connection.execute(
        "SELECT used_bytes FROM recommendation_evidence_budget WHERE id=1"
    ).fetchone()
    used_bytes = int(budget["used_bytes"] if budget else 0)
    if used_bytes + marker_bytes > MAX_STORED_EVIDENCE_BYTES:
        LOGGER.warning("Scoring batch evidence marker skipped because the shared evidence budget is full")
        return "unavailable"
    connection.execute(
        "INSERT INTO scoring_batches(" 
        "id,schema_version,capture_status,reason,captured_at,read_count,candidate_count,vector_count) "
        "VALUES(?,?,?,?,?,?,?,?)",
        (
            batch_id,
            SCORING_BATCH_SCHEMA_VERSION,
            "incomplete",
            bounded_reason,
            captured_at,
            max(0, int(evidence.get("read_count") or 0)),
            max(0, int(evidence.get("candidate_count") or 0)),
            max(0, int(evidence.get("vector_count") or 0)),
        ),
    )
    return "incomplete"


def persist_scoring_batch(connection, *, batch_id: str, evidence: Mapping[str, Any]) -> str:
    """Persist a complete batch or an explicit small incomplete marker."""

    if evidence.get("capture_status") != "complete":
        return _insert_incomplete(
            connection,
            batch_id=batch_id,
            evidence=evidence,
            reason=str(evidence.get("reason") or "capture_unavailable"),
        )
    try:
        schema_version = int(evidence.get("schema_version") or 0)
    except (TypeError, ValueError, OverflowError):
        schema_version = 0
    if schema_version not in SUPPORTED_SCORING_BATCH_SCHEMA_VERSIONS:
        return _insert_incomplete(connection, batch_id=batch_id, evidence=evidence, reason="unsupported_schema")
    artifacts = evidence.get("_vector_artifacts")
    candidates = evidence.get("_candidate_descriptors")
    raw_json = evidence.get("_raw_json")
    if not isinstance(artifacts, list) or not isinstance(candidates, list) or not isinstance(raw_json, bytes):
        return _insert_incomplete(connection, batch_id=batch_id, evidence=evidence, reason="invalid_batch_manifest")

    packed = zlib.compress(raw_json, level=1)
    new_vector_bytes = 0
    counted_new_hashes: set[str] = set()
    vector_records = []
    try:
        for descriptor in artifacts:
            raw = descriptor.get("vector_bytes")
            dimensions = int(descriptor.get("dimensions") or 0)
            if (
                not isinstance(raw, bytes)
                or not raw
                or dimensions <= 0
                or dimensions > MAX_SCORING_VECTOR_DIMENSIONS
                or len(raw) != dimensions * 4
                or descriptor.get("encoding") != "float32-le"
            ):
                raise _LimitError("invalid_vector_artifact")
            backend = _safe_identifier(descriptor.get("backend"))
            model = _safe_identifier(descriptor.get("model"))
            entity_type = str(descriptor.get("entity_type") or "")
            entity_id = int(descriptor.get("entity_id") or 0)
            if entity_type not in {"read", "candidate"} or entity_id <= 0:
                raise _LimitError("invalid_vector_artifact")
            spec = _canonical_json(
                {"backend": backend, "model": model, "dimensions": dimensions, "encoding": "float32-le"}
            )
            artifact_hash = hashlib.sha256(spec + b"\0" + raw).hexdigest()
            if (
                descriptor.get("artifact_hash") != artifact_hash
                or descriptor.get("vector_sha256") != hashlib.sha256(raw).hexdigest()
            ):
                raise _LimitError("invalid_vector_checksum")
            exists = connection.execute(
                "SELECT 1 FROM recommendation_evidence_vectors WHERE artifact_hash=?",
                (artifact_hash,),
            ).fetchone()
            if exists is None and artifact_hash not in counted_new_hashes:
                new_vector_bytes += len(raw)
                counted_new_hashes.add(artifact_hash)
            vector_records.append((entity_type, entity_id, backend, model, dimensions, raw, artifact_hash))

        candidate_records = []
        for item in candidates:
            if not isinstance(item, Mapping):
                raise _LimitError("invalid_candidate_manifest")
            candidate_id = int(item.get("candidate_id") or 0)
            score = float(item.get("score"))
            identity_hash = str(item.get("identity_hash") or "")
            input_hash = str(item.get("input_content_hash") or "")
            if (
                candidate_id <= 0
                or not math.isfinite(score)
                or not re.fullmatch(r"[0-9a-f]{64}", identity_hash)
                or not re.fullmatch(r"[0-9a-f]{64}", input_hash)
            ):
                raise _LimitError("invalid_candidate_manifest")
            candidate_records.append((candidate_id, score, identity_hash, input_hash))
        reference_bytes = 96 * len(vector_records) + sum(
            96 + len(identity_hash) + len(input_hash)
            for _, _, identity_hash, input_hash in candidate_records
        )
        history_ids = [int(item["id"]) for item in evidence.get("read_history", [])]
        rated_input_ids = [
            int(item["id"]) for item in evidence.get("rated_read_inputs", [])
        ]
        read_ids = sorted(set(history_ids) | set(rated_input_ids))
        history_count = len(history_ids)
        if (
            history_count != int(evidence.get("read_count", history_count))
            or len(set(history_ids)) != len(history_ids)
            or len(set(rated_input_ids)) != len(rated_input_ids)
            or any(read_id <= 0 for read_id in read_ids)
        ):
            raise _LimitError("invalid_read_manifest")
        read_reference_bytes = 64 * len(read_ids)
        captured_at = str(evidence.get("captured_at") or _utc_now())
        header_bytes = 192 + len(captured_at.encode("utf-8"))
        if (
            len(raw_json) > MAX_SCORING_JSON_BYTES
            or len(packed) > MAX_SCORING_JSON_BYTES
        ):
            raise _LimitError("storage_quota_exceeded")
        unique_vector_bytes: dict[str, int] = {}
        for _etype, _eid, _backend, _model, _dims, raw, artifact_hash in vector_records:
            unique_vector_bytes.setdefault(artifact_hash, len(raw))
        rotate_recommendation_evidence_if_needed(
            connection,
            incoming_bytes=(
                header_bytes
                + len(packed)
                + sum(unique_vector_bytes.values())
                + reference_bytes
                + read_reference_bytes
            ),
            max_bytes=MAX_STORED_EVIDENCE_BYTES,
        )
        new_vector_bytes = 0
        for artifact_hash, byte_len in unique_vector_bytes.items():
            exists = connection.execute(
                "SELECT 1 FROM recommendation_evidence_vectors WHERE artifact_hash=?",
                (artifact_hash,),
            ).fetchone()
            if exists is None:
                new_vector_bytes += byte_len
        budget_row = connection.execute(
            "SELECT used_bytes FROM recommendation_evidence_budget WHERE id=1"
        ).fetchone()
        used_bytes = int(budget_row["used_bytes"] if budget_row else 0)
        if (
            used_bytes
            + header_bytes
            + len(packed)
            + new_vector_bytes
            + reference_bytes
            + read_reference_bytes
            > MAX_STORED_EVIDENCE_BYTES
        ):
            raise _LimitError("storage_quota_exceeded")
    except _LimitError as exc:
        return _insert_incomplete(connection, batch_id=batch_id, evidence=evidence, reason=exc.reason)
    except Exception:
        LOGGER.warning("Scoring batch evidence validation failed")
        return _insert_incomplete(connection, batch_id=batch_id, evidence=evidence, reason="validation_failed")

    payload_sha256 = hashlib.sha256(raw_json).hexdigest()
    connection.execute(
        "INSERT INTO scoring_batches(" 
        "id,schema_version,capture_status,reason,captured_at,payload_encoding,payload,payload_sha256," 
        "payload_bytes,read_count,candidate_count,vector_count) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            batch_id,
            schema_version,
            "complete",
            "",
            str(evidence["captured_at"]),
            "zlib-json",
            packed,
            payload_sha256,
            len(raw_json),
            len(evidence["read_history"]),
            len(evidence["candidate_outputs"]),
            len(vector_records),
        ),
    )
    for entity_type, entity_id, backend, model, dimensions, raw, artifact_hash in vector_records:
        connection.execute(
            "INSERT OR IGNORE INTO recommendation_evidence_vectors(" 
            "artifact_hash,backend,model,dimensions,encoding,vector) VALUES(?,?,?,?,?,?)",
            (artifact_hash, backend, model, dimensions, "float32-le", raw),
        )
        stored = connection.execute(
            "SELECT vector FROM recommendation_evidence_vectors WHERE artifact_hash=?",
            (artifact_hash,),
        ).fetchone()
        if stored is None or bytes(stored["vector"]) != raw:
            raise ValueError("Scoring vector artifact hash collision")
        connection.execute(
            "INSERT INTO scoring_batch_vectors(batch_id,entity_type,entity_id,artifact_hash) "
            "VALUES(?,?,?,?)",
            (batch_id, entity_type, entity_id, artifact_hash),
        )
    for candidate_id, score, identity_hash, input_hash in candidate_records:
        connection.execute(
            "INSERT INTO scoring_batch_candidates(batch_id,candidate_id,score,identity_hash,input_content_hash) "
            "VALUES(?,?,?,?,?)",
            (batch_id, candidate_id, score, identity_hash, input_hash),
        )
    for read_id in read_ids:
        connection.execute(
            "INSERT INTO scoring_batch_reads(batch_id,read_id) VALUES(?,?)",
            (batch_id, read_id),
        )
    return "complete"


def load_scoring_batch(connection, batch_id: str) -> dict[str, Any] | None:
    """Load and verify a scoring replay artifact and all referenced vectors."""

    row = connection.execute(
        "SELECT schema_version,capture_status,reason,captured_at,payload_encoding,payload," 
        "payload_sha256,payload_bytes,read_count,candidate_count,vector_count "
        "FROM scoring_batches WHERE id=?",
        (batch_id,),
    ).fetchone()
    if row is None:
        return None
    result = {
        "schema_version": int(row["schema_version"]),
        "capture_status": str(row["capture_status"]),
        "reason": str(row["reason"] or ""),
        "captured_at": str(row["captured_at"]),
    }
    if row["capture_status"] != "complete":
        return result
    if row["payload_encoding"] != "zlib-json" or row["payload"] is None:
        raise ValueError("Unsupported scoring batch encoding")
    try:
        raw_json = zlib.decompress(bytes(row["payload"]))
        if len(raw_json) != int(row["payload_bytes"]):
            raise ValueError("Scoring batch size does not match")
        if hashlib.sha256(raw_json).hexdigest() != str(row["payload_sha256"]):
            raise ValueError("Scoring batch checksum does not match")
        payload = json.loads(raw_json)
    except (zlib.error, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("Scoring batch payload is unreadable") from exc
    schema_version = int(row["schema_version"])
    if (
        not isinstance(payload, dict)
        or schema_version not in SUPPORTED_SCORING_BATCH_SCHEMA_VERSIONS
        or int(payload.get("schema_version", 0)) != schema_version
    ):
        raise ValueError("Unsupported scoring batch schema")
    if schema_version >= 2:
        if "goodreads_shelf_items" in payload:
            raise ValueError("Scoring batch must not persist raw Goodreads shelf items")
        input_selection = payload.get("input_selection")
        to_read_ids = (
            input_selection.get("to_read_candidate_ids")
            if isinstance(input_selection, dict)
            else None
        )
        if (
            not isinstance(to_read_ids, list)
            or len(to_read_ids) > MAX_SCORING_CANDIDATES
            or any(isinstance(cid, bool) or not isinstance(cid, int) for cid in to_read_ids)
            or len(set(to_read_ids)) != len(to_read_ids)
        ):
            raise ValueError("Scoring batch Goodreads shelf match manifest is invalid")
        raw_to_read_sources = (
            input_selection.get("to_read_candidate_sources")
            if isinstance(input_selection, dict)
            else None
        )
        if raw_to_read_sources is not None:
            to_read_id_lookup = set(to_read_ids)
            if (
                not isinstance(raw_to_read_sources, dict)
                or len(raw_to_read_sources) > len(to_read_ids)
            ):
                raise ValueError("Scoring batch Goodreads shelf match manifest is invalid")
            for raw_key, raw_providers in raw_to_read_sources.items():
                if not isinstance(raw_key, str) or not re.fullmatch(r"[0-9]+", raw_key):
                    raise ValueError("Scoring batch Goodreads shelf match manifest is invalid")
                cid = int(raw_key)
                if (
                    cid not in to_read_id_lookup
                    or not isinstance(raw_providers, list)
                    or not raw_providers
                    or len(set(raw_providers)) != len(raw_providers)
                    or any(
                        not isinstance(provider, str)
                        or provider not in VALID_TO_READ_SHELF_PROVIDERS
                        for provider in raw_providers
                    )
                ):
                    raise ValueError("Scoring batch Goodreads shelf match manifest is invalid")
        for provider_key in (
            "goodreads_to_read_candidate_ids",
            "storygraph_to_read_candidate_ids",
        ):
            raw_provider_ids = (
                input_selection.get(provider_key)
                if isinstance(input_selection, dict)
                else None
            )
            if raw_provider_ids is not None:
                if (
                    not isinstance(raw_provider_ids, list)
                    or len(raw_provider_ids) > MAX_SCORING_CANDIDATES
                    or any(
                        isinstance(cid, bool) or not isinstance(cid, int)
                        for cid in raw_provider_ids
                    )
                    or len(set(raw_provider_ids)) != len(raw_provider_ids)
                    or not set(raw_provider_ids).issubset(set(to_read_ids))
                ):
                    raise ValueError("Scoring batch Goodreads shelf match manifest is invalid")
    vectors = []
    for descriptor in payload.get("vectors", []):
        if not isinstance(descriptor, dict):
            raise ValueError("Scoring batch vector manifest is invalid")
        linked = connection.execute(
            "SELECT v.backend,v.model,v.dimensions,v.encoding,v.vector "
            "FROM scoring_batch_vectors r JOIN recommendation_evidence_vectors v "
            "ON v.artifact_hash=r.artifact_hash WHERE r.batch_id=? AND r.entity_type=? "
            "AND r.entity_id=? AND r.artifact_hash=?",
            (
                batch_id,
                str(descriptor.get("entity_type") or ""),
                int(descriptor.get("entity_id") or 0),
                str(descriptor.get("artifact_hash") or ""),
            ),
        ).fetchone()
        if linked is None:
            raise ValueError("Scoring batch vector artifact is missing")
        raw = bytes(linked["vector"])
        dimensions = int(linked["dimensions"])
        spec = _canonical_json(
            {
                "backend": str(linked["backend"]),
                "model": str(linked["model"]),
                "dimensions": dimensions,
                "encoding": str(linked["encoding"]),
            }
        )
        if (
            linked["encoding"] != "float32-le"
            or len(raw) != dimensions * 4
            or hashlib.sha256(spec + b"\0" + raw).hexdigest() != descriptor.get("artifact_hash")
            or hashlib.sha256(raw).hexdigest() != descriptor.get("vector_sha256")
        ):
            raise ValueError("Scoring batch vector checksum does not match")
        vectors.append({**descriptor, "vector_bytes": raw})
    if len(vectors) != int(row["vector_count"]):
        raise ValueError("Scoring batch vector count does not match")
    candidates = [
        dict(item)
        for item in connection.execute(
            "SELECT candidate_id,score,identity_hash,input_content_hash "
            "FROM scoring_batch_candidates WHERE batch_id=? ORDER BY rowid",
            (batch_id,),
        ).fetchall()
    ]
    if len(candidates) != int(row["candidate_count"]):
        raise ValueError("Scoring batch candidate count does not match")
    outputs = payload.get("candidate_outputs")
    if not isinstance(outputs, list) or len(outputs) != len(candidates):
        raise ValueError("Scoring batch candidate output count does not match")
    expected = {
        int(item["candidate_id"]): float(item["score"])
        for item in outputs
        if isinstance(item, dict) and "candidate_id" in item and "score" in item
    }
    actual = {
        int(item["candidate_id"]): float(item["score"])
        for item in candidates
    }
    if len(expected) != len(outputs) or expected != actual:
        raise ValueError("Scoring batch candidate outputs do not match immutable links")
    if schema_version >= 2:
        to_read_id_set = set(payload["input_selection"]["to_read_candidate_ids"])
        if not to_read_id_set.issubset(expected):
            raise ValueError("Scoring batch Goodreads shelf match manifest is invalid")
        for item in outputs:
            try:
                base_score = float(item["base_score"])
                shelf_boost = float(item["shelf_boost"])
            except (KeyError, TypeError, ValueError, OverflowError) as exc:
                raise ValueError("Scoring batch base-score manifest is invalid") from exc
            if not math.isfinite(base_score) or not math.isfinite(shelf_boost):
                raise ValueError("Scoring batch base-score manifest is invalid")
            if "on_goodreads_to_read" in item and (
                not isinstance(item["on_goodreads_to_read"], bool)
                or item["on_goodreads_to_read"] != (int(item["candidate_id"]) in to_read_id_set)
            ):
                raise ValueError("Scoring batch Goodreads shelf match manifest is invalid")
    input_by_id = {
        int(item["id"]): item
        for item in payload.get("candidate_inputs", [])
        if isinstance(item, dict) and "id" in item
    }
    if len(input_by_id) != int(row["candidate_count"]) or set(input_by_id) != set(expected):
        raise ValueError("Scoring batch candidate inputs do not match outputs")
    for link in candidates:
        candidate_id = int(link["candidate_id"])
        item = input_by_id[candidate_id]
        if (
            str(link["identity_hash"])
            != _identity_hash(item.get("title"), item.get("author"))
            or str(link["input_content_hash"])
            != content_hash(document(dict(item)))
        ):
            raise ValueError("Scoring batch candidate input hash does not match")
    if len(payload.get("read_history", [])) != int(row["read_count"]):
        raise ValueError("Scoring batch read count does not match")
    linked_reads = {
        int(item["read_id"])
        for item in connection.execute(
            "SELECT read_id FROM scoring_batch_reads WHERE batch_id=?", (batch_id,)
        ).fetchall()
    }
    try:
        history_ids = [int(item["id"]) for item in payload.get("read_history", [])]
        rated_input_ids = [int(item["id"]) for item in payload.get("rated_read_inputs", [])]
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise ValueError("Scoring batch read manifest is invalid") from exc
    if (
        len(history_ids) != int(row["read_count"])
        or len(set(history_ids)) != len(history_ids)
        or len(set(rated_input_ids)) != len(rated_input_ids)
        or any(read_id <= 0 for read_id in (*history_ids, *rated_input_ids))
    ):
        raise ValueError("Scoring batch read manifest is invalid")
    payload_reads = set(history_ids) | set(rated_input_ids)
    if linked_reads != payload_reads:
        raise ValueError("Scoring batch read links do not match payload")
    payload["vectors"] = vectors
    result["decision"] = payload
    result["candidate_links"] = candidates
    return result


def replay_scoring_batch(record_or_decision: Mapping[str, Any]) -> dict[str, Any]:
    """Deterministically replay a scoring batch archive including candidate-scoped shelf boosts."""

    from .ranking import rank_candidates

    if not isinstance(record_or_decision, Mapping):
        raise ValueError("Scoring batch record must be a mapping")
    if "decision" in record_or_decision and isinstance(record_or_decision.get("decision"), Mapping):
        if record_or_decision.get("capture_status") != "complete":
            raise ValueError("Incomplete scoring batch cannot be replayed")
        decision = record_or_decision["decision"]
    else:
        if record_or_decision.get("capture_status") not in (None, "complete"):
            raise ValueError("Incomplete scoring batch cannot be replayed")
        decision = record_or_decision

    schema_version = int(decision.get("schema_version") or 0)
    if schema_version not in SUPPORTED_SCORING_BATCH_SCHEMA_VERSIONS:
        raise ValueError("Unsupported scoring batch schema")

    vector_sources = decision.get("_vector_artifacts") or decision.get("vectors") or []
    vector_map: dict[tuple[str, int], np.ndarray] = {}
    for item in vector_sources:
        if not isinstance(item, Mapping) or "vector_bytes" not in item:
            continue
        key = (str(item["entity_type"]), int(item["entity_id"]))
        vector_map[key] = np.frombuffer(bytes(item["vector_bytes"]), dtype="<f4").copy()

    rated_reads = [dict(item) for item in decision.get("rated_read_inputs") or []]
    candidate_inputs = [dict(item) for item in decision.get("candidate_inputs") or []]
    read_vectors = [vector_map[("read", int(item["id"]))] for item in rated_reads]
    candidate_vectors = [
        vector_map[("candidate", int(item["id"]))] for item in candidate_inputs
    ]

    archived_outputs = list(decision.get("candidate_outputs") or [])
    input_selection = decision.get("input_selection")
    input_selection = input_selection if isinstance(input_selection, Mapping) else {}
    to_read_explanations: dict[int, str] = {}
    if schema_version >= 2:
        raw_to_read_ids = input_selection.get("to_read_candidate_ids") or ()
        to_read_ids = {
            int(cid)
            for cid in raw_to_read_ids
            if not isinstance(cid, bool)
        }
        raw_sources = input_selection.get("to_read_candidate_sources")
        sources_map = raw_sources if isinstance(raw_sources, Mapping) else {}
        gr_list = input_selection.get("goodreads_to_read_candidate_ids")
        sg_list = input_selection.get("storygraph_to_read_candidate_ids")
        gr_ids = (
            {int(cid) for cid in gr_list if not isinstance(cid, bool)}
            if isinstance(gr_list, list)
            else set()
        )
        sg_ids = (
            {int(cid) for cid in sg_list if not isinstance(cid, bool)}
            if isinstance(sg_list, list)
            else set()
        )
        has_provider_id_lists = isinstance(gr_list, list) or isinstance(sg_list, list)
        for cid in to_read_ids:
            providers = sources_map.get(str(cid))
            if providers is None:
                providers = sources_map.get(cid)
            if isinstance(providers, Iterable) and not isinstance(providers, (str, bytes)):
                to_read_explanations[cid] = format_to_read_shelf_explanation(providers)
            elif has_provider_id_lists:
                list_providers: list[str] = []
                if cid in gr_ids:
                    list_providers.append("goodreads")
                if cid in sg_ids:
                    list_providers.append("storygraph")
                to_read_explanations[cid] = format_to_read_shelf_explanation(list_providers)
            else:
                to_read_explanations[cid] = GOODREADS_TO_READ_EXPLANATION
    else:
        to_read_ids = set()
        for item in archived_outputs:
            if (
                isinstance(item, Mapping)
                and item.get("candidate_id") is not None
                and not isinstance(item.get("candidate_id"), bool)
                and isinstance(item.get("explanation"), list)
            ):
                matched_label = next(
                    (
                        label
                        for label in item["explanation"]
                        if isinstance(label, str) and label in TO_READ_SHELF_EXPLANATIONS
                    ),
                    None,
                )
                if matched_label is not None:
                    cid = int(item["candidate_id"])
                    to_read_ids.add(cid)
                    to_read_explanations[cid] = matched_label

    ranked = rank_candidates(
        rated_reads, read_vectors, candidate_inputs, candidate_vectors
    )
    replayed_outputs: list[dict[str, Any]] = []
    for candidate in ranked:
        cid = int(candidate["id"])
        base_score = float(candidate["score"])
        score = base_score
        explanation = list(candidate.get("explanation") or [])
        on_to_read = cid in to_read_ids
        if on_to_read:
            score = round(min(100.0, base_score + 10.0), 1)
            shelf_label = to_read_explanations.get(cid, GOODREADS_TO_READ_EXPLANATION)
            explanation = [
                item for item in explanation if item not in TO_READ_SHELF_EXPLANATIONS
            ]
            explanation.insert(0, shelf_label)
        replayed_outputs.append(
            {
                "candidate_id": cid,
                "base_score": base_score,
                "score": score,
                "shelf_boost": round(score - base_score, 1),
                "on_goodreads_to_read": on_to_read,
                "metadata_confidence": float(candidate["metadata_confidence"]),
                "explanation": explanation,
                **(
                    {"publication_era": candidate["publication_era"]}
                    if "publication_era" in candidate
                    else {}
                ),
            }
        )

    archived_by_id = {int(item["candidate_id"]): item for item in archived_outputs}
    replayed_by_id = {int(item["candidate_id"]): item for item in replayed_outputs}
    ids_match = [int(i["candidate_id"]) for i in replayed_outputs] == [
        int(i["candidate_id"]) for i in archived_outputs
    ]
    if set(archived_by_id) == set(replayed_by_id):
        drifts = [
            abs(float(replayed_by_id[cid]["score"]) - float(archived_by_id[cid]["score"]))
            for cid in archived_by_id
        ]
        base_drifts = [
            abs(
                float(replayed_by_id[cid]["base_score"])
                - float(archived_by_id[cid].get("base_score", archived_by_id[cid]["score"]))
            )
            for cid in archived_by_id
        ]
        max_score_drift = round(max(drifts, default=0.0), 6)
        max_base_score_drift = round(max(base_drifts, default=0.0), 6)
    else:
        max_score_drift = float("inf")
        max_base_score_drift = float("inf")

    scores_match = ids_match and max_score_drift == 0.0
    base_scores_match = ids_match and (schema_version < 2 or max_base_score_drift == 0.0)
    explanations_match = ids_match and all(
        list(replayed_by_id[cid]["explanation"])
        == list(archived_by_id[cid].get("explanation") or [])
        for cid in archived_by_id
    )
    confidence_match = ids_match and all(
        abs(
            float(replayed_by_id[cid]["metadata_confidence"])
            - float(archived_by_id[cid]["metadata_confidence"])
        )
        <= 1e-9
        for cid in archived_by_id
    )
    verification = {
        "candidate_ids_match": ids_match,
        "base_scores_match": base_scores_match,
        "scores_match": scores_match,
        "explanations_match": explanations_match,
        "metadata_confidence_match": confidence_match,
        "max_base_score_drift": max_base_score_drift if schema_version >= 2 else 0.0,
        "max_score_drift": max_score_drift,
        "matches_archived": (
            ids_match
            and base_scores_match
            and scores_match
            and explanations_match
            and confidence_match
            and max_score_drift == 0.0
        ),
    }
    return {
        "schema_version": schema_version,
        "candidate_outputs": replayed_outputs,
        "verification": verification,
    }


def verify_scoring_batch_replay(record_or_decision: Mapping[str, Any]) -> dict[str, Any]:
    """Return replay parity diagnostics for a loaded scoring-batch archive."""

    return replay_scoring_batch(record_or_decision)["verification"]
