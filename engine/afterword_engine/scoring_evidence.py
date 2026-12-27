"""Bounded immutable provenance for materialized base-score jobs."""

from __future__ import annotations

import json
import logging
import math
import os
import platform
import re
import threading
import time
from collections.abc import Iterable, Mapping
from typing import Any

import numpy as np

from . import decision_evidence as _decision_evidence
from . import evidence_archive as _evidence_archive
from . import scoring_archive
from .database import (
    JobClaimError,
    RestoreEpochError,
    SupersededEmbeddingTargetError,
)
from .embeddings import content_hash
from .lexical import uses_short_semantic_model
from .scoring import (
    GOODREADS_TO_READ_EXPLANATION,
    TO_READ_SHELF_EXPLANATION_PROVIDERS,
    TO_READ_SHELF_EXPLANATIONS,
    TO_READ_SHELF_PROVIDER_ORDER,
    VALID_TO_READ_SHELF_PROVIDERS,
    document,
    format_to_read_shelf_explanation,
)
from .scoring_batch_lineage import (
    batch_embedding_lineage_columns,
    resolve_stored_batch_embedding_lineage,
    safe_lineage_identifier,
)
from .shelf_evidence_index import (
    batch_payload_shelf_match_rows_with_status,
    batch_shelf_providers_by_candidate,
)
from .tenancy import ProfileDeletedError


LOGGER = logging.getLogger(__name__)
V5_SCORING_POLICY_VERSION = "rank-candidates-rating-preferences-v5"
V6_SCORING_POLICY_VERSION = "rank-candidates-reader-model-v6"
V7_SCORING_POLICY_VERSION = "rank-candidates-topic-calibration-v7"
V8_SCORING_POLICY_VERSION = "rank-candidates-personal-confidence-v8"
V9_SCORING_POLICY_VERSION = "rank-candidates-short-semantic-history-v9"
V10_SCORING_POLICY_VERSION = "rank-candidates-short-local-history-v10"
SCORING_POLICY_VERSION = V10_SCORING_POLICY_VERSION
_TOPIC_POLICIES = frozenset({
    V7_SCORING_POLICY_VERSION, V8_SCORING_POLICY_VERSION,
    V9_SCORING_POLICY_VERSION, V10_SCORING_POLICY_VERSION,
})
_READER_POLICIES = _TOPIC_POLICIES | {V6_SCORING_POLICY_VERSION}
_RATING_PREFERENCE_POLICIES = _READER_POLICIES | {V5_SCORING_POLICY_VERSION}
_LEGACY_AUTHOR_KEY_SCORING_POLICY_VERSIONS = frozenset(
    {
        "",
        "rank-candidates-source-confidence-era-gated-v1",
        "rank-candidates-source-confidence-era-gated-v2",
    }
)
_LEGACY_SCORING_POLICY_VERSIONS = frozenset(
    {
        *_LEGACY_AUTHOR_KEY_SCORING_POLICY_VERSIONS,
        "rank-candidates-source-confidence-era-gated-v3",
    }
)
SCORING_BATCH_SCHEMA_VERSION = 2
SUPPORTED_SCORING_BATCH_SCHEMA_VERSIONS = _evidence_archive.SUPPORTED_ARCHIVE_SCHEMA_VERSIONS
MAX_SCORING_READS = 10_000
MAX_SCORING_CANDIDATES = 5_000
MAX_SCORING_VECTORS = 15_000
MAX_SCORING_VECTOR_DIMENSIONS = _evidence_archive.MAX_VECTOR_DIMENSIONS
MAX_SCORING_VECTOR_BYTES = 64 * 1024 * 1024
MAX_SCORING_JSON_BYTES = 16 * 1024 * 1024

_RawJsonState = _evidence_archive.RawJsonState
_TrackedDict = _evidence_archive.TrackedDict
_TrackedList = _evidence_archive.TrackedList
_wrap_tracked = _evidence_archive.wrap_tracked
_canonical_json = _evidence_archive.canonical_json
_json_value = _evidence_archive.json_value
_identity_hash = _evidence_archive.identity_hash
_safe_identifier = _evidence_archive.safe_identifier
_utc_now = _evidence_archive.utc_now
_EvidenceLimitError = _evidence_archive.EvidenceLimitError
_WORKER_YIELD_SECONDS = _evidence_archive.WORKER_YIELD_SECONDS
_worker_yield = _evidence_archive.worker_yield

_HEX64_RE = re.compile(r"[0-9a-f]{64}")

READ_FIELDS = (
    "id", "title", "author", "additional_authors", "rating", "read_at", "isbn",
    "openlibrary_work_id", "genres", "description", "first_publication_year", "publication_work_id",
    "exclude_from_recommendations", "catalog_subjects",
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
    "quality_openlibrary_work_id", "quality_provider", "quality_provider_id",
    "quality_isbn13", "quality_isbn10", "quality_isbn_verified", "quality_audit_version",
    "flags_json", "score_batch_id", "first_publication_year", "publication_work_id",
    "llm_predicted_rating", "llm_save_chance", "llm_rating_adjustment",
    "llm_save_adjustment", "llm_adjustment", "book_reference", "catalog_rating",
    "prediction_policy", "reader_interest",
)


class _LimitError(ValueError):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _canonical_evidence_json(evidence: Mapping[str, Any]) -> bytes:
    """Encode large evidence dicts in worker-thread slices with exact canonical_json byte parity."""
    dump = _evidence_archive.canonical_json
    encoded_pairs: list[bytes] = []
    for key_idx, key in enumerate(sorted(evidence)):
        if key_idx:
            _worker_yield()
        encoded_key = dump(key)
        value = evidence[key]
        if isinstance(value, list) and len(value) > 24:
            chunks: list[bytes] = []
            for start in range(0, len(value), 24):
                if start:
                    _worker_yield()
                chunks.append(dump(value[start : start + 24])[1:-1])
            _worker_yield()
            encoded_val = b"[" + b",".join(chunks) + b"]"
        else:
            encoded_val = dump(value)
        encoded_pairs.append(encoded_key + b":" + encoded_val)
    _worker_yield()
    return b"{" + b",".join(encoded_pairs) + b"}"


def compress_scoring_batch_evidence(evidence: dict[str, Any]) -> dict[str, Any]:
    """Pre-compress raw JSON and compute its digest off the event loop before write locks."""
    if evidence.get("capture_status") != "complete":
        return evidence
    raw_json = evidence.get("_raw_json")
    if not isinstance(raw_json, bytes):
        return evidence
    packed, payload_sha256 = _evidence_archive.pack_zlib_payload(raw_json)
    dict.__setitem__(evidence, "_packed_json", packed)
    dict.__setitem__(evidence, "_payload_sha256", payload_sha256)
    dict.__setitem__(evidence, "_packed_source_raw_json", raw_json)
    return evidence


def _same_pass(previous: dict[str, Any], current: dict[str, Any]) -> bool:
    """Equal apart from the capture time and what the scorer itself wrote back.

    Candidate inputs carry the row as the previous pass left it. Ignore only the
    scorer's own changes there: its batch pointer, the score it stored, and its
    new -> recommended promotion. Any other difference, including a status a
    user changed, keeps the passes distinct.
    """

    previous.pop("captured_at", None)
    current.pop("captured_at", None)
    before = previous.pop("candidate_inputs", None) or []
    after = current.pop("candidate_inputs", None) or []
    if previous != current or len(before) != len(after):
        return False
    written = {
        item.get("candidate_id"): item.get("score")
        for item in previous.get("candidate_outputs") or []
    }
    for old, new in zip(before, after):
        old, new = dict(old), dict(new)
        old.pop("score_batch_id", None)
        new.pop("score_batch_id", None)
        old_score, new_score = old.pop("score", None), new.pop("score", None)
        if new_score != old_score and new_score != written.get(new.get("id")):
            return False
        old_status, new_status = old.pop("status", None), new.pop("status", None)
        if new_status != old_status and (old_status, new_status) != ("new", "recommended"):
            return False
        if old != new:
            return False
    return True


def find_identical_scoring_batch(connection, evidence: Mapping[str, Any]) -> str | None:
    """Return the latest batch id when it already records exactly this pass."""

    raw_json = evidence.get("_raw_json")
    if evidence.get("capture_status") != "complete" or not isinstance(raw_json, bytes):
        return None
    latest = connection.execute(
        "SELECT id,schema_version,capture_status,payload_encoding,payload,payload_sha256,payload_bytes "
        "FROM scoring_batches ORDER BY captured_at DESC,rowid DESC LIMIT 1"
    ).fetchone()
    if latest is None or latest["capture_status"] != "complete":
        return None
    try:
        _, previous = _evidence_archive.unpack_verified_zlib_json(
            latest,
            supported_schemas=SUPPORTED_SCORING_BATCH_SCHEMA_VERSIONS,
            artifact_label="scoring batch",
        )
        if not _same_pass(previous, json.loads(raw_json)):
            return None
    except Exception:
        return None
    return str(latest["id"])


def index_reused_scoring_batch(
    connection,
    batch_id: str,
    evidence: Mapping[str, Any],
    candidate_match_keys: Mapping[int, Any] | None,
) -> None:
    """Add any shelf match keys this pass knows that the reused batch lacks."""

    match_rows, _ = batch_payload_shelf_match_rows_with_status(
        batch_id, evidence, candidate_match_keys=candidate_match_keys
    )
    if match_rows:
        connection.executemany(
            "INSERT OR IGNORE INTO scoring_batch_shelf_matches("
            "key_kind,match_key,shelf_provider,batch_id,candidate_id) VALUES(?,?,?,?,?)",
            match_rows,
        )


def _is_hex64(value: Any) -> bool:
    return isinstance(value, str) and len(value) == 64 and bool(_HEX64_RE.fullmatch(value))


def _compute_vector_digests(
    backend: str,
    model: str,
    dimensions: int,
    raw: bytes,
    *,
    encoding: str = "float32-le",
) -> tuple[str, str]:
    return _evidence_archive.compute_vector_digests(
        backend=backend,
        model=model,
        dimensions=dimensions,
        raw=raw,
        encoding=encoding,
    )


_archive_used_bytes = _evidence_archive.archive_used_bytes


def _snapshot(
    item: Mapping[str, Any],
    fields: Iterable[str],
    *,
    state: Any = None,
) -> dict[str, Any]:
    return _evidence_archive.snapshot_record(
        item,
        fields,
        error_cls=_LimitError,
        invalid_reason="invalid_input_row",
        state=state,
    )


class _IncompleteBatchEvidence(dict[str, Any]):
    __slots__ = ("_embedding_backend", "_embedding_model")

    def __init__(
        self,
        data: Mapping[str, Any],
        *,
        embedding_backend: str = "",
        embedding_model: str = "",
    ) -> None:
        super().__init__(data)
        self._embedding_backend = embedding_backend
        self._embedding_model = embedding_model


def _vector_values(vector: Any) -> tuple[bytes, int]:
    return _evidence_archive.encode_float32_vector(
        vector,
        max_dimensions=MAX_SCORING_VECTOR_DIMENSIONS,
        error_cls=_LimitError,
    )


_vector_cache_rows = _evidence_archive.query_embedding_cache_rows


def _incomplete(
    reason: str,
    *,
    captured_at: str,
    read_count: int = 0,
    candidate_count: int = 0,
    vector_count: int = 0,
    embedding_backend: str = "",
    embedding_model: str = "",
) -> dict[str, Any]:
    return _IncompleteBatchEvidence(
        {
            "schema_version": SCORING_BATCH_SCHEMA_VERSION,
            "capture_status": "incomplete",
            "reason": reason,
            "captured_at": captured_at,
            "read_count": max(0, int(read_count)),
            "candidate_count": max(0, int(candidate_count)),
            "vector_count": max(0, int(vector_count)),
        },
        embedding_backend=(
            safe_lineage_identifier(embedding_backend, fallback="") if embedding_backend else ""
        ),
        embedding_model=(
            safe_lineage_identifier(embedding_model, fallback="") if embedding_model else ""
        ),
    )


def _replay_has_short_semantic_vectors(
    decision: Mapping[str, Any], policy: Mapping[str, Any],
) -> bool:
    if not uses_short_semantic_model(policy.get("embedding_backend"), policy.get("embedding_model")):
        return False
    vector_sources = decision.get("_vector_artifacts") or decision.get("vectors") or ()
    counts = {"read": 0, "candidate": 0}
    for item in vector_sources:
        if not isinstance(item, Mapping):
            continue
        entity_type = item.get("entity_type")
        if entity_type not in counts:
            continue
        if not uses_short_semantic_model(item.get("backend"), item.get("model")):
            return False
        counts[entity_type] += 1
    return all(counts.values())


def _replay_has_full_local_reference_stack(policy: Mapping[str, Any]) -> bool:
    availability = policy.get("reference_availability")
    if not isinstance(availability, Mapping) or availability.get("enabled") is not True:
        return False
    return all(
        _is_hex64(availability.get(key))
        for key in (
            "book_reference_sha256", "reader_model_sha256", "open_catalog_sha256",
            "library_subjects_sha256",
        )
    )


def _batch_embedding_columns(evidence: Mapping[str, Any]) -> tuple[str, str]:
    return batch_embedding_lineage_columns(evidence)


def _infer_to_read_providers_from_explanation(explanation: Any) -> list[str]:
    if isinstance(explanation, list):
        for entry in explanation:
            if isinstance(entry, str) and entry in TO_READ_SHELF_EXPLANATION_PROVIDERS:
                return list(TO_READ_SHELF_EXPLANATION_PROVIDERS[entry])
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
    exact_word_similarity: bool = False,
    semantic_interests: bool = False,
    to_read_candidate_ids: Iterable[int] | None = None,
    read_document_hashes: Mapping[int, str] | None = None,
    candidate_document_hashes: Mapping[int, str] | None = None,
    read_embedding_rows: Mapping[int, tuple[str, int]] | None = None,
    candidate_embedding_rows: Mapping[int, tuple[str, int]] | None = None,
    queried_read_ids: set[int] | frozenset[int] | None = None,
    queried_candidate_ids: set[int] | frozenset[int] | None = None,
    to_read_candidate_sources: Mapping[Any, Iterable[str]] | None = None,
    reference_availability: Mapping[str, str | bool | None] | None = None,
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
    configured_backend = _safe_identifier(backend)
    configured_model = _safe_identifier(model)
    backend_matches = configured_backend == backend and configured_model == model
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

        in_worker = threading.current_thread() is not threading.main_thread()
        if in_worker:
            time.sleep(_WORKER_YIELD_SECONDS)
        raw_state = _RawJsonState()
        read_snapshots_list: list[dict[str, Any]] = []
        read_identity_list: list[dict[str, Any]] = []
        for idx, item in enumerate(all_reads):
            if in_worker and idx and idx % 64 == 0:
                time.sleep(_WORKER_YIELD_SECONDS)
            snap = _snapshot(item, READ_FIELDS, state=raw_state)
            read_snapshots_list.append(snap)
            id_pairs: list[tuple[str, Any]] = []
            for field in IDENTITY_READ_FIELDS:
                if field not in item:
                    continue
                if field in snap and (
                    snap[field] is None or isinstance(snap[field], (str, int, float, bool))
                ):
                    id_pairs.append((field, snap[field]))
                else:
                    id_pairs.append((field, _json_value(item[field], state=raw_state)))
            read_identity_list.append(_TrackedDict(id_pairs, state=raw_state))
        read_snapshots = _TrackedList(read_snapshots_list, state=raw_state)
        read_identity = _TrackedList(read_identity_list, state=raw_state)
        rated_read_ids = [int(item["id"]) for item in reads]
        rated_read_snapshots_list: list[dict[str, Any]] = []
        for idx, item in enumerate(reads):
            if in_worker and idx and idx % 64 == 0:
                time.sleep(_WORKER_YIELD_SECONDS)
            rated_read_snapshots_list.append(
                _snapshot(item, READ_FIELDS, state=raw_state)
            )
        rated_read_snapshots = _TrackedList(rated_read_snapshots_list, state=raw_state)
        from .book_reference import REFERENCE_SHA256
        from .open_catalog import CATALOG_SHA256, SUBJECTS_SHA256
        from .reader_model import MODEL_SHA256
        has_reference = False
        has_calibration = False
        has_catalog = False
        has_library = False
        candidate_snapshots_list: list[dict[str, Any]] = []
        for idx, item in enumerate(candidate_items):
            if in_worker and idx and idx % 64 == 0:
                time.sleep(_WORKER_YIELD_SECONDS)
            output = output_by_id[int(item["id"])]
            signal = output.get("book_reference")
            interest = output.get("reader_interest")
            if signal is not None or interest is not None or "book_reference" in item or "reader_interest" in item:
                item = dict(item)
                for key in ("book_reference", "reader_interest"):
                    item.pop(key, None)
                    if output.get(key) is not None:
                        item[key] = output[key]
            if isinstance(signal, Mapping):
                has_reference = True
                has_calibration |= "v5_points" in signal
            if isinstance(interest, Mapping):
                has_catalog |= interest.get("catalog") is True
                has_library |= interest.get("library") is True
            candidate_snapshots_list.append(
                _snapshot(item, CANDIDATE_FIELDS, state=raw_state)
            )
        candidate_snapshots = _TrackedList(candidate_snapshots_list, state=raw_state)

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
        matched_to_read_ids = _TrackedList(sorted(matched_to_read_set), state=raw_state)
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
                raw_list = list(raw_providers)
                provider_set = {
                    str(provider)
                    for provider in raw_list
                    if isinstance(provider, str)
                    and provider in VALID_TO_READ_SHELF_PROVIDERS
                }
                providers = [
                    slug
                    for slug, _label in TO_READ_SHELF_PROVIDER_ORDER
                    if slug in provider_set
                ]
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

        precomputed_read_hashes = (
            read_document_hashes
            if isinstance(read_document_hashes, Mapping)
            else getattr(read_vectors, "document_hashes", None)
        )
        precomputed_candidate_hashes = (
            candidate_document_hashes
            if isinstance(candidate_document_hashes, Mapping)
            else getattr(candidate_vectors, "document_hashes", None)
        )

        outputs_list: list[_TrackedDict] = []
        candidate_descriptors = {}
        source_hashes: dict[tuple[str, int], str] = {}
        for out_idx, candidate_id in enumerate(candidate_ids):
            if in_worker and out_idx and out_idx % 64 == 0:
                time.sleep(_WORKER_YIELD_SECONDS)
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
            precomputed_cand_hash = (
                precomputed_candidate_hashes.get(candidate_id)
                if isinstance(precomputed_candidate_hashes, Mapping)
                else None
            )
            if _is_hex64(precomputed_cand_hash):
                input_text_hash = precomputed_cand_hash
            else:
                input_text_hash = content_hash(document(dict(candidate_input)))
            source_hashes[("candidate", candidate_id)] = input_text_hash
            identity_hash = _identity_hash(candidate_input.get("title"), candidate_input.get("author"))
            candidate_descriptors[candidate_id] = {
                "score": score,
                "identity_hash": identity_hash,
                "input_content_hash": input_text_hash,
            }
            output_pairs: list[tuple[str, Any]] = [
                ("candidate_id", candidate_id),
                ("base_score", base_score),
                ("score", score),
                ("shelf_boost", shelf_boost),
                ("on_goodreads_to_read", candidate_id in matched_to_read_set),
                ("metadata_confidence", metadata_confidence),
                ("explanation", _json_value(output.get("explanation") or [], state=raw_state)),
            ]
            if "publication_era" in output:
                output_pairs.append(
                    ("publication_era", _json_value(output["publication_era"], state=raw_state))
                )
            outputs_list.append(_TrackedDict(output_pairs, state=raw_state))
        outputs = _TrackedList(outputs_list, state=raw_state)

        for read_idx, read in enumerate(reads):
            if in_worker and read_idx and read_idx % 128 == 0:
                time.sleep(_WORKER_YIELD_SECONDS)
            read_id = int(read["id"])
            read_key = ("read", read_id)
            if read_key in source_hashes:
                continue
            precomputed_r_hash = (
                precomputed_read_hashes.get(read_id)
                if isinstance(precomputed_read_hashes, Mapping)
                else None
            )
            if _is_hex64(precomputed_r_hash):
                source_hashes[read_key] = precomputed_r_hash
            else:
                source_hashes[read_key] = content_hash(document(dict(read)))

        resolved_read_rows: Mapping[int, tuple[str, int]] | None = None
        resolved_queried_reads: set[int] | frozenset[int] | None = None
        if backend_matches:
            if isinstance(read_embedding_rows, Mapping):
                resolved_read_rows = read_embedding_rows
                if isinstance(queried_read_ids, (set, frozenset)):
                    resolved_queried_reads = queried_read_ids
            elif (
                getattr(read_vectors, "embedding_backend", None) == configured_backend
                and getattr(read_vectors, "embedding_model", None) == configured_model
                and isinstance(getattr(read_vectors, "embedding_rows", None), Mapping)
            ):
                resolved_read_rows = getattr(read_vectors, "embedding_rows")
                raw_q_reads = getattr(read_vectors, "queried_ids", None)
                if isinstance(raw_q_reads, (set, frozenset)):
                    resolved_queried_reads = raw_q_reads

        resolved_cand_rows: Mapping[int, tuple[str, int]] | None = None
        resolved_queried_cands: set[int] | frozenset[int] | None = None
        if backend_matches:
            if isinstance(candidate_embedding_rows, Mapping):
                resolved_cand_rows = candidate_embedding_rows
                if isinstance(queried_candidate_ids, (set, frozenset)):
                    resolved_queried_cands = queried_candidate_ids
            elif (
                getattr(candidate_vectors, "embedding_backend", None) == configured_backend
                and getattr(candidate_vectors, "embedding_model", None) == configured_model
                and isinstance(getattr(candidate_vectors, "embedding_rows", None), Mapping)
            ):
                resolved_cand_rows = getattr(candidate_vectors, "embedding_rows")
                raw_q_cands = getattr(candidate_vectors, "queried_ids", None)
                if isinstance(raw_q_cands, (set, frozenset)):
                    resolved_queried_cands = raw_q_cands

        vector_rows: dict[tuple[str, int], tuple[str, int]] = {}
        missing_entities: list[tuple[str, int]] = []
        if resolved_read_rows is not None:
            for read_id in rated_read_ids:
                if read_id in resolved_read_rows:
                    stored_h, stored_d = resolved_read_rows[read_id]
                    vector_rows[("read", read_id)] = (
                        str(stored_h or ""),
                        0 if isinstance(stored_d, bool) else int(stored_d or 0),
                    )
                elif resolved_queried_reads is None or read_id not in resolved_queried_reads:
                    missing_entities.append(("read", read_id))
        else:
            missing_entities.extend(("read", read_id) for read_id in rated_read_ids)

        if resolved_cand_rows is not None:
            for candidate_id in candidate_ids:
                if candidate_id in resolved_cand_rows:
                    stored_h, stored_d = resolved_cand_rows[candidate_id]
                    vector_rows[("candidate", candidate_id)] = (
                        str(stored_h or ""),
                        0 if isinstance(stored_d, bool) else int(stored_d or 0),
                    )
                elif (
                    resolved_queried_cands is None
                    or candidate_id not in resolved_queried_cands
                ):
                    missing_entities.append(("candidate", candidate_id))
        else:
            missing_entities.extend(("candidate", candidate_id) for candidate_id in candidate_ids)

        if missing_entities:
            if connection is None:
                from .database import connect, verify_connection_restore_fence

                with connect() as owned:
                    verify_connection_restore_fence(owned)
                    vector_rows.update(
                        _vector_cache_rows(
                            owned,
                            backend=configured_backend,
                            model=configured_model,
                            entities=missing_entities,
                        )
                    )
            else:
                vector_rows.update(
                    _vector_cache_rows(
                        connection,
                        backend=configured_backend,
                        model=configured_model,
                        entities=missing_entities,
                    )
                )

        vector_specs = [
            *(('read', read_id, read_vectors[position]) for position, read_id in enumerate(rated_read_ids)),
            *(("candidate", candidate_id, candidate_vectors[candidate_id]) for candidate_id in candidate_ids),
        ]
        if len(vector_specs) > MAX_SCORING_VECTORS:
            raise _LimitError("vector_count_exceeded")
        vector_artifacts_list: list[_TrackedDict] = []
        vector_manifest_list: list[_TrackedDict] = []
        vector_bytes_total = 0
        seen_vector_keys: set[tuple[str, int]] = set()
        for spec_idx, (entity_type, entity_id, vector) in enumerate(vector_specs):
            if in_worker and spec_idx and spec_idx % 64 == 0:
                time.sleep(_WORKER_YIELD_SECONDS)
            key = (entity_type, int(entity_id))
            if key in seen_vector_keys:
                raise _LimitError("duplicate_vector_identity")
            seen_vector_keys.add(key)
            raw, dimensions = _vector_values(vector)
            vector_bytes_total += len(raw)
            vector_count += 1
            if vector_bytes_total > MAX_SCORING_VECTOR_BYTES:
                raise _LimitError("vector_bytes_exceeded")
            source_hash = source_hashes[key]
            stored_hash, stored_dimensions = vector_rows.get(key, ("", 0))
            artifact_hash, vector_sha256 = _compute_vector_digests(
                configured_backend, configured_model, dimensions, raw
            )
            manifest_pairs = [
                ("entity_type", entity_type),
                ("entity_id", int(entity_id)),
                ("backend", configured_backend),
                ("model", configured_model),
                ("dimensions", dimensions),
                ("encoding", "float32-le"),
                ("source_content_hash", source_hash),
                ("stored_cache_content_hash", stored_hash),
                (
                    "source_hash_status",
                    "cache_match" if stored_hash and stored_hash == source_hash
                    else "cache_mismatch" if stored_hash
                    else "cache_row_missing",
                ),
                ("stored_cache_dimensions", stored_dimensions),
                ("artifact_hash", artifact_hash),
                ("vector_sha256", vector_sha256),
                (
                    "dimension_status",
                    "cache_match" if stored_dimensions == dimensions
                    else "cache_mismatch" if stored_dimensions
                    else "cache_row_missing",
                ),
            ]
            vector_manifest_list.append(_TrackedDict(manifest_pairs, state=raw_state))
            vector_artifacts_list.append(
                _TrackedDict([*manifest_pairs, ("vector_bytes", raw)], state=raw_state)
            )

        lineage = _decision_evidence._runtime_source_lineage()
        try:
            import sklearn
            sklearn_version = str(sklearn.__version__)
        except Exception:
            sklearn_version = "unavailable"
        deployment_build_id = _safe_identifier(os.environ.get("BOOKWARD_BUILD_ID"))
        policy_block = _wrap_tracked(
            {
                "name": "materialized_base_score",
                "version": SCORING_POLICY_VERSION,
                "exact_word_similarity": exact_word_similarity,
                "semantic_interests": semantic_interests,
                "reference_availability": dict(reference_availability) if reference_availability else None,
                "book_reference_sha256": REFERENCE_SHA256 if has_reference else None,
                "reader_model_sha256": MODEL_SHA256 if has_calibration else None,
                "open_catalog_sha256": CATALOG_SHA256 if has_catalog else None,
                "library_subjects_sha256": SUBJECTS_SHA256 if has_library else None,
                "runtime_code_id": lineage["runtime_code_id"],
                "source_hashes": lineage["source_hashes"],
                "deployment_build_id": deployment_build_id,
                "build_id_source": (
                    "environment"
                    if deployment_build_id != "unknown"
                    else "runtime_source_hash"
                ),
                "embedding_backend": configured_backend,
                "embedding_model": configured_model,
                "scoring_batch_size": int(scoring_batch_size),
                "python_version": platform.python_version(),
                "numpy_version": str(np.__version__),
                "scikit_learn_version": sklearn_version,
            },
            raw_state,
        )
        input_selection_block = _TrackedDict(
            [
                ("rated_read_ids", _TrackedList(rated_read_ids, state=raw_state)),
                (
                    "candidate_filter",
                    "active_new_or_recommended_accepted_enabled_not_in_any_read_identity_or_"
                    "current_verified_openlibrary_read_work_id",
                ),
                ("candidate_count", len(candidate_items)),
                ("to_read_candidate_ids", matched_to_read_ids),
                (
                    "to_read_candidate_sources",
                    _wrap_tracked(
                        {
                            str(cid): matched_to_read_sources[str(cid)]
                            for cid in matched_to_read_ids
                        },
                        raw_state,
                    ),
                ),
            ],
            state=raw_state,
        )
        vector_manifest = _TrackedList(vector_manifest_list, state=raw_state)
        vector_artifacts = _TrackedList(vector_artifacts_list, state=raw_state)
        candidate_descriptors_items: list[_TrackedDict] = []
        for desc_idx, candidate_id in enumerate(candidate_ids):
            if in_worker and desc_idx and desc_idx % 128 == 0:
                time.sleep(_WORKER_YIELD_SECONDS)
            candidate_descriptors_items.append(
                _TrackedDict(
                    [("candidate_id", candidate_id), *candidate_descriptors[candidate_id].items()],
                    state=raw_state,
                )
            )
        candidate_descriptor_list = _TrackedList(
            candidate_descriptors_items,
            state=raw_state,
        )
        evidence = _TrackedDict(
            [
                ("schema_version", SCORING_BATCH_SCHEMA_VERSION),
                ("capture_status", "complete"),
                ("captured_at", captured_at),
                ("policy", policy_block),
                ("input_selection", input_selection_block),
                ("read_history", read_snapshots),
                ("read_identity_projection", read_identity),
                # Preserve the exact records passed to rank_candidates separately
                # from the full-history identity exclusion projection.
                ("rated_read_inputs", rated_read_snapshots),
                ("candidate_inputs", candidate_snapshots),
                ("candidate_outputs", outputs),
                ("vectors", vector_manifest),
            ],
            state=raw_state,
        )
        if (
            _canonical_json is _evidence_archive.canonical_json
            and threading.current_thread() is not threading.main_thread()
            and (read_count + candidate_count + vector_count) > 128
        ):
            raw_json = _canonical_evidence_json(evidence)
        else:
            raw_json = _canonical_json(evidence)
        if len(raw_json) > MAX_SCORING_JSON_BYTES:
            raise _LimitError("evidence_json_bytes_exceeded")
        dict.__setitem__(evidence, "_raw_json", raw_json)
        dict.__setitem__(evidence, "_vector_artifacts", vector_artifacts)
        dict.__setitem__(evidence, "_candidate_descriptors", candidate_descriptor_list)
        dict.__setitem__(evidence, "_vector_bytes", vector_bytes_total)
        dict.__setitem__(evidence, "_raw_json_state", raw_state)
        raw_state.root = evidence
        raw_state.raw_json = raw_json
        raw_state.dirty = False
        return evidence
    except (
        RestoreEpochError,
        ProfileDeletedError,
        JobClaimError,
        SupersededEmbeddingTargetError,
    ):
        raise
    except _LimitError as exc:
        return _incomplete(
            exc.reason,
            captured_at=captured_at,
            read_count=read_count,
            candidate_count=candidate_count,
            vector_count=vector_count,
            embedding_backend=configured_backend,
            embedding_model=configured_model,
        )
    except Exception:
        LOGGER.warning("Scoring batch evidence capture failed")
        return _incomplete(
            "capture_failed",
            captured_at=captured_at,
            read_count=read_count,
            candidate_count=candidate_count,
            vector_count=vector_count,
            embedding_backend=configured_backend,
            embedding_model=configured_model,
        )


def _bounded_list(values, limit: int, reason: str) -> list[Any]:
    return _evidence_archive.bounded_materialize(
        values,
        limit=limit,
        error_cls=_LimitError,
        reason=reason,
    )


def _validate_json_value_for_persist(value: Any, *, depth: int = 0) -> Any:
    try:
        return _json_value(value, depth=depth)
    except _EvidenceLimitError as exc:
        raise _LimitError(exc.reason) from exc


def _positive_int(value: Any, reason: str) -> int:
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise _LimitError(reason)
    return int(value)


def _finite_number(value: Any, reason: str) -> float:
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise _LimitError(reason)
    result = float(value)
    if not math.isfinite(result):
        raise _LimitError(reason)
    return result


def _revalidate_projected_row(
    row: Mapping[str, Any], fields: tuple[str, ...]
) -> dict[str, Any]:
    if not isinstance(row, Mapping):
        raise _LimitError("invalid_input_row")
    if len(row) > 128:
        raise _LimitError("field_item_limit_exceeded")
    validated_all: dict[str, Any] = {}
    for key, val in row.items():
        if not isinstance(key, str) or len(key) > 128:
            raise _LimitError("invalid_json_key")
        validated_all[key] = _validate_json_value_for_persist(val, depth=1)
    return {field: validated_all[field] for field in fields if field in validated_all}


def _revalidate_scoring_snapshot(
    evidence: Mapping[str, Any],
    *,
    schema_version: int,
    captured_at: str,
    history_ids: list[int],
    rated_input_ids: list[int],
    candidate_records: list[tuple[int, float, str, str]],
    vector_records: list[tuple[str, int, str, str, int, bytes, str, str]],
) -> dict[str, Any]:
    """Re-validate and project a mutated or caller-provided scoring batch snapshot."""

    raw_read_history = evidence["read_history"]
    raw_read_identity = evidence["read_identity_projection"]
    raw_rated_reads = evidence["rated_read_inputs"]
    raw_cand_inputs = evidence["candidate_inputs"]
    raw_cand_outputs = evidence["candidate_outputs"]
    raw_vectors = evidence["vectors"]
    raw_policy = evidence["policy"]
    raw_input_selection = evidence["input_selection"]

    if len(raw_cand_inputs) > MAX_SCORING_CANDIDATES or len(raw_cand_outputs) > MAX_SCORING_CANDIDATES:
        raise _LimitError("candidate_limit_exceeded")
    if len(raw_vectors) > MAX_SCORING_VECTORS:
        raise _LimitError("vector_count_exceeded")

    validated_read_history = [
        _revalidate_projected_row(row, READ_FIELDS) for row in raw_read_history
    ]
    validated_read_identity = [
        _revalidate_projected_row(row, IDENTITY_READ_FIELDS) for row in raw_read_identity
    ]
    validated_rated_reads = [
        _revalidate_projected_row(row, READ_FIELDS) for row in raw_rated_reads
    ]
    rated_by_id = {int(row["id"]): row for row in validated_rated_reads}

    validated_cand_inputs: list[dict[str, Any]] = []
    cand_in_by_id: dict[int, dict[str, Any]] = {}
    for row in raw_cand_inputs:
        proj = _revalidate_projected_row(row, CANDIDATE_FIELDS)
        cid = _positive_int(proj.get("id"), "invalid_candidate_manifest")
        if cid in cand_in_by_id:
            raise _LimitError("invalid_candidate_manifest")
        cand_in_by_id[cid] = proj
        validated_cand_inputs.append(proj)

    validated_cand_outputs: list[dict[str, Any]] = []
    cand_out_by_id: dict[int, dict[str, Any]] = {}
    for row in raw_cand_outputs:
        if not isinstance(row, Mapping):
            raise _LimitError("invalid_candidate_output")
        validated_out = _validate_json_value_for_persist(row, depth=1)
        cid = _positive_int(validated_out.get("candidate_id"), "invalid_candidate_output")
        if cid in cand_out_by_id:
            raise _LimitError("invalid_candidate_manifest")
        _finite_number(validated_out.get("score"), "invalid_candidate_output")
        _finite_number(validated_out.get("metadata_confidence"), "invalid_candidate_output")
        if not isinstance(validated_out.get("explanation"), list):
            raise _LimitError("invalid_candidate_output")
        if schema_version >= 2:
            _finite_number(validated_out.get("base_score"), "invalid_candidate_output")
            _finite_number(validated_out.get("shelf_boost"), "invalid_candidate_output")
            if "on_goodreads_to_read" in validated_out and not isinstance(
                validated_out["on_goodreads_to_read"], bool
            ):
                raise _LimitError("invalid_candidate_output")
        cand_out_by_id[cid] = validated_out
        validated_cand_outputs.append(validated_out)

    link_by_id = {
        cid: (score, id_hash, in_hash)
        for cid, score, id_hash, in_hash in candidate_records
    }
    if (
        len(link_by_id) != len(candidate_records)
        or set(cand_in_by_id) != set(link_by_id)
        or set(cand_out_by_id) != set(link_by_id)
    ):
        raise _LimitError("invalid_candidate_manifest")
    for cid, (link_score, link_id_hash, link_in_hash) in link_by_id.items():
        cand_in = cand_in_by_id[cid]
        cand_out = cand_out_by_id[cid]
        if float(cand_out["score"]) != link_score:
            raise _LimitError("invalid_candidate_manifest")
        if _identity_hash(cand_in.get("title"), cand_in.get("author")) != link_id_hash:
            raise _LimitError("invalid_candidate_manifest")
        if content_hash(document(dict(cand_in))) != link_in_hash:
            raise _LimitError("invalid_candidate_manifest")

    artifact_by_key = {
        (etype, eid): (backend, model, dims, artifact_hash, vec_sha256)
        for etype, eid, backend, model, dims, _raw, artifact_hash, vec_sha256 in vector_records
    }
    read_vec_ids = {eid for (etype, eid) in artifact_by_key if etype == "read"}
    cand_vec_ids = {eid for (etype, eid) in artifact_by_key if etype == "candidate"}
    if (
        read_vec_ids != set(rated_input_ids)
        or cand_vec_ids != set(link_by_id)
        or len(raw_vectors) != len(artifact_by_key)
    ):
        raise _LimitError("invalid_vector_artifact")

    validated_vectors: list[dict[str, Any]] = []
    seen_manifest_keys: set[tuple[str, int]] = set()
    for manifest_item in raw_vectors:
        if not isinstance(manifest_item, Mapping) or "vector_bytes" in manifest_item:
            raise _LimitError("invalid_vector_artifact")
        validated_vec = _validate_json_value_for_persist(manifest_item, depth=1)
        m_type = str(validated_vec.get("entity_type") or "")
        m_id = _positive_int(validated_vec.get("entity_id"), "invalid_vector_artifact")
        m_key = (m_type, m_id)
        if m_key in seen_manifest_keys or m_key not in artifact_by_key:
            raise _LimitError("invalid_vector_artifact")
        seen_manifest_keys.add(m_key)
        exp_backend, exp_model, exp_dims, exp_artifact_hash, exp_vec_sha = artifact_by_key[m_key]
        if (
            validated_vec.get("backend") != exp_backend
            or validated_vec.get("model") != exp_model
            or validated_vec.get("dimensions") != exp_dims
            or validated_vec.get("encoding") != "float32-le"
        ):
            raise _LimitError("invalid_vector_artifact")
        if (
            validated_vec.get("artifact_hash") != exp_artifact_hash
            or validated_vec.get("vector_sha256") != exp_vec_sha
        ):
            raise _LimitError("invalid_vector_checksum")
        source_hash = validated_vec.get("source_content_hash")
        if not _is_hex64(source_hash):
            raise _LimitError("invalid_vector_artifact")
        if m_type == "candidate":
            if source_hash != link_by_id[m_id][2]:
                raise _LimitError("invalid_candidate_manifest")
        elif source_hash != content_hash(document(dict(rated_by_id[m_id]))):
            raise _LimitError("invalid_read_manifest")
        validated_vectors.append(validated_vec)

    validated_policy = _validate_json_value_for_persist(raw_policy, depth=1)

    if len(raw_input_selection) > 128:
        raise _LimitError("field_item_limit_exceeded")
    raw_sel_rated_ids = raw_input_selection.get("rated_read_ids")
    if not isinstance(raw_sel_rated_ids, list) or len(raw_sel_rated_ids) > MAX_SCORING_READS:
        raise _LimitError("invalid_read_manifest")
    sel_rated_ids = [_positive_int(rid, "invalid_read_manifest") for rid in raw_sel_rated_ids]
    if sel_rated_ids != rated_input_ids:
        raise _LimitError("invalid_read_manifest")
    if "candidate_count" in raw_input_selection:
        raw_cand_count = raw_input_selection["candidate_count"]
        if isinstance(raw_cand_count, np.generic):
            raw_cand_count = raw_cand_count.item()
        if (
            isinstance(raw_cand_count, bool)
            or not isinstance(raw_cand_count, int)
            or int(raw_cand_count) != len(validated_cand_inputs)
        ):
            raise _LimitError("invalid_candidate_manifest")
    validated_input_selection: dict[str, Any] = {}
    for key, val in raw_input_selection.items():
        if not isinstance(key, str) or len(key) > 128:
            raise _LimitError("invalid_json_key")
        if key == "rated_read_ids":
            validated_input_selection[key] = sel_rated_ids
        elif isinstance(val, (list, tuple)):
            if len(val) > MAX_SCORING_CANDIDATES:
                raise _LimitError("candidate_limit_exceeded")
            validated_input_selection[key] = [
                _validate_json_value_for_persist(elem, depth=2) for elem in val
            ]
        else:
            validated_input_selection[key] = _validate_json_value_for_persist(val, depth=2)

    known_top_keys = {
        "schema_version",
        "capture_status",
        "captured_at",
        "policy",
        "input_selection",
        "read_history",
        "read_identity_projection",
        "rated_read_inputs",
        "candidate_inputs",
        "candidate_outputs",
        "vectors",
    }
    payload_value: dict[str, Any] = {
        "schema_version": schema_version,
        "capture_status": "complete",
        "captured_at": captured_at,
        "policy": validated_policy,
        "input_selection": validated_input_selection,
        "read_history": validated_read_history,
        "read_identity_projection": validated_read_identity,
        "rated_read_inputs": validated_rated_reads,
        "candidate_inputs": validated_cand_inputs,
        "candidate_outputs": validated_cand_outputs,
        "vectors": validated_vectors,
    }
    for key, val in evidence.items():
        if not isinstance(key, str) or len(key) > 128:
            raise _LimitError("invalid_json_key")
        if key.startswith("_") or key in known_top_keys:
            continue
        if isinstance(val, (list, tuple)):
            if len(val) > MAX_SCORING_CANDIDATES:
                raise _LimitError("field_item_limit_exceeded")
            payload_value[key] = [
                _validate_json_value_for_persist(elem, depth=2) for elem in val
            ]
        else:
            payload_value[key] = _validate_json_value_for_persist(val, depth=1)
    return payload_value


def _insert_incomplete(connection, *, batch_id: str, evidence: Mapping[str, Any], reason: str) -> str:
    bounded_reason = str(reason)[:80]
    captured_at = str(evidence.get("captured_at") or _utc_now())[:128]
    marker_bytes = 192 + len(bounded_reason.encode("utf-8")) + len(captured_at.encode("utf-8"))
    used_bytes = _archive_used_bytes(connection)
    if used_bytes + marker_bytes > int(_decision_evidence.MAX_STORED_EVIDENCE_BYTES):
        LOGGER.warning("Scoring batch evidence marker skipped because the shared evidence budget is full")
        return "unavailable"
    read_count = (
        max(0, int(evidence.get("read_count") or 0))
        if not isinstance(evidence.get("read_count"), bool)
        and isinstance(evidence.get("read_count"), int)
        else 0
    )
    candidate_count = (
        max(0, int(evidence.get("candidate_count") or 0))
        if not isinstance(evidence.get("candidate_count"), bool)
        and isinstance(evidence.get("candidate_count"), int)
        else 0
    )
    vector_count = (
        max(0, int(evidence.get("vector_count") or 0))
        if not isinstance(evidence.get("vector_count"), bool)
        and isinstance(evidence.get("vector_count"), int)
        else 0
    )
    batch_cols = _decision_evidence._sqlite_table_columns(connection, "scoring_batches")
    has_shelf_index_col = "shelf_evidence_indexed" in batch_cols
    has_lineage_cols = (
        "embedding_backend" in batch_cols and "embedding_model" in batch_cols
    )
    cols = [
        "id",
        "schema_version",
        "capture_status",
        "reason",
        "captured_at",
        "read_count",
        "candidate_count",
        "vector_count",
    ]
    vals: list[Any] = [
        batch_id,
        SCORING_BATCH_SCHEMA_VERSION,
        "incomplete",
        bounded_reason,
        captured_at,
        read_count,
        candidate_count,
        vector_count,
    ]
    if has_shelf_index_col:
        cols.append("shelf_evidence_indexed")
        vals.append(1)
    if has_lineage_cols:
        embedding_backend, embedding_model = _batch_embedding_columns(evidence)
        cols.extend(("embedding_backend", "embedding_model"))
        vals.extend((embedding_backend, embedding_model))
    marks = ",".join("?" for _ in cols)
    connection.execute(
        f"INSERT INTO scoring_batches({','.join(cols)}) VALUES({marks})",
        tuple(vals),
    )
    return "incomplete"


def persist_scoring_batch(
    connection,
    *,
    batch_id: str,
    evidence: Mapping[str, Any],
    candidate_match_keys: Mapping[int, Any] | None = None,
) -> str:
    """Persist a complete batch or an explicit small incomplete marker."""

    if evidence.get("capture_status") != "complete":
        return _insert_incomplete(
            connection,
            batch_id=batch_id,
            evidence=evidence,
            reason=str(evidence.get("reason") or "capture_unavailable"),
        )
    raw_schema_version = evidence.get("schema_version")
    try:
        schema_version = 0 if isinstance(raw_schema_version, bool) else int(raw_schema_version or 0)
    except (TypeError, ValueError, OverflowError):
        schema_version = 0
    if schema_version not in SUPPORTED_SCORING_BATCH_SCHEMA_VERSIONS:
        return _insert_incomplete(connection, batch_id=batch_id, evidence=evidence, reason="unsupported_schema")
    artifacts = evidence.get("_vector_artifacts")
    candidates = evidence.get("_candidate_descriptors")
    if (
        not isinstance(artifacts, list)
        or not isinstance(candidates, list)
        or not isinstance(evidence.get("read_history"), list)
        or not isinstance(evidence.get("read_identity_projection"), list)
        or not isinstance(evidence.get("rated_read_inputs"), list)
        or not isinstance(evidence.get("candidate_inputs"), list)
        or not isinstance(evidence.get("candidate_outputs"), list)
        or not isinstance(evidence.get("vectors"), list)
        or not isinstance(evidence.get("policy"), Mapping)
        or not isinstance(evidence.get("input_selection"), Mapping)
        or ("_raw_json" in evidence and not isinstance(evidence.get("_raw_json"), bytes))
    ):
        return _insert_incomplete(connection, batch_id=batch_id, evidence=evidence, reason="invalid_batch_manifest")

    raw_state = evidence.get("_raw_json_state")
    unmodified_raw_json = (
        isinstance(raw_state, _RawJsonState)
        and not raw_state.dirty
        and evidence is raw_state.root
        and isinstance(raw_state.raw_json, bytes)
        and evidence.get("_raw_json") is raw_state.raw_json
    )
    in_worker = threading.current_thread() is not threading.main_thread()
    vector_records: list[tuple[str, int, str, str, int, bytes, str, str]] = []
    try:
        if len(artifacts) > MAX_SCORING_VECTORS:
            raise _LimitError("vector_count_exceeded")
        vector_bytes_total = 0
        seen_vector_keys: set[tuple[str, int]] = set()
        for desc_idx, descriptor in enumerate(artifacts):
            if in_worker and desc_idx and desc_idx % 128 == 0:
                time.sleep(_WORKER_YIELD_SECONDS)
            if not isinstance(descriptor, Mapping):
                raise TypeError("Vector artifact must be a mapping")
            raw = descriptor.get("vector_bytes")
            raw_dims = descriptor.get("dimensions")
            dimensions = 0 if isinstance(raw_dims, bool) else int(raw_dims or 0)
            if (
                not isinstance(raw, bytes)
                or not raw
                or dimensions <= 0
                or dimensions > MAX_SCORING_VECTOR_DIMENSIONS
                or len(raw) != dimensions * 4
                or descriptor.get("encoding") != "float32-le"
            ):
                raise _LimitError("invalid_vector_artifact")
            vector_bytes_total += len(raw)
            if vector_bytes_total > MAX_SCORING_VECTOR_BYTES:
                raise _LimitError("vector_bytes_exceeded")
            backend = _safe_identifier(descriptor.get("backend"))
            model = _safe_identifier(descriptor.get("model"))
            entity_type = str(descriptor.get("entity_type") or "")
            raw_eid = descriptor.get("entity_id")
            entity_id = 0 if isinstance(raw_eid, bool) else int(raw_eid or 0)
            if entity_type not in {"read", "candidate"} or entity_id <= 0:
                raise _LimitError("invalid_vector_artifact")
            vec_key = (entity_type, entity_id)
            if vec_key in seen_vector_keys:
                raise _LimitError("duplicate_vector_identity")
            seen_vector_keys.add(vec_key)
            if (
                unmodified_raw_json
                and _is_hex64(descriptor.get("artifact_hash"))
                and _is_hex64(descriptor.get("vector_sha256"))
            ):
                artifact_hash = descriptor["artifact_hash"]
                vector_sha256 = descriptor["vector_sha256"]
            else:
                if not np.isfinite(np.frombuffer(raw, dtype="<f4")).all():
                    raise _LimitError("invalid_vector_artifact")
                artifact_hash, vector_sha256 = _compute_vector_digests(
                    backend, model, dimensions, raw
                )
                if (
                    descriptor.get("artifact_hash") != artifact_hash
                    or descriptor.get("vector_sha256") != vector_sha256
                ):
                    raise _LimitError("invalid_vector_checksum")
            vector_records.append(
                (entity_type, entity_id, backend, model, dimensions, raw, artifact_hash, vector_sha256)
            )

        if len(candidates) > MAX_SCORING_CANDIDATES:
            raise _LimitError("candidate_limit_exceeded")
        candidate_records: list[tuple[int, float, str, str]] = []
        seen_candidate_ids: set[int] = set()
        for cand_idx, item in enumerate(candidates):
            if in_worker and cand_idx and cand_idx % 128 == 0:
                time.sleep(_WORKER_YIELD_SECONDS)
            if not isinstance(item, Mapping):
                raise _LimitError("invalid_candidate_manifest")
            candidate_id = _positive_int(item.get("candidate_id"), "invalid_candidate_manifest")
            if candidate_id in seen_candidate_ids:
                raise _LimitError("invalid_candidate_manifest")
            seen_candidate_ids.add(candidate_id)
            score = _finite_number(item.get("score"), "invalid_candidate_manifest")
            identity_hash = str(item.get("identity_hash") or "")
            input_hash = str(item.get("input_content_hash") or "")
            if not _is_hex64(identity_hash) or not _is_hex64(input_hash):
                raise _LimitError("invalid_candidate_manifest")
            candidate_records.append((candidate_id, score, identity_hash, input_hash))
        reference_bytes = 96 * len(vector_records) + sum(
            96 + len(identity_hash) + len(input_hash)
            for _, _, identity_hash, input_hash in candidate_records
        )

        raw_read_history = evidence["read_history"]
        raw_read_identity = evidence["read_identity_projection"]
        raw_rated_reads = evidence["rated_read_inputs"]
        if (
            len(raw_read_history) > MAX_SCORING_READS
            or len(raw_read_identity) > MAX_SCORING_READS
            or len(raw_rated_reads) > MAX_SCORING_READS
        ):
            raise _LimitError("read_limit_exceeded")
        for read_seq in (raw_read_history, raw_read_identity, raw_rated_reads):
            if any(not isinstance(row, Mapping) for row in read_seq):
                raise _LimitError("invalid_input_row")
        history_ids = [
            _positive_int(item.get("id"), "invalid_read_manifest")
            for item in raw_read_history
        ]
        identity_ids = [
            _positive_int(item.get("id"), "invalid_read_manifest")
            for item in raw_read_identity
        ]
        rated_input_ids = [
            _positive_int(item.get("id"), "invalid_read_manifest")
            for item in raw_rated_reads
        ]
        read_ids = sorted(set(history_ids) | set(rated_input_ids))
        history_count = len(history_ids)
        raw_read_count = evidence.get("read_count", history_count)
        if isinstance(raw_read_count, np.generic):
            raw_read_count = raw_read_count.item()
        if (
            isinstance(raw_read_count, bool)
            or not isinstance(raw_read_count, int)
            or history_count != int(raw_read_count)
            or identity_ids != history_ids
            or len(set(history_ids)) != len(history_ids)
            or len(set(rated_input_ids)) != len(rated_input_ids)
        ):
            raise _LimitError("invalid_read_manifest")
        read_reference_bytes = 64 * len(read_ids)

        raw_captured_at = evidence.get("captured_at")
        if raw_captured_at is None or raw_captured_at == "":
            captured_at = _utc_now()
        elif isinstance(raw_captured_at, str) and len(raw_captured_at) <= 128:
            captured_at = raw_captured_at
        else:
            raise _LimitError("invalid_batch_manifest")
        header_bytes = 192 + len(captured_at.encode("utf-8"))

        if unmodified_raw_json and isinstance(raw_state.raw_json, bytes):
            raw_json = raw_state.raw_json
            index_source: Mapping[str, Any] = evidence
        else:
            payload_value = _revalidate_scoring_snapshot(
                evidence,
                schema_version=schema_version,
                captured_at=captured_at,
                history_ids=history_ids,
                rated_input_ids=rated_input_ids,
                candidate_records=candidate_records,
                vector_records=vector_records,
            )
            raw_json = _canonical_json(payload_value)
            index_source = payload_value
        if len(raw_json) > MAX_SCORING_JSON_BYTES:
            raise _LimitError("storage_quota_exceeded")
        prepacked = evidence.get("_packed_json")
        precomputed_sha = evidence.get("_payload_sha256")
        if (
            unmodified_raw_json
            and isinstance(prepacked, bytes)
            and _is_hex64(precomputed_sha)
            and evidence.get("_packed_source_raw_json") is raw_json
        ):
            packed = prepacked
            payload_sha256 = precomputed_sha
        else:
            packed, payload_sha256 = _evidence_archive.pack_zlib_payload(raw_json)
        if len(packed) > MAX_SCORING_JSON_BYTES:
            raise _LimitError("storage_quota_exceeded")
        unique_vector_bytes: dict[str, int] = {}
        for _etype, _eid, _backend, _model, _dims, raw, artifact_hash, _vec_sha in vector_records:
            unique_vector_bytes.setdefault(artifact_hash, len(raw))
        _evidence_archive.enforce_archive_quota(
            connection,
            unique_vector_bytes=unique_vector_bytes,
            non_vector_bytes=header_bytes + len(packed) + reference_bytes + read_reference_bytes,
            max_bytes=int(_decision_evidence.MAX_STORED_EVIDENCE_BYTES),
            rotate_fn=_decision_evidence.rotate_recommendation_evidence_if_needed,
            error_cls=_LimitError,
        )
        batch_cols = _decision_evidence._sqlite_table_columns(connection, "scoring_batches")
        has_batch_index_col = "shelf_evidence_indexed" in batch_cols
        has_lineage_cols = (
            "embedding_backend" in batch_cols and "embedding_model" in batch_cols
        )
        has_batch_match_table = (
            has_batch_index_col
            and _decision_evidence._sqlite_table_exists(
                connection, "scoring_batch_shelf_matches"
            )
        )
        batch_match_rows, batch_shelf_indexed = (
            batch_payload_shelf_match_rows_with_status(
                batch_id,
                index_source,
                candidate_match_keys=candidate_match_keys if unmodified_raw_json else None,
            )
            if has_batch_match_table
            else ([], False)
        )
    except (
        RestoreEpochError,
        ProfileDeletedError,
        JobClaimError,
        SupersededEmbeddingTargetError,
    ):
        raise
    except _LimitError as exc:
        return _insert_incomplete(connection, batch_id=batch_id, evidence=evidence, reason=exc.reason)
    except Exception:
        LOGGER.warning("Scoring batch evidence validation failed")
        return _insert_incomplete(connection, batch_id=batch_id, evidence=evidence, reason="validation_failed")

    insert_cols = [
        "id",
        "schema_version",
        "capture_status",
        "reason",
        "captured_at",
        "payload_encoding",
        "payload",
        "payload_sha256",
        "payload_bytes",
        "read_count",
        "candidate_count",
        "vector_count",
    ]
    insert_vals: list[Any] = [
        batch_id,
        schema_version,
        "complete",
        "",
        captured_at,
        "zlib-json",
        packed,
        payload_sha256,
        len(raw_json),
        history_count,
        len(candidate_records),
        len(vector_records),
    ]
    if has_batch_index_col:
        insert_cols.append("shelf_evidence_indexed")
        insert_vals.append(1 if (has_batch_match_table and batch_shelf_indexed) else 0)
    if has_lineage_cols:
        embedding_backend, embedding_model = _batch_embedding_columns(evidence)
        insert_cols.extend(("embedding_backend", "embedding_model"))
        insert_vals.extend((embedding_backend, embedding_model))
    insert_marks = ",".join("?" for _ in insert_cols)
    connection.execute(
        f"INSERT INTO scoring_batches({','.join(insert_cols)}) VALUES({insert_marks})",
        tuple(insert_vals),
    )
    if batch_match_rows:
        connection.executemany(
            "INSERT OR IGNORE INTO scoring_batch_shelf_matches("
            "key_kind,match_key,shelf_provider,batch_id,candidate_id) VALUES(?,?,?,?,?)",
            batch_match_rows,
        )
    _evidence_archive.persist_vector_artifacts(
        connection,
        owner_id=batch_id,
        vector_records=[
            (
                {
                    "entity_type": entity_type,
                    "entity_id": entity_id,
                    "backend": backend,
                    "model": model,
                    "dimensions": dimensions,
                },
                raw,
                artifact_hash,
            )
            for entity_type, entity_id, backend, model, dimensions, raw, artifact_hash, _vec_sha
            in vector_records
        ],
        link_table="scoring_batch_vectors",
        owner_column="batch_id",
        collision_label="Scoring",
    )
    if candidate_records:
        connection.executemany(
            "INSERT INTO scoring_batch_candidates(batch_id,candidate_id,score,identity_hash,input_content_hash) "
            "VALUES(?,?,?,?,?)",
            [
                (batch_id, candidate_id, score, identity_hash, input_hash)
                for candidate_id, score, identity_hash, input_hash in candidate_records
            ],
        )
    if read_ids:
        connection.executemany(
            "INSERT INTO scoring_batch_reads(batch_id,read_id) VALUES(?,?)",
            [(batch_id, read_id) for read_id in read_ids],
        )
    return "complete"


def load_scoring_batch(connection, batch_id: str) -> dict[str, Any] | None:
    """Load and verify a scoring replay artifact and all referenced vectors."""

    batch_cols = _decision_evidence._sqlite_table_columns(connection, "scoring_batches")
    lineage_select = (
        "embedding_backend,embedding_model "
        if "embedding_backend" in batch_cols and "embedding_model" in batch_cols
        else "'' AS embedding_backend,'' AS embedding_model "
    )
    row = connection.execute(
        "SELECT schema_version,capture_status,reason,captured_at,payload_encoding,payload,"
        "payload_sha256,payload_bytes,read_count,candidate_count,vector_count,"
        f"{lineage_select}"
        "FROM scoring_batches WHERE id=?",
        (batch_id,),
    ).fetchone()
    archived_links = None
    if row is None:
        archived = scoring_archive.load_archived_batch(connection, batch_id)
        if archived is None:
            return None
        row, archived_links = archived
    stored_backend = safe_lineage_identifier(row["embedding_backend"], fallback="") if row["embedding_backend"] else ""
    stored_model = safe_lineage_identifier(row["embedding_model"], fallback="") if row["embedding_model"] else ""
    result = {
        "schema_version": int(row["schema_version"]),
        "capture_status": str(row["capture_status"]),
        "reason": str(row["reason"] or ""),
        "captured_at": str(row["captured_at"]),
        "embedding_backend": stored_backend,
        "embedding_model": stored_model,
    }
    if row["capture_status"] != "complete":
        return result
    schema_version, payload = _evidence_archive.unpack_verified_zlib_json(
        row,
        supported_schemas=SUPPORTED_SCORING_BATCH_SCHEMA_VERSIONS,
        artifact_label="scoring batch",
    )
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
        to_read_id_lookup = set(to_read_ids)
        raw_to_read_sources = (
            input_selection.get("to_read_candidate_sources")
            if isinstance(input_selection, dict)
            else None
        )
        if raw_to_read_sources is not None:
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
        for optional_key in ("goodreads_to_read_candidate_ids", "storygraph_to_read_candidate_ids"):
            if isinstance(input_selection, dict) and optional_key in input_selection:
                opt_ids = input_selection[optional_key]
                if (
                    not isinstance(opt_ids, list)
                    or len(opt_ids) > MAX_SCORING_CANDIDATES
                    or any(isinstance(cid, bool) or not isinstance(cid, int) for cid in opt_ids)
                    or len(set(opt_ids)) != len(opt_ids)
                    or not set(opt_ids).issubset(to_read_id_lookup)
                ):
                    raise ValueError("Scoring batch Goodreads shelf match manifest is invalid")
    if not result["embedding_backend"] or not result["embedding_model"]:
        resolved_backend, resolved_model = resolve_stored_batch_embedding_lineage(row)
        result["embedding_backend"] = result["embedding_backend"] or resolved_backend
        result["embedding_model"] = result["embedding_model"] or resolved_model
    vectors = _evidence_archive.load_verified_vectors(
        connection,
        owner_id=batch_id,
        descriptors=payload.get("vectors", []),
        expected_count=int(row["vector_count"]),
        link_table="scoring_batch_vectors",
        owner_column="batch_id",
        artifact_label="scoring batch",
        links=None if archived_links is None else archived_links["vectors"],
    )
    if archived_links is None:
        candidates = [
            dict(item)
            for item in connection.execute(
                "SELECT candidate_id,score,identity_hash,input_content_hash "
                "FROM scoring_batch_candidates WHERE batch_id=? ORDER BY rowid",
                (batch_id,),
            ).fetchall()
        ]
    else:
        candidates = [
            dict(zip(("candidate_id", "score", "identity_hash", "input_content_hash"), item))
            for item in archived_links["candidates"]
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
        int(item[0])
        for item in (
            connection.execute(
                "SELECT read_id FROM scoring_batch_reads WHERE batch_id=?", (batch_id,)
            ).fetchall()
            if archived_links is None
            else archived_links["reads"]
        )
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


def replay_scoring_batch(
    record_or_decision: Mapping[str, Any], *, compare_v4: bool = False, compare_v5: bool = False,
    compare_v6: bool = False,
    compare_v7: bool = False,
    compare_v8: bool = False,
    compare_v9: bool = False,
) -> dict[str, Any]:
    """Reproduce a scoring batch and optionally compare older policies on the verified inputs."""

    from .ranking import (
        LOCAL_CONFIDENCE_MIN_RATINGS, SHORT_LOCAL_HISTORY_THROUGH, rank_candidates_with_profile,
    )
    from .read_profile import prepare_read_profile

    decision, schema_version, vector_map = _evidence_archive.unwrap_replay_decision(
        record_or_decision,
        supported_schemas=SUPPORTED_SCORING_BATCH_SCHEMA_VERSIONS,
        artifact_label="scoring batch",
        key_by_entity_type=True,
    )

    policy = decision.get("policy")
    policy_version = (
        str(policy.get("version") or "").strip()
        if isinstance(policy, Mapping)
        else ""
    )
    use_legacy_author_keys = (
        policy_version != SCORING_POLICY_VERSION
        and (
            policy_version in _LEGACY_AUTHOR_KEY_SCORING_POLICY_VERSIONS
            or policy_version.endswith(("-v1", "-v2"))
        )
    )
    use_legacy_read_identity = (
        policy_version != SCORING_POLICY_VERSION
        and (
            policy_version in _LEGACY_SCORING_POLICY_VERSIONS
            or policy_version.endswith(("-v1", "-v2", "-v3"))
        )
    )

    rated_reads = [dict(item) for item in decision.get("rated_read_inputs") or []]
    if not use_legacy_read_identity:
        identity_projection_by_id: dict[int, Mapping[str, Any]] = {}
        for proj in decision.get("read_identity_projection") or ():
            if (
                isinstance(proj, Mapping)
                and proj.get("id") is not None
                and not isinstance(proj.get("id"), bool)
            ):
                try:
                    identity_projection_by_id[int(proj["id"])] = proj
                except (TypeError, ValueError, OverflowError):
                    continue
        if identity_projection_by_id:
            for item in rated_reads:
                proj = identity_projection_by_id.get(int(item["id"]))
                if proj is not None:
                    for field in (
                        "quality_work_id",
                        "quality_provider",
                        "read_metadata_work_id",
                        "read_metadata_identity_provider",
                        "read_metadata_identity_provider_id",
                        "read_metadata_identity_hash",
                    ):
                        if field in proj and field not in item:
                            item[field] = proj[field]
    candidate_inputs = [dict(item) for item in decision.get("candidate_inputs") or []]
    read_vectors = []
    for item in rated_reads:
        read_key = ("read", int(item["id"]))
        if read_key not in vector_map:
            raise ValueError(f"Missing archived read vector for id={int(item['id'])}")
        read_vectors.append(vector_map[read_key])
    candidate_vectors = []
    for item in candidate_inputs:
        candidate_key = ("candidate", int(item["id"]))
        if candidate_key not in vector_map:
            raise ValueError(
                f"Missing archived candidate vector for id={int(item['id'])}"
            )
        candidate_vectors.append(vector_map[candidate_key])

    archived_outputs = list(decision.get("candidate_outputs") or [])
    providers_by_cid = batch_shelf_providers_by_candidate(decision)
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
        legacy_gr_ids = {
            int(cid)
            for cid in (input_selection.get("goodreads_to_read_candidate_ids") or ())
            if not isinstance(cid, bool)
        }
        legacy_sg_ids = {
            int(cid)
            for cid in (input_selection.get("storygraph_to_read_candidate_ids") or ())
            if not isinstance(cid, bool)
        }
        for cid in to_read_ids:
            providers = sources_map.get(str(cid))
            if providers is None:
                providers = sources_map.get(cid)
            if isinstance(providers, Iterable) and not isinstance(providers, (str, bytes)):
                to_read_explanations[cid] = format_to_read_shelf_explanation(providers)
            elif legacy_gr_ids or legacy_sg_ids:
                fallback_providers: list[str] = []
                if cid in legacy_gr_ids:
                    fallback_providers.append("goodreads")
                if cid in legacy_sg_ids:
                    fallback_providers.append("storygraph")
                to_read_explanations[cid] = format_to_read_shelf_explanation(
                    fallback_providers or ("goodreads",)
                )
            elif providers_by_cid.get(cid):
                to_read_explanations[cid] = format_to_read_shelf_explanation(
                    providers_by_cid[cid]
                )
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

    read_profile = prepare_read_profile(
        rated_reads,
        read_vectors,
        exact_words=(
            policy_version in _RATING_PREFERENCE_POLICIES
            and policy.get("exact_word_similarity") is True
        ),
        semantic_interests=(
            policy_version in _RATING_PREFERENCE_POLICIES and policy.get("semantic_interests") is True
        ),
        legacy_author_keys=use_legacy_author_keys,
        legacy_read_identity=use_legacy_read_identity,
    )
    replay_short_semantic = (
        policy_version in {V9_SCORING_POLICY_VERSION, V10_SCORING_POLICY_VERSION}
        and isinstance(policy, Mapping)
        and _replay_has_short_semantic_vectors(decision, policy)
    )
    replay_short_local_through = (
        SHORT_LOCAL_HISTORY_THROUGH
        if (
            policy_version == V10_SCORING_POLICY_VERSION
            and isinstance(policy, Mapping)
            and read_profile.uses_local_topics
            and _replay_has_full_local_reference_stack(policy)
        )
        else None
    )
    ranked = rank_candidates_with_profile(
        read_profile,
        candidate_inputs,
        candidate_vectors,
        rating_preferences=policy_version in _RATING_PREFERENCE_POLICIES,
        reader_interests=policy_version in _READER_POLICIES,
        calibrated_topics=policy_version in _TOPIC_POLICIES and read_profile.uses_local_topics,
        min_personal_ratings=(
            LOCAL_CONFIDENCE_MIN_RATINGS
            if policy_version in {
                V8_SCORING_POLICY_VERSION, V9_SCORING_POLICY_VERSION, V10_SCORING_POLICY_VERSION,
            }
            and read_profile.uses_local_topics else None
        ),
        short_semantic_history=replay_short_semantic,
        short_local_history_through=replay_short_local_through,
        replay_reference_signals=True,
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
    result: dict[str, Any] = {
        "schema_version": schema_version,
        "candidate_outputs": replayed_outputs,
        "verification": verification,
    }
    if compare_v4 and policy_version in _RATING_PREFERENCE_POLICIES and verification["matches_archived"]:
        # Compare only the pre-shelf base scores. Use exactly the archived
        # provider vectors, source weights and optional model predictions.
        # No current catalog, current reading history or live provider calls.
        previous = rank_candidates_with_profile(
            read_profile, candidate_inputs, candidate_vectors, rating_preferences=False,
        )
        result["v4_base_scores"] = {int(row["id"]): float(row["score"]) for row in previous}
    if compare_v7 and policy_version in {
        V8_SCORING_POLICY_VERSION, V9_SCORING_POLICY_VERSION, V10_SCORING_POLICY_VERSION,
    } and verification["matches_archived"]:
        # Recompute before clipping with v7's text confidence on every direct signal.
        previous = rank_candidates_with_profile(
            read_profile, candidate_inputs, candidate_vectors, reader_interests=True,
            calibrated_topics=read_profile.uses_local_topics, replay_reference_signals=True,
        )
        result["v7_base_scores"] = {int(row["id"]): float(row["score"]) for row in previous}
    if compare_v8 and policy_version in {V9_SCORING_POLICY_VERSION, V10_SCORING_POLICY_VERSION} and verification["matches_archived"]:
        # Recompute the frozen v8 arm with the same captured inputs and
        # confidence settings, omitting only the adopted short-history rule.
        previous = rank_candidates_with_profile(
            read_profile, candidate_inputs, candidate_vectors,
            reader_interests=True,
            calibrated_topics=read_profile.uses_local_topics,
            min_personal_ratings=(
                LOCAL_CONFIDENCE_MIN_RATINGS if read_profile.uses_local_topics else None
            ),
            replay_reference_signals=True,
        )
        result["v8_base_scores"] = {int(row["id"]): float(row["score"]) for row in previous}
    if compare_v9 and policy_version == V10_SCORING_POLICY_VERSION and verification["matches_archived"]:
        # v9 preserves the studied semantic rule, but has no local short-history extension.
        previous = rank_candidates_with_profile(
            read_profile, candidate_inputs, candidate_vectors,
            reader_interests=True,
            calibrated_topics=read_profile.uses_local_topics,
            min_personal_ratings=(
                LOCAL_CONFIDENCE_MIN_RATINGS if read_profile.uses_local_topics else None
            ),
            short_semantic_history=replay_short_semantic,
            replay_reference_signals=True,
        )
        result["v9_base_scores"] = {int(row["id"]): float(row["score"]) for row in previous}
    if compare_v6 and policy_version in _TOPIC_POLICIES and verification["matches_archived"]:
        # Omit topic calibration and confidence recovery. Keep all frozen lookups.
        previous = rank_candidates_with_profile(
            read_profile, candidate_inputs, candidate_vectors, reader_interests=True,
            replay_reference_signals=True,
        )
        result["v6_base_scores"] = {int(row["id"]): float(row["score"]) for row in previous}
    if compare_v5 and policy_version in _READER_POLICIES and verification["matches_archived"]:
        # Restore the original book estimate and omit the new context term.
        # Recompute before clipping and rounding, against the same inventory.
        previous_inputs = []
        for item in candidate_inputs:
            entry = dict(item)
            entry.pop("reader_interest", None)
            signal = entry.get("book_reference")
            if isinstance(signal, Mapping) and "v5_points" in signal:
                entry["book_reference"] = {"match": signal["match"], "points": signal["v5_points"]}
            previous_inputs.append(entry)
        previous = rank_candidates_with_profile(
            read_profile, previous_inputs, candidate_vectors, replay_reference_signals=True,
        )
        result["v5_base_scores"] = {int(row["id"]): float(row["score"]) for row in previous}
    return result


def verify_scoring_batch_replay(record_or_decision: Mapping[str, Any]) -> dict[str, Any]:
    """Return replay parity diagnostics for a loaded scoring-batch archive."""

    return replay_scoring_batch(record_or_decision)["verification"]
