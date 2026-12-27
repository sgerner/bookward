"""Tests for offloading synchronous scoring, embedding, and reading-history stages to worker threads."""

from __future__ import annotations

import asyncio
import gc
import hashlib
import json
import threading
import uuid
from pathlib import Path

import httpx
import pytest
import respx

from afterword_engine import (
    backups,
    database as db_module,
    ingestion,
    interaction_personalization,
    jobs,
    main,
    profiles,
    ranking,
    scoring,
    scoring_evidence,
)
from afterword_engine.config import settings
from afterword_engine.database import (
    RestoreEpochError,
    bind_request_restore_epoch,
    connect,
    current_restore_epoch,
    database_lock,
    initialize,
    reset_profile_history,
    row,
    rows,
    transaction,
)
from afterword_engine.embeddings import (
    LocalHashingEmbedder,
    OllamaEmbedder,
    OpenAICompatibleEmbedder,
)
from afterword_engine.identity import read_metadata_identity_hash
from afterword_engine.jobs import enqueue_job, worker_loop
from afterword_engine.publication_year_metadata import attach_publication_years
from afterword_engine.tenancy import (
    current_profile_id,
    profile_database_path,
    profile_scope,
)


GENRES_POOL = (
    ["Science Fiction", "Space Opera", "Classic"],
    ["Literary Fiction", "Historical", "Drama"],
    ["Mystery", "Noir", "Crime"],
    ["Fantasy", "Epic Fantasy", "Magic"],
    ["Nonfiction", "History", "Biography"],
    ["Philosophy", "Essays", "Politics"],
    ["Cyberpunk", "Thriller", "Speculative"],
    ["Horror", "Gothic", "Supernatural"],
)


def _fresh_cred() -> str:
    return f"cred-{uuid.uuid4().hex}"


@pytest.fixture()
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    main._RATED_READ_VECTOR_CACHE.clear()
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    monkeypatch.setattr(settings, "backup_dir", str(tmp_path / "backups"))
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)
    profiles.initialize_auth()
    if profiles.account_count() == 0:
        profiles.create_first_admin("owner", _fresh_cred())
    initialize(seed_demo=False)
    yield tmp_path
    main._RATED_READ_VECTOR_CACHE.clear()


def _provenance_payload(work_id: str, year: int) -> tuple[str, str]:
    rel = f"{year:04d}-01-01"
    sha = hashlib.sha256(rel.encode("utf-8")).hexdigest()
    fp = {
        "provider": "openlibrary",
        "provider_id": work_id,
        "source_field": "first_publish_year",
        "value_sha256": sha,
    }
    source_payload = json.dumps(
        {
            "field": "release_date",
            "field_provenance": fp,
            "payload": {
                "key": work_id,
                "publication_date": str(year),
                "publication_date_source_field": "first_publish_year",
            },
        }
    )
    meta_prov = json.dumps({"fields": {"release_date": fp}})
    return source_payload, meta_prov


def _seed_profile_catalog(
    profile_id: str,
    n_reads: int,
    n_candidates: int,
    *,
    seed_offset: int = 0,
    with_goodreads_shelves: bool = False,
) -> None:
    with profile_scope(profile_id):
        initialize(seed_demo=False)
        with transaction() as con:
            source_id = con.execute(
                "INSERT INTO sources(name,url,enabled,weight) VALUES(?,?,1,1.2)",
                (f"Source-{seed_offset}", f"https://example.test/feed-{seed_offset}"),
            ).lastrowid
            read_meta = []
            prov_rows = []
            qual_rows = []
            for i in range(n_reads):
                genres = json.dumps(GENRES_POOL[(i + seed_offset) % len(GENRES_POOL)])
                year = 1950 + ((i * 7 + seed_offset) % 70)
                rating = 5 if year < 1980 else (((i * 3 + seed_offset) % 4) + 1)
                work_id = f"/works/OL{100000 + seed_offset * 2000 + i}W"
                theme_word = GENRES_POOL[(i * 5 + seed_offset) % len(GENRES_POOL)][
                    i % 3
                ]
                title = f"Read {theme_word} Chronicle {seed_offset}-{i} Topic {(i * 11 + seed_offset) % 23}"
                author = f"Author {(i + seed_offset) % 45}"
                rid = con.execute(
                    "INSERT INTO reads(title,author,rating,read_at,source,openlibrary_work_id) "
                    "VALUES(?,?,?,?,?,?)",
                    (
                        title,
                        author,
                        rating,
                        f"202{(i % 5) + 1}-0{(i % 9) + 1}-15",
                        "goodreads",
                        work_id,
                    ),
                ).lastrowid
                id_hash = read_metadata_identity_hash(
                    {
                        "title": title,
                        "author": author,
                        "isbn": "",
                        "openlibrary_work_id": work_id,
                    }
                )
                sp, mp = _provenance_payload(work_id, year)
                read_meta.append(
                    (
                        rid,
                        work_id,
                        "openlibrary",
                        work_id,
                        id_hash,
                        f"Reader synopsis for book {i} covering motif {(i + seed_offset) % 17} "
                        * 4,
                        genres,
                        f"{year:04d}-01-01",
                        mp,
                    )
                )
                prov_rows.append(
                    ("read", rid, "release_date", "openlibrary", work_id, 0.95, sp)
                )
            con.executemany(
                "INSERT INTO read_metadata(read_id,verified_work_id,identity_provider,"
                "identity_provider_id,identity_hash,description,genres,release_date,metadata_provenance) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                read_meta,
            )

            shelf_rows = []
            for j in range(n_candidates):
                genres = json.dumps(
                    GENRES_POOL[(j * 2 + seed_offset) % len(GENRES_POOL)]
                )
                year = 1945 + ((j * 11 + seed_offset) % 75)
                work_id = f"/works/OL{900000 + seed_offset * 2000 + j}W"
                title = f"Candidate {seed_offset}-{j}"
                author = f"Author {(j * 3 + seed_offset) % 60}"
                cid = con.execute(
                    "INSERT INTO candidates(source_id,title,author,description,genres,"
                    "normalized_key,status,release_date) VALUES(?,?,?,?,?,?,?,?)",
                    (
                        source_id,
                        title,
                        author,
                        f"Catalog description for candidate {j} exploring theme {(j + seed_offset) % 23} "
                        * 5,
                        genres,
                        f"{title.casefold()}::{author.casefold()}",
                        "new",
                        f"{year:04d}-01-01",
                    ),
                ).lastrowid
                sp, _ = _provenance_payload(work_id, year)
                qual_rows.append(
                    (cid, "accepted", 0.92, work_id, "openlibrary", work_id)
                )
                prov_rows.append(
                    ("candidate", cid, "release_date", "openlibrary", work_id, 0.95, sp)
                )
                if with_goodreads_shelves and j == 0:
                    shelf_rows.append(("to-read", title, author, "", "", work_id))
                elif with_goodreads_shelves and j == 1:
                    shelf_rows.append(
                        ("currently-reading", title, author, "", "", work_id)
                    )
            con.executemany(
                "INSERT INTO candidate_quality(candidate_id,quality_status,quality_score,"
                "work_id,provider,provider_id) VALUES(?,?,?,?,?,?) "
                "ON CONFLICT(candidate_id) DO UPDATE SET "
                "quality_status=excluded.quality_status,quality_score=excluded.quality_score,"
                "work_id=excluded.work_id,provider=excluded.provider,provider_id=excluded.provider_id",
                qual_rows,
            )
            con.executemany(
                "INSERT INTO metadata_field_provenance(entity_type,entity_id,field,"
                "provider,provider_id,confidence,source_payload) VALUES(?,?,?,?,?,?,?)",
                prov_rows,
            )
            if shelf_rows:
                con.executemany(
                    "INSERT INTO goodreads_shelf_items(shelf,title,author,additional_authors,"
                    "isbn,openlibrary_work_id) VALUES(?,?,?,?,?,?)",
                    shelf_rows,
                )


def _session_headers(account_id: str) -> dict[str, str]:
    profiles.update_password(account_id, _fresh_cred())
    created = profiles.create_session(account_id)
    session_val = created[0] if isinstance(created, tuple) else created["token"]
    return {"x-bookward-session": session_val}


async def _measure_loop_and_health(client: httpx.AsyncClient, coro_factory):
    loop = asyncio.get_running_loop()
    tick_stalls_ms: list[float] = []
    health_latencies_ms: list[float] = []
    running = True

    async def tick_monitor():
        while running:
            started = loop.time()
            await asyncio.sleep(0.005)
            stall_ms = max(0.0, (loop.time() - started) * 1000.0 - 5.0)
            tick_stalls_ms.append(stall_ms)

    async def health_monitor():
        while running:
            started = loop.time()
            res = await client.get("/api/health")
            assert res.status_code == 200
            assert res.json() == {"ok": True}
            health_latencies_ms.append((loop.time() - started) * 1000.0)
            await asyncio.sleep(0.015)

    t_task = asyncio.create_task(tick_monitor())
    h_task = asyncio.create_task(health_monitor())
    try:
        result = await coro_factory()
    finally:
        running = False
        await asyncio.gather(t_task, h_task)

    return {
        "ticks": len(tick_stalls_ms),
        "max_stall_ms": max(tick_stalls_ms) if tick_stalls_ms else 0.0,
        "health_calls": len(health_latencies_ms),
        "max_health_ms": max(health_latencies_ms) if health_latencies_ms else 0.0,
        "result": result,
    }


def test_local_hashing_embedder_runs_off_event_loop_and_matches_vectorizer(
    isolated_env, monkeypatch
):
    embedder = LocalHashingEmbedder()
    observed_threads: list[int] = []
    original_sync = embedder._embed_sync

    def traced_sync(texts):
        observed_threads.append(threading.get_ident())
        return original_sync(texts)

    monkeypatch.setattr(embedder, "_embed_sync", traced_sync)

    texts = [f"Speculative novel {idx} about memory and exile" for idx in range(90)]

    async def run():
        loop_thread = threading.get_ident()
        vectors = await embedder.embed(texts)
        return loop_thread, vectors

    loop_thread, vectors = asyncio.run(run())
    assert observed_threads
    assert all(tid != loop_thread for tid in observed_threads)
    assert len(vectors) == 90
    assert all(len(vec) == 768 for vec in vectors)
    direct = embedder.vectorizer.transform(texts).toarray().astype("float32").tolist()
    assert vectors == direct


def test_local_and_async_http_embedders_pass_cached_vectors_score_and_rebuild_without_holding_connections(
    isolated_env, monkeypatch
):
    monkeypatch.setattr(settings, "embedding_allowed_hosts", "ollama,vllm")
    acct = profiles.create_account("providers-user", _fresh_cred())
    _seed_profile_catalog(acct["profile_id"], 8, 12, seed_offset=3)
    profile_path = profile_database_path(acct["profile_id"])

    stage_threads: dict[str, set[int]] = {}
    for stage_name in (
        "_lookup_cached_vectors_stage",
        "_finalize_cached_vectors_stage",
        "_load_scoring_inputs_stage",
        "_calibrate_scoring_era_stage",
        "_rank_scoring_candidates_stage",
        "_compress_scoring_evidence_stage",
        "_persist_scores_stage",
        "_load_rebuild_inputs_stage",
        "_prepare_rebuild_rows_stage",
        "_persist_rebuilt_embeddings_stage",
    ):
        orig_fn = getattr(scoring, stage_name)

        def _wrap(name, fn):
            def wrapped(*args, **kwargs):
                stage_threads.setdefault(name, set()).add(threading.get_ident())
                return fn(*args, **kwargs)

            return wrapped

        monkeypatch.setattr(scoring, stage_name, _wrap(stage_name, orig_fn))

    def _deterministic_vec(text: str, dims: int = 16) -> list[float]:
        digest = hashlib.sha256(text.encode("utf-8")).digest()
        vals = [((digest[i] / 255.0) * 2.0 - 1.0) for i in range(dims)]
        vals[0] = vals[0] or 0.25
        return vals

    http_call_threads: list[int] = []
    open_conns_during_http: list[int] = []

    async def run():
        loop_thread = threading.get_ident()
        with profile_scope(acct["profile_id"]):
            assert current_profile_id() == acct["profile_id"]
            # 1. LocalHashingEmbedder
            local_emb = LocalHashingEmbedder()
            sample_reads = rows("SELECT * FROM reads ORDER BY id LIMIT 4")
            local_vecs = await scoring.cached_vectors(local_emb, "read", sample_reads)
            assert len(local_vecs) == 4 and len(local_vecs[0]) == 768
            assert await scoring.score_all() == 12
            rebuilt_local = await scoring.rebuild_all_embeddings("local", "hashing-768")
            assert rebuilt_local["embeddings"] == 20
            assert rebuilt_local["scored"] == 12

            # 2. OllamaEmbedder & OpenAICompatibleEmbedder on native async HTTP I/O
            with respx.mock(assert_all_called=True) as router:

                def ollama_handler(request: httpx.Request) -> httpx.Response:
                    http_call_threads.append(threading.get_ident())
                    open_conns_during_http.append(database_lock(profile_path)._connections)
                    body = json.loads(request.content)
                    return httpx.Response(
                        200,
                        json={
                            "embeddings": [
                                _deterministic_vec(t, 16) for t in body["input"]
                            ]
                        },
                    )

                def openai_handler(request: httpx.Request) -> httpx.Response:
                    http_call_threads.append(threading.get_ident())
                    open_conns_during_http.append(database_lock(profile_path)._connections)
                    body = json.loads(request.content)
                    return httpx.Response(
                        200,
                        json={
                            "data": [
                                {"index": idx, "embedding": _deterministic_vec(t, 16)}
                                for idx, t in enumerate(body["input"])
                            ]
                        },
                    )

                router.post("http://ollama:11434/api/embed").mock(
                    side_effect=ollama_handler
                )
                router.post("http://vllm:8080/v1/embeddings").mock(
                    side_effect=openai_handler
                )

                ollama_emb = OllamaEmbedder("http://ollama:11434", "nomic-test")
                ollama_vecs = await scoring.cached_vectors(
                    ollama_emb, "read", sample_reads
                )
                assert len(ollama_vecs) == 4 and len(ollama_vecs[0]) == 16
                assert (
                    await scoring.score_all(
                        "ollama", "nomic-test", "http://ollama:11434"
                    )
                    == 12
                )
                rebuilt_ollama = await scoring.rebuild_all_embeddings(
                    "ollama", "nomic-test", "http://ollama:11434"
                )
                assert rebuilt_ollama["embeddings"] == 20
                assert rebuilt_ollama["scored"] == 12

                openai_emb = OpenAICompatibleEmbedder(
                    "http://vllm:8080/v1", "text-emb-test", ""
                )
                openai_vecs = await scoring.cached_vectors(
                    openai_emb, "read", sample_reads
                )
                assert len(openai_vecs) == 4 and len(openai_vecs[0]) == 16
                assert (
                    await scoring.score_all(
                        "openai-compatible",
                        "text-emb-test",
                        "http://vllm:8080/v1",
                        "",
                    )
                    == 12
                )
                rebuilt_openai = await scoring.rebuild_all_embeddings(
                    "openai-compatible",
                    "text-emb-test",
                    "http://vllm:8080/v1",
                    "",
                )
                assert rebuilt_openai["embeddings"] == 20
                assert rebuilt_openai["scored"] == 12

        return loop_thread

    loop_thread = asyncio.run(run())
    # Every synchronous stage ran strictly on worker threads, never on the event loop.
    for name, tids in stage_threads.items():
        assert tids, f"Expected {name} to execute"
        assert loop_thread not in tids, f"{name} ran on the event loop thread"
    # Remote HTTP embedders ran natively on the async event loop with zero open DB connections.
    assert http_call_threads
    assert all(tid == loop_thread for tid in http_call_threads)
    assert all(conn_count == 0 for conn_count in open_conns_during_http)


def test_rebuild_embeddings_persists_replacement_before_removing_prior_vectors(
    isolated_env, monkeypatch
):
    acct = profiles.create_account("rebuild-safe", _fresh_cred())
    _seed_profile_catalog(acct["profile_id"], 6, 8, seed_offset=4)

    async def run():
        with profile_scope(acct["profile_id"]):
            # Populate initial local cache + a stale orphan row + another provider's row.
            await scoring.rebuild_all_embeddings("local", "hashing-768")
            with transaction() as con:
                con.execute(
                    "INSERT INTO embeddings(entity_type,entity_id,backend,model,vector,dimensions,content_hash) "
                    "VALUES('candidate',999999,'local','hashing-768',X'0000803f',1,'stale')"
                )
                con.execute(
                    "INSERT INTO embeddings(entity_type,entity_id,backend,model,vector,dimensions,content_hash) "
                    "VALUES('read',1,'ollama','prior-model',X'0000803f',1,'keep-until-success')"
                )
                con.execute(
                    "INSERT OR REPLACE INTO settings(key,value,secret) VALUES"
                    "('embedding_backend','ollama',0),"
                    "('embedding_model','next-model',0),"
                    "('embedding_url','http://ollama:11434',0)"
                )

            # A failing remote rebuild must leave both prior-model and local caches untouched.
            with respx.mock(assert_all_called=True) as router:
                router.post("http://ollama:11434/api/embed").mock(
                    return_value=httpx.Response(503, json={"error": "unavailable"})
                )
                with pytest.raises(Exception):
                    await main.handle_job("rebuild_embeddings")

            prior_counts = {
                (r["backend"], r["model"]): r["cnt"]
                for r in rows(
                    "SELECT backend,model,COUNT(*) AS cnt FROM embeddings GROUP BY backend,model"
                )
            }
            assert prior_counts[("local", "hashing-768")] == 15
            assert prior_counts[("ollama", "prior-model")] == 1
            assert ("ollama", "next-model") not in prior_counts

            # Observe ordering: when _prune_stale_embeddings runs, all 14 replacement rows
            # for ('ollama', 'next-model') are already committed in SQLite.
            observed_replacement_count_before_prune: list[int] = []
            real_prune = main._prune_stale_embeddings

            def spy_prune(keep_backend: str, keep_model: str) -> None:
                found = rows(
                    "SELECT COUNT(*) AS cnt FROM embeddings WHERE backend=? AND model=?",
                    (keep_backend, keep_model),
                )[0]["cnt"]
                observed_replacement_count_before_prune.append(int(found))
                real_prune(keep_backend, keep_model)

            monkeypatch.setattr(main, "_prune_stale_embeddings", spy_prune)

            with respx.mock(assert_all_called=True) as router:
                router.post("http://ollama:11434/api/embed").mock(
                    side_effect=lambda req: httpx.Response(
                        200,
                        json={
                            "embeddings": [
                                [0.5, 0.25, 0.125, 0.75]
                                for _ in json.loads(req.content)["input"]
                            ]
                        },
                    )
                )
                outcome = await main.handle_job("rebuild_embeddings")

            assert outcome == {"embeddings": 14, "scored": 8}
            assert observed_replacement_count_before_prune == [14]
            final_counts = {
                (r["backend"], r["model"]): r["cnt"]
                for r in rows(
                    "SELECT backend,model,COUNT(*) AS cnt FROM embeddings GROUP BY backend,model"
                )
            }
            assert final_counts == {("ollama", "next-model"): 14}

    asyncio.run(run())


def test_cold_500_reads_1000_candidates_score_and_rebuild_keep_loop_stalls_under_100ms_and_health_under_250ms(
    isolated_env,
):
    acct = profiles.create_account("scale-500-1000", _fresh_cred())
    _seed_profile_catalog(acct["profile_id"], 500, 1000, seed_offset=5)
    gc.collect()

    async def run():
        transport = httpx.ASGITransport(app=main.app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as client:
            await client.get("/api/health")

            async def do_cold_score():
                with profile_scope(acct["profile_id"]):
                    return await scoring.score_all()

            score_metrics = await _measure_loop_and_health(client, do_cold_score)
            assert score_metrics["result"] == 1000
            assert score_metrics["ticks"] >= 20
            assert score_metrics["max_stall_ms"] < 100.0
            assert score_metrics["max_health_ms"] < 250.0

            gc.collect()

            async def do_cold_rebuild():
                with profile_scope(acct["profile_id"]):
                    return await scoring.rebuild_all_embeddings()

            rebuild_metrics = await _measure_loop_and_health(client, do_cold_rebuild)
            assert rebuild_metrics["result"]["embeddings"] == 1500
            assert rebuild_metrics["result"]["scored"] == 1000
            assert rebuild_metrics["ticks"] >= 20
            assert rebuild_metrics["max_stall_ms"] < 100.0
            assert rebuild_metrics["max_health_ms"] < 250.0

    asyncio.run(run())


def test_reading_history_scores_200_book_batches_keep_stalls_under_100ms_and_avoid_cache_races(
    isolated_env, monkeypatch
):
    acct_500 = profiles.create_account("rh-500", _fresh_cred())
    acct_1000 = profiles.create_account("rh-1000", _fresh_cred())
    _seed_profile_catalog(acct_500["profile_id"], 500, 10, seed_offset=6)
    _seed_profile_catalog(acct_1000["profile_id"], 1000, 10, seed_offset=7)
    headers_500 = _session_headers(acct_500["id"])
    headers_1000 = _session_headers(acct_1000["id"])
    gc.collect()

    read_vector_calls: dict[str, int] = {}
    real_cached_vectors = main.cached_vectors

    async def counting_cached_vectors(embedder, entity_type, items, **kwargs):
        if entity_type == "read":
            pid = current_profile_id() or "legacy"
            read_vector_calls[pid] = read_vector_calls.get(pid, 0) + 1
        return await real_cached_vectors(embedder, entity_type, items, **kwargs)

    monkeypatch.setattr(main, "cached_vectors", counting_cached_vectors)

    async def run():
        transport = httpx.ASGITransport(app=main.app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as client:
            await client.get("/api/health")

            # Cold and warm 200-book batches at 500 reads
            main._RATED_READ_VECTOR_CACHE.clear()
            cold_500 = await _measure_loop_and_health(
                client,
                lambda: client.get(
                    "/api/reading-history/scores?offset=0&limit=200",
                    headers=headers_500,
                ),
            )
            assert cold_500["result"].status_code == 200
            assert len(cold_500["result"].json()) == 200
            assert cold_500["max_stall_ms"] < 100.0
            assert cold_500["max_health_ms"] < 250.0

            warm_500 = await _measure_loop_and_health(
                client,
                lambda: client.get(
                    "/api/reading-history/scores?offset=200&limit=200",
                    headers=headers_500,
                ),
            )
            assert warm_500["result"].status_code == 200
            assert len(warm_500["result"].json()) == 200
            assert warm_500["max_stall_ms"] < 100.0

            # Cold and warm 200-book batches at 1,000 reads
            main._RATED_READ_VECTOR_CACHE.clear()
            cold_1000 = await _measure_loop_and_health(
                client,
                lambda: client.get(
                    "/api/reading-history/scores?offset=0&limit=200",
                    headers=headers_1000,
                ),
            )
            assert cold_1000["result"].status_code == 200
            assert len(cold_1000["result"].json()) == 200
            assert cold_1000["max_stall_ms"] < 100.0
            assert cold_1000["max_health_ms"] < 250.0

            warm_1000 = await _measure_loop_and_health(
                client,
                lambda: client.get(
                    "/api/reading-history/scores?offset=200&limit=200",
                    headers=headers_1000,
                ),
            )
            assert warm_1000["result"].status_code == 200
            assert len(warm_1000["result"].json()) == 200
            assert warm_1000["max_stall_ms"] < 100.0

            # Concurrent cold requests across profiles AND duplicate concurrent pages on the same profile
            main._RATED_READ_VECTOR_CACHE.clear()
            read_vector_calls.clear()
            responses = await asyncio.gather(
                client.get(
                    "/api/reading-history/scores?offset=0&limit=50", headers=headers_500
                ),
                client.get(
                    "/api/reading-history/scores?offset=0&limit=50", headers=headers_500
                ),
                client.get(
                    "/api/reading-history/scores?offset=50&limit=50",
                    headers=headers_500,
                ),
                client.get(
                    "/api/reading-history/scores?offset=0&limit=50",
                    headers=headers_1000,
                ),
                client.get(
                    "/api/reading-history/scores?offset=0&limit=50",
                    headers=headers_1000,
                ),
            )
            for res in responses:
                assert res.status_code == 200
                assert len(res.json()) == 50
            # Deterministic identical output across concurrent requests for the same slice
            assert responses[0].json() == responses[1].json()
            assert responses[3].json() == responses[4].json()
            assert responses[0].json() != responses[3].json()
            # In-flight guard deduplicates concurrent cold rated-read vector builds per profile
            assert read_vector_calls[acct_500["profile_id"]] == 1
            assert read_vector_calls[acct_1000["profile_id"]] == 1

    asyncio.run(run())


def test_ten_profile_baseline_parity_for_scores_explanations_and_evidence_snapshots(
    isolated_env,
):
    async def run():
        for idx in range(10):
            acct = profiles.create_account(f"ten-prof-{idx}", _fresh_cred())
            n_reads = 20 + idx * 4
            n_cands = 18 + idx * 3
            _seed_profile_catalog(
                acct["profile_id"],
                n_reads,
                n_cands,
                seed_offset=20 + idx,
                with_goodreads_shelves=True,
            )
            with profile_scope(acct["profile_id"]):
                scored = await scoring.score_all()
                assert scored == n_cands
                stored = rows(
                    "SELECT id,status,score,explanation,score_batch_id FROM candidates ORDER BY id"
                )
                hidden = [c for c in stored if c["status"] == "hidden"]
                visible = [c for c in stored if c["status"] != "hidden"]
                # Candidate j=1 is on Goodreads currently-reading shelf and hidden; remaining n_cands-1 are scored.
                assert len(hidden) == 1
                assert len(visible) == n_cands - 1
                batch_ids = {c["score_batch_id"] for c in visible}
                assert len(batch_ids) == 1
                batch_id = next(iter(batch_ids))
                assert batch_id is not None

                with connect() as con:
                    loaded = scoring_evidence.load_scoring_batch(con, batch_id)
                assert loaded is not None
                replay_check = scoring_evidence.verify_scoring_batch_replay(loaded)
                assert replay_check["matches_archived"] is True

                # Direct synchronous rank_candidates parity check
                embedder = scoring.get_embedder(None, None, None, None)
                rated_reads = rows(
                    "SELECT * FROM reads WHERE rating BETWEEN 1 AND 5 ORDER BY id"
                )
                cand_inputs = rows(
                    "SELECT c.*, s.name source_name, s.weight source_weight, "
                    "q.work_id quality_work_id,q.provider quality_provider,"
                    "q.provider_id AS quality_provider_id,"
                    "q.isbn13 quality_isbn13,q.isbn10 quality_isbn10,"
                    "CASE WHEN q.quality_score>0 THEN q.quality_score "
                    "WHEN q.quality_status='accepted' THEN 0.85 ELSE 0 END AS catalog_confidence "
                    "FROM candidates c JOIN sources s ON s.id=c.source_id "
                    "JOIN candidate_quality q ON q.candidate_id=c.id "
                    "WHERE c.status IN ('new','recommended','maybe_later') AND q.quality_status='accepted' "
                    "AND s.enabled=1 ORDER BY c.id"
                )
                with connect() as con:
                    attach_publication_years(con, rated_reads, cand_inputs)
                rv = await scoring.cached_vectors(
                    embedder, "read", rated_reads, persist=False
                )
                cv = await scoring.cached_vectors(
                    embedder, "candidate", cand_inputs, persist=False
                )
                baseline_ranked = {
                    int(item["id"]): item
                    for item in ranking.rank_candidates(
                        rated_reads, rv, cand_inputs, cv,
                        book_reference=scoring.configured_book_reference(),
                        reader_model=scoring.configured_reader_model(),
                        open_catalog=scoring.configured_open_catalog(),
                        reader_interests=True,
                        calibrated_topics=isinstance(embedder, LocalHashingEmbedder),
                        min_personal_ratings=(
                            ranking.LOCAL_CONFIDENCE_MIN_RATINGS if isinstance(embedder, LocalHashingEmbedder)
                            else None
                        ),
                    )
                }
                to_read_id = stored[0]["id"]
                for row_cand in visible:
                    cid = int(row_cand["id"])
                    expected_item = baseline_ranked[cid]
                    expected_score = float(expected_item["score"])
                    expected_expl = list(expected_item["explanation"])
                    if cid == int(to_read_id):
                        expected_score = round(min(100.0, expected_score + 10.0), 1)
                        if "On your Goodreads to-read shelf" not in expected_expl:
                            expected_expl.insert(0, "On your Goodreads to-read shelf")
                    assert float(row_cand["score"]) == expected_score
                    assert json.loads(row_cand["explanation"]) == expected_expl

    asyncio.run(run())


def test_quiesce_and_live_restore_cancel_active_score_job_requeue_cleanly_and_fence_stale_stages(
    isolated_env, monkeypatch
):
    alice = profiles.create_account("restore-score-alice", _fresh_cred())
    bob = profiles.create_account("restore-score-bob", _fresh_cred())
    _seed_profile_catalog(alice["profile_id"], 12, 16, seed_offset=40)
    _seed_profile_catalog(bob["profile_id"], 10, 12, seed_offset=41)

    with profile_scope(alice["profile_id"]):
        alice_backup = backups.create_backup()
        with transaction() as con:
            con.execute(
                "INSERT INTO reads(title,author,rating,source) VALUES('Post-Backup Read','Author Z',5,'test')"
            )
        alice_score_job_id = enqueue_job("score")

    with profile_scope(bob["profile_id"]):
        bob_score_job_id = enqueue_job("score")

    alice_path = profile_database_path(alice["profile_id"])
    alice_lock = database_lock(alice_path)
    era_stage_entered = threading.Event()
    release_era_stage = threading.Event()
    persist_called_for_alice = False

    real_era_stage = scoring._calibrate_scoring_era_stage
    real_persist_stage = scoring._persist_scores_stage

    def controlled_era_stage(reads, read_vectors, candidates):
        if current_profile_id() == alice["profile_id"]:
            era_stage_entered.set()
            release_era_stage.wait(timeout=3.0)
        return real_era_stage(reads, read_vectors, candidates)

    def spy_persist_stage(**kwargs):
        nonlocal persist_called_for_alice
        if current_profile_id() == alice["profile_id"]:
            persist_called_for_alice = True
        return real_persist_stage(**kwargs)

    monkeypatch.setattr(scoring, "_calibrate_scoring_era_stage", controlled_era_stage)
    monkeypatch.setattr(scoring, "_persist_scores_stage", spy_persist_stage)

    async def run_worker_quiesce_and_fence():
        stop = asyncio.Event()
        worker = asyncio.create_task(worker_loop(main.handle_job, stop))
        try:
            assert await asyncio.to_thread(era_stage_entered.wait, 5.0)
            # Zero open DB connections are held while era calibration runs on a worker thread.
            assert alice_lock._connections == 0

            def quiesce_alice():
                # Pause worker from re-claiming Alice's requeued job before we inspect it.
                stop.set()
                release_era_stage.set()
                with alice_lock.quiesce(timeout=3.0) as deadline, alice_lock.exclusive(
                    deadline
                ):
                    assert alice_lock._connections == 0

            await asyncio.to_thread(quiesce_alice)
            await asyncio.wait_for(worker, timeout=3.0)
        finally:
            release_era_stage.set()
            stop.set()
            await asyncio.gather(worker, return_exceptions=True)

        assert persist_called_for_alice is False
        with profile_scope(alice["profile_id"]), transaction() as con:
            requeued = con.execute(
                "SELECT status,attempts,lease_token FROM jobs WHERE id=?",
                (alice_score_job_id,),
            ).fetchone()
            assert requeued["status"] == "queued"
            assert requeued["attempts"] == 0
            assert requeued["lease_token"] is None
            # Remove Alice's requeued job before draining Bob so Alice's candidates
            # stay unscored for the subsequent RestoreEpochError stage-fence check.
            con.execute("DELETE FROM jobs WHERE id=?", (alice_score_job_id,))

        # Let Bob's independent score job complete if it hasn't yet.
        with profile_scope(bob["profile_id"]):
            bob_row = rows("SELECT status FROM jobs WHERE id=?", (bob_score_job_id,))[0]
            if bob_row["status"] != "complete":
                stop_bob = asyncio.Event()
                bob_worker = asyncio.create_task(worker_loop(main.handle_job, stop_bob))
                try:
                    for _ in range(60):
                        if (
                            rows(
                                "SELECT status FROM jobs WHERE id=?",
                                (bob_score_job_id,),
                            )[0]["status"]
                            == "complete"
                        ):
                            break
                        await asyncio.sleep(0.05)
                finally:
                    stop_bob.set()
                    await asyncio.gather(bob_worker, return_exceptions=True)
            assert (
                rows("SELECT status FROM jobs WHERE id=?", (bob_score_job_id,))[0][
                    "status"
                ]
                == "complete"
            )

        # Now verify @fenced_async / between-stage RestoreEpochError fencing on both
        # score_all and rebuild_all_embeddings if a restore completes between stages.
        stage_gate = asyncio.Event()
        stage_reached = asyncio.Event()
        real_checkpoint = scoring._checkpoint_stage
        checkpoint_hits = 0

        async def gated_checkpoint(*, for_write: bool = True):
            nonlocal checkpoint_hits
            if current_profile_id() == alice["profile_id"] and for_write:
                checkpoint_hits += 1
                if checkpoint_hits == 1:
                    stage_reached.set()
                    await stage_gate.wait()
            await real_checkpoint(for_write=for_write)

        monkeypatch.setattr(scoring, "_checkpoint_stage", gated_checkpoint)

        async def run_fenced_score():
            with profile_scope(alice["profile_id"]):
                return await scoring.score_all()

        fenced_score_task = asyncio.create_task(run_fenced_score())
        await asyncio.wait_for(stage_reached.wait(), timeout=3.0)
        with profile_scope(alice["profile_id"]):
            await asyncio.to_thread(backups.restore_backup, alice_backup["id"])
        stage_gate.set()
        with pytest.raises(RestoreEpochError):
            await fenced_score_task

        assert persist_called_for_alice is False
        with profile_scope(alice["profile_id"]):
            assert current_restore_epoch() == 1
            alice_titles = {r["title"] for r in rows("SELECT title FROM reads")}
            assert "Post-Backup Read" not in alice_titles
            unscored = rows("SELECT COUNT(*) AS cnt FROM candidates WHERE score != 0")[
                0
            ]["cnt"]
            assert unscored == 0

            # Also verify rebuild_all_embeddings fences between stages on RestoreEpochError.
            checkpoint_hits = 0
            stage_gate.clear()
            stage_reached.clear()
            alice_backup_2 = backups.create_backup()

            async def run_fenced_rebuild():
                with profile_scope(alice["profile_id"]):
                    return await scoring.rebuild_all_embeddings()

            fenced_rebuild_task = asyncio.create_task(run_fenced_rebuild())
            await asyncio.wait_for(stage_reached.wait(), timeout=3.0)
            await asyncio.to_thread(backups.restore_backup, alice_backup_2["id"])
            stage_gate.set()
            with pytest.raises(RestoreEpochError):
                await fenced_rebuild_task
            assert current_restore_epoch() == 2
            assert rows("SELECT COUNT(*) AS cnt FROM embeddings")[0]["cnt"] == 0

    asyncio.run(run_worker_quiesce_and_fence())


def test_cancelled_started_write_threads_do_not_publish_and_drain_before_requeue_or_shutdown(
    isolated_env, monkeypatch
):
    acct = profiles.create_account("cancel-started-write", _fresh_cred())
    _seed_profile_catalog(acct["profile_id"], 8, 10, seed_offset=70)
    db_path = profile_database_path(acct["profile_id"])
    lock = database_lock(db_path)

    async def run():
        loop_tid = threading.get_ident()

        # 1. Cancel worker AFTER _persist_scores_stage has started AND executed SQL
        #    inside BEGIN IMMEDIATE (via persist_scoring_batch) before commit.
        with profile_scope(acct["profile_id"]):
            score_job_id = enqueue_job("score")

        in_tx_started = threading.Event()
        release_in_tx = threading.Event()
        persist_thread_exited = threading.Event()
        observed_write_tids: list[int] = []

        real_persist_scores = scoring._persist_scores_stage
        real_persist_batch = scoring_evidence.persist_scoring_batch

        def gated_persist_batch(con, *, batch_id: str, evidence, **kwargs):
            observed_write_tids.append(threading.get_ident())
            status = real_persist_batch(
                con, batch_id=batch_id, evidence=evidence, **kwargs
            )
            in_tx_started.set()
            release_in_tx.wait(timeout=5.0)
            return status

        def tracked_persist_scores(**kwargs):
            try:
                return real_persist_scores(**kwargs)
            finally:
                persist_thread_exited.set()

        monkeypatch.setattr(
            scoring_evidence, "persist_scoring_batch", gated_persist_batch
        )
        monkeypatch.setattr(scoring, "_persist_scores_stage", tracked_persist_scores)

        stop = asyncio.Event()
        worker = asyncio.create_task(worker_loop(main.handle_job, stop))
        assert await asyncio.to_thread(in_tx_started.wait, 5.0)
        assert observed_write_tids and observed_write_tids[0] != loop_tid

        # Cancel the worker while the write thread is inside BEGIN IMMEDIATE before commit.
        worker.cancel()
        await asyncio.sleep(0.05)
        # Shutdown/requeue MUST wait for the in-flight write thread rather than returning early.
        assert not worker.done()
        with profile_scope(acct["profile_id"]):
            still_running = row(
                "SELECT status, lease_token FROM jobs WHERE id=?", (score_job_id,)
            )
            assert still_running is not None
            assert still_running["status"] == "running"
            assert still_running["lease_token"] is not None

        release_in_tx.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(worker, timeout=3.0)

        assert persist_thread_exited.is_set()
        assert lock._connections == 0
        assert len(lock._active_write_stages) == 0

        with profile_scope(acct["profile_id"]):
            assert current_restore_epoch() == 0
            assert (
                row(
                    "SELECT COUNT(*) AS cnt FROM candidates "
                    "WHERE score != 0 OR score_batch_id IS NOT NULL"
                )["cnt"]
                == 0
            )
            assert row("SELECT COUNT(*) AS cnt FROM scoring_batches")["cnt"] == 0
            requeued = row(
                "SELECT status, attempts, lease_token FROM jobs WHERE id=?",
                (score_job_id,),
            )
            assert requeued == {
                "status": "queued",
                "attempts": 0,
                "lease_token": None,
            }
            with transaction() as con:
                con.execute("DELETE FROM jobs WHERE id=?", (score_job_id,))
                con.execute("DELETE FROM embeddings")

        monkeypatch.setattr(
            scoring_evidence, "persist_scoring_batch", real_persist_batch
        )
        monkeypatch.setattr(scoring, "_persist_scores_stage", real_persist_scores)

        # 2. Cancel standalone cached_vectors(persist=True) AFTER _finalize_cached_vectors_stage
        #    has started on a worker thread before publication.
        cache_write_started = threading.Event()
        release_cache_write = threading.Event()
        cache_write_exited = threading.Event()
        real_finalize_cache = scoring._finalize_cached_vectors_stage

        def gated_finalize_cache(*args, **kwargs):
            if kwargs.get("persist", True):
                observed_write_tids.append(threading.get_ident())
                cache_write_started.set()
                release_cache_write.wait(timeout=5.0)
            try:
                return real_finalize_cache(*args, **kwargs)
            finally:
                if kwargs.get("persist", True):
                    cache_write_exited.set()

        monkeypatch.setattr(
            scoring, "_finalize_cached_vectors_stage", gated_finalize_cache
        )

        async def run_cache_fill():
            with profile_scope(acct["profile_id"]):
                reads_list = rows("SELECT * FROM reads ORDER BY id")
                return await scoring.cached_vectors(
                    LocalHashingEmbedder(), "read", reads_list, persist=True
                )

        cache_task = asyncio.create_task(run_cache_fill())
        assert await asyncio.to_thread(cache_write_started.wait, 5.0)
        cache_task.cancel()
        await asyncio.sleep(0.03)
        assert not cache_task.done()
        release_cache_write.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(cache_task, timeout=3.0)
        assert cache_write_exited.is_set()
        with profile_scope(acct["profile_id"]):
            assert row("SELECT COUNT(*) AS cnt FROM embeddings")["cnt"] == 0

        monkeypatch.setattr(
            scoring, "_finalize_cached_vectors_stage", real_finalize_cache
        )

        # 3. Cancel rebuild_embeddings AFTER _persist_rebuilt_embeddings_stage starts on a worker thread,
        #    and also AFTER _prune_stale_embeddings starts on a worker thread.
        with profile_scope(acct["profile_id"]):
            await scoring.rebuild_all_embeddings("local", "hashing-768")
            with transaction() as con:
                con.execute(
                    "INSERT INTO embeddings(entity_type,entity_id,backend,model,vector,dimensions,content_hash) "
                    "VALUES('read',1,'ollama','legacy-keep',X'0000803f',1,'keep-me')"
                )
                con.execute(
                    "INSERT OR REPLACE INTO settings(key,value,secret) VALUES"
                    "('embedding_backend','ollama',0),"
                    "('embedding_model','rebuild-cancel-model',0),"
                    "('embedding_url','http://ollama:11434',0)"
                )
            rebuild_job_id = enqueue_job("rebuild_embeddings")

        rebuild_write_started = threading.Event()
        release_rebuild_write = threading.Event()
        rebuild_write_exited = threading.Event()
        real_persist_rebuild = scoring._persist_rebuilt_embeddings_stage

        def gated_persist_rebuild(*args, **kwargs):
            rebuild_write_started.set()
            release_rebuild_write.wait(timeout=5.0)
            try:
                return real_persist_rebuild(*args, **kwargs)
            finally:
                rebuild_write_exited.set()

        monkeypatch.setattr(
            scoring, "_persist_rebuilt_embeddings_stage", gated_persist_rebuild
        )

        with respx.mock(assert_all_called=False) as router:
            router.post("http://ollama:11434/api/embed").mock(
                side_effect=lambda req: httpx.Response(
                    200,
                    json={
                        "embeddings": [
                            [0.4, 0.3, 0.2, 0.1]
                            for _ in json.loads(req.content)["input"]
                        ]
                    },
                )
            )
            stop_rebuild = asyncio.Event()
            rebuild_worker = asyncio.create_task(
                worker_loop(main.handle_job, stop_rebuild)
            )
            assert await asyncio.to_thread(rebuild_write_started.wait, 5.0)
            rebuild_worker.cancel()
            await asyncio.sleep(0.03)
            assert not rebuild_worker.done()
            release_rebuild_write.set()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(rebuild_worker, timeout=3.0)

        assert rebuild_write_exited.is_set()
        with profile_scope(acct["profile_id"]):
            counts = {
                (r["backend"], r["model"]): r["cnt"]
                for r in rows(
                    "SELECT backend,model,COUNT(*) AS cnt FROM embeddings GROUP BY backend,model"
                )
            }
            assert counts == {
                ("local", "hashing-768"): 18,
                ("ollama", "legacy-keep"): 1,
            }
            requeued_rebuild = row(
                "SELECT status, attempts, lease_token FROM jobs WHERE id=?",
                (rebuild_job_id,),
            )
            assert requeued_rebuild == {
                "status": "queued",
                "attempts": 0,
                "lease_token": None,
            }

        monkeypatch.setattr(
            scoring, "_persist_rebuilt_embeddings_stage", real_persist_rebuild
        )

        # Now cancel AFTER _prune_stale_embeddings has started on its worker thread.
        prune_started = threading.Event()
        release_prune = threading.Event()
        prune_exited = threading.Event()
        real_prune = main._prune_stale_embeddings

        def gated_prune(keep_backend: str, keep_model: str) -> None:
            prune_started.set()
            release_prune.wait(timeout=5.0)
            try:
                return real_prune(keep_backend, keep_model)
            finally:
                prune_exited.set()

        monkeypatch.setattr(main, "_prune_stale_embeddings", gated_prune)

        with respx.mock(assert_all_called=False) as router:
            router.post("http://ollama:11434/api/embed").mock(
                side_effect=lambda req: httpx.Response(
                    200,
                    json={
                        "embeddings": [
                            [0.4, 0.3, 0.2, 0.1]
                            for _ in json.loads(req.content)["input"]
                        ]
                    },
                )
            )
            stop_prune = asyncio.Event()
            prune_worker = asyncio.create_task(
                worker_loop(main.handle_job, stop_prune)
            )
            assert await asyncio.to_thread(prune_started.wait, 5.0)
            prune_worker.cancel()
            await asyncio.sleep(0.03)
            assert not prune_worker.done()
            release_prune.set()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(prune_worker, timeout=3.0)

        assert prune_exited.is_set()
        with profile_scope(acct["profile_id"]):
            counts_after_prune_cancel = {
                (r["backend"], r["model"]): r["cnt"]
                for r in rows(
                    "SELECT backend,model,COUNT(*) AS cnt FROM embeddings GROUP BY backend,model"
                )
            }
            # Prior provider vectors were NOT pruned when the prune write thread was cancelled!
            assert counts_after_prune_cancel[("local", "hashing-768")] == 18
            assert counts_after_prune_cancel[("ollama", "legacy-keep")] == 1

    asyncio.run(run())


def test_stale_job_cannot_publish_or_prune_after_lease_is_lost_in_same_restore_epoch(
    isolated_env, monkeypatch
):
    acct = profiles.create_account("lost-lease-fence", _fresh_cred())
    _seed_profile_catalog(acct["profile_id"], 6, 8, seed_offset=80)

    def steal_running_lease(job_id: str, replacement_token: str) -> None:
        with profile_scope(acct["profile_id"]), transaction() as con:
            updated = con.execute(
                "UPDATE jobs SET lease_token=?, attempts=2 WHERE id=? AND status='running'",
                (replacement_token, job_id),
            ).rowcount
            assert updated == 1

    async def run():
        # 1. Lease lost before _finalize_cached_vectors_stage commits: stale job cannot cache vectors.
        with profile_scope(acct["profile_id"]):
            score_job_1 = enqueue_job("score")

        real_finalize_cache = scoring._finalize_cached_vectors_stage
        stop_1 = asyncio.Event()

        def steal_on_cache_write(*args, **kwargs):
            if kwargs.get("persist", True):
                steal_running_lease(score_job_1, "replacement-lease-cache")
                stop_1.set()
            return real_finalize_cache(*args, **kwargs)

        monkeypatch.setattr(
            scoring, "_finalize_cached_vectors_stage", steal_on_cache_write
        )
        worker_1 = asyncio.create_task(worker_loop(main.handle_job, stop_1))
        await asyncio.wait_for(worker_1, timeout=5.0)
        monkeypatch.setattr(
            scoring, "_finalize_cached_vectors_stage", real_finalize_cache
        )

        with profile_scope(acct["profile_id"]):
            assert current_restore_epoch() == 0
            assert row("SELECT COUNT(*) AS cnt FROM embeddings")["cnt"] == 0
            assert (
                row(
                    "SELECT COUNT(*) AS cnt FROM candidates "
                    "WHERE score != 0 OR score_batch_id IS NOT NULL"
                )["cnt"]
                == 0
            )
            preserved_1 = row(
                "SELECT status, lease_token, attempts FROM jobs WHERE id=?",
                (score_job_1,),
            )
            assert preserved_1 == {
                "status": "running",
                "lease_token": "replacement-lease-cache",
                "attempts": 2,
            }
            with transaction() as con:
                con.execute("DELETE FROM jobs WHERE id=?", (score_job_1,))

        # 2. Pre-warm cache, then lose lease right before _persist_scores_stage commits:
        #    stale job cannot publish scores, evidence, or digest jobs, nor touch replacement lease.
        with profile_scope(acct["profile_id"]):
            reads_list = rows("SELECT * FROM reads WHERE rating BETWEEN 1 AND 5 ORDER BY id")
            cands_list = rows("SELECT * FROM candidates ORDER BY id")
            emb = LocalHashingEmbedder()
            await scoring.cached_vectors(emb, "read", reads_list, persist=True)
            await scoring.cached_vectors(emb, "candidate", cands_list, persist=True)
            score_job_2 = enqueue_job("score")

        real_persist_scores = scoring._persist_scores_stage
        stop_2 = asyncio.Event()

        def steal_on_score_persist(**kwargs):
            steal_running_lease(score_job_2, "replacement-lease-score")
            stop_2.set()
            return real_persist_scores(**kwargs)

        monkeypatch.setattr(scoring, "_persist_scores_stage", steal_on_score_persist)
        worker_2 = asyncio.create_task(worker_loop(main.handle_job, stop_2))
        await asyncio.wait_for(worker_2, timeout=5.0)
        monkeypatch.setattr(scoring, "_persist_scores_stage", real_persist_scores)

        with profile_scope(acct["profile_id"]):
            assert current_restore_epoch() == 0
            assert (
                row(
                    "SELECT COUNT(*) AS cnt FROM candidates "
                    "WHERE score != 0 OR score_batch_id IS NOT NULL"
                )["cnt"]
                == 0
            )
            assert row("SELECT COUNT(*) AS cnt FROM scoring_batches")["cnt"] == 0
            assert (
                row("SELECT COUNT(*) AS cnt FROM jobs WHERE kind='digest'")["cnt"] == 0
            )
            preserved_2 = row(
                "SELECT status, lease_token, attempts FROM jobs WHERE id=?",
                (score_job_2,),
            )
            assert preserved_2 == {
                "status": "running",
                "lease_token": "replacement-lease-score",
                "attempts": 2,
            }
            with transaction() as con:
                con.execute("DELETE FROM jobs WHERE id=?", (score_job_2,))

        # 3. Lose lease before _persist_rebuilt_embeddings_stage AND before _prune_stale_embeddings.
        with profile_scope(acct["profile_id"]):
            with transaction() as con:
                con.execute(
                    "INSERT INTO embeddings(entity_type,entity_id,backend,model,vector,dimensions,content_hash) "
                    "VALUES('read',1,'ollama','keep-prior',X'0000803f',1,'prior-hash')"
                )
                con.execute(
                    "INSERT OR REPLACE INTO settings(key,value,secret) VALUES"
                    "('embedding_backend','ollama',0),"
                    "('embedding_model','lost-lease-model',0),"
                    "('embedding_url','http://ollama:11434',0)"
                )
            rebuild_job_1 = enqueue_job("rebuild_embeddings")

        real_persist_rebuild = scoring._persist_rebuilt_embeddings_stage
        stop_3 = asyncio.Event()

        def steal_on_rebuild_persist(*args, **kwargs):
            steal_running_lease(rebuild_job_1, "replacement-lease-rebuild")
            stop_3.set()
            return real_persist_rebuild(*args, **kwargs)

        monkeypatch.setattr(
            scoring, "_persist_rebuilt_embeddings_stage", steal_on_rebuild_persist
        )
        with respx.mock(assert_all_called=False) as router:
            router.post("http://ollama:11434/api/embed").mock(
                side_effect=lambda req: httpx.Response(
                    200,
                    json={
                        "embeddings": [
                            [0.7, 0.2, 0.1, 0.5]
                            for _ in json.loads(req.content)["input"]
                        ]
                    },
                )
            )
            worker_3 = asyncio.create_task(worker_loop(main.handle_job, stop_3))
            await asyncio.wait_for(worker_3, timeout=5.0)
        monkeypatch.setattr(
            scoring, "_persist_rebuilt_embeddings_stage", real_persist_rebuild
        )

        with profile_scope(acct["profile_id"]):
            assert (
                row(
                    "SELECT COUNT(*) AS cnt FROM embeddings "
                    "WHERE backend='ollama' AND model='lost-lease-model'"
                )["cnt"]
                == 0
            )
            assert (
                row(
                    "SELECT COUNT(*) AS cnt FROM embeddings "
                    "WHERE backend='ollama' AND model='keep-prior'"
                )["cnt"]
                == 1
            )
            assert row(
                "SELECT status, lease_token FROM jobs WHERE id=?", (rebuild_job_1,)
            ) == {
                "status": "running",
                "lease_token": "replacement-lease-rebuild",
            }
            with transaction() as con:
                con.execute(
                    "UPDATE jobs SET status='queued', started_at=NULL, heartbeat_at=NULL, "
                    "lease_token=NULL, attempts=0 WHERE id=?",
                    (rebuild_job_1,),
                )

        # 4. Lose lease right before _prune_stale_embeddings: stale job cannot prune prior caches.
        real_prune = main._prune_stale_embeddings
        stop_4 = asyncio.Event()

        def steal_on_prune(keep_backend: str, keep_model: str) -> None:
            steal_running_lease(rebuild_job_1, "replacement-lease-prune")
            stop_4.set()
            return real_prune(keep_backend, keep_model)

        monkeypatch.setattr(main, "_prune_stale_embeddings", steal_on_prune)
        with respx.mock(assert_all_called=False) as router:
            router.post("http://ollama:11434/api/embed").mock(
                side_effect=lambda req: httpx.Response(
                    200,
                    json={
                        "embeddings": [
                            [0.7, 0.2, 0.1, 0.5]
                            for _ in json.loads(req.content)["input"]
                        ]
                    },
                )
            )
            worker_4 = asyncio.create_task(worker_loop(main.handle_job, stop_4))
            await asyncio.wait_for(worker_4, timeout=5.0)
        monkeypatch.setattr(main, "_prune_stale_embeddings", real_prune)

        with profile_scope(acct["profile_id"]):
            assert (
                row(
                    "SELECT COUNT(*) AS cnt FROM embeddings "
                    "WHERE backend='ollama' AND model='keep-prior'"
                )["cnt"]
                == 1
            )
            assert (
                row("SELECT COUNT(*) AS cnt FROM embeddings WHERE backend='local'")[
                    "cnt"
                ]
                == 14
            )
            assert row(
                "SELECT status, lease_token FROM jobs WHERE id=?", (rebuild_job_1,)
            ) == {
                "status": "running",
                "lease_token": "replacement-lease-prune",
            }

    asyncio.run(run())


def _snapshot_profile_db_state(profile_id: str) -> dict[str, object]:
    with profile_scope(profile_id), connect() as con:
        return {
            "epoch": current_restore_epoch(),
            "reads": [
                dict(r)
                for r in con.execute(
                    "SELECT id, title, author, rating, source FROM reads ORDER BY id"
                ).fetchall()
            ],
            "candidates": [
                dict(r)
                for r in con.execute(
                    "SELECT id, title, status, score, explanation, score_batch_id "
                    "FROM candidates ORDER BY id"
                ).fetchall()
            ],
            "scoring_batches": [
                dict(r)
                for r in con.execute(
                    "SELECT id, capture_status, candidate_count, payload_bytes, payload_sha256 "
                    "FROM scoring_batches ORDER BY id"
                ).fetchall()
            ],
            "embeddings": [
                dict(r)
                for r in con.execute(
                    "SELECT entity_type, entity_id, backend, model, dimensions, content_hash "
                    "FROM embeddings ORDER BY entity_type, entity_id, backend, model"
                ).fetchall()
            ],
            "jobs": [
                dict(r)
                for r in con.execute(
                    "SELECT id, kind, status, progress, attempts, lease_token, result, error "
                    "FROM jobs ORDER BY id"
                ).fetchall()
            ],
        }


def test_late_worker_threads_outliving_quiesce_and_stop_grace_cannot_write_to_replacement_profile_database(
    isolated_env, monkeypatch
):
    """A late worker thread waking up after quiesce() times out and restore_backup()
    swaps in a replacement profile database cannot mutate any table in the replacement DB.
    """

    monkeypatch.setattr(db_module, "RESTORE_QUIESCENCE_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr(jobs, "JOB_STOP_GRACE_SECONDS", 0.05)

    acct = profiles.create_account("late-worker-restore", _fresh_cred())
    profile_id = acct["profile_id"]
    _seed_profile_catalog(profile_id, 8, 10, seed_offset=91)

    async def run():
        # Seed a known sentinel embedding + queued job into the baseline DB, then snapshot it.
        with profile_scope(profile_id):
            with transaction() as con:
                con.execute(
                    "INSERT INTO embeddings(entity_type,entity_id,backend,model,vector,dimensions,content_hash) "
                    "VALUES('read',1,'local','hashing-768',X'0000803f',1,'replacement-sentinel')"
                )
            replacement_Queued_job_id = enqueue_job("score")
            baseline_backup = backups.create_backup()

            # Mutate the pre-restore DB heavily so any leaked write from the pre-restore worker
            # would diverge from the replacement profile database.
            with transaction() as con:
                con.execute("DELETE FROM jobs WHERE id=?", (replacement_Queued_job_id,))
                con.execute("DELETE FROM embeddings")
                con.execute(
                    "INSERT INTO reads(title,author,rating,source) "
                    "VALUES('Pre-Restore Ephemeral Read','Author X',5,'test')"
                )
            stale_score_job_id = enqueue_job("score")

        # 1. Late `score` write stage outlives quiesce(0.05) while restore_backup swaps in
        #    the replacement profile database (epoch 0 -> 1).
        persist_entered = threading.Event()
        release_persist = threading.Event()
        persist_finished = threading.Event()
        late_outcomes: dict[str, object] = {}
        real_persist_scores = scoring._persist_scores_stage

        def stalled_late_persist_scores(**kwargs):
            try:
                ctx = jobs.current_job_context()
                late_outcomes["job_context"] = (ctx[0], ctx[1]) if ctx else None
                persist_entered.set()
                release_persist.wait(timeout=5.0)
                # Late thread is now awake AFTER restore_backup replaced the profile .sqlite3 file!
                late_outcomes["progress_updated"] = jobs.update_job_progress(0.95)
                try:
                    assert ctx is not None
                    jobs.update_job_progress(0.95, job_id=ctx[0])
                except BaseException as exc:
                    late_outcomes["explicit_progress_exc"] = type(exc)
                try:
                    main.queue_digest_if_due()
                except BaseException as exc:
                    late_outcomes["digest_exc"] = type(exc)
                try:
                    with jobs.fenced_write_transaction() as con:
                        con.execute(
                            "INSERT INTO reads(title,author,rating,source) "
                            "VALUES('Forged Late Fenced Write','Attacker',5,'late')"
                        )
                except BaseException as exc:
                    late_outcomes["fenced_tx_exc"] = type(exc)
                try:
                    with connect() as con:
                        con.execute("SELECT COUNT(*) FROM reads").fetchone()
                except BaseException as exc:
                    late_outcomes["raw_connect_exc"] = type(exc)
                try:
                    with transaction() as con:
                        con.execute(
                            "INSERT INTO reads(title,author,rating,source) "
                            "VALUES('Forged Late Raw Transaction','Attacker',5,'late')"
                        )
                except BaseException as exc:
                    late_outcomes["raw_tx_exc"] = type(exc)
                try:
                    return real_persist_scores(**kwargs)
                except BaseException as exc:
                    late_outcomes["persist_stage_exc"] = type(exc)
                    raise
            finally:
                persist_finished.set()

        monkeypatch.setattr(scoring, "_persist_scores_stage", stalled_late_persist_scores)

        stop_1 = asyncio.Event()
        worker_1 = asyncio.create_task(worker_loop(main.handle_job, stop_1))
        assert await asyncio.to_thread(persist_entered.wait, 5.0)

        # Swap in the replacement profile database while the late worker thread is still paused!
        stop_1.set()
        with profile_scope(profile_id):
            await asyncio.to_thread(backups.restore_backup, baseline_backup["id"])
        expected_replacement_state_1 = _snapshot_profile_db_state(profile_id)
        assert expected_replacement_state_1["epoch"] == 1

        # Release the late worker thread (which outlived worker_1's grace window) and verify every write path is fenced!
        release_persist.set()
        await asyncio.wait_for(worker_1, timeout=3.0)
        assert await asyncio.to_thread(persist_finished.wait, 5.0)
        monkeypatch.setattr(scoring, "_persist_scores_stage", real_persist_scores)

        assert late_outcomes["progress_updated"] == 0
        assert late_outcomes["explicit_progress_exc"] is RestoreEpochError
        assert late_outcomes["digest_exc"] is RestoreEpochError
        assert late_outcomes["fenced_tx_exc"] is RestoreEpochError
        assert late_outcomes["raw_connect_exc"] is RestoreEpochError
        assert late_outcomes["raw_tx_exc"] is RestoreEpochError
        assert late_outcomes["persist_stage_exc"] is RestoreEpochError

        # Even direct late bookkeeping helpers carrying the pre-restore (job_id, lease_token, epoch=0)
        # raise RestoreEpochError before opening/modifying the replacement DB.
        stale_id, stale_lease = late_outcomes["job_context"]
        assert stale_id == stale_score_job_id
        for late_bookkeeping in (
            lambda: jobs._complete_claimed_job(
                profile_id, stale_id, stale_lease, 0, {"late": True}
            ),
            lambda: jobs._fail_claimed_job(
                profile_id, stale_id, stale_lease, 0, "late failure"
            ),
            lambda: jobs._requeue_aborted_job(profile_id, stale_id, stale_lease, 0),
        ):
            with pytest.raises(RestoreEpochError):
                await asyncio.to_thread(late_bookkeeping)

        # Replacement profile database is 100% identical to its immediate post-restore snapshot!
        assert _snapshot_profile_db_state(profile_id) == expected_replacement_state_1

        # 2. Late `rebuild_embeddings` persist stage AND late `_prune_stale_embeddings` stage
        #    outliving quiesce(0.05) across replacement restores (epoch 1 -> 2 -> 3) cannot
        #    insert pre-restore embeddings or prune the replacement database's embeddings.
        with profile_scope(profile_id):
            with transaction() as con:
                con.execute("DELETE FROM jobs")
            await scoring.rebuild_all_embeddings("local", "hashing-768")
            with transaction() as con:
                con.execute(
                    "UPDATE candidates SET score=0, explanation='[]', score_batch_id=NULL"
                )
                con.execute("DELETE FROM scoring_batches")
            replacement_with_vectors_backup = backups.create_backup()

            with transaction() as con:
                con.execute(
                    "INSERT OR REPLACE INTO settings(key,value,secret) VALUES"
                    "('embedding_backend','ollama',0),"
                    "('embedding_model','stale-pre-restore-model',0),"
                    "('embedding_url','http://ollama:11434',0)"
                )
            enqueue_job("rebuild_embeddings")

        rebuild_persist_entered = threading.Event()
        release_rebuild_persist = threading.Event()
        rebuild_persist_finished = threading.Event()
        late_rebuild_exc: list[type[BaseException]] = []
        real_persist_rebuild = scoring._persist_rebuilt_embeddings_stage

        def stalled_late_persist_rebuild(*args, **kwargs):
            try:
                rebuild_persist_entered.set()
                release_rebuild_persist.wait(timeout=5.0)
                try:
                    return real_persist_rebuild(*args, **kwargs)
                except BaseException as exc:
                    late_rebuild_exc.append(type(exc))
                    raise
            finally:
                rebuild_persist_finished.set()

        monkeypatch.setattr(
            scoring, "_persist_rebuilt_embeddings_stage", stalled_late_persist_rebuild
        )
        with respx.mock(assert_all_called=False) as router:
            router.post("http://ollama:11434/api/embed").mock(
                side_effect=lambda req: httpx.Response(
                    200,
                    json={
                        "embeddings": [
                            [0.9, 0.1, 0.2, 0.3]
                            for _ in json.loads(req.content)["input"]
                        ]
                    },
                )
            )
            stop_2 = asyncio.Event()
            worker_2 = asyncio.create_task(worker_loop(main.handle_job, stop_2))
            assert await asyncio.to_thread(rebuild_persist_entered.wait, 5.0)

            stop_2.set()
            with profile_scope(profile_id):
                await asyncio.to_thread(
                    backups.restore_backup, replacement_with_vectors_backup["id"]
                )
            expected_replacement_state_2 = _snapshot_profile_db_state(profile_id)
            assert expected_replacement_state_2["epoch"] == 2

            release_rebuild_persist.set()
            await asyncio.wait_for(worker_2, timeout=3.0)
            assert await asyncio.to_thread(rebuild_persist_finished.wait, 5.0)

        monkeypatch.setattr(
            scoring, "_persist_rebuilt_embeddings_stage", real_persist_rebuild
        )
        assert late_rebuild_exc == [RestoreEpochError]
        assert _snapshot_profile_db_state(profile_id) == expected_replacement_state_2

        # Now stall _prune_stale_embeddings past quiesce(0.05) + restore_backup (epoch 2 -> 3)
        # and prove the late prune thread cannot delete the replacement DB's local vectors!
        with profile_scope(profile_id):
            with transaction() as con:
                con.execute(
                    "INSERT OR REPLACE INTO settings(key,value,secret) VALUES"
                    "('embedding_backend','ollama',0),"
                    "('embedding_model','stale-prune-model',0),"
                    "('embedding_url','http://ollama:11434',0)"
                )
            enqueue_job("rebuild_embeddings")

        prune_entered = threading.Event()
        release_prune = threading.Event()
        prune_finished = threading.Event()
        late_prune_exc: list[type[BaseException]] = []
        real_prune = main._prune_stale_embeddings

        def stalled_late_prune(keep_backend: str, keep_model: str) -> None:
            try:
                prune_entered.set()
                release_prune.wait(timeout=5.0)
                try:
                    return real_prune(keep_backend, keep_model)
                except BaseException as exc:
                    late_prune_exc.append(type(exc))
                    raise
            finally:
                prune_finished.set()

        monkeypatch.setattr(main, "_prune_stale_embeddings", stalled_late_prune)
        with respx.mock(assert_all_called=False) as router:
            router.post("http://ollama:11434/api/embed").mock(
                side_effect=lambda req: httpx.Response(
                    200,
                    json={
                        "embeddings": [
                            [0.9, 0.1, 0.2, 0.3]
                            for _ in json.loads(req.content)["input"]
                        ]
                    },
                )
            )
            stop_3 = asyncio.Event()
            worker_3 = asyncio.create_task(worker_loop(main.handle_job, stop_3))
            assert await asyncio.to_thread(prune_entered.wait, 5.0)

            stop_3.set()
            with profile_scope(profile_id):
                await asyncio.to_thread(
                    backups.restore_backup, replacement_with_vectors_backup["id"]
                )
            expected_replacement_state_3 = _snapshot_profile_db_state(profile_id)
            assert expected_replacement_state_3["epoch"] == 3

            release_prune.set()
            await asyncio.wait_for(worker_3, timeout=3.0)
            assert await asyncio.to_thread(prune_finished.wait, 5.0)

        monkeypatch.setattr(main, "_prune_stale_embeddings", real_prune)
        assert late_prune_exc == [RestoreEpochError]
        assert _snapshot_profile_db_state(profile_id) == expected_replacement_state_3

        # Finally, enqueue a new score job on the replacement profile database at epoch 3 and
        # confirm a fresh worker_loop cleanly claims and completes it!
        with profile_scope(profile_id):
            fresh_job_id = enqueue_job("score")
        stop_4 = asyncio.Event()
        worker_4 = asyncio.create_task(worker_loop(main.handle_job, stop_4))
        for _ in range(100):
            with profile_scope(profile_id):
                if (
                    row("SELECT status FROM jobs WHERE id=?", (fresh_job_id,))["status"]
                    == "complete"
                ):
                    break
            await asyncio.sleep(0.03)
        stop_4.set()
        await asyncio.wait_for(worker_4, timeout=3.0)
        with profile_scope(profile_id):
            assert current_restore_epoch() == 3
            assert (
                row("SELECT status FROM jobs WHERE id=?", (fresh_job_id,))["status"]
                == "complete"
            )
            assert (
                row(
                    "SELECT COUNT(*) AS cnt FROM candidates WHERE score_batch_id IS NOT NULL"
                )["cnt"]
                == 10
            )

    asyncio.run(run())


def test_late_reading_history_scores_and_reset_workers_cannot_contaminate_replacement_profile_state(
    isolated_env, monkeypatch
):
    """Late /api/reading-history/scores and background score threads waking up after
    restore_backup() or reset_profile_history() cannot write stale vectors or poison
    _RATED_READ_VECTOR_CACHE for the replacement profile state.
    """

    monkeypatch.setattr(db_module, "RESTORE_QUIESCENCE_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr(jobs, "JOB_STOP_GRACE_SECONDS", 0.05)

    acct = profiles.create_account("late-rh-restore", _fresh_cred())
    profile_id = acct["profile_id"]
    auth_headers = _session_headers(acct["id"])
    _seed_profile_catalog(profile_id, 6, 8, seed_offset=95)

    async def run():
        with profile_scope(profile_id):
            clean_backup = backups.create_backup()
            with transaction() as con:
                con.execute(
                    "INSERT INTO reads(title,author,rating,read_at,source) "
                    "VALUES('Pre-Restore Extra Book','Author Y',5,'2026-01-01','test')"
                )

        main._RATED_READ_VECTOR_CACHE.clear()
        rh_cache_entered = threading.Event()
        release_rh_cache = threading.Event()
        real_finalize_cache = scoring._finalize_cached_vectors_stage

        def stalled_rh_cache(*args, **kwargs):
            if kwargs.get("persist", True) and not rh_cache_entered.is_set():
                rh_cache_entered.set()
                release_rh_cache.wait(timeout=5.0)
            return real_finalize_cache(*args, **kwargs)

        monkeypatch.setattr(
            scoring, "_finalize_cached_vectors_stage", stalled_rh_cache
        )

        transport = httpx.ASGITransport(app=main.app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as client:
            # 1. Stall cold GET /api/reading-history/scores while restore_backup swaps in clean_backup.
            rh_task = asyncio.create_task(
                client.get("/api/reading-history/scores", headers=auth_headers)
            )
            assert await asyncio.to_thread(rh_cache_entered.wait, 5.0)

            with profile_scope(profile_id):
                await asyncio.to_thread(backups.restore_backup, clean_backup["id"])
            post_restore_snapshot = _snapshot_profile_db_state(profile_id)
            assert post_restore_snapshot["epoch"] == 1
            assert len(post_restore_snapshot["reads"]) == 6

            release_rh_cache.set()
            late_resp = await asyncio.wait_for(rh_task, timeout=5.0)
            assert late_resp.status_code == 409
            assert len(main._RATED_READ_VECTOR_CACHE) == 0
            assert _snapshot_profile_db_state(profile_id) == post_restore_snapshot

            monkeypatch.setattr(
                scoring, "_finalize_cached_vectors_stage", real_finalize_cache
            )

            # Subsequent request against the replacement DB returns 200 for its 6 baseline reads.
            fresh_resp = await client.get(
                "/api/reading-history/scores", headers=auth_headers
            )
            assert fresh_resp.status_code == 200
            assert len(fresh_resp.json()) == 6
            assert len(main._RATED_READ_VECTOR_CACHE) == 1

            # 2. Stall BOTH a background `score` write stage AND a cold `reading_history_scores`
            #    cache write across reset_profile_history(), then release both late threads.
            main._RATED_READ_VECTOR_CACHE.clear()
            with profile_scope(profile_id):
                with transaction() as con:
                    con.execute("DELETE FROM embeddings")
                enqueue_job("score")

            score_persist_entered = threading.Event()
            release_score_persist = threading.Event()
            score_persist_finished = threading.Event()
            late_reset_score_exc: list[type[BaseException]] = []
            real_persist_scores = scoring._persist_scores_stage

            def stalled_score_persist(**kwargs):
                try:
                    score_persist_entered.set()
                    release_score_persist.wait(timeout=5.0)
                    try:
                        return real_persist_scores(**kwargs)
                    except BaseException as exc:
                        late_reset_score_exc.append(type(exc))
                        raise
                finally:
                    score_persist_finished.set()

            rh_reset_entered = threading.Event()
            release_rh_reset = threading.Event()

            def stalled_rh_on_reset(*args, **kwargs):
                if (
                    kwargs.get("persist", True)
                    and jobs.current_job_context() is None
                    and not rh_reset_entered.is_set()
                ):
                    rh_reset_entered.set()
                    release_rh_reset.wait(timeout=5.0)
                return real_finalize_cache(*args, **kwargs)

            monkeypatch.setattr(
                scoring, "_persist_scores_stage", stalled_score_persist
            )
            monkeypatch.setattr(
                scoring, "_finalize_cached_vectors_stage", stalled_rh_on_reset
            )

            stop_reset = asyncio.Event()
            worker_reset = asyncio.create_task(
                worker_loop(main.handle_job, stop_reset)
            )
            rh_reset_task = asyncio.create_task(
                client.get("/api/reading-history/scores", headers=auth_headers)
            )
            assert await asyncio.to_thread(score_persist_entered.wait, 5.0)
            assert await asyncio.to_thread(rh_reset_entered.wait, 5.0)

            stop_reset.set()
            reset_summary = await asyncio.to_thread(reset_profile_history, profile_id)
            assert reset_summary["reset"] is True
            post_reset_snapshot = _snapshot_profile_db_state(profile_id)
            assert post_reset_snapshot["epoch"] == 2
            assert post_reset_snapshot["reads"] == []
            assert post_reset_snapshot["embeddings"] == []
            assert post_reset_snapshot["scoring_batches"] == []

            release_score_persist.set()
            release_rh_reset.set()
            reset_rh_resp = await asyncio.wait_for(rh_reset_task, timeout=5.0)
            await asyncio.wait_for(worker_reset, timeout=3.0)
            assert await asyncio.to_thread(score_persist_finished.wait, 5.0)

            assert late_reset_score_exc == [RestoreEpochError]
            assert reset_rh_resp.status_code == 409
            assert len(main._RATED_READ_VECTOR_CACHE) == 0
            assert _snapshot_profile_db_state(profile_id) == post_reset_snapshot

            monkeypatch.setattr(
                scoring, "_persist_scores_stage", real_persist_scores
            )
            monkeypatch.setattr(
                scoring, "_finalize_cached_vectors_stage", real_finalize_cache
            )

    asyncio.run(run())


def test_concurrent_csv_import_thread_background_scoring_and_reading_history_burst_coordinate_cleanly(
    isolated_env, monkeypatch
):
    """Verify offloaded CSV imports (matching #419's worker-thread execution), background
    scoring jobs, and concurrent /api/reading-history/scores bursts coordinate without
    SQLite lock failures, event-loop stalls, or thread-pool starvation.
    """

    acct_import = profiles.create_account("coord-import", _fresh_cred())
    acct_rh = profiles.create_account("coord-rh", _fresh_cred())
    _seed_profile_catalog(acct_import["profile_id"], 25, 40, seed_offset=101)
    _seed_profile_catalog(acct_rh["profile_id"], 60, 20, seed_offset=102)
    headers_rh = _session_headers(acct_rh["id"])

    csv_lines = ["Title,Author,My Rating,Date Read,Exclusive Shelf"]
    for idx in range(60):
        csv_lines.append(
            f"Imported Novel {idx},Imported Author {idx % 12},{(idx % 5) + 1},2025/03/{(idx % 28) + 1:02d},read"
        )
    csv_bytes = ("\n".join(csv_lines) + "\n").encode("utf-8")

    active_rh_slots = 0
    peak_rh_slots = 0
    slot_lock = threading.Lock()
    real_prep = main._prepare_reading_history_scoring_context

    def tracked_prep(*args, **kwargs):
        nonlocal active_rh_slots, peak_rh_slots
        with slot_lock:
            active_rh_slots += 1
            peak_rh_slots = max(peak_rh_slots, active_rh_slots)
        try:
            return real_prep(*args, **kwargs)
        finally:
            with slot_lock:
                active_rh_slots -= 1

    monkeypatch.setattr(
        main, "_prepare_reading_history_scoring_context", tracked_prep
    )

    def _run_fenced_csv_import(profile_id: str, payload: bytes) -> dict[str, int | str]:
        with profile_scope(profile_id), bind_request_restore_epoch():
            return ingestion.import_csv(payload)

    async def run():
        with profile_scope(acct_import["profile_id"]):
            score_job_id = enqueue_job("score")

        main._RATED_READ_VECTOR_CACHE.clear()
        stop = asyncio.Event()
        transport = httpx.ASGITransport(app=main.app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as client:
            worker = asyncio.create_task(worker_loop(main.handle_job, stop))
            try:
                async def workload():
                    import_task = asyncio.to_thread(
                        _run_fenced_csv_import, acct_import["profile_id"], csv_bytes
                    )
                    rh_tasks = [
                        client.get(
                            f"/api/reading-history/scores?offset={(idx % 3) * 20}&limit=20",
                            headers=headers_rh,
                        )
                        for idx in range(6)
                    ]
                    import_res, *rh_resps = await asyncio.gather(
                        import_task, *rh_tasks
                    )
                    for _ in range(100):
                        with profile_scope(acct_import["profile_id"]):
                            if (
                                row(
                                    "SELECT status FROM jobs WHERE id=?",
                                    (score_job_id,),
                                )["status"]
                                == "complete"
                            ):
                                break
                        await asyncio.sleep(0.03)
                    return import_res, rh_resps

                metrics = await _measure_loop_and_health(client, workload)
            finally:
                stop.set()
                await asyncio.wait_for(worker, timeout=5.0)

        import_result, rh_responses = metrics["result"]
        assert import_result["imported"] == 60
        assert all(resp.status_code == 200 for resp in rh_responses)
        assert all(len(resp.json()) == 20 for resp in rh_responses)
        assert 1 <= peak_rh_slots <= main.READING_HISTORY_SCORE_CONCURRENCY
        assert metrics["max_health_ms"] < 250.0
        with profile_scope(acct_import["profile_id"]):
            assert row("SELECT COUNT(*) AS cnt FROM reads")["cnt"] == 85
            assert (
                row("SELECT status FROM jobs WHERE id=?", (score_job_id,))["status"]
                == "complete"
            )

    asyncio.run(run())


class _FakeBlasController:
    def __init__(
        self,
        *,
        initial_threads: int = 8,
        fail_on_limit: bool = False,
        fail_on_enter: bool = False,
    ) -> None:
        self.initial_threads = initial_threads
        self.active_threads = initial_threads
        self.fail_on_limit = fail_on_limit
        self.fail_on_enter = fail_on_enter
        self.limit_calls: list[tuple[int | None, str | None]] = []
        self.enter_calls = 0
        self.exit_calls = 0

    def limit(self, *, limits: int | None = None, user_api: str | None = None):
        self.limit_calls.append((limits, user_api))
        if self.fail_on_limit:
            raise RuntimeError("simulated controller.limit failure")
        controller = self

        class _Limiter:
            def __enter__(self):
                if controller.fail_on_enter:
                    raise RuntimeError("simulated limiter.__enter__ failure")
                controller.enter_calls += 1
                if limits is not None:
                    controller.active_threads = limits
                return self

            def __exit__(self, exc_type, exc, tb):
                controller.exit_calls += 1
                controller.active_threads = controller.initial_threads
                return False

        return _Limiter()


def test_shared_single_thread_blas_guard_synchronizes_overlapping_threads(monkeypatch):
    assert interaction_personalization._single_thread_blas is ranking._single_thread_blas

    controller = _FakeBlasController(initial_threads=8)
    monkeypatch.setattr(ranking, "_blas_controller", lambda: controller)
    monkeypatch.setattr(ranking, "_BLAS_LIMIT_DEPTH", 0)
    monkeypatch.setattr(ranking, "_BLAS_LIMIT_CONTEXT", None)

    both_inside = threading.Barrier(2, timeout=5.0)
    first_exited = threading.Event()
    observations: dict[str, object] = {}
    errors: list[BaseException] = []

    def ranking_worker() -> None:
        try:
            with ranking._single_thread_blas():
                both_inside.wait()
                observations["ranking_threads_overlap"] = controller.active_threads
                observations["ranking_depth_overlap"] = ranking._BLAS_LIMIT_DEPTH
        except BaseException as exc:  # pragma: no cover - surfaced below
            errors.append(exc)
        finally:
            first_exited.set()

    def personalization_worker() -> None:
        try:
            with interaction_personalization._single_thread_blas():
                both_inside.wait()
                observations["personalization_threads_overlap"] = (
                    controller.active_threads
                )
                assert first_exited.wait(timeout=5.0)
                observations["threads_after_first_exit"] = controller.active_threads
                observations["exit_calls_after_first_exit"] = controller.exit_calls
                observations["depth_after_first_exit"] = ranking._BLAS_LIMIT_DEPTH
        except BaseException as exc:  # pragma: no cover - surfaced below
            errors.append(exc)

    t1 = threading.Thread(target=ranking_worker)
    t2 = threading.Thread(target=personalization_worker)
    t1.start()
    t2.start()
    t1.join(timeout=5.0)
    t2.join(timeout=5.0)

    assert not errors
    assert not t1.is_alive() and not t2.is_alive()
    assert observations == {
        "ranking_threads_overlap": 1,
        "ranking_depth_overlap": 2,
        "personalization_threads_overlap": 1,
        "threads_after_first_exit": 1,
        "exit_calls_after_first_exit": 0,
        "depth_after_first_exit": 1,
    }
    assert controller.limit_calls == [(1, "blas")]
    assert controller.enter_calls == 1
    assert controller.exit_calls == 1
    assert controller.active_threads == 8
    assert ranking._BLAS_LIMIT_DEPTH == 0
    assert ranking._BLAS_LIMIT_CONTEXT is None


def test_shared_single_thread_blas_guard_with_real_controller():
    controller = ranking._blas_controller()
    if controller is None:
        pytest.skip("threadpoolctl controller unavailable")

    def _blas_thread_counts() -> list[int]:
        return [
            int(info["num_threads"])
            for info in controller.info()
            if info.get("user_api") == "blas"
        ]

    before = _blas_thread_counts()
    if not before:
        pytest.skip("no BLAS runtime reported by threadpoolctl")

    both_inside = threading.Barrier(2, timeout=5.0)
    first_exited = threading.Event()
    observed_while_second_active: list[int] = []
    errors: list[BaseException] = []

    def worker_a() -> None:
        try:
            with ranking._single_thread_blas():
                both_inside.wait()
        except BaseException as exc:  # pragma: no cover - surfaced below
            errors.append(exc)
        finally:
            first_exited.set()

    def worker_b() -> None:
        try:
            with interaction_personalization._single_thread_blas():
                both_inside.wait()
                assert first_exited.wait(timeout=5.0)
                observed_while_second_active.extend(_blas_thread_counts())
        except BaseException as exc:  # pragma: no cover - surfaced below
            errors.append(exc)

    t1 = threading.Thread(target=worker_a)
    t2 = threading.Thread(target=worker_b)
    t1.start()
    t2.start()
    t1.join(timeout=5.0)
    t2.join(timeout=5.0)

    assert not errors
    assert observed_while_second_active == [1] * len(before)
    assert _blas_thread_counts() == before
    assert ranking._BLAS_LIMIT_DEPTH == 0
    assert ranking._BLAS_LIMIT_CONTEXT is None


def test_single_thread_blas_guard_edge_cases(monkeypatch):
    monkeypatch.setattr(ranking, "_BLAS_LIMIT_DEPTH", 0)
    monkeypatch.setattr(ranking, "_BLAS_LIMIT_CONTEXT", None)

    # 1. None controller acts as a no-op without modifying counters or context.
    monkeypatch.setattr(ranking, "_blas_controller", lambda: None)
    with ranking._single_thread_blas():
        assert ranking._BLAS_LIMIT_DEPTH == 0
        assert ranking._BLAS_LIMIT_CONTEXT is None
    assert ranking._BLAS_LIMIT_DEPTH == 0
    assert ranking._BLAS_LIMIT_CONTEXT is None

    # 2. Nested calls on the same thread work without deadlock and restore once.
    controller = _FakeBlasController(initial_threads=4)
    monkeypatch.setattr(ranking, "_blas_controller", lambda: controller)
    with ranking._single_thread_blas():
        assert controller.active_threads == 1
        assert ranking._BLAS_LIMIT_DEPTH == 1
        with interaction_personalization._single_thread_blas():
            assert controller.active_threads == 1
            assert ranking._BLAS_LIMIT_DEPTH == 2
            assert controller.enter_calls == 1
            assert controller.exit_calls == 0
        assert controller.active_threads == 1
        assert ranking._BLAS_LIMIT_DEPTH == 1
        assert controller.exit_calls == 0
    assert controller.active_threads == 4
    assert controller.enter_calls == 1
    assert controller.exit_calls == 1
    assert ranking._BLAS_LIMIT_DEPTH == 0
    assert ranking._BLAS_LIMIT_CONTEXT is None

    # 3. Exception inside the block restores the limit cleanly on exit.
    with pytest.raises(ValueError, match="boom"):
        with ranking._single_thread_blas():
            assert controller.active_threads == 1
            assert ranking._BLAS_LIMIT_DEPTH == 1
            raise ValueError("boom")
    assert controller.active_threads == 4
    assert controller.enter_calls == 2
    assert controller.exit_calls == 2
    assert ranking._BLAS_LIMIT_DEPTH == 0
    assert ranking._BLAS_LIMIT_CONTEXT is None

    # 4. Concurrent thread error does not restore early while peer is active.
    both_inside = threading.Barrier(2, timeout=5.0)
    failing_exited = threading.Event()
    peer_observations: dict[str, int] = {}
    peer_errors: list[BaseException] = []

    def failing_worker() -> None:
        try:
            with ranking._single_thread_blas():
                both_inside.wait()
                raise RuntimeError("worker failed")
        except RuntimeError:
            pass
        finally:
            failing_exited.set()

    def healthy_worker() -> None:
        try:
            with interaction_personalization._single_thread_blas():
                both_inside.wait()
                assert failing_exited.wait(timeout=5.0)
                peer_observations["threads"] = controller.active_threads
                peer_observations["depth"] = ranking._BLAS_LIMIT_DEPTH
        except BaseException as exc:  # pragma: no cover - surfaced below
            peer_errors.append(exc)

    tf = threading.Thread(target=failing_worker)
    th = threading.Thread(target=healthy_worker)
    tf.start()
    th.start()
    tf.join(timeout=5.0)
    th.join(timeout=5.0)
    assert not peer_errors
    assert peer_observations == {"threads": 1, "depth": 1}
    assert controller.active_threads == 4
    assert ranking._BLAS_LIMIT_DEPTH == 0
    assert ranking._BLAS_LIMIT_CONTEXT is None

    # 5. Entry failure in controller.limit or __enter__ does not leak depth/context.
    failing_limit = _FakeBlasController(initial_threads=4, fail_on_limit=True)
    monkeypatch.setattr(ranking, "_blas_controller", lambda: failing_limit)
    with pytest.raises(RuntimeError, match="simulated controller.limit failure"):
        with ranking._single_thread_blas():
            pytest.fail("body should not execute when controller.limit fails")
    assert ranking._BLAS_LIMIT_DEPTH == 0
    assert ranking._BLAS_LIMIT_CONTEXT is None
    assert failing_limit.exit_calls == 0

    failing_enter = _FakeBlasController(initial_threads=4, fail_on_enter=True)
    monkeypatch.setattr(ranking, "_blas_controller", lambda: failing_enter)
    with pytest.raises(RuntimeError, match="simulated limiter.__enter__ failure"):
        with ranking._single_thread_blas():
            pytest.fail("body should not execute when limiter.__enter__ fails")
    assert ranking._BLAS_LIMIT_DEPTH == 0
    assert ranking._BLAS_LIMIT_CONTEXT is None
    assert failing_enter.exit_calls == 0


def test_engine_dockerfile_pins_blas_and_omp_threads():
    dockerfile_path = Path(__file__).resolve().parents[1] / "Dockerfile"
    text = dockerfile_path.read_text(encoding="utf-8")
    runtime_stage = text.split("AS runtime", maxsplit=1)[1]
    env_lines = [
        line.strip()
        for line in runtime_stage.splitlines()
        if line.strip().startswith("ENV ")
    ]
    assert env_lines
    env_tokens = " ".join(env_lines).split()
    assert "OPENBLAS_NUM_THREADS=1" in env_tokens
    assert "OMP_NUM_THREADS=1" in env_tokens
