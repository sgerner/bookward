import asyncio
from copy import deepcopy
import hashlib
import json
import zlib
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest

from afterword_engine.config import settings
from afterword_engine.database import connect, initialize, transaction
from afterword_engine.decision_evidence import (
    build_decision_evidence,
    load_decision_evidence,
    purge_recommendation_evidence,
)
from afterword_engine.embeddings import content_hash, vector_blob
from afterword_engine.identity import (
    book_identity_match_index,
    book_row_identity_match_keys,
    read_metadata_identity_hash,
)
from afterword_engine.ranking import rank_candidates
from afterword_engine.scoring import SCORING_BATCH_SIZE, document, score_all
from afterword_engine.scoring_evidence import (
    SCORING_BATCH_SCHEMA_VERSION,
    V9_SCORING_POLICY_VERSION,
    V10_SCORING_POLICY_VERSION,
    build_scoring_batch_evidence,
    load_scoring_batch,
    replay_scoring_batch,
    verify_scoring_batch_replay,
)


@pytest.fixture()
def database(tmp_path: Path):
    settings.db = str(tmp_path / "scoring-evidence.db")
    initialize()
    return settings.db


class _CachedEmbedder:
    name = "local"
    model = "test-model"

    async def embed(self, _texts):
        raise AssertionError("the fixture should use the stored exact vectors")


def _candidate(con, title, author):
    source_id = con.execute(
        "SELECT id FROM sources WHERE url='builtin://upcoming'"
    ).fetchone()[0]
    candidate_id = con.execute(
        "INSERT INTO candidates(title,author,description,genres,status,normalized_key,source_id) "
        "VALUES(?,?,?,?,'new',?,?)",
        (
            title,
            author,
            f"A grounded description for {title}.",
            json.dumps(["Science fiction"]),
            f"{title} {author}",
            source_id,
        ),
    ).lastrowid
    con.execute(
        "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.85 "
        "WHERE candidate_id=?",
        (candidate_id,),
    )
    return int(candidate_id)


def test_batch_ranker_uses_the_shared_local_reference_gate(monkeypatch):
    from types import SimpleNamespace

    from afterword_engine import scoring
    from afterword_engine.read_profile import prepare_read_profile
    from afterword_engine.ranking import SHORT_LOCAL_HISTORY_THROUGH

    profile = prepare_read_profile(
        [
            {"id": 1, "title": "Distant Lanterns", "author": "Writer 0", "rating": 5},
            {"id": 2, "title": "Atlas", "author": "Writer 1", "rating": 3},
        ],
        [[1.0, 0.0], [1.0, 0.0]],
        exact_words=True,
    )
    reference, model = object(), object()
    full_catalog = SimpleNamespace(library=object())
    seen = []
    monkeypatch.setattr(scoring, "verify_restore_fence", lambda **_kwargs: None)
    monkeypatch.setattr(scoring, "configured_book_reference", lambda: reference)
    monkeypatch.setattr(scoring, "configured_reader_model", lambda: model)
    monkeypatch.setattr(scoring, "configured_open_catalog", lambda: full_catalog)
    monkeypatch.setattr(scoring, "rank_candidates_with_profile", lambda *a, **kw: seen.append(kw) or [])

    def call_stage():
        candidate = {"id": 81, "title": "Fallen Lanterns", "author": "Other Writer"}
        scoring._rank_scoring_candidates_stage(
            [], [[1.0, 0.0]] * profile.size, [candidate], [candidate], [[0.0, 1.0]],
            (profile, None), None, None,
        )

    monkeypatch.setattr(scoring.settings, "community_ratings_enabled", True)
    call_stage()
    assert seen[-1]["short_local_history_through"] == SHORT_LOCAL_HISTORY_THROUGH

    for book_reference, reader_model, open_catalog in (
        (None, model, full_catalog),
        (reference, None, full_catalog),
        (reference, model, None),
        (reference, model, SimpleNamespace()),
        (reference, model, SimpleNamespace(library=None)),
    ):
        monkeypatch.setattr(scoring, "configured_book_reference", lambda value=book_reference: value)
        monkeypatch.setattr(scoring, "configured_reader_model", lambda value=reader_model: value)
        monkeypatch.setattr(scoring, "configured_open_catalog", lambda value=open_catalog: value)
        call_stage()
        assert seen[-1]["short_local_history_through"] is None

    monkeypatch.setattr(scoring.settings, "community_ratings_enabled", False)
    monkeypatch.setattr(scoring, "configured_book_reference", lambda: reference)
    monkeypatch.setattr(scoring, "configured_reader_model", lambda: model)
    monkeypatch.setattr(scoring, "configured_open_catalog", lambda: full_catalog)
    call_stage()
    assert seen[-1]["short_local_history_through"] is None


def test_short_local_history_replay_uses_only_archived_full_reference_coverage(database):
    from afterword_engine.ranking import SHORT_LOCAL_HISTORY_THROUGH, rank_candidates_with_profile
    from afterword_engine.read_profile import prepare_read_profile

    reads = [
        {"id": i, "title": "Distant Lanterns" if i == 1 else f"Atlas {i}",
         "author": f"Writer {i}", "rating": 5 if i == 1 else 3}
        for i in range(1, 5)
    ]
    candidates = [{
        "id": 90, "title": "Fallen Lanterns", "author": "Other Writer",
        "description": "A new journey", "genres": ["fiction"], "catalog_confidence": 1.0,
    }]
    read_vectors = [[1.0, 0.0]] * len(reads)
    candidate_vectors = {90: [0.0, 1.0]}
    full_availability = {
        "enabled": True,
        "book_reference_sha256": "a" * 64,
        "reader_model_sha256": "b" * 64,
        "open_catalog_sha256": "c" * 64,
        "library_subjects_sha256": "d" * 64,
    }

    def make_archive(limit, availability, *, version=V10_SCORING_POLICY_VERSION):
        profile = prepare_read_profile(reads, read_vectors, exact_words=True)
        ranked = rank_candidates_with_profile(
            profile, candidates, [candidate_vectors[90]], calibrated_topics=True,
            min_personal_ratings=10, short_local_history_through=limit,
            replay_reference_signals=True,
        )
        with connect() as con:
            archive = build_scoring_batch_evidence(
                con,
                captured_at="2026-10-02T00:00:00+00:00",
                read_history=reads,
                rated_reads=reads,
                candidates=candidates,
                ranked=ranked,
                read_vectors=read_vectors,
                candidate_vectors=candidate_vectors,
                backend="local",
                model="test-local-hash-v1",
                scoring_batch_size=64,
                exact_word_similarity=True,
                reference_availability=availability,
            )
        assert archive["capture_status"] == "complete"
        archive["policy"]["version"] = version
        return archive

    full_archive = make_archive(SHORT_LOCAL_HISTORY_THROUGH, full_availability)
    replay = replay_scoring_batch(
        full_archive, compare_v4=True, compare_v5=True, compare_v6=True,
        compare_v7=True, compare_v8=True, compare_v9=True,
    )
    assert replay["verification"]["matches_archived"] is True
    archived_score = replay["candidate_outputs"][0]["base_score"]
    assert replay["v9_base_scores"][90] != archived_score
    assert replay["v8_base_scores"][90] == replay["v9_base_scores"][90]
    assert {
        "v4_base_scores", "v5_base_scores", "v6_base_scores", "v7_base_scores",
        "v8_base_scores", "v9_base_scores",
    }.issubset(replay)

    # The same v10 code follows each archive's original availability and opt-in.
    disabled = dict(full_availability, enabled=False)
    for availability in (
        disabled,
        dict(full_availability, book_reference_sha256="invalid"),
        {key: value for key, value in full_availability.items() if key != "library_subjects_sha256"},
    ):
        archive = make_archive(None, availability)
        result = replay_scoring_batch(archive, compare_v9=True)
        assert result["verification"]["matches_archived"] is True
        assert result["v9_base_scores"][90] == result["candidate_outputs"][0]["base_score"]

    # v9 archives stay on their original policy and never acquire the v10 rule.
    old_archive = make_archive(None, full_availability, version=V9_SCORING_POLICY_VERSION)
    old_replay = replay_scoring_batch(old_archive, compare_v8=True, compare_v9=True)
    assert old_replay["verification"]["matches_archived"] is True
    assert "v8_base_scores" in old_replay
    assert "v9_base_scores" not in old_replay


def _store_vector(con, entity_type, entity_id, item, vector):
    array = np.asarray(vector, dtype=np.float32)
    con.execute(
        "INSERT INTO embeddings(entity_type,entity_id,backend,model,vector,dimensions,content_hash) "
        "VALUES(?,?,?,?,?,?,?)",
        (
            entity_type,
            entity_id,
            "local",
            "test-model",
            vector_blob(array),
            int(array.size),
            content_hash(document(item)),
        ),
    )


def _create_production_shape(database):
    with transaction() as con:
        con.execute("DELETE FROM recommendation_runs")
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM reads")
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES('embedding_backend','local',0) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value"
        )
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES('embedding_model','test-model',0) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value"
        )
        rated_id = con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source) "
            "VALUES('A Favorite','R. Reader',5,'2024-03-10','fixture')"
        ).lastrowid
        unrated_id = con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source) "
            "VALUES('Already Read','U. Reader',NULL,'2022-05-01','fixture')"
        ).lastrowid
        excluded_id = _candidate(con, "Already Read", "U. Reader")
        eligible_id = _candidate(con, "A New Book", "N. Writer")
        rated = dict(con.execute("SELECT * FROM reads WHERE id=?", (rated_id,)).fetchone())
        unrated = dict(con.execute("SELECT * FROM reads WHERE id=?", (unrated_id,)).fetchone())
        eligible = dict(
            con.execute(
                "SELECT c.*,s.name source_name,s.weight source_weight,"
                "q.work_id quality_work_id,q.provider quality_provider,"
                "q.isbn13 quality_isbn13,q.isbn10 quality_isbn10,"
                "CASE WHEN q.quality_score>0 THEN q.quality_score "
                "WHEN q.quality_status='accepted' THEN 0.85 ELSE 0 END AS catalog_confidence "
                "FROM candidates c JOIN sources s ON s.id=c.source_id "
                "JOIN candidate_quality q ON q.candidate_id=c.id WHERE c.id=?",
                (eligible_id,),
            ).fetchone()
        )
        _store_vector(con, "read", rated_id, rated, [0.8, 0.2, 0.1])
        _store_vector(con, "read", unrated_id, unrated, [0.3, 0.6, 0.1])
        _store_vector(con, "candidate", eligible_id, eligible, [0.7, 0.4, 0.2])
    return int(rated_id), int(unrated_id), int(excluded_id), int(eligible_id)


def _served_candidate(con, candidate_id):
    return dict(
        con.execute(
            "SELECT c.*,s.name source_name,s.weight source_weight,"
            "q.work_id quality_work_id,q.provider quality_provider,"
            "q.isbn13 quality_isbn13,q.isbn10 quality_isbn10,"
            "CASE WHEN q.quality_score>0 THEN q.quality_score "
            "WHEN q.quality_status='accepted' THEN 0.85 ELSE 0 END AS catalog_confidence "
            "FROM candidates c JOIN sources s ON s.id=c.source_id "
            "JOIN candidate_quality q ON q.candidate_id=c.id WHERE c.id=?",
            (candidate_id,),
        ).fetchone()
    )


@pytest.mark.parametrize(
    ("backend", "model", "adjustment_applies"),
    [
        ("fastembed", "BAAI/bge-small-en-v1.5", True),
        ("ollama", "qwen3-embedding:0.6b", False),
    ],
)
def test_semantic_title_interest_survives_score_archive_and_policy_comparison(
    database, backend, model, adjustment_applies,
):
    model_id = model

    class SemanticEmbedder(_CachedEmbedder):
        name = backend
        model = model_id

    _create_production_shape(database)
    with transaction() as con:
        # Share a title term with the favorite, without sharing an author.
        for index in range(5):
            read_id = con.execute(
                "INSERT INTO reads(title,author,rating,source) VALUES(?,?,3,'fixture')",
                (f"Unrelated Book {index}", f"Unrelated Writer {index}"),
            ).lastrowid
            read = dict(con.execute("SELECT * FROM reads WHERE id=?", (read_id,)).fetchone())
            _store_vector(con, "read", read_id, read, [1, 0, 0])
        candidate_id = _candidate(con, "Favorite Poems", "Example Poet")
        _store_vector(con, "candidate", candidate_id, _served_candidate(con, candidate_id), [0, 1, 0])
        con.execute("UPDATE settings SET value=? WHERE key='embedding_backend'", (backend,))
        con.execute("UPDATE settings SET value=? WHERE key='embedding_model'", (model,))
        con.execute("UPDATE embeddings SET backend=?,model=?", (backend, model))
    assert asyncio.run(score_all(embedder=SemanticEmbedder())) == 2
    with connect() as con:
        batch_id = con.execute("SELECT score_batch_id FROM candidates WHERE id=?", (candidate_id,)).fetchone()[0]
        batch = load_scoring_batch(con, batch_id)
    decision = batch["decision"]
    policy = decision["policy"]
    assert policy["semantic_interests"] is True
    assert policy["exact_word_similarity"] is False
    assert policy["embedding_backend"] == backend
    assert policy["embedding_model"] == model
    assert verify_scoring_batch_replay(batch)["matches_archived"]
    replay = replay_scoring_batch(batch, compare_v4=True, compare_v8=True)
    scores = {item["candidate_id"]: item["base_score"] for item in replay["candidate_outputs"]}
    assert scores[candidate_id] > replay["v4_base_scores"][candidate_id]
    if adjustment_applies:
        assert scores[candidate_id] > replay["v8_base_scores"][candidate_id]
    else:
        assert scores[candidate_id] == replay["v8_base_scores"][candidate_id]

    # The v8 archive path stays exact and does not inherit the new semantic rule.
    v8_decision = deepcopy(decision)
    v8_decision["policy"]["version"] = "rank-candidates-personal-confidence-v8"
    for output in v8_decision["candidate_outputs"]:
        output["base_score"] = replay["v8_base_scores"][int(output["candidate_id"])]
        output["score"] = output["base_score"]
    assert verify_scoring_batch_replay(v8_decision)["matches_archived"]

    if adjustment_applies:
        wrong_vector_pair = deepcopy(decision)
        for source_key in ("_vector_artifacts", "vectors"):
            for vector in wrong_vector_pair.get(source_key) or ():
                if vector.get("entity_type") == "read":
                    vector["model"] = "qwen3-embedding:0.6b"
                    break
        assert not verify_scoring_batch_replay(wrong_vector_pair)["matches_archived"]
    # A recording without the flag must not silently use today's default.
    before = {**decision, "policy": {k: v for k, v in policy.items() if k != "semantic_interests"}}
    assert not verify_scoring_batch_replay(before)["matches_archived"]


def test_book_edits_during_embedding_cannot_inherit_scores_vectors_or_hidden_status(database):
    _, _, _, keep_id = _create_production_shape(database)
    with transaction() as con:
        edit_id = _candidate(con, "Before Edit", "A. Author")
        quality_id = _candidate(con, "Catalog Correction", "J. Johnson")
        removed_id = _candidate(con, "Since Removed", "D. Author")
        hidden_id = _candidate(con, "Reading Now", "Current Author")
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf,title,author) "
            "VALUES('currently-reading','Reading Now','Current Author')"
        )

    class ChangingEmbedder(_CachedEmbedder):
        async def embed(self, texts):
            # A refresh can update several rows in the same timestamp tick.
            with transaction() as con:
                con.execute("UPDATE candidates SET description='New synopsis' WHERE id=?", (edit_id,))
                con.execute("UPDATE candidates SET note='Keep me' WHERE id=?", (keep_id,))
                con.execute("UPDATE candidate_quality SET quality_score=1 WHERE candidate_id=?", (quality_id,))
                con.execute("DELETE FROM candidates WHERE id IN (?, ?)", (removed_id, hidden_id))
                con.execute(
                    "INSERT INTO candidates(id,title,author,normalized_key) VALUES(?,?,?,?)",
                    (hidden_id, "A Replacement", "Another Author", "replacement"),
                )
            return [[0.55, 0.45, 0.35] for _ in texts]

    assert asyncio.run(score_all(embedder=ChangingEmbedder())) == 1
    with connect() as con:
        for cid in (edit_id, quality_id, hidden_id):
            row = con.execute("SELECT status,score,score_batch_id FROM candidates WHERE id=?", (cid,)).fetchone()
            assert tuple(row) == ("new", 0, None)
        cached = {
            row[0] for row in con.execute("SELECT entity_id FROM embeddings WHERE entity_type='candidate'")
        }
        assert cached == {keep_id, quality_id}
        row = con.execute("SELECT status,note,score_batch_id FROM candidates WHERE id=?", (keep_id,)).fetchone()
        assert row["status"] == "recommended" and row["note"] == "Keep me"
        batch = load_scoring_batch(con, row["score_batch_id"])
        assert [item["id"] for item in batch["decision"]["candidate_inputs"]] == [keep_id]
        assert verify_scoring_batch_replay(batch)["matches_archived"]


def test_history_edit_during_embedding_defers_publication_to_queued_rescore(database):
    from afterword_engine.main import ReadingHistoryRatingIn, update_reading_history_rating
    from afterword_engine.rebuild_scheduling import enqueue_followup_job

    rated_id, _, _, eligible_id = _create_production_shape(database)
    assert asyncio.run(score_all(embedder=_CachedEmbedder())) == 1
    with transaction() as con:
        prior = con.execute("SELECT score_batch_id FROM candidates WHERE id=?", (eligible_id,)).fetchone()[0]
        added_id = _candidate(con, "Unscored Book", "S. Author")
        queued_job_id = enqueue_followup_job("score", connection=con)

    class EditingEmbedder(_CachedEmbedder):
        async def embed(self, texts):
            updated = update_reading_history_rating(
                rated_id, ReadingHistoryRatingIn(rating=2)
            )
            assert updated["job_id"] == queued_job_id
            return [[0.55, 0.45, 0.35] for _ in texts]

    assert asyncio.run(score_all(embedder=EditingEmbedder())) == 0
    with connect() as con:
        assert con.execute("SELECT score_batch_id FROM candidates WHERE id=?", (eligible_id,)).fetchone()[0] == prior
        assert con.execute("SELECT status FROM candidates WHERE id=?", (added_id,)).fetchone()[0] == "new"
        assert con.execute("SELECT COUNT(*) FROM scoring_batches").fetchone()[0] == 1
        queued = con.execute(
            "SELECT id,status FROM jobs WHERE kind='score' AND status='queued'"
        ).fetchone()
        assert tuple(queued) == (queued_job_id, "queued")
    # A job already queued at input capture is not a new invalidation.
    assert asyncio.run(score_all(embedder=_CachedEmbedder())) == 2
    with connect() as con:
        current = con.execute("SELECT score_batch_id FROM candidates WHERE id=?", (eligible_id,)).fetchone()[0]
        assert current and current != prior
        batch = load_scoring_batch(con, current)
        assert batch["decision"]["input_selection"]["rated_read_ids"] == [rated_id]
        assert batch["decision"]["rated_read_inputs"][0]["rating"] == 2
        assert verify_scoring_batch_replay(batch)["matches_archived"]


@pytest.mark.parametrize("kind", ["score", "sync"])
def test_deferred_score_behind_rebuild_stays_stale_until_publish(database, monkeypatch, kind):
    from afterword_engine import main, scoring, source_fetch_state
    from afterword_engine.rebuild_scheduling import enqueue_followup_job, schedule_eager_rescore_if_needed

    _, _, _, eligible_id = _create_production_shape(database)
    assert asyncio.run(score_all(embedder=_CachedEmbedder())) == 1
    with transaction() as con:
        source_fetch_state.mark_scores_fresh(con)
        prior = con.execute("SELECT score_batch_id FROM candidates WHERE id=?", (eligible_id,)).fetchone()[0]
        added_id = _candidate(con, "Unscored Book", "S. Author")
    rebuilds = []

    class EditingEmbedder(_CachedEmbedder):
        async def embed(self, texts):
            with transaction() as con:
                job_id = enqueue_followup_job("rebuild_embeddings", connection=con)
                con.execute("UPDATE candidates SET status='saved' WHERE id=?", (eligible_id,))
                assert schedule_eager_rescore_if_needed(connection=con) == job_id
                rebuilds.append(job_id)
            return [[0.55, 0.45, 0.35] for _ in texts]

    monkeypatch.setattr(scoring, "get_embedder", lambda *args: EditingEmbedder())
    monkeypatch.setattr(main, "queue_llm_scoring_if_needed", lambda: pytest.fail("stale predictions"))
    monkeypatch.setattr(main, "queue_digest_if_due", lambda: pytest.fail("stale digest"))
    if kind == "score":
        result = asyncio.run(main.handle_job("score"))
        assert result == {"scored": 0, "digest_job_id": None, "followup_job_id": rebuilds[0]}
    else:
        assert asyncio.run(main._score_all_for_current_settings()) == (0, True)
    assert len(rebuilds) == 1
    with transaction() as con:
        assert con.execute("SELECT score_batch_id FROM candidates WHERE id=?", (eligible_id,)).fetchone()[0] == prior
        assert con.execute("SELECT status FROM candidates WHERE id=?", (added_id,)).fetchone()[0] == "new"
        assert not con.execute("SELECT 1 FROM jobs WHERE kind='score' AND status='queued'").fetchone()
        con.execute("UPDATE jobs SET status='failed' WHERE id=?", (rebuilds[0],))
    assert not source_fetch_state.scores_are_fresh()
    assert source_fetch_state.stored_scores_need_new_policy()
    main._queue_score_policy_upgrade()
    with connect() as con:
        assert con.execute("SELECT COUNT(*) FROM jobs WHERE kind='score' AND status='queued'").fetchone()[0] == 1


def test_deduplicated_rescore_schedulers_advance_input_revision(database):
    from afterword_engine.rebuild_scheduling import (
        enqueue_followup_job,
        schedule_eager_rescore_if_needed,
        score_input_revision,
    )

    with transaction() as con:
        first_id = enqueue_followup_job("score", connection=con)
        first_revision = score_input_revision(con)
        second_id = enqueue_followup_job("score", connection=con)
        second_revision = score_input_revision(con)
        eager_id = schedule_eager_rescore_if_needed(connection=con)
        eager_revision = score_input_revision(con)

    assert second_id == eager_id == first_id
    assert first_revision < second_revision < eager_revision


@pytest.mark.parametrize("edit", ["rating", "exclude", "completion", "delete", "mark_read", "save"])
def test_rescore_queue_failure_rolls_back_reader_edit(database, edit, monkeypatch):
    import sqlite3

    from afterword_engine import main, source_fetch_state
    from afterword_engine.rebuild_scheduling import score_input_revision

    rated, _, _, book = _create_production_shape(database)
    with transaction() as con:
        con.execute("UPDATE candidates SET status='recommended' WHERE id=?", (book,))
        con.execute("DELETE FROM jobs")
        source_fetch_state.mark_scores_fresh(con)
        before = score_input_revision(con)
        con.execute(
            "CREATE TRIGGER refuse_rescore BEFORE INSERT ON jobs WHEN NEW.kind='score' BEGIN "
            "SELECT RAISE(ABORT,'queue failure'); END"
        )
    clears = []
    monkeypatch.setattr(main, "clear_llm_rerank_cache", clears.append)
    with pytest.raises(sqlite3.IntegrityError, match="queue failure"):
        if edit == "rating":
            main.update_reading_history_rating(rated, main.ReadingHistoryRatingIn(rating=2))
        elif edit == "exclude":
            main.bulk_edit_reading_history(
                main.BulkReadingHistoryEditIn(ids=[rated], exclude_from_recommendations=True)
            )
        elif edit == "completion":
            main.create_reading_history_completion(
                rated, main.ReadCompletionCreateIn(read_at="2025-01-01", rating=3)
            )
        elif edit == "delete":
            main.delete_reading_history_entry(rated)
        elif edit == "mark_read":
            main.mark_recommendation_read(book, main.MarkReadIn(rating=4))
        else:
            main._apply_feedback(book, main.FeedbackIn(action="save"))

    with connect() as con:
        assert score_input_revision(con) == before
        assert con.execute("SELECT COUNT(*) FROM reads").fetchone()[0] == 2
        assert tuple(con.execute(
            "SELECT rating,exclude_from_recommendations FROM reads WHERE id=?", (rated,)
        ).fetchone()) == (5, 0)
        assert not con.execute("SELECT 1 FROM read_completions WHERE read_id=?", (rated,)).fetchone()
        assert con.execute("SELECT status FROM candidates WHERE id=?", (book,)).fetchone()[0] == "recommended"
        assert not con.execute("SELECT 1 FROM feedback WHERE candidate_id=?", (book,)).fetchone()
    assert source_fetch_state.scores_are_fresh()
    assert clears == []


def test_reratings_immediately_retire_fresh_scores_even_when_job_reused(database):
    from afterword_engine import main, source_fetch_state
    from afterword_engine.rebuild_scheduling import score_input_revision

    rated, _, _, _ = _create_production_shape(database)
    with transaction() as con:
        source_fetch_state.mark_scores_fresh(con)
        before = score_input_revision(con)
    result = main.update_reading_history_rating(rated, main.ReadingHistoryRatingIn(review="Private note"))
    assert result["job_id"] is None
    assert source_fetch_state.scores_are_fresh()
    with connect() as con:
        assert score_input_revision(con) == before

    first = main.update_reading_history_rating(rated, main.ReadingHistoryRatingIn(rating=2))
    assert not source_fetch_state.scores_are_fresh()
    with transaction() as con:
        source_fetch_state.mark_scores_fresh(con)
        assert score_input_revision(con) == before + 1
    second = main.update_reading_history_rating(rated, main.ReadingHistoryRatingIn(rating=3))
    assert first["job_id"] and first["job_id"] == second["job_id"]
    assert not source_fetch_state.scores_are_fresh()
    with connect() as con:
        assert score_input_revision(con) == before + 2
        assert con.execute("SELECT COUNT(*) FROM jobs WHERE kind='score' AND status='queued'").fetchone()[0] == 1


def test_save_retires_scores_when_a_pending_rebuild_will_handle_the_edit(database):
    from afterword_engine import main, source_fetch_state
    from afterword_engine.rebuild_scheduling import enqueue_followup_job, score_input_revision

    _, _, _, book = _create_production_shape(database)
    with transaction() as con:
        con.execute("UPDATE candidates SET status='recommended' WHERE id=?", (book,))
        con.execute("DELETE FROM jobs")
        source_fetch_state.mark_scores_fresh(con)
        before = score_input_revision(con)
        rebuild = enqueue_followup_job("rebuild_embeddings", connection=con)
    assert source_fetch_state.scores_are_fresh()
    main._apply_feedback(book, main.FeedbackIn(action="save"))
    assert not source_fetch_state.scores_are_fresh()
    with connect() as con:
        assert score_input_revision(con) == before + 1
        pending = con.execute(
            "SELECT id FROM jobs WHERE kind IN ('score','rebuild_embeddings') AND status='queued'"
        ).fetchall()
        assert [job[0] for job in pending] == [rebuild]
        assert con.execute("SELECT status FROM candidates WHERE id=?", (book,)).fetchone()[0] == "saved"


def test_scoring_job_archives_and_replays_actual_scored_inputs(database):
    rated_id, unrated_id, excluded_id, eligible_id = _create_production_shape(database)
    assert asyncio.run(score_all(embedder=_CachedEmbedder())) == 1

    with connect() as con:
        row = con.execute(
            "SELECT score,explanation,score_batch_id FROM candidates WHERE id=?",
            (eligible_id,),
        ).fetchone()
        assert row["score_batch_id"]
        batch_id = row["score_batch_id"]
        assert con.execute(
            "SELECT 1 FROM candidates WHERE id=? AND score_batch_id IS NULL", (excluded_id,)
        ).fetchone() is not None
        archived = load_scoring_batch(con, batch_id)

        assert archived["capture_status"] == "complete"
        decision = archived["decision"]
        assert decision["input_selection"]["rated_read_ids"] == [rated_id]
        assert [item["id"] for item in decision["read_history"]] == [rated_id, unrated_id]
        assert [item["id"] for item in decision["rated_read_inputs"]] == [rated_id]
        assert [item["id"] for item in decision["candidate_inputs"]] == [eligible_id]
        assert len(decision["read_identity_projection"]) == 2
        assert len(decision["vectors"]) == 2
        assert decision["policy"]["scoring_batch_size"] == SCORING_BATCH_SIZE
        assert "scoring_evidence.py" in decision["policy"]["source_hashes"]
        assert archived["candidate_links"][0]["score"] == row["score"]
        safe_decision = {
            **decision,
            "vectors": [
                {key: value for key, value in item.items() if key != "vector_bytes"}
                for item in decision["vectors"]
            ],
        }
        serialized_decision = json.dumps(safe_decision)
        assert "BOOKWARD_BUILD_ID" not in serialized_decision
        assert "api_key" not in serialized_decision.lower()
        assert "session_id" not in serialized_decision.lower()

        vector_map = {
            (item["entity_type"], int(item["entity_id"])): np.frombuffer(
                item["vector_bytes"], dtype="<f4"
            )
            for item in decision["vectors"]
        }
        replayed = rank_candidates(
            decision["rated_read_inputs"],
            [vector_map[("read", rated_id)]],
            decision["candidate_inputs"],
            [vector_map[("candidate", eligible_id)]],
        )
        expected = decision["candidate_outputs"][0]
        assert replayed[0]["score"] == expected["score"] == row["score"]
        assert replayed[0]["metadata_confidence"] == expected["metadata_confidence"]
        assert replayed[0]["explanation"] == expected["explanation"] == json.loads(row["explanation"])

        served = _served_candidate(con, eligible_id)
        provenance = build_decision_evidence(
            con,
            base_pool=[served],
            personalized_pool=[served],
            final_pool=[served],
            interaction_events=[],
            cached_vectors={eligible_id: vector_map[("candidate", eligible_id)]},
            ranking_metadata={},
            discovery_slate_metadata={},
            request_context={"ranking_at": datetime.now(UTC).isoformat()},
        )
        base = provenance["base_score_provenance"]
        assert base["derivation_status"] == "complete"
        assert base["candidates"][0]["status"] == "replayable"
        assert base["candidates"][0]["input_freshness"] == "matches_batch_input"
        payload_length = con.execute(
            "SELECT length(payload) FROM scoring_batches WHERE id=?", (batch_id,)
        ).fetchone()[0]
        header = con.execute(
            "SELECT reason,captured_at FROM scoring_batches WHERE id=?", (batch_id,)
        ).fetchone()
        budget_expected = (
            192 + len(header["reason"].encode()) + len(header["captured_at"].encode()) + payload_length
            + con.execute("SELECT COALESCE(SUM(length(vector)),0) FROM recommendation_evidence_vectors").fetchone()[0]
            + 96 * con.execute("SELECT COUNT(*) FROM scoring_batch_vectors").fetchone()[0]
            + con.execute(
                "SELECT COALESCE(SUM(96+length(identity_hash)+length(input_content_hash)),0) "
                "FROM scoring_batch_candidates"
            ).fetchone()[0]
            + 64 * con.execute("SELECT COUNT(*) FROM scoring_batch_reads").fetchone()[0]
        )
        assert con.execute(
            "SELECT used_bytes FROM recommendation_evidence_budget WHERE id=1"
        ).fetchone()[0] == budget_expected

        # Description edits leave the archived job replayable but explicitly
        # mark the serving-time candidate document as stale.
        con.execute("UPDATE candidates SET description='Updated after scoring' WHERE id=?", (eligible_id,))
        changed = _served_candidate(con, eligible_id)
        stale = build_decision_evidence(
            con,
            base_pool=[changed],
            personalized_pool=[changed],
            final_pool=[changed],
            interaction_events=[],
            cached_vectors={eligible_id: vector_map[("candidate", eligible_id)]},
            ranking_metadata={},
            discovery_slate_metadata={},
            request_context={},
        )["base_score_provenance"]
        assert stale["derivation_status"] == "complete"
        assert stale["stale_input_candidate_count"] == 1
        assert stale["candidates"][0]["status"] == "replayable"
        assert stale["candidates"][0]["input_freshness"] == "stale_batch_input"


def test_score_all_reuses_cached_vector_hashes_and_embedding_rows_with_lazy_fallback(
    database, monkeypatch
):
    from afterword_engine import scoring as scoring_module
    from afterword_engine import scoring_evidence as scoring_evidence_module
    from afterword_engine.scoring import cached_vectors

    rated_id, _unrated_id, _excluded_id, eligible_id = _create_production_shape(database)
    with transaction() as con:
        fresh_read_id = con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source) "
            "VALUES('Fresh Rated Read','F. Reader',4,'2025-01-15','fixture')"
        ).lastrowid
        fresh_candidate_id = _candidate(con, "Fresh Generated Candidate", "G. Writer")

    class _GeneratingEmbedder:
        name = "local"
        model = "test-model"

        async def embed(self, texts):
            return [[0.55, 0.45, 0.35] for _ in texts]

    scoring_hash_calls: list[str] = []
    evidence_hash_calls: list[str] = []
    cache_row_queries: list[list[tuple[str, int]]] = []
    canonical_calls: list[int] = []
    real_content_hash = content_hash
    real_vector_cache_rows = scoring_evidence_module._vector_cache_rows
    real_canonical_json = scoring_evidence_module._canonical_json

    def _count_scoring_hash(text: str) -> str:
        scoring_hash_calls.append(text)
        return real_content_hash(text)

    def _count_evidence_hash(text: str) -> str:
        evidence_hash_calls.append(text)
        return real_content_hash(text)

    def _count_vector_cache_rows(con, *, backend: str, model: str, entities):
        cache_row_queries.append(list(entities))
        return real_vector_cache_rows(
            con, backend=backend, model=model, entities=entities
        )

    def _count_canonical_json(value) -> bytes:
        encoded = real_canonical_json(value)
        canonical_calls.append(len(encoded))
        return encoded

    monkeypatch.setattr(scoring_module, "content_hash", _count_scoring_hash)
    monkeypatch.setattr(scoring_evidence_module, "content_hash", _count_evidence_hash)
    monkeypatch.setattr(
        scoring_evidence_module, "_vector_cache_rows", _count_vector_cache_rows
    )
    monkeypatch.setattr(
        scoring_evidence_module, "_canonical_json", _count_canonical_json
    )

    assert asyncio.run(score_all(embedder=_GeneratingEmbedder())) == 2
    # 3 reads (2 rated + 1 unrated) + 2 eligible candidates hashed once in cached_vectors; zero in scoring_evidence.
    assert len(scoring_hash_calls) == 5
    assert evidence_hash_calls == []
    assert cache_row_queries == []
    # Exactly 1 _canonical_json call across build_scoring_batch_evidence + persist_scoring_batch.
    assert len(canonical_calls) == 1

    with connect() as con:
        batch_id = con.execute(
            "SELECT score_batch_id FROM candidates WHERE id=?", (eligible_id,)
        ).fetchone()[0]
        raw_stored_json = zlib.decompress(
            con.execute(
                "SELECT payload FROM scoring_batches WHERE id=?", (batch_id,)
            ).fetchone()[0]
        )
        evidence_hash_calls.clear()
        archived = load_scoring_batch(con, batch_id)
        # load_scoring_batch only hashes candidate inputs (2 candidates).
        assert len(evidence_hash_calls) == 2

        vectors_by_key = {
            (item["entity_type"], int(item["entity_id"])): item
            for item in archived["decision"]["vectors"]
        }
        assert len(vectors_by_key) == 4
        for key in (
            ("read", int(rated_id)),
            ("read", int(fresh_read_id)),
            ("candidate", int(eligible_id)),
            ("candidate", int(fresh_candidate_id)),
        ):
            assert vectors_by_key[key]["source_hash_status"] == "cache_match"
            assert vectors_by_key[key]["dimension_status"] == "cache_match"
        assert verify_scoring_batch_replay(archived)["matches_archived"] is True
        assert verify_scoring_batch_replay(archived)["max_score_drift"] == 0.0

        # Direct build_scoring_batch_evidence fallback without precomputed metadata
        # computes content_hash once per entity, queries _vector_cache_rows once, and
        # produces byte-identical canonical JSON.
        evidence_hash_calls.clear()
        cache_row_queries.clear()
        canonical_calls.clear()
        dec = archived["decision"]
        read_vecs = [
            np.frombuffer(
                vectors_by_key[("read", int(item["id"]))]["vector_bytes"], dtype="<f4"
            )
            for item in dec["rated_read_inputs"]
        ]
        cand_vecs = {
            int(item["id"]): np.frombuffer(
                vectors_by_key[("candidate", int(item["id"]))]["vector_bytes"],
                dtype="<f4",
            )
            for item in dec["candidate_inputs"]
        }
        fallback = build_scoring_batch_evidence(
            con,
            captured_at=archived["captured_at"],
            read_history=dec["read_history"],
            rated_reads=dec["rated_read_inputs"],
            candidates=dec["candidate_inputs"],
            ranked=[
                {**item, "id": item["candidate_id"]}
                for item in dec["candidate_outputs"]
            ],
            read_vectors=read_vecs,
            candidate_vectors=cand_vecs,
            backend=dec["policy"]["embedding_backend"],
            model=dec["policy"]["embedding_model"],
            scoring_batch_size=dec["policy"]["scoring_batch_size"],
            reference_availability=dec["policy"]["reference_availability"],
            to_read_candidate_ids=dec["input_selection"]["to_read_candidate_ids"],
        )
        assert fallback["capture_status"] == "complete"
        assert len(evidence_hash_calls) == 4
        assert len(cache_row_queries) == 1
        assert len(canonical_calls) == 1
        assert fallback["_raw_json"] == raw_stored_json

        # Partial metadata fallback only hashes and queries missing entities.
        evidence_hash_calls.clear()
        cache_row_queries.clear()
        partial = build_scoring_batch_evidence(
            con,
            captured_at=archived["captured_at"],
            read_history=dec["read_history"],
            rated_reads=dec["rated_read_inputs"],
            candidates=dec["candidate_inputs"],
            ranked=[
                {**item, "id": item["candidate_id"]}
                for item in dec["candidate_outputs"]
            ],
            read_vectors=read_vecs,
            candidate_vectors=cand_vecs,
            backend=dec["policy"]["embedding_backend"],
            model=dec["policy"]["embedding_model"],
            scoring_batch_size=dec["policy"]["scoring_batch_size"],
            reference_availability=dec["policy"]["reference_availability"],
            to_read_candidate_ids=dec["input_selection"]["to_read_candidate_ids"],
            read_document_hashes={
                int(rated_id): vectors_by_key[("read", int(rated_id))][
                    "source_content_hash"
                ]
            },
            read_embedding_rows={
                int(rated_id): (
                    vectors_by_key[("read", int(rated_id))][
                        "stored_cache_content_hash"
                    ],
                    3,
                )
            },
        )
        assert partial["_raw_json"] == raw_stored_json
        assert len(evidence_hash_calls) == 3
        assert cache_row_queries == [
            [
                ("read", int(fresh_read_id)),
                ("candidate", int(eligible_id)),
                ("candidate", int(fresh_candidate_id)),
            ]
        ]

    # Verify cached_vectors persist=False preserves actual SQLite cache metadata
    # instead of recording false cache matches for unpersisted vectors.
    with transaction() as con:
        missing_read_id = con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source) "
            "VALUES('Unpersisted Read','N. Cache',5,'2025-02-01','fixture')"
        ).lastrowid
        stale_cand_id = _candidate(con, "Stale Cache Candidate", "S. Cache")
        con.execute(
            "INSERT INTO embeddings(entity_type,entity_id,backend,model,vector,dimensions,content_hash) "
            "VALUES('candidate',?,'local','test-model',?,2,'stale-hash')",
            (stale_cand_id, vector_blob([0.2, 0.8])),
        )
        missing_read = dict(
            con.execute("SELECT * FROM reads WHERE id=?", (missing_read_id,)).fetchone()
        )
        stale_cand = _served_candidate(con, stale_cand_id)

    unpersisted_reads = asyncio.run(
        cached_vectors(
            _GeneratingEmbedder(), "read", [missing_read], force=True, persist=False
        )
    )
    unpersisted_cands = asyncio.run(
        cached_vectors(
            _GeneratingEmbedder(), "candidate", [stale_cand], force=True, persist=False
        )
    )
    assert isinstance(unpersisted_reads, list)
    assert int(missing_read_id) in unpersisted_reads.queried_ids
    assert int(missing_read_id) not in unpersisted_reads.embedding_rows
    assert unpersisted_cands.embedding_rows[int(stale_cand_id)] == ("stale-hash", 2)

    ranked_preview = rank_candidates(
        [missing_read], unpersisted_reads, [stale_cand], unpersisted_cands
    )
    cache_row_queries.clear()
    with connect() as con:
        preview_ev = build_scoring_batch_evidence(
            con,
            captured_at="2026-10-03T00:00:00+00:00",
            read_history=[missing_read],
            rated_reads=[missing_read],
            candidates=[stale_cand],
            ranked=ranked_preview,
            read_vectors=unpersisted_reads,
            candidate_vectors={int(stale_cand_id): unpersisted_cands[0]},
            backend="local",
            model="test-model",
            scoring_batch_size=SCORING_BATCH_SIZE,
            candidate_document_hashes=unpersisted_cands.document_hashes,
            candidate_embedding_rows=unpersisted_cands.embedding_rows,
            queried_candidate_ids=unpersisted_cands.queried_ids,
        )
    assert cache_row_queries == []
    preview_vecs = {
        (item["entity_type"], int(item["entity_id"])): item
        for item in preview_ev["vectors"]
    }
    assert preview_vecs[("read", int(missing_read_id))]["source_hash_status"] == "cache_row_missing"
    assert preview_vecs[("read", int(missing_read_id))]["dimension_status"] == "cache_row_missing"
    assert preview_vecs[("candidate", int(stale_cand_id))]["source_hash_status"] == "cache_mismatch"
    assert preview_vecs[("candidate", int(stale_cand_id))]["dimension_status"] == "cache_mismatch"


def test_score_all_filters_only_current_verified_metadata_work_aliases_and_archives_them(database):
    rated_id, unrated_id, raw_excluded_id, eligible_id = _create_production_shape(database)
    work_ids = {
        "fresh": "/works/OL111W",
        "stale": "/works/OL222W",
        "provider_mismatch": "/works/OL333W",
    }
    read_ids = {}
    with transaction() as con:
        read_ids["fresh"] = con.execute(
            "INSERT INTO reads(title,author,rating,isbn,source) VALUES(?,?,NULL,?,'fixture')",
            ("Northern Lights", "Philip Pullman", "9781407130221"),
        ).lastrowid
        read_ids["stale"] = con.execute(
            "INSERT INTO reads(title,author,rating,isbn,source) VALUES(?,?,NULL,?,'fixture')",
            ("Stale Source Title", "S. Writer", "9780307474278"),
        ).lastrowid
        read_ids["provider_mismatch"] = con.execute(
            "INSERT INTO reads(title,author,rating,isbn,source) VALUES(?,?,NULL,?,'fixture')",
            ("Provider Source Title", "P. Writer", "9780439023528"),
        ).lastrowid
        for key, read_id in read_ids.items():
            read = dict(con.execute("SELECT * FROM reads WHERE id=?", (read_id,)).fetchone())
            _store_vector(con, "read", read_id, read, [0.2, 0.5, 0.3])
            provider = "google_books" if key == "provider_mismatch" else "openlibrary"
            provider_id = "volume:wrong-provider" if key == "provider_mismatch" else work_ids[key]
            identity_hash = (
                "stale-identity-hash"
                if key == "stale"
                else read_metadata_identity_hash(read)
            )
            con.execute(
                "INSERT INTO read_metadata(read_id,verified_work_id,identity_provider,"
                "identity_provider_id,identity_hash) VALUES(?,?,?,?,?)",
                (read_id, work_ids[key], provider, provider_id, identity_hash),
            )

    candidate_ids = {}
    candidate_names = {
        "fresh": ("The Golden Compass", "Philip Pullman"),
        "stale": ("Stale Catalog Alias", "S. Writer"),
        "provider_mismatch": ("Provider Catalog Alias", "P. Writer"),
    }
    with transaction() as con:
        for position, (key, (title, author)) in enumerate(candidate_names.items(), start=1):
            candidate_id = _candidate(con, title, author)
            con.execute(
                "UPDATE candidate_quality SET provider='openlibrary',work_id=? "
                "WHERE candidate_id=?",
                (work_ids[key], candidate_id),
            )
            candidate = dict(
                con.execute(
                    "SELECT c.*,s.name source_name,s.weight source_weight,"
                    "q.work_id quality_work_id,q.provider quality_provider,"
                    "q.isbn13 quality_isbn13,q.isbn10 quality_isbn10,"
                    "CASE WHEN q.quality_score>0 THEN q.quality_score "
                    "WHEN q.quality_status='accepted' THEN 0.85 ELSE 0 END AS catalog_confidence "
                    "FROM candidates c JOIN sources s ON s.id=c.source_id "
                    "JOIN candidate_quality q ON q.candidate_id=c.id WHERE c.id=?",
                    (candidate_id,),
                ).fetchone()
            )
            _store_vector(
                con, "candidate", candidate_id, candidate,
                [0.4 + position * 0.1, 0.3, 0.2],
            )
            candidate_ids[key] = int(candidate_id)

    # The verified alias read is intentionally unrated: it affects the
    # all-read exclusion index but must not enter the ranking vectors.
    assert asyncio.run(score_all(embedder=_CachedEmbedder())) == 3

    with connect() as con:
        assert con.execute(
            "SELECT score_batch_id FROM candidates WHERE id=?", (candidate_ids["fresh"],)
        ).fetchone()[0] is None
        assert con.execute(
            "SELECT score_batch_id FROM candidates WHERE id=?", (raw_excluded_id,)
        ).fetchone()[0] is None
        for key in ("stale", "provider_mismatch"):
            assert con.execute(
                "SELECT score_batch_id FROM candidates WHERE id=?", (candidate_ids[key],)
            ).fetchone()[0]

        batch_id = con.execute(
            "SELECT score_batch_id FROM candidates WHERE id=?", (candidate_ids["stale"],)
        ).fetchone()[0]
        decision = load_scoring_batch(con, batch_id)["decision"]
        assert decision["input_selection"]["rated_read_ids"] == [rated_id]
        assert [item["id"] for item in decision["rated_read_inputs"]] == [rated_id]
        assert next(
            item for item in decision["read_history"] if item["id"] == read_ids["fresh"]
        )["rating"] is None
        identity_by_id = {
            item["id"]: item for item in decision["read_identity_projection"]
        }
        fresh_identity = identity_by_id[read_ids["fresh"]]
        assert fresh_identity["read_metadata_work_id"] == work_ids["fresh"]
        assert fresh_identity["read_metadata_identity_provider"] == "openlibrary"
        assert fresh_identity["quality_work_id"] == work_ids["fresh"]
        assert fresh_identity["quality_provider"] == "openlibrary"
        assert fresh_identity["read_metadata_identity_hash"] == read_metadata_identity_hash(
            dict(con.execute("SELECT * FROM reads WHERE id=?", (read_ids["fresh"],)).fetchone())
        )
        assert book_row_identity_match_keys(
            {
                "title": "The Golden Compass",
                "author": "Philip Pullman",
                "quality_work_id": work_ids["fresh"],
                "quality_provider": "openlibrary",
            }
        ) & book_identity_match_index(decision["read_identity_projection"])
        assert "read_metadata_work_id" not in identity_by_id[read_ids["stale"]]
        assert "read_metadata_work_id" not in identity_by_id[read_ids["provider_mismatch"]]
        assert "read_metadata_work_id" not in next(
            item for item in decision["read_history"] if item["id"] == read_ids["fresh"]
        )
        assert "ingestion.py" in decision["policy"]["source_hashes"]
        assert len(decision["vectors"]) == 4


def test_exact_rated_read_rows_are_separate_from_same_id_history_projection(database):
    rated = {
        "id": 45,
        "title": "Same Read",
        "author": "R. Reader",
        "rating": 5.0,
        "read_at": "2024-04-01",
        "genres": "[]",
        "description": "",
    }
    history_version = {**rated, "rating": 1.0, "read_at": "2023-02-01"}
    candidate = {
        "id": 81,
        "title": "New Story",
        "author": "A. Writer",
        "description": "A new story.",
        "genres": "[]",
        "source_weight": 1.0,
        "catalog_confidence": 0.8,
    }
    read_vector = np.asarray([1.0, 0.0], dtype=np.float32)
    candidate_vector = np.asarray([0.4, 0.9], dtype=np.float32)
    ranked = rank_candidates([rated], [read_vector], [candidate], [candidate_vector])
    with connect() as con:
        evidence = build_scoring_batch_evidence(
            con,
            captured_at="2026-10-02T00:00:00+00:00",
            read_history=[history_version],
            rated_reads=[rated],
            candidates=[candidate],
            ranked=ranked,
            read_vectors=[read_vector],
            candidate_vectors={81: candidate_vector},
            backend="local",
            model="test-model",
            scoring_batch_size=SCORING_BATCH_SIZE,
        )
    assert evidence["capture_status"] == "complete"
    assert evidence["read_history"][0]["rating"] == 1.0
    assert evidence["read_identity_projection"][0]["id"] == 45
    assert evidence["rated_read_inputs"][0]["rating"] == 5.0
    assert evidence["rated_read_inputs"][0]["read_at"] == "2024-04-01"


def test_incomplete_scoring_capture_keeps_score_and_marks_provenance_incomplete(database, monkeypatch):
    _rated_id, _unrated_id, _excluded_id, eligible_id = _create_production_shape(database)
    from afterword_engine import scoring_evidence

    monkeypatch.setattr(scoring_evidence, "MAX_SCORING_READS", 1)
    assert asyncio.run(score_all(embedder=_CachedEmbedder())) == 1
    with connect() as con:
        row = con.execute(
            "SELECT score,score_batch_id FROM candidates WHERE id=?", (eligible_id,)
        ).fetchone()
        assert row["score"] > 0
        assert row["score_batch_id"]
        record = load_scoring_batch(con, row["score_batch_id"])
        assert record["capture_status"] == "incomplete"
        assert record["reason"] == "read_limit_exceeded"
        served = _served_candidate(con, eligible_id)
        evidence = build_decision_evidence(
            con,
            base_pool=[served],
            personalized_pool=[served],
            final_pool=[served],
            interaction_events=[],
            cached_vectors={},
            ranking_metadata={},
            discovery_slate_metadata={},
            request_context={},
        )
        assert evidence["capture_status"] == "complete", evidence
        assert evidence["base_score_provenance"]["derivation_status"] == "incomplete"
        assert evidence["base_score_provenance"]["candidates"][0]["status"] == "batch_incomplete"


def test_read_history_purge_removes_linked_batches_and_vector_artifacts(database):
    rated_id, _unrated_id, _excluded_id, eligible_id = _create_production_shape(database)
    assert asyncio.run(score_all(embedder=_CachedEmbedder())) == 1
    with connect() as con:
        served = _served_candidate(con, eligible_id)
    from afterword_engine.learning import create_recommendation_run, record_event_in_connection

    run_id = create_recommendation_run([served])
    with transaction() as con:
        record_event_in_connection(
            con,
            event_key=f"read:{rated_id:08d}",
            candidate_id=eligible_id,
            event_type="read",
            run_id=run_id,
            value=5.0,
            source="read_import",
            label=1.0,
            label_kind="rating_positive",
            confidence=1.0,
            read_id=rated_id,
        )
    with transaction() as con:
        batch_id = con.execute(
            "SELECT score_batch_id FROM candidates WHERE id=?", (eligible_id,)
        ).fetchone()[0]
        assert con.execute(
            "SELECT COUNT(*) FROM scoring_batch_reads WHERE batch_id=? AND read_id=?",
            (batch_id, rated_id),
        ).fetchone()[0] == 1
        assert con.execute("SELECT COUNT(*) FROM recommendation_evidence_vectors").fetchone()[0] == 2
        removed = purge_recommendation_evidence(con, read_ids=[rated_id])
        assert removed["scoring_batches_removed"] == 1
        assert removed["runs_removed"] == 1
        assert con.execute("SELECT 1 FROM scoring_batches WHERE id=?", (batch_id,)).fetchone() is None
        assert con.execute("SELECT 1 FROM recommendation_runs WHERE id=?", (run_id,)).fetchone() is None
        assert con.execute(
            "SELECT COUNT(*) FROM recommendation_evidence_events WHERE event_key=?",
            (f"read:{rated_id:08d}",),
        ).fetchone()[0] == 0
        assert con.execute(
            "SELECT score_batch_id FROM candidates WHERE id=?", (eligible_id,)
        ).fetchone()[0] is None
        assert con.execute("SELECT COUNT(*) FROM recommendation_evidence_vectors").fetchone()[0] == 0
        assert con.execute(
            "SELECT used_bytes FROM recommendation_evidence_budget WHERE id=1"
        ).fetchone()[0] == 0


def test_run_purge_keeps_vectors_still_used_by_scoring_batch(database):
    _rated_id, _unrated_id, _excluded_id, eligible_id = _create_production_shape(database)
    assert asyncio.run(score_all(embedder=_CachedEmbedder())) == 1
    shared_vector = np.asarray([0.7, 0.4, 0.2], dtype=np.float32)
    with transaction() as con:
        other_id = _candidate(con, "Independent Served Book", "I. Author")
        con.execute(
            "UPDATE candidates SET status='recommended' WHERE id=?",
            (other_id,),
        )
        other = _served_candidate(con, other_id)
        _store_vector(con, "candidate", other_id, other, shared_vector)
        evidence = build_decision_evidence(
            con,
            base_pool=[other],
            personalized_pool=[other],
            final_pool=[other],
            interaction_events=[],
            cached_vectors={other_id: shared_vector},
            ranking_metadata={},
            discovery_slate_metadata={},
            request_context={},
        )
        assert evidence["capture_status"] == "complete", evidence
    from afterword_engine.learning import create_recommendation_run

    run_id = create_recommendation_run([other], decision_evidence=evidence)
    with transaction() as con:
        run_evidence = con.execute(
            "SELECT capture_status,reason FROM recommendation_run_evidence WHERE run_id=?",
            (run_id,),
        ).fetchone()
        assert run_evidence["capture_status"] == "complete", dict(run_evidence)
        shared_hash = con.execute(
            "SELECT artifact_hash FROM recommendation_evidence_vectors "
            "WHERE backend='local' AND model='test-model' AND vector=?",
            (vector_blob(shared_vector),),
        ).fetchone()[0]
        assert con.execute(
            "SELECT 1 FROM recommendation_run_evidence_vectors "
            "WHERE run_id=? AND artifact_hash=?",
            (run_id, shared_hash),
        ).fetchone() is not None
        assert con.execute(
            "SELECT 1 FROM scoring_batch_vectors WHERE artifact_hash=?", (shared_hash,)
        ).fetchone() is not None
        removed = purge_recommendation_evidence(con, run_ids=[run_id])
        assert removed["runs_removed"] == 1
        assert con.execute(
            "SELECT 1 FROM recommendation_evidence_vectors WHERE artifact_hash=?", (shared_hash,)
        ).fetchone() is not None
        assert con.execute(
            "SELECT COUNT(*) FROM scoring_batches WHERE capture_status='complete'"
        ).fetchone()[0] == 1


def test_read_purge_removes_serving_run_that_references_score_batch(database):
    rated_id, _unrated_id, _excluded_id, eligible_id = _create_production_shape(database)
    assert asyncio.run(score_all(embedder=_CachedEmbedder())) == 1
    with connect() as con:
        served = _served_candidate(con, eligible_id)
        vector = np.frombuffer(
            con.execute(
                "SELECT vector FROM embeddings WHERE entity_type='candidate' AND entity_id=? "
                "AND backend='local' AND model='test-model'",
                (eligible_id,),
            ).fetchone()[0],
            dtype="<f4",
        )
        evidence = build_decision_evidence(
            con,
            base_pool=[served],
            personalized_pool=[served],
            final_pool=[served],
            interaction_events=[],
            cached_vectors={eligible_id: vector},
            ranking_metadata={},
            discovery_slate_metadata={},
            request_context={},
        )
    from afterword_engine.learning import create_recommendation_run

    run_id = create_recommendation_run([served], decision_evidence=evidence)
    with transaction() as con:
        batch_id = con.execute(
            "SELECT score_batch_id FROM candidates WHERE id=?", (eligible_id,)
        ).fetchone()[0]
        assert con.execute(
            "SELECT 1 FROM recommendation_run_evidence_scoring_batches "
            "WHERE run_id=? AND score_batch_id=?",
            (run_id, batch_id),
        ).fetchone() is not None
        removed = purge_recommendation_evidence(con, read_ids=[rated_id])
        assert removed["scoring_batches_removed"] == 1
        assert removed["runs_removed"] == 1
        assert con.execute("SELECT 1 FROM scoring_batches WHERE id=?", (batch_id,)).fetchone() is None
        assert con.execute(
            "SELECT 1 FROM recommendation_run_evidence WHERE run_id=?", (run_id,)
        ).fetchone() is None
        assert con.execute(
            "SELECT 1 FROM recommendation_run_evidence_scoring_batches WHERE run_id=?",
            (run_id,),
        ).fetchone() is None
        assert load_decision_evidence(con, run_id) is None


def test_clear_all_evidence_removes_scoring_batches_and_run_history(database):
    rated_id, _unrated_id, _excluded_id, eligible_id = _create_production_shape(database)
    assert asyncio.run(score_all(embedder=_CachedEmbedder())) == 1
    from afterword_engine.learning import create_recommendation_run

    with connect() as con:
        served = _served_candidate(con, eligible_id)
        evidence = build_decision_evidence(
            con,
            base_pool=[served],
            personalized_pool=[served],
            final_pool=[served],
            interaction_events=[],
            cached_vectors={},
            ranking_metadata={},
            discovery_slate_metadata={},
            request_context={},
        )
    create_recommendation_run([served], decision_evidence=evidence)
    with transaction() as con:
        result = purge_recommendation_evidence(con, clear_all_evidence=True)
        assert result["runs_removed"] == 1
        assert result["scoring_batches_removed"] == 1
        assert con.execute("SELECT COUNT(*) FROM recommendation_runs").fetchone()[0] == 0
        assert con.execute("SELECT COUNT(*) FROM scoring_batches").fetchone()[0] == 0
        assert con.execute("SELECT score_batch_id FROM candidates WHERE id=?", (eligible_id,)).fetchone()[0] is None
        assert con.execute("SELECT COUNT(*) FROM recommendation_evidence_vectors").fetchone()[0] == 0
        assert con.execute("SELECT used_bytes FROM recommendation_evidence_budget WHERE id=1").fetchone()[0] == 0


def test_scoring_batch_archives_goodreads_shelves_and_replays_zero_drift(database):
    rated_id, _unrated_id, _excluded_id, eligible_id = _create_production_shape(database)
    with transaction() as con:
        boosted_id = _candidate(con, "Shelf Boosted Target", "S. Shelf")
        reading_id = _candidate(con, "Currently Reading Hidden", "C. Reader")
        con.execute(
            "UPDATE candidate_quality SET isbn13='9780593135204' WHERE candidate_id=?",
            (boosted_id,),
        )
        boosted = _served_candidate(con, boosted_id)
        reading = _served_candidate(con, reading_id)
        _store_vector(con, "candidate", boosted_id, boosted, [0.75, 0.35, 0.15])
        _store_vector(con, "candidate", reading_id, reading, [0.65, 0.45, 0.25])
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf,title,author,isbn,added_at) "
            "VALUES('to-read','Different Edition Title','S. Shelf','9780593135204','2026-09-01')"
        )
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf,title,author,added_at) "
            "VALUES('currently-reading','Currently Reading Hidden','C. Reader','2026-09-02')"
        )
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf,title,author,isbn,added_at) "
            "VALUES('to-read','Never Scored Secret Title','Private Author','9780000000099','2026-09-03')"
        )
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf,title,author,added_at) "
            "VALUES('currently-reading','Private Nightstand Book','Unscored Writer','2026-09-04')"
        )

    assert asyncio.run(score_all(embedder=_CachedEmbedder())) == 3

    with connect() as con:
        hidden_row = con.execute(
            "SELECT status,score_batch_id FROM candidates WHERE id=?", (reading_id,)
        ).fetchone()
        assert hidden_row["status"] == "hidden"
        assert hidden_row["score_batch_id"] is None

        boosted_row = con.execute(
            "SELECT status,score,explanation,score_batch_id FROM candidates WHERE id=?",
            (boosted_id,),
        ).fetchone()
        ordinary_row = con.execute(
            "SELECT status,score,explanation,score_batch_id FROM candidates WHERE id=?",
            (eligible_id,),
        ).fetchone()
        assert boosted_row["status"] == "recommended"
        assert boosted_row["score_batch_id"] == ordinary_row["score_batch_id"]
        batch_id = boosted_row["score_batch_id"]

        archived = load_scoring_batch(con, batch_id)
        assert archived["schema_version"] == SCORING_BATCH_SCHEMA_VERSION == 2
        assert archived["capture_status"] == "complete"
        decision = archived["decision"]
        assert "goodreads_shelf_items" not in decision
        assert "goodreads_shelf_count" not in decision["input_selection"]
        assert decision["input_selection"]["to_read_candidate_ids"] == [boosted_id]
        raw_batch_blob = con.execute(
            "SELECT payload FROM scoring_batches WHERE id=?", (batch_id,)
        ).fetchone()["payload"]
        raw_batch_json = zlib.decompress(raw_batch_blob).decode("utf-8")
        for forbidden_shelf_text in (
            "Never Scored Secret Title",
            "Private Author",
            "9780000000099",
            "Private Nightstand Book",
            "Unscored Writer",
            "Currently Reading Hidden",
            "Different Edition Title",
        ):
            assert forbidden_shelf_text not in raw_batch_json
        assert {
            "impression_fatigue.py",
            "llm_reranker.py",
            "llm_taste.py",
            "pairwise_cache.py",
            "reader_model.py",
            "reader_interests.py",
            "open_catalog.py",
            "read_profile.py",
            "read_dates.py",
            "run_metadata.py",
            "evidence_archive.py",
        }.issubset(decision["policy"]["source_hashes"])
        assert len(decision["policy"]["source_hashes"]) == 36

        outputs_by_id = {
            int(item["candidate_id"]): item for item in decision["candidate_outputs"]
        }
        assert reading_id not in outputs_by_id
        boosted_out = outputs_by_id[boosted_id]
        ordinary_out = outputs_by_id[eligible_id]
        assert boosted_out["on_goodreads_to_read"] is True
        assert ordinary_out["on_goodreads_to_read"] is False
        assert boosted_out["score"] == boosted_row["score"]
        assert boosted_out["score"] == round(min(100.0, boosted_out["base_score"] + 10.0), 1)
        assert boosted_out["shelf_boost"] == round(
            boosted_out["score"] - boosted_out["base_score"], 1
        )
        assert boosted_out["shelf_boost"] > 0
        assert boosted_out["explanation"][0] == "On your Goodreads to-read shelf"
        assert boosted_out["explanation"] == json.loads(boosted_row["explanation"])
        assert ordinary_out["base_score"] == ordinary_out["score"] == ordinary_row["score"]
        assert ordinary_out["shelf_boost"] == 0.0

        replayed = replay_scoring_batch(archived)
        assert replayed["schema_version"] == 2
        assert replayed["verification"]["matches_archived"] is True
        assert replayed["verification"]["max_score_drift"] == 0.0
        assert replayed["verification"]["max_base_score_drift"] == 0.0
        assert verify_scoring_batch_replay(archived)["matches_archived"] is True

        # Serving provenance confirms the shelf-boosted materialized score matches its batch link.
        served_boosted = _served_candidate(con, boosted_id)
        vector_map = {
            (item["entity_type"], int(item["entity_id"])): np.frombuffer(
                item["vector_bytes"], dtype="<f4"
            )
            for item in decision["vectors"]
        }
        provenance = build_decision_evidence(
            con,
            base_pool=[served_boosted],
            personalized_pool=[served_boosted],
            final_pool=[served_boosted],
            interaction_events=[],
            cached_vectors={boosted_id: vector_map[("candidate", boosted_id)]},
            ranking_metadata={},
            discovery_slate_metadata={},
            request_context={"ranking_at": datetime.now(UTC).isoformat()},
        )["base_score_provenance"]
        assert provenance["derivation_status"] == "complete"
        assert provenance["candidates"][0]["status"] == "replayable"

    with transaction() as con:
        removed = purge_recommendation_evidence(con, candidate_ids=[boosted_id])
        assert removed["scoring_batches_removed"] == 1
        assert (
            con.execute(
                "SELECT used_bytes FROM recommendation_evidence_budget WHERE id=1"
            ).fetchone()[0]
            == 0
        )


def test_legacy_v1_scoring_batch_loads_and_replays_and_rejects_raw_shelf_payloads(
    database,
):
    from afterword_engine import scoring_evidence as scoring_evidence_module

    rated_id, _unrated_id, _excluded_id, eligible_id = _create_production_shape(database)
    with transaction() as con:
        boosted_id = _candidate(con, "Legacy V1 Boosted Book", "V. Shelf")
    with connect() as con:
        all_reads = [dict(r) for r in con.execute("SELECT * FROM reads ORDER BY id").fetchall()]
        rated_reads = [r for r in all_reads if r["id"] == rated_id]
        unboosted_cand = _served_candidate(con, eligible_id)
        boosted_cand = _served_candidate(con, boosted_id)
        read_vec = np.asarray([0.8, 0.2, 0.1], dtype=np.float32)
        cand_vec = np.asarray([0.7, 0.4, 0.2], dtype=np.float32)
        boosted_vec = np.asarray([0.65, 0.45, 0.25], dtype=np.float32)
        ranked = rank_candidates(
            rated_reads,
            [read_vec],
            [unboosted_cand, boosted_cand],
            [cand_vec, boosted_vec],
        )
        for item in ranked:
            base_score = float(item["score"])
            on_to_read = int(item["id"]) == boosted_id
            if on_to_read:
                item["score"] = round(min(100.0, base_score + 10.0), 1)
                item["explanation"] = [
                    "On your Goodreads to-read shelf",
                    *list(item.get("explanation") or []),
                ]
            item["base_score"] = base_score
            item["shelf_boost"] = round(float(item["score"]) - base_score, 1)
            item["on_goodreads_to_read"] = on_to_read
        v2_ev = build_scoring_batch_evidence(
            con,
            captured_at="2026-10-02T00:00:00+00:00",
            read_history=all_reads,
            rated_reads=rated_reads,
            candidates=[unboosted_cand, boosted_cand],
            ranked=ranked,
            read_vectors=[read_vec],
            candidate_vectors={eligible_id: cand_vec, boosted_id: boosted_vec},
            backend="local",
            model="test-model",
            scoring_batch_size=SCORING_BATCH_SIZE,
            to_read_candidate_ids=[boosted_id],
        )

    # Strip v2 fields to construct an authentic main-produced schema_version=1 batch
    # containing both an unboosted candidate and a +10.0 shelf-boosted candidate.
    v1_ev = dict(v2_ev)
    v1_ev["schema_version"] = 1
    v1_ev["input_selection"] = {
        k: v
        for k, v in v2_ev["input_selection"].items()
        if k != "to_read_candidate_ids"
    }
    v1_ev["candidate_outputs"] = [
        {
            k: v
            for k, v in item.items()
            if k not in {"base_score", "shelf_boost", "on_goodreads_to_read"}
        }
        for item in v2_ev["candidate_outputs"]
    ]
    v1_raw_payload = {k: v for k, v in v1_ev.items() if not k.startswith("_")}
    v1_ev["_raw_json"] = scoring_evidence_module._canonical_json(v1_raw_payload)

    raw_shelf_ev = dict(v2_ev)
    raw_shelf_ev["goodreads_shelf_items"] = [
        {"shelf": "to-read", "title": "Leaked Shelf Title", "author": "Author"}
    ]
    raw_shelf_payload = {k: v for k, v in raw_shelf_ev.items() if not k.startswith("_")}
    raw_shelf_ev["_raw_json"] = scoring_evidence_module._canonical_json(raw_shelf_payload)

    bad_manifest_ev = dict(v2_ev)
    bad_manifest_ev["input_selection"] = {
        **v2_ev["input_selection"],
        "to_read_candidate_ids": ["not-an-int"],
    }
    bad_manifest_payload = {
        k: v for k, v in bad_manifest_ev.items() if not k.startswith("_")
    }
    bad_manifest_ev["_raw_json"] = scoring_evidence_module._canonical_json(
        bad_manifest_payload
    )

    with transaction() as con:
        assert (
            scoring_evidence_module.persist_scoring_batch(
                con, batch_id="legacy-v1-batch", evidence=v1_ev
            )
            == "complete"
        )
        assert (
            scoring_evidence_module.persist_scoring_batch(
                con, batch_id="raw-shelf-batch", evidence=raw_shelf_ev
            )
            == "complete"
        )
        assert (
            scoring_evidence_module.persist_scoring_batch(
                con, batch_id="bad-manifest-batch", evidence=bad_manifest_ev
            )
            == "complete"
        )

    with connect() as con:
        loaded_v1 = load_scoring_batch(con, "legacy-v1-batch")
        with pytest.raises(ValueError, match="must not persist raw Goodreads shelf items"):
            load_scoring_batch(con, "raw-shelf-batch")
        with pytest.raises(ValueError, match="shelf match manifest is invalid"):
            load_scoring_batch(con, "bad-manifest-batch")
        invalid_build = build_scoring_batch_evidence(
            con,
            captured_at="2026-10-02T00:00:00+00:00",
            read_history=all_reads,
            rated_reads=rated_reads,
            candidates=[unboosted_cand, boosted_cand],
            ranked=ranked,
            read_vectors=[read_vec],
            candidate_vectors={eligible_id: cand_vec, boosted_id: boosted_vec},
            backend="local",
            model="test-model",
            scoring_batch_size=SCORING_BATCH_SIZE,
            to_read_candidate_ids=["not-an-int"],
        )
    assert loaded_v1["schema_version"] == 1
    assert loaded_v1["capture_status"] == "complete"
    assert "goodreads_shelf_items" not in loaded_v1["decision"]
    replayed_v1 = replay_scoring_batch(loaded_v1)
    assert replayed_v1["schema_version"] == 1
    assert replayed_v1["verification"]["matches_archived"] is True
    assert replayed_v1["verification"]["max_score_drift"] == 0.0
    v1_replayed_by_id = {
        int(item["candidate_id"]): item for item in replayed_v1["candidate_outputs"]
    }
    assert v1_replayed_by_id[boosted_id]["on_goodreads_to_read"] is True
    assert v1_replayed_by_id[boosted_id]["shelf_boost"] > 0.0
    assert v1_replayed_by_id[eligible_id]["on_goodreads_to_read"] is False
    assert v1_replayed_by_id[eligible_id]["shelf_boost"] == 0.0

    # Tampering with the archived v1 boosted score is caught as drift.
    drifted_v1 = {
        **loaded_v1,
        "decision": {
            **loaded_v1["decision"],
            "candidate_outputs": [
                (
                    {**item, "score": round(float(item["score"]) - 5.0, 1)}
                    if int(item["candidate_id"]) == boosted_id
                    else dict(item)
                )
                for item in loaded_v1["decision"]["candidate_outputs"]
            ],
        },
    }
    drifted_replay = replay_scoring_batch(drifted_v1)
    assert drifted_replay["verification"]["matches_archived"] is False
    assert drifted_replay["verification"]["max_score_drift"] == 5.0

    assert invalid_build["capture_status"] == "incomplete"
    assert invalid_build["reason"] == "invalid_shelf_match_manifest"


def test_scoring_batch_raw_json_reused_when_clean_and_reverified_on_mutation(
    database, monkeypatch
):
    from afterword_engine import scoring_evidence as scoring_evidence_module

    rated_id, _unrated_id, _excluded_id, eligible_id = _create_production_shape(database)
    canonical_calls: list[int] = []
    real_canonical_json = scoring_evidence_module._canonical_json

    def _counting_canonical_json(value) -> bytes:
        encoded = real_canonical_json(value)
        canonical_calls.append(len(encoded))
        return encoded

    monkeypatch.setattr(
        scoring_evidence_module, "_canonical_json", _counting_canonical_json
    )

    with connect() as con:
        all_reads = [
            dict(r) for r in con.execute("SELECT * FROM reads ORDER BY id").fetchall()
        ]
        rated_reads = [r for r in all_reads if r["id"] == rated_id]
        cand = _served_candidate(con, eligible_id)
        read_vec = np.asarray([0.8, 0.2, 0.1], dtype=np.float32)
        cand_vec = np.asarray([0.7, 0.4, 0.2], dtype=np.float32)
        ranked = rank_candidates(rated_reads, [read_vec], [cand], [cand_vec])

        def _make_evidence():
            return build_scoring_batch_evidence(
                con,
                captured_at="2026-10-02T00:00:00+00:00",
                read_history=all_reads,
                rated_reads=rated_reads,
                candidates=[cand],
                ranked=ranked,
                read_vectors=[read_vec],
                candidate_vectors={eligible_id: cand_vec},
                backend="local",
                model="test-model",
                scoring_batch_size=SCORING_BATCH_SIZE,
            )

        ev_clean = _make_evidence()
        ev_top = _make_evidence()
        ev_nested = _make_evidence()
        ev_orig = _make_evidence()
        ev_tampered_vec = _make_evidence()

    with transaction() as con:
        # 1) Unmodified evidence reuses _raw_json without re-encoding on persist.
        canonical_calls.clear()
        assert (
            scoring_evidence_module.persist_scoring_batch(
                con, batch_id="batch-raw-clean", evidence=ev_clean
            )
            == "complete"
        )
        assert canonical_calls == []

        # 2) Top-level field mutation triggers re-encoding without manual _raw_json update.
        canonical_calls.clear()
        ev_top["captured_at"] = "2026-01-01T00:00:00+00:00"
        assert (
            scoring_evidence_module.persist_scoring_batch(
                con, batch_id="batch-raw-top", evidence=ev_top
            )
            == "complete"
        )
        assert len(canonical_calls) == 1

        # 3) Nested _TrackedDict / _TrackedList mutation triggers re-encoding.
        canonical_calls.clear()
        ev_nested["policy"]["scoring_batch_size"] = 128
        ev_nested["input_selection"]["to_read_candidate_ids"].append(eligible_id)
        ev_nested["candidate_outputs"][0]["on_goodreads_to_read"] = True
        assert (
            scoring_evidence_module.persist_scoring_batch(
                con, batch_id="batch-raw-nested", evidence=ev_nested
            )
            == "complete"
        )
        assert len(canonical_calls) == 1

        # 4) Shallow-copied dict without _RawJsonState root identity re-encodes and re-verifies.
        canonical_calls.clear()
        ev_copy = dict(ev_orig)
        ev_copy["captured_at"] = "2026-02-02T00:00:00+00:00"
        assert (
            scoring_evidence_module.persist_scoring_batch(
                con, batch_id="batch-raw-copy", evidence=ev_copy
            )
            == "complete"
        )
        assert len(canonical_calls) == 1

        # 5) Tampering with vector_bytes marks _RawJsonState dirty and triggers sha256 rejection.
        ev_tampered_vec["_vector_artifacts"][0]["vector_bytes"] = np.asarray(
            [0.1, 0.2, 0.3], dtype="<f4"
        ).tobytes()
        assert (
            scoring_evidence_module.persist_scoring_batch(
                con, batch_id="batch-tampered-vec", evidence=ev_tampered_vec
            )
            == "incomplete"
        )

    with connect() as con:
        loaded_clean = load_scoring_batch(con, "batch-raw-clean")
        loaded_top = load_scoring_batch(con, "batch-raw-top")
        loaded_nested = load_scoring_batch(con, "batch-raw-nested")
        loaded_copy = load_scoring_batch(con, "batch-raw-copy")
        loaded_tampered = load_scoring_batch(con, "batch-tampered-vec")

    assert verify_scoring_batch_replay(loaded_clean)["matches_archived"] is True
    assert loaded_top["captured_at"] == "2026-01-01T00:00:00+00:00"
    assert loaded_top["decision"]["captured_at"] == "2026-01-01T00:00:00+00:00"
    assert verify_scoring_batch_replay(loaded_top)["matches_archived"] is True
    assert loaded_nested["decision"]["policy"]["scoring_batch_size"] == 128
    assert loaded_nested["decision"]["input_selection"]["to_read_candidate_ids"] == [
        eligible_id
    ]
    assert loaded_copy["decision"]["captured_at"] == "2026-02-02T00:00:00+00:00"
    assert verify_scoring_batch_replay(loaded_copy)["matches_archived"] is True
    assert loaded_tampered["capture_status"] == "incomplete"
    assert loaded_tampered["reason"] == "invalid_vector_checksum"


def test_persist_scoring_batch_deduplicates_and_chunks_400_key_vector_queries(database):
    from afterword_engine import scoring_evidence as scoring_evidence_module

    rated_id, _unrated_id, _excluded_id, _eligible_id = _create_production_shape(database)
    with connect() as con:
        all_reads = [
            dict(r) for r in con.execute("SELECT * FROM reads ORDER BY id").fetchall()
        ]
        rated_reads = [r for r in all_reads if r["id"] == rated_id]

    read_vec = np.asarray([0.8, 0.2, 0.1, 0.0], dtype=np.float32)

    def _build_large_batch(con, *, unique_cand_count: int, dup_cand_count: int):
        total_cands = unique_cand_count + dup_cand_count
        candidates = []
        cand_vectors = {}
        shared_dup_vec = np.asarray([0.5, 0.5, 0.5, 0.5], dtype=np.float32)
        for idx in range(1, total_cands + 1):
            cid = 10_000 + idx
            candidates.append(
                {
                    "id": cid,
                    "title": f"Batch Book {idx:04d}",
                    "author": f"Author {idx:04d}",
                    "description": f"Description {idx:04d}",
                    "genres": '["Science fiction"]',
                    "status": "recommended",
                    "source_weight": 1.0,
                    "catalog_confidence": 0.85,
                }
            )
            if idx <= unique_cand_count:
                cand_vectors[cid] = np.asarray(
                    [float(idx) / 1000.0, 0.3, 0.2, 0.1], dtype=np.float32
                )
            else:
                # Duplicate vector bytes share the first unique candidate's or shared hash.
                cand_vectors[cid] = shared_dup_vec
        ranked = rank_candidates(
            rated_reads,
            [read_vec],
            candidates,
            [cand_vectors[int(item["id"])] for item in candidates],
        )
        return build_scoring_batch_evidence(
            con,
            captured_at="2026-10-04T00:00:00+00:00",
            read_history=all_reads,
            rated_reads=rated_reads,
            candidates=candidates,
            ranked=ranked,
            read_vectors=[read_vec],
            candidate_vectors=cand_vectors,
            backend="local",
            model="test-model",
            scoring_batch_size=SCORING_BATCH_SIZE,
        )

    # Batch 1: 1 read + 398 unique candidates + 26 duplicates sharing 1 vector = 400 unique hashes across 425 vectors.
    # Deduplicating unique_vector_bytes BEFORE chunking executes exactly 1 IN query (<= 400 unique keys).
    with connect() as con:
        ev_400_unique = _build_large_batch(
            con, unique_cand_count=398, dup_cand_count=26
        )
        # Batch 2: 1 read + 428 unique candidates + 20 duplicates sharing 1 vector = 430 unique hashes across 449 vectors.
        # Executes 2 chunked IN queries (400 + 30) and counts only the 30 newly unseen vectors against budget.
        ev_430_unique = _build_large_batch(
            con, unique_cand_count=428, dup_cand_count=20
        )

    traced_batch_1: list[str] = []
    traced_batch_2: list[str] = []
    with transaction() as con:
        con.set_trace_callback(traced_batch_1.append)
        try:
            assert (
                scoring_evidence_module.persist_scoring_batch(
                    con, batch_id="batch-400-unique", evidence=ev_400_unique
                )
                == "complete"
            )
        finally:
            con.set_trace_callback(None)

        con.set_trace_callback(traced_batch_2.append)
        try:
            assert (
                scoring_evidence_module.persist_scoring_batch(
                    con, batch_id="batch-430-unique", evidence=ev_430_unique
                )
                == "complete"
            )
        finally:
            con.set_trace_callback(None)

    for traced, expected_in_chunks, expected_new_vectors in (
        (traced_batch_1, 1, 400),
        (traced_batch_2, 2, 30),
    ):
        assert not [
            sql
            for sql in traced
            if "SELECT 1 FROM recommendation_evidence_vectors WHERE artifact_hash=" in sql
        ]
        in_queries = [
            sql
            for sql in traced
            if "SELECT artifact_hash FROM recommendation_evidence_vectors WHERE artifact_hash IN ("
            in sql
        ]
        assert len(in_queries) == expected_in_chunks
        # Persist checks existing hashes in 400-hash chunks and inserts only missing unique vectors.
        vector_inserts = [
            sql
            for sql in traced
            if sql.startswith("INSERT OR IGNORE INTO recommendation_evidence_vectors(")
        ]
        chunked_collision_selects = [
            sql
            for sql in traced
            if sql.startswith(
                "SELECT artifact_hash, vector FROM recommendation_evidence_vectors WHERE artifact_hash IN ("
            )
        ]
        per_vector_collision_selects = [
            sql
            for sql in traced
            if sql.startswith(
                "SELECT vector FROM recommendation_evidence_vectors WHERE artifact_hash="
            )
        ]
        assert len(set(vector_inserts)) == expected_new_vectors
        assert all("),(" not in sql for sql in vector_inserts)
        assert len(chunked_collision_selects) == expected_in_chunks
        assert per_vector_collision_selects == []

    with connect() as con:
        assert (
            con.execute(
                "SELECT COUNT(*) FROM recommendation_evidence_vectors"
            ).fetchone()[0]
            == 430
        )
        expected_budget = (
            sum(
                192
                + len(row["reason"].encode("utf-8"))
                + len(row["captured_at"].encode("utf-8"))
                + int(row["payload_len"])
                for row in con.execute(
                    "SELECT reason, captured_at, COALESCE(length(payload), 0) AS payload_len "
                    "FROM scoring_batches"
                ).fetchall()
            )
            + con.execute(
                "SELECT COALESCE(SUM(length(vector)), 0) FROM recommendation_evidence_vectors"
            ).fetchone()[0]
            + 96
            * con.execute("SELECT COUNT(*) FROM scoring_batch_vectors").fetchone()[0]
            + con.execute(
                "SELECT COALESCE(SUM(96 + length(identity_hash) + length(input_content_hash)), 0) "
                "FROM scoring_batch_candidates"
            ).fetchone()[0]
            + 64 * con.execute("SELECT COUNT(*) FROM scoring_batch_reads").fetchone()[0]
        )
        assert (
            con.execute(
                "SELECT used_bytes FROM recommendation_evidence_budget WHERE id=1"
            ).fetchone()[0]
            == expected_budget
        )
        loaded_1 = load_scoring_batch(con, "batch-400-unique")
        loaded_2 = load_scoring_batch(con, "batch-430-unique")
        assert verify_scoring_batch_replay(loaded_1)["matches_archived"] is True
        assert verify_scoring_batch_replay(loaded_1)["max_score_drift"] == 0.0
        assert verify_scoring_batch_replay(loaded_2)["matches_archived"] is True
        assert verify_scoring_batch_replay(loaded_2)["max_score_drift"] == 0.0


def test_goodreads_shelf_delete_and_reset_purge_evidence_while_preserving_feedback_and_promoted_reads(
    database, monkeypatch
):
    from afterword_engine import ingestion
    from afterword_engine.ingestion import import_goodreads_rss, import_goodreads_shelves
    from afterword_engine.main import tracked_recommendations

    _rated_id, _unrated_id, _excluded_id, eligible_id = _create_production_shape(database)

    # 1. Score `eligible_id` before any Goodreads shelves exist so we have a clean non-shelf batch & run.
    assert asyncio.run(score_all(embedder=_CachedEmbedder())) == 1
    with connect() as con:
        clean_served, clean_run_id = tracked_recommendations(
            status="recommended", limit=10, offset=0, connection=con
        )
        clean_batch_id = con.execute(
            "SELECT score_batch_id FROM candidates WHERE id=?", (eligible_id,)
        ).fetchone()[0]
    assert [item["id"] for item in clean_served] == [eligible_id]
    assert clean_run_id is not None
    assert clean_batch_id is not None

    # 2. Score and serve `Promoted Soon` in its own shelf-boosted batch & run, then promote it to `reads`.
    with transaction() as con:
        promoted_id = _candidate(con, "Promoted Soon", "P. Writer")
        _store_vector(
            con,
            "candidate",
            promoted_id,
            _served_candidate(con, promoted_id),
            [0.72, 0.32, 0.18],
        )
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf,title,author,added_at) "
            "VALUES('to-read','Promoted Soon','P. Writer','2026-09-02')"
        )
    assert asyncio.run(score_all(embedder=_CachedEmbedder())) == 2
    with connect() as con:
        promoted_served, promoted_run_id = tracked_recommendations(
            status="recommended", limit=10, offset=0, connection=con
        )
        promoted_batch_id = con.execute(
            "SELECT score_batch_id FROM candidates WHERE id=?", (promoted_id,)
        ).fetchone()[0]
    with transaction() as con:
        con.execute(
            "UPDATE recommendation_impressions SET presented_at=?, visible_at=? "
            "WHERE run_id=? AND candidate_id=?",
            (
                "2026-11-30T12:00:00+00:00",
                "2026-11-30T12:00:00+00:00",
                promoted_run_id,
                promoted_id,
            ),
        )
    assert {item["id"] for item in promoted_served} >= {promoted_id}

    promoted_rss = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Promoted Soon</title>
        <author_name>P. Writer</author_name>
        <user_rating>5</user_rating>
        <user_read_at>2026/12/01</user_read_at>
      </item>
    </channel></rss>"""

    async def fake_read_rss(url: str, **kwargs):
        return promoted_rss, "application/rss+xml"

    monkeypatch.setattr(ingestion, "fetch_bytes", fake_read_rss)
    assert (
        asyncio.run(
            import_goodreads_rss(
                "https://www.goodreads.com/review/list_rss/12345?key=test&shelf=read"
            )
        )
        == 1
    )
    with transaction() as con:
        promoted_read = con.execute(
            "SELECT * FROM reads WHERE title='Promoted Soon'"
        ).fetchone()
        _store_vector(
            con, "read", promoted_read["id"], dict(promoted_read), [0.72, 0.32, 0.18]
        )

    # 3. Add a separate ISBN-matched shelf item ("Different Edition Title") + unscored item, score & serve.
    with transaction() as con:
        boosted_id = _candidate(con, "Shelf Boosted Target", "S. Shelf")
        con.execute(
            "UPDATE candidate_quality SET isbn13='9780593135204' WHERE candidate_id=?",
            (boosted_id,),
        )
        _store_vector(
            con,
            "candidate",
            boosted_id,
            _served_candidate(con, boosted_id),
            [0.75, 0.35, 0.15],
        )
        con.executemany(
            "INSERT INTO goodreads_shelf_items(shelf,source,title,author,isbn,added_at) "
            "VALUES(?,'goodreads_rss',?,?,?,?)",
            [
                (
                    "to-read",
                    "Different Edition Title",
                    "S. Shelf",
                    "9780593135204",
                    "2026-09-01",
                ),
                (
                    "to-read",
                    "Unscored Shelf Entry",
                    "U. Author",
                    "9780000000111",
                    "2026-09-03",
                ),
            ],
        )

    assert asyncio.run(score_all(embedder=_CachedEmbedder())) == 2
    with connect() as con:
        shelf_served, shelf_run_id = tracked_recommendations(
            status="recommended", limit=10, offset=0, connection=con
        )
        shelf_batch_id = con.execute(
            "SELECT score_batch_id FROM candidates WHERE id=?", (boosted_id,)
        ).fetchone()[0]
    with transaction() as con:
        con.execute(
            "INSERT INTO feedback(candidate_id,action) VALUES(?,?)",
            (boosted_id, "save"),
        )
    assert len({clean_batch_id, promoted_batch_id, shelf_batch_id}) == 3
    assert {item["id"] for item in shelf_served} >= {boosted_id}

    # 4. Reset both Goodreads shelves to empty feeds (user deleted remaining shelf items).
    empty_rss = b"""<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel></channel></rss>"""

    async def fake_empty_shelves(url: str, **kwargs):
        return empty_rss, "application/xml"

    decompress_calls: list[int] = []
    real_decompress = zlib.decompress

    def _spy_decompress(data: bytes, *args, **kwargs) -> bytes:
        decompress_calls.append(len(data))
        return real_decompress(data, *args, **kwargs)

    monkeypatch.setattr(zlib, "decompress", _spy_decompress)
    monkeypatch.setattr(ingestion, "fetch_bytes", fake_empty_shelves)
    counts = asyncio.run(
        import_goodreads_shelves(
            "https://www.goodreads.com/review/list_rss/12345?key=test&shelf=read"
        )
    )
    assert counts == {"to-read": 0, "currently-reading": 0}
    assert decompress_calls == []

    with connect() as con:
        assert (
            con.execute("SELECT COUNT(*) FROM goodreads_shelf_items").fetchone()[0] == 0
        )
        # Deleted shelf item's batch, replay snapshot, and shelf-boosted exposure were purged
        # on shelf reset while preserving the served run row and impressions.
        assert (
            con.execute(
                "SELECT 1 FROM scoring_batches WHERE id=?", (shelf_batch_id,)
            ).fetchone()
            is None
        )
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_runs WHERE id=?", (shelf_run_id,)
            ).fetchone()
            is not None
        )
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_run_evidence WHERE run_id=?", (shelf_run_id,)
            ).fetchone()
            is None
        )
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_evidence_exposures "
                "WHERE run_id=? AND candidate_id=?",
                (shelf_run_id, boosted_id),
            ).fetchone()
            is None
        )
        assert (
            con.execute(
                "SELECT score_batch_id FROM candidates WHERE id=?", (boosted_id,)
            ).fetchone()[0]
            is None
        )
        # Promoted read's pre-promotion batch, attributed run, and outcome intentionally remain intact.
        assert (
            con.execute(
                "SELECT 1 FROM scoring_batches WHERE id=?", (promoted_batch_id,)
            ).fetchone()
            is not None
        )
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_runs WHERE id=?", (promoted_run_id,)
            ).fetchone()
            is not None
        )
        assert (
            con.execute(
                "SELECT run_id FROM recommendation_evidence_outcomes WHERE candidate_id=?",
                (promoted_id,),
            ).fetchone()["run_id"]
            == promoted_run_id
        )
        # Unrelated non-shelf batch & run remain intact, and user `save` feedback is preserved.
        assert (
            con.execute(
                "SELECT 1 FROM scoring_batches WHERE id=?", (clean_batch_id,)
            ).fetchone()
            is not None
        )
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_runs WHERE id=?", (clean_run_id,)
            ).fetchone()
            is not None
        )
        assert (
            con.execute(
                "SELECT COUNT(*) FROM feedback WHERE candidate_id=? AND action='save'",
                (boosted_id,),
            ).fetchone()[0]
            == 1
        )

    # 5. Erasing the promoted `read` row via `read_ids` also purges its pre-promotion shelf batch & run.
    with transaction() as con:
        decompress_calls.clear()
        read_purged = purge_recommendation_evidence(con, read_ids=[int(promoted_read["id"])])
        assert decompress_calls == []
        assert read_purged["scoring_batches_removed"] >= 1
        assert read_purged["runs_removed"] >= 1
        assert (
            con.execute(
                "SELECT 1 FROM scoring_batches WHERE id=?", (promoted_batch_id,)
            ).fetchone()
            is None
        )
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_runs WHERE id=?", (promoted_run_id,)
            ).fetchone()
            is None
        )
        clean_only_budget = con.execute(
            "SELECT used_bytes FROM recommendation_evidence_budget WHERE id=1"
        ).fetchone()[0]
        assert clean_only_budget > 0
        # `shelf_run_id` preserved its non-boosted `eligible_id` exposure snapshot.
        preserved_shelf_run_exposure_bytes = con.execute(
            "SELECT COALESCE(SUM(160 + length(CAST(candidate_snapshot_json AS BLOB))), 0) "
            "FROM recommendation_evidence_exposures WHERE run_id=?",
            (shelf_run_id,),
        ).fetchone()[0]
        assert preserved_shelf_run_exposure_bytes > 0

    # 6. Verify `shelf_items` also purges shelf-boosted evidence even after the candidate row was deleted,
    #    while preserving the served run and its non-boosted `eligible_id` exposure.
    with transaction() as con:
        con.execute("UPDATE candidates SET status='new', score=0.0 WHERE id=?", (boosted_id,))
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf,source,title,author,isbn) "
            "VALUES('to-read','goodreads_rss','Different Edition Title','S. Shelf','9780593135204')"
        )
    assert asyncio.run(score_all(embedder=_CachedEmbedder())) == 2
    with connect() as con:
        _, second_shelf_run = tracked_recommendations(
            status="recommended", limit=10, offset=0, connection=con
        )
    assert second_shelf_run is not None

    with transaction() as con:
        con.execute("DELETE FROM feedback WHERE candidate_id=?", (boosted_id,))
        con.execute("DELETE FROM candidates WHERE id=?", (boosted_id,))
    decompress_calls.clear()
    counts_after_cand_delete = asyncio.run(
        import_goodreads_shelves(
            "https://www.goodreads.com/review/list_rss/12345?key=test&shelf=read"
        )
    )
    assert counts_after_cand_delete == {"to-read": 0, "currently-reading": 0}
    assert decompress_calls == []
    with connect() as con:
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_runs WHERE id=?", (second_shelf_run,)
            ).fetchone()
            is not None
        )
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_run_evidence WHERE run_id=?",
                (second_shelf_run,),
            ).fetchone()
            is None
        )
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_evidence_exposures "
                "WHERE run_id=? AND candidate_id=?",
                (second_shelf_run, boosted_id),
            ).fetchone()
            is None
        )
        second_kept_exposure_bytes = con.execute(
            "SELECT COALESCE(SUM(160 + length(CAST(candidate_snapshot_json AS BLOB))), 0) "
            "FROM recommendation_evidence_exposures WHERE run_id=?",
            (second_shelf_run,),
        ).fetchone()[0] + con.execute(
            "SELECT COALESCE(SUM("
            "64 + length(CAST(normalized_title AS BLOB)) + "
            "length(CAST(polarity AS BLOB)) + "
            "length(CAST(negative_rating_label AS BLOB))"
            "), 0) FROM recommendation_exposure_explanation_reads WHERE run_id=?",
            (second_shelf_run,),
        ).fetchone()[0]
        assert second_kept_exposure_bytes > 0
        assert (
            con.execute(
                "SELECT used_bytes FROM recommendation_evidence_budget WHERE id=1"
            ).fetchone()[0]
            == clean_only_budget + second_kept_exposure_bytes
        )


def test_scoring_batch_payload_and_budget_have_zero_growth_with_large_goodreads_shelf(
    database,
):
    _rated_id, _unrated_id, _excluded_id, eligible_id = _create_production_shape(database)

    assert asyncio.run(score_all(embedder=_CachedEmbedder())) == 1
    with connect() as con:
        baseline_batch = con.execute(
            "SELECT id, payload_bytes, length(payload) AS compressed_bytes "
            "FROM scoring_batches"
        ).fetchone()
        baseline_budget = con.execute(
            "SELECT used_bytes FROM recommendation_evidence_budget WHERE id=1"
        ).fetchone()[0]

    with transaction() as con:
        con.executemany(
            "INSERT INTO goodreads_shelf_items(shelf,title,author,isbn,openlibrary_work_id,added_at) "
            "VALUES(?,?,?,?,?,?)",
            [
                (
                    "to-read" if idx % 3 else "currently-reading",
                    f"Unscored Shelf Volume {idx:04d}: Extended Edition Subtitle",
                    f"Shelf Author {idx:04d}",
                    f"979123456{idx:04d}",
                    f"OL{100000 + idx}W",
                    "2026-09-15",
                )
                for idx in range(2_500)
            ],
        )

    batch_metrics: list[tuple[int, int]] = []
    for idx in range(3):
        with transaction() as con:
            # Re-score the exact same `eligible_id` candidate against the 2,500-item shelf
            # so payload sizes are directly comparable byte-for-byte.
            con.execute(
                "UPDATE candidates SET status='new', score=0.0, score_batch_id=NULL WHERE id=?",
                (eligible_id,),
            )
            if idx == 2:
                cand_row = con.execute(
                    "SELECT title, author FROM candidates WHERE id=?", (eligible_id,)
                ).fetchone()
                con.execute(
                    "INSERT INTO goodreads_shelf_items(shelf,title,author) VALUES('to-read',?,?)",
                    (cand_row["title"], cand_row["author"]),
                )
        assert asyncio.run(score_all(embedder=_CachedEmbedder())) == 1
        with connect() as con:
            batch_id = con.execute(
                "SELECT score_batch_id FROM candidates WHERE id=?", (eligible_id,)
            ).fetchone()[0]
            row = con.execute(
                "SELECT payload_bytes, length(payload) AS compressed_bytes "
                "FROM scoring_batches WHERE id=?",
                (batch_id,),
            ).fetchone()
            batch_metrics.append((int(row["payload_bytes"]), int(row["compressed_bytes"])))

    # Unmatched batches with 2,500 shelf items have literally zero shelf-induced payload growth
    # (only timestamps differ, which are fixed-width ISO strings), and a matched batch adds
    # only the integer candidate ID + boost explanation (~40 bytes uncompressed).
    assert batch_metrics[0][0] == int(baseline_batch["payload_bytes"])
    assert batch_metrics[1][0] == int(baseline_batch["payload_bytes"])
    assert abs(batch_metrics[2][0] - int(baseline_batch["payload_bytes"])) <= 64
    with connect() as con:
        final_budget = con.execute(
            "SELECT used_bytes FROM recommendation_evidence_budget WHERE id=1"
        ).fetchone()[0]
    # Total budget across all 4 batches stays under a few KiB rather than ~4x 2,500 shelf dumps.
    assert final_budget < baseline_budget * 5
    assert final_budget < 20_000


def test_clear_all_evidence_preserves_user_feedback_rows(database):
    _rated_id, _unrated_id, _excluded_id, eligible_id = _create_production_shape(database)
    assert asyncio.run(score_all(embedder=_CachedEmbedder())) == 1
    from afterword_engine.learning import create_recommendation_run, record_event_in_connection

    with connect() as con:
        dismissed_id = int(
            con.execute("SELECT id FROM candidates WHERE id!=? LIMIT 1", (eligible_id,)).fetchone()[0]
        )
        served = _served_candidate(con, eligible_id)
        evidence = build_decision_evidence(
            con,
            base_pool=[served],
            personalized_pool=[served],
            final_pool=[served],
            interaction_events=[],
            cached_vectors={},
            ranking_metadata={},
            discovery_slate_metadata={},
            request_context={},
        )
    run_id = create_recommendation_run([served], decision_evidence=evidence)
    with transaction() as con:
        record_event_in_connection(
            con,
            event_key="evt-clear-all-save-1",
            event_type="save",
            candidate_id=eligible_id,
            run_id=run_id,
        )
        con.executemany(
            "INSERT INTO feedback(candidate_id,action) VALUES(?,?)",
            [(eligible_id, "save"), (dismissed_id, "reject")],
        )
        result = purge_recommendation_evidence(con, clear_all_evidence=True)
        assert result["runs_removed"] == 1
        assert result["scoring_batches_removed"] == 1
        assert con.execute("SELECT COUNT(*) FROM recommendation_runs").fetchone()[0] == 0
        assert con.execute("SELECT COUNT(*) FROM scoring_batches").fetchone()[0] == 0
        assert con.execute("SELECT COUNT(*) FROM recommendation_events").fetchone()[0] == 0
        assert con.execute("SELECT COUNT(*) FROM recommendation_evidence_events").fetchone()[0] == 0
        assert (
            con.execute(
                "SELECT candidate_id, action FROM feedback ORDER BY candidate_id, action"
            ).fetchall()
            != []
        )
        saved_feedback = [
            (int(row["candidate_id"]), str(row["action"]))
            for row in con.execute(
                "SELECT candidate_id, action FROM feedback ORDER BY candidate_id, action"
            ).fetchall()
        ]
        assert saved_feedback == sorted([(eligible_id, "save"), (dismissed_id, "reject")])


def test_scoring_batch_replay_matches_archived_for_v3_and_legacy_v2_contributor_keys(
    database,
):
    from afterword_engine.scoring_evidence import (
        SCORING_POLICY_VERSION,
        load_scoring_batch,
        verify_scoring_batch_replay,
    )
    from afterword_engine.ranking import rank_candidates

    with transaction() as con:
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM candidate_quality")
        con.execute("DELETE FROM reads")
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES('embedding_backend','local',0) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value"
        )
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES('embedding_model','test-model',0) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value"
        )
        r1_id = con.execute(
            "INSERT INTO reads(title, author, additional_authors, rating, read_at, source) "
            "VALUES('The Talisman', 'Stephen King', 'Peter Straub', 5, '2026-04-10', 'goodreads_csv')"
        ).lastrowid
        r2_id = con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source) "
            "VALUES('Baseline Novel', 'Baseline Writer', 3, '2026-03-10', 'goodreads_csv')"
        ).lastrowid
        source_id = con.execute("SELECT id FROM sources WHERE is_default=1 LIMIT 1").fetchone()[0]
        cid = con.execute(
            "INSERT INTO candidates(title, author, description, genres, status, source_id, normalized_key) "
            "VALUES('Ghost Story', 'Peter Straub (Goodreads Author)', 'A literary horror classic.', '[\"Horror\"]', 'new', ?, 'ghost story peter straub')",
            (source_id,),
        ).lastrowid
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted', quality_score=0.9, metadata_confidence=0.9 "
            "WHERE candidate_id=?",
            (cid,),
        )
        r1 = dict(con.execute("SELECT * FROM reads WHERE id=?", (r1_id,)).fetchone())
        r2 = dict(con.execute("SELECT * FROM reads WHERE id=?", (r2_id,)).fetchone())
        cand = dict(con.execute("SELECT * FROM candidates WHERE id=?", (cid,)).fetchone())
        _store_vector(con, "read", r1_id, r1, [0.85, 0.25, 0.15])
        _store_vector(con, "read", r2_id, r2, [0.15, 0.85, 0.20])
        _store_vector(con, "candidate", cid, cand, [0.82, 0.28, 0.18])

    assert asyncio.run(score_all(embedder=_CachedEmbedder())) == 1

    with connect() as con:
        v3_batch_id = con.execute(
            "SELECT score_batch_id FROM candidates WHERE id=?", (cid,)
        ).fetchone()[0]
        v3_loaded = load_scoring_batch(con, v3_batch_id)

    assert v3_loaded["decision"]["policy"]["version"] == SCORING_POLICY_VERSION
    assert any(
        "You rated a book by this author highly" in line
        for line in v3_loaded["decision"]["candidate_outputs"][0]["explanation"]
    )
    v3_verify = verify_scoring_batch_replay(v3_loaded)
    assert v3_verify["matches_archived"] is True
    assert v3_verify["max_score_drift"] == 0.0

    # Construct a legacy v2 snapshot from the same inputs scored with legacy unsplit author keys
    # (where reads.additional_authors and '(Goodreads Author)' did not match) and verify replay parity.
    legacy_decision = json.loads(
        json.dumps(
            {
                k: v
                for k, v in v3_loaded["decision"].items()
                if k != "vectors" and not k.startswith("_")
            }
        )
    )
    legacy_decision["policy"]["version"] = "rank-candidates-source-confidence-era-gated-v2"
    vector_map = {
        (item["entity_type"], int(item["entity_id"])): np.frombuffer(
            bytes(item["vector_bytes"]), dtype="<f4"
        )
        for item in v3_loaded["decision"]["vectors"]
    }
    legacy_ranked = rank_candidates(
        legacy_decision["rated_read_inputs"],
        [vector_map[("read", int(r["id"]))] for r in legacy_decision["rated_read_inputs"]],
        legacy_decision["candidate_inputs"],
        [vector_map[("candidate", int(c["id"]))] for c in legacy_decision["candidate_inputs"]],
        legacy_author_keys=True,
        rating_preferences=False,
    )
    assert legacy_ranked[0]["score"] < v3_loaded["decision"]["candidate_outputs"][0]["score"]
    legacy_decision["candidate_outputs"] = [
        {
            "candidate_id": int(legacy_ranked[0]["id"]),
            "base_score": float(legacy_ranked[0]["score"]),
            "score": float(legacy_ranked[0]["score"]),
            "shelf_boost": 0.0,
            "on_goodreads_to_read": False,
            "metadata_confidence": float(legacy_ranked[0]["metadata_confidence"]),
            "explanation": list(legacy_ranked[0]["explanation"]),
        }
    ]
    legacy_decision["vectors"] = v3_loaded["decision"]["vectors"]

    legacy_verify = verify_scoring_batch_replay(legacy_decision)
    assert legacy_verify["matches_archived"] is True
    assert legacy_verify["max_score_drift"] == 0.0


def test_scoring_batch_replay_preserves_legacy_scoring_and_duplicate_read_semantics(
    database,
):
    from afterword_engine.scoring_evidence import (
        SCORING_POLICY_VERSION,
        load_scoring_batch,
        verify_scoring_batch_replay,
    )
    from afterword_engine.ranking import rank_candidates

    with transaction() as con:
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM candidate_quality")
        con.execute("DELETE FROM reads")
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES('embedding_backend','local',0) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value"
        )
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES('embedding_model','test-model',0) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value"
        )
        r1_id = con.execute(
            "INSERT INTO reads(title, author, additional_authors, rating, read_at, source) "
            "VALUES('The Talisman', 'Stephen King', 'Peter Straub', 2, '2024-01-10', 'goodreads_csv')"
        ).lastrowid
        r2_id = con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source) "
            "VALUES('The Talisman: A Novel', 'Stephen King & Peter Straub', 5, '2026-04-10', 'storygraph_csv')"
        ).lastrowid
        r3_id = con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source) "
            "VALUES('Baseline Novel', 'Baseline Writer', 3, '2026-03-10', 'goodreads_csv')"
        ).lastrowid
        source_id = con.execute("SELECT id FROM sources WHERE is_default=1 LIMIT 1").fetchone()[0]
        cid = con.execute(
            "INSERT INTO candidates(title, author, description, genres, status, source_id, normalized_key) "
            "VALUES('Ghost Story', 'Peter Straub (Goodreads Author)', 'A literary horror classic.', '[\"Horror\"]', 'new', ?, 'ghost story peter straub')",
            (source_id,),
        ).lastrowid
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted', quality_score=0.9, metadata_confidence=0.9 "
            "WHERE candidate_id=?",
            (cid,),
        )
        r1 = dict(con.execute("SELECT * FROM reads WHERE id=?", (r1_id,)).fetchone())
        r2 = dict(con.execute("SELECT * FROM reads WHERE id=?", (r2_id,)).fetchone())
        r3 = dict(con.execute("SELECT * FROM reads WHERE id=?", (r3_id,)).fetchone())
        cand = dict(con.execute("SELECT * FROM candidates WHERE id=?", (cid,)).fetchone())
        _store_vector(con, "read", r1_id, r1, [0.85, 0.25, 0.15])
        _store_vector(con, "read", r2_id, r2, [0.85, 0.25, 0.15])
        _store_vector(con, "read", r3_id, r3, [0.15, 0.85, 0.20])
        _store_vector(con, "candidate", cid, cand, [0.82, 0.28, 0.18])

    assert asyncio.run(score_all(embedder=_CachedEmbedder())) == 1

    with connect() as con:
        current_batch_id = con.execute(
            "SELECT score_batch_id FROM candidates WHERE id=?", (cid,)
        ).fetchone()[0]
        current_loaded = load_scoring_batch(con, current_batch_id)

    assert SCORING_POLICY_VERSION == "rank-candidates-short-local-history-v10"
    assert current_loaded["decision"]["policy"]["version"] == SCORING_POLICY_VERSION
    current_out = current_loaded["decision"]["candidate_outputs"][0]
    assert "You rated a book by this author highly" in current_out["explanation"]
    assert not any("mixed ratings" in line for line in current_out["explanation"])
    current_verify = verify_scoring_batch_replay(current_loaded)
    assert current_verify["matches_archived"] is True
    assert current_verify["max_score_drift"] == 0.0

    vector_map = {
        (item["entity_type"], int(item["entity_id"])): np.frombuffer(
            bytes(item["vector_bytes"]), dtype="<f4"
        )
        for item in current_loaded["decision"]["vectors"]
    }

    for legacy_version, legacy_authors, legacy_read_id in (
        ("rank-candidates-source-confidence-era-gated-v4", False, False),
        ("rank-candidates-source-confidence-era-gated-v3", False, True),
        ("rank-candidates-source-confidence-era-gated-v2", True, True),
    ):
        archived_decision = json.loads(
            json.dumps(
                {
                    k: v
                    for k, v in current_loaded["decision"].items()
                    if k != "vectors" and not k.startswith("_")
                }
            )
        )
        archived_decision["policy"]["version"] = legacy_version
        expected_ranked = rank_candidates(
            archived_decision["rated_read_inputs"],
            [vector_map[("read", int(r["id"]))] for r in archived_decision["rated_read_inputs"]],
            archived_decision["candidate_inputs"],
            [vector_map[("candidate", int(c["id"]))] for c in archived_decision["candidate_inputs"]],
            legacy_author_keys=legacy_authors,
            legacy_read_identity=legacy_read_id,
            rating_preferences=False,
        )[0]
        assert expected_ranked["score"] < current_out["score"]
        archived_decision["candidate_outputs"] = [
            {
                "candidate_id": int(expected_ranked["id"]),
                "base_score": float(expected_ranked["score"]),
                "score": float(expected_ranked["score"]),
                "shelf_boost": 0.0,
                "on_goodreads_to_read": False,
                "metadata_confidence": float(expected_ranked["metadata_confidence"]),
                "explanation": list(expected_ranked["explanation"]),
            }
        ]
        archived_decision["vectors"] = current_loaded["decision"]["vectors"]
        replay_check = verify_scoring_batch_replay(archived_decision)
        assert replay_check["matches_archived"] is True
        assert replay_check["max_score_drift"] == 0.0


def test_shelf_and_read_evidence_purges_preserve_sequels_and_unboosted_batches_while_erasing_bare_and_coauthor_matches(
    database, monkeypatch
):
    from afterword_engine.main import tracked_recommendations

    _create_production_shape(database)
    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected'")

        unboosted_then_boosted_id = _candidate(
            con, "The Dark Tower: The Gunslinger", "Stephen King"
        )
        sequel_id = _candidate(
            con, "The Dark Tower: The Drawing of the Three", "Stephen King"
        )
        coauthor_id = _candidate(
            con, "This Is How You Lose the Time War", "Max Gladstone"
        )
        for cid, vec in (
            (unboosted_then_boosted_id, [0.80, 0.25, 0.15]),
            (sequel_id, [0.76, 0.28, 0.18]),
            (coauthor_id, [0.74, 0.30, 0.20]),
        ):
            _store_vector(con, "candidate", cid, _served_candidate(con, cid), vec)
        # Keep sequel & coauthor out of batch 1 so batch 1 is a pure unboosted Gunslinger batch.
        con.executemany(
            "UPDATE candidates SET status='rejected' WHERE id=?",
            [(sequel_id,), (coauthor_id,)],
        )

    # 1. Score & serve Gunslinger BEFORE it was ever on a Goodreads shelf (unboosted).
    assert asyncio.run(score_all(embedder=_CachedEmbedder())) == 1
    with connect() as con:
        _, unboosted_run_id = tracked_recommendations(
            status="recommended", limit=10, offset=0, connection=con
        )
        unboosted_batch_id = con.execute(
            "SELECT score_batch_id FROM candidates WHERE id=?",
            (unboosted_then_boosted_id,),
        ).fetchone()[0]
    assert unboosted_run_id is not None
    assert unboosted_batch_id is not None

    # 2. Score & serve the sequel in its own shelf-boosted batch (using another shelf book).
    with transaction() as con:
        con.execute(
            "UPDATE candidates SET status='rejected' WHERE id=?",
            (unboosted_then_boosted_id,),
        )
        con.execute("UPDATE candidates SET status='new', score=0.0 WHERE id=?", (sequel_id,))
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf,source,title,author) "
            "VALUES('to-read','goodreads_rss','The Dark Tower: The Drawing of the Three','Stephen King')"
        )
    assert asyncio.run(score_all(embedder=_CachedEmbedder())) == 1
    with connect() as con:
        _, sequel_run_id = tracked_recommendations(
            status="recommended", limit=10, offset=0, connection=con
        )
        sequel_batch_id = con.execute(
            "SELECT score_batch_id FROM candidates WHERE id=?", (sequel_id,)
        ).fetchone()[0]
    assert sequel_run_id is not None
    assert sequel_batch_id is not None

    # 3. Put Gunslinger on to-read, score & serve a boosted Gunslinger batch/run.
    with transaction() as con:
        con.execute("DELETE FROM goodreads_shelf_items")
        con.execute("UPDATE candidates SET status='rejected' WHERE id=?", (sequel_id,))
        con.execute(
            "UPDATE candidates SET status='new', score=0.0 WHERE id=?",
            (unboosted_then_boosted_id,),
        )
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf,source,title,author) "
            "VALUES('to-read','goodreads_rss','The Dark Tower: The Gunslinger','Stephen King')"
        )
    assert asyncio.run(score_all(embedder=_CachedEmbedder())) == 1
    with connect() as con:
        _, boosted_gunslinger_run_id = tracked_recommendations(
            status="recommended", limit=10, offset=0, connection=con
        )
        boosted_gunslinger_batch_id = con.execute(
            "SELECT score_batch_id FROM candidates WHERE id=?",
            (unboosted_then_boosted_id,),
        ).fetchone()[0]

    decompress_calls: list[int] = []
    real_decompress = zlib.decompress

    def _spy_decompress(data: bytes, *args, **kwargs) -> bytes:
        decompress_calls.append(len(data))
        return real_decompress(data, *args, **kwargs)

    monkeypatch.setattr(zlib, "decompress", _spy_decompress)

    # Purging subtitled Gunslinger shelf item erases its boosted batch & run,
    # while preserving BOTH the unboosted Gunslinger batch/run AND the sequel's batch/run!
    with transaction() as con:
        decompress_calls.clear()
        purged = purge_recommendation_evidence(
            con,
            shelf_items=[
                {"title": "The Dark Tower: The Gunslinger", "author": "Stephen King"}
            ],
        )
        assert decompress_calls == []
        assert purged["scoring_batches_removed"] == 1
        assert purged["runs_removed"] == 1
        assert (
            con.execute(
                "SELECT 1 FROM scoring_batches WHERE id=?",
                (boosted_gunslinger_batch_id,),
            ).fetchone()
            is None
        )
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_runs WHERE id=?",
                (boosted_gunslinger_run_id,),
            ).fetchone()
            is not None
        )
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_run_evidence WHERE run_id=?",
                (boosted_gunslinger_run_id,),
            ).fetchone()
            is None
        )
        assert (
            con.execute(
                "SELECT 1 FROM scoring_batches WHERE id=?", (unboosted_batch_id,)
            ).fetchone()
            is not None
        )
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_runs WHERE id=?", (unboosted_run_id,)
            ).fetchone()
            is not None
        )
        assert (
            con.execute(
                "SELECT 1 FROM scoring_batches WHERE id=?", (sequel_batch_id,)
            ).fetchone()
            is not None
        )
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_runs WHERE id=?", (sequel_run_id,)
            ).fetchone()
            is not None
        )

    # 4. Co-authored shelf item promoted to `reads` with `additional_authors` and later purged via `read_ids`
    #    erases the pre-promotion shelf batch/run while keeping the unrelated sequel batch/run intact.
    with transaction() as con:
        con.execute("DELETE FROM goodreads_shelf_items")
        con.execute(
            "UPDATE candidates SET status='rejected' WHERE id=?",
            (unboosted_then_boosted_id,),
        )
        con.execute("UPDATE candidates SET status='new', score=0.0 WHERE id=?", (coauthor_id,))
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf,source,title,author,additional_authors) "
            "VALUES('to-read','goodreads_csv','This Is How You Lose the Time War','Amal El-Mohtar','Max Gladstone')"
        )
    assert asyncio.run(score_all(embedder=_CachedEmbedder())) == 1
    with connect() as con:
        _, coauthor_run_id = tracked_recommendations(
            status="recommended", limit=10, offset=0, connection=con
        )
        coauthor_batch_id = con.execute(
            "SELECT score_batch_id FROM candidates WHERE id=?", (coauthor_id,)
        ).fetchone()[0]
    with transaction() as con:
        con.execute("DELETE FROM goodreads_shelf_items")
        coauthor_read_id = con.execute(
            "INSERT INTO reads(title,author,additional_authors,rating,source) "
            "VALUES('This Is How You Lose the Time War','Amal El-Mohtar','Max Gladstone',5,'goodreads_csv')"
        ).lastrowid
        decompress_calls.clear()
        read_purged = purge_recommendation_evidence(con, read_ids=[int(coauthor_read_id)])
        assert decompress_calls == []
        con.execute("DELETE FROM reads WHERE id=?", (coauthor_read_id,))
        assert read_purged["scoring_batches_removed"] == 1
        assert (
            con.execute(
                "SELECT 1 FROM scoring_batches WHERE id=?", (coauthor_batch_id,)
            ).fetchone()
            is None
        )
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_runs WHERE id=?", (coauthor_run_id,)
            ).fetchone()
            is None
        )
        assert (
            con.execute(
                "SELECT 1 FROM scoring_batches WHERE id=?", (sequel_batch_id,)
            ).fetchone()
            is not None
        )

    # 5. Bare-title shelf item ("The Dark Tower") still erases subtitled edition's boosted batch/run.
    with transaction() as con:
        con.execute("DELETE FROM goodreads_shelf_items")
        con.execute("UPDATE candidates SET status='rejected' WHERE id=?", (coauthor_id,))
        con.execute(
            "UPDATE candidates SET status='new', score=0.0, explanation='[]' WHERE id=?",
            (unboosted_then_boosted_id,),
        )
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf,source,title,author) "
            "VALUES('to-read','goodreads_rss','The Dark Tower','Stephen King')"
        )
    assert asyncio.run(score_all(embedder=_CachedEmbedder())) == 1
    with connect() as con:
        _, bare_boosted_run_id = tracked_recommendations(
            status="recommended", limit=10, offset=0, connection=con
        )
        bare_boosted_batch_id = con.execute(
            "SELECT score_batch_id FROM candidates WHERE id=?",
            (unboosted_then_boosted_id,),
        ).fetchone()[0]
    with transaction() as con:
        decompress_calls.clear()
        bare_purged = purge_recommendation_evidence(
            con,
            shelf_items=[{"title": "The Dark Tower", "author": "Stephen King"}],
        )
        assert decompress_calls == []
        assert bare_purged["scoring_batches_removed"] >= 1
        assert (
            con.execute(
                "SELECT 1 FROM scoring_batches WHERE id=?", (bare_boosted_batch_id,)
            ).fetchone()
            is None
        )
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_runs WHERE id=?", (bare_boosted_run_id,)
            ).fetchone()
            is not None
        )
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_run_evidence WHERE run_id=?",
                (bare_boosted_run_id,),
            ).fetchone()
            is None
        )


def test_indexed_purges_zero_decompress_for_work_id_currently_reading_deleted_candidate_and_unindexed_fallback(
    database, monkeypatch
):
    from afterword_engine.main import tracked_recommendations

    _create_production_shape(database)
    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected'")

        # 1) Work-ID matched candidate (different translated title/author, matched via Open Library work_id).
        work_cid = _candidate(con, "Solaris (English Edition)", "Stanislaw Lem")
        con.execute(
            "UPDATE candidate_quality SET openlibrary_work_id='OL77777W', "
            "provider='openlibrary', work_id='/works/OL77777W' WHERE candidate_id=?",
            (work_cid,),
        )
        # 2) Lifecycle candidate: to-read -> currently-reading -> removed from all shelves without entering reads.
        lifecycle_cid = _candidate(con, "Transient Shelf Odyssey", "L. Traveler")
        # 3) Deleted-candidate ISBN-10 <-> ISBN-13 propagation candidate (candidate deleted after scoring).
        deleted_isbn_cid = _candidate(con, "The Catcher in the Rye", "J. D. Salinger")
        # 4) Clean non-shelf control candidate.
        control_cid = _candidate(con, "Untouched Control Book", "C. Baseline")

        for cid, vec in (
            (work_cid, [0.81, 0.22, 0.14]),
            (lifecycle_cid, [0.79, 0.26, 0.16]),
            (deleted_isbn_cid, [0.77, 0.29, 0.19]),
            (control_cid, [0.75, 0.31, 0.21]),
        ):
            _store_vector(con, "candidate", cid, _served_candidate(con, cid), vec)
        con.executemany(
            "UPDATE candidates SET status='rejected' WHERE id=?",
            [(work_cid,), (lifecycle_cid,), (deleted_isbn_cid,)],
        )

    # Score & serve clean control candidate first.
    assert asyncio.run(score_all(embedder=_CachedEmbedder())) == 1
    with connect() as con:
        _, control_run_id = tracked_recommendations(
            status="recommended", limit=10, offset=0, connection=con
        )
        control_batch_id = con.execute(
            "SELECT score_batch_id FROM candidates WHERE id=?", (control_cid,)
        ).fetchone()[0]

    # Case A: Open Library work ID match on to-read, then erased via read_ids with read_metadata.verified_work_id.
    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected' WHERE id=?", (control_cid,))
        con.execute("UPDATE candidates SET status='new', score=0.0 WHERE id=?", (work_cid,))
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf,source,title,author,openlibrary_work_id) "
            "VALUES('to-read','goodreads_csv','Solaris: Wydanie Polskie','S. Lem','OL77777W')"
        )
    assert asyncio.run(score_all(embedder=_CachedEmbedder())) == 1
    with connect() as con:
        _, work_run_id = tracked_recommendations(
            status="recommended", limit=10, offset=0, connection=con
        )
        work_batch_id = con.execute(
            "SELECT score_batch_id FROM candidates WHERE id=?", (work_cid,)
        ).fetchone()[0]

    # Case B: Book scored & served on to-read, then moved to currently-reading (hiding candidate & clearing score_batch_id),
    # then later leaves all shelves without entering reads.
    with transaction() as con:
        con.execute("DELETE FROM goodreads_shelf_items")
        con.execute("UPDATE candidates SET status='rejected' WHERE id=?", (work_cid,))
        con.execute("UPDATE candidates SET status='new', score=0.0 WHERE id=?", (lifecycle_cid,))
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf,source,title,author) "
            "VALUES('to-read','goodreads_rss','Transient Shelf Odyssey','L. Traveler')"
        )
    assert asyncio.run(score_all(embedder=_CachedEmbedder())) == 1
    with connect() as con:
        _, lifecycle_run_id = tracked_recommendations(
            status="recommended", limit=10, offset=0, connection=con
        )
        lifecycle_batch_id = con.execute(
            "SELECT score_batch_id FROM candidates WHERE id=?", (lifecycle_cid,)
        ).fetchone()[0]

    with transaction() as con:
        con.execute(
            "UPDATE goodreads_shelf_items SET shelf='currently-reading' "
            "WHERE title='Transient Shelf Odyssey'"
        )
    assert asyncio.run(score_all(embedder=_CachedEmbedder())) == 1
    with connect() as con:
        hidden_row = con.execute(
            "SELECT status, score_batch_id, explanation FROM candidates WHERE id=?",
            (lifecycle_cid,),
        ).fetchone()
        assert hidden_row["status"] == "hidden"
        assert hidden_row["score_batch_id"] is None
        assert hidden_row["explanation"] == "[]"

    # Case C: Candidate first boosted without ISBN, then matched via candidates.isbn13 <-> shelf ISBN-10
    # with completely distinct title/author, served (with score_batch link removed to isolate 'candidate'
    # key propagation), and then deleted from candidates.
    with transaction() as con:
        con.execute("DELETE FROM goodreads_shelf_items")
        con.execute("UPDATE candidates SET status='rejected' WHERE id=?", (lifecycle_cid,))
        con.execute("UPDATE candidates SET status='new', score=0.0 WHERE id=?", (deleted_isbn_cid,))
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf,source,title,author) "
            "VALUES('to-read','goodreads_rss','The Catcher in the Rye','J. D. Salinger')"
        )
    assert asyncio.run(score_all(embedder=_CachedEmbedder())) == 1
    with connect() as con:
        prior_edition_batch_id = con.execute(
            "SELECT score_batch_id FROM candidates WHERE id=?", (deleted_isbn_cid,)
        ).fetchone()[0]

    with transaction() as con:
        con.execute("DELETE FROM goodreads_shelf_items")
        con.execute(
            "UPDATE candidates SET isbn13='9780316769488' WHERE id=?",
            (deleted_isbn_cid,),
        )
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf,source,title,author,isbn) "
            "VALUES('to-read','goodreads_rss','Attrape-coeurs','Jerome Salinger','0316769487')"
        )
    assert asyncio.run(score_all(embedder=_CachedEmbedder())) == 1
    with connect() as con:
        _, deleted_isbn_run_id = tracked_recommendations(
            status="recommended", limit=10, offset=0, connection=con
        )
        deleted_isbn_batch_id = con.execute(
            "SELECT score_batch_id FROM candidates WHERE id=?", (deleted_isbn_cid,)
        ).fetchone()[0]
        assert deleted_isbn_batch_id != prior_edition_batch_id
    with transaction() as con:
        # Remove direct run->batch link so run removal proves 'candidate' key propagation
        # from scoring_batch_shelf_matches into run/exposure shelf matches (POOL_FIELDS omits candidates.isbn13).
        con.execute(
            "DELETE FROM recommendation_run_evidence_scoring_batches WHERE run_id=?",
            (deleted_isbn_run_id,),
        )
        con.execute("DELETE FROM goodreads_shelf_items")
        con.execute("DELETE FROM candidates WHERE id=?", (deleted_isbn_cid,))

    decompress_calls: list[int] = []
    real_decompress = zlib.decompress

    def _spy_decompress(data: bytes, *args, **kwargs) -> bytes:
        decompress_calls.append(len(data))
        return real_decompress(data, *args, **kwargs)

    monkeypatch.setattr(zlib, "decompress", _spy_decompress)

    # Verify Case A via read_ids + read_metadata.verified_work_id (zero decompress!).
    with transaction() as con:
        read_id = int(
            con.execute(
                "INSERT INTO reads(title, author, rating, source) "
                "VALUES('Solaris: Unrelated Edition Title', 'Different Translator', 5, 'manual')"
            ).lastrowid
        )
        con.execute(
            "INSERT INTO read_metadata(read_id, identity_provider, verified_work_id, identity_hash) "
            "VALUES(?, 'openlibrary', '/works/OL77777W', 'h-solaris')",
            (read_id,),
        )
        decompress_calls.clear()
        purged_a = purge_recommendation_evidence(con, read_ids=[read_id])
        con.execute("DELETE FROM reads WHERE id=?", (read_id,))
        assert decompress_calls == []
        assert purged_a["scoring_batches_removed"] == 1
        assert purged_a["runs_removed"] == 1
        assert con.execute("SELECT 1 FROM scoring_batches WHERE id=?", (work_batch_id,)).fetchone() is None
        assert con.execute("SELECT 1 FROM recommendation_runs WHERE id=?", (work_run_id,)).fetchone() is None

    # Verify Case B: book leaving currently-reading without entering reads purges its prior to-read batch & run (zero decompress!).
    with transaction() as con:
        decompress_calls.clear()
        purged_b = purge_recommendation_evidence(
            con,
            shelf_items=[{"title": "Transient Shelf Odyssey", "author": "L. Traveler"}],
        )
        assert decompress_calls == []
        assert purged_b["scoring_batches_removed"] == 1
        assert purged_b["runs_removed"] == 1
        assert con.execute("SELECT 1 FROM scoring_batches WHERE id=?", (lifecycle_batch_id,)).fetchone() is None
        assert con.execute("SELECT 1 FROM recommendation_runs WHERE id=?", (lifecycle_run_id,)).fetchone() is not None
        assert con.execute("SELECT 1 FROM recommendation_run_evidence WHERE run_id=?", (lifecycle_run_id,)).fetchone() is None

    # Verify Case C: deleted candidate ISBN-10 shelf item propagates candidate_id from scoring_batch_shelf_matches
    # into follow-up run/exposure 'candidate' match lookups (zero decompress!).
    with transaction() as con:
        decompress_calls.clear()
        purged_c = purge_recommendation_evidence(
            con,
            shelf_items=[
                {
                    "title": "Attrape-coeurs",
                    "author": "Jerome Salinger",
                    "isbn": "0316769487",
                }
            ],
        )
        assert decompress_calls == []
        assert purged_c["scoring_batches_removed"] == 2
        assert purged_c["runs_removed"] == 1
        assert con.execute("SELECT 1 FROM scoring_batches WHERE id=?", (prior_edition_batch_id,)).fetchone() is None
        assert con.execute("SELECT 1 FROM scoring_batches WHERE id=?", (deleted_isbn_batch_id,)).fetchone() is None
        assert con.execute("SELECT 1 FROM recommendation_runs WHERE id=?", (deleted_isbn_run_id,)).fetchone() is not None
        assert con.execute("SELECT 1 FROM recommendation_run_evidence WHERE run_id=?", (deleted_isbn_run_id,)).fetchone() is None
        assert con.execute("SELECT 1 FROM scoring_batches WHERE id=?", (control_batch_id,)).fetchone() is not None
        assert con.execute("SELECT 1 FROM recommendation_runs WHERE id=?", (control_run_id,)).fetchone() is not None

    # Case D: Raw SQL rows with shelf_evidence_indexed=0 fall back cleanly via partial unindexed indexes.
    with transaction() as con:
        raw_match_payload = json.dumps(
            {
                "input_selection": {"to_read_candidate_ids": [90909]},
                "candidate_inputs": [
                    {"id": 90909, "title": "Raw Unindexed Shelf Book", "author": "Fallback Writer"}
                ],
            }
        ).encode("utf-8")
        raw_keep_payload = json.dumps(
            {
                "input_selection": {"to_read_candidate_ids": [80808]},
                "candidate_inputs": [
                    {"id": 80808, "title": "Raw Unindexed Other Book", "author": "Other Writer"}
                ],
            }
        ).encode("utf-8")
        for bid, raw_bytes in (
            ("raw-unindexed-match-batch", raw_match_payload),
            ("raw-unindexed-keep-batch", raw_keep_payload),
        ):
            compressed = zlib.compress(raw_bytes, level=1)
            con.execute(
                "INSERT INTO scoring_batches("
                "id, schema_version, capture_status, captured_at, payload_encoding, "
                "payload, payload_sha256, payload_bytes, shelf_evidence_indexed"
                ") VALUES(?, 1, 'complete', '2026-10-05T00:00:00Z', 'zlib-json', ?, ?, ?, 0)",
                (bid, compressed, hashlib.sha256(raw_bytes).hexdigest(), len(raw_bytes)),
            )

        run_match_bytes = json.dumps(
            {
                "pools": {
                    "base": [
                        {
                            "id": 90909,
                            "title": "Raw Unindexed Shelf Book",
                            "author": "Fallback Writer",
                            "on_goodreads_to_read": True,
                        }
                    ]
                }
            }
        ).encode("utf-8")
        run_keep_bytes = json.dumps(
            {
                "pools": {
                    "base": [
                        {
                            "id": 80808,
                            "title": "Raw Unindexed Other Book",
                            "author": "Other Writer",
                            "on_goodreads_to_read": True,
                        }
                    ]
                }
            }
        ).encode("utf-8")
        for rid, rbytes in (
            ("raw-unindexed-match-run", run_match_bytes),
            ("raw-unindexed-keep-run", run_keep_bytes),
        ):
            con.execute(
                "INSERT INTO recommendation_runs(id, policy, policy_version, candidate_count) "
                "VALUES(?, 'p', 'v1', 1)",
                (rid,),
            )
            rcomp = zlib.compress(rbytes, level=1)
            con.execute(
                "INSERT INTO recommendation_run_evidence("
                "run_id, schema_version, capture_status, captured_at, payload_encoding, "
                "payload, payload_sha256, payload_bytes, shelf_evidence_indexed"
                ") VALUES(?, 2, 'complete', '2026-10-05T00:00:00Z', 'zlib-json', ?, ?, ?, 0)",
                (rid, rcomp, hashlib.sha256(rbytes).hexdigest(), len(rbytes)),
            )

        con.execute(
            "INSERT INTO recommendation_runs(id, policy, policy_version, candidate_count) "
            "VALUES('raw-unindexed-exposure-run', 'p', 'v1', 1)"
        )
        con.execute(
            "INSERT INTO recommendation_evidence_exposures("
            "run_id, candidate_id, identity_hash, rank, score, propensity, presented_at, "
            "candidate_snapshot_json, snapshot_status, shelf_evidence_indexed"
            ") VALUES('raw-unindexed-exposure-run', 90909, 'h1', 1, 88.0, 1.0, "
            "'2026-10-05T00:00:00Z', ?, 'complete', 0)",
            (
                json.dumps(
                    {
                        "id": 90909,
                        "title": "Raw Unindexed Shelf Book",
                        "author": "Fallback Writer",
                        "shelf_boost": 3.0,
                    }
                ),
            ),
        )

        decompress_calls.clear()
        purged_d = purge_recommendation_evidence(
            con,
            shelf_items=[{"title": "Raw Unindexed Shelf Book", "author": "Fallback Writer"}],
        )
        # Only the 4 unindexed rows (2 batches + 2 runs) are decompressed; indexed control rows are skipped!
        assert len(decompress_calls) == 4
        assert purged_d["scoring_batches_removed"] == 1
        assert purged_d["runs_removed"] == 2
        assert con.execute("SELECT 1 FROM scoring_batches WHERE id='raw-unindexed-match-batch'").fetchone() is None
        assert con.execute("SELECT 1 FROM scoring_batches WHERE id='raw-unindexed-keep-batch'").fetchone() is not None
        assert con.execute("SELECT 1 FROM recommendation_runs WHERE id='raw-unindexed-match-run'").fetchone() is not None
        assert con.execute("SELECT 1 FROM recommendation_run_evidence WHERE run_id='raw-unindexed-match-run'").fetchone() is None
        assert con.execute("SELECT 1 FROM recommendation_runs WHERE id='raw-unindexed-exposure-run'").fetchone() is not None
        assert con.execute("SELECT 1 FROM recommendation_evidence_exposures WHERE run_id='raw-unindexed-exposure-run'").fetchone() is None
        assert con.execute("SELECT 1 FROM recommendation_runs WHERE id='raw-unindexed-keep-run'").fetchone() is not None
        assert con.execute("SELECT 1 FROM recommendation_run_evidence WHERE run_id='raw-unindexed-keep-run'").fetchone() is not None


def test_purge_legacy_archives_without_match_keys_and_pre_migration_fallbacks(
    tmp_path: Path, monkeypatch
) -> None:
    from afterword_engine import database as db_module
    from afterword_engine.database import MIGRATIONS, SHELF_EVIDENCE_MATCH_INDEX_MIGRATION_VERSION
    from afterword_engine.shelf_evidence_index import (
        COMBINED_TO_READ_EXPLANATION as COMBINED_TO_READ_SHELF_EXPLANATION,
        GOODREADS_TO_READ_EXPLANATION as GOODREADS_TO_READ_SHELF_EXPLANATION,
        STORYGRAPH_TO_READ_EXPLANATION as STORYGRAPH_TO_READ_SHELF_EXPLANATION,
        backfill_shelf_evidence_matches,
    )

    def _zlib_json(obj: dict) -> tuple[bytes, str, int]:
        raw = json.dumps(obj).encode("utf-8")
        return zlib.compress(raw, level=1), hashlib.sha256(raw).hexdigest(), len(raw)

    # Part 1: Pre-migration schema (no *_shelf_matches tables and no shelf_evidence_indexed columns)
    # handles Goodreads, StoryGraph, and combined explanations + provider scoping via fallback!
    pre_db = tmp_path / "pre_migration_fallback.db"
    monkeypatch.setattr(settings, "db", str(pre_db))
    monkeypatch.setattr(settings, "backup_dir", "")
    pre_migrations = [
        item for item in MIGRATIONS if item[0] < SHELF_EVIDENCE_MATCH_INDEX_MIGRATION_VERSION
    ]
    monkeypatch.setattr(db_module, "MIGRATIONS", pre_migrations)
    initialize(seed_demo=False)

    with transaction() as con:
        for bid, payload in (
            (
                "pre-sg-batch",
                {
                    "schema_version": 1,
                    # Legacy v1 output-only batch: no input_selection.to_read_candidate_ids & no candidate_inputs!
                    "candidate_outputs": [
                        {
                            "id": 701,
                            "title": "Legacy StoryGraph Shelf Book",
                            "author": "SG Legacy Writer",
                            "on_goodreads_to_read": True,
                            "explanation": [STORYGRAPH_TO_READ_SHELF_EXPLANATION],
                        }
                    ],
                },
            ),
            (
                "pre-gr-batch",
                {
                    "schema_version": 1,
                    "candidate_outputs": [
                        {
                            "id": 701,
                            "title": "Legacy StoryGraph Shelf Book",
                            "author": "SG Legacy Writer",
                            "on_goodreads_to_read": True,
                            "explanation": [GOODREADS_TO_READ_SHELF_EXPLANATION],
                        }
                    ],
                },
            ),
        ):
            comp, sha, length = _zlib_json(payload)
            con.execute(
                "INSERT INTO scoring_batches(id, schema_version, capture_status, captured_at, "
                "payload_encoding, payload, payload_sha256, payload_bytes) "
                "VALUES(?, 1, 'complete', '2026-10-01T00:00:00Z', 'zlib-json', ?, ?, ?)",
                (bid, comp, sha, length),
            )

        con.execute(
            "INSERT INTO recommendation_runs(id, policy, policy_version, candidate_count) "
            "VALUES('pre-sg-exp-run', 'p', 'v1', 1), ('pre-both-run', 'p', 'v1', 1), ('pre-gr-run', 'p', 'v1', 1)"
        )
        # Pre-migration exposure with StoryGraph explanation (exercises LIKE '%StoryGraph to-read shelf%' fallback)
        con.execute(
            "INSERT INTO recommendation_evidence_exposures("
            "run_id, candidate_id, identity_hash, rank, score, propensity, presented_at, "
            "candidate_snapshot_json, snapshot_status"
            ") VALUES('pre-sg-exp-run', 701, 'h701', 1, 89.0, 1.0, '2026-10-01T00:00:00Z', ?, 'complete')",
            (
                json.dumps(
                    {
                        "id": 701,
                        "title": "Legacy StoryGraph Shelf Book",
                        "author": "SG Legacy Writer",
                        "on_goodreads_to_read": True,
                        "explanation": [STORYGRAPH_TO_READ_SHELF_EXPLANATION],
                    }
                ),
            ),
        )
        for rid, expl in (
            ("pre-both-run", COMBINED_TO_READ_SHELF_EXPLANATION),
            ("pre-gr-run", GOODREADS_TO_READ_SHELF_EXPLANATION),
        ):
            rcomp, rsha, rlen = _zlib_json(
                {
                    "schema_version": 2,
                    "pools": {
                        "base": [{"id": 701, "title": "Legacy StoryGraph Shelf Book", "author": "SG Legacy Writer"}],
                        "final": [{"id": 701, "score": 89.0, "explanation": [expl]}],
                    },
                }
            )
            con.execute(
                "INSERT INTO recommendation_run_evidence(run_id, schema_version, capture_status, captured_at, "
                "payload_encoding, payload, payload_sha256, payload_bytes) "
                "VALUES(?, 2, 'complete', '2026-10-01T00:00:00Z', 'zlib-json', ?, ?, ?)",
                (rid, rcomp, rsha, rlen),
            )

        # Provider-scoped purge for StoryGraph in pre-migration DB removes StoryGraph & combined, keeps Goodreads!
        purged_pre_sg = purge_recommendation_evidence(
            con,
            shelf_items=[
                {
                    "title": "Legacy StoryGraph Shelf Book",
                    "author": "SG Legacy Writer",
                    "source": "storygraph_csv",
                }
            ],
        )
        assert purged_pre_sg["scoring_batches_removed"] == 1
        assert purged_pre_sg["runs_removed"] == 2
        assert con.execute("SELECT 1 FROM scoring_batches WHERE id='pre-sg-batch'").fetchone() is None
        assert con.execute("SELECT 1 FROM scoring_batches WHERE id='pre-gr-batch'").fetchone() is not None
        assert con.execute("SELECT 1 FROM recommendation_runs WHERE id='pre-sg-exp-run'").fetchone() is not None
        assert con.execute("SELECT 1 FROM recommendation_evidence_exposures WHERE run_id='pre-sg-exp-run'").fetchone() is None
        assert con.execute("SELECT 1 FROM recommendation_runs WHERE id='pre-both-run'").fetchone() is not None
        assert con.execute("SELECT 1 FROM recommendation_run_evidence WHERE run_id='pre-both-run'").fetchone() is None
        assert con.execute("SELECT 1 FROM recommendation_runs WHERE id='pre-gr-run'").fetchone() is not None
        assert con.execute("SELECT 1 FROM recommendation_run_evidence WHERE run_id='pre-gr-run'").fetchone() is not None

    # Part 2: Post-migration legacy archives WITHOUT match keys (shelf_evidence_indexed=0):
    #   (a) Output-only batch + exposure without identity strings matched via live candidate_id propagation!
    #   (b) Unkeyed shelf-evidenced batch left at shelf_evidence_indexed=0 by backfill!
    #   (c) Pre-promotion read_ids purge matching legacy/indexed batch via live candidates 'candidate' key
    #       when the archived batch snapshot predated verified_work_id / isbn13 enrichment!
    post_db = tmp_path / "post_migration_unkeyed_fallback.db"
    monkeypatch.setattr(db_module, "MIGRATIONS", MIGRATIONS)
    monkeypatch.setattr(settings, "db", str(post_db))
    initialize(seed_demo=False)

    with transaction() as con:
        con.execute(
            "INSERT INTO sources(id, name, url, kind, enabled) "
            "VALUES(999, 'Feed', 'https://example.com/rss', 'rss', 1)"
        )
        # Candidate 801 currently matches by ISBN, while legacy archives for 801 stored ONLY candidate id=801
        # (no title, author, ISBN, or work_id inside the legacy archive snapshots!).
        con.execute(
            "INSERT INTO candidates(id, source_id, title, author, status, normalized_key) "
            "VALUES(801, 999, 'Live Enriched Candidate', 'Live Author', 'recommended', 'live::author')"
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted', isbn13='9780062316097', "
            "openlibrary_work_id='/works/OL801W' WHERE candidate_id=801"
        )

        # Legacy batch 1: candidate_outputs has id=801 & shelf_boost, ZERO title/author/isbn match keys!
        id_only_batch_comp, id_only_batch_sha, id_only_batch_len = _zlib_json(
            {
                "schema_version": 1,
                "candidate_outputs": [{"id": 801, "shelf_boost": 6.0}],
            }
        )
        # Legacy batch 2: completely unkeyed (no positive candidate id AND no identity fields) -> backfill keeps indexed=0
        unkeyed_comp, unkeyed_sha, unkeyed_len = _zlib_json(
            {
                "schema_version": 1,
                "candidate_outputs": [{"shelf_boost": 6.0}],
            }
        )
        con.execute(
            "INSERT INTO scoring_batches(id, schema_version, capture_status, captured_at, "
            "payload_encoding, payload, payload_sha256, payload_bytes, shelf_evidence_indexed) "
            "VALUES('unkeyed-legacy-batch', 1, 'complete', '2026-10-02T00:00:00Z', 'zlib-json', ?, ?, ?, 0)",
            (unkeyed_comp, unkeyed_sha, unkeyed_len),
        )
        backfill_shelf_evidence_matches(con)
        assert (
            con.execute(
                "SELECT shelf_evidence_indexed FROM scoring_batches WHERE id='unkeyed-legacy-batch'"
            ).fetchone()[0]
            == 0
        )

        # Insert id-only unindexed batch, exposure, and sibling run AFTER backfill to test runtime fallback
        # when *_shelf_matches has ZERO rows for candidate 801!
        con.execute(
            "INSERT INTO scoring_batches(id, schema_version, capture_status, captured_at, "
            "payload_encoding, payload, payload_sha256, payload_bytes, shelf_evidence_indexed) "
            "VALUES('id-only-unindexed-batch', 1, 'complete', '2026-10-02T00:00:00Z', 'zlib-json', ?, ?, ?, 0)",
            (id_only_batch_comp, id_only_batch_sha, id_only_batch_len),
        )
        con.execute(
            "INSERT INTO recommendation_runs(id, policy, policy_version, candidate_count) "
            "VALUES('id-only-exp-run', 'p', 'v1', 1), ('id-only-pool-run', 'p', 'v1', 1)"
        )
        con.execute(
            "INSERT INTO recommendation_evidence_exposures("
            "run_id, candidate_id, identity_hash, rank, score, propensity, presented_at, "
            "candidate_snapshot_json, snapshot_status, shelf_evidence_indexed"
            ") VALUES('id-only-exp-run', 801, 'h801', 1, 85.0, 1.0, '2026-10-02T00:00:00Z', ?, 'complete', 0)",
            (json.dumps({"id": 801, "shelf_boost": 6.0}),),
        )
        pool_comp, pool_sha, pool_len = _zlib_json(
            {
                "schema_version": 2,
                "pools": {
                    "base": [{"id": 801}],
                    "final": [{"id": 801, "score": 85.0, "shelf_boost": 6.0}],
                },
            }
        )
        con.execute(
            "INSERT INTO recommendation_run_evidence(run_id, schema_version, capture_status, captured_at, "
            "payload_encoding, payload, payload_sha256, payload_bytes, shelf_evidence_indexed) "
            "VALUES('id-only-pool-run', 2, 'complete', '2026-10-02T00:00:00Z', 'zlib-json', ?, ?, ?, 0)",
            (pool_comp, pool_sha, pool_len),
        )

        # Purging by ISBN (with completely different edition title/author) matches live candidate 801
        # and purges the unindexed id-only batch, exposure run, and pool run without touching unkeyed-legacy-batch!
        purged_id_only = purge_recommendation_evidence(
            con,
            shelf_items=[
                {
                    "title": "Foreign Edition Title",
                    "author": "Translated Author",
                    "isbn": "9780062316097",
                }
            ],
        )
        assert purged_id_only["scoring_batches_removed"] == 1
        assert purged_id_only["runs_removed"] == 2
        assert con.execute("SELECT 1 FROM scoring_batches WHERE id='id-only-unindexed-batch'").fetchone() is None
        assert con.execute("SELECT 1 FROM recommendation_runs WHERE id='id-only-exp-run'").fetchone() is not None
        assert con.execute("SELECT 1 FROM recommendation_evidence_exposures WHERE run_id='id-only-exp-run'").fetchone() is None
        assert con.execute("SELECT 1 FROM recommendation_runs WHERE id='id-only-pool-run'").fetchone() is not None
        assert con.execute("SELECT 1 FROM recommendation_run_evidence WHERE run_id='id-only-pool-run'").fetchone() is None
        assert con.execute("SELECT 1 FROM scoring_batches WHERE id='unkeyed-legacy-batch'").fetchone() is not None

        # Finally verify read_ids pre-promotion purge via live candidates 'candidate' key propagation
        # when the early batch snapshot only knew an old unverified title/author before work_id enrichment!
        early_comp, early_sha, early_len = _zlib_json(
            {
                "input_selection": {"to_read_candidate_ids": [801]},
                "candidate_inputs": [{"id": 801, "title": "Working Draft Title", "author": "Pen Name"}],
            }
        )
        con.execute(
            "INSERT INTO scoring_batches(id, schema_version, capture_status, captured_at, "
            "payload_encoding, payload, payload_sha256, payload_bytes, shelf_evidence_indexed) "
            "VALUES('pre-enrichment-batch', 2, 'complete', '2026-10-03T00:00:00Z', 'zlib-json', ?, ?, ?, 0)",
            (early_comp, early_sha, early_len),
        )
        backfill_shelf_evidence_matches(con)
        read_id = int(
            con.execute(
                "INSERT INTO reads(title, author, rating, openlibrary_work_id, source) "
                "VALUES('Canonical Work Title', 'Real Author', 5, '/works/OL801W', 'manual')"
            ).lastrowid
        )
        purged_read = purge_recommendation_evidence(con, read_ids=[read_id])
        assert purged_read["scoring_batches_removed"] == 1
        assert con.execute("SELECT 1 FROM scoring_batches WHERE id='pre-enrichment-batch'").fetchone() is None


def test_score_all_avoids_duplicate_reads_scan_and_coordinates_archive_and_quota_reuse(
    database, monkeypatch
):
    import ast
    import afterword_engine.decision_evidence as decision_evidence_module
    import afterword_engine.scoring_evidence as scoring_evidence_module
    from afterword_engine import database as database_module

    scoring_src = Path(scoring_evidence_module.__file__).read_text(encoding="utf-8")
    scoring_tree = ast.parse(scoring_src)
    imported_from_decision = {
        alias.name
        for node in ast.walk(scoring_tree)
        if isinstance(node, ast.ImportFrom) and node.module == "decision_evidence"
        for alias in node.names
    }
    assert imported_from_decision == set()
    assert "MAX_SCORING_FIELD_BYTES" not in scoring_src
    assert "counted_new_hashes" not in scoring_src

    rated_id, unrated_id, _excluded_id, eligible_id = _create_production_shape(database)
    with transaction() as con:
        rated_row = dict(
            con.execute("SELECT * FROM reads WHERE id=?", (rated_id,)).fetchone()
        )
        con.execute(
            "INSERT INTO read_metadata(read_id,verified_work_id,identity_provider,"
            "identity_provider_id,identity_hash) VALUES(?,?,?,?,?)",
            (
                rated_id,
                "/works/OL999W",
                "openlibrary",
                "/works/OL999W",
                read_metadata_identity_hash(rated_row),
            ),
        )

    executed_rows_sql: list[str] = []
    real_rows = database_module.rows

    def _spy_rows(sql: str, params=()):
        executed_rows_sql.append(" ".join(sql.split()))
        return real_rows(sql, params)

    monkeypatch.setattr("afterword_engine.scoring.rows", _spy_rows)
    assert asyncio.run(score_all(embedder=_CachedEmbedder())) == 1

    reads_table_queries = [
        sql for sql in executed_rows_sql if "FROM reads" in sql
    ]
    assert reads_table_queries == ["SELECT * FROM reads ORDER BY id"]

    with connect() as con:
        batch_id = con.execute(
            "SELECT score_batch_id FROM candidates WHERE id=?", (eligible_id,)
        ).fetchone()[0]
        archived = load_scoring_batch(con, batch_id)["decision"]
        # attach_publication_years mutates rated_reads copies without mutating read_history.
        rated_by_id = {int(r["id"]): r for r in archived["rated_read_inputs"]}
        history_by_id = {int(r["id"]): r for r in archived["read_history"]}
        assert rated_by_id[rated_id].get("publication_work_id") == "/works/OL999W"
        assert "first_publication_year" in rated_by_id[rated_id]
        assert "publication_work_id" not in history_by_id[rated_id]
        assert "first_publication_year" not in history_by_id[rated_id]
        assert "first_publication_year" not in history_by_id[unrated_id]

    # Verify persist_scoring_batch queries recommendation_evidence_budget once via
    # rotate_recommendation_evidence_if_needed and reuses used_bytes_after (both below
    # and above the 80% high watermark), with zero pre-rotation vector queries.
    with connect() as con:
        all_reads = [dict(r) for r in con.execute("SELECT * FROM reads ORDER BY id").fetchall()]
        rated_reads = [dict(r) for r in all_reads if r["id"] == rated_id]
        cand = _served_candidate(con, eligible_id)
        read_vec = np.asarray([0.8, 0.2, 0.1], dtype=np.float32)
        cand_vec = np.asarray([0.7, 0.4, 0.2], dtype=np.float32)
        ranked = rank_candidates(rated_reads, [read_vec], [cand], [cand_vec])
        ev_1 = build_scoring_batch_evidence(
            con,
            captured_at="2026-10-01T00:00:00+00:00",
            read_history=all_reads,
            rated_reads=rated_reads,
            candidates=[cand],
            ranked=ranked,
            read_vectors=[read_vec],
            candidate_vectors={eligible_id: cand_vec},
            backend="local",
            model="test-model",
            scoring_batch_size=SCORING_BATCH_SIZE,
        )
        ev_2 = build_scoring_batch_evidence(
            con,
            captured_at="2026-10-02T00:00:00+00:00",
            read_history=all_reads,
            rated_reads=rated_reads,
            candidates=[cand],
            ranked=ranked,
            read_vectors=[read_vec],
            candidate_vectors={eligible_id: cand_vec},
            backend="local",
            model="test-model",
            scoring_batch_size=SCORING_BATCH_SIZE,
        )

    events: list[str] = []
    real_rotate = decision_evidence_module.rotate_recommendation_evidence_if_needed

    def _spy_rotate(con, **kwargs):
        events.append("rotate")
        return real_rotate(con, **kwargs)

    monkeypatch.setattr(
        decision_evidence_module,
        "rotate_recommendation_evidence_if_needed",
        _spy_rotate,
    )

    with transaction() as con:
        purge_recommendation_evidence(con, clear_all_evidence=True)
        decision_evidence_module.set_evidence_rotation_enabled(True, connection=con)
        traced_below: list[str] = []
        con.set_trace_callback(traced_below.append)
        try:
            events.clear()
            assert (
                scoring_evidence_module.persist_scoring_batch(
                    con, batch_id="quota-reuse-old", evidence=ev_1
                )
                == "complete"
            )
        finally:
            con.set_trace_callback(None)

        budget_selects_below = [
            sql
            for sql in traced_below
            if "SELECT used_bytes FROM recommendation_evidence_budget WHERE id=1" in sql
        ]
        rotation_setting_selects_below = [
            sql for sql in traced_below if "evidence_rotation_enabled" in sql
        ]
        assert len(budget_selects_below) == 1
        assert rotation_setting_selects_below == []
        assert events == ["rotate"]

        # Unlink candidates from quota-reuse-old and tighten quota so batch 2 triggers
        # watermark rotation, evicts quota-reuse-old, and reuses rotation["used_bytes_after"].
        con.execute("UPDATE candidates SET score_batch_id=NULL")
        single_batch_bytes = int(
            con.execute(
                "SELECT used_bytes FROM recommendation_evidence_budget WHERE id=1"
            ).fetchone()[0]
        )
        tight_quota = int(single_batch_bytes * 1.4)
        monkeypatch.setattr(
            decision_evidence_module, "MAX_STORED_EVIDENCE_BYTES", tight_quota
        )
        traced_above: list[str] = []
        con.set_trace_callback(traced_above.append)
        try:
            assert (
                scoring_evidence_module.persist_scoring_batch(
                    con, batch_id="quota-reuse-new", evidence=ev_2
                )
                == "complete"
            )
        finally:
            con.set_trace_callback(None)

        assert (
            con.execute(
                "SELECT 1 FROM scoring_batches WHERE id='quota-reuse-old'"
            ).fetchone()
            is None
        )
        assert (
            con.execute(
                "SELECT 1 FROM scoring_batches WHERE id='quota-reuse-new'"
            ).fetchone()
            is not None
        )
        # Only rotate_recommendation_evidence_if_needed queried recommendation_evidence_budget;
        # persist_scoring_batch did not issue a trailing SELECT used_bytes after the IN recount.
        vec_recount_idx = next(
            idx
            for idx, sql in enumerate(traced_above)
            if "SELECT artifact_hash FROM recommendation_evidence_vectors WHERE artifact_hash IN ("
            in sql
        )
        trailing_budget_selects = [
            sql
            for sql in traced_above[vec_recount_idx:]
            if "SELECT used_bytes FROM recommendation_evidence_budget WHERE id=1" in sql
        ]
        assert trailing_budget_selects == []

        # Active candidate link retains quota-reuse-new across rotation, and a 500-byte
        # dynamic quota monkeypatch skips even the incomplete marker ("unavailable").
        con.execute(
            "UPDATE candidates SET score_batch_id='quota-reuse-new' WHERE id=?",
            (eligible_id,),
        )
        monkeypatch.setattr(decision_evidence_module, "MAX_STORED_EVIDENCE_BYTES", 500)
        assert (
            scoring_evidence_module.persist_scoring_batch(
                con, batch_id="quota-too-small", evidence=ev_2
            )
            == "unavailable"
        )


def test_scoring_batch_byte_for_byte_archive_parity(database):
    import hashlib
    from afterword_engine import scoring_evidence as scoring_evidence_module
    from afterword_engine.ingestion import read_identity_rows_with_current_verified_work_ids
    from afterword_engine.publication_year_metadata import attach_publication_years

    rated_id, unrated_id, _excluded_id, eligible_id = _create_production_shape(database)
    with transaction() as con:
        boosted_id = _candidate(con, "Parity Boosted Candidate", "B. Author")
        fresh_cand_id = _candidate(con, "Parity Fresh Candidate", "F. Author")
        con.execute(
            "UPDATE candidate_quality SET isbn13='9780316769488' WHERE candidate_id=?",
            (boosted_id,),
        )
        _store_vector(
            con,
            "candidate",
            boosted_id,
            _served_candidate(con, boosted_id),
            [0.75, 0.35, 0.15],
        )
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf,title,author,isbn,added_at) "
            "VALUES('to-read','Parity Boosted Candidate','B. Author','9780316769488','2026-09-10')"
        )
        rated_row = dict(
            con.execute("SELECT * FROM reads WHERE id=?", (rated_id,)).fetchone()
        )
        unrated_row = dict(
            con.execute("SELECT * FROM reads WHERE id=?", (unrated_id,)).fetchone()
        )
        con.executemany(
            "INSERT INTO read_metadata(read_id,verified_work_id,identity_provider,"
            "identity_provider_id,identity_hash) VALUES(?,?,?,?,?)",
            [
                (
                    rated_id,
                    "/works/OL777W",
                    "openlibrary",
                    "/works/OL777W",
                    read_metadata_identity_hash(rated_row),
                ),
                (
                    unrated_id,
                    "/works/OL888W",
                    "openlibrary",
                    "/works/OL888W",
                    read_metadata_identity_hash(unrated_row),
                ),
            ],
        )

    class _FixedEmbedder:
        name = "local"
        model = "test-model"

        async def embed(self, texts):
            return [[0.6, 0.5, 0.2] for _ in texts]

    assert asyncio.run(score_all(embedder=_FixedEmbedder())) == 3

    with connect() as con:
        batch_id = con.execute(
            "SELECT score_batch_id FROM candidates WHERE id=?", (eligible_id,)
        ).fetchone()[0]
        batch_row = con.execute(
            "SELECT * FROM scoring_batches WHERE id=?", (batch_id,)
        ).fetchone()
        loaded = load_scoring_batch(con, batch_id)

        # Reconstruct expected archive independently from SQLite tables using main's
        # unoptimized two-query + per-entity hash + json.dumps formula.
        ref_read_history = [
            dict(r) for r in con.execute("SELECT * FROM reads ORDER BY id").fetchall()
        ]
        ref_rated_reads = [
            dict(r)
            for r in con.execute(
                "SELECT * FROM reads WHERE rating BETWEEN 1 AND 5 ORDER BY id"
            ).fetchall()
        ]
        ref_meta_rows = [
            dict(r)
            for r in con.execute(
                "SELECT read_id,verified_work_id,identity_provider,identity_provider_id,identity_hash "
                "FROM read_metadata WHERE verified_work_id!=''"
            ).fetchall()
        ]
        ref_identity_rows = read_identity_rows_with_current_verified_work_ids(
            ref_read_history, ref_meta_rows
        )
        archived_dec = loaded["decision"]
        cand_ids_in_order = [int(item["id"]) for item in archived_dec["candidate_inputs"]]
        ref_candidates = []
        for cid in cand_ids_in_order:
            row = dict(
                con.execute(
                    "SELECT c.*, s.name source_name, COALESCE(s.weight, 1.0) source_weight, "
                    "q.openlibrary_work_id quality_openlibrary_work_id, "
                    "q.work_id quality_work_id, q.provider quality_provider, "
                    "q.provider_id AS quality_provider_id, q.isbn13 quality_isbn13, "
                    "q.isbn10 quality_isbn10, COALESCE(q.isbn_verified, 0) quality_isbn_verified, "
                    "q.quality_status quality_status, q.audit_version quality_audit_version, "
                    "COALESCE(q.flags_json, '[]') AS flags_json, "
                    "CASE WHEN q.quality_score>0 THEN q.quality_score "
                    "WHEN q.quality_status='accepted' THEN 0.85 ELSE 0 END AS catalog_confidence "
                    "FROM candidates c LEFT JOIN sources s ON s.id=c.source_id "
                    "JOIN candidate_quality q ON q.candidate_id=c.id WHERE c.id=?",
                    (cid,),
                ).fetchone()
            )
            # Before score_all updated status/score/score_batch_id, candidate inputs had pre-update fields.
            row["status"] = "new"
            row["score"] = 0.0
            row["score_batch_id"] = None
            ref_candidates.append(row)
        attach_publication_years(con, ref_rated_reads, ref_candidates)

        def _plain_proj(row, fields):
            out = {}
            for f in fields:
                if f in row:
                    val = row[f].item() if isinstance(row[f], np.generic) else row[f]
                    out[f] = val
            return out

        emb_rows = {
            (str(r["entity_type"]), int(r["entity_id"])): (
                bytes(r["vector"]),
                str(r["content_hash"] or ""),
                int(r["dimensions"] or 0),
            )
            for r in con.execute(
                "SELECT entity_type,entity_id,vector,content_hash,dimensions "
                "FROM embeddings WHERE backend='local' AND model='test-model'"
            ).fetchall()
        }
        spec_bytes = json.dumps(
            {
                "backend": "local",
                "model": "test-model",
                "dimensions": 3,
                "encoding": "float32-le",
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
        ref_vectors = []
        expected_vec_blobs = {}
        for etype, item in [
            *(("read", r) for r in ref_rated_reads),
            *(("candidate", c) for c in ref_candidates),
        ]:
            eid = int(item["id"])
            raw_vec, stored_h, stored_d = emb_rows[(etype, eid)]
            src_h = content_hash(document(dict(item)))
            art_h = hashlib.sha256(spec_bytes + b"\0" + raw_vec).hexdigest()
            vec_h = hashlib.sha256(raw_vec).hexdigest()
            expected_vec_blobs[art_h] = raw_vec
            ref_vectors.append(
                {
                    "entity_type": etype,
                    "entity_id": eid,
                    "backend": "local",
                    "model": "test-model",
                    "dimensions": 3,
                    "encoding": "float32-le",
                    "source_content_hash": src_h,
                    "stored_cache_content_hash": stored_h,
                    "source_hash_status": "cache_match" if stored_h == src_h else "cache_mismatch",
                    "stored_cache_dimensions": stored_d,
                    "artifact_hash": art_h,
                    "vector_sha256": vec_h,
                    "dimension_status": "cache_match" if stored_d == 3 else "cache_mismatch",
                }
            )

        ref_payload = {
            "schema_version": 2,
            "capture_status": "complete",
            "captured_at": str(batch_row["captured_at"]),
            "policy": archived_dec["policy"],
            "input_selection": {
                "rated_read_ids": [int(r["id"]) for r in ref_rated_reads],
                "candidate_filter": (
                    "active_new_or_recommended_accepted_enabled_not_in_any_read_identity_or_"
                    "current_verified_openlibrary_read_work_id"
                ),
                "candidate_count": 3,
                "to_read_candidate_ids": [int(boosted_id)],
                "to_read_candidate_sources": {str(boosted_id): ["goodreads"]},
            },
            "read_history": [
                _plain_proj(r, scoring_evidence_module.READ_FIELDS)
                for r in ref_read_history
            ],
            "read_identity_projection": [
                _plain_proj(r, scoring_evidence_module.IDENTITY_READ_FIELDS)
                for r in ref_identity_rows
            ],
            "rated_read_inputs": [
                _plain_proj(r, scoring_evidence_module.READ_FIELDS)
                for r in ref_rated_reads
            ],
            "candidate_inputs": [
                _plain_proj(c, scoring_evidence_module.CANDIDATE_FIELDS)
                for c in ref_candidates
            ],
            "candidate_outputs": archived_dec["candidate_outputs"],
            "vectors": ref_vectors,
        }
        expected_raw_json = json.dumps(
            ref_payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
        expected_packed = zlib.compress(expected_raw_json, level=1)

        assert zlib.decompress(bytes(batch_row["payload"])) == expected_raw_json
        assert bytes(batch_row["payload"]) == expected_packed
        assert int(batch_row["payload_bytes"]) == len(expected_raw_json)
        assert str(batch_row["payload_sha256"]) == hashlib.sha256(expected_raw_json).hexdigest()

        stored_vecs = {
            str(r["artifact_hash"]): bytes(r["vector"])
            for r in con.execute(
                "SELECT artifact_hash, vector FROM recommendation_evidence_vectors"
            ).fetchall()
        }
        assert stored_vecs == expected_vec_blobs
        assert {int(fresh_cand_id), int(boosted_id), int(eligible_id)} == set(cand_ids_in_order)
        assert verify_scoring_batch_replay(loaded)["matches_archived"] is True


def test_persist_scoring_batch_revalidates_mutated_and_caller_provided_snapshots(
    database, monkeypatch, caplog
):
    import copy
    import logging
    from afterword_engine import scoring_evidence as scoring_evidence_module

    rated_id, _unrated_id, _excluded_id, eligible_id = _create_production_shape(database)
    with connect() as con:
        raw_reads = [
            dict(r) for r in con.execute("SELECT * FROM reads ORDER BY id").fetchall()
        ]
        rated_reads = [dict(r) for r in raw_reads if r["id"] == rated_id]
        cand = _served_candidate(con, eligible_id)
        read_vec = np.asarray([0.8, 0.2, 0.1], dtype=np.float32)
        cand_vec = np.asarray([0.7, 0.4, 0.2], dtype=np.float32)
        ranked = rank_candidates(rated_reads, [read_vec], [cand], [cand_vec])

        def _fresh_ev():
            return build_scoring_batch_evidence(
                con,
                captured_at="2026-11-01T00:00:00+00:00",
                read_history=raw_reads,
                rated_reads=rated_reads,
                candidates=[cand],
                ranked=ranked,
                read_vectors=[read_vec],
                candidate_vectors={eligible_id: cand_vec},
                backend="local",
                model="test-model",
                scoring_batch_size=SCORING_BATCH_SIZE,
            )

        clean_ev = _fresh_ev()

        # Construct a plain caller-provided snapshot dict (no _raw_json, no _raw_json_state,
        # raw SQLite columns like `source` / `normalized_key` + numpy scalar values).
        caller_ev = {
            key: copy.deepcopy(dict(val) if isinstance(val, dict) else list(val) if isinstance(val, list) else val)
            for key, val in clean_ev.items()
            if not key.startswith("_")
        }
        caller_ev["read_history"] = [
            {**dict(r), "source": "raw_db_column", "id": np.int64(r["id"])}
            for r in raw_reads
        ]
        caller_ev["rated_read_inputs"] = [
            {**dict(r), "rating": np.float32(r["rating"]), "source": "raw_db_column"}
            for r in rated_reads
        ]
        caller_ev["candidate_inputs"] = [
            {
                **dict(cand),
                "normalized_key": "should-be-projected-away",
                "api_key": "must-never-persist",
                "source_weight": np.float32(cand["source_weight"]),
            }
        ]
        caller_ev["_vector_artifacts"] = [dict(item) for item in clean_ev["_vector_artifacts"]]
        caller_ev["_candidate_descriptors"] = [
            dict(item) for item in clean_ev["_candidate_descriptors"]
        ]

        bad_cases: list[tuple[str, dict, str]] = []

        # 1) Oversized string mutated into candidate_inputs
        ev_oversized = _fresh_ev()
        ev_oversized["candidate_inputs"][0]["description"] = "x" * (24 * 1024 + 5)
        bad_cases.append(("mut-oversized", ev_oversized, "field_limit_exceeded"))

        # 2) Non-finite float mutated into read_history
        ev_nan_read = _fresh_ev()
        ev_nan_read["read_history"][0]["rating"] = float("nan")
        bad_cases.append(("mut-nan-read", ev_nan_read, "non_finite_value"))

        # 3a) Non-finite float mutated into candidate_outputs
        ev_inf_out = _fresh_ev()
        ev_inf_out["candidate_outputs"][0]["base_score"] = float("inf")
        bad_cases.append(("mut-inf-output", ev_inf_out, "non_finite_value"))

        # 3b) Non-numeric base_score mutated into candidate_outputs
        ev_bad_out = _fresh_ev()
        ev_bad_out["candidate_outputs"][0]["base_score"] = "not-a-float"
        bad_cases.append(("mut-bad-output", ev_bad_out, "invalid_candidate_output"))

        # 4) Mutated candidate description diverges from _candidate_descriptors input_content_hash
        ev_stale_cand_hash = _fresh_ev()
        ev_stale_cand_hash["candidate_inputs"][0]["description"] = "Tampered after build."
        bad_cases.append(("mut-cand-desc", ev_stale_cand_hash, "invalid_candidate_manifest"))

        # 5) Mutated candidate title diverges from _candidate_descriptors identity_hash
        ev_stale_id_hash = _fresh_ev()
        ev_stale_id_hash["candidate_inputs"][0]["title"] = "Tampered Title"
        bad_cases.append(("mut-cand-title", ev_stale_id_hash, "invalid_candidate_manifest"))

        # 6) Mutated candidate output score diverges from _candidate_descriptors score
        ev_score_mismatch = _fresh_ev()
        ev_score_mismatch["candidate_outputs"][0]["score"] = round(
            float(ev_score_mismatch["candidate_outputs"][0]["score"]) - 3.5, 1
        )
        bad_cases.append(("mut-cand-score", ev_score_mismatch, "invalid_candidate_manifest"))

        # 7) Mutated rated_read_inputs description diverges from vectors source_content_hash
        ev_read_tamper = _fresh_ev()
        ev_read_tamper["rated_read_inputs"][0]["description"] = "Tampered read text."
        bad_cases.append(("mut-read-desc", ev_read_tamper, "invalid_read_manifest"))

        # 8) Mismatched read_identity_projection vs read_history IDs
        ev_id_proj = _fresh_ev()
        ev_id_proj["read_identity_projection"].pop()
        bad_cases.append(("mut-id-proj", ev_id_proj, "invalid_read_manifest"))

        # 9) Tampered vectors manifest artifact_hash while _vector_artifacts is intact
        ev_manifest_hash = _fresh_ev()
        ev_manifest_hash["vectors"][0]["artifact_hash"] = "0" * 64
        bad_cases.append(("mut-vec-manifest-hash", ev_manifest_hash, "invalid_vector_checksum"))

        # 10) Caller-provided NaN float32 vector bytes even with matching SHA-256 digests
        ev_nan_vec = _fresh_ev()
        nan_bytes = np.asarray([np.nan, 0.2, 0.1], dtype="<f4").tobytes()
        nan_art_hash, nan_vec_sha = scoring_evidence_module._compute_vector_digests(
            "local", "test-model", 3, nan_bytes
        )
        ev_nan_vec["_vector_artifacts"][0]["vector_bytes"] = nan_bytes
        ev_nan_vec["_vector_artifacts"][0]["artifact_hash"] = nan_art_hash
        ev_nan_vec["_vector_artifacts"][0]["vector_sha256"] = nan_vec_sha
        ev_nan_vec["vectors"][0]["artifact_hash"] = nan_art_hash
        ev_nan_vec["vectors"][0]["vector_sha256"] = nan_vec_sha
        bad_cases.append(("caller-nan-vec", ev_nan_vec, "invalid_vector_artifact"))

        # 11) Duplicate vector entity identity in _vector_artifacts
        ev_dup_vec = _fresh_ev()
        ev_dup_vec["_vector_artifacts"].append(dict(ev_dup_vec["_vector_artifacts"][0]))
        bad_cases.append(("caller-dup-vec", ev_dup_vec, "duplicate_vector_identity"))

        ev_non_mapping_vec = {**_fresh_ev(), "_vector_artifacts": [None]}

    digest_calls: list[tuple[str, str, int]] = []
    real_digests = scoring_evidence_module._compute_vector_digests

    def _spy_digests(backend: str, model: str, dimensions: int, raw: bytes, **kwargs):
        digest_calls.append((backend, model, dimensions))
        return real_digests(backend, model, dimensions, raw, **kwargs)

    monkeypatch.setattr(scoring_evidence_module, "_compute_vector_digests", _spy_digests)

    with transaction() as con:
        # Clean snapshot skips vector digest recomputation during persist.
        digest_calls.clear()
        assert (
            scoring_evidence_module.persist_scoring_batch(
                con, batch_id="reval-clean", evidence=clean_ev
            )
            == "complete"
        )
        assert digest_calls == []

        # Caller-provided plain dict snapshot recomputes vector digests, projects away extra keys,
        # and persists byte-identical canonical JSON.
        digest_calls.clear()
        assert (
            scoring_evidence_module.persist_scoring_batch(
                con, batch_id="reval-caller", evidence=caller_ev
            )
            == "complete"
        )
        assert len(digest_calls) == 2

        for batch_id, bad_ev, _expected_reason in bad_cases:
            assert (
                scoring_evidence_module.persist_scoring_batch(
                    con, batch_id=batch_id, evidence=bad_ev
                )
                == "incomplete"
            )

        caplog.clear()
        with caplog.at_level(logging.WARNING, logger="afterword_engine.scoring_evidence"):
            assert (
                scoring_evidence_module.persist_scoring_batch(
                    con, batch_id="reval-non-mapping-vec", evidence=ev_non_mapping_vec
                )
                == "incomplete"
            )
        assert any(
            "Scoring batch evidence validation failed" in rec.message
            for rec in caplog.records
        )

    with connect() as con:
        clean_blob = con.execute(
            "SELECT payload, payload_sha256 FROM scoring_batches WHERE id='reval-clean'"
        ).fetchone()
        caller_blob = con.execute(
            "SELECT payload, payload_sha256 FROM scoring_batches WHERE id='reval-caller'"
        ).fetchone()
        assert bytes(caller_blob["payload"]) == bytes(clean_blob["payload"])
        assert str(caller_blob["payload_sha256"]) == str(clean_blob["payload_sha256"])
        caller_json = zlib.decompress(bytes(caller_blob["payload"])).decode("utf-8")
        assert "should-be-projected-away" not in caller_json
        assert "must-never-persist" not in caller_json
        assert "raw_db_column" not in caller_json
        loaded_caller = load_scoring_batch(con, "reval-caller")
        assert verify_scoring_batch_replay(loaded_caller)["matches_archived"] is True

        for batch_id, _bad_ev, expected_reason in [
            *bad_cases,
            ("reval-non-mapping-vec", ev_non_mapping_vec, "validation_failed"),
        ]:
            row = con.execute(
                "SELECT capture_status, reason, payload FROM scoring_batches WHERE id=?",
                (batch_id,),
            ).fetchone()
            assert row["capture_status"] == "incomplete", batch_id
            assert row["reason"] == expected_reason, (batch_id, row["reason"])
            assert row["payload"] is None
            assert (
                con.execute(
                    "SELECT COUNT(*) FROM scoring_batch_vectors WHERE batch_id=?",
                    (batch_id,),
                ).fetchone()[0]
                == 0
            )
            assert (
                con.execute(
                    "SELECT COUNT(*) FROM scoring_batch_candidates WHERE batch_id=?",
                    (batch_id,),
                ).fetchone()[0]
                == 0
            )
            assert (
                con.execute(
                    "SELECT COUNT(*) FROM scoring_batch_reads WHERE batch_id=?",
                    (batch_id,),
                ).fetchone()[0]
                == 0
            )


def test_multi_tracker_to_read_explanations_replay_and_evidence_purge(database) -> None:
    import hashlib

    from afterword_engine.main import tracked_recommendations
    from afterword_engine.scoring import GOODREADS_TO_READ_EXPLANATION

    _rated_id, _unrated_id, _excluded_id, eligible_id = _create_production_shape(database)
    candidate_ids: dict[str, int] = {}

    with transaction() as con:
        candidate_specs = [
            ("sg", "SG Solo Book", "Author SG"),
            ("bw", "BW Solo Book", "Author BW"),
            ("cl", "Calibre Solo Book", "Author CL"),
            ("ol", "OL Solo Book", "Author OL"),
            ("or", "OR Solo Book", "Author OR"),
            ("lt", "LT Solo Book", "Author LT"),
            ("dual", "Dual Shelf Book", "Author Dual"),
            ("triple", "Triple Shelf Book", "Author Triple"),
            ("dnf", "DNF Suppressed Book", "Author DNF"),
        ]
        for key, title, author in candidate_specs:
            cid = _candidate(con, title, author)
            candidate_ids[key] = cid
            served = _served_candidate(con, cid)
            _store_vector(con, "candidate", cid, served, [0.75, 0.35, 0.15])
        con.executemany(
            "INSERT INTO goodreads_shelf_items(shelf, source, title, author) VALUES(?, ?, ?, ?)",
            [
                ("to-read", "storygraph_csv", "SG Solo Book", "Author SG"),
                ("to-read", "bookwyrm_csv", "BW Solo Book", "Author BW"),
                ("to-read", "calibre_csv", "Calibre Solo Book", "Author CL"),
                ("to-read", "openlibrary_csv", "OL Solo Book", "Author OL"),
                ("to-read", "openreads_csv", "OR Solo Book", "Author OR"),
                ("to-read", "librarything_tsv", "LT Solo Book", "Author LT"),
                ("to-read", "storygraph_csv", "Dual Shelf Book", "Author Dual"),
                ("to-read", "goodreads_csv", "Dual Shelf Book", "Author Dual"),
                ("to-read", "bookwyrm_csv", "Triple Shelf Book", "Author Triple"),
                ("to-read", "goodreads_rss", "Triple Shelf Book", "Author Triple"),
                ("to-read", "storygraph_csv", "Triple Shelf Book", "Author Triple"),
                ("did-not-finish", "storygraph_csv", "DNF Suppressed Book", "Author DNF"),
            ],
        )

    assert asyncio.run(score_all(embedder=_CachedEmbedder())) == 10

    expected_explanations = {
        candidate_ids["sg"]: "On your StoryGraph to-read shelf",
        candidate_ids["bw"]: "On your BookWyrm to-read shelf",
        candidate_ids["cl"]: "On your Calibre to-read shelf",
        candidate_ids["ol"]: "On your Open Library to-read shelf",
        candidate_ids["or"]: "On your OpenReads to-read shelf",
        candidate_ids["lt"]: "On your LibraryThing to-read shelf",
        candidate_ids["dual"]: "On your Goodreads and StoryGraph to-read shelves",
        candidate_ids["triple"]: "On your Goodreads, StoryGraph, and BookWyrm to-read shelves",
    }

    with connect() as con:
        dnf_status = con.execute(
            "SELECT status FROM candidates WHERE id=?", (candidate_ids["dnf"],)
        ).fetchone()[0]
        assert dnf_status == "hidden"

        batch_id = con.execute(
            "SELECT score_batch_id FROM candidates WHERE id=?", (candidate_ids["sg"],)
        ).fetchone()[0]
        archived = load_scoring_batch(con, batch_id)
        assert archived["capture_status"] == "complete"
        decision = archived["decision"]
        assert decision["input_selection"]["to_read_candidate_sources"] == {
            str(candidate_ids["sg"]): ["storygraph"],
            str(candidate_ids["bw"]): ["bookwyrm"],
            str(candidate_ids["cl"]): ["calibre"],
            str(candidate_ids["ol"]): ["openlibrary"],
            str(candidate_ids["or"]): ["openreads"],
            str(candidate_ids["lt"]): ["librarything"],
            str(candidate_ids["dual"]): ["goodreads", "storygraph"],
            str(candidate_ids["triple"]): ["goodreads", "storygraph", "bookwyrm"],
        }
        outputs_by_id = {
            int(item["candidate_id"]): item for item in decision["candidate_outputs"]
        }
        assert candidate_ids["dnf"] not in outputs_by_id
        assert outputs_by_id[eligible_id]["on_goodreads_to_read"] is False
        for cid, expected_reason in expected_explanations.items():
            assert outputs_by_id[cid]["on_goodreads_to_read"] is True
            assert outputs_by_id[cid]["shelf_boost"] > 0
            assert outputs_by_id[cid]["explanation"][0] == expected_reason

        replayed = replay_scoring_batch(archived)
        assert replayed["verification"]["matches_archived"] is True
        assert verify_scoring_batch_replay(archived)["matches_archived"] is True

        # Verify #411-style split ID lists replay and invalid provider rejection in load_scoring_batch.
        split_decision = json.loads(json.dumps(decision, default=lambda v: list(v) if isinstance(v, bytes) else str(v)))
        split_decision["vectors"] = decision["vectors"]
        split_decision["input_selection"].pop("to_read_candidate_sources", None)
        split_decision["input_selection"]["to_read_candidate_ids"] = [
            candidate_ids["sg"],
            candidate_ids["dual"],
        ]
        split_decision["input_selection"]["goodreads_to_read_candidate_ids"] = [
            candidate_ids["dual"],
        ]
        split_decision["input_selection"]["storygraph_to_read_candidate_ids"] = [
            candidate_ids["sg"],
            candidate_ids["dual"],
        ]
        for out_item in split_decision["candidate_outputs"]:
            if int(out_item["candidate_id"]) not in (
                candidate_ids["sg"],
                candidate_ids["dual"],
            ):
                out_item["on_goodreads_to_read"] = False
                out_item["score"] = out_item["base_score"]
                out_item["shelf_boost"] = 0.0
                out_item["explanation"] = [
                    r for r in out_item["explanation"] if "to-read shelf" not in r and "to-read shelves" not in r
                ]
        split_replayed = replay_scoring_batch(split_decision)
        assert split_replayed["verification"]["matches_archived"] is True

        compat_payload = json.loads(
            zlib.decompress(
                con.execute(
                    "SELECT payload FROM scoring_batches WHERE id=?", (batch_id,)
                ).fetchone()[0]
            ).decode("utf-8")
        )
        legacy_v2_payload = json.loads(json.dumps(compat_payload))
        legacy_v2_payload["input_selection"].pop("to_read_candidate_sources", None)
        legacy_v2_payload["input_selection"].pop("goodreads_to_read_candidate_ids", None)
        legacy_v2_payload["input_selection"].pop("storygraph_to_read_candidate_ids", None)
        legacy_v2_payload["input_selection"]["to_read_candidate_ids"] = [
            candidate_ids["sg"]
        ]
        for out_item in legacy_v2_payload["candidate_outputs"]:
            if int(out_item["candidate_id"]) == candidate_ids["sg"]:
                out_item["explanation"][0] = GOODREADS_TO_READ_EXPLANATION
            else:
                out_item["on_goodreads_to_read"] = False
                out_item["score"] = out_item["base_score"]
                out_item["shelf_boost"] = 0.0
                out_item["explanation"] = [
                    r
                    for r in out_item["explanation"]
                    if "to-read shelf" not in r and "to-read shelves" not in r
                ]
        legacy_v2_raw = json.dumps(legacy_v2_payload).encode("utf-8")
        orig_batch_meta = con.execute(
            "SELECT read_count, candidate_count, vector_count FROM scoring_batches WHERE id=?",
            (batch_id,),
        ).fetchone()
        con.execute(
            "INSERT INTO scoring_batches("
            "id, captured_at, schema_version, capture_status, read_count, candidate_count, vector_count, "
            "payload_encoding, payload_bytes, payload_sha256, payload"
            ") VALUES('legacy-v2-no-labels', '2026-03-01T00:00:00+00:00', 2, 'complete', ?, ?, ?, "
            "'zlib-json', ?, ?, ?)",
            (
                int(orig_batch_meta["read_count"]),
                int(orig_batch_meta["candidate_count"]),
                int(orig_batch_meta["vector_count"]),
                len(legacy_v2_raw),
                hashlib.sha256(legacy_v2_raw).hexdigest(),
                zlib.compress(legacy_v2_raw),
            ),
        )
        con.execute(
            "INSERT INTO scoring_batch_vectors(batch_id, entity_type, entity_id, artifact_hash) "
            "SELECT 'legacy-v2-no-labels', entity_type, entity_id, artifact_hash "
            "FROM scoring_batch_vectors WHERE batch_id=?",
            (batch_id,),
        )
        legacy_scores_by_id = {
            int(out_item["candidate_id"]): float(out_item["score"])
            for out_item in legacy_v2_payload["candidate_outputs"]
        }
        for cand_link in con.execute(
            "SELECT candidate_id, identity_hash, input_content_hash "
            "FROM scoring_batch_candidates WHERE batch_id=? ORDER BY rowid",
            (batch_id,),
        ).fetchall():
            cid = int(cand_link["candidate_id"])
            con.execute(
                "INSERT INTO scoring_batch_candidates("
                "batch_id, candidate_id, score, identity_hash, input_content_hash"
                ") VALUES('legacy-v2-no-labels', ?, ?, ?, ?)",
                (
                    cid,
                    legacy_scores_by_id[cid],
                    cand_link["identity_hash"],
                    cand_link["input_content_hash"],
                ),
            )
        con.execute(
            "INSERT INTO scoring_batch_reads(batch_id, read_id) "
            "SELECT 'legacy-v2-no-labels', read_id "
            "FROM scoring_batch_reads WHERE batch_id=?",
            (batch_id,),
        )
        loaded_legacy_v2 = load_scoring_batch(con, "legacy-v2-no-labels")
        replayed_legacy_v2 = replay_scoring_batch(loaded_legacy_v2)
        assert replayed_legacy_v2["verification"]["matches_archived"] is True
        con.execute("DELETE FROM scoring_batches WHERE id='legacy-v2-no-labels'")

        bad_payload = json.loads(json.dumps(compat_payload))
        bad_payload["input_selection"]["to_read_candidate_sources"][
            str(candidate_ids["bw"])
        ] = ["unknown_provider"]
        bad_raw = json.dumps(bad_payload).encode("utf-8")
        con.execute(
            "INSERT INTO scoring_batches("
            "id, captured_at, schema_version, capture_status, candidate_count, read_count, "
            "payload_encoding, payload_bytes, payload_sha256, payload"
            ") VALUES('bad-source-batch', '2026-03-01T00:00:00+00:00', 2, 'complete', 10, 2, "
            "'zlib-json', ?, ?, ?)",
            (
                len(bad_raw),
                hashlib.sha256(bad_raw).hexdigest(),
                zlib.compress(bad_raw),
            ),
        )
        with pytest.raises(ValueError, match="shelf match manifest is invalid"):
            load_scoring_batch(con, "bad-source-batch")
        con.execute("DELETE FROM scoring_batches WHERE id='bad-source-batch'")
        con.commit()

        _, served_run_id = tracked_recommendations(
            status="recommended", limit=20, offset=0, connection=con
        )

    # Purging a BookWyrm shelf item removes batches, replay snapshots, and boosted exposures
    # referencing it while keeping the served recommendation run row intact.
    with transaction() as con:
        purged = purge_recommendation_evidence(
            con,
            shelf_items=[{"title": "BW Solo Book", "author": "Author BW"}],
        )
        assert purged["scoring_batches_removed"] >= 1
        assert (
            con.execute(
                "SELECT 1 FROM scoring_batches WHERE id=?", (batch_id,)
            ).fetchone()
            is None
        )
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_runs WHERE id=?", (served_run_id,)
            ).fetchone()
            is not None
        )
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_run_evidence WHERE run_id=?",
                (served_run_id,),
            ).fetchone()
            is None
        )
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_evidence_exposures "
                "WHERE run_id=? AND candidate_id=?",
                (served_run_id, candidate_ids["bw"]),
            ).fetchone()
            is None
        )
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_evidence_exposures "
                "WHERE run_id=? AND candidate_id=?",
                (served_run_id, eligible_id),
            ).fetchone()
            is not None
        )


def test_new_snapshots_persist_quality_verification_and_archive_purges_ignore_unverified_isbns(
    database,
) -> None:
    import hashlib
    from afterword_engine.decision_evidence import load_decision_evidence
    from afterword_engine.main import tracked_recommendations

    _rated_id, _unrated_id, _excluded_id, eligible_id = _create_production_shape(database)
    with transaction() as con:
        unverified_cid = _candidate(
            con,
            "Unverified Catalog Collision",
            "Author Unverified",
        )
        verified_cid = _candidate(
            con,
            "Verified Edition Match",
            "Author Verified",
        )
        work_cid = _candidate(
            con,
            "Work Identity Match",
            "Author Work",
        )
        con.execute(
            "UPDATE candidates SET isbn13='9780000000002', isbn10='0000000000' WHERE id=?",
            (unverified_cid,),
        )
        con.execute(
            "UPDATE candidates SET isbn13='9780000000019', isbn10='0000000019' WHERE id=?",
            (verified_cid,),
        )
        con.execute(
            "UPDATE candidate_quality SET isbn13='9781111111113', isbn10='1111111111', "
            "isbn_verified=0, openlibrary_work_id='/works/OL7001W', "
            "audit_version='candidate-quality-v6' WHERE candidate_id=?",
            (unverified_cid,),
        )
        con.execute(
            "UPDATE candidate_quality SET isbn13='9782222222224', isbn10='2222222222', "
            "isbn_verified=1, openlibrary_work_id='/works/OL7002W', "
            "audit_version='candidate-quality-v6' WHERE candidate_id=?",
            (verified_cid,),
        )
        con.execute(
            "UPDATE candidate_quality SET isbn13='', isbn10='', "
            "isbn_verified=0, openlibrary_work_id='/works/OL7003W', "
            "work_id='gbooks-7003', provider='google_books', "
            "audit_version='candidate-quality-v6' WHERE candidate_id=?",
            (work_cid,),
        )
        for cid, vec in (
            (unverified_cid, [0.79, 0.25, 0.15]),
            (verified_cid, [0.77, 0.28, 0.16]),
            (work_cid, [0.75, 0.30, 0.18]),
        ):
            _store_vector(con, "candidate", cid, _served_candidate(con, cid), vec)
        # Put all three on to-read by exact title/author so their snapshots carry shelf boosts,
        # then test archive matching via ISBN and work ID after deleting the live candidates!
        con.executemany(
            "INSERT INTO goodreads_shelf_items(shelf, source, title, author) VALUES('to-read', 'goodreads_csv', ?, ?)",
            [
                ("Unverified Catalog Collision", "Author Unverified"),
                ("Verified Edition Match", "Author Verified"),
                ("Work Identity Match", "Author Work"),
            ],
        )

    # 1. Score & serve `unverified_cid` alone and verify new snapshot fields in scoring, pool, and exposure rows.
    with transaction() as con:
        con.executemany(
            "UPDATE candidates SET status='rejected' WHERE id=?",
            [(eligible_id,), (verified_cid,), (work_cid,)],
        )
    assert asyncio.run(score_all(embedder=_CachedEmbedder())) == 1
    with connect() as con:
        _, unverified_run_id = tracked_recommendations(
            status="recommended", limit=10, offset=0, connection=con
        )
        unverified_batch_id = con.execute(
            "SELECT score_batch_id FROM candidates WHERE id=?", (unverified_cid,)
        ).fetchone()[0]
        batch_decision = load_scoring_batch(con, unverified_batch_id)["decision"]
        cinput = batch_decision["candidate_inputs"][0]
        assert cinput["quality_isbn_verified"] == 0
        assert cinput["quality_audit_version"] == "candidate-quality-v6"
        assert cinput["quality_openlibrary_work_id"] == "/works/OL7001W"

        run_decision = load_decision_evidence(con, unverified_run_id)["decision"]
        pool_item = run_decision["pools"]["base"][0]
        assert pool_item["quality_isbn_verified"] == 0
        assert pool_item["quality_audit_version"] == "candidate-quality-v6"
        assert pool_item["quality_openlibrary_work_id"] == "/works/OL7001W"
        assert pool_item["isbn13"] == "9780000000002"

        exposure_snap = json.loads(
            con.execute(
                "SELECT candidate_snapshot_json FROM recommendation_evidence_exposures "
                "WHERE run_id=? AND candidate_id=?",
                (unverified_run_id, unverified_cid),
            ).fetchone()[0]
        )
        assert exposure_snap["quality_isbn_verified"] == 0
        assert exposure_snap["quality_audit_version"] == "candidate-quality-v6"
        assert exposure_snap["quality_openlibrary_work_id"] == "/works/OL7001W"

    # 2. Score & serve `verified_cid` and `work_cid` in their own batches/runs, and also seed a
    #    legacy unannotated batch/run/exposure lacking `quality_isbn_verified` & `quality_audit_version`.
    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected' WHERE id=?", (unverified_cid,))
        con.execute("UPDATE candidates SET status='new', score=0.0 WHERE id=?", (verified_cid,))
    assert asyncio.run(score_all(embedder=_CachedEmbedder())) == 1
    with connect() as con:
        _, verified_run_id = tracked_recommendations(
            status="recommended", limit=10, offset=0, connection=con
        )
        verified_batch_id = con.execute(
            "SELECT score_batch_id FROM candidates WHERE id=?", (verified_cid,)
        ).fetchone()[0]

    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected' WHERE id=?", (verified_cid,))
        con.execute("UPDATE candidates SET status='new', score=0.0 WHERE id=?", (work_cid,))
    assert asyncio.run(score_all(embedder=_CachedEmbedder())) == 1
    with connect() as con:
        _, work_run_id = tracked_recommendations(
            status="recommended", limit=10, offset=0, connection=con
        )
        work_batch_id = con.execute(
            "SELECT score_batch_id FROM candidates WHERE id=?", (work_cid,)
        ).fetchone()[0]

    # Create a legacy unannotated copy of `unverified_cid`'s batch/run/exposure without `quality_isbn_verified`
    # and remove the live candidates so purges exercise pure archive snapshot matching.
    with transaction() as con:
        raw_batch_json = json.loads(
            zlib.decompress(
                con.execute(
                    "SELECT payload FROM scoring_batches WHERE id=?", (unverified_batch_id,)
                ).fetchone()[0]
            ).decode("utf-8")
        )
        for item in raw_batch_json["candidate_inputs"]:
            item.pop("quality_isbn_verified", None)
            item.pop("quality_audit_version", None)
        legacy_batch_bytes = json.dumps(raw_batch_json, separators=(",", ":"), sort_keys=True).encode("utf-8")
        raw_run_json = json.loads(
            zlib.decompress(
                con.execute(
                    "SELECT payload FROM recommendation_run_evidence WHERE run_id=?",
                    (unverified_run_id,),
                ).fetchone()[0]
            ).decode("utf-8")
        )
        for item in raw_run_json["pools"]["base"]:
            item.pop("quality_isbn_verified", None)
            item.pop("quality_audit_version", None)
        legacy_run_bytes = json.dumps(raw_run_json, separators=(",", ":"), sort_keys=True).encode("utf-8")
        # Insert a legacy unannotated copy and run backfill_shelf_evidence_matches FIRST so BOTH
        # indexed (*_shelf_matches) and unindexed fallback paths are verified against unverified catalog ISBNs!
        from afterword_engine.shelf_evidence_index import backfill_shelf_evidence_matches

        con.execute(
            "INSERT INTO scoring_batches("
            "id, captured_at, schema_version, capture_status, candidate_count, read_count, "
            "payload_encoding, payload_bytes, payload_sha256, payload, shelf_evidence_indexed"
            ") VALUES('legacy-unannotated-indexed-batch', '2026-01-01T00:00:00+00:00', 2, 'complete', 1, 1, "
            "'zlib-json', ?, ?, ?, 0)",
            (
                len(legacy_batch_bytes),
                hashlib.sha256(legacy_batch_bytes).hexdigest(),
                zlib.compress(legacy_batch_bytes),
            ),
        )
        con.execute(
            "INSERT INTO recommendation_runs(id, policy, policy_version, candidate_count, created_at) "
            "VALUES('legacy-unannotated-indexed-run', 'fixture', 'v1', 1, '2026-01-01T00:00:00+00:00')"
        )
        con.execute(
            "INSERT INTO recommendation_run_evidence("
            "run_id, schema_version, capture_status, captured_at, payload_encoding, payload, payload_sha256, payload_bytes, shelf_evidence_indexed"
            ") VALUES('legacy-unannotated-indexed-run', 2, 'complete', '2026-01-01T00:00:00+00:00', 'zlib-json', ?, ?, ?, 0)",
            (
                zlib.compress(legacy_run_bytes),
                hashlib.sha256(legacy_run_bytes).hexdigest(),
                len(legacy_run_bytes),
            ),
        )
        legacy_exp_snap = dict(exposure_snap)
        legacy_exp_snap.pop("quality_isbn_verified", None)
        legacy_exp_snap.pop("quality_audit_version", None)
        con.execute(
            "INSERT INTO recommendation_evidence_exposures("
            "run_id, candidate_id, identity_hash, rank, score, propensity, presented_at, candidate_snapshot_json, shelf_evidence_indexed"
            ") VALUES('legacy-unannotated-indexed-run', ?, 'legacy-hash', 1, 88.0, 1.0, '2026-01-01T00:00:00+00:00', ?, 0)",
            (unverified_cid, json.dumps(legacy_exp_snap)),
        )
        backfill_shelf_evidence_matches(con)

        # Now insert the unindexed legacy unannotated copy (shelf_evidence_indexed=0) AFTER backfill!
        con.execute(
            "INSERT INTO scoring_batches("
            "id, captured_at, schema_version, capture_status, candidate_count, read_count, "
            "payload_encoding, payload_bytes, payload_sha256, payload"
            ") VALUES('legacy-unannotated-batch', '2026-01-01T00:00:00+00:00', 2, 'complete', 1, 1, "
            "'zlib-json', ?, ?, ?)",
            (
                len(legacy_batch_bytes),
                hashlib.sha256(legacy_batch_bytes).hexdigest(),
                zlib.compress(legacy_batch_bytes),
            ),
        )
        con.execute(
            "INSERT INTO recommendation_runs(id, policy, policy_version, candidate_count, created_at) "
            "VALUES('legacy-unannotated-run', 'fixture', 'v1', 1, '2026-01-01T00:00:00+00:00')"
        )
        con.execute(
            "INSERT INTO recommendation_run_evidence("
            "run_id, schema_version, capture_status, captured_at, payload_encoding, payload, payload_sha256, payload_bytes"
            ") VALUES('legacy-unannotated-run', 2, 'complete', '2026-01-01T00:00:00+00:00', 'zlib-json', ?, ?, ?)",
            (
                zlib.compress(legacy_run_bytes),
                hashlib.sha256(legacy_run_bytes).hexdigest(),
                len(legacy_run_bytes),
            ),
        )
        con.execute(
            "INSERT INTO recommendation_evidence_exposures("
            "run_id, candidate_id, identity_hash, rank, score, propensity, presented_at, candidate_snapshot_json"
            ") VALUES('legacy-unannotated-run', ?, 'legacy-hash', 1, 88.0, 1.0, '2026-01-01T00:00:00+00:00', ?)",
            (unverified_cid, json.dumps(legacy_exp_snap)),
        )
        con.execute("DELETE FROM goodreads_shelf_items")
        con.executemany(
            "DELETE FROM candidates WHERE id=?",
            [(unverified_cid,), (verified_cid,), (work_cid,)],
        )

        # Purging an unrelated shelf row carrying colliding catalog ISBN `9781111111113` MUST NOT
        # purge either the v6 `quality_isbn_verified=0` snapshots OR the legacy unannotated snapshots!
        unverified_purge = purge_recommendation_evidence(
            con,
            shelf_items=[
                {
                    "title": "Different Unrelated Work",
                    "author": "Someone Else",
                    "isbn": "9781111111113",
                }
            ],
        )
        assert unverified_purge["scoring_batches_removed"] == 0
        assert unverified_purge["runs_removed"] == 0
        for bid in (
            unverified_batch_id,
            "legacy-unannotated-batch",
            "legacy-unannotated-indexed-batch",
        ):
            assert (
                con.execute("SELECT 1 FROM scoring_batches WHERE id=?", (bid,)).fetchone()
                is not None
            )
        for rid in (
            unverified_run_id,
            "legacy-unannotated-run",
            "legacy-unannotated-indexed-run",
        ):
            assert (
                con.execute(
                    "SELECT 1 FROM recommendation_run_evidence WHERE run_id=?", (rid,)
                ).fetchone()
                is not None
            )

        # Purging via verified catalog ISBN (`9782222222224`), Open Library work ID (`/works/OL7003W`),
        # and verified candidate source ISBN (`9780000000002`) DOES match and purge!
        verified_and_work_purge = purge_recommendation_evidence(
            con,
            shelf_items=[
                {
                    "title": "Another Edition Title",
                    "author": "Different Translator",
                    "isbn": "9782222222224",
                },
                {
                    "title": "Translated Work Title",
                    "author": "Other Edition Author",
                    "openlibrary_work_id": "/works/OL7003W",
                },
                {
                    "title": "Legacy Source ISBN Match",
                    "author": "Other Edition Author",
                    "isbn": "9780000000002",
                },
            ],
        )
        assert verified_and_work_purge["scoring_batches_removed"] == 5
        assert verified_and_work_purge["runs_removed"] == 5
        for bid in (
            verified_batch_id,
            work_batch_id,
            unverified_batch_id,
            "legacy-unannotated-batch",
            "legacy-unannotated-indexed-batch",
        ):
            assert (
                con.execute("SELECT 1 FROM scoring_batches WHERE id=?", (bid,)).fetchone()
                is None
            )
        for rid in (
            verified_run_id,
            work_run_id,
            unverified_run_id,
            "legacy-unannotated-run",
            "legacy-unannotated-indexed-run",
        ):
            assert (
                con.execute("SELECT 1 FROM recommendation_runs WHERE id=?", (rid,)).fetchone()
                is not None
            )
            assert (
                con.execute(
                    "SELECT 1 FROM recommendation_run_evidence WHERE run_id=?", (rid,)
                ).fetchone()
                is None
            )


def test_identical_rescore_reuses_the_stored_scoring_batch(database):
    def batches():
        with connect() as con:
            return [row[0] for row in con.execute("SELECT id FROM scoring_batches ORDER BY rowid")]

    def linked():
        with connect() as con:
            return [
                tuple(row)
                for row in con.execute(
                    "SELECT score,score_batch_id FROM candidates WHERE score_batch_id IS NOT NULL"
                )
            ]

    _create_production_shape(database)
    assert asyncio.run(score_all(embedder=_CachedEmbedder())) == 1
    first_batches, first_links = batches(), linked()
    assert len(first_batches) == 1

    # Only the previous pass's write-back differs, including after invalidation.
    with transaction() as con:
        con.execute("UPDATE candidates SET score_batch_id=NULL")
    assert asyncio.run(score_all(embedder=_CachedEmbedder())) == 1
    assert batches() == first_batches
    assert linked() == first_links

    with transaction() as con:
        con.execute("UPDATE candidates SET isbn13='9780000000002'")
    assert asyncio.run(score_all(embedder=_CachedEmbedder())) == 1
    assert len(batches()) == 2
    assert linked()[0][1] == batches()[-1]

    # A change the scorer did not make must not be folded into an older batch.
    with transaction() as con:
        con.execute("UPDATE candidates SET status='maybe_later'")
    assert asyncio.run(score_all(embedder=_CachedEmbedder())) == 1
    assert len(batches()) == 3


def test_private_outcome_report_uses_archived_scores_only(database, monkeypatch):
    from datetime import timedelta
    from afterword_engine.learning import create_recommendation_run, record_event_in_connection

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import compare_scoring_outcomes as audit

    _, _, _, cid = _create_production_shape(database)
    assert asyncio.run(score_all(embedder=_CachedEmbedder())) == 1
    with connect() as con:
        served = _served_candidate(con, cid)
        evidence = build_decision_evidence(
            con, base_pool=[served], personalized_pool=[served], final_pool=[served],
            interaction_events=[], cached_vectors={cid: np.array([0.7, 0.4, 0.2], dtype=np.float32)},
            ranking_metadata={}, discovery_slate_metadata={}, request_context={},
        )
    run = create_recommendation_run([served], decision_evidence=evidence)
    path = Path(database)
    empty = audit.report(path)
    assert empty["discovery_impressions"] == 1
    assert not empty["save_vs_pass"]["negative_impressions"]
    assert not empty["save_vs_pass"]["positive_impressions"]
    with transaction() as con:
        feedback = con.execute(
            "INSERT INTO feedback(candidate_id,action) VALUES(?,'save')", (cid,),
        ).lastrowid
        record_event_in_connection(
            con, event_key=f"feedback:{feedback}", candidate_id=cid,
            event_type="save", source="ui", run_id=run,
            occurred_at=(datetime.now(UTC) + timedelta(minutes=2)).isoformat(),
            label=1.0, label_kind="explicit_feedback", confidence=0.8,
        )
        # A later score or opinion in the mutable catalog is not an input.
        con.execute("UPDATE candidates SET score=0,score_batch_id=NULL WHERE id=?", (cid,))
        con.execute("UPDATE reads SET rating=1")
    before = hashlib.sha256(path.read_bytes()).digest()
    report = audit.report(path, policy="v10")
    for previous in ("v5", "v6", "v7", "v8", "v9"):
        assert audit.report(path, policy=previous)["save_vs_pass"]["excluded"] == {"other_policy": 1}
    assert hashlib.sha256(path.read_bytes()).digest() == before
    assert report["save_vs_pass"]["positive_impressions"] == 1, report
    assert report["save_vs_pass"]["excluded"] == {}
    assert "ips_auc" not in report["save_vs_pass"]
    assert report["rating_4plus"]["labeled_impressions"] == 0
    encoded = json.dumps(report)
    assert run not in encoded and served["title"] not in encoded and served["author"] not in encoded
    with transaction() as con:
        purge_recommendation_evidence(con, run_ids=[run])
    purged = audit.report(path, policy="v10")
    assert purged["save_vs_pass"]["labeled_impressions"] == 0
