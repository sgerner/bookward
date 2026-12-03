import asyncio
import itertools
import json
import logging
import uuid
from datetime import UTC, datetime

import numpy as np

from .database import (
    JobClaimError,
    RestoreEpochError,
    SupersededEmbeddingTargetError,
    connect,
    fenced_async,
    rows,
    transaction,
    verify_connection_restore_fence,
    verify_restore_fence,
)
from .embeddings import (
    EmbeddingTargetFence,
    EmbeddingTargetSupersededError,
    active_embedding_target_fence,
    content_hash,
    embedding_target_fence_scope,
    get_embedder,
    read_embedding_target_fence,
    vector_blob,
    verify_embedding_target_fence,
)
from .jobs import (
    fenced_write_transaction,
    run_fenced_write_stage,
    verify_active_job_claim,
)
from .ranking import rank_candidates, rank_candidates_with_profile
from .read_profile import prepare_read_profile
from .identity import (
    AsymmetricIdentityLookup,
    ReadIdentityIndex,
    book_row_exact_and_prefix_match_keys,
)
from .subjects import normalize_subjects
from .tenancy import ProfileDeletedError
SCORING_BATCH_SIZE = 256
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
    "openlibrary_csv": "openlibrary",
    "openreads_csv": "openreads",
    "librarything_tsv": "librarything",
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

def document(item):
    # Read embeddings already exist in production with this exact representation.
    # Keep it stable so adding cleaner candidate subjects does not invalidate the
    # cache for every historical read.
    if "rating" in item:
        return (
            f"{item.get('title', '')} {item.get('author', '')} "
            f"{item.get('genres') or '[]'} {item.get('description', '')}"
        )
    genres = normalize_subjects(item.get("genres", "[]"), limit=8)
    subjects = "; ".join(genres)
    return " ".join(
        str(value).strip()
        for value in (
            item.get("title", ""),
            item.get("author", ""),
            item.get("description", ""),
            f"Subjects: {subjects}" if subjects else "",
        )
        if str(value or "").strip()
    )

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


async def _checkpoint_stage(*, for_write: bool = True) -> None:
    """Yield to the event loop and enforce cancellation, claim, and restore fencing."""

    await asyncio.sleep(0)
    verify_restore_fence(for_write=for_write)
    if for_write:
        verify_active_job_claim()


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
):
    if expected_dimensions is not None and (
        isinstance(expected_dimensions, bool)
        or not isinstance(expected_dimensions, int)
        or expected_dimensions <= 0
    ):
        raise ValueError("Expected embedding dimensions must be a positive integer")
    verify_restore_fence(for_write=bool(force and persist and items))
    if persist:
        verify_active_job_claim()
    vectors, missing = [None] * len(items), []

    cached_by_id = {}
    embedding_rows: dict[int, tuple[str, int]] = {}
    entity_ids = [int(item["id"]) for item in items]
    # Keep the lookup bounded for large Goodreads imports while replacing the
    # per-item connection/query loop with a small number of batch reads.
    for start in range(0, len(entity_ids), 500):
        batch_ids = entity_ids[start:start + 500]
        if not batch_ids:
            continue
        placeholders = ",".join("?" for _ in batch_ids)
        for cached in rows(
            f"SELECT entity_id,vector,dimensions,content_hash FROM embeddings "
            f"WHERE entity_type=? AND backend=? AND model=? "
            f"AND entity_id IN ({placeholders})",
            (entity_type, embedder.name, embedder.model, *batch_ids),
        ):
            entity_id = int(cached["entity_id"])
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
        entity_id = int(item["id"])
        text = document(item); digest = content_hash(text)
        document_hashes[entity_id] = digest
        cached = None if force else cached_by_id.get(entity_id)
        if cached and cached["content_hash"] == digest:
            vector = _cached_vector_values(cached)
            if vector is not None:
                if expected_dimensions is not None and len(vector) != expected_dimensions:
                    raise ValueError(
                        "Cached embedding dimensions differ from expected dimensions; "
                        "rebuild the affected cache"
                    )
                vectors[index] = vector
                cached_dimensions.add(len(vector))
                continue
        missing.append((index,item,text,digest))
    if len(cached_dimensions) > 1:
        raise ValueError("Cached embedding dimensions are inconsistent; rebuild the affected cache")
    if missing:
        generated = []
        for start in range(0, len(missing), 64):
            await _checkpoint_stage(for_write=bool(persist))
            generated.extend(await embedder.embed([entry[2] for entry in missing[start:start + 64]]))
        await _checkpoint_stage(for_write=bool(persist))
        if len(generated) != len(missing): raise ValueError("Embedding provider returned the wrong number of vectors")
        generated, dimensions = _provider_vector_values(generated)
        if not dimensions:
            raise ValueError("Embedding provider returned invalid or inconsistent vectors")
        if expected_dimensions is not None and dimensions != expected_dimensions:
            raise ValueError(
                "Embedding provider dimensions differ from expected dimensions; "
                "rebuild the affected cache"
            )
        if cached_dimensions and dimensions not in cached_dimensions:
            raise ValueError("Embedding provider dimensions differ from valid cached vectors; rebuild the full cache")
        for (index, _item, _text, _digest), vector in zip(missing, generated):
            vectors[index] = vector
        if persist:
            cache_rows = []
            persisted_rows: dict[int, tuple[str, int]] = {}
            for (_index, item, _text, digest), vector in zip(missing, generated):
                entity_id = int(item["id"])
                cache_rows.append(
                    (
                        entity_type,
                        item["id"],
                        embedder.name,
                        embedder.model,
                        vector_blob(vector),
                        len(vector),
                        digest,
                    )
                )
                persisted_rows[entity_id] = (digest, len(vector))

            def _persist_generated_vectors() -> None:
                verify_restore_fence(for_write=True)
                verify_active_job_claim()
                with fenced_write_transaction(
                    expected_fence=expected_fence,
                    check_embedding_target=True,
                ) as con:
                    for start in range(0, len(cache_rows), 128):
                        if start:
                            verify_active_job_claim(con)
                        con.executemany(
                            "INSERT INTO embeddings(entity_type,entity_id,backend,model,vector,dimensions,content_hash) "
                            "VALUES(?,?,?,?,?,?,?) ON CONFLICT(entity_type,entity_id,backend,model) "
                            "DO UPDATE SET vector=excluded.vector,dimensions=excluded.dimensions,"
                            "content_hash=excluded.content_hash,updated_at=CURRENT_TIMESTAMP",
                            cache_rows[start : start + 128],
                        )

            await run_fenced_write_stage(_persist_generated_vectors)
            embedding_rows.update(persisted_rows)
    return _CachedVectorList(
        vectors,
        entity_type=entity_type,
        embedding_backend=embedder.name,
        embedding_model=embedder.model,
        document_hashes=document_hashes,
        embedding_rows=embedding_rows,
        queried_ids=frozenset(entity_ids),
    )


def _vector_dimensions(vectors):
    """Return the established dimension for a validated vector set, if any."""
    if not vectors:
        return None
    dimensions = {len(vector) for vector in vectors}
    if len(dimensions) != 1 or next(iter(dimensions)) <= 0:
        raise ValueError("Embedding dimensions are inconsistent; rebuild the affected cache")
    return next(iter(dimensions))


def _cached_vector_values(cached):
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
        return vector.copy().tolist()
    except (KeyError, TypeError, ValueError, OverflowError):
        return None


def _provider_vector_values(vectors):
    """Validate and canonicalize provider output before any vector is persisted."""
    validated = []
    dimensions = None
    for vector in vectors:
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
        validated.append(array.tolist())
    return validated, dimensions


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
    read_history = rows("SELECT * FROM reads ORDER BY id")
    reads = [
        dict(row)
        for row in read_history
        if isinstance(row.get("rating"), (int, float))
        and not isinstance(row.get("rating"), bool)
        and 0 < row["rating"] <= 5
    ]
    read_metadata_rows = rows(
        "SELECT read_id,verified_work_id,identity_provider,identity_provider_id,identity_hash "
        "FROM read_metadata WHERE verified_work_id!=''"
    )
    from .ingestion import (
        apply_eligible_source_attribution,
        has_candidate_sources_table,
        read_identity_rows_with_current_verified_work_ids,
        resolve_eligible_candidate_sources,
    )
    from .event_reversals import (
        active_rejected_candidate_sql,
        event_active_embedding_signal_sql,
        feedback_active_sql,
    )
    from .quality import active_decision_identity_index, recover_stale_hidden_candidates

    read_identity_history = read_identity_rows_with_current_verified_work_ids(
        read_history, read_metadata_rows
    )
    read_identity_index = ReadIdentityIndex.from_reads(read_identity_history)

    def _recover_stale_hidden() -> None:
        with fenced_write_transaction(
            expected_fence=fence,
            check_embedding_target=True,
        ) as con:
            recover_stale_hidden_candidates(con)

    await run_fenced_write_stage(_recover_stale_hidden)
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
        "SELECT c.*, COALESCE(s.name, '') AS source_name, "
        "COALESCE(s.weight, 1.0) AS source_weight, "
        "COALESCE(q.openlibrary_work_id, '') AS quality_openlibrary_work_id, "
        "COALESCE(q.work_id, '') AS quality_work_id, "
        "COALESCE(q.provider, '') AS quality_provider, "
        "COALESCE(q.provider_id, '') AS quality_provider_id, "
        "COALESCE(q.isbn13, '') AS quality_isbn13, "
        "COALESCE(q.isbn10, '') AS quality_isbn10, "
        "COALESCE(q.isbn_verified, 0) AS quality_isbn_verified, "
        "COALESCE(q.quality_status, '') AS quality_status, "
        "COALESCE(q.audit_version, '') AS quality_audit_version, "
        "CASE WHEN COALESCE(q.quality_score, 0)>0 THEN q.quality_score "
        "WHEN q.quality_status='accepted' THEN 0.85 ELSE 0 END AS catalog_confidence "
        "FROM candidates c "
        "LEFT JOIN sources s ON s.id=c.source_id "
        "LEFT JOIN candidate_quality q ON q.candidate_id=c.id "
        "WHERE c.status IN ('saved','imported') "
        "OR (c.status IN ('new','recommended','maybe_later') "
        "    AND q.quality_status='accepted' "
        f"    AND (COALESCE(s.enabled, 0)=1 {cs_enabled_clause})) "
        f"OR ({active_rejected_candidate_sql('c', 'f')} "
        "    AND q.quality_status='accepted' "
        f"    AND (COALESCE(s.enabled, 0)=1 {cs_enabled_clause}))"
    )
    source_gated_candidates = [
        item
        for item in candidates
        if item["status"] in {"new", "recommended", "maybe_later", "rejected"}
    ]
    eligible_sources = resolve_eligible_candidate_sources(source_gated_candidates)
    discover_eligible_ids = {
        int(item["id"])
        for item in candidates
        if item["status"] in {"new", "recommended", "maybe_later"}
        and int(item["id"]) in eligible_sources
    }
    demote_ids = [
        int(item["id"])
        for item in rows("SELECT id FROM candidates WHERE status='recommended'")
        if int(item["id"]) not in discover_eligible_ids
    ]
    if demote_ids:
        def _demote_ineligible_candidates() -> None:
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

        await run_fenced_write_stage(_demote_ineligible_candidates)
    precomputed_candidate_keys: dict[
        int, tuple[set[tuple[str, ...]], set[tuple[str, ...]]]
    ] = {}
    batch_index_keys_by_id: dict[
        int, tuple[set[tuple[str, ...]], set[tuple[str, ...]]]
    ] = {}
    unread_candidates = []
    for item in candidates:
        is_saved_or_imported = item["status"] in {"saved", "imported"}
        eligible_source = (
            None
            if is_saved_or_imported
            else eligible_sources.get(int(item["id"]))
        )
        if not is_saved_or_imported and eligible_source is None:
            continue
        candidate_keys = book_row_exact_and_prefix_match_keys(item)
        if read_identity_index.matches(item, candidate_keys=candidate_keys):
            continue
        precomputed_candidate_keys[int(item["id"])] = candidate_keys
        unread_candidates.append((item, is_saved_or_imported, eligible_source, candidate_keys))
    decision_index = active_decision_identity_index(
        precomputed_keys=precomputed_candidate_keys
    )
    candidate_keys_by_id: dict[
        int, tuple[set[tuple[str, ...]], set[tuple[str, ...]]]
    ] = {}
    eligible_candidates = []
    for item, is_saved_or_imported, eligible_source, candidate_keys in unread_candidates:
        if item.get("status") == "new" and decision_index.matches_keys(
            *candidate_keys
        ):
            continue
        cid = int(item["id"])
        candidate_keys_by_id[cid] = candidate_keys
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
    candidates = eligible_candidates
    if not candidates: return 0

    interaction_candidates = rows(
        f"""SELECT DISTINCT c.* FROM candidates c WHERE c.id IN (
            SELECT candidate_id FROM (
                SELECT e.candidate_id,e.occurred_at FROM recommendation_events e
                WHERE e.event_type IN ('save','reject','restore','read','librarr_import')
                  AND {event_active_embedding_signal_sql('e', 'uf', 'en', 'ufn')}
                UNION ALL
                SELECT f.candidate_id,f.created_at FROM feedback f
                WHERE f.action IN ('save','reject','restore')
                  AND {feedback_active_sql('f')}
                  AND NOT EXISTS (
                    SELECT 1 FROM recommendation_events e
                    WHERE e.event_key='feedback:' || f.id
                  )
            ) ORDER BY datetime(occurred_at) DESC LIMIT 5000
        ) ORDER BY c.id"""
    )
    candidate_items_by_id = {int(item["id"]): item for item in candidates}
    for item in interaction_candidates:
        candidate_items_by_id.setdefault(int(item["id"]), item)
    candidate_items = list(candidate_items_by_id.values())
    from .publication_year_metadata import attach_publication_years
    with connect() as con:
        verify_connection_restore_fence(con, for_write=True)
        verify_active_job_claim(con)
        attach_publication_years(con, reads, candidates)
    await _checkpoint_stage()
    embedder = embedder or get_embedder(backend, model, url, api_key)
    with embedding_target_fence_scope(fence):
        read_vectors = await cached_vectors(embedder, "read", reads)
        await _checkpoint_stage()
        all_candidate_vectors = await cached_vectors(
            embedder,
            "candidate",
            candidate_items,
            expected_dimensions=_vector_dimensions(read_vectors),
        )
    await _checkpoint_stage()
    vectors_by_id = {
        int(item["id"]): vector
        for item, vector in zip(candidate_items, all_candidate_vectors)
    }
    candidate_vectors = [vectors_by_id[int(item["id"])] for item in candidates]
    with connect() as con:
        verify_connection_restore_fence(con, for_write=True)
        verify_active_job_claim(con)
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

    read_profile = prepare_read_profile(reads, read_vectors)
    ranked = rank_candidates_with_profile(
        read_profile,
        candidates,
        candidate_vectors,
    )
    await _checkpoint_stage()
    candidate_inputs_by_id = {int(item["id"]): item for item in candidates}
    batch_id = uuid.uuid4().hex
    captured_at = datetime.now(UTC).isoformat()
    def _publish_scored_batch() -> None:
        verify_restore_fence(for_write=True)
        verify_active_job_claim()
        with fenced_write_transaction(
            expected_fence=fence,
            check_embedding_target=True,
        ) as con:
            written = []
            to_read_written_ids: list[int] = []
            to_read_written_sources: dict[int, list[str]] = {}
            for upd_idx, candidate in enumerate(ranked):
                if upd_idx and upd_idx % 64 == 0:
                    verify_active_job_claim(con)
                candidate_keys = candidate_keys_by_id.get(int(candidate["id"]))
                if candidate_keys is None:
                    candidate_keys = book_row_exact_and_prefix_match_keys(candidate)
                if (
                    currently_reading_lookup.matches(candidate, candidate_keys=candidate_keys)
                    and candidate.get("status") in {"new", "recommended"}
                ):
                    con.execute(
                        "UPDATE candidates SET status='hidden', score=0, explanation='[]', score_batch_id=NULL, "
                        "updated_at=CURRENT_TIMESTAMP WHERE id=? AND status IN ('new', 'recommended')",
                        (candidate["id"],),
                    )
                    continue
                base_score = float(candidate["score"])
                matched_to_read_rows = to_read_lookup.matching_rows(candidate, candidate_keys=candidate_keys)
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
                cursor = con.execute(
                    "UPDATE candidates SET score=?, explanation=?, score_batch_id=NULL, "
                    "status=CASE WHEN status='new' THEN 'recommended' ELSE status END, "
                    "updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (candidate["score"], json.dumps(candidate["explanation"]), candidate["id"]),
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
                written_ids = {int(item["id"]) for item in written}
                written_inputs = [
                    candidate_inputs_by_id[candidate_id]
                    for candidate_id in candidate_inputs_by_id
                    if candidate_id in written_ids
                ]
                written_vectors = {
                    candidate_id: vectors_by_id[candidate_id]
                    for candidate_id in written_ids
                }
                try:
                    from .scoring_evidence import (
                        build_scoring_batch_evidence,
                        persist_scoring_batch,
                    )

                    read_cache_matches = (
                        getattr(read_vectors, "embedding_backend", None) == embedder.name
                        and getattr(read_vectors, "embedding_model", None) == embedder.model
                    )
                    candidate_cache_matches = (
                        getattr(all_candidate_vectors, "embedding_backend", None)
                        == embedder.name
                        and getattr(all_candidate_vectors, "embedding_model", None)
                        == embedder.model
                    )
                    con.execute("SAVEPOINT scoring_batch_evidence")
                    evidence = build_scoring_batch_evidence(
                        con,
                        captured_at=captured_at,
                        read_history=read_identity_history,
                        rated_reads=reads,
                        candidates=written_inputs,
                        ranked=written,
                        read_vectors=read_vectors,
                        candidate_vectors=written_vectors,
                        backend=embedder.name,
                        model=embedder.model,
                        scoring_batch_size=SCORING_BATCH_SIZE,
                        to_read_candidate_ids=to_read_written_ids,
                        read_document_hashes=getattr(read_vectors, "document_hashes", None),
                        candidate_document_hashes=getattr(
                            all_candidate_vectors, "document_hashes", None
                        ),
                        read_embedding_rows=(
                            getattr(read_vectors, "embedding_rows", None)
                            if read_cache_matches
                            else None
                        ),
                        candidate_embedding_rows=(
                            getattr(all_candidate_vectors, "embedding_rows", None)
                            if candidate_cache_matches
                            else None
                        ),
                        queried_read_ids=(
                            getattr(read_vectors, "queried_ids", None)
                            if read_cache_matches
                            else None
                        ),
                        queried_candidate_ids=(
                            getattr(all_candidate_vectors, "queried_ids", None)
                            if candidate_cache_matches
                            else None
                        ),
                        to_read_candidate_sources=to_read_written_sources,
                    )
                    verify_active_job_claim(con)
                    capture_status = persist_scoring_batch(
                        con,
                        batch_id=batch_id,
                        evidence=evidence,
                        candidate_match_keys=batch_index_keys_by_id,
                    )
                    if capture_status in {"complete", "incomplete"}:
                        marks = ",".join("?" for _ in written_ids)
                        con.execute(
                            f"UPDATE candidates SET score_batch_id=? WHERE id IN ({marks})",
                            (batch_id, *sorted(written_ids)),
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

    await run_fenced_write_stage(_publish_scored_batch)
    return len(candidates)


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

    Scoring intentionally embeds only rated reads and active candidates for
    speed. A provider/model change needs a stronger guarantee: every stored
    entity should be ready for the next scoring or discovery run. Existing
    vectors for the selected provider are replaced only after the complete
    replacement set has been generated successfully.
    """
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
    await _checkpoint_stage()
    # Generate off to the side first. A provider failure must leave both the
    # current provider cache and caches for other providers untouched.
    read_vectors = await cached_vectors(embedder, "read", reads, force=True, persist=False)
    await _checkpoint_stage()
    candidate_vectors = await cached_vectors(
        embedder,
        "candidate",
        candidates,
        force=True,
        persist=False,
        expected_dimensions=_vector_dimensions(read_vectors),
    )
    await _checkpoint_stage()

    def _replace_target_vectors() -> None:
        verify_restore_fence(for_write=True)
        verify_active_job_claim()
        with fenced_write_transaction(
            expected_fence=fence,
            check_embedding_target=True,
        ) as con:
            for entity_type, items, vectors in (
                ("read", reads, read_vectors),
                ("candidate", candidates, candidate_vectors),
            ):
                active_ids = {int(item["id"]) for item in items}
                if items:
                    upsert_rows = [
                        (
                            entity_type,
                            item["id"],
                            embedder.name,
                            embedder.model,
                            vector_blob(vector),
                            len(vector),
                            content_hash(document(item)),
                        )
                        for item, vector in zip(items, vectors)
                    ]
                    for start in range(0, len(upsert_rows), 128):
                        if start:
                            verify_active_job_claim(con)
                        con.executemany(
                            "INSERT INTO embeddings(entity_type,entity_id,backend,model,vector,dimensions,content_hash) "
                            "VALUES(?,?,?,?,?,?,?) ON CONFLICT(entity_type,entity_id,backend,model) "
                            "DO UPDATE SET vector=excluded.vector,dimensions=excluded.dimensions,"
                            "content_hash=excluded.content_hash,updated_at=CURRENT_TIMESTAMP",
                            upsert_rows[start : start + 128],
                        )
                verify_active_job_claim(con)
                existing_rows = con.execute(
                    "SELECT rowid, entity_id FROM embeddings "
                    "WHERE entity_type=? AND backend=? AND model=?",
                    (entity_type, embedder.name, embedder.model),
                ).fetchall()
                orphan_rowids = [
                    int(existing["rowid"])
                    for existing in existing_rows
                    if int(existing["entity_id"]) not in active_ids
                ]
                for start in range(0, len(orphan_rowids), 400):
                    chunk = orphan_rowids[start : start + 400]
                    placeholders = ",".join("?" for _ in chunk)
                    con.execute(
                        f"DELETE FROM embeddings WHERE rowid IN ({placeholders})",
                        chunk,
                    )

    await run_fenced_write_stage(_replace_target_vectors)
    await _checkpoint_stage()
    with embedding_target_fence_scope(fence):
        scored = await score_all(
            backend,
            model,
            url,
            api_key,
            embedder=embedder,
        )
    return {
        "embeddings": len(reads) + len(candidates),
        "scored": scored,
        "backend": embedder.name,
        "model": embedder.model,
    }
