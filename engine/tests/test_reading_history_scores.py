import asyncio
import logging
from pathlib import Path
import sqlite3

import pytest
from fastapi.testclient import TestClient

from auth_helpers import authenticated_headers
from afterword_engine import main, profiles
from afterword_engine.config import settings
from afterword_engine.database import initialize, transaction
from afterword_engine.embeddings import get_embedder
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
            if "FROM reads WHERE rating BETWEEN 1 AND 5" in sql:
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
                "SELECT * FROM reads WHERE rating BETWEEN 1 AND 5 ORDER BY id"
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


def test_reading_history_and_scores_reconcile_variants_verified_metadata_and_sparse_confidence(
    database, monkeypatch
):
    from afterword_engine.database import normalize_key
    from afterword_engine.identity import read_metadata_identity_hash

    with transaction() as con:
        con.execute("DELETE FROM reads")
        con.execute("DELETE FROM candidates")
        source_id = con.execute(
            "INSERT INTO sources(name,url,kind,enabled,weight) "
            "VALUES('Curated Shelf','https://example.com/curated','web',1,1.0)"
        ).lastrowid

        # Anchor positive profile read so similar synopses score well above 50.
        anchor_desc = (
            "An atmospheric speculative novel about labyrinthine halls, Classical statues, "
            "oceanic tides flooding marble vestibules, solitary scholarship, and memory."
        ) * 3
        anchor_read = con.execute(
            "INSERT INTO reads(title,author,rating,read_at,isbn,source) "
            "VALUES(?,?,?,?,?,?)",
            (
                "Anchor Labyrinth",
                "Anchor Author",
                5.0,
                "2026-01-05",
                "9780143127550",
                "goodreads_csv",
            ),
        ).lastrowid
        anchor_row = dict(con.execute("SELECT * FROM reads WHERE id=?", (anchor_read,)).fetchone())
        con.execute(
            "INSERT INTO read_metadata(read_id,verified_work_id,identity_provider,"
            "identity_provider_id,identity_hash,description,genres) VALUES(?,?,?,?,?,?,?)",
            (
                anchor_read,
                "/works/OL10000001W",
                "openlibrary",
                "/works/OL10000001W",
                read_metadata_identity_hash(anchor_row),
                anchor_desc,
                '["Fantasy","Speculative Fiction","Mystery","Literary Fiction"]',
            ),
        )

        # 1. Subtitle + co-author variant of a scored prior recommendation.
        cand_sub = con.execute(
            "INSERT INTO candidates(title,author,description,genres,score,status,source_id,normalized_key) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (
                "This Is How You Lose the Time War: The Letters of Red and Blue",
                "Max Gladstone & Amal El-Mohtar",
                anchor_desc,
                '["Fantasy","Humor","Speculative Fiction","Fiction"]',
                87.4,
                "recommended",
                source_id,
                normalize_key(
                    "This Is How You Lose the Time War: The Letters of Red and Blue",
                    "Max Gladstone & Amal El-Mohtar",
                ),
            ),
        ).lastrowid
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.95 WHERE candidate_id=?",
            (cand_sub,),
        )
        read_coauthor = con.execute(
            "INSERT INTO reads(title,author,additional_authors,rating,read_at,source) "
            "VALUES(?,?,?,?,?,?)",
            (
                "This Is How You Lose the Time War",
                "Amal El-Mohtar",
                "Max Gladstone",
                5.0,
                "2026-02-01",
                "goodreads_csv",
            ),
        ).lastrowid

        # 2. Decoupled Open Library work-ID variant of a prior Google Books recommendation.
        cand_work = con.execute(
            "INSERT INTO candidates(title,author,description,genres,score,status,source_id,normalized_key) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (
                "Solaris (Translated Edition)",
                "Stanislaw Lem",
                anchor_desc,
                '["Science Fiction","Speculative Fiction","Classics","Philosophy"]',
                91.2,
                "saved",
                source_id,
                normalize_key("Solaris (Translated Edition)", "Stanislaw Lem"),
            ),
        ).lastrowid
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.92,"
            "provider='google_books',work_id='',openlibrary_work_id='/works/OL14904848W' WHERE candidate_id=?",
            (cand_work,),
        )
        read_work = con.execute(
            "INSERT INTO reads(title,author,rating,read_at,isbn,source) VALUES(?,?,?,?,?,?)",
            ("Solaris", "Stanisław Lem", 4.0, "2026-02-05", "9780156027601", "goodreads_csv"),
        ).lastrowid
        read_work_row = dict(con.execute("SELECT * FROM reads WHERE id=?", (read_work,)).fetchone())
        con.execute(
            "INSERT INTO read_metadata(read_id,verified_work_id,identity_provider,"
            "identity_provider_id,identity_hash,description,genres) VALUES(?,?,?,?,?,?,?)",
            (
                read_work,
                "/works/OL14904848W",
                "openlibrary",
                "/works/OL14904848W",
                read_metadata_identity_hash(read_work_row),
                anchor_desc,
                '["Science Fiction","Classics"]',
            ),
        )

        # Unrelated candidate sharing an unverified v6 work-bag ISBN with read_verified_meta
        # must NOT attach a false prior rank_score.
        cand_unverified_isbn = con.execute(
            "INSERT INTO candidates(title,author,description,genres,score,status,source_id,normalized_key) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (
                "Unrelated Work Bag Volume",
                "Different Author",
                "Completely unrelated topic.",
                '["History"]',
                99.0,
                "recommended",
                source_id,
                normalize_key("Unrelated Work Bag Volume", "Different Author"),
            ),
        ).lastrowid
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',audit_version='candidate-quality-v6',"
            "isbn13='9781635575637',isbn_verified=0 WHERE candidate_id=?",
            (cand_unverified_isbn,),
        )

        # 3. Unmatched read WITH fresh verified read_metadata (no candidate row).
        read_verified_meta = con.execute(
            "INSERT INTO reads(title,author,rating,read_at,isbn,source) VALUES(?,?,?,?,?,?)",
            ("Anchor Labyrinth Companion", "Anchor Author", 5.0, "2026-02-10", "9781635575637", "goodreads_csv"),
        ).lastrowid
        verified_row = dict(
            con.execute("SELECT * FROM reads WHERE id=?", (read_verified_meta,)).fetchone()
        )
        con.execute(
            "INSERT INTO read_metadata(read_id,verified_work_id,identity_provider,"
            "identity_provider_id,identity_hash,description,genres) VALUES(?,?,?,?,?,?,?)",
            (
                read_verified_meta,
                "/works/OL20899838W",
                "openlibrary",
                "/works/OL20899838W",
                read_metadata_identity_hash(verified_row),
                anchor_desc,
                '["Fantasy","Speculative Fiction","Mystery","Literary Fiction"]',
            ),
        )

        # 4. Unmatched sparse read with unverified / stale metadata (no candidate row).
        read_sparse = con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source) VALUES(?,?,?,?,?)",
            ("Anchor Labyrinth Unenriched", "Anchor Author", 4.0, "2026-02-12", "goodreads_csv"),
        ).lastrowid
        con.execute(
            "INSERT INTO read_metadata(read_id,verified_work_id,identity_provider,"
            "identity_provider_id,identity_hash,description,genres) VALUES(?,?,?,?,?,?,?)",
            (
                read_sparse,
                "",
                "",
                "",
                "stale-or-unverified",
                anchor_desc,
                '["Fantasy","Mystery"]',
            ),
        )

        # 5. Solo-authored subtitled adaptation must NOT match the co-authored recommendation.
        read_adaptation = con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source) VALUES(?,?,?,?,?)",
            (
                "This Is How You Lose the Time War: The Stage Adaptation",
                "Amal El-Mohtar",
                4.0,
                "2026-02-15",
                "goodreads_csv",
            ),
        ).lastrowid

    impression_queries: list[str] = []
    real_connect = main.connect

    class ImpressionAuditingConnection:
        def __init__(self, inner: sqlite3.Connection):
            self._inner = inner

        def execute(self, sql: str, parameters=()):
            if "recommendation_impressions" in sql.casefold():
                impression_queries.append(sql)
            return self._inner.execute(sql, parameters)

        def __enter__(self):
            self._inner.__enter__()
            return self

        def __exit__(self, exc_type, exc, tb):
            return self._inner.__exit__(exc_type, exc, tb)

        def __getattr__(self, name: str):
            return getattr(self._inner, name)

    monkeypatch.setattr(main, "connect", lambda: ImpressionAuditingConnection(real_connect()))

    client = TestClient(main.app)
    headers = authenticated_headers()
    history_res = client.get("/api/reading-history", headers=headers)
    assert history_res.status_code == 200
    history_by_id = {item["id"]: item for item in history_res.json()}

    assert history_by_id[read_coauthor]["rank_score"] == 87.4
    assert history_by_id[read_work]["rank_score"] == 91.2
    assert history_by_id[read_verified_meta]["rank_score"] is None
    assert history_by_id[read_sparse]["rank_score"] is None
    assert history_by_id[read_adaptation]["rank_score"] is None

    scores_res = client.get("/api/reading-history/scores?offset=0&limit=20", headers=headers)
    assert scores_res.status_code == 200
    scores_by_id = {item["id"]: item for item in scores_res.json()}

    ids_res = client.get(
        f"/api/reading-history/scores?ids={read_sparse},{read_verified_meta},{read_coauthor}",
        headers=headers,
    )
    assert ids_res.status_code == 200
    ids_payload = ids_res.json()
    assert [item["id"] for item in ids_payload] == [
        read_sparse,
        read_verified_meta,
        read_coauthor,
    ]
    assert {item["id"]: item for item in ids_payload} == {
        read_id: scores_by_id[read_id]
        for read_id in (read_sparse, read_verified_meta, read_coauthor)
    }

    # History endpoints never load recommendation_impressions into memory.
    assert impression_queries == []

    # Variant candidate match and verified read_metadata receive high metadata_confidence and non-neutral scores.
    assert scores_by_id[read_coauthor]["metadata_confidence"] >= 0.9
    assert scores_by_id[read_verified_meta]["metadata_confidence"] >= 0.95
    assert scores_by_id[read_verified_meta]["algorithm_score"] > 55.0
    assert (
        scores_by_id[read_verified_meta]["algorithm_score"]
        > scores_by_id[read_sparse]["algorithm_score"]
    )
    assert not any(
        "catalog details are sparse" in reason
        for reason in scores_by_id[read_verified_meta]["algorithm_explanation"]
    )

    # Sparse unverified read receives explicit catalog_confidence=0.0, shrinking to neutral 50.0.
    assert scores_by_id[read_sparse]["metadata_confidence"] == 0.0
    assert scores_by_id[read_sparse]["algorithm_score"] == 50.0
    assert any(
        "Ranking confidence reduced because catalog details are sparse" in reason
        for reason in scores_by_id[read_sparse]["algorithm_explanation"]
    )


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


