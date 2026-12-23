import hashlib
import inspect
import json
import asyncio
import contextvars
import logging
import math
import base64
import hmac
import re
import secrets
import sqlite3
import threading
import time
import uuid
import weakref
from collections import OrderedDict
from collections.abc import Callable, Collection, Coroutine, Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta, timezone
from functools import lru_cache, partial
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import parse_qsl, urlparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from contextlib import asynccontextmanager, suppress
import httpx
import numpy as np
from fastapi import APIRouter, Body, Depends, FastAPI, File, Form, Header, HTTPException, Query, Request, Response, UploadFile
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.routing import APIRoute
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, HttpUrl, TypeAdapter, ValidationError, field_validator, model_validator
from .config import settings
from .atom_feed import (
    ATOM_MEDIA_TYPE,
    compute_feed_etag,
    etag_matches,
    resolve_feed_saved_view,
    saved_view_query_kwargs,
    serialize_atom_feed,
)
from .book_format import VALID_BOOK_FORMATS, normalize_book_format
from .dnf_reasons import (
    default_dnf_affects_taste,
    normalize_dnf_reason,
    normalize_stored_affects_taste,
    resolve_dnf_affects_taste,
    validate_affects_taste,
    validate_dnf_reason,
)
from .book_link_transfers import (
    BookLoanTransferConflictError,
    transfer_book_links_in_connection,
)
from .book_relationships import (
    BookRelationshipNotFoundError,
    create_book_relationship_in_connection,
    delete_book_relationship_in_connection,
    list_book_relationships_in_connection,
    list_linkable_books_in_connection,
    validate_relationship_note,
    validate_relationship_type,
)
from .custom_lists import (
    CustomListNotFoundError,
    CustomListNoteMergeConflictError,
    LIST_ITEM_BOOK_TARGET_ERROR,
    LIST_ITEM_POSITION_ERROR,
    _compact_list_positions_in_connection,
    add_custom_list_item_in_connection,
    create_custom_list_in_connection,
    delete_custom_list_in_connection,
    get_custom_list_detail_in_connection,
    list_custom_lists_in_connection,
    remove_custom_list_item_in_connection,
    reorder_custom_list_item_in_connection,
    update_custom_list_in_connection,
    update_custom_list_item_in_connection,
    validate_item_note,
    validate_list_description,
    validate_list_name,
    validate_positive_int,
)
from .calendar_export import (
    build_upcoming_releases_ics,
    upcoming_calendar_filename,
)
from .library_export import (
    export_library_csv,
    export_library_json,
    export_library_markdown_zip,
    library_export_filename,
)
from .personal_tags import (
    MAX_PERSONAL_TAG_LENGTH,
    MAX_PERSONAL_TAGS,
    PERSONAL_TAG_LENGTH_ERROR,
    PERSONAL_TAGS_COUNT_ERROR,
    PERSONAL_TAGS_TYPE_ERROR,
    normalize_personal_tags,
    normalize_single_personal_tag,
    parse_stored_personal_tags,
    remove_personal_tag,
)
from .book_awards import (
    VALID_HONOR_LEVELS,
    create_book_award,
    delete_book_award,
    fetch_awards_by_candidate_ids,
    fetch_awards_by_read_ids,
    list_book_awards,
    normalize_award_category,
    normalize_award_name,
    normalize_award_year,
    normalize_honor_level,
    update_book_award,
)
from .book_loans import (
    checkout_active_hold,
    fetch_active_loans_by_candidate_ids,
    fetch_active_loans_by_read_ids,
    mark_active_loan_returned,
    normalize_estimated_wait_days,
    normalize_hold_status,
    normalize_loan_counterparty,
    normalize_loan_date,
    normalize_loan_direction,
    normalize_loan_note,
    normalize_queue_position,
    today_utc_iso_date,
    upsert_active_loan,
)
from .reading_history_duplicates import (
    DuplicateMergeError,
    _prune_dismissed_pairs_for_deleted_reads,
    dismiss_duplicate_pairs,
    merge_reading_history_entries,
    scan_reading_history_duplicates,
)
from .mood_pace import (
    merge_moods,
    normalize_pace,
    parse_stored_moods,
    serialize_moods_for_storage,
    validate_moods_input,
    validate_pace_input,
)
from .review_dimensions import (
    parse_stored_review_dimensions,
    serialize_review_dimensions_for_storage,
    validate_review_dimensions_input,
)
from .shelf_acquisition import (
    normalize_acquired_at,
    normalize_acquisition_source,
    normalize_copy_condition,
    normalize_inventory_status,
    normalize_last_verified_at,
    normalize_purchase_price,
    normalize_recommended_by,
    normalize_shelf_location,
    validate_acquired_at_input,
    validate_acquisition_source_input,
    validate_copy_condition_input,
    validate_inventory_status_input,
    validate_last_verified_at_input,
    validate_purchase_price_input,
    validate_recommended_by_input,
    validate_shelf_location_input,
)
from .database import (
    DEFAULT_DIGEST_APP_URLS,
    DEFAULT_SOURCE_URLS,
    JobClaimError,
    RestoreEpochError,
    _table_exists,
    bind_request_restore_epoch,
    connect,
    database_lock,
    demote_orphaned_recommended_candidates,
    fenced_async,
    initialize,
    is_profile_tombstoned,
    llm_rerank_settings,
    load_private_settings as _load_private_settings,
    MAX_CONTRIBUTOR_CREDIT_LENGTH,
    normalize_audio_minutes,
    normalize_contributor_credit,
    validate_audio_minutes_input,
    private_setting,
    private_settings,
    profile_restore_generation,
    purge_demo_reads,
    recompute_candidate_sources,
    reset_profile_history,
    row,
    rows,
    scheduler_fenced,
    transaction,
    is_book_author_muted,
    is_book_genre_muted,
    follow_author,
    followed_author_keys,
    followed_authors_list,
    is_book_series_muted,
    add_content_warning_term,
    content_warning_mode,
    content_warning_terms_list,
    matched_content_warnings,
    mute_author,
    mute_genre,
    mute_series,
    muted_author_keys,
    muted_authors_list,
    normalize_muted_author_entry,
    muted_genre_keys,
    muted_genres_list,
    merge_content_warnings_notes,
    remove_content_warning_term,
    set_content_warning_mode,
    earliest_completion_read_at_map,
    unfollow_author,
    muted_series_list,
    external_link_templates_list,
    fetch_book_quotes_map,
    fetch_earliest_read_at_map,
    fetch_read_completions_map,
    mark_quote_surfaced,
    resolve_earliest_read_at,
    mutate_external_link_templates,
    save_external_link_templates,
    MAX_FILTER_PRESET_ID_LENGTH,
    delete_personal_tag,
    mutate_reading_goal,
    mutate_saved_filter_presets,
    reading_goals_map,
    rename_personal_tag,
    saved_filter_presets_list,
    select_resurfaced_quote,
    validate_reading_goal_year,
    summarize_personal_tags,
    serialize_book_quote,
    serialize_read_completion,
    sync_latest_completion_from_read,
    sync_read_from_completions,
    unmute_author,
    unmute_genre,
    unmute_series,
    upsert_read_completion,
    upsert_setting,
    upsert_settings,
    verify_restore_fence,
)
from .book_quotes import (
    escape_like_pattern,
    validate_quote_location,
    validate_quote_note,
    validate_quote_text,
)
from .quote_import import (
    commit_quote_import,
    preview_quote_import,
)
from .backups import (
    BackupError,
    RESTORE_FENCE_DETAIL,
    RecoveryHoldError,
    backup_scheduler_loop,
    backup_status,
    compact_database,
    create_auth_backup,
    create_backup,
    has_pending_auth_backup_scrubs,
    has_restore_journal,
    identity_backup_status,
    recover_interrupted_restore,
    restore_backup,
    retry_pending_auth_backup_scrubs,
    engine_process_lock,
)
from .decision_evidence import (
    EVIDENCE_SCHEMA_VERSION,
    set_evidence_rotation_enabled,
)
from .reading_challenges import (
    ChallengeNotFoundError,
    ChallengePromptNotFoundError,
    clear_unshortlisted_candidate_prompts,
    clear_unshortlisted_candidate_prompts_returning_ids,
    create_challenge_prompt,
    create_reading_challenge,
    delete_challenge_prompt,
    delete_reading_challenge,
    list_reading_challenges,
    list_shortlist_book_options,
    parse_cleared_challenge_prompt_ids,
    reorder_challenge_prompts,
    restore_unshortlisted_candidate_prompts,
    serialize_cleared_challenge_prompt_ids,
    update_challenge_prompt,
    update_reading_challenge,
)
from .scoring_batch_lineage import candidates_need_scoring_lineage_refresh
from .rebuild_scheduling import (
    enqueue_followup_job,
    ensure_superseded_job_followup,
    schedule_eager_rescore_if_needed,
    schedule_embedding_rebuild_for_target_change,
    should_schedule_embedding_rebuild,
)
from .maintenance import set_storage_retention_enabled
from .embeddings import (
    EmbeddingTargetFence,
    EmbeddingTargetSupersededError,
    FASTEMBED_MODEL_PRESETS,
    FastEmbedder,
    IN_PROCESS_EMBEDDING_BACKENDS,
    SEMANTIC_QUERY_TIMEOUT_SECONDS,
    SEMANTIC_SEARCH_MIN_SIMILARITY,
    SentenceTransformerEmbedder,
    canonical_embedding_endpoint_key,
    discover_embedding_models,
    embedding_allowed_hosts,
    embedding_target_fence_from_settings,
    embedding_target_fence_scope,
    get_cached_semantic_query_vector,
    get_embedder,
    normalize_semantic_query_text,
    put_cached_semantic_query_vector,
    read_embedding_target_fence,
    resolve_embedding_target,
    sanitize_embedding_error,
    verify_embedding_target_fence,
)
from .covers import (
    canonical_book_source_url,
    fallback_cover_url,
    parse_page_count,
    search_catalog_books,
    validate_google_books_api_key,
)
from . import ingestion
from .ingestion import (
    ExistingReadReconciler,
    _parse_utc_timestamp,
    apply_eligible_source_attribution,
    candidate_metadata_refresh_remaining,
    candidate_untagged_and_awaiting_metadata_refresh,
    genres_match_source_filters,
    has_candidate_sources_table,
    import_csv,
    import_goodreads_rss,
    preview_csv,
    validate_goodreads_rss_url,
    append_pasted_source,
    ingest_pasted_source,
    load_verified_read_metadata_rows_in_connection,
    normalize_source_filters,
    parse_pasted_book_list_detailed,
    preview_source,
    read_metadata_refresh_remaining,
    read_work_identities_refresh_remaining,
    read_identity_rows_with_current_verified_work_ids,
    refresh_read_metadata,
    refresh_read_work_identities,
    refresh_missing_candidate_metadata,
    resolve_eligible_candidate_sources,
    scan_source,
    source_sync_context,
    transition_matching_shortlist_candidates_to_read,
)
from .http_bounds import (
    JSON_CONTENT_TYPES,
    ResponseBoundsError,
    ResponseTooLargeError,
    iter_bounded_bytes_async,
    stream_json_async,
)
from .security import (
    looks_like_local_host,
    parse_allowed_hosts,
    resolve_service_target_async,
    safe_error_message,
    send_pinned_bytes_async,
    validate_public_url,
    validate_service_url,
)
from .opml import (
    OPML_FILENAME,
    OPML_MAX_BYTES,
    OPMLTooLargeError,
    _canonical_url_key,
    export_sources_opml,
    import_opml_sources,
    shutdown_opml_resolver,
)
from .jobs import (
    QUALITY_RECOVERY_MANUAL_KEY,
    QUALITY_RETRY_QUARANTINED_BEFORE_KEY,
    enqueue_job,
    fenced_write_transaction,
    recover_orphaned_running_jobs,
    run_fenced_write_stage,
    verify_active_job_claim,
    worker_loop,
)
from .password_hasher import is_disconnect_signaled
from .scoring import (
    DORMANT_CHECK_STATUS,
    MANUAL_CHECK_SOURCE_KIND,
    UnresolvedIsbnError,
    _cached_vector_values,
    annotate_catalog_matches_with_library_status,
    cached_vectors,
    rebuild_all_embeddings,
    score_all,
    score_single_book,
)
from .read_profile import ReadProfile, normalized_vector_matrix, prepare_read_profile
from .ranking import (
    normalize_explanation_items,
    rank_candidates_with_profile,
)
_SCORING_CACHED_VECTORS = cached_vectors
from .secret_diagnostics import (
    decode_setting_value,
    filter_untouched_unreadable_writes,
)
from .secret_migration import migrate_profile_secrets
from .secrets import (
    migrate_auth_registry_key,
    validate_startup_secret_key,
)
from .librarr import (
    StreamingUnsupportedError,
    canonical_librarr_url,
    download as librarr_download,
    download_idempotency_key,
    librarr_result_identity,
    librarr_result_title,
    normalize_media_type,
    open_search_stream as librarr_open_search_stream,
    sanitize_librarr_error,
    search as librarr_search,
    test_connection as librarr_test_connection,
    wishlist_idempotency_key,
)
from .exploration import epsilon_tail_explore, exploration_rng
from .impression_fatigue import (
    apply_impression_fatigue,
    load_unacted_visible_impression_counts,
)
from .digest import (
    digest_config,
    digest_is_due,
    digest_preview,
    has_digest_channel_credentials,
    retry_delivery,
    safe_digest_settings,
    send_digest,
    validate_digest_channel_credentials,
    validate_digest_config,
)
from .decision_evidence import (
    POLICY_VERSION as DECISION_POLICY_VERSION,
    archive_recommendation_event,
    build_decision_evidence,
    load_decision_evidence,
    purge_recommendation_evidence,
    retract_recommendation_outcome_evidence,
)
from .event_reversals import (
    FEEDBACK_DECISION_OUTCOME_LABEL_KINDS,
    SHORTLIST_OUTCOME_LABEL_KINDS,
    active_rejected_candidate_sql,
    event_not_undo_compensation_sql,
    event_not_undone_feedback_sql,
    feedback_active_sql,
    is_feedback_undone,
)
from .learning import (
    EVENT_TYPES,
    HISTORICAL_READ_SOURCES,
    active_save_run_id_in_connection,
    active_save_run_ids_in_connection,
    create_recommendation_run,
    is_discovery_run_metadata,
    load_read_events_for_read_in_connection,
    reconcile_read_outcomes_in_connection,
    record_event_in_connection,
    record_events,
    resolve_preceding_discover_impression_in_connection,
    restore_event_outcome_in_connection,
    select_best_candidate_for_read_in_connection,
    validate_candidate_run_id,
    validated_iana_timezone,
    _event_marked_historical,
    _event_read_timezone,
    _find_latest_impression,
    _impression_cutoff_us,
    _impression_sort_key,
    _latest_preceding_impression_before_cutoff,
    _normalized_read_rating,
    _read_label,
    _read_time,
    _run_impression,
    _validate_identifier,
)
from .world_coverage import (
    normalize_country,
    normalize_original_language,
    validate_country_input,
    validate_original_language_input,
)
from .read_dates import normalized_date_sql, read_day
from .publication_year_metadata import attach_publication_years
from .recommendation_filters import (
    MAX_PUBLICATION_YEAR,
    MIN_PUBLICATION_YEAR,
    _classify_release_status as _classify_release_status,
    _matches_recommendation_filter,
    _normalize_author_familiarity,
    _normalize_first_publication_year,
    _normalize_series_mode,
    _parse_json_list,
    _parse_publication_year as _parse_publication_year,
    _parse_release_date_sort_parts,
    hydrate_recommendation_series_labels as _shared_hydrate_recommendation_series_labels,
    load_candidate_provenance_series_tags as _load_candidate_provenance_series_tags,
    release_date_sort_key,
)
from .interaction_personalization import (
    load_interaction_events,
    load_cached_candidate_vectors,
    personalize_recommendations,
)
from .discovery_slate import (
    MAX_DISPLACEMENT as DISCOVERY_SLATE_MAX_DISPLACEMENT,
    diversify_discovery_slate,
    empty_diagnostics as empty_discovery_slate_diagnostics,
)
from .associations import run_association_provider
from .association_sources.openlibrary import OpenLibraryListProvider
from .association_sources.librarything import LibraryThingProvider
from .association_sources.google_books import GoogleBooksAssociatedProvider
from .quality import (
    CATALOG_QUARANTINE_RETRY_DAYS,
    DYNAMIC_OVERLAP_FLAGS,
    QUALITY_AUDIT_BATCH_SIZE,
    QUALITY_SWEEP_ACTIVE_KEY,
    _HIDDEN_USER_DISMISSAL_GUARD_SQL,
    _due_candidate_quality_breakdown,
    _parse_flags_list,
    _parse_quality_flags,
    _scan_due_candidate_quality,
    _strip_dynamic_flags,
    _utc_audit_timestamp,
    audit_candidates,
    candidate_quality_audit_remaining,
    configure_candidate_quality_sweep,
    finish_candidate_quality_batch,
    get_candidate_quality_sweep_status,
    has_candidate_quality_audit_candidates,
    intrinsic_local_rejection_flags,
    is_eligible_decision_row,
    is_intrinsically_rejected_candidate,
    prepare_candidate_quality_batch,
    quality_summary,
    reconcile_hidden_candidates,
    reconcile_reenabled_sources,
    _projected_verified_identity_row,
    active_decision_identity_index,
    suppressed_shelf_identity_index,
)
from . import llm_reranker
from .llm_scoring import (
    JOB_KIND as LLM_SCORING_JOB_KIND,
    queue_llm_scoring_if_needed,
    refresh_llm_scores,
)
from .llm_reranker import (
    apply_llm_rerank_adjustments,
    apply_llm_rerank_order,
    clear_llm_rerank_cache,
    is_custom_llm_endpoint,
    rerank_with_llm_sync as _default_rerank_with_llm_sync,
    resolve_llm_rerank_credentials,
)

rerank_with_llm_sync = _default_rerank_with_llm_sync
from dataclasses import replace as dataclass_replace
from .identity import (
    AsymmetricIdentityLookup,
    ReadIdentityIndex,
    StartedSeriesIndex,
    WorkIdentityIndex,
    _folded_author_match_key,
    _isbn_match_keys,
    _series_volume_sort_key,
    book_author_display_map,
    book_author_identity_key,
    book_author_identity_keys,
    book_canonical_author_key,
    book_identity,
    book_openlibrary_work_id,
    book_row_exact_and_prefix_match_keys,
    candidate_quality_identity_projection,
    canonical_series_key,
    derive_series_label,
    derive_series_metadata,
    derive_series_metadata_from_label,
    match_candidates_by_read_id,
    read_metadata_identity_hash,
)
from .isbn import canonical_isbn, isbn_parts, looks_like_isbn_query
from .subjects import normalize_subjects
from . import profiles as identity_store
from .oidc import (
    CodedHTTPException,
    build_authorization_url,
    oidc_client,
)
from .tenancy import (
    ProfileDeletedError,
    current_profile_id,
    current_session_id,
    profile_database_path,
    profile_scope,
    session_scope,
    unbind_restore_epoch,
)

SOURCE_SYNC_MIN_HOURS = 0
SOURCE_SYNC_MAX_HOURS = 720
SOURCE_SYNC_ERROR_RETRY_SECONDS = 6 * 60 * 60
GOODREADS_RSS_MAX_ATTEMPTS = 3
SCHEDULER_INITIAL_DELAY_SECONDS = 5
SCHEDULER_POLL_SECONDS = 60
LIFESPAN_SHUTDOWN_TIMEOUT_SECONDS = 20.0
ENRICHMENT_RETRY_POLL_SECONDS = 300
QUALITY_RECOVERY_CHAIN_BUDGET_SECONDS = 120.0
QUALITY_RECOVERY_CHAIN_STARTED_AT_KEY = "candidate_quality_recovery_chain_started_at"
QUALITY_RECOVERY_CHAIN_DEFERRED_UNTIL_KEY = "candidate_quality_recovery_deferred_until"
from .read_dates import GOODREADS_RSS_SYNC_HOUR_UTC
LOGGER = logging.getLogger(__name__)

_SETUP_LINK_TOKEN_RE = re.compile(r"(/auth/setup-link/+)[^/?#\s\"']+")
_FEED_TOKEN_PATH_RE = re.compile(r"(/feeds/+)[^/?#\s\"']+")


def _redact_access_log_tokens(value: str) -> str:
    if "/auth/setup-link/" in value:
        value = _SETUP_LINK_TOKEN_RE.sub(r"\1[redacted]", value)
    if "/feeds/" in value:
        value = _FEED_TOKEN_PATH_RE.sub(r"\1[redacted]", value)
    return value


class RedactSetupLinkTokensFilter(logging.Filter):
    """Keep single-use setup/reset and feed bearer tokens out of uvicorn access logs."""

    def filter(self, record: logging.LogRecord) -> bool:
        def redact(value):
            if isinstance(value, str):
                return _redact_access_log_tokens(value)
            return value

        if isinstance(record.args, tuple):
            record.args = tuple(redact(arg) for arg in record.args)
        elif isinstance(record.args, dict):
            record.args = {key: redact(arg) for key, arg in record.args.items()}

        if not record.args:
            record.msg = redact(record.msg)
            return True

        try:
            formatted = record.getMessage()
        except Exception:
            record.msg = redact(record.msg)
            return True

        redacted_formatted = _redact_access_log_tokens(formatted)
        if redacted_formatted != formatted:
            record.msg = redacted_formatted
            record.args = ()
        return True


def install_access_log_redaction() -> None:
    access_logger = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, RedactSetupLinkTokensFilter) for f in access_logger.filters):
        access_logger.addFilter(RedactSetupLinkTokensFilter())
_recovery_clock = time.time


class LocalLoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=160)
    password: str = Field(min_length=1, max_length=1024)


class InitialAdminIn(LocalLoginIn):
    display_name: str = Field(default="", max_length=160)


class AccountProfileIn(BaseModel):
    display_name: str = Field(default="", max_length=160)


class UsernameChangeIn(BaseModel):
    username: str = Field(min_length=1, max_length=160)
    current_password: str = Field(default="", max_length=1024)


class PasswordChangeIn(BaseModel):
    username: str | None = Field(default=None, max_length=160)
    current_password: str = Field(default="", max_length=1024)
    new_password: str = Field(min_length=12, max_length=1024)


class AccountCreateIn(BaseModel):
    username: str = Field(min_length=1, max_length=160)
    password: str | None = Field(default=None, max_length=1024)
    display_name: str = Field(default="", max_length=160)
    role: Literal["user", "admin"] = "user"


class AccountPasswordIn(BaseModel):
    password: str = Field(min_length=12, max_length=1024)


class SetupLinkRedeemIn(BaseModel):
    password: str = Field(min_length=12, max_length=1024)


class AccountDeleteIn(BaseModel):
    current_password: str = Field(default="", max_length=1024)
    confirm: str | None = Field(default=None, max_length=32)


class HistoryResetIn(BaseModel):
    current_password: str = Field(default="", max_length=1024)
    confirm: str | None = Field(default=None, max_length=32)


class AdminAccountDeleteIn(BaseModel):
    current_password: str = Field(default="", max_length=1024)
    confirm_username: str | None = Field(default=None, max_length=160)


class AdminAccountRoleIn(BaseModel):
    role: Literal["user", "admin"]
    current_password: str = Field(default="", max_length=1024)
    confirm_username: str | None = Field(default=None, max_length=160)


class AdminSetupLinkIn(BaseModel):
    current_password: str = Field(default="", max_length=1024)


class SessionReauthIn(BaseModel):
    current_password: str = Field(default="", max_length=1024)


class CandidateAuditIn(BaseModel):
    mode: Literal["incremental", "full"] | None = None
    dry_run: bool = False
    count_only: bool = False
    only_pending: bool | None = None
    retry: bool = False
    retry_quarantined: bool = False
    limit: int | None = Field(default=None, ge=1, le=500)


def _profile_needs_initial_sync() -> bool:
    if source_sync_interval_hours() <= 0:
        return False
    with connect() as con:
        already_initialized = con.execute(
            """
            SELECT
                EXISTS(
                    SELECT 1 FROM sources
                    WHERE kind NOT IN ('builtin', 'association')
                      AND (last_scanned_at IS NOT NULL OR last_attempted_at IS NOT NULL)
                )
                OR EXISTS(SELECT 1 FROM candidates)
                OR EXISTS(
                    SELECT 1 FROM jobs
                    WHERE (kind IN ('sync', 'sync_due') OR kind LIKE 'source:%')
                      AND status IN ('complete', 'done', 'failed')
                )
            """
        ).fetchone()[0]
        if already_initialized:
            return False
        has_enabled_source = con.execute(
            """
            SELECT EXISTS(
                SELECT 1 FROM sources
                WHERE enabled = 1 AND kind NOT IN ('builtin', 'association')
            )
            """
        ).fetchone()[0]
        return bool(has_enabled_source)


def _ensure_profile_database(profile_id: str, *, queue_initial_sync: bool = True):
    with profile_scope(profile_id):
        recover_interrupted_restore()
        initialize(seed_demo=profile_id == "legacy")
        try:
            migrate_profile_secrets()
        except Exception:
            LOGGER.warning(
                "Could not complete profile secret migration for %s; compatibility fallback keys remain active",
                profile_id,
            )
        if (
            queue_initial_sync
            and profile_id != "legacy"
            and _profile_needs_initial_sync()
        ):
            enqueue_job("sync", dedupe=True)


def _principal(request):
    account = getattr(request.state, "account", None)
    if account is None:
        raise HTTPException(401, "Authentication required")
    return account


_normalize_ip = identity_store._normalize_ip


def _verified_client_ip(request: Request, *, service_authenticated: bool = False) -> str:
    peer_host = request.client.host if request.client and request.client.host else ""
    if service_authenticated:
        forwarded = _normalize_ip(request.headers.get("x-bookward-client-ip"))
        if forwarded:
            return forwarded
    normalized_peer = _normalize_ip(peer_host)
    if normalized_peer:
        return normalized_peer
    return peer_host[:80] if peer_host else "unknown"


SERVICE_AUTH_MISMATCH_CODE = "service_auth_mismatch"
SERVICE_AUTH_MISMATCH_DETAIL = (
    "Engine service authentication mismatch. Verify that ENGINE_SERVICE_SECRET "
    "on the web server matches AFTERWORD_SERVICE_SECRET on the engine."
)
SERVICE_AUTH_WARN_COOLDOWN_SECONDS = 60.0
_service_auth_warn_clock = time.monotonic
_service_auth_warn_lock = threading.Lock()
_service_auth_last_warn_monotonic: float | None = None
_service_auth_suppressed_count: int = 0


def _reset_service_auth_warning_state() -> None:
    global _service_auth_last_warn_monotonic, _service_auth_suppressed_count
    with _service_auth_warn_lock:
        _service_auth_last_warn_monotonic = None
        _service_auth_suppressed_count = 0


OIDC_WARNING_CODES: frozenset[str] = frozenset(
    {
        "oidc_misconfigured",
        "oidc_provider_error",
        "oidc_provider_unavailable",
    }
)
OIDC_WARN_COOLDOWN_SECONDS = 60.0
_oidc_warn_clock = time.monotonic
_oidc_warn_lock = threading.Lock()
_oidc_last_warn_monotonic: dict[str, float] = {}
_oidc_suppressed_counts: dict[str, int] = {}


def _reset_oidc_warning_state() -> None:
    with _oidc_warn_lock:
        _oidc_last_warn_monotonic.clear()
        _oidc_suppressed_counts.clear()


def _record_oidc_coded_warning(code: str, status_code: int, detail: str, path: str) -> None:
    if code not in OIDC_WARNING_CODES:
        return
    now = _oidc_warn_clock()
    with _oidc_warn_lock:
        last_warn = _oidc_last_warn_monotonic.get(code)
        if last_warn is not None and (now - last_warn) < OIDC_WARN_COOLDOWN_SECONDS:
            _oidc_suppressed_counts[code] = _oidc_suppressed_counts.get(code, 0) + 1
            return
        suppressed = _oidc_suppressed_counts.pop(code, 0)
        _oidc_last_warn_monotonic[code] = now
    safe_path = _sanitize_log_path((path or "").split("?", 1)[0].split("#", 1)[0])
    safe_detail = re.sub(r"[\x00-\x1f\x7f]", "", detail or "")[:160]
    for raw_secret in (
        settings.oidc_client_secret,
        settings.service_secret,
        settings.secret_key,
    ):
        secret = (raw_secret or "").strip()
        if secret:
            safe_detail = safe_detail.replace(secret, "[redacted]")
    if suppressed > 0:
        LOGGER.warning(
            "OIDC request failed (status=%d, code=%s) on %s: %s "
            "(%d similar OIDC failures suppressed).",
            status_code,
            code,
            safe_path,
            safe_detail,
            suppressed,
        )
    else:
        LOGGER.warning(
            "OIDC request failed (status=%d, code=%s) on %s: %s",
            status_code,
            code,
            safe_path,
            safe_detail,
        )


def _configured_service_secret() -> str:
    return (settings.service_secret or "").strip()


def _sanitize_log_path(path: str) -> str:
    cleaned = re.sub(r"[\x00-\x1f\x7f]", "", path or "")
    cleaned = _redact_access_log_tokens(cleaned)
    return cleaned[:120] or "/"


def _record_service_auth_mismatch_warning(reason: str, path: str) -> None:
    global _service_auth_last_warn_monotonic, _service_auth_suppressed_count
    now = _service_auth_warn_clock()
    with _service_auth_warn_lock:
        if (
            _service_auth_last_warn_monotonic is not None
            and (now - _service_auth_last_warn_monotonic) < SERVICE_AUTH_WARN_COOLDOWN_SECONDS
        ):
            _service_auth_suppressed_count += 1
            return
        suppressed = _service_auth_suppressed_count
        _service_auth_suppressed_count = 0
        _service_auth_last_warn_monotonic = now
    safe_path = _sanitize_log_path(path)
    if suppressed > 0:
        LOGGER.warning(
            "Service authentication mismatch (%s, code=%s) on %s: verify ENGINE_SERVICE_SECRET "
            "on the web server matches AFTERWORD_SERVICE_SECRET on the engine "
            "(%d mismatched requests suppressed).",
            reason,
            SERVICE_AUTH_MISMATCH_CODE,
            safe_path,
            suppressed,
        )
    else:
        LOGGER.warning(
            "Service authentication mismatch (%s, code=%s) on %s: verify ENGINE_SERVICE_SECRET "
            "on the web server matches AFTERWORD_SERVICE_SECRET on the engine.",
            reason,
            SERVICE_AUTH_MISMATCH_CODE,
            safe_path,
        )


def _service_auth_mismatch_response(reason: str, path: str) -> JSONResponse:
    _record_service_auth_mismatch_warning(reason, path)
    return JSONResponse(
        {
            "detail": SERVICE_AUTH_MISMATCH_DETAIL,
            "code": SERVICE_AUTH_MISMATCH_CODE,
        },
        status_code=403,
        headers={
            "cache-control": "no-store",
            "x-bookward-error-code": SERVICE_AUTH_MISMATCH_CODE,
        },
    )


def _verify_service_auth(request: Request) -> tuple[JSONResponse | None, bool]:
    expected = _configured_service_secret()
    header_values = request.headers.getlist("x-bookward-service")
    path = request.url.path
    if not expected:
        if header_values:
            return _service_auth_mismatch_response("unexpected_service_header", path), False
        return None, False
    if not header_values:
        return _service_auth_mismatch_response("missing_service_header", path), False
    if len(header_values) > 1:
        return _service_auth_mismatch_response("mismatched_service_secret", path), False
    supplied = header_values[0].strip()
    if not supplied:
        return _service_auth_mismatch_response("missing_service_header", path), False
    if not hmac.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8")):
        return _service_auth_mismatch_response("mismatched_service_secret", path), False
    return None, True


def _warn_if_shared_rate_limit_bucket() -> None:
    if not _configured_service_secret():
        LOGGER.warning(
            "AFTERWORD_SERVICE_SECRET is not set; x-bookward-client-ip headers are ignored "
            "and sign-in rate limiting shares the caller peer IP bucket. Set ENGINE_SERVICE_SECRET "
            "(and ADDRESS_HEADER behind a reverse proxy) for per-client IP isolation."
        )


def _request_client_ip(request: Request) -> str:
    resolved = getattr(request.state, "client_ip", None)
    if resolved:
        return resolved
    return _verified_client_ip(request)


def _request_client_label(request: Request) -> str:
    if getattr(request.state, "service_authenticated", False):
        forwarded = request.headers.get("x-bookward-client-label")
        if forwarded and forwarded.strip() in identity_store.ALLOWED_CLIENT_LABELS:
            return identity_store.normalize_client_label(forwarded)
    return identity_store.parse_client_label(request.headers.get("user-agent"))


def _trusted_session_ip_prefix(request: Request) -> str:
    if not getattr(request.state, "service_authenticated", False):
        return ""
    forwarded = _normalize_ip(request.headers.get("x-bookward-client-ip"))
    if not forwarded:
        return ""
    return identity_store.mask_session_ip_prefix(forwarded)


def _issue_session(
    account_id: str,
    request: Request,
    *,
    auth_method: Literal["password", "oidc"],
) -> tuple[str, dict]:
    return identity_store.create_session(
        account_id,
        client_label=_request_client_label(request),
        auth_method=auth_method,
        ip_prefix=_trusted_session_ip_prefix(request),
    )


def _session_token_hash(account: dict, request: Request) -> str:
    stored = account.get("session_token_hash")
    if isinstance(stored, str) and stored:
        return stored
    raw = request.headers.get("x-bookward-session") or ""
    if not raw:
        return ""
    return hashlib.sha256(raw.encode()).hexdigest()


def _require_admin(request):
    account = _principal(request)
    if account["role"] != "admin":
        raise HTTPException(403, "Administrator access required")
    return account


def _has_recent_authentication(account: dict) -> bool:
    if identity_store.is_enrollment_verified(account.get("enrollment_verified_at")):
        return True
    try:
        authenticated_at = datetime.fromisoformat(account.get("session_created_at", ""))
    except (TypeError, ValueError):
        return False
    return datetime.now(UTC) - authenticated_at <= timedelta(minutes=10)


def _require_recent_authentication(
    account, message: str = "Sign in again before adding a login method"
):
    if identity_store.is_enrollment_verified(account.get("enrollment_verified_at")):
        return
    try:
        authenticated_at = datetime.fromisoformat(account.get("session_created_at", ""))
    except (TypeError, ValueError):
        raise HTTPException(401, "Sign in again to confirm this change")
    if datetime.now(UTC) - authenticated_at > timedelta(minutes=10):
        raise HTTPException(401, message)


def _request_disconnect_checker(request: Request):
    return getattr(request.state, "is_client_disconnected", request.is_disconnected)


async def _is_request_disconnected(request: Request | None) -> bool:
    if request is None:
        return False
    checker = _request_disconnect_checker(request)
    if await is_disconnect_signaled(checker):
        return True
    is_disconnected = getattr(request, "is_disconnected", None)
    if is_disconnected is not None and checker is not is_disconnected:
        return await is_disconnect_signaled(is_disconnected)
    return False


async def _verify_account_confirmation(
    account: dict,
    current_password: str,
    request: Request,
    *,
    require_enrollment_when_unconfigured: bool = False,
) -> dict:
    methods = await asyncio.to_thread(identity_store.auth_methods, account["id"])
    local_username = bool(
        methods.get(
            "has_local_username",
            account.get(
                "has_local_username",
                identity_store.has_local_username(account.get("username")),
            ),
        )
    )
    if methods["password_enabled"] and local_username:
        session_hash = _session_token_hash(account, request)
        try:
            verified = await identity_store.authenticate_local_async(
                account["username"],
                current_password,
                f"session:{session_hash}",
                scope="session",
                client_address=_request_client_ip(request),
                is_disconnected=_request_disconnect_checker(request),
            )
        except identity_store.LoginRateLimitError as exc:
            raise HTTPException(
                429,
                str(exc),
                headers={"Retry-After": str(exc.retry_after_seconds)},
            ) from exc
        if not verified or verified["id"] != account["id"]:
            raise HTTPException(401, "Current password is incorrect")
    elif require_enrollment_when_unconfigured:
        _require_enrollment_verification(account)
    else:
        _require_recent_authentication(account, "Sign in again to confirm this change")
    return methods


def _require_enrollment_verification(account):
    if not identity_store.is_enrollment_verified(account.get("enrollment_verified_at")):
        raise HTTPException(401, "Confirm with single sign-on before adding a local password")


async def _verify_admin_step_up(
    admin: dict,
    current_password: str,
    request: Request,
) -> None:
    if current_password:
        await _verify_account_confirmation(admin, current_password, request)
        await asyncio.to_thread(
            identity_store.mark_session_enrollment_verified,
            request.headers.get("x-bookward-session"),
        )
        return
    if _has_recent_authentication(admin):
        return
    raise HTTPException(401, "Confirm your identity to sign out user sessions")


def _mark_private_no_store(response: Response) -> None:
    """Prevent shared/private caching while preserving stream directives."""
    content_type = response.headers.get("content-type", "").lower()
    if content_type.startswith("text/event-stream"):
        directives = [item.strip() for item in response.headers.get("cache-control", "").split(",") if item.strip()]
        directives = [item for item in directives if item.casefold() != "public"]
        folded = {item.casefold() for item in directives}
        for required in ("private", "no-store"):
            if required not in folded:
                directives.append(required)
        response.headers["cache-control"] = ", ".join(directives)
    elif response.headers.get("cache-control", "").strip().casefold() == "no-store":
        response.headers["cache-control"] = "no-store"
    else:
        response.headers["cache-control"] = "private, no-store"


def source_sync_interval_hours(private=None):
    """Return the persisted permanent-source cadence in hours.

    ``0`` means manual-only. Keeping the value in SQLite makes the schedule
    portable across Docker restarts while the environment setting remains a
    useful first-install default.
    """

    if private is None:
        private = private_settings()
    raw = private.get(
        "source_sync_interval_hours", str(settings.source_sync_interval_hours)
    )
    try:
        value = int(raw)
    except (TypeError, ValueError):
        value = settings.source_sync_interval_hours
    return max(SOURCE_SYNC_MIN_HOURS, min(SOURCE_SYNC_MAX_HOURS, value))


def _one_time_source_completed(source) -> bool:
    last_status = str(source["last_status"] or "")
    if last_status.startswith("deferred:"):
        return False
    return bool(
        source["last_scanned_at"]
        or (
            source["last_attempted_at"]
            and last_status in {"empty:0", "filtered:0", "unverified:0"}
        )
    )


def source_sync_due_sources(now=None):
    """Return enabled permanent sources and retryable failed or deferred one_time web sources due for a scheduled scan."""

    interval = source_sync_interval_hours()
    if interval <= 0:
        return []
    now = now or datetime.now(UTC)
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    sources = rows(
        "SELECT * FROM sources WHERE enabled=1 AND ("
        "(kind NOT IN ('builtin','association','pasted') AND lifecycle='permanent') "
        "OR ("
        "kind='web' AND lifecycle='one_time' AND ("
        "(last_scanned_at IS NULL AND COALESCE(last_status,'') LIKE 'error:%') "
        "OR COALESCE(last_status,'') LIKE 'deferred:%'"
        "))) "
        "ORDER BY id ASC"
    )
    due = []
    for source in sources:
        if source["lifecycle"] == "one_time" and _one_time_source_completed(source):
            continue
        attempt_at = source["last_attempted_at"] or source["last_scanned_at"]
        if not attempt_at:
            due.append(source)
            continue
        try:
            last = datetime.fromisoformat(str(attempt_at))
        except ValueError:
            due.append(source)
            continue
        if last.tzinfo is None:
            last = last.replace(tzinfo=UTC)
        last_status = str(source["last_status"] or "")
        if last_status.startswith("error:") or last_status.startswith("deferred:"):
            if now - last >= timedelta(seconds=SOURCE_SYNC_ERROR_RETRY_SECONDS):
                due.append(source)
            continue
        if source["lifecycle"] == "permanent" and now - last >= timedelta(hours=interval):
            due.append(source)
    return due


def source_sync_is_due():
    """Whether at least one enabled permanent source needs a scheduled scan."""

    return bool(source_sync_due_sources())


def active_job(kind: str):
    return row(
        "SELECT 1 FROM jobs WHERE kind=? AND status IN ('queued','running') LIMIT 1",
        (kind,),
    )


_SOURCE_SCAN_GENERATIONS: dict[tuple[str, int], int] = {}


def _source_scan_generation_key(source_id: int) -> tuple[str, int]:
    return (str(profile_database_path()), int(source_id))


def _source_scan_generation(source_id: int) -> int:
    return _SOURCE_SCAN_GENERATIONS.get(_source_scan_generation_key(source_id), 0)


def _bump_source_scan_generation(source_id: int) -> None:
    key = _source_scan_generation_key(source_id)
    _SOURCE_SCAN_GENERATIONS[key] = _SOURCE_SCAN_GENERATIONS.get(key, 0) + 1


def _get_quality_recovery_setting_float(key: str) -> float | None:
    raw = private_setting(key, "").strip()
    if not raw:
        return None
    try:
        return float(raw)
    except ValueError:
        return None


def _set_quality_recovery_settings(**values: str) -> None:
    upsert_settings(values)


def _is_quality_recovery_deferred(now: float | None = None) -> bool:
    deferred_until = _get_quality_recovery_setting_float(QUALITY_RECOVERY_CHAIN_DEFERRED_UNTIL_KEY)
    if deferred_until is None:
        return False
    current = _recovery_clock() if now is None else now
    return current < deferred_until and (deferred_until - current) <= (ENRICHMENT_RETRY_POLL_SECONDS * 2)


def _has_due_quality_recovery() -> bool:
    retry_cutoff = private_setting(QUALITY_RETRY_QUARANTINED_BEFORE_KEY, "").strip()
    if retry_cutoff:
        return has_candidate_quality_audit_candidates(
            include_quarantined=True,
            quarantine_before=retry_cutoff,
        )
    return has_candidate_quality_audit_candidates()


_DEFAULT_HAS_DUE_QUALITY_RECOVERY = _has_due_quality_recovery


def _enqueue_candidate_quality_followup(*, connection=None):
    if not _is_quality_recovery_deferred() and _has_due_quality_recovery():
        return enqueue_followup_job("candidate_quality_recovery", connection=connection)
    return None


@scheduler_fenced(default=dict)
def _queue_due_enrichment_retries():
    """Schedule bounded retry jobs without performing provider requests here."""

    queued = {}
    now_ts = _recovery_clock()
    if (
        not active_job("candidate_quality")
        and not active_job("candidate_quality_recovery")
        and not _is_quality_recovery_deferred(now_ts)
        and _has_due_quality_recovery()
    ):
        started = _get_quality_recovery_setting_float(QUALITY_RECOVERY_CHAIN_STARTED_AT_KEY)
        updates: dict[str, str] = {
            QUALITY_RECOVERY_CHAIN_DEFERRED_UNTIL_KEY: "",
            QUALITY_RECOVERY_MANUAL_KEY: "",
        }
        if started is not None and (
            started > now_ts or (now_ts - started) >= QUALITY_RECOVERY_CHAIN_BUDGET_SECONDS
        ):
            updates[QUALITY_RECOVERY_CHAIN_STARTED_AT_KEY] = ""
        with transaction() as con:
            upsert_settings(updates, connection=con)
            queued["candidate_quality_recovery"] = enqueue_job(
                "candidate_quality_recovery", dedupe=True, connection=con
            )
    if not active_job("metadata") and candidate_metadata_refresh_remaining():
        queued["metadata"] = enqueue_job("metadata", dedupe=True)
    if not active_job("read_metadata") and read_metadata_refresh_remaining():
        queued["read_metadata"] = enqueue_job("read_metadata", dedupe=True)
    return queued


@scheduler_fenced()
def queue_digest_if_due():
    """Schedule a digest immediately after scoring, when its window is open."""

    try:
        verify_restore_fence(for_write=True)
        verify_active_job_claim()
        if digest_is_due(private_settings()) and not active_job("digest"):
            with fenced_write_transaction() as con:
                existing = con.execute(
                    "SELECT id FROM jobs WHERE kind='digest' AND status IN ('queued','running') LIMIT 1"
                ).fetchone()
                if existing:
                    return existing[0]
                job_id = str(uuid.uuid4())
                con.execute(
                    "INSERT INTO jobs(id,kind,status) VALUES(?,'digest','queued')",
                    (job_id,),
                )
                return job_id
    except (RestoreEpochError, ProfileDeletedError, JobClaimError):
        raise
    except Exception:
        return None
    return None


def _run_with_profile_scheduler_fence(
    profile_id: str, action: Callable[[], object]
) -> None:
    with profile_scope(profile_id):
        lock = database_lock()
        with lock.scheduler_guard() as can_schedule, bind_request_restore_epoch():
            if not can_schedule or has_restore_journal():
                return
            with lock.try_shared() as acquired:
                if not acquired:
                    return
                action()


async def _run_profile_scheduler_loop(
    stop: asyncio.Event,
    *,
    scheduler_label: str,
    poll_profile: Callable[..., object],
    initial_delay_offset_seconds: int | float = 0,
    before_tick: Callable[[], tuple[Any, ...]] | None = None,
) -> None:
    try:
        await asyncio.wait_for(
            stop.wait(),
            timeout=SCHEDULER_INITIAL_DELAY_SECONDS + initial_delay_offset_seconds,
        )
    except TimeoutError:
        pass
    while not stop.is_set():
        tick_args = before_tick() if before_tick is not None else ()
        try:
            active_profiles = await asyncio.to_thread(identity_store.profile_ids)
        except Exception:
            LOGGER.exception("%s could not enumerate profiles", scheduler_label)
            active_profiles = []
        for profile_id in active_profiles:
            if stop.is_set():
                break
            try:
                await asyncio.to_thread(poll_profile, profile_id, *tick_args)
            except (ProfileDeletedError, RestoreEpochError):
                continue
            except Exception:
                # A transient profile database error must not stop schedules
                # for other profiles or terminate the scheduler.
                LOGGER.exception("%s failed for profile %s", scheduler_label, profile_id)
        try:
            await asyncio.wait_for(stop.wait(), timeout=SCHEDULER_POLL_SECONDS)
        except TimeoutError:
            pass


def _poll_source_schedule_for_profile(
    profile_id: str, check_enrichment_retries: bool
) -> None:
    def _poll() -> None:
        if (
            source_sync_is_due()
            and not active_job("sync")
            and not active_job("sync_due")
        ):
            enqueue_job("sync_due", dedupe=True)
        if check_enrichment_retries:
            _queue_due_enrichment_retries()

    _run_with_profile_scheduler_fence(profile_id, _poll)


async def source_scheduler_loop(stop):
    """Queue a single sync when permanent sources become due.

    The loop lives in the engine so Docker installs do not need cron or a
    host-specific scheduler. A minute-level poll is deliberately simple and
    bounded; the actual cadence is persisted in ``settings``.
    """

    next_enrichment_retry_check = 0.0

    def _before_source_tick() -> tuple[bool]:
        nonlocal next_enrichment_retry_check
        current_monotonic = asyncio.get_running_loop().time()
        check_enrichment_retries = current_monotonic >= next_enrichment_retry_check
        if check_enrichment_retries:
            next_enrichment_retry_check = (
                current_monotonic + ENRICHMENT_RETRY_POLL_SECONDS
            )
        return (check_enrichment_retries,)

    await _run_profile_scheduler_loop(
        stop,
        scheduler_label="Source scheduler",
        poll_profile=_poll_source_schedule_for_profile,
        before_tick=_before_source_tick,
    )


def _poll_digest_schedule_for_profile(profile_id: str) -> None:
    def _poll() -> None:
        if digest_is_due(private_settings()) and not active_job("digest"):
            enqueue_job("digest", dedupe=True)

    _run_with_profile_scheduler_fence(profile_id, _poll)


async def digest_scheduler_loop(stop):
    """Queue the configured weekly digest without relying on host cron."""

    await _run_profile_scheduler_loop(
        stop,
        scheduler_label="Digest scheduler",
        poll_profile=_poll_digest_schedule_for_profile,
        initial_delay_offset_seconds=2,
    )


@scheduler_fenced()
def queue_goodreads_rss_if_due(current_time=None):
    """Queue the nightly Goodreads feed sync and retry failures up to three times."""

    now = current_time or datetime.now(UTC)
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    now = now.astimezone(UTC)
    if now.hour < GOODREADS_RSS_SYNC_HOUR_UTC:
        return None
    if not private_settings().get("goodreads_rss_url", "").strip():
        return None

    sync_date = now.date().isoformat()
    with transaction() as con:
        active = con.execute(
            "SELECT id FROM jobs WHERE kind='goodreads_rss' "
            "AND status IN ('queued','running') LIMIT 1"
        ).fetchone()
        if active:
            return active["id"]
        last_scheduled_row = con.execute(
            "SELECT value FROM settings WHERE key='goodreads_rss_last_scheduled_date'"
        ).fetchone()
        last_scheduled_date = (
            str(last_scheduled_row["value"]).strip()
            if last_scheduled_row and last_scheduled_row["value"]
            else ""
        )
        if last_scheduled_date == sync_date:
            scheduled = con.execute(
                "SELECT id,status,attempts FROM jobs WHERE kind='goodreads_rss' "
                "AND date(created_at)=? ORDER BY created_at DESC, rowid DESC LIMIT 1",
                (sync_date,),
            ).fetchone()
            if scheduled:
                if scheduled["status"] in {"queued", "running", "complete"}:
                    return (
                        scheduled["id"] if scheduled["status"] != "complete" else None
                    )
                if scheduled["status"] == "failed":
                    if int(scheduled["attempts"] or 0) >= GOODREADS_RSS_MAX_ATTEMPTS:
                        return None
                    updated = con.execute(
                        "UPDATE jobs SET status='queued',error=NULL,finished_at=NULL "
                        "WHERE id=? AND status='failed' AND attempts<?",
                        (scheduled["id"], GOODREADS_RSS_MAX_ATTEMPTS),
                    ).rowcount
                    return scheduled["id"] if updated else None
        job_id = str(uuid.uuid4())
        con.execute(
            "INSERT INTO jobs(id,kind,status) VALUES(?,'goodreads_rss','queued')",
            (job_id,),
        )
        upsert_setting("goodreads_rss_last_scheduled_date", sync_date, connection=con)
        return job_id


def _poll_goodreads_rss_schedule_for_profile(profile_id: str) -> None:
    _run_with_profile_scheduler_fence(profile_id, lambda: queue_goodreads_rss_if_due())


async def goodreads_rss_scheduler_loop(stop):
    """Queue the configured Goodreads feed each night without host cron."""

    await _run_profile_scheduler_loop(
        stop,
        scheduler_label="Goodreads RSS scheduler",
        poll_profile=_poll_goodreads_rss_schedule_for_profile,
        initial_delay_offset_seconds=3,
    )


def _finish_read_work_identities_job(result: dict[str, Any]) -> None:
    if result["remaining"]:
        enqueue_followup_job("read_work_identities")
    if result["matched"]:
        enqueue_job("read_metadata", dedupe=True)


def _rated_publication_years() -> dict[int, tuple[Any, Any]]:
    from .publication_year_metadata import attach_publication_years

    rated = rows(
        "SELECT * FROM reads WHERE rating > 0 AND rating <= 5 "
        "AND COALESCE(exclude_from_recommendations, 0) = 0 ORDER BY id"
    )
    with connect() as con:
        attach_publication_years(con, rated, [])
    return {
        item["id"]: (
            item.get("first_publication_year"),
            item.get("publication_work_id"),
        )
        for item in rated
    }


def _finish_read_metadata_job(
    before_years: dict[int, tuple[Any, Any]],
    has_remaining: bool,
) -> str | None:
    if has_remaining:
        enqueue_followup_job("read_metadata")
    if _rated_publication_years() != before_years:
        return enqueue_job("score", dedupe=True)
    return None


def _load_association_job_inputs() -> tuple[dict[str, Any], list[dict[str, Any]]]:
    return safe_association_settings(), rows("SELECT * FROM reads ORDER BY id")


def _reconcile_post_audit_sources() -> list[dict[str, Any]]:
    """Reconcile web, pasted, and association source health after candidate quality audits or metadata refreshes."""

    reference_time = datetime.now(UTC)
    changed_sources: list[dict[str, Any]] = []
    with transaction() as con:
        target_sources = con.execute(
            "SELECT * FROM sources WHERE kind IN ('web', 'pasted', 'association') "
            "AND (last_status LIKE 'ok:%' OR last_status IN ('unverified:0','filtered:0') "
            "OR last_status LIKE 'deferred:%') ORDER BY id ASC"
        ).fetchall()
        if not target_sources:
            return []
        source_ids = [int(item["id"]) for item in target_sources]
        placeholders = ",".join("?" for _ in source_ids)
        linked_rows = con.execute(
            f"""SELECT s.id AS linked_source_id,c.id,c.status,c.genres,c.cover_url,
            COALESCE(q.quality_status,'pending') AS quality_status,
            COALESCE(q.flags_json,'[]') AS flags_json,
            q.metadata_version,q.metadata_checked_at,q.metadata_retry_status
            FROM sources s JOIN candidates c ON (
                EXISTS (SELECT 1 FROM candidate_sources cs WHERE cs.candidate_id=c.id AND cs.source_id=s.id)
                OR (c.source_id=s.id AND NOT EXISTS (
                    SELECT 1 FROM candidate_sources cs2 WHERE cs2.candidate_id=c.id
                ))
            ) LEFT JOIN candidate_quality q ON q.candidate_id=c.id
            WHERE s.id IN ({placeholders})""",
            source_ids,
        ).fetchall()
        candidates_by_source: dict[int, list[dict[str, Any]]] = {}
        for item in linked_rows:
            candidates_by_source.setdefault(int(item["linked_source_id"]), []).append(dict(item))

        for entry in target_sources:
            source_id = int(entry["id"])
            current_status = str(entry["last_status"] or "")
            source_candidates = candidates_by_source.get(source_id, [])
            accepted_rows = [r for r in source_candidates if r["quality_status"] == "accepted"]
            pending_count = sum(1 for r in source_candidates if r["quality_status"] == "pending")
            quarantine_rows = [r for r in source_candidates if r["quality_status"] == "quarantine"]
            outage_quarantine_count = sum(
                1 for r in quarantine_rows if "catalog_provider_unavailable" in _parse_flags_list(r["flags_json"])
            )
            accepted_count = len(accepted_rows)
            eligible_count = sum(
                1 for item in accepted_rows
                if genres_match_source_filters(item["genres"], entry["filters"], allow_untagged=False)
            )
            untagged_awaiting_metadata = sum(
                1 for item in accepted_rows
                if candidate_untagged_and_awaiting_metadata_refresh(item, now=reference_time)
            )
            scanned_dt = _parse_utc_timestamp(entry["last_scanned_at"])
            attempted_dt = _parse_utc_timestamp(entry["last_attempted_at"])
            zero_match_attempt_after_scan = bool(
                scanned_dt is not None and attempted_dt is not None and attempted_dt > scanned_dt
            )
            total_count = len(source_candidates)
            next_status = current_status

            if accepted_count > 0:
                if (
                    pending_count == 0
                    and untagged_awaiting_metadata == 0
                    and eligible_count == 0
                ):
                    if outage_quarantine_count > 0:
                        next_status = f"deferred:{outage_quarantine_count}"
                    else:
                        next_status = "filtered:0"
                elif current_status == "filtered:0":
                    if eligible_count > 0 and not zero_match_attempt_after_scan:
                        next_status = f"ok:{eligible_count}"
                elif current_status == "unverified:0" or current_status.startswith("deferred:"):
                    if eligible_count > 0:
                        next_status = f"ok:{eligible_count}"
            elif total_count > 0 and pending_count == 0:
                if outage_quarantine_count > 0:
                    next_status = f"deferred:{outage_quarantine_count}"
                else:
                    next_status = "unverified:0"

            if next_status != current_status:
                con.execute("UPDATE sources SET last_status=? WHERE id=?", (next_status, source_id))
                updated_row = con.execute("SELECT * FROM sources WHERE id=?", (source_id,)).fetchone()
                if updated_row is not None:
                    changed_sources.append(_serialize_source(updated_row))
    return changed_sources

def _reset_source_outage_quarantines(source_id: int, *, connection=None) -> int:
    """Reset outage-quarantined candidates attributed to a refreshed source back to pending."""

    def _apply(con) -> int:
        return con.execute(
            """UPDATE candidate_quality
            SET quality_status='pending', metadata_retry_status='', updated_at=CURRENT_TIMESTAMP
            WHERE quality_status='quarantine'
              AND flags_json LIKE '%catalog_provider_unavailable%'
              AND candidate_id IN (
                SELECT c.id FROM candidates c
                WHERE c.status != 'rejected' AND (
                    c.source_id = ? OR EXISTS (
                        SELECT 1 FROM candidate_sources cs
                        WHERE cs.candidate_id = c.id AND cs.source_id = ?
                    )
                )
              )""",
            (source_id, source_id),
        ).rowcount

    if connection is not None:
        return _apply(connection)
    with transaction() as con:
        return _apply(con)


def _enqueue_post_audit_jobs(*, check_followup: bool = True) -> dict[str, Any]:
    changed_sources = _reconcile_post_audit_sources()
    raw_quality_followup = (
        _enqueue_candidate_quality_followup() if check_followup else None
    )
    quality_job_id = raw_quality_followup if isinstance(raw_quality_followup, str) else None
    metadata_job_id = _enqueue_metadata_if_remaining()
    enqueue_job("read_work_identities", dedupe=True)
    return {
        "sources": changed_sources,
        "quality_job_id": quality_job_id,
        "metadata_job_id": metadata_job_id,
    }

def _prune_stale_embeddings(
    backend: str,
    model: str,
    *,
    expected_fence: EmbeddingTargetFence | None = None,
) -> None:
    with fenced_write_transaction(
        expected_fence=expected_fence,
        check_embedding_target=True,
    ) as con:
        current_fence = verify_embedding_target_fence(con, expected_fence)
        if (current_fence.backend, current_fence.model) != (backend, model):
            raise EmbeddingTargetSupersededError(
                "Active embedding target changed before stale vectors were pruned"
            )
        has_entities = bool(
            con.execute(
                "SELECT EXISTS(SELECT 1 FROM reads) OR EXISTS(SELECT 1 FROM candidates)"
            ).fetchone()[0]
        )
        if has_entities:
            has_active_vectors = bool(
                con.execute(
                    "SELECT EXISTS(SELECT 1 FROM embeddings WHERE backend=? AND model=?)",
                    (backend, model),
                ).fetchone()[0]
            )
            if not has_active_vectors:
                return
        con.execute(
            "DELETE FROM embeddings WHERE backend != ? OR model != ?",
            (backend, model),
        )


def _finish_candidate_metadata_job(has_metadata: bool) -> dict[str, Any]:
    changed_sources = _reconcile_post_audit_sources()
    remaining = candidate_metadata_refresh_remaining()
    score_job_id = enqueue_job("score", dedupe=True) if has_metadata else None
    followup_job_id = enqueue_followup_job("metadata") if remaining else None
    return {
        "remaining": remaining,
        "score_job_id": score_job_id,
        "followup_job_id": followup_job_id,
        "sources": changed_sources,
    }


def _enqueue_metadata_if_remaining() -> str | None:
    if candidate_metadata_refresh_remaining():
        return enqueue_job("metadata", dedupe=True)
    return None


def _finish_candidate_quality_batch_job(
    quality: dict[str, Any],
    *,
    mode: str,
    started_at: str,
) -> dict[str, Any]:
    stopped = bool(quality.get("stopped"))
    changed_sources = _reconcile_post_audit_sources()
    normalized_started_at = started_at.strip() or None
    with connect() as read_con:
        if mode == "full":
            due_total, due_breakdown = _due_candidate_quality_breakdown(con=read_con)
            computed_remaining = candidate_quality_audit_remaining(
                mode="full",
                audited_before=normalized_started_at,
                con=read_con,
            )
            remaining_counts: dict[tuple[str, str | None], int] = {
                ("incremental", None): due_total,
                ("full", normalized_started_at): computed_remaining,
            }
        else:
            due_total, due_breakdown, computed_remaining = _scan_due_candidate_quality(
                sweep_audited_before=normalized_started_at,
                con=read_con,
            )
            remaining_counts = {
                ("incremental", None): due_total,
                ("incremental", normalized_started_at): computed_remaining,
            }
    remaining = finish_candidate_quality_batch(
        mode=mode,
        started_at=started_at,
        stopped=stopped,
        remaining=computed_remaining,
    )
    changed = bool(
        quality.get("status_changed")
        or quality.get("deduped")
        or quality.get("enriched")
    )
    is_final_batch = remaining == 0 and not stopped
    score_job_id = (
        enqueue_followup_job("score")
        if (changed or is_final_batch)
        else None
    )
    followup_job_id = (
        enqueue_followup_job("candidate_quality")
        if remaining > 0
        else None
    )
    metadata_job_id = None
    if quality.get("audited") or is_final_batch:
        metadata_job_id = _enqueue_metadata_if_remaining()
        enqueue_job("read_work_identities", dedupe=True)
    return {
        **quality,
        "mode": mode,
        "remaining": remaining,
        "followup_job_id": followup_job_id,
        "score_job_id": score_job_id,
        "metadata_job_id": metadata_job_id,
        "sources": changed_sources,
        "quality_summary": quality_summary(
            due=(due_total, due_breakdown),
            remaining_counts=remaining_counts,
        ),
    }


def _prepare_candidate_quality_recovery_job() -> tuple[str | None, float, str]:
    profile_key = current_profile_id()
    now_ts = _recovery_clock()
    max_chain_age = (
        QUALITY_RECOVERY_CHAIN_BUDGET_SECONDS + ENRICHMENT_RETRY_POLL_SECONDS
    )
    keys = (
        QUALITY_RECOVERY_CHAIN_STARTED_AT_KEY,
        QUALITY_RETRY_QUARANTINED_BEFORE_KEY,
    )
    placeholders = ",".join("?" for _ in keys)
    with transaction() as con:
        stored = {
            item["key"]: str(item["value"] or "")
            for item in con.execute(
                f"SELECT key,value FROM settings WHERE key IN ({placeholders})",
                keys,
            ).fetchall()
        }
        raw_started = stored.get(QUALITY_RECOVERY_CHAIN_STARTED_AT_KEY, "").strip()
        try:
            started: float | None = float(raw_started) if raw_started else None
        except ValueError:
            started = None
        if started is None or started > now_ts or (now_ts - started) > max_chain_age:
            started = now_ts
            upsert_settings(
                {
                    QUALITY_RECOVERY_CHAIN_STARTED_AT_KEY: f"{started:.6f}",
                    QUALITY_RECOVERY_CHAIN_DEFERRED_UNTIL_KEY: "",
                },
                connection=con,
            )
        retry_cutoff = stored.get(QUALITY_RETRY_QUARANTINED_BEFORE_KEY, "").strip()
    return profile_key, started, retry_cutoff


def _finish_candidate_quality_recovery_job(
    profile_key: str | None,
    started: float,
    quality: dict[str, Any],
) -> tuple[int, bool, str | None, str | None, str | None, list[dict[str, Any]]]:
    changed_sources = _reconcile_post_audit_sources()
    after_ts = _recovery_clock()
    followup_deferred = False
    followup_job_id: str | None = None
    score_job_id: str | None = None
    custom_has_due = _has_due_quality_recovery is not _DEFAULT_HAS_DUE_QUALITY_RECOVERY
    keys = (
        QUALITY_RETRY_QUARANTINED_BEFORE_KEY,
        QUALITY_RECOVERY_MANUAL_KEY,
        QUALITY_RECOVERY_CHAIN_DEFERRED_UNTIL_KEY,
    )
    placeholders = ",".join("?" for _ in keys)
    with transaction() as con:
        stored = {
            item["key"]: str(item["value"] or "")
            for item in con.execute(
                f"SELECT key,value FROM settings WHERE key IN ({placeholders})",
                keys,
            ).fetchall()
        }
        effective_cutoff = stored.get(QUALITY_RETRY_QUARANTINED_BEFORE_KEY, "").strip()
        effective_manual = stored.get(QUALITY_RECOVERY_MANUAL_KEY, "").strip() == "1"
        raw_deferred = stored.get(QUALITY_RECOVERY_CHAIN_DEFERRED_UNTIL_KEY, "").strip()
        try:
            deferred_until = float(raw_deferred) if raw_deferred else None
        except ValueError:
            deferred_until = None
        is_deferred = bool(
            not effective_manual
            and deferred_until is not None
            and after_ts < deferred_until
            and (deferred_until - after_ts) <= (ENRICHMENT_RETRY_POLL_SECONDS * 2)
        )
        remaining = candidate_quality_audit_remaining(
            mode="incremental",
            include_quarantined=bool(effective_cutoff),
            quarantine_before=effective_cutoff or None,
            con=con,
        )
        has_due = _has_due_quality_recovery() if custom_has_due else (remaining > 0)
        if has_due:
            if effective_manual or (
                (after_ts - started) < QUALITY_RECOVERY_CHAIN_BUDGET_SECONDS
                and not is_deferred
            ):
                if effective_manual:
                    upsert_settings(
                        {
                            QUALITY_RECOVERY_CHAIN_DEFERRED_UNTIL_KEY: "",
                            QUALITY_RECOVERY_MANUAL_KEY: "1",
                        },
                        connection=con,
                    )
                if custom_has_due:
                    followup_job_id = _enqueue_candidate_quality_followup(
                        connection=con
                    )
                else:
                    followup_job_id = enqueue_followup_job(
                        "candidate_quality_recovery", connection=con
                    )
            elif not is_deferred:
                upsert_settings(
                    {
                        QUALITY_RECOVERY_CHAIN_STARTED_AT_KEY: "",
                        QUALITY_RECOVERY_CHAIN_DEFERRED_UNTIL_KEY: f"{after_ts + ENRICHMENT_RETRY_POLL_SECONDS:.6f}",
                        QUALITY_RECOVERY_MANUAL_KEY: "",
                    },
                    connection=con,
                )
                followup_deferred = True
                LOGGER.info(
                    "Deferring remaining candidate quality recovery for profile %s after %.1fs continuous window",
                    profile_key,
                    QUALITY_RECOVERY_CHAIN_BUDGET_SECONDS,
                )
        else:
            upsert_settings(
                {
                    QUALITY_RECOVERY_CHAIN_STARTED_AT_KEY: "",
                    QUALITY_RECOVERY_CHAIN_DEFERRED_UNTIL_KEY: "",
                    QUALITY_RETRY_QUARANTINED_BEFORE_KEY: "",
                    QUALITY_RECOVERY_MANUAL_KEY: "",
                },
                connection=con,
            )
        pool_changed = bool(
            quality.get("status_changed", 0) > 0
            or quality.get("rejected", 0) > 0
            or quality.get("deduped", 0) > 0
            or quality.get("enriched", 0) > 0
        )
        should_score_inline = followup_job_id is None and quality.get("audited", 0) > 0
        if not should_score_inline and pool_changed:
            score_job_id = enqueue_job("score", dedupe=True, connection=con)
    metadata_job_id = None
    if quality.get("audited", 0) > 0:
        metadata_job_id = _enqueue_metadata_if_remaining()
        enqueue_job("read_work_identities", dedupe=True)
    return (
        remaining,
        followup_deferred,
        followup_job_id,
        score_job_id,
        metadata_job_id,
        changed_sources,
    )


def _load_source_job_context(
    source_id: int, kind: str
) -> tuple[dict[str, Any] | None, int, set[str]]:
    source = row("SELECT * FROM sources WHERE id=?", (source_id,))
    if not source:
        return None, 0, set()
    started_generation = _source_scan_generation(source_id)
    queued_before = {
        item["id"]
        for item in rows(
            "SELECT id FROM jobs WHERE kind=? AND status='queued'",
            (kind,),
        )
    }
    return source, started_generation, queued_before


def _record_source_scan_error(source_id: int, message: str) -> None:
    with transaction() as con:
        con.execute(
            "UPDATE sources SET last_status=?, last_attempted_at=CURRENT_TIMESTAMP WHERE id=?",
            (f"error:{message}", source_id),
        )


async def _score_all_for_current_settings() -> tuple[int, bool]:
    fresh_config = await asyncio.to_thread(private_settings)
    fresh_fence = embedding_target_fence_from_settings(fresh_config)
    try:
        with embedding_target_fence_scope(fresh_fence):
            scored = await score_all(
                fresh_config.get("embedding_backend"),
                fresh_config.get("embedding_model"),
                fresh_config.get("embedding_url"),
                fresh_config.get("embedding_api_key"),
            )
    except EmbeddingTargetSupersededError:
        return 0, True
    return scored, False


@fenced_async
async def handle_job(kind: str):
    config = await asyncio.to_thread(private_settings)
    embedding_fence = embedding_target_fence_from_settings(config)
    if kind == "read_work_identities":
        result = await refresh_read_work_identities()
        if result["remaining"] or result["matched"]:
            await asyncio.to_thread(_finish_read_work_identities_job, result)
        return result
    if kind == "read_metadata":
        before_years = await asyncio.to_thread(_rated_publication_years)
        result = await refresh_read_metadata()
        score_job_id = await asyncio.to_thread(
            _finish_read_metadata_job,
            before_years,
            bool(result["remaining"]),
        )
        return {**result, "score_job_id": score_job_id}
    if kind == "digest":
        return await send_digest(config, automatic=True)
    if kind == "goodreads_rss":
        url = config.get("goodreads_rss_url", "").strip()
        if not url:
            return {"skipped": "not_configured"}
        result = await _sync_goodreads_rss(url)
        result["job_id"] = await asyncio.to_thread(
            enqueue_followup_job, "score"
        )
        return result
    if kind in {"digest:manual", "digest:force"}:
        # Manual runs bypass the time window through the job kind; the same
        # idempotent candidate/channel rules still apply to avoid duplicates.
        result = await send_digest(config)
        digest_summary = await asyncio.to_thread(
            lambda: safe_digest_settings(private_settings())
        )
        return {**result, "digest": digest_summary}
    if kind.startswith("digest:test:"):
        channel = kind.partition(":test:")[2]
        result = await send_digest(config, test_channel=channel)
        digest_summary = await asyncio.to_thread(
            lambda: safe_digest_settings(private_settings())
        )
        return {**result, "digest": digest_summary}
    if kind.startswith("notification_retry:"):
        delivery_id = kind.partition(":")[2]
        result = await retry_delivery(delivery_id, config)
        digest_summary = await asyncio.to_thread(
            lambda: safe_digest_settings(private_settings())
        )
        return {**result, "digest": digest_summary}
    if kind.startswith("association:"):
        provider_name = kind.partition(":")[2]
        provider_settings, reads = await asyncio.to_thread(_load_association_job_inputs)
        assoc_provider: Any
        if provider_name == "openlibrary":
            if not provider_settings["openlibrary_enabled"]:
                return {"skipped": "disabled", "provider": provider_name}
            assoc_provider = OpenLibraryListProvider()
            assoc_result = await run_association_provider(assoc_provider, reads)
        elif provider_name == "librarything":
            if not provider_settings["librarything_enabled"]:
                return {"skipped": "disabled", "provider": provider_name}
            api_key = config.get("association_librarything_api_key", "")
            if not api_key:
                raise ValueError("LibraryThing API key is not configured")
            assoc_provider = LibraryThingProvider(api_key)
            assoc_result = await run_association_provider(assoc_provider, reads)
        elif provider_name == "google_books":
            # Google results remain process-memory-only. The job records a
            # provider run and counts edges but never stores Google content.
            assoc_provider = GoogleBooksAssociatedProvider(
                config.get("association_google_books_api_key", "")
            )
            assoc_result = await run_association_provider(assoc_provider, reads, persist=False)
        else:
            raise ValueError("Unknown association provider")
        quality = await audit_candidates(only_pending=True, limit=QUALITY_AUDIT_BATCH_SIZE)
        await asyncio.to_thread(_enqueue_post_audit_jobs)
        updated_sources = await asyncio.to_thread(
            rows,
            "SELECT * FROM sources WHERE is_default=0 AND kind!=? ORDER BY id ASC",
            (MANUAL_CHECK_SOURCE_KIND,),
        )
        return {
            "run_id": assoc_result.id,
            "provider": assoc_result.provider,
            "status": assoc_result.status,
            "seeds": assoc_result.seeds,
            "edges": assoc_result.edges,
            "persisted": assoc_result.persisted,
            "quality": quality,
            "sources": [_serialize_source(item) for item in updated_sources],
        }
    if kind == "rebuild_embeddings":
        # Embedding vectors are model-specific. Rebuild the selected provider's
        # set first, then remove incompatible vectors only after success so an
        # unavailable remote provider cannot erase the previous cache.
        rebuild_result: dict[str, Any] | None = None
        try:
            with embedding_target_fence_scope(embedding_fence):
                rebuild_result = await rebuild_all_embeddings(
                    config.get("embedding_backend"),
                    config.get("embedding_model"),
                    config.get("embedding_url"),
                    config.get("embedding_api_key"),
                )
                await run_fenced_write_stage(
                    _prune_stale_embeddings,
                    rebuild_result["backend"],
                    rebuild_result["model"],
                )
        except EmbeddingTargetSupersededError:
            followup_job_id = await run_fenced_write_stage(
                ensure_superseded_job_followup,
                "rebuild_embeddings",
            )
            return {
                "embeddings": rebuild_result["embeddings"] if rebuild_result else 0,
                "scored": rebuild_result["scored"] if rebuild_result else 0,
                "skipped": "superseded_embedding_target",
                "followup_job_id": followup_job_id,
            }
        return {"embeddings": rebuild_result["embeddings"], "scored": rebuild_result["scored"]}
    if kind == "score":
        try:
            with embedding_target_fence_scope(embedding_fence):
                scored = await score_all(
                    config.get("embedding_backend"),
                    config.get("embedding_model"),
                    config.get("embedding_url"),
                    config.get("embedding_api_key"),
                )
        except EmbeddingTargetSupersededError:
            followup_job_id = await run_fenced_write_stage(
                ensure_superseded_job_followup, "score"
            )
            return {
                "scored": 0,
                "digest_job_id": None,
                "skipped": "superseded_embedding_target",
                "followup_job_id": followup_job_id,
            }
        digest_job_id = await run_fenced_write_stage(queue_digest_if_due)
        await run_fenced_write_stage(queue_llm_scoring_if_needed)
        return {"scored": scored, "digest_job_id": digest_job_id}
    if kind == LLM_SCORING_JOB_KIND:
        return await refresh_llm_scores()
    if kind == "metadata":
        metadata = await refresh_missing_candidate_metadata()
        finished = await asyncio.to_thread(
            _finish_candidate_metadata_job, bool(metadata)
        )
        return {
            "metadata": metadata,
            **finished,
        }
    if kind == "candidate_quality":
        mode, started_at = await asyncio.to_thread(prepare_candidate_quality_batch)
        quality = await audit_candidates(
            only_pending=(mode != "full"),
            limit=QUALITY_AUDIT_BATCH_SIZE,
            audited_before=started_at,
            include_remaining=False,
        )
        return await asyncio.to_thread(
            lambda: _finish_candidate_quality_batch_job(
                quality,
                mode=mode,
                started_at=started_at,
            )
        )
    if kind == "candidate_quality_recovery":
        profile_key, started, retry_cutoff = await run_fenced_write_stage(
            _prepare_candidate_quality_recovery_job
        )
        if retry_cutoff:
            quality = await audit_candidates(
                only_pending=True,
                limit=QUALITY_AUDIT_BATCH_SIZE,
                retry_quarantined=True,
                quarantine_before=retry_cutoff,
            )
        else:
            quality = await audit_candidates(only_pending=True, limit=QUALITY_AUDIT_BATCH_SIZE)
        (
            remaining,
            followup_deferred,
            followup_job_id,
            score_job_id,
            metadata_job_id,
            changed_sources,
        ) = await run_fenced_write_stage(
            _finish_candidate_quality_recovery_job,
            profile_key,
            started,
            quality,
        )
        if followup_job_id is None and quality.get("audited", 0) > 0:
            scored, superseded = await _score_all_for_current_settings()
            if superseded and score_job_id is None:
                score_job_id = await run_fenced_write_stage(
                    ensure_superseded_job_followup, "score"
                )
        else:
            scored = 0
        summary = await asyncio.to_thread(quality_summary)
        return {
            **quality,
            "remaining": remaining,
            "scored": scored,
            "followup_deferred": followup_deferred,
            "followup_job_id": followup_job_id,
            "score_job_id": score_job_id,
            "metadata_job_id": metadata_job_id,
            "sources": changed_sources,
            "quality_summary": summary,
        }
    if kind.startswith("source:"):
        try:
            source_id = int(kind.partition(":")[2])
        except ValueError as exc:
            raise ValueError("Invalid source job") from exc
        source, started_generation, queued_before = await asyncio.to_thread(
            _load_source_job_context, source_id, kind
        )
        if not source or source["kind"] == "builtin":
            raise ValueError("Source not found")
        if source["kind"] == "association":
            return {"skipped": "managed_by_association_provider", "source_id": source_id}
        if not source["enabled"]:
            return {"skipped": "disabled", "source_id": source_id}
        if source["lifecycle"] == "one_time" and _one_time_source_completed(source):
            return {"skipped": "already_scanned", "source_id": source_id}
        started_url = source["url"]
        started_lifecycle = source["lifecycle"]
        started_filters = normalize_source_filters(source.get("filters"))
        started_last_scanned_at = source["last_scanned_at"]
        started_last_attempted_at = source.get("last_attempted_at")

        def _concurrent_source_state():
            current = row("SELECT * FROM sources WHERE id=?", (source_id,))
            if not current:
                return None, False, False
            queued_after = {
                item["id"]
                for item in rows(
                    "SELECT id FROM jobs WHERE kind=? AND status='queued'",
                    (kind,),
                )
            }
            promoted_url = (
                str(source.get("_promoted_url") or "").strip()
                if isinstance(source, dict)
                else ""
            )
            allowed_urls = (
                {started_url, promoted_url} if promoted_url else {started_url}
            )
            url_changed = current["url"] not in allowed_urls
            lifecycle_changed = (
                current["lifecycle"] != started_lifecycle
                and current["lifecycle"] != "one_time"
            )
            filters_changed = (
                normalize_source_filters(current.get("filters")) != started_filters
            )
            reset_during_run = (
                (
                    started_last_scanned_at is not None
                    and current["last_scanned_at"] is None
                )
                or (
                    started_last_attempted_at is not None
                    and current.get("last_attempted_at") is None
                )
                or bool(queued_after - queued_before)
                or _source_scan_generation(source_id) != started_generation
            )
            return (
                current,
                url_changed,
                url_changed
                or lifecycle_changed
                or filters_changed
                or reset_during_run,
            )

        def _reconcile_failed_source_scan(error_message: str) -> None:
            current, url_changed, needs_rescan = _concurrent_source_state()
            with transaction() as con:
                if not url_changed:
                    con.execute(
                        "UPDATE sources SET last_status=?, last_attempted_at=CURRENT_TIMESTAMP WHERE id=?",
                        (f"error:{error_message}", source_id),
                    )
                    if needs_rescan and current and current["lifecycle"] == "one_time":
                        con.execute(
                            "UPDATE sources SET last_scanned_at=NULL, last_attempted_at=NULL WHERE id=?",
                            (source_id,),
                        )
                else:
                    con.execute(
                        "UPDATE sources SET last_scanned_at=NULL, last_attempted_at=NULL, last_status=NULL WHERE id=?",
                        (source_id,),
                    )
            if (
                needs_rescan
                and current
                and current["enabled"]
                and current["kind"] not in {"builtin", "association"}
            ):
                enqueue_followup_job(kind)

        def _reconcile_completed_source_scan() -> str | None:
            current, url_changed, needs_rescan = _concurrent_source_state()
            if needs_rescan and current:
                with transaction() as con:
                    if url_changed:
                        con.execute(
                            "UPDATE sources SET last_scanned_at=NULL, last_attempted_at=NULL, last_status=NULL WHERE id=?",
                            (source_id,),
                        )
                    elif current["lifecycle"] == "one_time":
                        con.execute(
                            "UPDATE sources SET last_scanned_at=NULL, last_attempted_at=NULL WHERE id=?",
                            (source_id,),
                        )
                if current["enabled"] and current["kind"] not in {"builtin", "association"}:
                    return enqueue_followup_job(kind)
            return None

        try:
            collected = await scan_source(source)
        except RestoreEpochError:
            raise
        except Exception as exc:
            message = safe_error_message(exc)
            await asyncio.to_thread(_reconcile_failed_source_scan, message)
            raise
        followup_job_id = await asyncio.to_thread(_reconcile_completed_source_scan)
        metadata = await refresh_missing_candidate_metadata()
        metadata_job_id_before = await asyncio.to_thread(_enqueue_metadata_if_remaining)
        await asyncio.to_thread(_reset_source_outage_quarantines, source_id)
        quality = await audit_candidates(only_pending=True, limit=QUALITY_AUDIT_BATCH_SIZE)
        post_audit = await asyncio.to_thread(_enqueue_post_audit_jobs)
        scored, score_superseded = await _score_all_for_current_settings()
        digest_job_id = (
            None
            if score_superseded
            else await run_fenced_write_stage(queue_digest_if_due)
        )
        updated_source = await asyncio.to_thread(row, "SELECT * FROM sources WHERE id=?", (source_id,))
        metadata_job_id = post_audit["metadata_job_id"] or metadata_job_id_before
        quality_job_id = post_audit["quality_job_id"]
        return {
            "collected": collected,
            "metadata": metadata,
            "quality": quality,
            "scored": scored,
            "source_id": source_id,
            "digest_job_id": digest_job_id,
            "source": _serialize_source(updated_source) if updated_source else None,
            "sources": post_audit["sources"],
            **({"followup_job_id": followup_job_id} if followup_job_id else {}),
            **({"quality_job_id": quality_job_id} if quality_job_id else {}),
            **({"metadata_job_id": metadata_job_id} if metadata_job_id else {}),
        }
    if kind in {"sync", "sync_due"}:
        total = 0
        errors = []
        if kind == "sync_due":
            sources = await asyncio.to_thread(source_sync_due_sources)
            if not sources:
                return {"skipped": "not_due", "collected": 0, "errors": []}
        else:
            enabled_sources = await asyncio.to_thread(
                rows,
                "SELECT * FROM sources WHERE enabled=1 "
                "AND kind NOT IN ('builtin','association','pasted') "
                "AND (lifecycle='permanent' OR ("
                "lifecycle='one_time' AND ("
                "COALESCE(last_status,'') LIKE 'deferred:%' "
                "OR ("
                "last_scanned_at IS NULL "
                "AND NOT (last_attempted_at IS NOT NULL AND COALESCE(last_status,'') IN ('empty:0','filtered:0','unverified:0'))"
                ")))) "
                "ORDER BY id ASC",
            )
            sources = [
                item
                for item in enabled_sources
                if item["lifecycle"] == "permanent" or not _one_time_source_completed(item)
            ]
        succeeded_source_ids: list[int] = []
        if sources:
            async with source_sync_context(len(sources)) as sync_batch:
                async def _scan_synced_source(index: int, source: dict[str, Any]):
                    async with sync_batch.source_slot(index) as commit_gate:
                        try:
                            return source["id"], await scan_source(source), None
                        except RestoreEpochError:
                            raise
                        except Exception as exc:
                            message = safe_error_message(exc)
                            await commit_gate.wait()
                            await asyncio.to_thread(
                                _record_source_scan_error, source["id"], message
                            )
                            return source["id"], 0, {
                                "id": source["id"],
                                "name": source["name"],
                                "error": message,
                            }

                tasks = [
                    asyncio.create_task(_scan_synced_source(index, source))
                    for index, source in enumerate(sources)
                ]
                try:
                    results = await asyncio.gather(*tasks)
                except BaseException:
                    for task in tasks:
                        if not task.done():
                            task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
                    raise
            for source_id, collected, error in results:
                total += collected
                if error is not None:
                    errors.append(error)
                else:
                    succeeded_source_ids.append(int(source_id))
        if kind == "sync_due" and len(errors) == len(sources):
            updated_sources = await asyncio.to_thread(
                rows,
                "SELECT * FROM sources WHERE is_default=0 AND kind!=? ORDER BY id ASC",
                (MANUAL_CHECK_SOURCE_KIND,),
            )
            return {
                "collected": total,
                "errors": errors,
                "skipped": "all_sources_failed",
                "sources": [_serialize_source(item) for item in updated_sources],
            }
        metadata = await refresh_missing_candidate_metadata()
        metadata_job_id_before = await asyncio.to_thread(_enqueue_metadata_if_remaining)
        if succeeded_source_ids:
            def _reset_synced_outage_quarantines(source_ids: list[int]) -> int:
                reset_count = 0
                with transaction() as con:
                    for sid in source_ids:
                        reset_count += _reset_source_outage_quarantines(sid, connection=con)
                return reset_count

            await asyncio.to_thread(_reset_synced_outage_quarantines, succeeded_source_ids)
        quality = await audit_candidates(only_pending=True, limit=QUALITY_AUDIT_BATCH_SIZE)
        post_audit = await asyncio.to_thread(_enqueue_post_audit_jobs)
        scored, score_superseded = await _score_all_for_current_settings()
        digest_job_id = (
            None
            if score_superseded
            else await run_fenced_write_stage(queue_digest_if_due)
        )
        updated_sources = await asyncio.to_thread(
            rows,
            "SELECT * FROM sources WHERE is_default=0 AND kind!=? ORDER BY id ASC",
            (MANUAL_CHECK_SOURCE_KIND,),
        )
        metadata_job_id = post_audit["metadata_job_id"] or metadata_job_id_before
        quality_job_id = post_audit["quality_job_id"]
        return {
            "collected": total,
            "metadata": metadata,
            "quality": quality,
            "scored": scored,
            "errors": errors,
            "digest_job_id": digest_job_id,
            "sources": [_serialize_source(item) for item in updated_sources],
            **({"quality_job_id": quality_job_id} if quality_job_id else {}),
            **({"metadata_job_id": metadata_job_id} if metadata_job_id else {}),
        }
    raise ValueError(f"Unsupported job kind: {kind}")

_BACKGROUND_LOOP_NAMES: tuple[str, ...] = (
    "worker_loop",
    "source_scheduler_loop",
    "digest_scheduler_loop",
    "goodreads_rss_scheduler_loop",
    "backup_scheduler_loop",
)


def _on_background_loop_done(
    task: asyncio.Task[Any],
    *,
    loop_name: str,
    stop_event: asyncio.Event,
    loop_liveness: dict[str, str],
) -> None:
    if stop_event.is_set():
        return
    loop_liveness[loop_name] = "failed"
    if task.cancelled():
        LOGGER.error(
            "Background loop %s was cancelled unexpectedly while engine was running",
            loop_name,
        )
        return
    exc = task.exception()
    if exc is not None:
        LOGGER.error(
            "Background loop %s crashed unexpectedly",
            loop_name,
            exc_info=exc,
        )
        return
    LOGGER.error(
        "Background loop %s exited unexpectedly without an error",
        loop_name,
    )


@asynccontextmanager
async def lifespan(app):
    install_access_log_redaction()
    with engine_process_lock(purpose="service"):
        async with _engine_lifespan(app):
            yield


@asynccontextmanager
async def _engine_lifespan(app):
    app.state.background_loop_liveness = {}
    _reset_service_auth_warning_state()
    _reset_oidc_warning_state()
    validate_startup_secret_key()
    _warn_if_shared_rate_limit_bucket()
    identity_store.initialize_auth()
    try:
        identity_store.recover_incomplete_account_erasures()
    except Exception:
        LOGGER.warning("Could not complete interrupted account erasures during startup")
    ready_profiles: set[str] = set()
    legacy_active = "legacy" in identity_store.profile_ids()
    if has_pending_auth_backup_scrubs():
        try:
            retry_pending_auth_backup_scrubs()
        except Exception:
            LOGGER.warning("Could not complete pending auth-backup scrubs during startup")
    if legacy_active:
        try:
            with profile_scope("legacy"):
                recover_interrupted_restore()
                initialize(seed_demo=True)
                try:
                    migrate_profile_secrets()
                except Exception:
                    LOGGER.warning(
                        "Could not complete profile secret migration for legacy; compatibility fallback keys remain active"
                    )
                legacy_tokens = rows("SELECT id,name,token_prefix,token_hash,created_at,last_used_at,revoked_at FROM api_tokens")
            migrate_auth_registry_key()
            identity_store.migrate_legacy_api_tokens(legacy_tokens)
            ready_profiles.add("legacy")
        except Exception:
            LOGGER.exception("Could not initialize profile legacy during startup")
    try:
        migrate_auth_registry_key()
    except Exception:
        LOGGER.exception("Could not initialize auth registry key during startup")
    for profile_id in identity_store.profile_ids():
        if profile_id != "legacy":
            try:
                _ensure_profile_database(profile_id, queue_initial_sync=False)
                ready_profiles.add(profile_id)
            except Exception:
                # A broken profile must not prevent the rest of the installation
                # from serving. Its worker retries initialization with backoff.
                LOGGER.exception("Could not initialize profile %s during startup", profile_id)
    for profile_id in sorted(ready_profiles):
        try:
            with profile_scope(profile_id):
                recovered = _recover_orphaned_librarr_imports()
                if recovered:
                    LOGGER.info(
                        "Reset %d orphaned pending Librarr wishlist import(s) for profile %s during startup",
                        recovered,
                        profile_id,
                    )
        except Exception:
            LOGGER.warning(
                "Could not reset orphaned pending Librarr wishlist imports for profile %s during startup",
                profile_id,
            )
    for profile_id in sorted(ready_profiles):
        try:
            with profile_scope(profile_id):
                recovered = recover_orphaned_running_jobs()
            if recovered:
                LOGGER.info(
                    "Recovered %d expired running job(s) for profile %s during startup",
                    recovered,
                    profile_id,
                )
        except Exception:
            LOGGER.exception(
                "Could not recover expired running jobs for profile %s during startup",
                profile_id,
            )
    if not settings.enable_background_loops:
        try:
            yield
        finally:
            app.state.background_loop_liveness = {}
            shutdown_opml_resolver()
        return
    stop = asyncio.Event()
    loop_liveness: dict[str, str] = {name: "running" for name in _BACKGROUND_LOOP_NAMES}
    app.state.background_loop_liveness = loop_liveness
    worker_params = inspect.signature(worker_loop).parameters
    worker_kwargs = (
        {"max_concurrency": settings.worker_max_concurrency}
        if "max_concurrency" in worker_params
        or any(
            param.kind is inspect.Parameter.VAR_KEYWORD
            for param in worker_params.values()
        )
        else {}
    )
    worker = asyncio.create_task(worker_loop(handle_job, stop, **worker_kwargs))
    worker.add_done_callback(
        partial(
            _on_background_loop_done,
            loop_name="worker_loop",
            stop_event=stop,
            loop_liveness=loop_liveness,
        )
    )
    scheduler = asyncio.create_task(source_scheduler_loop(stop))
    scheduler.add_done_callback(
        partial(
            _on_background_loop_done,
            loop_name="source_scheduler_loop",
            stop_event=stop,
            loop_liveness=loop_liveness,
        )
    )
    digest_scheduler = asyncio.create_task(digest_scheduler_loop(stop))
    digest_scheduler.add_done_callback(
        partial(
            _on_background_loop_done,
            loop_name="digest_scheduler_loop",
            stop_event=stop,
            loop_liveness=loop_liveness,
        )
    )
    goodreads_scheduler = asyncio.create_task(goodreads_rss_scheduler_loop(stop))
    goodreads_scheduler.add_done_callback(
        partial(
            _on_background_loop_done,
            loop_name="goodreads_rss_scheduler_loop",
            stop_event=stop,
            loop_liveness=loop_liveness,
        )
    )
    backup_scheduler = asyncio.create_task(backup_scheduler_loop(stop))
    backup_scheduler.add_done_callback(
        partial(
            _on_background_loop_done,
            loop_name="backup_scheduler_loop",
            stop_event=stop,
            loop_liveness=loop_liveness,
        )
    )
    background_tasks = (
        scheduler,
        digest_scheduler,
        goodreads_scheduler,
        backup_scheduler,
        worker,
    )
    task_names = {
        scheduler: "source_scheduler_loop",
        digest_scheduler: "digest_scheduler_loop",
        goodreads_scheduler: "goodreads_rss_scheduler_loop",
        backup_scheduler: "backup_scheduler_loop",
        worker: "worker_loop",
    }
    # Backfill older rows in the worker so catalog lookups never delay API
    # startup. The dedupe flag keeps restarts from creating duplicate work.
    for profile_id in identity_store.profile_ids():
        if profile_id not in ready_profiles:
            continue
        try:
            with profile_scope(profile_id):
                if (
                    not active_job("metadata")
                    and candidate_metadata_refresh_remaining()
                ):
                    enqueue_job("metadata", dedupe=True)
                if (
                    not active_job("candidate_quality")
                    and not active_job("candidate_quality_recovery")
                    and not _is_quality_recovery_deferred()
                    and _has_due_quality_recovery()
                ):
                    enqueue_job("candidate_quality_recovery", dedupe=True)
                if (
                    not active_job("read_work_identities")
                    and read_work_identities_refresh_remaining()
                ):
                    enqueue_job("read_work_identities", dedupe=True)
                if (
                    not active_job("read_metadata")
                    and read_metadata_refresh_remaining()
                ):
                    enqueue_job("read_metadata", dedupe=True)
        except Exception:
            LOGGER.exception("Could not queue startup work for profile %s", profile_id)
    try:
        yield
    finally:
        try:
            shutdown_opml_resolver()
            stop.set()
            try:
                done, pending = await asyncio.wait(
                    background_tasks,
                    timeout=max(0.0, float(LIFESPAN_SHUTDOWN_TIMEOUT_SECONDS)),
                )
            except asyncio.CancelledError:
                for task in background_tasks:
                    if not task.done():
                        task.cancel()
                await asyncio.gather(*background_tasks, return_exceptions=True)
                raise
            if pending:
                LOGGER.warning(
                    "Cancelling %d background loop(s) after %.1fs shutdown drain window",
                    len(pending),
                    LIFESPAN_SHUTDOWN_TIMEOUT_SECONDS,
                )
                for task in pending:
                    task.cancel()
                pending_results = await asyncio.gather(*pending, return_exceptions=True)
                for result in pending_results:
                    if isinstance(result, Exception) and not isinstance(
                        result, asyncio.CancelledError
                    ):
                        LOGGER.error(
                            "Background loop raised during forced shutdown",
                            exc_info=result,
                        )
            for task in done:
                if loop_liveness.get(task_names[task]) == "failed":
                    continue
                if not task.cancelled():
                    exc = task.exception()
                    if exc is not None:
                        raise exc
        finally:
            app.state.background_loop_liveness = {}

app = FastAPI(title="Bookward Engine", version="0.1.0", lifespan=lifespan)


@app.exception_handler(RestoreEpochError)
async def handle_restore_epoch_error(_request: Request, _exc: RestoreEpochError):
    return JSONResponse(
        {"detail": "Profile database was restored during this request; retry the action."},
        status_code=409,
        headers={"cache-control": "private, no-store"},
    )


@app.exception_handler(ingestion.ImportQueueFullError)
async def handle_import_queue_full_error(
    _request: Request, exc: ingestion.ImportQueueFullError
):
    return JSONResponse(
        {"detail": str(exc) or "Import worker queue is full; try again shortly."},
        status_code=503,
        headers={"cache-control": "private, no-store", "Retry-After": "1"},
    )


@app.exception_handler(identity_store.PasswordHasherBusyError)
async def handle_password_hasher_busy_error(
    _request: Request, exc: identity_store.PasswordHasherBusyError
):
    return JSONResponse(
        {"detail": str(exc)},
        status_code=503,
        headers={
            "Cache-Control": "no-store",
            "Retry-After": str(exc.retry_after_seconds),
        },
    )


@app.exception_handler(identity_store.PasswordRequestAbortedError)
async def handle_password_request_aborted_error(
    _request: Request, exc: identity_store.PasswordRequestAbortedError
):
    return JSONResponse(
        {"detail": str(exc)},
        status_code=499,
        headers={"Cache-Control": "no-store"},
    )


@app.exception_handler(CodedHTTPException)
async def handle_coded_http_exception(request: Request, exc: CodedHTTPException):
    _record_oidc_coded_warning(exc.code, exc.status_code, str(exc.detail), request.url.path)
    return JSONResponse(
        {"detail": exc.detail, "code": exc.code},
        status_code=exc.status_code,
        headers=exc.headers,
    )


app.add_middleware(
    CORSMiddleware,
    # The web app's public proxy owns cross-origin access. Keep the engine's
    # internal surface restricted to its configured browser origin so exposing
    # the engine port does not turn every legacy endpoint into a wildcard CORS
    # API.
    allow_origins=[settings.cors_origin],
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["accept", "content-type", "authorization", "x-api-key", "idempotency-key", "x-bookward-service", "x-bookward-session", "x-bookward-profile", "x-oidc-state"],
    allow_credentials=False,
)


STALE_PROFILE_DETAIL = "This page belongs to a different profile. Reload before continuing."
FORCED_CREDENTIAL_CHANGE_DETAIL = "Update your temporary sign-in credential before continuing."


_API_TOKEN_DERIVATION_LIMITERS: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop, asyncio.Semaphore
] = weakref.WeakKeyDictionary()


def _api_token_derivation_limiter() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    limiter = _API_TOKEN_DERIVATION_LIMITERS.get(loop)
    if limiter is None:
        limiter = asyncio.Semaphore(identity_store.TOKEN_DERIVATION_CONCURRENCY)
        _API_TOKEN_DERIVATION_LIMITERS[loop] = limiter
    return limiter


@asynccontextmanager
async def _acquire_api_token_derivation_slot():
    limiter = _api_token_derivation_limiter()
    acquired = False
    try:
        async with asyncio.timeout(identity_store.TOKEN_DERIVATION_WAIT_SECONDS):
            await limiter.acquire()
            acquired = True
        yield
    finally:
        if acquired:
            limiter.release()


_RESTORE_ROUTE_RE = re.compile(r"^/api/backups/[^/]+/restore$")


def _recover_profile_for_request(profile_id: str) -> None:
    with profile_scope(profile_id):
        recovered = recover_interrupted_restore()
    if recovered:
        _ensure_profile_database(profile_id, queue_initial_sync=False)


_PUBLIC_V1_DOC_PATHS: frozenset[str] = frozenset({
    "/api/v1/openapi.json",
    "/api/v1/docs",
})
_PUBLIC_V1_DOC_ASSET_PREFIX = "/api/v1/docs/assets/"


def _is_public_v1_doc_request(method: str, path: str) -> bool:
    if method.upper() not in {"GET", "HEAD"}:
        return False
    return path in _PUBLIC_V1_DOC_PATHS or path.startswith(_PUBLIC_V1_DOC_ASSET_PREFIX)


@app.middleware("http")
async def authenticate_engine_request(request: Request, call_next):
    """Select a profile only from a verified session or profile-owned API token."""
    request.state.is_client_disconnected = request.is_disconnected
    path = request.url.path
    if request.method == "OPTIONS" or path == "/api/health":
        return await call_next(request)
    mismatch_response, service_authenticated = _verify_service_auth(request)
    if mismatch_response is not None:
        return mismatch_response
    request.state.service_authenticated = service_authenticated
    request.state.client_ip = _verified_client_ip(
        request, service_authenticated=service_authenticated
    )

    if path == "/api/v1" or path.startswith("/api/v1/"):
        if _is_public_v1_doc_request(request.method, path):
            return await call_next(request)
        authorization = request.headers.get("authorization", "")
        api_key_header = request.headers.get("x-api-key")
        bearer = ""
        if authorization:
            if not authorization.lower().startswith("bearer "):
                return JSONResponse(
                    {"detail": "A valid API token is required"},
                    status_code=401,
                    headers={"WWW-Authenticate": "Bearer", "Cache-Control": "no-store"},
                )
            bearer = authorization[7:].strip()
            if not bearer:
                return JSONResponse(
                    {"detail": "A valid API token is required"},
                    status_code=401,
                    headers={"WWW-Authenticate": "Bearer", "Cache-Control": "no-store"},
                )
        api_key = api_key_header.strip() if api_key_header is not None else ""
        if ((api_key_header is not None and not api_key) or
                (bearer and api_key and not hmac.compare_digest(bearer.encode(), api_key.encode()))):
            return JSONResponse(
                {"detail": "A valid API token is required"},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer", "Cache-Control": "no-store"},
            )
        candidate = bearer or api_key
        if (
            identity_store.is_valid_api_token_format(candidate)
            and not await asyncio.to_thread(identity_store.has_cached_api_token, candidate)
        ):
            try:
                async with _acquire_api_token_derivation_slot():
                    token = await asyncio.to_thread(
                        identity_store.authenticate_api_token, candidate
                    )
            except TimeoutError:
                return JSONResponse(
                    {"detail": "API token verification is busy. Try again shortly."},
                    status_code=503,
                    headers={"Cache-Control": "no-store", "Retry-After": "1"},
                )
        else:
            token = await asyncio.to_thread(identity_store.authenticate_api_token, candidate)
        if not token:
            return JSONResponse(
                {"detail": "A valid API token is required"},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer", "Cache-Control": "no-store"},
            )
        request.state.api_token = token
        request.state.account = {"profile_id": token["profile_id"], "role": "user", "id": "api-token"}
        if has_restore_journal(token["profile_id"]):
            try:
                await asyncio.to_thread(_recover_profile_for_request, token["profile_id"])
            except ProfileDeletedError:
                return JSONResponse(
                    {"detail": "A valid API token is required"},
                    status_code=401,
                    headers={"WWW-Authenticate": "Bearer", "Cache-Control": "no-store"},
                )
            except Exception:
                LOGGER.exception(
                    "Authenticated profile is unavailable during API request recovery"
                )
                return JSONResponse(
                    {"detail": RESTORE_FENCE_DETAIL},
                    status_code=503,
                    headers={"cache-control": "private, no-store"},
                )
        derived_session_id = f"api-token:{int(token['id']):06d}"
        try:
            with (
                profile_scope(token["profile_id"]),
                session_scope(derived_session_id),
                bind_request_restore_epoch(),
            ):
                response = await call_next(request)
        except ProfileDeletedError:
            return JSONResponse(
                {"detail": "A valid API token is required"},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer", "Cache-Control": "no-store"},
            )
        except RestoreEpochError:
            return JSONResponse(
                {"detail": "Profile database was restored during this request; retry the action."},
                status_code=409,
                headers={"cache-control": "private, no-store"},
            )
        _mark_private_no_store(response)
        return response

    if path == "/feeds" or path.startswith("/feeds/"):
        feed_headers = {
            "Cache-Control": "private, no-store",
            "Referrer-Policy": "no-referrer",
        }
        if request.method.upper() not in {"GET", "HEAD"}:
            return JSONResponse(
                {"detail": "Method not allowed"},
                status_code=405,
                headers={**feed_headers, "Allow": "GET, HEAD"},
            )
        path_parts = [part for part in path.split("/") if part]
        candidate = path_parts[1] if len(path_parts) >= 2 and path_parts[0] == "feeds" else ""
        if not identity_store.is_valid_feed_token_format(candidate):
            return JSONResponse(
                {"detail": "A valid feed token is required"},
                status_code=401,
                headers=feed_headers,
            )
        if not await asyncio.to_thread(identity_store.has_cached_feed_token, candidate):
            try:
                async with _acquire_api_token_derivation_slot():
                    feed_token = await asyncio.to_thread(
                        identity_store.authenticate_feed_token, candidate
                    )
            except TimeoutError:
                return JSONResponse(
                    {"detail": "Feed token verification is busy. Try again shortly."},
                    status_code=503,
                    headers={**feed_headers, "Retry-After": "1"},
                )
        else:
            feed_token = await asyncio.to_thread(
                identity_store.authenticate_feed_token, candidate
            )
        if not feed_token:
            return JSONResponse(
                {"detail": "A valid feed token is required"},
                status_code=401,
                headers=feed_headers,
            )
        request.state.feed_token = feed_token
        request.state.account = {
            "profile_id": feed_token["profile_id"],
            "role": "user",
            "id": "feed-token",
        }
        if has_restore_journal(feed_token["profile_id"]):
            try:
                await asyncio.to_thread(
                    _recover_profile_for_request, feed_token["profile_id"]
                )
            except ProfileDeletedError:
                return JSONResponse(
                    {"detail": "A valid feed token is required"},
                    status_code=401,
                    headers=feed_headers,
                )
            except Exception:
                LOGGER.exception(
                    "Authenticated profile is unavailable during feed request recovery"
                )
                return JSONResponse(
                    {"detail": RESTORE_FENCE_DETAIL},
                    status_code=503,
                    headers=feed_headers,
                )
        derived_session_id = f"feed-token:{int(feed_token['id']):06d}"
        try:
            with (
                profile_scope(feed_token["profile_id"]),
                session_scope(derived_session_id),
                bind_request_restore_epoch(),
            ):
                response = await call_next(request)
        except ProfileDeletedError:
            return JSONResponse(
                {"detail": "A valid feed token is required"},
                status_code=401,
                headers=feed_headers,
            )
        except RestoreEpochError:
            return JSONResponse(
                {"detail": "Profile database was restored during this request; retry the action."},
                status_code=409,
                headers=feed_headers,
            )
        _mark_private_no_store(response)
        response.headers["referrer-policy"] = "no-referrer"
        return response

    public_auth = path in {"/auth/config", "/auth/login", "/auth/setup"} or path.startswith("/auth/setup-link/")
    oidc_login_start = path == "/auth/oidc/start" and request.query_params.get("intent", "login") == "login"
    oidc_callback = path == "/auth/oidc/callback"
    if oidc_callback and request.headers.get("x-bookward-session"):
        request.state.account = await asyncio.to_thread(
            identity_store.resolve_session, request.headers.get("x-bookward-session")
        )
    if public_auth or oidc_login_start or oidc_callback:
        response = await call_next(request)
        response.headers["cache-control"] = "no-store"
        if path.startswith("/auth/setup-link/"):
            response.headers["referrer-policy"] = "no-referrer"
        return response

    raw_session = request.headers.get("x-bookward-session") or ""
    account = await asyncio.to_thread(
        identity_store.resolve_session, raw_session or None
    )
    if not account or await asyncio.to_thread(is_profile_tombstoned, account["profile_id"]):
        if path == "/auth/oidc/start":
            return JSONResponse(
                {"detail": "Authentication required", "code": "session_required"},
                status_code=401,
                headers={"cache-control": "private, no-store"},
            )
        return JSONResponse(
            {"detail": "Authentication required"},
            status_code=401,
            headers={"cache-control": "private, no-store"},
        )
    request.state.account = account
    expected_profile = request.headers.get("x-bookward-profile")
    if expected_profile is not None and (
        not expected_profile or expected_profile != account["profile_id"]
    ):
        return JSONResponse(
            {"detail": STALE_PROFILE_DETAIL, "code": "profile_mismatch"},
            status_code=409,
            headers={"cache-control": "private, no-store"},
        )
    if account.get("must_change_password") and not path.startswith("/auth/"):
        return JSONResponse(
            {"detail": FORCED_CREDENTIAL_CHANGE_DETAIL, "code": "must_change_password"},
            status_code=403,
            headers={"cache-control": "private, no-store"},
        )
    is_restore_route = (
        request.method == "POST" and _RESTORE_ROUTE_RE.fullmatch(path) is not None
    )
    if (
        not path.startswith("/auth/")
        and not path.startswith("/admin/")
        and not is_restore_route
        and has_restore_journal(account["profile_id"])
    ):
        try:
            await asyncio.to_thread(_recover_profile_for_request, account["profile_id"])
        except ProfileDeletedError:
            return JSONResponse(
                {"detail": "Authentication required"},
                status_code=401,
                headers={"cache-control": "private, no-store"},
            )
        except Exception:
            if not (request.method == "GET" and path == "/api/backups"):
                LOGGER.exception(
                    "Profile %s is unavailable during request recovery",
                    account["profile_id"],
                )
                return JSONResponse(
                    {"detail": RESTORE_FENCE_DETAIL, "code": "restore_fence"},
                    status_code=503,
                    headers={"cache-control": "private, no-store"},
                )
    derived_session_id = (
        f"sess:{hashlib.sha256(raw_session.encode('utf-8')).hexdigest()[:24]}"
        if raw_session
        else ""
    )
    try:
        with (
            profile_scope(account["profile_id"]),
            session_scope(derived_session_id),
            bind_request_restore_epoch(),
        ):
            response = await call_next(request)
    except ProfileDeletedError:
        return JSONResponse(
            {"detail": "Authentication required"},
            status_code=401,
            headers={"cache-control": "private, no-store"},
        )
    except RestoreEpochError:
        return JSONResponse(
            {"detail": "Profile database was restored during this request; retry the action."},
            status_code=409,
            headers={"cache-control": "private, no-store"},
        )
    _mark_private_no_store(response)
    return response


@app.get("/auth/config")
def auth_config():
    setup_pending = identity_store.setup_required()
    return {
        "setup_required": setup_pending,
        "local_login_enabled": not setup_pending,
        "oidc_enabled": bool(
            (settings.oidc_issuer or "").strip()
            and (settings.oidc_client_id or "").strip()
            and (settings.oidc_client_secret or "").strip()
        ),
    }


@app.post("/auth/login")
async def local_login(payload: LocalLoginIn, request: Request):
    try:
        account = await identity_store.authenticate_local_async(
            payload.username,
            payload.password,
            _request_client_ip(request),
            is_disconnected=_request_disconnect_checker(request),
        )
    except identity_store.LoginRateLimitError as exc:
        raise HTTPException(
            429,
            str(exc),
            headers={"Retry-After": str(exc.retry_after_seconds)},
        ) from exc
    if not account:
        raise HTTPException(401, "Username or password is incorrect")
    try:
        raw, account = await asyncio.to_thread(
            _issue_session, account["id"], request, auth_method="password"
        )
    except LookupError as exc:
        raise HTTPException(401, "Username or password is incorrect") from exc
    return {"session_token": raw, "max_age": identity_store.SESSION_IDLE_HOURS * 3600, "account": account}


@app.post("/auth/setup")
async def initial_admin_setup(payload: InitialAdminIn, request: Request):
    try:
        account = await identity_store.create_first_admin_async(
            payload.username,
            payload.password,
            payload.display_name,
            is_disconnected=_request_disconnect_checker(request),
        )
        await asyncio.to_thread(_ensure_profile_database, "legacy")
        raw, account = await asyncio.to_thread(
            _issue_session, account["id"], request, auth_method="password"
        )
        return {"session_token": raw, "max_age": identity_store.SESSION_IDLE_HOURS * 3600, "account": account}
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


_SETUP_TOKEN_ERROR_DETAILS: dict[str, str] = {
    "invalid": "This setup link is invalid or no longer exists.",
    "used": "This setup link has already been used.",
    "revoked": "This setup link was revoked by an administrator.",
    "expired": "This setup link has expired. Ask an administrator for a new link.",
}


def _setup_token_error_response(exc: identity_store.SetupTokenError) -> JSONResponse:
    detail = _SETUP_TOKEN_ERROR_DETAILS.get(
        exc.code, "This setup link is invalid or no longer exists."
    )
    return JSONResponse(
        {"detail": detail, "code": exc.code},
        status_code=exc.status_code,
        headers={"cache-control": "no-store", "referrer-policy": "no-referrer"},
    )


@app.get("/auth/setup-link/{token}")
async def inspect_setup_link(token: str, request: Request):
    try:
        return await asyncio.to_thread(
            identity_store.inspect_password_setup_token,
            token,
            _request_client_ip(request),
        )
    except identity_store.LoginRateLimitError as exc:
        raise HTTPException(
            429,
            str(exc),
            headers={"Retry-After": str(exc.retry_after_seconds)},
        ) from exc
    except identity_store.SetupTokenError as exc:
        return _setup_token_error_response(exc)


@app.post("/auth/setup-link/{token}")
async def redeem_setup_link(token: str, payload: SetupLinkRedeemIn, request: Request):
    try:
        account = await identity_store.redeem_password_setup_token_async(
            token,
            payload.password,
            _request_client_ip(request),
            is_disconnected=_request_disconnect_checker(request),
        )
    except identity_store.LoginRateLimitError as exc:
        raise HTTPException(
            429,
            str(exc),
            headers={"Retry-After": str(exc.retry_after_seconds)},
        ) from exc
    except identity_store.SetupTokenError as exc:
        return _setup_token_error_response(exc)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    try:
        raw, session_account = await asyncio.to_thread(
            _issue_session, account["id"], request, auth_method="password"
        )
    except LookupError as exc:
        raise HTTPException(404, "Account is unavailable") from exc
    return {
        "session_token": raw,
        "max_age": identity_store.SESSION_IDLE_HOURS * 3600,
        "account": session_account,
    }


@app.get("/auth/me")
async def auth_me(request: Request):
    account = _principal(request)
    return {
        key: account[key]
        for key in (
            "id",
            "profile_id",
            "username",
            "has_local_username",
            "display_name",
            "role",
            "must_change_password",
        )
    }


@app.post("/auth/logout")
def auth_logout(request: Request):
    identity_store.revoke_session(request.headers.get("x-bookward-session"))
    return {"logged_out": True}


@app.get("/auth/sessions")
def auth_list_sessions(request: Request):
    account = _principal(request)
    token_hash = _session_token_hash(account, request)
    if not token_hash:
        raise HTTPException(401, "Authentication required")
    return {
        "sessions": identity_store.list_account_sessions(
            account["id"], current_token_hash=token_hash
        )
    }


@app.post("/auth/sessions/revoke-others")
@app.delete("/auth/sessions")
def auth_revoke_other_sessions(request: Request):
    account = _principal(request)
    token_hash = _session_token_hash(account, request)
    if not token_hash:
        raise HTTPException(401, "Authentication required")
    try:
        revoked_count = identity_store.revoke_other_sessions(
            account["id"], current_token_hash=token_hash
        )
    except PermissionError as exc:
        raise HTTPException(401, str(exc)) from exc
    return {"revoked": True, "revoked_count": revoked_count}


@app.delete("/auth/sessions/{session_id}")
def auth_revoke_session(session_id: str, request: Request):
    account = _principal(request)
    token_hash = _session_token_hash(account, request)
    if not token_hash:
        raise HTTPException(401, "Authentication required")
    try:
        identity_store.revoke_account_session(
            account["id"], session_id, current_token_hash=token_hash
        )
    except PermissionError as exc:
        raise HTTPException(401, str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"revoked": True, "session_id": session_id.strip()}


@app.post("/auth/password/change")
async def change_password(payload: PasswordChangeIn, request: Request):
    account = _principal(request)
    await _verify_account_confirmation(
        account,
        payload.current_password,
        request,
        require_enrollment_when_unconfigured=True,
    )
    try:
        await identity_store.update_password_async(
            account["id"],
            payload.new_password,
            payload.username,
            is_disconnected=_request_disconnect_checker(request),
        )
    except sqlite3.IntegrityError as exc:
        raise HTTPException(409, "That username is already in use") from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    raw, updated = await asyncio.to_thread(
        _issue_session, account["id"], request, auth_method="password"
    )
    return {
        "changed": True,
        "session_token": raw,
        "max_age": identity_store.SESSION_IDLE_HOURS * 3600,
        "username": updated["username"],
        "has_local_username": updated["has_local_username"],
        "display_name": updated["display_name"],
    }


@app.patch("/auth/account/profile")
async def update_own_profile(payload: AccountProfileIn, request: Request):
    account = _principal(request)
    if account.get("must_change_password"):
        return JSONResponse(
            {"detail": FORCED_CREDENTIAL_CHANGE_DETAIL, "code": "must_change_password"},
            status_code=403,
            headers={"cache-control": "private, no-store"},
        )
    try:
        updated = await asyncio.to_thread(
            identity_store.update_account_display_name,
            account["id"],
            payload.display_name,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    return {
        "updated": True,
        "display_name": updated["display_name"],
        "profile_display_name": updated["profile_display_name"],
    }


@app.post("/auth/account/username")
async def change_own_username(payload: UsernameChangeIn, request: Request):
    account = _principal(request)
    if account.get("must_change_password"):
        return JSONResponse(
            {"detail": FORCED_CREDENTIAL_CHANGE_DETAIL, "code": "must_change_password"},
            status_code=403,
            headers={"cache-control": "private, no-store"},
        )
    local_username = bool(
        account.get(
            "has_local_username",
            identity_store.has_local_username(account.get("username")),
        )
    )
    if not local_username:
        raise HTTPException(
            400, "Set a local username and password before renaming your username."
        )
    try:
        clean_username = identity_store.validate_username(payload.username)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if clean_username == account["username"]:
        raise HTTPException(400, "Enter a different username.")
    methods = await _verify_account_confirmation(account, payload.current_password, request)
    try:
        await asyncio.to_thread(
            identity_store.update_account_username,
            account["id"],
            clean_username,
        )
    except sqlite3.IntegrityError as exc:
        raise HTTPException(409, "That username is already in use") from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    auth_method: Literal["password", "oidc"] = (
        "password" if methods.get("password_enabled") else "oidc"
    )
    raw, session_account = await asyncio.to_thread(
        _issue_session, account["id"], request, auth_method=auth_method
    )
    return {
        "changed": True,
        "session_token": raw,
        "max_age": identity_store.SESSION_IDLE_HOURS * 3600,
        "username": session_account["username"],
        "has_local_username": session_account["has_local_username"],
        "display_name": session_account["display_name"],
    }


@app.get("/auth/identities")
def auth_identities(request: Request):
    account = _principal(request)
    methods = identity_store.auth_methods(account["id"])
    return {
        **methods,
        "enrollment_verified": bool(account.get("enrollment_verified")),
        "recent_auth_verified": _has_recent_authentication(account),
    }


@app.post("/auth/reauth")
async def auth_reauth(
    request: Request,
    payload: Annotated[SessionReauthIn | None, Body()] = None,
):
    account = _principal(request)
    current_password = payload.current_password if payload is not None else ""
    await _verify_account_confirmation(account, current_password, request)
    if not await asyncio.to_thread(
        identity_store.mark_session_enrollment_verified,
        request.headers.get("x-bookward-session"),
    ):
        raise HTTPException(401, "Authentication required")
    return {
        "verified": True,
        "enrollment_verified": True,
        "recent_auth_verified": True,
    }


@app.delete("/auth/identities/{identity_id}")
def auth_unlink_identity(identity_id: int, request: Request):
    try:
        identity_store.unlink_oidc_identity(_principal(request)["id"], identity_id)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"unlinked": True, "identity_id": identity_id}


@app.post("/auth/account/reset-history")
async def auth_reset_history(
    request: Request,
    payload: Annotated[HistoryResetIn | None, Body()] = None,
):
    account = _principal(request)
    if payload is None or payload.confirm != "RESET":
        raise HTTPException(400, "Type RESET to confirm resetting your reading history")
    await _verify_account_confirmation(account, payload.current_password, request)
    if await asyncio.to_thread(has_restore_journal, account["profile_id"]):
        try:
            await asyncio.to_thread(_recover_profile_for_request, account["profile_id"])
        except Exception as exc:
            raise HTTPException(503, RESTORE_FENCE_DETAIL) from exc
    def _reset_and_enqueue_score(profile_id: str) -> dict:
        result = reset_profile_history(profile_id)
        job_id = result["score_job_id"]
        if job_id is None:
            with profile_scope(profile_id), unbind_restore_epoch():
                job_id = enqueue_job("score", dedupe=True)
        return {**result, "job_id": job_id}

    try:
        return await asyncio.to_thread(_reset_and_enqueue_score, account["profile_id"])
    except BackupError as exc:
        raise HTTPException(
            503, "Your Bookward profile is temporarily unavailable. Please try again."
        ) from exc


@app.delete("/auth/account")
async def auth_delete_account(
    request: Request,
    payload: Annotated[AccountDeleteIn | None, Body()] = None,
):
    account = _principal(request)
    if payload is None or payload.confirm != "DELETE":
        raise HTTPException(400, "Type DELETE to confirm deleting your account")
    await _verify_account_confirmation(account, payload.current_password, request)
    try:
        return await asyncio.to_thread(
            identity_store.delete_account,
            account["id"],
            actor_account_id=account["id"],
        )
    except PermissionError as exc:
        raise HTTPException(401, str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except (OSError, sqlite3.Error, BackupError) as exc:
        raise HTTPException(
            503,
            "Account access was revoked; remaining profile cleanup will finish automatically.",
        ) from exc


@app.get("/admin/accounts")
def admin_accounts(request: Request):
    _require_admin(request)
    accounts = identity_store.accounts_list()
    profiles_summary = identity_store.profiles_journal_summary(
        include_recovery_hold=True
    )
    fenced_profiles = [
        item for item in profiles_summary if item["has_restore_journal"]
    ]
    unattached_fenced_profiles = [
        item for item in fenced_profiles if not item["account_id"]
    ]
    held_profiles = [
        item for item in profiles_summary if item.get("has_recovery_hold")
    ]
    unattached_held_profiles = [
        item for item in held_profiles if not item["account_id"]
    ]
    return {
        "accounts": accounts,
        "fenced_profiles": fenced_profiles,
        "unattached_fenced_profiles": unattached_fenced_profiles,
        "held_profiles": held_profiles,
        "unattached_held_profiles": unattached_held_profiles,
    }


@app.post("/admin/accounts")
async def admin_create_account(payload: AccountCreateIn, request: Request):
    _require_admin(request)
    try:
        account = await identity_store.create_account_async(
            payload.username,
            payload.password,
            payload.display_name,
            payload.role,
            is_disconnected=_request_disconnect_checker(request),
        )
    except sqlite3.IntegrityError as exc:
        raise HTTPException(409, "That username is already in use") from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    try:
        await asyncio.to_thread(_ensure_profile_database, account["profile_id"])
    except Exception as exc:
        await asyncio.to_thread(identity_store.set_account_status, account["id"], "disabled")
        LOGGER.exception("Could not initialize profile database for account %s", account["id"])
        raise HTTPException(500, "The account was created but its profile could not be initialized") from exc
    result = {
        key: account[key]
        for key in ("id", "profile_id", "username", "has_local_username", "display_name", "role", "status")
    }
    if account.get("setup_link"):
        result["setup_link"] = account["setup_link"]
    return result


@app.post("/admin/accounts/{account_id}/setup-link")
async def admin_issue_setup_link(
    account_id: str,
    request: Request,
    payload: AdminSetupLinkIn | None = Body(default=None),
):
    admin = _require_admin(request)
    if admin["id"] == account_id:
        raise HTTPException(400, "Use Account settings to change your own password")
    target = await asyncio.to_thread(identity_store.account_by_id, account_id)
    if not target or target["status"] != "active":
        raise HTTPException(404, "Account not found.")
    target_has_local = (
        bool(target["has_local_username"])
        if "has_local_username" in target
        else identity_store.has_local_username(target.get("username"))
    )
    if not target_has_local:
        raise HTTPException(
            400,
            "SSO-only accounts must choose a local username before a password link can be created.",
        )
    target_has_password = await asyncio.to_thread(
        identity_store.account_has_password, account_id
    )
    if target_has_password:
        await _verify_account_confirmation(
            admin,
            payload.current_password if payload is not None else "",
            request,
        )
    try:
        return await asyncio.to_thread(
            identity_store.issue_password_setup_link,
            account_id,
            purpose="reset" if target_has_password else "invite",
        )
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.delete("/admin/accounts/{account_id}/setup-link")
async def admin_revoke_setup_link(account_id: str, request: Request):
    _require_admin(request)
    try:
        return await asyncio.to_thread(
            identity_store.revoke_password_setup_links,
            account_id,
        )
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.post("/admin/accounts/{account_id}/password")
async def admin_reset_password(account_id: str, payload: AccountPasswordIn, request: Request):
    admin = _require_admin(request)
    if admin["id"] == account_id:
        raise HTTPException(400, "Use Account settings to change your own password")
    try:
        await identity_store.reset_password_async(
            account_id,
            payload.password,
            is_disconnected=_request_disconnect_checker(request),
        )
    except (ValueError, LookupError) as exc:
        raise HTTPException(400 if isinstance(exc, ValueError) else 404, str(exc)) from exc
    return {"changed": True, "account_id": account_id}


@app.post("/admin/accounts/{account_id}/unlock")
def admin_unlock_account(account_id: str, request: Request):
    admin = _require_admin(request)
    try:
        return identity_store.unlock_account(account_id, admin_id=admin["id"])
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.get("/admin/accounts/{account_id}/sessions")
def admin_list_account_sessions(account_id: str, request: Request):
    admin = _require_admin(request)
    target = identity_store.account_by_id(account_id)
    if not target:
        raise HTTPException(404, "Account not found")
    current_token_hash = (
        _session_token_hash(admin, request) if admin["id"] == account_id else None
    )
    return {
        "account_id": account_id,
        "sessions": identity_store.list_account_sessions(
            account_id, current_token_hash=current_token_hash
        ),
    }


@app.post("/admin/accounts/{account_id}/sessions/revoke-all")
async def admin_revoke_all_sessions(
    account_id: str,
    request: Request,
    payload: SessionReauthIn | None = Body(default=None),
):
    admin = _require_admin(request)
    if admin["id"] == account_id:
        raise HTTPException(400, "Use Account settings to manage your own sessions")
    target = await asyncio.to_thread(identity_store.account_by_id, account_id)
    if not target:
        raise HTTPException(404, "Account not found")
    current_password = payload.current_password if payload is not None else ""
    await _verify_admin_step_up(admin, current_password, request)
    try:
        return await asyncio.to_thread(
            identity_store.admin_revoke_all_account_sessions,
            account_id,
            actor_account_id=admin["id"],
            actor_username=admin["username"],
        )
    except PermissionError as exc:
        raise HTTPException(401, str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.delete("/admin/accounts/{account_id}/sessions/{session_id}")
async def admin_revoke_session(
    account_id: str,
    session_id: str,
    request: Request,
    payload: SessionReauthIn | None = Body(default=None),
):
    admin = _require_admin(request)
    if admin["id"] == account_id:
        raise HTTPException(400, "Use Account settings to manage your own sessions")
    target = await asyncio.to_thread(identity_store.account_by_id, account_id)
    if not target:
        raise HTTPException(404, "Account not found")
    current_password = payload.current_password if payload is not None else ""
    await _verify_admin_step_up(admin, current_password, request)
    try:
        return await asyncio.to_thread(
            identity_store.admin_revoke_account_session,
            account_id,
            session_id,
            actor_account_id=admin["id"],
            actor_username=admin["username"],
        )
    except PermissionError as exc:
        raise HTTPException(401, str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.put("/admin/accounts/{account_id}/status")
def admin_set_account_status(account_id: str, payload: dict, request: Request):
    admin = _require_admin(request)
    status = payload.get("status") if isinstance(payload, dict) else None
    if status not in {"active", "disabled"}:
        raise HTTPException(400, "Choose active or disabled status")
    accounts = identity_store.accounts_list()
    found = next((item for item in accounts if item["id"] == account_id), None)
    if not found:
        raise HTTPException(404, "Account not found")
    if account_id == admin["id"] and status == "disabled":
        raise HTTPException(400, "You cannot disable your own account")
    if status == "active":
        # Disabled profiles are excluded from startup/background work. Apply
        # any migrations accumulated while this account was disabled before
        # making its data available to a new session.
        try:
            _ensure_profile_database(found["profile_id"], queue_initial_sync=False)
        except ProfileDeletedError as exc:
            raise HTTPException(
                400, "Account deletion is incomplete; retry deleting this account"
            ) from exc
        except BackupError as exc:
            raise HTTPException(503, RESTORE_FENCE_DETAIL) from exc
    try:
        identity_store.set_account_status(account_id, status)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"updated": True, "account_id": account_id, "status": status}


@app.put("/admin/accounts/{account_id}/role")
async def admin_set_account_role(
    account_id: str,
    payload: AdminAccountRoleIn,
    request: Request,
):
    admin = _require_admin(request)
    target = await asyncio.to_thread(identity_store.account_by_id, account_id)
    if not target:
        raise HTTPException(404, "Account not found")
    demoting_admin = target["role"] == "admin" and payload.role == "user"
    if demoting_admin and target["status"] == "active":
        all_accounts = await asyncio.to_thread(identity_store.accounts_list)
        remaining_active_admins = [
            item
            for item in all_accounts
            if item["role"] == "admin"
            and item["status"] == "active"
            and item["id"] != account_id
        ]
        if not remaining_active_admins:
            raise HTTPException(
                400, "The installation must retain an active administrator"
            )
    if demoting_admin:
        target_has_local = (
            bool(target["has_local_username"])
            if "has_local_username" in target
            else identity_store.has_local_username(target.get("username"))
        )
        expected_confirm = (
            target["username"]
            if target_has_local
            else (str(target.get("display_name") or "").strip() or "DEMOTE")
        )
        submitted_confirm = (
            payload.confirm_username.strip()
            if payload.confirm_username is not None
            else ""
        )
        accepted_confirms = {expected_confirm}
        if not target_has_local:
            accepted_confirms.add(target["username"])
        if not submitted_confirm or submitted_confirm not in accepted_confirms:
            raise HTTPException(
                400, f"Type {expected_confirm} to confirm demoting this administrator"
            )
    methods = await _verify_account_confirmation(
        admin, payload.current_password, request
    )
    try:
        updated = await asyncio.to_thread(
            identity_store.set_account_role,
            account_id,
            payload.role,
            actor_account_id=admin["id"],
            actor_label=admin["username"],
        )
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    response: dict[str, Any] = {
        "updated": True,
        "account_id": updated["id"],
        "username": updated["username"],
        "has_local_username": updated["has_local_username"],
        "display_name": updated["display_name"],
        "role": updated["role"],
        "previous_role": updated["previous_role"],
        "revoked_sessions": updated["revoked_sessions"],
    }
    if (
        admin["id"] == account_id
        and updated["previous_role"] == "admin"
        and updated["role"] == "user"
    ):
        auth_method: Literal["password", "oidc"] = (
            "password" if methods.get("password_enabled") else "oidc"
        )
        raw, _ = await asyncio.to_thread(
            _issue_session, admin["id"], request, auth_method=auth_method
        )
        response["session_token"] = raw
        response["max_age"] = identity_store.SESSION_IDLE_HOURS * 3600
    return response


@app.delete("/admin/accounts/{account_id}")
async def admin_delete_account(
    account_id: str,
    request: Request,
    payload: Annotated[AdminAccountDeleteIn | None, Body()] = None,
):
    admin = _require_admin(request)
    target = await asyncio.to_thread(identity_store.account_by_id, account_id)
    if not target:
        raise HTTPException(404, "Account not found")
    if target["role"] == "admin":
        all_accounts = await asyncio.to_thread(identity_store.accounts_list)
        remaining_active_admins = [
            item
            for item in all_accounts
            if item["role"] == "admin" and item["status"] == "active" and item["id"] != account_id
        ]
        if not remaining_active_admins:
            raise HTTPException(400, "The installation must retain an active administrator")
    if admin["id"] == account_id:
        raise HTTPException(400, "Use Account settings to delete your own account")
    target_has_local = (
        bool(target["has_local_username"])
        if "has_local_username" in target
        else identity_store.has_local_username(target.get("username"))
    )
    expected_confirm = (
        target["username"]
        if target_has_local
        else (str(target.get("display_name") or "").strip() or "DELETE")
    )
    submitted_confirm = (
        payload.confirm_username.strip()
        if payload is not None and payload.confirm_username is not None
        else ""
    )
    accepted_confirms = {expected_confirm}
    if not target_has_local:
        accepted_confirms.add(target["username"])
    if payload is None or not submitted_confirm or submitted_confirm not in accepted_confirms:
        raise HTTPException(
            400, f"Type {expected_confirm} to confirm deleting this account"
        )
    await _verify_account_confirmation(admin, payload.current_password, request)
    try:
        return await asyncio.to_thread(
            identity_store.delete_account,
            account_id,
            actor_account_id=admin["id"],
            require_active_admin_actor=True,
        )
    except PermissionError as exc:
        raise HTTPException(401, str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except (OSError, sqlite3.Error, BackupError) as exc:
        raise HTTPException(
            503,
            "Account access was revoked, but profile cleanup could not complete immediately. Retry deleting this account or wait for background cleanup.",
        ) from exc


@app.get("/auth/oidc/start")
async def oidc_start(
    request: Request,
    intent: Literal["login", "link", "enroll"] = "login",
    prompt: Annotated[str | None, Query(max_length=64)] = None,
):
    account = getattr(request.state, "account", None)
    if intent == "link" and not account:
        raise CodedHTTPException(
            401,
            "Sign in before linking an SSO identity",
            code="session_required",
        )
    if intent == "enroll" and not account:
        raise CodedHTTPException(
            401,
            "Sign in before confirming single sign-on",
            code="session_required",
        )
    if intent == "link":
        try:
            _require_recent_authentication(account)
        except HTTPException as exc:
            raise CodedHTTPException(
                exc.status_code,
                str(exc.detail),
                code="reauth_required",
            ) from exc
    if intent == "enroll" and account is not None:
        methods = identity_store.auth_methods(account["id"])
        if not methods["oidc_identities"]:
            raise CodedHTTPException(
                400,
                "Link a single sign-on identity before confirming with SSO",
                code="no_linked_identity",
            )
    config, metadata = await oidc_client.get_discovery_metadata()
    state = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    session_bound = intent in {"link", "enroll"}
    try:
        identity_store.create_oidc_transaction(
            state=state, csrf=csrf, nonce=nonce, verifier=verifier,
            purpose=intent, account_id=account["id"] if session_bound and account is not None else None,
            session_token=request.headers.get("x-bookward-session") if session_bound else None,
        )
    except RuntimeError as exc:
        raise CodedHTTPException(
            429,
            "Too many pending SSO sign-ins. Try again shortly.",
            code="rate_limited",
        ) from exc
    authorization_url = build_authorization_url(
        metadata["authorization_endpoint"],
        redirect_uri=config.redirect_uri,
        state=state,
        nonce=nonce,
        code_challenge=challenge,
        intent=intent,
        prompt="select_account" if prompt == "select_account" else None,
    )
    return {"authorization_url": authorization_url, "csrf": csrf}


@app.get("/auth/oidc/callback")
async def oidc_callback(
    request: Request,
    code: Annotated[str, Query(min_length=1, max_length=4096)],
    state: Annotated[str, Query(min_length=1, max_length=256)],
    x_oidc_state: Annotated[str | None, Header(alias="X-OIDC-State")] = None,
):
    transaction_record = identity_store.consume_oidc_transaction(
        state, x_oidc_state or "", request.headers.get("x-bookward-session")
    )
    if not transaction_record:
        raise CodedHTTPException(
            400,
            "The SSO sign-in expired or could not be verified. Please try again.",
            code="invalid_state",
        )
    issuer, claims = await oidc_client.exchange_code_and_verify(
        code=code,
        code_verifier=transaction_record["code_verifier"],
        expected_nonce=transaction_record["nonce"],
        purpose=transaction_record["purpose"],
    )
    subject = claims["sub"]
    email_claim = claims.get("email")
    email = email_claim.strip()[:320] if isinstance(email_claim, str) else ""
    raw_name = claims.get("name")
    claim_display_name = raw_name.strip()[:160] if isinstance(raw_name, str) else ""
    if not claim_display_name:
        raw_preferred = claims.get("preferred_username")
        claim_display_name = (
            raw_preferred.strip()[:160] if isinstance(raw_preferred, str) else ""
        )
    name = (claim_display_name or email or "SSO user")[:160]
    if transaction_record["purpose"] == "link":
        current = getattr(request.state, "account", None)
        if not current or current["id"] != transaction_record["account_id"]:
            raise CodedHTTPException(
                401,
                "Sign in again before linking this identity",
                code="session_required",
            )
        try:
            identity_store.link_oidc_identity(current["id"], issuer, subject, email)
        except PermissionError as exc:
            raise CodedHTTPException(409, str(exc), code="identity_conflict") from exc
        return {"linked": True, "account": current}
    if transaction_record["purpose"] == "enroll":
        current = getattr(request.state, "account", None)
        if not current or current["id"] != transaction_record["account_id"]:
            raise CodedHTTPException(
                401,
                "Sign in again before confirming single sign-on",
                code="session_required",
            )
        resolution = identity_store.resolve_oidc_identity(issuer, subject)
        if (
            resolution.status != "active"
            or not resolution.account
            or resolution.account["id"] != current["id"]
        ):
            raise CodedHTTPException(
                403,
                "Sign in with an SSO identity already linked to this account",
                code="identity_mismatch",
            )
        if not identity_store.mark_session_enrollment_verified(request.headers.get("x-bookward-session")):
            raise CodedHTTPException(
                401,
                "Sign in again before confirming single sign-on",
                code="session_required",
            )
        return {"enroll_verified": True, "account": current}

    resolution = identity_store.refresh_oidc_identity(
        issuer, subject, email, claim_display_name
    )
    if resolution.status == "disabled":
        raise CodedHTTPException(
            403,
            "This SSO account is disabled",
            code="account_disabled",
        )
    account = resolution.account
    if not account and settings.oidc_auto_provision:
        try:
            account = identity_store.create_oidc_account(issuer, subject, email, name)
        except PermissionError as exc:
            raise CodedHTTPException(
                403,
                "This SSO account is disabled",
                code="account_disabled",
            ) from exc
    if not account:
        raise CodedHTTPException(
            403,
            "This SSO identity is not linked to a Bookward account",
            code="identity_unlinked",
        )
    try:
        _ensure_profile_database(account["profile_id"])
    except ProfileDeletedError as exc:
        raise CodedHTTPException(
            403,
            "This SSO account is disabled",
            code="account_disabled",
        ) from exc
    except Exception as exc:
        LOGGER.exception("Could not initialize OIDC profile %s", account["profile_id"])
        raise CodedHTTPException(
            503,
            "Your Bookward profile is temporarily unavailable. Please try again.",
            code="profile_unavailable",
        ) from exc
    try:
        raw, account = _issue_session(account["id"], request, auth_method="oidc")
    except LookupError as exc:
        raise CodedHTTPException(
            403,
            "This SSO account is disabled",
            code="account_disabled",
        ) from exc
    return {"session_token": raw, "max_age": identity_store.SESSION_IDLE_HOURS * 3600, "account": account}


class BackupCreateIn(BaseModel):
    confirm_clear_hold: bool = False
    confirm_recovery_hold: bool = False


@app.get("/api/backups")
def get_backup_status():
    return backup_status()


@app.get("/admin/auth-backups")
def get_identity_backup_status(request: Request):
    _require_admin(request)
    return identity_backup_status()


# Allowlisted verbatim in src/lib/server/engine.ts (SAFE_EXACT_5XX_MESSAGES).
IDENTITY_BACKUP_FAILED_MESSAGE = (
    "The identity-registry backup could not be completed."
)


@app.post("/admin/auth-backups/create")
def make_identity_backup(request: Request):
    _require_admin(request)
    try:
        created = create_auth_backup()
    except BackupError as exc:
        raise HTTPException(400, safe_error_message(exc, limit=240)) from exc
    except (OSError, sqlite3.Error) as exc:
        LOGGER.exception("Manual identity-registry backup failed")
        raise HTTPException(500, IDENTITY_BACKUP_FAILED_MESSAGE) from exc
    return {"backup": created, "status": identity_backup_status()}


@app.post("/api/backups/create")
def make_backup(payload: Annotated[BackupCreateIn | None, Body()] = None):
    try:
        confirmed = bool(
            payload and (payload.confirm_recovery_hold or payload.confirm_clear_hold)
        )
        created = create_backup(
            confirm_clear_hold=confirmed,
            confirm_recovery_hold=confirmed,
        )
    except RecoveryHoldError as exc:
        raise HTTPException(409, str(exc)) from exc
    except BackupError as exc:
        raise HTTPException(400, safe_error_message(exc, limit=240)) from exc
    return {"backup": created, "status": backup_status()}


class StorageRetentionIn(BaseModel):
    enabled: bool


@app.post("/api/backups/compact")
def compact_database_storage():
    try:
        compacted = compact_database()
    except BackupError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {**compacted, "status": backup_status()}


@app.post("/api/backups/retention")
def update_storage_retention(payload: StorageRetentionIn):
    set_storage_retention_enabled(payload.enabled)
    status = backup_status()
    return {
        "retention_enabled": bool(status.get("retention_enabled", payload.enabled)),
        "status": status,
    }


@app.post("/api/backups/evidence-rotation")
def update_evidence_rotation(payload: StorageRetentionIn):
    set_evidence_rotation_enabled(payload.enabled)
    status = backup_status()
    return {
        "evidence_rotation_enabled": bool(
            status.get("evidence_rotation_enabled", payload.enabled)
        ),
        "status": status,
    }


@app.post("/api/backups/{backup_id}/restore")
def restore_database_backup(backup_id: str):
    try:
        return {**restore_backup(backup_id), "status": backup_status()}
    except BackupError as exc:
        raise HTTPException(400, str(exc)) from exc

class SourceFilters(BaseModel):
    include_genres: list[str] = Field(default_factory=list, max_length=12)
    exclude_genres: list[str] = Field(default_factory=list, max_length=12)

    @field_validator("include_genres", "exclude_genres", mode="before")
    @classmethod
    def normalize_genres(cls, value):
        return normalize_source_filters({"include_genres": value})["include_genres"]


class SourceIn(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    url: HttpUrl
    enabled: bool = True
    weight: float = Field(default=1, ge=.25, le=2)
    lifecycle: Literal["permanent", "one_time"] = "permanent"
    filters: SourceFilters = Field(default_factory=SourceFilters)


class SourceUpdateIn(BaseModel):
    name: str | None = None
    url: str | None = None
    filters: SourceFilters | None = None
    lifecycle: Literal["permanent", "one_time"] | None = None


_HTTP_URL_ADAPTER = TypeAdapter(HttpUrl)


def _is_custom_source(source: dict[str, Any] | sqlite3.Row) -> bool:
    return bool(
        source["kind"] == "web"
        and not source["is_default"]
        and source["url"] not in DEFAULT_SOURCE_URLS
    )


def _serialize_source(source: dict[str, Any] | sqlite3.Row) -> dict[str, Any]:
    item = dict(source)
    item["filters"] = normalize_source_filters(item.get("filters"))
    item["is_custom"] = _is_custom_source(item)
    return item


class SourceScheduleIn(BaseModel):
    interval_hours: int = Field(ge=SOURCE_SYNC_MIN_HOURS, le=SOURCE_SYNC_MAX_HOURS)


BULK_SOURCE_TOGGLE_MAX_IDS = 10000  # keep in sync with src/routes/+page.server.ts


class SourceBulkToggleIn(BaseModel):
    source_ids: list[int] = Field(min_length=1, max_length=BULK_SOURCE_TOGGLE_MAX_IDS)
    enabled: bool


class DigestSettingsIn(BaseModel):
    enabled: bool = False
    channels: list[Literal["discord", "email", "webhook"]] = Field(default_factory=list)
    day: int = Field(default=1, ge=1, le=7)
    time: str = "09:00"
    timezone: str = "UTC"
    minimum_score: float = Field(default=80, ge=0, le=100)
    maximum_books: int = Field(default=5, ge=1, le=20)
    only_new: bool = True
    include_quote_resurface: bool = False
    filter_preset_id: str | None = Field(default=None, max_length=MAX_FILTER_PRESET_ID_LENGTH)
    app_url: str | None = None
    # Optional secrets preserve the existing value when omitted and clear it
    # when explicitly sent as an empty string.
    discord_webhook_url: str | None = None
    email_to: str = ""
    email_from: str = ""
    smtp_host: str = ""
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_security: Literal["none", "starttls", "ssl"] = "starttls"
    smtp_username: str | None = None
    smtp_password: str | None = None
    webhook_url: str | None = None
    webhook_format: Literal["json", "text"] = "json"
    webhook_auth_header: str | None = None
    webhook_secret: str | None = None


class DigestTestIn(BaseModel):
    channel: Literal["discord", "email", "webhook"] | None = None

class UrlIn(BaseModel): url: HttpUrl


class GoodreadsRSSSettingsIn(BaseModel):
    url: str = Field(default="", max_length=2048)


class SourcePreviewIn(UrlIn):
    filters: SourceFilters = Field(default_factory=SourceFilters)
    lifecycle: Literal["permanent", "one_time"] = "permanent"


def _normalize_optional_run_id(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, str):
        cleaned = value.strip()
        return cleaned or None
    return value


class FeedbackIn(BaseModel):
    action: Literal["save", "reject", "maybe_later", "dnf", "restore"]
    run_id: str | None = Field(default=None, min_length=8, max_length=128)
    dnf_reason: str | None = None
    affects_taste: bool | None = None

    @field_validator("run_id", mode="before")
    @classmethod
    def normalize_run_id(cls, value: Any) -> Any:
        return _normalize_optional_run_id(value)

    @field_validator("dnf_reason", mode="before")
    @classmethod
    def validate_dnf_reason_field(cls, value: Any) -> str | None:
        return validate_dnf_reason(value)

    @field_validator("affects_taste", mode="before")
    @classmethod
    def validate_affects_taste_field(cls, value: Any) -> bool | None:
        return validate_affects_taste(value)


class UndoFeedbackIn(BaseModel):
    decision_id: int = Field(gt=0)


QUARTER_STAR_RATING_ERROR = (
    "Rating must be in 0.25-star increments between 0.25 and 5, or null for unrated"
)


def _validate_quarter_star_rating(
    value: Any, *, blank_http_400: bool = False
) -> int | float | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError(QUARTER_STAR_RATING_ERROR)
    if isinstance(value, (int, float)):
        numeric = float(value)
    elif isinstance(value, str):
        trimmed = value.strip()
        if trimmed == "":
            if blank_http_400:
                raise HTTPException(400, QUARTER_STAR_RATING_ERROR)
            raise ValueError(QUARTER_STAR_RATING_ERROR)
        if not re.fullmatch(r"\d+(?:\.\d+)?", trimmed):
            raise ValueError(QUARTER_STAR_RATING_ERROR)
        numeric = float(trimmed)
    else:
        raise ValueError(QUARTER_STAR_RATING_ERROR)
    if not math.isfinite(numeric):
        raise ValueError(QUARTER_STAR_RATING_ERROR)
    steps = round(numeric * 4.0)
    if not (1 <= steps <= 20 and abs(numeric * 4.0 - steps) < 1e-9):
        raise ValueError(QUARTER_STAR_RATING_ERROR)
    canonical = steps / 4.0
    return int(canonical) if canonical.is_integer() else canonical


MAX_READ_REVIEW_LENGTH = 10_000
READ_REVIEW_MAX_LENGTH_ERROR = "Personal review must be 10,000 characters or fewer"
MAX_CANDIDATE_NOTE_LENGTH = MAX_READ_REVIEW_LENGTH
CANDIDATE_NOTE_TYPE_ERROR = "Personal note must be a string or null"
CANDIDATE_NOTE_MAX_LENGTH_ERROR = "Personal note must be 10,000 characters or fewer"
MAX_CONTENT_WARNINGS_NOTE_LENGTH = 1000
CONTENT_WARNINGS_NOTE_TYPE_ERROR = "Content warnings note must be a string or null"
CONTENT_WARNINGS_NOTE_MAX_LENGTH_ERROR = (
    "Content warnings note must be 1,000 characters or fewer"
)


def _normalize_content_warnings_note(value: Any) -> str | None:
    if value is None:
        return None
    cleaned = str(value).replace("\r\n", "\n").replace("\r", "\n").strip()
    return cleaned or None


def _validate_content_warnings_note(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise HTTPException(400, CONTENT_WARNINGS_NOTE_TYPE_ERROR)
    cleaned = value.replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(cleaned) > MAX_CONTENT_WARNINGS_NOTE_LENGTH:
        raise HTTPException(400, CONTENT_WARNINGS_NOTE_MAX_LENGTH_ERROR)
    return cleaned or None


def _validate_read_review(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("Personal review must be a string or null")
    cleaned = value.replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(cleaned) > MAX_READ_REVIEW_LENGTH:
        raise HTTPException(400, READ_REVIEW_MAX_LENGTH_ERROR)
    return cleaned


def _validate_candidate_note(value: Any) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise HTTPException(400, CANDIDATE_NOTE_TYPE_ERROR)
    cleaned = value.replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(cleaned) > MAX_CANDIDATE_NOTE_LENGTH:
        raise HTTPException(400, CANDIDATE_NOTE_MAX_LENGTH_ERROR)
    return cleaned


def _validate_personal_tags(value: Any) -> list[str]:
    if not isinstance(value, list):
        raise HTTPException(400, PERSONAL_TAGS_TYPE_ERROR)
    normalized: list[str] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, str):
            raise HTTPException(400, PERSONAL_TAGS_TYPE_ERROR)
        cleaned = re.sub(r"\s+", " ", item).strip()
        if not cleaned:
            continue
        if len(cleaned) > MAX_PERSONAL_TAG_LENGTH:
            raise HTTPException(400, PERSONAL_TAG_LENGTH_ERROR)
        key = cleaned.casefold()
        if key in seen:
            continue
        seen.add(key)
        normalized.append(cleaned)
        if len(normalized) > MAX_PERSONAL_TAGS:
            raise HTTPException(400, PERSONAL_TAGS_COUNT_ERROR)
    return normalized


class CandidateNoteIn(BaseModel):
    note: str | None = None

    @field_validator("note", mode="before")
    @classmethod
    def validate_note(cls, value: Any) -> str:
        return _validate_candidate_note(value)

    @model_validator(mode="after")
    def require_note_field(self) -> "CandidateNoteIn":
        if "note" not in self.model_fields_set:
            raise HTTPException(400, "Provide note to update")
        return self


class ContentWarningsNoteIn(BaseModel):
    content_warnings: str | None = None

    @field_validator("content_warnings", mode="before")
    @classmethod
    def validate_content_warnings(cls, value: Any) -> str | None:
        return _validate_content_warnings_note(value)

    @model_validator(mode="after")
    def require_content_warnings_field(self) -> "ContentWarningsNoteIn":
        if "content_warnings" not in self.model_fields_set:
            raise HTTPException(400, "Provide content_warnings to update")
        return self


class CandidateTagsIn(BaseModel):
    tags: list[str] | None = None

    @field_validator("tags", mode="before")
    @classmethod
    def validate_tags(cls, value: Any) -> list[str]:
        return _validate_personal_tags(value)

    @model_validator(mode="after")
    def require_tags_field(self) -> "CandidateTagsIn":
        if "tags" not in self.model_fields_set:
            raise HTTPException(400, "Provide tags to update")
        return self


def _normalize_shortlist_position(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, float):
        return int(value) if value.is_integer() and value > 0 else None
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.isdigit():
            parsed = int(stripped)
            return parsed if parsed > 0 else None
    return None


def _validate_shortlist_position(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise HTTPException(
            400,
            "Shortlist position must be a positive integer or null.",
        )
    return value


def _validate_book_format_input(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, str):
        raise HTTPException(
            400,
            "Invalid book_format. Choose print, ebook, audiobook, or null.",
        )
    cleaned = value.strip().casefold()
    if not cleaned:
        return None
    if cleaned not in VALID_BOOK_FORMATS:
        raise HTTPException(
            400,
            "Invalid book_format. Choose print, ebook, audiobook, or null.",
        )
    return cleaned


def _validate_book_format_query(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = str(value).strip().casefold()
    if not cleaned or cleaned == "all":
        return None
    if cleaned not in VALID_BOOK_FORMATS:
        raise HTTPException(
            status_code=400,
            detail="Invalid book_format filter. Choose all, print, ebook, or audiobook.",
        )
    return cleaned


def _validate_award_query(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = str(value).strip()
    if not cleaned:
        return None
    if len(cleaned) > 200:
        raise HTTPException(
            status_code=400,
            detail="Award filter must be 200 characters or fewer.",
        )
    return cleaned


def _validate_honor_level_query(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = str(value).strip().casefold()
    if not cleaned or cleaned == "all":
        return None
    if cleaned not in VALID_HONOR_LEVELS:
        raise HTTPException(
            status_code=400,
            detail="Invalid honor_level filter. Choose all, winner, shortlist, finalist, longlist, nominee, or honor.",
        )
    return cleaned


def _validate_shelf_location_http(value: Any) -> str | None:
    try:
        return validate_shelf_location_input(value)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


def _validate_acquisition_source_http(value: Any) -> str | None:
    try:
        return validate_acquisition_source_input(value)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


def _validate_acquired_at_http(value: Any) -> str | None:
    try:
        return validate_acquired_at_input(value)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


def _validate_purchase_price_http(value: Any) -> str | None:
    try:
        return validate_purchase_price_input(value)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


def _validate_recommended_by_http(value: Any) -> str | None:
    try:
        return validate_recommended_by_input(value)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


def _validate_copy_condition_http(value: Any) -> str | None:
    try:
        return validate_copy_condition_input(value)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


def _validate_inventory_status_http(value: Any) -> str | None:
    try:
        return validate_inventory_status_input(value)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


def _validate_last_verified_at_http(value: Any) -> str | None:
    try:
        return validate_last_verified_at_input(value)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


def _validate_moods_http(value: Any) -> list[str]:
    try:
        return validate_moods_input(value)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


def _validate_pace_http(value: Any) -> str | None:
    try:
        return validate_pace_input(value)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


def _validate_review_dimensions_http(value: Any) -> dict[str, int | float]:
    try:
        return validate_review_dimensions_input(value)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


def _validate_contributor_credit_input(value: Any, field_name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise HTTPException(
            status_code=400,
            detail=f"{field_name} must be a string or null.",
        )
    return normalize_contributor_credit(value)


def _validate_original_language_http(value: Any) -> str | None:
    try:
        return validate_original_language_input(value)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


def _validate_country_http(value: Any) -> str | None:
    try:
        return validate_country_input(value)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


class CandidateMetadataIn(BaseModel):
    owned: bool | None = None
    book_format: str | None = None
    moods: list[str] | None = None
    pace: str | None = None
    narrator: str | None = None
    translator: str | None = None
    original_language: str | None = None
    country: str | None = None
    audio_minutes: int | None = None
    shelf_location: str | None = None
    acquisition_source: str | None = None
    acquired_at: str | None = None
    purchase_price: str | None = None
    recommended_by: str | None = None
    copy_condition: str | None = None
    inventory_status: str | None = None
    last_verified_at: str | None = None

    @field_validator("owned", mode="before")
    @classmethod
    def validate_owned(cls, value: Any) -> bool:
        if isinstance(value, bool):
            return value
        raise HTTPException(400, "owned must be a boolean.")

    @field_validator("book_format", mode="before")
    @classmethod
    def validate_book_format(cls, value: Any) -> str | None:
        return _validate_book_format_input(value)

    @field_validator("moods", mode="before")
    @classmethod
    def validate_moods(cls, value: Any) -> list[str]:
        return _validate_moods_http(value)

    @field_validator("pace", mode="before")
    @classmethod
    def validate_pace(cls, value: Any) -> str | None:
        return _validate_pace_http(value)

    @field_validator("narrator", mode="before")
    @classmethod
    def validate_narrator(cls, value: Any) -> str | None:
        return _validate_contributor_credit_input(value, "narrator")

    @field_validator("translator", mode="before")
    @classmethod
    def validate_translator(cls, value: Any) -> str | None:
        return _validate_contributor_credit_input(value, "translator")

    @field_validator("original_language", mode="before")
    @classmethod
    def validate_original_language(cls, value: Any) -> str | None:
        return _validate_original_language_http(value)

    @field_validator("country", mode="before")
    @classmethod
    def validate_country(cls, value: Any) -> str | None:
        return _validate_country_http(value)

    @field_validator("audio_minutes", mode="before")
    @classmethod
    def validate_audio_minutes(cls, value: Any) -> int | None:
        return validate_audio_minutes_input(value)

    @field_validator("shelf_location", mode="before")
    @classmethod
    def validate_shelf_location(cls, value: Any) -> str | None:
        return _validate_shelf_location_http(value)

    @field_validator("acquisition_source", mode="before")
    @classmethod
    def validate_acquisition_source(cls, value: Any) -> str | None:
        return _validate_acquisition_source_http(value)

    @field_validator("acquired_at", mode="before")
    @classmethod
    def validate_acquired_at(cls, value: Any) -> str | None:
        return _validate_acquired_at_http(value)

    @field_validator("purchase_price", mode="before")
    @classmethod
    def validate_purchase_price(cls, value: Any) -> str | None:
        return _validate_purchase_price_http(value)

    @field_validator("recommended_by", mode="before")
    @classmethod
    def validate_recommended_by(cls, value: Any) -> str | None:
        return _validate_recommended_by_http(value)

    @field_validator("copy_condition", mode="before")
    @classmethod
    def validate_copy_condition(cls, value: Any) -> str | None:
        return _validate_copy_condition_http(value)

    @field_validator("inventory_status", mode="before")
    @classmethod
    def validate_inventory_status(cls, value: Any) -> str | None:
        return _validate_inventory_status_http(value)

    @field_validator("last_verified_at", mode="before")
    @classmethod
    def validate_last_verified_at(cls, value: Any) -> str | None:
        return _validate_last_verified_at_http(value)

    @model_validator(mode="after")
    def require_metadata_field(self) -> "CandidateMetadataIn":
        if not (
            {
                "owned",
                "book_format",
                "moods",
                "pace",
                "narrator",
                "translator",
                "original_language",
                "country",
                "audio_minutes",
                "shelf_location",
                "acquisition_source",
                "acquired_at",
                "purchase_price",
                "recommended_by",
                "copy_condition",
                "inventory_status",
                "last_verified_at",
            }
            & self.model_fields_set
        ):
            raise HTTPException(
                400,
                "Provide owned, book_format, moods, pace, narrator, translator, original_language, country, audio_minutes, shelf_location, acquisition_source, acquired_at, purchase_price, recommended_by, copy_condition, inventory_status, or last_verified_at to update",
            )
        return self


class BookAwardIn(BaseModel):
    award_name: str
    award_year: int | str | None = None
    honor_level: str
    category: str | None = ""

    @field_validator("award_name", mode="before")
    @classmethod
    def validate_award_name(cls, value: Any) -> str:
        try:
            return normalize_award_name(value)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @field_validator("award_year", mode="before")
    @classmethod
    def validate_award_year(cls, value: Any) -> int | None:
        try:
            return normalize_award_year(value)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @field_validator("honor_level", mode="before")
    @classmethod
    def validate_honor_level(cls, value: Any) -> str:
        try:
            return normalize_honor_level(value)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @field_validator("category", mode="before")
    @classmethod
    def validate_category(cls, value: Any) -> str:
        try:
            return normalize_award_category(value)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc


class BookLoanIn(BaseModel):
    direction: str
    counterparty: str
    loaned_at: str | None = None
    due_at: str | None = None
    note: str | None = ""
    hold_status: str | None = None
    queue_position: int | None = None
    estimated_wait_days: int | None = None
    pickup_expires_at: str | None = None

    @field_validator("direction", mode="before")
    @classmethod
    def validate_direction(cls, value: Any) -> str:
        try:
            return normalize_loan_direction(value)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @field_validator("counterparty", mode="before")
    @classmethod
    def validate_counterparty(cls, value: Any) -> str:
        try:
            return normalize_loan_counterparty(value)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @field_validator("loaned_at", mode="before")
    @classmethod
    def validate_loaned_at(cls, value: Any) -> str:
        if value is None or (isinstance(value, str) and not value.strip()):
            return today_utc_iso_date()
        try:
            normalized = normalize_loan_date(
                value, field_name="loaned_at", required=True
            )
            assert normalized is not None
            return normalized
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @field_validator("due_at", mode="before")
    @classmethod
    def validate_due_at(cls, value: Any) -> str | None:
        try:
            return normalize_loan_date(value, field_name="due_at", required=False)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @field_validator("note", mode="before")
    @classmethod
    def validate_note(cls, value: Any) -> str:
        try:
            return normalize_loan_note(value)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @field_validator("hold_status", mode="before")
    @classmethod
    def validate_hold_status(cls, value: Any) -> str | None:
        try:
            return normalize_hold_status(value, required=False)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @field_validator("queue_position", mode="before")
    @classmethod
    def validate_queue_position(cls, value: Any) -> int | None:
        try:
            return normalize_queue_position(value)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @field_validator("estimated_wait_days", mode="before")
    @classmethod
    def validate_estimated_wait_days(cls, value: Any) -> int | None:
        try:
            return normalize_estimated_wait_days(value)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @field_validator("pickup_expires_at", mode="before")
    @classmethod
    def validate_pickup_expires_at(cls, value: Any) -> str | None:
        try:
            return normalize_loan_date(
                value, field_name="pickup_expires_at", required=False
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc


class BookHoldCheckoutIn(BaseModel):
    loaned_at: str | None = None
    due_at: str | None = None
    note: str | None = None

    @field_validator("loaned_at", mode="before")
    @classmethod
    def validate_loaned_at(cls, value: Any) -> str | None:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        try:
            return normalize_loan_date(value, field_name="loaned_at", required=True)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @field_validator("due_at", mode="before")
    @classmethod
    def validate_due_at(cls, value: Any) -> str | None:
        try:
            return normalize_loan_date(value, field_name="due_at", required=False)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @field_validator("note", mode="before")
    @classmethod
    def validate_note(cls, value: Any) -> str | None:
        if value is None:
            return None
        try:
            return normalize_loan_note(value)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc


class CandidateShortlistPositionIn(BaseModel):
    shortlist_position: int | None = None

    @field_validator("shortlist_position", mode="before")
    @classmethod
    def validate_shortlist_position(cls, value: Any) -> int | None:
        return _validate_shortlist_position(value)

    @model_validator(mode="after")
    def require_shortlist_position_field(self) -> "CandidateShortlistPositionIn":
        if "shortlist_position" not in self.model_fields_set:
            raise HTTPException(400, "Provide shortlist_position to update")
        return self


def _validate_single_personal_tag(value: Any, *, empty_message: str) -> str:
    if not isinstance(value, str):
        raise HTTPException(400, empty_message)
    cleaned = normalize_single_personal_tag(value)
    if not cleaned:
        raise HTTPException(400, empty_message)
    if len(cleaned) > MAX_PERSONAL_TAG_LENGTH:
        raise HTTPException(400, PERSONAL_TAG_LENGTH_ERROR)
    return cleaned


class TagRenameIn(BaseModel):
    from_tag: str
    to_tag: str

    @field_validator("from_tag", mode="before")
    @classmethod
    def validate_from_tag(cls, value: Any) -> str:
        return _validate_single_personal_tag(
            value, empty_message="Source tag is required."
        )

    @field_validator("to_tag", mode="before")
    @classmethod
    def validate_to_tag(cls, value: Any) -> str:
        return _validate_single_personal_tag(
            value, empty_message="New tag name is required."
        )


class CustomListCreateIn(BaseModel):
    name: str
    description: str = ""

    @field_validator("name", mode="before")
    @classmethod
    def check_name(cls, value: Any) -> str:
        try:
            return validate_list_name(value)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @field_validator("description", mode="before")
    @classmethod
    def check_description(cls, value: Any) -> str:
        try:
            return validate_list_description(value)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc


class BookRelationshipCreateIn(BaseModel):
    source_candidate_id: int | None = None
    source_read_id: int | None = None
    target_candidate_id: int | None = None
    target_read_id: int | None = None
    relationship_type: str
    note: str = ""

    @field_validator("relationship_type", mode="before")
    @classmethod
    def check_relationship_type(cls, value: Any) -> str:
        try:
            return validate_relationship_type(value)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @field_validator("note", mode="before")
    @classmethod
    def check_note(cls, value: Any) -> str:
        try:
            return validate_relationship_note(value)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc


class CustomListUpdateIn(BaseModel):
    name: str | None = None
    description: str | None = None

    @field_validator("name", mode="before")
    @classmethod
    def check_name(cls, value: Any) -> str:
        try:
            return validate_list_name(value)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @field_validator("description", mode="before")
    @classmethod
    def check_description(cls, value: Any) -> str:
        try:
            return validate_list_description(value)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @model_validator(mode="after")
    def require_update_field(self) -> "CustomListUpdateIn":
        if not ({"name", "description"} & self.model_fields_set):
            raise HTTPException(400, "Provide name or description to update.")
        return self


class CustomListItemCreateIn(BaseModel):
    candidate_id: int | None = None
    read_id: int | None = None
    note: str = ""
    position: int | None = None

    @field_validator("candidate_id", mode="before")
    @classmethod
    def check_candidate_id(cls, value: Any) -> int | None:
        if value is None:
            return None
        try:
            return validate_positive_int(value, LIST_ITEM_BOOK_TARGET_ERROR)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @field_validator("read_id", mode="before")
    @classmethod
    def check_read_id(cls, value: Any) -> int | None:
        if value is None:
            return None
        try:
            return validate_positive_int(value, LIST_ITEM_BOOK_TARGET_ERROR)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @field_validator("note", mode="before")
    @classmethod
    def check_note(cls, value: Any) -> str:
        try:
            return validate_item_note(value)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @field_validator("position", mode="before")
    @classmethod
    def check_position(cls, value: Any) -> int | None:
        if value is None:
            return None
        try:
            return validate_positive_int(value, LIST_ITEM_POSITION_ERROR)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @model_validator(mode="after")
    def require_single_book_target(self) -> "CustomListItemCreateIn":
        if (self.candidate_id is None) == (self.read_id is None):
            raise HTTPException(400, LIST_ITEM_BOOK_TARGET_ERROR)
        return self


class CustomListItemUpdateIn(BaseModel):
    note: str | None = None
    position: int | None = None

    @field_validator("note", mode="before")
    @classmethod
    def check_note(cls, value: Any) -> str:
        try:
            return validate_item_note(value)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @field_validator("position", mode="before")
    @classmethod
    def check_position(cls, value: Any) -> int:
        try:
            return validate_positive_int(value, LIST_ITEM_POSITION_ERROR)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @model_validator(mode="after")
    def require_update_field(self) -> "CustomListItemUpdateIn":
        if not ({"note", "position"} & self.model_fields_set):
            raise HTTPException(400, "Provide note or position to update.")
        return self


class CustomListItemPositionIn(BaseModel):
    position: int

    @field_validator("position", mode="before")
    @classmethod
    def check_position(cls, value: Any) -> int:
        try:
            return validate_positive_int(value, LIST_ITEM_POSITION_ERROR)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc


class TagDeleteIn(BaseModel):
    tag: str

    @field_validator("tag", mode="before")
    @classmethod
    def validate_tag(cls, value: Any) -> str:
        return _validate_single_personal_tag(value, empty_message="Tag is required.")


class MarkReadIn(BaseModel):
    rating: int | float | None = None
    historical: bool = False
    read_at: str | None = Field(default=None, max_length=64)
    timezone: str | None = Field(default=None, max_length=64)
    review: str | None = None
    review_dimensions: dict[str, int | float] | None = None
    owned: bool | None = None
    book_format: str | None = None
    narrator: str | None = None
    translator: str | None = None
    original_language: str | None = None
    country: str | None = None
    audio_minutes: int | None = None
    run_id: str | None = Field(default=None, min_length=8, max_length=128)
    session_id: str | None = Field(
        default=None,
        min_length=8,
        max_length=128,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{7,127}$",
    )

    @field_validator("run_id", mode="before")
    @classmethod
    def normalize_run_id(cls, value: Any) -> Any:
        return _normalize_optional_run_id(value)

    @field_validator("rating", mode="before")
    @classmethod
    def validate_quarter_star_rating(cls, value: Any) -> int | float | None:
        return _validate_quarter_star_rating(value, blank_http_400=True)

    @field_validator("review", mode="before")
    @classmethod
    def validate_review(cls, value: Any) -> str | None:
        return _validate_read_review(value)

    @field_validator("review_dimensions", mode="before")
    @classmethod
    def validate_review_dimensions(cls, value: Any) -> dict[str, int | float]:
        return _validate_review_dimensions_http(value)

    @field_validator("owned", mode="before")
    @classmethod
    def validate_owned(cls, value: Any) -> bool | None:
        if value is None:
            return None
        if isinstance(value, bool):
            return value
        raise HTTPException(400, "owned must be a boolean.")

    @field_validator("book_format", mode="before")
    @classmethod
    def validate_book_format(cls, value: Any) -> str | None:
        return _validate_book_format_input(value)

    @field_validator("narrator", mode="before")
    @classmethod
    def validate_narrator(cls, value: Any) -> str | None:
        return _validate_contributor_credit_input(value, "narrator")

    @field_validator("translator", mode="before")
    @classmethod
    def validate_translator(cls, value: Any) -> str | None:
        return _validate_contributor_credit_input(value, "translator")

    @field_validator("original_language", mode="before")
    @classmethod
    def validate_original_language(cls, value: Any) -> str | None:
        return _validate_original_language_http(value)

    @field_validator("country", mode="before")
    @classmethod
    def validate_country(cls, value: Any) -> str | None:
        return _validate_country_http(value)

    @field_validator("audio_minutes", mode="before")
    @classmethod
    def validate_audio_minutes(cls, value: Any) -> int | None:
        return validate_audio_minutes_input(value)


class ReadingHistoryRatingIn(BaseModel):
    rating: int | float | None = None
    read_at: str | None = Field(default=None, max_length=64)
    timezone: str | None = Field(default=None, max_length=64)
    review: str | None = None
    review_dimensions: dict[str, int | float] | None = None
    exclude_from_recommendations: bool | None = None
    tags: list[str] | None = None
    owned: bool | None = None
    book_format: str | None = None
    moods: list[str] | None = None
    pace: str | None = None
    narrator: str | None = None
    translator: str | None = None
    original_language: str | None = None
    country: str | None = None
    audio_minutes: int | None = None
    content_warnings: str | None = None
    shelf_location: str | None = None
    acquisition_source: str | None = None
    acquired_at: str | None = None
    purchase_price: str | None = None
    recommended_by: str | None = None
    copy_condition: str | None = None
    inventory_status: str | None = None
    last_verified_at: str | None = None

    @field_validator("rating", mode="before")
    @classmethod
    def validate_whole_star_rating(cls, value: Any) -> int | float | None:
        return _validate_quarter_star_rating(value, blank_http_400=True)

    @field_validator("read_at", mode="before")
    @classmethod
    def validate_read_at_type(cls, value: Any) -> str | None:
        if value is None:
            return None
        if isinstance(value, str):
            if value.strip() == "":
                raise HTTPException(
                    400,
                    "Use null to clear completion date, or provide YYYY, YYYY-MM, or YYYY-MM-DD",
                )
            return value
        raise ValueError("Completion date must be a string (YYYY, YYYY-MM, or YYYY-MM-DD) or null")

    @field_validator("review", mode="before")
    @classmethod
    def validate_review(cls, value: Any) -> str | None:
        return _validate_read_review(value)

    @field_validator("review_dimensions", mode="before")
    @classmethod
    def validate_review_dimensions(cls, value: Any) -> dict[str, int | float]:
        return _validate_review_dimensions_http(value)

    @field_validator("exclude_from_recommendations", mode="before")
    @classmethod
    def validate_exclude_from_recommendations(cls, value: Any) -> bool:
        if isinstance(value, bool):
            return value
        raise ValueError("exclude_from_recommendations must be a boolean")

    @field_validator("tags", mode="before")
    @classmethod
    def validate_tags(cls, value: Any) -> list[str]:
        return _validate_personal_tags(value)

    @field_validator("owned", mode="before")
    @classmethod
    def validate_owned(cls, value: Any) -> bool:
        if isinstance(value, bool):
            return value
        raise ValueError("owned must be a boolean")

    @field_validator("book_format", mode="before")
    @classmethod
    def validate_book_format(cls, value: Any) -> str | None:
        return _validate_book_format_input(value)

    @field_validator("moods", mode="before")
    @classmethod
    def validate_moods(cls, value: Any) -> list[str]:
        return _validate_moods_http(value)

    @field_validator("pace", mode="before")
    @classmethod
    def validate_pace(cls, value: Any) -> str | None:
        return _validate_pace_http(value)

    @field_validator("content_warnings", mode="before")
    @classmethod
    def validate_content_warnings(cls, value: Any) -> str | None:
        return _validate_content_warnings_note(value)

    @field_validator("narrator", mode="before")
    @classmethod
    def validate_narrator(cls, value: Any) -> str | None:
        return _validate_contributor_credit_input(value, "narrator")

    @field_validator("translator", mode="before")
    @classmethod
    def validate_translator(cls, value: Any) -> str | None:
        return _validate_contributor_credit_input(value, "translator")

    @field_validator("original_language", mode="before")
    @classmethod
    def validate_original_language(cls, value: Any) -> str | None:
        return _validate_original_language_http(value)

    @field_validator("country", mode="before")
    @classmethod
    def validate_country(cls, value: Any) -> str | None:
        return _validate_country_http(value)

    @field_validator("audio_minutes", mode="before")
    @classmethod
    def validate_audio_minutes(cls, value: Any) -> int | None:
        return validate_audio_minutes_input(value)

    @field_validator("shelf_location", mode="before")
    @classmethod
    def validate_shelf_location(cls, value: Any) -> str | None:
        return _validate_shelf_location_http(value)

    @field_validator("acquisition_source", mode="before")
    @classmethod
    def validate_acquisition_source(cls, value: Any) -> str | None:
        return _validate_acquisition_source_http(value)

    @field_validator("acquired_at", mode="before")
    @classmethod
    def validate_acquired_at(cls, value: Any) -> str | None:
        return _validate_acquired_at_http(value)

    @field_validator("purchase_price", mode="before")
    @classmethod
    def validate_purchase_price(cls, value: Any) -> str | None:
        return _validate_purchase_price_http(value)

    @field_validator("recommended_by", mode="before")
    @classmethod
    def validate_recommended_by(cls, value: Any) -> str | None:
        return _validate_recommended_by_http(value)

    @field_validator("copy_condition", mode="before")
    @classmethod
    def validate_copy_condition(cls, value: Any) -> str | None:
        return _validate_copy_condition_http(value)

    @field_validator("inventory_status", mode="before")
    @classmethod
    def validate_inventory_status(cls, value: Any) -> str | None:
        return _validate_inventory_status_http(value)

    @field_validator("last_verified_at", mode="before")
    @classmethod
    def validate_last_verified_at(cls, value: Any) -> str | None:
        return _validate_last_verified_at_http(value)

    @model_validator(mode="after")
    def require_at_least_one_field(self) -> "ReadingHistoryRatingIn":
        if not (
            {
                "rating",
                "read_at",
                "review",
                "review_dimensions",
                "exclude_from_recommendations",
                "tags",
                "owned",
                "book_format",
                "moods",
                "pace",
                "narrator",
                "translator",
                "original_language",
                "country",
                "audio_minutes",
                "content_warnings",
                "shelf_location",
                "acquisition_source",
                "acquired_at",
                "purchase_price",
                "recommended_by",
                "copy_condition",
                "inventory_status",
                "last_verified_at",
            }
            & self.model_fields_set
        ):
            raise ValueError(
                "Provide rating, read_at, review, review_dimensions, exclude_from_recommendations, tags, owned, book_format, moods, pace, narrator, translator, original_language, country, audio_minutes, content_warnings, shelf_location, acquisition_source, acquired_at, purchase_price, recommended_by, copy_condition, inventory_status, or last_verified_at to update"
            )
        return self


UpdateReadIn = ReadingHistoryRatingIn

ReadingHistoryDeleteTarget = Literal["discover", "shortlist"]


class ReadingHistoryDeleteIn(BaseModel):
    target_status: ReadingHistoryDeleteTarget = "discover"


class BookQuoteCreateIn(BaseModel):
    quote_text: Any = None
    location_type: Any = None
    location_value: Any = None
    note: Any = ""


class BookQuoteUpdateIn(BaseModel):
    quote_text: Any = None
    location_type: Any = None
    location_value: Any = None
    note: Any = None


class ReadCompletionCreateIn(BaseModel):
    read_at: str | None = Field(default=None, max_length=64)
    rating: int | float | None = None
    review: str = ""
    timezone: str | None = Field(default=None, max_length=64)

    @field_validator("rating", mode="before")
    @classmethod
    def validate_rating(cls, value: Any) -> int | float | None:
        return _validate_quarter_star_rating(value, blank_http_400=True)

    @field_validator("read_at", mode="before")
    @classmethod
    def validate_read_at_type(cls, value: Any) -> str | None:
        if value is None:
            return None
        if isinstance(value, str):
            if value.strip() == "":
                return None
            return value
        raise ValueError("Completion date must be a string (YYYY, YYYY-MM, or YYYY-MM-DD) or null")

    @field_validator("review", mode="before")
    @classmethod
    def validate_review(cls, value: Any) -> str:
        if value is None:
            return ""
        validated = _validate_read_review(value)
        return validated or ""


class ReadCompletionUpdateIn(BaseModel):
    read_at: str | None = Field(default=None, max_length=64)
    rating: int | float | None = None
    review: str | None = None
    timezone: str | None = Field(default=None, max_length=64)

    @field_validator("rating", mode="before")
    @classmethod
    def validate_rating(cls, value: Any) -> int | float | None:
        return _validate_quarter_star_rating(value, blank_http_400=True)

    @field_validator("read_at", mode="before")
    @classmethod
    def validate_read_at_type(cls, value: Any) -> str | None:
        if value is None:
            return None
        if isinstance(value, str):
            if value.strip() == "":
                return None
            return value
        raise ValueError("Completion date must be a string (YYYY, YYYY-MM, or YYYY-MM-DD) or null")

    @field_validator("review", mode="before")
    @classmethod
    def validate_review(cls, value: Any) -> str | None:
        return _validate_read_review(value)

    @model_validator(mode="after")
    def require_at_least_one_field(self) -> "ReadCompletionUpdateIn":
        if not ({"read_at", "rating", "review"} & self.model_fields_set):
            raise ValueError("Provide read_at, rating, or review to update")
        return self


class TelemetryEventIn(BaseModel):
    event_key: str = Field(min_length=8, max_length=128, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{7,127}$")
    candidate_id: int = Field(gt=0)
    event_type: str
    run_id: str | None = Field(default=None, min_length=8, max_length=128)
    value: float | None = None
    source: str = Field(default="ui", min_length=1, max_length=32)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("run_id", mode="before")
    @classmethod
    def normalize_run_id(cls, value: Any) -> Any:
        return _normalize_optional_run_id(value)

    @field_validator("event_type")
    @classmethod
    def valid_event_type(cls, value: str) -> str:
        if value not in EVENT_TYPES - {
            "save", "reject", "maybe_later", "dnf", "restore", "read", "librarr_import"
        }:
            raise ValueError("Unsupported recommendation event type")
        return value

    @field_validator("metadata")
    @classmethod
    def valid_metadata(cls, value: dict[str, Any]) -> dict[str, Any]:
        if len(value) > 32:
            raise ValueError("Event metadata must have at most 32 fields")
        return value


class TelemetryBatchIn(BaseModel):
    events: list[TelemetryEventIn] = Field(min_length=1, max_length=100)


class BulkFeedbackIn(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=100)
    action: Literal["save", "reject", "restore"]
    run_id: str | None = Field(default=None, min_length=8, max_length=128)
    run_ids: dict[int, str] | None = None

    @field_validator("run_id", mode="before")
    @classmethod
    def normalize_run_id(cls, value: Any) -> Any:
        return _normalize_optional_run_id(value)

    @field_validator("run_ids")
    @classmethod
    def valid_run_ids(cls, value: dict[int, str] | None) -> dict[int, str] | None:
        if value is None:
            return None
        if len(value) > 100:
            raise ValueError("Bulk feedback run_ids must have at most 100 entries")
        normalized: dict[int, str] = {}
        for raw_id, raw_run_id in value.items():
            if isinstance(raw_id, bool) or int(raw_id) <= 0:
                raise ValueError("Candidate IDs in run_ids must be positive integers")
            if raw_run_id is None:
                continue
            cleaned = str(raw_run_id).strip()
            if not cleaned:
                continue
            if len(cleaned) < 8 or len(cleaned) > 128:
                raise ValueError("Recommendation run ID must be between 8 and 128 characters")
            normalized[int(raw_id)] = cleaned
        return normalized


class BulkUndoItemIn(BaseModel):
    id: int = Field(gt=0)
    decision_id: int = Field(gt=0)


class BulkUndoFeedbackIn(BaseModel):
    decisions: list[BulkUndoItemIn] = Field(min_length=1, max_length=100)


MAX_BULK_CURATION_IDS = 100


def _validate_positive_id_list(value: Any, label: str) -> list[int]:
    if not isinstance(value, list):
        raise ValueError(f"{label} must be a list of positive integers")
    if len(value) > MAX_BULK_CURATION_IDS:
        raise ValueError(f"Select at most {MAX_BULK_CURATION_IDS} books at a time")
    normalized: list[int] = []
    seen: set[int] = set()
    for raw_id in value:
        if isinstance(raw_id, bool) or not isinstance(raw_id, int) or raw_id <= 0:
            raise ValueError(f"{label} must contain positive integers")
        if raw_id in seen:
            continue
        seen.add(raw_id)
        normalized.append(raw_id)
    return normalized


class BulkRecommendationRestoreItemIn(BaseModel):
    id: int = Field(gt=0)
    tags: list[str] = Field(default_factory=list)
    original_language: str | None = None
    country: str | None = None

    @field_validator("tags", mode="before")
    @classmethod
    def validate_tags(cls, value: Any) -> list[str]:
        return _validate_personal_tags(value)

    @field_validator("original_language", mode="before")
    @classmethod
    def validate_original_language(cls, value: Any) -> str | None:
        return _validate_original_language_http(value)

    @field_validator("country", mode="before")
    @classmethod
    def validate_country(cls, value: Any) -> str | None:
        return _validate_country_http(value)


class BulkRecommendationsEditIn(BaseModel):
    ids: list[int] = Field(default_factory=list, max_length=MAX_BULK_CURATION_IDS)
    add_tags: list[str] = Field(default_factory=list)
    remove_tags: list[str] = Field(default_factory=list)
    remove_from_shortlist: bool = False
    original_language: str | None = None
    country: str | None = None
    restore_items: list[BulkRecommendationRestoreItemIn] | None = Field(
        default=None, min_length=1, max_length=MAX_BULK_CURATION_IDS
    )

    @field_validator("ids", mode="before")
    @classmethod
    def validate_ids(cls, value: Any) -> list[int]:
        if value is None:
            return []
        return _validate_positive_id_list(value, "Candidate IDs")

    @field_validator("add_tags", "remove_tags", mode="before")
    @classmethod
    def validate_tag_deltas(cls, value: Any) -> list[str]:
        if value is None:
            return []
        return _validate_personal_tags(value)

    @field_validator("original_language", mode="before")
    @classmethod
    def validate_original_language(cls, value: Any) -> str | None:
        return _validate_original_language_http(value)

    @field_validator("country", mode="before")
    @classmethod
    def validate_country(cls, value: Any) -> str | None:
        return _validate_country_http(value)

    @model_validator(mode="after")
    def validate_operation(self) -> "BulkRecommendationsEditIn":
        if self.restore_items is not None:
            if len({item.id for item in self.restore_items}) > MAX_BULK_CURATION_IDS:
                raise ValueError(f"Select at most {MAX_BULK_CURATION_IDS} books at a time")
            return self
        if not self.ids:
            raise ValueError("Select at least one book to edit")
        if (
            not self.add_tags
            and not self.remove_tags
            and not self.remove_from_shortlist
            and "original_language" not in self.model_fields_set
            and "country" not in self.model_fields_set
        ):
            raise HTTPException(
                400,
                "Provide add_tags, remove_tags, remove_from_shortlist, original_language, or country to update.",
            )
        return self


class BulkReadingHistoryRestoreItemIn(BaseModel):
    id: int = Field(gt=0)
    tags: list[str] | None = None
    exclude_from_recommendations: bool | None = None
    original_language: str | None = None
    country: str | None = None

    @field_validator("tags", mode="before")
    @classmethod
    def validate_tags(cls, value: Any) -> list[str] | None:
        if value is None:
            return None
        return _validate_personal_tags(value)

    @field_validator("original_language", mode="before")
    @classmethod
    def validate_original_language(cls, value: Any) -> str | None:
        return _validate_original_language_http(value)

    @field_validator("country", mode="before")
    @classmethod
    def validate_country(cls, value: Any) -> str | None:
        return _validate_country_http(value)


class BulkReadingHistoryEditIn(BaseModel):
    ids: list[int] = Field(default_factory=list, max_length=MAX_BULK_CURATION_IDS)
    add_tags: list[str] = Field(default_factory=list)
    remove_tags: list[str] = Field(default_factory=list)
    exclude_from_recommendations: bool | None = None
    original_language: str | None = None
    country: str | None = None
    restore_items: list[BulkReadingHistoryRestoreItemIn] | None = Field(
        default=None, min_length=1, max_length=MAX_BULK_CURATION_IDS
    )

    @field_validator("ids", mode="before")
    @classmethod
    def validate_ids(cls, value: Any) -> list[int]:
        if value is None:
            return []
        return _validate_positive_id_list(value, "Read IDs")

    @field_validator("add_tags", "remove_tags", mode="before")
    @classmethod
    def validate_tag_deltas(cls, value: Any) -> list[str]:
        if value is None:
            return []
        return _validate_personal_tags(value)

    @field_validator("original_language", mode="before")
    @classmethod
    def validate_original_language(cls, value: Any) -> str | None:
        return _validate_original_language_http(value)

    @field_validator("country", mode="before")
    @classmethod
    def validate_country(cls, value: Any) -> str | None:
        return _validate_country_http(value)

    @model_validator(mode="after")
    def validate_operation(self) -> "BulkReadingHistoryEditIn":
        if self.restore_items is not None:
            if len({item.id for item in self.restore_items}) > MAX_BULK_CURATION_IDS:
                raise ValueError(f"Select at most {MAX_BULK_CURATION_IDS} books at a time")
            return self
        if not self.ids:
            raise ValueError("Select at least one read to edit")
        if (
            not self.add_tags
            and not self.remove_tags
            and self.exclude_from_recommendations is None
            and "original_language" not in self.model_fields_set
            and "country" not in self.model_fields_set
        ):
            raise HTTPException(
                400,
                "Provide add_tags, remove_tags, exclude_from_recommendations, original_language, or country to update.",
            )
        return self


class DuplicateDismissIn(BaseModel):
    read_ids: list[int] = Field(min_length=2, max_length=50)

    @field_validator("read_ids", mode="before")
    @classmethod
    def validate_read_ids(cls, value: Any) -> list[int]:
        return _validate_positive_id_list(value, "Read IDs")


class ReadingHistoryMergeIn(BaseModel):
    keeper_id: int = Field(gt=0)
    absorbed_ids: list[int] = Field(min_length=1, max_length=50)
    title: str | None = Field(default=None, max_length=500)
    author: str | None = Field(default=None, max_length=500)
    rating: float | None = None
    review: str | None = None
    review_dimensions: dict[str, int | float] | None = None
    page_count: int | None = Field(default=None, ge=1, le=50000)
    isbn: str | None = Field(default=None, max_length=64)
    book_format: str | None = None
    moods: list[str] | None = None
    pace: str | None = None
    owned: bool | None = None
    exclude_from_recommendations: bool | None = None
    content_warnings: str | None = None
    narrator: str | None = None
    translator: str | None = None
    audio_minutes: int | None = None

    @field_validator("absorbed_ids", mode="before")
    @classmethod
    def validate_absorbed_ids(cls, value: Any) -> list[int]:
        return _validate_positive_id_list(value, "Absorbed read IDs")

    @field_validator("rating", mode="before")
    @classmethod
    def validate_rating(cls, value: Any) -> int | float | None:
        if value is None:
            return None
        return _validate_quarter_star_rating(value)

    @field_validator("review", mode="before")
    @classmethod
    def validate_review(cls, value: Any) -> str | None:
        if value is None:
            return None
        return _validate_read_review(value)

    @field_validator("review_dimensions", mode="before")
    @classmethod
    def validate_review_dimensions(cls, value: Any) -> dict[str, int | float]:
        return _validate_review_dimensions_http(value)

    @field_validator("book_format", mode="before")
    @classmethod
    def validate_book_format(cls, value: Any) -> str | None:
        if value is None:
            return None
        return _validate_book_format_input(value)

    @field_validator("moods", mode="before")
    @classmethod
    def validate_moods(cls, value: Any) -> list[str]:
        return _validate_moods_http(value)

    @field_validator("pace", mode="before")
    @classmethod
    def validate_pace(cls, value: Any) -> str | None:
        return _validate_pace_http(value)

    @field_validator("content_warnings", mode="before")
    @classmethod
    def validate_content_warnings(cls, value: Any) -> str | None:
        if value is None:
            return None
        return _validate_content_warnings_note(value)

    @field_validator("narrator", "translator", mode="before")
    @classmethod
    def validate_merge_credit(cls, value: Any) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str) or len(" ".join(value.split())) > MAX_CONTRIBUTOR_CREDIT_LENGTH:
            raise HTTPException(400, f"Contributor credits must be text up to {MAX_CONTRIBUTOR_CREDIT_LENGTH} characters.")
        return normalize_contributor_credit(value)

    @field_validator("audio_minutes", mode="before")
    @classmethod
    def validate_merge_audio_minutes(cls, value: Any) -> int | None:
        return validate_audio_minutes_input(value)


ApiTokenScope = Literal["read", "read_write"]
ApiTokenExpirationPreset = Literal["7d", "30d", "90d", "1y", "custom", "never"]


class ApiTokenCreateIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    scope: ApiTokenScope = "read"
    expiration: ApiTokenExpirationPreset | None = None
    expires_at: str | None = Field(default=None, max_length=64)


class FeedTokenCreateIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    expiration: ApiTokenExpirationPreset | None = None
    expires_at: str | None = Field(default=None, max_length=64)


SUPPORTED_EMBEDDING_BACKENDS = frozenset(
    {"local", "fastembed", "ollama", "openai-compatible"}
)


def _validate_embedding_service_url(url: str) -> str:
    allowed = embedding_allowed_hosts()
    try:
        return validate_service_url(url, allowed)
    except ValueError as exc:
        parsed = urlparse(url)
        host = (parsed.hostname or "").strip().lower().strip("[]").rstrip(".")
        msg = str(exc)
        if (
            host
            and host != "metadata.google.internal"
            and host not in allowed
            and looks_like_local_host(host)
            and "AFTERWORD_EMBEDDING_ALLOWED_HOSTS" not in msg
        ):
            raise ValueError(
                f"{msg}; add trusted local runtime hosts to AFTERWORD_EMBEDDING_ALLOWED_HOSTS"
            ) from exc
        raise


def _embedding_targets_match(
    *,
    source_backend: str,
    source_url: str,
    target_backend: str,
    target_url: str,
) -> bool:
    norm_source_backend = str(source_backend or "").strip().lower()
    norm_target_backend = str(target_backend or "").strip().lower()
    if not norm_source_backend or norm_source_backend != norm_target_backend:
        return False
    if norm_target_backend in IN_PROCESS_EMBEDDING_BACKENDS:
        return True
    source_key = canonical_embedding_endpoint_key(
        source_url, norm_source_backend
    )
    target_key = canonical_embedding_endpoint_key(
        target_url, norm_target_backend
    )
    return source_key is not None and source_key == target_key


def _default_embedding_target_matches(
    *,
    target_backend: str,
    target_url: str,
) -> bool:
    default_backend = (
        str(settings.embedding_backend or "local").strip().lower() or "local"
    )
    default_url = str(settings.embedding_url or "").strip()
    return _embedding_targets_match(
        source_backend=default_backend,
        source_url=default_url,
        target_backend=target_backend,
        target_url=target_url,
    )


def _saved_embedding_target_matches(
    stored: Mapping[str, Any],
    *,
    target_backend: str,
    target_url: str,
) -> bool:
    saved_backend = str(
        stored.get("embedding_backend", settings.embedding_backend) or ""
    ).strip()
    saved_url = str(
        stored.get("embedding_url", settings.embedding_url) or ""
    ).strip()
    if not saved_url and saved_backend.lower() == "ollama":
        saved_url = str(settings.embedding_url or "").strip()
    effective_target_url = str(target_url or "").strip()
    if (
        not effective_target_url
        and str(target_backend or "").strip().lower() == "ollama"
    ):
        effective_target_url = str(settings.embedding_url or "").strip()
    return _embedding_targets_match(
        source_backend=saved_backend,
        source_url=saved_url,
        target_backend=target_backend,
        target_url=effective_target_url,
    )


def _resolve_saved_embedding_api_key(
    stored: Mapping[str, Any],
    *,
    target_backend: str,
    target_url: str,
) -> str:
    if not _saved_embedding_target_matches(
        stored,
        target_backend=target_backend,
        target_url=target_url,
    ):
        return ""
    if "embedding_api_key" in stored:
        return str(stored.get("embedding_api_key") or "").strip()
    if _default_embedding_target_matches(
        target_backend=target_backend,
        target_url=target_url,
    ):
        return str(settings.embedding_api_key or "").strip()
    return ""


def _canonical_librarr_target(value: str | None) -> str:
    raw = str(value or "").strip()
    if not raw or "\\" in raw:
        return ""
    parsed = urlparse(raw)
    if parsed.scheme.lower() not in {"http", "https"}:
        return ""
    if not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        return ""
    return canonical_librarr_url(raw)


def _saved_librarr_target_matches(
    stored: Mapping[str, Any],
    *,
    target_url: str,
) -> bool:
    saved_canonical = _canonical_librarr_target(stored.get("librarr_url", ""))
    target_canonical = _canonical_librarr_target(target_url)
    return bool(saved_canonical and target_canonical and saved_canonical == target_canonical)


class EngineSettings(BaseModel):
    embedding_backend: str = "local"
    embedding_model: str = "hashing-768"
    embedding_url: str = ""
    embedding_api_key: str = ""
    clear_embedding_api_key: bool = False
    librarr_url: str = ""
    librarr_api_key: str = ""
    clear_librarr_api_key: bool = False
    librarr_media_type: str = "audiobook"

    def validate_values(
        self,
        *,
        validate_embedding: bool = True,
        validate_librarr: bool = True,
        check_embedding_host: bool = True,
        check_librarr_host: bool = True,
    ):
        if validate_embedding:
            if self.embedding_backend not in SUPPORTED_EMBEDDING_BACKENDS: raise ValueError("Unsupported embedding backend")
            _, resolved_model = resolve_embedding_target(self.embedding_backend, self.embedding_model)
            if self.embedding_backend == "openai-compatible" and not resolved_model:
                raise ValueError("OpenAI-compatible providers require an explicit model name")
            if self.embedding_backend not in IN_PROCESS_EMBEDDING_BACKENDS:
                parsed = urlparse(self.embedding_url) if self.embedding_url else None
                if parsed and parsed.scheme not in {"http","https"}: raise ValueError("embedding URL must use HTTP or HTTPS")
                if parsed and (parsed.username or parsed.password or parsed.query or parsed.fragment): raise ValueError("embedding URL cannot contain credentials, query parameters, or fragments")
                if self.embedding_backend in {"ollama","openai-compatible"} and not self.embedding_url: raise ValueError("Remote embedding providers require an endpoint URL")
                if (
                    check_embedding_host
                    and self.embedding_backend in {"ollama", "openai-compatible"}
                    and self.embedding_url
                ):
                    _validate_embedding_service_url(self.embedding_url)
        if validate_librarr:
            parsed = urlparse(self.librarr_url) if self.librarr_url else None
            if parsed and parsed.scheme not in {"http","https"}: raise ValueError("Librarr URL must use HTTP or HTTPS")
            if parsed and (parsed.username or parsed.password or parsed.query or parsed.fragment): raise ValueError("Librarr URL cannot contain credentials, query parameters, or fragments")
            normalize_media_type(self.librarr_media_type)
            if check_librarr_host and self.librarr_url:
                allowed = parse_allowed_hosts(settings.librarr_allowed_hosts)
                validate_service_url(self.librarr_url, allowed)


class NYTApiKeyIn(BaseModel):
    api_key: str | None = Field(default=None, max_length=500)


class AssociationSettingsIn(BaseModel):
    openlibrary_enabled: bool = False
    openlibrary_contact: str = Field(default="", max_length=200)
    librarything_enabled: bool = False
    librarything_api_key: str | None = Field(default=None, max_length=500)
    google_books_api_key: str | None = Field(default=None, max_length=500)


class GoogleBooksKeyIn(BaseModel):
    api_key: str | None = Field(default=None, max_length=500)
    clear: bool = False


class LLMRerankSettingsIn(BaseModel):
    enabled: bool = False
    mode: str | None = Field(default=None, max_length=40)
    provider: str = Field(default="", max_length=120)
    api_url: str = Field(default="", max_length=500)
    api_key: str | None = Field(default=None, max_length=500)
    model: str = Field(default="", max_length=200)
    clear_api_key: bool = False

    def validate_values(
        self,
        *,
        mode_override: str | None = None,
        has_api_key: bool | None = None,
    ):
        raw_mode = self.mode if mode_override is None else mode_override
        norm_mode = (
            llm_reranker.normalize_llm_rerank_mode(raw_mode, allow_blank=True)
            if raw_mode is not None
            else ""
        )
        adapter = llm_reranker.get_llm_reranker_adapter(norm_mode, allow_blank=True)
        url = adapter.resolve_default_url(self.api_url) if norm_mode else self.api_url.strip()
        effective_has_key = (
            True
            if has_api_key is None and not norm_mode
            else (
                adapter.requires_api_key
                or bool(has_api_key)
                or (not self.clear_api_key and bool((self.api_key or "").strip()))
            )
        )
        if url:
            llm_reranker.validate_llm_api_url(
                url,
                mode=norm_mode,
                has_api_key=effective_has_key,
            )
        if self.enabled and (not url or not self.model.strip()):
            raise ValueError("LLM reranking requires both an API URL and a model")


class LLMRerankTestIn(BaseModel):
    mode: str | None = Field(default=None, max_length=40)
    provider: str | None = Field(default=None, max_length=120)
    api_url: str = Field(default="", max_length=500)
    api_key: str | None = Field(default=None, max_length=500)
    model: str = Field(default="", max_length=200)
    clear_api_key: bool = False
    use_saved_key: bool | None = None

    def validate_values(
        self,
        *,
        mode_override: str | None = None,
        has_api_key: bool | None = None,
    ):
        raw_mode = self.mode if mode_override is None else mode_override
        norm_mode = (
            llm_reranker.normalize_llm_rerank_mode(raw_mode, allow_blank=True)
            if raw_mode is not None
            else ""
        )
        adapter = llm_reranker.get_llm_reranker_adapter(norm_mode, allow_blank=True)
        url = self.api_url.strip()
        effective_has_key = (
            True
            if has_api_key is None and not norm_mode
            else (
                adapter.requires_api_key
                or bool(has_api_key)
                or (not self.clear_api_key and bool((self.api_key or "").strip()))
            )
        )
        if url:
            llm_reranker.validate_llm_api_url(
                url,
                mode=norm_mode,
                has_api_key=effective_has_key,
            )


class LLMModelsDiscoverIn(BaseModel):
    mode: str | None = Field(default=None, max_length=40)
    api_url: str = Field(default="", max_length=500)
    api_key: str | None = Field(default=None, max_length=500)
    use_saved_key: bool = False

    def validate_values(self) -> None:
        llm_reranker.normalize_llm_rerank_mode(self.mode or "ollama")


class EmbeddingModelsDiscoverIn(BaseModel):
    backend: str | None = Field(default=None, max_length=40)
    url: str = Field(default="", max_length=500)
    api_key: str | None = Field(default=None, max_length=500)
    use_saved_key: bool = False


class EmbeddingTestIn(BaseModel):
    backend: str | None = Field(default=None, max_length=40)
    model: str = Field(default="", max_length=200)
    url: str = Field(default="", max_length=500)
    api_key: str | None = Field(default=None, max_length=500)
    clear_api_key: bool = False
    use_saved_key: bool | None = None


def _persist_llm_rerank_status(
    *,
    status: str,
    error: str = "",
    attempted_at: str | None = None,
    private: dict | None = None,
) -> dict[str, str]:
    stamp = attempted_at or datetime.now(UTC).isoformat(timespec="seconds")
    updates: dict[str, str] = {
        "llm_rerank_last_status": status,
        "llm_rerank_last_attempt_at": stamp,
        "llm_rerank_last_error": error if status == "failed" else "",
    }
    if status == "succeeded":
        updates["llm_rerank_last_success_at"] = stamp
    upsert_settings(updates)
    if private is not None:
        private.update(updates)
    return updates


def _record_llm_rerank_outcome(
    llm_diag: Mapping[str, Any],
    *,
    profile_key: str,
    llm_cfg: Mapping[str, Any],
    top_k: int,
    llm_mode: str,
    error_override: Any = None,
    private: dict | None = None,
) -> None:
    if llm_diag.get("applied") and not llm_diag.get("cached"):
        llm_reranker.clear_circuit_breaker(profile_key)
        _persist_llm_rerank_status(
            status="succeeded",
            error="",
            private=private,
        )
    elif not llm_diag.get("applied") and llm_diag.get("reason") in {
        "fallback",
        "no_valid_ids",
    }:
        default_err = (
            "LLM rankings did not match any candidate IDs"
            if llm_diag.get("reason") == "no_valid_ids"
            else "LLM reranking request failed"
        )
        raw_err = (
            error_override
            if error_override is not None and str(error_override).strip()
            else (
                (llm_reranker.last_rerank_error() or default_err)
                if llm_diag.get("reason") == "fallback"
                else default_err
            )
        )
        err_msg = llm_reranker.sanitize_llm_error(
            raw_err,
            api_key=llm_cfg["api_key"],
        )
        llm_reranker.trip_circuit_breaker(
            profile_key,
            api_url=llm_cfg["api_url"],
            api_key=llm_cfg["api_key"],
            model=llm_cfg["model"],
            error=err_msg,
            top_k=top_k,
            max_delta=settings.llm_rerank_max_delta,
            mode=llm_mode,
        )
        _persist_llm_rerank_status(
            status="failed",
            error=err_msg,
            private=private,
        )


def api_token_list():
    """Return token metadata without ever returning a token value."""
    return identity_store.list_profile_api_tokens(current_profile_id() or "legacy")


def feed_token_list():
    """Return feed token metadata without ever returning a token value."""
    return identity_store.list_profile_feed_tokens(current_profile_id() or "legacy")


def _distinct_genres(items: list[dict[str, Any]]) -> list[str]:
    seen: dict[str, str] = {}
    for item in items:
        for genre in normalize_subjects(_parse_json_list(item.get("genres")), limit=8):
            cleaned = str(genre).strip()
            if cleaned:
                seen.setdefault(cleaned.casefold(), cleaned)
    return sorted(seen.values(), key=lambda value: (value.casefold(), value))


def _overview_recommendation_genres(connection: sqlite3.Connection) -> list[str]:
    rows = connection.execute(
        """
        SELECT c.genres
        FROM candidates c
        JOIN candidate_quality q ON q.candidate_id = c.id
        JOIN sources s ON s.id = c.source_id
        WHERE c.status = 'recommended'
          AND q.quality_status = 'accepted'
          AND s.enabled = 1
        """
    ).fetchall()
    return _distinct_genres([{"genres": row["genres"]} for row in rows])


MAX_EXCLUDE_GENRES = 20
MAX_EXCLUDE_GENRE_LENGTH = 100
_PUBLICATION_YEAR_EXACT_RE = re.compile(r"^\d{4}$")


def _validate_publication_year_param(
    value: int | str | None,
) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise HTTPException(
            status_code=400,
            detail=(
                f"Publication year filters must be four-digit years between "
                f"{MIN_PUBLICATION_YEAR} and {MAX_PUBLICATION_YEAR}."
            ),
        )
    if isinstance(value, int):
        year = value
    elif isinstance(value, str):
        cleaned = value.strip()
        if not cleaned:
            return None
        if not _PUBLICATION_YEAR_EXACT_RE.fullmatch(cleaned):
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Publication year filters must be four-digit years between "
                    f"{MIN_PUBLICATION_YEAR} and {MAX_PUBLICATION_YEAR}."
                ),
            )
        year = int(cleaned)
    else:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Publication year filters must be four-digit years between "
                f"{MIN_PUBLICATION_YEAR} and {MAX_PUBLICATION_YEAR}."
            ),
        )
    if year < MIN_PUBLICATION_YEAR or year > MAX_PUBLICATION_YEAR:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Publication year filters must be four-digit years between "
                f"{MIN_PUBLICATION_YEAR} and {MAX_PUBLICATION_YEAR}."
            ),
        )
    return year


def _validate_publication_year_bounds(
    published_after: int | str | None,
    published_before: int | str | None,
) -> tuple[int | None, int | None]:
    after_year = _validate_publication_year_param(published_after)
    before_year = _validate_publication_year_param(published_before)
    if (
        after_year is not None
        and before_year is not None
        and after_year > before_year
    ):
        raise HTTPException(
            status_code=400,
            detail="published_after must be less than or equal to published_before.",
        )
    return after_year, before_year


def _normalize_exclude_genres(
    exclude_genres: Sequence[str] | None,
) -> tuple[str, ...]:
    if not exclude_genres:
        return ()
    seen: set[str] = set()
    cleaned: list[str] = []
    for raw in exclude_genres:
        value = str(raw or "").strip()
        if not value:
            continue
        key = value.casefold()
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(value)
    return tuple(cleaned)


def _validate_exclude_genres_query(
    exclude_genres: Sequence[str] | None,
) -> tuple[str, ...]:
    if not exclude_genres:
        return ()
    if len(exclude_genres) > MAX_EXCLUDE_GENRES:
        raise HTTPException(
            status_code=400,
            detail=f"At most {MAX_EXCLUDE_GENRES} excluded genres are allowed.",
        )
    for raw in exclude_genres:
        if len(str(raw or "").strip()) > MAX_EXCLUDE_GENRE_LENGTH:
            raise HTTPException(
                status_code=400,
                detail=f"Excluded genres must be at most {MAX_EXCLUDE_GENRE_LENGTH} characters.",
            )
    return _normalize_exclude_genres(exclude_genres)


_VALID_RECOMMENDATION_LENGTHS = frozenset({"short", "medium", "long"})


def _validate_length_query(length: str | None) -> str | None:
    if length is None:
        return None
    normalized = length.strip().lower()
    if not normalized:
        return None
    if normalized not in _VALID_RECOMMENDATION_LENGTHS:
        raise HTTPException(
            status_code=400,
            detail="Invalid length filter. Choose short, medium, or long.",
        )
    return normalized


_VALID_RELEASE_STATUSES = frozenset({"all", "published", "upcoming"})


def _validate_release_status_query(release_status: str | None) -> str | None:
    if release_status is None:
        return None
    normalized = release_status.strip().lower()
    if not normalized or normalized == "all":
        return None
    if normalized not in _VALID_RELEASE_STATUSES:
        raise HTTPException(
            status_code=400,
            detail="Invalid release_status filter. Choose all, published, or upcoming.",
        )
    return normalized


_VALID_RECOMMENDATION_SORTS = frozenset({"score", "release_asc"})


def _validate_sort_query(sort: str | None) -> str:
    if sort is None:
        return "score"
    normalized = sort.strip().lower()
    if not normalized:
        return "score"
    if normalized not in _VALID_RECOMMENDATION_SORTS:
        raise HTTPException(
            status_code=400,
            detail="Invalid sort order. Choose score or release_asc.",
        )
    return normalized


def _format_recommendation_item(
    item: dict[str, Any],
    *,
    format_urls: bool = True,
    provenance_series_tags: Sequence[str] | None = None,
    started_series: StartedSeriesIndex | None = None,
    read_author_keys: Collection[str] | None = None,
) -> dict[str, Any]:
    formatted = dict(item)
    formatted["source_enabled"] = bool(formatted.get("source_enabled", 1))
    if "source_filter_eligible" in formatted:
        formatted["source_filter_eligible"] = bool(formatted["source_filter_eligible"])
    raw_genres = _parse_json_list(formatted.get("genres"))
    series_inputs = [*raw_genres, *(provenance_series_tags or ())]
    series_label = formatted.get("series_label") or derive_series_label(
        formatted.get("title"), series_inputs
    )
    meta = derive_series_metadata_from_label(series_label)
    formatted["series_label"] = series_label
    formatted["series_name"] = (
        formatted["series_name"] if "series_name" in formatted else meta.series_name
    )
    formatted["series_volume"] = (
        formatted["series_volume"] if "series_volume" in formatted else meta.series_volume
    )
    formatted["is_standalone"] = (
        bool(formatted["is_standalone"])
        if "is_standalone" in formatted
        else meta.is_standalone
    )
    if started_series is not None:
        is_cont, context = started_series.match_candidate(
            formatted,
            series_name=formatted.get("series_name"),
            series_label=formatted.get("series_label"),
        )
        formatted["series_continuation"] = is_cont
        formatted["series_context"] = context
    else:
        formatted.setdefault("series_continuation", False)
        formatted.setdefault("series_context", None)
    if read_author_keys is not None:
        formatted["known_author"] = ReadIdentityIndex.matches_author_keys(
            formatted, read_author_keys
        )
    else:
        formatted["known_author"] = bool(formatted.get("known_author", False))
    formatted["genres"] = normalize_subjects(raw_genres, limit=8)
    formatted["isbn13"] = str(formatted.get("isbn13") or "").strip() or None
    formatted["isbn10"] = str(formatted.get("isbn10") or "").strip() or None
    formatted["note"] = str(formatted.get("note") or "")
    formatted["content_warnings"] = _normalize_content_warnings_note(
        formatted.get("content_warnings")
    )
    formatted["matched_content_warnings"] = list(
        formatted.get("matched_content_warnings") or []
    )
    formatted["tags"] = normalize_personal_tags(_parse_json_list(formatted.get("tags")))
    formatted["owned"] = bool(formatted.get("owned"))
    formatted["book_format"] = normalize_book_format(formatted.get("book_format"))
    formatted["moods"] = parse_stored_moods(formatted.get("moods"))
    formatted["pace"] = normalize_pace(formatted.get("pace"))
    formatted["narrator"] = normalize_contributor_credit(formatted.get("narrator"))
    formatted["translator"] = normalize_contributor_credit(formatted.get("translator"))
    formatted["original_language"] = normalize_original_language(
        formatted.get("original_language")
    )
    formatted["country"] = normalize_country(formatted.get("country"))
    formatted["audio_minutes"] = normalize_audio_minutes(formatted.get("audio_minutes"))
    formatted["shelf_location"] = normalize_shelf_location(
        formatted.get("shelf_location")
    )
    formatted["acquisition_source"] = normalize_acquisition_source(
        formatted.get("acquisition_source")
    )
    formatted["acquired_at"] = normalize_acquired_at(formatted.get("acquired_at"))
    formatted["purchase_price"] = normalize_purchase_price(
        formatted.get("purchase_price")
    )
    formatted["recommended_by"] = normalize_recommended_by(
        formatted.get("recommended_by")
    )
    formatted["copy_condition"] = normalize_copy_condition(
        formatted.get("copy_condition")
    )
    formatted["inventory_status"] = normalize_inventory_status(
        formatted.get("inventory_status")
    )
    formatted["last_verified_at"] = normalize_last_verified_at(
        formatted.get("last_verified_at")
    )
    formatted["dnf_reason"] = (
        normalize_dnf_reason(formatted.get("dnf_reason"))
        if formatted.get("status") == "dnf"
        else None
    )
    formatted["affects_taste"] = (
        normalize_stored_affects_taste(formatted.get("affects_taste"))
        if formatted.get("status") == "dnf"
        else None
    )
    formatted.setdefault("active_loan", None)
    formatted.setdefault("awards", [])
    formatted["first_publication_year"] = _normalize_first_publication_year(
        formatted.get("first_publication_year")
    )
    formatted["page_count"] = parse_page_count(formatted.get("page_count"))
    formatted["shortlist_position"] = _normalize_shortlist_position(
        formatted.get("shortlist_position")
    )
    formatted["explanation"] = normalize_explanation_items(
        _parse_json_list(formatted.get("explanation")),
        genres=formatted["genres"],
        author=formatted.get("author"),
        additional_authors=formatted.get("additional_authors"),
        release_date=formatted.get("release_date"),
    )
    if format_urls:
        _format_recommendation_urls([formatted])
    return formatted


def _slice_discovery_pool(
    *,
    recommended: list[dict[str, Any]],
    non_recommended: list[dict[str, Any]],
    status: str | None,
    limit: int | None,
    offset: int,
    recommended_limit: int | None,
    sort: str = "score",
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], bool, int, int | None]:
    ranked = recommended if status == "recommended" else recommended + non_recommended
    if sort == "release_asc" and status != "recommended":
        ranked = sorted(ranked, key=release_date_sort_key)
    if recommended_limit is not None and status is None and offset == 0:
        cap = max(0, int(recommended_limit))
        discovery_slice = recommended[:cap]
        remaining = [
            item
            for item in non_recommended
            if item.get("status") in {"saved", "imported", "new"}
        ]
        recommendations = discovery_slice + remaining
        has_more = len(recommended) > len(discovery_slice)
        return recommendations, discovery_slice, has_more, 0, cap
    start = max(0, int(offset))
    end = None if limit is None else start + max(0, int(limit))
    recommendations = ranked[start:end]
    discovery_slice = [
        item for item in recommendations if item.get("status") == "recommended"
    ]
    has_more = bool(end is not None and len(ranked) > end)
    return recommendations, discovery_slice, has_more, start, limit


EXPLORATION_SEED_WINDOW_SECONDS = 1800
_EXPLORATION_PROFILE_ID_RE = re.compile(r"^(?:legacy|[0-9a-f]{32})$")


def _connection_matches_profile(connection, profile_id: str) -> bool:
    if not _EXPLORATION_PROFILE_ID_RE.fullmatch(profile_id):
        return False
    if connection is None:
        return True
    try:
        expected = str(profile_database_path(profile_id).resolve())
        for _seq, name, filename in connection.execute(
            "PRAGMA database_list"
        ).fetchall():
            if name == "main":
                if not filename:
                    return False
                return str(Path(filename).resolve()) == expected
    except (OSError, sqlite3.Error, ValueError):
        return False
    return False


def _extract_owned_discovery_seed(
    run_row: Any,
    *,
    caller_profile_id: str,
    caller_session_id: str,
) -> str | None:
    if run_row is None or not caller_profile_id or not caller_session_id:
        return None
    if not _EXPLORATION_PROFILE_ID_RE.fullmatch(caller_profile_id):
        return None
    raw_session = run_row["session_id"]
    if not isinstance(raw_session, str):
        return None
    stored_session_id = raw_session.strip()
    if not stored_session_id or stored_session_id != caller_session_id:
        return None
    raw_metadata = run_row["metadata"]
    if not raw_metadata or not isinstance(raw_metadata, str):
        return None
    if not is_discovery_run_metadata(raw_metadata):
        return None
    try:
        parsed = json.loads(raw_metadata)
    except (TypeError, ValueError):
        return None
    if not isinstance(parsed, dict):
        return None
    if str(parsed.get("surface") or "").strip() == "digest_review":
        return None
    if "profile_id" in parsed:
        stored_profile = parsed.get("profile_id")
        if (
            not isinstance(stored_profile, str)
            or not stored_profile.strip()
            or stored_profile.strip() != caller_profile_id
        ):
            return None
    if "exploration_seed" in parsed:
        raw_seed = parsed.get("exploration_seed")
        if not isinstance(raw_seed, str) or not raw_seed.strip():
            return None
        try:
            return _validate_identifier(raw_seed.strip(), "exploration seed")
        except ValueError:
            return None
    raw_id = run_row["id"]
    if isinstance(raw_id, str) and raw_id.strip():
        try:
            return _validate_identifier(raw_id.strip(), "recommendation run")
        except ValueError:
            return None
    return None


def _extract_owned_seed_rerank_state(
    run_row: Any,
    *,
    caller_profile_id: str,
    caller_session_id: str,
    expected_database_path: Path,
    expected_restore_epoch: int,
    epoch_current: bool,
) -> dict[str, Any] | None:
    if (
        not epoch_current
        or run_row is None
        or not caller_profile_id
        or not caller_session_id
    ):
        return None
    if not _EXPLORATION_PROFILE_ID_RE.fullmatch(caller_profile_id):
        return None
    raw_session = run_row["session_id"]
    if not isinstance(raw_session, str) or raw_session.strip() != caller_session_id:
        return None
    raw_metadata = run_row["metadata"]
    if (
        not raw_metadata
        or not isinstance(raw_metadata, str)
        or not is_discovery_run_metadata(raw_metadata)
    ):
        return None
    try:
        parsed = json.loads(raw_metadata)
    except (TypeError, ValueError):
        return None
    if not isinstance(parsed, dict):
        return None
    stored_profile = parsed.get("profile_id")
    if (
        not isinstance(stored_profile, str)
        or not stored_profile.strip()
        or stored_profile.strip() != caller_profile_id
    ):
        return None
    raw_rerank = parsed.get("llm_rerank")
    if not isinstance(raw_rerank, Mapping):
        return None
    applied = raw_rerank.get("applied")
    if not isinstance(applied, bool):
        return None
    stored_db = raw_rerank.get("database_path")
    if not isinstance(stored_db, str) or not stored_db.strip():
        return None
    try:
        if Path(stored_db).resolve() != expected_database_path.resolve():
            return None
    except (OSError, ValueError):
        return None
    stored_epoch = raw_rerank.get("restore_epoch")
    if (
        isinstance(stored_epoch, bool)
        or not isinstance(stored_epoch, int)
        or int(stored_epoch) != int(expected_restore_epoch)
    ):
        return None
    raw_source = raw_rerank.get("source_run_id") or run_row["id"]
    if not isinstance(raw_source, str) or not raw_source.strip():
        return None
    try:
        source_run_id = _validate_identifier(raw_source.strip(), "recommendation run")
    except ValueError:
        return None
    raw_cache_key = str(raw_rerank.get("cache_key") or "").strip()
    cache_key = (
        raw_cache_key if re.fullmatch(r"[0-9a-f]{64}", raw_cache_key) else ""
    )
    raw_mode = str(raw_rerank.get("mode") or "").strip()
    mode = raw_mode if raw_mode in {"adjustments", "listwise"} else ""
    raw_top_k = raw_rerank.get("top_k")
    top_k = (
        int(raw_top_k)
        if isinstance(raw_top_k, int) and not isinstance(raw_top_k, bool) and raw_top_k >= 0
        else None
    )
    raw_max_delta = raw_rerank.get("max_delta")
    max_delta = (
        float(raw_max_delta)
        if isinstance(raw_max_delta, (int, float))
        and not isinstance(raw_max_delta, bool)
        and math.isfinite(float(raw_max_delta))
        and float(raw_max_delta) >= 0.0
        else None
    )
    state: dict[str, Any] = {
        "applied": applied,
        "reason": str(raw_rerank.get("reason") or "")[:64],
        "cache_key": cache_key,
        "database_path": str(expected_database_path.resolve()),
        "restore_epoch": int(expected_restore_epoch),
        "source_run_id": source_run_id,
    }
    if mode:
        state["mode"] = mode
    if top_k is not None:
        state["top_k"] = top_k
    if max_delta is not None:
        state["max_delta"] = max_delta
    raw_payload = raw_rerank.get("payload")
    if isinstance(raw_payload, Mapping):
        state["payload"] = dict(raw_payload)
    return state


def _extract_owned_seed_fatigue_anchor(
    run_row: Any,
    *,
    caller_profile_id: str,
    caller_session_id: str,
) -> tuple[datetime, str] | None:
    if run_row is None or not caller_profile_id or not caller_session_id:
        return None
    if not _EXPLORATION_PROFILE_ID_RE.fullmatch(caller_profile_id):
        return None
    raw_session = run_row["session_id"]
    if not isinstance(raw_session, str):
        return None
    stored_session_id = raw_session.strip()
    if not stored_session_id or stored_session_id != caller_session_id:
        return None
    raw_metadata = run_row["metadata"]
    if (
        not raw_metadata
        or not isinstance(raw_metadata, str)
        or not is_discovery_run_metadata(raw_metadata)
    ):
        return None
    try:
        parsed = json.loads(raw_metadata)
    except (TypeError, ValueError):
        return None
    if not isinstance(parsed, dict):
        return None
    if str(parsed.get("surface") or "").strip() == "digest_review":
        return None
    stored_profile = parsed.get("profile_id")
    if (
        not isinstance(stored_profile, str)
        or not stored_profile.strip()
        or stored_profile.strip() != caller_profile_id
    ):
        return None
    raw_id = run_row["id"]
    if not isinstance(raw_id, str) or not raw_id.strip():
        return None
    try:
        validated_run_id = _validate_identifier(raw_id.strip(), "recommendation run")
    except ValueError:
        return None
    created_time, _ = _read_time(run_row["created_at"])
    if created_time is None:
        return None
    return created_time, validated_run_id


def _resolve_seed_fatigue_anchor(
    connection,
    *,
    offset: int,
    profile_id: str = "",
    session_id: str = "",
    seed_run_id: str | None = None,
) -> tuple[datetime, str] | None:
    if not seed_run_id or int(offset) <= 0:
        return None
    caller_profile_id = (profile_id or "").strip()
    caller_session_id = (session_id or "").strip()
    try:
        if caller_session_id:
            _validate_identifier(caller_session_id, "session identifier")
        validated_seed = _validate_identifier(seed_run_id, "seed recommendation run")
    except ValueError:
        return None
    if (
        not caller_profile_id
        or not caller_session_id
        or not _connection_matches_profile(connection, caller_profile_id)
    ):
        return None
    if connection is not None:
        run_row = connection.execute(
            "SELECT id, session_id, metadata, created_at FROM recommendation_runs "
            "WHERE id=? AND session_id=?",
            (validated_seed, caller_session_id),
        ).fetchone()
    else:
        with profile_scope(caller_profile_id):
            run_row = row(
                "SELECT id, session_id, metadata, created_at FROM recommendation_runs "
                "WHERE id=? AND session_id=?",
                (validated_seed, caller_session_id),
            )
    return _extract_owned_seed_fatigue_anchor(
        run_row,
        caller_profile_id=caller_profile_id,
        caller_session_id=caller_session_id,
    )


def _resolve_seed_rerank_state(
    connection,
    *,
    offset: int,
    profile_id: str = "",
    session_id: str = "",
    seed_run_id: str | None = None,
    llm_profile_id: str = "",
    llm_database_path: Path,
) -> dict[str, Any] | None:
    if not seed_run_id or int(offset) <= 0:
        return None
    caller_profile_id = (profile_id or "").strip()
    caller_session_id = (session_id or "").strip()
    if caller_session_id:
        _validate_identifier(caller_session_id, "session identifier")
    validated_seed = _validate_identifier(seed_run_id, "seed recommendation run")
    if (
        not caller_profile_id
        or not caller_session_id
        or not _connection_matches_profile(connection, caller_profile_id)
    ):
        return None
    resolved_db_path, current_epoch, epoch_current = (
        llm_reranker.resolve_rerank_restore_epoch(
            llm_profile_id or caller_profile_id, llm_database_path
        )
    )
    if not epoch_current:
        return None
    if connection is not None:
        run_row = connection.execute(
            "SELECT id, session_id, metadata FROM recommendation_runs "
            "WHERE id=? AND session_id=?",
            (validated_seed, caller_session_id),
        ).fetchone()
    else:
        with profile_scope(caller_profile_id):
            run_row = row(
                "SELECT id, session_id, metadata FROM recommendation_runs "
                "WHERE id=? AND session_id=?",
                (validated_seed, caller_session_id),
            )
    return _extract_owned_seed_rerank_state(
        run_row,
        caller_profile_id=caller_profile_id,
        caller_session_id=caller_session_id,
        expected_database_path=resolved_db_path,
        expected_restore_epoch=current_epoch,
        epoch_current=epoch_current,
    )


def _replay_owned_seed_rerank(
    connection,
    candidates: Sequence[dict[str, Any]],
    seed_state: Mapping[str, Any],
    *,
    caller_profile_id: str,
    caller_session_id: str,
    llm_profile_id: str,
    llm_database_path: Path,
) -> tuple[list[dict[str, Any]], dict[str, Any]] | None:
    if not seed_state.get("applied"):
        return None
    seed_top_k = (
        int(seed_state["top_k"])
        if seed_state.get("top_k") is not None
        else int(settings.llm_rerank_top_k)
    )
    seed_max_delta = (
        float(seed_state["max_delta"])
        if seed_state.get("max_delta") is not None
        else float(settings.llm_rerank_max_delta)
    )
    cache_key = str(seed_state.get("cache_key") or "").strip()
    expected_epoch = int(seed_state["restore_epoch"])
    if cache_key:
        cached_replay = llm_reranker.replay_cached_rerank_by_key(
            candidates,
            cache_key=cache_key,
            profile_id=llm_profile_id or caller_profile_id,
            database_path=llm_database_path,
            expected_restore_epoch=expected_epoch,
            top_k=seed_top_k,
            max_delta=seed_max_delta,
        )
        if cached_replay is not None:
            return cached_replay

    resolved_db_path, current_epoch, epoch_current = (
        llm_reranker.resolve_rerank_restore_epoch(
            llm_profile_id or caller_profile_id, llm_database_path
        )
    )
    if not epoch_current or current_epoch != expected_epoch:
        return None

    def _apply_stage_payload(
        kind: str,
        items: Sequence[dict[str, Any]],
        *,
        top_k_val: int,
        max_delta_val: float,
        legacy_explanations: bool = False,
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        if kind == "adjustments":
            reranked, diag = apply_llm_rerank_adjustments(
                candidates,
                items,
                top_k=top_k_val,
                max_delta=max_delta_val,
                **({"legacy_explanations": True} if legacy_explanations else {}),
            )
        else:
            reranked, diag = apply_llm_rerank_order(
                candidates,
                items,
                top_k=top_k_val,
                max_nudge=max_delta_val,
                **({"legacy_explanations": True} if legacy_explanations else {}),
            )
        return reranked, {
            **diag,
            "cached": True,
            **({"cache_key": cache_key} if cache_key else {}),
            "restore_epoch": current_epoch,
        }

    source_run_id = str(seed_state.get("source_run_id") or "").strip()
    source_state: dict[str, Any] | None = None
    if source_run_id:
        def _load_from_con(con):
            src_row = con.execute(
                "SELECT id, session_id, metadata FROM recommendation_runs "
                "WHERE id=? AND session_id=?",
                (source_run_id, caller_session_id),
            ).fetchone()
            verified_src = _extract_owned_seed_rerank_state(
                src_row,
                caller_profile_id=caller_profile_id,
                caller_session_id=caller_session_id,
                expected_database_path=resolved_db_path,
                expected_restore_epoch=current_epoch,
                epoch_current=epoch_current,
            )
            if verified_src is None:
                return None, None
            return verified_src, load_decision_evidence(
                con,
                source_run_id,
                include_vectors=False,
            )

        if connection is not None:
            source_state, evidence = _load_from_con(connection)
        else:
            with profile_scope(caller_profile_id), connect() as scoped_con:
                source_state, evidence = _load_from_con(scoped_con)

        if isinstance(evidence, Mapping) and evidence.get("capture_status") == "complete":
            decision_doc = evidence.get("decision")
            if not isinstance(decision_doc, Mapping):
                decision_doc = evidence
            policy = decision_doc.get("policy") or {}
            policy_ver = (
                str(policy.get("version") or "").strip()
                if isinstance(policy, Mapping)
                else ""
            )
            use_legacy_exp = policy_ver != DECISION_POLICY_VERSION and policy_ver.endswith(
                ("-v1", "-v2", "-v3")
            )
            stage_inputs = decision_doc.get("stage_inputs") or {}
            llm_stage = (
                stage_inputs.get("llm_rerank")
                if isinstance(stage_inputs, Mapping)
                else None
            )
            if isinstance(llm_stage, Mapping) and llm_stage.get("mode") in {
                "adjustments",
                "listwise",
            }:
                stage_cfg = llm_stage.get("settings") or {}
                stage_top_k = int(stage_cfg.get("top_k", seed_top_k))
                stage_max_delta = float(stage_cfg.get("max_delta", seed_max_delta))
                stage_mode = str(llm_stage["mode"])
                stage_items = list(
                    llm_stage.get(
                        "adjustments" if stage_mode == "adjustments" else "rankings"
                    )
                    or []
                )
                return _apply_stage_payload(
                    stage_mode,
                    stage_items,
                    top_k_val=stage_top_k,
                    max_delta_val=stage_max_delta,
                    legacy_explanations=use_legacy_exp,
                )

    inline_payload = seed_state.get("payload")
    if not isinstance(inline_payload, Mapping) and isinstance(source_state, Mapping):
        inline_payload = source_state.get("payload")
    if isinstance(inline_payload, Mapping):
        kind = str(inline_payload.get("kind") or "")
        items = inline_payload.get("items")
        if kind in {"adjustments", "listwise"} and isinstance(items, list):
            return _apply_stage_payload(
                kind,
                [dict(entry) for entry in items if isinstance(entry, Mapping)],
                top_k_val=seed_top_k,
                max_delta_val=seed_max_delta,
            )
    return None


def _resolve_exploration_seed(
    connection,
    *,
    planned_run_id: str,
    offset: int,
    ranking_at: datetime,
    profile_id: str = "",
    session_id: str = "",
    seed_run_id: str | None = None,
    track_impressions: bool = True,
) -> str:
    caller_profile_id = (profile_id or current_profile_id() or "").strip()
    caller_session_id = (session_id or "").strip()
    if caller_session_id:
        _validate_identifier(caller_session_id, "session identifier")

    def _caller_fallback_seed() -> str:
        if (
            track_impressions
            or not caller_profile_id
            or not caller_session_id
            or not _EXPLORATION_PROFILE_ID_RE.fullmatch(caller_profile_id)
        ):
            return planned_run_id
        bucket = int(ranking_at.timestamp()) // EXPLORATION_SEED_WINDOW_SECONDS
        return f"window:{bucket:010d}"

    if seed_run_id:
        validated_seed = _validate_identifier(
            seed_run_id, "seed recommendation run"
        )
        if (
            not caller_profile_id
            or not caller_session_id
            or not _connection_matches_profile(connection, caller_profile_id)
        ):
            return _caller_fallback_seed()
        if connection is not None:
            run_row = connection.execute(
                "SELECT id, session_id, metadata FROM recommendation_runs "
                "WHERE id=? AND session_id=?",
                (validated_seed, caller_session_id),
            ).fetchone()
        else:
            with profile_scope(caller_profile_id):
                run_row = row(
                    "SELECT id, session_id, metadata FROM recommendation_runs "
                    "WHERE id=? AND session_id=?",
                    (validated_seed, caller_session_id),
                )
        owned_seed = _extract_owned_discovery_seed(
            run_row,
            caller_profile_id=caller_profile_id,
            caller_session_id=caller_session_id,
        )
        if owned_seed is not None:
            return owned_seed
        return _caller_fallback_seed()
    if int(offset) <= 0:
        return planned_run_id
    if (
        not caller_profile_id
        or not caller_session_id
        or not _connection_matches_profile(connection, caller_profile_id)
    ):
        return _caller_fallback_seed()
    if connection is not None:
        recent_runs = connection.execute(
            "SELECT id, session_id, metadata, created_at FROM recommendation_runs "
            "WHERE session_id=? ORDER BY created_at DESC, rowid DESC LIMIT 20",
            (caller_session_id,),
        ).fetchall()
    else:
        with profile_scope(caller_profile_id):
            recent_runs = rows(
                "SELECT id, session_id, metadata, created_at FROM recommendation_runs "
                "WHERE session_id=? ORDER BY created_at DESC, rowid DESC LIMIT 20",
                (caller_session_id,),
            )
    for candidate_run in recent_runs:
        owned_seed = _extract_owned_discovery_seed(
            candidate_run,
            caller_profile_id=caller_profile_id,
            caller_session_id=caller_session_id,
        )
        if owned_seed is None:
            continue
        created_time, _ = _read_time(candidate_run["created_at"])
        if (
            created_time is not None
            and abs((ranking_at - created_time).total_seconds())
            <= EXPLORATION_SEED_WINDOW_SECONDS
        ):
            return owned_seed
    return _caller_fallback_seed()


def _load_llm_rerank_inputs(
    connection, interaction_events: list[dict[str, Any]], *, projected_reads=None
):
    fetch = (
        (lambda sql, values=(): [dict(item) for item in connection.execute(sql, values).fetchall()])
        if connection is not None
        else rows
    )
    if projected_reads is None:
        _, projected_reads = _load_recommendation_read_context(connection)
    read_rows = [dict(item) for item in projected_reads]

    event_cids = sorted(
        {
            int(ev["candidate_id"])
            for ev in interaction_events
            if ev.get("candidate_id") is not None
        }
    )
    candidate_identities: dict[int, dict[str, Any]] = {}
    for start in range(0, len(event_cids), 500):
        batch = event_cids[start : start + 500]
        if not batch:
            continue
        marks = ",".join("?" for _ in batch)
        projection = _candidate_quality_identity_projection(connection)
        try:
            found = fetch(
                f"SELECT c.id,c.source_url,c.isbn13,c.isbn10,{projection} "
                "FROM candidates c LEFT JOIN candidate_quality q ON q.candidate_id=c.id "
                f"WHERE c.id IN ({marks})",
                batch,
            )
            for item in found:
                candidate_identities[int(item["id"])] = dict(item)
        except sqlite3.OperationalError:
            break

    llm_events = [
        {**candidate_identities.get(int(ev["candidate_id"]), {}), **ev}
        if ev.get("candidate_id") is not None
        else dict(ev)
        for ev in interaction_events
    ]
    return read_rows, llm_events


STAGE_POOL_FIELDS = (
    "id",
    "score",
    "explanation",
    "fatigue_penalty",
    "propensity",
)


def _project_stage_pool(items: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    projected: list[dict[str, Any]] = []
    for item in items:
        entry: dict[str, Any] = {}
        for key in STAGE_POOL_FIELDS:
            if key in item:
                value = item[key]
                entry[key] = (
                    list(value)
                    if key == "explanation" and isinstance(value, list)
                    else value
                )
        projected.append(entry)
    return projected


def _connection_database_path(connection) -> Path | None:
    if connection is None:
        return None
    try:
        rows = connection.execute("PRAGMA database_list").fetchall()
    except Exception:
        return None
    for db_row in rows:
        name = (
            db_row["name"]
            if isinstance(db_row, Mapping) or hasattr(db_row, "keys")
            else db_row[1]
        )
        file_path = (
            db_row["file"]
            if isinstance(db_row, Mapping) or hasattr(db_row, "keys")
            else db_row[2]
        )
        if name == "main" and file_path:
            return Path(str(file_path))
    return None


def _prepare_tracked_recommendations(
    *,
    status: str | None = None,
    limit: int | None = 100,
    offset: int = 0,
    search: str | None = None,
    search_mode: str = "literal",
    semantic_query_vector: Any | None = None,
    semantic_target_fence: EmbeddingTargetFence | None = None,
    genre: str | None = None,
    exclude_genres: Sequence[str] | None = None,
    source_id: int | None = None,
    length: str | None = None,
    series_mode: str | None = None,
    author_familiarity: str | None = None,
    similar_to_read: int | None = None,
    similar_to_candidate: int | None = None,
    similar_to_list: int | None = None,
    published_after: int | None = None,
    published_before: int | None = None,
    release_status: str | None = None,
    owned_only: bool = False,
    book_format: str | None = None,
    narrator: str | None = None,
    translator: str | None = None,
    translated_only: bool = False,
    original_language: str | None = None,
    country: str | None = None,
    on_loan_only: bool = False,
    on_hold_only: bool = False,
    award: str | None = None,
    honor_level: str | None = None,
    sort: str | None = None,
    connection=None,
    recommended_limit: int | None = None,
    identity_context=None,
    decision_index: WorkIdentityIndex | None = None,
    include_imported: bool = False,
    private: dict | None = None,
    projected_reads=None,
    pool_summary: dict[str, Any] | None = None,
    page_summary: dict[str, Any] | None = None,
    candidate_ids: Sequence[int] | None = None,
    surface: str | None = None,
    track: bool = True,
    track_impressions: bool = True,
    session_id: str = "",
    seed_run_id: str | None = None,
) -> dict[str, Any]:
    _validate_similarity_anchor_params(
        similar_to_read=similar_to_read,
        similar_to_candidate=similar_to_candidate,
        similar_to_list=similar_to_list,
    )
    has_similarity_anchor = (
        similar_to_read is not None
        or similar_to_candidate is not None
        or similar_to_list is not None
    )
    has_active_semantic_search = (
        str(search_mode or "literal").strip().casefold() == "semantic"
        and semantic_query_vector is not None
    )
    effective_track = bool(track and track_impressions)
    if isinstance(status, str):
        status = status.strip()
    effective_session_id = (current_session_id() or session_id or "").strip()
    if effective_session_id:
        _validate_identifier(effective_session_id, "session identifier")
    authenticated_profile_id = (current_profile_id() or "").strip()
    profile_id = authenticated_profile_id or "legacy"
    conn_db_path = _connection_database_path(connection)
    active_db_path = profile_database_path()
    conn_matches_active = (
        conn_db_path is None or conn_db_path.resolve() == active_db_path.resolve()
    )
    llm_database_path = conn_db_path if conn_db_path is not None else active_db_path
    llm_profile_id = (
        profile_id
        if conn_matches_active
        else (
            conn_db_path.stem
            if conn_db_path is not None
            and conn_db_path.parent.name == "profiles"
            and bool(re.fullmatch(r"[0-9a-f]{32}", conn_db_path.stem))
            else ""
        )
    )
    ranking_at = datetime.now(UTC)
    if decision_index is None and status not in {"decisions", "rejected", "maybe_later", "dnf", "saved", "imported"}:
        decision_index = active_decision_identity_index(connection)
    clean_exclude_genres = _normalize_exclude_genres(exclude_genres)
    clean_published_after, clean_published_before = _validate_publication_year_bounds(
        published_after, published_before
    )
    clean_release_status = _validate_release_status_query(release_status)
    clean_sort = _validate_sort_query(sort)
    clean_length = _validate_length_query(length)
    clean_series_mode = _normalize_series_mode(series_mode)
    clean_author_familiarity = _normalize_author_familiarity(author_familiarity)
    clean_owned_only = bool(owned_only)
    clean_book_format = _validate_book_format_query(book_format)
    clean_narrator = normalize_contributor_credit(narrator)
    clean_translator = normalize_contributor_credit(translator)
    clean_translated_only = bool(translated_only)
    clean_original_language = normalize_original_language(original_language)
    clean_country = normalize_country(country)
    clean_on_loan_only = bool(on_loan_only)
    clean_on_hold_only = bool(on_hold_only)
    clean_award = _validate_award_query(award)
    clean_honor_level = _validate_honor_level_query(honor_level)
    is_filtered = bool(
        (search and search.strip())
        or (genre and genre.strip())
        or clean_exclude_genres
        or source_id is not None
        or clean_length is not None
        or clean_series_mode is not None
        or clean_author_familiarity is not None
        or has_similarity_anchor
        or clean_published_after is not None
        or clean_published_before is not None
        or clean_release_status is not None
        or clean_owned_only
        or clean_book_format is not None
        or clean_narrator is not None
        or clean_translator is not None
        or clean_translated_only
        or clean_original_language is not None
        or clean_country is not None
        or clean_on_loan_only
        or clean_on_hold_only
        or clean_award is not None
        or clean_honor_level is not None
        or clean_sort != "score"
    )
    base_pool = personalized_pool = None
    ranked = None
    recommendations = None
    fallback_pool = None
    has_more = False
    planned_run_id = ""
    exploration_seed = ""
    run_session_id = ""
    exploration_scope = ""
    interaction_events: list[dict[str, Any]] = []
    cached_vectors: dict[int, Any] = {}
    document_hashes: dict[int, str] | None = None
    embedding_backend: str | None = None
    embedding_model: str | None = None
    embedding_rows: dict[int, tuple[str, int]] | None = None
    queried_embedding_ids: frozenset[int] | None = None
    visible_day_counts: dict[int, int] = {}
    fatigue_settings = {
        "enabled": bool(settings.impression_fatigue_enabled),
        "window_days": int(settings.impression_fatigue_window_days),
        "grace_days": int(settings.impression_fatigue_grace_days),
        "penalty_per_day": float(settings.impression_fatigue_penalty_per_day),
        "max_penalty": float(settings.impression_fatigue_max_penalty),
    }
    read_rows: list[dict[str, Any]] = []
    llm_events: list[dict[str, Any]] = []
    llm_cfg: dict[str, Any] = {}
    llm_active = False
    llm_needs_network = False
    cached_llm_result: tuple[list[dict[str, Any]], dict[str, Any]] | None = None
    seed_rerank_state: dict[str, Any] | None = None
    profile_key = (
        llm_reranker.current_llm_profile_key()
        if conn_matches_active
        else f"{llm_profile_id or 'external'}::{llm_database_path}"
    )
    top_k = max(0, int(settings.llm_rerank_top_k))
    discovery_metadata = empty_discovery_slate_diagnostics("not_discovery_request")
    learning_metadata: dict[str, Any] = {
        "mode": "confidence_gated_live",
        "scope": "installation",
        "applied": False,
        "observed_books": 0,
        "qualified_features": 0,
        "semantic_evidence_books": 0,
        "semantic_adjusted_candidates": 0,
        "adjusted_candidates": 0,
        "max_score_adjustment": 0.0,
    }
    can_personalize = (
        status in (None, "", "all", "recommended")
        and not has_similarity_anchor
        and not has_active_semantic_search
    )
    fallback_triggered = False
    candidate_match_keys: dict[
        int, tuple[set[tuple[str, ...]], set[tuple[str, ...]]]
    ] = {}
    if can_personalize:
        planned_run_id = str(uuid.uuid4())
        run_session_id = effective_session_id
        exploration_scope = f"{profile_id}:{effective_session_id}"
        exploration_seed = (
            ""
            if surface == "digest_review"
            else _resolve_exploration_seed(
                connection,
                planned_run_id=planned_run_id,
                offset=offset,
                ranking_at=ranking_at,
                profile_id=authenticated_profile_id,
                session_id=effective_session_id,
                seed_run_id=seed_run_id,
                track_impressions=effective_track,
            )
        )
        seed_fatigue_anchor: tuple[datetime, str] | None = None
        if surface != "digest_review" and seed_run_id and int(offset) > 0:
            seed_fatigue_anchor = _resolve_seed_fatigue_anchor(
                connection,
                offset=offset,
                profile_id=authenticated_profile_id,
                session_id=effective_session_id,
                seed_run_id=seed_run_id,
            )
        if effective_track and seed_run_id and int(offset) > 0:
            seed_rerank_state = _resolve_seed_rerank_state(
                connection,
                offset=offset,
                profile_id=authenticated_profile_id,
                session_id=effective_session_id,
                seed_run_id=seed_run_id,
                llm_profile_id=llm_profile_id,
                llm_database_path=llm_database_path,
            )
        try:
            # Score the full eligible recommendation pool before pagination so
            # a learned preference can promote a strong match from below the
            # unpersonalized page boundary.
            ranked = recommendation_list(
                connection,
                status=status,
                limit=None,
                offset=0,
                source_id=source_id,
                identity_context=identity_context,
                decision_index=decision_index,
                include_imported=include_imported,
                candidate_ids=candidate_ids,
                retain_digest_duplicates=surface == "digest_review",
                format_urls=False,
                hydrate_series=False,
                candidate_match_keys=candidate_match_keys,
            )
            interaction_events = load_interaction_events(connection)
            # The event primary key orders actions; cached vectors are keyed by
            # candidate id. Normalize only the cache inputs so learner event
            # ordering and latest-event semantics keep their original ids.
            cache_events = [
                {**event, "id": event["candidate_id"]}
                for event in interaction_events
            ]
            unattached_ranked = [
                item
                for item in ranked
                if "first_publication_year" not in item
                or "publication_work_id" not in item
            ]
            attach_targets = [*unattached_ranked, *cache_events]
            if attach_targets:
                if connection is not None:
                    attach_publication_years(connection, [], attach_targets)
                else:
                    with connect() as pub_con:
                        attach_publication_years(pub_con, [], attach_targets)
            if cache_events:
                for event, cache_event in zip(interaction_events, cache_events):
                    event["first_publication_year"] = cache_event.get(
                        "first_publication_year"
                    )
                    event["publication_work_id"] = cache_event.get(
                        "publication_work_id"
                    )
            if not is_filtered:
                base_pool = [dict(item) for item in ranked]
            cached_vectors = load_cached_candidate_vectors(
                [*ranked, *cache_events], connection
            )
            document_hashes = getattr(cached_vectors, "document_hashes", None)
            embedding_backend = getattr(cached_vectors, "embedding_backend", None)
            embedding_model = getattr(cached_vectors, "embedding_model", None)
            embedding_rows = getattr(cached_vectors, "embedding_rows", None)
            queried_embedding_ids = getattr(cached_vectors, "queried_ids", None)
            interaction_vectors = {
                int(event["candidate_id"]): cached_vectors[int(event["candidate_id"])]
                for event in interaction_events
                if int(event["candidate_id"]) in cached_vectors
            }
            ranked, diagnostics = personalize_recommendations(
                ranked,
                interaction_events,
                now=ranking_at,
                interaction_vectors=interaction_vectors,
                candidate_vectors=cached_vectors,
            )
            if settings.impression_fatigue_enabled:
                if seed_fatigue_anchor is not None:
                    fatigue_anchor_at, fatigue_exclude_run_id = seed_fatigue_anchor
                    visible_day_counts = load_unacted_visible_impression_counts(
                        connection,
                        window_days=settings.impression_fatigue_window_days,
                        now=fatigue_anchor_at,
                        visible_before=fatigue_anchor_at,
                        exclude_run_id=fatigue_exclude_run_id,
                    )
                else:
                    visible_day_counts = load_unacted_visible_impression_counts(
                        connection,
                        window_days=settings.impression_fatigue_window_days,
                        now=ranking_at,
                    )
                ranked, fatigue_diagnostics = apply_impression_fatigue(
                    ranked,
                    visible_day_counts,
                    grace_days=settings.impression_fatigue_grace_days,
                    penalty_per_day=settings.impression_fatigue_penalty_per_day,
                    max_penalty=settings.impression_fatigue_max_penalty,
                )
                diagnostics["impression_fatigue"] = fatigue_diagnostics
            if not is_filtered:
                personalized_pool = _project_stage_pool(ranked)
            learning_metadata.update(diagnostics)
            recommended_candidates = [
                item for item in ranked if item.get("status") == "recommended"
            ]
            if effective_track and recommended_candidates:
                try:
                    llm_cfg = {
                        **effective_llm_rerank_settings(connection, private),
                        "top_k": settings.llm_rerank_top_k,
                        "max_delta": settings.llm_rerank_max_delta,
                    }
                    llm_adapter = llm_reranker.get_llm_reranker_adapter(
                        llm_reranker.effective_llm_rerank_mode(llm_cfg.get("mode", ""))
                    )
                    llm_ready = (
                        llm_cfg["enabled"]
                        and llm_cfg.get("mode_valid", True)
                        and bool(str(llm_cfg["api_url"]).strip())
                        and bool(str(llm_cfg["model"]).strip())
                        and (
                            bool(str(llm_cfg["api_key"]).strip())
                            or not llm_adapter.requires_api_key
                        )
                    )
                    if seed_rerank_state is not None:
                        if not seed_rerank_state["applied"]:
                            if llm_ready or seed_rerank_state.get("reason") not in {
                                "",
                                "disabled",
                            }:
                                learning_metadata["llm_rerank"] = {
                                    "applied": False,
                                    "reason": "pinned_seed_unreranked",
                                }
                        elif len(recommended_candidates) < 2:
                            learning_metadata["llm_rerank"] = {
                                "applied": False,
                                "reason": "insufficient_candidates",
                            }
                        else:
                            cached_llm_result = _replay_owned_seed_rerank(
                                connection,
                                recommended_candidates,
                                seed_rerank_state,
                                caller_profile_id=authenticated_profile_id,
                                caller_session_id=effective_session_id,
                                llm_profile_id=llm_profile_id,
                                llm_database_path=llm_database_path,
                            )
                            if (
                                cached_llm_result is None
                                and llm_ready
                                and rerank_with_llm_sync is _default_rerank_with_llm_sync
                            ):
                                read_rows, llm_events = _load_llm_rerank_inputs(
                                    connection,
                                    interaction_events,
                                    projected_reads=projected_reads,
                                )
                                cached_llm_result = llm_reranker.try_cached_rerank(
                                    read_rows,
                                    recommended_candidates,
                                    interaction_events=llm_events,
                                    profile_id=llm_profile_id,
                                    database_path=llm_database_path,
                                    api_url=llm_cfg["api_url"],
                                    api_key=llm_cfg["api_key"],
                                    model=llm_cfg["model"],
                                    top_k=seed_rerank_state.get("top_k") or top_k,
                                    max_delta=(
                                        seed_rerank_state["max_delta"]
                                        if seed_rerank_state.get("max_delta") is not None
                                        else settings.llm_rerank_max_delta
                                    ),
                                    mode=llm_cfg.get("mode", ""),
                                )
                            llm_needs_network = False
                            llm_active = cached_llm_result is not None
                            if not llm_active:
                                learning_metadata["llm_rerank"] = {
                                    "applied": False,
                                    "reason": "seed_rerank_unavailable",
                                }
                    elif llm_ready:
                        skip_zero_head = (
                            top_k <= 0
                            or (
                                recommended_limit is not None
                                and int(recommended_limit) <= 0
                            )
                            or (limit is not None and int(limit) <= 0)
                        )
                        if skip_zero_head:
                            learning_metadata["llm_rerank"] = {
                                "applied": False,
                                "reason": "skipped_zero_head",
                            }
                        elif len(recommended_candidates) < 2:
                            learning_metadata["llm_rerank"] = {
                                "applied": False,
                                "reason": "insufficient_candidates",
                            }
                        else:
                            cache_only = int(offset) >= top_k
                            circuit = (
                                None
                                if cache_only or rerank_with_llm_sync is not _default_rerank_with_llm_sync
                                else llm_reranker.get_circuit_breaker_state(
                                    profile_key,
                                    api_url=llm_cfg["api_url"],
                                    api_key=llm_cfg["api_key"],
                                    model=llm_cfg["model"],
                                    top_k=top_k,
                                    max_delta=settings.llm_rerank_max_delta,
                                    mode=llm_cfg.get("mode", ""),
                                )
                            )
                            if circuit is not None:
                                learning_metadata["llm_rerank"] = {
                                    "applied": False,
                                    "reason": "circuit_open",
                                    "cooldown_until": circuit.get("cooldown_until", ""),
                                }
                            else:
                                read_rows, llm_events = _load_llm_rerank_inputs(
                                    connection,
                                    interaction_events,
                                    projected_reads=projected_reads,
                                )
                                if rerank_with_llm_sync is _default_rerank_with_llm_sync:
                                    cached_llm_result = llm_reranker.try_cached_rerank(
                                        read_rows,
                                        recommended_candidates,
                                        interaction_events=llm_events,
                                        profile_id=llm_profile_id,
                                        database_path=llm_database_path,
                                        api_url=llm_cfg["api_url"],
                                        api_key=llm_cfg["api_key"],
                                        model=llm_cfg["model"],
                                        top_k=top_k,
                                        max_delta=settings.llm_rerank_max_delta,
                                        mode=llm_cfg.get("mode", ""),
                                    )
                                llm_needs_network = not cache_only and cached_llm_result is None
                                llm_active = llm_needs_network or cached_llm_result is not None
                                if not llm_active:
                                    learning_metadata["llm_rerank"] = {
                                        "applied": False,
                                        "reason": "skipped_offset",
                                    }
                except Exception as exc:
                    LOGGER.warning(
                        "Failed to load LLM rerank inputs; serving personalized base slate: %s",
                        safe_error_message(exc),
                    )
                    llm_active = False
                    llm_needs_network = False
        except Exception:
            # Personalization must never take the recommendation service down.
            # On malformed legacy evidence, return the existing champion order.
            LOGGER.exception(
                "Interaction personalization failed; serving the base ranking"
            )
            fallback_triggered = True
            base_pool = personalized_pool = None
            ranked = None
            document_hashes = None
            embedding_backend = None
            embedding_model = None
            embedding_rows = None
            queried_embedding_ids = None
            visible_day_counts = {}
            llm_cfg = {}
            llm_active = False
            fallback_pool = recommendation_list(
                connection,
                status=status,
                limit=None,
                offset=0,
                source_id=source_id,
                identity_context=identity_context,
                decision_index=decision_index,
                include_imported=include_imported,
                candidate_ids=candidate_ids,
                retain_digest_duplicates=surface == "digest_review",
                format_urls=False,
                hydrate_series=False,
                candidate_match_keys=candidate_match_keys,
            )
    else:
        fetch_limit = None if limit is None else max(0, int(limit)) + 1
        batch = recommendation_list(
            connection,
            status=status,
            limit=fetch_limit,
            offset=offset,
            search=search,
            search_mode=search_mode,
            semantic_query_vector=semantic_query_vector,
            semantic_target_fence=semantic_target_fence,
            genre=genre,
            exclude_genres=clean_exclude_genres,
            source_id=source_id,
            length=clean_length,
            series_mode=clean_series_mode,
            author_familiarity=clean_author_familiarity,
            similar_to_read=similar_to_read,
            similar_to_candidate=similar_to_candidate,
            similar_to_list=similar_to_list,
            published_after=clean_published_after,
            published_before=clean_published_before,
            release_status=clean_release_status,
            owned_only=clean_owned_only,
            book_format=clean_book_format,
            narrator=clean_narrator,
            translator=clean_translator,
            translated_only=clean_translated_only,
            original_language=clean_original_language,
            country=clean_country,
            on_loan_only=clean_on_loan_only,
            on_hold_only=clean_on_hold_only,
            award=clean_award,
            honor_level=clean_honor_level,
            sort=clean_sort,
            recommended_limit=recommended_limit,
            identity_context=identity_context,
            decision_index=decision_index,
            include_imported=include_imported,
            candidate_ids=candidate_ids,
            retain_digest_duplicates=surface == "digest_review",
            format_urls=False,
            hydrate_series=False,
            page_summary=page_summary,
        )
        batch_started_series = _resolve_started_series(
            identity_context=identity_context,
            connection=connection,
            exclude_muted=_status_applies_muted_series(status),
        )
        if limit is None:
            _hydrate_recommendation_series_labels(
                batch,
                connection=connection,
                started_series=batch_started_series,
            )
            recommendations = _format_recommendation_urls(batch)
            has_more = False
        else:
            cap = max(0, int(limit))
            sliced_batch = batch[:cap]
            _hydrate_recommendation_series_labels(
                sliced_batch,
                connection=connection,
                started_series=batch_started_series,
            )
            recommendations = _format_recommendation_urls(sliced_batch)
            has_more = len(batch) > cap
        if page_summary is not None:
            page_summary["has_more"] = has_more

    return {
        "status": status,
        "limit": limit,
        "offset": offset,
        "search": search,
        "genre": genre,
        "exclude_genres": clean_exclude_genres,
        "source_id": source_id,
        "published_after": clean_published_after,
        "published_before": clean_published_before,
        "release_status": clean_release_status,
        "sort": clean_sort,
        "length": clean_length,
        "series_mode": clean_series_mode,
        "author_familiarity": clean_author_familiarity,
        "owned_only": clean_owned_only,
        "book_format": clean_book_format,
        "narrator": clean_narrator,
        "translator": clean_translator,
        "translated_only": clean_translated_only,
        "original_language": clean_original_language,
        "country": clean_country,
        "on_loan_only": clean_on_loan_only,
        "on_hold_only": clean_on_hold_only,
        "award": clean_award,
        "honor_level": clean_honor_level,
        "is_filtered": is_filtered,
        "pool_summary": pool_summary,
        "page_summary": page_summary,
        "recommended_limit": recommended_limit,
        "identity_context": identity_context,
        "decision_index": decision_index,
        "include_imported": include_imported,
        "track_impressions": effective_track,
        "planned_run_id": planned_run_id,
        "exploration_seed": exploration_seed,
        "run_session_id": run_session_id,
        "exploration_scope": exploration_scope,
        "candidate_ids": candidate_ids,
        "surface": surface,
        "ranking_at": ranking_at,
        "can_personalize": can_personalize,
        "fallback_triggered": fallback_triggered,
        "fallback_pool": fallback_pool,
        "has_more": has_more,
        "base_pool": base_pool,
        "personalized_pool": personalized_pool,
        "ranked": ranked,
        "recommendations": recommendations,
        "candidate_match_keys": candidate_match_keys,
        "interaction_events": interaction_events,
        "cached_vectors": cached_vectors,
        "document_hashes": document_hashes,
        "embedding_backend": embedding_backend,
        "embedding_model": embedding_model,
        "embedding_rows": embedding_rows,
        "queried_embedding_ids": queried_embedding_ids,
        "visible_day_counts": visible_day_counts,
        "fatigue_settings": fatigue_settings,
        "learning_metadata": learning_metadata,
        "discovery_metadata": discovery_metadata,
        "llm_active": llm_active,
        "llm_needs_network": llm_needs_network,
        "cached_llm_result": cached_llm_result,
        "seed_rerank_state": seed_rerank_state,
        "llm_cfg": llm_cfg,
        "read_rows": read_rows,
        "llm_events": llm_events,
        "profile_id": profile_id,
        "llm_profile_id": llm_profile_id,
        "llm_database_path": llm_database_path,
        "authenticated_profile_id": authenticated_profile_id,
        "profile_key": profile_key,
        "top_k": top_k,
        "private": private,
    }


def _complete_tracked_recommendations(
    prepared: dict[str, Any],
    *,
    connection=None,
    track: bool = True,
    track_impressions: bool = True,
    _return_has_more: bool = False,
):
    page_summary = prepared.get("page_summary")

    def _result(items: list[dict[str, Any]], active_run_id: str, more: bool):
        if page_summary is not None:
            page_summary["has_more"] = bool(more)
        if _return_has_more:
            return items, active_run_id, bool(more)
        return items, active_run_id

    status = prepared["status"]
    limit = prepared["limit"]
    offset = prepared["offset"]
    search = prepared["search"]
    genre = prepared["genre"]
    exclude_genres = prepared.get("exclude_genres") or ()
    source_id = prepared.get("source_id")
    published_after = prepared.get("published_after")
    published_before = prepared.get("published_before")
    release_status = prepared.get("release_status")
    sort = str(prepared.get("sort") or "score")
    length = prepared.get("length")
    series_mode = prepared.get("series_mode")
    author_familiarity = prepared.get("author_familiarity")
    owned_only = bool(prepared.get("owned_only"))
    book_format = prepared.get("book_format")
    narrator = prepared.get("narrator")
    translator = prepared.get("translator")
    translated_only = bool(prepared.get("translated_only"))
    original_language = prepared.get("original_language")
    country = prepared.get("country")
    on_loan_only = bool(prepared.get("on_loan_only"))
    on_hold_only = bool(prepared.get("on_hold_only"))
    award = prepared.get("award")
    honor_level = prepared.get("honor_level")
    is_filtered = prepared["is_filtered"]
    identity_context = prepared.get("identity_context")
    pool_summary = prepared["pool_summary"]
    recommended_limit = prepared["recommended_limit"]
    effective_track = bool(
        track and track_impressions and prepared.get("track_impressions", True)
    )
    planned_run_id = prepared["planned_run_id"]
    exploration_seed = prepared["exploration_seed"]
    run_session_id = prepared["run_session_id"]
    exploration_scope = prepared["exploration_scope"]
    candidate_ids = prepared.get("candidate_ids")
    surface = prepared.get("surface")
    ranking_at = prepared["ranking_at"]
    can_personalize = prepared["can_personalize"]
    base_pool = prepared["base_pool"]
    personalized_pool = prepared["personalized_pool"]
    ranked = prepared["ranked"]
    recommendations = prepared["recommendations"]
    interaction_events = prepared["interaction_events"]
    cached_vectors = prepared["cached_vectors"]
    visible_day_counts = prepared["visible_day_counts"]
    fatigue_settings = prepared["fatigue_settings"]
    learning_metadata = prepared["learning_metadata"]
    discovery_metadata = prepared["discovery_metadata"]
    llm_cfg = prepared["llm_cfg"]
    llm_rerank_output: dict[str, Any] | None = None
    performance_logger = logging.getLogger("uvicorn.error.bookward.performance")
    final_pool = None

    if not can_personalize:
        # Non-ranking requests (shortlist, history, decisions) never create a
        # recommendation run or explore the tail.
        return _result(recommendations, "", prepared["has_more"])

    started_series = _resolve_started_series(
        identity_context=identity_context,
        connection=connection,
        exclude_muted=_status_applies_muted_series(status),
    )
    read_author_keys = _resolve_read_author_keys(
        identity_context=identity_context,
        connection=connection,
    )
    followed_keys = (
        followed_author_keys(connection=connection)
        if author_familiarity == "followed_authors"
        else None
    )

    delivery_order = (
        {int(cid): idx for idx, cid in enumerate(candidate_ids)}
        if surface == "digest_review" and candidate_ids
        else None
    )

    def _assemble_fallback_slate(
        raw_pool: list[dict[str, Any]], *, fb_connection=connection
    ):
        fallback_recommended = [
            item for item in raw_pool if item.get("status") == "recommended"
        ]
        fallback_other = [
            item for item in raw_pool if item.get("status") != "recommended"
        ]
        if pool_summary is not None:
            pool_summary["recommended_total"] = len(fallback_recommended)
            pool_summary["recommendation_genres"] = _distinct_genres(fallback_recommended)
        if is_filtered:
            if source_id is not None:
                fallback_recommended = [
                    item
                    for item in fallback_recommended
                    if _matches_recommendation_filter(item, source_id=source_id)
                ]
            if genre and genre.strip():
                fallback_recommended = [
                    item
                    for item in fallback_recommended
                    if _matches_recommendation_filter(item, genre=genre)
                ]
                fallback_other = [
                    item
                    for item in fallback_other
                    if _matches_recommendation_filter(item, genre=genre)
                ]
            if exclude_genres:
                fallback_recommended = [
                    item
                    for item in fallback_recommended
                    if _matches_recommendation_filter(item, exclude_genres=exclude_genres)
                ]
                fallback_other = [
                    item
                    for item in fallback_other
                    if _matches_recommendation_filter(item, exclude_genres=exclude_genres)
                ]
            if (
                published_after is not None
                or published_before is not None
                or release_status is not None
                or length
                or owned_only
                or book_format is not None
                or narrator is not None
                or translator is not None
                or translated_only
                or original_language is not None
                or country is not None
                or on_loan_only
                or on_hold_only
                or award is not None
                or honor_level is not None
            ):
                fallback_recommended = [
                    item
                    for item in fallback_recommended
                    if _matches_recommendation_filter(
                        item,
                        published_after=published_after,
                        published_before=published_before,
                        release_status=release_status,
                        length=length,
                        owned_only=owned_only,
                        book_format=book_format,
                        narrator=narrator,
                        translator=translator,
                        translated_only=translated_only,
                        original_language=original_language,
                        country=country,
                        on_loan_only=on_loan_only,
                        on_hold_only=on_hold_only,
                        award=award,
                        honor_level=honor_level,
                    )
                ]
                fallback_other = [
                    item
                    for item in fallback_other
                    if _matches_recommendation_filter(
                        item,
                        published_after=published_after,
                        published_before=published_before,
                        release_status=release_status,
                        length=length,
                        owned_only=owned_only,
                        book_format=book_format,
                        narrator=narrator,
                        translator=translator,
                        translated_only=translated_only,
                        original_language=original_language,
                        country=country,
                        on_loan_only=on_loan_only,
                        on_hold_only=on_hold_only,
                        award=award,
                        honor_level=honor_level,
                    )
                ]
            if series_mode or (search and search.strip()):
                _hydrate_recommendation_series_labels(
                    [*fallback_recommended, *fallback_other],
                    connection=fb_connection,
                    started_series=started_series,
                )
            if series_mode:
                fallback_recommended = [
                    item
                    for item in fallback_recommended
                    if _matches_recommendation_filter(
                        item, series_mode=series_mode, started_series=started_series
                    )
                ]
                fallback_other = [
                    item
                    for item in fallback_other
                    if _matches_recommendation_filter(
                        item, series_mode=series_mode, started_series=started_series
                    )
                ]
            if author_familiarity:
                fallback_recommended = [
                    item
                    for item in fallback_recommended
                    if _matches_recommendation_filter(
                        item,
                        author_familiarity=author_familiarity,
                        read_author_keys=read_author_keys,
                        followed_author_keys=followed_keys,
                    )
                ]
                fallback_other = [
                    item
                    for item in fallback_other
                    if _matches_recommendation_filter(
                        item,
                        author_familiarity=author_familiarity,
                        read_author_keys=read_author_keys,
                        followed_author_keys=followed_keys,
                    )
                ]
            if search and search.strip():
                fallback_recommended = [
                    item
                    for item in fallback_recommended
                    if _matches_recommendation_filter(item, search=search)
                ]
                fallback_other = [
                    item
                    for item in fallback_other
                    if _matches_recommendation_filter(item, search=search)
                ]
        if sort == "release_asc":
            fallback_recommended.sort(key=release_date_sort_key)
            fallback_other.sort(key=release_date_sort_key)
        elif (
            settings.exploration_enabled
            and fallback_recommended
            and surface != "digest_review"
        ):
            fallback_recommended = epsilon_tail_explore(
                fallback_recommended,
                epsilon=settings.exploration_epsilon,
                stable_top_k=settings.exploration_stable_top_k,
                rng=exploration_rng(exploration_scope, exploration_seed),
            )
        (
            fb_recommendations,
            fb_discovery_slice,
            fb_has_more,
            fb_exposure_offset,
            fb_run_limit,
        ) = _slice_discovery_pool(
            recommended=fallback_recommended,
            non_recommended=fallback_other,
            status=status,
            limit=limit,
            offset=offset,
            recommended_limit=recommended_limit,
            sort=sort,
        )
        _hydrate_recommendation_series_labels(
            fb_recommendations,
            connection=fb_connection,
            started_series=started_series,
        )
        if delivery_order is not None:
            fb_recommendations.sort(
                key=lambda item: delivery_order.get(
                    int(item["id"]), len(delivery_order)
                )
            )
            fb_discovery_slice.sort(
                key=lambda item: delivery_order.get(
                    int(item["id"]), len(delivery_order)
                )
            )
        _format_recommendation_urls(fb_recommendations)
        fb_learning_metadata = {
            "mode": "base_ranker_fallback",
            "scope": "installation",
            "applied": False,
            "observed_books": 0,
            "qualified_features": 0,
            "semantic_evidence_books": 0,
            "semantic_adjusted_candidates": 0,
            "adjusted_candidates": 0,
            "max_score_adjustment": 0.0,
        }
        fb_discovery_metadata = empty_discovery_slate_diagnostics(
            "base_ranker_fallback"
        )
        return (
            fb_recommendations,
            fb_discovery_slice,
            fb_has_more,
            fb_exposure_offset,
            fb_run_limit,
            fb_learning_metadata,
            fb_discovery_metadata,
        )

    if not prepared["fallback_triggered"] and ranked is not None:
        try:
            recommended = [
                item for item in ranked if item.get("status") == "recommended"
            ]
            non_recommended = [
                item for item in ranked if item.get("status") != "recommended"
            ]
            if recommended:
                if prepared["llm_active"]:
                    rerank_started = time.perf_counter()
                    if prepared["cached_llm_result"] is not None:
                        recommended, llm_diag = prepared["cached_llm_result"]
                    else:
                        llm_cfg = prepared["llm_cfg"]
                        profile_key = prepared["profile_key"]
                        llm_mode = llm_cfg.get("mode", "")
                        unreranked_recommended = [dict(item) for item in recommended]
                        rerank_fn = (
                            rerank_with_llm_sync
                            if rerank_with_llm_sync is not _default_rerank_with_llm_sync
                            else llm_reranker.rerank_with_llm_sync
                        )

                        def _on_background_llm_result(
                            bg_diag: Mapping[str, Any], bg_error: str
                        ) -> None:
                            try:
                                _record_llm_rerank_outcome(
                                    bg_diag,
                                    profile_key=profile_key,
                                    llm_cfg=llm_cfg,
                                    top_k=prepared["top_k"],
                                    llm_mode=llm_mode,
                                    error_override=bg_error or None,
                                    private=None,
                                )
                            except (RestoreEpochError, ProfileDeletedError):
                                return

                        direct_exception: Exception | None = None
                        try:
                            rerank_kwargs: dict[str, Any] = {
                                "interaction_events": prepared["llm_events"],
                                "profile_id": prepared["llm_profile_id"],
                                "api_url": llm_cfg["api_url"],
                                "api_key": llm_cfg["api_key"],
                                "model": llm_cfg["model"],
                                "background_on_miss": True,
                            }
                            if rerank_fn is llm_reranker._DEFAULT_RERANK_SYNC_FN:
                                rerank_kwargs["database_path"] = prepared[
                                    "llm_database_path"
                                ]
                                rerank_kwargs["mode"] = llm_mode
                                rerank_kwargs["on_background_result"] = (
                                    _on_background_llm_result
                                )
                            recommended, llm_diag = rerank_fn(
                                prepared["read_rows"],
                                recommended,
                                **rerank_kwargs,
                            )
                        except Exception as exc:
                            direct_exception = exc
                            LOGGER.warning(
                                "LLM reranker failed; preserving personalized slate: %s",
                                llm_reranker.sanitize_llm_error(
                                    exc, api_key=llm_cfg["api_key"]
                                ),
                            )
                            recommended = unreranked_recommended
                            llm_diag = {"applied": False, "reason": "fallback"}

                        _record_llm_rerank_outcome(
                            llm_diag,
                            profile_key=profile_key,
                            llm_cfg=llm_cfg,
                            top_k=prepared["top_k"],
                            llm_mode=llm_mode,
                            error_override=direct_exception,
                            private=prepared.get("private"),
                        )
                    llm_rerank_output = llm_diag
                    cached = llm_diag.get("cached")
                    performance_logger.info(
                        "bookward_llm_rerank elapsed_ms=%.1f cache=%s",
                        (time.perf_counter() - rerank_started) * 1000,
                        "hit" if cached is True else "miss" if cached is False else "unavailable",
                    )
                    learning_metadata["llm_rerank"] = {
                        key: value
                        for key, value in llm_diag.items()
                        if key
                        not in {
                            "adjustments",
                            "rankings",
                            "cache_key",
                            "restore_epoch",
                        }
                    }
            if pool_summary is not None:
                pool_summary["recommended_total"] = len(recommended)
                pool_summary["recommendation_genres"] = _distinct_genres(recommended)
            non_recommended = [
                item for item in ranked if item.get("status") != "recommended"
            ]
            if is_filtered:
                if source_id is not None:
                    recommended = [
                        item
                        for item in recommended
                        if _matches_recommendation_filter(item, source_id=source_id)
                    ]
                if genre and genre.strip():
                    recommended = [
                        item
                        for item in recommended
                        if _matches_recommendation_filter(item, genre=genre)
                    ]
                    non_recommended = [
                        item
                        for item in non_recommended
                        if _matches_recommendation_filter(item, genre=genre)
                    ]
                if exclude_genres:
                    recommended = [
                        item
                        for item in recommended
                        if _matches_recommendation_filter(
                            item, exclude_genres=exclude_genres
                        )
                    ]
                    non_recommended = [
                        item
                        for item in non_recommended
                        if _matches_recommendation_filter(
                            item, exclude_genres=exclude_genres
                        )
                    ]
                if (
                    published_after is not None
                    or published_before is not None
                    or release_status is not None
                    or length
                    or owned_only
                    or book_format is not None
                    or narrator is not None
                    or translator is not None
                    or translated_only
                    or original_language is not None
                    or country is not None
                    or on_loan_only
                    or on_hold_only
                    or award is not None
                    or honor_level is not None
                ):
                    recommended = [
                        item
                        for item in recommended
                        if _matches_recommendation_filter(
                            item,
                            published_after=published_after,
                            published_before=published_before,
                            release_status=release_status,
                            length=length,
                            owned_only=owned_only,
                            book_format=book_format,
                            narrator=narrator,
                            translator=translator,
                            translated_only=translated_only,
                            original_language=original_language,
                            country=country,
                            on_loan_only=on_loan_only,
                            on_hold_only=on_hold_only,
                            award=award,
                            honor_level=honor_level,
                        )
                    ]
                    non_recommended = [
                        item
                        for item in non_recommended
                        if _matches_recommendation_filter(
                            item,
                            published_after=published_after,
                            published_before=published_before,
                            release_status=release_status,
                            length=length,
                            owned_only=owned_only,
                            book_format=book_format,
                            narrator=narrator,
                            translator=translator,
                            translated_only=translated_only,
                            original_language=original_language,
                            country=country,
                            on_loan_only=on_loan_only,
                            on_hold_only=on_hold_only,
                            award=award,
                            honor_level=honor_level,
                        )
                    ]
                if series_mode or (search and search.strip()):
                    _hydrate_recommendation_series_labels(
                        [*recommended, *non_recommended],
                        connection=connection,
                        started_series=started_series,
                    )
                if series_mode:
                    recommended = [
                        item
                        for item in recommended
                        if _matches_recommendation_filter(
                            item, series_mode=series_mode, started_series=started_series
                        )
                    ]
                    non_recommended = [
                        item
                        for item in non_recommended
                        if _matches_recommendation_filter(
                            item, series_mode=series_mode, started_series=started_series
                        )
                    ]
                if author_familiarity:
                    recommended = [
                        item
                        for item in recommended
                        if _matches_recommendation_filter(
                            item,
                            author_familiarity=author_familiarity,
                            read_author_keys=read_author_keys,
                            followed_author_keys=followed_keys,
                        )
                    ]
                    non_recommended = [
                        item
                        for item in non_recommended
                        if _matches_recommendation_filter(
                            item,
                            author_familiarity=author_familiarity,
                            read_author_keys=read_author_keys,
                            followed_author_keys=followed_keys,
                        )
                    ]
                if search and search.strip():
                    recommended = [
                        item
                        for item in recommended
                        if _matches_recommendation_filter(item, search=search)
                    ]
                    non_recommended = [
                        item
                        for item in non_recommended
                        if _matches_recommendation_filter(item, search=search)
                    ]
            if surface == "digest_review":
                discovery_metadata = empty_discovery_slate_diagnostics(
                    "digest_review" if recommended else "no_recommended_candidates"
                )
            elif sort == "release_asc":
                recommended.sort(key=release_date_sort_key)
                non_recommended.sort(key=release_date_sort_key)
                discovery_metadata = empty_discovery_slate_diagnostics(
                    "explicit_sort" if recommended else "no_recommended_candidates"
                )
            elif recommended:
                if recommended_limit is not None and status is None and offset == 0:
                    active_slate_size: int | None = min(
                        len(recommended), max(0, int(recommended_limit))
                    )
                elif limit is None:
                    active_slate_size = None
                else:
                    start = max(0, int(offset))
                    page_limit = max(0, int(limit))
                    if page_limit == 0 or start >= len(recommended):
                        active_slate_size = 0
                    else:
                        active_slate_size = min(len(recommended), start + page_limit)
                if active_slate_size is None:
                    hydrate_window = recommended
                elif active_slate_size == 0:
                    hydrate_window = []
                else:
                    hydrate_window = recommended[
                        : min(
                            len(recommended),
                            active_slate_size + DISCOVERY_SLATE_MAX_DISPLACEMENT,
                        )
                    ]
                if hydrate_window:
                    _hydrate_recommendation_series_labels(
                        hydrate_window,
                        connection=connection,
                        started_series=started_series,
                    )
                    if base_pool is not None:
                        series_fields = (
                            "series_label",
                            "series_name",
                            "series_volume",
                            "is_standalone",
                            "series_continuation",
                            "series_context",
                        )
                        series_by_id = {
                            int(item["id"]): {
                                field: item.get(field) for field in series_fields
                            }
                            for item in hydrate_window
                            if item.get("id") is not None
                        }
                        for base_item in base_pool:
                            cid = base_item.get("id")
                            if cid is not None and int(cid) in series_by_id:
                                base_item.update(series_by_id[int(cid)])
                diversified, discovery_metadata = diversify_discovery_slate(
                    recommended,
                    cached_vectors,
                    slate_size=active_slate_size,
                    search=search,
                )
                # Sample the discovery pool before pagination so shortlist/imported
                # candidates never inflate tail_size and paginated discovery slices
                # retain true pool marginal propensities.
                if settings.exploration_enabled:
                    diversified = epsilon_tail_explore(
                        diversified,
                        epsilon=settings.exploration_epsilon,
                        stable_top_k=settings.exploration_stable_top_k,
                        rng=exploration_rng(exploration_scope, exploration_seed),
                    )
                recommended = diversified
            else:
                discovery_metadata = empty_discovery_slate_diagnostics(
                    "no_recommended_candidates"
                )
            if not is_filtered:
                ranked_pool = (
                    recommended
                    if status == "recommended"
                    else recommended + non_recommended
                )
                final_pool = _project_stage_pool(ranked_pool)
            (
                recommendations,
                discovery_slice,
                has_more,
                exposure_offset,
                run_limit,
            ) = _slice_discovery_pool(
                recommended=recommended,
                non_recommended=non_recommended,
                status=status,
                limit=limit,
                offset=offset,
                recommended_limit=recommended_limit,
                sort=sort,
            )
            _hydrate_recommendation_series_labels(
                recommendations,
                connection=connection,
                started_series=started_series,
            )
            if delivery_order is not None:
                recommendations.sort(
                    key=lambda item: delivery_order.get(
                        int(item["id"]), len(delivery_order)
                    )
                )
                discovery_slice.sort(
                    key=lambda item: delivery_order.get(
                        int(item["id"]), len(delivery_order)
                    )
                )
            _format_recommendation_urls(recommendations)
        except Exception:
            LOGGER.exception(
                "Post-personalization slate assembly failed; serving base ranking"
            )
            base_pool = personalized_pool = final_pool = None
            llm_rerank_output = None
            if connection is not None:
                post_fallback_pool = recommendation_list(
                    connection,
                    status=status,
                    limit=None,
                    offset=0,
                    identity_context=prepared["identity_context"],
                    decision_index=prepared.get("decision_index"),
                    include_imported=prepared["include_imported"],
                    candidate_ids=candidate_ids,
                    retain_digest_duplicates=surface == "digest_review",
                    format_urls=False,
                    hydrate_series=False,
                )
                (
                    recommendations,
                    discovery_slice,
                    has_more,
                    exposure_offset,
                    run_limit,
                    learning_metadata,
                    discovery_metadata,
                ) = _assemble_fallback_slate(
                    post_fallback_pool, fb_connection=connection
                )
            else:
                with connect() as fallback_con:
                    post_fallback_pool = recommendation_list(
                        fallback_con,
                        status=status,
                        limit=None,
                        offset=0,
                        identity_context=prepared["identity_context"],
                        decision_index=prepared.get("decision_index"),
                        include_imported=prepared["include_imported"],
                        candidate_ids=candidate_ids,
                        retain_digest_duplicates=surface == "digest_review",
                        format_urls=False,
                        hydrate_series=False,
                    )
                    (
                        recommendations,
                        discovery_slice,
                        has_more,
                        exposure_offset,
                        run_limit,
                        learning_metadata,
                        discovery_metadata,
                    ) = _assemble_fallback_slate(
                        post_fallback_pool, fb_connection=fallback_con
                    )
    else:
        (
            recommendations,
            discovery_slice,
            has_more,
            exposure_offset,
            run_limit,
            learning_metadata,
            discovery_metadata,
        ) = _assemble_fallback_slate(prepared["fallback_pool"] or [])

    if not discovery_slice or not effective_track:
        return _result(recommendations, "", has_more)

    if is_filtered:
        decision_evidence = {
            "schema_version": EVIDENCE_SCHEMA_VERSION,
            "capture_status": "incomplete",
            "reason": "filtered_query",
            "captured_at": ranking_at.isoformat(),
        }
    elif surface == "digest_review":
        decision_evidence = {
            "schema_version": EVIDENCE_SCHEMA_VERSION,
            "capture_status": "incomplete",
            "reason": "digest_subset",
            "captured_at": ranking_at.isoformat(),
        }
    elif base_pool is not None and personalized_pool is not None and final_pool is not None:
        decision_evidence = build_decision_evidence(
            connection,
            base_pool=base_pool,
            personalized_pool=personalized_pool,
            final_pool=final_pool,
            interaction_events=interaction_events,
            cached_vectors=cached_vectors,
            ranking_metadata=learning_metadata,
            discovery_slate_metadata=discovery_metadata,
            request_context={
                "status": status,
                "limit": limit,
                "offset": offset,
                "recommended_limit": recommended_limit,
                "ranking_at": ranking_at.isoformat(),
                "exploration_enabled": settings.exploration_enabled,
                "exploration_epsilon": settings.exploration_epsilon,
                "exploration_stable_top_k": settings.exploration_stable_top_k,
                "exploration_seed": exploration_seed,
                "exploration_scope": exploration_scope,
                **({"surface": surface} if surface else {}),
            },
            visible_day_counts=visible_day_counts,
            impression_fatigue_settings=fatigue_settings,
            llm_rerank_settings=llm_cfg,
            llm_rerank_output=llm_rerank_output,
            document_hashes=prepared.get("document_hashes"),
            embedding_backend=prepared.get("embedding_backend"),
            embedding_model=prepared.get("embedding_model"),
            embedding_rows=prepared.get("embedding_rows"),
            queried_embedding_ids=prepared.get("queried_embedding_ids"),
        )
    else:
        decision_evidence = {
            "schema_version": EVIDENCE_SCHEMA_VERSION,
            "capture_status": "incomplete",
            "reason": "base_ranker_fallback" if can_personalize else "non_ranking_request",
            "captured_at": ranking_at.isoformat(),
        }
    llm_rerank_state: dict[str, Any] | None = None
    try:
        resolved_db_path, current_epoch, _epoch_ok = (
            llm_reranker.resolve_rerank_restore_epoch(
                prepared.get("llm_profile_id"), prepared.get("llm_database_path")
            )
        )
        prior_seed_state = prepared.get("seed_rerank_state")
        if int(offset) > 0 and isinstance(prior_seed_state, Mapping):
            llm_rerank_state = {
                k: v for k, v in prior_seed_state.items() if k != "payload"
            }
        elif int(offset) == 0 and planned_run_id:
            diag_source: Mapping[str, Any] = (
                llm_rerank_output
                if isinstance(llm_rerank_output, Mapping)
                else (
                    learning_metadata.get("llm_rerank")
                    if isinstance(learning_metadata.get("llm_rerank"), Mapping)
                    else {}
                )
            )
            applied_rerank = bool(diag_source.get("applied"))
            reason_val = str(
                diag_source.get("reason")
                or (
                    "cached"
                    if applied_rerank and diag_source.get("cached")
                    else "applied"
                    if applied_rerank
                    else "disabled"
                )
            )[:64]
            raw_ck = str(diag_source.get("cache_key") or "").strip()
            recorded_epoch = (
                int(diag_source["restore_epoch"])
                if isinstance(diag_source.get("restore_epoch"), int)
                and not isinstance(diag_source.get("restore_epoch"), bool)
                else int(current_epoch)
            )
            llm_rerank_state = {
                "applied": applied_rerank,
                "reason": reason_val,
                "cache_key": raw_ck if re.fullmatch(r"[0-9a-f]{64}", raw_ck) else "",
                "database_path": str(resolved_db_path),
                "restore_epoch": recorded_epoch,
                "source_run_id": planned_run_id,
            }
            if applied_rerank:
                mode_val = str(diag_source.get("mode") or "")
                if mode_val in {"adjustments", "listwise"}:
                    llm_rerank_state["mode"] = mode_val
                llm_rerank_state["top_k"] = int(
                    diag_source.get("top_k", prepared.get("top_k", settings.llm_rerank_top_k))
                )
                llm_rerank_state["max_delta"] = float(
                    diag_source.get("max_delta", settings.llm_rerank_max_delta)
                )
                if decision_evidence.get("capture_status") != "complete":
                    if mode_val == "adjustments" and isinstance(
                        diag_source.get("adjustments"), list
                    ):
                        llm_rerank_state["payload"] = {
                            "kind": "adjustments",
                            "items": list(diag_source["adjustments"]),
                        }
                    elif mode_val == "listwise" and isinstance(
                        diag_source.get("rankings"), list
                    ):
                        llm_rerank_state["payload"] = {
                            "kind": "listwise",
                            "items": list(diag_source["rankings"]),
                        }
    except Exception:
        llm_rerank_state = None

    persist_started = time.perf_counter()
    run_id = create_recommendation_run(
        discovery_slice,
        run_id=planned_run_id or None,
        profile_id=prepared.get("authenticated_profile_id") or None,
        session_id=run_session_id,
        exploration_seed=exploration_seed or None,
        decision_evidence=decision_evidence,
        status=status,
        limit=run_limit,
        offset=exposure_offset,
        surface=surface,
        ranking_metadata=learning_metadata,
        discovery_slate_metadata=discovery_metadata,
        llm_rerank_state=llm_rerank_state,
        candidate_match_keys=prepared.get("candidate_match_keys"),
    )
    performance_logger.info(
        "bookward_recommendation_persist elapsed_ms=%.1f",
        (time.perf_counter() - persist_started) * 1000,
    )
    return _result(recommendations, run_id, has_more)


_NORMALIZED_READ_AT_SQL = normalized_date_sql("read_at")

READS_RECENT_ORDER_SQL = (
    "CASE WHEN read_at IS NULL OR TRIM(read_at)='' THEN 1 ELSE 0 END ASC, "
    "CASE WHEN read_at IS NULL OR TRIM(read_at)='' "
    "THEN COALESCE(julianday(created_at), 0) "
    f"ELSE COALESCE(julianday({_NORMALIZED_READ_AT_SQL}), 0) END DESC, "
    f"COALESCE(NULLIF({_NORMALIZED_READ_AT_SQL}, ''), created_at) DESC, "
    "id DESC"
)


_IANA_TIMEZONE_RE = re.compile(r"^[A-Za-z0-9_+.-]+(?:/[A-Za-z0-9_+.-]+)*$")
_MAX_LOCAL_DATE_TZ = timezone(timedelta(hours=14))


def _max_allowed_read_day(
    timezone_name: str | None = None,
    *,
    now_utc: datetime | None = None,
) -> date:
    current_utc = now_utc or datetime.now(UTC)
    if timezone_name:
        cleaned_tz = timezone_name.strip()
        if (
            cleaned_tz
            and len(cleaned_tz) <= 64
            and ".." not in cleaned_tz
            and _IANA_TIMEZONE_RE.fullmatch(cleaned_tz)
        ):
            try:
                return current_utc.astimezone(ZoneInfo(cleaned_tz)).date()
            except (ZoneInfoNotFoundError, ValueError, OSError):
                pass
    return current_utc.astimezone(_MAX_LOCAL_DATE_TZ).date()


def _normalize_read_at_input(
    raw_value: str | None,
    timezone_name: str | None = None,
    *,
    now_utc: datetime | None = None,
) -> str | None:
    if raw_value is None:
        return None
    cleaned = raw_value.strip()
    if not cleaned:
        return None
    parsed_day = read_day(cleaned)
    if parsed_day is None:
        raise HTTPException(
            400,
            "Enter a valid completion date (YYYY, YYYY-MM, or YYYY-MM-DD)",
        )
    current_utc = now_utc or datetime.now(UTC)
    max_day = _max_allowed_read_day(timezone_name, now_utc=current_utc)
    if parsed_day > max_day:
        raise HTTPException(400, "Completion date cannot be in the future")
    if re.fullmatch(r"\d{4}", cleaned):
        return cleaned
    month_match = re.fullmatch(r"(\d{4})[-/](0[1-9]|1[0-2])", cleaned)
    if month_match:
        return f"{month_match.group(1)}-{month_match.group(2)}"
    parsed_dt, day_precision = _read_time(cleaned)
    if parsed_dt is not None and not day_precision:
        if parsed_dt > current_utc + timedelta(minutes=5):
            raise HTTPException(400, "Completion date cannot be in the future")
        return parsed_dt.isoformat()
    return parsed_day.isoformat()


def tracked_recommendations_page(
    *,
    status: str | None = None,
    limit: int | None = 100,
    offset: int = 0,
    search: str | None = None,
    search_mode: str = "literal",
    semantic_query_vector: Any | None = None,
    semantic_target_fence: EmbeddingTargetFence | None = None,
    genre: str | None = None,
    exclude_genres: Sequence[str] | None = None,
    source_id: int | None = None,
    length: str | None = None,
    series_mode: str | None = None,
    author_familiarity: str | None = None,
    similar_to_read: int | None = None,
    similar_to_candidate: int | None = None,
    similar_to_list: int | None = None,
    published_after: int | None = None,
    published_before: int | None = None,
    release_status: str | None = None,
    owned_only: bool = False,
    book_format: str | None = None,
    narrator: str | None = None,
    translator: str | None = None,
    translated_only: bool = False,
    original_language: str | None = None,
    country: str | None = None,
    on_loan_only: bool = False,
    on_hold_only: bool = False,
    award: str | None = None,
    honor_level: str | None = None,
    sort: str | None = None,
    connection=None,
    recommended_limit: int | None = None,
    identity_context=None,
    include_imported: bool = False,
    private: dict | None = None,
    projected_reads=None,
    pool_summary: dict[str, Any] | None = None,
    page_summary: dict[str, Any] | None = None,
    candidate_ids: Sequence[int] | None = None,
    surface: str | None = None,
    track: bool = True,
    track_impressions: bool = True,
    session_id: str = "",
    seed_run_id: str | None = None,
) -> tuple[list[dict[str, Any]], str, bool]:
    recommendations, run_id, has_more = tracked_recommendations(
        status=status,
        limit=limit,
        offset=offset,
        search=search,
        search_mode=search_mode,
        semantic_query_vector=semantic_query_vector,
        semantic_target_fence=semantic_target_fence,
        genre=genre,
        exclude_genres=exclude_genres,
        source_id=source_id,
        length=length,
        series_mode=series_mode,
        author_familiarity=author_familiarity,
        similar_to_read=similar_to_read,
        similar_to_candidate=similar_to_candidate,
        similar_to_list=similar_to_list,
        published_after=published_after,
        published_before=published_before,
        release_status=release_status,
        owned_only=owned_only,
        book_format=book_format,
        narrator=narrator,
        translator=translator,
        translated_only=translated_only,
        original_language=original_language,
        country=country,
        on_loan_only=on_loan_only,
        on_hold_only=on_hold_only,
        award=award,
        honor_level=honor_level,
        sort=sort,
        connection=connection,
        recommended_limit=recommended_limit,
        identity_context=identity_context,
        include_imported=include_imported,
        private=private,
        projected_reads=projected_reads,
        pool_summary=pool_summary,
        page_summary=page_summary,
        candidate_ids=candidate_ids,
        surface=surface,
        track=track,
        track_impressions=track_impressions,
        session_id=session_id,
        seed_run_id=seed_run_id,
        _return_has_more=True,
    )
    return recommendations, run_id, has_more


def tracked_recommendations(
    *,
    status: str | None = None,
    limit: int | None = 100,
    offset: int = 0,
    search: str | None = None,
    search_mode: str = "literal",
    semantic_query_vector: Any | None = None,
    semantic_target_fence: EmbeddingTargetFence | None = None,
    genre: str | None = None,
    exclude_genres: Sequence[str] | None = None,
    source_id: int | None = None,
    length: str | None = None,
    series_mode: str | None = None,
    author_familiarity: str | None = None,
    similar_to_read: int | None = None,
    similar_to_candidate: int | None = None,
    similar_to_list: int | None = None,
    published_after: int | None = None,
    published_before: int | None = None,
    release_status: str | None = None,
    owned_only: bool = False,
    book_format: str | None = None,
    narrator: str | None = None,
    translator: str | None = None,
    translated_only: bool = False,
    original_language: str | None = None,
    country: str | None = None,
    on_loan_only: bool = False,
    on_hold_only: bool = False,
    award: str | None = None,
    honor_level: str | None = None,
    sort: str | None = None,
    connection=None,
    recommended_limit: int | None = None,
    identity_context=None,
    include_imported: bool = False,
    private: dict | None = None,
    projected_reads=None,
    pool_summary: dict[str, Any] | None = None,
    page_summary: dict[str, Any] | None = None,
    candidate_ids: Sequence[int] | None = None,
    surface: str | None = None,
    track: bool = True,
    track_impressions: bool = True,
    session_id: str = "",
    seed_run_id: str | None = None,
    _return_has_more: bool = False,
):
    effective_track = bool(track and track_impressions)
    if connection is not None:
        prepared = _prepare_tracked_recommendations(
            status=status,
            limit=limit,
            offset=offset,
            search=search,
            search_mode=search_mode,
            semantic_query_vector=semantic_query_vector,
            semantic_target_fence=semantic_target_fence,
            genre=genre,
            exclude_genres=exclude_genres,
            source_id=source_id,
            length=length,
            series_mode=series_mode,
            author_familiarity=author_familiarity,
            similar_to_read=similar_to_read,
            similar_to_candidate=similar_to_candidate,
            similar_to_list=similar_to_list,
            published_after=published_after,
            published_before=published_before,
            release_status=release_status,
            owned_only=owned_only,
            book_format=book_format,
            narrator=narrator,
            translator=translator,
            translated_only=translated_only,
            original_language=original_language,
            country=country,
            on_loan_only=on_loan_only,
            on_hold_only=on_hold_only,
            award=award,
            honor_level=honor_level,
            sort=sort,
            connection=connection,
            recommended_limit=recommended_limit,
            identity_context=identity_context,
            include_imported=include_imported,
            private=private,
            projected_reads=projected_reads,
            pool_summary=pool_summary,
            page_summary=page_summary,
            candidate_ids=candidate_ids,
            surface=surface,
            track=effective_track,
            track_impressions=effective_track,
            session_id=session_id,
            seed_run_id=seed_run_id,
        )
        return _complete_tracked_recommendations(
            prepared,
            connection=connection,
            track=effective_track,
            track_impressions=effective_track,
            _return_has_more=_return_has_more,
        )

    with connect() as read_con:
        prepared = _prepare_tracked_recommendations(
            status=status,
            limit=limit,
            offset=offset,
            search=search,
            search_mode=search_mode,
            semantic_query_vector=semantic_query_vector,
            semantic_target_fence=semantic_target_fence,
            genre=genre,
            exclude_genres=exclude_genres,
            source_id=source_id,
            length=length,
            series_mode=series_mode,
            author_familiarity=author_familiarity,
            similar_to_read=similar_to_read,
            similar_to_candidate=similar_to_candidate,
            similar_to_list=similar_to_list,
            published_after=published_after,
            published_before=published_before,
            release_status=release_status,
            owned_only=owned_only,
            book_format=book_format,
            narrator=narrator,
            translator=translator,
            translated_only=translated_only,
            original_language=original_language,
            country=country,
            on_loan_only=on_loan_only,
            on_hold_only=on_hold_only,
            award=award,
            honor_level=honor_level,
            sort=sort,
            connection=read_con,
            recommended_limit=recommended_limit,
            identity_context=identity_context,
            include_imported=include_imported,
            private=private,
            projected_reads=projected_reads,
            pool_summary=pool_summary,
            page_summary=page_summary,
            candidate_ids=candidate_ids,
            surface=surface,
            track=effective_track,
            track_impressions=effective_track,
            session_id=session_id,
            seed_run_id=seed_run_id,
        )
        if not prepared["llm_needs_network"]:
            return _complete_tracked_recommendations(
                prepared,
                connection=read_con,
                track=effective_track,
                track_impressions=effective_track,
                _return_has_more=_return_has_more,
            )
    # Release _LockedConnection before executing outbound LLM network I/O.
    return _complete_tracked_recommendations(
        prepared,
        connection=None,
        track=effective_track,
        track_impressions=effective_track,
        _return_has_more=_return_has_more,
    )


OverviewView = Literal["discover", "saved", "decisions", "sources", "settings"]
_OVERVIEW_VIEWS: frozenset[str] = frozenset(
    {"discover", "saved", "decisions", "sources", "settings"}
)


def _shortlist_candidate_count(connection) -> int:
    raw_count = int(
        connection.execute(
            "SELECT COUNT(*) count FROM candidates WHERE status IN ('saved', 'imported')"
        ).fetchone()["count"]
    )
    if raw_count == 0:
        return 0
    return len(_recommendation_identity_context(connection)[1].visible_shortlist_ids)


def _decision_archive_query(
    connection,
    *,
    statuses: tuple[str, ...],
    select_fields: str,
    candidate_ids: Sequence[int] | None = None,
    source_id: int | None = None,
):
    """Build the ordered active-decision query shared by the archive readers."""
    archive_terms = []
    if "rejected" in statuses:
        archive_terms.append(active_rejected_candidate_sql("c", "f"))
    if "maybe_later" in statuses:
        archive_terms.append("c.status='maybe_later'")
    if "dnf" in statuses:
        archive_terms.append("c.status='dnf'")
    clauses = ["(" + " OR ".join(archive_terms) + ")"]
    params: list[object] = []
    if candidate_ids is not None:
        if not candidate_ids:
            return "", []
        placeholders = ",".join("?" for _ in candidate_ids)
        clauses.append(f"c.id IN ({placeholders})")
        params.extend(candidate_ids)
    if source_id is not None:
        if has_candidate_sources_table(connection):
            clauses.append(
                "(c.source_id=? OR EXISTS ("
                "SELECT 1 FROM candidate_sources cs_filter "
                "WHERE cs_filter.source_id=? AND cs_filter.candidate_id=c.id"
                "))"
            )
            params.extend((int(source_id), int(source_id)))
        else:
            clauses.append("c.source_id=?")
            params.append(int(source_id))

    decision_select = (
        f",COALESCE((SELECT f.created_at FROM feedback f "
        f"WHERE f.candidate_id=c.id AND {feedback_active_sql('f')} "
        "AND f.action=CASE c.status WHEN 'rejected' THEN 'reject' WHEN 'dnf' THEN 'dnf' ELSE 'maybe_later' END "
        "ORDER BY f.id DESC LIMIT 1),c.updated_at,c.created_at) active_decision_at"
        f",COALESCE((SELECT f.id FROM feedback f "
        f"WHERE f.candidate_id=c.id AND {feedback_active_sql('f')} "
        "AND f.action=CASE c.status WHEN 'rejected' THEN 'reject' WHEN 'dnf' THEN 'dnf' ELSE 'maybe_later' END "
        "ORDER BY f.id DESC LIMIT 1),0) active_decision_id"
    )
    query = (
        f"SELECT {select_fields}{decision_select} "
        "FROM candidates c "
        "LEFT JOIN sources s ON s.id=c.source_id "
        "LEFT JOIN candidate_quality q ON q.candidate_id=c.id "
        "WHERE "
        + " AND ".join(clauses)
        + " ORDER BY COALESCE(unixepoch(active_decision_at,'subsec'),0) DESC,"
        "active_decision_at DESC,active_decision_id DESC,c.score DESC,c.id DESC"
    )
    return query, params


def _overview_decision_archive(
    connection,
    *,
    limit: int,
    identity_context,
    accepted_decision_keys: (
        dict[int, tuple[set[tuple[str, ...]], set[tuple[str, ...]]]] | None
    ) = None,
):
    """Read the archive summary and page from one SQLite snapshot."""
    connection.execute("SAVEPOINT overview_decision_archive")
    try:
        return _overview_decision_archive_in_snapshot(
            connection,
            limit=limit,
            identity_context=identity_context,
            accepted_decision_keys=accepted_decision_keys,
        )
    except Exception:
        connection.execute("ROLLBACK TO overview_decision_archive")
        raise
    finally:
        connection.execute("RELEASE overview_decision_archive")


def _overview_decision_archive_in_snapshot(
    connection,
    *,
    limit: int,
    identity_context,
    accepted_decision_keys: (
        dict[int, tuple[set[tuple[str, ...]], set[tuple[str, ...]]]] | None
    ) = None,
):
    """Summarize the full archive while materializing full rows only for its page."""
    read_identity_index, shortlisted_index = identity_context
    quality_identity = _candidate_quality_identity_projection(connection)
    scan_fields = (
        "c.id,c.title,c.author,c.source_url,c.isbn10,c.isbn13,c.genres,"
        f"{quality_identity}"
    )
    query, params = _decision_archive_query(
        connection,
        statuses=("rejected", "maybe_later", "dnf"),
        select_fields=scan_fields,
    )

    page_ids: list[int] = []
    visible_count = 0
    genre_names: dict[str, str] = {}
    cursor = connection.execute(query, params)
    while batch := cursor.fetchmany(256):
        for item in batch:
            projected_item = _projected_verified_identity_row(item)
            exact_keys, prefix_keys = book_row_exact_and_prefix_match_keys(projected_item)
            if (
                accepted_decision_keys is not None
                and str(item["quality_status"] or "").strip().casefold() == "accepted"
            ):
                accepted_decision_keys[int(item["id"])] = (exact_keys, prefix_keys)
            if read_identity_index.matches(
                projected_item, candidate_keys=(exact_keys, prefix_keys)
            ) or _shortlist_matches_keys(shortlisted_index, exact_keys, prefix_keys):
                continue

            visible_count += 1
            if visible_count <= limit:
                page_ids.append(int(item["id"]))
            for genre in normalize_subjects(_parse_json_list(item["genres"]), limit=8):
                cleaned = str(genre).strip()
                if cleaned:
                    genre_names.setdefault(cleaned.casefold(), cleaned)

    decisions: list[dict[str, Any]] = []
    if page_ids:
        full_fields = (
            "c.*,s.name source_name,s.url _source_feed_url,COALESCE(s.enabled, 0) source_enabled,"
            f"q.metadata_confidence,{quality_identity}"
        )
        query, params = _decision_archive_query(
            connection,
            statuses=("rejected", "maybe_later", "dnf"),
            select_fields=full_fields,
            candidate_ids=page_ids,
        )
        full_rows = {
            int(item["id"]): dict(item)
            for item in connection.execute(query, params).fetchall()
        }
        page_rows: list[dict[str, Any]] = []
        for candidate_id in page_ids:
            item = full_rows.get(candidate_id)
            if item is None:
                continue
            item.pop("active_decision_at", None)
            item.pop("active_decision_id", None)
            page_rows.append(item)
        if page_rows:
            attach_publication_years(connection, [], page_rows)
        for item in _attach_enabled_candidate_cover_urls(
            _enrich_decision_archive_rows(page_rows, connection=connection),
            connection=connection,
        ):
            decisions.append(_format_recommendation_item(item))

    decision_genres = sorted(
        genre_names.values(), key=lambda value: (value.casefold(), value)
    )
    return decisions, visible_count > limit, decision_genres

def _overview_job_state(connection) -> tuple[dict[str, bool], dict[str, object]]:
    rows = connection.execute(
        "SELECT id, kind FROM jobs WHERE status IN ('queued', 'running') ORDER BY created_at"
    ).fetchall()
    source_ids: list[int] = []
    seen_sources: set[int] = set()
    sync_active = False
    scanning_active = False
    scoring_active = False
    job_ids: list[str] = []
    entries: list[dict[str, str]] = []
    for job_row in rows:
        job_id = str(job_row["id"] or "").strip()
        kind = str(job_row["kind"] or "")
        if job_id:
            job_ids.append(job_id)
            entries.append({"id": job_id, "kind": kind})
        if kind == "sync":
            sync_active = True
            scanning_active = True
        elif kind == "sync_due":
            scanning_active = True
        elif kind.startswith("source:"):
            scanning_active = True
            raw_id = kind.split(":", 1)[1].strip()
            if raw_id.isdigit():
                parsed = int(raw_id)
                if parsed > 0 and parsed not in seen_sources:
                    seen_sources.add(parsed)
                    source_ids.append(parsed)
        elif kind in {
            "score",
            "rebuild_embeddings",
            "candidate_quality",
            "candidate_quality_recovery",
        }:
            scoring_active = True
    preparation = {
        "active": scanning_active or scoring_active,
        "scanning": scanning_active,
        "scoring": scoring_active,
    }
    jobs_payload: dict[str, object] = {
        "active": bool(job_ids),
        "source_ids": source_ids,
        "sync": sync_active,
        "score": scoring_active,
        "job_ids": job_ids,
        "entries": entries,
    }
    return preparation, jobs_payload
def overview_payload(
    *,
    include_api_tokens: bool = True,
    recommendation_limit: int | None = None,
    decision_limit: int = 24,
    view: OverviewView | None = None,
    filter: str | None = None,
    exclude_genre: Sequence[str] | None = None,
    track_recommendations: bool = True,
    track_impressions: bool = True,
    slice_only: bool = False,
    include_recommendation_genres: bool = False,
):
    if slice_only and view not in _OVERVIEW_VIEWS:
        raise HTTPException(400, "slice_only requires a valid view parameter")
    clean_exclude_genres = _validate_exclude_genres_query(exclude_genre)
    effective_track = bool(track_recommendations and track_impressions)
    deferred_prepared = None
    recommendations: list[dict[str, Any]] = []
    run_id = ""
    recommendations_has_more = False
    pool_summary: dict[str, Any] = {}
    decisions: list[dict[str, Any]] = []
    decisions_has_more = False
    decision_genres: list[str] = []
    history_list: list[dict[str, Any]] = []
    hydrated: dict[str, bool] | None = (
        {
            "discover": False,
            "saved": False,
            "decisions": False,
            "history": False,
        }
        if view is not None
        else None
    )
    normalized_filter = (filter or "all").strip().casefold()
    sources_list: list[dict[str, Any]] | None = None
    settings_payload: dict[str, Any] | None = None
    shortlist_runs_hydrated = False
    with connect() as connection:
        count_tables = (
            ("reads", "candidates")
            if slice_only
            else ("reads", "candidates", "sources")
        )
        counts = {
            name: connection.execute(f"SELECT COUNT(*) count FROM {name}").fetchone()["count"]
            for name in count_tables
        }
        counts["accepted_candidates"] = connection.execute(
            """
            SELECT COUNT(*) count
            FROM candidates c
            JOIN candidate_quality q ON q.candidate_id = c.id
            WHERE q.quality_status = 'accepted'
            """
        ).fetchone()["count"]
        if not slice_only:
            counts["recommended_candidates"] = connection.execute(
                """
                SELECT COUNT(*) count
                FROM candidates c
                JOIN candidate_quality q ON q.candidate_id = c.id
                JOIN sources s ON s.id = c.source_id
                WHERE c.status = 'recommended'
                  AND q.quality_status = 'accepted'
                  AND s.enabled = 1
                """
            ).fetchone()["count"]
        counts["decision_candidates"] = connection.execute(
            f"""
            SELECT COUNT(*) count
            FROM candidates c
            WHERE c.status IN ('saved', 'imported', 'maybe_later', 'dnf')
               OR {active_rejected_candidate_sql('c', 'f')}
            """
        ).fetchone()["count"]
        preparation, jobs_payload = _overview_job_state(connection)
        private: dict[str, str] | None = None
        unreadable_secrets: list[str] = []
        if not slice_only:
            private, unreadable_secrets = _load_private_settings(connection)
        if view is None:
            read_index, projected_reads = _load_recommendation_read_context(connection)
            identity_context = _recommendation_identity_context(
                connection, read_index=read_index
            )
            counts["shortlist_candidates"] = len(
                identity_context[1].visible_shortlist_ids
            )
            accepted_decision_keys: dict[
                int, tuple[set[tuple[str, ...]], set[tuple[str, ...]]]
            ] = {}
            decisions, decisions_has_more, decision_genres = _overview_decision_archive(
                connection,
                limit=decision_limit,
                identity_context=identity_context,
                accepted_decision_keys=accepted_decision_keys,
            )
            decision_index = active_decision_identity_index(
                connection, precomputed_keys=accepted_decision_keys
            )
            prepared = _prepare_tracked_recommendations(
                connection=connection,
                limit=recommendation_limit or 100,
                recommended_limit=recommendation_limit,
                identity_context=identity_context,
                decision_index=decision_index,
                include_imported=True,
                private=private,
                projected_reads=projected_reads,
                pool_summary=pool_summary,
                track=effective_track,
                track_impressions=effective_track,
            )
            if prepared["llm_needs_network"]:
                deferred_prepared = prepared
            else:
                recommendations, run_id, recommendations_has_more = (
                    _complete_tracked_recommendations(
                        prepared,
                        connection=connection,
                        track=effective_track,
                        track_impressions=effective_track,
                        _return_has_more=True,
                    )
                )
                shortlist_ids_in_view = [
                    int(item["id"])
                    for item in (recommendations or [])
                    if item.get("status") in {"saved", "imported"}
                    and item.get("id") is not None
                ]
                if shortlist_ids_in_view:
                    save_runs = active_save_run_ids_in_connection(
                        connection, shortlist_ids_in_view
                    )
                    for item in recommendations:
                        if (
                            item.get("status") in {"saved", "imported"}
                            and item.get("id") is not None
                        ):
                            item["recommendation_run_id"] = save_runs.get(
                                int(item["id"]), ""
                            )
                shortlist_runs_hydrated = True
            history_list = [
                dict(item)
                for item in connection.execute(
                    f"SELECT * FROM reads ORDER BY {READS_RECENT_ORDER_SQL} LIMIT 12"
                ).fetchall()
            ]
        elif view == "discover":
            read_index, projected_reads = _load_recommendation_read_context(connection)
            identity_context = _recommendation_identity_context(
                connection, read_index=read_index
            )
            counts["shortlist_candidates"] = len(
                identity_context[1].visible_shortlist_ids
            )
            decision_index = active_decision_identity_index(connection)
            prepared = _prepare_tracked_recommendations(
                connection=connection,
                status="recommended",
                limit=recommendation_limit or 100,
                exclude_genres=clean_exclude_genres or None,
                identity_context=identity_context,
                decision_index=decision_index,
                include_imported=False,
                private=private,
                projected_reads=projected_reads,
                pool_summary=pool_summary,
                track=effective_track,
                track_impressions=effective_track,
            )
            if prepared["llm_needs_network"]:
                deferred_prepared = prepared
            else:
                recommendations, run_id, recommendations_has_more = (
                    _complete_tracked_recommendations(
                        prepared,
                        connection=connection,
                        track=effective_track,
                        track_impressions=effective_track,
                        _return_has_more=True,
                    )
                )
            assert hydrated is not None
            hydrated["discover"] = effective_track
        elif view == "saved":
            saved_items = recommendation_list(
                connection,
                status="saved",
                limit=None,
                include_imported=True,
                include_content_warnings=not slice_only,
                private=private,
            )
            save_run_ids = active_save_run_ids_in_connection(
                connection,
                (int(item["id"]) for item in saved_items if item.get("id") is not None),
            )
            recommendations = [
                {
                    **item,
                    "recommendation_run_id": save_run_ids.get(int(item["id"]), "")
                    if item.get("id") is not None
                    else "",
                }
                for item in saved_items
            ]
            counts["shortlist_candidates"] = len(recommendations)
            shortlist_runs_hydrated = True
            assert hydrated is not None
            hydrated["saved"] = True
        elif view == "decisions":
            if normalized_filter != "read":
                identity_context = _recommendation_identity_context(connection)
                counts["shortlist_candidates"] = len(
                    identity_context[1].visible_shortlist_ids
                )
                decisions, decisions_has_more, decision_genres = (
                    _overview_decision_archive(
                        connection,
                        limit=decision_limit,
                        identity_context=identity_context,
                    )
                )
                assert hydrated is not None
                hydrated["decisions"] = True
            else:
                counts["shortlist_candidates"] = _shortlist_candidate_count(connection)
        elif view == "settings":
            counts["shortlist_candidates"] = _shortlist_candidate_count(connection)
            history_list = [
                dict(item)
                for item in connection.execute(
                    f"SELECT * FROM reads ORDER BY {READS_RECENT_ORDER_SQL} LIMIT 12"
                ).fetchall()
            ]
            assert hydrated is not None
            hydrated["history"] = True
        else:
            counts["shortlist_candidates"] = _shortlist_candidate_count(connection)
            if view == "sources" and include_recommendation_genres:
                pool_summary["recommendation_genres"] = _overview_recommendation_genres(
                    connection
                )
        if not slice_only:
            sources_list = [
                _serialize_source(item)
                for item in connection.execute(
                    "SELECT * FROM sources WHERE kind!=? ORDER BY is_default DESC,name",
                    (MANUAL_CHECK_SOURCE_KIND,),
                ).fetchall()
            ]
            settings_payload = safe_settings(
                include_api_tokens=include_api_tokens,
                connection=connection,
                private=private,
                unreadable_secrets=unreadable_secrets,
            )

    if deferred_prepared is not None:
        recommendations, run_id, recommendations_has_more = _complete_tracked_recommendations(
            deferred_prepared,
            connection=None,
            track=effective_track,
            track_impressions=effective_track,
            _return_has_more=True,
        )
        if settings_payload is not None:
            settings_payload["llm_rerank"] = safe_llm_rerank_settings(connection=None)
    effective_run_id = str(run_id or "")
    shortlist_ids_needing_run = [
        int(item["id"])
        for item in (recommendations or [])
        if item.get("status") in {"saved", "imported"}
        and item.get("id") is not None
        and not str(item.get("recommendation_run_id") or "").strip()
    ]
    hydrated_shortlist_runs: dict[int, str] = {}
    if shortlist_ids_needing_run and not shortlist_runs_hydrated:
        with connect() as shortlist_con:
            hydrated_shortlist_runs = active_save_run_ids_in_connection(
                shortlist_con, shortlist_ids_needing_run
            )
    recommendations = [
        {
            **item,
            "recommendation_run_id": (
                effective_run_id
                if effective_run_id and item.get("status") == "recommended"
                else (
                    str(item.get("recommendation_run_id") or "").strip()
                    or (
                        hydrated_shortlist_runs.get(int(item["id"]), "")
                        if item.get("id") is not None
                        else ""
                    )
                )
                if item.get("status") in {"saved", "imported"}
                else ""
            ),
        }
        for item in (recommendations or [])
    ]
    decisions = [
        {
            **item,
            "recommendation_run_id": "",
        }
        for item in decisions
    ]
    if view in (None, "discover"):
        recommendation_genres = list(pool_summary.get("recommendation_genres") or [])
    elif view == "sources" and include_recommendation_genres:
        recommendations_has_more = False
        recommendation_genres = list(pool_summary.get("recommendation_genres") or [])
    else:
        recommendations_has_more = False
        recommendation_genres = []
    payload: dict[str, Any] = {
        "counts": counts,
        "preparation": preparation,
        "jobs": jobs_payload,
        "recommendations": recommendations,
        "recommendations_has_more": recommendations_has_more,
        "recommendation_genres": recommendation_genres,
        "decisions": decisions,
        "decisions_has_more": decisions_has_more,
        "decision_genres": decision_genres,
        "recommendation_run_id": effective_run_id,
        "history": history_list,
    }
    if not slice_only:
        payload["sources"] = sources_list
        payload["settings"] = settings_payload
    if hydrated is not None:
        payload["hydrated"] = hydrated
    return payload


@app.get("/api/health")
async def health(request: Request):
    try:
        validate_startup_secret_key()
    except ValueError as exc:
        raise HTTPException(503, str(exc)) from exc
    loop_liveness = getattr(request.app.state, "background_loop_liveness", None)
    if isinstance(loop_liveness, dict):
        failed_loops = sorted(
            name
            for name in _BACKGROUND_LOOP_NAMES
            if loop_liveness.get(name) == "failed"
        )
        if failed_loops:
            return JSONResponse(
                {
                    "ok": False,
                    "detail": "One or more background loops stopped unexpectedly.",
                    "failed_loops": failed_loops,
                },
                status_code=503,
            )
    return {"ok": True}


@app.get("/api/overview")
def overview(
    recommendation_limit: Annotated[int | None, Query(ge=1, le=100)] = None,
    decision_limit: Annotated[int, Query(ge=1, le=24)] = 24,
    view: Annotated[OverviewView | None, Query()] = None,
    filter: Annotated[str | None, Query(max_length=32)] = None,
    exclude_genre: Annotated[list[str] | None, Query()] = None,
    track_recommendations: Annotated[bool, Query()] = True,
    track_impressions: Annotated[bool, Query()] = True,
    slice_only: Annotated[bool, Query()] = False,
    include_recommendation_genres: Annotated[bool, Query()] = False,
):
    return overview_payload(
        recommendation_limit=recommendation_limit,
        decision_limit=decision_limit,
        view=view,
        filter=filter,
        exclude_genre=exclude_genre,
        track_recommendations=track_recommendations,
        track_impressions=track_impressions,
        slice_only=slice_only,
        include_recommendation_genres=include_recommendation_genres,
    )


_OVERLAP_REJECTION_FLAGS = frozenset(
    {"read_overlap", "shortlisted_overlap", "duplicate_identity"}
)


def _load_read_metadata_work_id_rows(
    connection: sqlite3.Connection,
) -> list[dict[str, Any]]:
    try:
        return [
            dict(item)
            for item in connection.execute(
                "SELECT read_id,verified_work_id,identity_provider,"
                "identity_provider_id,identity_hash "
                "FROM read_metadata WHERE verified_work_id!=''"
            ).fetchall()
        ]
    except sqlite3.OperationalError as exc:
        if "no such table: read_metadata" not in str(exc).casefold():
            raise
        return []


def _non_quarantine_quality_identity_projection(connection) -> str:
    return candidate_quality_identity_projection(
        connection, exclude_quarantined=True
    )


_SHELF_SOURCE_LABELS: dict[str, str] = {
    "goodreads_csv": "Goodreads",
    "goodreads_rss": "Goodreads",
    "storygraph_csv": "The StoryGraph",
    "bookwyrm_csv": "BookWyrm",
    "calibre_csv": "Calibre",
    "openlibrary_csv": "Open Library",
    "openreads_csv": "OpenReads",
    "librarything_tsv": "LibraryThing",
    "hardcover_csv": "Hardcover",
    "fable_csv": "Fable",
    "custom_csv": "Custom CSV",
    "legacy": "Goodreads",
}


@app.get("/api/shelves")
def list_shelves(
    shelf: Annotated[
        Literal["did-not-finish", "currently-reading", "to-read"] | None,
        Query(),
    ] = None,
):
    """Return read-only imported tracker shelf items, optionally filtered by shelf."""
    with connect() as connection:
        try:
            if shelf is not None:
                shelf_rows = connection.execute(
                    "SELECT id, shelf, source, title, author, additional_authors, isbn, "
                    "openlibrary_work_id, added_at, updated_at "
                    "FROM goodreads_shelf_items "
                    "WHERE shelf = ? "
                    "ORDER BY COALESCE(NULLIF(added_at, ''), updated_at) DESC, id DESC",
                    (shelf,),
                ).fetchall()
            else:
                shelf_rows = connection.execute(
                    "SELECT id, shelf, source, title, author, additional_authors, isbn, "
                    "openlibrary_work_id, added_at, updated_at "
                    "FROM goodreads_shelf_items "
                    "ORDER BY COALESCE(NULLIF(added_at, ''), updated_at) DESC, id DESC"
                ).fetchall()
        except sqlite3.OperationalError as exc:
            if "no such table: goodreads_shelf_items" not in str(exc).casefold():
                raise
            return []
    result: list[dict[str, Any]] = []
    for shelf_row in shelf_rows:
        item = dict(shelf_row)
        source_key = str(item.get("source") or "").strip()
        item["source_label"] = _SHELF_SOURCE_LABELS.get(
            source_key, source_key or "Tracker"
        )
        result.append(item)
    return result


@app.get("/api/reading-history")
def reading_history():
    """Return the read list without waiting for current-profile scoring.

    ``rank_score`` attributes the recommendation score shown before the book was
    read, sharing ``learning.py``'s completion-cutoff and optional-visibility
    semantics:

    - **Completion cutoff**: ``reads.read_at`` is parsed into UTC microseconds
      via ``_read_time`` / ``_impression_cutoff_us``. Day-only dates
      (``YYYY-MM-DD`` / ``YYYY/MM/DD``) use ``00:00:00Z`` of that UTC date so
      same-day and later exposures are strictly excluded. Historical sources
      (``HISTORICAL_READ_SOURCES``) without a valid ``read_at`` and explicit
      **Already read** triage events (``manual-read:*`` with
      ``metadata.historical == true``) never fall back to ``created_at`` and
      return ``rank_score = None``; live non-historical sources fall back to
      ``created_at`` when ``read_at`` is omitted.
    - **Visibility semantics**: Eligibility requires ``presented_at < cutoff``
      while treating ``visible_at`` as optional so API surfaces, untracked
      viewports, and batched viewport ``visible`` flushes straddling completion
      (``presented_at < cutoff <= visible_at``) retain their served score, and
      impressions served at or after completion (``presented_at >= cutoff``) are
      excluded even under clock-skewed ``visible_at < cutoff``. Among eligible
      preceding impressions, recency is ordered by effective UTC exposure time
      ``COALESCE(visible_at, presented_at)`` descending (falling back to
      ``presented_at`` when ``visible_at`` is ``NULL``, blank, or malformed) and
      then ``recommendation_impressions.id DESC`` via
      ``_latest_preceding_impression_before_cutoff`` and ``_impression_sort_key``.
    """
    reads_recent_order_prefixed = (
        READS_RECENT_ORDER_SQL.replace("read_at", "r.read_at")
        .replace("created_at", "r.created_at")
        .replace("id DESC", "r.id DESC")
    )
    with connect() as connection:
        try:
            raw_reads = [
                dict(item)
                for item in connection.execute(
                    "SELECT r.id,r.title,r.author,r.rating,r.read_at,r.isbn,"
                    "r.source,r.created_at,r.openlibrary_work_id,"
                    "r.additional_authors,r.review,r.review_dimensions,"
                    "r.exclude_from_recommendations,r.tags,r.page_count,r.audio_minutes,"
                    "r.owned,r.book_format,r.narrator,r.translator,r.original_language,r.country,r.content_warnings,"
                    "r.shelf_location,r.acquisition_source,r.acquired_at,r.purchase_price,r.recommended_by,"
                    "r.copy_condition,r.inventory_status,r.last_verified_at,"
                    "r.moods,r.pace,"
                    "m.read_id AS rm_read_id,"
                    "m.verified_work_id AS rm_verified_work_id,"
                    "m.identity_provider AS rm_identity_provider,"
                    "m.identity_provider_id AS rm_identity_provider_id,"
                    "m.identity_hash AS rm_identity_hash,"
                    "m.description AS rm_description,m.genres AS rm_genres,"
                    "m.cover_url AS rm_cover_url "
                    "FROM reads r "
                    "LEFT JOIN read_metadata m ON m.read_id=r.id "
                    f"ORDER BY {reads_recent_order_prefixed}"
                ).fetchall()
            ]
        except sqlite3.OperationalError as exc:
            if "no such table: read_metadata" not in str(exc).casefold():
                raise
            raw_reads = [
                dict(item)
                for item in connection.execute(
                    "SELECT id,title,author,rating,read_at,isbn,source,created_at,"
                    "openlibrary_work_id,additional_authors,review,review_dimensions,"
                    "exclude_from_recommendations,tags,page_count,audio_minutes,owned,book_format,narrator,translator,original_language,country,content_warnings,"
                    "shelf_location,acquisition_source,acquired_at,purchase_price,recommended_by,"
                    "copy_condition,inventory_status,last_verified_at,moods,pace FROM reads "
                    f"ORDER BY {READS_RECENT_ORDER_SQL}"
                ).fetchall()
            ]
        projected_reads = read_identity_rows_with_current_verified_work_ids(
            raw_reads, _load_read_metadata_work_id_rows(connection)
        )
        quality_projection = _non_quarantine_quality_identity_projection(connection)
        served_candidates = (
            [
                dict(item)
                for item in connection.execute(
                    "SELECT c.id,c.title,c.author,c.source_url,c.isbn13,c.isbn10,"
                    f"{quality_projection} "
                    "FROM candidates c "
                    "LEFT JOIN candidate_quality q ON q.candidate_id=c.id "
                    "WHERE EXISTS ("
                    "SELECT 1 FROM recommendation_impressions i WHERE i.candidate_id=c.id"
                    ") "
                    "ORDER BY c.updated_at DESC,c.id DESC"
                ).fetchall()
            ]
            if projected_reads
            else []
        )
        matches_by_read_id = match_candidates_by_read_id(
            projected_reads, served_candidates
        )
        historical_triage_read_ids: set[int] = set()
        read_timezone_by_read_id: dict[int, str] = {}
        if matches_by_read_id:
            for ev_row in connection.execute(
                "SELECT e.event_key, e.metadata, o.read_id AS outcome_read_id "
                "FROM recommendation_events e "
                "LEFT JOIN recommendation_outcomes o ON o.event_id=e.id "
                "WHERE e.event_type='read' "
                "ORDER BY e.id ASC"
            ).fetchall():
                ev_key = str(ev_row["event_key"] or "")
                linked_read_id: int | None = None
                if ev_row["outcome_read_id"] is not None:
                    linked_read_id = int(ev_row["outcome_read_id"])
                elif ev_key.startswith("manual-read:"):
                    parts = ev_key.split(":")
                    if len(parts) == 3 and parts[2].isdigit():
                        linked_read_id = int(parts[2])
                elif ev_key.startswith(("read:", "goodreads-read:")):
                    parts = ev_key.split(":")
                    if (len(parts) == 2 and parts[1].isdigit()) or (
                        parts[0] == "read"
                        and len(parts) == 3
                        and parts[1].isdigit()
                        and parts[2].isdigit()
                    ):
                        linked_read_id = int(parts[1])
                if linked_read_id is None:
                    continue
                if ev_key.startswith("manual-read:") and _event_marked_historical(
                    ev_row["metadata"]
                ):
                    historical_triage_read_ids.add(linked_read_id)
                ev_tz = _event_read_timezone(ev_row["metadata"])
                if ev_tz:
                    read_timezone_by_read_id[linked_read_id] = ev_tz

        completions_by_read_id = fetch_read_completions_map(
            connection,
            [int(raw["id"]) for raw in raw_reads],
        )
        quotes_by_read_id = fetch_book_quotes_map(
            connection,
            [int(raw["id"]) for raw in raw_reads],
        )
        active_loans_by_read_id = fetch_active_loans_by_read_ids(
            connection,
            [int(raw["id"]) for raw in raw_reads],
        )
        awards_by_read_id = fetch_awards_by_read_ids(
            connection,
            [int(raw["id"]) for raw in raw_reads],
        )
        preceding_impression_cache: dict[tuple[int, int], dict[str, Any] | None] = {}
        items = []
        for raw in raw_reads:
            read_id = int(raw["id"])
            matched_candidates = matches_by_read_id.get(read_id, ())
            best_score: float | None = None
            if matched_candidates and read_id not in historical_triage_read_ids:
                read_time, day_precision = _read_time(raw.get("read_at"))
                source = str(raw.get("source") or "").strip().casefold()
                if read_time is None and source not in HISTORICAL_READ_SOURCES:
                    read_time, day_precision = _read_time(raw.get("created_at"))
                if read_time is not None:
                    cutoff_us = _impression_cutoff_us(
                        read_time,
                        day_precision,
                        read_timezone=read_timezone_by_read_id.get(read_id),
                    )
                    best_exposure_key: tuple[datetime, int] | None = None
                    for candidate in matched_candidates:
                        candidate_id = int(candidate["id"])
                        cache_key = (candidate_id, cutoff_us)
                        if cache_key not in preceding_impression_cache:
                            found = _latest_preceding_impression_before_cutoff(
                                connection,
                                candidate_id,
                                cutoff_us,
                            )
                            preceding_impression_cache[cache_key] = (
                                dict(found) if found is not None else None
                            )
                        impression = preceding_impression_cache[cache_key]
                        if impression is None or impression.get("score") is None:
                            continue
                        exposure_key = _impression_sort_key(impression)
                        if (
                            best_exposure_key is None
                            or exposure_key > best_exposure_key
                        ):
                            best_exposure_key = exposure_key
                            best_score = float(impression["score"])
            verified_meta = _verified_read_metadata_for_scoring(raw)
            verified_genres = (
                normalize_subjects(verified_meta["genres"], limit=8)
                if verified_meta is not None
                else []
            )
            verified_cover_url = (
                verified_meta["cover_url"] if verified_meta is not None else None
            )
            series_meta = derive_series_metadata(raw.get("title"))
            series_key = (
                canonical_series_key(
                    series_meta.series_name, series_label=series_meta.series_label
                )
                or None
            )
            items.append(
                {
                    "id": raw["id"],
                    "title": raw["title"],
                    "author": raw["author"],
                    "additional_authors": str(raw.get("additional_authors") or ""),
                    "isbn": str(raw.get("isbn") or "").strip() or None,
                    "rating": raw["rating"],
                    "read_at": raw["read_at"],
                    "source": raw["source"],
                    "created_at": raw["created_at"],
                    "review": str(raw.get("review") or ""),
                    "review_dimensions": parse_stored_review_dimensions(
                        raw.get("review_dimensions")
                    ),
                    "exclude_from_recommendations": bool(
                        raw.get("exclude_from_recommendations")
                    ),
                    "tags": normalize_personal_tags(_parse_json_list(raw.get("tags"))),
                    "owned": bool(raw.get("owned")),
                    "book_format": normalize_book_format(raw.get("book_format")),
                    "moods": parse_stored_moods(raw.get("moods")),
                    "pace": normalize_pace(raw.get("pace")),
                    "narrator": normalize_contributor_credit(raw.get("narrator")),
                    "translator": normalize_contributor_credit(raw.get("translator")),
                    "original_language": normalize_original_language(
                        raw.get("original_language")
                    ),
                    "country": normalize_country(raw.get("country")),
                    "audio_minutes": normalize_audio_minutes(raw.get("audio_minutes")),
                    "shelf_location": normalize_shelf_location(
                        raw.get("shelf_location")
                    ),
                    "acquisition_source": normalize_acquisition_source(
                        raw.get("acquisition_source")
                    ),
                    "acquired_at": normalize_acquired_at(raw.get("acquired_at")),
                    "purchase_price": normalize_purchase_price(
                        raw.get("purchase_price")
                    ),
                    "recommended_by": normalize_recommended_by(
                        raw.get("recommended_by")
                    ),
                    "copy_condition": normalize_copy_condition(
                        raw.get("copy_condition")
                    ),
                    "inventory_status": normalize_inventory_status(
                        raw.get("inventory_status")
                    ),
                    "last_verified_at": normalize_last_verified_at(
                        raw.get("last_verified_at")
                    ),
                    "active_loan": active_loans_by_read_id.get(read_id),
                    "awards": awards_by_read_id.get(read_id, []),
                    "content_warnings": _normalize_content_warnings_note(
                        raw.get("content_warnings")
                    ),
                    "page_count": parse_page_count(raw.get("page_count")),
                    "genres": verified_genres,
                    "cover_url": verified_cover_url,
                    "series_label": series_meta.series_label,
                    "series_name": series_meta.series_name,
                    "series_volume": series_meta.series_volume,
                    "series_key": series_key,
                    "completions": completions_by_read_id.get(read_id, []),
                    "quotes": quotes_by_read_id.get(read_id, []),
                    "quote_count": len(quotes_by_read_id.get(read_id, [])),
                    "rank_score": best_score,
                    "algorithm_score": None,
                    "algorithm_explanation": [],
                    "metadata_confidence": None,
                }
            )
    return items


@app.get("/api/reading-history/started-series")
def reading_history_started_series():
    """Return a grouped read-only overview of started series across reads and unread candidates."""
    with connect() as connection:
        raw_reads = [
            dict(item)
            for item in connection.execute(
                "SELECT id,title,author,rating,read_at,isbn,source,created_at,"
                "openlibrary_work_id,additional_authors,review,"
                "exclude_from_recommendations,tags FROM reads "
                "WHERE COALESCE(exclude_from_recommendations, 0) = 0 "
                f"ORDER BY {READS_RECENT_ORDER_SQL}"
            ).fetchall()
        ]
        if not raw_reads:
            return []

        muted_series = muted_series_list(connection=connection)
        started_series = StartedSeriesIndex.from_reads(
            raw_reads, muted_series=muted_series
        )
        if not started_series.entries:
            return []

        read_counts: dict[str, int] = {}
        author_counts: dict[str, dict[str, int]] = {}
        for raw in raw_reads:
            meta = derive_series_metadata(raw.get("title"))
            if not meta.series_name:
                continue
            series_key = canonical_series_key(
                meta.series_name, series_label=meta.series_label
            )
            if not series_key or series_key not in started_series.entries:
                continue
            read_counts[series_key] = read_counts.get(series_key, 0) + 1
            author_text = str(raw.get("author") or "").strip()
            if author_text:
                counts_for_series = author_counts.setdefault(series_key, {})
                counts_for_series[author_text] = (
                    counts_for_series.get(author_text, 0) + 1
                )

        discover_rows = _recommendation_rows(
            connection,
            statuses=("recommended",),
            limit=None,
        )
        shortlist_rows = _recommendation_rows(
            connection,
            statuses=("saved", "imported"),
            limit=None,
            include_imported=True,
        )
        all_candidates = [*discover_rows, *shortlist_rows]
        if all_candidates:
            _hydrate_recommendation_series_labels(
                all_candidates,
                connection=connection,
                started_series=started_series,
            )

        discover_counts: dict[str, int] = {}
        shortlist_counts: dict[str, int] = {}
        upcoming_counts: dict[str, int] = {}
        series_candidates: dict[str, list[tuple[int, dict[str, Any]]]] = {}
        seen_candidate_ids: set[int] = set()

        for bucket_rank, rows_list in ((1, discover_rows), (0, shortlist_rows)):
            is_shortlist = bucket_rank == 0
            for candidate in rows_list:
                cand_id = int(candidate["id"])
                if cand_id in seen_candidate_ids:
                    continue
                seen_candidate_ids.add(cand_id)
                if not candidate.get("series_continuation"):
                    continue
                cand_key = canonical_series_key(
                    candidate.get("series_name"),
                    series_label=candidate.get("series_label"),
                )
                if not cand_key or cand_key not in started_series.entries:
                    continue
                if is_shortlist:
                    shortlist_counts[cand_key] = shortlist_counts.get(cand_key, 0) + 1
                else:
                    discover_counts[cand_key] = discover_counts.get(cand_key, 0) + 1
                release_status = _classify_release_status(
                    candidate.get("release_date"),
                    candidate.get("date_kind"),
                    first_publication_year=candidate.get("first_publication_year"),
                )
                if release_status == "upcoming":
                    upcoming_counts[cand_key] = upcoming_counts.get(cand_key, 0) + 1
                series_candidates.setdefault(cand_key, []).append(
                    (bucket_rank, candidate)
                )

        results: list[dict[str, Any]] = []
        for series_key, entry in started_series.entries.items():
            counts_for_series = author_counts.get(series_key, {})
            primary_author = (
                max(counts_for_series.items(), key=lambda pair: pair[1])[0]
                if counts_for_series
                else ""
            )
            sorted_volumes = sorted(entry.volumes, key=_series_volume_sort_key)
            latest_volume = entry.latest_volume
            latest_key = (
                _series_volume_sort_key(latest_volume)
                if latest_volume is not None
                else None
            )

            next_title: str | None = None
            next_volume: str | None = None
            candidates_for_series = series_candidates.get(series_key, [])
            if candidates_for_series:
                higher_volume_candidates: list[
                    tuple[tuple[int, float, str], int, dict[str, Any]]
                ] = []
                any_volume_candidates: list[
                    tuple[tuple[int, float, str], int, dict[str, Any]]
                ] = []
                for bucket_rank, cand in candidates_for_series:
                    cand_vol = cand.get("series_volume")
                    if isinstance(cand_vol, str) and cand_vol.strip():
                        vol_key = _series_volume_sort_key(cand_vol.strip())
                        any_volume_candidates.append((vol_key, bucket_rank, cand))
                        if latest_key is None or vol_key > latest_key:
                            higher_volume_candidates.append(
                                (vol_key, bucket_rank, cand)
                            )
                if higher_volume_candidates:
                    higher_volume_candidates.sort(key=lambda item: (item[0], item[1]))
                    chosen = higher_volume_candidates[0][2]
                elif any_volume_candidates:
                    any_volume_candidates.sort(key=lambda item: (item[0], item[1]))
                    chosen = any_volume_candidates[0][2]
                else:
                    chosen = min(
                        candidates_for_series, key=lambda item: item[0]
                    )[1]
                next_title = str(chosen.get("title") or "").strip() or None
                raw_next_vol = chosen.get("series_volume")
                next_volume = (
                    str(raw_next_vol).strip() or None
                    if raw_next_vol is not None
                    else None
                )

            results.append(
                {
                    "series_key": series_key,
                    "display_name": entry.display_name,
                    "author": primary_author,
                    "read_volumes": sorted_volumes,
                    "latest_volume": latest_volume,
                    "read_count": read_counts.get(series_key, 0),
                    "discover_count": discover_counts.get(series_key, 0),
                    "shortlist_count": shortlist_counts.get(series_key, 0),
                    "upcoming_count": upcoming_counts.get(series_key, 0),
                    "next_candidate_title": next_title,
                    "next_candidate_volume": next_volume,
                }
            )
    return results


def _author_summary_candidate_payload(
    candidate: Mapping[str, Any],
    *,
    release_status: str | None,
) -> dict[str, Any]:
    raw_score = candidate.get("score")
    score = float(raw_score) if isinstance(raw_score, (int, float)) else None
    raw_year = candidate.get("first_publication_year")
    first_pub_year = int(raw_year) if isinstance(raw_year, int) else None
    return {
        "id": int(candidate["id"]),
        "title": str(candidate.get("title") or "").strip(),
        "author": str(candidate.get("author") or "").strip(),
        "status": str(candidate.get("status") or "").strip(),
        "release_date": candidate.get("release_date"),
        "date_kind": candidate.get("date_kind"),
        "first_publication_year": first_pub_year,
        "release_status": release_status,
        "series_label": candidate.get("series_label"),
        "series_name": candidate.get("series_name"),
        "series_volume": candidate.get("series_volume"),
        "series_continuation": bool(candidate.get("series_continuation")),
        "score": score,
        "cover_url": candidate.get("cover_url"),
        "source_name": candidate.get("source_name"),
        "recommendation_run_id": candidate.get("recommendation_run_id"),
    }


def _author_candidate_sort_key(
    indexed_item: tuple[int, dict[str, Any]],
) -> tuple[int, tuple[int, int, int], int]:
    idx, payload = indexed_item
    if payload.get("release_status") == "upcoming":
        parts = _parse_release_date_sort_parts(
            payload.get("release_date"),
            payload.get("date_kind"),
        )
        if parts is not None:
            year, month, day = parts
            return (0, (year, month or 13, day or 32), idx)
        return (0, (9999, 13, 32), idx)
    return (1, (9999, 13, 32), idx)


@app.get("/api/authors/summary")
def author_summary(
    author: str | None = None,
    key: str | None = None,
):
    """Return a read-only cross-bucket summary for a single canonical author."""
    raw_author = (author or "").strip()
    raw_key = (key or "").strip()
    if not raw_author and not raw_key:
        raise HTTPException(400, "Author name or key is required.")
    if len(raw_author) > 256 or len(raw_key) > 256:
        raise HTTPException(400, "Author query is too long.")

    normalized_entry = normalize_muted_author_entry(raw_author, key=raw_key)
    canonical_key = normalized_entry["key"] if normalized_entry else ""
    fallback_display_name = (
        normalized_entry["name"] if normalized_entry else (raw_author or raw_key)
    )

    match_keys: set[str] = set()
    if canonical_key:
        match_keys.add(canonical_key)
        folded_canon = _folded_author_match_key(canonical_key)
        if folded_canon:
            match_keys.add(folded_canon)
        canon_from_key = book_canonical_author_key(canonical_key)
        if canon_from_key:
            match_keys.add(canon_from_key)
    if raw_key:
        for candidate_key in book_author_identity_keys(raw_key):
            folded = _folded_author_match_key(candidate_key) or candidate_key
            if folded:
                match_keys.add(folded)
        canon_raw_key = book_canonical_author_key(raw_key)
        if canon_raw_key:
            folded_raw_key = _folded_author_match_key(canon_raw_key) or canon_raw_key
            if folded_raw_key:
                match_keys.add(folded_raw_key)
                if not canonical_key:
                    canonical_key = folded_raw_key

    if not canonical_key or not match_keys:
        raise HTTPException(400, "Valid author name or key is required.")

    with connect() as connection:
        followed_entries = followed_authors_list(connection=connection)
        muted_entries = muted_authors_list(connection=connection)
        matched_followed = next(
            (item for item in followed_entries if item["key"] in match_keys),
            None,
        )
        matched_muted = next(
            (item for item in muted_entries if item["key"] in match_keys),
            None,
        )

        all_reads = [
            dict(item)
            for item in connection.execute(
                "SELECT id,title,author,rating,read_at,isbn,source,created_at,"
                "openlibrary_work_id,additional_authors,review,"
                "exclude_from_recommendations,tags FROM reads "
                f"ORDER BY {READS_RECENT_ORDER_SQL}"
            ).fetchall()
        ]
        included_reads = [
            item
            for item in all_reads
            if not bool(item.get("exclude_from_recommendations"))
        ]
        muted_series = muted_series_list(connection=connection)
        started_series = (
            StartedSeriesIndex.from_reads(included_reads, muted_series=muted_series)
            if included_reads
            else None
        )

        display_name_counts: dict[str, int] = {}

        def _record_display_candidates(author_text: object, additional_text: object = None) -> None:
            for source_text in (author_text, additional_text):
                raw_text = str(source_text or "").strip()
                if not raw_text:
                    continue
                for k, label in book_author_display_map(raw_text).items():
                    folded = _folded_author_match_key(k) or k
                    if (folded in match_keys or k in match_keys) and label:
                        display_name_counts[label] = display_name_counts.get(label, 0) + 1

        read_items: list[dict[str, Any]] = []
        ratings: list[float] = []
        for raw_read in all_reads:
            if not ReadIdentityIndex.matches_author_keys(raw_read, match_keys):
                continue
            _record_display_candidates(
                raw_read.get("author"), raw_read.get("additional_authors")
            )
            meta = derive_series_metadata(raw_read.get("title"))
            raw_rating = raw_read.get("rating")
            rating = (
                float(raw_rating)
                if isinstance(raw_rating, (int, float)) and float(raw_rating) > 0
                else None
            )
            if rating is not None:
                ratings.append(rating)
            read_items.append(
                {
                    "id": int(raw_read["id"]),
                    "title": str(raw_read.get("title") or "").strip(),
                    "author": str(raw_read.get("author") or "").strip(),
                    "additional_authors": str(raw_read.get("additional_authors") or "").strip()
                    or None,
                    "rating": rating,
                    "read_at": raw_read.get("read_at"),
                    "series_label": meta.series_label,
                    "series_name": meta.series_name,
                    "series_volume": meta.series_volume,
                    "exclude_from_recommendations": bool(
                        raw_read.get("exclude_from_recommendations")
                    ),
                    "tags": parse_stored_personal_tags(raw_read.get("tags")),
                }
            )

        shortlist_rows = _recommendation_rows(
            connection,
            statuses=("saved", "imported"),
            limit=None,
            include_imported=True,
        )
        discover_rows = _recommendation_rows(
            connection,
            statuses=("recommended",),
            limit=None,
        )
        past_decision_rows = _recommendation_rows(
            connection,
            statuses=("rejected", "maybe_later", "dnf"),
            limit=None,
        )

        matched_by_bucket: dict[str, list[dict[str, Any]]] = {
            "shortlist": [],
            "discover": [],
            "past_decisions": [],
        }
        seen_candidate_ids: set[int] = set()
        for bucket_name, rows_list in (
            ("shortlist", shortlist_rows),
            ("discover", discover_rows),
            ("past_decisions", past_decision_rows),
        ):
            for candidate in rows_list:
                cand_id = int(candidate["id"])
                if cand_id in seen_candidate_ids:
                    continue
                if not ReadIdentityIndex.matches_author_keys(candidate, match_keys):
                    continue
                seen_candidate_ids.add(cand_id)
                _record_display_candidates(candidate.get("author"))
                matched_by_bucket[bucket_name].append(candidate)

        all_matched_candidates = [
            *matched_by_bucket["shortlist"],
            *matched_by_bucket["discover"],
            *matched_by_bucket["past_decisions"],
        ]
        if all_matched_candidates:
            _hydrate_recommendation_series_labels(
                all_matched_candidates,
                connection=connection,
                started_series=started_series,
            )

        upcoming_count = 0
        serialized_buckets: dict[str, list[dict[str, Any]]] = {
            "shortlist": [],
            "discover": [],
            "past_decisions": [],
        }
        for bucket_name in ("shortlist", "discover", "past_decisions"):
            bucket_items: list[dict[str, Any]] = []
            for candidate in matched_by_bucket[bucket_name]:
                release_status = _classify_release_status(
                    candidate.get("release_date"),
                    candidate.get("date_kind"),
                    first_publication_year=candidate.get("first_publication_year"),
                )
                if bucket_name in ("shortlist", "discover") and release_status == "upcoming":
                    upcoming_count += 1
                bucket_items.append(
                    _author_summary_candidate_payload(
                        candidate, release_status=release_status
                    )
                )
            if bucket_name in ("shortlist", "discover"):
                bucket_items = [
                    item
                    for _, item in sorted(
                        enumerate(bucket_items),
                        key=_author_candidate_sort_key,
                    )
                ]
            serialized_buckets[bucket_name] = bucket_items

        if matched_followed and matched_followed.get("name"):
            resolved_display_name = matched_followed["name"]
        elif matched_muted and matched_muted.get("name"):
            resolved_display_name = matched_muted["name"]
        elif display_name_counts:
            resolved_display_name = max(
                display_name_counts.items(),
                key=lambda pair: (pair[1], len(pair[0])),
            )[0]
        else:
            resolved_display_name = fallback_display_name

        average_rating = (
            round(sum(ratings) / len(ratings), 2) if ratings else None
        )

        return {
            "display_name": resolved_display_name,
            "canonical_key": canonical_key,
            "followed": matched_followed is not None,
            "muted": matched_muted is not None,
            "read_count": len(read_items),
            "average_rating": average_rating,
            "upcoming_count": upcoming_count,
            "counts": {
                "read": len(read_items),
                "shortlist": len(serialized_buckets["shortlist"]),
                "discover": len(serialized_buckets["discover"]),
                "past_decisions": len(serialized_buckets["past_decisions"]),
            },
            "read": read_items,
            "shortlist": serialized_buckets["shortlist"],
            "discover": serialized_buckets["discover"],
            "past_decisions": serialized_buckets["past_decisions"],
        }


@app.put("/api/reading-history/{read_id}/loan")
def upsert_reading_history_loan(read_id: int, payload: BookLoanIn):
    """Create or update the active loan on a read entry without rescoring."""
    if read_id <= 0:
        raise HTTPException(404, "Read entry not found")
    with transaction() as con:
        existing = con.execute(
            "SELECT id FROM reads WHERE id=?",
            (read_id,),
        ).fetchone()
        if not existing:
            raise HTTPException(404, "Read entry not found")
        loan = upsert_active_loan(
            con,
            read_id=read_id,
            direction=payload.direction,
            counterparty=payload.counterparty,
            loaned_at=payload.loaned_at,
            due_at=payload.due_at,
            note=payload.note or "",
            hold_status=payload.hold_status,
            queue_position=payload.queue_position,
            estimated_wait_days=payload.estimated_wait_days,
            pickup_expires_at=payload.pickup_expires_at,
        )
    return {
        "id": read_id,
        "active_loan": loan,
        "job_id": None,
    }


@app.post("/api/reading-history/{read_id}/loan/checkout")
def checkout_reading_history_hold(
    read_id: int,
    payload: BookHoldCheckoutIn | None = Body(default=None),
):
    """Convert an active library hold on a read entry into a borrowed loan."""
    if read_id <= 0:
        raise HTTPException(404, "Read entry not found")
    with transaction() as con:
        existing = con.execute(
            "SELECT id FROM reads WHERE id=?",
            (read_id,),
        ).fetchone()
        if not existing:
            raise HTTPException(404, "Read entry not found")
        loan = checkout_active_hold(
            con,
            read_id=read_id,
            loaned_at=payload.loaned_at if payload else None,
            due_at=payload.due_at if payload else None,
            note=payload.note if payload else None,
        )
        if loan is None:
            raise HTTPException(404, "No active library hold found for this read entry")
    return {
        "id": read_id,
        "active_loan": loan,
        "job_id": None,
    }


@app.post("/api/reading-history/{read_id}/loan/return")
def return_reading_history_loan(read_id: int):
    """Mark the active loan on a read entry as returned without rescoring."""
    if read_id <= 0:
        raise HTTPException(404, "Read entry not found")
    with transaction() as con:
        existing = con.execute(
            "SELECT id FROM reads WHERE id=?",
            (read_id,),
        ).fetchone()
        if not existing:
            raise HTTPException(404, "Read entry not found")
        returned_loan = mark_active_loan_returned(con, read_id=read_id)
        if returned_loan is None:
            raise HTTPException(404, "No active loan found for this read entry")
    return {
        "id": read_id,
        "active_loan": None,
        "returned_loan": returned_loan,
        "job_id": None,
    }


@app.get("/api/reading-history/{read_id}/awards")
def list_reading_history_awards(read_id: int):
    """List structured literary awards attached to a read entry."""
    if read_id <= 0:
        raise HTTPException(404, "Read entry not found")
    with connect() as con:
        existing = con.execute(
            "SELECT id FROM reads WHERE id=?",
            (read_id,),
        ).fetchone()
        if not existing:
            raise HTTPException(404, "Read entry not found")
        awards = list_book_awards(con, read_id=read_id)
    return {
        "id": read_id,
        "awards": awards,
    }


@app.post("/api/reading-history/{read_id}/awards")
def create_reading_history_award(read_id: int, payload: BookAwardIn):
    """Add a structured literary award to a read entry without rescoring."""
    if read_id <= 0:
        raise HTTPException(404, "Read entry not found")
    with transaction() as con:
        existing = con.execute(
            "SELECT id FROM reads WHERE id=?",
            (read_id,),
        ).fetchone()
        if not existing:
            raise HTTPException(404, "Read entry not found")
        award = create_book_award(
            con,
            read_id=read_id,
            award_name=payload.award_name,
            award_year=payload.award_year,
            honor_level=payload.honor_level,
            category=payload.category or "",
        )
        awards = list_book_awards(con, read_id=read_id)
    return {
        "id": read_id,
        "award": award,
        "awards": awards,
        "job_id": None,
    }


@app.put("/api/reading-history/{read_id}/awards/{award_id}")
def update_reading_history_award(read_id: int, award_id: int, payload: BookAwardIn):
    """Update an existing structured literary award on a read entry without rescoring."""
    if read_id <= 0:
        raise HTTPException(404, "Read entry not found")
    if award_id <= 0:
        raise HTTPException(404, "Award not found")
    with transaction() as con:
        existing = con.execute(
            "SELECT id FROM reads WHERE id=?",
            (read_id,),
        ).fetchone()
        if not existing:
            raise HTTPException(404, "Read entry not found")
        updated = update_book_award(
            con,
            award_id,
            read_id=read_id,
            award_name=payload.award_name,
            award_year=payload.award_year,
            honor_level=payload.honor_level,
            category=payload.category or "",
        )
        if updated is None:
            raise HTTPException(404, "Award not found")
        awards = list_book_awards(con, read_id=read_id)
    return {
        "id": read_id,
        "award": updated,
        "awards": awards,
        "job_id": None,
    }


@app.delete("/api/reading-history/{read_id}/awards/{award_id}")
def delete_reading_history_award(read_id: int, award_id: int):
    """Delete a structured literary award from a read entry without rescoring."""
    if read_id <= 0:
        raise HTTPException(404, "Read entry not found")
    if award_id <= 0:
        raise HTTPException(404, "Award not found")
    with transaction() as con:
        existing = con.execute(
            "SELECT id FROM reads WHERE id=?",
            (read_id,),
        ).fetchone()
        if not existing:
            raise HTTPException(404, "Read entry not found")
        deleted = delete_book_award(con, award_id, read_id=read_id)
        if not deleted:
            raise HTTPException(404, "Award not found")
        awards = list_book_awards(con, read_id=read_id)
    return {
        "id": read_id,
        "deleted_id": award_id,
        "awards": awards,
        "job_id": None,
    }


@app.put("/api/reading-history/{read_id}")
def update_reading_history_rating(read_id: int, payload: ReadingHistoryRatingIn):
    """Set, change, or clear rating, completion date, personal review, and/or personal tags on an existing read entry."""
    if read_id <= 0:
        raise HTTPException(404, "Read entry not found")
    rating_updated = "rating" in payload.model_fields_set
    read_at_updated = "read_at" in payload.model_fields_set
    review_updated = "review" in payload.model_fields_set
    review_dimensions_updated = "review_dimensions" in payload.model_fields_set
    exclude_updated = "exclude_from_recommendations" in payload.model_fields_set
    tags_updated = "tags" in payload.model_fields_set
    owned_updated = "owned" in payload.model_fields_set
    book_format_updated = "book_format" in payload.model_fields_set
    moods_updated = "moods" in payload.model_fields_set
    pace_updated = "pace" in payload.model_fields_set
    narrator_updated = "narrator" in payload.model_fields_set
    translator_updated = "translator" in payload.model_fields_set
    original_language_updated = "original_language" in payload.model_fields_set
    country_updated = "country" in payload.model_fields_set
    audio_minutes_updated = "audio_minutes" in payload.model_fields_set
    content_warnings_updated = "content_warnings" in payload.model_fields_set
    shelf_location_updated = "shelf_location" in payload.model_fields_set
    acquisition_source_updated = "acquisition_source" in payload.model_fields_set
    acquired_at_updated = "acquired_at" in payload.model_fields_set
    purchase_price_updated = "purchase_price" in payload.model_fields_set
    recommended_by_updated = "recommended_by" in payload.model_fields_set
    copy_condition_updated = "copy_condition" in payload.model_fields_set
    inventory_status_updated = "inventory_status" in payload.model_fields_set
    last_verified_at_updated = "last_verified_at" in payload.model_fields_set
    affects_scoring = rating_updated or read_at_updated or exclude_updated
    normalized_read_at = (
        _normalize_read_at_input(payload.read_at, payload.timezone)
        if read_at_updated
        else None
    )
    with transaction() as con:
        existing = con.execute(
            "SELECT * FROM reads WHERE id=?",
            (read_id,),
        ).fetchone()
        if not existing:
            raise HTTPException(404, "Read entry not found")
        old_earliest_read_at = resolve_earliest_read_at(
            dict(existing), fetch_earliest_read_at_map(con, [read_id])
        )
        new_rating = payload.rating if rating_updated else existing["rating"]
        new_read_at = normalized_read_at if read_at_updated else existing["read_at"]
        new_review = (payload.review or "") if review_updated else str(existing["review"] or "")
        new_review_dimensions = (
            dict(payload.review_dimensions or {})
            if review_dimensions_updated
            else parse_stored_review_dimensions(existing["review_dimensions"])
        )
        new_review_dimensions_json = serialize_review_dimensions_for_storage(
            new_review_dimensions
        )
        new_exclude = (
            int(bool(payload.exclude_from_recommendations))
            if exclude_updated
            else int(bool(existing["exclude_from_recommendations"]))
        )
        new_tags = (
            list(payload.tags or [])
            if tags_updated
            else normalize_personal_tags(_parse_json_list(existing["tags"]))
        )
        new_tags_json = json.dumps(new_tags, ensure_ascii=False)
        new_owned = (
            int(bool(payload.owned))
            if owned_updated
            else int(bool(existing["owned"]))
        )
        new_book_format = (
            payload.book_format
            if book_format_updated
            else normalize_book_format(existing["book_format"])
        )
        new_narrator = (
            payload.narrator
            if narrator_updated
            else normalize_contributor_credit(existing["narrator"])
        )
        new_translator = (
            payload.translator
            if translator_updated
            else normalize_contributor_credit(existing["translator"])
        )
        new_original_language = (
            payload.original_language
            if original_language_updated
            else normalize_original_language(existing["original_language"])
        )
        new_country = (
            payload.country
            if country_updated
            else normalize_country(existing["country"])
        )
        new_audio_minutes = (
            payload.audio_minutes
            if audio_minutes_updated
            else normalize_audio_minutes(existing["audio_minutes"])
        )
        new_content_warnings = (
            payload.content_warnings
            if content_warnings_updated
            else _normalize_content_warnings_note(existing["content_warnings"])
        )
        new_shelf_location = (
            payload.shelf_location
            if shelf_location_updated
            else normalize_shelf_location(existing["shelf_location"])
        )
        new_acquisition_source = (
            payload.acquisition_source
            if acquisition_source_updated
            else normalize_acquisition_source(existing["acquisition_source"])
        )
        new_acquired_at = (
            payload.acquired_at
            if acquired_at_updated
            else normalize_acquired_at(existing["acquired_at"])
        )
        new_purchase_price = (
            payload.purchase_price
            if purchase_price_updated
            else normalize_purchase_price(existing["purchase_price"])
        )
        new_recommended_by = (
            payload.recommended_by
            if recommended_by_updated
            else normalize_recommended_by(existing["recommended_by"])
        )
        new_copy_condition = (
            payload.copy_condition
            if copy_condition_updated
            else normalize_copy_condition(existing["copy_condition"])
        )
        new_inventory_status = (
            payload.inventory_status
            if inventory_status_updated
            else normalize_inventory_status(existing["inventory_status"])
        )
        new_last_verified_at = (
            payload.last_verified_at
            if last_verified_at_updated
            else normalize_last_verified_at(existing["last_verified_at"])
        )
        new_moods = (
            list(payload.moods or [])
            if moods_updated
            else parse_stored_moods(existing["moods"])
        )
        new_moods_json = serialize_moods_for_storage(new_moods)
        new_pace = (
            payload.pace
            if pace_updated
            else normalize_pace(existing["pace"])
        )
        new_source = str(existing["source"] or "manual")
        if new_source == "demo":
            new_source = "manual_history"
        elif read_at_updated and new_read_at is None and new_source == "manual":
            new_source = "manual_history"
        con.execute(
            "UPDATE reads SET rating=?, read_at=?, source=?, review=?, review_dimensions=?, "
            "exclude_from_recommendations=?, tags=?, owned=?, book_format=?, "
            "narrator=?, translator=?, original_language=?, country=?, audio_minutes=?, content_warnings=?, shelf_location=?, acquisition_source=?, "
            "acquired_at=?, purchase_price=?, recommended_by=?, copy_condition=?, inventory_status=?, last_verified_at=?, moods=?, pace=? WHERE id=?",
            (
                new_rating,
                new_read_at,
                new_source,
                new_review,
                new_review_dimensions_json,
                new_exclude,
                new_tags_json,
                new_owned,
                new_book_format,
                new_narrator,
                new_translator,
                new_original_language,
                new_country,
                new_audio_minutes,
                new_content_warnings,
                new_shelf_location,
                new_acquisition_source,
                new_acquired_at,
                new_purchase_price,
                new_recommended_by,
                new_copy_condition,
                new_inventory_status,
                new_last_verified_at,
                new_moods_json,
                new_pace,
                read_id,
            ),
        )
        if rating_updated or read_at_updated or review_updated:
            sync_latest_completion_from_read(
                con,
                read_id,
                read_at=new_read_at,
                rating=new_rating,
                review=new_review,
                source=new_source,
                read_at_updated=read_at_updated,
                rating_updated=rating_updated,
                review_updated=review_updated,
            )
            sync_read_from_completions(con, read_id)
        updated = dict(
            con.execute(
                "SELECT * FROM reads WHERE id=?",
                (read_id,),
            ).fetchone()
        )
        completions = fetch_read_completions_map(con, [read_id]).get(read_id, [])
        new_earliest_read_at = resolve_earliest_read_at(
            updated, earliest_completion_read_at_map(completions)
        )
        earliest_read_at_changed = new_earliest_read_at != old_earliest_read_at
        reconcile_read_at_updated = earliest_read_at_changed or (
            read_at_updated
            and new_earliest_read_at == updated.get("read_at")
            and old_earliest_read_at == existing["read_at"]
        )
        if rating_updated or reconcile_read_at_updated:
            try:
                reconcile_read_outcomes_in_connection(
                    con,
                    updated,
                    read_at_updated=reconcile_read_at_updated,
                    rating_updated=rating_updated,
                    read_timezone=validated_iana_timezone(payload.timezone),
                )
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc
        excluded_now = (
            not bool(existing["exclude_from_recommendations"])
            and bool(updated.get("exclude_from_recommendations"))
        )
        rating_changed = updated.get("rating") != existing["rating"]
        if excluded_now or rating_changed:
            active_reads = [
                dict(row)
                for row in con.execute(
                    "SELECT title, author, rating, exclude_from_recommendations "
                    "FROM reads WHERE COALESCE(exclude_from_recommendations, 0) = 0"
                ).fetchall()
            ]
            _scrub_deleted_read_explanations_in_connection(con, updated, active_reads)
    if affects_scoring:
        clear_llm_rerank_cache(current_profile_id() or "legacy")
        job_id = enqueue_followup_job("score")
    else:
        job_id = None
    return {
        **_serialize_reading_history_read_row(updated, completions),
        "job_id": job_id,
    }


def _apply_bulk_personal_tag_delta(
    current_tags: list[str],
    *,
    add_tags: list[str],
    remove_tags: list[str],
) -> tuple[list[str], list[str]]:
    """Apply remove_tags then add_tags as set deltas against current_tags within MAX_PERSONAL_TAGS."""
    working = normalize_personal_tags(current_tags)
    for raw_remove in remove_tags:
        working, _ = remove_personal_tag(working, raw_remove)
    existing_keys = {tag.casefold() for tag in working}
    capped: list[str] = []
    for raw_add in add_tags:
        cleaned = normalize_single_personal_tag(raw_add)
        if not cleaned:
            continue
        if len(cleaned) > MAX_PERSONAL_TAG_LENGTH:
            cleaned = cleaned[:MAX_PERSONAL_TAG_LENGTH].rstrip()
            if not cleaned:
                continue
        key = cleaned.casefold()
        if key in existing_keys:
            continue
        if len(working) >= MAX_PERSONAL_TAGS:
            capped.append(cleaned)
            continue
        existing_keys.add(key)
        working.append(cleaned)
    return normalize_personal_tags(working), capped


@app.post("/api/reading-history/bulk-edit")
def bulk_edit_reading_history(payload: BulkReadingHistoryEditIn):
    """Atomically edit personal tags and/or recommendation exclusion across up to 100 reads."""
    restore_map: dict[int, BulkReadingHistoryRestoreItemIn] = {}
    if payload.restore_items is not None:
        for item in payload.restore_items:
            restore_map[item.id] = item
        ids = list(restore_map.keys())
    else:
        ids = list(dict.fromkeys(payload.ids))

    items_out: list[dict[str, Any]] = []
    updated_count = 0
    capped_count = 0
    exclusion_changed_count = 0

    with transaction() as con:
        placeholders = ",".join("?" for _ in ids)
        rows = con.execute(
            f"SELECT id, title, author, source, tags, exclude_from_recommendations, original_language, country FROM reads WHERE id IN ({placeholders})",
            ids,
        ).fetchall()
        rows_by_id = {int(item["id"]): item for item in rows}
        found_ids = [read_id for read_id in ids if read_id in rows_by_id]
        newly_excluded_reads: list[dict[str, Any]] = []
        bulk_original_language_set = "original_language" in payload.model_fields_set
        bulk_country_set = "country" in payload.model_fields_set

        for read_id in found_ids:
            item = rows_by_id[read_id]
            previous_tags = parse_stored_personal_tags(item["tags"])
            previous_excluded = bool(item["exclude_from_recommendations"])
            previous_source = str(item["source"] or "manual")
            previous_original_language = normalize_original_language(
                item["original_language"]
            )
            previous_country = normalize_country(item["country"])

            capped_tags: list[str] = []
            if restore_map:
                restore_item = restore_map[read_id]
                next_tags = (
                    normalize_personal_tags(restore_item.tags)
                    if restore_item.tags is not None
                    else list(previous_tags)
                )
                next_excluded = (
                    bool(restore_item.exclude_from_recommendations)
                    if restore_item.exclude_from_recommendations is not None
                    else previous_excluded
                )
                next_original_language = (
                    restore_item.original_language
                    if "original_language" in restore_item.model_fields_set
                    else previous_original_language
                )
                next_country = (
                    restore_item.country
                    if "country" in restore_item.model_fields_set
                    else previous_country
                )
            else:
                next_tags, capped_tags = _apply_bulk_personal_tag_delta(
                    previous_tags,
                    add_tags=payload.add_tags,
                    remove_tags=payload.remove_tags,
                )
                next_excluded = (
                    bool(payload.exclude_from_recommendations)
                    if payload.exclude_from_recommendations is not None
                    else previous_excluded
                )
                next_original_language = (
                    payload.original_language
                    if bulk_original_language_set
                    else previous_original_language
                )
                next_country = (
                    payload.country
                    if bulk_country_set
                    else previous_country
                )

            tags_changed = next_tags != previous_tags
            exclusion_changed = next_excluded != previous_excluded
            original_language_changed = (
                next_original_language != previous_original_language
            )
            country_changed = next_country != previous_country
            any_changed = (
                tags_changed
                or exclusion_changed
                or original_language_changed
                or country_changed
            )
            next_source = previous_source
            if exclusion_changed and next_source == "demo":
                next_source = "manual_history"

            if any_changed:
                con.execute(
                    "UPDATE reads SET source=?, exclude_from_recommendations=?, tags=?, original_language=?, country=? WHERE id=?",
                    (
                        next_source,
                        int(next_excluded),
                        json.dumps(next_tags, ensure_ascii=False),
                        next_original_language,
                        next_country,
                        read_id,
                    ),
                )
                updated_count += 1
            if exclusion_changed:
                exclusion_changed_count += 1
                if not previous_excluded and next_excluded:
                    newly_excluded_reads.append(
                        {
                            "title": item["title"],
                            "author": item["author"],
                        }
                    )
            if capped_tags:
                capped_count += 1

            items_out.append(
                {
                    "id": read_id,
                    "tags": next_tags,
                    "previous_tags": previous_tags,
                    "exclude_from_recommendations": next_excluded,
                    "previous_excluded": previous_excluded,
                    "original_language": next_original_language,
                    "previous_original_language": previous_original_language,
                    "country": next_country,
                    "previous_country": previous_country,
                    "source": next_source,
                    "changed": any_changed,
                    "capped_tags": capped_tags,
                }
            )

        if newly_excluded_reads:
            active_reads = [
                dict(active_row)
                for active_row in con.execute(
                    "SELECT title, author, rating, exclude_from_recommendations "
                    "FROM reads WHERE COALESCE(exclude_from_recommendations, 0) = 0"
                ).fetchall()
            ]
            for excluded_read in newly_excluded_reads:
                _scrub_deleted_read_explanations_in_connection(
                    con, excluded_read, active_reads
                )

    if exclusion_changed_count > 0:
        clear_llm_rerank_cache(current_profile_id() or "legacy")
        job_id: str | None = enqueue_followup_job("score")
    else:
        job_id = None

    return {
        "updated": updated_count,
        "skipped": len(ids) - len(found_ids),
        "capped_count": capped_count,
        "exclusion_changed_count": exclusion_changed_count,
        "items": items_out,
        "job_id": job_id,
    }


@app.get("/api/reading-history/duplicates")
def list_reading_history_duplicates(include_dismissed: bool = Query(default=False)):
    """Scan Reading History for candidate duplicate clusters."""
    with connect() as con:
        return scan_reading_history_duplicates(
            con,
            include_dismissed=include_dismissed,
        )


@app.post("/api/reading-history/duplicates/dismiss")
def dismiss_reading_history_duplicate_pair(payload: DuplicateDismissIn):
    """Persist a dismissed candidate duplicate pair so it does not reappear on future scans."""
    try:
        with transaction() as con:
            dismissed_pairs_count = dismiss_duplicate_pairs(con, payload.read_ids)
    except DuplicateMergeError as exc:
        raise HTTPException(exc.status_code, exc.message) from exc
    return {
        "dismissed": True,
        "dismissed_pairs_count": dismissed_pairs_count,
    }


@app.post("/api/reading-history/merge")
def merge_reading_history(payload: ReadingHistoryMergeIn):
    """Atomically merge one or more duplicate reads into a chosen keeper read."""
    override_fields = (
        "title",
        "author",
        "rating",
        "review",
        "review_dimensions",
        "page_count",
        "isbn",
        "book_format",
        "moods",
        "pace",
        "owned",
        "exclude_from_recommendations",
        "content_warnings",
        "narrator",
        "translator",
        "audio_minutes",
    )
    overrides: dict[str, Any] = {
        field: getattr(payload, field)
        for field in override_fields
        if field in payload.model_fields_set
    }
    try:
        with transaction() as con:
            result = merge_reading_history_entries(
                con,
                keeper_id=payload.keeper_id,
                absorbed_ids=payload.absorbed_ids,
                overrides=overrides,
            )
            active_reads = [
                dict(row)
                for row in con.execute(
                    "SELECT title, author, rating, exclude_from_recommendations "
                    "FROM reads WHERE COALESCE(exclude_from_recommendations, 0) = 0"
                ).fetchall()
            ]
            seen_scrub_targets: set[tuple[str, str]] = set()
            for scrub_read in (*result["pre_merge_reads"], result["keeper_row"]):
                target_key = (
                    str(scrub_read.get("title") or ""),
                    str(scrub_read.get("author") or ""),
                )
                if target_key in seen_scrub_targets:
                    continue
                seen_scrub_targets.add(target_key)
                _scrub_deleted_read_explanations_in_connection(
                    con, scrub_read, active_reads
                )
    except DuplicateMergeError as exc:
        raise HTTPException(exc.status_code, exc.message) from exc

    clear_llm_rerank_cache(current_profile_id() or "legacy")
    job_id = enqueue_followup_job("score")
    return {
        "merged": _serialize_reading_history_read_row(
            result["keeper_row"],
            result["completions"],
        ),
        "absorbed_ids": result["absorbed_ids"],
        "summary": result["summary"],
        "job_id": job_id,
    }


def _serialize_reading_history_read_row(
    updated: dict[str, Any],
    completions: list[dict[str, Any]],
) -> dict[str, Any]:
    raw_rating = updated.get("rating")
    normalized_rating = (
        int(raw_rating)
        if raw_rating is not None and float(raw_rating).is_integer()
        else raw_rating
    )
    return {
        "id": int(updated["id"]),
        "title": updated["title"],
        "author": updated["author"],
        "additional_authors": str(updated.get("additional_authors") or ""),
        "isbn": str(updated.get("isbn") or "").strip() or None,
        "rating": normalized_rating,
        "read_at": updated.get("read_at"),
        "source": updated.get("source") or "",
        "created_at": updated.get("created_at"),
        "review": str(updated.get("review") or ""),
        "review_dimensions": parse_stored_review_dimensions(
            updated.get("review_dimensions")
        ),
        "exclude_from_recommendations": bool(
            updated.get("exclude_from_recommendations")
        ),
        "tags": normalize_personal_tags(_parse_json_list(updated.get("tags"))),
        "owned": bool(updated.get("owned")),
        "book_format": normalize_book_format(updated.get("book_format")),
        "moods": parse_stored_moods(updated.get("moods")),
        "pace": normalize_pace(updated.get("pace")),
        "narrator": normalize_contributor_credit(updated.get("narrator")),
        "translator": normalize_contributor_credit(updated.get("translator")),
        "original_language": normalize_original_language(
            updated.get("original_language")
        ),
        "country": normalize_country(updated.get("country")),
        "audio_minutes": normalize_audio_minutes(updated.get("audio_minutes")),
        "shelf_location": normalize_shelf_location(updated.get("shelf_location")),
        "acquisition_source": normalize_acquisition_source(
            updated.get("acquisition_source")
        ),
        "acquired_at": normalize_acquired_at(updated.get("acquired_at")),
        "purchase_price": normalize_purchase_price(updated.get("purchase_price")),
        "recommended_by": normalize_recommended_by(updated.get("recommended_by")),
        "copy_condition": normalize_copy_condition(updated.get("copy_condition")),
        "inventory_status": normalize_inventory_status(updated.get("inventory_status")),
        "last_verified_at": normalize_last_verified_at(updated.get("last_verified_at")),
        "content_warnings": _normalize_content_warnings_note(
            updated.get("content_warnings")
        ),
        "completions": completions,
    }


@app.put("/api/reading-history/{read_id}/content-warnings")
def update_reading_history_content_warnings(
    read_id: int, payload: ContentWarningsNoteIn
):
    """Save or clear a private personal content warning note on an existing read entry."""
    if read_id <= 0:
        raise HTTPException(404, "Read entry not found")
    normalized_note = payload.content_warnings
    with transaction() as con:
        existing = con.execute(
            "SELECT id FROM reads WHERE id=?",
            (read_id,),
        ).fetchone()
        if not existing:
            raise HTTPException(404, "Read entry not found")
        con.execute(
            "UPDATE reads SET content_warnings=? WHERE id=?",
            (normalized_note, read_id),
        )
    return {
        "id": read_id,
        "content_warnings": normalized_note,
        "job_id": None,
    }


@app.post("/api/reading-history/{read_id}/completions", status_code=201)
def create_reading_history_completion(read_id: int, payload: ReadCompletionCreateIn):
    """Record a new readthrough completion for an existing book in reading history."""
    if read_id <= 0:
        raise HTTPException(404, "Read entry not found")
    normalized_read_at = (
        _normalize_read_at_input(payload.read_at, payload.timezone)
        if payload.read_at is not None
        else None
    )
    normalized_review = payload.review or ""
    with transaction() as con:
        existing = con.execute(
            "SELECT * FROM reads WHERE id=?",
            (read_id,),
        ).fetchone()
        if not existing:
            raise HTTPException(404, "Read entry not found")
        old_read_at = existing["read_at"]
        old_rating = existing["rating"]
        old_earliest_read_at = resolve_earliest_read_at(
            dict(existing), fetch_earliest_read_at_map(con, [read_id])
        )
        cursor = con.execute(
            "INSERT INTO read_completions (read_id, read_at, rating, review, source) "
            "VALUES (?, ?, ?, ?, ?)",
            (read_id, normalized_read_at, payload.rating, normalized_review, "manual"),
        )
        completion_id = int(cursor.lastrowid or 0)
        sync_read_from_completions(con, read_id)
        updated = dict(
            con.execute(
                "SELECT * FROM reads WHERE id=?",
                (read_id,),
            ).fetchone()
        )
        created_row = dict(
            con.execute(
                "SELECT id, read_id, read_at, rating, review, source, created_at "
                "FROM read_completions WHERE id=?",
                (completion_id,),
            ).fetchone()
        )
        completions = fetch_read_completions_map(con, [read_id]).get(read_id, [])
        new_earliest_read_at = resolve_earliest_read_at(
            updated, earliest_completion_read_at_map(completions)
        )
        read_at_changed = updated.get("read_at") != old_read_at
        earliest_read_at_changed = new_earliest_read_at != old_earliest_read_at
        rating_changed = updated.get("rating") != old_rating
        if earliest_read_at_changed or rating_changed:
            try:
                reconcile_read_outcomes_in_connection(
                    con,
                    updated,
                    read_at_updated=earliest_read_at_changed,
                    rating_updated=rating_changed,
                    read_timezone=validated_iana_timezone(payload.timezone),
                )
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc
    if read_at_changed or rating_changed:
        clear_llm_rerank_cache(current_profile_id() or "legacy")
        job_id = enqueue_followup_job("score")
    else:
        job_id = None
    return {
        "completion": serialize_read_completion(created_row),
        "item": _serialize_reading_history_read_row(updated, completions),
        "job_id": job_id,
    }


@app.put("/api/reading-history/{read_id}/completions/{completion_id}")
def update_reading_history_completion(
    read_id: int,
    completion_id: int,
    payload: ReadCompletionUpdateIn,
):
    """Edit an individual readthrough completion and re-sync parent book fields."""
    if read_id <= 0 or completion_id <= 0:
        raise HTTPException(404, "Completion entry not found")
    read_at_updated = "read_at" in payload.model_fields_set
    rating_updated = "rating" in payload.model_fields_set
    review_updated = "review" in payload.model_fields_set
    normalized_read_at = (
        _normalize_read_at_input(payload.read_at, payload.timezone)
        if read_at_updated
        else None
    )
    with transaction() as con:
        existing_read = con.execute(
            "SELECT * FROM reads WHERE id=?",
            (read_id,),
        ).fetchone()
        if not existing_read:
            raise HTTPException(404, "Read entry not found")
        existing_completion = con.execute(
            "SELECT id, read_id, read_at, rating, review, source, created_at "
            "FROM read_completions WHERE id=? AND read_id=?",
            (completion_id, read_id),
        ).fetchone()
        if not existing_completion:
            raise HTTPException(404, "Completion entry not found")
        old_read_at = existing_read["read_at"]
        old_rating = existing_read["rating"]
        old_earliest_read_at = resolve_earliest_read_at(
            dict(existing_read), fetch_earliest_read_at_map(con, [read_id])
        )
        next_read_at = (
            normalized_read_at if read_at_updated else existing_completion["read_at"]
        )
        next_rating = (
            payload.rating if rating_updated else existing_completion["rating"]
        )
        next_review = (
            (payload.review or "")
            if review_updated
            else str(existing_completion["review"] or "")
        )
        con.execute(
            "UPDATE read_completions SET read_at=?, rating=?, review=? WHERE id=? AND read_id=?",
            (next_read_at, next_rating, next_review, completion_id, read_id),
        )
        sync_read_from_completions(con, read_id)
        updated = dict(
            con.execute(
                "SELECT * FROM reads WHERE id=?",
                (read_id,),
            ).fetchone()
        )
        updated_completion_row = dict(
            con.execute(
                "SELECT id, read_id, read_at, rating, review, source, created_at "
                "FROM read_completions WHERE id=?",
                (completion_id,),
            ).fetchone()
        )
        completions = fetch_read_completions_map(con, [read_id]).get(read_id, [])
        new_earliest_read_at = resolve_earliest_read_at(
            updated, earliest_completion_read_at_map(completions)
        )
        read_at_changed = updated.get("read_at") != old_read_at
        earliest_read_at_changed = new_earliest_read_at != old_earliest_read_at
        rating_changed = updated.get("rating") != old_rating
        if earliest_read_at_changed or rating_changed:
            try:
                reconcile_read_outcomes_in_connection(
                    con,
                    updated,
                    read_at_updated=earliest_read_at_changed,
                    rating_updated=rating_changed,
                    read_timezone=validated_iana_timezone(payload.timezone),
                )
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc
    if read_at_changed or rating_changed:
        clear_llm_rerank_cache(current_profile_id() or "legacy")
        job_id = enqueue_followup_job("score")
    else:
        job_id = None
    return {
        "completion": serialize_read_completion(updated_completion_row),
        "item": _serialize_reading_history_read_row(updated, completions),
        "job_id": job_id,
    }


@app.delete("/api/reading-history/{read_id}/completions/{completion_id}")
def delete_reading_history_completion(read_id: int, completion_id: int):
    """Delete an individual readthrough completion and recalculate parent fields."""
    if read_id <= 0 or completion_id <= 0:
        raise HTTPException(404, "Completion entry not found")
    with transaction() as con:
        existing_read = con.execute(
            "SELECT * FROM reads WHERE id=?",
            (read_id,),
        ).fetchone()
        if not existing_read:
            raise HTTPException(404, "Read entry not found")
        existing_completion = con.execute(
            "SELECT id FROM read_completions WHERE id=? AND read_id=?",
            (completion_id, read_id),
        ).fetchone()
        if not existing_completion:
            raise HTTPException(404, "Completion entry not found")
        count_row = con.execute(
            "SELECT COUNT(*) AS count FROM read_completions WHERE read_id=?",
            (read_id,),
        ).fetchone()
        if int(count_row["count"]) <= 1:
            raise HTTPException(
                400,
                "Cannot delete the only readthrough for this book. Remove the book from reading history instead.",
            )
        old_read_at = existing_read["read_at"]
        old_rating = existing_read["rating"]
        old_earliest_read_at = resolve_earliest_read_at(
            dict(existing_read), fetch_earliest_read_at_map(con, [read_id])
        )
        con.execute(
            "DELETE FROM read_completions WHERE id=? AND read_id=?",
            (completion_id, read_id),
        )
        sync_read_from_completions(con, read_id)
        updated = dict(
            con.execute(
                "SELECT * FROM reads WHERE id=?",
                (read_id,),
            ).fetchone()
        )
        completions = fetch_read_completions_map(con, [read_id]).get(read_id, [])
        new_earliest_read_at = resolve_earliest_read_at(
            updated, earliest_completion_read_at_map(completions)
        )
        read_at_changed = updated.get("read_at") != old_read_at
        earliest_read_at_changed = new_earliest_read_at != old_earliest_read_at
        rating_changed = updated.get("rating") != old_rating
        if earliest_read_at_changed or rating_changed:
            reconcile_read_outcomes_in_connection(
                con,
                updated,
                read_at_updated=earliest_read_at_changed,
                rating_updated=rating_changed,
            )
    if read_at_changed or rating_changed:
        clear_llm_rerank_cache(current_profile_id() or "legacy")
        job_id = enqueue_followup_job("score")
    else:
        job_id = None
    return {
        "deleted_id": completion_id,
        "item": _serialize_reading_history_read_row(updated, completions),
        "job_id": job_id,
    }


@app.get("/api/reading-history/{read_id}/quotes")
def list_reading_history_quotes(read_id: int):
    """Return all saved quotes for a book in reading history, ordered newest first."""
    if read_id <= 0:
        raise HTTPException(404, "Read entry not found")
    with connect() as con:
        existing = con.execute(
            "SELECT id FROM reads WHERE id=?",
            (read_id,),
        ).fetchone()
        if not existing:
            raise HTTPException(404, "Read entry not found")
        quotes = fetch_book_quotes_map(con, [read_id]).get(read_id, [])
    return {
        "quotes": quotes,
        "quote_count": len(quotes),
    }


@app.post("/api/reading-history/{read_id}/quotes", status_code=201)
def create_reading_history_quote(read_id: int, payload: BookQuoteCreateIn):
    """Save a new quote with optional location and note for a book in reading history."""
    if read_id <= 0:
        raise HTTPException(404, "Read entry not found")
    try:
        quote_text = validate_quote_text(payload.quote_text)
        note = validate_quote_note(payload.note)
        location_type, location_value = validate_quote_location(
            payload.location_type,
            payload.location_value,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    with transaction() as con:
        existing = con.execute(
            "SELECT id FROM reads WHERE id=?",
            (read_id,),
        ).fetchone()
        if not existing:
            raise HTTPException(404, "Read entry not found")
        cursor = con.execute(
            "INSERT INTO book_quotes (read_id, quote_text, location_type, location_value, note) "
            "VALUES (?, ?, ?, ?, ?)",
            (read_id, quote_text, location_type, location_value, note),
        )
        quote_id = int(cursor.lastrowid or 0)
        created_row = dict(
            con.execute(
                "SELECT id, read_id, quote_text, location_type, location_value, "
                "note, created_at, updated_at, last_surfaced_at "
                "FROM book_quotes WHERE id=?",
                (quote_id,),
            ).fetchone()
        )
        quotes = fetch_book_quotes_map(con, [read_id]).get(read_id, [])
    return {
        "quote": serialize_book_quote(created_row),
        "quotes": quotes,
        "quote_count": len(quotes),
    }


@app.put("/api/reading-history/{read_id}/quotes/{quote_id}")
def update_reading_history_quote(
    read_id: int,
    quote_id: int,
    payload: BookQuoteUpdateIn,
):
    """Update an existing saved quote for a book in reading history."""
    if read_id <= 0 or quote_id <= 0:
        raise HTTPException(404, "Quote entry not found")

    fields_set = payload.model_fields_set
    quote_text_updated = "quote_text" in fields_set
    location_type_updated = "location_type" in fields_set
    location_value_updated = "location_value" in fields_set
    note_updated = "note" in fields_set
    if not (
        quote_text_updated
        or location_type_updated
        or location_value_updated
        or note_updated
    ):
        raise HTTPException(
            400,
            "Provide quote_text, location_type, location_value, or note to update.",
        )

    with transaction() as con:
        existing_read = con.execute(
            "SELECT id FROM reads WHERE id=?",
            (read_id,),
        ).fetchone()
        if not existing_read:
            raise HTTPException(404, "Read entry not found")
        existing_quote = con.execute(
            "SELECT id, read_id, quote_text, location_type, location_value, "
            "note, created_at, updated_at "
            "FROM book_quotes WHERE id=? AND read_id=?",
            (quote_id, read_id),
        ).fetchone()
        if not existing_quote:
            raise HTTPException(404, "Quote entry not found")

        try:
            next_quote_text = (
                validate_quote_text(payload.quote_text)
                if quote_text_updated
                else str(existing_quote["quote_text"])
            )
            next_note = (
                validate_quote_note(payload.note)
                if note_updated
                else str(existing_quote["note"] or "")
            )
            if location_type_updated or location_value_updated:
                raw_loc_type = (
                    payload.location_type
                    if location_type_updated
                    else existing_quote["location_type"]
                )
                if location_type_updated and not location_value_updated and (
                    raw_loc_type is None
                    or (isinstance(raw_loc_type, str) and not raw_loc_type.strip())
                ):
                    raw_loc_value = None
                else:
                    raw_loc_value = (
                        payload.location_value
                        if location_value_updated
                        else existing_quote["location_value"]
                    )
                next_loc_type, next_loc_value = validate_quote_location(
                    raw_loc_type,
                    raw_loc_value,
                )
            else:
                next_loc_type = existing_quote["location_type"]
                next_loc_value = existing_quote["location_value"]
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

        con.execute(
            "UPDATE book_quotes "
            "SET quote_text=?, location_type=?, location_value=?, note=?, "
            "updated_at=CURRENT_TIMESTAMP "
            "WHERE id=? AND read_id=?",
            (
                next_quote_text,
                next_loc_type,
                next_loc_value,
                next_note,
                quote_id,
                read_id,
            ),
        )
        updated_row = dict(
            con.execute(
                "SELECT id, read_id, quote_text, location_type, location_value, "
                "note, created_at, updated_at, last_surfaced_at "
                "FROM book_quotes WHERE id=?",
                (quote_id,),
            ).fetchone()
        )
        quotes = fetch_book_quotes_map(con, [read_id]).get(read_id, [])
    return {
        "quote": serialize_book_quote(updated_row),
        "quotes": quotes,
        "quote_count": len(quotes),
    }


@app.delete("/api/reading-history/{read_id}/quotes/{quote_id}")
def delete_reading_history_quote(read_id: int, quote_id: int):
    """Delete a saved quote from a book in reading history."""
    if read_id <= 0 or quote_id <= 0:
        raise HTTPException(404, "Quote entry not found")
    with transaction() as con:
        existing_read = con.execute(
            "SELECT id FROM reads WHERE id=?",
            (read_id,),
        ).fetchone()
        if not existing_read:
            raise HTTPException(404, "Read entry not found")
        existing_quote = con.execute(
            "SELECT id FROM book_quotes WHERE id=? AND read_id=?",
            (quote_id, read_id),
        ).fetchone()
        if not existing_quote:
            raise HTTPException(404, "Quote entry not found")
        con.execute(
            "DELETE FROM book_quotes WHERE id=? AND read_id=?",
            (quote_id, read_id),
        )
        quotes = fetch_book_quotes_map(con, [read_id]).get(read_id, [])
    return {
        "deleted_id": quote_id,
        "quotes": quotes,
        "quote_count": len(quotes),
    }


@app.get("/api/quotes")
def search_book_quotes(
    q: str = "",
    read_id: int | None = None,
    limit: int = 50,
):
    """Search saved book quotes across the active profile's reading history."""
    if read_id is not None and read_id <= 0:
        raise HTTPException(400, "read_id must be a positive integer.")
    if limit < 1 or limit > 200:
        raise HTTPException(400, "limit must be between 1 and 200.")

    term = q.strip()
    where_clauses: list[str] = []
    params: list[Any] = []

    if read_id is not None:
        where_clauses.append("q.read_id = ?")
        params.append(read_id)

    if term:
        pattern = f"%{escape_like_pattern(term.casefold())}%"
        where_clauses.append(
            "(LOWER(q.quote_text) LIKE ? ESCAPE '\\' "
            "OR LOWER(q.note) LIKE ? ESCAPE '\\' "
            "OR LOWER(r.title) LIKE ? ESCAPE '\\' "
            "OR LOWER(r.author) LIKE ? ESCAPE '\\')"
        )
        params.extend([pattern, pattern, pattern, pattern])

    where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""

    with connect() as con:
        total_row = con.execute(
            "SELECT COUNT(*) AS total "
            "FROM book_quotes q "
            "JOIN reads r ON r.id = q.read_id "
            f"{where_sql}",
            params,
        ).fetchone()
        total = int(total_row["total"]) if total_row else 0
        matched_rows = con.execute(
            "SELECT q.id, q.read_id, q.quote_text, q.location_type, q.location_value, "
            "q.note, q.created_at, q.updated_at, q.last_surfaced_at, "
            "r.title AS book_title, r.author AS book_author "
            "FROM book_quotes q "
            "JOIN reads r ON r.id = q.read_id "
            f"{where_sql} "
            "ORDER BY q.created_at DESC, q.id DESC "
            "LIMIT ?",
            [*params, limit],
        ).fetchall()

    return {
        "quotes": [serialize_book_quote(dict(row_item)) for row_item in matched_rows],
        "total": total,
    }


class QuoteResurfaceAdvanceIn(BaseModel):
    exclude_id: int | None = None


@app.get("/api/quotes/resurface")
def resurface_book_quote(
    exclude_id: int | None = None,
):
    """Preview the next least-recently-surfaced saved quote without mutating state."""
    if exclude_id is not None and exclude_id <= 0:
        raise HTTPException(400, "exclude_id must be a positive integer.")

    with connect() as con:
        selected, total = select_resurfaced_quote(con, exclude_id=exclude_id)

    return {
        "quote": selected,
        "total": total,
    }


@app.post("/api/quotes/resurface")
def advance_resurfaced_book_quote(
    payload: QuoteResurfaceAdvanceIn | None = Body(default=None),
    exclude_id: int | None = None,
):
    """Select the next saved quote in round-robin order and stamp it as surfaced."""
    effective_exclude_id = (
        payload.exclude_id
        if payload is not None and payload.exclude_id is not None
        else exclude_id
    )
    if effective_exclude_id is not None and effective_exclude_id <= 0:
        raise HTTPException(400, "exclude_id must be a positive integer.")

    with transaction() as con:
        selected, total = select_resurfaced_quote(
            con, exclude_id=effective_exclude_id
        )
        if selected is not None:
            mark_quote_surfaced(con, int(selected["id"]))
            refreshed = con.execute(
                "SELECT q.id, q.read_id, q.quote_text, q.location_type, q.location_value, "
                "q.note, q.created_at, q.updated_at, q.last_surfaced_at, "
                "r.title AS book_title, r.author AS book_author "
                "FROM book_quotes q "
                "JOIN reads r ON r.id = q.read_id "
                "WHERE q.id = ?",
                (int(selected["id"]),),
            ).fetchone()
            if refreshed is not None:
                selected = serialize_book_quote(dict(refreshed))

    return {
        "quote": selected,
        "total": total,
    }


def _evict_profile_rated_read_vector_cache() -> None:
    try:
        tenant_key = (
            current_profile_id() or "legacy",
            str(profile_database_path().resolve()),
        )
    except Exception:
        return
    stale_keys = [
        key
        for key in list(_RATED_READ_VECTOR_CACHE)
        if isinstance(key, tuple) and len(key) >= 1 and key[0] == tenant_key
    ]
    for key in stale_keys:
        _RATED_READ_VECTOR_CACHE.pop(key, None)


_AUTHOR_HISTORY_REASONS = frozenset(
    {
        "You rated a book by this author highly",
        "This author has mixed ratings in your reading history",
        "Reduced: you rated a book by this author poorly",
        "Reduced: you rated books by this author poorly",
    }
)


def _scrub_deleted_read_explanations_in_connection(
    con,
    deleted_read: dict[str, Any],
    remaining_reads: Sequence[dict[str, Any]],
) -> None:
    from .ranking import (
        NEGATIVE_EXPLANATION_PREFIX,
        POSITIVE_EXPLANATION_PREFIX,
        format_negative_rating_label,
        is_read_explanation_backed,
        normalize_explanation_title,
        parse_read_explanation,
    )
    from .read_profile import (
        is_negative_rating,
        is_positive_rating,
        parse_valid_read_rating,
    )

    deleted_norm_title = normalize_explanation_title(deleted_read.get("title"))
    deleted_author_key = book_author_identity_key(str(deleted_read.get("author") or ""))
    remaining_rated: list[tuple[dict[str, Any], float]] = []
    for item in remaining_reads:
        if bool(item.get("exclude_from_recommendations")):
            continue
        rating_val = parse_valid_read_rating(item.get("rating"))
        if rating_val is not None:
            remaining_rated.append((item, rating_val))

    remaining_positive_titles: set[str] = set()
    remaining_negative_title_labels: set[tuple[str, str]] = set()
    if deleted_norm_title:
        for item, rating_val in remaining_rated:
            rem_norm = normalize_explanation_title(item.get("title"))
            if not rem_norm:
                continue
            if is_positive_rating(rating_val):
                remaining_positive_titles.add(rem_norm)
            if is_negative_rating(rating_val):
                remaining_negative_title_labels.add(
                    (rem_norm, format_negative_rating_label(rating_val))
                )

    backed_author_reasons: set[str] = set()
    if deleted_author_key:
        author_ratings = [
            rating_val
            for item, rating_val in remaining_rated
            if book_author_identity_key(str(item.get("author") or "")) == deleted_author_key
        ]
        if author_ratings:
            if any(is_positive_rating(rating_val) for rating_val in author_ratings):
                if any(is_negative_rating(rating_val) for rating_val in author_ratings):
                    backed_author_reasons.add(
                        "This author has mixed ratings in your reading history"
                    )
                else:
                    backed_author_reasons.add("You rated a book by this author highly")
            elif all(is_negative_rating(rating_val) for rating_val in author_ratings):
                global_mean = sum(
                    rating_val for _item, rating_val in remaining_rated
                ) / len(remaining_rated)
                author_mean = sum(author_ratings) / len(author_ratings)
                author_delta = (
                    (len(author_ratings) * author_mean + 5 * global_mean)
                    / (len(author_ratings) + 5)
                    - global_mean
                )
                if author_delta < 0:
                    backed_author_reasons.add(
                        "Reduced: you rated a book by this author poorly"
                        if len(author_ratings) == 1
                        else "Reduced: you rated books by this author poorly"
                    )
    unbacked_author_reasons = _AUTHOR_HISTORY_REASONS - backed_author_reasons

    if deleted_norm_title:
        for crow in con.execute(
            "SELECT id, explanation FROM candidates "
            "WHERE explanation != '[]' "
            "AND (explanation LIKE ? OR explanation LIKE ?)",
            (
                f"%{POSITIVE_EXPLANATION_PREFIX}%",
                f"%{NEGATIVE_EXPLANATION_PREFIX}%",
            ),
        ).fetchall():
            try:
                parsed = json.loads(crow["explanation"] or "[]")
            except (TypeError, ValueError):
                continue
            if not isinstance(parsed, list):
                continue
            filtered = []
            for reason in parsed:
                parsed_reason = parse_read_explanation(reason)
                if (
                    parsed_reason is not None
                    and parsed_reason.normalized_title == deleted_norm_title
                    and not is_read_explanation_backed(
                        parsed_reason,
                        remaining_positive_titles=remaining_positive_titles,
                        remaining_negative_title_labels=remaining_negative_title_labels,
                    )
                ):
                    continue
                filtered.append(reason)
            if filtered != parsed:
                con.execute(
                    "UPDATE candidates SET explanation=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (json.dumps(filtered), int(crow["id"])),
                )

    if deleted_author_key and unbacked_author_reasons:
        for crow in con.execute(
            "SELECT id, author, explanation FROM candidates "
            "WHERE explanation != '[]' AND explanation LIKE '%author%'"
        ).fetchall():
            if book_author_identity_key(str(crow["author"] or "")) != deleted_author_key:
                continue
            try:
                parsed = json.loads(crow["explanation"] or "[]")
            except (TypeError, ValueError):
                continue
            if not isinstance(parsed, list):
                continue
            filtered = [item for item in parsed if item not in unbacked_author_reasons]
            if filtered != parsed:
                con.execute(
                    "UPDATE candidates SET explanation=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (json.dumps(filtered), int(crow["id"])),
                )


def _retract_negative_explicit_feedback_outcomes(
    con,
    candidate_id: int,
    *,
    event_type: str,
    source: str = "ui",
) -> None:
    now = datetime.now(UTC).isoformat()
    con.execute(
        "DELETE FROM recommendation_outcomes "
        "WHERE label_kind='explicit_feedback' AND label < 0.5 AND ("
        "event_id IN (SELECT id FROM recommendation_events WHERE candidate_id=?) "
        "OR impression_id IN (SELECT id FROM recommendation_impressions WHERE candidate_id=?))",
        (int(candidate_id), int(candidate_id)),
    )
    active_keys = [
        str(item["event_key"])
        for item in con.execute(
            "SELECT DISTINCT o.event_key FROM recommendation_evidence_outcomes o "
            "WHERE o.candidate_id=? AND o.label_kind='explicit_feedback' AND o.label < 0.5 "
            "AND o.event_revision=MAX("
            "COALESCE((SELECT MAX(o2.event_revision) FROM recommendation_evidence_outcomes o2 "
            "WHERE o2.event_key=o.event_key),0),"
            "COALESCE((SELECT MAX(e.revision) FROM recommendation_evidence_events e "
            "WHERE e.event_key=o.event_key),0)"
            ") ORDER BY o.id",
            (int(candidate_id),),
        ).fetchall()
    ]
    for key in active_keys:
        archive_recommendation_event(
            con,
            event_key=key,
            run_id=None,
            candidate_id=int(candidate_id),
            event_type=event_type,
            value=None,
            source=source,
            occurred_at=now,
        )


def _candidate_was_actively_imported(
    con,
    candidate: Mapping[str, Any],
    *,
    excluded_event_ids: set[int],
    excluded_event_keys: set[str] | None = None,
) -> bool:
    cid = int(candidate["id"])
    if str(candidate.get("status") or "") == "imported":
        return True
    excl_clause = ""
    params: list[Any] = [cid]
    if excluded_event_ids:
        ordered_excl = sorted(excluded_event_ids)
        excl_marks = ",".join("?" for _ in ordered_excl)
        excl_clause += f" AND e.id NOT IN ({excl_marks})"
        params.extend(ordered_excl)
    if excluded_event_keys:
        ordered_keys = sorted(excluded_event_keys)
        key_marks = ",".join("?" for _ in ordered_keys)
        excl_clause += f" AND e.event_key NOT IN ({key_marks})"
        params.extend(ordered_keys)
    latest_event = con.execute(
        "SELECT e.event_type "
        "FROM recommendation_events e "
        "WHERE e.candidate_id=? "
        "AND e.event_type IN ('save','reject','maybe_later','dnf','restore','librarr_import')"
        f"{excl_clause} "
        f"AND {event_not_undo_compensation_sql('e', include_source=True)} "
        f"AND {event_not_undone_feedback_sql('e', 'f')} "
        "ORDER BY datetime(e.occurred_at) DESC, e.id DESC LIMIT 1",
        params,
    ).fetchone()
    if latest_event is not None:
        return str(latest_event["event_type"]) == "librarr_import"
    latest_feedback = con.execute(
        f"SELECT action FROM feedback WHERE candidate_id=? "
        f"AND {feedback_active_sql('feedback')} "
        "ORDER BY id DESC LIMIT 1",
        (cid,),
    ).fetchone()
    if latest_feedback is not None:
        return False
    latest_undo_comp = con.execute(
        "SELECT e.event_type "
        "FROM recommendation_events e "
        "WHERE e.candidate_id=? "
        f"AND NOT {event_not_undo_compensation_sql('e', include_source=True)}"
        f"{excl_clause} "
        "ORDER BY datetime(e.occurred_at) DESC, e.id DESC LIMIT 1",
        params,
    ).fetchone()
    if latest_undo_comp is not None:
        return str(latest_undo_comp["event_type"]) == "librarr_import"
    return (
        con.execute(
            "SELECT 1 FROM librarr_imports WHERE candidate_id=? AND status='complete' LIMIT 1",
            (cid,),
        ).fetchone()
        is not None
    )


def _resolve_shortlist_save_provenance(
    con,
    candidate_id: int,
    *,
    unattributed_historical_read: bool = False,
) -> tuple[bool, str | None, float | None, str | None, float | None, int | None]:
    """Resolve prior saved run_id and explicit_feedback outcome provenance after read purge."""
    cid = int(candidate_id)
    prior_event = con.execute(
        "SELECT e.id, e.event_key, e.run_id, e.event_type "
        "FROM recommendation_events e "
        "WHERE e.candidate_id=? "
        "AND e.event_type IN ('save','reject','maybe_later','dnf','restore') "
        f"AND {event_not_undo_compensation_sql('e', include_source=True)} "
        f"AND {event_not_undone_feedback_sql('e', 'f')} "
        "ORDER BY datetime(e.occurred_at) DESC, e.id DESC LIMIT 1",
        (cid,),
    ).fetchone()
    latest_active_fb = con.execute(
        f"SELECT id, action FROM feedback WHERE candidate_id=? "
        f"AND {feedback_active_sql('feedback')} "
        "ORDER BY id DESC LIMIT 1",
        (cid,),
    ).fetchone()
    latest_undo_comp = (
        con.execute(
            "SELECT e.id, e.event_key, e.run_id, e.event_type "
            "FROM recommendation_events e "
            "WHERE e.candidate_id=? "
            f"AND NOT {event_not_undo_compensation_sql('e', include_source=True)} "
            "ORDER BY datetime(e.occurred_at) DESC, e.id DESC LIMIT 1",
            (cid,),
        ).fetchone()
        if prior_event is None and latest_active_fb is None
        else None
    )
    prior_was_saved = (
        str(prior_event["event_type"]) == "save"
        and (
            latest_active_fb is None
            or str(latest_active_fb["action"]) == "save"
        )
        if prior_event is not None
        else (
            str(latest_active_fb["action"]) == "save"
            if latest_active_fb is not None
            else (
                latest_undo_comp is not None
                and str(latest_undo_comp["event_type"]) == "save"
            )
        )
    )
    if not prior_was_saved:
        if unattributed_historical_read:
            return False, None, None, None, None, None
        return False, None, 1.0, "explicit_feedback", 0.5, None

    source_event = prior_event if prior_event is not None else latest_undo_comp
    prior_run_id = (
        str(source_event["run_id"])
        if source_event is not None and source_event["run_id"]
        else None
    )
    if prior_run_id and _run_impression(con, prior_run_id, cid) is None:
        prior_run_id = None

    archived_prior = (
        con.execute(
            "SELECT run_id, confidence "
            "FROM recommendation_evidence_outcomes "
            "WHERE event_key=? AND label_kind='explicit_feedback' "
            "ORDER BY event_revision DESC, id DESC LIMIT 1",
            (str(source_event["event_key"]),),
        ).fetchone()
        if source_event is not None and source_event["event_key"]
        else None
    )
    if (
        prior_run_id is None
        and archived_prior is not None
        and archived_prior["run_id"]
        and _run_impression(con, str(archived_prior["run_id"]), cid) is not None
    ):
        prior_run_id = str(archived_prior["run_id"])

    live_prior_outcome = con.execute(
        "SELECT o.id, o.impression_id, o.confidence, i.run_id "
        "FROM recommendation_outcomes o "
        "LEFT JOIN recommendation_impressions i ON i.id=o.impression_id "
        "WHERE o.label_kind='explicit_feedback' AND o.label >= 0.5 AND ("
        "    o.event_id IN (SELECT id FROM recommendation_events WHERE candidate_id=?) "
        "    OR i.candidate_id=?"
        ") ORDER BY o.id DESC LIMIT 1",
        (cid, cid),
    ).fetchone()
    if (
        source_event is None
        and prior_run_id is None
        and live_prior_outcome is not None
        and live_prior_outcome["run_id"]
        and float(live_prior_outcome["confidence"] or 0.0) > 0.5
        and _run_impression(con, str(live_prior_outcome["run_id"]), cid) is not None
    ):
        prior_run_id = str(live_prior_outcome["run_id"])

    if live_prior_outcome is not None:
        expected_unlinked_conf = 0.8 if prior_run_id else 0.5
        latest_imp = _find_latest_impression(con, cid, prior_run_id)
        rebind_outcome_id: int | None = None
        if live_prior_outcome["impression_id"] is not None and (
            latest_imp is None
            or int(latest_imp["id"]) != int(live_prior_outcome["impression_id"])
            or abs(float(live_prior_outcome["confidence"]) - expected_unlinked_conf)
            > 1e-9
        ):
            rebind_outcome_id = int(live_prior_outcome["id"])
        return True, prior_run_id, None, None, None, rebind_outcome_id

    if (
        archived_prior is not None
        and prior_run_id == str(archived_prior["run_id"])
    ):
        restored_confidence = float(archived_prior["confidence"])
    else:
        restored_confidence = 0.8 if prior_run_id else 0.5
    return True, prior_run_id, 1.0, "explicit_feedback", restored_confidence, None


@app.delete("/api/reading-history/{read_id}")
def delete_reading_history_entry(
    read_id: int,
    payload: Annotated[ReadingHistoryDeleteIn | None, Body()] = None,
    target_status: Annotated[ReadingHistoryDeleteTarget | None, Query()] = None,
):
    """Delete one read entry, purge its per-read evidence/outcomes, and restore unmatched candidates."""
    if read_id <= 0:
        raise HTTPException(404, "Read entry not found")
    if (
        target_status is not None
        and payload is not None
        and "target_status" in payload.model_fields_set
        and payload.target_status != target_status
    ):
        raise HTTPException(
            400,
            "Conflicting target_status values in query and request body",
        )
    effective_target: ReadingHistoryDeleteTarget = (
        target_status
        if target_status is not None
        else (payload.target_status if payload is not None else "discover")
    )

    updated_candidate_ids: list[int] = []
    restored_candidates: list[dict[str, Any]] = []
    still_suppressed_by_other_read = False

    with transaction() as con:
        existing_row = con.execute(
            "SELECT * FROM reads WHERE id=?",
            (read_id,),
        ).fetchone()
        if not existing_row:
            raise HTTPException(404, "Read entry not found")
        deleted_read = dict(existing_row)
        deleted_read_tags = normalize_personal_tags(
            _parse_json_list(deleted_read.get("tags"))
        )
        deleted_read_tags_json = json.dumps(deleted_read_tags, ensure_ascii=False)
        deleted_read_owned = int(bool(deleted_read.get("owned")))
        deleted_read_book_format = normalize_book_format(deleted_read.get("book_format"))
        deleted_read_narrator = normalize_contributor_credit(deleted_read.get("narrator"))
        deleted_read_translator = normalize_contributor_credit(
            deleted_read.get("translator")
        )
        deleted_read_original_language = normalize_original_language(
            deleted_read.get("original_language")
        )
        deleted_read_country = normalize_country(deleted_read.get("country"))
        deleted_read_content_warnings = _normalize_content_warnings_note(
            deleted_read.get("content_warnings")
        )
        deleted_read_shelf_location = normalize_shelf_location(
            deleted_read.get("shelf_location")
        )
        deleted_read_acquisition_source = normalize_acquisition_source(
            deleted_read.get("acquisition_source")
        )
        deleted_read_acquired_at = normalize_acquired_at(deleted_read.get("acquired_at"))
        deleted_read_purchase_price = normalize_purchase_price(
            deleted_read.get("purchase_price")
        )
        deleted_read_audio_minutes = normalize_audio_minutes(
            deleted_read.get("audio_minutes")
        )
        deleted_read_recommended_by = normalize_recommended_by(
            deleted_read.get("recommended_by")
        )
        deleted_read_copy_condition = normalize_copy_condition(
            deleted_read.get("copy_condition")
        )
        deleted_read_inventory_status = normalize_inventory_status(
            deleted_read.get("inventory_status")
        )
        deleted_read_last_verified_at = normalize_last_verified_at(
            deleted_read.get("last_verified_at")
        )
        deleted_read_moods = parse_stored_moods(deleted_read.get("moods"))
        deleted_read_moods_json = serialize_moods_for_storage(deleted_read_moods)
        deleted_read_pace = normalize_pace(deleted_read.get("pace"))
        deleted_read_metadata_params = (
            deleted_read_tags_json,
            deleted_read_owned,
            deleted_read_book_format,
            deleted_read_narrator,
            deleted_read_translator,
            deleted_read_content_warnings,
            deleted_read_shelf_location,
            deleted_read_acquisition_source,
            deleted_read_acquired_at,
            deleted_read_purchase_price,
            deleted_read_audio_minutes,
            deleted_read_recommended_by,
            deleted_read_copy_condition,
            deleted_read_inventory_status,
            deleted_read_last_verified_at,
            deleted_read_moods_json,
            deleted_read_pace,
            deleted_read_original_language,
            deleted_read_country,
        )

        target_meta_rows = [
            dict(item)
            for item in con.execute(
                "SELECT read_id, verified_work_id, identity_provider, identity_provider_id, identity_hash "
                "FROM read_metadata WHERE read_id=? AND verified_work_id != ''",
                (read_id,),
            ).fetchall()
        ]
        deleted_enriched_reads = read_identity_rows_with_current_verified_work_ids(
            [deleted_read],
            target_meta_rows,
        )
        deleted_index = ReadIdentityIndex.from_reads(deleted_enriched_reads)

        remaining_reads = [
            dict(item)
            for item in con.execute(
                "SELECT * FROM reads WHERE id != ?",
                (read_id,),
            ).fetchall()
        ]
        remaining_meta_rows = [
            dict(item)
            for item in con.execute(
                "SELECT read_id, verified_work_id, identity_provider, identity_provider_id, identity_hash "
                "FROM read_metadata WHERE read_id != ? AND verified_work_id != ''",
                (read_id,),
            ).fetchall()
        ]
        remaining_enriched_reads = read_identity_rows_with_current_verified_work_ids(
            remaining_reads,
            remaining_meta_rows,
        )
        remaining_index = ReadIdentityIndex.from_reads(remaining_enriched_reads)
        deleted_read_still_suppressed = any(
            remaining_index.matches(rem) for rem in deleted_enriched_reads
        ) or any(deleted_index.matches(rem) for rem in remaining_enriched_reads)
        if deleted_read_still_suppressed:
            still_suppressed_by_other_read = True

        exact_key = f"read:{read_id:08d}"
        prefix_glob = f"read:{read_id:08d}:*"
        manual_glob = f"manual-read:*:{read_id:08d}"
        attr_glob = f"attribution:read:{read_id:08d}:*"

        deleted_event_ids: set[int] = set()
        deleted_event_keys: set[str] = set()
        deleted_linked_candidate_ids: set[int] = set()
        had_historical_read_event = False

        for erow in con.execute(
            "SELECT id, event_key, candidate_id, metadata FROM recommendation_events "
            "WHERE event_key=? OR event_key GLOB ? "
            "OR event_key GLOB ? "
            "OR event_key GLOB ? "
            "OR id IN (SELECT event_id FROM recommendation_outcomes WHERE read_id=? AND event_id IS NOT NULL)",
            (exact_key, prefix_glob, manual_glob, attr_glob, read_id),
        ).fetchall():
            deleted_event_ids.add(int(erow["id"]))
            if erow["event_key"]:
                deleted_event_keys.add(str(erow["event_key"]))
            if erow["candidate_id"] is not None:
                deleted_linked_candidate_ids.add(int(erow["candidate_id"]))
            if _event_marked_historical(erow["metadata"]):
                had_historical_read_event = True

        had_attributed_read_outcome = (
            con.execute(
                "SELECT 1 FROM recommendation_outcomes WHERE read_id=? LIMIT 1",
                (read_id,),
            ).fetchone()
            is not None
        )
        if not had_attributed_read_outcome and deleted_event_ids:
            check_eids = sorted(deleted_event_ids)
            check_marks = ",".join("?" for _ in check_eids)
            had_attributed_read_outcome = con.execute(
                f"SELECT 1 FROM recommendation_outcomes WHERE event_id IN ({check_marks}) LIMIT 1",
                check_eids,
            ).fetchone() is not None
        deleted_source_lower = str(deleted_read.get("source") or "").strip().casefold()
        is_unattributed_historical_read = had_historical_read_event or (
            deleted_source_lower in HISTORICAL_READ_SOURCES
            and not had_attributed_read_outcome
        )

        for arow in con.execute(
            "SELECT DISTINCT event_key FROM recommendation_evidence_events "
            "WHERE event_key=? OR event_key GLOB ? "
            "OR event_key GLOB ? "
            "OR event_key GLOB ? "
            "UNION "
            "SELECT DISTINCT event_key FROM recommendation_evidence_outcomes "
            "WHERE event_key=? OR event_key GLOB ? "
            "OR event_key GLOB ? "
            "OR event_key GLOB ?",
            (
                exact_key,
                prefix_glob,
                manual_glob,
                attr_glob,
                exact_key,
                prefix_glob,
                manual_glob,
                attr_glob,
            ),
        ).fetchall():
            if arow["event_key"]:
                deleted_event_keys.add(str(arow["event_key"]))

        remaining_linked_candidate_ids = {
            int(erow["candidate_id"])
            for erow in con.execute(
                "SELECT id, candidate_id FROM recommendation_events WHERE event_type='read'"
            ).fetchall()
            if int(erow["id"]) not in deleted_event_ids
            and erow["candidate_id"] is not None
        }

        projection = _candidate_quality_identity_projection(con)
        has_cs = has_candidate_sources_table(con)
        source_enabled_expr = (
            "CASE WHEN s.enabled=1 OR EXISTS ("
            "SELECT 1 FROM candidate_sources cs JOIN sources s2 ON s2.id=cs.source_id "
            "WHERE cs.candidate_id=c.id AND s2.enabled=1"
            ") THEN 1 ELSE 0 END"
            if has_cs
            else "CASE WHEN s.enabled=1 THEN 1 ELSE 0 END"
        )
        read_candidates = [
            dict(item)
            for item in con.execute(
                f"SELECT c.*, {projection}, "
                "COALESCE(q.quality_score, 0) AS quality_score, "
                "COALESCE(q.flags_json, '[]') AS flags_json, "
                "CASE WHEN q.candidate_id IS NOT NULL THEN 1 ELSE 0 END AS has_quality_row, "
                f"{source_enabled_expr} AS source_enabled "
                "FROM candidates c "
                "LEFT JOIN candidate_quality q ON q.candidate_id=c.id "
                "LEFT JOIN sources s ON s.id=c.source_id "
                "WHERE c.status='read' "
                "ORDER BY c.id"
            ).fetchall()
        ]
        initial_statuses: dict[int, str] = {}
        intrinsically_rejected_overlaps: list[dict[str, Any]] = []
        suppressed_read_ids: list[int] = []
        discover_reconcile_ids: list[int] = []
        unmatched_candidates: list[dict[str, Any]] = []
        for cand in read_candidates:
            cid = int(cand["id"])
            projected_cand = _projected_verified_identity_row(cand)
            matched_deleted = cid in deleted_linked_candidate_ids or deleted_index.matches(projected_cand)
            if not matched_deleted:
                continue
            matched_remaining = (
                deleted_read_still_suppressed
                or cid in remaining_linked_candidate_ids
                or remaining_index.matches(projected_cand)
            )
            if matched_remaining:
                still_suppressed_by_other_read = True
                continue
            initial_statuses[cid] = "read"
            if is_intrinsically_rejected_candidate(cand, check_local_defects=True):
                intrinsically_rejected_overlaps.append(cand)
            else:
                unmatched_candidates.append(cand)

        already_shortlisted_candidates: list[dict[str, Any]] = []
        already_shortlisted_existing_metadata: dict[int, dict[str, Any]] = {}
        if effective_target == "shortlist" and not unmatched_candidates:
            catalog_candidates = [
                dict(item)
                for item in con.execute(
                    f"SELECT c.*, {projection}, "
                    "COALESCE(q.quality_score, 0) AS quality_score, "
                    "COALESCE(q.flags_json, '[]') AS flags_json, "
                    "CASE WHEN q.candidate_id IS NOT NULL THEN 1 ELSE 0 END AS has_quality_row, "
                    f"{source_enabled_expr} AS source_enabled "
                    "FROM candidates c "
                    "LEFT JOIN candidate_quality q ON q.candidate_id=c.id "
                    "LEFT JOIN sources s ON s.id=c.source_id "
                    "WHERE c.status IN ('saved', 'imported', 'recommended', 'maybe_later', 'new', 'rejected', 'dnf') "
                    f"OR (c.status='hidden' AND ({_HIDDEN_USER_DISMISSAL_GUARD_SQL})) "
                    "ORDER BY CASE c.status "
                    "WHEN 'saved' THEN 0 WHEN 'imported' THEN 0 "
                    "WHEN 'recommended' THEN 1 WHEN 'hidden' THEN 1 "
                    "WHEN 'maybe_later' THEN 2 "
                    "WHEN 'new' THEN 3 ELSE 4 END, "
                    "CASE WHEN COALESCE(q.quality_status, '')='accepted' THEN 1 ELSE 0 END DESC, "
                    "COALESCE(q.quality_score, 0) DESC, "
                    "CASE WHEN COALESCE(c.description, '')!='' THEN 1 ELSE 0 END DESC, "
                    "CASE WHEN COALESCE(c.cover_url, '')!='' THEN 1 ELSE 0 END DESC, "
                    "c.score DESC, c.id DESC"
                ).fetchall()
            ]
            eligible_catalog_sources = resolve_eligible_candidate_sources(
                [
                    cand
                    for cand in catalog_candidates
                    if cand["status"] not in {"saved", "imported"}
                ],
                con=con,
            )
            best_promotable: dict[str, Any] | None = None
            fallback_promotable: dict[str, Any] | None = None
            for cand in catalog_candidates:
                cid = int(cand["id"])
                projected_cand = _projected_verified_identity_row(cand)
                if not (cid in deleted_linked_candidate_ids or deleted_index.matches(projected_cand)):
                    continue
                if (
                    deleted_read_still_suppressed
                    or cid in remaining_linked_candidate_ids
                    or remaining_index.matches(projected_cand)
                ):
                    still_suppressed_by_other_read = True
                    continue
                if cand["status"] in {"saved", "imported"}:
                    already_shortlisted_candidates.append(
                        {"id": cid, "status": str(cand["status"])}
                    )
                    already_shortlisted_existing_metadata[cid] = {
                        "tags": cand.get("tags"),
                        "owned": cand.get("owned"),
                        "book_format": cand.get("book_format"),
                        "narrator": cand.get("narrator"),
                        "translator": cand.get("translator"),
                        "original_language": cand.get("original_language"),
                        "country": cand.get("country"),
                        "content_warnings": cand.get("content_warnings"),
                        "shelf_location": cand.get("shelf_location"),
                        "acquisition_source": cand.get("acquisition_source"),
                        "acquired_at": cand.get("acquired_at"),
                        "purchase_price": cand.get("purchase_price"),
                        "audio_minutes": cand.get("audio_minutes"),
                        "recommended_by": cand.get("recommended_by"),
                        "copy_condition": cand.get("copy_condition"),
                        "inventory_status": cand.get("inventory_status"),
                        "last_verified_at": cand.get("last_verified_at"),
                        "moods": cand.get("moods"),
                        "pace": cand.get("pace"),
                    }
                    continue
                if is_intrinsically_rejected_candidate(cand, check_local_defects=True):
                    if str(cand["status"]) == "hidden":
                        intrinsically_rejected_overlaps.append(cand)
                    continue
                if (
                    best_promotable is None
                    and cid in eligible_catalog_sources
                    and str(cand.get("quality_status") or "pending") == "accepted"
                ):
                    best_promotable = cand
                elif fallback_promotable is None:
                    fallback_promotable = cand
            if not already_shortlisted_candidates:
                chosen = best_promotable if best_promotable is not None else fallback_promotable
                if chosen is not None:
                    initial_statuses[int(chosen["id"])] = str(chosen["status"])
                    unmatched_candidates.append(chosen)
        elif effective_target == "discover":
            currently_reading_rows: list[dict[str, Any]] = []
            try:
                currently_reading_rows = [
                    dict(srow)
                    for srow in con.execute(
                        "SELECT title, author, additional_authors, isbn, openlibrary_work_id "
                        "FROM goodreads_shelf_items WHERE shelf IN ('currently-reading', 'did-not-finish')"
                    ).fetchall()
                ]
            except sqlite3.OperationalError as exc:
                if "no such table: goodreads_shelf_items" not in str(exc).casefold():
                    raise
            currently_reading_index = WorkIdentityIndex.from_items(currently_reading_rows)

            shortlisted_index = WorkIdentityIndex()
            for srow in con.execute(
                f"SELECT c.title, c.author, c.isbn13, c.isbn10, c.source_url, {projection} "
                "FROM candidates c "
                "LEFT JOIN candidate_quality q ON q.candidate_id=c.id "
                "WHERE c.status IN ('saved', 'imported')"
            ).fetchall():
                projected_srow = _projected_verified_identity_row(dict(srow))
                if not remaining_index.matches(projected_srow):
                    shortlisted_index.add(projected_srow)

            decision_index = active_decision_identity_index(con)

            eligible_read_unmatched: list[dict[str, Any]] = []
            for rcand in unmatched_candidates:
                rcid = int(rcand["id"])
                discover_reconcile_ids.append(rcid)
                projected_rcand = _projected_verified_identity_row(rcand)
                if (
                    currently_reading_index.matches(projected_rcand)
                    or shortlisted_index.matches(projected_rcand)
                    or decision_index.matches(projected_rcand)
                ):
                    suppressed_read_ids.append(rcid)
                else:
                    eligible_read_unmatched.append(rcand)
            unmatched_candidates = eligible_read_unmatched

            hidden_candidates = [
                dict(item)
                for item in con.execute(
                    f"SELECT c.*, {projection}, "
                    "COALESCE(q.quality_score, 0) AS quality_score, "
                    "COALESCE(q.flags_json, '[]') AS flags_json, "
                    "CASE WHEN q.candidate_id IS NOT NULL THEN 1 ELSE 0 END AS has_quality_row, "
                    f"{source_enabled_expr} AS source_enabled "
                    "FROM candidates c "
                    "LEFT JOIN candidate_quality q ON q.candidate_id=c.id "
                    "LEFT JOIN sources s ON s.id=c.source_id "
                    f"WHERE c.status='hidden' AND ({_HIDDEN_USER_DISMISSAL_GUARD_SQL}) "
                    "ORDER BY c.id"
                ).fetchall()
            ]
            matched_hidden_candidates: list[dict[str, Any]] = []
            for hcand in hidden_candidates:
                hcid = int(hcand["id"])
                projected_hcand = _projected_verified_identity_row(hcand)
                if not (
                    hcid in deleted_linked_candidate_ids
                    or deleted_index.matches(projected_hcand)
                ):
                    continue
                if (
                    deleted_read_still_suppressed
                    or hcid in remaining_linked_candidate_ids
                    or remaining_index.matches(projected_hcand)
                ):
                    still_suppressed_by_other_read = True
                    continue
                initial_statuses[hcid] = "hidden"
                if is_intrinsically_rejected_candidate(hcand, check_local_defects=True):
                    intrinsically_rejected_overlaps.append(hcand)
                    continue
                discover_reconcile_ids.append(hcid)
                if (
                    currently_reading_index.matches(projected_hcand)
                    or shortlisted_index.matches(projected_hcand)
                    or decision_index.matches(projected_hcand)
                ):
                    continue
                matched_hidden_candidates.append(hcand)

            if matched_hidden_candidates:
                eligible_hidden_sources = set(
                    resolve_eligible_candidate_sources(matched_hidden_candidates, con=con)
                )
                matched_hidden_candidates.sort(
                    key=lambda item: (
                        -int(int(item["id"]) in eligible_hidden_sources),
                        -int(item["source_enabled"] or 0),
                        -int(str(item.get("quality_status") or "") == "accepted"),
                        -float(item.get("quality_score") or 0),
                        -int(bool(item.get("description"))),
                        -int(bool(item.get("cover_url"))),
                        -float(item.get("score") or 0),
                        int(item["id"]),
                    )
                )
                covered_work_index = WorkIdentityIndex()
                for rcand in unmatched_candidates:
                    covered_work_index.add(_projected_verified_identity_row(rcand))
                for hcand in matched_hidden_candidates:
                    projected_hcand = _projected_verified_identity_row(hcand)
                    if not covered_work_index.matches(projected_hcand):
                        covered_work_index.add(projected_hcand)
                        unmatched_candidates.append(hcand)

        if not still_suppressed_by_other_read and any(
            remaining_index.matches(rem) for rem in [deleted_read]
        ):
            still_suppressed_by_other_read = True

        imported_candidate_ids: set[int] = set()
        if effective_target == "shortlist" and unmatched_candidates:
            imported_candidate_ids = {
                int(item["id"])
                for item in unmatched_candidates
                if _candidate_was_actively_imported(
                    con,
                    item,
                    excluded_event_ids=deleted_event_ids,
                    excluded_event_keys=deleted_event_keys,
                )
            }

        link_transfer_candidate_id: int | None = None
        if effective_target == "shortlist":
            if unmatched_candidates:
                linked_match = next(
                    (
                        int(item["id"])
                        for item in unmatched_candidates
                        if int(item["id"]) in deleted_linked_candidate_ids
                    ),
                    None,
                )
                link_transfer_candidate_id = (
                    linked_match
                    if linked_match is not None
                    else int(unmatched_candidates[0]["id"])
                )
            elif already_shortlisted_candidates:
                link_transfer_candidate_id = int(already_shortlisted_candidates[0]["id"])
        elif (
            effective_target == "discover"
            and not still_suppressed_by_other_read
            and unmatched_candidates
        ):
            linked_match = next(
                (
                    int(item["id"])
                    for item in unmatched_candidates
                    if int(item["id"]) in deleted_linked_candidate_ids
                ),
                None,
            )
            link_transfer_candidate_id = (
                linked_match
                if linked_match is not None
                else int(unmatched_candidates[0]["id"])
            )

        if link_transfer_candidate_id is not None:
            try:
                transfer_book_links_in_connection(
                    con,
                    source_kind="read",
                    source_id=read_id,
                    target_kind="candidate",
                    target_id=link_transfer_candidate_id,
                    target_scope=effective_target,
                )
            except (CustomListNoteMergeConflictError, BookLoanTransferConflictError) as exc:
                raise HTTPException(409, str(exc)) from exc

        # Purge per-read scoring batches, run evidence payloads, and read outcomes
        # BEFORE deleting from reads while preserving shared recommendation_runs and
        # sibling/prior candidate impressions and outcomes.
        purge_recommendation_evidence(con, read_ids=[read_id], preserve_runs=True)

        con.execute("DELETE FROM recommendation_outcomes WHERE read_id=?", (read_id,))
        if deleted_event_ids:
            ordered_eids = sorted(deleted_event_ids)
            eid_marks = ",".join("?" for _ in ordered_eids)
            con.execute(
                f"DELETE FROM recommendation_outcomes WHERE event_id IN ({eid_marks})",
                ordered_eids,
            )
            con.execute(
                f"DELETE FROM recommendation_events WHERE id IN ({eid_marks})",
                ordered_eids,
            )
        if deleted_event_keys:
            ordered_keys = sorted(deleted_event_keys)
            key_marks = ",".join("?" for _ in ordered_keys)
            con.execute(
                f"DELETE FROM recommendation_evidence_outcomes WHERE event_key IN ({key_marks})",
                ordered_keys,
            )
            con.execute(
                f"DELETE FROM recommendation_evidence_events WHERE event_key IN ({key_marks})",
                ordered_keys,
            )

        _scrub_deleted_read_explanations_in_connection(con, deleted_read, remaining_reads)

        affected_custom_list_ids: list[int] = []
        if _table_exists(con, "custom_list_items"):
            affected_custom_list_ids = [
                int(row["list_id"])
                for row in con.execute(
                    "SELECT DISTINCT list_id FROM custom_list_items "
                    "WHERE read_id=? ORDER BY list_id ASC",
                    (read_id,),
                ).fetchall()
            ]
        if _table_exists(con, "book_loans"):
            con.execute(
                "DELETE FROM book_loans WHERE read_id=? AND candidate_id IS NULL",
                (read_id,),
            )

        # ON DELETE CASCADE and AFTER DELETE triggers clean association_evidence,
        # read_metadata, metadata_field_provenance, and read embeddings.
        con.execute("DELETE FROM reads WHERE id=?", (read_id,))
        _prune_dismissed_pairs_for_deleted_reads(con, [read_id])

        if affected_custom_list_ids:
            has_custom_lists = _table_exists(con, "custom_lists")
            for list_id in affected_custom_list_ids:
                _compact_list_positions_in_connection(con, list_id)
                if has_custom_lists:
                    con.execute(
                        "UPDATE custom_lists SET updated_at=CURRENT_TIMESTAMP WHERE id=?",
                        (list_id,),
                    )

        seen_rejected_ids: set[int] = set()
        for bad_cand in intrinsically_rejected_overlaps:
            bad_cid = int(bad_cand["id"])
            if bad_cid in seen_rejected_ids:
                continue
            seen_rejected_ids.add(bad_cid)
            con.execute(
                "UPDATE candidates SET status='rejected', score=0, explanation='[]', "
                "score_batch_id=NULL, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                (bad_cid,),
            )
            local_reject = intrinsic_local_rejection_flags(bad_cand)
            merged_reject = [
                flag
                for flag in _parse_flags_list(bad_cand.get("flags_json"))
                if flag not in DYNAMIC_OVERLAP_FLAGS
            ]
            for flag in local_reject:
                if flag not in merged_reject:
                    merged_reject.append(flag)
            encoded_reject = json.dumps(merged_reject, separators=(",", ":"))
            if str(bad_cand.get("quality_status") or "").strip().casefold() != "rejected":
                con.execute(
                    "INSERT INTO candidate_quality("
                    "candidate_id, quality_status, quality_score, flags_json, updated_at"
                    ") VALUES(?, 'rejected', 0, ?, CURRENT_TIMESTAMP) "
                    "ON CONFLICT(candidate_id) DO UPDATE SET "
                    "quality_status='rejected', quality_score=0, "
                    "flags_json=excluded.flags_json, updated_at=CURRENT_TIMESTAMP",
                    (bad_cid, encoded_reject),
                )
            elif int(bad_cand.get("has_quality_row") or 0) == 1 and encoded_reject != str(
                bad_cand.get("flags_json") or "[]"
            ):
                con.execute(
                    "UPDATE candidate_quality SET flags_json=?, updated_at=CURRENT_TIMESTAMP "
                    "WHERE candidate_id=?",
                    (encoded_reject, bad_cid),
                )

        if suppressed_read_ids:
            con.executemany(
                "UPDATE candidates SET status='hidden', score_batch_id=NULL, "
                "updated_at=CURRENT_TIMESTAMP WHERE id=?",
                [(rcid,) for rcid in suppressed_read_ids],
            )

        for shortlisted in already_shortlisted_candidates:
            scid = int(shortlisted["id"])
            existing_meta = already_shortlisted_existing_metadata.get(scid, {})
            existing_shortlist_tags = normalize_personal_tags(
                _parse_json_list(existing_meta.get("tags"))
            )
            merged_shortlist_tags = normalize_personal_tags(
                [*existing_shortlist_tags, *deleted_read_tags]
            )
            existing_shortlist_owned = int(bool(existing_meta.get("owned")))
            merged_shortlist_owned = (
                1 if (existing_shortlist_owned or deleted_read_owned) else 0
            )
            existing_shortlist_book_format = normalize_book_format(
                existing_meta.get("book_format")
            )
            merged_shortlist_book_format = (
                existing_shortlist_book_format or deleted_read_book_format
            )
            existing_shortlist_narrator = normalize_contributor_credit(
                existing_meta.get("narrator")
            )
            merged_shortlist_narrator = (
                existing_shortlist_narrator or deleted_read_narrator
            )
            existing_shortlist_translator = normalize_contributor_credit(
                existing_meta.get("translator")
            )
            merged_shortlist_translator = (
                existing_shortlist_translator or deleted_read_translator
            )
            existing_shortlist_original_language = normalize_original_language(
                existing_meta.get("original_language")
            )
            merged_shortlist_original_language = (
                existing_shortlist_original_language or deleted_read_original_language
            )
            existing_shortlist_country = normalize_country(existing_meta.get("country"))
            merged_shortlist_country = (
                existing_shortlist_country or deleted_read_country
            )
            existing_shortlist_content_warnings = _normalize_content_warnings_note(
                existing_meta.get("content_warnings")
            )
            merged_shortlist_content_warnings = merge_content_warnings_notes(
                existing_shortlist_content_warnings,
                deleted_read_content_warnings,
            )
            existing_shortlist_shelf_location = normalize_shelf_location(
                existing_meta.get("shelf_location")
            )
            merged_shortlist_shelf_location = (
                existing_shortlist_shelf_location or deleted_read_shelf_location
            )
            existing_shortlist_acquisition_source = normalize_acquisition_source(
                existing_meta.get("acquisition_source")
            )
            merged_shortlist_acquisition_source = (
                existing_shortlist_acquisition_source or deleted_read_acquisition_source
            )
            existing_shortlist_acquired_at = normalize_acquired_at(
                existing_meta.get("acquired_at")
            )
            merged_shortlist_acquired_at = (
                existing_shortlist_acquired_at or deleted_read_acquired_at
            )
            existing_shortlist_purchase_price = normalize_purchase_price(
                existing_meta.get("purchase_price")
            )
            merged_shortlist_purchase_price = (
                existing_shortlist_purchase_price or deleted_read_purchase_price
            )
            existing_shortlist_audio_minutes = normalize_audio_minutes(
                existing_meta.get("audio_minutes")
            )
            merged_shortlist_audio_minutes = (
                existing_shortlist_audio_minutes
                if existing_shortlist_audio_minutes is not None
                else deleted_read_audio_minutes
            )
            existing_shortlist_recommended_by = normalize_recommended_by(
                existing_meta.get("recommended_by")
            )
            merged_shortlist_recommended_by = (
                existing_shortlist_recommended_by or deleted_read_recommended_by
            )
            existing_shortlist_copy_condition = normalize_copy_condition(
                existing_meta.get("copy_condition")
            )
            merged_shortlist_copy_condition = (
                existing_shortlist_copy_condition or deleted_read_copy_condition
            )
            existing_shortlist_inventory_status = normalize_inventory_status(
                existing_meta.get("inventory_status")
            )
            merged_shortlist_inventory_status = (
                existing_shortlist_inventory_status or deleted_read_inventory_status
            )
            existing_shortlist_last_verified_at = normalize_last_verified_at(
                existing_meta.get("last_verified_at")
            )
            merged_shortlist_last_verified_at = (
                existing_shortlist_last_verified_at or deleted_read_last_verified_at
            )
            existing_shortlist_moods = parse_stored_moods(existing_meta.get("moods"))
            merged_shortlist_moods = merge_moods(
                existing_shortlist_moods,
                deleted_read_moods,
            )
            existing_shortlist_pace = normalize_pace(existing_meta.get("pace"))
            merged_shortlist_pace = existing_shortlist_pace or deleted_read_pace
            if (
                merged_shortlist_tags != existing_shortlist_tags
                or merged_shortlist_owned != existing_shortlist_owned
                or merged_shortlist_book_format != existing_shortlist_book_format
                or merged_shortlist_narrator != existing_shortlist_narrator
                or merged_shortlist_translator != existing_shortlist_translator
                or merged_shortlist_content_warnings != existing_shortlist_content_warnings
                or merged_shortlist_shelf_location != existing_shortlist_shelf_location
                or merged_shortlist_acquisition_source
                != existing_shortlist_acquisition_source
                or merged_shortlist_acquired_at != existing_shortlist_acquired_at
                or merged_shortlist_purchase_price != existing_shortlist_purchase_price
                or merged_shortlist_audio_minutes != existing_shortlist_audio_minutes
                or merged_shortlist_recommended_by != existing_shortlist_recommended_by
                or merged_shortlist_copy_condition != existing_shortlist_copy_condition
                or merged_shortlist_inventory_status != existing_shortlist_inventory_status
                or merged_shortlist_last_verified_at != existing_shortlist_last_verified_at
                or merged_shortlist_moods != existing_shortlist_moods
                or merged_shortlist_pace != existing_shortlist_pace
                or merged_shortlist_original_language
                != existing_shortlist_original_language
                or merged_shortlist_country != existing_shortlist_country
            ):
                con.execute(
                    "UPDATE candidates SET tags=?, owned=?, book_format=?, narrator=?, "
                    "translator=?, content_warnings=?, shelf_location=?, "
                    "acquisition_source=?, acquired_at=?, purchase_price=?, "
                    "audio_minutes=?, recommended_by=?, copy_condition=?, "
                    "inventory_status=?, last_verified_at=?, moods=?, pace=?, original_language=?, country=?, "
                    "updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (
                        json.dumps(merged_shortlist_tags, ensure_ascii=False),
                        merged_shortlist_owned,
                        merged_shortlist_book_format,
                        merged_shortlist_narrator,
                        merged_shortlist_translator,
                        merged_shortlist_content_warnings,
                        merged_shortlist_shelf_location,
                        merged_shortlist_acquisition_source,
                        merged_shortlist_acquired_at,
                        merged_shortlist_purchase_price,
                        merged_shortlist_audio_minutes,
                        merged_shortlist_recommended_by,
                        merged_shortlist_copy_condition,
                        merged_shortlist_inventory_status,
                        merged_shortlist_last_verified_at,
                        serialize_moods_for_storage(merged_shortlist_moods),
                        merged_shortlist_pace,
                        merged_shortlist_original_language,
                        merged_shortlist_country,
                        scid,
                    ),
                )
        restored_candidates.extend(already_shortlisted_candidates)
        unmatched_candidate_ids: set[int] = set()
        for cand in unmatched_candidates:
            cid = int(cand["id"])
            unmatched_candidate_ids.add(cid)
            if int(cand.get("has_quality_row") or 0) == 1:
                stripped_flags = _strip_dynamic_flags(cand.get("flags_json"))
                if stripped_flags != str(cand.get("flags_json") or "[]"):
                    con.execute(
                        "UPDATE candidate_quality SET flags_json=?, updated_at=CURRENT_TIMESTAMP "
                        "WHERE candidate_id=?",
                        (stripped_flags, cid),
                    )
            if effective_target == "shortlist":
                if cid in imported_candidate_ids:
                    next_status = "imported"
                    con.execute(
                        "UPDATE candidates SET status='imported', tags=?, owned=?, "
                        "book_format=?, narrator=?, translator=?, content_warnings=?, "
                        "shelf_location=?, acquisition_source=?, acquired_at=?, "
                        "purchase_price=?, audio_minutes=?, recommended_by=?, "
                        "copy_condition=?, inventory_status=?, last_verified_at=?, "
                        "moods=?, pace=?, original_language=?, country=?, score_batch_id=NULL, "
                        "updated_at=CURRENT_TIMESTAMP WHERE id=?",
                        (*deleted_read_metadata_params, cid),
                    )
                    _retract_negative_explicit_feedback_outcomes(
                        con,
                        cid,
                        event_type="librarr_import",
                        source="librarr",
                    )
                    prior_import = con.execute(
                        "SELECT e.id, e.event_key, e.run_id FROM recommendation_events e "
                        "WHERE e.candidate_id=? AND e.event_type='librarr_import' "
                        f"AND {event_not_undo_compensation_sql('e', include_source=True)} "
                        f"AND {event_not_undone_feedback_sql('e', 'f')} "
                        "ORDER BY datetime(e.occurred_at) DESC, e.id DESC LIMIT 1",
                        (cid,),
                    ).fetchone()
                    if prior_import is None:
                        prior_import = con.execute(
                            "SELECT e.id, e.event_key, e.run_id FROM recommendation_events e "
                            "WHERE e.candidate_id=? AND e.event_type='librarr_import' "
                            f"AND NOT {event_not_undo_compensation_sql('e', include_source=True)} "
                            "ORDER BY datetime(e.occurred_at) DESC, e.id DESC LIMIT 1",
                            (cid,),
                        ).fetchone()
                    import_run_id: str | None = None
                    if prior_import is not None:
                        if prior_import["run_id"]:
                            candidate_import_run = str(prior_import["run_id"])
                            if _run_impression(con, candidate_import_run, cid) is not None:
                                import_run_id = candidate_import_run
                        if import_run_id is None and prior_import["event_key"]:
                            archived_import = con.execute(
                                "SELECT run_id FROM recommendation_evidence_outcomes "
                                "WHERE event_key=? AND label_kind='librarr_import' "
                                "ORDER BY event_revision DESC, id DESC LIMIT 1",
                                (str(prior_import["event_key"]),),
                            ).fetchone()
                            if (
                                archived_import is not None
                                and archived_import["run_id"]
                                and _run_impression(
                                    con, str(archived_import["run_id"]), cid
                                )
                                is not None
                            ):
                                import_run_id = str(archived_import["run_id"])
                    _record_librarr_import_in_connection(
                        con,
                        cid,
                        run_id=import_run_id,
                    )
                else:
                    next_status = "saved"
                    con.execute(
                        "UPDATE candidates SET status='saved', tags=?, owned=?, "
                        "book_format=?, narrator=?, translator=?, content_warnings=?, "
                        "shelf_location=?, acquisition_source=?, acquired_at=?, "
                        "purchase_price=?, audio_minutes=?, recommended_by=?, "
                        "copy_condition=?, inventory_status=?, last_verified_at=?, "
                        "moods=?, pace=?, original_language=?, country=?, score_batch_id=NULL, "
                        "updated_at=CURRENT_TIMESTAMP WHERE id=?",
                        (*deleted_read_metadata_params, cid),
                    )
                    _retract_negative_explicit_feedback_outcomes(
                        con,
                        cid,
                        event_type="save",
                        source="ui",
                    )
                    (
                        prior_was_saved,
                        save_run_id,
                        save_label,
                        save_label_kind,
                        save_confidence,
                        rebind_outcome_id,
                    ) = _resolve_shortlist_save_provenance(
                        con, cid, unattributed_historical_read=is_unattributed_historical_read
                    )
                    if not prior_was_saved:
                        _clear_explicit_feedback_outcomes(
                            con,
                            cid,
                            event_type="save",
                            source="ui",
                        )
                    _clear_explicit_feedback_outcomes(
                        con,
                        cid,
                        event_type="save",
                        source="ui",
                        label_kinds=("dnf",),
                        delete_live=True,
                    )
                    feedback_id = int(
                        con.execute(
                            "INSERT INTO feedback(candidate_id,action,previous_status) VALUES(?,?,?)",
                            (cid, "save", "read"),
                        ).lastrowid
                    )
                    saved_event = record_event_in_connection(
                        con,
                        event_key=f"feedback:{feedback_id}",
                        candidate_id=cid,
                        event_type="save",
                        run_id=save_run_id,
                        source="ui",
                        label=save_label,
                        label_kind=save_label_kind,
                        confidence=save_confidence,
                    )
                    if rebind_outcome_id is not None:
                        con.execute(
                            "UPDATE recommendation_outcomes SET event_id=? WHERE id=?",
                            (int(saved_event["id"]), rebind_outcome_id),
                        )
                updated_candidate_ids.append(cid)
                restored_candidates.append({"id": cid, "status": next_status})
            else:
                if _is_candidate_restorable(cand, con=con) and float(cand.get("score") or 0) > 0:
                    next_status = "recommended"
                    con.execute(
                        "UPDATE candidates SET status='recommended', tags=?, owned=?, "
                        "book_format=?, narrator=?, translator=?, content_warnings=?, "
                        "shelf_location=?, acquisition_source=?, acquired_at=?, "
                        "purchase_price=?, audio_minutes=?, recommended_by=?, "
                        "copy_condition=?, inventory_status=?, last_verified_at=?, "
                        "moods=?, pace=?, original_language=?, country=?, score_batch_id=NULL, "
                        "updated_at=CURRENT_TIMESTAMP WHERE id=?",
                        (*deleted_read_metadata_params, cid),
                    )
                else:
                    next_status = "new"
                    con.execute(
                        "UPDATE candidates SET status='new', tags=?, owned=?, "
                        "book_format=?, narrator=?, translator=?, content_warnings=?, "
                        "shelf_location=?, acquisition_source=?, acquired_at=?, "
                        "purchase_price=?, audio_minutes=?, recommended_by=?, "
                        "copy_condition=?, inventory_status=?, last_verified_at=?, "
                        "moods=?, pace=?, original_language=?, country=?, score=0, explanation='[]', "
                        "score_batch_id=NULL, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                        (*deleted_read_metadata_params, cid),
                    )
                _clear_explicit_feedback_outcomes(
                    con,
                    cid,
                    event_type="restore",
                    source="ui",
                    label_kinds=FEEDBACK_DECISION_OUTCOME_LABEL_KINDS,
                )
                feedback_id = int(
                    con.execute(
                        "INSERT INTO feedback(candidate_id,action,previous_status) VALUES(?,?,?)",
                        (cid, "restore", "read"),
                    ).lastrowid
                )
                record_event_in_connection(
                    con,
                    event_key=f"feedback:{feedback_id}",
                    candidate_id=cid,
                    event_type="restore",
                    source="ui",
                )

        if effective_target == "shortlist":
            shortlist_reconcile_ids = list(
                dict.fromkeys(
                    [
                        *(int(item["id"]) for item in unmatched_candidates),
                        *(int(item["id"]) for item in already_shortlisted_candidates),
                    ]
                )
            )
            if shortlist_reconcile_ids:
                reconcile_hidden_candidates(con, candidate_ids=shortlist_reconcile_ids)
        else:
            reconciled_unhidden_ids: set[int] = set()
            reconciled_promoted_ids: list[int] = []
            scoped_discover_ids = list(dict.fromkeys(discover_reconcile_ids))
            if scoped_discover_ids:
                reconcile_hidden_candidates(
                    con,
                    candidate_ids=scoped_discover_ids,
                    extra_work_rows=deleted_enriched_reads,
                    read_identities=deleted_enriched_reads,
                    unhidden_ids_out=reconciled_unhidden_ids,
                    promoted_ids_out=reconciled_promoted_ids,
                )
            inspect_ids = list(
                dict.fromkeys(
                    [
                        *scoped_discover_ids,
                        *sorted(reconciled_unhidden_ids),
                        *reconciled_promoted_ids,
                    ]
                )
            )
            if inspect_ids:
                id_marks = ",".join("?" for _ in inspect_ids)
                post_statuses = {
                    int(item["id"]): str(item["status"])
                    for item in con.execute(
                        f"SELECT id, status FROM candidates WHERE id IN ({id_marks})",
                        inspect_ids,
                    ).fetchall()
                }
                for cid in inspect_ids:
                    final_status = post_statuses.get(cid)
                    if final_status is None:
                        continue
                    prior_status = initial_statuses.get(cid, "hidden")
                    if final_status != prior_status:
                        updated_candidate_ids.append(cid)
                    if final_status in {"recommended", "new"} and cid not in unmatched_candidate_ids:
                        con.execute(
                            "UPDATE candidates SET tags=?, owned=?, book_format=?, "
                            "narrator=?, translator=?, content_warnings=?, shelf_location=?, "
                            "acquisition_source=?, acquired_at=?, purchase_price=?, "
                            "audio_minutes=?, recommended_by=?, copy_condition=?, "
                            "inventory_status=?, last_verified_at=?, moods=?, pace=?, original_language=?, country=?, "
                            "updated_at=CURRENT_TIMESTAMP WHERE id=?",
                            (*deleted_read_metadata_params, cid),
                        )
                    if final_status in {"recommended", "new", "saved", "imported"}:
                        restored_candidates.append({"id": cid, "status": final_status})

    _evict_profile_rated_read_vector_cache()
    clear_llm_rerank_cache(current_profile_id() or "legacy")
    job_id = enqueue_followup_job("score")
    return {
        "deleted_id": read_id,
        "id": read_id,
        "target_status": effective_target,
        "updated_candidate_ids": updated_candidate_ids,
        "restored_candidates": restored_candidates,
        "still_suppressed_by_other_read": still_suppressed_by_other_read,
        "job_id": job_id,
    }


READING_HISTORY_SCORE_MAX_LIMIT = 200
READING_HISTORY_SCORE_CONCURRENCY = 2
_RATED_READ_VECTOR_CACHE_MAX_ENTRIES = 8
# Bounded by entry count (8 LRU profiles/states); individual entries hold one
# immutable ReadProfile (retain_full_rows=False) per cached profile state.
_RATED_READ_VECTOR_CACHE: OrderedDict[tuple[object, ...], ReadProfile] = OrderedDict()
_RATED_READ_VECTOR_CACHE_LOCK = threading.Lock()
_RATED_READ_VECTOR_INFLIGHT_LOCKS: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop, dict[tuple[object, ...], list[Any]]
] = weakref.WeakKeyDictionary()
_READING_HISTORY_SCORE_SEMAPHORES: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop, tuple[int, asyncio.Semaphore]
] = weakref.WeakKeyDictionary()


@asynccontextmanager
async def _reading_history_score_slot():
    loop = asyncio.get_running_loop()
    limit = max(1, int(READING_HISTORY_SCORE_CONCURRENCY))
    with _RATED_READ_VECTOR_CACHE_LOCK:
        cached = _READING_HISTORY_SCORE_SEMAPHORES.get(loop)
        if cached is None or cached[0] != limit:
            semaphore = asyncio.Semaphore(limit)
            _READING_HISTORY_SCORE_SEMAPHORES[loop] = (limit, semaphore)
        else:
            semaphore = cached[1]
    async with semaphore:
        yield


@asynccontextmanager
async def _rated_read_vector_inflight_guard(key: tuple[object, ...]):
    loop = asyncio.get_running_loop()
    with _RATED_READ_VECTOR_CACHE_LOCK:
        per_loop = _RATED_READ_VECTOR_INFLIGHT_LOCKS.get(loop)
        if per_loop is None:
            per_loop = {}
            _RATED_READ_VECTOR_INFLIGHT_LOCKS[loop] = per_loop
        entry = per_loop.get(key)
        if entry is None:
            lock = asyncio.Lock()
            per_loop[key] = [lock, 1]
        else:
            lock = entry[0]
            entry[1] += 1
    try:
        async with lock:
            yield
    finally:
        with _RATED_READ_VECTOR_CACHE_LOCK:
            per_loop = _RATED_READ_VECTOR_INFLIGHT_LOCKS.get(loop)
            if per_loop is not None:
                entry = per_loop.get(key)
                if entry is not None:
                    entry[1] -= 1
                    if entry[1] <= 0:
                        per_loop.pop(key, None)


def _rated_read_state_digest(rated_reads: Sequence[dict[str, Any]]) -> str:
    in_worker = threading.current_thread() is not threading.main_thread()
    digest = hashlib.sha256()
    for idx, item in enumerate(rated_reads):
        if in_worker and idx and idx % 128 == 0:
            time.sleep(0.0002)
        digest.update(
            json.dumps(
                (
                    item.get("id"),
                    item.get("title"),
                    item.get("author"),
                    item.get("additional_authors"),
                    item.get("rating"),
                    item.get("read_at"),
                    item.get("isbn"),
                    item.get("openlibrary_work_id"),
                    item.get("read_metadata_work_id"),
                    item.get("read_metadata_identity_provider"),
                    item.get("read_metadata_identity_provider_id"),
                    item.get("genres"),
                    item.get("description"),
                ),
                separators=(",", ":"),
            ).encode("utf-8")
        )
        digest.update(b"\n")
    return digest.hexdigest()


def _format_read_embedding_digest(entries: Sequence[Any]) -> str:
    digest = hashlib.sha256()
    for entry in entries:
        digest.update(
            f"{entry['entity_id']}:{entry['dimensions']}:{entry['content_hash']}:{entry['byte_length']}\n".encode(
                "utf-8"
            )
        )
    return digest.hexdigest()


def _read_embedding_cache_digest(connection, backend: str, model: str) -> str:
    query = (
        "SELECT entity_id,dimensions,content_hash,LENGTH(vector) AS byte_length "
        "FROM embeddings WHERE entity_type='read' AND backend=? AND model=? "
        "ORDER BY entity_id"
    )
    entries = (
        connection.execute(query, (backend, model)).fetchall()
        if connection is not None
        else rows(query, (backend, model))
    )
    return _format_read_embedding_digest(entries)


def _compute_rated_read_cache_keys(
    rated_reads: Sequence[dict[str, Any]],
    *,
    generation: int | None = None,
) -> tuple[tuple[str, str, int], str]:
    db_path = profile_database_path().resolve()
    resolved_generation = (
        profile_restore_generation(db_path)
        if generation is None
        else int(generation)
    )
    tenant_key = (
        current_profile_id() or "legacy",
        str(db_path),
        resolved_generation,
    )
    reads_state_key = _rated_read_state_digest(rated_reads)
    return tenant_key, reads_state_key


def _verify_rated_read_cache_generation(tenant_key: tuple[object, ...]) -> None:
    db_path = str(tenant_key[1]) if len(tenant_key) > 1 else None
    verify_restore_fence(db_path)
    if len(tenant_key) > 2 and db_path is not None:
        raw_generation = tenant_key[2]
        if not isinstance(raw_generation, (int, str)):
            raise TypeError("Expected integer restore generation in rated-read cache key")
        expected_generation = int(raw_generation)
        if profile_restore_generation(db_path) != expected_generation:
            raise RestoreEpochError(
                "Profile restore generation changed during reading-history score calculation"
            )


def _cached_vectors_accepts_as_numpy(fn: Any) -> bool:
    if fn is _SCORING_CACHED_VECTORS:
        return True
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    return "_as_numpy" in params or any(
        param.kind == inspect.Parameter.VAR_KEYWORD for param in params.values()
    )


def _prepare_and_digest_rated_read_profile(
    rated_reads: Sequence[dict[str, Any]],
    computed: Sequence[Sequence[float]],
    backend: str,
    model: str,
    tenant_key: tuple[object, ...] = (),
) -> tuple[ReadProfile, str]:
    stored = prepare_read_profile(
        rated_reads,
        computed,
        retain_full_rows=False,
    )
    if isinstance(computed, list):
        while computed:
            del computed[-128:]
            if computed:
                time.sleep(0.0002)
    _verify_rated_read_cache_generation(tenant_key)
    post_digest = _read_embedding_cache_digest(None, backend, model)
    _verify_rated_read_cache_generation(tenant_key)
    return stored, post_digest


async def _cached_rated_read_profile(
    embedder,
    config: dict[str, Any],
    rated_reads: list[dict[str, Any]],
    embedding_cache_digest: str,
    *,
    precomputed_keys: tuple[tuple[object, ...], str] | None = None,
) -> ReadProfile:
    tenant_key: tuple[object, ...]
    if precomputed_keys is None:
        tenant_key, reads_state_key = await asyncio.to_thread(
            _compute_rated_read_cache_keys, rated_reads
        )
    else:
        tenant_key, reads_state_key = precomputed_keys
    embedder_base_key = (
        type(embedder).__qualname__,
        str(embedder.name),
        str(embedder.model),
        str(config.get("embedding_backend") or ""),
        str(config.get("embedding_model") or ""),
        str(getattr(embedder, "url", None) or config.get("embedding_url") or ""),
    )
    lookup_key = (tenant_key, (*embedder_base_key, embedding_cache_digest), reads_state_key)
    with _RATED_READ_VECTOR_CACHE_LOCK:
        cached = _RATED_READ_VECTOR_CACHE.get(lookup_key)
        if cached is not None:
            _RATED_READ_VECTOR_CACHE.move_to_end(lookup_key)
            return cached

    async with _rated_read_vector_inflight_guard((tenant_key, embedder_base_key, reads_state_key)):
        with _RATED_READ_VECTOR_CACHE_LOCK:
            cached = _RATED_READ_VECTOR_CACHE.get(lookup_key)
            if cached is not None:
                _RATED_READ_VECTOR_CACHE.move_to_end(lookup_key)
                return cached
            has_tenant_entry = any(
                existing_key and existing_key[0] == tenant_key
                for existing_key in _RATED_READ_VECTOR_CACHE
            )
        if has_tenant_entry:
            refreshed_digest = await asyncio.to_thread(
                _read_embedding_cache_digest, None, embedder.name, embedder.model
            )
            refreshed_key = (
                tenant_key,
                (*embedder_base_key, refreshed_digest),
                reads_state_key,
            )
            with _RATED_READ_VECTOR_CACHE_LOCK:
                cached = _RATED_READ_VECTOR_CACHE.get(refreshed_key)
                if cached is not None:
                    _RATED_READ_VECTOR_CACHE.move_to_end(refreshed_key)
                    return cached

        expected_fence = embedding_target_fence_from_settings(config)
        extra_kwargs = (
            {"_as_numpy": True}
            if _cached_vectors_accepts_as_numpy(cached_vectors)
            else {}
        )
        try:
            with embedding_target_fence_scope(expected_fence):
                computed = await cached_vectors(
                    embedder, "read", rated_reads, **extra_kwargs
                )
        except (EmbeddingTargetSupersededError, JobClaimError) as exc:
            if isinstance(exc, JobClaimError):
                verify_restore_fence()
            _verify_rated_read_cache_generation(tenant_key)
            with embedding_target_fence_scope(None):
                computed = await cached_vectors(
                    embedder, "read", rated_reads, persist=False, **extra_kwargs
                )
            stored_ephemeral, _ = await asyncio.to_thread(
                _prepare_and_digest_rated_read_profile,
                rated_reads,
                computed,
                embedder.name,
                embedder.model,
                tenant_key,
            )
            _verify_rated_read_cache_generation(tenant_key)
            return stored_ephemeral
        stored, post_digest = await asyncio.to_thread(
            _prepare_and_digest_rated_read_profile,
            rated_reads,
            computed,
            embedder.name,
            embedder.model,
            tenant_key,
        )
        _verify_rated_read_cache_generation(tenant_key)
        store_key = (tenant_key, (*embedder_base_key, post_digest), reads_state_key)
        with _RATED_READ_VECTOR_CACHE_LOCK:
            _RATED_READ_VECTOR_CACHE[store_key] = stored
            _RATED_READ_VECTOR_CACHE.move_to_end(store_key)
            while len(_RATED_READ_VECTOR_CACHE) > _RATED_READ_VECTOR_CACHE_MAX_ENTRIES:
                _RATED_READ_VECTOR_CACHE.popitem(last=False)
        return stored


def _load_reading_history_rater_inputs(
    connection: sqlite3.Connection | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    if connection is None:
        with connect() as owned:
            return _load_reading_history_rater_inputs(owned)
    config = private_settings(connection)
    raw_rated_reads = [
        dict(item)
        for item in connection.execute(
            "SELECT * FROM reads WHERE rating > 0 AND rating <= 5 "
            "AND COALESCE(exclude_from_recommendations, 0) = 0 ORDER BY id"
        ).fetchall()
    ]
    verified_metadata_rows = load_verified_read_metadata_rows_in_connection(connection)
    rated_reads = read_identity_rows_with_current_verified_work_ids(
        raw_rated_reads, verified_metadata_rows
    )
    read_embedding_rows = [
        dict(item)
        for item in connection.execute(
            "SELECT backend,model,entity_id,dimensions,content_hash,LENGTH(vector) AS byte_length "
            "FROM embeddings WHERE entity_type='read' ORDER BY backend,model,entity_id"
        ).fetchall()
    ]
    return config, rated_reads, read_embedding_rows


def _verified_candidate_confidence(candidate: dict[str, Any]) -> float | None:
    status = str(candidate.get("quality_status") or "").strip().casefold()
    try:
        quality_score = float(candidate.get("quality_score") or 0.0)
    except (TypeError, ValueError):
        quality_score = 0.0
    if status == "accepted":
        return quality_score if quality_score > 0.0 else 0.85
    if status != "rejected":
        return None
    try:
        parsed_flags = json.loads(candidate.get("quality_flags_json") or "[]")
    except (TypeError, ValueError, json.JSONDecodeError):
        parsed_flags = []
    flags = (
        {str(flag) for flag in parsed_flags if isinstance(flag, str)}
        if isinstance(parsed_flags, list)
        else set()
    )
    if not (flags & _OVERLAP_REJECTION_FLAGS):
        return None
    has_verified_identity = bool(
        str(candidate.get("quality_openlibrary_work_id") or "").strip()
        or str(candidate.get("quality_work_id") or "").strip()
        or str(candidate.get("quality_provider") or "").strip()
        or str(candidate.get("quality_audit_version") or "").strip()
        == "builtin-curated-v1"
    )
    if has_verified_identity:
        return quality_score if quality_score > 0.0 else 0.85
    if quality_score >= 0.82:
        audited_at = str(candidate.get("quality_audited_at") or "").strip()
        try:
            title_match = float(candidate.get("quality_title_match") or 0.0)
            author_match = float(candidate.get("quality_author_match") or 0.0)
        except (TypeError, ValueError):
            title_match = 0.0
            author_match = 0.0
        if audited_at and (title_match < 0.82 or author_match < 0.65):
            return None
        return quality_score
    return None


def _verified_read_metadata_for_scoring(
    read: dict[str, Any],
) -> dict[str, Any] | None:
    if read.get("rm_read_id") is None:
        return None
    if str(read.get("rm_identity_hash") or "") != read_metadata_identity_hash(read):
        return None
    raw_verified_work_id = str(read.get("rm_verified_work_id") or "").strip()
    provider = str(read.get("rm_identity_provider") or "").strip()
    provider_id = str(read.get("rm_identity_provider_id") or "").strip()
    if not raw_verified_work_id and not (provider and provider_id):
        return None
    canonical_meta_work_id = book_openlibrary_work_id(
        {"openlibrary_work_id": raw_verified_work_id}
    )
    current_work_id = book_openlibrary_work_id(read)
    if (
        current_work_id
        and canonical_meta_work_id
        and current_work_id != canonical_meta_work_id
    ):
        return None
    if provider.casefold() == "openlibrary" and raw_verified_work_id:
        canonical_provider_work_id = book_openlibrary_work_id(
            {"openlibrary_work_id": provider_id}
        )
        if provider_id and canonical_meta_work_id != canonical_provider_work_id:
            return None
    raw_cover_url = str(read.get("rm_cover_url") or "").strip()
    verified_cover_url: str | None = None
    if raw_cover_url:
        try:
            parsed_cover = urlparse(raw_cover_url)
            if parsed_cover.scheme.lower() in {"http", "https"} and parsed_cover.hostname:
                verified_cover_url = raw_cover_url
        except ValueError:
            pass  # A malformed stored URL must not break the whole history.
    return {
        "description": str(read.get("rm_description") or ""),
        "genres": read.get("rm_genres") or "[]",
        "cover_url": verified_cover_url,
        "catalog_confidence": 1.0,
    }


_SQLITE_MAX_INTEGER = (1 << 63) - 1
_POSITIVE_SCORE_ID_RE = re.compile(r"[1-9]\d*")


def _parse_reading_history_score_ids(raw_values: Sequence[str | int]) -> list[int]:
    tokens: list[str] = []
    for raw in raw_values:
        if isinstance(raw, bool):
            raise HTTPException(400, "Invalid reading history score IDs.")
        if isinstance(raw, int):
            if raw < 1 or raw > _SQLITE_MAX_INTEGER:
                raise HTTPException(400, "Invalid reading history score IDs.")
            tokens.append(str(raw))
            continue
        if not isinstance(raw, str):
            raise HTTPException(400, "Invalid reading history score IDs.")
        parts = raw.split(",")
        if not parts or any(not part.strip() for part in parts):
            raise HTTPException(400, "Invalid reading history score IDs.")
        tokens.extend(part.strip() for part in parts)
    if not (1 <= len(tokens) <= READING_HISTORY_SCORE_MAX_LIMIT):
        raise HTTPException(400, "Invalid reading history score IDs.")
    parsed: list[int] = []
    for token in tokens:
        if not token.isascii() or not _POSITIVE_SCORE_ID_RE.fullmatch(token):
            raise HTTPException(400, "Invalid reading history score IDs.")
        value = int(token)
        if value < 1 or value > _SQLITE_MAX_INTEGER:
            raise HTTPException(400, "Invalid reading history score IDs.")
        parsed.append(value)
    return list(dict.fromkeys(parsed))


def _load_reading_history_score_inputs(
    offset: int,
    limit: int,
    requested_ids: Sequence[int] | None = None,
) -> tuple[
    list[dict[str, Any]],
    list[dict[str, Any]],
    dict[str, Any],
    list[dict[str, Any]],
    list[dict[str, Any]],
    int,
]:
    reads_recent_order_prefixed = READS_RECENT_ORDER_SQL.replace(
        "read_at", "r.read_at"
    ).replace("created_at", "r.created_at").replace("id DESC", "r.id DESC")
    read_with_meta_select = (
        "SELECT r.id,r.title,r.author,r.rating,r.read_at,r.isbn,"
        "r.source,r.created_at,r.openlibrary_work_id,r.additional_authors,"
        "m.read_id AS rm_read_id,m.verified_work_id AS rm_verified_work_id,"
        "m.identity_provider AS rm_identity_provider,"
        "m.identity_provider_id AS rm_identity_provider_id,"
        "m.identity_hash AS rm_identity_hash,"
        "m.description AS rm_description,m.genres AS rm_genres "
        "FROM reads r "
        "LEFT JOIN read_metadata m ON m.read_id=r.id "
    )
    read_only_select = (
        "SELECT id,title,author,rating,read_at,isbn,source,created_at,"
        "openlibrary_work_id,additional_authors FROM reads "
    )
    with connect() as connection:
        loaded_generation = profile_restore_generation()
        if requested_ids is not None:
            unique_ids = list(dict.fromkeys(requested_ids))
            if not unique_ids:
                return [], [], {}, [], [], loaded_generation
            id_placeholders = ",".join("?" for _ in unique_ids)
            try:
                rows_by_id = {
                    int(item["id"]): dict(item)
                    for item in connection.execute(
                        f"{read_with_meta_select}WHERE r.id IN ({id_placeholders})",
                        unique_ids,
                    ).fetchall()
                }
            except sqlite3.OperationalError as exc:
                if "no such table: read_metadata" not in str(exc).casefold():
                    raise
                rows_by_id = {
                    int(item["id"]): dict(item)
                    for item in connection.execute(
                        f"{read_only_select}WHERE id IN ({id_placeholders})",
                        unique_ids,
                    ).fetchall()
                }
            items = [
                rows_by_id[read_id]
                for read_id in unique_ids
                if read_id in rows_by_id
            ]
        else:
            try:
                items = [
                    dict(item)
                    for item in connection.execute(
                        f"{read_with_meta_select}"
                        f"ORDER BY {reads_recent_order_prefixed} LIMIT ? OFFSET ?",
                        (limit, offset),
                    ).fetchall()
                ]
            except sqlite3.OperationalError as exc:
                if "no such table: read_metadata" not in str(exc).casefold():
                    raise
                items = [
                    dict(item)
                    for item in connection.execute(
                        f"{read_only_select}"
                        f"ORDER BY {READS_RECENT_ORDER_SQL} LIMIT ? OFFSET ?",
                        (limit, offset),
                    ).fetchall()
                ]
        if not items:
            return [], [], {}, [], [], loaded_generation
        quality_projection = _non_quarantine_quality_identity_projection(connection)
        existing_candidates = [
            dict(item)
            for item in connection.execute(
                "SELECT c.id,c.title,c.author,c.description,c.genres,c.status,"
                "c.source_url,c.isbn13,c.isbn10,"
                "q.quality_score,q.flags_json AS quality_flags_json,"
                "q.audited_at AS quality_audited_at,"
                "q.title_match AS quality_title_match,"
                "q.author_match AS quality_author_match,"
                f"{quality_projection},"
                "s.weight source_weight,s.name source_name "
                "FROM candidates c "
                "JOIN candidate_quality q ON q.candidate_id=c.id "
                "LEFT JOIN sources s ON s.id=c.source_id "
                "WHERE q.quality_status='accepted' OR ("
                "q.quality_status='rejected' AND ("
                "q.flags_json LIKE '%\"read_overlap\"%' OR "
                "q.flags_json LIKE '%\"shortlisted_overlap\"%' OR "
                "q.flags_json LIKE '%\"duplicate_identity\"%'"
                ")) "
                "ORDER BY CASE WHEN q.quality_status='accepted' THEN 0 ELSE 1 END,"
                "CASE WHEN c.status!='new' THEN 0 ELSE 1 END,"
                "c.updated_at DESC,c.id DESC"
            ).fetchall()
        ]
        config, rated_reads, read_embedding_rows = _load_reading_history_rater_inputs(
            connection
        )
    return (
        items,
        existing_candidates,
        config,
        rated_reads,
        read_embedding_rows,
        loaded_generation,
    )


def _prepare_reading_history_scoring_context(
    items: list[dict[str, Any]],
    existing_candidates: list[dict[str, Any]],
    config: dict[str, Any],
    rated_reads: list[dict[str, Any]],
    read_embedding_rows: list[dict[str, Any]],
    loaded_generation: int | None = None,
):
    in_worker = threading.current_thread() is not threading.main_thread()
    slice_metadata_rows = [
        {
            "read_id": item["id"],
            "verified_work_id": item.get("rm_verified_work_id") or "",
            "identity_provider": item.get("rm_identity_provider") or "",
            "identity_provider_id": item.get("rm_identity_provider_id") or "",
            "identity_hash": item.get("rm_identity_hash") or "",
        }
        for item in items
        if item.get("rm_read_id") is not None
        and str(item.get("rm_verified_work_id") or "").strip()
    ]
    projected_items = read_identity_rows_with_current_verified_work_ids(
        items, slice_metadata_rows
    )
    verified_candidates: list[dict[str, Any]] = []
    for idx, candidate in enumerate(existing_candidates):
        if in_worker and idx and idx % 64 == 0:
            time.sleep(0.0002)
        confidence = _verified_candidate_confidence(candidate)
        if confidence is None:
            continue
        enriched = dict(candidate)
        enriched["_verified_confidence"] = confidence
        verified_candidates.append(enriched)

    matches_by_read_id = match_candidates_by_read_id(
        projected_items, verified_candidates
    )
    virtual_candidates = []
    for idx, item in enumerate(items):
        if in_worker and idx and idx % 64 == 0:
            time.sleep(0.0002)
        matched_list = matches_by_read_id.get(int(item["id"]), ())
        matched = matched_list[0] if matched_list else None
        verified_meta = _verified_read_metadata_for_scoring(item)

        cand_description = str(matched.get("description") or "") if matched else ""
        meta_description = verified_meta["description"] if verified_meta else ""
        description = cand_description if cand_description.strip() else meta_description

        cand_genres = matched.get("genres", "[]") if matched else "[]"
        meta_genres = verified_meta["genres"] if verified_meta else "[]"
        genres = cand_genres if normalize_subjects(cand_genres) else meta_genres

        cand_conf = float(matched["_verified_confidence"]) if matched else 0.0
        meta_conf = float(verified_meta["catalog_confidence"]) if verified_meta else 0.0
        catalog_confidence = (
            max(cand_conf, meta_conf) if (matched or verified_meta) else 0.0
        )

        virtual = {
            "id": -int(item["id"]),
            "title": item["title"],
            "author": item["author"],
            "description": description,
            "genres": genres,
            "source_weight": (matched.get("source_weight") or 1) if matched else 1,
            "catalog_confidence": catalog_confidence,
        }
        if item.get("additional_authors"):
            virtual["additional_authors"] = item["additional_authors"]
        if matched:
            virtual["source_name"] = matched.get("source_name") or ""
        virtual_candidates.append(virtual)

    embedder = get_embedder(
        config.get("embedding_backend"),
        config.get("embedding_model"),
        config.get("embedding_url"),
        config.get("embedding_api_key"),
    )
    embedding_cache_digest = _format_read_embedding_digest(
        [
            entry
            for entry in read_embedding_rows
            if entry["backend"] == embedder.name and entry["model"] == embedder.model
        ]
    )
    precomputed_keys = _compute_rated_read_cache_keys(
        rated_reads, generation=loaded_generation
    )
    return virtual_candidates, embedder, embedding_cache_digest, precomputed_keys


def _rank_and_format_reading_history_scores(
    items: list[dict[str, Any]],
    read_profile: ReadProfile,
    virtual_candidates: list[dict[str, Any]],
    candidate_vectors: Sequence[Sequence[float]],
) -> list[dict[str, Any]]:
    ranked = rank_candidates_with_profile(
        read_profile,
        virtual_candidates,
        candidate_vectors,
        exclude_candidate_identity=True,
    )
    ranked_by_id = {int(item["id"]): item for item in ranked}
    return [
        {
            "id": int(item["id"]),
            "algorithm_score": ranked_by_id.get(-int(item["id"]), {}).get("score", 50.0),
            "algorithm_explanation": ranked_by_id.get(-int(item["id"]), {}).get(
                "explanation", []
            ),
            "metadata_confidence": ranked_by_id.get(-int(item["id"]), {}).get(
                "metadata_confidence", 1.0
            ),
        }
        for item in items
    ]


@app.get("/api/reading-history/scores")
@fenced_async
async def reading_history_scores(
    ids: Annotated[list[str] | None, Query()] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[
        int,
        Query(ge=1, le=READING_HISTORY_SCORE_MAX_LIMIT),
    ] = READING_HISTORY_SCORE_MAX_LIMIT,
):
    """Rank a bounded slice of read books against the current reading profile."""
    requested_ids = (
        _parse_reading_history_score_ids(ids) if ids is not None else None
    )
    async with _reading_history_score_slot():
        (
            items,
            existing_candidates,
            config,
            rated_reads,
            read_embedding_rows,
            loaded_generation,
        ) = await asyncio.to_thread(
            _load_reading_history_score_inputs, offset, limit, requested_ids
        )
        if not items:
            return []

        try:
            (
                virtual_candidates,
                embedder,
                embedding_cache_digest,
                precomputed_keys,
            ) = await asyncio.to_thread(
                _prepare_reading_history_scoring_context,
                items,
                existing_candidates,
                config,
                rated_reads,
                read_embedding_rows,
                loaded_generation,
            )
            read_profile = await _cached_rated_read_profile(
                embedder,
                config,
                rated_reads,
                embedding_cache_digest,
                precomputed_keys=precomputed_keys,
            )
            extra_kwargs = (
                {"_as_numpy": True}
                if _cached_vectors_accepts_as_numpy(cached_vectors)
                else {}
            )
            candidate_vectors = await cached_vectors(
                embedder,
                "read_candidate",
                virtual_candidates,
                persist=False,
                expected_dimensions=read_profile.dimensions or None,
                **extra_kwargs,
            )
            _verify_rated_read_cache_generation(precomputed_keys[0])
            return await asyncio.to_thread(
                _rank_and_format_reading_history_scores,
                items,
                read_profile,
                virtual_candidates,
                candidate_vectors,
            )
        except RestoreEpochError:
            raise
        except Exception:
            LOGGER.exception("Could not calculate current-profile reading history scores")
            raise

def _candidate_quality_identity_projection(
    connection=None,
    *,
    exclude_quarantined: bool = False,
) -> str:
    return candidate_quality_identity_projection(
        connection, exclude_quarantined=exclude_quarantined
    )


_READ_IDENTITY_CACHE_MAX_ENTRIES = 8
_READ_IDENTITY_CACHE: OrderedDict[
    str, tuple[bytes, ReadIdentityIndex, list[dict[str, Any]]]
] = OrderedDict()
_READ_IDENTITY_CACHE_LOCK = threading.Lock()


def _cached_recommendation_read_context(read_rows, read_metadata_rows):
    # Fingerprint the actual inputs so external edits, restores, and uncommitted
    # changes on the caller's connection all produce the correct index.
    fingerprint = hashlib.sha256(
        json.dumps((read_rows, read_metadata_rows), separators=(",", ":"), sort_keys=True).encode()
    ).digest()
    database_path = str(profile_database_path().resolve())
    with _READ_IDENTITY_CACHE_LOCK:
        cached = _READ_IDENTITY_CACHE.get(database_path)
        if cached is not None and cached[0] == fingerprint:
            _READ_IDENTITY_CACHE.move_to_end(database_path)
            return cached[1], cached[2]

    projected = read_identity_rows_with_current_verified_work_ids(read_rows, read_metadata_rows)
    started_series = StartedSeriesIndex.from_reads(projected)
    index = dataclass_replace(
        ReadIdentityIndex.from_reads(projected),
        started_series=started_series,
    )
    with _READ_IDENTITY_CACHE_LOCK:
        _READ_IDENTITY_CACHE[database_path] = (fingerprint, index, projected)
        _READ_IDENTITY_CACHE.move_to_end(database_path)
        if len(_READ_IDENTITY_CACHE) > _READ_IDENTITY_CACHE_MAX_ENTRIES:
            _READ_IDENTITY_CACHE.popitem(last=False)
    return index, projected


def _load_recommendation_read_context(connection=None):
    fetch = (
        lambda sql, values=(): [dict(item) for item in connection.execute(sql, values).fetchall()]
        if connection is not None
        else rows(sql, values)
    )
    read_rows = fetch("SELECT * FROM reads ORDER BY COALESCE(read_at, created_at) DESC, id DESC")
    try:
        read_metadata_rows = fetch(
            "SELECT read_id,verified_work_id,identity_provider,identity_provider_id,identity_hash "
            "FROM read_metadata WHERE verified_work_id!='' ORDER BY read_id"
        )
    except sqlite3.OperationalError as exc:
        if "no such table: read_metadata" not in str(exc).casefold():
            raise
        read_metadata_rows = []
    return _cached_recommendation_read_context(read_rows, read_metadata_rows)


def _shortlist_matches_keys(
    shortlisted_index,
    exact_keys: set[tuple[str, ...]],
    prefix_keys: set[tuple[str, ...]],
) -> bool:
    if hasattr(shortlisted_index, "matches_keys"):
        return bool(shortlisted_index.matches_keys(exact_keys, prefix_keys))
    return bool((exact_keys | prefix_keys) & shortlisted_index)


class _ShortlistIdentityIndex(WorkIdentityIndex):
    __slots__ = ("visible_shortlist_ids",)

    def __init__(
        self,
        *,
        exact_keys: set[tuple[str, ...]] | None = None,
        prefix_keys: set[tuple[str, ...]] | None = None,
        visible_shortlist_ids: frozenset[int] = frozenset(),
    ):
        super().__init__(
            exact_keys=set() if exact_keys is None else exact_keys,
            prefix_keys=set() if prefix_keys is None else prefix_keys,
        )
        self.visible_shortlist_ids = visible_shortlist_ids

    def copy(self) -> "_ShortlistIdentityIndex":
        return _ShortlistIdentityIndex(
            exact_keys=set(self.exact_keys),
            prefix_keys=set(self.prefix_keys),
            visible_shortlist_ids=self.visible_shortlist_ids,
        )


_NON_MUTED_RECOMMENDATION_STATUSES = frozenset(
    {"saved", "imported", "decisions", "rejected", "maybe_later", "dnf"}
)


def _status_applies_muted_series(status: str | None) -> bool:
    return status not in _NON_MUTED_RECOMMENDATION_STATUSES


def _resolve_started_series(
    *,
    identity_context=None,
    connection=None,
    exclude_muted: bool = False,
) -> StartedSeriesIndex:
    resolved: StartedSeriesIndex | None = None
    if identity_context is not None:
        read_index = identity_context[0]
        cached = getattr(read_index, "started_series", None)
        if cached is not None:
            resolved = cached
    if resolved is None:
        try:
            read_index, _ = _load_recommendation_read_context(connection)
            if read_index.started_series is not None:
                resolved = read_index.started_series
        except sqlite3.OperationalError:
            pass
    if resolved is None:
        return StartedSeriesIndex.empty()
    if exclude_muted and (resolved.entries or resolved.eponymous_titles):
        muted_series = muted_series_list(connection=connection)
        if muted_series:
            return resolved.without_muted(muted_series)
    return resolved


def _resolve_read_author_keys(
    *,
    identity_context=None,
    connection=None,
) -> frozenset[str]:
    if identity_context is not None:
        read_index = identity_context[0]
        cached = getattr(read_index, "read_author_keys", None)
        if cached is not None:
            return cached
    try:
        read_index, _ = _load_recommendation_read_context(connection)
        return read_index.read_author_keys
    except sqlite3.OperationalError:
        pass
    return frozenset()


def _recommendation_identity_context(connection=None, *, read_index=None):
    if read_index is None:
        read_index, _ = _load_recommendation_read_context(connection)
    elif getattr(read_index, "started_series", None) is None:
        try:
            loaded_read_index, _ = _load_recommendation_read_context(connection)
            if isinstance(read_index, ReadIdentityIndex):
                read_index = dataclass_replace(
                    read_index,
                    started_series=loaded_read_index.started_series,
                )
        except sqlite3.OperationalError:
            pass
    fetch = (
        lambda sql, values=(): [dict(item) for item in connection.execute(sql, values).fetchall()]
        if connection is not None
        else rows(sql, values)
    )
    projection = _candidate_quality_identity_projection(connection)
    shortlisted_index = _ShortlistIdentityIndex()
    visible_shortlist_ids: set[int] = set()
    for item in fetch(
        f"SELECT c.*,{projection} "
        "FROM candidates c LEFT JOIN candidate_quality q ON q.candidate_id=c.id "
        "WHERE c.status IN ('saved','imported')"
    ):
        projected = _projected_verified_identity_row(item)
        exact_keys, prefix_keys = book_row_exact_and_prefix_match_keys(projected)
        if read_index.matches(projected, candidate_keys=(exact_keys, prefix_keys)):
            continue
        shortlisted_index.add_keys(exact_keys, prefix_keys)
        if item.get("id") is not None:
            visible_shortlist_ids.add(int(item["id"]))
    shortlisted_index.visible_shortlist_ids = frozenset(visible_shortlist_ids)
    return read_index, shortlisted_index


def _enabled_candidate_sources_by_id(
    candidate_ids: Sequence[int],
    *,
    connection=None,
) -> dict[int, dict[str, Any]]:
    unique_ids = list(dict.fromkeys(int(cid) for cid in candidate_ids))
    if not unique_ids or not has_candidate_sources_table(connection):
        return {}
    source_cols = ingestion._sources_table_columns(connection)
    weight_expr = "s.weight" if "weight" in source_cols else "1.0"
    kind_expr = "s.kind" if "kind" in source_cols else "'web'"
    enabled_expr = "s.enabled" if "enabled" in source_cols else "1"
    url_expr = "s.url" if "url" in source_cols else "''"
    enabled_by_candidate: dict[int, dict[str, Any]] = {}
    for start in range(0, len(unique_ids), 400):
        batch = unique_ids[start : start + 400]
        placeholders = ",".join("?" for _ in batch)
        sql = (
            f"SELECT cs.candidate_id AS candidate_id, s.id, s.name, {url_expr} AS url, "
            f"cs.source_url AS candidate_source_url, {weight_expr} AS weight "
            "FROM candidate_sources cs "
            "JOIN sources s ON s.id = cs.source_id "
            f"WHERE cs.candidate_id IN ({placeholders}) AND {enabled_expr} = 1 "
            "ORDER BY cs.candidate_id ASC, "
            f"CASE WHEN {kind_expr} != 'association' THEN 1 ELSE 0 END DESC, "
            f"{weight_expr} DESC, s.id ASC"
        )
        fetched = (
            [dict(row_item) for row_item in connection.execute(sql, batch).fetchall()]
            if connection is not None
            else rows(sql, batch)
        )
        for source_row in fetched:
            cid = int(source_row["candidate_id"])
            enabled_by_candidate.setdefault(cid, source_row)
    return enabled_by_candidate


def _enabled_candidate_cover_urls_by_id(
    candidate_ids: Sequence[int],
    *,
    connection=None,
) -> dict[int, tuple[str, ...]]:
    unique_ids = list(dict.fromkeys(int(cid) for cid in candidate_ids))
    if not unique_ids or not has_candidate_sources_table(connection):
        return {}
    source_cols = ingestion._sources_table_columns(connection)
    weight_expr = "s.weight" if "weight" in source_cols else "1.0"
    kind_expr = "s.kind" if "kind" in source_cols else "'web'"
    enabled_expr = "s.enabled" if "enabled" in source_cols else "1"
    url_expr = "s.url" if "url" in source_cols else "''"
    urls_by_candidate: dict[int, list[str]] = {}
    for start in range(0, len(unique_ids), 400):
        batch = unique_ids[start : start + 400]
        placeholders = ",".join("?" for _ in batch)
        sql = (
            f"SELECT cs.candidate_id AS candidate_id, cs.source_url AS candidate_source_url, {url_expr} AS url "
            "FROM candidate_sources cs "
            "JOIN sources s ON s.id = cs.source_id "
            f"WHERE cs.candidate_id IN ({placeholders}) AND {enabled_expr} = 1 "
            "ORDER BY cs.candidate_id ASC, "
            f"CASE WHEN {kind_expr} != 'association' THEN 1 ELSE 0 END DESC, "
            f"{weight_expr} DESC, s.id ASC"
        )
        fetched = (
            [dict(row_item) for row_item in connection.execute(sql, batch).fetchall()]
            if connection is not None
            else rows(sql, batch)
        )
        for source_row in fetched:
            cid = int(source_row["candidate_id"])
            bucket = urls_by_candidate.setdefault(cid, [])
            for raw_url in (source_row.get("candidate_source_url"), source_row.get("url")):
                cleaned = str(raw_url or "").strip()
                if cleaned and cleaned not in bucket:
                    bucket.append(cleaned)
    return {cid: tuple(urls) for cid, urls in urls_by_candidate.items() if urls}


def _attach_enabled_candidate_cover_urls(
    items: list[dict[str, Any]],
    *,
    connection=None,
) -> list[dict[str, Any]]:
    if not items:
        return items
    candidate_ids = [
        int(item["id"])
        for item in items
        if item.get("id") is not None
    ]
    if not candidate_ids:
        return items
    cover_urls_by_id = _enabled_candidate_cover_urls_by_id(
        candidate_ids, connection=connection
    )
    for item in items:
        raw_id = item.get("id")
        if raw_id is not None:
            item["_enabled_cover_urls"] = cover_urls_by_id.get(int(raw_id), ())
    return items


def _primary_source_filters_by_id(
    source_ids: Sequence[int],
    *,
    connection=None,
) -> dict[int, Any]:
    unique_ids = list(dict.fromkeys(int(sid) for sid in source_ids))
    if not unique_ids:
        return {}
    source_cols = ingestion._sources_table_columns(connection)
    if "filters" not in source_cols:
        return {}
    filters_by_id: dict[int, Any] = {}
    for start in range(0, len(unique_ids), 400):
        batch = unique_ids[start : start + 400]
        placeholders = ",".join("?" for _ in batch)
        sql = f"SELECT id, filters FROM sources WHERE id IN ({placeholders})"
        fetched = (
            [dict(row_item) for row_item in connection.execute(sql, batch).fetchall()]
            if connection is not None
            else rows(sql, batch)
        )
        for source_row in fetched:
            filters_by_id[int(source_row["id"])] = source_row.get("filters")
    return filters_by_id


def _enrich_candidate_source_eligibility(
    items: list[dict[str, Any]],
    *,
    connection=None,
    coalesce_null_quality: bool = False,
) -> list[dict[str, Any]]:
    if not items:
        return items
    eligible_sources = resolve_eligible_candidate_sources(items, con=connection)
    blocked_ids = [
        int(item["id"])
        for item in items
        if item.get("id") is not None and int(item["id"]) not in eligible_sources
    ]
    fallback_enabled_sources = _enabled_candidate_sources_by_id(
        blocked_ids, connection=connection
    )
    disabled_primary_source_ids = [
        int(item["source_id"])
        for item in items
        if item.get("id") is not None
        and int(item["id"]) not in eligible_sources
        and int(item["id"]) not in fallback_enabled_sources
        and not bool(item.get("source_enabled"))
        and item.get("source_id") is not None
    ]
    primary_filters = _primary_source_filters_by_id(
        disabled_primary_source_ids, connection=connection
    )
    enriched: list[dict[str, Any]] = []
    for item in items:
        if coalesce_null_quality and item.get("quality_status") is None:
            item["quality_status"] = "pending"
        raw_id = item.get("id")
        if raw_id is not None:
            cid = int(raw_id)
            attributed_source = eligible_sources.get(
                cid
            ) or fallback_enabled_sources.get(cid)
            if cid in eligible_sources:
                item["source_filter_eligible"] = True
            elif (
                attributed_source is not None
                or bool(item.get("source_enabled"))
                or item.get("source_id") is None
            ):
                item["source_filter_eligible"] = False
            else:
                src_id = int(item["source_id"])
                item["source_filter_eligible"] = (
                    genres_match_source_filters(
                        item.get("genres"),
                        primary_filters.get(src_id),
                        allow_untagged=False,
                    )
                    if src_id in primary_filters
                    else True
                )
            if attributed_source is not None:
                item = apply_eligible_source_attribution(item, attributed_source)
        else:
            item["source_filter_eligible"] = True
        enriched.append(item)
    return enriched


def _enrich_decision_archive_rows(
    items: list[dict[str, Any]],
    *,
    connection=None,
) -> list[dict[str, Any]]:
    return _enrich_candidate_source_eligibility(
        items,
        connection=connection,
        coalesce_null_quality=True,
    )


def _candidate_eligibility_patches(*, connection=None) -> list[dict[str, Any]]:
    def _load(con) -> list[dict[str, Any]]:
        quality_identity = _candidate_quality_identity_projection(con)
        sql = (
            "SELECT c.id, c.title, c.author, c.release_date, c.genres, c.explanation, "
            "c.status, c.source_id, s.name AS source_name, "
            f"COALESCE(s.enabled, 0) AS source_enabled, {quality_identity} "
            "FROM candidates c "
            "LEFT JOIN sources s ON s.id = c.source_id "
            "LEFT JOIN candidate_quality q ON q.candidate_id = c.id "
            "WHERE c.status IN ('recommended', 'saved', 'imported', 'maybe_later', 'dnf') "
            f"OR {active_rejected_candidate_sql('c', 'f')} "
            "ORDER BY c.id ASC"
        )
        fetched = [dict(item) for item in con.execute(sql).fetchall()]
        if not fetched:
            return []
        enriched = _enrich_candidate_source_eligibility(
            fetched,
            connection=con,
            coalesce_null_quality=True,
        )
        patches: list[dict[str, Any]] = []
        for item in enriched:
            cid = int(item["id"])
            raw_genres = _parse_json_list(item.get("genres"))
            genres = normalize_subjects(raw_genres, limit=8)
            explanation = normalize_explanation_items(
                _parse_json_list(item.get("explanation")),
                genres=genres,
                author=item.get("author"),
                release_date=item.get("release_date"),
            )
            patches.append(
                {
                    "id": cid,
                    "source_id": item.get("source_id"),
                    "source_name": item.get("source_name"),
                    "source_enabled": bool(item.get("source_enabled", 1)),
                    "source_filter_eligible": bool(
                        item.get("source_filter_eligible", True)
                    ),
                    "quality_status": item.get("quality_status"),
                    "explanation": explanation,
                }
            )
        return patches

    if connection is not None:
        return _load(connection)
    with connect() as read_con:
        return _load(read_con)


def _load_similarity_anchor_row(
    con,
    *,
    entity_type: Literal["read", "candidate"],
    entity_id: int,
) -> dict[str, Any] | None:
    if entity_type == "read":
        fetched = con.execute(
            "SELECT * FROM reads WHERE id = ?",
            (entity_id,),
        ).fetchone()
        return dict(fetched) if fetched is not None else None
    projection = _candidate_quality_identity_projection(con)
    fetched = con.execute(
        f"SELECT c.*, {projection} "
        "FROM candidates c "
        "LEFT JOIN candidate_quality q ON q.candidate_id = c.id "
        "WHERE c.id = ?",
        (entity_id,),
    ).fetchone()
    return dict(fetched) if fetched is not None else None


def _validate_similarity_anchor_params(
    *,
    similar_to_read: int | None = None,
    similar_to_candidate: int | None = None,
    similar_to_list: int | None = None,
) -> None:
    provided = sum(
        param is not None
        for param in (similar_to_read, similar_to_candidate, similar_to_list)
    )
    if provided > 1:
        raise HTTPException(
            status_code=400,
            detail=(
                "Choose only one of similar_to_read, similar_to_candidate, "
                "or similar_to_list."
            ),
        )


def _apply_similarity_filter_in_connection(
    con,
    items: list[dict[str, Any]],
    *,
    similar_to_read: int | None = None,
    similar_to_candidate: int | None = None,
    similar_to_list: int | None = None,
    candidate_match_keys: dict[
        int, tuple[set[tuple[str, ...]], set[tuple[str, ...]]]
    ]
    | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    target_fence = read_embedding_target_fence(con)
    backend_name = target_fence.backend
    model_name = target_fence.model
    excluded_candidate_ids: set[int] = set()
    anchor_identity_index = WorkIdentityIndex()

    if similar_to_list is not None:
        list_id = int(similar_to_list)
        try:
            list_detail = get_custom_list_detail_in_connection(con, list_id)
        except CustomListNotFoundError:
            return [], {
                "entity_type": "list",
                "entity_id": list_id,
                "title": "",
                "author": "",
                "cache_status": "not_found",
                "seed_count": 0,
                "total_seed_count": 0,
            }
        list_name = str(list_detail.get("name") or "").strip()
        list_items = list_detail.get("items") or []
        total_seed_count = len(list_items)
        if total_seed_count == 0:
            return [], {
                "entity_type": "list",
                "entity_id": list_id,
                "title": list_name,
                "author": "",
                "cache_status": "uncached",
                "seed_count": 0,
                "total_seed_count": 0,
            }

        list_read_ids: list[int] = []
        list_candidate_ids: list[int] = []
        seen_read_ids: set[int] = set()
        seen_candidate_ids: set[int] = set()
        for entry in list_items:
            raw_read_id = entry.get("read_id")
            if raw_read_id is not None:
                rid = int(raw_read_id)
                if rid not in seen_read_ids:
                    seen_read_ids.add(rid)
                    list_read_ids.append(rid)
            raw_cand_id = entry.get("candidate_id")
            if raw_cand_id is not None:
                cid = int(raw_cand_id)
                if cid not in seen_candidate_ids:
                    seen_candidate_ids.add(cid)
                    list_candidate_ids.append(cid)

        seed_vectors_by_key: dict[tuple[str, int], np.ndarray] = {}
        for entity_kind, ids in (
            ("read", list_read_ids),
            ("candidate", list_candidate_ids),
        ):
            for start in range(0, len(ids), 500):
                batch_ids = ids[start : start + 500]
                placeholders = ",".join("?" for _ in batch_ids)
                fetched_rows = con.execute(
                    "SELECT entity_id, vector, dimensions FROM embeddings "
                    f"WHERE entity_type=? AND backend=? AND model=? AND entity_id IN ({placeholders})",
                    (entity_kind, backend_name, model_name, *batch_ids),
                ).fetchall()
                for emb_row in fetched_rows:
                    vec = _cached_vector_values(dict(emb_row), as_numpy=True)
                    if vec is not None and len(vec) > 0:
                        seed_vectors_by_key[(entity_kind, int(emb_row["entity_id"]))] = vec

        raw_seed_vectors: list[np.ndarray] = []
        expected_dims: int | None = None
        for entry in list_items:
            key: tuple[str, int] | None = None
            if entry.get("read_id") is not None:
                key = ("read", int(entry["read_id"]))
            elif entry.get("candidate_id") is not None:
                key = ("candidate", int(entry["candidate_id"]))
            if key is None:
                continue
            vec = seed_vectors_by_key.get(key)
            if vec is None:
                continue
            if expected_dims is None:
                expected_dims = int(len(vec))
            elif int(len(vec)) != expected_dims:
                continue
            raw_seed_vectors.append(vec)

        if not raw_seed_vectors or expected_dims is None:
            return [], {
                "entity_type": "list",
                "entity_id": list_id,
                "title": list_name,
                "author": "",
                "cache_status": "uncached",
                "seed_count": 0,
                "total_seed_count": total_seed_count,
            }

        try:
            seed_matrix = normalized_vector_matrix(
                [vec.tolist() for vec in raw_seed_vectors],
                dimensions=expected_dims,
            )
        except ValueError:
            return [], {
                "entity_type": "list",
                "entity_id": list_id,
                "title": list_name,
                "author": "",
                "cache_status": "uncached",
                "seed_count": 0,
                "total_seed_count": total_seed_count,
            }
        non_zero_mask = np.any(seed_matrix, axis=1)
        valid_seed_matrix = seed_matrix[non_zero_mask]
        seed_count = int(valid_seed_matrix.shape[0])
        if seed_count == 0:
            return [], {
                "entity_type": "list",
                "entity_id": list_id,
                "title": list_name,
                "author": "",
                "cache_status": "uncached",
                "seed_count": 0,
                "total_seed_count": total_seed_count,
            }

        centroid = np.mean(valid_seed_matrix.astype(np.float64), axis=0)
        try:
            centroid_matrix = normalized_vector_matrix(
                [centroid.tolist()], dimensions=expected_dims
            )
        except ValueError:
            return [], {
                "entity_type": "list",
                "entity_id": list_id,
                "title": list_name,
                "author": "",
                "cache_status": "uncached",
                "seed_count": 0,
                "total_seed_count": total_seed_count,
            }
        if centroid_matrix.shape[0] != 1 or not np.any(centroid_matrix[0]):
            return [], {
                "entity_type": "list",
                "entity_id": list_id,
                "title": list_name,
                "author": "",
                "cache_status": "uncached",
                "seed_count": 0,
                "total_seed_count": total_seed_count,
            }

        anchor_unit = centroid_matrix[0]
        anchor_dims = int(centroid_matrix.shape[1])
        anchor_meta: dict[str, Any] = {
            "entity_type": "list",
            "entity_id": list_id,
            "title": list_name,
            "author": "",
            "cache_status": "cached",
            "seed_count": seed_count,
            "total_seed_count": total_seed_count,
        }

        excluded_candidate_ids.update(list_candidate_ids)
        for start in range(0, len(list_read_ids), 500):
            batch_ids = list_read_ids[start : start + 500]
            placeholders = ",".join("?" for _ in batch_ids)
            read_rows = con.execute(
                f"SELECT * FROM reads WHERE id IN ({placeholders})",
                tuple(batch_ids),
            ).fetchall()
            for read_row in read_rows:
                exact_keys, prefix_keys = book_row_exact_and_prefix_match_keys(
                    dict(read_row)
                )
                anchor_identity_index.add_keys(exact_keys, prefix_keys)
        if list_candidate_ids:
            projection = _candidate_quality_identity_projection(con)
            for start in range(0, len(list_candidate_ids), 500):
                batch_ids = list_candidate_ids[start : start + 500]
                placeholders = ",".join("?" for _ in batch_ids)
                cand_rows = con.execute(
                    f"SELECT c.*, {projection} "
                    "FROM candidates c "
                    "LEFT JOIN candidate_quality q ON q.candidate_id = c.id "
                    f"WHERE c.id IN ({placeholders})",
                    tuple(batch_ids),
                ).fetchall()
                for cand_row in cand_rows:
                    projected = _projected_verified_identity_row(dict(cand_row))
                    exact_keys, prefix_keys = book_row_exact_and_prefix_match_keys(
                        projected
                    )
                    anchor_identity_index.add_keys(exact_keys, prefix_keys)
    else:
        entity_type: Literal["read", "candidate"] = (
            "read" if similar_to_read is not None else "candidate"
        )
        entity_id = int(
            similar_to_read if similar_to_read is not None else similar_to_candidate or 0
        )
        anchor_row = _load_similarity_anchor_row(
            con,
            entity_type=entity_type,
            entity_id=entity_id,
        )
        if anchor_row is None:
            return [], {
                "entity_type": entity_type,
                "entity_id": entity_id,
                "title": "",
                "author": "",
                "cache_status": "not_found",
            }
        anchor_title = str(anchor_row.get("title") or "").strip()
        anchor_author = str(anchor_row.get("author") or "").strip()
        anchor_emb_row = con.execute(
            "SELECT vector, dimensions FROM embeddings "
            "WHERE entity_type=? AND entity_id=? AND backend=? AND model=?",
            (entity_type, entity_id, backend_name, model_name),
        ).fetchone()
        anchor_vec = (
            _cached_vector_values(dict(anchor_emb_row), as_numpy=True)
            if anchor_emb_row is not None
            else None
        )
        if anchor_vec is None or len(anchor_vec) == 0:
            return [], {
                "entity_type": entity_type,
                "entity_id": entity_id,
                "title": anchor_title,
                "author": anchor_author,
                "cache_status": "uncached",
            }
        try:
            anchor_matrix = normalized_vector_matrix([anchor_vec])
        except ValueError:
            return [], {
                "entity_type": entity_type,
                "entity_id": entity_id,
                "title": anchor_title,
                "author": anchor_author,
                "cache_status": "uncached",
            }
        if anchor_matrix.shape[0] != 1 or not np.any(anchor_matrix[0]):
            return [], {
                "entity_type": entity_type,
                "entity_id": entity_id,
                "title": anchor_title,
                "author": anchor_author,
                "cache_status": "uncached",
            }
        anchor_unit = anchor_matrix[0]
        anchor_dims = int(anchor_matrix.shape[1])
        anchor_meta = {
            "entity_type": entity_type,
            "entity_id": entity_id,
            "title": anchor_title,
            "author": anchor_author,
            "cache_status": "cached",
        }
        if entity_type == "candidate":
            excluded_candidate_ids.add(entity_id)

        projected_anchor = (
            _projected_verified_identity_row(anchor_row)
            if entity_type == "candidate"
            else anchor_row
        )
        anchor_exact_keys, anchor_prefix_keys = book_row_exact_and_prefix_match_keys(
            projected_anchor
        )
        anchor_identity_index.add_keys(anchor_exact_keys, anchor_prefix_keys)

    eligible_items: list[dict[str, Any]] = []
    for item in items:
        raw_id = item.get("id")
        if raw_id is None:
            continue
        cid = int(raw_id)
        if cid in excluded_candidate_ids:
            continue
        if candidate_match_keys is not None and cid in candidate_match_keys:
            cand_exact, cand_prefix = candidate_match_keys[cid]
        else:
            cand_exact, cand_prefix = book_row_exact_and_prefix_match_keys(
                _projected_verified_identity_row(item)
            )
        if anchor_identity_index.matches_keys(cand_exact, cand_prefix):
            continue
        eligible_items.append(item)

    if not eligible_items:
        return [], anchor_meta

    eligible_ids = [int(item["id"]) for item in eligible_items]
    candidate_vectors_by_id: dict[int, Any] = {}
    for start in range(0, len(eligible_ids), 500):
        batch_ids = eligible_ids[start : start + 500]
        placeholders = ",".join("?" for _ in batch_ids)
        fetched_rows = con.execute(
            "SELECT entity_id, vector, dimensions FROM embeddings "
            f"WHERE entity_type='candidate' AND backend=? AND model=? AND entity_id IN ({placeholders})",
            (backend_name, model_name, *batch_ids),
        ).fetchall()
        for emb_row in fetched_rows:
            vec = _cached_vector_values(dict(emb_row), as_numpy=True)
            if vec is not None and len(vec) == anchor_dims:
                candidate_vectors_by_id[int(emb_row["entity_id"])] = vec

    scored_items: list[dict[str, Any]] = []
    scored_vectors: list[Any] = []
    for item in eligible_items:
        vec = candidate_vectors_by_id.get(int(item["id"]))
        if vec is not None:
            scored_items.append(item)
            scored_vectors.append(vec)

    if not scored_items:
        return [], anchor_meta

    candidate_matrix = normalized_vector_matrix(scored_vectors, dimensions=anchor_dims)
    similarities = candidate_matrix @ anchor_unit
    order = sorted(
        range(len(scored_items)),
        key=lambda idx: (
            float(similarities[idx]),
            float(scored_items[idx].get("score") or 0.0),
            int(scored_items[idx].get("id") or 0),
        ),
        reverse=True,
    )
    return [scored_items[idx] for idx in order], anchor_meta


def _apply_similarity_filter(
    connection,
    items: list[dict[str, Any]],
    *,
    similar_to_read: int | None = None,
    similar_to_candidate: int | None = None,
    similar_to_list: int | None = None,
    candidate_match_keys: dict[
        int, tuple[set[tuple[str, ...]], set[tuple[str, ...]]]
    ]
    | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if connection is not None:
        return _apply_similarity_filter_in_connection(
            connection,
            items,
            similar_to_read=similar_to_read,
            similar_to_candidate=similar_to_candidate,
            similar_to_list=similar_to_list,
            candidate_match_keys=candidate_match_keys,
        )
    with connect() as read_con:
        return _apply_similarity_filter_in_connection(
            read_con,
            items,
            similar_to_read=similar_to_read,
            similar_to_candidate=similar_to_candidate,
            similar_to_list=similar_to_list,
            candidate_match_keys=candidate_match_keys,
        )


_SEMANTIC_QUERY_EXECUTOR_MAX_WORKERS = 4
_SEMANTIC_QUERY_EXECUTOR = ThreadPoolExecutor(
    max_workers=_SEMANTIC_QUERY_EXECUTOR_MAX_WORKERS,
    thread_name_prefix="bookward-semantic-query",
)
_DEFAULT_FASTEMBED_EMBED = FastEmbedder.embed
_DEFAULT_FASTEMBED_EMBED_SYNC = FastEmbedder._embed_sync
_DEFAULT_SENTENCE_TRANSFORMER_EMBED = SentenceTransformerEmbedder.embed
_DEFAULT_SENTENCE_TRANSFORMER_EMBED_SYNC = SentenceTransformerEmbedder._embed_sync


def _uses_unpatched_local_embed_sync(embedder: Any) -> bool:
    if isinstance(embedder, FastEmbedder):
        return (
            "embed" not in embedder.__dict__
            and "_embed_sync" not in embedder.__dict__
            and type(embedder).embed is _DEFAULT_FASTEMBED_EMBED
            and type(embedder)._embed_sync is _DEFAULT_FASTEMBED_EMBED_SYNC
        )
    if isinstance(embedder, SentenceTransformerEmbedder):
        return (
            "embed" not in embedder.__dict__
            and "_embed_sync" not in embedder.__dict__
            and type(embedder).embed is _DEFAULT_SENTENCE_TRANSFORMER_EMBED
            and type(embedder)._embed_sync is _DEFAULT_SENTENCE_TRANSFORMER_EMBED_SYNC
        )
    return False


def _run_semantic_embed_sync(
    embedder: Any,
    normalized_query: str,
    *,
    timeout: float = SEMANTIC_QUERY_TIMEOUT_SECONDS,
) -> list[list[float]]:
    bounded_timeout = max(0.0, float(timeout))
    deadline = time.monotonic() + bounded_timeout

    def _run_on_worker() -> list[list[float]]:
        remaining = deadline - time.monotonic()
        if remaining <= 0.0:
            raise TimeoutError("Semantic query embedding timed out before starting")
        if _uses_unpatched_local_embed_sync(embedder):
            return embedder._embed_sync([normalized_query], timeout=remaining)

        async def _run() -> list[list[float]]:
            return await asyncio.wait_for(
                embedder.embed([normalized_query]),
                timeout=remaining,
            )

        return asyncio.run(_run())

    ctx = contextvars.copy_context()
    future = _SEMANTIC_QUERY_EXECUTOR.submit(ctx.run, _run_on_worker)
    try:
        return future.result(timeout=bounded_timeout)
    except TimeoutError:
        future.cancel()
        raise


def _semantic_search_meta(
    *,
    effective_mode: Literal["semantic", "literal"],
    status: Literal["active", "fallback"],
    reason: str | None,
    backend: str,
    model: str,
    cached: bool = False,
) -> dict[str, Any]:
    return {
        "requested_mode": "semantic",
        "effective_mode": effective_mode,
        "status": status,
        "reason": reason,
        "backend": backend,
        "model": model,
        "cached": cached,
    }


def _resolve_semantic_search_query(
    search: str,
    *,
    connection=None,
) -> tuple[np.ndarray | None, EmbeddingTargetFence, dict[str, Any]]:
    normalized_query = normalize_semantic_query_text(search)
    if connection is not None:
        config = private_settings(connection)
        fence = read_embedding_target_fence(connection)
    else:
        with connect() as con:
            config = private_settings(con)
            fence = read_embedding_target_fence(con)

    if fence.backend == "local":
        return (
            None,
            fence,
            _semantic_search_meta(
                effective_mode="literal",
                status="fallback",
                reason="unsupported_backend",
                backend=fence.backend,
                model=fence.model,
            ),
        )

    cached_unit = get_cached_semantic_query_vector(fence, normalized_query)
    if cached_unit is not None:
        return (
            cached_unit,
            fence,
            _semantic_search_meta(
                effective_mode="semantic",
                status="active",
                reason=None,
                backend=fence.backend,
                model=fence.model,
                cached=True,
            ),
        )

    api_key = str(config.get("embedding_api_key") or "")
    effective_url = fence.url or str(config.get("embedding_url") or "")
    try:
        embedder = get_embedder(
            fence.backend,
            fence.model,
            effective_url,
            api_key,
        )
        vectors = _run_semantic_embed_sync(
            embedder,
            normalized_query,
            timeout=SEMANTIC_QUERY_TIMEOUT_SECONDS,
        )
        if connection is not None:
            verify_embedding_target_fence(connection, fence)
        else:
            with connect() as verify_con:
                verify_embedding_target_fence(verify_con, fence)
    except TimeoutError:
        LOGGER.warning(
            "Semantic query embedding timed out for backend=%s; falling back to literal search.",
            fence.backend,
        )
        return (
            None,
            fence,
            _semantic_search_meta(
                effective_mode="literal",
                status="fallback",
                reason="timeout",
                backend=fence.backend,
                model=fence.model,
            ),
        )
    except EmbeddingTargetSupersededError:
        LOGGER.warning(
            "Embedding target changed during semantic query embedding; falling back to literal search."
        )
        return (
            None,
            fence,
            _semantic_search_meta(
                effective_mode="literal",
                status="fallback",
                reason="target_changed",
                backend=fence.backend,
                model=fence.model,
            ),
        )
    except Exception as exc:
        safe_detail = (
            sanitize_embedding_error(exc, api_key=api_key, limit=240)
            .replace("\r", " ")
            .replace("\n", " ")
        )
        LOGGER.warning(
            "Semantic query embedding failed for backend=%s: %s",
            fence.backend,
            safe_detail,
        )
        return (
            None,
            fence,
            _semantic_search_meta(
                effective_mode="literal",
                status="fallback",
                reason="provider_error",
                backend=fence.backend,
                model=fence.model,
            ),
        )

    if not isinstance(vectors, list) or len(vectors) != 1 or not vectors[0]:
        return (
            None,
            fence,
            _semantic_search_meta(
                effective_mode="literal",
                status="fallback",
                reason="invalid_vector",
                backend=fence.backend,
                model=fence.model,
            ),
        )
    try:
        query_matrix = normalized_vector_matrix([vectors[0]])
    except ValueError:
        return (
            None,
            fence,
            _semantic_search_meta(
                effective_mode="literal",
                status="fallback",
                reason="invalid_vector",
                backend=fence.backend,
                model=fence.model,
            ),
        )
    if query_matrix.shape[0] != 1 or not np.any(query_matrix[0]):
        return (
            None,
            fence,
            _semantic_search_meta(
                effective_mode="literal",
                status="fallback",
                reason="invalid_vector",
                backend=fence.backend,
                model=fence.model,
            ),
        )
    query_unit = query_matrix[0]
    put_cached_semantic_query_vector(fence, normalized_query, query_unit)
    return (
        query_unit,
        fence,
        _semantic_search_meta(
            effective_mode="semantic",
            status="active",
            reason=None,
            backend=fence.backend,
            model=fence.model,
            cached=False,
        ),
    )


def _apply_semantic_search_in_connection(
    con,
    items: list[dict[str, Any]],
    *,
    query_unit: np.ndarray,
    target_fence: EmbeddingTargetFence | None = None,
    min_similarity: float = SEMANTIC_SEARCH_MIN_SIMILARITY,
) -> tuple[list[dict[str, Any]], bool]:
    if not items:
        return [], False
    fence = (
        target_fence if target_fence is not None else read_embedding_target_fence(con)
    )
    query_dims = int(query_unit.shape[0])
    if query_dims <= 0:
        return [], False

    eligible_items = [item for item in items if item.get("id") is not None]
    if not eligible_items:
        return [], False

    eligible_ids = [int(item["id"]) for item in eligible_items]
    candidate_vectors_by_id: dict[int, Any] = {}
    for start in range(0, len(eligible_ids), 500):
        batch_ids = eligible_ids[start : start + 500]
        placeholders = ",".join("?" for _ in batch_ids)
        fetched_rows = con.execute(
            "SELECT entity_id, vector, dimensions FROM embeddings "
            f"WHERE entity_type='candidate' AND backend=? AND model=? AND entity_id IN ({placeholders})",
            (fence.backend, fence.model, *batch_ids),
        ).fetchall()
        for emb_row in fetched_rows:
            vec = _cached_vector_values(dict(emb_row), as_numpy=True)
            if vec is not None and len(vec) == query_dims:
                candidate_vectors_by_id[int(emb_row["entity_id"])] = vec

    scored_items: list[dict[str, Any]] = []
    scored_vectors: list[Any] = []
    for item in eligible_items:
        vec = candidate_vectors_by_id.get(int(item["id"]))
        if vec is not None:
            scored_items.append(item)
            scored_vectors.append(vec)

    if not scored_items:
        return [], True

    candidate_matrix = normalized_vector_matrix(scored_vectors, dimensions=query_dims)
    similarities = candidate_matrix @ query_unit
    qualifying = [
        idx
        for idx in range(len(scored_items))
        if float(similarities[idx]) >= float(min_similarity)
    ]
    if not qualifying:
        return [], False
    order = sorted(
        qualifying,
        key=lambda idx: (
            float(similarities[idx]),
            float(scored_items[idx].get("score") or 0.0),
            int(scored_items[idx].get("id") or 0),
        ),
        reverse=True,
    )
    return [scored_items[idx] for idx in order], False


def _apply_semantic_search(
    connection,
    items: list[dict[str, Any]],
    *,
    query_unit: np.ndarray,
    target_fence: EmbeddingTargetFence | None = None,
    min_similarity: float = SEMANTIC_SEARCH_MIN_SIMILARITY,
) -> tuple[list[dict[str, Any]], bool]:
    if connection is not None:
        return _apply_semantic_search_in_connection(
            connection,
            items,
            query_unit=query_unit,
            target_fence=target_fence,
            min_similarity=min_similarity,
        )
    with connect() as read_con:
        return _apply_semantic_search_in_connection(
            read_con,
            items,
            query_unit=query_unit,
            target_fence=target_fence,
            min_similarity=min_similarity,
        )


def _normalize_saved_at_iso(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    raw = value.strip()
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    else:
        parsed = parsed.astimezone(UTC)
    return parsed.isoformat().replace("+00:00", "Z")


def _has_librarr_imports_table(con=None) -> bool:
    """Return True when ``librarr_imports`` exists on ``con`` (or the active DB)."""
    sql = "SELECT 1 AS present FROM sqlite_master WHERE type='table' AND name='librarr_imports'"
    try:
        if con is not None:
            return con.execute(sql).fetchone() is not None
        return row(sql) is not None
    except sqlite3.OperationalError:
        return False


def _saved_at_projection_sql(
    candidate_alias: str = "c",
    *,
    include_librarr_imports: bool = True,
) -> str:
    clauses = [
        "NULLIF(TRIM((SELECT f.created_at FROM feedback f "
        f"WHERE f.candidate_id={candidate_alias}.id AND {feedback_active_sql('f')} AND f.action='save' "
        "ORDER BY f.id DESC LIMIT 1)), '')",
    ]
    if include_librarr_imports:
        librarr_ts = "COALESCE(NULLIF(TRIM(li.updated_at), ''), NULLIF(TRIM(li.created_at), ''))"
        clauses.append(
            f"NULLIF(TRIM((SELECT {librarr_ts} FROM librarr_imports li "
            f"WHERE li.candidate_id={candidate_alias}.id AND li.status='complete' "
            f"AND {librarr_ts} IS NOT NULL "
            f"ORDER BY {librarr_ts} ASC, li.id ASC LIMIT 1)), '')"
        )
    clauses.append(f"NULLIF(TRIM({candidate_alias}.created_at), '')")
    return (
        f"CASE WHEN {candidate_alias}.status IN ('saved','imported') THEN "
        f"COALESCE({','.join(clauses)}) ELSE NULL END"
    )


def _resolve_candidate_saved_at_in_connection(con, candidate_id: int) -> str | None:
    projection = _saved_at_projection_sql(
        "c",
        include_librarr_imports=_has_librarr_imports_table(con),
    )
    resolved = con.execute(
        f"SELECT {projection} AS saved_at FROM candidates c WHERE c.id=?",
        (candidate_id,),
    ).fetchone()
    if not resolved:
        return None
    return _normalize_saved_at_iso(resolved["saved_at"])


def _recommendation_rows(
    connection=None,
    *,
    statuses: tuple[str, ...] | None = None,
    limit: int | None = 100,
    offset: int = 0,
    search: str | None = None,
    search_mode: str = "literal",
    semantic_query_vector: Any | None = None,
    semantic_target_fence: EmbeddingTargetFence | None = None,
    genre: str | None = None,
    exclude_genres: Sequence[str] | None = None,
    source_id: int | None = None,
    length: str | None = None,
    series_mode: str | None = None,
    author_familiarity: str | None = None,
    similar_to_read: int | None = None,
    similar_to_candidate: int | None = None,
    similar_to_list: int | None = None,
    published_after: int | None = None,
    published_before: int | None = None,
    release_status: str | None = None,
    owned_only: bool = False,
    book_format: str | None = None,
    narrator: str | None = None,
    translator: str | None = None,
    translated_only: bool = False,
    original_language: str | None = None,
    country: str | None = None,
    on_loan_only: bool = False,
    on_hold_only: bool = False,
    award: str | None = None,
    honor_level: str | None = None,
    sort: str | None = None,
    identity_context=None,
    decision_index: WorkIdentityIndex | None = None,
    suppressed_shelf_index: WorkIdentityIndex | None = None,
    include_imported: bool = False,
    page_summary: dict[str, Any] | None = None,
    candidate_match_keys: dict[
        int, tuple[set[tuple[str, ...]], set[tuple[str, ...]]]
    ]
    | None = None,
    candidate_ids: Sequence[int] | None = None,
    retain_digest_duplicates: bool = False,
    include_content_warnings: bool = True,
    private: dict[str, str] | None = None,
):
    _validate_similarity_anchor_params(
        similar_to_read=similar_to_read,
        similar_to_candidate=similar_to_candidate,
        similar_to_list=similar_to_list,
    )
    if candidate_ids is not None:
        clean_candidate_ids = list(dict.fromkeys(int(cid) for cid in candidate_ids))
        if not clean_candidate_ids:
            return []
    else:
        clean_candidate_ids = None

    if statuses is not None:
        statuses = tuple(status_name for status_name in statuses if status_name != "hidden")
        if not statuses:
            return []
    keep_digest_duplicates = (
        retain_digest_duplicates and statuses == ("recommended",) and clean_candidate_ids is not None
    )
    decision_statuses = {"rejected", "maybe_later", "dnf"}
    shortlist_statuses = {"saved", "imported"}
    is_decision_archive = statuses is not None and set(statuses).issubset(decision_statuses)
    is_shortlist_only = statuses is not None and set(statuses).issubset(shortlist_statuses)
    if is_decision_archive or is_shortlist_only:
        clauses = []
    else:
        cs_enabled_clause = (
            "OR EXISTS ("
            "    SELECT 1 FROM candidate_sources cs "
            "    JOIN sources s2 ON s2.id=cs.source_id "
            "    WHERE cs.candidate_id=c.id AND s2.enabled=1"
            ")"
            if has_candidate_sources_table(connection)
            else ""
        )
        clauses = [
            "c.status NOT IN ('rejected','maybe_later','dnf','checked')" if keep_digest_duplicates
            else "c.status NOT IN ('rejected','maybe_later','dnf','hidden','checked')",
            "(c.status IN ('saved','imported') OR q.quality_status='accepted')",
            "("
            "c.status IN ('saved','imported') "
            f"OR COALESCE(s.enabled, 0)=1 {cs_enabled_clause}"
            ")",
        ]
    params: list[object] = []
    if clean_candidate_ids is not None:
        id_placeholders = ",".join("?" for _ in clean_candidate_ids)
        clauses.append(f"c.id IN ({id_placeholders})")
        params.extend(clean_candidate_ids)
    if source_id is not None and not is_decision_archive:
        if has_candidate_sources_table(connection):
            clauses.append(
                "(c.source_id=? OR EXISTS ("
                "SELECT 1 FROM candidate_sources cs_filter "
                "WHERE cs_filter.source_id=? AND cs_filter.candidate_id=c.id"
                "))"
            )
            params.extend((int(source_id), int(source_id)))
        else:
            clauses.append("c.source_id=?")
            params.append(int(source_id))
    if keep_digest_duplicates:
        clauses.append(
            """(c.status='recommended' OR (
                c.status='hidden' AND c.score > 0
                AND EXISTS (
                    SELECT 1 FROM json_each(
                        CASE WHEN json_valid(q.flags_json) THEN q.flags_json ELSE '[]' END
                    ) WHERE value='duplicate_identity'
                )
                AND """ + _HIDDEN_USER_DISMISSAL_GUARD_SQL + "))"
        )
    elif statuses:
        if not is_decision_archive:
            placeholders = ",".join("?" for _ in statuses)
            clauses.append(f"c.status IN ({placeholders})")
            params.extend(statuses)
    projection = _candidate_quality_identity_projection(connection)
    saved_at_projection = (
        f"{_saved_at_projection_sql('c', include_librarr_imports=_has_librarr_imports_table(connection))} saved_at"
    )
    select_fields = (
        f"c.*,s.name source_name,s.url _source_feed_url,COALESCE(s.enabled, 0) source_enabled,"
        f"q.metadata_confidence,{projection},{saved_at_projection}"
    )
    if is_decision_archive and statuses is not None:
        query, params = _decision_archive_query(
            connection,
            statuses=statuses,
            select_fields=select_fields,
            source_id=source_id,
        )
    else:
        query = (
            f"SELECT {select_fields} "
            "FROM candidates c "
            "LEFT JOIN sources s ON s.id=c.source_id "
            "LEFT JOIN candidate_quality q ON q.candidate_id=c.id "
            "WHERE "
            + " AND ".join(clauses)
            + " ORDER BY CASE c.status WHEN 'recommended' THEN 0 ELSE 1 END, "
            "c.score DESC, "
            "COALESCE((SELECT f.id FROM feedback f WHERE f.candidate_id=c.id ORDER BY f.id DESC LIMIT 1), 0) DESC, "
            "c.id DESC"
        )
    result = (
        [dict(item) for item in connection.execute(query, params).fetchall()]
        if connection is not None
        else rows(query, params)
    )
    if keep_digest_duplicates:
        for item in result:
            # Previously delivered duplicate editions remain actionable in Digest Review.
            item["status"] = "recommended"
    eligible_sources = (
        {}
        if is_decision_archive or is_shortlist_only
        else resolve_eligible_candidate_sources(
            [
                item
                for item in result
                if item["status"] not in {"saved", "imported"}
            ],
            con=connection,
            source_id=source_id,
        )
    )
    if is_shortlist_only:
        if identity_context is None:
            read_identity_index, _ = _load_recommendation_read_context(connection)
            shortlisted_index = WorkIdentityIndex()
        else:
            read_identity_index, shortlisted_index = identity_context
    else:
        if identity_context is None:
            identity_context = _recommendation_identity_context(connection)
        read_identity_index, shortlisted_index = identity_context
        if not is_decision_archive and decision_index is None:
            decision_index = active_decision_identity_index(connection)
        if not is_decision_archive and suppressed_shelf_index is None:
            suppressed_shelf_index = suppressed_shelf_identity_index(connection)
    visible_shortlist_ids = getattr(shortlisted_index, "visible_shortlist_ids", None)
    muted_keys = (
        frozenset()
        if is_decision_archive or is_shortlist_only
        else muted_author_keys(connection=connection)
    )
    muted_series = (
        ()
        if is_decision_archive or is_shortlist_only
        else muted_series_list(connection=connection)
    )
    muted_genres = (
        frozenset()
        if is_decision_archive or is_shortlist_only
        else muted_genre_keys(connection=connection)
    )
    cw_terms = (
        ()
        if is_decision_archive or not include_content_warnings
        else content_warning_terms_list(connection=connection, private=private)
    )
    cw_mode = (
        "flag"
        if is_decision_archive or is_shortlist_only
        else content_warning_mode(connection=connection)
    )
    clean_exclude_genres = _normalize_exclude_genres(exclude_genres)
    clean_published_after, clean_published_before = _validate_publication_year_bounds(
        published_after, published_before
    )
    clean_release_status = _validate_release_status_query(release_status)
    clean_sort = _validate_sort_query(sort)
    clean_length = _validate_length_query(length)
    clean_series_mode = _normalize_series_mode(series_mode)
    clean_author_familiarity = _normalize_author_familiarity(author_familiarity)
    clean_owned_only = bool(owned_only)
    clean_book_format = _validate_book_format_query(book_format)
    clean_narrator = normalize_contributor_credit(narrator)
    clean_translator = normalize_contributor_credit(translator)
    clean_translated_only = bool(translated_only)
    clean_original_language = normalize_original_language(original_language)
    clean_country = normalize_country(country)
    clean_on_loan_only = bool(on_loan_only)
    clean_on_hold_only = bool(on_hold_only)
    clean_award = _validate_award_query(award)
    clean_honor_level = _validate_honor_level_query(honor_level)
    raw_started_series = (
        getattr(read_identity_index, "started_series", None)
        or StartedSeriesIndex.empty()
    )
    started_series = (
        raw_started_series.without_muted(muted_series)
        if muted_series
        else raw_started_series
    )
    read_author_keys = (
        getattr(read_identity_index, "read_author_keys", None) or frozenset()
    )
    followed_keys = (
        followed_author_keys(connection=connection)
        if clean_author_familiarity == "followed_authors"
        else None
    )
    has_filters = bool(
        (search and search.strip())
        or (genre and genre.strip())
        or clean_exclude_genres
        or source_id is not None
        or clean_published_after is not None
        or clean_published_before is not None
        or clean_release_status is not None
        or clean_length is not None
        or clean_series_mode is not None
        or clean_author_familiarity is not None
        or clean_owned_only
        or clean_book_format is not None
        or clean_narrator is not None
        or clean_translator is not None
        or clean_translated_only
        or clean_original_language is not None
        or clean_country is not None
        or clean_on_loan_only
        or clean_on_hold_only
        or clean_award is not None
        or clean_honor_level is not None
    )
    if muted_series and not is_decision_archive and not is_shortlist_only:
        mute_candidates = [
            item
            for item in result
            if item.get("status") in {"recommended", "new"}
            and item.get("id") is not None
            and int(item["id"]) in eligible_sources
        ]
        if mute_candidates:
            _hydrate_recommendation_series_labels(
                mute_candidates,
                connection=connection,
                started_series=started_series,
            )
    visible = []
    seen_recommendations = WorkIdentityIndex()
    for item in result:
        item.pop("active_decision_at", None)
        item.pop("active_decision_id", None)
        if item["status"] in {"saved", "imported"}:
            item["saved_at"] = _normalize_saved_at_iso(item.get("saved_at"))
        else:
            item["saved_at"] = None
        if item["status"] == "saved":
            is_visible_shortlist = (
                int(item["id"]) in visible_shortlist_ids
                if visible_shortlist_ids is not None and item.get("id") is not None
                else not read_identity_index.matches(item)
            )
            if is_visible_shortlist:
                item["matched_content_warnings"] = (
                    matched_content_warnings(item, cw_terms) if cw_terms else []
                )
                visible.append(item)
            continue
        if item["status"] == "imported":
            if include_imported:
                is_visible_shortlist = (
                    int(item["id"]) in visible_shortlist_ids
                    if visible_shortlist_ids is not None and item.get("id") is not None
                    else not read_identity_index.matches(item)
                )
                if is_visible_shortlist:
                    item["matched_content_warnings"] = (
                        matched_content_warnings(item, cw_terms) if cw_terms else []
                    )
                    visible.append(item)
            continue
        if not is_decision_archive:
            cw_matches = (
                matched_content_warnings(item, cw_terms) if cw_terms else []
            )
            if item.get("status") in {"recommended", "new"} and (
                (muted_keys and is_book_author_muted(item, muted_keys))
                or (muted_series and is_book_series_muted(item, muted_series))
                or (muted_genres and is_book_genre_muted(item, muted_genres))
                or (cw_mode == "hide" and cw_matches)
            ):
                continue
            item["matched_content_warnings"] = cw_matches
            eligible_source = eligible_sources.get(int(item["id"]))
            if eligible_source is None:
                continue
            item = apply_eligible_source_attribution(item, eligible_source)
        projected_item = _projected_verified_identity_row(item)
        exact_keys, prefix_keys = book_row_exact_and_prefix_match_keys(projected_item)
        if (
            (
                read_identity_index is not None
                and read_identity_index.matches(
                    projected_item, candidate_keys=(exact_keys, prefix_keys)
                )
            )
            or _shortlist_matches_keys(shortlisted_index, exact_keys, prefix_keys)
        ):
            continue
        if (
            not is_decision_archive
            and decision_index is not None
            and decision_index.matches_keys(exact_keys, prefix_keys)
        ):
            continue
        if (
            not is_decision_archive
            and suppressed_shelf_index is not None
            and item.get("status") in {"recommended", "new"}
            and suppressed_shelf_index.matches_keys(exact_keys, prefix_keys)
        ):
            continue
        if item["status"] == "recommended" and seen_recommendations.matches_keys(
            exact_keys, prefix_keys
        ):
            continue
        if item["status"] == "recommended":
            seen_recommendations.add_keys(exact_keys, prefix_keys)
        if candidate_match_keys is not None and item.get("id") is not None:
            candidate_match_keys[int(item["id"])] = (exact_keys, prefix_keys)
        visible.append(item)
    for item in visible:
        item["known_author"] = (
            read_identity_index.has_read_author(item)
            if read_identity_index is not None
            else False
        )
    if visible:
        visible_ids = [
            int(item["id"]) for item in visible if item.get("id") is not None
        ]
        if connection is not None:
            attach_publication_years(connection, [], visible)
            active_loans_by_cid = fetch_active_loans_by_candidate_ids(
                connection, visible_ids
            )
            awards_by_cid = fetch_awards_by_candidate_ids(
                connection, visible_ids
            )
        else:
            with connect() as pub_con:
                attach_publication_years(pub_con, [], visible)
                active_loans_by_cid = fetch_active_loans_by_candidate_ids(
                    pub_con, visible_ids
                )
                awards_by_cid = fetch_awards_by_candidate_ids(
                    pub_con, visible_ids
                )
        for item in visible:
            cid = int(item["id"]) if item.get("id") is not None else None
            item["active_loan"] = (
                active_loans_by_cid.get(cid) if cid is not None else None
            )
            item["awards"] = awards_by_cid.get(cid, []) if cid is not None else []
    if has_filters:
        if clean_series_mode is not None or (search and search.strip()):
            unhydrated_visible = [
                item
                for item in visible
                if "series_label" not in item or item["series_label"] == ""
            ]
            if unhydrated_visible:
                _hydrate_recommendation_series_labels(
                    unhydrated_visible,
                    connection=connection,
                    started_series=started_series,
                )
        visible = [
            item
            for item in visible
            if _matches_recommendation_filter(
                item,
                search=search,
                search_mode=(
                    "semantic"
                    if semantic_query_vector is not None
                    and str(search_mode or "literal").strip().casefold() == "semantic"
                    else "literal"
                ),
                genre=genre,
                exclude_genres=clean_exclude_genres,
                source_id=(
                    None
                    if is_decision_archive
                    or is_shortlist_only
                    or item.get("status") in {"saved", "imported"}
                    else source_id
                ),
                published_after=clean_published_after,
                published_before=clean_published_before,
                release_status=clean_release_status,
                length=clean_length,
                series_mode=clean_series_mode,
                started_series=started_series,
                author_familiarity=clean_author_familiarity,
                read_author_keys=read_author_keys,
                followed_author_keys=followed_keys,
                owned_only=clean_owned_only,
                book_format=clean_book_format,
                narrator=clean_narrator,
                translator=clean_translator,
                translated_only=clean_translated_only,
                original_language=clean_original_language,
                country=clean_country,
                on_loan_only=clean_on_loan_only,
                on_hold_only=clean_on_hold_only,
                award=clean_award,
                honor_level=clean_honor_level,
            )
        ]
    if (
        similar_to_read is not None
        or similar_to_candidate is not None
        or similar_to_list is not None
    ):
        visible, anchor_meta = _apply_similarity_filter(
            connection,
            visible,
            similar_to_read=similar_to_read,
            similar_to_candidate=similar_to_candidate,
            similar_to_list=similar_to_list,
            candidate_match_keys=candidate_match_keys,
        )
        if page_summary is not None:
            page_summary["similar_anchor"] = anchor_meta
    elif (
        semantic_query_vector is not None
        and str(search_mode or "literal").strip().casefold() == "semantic"
    ):
        semantic_visible, missing_embeddings = _apply_semantic_search(
            connection,
            visible,
            query_unit=semantic_query_vector,
            target_fence=semantic_target_fence,
        )
        if missing_embeddings:
            visible = [
                item
                for item in visible
                if _matches_recommendation_filter(
                    item,
                    search=search,
                    search_mode="literal",
                )
            ]
            if page_summary is not None:
                prior_meta = page_summary.get("semantic_search")
                fallback_backend = (
                    semantic_target_fence.backend
                    if semantic_target_fence is not None
                    else (
                        str(prior_meta.get("backend") or "")
                        if isinstance(prior_meta, dict)
                        else ""
                    )
                )
                fallback_model = (
                    semantic_target_fence.model
                    if semantic_target_fence is not None
                    else (
                        str(prior_meta.get("model") or "")
                        if isinstance(prior_meta, dict)
                        else ""
                    )
                )
                page_summary["semantic_search"] = _semantic_search_meta(
                    effective_mode="literal",
                    status="fallback",
                    reason="missing_embeddings",
                    backend=fallback_backend,
                    model=fallback_model,
                )
        else:
            visible = semantic_visible
    if clean_sort == "release_asc":
        visible.sort(key=release_date_sort_key)
    end = None if limit is None else offset + limit
    if page_summary is not None:
        page_summary["has_more"] = bool(end is not None and len(visible) > end)
    sliced = visible[offset:end]
    if is_decision_archive:
        return _attach_enabled_candidate_cover_urls(
            _enrich_decision_archive_rows(sliced, connection=connection),
            connection=connection,
        )
    shortlist_indices = [
        idx
        for idx, item in enumerate(sliced)
        if item.get("status") in {"saved", "imported"}
    ]
    if shortlist_indices:
        enriched_shortlist = _enrich_candidate_source_eligibility(
            [sliced[idx] for idx in shortlist_indices],
            connection=connection,
            coalesce_null_quality=False,
        )
        for idx, enriched_item in zip(
            shortlist_indices, enriched_shortlist, strict=True
        ):
            sliced[idx] = enriched_item
    for item in sliced:
        if item.get("status") == "recommended" and "source_filter_eligible" not in item:
            item["source_filter_eligible"] = True
    return _attach_enabled_candidate_cover_urls(sliced, connection=connection)


def _format_recommendation_urls(items):
    unhydrated_candidate_ids = [
        int(item["id"])
        for item in items
        if item.get("id") is not None and "_enabled_cover_urls" not in item
    ]
    fallback_cover_urls_by_id: dict[int, tuple[str, ...]] = {}
    if unhydrated_candidate_ids:
        try:
            fallback_cover_urls_by_id = _enabled_candidate_cover_urls_by_id(
                unhydrated_candidate_ids
            )
        except sqlite3.OperationalError:
            fallback_cover_urls_by_id = {}
    missing_source_ids = [
        int(item["source_id"])
        for item in items
        if item.get("source_id") is not None
        and bool(item.get("source_enabled", 1))
        and "_source_feed_url" not in item
        and "_eligible_source_feed_url" not in item
        and "source_feed_url" not in item
    ]
    source_urls_by_id: dict[int, str] = {}
    if missing_source_ids:
        unique_missing_ids = list(dict.fromkeys(missing_source_ids))
        try:
            source_cols = ingestion._sources_table_columns()
            enabled_clause = " AND enabled = 1" if "enabled" in source_cols else ""
            for start in range(0, len(unique_missing_ids), 400):
                batch = unique_missing_ids[start : start + 400]
                placeholders = ",".join("?" for _ in batch)
                for src in rows(
                    f"SELECT id, url FROM sources WHERE id IN ({placeholders}){enabled_clause}",
                    tuple(batch),
                ):
                    source_urls_by_id[int(src["id"])] = str(src["url"] or "")
        except sqlite3.OperationalError:
            source_urls_by_id = {}
    for item in items:
        source_url = item.get("source_url", "")
        source_is_enabled = bool(item.get("source_enabled", 1))
        primary_feed_url = item.pop("_source_feed_url", None)
        eligible_feed_url = item.pop("_eligible_source_feed_url", None)
        enabled_cover_urls = item.pop("_enabled_cover_urls", None)
        if enabled_cover_urls is None and item.get("id") is not None:
            enabled_cover_urls = fallback_cover_urls_by_id.get(int(item["id"]), ())
        explicit_feed_url = item.get("source_feed_url", "") if source_is_enabled else ""
        fallback_id_url = (
            source_urls_by_id.get(int(item["source_id"]), "")
            if source_is_enabled and item.get("source_id") is not None
            else ""
        )
        feed_urls = tuple(
            dict.fromkeys(
                str(candidate_url)
                for candidate_url in (
                    eligible_feed_url,
                    primary_feed_url if source_is_enabled else None,
                    *(enabled_cover_urls or ()),
                    explicit_feed_url,
                    fallback_id_url,
                )
                if candidate_url
            )
        )
        item["cover_url"] = fallback_cover_url(
            item["title"],
            item["author"],
            item.get("cover_url", ""),
            source_url if source_is_enabled else "",
            feed_urls[0] if len(feed_urls) == 1 else feed_urls,
        )
        item["source_url"] = canonical_book_source_url(
            item["title"],
            item["author"],
            source_url,
            item=item,
        )
    return items


def _hydrate_recommendation_series_labels(
    items,
    connection=None,
    *,
    started_series: StartedSeriesIndex | None = None,
):
    return _shared_hydrate_recommendation_series_labels(
        items,
        connection=connection,
        started_series=started_series,
        provenance_loader=_load_candidate_provenance_series_tags,
        parse_json_list=_parse_json_list,
        derive_label=derive_series_label,
    )


def recommendation_list(
    connection=None,
    *,
    status: str | None = None,
    limit: int | None = 100,
    offset: int = 0,
    search: str | None = None,
    search_mode: str = "literal",
    semantic_query_vector: Any | None = None,
    semantic_target_fence: EmbeddingTargetFence | None = None,
    genre: str | None = None,
    exclude_genres: Sequence[str] | None = None,
    source_id: int | None = None,
    length: str | None = None,
    series_mode: str | None = None,
    author_familiarity: str | None = None,
    similar_to_read: int | None = None,
    similar_to_candidate: int | None = None,
    similar_to_list: int | None = None,
    published_after: int | None = None,
    published_before: int | None = None,
    release_status: str | None = None,
    owned_only: bool = False,
    book_format: str | None = None,
    narrator: str | None = None,
    translator: str | None = None,
    translated_only: bool = False,
    original_language: str | None = None,
    country: str | None = None,
    on_loan_only: bool = False,
    on_hold_only: bool = False,
    award: str | None = None,
    honor_level: str | None = None,
    sort: str | None = None,
    recommended_limit: int | None = None,
    identity_context=None,
    decision_index: WorkIdentityIndex | None = None,
    suppressed_shelf_index: WorkIdentityIndex | None = None,
    include_imported: bool = False,
    candidate_ids: Sequence[int] | None = None,
    retain_digest_duplicates: bool = False,
    format_urls: bool = True,
    hydrate_series: bool = True,
    page_summary: dict[str, Any] | None = None,
    candidate_match_keys: dict[
        int, tuple[set[tuple[str, ...]], set[tuple[str, ...]]]
    ]
    | None = None,
    include_content_warnings: bool = True,
    private: dict[str, str] | None = None,
):
    effective_include_imported = include_imported or status in {"saved", "imported", "all"}
    if identity_context is None and status not in {"saved", "imported"}:
        identity_context = _recommendation_identity_context(connection)
    if recommended_limit is not None and status is None and offset == 0:
        if decision_index is None:
            decision_index = active_decision_identity_index(connection)
        if suppressed_shelf_index is None:
            suppressed_shelf_index = suppressed_shelf_identity_index(connection)
        result = _recommendation_rows(
            connection,
            statuses=("recommended",),
            limit=recommended_limit,
            search=search,
            search_mode=search_mode,
            semantic_query_vector=semantic_query_vector,
            semantic_target_fence=semantic_target_fence,
            genre=genre,
            exclude_genres=exclude_genres,
            source_id=source_id,
            length=length,
            series_mode=series_mode,
            author_familiarity=author_familiarity,
            similar_to_read=similar_to_read,
            similar_to_candidate=similar_to_candidate,
            similar_to_list=similar_to_list,
            published_after=published_after,
            published_before=published_before,
            release_status=release_status,
            owned_only=owned_only,
            book_format=book_format,
            narrator=narrator,
            translator=translator,
            translated_only=translated_only,
            original_language=original_language,
            country=country,
            on_loan_only=on_loan_only,
            on_hold_only=on_hold_only,
            award=award,
            honor_level=honor_level,
            sort=sort,
            identity_context=identity_context,
            decision_index=decision_index,
            suppressed_shelf_index=suppressed_shelf_index,
            page_summary=page_summary,
            candidate_match_keys=candidate_match_keys,
            candidate_ids=candidate_ids,
            include_content_warnings=include_content_warnings,
            private=private,
        )
        result.extend(
            _recommendation_rows(
                connection,
                statuses=("saved", "imported", "new"),
                limit=None,
                search=search,
                genre=genre,
                exclude_genres=exclude_genres,
                source_id=source_id,
                published_after=published_after,
                published_before=published_before,
                release_status=release_status,
                sort=sort,
                length=length,
                series_mode=series_mode,
                author_familiarity=author_familiarity,
                owned_only=owned_only,
                book_format=book_format,
                narrator=narrator,
                translator=translator,
                translated_only=translated_only,
                original_language=original_language,
                country=country,
                on_loan_only=on_loan_only,
                on_hold_only=on_hold_only,
                award=award,
                honor_level=honor_level,
                identity_context=identity_context,
                decision_index=decision_index,
                suppressed_shelf_index=suppressed_shelf_index,
                include_imported=effective_include_imported,
                candidate_match_keys=candidate_match_keys,
                candidate_ids=candidate_ids,
                include_content_warnings=include_content_warnings,
                private=private,
            )
        )
    else:
        statuses = (
            ("rejected", "maybe_later", "dnf")
            if status == "decisions"
            else ("saved", "imported")
            if status == "saved" and effective_include_imported
            else None if not status or status == "all" else (status,)
        )
        result = _recommendation_rows(
            connection,
            statuses=statuses,
            limit=limit,
            offset=offset,
            search=search,
            search_mode=search_mode,
            semantic_query_vector=semantic_query_vector,
            semantic_target_fence=semantic_target_fence,
            genre=genre,
            exclude_genres=exclude_genres,
            source_id=source_id,
            length=length,
            series_mode=series_mode,
            author_familiarity=author_familiarity,
            similar_to_read=similar_to_read,
            similar_to_candidate=similar_to_candidate,
            similar_to_list=similar_to_list,
            published_after=published_after,
            published_before=published_before,
            release_status=release_status,
            owned_only=owned_only,
            book_format=book_format,
            narrator=narrator,
            translator=translator,
            translated_only=translated_only,
            original_language=original_language,
            country=country,
            on_loan_only=on_loan_only,
            on_hold_only=on_hold_only,
            award=award,
            honor_level=honor_level,
            sort=sort,
            identity_context=identity_context,
            decision_index=decision_index,
            suppressed_shelf_index=suppressed_shelf_index,
            include_imported=effective_include_imported,
            page_summary=page_summary,
            candidate_match_keys=candidate_match_keys,
            candidate_ids=candidate_ids,
            retain_digest_duplicates=retain_digest_duplicates,
            include_content_warnings=include_content_warnings,
            private=private,
        )
    for item in result:
        item["source_enabled"] = bool(item.get("source_enabled", 1))
        if "source_filter_eligible" in item:
            item["source_filter_eligible"] = bool(item["source_filter_eligible"])
        raw_genres = _parse_json_list(item.get("genres"))
        item["_raw_genres"] = raw_genres
        item["genres"] = normalize_subjects(raw_genres, limit=8)
        item["tags"] = normalize_personal_tags(_parse_json_list(item.get("tags")))
        item["owned"] = bool(item.get("owned"))
        item["book_format"] = normalize_book_format(item.get("book_format"))
        item["moods"] = parse_stored_moods(item.get("moods"))
        item["pace"] = normalize_pace(item.get("pace"))
        item["narrator"] = normalize_contributor_credit(item.get("narrator"))
        item["translator"] = normalize_contributor_credit(item.get("translator"))
        item["original_language"] = normalize_original_language(
            item.get("original_language")
        )
        item["country"] = normalize_country(item.get("country"))
        item["audio_minutes"] = normalize_audio_minutes(item.get("audio_minutes"))
        item["shelf_location"] = normalize_shelf_location(item.get("shelf_location"))
        item["acquisition_source"] = normalize_acquisition_source(
            item.get("acquisition_source")
        )
        item["acquired_at"] = normalize_acquired_at(item.get("acquired_at"))
        item["purchase_price"] = normalize_purchase_price(item.get("purchase_price"))
        item["recommended_by"] = normalize_recommended_by(item.get("recommended_by"))
        item["copy_condition"] = normalize_copy_condition(item.get("copy_condition"))
        item["inventory_status"] = normalize_inventory_status(
            item.get("inventory_status")
        )
        item["last_verified_at"] = normalize_last_verified_at(
            item.get("last_verified_at")
        )
        item.setdefault("active_loan", None)
        item.setdefault("awards", [])
        item["explanation"] = normalize_explanation_items(
            _parse_json_list(item.get("explanation")),
            genres=item["genres"],
            author=item.get("author"),
            release_date=item.get("release_date"),
        )
    if hydrate_series:
        started_series = _resolve_started_series(
            identity_context=identity_context,
            connection=connection,
            exclude_muted=_status_applies_muted_series(status),
        )
        _hydrate_recommendation_series_labels(
            result,
            connection=connection,
            started_series=started_series,
        )
    if format_urls:
        _format_recommendation_urls(result)
    return result

@app.get("/api/recommendations")
def recommendations(
    response: Response,
    status: Annotated[Literal["recommended", "saved", "imported", "all", "decisions", "rejected", "maybe_later", "dnf"] | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 100,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
    search: Annotated[str | None, Query(max_length=200)] = None,
    search_mode: Annotated[Literal["literal", "semantic"], Query()] = "literal",
    genre: Annotated[str | None, Query(max_length=100)] = None,
    exclude_genre: Annotated[list[str] | None, Query()] = None,
    source_id: Annotated[int | None, Query(ge=1)] = None,
    length: Annotated[str | None, Query(max_length=20)] = None,
    series_mode: Annotated[Literal["all", "standalone", "started_series", "series_starter"] | None, Query()] = None,
    author_familiarity: Annotated[Literal["all", "read_authors", "new_authors", "followed_authors"] | None, Query()] = None,
    similar_to_read: Annotated[int | None, Query(ge=1)] = None,
    similar_to_candidate: Annotated[int | None, Query(ge=1)] = None,
    similar_to_list: Annotated[int | None, Query(ge=1)] = None,
    published_after: Annotated[str | None, Query()] = None,
    published_before: Annotated[str | None, Query()] = None,
    release_status: Annotated[str | None, Query()] = None,
    owned_only: Annotated[bool, Query()] = False,
    book_format: Annotated[str | None, Query()] = None,
    narrator: Annotated[str | None, Query(max_length=300)] = None,
    translator: Annotated[str | None, Query(max_length=300)] = None,
    translated_only: Annotated[bool, Query()] = False,
    original_language: Annotated[str | None, Query(max_length=100)] = None,
    country: Annotated[str | None, Query(max_length=100)] = None,
    on_loan_only: Annotated[bool, Query()] = False,
    on_hold_only: Annotated[bool, Query()] = False,
    award: Annotated[str | None, Query(max_length=200)] = None,
    honor_level: Annotated[str | None, Query(max_length=32)] = None,
    sort: Annotated[str | None, Query()] = None,
    seed_run_id: Annotated[
        str | None,
        Query(
            min_length=8,
            max_length=128,
            pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{7,127}$",
        ),
    ] = None,
):
    _validate_similarity_anchor_params(
        similar_to_read=similar_to_read,
        similar_to_candidate=similar_to_candidate,
        similar_to_list=similar_to_list,
    )
    if search_mode == "semantic" and (
        similar_to_read is not None
        or similar_to_candidate is not None
        or similar_to_list is not None
    ):
        raise HTTPException(
            status_code=400,
            detail="Choose either semantic search or similar-book filtering, not both.",
        )
    clean_exclude_genres = _validate_exclude_genres_query(exclude_genre)
    clean_published_after, clean_published_before = _validate_publication_year_bounds(
        published_after, published_before
    )
    clean_release_status = _validate_release_status_query(release_status)
    clean_sort = _validate_sort_query(sort)
    clean_length = _validate_length_query(length)
    clean_book_format = _validate_book_format_query(book_format)
    clean_narrator = normalize_contributor_credit(narrator)
    clean_translator = normalize_contributor_credit(translator)
    clean_award = _validate_award_query(award)
    clean_honor_level = _validate_honor_level_query(honor_level)
    clean_original_language = normalize_original_language(original_language)
    clean_country = normalize_country(country)
    page_summary: dict[str, Any] = {}
    effective_search_mode: Literal["literal", "semantic"] = "literal"
    semantic_query_vector: np.ndarray | None = None
    semantic_target_fence: EmbeddingTargetFence | None = None
    if search_mode == "semantic" and search and search.strip():
        semantic_query_vector, semantic_target_fence, semantic_meta = (
            _resolve_semantic_search_query(search)
        )
        page_summary["semantic_search"] = semantic_meta
        if semantic_query_vector is not None:
            effective_search_mode = "semantic"
    values, run_id, has_more = tracked_recommendations_page(
        status=status,
        limit=limit,
        offset=offset,
        search=search,
        search_mode=effective_search_mode,
        semantic_query_vector=semantic_query_vector,
        semantic_target_fence=semantic_target_fence,
        genre=genre,
        exclude_genres=clean_exclude_genres,
        source_id=source_id,
        length=clean_length,
        series_mode=series_mode,
        author_familiarity=author_familiarity,
        similar_to_read=similar_to_read,
        similar_to_candidate=similar_to_candidate,
        similar_to_list=similar_to_list,
        published_after=clean_published_after,
        published_before=clean_published_before,
        release_status=clean_release_status,
        owned_only=owned_only,
        book_format=clean_book_format,
        narrator=clean_narrator,
        translator=clean_translator,
        translated_only=translated_only,
        original_language=clean_original_language,
        country=clean_country,
        on_loan_only=on_loan_only,
        on_hold_only=on_hold_only,
        award=clean_award,
        honor_level=clean_honor_level,
        sort=clean_sort,
        include_imported=status in {"saved", "imported", "all"},
        page_summary=page_summary,
        seed_run_id=seed_run_id,
    )
    shortlist_ids = [
        int(item["id"])
        for item in values
        if item.get("status") in {"saved", "imported"} and item.get("id") is not None
    ]
    shortlist_run_ids: dict[int, str] = {}
    if shortlist_ids:
        with connect() as shortlist_con:
            shortlist_run_ids = active_save_run_ids_in_connection(
                shortlist_con, shortlist_ids
            )
    for item in values:
        if item.get("status") == "recommended":
            item["recommendation_run_id"] = run_id if run_id else ""
        elif item.get("status") in {"saved", "imported"}:
            item["recommendation_run_id"] = (
                shortlist_run_ids.get(int(item["id"]), "")
                if item.get("id") is not None
                else ""
            )
        else:
            item["recommendation_run_id"] = ""
    response.headers["X-Bookward-Has-More"] = "true" if has_more else "false"
    if run_id:
        response.headers["X-Bookward-Recommendation-Run"] = run_id
    similar_anchor = page_summary.get("similar_anchor")
    if isinstance(similar_anchor, dict):
        response.headers["X-Bookward-Similar-Anchor"] = json.dumps(
            similar_anchor, ensure_ascii=True, separators=(",", ":")
        )
    semantic_search_meta = page_summary.get("semantic_search")
    if isinstance(semantic_search_meta, dict):
        response.headers["X-Bookward-Semantic-Search"] = json.dumps(
            semantic_search_meta, ensure_ascii=True, separators=(",", ":")
        )
    return values


def _mark_candidate_read_in_connection(
    con,
    candidate,
    rating=None,
    session_id=None,
    *,
    run_id: str | None = None,
    read_timezone: str | None = None,
    historical: bool = False,
    read_at: str | None = None,
    rating_provided: bool = False,
    read_at_provided: bool = False,
    review: str | None = None,
    review_provided: bool = False,
    review_dimensions: dict[str, int | float] | None = None,
    review_dimensions_provided: bool = False,
    owned: bool | None = None,
    owned_provided: bool = False,
    book_format: str | None = None,
    book_format_provided: bool = False,
    narrator: str | None = None,
    narrator_provided: bool = False,
    translator: str | None = None,
    translator_provided: bool = False,
    original_language: str | None = None,
    original_language_provided: bool = False,
    country: str | None = None,
    country_provided: bool = False,
    audio_minutes: int | None = None,
    audio_minutes_provided: bool = False,
    strip_unverified_read_isbn: str = "",
    transfer_summary_out: dict[str, int] | None = None,
):
    demo_existing = con.execute(
        "SELECT 1 FROM reads WHERE title=? AND author=? AND source='demo'",
        (candidate["title"], candidate["author"]),
    ).fetchone()
    purge_demo_reads(con)
    candidate_dict = dict(candidate)
    reconciler = ExistingReadReconciler(con)
    existing, _existing_idx, _is_exact_pair = reconciler.find_match(candidate_dict)
    existing_is_real = existing is not None
    already_present = existing_is_real or (demo_existing is not None)
    now_iso = datetime.now(UTC).isoformat()
    projected_candidate = _projected_verified_identity_row(candidate)
    openlibrary_work_id = book_openlibrary_work_id(projected_candidate)
    isbn13, _isbn10 = isbn_parts(
        candidate_dict.get("quality_isbn13") or candidate_dict.get("isbn13"),
        candidate_dict.get("quality_isbn10") or candidate_dict.get("isbn10"),
    )
    existing_read_events: list[dict[str, Any]] = []
    was_historical_triage = False
    if existing_is_real:
        assert existing is not None
        existing_id_int = int(existing["id"])
        existing_read_events = load_read_events_for_read_in_connection(
            con,
            existing_id_int,
            manual_read_glob=f"manual-read:[0-9]*:{existing_id_int:08d}",
        )
        was_historical_triage = any(
            str(ev["event_key"]).startswith("manual-read:")
            and _event_marked_historical(ev.get("metadata"))
            for ev in existing_read_events
        )
    candidate_tags = normalize_personal_tags(_parse_json_list(candidate_dict.get("tags")))
    candidate_owned = int(bool(candidate_dict.get("owned")))
    candidate_format = normalize_book_format(candidate_dict.get("book_format"))
    candidate_narrator = normalize_contributor_credit(candidate_dict.get("narrator"))
    candidate_translator = normalize_contributor_credit(candidate_dict.get("translator"))
    candidate_original_language = normalize_original_language(
        candidate_dict.get("original_language")
    )
    candidate_country = normalize_country(candidate_dict.get("country"))
    candidate_audio_minutes = normalize_audio_minutes(candidate_dict.get("audio_minutes"))
    candidate_content_warnings = _normalize_content_warnings_note(
        candidate_dict.get("content_warnings")
    )
    candidate_shelf_location = normalize_shelf_location(
        candidate_dict.get("shelf_location")
    )
    candidate_acquisition_source = normalize_acquisition_source(
        candidate_dict.get("acquisition_source")
    )
    candidate_acquired_at = normalize_acquired_at(candidate_dict.get("acquired_at"))
    candidate_purchase_price = normalize_purchase_price(
        candidate_dict.get("purchase_price")
    )
    candidate_recommended_by = normalize_recommended_by(candidate_dict.get("recommended_by"))
    candidate_copy_condition = normalize_copy_condition(
        candidate_dict.get("copy_condition")
    )
    candidate_inventory_status = normalize_inventory_status(
        candidate_dict.get("inventory_status")
    )
    candidate_last_verified_at = normalize_last_verified_at(
        candidate_dict.get("last_verified_at")
    )
    candidate_moods = parse_stored_moods(candidate_dict.get("moods"))
    candidate_pace = normalize_pace(candidate_dict.get("pace"))
    if not existing_is_real:
        target_source = "manual_history" if historical else "manual"
        target_rating = rating
        target_read_at = (
            read_at
            if (historical or read_at_provided or read_at is not None)
            else now_iso
        )
        target_owned = (
            int(bool(owned))
            if owned_provided and owned is not None
            else candidate_owned
        )
        target_book_format = (
            normalize_book_format(book_format)
            if book_format_provided
            else candidate_format
        )
        target_narrator = (
            normalize_contributor_credit(narrator)
            if narrator_provided
            else candidate_narrator
        )
        target_translator = (
            normalize_contributor_credit(translator)
            if translator_provided
            else candidate_translator
        )
        target_original_language = (
            normalize_original_language(original_language)
            if original_language_provided
            else candidate_original_language
        )
        target_country = (
            normalize_country(country)
            if country_provided
            else candidate_country
        )
        target_audio_minutes = (
            normalize_audio_minutes(audio_minutes)
            if audio_minutes_provided
            else candidate_audio_minutes
        )
        cursor = con.execute(
            "INSERT INTO reads(title,author,rating,read_at,isbn,source,"
            "openlibrary_work_id,openlibrary_lookup_attempted_at,review,review_dimensions,tags,owned,book_format,narrator,translator,original_language,country,audio_minutes,content_warnings,"
            "shelf_location,acquisition_source,acquired_at,purchase_price,recommended_by,copy_condition,inventory_status,last_verified_at,moods,pace) "
            "VALUES(?,?,?,?,?,?,?,"
            "CASE WHEN ?!='' THEN CURRENT_TIMESTAMP ELSE NULL END,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                candidate["title"],
                candidate["author"],
                target_rating,
                target_read_at,
                isbn13 or None,
                target_source,
                openlibrary_work_id,
                openlibrary_work_id,
                review or "",
                serialize_review_dimensions_for_storage(review_dimensions)
                if review_dimensions_provided
                else None,
                json.dumps(candidate_tags, ensure_ascii=False),
                target_owned,
                target_book_format,
                target_narrator,
                target_translator,
                target_original_language,
                target_country,
                target_audio_minutes,
                candidate_content_warnings,
                candidate_shelf_location,
                candidate_acquisition_source,
                candidate_acquired_at,
                candidate_purchase_price,
                candidate_recommended_by,
                candidate_copy_condition,
                candidate_inventory_status,
                candidate_last_verified_at,
                serialize_moods_for_storage(candidate_moods),
                candidate_pace,
            ),
        )
        read_row_id = int(cursor.lastrowid)
        upsert_read_completion(
            con,
            read_row_id,
            read_at=target_read_at,
            rating=target_rating,
            review=review or "",
            source=target_source,
        )
    else:
        assert existing is not None
        read_row_id = int(existing["id"])
        existing_source_lower = str(existing["source"] or "").strip().casefold()
        existing_rating = _normalized_read_rating(existing["rating"])
        target_rating = (
            rating
            if rating_provided or rating is not None
            else existing_rating
        )
        if read_at_provided:
            target_read_at = read_at
        elif existing["read_at"] is not None:
            target_read_at = existing["read_at"]
        elif (
            historical
            or was_historical_triage
            or existing_source_lower in HISTORICAL_READ_SOURCES
        ):
            target_read_at = None
        else:
            target_read_at = now_iso
        target_source = str(existing["source"] or "manual")
        if read_at_provided and target_read_at is None and target_source == "manual":
            target_source = "manual_history"
        target_isbn = existing["isbn"] or (isbn13 or None)
        target_review = (
            (review or "")
            if review_provided
            else str(existing.get("review") or "")
        )
        target_review_dimensions = (
            serialize_review_dimensions_for_storage(review_dimensions)
            if review_dimensions_provided
            else serialize_review_dimensions_for_storage(
                existing.get("review_dimensions")
            )
        )
        existing_tags = normalize_personal_tags(_parse_json_list(existing.get("tags")))
        target_tags = normalize_personal_tags([*existing_tags, *candidate_tags])
        existing_owned = int(bool(existing.get("owned")))
        target_owned = (
            int(bool(owned))
            if owned_provided and owned is not None
            else (1 if (existing_owned or candidate_owned) else 0)
        )
        existing_book_format = normalize_book_format(existing.get("book_format"))
        target_book_format = (
            normalize_book_format(book_format)
            if book_format_provided
            else (existing_book_format or candidate_format)
        )
        existing_narrator = normalize_contributor_credit(existing.get("narrator"))
        target_narrator = (
            normalize_contributor_credit(narrator)
            if narrator_provided
            else (existing_narrator or candidate_narrator)
        )
        existing_translator = normalize_contributor_credit(existing.get("translator"))
        target_translator = (
            normalize_contributor_credit(translator)
            if translator_provided
            else (existing_translator or candidate_translator)
        )
        existing_original_language = normalize_original_language(
            existing.get("original_language")
        )
        target_original_language = (
            normalize_original_language(original_language)
            if original_language_provided
            else (existing_original_language or candidate_original_language)
        )
        existing_country = normalize_country(existing.get("country"))
        target_country = (
            normalize_country(country)
            if country_provided
            else (existing_country or candidate_country)
        )
        existing_audio_minutes = normalize_audio_minutes(existing.get("audio_minutes"))
        target_audio_minutes = (
            normalize_audio_minutes(audio_minutes)
            if audio_minutes_provided
            else (existing_audio_minutes or candidate_audio_minutes)
        )
        existing_content_warnings = _normalize_content_warnings_note(
            existing.get("content_warnings")
        )
        target_content_warnings = merge_content_warnings_notes(
            existing_content_warnings,
            candidate_content_warnings,
        )
        target_shelf_location = (
            normalize_shelf_location(existing.get("shelf_location"))
            or candidate_shelf_location
        )
        target_acquisition_source = (
            normalize_acquisition_source(existing.get("acquisition_source"))
            or candidate_acquisition_source
        )
        target_acquired_at = (
            normalize_acquired_at(existing.get("acquired_at"))
            or candidate_acquired_at
        )
        target_purchase_price = (
            normalize_purchase_price(existing.get("purchase_price"))
            or candidate_purchase_price
        )
        target_recommended_by = (
            normalize_recommended_by(existing.get("recommended_by"))
            or candidate_recommended_by
        )
        target_copy_condition = (
            normalize_copy_condition(existing.get("copy_condition"))
            or candidate_copy_condition
        )
        target_inventory_status = (
            normalize_inventory_status(existing.get("inventory_status"))
            or candidate_inventory_status
        )
        target_last_verified_at = (
            normalize_last_verified_at(existing.get("last_verified_at"))
            or candidate_last_verified_at
        )
        target_moods = merge_moods(existing.get("moods"), candidate_moods)
        target_pace = normalize_pace(existing.get("pace")) or candidate_pace
        con.execute(
            "UPDATE reads SET rating=?, read_at=?, isbn=?, source=?, review=?, review_dimensions=?, tags=?, owned=?, book_format=?, narrator=?, translator=?, original_language=?, country=?, audio_minutes=?, content_warnings=?, "
            "shelf_location=?, acquisition_source=?, acquired_at=?, purchase_price=?, recommended_by=?, copy_condition=?, inventory_status=?, last_verified_at=?, moods=?, pace=? WHERE id=?",
            (
                target_rating,
                target_read_at,
                target_isbn,
                target_source,
                target_review,
                target_review_dimensions,
                json.dumps(target_tags, ensure_ascii=False),
                target_owned,
                target_book_format,
                target_narrator,
                target_translator,
                target_original_language,
                target_country,
                target_audio_minutes,
                target_content_warnings,
                target_shelf_location,
                target_acquisition_source,
                target_acquired_at,
                target_purchase_price,
                target_recommended_by,
                target_copy_condition,
                target_inventory_status,
                target_last_verified_at,
                serialize_moods_for_storage(target_moods),
                target_pace,
                read_row_id,
            ),
        )
        upsert_read_completion(
            con,
            read_row_id,
            read_at=target_read_at,
            rating=target_rating,
            review=target_review,
            source=target_source,
        )
    transfer_summary = transfer_book_links_in_connection(
        con,
        source_kind="candidate",
        source_id=int(candidate["id"]),
        target_kind="read",
        target_id=read_row_id,
    )
    if transfer_summary_out is not None:
        transfer_summary_out.update(transfer_summary)
    read = con.execute(
        "SELECT id,title,author,additional_authors,rating,read_at,source,isbn,openlibrary_work_id,created_at,review,review_dimensions,tags,owned,book_format,narrator,translator,original_language,country,audio_minutes,content_warnings,"
        "shelf_location,acquisition_source,acquired_at,purchase_price,recommended_by,copy_condition,inventory_status,last_verified_at,moods,pace "
        "FROM reads WHERE id=?",
        (read_row_id,),
    ).fetchone()
    if openlibrary_work_id:
        con.execute(
            "UPDATE reads SET openlibrary_work_id=?,"
            "openlibrary_lookup_attempted_at=COALESCE(openlibrary_lookup_attempted_at,CURRENT_TIMESTAMP) "
            "WHERE id=? AND COALESCE(openlibrary_work_id,'')=''",
            (openlibrary_work_id, read["id"]),
        )
        read = con.execute(
            "SELECT id,title,author,additional_authors,rating,read_at,source,isbn,openlibrary_work_id,created_at,review,review_dimensions,tags,owned,book_format,narrator,translator,original_language,country,audio_minutes,content_warnings,"
            "shelf_location,acquisition_source,acquired_at,purchase_price,recommended_by,copy_condition,inventory_status,last_verified_at,moods,pace "
            "FROM reads WHERE id=?",
            (read["id"],),
        ).fetchone()
    # Manual Bookward completions promote matching shelf entries across all
    # tracker sources (`GOODREADS_SHELF_SOURCES`) and shelf states (`to-read`,
    # `currently-reading`, `did-not-finish`) while keeping prior scoring batches
    # and serving runs intact for outcome attribution.
    con.execute(
        "DELETE FROM goodreads_shelf_items WHERE title=? AND author=?",
        (candidate["title"], candidate["author"]),
    )
    if (read["title"], read["author"]) != (candidate["title"], candidate["author"]):
        con.execute(
            "DELETE FROM goodreads_shelf_items WHERE title=? AND author=?",
            (read["title"], read["author"]),
        )
    remaining_shelf_rows = con.execute(
        "SELECT id, shelf, source, title, author, additional_authors, isbn, openlibrary_work_id "
        "FROM goodreads_shelf_items"
    ).fetchall()
    if remaining_shelf_rows:
        read_metadata_rows = [
            dict(mrow)
            for mrow in con.execute(
                "SELECT read_id, verified_work_id, identity_provider, "
                "identity_provider_id, identity_hash "
                "FROM read_metadata WHERE read_id=? AND verified_work_id != ''",
                (read["id"],),
            ).fetchall()
        ]
        projected_shelf_read = read_identity_rows_with_current_verified_work_ids(
            [dict(read)], read_metadata_rows
        )[0]
        if (
            strip_unverified_read_isbn
            and isbn_parts(projected_shelf_read.get("isbn"))[0]
            == strip_unverified_read_isbn
        ):
            projected_shelf_read = {**projected_shelf_read, "isbn": ""}
        target_shelf_lookup = AsymmetricIdentityLookup.from_rows(
            [
                projected_candidate,
                projected_shelf_read,
            ]
        )
        matching_shelf_ids = [
            int(srow["id"])
            for srow in remaining_shelf_rows
            if target_shelf_lookup.matches(dict(srow))
        ]
        for start in range(0, len(matching_shelf_ids), 500):
            chunk = matching_shelf_ids[start : start + 500]
            marks = ",".join("?" for _ in chunk)
            con.execute(
                f"DELETE FROM goodreads_shelf_items WHERE id IN ({marks})",
                chunk,
            )
    clicked_candidate_id = int(candidate["id"])
    read_id_int = int(read["id"])
    validated_read_tz = validated_iana_timezone(read_timezone)
    normalized_explicit_run_id = run_id.strip() if isinstance(run_id, str) else None
    if normalized_explicit_run_id == "":
        normalized_explicit_run_id = None
    explicit_impression = None
    if normalized_explicit_run_id is not None:
        try:
            _validate_identifier(normalized_explicit_run_id, "recommendation run")
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        explicit_impression = _run_impression(
            con, normalized_explicit_run_id, clicked_candidate_id
        )
        if explicit_impression is None:
            raise HTTPException(400, "Recommendation run does not contain this candidate")
    if any(
        str(item["event_key"]).startswith("manual-read:")
        for item in existing_read_events
    ):
        try:
            reconcile_read_outcomes_in_connection(
                con,
                dict(read),
                read_at_updated=read_at_provided,
                force_historical=bool(historical),
                read_timezone=validated_read_tz,
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return read, already_present

    saved_rating = _normalized_read_rating(read["rating"])
    read_dict = dict(read)
    effective_read_at = resolve_earliest_read_at(
        read_dict, fetch_earliest_read_at_map(con, [read_id_int])
    )
    read_time, day_precision = _read_time(effective_read_at)
    effective_read_tz = validated_read_tz if day_precision else None
    skip_attribution = bool(historical) or was_historical_triage
    target_candidate_id = clicked_candidate_id
    impression = None
    if not skip_attribution and read_time is not None:
        impression = resolve_preceding_discover_impression_in_connection(
            con,
            clicked_candidate_id,
            read_time,
            day_precision,
            read_timezone=effective_read_tz,
            preferred_run_id=normalized_explicit_run_id,
        )
        if impression is None:
            best_cand, best_imp = select_best_candidate_for_read_in_connection(
                con,
                read_dict,
                read_time=read_time,
                day_precision=day_precision,
                read_timezone=effective_read_tz,
                preferred_candidate_id=clicked_candidate_id,
                extra_match_rows=[candidate_dict],
            )
            if best_cand is not None and best_imp is not None:
                target_candidate_id = int(best_cand["id"])
                impression = best_imp
    label, label_kind, confidence = _read_label({"rating": saved_rating})
    event_metadata: dict[str, Any] = {
        "read_source": str(read["source"] or "unknown")[:32],
        "time_precision": (
            "unknown"
            if read_time is None
            else ("day" if day_precision else "timestamp")
        ),
    }
    if effective_read_tz:
        event_metadata["read_timezone"] = effective_read_tz
    if skip_attribution:
        event_metadata["historical"] = True
    target_manual_key = f"manual-read:{target_candidate_id}:{read_id_int:08d}"
    matched_existing_key = next(
        (
            str(item["event_key"])
            for item in existing_read_events
            if int(item["candidate_id"]) == target_candidate_id
        ),
        None,
    )
    event_key = (
        matched_existing_key
        if matched_existing_key is not None
        else target_manual_key
    )
    occurred_at = effective_read_at or now_iso
    try:
        for existing_event in existing_read_events:
            if str(existing_event["event_key"]) != event_key:
                record_event_in_connection(
                    con,
                    event_key=str(existing_event["event_key"]),
                    candidate_id=int(existing_event["candidate_id"]),
                    event_type="read",
                    value=saved_rating,
                    source="manual_read",
                    run_id=None,
                    metadata=event_metadata,
                    occurred_at=occurred_at,
                    clear_read_outcome=True,
                )
        recorded = record_event_in_connection(
            con,
            event_key=event_key,
            candidate_id=target_candidate_id,
            event_type="read",
            value=saved_rating,
            source="manual_read",
            run_id=str(impression["run_id"]) if impression is not None else None,
            metadata=event_metadata,
            occurred_at=occurred_at,
            label=label if impression is not None else None,
            label_kind=label_kind if impression is not None else None,
            confidence=confidence if impression is not None else None,
            read_id=read_id_int if impression is not None else None,
            clear_read_outcome=impression is None,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if impression is None:
        con.execute(
            "DELETE FROM recommendation_outcomes WHERE read_id=? OR event_id=?",
            (read_id_int, int(recorded["id"])),
        )
    else:
        con.execute(
            "DELETE FROM recommendation_outcomes WHERE read_id=? AND NOT (impression_id=? AND event_id=?)",
            (read_id_int, int(impression["id"]), int(recorded["id"])),
        )
    return read, already_present


def _is_candidate_restorable(candidate, *, con=None) -> bool:
    try:
        _ensure_candidate_restorable(candidate, con=con)
    except HTTPException:
        return False
    return True


def _is_manual_check_only_candidate(candidate, *, con=None) -> bool:
    candidate_dict = dict(candidate)
    if bool(int(candidate_dict.get("source_enabled") or 0)):
        return False
    candidate_id = candidate_dict.get("id")
    linked_candidate_id = (
        int(candidate_id)
        if candidate_id is not None and has_candidate_sources_table(con)
        else None
    )
    if linked_candidate_id is not None:
        enabled_by_id = _enabled_candidate_sources_by_id(
            [linked_candidate_id], connection=con
        )
        if linked_candidate_id in enabled_by_id:
            return False

    source_kinds: set[str] = set()
    source_id = candidate_dict.get("source_id")
    if source_id is not None:
        primary_source = (
            con.execute(
                "SELECT kind, enabled FROM sources WHERE id=?",
                (int(source_id),),
            ).fetchone()
            if con is not None
            else row(
                "SELECT kind, enabled FROM sources WHERE id=?",
                (int(source_id),),
            )
        )
        if primary_source is not None:
            if bool(int(primary_source["enabled"] or 0)):
                return False
            source_kinds.add(str(primary_source["kind"] or "").strip())

    if linked_candidate_id is not None:
        linked_sources = (
            con.execute(
                "SELECT s.kind, s.enabled "
                "FROM candidate_sources cs "
                "JOIN sources s ON s.id = cs.source_id "
                "WHERE cs.candidate_id = ?",
                (linked_candidate_id,),
            ).fetchall()
            if con is not None
            else rows(
                "SELECT s.kind, s.enabled "
                "FROM candidate_sources cs "
                "JOIN sources s ON s.id = cs.source_id "
                "WHERE cs.candidate_id = ?",
                (linked_candidate_id,),
            )
        )
        for linked in linked_sources:
            if bool(int(linked["enabled"] or 0)):
                return False
            source_kinds.add(str(linked["kind"] or "").strip())

    return source_kinds == {MANUAL_CHECK_SOURCE_KIND}


def _resolve_restore_target_status(
    candidate,
    *,
    previous_status: str,
    con=None,
) -> str:
    has_positive_score = float(dict(candidate).get("score") or 0) > 0
    if previous_status in {"saved", "imported"}:
        if _is_candidate_restorable(candidate, con=con) and has_positive_score:
            return "recommended"
        if _is_manual_check_only_candidate(candidate, con=con):
            return DORMANT_CHECK_STATUS
        return "new"
    _ensure_candidate_restorable(candidate, con=con)
    return "recommended" if has_positive_score else "new"


def _ensure_candidate_restorable(candidate, *, con=None) -> None:
    candidate_dict = dict(candidate)
    has_enabled_source = bool(int(candidate_dict.get("source_enabled") or 0))
    enabled_source_name = str(candidate_dict.get("source_name") or "").strip()
    if (
        not has_enabled_source
        and candidate_dict.get("id") is not None
        and has_candidate_sources_table(con)
    ):
        enabled_by_id = _enabled_candidate_sources_by_id(
            [int(candidate_dict["id"])], connection=con
        )
        enabled_row = enabled_by_id.get(int(candidate_dict["id"]))
        has_enabled_source = enabled_row is not None
        if enabled_row and enabled_row.get("name"):
            enabled_source_name = str(enabled_row["name"]).strip()
    if not has_enabled_source:
        source_label = str(candidate_dict.get("source_name") or "its source").strip()
        raise HTTPException(
            409,
            f"Cannot return this book to Discover while {source_label} is disabled. "
            "Re-enable the source in Sources, or Shortlist or Mark Read from History.",
        )
    if str(candidate_dict.get("quality_status")) != "accepted":
        raise HTTPException(
            409,
            "Cannot return this book to Discover because it has not passed catalog quality checks. "
            "You can still Shortlist or Mark Read from History.",
        )
    if candidate_dict.get("id") is not None:
        eligible = resolve_eligible_candidate_sources([candidate_dict], con=con)
        if int(candidate_dict["id"]) not in eligible:
            source_label = enabled_source_name or "its source"
            raise HTTPException(
                409,
                f"Cannot return this book to Discover while {source_label} filters exclude its genres. "
                "Update the source filters in Sources, or Shortlist or Mark Read from History.",
            )


def _clear_explicit_feedback_outcomes(
    con,
    candidate_id: int,
    *,
    event_type: str,
    source: str = "ui",
    event_key: str | None = None,
    label_kinds: Sequence[str] = ("explicit_feedback",),
    delete_live: bool = True,
) -> None:
    normalized_kinds = tuple(dict.fromkeys(str(kind) for kind in label_kinds if kind))
    if not normalized_kinds:
        return
    kind_placeholders = ",".join("?" for _ in normalized_kinds)
    now = datetime.now(UTC).isoformat()
    if event_key is not None:
        if delete_live:
            con.execute(
                "DELETE FROM recommendation_outcomes "
                f"WHERE label_kind IN ({kind_placeholders}) AND event_id=("
                "SELECT id FROM recommendation_events WHERE event_key=?)",
                (*normalized_kinds, event_key),
            )
        retract_recommendation_outcome_evidence(
            con,
            candidate_id=candidate_id,
            event_type=event_type,
            source=source,
            occurred_at=now,
            event_key=event_key,
            label_kinds=normalized_kinds,
        )
        return
    if delete_live:
        con.execute(
            "DELETE FROM recommendation_outcomes "
            f"WHERE label_kind IN ({kind_placeholders}) AND ("
            "event_id IN (SELECT id FROM recommendation_events WHERE candidate_id=?) "
            "OR impression_id IN (SELECT id FROM recommendation_impressions WHERE candidate_id=?))",
            (*normalized_kinds, candidate_id, candidate_id),
        )
    retract_recommendation_outcome_evidence(
        con,
        candidate_id=candidate_id,
        event_type=event_type,
        source=source,
        occurred_at=now,
        label_kinds=normalized_kinds,
    )


def _candidates_need_rescore(con, candidate_ids: Sequence[int]) -> bool:
    return candidates_need_scoring_lineage_refresh(con, candidate_ids)


_RESCORE_CHECK_STATUSES = ("recommended", "new", "saved", "imported")


def _collect_rescore_check_ids(con, candidate_ids: Iterable[int]) -> list[int]:
    unique_ids = list(dict.fromkeys(int(cid) for cid in candidate_ids))
    if not unique_ids:
        return []
    marks = ",".join("?" for _ in unique_ids)
    status_marks = ",".join("?" for _ in _RESCORE_CHECK_STATUSES)
    return [
        int(item["id"])
        for item in con.execute(
            f"SELECT id FROM candidates WHERE id IN ({marks}) AND status IN ({status_marks})",
            (*unique_ids, *_RESCORE_CHECK_STATUSES),
        ).fetchall()
    ]


def _apply_feedback(
    candidate_id: int,
    payload: FeedbackIn,
    *,
    source: str = "ui",
) -> dict[str, Any]:
    status = {
        "save": "saved",
        "reject": "rejected",
        "maybe_later": "maybe_later",
        "dnf": "dnf",
        "restore": "recommended",
    }[payload.action]
    needs_rescore = False
    with transaction() as con:
        candidate = con.execute(
            "SELECT c.id, c.title, c.author, c.source_url, c.genres, c.source_id, c.status, c.score, "
            "c.shortlist_position, c.dnf_reason, c.affects_taste, "
            "COALESCE(s.enabled, 0) AS source_enabled, s.name AS source_name, "
            "COALESCE(q.quality_status, 'pending') AS quality_status, "
            "COALESCE(q.flags_json, '[]') AS flags_json "
            "FROM candidates c "
            "LEFT JOIN sources s ON s.id=c.source_id "
            "LEFT JOIN candidate_quality q ON q.candidate_id=c.id "
            "WHERE c.id=?",
            (candidate_id,),
        ).fetchone()
        if not candidate:
            raise HTTPException(404, "Recommendation not found")
        previous_status = str(candidate["status"])
        previous_shortlist_position = _normalize_shortlist_position(
            candidate["shortlist_position"]
        )
        if payload.action == "restore":
            status = _resolve_restore_target_status(
                candidate,
                previous_status=previous_status,
                con=con,
            )
        if status == previous_status and payload.action != "restore":
            return {
                "id": candidate_id,
                "status": status,
            }
        resolved_dnf_reason = (
            payload.dnf_reason if payload.action == "dnf" else None
        )
        resolved_affects_taste: bool | None = (
            resolve_dnf_affects_taste(resolved_dnf_reason, payload.affects_taste)
            if payload.action == "dnf"
            else None
        )
        stored_affects_taste = (
            int(resolved_affects_taste) if resolved_affects_taste is not None else None
        )
        leaving_shortlist = previous_status in {"saved", "imported"} and status not in {
            "saved",
            "imported",
        }
        compacted_positions: list[dict[str, int]] | None = None
        if leaving_shortlist:
            con.execute(
                "UPDATE candidates SET status=?,shortlist_position=NULL,dnf_reason=?,affects_taste=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
                (status, resolved_dnf_reason, stored_affects_taste, candidate_id),
            )
            cleared_prompt_ids = clear_unshortlisted_candidate_prompts_returning_ids(
                con, candidate_id
            )
            recorded_cleared_prompt_ids = serialize_cleared_challenge_prompt_ids(
                cleared_prompt_ids
            )
            compacted_positions = _compact_shortlist_positions_in_connection(con)
            recorded_previous_shortlist_position = previous_shortlist_position
        else:
            con.execute(
                "UPDATE candidates SET status=?,dnf_reason=?,affects_taste=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
                (status, resolved_dnf_reason, stored_affects_taste, candidate_id),
            )
            recorded_previous_shortlist_position = None
            recorded_cleared_prompt_ids = None
        feedback_id = con.execute(
            "INSERT INTO feedback(candidate_id,action,previous_status,previous_shortlist_position,cleared_challenge_prompt_ids,dnf_reason,affects_taste) VALUES(?,?,?,?,?,?,?)",
            (
                candidate_id,
                payload.action,
                previous_status,
                recorded_previous_shortlist_position,
                recorded_cleared_prompt_ids,
                resolved_dnf_reason,
                stored_affects_taste,
            ),
        ).lastrowid
        if payload.action in {"maybe_later", "restore"}:
            _clear_explicit_feedback_outcomes(
                con,
                candidate_id,
                event_type=payload.action,
                source=source,
                label_kinds=FEEDBACK_DECISION_OUTCOME_LABEL_KINDS,
                delete_live=True,
            )
        elif payload.action == "reject":
            _clear_explicit_feedback_outcomes(
                con,
                candidate_id,
                event_type=payload.action,
                source=source,
                label_kinds=SHORTLIST_OUTCOME_LABEL_KINDS,
                delete_live=False,
            )
            _clear_explicit_feedback_outcomes(
                con,
                candidate_id,
                event_type=payload.action,
                source=source,
                label_kinds=("dnf",),
                delete_live=True,
            )
        elif payload.action == "save":
            _clear_explicit_feedback_outcomes(
                con,
                candidate_id,
                event_type="save",
                source=source,
                delete_live=False,
            )
            _clear_explicit_feedback_outcomes(
                con,
                candidate_id,
                event_type="save",
                source=source,
                label_kinds=("dnf",),
                delete_live=True,
            )
        elif payload.action == "dnf" and not resolved_affects_taste:
            _clear_explicit_feedback_outcomes(
                con,
                candidate_id,
                event_type="dnf",
                source=source,
                label_kinds=("dnf",),
                delete_live=True,
            )
        if payload.action == "save":
            label: float | None = 1.0
            label_kind: str | None = "explicit_feedback"
        elif payload.action == "reject":
            label = 0.0
            label_kind = "explicit_feedback"
        elif payload.action == "dnf" and resolved_affects_taste:
            label = 0.0
            label_kind = "dnf"
        else:
            label = None
            label_kind = None
        event_metadata: dict[str, Any] | None = (
            {
                "dnf_reason": resolved_dnf_reason,
                "affects_taste": bool(resolved_affects_taste),
            }
            if payload.action == "dnf"
            else None
        )
        try:
            record_event_in_connection(
                con,
                event_key=f"feedback:{feedback_id}",
                candidate_id=candidate_id,
                event_type=payload.action,
                run_id=payload.run_id,
                source=source,
                metadata=event_metadata,
                label=label,
                label_kind=label_kind,
                confidence=0.8 if payload.run_id and label is not None else 0.5,
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        unhidden_ids: set[int] = set()
        if (
            payload.action in {"save", "restore"}
            or previous_status in {"saved", "imported"}
            or not is_eligible_decision_row(candidate)
        ):
            reconcile_hidden_candidates(
                con,
                candidate_ids=[candidate_id],
                unhidden_ids_out=unhidden_ids,
            )
        check_ids = _collect_rescore_check_ids(con, [candidate_id, *sorted(unhidden_ids)])
        if check_ids:
            needs_rescore = _candidates_need_rescore(con, check_ids)
    clear_llm_rerank_cache(current_profile_id() or "legacy")
    if needs_rescore:
        schedule_eager_rescore_if_needed()
    result: dict[str, Any] = {
        "id": candidate_id,
        "status": status,
    }
    if payload.action == "dnf":
        result["dnf_reason"] = resolved_dnf_reason
        result["affects_taste"] = resolved_affects_taste
    elif previous_status == "dnf":
        result["dnf_reason"] = None
        result["affects_taste"] = None
    if leaving_shortlist and previous_shortlist_position is not None:
        result["shortlist_position"] = None
        result["positions"] = compacted_positions or []
    if (
        payload.action in {"save", "reject", "maybe_later", "dnf", "restore"}
        and previous_status
        and previous_status != "read"
    ):
        result["decision_id"] = int(feedback_id)
    return result


@app.post("/api/recommendations/{candidate_id}/feedback")
def feedback(candidate_id: int, payload: FeedbackIn):
    return _apply_feedback(candidate_id, payload, source="ui")


@app.put("/api/recommendations/{candidate_id}/note")
def update_candidate_note(candidate_id: int, payload: CandidateNoteIn):
    """Save or clear a private personal note on an existing candidate without rescoring."""
    if candidate_id <= 0:
        raise HTTPException(404, "Candidate not found")
    normalized_note = payload.note or ""
    with transaction() as con:
        existing = con.execute(
            "SELECT id, status FROM candidates WHERE id=?",
            (candidate_id,),
        ).fetchone()
        if not existing:
            raise HTTPException(404, "Candidate not found")
        con.execute(
            "UPDATE candidates SET note=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (normalized_note, candidate_id),
        )
        status = str(existing["status"] or "")
    return {
        "id": candidate_id,
        "note": normalized_note,
        "status": status,
        "job_id": None,
    }


@app.put("/api/recommendations/{candidate_id}/content-warnings")
def update_candidate_content_warnings(
    candidate_id: int, payload: ContentWarningsNoteIn
):
    """Save or clear a private personal content warning note on an existing candidate."""
    if candidate_id <= 0:
        raise HTTPException(404, "Candidate not found")
    normalized_note = payload.content_warnings
    with transaction() as con:
        existing = con.execute(
            "SELECT id, status FROM candidates WHERE id=?",
            (candidate_id,),
        ).fetchone()
        if not existing:
            raise HTTPException(404, "Candidate not found")
        con.execute(
            "UPDATE candidates SET content_warnings=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (normalized_note, candidate_id),
        )
        status = str(existing["status"] or "")
    return {
        "id": candidate_id,
        "content_warnings": normalized_note,
        "status": status,
        "job_id": None,
    }


@app.put("/api/recommendations/{candidate_id}/tags")
def update_candidate_tags(candidate_id: int, payload: CandidateTagsIn):
    """Save or clear personal tags on an existing candidate without rescoring."""
    if candidate_id <= 0:
        raise HTTPException(404, "Candidate not found")
    normalized_tags = list(payload.tags or [])
    tags_json = json.dumps(normalized_tags, ensure_ascii=False)
    with transaction() as con:
        existing = con.execute(
            "SELECT id, status FROM candidates WHERE id=?",
            (candidate_id,),
        ).fetchone()
        if not existing:
            raise HTTPException(404, "Candidate not found")
        con.execute(
            "UPDATE candidates SET tags=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (tags_json, candidate_id),
        )
        status = str(existing["status"] or "")
    return {
        "id": candidate_id,
        "tags": normalized_tags,
        "status": status,
        "job_id": None,
    }


@app.put("/api/recommendations/{candidate_id}/metadata")
def update_candidate_metadata(candidate_id: int, payload: CandidateMetadataIn):
    """Update owned status, book format, contributor credits, shelf location, and/or acquisition metadata on a candidate without rescoring."""
    if candidate_id <= 0:
        raise HTTPException(404, "Candidate not found")
    owned_updated = "owned" in payload.model_fields_set
    book_format_updated = "book_format" in payload.model_fields_set
    moods_updated = "moods" in payload.model_fields_set
    pace_updated = "pace" in payload.model_fields_set
    narrator_updated = "narrator" in payload.model_fields_set
    translator_updated = "translator" in payload.model_fields_set
    original_language_updated = "original_language" in payload.model_fields_set
    country_updated = "country" in payload.model_fields_set
    audio_minutes_updated = "audio_minutes" in payload.model_fields_set
    shelf_location_updated = "shelf_location" in payload.model_fields_set
    acquisition_source_updated = "acquisition_source" in payload.model_fields_set
    acquired_at_updated = "acquired_at" in payload.model_fields_set
    purchase_price_updated = "purchase_price" in payload.model_fields_set
    recommended_by_updated = "recommended_by" in payload.model_fields_set
    copy_condition_updated = "copy_condition" in payload.model_fields_set
    inventory_status_updated = "inventory_status" in payload.model_fields_set
    last_verified_at_updated = "last_verified_at" in payload.model_fields_set
    with transaction() as con:
        existing = con.execute(
            "SELECT id, status, owned, book_format, moods, pace, narrator, translator, original_language, country, audio_minutes, "
            "shelf_location, acquisition_source, acquired_at, purchase_price, recommended_by, "
            "copy_condition, inventory_status, last_verified_at "
            "FROM candidates WHERE id=?",
            (candidate_id,),
        ).fetchone()
        if not existing:
            raise HTTPException(404, "Candidate not found")
        next_owned = (
            int(bool(payload.owned))
            if owned_updated
            else int(bool(existing["owned"]))
        )
        next_book_format = (
            payload.book_format
            if book_format_updated
            else normalize_book_format(existing["book_format"])
        )
        next_moods = (
            list(payload.moods or [])
            if moods_updated
            else parse_stored_moods(existing["moods"])
        )
        next_moods_json = serialize_moods_for_storage(next_moods)
        next_pace = (
            payload.pace
            if pace_updated
            else normalize_pace(existing["pace"])
        )
        next_narrator = (
            payload.narrator
            if narrator_updated
            else normalize_contributor_credit(existing["narrator"])
        )
        next_translator = (
            payload.translator
            if translator_updated
            else normalize_contributor_credit(existing["translator"])
        )
        next_original_language = (
            payload.original_language
            if original_language_updated
            else normalize_original_language(existing["original_language"])
        )
        next_country = (
            payload.country
            if country_updated
            else normalize_country(existing["country"])
        )
        next_audio_minutes = (
            payload.audio_minutes
            if audio_minutes_updated
            else normalize_audio_minutes(existing["audio_minutes"])
        )
        next_shelf_location = (
            payload.shelf_location
            if shelf_location_updated
            else normalize_shelf_location(existing["shelf_location"])
        )
        next_acquisition_source = (
            payload.acquisition_source
            if acquisition_source_updated
            else normalize_acquisition_source(existing["acquisition_source"])
        )
        next_acquired_at = (
            payload.acquired_at
            if acquired_at_updated
            else normalize_acquired_at(existing["acquired_at"])
        )
        next_purchase_price = (
            payload.purchase_price
            if purchase_price_updated
            else normalize_purchase_price(existing["purchase_price"])
        )
        next_recommended_by = (
            payload.recommended_by
            if recommended_by_updated
            else normalize_recommended_by(existing["recommended_by"])
        )
        next_copy_condition = (
            payload.copy_condition
            if copy_condition_updated
            else normalize_copy_condition(existing["copy_condition"])
        )
        next_inventory_status = (
            payload.inventory_status
            if inventory_status_updated
            else normalize_inventory_status(existing["inventory_status"])
        )
        next_last_verified_at = (
            payload.last_verified_at
            if last_verified_at_updated
            else normalize_last_verified_at(existing["last_verified_at"])
        )
        con.execute(
            "UPDATE candidates SET owned=?, book_format=?, moods=?, pace=?, narrator=?, translator=?, original_language=?, country=?, audio_minutes=?, "
            "shelf_location=?, acquisition_source=?, acquired_at=?, purchase_price=?, recommended_by=?, "
            "copy_condition=?, inventory_status=?, last_verified_at=?, "
            "updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (
                next_owned,
                next_book_format,
                next_moods_json,
                next_pace,
                next_narrator,
                next_translator,
                next_original_language,
                next_country,
                next_audio_minutes,
                next_shelf_location,
                next_acquisition_source,
                next_acquired_at,
                next_purchase_price,
                next_recommended_by,
                next_copy_condition,
                next_inventory_status,
                next_last_verified_at,
                candidate_id,
            ),
        )
        status = str(existing["status"] or "")
    return {
        "id": candidate_id,
        "owned": bool(next_owned),
        "book_format": next_book_format,
        "moods": next_moods,
        "pace": next_pace,
        "narrator": next_narrator,
        "translator": next_translator,
        "original_language": next_original_language,
        "country": next_country,
        "audio_minutes": next_audio_minutes,
        "shelf_location": next_shelf_location,
        "acquisition_source": next_acquisition_source,
        "acquired_at": next_acquired_at,
        "purchase_price": next_purchase_price,
        "recommended_by": next_recommended_by,
        "copy_condition": next_copy_condition,
        "inventory_status": next_inventory_status,
        "last_verified_at": next_last_verified_at,
        "status": status,
        "job_id": None,
    }


@app.put("/api/recommendations/{candidate_id}/loan")
def upsert_candidate_loan(candidate_id: int, payload: BookLoanIn):
    """Create or update the active loan on a candidate without rescoring."""
    if candidate_id <= 0:
        raise HTTPException(404, "Candidate not found")
    with transaction() as con:
        existing = con.execute(
            "SELECT id, status FROM candidates WHERE id=?",
            (candidate_id,),
        ).fetchone()
        if not existing:
            raise HTTPException(404, "Candidate not found")
        loan = upsert_active_loan(
            con,
            candidate_id=candidate_id,
            direction=payload.direction,
            counterparty=payload.counterparty,
            loaned_at=payload.loaned_at,
            due_at=payload.due_at,
            note=payload.note or "",
            hold_status=payload.hold_status,
            queue_position=payload.queue_position,
            estimated_wait_days=payload.estimated_wait_days,
            pickup_expires_at=payload.pickup_expires_at,
        )
        status = str(existing["status"] or "")
    return {
        "id": candidate_id,
        "active_loan": loan,
        "status": status,
        "job_id": None,
    }


@app.post("/api/recommendations/{candidate_id}/loan/checkout")
def checkout_candidate_hold(
    candidate_id: int,
    payload: BookHoldCheckoutIn | None = Body(default=None),
):
    """Convert an active library hold on a candidate into a borrowed loan."""
    if candidate_id <= 0:
        raise HTTPException(404, "Candidate not found")
    with transaction() as con:
        existing = con.execute(
            "SELECT id, status FROM candidates WHERE id=?",
            (candidate_id,),
        ).fetchone()
        if not existing:
            raise HTTPException(404, "Candidate not found")
        loan = checkout_active_hold(
            con,
            candidate_id=candidate_id,
            loaned_at=payload.loaned_at if payload else None,
            due_at=payload.due_at if payload else None,
            note=payload.note if payload else None,
        )
        if loan is None:
            raise HTTPException(404, "No active library hold found for this book")
        status = str(existing["status"] or "")
    return {
        "id": candidate_id,
        "active_loan": loan,
        "status": status,
        "job_id": None,
    }


@app.post("/api/recommendations/{candidate_id}/loan/return")
def return_candidate_loan(candidate_id: int):
    """Mark the active loan on a candidate as returned without rescoring."""
    if candidate_id <= 0:
        raise HTTPException(404, "Candidate not found")
    with transaction() as con:
        existing = con.execute(
            "SELECT id, status FROM candidates WHERE id=?",
            (candidate_id,),
        ).fetchone()
        if not existing:
            raise HTTPException(404, "Candidate not found")
        returned_loan = mark_active_loan_returned(con, candidate_id=candidate_id)
        if returned_loan is None:
            raise HTTPException(404, "No active loan found for this book")
        status = str(existing["status"] or "")
    return {
        "id": candidate_id,
        "active_loan": None,
        "returned_loan": returned_loan,
        "status": status,
        "job_id": None,
    }


@app.get("/api/recommendations/{candidate_id}/awards")
def list_candidate_awards(candidate_id: int):
    """List structured literary awards attached to a candidate."""
    if candidate_id <= 0:
        raise HTTPException(404, "Candidate not found")
    with connect() as con:
        existing = con.execute(
            "SELECT id, status FROM candidates WHERE id=?",
            (candidate_id,),
        ).fetchone()
        if not existing:
            raise HTTPException(404, "Candidate not found")
        awards = list_book_awards(con, candidate_id=candidate_id)
        status = str(existing["status"] or "")
    return {
        "id": candidate_id,
        "awards": awards,
        "status": status,
    }


@app.post("/api/recommendations/{candidate_id}/awards")
def create_candidate_award(candidate_id: int, payload: BookAwardIn):
    """Add a structured literary award to a candidate without rescoring."""
    if candidate_id <= 0:
        raise HTTPException(404, "Candidate not found")
    with transaction() as con:
        existing = con.execute(
            "SELECT id, status FROM candidates WHERE id=?",
            (candidate_id,),
        ).fetchone()
        if not existing:
            raise HTTPException(404, "Candidate not found")
        award = create_book_award(
            con,
            candidate_id=candidate_id,
            award_name=payload.award_name,
            award_year=payload.award_year,
            honor_level=payload.honor_level,
            category=payload.category or "",
        )
        awards = list_book_awards(con, candidate_id=candidate_id)
        status = str(existing["status"] or "")
    return {
        "id": candidate_id,
        "award": award,
        "awards": awards,
        "status": status,
        "job_id": None,
    }


@app.put("/api/recommendations/{candidate_id}/awards/{award_id}")
def update_candidate_award(candidate_id: int, award_id: int, payload: BookAwardIn):
    """Update a structured literary award on a candidate without rescoring."""
    if candidate_id <= 0:
        raise HTTPException(404, "Candidate not found")
    if award_id <= 0:
        raise HTTPException(404, "Award not found")
    with transaction() as con:
        existing = con.execute(
            "SELECT id, status FROM candidates WHERE id=?",
            (candidate_id,),
        ).fetchone()
        if not existing:
            raise HTTPException(404, "Candidate not found")
        updated = update_book_award(
            con,
            award_id,
            candidate_id=candidate_id,
            award_name=payload.award_name,
            award_year=payload.award_year,
            honor_level=payload.honor_level,
            category=payload.category or "",
        )
        if updated is None:
            raise HTTPException(404, "Award not found")
        awards = list_book_awards(con, candidate_id=candidate_id)
        status = str(existing["status"] or "")
    return {
        "id": candidate_id,
        "award": updated,
        "awards": awards,
        "status": status,
        "job_id": None,
    }


@app.delete("/api/recommendations/{candidate_id}/awards/{award_id}")
def delete_candidate_award(candidate_id: int, award_id: int):
    """Delete a structured literary award from a candidate without rescoring."""
    if candidate_id <= 0:
        raise HTTPException(404, "Candidate not found")
    if award_id <= 0:
        raise HTTPException(404, "Award not found")
    with transaction() as con:
        existing = con.execute(
            "SELECT id, status FROM candidates WHERE id=?",
            (candidate_id,),
        ).fetchone()
        if not existing:
            raise HTTPException(404, "Candidate not found")
        deleted = delete_book_award(con, award_id, candidate_id=candidate_id)
        if not deleted:
            raise HTTPException(404, "Award not found")
        awards = list_book_awards(con, candidate_id=candidate_id)
        status = str(existing["status"] or "")
    return {
        "id": candidate_id,
        "deleted_id": award_id,
        "awards": awards,
        "status": status,
        "job_id": None,
    }


def _compact_shortlist_positions_in_connection(con) -> list[dict[str, int]]:
    ranked_rows = con.execute(
        "SELECT id, shortlist_position FROM candidates "
        "WHERE status IN ('saved','imported') AND shortlist_position IS NOT NULL "
        "ORDER BY shortlist_position ASC, score DESC, title COLLATE NOCASE ASC, id ASC"
    ).fetchall()
    positions: list[dict[str, int]] = []
    for expected_pos, item in enumerate(ranked_rows, start=1):
        row_id = int(item["id"])
        if item["shortlist_position"] != expected_pos:
            con.execute(
                "UPDATE candidates SET shortlist_position=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                (expected_pos, row_id),
            )
        positions.append({"id": row_id, "shortlist_position": expected_pos})
    return positions


def _set_shortlist_position_in_connection(
    con,
    candidate_id: int,
    target_position: int | None,
) -> tuple[int | None, list[dict[str, int]]]:
    shortlisted_rows = con.execute(
        "SELECT id, shortlist_position FROM candidates "
        "WHERE status IN ('saved','imported') "
        "ORDER BY CASE WHEN shortlist_position IS NULL THEN 1 ELSE 0 END, "
        "shortlist_position ASC, score DESC, title COLLATE NOCASE ASC, id ASC"
    ).fetchall()
    current_positions: dict[int, int | None] = {
        int(item["id"]): _normalize_shortlist_position(item["shortlist_position"])
        for item in shortlisted_rows
    }
    if target_position is None:
        if current_positions.get(candidate_id) is not None:
            con.execute(
                "UPDATE candidates SET shortlist_position=NULL, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                (candidate_id,),
            )
        positions = _compact_shortlist_positions_in_connection(con)
        return None, positions
    total_count = len(shortlisted_rows)
    if total_count == 0 or candidate_id not in current_positions:
        positions = _compact_shortlist_positions_in_connection(con)
        return None, positions
    clamped_target = max(1, min(target_position, total_count))
    ranked_ids = [
        int(item["id"])
        for item in shortlisted_rows
        if current_positions[int(item["id"])] is not None
        and int(item["id"]) != candidate_id
    ]
    unranked_ids = [
        int(item["id"])
        for item in shortlisted_rows
        if current_positions[int(item["id"])] is None
        and int(item["id"]) != candidate_id
    ]
    needed_before = clamped_target - 1
    if len(ranked_ids) < needed_before:
        promote_count = needed_before - len(ranked_ids)
        ranked_ids.extend(unranked_ids[:promote_count])
    ranked_ids.insert(needed_before, candidate_id)
    positions = []
    for pos, row_id in enumerate(ranked_ids, start=1):
        if current_positions.get(row_id) != pos:
            con.execute(
                "UPDATE candidates SET shortlist_position=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                (pos, row_id),
            )
        positions.append({"id": row_id, "shortlist_position": pos})
    return clamped_target, positions


@app.put("/api/recommendations/{candidate_id}/shortlist-position")
def update_candidate_shortlist_position(
    candidate_id: int, payload: CandidateShortlistPositionIn
):
    """Set or clear a shortlisted candidate's custom position atomically without rescoring."""
    if candidate_id <= 0:
        raise HTTPException(404, "Candidate not found")
    target_position = payload.shortlist_position
    with transaction() as con:
        existing = con.execute(
            "SELECT id, status, shortlist_position FROM candidates WHERE id=?",
            (candidate_id,),
        ).fetchone()
        if not existing:
            raise HTTPException(404, "Candidate not found")
        status = str(existing["status"] or "")
        if status not in {"saved", "imported"}:
            raise HTTPException(
                400,
                "Only shortlisted books can be reordered.",
            )
        final_position, positions = _set_shortlist_position_in_connection(
            con, candidate_id, target_position
        )
    return {
        "id": candidate_id,
        "shortlist_position": final_position,
        "status": status,
        "positions": positions,
        "job_id": None,
    }


@app.get("/api/tags")
def list_personal_tags():
    """Return every unique personal tag in the active profile with read, shortlist, total, and preset counts."""
    return {"tags": summarize_personal_tags()}


@app.post("/api/tags/rename")
def rename_personal_tag_endpoint(payload: TagRenameIn):
    """Atomically rename or merge a personal tag across reads, candidates, and saved filter presets."""
    try:
        return rename_personal_tag(payload.from_tag, payload.to_tag)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/tags/delete")
def delete_personal_tag_endpoint(payload: TagDeleteIn):
    """Atomically remove a personal tag from reads, candidates, and saved filter presets."""
    try:
        return delete_personal_tag(payload.tag)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/lists")
def list_custom_lists_endpoint():
    """Return all curated personal lists for the active profile."""
    with connect() as con:
        return {"lists": list_custom_lists_in_connection(con)}


@app.post("/api/lists", status_code=201)
def create_custom_list_endpoint(payload: CustomListCreateIn):
    """Create a new curated personal list for the active profile."""
    try:
        with transaction() as con:
            return create_custom_list_in_connection(
                con, payload.name, payload.description
            )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/lists/{list_id}")
def get_custom_list_endpoint(list_id: int):
    """Return a single curated personal list with its ordered items."""
    if list_id <= 0:
        raise HTTPException(404, "Custom list not found.")
    try:
        with connect() as con:
            return get_custom_list_detail_in_connection(con, list_id)
    except CustomListNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.put("/api/lists/{list_id}")
def update_custom_list_endpoint(list_id: int, payload: CustomListUpdateIn):
    """Rename or update the description of a curated personal list."""
    if list_id <= 0:
        raise HTTPException(404, "Custom list not found.")
    try:
        with transaction() as con:
            return update_custom_list_in_connection(
                con,
                list_id,
                name=payload.name,
                name_provided="name" in payload.model_fields_set,
                description=payload.description,
                description_provided="description" in payload.model_fields_set,
            )
    except CustomListNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.delete("/api/lists/{list_id}")
def delete_custom_list_endpoint(list_id: int):
    """Delete a curated personal list without affecting any books."""
    if list_id <= 0:
        raise HTTPException(404, "Custom list not found.")
    try:
        with transaction() as con:
            return delete_custom_list_in_connection(con, list_id)
    except CustomListNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.get("/api/relationships")
def list_book_relationships_endpoint(
    candidate_id: int | None = None,
    read_id: int | None = None,
):
    """Return typed book relationships for the active profile or a specific book."""
    try:
        with connect() as con:
            return {
                "relationships": list_book_relationships_in_connection(
                    con,
                    candidate_id=candidate_id,
                    read_id=read_id,
                )
            }
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/relationships/books")
def list_linkable_books_endpoint():
    """Return all books the active profile can link to."""
    with connect() as con:
        return {"books": list_linkable_books_in_connection(con)}


@app.post("/api/relationships", status_code=201)
def create_book_relationship_endpoint(payload: BookRelationshipCreateIn):
    """Create a typed directed relationship between two distinct books."""
    try:
        with transaction() as con:
            return create_book_relationship_in_connection(
                con,
                source_candidate_id=payload.source_candidate_id,
                source_read_id=payload.source_read_id,
                target_candidate_id=payload.target_candidate_id,
                target_read_id=payload.target_read_id,
                relationship_type=payload.relationship_type,
                note=payload.note,
            )
    except BookRelationshipNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.delete("/api/relationships/{relationship_id}")
def delete_book_relationship_endpoint(relationship_id: int):
    """Delete a typed book relationship edge without affecting either book."""
    if relationship_id <= 0:
        raise HTTPException(404, "Book relationship not found.")
    try:
        with transaction() as con:
            return delete_book_relationship_in_connection(con, relationship_id)
    except BookRelationshipNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/lists/{list_id}/items", status_code=201)
def add_custom_list_item_endpoint(list_id: int, payload: CustomListItemCreateIn):
    """Add a shortlisted candidate or finished read to a curated personal list."""
    if list_id <= 0:
        raise HTTPException(404, "Custom list not found.")
    try:
        with transaction() as con:
            return add_custom_list_item_in_connection(
                con,
                list_id,
                candidate_id=payload.candidate_id,
                read_id=payload.read_id,
                note=payload.note,
                position=payload.position,
            )
    except CustomListNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.put("/api/lists/{list_id}/items/{item_id}")
def update_custom_list_item_endpoint(
    list_id: int, item_id: int, payload: CustomListItemUpdateIn
):
    """Update a curated list item's personal note and/or position atomically."""
    if list_id <= 0 or item_id <= 0:
        raise HTTPException(404, "Custom list item not found.")
    try:
        with transaction() as con:
            return update_custom_list_item_in_connection(
                con,
                list_id,
                item_id,
                note=payload.note,
                note_provided="note" in payload.model_fields_set,
                position=payload.position,
                position_provided="position" in payload.model_fields_set,
            )
    except CustomListNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.put("/api/lists/{list_id}/items/{item_id}/position")
def reorder_custom_list_item_endpoint(
    list_id: int, item_id: int, payload: CustomListItemPositionIn
):
    """Atomically move a curated list item to a 1-based position and compact positions."""
    if list_id <= 0 or item_id <= 0:
        raise HTTPException(404, "Custom list item not found.")
    try:
        with transaction() as con:
            final_position, positions = reorder_custom_list_item_in_connection(
                con, list_id, item_id, payload.position
            )
    except CustomListNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {
        "id": item_id,
        "list_id": list_id,
        "position": final_position,
        "positions": positions,
    }


@app.delete("/api/lists/{list_id}/items/{item_id}")
def remove_custom_list_item_endpoint(list_id: int, item_id: int):
    """Remove a book from a curated personal list and compact remaining positions."""
    if list_id <= 0 or item_id <= 0:
        raise HTTPException(404, "Custom list item not found.")
    try:
        with transaction() as con:
            return remove_custom_list_item_in_connection(con, list_id, item_id)
    except CustomListNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc


def _find_preserved_pre_dnf_shortlist_event(
    con,
    candidate_id: int,
    dnf_event: Mapping[str, Any] | sqlite3.Row,
):
    """Return the active shortlist event immediately preceding an active DNF event, if any."""

    prior_lifecycle = con.execute(
        "SELECT e.id,e.event_key,e.run_id,e.event_type "
        "FROM recommendation_events e "
        "WHERE e.candidate_id=? "
        "AND e.event_type IN ('save','librarr_import','reject','maybe_later','restore') "
        f"AND {event_not_undo_compensation_sql('e', include_source=True)} "
        f"AND {event_not_undone_feedback_sql('e', 'f')} "
        "AND ("
        "datetime(e.occurred_at) < datetime(?) "
        "OR (datetime(e.occurred_at) = datetime(?) AND e.id < ?)"
        ") "
        "ORDER BY datetime(e.occurred_at) DESC, e.id DESC LIMIT 1",
        (
            int(candidate_id),
            dnf_event["occurred_at"],
            dnf_event["occurred_at"],
            int(dnf_event["id"]),
        ),
    ).fetchone()
    if prior_lifecycle is None or str(prior_lifecycle["event_type"]) not in {
        "save",
        "librarr_import",
    }:
        return None
    return prior_lifecycle


def _resolve_shortlist_outcome_restoration(
    con,
    candidate_id: int,
    shortlist_event: Mapping[str, Any] | sqlite3.Row,
) -> dict[str, Any] | None:
    event_type = str(shortlist_event["event_type"])
    label_kind = "explicit_feedback" if event_type == "save" else "librarr_import"
    shortlist_run_id = (
        str(shortlist_event["run_id"]).strip() or None
        if shortlist_event["run_id"]
        else None
    )
    if shortlist_run_id is not None:
        event_impression = _run_impression(con, shortlist_run_id, candidate_id)
        if event_impression is None or int(event_impression["is_discover"]) != 1:
            shortlist_run_id = None
    archived_shortlist = con.execute(
        "SELECT run_id,confidence "
        "FROM recommendation_evidence_outcomes "
        "WHERE event_key=? AND label_kind=? "
        "ORDER BY event_revision DESC, id DESC LIMIT 1",
        (str(shortlist_event["event_key"]), label_kind),
    ).fetchone()
    if (
        shortlist_run_id is None
        and archived_shortlist is not None
        and archived_shortlist["run_id"]
    ):
        archived_run_id = str(archived_shortlist["run_id"]).strip() or None
        if archived_run_id is not None:
            archived_impression = _run_impression(con, archived_run_id, candidate_id)
            if (
                archived_impression is not None
                and int(archived_impression["is_discover"]) == 1
            ):
                shortlist_run_id = archived_run_id
    if shortlist_run_id is None:
        return None
    if (
        archived_shortlist is not None
        and shortlist_run_id == str(archived_shortlist["run_id"])
    ):
        shortlist_confidence = float(archived_shortlist["confidence"])
    elif event_type == "librarr_import":
        shortlist_confidence = 0.7
    else:
        shortlist_confidence = 0.8
    return {
        "event_id": int(shortlist_event["id"]),
        "event_key": str(shortlist_event["event_key"]),
        "event_type": event_type,
        "run_id": shortlist_run_id,
        "label": 1.0,
        "label_kind": label_kind,
        "confidence": shortlist_confidence,
    }


def _undo_feedback_in_connection(
    con,
    candidate_id: int,
    decision_id: int,
    *,
    source: str = "ui_undo",
    _reconcile: bool = True,
    _unhidden_ids_out: set[int] | None = None,
):
    decision = con.execute(
        "SELECT id,action,previous_status,previous_shortlist_position,cleared_challenge_prompt_ids,undone_at FROM feedback "
        "WHERE id=? AND candidate_id=?",
        (decision_id, candidate_id),
    ).fetchone()
    if (
        not decision
        or not decision["previous_status"]
        or decision["previous_status"] == "read"
    ):
        raise HTTPException(404, "Undo is no longer available")
    if is_feedback_undone(decision):
        raise HTTPException(409, "This decision has already been undone")
    if decision["action"] not in {"save", "reject", "maybe_later", "dnf", "restore"}:
        raise HTTPException(404, "Undo is no longer available")
    latest = con.execute(
        f"SELECT id FROM feedback WHERE candidate_id=? "
        f"AND {feedback_active_sql('feedback')} "
        "ORDER BY id DESC LIMIT 1",
        (candidate_id,),
    ).fetchone()
    if not latest or int(latest["id"]) != decision_id:
        raise HTTPException(409, "Only the latest decision can be undone")
    current = con.execute(
        "SELECT c.status, c.shortlist_position, c.title, c.author, c.source_url, c.isbn13, c.isbn10, c.genres, "
        "COALESCE(q.quality_status, 'pending') AS quality_status, "
        "COALESCE(q.flags_json, '[]') AS flags_json "
        "FROM candidates c "
        "LEFT JOIN candidate_quality q ON q.candidate_id=c.id "
        "WHERE c.id=?",
        (candidate_id,),
    ).fetchone()
    if not current:
        raise HTTPException(404, "Recommendation not found")
    current_status = str(current["status"])
    current_shortlist_position = _normalize_shortlist_position(
        current["shortlist_position"]
    )
    previous_shortlist_position = _normalize_shortlist_position(
        decision["previous_shortlist_position"]
    )
    raw_previous_status = str(decision["previous_status"])
    expected_status = {
        "save": "saved",
        "reject": "rejected",
        "maybe_later": "maybe_later",
        "dnf": "dnf",
        "restore": "recommended",
    }[decision["action"]]
    expected_statuses = (
        {"recommended", "new"}
        if decision["action"] == "restore"
        else {expected_status}
    )
    is_hidden_duplicate_after_restore = (
        decision["action"] == "restore"
        and current_status == "hidden"
        and "duplicate_identity" in _parse_quality_flags(current["flags_json"])
    )
    if current_status not in expected_statuses and not is_hidden_duplicate_after_restore:
        raise HTTPException(409, "The recommendation changed after this decision")
    if raw_previous_status in {"new", "recommended", "hidden"} and is_intrinsically_rejected_candidate(
        current, check_local_defects=True
    ):
        previous_status = "rejected"
        local_reject = intrinsic_local_rejection_flags(current)
        if str(current["quality_status"]).strip().casefold() != "rejected" and local_reject:
            con.execute(
                "INSERT INTO candidate_quality("
                "candidate_id, quality_status, quality_score, flags_json, updated_at"
                ") VALUES(?, 'rejected', 0, ?, CURRENT_TIMESTAMP) "
                "ON CONFLICT(candidate_id) DO UPDATE SET "
                "quality_status='rejected', quality_score=0, "
                "flags_json=excluded.flags_json, updated_at=CURRENT_TIMESTAMP",
                (candidate_id, json.dumps(local_reject, separators=(",", ":"))),
            )
    else:
        previous_status = "new" if raw_previous_status == "hidden" else raw_previous_status
    if is_hidden_duplicate_after_restore and str(current["quality_status"]).strip().casefold() != "rejected":
        stripped_undo_flags = _strip_dynamic_flags(current["flags_json"])
        if stripped_undo_flags != str(current["flags_json"] or "[]"):
            con.execute(
                "UPDATE candidate_quality SET flags_json=?, updated_at=CURRENT_TIMESTAMP "
                "WHERE candidate_id=?",
                (stripped_undo_flags, candidate_id),
            )
    restored_dnf_reason: str | None = None
    restored_affects_taste: bool | None = None
    if previous_status == "dnf":
        prior_dnf_row = con.execute(
            f"SELECT dnf_reason, affects_taste FROM feedback f "
            f"WHERE f.candidate_id=? AND f.action='dnf' AND f.id != ? AND {feedback_active_sql('f')} "
            "ORDER BY f.id DESC LIMIT 1",
            (candidate_id, decision_id),
        ).fetchone()
        if prior_dnf_row is not None:
            restored_dnf_reason = normalize_dnf_reason(prior_dnf_row["dnf_reason"])
            restored_affects_taste = normalize_stored_affects_taste(
                prior_dnf_row["affects_taste"]
            )
    stored_restored_affects_taste = (
        int(restored_affects_taste) if restored_affects_taste is not None else None
    )
    leaving_shortlist = current_status in {"saved", "imported"} and previous_status not in {
        "saved",
        "imported",
    }
    returning_to_shortlist = current_status not in {
        "saved",
        "imported",
    } and previous_status in {"saved", "imported"}
    restored_shortlist_position: int | None = current_shortlist_position
    compacted_positions: list[dict[str, int]] | None = None
    shortlist_position_changed = False
    if leaving_shortlist:
        con.execute(
            "UPDATE candidates SET status=?,shortlist_position=NULL,dnf_reason=?,affects_taste=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (
                previous_status,
                restored_dnf_reason,
                stored_restored_affects_taste,
                candidate_id,
            ),
        )
        clear_unshortlisted_candidate_prompts(con, candidate_id)
        compacted_positions = _compact_shortlist_positions_in_connection(con)
        restored_shortlist_position = None
        shortlist_position_changed = current_shortlist_position is not None
    elif returning_to_shortlist:
        con.execute(
            "UPDATE candidates SET status=?,shortlist_position=NULL,dnf_reason=NULL,affects_taste=NULL,updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (previous_status, candidate_id),
        )
        cleared_prompt_ids = parse_cleared_challenge_prompt_ids(
            decision["cleared_challenge_prompt_ids"]
        )
        if cleared_prompt_ids:
            restore_unshortlisted_candidate_prompts(con, candidate_id, cleared_prompt_ids)
        if previous_shortlist_position is not None:
            (
                restored_shortlist_position,
                compacted_positions,
            ) = _set_shortlist_position_in_connection(
                con, candidate_id, previous_shortlist_position
            )
            shortlist_position_changed = True
        else:
            restored_shortlist_position = None
    else:
        con.execute(
            "UPDATE candidates SET status=?,dnf_reason=?,affects_taste=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (
                previous_status,
                restored_dnf_reason,
                stored_restored_affects_taste,
                candidate_id,
            ),
        )
    con.execute(
        "UPDATE feedback SET undone_at=CURRENT_TIMESTAMP WHERE id=?",
        (decision_id,),
    )
    compensation = (
        "librarr_import" if previous_status == "imported"
        else "save" if previous_status == "saved"
        else "reject" if previous_status == "rejected"
        else "maybe_later" if previous_status == "maybe_later"
        else "dnf" if previous_status == "dnf"
        else "restore"
    )
    undo_clear_label_kinds: tuple[str, ...] = (
        ("dnf",)
        if decision["action"] == "dnf"
        else (*SHORTLIST_OUTCOME_LABEL_KINDS, "dnf")
        if compensation == "dnf"
        else SHORTLIST_OUTCOME_LABEL_KINDS
    )
    _clear_explicit_feedback_outcomes(
        con,
        candidate_id,
        event_type=compensation,
        source=source,
        label_kinds=undo_clear_label_kinds,
    )
    undone_event = con.execute(
        "SELECT id,run_id FROM recommendation_events WHERE event_key=?",
        (f"feedback:{decision_id}",),
    ).fetchone()
    undone_run_id = (
        str(undone_event["run_id"])
        if undone_event and undone_event["run_id"]
        else None
    )
    if undone_run_id and _run_impression(con, undone_run_id, candidate_id) is None:
        undone_run_id = None

    undo_run_id: str | None = undone_run_id
    undo_label: float | None = None
    undo_label_kind: str | None = None
    undo_confidence: float | None = None
    undo_metadata: dict[str, Any] | None = None
    prior_dnf_affects_taste = (
        restored_affects_taste
        if restored_affects_taste is not None
        else default_dnf_affects_taste(restored_dnf_reason)
    )
    if compensation == "dnf":
        undo_metadata = {
            "dnf_reason": restored_dnf_reason,
            "affects_taste": bool(prior_dnf_affects_taste),
        }

    restored_pre_dnf_shortlist: dict[str, Any] | None = None
    if decision["action"] != "dnf" and compensation in {"save", "reject", "maybe_later", "dnf"}:
        prior_event = con.execute(
            "SELECT e.id,e.event_key,e.run_id,e.event_type,e.occurred_at "
            "FROM recommendation_events e "
            "WHERE e.candidate_id=? "
            "AND e.event_type IN ('save','reject','maybe_later','dnf','restore') "
            f"AND {event_not_undo_compensation_sql('e', include_source=True)} "
            f"AND {event_not_undone_feedback_sql('e', 'f')} "
            "ORDER BY datetime(e.occurred_at) DESC, e.id DESC LIMIT 1",
            (candidate_id,),
        ).fetchone()
        if prior_event is not None and str(prior_event["event_type"]) == compensation:
            if compensation == "dnf":
                pre_dnf_shortlist_event = _find_preserved_pre_dnf_shortlist_event(
                    con, candidate_id, prior_event
                )
                if pre_dnf_shortlist_event is not None:
                    restored_pre_dnf_shortlist = _resolve_shortlist_outcome_restoration(
                        con, candidate_id, pre_dnf_shortlist_event
                    )
            prior_run_id = (
                str(prior_event["run_id"]) if prior_event["run_id"] else None
            )
            if prior_run_id and _run_impression(con, prior_run_id, candidate_id) is None:
                prior_run_id = None
            if compensation in {"save", "reject"} or (
                compensation == "dnf" and prior_dnf_affects_taste
            ):
                expected_label_kind = "dnf" if compensation == "dnf" else "explicit_feedback"
                archived_prior = con.execute(
                    "SELECT run_id,confidence "
                    "FROM recommendation_evidence_outcomes "
                    "WHERE event_key=? AND label_kind=? "
                    "ORDER BY event_revision DESC, id DESC LIMIT 1",
                    (str(prior_event["event_key"]), expected_label_kind),
                ).fetchone()
                if (
                    prior_run_id is None
                    and archived_prior is not None
                    and archived_prior["run_id"]
                    and _run_impression(con, str(archived_prior["run_id"]), candidate_id)
                    is not None
                ):
                    prior_run_id = str(archived_prior["run_id"])
                undo_run_id = prior_run_id
                undo_label = 1.0 if compensation == "save" else 0.0
                undo_label_kind = expected_label_kind
                if (
                    archived_prior is not None
                    and prior_run_id == str(archived_prior["run_id"])
                ):
                    undo_confidence = float(archived_prior["confidence"])
                else:
                    undo_confidence = 0.8 if prior_run_id else 0.5
            else:
                undo_run_id = undone_run_id or prior_run_id
        elif prior_event is None and (
            compensation in {"save", "reject"}
            or (compensation == "dnf" and prior_dnf_affects_taste)
        ):
            legacy_prior = con.execute(
                f"SELECT id,action FROM feedback f "
                f"WHERE f.candidate_id=? AND {feedback_active_sql('f')} "
                "ORDER BY f.id DESC LIMIT 1",
                (candidate_id,),
            ).fetchone()
            if legacy_prior is not None and str(legacy_prior["action"]) == compensation:
                undo_run_id = None
                undo_label = 1.0 if compensation == "save" else 0.0
                undo_label_kind = "dnf" if compensation == "dnf" else "explicit_feedback"
                undo_confidence = 0.5
    elif decision["action"] != "dnf" and compensation == "librarr_import":
        prior_import = con.execute(
            "SELECT e.id,e.event_key,e.run_id FROM recommendation_events e "
            "WHERE e.candidate_id=? AND e.event_type='librarr_import' "
            f"AND {event_not_undo_compensation_sql('e', include_source=True)} "
            f"AND {event_not_undone_feedback_sql('e', 'f')} "
            "ORDER BY datetime(e.occurred_at) DESC, e.id DESC LIMIT 1",
            (candidate_id,),
        ).fetchone()
        if prior_import is not None:
            prior_import_run_id = (
                str(prior_import["run_id"]) if prior_import["run_id"] else None
            )
            if (
                prior_import_run_id
                and _run_impression(con, prior_import_run_id, candidate_id) is None
            ):
                prior_import_run_id = None
            archived_import = con.execute(
                "SELECT run_id,confidence "
                "FROM recommendation_evidence_outcomes "
                "WHERE event_key=? AND label_kind='librarr_import' "
                "ORDER BY event_revision DESC, id DESC LIMIT 1",
                (str(prior_import["event_key"]),),
            ).fetchone()
            if (
                prior_import_run_id is None
                and archived_import is not None
                and archived_import["run_id"]
                and _run_impression(con, str(archived_import["run_id"]), candidate_id)
                is not None
            ):
                prior_import_run_id = str(archived_import["run_id"])
            undo_run_id = prior_import_run_id
            undo_label = 1.0
            undo_label_kind = "librarr_import"
            if (
                archived_import is not None
                and prior_import_run_id == str(archived_import["run_id"])
            ):
                undo_confidence = float(archived_import["confidence"])
            else:
                undo_confidence = 0.7

    try:
        record_event_in_connection(
            con,
            event_key=f"undo-feedback:{decision_id}",
            candidate_id=candidate_id,
            event_type=compensation,
            run_id=undo_run_id,
            source=source,
            metadata=undo_metadata,
            label=undo_label,
            label_kind=undo_label_kind,
            confidence=undo_confidence,
        )
        if restored_pre_dnf_shortlist is not None:
            restore_event_outcome_in_connection(
                con,
                event_id=restored_pre_dnf_shortlist["event_id"],
                event_key=restored_pre_dnf_shortlist["event_key"],
                candidate_id=candidate_id,
                event_type=restored_pre_dnf_shortlist["event_type"],
                run_id=restored_pre_dnf_shortlist["run_id"],
                label=restored_pre_dnf_shortlist["label"],
                label_kind=restored_pre_dnf_shortlist["label_kind"],
                confidence=restored_pre_dnf_shortlist["confidence"],
            )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    final_status = previous_status
    if _reconcile:
        reconcile_hidden_candidates(
            con,
            candidate_ids=[candidate_id],
            unhidden_ids_out=_unhidden_ids_out,
        )
        refreshed = con.execute(
            "SELECT status, shortlist_position, dnf_reason, affects_taste FROM candidates WHERE id=?",
            (candidate_id,),
        ).fetchone()
        if refreshed is not None:
            final_status = str(refreshed["status"])
            restored_shortlist_position = _normalize_shortlist_position(
                refreshed["shortlist_position"]
            )
            if final_status == "dnf":
                restored_dnf_reason = normalize_dnf_reason(refreshed["dnf_reason"])
                restored_affects_taste = normalize_stored_affects_taste(
                    refreshed["affects_taste"]
                )
            else:
                restored_dnf_reason = None
                restored_affects_taste = None
    undo_result: dict[str, Any] = {"id": candidate_id, "status": final_status}
    if shortlist_position_changed:
        undo_result["shortlist_position"] = restored_shortlist_position
        undo_result["positions"] = compacted_positions or []
    if final_status == "dnf" or current_status == "dnf":
        undo_result["dnf_reason"] = restored_dnf_reason if final_status == "dnf" else None
        undo_result["affects_taste"] = (
            restored_affects_taste if final_status == "dnf" else None
        )
    return undo_result


def _apply_undo_feedback(
    candidate_id: int,
    payload: UndoFeedbackIn,
    *,
    source: str = "ui_undo",
) -> dict[str, Any]:
    needs_rescore = False
    with transaction() as con:
        unhidden_ids: set[int] = set()
        restored = _undo_feedback_in_connection(
            con,
            candidate_id,
            payload.decision_id,
            source=source,
            _unhidden_ids_out=unhidden_ids,
        )
        check_ids = _collect_rescore_check_ids(con, [candidate_id, *sorted(unhidden_ids)])
        if check_ids:
            needs_rescore = _candidates_need_rescore(con, check_ids)
    clear_llm_rerank_cache(current_profile_id() or "legacy")
    if needs_rescore:
        schedule_eager_rescore_if_needed()
    return restored


@app.post("/api/recommendations/{candidate_id}/undo")
def undo_feedback(candidate_id: int, payload: UndoFeedbackIn):
    return _apply_undo_feedback(candidate_id, payload, source="ui_undo")


@app.post("/api/recommendations/{candidate_id}/read")
def mark_recommendation_read(candidate_id: int, payload: MarkReadIn):
    normalized_read_at = (
        _normalize_read_at_input(payload.read_at, payload.timezone)
        if "read_at" in payload.model_fields_set
        else None
    )
    normalized_book_format = (
        _validate_book_format_input(payload.book_format)
        if "book_format" in payload.model_fields_set
        else None
    )
    with transaction() as con:
        quality_projection = _candidate_quality_identity_projection(
            con, exclude_quarantined=True
        )
        candidate = con.execute(
            f"SELECT c.id,c.status,c.title,c.author,c.source_url,c.isbn13,c.isbn10,c.tags,c.owned,c.book_format,c.narrator,c.translator,c.original_language,c.country,c.audio_minutes,c.content_warnings,"
            f"c.shelf_location,c.acquisition_source,c.acquired_at,c.purchase_price,c.recommended_by,"
            f"c.copy_condition,c.inventory_status,c.last_verified_at,c.moods,c.pace,{quality_projection} "
            "FROM candidates c LEFT JOIN candidate_quality q ON q.candidate_id=c.id "
            "WHERE c.id=?",
            (candidate_id,),
        ).fetchone()
        if not candidate:
            raise HTTPException(404, "Recommendation not found")
        candidate_dict = dict(candidate)
        prior_status = str(candidate_dict.get("status") or "")
        if prior_status not in {"saved", "imported"}:
            clear_unshortlisted_candidate_prompts(con, candidate_id)
        candidate_usable_isbns = _isbn_match_keys(candidate_dict)
        unverified_quality_isbn13, _ = (
            isbn_parts(
                candidate_dict.get("quality_isbn13"),
                candidate_dict.get("quality_isbn10"),
            )
            if not candidate_usable_isbns
            else ("", "")
        )
        prior_read_had_quality_isbn = bool(
            unverified_quality_isbn13
            and any(
                isbn_parts(r["isbn"])[0] == unverified_quality_isbn13
                for r in con.execute(
                    "SELECT isbn FROM reads WHERE source!='demo' AND COALESCE(isbn,'')!=''"
                ).fetchall()
            )
        )
        primary_transfer_summary: dict[str, int] = {}
        try:
            read, already_present = _mark_candidate_read_in_connection(
                con,
                candidate,
                rating=payload.rating,
                session_id=payload.session_id,
                run_id=payload.run_id,
                read_timezone=validated_iana_timezone(payload.timezone),
                historical=bool(payload.historical),
                read_at=normalized_read_at,
                rating_provided="rating" in payload.model_fields_set,
                read_at_provided="read_at" in payload.model_fields_set,
                review=payload.review,
                review_provided="review" in payload.model_fields_set,
                review_dimensions=payload.review_dimensions,
                review_dimensions_provided="review_dimensions"
                in payload.model_fields_set,
                owned=payload.owned,
                owned_provided="owned" in payload.model_fields_set,
                book_format=normalized_book_format,
                book_format_provided="book_format" in payload.model_fields_set,
                narrator=payload.narrator,
                narrator_provided="narrator" in payload.model_fields_set,
                translator=payload.translator,
                translator_provided="translator" in payload.model_fields_set,
                original_language=payload.original_language,
                original_language_provided="original_language"
                in payload.model_fields_set,
                country=payload.country,
                country_provided="country" in payload.model_fields_set,
                audio_minutes=payload.audio_minutes,
                audio_minutes_provided="audio_minutes" in payload.model_fields_set,
                strip_unverified_read_isbn=(
                    unverified_quality_isbn13
                    if unverified_quality_isbn13 and not prior_read_had_quality_isbn
                    else ""
                ),
                transfer_summary_out=primary_transfer_summary,
            )
        except (CustomListNoteMergeConflictError, BookLoanTransferConflictError) as exc:
            raise HTTPException(409, str(exc)) from exc
        promoted_prompt_count = primary_transfer_summary.get("reading_challenge_prompts", 0)
        con.execute(
            "UPDATE candidates SET status='read',shortlist_position=NULL,dnf_reason=NULL,affects_taste=NULL,updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (candidate_id,),
        )
        projected_read = read_identity_rows_with_current_verified_work_ids(
            [dict(read)], load_verified_read_metadata_rows_in_connection(con)
        )[0]
        shortlist_read = (
            {**projected_read, "isbn": ""}
            if unverified_quality_isbn13
            and not prior_read_had_quality_isbn
            and isbn_parts(projected_read.get("isbn"))[0] == unverified_quality_isbn13
            else projected_read
        )
        read_id = int(read["id"])
        transitioned_shortlist_ids = [
            cid
            for cid in transition_matching_shortlist_candidates_to_read(
                con,
                [
                    {
                        **_projected_verified_identity_row(candidate_dict),
                        "read_id": read_id,
                    },
                    {**shortlist_read, "read_id": read_id},
                ],
                transfer_links=False,
            )
            if cid != candidate_id
        ]
        if transitioned_shortlist_ids:
            for sibling_id in transitioned_shortlist_ids:
                try:
                    sibling_summary = transfer_book_links_in_connection(
                        con,
                        source_kind="candidate",
                        source_id=sibling_id,
                        target_kind="read",
                        target_id=read_id,
                    )
                except (CustomListNoteMergeConflictError, BookLoanTransferConflictError) as exc:
                    raise HTTPException(409, str(exc)) from exc
                promoted_prompt_count += sibling_summary.get("reading_challenge_prompts", 0)
            refreshed_meta_row = con.execute(
                "SELECT tags, owned, book_format, narrator, translator, original_language, country, audio_minutes, content_warnings, "
                "shelf_location, acquisition_source, acquired_at, purchase_price, recommended_by, "
                "copy_condition, inventory_status, last_verified_at, moods, pace "
                "FROM reads WHERE id=?",
                (read_id,),
            ).fetchone()
            if refreshed_meta_row is not None:
                read = {
                    **dict(read),
                    "tags": refreshed_meta_row["tags"],
                    "owned": refreshed_meta_row["owned"],
                    "book_format": refreshed_meta_row["book_format"],
                    "narrator": refreshed_meta_row["narrator"],
                    "translator": refreshed_meta_row["translator"],
                    "original_language": refreshed_meta_row["original_language"],
                    "country": refreshed_meta_row["country"],
                    "audio_minutes": refreshed_meta_row["audio_minutes"],
                    "content_warnings": refreshed_meta_row["content_warnings"],
                    "shelf_location": refreshed_meta_row["shelf_location"],
                    "acquisition_source": refreshed_meta_row["acquisition_source"],
                    "acquired_at": refreshed_meta_row["acquired_at"],
                    "purchase_price": refreshed_meta_row["purchase_price"],
                    "recommended_by": refreshed_meta_row["recommended_by"],
                    "copy_condition": refreshed_meta_row["copy_condition"],
                    "inventory_status": refreshed_meta_row["inventory_status"],
                    "last_verified_at": refreshed_meta_row["last_verified_at"],
                    "moods": refreshed_meta_row["moods"],
                    "pace": refreshed_meta_row["pace"],
                }
        _compact_shortlist_positions_in_connection(con)
        reconcile_hidden_candidates(
            con,
            candidate_ids=[candidate_id, *transitioned_shortlist_ids],
            read_identities=[shortlist_read],
        )

    job_id = enqueue_followup_job("score")
    clear_llm_rerank_cache(current_profile_id() or "legacy")
    read_work_identities_job_id = (
        enqueue_followup_job("read_work_identities") if read["isbn"] else None
    )
    read_metadata_job_id = (
        enqueue_followup_job("read_metadata") if read["isbn"] else None
    )
    raw_rating = read["rating"]
    normalized_rating = (
        int(raw_rating)
        if raw_rating is not None and float(raw_rating).is_integer()
        else raw_rating
    )
    return {
        "id": candidate_id,
        "read_id": int(read["id"]),
        "title": read["title"],
        "author": read["author"],
        "additional_authors": str(read["additional_authors"] or ""),
        "isbn": str(read["isbn"] or "").strip() or None,
        "status": "read",
        "rating": normalized_rating,
        "read_at": read["read_at"],
        "source": read["source"],
        "created_at": read["created_at"],
        "review": str(read["review"] or ""),
        "review_dimensions": parse_stored_review_dimensions(
            read["review_dimensions"]
        ),
        "tags": normalize_personal_tags(_parse_json_list(read["tags"])),
        "owned": bool(read["owned"]),
        "book_format": normalize_book_format(read["book_format"]),
        "moods": parse_stored_moods(read["moods"]),
        "pace": normalize_pace(read["pace"]),
        "narrator": normalize_contributor_credit(read["narrator"]),
        "translator": normalize_contributor_credit(read["translator"]),
        "original_language": normalize_original_language(read["original_language"]),
        "country": normalize_country(read["country"]),
        "audio_minutes": normalize_audio_minutes(read["audio_minutes"]),
        "shelf_location": normalize_shelf_location(read["shelf_location"]),
        "acquisition_source": normalize_acquisition_source(read["acquisition_source"]),
        "acquired_at": normalize_acquired_at(read["acquired_at"]),
        "purchase_price": normalize_purchase_price(read["purchase_price"]),
        "recommended_by": normalize_recommended_by(read["recommended_by"]),
        "copy_condition": normalize_copy_condition(read["copy_condition"]),
        "inventory_status": normalize_inventory_status(read["inventory_status"]),
        "last_verified_at": normalize_last_verified_at(read["last_verified_at"]),
        "content_warnings": _normalize_content_warnings_note(read["content_warnings"]),
        "job_id": job_id,
        "read_work_identities_job_id": read_work_identities_job_id,
        "read_metadata_job_id": read_metadata_job_id,
        "already_present": already_present,
        "transitioned_shortlist_ids": transitioned_shortlist_ids,
        "promoted_prompt_count": promoted_prompt_count,
    }


def _apply_bulk_feedback(
    payload: BulkFeedbackIn,
    *,
    source: str = "ui",
) -> dict[str, Any]:
    status = {"save": "saved", "reject": "rejected", "restore": "recommended"}[payload.action]
    ids = list(dict.fromkeys(payload.ids))
    decisions = []
    per_item_run_ids = dict(payload.run_ids or {})
    with transaction() as con:
        if payload.run_id is not None:
            try:
                _validate_identifier(payload.run_id, "recommendation run")
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc
        for candidate_run in per_item_run_ids.values():
            try:
                _validate_identifier(candidate_run, "recommendation run")
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc
        placeholders = ",".join("?" for _ in ids)
        rows_found = con.execute(
            "SELECT c.id, c.title, c.author, c.source_url, c.genres, c.source_id, c.status, c.score, "
            "c.shortlist_position, "
            "COALESCE(s.enabled, 0) AS source_enabled, s.name AS source_name, "
            "COALESCE(q.quality_status, 'pending') AS quality_status, "
            "COALESCE(q.flags_json, '[]') AS flags_json "
            "FROM candidates c "
            "LEFT JOIN sources s ON s.id=c.source_id "
            "LEFT JOIN candidate_quality q ON q.candidate_id=c.id "
            f"WHERE c.id IN ({placeholders})",
            ids,
        ).fetchall()
        rows_found_by_id = {
            int(item["id"]): item
            for item in rows_found
        }
        candidate_rows = {
            candidate_id: str(item["status"])
            for candidate_id, item in rows_found_by_id.items()
        }
        found = [candidate_id for candidate_id in ids if candidate_id in candidate_rows]
        target_statuses: dict[int, str] = {}
        if payload.action == "restore":
            for candidate_id in found:
                target_statuses[candidate_id] = _resolve_restore_target_status(
                    rows_found_by_id[candidate_id],
                    previous_status=candidate_rows[candidate_id],
                    con=con,
                )
        requested_runs: dict[int, str] = {}
        for candidate_id in found:
            req_run = per_item_run_ids.get(candidate_id) or payload.run_id
            if req_run is not None:
                requested_runs[candidate_id] = req_run
        valid_impressions: set[tuple[str, int]] = set()
        if requested_runs and found:
            unique_runs = list(dict.fromkeys(requested_runs.values()))
            run_marks = ",".join("?" for _ in unique_runs)
            cand_marks = ",".join("?" for _ in found)
            valid_impressions = {
                (str(item["run_id"]), int(item["candidate_id"]))
                for item in con.execute(
                    f"SELECT run_id, candidate_id FROM recommendation_impressions "
                    f"WHERE run_id IN ({run_marks}) AND candidate_id IN ({cand_marks})",
                    (*unique_runs, *found),
                ).fetchall()
            }
        applied_statuses: set[str] = set()
        restored_recommended_ids: list[int] = []
        any_left_shortlist = False
        any_ranked_left_shortlist = False
        for candidate_id in found:
            previous_status = candidate_rows[candidate_id]
            previous_shortlist_position = _normalize_shortlist_position(
                rows_found_by_id[candidate_id]["shortlist_position"]
            )
            target_status = (
                target_statuses[candidate_id]
                if payload.action == "restore"
                else status
            )
            applied_statuses.add(target_status)
            if target_status == "recommended":
                restored_recommended_ids.append(candidate_id)
            leaving_shortlist = previous_status in {
                "saved",
                "imported",
            } and target_status not in {"saved", "imported"}
            if leaving_shortlist:
                any_left_shortlist = True
                if previous_shortlist_position is not None:
                    any_ranked_left_shortlist = True
                con.execute(
                    "UPDATE candidates SET status=?,shortlist_position=NULL,dnf_reason=NULL,affects_taste=NULL,updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (target_status, candidate_id),
                )
                cleared_prompt_ids = clear_unshortlisted_candidate_prompts_returning_ids(
                    con, candidate_id
                )
                recorded_cleared_prompt_ids = serialize_cleared_challenge_prompt_ids(
                    cleared_prompt_ids
                )
                recorded_previous_shortlist_position = previous_shortlist_position
            else:
                con.execute(
                    "UPDATE candidates SET status=?,dnf_reason=NULL,affects_taste=NULL,updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (target_status, candidate_id),
                )
                recorded_previous_shortlist_position = None
                recorded_cleared_prompt_ids = None
            feedback_id = con.execute(
                "INSERT INTO feedback(candidate_id,action,previous_status,previous_shortlist_position,cleared_challenge_prompt_ids) VALUES(?,?,?,?,?)",
                (
                    candidate_id,
                    payload.action,
                    previous_status,
                    recorded_previous_shortlist_position,
                    recorded_cleared_prompt_ids,
                ),
            ).lastrowid
            if payload.action == "restore":
                _clear_explicit_feedback_outcomes(
                    con,
                    candidate_id,
                    event_type=payload.action,
                    source=source,
                    label_kinds=FEEDBACK_DECISION_OUTCOME_LABEL_KINDS,
                    delete_live=True,
                )
            elif payload.action == "reject":
                _clear_explicit_feedback_outcomes(
                    con,
                    candidate_id,
                    event_type=payload.action,
                    source=source,
                    label_kinds=SHORTLIST_OUTCOME_LABEL_KINDS,
                    delete_live=False,
                )
                _clear_explicit_feedback_outcomes(
                    con,
                    candidate_id,
                    event_type=payload.action,
                    source=source,
                    label_kinds=("dnf",),
                    delete_live=True,
                )
            elif payload.action == "save":
                _clear_explicit_feedback_outcomes(
                    con,
                    candidate_id,
                    event_type="save",
                    source=source,
                    delete_live=False,
                )
                _clear_explicit_feedback_outcomes(
                    con,
                    candidate_id,
                    event_type="save",
                    source=source,
                    label_kinds=("dnf",),
                    delete_live=True,
                )
            req_run = requested_runs.get(candidate_id)
            candidate_run_id = (
                req_run if req_run and (req_run, candidate_id) in valid_impressions else None
            )
            label = 1.0 if payload.action == "save" else 0.0 if payload.action == "reject" else None
            try:
                record_event_in_connection(
                    con,
                    event_key=f"feedback:{feedback_id}",
                    candidate_id=candidate_id,
                    event_type=payload.action,
                    run_id=candidate_run_id,
                    source=source,
                    label=label,
                    label_kind="explicit_feedback" if label is not None else None,
                    confidence=0.8 if candidate_run_id and label is not None else 0.5,
                )
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc
            if (
                payload.action in {"save", "reject", "restore"}
                and previous_status
                and previous_status != "read"
            ):
                decisions.append({"id": candidate_id, "decision_id": int(feedback_id)})
        compacted_positions = (
            _compact_shortlist_positions_in_connection(con)
            if any_left_shortlist
            else None
        )
        reconcile_ids = [
            candidate_id
            for candidate_id in found
            if payload.action in {"save", "restore"}
            or candidate_rows[candidate_id] in {"saved", "imported"}
            or not is_eligible_decision_row(rows_found_by_id[candidate_id])
        ]
        unhidden_ids: set[int] = set()
        if reconcile_ids:
            reconcile_hidden_candidates(
                con,
                candidate_ids=reconcile_ids,
                unhidden_ids_out=unhidden_ids,
            )
        check_ids = _collect_rescore_check_ids(con, [*found, *sorted(unhidden_ids)])
        needs_rescore = bool(check_ids) and _candidates_need_rescore(con, check_ids)
    clear_llm_rerank_cache(current_profile_id() or "legacy")
    if needs_rescore:
        schedule_eager_rescore_if_needed()
    effective_status = (
        "new"
        if payload.action == "restore" and applied_statuses == {"new"}
        else status
    )
    bulk_result: dict[str, Any] = {
        "updated": len(found),
        "skipped": len(ids) - len(found),
        "status": effective_status,
        "ids": sorted(found),
        "decisions": decisions,
    }
    if any_ranked_left_shortlist:
        bulk_result["positions"] = compacted_positions or []
    return bulk_result


@app.post("/api/recommendations/bulk-feedback")
def bulk_feedback(payload: BulkFeedbackIn):
    return _apply_bulk_feedback(payload, source="ui")


@app.post("/api/recommendations/bulk-edit")
def bulk_edit_recommendations(payload: BulkRecommendationsEditIn):
    """Atomically edit personal tags and/or remove up to 100 shortlisted candidates."""
    restore_map: dict[int, BulkRecommendationRestoreItemIn] = {}
    if payload.restore_items is not None:
        for item in payload.restore_items:
            restore_map[item.id] = item
        ids = list(restore_map.keys())
    else:
        ids = list(dict.fromkeys(payload.ids))

    items_out: list[dict[str, Any]] = []
    decisions: list[dict[str, int]] = []
    positions: list[dict[str, int]] = []
    updated_count = 0
    capped_count = 0
    removed_ids: list[int] = []
    needs_rescore = False

    with transaction() as con:
        placeholders = ",".join("?" for _ in ids)
        rows_found = con.execute(
            "SELECT c.id, c.title, c.author, c.source_url, c.genres, c.source_id, c.status, c.score, c.tags, "
            "c.original_language, c.country, c.shortlist_position, "
            "COALESCE(s.enabled, 0) AS source_enabled, s.name AS source_name, "
            "COALESCE(q.quality_status, 'pending') AS quality_status, "
            "COALESCE(q.flags_json, '[]') AS flags_json "
            "FROM candidates c "
            "LEFT JOIN sources s ON s.id=c.source_id "
            "LEFT JOIN candidate_quality q ON q.candidate_id=c.id "
            f"WHERE c.id IN ({placeholders})",
            ids,
        ).fetchall()
        rows_by_id = {int(item["id"]): item for item in rows_found}
        original_shortlist_positions: dict[int, int | None] = {
            int(item["id"]): _normalize_shortlist_position(item["shortlist_position"])
            for item in rows_found
        }
        found_ids = [candidate_id for candidate_id in ids if candidate_id in rows_by_id]
        bulk_original_language_set = "original_language" in payload.model_fields_set
        bulk_country_set = "country" in payload.model_fields_set

        for candidate_id in found_ids:
            item = rows_by_id[candidate_id]
            previous_tags = parse_stored_personal_tags(item["tags"])
            previous_status = str(item["status"] or "")
            previous_shortlist_position = original_shortlist_positions[candidate_id]
            previous_original_language = normalize_original_language(
                item["original_language"]
            )
            previous_country = normalize_country(item["country"])
            capped_tags: list[str] = []

            if restore_map:
                restore_item = restore_map[candidate_id]
                next_tags = normalize_personal_tags(restore_item.tags)
                next_original_language = (
                    restore_item.original_language
                    if "original_language" in restore_item.model_fields_set
                    else previous_original_language
                )
                next_country = (
                    restore_item.country
                    if "country" in restore_item.model_fields_set
                    else previous_country
                )
                remove_this = False
            else:
                next_tags, capped_tags = _apply_bulk_personal_tag_delta(
                    previous_tags,
                    add_tags=payload.add_tags,
                    remove_tags=payload.remove_tags,
                )
                next_original_language = (
                    payload.original_language
                    if bulk_original_language_set
                    else previous_original_language
                )
                next_country = (
                    payload.country
                    if bulk_country_set
                    else previous_country
                )
                remove_this = bool(
                    payload.remove_from_shortlist and previous_status in {"saved", "imported"}
                )

            tags_changed = next_tags != previous_tags
            original_language_changed = (
                next_original_language != previous_original_language
            )
            country_changed = next_country != previous_country
            metadata_changed = (
                tags_changed or original_language_changed or country_changed
            )
            target_status = previous_status
            decision_id: int | None = None

            if remove_this:
                target_status = _resolve_restore_target_status(
                    item,
                    previous_status=previous_status,
                    con=con,
                )
                con.execute(
                    "UPDATE candidates SET status=?, shortlist_position=NULL, tags=?, original_language=?, country=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (
                        target_status,
                        json.dumps(next_tags, ensure_ascii=False),
                        next_original_language,
                        next_country,
                        candidate_id,
                    ),
                )
                cleared_prompt_ids = clear_unshortlisted_candidate_prompts_returning_ids(
                    con, candidate_id
                )
                recorded_cleared_prompt_ids = serialize_cleared_challenge_prompt_ids(
                    cleared_prompt_ids
                )
                raw_feedback_id = con.execute(
                    "INSERT INTO feedback(candidate_id,action,previous_status,previous_shortlist_position,cleared_challenge_prompt_ids) VALUES(?,?,?,?,?)",
                    (
                        candidate_id,
                        "restore",
                        previous_status,
                        previous_shortlist_position,
                        recorded_cleared_prompt_ids,
                    ),
                ).lastrowid
                if raw_feedback_id is not None:
                    decision_id = int(raw_feedback_id)
                _clear_explicit_feedback_outcomes(
                    con,
                    candidate_id,
                    event_type="restore",
                    source="ui",
                    label_kinds=FEEDBACK_DECISION_OUTCOME_LABEL_KINDS,
                    delete_live=True,
                )
                if decision_id is not None:
                    try:
                        record_event_in_connection(
                            con,
                            event_key=f"feedback:{decision_id}",
                            candidate_id=candidate_id,
                            event_type="restore",
                            run_id=None,
                            source="ui",
                            label=None,
                            label_kind=None,
                            confidence=0.5,
                        )
                    except ValueError as exc:
                        raise HTTPException(400, str(exc)) from exc
                    decisions.append({"id": candidate_id, "decision_id": decision_id})
                removed_ids.append(candidate_id)
                updated_count += 1
            elif metadata_changed:
                con.execute(
                    "UPDATE candidates SET tags=?, original_language=?, country=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (
                        json.dumps(next_tags, ensure_ascii=False),
                        next_original_language,
                        next_country,
                        candidate_id,
                    ),
                )
                updated_count += 1

            if capped_tags:
                capped_count += 1

            items_out.append(
                {
                    "id": candidate_id,
                    "tags": next_tags,
                    "previous_tags": previous_tags,
                    "original_language": next_original_language,
                    "previous_original_language": previous_original_language,
                    "country": next_country,
                    "previous_country": previous_country,
                    "status": target_status,
                    "previous_status": previous_status,
                    "shortlist_position": None if remove_this else previous_shortlist_position,
                    "previous_shortlist_position": previous_shortlist_position,
                    "decision_id": decision_id,
                    "changed": metadata_changed or remove_this,
                    "capped_tags": capped_tags,
                }
            )

        if removed_ids:
            positions = _compact_shortlist_positions_in_connection(con)
            unhidden_ids: set[int] = set()
            reconcile_hidden_candidates(
                con,
                candidate_ids=removed_ids,
                unhidden_ids_out=unhidden_ids,
            )
            check_ids = _collect_rescore_check_ids(con, [*removed_ids, *sorted(unhidden_ids)])
            needs_rescore = bool(check_ids) and _candidates_need_rescore(con, check_ids)

    if removed_ids:
        clear_llm_rerank_cache(current_profile_id() or "legacy")
        if needs_rescore:
            schedule_eager_rescore_if_needed()

    return {
        "updated": updated_count,
        "skipped": len(ids) - len(found_ids),
        "capped_count": capped_count,
        "items": items_out,
        "decisions": decisions,
        "positions": positions,
        "job_id": None,
    }


def _apply_bulk_undo_feedback(
    payload: BulkUndoFeedbackIn,
    *,
    source: str = "ui_undo",
) -> dict[str, Any]:
    deduped = list(dict.fromkeys((item.id, item.decision_id) for item in payload.decisions))
    by_candidate: dict[int, list[int]] = {}
    for candidate_id, decision_id in deduped:
        by_candidate.setdefault(candidate_id, []).append(decision_id)
    for candidate_decisions in by_candidate.values():
        candidate_decisions.sort(reverse=True)
    ordered_candidates: list[int] = []
    seen_candidates: set[int] = set()
    for candidate_id, _decision_id in deduped:
        if candidate_id in seen_candidates:
            continue
        seen_candidates.add(candidate_id)
        ordered_candidates.append(candidate_id)
    restored: list[dict[str, Any]] = []
    any_shortlist_position_changed = False
    final_positions: list[dict[str, int]] | None = None
    needs_rescore = False
    with transaction() as con:
        candidate_sort_meta: dict[int, tuple[int, int, int]] = {}
        first_decision_ids = [by_candidate[cid][0] for cid in ordered_candidates]
        if first_decision_ids:
            decision_placeholders = ",".join("?" for _ in first_decision_ids)
            feedback_meta = {
                int(row["id"]): (
                    str(row["previous_status"] or ""),
                    _normalize_shortlist_position(row["previous_shortlist_position"]),
                )
                for row in con.execute(
                    f"SELECT id, previous_status, previous_shortlist_position "
                    f"FROM feedback WHERE id IN ({decision_placeholders})",
                    first_decision_ids,
                ).fetchall()
            }
            for idx, cid in enumerate(ordered_candidates):
                prev_status, prev_pos = feedback_meta.get(by_candidate[cid][0], ("", None))
                if prev_status in {"saved", "imported"}:
                    if prev_pos is not None:
                        candidate_sort_meta[cid] = (1, prev_pos, idx)
                    else:
                        candidate_sort_meta[cid] = (2, 0, idx)
                else:
                    candidate_sort_meta[cid] = (0, 0, idx)
            ordered_candidates.sort(key=lambda cid: candidate_sort_meta[cid])
        ordered_items: list[tuple[int, int]] = []
        for candidate_id in ordered_candidates:
            for sorted_decision_id in by_candidate[candidate_id]:
                ordered_items.append((candidate_id, sorted_decision_id))
        for candidate_id, decision_id in ordered_items:
            item_result = _undo_feedback_in_connection(
                con, candidate_id, decision_id, source=source, _reconcile=False
            )
            if "positions" in item_result:
                any_shortlist_position_changed = True
                item_result.pop("positions", None)
            restored.append(item_result)
        unhidden_ids: set[int] = set()
        if restored:
            restored_ids = [int(item["id"]) for item in restored]
            reconcile_hidden_candidates(
                con,
                candidate_ids=restored_ids,
                unhidden_ids_out=unhidden_ids,
            )
            if any_shortlist_position_changed:
                final_positions = _compact_shortlist_positions_in_connection(con)
            placeholders = ",".join("?" for _ in restored)
            current_rows = {
                int(item["id"]): (
                    str(item["status"]),
                    _normalize_shortlist_position(item["shortlist_position"]),
                )
                for item in con.execute(
                    f"SELECT id, status, shortlist_position FROM candidates WHERE id IN ({placeholders})",
                    [int(item["id"]) for item in restored],
                ).fetchall()
            }
            for item in restored:
                cid = int(item["id"])
                if cid in current_rows:
                    item["status"] = current_rows[cid][0]
                    if any_shortlist_position_changed:
                        item["shortlist_position"] = current_rows[cid][1]
        check_ids = _collect_rescore_check_ids(
            con,
            [*(int(item["id"]) for item in restored), *sorted(unhidden_ids)],
        )
        if check_ids:
            needs_rescore = _candidates_need_rescore(con, check_ids)
    clear_llm_rerank_cache(current_profile_id() or "legacy")
    if needs_rescore:
        schedule_eager_rescore_if_needed()
    bulk_undo_result: dict[str, Any] = {"undone": len(restored), "items": restored}
    if any_shortlist_position_changed:
        bulk_undo_result["positions"] = final_positions or []
    return bulk_undo_result


@app.post("/api/recommendations/bulk-undo")
def bulk_undo_feedback(payload: BulkUndoFeedbackIn):
    return _apply_bulk_undo_feedback(payload, source="ui_undo")


def telemetry_events(payload: TelemetryBatchIn):
    try:
        return record_events(
            {
                "event_key": event.event_key,
                "candidate_id": event.candidate_id,
                "event_type": event.event_type,
                "run_id": event.run_id,
                "value": event.value,
                "source": event.source,
                "metadata": event.metadata,
            }
            for event in payload.events
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/telemetry/events")
def post_telemetry_events(payload: TelemetryBatchIn):
    return telemetry_events(payload)

LIBRARR_WISHLIST_PENDING_TTL_SECONDS = 60


def _librarr_pending_window_modifier() -> str:
    return f"-{max(1, int(LIBRARR_WISHLIST_PENDING_TTL_SECONDS))} seconds"


def _recover_orphaned_librarr_imports() -> int:
    expired_pending = "status=? AND datetime(updated_at) <= datetime('now', ?)"
    pending_args = ("pending", _librarr_pending_window_modifier())
    with connect() as con:
        if not con.execute(
            f"SELECT 1 FROM librarr_imports WHERE {expired_pending} LIMIT 1",
            pending_args,
        ).fetchone():
            return 0
    with transaction() as con:
        cursor = con.execute(
            "UPDATE librarr_imports "
            "SET status=?, error=?, updated_at=CURRENT_TIMESTAMP "
            f"WHERE {expired_pending}",
            ("failed", "Librarr wishlist import expired before engine startup", *pending_args),
        )
        return int(cursor.rowcount or 0)


class LibrarrImportIn(BaseModel):
    run_id: str | None = Field(default=None, min_length=8, max_length=128)
    media_type: str | None = None

    @field_validator("run_id", mode="before")
    @classmethod
    def normalize_run_id(cls, value: Any) -> Any:
        return _normalize_optional_run_id(value)


def _librarr_book_key(
    candidate: Mapping[str, Any] | None,
    fallback_result: Mapping[str, Any] | None = None,
) -> str:
    if candidate is not None:
        identity = book_identity(
            candidate.get("title"), candidate.get("author")
        ).strip("\x1f ")
        if identity:
            return identity
        normalized = str(candidate.get("normalized_key") or "").strip()
        if normalized:
            return normalized
        if candidate.get("id") is not None:
            return f"candidate:{int(candidate['id'])}"
    if fallback_result is not None:
        identity = book_identity(
            fallback_result.get("title"), fallback_result.get("author")
        ).strip("\x1f ")
        if identity:
            return identity
    return ""


def _record_librarr_import_in_connection(
    con,
    candidate_id: int,
    *,
    run_id: str | None = None,
    duplicate_handoff: bool = False,
):
    cid = int(candidate_id)
    resolved_run_id = run_id.strip() if isinstance(run_id, str) else run_id
    if not resolved_run_id:
        resolved_run_id = active_save_run_id_in_connection(con, cid)
    if duplicate_handoff:
        existing_import = con.execute(
            "SELECT e.id,e.run_id FROM recommendation_events e "
            "WHERE e.candidate_id=? AND e.event_type='librarr_import' "
            "AND e.event_key NOT GLOB 'undo-feedback:*' "
            "AND EXISTS ("
            "SELECT 1 FROM recommendation_outcomes o "
            "WHERE o.event_id=e.id AND o.label_kind='librarr_import'"
            ") "
            "ORDER BY datetime(e.occurred_at) DESC, e.id DESC LIMIT 1",
            (cid,),
        ).fetchone()
        if existing_import is not None and (
            existing_import["run_id"] is not None or resolved_run_id is None
        ):
            return {"id": int(existing_import["id"]), "duplicate": True, "outcome": "unchanged"}
    for undo_import in con.execute(
        "SELECT event_key FROM recommendation_events "
        "WHERE candidate_id=? AND event_type='librarr_import' "
        "AND event_key GLOB 'undo-feedback:*'",
        (cid,),
    ).fetchall():
        _clear_explicit_feedback_outcomes(
            con,
            cid,
            event_type="librarr_import",
            source="librarr",
            event_key=str(undo_import["event_key"]),
            label_kinds=("librarr_import",),
        )
    has_impression_import_outcome = False
    impression = _find_latest_impression(con, cid, resolved_run_id)
    if impression is not None:
        has_impression_import_outcome = (
            con.execute(
                "SELECT 1 FROM recommendation_outcomes "
                "WHERE impression_id=? AND label_kind='librarr_import' LIMIT 1",
                (int(impression["id"]),),
            ).fetchone()
            is not None
        )
    for negative_feedback in con.execute(
        "SELECT DISTINCT e.event_key FROM recommendation_events e "
        "JOIN recommendation_outcomes o ON o.event_id=e.id "
        "WHERE e.candidate_id=? AND o.label_kind='explicit_feedback' AND o.label < 0.5",
        (cid,),
    ).fetchall():
        _clear_explicit_feedback_outcomes(
            con,
            cid,
            event_type="librarr_import",
            source="librarr",
            event_key=str(negative_feedback["event_key"]),
            label_kinds=("explicit_feedback",),
        )
    next_seq = int(
        con.execute("SELECT COALESCE(MAX(id), 0) + 1 FROM recommendation_events").fetchone()[0]
    )
    return record_event_in_connection(
        con,
        event_key=f"librarr-import:{cid}:{next_seq:08d}",
        candidate_id=cid,
        event_type="librarr_import",
        run_id=resolved_run_id,
        source="librarr",
        label=None if has_impression_import_outcome else 1.0,
        label_kind=None if has_impression_import_outcome else "librarr_import",
        confidence=None if has_impression_import_outcome else 0.7,
    )


@app.post("/api/recommendations/{candidate_id}/import")
@fenced_async
async def import_librarr(candidate_id: int, payload: Annotated[LibrarrImportIn | None, Body()] = None):
    run_id = payload.run_id if isinstance(payload, LibrarrImportIn) else None
    requested_media_type = (
        payload.media_type
        if isinstance(payload, LibrarrImportIn) and payload.media_type is not None
        else None
    )
    with connect() as con:
        candidate_row = con.execute("SELECT * FROM candidates WHERE id=?", (candidate_id,)).fetchone()
        if not candidate_row:
            raise HTTPException(404, "Recommendation not found")
        candidate = dict(candidate_row)
        try:
            validate_candidate_run_id(con, candidate_id, run_id)
        except ValueError as exc:
            raise HTTPException(400, safe_error_message(exc)) from exc
    if candidate["status"] not in {DORMANT_CHECK_STATUS, "recommended", "saved", "imported", "read"}:
        raise HTTPException(409, "Shortlist this book before importing it")
    config = private_settings()
    raw_librarr_url = str(config.get("librarr_url") or "").strip()
    librarr_api_key = str(config.get("librarr_api_key") or "").strip()
    if not raw_librarr_url or not librarr_api_key:
        raise HTTPException(409, "Connect Librarr first")
    try:
        media_type = normalize_media_type(
            requested_media_type
            if requested_media_type is not None
            else config.get("librarr_media_type")
        )
        key = wishlist_idempotency_key(
            book_key=_librarr_book_key(candidate),
            media_type=media_type,
            service_url=raw_librarr_url,
        )
    except ValueError as exc:
        raise HTTPException(400, safe_error_message(exc)) from exc
    allowed = parse_allowed_hosts(settings.librarr_allowed_hosts)
    with connect() as con:
        existing_attempt = con.execute(
            "SELECT status FROM librarr_imports WHERE idempotency_key=?",
            (key,),
        ).fetchone()
    already_complete = bool(existing_attempt and existing_attempt["status"] == "complete")
    wishlist_target = None
    if not already_complete:
        if candidate["status"] not in {DORMANT_CHECK_STATUS, "recommended", "saved", "imported"}:
            raise HTTPException(409, "Shortlist this book before importing it")
        try:
            wishlist_target = await resolve_service_target_async(
                raw_librarr_url,
                "/api/wishlist",
                allowed_hosts=allowed,
            )
        except ValueError as exc:
            raise HTTPException(
                502,
                f"Librarr request failed: {safe_error_message(exc, limit=1000)}",
            ) from exc
    with transaction() as con:
        current_before = con.execute(
            "SELECT status FROM candidates WHERE id=?",
            (candidate_id,),
        ).fetchone()
        if not current_before:
            raise HTTPException(404, "Recommendation not found")
        claimed_status = str(current_before["status"])
        if claimed_status not in {DORMANT_CHECK_STATUS, "recommended", "saved", "imported", "read"}:
            raise HTTPException(409, "Shortlist this book before importing it")
        attempt = con.execute(
            "SELECT status, remote_id, "
            "CASE WHEN status='pending' AND datetime(updated_at) > datetime('now', ?) THEN 1 ELSE 0 END AS pending_active "
            "FROM librarr_imports WHERE idempotency_key=?",
            (_librarr_pending_window_modifier(), key),
        ).fetchone()
        if attempt and attempt["status"] == "complete":
            current_status = claimed_status
            if current_status in {DORMANT_CHECK_STATUS, "recommended", "saved", "imported"}:
                if current_status != "imported":
                    con.execute(
                        "UPDATE candidates SET status='imported',updated_at=CURRENT_TIMESTAMP "
                        "WHERE id=? AND status IN (?,'recommended','saved','imported')",
                        (candidate_id, DORMANT_CHECK_STATUS),
                    )
                current_status = "imported"
                _record_librarr_import_in_connection(
                    con,
                    candidate_id,
                    run_id=run_id,
                    duplicate_handoff=True,
                )
                reconcile_hidden_candidates(con, candidate_ids=[candidate_id])
            duplicate_response: dict[str, Any] = {
                "id": candidate_id,
                "status": current_status,
                "remote_id": attempt["remote_id"],
                "duplicate": True,
            }
            if current_status in {"saved", "imported"}:
                duplicate_response["saved_at"] = _resolve_candidate_saved_at_in_connection(
                    con, candidate_id
                )
            return duplicate_response
        if claimed_status not in {DORMANT_CHECK_STATUS, "recommended", "saved", "imported"}:
            raise HTTPException(409, "Shortlist this book before importing it")
        if attempt and attempt["status"] == "pending" and attempt["pending_active"]:
            raise HTTPException(409, "This book is already being imported")
        if wishlist_target is not None:
            if attempt:
                con.execute(
                    "UPDATE librarr_imports SET candidate_id=?,status='pending',media_type=?,handoff_kind='wishlist',"
                    "result_identity='',result_title=?,error=NULL,updated_at=CURRENT_TIMESTAMP "
                    "WHERE idempotency_key=?",
                    (candidate_id, media_type, str(candidate.get("title") or ""), key),
                )
            else:
                con.execute(
                    "INSERT INTO librarr_imports(candidate_id,idempotency_key,status,media_type,handoff_kind,result_identity,result_title) "
                    "VALUES(?,?,'pending',?,'wishlist','',?)",
                    (candidate_id, key, media_type, str(candidate.get("title") or "")),
                )
    if wishlist_target is None:
        try:
            wishlist_target = await resolve_service_target_async(
                raw_librarr_url,
                "/api/wishlist",
                allowed_hosts=allowed,
            )
        except ValueError as exc:
            raise HTTPException(
                502,
                f"Librarr request failed: {safe_error_message(exc, limit=1000)}",
            ) from exc
        with transaction() as con:
            attempt = con.execute(
                "SELECT status, "
                "CASE WHEN status='pending' AND datetime(updated_at) > datetime('now', ?) THEN 1 ELSE 0 END AS pending_active "
                "FROM librarr_imports WHERE idempotency_key=?",
                (_librarr_pending_window_modifier(), key),
            ).fetchone()
            if attempt and attempt["status"] == "pending" and attempt["pending_active"]:
                raise HTTPException(409, "This book is already being imported")
            if attempt:
                con.execute(
                    "UPDATE librarr_imports SET candidate_id=?,status='pending',media_type=?,handoff_kind='wishlist',"
                    "result_identity='',result_title=?,error=NULL,updated_at=CURRENT_TIMESTAMP "
                    "WHERE idempotency_key=?",
                    (candidate_id, media_type, str(candidate.get("title") or ""), key),
                )
            else:
                con.execute(
                    "INSERT INTO librarr_imports(candidate_id,idempotency_key,status,media_type,handoff_kind,result_identity,result_title) "
                    "VALUES(?,?,'pending',?,'wishlist','',?)",
                    (candidate_id, key, media_type, str(candidate.get("title") or "")),
                )
    try:
        async with httpx.AsyncClient(timeout=15, follow_redirects=False, trust_env=False) as client:
            _response, body = await send_pinned_bytes_async(
                "POST",
                wishlist_target,
                client=client,
                headers={"X-Api-Key": librarr_api_key, "Idempotency-Key": key},
                json={"title": candidate["title"], "author": candidate["author"], "media_type": media_type},
                max_bytes=settings.librarr_max_bytes,
                allowed_content_types=JSON_CONTENT_TYPES,
                allow_missing_content_type=True,
                content_type_error="Librarr returned an unsupported wishlist content type",
                size_error="Librarr wishlist response is too large",
            )
            try:
                parsed_body = json.loads(body) if body.strip() else {}
                data = parsed_body if isinstance(parsed_body, dict) else {}
            except ValueError:
                data = {}
        remote_id = str(data.get("id", "imported"))
        if claimed_status == DORMANT_CHECK_STATUS:
            eligible_completion_statuses: tuple[str, ...] = (
                DORMANT_CHECK_STATUS,
                "saved",
                "imported",
            )
        elif claimed_status == "recommended":
            eligible_completion_statuses = ("recommended", "saved", "imported")
        else:
            eligible_completion_statuses = ("saved", "imported")
        with transaction() as con:
            con.execute(
                "INSERT INTO librarr_imports(candidate_id,idempotency_key,status,remote_id,media_type,handoff_kind,result_identity,result_title,error) "
                "VALUES(?,?,'complete',?,?,'wishlist','',?,NULL) "
                "ON CONFLICT(idempotency_key) DO UPDATE SET "
                "candidate_id=excluded.candidate_id,status='complete',remote_id=excluded.remote_id,"
                "media_type=excluded.media_type,handoff_kind='wishlist',result_identity='',"
                "result_title=excluded.result_title,error=NULL,"
                "updated_at=CASE WHEN librarr_imports.status='complete' THEN librarr_imports.updated_at ELSE CURRENT_TIMESTAMP END",
                (candidate_id, key, remote_id, media_type, str(candidate.get("title") or "")),
            )
            current = con.execute("SELECT status FROM candidates WHERE id=?", (candidate_id,)).fetchone()
            current_status = str(current["status"]) if current else "imported"
            if current_status in eligible_completion_statuses:
                if current_status != "imported":
                    placeholders = ",".join("?" for _ in eligible_completion_statuses)
                    con.execute(
                        f"UPDATE candidates SET status='imported',updated_at=CURRENT_TIMESTAMP "
                        f"WHERE id=? AND status IN ({placeholders})",
                        (candidate_id, *eligible_completion_statuses),
                    )
                current_status = "imported"
                _record_librarr_import_in_connection(con, candidate_id, run_id=run_id)
                reconcile_hidden_candidates(con, candidate_ids=[candidate_id])
            saved_at = (
                _resolve_candidate_saved_at_in_connection(con, candidate_id)
                if current_status in {"saved", "imported"}
                else None
            )
        import_response: dict[str, Any] = {
            "id": candidate_id,
            "status": current_status,
            "remote_id": remote_id,
        }
        if current_status in {"saved", "imported"}:
            import_response["saved_at"] = saved_at
        return import_response
    except (httpx.HTTPError, ValueError) as exc:
        message = safe_error_message(exc, limit=1000)
        with transaction() as con:
            con.execute(
                "UPDATE librarr_imports SET status='failed',error=?,updated_at=CURRENT_TIMESTAMP "
                "WHERE idempotency_key=? AND status='pending'",
                (message, key),
            )
        raise HTTPException(502, f"Librarr request failed: {message}")
    except BaseException as exc:
        message = (
            "Librarr wishlist import was interrupted before completion"
            if isinstance(exc, asyncio.CancelledError)
            else safe_error_message(exc, limit=1000) or "Librarr wishlist import failed unexpectedly"
        )
        try:
            with transaction() as con:
                con.execute(
                    "UPDATE librarr_imports SET status='failed',error=?,updated_at=CURRENT_TIMESTAMP "
                    "WHERE idempotency_key=? AND status='pending'",
                    (message, key),
                )
        except Exception:
            LOGGER.warning(
                "Could not mark interrupted Librarr wishlist import %s as failed",
                key,
                exc_info=True,
            )
        raise


@app.get("/api/librarr/search")
async def search_librarr(
    q: Annotated[str, Query(min_length=2, max_length=200)],
    media_type: Annotated[str, Query()] = "audiobook",
):
    try:
        media = normalize_media_type(media_type)
        config = {**private_settings(), "librarr_allowed_hosts": settings.librarr_allowed_hosts}
        return await librarr_search(config, q, media)
    except (httpx.HTTPError, ResponseBoundsError) as exc:
        raise HTTPException(502, f"Librarr search failed: {safe_error_message(exc)}") from exc
    except ValueError as exc:
        raise HTTPException(400, safe_error_message(exc)) from exc


@app.get("/api/librarr/search/stream")
async def stream_librarr_search(
    q: Annotated[str, Query(min_length=2, max_length=200)],
    media_type: Annotated[str, Query()] = "audiobook",
):
    client: httpx.AsyncClient | None = None
    upstream: httpx.Response | None = None
    try:
        media = normalize_media_type(media_type)
        config = {**private_settings(), "librarr_allowed_hosts": settings.librarr_allowed_hosts}
        client, upstream = await librarr_open_search_stream(config, q, media)
    except StreamingUnsupportedError as exc:
        raise HTTPException(501, safe_error_message(exc)) from exc
    except (httpx.HTTPError, ResponseBoundsError) as exc:
        raise HTTPException(502, f"Librarr search failed: {safe_error_message(exc)}") from exc
    except ValueError as exc:
        raise HTTPException(400, safe_error_message(exc)) from exc

    assert client is not None and upstream is not None

    async def stream_bytes():
        try:
            async for chunk in iter_bounded_bytes_async(
                upstream,
                max_bytes=settings.librarr_stream_max_bytes,
                size_error="Librarr search stream is too large",
            ):
                yield chunk
        except ResponseTooLargeError:
            LOGGER.warning(
                "Aborted Librarr SSE stream after exceeding %d bytes",
                settings.librarr_stream_max_bytes,
            )
            error_payload = json.dumps(
                {"message": "Librarr search stream exceeded the maximum response size."}
            )
            yield f"\n\nevent: error\ndata: {error_payload}\n\n".encode("utf-8")
        finally:
            await upstream.aclose()
            await client.aclose()

    return StreamingResponse(
        stream_bytes(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
        },
    )


class LibrarrDownloadIn(BaseModel):
    media_type: str = "audiobook"
    result: dict[str, Any]
    candidate_id: int | None = Field(default=None, gt=0)
    run_id: str | None = Field(default=None, min_length=8, max_length=128)

    @field_validator("run_id", mode="before")
    @classmethod
    def normalize_run_id(cls, value: Any) -> Any:
        return _normalize_optional_run_id(value)


@app.post("/api/librarr/download")
@fenced_async
async def download_librarr(payload: LibrarrDownloadIn):
    try:
        media = normalize_media_type(payload.media_type)
        with connect() as con:
            candidate_row = (
                con.execute(
                    "SELECT id,title,author,normalized_key,status FROM candidates WHERE id=?",
                    (payload.candidate_id,),
                ).fetchone()
                if payload.candidate_id
                else None
            )
            if payload.candidate_id and not candidate_row:
                raise HTTPException(404, "Recommendation not found")
            candidate = dict(candidate_row) if candidate_row else None
            validate_candidate_run_id(con, int(candidate["id"]) if candidate else None, payload.run_id)
        config = {**private_settings(), "librarr_allowed_hosts": settings.librarr_allowed_hosts}
        key = download_idempotency_key(
            book_key=_librarr_book_key(candidate, payload.result),
            media_type=media,
            result=payload.result,
            service_url=str(config.get("librarr_url") or ""),
        )
        result = await librarr_download(config, payload.result, media, key)
        result_identity = librarr_result_identity(payload.result, media)
        result_title = librarr_result_title(payload.result)
        remote_id = str(result.get("id", "downloaded")) if isinstance(result, dict) else "downloaded"
        response: dict[str, Any] = {"ok": True, "media_type": media, "result": result}
        if candidate:
            with transaction() as con:
                con.execute(
                    "INSERT INTO librarr_imports(candidate_id,idempotency_key,status,remote_id,media_type,handoff_kind,result_identity,result_title,error) "
                    "VALUES(?,?,'complete',?,?,'download',?,?,NULL) "
                    "ON CONFLICT(idempotency_key) DO UPDATE SET "
                    "candidate_id=excluded.candidate_id,status='complete',remote_id=excluded.remote_id,"
                    "media_type=excluded.media_type,handoff_kind='download',"
                    "result_identity=excluded.result_identity,result_title=excluded.result_title,"
                    "error=NULL,updated_at=CASE WHEN librarr_imports.status='complete' THEN librarr_imports.updated_at ELSE CURRENT_TIMESTAMP END",
                    (int(candidate["id"]), key, remote_id, media, result_identity, result_title),
                )
                handoff_row = con.execute(
                    "SELECT id,candidate_id,media_type,handoff_kind,result_identity,result_title,remote_id,created_at,updated_at "
                    "FROM librarr_imports WHERE idempotency_key=?",
                    (key,),
                ).fetchone()
                current = con.execute(
                    "SELECT status FROM candidates WHERE id=?", (candidate["id"],)
                ).fetchone()
                status = str(current["status"]) if current else str(candidate["status"])
                if status != "read":
                    if status != "imported":
                        con.execute(
                            "UPDATE candidates SET status='imported',updated_at=CURRENT_TIMESTAMP WHERE id=? AND status!='read'",
                            (candidate["id"],),
                        )
                    status = "imported"
                    _record_librarr_import_in_connection(
                        con, int(candidate["id"]), run_id=payload.run_id
                    )
                    reconcile_hidden_candidates(con, candidate_ids=[int(candidate["id"])])
                saved_at = (
                    _resolve_candidate_saved_at_in_connection(con, int(candidate["id"]))
                    if status in {"saved", "imported"}
                    else None
                )
            candidate_payload: dict[str, Any] = {"id": candidate["id"], "status": status}
            if status in {"saved", "imported"}:
                candidate_payload["saved_at"] = saved_at
            response["candidate"] = candidate_payload
            if handoff_row:
                response["handoff"] = dict(handoff_row)
        return response
    except (httpx.HTTPError, ResponseBoundsError) as exc:
        raise HTTPException(502, f"Librarr download failed: {safe_error_message(exc)}") from exc
    except ValueError as exc:
        raise HTTPException(400, safe_error_message(exc)) from exc


@app.get("/api/librarr/handoffs")
def list_librarr_handoffs(candidate_id: Annotated[int | None, Query(gt=0)] = None):
    with connect() as con:
        handoffs: list[dict[str, Any]] = []
        if candidate_id is not None:
            candidate_rows = con.execute(
                "SELECT id,candidate_id,media_type,handoff_kind,result_identity,result_title,remote_id,created_at,updated_at "
                "FROM librarr_imports "
                "WHERE candidate_id=? AND status='complete' "
                "ORDER BY updated_at DESC, id DESC "
                "LIMIT 50",
                (candidate_id,),
            ).fetchall()
            handoffs = [dict(item) for item in candidate_rows]
        identity_rows = con.execute(
            "SELECT DISTINCT result_identity "
            "FROM librarr_imports "
            "WHERE status='complete' AND result_identity != '' "
            "ORDER BY updated_at DESC, id DESC "
            "LIMIT 500"
        ).fetchall()
        result_identities = [
            str(item["result_identity"])
            for item in identity_rows
            if str(item["result_identity"] or "").strip()
        ]
    return {
        "candidate_id": candidate_id,
        "handoffs": handoffs,
        "result_identities": result_identities,
    }

_DISCONNECTED_IMPORT_HEADERS = {"Cache-Control": "no-store"}


async def _read_csv_upload_bytes(
    file: UploadFile, request: Request | None = None
) -> bytes | JSONResponse:
    content = bytearray()
    while chunk := await file.read(1024 * 1024):
        content.extend(chunk)
        if len(content) > 10_000_000:
            raise HTTPException(413, "CSV is larger than 10 MB")
        if await _is_request_disconnected(request):
            return JSONResponse(
                {"detail": "Client disconnected"},
                status_code=499,
                headers=_DISCONNECTED_IMPORT_HEADERS,
            )
    if await _is_request_disconnected(request):
        return JSONResponse(
            {"detail": "Client disconnected"},
            status_code=499,
            headers=_DISCONNECTED_IMPORT_HEADERS,
        )
    return bytes(content)


async def _run_cancellable_import_task(
    runner: Callable[[], Coroutine[Any, Any, dict[str, Any]]],
    request: Request | None = None,
) -> dict[str, Any] | JSONResponse:
    try:
        if request is None:
            return await runner()

        disconnected = False

        async def _watch_disconnect(target: asyncio.Task[dict[str, Any]]) -> None:
            nonlocal disconnected
            while not target.done():
                if await _is_request_disconnected(request):
                    disconnected = True
                    target.cancel()
                    return
                await asyncio.sleep(0.02)

        import_task = asyncio.create_task(runner())
        watcher_task = asyncio.create_task(_watch_disconnect(import_task))
        try:
            return await import_task
        except asyncio.CancelledError:
            if not import_task.done():
                import_task.cancel()
                while not import_task.done():
                    try:
                        await asyncio.shield(import_task)
                    except asyncio.CancelledError:
                        continue
                    except Exception:
                        break
                if import_task.done() and not import_task.cancelled():
                    import_task.exception()
            if disconnected or await _is_request_disconnected(request):
                return JSONResponse(
                    {"detail": "Client disconnected"},
                    status_code=499,
                    headers=_DISCONNECTED_IMPORT_HEADERS,
                )
            raise
        finally:
            if not watcher_task.done():
                watcher_task.cancel()
            with suppress(asyncio.CancelledError):
                await watcher_task
    except ValueError as exc:
        raise HTTPException(400, safe_error_message(exc)) from exc


@fenced_async
async def _preview_csv_upload(file: UploadFile, request: Request | None = None):
    payload = await _read_csv_upload_bytes(file, request)
    if isinstance(payload, JSONResponse):
        return payload

    async def _run_preview() -> dict[str, Any]:
        return await ingestion.run_in_import_worker(preview_csv, payload)

    return await _run_cancellable_import_task(_run_preview, request)


@fenced_async
async def _import_csv_upload(
    file: UploadFile,
    request: Request | None = None,
    *,
    invalid_rating_mode: str = "fail",
):
    try:
        normalized_mode = ingestion._normalize_invalid_rating_mode(invalid_rating_mode)
    except ValueError as exc:
        raise HTTPException(400, safe_error_message(exc)) from exc

    payload = await _read_csv_upload_bytes(file, request)
    if isinstance(payload, JSONResponse):
        return payload

    async def _run_serialized_import() -> dict[str, Any]:
        async with ingestion.serialize_profile_import():
            return await ingestion.run_in_import_worker(
                _import_csv_and_enqueue_jobs, payload, normalized_mode
            )

    return await _run_cancellable_import_task(_run_serialized_import, request)


def _import_csv_and_enqueue_jobs(
    content: bytes, invalid_rating_mode: str = "fail"
) -> dict[str, Any]:
    ingestion._check_import_worker_abort()
    queued_job_id: str | None = None
    if import_csv is ingestion.import_csv:
        def _enqueue_in_import_transaction(con) -> None:
            nonlocal queued_job_id
            ingestion._check_import_worker_abort()
            queued_job_id = enqueue_followup_job("score", connection=con)
            enqueue_followup_job("read_work_identities", connection=con)

        result = import_csv(
            content,
            include_shelves=True,
            include_diagnostics=True,
            invalid_rating_mode=invalid_rating_mode,
            before_commit=_enqueue_in_import_transaction,
        )
    else:
        result = import_csv(content, include_shelves=True)
        ingestion._check_import_worker_abort()
        queued_job_id = enqueue_followup_job("score")
        enqueue_followup_job("read_work_identities")
    shelves = result["shelves"]
    response: dict[str, Any] = {
        "imported": result["imported"],
        "source": result["source"],
        "shelves": shelves,
        "shelf_items": sum(int(v) for v in shelves.values()) if isinstance(shelves, dict) else 0,
        "job_id": queued_job_id,
    }
    for diag_key in (
        "total_rows",
        "duplicates_merged",
        "skipped",
        "invalid_ratings",
        "unique_tags",
        "tagged_books",
        "skip_reasons",
        "truncated_skips",
        "invalid_rating_rows",
        "truncated_invalid_ratings",
        "duplicate_rows",
        "truncated_duplicates",
    ):
        if diag_key in result:
            response[diag_key] = result[diag_key]
    return response


@app.get("/api/export/library")
def export_library(format: Annotated[str, Query()] = "csv") -> Response:
    normalized = (format or "").strip().lower()
    payload: str | bytes
    if normalized == "csv":
        payload = export_library_csv()
        media_type = "text/csv; charset=utf-8"
        filename = library_export_filename("csv")
    elif normalized == "json":
        payload = export_library_json()
        media_type = "application/json; charset=utf-8"
        filename = library_export_filename("json")
    elif normalized == "markdown_zip":
        payload = export_library_markdown_zip()
        media_type = "application/zip"
        filename = library_export_filename("zip")
    else:
        raise HTTPException(
            400, "Unsupported export format. Use 'csv', 'json', or 'markdown_zip'."
        )
    return Response(
        content=payload,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "private, no-store",
        },
    )


@app.get("/api/export/upcoming-releases.ics")
def export_upcoming_releases_ics(
    scope: Annotated[str, Query()] = "all",
    author_familiarity: Annotated[str | None, Query()] = None,
) -> Response:
    normalized_scope = (scope or "all").strip().lower()
    if normalized_scope not in {"all", "shortlist", "discover"}:
        raise HTTPException(
            400,
            "Unsupported export scope. Use 'all', 'shortlist', or 'discover'.",
        )

    raw_familiarity = (author_familiarity or "").strip().lower()
    if not raw_familiarity or raw_familiarity == "all":
        clean_author_familiarity: str | None = None
    elif raw_familiarity in {"followed_authors", "read_authors", "new_authors"}:
        clean_author_familiarity = raw_familiarity
    else:
        raise HTTPException(
            400,
            "Unsupported author_familiarity filter. Use 'all', 'followed_authors', 'read_authors', or 'new_authors'.",
        )

    if normalized_scope == "shortlist":
        items, _, _ = tracked_recommendations_page(
            status="saved",
            limit=None,
            release_status="upcoming",
            sort="release_asc",
            author_familiarity=clean_author_familiarity,
            include_imported=True,
            track=False,
            track_impressions=False,
        )
    elif normalized_scope == "discover":
        items, _, _ = tracked_recommendations_page(
            status="recommended",
            limit=None,
            release_status="upcoming",
            sort="release_asc",
            author_familiarity=clean_author_familiarity,
            track=False,
            track_impressions=False,
        )
    else:
        shortlist_items, _, _ = tracked_recommendations_page(
            status="saved",
            limit=None,
            release_status="upcoming",
            sort="release_asc",
            author_familiarity=clean_author_familiarity,
            include_imported=True,
            track=False,
            track_impressions=False,
        )
        discover_items, _, _ = tracked_recommendations_page(
            status="recommended",
            limit=None,
            release_status="upcoming",
            sort="release_asc",
            author_familiarity=clean_author_familiarity,
            track=False,
            track_impressions=False,
        )
        seen_ids: set[int] = set()
        merged: list[dict[str, Any]] = []
        for entry in (*shortlist_items, *discover_items):
            raw_id = entry.get("id")
            if raw_id is not None:
                try:
                    cid = int(raw_id)
                except (TypeError, ValueError):
                    cid = None
                if cid is not None:
                    if cid in seen_ids:
                        continue
                    seen_ids.add(cid)
            merged.append(entry)
        merged.sort(key=release_date_sort_key)
        items = merged

    payload = build_upcoming_releases_ics(items, scope=normalized_scope)
    filename = upcoming_calendar_filename(normalized_scope)
    return Response(
        content=payload,
        media_type="text/calendar; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "private, no-store",
        },
    )


@fenced_async
async def _preview_quotes_upload(file: UploadFile, request: Request | None = None):
    payload = await _read_csv_upload_bytes(file, request)
    if isinstance(payload, JSONResponse):
        return payload

    async def _run_preview() -> dict[str, Any]:
        return await ingestion.run_in_import_worker(preview_quote_import, payload)

    return await _run_cancellable_import_task(_run_preview, request)


@fenced_async
async def _import_quotes_upload(file: UploadFile, request: Request | None = None):
    payload = await _read_csv_upload_bytes(file, request)
    if isinstance(payload, JSONResponse):
        return payload

    async def _run_serialized_import() -> dict[str, Any]:
        async with ingestion.serialize_profile_import():
            return await ingestion.run_in_import_worker(commit_quote_import, payload)

    return await _run_cancellable_import_task(_run_serialized_import, request)


@app.post("/api/quotes/import/preview")
async def preview_quotes_import_route(
    request: Request, file: Annotated[UploadFile, File()]
):
    return await _preview_quotes_upload(file, request)


@app.post("/api/quotes/import")
async def commit_quotes_import_route(
    request: Request, file: Annotated[UploadFile, File()]
):
    return await _import_quotes_upload(file, request)


@app.post("/api/import/csv/preview")
async def preview_reading_csv(request: Request, file: Annotated[UploadFile, File()]):
    return await _preview_csv_upload(file, request)


@app.post("/api/import/csv")
async def reading_csv(
    request: Request,
    file: Annotated[UploadFile, File()],
    invalid_rating_mode: Annotated[str, Form()] = "fail",
):
    return await _import_csv_upload(
        file, request, invalid_rating_mode=invalid_rating_mode
    )


@app.post("/api/import/goodreads/csv")
async def goodreads_csv(
    request: Request,
    file: Annotated[UploadFile, File()],
    invalid_rating_mode: Annotated[str, Form()] = "fail",
):
    return await _import_csv_upload(
        file, request, invalid_rating_mode=invalid_rating_mode
    )


@fenced_async
async def _sync_goodreads_rss(url: str):
    # Syncs run one at a time per profile so an older fetch cannot commit over a
    # newer one. This is a separate key from the import lock, which stays free
    # while Goodreads is being fetched.
    async with ingestion.serialize_profile_import(f"{profile_database_path()}#rss"):
        return await _fetch_and_apply_goodreads_rss(url)


async def _fetch_and_apply_goodreads_rss(url: str):
    try:
        async with ingestion._source_client() as client:
            read_result, shelf_results = await ingestion.gather_draining_on_cancel(
                import_goodreads_rss(url, client=client),
                ingestion._fetch_goodreads_shelves(url, client=client),
                return_exceptions=True,
            )
        for outcome in (read_result, shelf_results):
            if isinstance(
                outcome,
                (
                    RestoreEpochError,
                    ProfileDeletedError,
                    ingestion.ImportQueueFullError,
                    asyncio.CancelledError,
                ),
            ):
                raise outcome
        if isinstance(read_result, BaseException):
            raise read_result
        if isinstance(shelf_results, BaseException):
            raise shelf_results
        count = read_result
        async with ingestion.serialize_profile_import():
            shelves, synced_at = await ingestion.run_in_import_worker(
                _complete_goodreads_rss_sync, shelf_results
            )
    except (
        RestoreEpochError,
        ProfileDeletedError,
        ingestion.ImportQueueFullError,
        asyncio.CancelledError,
    ):
        raise
    except Exception as exc:
        attempted_at = datetime.now(UTC).isoformat(timespec="seconds")
        message = safe_error_message(exc, limit=300)
        async with ingestion.serialize_profile_import():
            await ingestion.run_in_import_worker(
                _record_goodreads_rss_sync_failure, attempted_at, message
            )
        raise
    return {"imported": count, "shelves": shelves, "synced_at": synced_at}


def _record_goodreads_rss_sync_failure(attempted_at: str, message: str) -> None:
    upsert_settings(
        {
            "goodreads_rss_last_status": "failed",
            "goodreads_rss_last_attempt_at": attempted_at,
            "goodreads_rss_last_error": message,
        }
    )


def _complete_goodreads_rss_sync(
    shelf_results: dict[str, ingestion.GoodreadsShelfFetchResult],
) -> tuple[dict[str, int], str]:
    shelves = ingestion._apply_goodreads_shelves(shelf_results)
    synced_at = datetime.now(UTC).isoformat(timespec="seconds")
    unavailable_shelves = [
        shelf
        for shelf, result in shelf_results.items()
        if result == ingestion._UNAVAILABLE_GOODREADS_SHELF
    ]
    warning = ""
    if unavailable_shelves:
        shelf_list = " and ".join(unavailable_shelves)
        warning = (
            f"Goodreads retired shelf RSS feeds; kept your existing {shelf_list} "
            "shelf items, and a CSV import will not remove them. To clear them, "
            "choose Remove saved feed, then import a Goodreads CSV export."
        )
    upsert_settings(
        {
            "goodreads_rss_last_sync_at": synced_at,
            "goodreads_rss_last_status": "succeeded",
            "goodreads_rss_last_attempt_at": synced_at,
            "goodreads_rss_last_error": warning,
        }
    )
    return shelves, synced_at


@app.put("/api/settings/goodreads-rss")
def update_goodreads_rss_settings(payload: GoodreadsRSSSettingsIn):
    url = payload.url.strip()
    if url:
        try:
            url = validate_goodreads_rss_url(url)
        except ValueError as exc:
            raise HTTPException(400, safe_error_message(exc)) from exc
    with transaction() as con:
        existing_row = con.execute(
            "SELECT value,secret FROM settings WHERE key='goodreads_rss_url'"
        ).fetchone()
        previous_url = ""
        had_unreadable_previous = False
        if existing_row and existing_row["value"]:
            decoded_previous, had_unreadable_previous = decode_setting_value(
                "goodreads_rss_url",
                existing_row["value"],
                existing_row["secret"],
                default="",
            )
            previous_url = decoded_previous.strip()
        upsert_setting("goodreads_rss_url", url, connection=con)
        if not url or had_unreadable_previous or (previous_url and previous_url != url):
            previous_rss_shelves = ingestion.clear_goodreads_shelf_items(
                con,
                sources=("goodreads_rss",),
            )
            ingestion.purge_deleted_shelf_evidence(con, previous_rss_shelves)
            reconcile_hidden_candidates(con)
            if not url:
                upsert_settings(
                    {
                        "goodreads_rss_last_sync_at": "",
                        "goodreads_rss_last_status": "",
                        "goodreads_rss_last_attempt_at": "",
                        "goodreads_rss_last_error": "",
                        "goodreads_rss_last_scheduled_date": "",
                    },
                    connection=con,
                )
            else:
                upsert_setting(
                    "goodreads_rss_last_scheduled_date", "", connection=con
                )
    return {"saved": True, "configured": bool(url)}


@app.post("/api/import/goodreads/rss")
async def goodreads_rss(payload: UrlIn):
    try: result = await _sync_goodreads_rss(str(payload.url))
    except (ValueError,httpx.HTTPError) as exc: raise HTTPException(400,safe_error_message(exc))
    job_id = await ingestion.run_in_import_worker(
        enqueue_followup_job, "score"
    )
    return {**result, "job_id": job_id}

@app.post("/api/sources/preview")
async def source_preview(payload: SourcePreviewIn):
    _reject_inline_nyt_key(str(payload.url))
    preview_params = inspect.signature(preview_source).parameters
    preview_kwargs: dict[str, Any] = {}
    if "lifecycle" in preview_params or any(
        param.kind == inspect.Parameter.VAR_KEYWORD
        for param in preview_params.values()
    ):
        preview_kwargs["lifecycle"] = payload.lifecycle
    try:
        return await preview_source(
            str(payload.url),
            payload.filters.model_dump(),
            **preview_kwargs,
        )
    except (ValueError, httpx.HTTPError) as exc:
        raise HTTPException(400, safe_error_message(exc))

def _reject_inline_nyt_key(url: str):
    parsed = urlparse(url)
    if (parsed.hostname or "").casefold() == "api.nytimes.com" and any(
        key.casefold() == "api-key" for key, _ in parse_qsl(parsed.query, keep_blank_values=True)
    ):
        raise HTTPException(
            400,
            "Store NYT credentials in encrypted NYT API settings instead of the source URL.",
        )

@app.get("/api/sources")
def list_sources():
    return [
        _serialize_source(source)
        for source in rows(
            "SELECT * FROM sources WHERE kind!=? ORDER BY is_default DESC,name",
            (MANUAL_CHECK_SOURCE_KIND,),
        )
    ]


class CheckBookIn(BaseModel):
    title: str = Field(default="", max_length=300)
    author: str = Field(default="", max_length=200)
    isbn: str = Field(default="", max_length=32)
    isbn13: str = Field(default="", max_length=32)
    isbn10: str = Field(default="", max_length=32)
    description: str = Field(default="", max_length=5000)
    cover_url: str = Field(default="", max_length=1000)
    release_date: str | None = Field(default=None, max_length=32)
    date_kind: str = Field(default="unknown", max_length=20)
    genres: list[str] = Field(default_factory=list, max_length=20)
    provider: str = Field(default="", max_length=40)
    provider_id: str = Field(default="", max_length=200)
    openlibrary_work_id: str = Field(default="", max_length=100)

    @field_validator("cover_url")
    @classmethod
    def _cover_url_must_be_http(cls, value: str) -> str:
        value = value.strip()
        if value:
            parsed = urlparse(value)
            if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
                raise ValueError("cover_url must be an http(s) URL")
        return value


@app.get("/api/check-book/search")
async def search_check_book(
    q: Annotated[str, Query(max_length=300)] = "",
    limit: Annotated[int, Query(ge=1, le=5)] = 5,
):
    cleaned_query = " ".join(q.split()).strip()
    if not cleaned_query:
        raise HTTPException(400, "Enter a book title, author, or ISBN to search.")
    if looks_like_isbn_query(cleaned_query) and not canonical_isbn(cleaned_query):
        raise HTTPException(
            400,
            "Enter a valid 10-digit or 13-digit ISBN with a valid checksum.",
        )
    private = await asyncio.to_thread(private_settings)
    google_books_api_key = str(private.get("association_google_books_api_key") or "").strip()
    matches = await search_catalog_books(
        cleaned_query,
        limit=limit,
        google_books_api_key=google_books_api_key,
    )
    annotated = await asyncio.to_thread(annotate_catalog_matches_with_library_status, matches)
    return {
        "query": cleaned_query,
        "results": annotated,
    }


@app.post("/api/check-book")
async def check_book(payload: CheckBookIn):
    title = " ".join(payload.title.split()).strip()
    author = " ".join(payload.author.split()).strip()
    isbn = payload.isbn.strip()
    isbn13 = payload.isbn13.strip()
    isbn10 = payload.isbn10.strip()
    for candidate_isbn in (isbn, isbn13, isbn10):
        if candidate_isbn and not canonical_isbn(candidate_isbn):
            raise HTTPException(
                400,
                "Enter a valid 10-digit or 13-digit ISBN with a valid checksum.",
            )
    has_isbn = bool(isbn or isbn13 or isbn10)
    if not title and not has_isbn:
        raise HTTPException(400, "Enter a book title and author, or an ISBN.")
    if title and not author and not has_isbn:
        raise HTTPException(
            400,
            "Enter an author alongside the title, or provide an ISBN instead.",
        )
    try:
        return await score_single_book(
            title=title,
            author=author,
            isbn=isbn,
            isbn13=isbn13,
            isbn10=isbn10,
            description=payload.description,
            cover_url=payload.cover_url,
            release_date=payload.release_date,
            date_kind=payload.date_kind,
            genres=payload.genres,
            openlibrary_work_id=payload.openlibrary_work_id,
        )
    except UnresolvedIsbnError as exc:
        raise HTTPException(404, str(exc)) from exc


class PastedSourceIn(BaseModel):
    name: str = Field(default="", max_length=100)
    text: str = Field(min_length=1, max_length=500_000)


class PastedSourcePreviewIn(BaseModel):
    name: str = Field(default="", max_length=100)
    text: str = Field(min_length=1, max_length=500_000)


class PastedSourceAppendIn(BaseModel):
    text: str = Field(min_length=1, max_length=500_000)


@app.post("/api/sources/paste/preview")
def preview_pasted_source(payload: PastedSourcePreviewIn):
    parsed = parse_pasted_book_list_detailed(payload.text, source_url="")
    preview_items = [
        {
            "title": item["title"],
            "author": item["author"],
            **({"isbn": item["isbn"]} if item.get("isbn") else {}),
        }
        for item in parsed["items"]
    ]
    return {
        "matched": len(preview_items),
        "total_lines": parsed["total_lines"],
        "skipped": parsed["skipped"],
        "items": preview_items,
        "skip_reasons": parsed["skip_reasons"],
        "truncated": parsed["truncated"],
    }


@app.post("/api/sources/paste")
def add_pasted_source(payload: PastedSourceIn):
    label = " ".join(payload.name.split()).strip() or "Pasted list"
    source_url = f"pasted://{uuid.uuid4().hex}"
    parsed = parse_pasted_book_list_detailed(payload.text, source_url="", max_skip_reasons=20)
    items = parsed["items"]
    if not items:
        raise HTTPException(
            400,
            "No books found in the pasted text. Try one book per line (for example: Title by Author).",
        )
    with transaction() as con:
        cursor = con.execute(
            "INSERT INTO sources(name,url,kind,enabled,weight,lifecycle,filters) VALUES(?,?,?,?,?,?,?)",
            (label, source_url, "pasted", 1, 1.0, "one_time", json.dumps(SourceFilters().model_dump())),
        )
        source_id = cursor.lastrowid
        created = con.execute("SELECT * FROM sources WHERE id=?", (source_id,)).fetchone()
    if created is None:
        raise HTTPException(500, "Could not create pasted list source.")
    source_dict = dict(created)
    imported = ingest_pasted_source(source_dict, items)
    job_id = enqueue_followup_job("candidate_quality")
    updated = row("SELECT * FROM sources WHERE id=?", (source_id,))
    return {
        "id": source_id,
        "imported": imported,
        "skipped": parsed["skipped"],
        "skip_reasons": parsed["skip_reasons"],
        "total_lines": parsed["total_lines"],
        "job_id": job_id,
        "source": _serialize_source(updated) if updated else _serialize_source(created),
    }


@app.post("/api/sources/{source_id}/append")
def append_pasted_source_endpoint(source_id: int, payload: PastedSourceAppendIn):
    source = row("SELECT * FROM sources WHERE id=?", (source_id,))
    if not source:
        raise HTTPException(404, "Source not found")
    if source["kind"] != "pasted":
        raise HTTPException(400, "Only pasted lists support appending books")
    parsed = parse_pasted_book_list_detailed(payload.text, source_url="")
    items = parsed["items"]
    if not items:
        raise HTTPException(
            400,
            "No books found in the pasted text. Try one book per line (for example: Title by Author).",
        )
    result = append_pasted_source(dict(source), items)
    job_id = enqueue_followup_job("candidate_quality") if result["added"] > 0 else None
    updated = row("SELECT * FROM sources WHERE id=?", (source_id,))
    return {
        "id": source_id,
        "added": result["added"],
        "duplicates": result["duplicates"],
        "total": result["total"],
        "skipped": parsed["skipped"],
        "skip_reasons": parsed["skip_reasons"],
        "total_lines": parsed["total_lines"],
        "job_id": job_id,
        "source": _serialize_source(updated) if updated else _serialize_source(source),
    }


@app.post("/api/sources")
def add_source(payload: SourceIn):
    normalized_url = str(payload.url)
    _reject_inline_nyt_key(normalized_url)
    try:
        validate_public_url(normalized_url)
    except ValueError as exc:
        raise HTTPException(400, safe_error_message(exc)) from exc
    cleaned_name = payload.name.strip()
    if len(cleaned_name) < 2 or len(cleaned_name) > 100:
        raise HTTPException(400, "Source name must be between 2 and 100 characters")
    canonical_target = _canonical_url_key(normalized_url)
    filters_dict = payload.filters.model_dump()
    filters_json = json.dumps(filters_dict)
    reactivated = False
    source_id: int | None = None
    with transaction() as con:
        existing = con.execute(
            "SELECT * FROM sources WHERE url=?",
            (normalized_url,),
        ).fetchone()
        if existing is None:
            for candidate_source in con.execute("SELECT * FROM sources").fetchall():
                stored_url = str(candidate_source["url"] or "").strip()
                if stored_url and _canonical_url_key(stored_url) == canonical_target:
                    existing = candidate_source
                    break
        if existing is not None:
            if (
                existing["enabled"]
                or not _is_custom_source(existing)
                or not payload.enabled
            ):
                raise HTTPException(409, "Source already exists")
            source_id = int(existing["id"])
            reactivated = True
            try:
                if payload.lifecycle == "one_time":
                    con.execute(
                        "UPDATE sources SET name=?,url=?,enabled=1,weight=?,lifecycle=?,filters=?,"
                        "last_scanned_at=NULL,last_attempted_at=NULL WHERE id=?",
                        (
                            cleaned_name,
                            normalized_url,
                            payload.weight,
                            payload.lifecycle,
                            filters_json,
                            source_id,
                        ),
                    )
                else:
                    con.execute(
                        "UPDATE sources SET name=?,url=?,enabled=1,weight=?,lifecycle=?,filters=? WHERE id=?",
                        (
                            cleaned_name,
                            normalized_url,
                            payload.weight,
                            payload.lifecycle,
                            filters_json,
                            source_id,
                        ),
                    )
            except sqlite3.IntegrityError as exc:
                raise HTTPException(409, "Source already exists") from exc
            reconcile_reenabled_sources(con, (source_id,))
            created = con.execute(
                "SELECT * FROM sources WHERE id=?", (source_id,)
            ).fetchone()
        else:
            try:
                cursor = con.execute(
                    "INSERT INTO sources(name,url,enabled,weight,lifecycle,filters) VALUES(?,?,?,?,?,?)",
                    (
                        cleaned_name,
                        normalized_url,
                        payload.enabled,
                        payload.weight,
                        payload.lifecycle,
                        filters_json,
                    ),
                )
            except Exception as exc:
                raise HTTPException(409, "Source already exists") from exc
            source_id = int(cursor.lastrowid) if cursor.lastrowid is not None else None
            created = con.execute(
                "SELECT * FROM sources WHERE id=?", (source_id,)
            ).fetchone()
    job_id: str | None
    if reactivated and source_id is not None:
        _bump_source_scan_generation(source_id)
        job_id = enqueue_followup_job(f"source:{source_id}")
        return {
            "id": source_id,
            "reactivated": True,
            "filters": filters_dict,
            "job_id": job_id,
            "source": _serialize_source(created) if created else None,
            "candidate_eligibility": _candidate_eligibility_patches(),
        }
    job_id = (
        enqueue_followup_job(f"source:{source_id}")
        if payload.enabled and source_id is not None
        else None
    )
    return {
        "id": source_id,
        "filters": filters_dict,
        "job_id": job_id,
        "source": _serialize_source(created) if created else None,
    }


def _split_genre_query_values(values: Sequence[object]) -> list[str]:
    parts: list[str] = []
    for raw in values:
        if not isinstance(raw, str):
            continue
        for item in raw.split(","):
            cleaned = item.strip()
            if cleaned:
                parts.append(cleaned)
    return parts


def _parse_opml_filters(
    *,
    raw_filters_json: str | None = None,
    include_values: Sequence[object] = (),
    exclude_values: Sequence[object] = (),
) -> dict[str, list[str]]:
    if raw_filters_json is not None and raw_filters_json.strip():
        try:
            decoded = json.loads(raw_filters_json)
        except json.JSONDecodeError as exc:
            raise HTTPException(400, "Invalid source filters") from exc
        if not isinstance(decoded, dict):
            raise HTTPException(400, "Invalid source filters")
        try:
            return SourceFilters.model_validate(decoded).model_dump()
        except ValidationError as exc:
            raise HTTPException(400, "Invalid source filters") from exc
    try:
        return SourceFilters(
            include_genres=_split_genre_query_values(include_values),
            exclude_genres=_split_genre_query_values(exclude_values),
        ).model_dump()
    except ValidationError as exc:
        raise HTTPException(400, "Invalid source filters") from exc


_OPML_IMPORT_OPENAPI_EXTRA: dict[str, Any] = {
    "requestBody": {
        "required": True,
        "content": {
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "required": ["file"],
                    "properties": {
                        "file": {"type": "string", "format": "binary"},
                        "lifecycle": {
                            "type": "string",
                            "enum": ["permanent", "one_time"],
                            "default": "permanent",
                        },
                        "filters": {"type": "string"},
                        "include_genres": {"type": "string"},
                        "exclude_genres": {"type": "string"},
                        "override_metadata": {"type": "boolean", "default": False},
                    },
                }
            },
            "application/xml": {"schema": {"type": "string"}},
            "text/xml": {"schema": {"type": "string"}},
            "text/x-opml": {"schema": {"type": "string"}},
        },
    }
}


def _export_sources_opml_response() -> Response:
    payload = export_sources_opml()
    return Response(
        content=payload,
        media_type="application/xml; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{OPML_FILENAME}"',
        },
    )


def _parse_bool_flag(raw: object) -> bool:
    if isinstance(raw, bool):
        return raw
    return str(raw or "").strip().lower() in {"1", "true", "yes", "on"}


@fenced_async
async def _import_opml_request(
    request: Request,
    *,
    lifecycle_query: str | None = None,
    include_genres_query: list[str] | None = None,
    exclude_genres_query: list[str] | None = None,
    override_metadata_query: bool = False,
) -> dict[str, Any]:
    content_type = (request.headers.get("content-type") or "").lower()
    raw_content_length = request.headers.get("content-length")
    is_multipart = content_type.startswith("multipart/form-data")
    if raw_content_length is not None and raw_content_length.strip():
        try:
            declared_length = int(raw_content_length.strip())
        except ValueError as exc:
            raise HTTPException(400, "Invalid Content-Length header") from exc
        max_wire_bytes = OPML_MAX_BYTES + (65_536 if is_multipart else 0)
        if declared_length > max_wire_bytes:
            raise HTTPException(413, "OPML file is larger than 2 MB")

    if is_multipart:
        try:
            form_ctx = request.form(
                max_files=4,
                max_fields=16,
                max_part_size=OPML_MAX_BYTES + 1024,
            )
            async with form_ctx as form:
                part = form.get("file")
                if part is None:
                    raise HTTPException(400, "Choose an OPML file to import")
                if hasattr(part, "read"):
                    buf = bytearray()
                    while chunk := await part.read(256 * 1024):
                        buf.extend(chunk)
                        if len(buf) > OPML_MAX_BYTES:
                            raise HTTPException(413, "OPML file is larger than 2 MB")
                    content = bytes(buf)
                elif isinstance(part, str):
                    content = part.encode("utf-8")
                    if len(content) > OPML_MAX_BYTES:
                        raise HTTPException(413, "OPML file is larger than 2 MB")
                else:
                    raise HTTPException(400, "Choose an OPML file to import")

                form_lifecycle = form.get("lifecycle")
                raw_lifecycle = (
                    form_lifecycle.strip()
                    if isinstance(form_lifecycle, str) and form_lifecycle.strip()
                    else (lifecycle_query or "permanent")
                )
                raw_filters_field = form.get("filters")
                raw_filters_json = (
                    raw_filters_field if isinstance(raw_filters_field, str) else None
                )
                include_values: list[object] = [
                    *form.getlist("include_genres"),
                    *form.getlist("includeGenres"),
                    *(include_genres_query or []),
                ]
                exclude_values: list[object] = [
                    *form.getlist("exclude_genres"),
                    *form.getlist("excludeGenres"),
                    *(exclude_genres_query or []),
                ]
                raw_override_field = (
                    form.get("override_metadata")
                    if "override_metadata" in form
                    else form.get("overrideMetadata")
                )
                override_metadata = (
                    _parse_bool_flag(raw_override_field)
                    if raw_override_field is not None
                    else bool(override_metadata_query)
                )
        except HTTPException:
            raise
        except Exception as exc:
            if "413" in str(exc) or "too large" in str(exc).lower():
                raise HTTPException(413, "OPML file is larger than 2 MB") from exc
            raise HTTPException(400, "Invalid multipart OPML upload") from exc
    else:
        buf = bytearray()
        async for chunk in request.stream():
            if not chunk:
                continue
            buf.extend(chunk)
            if len(buf) > OPML_MAX_BYTES:
                raise HTTPException(413, "OPML file is larger than 2 MB")
        content = bytes(buf)
        raw_lifecycle = (lifecycle_query or "permanent").strip()
        raw_filters_json = None
        include_values = list(include_genres_query or [])
        exclude_values = list(exclude_genres_query or [])
        override_metadata = bool(override_metadata_query)

    if raw_lifecycle not in {"permanent", "one_time"}:
        raise HTTPException(400, "Source lifecycle must be 'permanent' or 'one_time'")
    lifecycle_literal: Literal["permanent", "one_time"] = (
        "one_time" if raw_lifecycle == "one_time" else "permanent"
    )
    filters = _parse_opml_filters(
        raw_filters_json=raw_filters_json,
        include_values=include_values,
        exclude_values=exclude_values,
    )

    try:
        result = await asyncio.to_thread(
            import_opml_sources,
            content,
            lifecycle=lifecycle_literal,
            filters=filters,
            override_metadata=override_metadata,
            reject_inline_nyt_key=_reject_inline_nyt_key,
            validate_url=validate_public_url,
        )
    except OPMLTooLargeError as exc:
        raise HTTPException(413, safe_error_message(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, safe_error_message(exc)) from exc
    reactivated_ids = result.get("reactivated_source_ids") or []
    if reactivated_ids:
        for reactivated_id in reactivated_ids:
            _bump_source_scan_generation(int(reactivated_id))
        result = {
            **result,
            "candidate_eligibility": await asyncio.to_thread(
                _candidate_eligibility_patches
            ),
        }
    return result


@app.get("/api/sources/opml")
def export_opml_sources():
    return _export_sources_opml_response()


@app.post("/api/sources/opml", openapi_extra=_OPML_IMPORT_OPENAPI_EXTRA)
async def import_opml(
    request: Request,
    lifecycle: Annotated[str | None, Query()] = None,
    include_genres: Annotated[list[str] | None, Query()] = None,
    exclude_genres: Annotated[list[str] | None, Query()] = None,
    override_metadata: Annotated[bool, Query()] = False,
):
    return await _import_opml_request(
        request,
        lifecycle_query=lifecycle,
        include_genres_query=include_genres,
        exclude_genres_query=exclude_genres,
        override_metadata_query=override_metadata,
    )


def _is_builtin_demo_source(source) -> bool:
    return source["url"] == "builtin://upcoming" or source["kind"] == "builtin"


def _completed_one_time_snapshot(source) -> bool:
    return source["lifecycle"] == "one_time" and _one_time_source_completed(source)


def _toggle_source_row(con, source_id: int, source) -> tuple[bool, int, int, int]:
    became_enabled = not source["enabled"]
    purged_demo = 0
    demoted_candidates = 0
    owned_recommended = 0
    if not became_enabled:
        owned_recommended = int(
            con.execute(
                "SELECT COUNT(*) AS count FROM candidates WHERE status='recommended' AND source_id=?",
                (source_id,),
            ).fetchone()["count"]
        )
    reset_attempt = int(
        became_enabled
        and source["lifecycle"] == "one_time"
        and not _one_time_source_completed(source)
    )
    con.execute(
        "UPDATE sources SET enabled=1-enabled, "
        "last_attempted_at=CASE WHEN ?=1 THEN NULL ELSE last_attempted_at END "
        "WHERE id=?",
        (reset_attempt, source_id),
    )
    if not became_enabled:
        recompute_candidate_sources(con, source_id=source_id)
        demoted_candidates = demote_orphaned_recommended_candidates(con, source_id=source_id)
        if _is_builtin_demo_source(source):
            purged_demo = purge_demo_reads(con)
    else:
        reconcile_reenabled_sources(con, (source_id,))
    return (
        became_enabled,
        purged_demo,
        demoted_candidates,
        max(demoted_candidates, owned_recommended),
    )


def _source_toggle_job_id(
    source_id: int, source, became_enabled: bool, purged_demo: int
) -> str | None:
    if became_enabled and source["kind"] == "association":
        return enqueue_followup_job("score")
    if became_enabled and source["kind"] not in {"builtin", "association"}:
        if _completed_one_time_snapshot(source):
            return enqueue_followup_job("score")
        return enqueue_followup_job(f"source:{source_id}")
    if _is_builtin_demo_source(source) and (purged_demo > 0 or became_enabled):
        return enqueue_followup_job("score")
    return None


@app.put("/api/sources/default/toggle")
def toggle_default_source():
    with transaction() as con:
        source = con.execute(
            "SELECT id,url,enabled,kind,lifecycle,last_scanned_at,last_attempted_at,last_status "
            "FROM sources WHERE is_default=1 ORDER BY name,id LIMIT 1"
        ).fetchone()
        if not source:
            raise HTTPException(404, "Default source not found.")
        source_id = source["id"]
        (
            became_enabled,
            purged_demo,
            demoted_candidates,
            affected_recommended,
        ) = _toggle_source_row(con, source_id, source)
        updated_source = con.execute(
            "SELECT * FROM sources WHERE id=?", (source_id,)
        ).fetchone()
    job_id = _source_toggle_job_id(source_id, source, became_enabled, purged_demo)
    return {
        "id": source_id,
        "enabled": int(became_enabled),
        "job_id": job_id,
        "demoted_candidates": demoted_candidates,
        "affected_recommended": affected_recommended,
        "purged_demo": purged_demo,
        "source": _serialize_source(updated_source) if updated_source else None,
        "candidate_eligibility": _candidate_eligibility_patches(),
    }


@app.put("/api/sources/bulk-toggle")
def bulk_toggle_sources(payload: SourceBulkToggleIn):
    requested_ids: list[int] = []
    seen_ids: set[int] = set()
    for raw_id in payload.source_ids:
        sid = int(raw_id)
        if sid <= 0:
            raise HTTPException(400, "Invalid source ID")
        if sid not in seen_ids:
            seen_ids.add(sid)
            requested_ids.append(sid)
    if not requested_ids:
        raise HTTPException(400, "Select at least one custom source")

    target_enabled = bool(payload.enabled)
    placeholders = ",".join("?" for _ in requested_ids)
    with transaction() as con:
        fetched = con.execute(
            f"SELECT id,url,enabled,kind,is_default,lifecycle,last_scanned_at,last_attempted_at,last_status "
            f"FROM sources WHERE id IN ({placeholders})",
            requested_ids,
        ).fetchall()
        eligible_sources = [
            source
            for source in fetched
            if not source["is_default"]
            and not _is_builtin_demo_source(source)
            and source["kind"] not in {"builtin", "association"}
        ]
        if not eligible_sources:
            raise HTTPException(400, "No eligible custom sources selected")

        changed_sources = [
            source
            for source in eligible_sources
            if bool(source["enabled"]) != target_enabled
        ]
        changed_ids = [int(source["id"]) for source in changed_sources]
        demoted_candidates = 0
        owned_recommended = 0
        if changed_ids:
            changed_marks = ",".join("?" for _ in changed_ids)
            if not target_enabled:
                owned_recommended = int(
                    con.execute(
                        f"SELECT COUNT(*) AS count FROM candidates "
                        f"WHERE status='recommended' AND source_id IN ({changed_marks})",
                        changed_ids,
                    ).fetchone()["count"]
                )
                con.execute(
                    f"UPDATE sources SET enabled=0 WHERE id IN ({changed_marks})",
                    changed_ids,
                )
                for sid in changed_ids:
                    recompute_candidate_sources(con, source_id=sid)
                    demoted_candidates += demote_orphaned_recommended_candidates(
                        con, source_id=sid, reconcile_hidden=False
                    )
                reconcile_hidden_candidates(con)
            else:
                for source in changed_sources:
                    sid = int(source["id"])
                    reset_attempt = int(
                        source["lifecycle"] == "one_time"
                        and not _one_time_source_completed(source)
                    )
                    con.execute(
                        "UPDATE sources SET enabled=1, "
                        "last_attempted_at=CASE WHEN ?=1 THEN NULL ELSE last_attempted_at END "
                        "WHERE id=?",
                        (reset_attempt, sid),
                    )
                reconcile_reenabled_sources(con, changed_ids)
            updated_rows = con.execute(
                f"SELECT * FROM sources WHERE id IN ({changed_marks}) ORDER BY id",
                changed_ids,
            ).fetchall()
        else:
            updated_rows = []

    job_id: str | None = None
    if target_enabled and changed_sources:
        needs_scan_ids = [
            int(source["id"])
            for source in changed_sources
            if source["kind"] not in {"builtin", "association"}
            and not _completed_one_time_snapshot(source)
        ]
        if needs_scan_ids:
            for sid in needs_scan_ids:
                _bump_source_scan_generation(sid)
            job_id = enqueue_followup_job("sync")
        else:
            job_id = enqueue_followup_job("score")

    return {
        "enabled": int(target_enabled),
        "updated_ids": changed_ids,
        "updated_count": len(changed_ids),
        "unchanged_count": len(eligible_sources) - len(changed_ids),
        "job_id": job_id,
        "demoted_candidates": demoted_candidates,
        "affected_recommended": max(demoted_candidates, owned_recommended),
        "purged_demo": 0,
        "sources": [_serialize_source(source) for source in updated_rows],
        "candidate_eligibility": _candidate_eligibility_patches(),
    }


@app.put("/api/sources/{source_id}/toggle")
def toggle_source(source_id:int):
    with transaction() as con:
        source = con.execute(
            "SELECT id,url,enabled,kind,lifecycle,last_scanned_at,last_attempted_at,last_status "
            "FROM sources WHERE id=?",
            (source_id,),
        ).fetchone()
        if not source: raise HTTPException(404,"Source not found")
        (
            became_enabled,
            purged_demo,
            demoted_candidates,
            affected_recommended,
        ) = _toggle_source_row(con, source_id, source)
        updated_source = con.execute(
            "SELECT * FROM sources WHERE id=?", (source_id,)
        ).fetchone()
    if became_enabled and source["kind"] == "association":
        job_id = enqueue_followup_job("score")
    elif became_enabled and source["kind"] not in {"builtin", "association"}:
        if _completed_one_time_snapshot(source):
            job_id = enqueue_followup_job("score")
        else:
            _bump_source_scan_generation(source_id)
            job_id = enqueue_followup_job(f"source:{source_id}")
    elif _is_builtin_demo_source(source) and (purged_demo > 0 or became_enabled):
        job_id = enqueue_followup_job("score")
    else:
        job_id = None
    return {
        "id": source_id,
        "enabled": int(became_enabled),
        "job_id": job_id,
        "demoted_candidates": demoted_candidates,
        "affected_recommended": affected_recommended,
        "purged_demo": purged_demo,
        "source": _serialize_source(updated_source) if updated_source else None,
        "candidate_eligibility": _candidate_eligibility_patches(),
    }


@app.put("/api/sources/schedule")
def update_source_schedule(payload: SourceScheduleIn):
    upsert_setting("source_sync_interval_hours", str(payload.interval_hours))
    return {"saved": True, "interval_hours": payload.interval_hours}


@app.get("/api/settings/nyt")
def nyt_settings():
    return {"api_key_set": bool(private_settings().get("nyt_api_key"))}


@app.put("/api/settings/nyt")
def update_nyt_settings(payload: NYTApiKeyIn):
    current, unreadable = _load_private_settings()
    if payload.api_key is None:
        if "nyt_api_key" in unreadable:
            return {"saved": True, "api_key_set": False}
        api_key = current.get("nyt_api_key", "")
    else:
        api_key = payload.api_key.strip()
    upsert_setting("nyt_api_key", api_key)
    return {"saved": True, "api_key_set": bool(api_key)}


def _clear_google_books_metadata_lockouts(con) -> bool:
    requeued_fallbacks = con.execute(
        """UPDATE candidate_quality
        SET audited_at=NULL,
            metadata_checked_at=NULL,
            metadata_retry_status='',
            updated_at=CURRENT_TIMESTAMP
        WHERE quality_status='accepted'
          AND flags_json LIKE '%catalog_primary_unavailable%'
          AND (
            metadata_retry_status IN ('google_books_transient', 'google_books_error')
            OR provider='apple_books'
          )
          AND candidate_id IN (
            SELECT id FROM candidates WHERE status!='rejected'
          )"""
    ).rowcount
    con.execute(
        """UPDATE candidate_quality
        SET metadata_checked_at=NULL,
            metadata_retry_status='',
            updated_at=CURRENT_TIMESTAMP
        WHERE metadata_checked_at IS NOT NULL
          AND metadata_retry_status IN ('google_books_transient', 'google_books_error')
          AND candidate_id IN (
            SELECT id FROM candidates WHERE status!='rejected'
          )"""
    )
    requeued_quarantines = con.execute(
        """UPDATE candidate_quality
        SET quality_status='pending',
            metadata_retry_status='',
            updated_at=CURRENT_TIMESTAMP
        WHERE quality_status='quarantine'
          AND metadata_retry_status IN ('google_books_transient', 'google_books_error')
          AND (
            flags_json LIKE '%catalog_provider_unavailable%'
            OR flags_json LIKE '%catalog_provider_rate_limited%'
          )
          AND candidate_id IN (
            SELECT id FROM candidates WHERE status!='rejected'
          )"""
    ).rowcount
    con.execute(
        """UPDATE read_metadata
        SET metadata_checked_at=NULL
        WHERE metadata_checked_at IS NOT NULL
          AND (
            description=''
            OR cover_url='' OR cover_url LIKE '%/b/isbn/%'
            OR cover_url LIKE 'https://placehold.co/%'
            OR release_date=''
            OR CASE WHEN json_valid(genres) THEN json_array_length(genres) ELSE 0 END=0
          )
          AND EXISTS (
            SELECT 1
            FROM json_each(
              CASE
                WHEN json_valid(metadata_provenance)
                  AND json_type(metadata_provenance, '$.last_attempt.fetch_trace')='array'
                THEN json_extract(metadata_provenance, '$.last_attempt.fetch_trace')
                WHEN json_valid(metadata_provenance)
                  AND json_type(metadata_provenance, '$.fetch_trace')='array'
                THEN json_extract(metadata_provenance, '$.fetch_trace')
                ELSE '[]'
              END
            )
            WHERE json_extract(value, '$.provider')='google_books'
              AND (
                json_extract(value, '$.status') IN (
                  'credential_error',
                  'rate_limited',
                  'server_error',
                  'request_error',
                  'timeout',
                  'provider_unavailable'
                )
                OR json_extract(value, '$.http_status') IN (400, 401, 403, 408, 429)
                OR (
                  json_type(value, '$.http_status')='integer'
                  AND json_extract(value, '$.http_status')>=500
                )
              )
          )"""
    )
    return bool(requeued_fallbacks or requeued_quarantines)


def _queue_google_books_metadata_recovery(*, requeued_quality: bool) -> dict[str, str | int | None]:
    job_ids: dict[str, str | int | None] = {
        "metadata": enqueue_job("metadata", dedupe=True),
        "read_metadata": enqueue_job("read_metadata", dedupe=True),
    }
    if requeued_quality:
        _set_quality_recovery_settings(**{QUALITY_RECOVERY_CHAIN_DEFERRED_UNTIL_KEY: ""})
        recovery_job_id = _enqueue_candidate_quality_followup() or enqueue_job(
            "candidate_quality_recovery", dedupe=True
        )
        job_ids["candidate_quality_recovery"] = recovery_job_id
    return job_ids


@app.put("/api/settings/google-books")
async def update_google_books_settings(payload: GoogleBooksKeyIn):
    current, unreadable = _load_private_settings()
    submitted_new_key = False
    should_write_key = True
    validation: dict[str, str] | None = None
    if payload.clear:
        api_key = ""
    elif payload.api_key is None or not payload.api_key.strip():
        api_key = current.get("association_google_books_api_key", "")
        if "association_google_books_api_key" in unreadable:
            should_write_key = False
    else:
        api_key = payload.api_key.strip()
        submitted_new_key = True
        try:
            validation = await validate_google_books_api_key(api_key)
        except ValueError as exc:
            raise HTTPException(400, safe_error_message(exc)) from exc
    requeued_quality = False
    if should_write_key or submitted_new_key:
        with transaction() as con:
            if should_write_key:
                upsert_setting(
                    "association_google_books_api_key", api_key, connection=con
                )
            if submitted_new_key:
                requeued_quality = _clear_google_books_metadata_lockouts(con)
    job_ids = (
        _queue_google_books_metadata_recovery(requeued_quality=requeued_quality)
        if submitted_new_key
        else {}
    )
    return {
        "saved": True,
        "google_books_api_key_set": bool(api_key),
        **({"job_ids": job_ids} if job_ids else {}),
        **(
            {
                "validation_status": validation["status"],
                **(
                    {"validation_warning": validation["warning"]}
                    if validation.get("warning")
                    else {}
                ),
            }
            if validation
            else {}
        ),
    }


def _resolve_profile_stored_mode(private: Mapping[str, Any]) -> tuple[str, bool]:
    if "llm_rerank_mode" in private:
        raw_mode = str(private.get("llm_rerank_mode") or "").strip()
        if not raw_mode:
            return "", True
        return llm_reranker.read_stored_llm_rerank_mode(
            raw_mode, fallback="cloud"
        )
    has_any_llm_row = any(
        key in private and str(private.get(key) or "").strip() != ""
        for key in (
            "llm_rerank_enabled",
            "llm_rerank_provider",
            "llm_rerank_api_url",
            "llm_rerank_model",
            "llm_rerank_api_key",
        )
    )
    if has_any_llm_row:
        return llm_reranker.infer_legacy_llm_rerank_mode(private, fallback="cloud")
    env_mode_raw = str(settings.llm_rerank_mode or "").strip()
    if env_mode_raw:
        return llm_reranker.read_stored_llm_rerank_mode(
            env_mode_raw, fallback="cloud"
        )
    return "", True


def _saved_llm_target_matches(
    current: dict,
    *,
    target_url: str,
    provider: str | None,
    mode: str | None = None,
) -> bool:
    """Return True only when target_url, provider, and mode match the saved target.

    Note: legacy rows storing a blank `llm_rerank_api_url` alongside a stored key
    have `saved_origin == ""`, so enabled saves require providing a fresh API key
    rather than implicitly binding the legacy key to `settings.llm_rerank_api_url`.
    Likewise, saving with reranking disabled and a blank URL passes `target_url=""`,
    which returns False and drops any stored key instead of leaving an unbound secret.
    """
    saved_mode_raw, saved_mode_valid = _resolve_profile_stored_mode(current)
    if not saved_mode_valid:
        return False
    saved_mode = llm_reranker.effective_llm_rerank_mode(saved_mode_raw)
    saved_adapter = llm_reranker.get_llm_reranker_adapter(saved_mode)
    stored_key = current.get("llm_rerank_api_key", "").strip()
    if "llm_rerank_api_url" in current:
        saved_url = current["llm_rerank_api_url"].strip()
        if not saved_url and not stored_key and saved_mode == "ollama":
            saved_url = saved_adapter.resolve_default_url("")
    else:
        saved_url = saved_adapter.resolve_default_url(
            settings.llm_rerank_api_url.strip(),
            allow_cloud_default_replacement=True,
        )
    saved_provider = saved_adapter.resolve_provider_id(
        current.get("llm_rerank_provider", "")
    ).lower()
    req_mode = (
        saved_mode
        if mode is None
        else llm_reranker.effective_llm_rerank_mode(mode)
    )
    req_adapter = llm_reranker.get_llm_reranker_adapter(req_mode)
    req_provider = (
        saved_provider
        if provider is None
        else req_adapter.resolve_provider_id(provider).lower()
    )
    saved_origin = llm_reranker.normalized_llm_origin(saved_url, saved_mode)
    target_origin = llm_reranker.normalized_llm_origin(target_url, req_mode)
    return (
        bool(target_origin)
        and target_origin == saved_origin
        and llm_reranker.canonical_llm_url(target_url, req_mode)
        == llm_reranker.canonical_llm_url(saved_url, saved_mode)
        and req_provider == saved_provider
        and req_mode == saved_mode
    )


@app.get("/api/settings/llm-rerank")
def get_llm_rerank_settings():
    return safe_llm_rerank_settings()


@app.get("/api/settings/llm-rerank/compatibility")
def get_llm_rerank_compatibility(
    mode: str | None = None,
    api_url: str | None = None,
):
    current = private_settings()
    effective = effective_llm_rerank_settings(private=current)
    fallback_mode = llm_reranker.effective_llm_rerank_mode(effective.get("mode", ""))
    raw_mode = fallback_mode if mode is None else (mode.strip() or fallback_mode)
    try:
        resolved_mode = llm_reranker.normalize_llm_rerank_mode(
            raw_mode, allow_blank=False
        )
    except ValueError as exc:
        raise HTTPException(
            400,
            "Unsupported LLM reranker mode; expected cloud, ollama, or openai-compatible",
        ) from exc
    target_url = (
        effective["api_url"]
        if api_url is None
        else api_url.strip()
    )
    same_target = (mode is None and api_url is None) or _saved_llm_target_matches(
        current,
        target_url=target_url,
        provider=None,
        mode=resolved_mode,
    )
    target_key = effective["api_key"] if same_target else ""
    return llm_reranker.check_llm_rerank_offline_compatibility(
        mode=resolved_mode,
        api_url=target_url,
        api_key=target_key,
    )


@app.put("/api/settings/llm-rerank")
def update_llm_rerank_settings(payload: LLMRerankSettingsIn):
    current, unreadable = _load_private_settings()
    current_effective = effective_llm_rerank_settings(private=current)
    stored_mode_raw, stored_mode_valid = _resolve_profile_stored_mode(current)
    stored_key = current.get("llm_rerank_api_key", "").strip()
    env_key = settings.llm_rerank_api_key.strip()
    provided_key = "" if payload.clear_api_key else (payload.api_key or "").strip()
    saved_mode = current_effective.get("mode", "")
    provider_hint = payload.provider.strip().lower()
    try:
        if payload.mode is None:
            if provider_hint in {"ollama", "openai-compatible"}:
                effective_mode = provider_hint
            else:
                effective_mode = saved_mode
        else:
            norm_payload_mode = llm_reranker.normalize_llm_rerank_mode(
                payload.mode, allow_blank=True
            )
            if not norm_payload_mode and provider_hint in {
                "ollama",
                "openai-compatible",
            }:
                effective_mode = provider_hint
            else:
                effective_mode = norm_payload_mode
    except ValueError as exc:
        raise HTTPException(
            400, llm_reranker.sanitize_llm_error(exc, api_key=provided_key)
        ) from exc

    active_mode = llm_reranker.effective_llm_rerank_mode(effective_mode)
    adapter = llm_reranker.get_llm_reranker_adapter(active_mode)
    raw_req_url = payload.api_url.strip()
    if provided_key and not raw_req_url and effective_mode != "ollama":
        raise HTTPException(
            400, "LLM API URL is required when providing an API key"
        )
    req_url = (
        adapter.resolve_default_url(raw_req_url)
        if effective_mode == "ollama" and (payload.enabled or provided_key)
        else raw_req_url
    )
    effective_url = req_url or adapter.resolve_default_url(
        settings.llm_rerank_api_url,
        allow_cloud_default_replacement=(effective_mode == "ollama"),
    )
    effective_model = payload.model.strip() or settings.llm_rerank_model

    if (
        not stored_mode_valid
        and stored_key
        and not payload.clear_api_key
        and not provided_key
        and (payload.enabled or bool(raw_req_url))
    ):
        raise HTTPException(
            400,
            "Stored LLM API key is quarantined due to an unrecognized mode; provide a new API key or clear the saved key",
        )

    same_saved_target = _saved_llm_target_matches(
        current,
        target_url=req_url if (not payload.enabled and not req_url) else effective_url,
        provider=payload.provider,
        mode=effective_mode if payload.mode is not None or provider_hint in {"ollama", "openai-compatible"} else None,
    )

    if payload.clear_api_key:
        profile_api_key = ""
        effective_key = ""
    elif provided_key:
        profile_api_key = provided_key
        effective_key = provided_key
    elif same_saved_target:
        profile_api_key = stored_key
        _, effective_key = resolve_llm_rerank_credentials(
            effective_url,
            profile_api_key,
            mode=effective_mode,
            has_profile_key_row=(
                "llm_rerank_api_key" in current
                or "llm_rerank_api_key" in unreadable
            ),
            mode_valid=stored_mode_valid,
        )
    else:
        profile_api_key = ""
        effective_key = ""

    has_key_for_url = (
        (not effective_mode or adapter.requires_api_key)
        if not effective_mode
        else (adapter.requires_api_key or bool(effective_key or provided_key))
    )
    try:
        payload.validate_values(
            mode_override=effective_mode,
            has_api_key=bool(effective_key or provided_key),
        )
        if payload.enabled and effective_url:
            llm_reranker.validate_llm_api_url(
                effective_url,
                mode=effective_mode,
                has_api_key=has_key_for_url,
            )
    except ValueError as exc:
        raise HTTPException(
            400,
            llm_reranker.sanitize_llm_error(
                exc, api_key=effective_key or provided_key
            ),
        ) from exc

    if payload.enabled and not effective_key:
        if not same_saved_target and not payload.clear_api_key and stored_key:
            raise HTTPException(
                400,
                "Provide a new API key when changing the LLM API URL, provider, or mode",
            )
        if adapter.requires_api_key:
            if is_custom_llm_endpoint(effective_url, mode=active_mode):
                raise HTTPException(
                    400,
                    "A profile API key is required for custom LLM endpoint URLs",
                )
            if not same_saved_target and not payload.clear_api_key and env_key:
                raise HTTPException(
                    400,
                    "Provide a new API key when changing the LLM API URL, provider, or mode",
                )
            raise HTTPException(
                400, "An API key is required when LLM reranking is enabled"
            )

    resolved_provider = adapter.resolve_provider_id(payload.provider)
    llm_changed = (
        not current_effective["enabled"]
        or llm_reranker.canonical_llm_url(effective_url, active_mode)
        != llm_reranker.canonical_llm_url(
            current_effective["api_url"],
            llm_reranker.effective_llm_rerank_mode(
                current_effective.get("mode", "")
            ),
        )
        or effective_model != current_effective["model"]
        or effective_key != current_effective["api_key"]
        or resolved_provider.lower()
        != current_effective.get("provider", "").strip().lower()
        or active_mode
        != llm_reranker.effective_llm_rerank_mode(
            current_effective.get("mode", "")
        )
    )
    checked = False
    if payload.enabled and llm_changed:
        try:
            llm_reranker.probe_llm_reranker(
                api_url=effective_url,
                api_key=effective_key,
                model=effective_model,
                mode=effective_mode,
            )
            checked = True
        except ValueError as exc:
            raise HTTPException(
                400, llm_reranker.sanitize_llm_error(exc, api_key=effective_key)
            ) from exc
        except Exception as exc:
            err = llm_reranker.sanitize_llm_error(exc, api_key=effective_key)
            raise HTTPException(502, f"LLM connection check failed: {err}") from exc

    compat = llm_reranker.check_llm_rerank_offline_compatibility(
        mode=active_mode,
        api_url=effective_url,
        api_key=effective_key,
    )
    persist_key_row = (
        payload.clear_api_key
        or bool(provided_key)
        or "llm_rerank_api_key" in current
    )
    values = {
        "llm_rerank_enabled": "1" if payload.enabled else "0",
        "llm_rerank_mode": effective_mode,
        "llm_rerank_provider": resolved_provider,
        "llm_rerank_api_url": req_url,
        "llm_rerank_model": payload.model.strip(),
    }
    if persist_key_row:
        values["llm_rerank_api_key"] = profile_api_key
    now_iso = datetime.now(UTC).isoformat(timespec="seconds")
    status_updates: dict[str, str] = {}
    if checked:
        status_updates = {
            "llm_rerank_last_status": "succeeded",
            "llm_rerank_last_attempt_at": now_iso,
            "llm_rerank_last_success_at": now_iso,
            "llm_rerank_last_error": "",
        }
    elif not payload.enabled:
        status_updates = {
            "llm_rerank_last_status": "",
            "llm_rerank_last_error": "",
        }

    untouched_llm_secrets = (
        []
        if (payload.clear_api_key or bool(provided_key))
        else ["llm_rerank_api_key"]
    )
    to_write = filter_untouched_unreadable_writes(
        {**values, **status_updates}, unreadable, untouched_llm_secrets
    )
    upsert_settings(to_write)
    if llm_changed or not payload.enabled:
        llm_reranker.clear_llm_rerank_state()
    else:
        clear_llm_rerank_cache(current_profile_id() or "legacy")
    return {
        "saved": True,
        "checked": checked,
        "llm_rerank": safe_llm_rerank_settings(),
        "health": {
            "ok": True,
            "checked": checked,
            "mode": active_mode,
            "model": effective_model,
            "offline_compatible": compat["offline_compatible"],
        },
    }


def _run_test_llm_rerank_settings(
    payload: LLMRerankTestIn,
    *,
    default_use_saved_key: bool | None = None,
    default_missing_mode: str | None = None,
):
    current, unreadable = _load_private_settings()
    current_effective = effective_llm_rerank_settings(private=current)
    _stored_mode_raw, stored_mode_valid = _resolve_profile_stored_mode(current)
    stored_key = current.get("llm_rerank_api_key", "").strip()
    env_key = settings.llm_rerank_api_key.strip()
    provided_key = "" if payload.clear_api_key else (payload.api_key or "").strip()
    effective_use_saved_key = (
        payload.use_saved_key
        if "use_saved_key" in payload.model_fields_set
        else default_use_saved_key
    )

    try:
        if payload.mode is None:
            llm_mode = (
                default_missing_mode
                if default_missing_mode is not None
                else current_effective.get("mode", "")
            )
        else:
            llm_mode = llm_reranker.normalize_llm_rerank_mode(
                payload.mode, allow_blank=True
            )
            if not llm_mode and default_missing_mode is not None:
                llm_mode = default_missing_mode
    except ValueError as exc:
        raise HTTPException(
            400, llm_reranker.sanitize_llm_error(exc, api_key=provided_key)
        ) from exc

    active_mode = llm_reranker.effective_llm_rerank_mode(llm_mode)
    adapter = llm_reranker.get_llm_reranker_adapter(active_mode)
    saved_url = (
        current["llm_rerank_api_url"].strip()
        if "llm_rerank_api_url" in current
        else settings.llm_rerank_api_url.strip()
    )
    req_url = payload.api_url.strip()
    if req_url:
        api_url = req_url
    elif llm_mode == "ollama":
        if (
            llm_reranker.effective_llm_rerank_mode(current_effective.get("mode", ""))
            == "ollama"
            and saved_url
        ):
            api_url = saved_url
        else:
            api_url = adapter.resolve_default_url("")
    elif (
        payload.mode is None
        or active_mode
        == llm_reranker.effective_llm_rerank_mode(current_effective.get("mode", ""))
    ):
        api_url = saved_url
    else:
        api_url = adapter.resolve_default_url("")

    model = payload.model.strip() or (
        current_effective["model"] if default_missing_mode is None else ""
    )
    same_saved_target = _saved_llm_target_matches(
        current,
        target_url=api_url,
        provider=payload.provider,
        mode=llm_mode if payload.mode is not None or default_missing_mode is not None else None,
    )
    has_profile_key_row = (
        "llm_rerank_api_key" in current or "llm_rerank_api_key" in unreadable
    )

    if payload.clear_api_key:
        api_key = ""
    elif provided_key:
        api_key = provided_key
    elif effective_use_saved_key is False:
        api_key = ""
    elif effective_use_saved_key is True:
        if not same_saved_target:
            raise HTTPException(
                400,
                "Provide an API key when testing a different LLM API URL, provider, or mode",
            )
        _, api_key = resolve_llm_rerank_credentials(
            api_url,
            stored_key,
            mode=llm_mode,
            has_profile_key_row=has_profile_key_row,
            mode_valid=stored_mode_valid,
        )
        if not api_key:
            raise HTTPException(
                400, "No saved API key is available for this LLM endpoint"
            )
    elif same_saved_target:
        _, api_key = resolve_llm_rerank_credentials(
            api_url,
            stored_key,
            mode=llm_mode,
            has_profile_key_row=has_profile_key_row,
            mode_valid=stored_mode_valid,
        )
    else:
        api_key = ""

    has_key_for_url = (
        True
        if not llm_mode
        else (adapter.requires_api_key or bool(api_key or provided_key))
    )
    try:
        payload.validate_values(
            mode_override=llm_mode,
            has_api_key=bool(api_key or provided_key),
        )
        if not api_url or not model:
            raise ValueError("Testing LLM reranking requires both an API URL and a model")
        normalized_url = llm_reranker.validate_llm_api_url(
            api_url,
            mode=llm_mode,
            has_api_key=has_key_for_url,
        )
        if not api_key:
            if (
                effective_use_saved_key is not False
                and not same_saved_target
                and not payload.clear_api_key
                and (stored_key or env_key)
            ):
                raise ValueError(
                    "Provide an API key when testing a different LLM API URL, provider, or mode"
                )
            if not llm_mode or adapter.requires_api_key:
                raise ValueError("An API key is required to test the LLM reranker")
    except ValueError as exc:
        raise HTTPException(
            400, llm_reranker.sanitize_llm_error(exc, api_key=api_key or provided_key)
        ) from exc

    matches_saved = (
        same_saved_target
        and llm_reranker.canonical_llm_url(normalized_url, active_mode)
        == llm_reranker.canonical_llm_url(
            current_effective["api_url"],
            llm_reranker.effective_llm_rerank_mode(
                current_effective.get("mode", "")
            ),
        )
        and model == current_effective["model"]
        and api_key == current_effective["api_key"]
    )
    profile_key = llm_reranker.current_llm_profile_key()
    try:
        result = llm_reranker.probe_llm_reranker(
            api_url=normalized_url,
            api_key=api_key,
            model=model,
            mode=llm_mode,
        )
    except ValueError as exc:
        raise HTTPException(
            400, llm_reranker.sanitize_llm_error(exc, api_key=api_key)
        ) from exc
    except Exception as exc:
        err = llm_reranker.sanitize_llm_error(exc, api_key=api_key)
        if matches_saved:
            _persist_llm_rerank_status(status="failed", error=err)
        if matches_saved and current_effective["enabled"]:
            llm_reranker.trip_circuit_breaker(
                profile_key,
                api_url=normalized_url,
                api_key=api_key,
                model=model,
                error=err,
                mode=llm_mode,
            )
        raise HTTPException(502, f"LLM connection test failed: {err}") from exc

    if matches_saved:
        _persist_llm_rerank_status(status="succeeded", error="")
        llm_reranker.clear_circuit_breaker(profile_key)
    compat = llm_reranker.check_llm_rerank_offline_compatibility(
        mode=active_mode,
        api_url=normalized_url,
        api_key=api_key,
    )
    return {
        **result,
        "mode": active_mode,
        "offline_compatible": compat["offline_compatible"],
        "llm_rerank": safe_llm_rerank_settings(),
    }


@app.post("/api/settings/llm-rerank/test")
def test_llm_rerank_settings(payload: LLMRerankTestIn = LLMRerankTestIn()):
    return _run_test_llm_rerank_settings(payload, default_use_saved_key=None)


@app.post("/api/llm/test")
def test_llm_endpoint_alias(payload: LLMRerankTestIn = LLMRerankTestIn()):
    return _run_test_llm_rerank_settings(
        payload,
        default_use_saved_key=False,
        default_missing_mode="ollama",
    )


_MODELS_DEV_CACHE: dict[str, object] = {"expires_at": 0.0, "providers": []}
_KNOWN_LLM_CHAT_URLS = {
    "openai": "https://api.openai.com/v1/chat/completions",
    "google": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
    "anthropic": "https://api.anthropic.com/v1/chat/completions",
    "groq": "https://api.groq.com/openai/v1/chat/completions",
    "mistral": "https://api.mistral.ai/v1/chat/completions",
    "xai": "https://api.x.ai/v1/chat/completions",
    "deepseek": "https://api.deepseek.com/v1/chat/completions",
    "openrouter": "https://openrouter.ai/api/v1/chat/completions",
    "togetherai": "https://api.together.xyz/v1/chat/completions",
    "fireworks-ai": "https://api.fireworks.ai/inference/v1/chat/completions",
}


def _normalize_models_dev_catalog(raw: dict) -> list[dict]:
    providers: list[dict] = []
    for provider_id, entry in (raw or {}).items():
        if not isinstance(entry, dict):
            continue
        raw_models = entry.get("models")
        if not isinstance(raw_models, dict) or not raw_models:
            continue
        models = []
        for model_id, meta in raw_models.items():
            if not isinstance(meta, dict):
                continue
            resolved_id = str(meta.get("id") or model_id).strip()
            if not resolved_id:
                continue
            models.append(
                {
                    "id": resolved_id,
                    "name": str(meta.get("name") or resolved_id).strip(),
                }
            )
        if not models:
            continue
        models.sort(key=lambda item: item["name"].casefold())
        raw_api = str(entry.get("api") or "").strip().rstrip("/")
        if raw_api and not raw_api.endswith("/chat/completions"):
            if raw_api.endswith(("/v1", "/openai")):
                raw_api = f"{raw_api}/chat/completions"
        api_url = _KNOWN_LLM_CHAT_URLS.get(provider_id) or raw_api
        providers.append(
            {
                "id": str(provider_id),
                "name": str(entry.get("name") or provider_id).strip(),
                "api": api_url,
                "npm": str(entry.get("npm") or "").strip(),
                "models": models,
            }
        )
    providers.sort(key=lambda item: item["name"].casefold())
    return providers


async def _resolve_llm_models_response(
    *,
    mode: str,
    api_url: str = "",
    api_key: str = "",
    use_saved_key: bool = False,
) -> dict[str, Any]:
    try:
        adapter = llm_reranker.get_llm_reranker_adapter(
            mode or "cloud", allow_blank=False
        )
    except ValueError as exc:
        raise HTTPException(
            400,
            "Unsupported LLM reranker mode; expected cloud, ollama, or openai-compatible",
        ) from exc
    resolved_mode = adapter.mode

    if adapter.supports_local_model_discovery:
        current = private_settings()
        existing = effective_llm_rerank_settings(private=current)
        _stored_mode_raw, stored_mode_valid = _resolve_profile_stored_mode(current)
        stored_key = current.get("llm_rerank_api_key", "").strip()
        target_url = api_url.strip()
        if not target_url:
            if (
                llm_reranker.effective_llm_rerank_mode(existing.get("mode", ""))
                == resolved_mode
                and existing["api_url"].strip()
            ):
                target_url = existing["api_url"].strip()
            else:
                target_url = adapter.resolve_default_url("")

        supplied_key = api_key.strip()
        if supplied_key:
            resolved_key = supplied_key
        elif use_saved_key:
            same_target = _saved_llm_target_matches(
                current,
                target_url=target_url,
                provider=None,
                mode=resolved_mode,
            )
            if not same_target:
                raise HTTPException(
                    400,
                    "Saved LLM API key can only be reused when the mode and endpoint origin match the saved settings",
                )
            _, resolved_key = resolve_llm_rerank_credentials(
                target_url,
                stored_key,
                mode=resolved_mode,
                has_profile_key_row=("llm_rerank_api_key" in current),
                mode_valid=stored_mode_valid,
            )
            if not resolved_key:
                raise HTTPException(
                    400, "No saved API key is available for this LLM endpoint"
                )
        else:
            resolved_key = ""

        compat = llm_reranker.check_llm_rerank_offline_compatibility(
            mode=resolved_mode,
            api_url=target_url,
            api_key=resolved_key,
        )
        try:
            models = await asyncio.to_thread(
                llm_reranker.discover_local_llm_models,
                mode=resolved_mode,
                api_url=target_url,
                api_key=resolved_key,
            )
        except ResponseBoundsError as exc:
            raise HTTPException(
                502,
                f"Unable to fetch models from {resolved_mode} endpoint: {llm_reranker.sanitize_llm_error(exc, api_key=resolved_key)}",
            ) from exc
        except ValueError as exc:
            raise HTTPException(
                400, llm_reranker.sanitize_llm_error(exc, api_key=resolved_key)
            ) from exc
        except Exception as exc:
            raise HTTPException(
                502,
                f"Unable to fetch models from {resolved_mode} endpoint: {llm_reranker.sanitize_llm_error(exc, api_key=resolved_key)}",
            ) from exc
        return {
            "mode": resolved_mode,
            "api_url": target_url,
            "offline_compatible": compat["offline_compatible"],
            "models": models,
        }

    now = time.monotonic()
    cached = _MODELS_DEV_CACHE.get("providers") or []
    raw_expires_at = _MODELS_DEV_CACHE.get("expires_at")
    expires_at = float(raw_expires_at) if isinstance(raw_expires_at, (int, float, str)) else 0.0
    if cached and now < expires_at:
        return {"providers": cached, "cached": True}
    try:
        async with httpx.AsyncClient(
            timeout=12.0,
            follow_redirects=False,
            trust_env=False,
        ) as client:
            _resp, raw_catalog = await stream_json_async(
                client,
                "GET",
                "https://models.dev/api.json",
                max_bytes=settings.models_dev_max_bytes,
                size_error="models.dev catalog response is too large",
            )
        if not isinstance(raw_catalog, dict):
            raise ValueError("models.dev catalog must be a JSON object")
        providers = _normalize_models_dev_catalog(raw_catalog)
        _MODELS_DEV_CACHE["providers"] = providers
        _MODELS_DEV_CACHE["expires_at"] = now + 3600.0
        return {"providers": providers, "cached": False}
    except Exception as exc:
        if cached:
            return {"providers": cached, "cached": True, "stale": True}
        raise HTTPException(
            502, f"Unable to fetch models.dev catalog: {safe_error_message(exc)}"
        ) from exc


@app.get("/api/llm/models")
async def llm_models_catalog(
    mode: str = "cloud",
    api_url: str = "",
):
    """Return discovered local LLM models or the cached models.dev provider catalog.

    Refreshes connect directly with ``follow_redirects=False`` and
    ``trust_env=False`` (matching public source and catalog fetches so ambient
    ``HTTP_PROXY``/``HTTPS_PROXY``/``ALL_PROXY`` and ``SSL_CERT_*`` variables
    are ignored). Deployments that require an outbound HTTP proxy receive HTTP
    502 here and should configure the LLM reranker endpoint URL and model ID
    directly in Settings.
    """

    return await _resolve_llm_models_response(
        mode=mode,
        api_url=api_url,
        use_saved_key=False,
    )


@app.post("/api/llm/models")
async def discover_llm_models(payload: LLMModelsDiscoverIn):
    raw_mode = "cloud" if payload.mode is None else (payload.mode.strip() or "cloud")
    return await _resolve_llm_models_response(
        mode=raw_mode,
        api_url=payload.api_url,
        api_key=(payload.api_key or "").strip(),
        use_saved_key=payload.use_saved_key,
    )


async def _resolve_embedding_models_response(
    *,
    backend: str,
    url: str = "",
    api_key: str = "",
    use_saved_key: bool = False,
) -> dict[str, Any]:
    resolved_backend = str(backend or "").strip().lower()
    if resolved_backend not in SUPPORTED_EMBEDDING_BACKENDS:
        raise HTTPException(
            400,
            "Unsupported embedding backend; expected local, fastembed, ollama, or openai-compatible",
        )
    if resolved_backend == "local":
        return {
            "backend": "local",
            "url": "",
            "models": [{"id": "hashing-768", "name": "hashing-768"}],
        }
    if resolved_backend == "fastembed":
        return {
            "backend": "fastembed",
            "url": "",
            "models": [dict(entry) for entry in FASTEMBED_MODEL_PRESETS],
        }

    current = await asyncio.to_thread(private_settings)
    stored_backend = str(
        current.get("embedding_backend") or settings.embedding_backend
    ).strip().lower()
    stored_url = str(current.get("embedding_url") or "").strip()
    target_url = str(url or "").strip()
    if not target_url:
        if stored_backend == resolved_backend and stored_url:
            target_url = stored_url
        elif resolved_backend == "ollama":
            target_url = (
                str(settings.embedding_url or "http://ollama:11434").strip()
                or "http://ollama:11434"
            )
    if not target_url:
        raise HTTPException(
            400, "Remote embedding providers require an endpoint URL"
        )

    supplied_key = str(api_key or "").strip()
    if supplied_key:
        resolved_key = supplied_key
    elif use_saved_key:
        if not _saved_embedding_target_matches(
            current,
            target_backend=resolved_backend,
            target_url=target_url,
        ):
            raise HTTPException(
                400,
                "Saved embedding API key can only be reused when the backend and endpoint origin match the saved settings",
            )
        resolved_key = _resolve_saved_embedding_api_key(
            current,
            target_backend=resolved_backend,
            target_url=target_url,
        )
        if not resolved_key:
            raise HTTPException(
                400, "No saved API key is available for this embedding endpoint"
            )
    else:
        resolved_key = ""

    try:
        parsed = urlparse(target_url)
        if parsed.scheme not in {"http", "https"}:
            raise ValueError("embedding URL must use HTTP or HTTPS")
        if (
            not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError(
                "embedding URL cannot contain credentials, query parameters, or fragments"
            )
        await asyncio.to_thread(_validate_embedding_service_url, target_url)
    except ValueError as exc:
        raise HTTPException(
            400,
            sanitize_embedding_error(exc, api_key=resolved_key or supplied_key),
        ) from exc

    try:
        models = await discover_embedding_models(
            backend=resolved_backend,
            url=target_url,
            api_key=resolved_key,
        )
    except ResponseBoundsError as exc:
        raise HTTPException(
            502,
            f"Unable to fetch models from {resolved_backend} endpoint: {sanitize_embedding_error(exc, api_key=resolved_key)}",
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            400, sanitize_embedding_error(exc, api_key=resolved_key)
        ) from exc
    except Exception as exc:
        raise HTTPException(
            502,
            f"Unable to fetch models from {resolved_backend} endpoint: {sanitize_embedding_error(exc, api_key=resolved_key)}",
        ) from exc

    return {
        "backend": resolved_backend,
        "url": target_url,
        "models": models,
    }


@app.get("/api/embeddings/models")
async def embedding_models_catalog(
    backend: str = "ollama",
    url: str = "",
):
    """Return presets for in-process embedding backends or discover remote models without saved credentials."""
    return await _resolve_embedding_models_response(
        backend=backend,
        url=url,
        use_saved_key=False,
    )


@app.post("/api/embeddings/models")
async def discover_embedding_models_route(payload: EmbeddingModelsDiscoverIn):
    raw_backend = (
        "ollama"
        if payload.backend is None
        else (payload.backend.strip() or "ollama")
    )
    return await _resolve_embedding_models_response(
        backend=raw_backend,
        url=payload.url,
        api_key=(payload.api_key or "").strip(),
        use_saved_key=payload.use_saved_key,
    )


async def _run_test_embedding_settings(
    payload: EmbeddingTestIn,
    *,
    default_use_saved_key: bool | None,
) -> dict[str, Any]:
    current = await asyncio.to_thread(private_settings)
    stored_backend = (
        str(current.get("embedding_backend") or settings.embedding_backend)
        .strip()
        .lower()
        or "local"
    )
    raw_backend = (
        stored_backend
        if payload.backend is None or not payload.backend.strip()
        else payload.backend.strip().lower()
    )
    if raw_backend not in SUPPORTED_EMBEDDING_BACKENDS:
        raise HTTPException(400, "Unsupported embedding backend")

    raw_url = str(payload.url or "").strip()
    if raw_backend in IN_PROCESS_EMBEDDING_BACKENDS:
        effective_url = ""
    elif raw_url:
        effective_url = raw_url
    else:
        stored_url = str(current.get("embedding_url") or "").strip()
        if stored_backend == raw_backend and stored_url:
            effective_url = stored_url
        elif raw_backend == "ollama":
            effective_url = (
                str(settings.embedding_url or "http://ollama:11434").strip()
                or "http://ollama:11434"
            )
        else:
            effective_url = ""

    raw_model = str(payload.model or "").strip()
    if raw_backend == "local":
        resolved_model = "hashing-768"
    elif raw_model:
        _, resolved_model = resolve_embedding_target(raw_backend, raw_model)
    elif stored_backend == raw_backend and current.get("embedding_model"):
        _, resolved_model = resolve_embedding_target(
            raw_backend, current.get("embedding_model")
        )
    else:
        _, resolved_model = resolve_embedding_target(raw_backend, "")

    provided_key = (
        "" if payload.clear_api_key else str(payload.api_key or "").strip()
    )
    effective_use_saved_key = (
        default_use_saved_key
        if payload.use_saved_key is None
        else payload.use_saved_key
    )
    same_saved_target = _saved_embedding_target_matches(
        current,
        target_backend=raw_backend,
        target_url=effective_url,
    )
    if payload.clear_api_key:
        resolved_key = ""
    elif provided_key:
        resolved_key = provided_key
    elif effective_use_saved_key is True:
        if not same_saved_target:
            raise HTTPException(
                400,
                "Saved embedding API key can only be reused when the backend and endpoint origin match the saved settings",
            )
        resolved_key = _resolve_saved_embedding_api_key(
            current,
            target_backend=raw_backend,
            target_url=effective_url,
        )
        if not resolved_key:
            raise HTTPException(
                400, "No saved API key is available for this embedding endpoint"
            )
    elif effective_use_saved_key is None and same_saved_target:
        resolved_key = _resolve_saved_embedding_api_key(
            current,
            target_backend=raw_backend,
            target_url=effective_url,
        )
    else:
        resolved_key = ""

    try:
        await asyncio.to_thread(
            lambda: EngineSettings(
                embedding_backend=raw_backend,
                embedding_model=resolved_model,
                embedding_url=effective_url,
                embedding_api_key=resolved_key,
            ).validate_values(
                validate_embedding=True,
                validate_librarr=False,
                check_embedding_host=raw_backend in {"ollama", "openai-compatible"},
                check_librarr_host=False,
            )
        )
    except ValueError as exc:
        raise HTTPException(
            400,
            sanitize_embedding_error(exc, api_key=resolved_key or provided_key),
        ) from exc

    async def _probe_provider():
        embedder = await asyncio.to_thread(
            get_embedder,
            raw_backend,
            resolved_model,
            effective_url,
            resolved_key,
        )
        return embedder, await embedder.health()

    try:
        embedder, health = await asyncio.wait_for(
            _probe_provider(),
            timeout=EMBEDDING_VERIFICATION_TIMEOUT_SECONDS,
        )
    except TimeoutError as exc:
        raise HTTPException(
            502,
            "Embedding connection test failed: verification timed out after 90 seconds",
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            400,
            sanitize_embedding_error(exc, api_key=resolved_key),
        ) from exc
    except Exception as exc:
        raise HTTPException(
            502,
            f"Embedding connection test failed: {sanitize_embedding_error(exc, api_key=resolved_key)}",
        ) from exc

    if not health.get("ok"):
        raise HTTPException(
            502,
            f"Embedding connection test failed: {sanitize_embedding_error(health.get('error', 'unknown error'), api_key=resolved_key)}",
        )

    return {
        "ok": True,
        "checked": True,
        "backend": getattr(embedder, "name", raw_backend),
        "model": getattr(embedder, "model", resolved_model),
        "dimensions": int(health.get("dimensions") or 0),
        "latency_ms": int(health.get("latency_ms") or 0),
    }


@app.post("/api/settings/embeddings/test")
async def test_embedding_settings(payload: EmbeddingTestIn = EmbeddingTestIn()):
    return await _run_test_embedding_settings(
        payload,
        default_use_saved_key=None,
    )


@app.post("/api/embeddings/test")
async def test_embedding_endpoint_alias(
    payload: EmbeddingTestIn = EmbeddingTestIn(),
):
    return await _run_test_embedding_settings(
        payload,
        default_use_saved_key=False,
    )


class LibrarrTestIn(BaseModel):
    url: str | None = Field(default=None, max_length=500)
    api_key: str | None = Field(default=None, max_length=500)
    media_type: str | None = Field(default=None, max_length=32)
    use_saved_key: bool | None = None


@app.post("/api/settings/librarr/test")
async def test_librarr_settings(payload: LibrarrTestIn = LibrarrTestIn()):
    current, _ = await asyncio.to_thread(_load_private_settings)
    raw_url = str(
        payload.url if payload.url is not None else current.get("librarr_url", "")
    ).strip()
    raw_media_type = (
        str(
            payload.media_type
            if payload.media_type is not None
            else current.get("librarr_media_type", "audiobook")
        ).strip()
        or "audiobook"
    )
    if not raw_url:
        raise HTTPException(400, "Enter a Librarr server URL to test.")

    provided_key = str(payload.api_key or "").strip()
    same_saved_target = _saved_librarr_target_matches(current, target_url=raw_url)
    if provided_key:
        resolved_key = provided_key
    elif payload.use_saved_key is False:
        raise HTTPException(400, "Enter a Librarr API key to test this connection.")
    elif same_saved_target:
        resolved_key = str(current.get("librarr_api_key") or "").strip()
        if not resolved_key:
            raise HTTPException(400, "Enter a Librarr API key to test this connection.")
    else:
        if str(current.get("librarr_url") or "").strip():
            raise HTTPException(
                400,
                "Enter a new Librarr API key when changing the server URL.",
            )
        raise HTTPException(400, "Enter a Librarr API key to test this connection.")

    try:
        await asyncio.to_thread(
            lambda: EngineSettings(
                librarr_url=raw_url,
                librarr_api_key=resolved_key,
                librarr_media_type=raw_media_type,
            ).validate_values(
                validate_embedding=False,
                validate_librarr=True,
                check_embedding_host=False,
                check_librarr_host=True,
            )
        )
        media_type = normalize_media_type(raw_media_type)
    except ValueError as exc:
        raise HTTPException(
            400,
            sanitize_librarr_error(exc, api_key=resolved_key or provided_key),
        ) from exc

    try:
        return await librarr_test_connection(
            {
                "librarr_url": raw_url,
                "librarr_api_key": resolved_key,
                "librarr_allowed_hosts": settings.librarr_allowed_hosts,
            },
            media_type=media_type,
        )
    except PermissionError as exc:
        raise HTTPException(
            401,
            sanitize_librarr_error(exc, api_key=resolved_key),
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            400,
            sanitize_librarr_error(exc, api_key=resolved_key),
        ) from exc
    except (httpx.HTTPError, ResponseBoundsError, RuntimeError) as exc:
        raise HTTPException(
            502,
            f"Librarr connection test failed: {sanitize_librarr_error(exc, api_key=resolved_key)}",
        ) from exc


def _validate_source_update_guardrails(source: dict[str, Any] | sqlite3.Row, payload: SourceUpdateIn):
    if source["kind"] in {"builtin", "association"} or source["is_default"]:
        if payload.name is not None:
            raise HTTPException(400, "This source name cannot be changed")
        if payload.url is not None:
            raise HTTPException(400, "This source URL cannot be changed")
        if payload.filters is not None:
            raise HTTPException(
                400,
                "The built-in source cannot be filtered"
                if source["kind"] == "builtin"
                else "This source cannot be filtered",
            )
        if payload.lifecycle is not None:
            raise HTTPException(400, "This source lifecycle cannot be changed")
    if source["kind"] == "pasted":
        if payload.url is not None:
            raise HTTPException(400, "Pasted list URLs cannot be changed")
        if payload.lifecycle is not None:
            raise HTTPException(400, "Pasted list lifecycle cannot be changed")
    if payload.url is not None and source["url"] in DEFAULT_SOURCE_URLS:
        raise HTTPException(400, "Default source URLs cannot be changed")


def _source_integrity_conflict_detail(exc: sqlite3.IntegrityError) -> str:
    detail = str(exc).lower()
    if "sources.name" in detail or detail.endswith(".name") or "(name)" in detail:
        return "A source with that name already exists"
    if "sources.url" in detail or detail.endswith(".url") or "(url)" in detail:
        return "A source with that URL already exists"
    return "Source already exists"


@app.put("/api/sources/{source_id}")
def update_source(source_id: int, payload: SourceUpdateIn):
    initial = row(
        "SELECT id,name,url,enabled,kind,is_default,lifecycle,filters,last_status,last_scanned_at,last_attempted_at "
        "FROM sources WHERE id=?",
        (source_id,),
    )
    if not initial:
        raise HTTPException(404, "Source not found")
    _validate_source_update_guardrails(initial, payload)

    cleaned_name: str | None = None
    if payload.name is not None:
        cleaned_name = payload.name.strip()
        if len(cleaned_name) < 2 or len(cleaned_name) > 100:
            raise HTTPException(400, "Source name must be between 2 and 100 characters")

    normalized_url: str | None = None
    if payload.url is not None:
        raw_url = payload.url.strip()
        if not raw_url or len(raw_url) > 2048:
            raise HTTPException(400, "Invalid public URL")
        _reject_inline_nyt_key(raw_url)
        try:
            validate_public_url(raw_url)
        except ValueError as exc:
            raise HTTPException(400, safe_error_message(exc)) from exc
        try:
            normalized_url = str(_HTTP_URL_ADAPTER.validate_python(raw_url))
        except ValidationError as exc:
            raise HTTPException(400, "Invalid public URL") from exc

    with transaction() as con:
        source = con.execute(
            "SELECT id,name,url,enabled,kind,is_default,lifecycle,filters,last_status,last_scanned_at,last_attempted_at "
            "FROM sources WHERE id=?",
            (source_id,),
        ).fetchone()
        if not source:
            raise HTTPException(404, "Source not found")
        _validate_source_update_guardrails(source, payload)

        updates: list[str] = []
        values: list[object] = []
        url_changed = False
        existing_filters = normalize_source_filters(source["filters"])

        if cleaned_name is not None:
            updates.append("name=?")
            values.append(cleaned_name)
        if normalized_url is not None:
            updates.append("url=?")
            values.append(normalized_url)
            url_changed = normalized_url != source["url"]
        if payload.filters is not None:
            updates.append("filters=?")
            values.append(json.dumps(payload.filters.model_dump()))
        effective_lifecycle = payload.lifecycle or source["lifecycle"]
        lifecycle_changed = (
            payload.lifecycle is not None
            and payload.lifecycle != source["lifecycle"]
        )
        switched_to_completed_one_time = bool(
            lifecycle_changed
            and payload.lifecycle == "one_time"
            and not url_changed
            and payload.filters is None
            and _one_time_source_completed(source)
        )
        if lifecycle_changed:
            updates.append("lifecycle=?")
            values.append(payload.lifecycle)
        if url_changed:
            updates.append("last_scanned_at=NULL")
            updates.append("last_attempted_at=NULL")
            updates.append("last_status=NULL")
        elif (
            source["kind"] != "pasted"
            and effective_lifecycle == "one_time"
            and (
                payload.filters is not None
                or (
                    lifecycle_changed
                    and payload.lifecycle == "one_time"
                    and not switched_to_completed_one_time
                )
            )
        ):
            updates.append("last_scanned_at=NULL")
            updates.append("last_attempted_at=NULL")

        if updates:
            values.append(source_id)
            try:
                con.execute(
                    f"UPDATE sources SET {','.join(updates)} WHERE id=?", values
                )
            except sqlite3.IntegrityError as exc:
                raise HTTPException(
                    409, _source_integrity_conflict_detail(exc)
                ) from exc
            if payload.filters is not None:
                reconcile_hidden_candidates(con)

    filters = (
        payload.filters.model_dump()
        if payload.filters is not None
        else existing_filters
    )
    needs_source_scan = (
        url_changed
        or payload.filters is not None
        or (lifecycle_changed and not switched_to_completed_one_time)
    )
    job_id = None
    if (
        needs_source_scan
        and source["enabled"]
        and source["kind"] not in {"builtin", "association", "pasted"}
    ):
        _bump_source_scan_generation(source_id)
        job_id = enqueue_followup_job(f"source:{source_id}")
        if payload.filters is not None:
            enqueue_followup_job("score")
    elif payload.filters is not None:
        job_id = enqueue_followup_job("score")
    updated_source = row("SELECT * FROM sources WHERE id=?", (source_id,))
    return {
        "id": source_id,
        "name": cleaned_name if cleaned_name is not None else source["name"],
        "url": normalized_url if normalized_url is not None else source["url"],
        "filters": filters,
        "lifecycle": effective_lifecycle,
        "job_id": job_id,
        "source": _serialize_source(updated_source) if updated_source else None,
        "candidate_eligibility": _candidate_eligibility_patches(),
    }


@app.post("/api/sources/{source_id}/refresh")
def refresh_source(source_id: int):
    with transaction() as con:
        source = con.execute(
            "SELECT id,enabled,kind,is_default,lifecycle FROM sources WHERE id=?",
            (source_id,),
        ).fetchone()
        if not source:
            raise HTTPException(404, "Source not found")
        if source["kind"] in {"builtin", "association", "pasted"} or source["is_default"]:
            raise HTTPException(400, "Only web sources can be refreshed")
        if not source["enabled"]:
            raise HTTPException(400, "Enable this source before refreshing it")
        if source["lifecycle"] == "one_time":
            con.execute(
                "UPDATE sources SET last_scanned_at=NULL, last_attempted_at=NULL WHERE id=?",
                (source_id,),
            )
        _reset_source_outage_quarantines(source_id, connection=con)
    _bump_source_scan_generation(source_id)
    job_id = enqueue_followup_job(f"source:{source_id}")
    updated_source = row("SELECT * FROM sources WHERE id=?", (source_id,))
    return {
        "id": source_id,
        "job_id": job_id,
        "source": _serialize_source(updated_source) if updated_source else None,
    }


def _save_digest_settings(updates: dict):
    current, unreadable = _load_private_settings()
    existing = digest_config(current)
    merged = {**existing, **updates}
    if (
        "channels" not in updates
        and "discord_webhook_url" in updates
        and not str(updates.get("discord_webhook_url") or "").strip()
        and "discord" in merged["channels"]
    ):
        merged["channels"] = [ch for ch in merged["channels"] if ch != "discord"]
        if not merged["channels"]:
            merged["enabled"] = False
    if (
        "channels" not in updates
        and "webhook_url" in updates
        and not str(updates.get("webhook_url") or "").strip()
        and "webhook" in merged["channels"]
    ):
        merged["channels"] = [ch for ch in merged["channels"] if ch != "webhook"]
        if not merged["channels"]:
            merged["enabled"] = False
    try:
        validate_digest_config(
            merged,
            previous=existing,
            presets=saved_filter_presets_list(private=current),
        )
    except ValueError as exc:
        raise HTTPException(400, safe_error_message(exc)) from exc
    next_app_url = str(merged["app_url"] or "").strip().rstrip("/")
    prev_app_url = str(existing["app_url"] or "").strip().rstrip("/")
    default_public_url = str(settings.public_url or "").strip().rstrip("/")
    if "digest_app_url_custom" in current:
        prev_custom = str(current["digest_app_url_custom"]) == "1"
    else:
        prev_custom = bool(prev_app_url and prev_app_url not in DEFAULT_DIGEST_APP_URLS)
    if "app_url" in updates and next_app_url != prev_app_url:
        app_url_custom = next_app_url != default_public_url
    else:
        app_url_custom = prev_custom
    storage = {
        "digest_enabled": "1" if merged["enabled"] else "0",
        "digest_channels": ",".join(merged["channels"]),
        "digest_day": str(merged["day"]),
        "digest_time": merged["time"],
        "digest_timezone": merged["timezone"],
        "digest_minimum_score": str(merged["minimum_score"]),
        "digest_maximum_books": str(merged["maximum_books"]),
        "digest_only_new": "1" if merged["only_new"] else "0",
        "digest_include_quote_resurface": (
            "1" if merged.get("include_quote_resurface") else "0"
        ),
        "digest_filter_preset_id": str(merged.get("filter_preset_id") or "").strip(),
        "digest_app_url": next_app_url,
        "digest_app_url_custom": "1" if app_url_custom else "0",
        "digest_discord_webhook_url": merged["discord_webhook_url"],
        "digest_email_to": merged["email_to"],
        "digest_email_from": merged["email_from"],
        "digest_smtp_host": merged["smtp_host"],
        "digest_smtp_port": str(merged["smtp_port"]),
        "digest_smtp_security": merged["smtp_security"],
        "digest_smtp_username": merged["smtp_username"],
        "digest_smtp_password": merged["smtp_password"],
        "digest_webhook_url": merged["webhook_url"],
        "digest_webhook_format": merged["webhook_format"],
        "digest_webhook_auth_header": merged["webhook_auth_header"],
        "digest_webhook_secret": merged["webhook_secret"],
    }
    untouched_digest_secrets = [
        setting_key
        for setting_key, update_key in {
            "digest_discord_webhook_url": "discord_webhook_url",
            "digest_smtp_username": "smtp_username",
            "digest_smtp_password": "smtp_password",
            "digest_webhook_url": "webhook_url",
            "digest_webhook_auth_header": "webhook_auth_header",
            "digest_webhook_secret": "webhook_secret",
        }.items()
        if update_key not in updates
    ]
    filtered_storage = filter_untouched_unreadable_writes(
        storage, unreadable, untouched_digest_secrets
    )
    upsert_settings(filtered_storage)
    return safe_digest_settings(private_settings())


@app.get("/api/digest/settings")
def get_digest_settings():
    return safe_digest_settings(private_settings())


@app.put("/api/digest/settings")
def update_digest_settings(payload: DigestSettingsIn):
    # None means "leave the existing credential alone"; an explicit empty
    # string is a deliberate clear action.
    return {"saved": True, "digest": _save_digest_settings(payload.model_dump(exclude_none=True))}


@app.get("/api/digest/preview")
def preview_digest():
    return digest_preview(private_settings())


@app.get("/api/digest/review")
def digest_review(
    period: Annotated[str, Query(min_length=8, max_length=8)],
    track_impressions: Annotated[bool, Query()] = True,
):
    """Return the candidate IDs and unread book cards for a digest period.

    The public review link carries only an ISO week key. Candidate metadata
    remains behind the normal overview/auth boundary; this authenticated
    endpoint hydrates unread period picks on the server without copying book
    data into a notification URL.
    """

    if len(period) != 8 or period[4] != "-" or period[5] != "W" or not period[0:4].isdigit() or not period[6:8].isdigit():
        raise HTTPException(400, "Invalid digest period")
    ids: list[int] = []
    with connect() as connection:
        deliveries = [
            dict(item)
            for item in connection.execute(
                "SELECT candidate_ids FROM notification_deliveries WHERE period_key=? ORDER BY created_at DESC",
                (period,),
            ).fetchall()
        ]
        for delivery in deliveries:
            try:
                values = json.loads(delivery["candidate_ids"] or "[]")
            except (TypeError, json.JSONDecodeError):
                values = []
            for value in values:
                try:
                    candidate_id = int(value)
                except (TypeError, ValueError):
                    continue
                if candidate_id not in ids:
                    ids.append(candidate_id)
        if not deliveries:
            # ``found`` lets the web app distinguish a valid digest with zero
            # books from a stale link whose delivery history has been pruned or
            # never existed.
            return {"period": period, "ids": [], "found": False}
    if not ids:
        return {
            "period": period,
            "ids": [],
            "found": True,
            "recommendation_run_id": "",
            "items": [],
        }
    items, run_id = tracked_recommendations(
        status="recommended",
        limit=max(1, len(ids)),
        candidate_ids=ids,
        surface="digest_review",
        track_impressions=track_impressions,
    )
    delivery_order = {candidate_id: index for index, candidate_id in enumerate(ids)}
    items.sort(key=lambda item: delivery_order[int(item["id"])])
    for item in items:
        item["recommendation_run_id"] = (
            run_id if item.get("status") == "recommended" else ""
        )
    return {
        "period": period,
        "ids": ids,
        "found": True,
        "recommendation_run_id": run_id,
        "items": items,
    }


@app.get("/api/digest/deliveries")
def digest_deliveries(limit: Annotated[int, Query(ge=1, le=100)] = 20):
    return {"deliveries": rows(
        "SELECT id,period_key,channel,status,recipient,candidate_ids,attempts,error,created_at,updated_at,sent_at "
        "FROM notification_deliveries WHERE period_key NOT LIKE 'test-%' ORDER BY created_at DESC, rowid DESC LIMIT ?", (limit,)
    )}


@app.post("/api/digest/test")
def test_digest(payload: DigestTestIn = DigestTestIn()):
    config = digest_config(private_settings())
    channel: str | None = payload.channel
    if channel is None:
        if len(config["channels"]) == 1:
            channel = config["channels"][0]
        else:
            configured = [
                candidate
                for candidate in ("discord", "email", "webhook")
                if has_digest_channel_credentials(config, candidate)
            ]
            if len(configured) != 1:
                raise HTTPException(400, "Choose a configured digest channel to test")
            channel = configured[0]
    try:
        validate_digest_channel_credentials(config, channel)
    except ValueError as exc:
        raise HTTPException(400, safe_error_message(exc)) from exc
    return {"job_id": enqueue_job(f"digest:test:{channel}", dedupe=True)}


@app.post("/api/digest/run")
def run_digest():
    return {"job_id": enqueue_job("digest:manual", dedupe=True)}


@app.post("/api/digest/deliveries/{delivery_id}/retry")
def retry_digest_delivery(delivery_id: str):
    if not row("SELECT id FROM notification_deliveries WHERE id=?", (delivery_id,)):
        raise HTTPException(404, "Delivery not found")
    return {"job_id": enqueue_job(f"notification_retry:{delivery_id}", dedupe=True)}

@app.post("/api/sync")
def sync():
    return {"job_id": enqueue_followup_job("sync")}

@app.post("/api/score")
def score():
    return {"job_id": enqueue_followup_job("score")}

def _has_resumable_manual_sweep() -> bool:
    if private_setting(QUALITY_SWEEP_ACTIVE_KEY, "") == "1":
        return True
    if active_job("candidate_quality"):
        return True
    sweep = get_candidate_quality_sweep_status()
    if not sweep.get("can_retry"):
        return False
    job_id = str(sweep.get("job_id") or "").strip()
    if not job_id:
        return True
    return bool(
        row("SELECT 1 FROM jobs WHERE id=? AND kind='candidate_quality'", (job_id,))
    )


def _queue_candidate_audit(
    *,
    effective_mode: Literal["incremental", "full"] | None,
    effective_retry: bool,
    effective_retry_quarantined: bool,
) -> dict[str, Any]:
    if effective_retry_quarantined or (
        effective_retry and effective_mode is None and not _has_resumable_manual_sweep()
    ):
        cutoff = _utc_audit_timestamp()
        with transaction() as con:
            has_active_recovery = bool(
                con.execute(
                    "SELECT 1 FROM jobs WHERE kind='candidate_quality_recovery' "
                    "AND status IN ('queued','running') LIMIT 1"
                ).fetchone()
            )
            settings_updates = {
                QUALITY_RETRY_QUARANTINED_BEFORE_KEY: cutoff,
                QUALITY_RECOVERY_MANUAL_KEY: "1",
                QUALITY_RECOVERY_CHAIN_DEFERRED_UNTIL_KEY: "",
            }
            if not has_active_recovery:
                settings_updates[QUALITY_RECOVERY_CHAIN_STARTED_AT_KEY] = ""
            upsert_settings(settings_updates, connection=con)
            job_id = enqueue_job(
                "candidate_quality_recovery", dedupe=True, connection=con
            )
        summary = quality_summary()
        queued: dict[str, Any] = {
            "job_id": job_id,
            "mode": "incremental",
            "retry_quarantined": True,
            "quarantine_retry_days": CATALOG_QUARANTINE_RETRY_DAYS,
            "remaining": int(summary["audit"]["remaining"]),
        }
    else:
        queued = configure_candidate_quality_sweep(
            mode=effective_mode,
            retry=effective_retry,
            compute_remaining=False,
        )
        summary = quality_summary()
        queued["remaining"] = int(summary["audit"]["remaining"])
    return {**queued, "quality_summary": summary}


@app.post("/api/candidates/audit")
@fenced_async
async def candidate_audit(
    payload: Annotated[CandidateAuditIn | None, Body()] = None,
    mode: Annotated[Literal["incremental", "full"] | None, Query()] = None,
    dry_run: Annotated[bool, Query()] = False,
    count_only: Annotated[bool, Query()] = False,
    only_pending: Annotated[bool | None, Query()] = None,
    retry: Annotated[bool, Query()] = False,
    retry_quarantined: Annotated[bool, Query()] = False,
    limit: Annotated[int | None, Query(ge=1, le=500)] = None,
):
    """Queue a bounded incremental/full catalog audit, retry quarantined rows, or preview scope."""

    effective_mode = (
        mode if mode is not None else (payload.mode if payload is not None else None)
    )
    effective_dry_run = bool(dry_run or (payload is not None and payload.dry_run))
    effective_count_only = bool(count_only or (payload is not None and payload.count_only))
    effective_retry = bool(retry or (payload is not None and payload.retry))
    effective_retry_quarantined = bool(
        retry_quarantined or (payload is not None and payload.retry_quarantined)
    )
    if effective_dry_run or effective_count_only:
        payload_only_pending = payload.only_pending if payload is not None else None
        effective_only_pending = (
            only_pending
            if only_pending is not None
            else (
                payload_only_pending
                if payload_only_pending is not None
                else (effective_mode != "full")
            )
        )
        effective_limit = (
            limit if limit is not None else (payload.limit if payload is not None else None)
        )
        return await audit_candidates(
            only_pending=effective_only_pending,
            limit=effective_limit,
            dry_run=effective_dry_run,
            count_only=effective_count_only,
            retry_quarantined=bool(effective_retry or effective_retry_quarantined),
        )
    return await asyncio.to_thread(
        lambda: _queue_candidate_audit(
            effective_mode=effective_mode,
            effective_retry=effective_retry,
            effective_retry_quarantined=effective_retry_quarantined,
        )
    )

@app.get("/api/candidates/quality")
def candidate_quality():
    return quality_summary()

@app.post("/api/embeddings/rebuild")
def rebuild_embeddings():
    return {"job_id": enqueue_followup_job("rebuild_embeddings")}

@app.get("/api/jobs/{job_id}")
def job(job_id:str):
    found=row("SELECT * FROM jobs WHERE id=?",(job_id,))
    if not found: raise HTTPException(404,"Job not found")
    kind = str(found.get("kind") or "")
    status = str(found.get("status") or "")
    if status in {"complete", "failed"} and kind.startswith("source:"):
        try:
            source_id = int(kind.partition(":")[2])
        except ValueError:
            source_id = 0
        if source_id > 0:
            parsed_result: dict[str, Any] = {}
            raw_result = found.get("result")
            if isinstance(raw_result, str) and raw_result.strip():
                try:
                    loaded = json.loads(raw_result)
                    if isinstance(loaded, dict):
                        parsed_result = dict(loaded)
                except Exception:
                    parsed_result = {}
            if "source" not in parsed_result:
                source_row = row("SELECT * FROM sources WHERE id=?", (source_id,))
                if source_row and not source_row.get("is_default"):
                    parsed_result.setdefault("source_id", source_id)
                    parsed_result["source"] = _serialize_source(source_row)
                    found = {**found, "result": json.dumps(parsed_result)}
    return found


@app.get("/api/associations/settings")
def association_settings():
    return safe_association_settings()


@app.put("/api/associations/settings")
async def update_association_settings(payload: AssociationSettingsIn):
    current, unreadable = _load_private_settings()
    submitted_new_google_key = bool(
        payload.google_books_api_key is not None
        and payload.google_books_api_key.strip()
    )
    values = {
        "association_openlibrary_enabled": "1" if payload.openlibrary_enabled else "0",
        "association_openlibrary_contact": payload.openlibrary_contact.strip(),
        "association_librarything_enabled": "1" if payload.librarything_enabled else "0",
        "association_librarything_api_key": (
            current.get("association_librarything_api_key", "")
            if payload.librarything_api_key is None
            else payload.librarything_api_key.strip()
        ),
        "association_google_books_api_key": (
            current.get("association_google_books_api_key", "")
            if payload.google_books_api_key is None
            else payload.google_books_api_key.strip()
        ),
    }
    if values["association_librarything_enabled"] == "1" and not values["association_librarything_api_key"]:
        raise HTTPException(400, "LibraryThing API key is required when the provider is enabled")
    google_validation: dict[str, str] | None = None
    if submitted_new_google_key:
        try:
            google_validation = await validate_google_books_api_key(
                values["association_google_books_api_key"]
            )
        except ValueError as exc:
            raise HTTPException(400, safe_error_message(exc)) from exc
    requeued_quality = False
    untouched_assoc_secrets: list[str] = []
    if payload.librarything_api_key is None:
        untouched_assoc_secrets.append("association_librarything_api_key")
    if payload.google_books_api_key is None:
        untouched_assoc_secrets.append("association_google_books_api_key")
    filtered_values = filter_untouched_unreadable_writes(
        values, unreadable, untouched_assoc_secrets
    )
    with transaction() as con:
        upsert_settings(filtered_values, connection=con)
        if submitted_new_google_key:
            requeued_quality = _clear_google_books_metadata_lockouts(con)
    if submitted_new_google_key:
        _queue_google_books_metadata_recovery(requeued_quality=requeued_quality)
    return {
        "saved": True,
        "associations": safe_association_settings(),
        **(
            {"google_books_validation_warning": google_validation["warning"]}
            if google_validation and google_validation.get("warning")
            else {}
        ),
    }


def _association_provider_name(value: str) -> str:
    provider = value.strip().casefold()
    aliases = {
        "openlibrary": "openlibrary",
        "openlibrary_lists": "openlibrary",
        "librarything": "librarything",
        "librarything_multirecommendations": "librarything",
        "google": "google_books",
        "google_books": "google_books",
        "google_books_associated": "google_books",
    }
    normalized = aliases.get(provider)
    if not normalized:
        raise HTTPException(404, "Unknown association provider")
    return normalized


@app.post("/api/associations/{provider}/run")
def run_associations(provider: str):
    normalized = _association_provider_name(provider)
    configured = safe_association_settings()
    if normalized == "librarything":
        if not configured["librarything_enabled"]:
            raise HTTPException(409, "Enable LibraryThing associations first")
        if not configured["librarything_api_key_set"]:
            raise HTTPException(409, "Configure a LibraryThing API key first")
    if normalized == "openlibrary" and not configured["openlibrary_enabled"]:
        raise HTTPException(409, "Enable Open Library associations first")
    return {"job_id": enqueue_job(f"association:{normalized}")}


def _load_google_books_preview_inputs() -> tuple[dict[str, Any], list[dict[str, Any]]]:
    return private_settings(), rows("SELECT * FROM reads ORDER BY id")


@app.post("/api/associations/google_books/preview")
async def preview_google_book_associations():
    """Return ephemeral Google associations without writing provider content."""

    config, reads = await asyncio.to_thread(_load_google_books_preview_inputs)
    provider = GoogleBooksAssociatedProvider(config.get("association_google_books_api_key", ""))
    try:
        associations = await provider.collect(reads)
    except (httpx.HTTPError, ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(502, f"Google Books preview failed: {safe_error_message(exc)}") from exc
    return {
        "provider": provider.provider,
        "count": len(associations),
        "results": [
            {
                "title": item.title,
                "author": item.author,
                "rank": item.rank,
                "source_url": item.source_url,
                "metadata": dict(item.metadata),
            }
            for item in associations
        ],
        "persistent": False,
    }


@app.get("/api/associations/runs")
def association_runs(limit: Annotated[int, Query(ge=1, le=100)] = 20):
    return {
        "runs": rows(
            "SELECT id,provider,status,seed_count,edge_count,error,started_at,finished_at "
            "FROM association_runs ORDER BY started_at DESC LIMIT ?",
            (limit,),
        ),
        "librarything_requests_today": rows(
            "SELECT COUNT(*) AS count FROM association_requests "
            "WHERE provider=? AND requested_at>=date('now')",
            ("librarything_multirecommendations",),
        )[0]["count"],
    }

def safe_association_settings(connection=None, private=None):
    if private is None:
        private = private_settings(connection)
    return {
        "openlibrary_enabled": private.get("association_openlibrary_enabled", "0") == "1",
        "openlibrary_contact": private.get(
            "association_openlibrary_contact", settings.openlibrary_contact
        ),
        "librarything_enabled": private.get("association_librarything_enabled", "0") == "1",
        "librarything_api_key_set": bool(private.get("association_librarything_api_key")),
        "google_books_api_key_set": bool(private.get("association_google_books_api_key")),
    }


def effective_llm_rerank_settings(connection=None, private=None) -> dict:
    if private is None:
        private = llm_rerank_settings(connection)
    enabled = (
        private["llm_rerank_enabled"] == "1"
        if "llm_rerank_enabled" in private
        else bool(settings.llm_rerank_enabled)
    )
    normalized_mode, mode_valid = _resolve_profile_stored_mode(private)
    active_mode = llm_reranker.effective_llm_rerank_mode(normalized_mode)
    adapter = llm_reranker.get_llm_reranker_adapter(active_mode)
    api_url, api_key = resolve_llm_rerank_credentials(
        private.get("llm_rerank_api_url"),
        private.get("llm_rerank_api_key"),
        mode=normalized_mode,
        has_profile_key_row=("llm_rerank_api_key" in private),
        mode_valid=mode_valid,
    )
    provider = adapter.resolve_provider_id(private.get("llm_rerank_provider", ""))
    return {
        "enabled": enabled and mode_valid,
        "provider": provider,
        "mode": normalized_mode,
        "mode_valid": mode_valid,
        "api_url": api_url,
        "api_key": api_key,
        "model": private.get("llm_rerank_model") or settings.llm_rerank_model,
    }


def safe_llm_rerank_settings(connection=None, private=None) -> dict:
    if private is None:
        private = private_settings(connection)
    effective = effective_llm_rerank_settings(connection, private)
    active_mode = llm_reranker.effective_llm_rerank_mode(effective.get("mode", ""))
    compat = llm_reranker.check_llm_rerank_offline_compatibility(
        mode=active_mode,
        api_url=effective["api_url"],
        api_key=effective["api_key"],
    )
    circuit = llm_reranker.get_circuit_breaker_state(
        llm_reranker.current_llm_profile_key(),
        api_url=effective["api_url"],
        api_key=effective["api_key"],
        model=effective["model"],
        mode=effective.get("mode", ""),
    )
    return {
        "enabled": effective["enabled"],
        "mode": effective.get("mode", ""),
        "provider": effective["provider"],
        "api_url": effective["api_url"],
        "model": effective["model"],
        "api_key_set": bool(effective["api_key"]),
        "offline_compatible": compat["offline_compatible"],
        "last_status": private.get("llm_rerank_last_status", ""),
        "last_error": private.get("llm_rerank_last_error", ""),
        "last_attempt_at": private.get("llm_rerank_last_attempt_at", ""),
        "last_success_at": private.get("llm_rerank_last_success_at", ""),
        "cooldown_until": circuit.get("cooldown_until", "") if circuit else "",
    }


def safe_settings(
    *,
    include_api_tokens: bool = True,
    connection=None,
    private=None,
    unreadable_secrets: list[str] | None = None,
):
    if private is None:
        private, unreadable_secrets = _load_private_settings(connection)
    elif unreadable_secrets is None:
        unreadable_secrets = []
    try:
        media_type = normalize_media_type(private.get("librarr_media_type"))
    except ValueError:
        media_type = "audiobook"
    digest = safe_digest_settings(private, connection)
    embedding_backend, embedding_model = resolve_embedding_target(
        private.get("embedding_backend") or settings.embedding_backend,
        private.get("embedding_model") or settings.embedding_model,
    )
    result = {
        "embedding_backend": embedding_backend,
        "embedding_model": embedding_model,
        "embedding_url": private.get("embedding_url", settings.embedding_url),
        "embedding_api_key_set": bool(private.get("embedding_api_key")),
        "librarr_url": private.get("librarr_url", ""),
        "librarr_api_key_set": bool(private.get("librarr_api_key")),
        "goodreads_rss_url": private.get("goodreads_rss_url", ""),
        "goodreads_rss_last_sync_at": private.get("goodreads_rss_last_sync_at", ""),
        "goodreads_rss_last_status": private.get("goodreads_rss_last_status", ""),
        "goodreads_rss_last_attempt_at": private.get("goodreads_rss_last_attempt_at", ""),
        "goodreads_rss_last_error": private.get("goodreads_rss_last_error", ""),
        "librarr_media_type": media_type,
        "nyt_api_key_set": bool(private.get("nyt_api_key")),
        "google_books_api_key_set": bool(private.get("association_google_books_api_key")),
        "source_sync_interval_hours": source_sync_interval_hours(private),
        "digest": digest,
        "associations": safe_association_settings(connection, private),
        "llm_rerank": safe_llm_rerank_settings(connection, private),
        "muted_authors": muted_authors_list(connection=connection, private=private),
        "followed_authors": followed_authors_list(connection=connection, private=private),
        "muted_series": muted_series_list(connection=connection, private=private),
        "muted_genres": muted_genres_list(connection=connection, private=private),
        "content_warning_terms": content_warning_terms_list(
            connection=connection, private=private
        ),
        "content_warning_mode": content_warning_mode(
            connection=connection, private=private
        ),
        "external_link_templates": external_link_templates_list(
            connection=connection, private=private
        ),
        "saved_filter_presets": saved_filter_presets_list(
            connection=connection, private=private
        ),
        "reading_goals": reading_goals_map(
            connection=connection, private=private
        ),
        "unreadable_secrets": list(unreadable_secrets),
    }
    if include_api_tokens:
        result["api_tokens"] = api_token_list()
        result["feed_tokens"] = feed_token_list()
    return result


def _create_api_token(payload: ApiTokenCreateIn):
    expires_arg = (
        payload.expires_at
        if "expires_at" in payload.model_fields_set
        else identity_store._UNSET
    )
    try:
        return identity_store.create_profile_api_token(
            current_profile_id() or "legacy",
            payload.name,
            scope=payload.scope,
            expiration=payload.expiration,
            expires_at=expires_arg,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


def _revoke_api_token(token_id: int):
    try:
        identity_store.revoke_profile_api_token(current_profile_id() or "legacy", token_id)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    return {"revoked": True, "id": token_id, "tokens": api_token_list()}


@app.get("/api/settings/api-tokens")
@app.get("/api/tokens")
def list_api_tokens():
    return {"tokens": api_token_list()}


@app.post("/api/settings/api-tokens")
@app.post("/api/tokens")
def create_api_token(payload: ApiTokenCreateIn):
    return _create_api_token(payload)


@app.delete("/api/settings/api-tokens/{token_id}")
@app.delete("/api/tokens/{token_id}")
def delete_api_token(token_id: int):
    return _revoke_api_token(token_id)


@app.post("/api/settings/api-tokens/{token_id}/revoke")
@app.post("/api/tokens/{token_id}/revoke")
def revoke_api_token(token_id: int):
    return _revoke_api_token(token_id)


def _create_feed_token(payload: FeedTokenCreateIn):
    expires_arg = (
        payload.expires_at
        if "expires_at" in payload.model_fields_set
        else identity_store._UNSET
    )
    try:
        return identity_store.create_profile_feed_token(
            current_profile_id() or "legacy",
            payload.name,
            expiration=payload.expiration,
            expires_at=expires_arg,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


def _revoke_feed_token(token_id: int):
    try:
        identity_store.revoke_profile_feed_token(current_profile_id() or "legacy", token_id)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    return {"revoked": True, "id": token_id, "tokens": feed_token_list()}


@app.get("/api/settings/feed-tokens")
def list_feed_tokens():
    return {"tokens": feed_token_list()}


@app.post("/api/settings/feed-tokens")
def create_feed_token(payload: FeedTokenCreateIn):
    return _create_feed_token(payload)


@app.delete("/api/settings/feed-tokens/{token_id}")
def delete_feed_token(token_id: int):
    return _revoke_feed_token(token_id)


@app.post("/api/settings/feed-tokens/{token_id}/revoke")
def revoke_feed_token(token_id: int):
    return _revoke_feed_token(token_id)


def _render_atom_feed_response(
    request: Request,
    *,
    feed_slug: str,
    title: str,
    subtitle: str,
    items: Sequence[Mapping[str, Any]],
) -> Response:
    profile_id = current_profile_id() or "legacy"
    xml_bytes = serialize_atom_feed(
        feed_id=f"urn:bookward:feed:{profile_id}:{feed_slug}",
        title=title,
        subtitle=subtitle,
        items=items,
    )
    etag = compute_feed_etag(xml_bytes)
    headers = {
        "ETag": etag,
        "Cache-Control": "private, no-store",
        "Referrer-Policy": "no-referrer",
    }
    if etag_matches(request.headers.get("if-none-match"), etag):
        return Response(status_code=304, headers=headers)
    if request.method.upper() == "HEAD":
        return Response(
            content=b"",
            status_code=200,
            media_type=ATOM_MEDIA_TYPE,
            headers=headers,
        )
    return Response(
        content=xml_bytes,
        status_code=200,
        media_type=ATOM_MEDIA_TYPE,
        headers=headers,
    )


@app.api_route("/feeds/{token}/discover.atom", methods=["GET", "HEAD"])
def atom_discover_feed(
    token: str,
    request: Request,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
):
    _ = token
    items, _run_id, _has_more = tracked_recommendations_page(
        status="recommended",
        limit=limit,
        offset=0,
        track=False,
        track_impressions=False,
    )
    return _render_atom_feed_response(
        request,
        feed_slug="discover",
        title="Bookward — Discover",
        subtitle="Personalized book recommendations from Bookward Discover.",
        items=items,
    )


@app.api_route("/feeds/{token}/shortlist.atom", methods=["GET", "HEAD"])
def atom_shortlist_feed(
    token: str,
    request: Request,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
):
    _ = token
    items, _run_id, _has_more = tracked_recommendations_page(
        status="saved",
        limit=limit,
        offset=0,
        include_imported=True,
        track=False,
        track_impressions=False,
    )
    return _render_atom_feed_response(
        request,
        feed_slug="shortlist",
        title="Bookward — Shortlist",
        subtitle="Saved books on your Bookward Shortlist.",
        items=items,
    )


@app.api_route("/feeds/{token}/views/{preset_id}.atom", methods=["GET", "HEAD"])
def atom_saved_view_feed(
    token: str,
    preset_id: str,
    request: Request,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
):
    _ = token
    presets = saved_filter_presets_list()
    try:
        preset = resolve_feed_saved_view(preset_id, presets)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    query_kwargs, tag_filter = saved_view_query_kwargs(preset, limit=limit)
    items, _run_id, _has_more = tracked_recommendations_page(**query_kwargs)
    if tag_filter:
        tag_key = tag_filter.casefold()
        items = [
            item
            for item in items
            if any(
                str(tag).strip().casefold() == tag_key
                for tag in (item.get("tags") or [])
            )
        ][:limit]

    preset_name = str(preset.get("name") or preset_id).strip() or preset_id
    view_label = "Shortlist" if str(preset.get("view") or "") == "saved" else "Discover"
    return _render_atom_feed_response(
        request,
        feed_slug=f"view:{preset['id']}",
        title=f"Bookward — {preset_name}",
        subtitle=f"Saved {view_label} view from Bookward.",
        items=items,
    )

class MutedAuthorIn(BaseModel):
    author: str = Field(min_length=1, max_length=256)


class MutedAuthorUnmuteIn(BaseModel):
    key: str = Field(min_length=1, max_length=256)


@app.post("/api/settings/muted-authors")
def add_muted_author(payload: MutedAuthorIn):
    try:
        entry, updated, added = mute_author(payload.author)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {
        "muted": entry,
        "added": added,
        "muted_authors": updated,
        "followed_authors": followed_authors_list(),
    }


@app.post("/api/settings/muted-authors/unmute")
def remove_muted_author(payload: MutedAuthorUnmuteIn):
    try:
        removed_entry, updated, removed = unmute_author(payload.key)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"removed": removed, "unmuted": removed_entry, "muted_authors": updated}


class FollowedAuthorIn(BaseModel):
    author: str = Field(min_length=1, max_length=256)


class FollowedAuthorUnfollowIn(BaseModel):
    key: str = Field(min_length=1, max_length=256)


@app.post("/api/settings/followed-authors")
def add_followed_author(payload: FollowedAuthorIn):
    try:
        entry, updated, added = follow_author(payload.author)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {
        "followed": entry,
        "added": added,
        "followed_authors": updated,
        "muted_authors": muted_authors_list(),
    }


@app.post("/api/settings/followed-authors/unfollow")
def remove_followed_author(payload: FollowedAuthorUnfollowIn):
    try:
        removed_entry, updated, removed = unfollow_author(payload.key)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {
        "removed": removed,
        "unfollowed": removed_entry,
        "followed_authors": updated,
    }


class MutedSeriesIn(BaseModel):
    series: str = Field(min_length=1, max_length=256)
    author: str | None = Field(default=None, max_length=256)
    author_keys: list[str] | None = None


class MutedSeriesUnmuteIn(BaseModel):
    key: str = Field(min_length=1, max_length=256)


@app.post("/api/settings/muted-series")
def add_muted_series(payload: MutedSeriesIn):
    try:
        entry, updated, added = mute_series(
            payload.series,
            author=payload.author,
            author_keys=payload.author_keys,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"muted": entry, "added": added, "muted_series": updated}


@app.post("/api/settings/muted-series/unmute")
def remove_muted_series(payload: MutedSeriesUnmuteIn):
    try:
        removed_entry, updated, removed = unmute_series(payload.key)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"removed": removed, "unmuted": removed_entry, "muted_series": updated}


class MutedGenreIn(BaseModel):
    genre: str = Field(min_length=1, max_length=256)


class MutedGenreUnmuteIn(BaseModel):
    key: str = Field(min_length=1, max_length=256)


@app.post("/api/settings/muted-genres")
def add_muted_genre(payload: MutedGenreIn):
    try:
        entry, updated, added = mute_genre(payload.genre)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"muted": entry, "added": added, "muted_genres": updated}


@app.post("/api/settings/muted-genres/unmute")
def remove_muted_genre(payload: MutedGenreUnmuteIn):
    try:
        removed_entry, updated, removed = unmute_genre(payload.key)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"removed": removed, "unmuted": removed_entry, "muted_genres": updated}


class ContentWarningTermIn(BaseModel):
    term: str = Field(min_length=1, max_length=256)


class ContentWarningRemoveIn(BaseModel):
    key: str = Field(min_length=1, max_length=256)


class ContentWarningModeIn(BaseModel):
    mode: Literal["flag", "hide"]


@app.post("/api/settings/content-warnings")
def add_content_warning(payload: ContentWarningTermIn):
    try:
        entry, updated, added = add_content_warning_term(payload.term)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {
        "term": entry,
        "added": added,
        "content_warning_terms": updated,
        "content_warning_mode": content_warning_mode(),
    }


@app.post("/api/settings/content-warnings/remove")
def delete_content_warning(payload: ContentWarningRemoveIn):
    try:
        removed_entry, updated, removed = remove_content_warning_term(payload.key)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {
        "removed": removed,
        "removed_term": removed_entry,
        "content_warning_terms": updated,
        "content_warning_mode": content_warning_mode(),
    }


@app.put("/api/settings/content-warnings/mode")
def update_content_warning_mode(payload: ContentWarningModeIn):
    try:
        updated_mode = set_content_warning_mode(payload.mode)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {
        "mode": updated_mode,
        "content_warning_mode": updated_mode,
    }


class ExternalLinkTemplateIn(BaseModel):
    id: str = Field(default="", max_length=64)
    label: str = Field(min_length=1, max_length=60)
    url_template: str = Field(min_length=1, max_length=500)
    enabled: bool = True


class ExternalLinkTemplatesUpdateIn(BaseModel):
    templates: list[ExternalLinkTemplateIn] = Field(default_factory=list)


class ExternalLinkTemplateMutationIn(BaseModel):
    operation: Literal["add", "toggle", "delete"]
    id: str | None = None
    label: str | None = None
    url_template: str | None = None
    enabled: bool | None = None


@app.post("/api/settings/external-links")
def mutate_external_links(payload: ExternalLinkTemplateMutationIn):
    try:
        affected, updated, changed = mutate_external_link_templates(
            payload.operation,
            template_id=payload.id,
            label=payload.label,
            url_template=payload.url_template,
            enabled=payload.enabled,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {
        "changed": changed,
        "template": affected,
        "external_link_templates": updated,
    }


@app.put("/api/settings/external-links")
def update_external_links(payload: ExternalLinkTemplatesUpdateIn):
    try:
        saved = save_external_link_templates(
            [item.model_dump() for item in payload.templates]
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"external_link_templates": saved}


class SavedFilterPresetFiltersIn(BaseModel):
    q: str = Field(default="", max_length=200)
    genre: str = Field(default="", max_length=100)
    exclude_genres: list[str] = Field(default_factory=list)
    published_after: int | None = None
    published_before: int | None = None
    length: str = Field(default="", max_length=16)
    series_mode: str = Field(default="all", max_length=32)
    author_familiarity: str = Field(default="all", max_length=32)
    release_status: str = Field(default="all", max_length=32)
    source_id: int | None = None
    sort: str | None = None
    tag: str = Field(default="", max_length=40)
    owned_only: bool = False
    book_format: str = Field(default="", max_length=32)
    search_mode: str = Field(default="literal", max_length=32)


class SavedFilterPresetMutationIn(BaseModel):
    operation: Literal["add", "delete"]
    id: str | None = None
    name: str | None = None
    view: Literal["discover", "saved"] | None = None
    filters: SavedFilterPresetFiltersIn | None = None


@app.post("/api/settings/filter-presets")
def mutate_filter_presets(payload: SavedFilterPresetMutationIn):
    try:
        affected, updated, changed = mutate_saved_filter_presets(
            payload.operation,
            preset_id=payload.id,
            name=payload.name,
            view=payload.view,
            filters=payload.filters.model_dump() if payload.filters is not None else None,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {
        "changed": changed,
        "preset": affected,
        "saved_filter_presets": updated,
    }


class ReadingGoalMutationIn(BaseModel):
    year: Any = None
    books_target: Any = None
    pages_target: Any = None
    hours_target: Any = None
    clear: bool = False


@app.put("/api/settings/reading-goals")
def update_reading_goals(payload: ReadingGoalMutationIn):
    try:
        normalized_year = validate_reading_goal_year(payload.year)
        goal, updated, changed = mutate_reading_goal(
            normalized_year,
            books_target=payload.books_target,
            pages_target=payload.pages_target,
            hours_target=payload.hours_target,
            clear=payload.clear,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {
        "changed": changed,
        "year": normalized_year,
        "goal": goal,
        "reading_goals": updated,
    }


class ReadingChallengeCreateIn(BaseModel):
    title: Any = None
    year: Any = None
    description: Any = ""
    prompts: list[Any] | None = None


class ReadingChallengeUpdateIn(BaseModel):
    title: Any = None
    year: Any = None
    description: Any = None
    archived: Any = None


class ChallengePromptCreateIn(BaseModel):
    title: Any = None
    candidate_id: Any = None
    read_id: Any = None


class ChallengePromptUpdateIn(BaseModel):
    title: Any = None
    candidate_id: Any = None
    read_id: Any = None


class ChallengePromptReorderIn(BaseModel):
    prompt_ids: list[Any]


@app.get("/api/challenges")
def get_reading_challenges(include_archived: bool = True):
    return {
        "challenges": list_reading_challenges(include_archived=include_archived),
        "shortlist_books": list_shortlist_book_options(),
    }


@app.post("/api/challenges", status_code=201)
def create_challenge_endpoint(payload: ReadingChallengeCreateIn):
    try:
        challenge, challenges = create_reading_challenge(
            title=payload.title,
            year=payload.year,
            description=payload.description,
            prompts=payload.prompts,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {
        "challenge": challenge,
        "challenges": challenges,
        "shortlist_books": list_shortlist_book_options(),
    }


@app.patch("/api/challenges/{challenge_id}")
def update_challenge_endpoint(challenge_id: int, payload: ReadingChallengeUpdateIn):
    try:
        challenge, challenges = update_reading_challenge(
            challenge_id,
            title=payload.title,
            title_provided="title" in payload.model_fields_set,
            year=payload.year,
            year_provided="year" in payload.model_fields_set,
            description=payload.description,
            description_provided="description" in payload.model_fields_set,
            archived=payload.archived,
            archived_provided="archived" in payload.model_fields_set,
        )
    except ChallengeNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {
        "challenge": challenge,
        "challenges": challenges,
        "shortlist_books": list_shortlist_book_options(),
    }


@app.delete("/api/challenges/{challenge_id}")
def delete_challenge_endpoint(challenge_id: int):
    try:
        challenges = delete_reading_challenge(challenge_id)
    except ChallengeNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    return {
        "deleted": True,
        "challenge_id": challenge_id,
        "challenges": challenges,
        "shortlist_books": list_shortlist_book_options(),
    }


@app.post("/api/challenges/{challenge_id}/prompts", status_code=201)
def create_challenge_prompt_endpoint(
    challenge_id: int,
    payload: ChallengePromptCreateIn,
):
    try:
        prompt, challenges = create_challenge_prompt(
            challenge_id,
            title=payload.title,
            candidate_id=payload.candidate_id,
            read_id=payload.read_id,
        )
    except ChallengeNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {
        "prompt": prompt,
        "challenges": challenges,
        "shortlist_books": list_shortlist_book_options(),
    }


@app.put("/api/challenges/{challenge_id}/prompts/reorder")
def reorder_challenge_prompts_endpoint(
    challenge_id: int,
    payload: ChallengePromptReorderIn,
):
    try:
        challenge, challenges = reorder_challenge_prompts(
            challenge_id,
            payload.prompt_ids,
        )
    except ChallengeNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {
        "challenge": challenge,
        "challenges": challenges,
        "shortlist_books": list_shortlist_book_options(),
    }


@app.patch("/api/challenges/{challenge_id}/prompts/{prompt_id}")
def update_challenge_prompt_endpoint(
    challenge_id: int,
    prompt_id: int,
    payload: ChallengePromptUpdateIn,
):
    try:
        prompt, challenges = update_challenge_prompt(
            challenge_id,
            prompt_id,
            title=payload.title,
            title_provided="title" in payload.model_fields_set,
            candidate_id=payload.candidate_id,
            candidate_id_provided="candidate_id" in payload.model_fields_set,
            read_id=payload.read_id,
            read_id_provided="read_id" in payload.model_fields_set,
        )
    except ChallengePromptNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {
        "prompt": prompt,
        "challenges": challenges,
        "shortlist_books": list_shortlist_book_options(),
    }


@app.delete("/api/challenges/{challenge_id}/prompts/{prompt_id}")
def delete_challenge_prompt_endpoint(challenge_id: int, prompt_id: int):
    try:
        challenges = delete_challenge_prompt(challenge_id, prompt_id)
    except ChallengePromptNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    return {
        "deleted": True,
        "prompt_id": prompt_id,
        "challenges": challenges,
        "shortlist_books": list_shortlist_book_options(),
    }


@app.get("/api/settings")
def get_settings():
    return safe_settings(include_api_tokens=False)


EMBEDDING_VERIFICATION_TIMEOUT_SECONDS = 90.0


@app.put("/api/settings")
@fenced_async
async def update_settings(payload: EngineSettings, request: Request):
    embedding_fields = (
        "embedding_backend", "embedding_model", "embedding_url", "embedding_api_key"
    )
    librarr_fields = (
        "librarr_url", "librarr_api_key", "librarr_media_type"
    )
    updates = payload.model_dump(
        exclude_unset=True,
        exclude={"clear_embedding_api_key", "clear_librarr_api_key"},
    )
    for key in ("embedding_url", "embedding_api_key", "librarr_url", "librarr_api_key"):
        if key in updates:
            updates[key] = updates[key].strip()
    if payload.clear_embedding_api_key:
        updates["embedding_api_key"] = ""
    if payload.clear_librarr_api_key:
        updates["librarr_api_key"] = ""
    clear_flags = {
        "embedding_api_key": payload.clear_embedding_api_key,
        "librarr_api_key": payload.clear_librarr_api_key,
    }

    effective_fields_set = set(payload.model_fields_set)
    if payload.clear_embedding_api_key:
        effective_fields_set.add("embedding_api_key")
    if payload.clear_librarr_api_key:
        effective_fields_set.add("librarr_api_key")
    has_embedding_fields = any(key in effective_fields_set for key in embedding_fields)
    has_librarr_fields = any(key in effective_fields_set for key in librarr_fields)

    def _merge_settings(stored: dict) -> tuple[dict, dict, bool]:
        stored_backend = stored.get("embedding_backend", settings.embedding_backend)
        stored_url = stored.get("embedding_url", settings.embedding_url)
        if "embedding_api_key" in stored:
            base_embedding_key = stored.get("embedding_api_key", "")
        elif _default_embedding_target_matches(
            target_backend=stored_backend,
            target_url=stored_url,
        ):
            base_embedding_key = settings.embedding_api_key
        else:
            base_embedding_key = ""
        base = {
            "embedding_backend": stored_backend,
            "embedding_model": stored.get("embedding_model", settings.embedding_model),
            "embedding_url": stored_url,
            "embedding_api_key": base_embedding_key,
            "librarr_url": stored.get("librarr_url", ""),
            "librarr_api_key": stored.get("librarr_api_key", ""),
            "librarr_media_type": stored.get("librarr_media_type", "audiobook"),
        }
        merged = {**base, **updates}
        if not has_librarr_fields:
            merged["librarr_api_key"] = stored.get("librarr_api_key", "")
        else:
            same_librarr_target = _saved_librarr_target_matches(
                stored,
                target_url=merged["librarr_url"],
            )
            if clear_flags["librarr_api_key"]:
                merged["librarr_api_key"] = ""
            elif updates.get("librarr_api_key"):
                merged["librarr_api_key"] = updates["librarr_api_key"]
            elif same_librarr_target:
                merged["librarr_api_key"] = stored.get("librarr_api_key", "")
            else:
                merged["librarr_api_key"] = ""

        if not has_embedding_fields:
            merged["embedding_api_key"] = base_embedding_key
            return base, merged, True

        if merged["embedding_backend"] in IN_PROCESS_EMBEDDING_BACKENDS:
            merged["embedding_url"] = ""

        same_embedding_target = _saved_embedding_target_matches(
            stored,
            target_backend=merged["embedding_backend"],
            target_url=merged["embedding_url"],
        )
        if clear_flags["embedding_api_key"]:
            merged["embedding_api_key"] = ""
        elif updates.get("embedding_api_key"):
            merged["embedding_api_key"] = updates["embedding_api_key"]
        elif same_embedding_target:
            merged["embedding_api_key"] = _resolve_saved_embedding_api_key(
                stored,
                target_backend=merged["embedding_backend"],
                target_url=merged["embedding_url"],
            )
        else:
            merged["embedding_api_key"] = ""
        return base, merged, same_embedding_target

    current, _ = await asyncio.to_thread(_load_private_settings)
    current_values, values, _same_initial_target = _merge_settings(current)
    clearing_embedding_key_only = (
        payload.clear_embedding_api_key
        and _same_initial_target
        and all(
            values[key] == current_values[key]
            for key in ("embedding_backend", "embedding_model", "embedding_url")
        )
    )
    try:
        await asyncio.to_thread(
            lambda: EngineSettings(**values).validate_values(
                validate_embedding=has_embedding_fields or not effective_fields_set,
                validate_librarr=has_librarr_fields or not effective_fields_set,
                check_embedding_host=(
                    values["embedding_backend"] in {"ollama", "openai-compatible"}
                    and not clearing_embedding_key_only
                ),
                check_librarr_host="librarr_url" in effective_fields_set,
            )
        )
    except ValueError as exc:
        raise HTTPException(400, safe_error_message(exc)) from exc
    if (
        not payload.clear_librarr_api_key
        and "librarr_url" in effective_fields_set
        and values["librarr_url"].strip()
        and not values["librarr_api_key"].strip()
    ):
        same_saved_librarr = _saved_librarr_target_matches(
            current,
            target_url=values["librarr_url"],
        )
        if str(current.get("librarr_url") or "").strip() and not same_saved_librarr:
            raise HTTPException(
                400,
                "Enter a new Librarr API key when changing the server URL.",
            )
        raise HTTPException(400, "Enter a Librarr API key for the first connection.")
    target_changed_initial = (
        has_embedding_fields
        and should_schedule_embedding_rebuild(current_values, values)
    )
    embedding_changed = (
        has_embedding_fields
        and not clearing_embedding_key_only
        and (
            target_changed_initial
            or any(
                key in effective_fields_set and values[key] != current_values[key]
                for key in embedding_fields
            )
        )
    )
    if embedding_changed:
        async def _verify_embedding_provider():
            embedder = await asyncio.to_thread(
                get_embedder,
                values["embedding_backend"],
                values["embedding_model"],
                values["embedding_url"],
                values["embedding_api_key"],
            )
            return embedder, await embedder.health()

        try:
            test, health = await asyncio.wait_for(
                _verify_embedding_provider(),
                timeout=EMBEDDING_VERIFICATION_TIMEOUT_SECONDS,
            )
        except TimeoutError as exc:
            raise HTTPException(
                400,
                "Embedding provider check failed: verification timed out after 90 seconds",
            ) from exc
        except ValueError as exc:
            raise HTTPException(
                400,
                f"Embedding provider check failed: {sanitize_embedding_error(exc, api_key=values['embedding_api_key'])}",
            ) from exc
        if not health.get("ok"):
            raise HTTPException(
                400,
                f"Embedding provider check failed: {sanitize_embedding_error(health.get('error', 'unknown error'), api_key=values['embedding_api_key'])}",
            )
        resolved_test_backend = getattr(test, "name", values["embedding_backend"])
        health = {**health, "checked": True}
        updates["embedding_backend"] = resolved_test_backend
        updates["embedding_model"] = test.model
        values["embedding_backend"] = resolved_test_backend
        values["embedding_model"] = test.model
    else:
        _, resolved_unchanged_model = resolve_embedding_target(
            values["embedding_backend"],
            values["embedding_model"],
        )
        health = {"ok": True, "checked": False, "model": resolved_unchanged_model}
    is_client_disconnected = getattr(request.state, "is_client_disconnected", None)
    disconnected = (
        await is_client_disconnected()
        if is_client_disconnected is not None
        else await request.is_disconnected()
    )
    if disconnected or await request.is_disconnected():
        return JSONResponse({"saved": False}, status_code=499)

    def _persist_settings_and_enqueue() -> tuple[str | None, dict[str, object]]:
        with transaction() as con:
            stored_tx, unreadable_tx = _load_private_settings(con)
            stored_before = stored_tx
            before_values, final_values, same_tx_target = _merge_settings(stored_before)
            if (
                not payload.clear_librarr_api_key
                and "librarr_url" in effective_fields_set
                and final_values["librarr_url"].strip()
                and not final_values["librarr_api_key"].strip()
            ):
                raise HTTPException(
                    400, "Enter a Librarr API key for the first connection."
                )
            resolved_backend, resolved_model = resolve_embedding_target(
                final_values["embedding_backend"],
                final_values["embedding_model"],
            )
            if resolved_backend == "local":
                resolved_model = "hashing-768"
            final_values["embedding_backend"] = resolved_backend
            final_values["embedding_model"] = resolved_model
            untouched_engine_secrets = [
                key
                for key in ("embedding_api_key", "librarr_api_key")
                if not clear_flags[key]
                and not updates.get(key)
                and (key != "embedding_api_key" or same_tx_target)
            ]
            to_write = filter_untouched_unreadable_writes(
                final_values, unreadable_tx, untouched_engine_secrets
            )
            upsert_settings(to_write, connection=con)
            safe_final_settings: dict[str, object] = {
                "embedding_backend": final_values["embedding_backend"],
                "embedding_model": final_values["embedding_model"],
                "embedding_url": final_values["embedding_url"],
                "embedding_api_key_set": bool(final_values["embedding_api_key"]),
                "librarr_url": final_values["librarr_url"],
                "librarr_api_key_set": bool(final_values["librarr_api_key"]),
                "librarr_media_type": final_values["librarr_media_type"],
            }
            rebuild_job_id = (
                schedule_embedding_rebuild_for_target_change(
                    con,
                    stored_before=stored_before,
                    previous_settings=before_values,
                    next_settings=final_values,
                    enqueue_fn=enqueue_followup_job,
                )
                if has_embedding_fields
                else None
            )
            return rebuild_job_id, safe_final_settings

    rebuild_job_id, saved_settings = await asyncio.to_thread(
        _persist_settings_and_enqueue
    )
    return {
        "saved": True,
        "embedding": health,
        "rebuild_job_id": rebuild_job_id,
        "settings": saved_settings,
    }


bearer_scheme = HTTPBearer(auto_error=False)
READ_ONLY_HTTP_METHODS: frozenset[str] = frozenset({"GET", "HEAD", "OPTIONS"})


def require_api_token(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    x_api_key: Annotated[str | None, Header(alias="X-API-Key")] = None,
):
    """Authenticate the public API without accepting browser credentials.

    ``HTTPBearer`` is used as a dependency rather than parsing the header by
    hand so FastAPI advertises the authentication requirement in OpenAPI.
    ``X-API-Key`` remains supported for clients that use API-key conventions.
    """

    cached = getattr(request.state, "api_token", None)
    if cached:
        found = cached
    else:
        candidate = credentials.credentials.strip() if credentials else ""
        api_key = x_api_key.strip() if x_api_key else ""
        if candidate and api_key and not hmac.compare_digest(candidate.encode(), api_key.encode()):
            raise HTTPException(
                status_code=401,
                detail="A valid API token is required",
                headers={"WWW-Authenticate": "Bearer"},
            )
        candidate = candidate or api_key
        found = identity_store.authenticate_api_token(candidate)
        if not found:
            raise HTTPException(
                status_code=401,
                detail="A valid API token is required",
                headers={"WWW-Authenticate": "Bearer"},
            )
    token_scope = found.get("scope") or "read_write"
    if request.method.upper() not in READ_ONLY_HTTP_METHODS and token_scope != "read_write":
        raise HTTPException(
            status_code=403,
            detail="This API token has read-only access",
            headers={"Cache-Control": "no-store"},
        )
    return found


api_v1 = APIRouter(
    prefix="/api/v1",
    dependencies=[Depends(require_api_token)],
    tags=["public-api"],
)


_API_V1_ENDPOINT_KEY_OVERRIDES: dict[tuple[str, str], str] = {
    ("PUT", "/api/v1/reading-history/{read_id}"): "reading_history_rating",
    ("DELETE", "/api/v1/reading-history/{read_id}"): "reading_history_delete",
    ("POST", "/api/v1/recommendations/{candidate_id}/feedback"): "feedback",
    ("POST", "/api/v1/recommendations/{candidate_id}/undo"): "undo",
    ("POST", "/api/v1/recommendations/{candidate_id}/read"): "mark_read",
    ("GET", "/api/v1/sources/opml"): "sources_opml_export",
    ("POST", "/api/v1/sources/opml"): "sources_opml_import",
}


def _public_v1_endpoints() -> dict[str, str]:
    entries: list[tuple[str, str, str]] = []
    for route in api_v1.routes:
        if not isinstance(route, APIRoute):
            continue
        for method in sorted((route.methods or set()) - {"HEAD", "OPTIONS"}):
            key = (
                _API_V1_ENDPOINT_KEY_OVERRIDES.get((method, route.path))
                or route.name.removeprefix("api_")
            )
            entries.append((route.path, method, key))
    entries.sort(key=lambda item: (item[0], item[1]))
    return {key: f"{method} {path}" for path, method, key in entries}


@api_v1.get("")
def api_root():
    return {
        "name": "Bookward API",
        "version": "1",
        "authentication": "Bearer API token or X-API-Key header",
        "documentation": {
            "swagger_ui": "/api/v1/docs",
            "openapi": "/api/v1/openapi.json",
        },
        "endpoints": _public_v1_endpoints(),
    }


@api_v1.get("/health")
async def api_health(request: Request):
    return await health(request)


@api_v1.get("/me")
def api_me(request: Request):
    account = request.state.account
    return {"profile_id": account["profile_id"], "credential": "api_token"}


@api_v1.get("/overview")
def api_overview():
    return overview_payload(
        include_api_tokens=False,
        track_recommendations=False,
        track_impressions=False,
    )


@api_v1.get("/reading-history")
def api_reading_history():
    return reading_history()


@api_v1.put("/reading-history/{read_id}")
def api_update_reading_history_rating(read_id: int, payload: ReadingHistoryRatingIn):
    return update_reading_history_rating(read_id, payload)


@api_v1.delete("/reading-history/{read_id}")
def api_delete_reading_history_entry(
    read_id: int,
    payload: Annotated[ReadingHistoryDeleteIn | None, Body()] = None,
    target_status: Annotated[ReadingHistoryDeleteTarget | None, Query()] = None,
):
    return delete_reading_history_entry(
        read_id,
        payload=payload,
        target_status=target_status,
    )


@api_v1.get("/settings")
def api_settings():
    return safe_settings(include_api_tokens=False)


@api_v1.get("/digest/preview")
def api_digest_preview():
    return preview_digest()


@api_v1.get("/recommendations")
def api_recommendations(
    response: Response,
    status: Annotated[Literal["recommended", "saved", "imported", "all", "decisions", "rejected", "maybe_later", "dnf"] | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 100,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
    search: Annotated[str | None, Query(max_length=200)] = None,
    search_mode: Annotated[Literal["literal", "semantic"], Query()] = "literal",
    genre: Annotated[str | None, Query(max_length=100)] = None,
    exclude_genre: Annotated[list[str] | None, Query()] = None,
    source_id: Annotated[int | None, Query(ge=1)] = None,
    length: Annotated[str | None, Query(max_length=20)] = None,
    series_mode: Annotated[Literal["all", "standalone", "started_series", "series_starter"] | None, Query()] = None,
    author_familiarity: Annotated[Literal["all", "read_authors", "new_authors", "followed_authors"] | None, Query()] = None,
    similar_to_read: Annotated[int | None, Query(ge=1)] = None,
    similar_to_candidate: Annotated[int | None, Query(ge=1)] = None,
    similar_to_list: Annotated[int | None, Query(ge=1)] = None,
    published_after: Annotated[str | None, Query()] = None,
    published_before: Annotated[str | None, Query()] = None,
    release_status: Annotated[str | None, Query()] = None,
    owned_only: Annotated[bool, Query()] = False,
    book_format: Annotated[str | None, Query()] = None,
    narrator: Annotated[str | None, Query(max_length=300)] = None,
    translator: Annotated[str | None, Query(max_length=300)] = None,
    translated_only: Annotated[bool, Query()] = False,
    original_language: Annotated[str | None, Query(max_length=100)] = None,
    country: Annotated[str | None, Query(max_length=100)] = None,
    on_loan_only: Annotated[bool, Query()] = False,
    on_hold_only: Annotated[bool, Query()] = False,
    award: Annotated[str | None, Query(max_length=200)] = None,
    honor_level: Annotated[str | None, Query(max_length=32)] = None,
    sort: Annotated[str | None, Query()] = None,
    seed_run_id: Annotated[
        str | None,
        Query(
            min_length=8,
            max_length=128,
            pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{7,127}$",
        ),
    ] = None,
):
    return recommendations(
        response,
        status,
        limit,
        offset,
        search=search,
        search_mode=search_mode,
        genre=genre,
        exclude_genre=exclude_genre,
        source_id=source_id,
        length=length,
        series_mode=series_mode,
        author_familiarity=author_familiarity,
        similar_to_read=similar_to_read,
        similar_to_candidate=similar_to_candidate,
        similar_to_list=similar_to_list,
        published_after=published_after,
        published_before=published_before,
        release_status=release_status,
        owned_only=owned_only,
        book_format=book_format,
        narrator=narrator,
        translator=translator,
        translated_only=translated_only,
        original_language=original_language,
        country=country,
        on_loan_only=on_loan_only,
        on_hold_only=on_hold_only,
        award=award,
        honor_level=honor_level,
        sort=sort,
        seed_run_id=seed_run_id,
    )


@api_v1.put("/recommendations/{candidate_id}/metadata")
def api_update_candidate_metadata(candidate_id: int, payload: CandidateMetadataIn):
    return update_candidate_metadata(candidate_id, payload)


@api_v1.put("/recommendations/{candidate_id}/loan")
def api_upsert_candidate_loan(candidate_id: int, payload: BookLoanIn):
    return upsert_candidate_loan(candidate_id, payload)


@api_v1.post("/recommendations/{candidate_id}/loan/return")
def api_return_candidate_loan(candidate_id: int):
    return return_candidate_loan(candidate_id)


@api_v1.put("/reading-history/{read_id}/loan")
def api_upsert_reading_history_loan(read_id: int, payload: BookLoanIn):
    return upsert_reading_history_loan(read_id, payload)


@api_v1.post("/reading-history/{read_id}/loan/return")
def api_return_reading_history_loan(read_id: int):
    return return_reading_history_loan(read_id)


@api_v1.get("/recommendations/{candidate_id}/awards")
def api_list_candidate_awards(candidate_id: int):
    return list_candidate_awards(candidate_id)


@api_v1.post("/recommendations/{candidate_id}/awards")
def api_create_candidate_award(candidate_id: int, payload: BookAwardIn):
    return create_candidate_award(candidate_id, payload)


@api_v1.put("/recommendations/{candidate_id}/awards/{award_id}")
def api_update_candidate_award(
    candidate_id: int, award_id: int, payload: BookAwardIn
):
    return update_candidate_award(candidate_id, award_id, payload)


@api_v1.delete("/recommendations/{candidate_id}/awards/{award_id}")
def api_delete_candidate_award(candidate_id: int, award_id: int):
    return delete_candidate_award(candidate_id, award_id)


@api_v1.get("/reading-history/{read_id}/awards")
def api_list_reading_history_awards(read_id: int):
    return list_reading_history_awards(read_id)


@api_v1.post("/reading-history/{read_id}/awards")
def api_create_reading_history_award(read_id: int, payload: BookAwardIn):
    return create_reading_history_award(read_id, payload)


@api_v1.put("/reading-history/{read_id}/awards/{award_id}")
def api_update_reading_history_award(
    read_id: int, award_id: int, payload: BookAwardIn
):
    return update_reading_history_award(read_id, award_id, payload)


@api_v1.delete("/reading-history/{read_id}/awards/{award_id}")
def api_delete_reading_history_award(read_id: int, award_id: int):
    return delete_reading_history_award(read_id, award_id)


@api_v1.post("/recommendations/bulk-feedback")
def api_bulk_feedback(payload: BulkFeedbackIn):
    return _apply_bulk_feedback(payload, source="api_v1")


@api_v1.post("/recommendations/bulk-undo")
def api_bulk_undo_feedback(payload: BulkUndoFeedbackIn):
    return _apply_bulk_undo_feedback(payload, source="api_v1_undo")


@api_v1.post("/recommendations/{candidate_id}/feedback")
def api_feedback(candidate_id: int, payload: FeedbackIn):
    return _apply_feedback(candidate_id, payload, source="api_v1")


@api_v1.post("/recommendations/{candidate_id}/undo")
def api_undo_feedback(candidate_id: int, payload: UndoFeedbackIn):
    return _apply_undo_feedback(candidate_id, payload, source="api_v1_undo")


@api_v1.post("/recommendations/{candidate_id}/read")
def api_mark_recommendation_read(candidate_id: int, payload: MarkReadIn):
    return mark_recommendation_read(candidate_id, payload)


@api_v1.post("/telemetry/events")
def api_telemetry_events(payload: TelemetryBatchIn):
    return telemetry_events(payload)


@api_v1.post("/recommendations/{candidate_id}/import")
async def api_import_librarr(candidate_id: int, payload: Annotated[LibrarrImportIn | None, Body()] = None):
    return await import_librarr(candidate_id, payload)


@api_v1.get("/sources")
def api_sources():
    return list_sources()


@api_v1.post("/sources/preview")
async def api_source_preview(payload: SourcePreviewIn):
    return await source_preview(payload)


@api_v1.post("/sources")
def api_add_source(payload: SourceIn):
    return add_source(payload)


@api_v1.get("/sources/opml")
def api_export_opml_sources():
    return export_opml_sources()


@api_v1.post("/sources/opml", openapi_extra=_OPML_IMPORT_OPENAPI_EXTRA)
async def api_import_opml(
    request: Request,
    lifecycle: Annotated[str | None, Query()] = None,
    include_genres: Annotated[list[str] | None, Query()] = None,
    exclude_genres: Annotated[list[str] | None, Query()] = None,
    override_metadata: Annotated[bool, Query()] = False,
):
    return await import_opml(
        request,
        lifecycle=lifecycle,
        include_genres=include_genres,
        exclude_genres=exclude_genres,
        override_metadata=override_metadata,
    )


@api_v1.put("/sources/bulk-toggle")
def api_bulk_toggle_sources(payload: SourceBulkToggleIn):
    return bulk_toggle_sources(payload)


@api_v1.put("/sources/{source_id}/toggle")
def api_toggle_source(source_id: int):
    return toggle_source(source_id)


@api_v1.put("/sources/schedule")
def api_update_source_schedule(payload: SourceScheduleIn):
    return update_source_schedule(payload)


@api_v1.put("/sources/{source_id}")
def api_update_source(source_id: int, payload: SourceUpdateIn):
    return update_source(source_id, payload)


@api_v1.post("/sources/{source_id}/refresh")
def api_refresh_source(source_id: int):
    return refresh_source(source_id)


@api_v1.post("/import/goodreads/rss")
async def api_goodreads_rss(payload: UrlIn):
    return await goodreads_rss(payload)


@api_v1.post("/sync")
def api_sync():
    return sync()


@api_v1.post("/score")
def api_score():
    return score()


@api_v1.get("/associations/settings")
def api_association_settings():
    return association_settings()


@api_v1.get("/associations/runs")
def api_association_runs(limit: Annotated[int, Query(ge=1, le=100)] = 20):
    return association_runs(limit=limit)


@api_v1.post("/associations/{provider}/run")
def api_run_associations(provider: str):
    return run_associations(provider)


@api_v1.post("/associations/google_books/preview")
async def api_preview_google_book_associations():
    return await preview_google_book_associations()


@api_v1.get("/jobs/{job_id}")
def api_job(job_id: str):
    return job(job_id)


@api_v1.get("/librarr/search")
async def api_librarr_search(
    q: Annotated[str, Query(min_length=2, max_length=200)],
    media_type: Annotated[str, Query()] = "audiobook",
):
    return await search_librarr(q=q, media_type=media_type)


@api_v1.get("/librarr/search/stream")
async def api_librarr_search_stream(
    q: Annotated[str, Query(min_length=2, max_length=200)],
    media_type: Annotated[str, Query()] = "audiobook",
):
    return await stream_librarr_search(q=q, media_type=media_type)


@api_v1.post("/librarr/download")
async def api_librarr_download(payload: LibrarrDownloadIn):
    return await download_librarr(payload)


app.include_router(api_v1)

_SWAGGER_UI_ASSET_DIR = Path(__file__).resolve().parent / "static" / "swagger_ui"
_SWAGGER_UI_ASSETS: dict[str, tuple[str, str]] = {
    "swagger-ui-bundle.js": ("swagger-ui-bundle.js", "application/javascript; charset=utf-8"),
    "swagger-ui.css": ("swagger-ui.css", "text/css; charset=utf-8"),
}
_OPENAPI_HTTP_METHODS: frozenset[str] = frozenset({
    "get",
    "put",
    "post",
    "delete",
    "options",
    "head",
    "patch",
    "trace",
})


@lru_cache(maxsize=1)
def _public_v1_openapi_schema() -> dict[str, Any]:
    schema = get_openapi(
        title="Bookward API",
        version="1",
        description=(
            "Public versioned HTTP API for Bookward automations and integrations. "
            "Authenticate requests with a personal API token via "
            "`Authorization: Bearer <token>` or `X-API-Key: <token>`."
        ),
        routes=api_v1.routes,
    )
    components = schema.setdefault("components", {})
    security_schemes = components.setdefault("securitySchemes", {})
    security_schemes.setdefault("HTTPBearer", {"type": "http", "scheme": "bearer"})
    security_schemes["APIKeyHeader"] = {
        "type": "apiKey",
        "in": "header",
        "name": "X-API-Key",
    }
    for path_item in schema.get("paths", {}).values():
        if not isinstance(path_item, dict):
            continue
        for method_name, operation in path_item.items():
            if method_name.lower() in _OPENAPI_HTTP_METHODS and isinstance(operation, dict):
                operation["security"] = [{"HTTPBearer": []}, {"APIKeyHeader": []}]
    return schema


@lru_cache(maxsize=4)
def _load_swagger_ui_asset(asset_name: str) -> tuple[bytes, str] | None:
    asset = _SWAGGER_UI_ASSETS.get(asset_name)
    if asset is None:
        return None
    filename, media_type = asset
    return (_SWAGGER_UI_ASSET_DIR / filename).read_bytes(), media_type


@app.api_route("/api/v1/openapi.json", methods=["GET", "HEAD"], include_in_schema=False)
def api_v1_openapi():
    return JSONResponse(
        content=_public_v1_openapi_schema(),
        headers={"Cache-Control": "public, max-age=300"},
    )


@app.api_route("/api/v1/docs", methods=["GET", "HEAD"], include_in_schema=False)
def api_v1_swagger_ui():
    response = get_swagger_ui_html(
        openapi_url="/api/v1/openapi.json",
        title="Bookward API — Swagger UI",
        swagger_js_url="/api/v1/docs/assets/swagger-ui-bundle.js",
        swagger_css_url="/api/v1/docs/assets/swagger-ui.css",
        swagger_favicon_url="/favicon.svg",
        swagger_ui_parameters={"persistAuthorization": True},
    )
    response.headers["Cache-Control"] = "public, max-age=300"
    return response


@app.api_route(
    "/api/v1/docs/assets/{asset_name:path}",
    methods=["GET", "HEAD"],
    include_in_schema=False,
)
def api_v1_swagger_ui_asset(asset_name: str):
    loaded = _load_swagger_ui_asset(asset_name)
    if loaded is None:
        raise HTTPException(status_code=404, detail="Not found")
    content, media_type = loaded
    return Response(
        content=content,
        media_type=media_type,
        headers={"Cache-Control": "public, max-age=86400"},
    )
