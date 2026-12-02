from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import io
from pathlib import Path
import socket
import sys
import threading
from threading import Event
import time

from fastapi.testclient import TestClient
import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from auth_helpers import authenticated_headers  # noqa: E402
from afterword_engine import backups, ingestion, learning, main, profiles  # noqa: E402
from afterword_engine.config import settings  # noqa: E402
from afterword_engine.database import (  # noqa: E402
    current_restore_epoch,
    database_lock,
    initialize,
    private_setting,
    record_restore_epoch,
    row,
    rows,
    transaction,
)
from afterword_engine.main import app, handle_job  # noqa: E402
from afterword_engine.secrets import seal  # noqa: E402
from afterword_engine.tenancy import profile_scope  # noqa: E402


@pytest.fixture()
def identity_store(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)
    profiles.initialize_auth()
    if profiles.account_count() == 0:
        admin = profiles.create_first_admin("owner", "owner-fixture-password-long")
    else:
        with profiles.auth_connect() as con:
            admin_row = con.execute(
                "SELECT id FROM accounts WHERE profile_id='legacy' AND role='admin' "
                "AND status='active' ORDER BY created_at,id LIMIT 1"
            ).fetchone()
        assert admin_row is not None
        admin = profiles.account_by_id(admin_row["id"])
    initialize(seed_demo=False)
    return admin


@pytest.fixture()
def database(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.setattr(settings, "backup_interval_hours", 24)
    monkeypatch.setattr(settings, "backup_retention_count", 7)
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)
    initialize()
    return tmp_path


def _build_goodreads_csv(row_count: int, prefix: str = "GR Book") -> bytes:
    buf = io.StringIO()
    buf.write(
        "Book Id,Title,Author,Additional Authors,ISBN,ISBN13,My Rating,Date Read,Date Added,Exclusive Shelf\n"
    )
    for idx in range(row_count):
        shelf = "read" if idx % 10 != 9 else ("to-read" if idx % 2 == 0 else "currently-reading")
        rating = (idx % 5) + 1 if shelf == "read" else 0
        date_read = f"2025/{(idx % 12) + 1:02d}/{(idx % 28) + 1:02d}" if shelf == "read" else ""
        isbn13 = f'="978{idx:010d}"'
        buf.write(
            f'{idx + 1},"{prefix} {idx}","Author {idx % 1500}",'
            f'"Coauthor {idx % 500}",,{isbn13},{rating},{date_read},2025/01/01,{shelf}\n'
        )
    return buf.getvalue().encode("utf-8")


def _build_storygraph_csv(row_count: int, prefix: str = "SG Book") -> bytes:
    buf = io.StringIO()
    buf.write(
        "Title,Authors,Contributors,ISBN/UID,Read Status,Date Added,Last Date Read,Dates Read,Star Rating\n"
    )
    for idx in range(row_count):
        shelf = "read" if idx % 10 != 9 else "to-read"
        rating = f"{((idx % 5) + 1):.1f}" if shelf == "read" else ""
        date_read = f"2025/{(idx % 12) + 1:02d}/{(idx % 28) + 1:02d}" if shelf == "read" else ""
        isbn13 = f"979{idx:010d}"
        buf.write(
            f'"{prefix} {idx}","Author {idx % 1500}","",{isbn13},{shelf},2025/01/01,{date_read},{date_read},{rating}\n'
        )
    return buf.getvalue().encode("utf-8")


def _build_rss_feed(prefix: str, item_count: int) -> bytes:
    items = [
        f"""<item>
          <title>{prefix} Item {idx}</title>
          <author_name>RSS Author {idx % 400}</author_name>
          <user_rating>{(idx % 5) + 1}</user_rating>
          <user_read_at>Wed, 15 Jan 2025 12:00:00 +0000</user_read_at>
          <user_date_added>Tue, 14 Jan 2025 12:00:00 +0000</user_date_added>
          <isbn13>9781{idx:09d}</isbn13>
          <book_description><![CDATA[<p>Review notes for {prefix} {idx}.</p>]]></book_description>
        </item>"""
        for idx in range(item_count)
    ]
    return (
        f'<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel>'
        f'{"".join(items)}</channel></rss>'
    ).encode("utf-8")


class _ChunkedStream(httpx.AsyncByteStream):
    def __init__(self, body: bytes, chunk_size: int = 65536):
        self._body = body
        self._chunk_size = chunk_size

    async def __aiter__(self):
        for offset in range(0, len(self._body), self._chunk_size):
            yield self._body[offset : offset + self._chunk_size]
            await asyncio.sleep(0)


def _encode_multipart(filename: str, payload: bytes) -> tuple[bytes, dict[str, str]]:
    req = httpx.Request(
        "POST",
        "http://testserver/api/import/csv",
        files={"file": (filename, payload, "text/csv")},
    )
    body = req.read()
    return body, {"content-type": req.headers["content-type"]}


@asynccontextmanager
async def _measure_stalls(interval_s: float = 0.010):
    stalls_ms: list[float] = []
    stop = asyncio.Event()

    async def monitor():
        loop = asyncio.get_running_loop()
        expected = loop.time() + interval_s
        while not stop.is_set():
            await asyncio.sleep(interval_s)
            now = loop.time()
            stalls_ms.append(max(0.0, (now - expected) * 1000.0))
            expected = now + interval_s

    task = asyncio.create_task(monitor())
    await asyncio.sleep(interval_s * 2)
    stalls_ms.clear()
    try:
        yield stalls_ms
    finally:
        stop.set()
        await task


def test_20k_csv_and_1050_rss_imports_keep_event_loop_stalls_under_50ms(
    identity_store, monkeypatch
):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *a, **kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))],
    )

    alice = profiles.create_account("stall-alice", "stall-alice-password-12345")
    bob = profiles.create_account("stall-bob", "stall-bob-password-12345")
    carol = profiles.create_account("stall-carol", "stall-carol-password-12345")
    dave = profiles.create_account("stall-dave", "stall-dave-password-12345")
    erin = profiles.create_account("stall-erin", "stall-erin-password-12345")

    session_alice, _ = profiles.create_session(alice["id"])
    session_bob, _ = profiles.create_session(bob["id"])
    session_carol, _ = profiles.create_session(carol["id"])
    session_dave, _ = profiles.create_session(dave["id"])
    session_erin, _ = profiles.create_session(erin["id"])
    token_erin = profiles.create_profile_api_token(erin["profile_id"], "Sync CLI")["token"]
    assert profiles.authenticate_api_token(token_erin) is not None

    for account in (alice, bob, carol, dave, erin):
        with profile_scope(account["profile_id"]):
            initialize(seed_demo=True)

    sg_body, sg_headers = _encode_multipart("storygraph.csv", _build_storygraph_csv(20_000, "Alice SG"))
    gr_body, gr_headers = _encode_multipart("goodreads.csv", _build_goodreads_csv(20_000, "Bob GR"))
    dave_body, dave_headers = _encode_multipart("dave.csv", _build_goodreads_csv(20_000, "Dave Only"))
    erin_body, erin_headers = _encode_multipart("erin.csv", _build_storygraph_csv(20_000, "Erin Only"))

    read_xml = _build_rss_feed("Read", 350)
    to_read_xml = _build_rss_feed("ToRead", 350)
    reading_xml = _build_rss_feed("Reading", 350)
    rss_url = "https://www.goodreads.com/review/list_rss/99999?key=secret&shelf=read"

    in_flight_feeds = 0
    max_in_flight_feeds = 0

    async def rss_handler(request: httpx.Request) -> httpx.Response:
        nonlocal in_flight_feeds, max_in_flight_feeds
        in_flight_feeds += 1
        max_in_flight_feeds = max(max_in_flight_feeds, in_flight_feeds)
        try:
            await asyncio.sleep(0.01)
            shelf = request.url.params.get("shelf")
            if shelf == "read":
                return httpx.Response(200, content=read_xml, headers={"content-type": "application/rss+xml"})
            if shelf == "to-read":
                return httpx.Response(200, content=to_read_xml, headers={"content-type": "application/rss+xml"})
            if shelf == "currently-reading":
                return httpx.Response(200, content=reading_xml, headers={"content-type": "application/rss+xml"})
            return httpx.Response(404)
        finally:
            in_flight_feeds -= 1

    monkeypatch.setattr(
        ingestion,
        "_source_client",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(rss_handler),
            timeout=settings.source_timeout_seconds,
            follow_redirects=False,
            trust_env=False,
        ),
    )

    private_settings_threads: list[int] = []
    orig_private_settings = main.private_settings

    def tracked_private_settings(*args, **kwargs):
        private_settings_threads.append(threading.get_ident())
        return orig_private_settings(*args, **kwargs)

    monkeypatch.setattr(main, "private_settings", tracked_private_settings)

    async def exercise():
        loop_thread_id = threading.get_ident()
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            await client.get("/api/health")
            await client.get("/api/sources", headers={"x-bookward-session": session_carol})

            # 1. POST /api/import/csv (20,000 rows)
            async with _measure_stalls() as stalls:
                res_csv = await client.post(
                    "/api/import/csv",
                    content=_ChunkedStream(sg_body),
                    headers={**sg_headers, "x-bookward-session": session_alice},
                )
            assert res_csv.status_code == 200
            assert res_csv.json()["imported"] == 18_000
            assert res_csv.json()["source"] == "storygraph_csv"
            assert res_csv.json()["job_id"]
            assert max(stalls, default=0.0) < 50.0

            # 2. POST /api/import/goodreads/csv (20,000 rows)
            async with _measure_stalls() as stalls:
                res_gr_csv = await client.post(
                    "/api/import/goodreads/csv",
                    content=_ChunkedStream(gr_body),
                    headers={**gr_headers, "x-bookward-session": session_bob},
                )
            assert res_gr_csv.status_code == 200
            assert res_gr_csv.json()["imported"] == 18_000
            assert res_gr_csv.json()["source"] == "goodreads_csv"
            assert max(stalls, default=0.0) < 50.0

            # 3. Two concurrent 20,000-row imports + /api/health (<50ms) & cross-profile /api/sources (<100ms)
            health_latencies_ms: list[float] = []
            sources_latencies_ms: list[float] = []
            stop_probes = asyncio.Event()

            async def probe_peer_endpoints():
                while not stop_probes.is_set():
                    t0 = time.perf_counter()
                    h_res = await client.get("/api/health")
                    health_latencies_ms.append((time.perf_counter() - t0) * 1000.0)
                    assert h_res.status_code == 200

                    t1 = time.perf_counter()
                    s_res = await client.get(
                        "/api/sources", headers={"x-bookward-session": session_carol}
                    )
                    sources_latencies_ms.append((time.perf_counter() - t1) * 1000.0)
                    assert s_res.status_code == 200
                    await asyncio.sleep(0.025)

            async with _measure_stalls() as stalls:
                prober = asyncio.create_task(probe_peer_endpoints())
                dave_res, erin_res = await asyncio.gather(
                    client.post(
                        "/api/import/csv",
                        content=_ChunkedStream(dave_body),
                        headers={**dave_headers, "x-bookward-session": session_dave},
                    ),
                    client.post(
                        "/api/import/goodreads/csv",
                        content=_ChunkedStream(erin_body),
                        headers={**erin_headers, "x-bookward-session": session_erin},
                    ),
                )
                stop_probes.set()
                await prober

            assert dave_res.status_code == 200 and erin_res.status_code == 200
            assert max(stalls, default=0.0) < 50.0
            assert max(health_latencies_ms, default=0.0) < 50.0
            assert max(sources_latencies_ms, default=0.0) < 100.0

            # 4. POST /api/import/goodreads/rss (1,050 items)
            async with _measure_stalls() as stalls:
                rss_res = await client.post(
                    "/api/import/goodreads/rss",
                    json={"url": rss_url},
                    headers={"x-bookward-session": session_carol},
                )
            assert rss_res.status_code == 200
            rss_payload = rss_res.json()
            assert rss_payload["imported"] == 350
            assert rss_payload["shelves"] == {"to-read": 350, "currently-reading": 350}
            assert rss_payload["job_id"]
            assert max(stalls, default=0.0) < 50.0
            assert max_in_flight_feeds == 3

            # 5. POST /api/v1/import/goodreads/rss (1,050 items)
            async with _measure_stalls() as stalls:
                v1_res = await client.post(
                    "/api/v1/import/goodreads/rss",
                    json={"url": rss_url},
                    headers={"Authorization": f"Bearer {token_erin}"},
                )
            assert v1_res.status_code == 200
            assert v1_res.json()["imported"] == 350
            assert max(stalls, default=0.0) < 50.0

            # 6. Scheduled handle_job("goodreads_rss") (1,050 items) loads private_settings off-loop
            with profile_scope(carol["profile_id"]), transaction() as con:
                con.execute(
                    "INSERT INTO settings(key,value,secret) VALUES('goodreads_rss_url',?,1) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value,secret=1",
                    (seal(rss_url),),
                )
            private_settings_threads.clear()
            async with _measure_stalls() as stalls:
                with profile_scope(carol["profile_id"]):
                    job_result = await handle_job("goodreads_rss")
            assert job_result["imported"] == 350
            assert job_result["shelves"] == {"to-read": 350, "currently-reading": 350}
            assert job_result["job_id"]
            assert max(stalls, default=0.0) < 50.0
            assert private_settings_threads
            assert all(tid != loop_thread_id for tid in private_settings_threads)

    asyncio.run(exercise())

    # Verify strict tenant isolation across concurrent imports
    with profile_scope(dave["profile_id"]):
        assert row("SELECT COUNT(*) AS c FROM reads WHERE title LIKE 'Erin Only %'")["c"] == 0
        assert row("SELECT COUNT(*) AS c FROM reads WHERE title LIKE 'Dave Only %'")["c"] == 18_000
    with profile_scope(erin["profile_id"]):
        assert row("SELECT COUNT(*) AS c FROM reads WHERE title LIKE 'Dave Only %'")["c"] == 0
        assert row("SELECT COUNT(*) AS c FROM reads WHERE title LIKE 'Erin Only %'")["c"] == 18_000


def test_import_worker_semaphore_bounds_threads_and_serializes_per_profile(
    identity_store, monkeypatch
):
    readers = [
        profiles.create_account(f"bound-reader-{idx}", f"bound-reader-{idx}-password-long")
        for idx in range(3)
    ]
    sessions = []
    for reader in readers:
        with profile_scope(reader["profile_id"]):
            initialize(seed_demo=False)
        token, _ = profiles.create_session(reader["id"])
        sessions.append(token)

    csv_payload = (
        b"Title,Author,My Rating,Date Read,Exclusive Shelf\n"
        b"Book One,Author One,5,2025/05/01,read\n"
    )
    orig_import_csv = main.import_csv
    lock = threading.Lock()
    active_global = 0
    peak_global = 0
    active_by_profile: dict[str, int] = {}
    same_profile_overlaps = 0
    worker_threads: list[int] = []
    first_entered = Event()
    release_first = Event()

    def gated_import_csv(payload: bytes):
        nonlocal active_global, peak_global, same_profile_overlaps
        pid = ingestion.profile_database_path().name
        worker_threads.append(threading.get_ident())
        with lock:
            active_global += 1
            peak_global = max(peak_global, active_global)
            prev_for_profile = active_by_profile.get(pid, 0)
            if prev_for_profile > 0:
                same_profile_overlaps += 1
            active_by_profile[pid] = prev_for_profile + 1
            first_entered.set()
        try:
            assert release_first.wait(timeout=5)
            return orig_import_csv(payload)
        finally:
            with lock:
                active_global -= 1
                active_by_profile[pid] -= 1

    monkeypatch.setattr(main, "import_csv", gated_import_csv)

    async def run():
        loop_tid = threading.get_ident()
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # Launch two concurrent imports on profile 0 plus imports on profiles 1 & 2
            tasks = [
                asyncio.create_task(
                    client.post(
                        "/api/import/csv",
                        files={"file": ("a1.csv", csv_payload, "text/csv")},
                        headers={"x-bookward-session": sessions[0]},
                    )
                ),
                asyncio.create_task(
                    client.post(
                        "/api/import/goodreads/csv",
                        files={"file": ("a2.csv", csv_payload, "text/csv")},
                        headers={"x-bookward-session": sessions[0]},
                    )
                ),
                asyncio.create_task(
                    client.post(
                        "/api/import/csv",
                        files={"file": ("b1.csv", csv_payload, "text/csv")},
                        headers={"x-bookward-session": sessions[1]},
                    )
                ),
                asyncio.create_task(
                    client.post(
                        "/api/import/csv",
                        files={"file": ("c1.csv", csv_payload, "text/csv")},
                        headers={"x-bookward-session": sessions[2]},
                    )
                ),
            ]
            try:
                assert await asyncio.to_thread(first_entered.wait, 5)
                await asyncio.sleep(0.05)
                # While import worker slots are occupied, /api/health and /api/sources stay responsive
                h = await client.get("/api/health")
                assert h.status_code == 200
                s = await client.get("/api/sources", headers={"x-bookward-session": sessions[2]})
                assert s.status_code == 200
            finally:
                release_first.set()
            responses = await asyncio.gather(*tasks)
            assert [r.status_code for r in responses] == [200, 200, 200, 200]
            assert all(tid != loop_tid for tid in worker_threads)

    asyncio.run(run())
    assert peak_global <= ingestion.IMPORT_WORKER_CONCURRENCY
    assert same_profile_overlaps == 0


def test_csv_upload_preserves_400_and_413_error_responses(database):
    oversized = b"Title,Author,My Rating,Date Read,Exclusive Shelf\n" + (b"x" * 10_000_010)
    too_many_rows = _build_goodreads_csv(20_001)
    bad_rating = (
        b"Title,Author,My Rating,Date Read,Exclusive Shelf\n"
        b"Bad Rating Book,Some Author,9,2025/05/01,read\n"
    )

    with TestClient(app, headers=authenticated_headers()) as client:
        res_413 = client.post(
            "/api/import/csv",
            files={"file": ("oversized.csv", oversized, "text/csv")},
        )
        assert res_413.status_code == 413
        assert "10 MB" in res_413.json()["detail"]

        res_limit = client.post(
            "/api/import/goodreads/csv",
            files={"file": ("too_many.csv", too_many_rows, "text/csv")},
        )
        assert res_limit.status_code == 400
        assert "20,000" in res_limit.json()["detail"]

        res_bad = client.post(
            "/api/import/csv",
            files={"file": ("bad_rating.csv", bad_rating, "text/csv")},
        )
        assert res_bad.status_code == 400
        assert "between 0 and 5" in res_bad.json()["detail"]


def test_mid_import_backup_restore_fences_csv_and_rss_with_409_and_rolls_back_writes(
    database, monkeypatch
):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *a, **kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))],
    )
    headers = authenticated_headers()
    with transaction() as con:
        con.execute("DELETE FROM reads")
        con.execute("DELETE FROM goodreads_shelf_items")
        con.execute(
            "INSERT INTO reads(title, author, rating, source) "
            "VALUES('Snapshot Baseline Book', 'Baseline Author', 5, 'goodreads_csv')"
        )
    snapshot = backups.create_backup()

    # 1. Mid-RSS-import backup restore returns HTTP 409 without mutating restored DB
    rss_entered = asyncio.Event()
    release_rss = asyncio.Event()
    rss_xml = _build_rss_feed("FencedRSS", 5)
    rss_url = "https://www.goodreads.com/review/list_rss/777?key=secret&shelf=read"

    async def pausing_rss_handler(request: httpx.Request) -> httpx.Response:
        rss_entered.set()
        await release_rss.wait()
        return httpx.Response(200, content=rss_xml, headers={"content-type": "application/rss+xml"})

    monkeypatch.setattr(
        ingestion,
        "_source_client",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(pausing_rss_handler),
            timeout=settings.source_timeout_seconds,
            follow_redirects=False,
            trust_env=False,
        ),
    )

    async def exercise_mid_rss_restore():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver", headers=headers
        ) as client:
            rss_task = asyncio.create_task(
                client.post("/api/import/goodreads/rss", json={"url": rss_url})
            )
            await asyncio.wait_for(rss_entered.wait(), timeout=2)

            restore_res = await client.post(f"/api/backups/{snapshot['id']}/restore", json={})
            assert restore_res.status_code == 200

            release_rss.set()
            conflict_res = await asyncio.wait_for(rss_task, timeout=5)
            assert conflict_res.status_code == 409
            assert "restored" in conflict_res.json()["detail"].lower()

    asyncio.run(exercise_mid_rss_restore())
    assert current_restore_epoch() == 1
    assert [r["title"] for r in rows("SELECT title FROM reads")] == ["Snapshot Baseline Book"]
    assert rows("SELECT * FROM goodreads_shelf_items") == []
    assert private_setting("goodreads_rss_last_status", "") == ""
    assert database_lock()._connections == 0

    # 2. Mid-CSV-upload backup restore returns HTTP 409 without mutating restored DB
    csv_chunk_sent = asyncio.Event()
    release_csv_stream = asyncio.Event()
    csv_body, csv_headers = _encode_multipart(
        "fenced.csv",
        (
            b"Title,Author,My Rating,Date Read,Exclusive Shelf\n"
            b"Stale Pre-Restore CSV Book,Stale Author,4,2025/06/01,read\n"
        ),
    )

    class _PausingMultipartStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            midpoint = len(csv_body) // 2
            yield csv_body[:midpoint]
            csv_chunk_sent.set()
            await release_csv_stream.wait()
            yield csv_body[midpoint:]

    async def exercise_mid_csv_restore():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver", headers=headers
        ) as client:
            csv_task = asyncio.create_task(
                client.post(
                    "/api/import/csv",
                    content=_PausingMultipartStream(),
                    headers=csv_headers,
                )
            )
            await asyncio.wait_for(csv_chunk_sent.wait(), timeout=2)

            restore_res = await client.post(f"/api/backups/{snapshot['id']}/restore", json={})
            assert restore_res.status_code == 200

            release_csv_stream.set()
            conflict_res = await asyncio.wait_for(csv_task, timeout=5)
            assert conflict_res.status_code == 409
            assert "restored" in conflict_res.json()["detail"].lower()

    asyncio.run(exercise_mid_csv_restore())
    assert current_restore_epoch() == 2
    assert [r["title"] for r in rows("SELECT title FROM reads")] == ["Snapshot Baseline Book"]
    assert database_lock()._connections == 0

    # 3. Mid-transaction restore-epoch bump after SQLite INSERTs rolls back uncommitted writes and returns HTTP 409
    orig_attr = learning.attribute_read_outcomes

    def bump_epoch_mid_transaction(con):
        # Verify uncommitted CSV writes are present inside the open transaction before rollback
        in_tx_count = con.execute(
            "SELECT COUNT(*) FROM reads WHERE title='Rolled Back CSV Book'"
        ).fetchone()[0]
        assert in_tx_count == 1
        record_restore_epoch(current_restore_epoch() + 1)
        return orig_attr(con)

    monkeypatch.setattr(learning, "attribute_read_outcomes", bump_epoch_mid_transaction)
    rollback_csv = (
        b"Title,Author,My Rating,Date Read,Exclusive Shelf\n"
        b"Rolled Back CSV Book,Rollback Author,5,2025/07/01,read\n"
        b"Rolled Back Shelf Book,Rollback Author,0,,to-read\n"
    )
    with TestClient(app, headers=headers) as client:
        res_conflict = client.post(
            "/api/import/goodreads/csv",
            files={"file": ("rollback.csv", rollback_csv, "text/csv")},
        )
        assert res_conflict.status_code == 409
        assert "restored" in res_conflict.json()["detail"].lower()

    assert row("SELECT 1 FROM reads WHERE title='Rolled Back CSV Book'") is None
    assert row("SELECT 1 FROM goodreads_shelf_items WHERE title='Rolled Back Shelf Book'") is None
    assert [r["title"] for r in rows("SELECT title FROM reads")] == ["Snapshot Baseline Book"]
    assert database_lock()._connections == 0


def test_resolve_session_coalesces_sliding_touches_and_preserves_immediate_revocation(
    identity_store, monkeypatch
):
    from datetime import datetime, timedelta, timezone

    current_time = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(profiles, "utc_now", lambda: current_time)

    reader = profiles.create_account("touch-reader", "touch-reader-password-12345")
    token, _ = profiles.create_session(reader["id"])

    def session_row(raw_token: str):
        import hashlib

        digest = hashlib.sha256(raw_token.encode()).hexdigest()
        with profiles.auth_connect() as con:
            return dict(
                con.execute(
                    "SELECT last_seen_at, idle_expires_at, revoked_at FROM auth_sessions WHERE token_hash=?",
                    (digest,),
                ).fetchone()
            )

    initial = session_row(token)
    assert initial["revoked_at"] is None

    # Within SESSION_RENEWAL_INTERVAL (e.g. +15s), resolve_session avoids write transactions
    current_time = current_time + timedelta(seconds=15)
    resolved = profiles.resolve_session(token)
    assert resolved is not None and resolved["id"] == reader["id"]
    assert session_row(token) == initial

    # At >= SESSION_RENEWAL_INTERVAL (+65s from creation), sliding idle window advances
    current_time = current_time + timedelta(seconds=50)
    resolved_after_window = profiles.resolve_session(token)
    assert resolved_after_window is not None
    refreshed = session_row(token)
    assert refreshed["last_seen_at"] == profiles.iso(current_time)
    assert refreshed["idle_expires_at"] > initial["idle_expires_at"]

    # Immediate revocation is enforced even 1 second after a touch
    current_time = current_time + timedelta(seconds=1)
    profiles.revoke_session(token)
    assert profiles.resolve_session(token) is None

    # Idle expiry rejects the session immediately without acquiring a write lock
    expiring_token, _ = profiles.create_session(reader["id"])
    current_time = current_time + timedelta(hours=profiles.SESSION_IDLE_HOURS, seconds=1)
    with profiles.auth_connect() as writer:
        writer.execute("BEGIN IMMEDIATE")
        assert profiles.resolve_session(expiring_token) is None


def test_csv_multipart_validation_openapi_and_blank_rows_parity(database):
    csv_with_blank_rows = (
        b"Title,Author,My Rating,Date Read,Exclusive Shelf\n"
        b"\n"
        b'"First Book","Author A",4,2025/05/01,read\n'
        b"\n"
        b'"Broken Book","Author B",9,2025/05/02,read\n'
    )
    with TestClient(app, headers=authenticated_headers()) as client:
        schema = client.get("/openapi.json").json()
        for route in ("/api/import/csv", "/api/import/goodreads/csv"):
            req_body = schema["paths"][route]["post"]["requestBody"]
            assert req_body["required"] is True
            props = req_body["content"]["multipart/form-data"]["schema"]["properties"]
            assert props["file"] == {"type": "string", "format": "binary"}

        missing_json = client.post("/api/import/csv", json={"not": "multipart"})
        assert missing_json.status_code == 422

        missing_field = client.post(
            "/api/import/goodreads/csv",
            files={"other": ("wrong.csv", b"Title,Author\nA,B\n", "text/csv")},
        )
        assert missing_field.status_code == 422

        bad_len = client.post(
            "/api/import/csv",
            content=b"--b\r\n\r\n",
            headers={"content-type": "multipart/form-data; boundary=b", "content-length": "not-an-int"},
        )
        assert bad_len.status_code == 400

        bad_row = client.post(
            "/api/import/csv",
            files={"file": ("blanks.csv", csv_with_blank_rows, "text/csv")},
        )
        assert bad_row.status_code == 400
        assert "row 3" in bad_row.json()["detail"].lower()
        assert "Broken Book" in bad_row.json()["detail"]
        assert row("SELECT 1 FROM reads WHERE title='First Book'") is None


def test_bounded_import_queue_rejects_excess_waiters_with_503_and_recovers(
    identity_store, monkeypatch
):
    monkeypatch.setattr(ingestion, "IMPORT_WORKER_CONCURRENCY", 1)
    monkeypatch.setattr(ingestion, "IMPORT_WORKER_MAX_QUEUE", 1)
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *a, **kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))],
    )

    accounts = [
        profiles.create_account(f"queue-user-{idx}", f"queue-user-{idx}-password-long")
        for idx in range(4)
    ]
    sessions = []
    for acct in accounts:
        with profile_scope(acct["profile_id"]):
            initialize(seed_demo=False)
        tok, _ = profiles.create_session(acct["id"])
        sessions.append(tok)

    rss_xml = _build_rss_feed("QueuedRSS", 5)
    rss_url = "https://www.goodreads.com/review/list_rss/55555?shelf=read"
    monkeypatch.setattr(
        ingestion,
        "_source_client",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _req: httpx.Response(
                    200, content=rss_xml, headers={"content-type": "application/rss+xml"}
                )
            ),
            timeout=settings.source_timeout_seconds,
            follow_redirects=False,
            trust_env=False,
        ),
    )

    csv_payload = (
        b"Title,Author,My Rating,Date Read,Exclusive Shelf\n"
        b"Queue Book,Queue Author,5,2025/05/01,read\n"
    )
    orig_import_csv = main.import_csv
    first_entered = Event()
    release_first = Event()

    def blocking_first_csv(payload: bytes):
        if not first_entered.is_set():
            first_entered.set()
            assert release_first.wait(timeout=5)
        return orig_import_csv(payload)

    monkeypatch.setattr(main, "import_csv", blocking_first_csv)

    async def exercise_queue_bounds():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # Slot 0: active worker on profile 0
            active_task = asyncio.create_task(
                client.post(
                    "/api/import/csv",
                    files={"file": ("p0.csv", csv_payload, "text/csv")},
                    headers={"x-bookward-session": sessions[0]},
                )
            )
            assert await asyncio.to_thread(first_entered.wait, 5)

            # Queue slot 1 (capacity=1): profile 1 enters bounded waiter queue
            queued_task = asyncio.create_task(
                client.post(
                    "/api/import/csv",
                    files={"file": ("p1.csv", csv_payload, "text/csv")},
                    headers={"x-bookward-session": sessions[1]},
                )
            )
            await asyncio.sleep(0.05)

            # Excess cross-profile CSV and RSS imports fail fast with HTTP 503
            overflow_csv = await client.post(
                "/api/import/goodreads/csv",
                files={"file": ("p2.csv", csv_payload, "text/csv")},
                headers={"x-bookward-session": sessions[2]},
            )
            assert overflow_csv.status_code == 503
            assert overflow_csv.headers.get("retry-after") == "1"

            overflow_rss = await client.post(
                "/api/import/goodreads/rss",
                json={"url": rss_url},
                headers={"x-bookward-session": sessions[3]},
            )
            assert overflow_rss.status_code == 503
            assert overflow_rss.headers.get("retry-after") == "1"

            release_first.set()
            res_active, res_queued = await asyncio.gather(active_task, queued_task)
            assert res_active.status_code == 200
            assert res_queued.status_code == 200

            # Subsequent CSV and RSS imports succeed once queue drains
            retry_csv = await client.post(
                "/api/import/csv",
                files={"file": ("p2_ok.csv", csv_payload, "text/csv")},
                headers={"x-bookward-session": sessions[2]},
            )
            assert retry_csv.status_code == 200

            retry_rss = await client.post(
                "/api/import/goodreads/rss",
                json={"url": rss_url},
                headers={"x-bookward-session": sessions[3]},
            )
            assert retry_rss.status_code == 200

    asyncio.run(exercise_queue_bounds())

    # Verify HTTP 503 queue rejection never left a stale failed status before recovery
    with profile_scope(accounts[3]["profile_id"]):
        assert private_setting("goodreads_rss_last_status", "") == "succeeded"


def test_cancelling_inflight_and_queued_csv_and_rss_imports_rolls_back_and_releases_locks(
    identity_store, monkeypatch
):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *a, **kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))],
    )

    alice = profiles.create_account("cancel-alice", "cancel-alice-password-12345")
    bob = profiles.create_account("cancel-bob", "cancel-bob-password-12345")
    session_alice, _ = profiles.create_session(alice["id"])
    session_bob, _ = profiles.create_session(bob["id"])
    for acct in (alice, bob):
        with profile_scope(acct["profile_id"]):
            initialize(seed_demo=False)

    orig_attr = learning.attribute_read_outcomes
    tx_entered = Event()

    def pause_inside_csv_tx(con):
        if con.execute(
            "SELECT COUNT(*) FROM reads WHERE title LIKE 'Cancelled CSV %'"
        ).fetchone()[0] > 0:
            tx_entered.set()
            # Yield cooperatively until task cancellation aborts the worker
            for _ in range(500):
                ingestion._import_worker_batch_yield()
                time.sleep(0.005)
        return orig_attr(con)

    monkeypatch.setattr(learning, "attribute_read_outcomes", pause_inside_csv_tx)

    cancelled_csv = _build_goodreads_csv(50, "Cancelled CSV")
    follow_csv = (
        b"Title,Author,My Rating,Date Read,Exclusive Shelf\n"
        b"Clean Followup Book,Followup Author,5,2025/08/01,read\n"
    )
    rss_entered = asyncio.Event()
    rss_xml = _build_rss_feed("CancelRSS", 25)
    rss_url = "https://www.goodreads.com/review/list_rss/88888?shelf=read"

    async def slow_rss_handler(request: httpx.Request) -> httpx.Response:
        if not rss_entered.is_set():
            rss_entered.set()
            await asyncio.sleep(5.0)
        return httpx.Response(200, content=rss_xml, headers={"content-type": "application/rss+xml"})

    monkeypatch.setattr(
        ingestion,
        "_source_client",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(slow_rss_handler),
            timeout=settings.source_timeout_seconds,
            follow_redirects=False,
            trust_env=False,
        ),
    )

    async def exercise_cancellation():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 1. Start in-flight CSV import on Alice + same-profile waiter + cross-profile waiter on Bob
            inflight_csv = asyncio.create_task(
                client.post(
                    "/api/import/csv",
                    files={"file": ("cancel.csv", cancelled_csv, "text/csv")},
                    headers={"x-bookward-session": session_alice},
                )
            )
            assert await asyncio.to_thread(tx_entered.wait, 5)

            same_profile_waiter = asyncio.create_task(
                client.post(
                    "/api/import/goodreads/csv",
                    files={"file": ("same_waiter.csv", follow_csv, "text/csv")},
                    headers={"x-bookward-session": session_alice},
                )
            )
            bob_waiter = asyncio.create_task(
                client.post(
                    "/api/import/csv",
                    files={"file": ("bob_waiter.csv", follow_csv, "text/csv")},
                    headers={"x-bookward-session": session_bob},
                )
            )
            await asyncio.sleep(0.03)

            # Cancel same-profile waiter and in-flight worker; Bob's queued import must still complete!
            same_profile_waiter.cancel()
            inflight_csv.cancel()
            with pytest.raises(asyncio.CancelledError):
                await same_profile_waiter
            with pytest.raises(asyncio.CancelledError):
                await inflight_csv

            bob_res = await asyncio.wait_for(bob_waiter, timeout=5)
            assert bob_res.status_code == 200
            assert bob_res.json()["imported"] == 1

            # 2. Cancel an in-flight Goodreads RSS sync and verify clean drain & zero failed-status pollution
            rss_task = asyncio.create_task(
                client.post(
                    "/api/import/goodreads/rss",
                    json={"url": rss_url},
                    headers={"x-bookward-session": session_alice},
                )
            )
            await asyncio.wait_for(rss_entered.wait(), timeout=2)
            rss_task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await rss_task

            # 3. Verify Alice's per-profile lock and worker slot are completely clean afterwards
            alice_follow = await client.post(
                "/api/import/csv",
                files={"file": ("alice_ok.csv", follow_csv, "text/csv")},
                headers={"x-bookward-session": session_alice},
            )
            assert alice_follow.status_code == 200
            assert alice_follow.json()["imported"] == 1

    asyncio.run(exercise_cancellation())

    with profile_scope(alice["profile_id"]):
        assert row("SELECT COUNT(*) AS c FROM reads WHERE title LIKE 'Cancelled CSV %'")["c"] == 0
        assert row("SELECT COUNT(*) AS c FROM goodreads_shelf_items WHERE title LIKE 'Cancelled CSV %'")["c"] == 0
        assert [r["title"] for r in rows("SELECT title FROM reads")] == ["Clean Followup Book"]
        assert private_setting("goodreads_rss_last_status", "") == ""
        assert database_lock()._connections == 0
    with profile_scope(bob["profile_id"]):
        assert [r["title"] for r in rows("SELECT title FROM reads")] == ["Clean Followup Book"]
        assert database_lock()._connections == 0


def test_csv_and_rss_imports_during_active_profile_restore_and_worker_loop_quiescence(
    identity_store, monkeypatch
):
    from afterword_engine.jobs import enqueue_job, worker_loop

    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *a, **kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))],
    )

    alice = profiles.create_account("restore-alice", "restore-alice-password-12345")
    bob = profiles.create_account("restore-bob", "restore-bob-password-12345")
    session_alice, _ = profiles.create_session(alice["id"])
    session_bob, _ = profiles.create_session(bob["id"])
    token_alice = profiles.create_profile_api_token(alice["profile_id"], "Alice CLI")["token"]
    assert profiles.authenticate_api_token(token_alice) is not None

    rss_url = "https://www.goodreads.com/review/list_rss/66666?key=secret&shelf=read"
    rss_xml = _build_rss_feed("RestoreRSS", 40)

    for acct in (alice, bob):
        with profile_scope(acct["profile_id"]):
            initialize(seed_demo=False)

    with profile_scope(alice["profile_id"]):
        with transaction() as con:
            con.execute(
                "INSERT INTO reads(title, author, rating, source) "
                "VALUES('Alice Snapshot Book', 'Snapshot Author', 5, 'manual')"
            )
            main.upsert_setting("goodreads_rss_url", rss_url, connection=con)
        alice_snapshot = backups.create_backup()
        with transaction() as con:
            con.execute(
                "INSERT INTO reads(title, author, rating, source) "
                "VALUES('Post-Snapshot Transient Book', 'Transient Author', 3, 'manual')"
            )

    monkeypatch.setattr(
        ingestion,
        "_source_client",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _req: httpx.Response(
                    200, content=rss_xml, headers={"content-type": "application/rss+xml"}
                )
            ),
            timeout=settings.source_timeout_seconds,
            follow_redirects=False,
            trust_env=False,
        ),
    )

    # Part 1: CSV and RSS imports arriving DURING an active restore on Alice fail fast with 409
    # without blocking concurrent CSV and RSS imports on Bob, then succeed cleanly after restore.
    orig_replace = backups._replace_live_database
    restore_mid_swap = Event()
    release_swap = Event()

    def pausing_replace(*args, **kwargs):
        restore_mid_swap.set()
        assert release_swap.wait(timeout=5)
        return orig_replace(*args, **kwargs)

    monkeypatch.setattr(backups, "_replace_live_database", pausing_replace)

    csv_payload = (
        b"Title,Author,My Rating,Date Read,Exclusive Shelf\n"
        b"Fresh Import Book,Fresh Author,5,2025/09/01,read\n"
    )

    async def exercise_during_active_restore():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            restore_task = asyncio.create_task(
                client.post(
                    f"/api/backups/{alice_snapshot['id']}/restore",
                    json={},
                    headers={"x-bookward-session": session_alice},
                )
            )
            assert await asyncio.to_thread(restore_mid_swap.wait, 5)

            # While Alice is mid-restore: Alice's CSV & RSS imports get HTTP 409,
            # while Bob's CSV & RSS imports proceed concurrently with HTTP 200!
            (
                alice_csv_409,
                alice_gr_csv_409,
                alice_rss_409,
                alice_v1_rss_409,
                bob_csv_200,
                bob_rss_200,
            ) = await asyncio.gather(
                client.post(
                    "/api/import/csv",
                    files={"file": ("a.csv", csv_payload, "text/csv")},
                    headers={"x-bookward-session": session_alice},
                ),
                client.post(
                    "/api/import/goodreads/csv",
                    files={"file": ("a2.csv", csv_payload, "text/csv")},
                    headers={"x-bookward-session": session_alice},
                ),
                client.post(
                    "/api/import/goodreads/rss",
                    json={"url": rss_url},
                    headers={"x-bookward-session": session_alice},
                ),
                client.post(
                    "/api/v1/import/goodreads/rss",
                    json={"url": rss_url},
                    headers={"Authorization": f"Bearer {token_alice}"},
                ),
                client.post(
                    "/api/import/csv",
                    files={"file": ("b.csv", csv_payload, "text/csv")},
                    headers={"x-bookward-session": session_bob},
                ),
                client.post(
                    "/api/import/goodreads/rss",
                    json={"url": rss_url},
                    headers={"x-bookward-session": session_bob},
                ),
            )
            assert alice_csv_409.status_code == 409
            assert alice_gr_csv_409.status_code == 409
            assert alice_rss_409.status_code == 409
            assert alice_v1_rss_409.status_code == 409
            assert bob_csv_200.status_code == 200
            assert bob_rss_200.status_code == 200

            release_swap.set()
            restore_res = await asyncio.wait_for(restore_task, timeout=5)
            assert restore_res.status_code == 200

            # Verify Alice's restored DB was untouched by all rejected imports
            with profile_scope(alice["profile_id"]):
                assert [r["title"] for r in rows("SELECT title FROM reads")] == [
                    "Alice Snapshot Book"
                ]
                assert private_setting("goodreads_rss_last_status", "") == ""

            # Post-restore CSV and RSS imports on Alice succeed cleanly
            post_csv = await client.post(
                "/api/import/csv",
                files={"file": ("after.csv", csv_payload, "text/csv")},
                headers={"x-bookward-session": session_alice},
            )
            assert post_csv.status_code == 200
            assert post_csv.json()["imported"] == 1

            post_rss = await client.post(
                "/api/import/goodreads/rss",
                json={"url": rss_url},
                headers={"x-bookward-session": session_alice},
            )
            assert post_rss.status_code == 200
            assert post_rss.json()["imported"] == 40

    asyncio.run(exercise_during_active_restore())
    monkeypatch.setattr(backups, "_replace_live_database", orig_replace)

    # Part 2: Scheduled worker_loop handle_job("goodreads_rss") cancelled mid-transaction by restore_backup
    orig_apply_read_rss = ingestion._apply_goodreads_read_rss
    worker_in_rss_tx = Event()

    def pause_in_scheduled_rss(content: bytes) -> int:
        with transaction() as con, ingestion._cooperative_import_connection(con):
            con.execute(
                "INSERT INTO reads(title, author, rating, source) "
                "VALUES('Inflight Scheduled RSS Book', 'RSS Author', 4, 'goodreads_rss')"
            )
            worker_in_rss_tx.set()
            for _ in range(500):
                ingestion._import_worker_batch_yield()
                time.sleep(0.005)
        return orig_apply_read_rss(content)

    monkeypatch.setattr(ingestion, "_apply_goodreads_read_rss", pause_in_scheduled_rss)

    with profile_scope(alice["profile_id"]):
        queued_job_id = enqueue_job("goodreads_rss", dedupe=True)

    async def exercise_worker_quiesce_restore():
        stop = asyncio.Event()
        worker_task = asyncio.create_task(worker_loop(handle_job, stop))
        try:
            assert await asyncio.to_thread(worker_in_rss_tx.wait, 5)
            # Trigger restore while worker_loop is inside scheduled goodreads_rss SQLite write
            with profile_scope(alice["profile_id"]):
                restored = await asyncio.to_thread(
                    backups.restore_backup, alice_snapshot["id"]
                )
            assert restored["restored_backup"] == alice_snapshot["id"]
        finally:
            stop.set()
            await asyncio.wait_for(worker_task, timeout=5)

    asyncio.run(exercise_worker_quiesce_restore())

    with profile_scope(alice["profile_id"]):
        assert [r["title"] for r in rows("SELECT title FROM reads")] == ["Alice Snapshot Book"]
        assert row("SELECT 1 FROM reads WHERE title='Inflight Scheduled RSS Book'") is None
        assert private_setting("goodreads_rss_last_status", "") == ""
        assert database_lock()._connections == 0
        # Ensure restore did not mark any job failed
        assert rows("SELECT id FROM jobs WHERE status='failed'") == []
        _ = queued_job_id


