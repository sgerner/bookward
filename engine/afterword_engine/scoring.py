import asyncio
import itertools
import json
import logging
import time
import uuid
from datetime import UTC, datetime

import numpy as np

from .book_reference import REFERENCE_SHA256, configured_book_reference
from .open_catalog import CATALOG_SHA256, SUBJECTS_SHA256, configured_open_catalog
from .reader_model import MODEL_SHA256, configured_reader_model
from .catalog_ratings import attach_catalog_rating
from .config import settings
from .database import (
    JobClaimError,
    RestoreEpochError,
    SupersededEmbeddingTargetError,
    candidate_defer_return_sql,
    candidate_without_user_links_sql,
    connect,
    fenced_async,
    is_on_shortlist,
    rows,
    transaction,
    verify_connection_restore_fence,
    verify_restore_fence,
)
from .embeddings import (
    EmbeddingTargetFence,
    EmbeddingTargetSupersededError,
    LocalHashingEmbedder,
    active_embedding_target_fence,
    content_hash,
    embedding_target_fence_scope,
    get_embedder,
    read_embedding_target_fence,
    vector_blob,
    verify_embedding_target_fence,
)
from .identity import (
    AsymmetricIdentityLookup,
    ReadIdentityIndex,
    book_identity,
    book_openlibrary_work_id,
    book_row_exact_and_prefix_match_keys,
    candidate_quality_identity_projection,
    normalize_key,
)
from .isbn import isbn_parts
from .jobs import (
    fenced_write_transaction,
    run_fenced_write_stage,
    verify_active_job_claim,
)
from .ranking import (
    LOCAL_CONFIDENCE_MIN_RATINGS,
    calibrate_publication_era_with_profile,
    rank_candidates,  # noqa: F401 - re-exported for callers/tests
    rank_candidates_with_profile,
    short_local_history_limit,
)
from .read_profile import ReadProfile, prepare_read_profile
from .rebuild_scheduling import queued_score_job_id, score_input_revision
from .read_dates import normalized_date_sql
from .lexical import (
    document,
    uses_short_semantic_model,
    vectors_use_local_words,
    vectors_use_semantic_model,
    vectors_use_short_semantic_model,
)
from .tenancy import ProfileDeletedError

SCORING_BATCH_SIZE = 256
_WORKER_YIELD_SECONDS = 0.0002
LOGGER = logging.getLogger(__name__)
GOODREADS_TO_READ_EXPLANATION = "On your Goodreads to-read shelf"
STORYGRAPH_TO_READ_EXPLANATION = "On your StoryGraph to-read shelf"
COMBINED_TO_READ_EXPLANATION = "On your Goodreads and StoryGraph to-read shelves"
TO_READ_SHELF_PROVIDER_ORDER: tuple[tuple[str, str], ...] = (
    ("goodreads", "Goodreads"),
    ("storygraph", "StoryGraph"),
    ("bookwyrm", "BookWyrm"),
    ("calibre", "Calibre"),
    ("openlibrary", "Open Library"),
    ("openreads", "OpenReads"),
    ("librarything", "LibraryThing"),
    ("hardcover", "Hardcover"),
    ("fable", "Fable"),
    ("custom_csv", "Custom CSV"),
    ("epub_metadata", "EPUB / OPF"),
    ("libby", "Libby"),
)
TO_READ_SHELF_PROVIDER_LABELS: dict[str, str] = dict(TO_READ_SHELF_PROVIDER_ORDER)
VALID_TO_READ_SHELF_PROVIDERS: frozenset[str] = frozenset(TO_READ_SHELF_PROVIDER_LABELS)
SHELF_SOURCE_TO_PROVIDER: dict[str, str] = {
    "goodreads_csv": "goodreads",
    "goodreads_rss": "goodreads",
    "legacy": "goodreads",
    "storygraph_csv": "storygraph",
    "bookwyrm_csv": "bookwyrm",
    "calibre_csv": "calibre",
    "calibre_db": "calibre",
    "openlibrary_csv": "openlibrary",
    "openreads_csv": "openreads",
    "librarything_tsv": "librarything",
    "hardcover_csv": "hardcover",
    "fable_csv": "fable",
    "custom_csv": "custom_csv",
    "epub_metadata": "epub_metadata",
    "libby_timeline": "libby",
}


def to_read_shelf_provider(raw_source: object) -> str:
    source_key = str(raw_source or "").strip()
    return SHELF_SOURCE_TO_PROVIDER.get(source_key, "goodreads")


def format_to_read_shelf_explanation(providers) -> str:
    provider_set = {
        str(item)
        for item in providers
        if str(item) in VALID_TO_READ_SHELF_PROVIDERS
    }
    ordered_labels = [
        label
        for slug, label in TO_READ_SHELF_PROVIDER_ORDER
        if slug in provider_set
    ]
    if not ordered_labels:
        return GOODREADS_TO_READ_EXPLANATION
    if len(ordered_labels) == 1:
        return f"On your {ordered_labels[0]} to-read shelf"
    if len(ordered_labels) == 2:
        return f"On your {ordered_labels[0]} and {ordered_labels[1]} to-read shelves"
    leading = ", ".join(ordered_labels[:-1])
    return f"On your {leading}, and {ordered_labels[-1]} to-read shelves"


def _build_to_read_shelf_explanation_map() -> dict[str, tuple[str, ...]]:
    slugs = [slug for slug, _label in TO_READ_SHELF_PROVIDER_ORDER]
    mapping: dict[str, tuple[str, ...]] = {}
    for size in range(1, len(slugs) + 1):
        for combo in itertools.combinations(slugs, size):
            canonical = tuple(sorted(combo))
            mapping[format_to_read_shelf_explanation(combo)] = canonical
    return mapping


TO_READ_SHELF_EXPLANATION_PROVIDERS: dict[str, tuple[str, ...]] = (
    _build_to_read_shelf_explanation_map()
)
TO_READ_SHELF_EXPLANATIONS: frozenset[str] = frozenset(
    TO_READ_SHELF_EXPLANATION_PROVIDERS
)


async def _checkpoint_stage(*, for_write: bool = True) -> None:
    """Yield to the event loop and enforce cancellation, claim, and restore fencing."""
    await asyncio.sleep(0)
    verify_restore_fence(for_write=for_write)
    if for_write:
        verify_active_job_claim()


class _CachedVectorList(list):
    """Vector list carrying precomputed document hashes and SQLite cache metadata."""

    __slots__ = (
        "entity_type",
        "embedding_backend",
        "embedding_model",
        "document_hashes",
        "embedding_rows",
        "queried_ids",
    )

    def __init__(
        self,
        iterable=(),
        *,
        entity_type=None,
        embedding_backend=None,
        embedding_model=None,
        document_hashes=None,
        embedding_rows=None,
        queried_ids=None,
    ):
        super().__init__(iterable)
        self.entity_type = entity_type
        self.embedding_backend = embedding_backend
        self.embedding_model = embedding_model
        self.document_hashes = document_hashes if document_hashes is not None else {}
        self.embedding_rows = embedding_rows if embedding_rows is not None else {}
        self.queried_ids = queried_ids if queried_ids is not None else frozenset()


def _lookup_cached_vectors_stage(
    entity_type,
    backend_name,
    model_name,
    items,
    *,
    force=False,
    persist=True,
    expected_dimensions=None,
    as_numpy=False,
):
    verify_restore_fence(for_write=bool(force and persist and items))
    if persist:
        verify_active_job_claim()
    vectors, missing = [None] * len(items), []

    cached_by_id = {}
    embedding_rows: dict[int, tuple[str, int]] = {}
    entity_ids = [int(item["id"]) for item in items]
    select_cols = (
        "entity_id,dimensions,content_hash"
        if force
        else "entity_id,vector,dimensions,content_hash"
    )
    # Keep the lookup bounded for large Goodreads imports while replacing the
    # per-item connection/query loop with a small number of batch reads.
    for start in range(0, len(entity_ids), 500):
        if start:
            time.sleep(_WORKER_YIELD_SECONDS)
        batch_ids = entity_ids[start : start + 500]
        if not batch_ids:
            continue
        placeholders = ",".join("?" for _ in batch_ids)
        for cached in rows(
            f"SELECT {select_cols} FROM embeddings "
            f"WHERE entity_type=? AND backend=? AND model=? "
            f"AND entity_id IN ({placeholders})",
            (entity_type, backend_name, model_name, *batch_ids),
        ):
            entity_id = int(cached["entity_id"])
            if not force:
                cached_by_id[entity_id] = cached
            try:
                stored_dims = (
                    0
                    if isinstance(cached["dimensions"], bool)
                    else int(cached["dimensions"] or 0)
                )
            except (TypeError, ValueError, OverflowError):
                stored_dims = 0
            embedding_rows[entity_id] = (
                str(cached["content_hash"] or ""),
                stored_dims,
            )
    if force and items and persist:
        with connect() as con:
            verify_connection_restore_fence(con, for_write=True)
            verify_active_job_claim(con)

    document_hashes: dict[int, str] = {}
    cached_dimensions = set()
    for index, item in enumerate(items):
        if index and index % 64 == 0:
            time.sleep(_WORKER_YIELD_SECONDS)
        entity_id = int(item["id"])
        text = document(item)
        digest = content_hash(text)
        document_hashes[entity_id] = digest
        cached = None if force else cached_by_id.get(entity_id)
        if cached and cached["content_hash"] == digest:
            vector = _cached_vector_values(cached, as_numpy=as_numpy)
            if vector is not None:
                if expected_dimensions is not None and len(vector) != expected_dimensions:
                    raise ValueError(
                        "Cached embedding dimensions differ from expected dimensions; "
                        "rebuild the affected cache"
                    )
                vectors[index] = vector
                cached_dimensions.add(len(vector))
                continue
        missing.append((index, item, text, digest))
    if len(cached_dimensions) > 1:
        raise ValueError("Cached embedding dimensions are inconsistent; rebuild the affected cache")
    return (
        vectors,
        missing,
        cached_dimensions,
        document_hashes,
        embedding_rows,
        frozenset(entity_ids),
    )


def _finalize_cached_vectors_stage(
    entity_type,
    backend_name,
    model_name,
    vectors,
    missing,
    generated,
    cached_dimensions,
    embedding_rows=None,
    *,
    persist=True,
    expected_dimensions=None,
    as_numpy=False,
    expected_fence: EmbeddingTargetFence | None = None,
):
    verify_restore_fence(for_write=bool(persist))
    if persist:
        verify_active_job_claim()
    raw_generated = generated
    if len(raw_generated) != len(missing):
        raise ValueError("Embedding provider returned the wrong number of vectors")
    if persist:
        validated_generated, dimensions, blobs = _provider_vector_values(
            raw_generated, include_blobs=True, as_numpy=as_numpy
        )
    else:
        validated_generated, dimensions = _provider_vector_values(
            raw_generated, as_numpy=as_numpy
        )
        blobs = None
    if isinstance(raw_generated, list):
        while raw_generated:
            del raw_generated[-128:]
            if raw_generated:
                time.sleep(_WORKER_YIELD_SECONDS)
    if not dimensions:
        raise ValueError("Embedding provider returned invalid or inconsistent vectors")
    if expected_dimensions is not None and dimensions != expected_dimensions:
        raise ValueError(
            "Embedding provider dimensions differ from expected dimensions; "
            "rebuild the affected cache"
        )
    if cached_dimensions and dimensions not in cached_dimensions:
        raise ValueError(
            "Embedding provider dimensions differ from valid cached vectors; rebuild the full cache"
        )
    if persist:
        cache_rows = []
        persisted_rows: dict[int, tuple[str, int]] = {}
        for (index, item, _text, digest), vector, blob in zip(
            missing, validated_generated, blobs
        ):
            entity_id = int(item["id"])
            vectors[index] = vector
            cache_rows.append(
                (
                    entity_type,
                    item["id"],
                    backend_name,
                    model_name,
                    blob,
                    len(vector),
                    digest,
                )
            )
            persisted_rows[entity_id] = (digest, len(vector))
        with fenced_write_transaction(
            expected_fence=expected_fence,
            check_embedding_target=True,
        ) as con:
            for start in range(0, len(cache_rows), 64):
                if start:
                    verify_active_job_claim(con)
                    time.sleep(_WORKER_YIELD_SECONDS)
                con.executemany(
                    "INSERT INTO embeddings(entity_type,entity_id,backend,model,vector,dimensions,content_hash) "
                    "VALUES(?,?,?,?,?,?,?) ON CONFLICT(entity_type,entity_id,backend,model) "
                    "DO UPDATE SET vector=excluded.vector,dimensions=excluded.dimensions,"
                    "content_hash=excluded.content_hash,updated_at=CURRENT_TIMESTAMP",
                    cache_rows[start : start + 64],
                )
        if isinstance(embedding_rows, dict):
            embedding_rows.update(persisted_rows)
    else:
        for (index, _item, _text, _digest), vector in zip(missing, validated_generated):
            vectors[index] = vector
    if isinstance(cached_dimensions, set):
        cached_dimensions.add(dimensions)
    return vectors


@fenced_async
async def cached_vectors(
    embedder,
    entity_type,
    items,
    *,
    force=False,
    persist=True,
    expected_dimensions=None,
    expected_fence: EmbeddingTargetFence | None = None,
    _as_numpy=False,
):
    if expected_dimensions is not None and (
        isinstance(expected_dimensions, bool)
        or not isinstance(expected_dimensions, int)
        or expected_dimensions <= 0
    ):
        raise ValueError("Expected embedding dimensions must be a positive integer")
    if persist:
        verify_active_job_claim()
    if not items:
        return _CachedVectorList(
            [],
            entity_type=entity_type,
            embedding_backend=embedder.name,
            embedding_model=embedder.model,
        )

    (
        vectors,
        missing,
        cached_dimensions,
        document_hashes,
        embedding_rows,
        queried_ids,
    ) = await asyncio.to_thread(
        _lookup_cached_vectors_stage,
        entity_type,
        embedder.name,
        embedder.model,
        items,
        force=force,
        persist=persist,
        expected_dimensions=expected_dimensions,
        as_numpy=_as_numpy,
    )
    if missing:
        use_numpy_embed = (
            bool(_as_numpy)
            and isinstance(embedder, LocalHashingEmbedder)
            and "embed" not in embedder.__dict__
            and "_embed_sync" not in embedder.__dict__
            and type(embedder).embed is LocalHashingEmbedder.embed
        )
        if persist:
            for start in range(0, len(missing), 64):
                await _checkpoint_stage(for_write=True)
                batch_missing = missing[start : start + 64]
                batch_texts = [entry[2] for entry in batch_missing]
                batch_generated = list(
                    await (
                        embedder._embed_numpy(batch_texts)
                        if use_numpy_embed
                        else embedder.embed(batch_texts)
                    )
                )
                await _checkpoint_stage(for_write=True)
                vectors = await run_fenced_write_stage(
                    _finalize_cached_vectors_stage,
                    entity_type,
                    embedder.name,
                    embedder.model,
                    vectors,
                    batch_missing,
                    batch_generated,
                    cached_dimensions,
                    embedding_rows,
                    persist=True,
                    expected_dimensions=expected_dimensions,
                    as_numpy=_as_numpy,
                    expected_fence=expected_fence,
                )
        else:
            generated = []
            for start in range(0, len(missing), 64):
                await _checkpoint_stage(for_write=False)
                batch_texts = [entry[2] for entry in missing[start : start + 64]]
                generated.extend(
                    await (
                        embedder._embed_numpy(batch_texts)
                        if use_numpy_embed
                        else embedder.embed(batch_texts)
                    )
                )
            await _checkpoint_stage(for_write=False)
            vectors = await asyncio.to_thread(
                _finalize_cached_vectors_stage,
                entity_type,
                embedder.name,
                embedder.model,
                vectors,
                missing,
                generated,
                cached_dimensions,
                embedding_rows,
                persist=False,
                expected_dimensions=expected_dimensions,
                as_numpy=_as_numpy,
            )
    return _CachedVectorList(
        vectors,
        entity_type=entity_type,
        embedding_backend=embedder.name,
        embedding_model=embedder.model,
        document_hashes=document_hashes,
        embedding_rows=embedding_rows,
        queried_ids=queried_ids,
    )


def _vector_dimensions(vectors):
    """Return the established dimension for a validated vector set, if any."""
    if not vectors:
        return None
    dimensions = {len(vector) for vector in vectors}
    if len(dimensions) != 1 or next(iter(dimensions)) <= 0:
        raise ValueError("Embedding dimensions are inconsistent; rebuild the affected cache")
    return next(iter(dimensions))


def _cached_vector_values(cached, *, as_numpy: bool = False):
    """Decode a cached float32 vector only when its stored shape is trustworthy."""
    try:
        raw = bytes(cached["vector"])
        dimensions = cached["dimensions"]
        if isinstance(dimensions, bool) or not isinstance(dimensions, int):
            return None
        if dimensions <= 0 or not raw or len(raw) % np.dtype(np.float32).itemsize:
            return None
        vector = np.frombuffer(raw, dtype=np.float32)
        if len(vector) != dimensions or not np.isfinite(vector).all():
            return None
        # Detach from SQLite's buffer and preserve intentional zero vectors.
        copied = vector.copy()
        return copied if as_numpy else copied.tolist()
    except (KeyError, TypeError, ValueError, OverflowError):
        return None


def _provider_vector_values(
    vectors, *, include_blobs: bool = False, as_numpy: bool = False
):
    """Validate and canonicalize provider output before any vector is persisted."""
    validated = []
    blobs = [] if include_blobs else None
    dimensions = None
    for idx, vector in enumerate(vectors):
        if idx and idx % 64 == 0:
            time.sleep(_WORKER_YIELD_SECONDS)
        try:
            with np.errstate(over="ignore", invalid="ignore"):
                array = np.asarray(vector, dtype=np.float32)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("Embedding provider returned invalid vectors") from exc
        if array.ndim != 1 or not len(array) or not np.isfinite(array).all():
            raise ValueError("Embedding provider returned invalid or inconsistent vectors")
        if dimensions is None:
            dimensions = len(array)
        elif len(array) != dimensions:
            raise ValueError("Embedding provider returned invalid or inconsistent vectors")
        if blobs is not None:
            blobs.append(array.tobytes())
        validated.append(array.copy() if as_numpy else array.tolist())
    if include_blobs:
        return validated, dimensions, blobs
    return validated, dimensions


def _filter_rated_reads(read_history) -> list[dict]:
    return [
        dict(row)
        for row in read_history
        if not bool(row.get("exclude_from_recommendations"))
        and isinstance(row.get("rating"), (int, float))
        and not isinstance(row.get("rating"), bool)
        and 0 < row["rating"] <= 5
    ]


def _scoring_quality_columns(con) -> str:
    """Use the same verified fields for single-book checks and the scoring job."""
    # Scoring can also run against historical schemas during an upgrade.
    has_ratings = any(col[1] == "catalog_rating" for col in con.execute("PRAGMA table_info(candidate_quality)"))
    rating_column = "q.catalog_rating" if has_ratings else "NULL"
    return (
        "COALESCE(q.openlibrary_work_id, '') AS quality_openlibrary_work_id, "
        "COALESCE(q.work_id, '') AS quality_work_id, "
        "COALESCE(q.provider, '') AS quality_provider, "
        "COALESCE(q.provider_id, '') AS quality_provider_id, "
        f"{rating_column} AS _catalog_rating, "
        "COALESCE(q.isbn13, '') AS quality_isbn13, "
        "COALESCE(q.isbn10, '') AS quality_isbn10, "
        "COALESCE(q.isbn_verified, 0) AS quality_isbn_verified, "
        "COALESCE(q.quality_status, '') AS quality_status, "
        "COALESCE(q.audit_version, '') AS quality_audit_version, "
        "COALESCE(q.flags_json, '[]') AS flags_json, "
        "CASE WHEN COALESCE(q.quality_score, 0)>0 THEN q.quality_score "
        "WHEN q.quality_status='accepted' THEN 0.85 ELSE 0 END AS catalog_confidence"
    )


_SCORE_BOOK_FIELDS = (
    "title", "author", "description", "genres", "isbn13", "isbn10", "normalized_key",
    "release_date", "date_kind", "status", "source_id", "source_url",
)
_SCORE_INPUT_FIELDS = _SCORE_BOOK_FIELDS + (
    "defer_return_status",
    "source_name", "source_weight", "source_enabled", "quality_openlibrary_work_id",
    "quality_work_id", "quality_provider", "quality_provider_id", "_catalog_rating",
    "quality_isbn13", "quality_isbn10", "quality_isbn_verified", "quality_status",
    "quality_audit_version", "flags_json", "catalog_confidence",
)


def _scoring_candidate_query(columns: str, quality_columns: str) -> str:
    return (
        f"SELECT {columns}, COALESCE(s.name, '') AS source_name, "
        "COALESCE(s.weight, 1.0) AS source_weight, COALESCE(s.enabled, 0) AS source_enabled, "
        f"{quality_columns} FROM candidates c "
        "LEFT JOIN sources s ON s.id=c.source_id "
        "LEFT JOIN candidate_quality q ON q.candidate_id=c.id "
    )


def _score_input_key(row) -> tuple:
    # Capture raw fields before choosing a secondary source or attaching ratings.
    # A note edit is harmless. The timestamp alone can miss a same-second import.
    return tuple(row[field] for field in _SCORE_INPUT_FIELDS)


def _changed_score_inputs(con, originals, vectors, backend, model) -> set[int]:
    """Recheck identity and catalog edits inside the same transaction as the writes."""
    ids = list(originals)
    changed: set[int] = set()
    columns = "c.id," + ",".join(f"c.{field}" for field in _SCORE_BOOK_FIELDS)
    columns += f",{candidate_defer_return_sql(con)} AS defer_return_status"
    query = _scoring_candidate_query(columns, _scoring_quality_columns(con))
    hashes = getattr(vectors, "document_hashes", None) or {}
    for start in range(0, len(ids), SCORING_BATCH_SIZE):
        verify_active_job_claim(con)
        page = ids[start : start + SCORING_BATCH_SIZE]
        marks = ",".join("?" for _ in page)
        current = {r["id"]: r for r in con.execute(query + f"WHERE c.id IN ({marks})", page)}
        for cid in page:
            row = current.get(cid)
            if row is not None and _score_input_key(row) == originals[cid]:
                continue
            changed.add(cid)
            # An embedding request can finish after a delete or replacement.
            # Do not leave that book's stale vector available as a fallback or
            # erase a newer vector written by another worker.
            old_hash = hashes.get(cid)
            if old_hash and (row is None or content_hash(document(dict(row))) != old_hash):
                con.execute(
                    "DELETE FROM embeddings WHERE entity_type='candidate' AND entity_id=? "
                    "AND backend=? AND model=? AND content_hash=?",
                    (cid, backend, model, old_hash),
                )
    return changed


def _load_scoring_inputs_stage(*, expected_fence: EmbeddingTargetFence | None = None):
    verify_restore_fence(for_write=True)
    verify_active_job_claim()
    with connect() as con:
        verify_connection_restore_fence(con, for_write=True)
        verify_active_job_claim(con)
        fence = (
            expected_fence
            if expected_fence is not None
            else active_embedding_target_fence()
        )
        if fence is None:
            fence = read_embedding_target_fence(con)
        else:
            verify_embedding_target_fence(con, fence)
        quality_columns = _scoring_quality_columns(con)
        defer_return = candidate_defer_return_sql(con)
        pending_score = queued_score_job_id(con)
        pending_score_revision = score_input_revision(con)
    read_history = rows("SELECT * FROM reads ORDER BY id")
    reads = _filter_rated_reads(read_history)
    read_metadata_rows = rows(
        "SELECT read_id,verified_work_id,identity_provider,identity_provider_id,identity_hash "
        "FROM read_metadata WHERE verified_work_id!=''"
    )
    from .ingestion import (
        apply_eligible_source_attribution,
        attach_verified_read_subjects,
        has_candidate_sources_table,
        read_identity_rows_with_current_verified_work_ids,
        resolve_eligible_candidate_sources,
    )
    from .event_reversals import (
        active_dnf_candidate_sql,
        active_rejected_candidate_sql,
        event_active_embedding_signal_sql,
        feedback_active_sql,
    )
    from .quality import (
        _projected_verified_identity_row,
        active_decision_identity_index,
        recover_stale_hidden_candidates,
        with_read_candidate_isbns,
    )

    read_identity_history = read_identity_rows_with_current_verified_work_ids(
        read_history, read_metadata_rows
    )
    read_history = None
    read_metadata_rows = None
    time.sleep(_WORKER_YIELD_SECONDS)
    read_history_keys: list[tuple[set[tuple[str, ...]], set[tuple[str, ...]]]] = []
    read_identity_index = ReadIdentityIndex.from_reads(
        read_identity_history, row_keys_out=read_history_keys
    )
    read_identity_index = with_read_candidate_isbns(read_identity_index)
    time.sleep(_WORKER_YIELD_SECONDS)
    with fenced_write_transaction(
        expected_fence=fence,
        check_embedding_target=True,
    ) as con:
        recover_stale_hidden_candidates(con)
    time.sleep(0.0002)
    cs_enabled_clause = (
        "    OR EXISTS ("
        "        SELECT 1 FROM candidate_sources cs "
        "        JOIN sources s2 ON s2.id=cs.source_id "
        "        WHERE cs.candidate_id=c.id AND s2.enabled=1"
        "    )"
        if has_candidate_sources_table()
        else ""
    )
    candidates = rows(
        _scoring_candidate_query("c.*,NULL AS defer_return_status" if defer_return == "NULL" else "c.*", quality_columns)
        + "WHERE c.status IN ('saved','imported') "
        f"OR (c.status='maybe_later' AND {defer_return} IN ('saved','imported')) "
        "OR (c.status IN ('new','recommended','maybe_later') "
        "    AND q.quality_status='accepted' "
        f"    AND (COALESCE(s.enabled, 0)=1 {cs_enabled_clause})) "
        f"OR (({active_rejected_candidate_sql('c', 'f')} OR {active_dnf_candidate_sql('c', 'f')}) "
        "    AND q.quality_status='accepted' "
        f"    AND (COALESCE(s.enabled, 0)=1 {cs_enabled_clause}))"
    )
    source_gated_candidates = [
        item
        for item in candidates
        if item["status"] in {"new", "recommended", "maybe_later", "rejected", "dnf"}
        and not is_on_shortlist(item["status"], item.get("defer_return_status"))
    ]
    eligible_sources = resolve_eligible_candidate_sources(source_gated_candidates)
    discover_eligible_ids = {
        int(item["id"])
        for item in candidates
        if item["status"] in {"new", "recommended", "maybe_later"}
        and not is_on_shortlist(item["status"], item.get("defer_return_status"))
        and int(item["id"]) in eligible_sources
    }
    demote_ids = [
        int(item["id"])
        for item in rows("SELECT id FROM candidates WHERE status='recommended'")
        if int(item["id"]) not in discover_eligible_ids
    ]
    if demote_ids:
        with fenced_write_transaction(
            expected_fence=fence,
            check_embedding_target=True,
        ) as con:
            for start in range(0, len(demote_ids), 400):
                batch = demote_ids[start : start + 400]
                placeholders = ",".join("?" for _ in batch)
                con.execute(
                    f"""UPDATE candidates SET status='new', score=0, explanation='[]',
                    score_batch_id=NULL, updated_at=CURRENT_TIMESTAMP
                    WHERE status='recommended' AND id IN ({placeholders})""",
                    batch,
                )
    precomputed_candidate_keys: dict[
        int, tuple[set[tuple[str, ...]], set[tuple[str, ...]]]
    ] = {}
    batch_index_keys_by_id: dict[
        int, tuple[set[tuple[str, ...]], set[tuple[str, ...]]]
    ] = {}
    unread_candidates = []
    time.sleep(_WORKER_YIELD_SECONDS)
    for idx, item in enumerate(candidates):
        if idx and idx % 64 == 0:
            time.sleep(_WORKER_YIELD_SECONDS)
        is_saved_or_imported = is_on_shortlist(item["status"], item.get("defer_return_status"))
        eligible_source = (
            None
            if is_saved_or_imported
            else eligible_sources.get(int(item["id"]))
        )
        if not is_saved_or_imported and eligible_source is None:
            continue
        projected_item = _projected_verified_identity_row(item)
        candidate_keys = book_row_exact_and_prefix_match_keys(projected_item)
        if read_identity_index.matches(projected_item, candidate_keys=candidate_keys):
            continue
        precomputed_candidate_keys[int(item["id"])] = candidate_keys
        unread_candidates.append((item, is_saved_or_imported, eligible_source, candidate_keys))
    time.sleep(0.0002)
    decision_index = active_decision_identity_index(
        precomputed_keys=precomputed_candidate_keys
    )
    time.sleep(0.0002)
    candidate_keys_by_id: dict[
        int, tuple[set[tuple[str, ...]], set[tuple[str, ...]]]
    ] = {}
    eligible_candidates = []
    original_inputs: dict[int, tuple] = {}
    for idx, (
        item,
        is_saved_or_imported,
        eligible_source,
        candidate_keys,
    ) in enumerate(unread_candidates):
        if idx and idx % 64 == 0:
            time.sleep(_WORKER_YIELD_SECONDS)
        if item.get("status") == "new" and decision_index.matches_keys(
            *candidate_keys
        ):
            continue
        cid = int(item["id"])
        candidate_keys_by_id[cid] = candidate_keys
        original_inputs[cid] = _score_input_key(item)
        attributed_item = (
            dict(item)
            if is_saved_or_imported
            else apply_eligible_source_attribution(dict(item), eligible_source)
        )
        if attributed_item.get("source_url") == item.get("source_url") or "/works/ol" not in (
            str(attributed_item.get("source_url") or "") + str(item.get("source_url") or "")
        ).casefold():
            batch_index_keys_by_id[cid] = candidate_keys
        eligible_candidates.append(attributed_item)
    unread_candidates = None
    precomputed_candidate_keys = None
    decision_index = None
    read_identity_index = None
    eligible_sources = None
    source_gated_candidates = None
    candidates = eligible_candidates
    if not candidates:
        return None
    interaction_candidates = rows(
        f"""SELECT DISTINCT c.* FROM candidates c WHERE c.id IN (
            SELECT candidate_id FROM (
                SELECT e.candidate_id,
                       COALESCE(
                           CASE
                               WHEN e.event_type='read' AND e.metadata IS NOT NULL AND json_valid(e.metadata)
                               THEN datetime(json_extract(e.metadata, '$.rated_at'))
                           END,
                           e.occurred_at
                       ) AS occurred_at
                FROM recommendation_events e
                WHERE e.event_type IN ('save','reject','dnf','restore','read','librarr_import')
                  AND {event_active_embedding_signal_sql('e', 'uf', 'en', 'ufn')}
                UNION ALL
                SELECT f.candidate_id,f.created_at AS occurred_at FROM feedback f
                WHERE f.action IN ('save','reject','dnf','restore')
                  AND {feedback_active_sql('f')}
                  AND NOT EXISTS (
                    SELECT 1 FROM recommendation_events e
                    WHERE e.event_key='feedback:' || f.id
                  )
            ) ORDER BY datetime({normalized_date_sql('occurred_at')}) DESC LIMIT 5000
        ) ORDER BY c.id"""
    )
    candidate_items_by_id = {int(item["id"]): item for item in candidates}
    for item in interaction_candidates:
        candidate_items_by_id.setdefault(int(item["id"]), item)
    candidate_items = list(candidate_items_by_id.values())
    from .llm_scoring import attach_llm_scores
    from .publication_year_metadata import attach_publication_years

    with connect() as con:
        verify_connection_restore_fence(con, for_write=True)
        verify_active_job_claim(con)
        attach_verified_read_subjects(con, reads)
        attach_publication_years(con, reads, candidates)
        for candidate in candidates:
            if candidate.get("_catalog_rating"):
                attach_catalog_rating(candidate, candidate)
            candidate.pop("_catalog_rating", None)
        attach_llm_scores(candidates)
        shelf_rows = con.execute(
            "SELECT shelf, source, title, author, additional_authors, isbn, openlibrary_work_id "
            "FROM goodreads_shelf_items"
        ).fetchall()
    currently_reading_rows: list[dict] = []
    to_read_rows: list[dict] = []
    for srow in shelf_rows:
        sdict = dict(srow)
        if srow["shelf"] in {"currently-reading", "did-not-finish"}:
            currently_reading_rows.append(sdict)
        elif srow["shelf"] == "to-read":
            to_read_rows.append(sdict)
    currently_reading_lookup = AsymmetricIdentityLookup.from_rows(currently_reading_rows)
    to_read_lookup = AsymmetricIdentityLookup.from_rows(to_read_rows)

    projected_by_id = {
        int(projected_row["id"]): (projected_row, row_keys)
        for projected_row, row_keys in zip(read_identity_history, read_history_keys)
    }
    for read_idx, read_item in enumerate(reads):
        if read_idx and read_idx % 128 == 0:
            time.sleep(_WORKER_YIELD_SECONDS)
        projected_entry = projected_by_id.get(int(read_item["id"]))
        if projected_entry is None:
            continue
        projected_row, row_keys = projected_entry
        for field in (
            "quality_work_id",
            "quality_provider",
            "read_metadata_work_id",
            "read_metadata_identity_provider",
            "read_metadata_identity_provider_id",
            "read_metadata_identity_hash",
        ):
            if field in projected_row and field not in read_item:
                read_item[field] = projected_row[field]
        pub_work_id = book_openlibrary_work_id(
            {"publication_work_id": read_item.get("publication_work_id")}
        )
        pub_work_token = pub_work_id.removeprefix("/works/") if pub_work_id else ""
        if pub_work_token and ("work", "openlibrary", pub_work_token) not in row_keys[0]:
            row_keys = (
                {*row_keys[0], ("work", "openlibrary", pub_work_token)},
                row_keys[1],
            )
        read_item["_precomputed_identity_keys"] = row_keys
    projected_by_id = None
    read_history_keys = None

    return (
        fence,
        reads,
        read_identity_history,
        candidates,
        candidate_items,
        candidate_keys_by_id,
        batch_index_keys_by_id,
        to_read_lookup,
        currently_reading_lookup,
        original_inputs,
        pending_score,
        pending_score_revision,
    )


def _calibrate_scoring_era_stage(reads, read_vectors, candidates):
    verify_restore_fence(for_write=True)
    read_profile = prepare_read_profile(reads, read_vectors)
    era_fit = calibrate_publication_era_with_profile(read_profile, candidates)
    return read_profile, era_fit


def _apply_to_read_shelf_boost(
    candidate: dict,
    to_read_lookup: AsymmetricIdentityLookup,
    *,
    candidate_keys=None,
) -> tuple[bool, list[str]]:
    base_score = float(candidate["score"])
    matched_to_read_rows = to_read_lookup.matching_rows(
        candidate, candidate_keys=candidate_keys
    )
    on_to_read = bool(matched_to_read_rows)
    matched_providers: list[str] = []
    if on_to_read:
        matched_providers = sorted(
            {
                to_read_shelf_provider(srow.get("source"))
                for srow in matched_to_read_rows
            }
        )
        shelf_explanation = format_to_read_shelf_explanation(matched_providers)
        candidate["score"] = round(min(100.0, base_score + 10.0), 1)
        explanation = [
            item
            for item in (candidate.get("explanation") or [])
            if item not in TO_READ_SHELF_EXPLANATIONS
        ]
        explanation.insert(0, shelf_explanation)
        candidate["explanation"] = explanation
    candidate["base_score"] = base_score
    candidate["shelf_boost"] = round(float(candidate["score"]) - base_score, 1)
    candidate["on_goodreads_to_read"] = on_to_read
    return on_to_read, matched_providers


def _rank_scoring_candidates_stage(
    reads,
    read_vectors,
    candidates,
    candidate_items,
    all_candidate_vectors,
    era_fit,
    to_read_lookup,
    currently_reading_lookup,
    candidate_keys_by_id=None,
):
    verify_restore_fence(for_write=True)

    if (
        isinstance(era_fit, tuple)
        and len(era_fit) == 2
        and isinstance(era_fit[0], ReadProfile)
    ):
        read_profile, resolved_era_fit = era_fit
    else:
        read_profile = prepare_read_profile(reads, read_vectors)
        resolved_era_fit = era_fit

    vectors_by_id = {
        int(item["id"]): vector
        for item, vector in zip(candidate_items, all_candidate_vectors)
    }
    candidate_vectors = [vectors_by_id[int(item["id"])] for item in candidates]
    # Capture the files actually available to this pass. A short history or
    # an unrelated pool can yield no matches even with every index loaded.
    reference = configured_book_reference()
    model = configured_reader_model()
    catalog = configured_open_catalog()
    reference_availability = {
        "enabled": settings.community_ratings_enabled,
        "book_reference_sha256": REFERENCE_SHA256 if reference is not None else None,
        "reader_model_sha256": MODEL_SHA256 if model is not None else None,
        "open_catalog_sha256": CATALOG_SHA256 if catalog is not None else None,
        "library_subjects_sha256": SUBJECTS_SHA256 if getattr(catalog, "library", None) is not None else None,
    }
    ranked = rank_candidates_with_profile(
        read_profile,
        candidates,
        candidate_vectors,
        era_fit=resolved_era_fit,
        book_reference=reference,
        reader_model=model,
        open_catalog=catalog,
        reader_interests=True,
        calibrated_topics=read_profile.uses_local_topics,
        min_personal_ratings=LOCAL_CONFIDENCE_MIN_RATINGS if read_profile.uses_local_topics else None,
        short_local_history_through=short_local_history_limit(
            local=read_profile.uses_local_topics and settings.community_ratings_enabled,
            book_reference=reference,
            reader_model=model,
            open_catalog=catalog,
        ),
        short_semantic_history=(
            vectors_use_short_semantic_model(read_vectors)
            and vectors_use_short_semantic_model(all_candidate_vectors)
        ),
    )
    time.sleep(_WORKER_YIELD_SECONDS)
    candidate_inputs_by_id = {int(item["id"]): item for item in candidates}
    resolved_keys = candidate_keys_by_id if isinstance(candidate_keys_by_id, dict) else {}
    hidden_ids: list[int] = []
    scored_updates: list[tuple[dict, str, bool, list[str]]] = []
    planned_written: list[dict] = []
    planned_to_read_ids: list[int] = []
    planned_to_read_sources: dict[int, list[str]] = {}

    for idx, candidate in enumerate(ranked):
        if idx and idx % 32 == 0:
            time.sleep(_WORKER_YIELD_SECONDS)
        candidate_keys = resolved_keys.get(int(candidate["id"]))
        if candidate_keys is None:
            candidate_keys = book_row_exact_and_prefix_match_keys(candidate)
        if (
            currently_reading_lookup.matches(candidate, candidate_keys=candidate_keys)
            and candidate.get("status") in {"new", "recommended"}
        ):
            hidden_ids.append(int(candidate["id"]))
            continue
        on_to_read, matched_providers = _apply_to_read_shelf_boost(
            candidate,
            to_read_lookup,
            candidate_keys=candidate_keys,
        )
        scored_updates.append(
            (candidate, json.dumps(candidate["explanation"]), on_to_read, matched_providers)
        )
        planned_written.append(candidate)
        if on_to_read:
            cid = int(candidate["id"])
            planned_to_read_ids.append(cid)
            planned_to_read_sources[cid] = matched_providers

    return (
        vectors_by_id,
        candidate_inputs_by_id,
        hidden_ids,
        scored_updates,
        planned_written,
        planned_to_read_ids,
        planned_to_read_sources,
        reference_availability,
    )


def _evidence_cache_kwargs(
    read_vectors,
    all_candidate_vectors,
    backend_name: str,
    model_name: str,
) -> dict[str, object]:
    read_cache_matches = (
        getattr(read_vectors, "embedding_backend", None) == backend_name
        and getattr(read_vectors, "embedding_model", None) == model_name
    )
    candidate_cache_matches = (
        getattr(all_candidate_vectors, "embedding_backend", None) == backend_name
        and getattr(all_candidate_vectors, "embedding_model", None) == model_name
    )
    return {
        "exact_word_similarity": vectors_use_local_words(read_vectors),
        "semantic_interests": vectors_use_semantic_model(read_vectors),
        "read_document_hashes": getattr(read_vectors, "document_hashes", None),
        "candidate_document_hashes": getattr(
            all_candidate_vectors, "document_hashes", None
        ),
        "read_embedding_rows": (
            getattr(read_vectors, "embedding_rows", None)
            if read_cache_matches
            else None
        ),
        "candidate_embedding_rows": (
            getattr(all_candidate_vectors, "embedding_rows", None)
            if candidate_cache_matches
            else None
        ),
        "queried_read_ids": (
            getattr(read_vectors, "queried_ids", None)
            if read_cache_matches
            else None
        ),
        "queried_candidate_ids": (
            getattr(all_candidate_vectors, "queried_ids", None)
            if candidate_cache_matches
            else None
        ),
    }


def _compress_scoring_evidence_stage(
    *,
    captured_at: str,
    read_identity_history,
    reads,
    candidate_inputs_by_id,
    vectors_by_id,
    planned_written,
    planned_to_read_ids,
    planned_to_read_sources=None,
    reference_availability=None,
    read_vectors,
    all_candidate_vectors=None,
    backend_name: str,
    model_name: str,
):
    verify_restore_fence(for_write=True)
    if not planned_written:
        return None, set(), False
    planned_written_ids = {int(item["id"]) for item in planned_written}
    written_inputs = [
        candidate_inputs_by_id[candidate_id]
        for candidate_id in candidate_inputs_by_id
        if candidate_id in planned_written_ids
    ]
    written_vectors = {
        candidate_id: vectors_by_id[candidate_id]
        for candidate_id in planned_written_ids
    }
    try:
        from .scoring_evidence import (
            build_scoring_batch_evidence,
            compress_scoring_batch_evidence,
            find_identical_scoring_batch,
        )

        evidence = build_scoring_batch_evidence(
            None,
            captured_at=captured_at,
            read_history=read_identity_history,
            rated_reads=reads,
            candidates=written_inputs,
            ranked=planned_written,
            read_vectors=read_vectors,
            candidate_vectors=written_vectors,
            backend=backend_name,
            model=model_name,
            scoring_batch_size=SCORING_BATCH_SIZE,
            to_read_candidate_ids=planned_to_read_ids,
            to_read_candidate_sources=planned_to_read_sources,
            reference_availability=reference_availability,
            **_evidence_cache_kwargs(
                read_vectors,
                all_candidate_vectors,
                backend_name,
                model_name,
            ),
        )
        with connect() as con:
            reuse_batch_id = find_identical_scoring_batch(con, evidence)
        if reuse_batch_id is None:
            compress_scoring_batch_evidence(evidence)
        else:
            dict.__setitem__(evidence, "_reuse_batch_id", reuse_batch_id)
        return evidence, planned_written_ids, False
    except (
        RestoreEpochError,
        ProfileDeletedError,
        JobClaimError,
        EmbeddingTargetSupersededError,
        SupersededEmbeddingTargetError,
    ):
        raise
    except Exception:
        return None, planned_written_ids, True


def _persist_scores_stage(
    *,
    batch_id: str,
    captured_at: str,
    hidden_ids: list[int],
    scored_updates: list[tuple[dict, str, bool]],
    precompressed_evidence,
    planned_written_ids: set[int],
    evidence_failed: bool,
    reference_availability=None,
    pending_score=None,
    pending_score_revision=0,
    read_identity_history,
    reads,
    candidate_inputs_by_id,
    original_inputs,
    vectors_by_id,
    read_vectors,
    all_candidate_vectors=None,
    backend_name: str,
    model_name: str,
    batch_index_keys_by_id=None,
    expected_fence: EmbeddingTargetFence | None = None,
) -> int:
    verify_restore_fence(for_write=True)
    verify_active_job_claim()
    with fenced_write_transaction(
        expected_fence=expected_fence,
        check_embedding_target=True,
    ) as con:
        changed = _changed_score_inputs(con, original_inputs, all_candidate_vectors, backend_name, model_name)
        followup = queued_score_job_id(con)
        if (
            score_input_revision(con) != pending_score_revision
            or (followup and followup != pending_score)
        ):
            # History, shelf and source edits can invalidate the entire profile
            # without touching a candidate. A revision also catches edits that
            # reuse a follow-up job which was already queued at input capture.
            # Keep the last published batch until the new job runs, but still
            # discard obsolete vectors above.
            LOGGER.info("Deferring score publication to a newer queued scoring job")
            return 0
        if changed:
            LOGGER.info("Skipped %d candidates changed during scoring", len(changed))
        processed = len(original_inputs) - len(changed)
        for hid_idx, hidden_id in enumerate(hidden_ids):
            if hid_idx and hid_idx % 64 == 0:
                verify_active_job_claim(con)
            if hidden_id in changed:
                continue
            con.execute(
                "UPDATE candidates SET status='hidden', score=0, explanation='[]', score_batch_id=NULL, "
                "updated_at=CURRENT_TIMESTAMP WHERE id=? AND status IN ('new', 'recommended')",
                (hidden_id,),
            )
        written = []
        to_read_written_ids: list[int] = []
        to_read_written_sources: dict[int, list[str]] = {}
        for upd_idx, entry in enumerate(scored_updates):
            if len(entry) == 4:
                candidate, explanation_json, on_to_read, matched_providers = entry
            else:
                candidate, explanation_json, on_to_read = entry
                matched_providers = ["goodreads"] if on_to_read else []
            if upd_idx and upd_idx % 32 == 0:
                verify_active_job_claim(con)
                time.sleep(_WORKER_YIELD_SECONDS)
            if candidate["id"] in changed:
                continue
            cursor = con.execute(
                "UPDATE candidates SET score=?, explanation=?, score_batch_id=NULL, "
                "status=CASE WHEN status='new' THEN 'recommended' ELSE status END, "
                "updated_at=CURRENT_TIMESTAMP WHERE id=?",
                (candidate["score"], explanation_json, candidate["id"]),
            )
            if cursor.rowcount != 1:
                continue
            con.execute(
                "UPDATE candidate_quality SET metadata_confidence=?,updated_at=CURRENT_TIMESTAMP WHERE candidate_id=?",
                (candidate["metadata_confidence"], candidate["id"]),
            )
            written.append(candidate)
            if on_to_read:
                cid = int(candidate["id"])
                to_read_written_ids.append(cid)
                to_read_written_sources[cid] = matched_providers
        if written:
            verify_active_job_claim(con)
            if evidence_failed:
                LOGGER.warning("Could not persist base-score evidence; scores were still written")
                return processed
            written_ids = {int(item["id"]) for item in written}
            try:
                from .scoring_evidence import (
                    build_scoring_batch_evidence,
                    index_reused_scoring_batch,
                    persist_scoring_batch,
                )

                con.execute("SAVEPOINT scoring_batch_evidence")
                if precompressed_evidence is not None and written_ids == planned_written_ids:
                    evidence = precompressed_evidence
                else:
                    written_inputs = [
                        candidate_inputs_by_id[candidate_id]
                        for candidate_id in candidate_inputs_by_id
                        if candidate_id in written_ids
                    ]
                    written_vectors = {
                        candidate_id: vectors_by_id[candidate_id]
                        for candidate_id in written_ids
                    }
                    evidence = build_scoring_batch_evidence(
                        con,
                        captured_at=captured_at,
                        read_history=read_identity_history,
                        rated_reads=reads,
                        candidates=written_inputs,
                        ranked=written,
                        read_vectors=read_vectors,
                        candidate_vectors=written_vectors,
                        backend=backend_name,
                        model=model_name,
                        scoring_batch_size=SCORING_BATCH_SIZE,
                        to_read_candidate_ids=to_read_written_ids,
                        to_read_candidate_sources=to_read_written_sources,
                        reference_availability=reference_availability,
                        **_evidence_cache_kwargs(
                            read_vectors,
                            all_candidate_vectors,
                            backend_name,
                            model_name,
                        ),
                    )
                verify_active_job_claim(con)
                reuse_batch_id = evidence.get("_reuse_batch_id")
                latest = reuse_batch_id and con.execute(
                    "SELECT id FROM scoring_batches ORDER BY captured_at DESC,rowid DESC LIMIT 1"
                ).fetchone()
                if latest and latest["id"] == reuse_batch_id:
                    # Same inputs and outputs: point at the stored evidence.
                    batch_id = reuse_batch_id
                    index_reused_scoring_batch(
                        con, batch_id, evidence, batch_index_keys_by_id
                    )
                    capture_status = "complete"
                else:
                    capture_status = persist_scoring_batch(
                        con,
                        batch_id=batch_id,
                        evidence=evidence,
                        candidate_match_keys=batch_index_keys_by_id,
                    )
                if capture_status in {"complete", "incomplete"}:
                    ordered_written_ids = sorted(written_ids)
                    for start in range(0, len(ordered_written_ids), 200):
                        if start:
                            time.sleep(_WORKER_YIELD_SECONDS)
                        batch_written_ids = ordered_written_ids[start : start + 200]
                        marks = ",".join("?" for _ in batch_written_ids)
                        con.execute(
                            f"UPDATE candidates SET score_batch_id=? WHERE id IN ({marks})",
                            (batch_id, *batch_written_ids),
                        )
                con.execute("RELEASE SAVEPOINT scoring_batch_evidence")
            except (
                RestoreEpochError,
                ProfileDeletedError,
                JobClaimError,
                EmbeddingTargetSupersededError,
                SupersededEmbeddingTargetError,
            ):
                raise
            except Exception:
                try:
                    con.execute("ROLLBACK TO SAVEPOINT scoring_batch_evidence")
                    con.execute("RELEASE SAVEPOINT scoring_batch_evidence")
                except Exception:
                    pass
                LOGGER.warning("Could not persist base-score evidence; scores were still written")
    return processed


def _release_precompressed_evidence(evidence_box: list[object]) -> None:
    if not evidence_box:
        return
    evidence = evidence_box.pop()
    if isinstance(evidence, dict):
        values = list(evidence.values())
        dict.clear(evidence)
        for value in values:
            if isinstance(value, list) and len(value) > 128:
                while value:
                    del value[-128:]
                    if value:
                        time.sleep(0.0002)


@fenced_async
async def score_all(
    backend=None,
    model=None,
    url=None,
    api_key=None,
    embedder=None,
    *,
    expected_fence: EmbeddingTargetFence | None = None,
):
    loaded = await run_fenced_write_stage(
        _load_scoring_inputs_stage,
        expected_fence=expected_fence,
    )
    if loaded is None:
        return 0
    (
        fence,
        reads,
        read_identity_history,
        candidates,
        candidate_items,
        candidate_keys_by_id,
        batch_index_keys_by_id,
        to_read_lookup,
        currently_reading_lookup,
        original_inputs,
        pending_score,
        pending_score_revision,
    ) = loaded
    loaded = None
    await _checkpoint_stage()

    if embedder is None:
        embedder = await asyncio.to_thread(
            lambda: get_embedder(backend, model, url, api_key)
        )
        await _checkpoint_stage()

    with embedding_target_fence_scope(fence):
        all_read_vectors = await cached_vectors(
            embedder,
            "read",
            read_identity_history,
            expected_fence=fence,
            _as_numpy=True,
        )
        await _checkpoint_stage()
        expected_dimensions = await asyncio.to_thread(
            _vector_dimensions, all_read_vectors
        )
        all_read_vectors_by_id = {
            int(item["id"]): vector
            for item, vector in zip(read_identity_history, all_read_vectors, strict=True)
        }
        read_vectors = _CachedVectorList(
            (all_read_vectors_by_id[int(item["id"])] for item in reads),
            entity_type=getattr(all_read_vectors, "entity_type", "read"),
            embedding_backend=getattr(all_read_vectors, "embedding_backend", None),
            embedding_model=getattr(all_read_vectors, "embedding_model", None),
            document_hashes=getattr(all_read_vectors, "document_hashes", None),
            embedding_rows=getattr(all_read_vectors, "embedding_rows", None),
            queried_ids=getattr(all_read_vectors, "queried_ids", None),
        )
        all_read_vectors = None
        all_read_vectors_by_id = None
        all_candidate_vectors = await cached_vectors(
            embedder,
            "candidate",
            candidate_items,
            expected_dimensions=expected_dimensions,
            expected_fence=fence,
            _as_numpy=True,
        )
    await _checkpoint_stage()

    era_fit = await asyncio.to_thread(
        _calibrate_scoring_era_stage,
        reads,
        read_vectors,
        candidates,
    )
    await _checkpoint_stage()

    (
        vectors_by_id,
        candidate_inputs_by_id,
        hidden_ids,
        scored_updates,
        planned_written,
        planned_to_read_ids,
        planned_to_read_sources,
        reference_availability,
    ) = await asyncio.to_thread(
        _rank_scoring_candidates_stage,
        reads,
        read_vectors,
        candidates,
        candidate_items,
        all_candidate_vectors,
        era_fit,
        to_read_lookup,
        currently_reading_lookup,
        candidate_keys_by_id,
    )
    candidates = None
    candidate_items = None
    candidate_keys_by_id = None
    era_fit = None
    to_read_lookup = None
    currently_reading_lookup = None
    await _checkpoint_stage()

    batch_id = uuid.uuid4().hex
    captured_at = datetime.now(UTC).isoformat()
    precompressed_evidence, planned_written_ids, evidence_failed = await asyncio.to_thread(
        lambda: _compress_scoring_evidence_stage(
            captured_at=captured_at,
            read_identity_history=read_identity_history,
            reads=reads,
            candidate_inputs_by_id=candidate_inputs_by_id,
            vectors_by_id=vectors_by_id,
            planned_written=planned_written,
            planned_to_read_ids=planned_to_read_ids,
            planned_to_read_sources=planned_to_read_sources,
            reference_availability=reference_availability,
            read_vectors=read_vectors,
            all_candidate_vectors=all_candidate_vectors,
            backend_name=embedder.name,
            model_name=embedder.model,
        )
    )
    planned_written = None
    planned_to_read_ids = None
    planned_to_read_sources = None
    evidence_box = [precompressed_evidence]
    precompressed_evidence = None
    try:
        await _checkpoint_stage()

        scored_count = await run_fenced_write_stage(
            _persist_scores_stage,
            batch_id=batch_id,
            captured_at=captured_at,
            hidden_ids=hidden_ids,
            scored_updates=scored_updates,
            precompressed_evidence=evidence_box[0],
            planned_written_ids=planned_written_ids,
            evidence_failed=evidence_failed,
            reference_availability=reference_availability,
            read_identity_history=read_identity_history,
            reads=reads,
            candidate_inputs_by_id=candidate_inputs_by_id,
            original_inputs=original_inputs,
            pending_score=pending_score,
            pending_score_revision=pending_score_revision,
            vectors_by_id=vectors_by_id,
            read_vectors=read_vectors,
            all_candidate_vectors=all_candidate_vectors,
            backend_name=embedder.name,
            model_name=embedder.model,
            batch_index_keys_by_id=batch_index_keys_by_id,
            expected_fence=fence,
        )
    finally:
        if evidence_box and evidence_box[0] is not None:
            await asyncio.to_thread(_release_precompressed_evidence, evidence_box)
    return scored_count


def _load_rebuild_inputs_stage(
    backend,
    model,
    url,
    api_key,
    *,
    expected_fence: EmbeddingTargetFence | None = None,
):
    verify_restore_fence(for_write=True)
    verify_active_job_claim()
    with connect() as con:
        verify_connection_restore_fence(con, for_write=True)
        verify_active_job_claim(con)
        fence = (
            expected_fence
            if expected_fence is not None
            else active_embedding_target_fence()
        )
        if fence is None:
            fence = read_embedding_target_fence(con)
        else:
            verify_embedding_target_fence(con, fence)
    embedder = get_embedder(backend, model, url, api_key)
    reads = rows("SELECT * FROM reads")
    candidates = rows("SELECT * FROM candidates")
    return fence, embedder, reads, candidates


def _prepare_rebuild_rows_stage(
    backend_name: str,
    model_name: str,
    reads,
    read_vectors,
    candidates,
    candidate_vectors,
):
    verify_restore_fence(for_write=True)
    verify_active_job_claim()
    replacement_rows = []
    keep_keys: set[tuple[str, int]] = set()
    doc_hashes_by_type = {
        "read": getattr(read_vectors, "document_hashes", None),
        "candidate": getattr(candidate_vectors, "document_hashes", None),
    }
    for entity_type, items, vectors in (
        ("read", reads, read_vectors),
        ("candidate", candidates, candidate_vectors),
    ):
        known_hashes = doc_hashes_by_type[entity_type]
        for idx, (item, vector) in enumerate(zip(items, vectors)):
            if idx and idx % 64 == 0:
                time.sleep(_WORKER_YIELD_SECONDS)
            entity_id = int(item["id"])
            keep_keys.add((entity_type, entity_id))
            digest = (
                known_hashes.get(entity_id)
                if isinstance(known_hashes, dict)
                else None
            )
            if not digest:
                digest = content_hash(document(item))
            replacement_rows.append(
                (
                    entity_type,
                    entity_id,
                    backend_name,
                    model_name,
                    vector_blob(vector),
                    len(vector),
                    digest,
                )
            )
    return replacement_rows, keep_keys


def _persist_rebuilt_embeddings_stage(
    backend_name: str,
    model_name: str,
    replacement_rows: list[tuple],
    keep_keys: set[tuple[str, int]],
    *,
    expected_fence: EmbeddingTargetFence | None = None,
) -> None:
    verify_restore_fence(for_write=True)
    verify_active_job_claim()
    with fenced_write_transaction(
        expected_fence=expected_fence,
        check_embedding_target=True,
    ) as con:
        if replacement_rows:
            for start in range(0, len(replacement_rows), 64):
                if start:
                    verify_active_job_claim(con)
                    time.sleep(_WORKER_YIELD_SECONDS)
                con.executemany(
                    "INSERT INTO embeddings(entity_type,entity_id,backend,model,vector,dimensions,content_hash) "
                    "VALUES(?,?,?,?,?,?,?) ON CONFLICT(entity_type,entity_id,backend,model) "
                    "DO UPDATE SET vector=excluded.vector,dimensions=excluded.dimensions,"
                    "content_hash=excluded.content_hash,updated_at=CURRENT_TIMESTAMP",
                    replacement_rows[start : start + 64],
                )
        verify_active_job_claim(con)
        stale_rowids = [
            (int(existing["rowid"]),)
            for existing in con.execute(
                """
                SELECT e.rowid
                FROM embeddings e
                WHERE e.backend=? AND e.model=?
                  AND NOT (
                      (e.entity_type='read' AND EXISTS (SELECT 1 FROM reads r WHERE r.id=e.entity_id))
                      OR (e.entity_type='candidate' AND EXISTS (SELECT 1 FROM candidates c WHERE c.id=e.entity_id))
                  )
                """,
                (backend_name, model_name),
            ).fetchall()
        ]
        if stale_rowids:
            con.executemany("DELETE FROM embeddings WHERE rowid=?", stale_rowids)


@fenced_async
async def rebuild_all_embeddings(
    backend=None,
    model=None,
    url=None,
    api_key=None,
    *,
    expected_fence: EmbeddingTargetFence | None = None,
):
    """Generate a fresh embedding set for every stored read and candidate.

    Scoring intentionally embeds all reads and active candidates for speed.
    A provider/model change needs a stronger guarantee: every stored entity
    should be ready for the next scoring or discovery run. Existing vectors
    for the selected provider are replaced only after the complete replacement
    set has been generated successfully.
    """
    fence, embedder, reads, candidates = await run_fenced_write_stage(
        _load_rebuild_inputs_stage,
        backend,
        model,
        url,
        api_key,
        expected_fence=expected_fence,
    )
    embeddings_count = len(reads) + len(candidates)
    await _checkpoint_stage()
    # Generate off to the side first. A provider failure must leave both the
    # current provider cache and caches for other providers untouched.
    read_vectors = await cached_vectors(
        embedder, "read", reads, force=True, persist=False, _as_numpy=True
    )
    await _checkpoint_stage()
    expected_dimensions = await asyncio.to_thread(_vector_dimensions, read_vectors)
    candidate_vectors = await cached_vectors(
        embedder,
        "candidate",
        candidates,
        force=True,
        persist=False,
        expected_dimensions=expected_dimensions,
        _as_numpy=True,
    )
    await _checkpoint_stage()
    replacement_rows, keep_keys = await asyncio.to_thread(
        _prepare_rebuild_rows_stage,
        embedder.name,
        embedder.model,
        reads,
        read_vectors,
        candidates,
        candidate_vectors,
    )
    reads = None
    candidates = None
    read_vectors = None
    candidate_vectors = None
    await _checkpoint_stage()
    backend_name = embedder.name
    model_name = embedder.model
    await run_fenced_write_stage(
        _persist_rebuilt_embeddings_stage,
        backend_name,
        model_name,
        replacement_rows,
        keep_keys,
        expected_fence=fence,
    )
    replacement_rows = None
    keep_keys = None
    await _checkpoint_stage()
    with embedding_target_fence_scope(fence):
        scored = await score_all(
            backend,
            model,
            url,
            api_key,
            embedder=embedder,
            expected_fence=fence,
        )
    return {
        "embeddings": embeddings_count,
        "scored": scored,
        "backend": backend_name,
        "model": model_name,
    }


def _fit_verdict(score: float | None, has_reads: bool) -> str:
    if not has_reads or score is None:
        return "Add read books to personalize"
    if score >= 75.0:
        return "Strong fit"
    if score >= 60.0:
        return "Good fit"
    if score >= 45.0:
        return "Mixed fit"
    return "Weak fit"


class UnresolvedIsbnError(ValueError):
    """Raised when an ISBN-only check cannot resolve a verified title."""


MANUAL_CHECK_SOURCE_URL = "manual-check://"
MANUAL_CHECK_SOURCE_KIND = "manual_check"
MANUAL_CHECK_SOURCE_NAME = "Manual check"
DORMANT_CHECK_STATUS = "checked"
DORMANT_CHECK_RETENTION_DAYS = 30


def _prune_stale_checked_candidates(con) -> int:
    """Delete old, untouched manual-check candidates (never ones with user history)."""

    has_llm_scores = con.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='llm_scores'"
    ).fetchone()
    llm_scores_guard = (
        "AND NOT EXISTS (SELECT 1 FROM llm_scores ls WHERE ls.candidate_id=candidates.id)"
        if has_llm_scores
        else ""
    )
    user_links_guard = candidate_without_user_links_sql(con)
    stale_ids = [
        int(item["id"])
        for item in con.execute(
            f"""SELECT id FROM candidates
            WHERE status=?
              AND updated_at < datetime('now', ?)
              AND source_id IN (SELECT id FROM sources WHERE kind=?)
              AND NOT EXISTS (
                  SELECT 1 FROM candidate_sources cs JOIN sources s ON s.id=cs.source_id
                  WHERE cs.candidate_id=candidates.id AND s.kind!=?
              )
              AND {user_links_guard}
              {llm_scores_guard}""",
            (
                DORMANT_CHECK_STATUS,
                f"-{DORMANT_CHECK_RETENTION_DAYS} days",
                MANUAL_CHECK_SOURCE_KIND,
                MANUAL_CHECK_SOURCE_KIND,
            ),
        ).fetchall()
    ]
    for start in range(0, len(stale_ids), 500):
        batch = stale_ids[start : start + 500]
        marks = ",".join("?" for _ in batch)
        con.execute(f"DELETE FROM candidate_sources WHERE candidate_id IN ({marks})", batch)
        con.execute(f"DELETE FROM candidates WHERE id IN ({marks})", batch)
    return len(stale_ids)


def _load_library_status_context(reads: list[dict]) -> dict[str, object]:
    from .event_reversals import (
        active_rejected_candidate_sql,
        event_not_undone_feedback_sql,
        feedback_active_sql,
    )
    from .ingestion import (
        load_verified_read_metadata_rows_in_connection,
        read_identity_rows_with_current_verified_work_ids,
    )
    from .quality import _projected_verified_identity_row

    with connect() as con:
        read_metadata_rows = (
            load_verified_read_metadata_rows_in_connection(con) if reads else []
        )
        shelf_rows = [
            dict(srow)
            for srow in con.execute(
                "SELECT shelf, source, title, author, additional_authors, isbn, openlibrary_work_id "
                "FROM goodreads_shelf_items "
                "WHERE shelf IN ('currently-reading', 'did-not-finish', 'to-read')"
            ).fetchall()
        ]
        quality_projection = candidate_quality_identity_projection(con)
        candidate_rows = [
            _projected_verified_identity_row(dict(crow))
            for crow in con.execute(
                "SELECT c.id, c.title, c.author, c.source_url, c.isbn13, c.isbn10, c.genres, c.status, "
                f"{quality_projection} "
                "FROM candidates c "
                "LEFT JOIN candidate_quality q ON q.candidate_id = c.id "
                f"WHERE c.status IN ('saved', 'imported', 'maybe_later', 'dnf', 'recommended', 'new', '{DORMANT_CHECK_STATUS}', 'hidden') "
                f"OR {active_rejected_candidate_sql('c', 'f')} "
                "OR ("
                "c.status = 'rejected' "
                f"AND NOT EXISTS (SELECT 1 FROM feedback f2 WHERE f2.candidate_id = c.id AND {feedback_active_sql('f2')}) "
                "AND ("
                "SELECT e.event_type FROM recommendation_events e "
                f"WHERE e.candidate_id = c.id AND {event_not_undone_feedback_sql('e', 'ef')} "
                "ORDER BY e.id DESC LIMIT 1"
                ") = 'reject'"
                ")"
            ).fetchall()
        ]

    projected_reads = (
        read_identity_rows_with_current_verified_work_ids(reads, read_metadata_rows)
        if reads
        else []
    )
    to_read_rows = [srow for srow in shelf_rows if srow.get("shelf") == "to-read"]

    return {
        "projected_reads": projected_reads,
        "read_index": (
            ReadIdentityIndex.from_reads(projected_reads, retain_rows=True)
            if projected_reads
            else None
        ),
        "shelf_index": (
            ReadIdentityIndex.from_reads(shelf_rows, retain_rows=True) if shelf_rows else None
        ),
        "to_read_rows": to_read_rows,
        "candidate_index": (
            ReadIdentityIndex.from_reads(candidate_rows, retain_rows=True)
            if candidate_rows
            else None
        ),
    }


def _resolve_library_status_from_context(
    item: dict,
    ctx: dict[str, object],
) -> tuple[str | None, float | None, dict | None, int | None]:
    """Resolve (library_status, library_rating, matched_row, matched_candidate_id) using preloaded context."""
    read_index = ctx["read_index"]
    candidate_index = ctx["candidate_index"]

    matched_candidates = (
        candidate_index.matching_rows(item)
        if isinstance(candidate_index, ReadIdentityIndex)
        else []
    )

    cand_by_status: dict[str, dict] = {}
    for crow in matched_candidates:
        if isinstance(crow, dict):
            cand_by_status.setdefault(str(crow.get("status") or ""), crow)

    matched_candidate_id: int | None = None
    for status_name in (
        "imported",
        "saved",
        "dnf",
        "maybe_later",
        "rejected",
        "recommended",
        "new",
        DORMANT_CHECK_STATUS,
        "hidden",
    ):
        if status_name in cand_by_status:
            matched_candidate_id = int(cand_by_status[status_name]["id"])
            break

    matched_reads = (
        read_index.matching_rows(item)
        if isinstance(read_index, ReadIdentityIndex)
        else []
    )
    if matched_reads:
        chosen_read = next(
            (r for r in reversed(matched_reads) if isinstance(r, dict) and r.get("rating") is not None),
            matched_reads[-1],
        )
        rating_val = chosen_read.get("rating") if isinstance(chosen_read, dict) else None
        rating = float(rating_val) if rating_val is not None else None
        return (
            "read",
            rating,
            chosen_read if isinstance(chosen_read, dict) else None,
            matched_candidate_id,
        )

    shelf_index = ctx["shelf_index"]
    matched_shelves = (
        shelf_index.matching_rows(item)
        if isinstance(shelf_index, ReadIdentityIndex)
        else []
    )

    shelf_by_name: dict[str, dict] = {}
    for srow in matched_shelves:
        if isinstance(srow, dict):
            shelf_by_name.setdefault(str(srow.get("shelf") or ""), srow)

    if "currently-reading" in shelf_by_name:
        return "currently-reading", None, shelf_by_name["currently-reading"], matched_candidate_id
    for status_name in ("imported", "saved"):
        if status_name in cand_by_status:
            return status_name, None, cand_by_status[status_name], int(cand_by_status[status_name]["id"])
    if "did-not-finish" in shelf_by_name:
        return "did-not-finish", None, shelf_by_name["did-not-finish"], matched_candidate_id
    if "dnf" in cand_by_status:
        return "did-not-finish", None, cand_by_status["dnf"], int(cand_by_status["dnf"]["id"])
    if "to-read" in shelf_by_name:
        return "to-read", None, shelf_by_name["to-read"], matched_candidate_id
    for status_name in ("maybe_later", "rejected"):
        if status_name in cand_by_status:
            return status_name, None, cand_by_status[status_name], int(cand_by_status[status_name]["id"])
    return None, None, None, matched_candidate_id


def _resolve_single_book_library_status(
    item: dict,
    reads: list[dict],
) -> tuple[str | None, float | None, dict | None, int | None]:
    """Check local library tables and return (library_status, library_rating, matched_row, matched_candidate_id)."""
    ctx = _load_library_status_context(reads)
    return _resolve_library_status_from_context(item, ctx)


def annotate_catalog_matches_with_library_status(matches: list[dict]) -> list[dict]:
    """Annotate catalog search matches with live library_status, library_rating, and candidate_id."""
    if not matches:
        return []
    reads = rows("SELECT * FROM reads")
    ctx = _load_library_status_context(reads)
    annotated: list[dict] = []
    for match in matches:
        entry = dict(match)
        probe = {
            "id": -1,
            "title": str(entry.get("title") or ""),
            "author": str(entry.get("author") or "Unknown author"),
            "isbn": str(entry.get("isbn13") or entry.get("isbn10") or ""),
            "isbn13": str(entry.get("isbn13") or ""),
            "isbn10": str(entry.get("isbn10") or ""),
            "openlibrary_work_id": str(entry.get("openlibrary_work_id") or ""),
            "source_url": "",
            "genres": list(entry.get("genres") or []),
        }
        status, rating, _matched_row, matched_candidate_id = _resolve_library_status_from_context(
            probe, ctx
        )
        entry["library_status"] = status
        entry["library_rating"] = rating
        entry["candidate_id"] = matched_candidate_id
        annotated.append(entry)
    return annotated


def _ensure_manual_check_source(con) -> int:
    existing = con.execute(
        "SELECT id FROM sources WHERE url=? OR kind=? ORDER BY id LIMIT 1",
        (MANUAL_CHECK_SOURCE_URL, MANUAL_CHECK_SOURCE_KIND),
    ).fetchone()
    if existing:
        return int(existing["id"])
    cursor = con.execute(
        "INSERT INTO sources(name, url, kind, enabled, is_default, weight, lifecycle, filters) "
        "VALUES(?, ?, ?, 0, 0, 1.0, 'one_time', '{}')",
        (MANUAL_CHECK_SOURCE_NAME, MANUAL_CHECK_SOURCE_URL, MANUAL_CHECK_SOURCE_KIND),
    )
    return int(cursor.lastrowid)


def _upsert_checked_candidate(
    item: dict,
    *,
    score_value: float,
    explanation: list[str],
    matched_candidate_id: int | None = None,
) -> tuple[int, str]:
    final_title = str(item.get("title") or item.get("isbn13") or item.get("isbn10") or item.get("isbn") or "").strip()
    final_author = str(item.get("author") or "Unknown author").strip() or "Unknown author"
    key = normalize_key(final_title, final_author)
    genres_list = item.get("genres") if isinstance(item.get("genres"), list) else []
    genres_json = json.dumps(genres_list)
    explanation_json = json.dumps(explanation)
    description = str(item.get("description") or "").strip()
    cover_url = str(item.get("cover_url") or "").strip()
    release_date = str(item.get("release_date") or "").strip() or None
    date_kind = str(item.get("date_kind") or "unknown").strip() or "unknown"
    isbn13 = str(item.get("isbn13") or "").strip()
    isbn10 = str(item.get("isbn10") or "").strip()

    with transaction() as con:
        existing = None
        if matched_candidate_id is not None:
            existing = con.execute(
                "SELECT id, status, description, cover_url, release_date, date_kind, genres, isbn13, isbn10, score "
                "FROM candidates WHERE id=?",
                (matched_candidate_id,),
            ).fetchone()
        if existing is None:
            existing = con.execute(
                "SELECT id, status, description, cover_url, release_date, date_kind, genres, isbn13, isbn10, score "
                "FROM candidates WHERE normalized_key=?",
                (key,),
            ).fetchone()

        if existing is not None:
            cid = int(existing["id"])
            current_status = str(existing["status"])
            should_update_score = (
                current_status == DORMANT_CHECK_STATUS
                or float(existing["score"] or 0.0) == 0.0
            )
            con.execute(
                """UPDATE candidates SET
                description=CASE WHEN length(trim(description))=0 AND length(?)>0 THEN ? ELSE description END,
                cover_url=CASE WHEN length(trim(cover_url))=0 AND length(?)>0 THEN ? ELSE cover_url END,
                release_date=CASE WHEN (release_date IS NULL OR length(trim(release_date))=0) AND ? IS NOT NULL THEN ? ELSE release_date END,
                date_kind=CASE WHEN (date_kind IS NULL OR date_kind='' OR date_kind='unknown') AND ?!='unknown' THEN ? ELSE date_kind END,
                genres=CASE WHEN (genres IS NULL OR genres='' OR genres='[]') AND ?!='' AND ?!='[]' THEN ? ELSE genres END,
                isbn13=CASE WHEN length(trim(isbn13))=0 AND length(?)>0 THEN ? ELSE isbn13 END,
                isbn10=CASE WHEN length(trim(isbn10))=0 AND length(?)>0 THEN ? ELSE isbn10 END,
                score=CASE WHEN ?=1 THEN ? ELSE score END,
                explanation=CASE WHEN ?=1 THEN ? ELSE explanation END,
                updated_at=CURRENT_TIMESTAMP
                WHERE id=?""",
                (
                    description,
                    description,
                    cover_url,
                    cover_url,
                    release_date,
                    release_date,
                    date_kind,
                    date_kind,
                    genres_json,
                    genres_json,
                    genres_json,
                    isbn13,
                    isbn13,
                    isbn10,
                    isbn10,
                    int(should_update_score),
                    score_value,
                    int(should_update_score),
                    explanation_json,
                    cid,
                ),
            )
            return cid, current_status

        _prune_stale_checked_candidates(con)
        source_id = _ensure_manual_check_source(con)
        cursor = con.execute(
            """INSERT INTO candidates(
                title, author, description, cover_url, source_url, source_id,
                release_date, date_kind, genres, isbn13, isbn10,
                score, explanation, status, normalized_key
            ) VALUES(?, ?, ?, ?, '', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                final_title,
                final_author,
                description,
                cover_url,
                source_id,
                release_date,
                date_kind,
                genres_json,
                isbn13,
                isbn10,
                score_value,
                explanation_json,
                DORMANT_CHECK_STATUS,
                key,
            ),
        )
        return int(cursor.lastrowid), DORMANT_CHECK_STATUS


def _apply_checked_book_metadata(item: dict, record: dict) -> None:
    """Reuse audited text and confidence only for an uncontradicted title and author."""
    if record["quality_status"] != "accepted" or book_identity(
        item.get("title"), item.get("author")
    ) != book_identity(record["title"], record["author"]):
        return
    work = book_openlibrary_work_id(item)
    if work and book_openlibrary_work_id(record) not in ("", work):
        return
    requested, _ = isbn_parts(item.get("isbn13"), item.get("isbn10"), item.get("isbn"))
    stored, _ = isbn_parts(record["isbn13"], record["isbn10"])
    if requested and stored and requested != stored:
        return
    item["catalog_confidence"] = record["catalog_confidence"]
    if not item.get("description") and record["description"]:
        item["description"] = record["description"]
    if not item.get("genres") and record["genres"]:
        try:
            genres = json.loads(record["genres"])
        except (TypeError, ValueError):
            genres = []
        if isinstance(genres, list) and all(isinstance(g, str) for g in genres):
            item["genres"] = genres
    attach_catalog_rating(item, record)


def _prepare_single_book_scoring_item(
    rated_reads: list[dict],
    item: dict,
    matched_candidate_id: int | None,
) -> dict:
    """Attach verified rating features read-only for single-book scoring."""
    from .ingestion import attach_verified_read_subjects
    from .publication_year_metadata import attach_publication_years

    scoring_item = dict(item)
    with connect() as con:
        lookup = (
            "SELECT c.id,c.title,c.author,c.isbn13,c.isbn10,c.description,c.genres,c.release_date,"
            f"{_scoring_quality_columns(con)} FROM candidates c "
            "LEFT JOIN candidate_quality q ON q.candidate_id=c.id "
        )
        existing = None
        if matched_candidate_id is not None:
            existing = con.execute(lookup + "WHERE c.id=?", (matched_candidate_id,)).fetchone()
        if existing is None:
            key = normalize_key(
                str(scoring_item.get("title") or ""),
                str(scoring_item.get("author") or "Unknown author"),
            )
            existing = con.execute(lookup + "WHERE c.normalized_key=?", (key,)).fetchone()
        if existing is not None:
            scoring_item["id"] = int(existing["id"])
            if not scoring_item.get("release_date") and existing["release_date"]:
                scoring_item["release_date"] = existing["release_date"]
            _apply_checked_book_metadata(scoring_item, dict(existing))
        attach_verified_read_subjects(con, rated_reads)
        attach_publication_years(con, rated_reads, [scoring_item])
    return scoring_item


async def score_single_book(
    *,
    title: str,
    author: str = "",
    isbn: str = "",
    isbn13: str = "",
    isbn10: str = "",
    description: str = "",
    cover_url: str = "",
    release_date: str | None = None,
    date_kind: str = "unknown",
    genres: list[str] | None = None,
    openlibrary_work_id: str = "",
    enrich: bool = True,
    embedder=None,
) -> dict:
    """Enrich, embed, score, and persist a dormant candidate for a single book check."""
    from .ingestion import enrich_book_metadata

    norm_isbn13, norm_isbn10 = isbn_parts(isbn13, isbn10, isbn)
    effective_isbn = norm_isbn13 or norm_isbn10 or isbn.strip()

    item: dict = {
        "id": -1,
        "title": title.strip(),
        "author": author.strip() or "Unknown author",
        "description": description.strip(),
        "cover_url": cover_url.strip(),
        "genres": list(genres or []),
        "release_date": str(release_date).strip() if release_date else None,
        "date_kind": (date_kind or "unknown").strip() or "unknown",
        "isbn": effective_isbn,
        "isbn13": norm_isbn13,
        "isbn10": norm_isbn10,
        "openlibrary_work_id": openlibrary_work_id.strip(),
        "source_url": "",
        "status": DORMANT_CHECK_STATUS,
    }

    needs_enrichment = bool(
        enrich
        and (
            not item["title"]
            or item["author"] == "Unknown author"
            or not item["description"]
            or not item["genres"]
            or (effective_isbn and (not item["title"] or item["author"] == "Unknown author"))
        )
    )
    enrichment_status = "skipped"
    enrichment_warning: str | None = None
    if needs_enrichment:
        try:
            enriched_list = await enrich_book_metadata([dict(item)])
            if enriched_list:
                enriched = enriched_list[0]
                for field in ("title", "author", "description", "cover_url", "release_date", "date_kind", "isbn13", "isbn10"):
                    if enriched.get(field) and (
                        not item.get(field)
                        or (field == "author" and item["author"] == "Unknown author")
                        or (field == "date_kind" and item["date_kind"] == "unknown")
                    ):
                        item[field] = enriched[field]
                if enriched.get("genres") and not item["genres"]:
                    item["genres"] = list(enriched["genres"])
                if enriched.get("_metadata_work_id") and not item.get("openlibrary_work_id"):
                    item["openlibrary_work_id"] = enriched["_metadata_work_id"]
            enrichment_status = "ok"
        except Exception as exc:
            LOGGER.warning(
                "Single-book metadata enrichment failed",
                extra={
                    "event": "check_book_enrichment_failed",
                    "error_type": type(exc).__name__,
                    "has_title": bool(item["title"]),
                    "has_isbn": bool(effective_isbn),
                },
                exc_info=exc,
            )
            enrichment_status = "failed"
            enrichment_warning = (
                "External metadata lookup failed; scored with available book details."
            )

    reads = await asyncio.to_thread(rows, "SELECT * FROM reads ORDER BY id")
    library_ctx = await asyncio.to_thread(_load_library_status_context, reads)
    library_status, library_rating, matched_library_row, matched_candidate_id = (
        await asyncio.to_thread(_resolve_library_status_from_context, item, library_ctx)
    )
    if matched_library_row:
        if not item["title"] and matched_library_row.get("title"):
            item["title"] = str(matched_library_row["title"]).strip()
        if item["author"] == "Unknown author" and matched_library_row.get("author"):
            matched_author = str(matched_library_row["author"]).strip()
            if matched_author:
                item["author"] = matched_author

    if not item["title"]:
        raise UnresolvedIsbnError(
            "No catalog record was found for that ISBN. Enter the title and author to check it instead."
        )

    projected_reads = library_ctx.get("projected_reads")
    rated_reads = _filter_rated_reads(
        projected_reads if isinstance(projected_reads, list) else reads
    )
    score_value: float | None = None
    has_comparison_reads = False
    scoring_item = item
    if rated_reads:
        if embedder is None:
            embedder = await asyncio.to_thread(get_embedder)
        read_vectors = await cached_vectors(
            embedder,
            "read",
            rated_reads,
            persist=False,
            _as_numpy=True,
        )
        scoring_item = await asyncio.to_thread(
            _prepare_single_book_scoring_item,
            rated_reads,
            item,
            matched_candidate_id,
        )
        if matched_candidate_id:
            from .llm_scoring import attach_llm_scores

            prediction = {"id": matched_candidate_id}
            await asyncio.to_thread(attach_llm_scores, [prediction])
            del prediction["id"]
            scoring_item = {**scoring_item, **prediction}
        read_profile = await asyncio.to_thread(
            prepare_read_profile, rated_reads, read_vectors,
        )
        if read_profile.history_matcher is not None:
            excluded_indices = read_profile.history_matcher.matching_indices(scoring_item)
        else:
            single_idx = read_profile.history_index_by_identity.get(
                book_identity(scoring_item.get("title", ""), scoring_item.get("author", ""))
            )
            excluded_indices = [single_idx] if single_idx is not None else []
        comparison_read_count = max(0, read_profile.size - len(set(excluded_indices)))

        if comparison_read_count > 0:
            raw_vec = await embedder.embed([document(scoring_item)])
            candidate_vector = np.asarray(raw_vec[0], dtype=np.float32)
            era_fit = await asyncio.to_thread(
                calibrate_publication_era_with_profile,
                read_profile,
                [scoring_item],
                exclude_candidate_identity=bool(excluded_indices),
            )
            reference = await asyncio.to_thread(configured_book_reference)
            reader_model = await asyncio.to_thread(configured_reader_model)
            open_catalog = await asyncio.to_thread(configured_open_catalog)
            ranked = await asyncio.to_thread(
                rank_candidates_with_profile,
                read_profile,
                [scoring_item],
                [candidate_vector],
                exclude_candidate_identity=True,
                era_fit=era_fit,
                book_reference=reference,
                reader_model=reader_model,
                open_catalog=open_catalog,
                reader_interests=True,
                calibrated_topics=read_profile.uses_local_topics,
                min_personal_ratings=LOCAL_CONFIDENCE_MIN_RATINGS if read_profile.uses_local_topics else None,
                short_local_history_through=short_local_history_limit(
                    local=read_profile.uses_local_topics and settings.community_ratings_enabled,
                    book_reference=reference,
                    reader_model=reader_model,
                    open_catalog=open_catalog,
                ),
                short_semantic_history=(
                    uses_short_semantic_model(embedder.name, embedder.model)
                    and vectors_use_short_semantic_model(read_vectors)
                ),
            )
            scored = ranked[0] if ranked else scoring_item
            to_read_rows = library_ctx.get("to_read_rows")
            if isinstance(to_read_rows, list) and to_read_rows:
                to_read_lookup = await asyncio.to_thread(
                    AsymmetricIdentityLookup.from_rows, to_read_rows
                )
                await asyncio.to_thread(
                    _apply_to_read_shelf_boost, scored, to_read_lookup
                )
            score_value = round(float(scored.get("score", 0.0)), 1)
            explanation = list(scored.get("explanation") or [])
            has_comparison_reads = True
            verdict = _fit_verdict(score_value, True)
        else:
            verdict = "Add another read to compare"
            explanation = [
                "This book is already in your reading history, and there are no other read books to compare it against yet. Mark another book as read to see personalized fit scores."
            ]
    elif reads:
        verdict = "Rate read books to personalize"
        explanation = [
            "Your reading history has no rated books yet. Rate at least one read book (1–5 stars) to see personalized ranking scores."
        ]
    else:
        verdict = _fit_verdict(None, False)
        explanation = ["Import or mark a few books as read to personalize match scores."]

    candidate_id, candidate_status = await asyncio.to_thread(
        _upsert_checked_candidate,
        item,
        score_value=score_value if score_value is not None else 0.0,
        explanation=explanation,
        matched_candidate_id=matched_candidate_id,
    )

    return {
        "candidate_id": candidate_id,
        "matched_candidate_id": matched_candidate_id,
        "candidate_status": candidate_status,
        "title": item["title"],
        "author": item["author"],
        "description": scoring_item.get("description", ""),
        "cover_url": item.get("cover_url", ""),
        "genres": scoring_item.get("genres") or [],
        "release_date": item.get("release_date"),
        "date_kind": item.get("date_kind", "unknown"),
        "isbn13": item.get("isbn13", ""),
        "isbn10": item.get("isbn10", ""),
        "score": score_value,
        "verdict": verdict,
        "explanation": explanation,
        "has_reads": has_comparison_reads,
        "library_status": library_status,
        "library_rating": library_rating,
        "enrichment_status": enrichment_status,
        "enrichment_warning": enrichment_warning,
    }

