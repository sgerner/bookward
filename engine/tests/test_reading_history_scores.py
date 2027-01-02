import asyncio
import json
import logging
from pathlib import Path
import sqlite3

import pytest
from fastapi.testclient import TestClient

from auth_helpers import authenticated_headers
from afterword_engine import main, profiles
from afterword_engine.config import settings
from afterword_engine.database import initialize, normalize_key, transaction
from afterword_engine.embeddings import get_embedder
from afterword_engine.identity import read_metadata_identity_hash
from afterword_engine.ranking import rank_candidates
from afterword_engine.scoring import cached_vectors
from afterword_engine.tenancy import profile_scope


@pytest.fixture()
def database(tmp_path: Path):
    main._RATED_READ_VECTOR_CACHE.clear()
    settings.db = str(tmp_path / "reading-scores.db")
    initialize()
    profiles.initialize_auth()
    yield settings.db
    main._RATED_READ_VECTOR_CACHE.clear()


def _seed_reads(count: int, *, rating: int = 5, prefix: str = "History Book"):
    with transaction() as con:
        con.execute("DELETE FROM reads")
        con.execute("DELETE FROM embeddings")
        con.executemany(
            "INSERT INTO reads(title,author,rating,read_at,source) VALUES(?,?,?,?,?)",
            [
                (
                    f"{prefix} {index:03d}",
                    f"Author {index % 17:02d}",
                    rating if index % 9 != 0 else max(1, (index % 5) + 1),
                    f"2026-01-{(index % 28) + 1:02d}",
                    "goodreads_csv",
                )
                for index in range(1, count + 1)
            ],
        )


def test_history_score_ranker_enables_short_semantic_history(monkeypatch):
    from afterword_engine.read_profile import prepare_read_profile

    seen = {}
    monkeypatch.setattr(main, "rank_candidates_with_profile", lambda *args, **kwargs: seen.update(kwargs) or [])
    monkeypatch.setattr(main, "configured_book_reference", lambda: None)
    monkeypatch.setattr(main, "configured_reader_model", lambda: None)
    monkeypatch.setattr(main, "configured_open_catalog", lambda: None)
    profile = prepare_read_profile(
        [{"id": 1, "title": "A Favorite", "author": "Writer", "rating": 5}],
        [[1.0, 0.0]], semantic_interests=True,
    )

    result = main._rank_and_format_reading_history_scores(
        [{"id": 1}], profile, [{"id": -1, "title": "Favorite Poems", "author": "Poet"}],
        [[0.0, 1.0]], short_semantic_history=True,
    )

    assert seen["short_semantic_history"] is True
    assert result[0]["algorithm_score"] == 50.0


def test_history_score_ranker_requires_local_mode_and_full_reference_stack(monkeypatch):
    from types import SimpleNamespace

    from afterword_engine.ranking import SHORT_LOCAL_HISTORY_THROUGH
    from afterword_engine.read_profile import prepare_read_profile

    seen = {}
    monkeypatch.setattr(main, "rank_candidates_with_profile", lambda *args, **kwargs: seen.update(kwargs) or [])
    reference, model = object(), object()
    catalog = SimpleNamespace(library=object())
    monkeypatch.setattr(main, "configured_book_reference", lambda: reference)
    monkeypatch.setattr(main, "configured_reader_model", lambda: model)
    monkeypatch.setattr(main, "configured_open_catalog", lambda: catalog)
    monkeypatch.setattr(settings, "community_ratings_enabled", True)
    profile = prepare_read_profile(
        [{"id": i, "title": f"Favorite {i}", "author": f"Writer {i}", "rating": 5}
         for i in range(1, 5)],
        [[1.0, 0.0]] * 4,
        exact_words=True,
    )

    def run():
        main._rank_and_format_reading_history_scores(
            [{"id": 1}], profile, [{"id": -1, "title": "Favorite Poems", "author": "Poet"}],
            [[0.0, 1.0]],
        )

    run()
    assert seen["short_local_history_through"] == SHORT_LOCAL_HISTORY_THROUGH
    for book_reference, reader_model, open_catalog in (
        (None, model, catalog),
        (reference, None, catalog),
        (reference, model, None),
        (reference, model, SimpleNamespace()),
    ):
        monkeypatch.setattr(main, "configured_book_reference", lambda value=book_reference: value)
        monkeypatch.setattr(main, "configured_reader_model", lambda value=reader_model: value)
        monkeypatch.setattr(main, "configured_open_catalog", lambda value=open_catalog: value)
        run()
        assert seen["short_local_history_through"] is None

    monkeypatch.setattr(main, "configured_book_reference", lambda: reference)
    monkeypatch.setattr(main, "configured_reader_model", lambda: model)
    monkeypatch.setattr(main, "configured_open_catalog", lambda: catalog)
    monkeypatch.setattr(settings, "community_ratings_enabled", False)
    run()
    assert seen["short_local_history_through"] is None

    monkeypatch.setattr(settings, "community_ratings_enabled", True)
    semantic_profile = prepare_read_profile(
        [{"id": 1, "title": "Favorite", "author": "Writer", "rating": 5}],
        [[1.0, 0.0]], semantic_interests=True,
    )
    main._rank_and_format_reading_history_scores(
        [{"id": 1}], semantic_profile, [{"id": -1, "title": "Favorite Poems", "author": "Poet"}],
        [[0.0, 1.0]],
    )
    assert seen["short_local_history_through"] is None


def test_reading_history_scores_endpoint_accepts_200_limit_and_rejects_above_cap(database):
    _seed_reads(10)
    with TestClient(main.app) as client:
        headers = authenticated_headers()
        ok_response = client.get(
            "/api/reading-history/scores?offset=0&limit=200",
            headers=headers,
        )
        assert ok_response.status_code == 200
        assert len(ok_response.json()) == 10

        too_large = client.get(
            "/api/reading-history/scores?offset=0&limit=201",
            headers=headers,
        )
        assert too_large.status_code == 422


def test_100_read_profile_scores_in_single_pass_with_single_rated_read_scan_and_unchanged_math(
    database, monkeypatch
):
    _seed_reads(100)
    rated_read_queries: list[str] = []
    real_connect = main.connect

    class AuditingConnection:
        def __init__(self, inner: sqlite3.Connection):
            self._inner = inner

        def execute(self, sql: str, parameters=()):
            if "FROM reads WHERE rating > 0 AND rating <= 5" in sql:
                rated_read_queries.append(sql)
            return self._inner.execute(sql, parameters)

        def __enter__(self):
            self._inner.__enter__()
            return self

        def __exit__(self, exc_type, exc, tb):
            return self._inner.__exit__(exc_type, exc, tb)

        def __getattr__(self, name: str):
            return getattr(self._inner, name)

    monkeypatch.setattr(main, "connect", lambda: AuditingConnection(real_connect()))

    scores = asyncio.run(main.reading_history_scores(offset=0, limit=200))
    assert len(scores) == 100
    assert len(rated_read_queries) == 1

    # Verify leave-one-out ranking math matches rank_candidates directly.
    with real_connect() as con:
        items = [
            dict(row)
            for row in con.execute(
                "SELECT id,title,author,rating,read_at,source,created_at FROM reads "
                "ORDER BY COALESCE(read_at,created_at) DESC,id DESC LIMIT 200 OFFSET 0"
            ).fetchall()
        ]
        rated_reads = [
            dict(row)
            for row in con.execute(
                "SELECT * FROM reads WHERE rating > 0 AND rating <= 5 ORDER BY id"
            ).fetchall()
        ]
    embedder = get_embedder("local", "local-hash-v1", "", "")
    read_vectors = asyncio.run(cached_vectors(embedder, "read", rated_reads))
    virtual_candidates = [
        {
            "id": -int(item["id"]),
            "title": item["title"],
            "author": item["author"],
            "description": "",
            "genres": "[]",
            "source_weight": 1,
            "catalog_confidence": 0.0,
        }
        for item in items
    ]
    candidate_vectors = asyncio.run(
        cached_vectors(embedder, "read_candidate", virtual_candidates, persist=False)
    )
    expected = {
        -int(entry["id"]): entry["score"]
        for entry in rank_candidates(
            rated_reads,
            read_vectors,
            virtual_candidates,
            candidate_vectors,
            exclude_candidate_identity=True,
        )
    }
    assert {entry["id"]: entry["algorithm_score"] for entry in scores} == expected


def test_rated_read_vector_cache_reuses_vectors_across_batches_and_scopes_invalidation(
    database, tmp_path: Path, monkeypatch
):
    _seed_reads(230)
    read_vector_computations = 0
    real_cached_vectors = main.cached_vectors

    async def counting_cached_vectors(
        embedder,
        entity_type,
        items,
        *,
        force=False,
        persist=True,
        expected_dimensions=None,
    ):
        nonlocal read_vector_computations
        if entity_type == "read":
            read_vector_computations += 1
        return await real_cached_vectors(
            embedder,
            entity_type,
            items,
            force=force,
            persist=persist,
            expected_dimensions=expected_dimensions,
        )

    monkeypatch.setattr(main, "cached_vectors", counting_cached_vectors)

    first_batch = asyncio.run(main.reading_history_scores(offset=0, limit=200))
    second_batch = asyncio.run(main.reading_history_scores(offset=200, limit=200))
    assert len(first_batch) == 200
    assert len(second_batch) == 30
    assert read_vector_computations == 1

    # Mutating `reads` invalidates the cache key.
    with transaction() as con:
        con.execute("UPDATE reads SET rating=2 WHERE id=(SELECT MIN(id) FROM reads)")
    asyncio.run(main.reading_history_scores(offset=0, limit=50))
    assert read_vector_computations == 2

    # Repeated call with unchanged `reads` hits the cache.
    asyncio.run(main.reading_history_scores(offset=50, limit=50))
    assert read_vector_computations == 2

    # Changing embedding model configuration invalidates the cache key.
    with transaction() as con:
        con.execute(
            "INSERT INTO settings(key,value) VALUES('embedding_model','local-hash-v2') "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value"
        )
    asyncio.run(main.reading_history_scores(offset=0, limit=50))
    assert read_vector_computations == 3

    # Switching tenant profile scope isolates cached vectors per tenant.
    second_account = profiles.create_account(
        "reader-two", "second-password-with-sufficient-length"
    )
    second_profile_id = second_account["profile_id"]
    with profile_scope(second_profile_id):
        initialize()
        _seed_reads(15, prefix="Second Tenant Book")
        tenant_scores = asyncio.run(main.reading_history_scores(offset=0, limit=200))
        assert len(tenant_scores) == 15
    assert read_vector_computations == 4

    # Returning to the original profile still reuses its cached entry without recomputing.
    asyncio.run(main.reading_history_scores(offset=0, limit=50))
    assert read_vector_computations == 4

    # Secret API credentials are never stored or hashed into in-memory vector cache keys.
    with transaction() as con:
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES('embedding_api_key','super-secret-api-key',0) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value"
        )
    asyncio.run(main.reading_history_scores(offset=0, limit=50))
    assert read_vector_computations == 4
    for cache_key in main._RATED_READ_VECTOR_CACHE:
        assert "super-secret-api-key" not in repr(cache_key)


def test_rated_read_vector_cache_evicts_least_recently_used_entry_past_8_entries(
    database, monkeypatch
):
    _seed_reads(12)
    assert main._RATED_READ_VECTOR_CACHE_MAX_ENTRIES == 8
    read_vector_computations = 0
    real_cached_vectors = main.cached_vectors

    async def counting_cached_vectors(
        embedder,
        entity_type,
        items,
        *,
        force=False,
        persist=True,
        expected_dimensions=None,
    ):
        nonlocal read_vector_computations
        if entity_type == "read":
            read_vector_computations += 1
        return await real_cached_vectors(
            embedder,
            entity_type,
            items,
            force=force,
            persist=persist,
            expected_dimensions=expected_dimensions,
        )

    monkeypatch.setattr(main, "cached_vectors", counting_cached_vectors)

    def set_model(model_name: str):
        with transaction() as con:
            con.execute(
                "INSERT INTO settings(key,value) VALUES('embedding_model',?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (model_name,),
            )

    for index in range(1, 9):
        set_model(f"local-hash-v{index}")
        asyncio.run(main.reading_history_scores(offset=0, limit=12))

    assert len(main._RATED_READ_VECTOR_CACHE) == 8
    assert read_vector_computations == 8

    # Touch v1 so it becomes MRU and v2 becomes the oldest (LRU) entry.
    set_model("local-hash-v1")
    asyncio.run(main.reading_history_scores(offset=0, limit=12))
    assert read_vector_computations == 8

    # Adding a 9th distinct entry evicts v2 while keeping v1 cached.
    set_model("local-hash-v9")
    asyncio.run(main.reading_history_scores(offset=0, limit=12))
    assert len(main._RATED_READ_VECTOR_CACHE) == 8
    assert read_vector_computations == 9

    set_model("local-hash-v1")
    asyncio.run(main.reading_history_scores(offset=0, limit=12))
    assert read_vector_computations == 9

    set_model("local-hash-v2")
    asyncio.run(main.reading_history_scores(offset=0, limit=12))
    assert len(main._RATED_READ_VECTOR_CACHE) == 8
    assert read_vector_computations == 10


def test_reading_history_scores_second_request_at_offset_200_logs_once_and_retries(
    database, monkeypatch, caplog
):
    _seed_reads(230)
    read_vector_computations = 0
    fail_next_request = False
    real_cached_vectors = main.cached_vectors

    async def fault_injecting_cached_vectors(
        embedder,
        entity_type,
        items,
        *,
        force=False,
        persist=True,
        expected_dimensions=None,
    ):
        nonlocal read_vector_computations, fail_next_request
        if entity_type == "read":
            read_vector_computations += 1
        if entity_type == "read_candidate" and fail_next_request:
            fail_next_request = False
            raise RuntimeError("Transient embedding failure on second request at offset 200")
        return await real_cached_vectors(
            embedder,
            entity_type,
            items,
            force=force,
            persist=persist,
            expected_dimensions=expected_dimensions,
        )

    monkeypatch.setattr(main, "cached_vectors", fault_injecting_cached_vectors)

    with TestClient(main.app, raise_server_exceptions=False) as client:
        headers = authenticated_headers()

        reading_history_score_offset = 0
        first_response = client.get(
            f"/api/reading-history/scores?offset={reading_history_score_offset}&limit=200",
            headers=headers,
        )
        assert first_response.status_code == 200
        first_scores = first_response.json()
        assert len(first_scores) == 200
        assert read_vector_computations == 1
        reading_history_score_offset += 200

        fail_next_request = True
        caplog.clear()
        with caplog.at_level(logging.ERROR, logger=main.LOGGER.name):
            failed_response = client.get(
                f"/api/reading-history/scores?offset={reading_history_score_offset}&limit=200",
                headers=headers,
            )
        assert failed_response.status_code == 500
        matching_logs = [
            record
            for record in caplog.records
            if "Could not calculate current-profile reading history scores"
            in record.getMessage()
        ]
        assert len(matching_logs) == 1

        # Retrying from readingHistoryScoreOffset (200) succeeds without recomputing rated-read vectors.
        retry_response = client.get(
            f"/api/reading-history/scores?offset={reading_history_score_offset}&limit=200",
            headers=headers,
        )
        assert retry_response.status_code == 200
        retry_scores = retry_response.json()
        assert len(retry_scores) == 30
        assert read_vector_computations == 1
        assert len({item["id"] for item in [*first_scores, *retry_scores]}) == 230


def test_reading_history_scores_db_connect_error_not_logged_as_score_calculation_failure(
    database, monkeypatch, caplog
):
    def broken_connect():
        raise sqlite3.OperationalError("Database unavailable before scoring")

    monkeypatch.setattr(main, "connect", broken_connect)
    caplog.clear()
    with caplog.at_level(logging.ERROR, logger=main.LOGGER.name):
        with pytest.raises(sqlite3.OperationalError, match="Database unavailable"):
            asyncio.run(main.reading_history_scores(offset=0, limit=20))
    assert not [
        record
        for record in caplog.records
        if "Could not calculate current-profile reading history scores"
        in record.getMessage()
    ]


def test_reading_history_attributes_rank_score_only_to_bounded_impressions_with_asymmetric_identity(
    database, monkeypatch
):
    with transaction() as con:
        con.execute("DELETE FROM reads")
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM sources")
        source_id = int(
            con.execute(
                "INSERT INTO sources(name,kind,url,weight,enabled) VALUES('Test Feed','rss','https://example.com/rss',1.0,1)"
            ).lastrowid
        )
        con.execute(
            "INSERT INTO recommendation_runs(id,policy,policy_version,candidate_count,created_at) "
            "VALUES('run-1','discover','v1',2,'2026-02-01T10:00:00Z'),"
            "('run-2','discover','v1',2,'2026-02-02T10:00:00Z')"
        )

        # 1. Unserved read_overlap rejection with score=0.0 -> rank_score must be None.
        con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source) "
            "VALUES('Overlap Unserved','Ursula K. Le Guin',5,'2026-02-10','goodreads_csv')"
        )
        overlap_cand_id = int(
            con.execute(
                "INSERT INTO candidates(source_id,title,author,status,score,normalized_key) "
                "VALUES(?,?,?,?,?,?)",
                (
                    source_id,
                    "Overlap Unserved",
                    "Ursula K. Le Guin",
                    "rejected",
                    0.0,
                    normalize_key("Overlap Unserved", "Ursula K. Le Guin"),
                ),
            ).lastrowid
        )
        con.execute(
            "INSERT OR REPLACE INTO candidate_quality(candidate_id,quality_status,quality_score,flags_json) "
            "VALUES(?,?,?,?)",
            (overlap_cand_id, "rejected", 0.0, '["read_overlap"]'),
        )

        # 2. Zero-impression manual_history read whose candidate has status='read' and score=83.5 -> None.
        con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source) "
            "VALUES('Already Read Historical','Octavia E. Butler',4,NULL,'manual_history')"
        )
        manual_cand_id = int(
            con.execute(
                "INSERT INTO candidates(source_id,title,author,status,score,normalized_key) "
                "VALUES(?,?,?,?,?,?)",
                (
                    source_id,
                    "Already Read Historical",
                    "Octavia E. Butler",
                    "read",
                    83.5,
                    normalize_key("Already Read Historical", "Octavia E. Butler"),
                ),
            ).lastrowid
        )
        con.execute(
            "INSERT OR REPLACE INTO candidate_quality(candidate_id,quality_status,quality_score) "
            "VALUES(?,?,?)",
            (manual_cand_id, "accepted", 0.92),
        )

        # 3. Punctuation + subtitle variant ("N. K. Jemisin" vs "N.K. Jemisin", ": A Novel")
        #    with multiple impressions: must pick newest COALESCE(visible_at, presented_at) exposure.
        con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source) "
            "VALUES('The Fifth Season','N. K. Jemisin',5,'2026-02-15','manual')"
        )
        punct_cand_id = int(
            con.execute(
                "INSERT INTO candidates(source_id,title,author,status,score,normalized_key) "
                "VALUES(?,?,?,?,?,?)",
                (
                    source_id,
                    "The Fifth Season: A Novel",
                    "N.K. Jemisin",
                    "read",
                    12.3,
                    normalize_key(
                        "The Fifth Season: A Novel",
                        "N.K. Jemisin",
                    ),
                ),
            ).lastrowid
        )
        con.execute(
            "INSERT OR REPLACE INTO candidate_quality(candidate_id,quality_status,quality_score) "
            "VALUES(?,?,?)",
            (punct_cand_id, "accepted", 0.95),
        )
        con.execute(
            "INSERT INTO recommendation_impressions(run_id,candidate_id,rank,score,propensity,presented_at,visible_at) "
            "VALUES('run-1',?,1,74.2,1.0,'2026-02-01T10:00:00Z','2026-02-05T18:00:00Z'),"
            "('run-2',?,2,61.0,1.0,'2026-02-02T10:00:00Z',NULL)",
            (punct_cand_id, punct_cand_id),
        )

        # 4. Co-author via additional_authors ("Neil Gaiman" on candidate vs additional_authors on read).
        con.execute(
            "INSERT INTO reads(title,author,additional_authors,rating,read_at,source) "
            "VALUES('Good Omens: A Novel','Terry Pratchett','Neil Gaiman',5,'2026-02-12','goodreads_csv')"
        )
        coauthor_cand_id = int(
            con.execute(
                "INSERT INTO candidates(source_id,title,author,status,score,normalized_key) "
                "VALUES(?,?,?,?,?,?)",
                (
                    source_id,
                    "Good Omens",
                    "Neil Gaiman",
                    "rejected",
                    0.0,
                    normalize_key("Good Omens", "Neil Gaiman"),
                ),
            ).lastrowid
        )
        con.execute(
            "INSERT OR REPLACE INTO candidate_quality(candidate_id,quality_status,quality_score,flags_json) "
            "VALUES(?,?,?,?)",
            (coauthor_cand_id, "rejected", 0.91, '["read_overlap"]'),
        )
        con.execute(
            "INSERT INTO recommendation_impressions(run_id,candidate_id,rank,score,propensity,presented_at) "
            "VALUES('run-1',?,3,88.6,1.0,'2026-02-01T10:00:00Z')",
            (coauthor_cand_id,),
        )

        # 5. Verified work ID projected from read_metadata matches served candidate edition,
        #    while quarantined candidate sharing that work_id with a higher score is ignored.
        work_read_id = int(
            con.execute(
                "INSERT INTO reads(title,author,isbn,rating,read_at,source) "
                "VALUES('The Shadow of the Torturer','Gene Wolfe','9780671540661',5,'2026-02-14','goodreads_csv')"
            ).lastrowid
        )
        work_read_row = dict(
            con.execute("SELECT * FROM reads WHERE id=?", (work_read_id,)).fetchone()
        )
        con.execute(
            "INSERT INTO read_metadata(read_id,verified_work_id,identity_provider,"
            "identity_provider_id,identity_hash,description,genres) VALUES(?,?,?,?,?,?,?)",
            (
                work_read_id,
                "/works/OL14872900W",
                "openlibrary",
                "/works/OL14872900W",
                read_metadata_identity_hash(work_read_row),
                "Severian's exile.",
                '["Science Fiction"]',
            ),
        )
        work_cand_id = int(
            con.execute(
                "INSERT INTO candidates(source_id,title,author,status,score,normalized_key) "
                "VALUES(?,?,?,?,?,?)",
                (
                    source_id,
                    "L'Ombre du bourreau",
                    "Gene Wolfe",
                    "recommended",
                    40.0,
                    normalize_key("L'Ombre du bourreau", "Gene Wolfe"),
                ),
            ).lastrowid
        )
        con.execute(
            "INSERT OR REPLACE INTO candidate_quality(candidate_id,quality_status,quality_score,work_id,provider,provider_id) "
            "VALUES(?,?,?,?,?,?)",
            (work_cand_id, "accepted", 0.93, "/works/OL14872900W", "openlibrary", "/works/OL14872900W"),
        )
        con.execute(
            "INSERT INTO recommendation_impressions(run_id,candidate_id,rank,score,propensity,presented_at) "
            "VALUES('run-2',?,1,91.3,1.0,'2026-02-02T10:00:00Z')",
            (work_cand_id,),
        )
        quarantined_work_cand_id = int(
            con.execute(
                "INSERT INTO candidates(source_id,title,author,status,score,normalized_key) "
                "VALUES(?,?,?,?,?,?)",
                (
                    source_id,
                    "Unrelated Quarantined Clone",
                    "Wrong Author",
                    "recommended",
                    99.9,
                    normalize_key("Unrelated Quarantined Clone", "Wrong Author"),
                ),
            ).lastrowid
        )
        con.execute(
            "INSERT OR REPLACE INTO candidate_quality(candidate_id,quality_status,quality_score,work_id,provider,provider_id) "
            "VALUES(?,?,?,?,?,?)",
            (
                quarantined_work_cand_id,
                "quarantine",
                0.15,
                "/works/OL14872900W",
                "openlibrary",
                "/works/OL14872900W",
            ),
        )
        con.execute(
            "INSERT INTO recommendation_impressions(run_id,candidate_id,rank,score,propensity,presented_at) "
            "VALUES('run-2',?,2,99.9,1.0,'2026-02-05T10:00:00Z')",
            (quarantined_work_cand_id,),
        )

    impression_queries: list[tuple[str, tuple[object, ...]]] = []
    real_connect = main.connect

    class ImpressionAuditConnection:
        def __init__(self, inner: sqlite3.Connection):
            self._inner = inner

        def execute(self, sql: str, parameters=()):
            if "FROM recommendation_impressions" in sql and "EXISTS" not in sql:
                impression_queries.append((sql, tuple(parameters)))
            return self._inner.execute(sql, parameters)

        def __enter__(self):
            self._inner.__enter__()
            return self

        def __exit__(self, exc_type, exc, tb):
            return self._inner.__exit__(exc_type, exc, tb)

        def __getattr__(self, name: str):
            return getattr(self._inner, name)

    monkeypatch.setattr(
        main, "connect", lambda: ImpressionAuditConnection(real_connect())
    )

    with TestClient(main.app) as client:
        headers = authenticated_headers()
        response = client.get("/api/reading-history", headers=headers)
        assert response.status_code == 200
        payload = response.json()
        assert len(impression_queries) == 3

        token_resp = client.post(
            "/api/tokens", json={"name": "history-test"}, headers=headers
        )
        assert token_resp.status_code == 200
        api_token = token_resp.json()["token"]
        v1_response = client.get(
            "/api/v1/reading-history",
            headers={"Authorization": f"Bearer {api_token}"},
        )
        assert v1_response.status_code == 200
        assert v1_response.json() == payload

    assert len(impression_queries) == 6
    assert all(
        "WHERE candidate_id=?1" in sql and "LIMIT 1" in sql
        for sql, _params in impression_queries
    )
    with real_connect() as con:
        sample_sql, sample_params = impression_queries[0]
        plan_lines = [
            " ".join(str(part) for part in item)
            for item in con.execute(
                f"EXPLAIN QUERY PLAN {sample_sql}", sample_params
            ).fetchall()
        ]
    impression_plan_steps = [
        line for line in plan_lines if "recommendation_impressions" in line
    ]
    assert len(impression_plan_steps) == 2
    assert all(
        "SEARCH recommendation_impressions USING INDEX idx_recommendation_impressions_effective_time"
        in line
        for line in impression_plan_steps
    )
    assert not any("TEMP B-TREE" in line for line in plan_lines)

    expected_keys = {
        "id",
        "title",
        "author",
        "additional_authors",
        "narrator",
        "translator",
        "original_language",
        "country",
        "publisher",
        "imprint",
        "isbn",
        "rating",
        "read_at",
        "source",
        "created_at",
        "review",
        "exclude_from_recommendations",
        "is_favorite",
        "tags",
        "owned",
        "book_format",
        "shelf_location",
        "ddc",
        "lcc",
        "call_number",
        "work_ddc",
        "work_lcc",
        "acquisition_source",
        "acquired_at",
        "purchase_price",
        "recommended_by",
        "copy_condition",
        "inventory_status",
        "last_verified_at",
        "replacement_value",
        "disposition_status",
        "deaccessioned_at",
        "disposal_proceeds",
        "moods",
        "pace",
        "review_dimensions",
        "active_loan",
        "awards",
        "companion_links",
        "components",
        "copies",
        "copy_count",
        "content_warnings",
        "page_count",
        "audio_minutes",
        "genres",
        "setting_places",
        "setting_periods",
        "cover_url",
        "series_label",
        "series_name",
        "series_volume",
        "series_key",
        "completions",
        "quotes",
        "quote_count",
        "rank_score",
        "algorithm_score",
        "algorithm_explanation",
        "metadata_confidence",
    }
    assert all(set(entry.keys()) == expected_keys for entry in payload)

    by_title = {entry["title"]: entry["rank_score"] for entry in payload}
    assert by_title == {
        "Overlap Unserved": None,
        "Already Read Historical": None,
        "The Fifth Season": pytest.approx(74.2),
        "Good Omens: A Novel": pytest.approx(88.6),
        "The Shadow of the Torturer": pytest.approx(91.3),
    }


def test_reading_history_completion_cutoffs_visibility_semantics_and_later_impressions(
    database,
):
    with transaction() as con:
        con.execute("DELETE FROM reads")
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM sources")
        source_id = int(
            con.execute(
                "INSERT INTO sources(name,kind,url,weight,enabled) "
                "VALUES('Cutoff Feed','rss','https://example.com/cutoff.xml',1.0,1)"
            ).lastrowid
        )
        for idx in range(1, 13):
            con.execute(
                "INSERT INTO recommendation_runs(id,policy,policy_version,candidate_count,created_at) "
                "VALUES(?,'discover','v1',1,'2026-01-15T10:00:00Z')",
                (f"cutoff-run-{idx:02d}",),
            )

        def add_candidate(title: str, author: str, score: float = 80.0) -> int:
            cid = int(
                con.execute(
                    "INSERT INTO candidates(source_id,title,author,status,score,normalized_key) "
                    "VALUES(?,?,?,'recommended',?,?)",
                    (source_id, title, author, score, normalize_key(title, author)),
                ).lastrowid
            )
            con.execute(
                "INSERT OR REPLACE INTO candidate_quality(candidate_id,quality_status,quality_score) "
                "VALUES(?,'accepted',0.95)",
                (cid,),
            )
            return cid

        # 1. Dated historical read (2026-02-01) followed ONLY by same-day and later impressions -> None.
        later_only_cid = add_candidate("Historical Before Exposure", "Susanna Clarke", 86.4)
        con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source,created_at) "
            "VALUES('Historical Before Exposure','Susanna Clarke',5,'2026-02-01','goodreads_csv','2026-02-10T12:00:00Z')"
        )
        con.execute(
            "INSERT INTO recommendation_impressions(run_id,candidate_id,rank,score,propensity,presented_at,visible_at) "
            "VALUES('cutoff-run-01',?,1,86.4,1.0,'2026-02-01T00:00:00Z','2026-02-01T08:00:00Z'),"
            "('cutoff-run-02',?,1,91.0,1.0,'2026-02-05T10:00:00Z','2026-01-30T09:00:00Z')",
            (later_only_cid, later_only_cid),
        )

        # 2. Undated historical reads (manual_history & goodreads_csv) followed by later or earlier
        #    impressions must never treat created_at as completion time -> None.
        undated_manual_cid = add_candidate("Undated Manual History", "Kazuo Ishiguro", 82.1)
        con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source,created_at) "
            "VALUES('Undated Manual History','Kazuo Ishiguro',4,NULL,'manual_history','2026-02-20T12:00:00Z')"
        )
        con.execute(
            "INSERT INTO recommendation_impressions(run_id,candidate_id,rank,score,propensity,presented_at) "
            "VALUES('cutoff-run-03',?,1,82.1,1.0,'2026-02-01T10:00:00Z'),"
            "('cutoff-run-04',?,1,84.5,1.0,'2026-02-25T10:00:00Z')",
            (undated_manual_cid, undated_manual_cid),
        )

        undated_csv_cid = add_candidate("Undated CSV Import", "Liu Cixin", 80.5)
        con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source,created_at) "
            "VALUES('Undated CSV Import','Liu Cixin',5,'   ','goodreads_csv','2026-02-20T12:00:00Z')"
        )
        con.execute(
            "INSERT INTO recommendation_impressions(run_id,candidate_id,rank,score,propensity,presented_at) "
            "VALUES('cutoff-run-05',?,1,80.5,1.0,'2026-02-01T10:00:00Z')",
            (undated_csv_cid,),
        )

        # 3. Historical read with BOTH an earlier preceding impression (79.4) and later/same-day
        #    impressions (95.1 on read date, 97.8 after read date) -> returns pre-read 79.4.
        pre_and_post_cid = add_candidate("Read Between Runs", "Adrian Tchaikovsky", 97.8)
        con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source,created_at) "
            "VALUES('Read Between Runs','Adrian Tchaikovsky',5,'2026/02/01','storygraph_csv','2026-02-15T12:00:00Z')"
        )
        con.execute(
            "INSERT INTO recommendation_impressions(run_id,candidate_id,rank,score,propensity,presented_at,visible_at) "
            "VALUES('cutoff-run-06',?,1,79.4,1.0,'2026-01-20T10:00:00Z',NULL),"
            "('cutoff-run-07',?,1,95.1,1.0,'2026-02-01T01:00:00+01:00',NULL),"
            "('cutoff-run-08',?,1,97.8,1.0,'2026-02-10T10:00:00Z','2026-02-10T10:05:00Z')",
            (pre_and_post_cid, pre_and_post_cid, pre_and_post_cid),
        )

        # 4. Straddling visible_at (presented_at < cutoff <= visible_at) remains eligible and
        #    outranks an earlier exposure, while presented_at >= cutoff with clock-skewed
        #    visible_at < cutoff is excluded.
        straddle_cid = add_candidate("Straddling Viewport Flush", "Ted Chiang", 89.2)
        con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source) "
            "VALUES('Straddling Viewport Flush','Ted Chiang',5,'2026-02-10T12:00:00Z','goodreads_rss')"
        )
        con.execute(
            "INSERT INTO recommendation_impressions(run_id,candidate_id,rank,score,propensity,presented_at,visible_at) "
            "VALUES('cutoff-run-09',?,1,71.0,1.0,'2026-02-08T10:00:00Z','2026-02-08T10:05:00Z'),"
            "('cutoff-run-10',?,1,89.2,1.0,'2026-02-09T10:00:00Z','2026-02-10T12:05:00Z'),"
            "('cutoff-run-11',?,1,99.0,1.0,'2026-02-10T12:00:00Z','2026-02-09T23:00:00Z')",
            (straddle_cid, straddle_cid, straddle_cid),
        )

        # 5. Multiple matching editions with identical effective UTC microsecond timestamps
        #    (malformed/blank visible_at falling back to presented_at across offsets) tie-break by id DESC.
        edition_a_cid = add_candidate("Sibling Saga: Collector Edition", "Robin Hobb", 76.5)
        edition_b_cid = add_candidate("Sibling Saga: Annotated Edition", "Robin Hobb", 84.7)
        con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source) "
            "VALUES('Sibling Saga','Robin Hobb',5,'2026-02-12','goodreads_csv')"
        )
        con.execute(
            "INSERT INTO recommendation_impressions(run_id,candidate_id,rank,score,propensity,presented_at,visible_at) "
            "VALUES('cutoff-run-09',?,1,76.5,1.0,'2026-02-09T18:00:00.250000Z','not-a-timestamp'),"
            "('cutoff-run-10',?,1,84.7,1.0,'2026-02-09 19:00:00.25+01:00','   ')",
            (edition_a_cid, edition_b_cid),
        )

        # 6. Explicit "Already read" triage candidate exposed before AND after triage -> None.
        triage_cid = add_candidate("Triaged Already Read", "Ann Leckie", 88.0)
        con.execute(
            "INSERT INTO recommendation_impressions(run_id,candidate_id,rank,score,propensity,presented_at) "
            "VALUES('cutoff-run-01',?,1,88.0,1.0,'2026-01-15T10:00:00Z')",
            (triage_cid,),
        )

    with TestClient(main.app) as client:
        headers = authenticated_headers()
        triage_resp = client.post(
            f"/api/recommendations/{triage_cid}/read",
            json={"rating": 4, "read_at": "2026-02-05", "historical": True},
            headers=headers,
        )
        assert triage_resp.status_code == 200

        with transaction() as con:
            con.execute(
                "INSERT INTO recommendation_impressions(run_id,candidate_id,rank,score,propensity,presented_at) "
                "VALUES('cutoff-run-12',?,1,93.3,1.0,'2026-02-20T10:00:00Z')",
                (triage_cid,),
            )

        response = client.get("/api/reading-history", headers=headers)
        assert response.status_code == 200
        payload = response.json()

        token_resp = client.post(
            "/api/tokens", json={"name": "cutoff-history-test"}, headers=headers
        )
        assert token_resp.status_code == 200
        v1_response = client.get(
            "/api/v1/reading-history",
            headers={"Authorization": f"Bearer {token_resp.json()['token']}"},
        )
        assert v1_response.status_code == 200
        assert v1_response.json() == payload

    by_title = {entry["title"]: entry["rank_score"] for entry in payload}
    assert by_title == {
        "Historical Before Exposure": None,
        "Undated Manual History": None,
        "Undated CSV Import": None,
        "Read Between Runs": pytest.approx(79.4),
        "Straddling Viewport Flush": pytest.approx(89.2),
        "Sibling Saga": pytest.approx(84.7),
        "Triaged Already Read": None,
    }


def test_reading_history_scores_grounds_read_metadata_and_verified_overlap_confidence(
    database,
):
    rich_synopsis = (
        "Deep space archaeology aboard orbital ruins uncovers ancient alien "
        "artifacts, interstellar diplomacy, linguistic puzzles, and first-contact "
        "mysteries across a fractured galactic civilization of sentient starships, "
        "forgotten jumpgates, and archival monastic orders preserving lost "
        "astronomical cartography, relic translation matrices, and diplomatic "
        "treaties across contested frontier star systems and deep-time vaults."
    )
    assert len(rich_synopsis) >= 400
    dislike_synopsis = (
        "Suburban kitchen remodeling budget worksheets, tax deduction checklists, "
        "appliance warranty forms, and HOA fence paint regulations for modern "
        "homeowners."
    )

    with transaction() as con:
        con.execute("DELETE FROM reads")
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM sources")
        source_id = int(
            con.execute(
                "INSERT INTO sources(name,kind,url,weight,enabled) VALUES('Catalog Feed','rss','https://example.com/feed',1.0,1)"
            ).lastrowid
        )

        # Seed anchor rated reads so the profile has clear positive/negative poles.
        for idx in range(1, 5):
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) VALUES(?,?,?,?,?)",
                (
                    f"Orbital Relic Archive {idx}",
                    f"Anchor Positive {idx}",
                    5,
                    f"2026-01-0{idx}",
                    "goodreads_csv",
                ),
            )
        for idx in range(1, 4):
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) VALUES(?,?,?,?,?)",
                (
                    f"Homeowner Tax Ledger {idx}",
                    f"Anchor Negative {idx}",
                    1,
                    f"2026-01-1{idx}",
                    "goodreads_csv",
                ),
            )

        # A. Unmatched sparse import -> catalog_confidence=0.0 -> metadata_confidence=0.0, score=50.0.
        unmatched_id = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) "
                "VALUES('Orbital Relic Archive Unmatched','Anchor Positive 1',5,'2026-02-01','goodreads_csv')"
            ).lastrowid
        )

        # B. Verified read_metadata + unverified read_overlap candidate:
        #    unverified overlap must be skipped so verified read_metadata text & confidence win.
        verified_meta_read_id = int(
            con.execute(
                "INSERT INTO reads(title,author,isbn,rating,read_at,source) "
                "VALUES('Relics of the Star Archive','A. B. Cerenkov','9780316500008',5,'2026-02-02','goodreads_csv')"
            ).lastrowid
        )
        verified_meta_read = dict(
            con.execute(
                "SELECT * FROM reads WHERE id=?", (verified_meta_read_id,)
            ).fetchone()
        )
        con.execute(
            "INSERT INTO read_metadata(read_id,verified_work_id,identity_provider,"
            "identity_provider_id,identity_hash,description,description_kind,genres) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (
                verified_meta_read_id,
                "/works/OL500001W",
                "openlibrary",
                "/works/OL500001W",
                read_metadata_identity_hash(verified_meta_read),
                rich_synopsis,
                "synopsis",
                json.dumps(
                    [
                        "Science Fiction",
                        "Space Opera",
                        "First Contact",
                        "Xenolinguistics",
                    ]
                ),
            ),
        )
        unverified_overlap_cand_id = int(
            con.execute(
                "INSERT INTO candidates(source_id,title,author,description,genres,status,score,normalized_key) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (
                    source_id,
                    "Relics of the Star Archive",
                    "A.B. Cerenkov",
                    dislike_synopsis,
                    '["Personal Finance"]',
                    "rejected",
                    0.0,
                    normalize_key("Relics of the Star Archive", "A.B. Cerenkov"),
                ),
            ).lastrowid
        )
        con.execute(
            "INSERT OR REPLACE INTO candidate_quality(candidate_id,quality_status,quality_score,flags_json) "
            "VALUES(?,?,?,?)",
            (unverified_overlap_cand_id, "rejected", 0.0, '["read_overlap"]'),
        )

        # C. Stale read_metadata (identity_hash no longer matches after title/author/ISBN change) -> 0.0.
        stale_meta_read_id = int(
            con.execute(
                "INSERT INTO reads(title,author,isbn,rating,read_at,source) "
                "VALUES('Edited Title After Enrichment','Changed Author','9780140449136',5,'2026-02-03','goodreads_csv')"
            ).lastrowid
        )
        con.execute(
            "INSERT INTO read_metadata(read_id,verified_work_id,identity_provider,"
            "identity_provider_id,identity_hash,description,description_kind,genres) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (
                stale_meta_read_id,
                "/works/OL500002W",
                "openlibrary",
                "/works/OL500002W",
                "f" * 64,
                rich_synopsis,
                "synopsis",
                json.dumps(["Science Fiction", "Space Opera", "Archaeology"]),
            ),
        )

        # D. Negative-cache read_metadata (no verified_work_id or provider) -> 0.0.
        negative_meta_read_id = int(
            con.execute(
                "INSERT INTO reads(title,author,isbn,rating,read_at,source) "
                "VALUES('Orbital Relic Unresolved','Unknown Lookup','9780061120084',5,'2026-02-04','goodreads_csv')"
            ).lastrowid
        )
        negative_meta_read = dict(
            con.execute(
                "SELECT * FROM reads WHERE id=?", (negative_meta_read_id,)
            ).fetchone()
        )
        con.execute(
            "INSERT INTO read_metadata(read_id,verified_work_id,identity_provider,"
            "identity_provider_id,identity_hash,description,genres) VALUES(?,?,?,?,?,?,?)",
            (
                negative_meta_read_id,
                "",
                "",
                "",
                read_metadata_identity_hash(negative_meta_read),
                "",
                "[]",
            ),
        )

        # E. Formerly-verified candidate (work_id set, quality_score=0.0, later flagged read_overlap)
        #    matched via co-author + subtitle -> preserves 0.85 work_id confidence instead of collapsing to 50.0.
        verified_overlap_read_id = int(
            con.execute(
                "INSERT INTO reads(title,author,additional_authors,rating,read_at,source) "
                "VALUES('Orbital Relic Archive: Complete Edition','Primary Writer','Coauthor Match',5,'2026-02-05','goodreads_csv')"
            ).lastrowid
        )
        verified_overlap_cand_id = int(
            con.execute(
                "INSERT INTO candidates(source_id,title,author,description,genres,status,score,normalized_key) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (
                    source_id,
                    "Orbital Relic Archive",
                    "Coauthor Match",
                    rich_synopsis,
                    json.dumps(
                        [
                            "Science Fiction",
                            "Space Opera",
                            "First Contact",
                            "Xenolinguistics",
                        ]
                    ),
                    "rejected",
                    0.0,
                    normalize_key("Orbital Relic Archive", "Coauthor Match"),
                ),
            ).lastrowid
        )
        con.execute(
            "INSERT OR REPLACE INTO candidate_quality(candidate_id,quality_status,quality_score,work_id,provider,provider_id,flags_json) "
            "VALUES(?,?,?,?,?,?,?)",
            (
                verified_overlap_cand_id,
                "rejected",
                0.0,
                "/works/OL500005W",
                "openlibrary",
                "/works/OL500005W",
                '["read_overlap"]',
            ),
        )

    scores = asyncio.run(main.reading_history_scores(offset=0, limit=200))
    by_id = {entry["id"]: entry for entry in scores}

    assert by_id[unmatched_id]["metadata_confidence"] == 0.0
    assert by_id[unmatched_id]["algorithm_score"] == pytest.approx(50.0)

    assert by_id[verified_meta_read_id]["metadata_confidence"] == pytest.approx(1.0)
    assert by_id[verified_meta_read_id]["algorithm_score"] != pytest.approx(50.0)

    assert by_id[stale_meta_read_id]["metadata_confidence"] == 0.0
    assert by_id[stale_meta_read_id]["algorithm_score"] == pytest.approx(50.0)

    assert by_id[negative_meta_read_id]["metadata_confidence"] == 0.0
    assert by_id[negative_meta_read_id]["algorithm_score"] == pytest.approx(50.0)

    # 0.45 * 0.85 + 0.40 * 1.0 + 0.15 * 1.0 = 0.9325
    assert by_id[verified_overlap_read_id]["metadata_confidence"] == pytest.approx(
        0.9325
    )
    assert by_id[verified_overlap_read_id]["algorithm_score"] > 50.0

    # Verify on-demand ?ids=... queries also ground read_metadata and verified overlap confidence.
    target_ids = [
        verified_overlap_read_id,
        negative_meta_read_id,
        stale_meta_read_id,
        verified_meta_read_id,
        unmatched_id,
    ]
    ids_scores = asyncio.run(
        main.reading_history_scores(
            ids=[",".join(str(read_id) for read_id in target_ids)]
        )
    )
    assert [entry["id"] for entry in ids_scores] == target_ids
    assert {entry["id"]: entry for entry in ids_scores} == {
        read_id: by_id[read_id] for read_id in target_ids
    }


def test_reading_history_scores_ids_query_preserves_leave_one_out_math_order_and_unpersisted_vectors(
    database, monkeypatch
):
    _seed_reads(520)
    read_vector_computations = 0
    real_cached_vectors = main.cached_vectors

    async def counting_cached_vectors(
        embedder,
        entity_type,
        items,
        *,
        force=False,
        persist=True,
        expected_dimensions=None,
    ):
        nonlocal read_vector_computations
        if entity_type == "read":
            read_vector_computations += 1
        return await real_cached_vectors(
            embedder,
            entity_type,
            items,
            force=force,
            persist=persist,
            expected_dimensions=expected_dimensions,
        )

    monkeypatch.setattr(main, "cached_vectors", counting_cached_vectors)

    with main.connect() as con:
        all_ids = [
            int(row["id"])
            for row in con.execute(
                "SELECT id FROM reads ORDER BY COALESCE(read_at,created_at) DESC,id DESC"
            ).fetchall()
        ]
    assert len(all_ids) == 520

    # Custom order with duplicates and a missing ID to verify deduplicated request ordering.
    visible_30_ids = list(reversed(all_ids[:30]))
    query_tokens = [
        f"{visible_30_ids[0]},{visible_30_ids[1]}",
        str(visible_30_ids[0]),
        "999999",
        ",".join(str(item_id) for item_id in visible_30_ids[2:]),
    ]
    query_string = "&".join(f"ids={token}" for token in query_tokens)

    with TestClient(main.app) as client:
        headers = authenticated_headers()
        visible_response = client.get(
            f"/api/reading-history/scores?{query_string}",
            headers=headers,
        )
        assert visible_response.status_code == 200
        visible_scores = visible_response.json()
        assert [entry["id"] for entry in visible_scores] == visible_30_ids
        assert read_vector_computations == 1

        # Subsequent 200-ID batch reuses _RATED_READ_VECTOR_CACHE without recomputing read vectors.
        batch_200_ids = all_ids[30:230]
        batch_response = client.get(
            f"/api/reading-history/scores?ids={','.join(str(i) for i in batch_200_ids)}",
            headers=headers,
        )
        assert batch_response.status_code == 200
        batch_scores = batch_response.json()
        assert [entry["id"] for entry in batch_scores] == batch_200_ids
        assert read_vector_computations == 1

        # Verify exact leave-one-out parity with rank_candidates and zero persisted read_candidate vectors.
        with main.connect() as con:
            persisted_virtual = con.execute(
                "SELECT COUNT(*) AS n FROM embeddings WHERE entity_type='read_candidate'"
            ).fetchone()["n"]
            assert persisted_virtual == 0

            rows_by_id = {
                int(row["id"]): dict(row)
                for row in con.execute(
                    "SELECT id,title,author,rating,read_at,source,created_at FROM reads"
                ).fetchall()
            }
            rated_reads = [
                dict(row)
                for row in con.execute(
                    "SELECT * FROM reads WHERE rating BETWEEN 1 AND 5 ORDER BY id"
                ).fetchall()
            ]

        embedder = get_embedder("local", "local-hash-v1", "", "")
        read_vectors = asyncio.run(real_cached_vectors(embedder, "read", rated_reads))
        virtual_candidates = [
            {
                "id": -item_id,
                "title": rows_by_id[item_id]["title"],
                "author": rows_by_id[item_id]["author"],
                "description": "",
                "genres": "[]",
                "source_weight": 1,
                "catalog_confidence": 0.0,
            }
            for item_id in visible_30_ids
        ]
        candidate_vectors = asyncio.run(
            real_cached_vectors(
                embedder, "read_candidate", virtual_candidates, persist=False
            )
        )
        expected = {
            -int(entry["id"]): entry["score"]
            for entry in rank_candidates(
                rated_reads,
                read_vectors,
                virtual_candidates,
                candidate_vectors,
                exclude_candidate_identity=True,
            )
        }
        assert {
            entry["id"]: entry["algorithm_score"] for entry in visible_scores
        } == expected

        # Editing a read's rating via PUT /api/reading-history/{id} invalidates the vector cache key.
        edited_id = visible_30_ids[0]
        update_res = client.put(
            f"/api/reading-history/{edited_id}",
            json={"rating": 1},
            headers=headers,
        )
        assert update_res.status_code == 200

        refreshed_response = client.get(
            f"/api/reading-history/scores?ids={','.join(str(i) for i in visible_30_ids)}",
            headers=headers,
        )
        assert refreshed_response.status_code == 200
        assert read_vector_computations == 2


def test_reading_history_scores_rejects_invalid_ids_with_http_400(database):
    _seed_reads(5)
    too_many_ids = ",".join(str(index) for index in range(1, 202))
    with TestClient(main.app) as client:
        headers = authenticated_headers()
        for invalid_query in (
            "ids=",
            "ids=0",
            "ids=-4",
            "ids=1.5",
            "ids=abc",
            "ids=01",
            "ids=1,,2",
            "ids=9223372036854775808",
            f"ids={too_many_ids}",
        ):
            response = client.get(
                f"/api/reading-history/scores?{invalid_query}",
                headers=headers,
            )
            assert response.status_code == 400, invalid_query


def test_reading_history_and_scores_respect_decoupled_work_id_and_verified_isbn(
    database,
):
    rich_synopsis = (
        "Deep space archaeology aboard orbital ruins uncovers ancient alien "
        "artifacts, interstellar diplomacy, linguistic puzzles, and first-contact "
        "mysteries across a fractured galactic civilization of sentient starships, "
        "forgotten jumpgates, and archival monastic orders preserving lost "
        "astronomical cartography, relic translation matrices, and diplomatic "
        "treaties across contested frontier star systems and deep-time vaults."
    )
    with transaction() as con:
        con.execute("DELETE FROM reads")
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM sources")
        source_id = int(
            con.execute(
                "INSERT INTO sources(name,kind,url,weight,enabled) VALUES('Decoupled Feed','rss','https://example.com/decoupled',1.0,1)"
            ).lastrowid
        )
        con.execute(
            "INSERT INTO recommendation_runs(id,policy,policy_version,candidate_count,created_at) "
            "VALUES('run-decoupled','discover','v1',2,'2026-02-10T10:00:00Z')"
        )
        for idx in range(1, 5):
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) VALUES(?,?,?,?,?)",
                (
                    f"Orbital Relic Archive {idx}",
                    f"Anchor Positive {idx}",
                    5,
                    f"2026-01-0{idx}",
                    "goodreads_csv",
                ),
            )
        for idx in range(1, 4):
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) VALUES(?,?,?,?,?)",
                (
                    f"Homeowner Tax Ledger {idx}",
                    f"Anchor Negative {idx}",
                    1,
                    f"2026-01-1{idx}",
                    "goodreads_csv",
                ),
            )

        # 1. Edition-backed Open Library candidate with work_id='' and openlibrary_work_id='/works/OL999991W'
        edition_read_id = int(
            con.execute(
                "INSERT INTO reads(title,author,openlibrary_work_id,rating,read_at,source) "
                "VALUES('The Book of the New Sun','Gene Wolfe','/works/OL999991W',5,'2026-02-11','goodreads_csv')"
            ).lastrowid
        )
        edition_cand_id = int(
            con.execute(
                "INSERT INTO candidates(source_id,title,author,description,genres,status,score,normalized_key) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (
                    source_id,
                    "Le Livre du Nouveau Soleil",
                    "Gene Wolfe",
                    rich_synopsis,
                    json.dumps(["Science Fiction", "Space Opera", "Far Future", "Relics"]),
                    "rejected",
                    0.0,
                    normalize_key("Le Livre du Nouveau Soleil", "Gene Wolfe"),
                ),
            ).lastrowid
        )
        con.execute(
            "INSERT OR REPLACE INTO candidate_quality("
            "candidate_id,quality_status,quality_score,work_id,openlibrary_work_id,"
            "provider,provider_id,audit_version,flags_json"
            ") VALUES(?,?,?,?,?,?,?,?,?)",
            (
                edition_cand_id,
                "rejected",
                0.0,
                "",
                "/works/OL999991W",
                "openlibrary",
                "/books/OL111111M",
                "candidate-quality-v6",
                '["read_overlap"]',
            ),
        )
        con.execute(
            "INSERT INTO recommendation_impressions(run_id,candidate_id,rank,score,propensity,presented_at) "
            "VALUES('run-decoupled',?,1,86.4,1.0,'2026-02-10T10:00:00Z')",
            (edition_cand_id,),
        )

        # 2. v6 candidate with unverified catalog ISBN (isbn_verified=0) must NOT match an unrelated read by ISBN.
        unverified_isbn_read_id = int(
            con.execute(
                "INSERT INTO reads(title,author,isbn,rating,read_at,source) "
                "VALUES('Distinct Read Edition','Distinct Author','9780553283686',5,'2026-02-12','goodreads_csv')"
            ).lastrowid
        )
        unverified_isbn_cand_id = int(
            con.execute(
                "INSERT INTO candidates(source_id,title,author,description,genres,status,score,normalized_key) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (
                    source_id,
                    "Unrelated Catalog Omnibus",
                    "Different Writer",
                    rich_synopsis,
                    json.dumps(["Science Fiction", "Space Opera", "Far Future", "Relics"]),
                    "recommended",
                    77.5,
                    normalize_key("Unrelated Catalog Omnibus", "Different Writer"),
                ),
            ).lastrowid
        )
        con.execute(
            "INSERT OR REPLACE INTO candidate_quality("
            "candidate_id,quality_status,quality_score,isbn13,isbn_verified,"
            "provider,provider_id,audit_version"
            ") VALUES(?,?,?,?,?,?,?,?)",
            (
                unverified_isbn_cand_id,
                "accepted",
                0.94,
                "9780553283686",
                0,
                "openlibrary",
                "/works/OL888888W",
                "candidate-quality-v6",
            ),
        )
        con.execute(
            "INSERT INTO recommendation_impressions(run_id,candidate_id,rank,score,propensity,presented_at) "
            "VALUES('run-decoupled',?,2,77.5,1.0,'2026-02-10T10:00:00Z')",
            (unverified_isbn_cand_id,),
        )

    history = main.reading_history()
    rank_by_id = {entry["id"]: entry["rank_score"] for entry in history}
    assert rank_by_id[edition_read_id] == pytest.approx(86.4)
    assert rank_by_id[unverified_isbn_read_id] is None

    scores = asyncio.run(
        main.reading_history_scores(
            ids=[f"{edition_read_id},{unverified_isbn_read_id}"]
        )
    )
    score_by_id = {entry["id"]: entry for entry in scores}
    assert score_by_id[edition_read_id]["metadata_confidence"] == pytest.approx(0.9325)
    assert score_by_id[edition_read_id]["algorithm_score"] > 50.0
    assert score_by_id[unverified_isbn_read_id]["metadata_confidence"] == 0.0
    assert score_by_id[unverified_isbn_read_id]["algorithm_score"] == pytest.approx(50.0)


def test_rated_read_vector_cache_stores_immutable_read_profile_without_full_rows(
    database, monkeypatch
):
    from afterword_engine.read_profile import ReadProfile

    _seed_reads(240)
    prepare_calls = 0
    real_prepare = main.prepare_read_profile

    def counting_prepare(reads, read_vectors, *, retain_full_rows=True):
        nonlocal prepare_calls
        prepare_calls += 1
        return real_prepare(reads, read_vectors, retain_full_rows=retain_full_rows)

    monkeypatch.setattr(main, "prepare_read_profile", counting_prepare)

    first = asyncio.run(main.reading_history_scores(offset=0, limit=200))
    second = asyncio.run(main.reading_history_scores(offset=200, limit=200))
    assert len(first) == 200
    assert len(second) == 40
    assert prepare_calls == 1
    assert len(main._RATED_READ_VECTOR_CACHE) == 1

    cached_profile = next(iter(main._RATED_READ_VECTOR_CACHE.values()))
    assert isinstance(cached_profile, ReadProfile)
    assert cached_profile.size == 240
    assert cached_profile.history_rows is None
    assert cached_profile.all_matrix.flags.writeable is False
    assert cached_profile.pos_matrix.flags.writeable is False
    assert cached_profile.neg_matrix.flags.writeable is False
    assert cached_profile.rating_values.flags.writeable is False
    assert cached_profile.read_ordinals.flags.writeable is False
    assert cached_profile.words is not None
    assert cached_profile.words._matrix.data.flags.writeable is False


def test_reading_history_scores_additional_authors_invalidates_profile_cache_and_matches_coauthor_math(
    database, monkeypatch
):
    with transaction() as con:
        con.execute("DELETE FROM reads")
        con.execute("DELETE FROM embeddings")
        r1_id = int(
            con.execute(
                "INSERT INTO reads(title,author,additional_authors,rating,read_at,source) "
                "VALUES('The Talisman','Stephen King','',5,'2026-02-01','goodreads_csv')"
            ).lastrowid
        )
        r2_id = int(
            con.execute(
                "INSERT INTO reads(title,author,additional_authors,rating,read_at,source) "
                "VALUES('Ghost Story','Peter Straub','',5,'2026-02-10','goodreads_csv')"
            ).lastrowid
        )
        con.execute(
            "INSERT INTO reads(title,author,additional_authors,rating,read_at,source) "
            "VALUES('Baseline Book','Unrelated Writer','',2,'2026-01-15','goodreads_csv')"
        )
        # Seed catalog descriptions so metadata_confidence > 0 and leave-one-out author_delta affects algorithm_score.
        source_id = int(
            con.execute("SELECT id FROM sources WHERE is_default=1 LIMIT 1").fetchone()[0]
        )
        for title, author in (("The Talisman", "Stephen King"), ("Ghost Story", "Peter Straub")):
            cid = int(
                con.execute(
                    "INSERT INTO candidates(source_id,title,author,description,genres,status,score,normalized_key) "
                    "VALUES(?,?,?,?,?,'read',75.0,?)",
                    (
                        source_id,
                        title,
                        author,
                        "Detailed literary horror novel synopsis " + ("word " * 50),
                        '["Horror","Fiction"]',
                        normalize_key(title, author),
                    ),
                ).lastrowid
            )
            con.execute(
                "INSERT OR REPLACE INTO candidate_quality(candidate_id,quality_status,quality_score,metadata_confidence) "
                "VALUES(?,?,?,?)",
                (cid, "accepted", 0.92, 0.95),
            )

    prepare_calls = 0
    real_prepare = main.prepare_read_profile

    def counting_prepare(reads, read_vectors, **kwargs):
        nonlocal prepare_calls
        prepare_calls += 1
        return real_prepare(reads, read_vectors, **kwargs)

    monkeypatch.setattr(main, "prepare_read_profile", counting_prepare)

    before_scores = {
        entry["id"]: entry["algorithm_score"]
        for entry in asyncio.run(main.reading_history_scores(offset=0, limit=20))
    }
    assert prepare_calls == 1
    # Cached call without mutations reuses the prepared ReadProfile.
    asyncio.run(main.reading_history_scores(offset=0, limit=20))
    assert prepare_calls == 1

    # Adding Peter Straub to reads.additional_authors on The Talisman invalidates _RATED_READ_VECTOR_CACHE
    # and raises leave-one-out algorithm_score on both co-authored works.
    with transaction() as con:
        con.execute(
            "UPDATE reads SET additional_authors='Peter Straub' WHERE id=?",
            (r1_id,),
        )

    after_scores = {
        entry["id"]: entry["algorithm_score"]
        for entry in asyncio.run(main.reading_history_scores(offset=0, limit=20))
    }
    assert prepare_calls == 2
    assert after_scores[r2_id] > before_scores[r2_id]
    assert after_scores[r1_id] > before_scores[r1_id]


def test_reading_history_returns_page_count_and_verified_genres(database):
    with transaction() as con:
        con.execute("DELETE FROM reads")
        con.execute("DELETE FROM read_metadata")

        verified_id = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,isbn,source,openlibrary_work_id,page_count) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (
                    "The Left Hand of Darkness",
                    "Ursula K. Le Guin",
                    5,
                    "2025-02-28",
                    "9780441478125",
                    "manual",
                    "/works/OL59863W",
                    304,
                ),
            ).lastrowid
        )
        stale_hash_id = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source,openlibrary_work_id,page_count) "
                "VALUES(?,?,?,?,?,?,?)",
                (
                    "Piranesi",
                    "Susanna Clarke",
                    4.5,
                    "2025-03-14",
                    "manual",
                    "/works/OL20829402W",
                    0,
                ),
            ).lastrowid
        )
        missing_meta_id = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source,page_count) "
                "VALUES(?,?,?,?,?,?)",
                (
                    "Exhalation",
                    "Ted Chiang",
                    4.5,
                    "2025-02-11",
                    "manual",
                    None,
                ),
            ).lastrowid
        )

        verified_row = dict(
            con.execute("SELECT * FROM reads WHERE id=?", (verified_id,)).fetchone()
        )
        con.execute(
            "INSERT INTO read_metadata("
            "read_id,verified_work_id,identity_provider,identity_provider_id,"
            "identity_hash,description,genres"
            ") VALUES(?,?,?,?,?,?,?)",
            (
                verified_id,
                "/works/OL59863W",
                "openlibrary",
                "/works/OL59863W",
                read_metadata_identity_hash(verified_row),
                "An envoy visits Winter.",
                json.dumps(
                    [
                        "Science Fiction",
                        "nyt:hardcover-fiction=2020-01-01",
                        "Classic Literature",
                    ]
                ),
            ),
        )
        con.execute(
            "INSERT INTO read_metadata("
            "read_id,verified_work_id,identity_provider,identity_provider_id,"
            "identity_hash,description,genres"
            ") VALUES(?,?,?,?,?,?,?)",
            (
                stale_hash_id,
                "/works/OL20829402W",
                "openlibrary",
                "/works/OL20829402W",
                "stale-identity-hash",
                "Old description.",
                json.dumps(["Fantasy", "Mystery"]),
            ),
        )

    with TestClient(main.app) as client:
        response = client.get("/api/reading-history", headers=authenticated_headers())
        assert response.status_code == 200
        by_id = {entry["id"]: entry for entry in response.json()}

    assert by_id[verified_id]["page_count"] == 304
    assert by_id[verified_id]["genres"] == ["Science Fiction", "Classic Literature"]

    assert by_id[stale_hash_id]["page_count"] is None
    assert by_id[stale_hash_id]["genres"] == []

    assert by_id[missing_meta_id]["page_count"] is None
    assert by_id[missing_meta_id]["genres"] == []


def test_reading_history_returns_verified_cover_url_and_omits_unverified_or_invalid(
    database,
):
    with transaction() as con:
        con.execute("DELETE FROM reads")
        con.execute("DELETE FROM read_metadata")

        verified_https_id = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,isbn,source,openlibrary_work_id) "
                "VALUES(?,?,?,?,?,?,?)",
                (
                    "The Left Hand of Darkness",
                    "Ursula K. Le Guin",
                    5,
                    "2026-03-14",
                    "9780441478125",
                    "manual",
                    "/works/OL59863W",
                ),
            ).lastrowid
        )
        invalid_scheme_id = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source,openlibrary_work_id) "
                "VALUES(?,?,?,?,?,?)",
                (
                    "Invalid Cover Scheme",
                    "Test Author",
                    4,
                    "2026-03-15",
                    "manual",
                    "/works/OL11111W",
                ),
            ).lastrowid
        )
        empty_cover_id = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source,openlibrary_work_id) "
                "VALUES(?,?,?,?,?,?)",
                (
                    "Empty Cover",
                    "Test Author",
                    4,
                    "2026-03-16",
                    "manual",
                    "/works/OL22222W",
                ),
            ).lastrowid
        )
        stale_hash_id = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source,openlibrary_work_id) "
                "VALUES(?,?,?,?,?,?)",
                (
                    "Stale Metadata Book",
                    "Test Author",
                    4,
                    "2026-03-17",
                    "manual",
                    "/works/OL33333W",
                ),
            ).lastrowid
        )
        no_meta_id = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) VALUES(?,?,?,?,?)",
                ("No Metadata Book", "Test Author", 4, "2026-03-18", "manual"),
            ).lastrowid
        )

        for read_id, work_id, cover_url, stale in [
            (
                verified_https_id,
                "/works/OL59863W",
                "https://covers.openlibrary.org/b/id/12345-M.jpg",
                False,
            ),
            (
                invalid_scheme_id,
                "/works/OL11111W",
                "javascript:alert(1)",
                False,
            ),
            (
                empty_cover_id,
                "/works/OL22222W",
                "http://[bad",
                False,
            ),
            (
                stale_hash_id,
                "/works/OL33333W",
                "https://covers.openlibrary.org/b/id/99999-M.jpg",
                True,
            ),
        ]:
            row = dict(
                con.execute("SELECT * FROM reads WHERE id=?", (read_id,)).fetchone()
            )
            con.execute(
                "INSERT INTO read_metadata("
                "read_id,verified_work_id,identity_provider,identity_provider_id,"
                "identity_hash,description,genres,cover_url"
                ") VALUES(?,?,?,?,?,?,?,?)",
                (
                    read_id,
                    work_id,
                    "openlibrary",
                    work_id,
                    "stale-hash" if stale else read_metadata_identity_hash(row),
                    "Description",
                    "[]",
                    cover_url,
                ),
            )

    with TestClient(main.app) as client:
        response = client.get("/api/reading-history", headers=authenticated_headers())
        assert response.status_code == 200
        by_id = {entry["id"]: entry for entry in response.json()}

    assert (
        by_id[verified_https_id]["cover_url"]
        == "https://covers.openlibrary.org/b/id/12345-M.jpg"
    )
    assert by_id[invalid_scheme_id]["cover_url"] is None
    assert by_id[empty_cover_id]["cover_url"] is None
    assert by_id[stale_hash_id]["cover_url"] is None
    assert by_id[no_meta_id]["cover_url"] is None


def test_reading_history_handles_missing_read_metadata_table_for_cover_url(database):
    with transaction() as con:
        con.execute("DELETE FROM reads")
        read_id = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) VALUES(?,?,?,?,?)",
                ("Legacy Read", "Legacy Author", 5, "2026-03-10", "manual"),
            ).lastrowid
        )
        con.execute("DROP TABLE read_metadata")

    with TestClient(main.app) as client:
        response = client.get("/api/reading-history", headers=authenticated_headers())
        assert response.status_code == 200
        by_id = {entry["id"]: entry for entry in response.json()}

    assert by_id[read_id]["cover_url"] is None
    assert by_id[read_id]["genres"] == []

