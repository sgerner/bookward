"""Bounded, run-linked snapshots for reproducing served recommendation decisions.

Snapshots deliberately live outside the mutable catalog foreign-key graph.
Ordinary feed cleanup may remove a candidate while its run evidence remains
available. A caller handling an intentional privacy deletion must use the
explicit purge helper before removing the catalog row.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import re
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import numpy as np

from . import scoring_archive
from .config import settings
from .database import connect, upsert_setting
from .embeddings import content_hash
from .evidence_archive import (
    EvidenceLimitError as _EvidenceLimitError,
    MAX_FIELD_BYTES,
    MAX_VECTOR_DIMENSIONS,
    RawJsonState as _RawJsonState,
    SUPPORTED_ARCHIVE_SCHEMA_VERSIONS as SUPPORTED_EVIDENCE_SCHEMA_VERSIONS,
    TrackedDict as _TrackedDict,
    TrackedList as _TrackedList,
    archive_used_bytes as _evidence_used_bytes,
    bounded_materialize as _bounded_materialize,
    build_vector_artifacts,
    canonical_json as _canonical_json,
    enforce_archive_quota,
    identity_hash as _identity_hash,
    json_value as _json_value,
    load_verified_vectors,
    pack_zlib_payload,
    persist_vector_artifacts,
    query_embedding_cache_rows,
    read_zlib_json_mapping,
    safe_identifier as _safe_identifier,
    snapshot_record as _snapshot,
    strip_vector_manifest,
    unpack_verified_zlib_json,
    unwrap_replay_decision,
    utc_now as _utc_now,
    validate_vector_artifacts,
    wrap_tracked as _wrap_tracked,
)
from .identity import candidate_quality_identity_projection
from .ranking import (
    format_negative_rating_label,
    normalize_explanation_title,
    parse_read_explanation,
)
from .read_profile import (
    is_negative_rating,
    is_positive_rating,
    parse_valid_read_rating,
)
from .run_metadata import is_discovery_exposure_item
from .scoring import (
    TO_READ_SHELF_EXPLANATIONS,
    document,
    format_to_read_shelf_explanation,
    to_read_shelf_provider,
)
from .scoring_batch_lineage import (
    active_scoring_embedding_lineage,
    load_batch_embedding_lineage_map,
)
from .shelf_evidence_index import (
    ANY_SHELF_PROVIDER,
    archive_snapshot_identity_row,
    batch_payload_shelf_candidate_ids,
    batch_shelf_providers_by_candidate,
    candidate_has_shelf_evidence,
    encode_shelf_candidate_key,
    encode_shelf_match_key,
    exposure_shelf_match_rows_with_status,
    iter_run_shelf_evidenced_snapshots,
    providers_match_filter,
    query_exposure_shelf_matches,
    query_run_shelf_matches_table,
    query_scoring_batch_shelf_matches,
    run_pools_shelf_match_rows_with_status,
    shelf_provider_for_source,
    snapshot_candidate_id,
    snapshot_shelf_providers,
)


LOGGER = logging.getLogger(__name__)

POLICY = "rating-neighborhood"
POLICY_VERSION = "rating-kernel-recency-era-confidence-interaction-installation-slate-v6"
_LEGACY_AUTHOR_POLICY_VERSIONS = frozenset(
    {
        "",
        "v1",
        "v2",
        "rating-kernel-recency-interaction-installation-slate-v1",
        "rating-kernel-recency-era-confidence-interaction-installation-slate-v2",
    }
)
_LEGACY_DECISION_POLICY_VERSIONS = frozenset(
    {
        *_LEGACY_AUTHOR_POLICY_VERSIONS,
        "v3",
        "rating-kernel-recency-era-confidence-interaction-installation-slate-v3",
    }
)
EVIDENCE_SCHEMA_VERSION = 2

# Request-time caps keep evidence work predictable. Current recommendation
# responses contain at most 100 served rows and production pools are far below
# these limits. A cap failure records an explicit incomplete run and leaves
# serving untouched.
MAX_POOL_ITEMS = 5_000
MAX_PROFILE_ITEMS = 5_000
MAX_VECTOR_COUNT = 6_000
MAX_VECTOR_BYTES = 32 * 1024 * 1024
MAX_EVIDENCE_JSON_BYTES = 8 * 1024 * 1024
MAX_STORED_EVIDENCE_BYTES = 2 * 1024 * 1024 * 1024
EVIDENCE_HIGH_WATERMARK_RATIO = 0.80
EVIDENCE_LOW_WATERMARK_RATIO = 0.65
EVIDENCE_ROTATION_ENABLED_KEY = "evidence_rotation_enabled"
STORAGE_RETENTION_ENABLED_KEY = "storage_retention_enabled"
MAX_EXPOSURES_PER_RUN = 5_000
MAX_ARCHIVED_EVENTS_PER_RUN = 2_000
MAX_ARCHIVED_OUTCOMES_PER_RUN = 2_000

POOL_FIELDS = (
    "id", "title", "author", "additional_authors", "description", "genres", "score", "explanation",
    "status", "source_id", "source_name", "source_weight", "series_label",
    "isbn13", "isbn10", "catalog_confidence",
    "quality_score", "quality_status", "quality_work_id", "quality_openlibrary_work_id",
    "quality_provider", "quality_provider_id", "quality_isbn13", "quality_isbn10",
    "quality_isbn_verified", "quality_audit_version", "flags_json", "score_batch_id",
    "metadata_confidence", "release_date", "date_kind", "propensity",
    "first_publication_year", "publication_work_id", "publication_era",
    "fatigue_penalty",
)
STAGE_DELTA_FIELDS = (
    "id", "score", "explanation", "fatigue_penalty", "propensity",
)
_STAGE_DELTA_MUTABLE_FIELDS = (
    "score", "explanation", "fatigue_penalty", "propensity",
)
_STAGE_DELTA_KEY_SET = frozenset(STAGE_DELTA_FIELDS)
PROFILE_FIELDS = (
    "id", "candidate_id", "event_type", "value", "occurred_at", "title",
    "author", "additional_authors", "genres", "description", "release_date", "date_kind",
    "first_publication_year", "publication_work_id", "exclude_from_recommendations",
)
PROFILE_METADATA_FIELDS = (
    "rated_at", "time_precision", "read_source", "dnf_reason", "affects_taste",
)
REQUEST_FIELDS = (
    "status", "limit", "offset", "recommended_limit", "surface", "build_id",
    "engine_revision", "pipeline_version", "ranking_at", "exploration_enabled",
    "exploration_epsilon", "exploration_stable_top_k",
    "exploration_seed", "exploration_scope",
)
RANKING_DIAGNOSTIC_FIELDS = (
    "mode", "scope", "applied", "observed_books", "qualified_features",
    "semantic_evidence_books", "semantic_adjusted_candidates",
    "adjusted_candidates", "max_score_adjustment",
    "impression_fatigue", "llm_rerank",
)
FATIGUE_DIAGNOSTIC_FIELDS = (
    "applied", "adjusted_candidates", "max_penalty",
)
LLM_RERANK_DIAGNOSTIC_FIELDS = (
    "applied", "mode", "reason", "cached", "adjusted_count", "reranked_count",
    "compared_count", "swapped_count", "top_k", "max_delta", "max_score_gap",
)
SLATE_DIAGNOSTIC_FIELDS = (
    "policy_version", "scope", "applied", "reason", "slate_size", "window_size",
    "max_displacement", "max_score_sacrifice", "max_books_per_author",
    "max_books_per_series", "max_books_per_source",
    "near_duplicate_cosine", "author_repeat_swaps", "similarity_swaps",
    "series_repeat_swaps", "source_repeat_swaps",
    "reordered_items",
)


def _incomplete(reason: str) -> dict[str, Any]:
    LOGGER.warning("Recommendation decision evidence is incomplete: %s", reason)
    return {
        "schema_version": EVIDENCE_SCHEMA_VERSION,
        "capture_status": "incomplete",
        "reason": reason,
        "captured_at": _utc_now(),
    }


def _stage_delta_snapshot(
    item: Mapping[str, Any],
    base_by_id: Mapping[int, Mapping[str, Any]],
    *,
    state: _RawJsonState | None = None,
) -> dict[str, Any]:
    if not isinstance(item, Mapping):
        raise _EvidenceLimitError("invalid_record")
    cid = _candidate_id(item)
    if cid is None or cid not in base_by_id:
        return _snapshot(item, POOL_FIELDS, state=state)
    base_snap = base_by_id[cid]
    pairs: list[tuple[str, Any]] = [("id", _json_value(item["id"], state=state))]
    for key in _STAGE_DELTA_MUTABLE_FIELDS:
        if key in item:
            raw = item[key]
            if (
                key == "explanation"
                and type(raw) is list
                and isinstance(base_snap.get(key), list)
                and all(type(reason) is str for reason in raw)
                and raw == base_snap[key]
            ):
                # The same plain strings have already passed snapshot validation.
                continue
            val = _json_value(raw, state=state)
            if (
                key not in base_snap
                or type(val) is not type(base_snap[key])
                or val != base_snap[key]
            ):
                pairs.append((key, val))
        elif key in base_snap and base_snap[key] is not None:
            pairs.append((key, None))
    return _TrackedDict(pairs, state=state) if state is not None else dict(pairs)


def _resolve_stage_pool(
    base_pool: Sequence[Mapping[str, Any]],
    stage_pool: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    base_by_id: dict[int, Mapping[str, Any]] = {}
    for item in base_pool:
        if isinstance(item, Mapping):
            cid = _candidate_id(item)
            if cid is not None:
                base_by_id[cid] = item
    resolved: list[dict[str, Any]] = []
    for stage_item in stage_pool:
        if not isinstance(stage_item, Mapping):
            continue
        cid = _candidate_id(stage_item)
        base_item = base_by_id.get(cid) if cid is not None else None
        if base_item is not None and set(stage_item).issubset(_STAGE_DELTA_KEY_SET):
            merged = dict(base_item)
            if isinstance(merged.get("explanation"), list):
                merged["explanation"] = list(merged["explanation"])
            for key, value in stage_item.items():
                if key in {"fatigue_penalty", "propensity"} and value is None:
                    merged.pop(key, None)
                elif isinstance(value, list):
                    merged[key] = list(value)
                else:
                    merged[key] = value
            resolved.append(merged)
        else:
            resolved.append(dict(stage_item))
    return resolved


def _resolve_pools(pools: Mapping[str, Any]) -> dict[str, Any]:
    base_raw = pools.get("base")
    base_list = [dict(item) for item in base_raw if isinstance(item, Mapping)] if isinstance(base_raw, Sequence) else []
    personalized_raw = pools.get("personalized")
    final_raw = pools.get("final")
    return {
        **pools,
        "base": base_list,
        "personalized": (
            _resolve_stage_pool(base_list, personalized_raw)
            if isinstance(personalized_raw, Sequence)
            else []
        ),
        "final": (
            _resolve_stage_pool(base_list, final_raw)
            if isinstance(final_raw, Sequence)
            else []
        ),
    }


def _profile_snapshot(
    item: Mapping[str, Any],
    *,
    state: _RawJsonState | None = None,
) -> dict[str, Any]:
    from .event_reversals import is_undo_compensation_event

    result = _snapshot(item, PROFILE_FIELDS, state=state)
    if is_undo_compensation_event(item):
        raw_id = result.get("id")
        neg_id = (
            -abs(raw_id)
            if isinstance(raw_id, int) and not isinstance(raw_id, bool) and raw_id != 0
            else -1
        )
        dict.__setitem__(result, "id", neg_id)
    raw_meta = item.get("metadata")
    parsed_meta: Mapping[str, Any] | None = None
    if isinstance(raw_meta, Mapping):
        parsed_meta = raw_meta
    elif isinstance(raw_meta, str):
        text = raw_meta.strip()
        if text:
            if len(text.encode("utf-8")) > MAX_FIELD_BYTES:
                raise _EvidenceLimitError("field_limit_exceeded")
            try:
                decoded = json.loads(text)
            except ValueError:
                decoded = None
            if isinstance(decoded, Mapping):
                parsed_meta = decoded
    if parsed_meta is not None:
        safe_pairs = [
            (key, _json_value(parsed_meta[key], depth=1, state=state))
            for key in PROFILE_METADATA_FIELDS
            if key in parsed_meta and parsed_meta[key] is not None
        ]
        if safe_pairs:
            dict.__setitem__(
                result,
                "metadata",
                _TrackedDict(safe_pairs, state=state)
                if state is not None
                else dict(safe_pairs),
            )
    return result


def _safe_endpoint_url(value: Any) -> str:
    """Return a credential-free HTTP(S) endpoint origin without path, query, or fragment."""

    if not isinstance(value, str):
        return ""
    candidate = value.strip()
    if not candidate or len(candidate) > 512:
        return ""
    try:
        parsed = urlsplit(candidate)
        port = parsed.port
    except ValueError:
        return ""
    scheme = parsed.scheme.lower()
    hostname = parsed.hostname
    if scheme not in {"http", "https"} or not hostname:
        return ""
    host = f"[{hostname}]" if ":" in hostname else hostname.lower()
    if port is not None:
        host = f"{host}:{port}"
    sanitized = f"{scheme}://{host}"
    return sanitized if len(sanitized) <= 256 else ""


@lru_cache(maxsize=1)
def _runtime_source_lineage() -> dict[str, Any]:
    """Hash the loaded pipeline's public source files once per engine process."""

    package = Path(__file__).resolve().parent
    modules = (
        "main.py",
        "database.py",
        "config.py",
        "scoring.py",
        "ranking.py",
        "lexical.py",
        "read_profile.py",
        "rating_preferences.py",
        "reader_model.py",
        "reader_interests.py",
        "open_catalog.py",
        "book_reference.py",
        "catalog_ratings.py",
        "rating_picks.py",
        "similar_books.py",
        "quality.py",
        "llm_scoring.py",
        "llm_taste.py",
        "read_dates.py",
        "publication_era_signal.py",
        "publication_year_metadata.py",
        "interaction_personalization.py",
        "impression_fatigue.py",
        "discovery_slate.py",
        "llm_reranker.py",
        "pairwise_cache.py",
        "exploration.py",
        "embeddings.py",
        "subjects.py",
        "identity.py",
        "ingestion.py",
        "run_metadata.py",
        "learning.py",
        "evidence_archive.py",
        "decision_evidence.py",
        "scoring_evidence.py",
    )
    digests: dict[str, str] = {}
    for name in modules:
        try:
            digests[name] = hashlib.sha256((package / name).read_bytes()).hexdigest()
        except OSError:
            digests[name] = "unavailable"
    combined = "".join(f"{name}:{digests[name]}\n" for name in modules).encode()
    return {
        "source_hashes": digests,
        "runtime_code_id": "source:" + hashlib.sha256(combined).hexdigest(),
    }


def _safe_context(context: Mapping[str, Any] | None) -> dict[str, Any]:
    if not isinstance(context, Mapping):
        return {}
    output: dict[str, Any] = {}
    for key in REQUEST_FIELDS:
        if key not in context:
            continue
        value = context[key]
        if key in {"build_id", "engine_revision", "pipeline_version", "surface"}:
            output[key] = _safe_identifier(value)
        elif key in {"exploration_seed", "exploration_scope"}:
            if value is None:
                output[key] = None
            elif isinstance(value, str):
                output[key] = _json_value(value)
        else:
            output[key] = _json_value(value)
    return output


def _diagnostics(value: Mapping[str, Any] | None, fields: Iterable[str]) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        return {}
    return {
        key: _json_value(value[key])
        for key in fields
        if key in value
    }


def _safe_llm_rerank_diagnostics(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        return {}
    output: dict[str, Any] = {}
    for key in LLM_RERANK_DIAGNOSTIC_FIELDS:
        if key not in value:
            continue
        item = value[key]
        if key in {"mode", "reason"}:
            safe = _safe_identifier(item, fallback="")
            if safe:
                output[key] = safe
        elif isinstance(item, (bool, int, float, np.generic)):
            output[key] = _json_value(item)
    return output


def _ranking_diagnostics(value: Mapping[str, Any] | None) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        return {}
    output: dict[str, Any] = {}
    for key in RANKING_DIAGNOSTIC_FIELDS:
        if key not in value:
            continue
        if key == "impression_fatigue":
            if isinstance(value[key], Mapping):
                output[key] = _diagnostics(value[key], FATIGUE_DIAGNOSTIC_FIELDS)
        elif key == "llm_rerank":
            if isinstance(value[key], Mapping):
                output[key] = _safe_llm_rerank_diagnostics(value[key])
        else:
            output[key] = _json_value(value[key])
    return output


def _normalize_visible_day_counts(
    visible_day_counts: Any,
    pool_ids: set[int],
) -> dict[str, int]:
    if visible_day_counts is None:
        return {}
    if not isinstance(visible_day_counts, Mapping):
        raise _EvidenceLimitError("invalid_fatigue_inputs")
    if len(visible_day_counts) > MAX_POOL_ITEMS * 2:
        raise _EvidenceLimitError("pool_limit_exceeded")
    normalized: dict[int, int] = {}
    for raw_id, raw_days in visible_day_counts.items():
        if isinstance(raw_id, bool) or isinstance(raw_days, bool):
            raise _EvidenceLimitError("invalid_fatigue_inputs")
        try:
            candidate_id = int(raw_id)
            days = int(raw_days)
        except (TypeError, ValueError, OverflowError) as exc:
            raise _EvidenceLimitError("invalid_fatigue_inputs") from exc
        if candidate_id <= 0 or candidate_id not in pool_ids or days < 0:
            continue
        normalized[candidate_id] = days
    if len(normalized) > MAX_POOL_ITEMS:
        raise _EvidenceLimitError("pool_limit_exceeded")
    return {str(cid): normalized[cid] for cid in sorted(normalized)}


def _normalize_fatigue_stage(
    impression_fatigue_settings: Mapping[str, Any] | None,
    visible_day_counts: Any,
    ranking_metadata: Mapping[str, Any] | None,
    pool_ids: set[int],
) -> dict[str, Any]:
    cfg = impression_fatigue_settings if isinstance(impression_fatigue_settings, Mapping) else {}
    try:
        enabled = bool(cfg.get("enabled", settings.impression_fatigue_enabled))
        window_days = max(0, int(cfg.get("window_days", settings.impression_fatigue_window_days)))
        grace_days = max(0, int(cfg.get("grace_days", settings.impression_fatigue_grace_days)))
        penalty_per_day = float(
            cfg.get("penalty_per_day", settings.impression_fatigue_penalty_per_day)
        )
        max_penalty = float(
            cfg.get("max_penalty", settings.impression_fatigue_max_penalty)
        )
    except (TypeError, ValueError, OverflowError) as exc:
        raise _EvidenceLimitError("invalid_fatigue_inputs") from exc
    if (
        not math.isfinite(penalty_per_day)
        or not math.isfinite(max_penalty)
        or penalty_per_day < 0
        or max_penalty < 0
    ):
        raise _EvidenceLimitError("invalid_fatigue_inputs")
    normalized_counts = _normalize_visible_day_counts(visible_day_counts, pool_ids)
    raw_diag = (
        ranking_metadata.get("impression_fatigue")
        if isinstance(ranking_metadata, Mapping)
        else None
    )
    if isinstance(raw_diag, Mapping):
        diag = _diagnostics(raw_diag, FATIGUE_DIAGNOSTIC_FIELDS)
    else:
        diag = {"applied": False, "adjusted_candidates": 0, "max_penalty": 0.0}
    return {
        "settings": {
            "enabled": enabled,
            "window_days": window_days,
            "grace_days": grace_days,
            "penalty_per_day": penalty_per_day,
            "max_penalty": max_penalty,
        },
        "visible_day_counts": normalized_counts,
        "diagnostics": diag,
    }


def _normalize_llm_rerank_stage(
    llm_rerank_settings: Mapping[str, Any] | None,
    llm_rerank_output: Mapping[str, Any] | None,
    llm_rerank_adjustments: Sequence[Mapping[str, Any]] | None,
    llm_rerank_rankings: Sequence[Mapping[str, Any]] | None,
    ranking_metadata: Mapping[str, Any] | None,
    pool_ids: set[int],
    pairwise_base_order: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    cfg = llm_rerank_settings if isinstance(llm_rerank_settings, Mapping) else {}
    fallback_out = (
        ranking_metadata.get("llm_rerank")
        if isinstance(ranking_metadata, Mapping)
        and isinstance(ranking_metadata.get("llm_rerank"), Mapping)
        else {}
    )
    raw_out = llm_rerank_output if isinstance(llm_rerank_output, Mapping) else fallback_out
    enabled = bool(cfg.get("enabled", False))
    has_secret_key = bool(str(cfg.get("api_key") or "").strip())
    configured = bool(
        cfg.get(
            "configured",
            cfg.get("api_key_set", has_secret_key and enabled),
        )
    )
    provider = _safe_identifier(cfg.get("provider"), fallback="")
    endpoint_url = _safe_endpoint_url(cfg.get("endpoint_url") or cfg.get("api_url") or "")
    model = _safe_identifier(
        cfg.get("model", settings.llm_rerank_model if enabled else ""),
        fallback="",
    )
    try:
        top_k = max(
            0,
            int(raw_out.get("top_k", cfg.get("top_k", settings.llm_rerank_top_k))),
        )
        max_delta = float(
            raw_out.get("max_delta", cfg.get("max_delta", settings.llm_rerank_max_delta))
        )
    except (TypeError, ValueError, OverflowError) as exc:
        raise _EvidenceLimitError("invalid_rerank_inputs") from exc
    if not math.isfinite(max_delta) or max_delta < 0 or top_k > MAX_POOL_ITEMS:
        raise _EvidenceLimitError("invalid_rerank_inputs")

    raw_adjustments = (
        llm_rerank_adjustments
        if llm_rerank_adjustments is not None
        else raw_out.get("adjustments")
        if isinstance(raw_out.get("adjustments"), Sequence)
        and not isinstance(raw_out.get("adjustments"), (str, bytes))
        else ()
    )
    raw_rankings = (
        llm_rerank_rankings
        if llm_rerank_rankings is not None
        else raw_out.get("rankings")
        if isinstance(raw_out.get("rankings"), Sequence)
        and not isinstance(raw_out.get("rankings"), (str, bytes))
        else ()
    )
    materialized_adjustments = _bounded_materialize(
        raw_adjustments, limit=MAX_POOL_ITEMS, reason="rerank_limit_exceeded"
    )
    materialized_rankings = _bounded_materialize(
        raw_rankings, limit=MAX_POOL_ITEMS, reason="rerank_limit_exceeded"
    )
    validated_adjustments: list[dict[str, Any]] = []
    for entry in materialized_adjustments:
        if not isinstance(entry, Mapping) or isinstance(entry.get("id"), bool):
            continue
        try:
            cid = int(entry["id"])
            delta = float(entry.get("delta", 0.0))
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        if cid <= 0 or cid not in pool_ids:
            continue
        if not math.isfinite(delta):
            raise _EvidenceLimitError("non_finite_value")
        clipped = max(-max_delta, min(max_delta, delta))
        reason = " ".join(str(entry.get("reason") or "").split())[:140]
        validated_adjustments.append(
            {
                "id": cid,
                "delta": clipped,
                "reason": reason,
            }
        )

    validated_rankings: list[dict[str, Any]] = []
    seen_ranking_ids: set[int] = set()
    for entry in materialized_rankings:
        if not isinstance(entry, Mapping) or isinstance(entry.get("id"), bool):
            continue
        try:
            cid = int(entry["id"])
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        if cid <= 0 or cid not in pool_ids or cid in seen_ranking_ids:
            continue
        seen_ranking_ids.add(cid)
        reason = " ".join(str(entry.get("reason") or "").split())[:140]
        validated_rankings.append(
            {"id": cid, **({"reason": reason} if reason else {})}
        )

    pairwise_expected_head_ids: list[int] = []
    pairwise_swaps: list[dict[str, Any]] = []
    pairwise_max_score_gap: float | None = None
    if str(raw_out.get("mode") or "").strip().lower() == "pairwise":
        from .llm_reranker import PAIRWISE_MAX_SCORE_GAP

        pairwise_applied = bool(raw_out.get("applied", False))
        raw_expected_ids = raw_out.get("expected_head_ids")
        if pairwise_applied and (
            not isinstance(raw_expected_ids, Sequence)
            or isinstance(raw_expected_ids, (str, bytes))
            or not raw_expected_ids
            or len(raw_expected_ids) > top_k
        ):
            raise _EvidenceLimitError("invalid_pairwise_rerank_inputs")
        if pairwise_applied:
            for raw_id in raw_expected_ids:
                if isinstance(raw_id, bool):
                    continue
                try:
                    candidate_id = int(raw_id)
                except (TypeError, ValueError, OverflowError):
                    continue
                if candidate_id > 0 and candidate_id in pool_ids:
                    pairwise_expected_head_ids.append(candidate_id)
        else:
            # Failed, stale, or ineligible pairwise outcomes are still exact
            # no-ops. Archive the actual pre-rerank recommended head so replay
            # can verify that order without requiring comparison metadata.
            for item in pairwise_base_order[:top_k]:
                if not isinstance(item, Mapping) or isinstance(item.get("id"), bool):
                    continue
                try:
                    candidate_id = int(item["id"])
                except (KeyError, TypeError, ValueError, OverflowError):
                    continue
                if candidate_id > 0 and candidate_id in pool_ids:
                    pairwise_expected_head_ids.append(candidate_id)
            if len(pairwise_expected_head_ids) != min(len(pairwise_base_order), top_k):
                raise _EvidenceLimitError("invalid_pairwise_rerank_inputs")

        if pairwise_applied and (
            len(pairwise_expected_head_ids) != len(raw_expected_ids)
            or len(pairwise_expected_head_ids) != len(set(pairwise_expected_head_ids))
        ):
            raise _EvidenceLimitError("invalid_pairwise_rerank_inputs")
        raw_swaps = raw_out.get("swaps") if pairwise_applied else ()
        bounded_swaps = _bounded_materialize(raw_swaps or (), limit=4, reason="rerank_limit_exceeded")
        used_pairwise_ids: set[int] = set()
        for entry in bounded_swaps:
            if not isinstance(entry, Mapping):
                continue
            if isinstance(entry.get("first_id"), bool) or isinstance(
                entry.get("second_id"), bool
            ):
                continue
            try:
                first_id = int(entry["first_id"])
                second_id = int(entry["second_id"])
                first_position = int(entry["first_position"])
                second_position = int(entry["second_position"])
            except (KeyError, TypeError, ValueError, OverflowError):
                continue
            if (
                first_id <= 0
                or second_id <= 0
                or first_id == second_id
                or first_id not in pool_ids
                or second_id not in pool_ids
                or first_position < 0
                or second_position != first_position + 1
                or second_position >= len(pairwise_expected_head_ids)
                or pairwise_expected_head_ids[first_position] != first_id
                or pairwise_expected_head_ids[second_position] != second_id
                or first_id in used_pairwise_ids
                or second_id in used_pairwise_ids
            ):
                continue
            reason = " ".join(str(entry.get("reason") or "").split())[:140]
            pairwise_swaps.append(
                {
                    "first_id": first_id,
                    "second_id": second_id,
                    "first_position": first_position,
                    "second_position": second_position,
                    "reason": reason,
                }
            )
            used_pairwise_ids.update((first_id, second_id))
        raw_gap = raw_out.get("max_score_gap", PAIRWISE_MAX_SCORE_GAP)
        try:
            parsed_gap = float(raw_gap)
        except (TypeError, ValueError, OverflowError):
            parsed_gap = PAIRWISE_MAX_SCORE_GAP
        pairwise_max_score_gap = (
            max(0.0, min(PAIRWISE_MAX_SCORE_GAP, parsed_gap))
            if math.isfinite(parsed_gap)
            else PAIRWISE_MAX_SCORE_GAP
        )

    explicit_mode = _safe_identifier(raw_out.get("mode"), fallback="")
    if llm_rerank_adjustments is not None:
        mode = "adjustments"
        applied = bool(raw_out.get("applied", True))
    elif llm_rerank_rankings is not None:
        mode = "listwise"
        applied = bool(validated_rankings) and bool(raw_out.get("applied", True))
    else:
        applied = bool(raw_out.get("applied", False))
        if explicit_mode in {"adjustments", "listwise", "pairwise"}:
            mode = explicit_mode
        elif validated_adjustments:
            mode = "adjustments"
        elif validated_rankings:
            mode = "listwise"
        else:
            mode = "none"
    if not applied and mode != "pairwise":
        mode = "none"

    diagnostics = _safe_llm_rerank_diagnostics(raw_out)
    if pairwise_max_score_gap is not None:
        diagnostics["max_score_gap"] = pairwise_max_score_gap
    diagnostics.setdefault("applied", applied)
    if applied and mode != "none":
        diagnostics["mode"] = mode
    return {
        "settings": {
            "enabled": enabled,
            "configured": configured,
            "provider": provider,
            "endpoint_url": endpoint_url,
            "model": model,
            "top_k": top_k,
            "max_delta": max_delta,
        },
        "mode": mode,
        "adjustments": validated_adjustments if mode == "adjustments" else [],
        "rankings": validated_rankings if mode == "listwise" else [],
        "pairwise_expected_head_ids": (
            pairwise_expected_head_ids if mode == "pairwise" else []
        ),
        "pairwise_swaps": pairwise_swaps if mode == "pairwise" else [],
        "diagnostics": diagnostics,
    }


def _candidate_id(item: Mapping[str, Any]) -> int | None:
    try:
        value = int(item.get("id"))
    except (TypeError, ValueError, OverflowError):
        return None
    return value if value > 0 else None


def _profile_candidate_id(item: Mapping[str, Any]) -> int | None:
    try:
        value = int(item.get("candidate_id"))
    except (TypeError, ValueError, OverflowError):
        return None
    return value if value > 0 else None


def evidence_high_watermark_bytes(max_bytes: int | None = None) -> int:
    quota = MAX_STORED_EVIDENCE_BYTES if max_bytes is None else max(0, int(max_bytes))
    return int(quota * EVIDENCE_HIGH_WATERMARK_RATIO)


def evidence_low_watermark_bytes(max_bytes: int | None = None) -> int:
    quota = MAX_STORED_EVIDENCE_BYTES if max_bytes is None else max(0, int(max_bytes))
    return int(quota * EVIDENCE_LOW_WATERMARK_RATIO)


def _read_bool_setting_fail_closed(
    key: str,
    *,
    default: bool,
    label: str,
    connection=None,
) -> bool:
    def _read(con) -> bool:
        row = con.execute(
            "SELECT value FROM settings WHERE key=?",
            (key,),
        ).fetchone()
        if not row or row["value"] is None or str(row["value"]).strip() == "":
            return bool(default)
        return str(row["value"]).strip().lower() in {"1", "true", "yes", "on"}

    try:
        if connection is not None:
            return _read(connection)
        with connect() as con:
            return _read(con)
    except Exception:
        LOGGER.warning(
            "Could not read %s setting; failing closed (%s disabled)",
            key,
            label,
            exc_info=True,
        )
        return False


def is_evidence_rotation_enabled(connection=None) -> bool:
    """Return whether 2 GiB replay-evidence watermark rotation is enabled."""

    return _read_bool_setting_fail_closed(
        EVIDENCE_ROTATION_ENABLED_KEY,
        default=bool(settings.evidence_rotation_enabled),
        label="evidence rotation",
        connection=connection,
    )


def set_evidence_rotation_enabled(enabled: bool, connection=None) -> bool:
    """Persist the per-profile replay-evidence watermark rotation setting."""

    normalized = bool(enabled)
    upsert_setting(
        EVIDENCE_ROTATION_ENABLED_KEY,
        "1" if normalized else "0",
        connection=connection,
    )
    return normalized


def is_storage_retention_enabled(connection=None) -> bool:
    """Return whether scheduled background storage retention is enabled."""

    return _read_bool_setting_fail_closed(
        STORAGE_RETENTION_ENABLED_KEY,
        default=bool(settings.retention_enabled),
        label="storage retention",
        connection=connection,
    )


def _prune_unreferenced_evidence_vectors(connection) -> int:
    cursor = connection.execute(
        "DELETE FROM recommendation_evidence_vectors WHERE NOT EXISTS ("
        "SELECT 1 FROM recommendation_run_evidence_vectors r "
        "WHERE r.artifact_hash=recommendation_evidence_vectors.artifact_hash) "
        "AND NOT EXISTS (SELECT 1 FROM scoring_batch_vectors s "
        "WHERE s.artifact_hash=recommendation_evidence_vectors.artifact_hash)"
        + scoring_archive.unarchived_vector_sql(
            connection, "recommendation_evidence_vectors.artifact_hash"
        )
    )
    return max(0, int(cursor.rowcount or 0))


def _unreferenced_scoring_batch_ids(connection, *, limit: int = 64) -> list[str]:
    rows = connection.execute(
        """
        SELECT b.id
        FROM scoring_batches b
        WHERE NOT EXISTS (
            SELECT 1 FROM candidates c
            WHERE c.score_batch_id = b.id
        )
          AND NOT EXISTS (
            SELECT 1 FROM recommendation_run_evidence_scoring_batches l
            WHERE l.score_batch_id = b.id
              AND (
                  EXISTS (
                      SELECT 1 FROM recommendation_run_evidence e
                      WHERE e.run_id = l.run_id AND e.capture_status = 'complete'
                  )
                  OR EXISTS (
                      SELECT 1 FROM recommendation_impressions i
                      JOIN recommendation_outcomes o ON o.impression_id = i.id
                      WHERE i.run_id = l.run_id
                  )
                  OR EXISTS (
                      SELECT 1 FROM recommendation_evidence_outcomes eo
                      WHERE eo.run_id = l.run_id
                  )
                  OR EXISTS (
                      SELECT 1 FROM recommendation_evidence_events ee
                      WHERE ee.run_id = l.run_id
                        AND ee.event_type != 'visible'
                  )
              )
        )
        ORDER BY datetime(b.captured_at) ASC, b.captured_at ASC, b.rowid ASC
        LIMIT ?
        """,
        (max(1, int(limit)),),
    ).fetchall()
    return [str(row["id"]) for row in rows if row["id"]]


def rotate_recommendation_evidence_if_needed(
    connection,
    *,
    incoming_bytes: int = 0,
    max_bytes: int | None = None,
    exclude_run_ids: Iterable[str] = (),
) -> dict[str, int]:
    """Rotate aged unattributed replay artifacts from 80% high watermark down to 65% of quota.

    Never deletes `recommendation_events`, `feedback`, `recommendation_outcomes`,
    `recommendation_evidence_outcomes`, outcome- or action-attributed runs,
    `recommendation_runs`, `recommendation_impressions`, or `scoring_batches`
    linked by active `candidates.score_batch_id` or retained runs.
    """

    used_before = _evidence_used_bytes(connection)
    quota = MAX_STORED_EVIDENCE_BYTES if max_bytes is None else max(0, int(max_bytes))
    additional = max(0, int(incoming_bytes))
    high_watermark = evidence_high_watermark_bytes(quota)
    low_watermark = evidence_low_watermark_bytes(quota)
    if used_before <= high_watermark and used_before + additional <= high_watermark:
        return {
            "rotated_runs": 0,
            "rotated_scoring_batches": 0,
            "removed_vectors": 0,
            "used_bytes_before": used_before,
            "used_bytes_after": used_before,
        }

    if not is_evidence_rotation_enabled(connection):
        return {
            "rotated_runs": 0,
            "rotated_scoring_batches": 0,
            "removed_vectors": 0,
            "used_bytes_before": used_before,
            "used_bytes_after": used_before,
        }

    target_bytes = min(low_watermark, max(0, quota - additional))
    excluded = sorted({str(item) for item in exclude_run_ids if item})
    exclude_params: tuple[Any, ...] = tuple(excluded)
    rotated_runs = 0
    rotated_batches = 0
    removed_vectors = 0

    # Clean up dangling run->batch links only when the run has neither a complete
    # capture nor any attributed outcomes/events.
    link_where_clauses = [
        """NOT EXISTS (
            SELECT 1 FROM recommendation_run_evidence e
            WHERE e.run_id = recommendation_run_evidence_scoring_batches.run_id
              AND e.capture_status = 'complete'
        )""",
        """NOT EXISTS (
            SELECT 1 FROM recommendation_impressions i
            JOIN recommendation_outcomes o ON o.impression_id = i.id
            WHERE i.run_id = recommendation_run_evidence_scoring_batches.run_id
        )""",
        """NOT EXISTS (
            SELECT 1 FROM recommendation_evidence_outcomes eo
            WHERE eo.run_id = recommendation_run_evidence_scoring_batches.run_id
        )""",
        """NOT EXISTS (
            SELECT 1 FROM recommendation_evidence_events ee
            WHERE ee.run_id = recommendation_run_evidence_scoring_batches.run_id
              AND ee.event_type != 'visible'
        )""",
    ]
    if excluded:
        marks = ",".join("?" for _ in excluded)
        link_where_clauses.append(
            f"recommendation_run_evidence_scoring_batches.run_id NOT IN ({marks})"
        )
    connection.execute(
        "DELETE FROM recommendation_run_evidence_scoring_batches WHERE "
        + " AND ".join(link_where_clauses),
        exclude_params,
    )

    while _evidence_used_bytes(connection) > target_bytes:
        unreferenced_batches = _unreferenced_scoring_batch_ids(connection, limit=16)
        oldest_live = None
        if unreferenced_batches:
            oldest_live = connection.execute(
                "SELECT captured_at FROM scoring_batches WHERE id=?",
                (unreferenced_batches[0],),
            ).fetchone()[0]
        dropped = scoring_archive.delete_oldest_unreferenced_archive(
            connection, not_newer_than=oldest_live
        )
        if dropped:
            rotated_batches += dropped
            removed_vectors += _prune_unreferenced_evidence_vectors(connection)
            continue
        if not unreferenced_batches:
            break
        for batch_id in unreferenced_batches:
            if _evidence_used_bytes(connection) <= target_bytes:
                break
            deleted = connection.execute(
                "DELETE FROM scoring_batches WHERE id=?", (batch_id,)
            ).rowcount
            if deleted:
                rotated_batches += max(0, int(deleted))
                removed_vectors += _prune_unreferenced_evidence_vectors(connection)

    where_clauses = [
        """NOT EXISTS (
            SELECT 1 FROM recommendation_impressions i
            JOIN recommendation_outcomes o ON o.impression_id = i.id
            WHERE i.run_id = e.run_id
        )""",
        """NOT EXISTS (
            SELECT 1 FROM recommendation_evidence_outcomes eo
            WHERE eo.run_id = e.run_id
        )""",
        """NOT EXISTS (
            SELECT 1 FROM recommendation_evidence_events ee
            WHERE ee.run_id = e.run_id
              AND ee.event_type != 'visible'
        )""",
    ]
    if excluded:
        marks = ",".join("?" for _ in excluded)
        where_clauses.append(f"e.run_id NOT IN ({marks})")
    where_sql = "WHERE " + " AND ".join(where_clauses)

    while _evidence_used_bytes(connection) > target_bytes:
        candidates_to_evict = connection.execute(
            f"""
            SELECT e.run_id
            FROM recommendation_run_evidence e
            {where_sql}
            ORDER BY
                CASE WHEN e.capture_status = 'incomplete' THEN 0 ELSE 1 END ASC,
                datetime(e.captured_at) ASC,
                e.captured_at ASC,
                e.rowid ASC
            LIMIT 16
            """,
            exclude_params,
        ).fetchall()
        if not candidates_to_evict:
            break
        progressed = False
        for row in candidates_to_evict:
            if _evidence_used_bytes(connection) <= target_bytes:
                break
            evict_run_id = str(row["run_id"])
            connection.execute(
                "DELETE FROM recommendation_run_evidence_scoring_batches WHERE run_id=?",
                (evict_run_id,),
            )
            connection.execute(
                "DELETE FROM recommendation_evidence_exposures WHERE run_id=?",
                (evict_run_id,),
            )
            connection.execute(
                "DELETE FROM recommendation_evidence_events WHERE run_id=? AND event_type='visible'",
                (evict_run_id,),
            )
            deleted_run = connection.execute(
                "DELETE FROM recommendation_run_evidence WHERE run_id=?",
                (evict_run_id,),
            ).rowcount
            if deleted_run:
                rotated_runs += max(0, int(deleted_run))
                progressed = True
            for batch_id in _unreferenced_scoring_batch_ids(connection, limit=32):
                deleted_batch = connection.execute(
                    "DELETE FROM scoring_batches WHERE id=?", (batch_id,)
                ).rowcount
                if deleted_batch:
                    rotated_batches += max(0, int(deleted_batch))
                    progressed = True
            removed_vectors += _prune_unreferenced_evidence_vectors(connection)
        if not progressed:
            break

    if rotated_runs or rotated_batches:
        removed_vectors += _prune_unreferenced_evidence_vectors(connection)

    used_after = _evidence_used_bytes(connection)
    return {
        "rotated_runs": rotated_runs,
        "rotated_scoring_batches": rotated_batches,
        "removed_vectors": removed_vectors,
        "used_bytes_before": used_before,
        "used_bytes_after": used_after,
    }


def evidence_budget_summary(connection=None) -> dict[str, Any]:
    """Return current profile replay evidence budget usage and health metrics."""

    def _read(con) -> dict[str, Any]:
        used_bytes = _evidence_used_bytes(con)
        quota_bytes = int(MAX_STORED_EVIDENCE_BYTES)
        high_bytes = evidence_high_watermark_bytes(quota_bytes)
        low_bytes = evidence_low_watermark_bytes(quota_bytes)
        counts = con.execute(
            """
            SELECT
                COALESCE(SUM(CASE WHEN capture_status='complete' THEN 1 ELSE 0 END), 0) AS complete_runs,
                COALESCE(SUM(CASE WHEN capture_status='incomplete' THEN 1 ELSE 0 END), 0) AS incomplete_runs
            FROM recommendation_run_evidence
            """
        ).fetchone()
        batch_count = int(
            con.execute("SELECT COUNT(*) AS count FROM scoring_batches").fetchone()["count"]
        )
        batch_count += len(scoring_archive.all_archived_batch_ids(con))
        ratio = round(min(1.0, used_bytes / quota_bytes), 4) if quota_bytes > 0 else 0.0
        if used_bytes >= quota_bytes:
            status = "exceeded"
        elif used_bytes >= high_bytes:
            status = "warning"
        else:
            status = "healthy"
        return {
            "used_bytes": used_bytes,
            "quota_bytes": quota_bytes,
            "high_watermark_bytes": high_bytes,
            "low_watermark_bytes": low_bytes,
            "usage_ratio": ratio,
            "status": status,
            "complete_runs": int(counts["complete_runs"] if counts else 0),
            "incomplete_runs": int(counts["incomplete_runs"] if counts else 0),
            "scoring_batches": batch_count,
        }

    if connection is not None:
        return _read(connection)
    with connect() as con:
        return _read(con)


def _budget_allows(
    connection,
    additional_bytes: int,
    *,
    exclude_run_ids: Iterable[str] = (),
) -> bool:
    additional = max(0, int(additional_bytes))
    rotation = rotate_recommendation_evidence_if_needed(
        connection,
        incoming_bytes=additional,
        exclude_run_ids=exclude_run_ids,
    )
    return rotation["used_bytes_after"] + additional <= MAX_STORED_EVIDENCE_BYTES


def _embedding_configuration(connection) -> tuple[str, str]:
    return active_scoring_embedding_lineage(connection)


def _embedding_hashes(
    connection, backend: str, model: str, candidate_ids: Sequence[int]
) -> dict[int, tuple[str, int]]:
    rows = query_embedding_cache_rows(
        connection,
        backend=backend,
        model=model,
        entities=[("candidate", int(cid)) for cid in candidate_ids],
        batch_size=500,
    )
    return {entity_id: value for (_, entity_id), value in rows.items()}


def _base_score_provenance(
    connection,
    by_id: Mapping[int, Mapping[str, Any]],
    batch_ids: set[str],
    actual_document_hashes,
    *,
    active_backend: str | None = None,
    active_model: str | None = None,
    identity_hashes: Mapping[int, str] | None = None,
    state: _RawJsonState | None = None,
):
    """Verify each served materialized score against its immutable job link."""

    batch_rows: dict[tuple[str, int], dict[str, Any]] = {}
    batch_status: dict[str, str] = {}
    batch_targets: dict[str, tuple[str, str]] = {}
    batch_target_enforced: dict[str, bool] = {}
    try:
        if active_backend is None or active_model is None:
            resolved_backend, resolved_model = _embedding_configuration(connection)
            active_backend = active_backend or resolved_backend
            active_model = active_model or resolved_model
        (
            batch_status,
            batch_targets,
            batch_target_enforced,
            batch_rows,
        ) = load_batch_embedding_lineage_map(connection, batch_ids)
    except Exception:
        LOGGER.warning("Base-score lineage lookup failed; retaining unknown provenance")
        fallback = {
            "kind": "stored_candidate_score",
            "derivation_status": "unknown",
            "detail": "Scoring batch lineage could not be read for this serving request.",
            "candidate_count": len(by_id),
            "replayable_candidate_count": 0,
            "unlinked_candidate_count": len(by_id),
            "stale_input_candidate_count": 0,
            "stale_embedding_model_candidate_count": 0,
            "candidates": [],
        }
        return _wrap_tracked(fallback, state) if state is not None else fallback

    candidates: list[dict[str, Any]] = []
    replayable_count = 0
    unlinked_count = 0
    stale_count = 0
    stale_model_count = 0
    attempted_count = 0
    for candidate_id, item in sorted(by_id.items()):
        batch_id = item.get("score_batch_id")
        record_pairs: list[tuple[str, Any]] = [
            ("candidate_id", candidate_id),
            ("score_batch_id", batch_id if isinstance(batch_id, str) and batch_id else ""),
            ("status", "unlinked"),
            ("score_matches_batch", False),
            ("identity_matches_batch", False),
            ("input_freshness", "unknown"),
        ]
        record = _TrackedDict(record_pairs, state=state) if state is not None else dict(record_pairs)
        if not isinstance(batch_id, str) or not batch_id:
            unlinked_count += 1
            candidates.append(record)
            continue
        attempted_count += 1
        status = batch_status.get(batch_id)
        if status is None:
            dict.__setitem__(record, "status", "batch_missing")
            candidates.append(record)
            continue
        if status != "complete":
            dict.__setitem__(record, "status", "batch_incomplete")
            candidates.append(record)
            continue
        link = batch_rows.get((batch_id, candidate_id))
        if link is None:
            dict.__setitem__(record, "status", "output_link_missing")
            candidates.append(record)
            continue
        try:
            score_matches = float(item.get("score")) == float(link["score"])
        except (TypeError, ValueError, OverflowError):
            score_matches = False
        candidate_identity_hash = (
            identity_hashes.get(candidate_id)
            if isinstance(identity_hashes, Mapping)
            else None
        )
        if not candidate_identity_hash:
            candidate_identity_hash = _identity_hash(item.get("title"), item.get("author"))
        identity_matches = candidate_identity_hash == str(link["identity_hash"] or "")
        dict.__setitem__(record, "score_matches_batch", score_matches)
        dict.__setitem__(record, "identity_matches_batch", identity_matches)
        if not score_matches or not identity_matches:
            dict.__setitem__(record, "status", "current_output_mismatch")
            candidates.append(record)
            continue
        batch_backend, batch_model = batch_targets.get(batch_id, ("", ""))
        if batch_target_enforced.get(batch_id, True) and (
            not batch_backend
            or not batch_model
            or (batch_backend, batch_model) != (active_backend, active_model)
        ):
            stale_model_count += 1
            dict.__setitem__(record, "embedding_freshness", "embedding_model_mismatch")
            dict.__setitem__(record, "batch_embedding_backend", batch_backend)
            dict.__setitem__(record, "batch_embedding_model", batch_model)
        replayable_count += 1
        current_hash = actual_document_hashes.get(candidate_id, "")
        matches_input = bool(current_hash) and current_hash == str(link["input_content_hash"] or "")
        dict.__setitem__(
            record,
            "input_freshness",
            "matches_batch_input" if matches_input else "stale_batch_input",
        )
        dict.__setitem__(record, "status", "replayable")
        if not matches_input:
            stale_count += 1
        candidates.append(record)

    if replayable_count == len(by_id) and by_id:
        derivation_status = "complete"
    elif replayable_count:
        derivation_status = "partial"
    elif attempted_count:
        derivation_status = "incomplete"
    else:
        derivation_status = "unknown"
    provenance_pairs = [
        ("kind", "stored_candidate_score"),
        ("derivation_status", derivation_status),
        (
            "detail",
            "Complete scoring-job snapshots reproduce historical base scores; input_freshness "
            "separately reports whether serving-time candidate text still matches the archived scorer input.",
        ),
        ("candidate_count", len(by_id)),
        ("replayable_candidate_count", replayable_count),
        ("unlinked_candidate_count", unlinked_count),
        ("stale_input_candidate_count", stale_count),
        ("stale_embedding_model_candidate_count", stale_model_count),
        (
            "candidates",
            _TrackedList(candidates, state=state) if state is not None else candidates,
        ),
    ]
    return _TrackedDict(provenance_pairs, state=state) if state is not None else dict(provenance_pairs)


def build_decision_evidence(
    connection,
    *,
    base_pool,
    personalized_pool,
    final_pool,
    interaction_events,
    cached_vectors,
    ranking_metadata,
    discovery_slate_metadata,
    request_context,
    visible_day_counts: Mapping[int, int] | None = None,
    impression_fatigue_settings: Mapping[str, Any] | None = None,
    llm_rerank_settings: Mapping[str, Any] | None = None,
    llm_rerank_output: Mapping[str, Any] | None = None,
    llm_rerank_adjustments: Sequence[Mapping[str, Any]] | None = None,
    llm_rerank_rankings: Sequence[Mapping[str, Any]] | None = None,
    document_hashes: Mapping[int, str] | None = None,
    embedding_backend: str | None = None,
    embedding_model: str | None = None,
    embedding_rows: Mapping[int, tuple[str, int]] | None = None,
    queried_embedding_ids: set[int] | frozenset[int] | None = None,
) -> dict[str, Any]:
    """Capture bounded exact serving inputs and actual vector artifacts.

    Candidate ``score`` values in ``base_pool`` are materialized outputs from
    the latest scoring job. The request path does not hold that job's read and
    vector inputs, so the evidence explicitly marks their derivation unknown.
    The stored score itself, every serving-stage order, current interaction
    profile, and exact cached vectors used by the online stages are preserved.
    """

    owned_connection = None
    try:
        if connection is None:
            owned_connection = connect()
            connection = owned_connection
        base_items = _bounded_materialize(
            base_pool, limit=MAX_POOL_ITEMS, reason="pool_limit_exceeded"
        )
        # A captured candidate identity alone costs 72 bytes plus its hash.
        # Leave the exact quota check and any rotation to the writer transaction.
        if (
            base_items
            and _evidence_used_bytes(connection) + 72 + 64 > MAX_STORED_EVIDENCE_BYTES
            and not is_evidence_rotation_enabled(connection)
            and any(_candidate_id(item) is not None for item in base_items)
        ):
            raise _EvidenceLimitError("storage_quota_exceeded")
        personalized_items = _bounded_materialize(
            personalized_pool, limit=MAX_POOL_ITEMS, reason="pool_limit_exceeded"
        )
        final_items = _bounded_materialize(
            final_pool, limit=MAX_POOL_ITEMS, reason="pool_limit_exceeded"
        )
        profile_items = _bounded_materialize(
            interaction_events, limit=MAX_PROFILE_ITEMS, reason="profile_limit_exceeded"
        )

        raw_state = _RawJsonState()
        base_by_id: dict[int, Mapping[str, Any]] = {}
        provenance_by_id: dict[int, Mapping[str, Any]] = {}
        provenance_batch_ids: set[str] = set()
        candidate_by_id: dict[int, Mapping[str, Any]] = {}
        pool_ids: set[int] = set()
        identity_records: dict[int, tuple[str, str]] = {}

        def snapshot_base_items():
            for item in base_items:
                snap = _snapshot(item, POOL_FIELDS, state=raw_state)
                candidate_id = _candidate_id(snap)
                if candidate_id is not None:
                    # Delta reconstruction and score provenance historically
                    # use the last row for duplicate ids, while vector/doc
                    # identity lookup uses the first row.
                    base_by_id[candidate_id] = snap
                    provenance_by_id[candidate_id] = item
                    candidate_by_id.setdefault(candidate_id, item)
                    pool_ids.add(candidate_id)
                    identity_records.setdefault(
                        candidate_id,
                        (str(item.get("title") or ""), str(item.get("author") or "")),
                    )
                    batch_id = item.get("score_batch_id")
                    if isinstance(batch_id, str) and batch_id:
                        provenance_batch_ids.add(batch_id)
                yield snap

        base_snapshots = _TrackedList(snapshot_base_items(), state=raw_state)
        pools = _TrackedDict(
            [
                ("base", base_snapshots),
                (
                    "personalized",
                    _TrackedList(
                        (
                            _stage_delta_snapshot(item, base_by_id, state=raw_state)
                            for item in personalized_items
                        ),
                        state=raw_state,
                    ),
                ),
                (
                    "final",
                    _TrackedList(
                        (
                            _stage_delta_snapshot(item, base_by_id, state=raw_state)
                            for item in final_items
                        ),
                        state=raw_state,
                    ),
                ),
            ],
            state=raw_state,
        )
        profile = _TrackedList(
            (_profile_snapshot(item, state=raw_state) for item in profile_items),
            state=raw_state,
        )
        for items in (personalized_items, final_items):
            for item in items:
                candidate_id = _candidate_id(item)
                if candidate_id is None or candidate_id in pool_ids:
                    continue
                pool_ids.add(candidate_id)
                candidate_by_id.setdefault(candidate_id, item)
                identity_records.setdefault(
                    candidate_id,
                    (str(item.get("title") or ""), str(item.get("author") or "")),
                )
        interaction_ids: set[int] = set()
        for item in profile_items:
            candidate_id = _profile_candidate_id(item)
            if candidate_id is None:
                continue
            interaction_ids.add(candidate_id)
            candidate_by_id.setdefault(candidate_id, item)
            identity_records.setdefault(
                candidate_id,
                (str(item.get("title") or ""), str(item.get("author") or "")),
            )

        identity_hashes: dict[int, str] = {
            candidate_id: _identity_hash(title, author)
            for candidate_id, (title, author) in sorted(identity_records.items())
        }

        precomputed_doc_hashes = (
            document_hashes
            if isinstance(document_hashes, Mapping)
            else getattr(cached_vectors, "document_hashes", None)
        )
        # The embedding document is recomputed from the same captured fields
        # supplied to the cache loader when precomputed hashes are absent. Keep
        # that actual text hash even if a concurrent cache refresh has since
        # replaced the mutable row.
        actual_document_hashes: dict[int, str] = {}
        for candidate_id, item in candidate_by_id.items():
            precomputed_hash = (
                precomputed_doc_hashes.get(candidate_id)
                if isinstance(precomputed_doc_hashes, Mapping)
                else None
            )
            if isinstance(precomputed_hash, str) and precomputed_hash:
                actual_document_hashes[candidate_id] = precomputed_hash
                continue
            try:
                actual_document_hashes[candidate_id] = content_hash(document(dict(item)))
            except Exception as exc:
                raise _EvidenceLimitError("document_hash_failed") from exc

        vectors_input = cached_vectors if isinstance(cached_vectors, Mapping) else {}
        vector_ids: list[int] = []
        for key in vectors_input:
            try:
                candidate_id = int(key)
            except (TypeError, ValueError, OverflowError):
                continue
            if candidate_id in pool_ids or candidate_id in interaction_ids:
                vector_ids.append(candidate_id)
        vector_ids = sorted(set(vector_ids))
        if len(vector_ids) > MAX_VECTOR_COUNT:
            raise _EvidenceLimitError("vector_count_exceeded")

        raw_backend = (
            embedding_backend
            if embedding_backend is not None
            else getattr(cached_vectors, "embedding_backend", None)
        )
        raw_model = (
            embedding_model
            if embedding_model is not None
            else getattr(cached_vectors, "embedding_model", None)
        )
        raw_embedding_rows = (
            embedding_rows
            if isinstance(embedding_rows, Mapping)
            else getattr(cached_vectors, "embedding_rows", None)
        )
        raw_queried_ids = (
            queried_embedding_ids
            if isinstance(queried_embedding_ids, (set, frozenset))
            else getattr(cached_vectors, "queried_ids", None)
        )
        if isinstance(raw_backend, str) and isinstance(raw_model, str):
            safe_backend = _safe_identifier(raw_backend)
            safe_model = _safe_identifier(raw_model)
            if safe_backend == raw_backend and safe_model == raw_model:
                backend, model = safe_backend, safe_model
                can_reuse_embedding_rows = isinstance(raw_embedding_rows, Mapping)
            else:
                backend, model = _embedding_configuration(connection)
                can_reuse_embedding_rows = False
        else:
            backend, model = _embedding_configuration(connection)
            can_reuse_embedding_rows = False

        if can_reuse_embedding_rows and isinstance(raw_embedding_rows, Mapping):
            if isinstance(raw_queried_ids, (set, frozenset)):
                missing_vector_ids = [
                    cid for cid in vector_ids if cid not in raw_queried_ids
                ]
            else:
                missing_vector_ids = [
                    cid for cid in vector_ids if cid not in raw_embedding_rows
                ]
            if missing_vector_ids:
                resolved_embedding_rows: Mapping[int, tuple[str, int]] = {
                    **raw_embedding_rows,
                    **_embedding_hashes(connection, backend, model, missing_vector_ids),
                }
            else:
                resolved_embedding_rows = raw_embedding_rows
        else:
            resolved_embedding_rows = _embedding_hashes(
                connection, backend, model, vector_ids
            )

        missing_vector = object()
        vector_specs = [
            (
                "candidate" if candidate_id in pool_ids else "interaction",
                candidate_id,
                vectors_input.get(candidate_id, missing_vector),
                actual_document_hashes.get(candidate_id, ""),
            )
            for candidate_id in vector_ids
        ]
        vector_descriptors, vector_bytes_total = build_vector_artifacts(
            connection,
            backend=backend,
            model=model,
            specs=vector_specs,
            max_vectors=MAX_VECTOR_COUNT,
            max_vector_bytes=MAX_VECTOR_BYTES,
            max_dimensions=MAX_VECTOR_DIMENSIONS,
            batch_size=500,
            include_digests=True,
            cache_rows={
                ("candidate", int(cid)): row
                for cid, row in resolved_embedding_rows.items()
            },
            state=raw_state,
            error_cls=_EvidenceLimitError,
        )
        vector_manifest = strip_vector_manifest(vector_descriptors, state=raw_state)

        safe_context = _wrap_tracked(_safe_context(request_context), raw_state)
        fatigue_stage = _wrap_tracked(
            _normalize_fatigue_stage(
                impression_fatigue_settings,
                visible_day_counts,
                ranking_metadata,
                pool_ids,
            ),
            raw_state,
        )
        llm_stage = _wrap_tracked(
            _normalize_llm_rerank_stage(
                llm_rerank_settings,
                llm_rerank_output,
                llm_rerank_adjustments,
                llm_rerank_rankings,
                ranking_metadata,
                pool_ids,
                [
                    item
                    for item in personalized_items
                    if str(item.get("status") or "").strip().lower() == "recommended"
                ],
            ),
            raw_state,
        )
        lineage = _runtime_source_lineage()
        requested_build_id = safe_context.get("build_id")
        environment_build_id = _safe_identifier(os.environ.get("BOOKWARD_BUILD_ID"))
        build_id = (
            requested_build_id
            if isinstance(requested_build_id, str) and requested_build_id != "unknown"
            else environment_build_id
            if environment_build_id != "unknown"
            else lineage["runtime_code_id"]
        )
        policy_block = _wrap_tracked(
            {
                "name": POLICY,
                "version": POLICY_VERSION,
                "build_id": build_id,
                "build_id_source": (
                    "request_context"
                    if requested_build_id and requested_build_id != "unknown"
                    else "environment"
                    if environment_build_id != "unknown"
                    else "runtime_source_hash"
                ),
                "runtime_code_id": lineage["runtime_code_id"],
                "source_hashes": lineage["source_hashes"],
                "embedding_backend": backend,
                "embedding_model": model,
                "ranking": _ranking_diagnostics(ranking_metadata),
                "discovery_slate": _diagnostics(
                    discovery_slate_metadata, SLATE_DIAGNOSTIC_FIELDS
                ),
            },
            raw_state,
        )
        stage_inputs_block = _TrackedDict(
            [
                ("impression_fatigue", fatigue_stage),
                ("llm_rerank", llm_stage),
            ],
            state=raw_state,
        )
        provenance_block = _base_score_provenance(
            connection,
            provenance_by_id,
            provenance_batch_ids,
            actual_document_hashes,
            active_backend=backend,
            active_model=model,
            identity_hashes=identity_hashes,
            state=raw_state,
        )
        evidence = _TrackedDict(
            [
                ("schema_version", EVIDENCE_SCHEMA_VERSION),
                ("capture_status", "complete"),
                ("captured_at", _utc_now()),
                ("request_context", safe_context),
                ("policy", policy_block),
                ("stage_inputs", stage_inputs_block),
                ("base_score_provenance", provenance_block),
                ("pools", pools),
                ("interaction_profile", profile),
                ("vectors", vector_manifest),
            ],
            state=raw_state,
        )
        encoded = _canonical_json(evidence)
        if len(encoded) + vector_bytes_total > MAX_EVIDENCE_JSON_BYTES + MAX_VECTOR_BYTES:
            raise _EvidenceLimitError("evidence_size_exceeded")
        if len(encoded) > MAX_EVIDENCE_JSON_BYTES:
            raise _EvidenceLimitError("evidence_json_bytes_exceeded")

        dict.__setitem__(evidence, "_raw_json", encoded)
        dict.__setitem__(evidence, "_vector_artifacts", vector_descriptors)
        dict.__setitem__(
            evidence,
            "_candidate_identities",
            [
                {
                    "candidate_id": candidate_id,
                    "identity_hash": digest,
                }
                for candidate_id, digest in identity_hashes.items()
            ],
        )
        dict.__setitem__(evidence, "_identity_hashes", identity_hashes)
        dict.__setitem__(evidence, "_raw_json_state", raw_state)
        raw_state.root = evidence
        raw_state.raw_json = encoded
        raw_state.dirty = False
        return evidence
    except _EvidenceLimitError as exc:
        return _incomplete(exc.reason)
    except Exception:
        LOGGER.warning("Recommendation decision evidence capture failed")
        return _incomplete("capture_failed")
    finally:
        if owned_connection is not None:
            owned_connection.close()


def _sqlite_table_exists(connection, table_name: str) -> bool:
    return (
        connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=? LIMIT 1",
            (table_name,),
        ).fetchone()
        is not None
    )


def _sqlite_table_columns(connection, table_name: str) -> set[str]:
    return {
        str(col[1])
        for col in connection.execute(f"PRAGMA table_info({table_name})").fetchall()
    }


def _positive_read_id(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return parsed if parsed > 0 else None


def _explanation_lineage_row_bytes(
    normalized_title: str,
    polarity: str,
    negative_rating_label: str,
) -> int:
    return (
        64
        + len(normalized_title.encode("utf-8"))
        + len(polarity.encode("utf-8"))
        + len(negative_rating_label.encode("utf-8"))
    )


def _extract_item_explanation_refs(
    item: Mapping[str, Any],
    *,
    source_item: Mapping[str, Any] | None = None,
) -> tuple[list[tuple[int | None, str, str, str, str]], set[str]]:
    """Extract read-explanation references from scoring metadata and explanation text."""

    refs: list[tuple[int | None, str, str, str, str]] = []
    explicit_keys_with_id: set[tuple[str, str, str]] = set()
    raw_titles_needing_id: set[str] = set()

    for container in (source_item, item):
        if not isinstance(container, Mapping):
            continue
        meta = container.get("explanation_reads")
        if meta is None:
            meta = container.get("_explanation_reads")
        if not isinstance(meta, Sequence) or isinstance(meta, (str, bytes)):
            continue
        for entry in meta:
            if not isinstance(entry, Mapping):
                continue
            polarity = str(entry.get("polarity") or "").strip().lower()
            if polarity not in {"positive", "negative"}:
                continue
            raw_title = str(entry.get("title") or "")
            norm_title = normalize_explanation_title(
                entry.get("normalized_title") or raw_title
            )
            if not norm_title:
                continue
            neg_label = (
                ""
                if polarity == "positive"
                else str(
                    entry.get("negative_rating_label")
                    or entry.get("negative_label")
                    or ""
                ).strip()
            )
            if polarity == "negative" and not neg_label:
                raw_rating = parse_valid_read_rating(entry.get("rating"))
                if raw_rating is not None and is_negative_rating(raw_rating):
                    neg_label = format_negative_rating_label(raw_rating)
            rid = _positive_read_id(entry.get("read_id"))
            if rid is not None:
                explicit_keys_with_id.add((norm_title, polarity, neg_label))
            elif raw_title:
                raw_titles_needing_id.add(raw_title)
            refs.append((rid, raw_title, norm_title, polarity, neg_label))

    exp_list = item.get("explanation")
    if isinstance(exp_list, Sequence) and not isinstance(exp_list, (str, bytes)):
        for reason in exp_list:
            parsed = parse_read_explanation(reason)
            if parsed is None:
                continue
            key = (
                parsed.normalized_title,
                parsed.polarity,
                parsed.negative_rating_label,
            )
            if key in explicit_keys_with_id:
                continue
            raw_titles_needing_id.add(parsed.title)
            refs.append(
                (
                    None,
                    parsed.title,
                    parsed.normalized_title,
                    parsed.polarity,
                    parsed.negative_rating_label,
                )
            )
    return refs, raw_titles_needing_id


def _resolve_explanation_read_ids(
    connection,
    raw_titles: Iterable[str],
) -> dict[tuple[str, str, str], list[int]]:
    """Resolve matching ``reads.id`` values for raw explanation titles via indexed lookup."""

    unique_titles = sorted({str(t) for t in raw_titles if str(t).strip()})
    if not unique_titles or not _sqlite_table_exists(connection, "reads"):
        return {}
    read_cols = _sqlite_table_columns(connection, "reads")
    if not {"id", "title", "rating"} <= read_cols:
        return {}
    resolved: dict[tuple[str, str, str], list[int]] = {}
    for start in range(0, len(unique_titles), 400):
        batch = unique_titles[start : start + 400]
        marks = ",".join("?" for _ in batch)
        for rrow in connection.execute(
            f"SELECT id, title, rating FROM reads WHERE title IN ({marks}) AND rating IS NOT NULL",
            batch,
        ):
            rid = _positive_read_id(rrow[0])
            if rid is None:
                continue
            norm_title = normalize_explanation_title(rrow[1])
            if not norm_title:
                continue
            rating = parse_valid_read_rating(rrow[2])
            if rating is None:
                continue
            if is_positive_rating(rating):
                resolved.setdefault((norm_title, "positive", ""), []).append(rid)
            if is_negative_rating(rating):
                label = format_negative_rating_label(rating)
                resolved.setdefault((norm_title, "negative", label), []).append(rid)
    return resolved


def _expand_explanation_refs(
    refs: Sequence[tuple[int | None, str, str, str, str]],
    resolved_ids: Mapping[tuple[str, str, str], Sequence[int]],
) -> list[tuple[int | None, str, str, str]]:
    """Expand extracted refs with resolved read IDs and deduplicate."""

    seen: set[tuple[int | None, str, str, str]] = set()
    expanded: list[tuple[int | None, str, str, str]] = []
    for rid, _raw_title, norm_title, polarity, neg_label in refs:
        if rid is not None:
            entry = (rid, norm_title, polarity, neg_label)
            if entry not in seen:
                seen.add(entry)
                expanded.append(entry)
            continue
        matched = resolved_ids.get((norm_title, polarity, neg_label))
        if matched:
            for matched_id in matched:
                entry = (matched_id, norm_title, polarity, neg_label)
                if entry not in seen:
                    seen.add(entry)
                    expanded.append(entry)
        else:
            entry = (None, norm_title, polarity, neg_label)
            if entry not in seen:
                seen.add(entry)
                expanded.append(entry)
    return expanded


def _run_pools_explanation_read_rows(
    connection,
    run_id: str,
    pool_payload: Mapping[str, Any],
) -> list[tuple[str, int | None, str, str, str]]:
    """Collect deduplicated ``recommendation_run_explanation_reads`` rows for a run."""

    all_refs: list[tuple[int | None, str, str, str, str]] = []
    raw_titles: set[str] = set()
    for pool_items in pool_payload.values():
        if not isinstance(pool_items, Sequence) or isinstance(pool_items, (str, bytes)):
            continue
        for item in pool_items:
            if not isinstance(item, Mapping):
                continue
            item_refs, item_titles = _extract_item_explanation_refs(item)
            if item_refs:
                all_refs.extend(item_refs)
            if item_titles:
                raw_titles.update(item_titles)
    if not all_refs:
        return []
    resolved_ids = _resolve_explanation_read_ids(connection, raw_titles) if raw_titles else {}
    return [
        (run_id, rid, norm_title, polarity, neg_label)
        for rid, norm_title, polarity, neg_label in _expand_explanation_refs(
            all_refs, resolved_ids
        )
    ]


def _build_candidate_snapshot(item: Mapping[str, Any]) -> tuple[str, str, dict[str, Any]]:
    """Build a compact served-card snapshot and return (json_str, status, snapshot_dict)."""

    try:
        candidate = _snapshot(item, POOL_FIELDS)
        payload = _canonical_json(candidate).decode("utf-8")
        if len(payload.encode("utf-8")) <= MAX_FIELD_BYTES:
            return payload, "complete", candidate
    except _EvidenceLimitError:
        pass
    minimal = {
        key: _json_value(item[key])
        for key in ("id", "title", "author", "score", "status")
        if key in item
    }
    return _canonical_json(minimal).decode("utf-8"), "minimal", minimal


def archive_served_exposures(
    connection,
    *,
    run_id: str,
    recommendations: Iterable[Mapping[str, Any]],
    presented_at: str,
    offset: int = 0,
    identity_hashes: Mapping[int, str] | None = None,
    candidate_match_keys: dict[int, Any] | Mapping[int, Any] | None = None,
) -> int:
    """Copy actual returned slots into the cleanup-independent evidence tables."""

    if isinstance(offset, bool) or int(offset) < 0:
        raise ValueError("Exposure offset must be a non-negative integer")
    items = [
        item for item in recommendations if is_discovery_exposure_item(item)
    ]
    if len(items) > MAX_EXPOSURES_PER_RUN:
        LOGGER.warning("Recommendation evidence exposure cap exceeded")
        return 0
    if not items:
        return 0
    exposure_cols = _sqlite_table_columns(connection, "recommendation_evidence_exposures")
    has_exposure_index_col = "shelf_evidence_indexed" in exposure_cols
    has_exposure_match_table = (
        has_exposure_index_col
        and _sqlite_table_exists(connection, "recommendation_exposure_shelf_matches")
    )
    has_exposure_explanation_col = "explanation_evidence_indexed" in exposure_cols
    has_exposure_explanation_table = (
        has_exposure_explanation_col
        and _sqlite_table_exists(connection, "recommendation_exposure_explanation_reads")
    )
    prepared_exposures: list[
        tuple[
            int,
            int,
            str,
            float,
            float,
            str,
            str,
            list[tuple[Any, ...]],
            bool,
            list[tuple[int | None, str, str, str, str]],
        ]
    ] = []
    all_exp_raw_titles: set[str] = set()
    for rank, item in enumerate(items, int(offset) + 1):
        try:
            candidate_id = _candidate_id(item)
            if candidate_id is None:
                continue
            propensity = float(item.get("propensity", 1.0))
            score = float(item.get("score") or 0.0)
            if not math.isfinite(score) or not math.isfinite(propensity):
                continue
            if not 0 < propensity <= 1:
                continue
            payload, snapshot_status, snapshot_dict = _build_candidate_snapshot(item)
            exposure_match_rows, exposure_shelf_indexed = (
                exposure_shelf_match_rows_with_status(
                    run_id,
                    candidate_id,
                    snapshot_dict,
                    source_item=item if isinstance(item, Mapping) else None,
                    snapshot_status=snapshot_status,
                    candidate_match_keys=candidate_match_keys,
                )
                if has_exposure_match_table
                else ([], False)
            )
            if has_exposure_explanation_table and snapshot_status == "complete":
                item_exp_refs, item_exp_titles = _extract_item_explanation_refs(
                    snapshot_dict,
                    source_item=item if isinstance(item, Mapping) else None,
                )
                all_exp_raw_titles.update(item_exp_titles)
            else:
                item_exp_refs = []
            precomputed_identity = (
                identity_hashes.get(candidate_id)
                if isinstance(identity_hashes, Mapping)
                else None
            )
            identity_hash = (
                precomputed_identity
                if isinstance(precomputed_identity, str)
                and len(precomputed_identity) == 64
                else _identity_hash(item.get("title"), item.get("author"))
            )
            prepared_exposures.append(
                (
                    rank,
                    candidate_id,
                    identity_hash,
                    score,
                    propensity,
                    payload,
                    snapshot_status,
                    exposure_match_rows,
                    exposure_shelf_indexed,
                    item_exp_refs,
                )
            )
        except Exception:
            LOGGER.warning("Could not archive one recommendation exposure")

    resolved_exp_read_ids = (
        _resolve_explanation_read_ids(connection, all_exp_raw_titles)
        if has_exposure_explanation_table and all_exp_raw_titles
        else {}
    )
    archived = 0
    for (
        rank,
        candidate_id,
        identity_hash,
        score,
        propensity,
        payload,
        snapshot_status,
        exposure_match_rows,
        exposure_shelf_indexed,
        item_exp_refs,
    ) in prepared_exposures:
        try:
            exposure_explanation_rows = (
                [
                    (run_id, candidate_id, rid, norm_title, polarity, neg_label)
                    for rid, norm_title, polarity, neg_label in _expand_explanation_refs(
                        item_exp_refs, resolved_exp_read_ids
                    )
                ]
                if has_exposure_explanation_table and item_exp_refs
                else []
            )
            explanation_bytes = sum(
                _explanation_lineage_row_bytes(norm_title, polarity, neg_label)
                for _rid, _cid, _read_id, norm_title, polarity, neg_label in exposure_explanation_rows
            )
            estimated_bytes = 160 + len(payload.encode("utf-8")) + explanation_bytes
            if not _budget_allows(
                connection, estimated_bytes, exclude_run_ids=(run_id,)
            ):
                LOGGER.warning("Recommendation evidence storage quota reached for exposures")
                break
            insert_cols = [
                "run_id",
                "candidate_id",
                "identity_hash",
                "rank",
                "score",
                "propensity",
                "presented_at",
                "candidate_snapshot_json",
                "snapshot_status",
            ]
            insert_vals: list[Any] = [
                run_id,
                candidate_id,
                identity_hash,
                rank,
                score,
                propensity,
                presented_at,
                payload,
                snapshot_status,
            ]
            if has_exposure_index_col:
                insert_cols.append("shelf_evidence_indexed")
                insert_vals.append(
                    1 if (has_exposure_match_table and exposure_shelf_indexed) else 0
                )
            if has_exposure_explanation_col:
                insert_cols.append("explanation_evidence_indexed")
                insert_vals.append(1 if has_exposure_explanation_table else 0)
            placeholders = ",".join("?" for _ in insert_cols)
            connection.execute(
                f"INSERT INTO recommendation_evidence_exposures({','.join(insert_cols)}) "
                f"VALUES({placeholders})",
                insert_vals,
            )
            if exposure_match_rows:
                connection.executemany(
                    "INSERT OR IGNORE INTO recommendation_exposure_shelf_matches("
                    "key_kind,match_key,shelf_provider,run_id,candidate_id) VALUES(?,?,?,?,?)",
                    exposure_match_rows,
                )
            if exposure_explanation_rows:
                connection.executemany(
                    "INSERT OR IGNORE INTO recommendation_exposure_explanation_reads("
                    "run_id,candidate_id,read_id,normalized_title,polarity,negative_rating_label) "
                    "VALUES(?,?,?,?,?,?)",
                    exposure_explanation_rows,
                )
            archived += 1
        except Exception:
            # Serving telemetry is best-effort; the canonical impression insert
            # remains authoritative for the current retention window.
            LOGGER.warning("Could not archive one recommendation exposure")
    return archived


def _incomplete_row(connection, run_id: str, reason: str, captured_at: str) -> None:
    run_cols = _sqlite_table_columns(connection, "recommendation_run_evidence")
    cols = ["run_id", "schema_version", "capture_status", "reason", "captured_at"]
    vals: list[Any] = [run_id, EVIDENCE_SCHEMA_VERSION, "incomplete", reason, captured_at]
    if "shelf_evidence_indexed" in run_cols:
        cols.append("shelf_evidence_indexed")
        vals.append(1)
    if "explanation_evidence_indexed" in run_cols:
        cols.append("explanation_evidence_indexed")
        vals.append(1)
    placeholders = ",".join("?" for _ in cols)
    connection.execute(
        f"INSERT INTO recommendation_run_evidence({','.join(cols)}) VALUES({placeholders})",
        vals,
    )


def persist_run_evidence(
    connection,
    *,
    run_id: str,
    evidence: Mapping[str, Any],
    candidate_match_keys: Mapping[int, Any] | None = None,
) -> str:
    """Persist a complete snapshot atomically, or a small incomplete marker."""

    status = evidence.get("capture_status")
    captured_at = str(evidence.get("captured_at") or _utc_now())
    if status != "complete":
        reason = str(evidence.get("reason") or "capture_unavailable")[:80]
        _incomplete_row(connection, run_id, reason, captured_at)
        return "incomplete"
    try:
        schema_version = int(evidence.get("schema_version", 0))
    except (TypeError, ValueError, OverflowError):
        schema_version = 0
    if schema_version not in SUPPORTED_EVIDENCE_SCHEMA_VERSIONS:
        _incomplete_row(connection, run_id, "unsupported_schema", captured_at)
        return "incomplete"
    if any(
        not isinstance(evidence.get(key), Mapping)
        for key in ("request_context", "policy", "base_score_provenance", "pools")
    ) or not isinstance(evidence.get("interaction_profile"), list):
        _incomplete_row(connection, run_id, "invalid_evidence_payload", captured_at)
        return "incomplete"
    if schema_version >= 2:
        stage_inputs = evidence.get("stage_inputs")
        if (
            not isinstance(stage_inputs, Mapping)
            or not isinstance(stage_inputs.get("impression_fatigue"), Mapping)
            or not isinstance(stage_inputs.get("llm_rerank"), Mapping)
        ):
            _incomplete_row(connection, run_id, "invalid_evidence_payload", captured_at)
            return "incomplete"
    pool_payload = evidence["pools"]
    if any(
        not isinstance(pool_payload.get(key), list)
        or len(pool_payload[key]) > MAX_POOL_ITEMS
        or any(not isinstance(item, Mapping) for item in pool_payload[key])
        for key in ("base", "personalized", "final")
    ) or len(evidence["interaction_profile"]) > MAX_PROFILE_ITEMS or any(
        not isinstance(item, Mapping) for item in evidence["interaction_profile"]
    ):
        _incomplete_row(connection, run_id, "invalid_evidence_payload", captured_at)
        return "incomplete"

    artifacts = evidence.get("_vector_artifacts", [])
    identities = evidence.get("_candidate_identities", [])
    provenance = evidence.get("base_score_provenance", {})
    provenance_candidates = provenance.get("candidates", []) if isinstance(provenance, Mapping) else []
    if not isinstance(provenance_candidates, list):
        _incomplete_row(connection, run_id, "invalid_score_batch_manifest", captured_at)
        return "incomplete"
    score_batch_ids: set[str] = set()
    for item in provenance_candidates:
        if not isinstance(item, Mapping):
            _incomplete_row(connection, run_id, "invalid_score_batch_manifest", captured_at)
            return "incomplete"
        batch_id = item.get("score_batch_id")
        if not batch_id:
            continue
        normalized = _safe_identifier(batch_id, fallback="")
        if normalized != batch_id:
            _incomplete_row(connection, run_id, "invalid_score_batch_manifest", captured_at)
            return "incomplete"
        score_batch_ids.add(normalized)
    if not isinstance(artifacts, list) or len(artifacts) > MAX_VECTOR_COUNT:
        _incomplete_row(connection, run_id, "invalid_vector_manifest", captured_at)
        return "incomplete"
    if not isinstance(identities, list) or len(identities) > MAX_POOL_ITEMS * 3 + MAX_PROFILE_ITEMS:
        _incomplete_row(connection, run_id, "invalid_candidate_manifest", captured_at)
        return "incomplete"
    if any(
        not isinstance(item, Mapping)
        or _profile_candidate_id(item) is None
        or not isinstance(item.get("identity_hash"), str)
        or not re.fullmatch(r"[0-9a-f]{64}", str(item.get("identity_hash") or ""))
        for item in identities
    ):
        _incomplete_row(connection, run_id, "invalid_candidate_manifest", captured_at)
        return "incomplete"

    raw_state = evidence.get("_raw_json_state")
    unmodified_raw_json = (
        isinstance(raw_state, _RawJsonState)
        and not raw_state.dirty
        and evidence is raw_state.root
        and isinstance(raw_state.raw_json, bytes)
        and evidence.get("_raw_json") is raw_state.raw_json
    )
    try:
        vector_records, manifest, unique_vector_bytes = validate_vector_artifacts(
            artifacts,
            allowed_entity_types=("candidate", "interaction"),
            max_dimensions=MAX_VECTOR_DIMENSIONS,
            verify_checksums=False,
            trust_precomputed_digests=unmodified_raw_json,
            non_mapping_reason="invalid_vector_manifest",
            error_cls=_EvidenceLimitError,
        )
        if unmodified_raw_json and isinstance(raw_state.raw_json, bytes):
            raw_json = raw_state.raw_json
        else:
            payload_value = {
                key: value
                for key, value in evidence.items()
                if not key.startswith("_") and key != "vectors"
            }
            payload_value["vectors"] = manifest
            raw_json = _canonical_json(payload_value)
        if len(raw_json) > MAX_EVIDENCE_JSON_BYTES:
            raise _EvidenceLimitError("evidence_json_bytes_exceeded")
        packed_json, payload_sha256 = pack_zlib_payload(raw_json)
        if len(packed_json) > MAX_EVIDENCE_JSON_BYTES:
            raise _EvidenceLimitError("compressed_evidence_bytes_exceeded")
        run_cols = _sqlite_table_columns(connection, "recommendation_run_evidence")
        has_run_index_col = "shelf_evidence_indexed" in run_cols
        has_run_match_table = (
            has_run_index_col
            and _sqlite_table_exists(connection, "recommendation_run_shelf_matches")
        )
        has_run_explanation_col = "explanation_evidence_indexed" in run_cols
        has_run_explanation_table = (
            has_run_explanation_col
            and _sqlite_table_exists(connection, "recommendation_run_explanation_reads")
        )
        run_explanation_rows = (
            _run_pools_explanation_read_rows(connection, run_id, pool_payload)
            if has_run_explanation_table
            else []
        )
        explanation_reference_bytes = sum(
            _explanation_lineage_row_bytes(norm_title, polarity, neg_label)
            for _rid, _read_id, norm_title, polarity, neg_label in run_explanation_rows
        )
        reference_bytes = 96 * len(vector_records) + sum(
            72 + len(str(item.get("identity_hash") or "").encode("utf-8"))
            for item in identities
            if isinstance(item, Mapping)
        ) + 64 * len(score_batch_ids) + explanation_reference_bytes
        enforce_archive_quota(
            connection,
            unique_vector_bytes=unique_vector_bytes,
            non_vector_bytes=len(packed_json) + reference_bytes,
            max_bytes=MAX_STORED_EVIDENCE_BYTES,
            rotate_fn=rotate_recommendation_evidence_if_needed,
            used_bytes_fn=_evidence_used_bytes,
            exclude_run_ids=(run_id,),
            error_cls=_EvidenceLimitError,
        )
        run_match_rows, run_shelf_indexed = (
            run_pools_shelf_match_rows_with_status(
                run_id,
                pool_payload,
                stage_delta_keys=_STAGE_DELTA_KEY_SET,
                candidate_match_keys=candidate_match_keys if unmodified_raw_json else None,
            )
            if has_run_match_table
            else ([], False)
        )
    except _EvidenceLimitError as exc:
        _incomplete_row(connection, run_id, exc.reason, captured_at)
        return "incomplete"
    except Exception:
        LOGGER.warning("Recommendation decision evidence validation failed")
        _incomplete_row(connection, run_id, "validation_failed", captured_at)
        return "incomplete"

    run_insert_cols = [
        "run_id",
        "schema_version",
        "capture_status",
        "reason",
        "captured_at",
        "payload_encoding",
        "payload",
        "payload_sha256",
        "payload_bytes",
        "vector_count",
    ]
    run_insert_vals: list[Any] = [
        run_id,
        schema_version,
        "complete",
        "",
        captured_at,
        "zlib-json",
        packed_json,
        payload_sha256,
        len(raw_json),
        len(vector_records),
    ]
    if has_run_index_col:
        run_insert_cols.append("shelf_evidence_indexed")
        run_insert_vals.append(
            1 if (has_run_match_table and run_shelf_indexed) else 0
        )
    if has_run_explanation_col:
        run_insert_cols.append("explanation_evidence_indexed")
        run_insert_vals.append(1 if has_run_explanation_table else 0)
    run_placeholders = ",".join("?" for _ in run_insert_cols)
    connection.execute(
        f"INSERT INTO recommendation_run_evidence({','.join(run_insert_cols)}) "
        f"VALUES({run_placeholders})",
        run_insert_vals,
    )
    if run_match_rows:
        connection.executemany(
            "INSERT OR IGNORE INTO recommendation_run_shelf_matches("
            "key_kind,match_key,shelf_provider,run_id) VALUES(?,?,?,?)",
            run_match_rows,
        )
    if run_explanation_rows:
        connection.executemany(
            "INSERT OR IGNORE INTO recommendation_run_explanation_reads("
            "run_id,read_id,normalized_title,polarity,negative_rating_label) "
            "VALUES(?,?,?,?,?)",
            run_explanation_rows,
        )
    persist_vector_artifacts(
        connection,
        owner_id=run_id,
        vector_records=vector_records,
        link_table="recommendation_run_evidence_vectors",
        owner_column="run_id",
        collision_label="Recommendation",
    )
    candidate_link_rows = [
        (run_id, candidate_id, str(identity.get("identity_hash") or ""))
        for identity in identities
        if (candidate_id := int(identity.get("candidate_id") or 0)) > 0
    ]
    if candidate_link_rows:
        connection.executemany(
            "INSERT OR IGNORE INTO recommendation_run_evidence_candidates("
            "run_id,candidate_id,identity_hash) VALUES(?,?,?)",
            candidate_link_rows,
        )
    if score_batch_ids:
        connection.executemany(
            "INSERT INTO recommendation_run_evidence_scoring_batches(run_id,score_batch_id) "
            "VALUES(?,?)",
            [(run_id, batch_id) for batch_id in sorted(score_batch_ids)],
        )
    return "complete"


def load_decision_evidence(
    connection,
    run_id: str,
    include_vectors: bool = True,
) -> dict[str, Any] | None:
    """Load and verify a replay artifact, optionally including its vector bytes."""

    row = connection.execute(
        "SELECT schema_version,capture_status,reason,captured_at,payload_encoding," 
        "payload,payload_sha256,payload_bytes,vector_count "
        "FROM recommendation_run_evidence WHERE run_id=?",
        (run_id,),
    ).fetchone()
    if row is None:
        return None
    result: dict[str, Any] = {
        "schema_version": int(row["schema_version"]),
        "capture_status": str(row["capture_status"]),
        "reason": str(row["reason"] or ""),
        "captured_at": str(row["captured_at"]),
    }
    if row["capture_status"] != "complete":
        return result
    schema_version, payload = unpack_verified_zlib_json(
        row,
        supported_schemas=SUPPORTED_EVIDENCE_SCHEMA_VERSIONS,
        artifact_label="recommendation evidence",
    )
    if schema_version >= 2:
        stage_inputs = payload.get("stage_inputs")
        if (
            not isinstance(stage_inputs, dict)
            or not isinstance(stage_inputs.get("impression_fatigue"), dict)
            or not isinstance(stage_inputs.get("llm_rerank"), dict)
        ):
            raise ValueError("Recommendation stage inputs are invalid")
    provenance = payload.get("base_score_provenance")
    provenance_candidates = provenance.get("candidates", []) if isinstance(provenance, Mapping) else []
    if not isinstance(provenance_candidates, list):
        raise ValueError("Recommendation score-batch manifest is invalid")
    expected_batches = {
        str(item["score_batch_id"])
        for item in provenance_candidates
        if isinstance(item, Mapping) and item.get("score_batch_id")
    }
    linked_batches = {
        str(item["score_batch_id"])
        for item in connection.execute(
            "SELECT score_batch_id FROM recommendation_run_evidence_scoring_batches "
            "WHERE run_id=?",
            (run_id,),
        ).fetchall()
    }
    if expected_batches != linked_batches:
        raise ValueError("Recommendation score-batch links do not match payload")

    descriptors = payload.get("vectors", [])
    if include_vectors:
        vectors = load_verified_vectors(
            connection,
            owner_id=run_id,
            descriptors=descriptors,
            expected_count=int(row["vector_count"]),
            link_table="recommendation_run_evidence_vectors",
            owner_column="run_id",
            artifact_label="recommendation evidence",
        )
        payload["vectors"] = vectors
    else:
        if not isinstance(descriptors, list) or any(
            not isinstance(descriptor, dict) for descriptor in descriptors
        ):
            raise ValueError("Recommendation evidence vector manifest is invalid")
        if len(descriptors) != int(row["vector_count"]):
            raise ValueError("Recommendation evidence vector count does not match")
    if isinstance(payload.get("pools"), Mapping):
        payload["pools"] = _resolve_pools(payload["pools"])
    result["decision"] = payload
    result["served_exposures"] = [
        dict(item)
        for item in connection.execute(
            "SELECT candidate_id,identity_hash,rank,score,propensity,presented_at," 
            "candidate_snapshot_json,snapshot_status "
            "FROM recommendation_evidence_exposures WHERE run_id=? ORDER BY rank",
            (run_id,),
        ).fetchall()
    ]
    result["events"] = [
        dict(item)
        for item in connection.execute(
            """
            SELECT e.event_key,e.revision,e.candidate_id,e.event_type,e.value,e.source,e.occurred_at
            FROM recommendation_evidence_events e
            WHERE e.run_id=?
               OR (
                   e.run_id IS NULL
                   AND (
                       EXISTS (
                           SELECT 1 FROM recommendation_evidence_events e2
                           WHERE e2.run_id=? AND e2.event_key=e.event_key
                       )
                       OR EXISTS (
                           SELECT 1 FROM recommendation_evidence_outcomes o2
                           WHERE o2.run_id=? AND o2.event_key=e.event_key
                       )
                       OR (
                           e.event_key GLOB 'undo-feedback:*'
                           AND (
                               EXISTS (
                                   SELECT 1 FROM recommendation_evidence_events ef
                                   WHERE ef.run_id=?
                                     AND ef.event_key='feedback:' || substr(e.event_key, 15)
                               )
                               OR EXISTS (
                                   SELECT 1 FROM recommendation_evidence_outcomes ofb
                                   WHERE ofb.run_id=?
                                     AND ofb.event_key='feedback:' || substr(e.event_key, 15)
                               )
                               OR (
                                   NOT EXISTS (
                                       SELECT 1 FROM recommendation_evidence_events ef_any
                                       WHERE ef_any.run_id IS NOT NULL
                                         AND ef_any.event_key='feedback:' || substr(e.event_key, 15)
                                   )
                                   AND NOT EXISTS (
                                       SELECT 1 FROM recommendation_evidence_outcomes ofb_any
                                       WHERE ofb_any.event_key='feedback:' || substr(e.event_key, 15)
                                   )
                                   AND (
                                       EXISTS (
                                           SELECT 1 FROM recommendation_evidence_exposures ex
                                           WHERE ex.run_id=? AND ex.candidate_id=e.candidate_id
                                       )
                                       OR EXISTS (
                                           SELECT 1 FROM recommendation_evidence_events ec
                                           WHERE ec.run_id=? AND ec.candidate_id=e.candidate_id
                                       )
                                       OR EXISTS (
                                           SELECT 1 FROM recommendation_evidence_outcomes oc
                                           WHERE oc.run_id=? AND oc.candidate_id=e.candidate_id
                                       )
                                   )
                               )
                           )
                       )
                   )
               )
            ORDER BY e.id
            """,
            (run_id, run_id, run_id, run_id, run_id, run_id, run_id, run_id),
        ).fetchall()
    ]
    result["outcomes"] = [
        dict(item)
        for item in connection.execute(
            "SELECT o.event_key,o.event_revision,o.candidate_id,o.rank,o.score,o.propensity,"
            "o.presented_at,o.visible_at,o.label,o.label_kind,o.confidence,o.attributed_at "
            "FROM recommendation_evidence_outcomes o "
            "WHERE o.run_id=? AND o.event_revision=MAX("
            "COALESCE((SELECT MAX(o2.event_revision) FROM recommendation_evidence_outcomes o2 "
            "WHERE o2.event_key=o.event_key),0),"
            "COALESCE((SELECT MAX(e.revision) FROM recommendation_evidence_events e "
            "WHERE e.event_key=o.event_key),0)"
            ") ORDER BY o.id",
            (run_id,),
        ).fetchall()
    ]
    return result


def replay_decision_evidence(record_or_decision: Mapping[str, Any]) -> dict[str, Any]:
    """Deterministically replay archived online stages without network calls."""

    from .discovery_slate import (
        DEFAULT_SLATE_SIZE,
        DEFAULT_WINDOW_SIZE,
        LEGACY_MAX_DISPLACEMENT,
        MAX_DISPLACEMENT,
        MAX_SCORE_SACRIFICE,
        POLICY_VERSION as SLATE_POLICY_VERSION,
        diversify_discovery_slate,
        empty_diagnostics as empty_slate_diagnostics,
    )
    from .exploration import epsilon_tail_explore, exploration_rng
    from .impression_fatigue import apply_impression_fatigue
    from .interaction_personalization import personalize_recommendations
    from .llm_reranker import (
        PAIRWISE_MAX_SCORE_GAP,
        apply_llm_rerank_adjustments,
        apply_llm_rerank_order,
        apply_pairwise_order_swaps,
    )

    decision, schema_version, vector_map = unwrap_replay_decision(
        record_or_decision,
        supported_schemas=SUPPORTED_EVIDENCE_SCHEMA_VERSIONS,
        artifact_label="recommendation evidence",
        key_by_entity_type=False,
    )

    interaction_profile = list(decision.get("interaction_profile") or [])
    interaction_ids = {
        int(event["candidate_id"])
        for event in interaction_profile
        if isinstance(event, Mapping) and event.get("candidate_id") is not None
    }
    interaction_vectors = {
        cid: vec for cid, vec in vector_map.items() if cid in interaction_ids
    }
    request_context = decision.get("request_context") or {}
    ranking_at_raw = request_context.get("ranking_at")
    ranking_at = (
        datetime.fromisoformat(str(ranking_at_raw))
        if isinstance(ranking_at_raw, str) and ranking_at_raw.strip()
        else None
    )

    policy = decision.get("policy") or {}
    policy_version = (
        str(policy.get("version") or "").strip()
        if isinstance(policy, Mapping)
        else ""
    )
    use_legacy_author_policy = (
        policy_version != POLICY_VERSION
        and (
            policy_version in _LEGACY_AUTHOR_POLICY_VERSIONS
            or policy_version.endswith(("-v1", "-v2"))
        )
    )
    use_legacy_explanation_policy = (
        policy_version != POLICY_VERSION
        and (
            policy_version in _LEGACY_DECISION_POLICY_VERSIONS
            or policy_version.endswith(("-v1", "-v2", "-v3"))
        )
    )
    use_v3_policy = (
        policy_version != POLICY_VERSION
        and not use_legacy_author_policy
        and (
            policy_version in _LEGACY_DECISION_POLICY_VERSIONS
            or policy_version.endswith("-v3")
        )
    )
    slate_policy = policy.get("discovery_slate") if isinstance(policy, Mapping) else {}
    slate_policy = slate_policy if isinstance(slate_policy, Mapping) else {}
    slate_policy_version = str(slate_policy.get("policy_version") or "").strip()
    use_legacy_slate = (
        slate_policy_version == "discovery-slate-v1"
        or (not slate_policy_version and use_legacy_author_policy)
    )
    use_v2_slate = (
        not use_legacy_slate
        and (
            slate_policy_version == "discovery-slate-v2"
            or (not slate_policy_version and use_v3_policy)
        )
    )
    use_v3_slate = (
        not use_legacy_slate
        and not use_v2_slate
        and slate_policy_version == "discovery-slate-v3"
    )
    is_pre_v4_slate = use_legacy_slate or use_v2_slate or use_v3_slate

    pools = decision.get("pools") or {}
    base_pool = [dict(item) for item in pools.get("base") or []]
    replayed_personalized, personalization_diag = personalize_recommendations(
        base_pool,
        interaction_profile,
        now=ranking_at,
        interaction_vectors=interaction_vectors,
        candidate_vectors=vector_map,
        legacy_author_keys=use_legacy_author_policy,
        legacy_v3_policy=use_v3_policy,
        **({"legacy_pre_clamp_delta": True} if use_legacy_explanation_policy else {}),
    )

    stage_inputs = decision.get("stage_inputs") if schema_version >= 2 else {}
    stage_inputs = stage_inputs if isinstance(stage_inputs, Mapping) else {}
    fatigue_stage = stage_inputs.get("impression_fatigue")
    fatigue_diag = {"applied": False, "adjusted_candidates": 0, "max_penalty": 0.0}
    if isinstance(fatigue_stage, Mapping):
        fatigue_cfg = fatigue_stage.get("settings") or {}
        if bool(fatigue_cfg.get("enabled", False)):
            raw_counts = fatigue_stage.get("visible_day_counts") or {}
            counts = {int(cid): int(days) for cid, days in raw_counts.items()}
            grace_raw = fatigue_cfg.get("grace_days")
            penalty_raw = fatigue_cfg.get("penalty_per_day")
            max_penalty_raw = fatigue_cfg.get("max_penalty")
            replayed_personalized, fatigue_diag = apply_impression_fatigue(
                replayed_personalized,
                counts,
                grace_days=(
                    int(settings.impression_fatigue_grace_days)
                    if grace_raw is None
                    else int(grace_raw)
                ),
                penalty_per_day=(
                    float(settings.impression_fatigue_penalty_per_day)
                    if penalty_raw is None
                    else float(penalty_raw)
                ),
                max_penalty=(
                    float(settings.impression_fatigue_max_penalty)
                    if max_penalty_raw is None
                    else float(max_penalty_raw)
                ),
            )

    exploration_enabled = bool(request_context.get("exploration_enabled", False))
    exploration_seed = request_context.get("exploration_seed")
    exploration_scope = request_context.get("exploration_scope")
    exploration_epsilon_raw = request_context.get("exploration_epsilon")
    exploration_stable_top_k_raw = request_context.get("exploration_stable_top_k")
    exploration_epsilon = (
        float(settings.exploration_epsilon)
        if exploration_epsilon_raw is None
        else float(exploration_epsilon_raw)
    )
    exploration_stable_top_k = (
        int(settings.exploration_stable_top_k)
        if exploration_stable_top_k_raw is None
        else int(exploration_stable_top_k_raw)
    )
    has_exploration_seed = isinstance(exploration_seed, str) and bool(exploration_seed.strip())
    has_exploration_scope = isinstance(exploration_scope, str) and bool(exploration_scope.strip())
    exploration_diag: dict[str, Any] = {
        "applied": False,
        "replayable": True,
        "reason": "disabled",
    }

    recommended = [
        item for item in replayed_personalized if item.get("status") == "recommended"
    ]
    llm_diag: dict[str, Any] = {"applied": False, "mode": "none"}
    if recommended:
        llm_stage = stage_inputs.get("llm_rerank")
        if isinstance(llm_stage, Mapping) and llm_stage.get("mode") in {
            "adjustments",
            "listwise",
            "pairwise",
        }:
            llm_cfg = llm_stage.get("settings") or {}
            top_k = int(llm_cfg.get("top_k", settings.llm_rerank_top_k))
            max_delta = float(llm_cfg.get("max_delta", settings.llm_rerank_max_delta))
            if llm_stage.get("mode") == "adjustments":
                recommended, llm_diag = apply_llm_rerank_adjustments(
                    recommended,
                    list(llm_stage.get("adjustments") or []),
                    top_k=top_k,
                    max_delta=max_delta,
                    **({"legacy_explanations": True} if use_legacy_explanation_policy else {}),
                )
            elif llm_stage.get("mode") == "listwise":
                recommended, llm_diag = apply_llm_rerank_order(
                    recommended,
                    list(llm_stage.get("rankings") or []),
                    top_k=top_k,
                    max_nudge=max_delta,
                    **({"legacy_explanations": True} if use_legacy_explanation_policy else {}),
                )
            elif llm_stage.get("mode") == "pairwise":
                raw_gap = (llm_stage.get("diagnostics") or {}).get(
                    "max_score_gap", PAIRWISE_MAX_SCORE_GAP
                )
                try:
                    pairwise_gap = max(0.0, min(PAIRWISE_MAX_SCORE_GAP, float(raw_gap)))
                except (TypeError, ValueError, OverflowError):
                    pairwise_gap = PAIRWISE_MAX_SCORE_GAP
                recommended, llm_diag = apply_pairwise_order_swaps(
                    recommended,
                    list(llm_stage.get("pairwise_swaps") or []),
                    expected_head_ids=list(
                        llm_stage.get("pairwise_expected_head_ids") or []
                    ),
                    top_k=top_k,
                    max_score_gap=pairwise_gap,
                )
                archived_diagnostics = llm_stage.get("diagnostics") or {}
                if isinstance(archived_diagnostics, Mapping) and not bool(
                    archived_diagnostics.get("applied", False)
                ):
                    llm_diag = {
                        **llm_diag,
                        "applied": False,
                        "mode": "pairwise",
                        "reason": str(
                            archived_diagnostics.get("reason") or "pairwise_no_op"
                        ),
                    }
        if slate_policy.get("reason") == "digest_review":
            slate_diag = empty_slate_diagnostics(
                "digest_review",
                policy_version=(
                    "discovery-slate-v1"
                    if use_legacy_slate
                    else "discovery-slate-v2"
                    if use_v2_slate
                    else "discovery-slate-v3"
                    if use_v3_slate
                    else SLATE_POLICY_VERSION
                ),
            )
            exploration_diag = {
                "applied": False,
                "replayable": True,
                "reason": "digest_review",
            }
            replayed_final = recommended + [
                item for item in replayed_personalized if item.get("status") != "recommended"
            ]
        else:
            configured_slate_size = (
                int(slate_policy["slate_size"])
                if "slate_size" in slate_policy and int(slate_policy["slate_size"]) > 0
                else (DEFAULT_SLATE_SIZE if is_pre_v4_slate else None)
            )
            default_max_displacement = (
                LEGACY_MAX_DISPLACEMENT if is_pre_v4_slate else MAX_DISPLACEMENT
            )
            diversified, slate_diag = diversify_discovery_slate(
                recommended,
                vector_map,
                slate_size=configured_slate_size,
                window_size=int(slate_policy.get("window_size", DEFAULT_WINDOW_SIZE)),
                max_displacement=int(
                    slate_policy.get("max_displacement", default_max_displacement)
                ),
                max_score_sacrifice=float(
                    slate_policy.get("max_score_sacrifice", MAX_SCORE_SACRIFICE)
                ),
                legacy_author_keys=use_legacy_slate,
                v2_author_keys=use_v2_slate,
                v3_slate_policy=use_v3_slate,
            )
            if exploration_enabled:
                if has_exploration_seed and has_exploration_scope:
                    diversified = epsilon_tail_explore(
                        diversified,
                        epsilon=exploration_epsilon,
                        stable_top_k=exploration_stable_top_k,
                        rng=exploration_rng(exploration_scope, exploration_seed),
                    )
                    exploration_diag = {
                        "applied": True,
                        "replayable": True,
                        "reason": "applied",
                    }
                else:
                    exploration_diag = {
                        "applied": False,
                        "replayable": False,
                        "reason": "missing_seed_or_scope",
                    }
            replayed_final = diversified + [
                item for item in replayed_personalized if item.get("status") != "recommended"
            ]
    else:
        slate_diag = empty_slate_diagnostics(
            "no_recommended_candidates",
            policy_version=(
                "discovery-slate-v1"
                if use_legacy_slate
                else "discovery-slate-v2"
                if use_v2_slate
                else "discovery-slate-v3"
                if use_v3_slate
                else SLATE_POLICY_VERSION
            ),
        )
        if exploration_enabled:
            exploration_diag = {
                "applied": False,
                "replayable": True,
                "reason": "no_recommended_candidates",
            }
        replayed_final = list(replayed_personalized)

    req_status = request_context.get("status")
    req_limit = request_context.get("limit")
    req_offset = int(request_context.get("offset") or 0)
    req_recommended_limit = request_context.get("recommended_limit")
    if req_recommended_limit is not None and req_status is None and req_offset == 0:
        rec_only = [item for item in replayed_final if item.get("status") == "recommended"]
        rem = [
            item
            for item in replayed_final
            if item.get("status") in {"saved", "imported", "new"}
        ]
        replayed_served = rec_only[: max(0, int(req_recommended_limit))] + rem
    else:
        start = max(0, req_offset)
        end = None if req_limit is None else start + max(0, int(req_limit))
        replayed_served = replayed_final[start:end]

    archived_personalized = _resolve_stage_pool(
        base_pool, list(pools.get("personalized") or [])
    )
    archived_final = _resolve_stage_pool(
        base_pool, list(pools.get("final") or [])
    )

    def _propensity_matches(left: Any, right: Any) -> bool:
        if left is None and right is None:
            return True
        if left is None or right is None:
            return False
        return math.isclose(float(left), float(right), rel_tol=1e-9, abs_tol=1e-12)

    def _pool_parity(replayed_items: list[dict[str, Any]], archived_items: list[Mapping[str, Any]]):
        ids_match = [int(i["id"]) for i in replayed_items] == [
            int(i["id"]) for i in archived_items
        ]
        if len(replayed_items) == len(archived_items) and ids_match:
            drifts = [
                abs(float(r.get("score") or 0.0) - float(a.get("score") or 0.0))
                for r, a in zip(replayed_items, archived_items)
            ]
            max_drift = round(max(drifts, default=0.0), 6)
        else:
            max_drift = float("inf")
        scores_match = ids_match and max_drift == 0.0
        explanations_match = ids_match and [
            list(r.get("explanation") or []) for r in replayed_items
        ] == [list(a.get("explanation") or []) for a in archived_items]
        fatigue_match = ids_match and (
            schema_version < 2
            or [r.get("fatigue_penalty") for r in replayed_items]
            == [a.get("fatigue_penalty") for a in archived_items]
        )
        propensities_match = ids_match and all(
            _propensity_matches(r.get("propensity"), a.get("propensity"))
            for r, a in zip(replayed_items, archived_items)
        )
        return ids_match, scores_match, explanations_match, fatigue_match, propensities_match, max_drift

    p_ids, p_scores, p_exp, p_fat, _p_prop, p_drift = _pool_parity(
        replayed_personalized, archived_personalized
    )
    f_ids, f_scores, f_exp, f_fat, f_prop, f_drift = _pool_parity(
        replayed_final, archived_final
    )
    final_propensities_match = f_prop if exploration_enabled else True
    max_score_drift = max(p_drift, f_drift)
    verification = {
        "personalized_ids_match": p_ids,
        "personalized_scores_match": p_scores,
        "personalized_explanations_match": p_exp,
        "personalized_fatigue_penalties_match": p_fat,
        "final_ids_match": f_ids,
        "final_scores_match": f_scores,
        "final_explanations_match": f_exp,
        "final_fatigue_penalties_match": f_fat,
        "final_propensities_match": final_propensities_match,
        "max_personalized_score_drift": p_drift,
        "max_final_score_drift": f_drift,
        "max_score_drift": max_score_drift,
        "matches_archived": (
            p_ids
            and p_scores
            and p_exp
            and p_fat
            and f_ids
            and f_scores
            and f_exp
            and f_fat
            and final_propensities_match
            and max_score_drift == 0.0
        ),
    }
    return {
        "schema_version": schema_version,
        "pools": {
            "personalized": replayed_personalized,
            "final": replayed_final,
            "served": replayed_served,
        },
        "diagnostics": {
            "personalization": personalization_diag,
            "impression_fatigue": fatigue_diag,
            "discovery_slate": slate_diag,
            "llm_rerank": {
                k: v for k, v in llm_diag.items() if k not in {"adjustments", "rankings"}
            },
            "exploration": exploration_diag,
        },
        "verification": verification,
    }


def verify_decision_evidence_replay(record_or_decision: Mapping[str, Any]) -> dict[str, Any]:
    """Return replay parity diagnostics for a loaded decision-evidence archive."""

    return replay_decision_evidence(record_or_decision)["verification"]


def next_recommendation_evidence_revision(connection, event_key: str) -> int:
    """Return the next monotonically increasing revision across archived events and outcomes."""

    return int(
        connection.execute(
            "SELECT MAX("
            "COALESCE((SELECT MAX(revision) FROM recommendation_evidence_events WHERE event_key=?),0),"
            "COALESCE((SELECT MAX(event_revision) FROM recommendation_evidence_outcomes WHERE event_key=?),0)"
            ")+1 AS revision",
            (event_key, event_key),
        ).fetchone()["revision"]
    )


def archive_recommendation_event(
    connection,
    *,
    event_key: str,
    run_id: str | None,
    candidate_id: int,
    event_type: str,
    value: float | None,
    source: str,
    occurred_at: str,
) -> int | None:
    """Append a run-linked or superseding unlinked event revision without mutable-catalog references.

    Unlinked (``run_id=None``) revisions are only appended when ``event_key``
    already has archived evidence so superseded or retracted outcomes can still
    be hidden during replay even after a run reaches ``MAX_ARCHIVED_EVENTS_PER_RUN``.
    Those unlinked revisions intentionally bypass the per-run event cap and are
    bounded by the global ``MAX_STORED_EVIDENCE_BYTES`` storage quota.
    """

    if not run_id:
        # Unlinked retraction/superseding revisions and unlinked undo-feedback
        # events are not tied to one run_id; they bypass MAX_ARCHIVED_EVENTS_PER_RUN
        # and rely on _budget_allows below when prior archived run evidence exists.
        has_prior_evidence = (
            connection.execute(
                "SELECT 1 FROM recommendation_evidence_events WHERE event_key=? LIMIT 1",
                (event_key,),
            ).fetchone()
            is not None
            or connection.execute(
                "SELECT 1 FROM recommendation_evidence_outcomes WHERE event_key=? LIMIT 1",
                (event_key,),
            ).fetchone()
            is not None
        )
        if not has_prior_evidence and event_key.startswith("undo-feedback:"):
            target_feedback_key = "feedback:" + event_key[len("undo-feedback:") :]
            has_prior_evidence = (
                connection.execute(
                    "SELECT 1 FROM recommendation_evidence_events "
                    "WHERE event_key=? OR (candidate_id=? AND run_id IS NOT NULL) LIMIT 1",
                    (target_feedback_key, int(candidate_id)),
                ).fetchone()
                is not None
                or connection.execute(
                    "SELECT 1 FROM recommendation_evidence_outcomes "
                    "WHERE event_key=? OR candidate_id=? LIMIT 1",
                    (target_feedback_key, int(candidate_id)),
                ).fetchone()
                is not None
                or connection.execute(
                    "SELECT 1 FROM recommendation_evidence_exposures "
                    "WHERE candidate_id=? LIMIT 1",
                    (int(candidate_id),),
                ).fetchone()
                is not None
            )
        if not has_prior_evidence:
            return None
    else:
        count = connection.execute(
            "SELECT COUNT(*) count FROM recommendation_evidence_events WHERE run_id=?",
            (run_id,),
        ).fetchone()["count"]
        if int(count) >= MAX_ARCHIVED_EVENTS_PER_RUN:
            LOGGER.warning("Recommendation evidence event cap exceeded")
            return None
    estimated_bytes = (
        128
        + len(event_key.encode("utf-8"))
        + len(event_type.encode("utf-8"))
        + len(source.encode("utf-8"))
        + len(occurred_at.encode("utf-8"))
    )
    if not _budget_allows(connection, estimated_bytes, exclude_run_ids=(run_id,)):
        LOGGER.warning("Recommendation evidence storage quota reached for events")
        return None
    revision = next_recommendation_evidence_revision(connection, event_key)
    try:
        connection.execute(
            "INSERT INTO recommendation_evidence_events("
            "event_key,revision,run_id,candidate_id,event_type,value,source,occurred_at) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (
                event_key,
                revision,
                run_id,
                candidate_id,
                event_type,
                value,
                source,
                occurred_at,
            ),
        )
        return revision
    except Exception:
        LOGGER.warning("Could not archive a recommendation event")
        return None


def retract_recommendation_outcome_evidence(
    connection,
    *,
    candidate_id: int,
    event_type: str,
    source: str,
    occurred_at: str,
    event_key: str | None = None,
    label_kinds: Sequence[str] = ("explicit_feedback",),
) -> int:
    """Append retraction revisions so replay hides retracted curation outcomes without deleting rows."""

    normalized_kinds = tuple(dict.fromkeys(str(kind) for kind in label_kinds if kind))
    if not normalized_kinds:
        return 0
    kind_placeholders = ",".join("?" for _ in normalized_kinds)
    params: tuple[Any, ...]
    if event_key is not None:
        where_clause = f"o.event_key=? AND o.label_kind IN ({kind_placeholders})"
        params = (event_key, *normalized_kinds)
    else:
        where_clause = f"o.candidate_id=? AND o.label_kind IN ({kind_placeholders})"
        params = (int(candidate_id), *normalized_kinds)
    active_keys = [
        str(item["event_key"])
        for item in connection.execute(
            "SELECT DISTINCT o.event_key FROM recommendation_evidence_outcomes o "
            f"WHERE {where_clause} AND o.event_revision=MAX("
            "COALESCE((SELECT MAX(o2.event_revision) FROM recommendation_evidence_outcomes o2 "
            "WHERE o2.event_key=o.event_key),0),"
            "COALESCE((SELECT MAX(e.revision) FROM recommendation_evidence_events e "
            "WHERE e.event_key=o.event_key),0)"
            ") ORDER BY o.id",
            params,
        ).fetchall()
    ]
    retracted = 0
    for key in active_keys:
        if (
            archive_recommendation_event(
                connection,
                event_key=key,
                run_id=None,
                candidate_id=int(candidate_id),
                event_type=event_type,
                value=None,
                source=source,
                occurred_at=occurred_at,
            )
            is not None
        ):
            retracted += 1
    return retracted


def archive_recommendation_outcome(
    connection,
    *,
    event_key: str,
    event_revision: int,
    candidate_id: int,
    impression: Mapping[str, Any],
    label: float,
    label_kind: str,
    confidence: float,
    attributed_at: str,
) -> bool:
    """Append the impression state attached to a newly captured outcome."""

    try:
        run_id = str(impression["run_id"])
        count = connection.execute(
            "SELECT COUNT(*) count FROM recommendation_evidence_outcomes WHERE run_id=?",
            (run_id,),
        ).fetchone()["count"]
        if int(count) >= MAX_ARCHIVED_OUTCOMES_PER_RUN:
            LOGGER.warning("Recommendation evidence outcome cap exceeded")
            return False
        visible = connection.execute(
            "SELECT MIN(occurred_at) visible_at FROM recommendation_evidence_events "
            "WHERE run_id=? AND candidate_id=? AND event_type='visible'",
            (run_id, candidate_id),
        ).fetchone()
        event_key_bytes = len(event_key.encode("utf-8"))
        label_kind_bytes = len(str(label_kind).encode("utf-8"))
        presented_at = str(impression["presented_at"])
        attributed_bytes = len(attributed_at.encode("utf-8"))
        presented_bytes = len(presented_at.encode("utf-8"))
        visible_bytes = len(str(visible["visible_at"]).encode("utf-8")) if visible and visible["visible_at"] else 0
        if not _budget_allows(
            connection,
            192 + event_key_bytes + label_kind_bytes + presented_bytes + attributed_bytes + visible_bytes,
            exclude_run_ids=(run_id,),
        ):
            LOGGER.warning("Recommendation evidence storage quota reached for outcomes")
            return False
        connection.execute(
            "INSERT INTO recommendation_evidence_outcomes(" 
            "run_id,event_key,event_revision,candidate_id,rank,score,propensity," 
            "presented_at,visible_at,label,label_kind,confidence,attributed_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                run_id,
                event_key,
                event_revision,
                candidate_id,
                int(impression["rank"]),
                float(impression["score"]),
                float(impression["propensity"]),
                presented_at,
                visible["visible_at"] if visible else None,
                float(label),
                str(label_kind),
                float(confidence),
                attributed_at,
            ),
        )
        return True
    except Exception:
        LOGGER.warning("Could not archive a recommendation outcome")
        return False


# Backward-compatible alias kept while `shelf_evidence_index` owns the indexing layer.
_candidate_has_shelf_evidence = candidate_has_shelf_evidence


def _iter_live_candidate_identities(connection, existing_tables: set[str], cols_fn):
    """Stream live candidate identity projections without `.fetchall()`."""

    if "candidates" not in existing_tables:
        return
    cand_cols = cols_fn("candidates")
    has_quality = "candidate_quality" in existing_tables
    quality_cols = cols_fn("candidate_quality") if has_quality else set()
    source_url_expr = "c.source_url" if "source_url" in cand_cols else "''"
    score_batch_expr = "c.score_batch_id" if "score_batch_id" in cand_cols else "NULL"
    c_isbn13_expr = "c.isbn13" if "isbn13" in cand_cols else "''"
    c_isbn10_expr = "c.isbn10" if "isbn10" in cand_cols else "''"
    explanation_expr = "c.explanation" if "explanation" in cand_cols else "'[]'"
    quality_projection = candidate_quality_identity_projection(
        available_columns=quality_cols,
        has_quality_table=has_quality,
        missing_verified_expr="NULL",
        missing_status_expr="NULL",
    )
    join_clause = (
        "LEFT JOIN candidate_quality q ON q.candidate_id=c.id"
        if has_quality
        else ""
    )
    cand_cursor = connection.execute(
        f"SELECT c.id, c.title, c.author, {source_url_expr} AS source_url, "
        f"{score_batch_expr} AS score_batch_id, "
        f"{c_isbn13_expr} AS isbn13, {c_isbn10_expr} AS isbn10, "
        f"{explanation_expr} AS explanation, "
        f"{quality_projection} "
        f"FROM candidates c {join_clause}"
    )
    col_names = [desc[0] for desc in cand_cursor.description]
    for crow in cand_cursor:
        yield (
            dict(crow)
            if isinstance(crow, Mapping)
            else dict(zip(col_names, crow))
        )


_archive_snapshot_identity_row = archive_snapshot_identity_row


def _refresh_candidate_shelf_explanations(
    connection,
    matched_candidates: Sequence[Mapping[str, Any]],
) -> bool:
    """Clear or refresh stale to-read shelf explanations on live candidate rows."""

    evidenced = [cdict for cdict in matched_candidates if _candidate_has_shelf_evidence(cdict)]
    if not evidenced:
        return False
    from .identity import AsymmetricIdentityLookup

    has_shelf_table = (
        connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='goodreads_shelf_items'"
        ).fetchone()
        is not None
    )
    provider_rows: dict[str, list[dict[str, Any]]] = {}
    if has_shelf_table:
        shelf_cols = {
            str(col[1])
            for col in connection.execute("PRAGMA table_info(goodreads_shelf_items)").fetchall()
        }
        source_expr = "source" if "source" in shelf_cols else "'goodreads_csv' AS source"
        add_authors_expr = (
            "additional_authors"
            if "additional_authors" in shelf_cols
            else "'' AS additional_authors"
        )
        ol_shelf_expr = (
            "openlibrary_work_id"
            if "openlibrary_work_id" in shelf_cols
            else "'' AS openlibrary_work_id"
        )
        for srow in connection.execute(
            f"SELECT {source_expr}, title, author, {add_authors_expr}, isbn, {ol_shelf_expr} "
            "FROM goodreads_shelf_items WHERE shelf='to-read'"
        ).fetchall():
            sdict = dict(srow)
            provider = to_read_shelf_provider(sdict.get("source"))
            provider_rows.setdefault(provider, []).append(sdict)
    provider_lookups = {
        provider: AsymmetricIdentityLookup.from_rows(items)
        for provider, items in provider_rows.items()
    }
    changed = False
    for cdict in evidenced:
        raw_explanation = cdict.get("explanation")
        parsed_explanation: list[Any] | None = None
        if isinstance(raw_explanation, str):
            try:
                decoded = json.loads(raw_explanation)
                if isinstance(decoded, list):
                    parsed_explanation = decoded
            except (TypeError, ValueError):
                parsed_explanation = None
        elif isinstance(raw_explanation, list):
            parsed_explanation = list(raw_explanation)
        if parsed_explanation is None:
            continue
        remaining_providers = [
            provider
            for provider, lookup in provider_lookups.items()
            if lookup.matches(cdict)
        ]
        replacement = (
            format_to_read_shelf_explanation(remaining_providers)
            if remaining_providers
            else None
        )
        updated_explanation: list[Any] = []
        inserted_replacement = False
        for entry in parsed_explanation:
            if entry in TO_READ_SHELF_EXPLANATIONS:
                if replacement is not None and not inserted_replacement:
                    updated_explanation.append(replacement)
                    inserted_replacement = True
                continue
            updated_explanation.append(entry)
        if updated_explanation != parsed_explanation:
            connection.execute(
                "UPDATE candidates SET explanation=?, score_batch_id=NULL WHERE id=?",
                (json.dumps(updated_explanation), int(cdict["id"])),
            )
            changed = True
    return changed


def _schedule_rescore_if_needed(connection) -> None:
    """Queue a deduped background score job when scorable candidates exist."""

    has_jobs_table = (
        connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='jobs'"
        ).fetchone()
        is not None
    )
    if not has_jobs_table:
        return
    has_candidates = (
        connection.execute(
            "SELECT 1 FROM candidates WHERE status IN ('new', 'recommended', 'maybe_later') LIMIT 1"
        ).fetchone()
        is not None
    )
    if not has_candidates:
        return
    from .rebuild_scheduling import schedule_eager_rescore_if_needed

    schedule_eager_rescore_if_needed(connection=connection)


# Counts erasures so evidence captured before one is never written after it.
# One engine process owns the databases, so this needs no persistence.
_erasure_count = 0


def evidence_erasure_count() -> int:
    return _erasure_count


def purge_recommendation_evidence(
    connection,
    *,
    candidate_ids: Iterable[int] = (),
    read_ids: Iterable[int] = (),
    run_ids: Iterable[str] = (),
    shelf_items: Iterable[Mapping[str, Any]] = (),
    clear_scoring_batches: bool = False,
    clear_all_evidence: bool = False,
    preserve_runs: bool | None = None,
) -> dict[str, int]:
    """Explicitly erase archived and live evidence for selected identities.

    Candidate purge removes every run snapshot that contained that candidate,
    because its title, text, and vectors may also appear in shared pool
    artifacts. It also removes every scoring batch that scored that candidate.
    Read purge removes every scoring batch whose captured history included a
    read ID, every pre-promotion scoring batch that recorded a Goodreads shelf
    boost for that read's identity, and every served run with an attributed
    outcome for that read. `shelf_items` removes scoring batches, run replay
    snapshots, and shelf-boosted exposure snapshots that recorded shelf boosts
    or shelf-derived explanations for deleted shelf items while preserving
    served `recommendation_runs`, impressions, outcomes, events, and user
    feedback rows (unless `preserve_runs=False` is explicitly passed).
    `clear_scoring_batches=True` removes every scorer batch, including one
    without candidate or read-reference rows. Whole-profile history reset
    should use `clear_all_evidence=True` to also remove run snapshots, archived
    events/outcomes/exposures, and live `recommendation_events` while
    preserving user `feedback` curation rows. Callers delete live
    library/profile rows (and `feedback`, if shortlist or dismissed curation is
    also being reset) in the same outer transaction.
    """

    global _erasure_count
    _erasure_count += 1
    candidates = sorted({int(item) for item in candidate_ids if int(item) > 0})
    reads = sorted({int(item) for item in read_ids if int(item) > 0})
    explicit_runs = {str(item) for item in run_ids if item}
    selected_runs = set(explicit_runs)
    shelf_rows = [dict(item) for item in shelf_items if isinstance(item, Mapping)]
    should_preserve_runs = (
        (
            bool(shelf_rows)
            and not candidates
            and not reads
            and not explicit_runs
            and not clear_scoring_batches
            and not clear_all_evidence
        )
        if preserve_runs is None
        else bool(preserve_runs)
    )
    if (
        not candidates
        and not reads
        and not selected_runs
        and not shelf_rows
        and not clear_scoring_batches
        and not clear_all_evidence
    ):
        raise ValueError(
            "Candidate IDs, read IDs, run IDs, shelf items, "
            "or clear_scoring_batches are required"
        )

    existing_tables = {
        str(row[0])
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    }
    column_cache: dict[str, set[str]] = {}

    def _cols(table_name: str) -> set[str]:
        if table_name not in existing_tables:
            return set()
        cached = column_cache.get(table_name)
        if cached is None:
            cached = _sqlite_table_columns(connection, table_name)
            column_cache[table_name] = cached
        return cached

    if clear_all_evidence:
        if "recommendation_runs" in existing_tables:
            selected_runs.update(
                str(row[0])
                for row in connection.execute("SELECT id FROM recommendation_runs")
                if row[0]
            )
        clear_scoring_batches = True
    marks = ",".join("?" for _ in candidates)
    if candidates:
        cand_run_tables = [
            table
            for table in (
                "recommendation_run_evidence_candidates",
                "recommendation_evidence_exposures",
                "recommendation_impressions",
            )
            if table in existing_tables
        ]
        if cand_run_tables:
            union_sql = " UNION ".join(
                f"SELECT run_id FROM {table} WHERE candidate_id IN ({marks})"
                for table in cand_run_tables
            )
            selected_runs.update(
                str(row[0])
                for row in connection.execute(
                    union_sql, tuple(candidates) * len(cand_run_tables)
                )
                if row[0]
            )
    read_event_keys: list[str] = []
    if reads:
        event_tables = [
            table
            for table in (
                "recommendation_events",
                "recommendation_evidence_events",
                "recommendation_evidence_outcomes",
            )
            if table in existing_tables
        ]
        key_set = {f"read:{read_id:08d}" for read_id in reads}
        if event_tables:
            for start in range(0, len(reads), 100):
                batch = reads[start : start + 100]
                glob_clauses = " OR ".join(
                    "event_key GLOB ? OR event_key GLOB ? OR event_key GLOB ?"
                    for _ in batch
                )
                patterns: list[str] = []
                for read_id in batch:
                    patterns.append(f"read:{read_id:08d}:*")
                    patterns.append(f"manual-read:*:{read_id:08d}")
                    patterns.append(f"attribution:read:{read_id:08d}:*")
                for table in event_tables:
                    if "event_key" not in _cols(table):
                        continue
                    for row in connection.execute(
                        f"SELECT DISTINCT event_key FROM {table} WHERE {glob_clauses}",
                        patterns,
                    ):
                        if row[0]:
                            key_set.add(str(row[0]))
        read_event_keys = sorted(key_set)
        if (
            "recommendation_outcomes" in existing_tables
            and "recommendation_impressions" in existing_tables
        ):
            for start in range(0, len(reads), 400):
                batch = reads[start : start + 400]
                read_marks = ",".join("?" for _ in batch)
                for row in connection.execute(
                    "SELECT i.run_id FROM recommendation_outcomes o "
                    "JOIN recommendation_impressions i ON i.id=o.impression_id "
                    f"WHERE o.read_id IN ({read_marks})",
                    batch,
                ):
                    if row[0]:
                        selected_runs.add(str(row[0]))
        run_event_tables = [
            table
            for table in event_tables
            if "run_id" in _cols(table) and "event_key" in _cols(table)
        ]
        if run_event_tables:
            for start in range(0, len(read_event_keys), 300):
                batch = read_event_keys[start : start + 300]
                event_marks = ",".join("?" for _ in batch)
                union_sql = " UNION ".join(
                    f"SELECT run_id FROM {table} WHERE event_key IN ({event_marks})"
                    for table in run_event_tables
                )
                for row in connection.execute(
                    union_sql, tuple(batch) * len(run_event_tables)
                ):
                    if row[0]:
                        selected_runs.add(str(row[0]))

    scoring_batch_ids: set[str] = set()
    tainted_shelf_exposures: set[tuple[str, int]] = set()
    shelf_explanation_cleared = False
    if shelf_rows and not clear_all_evidence:
        from .identity import AsymmetricIdentityLookup

        rows_by_scope: dict[str | None, list[dict[str, Any]]] = {}
        for srow in shelf_rows:
            raw_scope = (
                srow.get("shelf_provider")
                if "shelf_provider" in srow
                else srow.get("source")
            )
            scope = shelf_provider_for_source(raw_scope)
            rows_by_scope.setdefault(scope, []).append(srow)

        lookup_scopes: list[tuple[str | None, AsymmetricIdentityLookup]] = []
        for scope, sgroup in rows_by_scope.items():
            lookup = AsymmetricIdentityLookup.from_rows(sgroup)
            if lookup:
                lookup_scopes.append((scope, lookup))

        if lookup_scopes:
            matched_cids_by_scope: dict[str | None, set[int]] = {
                scope: set() for scope, _ in lookup_scopes
            }
            newly_matched_cids_by_scope: dict[str | None, set[int]] = {
                scope: set() for scope, _ in lookup_scopes
            }
            live_matched_shelf_candidates: list[dict[str, Any]] = []

            for cdict in _iter_live_candidate_identities(
                connection, existing_tables, _cols
            ):
                cid = int(cdict["id"])
                cand_provs: frozenset[str] | None = None
                matched_live_any_scope = False
                for scope, shelf_lookup in lookup_scopes:
                    if shelf_lookup.matches(cdict):
                        matched_live_any_scope = True
                        matched_cids_by_scope[scope].add(cid)
                        if cdict.get("score_batch_id"):
                            if cand_provs is None:
                                cand_provs = snapshot_shelf_providers(cdict)
                            if providers_match_filter(cand_provs, scope):
                                scoring_batch_ids.add(str(cdict["score_batch_id"]))
                if matched_live_any_scope:
                    live_matched_shelf_candidates.append(cdict)

            if live_matched_shelf_candidates:
                shelf_explanation_cleared = _refresh_candidate_shelf_explanations(
                    connection, live_matched_shelf_candidates
                )

            encoded_by_scope: dict[str | None, tuple[list[str], list[str], tuple[str, ...] | None]] = {}
            for scope, shelf_lookup in lookup_scopes:
                any_enc = sorted(
                    encode_shelf_match_key(key) for key in shelf_lookup.any_match_keys
                )
                exact_enc = sorted(
                    encode_shelf_match_key(key) for key in shelf_lookup.exact_match_keys
                )
                prov_filter = None if scope is None else (scope, ANY_SHELF_PROVIDER)
                encoded_by_scope[scope] = (any_enc, exact_enc, prov_filter)

            has_batch_match_table = (
                "scoring_batch_shelf_matches" in existing_tables
                and "shelf_provider" in _cols("scoring_batch_shelf_matches")
            )
            if has_batch_match_table:
                for scope, _shelf_lookup in lookup_scopes:
                    any_enc, exact_enc, prov_filter = encoded_by_scope[scope]
                    initial_cand_encoded = sorted(
                        encode_shelf_candidate_key(cid)
                        for cid in matched_cids_by_scope[scope]
                    )
                    for kind, keys in (
                        ("exact", any_enc),
                        ("prefix", exact_enc),
                        ("candidate", initial_cand_encoded),
                    ):
                        if not keys:
                            continue
                        found_batches, found_cids = query_scoring_batch_shelf_matches(
                            connection,
                            key_kind=kind,
                            encoded_keys=keys,
                            providers=prov_filter,
                        )
                        scoring_batch_ids.update(found_batches)
                        newly_matched_cids_by_scope[scope].update(
                            found_cids - matched_cids_by_scope[scope]
                        )

            if "scoring_batches" in existing_tables:
                batch_cols = _cols("scoring_batches")
                if not has_batch_match_table or "shelf_evidence_indexed" not in batch_cols:
                    batch_fallback_sql = (
                        "SELECT id, payload_encoding, payload FROM scoring_batches "
                        "WHERE capture_status='complete'"
                    )
                else:
                    batch_fallback_sql = (
                        "SELECT id, payload_encoding, payload FROM scoring_batches "
                        "WHERE shelf_evidence_indexed=0 AND capture_status='complete'"
                    )
                known_cids_by_scope = {
                    scope: matched_cids_by_scope[scope] | newly_matched_cids_by_scope[scope]
                    for scope, _ in lookup_scopes
                }
                for brow in connection.execute(batch_fallback_sql):
                    bid = str(brow[0])
                    bpayload = read_zlib_json_mapping(brow[1], brow[2])
                    if bpayload is None:
                        continue
                    providers_by_cid = batch_shelf_providers_by_candidate(bpayload)
                    inputs_by_cid: dict[int, Mapping[str, Any]] = {}
                    if providers_by_cid:
                        for cinput in bpayload.get("candidate_inputs") or ():
                            if isinstance(cinput, Mapping):
                                cid = snapshot_candidate_id(cinput)
                                if cid is not None and cid in providers_by_cid:
                                    inputs_by_cid[cid] = cinput
                        for cout in bpayload.get("candidate_outputs") or ():
                            if isinstance(cout, Mapping):
                                cid = snapshot_candidate_id(cout)
                                if (
                                    cid is not None
                                    and cid in providers_by_cid
                                    and cid not in inputs_by_cid
                                ):
                                    inputs_by_cid[cid] = cout
                        for cid, item_provs in providers_by_cid.items():
                            csnap = inputs_by_cid.get(cid)
                            csnap_identity = (
                                _archive_snapshot_identity_row(csnap)
                                if csnap is not None
                                else None
                            )
                            for scope, shelf_lookup in lookup_scopes:
                                if not providers_match_filter(item_provs, scope):
                                    continue
                                if cid in known_cids_by_scope[scope] or (
                                    csnap_identity is not None
                                    and shelf_lookup.matches(csnap_identity)
                                ):
                                    scoring_batch_ids.add(bid)
                                    if cid > 0 and cid not in matched_cids_by_scope[scope]:
                                        newly_matched_cids_by_scope[scope].add(cid)
                                        known_cids_by_scope[scope].add(cid)
                    for cout in bpayload.get("candidate_outputs") or ():
                        if (
                            isinstance(cout, Mapping)
                            and snapshot_candidate_id(cout) is None
                        ):
                            out_provs = snapshot_shelf_providers(cout)
                            if not out_provs:
                                continue
                            cout_identity = _archive_snapshot_identity_row(cout)
                            for scope, shelf_lookup in lookup_scopes:
                                if providers_match_filter(
                                    out_provs, scope
                                ) and shelf_lookup.matches(cout_identity):
                                    scoring_batch_ids.add(bid)

            for scope, _shelf_lookup in lookup_scopes:
                newly_cids = newly_matched_cids_by_scope[scope]
                if not newly_cids:
                    continue
                matched_cids_by_scope[scope].update(newly_cids)
                if has_batch_match_table:
                    _, _, prov_filter = encoded_by_scope[scope]
                    followup_cand_encoded = sorted(
                        encode_shelf_candidate_key(cid) for cid in newly_cids
                    )
                    followup_batches, _ = query_scoring_batch_shelf_matches(
                        connection,
                        key_kind="candidate",
                        encoded_keys=followup_cand_encoded,
                        providers=prov_filter,
                    )
                    scoring_batch_ids.update(followup_batches)

            has_exposure_match_table = (
                "recommendation_exposure_shelf_matches" in existing_tables
                and "shelf_provider" in _cols("recommendation_exposure_shelf_matches")
            )
            if has_exposure_match_table:
                for scope, _shelf_lookup in lookup_scopes:
                    any_enc, exact_enc, prov_filter = encoded_by_scope[scope]
                    cand_enc = sorted(
                        encode_shelf_candidate_key(cid)
                        for cid in matched_cids_by_scope[scope]
                    )
                    for kind, keys in (
                        ("exact", any_enc),
                        ("prefix", exact_enc),
                        ("candidate", cand_enc),
                    ):
                        if not keys:
                            continue
                        exp_runs, exp_pairs, exp_cids = query_exposure_shelf_matches(
                            connection,
                            key_kind=kind,
                            encoded_keys=keys,
                            providers=prov_filter,
                        )
                        selected_runs.update(exp_runs)
                        tainted_shelf_exposures.update(exp_pairs)
                        matched_cids_by_scope[scope].update(exp_cids)

            if "recommendation_evidence_exposures" in existing_tables:
                exposure_cols = _cols("recommendation_evidence_exposures")
                if (
                    not has_exposure_match_table
                    or "shelf_evidence_indexed" not in exposure_cols
                ):
                    exposure_fallback_sql = (
                        "SELECT run_id, candidate_id, candidate_snapshot_json "
                        "FROM recommendation_evidence_exposures "
                        "WHERE candidate_snapshot_json LIKE '%to-read shelf%' "
                        "OR candidate_snapshot_json LIKE '%to-read shelves%' "
                        "OR candidate_snapshot_json LIKE '%shelf_boost%' "
                        "OR candidate_snapshot_json LIKE '%on_goodreads_to_read%' "
                        "OR candidate_snapshot_json LIKE '%on_storygraph_to_read%'"
                    )
                else:
                    exposure_fallback_sql = (
                        "SELECT run_id, candidate_id, candidate_snapshot_json "
                        "FROM recommendation_evidence_exposures "
                        "WHERE shelf_evidence_indexed=0"
                    )
                newly_exp_cids_by_scope: dict[str | None, set[int]] = {
                    scope: set() for scope, _ in lookup_scopes
                }
                for erow in connection.execute(exposure_fallback_sql):
                    rid = str(erow[0] or "")
                    if not rid:
                        continue
                    try:
                        esnap = json.loads(erow[2] or "{}")
                    except Exception:
                        continue
                    if not isinstance(esnap, Mapping):
                        continue
                    exp_provs = snapshot_shelf_providers(esnap)
                    if not exp_provs:
                        continue
                    raw_cid = erow[1]
                    cid = (
                        int(raw_cid)
                        if raw_cid is not None and not isinstance(raw_cid, bool) and int(raw_cid) > 0
                        else None
                    )
                    esnap_identity = _archive_snapshot_identity_row(esnap)
                    for scope, shelf_lookup in lookup_scopes:
                        if not providers_match_filter(exp_provs, scope):
                            continue
                        if (
                            cid is not None and cid in matched_cids_by_scope[scope]
                        ) or shelf_lookup.matches(esnap_identity):
                            selected_runs.add(rid)
                            if cid is not None:
                                tainted_shelf_exposures.add((rid, cid))
                                if cid not in matched_cids_by_scope[scope]:
                                    matched_cids_by_scope[scope].add(cid)
                                    newly_exp_cids_by_scope[scope].add(cid)
                if has_exposure_match_table:
                    for scope, _shelf_lookup in lookup_scopes:
                        new_exp_cids = newly_exp_cids_by_scope[scope]
                        if not new_exp_cids:
                            continue
                        _, _, prov_filter = encoded_by_scope[scope]
                        exp_runs, exp_pairs, _ = query_exposure_shelf_matches(
                            connection,
                            key_kind="candidate",
                            encoded_keys=sorted(
                                encode_shelf_candidate_key(cid) for cid in new_exp_cids
                            ),
                            providers=prov_filter,
                        )
                        selected_runs.update(exp_runs)
                        tainted_shelf_exposures.update(exp_pairs)

            has_run_match_table = (
                "recommendation_run_shelf_matches" in existing_tables
                and "shelf_provider" in _cols("recommendation_run_shelf_matches")
            )
            if has_run_match_table:
                for scope, _shelf_lookup in lookup_scopes:
                    any_enc, exact_enc, prov_filter = encoded_by_scope[scope]
                    cand_enc = sorted(
                        encode_shelf_candidate_key(cid)
                        for cid in matched_cids_by_scope[scope]
                    )
                    for kind, keys in (
                        ("exact", any_enc),
                        ("prefix", exact_enc),
                        ("candidate", cand_enc),
                    ):
                        if not keys:
                            continue
                        selected_runs.update(
                            query_run_shelf_matches_table(
                                connection,
                                "recommendation_run_shelf_matches",
                                key_kind=kind,
                                encoded_keys=keys,
                                providers=prov_filter,
                            )
                        )

            if "recommendation_run_evidence" in existing_tables:
                run_cols = _cols("recommendation_run_evidence")
                if not has_run_match_table or "shelf_evidence_indexed" not in run_cols:
                    run_fallback_sql = (
                        "SELECT run_id, payload_encoding, payload "
                        "FROM recommendation_run_evidence "
                        "WHERE capture_status='complete'"
                    )
                else:
                    run_fallback_sql = (
                        "SELECT run_id, payload_encoding, payload "
                        "FROM recommendation_run_evidence "
                        "WHERE shelf_evidence_indexed=0 AND capture_status='complete'"
                    )
                for rrow in connection.execute(run_fallback_sql):
                    rid = str(rrow[0] or "")
                    if not rid or rid in selected_runs:
                        continue
                    rpayload = read_zlib_json_mapping(rrow[1], rrow[2])
                    if rpayload is None:
                        continue
                    pools = rpayload.get("pools")
                    if not isinstance(pools, Mapping):
                        continue
                    matched_this_run = False
                    for cid, pitem, pprovs in iter_run_shelf_evidenced_snapshots(
                        pools, stage_delta_keys=_STAGE_DELTA_KEY_SET
                    ):
                        pitem_identity = _archive_snapshot_identity_row(pitem)
                        for scope, shelf_lookup in lookup_scopes:
                            if not providers_match_filter(pprovs, scope):
                                continue
                            if (
                                cid is not None and cid in matched_cids_by_scope[scope]
                            ) or shelf_lookup.matches(pitem_identity):
                                selected_runs.add(rid)
                                matched_this_run = True
                                break
                        if matched_this_run:
                            break

    if candidates:
        scoring_batch_ids.update(
            scoring_archive.archived_batch_ids(connection, "candidate", candidates)
        )
        if "scoring_batch_candidates" in existing_tables:
            scoring_batch_ids.update(
                str(row[0])
                for row in connection.execute(
                    "SELECT batch_id FROM scoring_batch_candidates "
                    f"WHERE candidate_id IN ({marks})",
                    candidates,
                )
                if row[0]
            )
        if "candidates" in existing_tables and "score_batch_id" in _cols("candidates"):
            scoring_batch_ids.update(
                str(row[0])
                for row in connection.execute(
                    "SELECT score_batch_id FROM candidates "
                    f"WHERE id IN ({marks}) AND score_batch_id IS NOT NULL",
                    candidates,
                )
                if row[0]
            )
    if reads:
        scoring_batch_ids.update(
            scoring_archive.archived_batch_ids(connection, "read", reads)
        )
        if "scoring_batch_reads" in existing_tables:
            for start in range(0, len(reads), 400):
                batch = reads[start : start + 400]
                read_marks = ",".join("?" for _ in batch)
                scoring_batch_ids.update(
                    str(row[0])
                    for row in connection.execute(
                        "SELECT DISTINCT batch_id FROM scoring_batch_reads "
                        f"WHERE read_id IN ({read_marks})",
                        batch,
                    )
                    if row[0]
                )
        if not clear_all_evidence and "reads" in existing_tables:
            from .identity import AsymmetricIdentityLookup

            read_cols = _cols("reads")
            has_read_meta = "read_metadata" in existing_tables
            meta_cols = _cols("read_metadata") if has_read_meta else set()
            add_authors_expr = (
                "r.additional_authors" if "additional_authors" in read_cols else "''"
            )
            isbn_expr = "r.isbn" if "isbn" in read_cols else "''"
            ol_expr = (
                "r.openlibrary_work_id" if "openlibrary_work_id" in read_cols else "''"
            )
            if has_read_meta:
                m_work_expr = (
                    "m.verified_work_id" if "verified_work_id" in meta_cols else "''"
                )
                m_prov_expr = (
                    "m.identity_provider"
                    if "identity_provider" in meta_cols
                    else "''"
                )
                m_prov_id_expr = (
                    "m.identity_provider_id"
                    if "identity_provider_id" in meta_cols
                    else "''"
                )
                meta_join = "LEFT JOIN read_metadata m ON m.read_id=r.id"
            else:
                m_work_expr = "''"
                m_prov_expr = "''"
                m_prov_id_expr = "''"
                meta_join = ""

            rating_expr = "r.rating" if "rating" in read_cols else "NULL"
            purged_read_rows: list[dict[str, Any]] = []
            for start in range(0, len(reads), 400):
                batch = reads[start : start + 400]
                read_marks = ",".join("?" for _ in batch)
                rcursor = connection.execute(
                    f"SELECT r.id, r.title, r.author, {rating_expr} AS rating, "
                    f"{add_authors_expr} AS additional_authors, "
                    f"{isbn_expr} AS isbn, {ol_expr} AS openlibrary_work_id, "
                    f"{m_work_expr} AS quality_work_id, "
                    f"{m_prov_expr} AS quality_provider, "
                    f"{m_prov_id_expr} AS quality_provider_id "
                    f"FROM reads r {meta_join} "
                    f"WHERE r.id IN ({read_marks})",
                    batch,
                )
                rcol_names = [desc[0] for desc in rcursor.description]
                for rrow in rcursor:
                    purged_read_rows.append(
                        dict(rrow)
                        if isinstance(rrow, Mapping)
                        else dict(zip(rcol_names, rrow))
                    )
            purged_read_lookup = AsymmetricIdentityLookup.from_rows(purged_read_rows)
            if purged_read_lookup:
                read_any_encoded = sorted(
                    encode_shelf_match_key(key)
                    for key in purged_read_lookup.any_match_keys
                )
                read_exact_encoded = sorted(
                    encode_shelf_match_key(key)
                    for key in purged_read_lookup.exact_match_keys
                )
                live_matched_read_cids: set[int] = set()
                for cdict in _iter_live_candidate_identities(
                    connection, existing_tables, _cols
                ):
                    if purged_read_lookup.matches(cdict):
                        live_matched_read_cids.add(int(cdict["id"]))
                        if cdict.get("score_batch_id") and candidate_has_shelf_evidence(cdict):
                            scoring_batch_ids.add(str(cdict["score_batch_id"]))

                newly_matched_read_cids: set[int] = set()
                has_batch_match_table = (
                    "scoring_batch_shelf_matches" in existing_tables
                    and "shelf_provider" in _cols("scoring_batch_shelf_matches")
                )
                if has_batch_match_table:
                    read_cand_encoded = sorted(
                        encode_shelf_candidate_key(cid)
                        for cid in live_matched_read_cids
                    )
                    for kind, keys in (
                        ("exact", read_any_encoded),
                        ("prefix", read_exact_encoded),
                        ("candidate", read_cand_encoded),
                    ):
                        if not keys:
                            continue
                        found_batches, found_cids = query_scoring_batch_shelf_matches(
                            connection, key_kind=kind, encoded_keys=keys
                        )
                        scoring_batch_ids.update(found_batches)
                        newly_matched_read_cids.update(
                            found_cids - live_matched_read_cids
                        )

                if "scoring_batches" in existing_tables:
                    batch_cols = _cols("scoring_batches")
                    if (
                        not has_batch_match_table
                        or "shelf_evidence_indexed" not in batch_cols
                    ):
                        read_batch_fallback_sql = (
                            "SELECT id, payload_encoding, payload FROM scoring_batches "
                            "WHERE capture_status='complete'"
                        )
                    else:
                        read_batch_fallback_sql = (
                            "SELECT id, payload_encoding, payload FROM scoring_batches "
                            "WHERE shelf_evidence_indexed=0 AND capture_status='complete'"
                        )
                    known_read_cids = live_matched_read_cids | newly_matched_read_cids
                    for brow in connection.execute(read_batch_fallback_sql):
                        bid = str(brow[0])
                        if bid in scoring_batch_ids:
                            continue
                        bpayload = read_zlib_json_mapping(brow[1], brow[2])
                        if bpayload is None:
                            continue
                        boosted_ids = batch_payload_shelf_candidate_ids(bpayload)
                        if boosted_ids:
                            inputs_by_cid: dict[int, Mapping[str, Any]] = {}
                            for cinput in bpayload.get("candidate_inputs") or ():
                                if isinstance(cinput, Mapping):
                                    cid = snapshot_candidate_id(cinput)
                                    if cid is not None and cid in boosted_ids:
                                        inputs_by_cid[cid] = cinput
                            for cout in bpayload.get("candidate_outputs") or ():
                                if isinstance(cout, Mapping):
                                    cid = snapshot_candidate_id(cout)
                                    if (
                                        cid is not None
                                        and cid in boosted_ids
                                        and cid not in inputs_by_cid
                                    ):
                                        inputs_by_cid[cid] = cout
                            for cid in boosted_ids:
                                csnap = inputs_by_cid.get(cid)
                                if cid in known_read_cids or (
                                    csnap is not None
                                    and purged_read_lookup.matches(
                                        _archive_snapshot_identity_row(csnap)
                                    )
                                ):
                                    scoring_batch_ids.add(bid)
                                    if cid > 0 and cid not in live_matched_read_cids:
                                        newly_matched_read_cids.add(cid)
                                        known_read_cids.add(cid)
                        for cout in bpayload.get("candidate_outputs") or ():
                            if (
                                isinstance(cout, Mapping)
                                and snapshot_candidate_id(cout) is None
                                and candidate_has_shelf_evidence(cout)
                                and purged_read_lookup.matches(
                                    _archive_snapshot_identity_row(cout)
                                )
                            ):
                                scoring_batch_ids.add(bid)
                                break

                if newly_matched_read_cids and has_batch_match_table:
                    followup_read_cand_encoded = sorted(
                        encode_shelf_candidate_key(cid)
                        for cid in newly_matched_read_cids
                    )
                    followup_batches, _ = query_scoring_batch_shelf_matches(
                        connection,
                        key_kind="candidate",
                        encoded_keys=followup_read_cand_encoded,
                    )
                    scoring_batch_ids.update(followup_batches)

                if should_preserve_runs:
                    known_read_cids = set(live_matched_read_cids) | set(
                        newly_matched_read_cids
                    )
                    has_exposure_match_table = (
                        "recommendation_exposure_shelf_matches" in existing_tables
                        and "shelf_provider"
                        in _cols("recommendation_exposure_shelf_matches")
                    )
                    if has_exposure_match_table:
                        read_cand_encoded = sorted(
                            encode_shelf_candidate_key(cid)
                            for cid in known_read_cids
                        )
                        for kind, keys in (
                            ("exact", read_any_encoded),
                            ("prefix", read_exact_encoded),
                            ("candidate", read_cand_encoded),
                        ):
                            if not keys:
                                continue
                            exp_runs, exp_pairs, exp_cids = (
                                query_exposure_shelf_matches(
                                    connection,
                                    key_kind=kind,
                                    encoded_keys=keys,
                                )
                            )
                            selected_runs.update(exp_runs)
                            tainted_shelf_exposures.update(exp_pairs)
                            known_read_cids.update(exp_cids)

                    if "recommendation_evidence_exposures" in existing_tables:
                        exposure_cols = _cols("recommendation_evidence_exposures")
                        if (
                            not has_exposure_match_table
                            or "shelf_evidence_indexed" not in exposure_cols
                        ):
                            read_exposure_fallback_sql = (
                                "SELECT run_id, candidate_id, candidate_snapshot_json "
                                "FROM recommendation_evidence_exposures "
                                "WHERE candidate_snapshot_json LIKE '%to-read shelf%' "
                                "OR candidate_snapshot_json LIKE '%to-read shelves%' "
                                "OR candidate_snapshot_json LIKE '%shelf_boost%' "
                                "OR candidate_snapshot_json LIKE '%on_goodreads_to_read%' "
                                "OR candidate_snapshot_json LIKE '%on_storygraph_to_read%'"
                            )
                        else:
                            read_exposure_fallback_sql = (
                                "SELECT run_id, candidate_id, candidate_snapshot_json "
                                "FROM recommendation_evidence_exposures "
                                "WHERE shelf_evidence_indexed=0"
                            )
                        newly_exp_read_cids: set[int] = set()
                        for erow in connection.execute(read_exposure_fallback_sql):
                            rid = str(erow[0] or "")
                            if not rid:
                                continue
                            try:
                                esnap = json.loads(erow[2] or "{}")
                            except Exception:
                                continue
                            if not isinstance(esnap, Mapping):
                                continue
                            if not snapshot_shelf_providers(esnap):
                                continue
                            raw_cid = erow[1]
                            cid = (
                                int(raw_cid)
                                if raw_cid is not None
                                and not isinstance(raw_cid, bool)
                                and int(raw_cid) > 0
                                else None
                            )
                            esnap_identity = _archive_snapshot_identity_row(esnap)
                            if (
                                cid is not None and cid in known_read_cids
                            ) or purged_read_lookup.matches(esnap_identity):
                                selected_runs.add(rid)
                                if cid is not None:
                                    tainted_shelf_exposures.add((rid, cid))
                                    if cid not in known_read_cids:
                                        known_read_cids.add(cid)
                                        newly_exp_read_cids.add(cid)
                        if newly_exp_read_cids and has_exposure_match_table:
                            exp_runs, exp_pairs, _ = query_exposure_shelf_matches(
                                connection,
                                key_kind="candidate",
                                encoded_keys=sorted(
                                    encode_shelf_candidate_key(cid)
                                    for cid in newly_exp_read_cids
                                ),
                            )
                            selected_runs.update(exp_runs)
                            tainted_shelf_exposures.update(exp_pairs)

                    has_run_match_table = (
                        "recommendation_run_shelf_matches" in existing_tables
                        and "shelf_provider"
                        in _cols("recommendation_run_shelf_matches")
                    )
                    if has_run_match_table:
                        read_cand_encoded = sorted(
                            encode_shelf_candidate_key(cid)
                            for cid in known_read_cids
                        )
                        for kind, keys in (
                            ("exact", read_any_encoded),
                            ("prefix", read_exact_encoded),
                            ("candidate", read_cand_encoded),
                        ):
                            if not keys:
                                continue
                            selected_runs.update(
                                query_run_shelf_matches_table(
                                    connection,
                                    "recommendation_run_shelf_matches",
                                    key_kind=kind,
                                    encoded_keys=keys,
                                )
                            )

                    if "recommendation_run_evidence" in existing_tables:
                        run_cols = _cols("recommendation_run_evidence")
                        if (
                            not has_run_match_table
                            or "shelf_evidence_indexed" not in run_cols
                        ):
                            read_run_fallback_sql = (
                                "SELECT run_id, payload_encoding, payload "
                                "FROM recommendation_run_evidence "
                                "WHERE capture_status='complete'"
                            )
                        else:
                            read_run_fallback_sql = (
                                "SELECT run_id, payload_encoding, payload "
                                "FROM recommendation_run_evidence "
                                "WHERE shelf_evidence_indexed=0 AND capture_status='complete'"
                            )
                        for rrow in connection.execute(read_run_fallback_sql):
                            rid = str(rrow[0] or "")
                            if not rid or rid in selected_runs:
                                continue
                            rpayload = read_zlib_json_mapping(rrow[1], rrow[2])
                            if rpayload is None:
                                continue
                            pools = rpayload.get("pools")
                            if not isinstance(pools, Mapping):
                                continue
                            for cid, pitem, _pprovs in iter_run_shelf_evidenced_snapshots(
                                pools, stage_delta_keys=_STAGE_DELTA_KEY_SET
                            ):
                                if (
                                    cid is not None and cid in known_read_cids
                                ) or purged_read_lookup.matches(
                                    _archive_snapshot_identity_row(pitem)
                                ):
                                    selected_runs.add(rid)
                                    break

            if should_preserve_runs:
                purged_norm_titles = sorted(
                    {
                        norm
                        for rrow in purged_read_rows
                        if (norm := normalize_explanation_title(rrow.get("title")))
                    }
                )
                purged_norm_title_set = set(purged_norm_titles)
                if reads or purged_norm_titles:
                    remaining_positive_titles: set[str] = set()
                    remaining_negative_title_labels: set[tuple[str, str]] = set()
                    if "rating" in read_cols:
                        purged_id_set = set(reads)
                        for rem_row in connection.execute(
                            "SELECT id, title, rating FROM reads WHERE rating IS NOT NULL"
                        ):
                            if int(rem_row[0]) in purged_id_set:
                                continue
                            rem_norm = normalize_explanation_title(rem_row[1])
                            if not rem_norm:
                                continue
                            rem_rating = parse_valid_read_rating(rem_row[2])
                            if rem_rating is None:
                                continue
                            if is_positive_rating(rem_rating):
                                remaining_positive_titles.add(rem_norm)
                            if is_negative_rating(rem_rating):
                                remaining_negative_title_labels.add(
                                    (rem_norm, format_negative_rating_label(rem_rating))
                                )

                    def _is_lineage_stale(
                        norm_title: str,
                        polarity: str,
                        neg_label: str,
                    ) -> bool:
                        if polarity == "positive":
                            return norm_title not in remaining_positive_titles
                        if polarity == "negative":
                            return (
                                norm_title,
                                neg_label,
                            ) not in remaining_negative_title_labels
                        return True

                    has_exposure_explanation_table = (
                        "recommendation_exposure_explanation_reads" in existing_tables
                        and {
                            "run_id",
                            "candidate_id",
                            "read_id",
                            "normalized_title",
                            "polarity",
                            "negative_rating_label",
                        }
                        <= _cols("recommendation_exposure_explanation_reads")
                    )
                    if has_exposure_explanation_table:
                        for start in range(0, len(reads), 400):
                            batch = reads[start : start + 400]
                            batch_marks = ",".join("?" for _ in batch)
                            for erow in connection.execute(
                                "SELECT run_id, candidate_id, normalized_title, polarity, negative_rating_label "
                                "FROM recommendation_exposure_explanation_reads "
                                f"WHERE read_id IN ({batch_marks})",
                                batch,
                            ):
                                rid = str(erow[0] or "")
                                cid = _positive_read_id(erow[1])
                                if not rid or cid is None:
                                    continue
                                if _is_lineage_stale(
                                    str(erow[2] or ""),
                                    str(erow[3] or ""),
                                    str(erow[4] or ""),
                                ):
                                    selected_runs.add(rid)
                                    tainted_shelf_exposures.add((rid, cid))
                        for start in range(0, len(purged_norm_titles), 400):
                            batch = purged_norm_titles[start : start + 400]
                            batch_marks = ",".join("?" for _ in batch)
                            for erow in connection.execute(
                                "SELECT run_id, candidate_id, normalized_title, polarity, negative_rating_label "
                                "FROM recommendation_exposure_explanation_reads "
                                f"WHERE normalized_title IN ({batch_marks})",
                                batch,
                            ):
                                rid = str(erow[0] or "")
                                cid = _positive_read_id(erow[1])
                                if not rid or cid is None:
                                    continue
                                if _is_lineage_stale(
                                    str(erow[2] or ""),
                                    str(erow[3] or ""),
                                    str(erow[4] or ""),
                                ):
                                    selected_runs.add(rid)
                                    tainted_shelf_exposures.add((rid, cid))

                    if (
                        purged_norm_title_set
                        and "recommendation_evidence_exposures" in existing_tables
                    ):
                        exposure_cols = _cols("recommendation_evidence_exposures")
                        if (
                            not has_exposure_explanation_table
                            or "explanation_evidence_indexed" not in exposure_cols
                        ):
                            exp_fallback_sql = (
                                "SELECT run_id, candidate_id, candidate_snapshot_json "
                                "FROM recommendation_evidence_exposures"
                            )
                        else:
                            exp_fallback_sql = (
                                "SELECT run_id, candidate_id, candidate_snapshot_json "
                                "FROM recommendation_evidence_exposures "
                                "WHERE explanation_evidence_indexed=0"
                            )
                        for erow in connection.execute(exp_fallback_sql):
                            rid = str(erow[0] or "")
                            cid = _positive_read_id(erow[1])
                            if not rid or cid is None:
                                continue
                            try:
                                esnap = json.loads(erow[2] or "{}")
                            except Exception:
                                continue
                            if not isinstance(esnap, Mapping):
                                continue
                            exp_list = esnap.get("explanation")
                            if not isinstance(exp_list, Sequence) or isinstance(
                                exp_list, (str, bytes)
                            ):
                                continue
                            for reason in exp_list:
                                parsed = parse_read_explanation(reason)
                                if (
                                    parsed is not None
                                    and parsed.normalized_title in purged_norm_title_set
                                    and _is_lineage_stale(
                                        parsed.normalized_title,
                                        parsed.polarity,
                                        parsed.negative_rating_label,
                                    )
                                ):
                                    selected_runs.add(rid)
                                    tainted_shelf_exposures.add((rid, cid))
                                    break

                    has_run_explanation_table = (
                        "recommendation_run_explanation_reads" in existing_tables
                        and {
                            "run_id",
                            "read_id",
                            "normalized_title",
                            "polarity",
                            "negative_rating_label",
                        }
                        <= _cols("recommendation_run_explanation_reads")
                    )
                    if has_run_explanation_table:
                        for start in range(0, len(reads), 400):
                            batch = reads[start : start + 400]
                            batch_marks = ",".join("?" for _ in batch)
                            for rrow in connection.execute(
                                "SELECT run_id, normalized_title, polarity, negative_rating_label "
                                "FROM recommendation_run_explanation_reads "
                                f"WHERE read_id IN ({batch_marks})",
                                batch,
                            ):
                                rid = str(rrow[0] or "")
                                if not rid or rid in selected_runs:
                                    continue
                                if _is_lineage_stale(
                                    str(rrow[1] or ""),
                                    str(rrow[2] or ""),
                                    str(rrow[3] or ""),
                                ):
                                    selected_runs.add(rid)
                        for start in range(0, len(purged_norm_titles), 400):
                            batch = purged_norm_titles[start : start + 400]
                            batch_marks = ",".join("?" for _ in batch)
                            for rrow in connection.execute(
                                "SELECT run_id, normalized_title, polarity, negative_rating_label "
                                "FROM recommendation_run_explanation_reads "
                                f"WHERE normalized_title IN ({batch_marks})",
                                batch,
                            ):
                                rid = str(rrow[0] or "")
                                if not rid or rid in selected_runs:
                                    continue
                                if _is_lineage_stale(
                                    str(rrow[1] or ""),
                                    str(rrow[2] or ""),
                                    str(rrow[3] or ""),
                                ):
                                    selected_runs.add(rid)

                    if (
                        purged_norm_title_set
                        and "recommendation_run_evidence" in existing_tables
                    ):
                        run_cols = _cols("recommendation_run_evidence")
                        if (
                            not has_run_explanation_table
                            or "explanation_evidence_indexed" not in run_cols
                        ):
                            run_fallback_sql = (
                                "SELECT run_id, payload_encoding, payload "
                                "FROM recommendation_run_evidence "
                                "WHERE capture_status='complete'"
                            )
                        else:
                            run_fallback_sql = (
                                "SELECT run_id, payload_encoding, payload "
                                "FROM recommendation_run_evidence "
                                "WHERE explanation_evidence_indexed=0 AND capture_status='complete'"
                            )
                        for rrow in connection.execute(run_fallback_sql):
                            rid = str(rrow[0] or "")
                            if not rid or rid in selected_runs:
                                continue
                            rpayload = read_zlib_json_mapping(rrow[1], rrow[2])
                            if rpayload is None:
                                continue
                            pools = rpayload.get("pools")
                            if not isinstance(pools, Mapping):
                                continue
                            matched_stale_reason = False
                            for pool_items in pools.values():
                                if not isinstance(pool_items, Sequence) or isinstance(
                                    pool_items, (str, bytes)
                                ):
                                    continue
                                for pitem in pool_items:
                                    if not isinstance(pitem, Mapping):
                                        continue
                                    exp_list = pitem.get("explanation")
                                    if not isinstance(exp_list, Sequence) or isinstance(
                                        exp_list, (str, bytes)
                                    ):
                                        continue
                                    for reason in exp_list:
                                        parsed = parse_read_explanation(reason)
                                        if (
                                            parsed is not None
                                            and parsed.normalized_title
                                            in purged_norm_title_set
                                            and _is_lineage_stale(
                                                parsed.normalized_title,
                                                parsed.polarity,
                                                parsed.negative_rating_label,
                                            )
                                        ):
                                            selected_runs.add(rid)
                                            matched_stale_reason = True
                                            break
                                    if matched_stale_reason:
                                        break
                                if matched_stale_reason:
                                    break
    if clear_scoring_batches and "scoring_batches" in existing_tables:
        scoring_batch_ids.update(
            str(row[0])
            for row in connection.execute("SELECT id FROM scoring_batches")
            if row[0]
        )
        scoring_batch_ids.update(scoring_archive.all_archived_batch_ids(connection))
    if (
        scoring_batch_ids
        and not should_preserve_runs
        and "recommendation_run_evidence_scoring_batches" in existing_tables
    ):
        ordered_batches = sorted(scoring_batch_ids)
        for start in range(0, len(ordered_batches), 400):
            batch = ordered_batches[start : start + 400]
            batch_marks = ",".join("?" for _ in batch)
            selected_runs.update(
                str(row[0])
                for row in connection.execute(
                    "SELECT run_id FROM recommendation_run_evidence_scoring_batches "
                    f"WHERE score_batch_id IN ({batch_marks})",
                    batch,
                )
                if row[0]
            )
    removed_ids: set[str] = set()
    if scoring_batch_ids and "scoring_batches" in existing_tables:
        score_batches = sorted(scoring_batch_ids)
        has_cand_score_batch = (
            "candidates" in existing_tables
            and "score_batch_id" in _cols("candidates")
        )
        has_run_batch_links = (
            "recommendation_run_evidence_scoring_batches" in existing_tables
        )
        for start in range(0, len(score_batches), 400):
            batch = score_batches[start : start + 400]
            batch_marks = ",".join("?" for _ in batch)
            removed_ids.update(
                str(row[0])
                for row in connection.execute(
                    f"SELECT id FROM scoring_batches WHERE id IN ({batch_marks})", batch
                )
            )
            if has_cand_score_batch:
                connection.execute(
                    f"UPDATE candidates SET score_batch_id=NULL WHERE score_batch_id IN ({batch_marks})",
                    batch,
                )
            if has_run_batch_links and not should_preserve_runs:
                connection.execute(
                    "DELETE FROM recommendation_run_evidence_scoring_batches "
                    f"WHERE score_batch_id IN ({batch_marks})",
                    batch,
                )
            connection.execute(
                f"DELETE FROM scoring_batches WHERE id IN ({batch_marks})", batch
            )
        # Last, so that the other batches of a rewritten archive return to live rows.
        removed_ids |= scoring_archive.remove_archived_batches(connection, score_batches)
    removed_scoring_batches = len(removed_ids)

    run_list = sorted(selected_runs)
    removed_runs = 0
    purged_preserved_run_ids: set[str] = set()
    if run_list:
        if should_preserve_runs:
            has_run_evidence = "recommendation_run_evidence" in existing_tables
            has_run_batch_links = (
                "recommendation_run_evidence_scoring_batches" in existing_tables
            )
            for start in range(0, len(run_list), 400):
                batch = run_list[start : start + 400]
                run_marks = ",".join("?" for _ in batch)
                if has_run_evidence:
                    purged_preserved_run_ids.update(
                        str(row[0])
                        for row in connection.execute(
                            f"SELECT run_id FROM recommendation_run_evidence WHERE run_id IN ({run_marks})",
                            batch,
                        )
                        if row[0]
                    )
                if has_run_batch_links:
                    connection.execute(
                        "DELETE FROM recommendation_run_evidence_scoring_batches "
                        f"WHERE run_id IN ({run_marks})",
                        batch,
                    )
                if has_run_evidence:
                    connection.execute(
                        f"DELETE FROM recommendation_run_evidence WHERE run_id IN ({run_marks})",
                        batch,
                    )
        else:
            purged_run_event_key_set: set[str] = set()
            targeted_undo_key_set: set[str] = set()
            candidate_scoped_undo_key_set: set[str] = set()
            archived_run_event_tables = [
                table
                for table in (
                    "recommendation_evidence_events",
                    "recommendation_evidence_outcomes",
                )
                if table in existing_tables
            ]
            has_archived_events = "recommendation_evidence_events" in existing_tables
            has_archived_outcomes = (
                "recommendation_evidence_outcomes" in existing_tables
            )
            has_archived_exposures = (
                "recommendation_evidence_exposures" in existing_tables
            )
            has_run_candidates = (
                "recommendation_run_evidence_candidates" in existing_tables
            )
            has_runs_table = "recommendation_runs" in existing_tables
            has_live_event_run_id = (
                "recommendation_events" in existing_tables
                and "run_id" in _cols("recommendation_events")
            )
            for start in range(0, len(run_list), 400):
                batch = run_list[start : start + 400]
                run_marks = ",".join("?" for _ in batch)
                if archived_run_event_tables:
                    union_sql = " UNION ".join(
                        f"SELECT DISTINCT event_key FROM {table} WHERE run_id IN ({run_marks})"
                        for table in archived_run_event_tables
                    )
                    run_keys = [
                        str(row[0])
                        for row in connection.execute(
                            union_sql, tuple(batch) * len(archived_run_event_tables)
                        )
                        if row[0]
                    ]
                    purged_run_event_key_set.update(run_keys)
                    for key in run_keys:
                        if key.startswith("feedback:"):
                            targeted_undo_key_set.add(
                                "undo-feedback:" + key[len("feedback:") :]
                            )
                if has_archived_events:
                    cand_run_clauses: list[str] = []
                    if has_archived_exposures:
                        cand_run_clauses.append(
                            f"EXISTS (SELECT 1 FROM recommendation_evidence_exposures ex WHERE ex.run_id IN ({run_marks}) AND ex.candidate_id=e.candidate_id)"
                        )
                    cand_run_clauses.append(
                        f"EXISTS (SELECT 1 FROM recommendation_evidence_events e2 WHERE e2.run_id IN ({run_marks}) AND e2.candidate_id=e.candidate_id)"
                    )
                    if has_archived_outcomes:
                        cand_run_clauses.append(
                            f"EXISTS (SELECT 1 FROM recommendation_evidence_outcomes o2 WHERE o2.run_id IN ({run_marks}) AND o2.candidate_id=e.candidate_id)"
                        )
                    if has_run_candidates:
                        cand_run_clauses.append(
                            f"EXISTS (SELECT 1 FROM recommendation_run_evidence_candidates rc WHERE rc.run_id IN ({run_marks}) AND rc.candidate_id=e.candidate_id)"
                        )
                    ofb_any_guard = (
                        "AND NOT EXISTS ("
                        "    SELECT 1 FROM recommendation_evidence_outcomes ofb_any "
                        "    WHERE ofb_any.event_key='feedback:' || substr(e.event_key, 15)"
                        ") "
                        if has_archived_outcomes
                        else ""
                    )
                    candidate_scoped_undo_key_set.update(
                        str(row[0])
                        for row in connection.execute(
                            "SELECT DISTINCT e.event_key "
                            "FROM recommendation_evidence_events e "
                            "WHERE e.run_id IS NULL AND e.event_key GLOB 'undo-feedback:*' "
                            "AND NOT EXISTS ("
                            "    SELECT 1 FROM recommendation_evidence_events ef_any "
                            "    WHERE ef_any.run_id IS NOT NULL "
                            "      AND ef_any.event_key='feedback:' || substr(e.event_key, 15)"
                            ") "
                            f"{ofb_any_guard}"
                            f"AND ({' OR '.join(cand_run_clauses)})",
                            tuple(batch) * len(cand_run_clauses),
                        )
                        if row[0]
                    )
                if has_runs_table:
                    removed_runs += int(
                        connection.execute(
                            f"SELECT COUNT(*) count FROM recommendation_runs WHERE id IN ({run_marks})",
                            batch,
                        ).fetchone()[0]
                    )
                # Detach mutable first-party events for unrelated candidates to NULL
                # before deleting the parent run; target candidate_ids, read_ids, and
                # clear_all_evidence remove their own recommendation_events below.
                if has_live_event_run_id:
                    connection.execute(
                        f"UPDATE recommendation_events SET run_id=NULL WHERE run_id IN ({run_marks})",
                        batch,
                    )
                if has_runs_table:
                    connection.execute(
                        f"DELETE FROM recommendation_runs WHERE id IN ({run_marks})",
                        batch,
                    )
            if has_archived_events:
                outcome_guard = (
                    " AND NOT EXISTS ("
                    "SELECT 1 FROM recommendation_evidence_outcomes o2 "
                    "WHERE o2.event_key=recommendation_evidence_events.event_key)"
                    if has_archived_outcomes
                    else ""
                )
                non_undo_keys = sorted(
                    purged_run_event_key_set
                    - targeted_undo_key_set
                    - candidate_scoped_undo_key_set
                )
                for start in range(0, len(non_undo_keys), 400):
                    key_batch = non_undo_keys[start : start + 400]
                    key_marks = ",".join("?" for _ in key_batch)
                    connection.execute(
                        "DELETE FROM recommendation_evidence_events "
                        f"WHERE run_id IS NULL AND event_key IN ({key_marks}) "
                        "AND NOT EXISTS ("
                        "SELECT 1 FROM recommendation_evidence_events e2 "
                        "WHERE e2.event_key=recommendation_evidence_events.event_key "
                        f"AND e2.run_id IS NOT NULL){outcome_guard}",
                        key_batch,
                    )
                ofb_guard = (
                    " AND NOT EXISTS ("
                    "SELECT 1 FROM recommendation_evidence_outcomes ofb "
                    "WHERE ofb.event_key='feedback:' || substr(recommendation_evidence_events.event_key, 15))"
                    if has_archived_outcomes
                    else ""
                )
                targeted_undo_keys = sorted(targeted_undo_key_set)
                for start in range(0, len(targeted_undo_keys), 400):
                    key_batch = targeted_undo_keys[start : start + 400]
                    key_marks = ",".join("?" for _ in key_batch)
                    connection.execute(
                        "DELETE FROM recommendation_evidence_events "
                        f"WHERE run_id IS NULL AND event_key IN ({key_marks}) "
                        "AND NOT EXISTS ("
                        "SELECT 1 FROM recommendation_evidence_events e2 "
                        "WHERE e2.event_key=recommendation_evidence_events.event_key "
                        f"AND e2.run_id IS NOT NULL){outcome_guard} "
                        "AND NOT EXISTS ("
                        "SELECT 1 FROM recommendation_evidence_events ef "
                        "WHERE ef.run_id IS NOT NULL "
                        f"  AND ef.event_key='feedback:' || substr(recommendation_evidence_events.event_key, 15)){ofb_guard}",
                        key_batch,
                    )
                cand_surviving_guards: list[str] = []
                if has_archived_exposures:
                    cand_surviving_guards.append(
                        "AND NOT EXISTS ("
                        "SELECT 1 FROM recommendation_evidence_exposures ex "
                        "WHERE ex.candidate_id=recommendation_evidence_events.candidate_id)"
                    )
                cand_surviving_guards.append(
                    "AND NOT EXISTS ("
                    "SELECT 1 FROM recommendation_evidence_events ec "
                    "WHERE ec.run_id IS NOT NULL "
                    "  AND ec.candidate_id=recommendation_evidence_events.candidate_id)"
                )
                if has_archived_outcomes:
                    cand_surviving_guards.append(
                        "AND NOT EXISTS ("
                        "SELECT 1 FROM recommendation_evidence_outcomes oc "
                        "WHERE oc.candidate_id=recommendation_evidence_events.candidate_id)"
                    )
                cand_surviving_sql = " ".join(cand_surviving_guards)
                candidate_scoped_undo_keys = sorted(
                    candidate_scoped_undo_key_set - targeted_undo_key_set
                )
                for start in range(0, len(candidate_scoped_undo_keys), 400):
                    key_batch = candidate_scoped_undo_keys[start : start + 400]
                    key_marks = ",".join("?" for _ in key_batch)
                    connection.execute(
                        "DELETE FROM recommendation_evidence_events "
                        f"WHERE run_id IS NULL AND event_key IN ({key_marks}) "
                        "AND NOT EXISTS ("
                        "SELECT 1 FROM recommendation_evidence_events e2 "
                        "WHERE e2.event_key=recommendation_evidence_events.event_key "
                        f"AND e2.run_id IS NOT NULL){outcome_guard} "
                        f"{cand_surviving_sql}",
                        key_batch,
                    )
    if (
        should_preserve_runs
        and tainted_shelf_exposures
        and "recommendation_evidence_exposures" in existing_tables
    ):
        for exp_run_id, exp_cid in sorted(tainted_shelf_exposures):
            cur = connection.execute(
                "DELETE FROM recommendation_evidence_exposures WHERE run_id=? AND candidate_id=?",
                (exp_run_id, exp_cid),
            )
            if cur.rowcount and cur.rowcount > 0:
                purged_preserved_run_ids.add(exp_run_id)
    if should_preserve_runs:
        removed_runs = len(purged_preserved_run_ids)
    if candidates:
        for table in (
            "recommendation_events",
            "feedback",
            "recommendation_evidence_events",
            "recommendation_evidence_outcomes",
            "recommendation_evidence_exposures",
        ):
            if table in existing_tables:
                connection.execute(
                    f"DELETE FROM {table} WHERE candidate_id IN ({marks})",
                    candidates,
                )
    if reads:
        if "recommendation_outcomes" in existing_tables:
            for start in range(0, len(reads), 400):
                batch = reads[start : start + 400]
                read_marks = ",".join("?" for _ in batch)
                connection.execute(
                    f"DELETE FROM recommendation_outcomes WHERE read_id IN ({read_marks})",
                    batch,
                )
        for start in range(0, len(read_event_keys), 400):
            batch = read_event_keys[start : start + 400]
            event_marks = ",".join("?" for _ in batch)
            if (
                "recommendation_outcomes" in existing_tables
                and "recommendation_events" in existing_tables
                and "event_key" in _cols("recommendation_events")
            ):
                connection.execute(
                    "DELETE FROM recommendation_outcomes WHERE event_id IN ("
                    f"SELECT id FROM recommendation_events WHERE event_key IN ({event_marks}))",
                    batch,
                )
            if "recommendation_evidence_outcomes" in existing_tables:
                connection.execute(
                    f"DELETE FROM recommendation_evidence_outcomes WHERE event_key IN ({event_marks})",
                    batch,
                )
            if (
                "recommendation_events" in existing_tables
                and "event_key" in _cols("recommendation_events")
            ):
                connection.execute(
                    f"DELETE FROM recommendation_events WHERE event_key IN ({event_marks})",
                    batch,
                )
            if "recommendation_evidence_events" in existing_tables:
                connection.execute(
                    f"DELETE FROM recommendation_evidence_events WHERE event_key IN ({event_marks})",
                    batch,
                )
    if clear_all_evidence:
        for table in (
            "recommendation_events",
            "recommendation_evidence_events",
            "recommendation_evidence_outcomes",
            "recommendation_evidence_exposures",
        ):
            if table in existing_tables:
                connection.execute(f"DELETE FROM {table}")
    removed_vectors = 0
    if "recommendation_evidence_vectors" in existing_tables:
        vector_guards: list[str] = []
        if "recommendation_run_evidence_vectors" in existing_tables:
            vector_guards.append(
                "NOT EXISTS (SELECT 1 FROM recommendation_run_evidence_vectors r "
                "WHERE r.artifact_hash=recommendation_evidence_vectors.artifact_hash)"
            )
        if "scoring_batch_vectors" in existing_tables:
            vector_guards.append(
                "NOT EXISTS (SELECT 1 FROM scoring_batch_vectors s "
                "WHERE s.artifact_hash=recommendation_evidence_vectors.artifact_hash)"
            )
        unarchived = scoring_archive.unarchived_vector_sql(
            connection, "recommendation_evidence_vectors.artifact_hash"
        )
        if unarchived:
            vector_guards.append(unarchived.removeprefix(" AND "))
        where_clause = f" WHERE {' AND '.join(vector_guards)}" if vector_guards else ""
        removed_vectors = connection.execute(
            f"DELETE FROM recommendation_evidence_vectors{where_clause}"
        ).rowcount
    if shelf_rows and not clear_all_evidence and (
        removed_scoring_batches > 0
        or removed_runs > 0
        or shelf_explanation_cleared
    ):
        _schedule_rescore_if_needed(connection)
    return {
        "runs_removed": removed_runs,
        "scoring_batches_removed": removed_scoring_batches,
        "vectors_removed": max(0, int(removed_vectors)),
    }
