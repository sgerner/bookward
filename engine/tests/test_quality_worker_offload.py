"""Tests for offloading candidate quality audit stages to fenced worker threads."""

from __future__ import annotations

import asyncio
import gc
import json
import socket
import sqlite3
import threading
import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
import uvicorn

from afterword_engine import (
    backups,
    database as db_module,
    jobs,
    main,
    profiles,
    quality,
)
from afterword_engine.config import settings
from afterword_engine.covers import (
    GOOGLE_BOOKS_SEARCH,
    OPEN_LIBRARY_SEARCH,
)
from afterword_engine.database import (
    JobClaimError,
    RestoreEpochError,
    connect,
    current_restore_epoch,
    database_lock,
    initialize,
    reset_profile_history,
    row,
    rows,
    transaction,
    upsert_setting,
)
from afterword_engine.jobs import enqueue_job, worker_loop
from afterword_engine.quality import (
    APPLE_BOOKS_SEARCH,
    QUALITY_VERSION,
    audit_candidates,
)
from afterword_engine.tenancy import (
    ProfileDeletedError,
    current_profile_id,
    profile_database_path,
    profile_scope,
)


def _fresh_cred() -> str:
    return f"cred-{uuid.uuid4().hex}"


@pytest.fixture()
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    main._RATED_READ_VECTOR_CACHE.clear()
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    monkeypatch.setattr(settings, "backup_dir", str(tmp_path / "backups"))
    monkeypatch.setattr(settings, "enable_background_loops", False)
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)
    monkeypatch.setattr(jobs, "QUALITY_RECOVERY_COOLDOWN_SECONDS", 0)
    profiles.initialize_auth()
    if profiles.account_count() == 0:
        profiles.create_first_admin("owner", _fresh_cred())
    initialize(seed_demo=False)
    yield tmp_path
    main._RATED_READ_VECTOR_CACHE.clear()


def _session_headers(account_id: str, profile_id: str) -> dict[str, str]:
    profiles.update_password(account_id, _fresh_cred())
    created = profiles.create_session(account_id)
    session_val = created[0] if isinstance(created, tuple) else created["token"]
    return {
        "x-bookward-session": session_val,
        "x-bookward-profile": profile_id,
    }


def _mock_catalog_routes(router: respx.MockRouter, *, observed_api_keys: list[str] | None = None, on_ol_call=None) -> None:
    def ol_handler(request: httpx.Request) -> httpx.Response:
        if on_ol_call is not None:
            on_ol_call(request)
        title = request.url.params.get("title", "") or request.url.params.get("q", "Book")
        author = request.url.params.get("author", "") or "Catalog Author"
        slug = "".join(ch if ch.isalnum() else "" for ch in title)[:24] or "BOOK"
        return httpx.Response(
            200,
            json={
                "docs": [
                    {
                        "key": f"/works/OL{abs(hash(title)) % 900000 + 100000}W",
                        "title": title,
                        "author_name": [author],
                        "first_publish_year": 2021,
                        "subject": ["Science Fiction", "Speculative"],
                    }
                ]
            },
        )

    def gb_handler(request: httpx.Request) -> httpx.Response:
        if observed_api_keys is not None:
            observed_api_keys.append(request.url.params.get("key", ""))
        q_param = request.url.params.get("q", "Book")
        return httpx.Response(
            200,
            json={
                "items": [
                    {
                        "id": f"gb-{abs(hash(q_param)) % 100000}",
                        "volumeInfo": {
                            "title": q_param.split(" ")[0] if q_param else "Book",
                            "authors": ["Catalog Author"],
                            "description": "Detailed catalog description for enrichment verification " * 3,
                            "categories": ["Fiction"],
                            "publishedDate": "2021-05-01",
                        },
                    }
                ]
            },
        )

    router.get(OPEN_LIBRARY_SEARCH).mock(side_effect=ol_handler)
    router.get(url__regex=r"^https://openlibrary\.org/works/.*\.json$").mock(
        return_value=httpx.Response(
            200,
            json={
                "description": "Open Library work synopsis with sufficient detail for enrichment.",
                "subjects": ["Science Fiction"],
            },
        )
    )
    router.get(GOOGLE_BOOKS_SEARCH).mock(side_effect=gb_handler)
    router.get(APPLE_BOOKS_SEARCH).mock(
        return_value=httpx.Response(200, json={"resultCount": 0, "results": []})
    )


def _seed_audit_catalog(
    profile_id: str,
    *,
    n_pending: int = 25,
    n_accepted: int = 0,
    n_duplicates: int = 0,
    n_reads: int = 0,
    n_shortlisted: int = 0,
    google_api_key: str = "",
) -> dict[str, Any]:
    with profile_scope(profile_id):
        initialize(seed_demo=False)
        with transaction() as con:
            source_id = con.execute(
                "INSERT INTO sources(name,url,enabled,weight,kind,lifecycle) "
                "VALUES('Audit Feed','https://example.test/rss.xml',1,1.0,'rss','permanent')"
            ).lastrowid

            read_rows = [
                (
                    f"Read Overlap Book {idx}",
                    f"Overlap Author {idx % 40}",
                    5,
                    "2025-02-01",
                    "goodreads",
                    f"/works/OL{500000 + idx}W",
                )
                for idx in range(n_reads)
            ]
            if read_rows:
                con.executemany(
                    "INSERT INTO reads(title,author,rating,read_at,source,openlibrary_work_id) "
                    "VALUES(?,?,?,?,?,?)",
                    read_rows,
                )

            pending_ids: list[int] = []
            for idx in range(n_pending):
                title = f"Pending Novel {idx}"
                author = f"Pending Writer {idx}"
                cid = con.execute(
                    "INSERT INTO candidates(source_id,title,author,description,genres,normalized_key,status) "
                    "VALUES(?,?,?,'','[\"Fiction\"]',?,'new')",
                    (source_id, title, author, f"{title.casefold()}::{author.casefold()}"),
                ).lastrowid
                pending_ids.append(int(cid))
                con.execute(
                    "INSERT OR REPLACE INTO candidate_quality(candidate_id,quality_status,quality_score,audit_version) "
                    "VALUES(?,'pending',0,'candidate-quality-v1')",
                    (cid,),
                )

            shortlist_rows = []
            for idx in range(n_shortlisted):
                title = f"Shortlisted Work {idx}"
                author = f"Shortlist Author {idx}"
                cid = con.execute(
                    "INSERT INTO candidates(source_id,title,author,description,genres,normalized_key,status) "
                    "VALUES(?,?,?,'Saved synopsis','[\"Fiction\"]',?,'saved')",
                    (source_id, title, author, f"{title.casefold()}::{author.casefold()}"),
                ).lastrowid
                shortlist_rows.append(
                    (
                        cid,
                        "accepted",
                        0.95,
                        "openlibrary",
                        f"/works/OL{700000 + idx}W",
                        f"/works/OL{700000 + idx}W",
                        f"/works/OL{700000 + idx}W",
                        QUALITY_VERSION,
                        "2026-06-01T00:00:00+00:00",
                    )
                )
            if shortlist_rows:
                con.executemany(
                    "INSERT OR REPLACE INTO candidate_quality(candidate_id,quality_status,quality_score,"
                    "provider,provider_id,work_id,openlibrary_work_id,audit_version,audited_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?)",
                    shortlist_rows,
                )

            accepted_cands = []
            for idx in range(n_accepted):
                if n_reads and idx < min(20, n_reads):
                    title = f"Read Overlap Book {idx}"
                    author = f"Overlap Author {idx % 40}"
                    work_id = f"/works/OL{500000 + idx}W"
                elif n_shortlisted and idx < min(20, n_reads) + min(15, n_shortlisted):
                    s_idx = idx - min(20, n_reads)
                    title = f"Shortlisted Work {s_idx}"
                    author = f"Shortlist Author {s_idx}"
                    work_id = f"/works/OL{700000 + s_idx}W"
                else:
                    title = f"Settled Catalog Book {idx}"
                    author = f"Settled Author {idx % 120}"
                    work_id = f"/works/OL{800000 + idx}W"
                accepted_cands.append(
                    (
                        source_id,
                        title,
                        author,
                        f"Catalog description for book {idx} with rich literary detail.",
                        '["Science Fiction","Speculative"]',
                        f"{title.casefold()}::{author.casefold()}::{idx}",
                        "recommended" if idx % 3 else "new",
                        round(72.5 + (idx % 20), 1) if idx % 3 else 0.0,
                        work_id,
                    )
                )

            accepted_qual = []
            for row_tuple in accepted_cands:
                cid = con.execute(
                    "INSERT INTO candidates(source_id,title,author,description,genres,normalized_key,status,score) "
                    "VALUES(?,?,?,?,?,?,?,?)",
                    row_tuple[:8],
                ).lastrowid
                work_id = row_tuple[8]
                accepted_qual.append(
                    (
                        cid,
                        "accepted",
                        0.93,
                        "openlibrary",
                        work_id,
                        work_id,
                        work_id,
                        QUALITY_VERSION,
                        "2026-06-01T00:00:00+00:00",
                    )
                )

            for idx in range(n_duplicates):
                base_idx = idx % max(1, n_accepted) if n_accepted else idx
                title = f"Settled Catalog Book {base_idx}"
                author = f"Settled Author {base_idx % 120}"
                work_id = f"/works/OL{800000 + base_idx}W"
                cid = con.execute(
                    "INSERT INTO candidates(source_id,title,author,description,genres,normalized_key,status,score) "
                    "VALUES(?,?,?,'','[\"Science Fiction\"]',?,'new',0)",
                    (source_id, title, author, f"dup::{idx}::{title.casefold()}::{author.casefold()}"),
                ).lastrowid
                accepted_qual.append(
                    (
                        cid,
                        "accepted",
                        0.84,
                        "openlibrary",
                        work_id,
                        work_id,
                        work_id,
                        QUALITY_VERSION,
                        "2026-06-01T00:00:00+00:00",
                    )
                )

            if accepted_qual:
                con.executemany(
                    "INSERT OR REPLACE INTO candidate_quality(candidate_id,quality_status,quality_score,"
                    "provider,provider_id,work_id,openlibrary_work_id,audit_version,audited_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?)",
                    accepted_qual,
                )

        if google_api_key:
            upsert_setting("association_google_books_api_key", google_api_key)

        return {"source_id": int(source_id), "pending_ids": pending_ids}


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


def _free_tcp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def test_audit_candidates_offloads_all_read_and_write_stages_keeps_http_and_progress_on_loop_and_does_not_cache_key(
    isolated_env, monkeypatch
):
    acct = profiles.create_account("offload-threads", _fresh_cred())
    profile_id = acct["profile_id"]
    first_key = f"gb-key-one-{uuid.uuid4().hex[:8]}"
    second_key = f"gb-key-two-{uuid.uuid4().hex[:8]}"
    _seed_audit_catalog(
        profile_id,
        n_pending=25,
        n_accepted=10,
        n_duplicates=3,
        n_reads=4,
        google_api_key=first_key,
    )
    profile_path = profile_database_path(profile_id)
    lock = database_lock(profile_path)

    stage_threads: dict[str, set[int]] = {}
    for stage_name in (
        "_count_audit_candidates_stage",
        "_select_audit_candidates_stage",
        "_empty_audit_dedupe_stage",
        "_plan_dry_run_subbatch_stage",
        "_persist_audit_subbatch_stage",
        "_dedupe_audit_candidates_stage",
        "_count_remaining_audit_candidates_stage",
    ):
        orig_fn = getattr(quality, stage_name)

        def _wrap(name, fn):
            def wrapped(*args, **kwargs):
                stage_threads.setdefault(name, set()).add(threading.get_ident())
                return fn(*args, **kwargs)

            return wrapped

        monkeypatch.setattr(quality, stage_name, _wrap(stage_name, orig_fn))

    unseal_threads: list[int] = []
    real_unseal = db_module.unseal

    def tracked_unseal(value: str) -> str:
        unseal_threads.append(threading.get_ident())
        return real_unseal(value)

    monkeypatch.setattr(db_module, "unseal", tracked_unseal)

    audit_one_threads: list[int] = []
    audit_one_open_conns: list[int] = []
    real_audit_one = quality._audit_one

    async def tracked_audit_one(*args, **kwargs):
        audit_one_threads.append(threading.get_ident())
        audit_one_open_conns.append(lock._connections)
        return await real_audit_one(*args, **kwargs)

    monkeypatch.setattr(quality, "_audit_one", tracked_audit_one)

    progress_threads: list[int] = []
    progress_snapshots: list[dict[str, Any]] = []

    def on_progress(snapshot: dict[str, Any]) -> None:
        progress_threads.append(threading.get_ident())
        progress_snapshots.append(dict(snapshot))

    observed_gb_keys: list[str] = []

    async def run():
        loop_tid = threading.get_ident()
        with respx.mock(assert_all_called=False) as router:
            _mock_catalog_routes(router, observed_api_keys=observed_gb_keys)
            with profile_scope(profile_id):
                # 1. count_only scan
                count_res = await audit_candidates(only_pending=True, count_only=True, limit=15)
                assert count_res["count_only"] is True
                assert count_res["due"] == 25
                assert count_res["selected"] == 15
                assert count_res["remaining"] == 10
                assert lock._connections == 0

                # 2. dry_run preview across 2 sub-batches
                dry_res = await audit_candidates(
                    only_pending=True,
                    dry_run=True,
                    limit=15,
                    progress_callback=on_progress,
                )
                assert dry_res["dry_run"] is True
                assert dry_res["audited"] == 15
                assert dry_res["remaining"] == 10
                assert lock._connections == 0

                # 3. Mutating audit of first 15 pending rows with first_key
                mut_res_1 = await audit_candidates(
                    only_pending=True,
                    limit=15,
                    progress_callback=on_progress,
                )
                assert mut_res_1["audited"] == 15
                assert mut_res_1["accepted"] == 15
                assert mut_res_1["remaining"] == 10
                assert mut_res_1["deduped"] >= 3
                assert lock._connections == 0
                assert first_key in observed_gb_keys

                # Rotate encrypted Google Books API key and verify no stale key cache is used
                observed_gb_keys.clear()
                upsert_setting("association_google_books_api_key", second_key)
                mut_res_2 = await audit_candidates(
                    only_pending=True,
                    limit=15,
                    progress_callback=on_progress,
                )
                assert mut_res_2["audited"] == 10
                assert mut_res_2["remaining"] == 0
                assert observed_gb_keys and all(k == second_key for k in observed_gb_keys)

                # 4. Empty-batch mutating audit runs _empty_audit_dedupe_stage off the loop
                empty_res = await audit_candidates(only_pending=True, limit=15)
                assert empty_res["audited"] == 0
                assert empty_res["remaining"] == 0
                assert lock._connections == 0

        return loop_tid

    loop_tid = asyncio.run(run())

    for stage_name in (
        "_count_audit_candidates_stage",
        "_select_audit_candidates_stage",
        "_empty_audit_dedupe_stage",
        "_plan_dry_run_subbatch_stage",
        "_persist_audit_subbatch_stage",
        "_dedupe_audit_candidates_stage",
        "_count_remaining_audit_candidates_stage",
    ):
        assert stage_threads.get(stage_name), f"Expected {stage_name} to run"
        assert all(tid != loop_tid for tid in stage_threads[stage_name]), stage_name

    assert unseal_threads
    assert all(tid != loop_tid for tid in unseal_threads)

    assert audit_one_threads
    assert all(tid == loop_tid for tid in audit_one_threads)
    assert all(conn_count == 0 for conn_count in audit_one_open_conns)

    assert len(progress_snapshots) >= 5
    assert all(tid == loop_tid for tid in progress_threads)


def test_direct_non_job_fallback_http_route_and_all_six_handle_job_callers_preserve_contracts(
    isolated_env, monkeypatch
):
    acct = profiles.create_account("callers-parity", _fresh_cred())
    profile_id = acct["profile_id"]
    headers = _session_headers(acct["id"], profile_id)
    seeded = _seed_audit_catalog(profile_id, n_pending=12, n_accepted=4, n_duplicates=1)
    source_id = seeded["source_id"]

    tx_modes: list[str] = []
    real_fenced_tx = quality.fenced_write_transaction
    real_plain_tx = quality.transaction

    from contextlib import contextmanager

    @contextmanager
    def tracked_audit_write_tx():
        if quality.active_job_claim() is not None:
            tx_modes.append("fenced")
            with real_fenced_tx() as con:
                yield con
        else:
            tx_modes.append("plain")
            with real_plain_tx() as con:
                yield con

    monkeypatch.setattr(quality, "_audit_write_transaction", tracked_audit_write_tx)

    async def fake_scan_source(_source):
        with transaction() as con:
            title = f"Scanned Book {uuid.uuid4().hex[:6]}"
            cid = con.execute(
                "INSERT INTO candidates(source_id,title,author,normalized_key,status) "
                "VALUES(?,?,'Feed Author',?,'new')",
                (source_id, title, f"{title.casefold()}::feed author"),
            ).lastrowid
            con.execute(
                "INSERT OR REPLACE INTO candidate_quality(candidate_id,quality_status,quality_score,audit_version) "
                "VALUES(?,'pending',0,'candidate-quality-v1')",
                (cid,),
            )
            con.execute(
                "UPDATE sources SET last_status='ok:1', last_scanned_at=CURRENT_TIMESTAMP, "
                "last_attempted_at=CURRENT_TIMESTAMP WHERE id=?",
                (source_id,),
            )
        return 1

    async def fake_refresh_missing():
        return 0

    class _FakeAssocResult:
        id = "assoc-run-1"
        provider = "openlibrary"
        status = "complete"
        seeds = 1
        edges = 1
        persisted = 1

    async def fake_run_assoc(_provider, _reads, persist=True):
        await fake_scan_source(None)
        return _FakeAssocResult()

    monkeypatch.setattr(main, "scan_source", fake_scan_source)
    monkeypatch.setattr(main, "refresh_missing_candidate_metadata", fake_refresh_missing)
    monkeypatch.setattr(main, "run_association_provider", fake_run_assoc)

    async def run():
        with respx.mock(assert_all_called=False) as router:
            _mock_catalog_routes(router)

            # A. Direct non-job caller falls back to transaction() when active_job_claim() is None
            with profile_scope(profile_id):
                with real_plain_tx() as con:
                    con.execute(
                        "INSERT INTO jobs(id,kind,status,progress) VALUES('direct-job','candidate_quality','running',0)"
                    )
                tx_modes.clear()
                direct_res = await audit_candidates(
                    only_pending=True,
                    limit=2,
                    job_id="direct-job",
                )
                assert direct_res["audited"] == 2
                assert "plain" in tx_modes
                assert "fenced" not in tx_modes
                assert row("SELECT progress FROM jobs WHERE id='direct-job'")["progress"] == pytest.approx(1.0)
                with real_plain_tx() as con:
                    con.execute("DELETE FROM jobs WHERE id='direct-job'")

            # B. POST /api/candidates/audit count_only and dry_run routes
            transport = httpx.ASGITransport(app=main.app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                count_resp = await client.post(
                    "/api/candidates/audit?count_only=true&limit=5",
                    headers=headers,
                )
                assert count_resp.status_code == 200
                count_json = count_resp.json()
                assert count_json["count_only"] is True
                assert count_json["due"] == 10
                assert count_json["selected"] == 5

                dry_resp = await client.post(
                    "/api/candidates/audit?dry_run=true&limit=5",
                    headers=headers,
                )
                assert dry_resp.status_code == 200
                dry_json = dry_resp.json()
                assert dry_json["dry_run"] is True
                assert dry_json["audited"] == 5
                assert dry_json["remaining"] == 5

            # C. All six handle_job branches executing under worker_loop use fenced_write_transaction
            async def run_one_job(job_id: str) -> dict[str, Any]:
                stop = asyncio.Event()
                worker = asyncio.create_task(worker_loop(main.handle_job, stop))
                try:
                    for _ in range(120):
                        with profile_scope(profile_id):
                            jrow = row(
                                "SELECT status,result,error FROM jobs WHERE id=?",
                                (job_id,),
                            )
                            if jrow and jrow["status"] in {"complete", "failed"}:
                                assert jrow["status"] == "complete", jrow["error"]
                                return json.loads(jrow["result"])
                        await asyncio.sleep(0.02)
                    raise AssertionError(f"Job {job_id} did not complete in time")
                finally:
                    stop.set()
                    await asyncio.wait_for(worker, timeout=3.0)

            # 1) candidate_quality
            with profile_scope(profile_id):
                with real_plain_tx() as con:
                    con.execute("DELETE FROM jobs")
                tx_modes.clear()
                cq_job = enqueue_job("candidate_quality")
            cq_res = await run_one_job(cq_job)
            assert cq_res["audited"] == 10
            assert "fenced" in tx_modes
            assert "plain" not in tx_modes

            # 2) candidate_quality_recovery (normal branch)
            with profile_scope(profile_id):
                await fake_scan_source(None)
                with real_plain_tx() as con:
                    con.execute("DELETE FROM jobs")
                rec_normal_job = enqueue_job("candidate_quality_recovery")
            rec_normal_res = await run_one_job(rec_normal_job)
            assert rec_normal_res["audited"] == 1

            # 3) candidate_quality_recovery (retry_cutoff branch)
            with profile_scope(profile_id):
                with real_plain_tx() as con:
                    title = "Quarantined Retry Novel"
                    cid = con.execute(
                        "INSERT INTO candidates(source_id,title,author,normalized_key,status) "
                        "VALUES(?,?,'Retry Author',?,'new')",
                        (source_id, title, f"{title.casefold()}::retry author"),
                    ).lastrowid
                    con.execute(
                        "INSERT OR REPLACE INTO candidate_quality(candidate_id,quality_status,quality_score,"
                        "flags_json,audit_version,audited_at) "
                        "VALUES(?,'quarantine',0,'[\"catalog_unmatched\"]',?,'2025-01-01T00:00:00+00:00')",
                        (cid, QUALITY_VERSION),
                    )
                    con.execute("DELETE FROM jobs")
                upsert_setting(
                    main.QUALITY_RETRY_QUARANTINED_BEFORE_KEY,
                    "2026-12-01T00:00:00+00:00",
                )
                rec_retry_job = enqueue_job("candidate_quality_recovery")
            rec_retry_res = await run_one_job(rec_retry_job)
            assert rec_retry_res["audited"] >= 1

            # 4) association:openlibrary
            with profile_scope(profile_id):
                upsert_setting("association_openlibrary_enabled", "1")
                with real_plain_tx() as con:
                    con.execute(
                        "INSERT INTO reads(title,author,rating,source,openlibrary_work_id) "
                        "VALUES('Seed Book','Seed Author',5,'goodreads','/works/OL111111W')"
                    )
                    con.execute("DELETE FROM jobs")
                assoc_job = enqueue_job("association:openlibrary")
            assoc_res = await run_one_job(assoc_job)
            assert assoc_res["provider"] == "openlibrary"
            assert assoc_res["quality"]["audited"] == 1

            # 5) source:<id>
            with profile_scope(profile_id):
                with real_plain_tx() as con:
                    con.execute("DELETE FROM jobs")
                src_job = enqueue_job(f"source:{source_id}")
            src_res = await run_one_job(src_job)
            assert src_res["collected"] == 1
            assert src_res["quality"]["audited"] == 1

            # 6) sync
            with profile_scope(profile_id):
                with real_plain_tx() as con:
                    con.execute("UPDATE sources SET enabled=0 WHERE id!=?", (source_id,))
                    con.execute("DELETE FROM jobs")
                sync_job = enqueue_job("sync")
            sync_res = await run_one_job(sync_job)
            assert sync_res["collected"] == 1
            assert sync_res["quality"]["audited"] == 1

    asyncio.run(run())


def test_cancellation_lost_lease_restore_epoch_profile_deletion_and_sqlite_oserror_fail_closed(
    isolated_env, monkeypatch
):
    monkeypatch.setattr(db_module, "RESTORE_QUIESCENCE_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr(jobs, "JOB_STOP_GRACE_SECONDS", 0.05)

    acct = profiles.create_account("fencing-audit", _fresh_cred())
    profile_id = acct["profile_id"]
    headers = _session_headers(acct["id"], profile_id)
    _seed_audit_catalog(profile_id, n_pending=25, n_accepted=12, n_duplicates=4, n_reads=3)
    db_path = profile_database_path(profile_id)
    lock = database_lock(db_path)

    async def run():
        with respx.mock(assert_all_called=False) as router:
            _mock_catalog_routes(router)

            # 1. Cancel active worker mid-subbatch inside BEGIN IMMEDIATE -> drains & rolls back uncommitted rows
            with profile_scope(profile_id):
                cancel_job_id = enqueue_job("candidate_quality")

            subbatch_in_tx = threading.Event()
            release_subbatch = threading.Event()
            subbatch_exited = threading.Event()
            real_store_result = quality._store_result
            real_persist_subbatch = quality._persist_audit_subbatch_stage
            stored_in_cancelled_tx = 0

            def gated_store_result(con, candidate, result, *, plan=None):
                nonlocal stored_in_cancelled_tx
                changed = real_store_result(con, candidate, result, plan=plan)
                stored_in_cancelled_tx += 1
                if stored_in_cancelled_tx == 5:
                    subbatch_in_tx.set()
                    release_subbatch.wait(timeout=5.0)
                return changed

            def tracked_persist(*args, **kwargs):
                try:
                    return real_persist_subbatch(*args, **kwargs)
                finally:
                    subbatch_exited.set()

            monkeypatch.setattr(quality, "_store_result", gated_store_result)
            monkeypatch.setattr(quality, "_persist_audit_subbatch_stage", tracked_persist)

            stop_1 = asyncio.Event()
            worker_1 = asyncio.create_task(worker_loop(main.handle_job, stop_1))
            assert await asyncio.to_thread(subbatch_in_tx.wait, 5.0)

            worker_1.cancel()
            await asyncio.sleep(0.05)
            assert not worker_1.done()

            release_subbatch.set()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(worker_1, timeout=3.0)

            assert subbatch_exited.is_set()
            assert lock._connections == 0
            assert len(lock._active_write_stages) == 0
            monkeypatch.setattr(quality, "_store_result", real_store_result)
            monkeypatch.setattr(quality, "_persist_audit_subbatch_stage", real_persist_subbatch)

            with profile_scope(profile_id):
                assert (
                    row(
                        "SELECT COUNT(*) AS cnt FROM candidate_quality WHERE quality_status='pending'"
                    )["cnt"]
                    == 25
                )
                requeued = row(
                    "SELECT status, attempts, lease_token FROM jobs WHERE id=?",
                    (cancel_job_id,),
                )
                assert requeued == {
                    "status": "queued",
                    "attempts": 0,
                    "lease_token": None,
                }
                with transaction() as con:
                    con.execute("DELETE FROM jobs WHERE id=?", (cancel_job_id,))

            # 1b. Stolen/lost job lease mid-subbatch inside BEGIN IMMEDIATE fails post-write fence & rolls back
            with profile_scope(profile_id):
                lease_job_id = enqueue_job("candidate_quality")
                valid_lease = f"lease-{uuid.uuid4().hex}"
                with transaction() as con:
                    con.execute(
                        "UPDATE jobs SET status='running', lease_token=? WHERE id=?",
                        (valid_lease, lease_job_id),
                    )

                lease_stolen = False

                def steal_lease_on_last_row(con, candidate, result, *, plan=None):
                    nonlocal lease_stolen
                    changed = real_store_result(con, candidate, result, plan=plan)
                    if not lease_stolen:
                        lease_stolen = True
                        con.execute(
                            "UPDATE jobs SET lease_token='stolen-lease-token' WHERE id=?",
                            (lease_job_id,),
                        )
                    return changed

                monkeypatch.setattr(quality, "_store_result", steal_lease_on_last_row)
                with jobs.bind_job_claim(lease_job_id, valid_lease):
                    with pytest.raises(JobClaimError):
                        await audit_candidates(only_pending=True, limit=10, job_id=lease_job_id)
                monkeypatch.setattr(quality, "_store_result", real_store_result)

                assert (
                    row(
                        "SELECT COUNT(*) AS cnt FROM candidate_quality WHERE quality_status='pending'"
                    )["cnt"]
                    == 25
                )
                with transaction() as con:
                    con.execute("DELETE FROM jobs WHERE id=?", (lease_job_id,))

            # 2. sqlite3.Error and OSError fail closed mid-subbatch without partial commits
            with profile_scope(profile_id):
                for exc_cls in (sqlite3.OperationalError, OSError):
                    call_counter = 0

                    def failing_store(con, candidate, result, *, plan=None, _exc=exc_cls):
                        nonlocal call_counter
                        call_counter += 1
                        # Commit subbatch 1 (rows 1..10), then fail mid-subbatch 2 at row 15
                        if call_counter == 15:
                            raise _exc("Simulated mid-subbatch storage failure")
                        return real_store_result(con, candidate, result, plan=plan)

                    monkeypatch.setattr(quality, "_store_result", failing_store)
                    with pytest.raises(exc_cls, match="Simulated mid-subbatch storage failure"):
                        await audit_candidates(only_pending=True, limit=20)
                    monkeypatch.setattr(quality, "_store_result", real_store_result)

                    # Subbatch 1 (10 rows) committed cleanly; subbatch 2 (rows 11..15) rolled back completely!
                    pending_left = row(
                        "SELECT COUNT(*) AS cnt FROM candidate_quality WHERE quality_status='pending'"
                    )["cnt"]
                    assert pending_left == (15 if exc_cls is sqlite3.OperationalError else 5)
                    # Reset all 25 pending rows for the next check if needed
                    if exc_cls is OSError:
                        with transaction() as con:
                            con.execute(
                                "UPDATE candidate_quality SET quality_status='pending', audit_version='candidate-quality-v1' "
                                "WHERE candidate_id IN (SELECT id FROM candidates WHERE title LIKE 'Pending Novel %')"
                            )

            # 3. Late _dedupe_audit_candidates_stage thread outliving quiesce() across restore_backup()
            #    raises RestoreEpochError and leaves the replacement DB untouched
            with profile_scope(profile_id):
                with transaction() as con:
                    con.execute("DELETE FROM jobs")
                baseline_backup = backups.create_backup()
                stale_job_id = enqueue_job("candidate_quality")

            dedupe_entered = threading.Event()
            release_dedupe = threading.Event()
            dedupe_finished = threading.Event()
            late_dedupe_exc: list[type[BaseException]] = []
            real_dedupe_stage = quality._dedupe_audit_candidates_stage

            def stalled_late_dedupe():
                try:
                    dedupe_entered.set()
                    release_dedupe.wait(timeout=5.0)
                    try:
                        return real_dedupe_stage()
                    except BaseException as exc:
                        late_dedupe_exc.append(type(exc))
                        raise
                finally:
                    dedupe_finished.set()

            monkeypatch.setattr(quality, "_dedupe_audit_candidates_stage", stalled_late_dedupe)
            stop_2 = asyncio.Event()
            worker_2 = asyncio.create_task(worker_loop(main.handle_job, stop_2))
            assert await asyncio.to_thread(dedupe_entered.wait, 5.0)

            stop_2.set()
            with profile_scope(profile_id):
                await asyncio.to_thread(backups.restore_backup, baseline_backup["id"])
                post_restore_epoch = current_restore_epoch()
                post_restore_pending = row(
                    "SELECT COUNT(*) AS cnt FROM candidate_quality WHERE quality_status='pending'"
                )["cnt"]
                post_restore_hidden = row(
                    "SELECT COUNT(*) AS cnt FROM candidates WHERE status='hidden'"
                )["cnt"]
            assert post_restore_epoch == 1
            assert post_restore_pending == 25

            release_dedupe.set()
            await asyncio.wait_for(worker_2, timeout=3.0)
            assert await asyncio.to_thread(dedupe_finished.wait, 5.0)
            monkeypatch.setattr(quality, "_dedupe_audit_candidates_stage", real_dedupe_stage)

            assert late_dedupe_exc == [RestoreEpochError]
            with profile_scope(profile_id):
                assert current_restore_epoch() == 1
                assert (
                    row(
                        "SELECT COUNT(*) AS cnt FROM candidate_quality WHERE quality_status='pending'"
                    )["cnt"]
                    == 25
                )
                assert (
                    row("SELECT COUNT(*) AS cnt FROM candidates WHERE status='hidden'")["cnt"]
                    == post_restore_hidden
                )
                assert stale_job_id is not None

            # 4. Between-stage @fenced_async RestoreEpochError on POST /api/candidates/audit?dry_run=true -> 409
            checkpoint_gate = asyncio.Event()
            checkpoint_hit = asyncio.Event()
            real_checkpoint = quality._checkpoint_audit_stage
            fired = False

            async def gated_checkpoint(*, for_write: bool = True):
                nonlocal fired
                if current_profile_id() == profile_id and not for_write and not fired:
                    fired = True
                    checkpoint_hit.set()
                    await checkpoint_gate.wait()
                await real_checkpoint(for_write=for_write)

            monkeypatch.setattr(quality, "_checkpoint_audit_stage", gated_checkpoint)
            transport = httpx.ASGITransport(app=main.app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                dry_task = asyncio.create_task(
                    client.post(
                        "/api/candidates/audit?dry_run=true&limit=10",
                        headers=headers,
                    )
                )
                await asyncio.wait_for(checkpoint_hit.wait(), timeout=3.0)
                await asyncio.to_thread(reset_profile_history, profile_id)
                checkpoint_gate.set()
                dry_resp = await asyncio.wait_for(dry_task, timeout=3.0)
                assert dry_resp.status_code == 409
            monkeypatch.setattr(quality, "_checkpoint_audit_stage", real_checkpoint)

            # 5. ProfileDeletedError aborts _dedupe_and_hide cleanly when profile is tombstoned
            del_acct = profiles.create_account("deleted-during-audit", _fresh_cred())
            del_pid = del_acct["profile_id"]
            _seed_audit_catalog(del_pid, n_pending=0, n_accepted=80, n_duplicates=10)
            del_lock = database_lock(profile_database_path(del_pid))
            orig_checkpoint = quality._dedupe_checkpoint

            def tombstone_mid_dedupe(step: int = 0, *, interval: int = 32):
                if step == 32 and current_profile_id() == del_pid:
                    del_lock._deleted = True
                orig_checkpoint(step, interval=interval)

            monkeypatch.setattr(quality, "_dedupe_checkpoint", tombstone_mid_dedupe)
            with profile_scope(del_pid):
                with pytest.raises(ProfileDeletedError):
                    await audit_candidates(only_pending=True)
            monkeypatch.setattr(quality, "_dedupe_checkpoint", orig_checkpoint)

    asyncio.run(run())


def test_single_worker_uvicorn_6000_candidates_keeps_health_non_blocking_during_50_row_audit_and_200_row_dry_run(
    isolated_env,
):
    heavy_acct = profiles.create_account("uvicorn-6000", _fresh_cred())
    heavy_pid = heavy_acct["profile_id"]
    heavy_headers = _session_headers(heavy_acct["id"], heavy_pid)

    peer_acct = profiles.create_account("uvicorn-peer", _fresh_cred())
    peer_pid = peer_acct["profile_id"]
    peer_headers = _session_headers(peer_acct["id"], peer_pid)

    # Seed 6,000 total candidates on heavy_pid (250 pending + 5,500 accepted + 200 duplicates + 50 shortlisted)
    _seed_audit_catalog(
        heavy_pid,
        n_pending=250,
        n_accepted=5500,
        n_duplicates=200,
        n_reads=150,
        n_shortlisted=50,
        google_api_key=f"gb-live-bench-{uuid.uuid4().hex[:10]}",
    )
    mid_acct = profiles.create_account("uvicorn-1000", _fresh_cred())
    mid_pid = mid_acct["profile_id"]
    _seed_audit_catalog(
        mid_pid,
        n_pending=60,
        n_accepted=880,
        n_duplicates=40,
        n_reads=40,
        n_shortlisted=20,
        google_api_key=f"gb-mid-bench-{uuid.uuid4().hex[:10]}",
    )
    _seed_audit_catalog(peer_pid, n_pending=5, n_accepted=20)

    with profile_scope(heavy_pid):
        total_rows = row("SELECT COUNT(*) AS cnt FROM candidates")["cnt"]
        assert total_rows == 6000

    gc.collect()
    port = _free_tcp_port()
    base_url = f"http://127.0.0.1:{port}"

    async def run():
        with respx.mock(assert_all_called=False) as router:
            router.route(host="127.0.0.1", port=port).pass_through()
            _mock_catalog_routes(router)

            config = uvicorn.Config(
                main.app,
                host="127.0.0.1",
                port=port,
                workers=1,
                loop="asyncio",
                log_level="warning",
                lifespan="off",
            )
            server = uvicorn.Server(config)
            server_task = asyncio.create_task(server.serve())
            try:
                async with httpx.AsyncClient(base_url=base_url, timeout=30.0) as client:
                    for _ in range(100):
                        if server.started:
                            break
                        await asyncio.sleep(0.02)
                    assert server.started
                    warmup = await client.get("/api/health")
                    assert warmup.status_code == 200

                    # 0. 1,000-candidate 50-row mutating audit verifies sub-50ms loop scheduling overhead
                    gc.collect()

                    async def mid_50_row_audit():
                        with profile_scope(mid_pid):
                            return await audit_candidates(only_pending=True, limit=50)

                    mid_metrics = await _measure_loop_and_health(client, mid_50_row_audit)
                    assert mid_metrics["result"]["audited"] == 50
                    assert mid_metrics["health_calls"] >= 2
                    assert mid_metrics["max_health_ms"] < 250.0
                    assert mid_metrics["max_stall_ms"] < 50.0

                    # 1. 6,000-candidate count_only preview over live single-worker Uvicorn
                    gc.collect()
                    count_metrics = await _measure_loop_and_health(
                        client,
                        lambda: client.post(
                            "/api/candidates/audit?count_only=true&limit=50",
                            headers=heavy_headers,
                        ),
                    )
                    assert count_metrics["result"].status_code == 200
                    assert count_metrics["result"].json()["due"] == 250
                    assert count_metrics["max_health_ms"] < 250.0
                    assert count_metrics["max_stall_ms"] < 50.0

                    # 2. 6,000-candidate 200-row dry_run preview over live single-worker Uvicorn
                    gc.collect()
                    dry_metrics = await _measure_loop_and_health(
                        client,
                        lambda: client.post(
                            "/api/candidates/audit?dry_run=true&mode=full&limit=200",
                            headers=heavy_headers,
                        ),
                    )
                    assert dry_metrics["result"].status_code == 200
                    dry_payload = dry_metrics["result"].json()
                    assert dry_payload["dry_run"] is True
                    assert dry_payload["audited"] == 200
                    assert dry_metrics["health_calls"] >= 2
                    assert dry_metrics["max_health_ms"] < 250.0
                    assert dry_metrics["max_stall_ms"] < 100.0

                    # 3. 50-row mutating audit (with Fernet decrypt + 5x 10-row writes + 6,000-row _dedupe_and_hide)
                    #    alongside concurrent peer-profile requests and /api/health probes
                    gc.collect()

                    async def mutating_50_row_workload():
                        async def peer_traffic():
                            for _ in range(4):
                                peer_res = await client.post(
                                    "/api/candidates/audit?count_only=true",
                                    headers=peer_headers,
                                )
                                assert peer_res.status_code == 200
                                await asyncio.sleep(0.02)

                        peer_task = asyncio.create_task(peer_traffic())
                        with profile_scope(heavy_pid):
                            audit_res = await audit_candidates(only_pending=True, limit=50)
                        await peer_task
                        return audit_res

                    audit_metrics = await _measure_loop_and_health(
                        client, mutating_50_row_workload
                    )
                    audit_payload = audit_metrics["result"]
                    assert audit_payload["audited"] == 50
                    assert audit_payload["accepted"] == 50
                    assert audit_payload["deduped"] >= 200
                    assert audit_payload["remaining"] == 200
                    assert audit_metrics["health_calls"] >= 2
                    assert audit_metrics["max_health_ms"] < 350.0
                    assert audit_metrics["max_stall_ms"] < 250.0
            finally:
                server.should_exit = True
                await asyncio.wait_for(server_task, timeout=5.0)

    asyncio.run(run())
