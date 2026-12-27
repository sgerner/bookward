import asyncio
import io
import threading
import time
import uuid
from pathlib import Path

import pytest
from starlette.datastructures import UploadFile

from afterword_engine import ingestion, main
from afterword_engine.config import settings
from afterword_engine.database import initialize, record_restore_epoch, row, transaction
from afterword_engine.ingestion import import_goodreads_rss
from afterword_engine.tenancy import profile_scope


@pytest.fixture()
def database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    db_path = tmp_path / "afterword.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    monkeypatch.setattr(settings, "backup_dir", "")
    initialize(seed_demo=False)
    return db_path


def test_csv_upload_imports_and_queues_jobs_off_the_event_loop(database, monkeypatch):
    event_loop_thread = threading.get_ident()
    importer_threads: list[int] = []
    enqueuer_threads: list[int] = []

    def fake_import_csv(_content: bytes, *, include_shelves: bool = False):
        importer_threads.append(threading.get_ident())
        time.sleep(0.05)
        assert include_shelves
        return {
            "imported": 2,
            "source": "goodreads_csv",
            "shelves": {"to-read": 1, "currently-reading": 0},
        }

    def fake_enqueue_job(kind: str, **_kwargs):
        enqueuer_threads.append(threading.get_ident())
        return f"job:{kind}"

    monkeypatch.setattr(main, "import_csv", fake_import_csv)
    monkeypatch.setattr(main, "enqueue_job", fake_enqueue_job)
    monkeypatch.setattr(main, "enqueue_followup_job", fake_enqueue_job)

    async def invoke_upload():
        upload = UploadFile(filename="books.csv", file=io.BytesIO(b"csv"))
        upload_task = asyncio.create_task(main._import_csv_upload(upload))
        ticks = 0

        async def tick_while_import_runs():
            nonlocal ticks
            while not upload_task.done():
                ticks += 1
                await asyncio.sleep(0.005)

        ticker = asyncio.create_task(tick_while_import_runs())
        result = await upload_task
        await ticker
        return result, ticks

    with profile_scope("legacy"):
        result, ticks = asyncio.run(invoke_upload())

    assert result == {
        "imported": 2,
        "source": "goodreads_csv",
        "shelves": {"to-read": 1, "currently-reading": 0},
        "shelf_items": 1,
        "job_id": "job:score",
    }
    assert ticks >= 3
    assert importer_threads and importer_threads[0] != event_loop_thread
    assert enqueuer_threads and all(thread_id != event_loop_thread for thread_id in enqueuer_threads)


def test_goodreads_rss_parse_and_persistence_run_in_import_worker(database, monkeypatch):
    event_loop_thread = threading.get_ident()
    importer_threads: list[int] = []
    feed = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel><item>
      <title>Worker RSS Book</title><author_name>Worker Author</author_name>
      <user_rating>4</user_rating><isbn13>9780593135204</isbn13>
    </item></channel></rss>"""

    async def fake_fetch(_url: str, **_kwargs):
        return feed, "application/rss+xml"

    original_apply = ingestion._apply_goodreads_read_rss

    def tracked_apply(content: bytes, *, connection=None):
        importer_threads.append(threading.get_ident())
        return original_apply(content, connection=connection)

    monkeypatch.setattr(ingestion, "fetch_bytes", fake_fetch)
    monkeypatch.setattr(ingestion, "_apply_goodreads_read_rss", tracked_apply)

    with profile_scope("legacy"):
        imported = asyncio.run(
            import_goodreads_rss(
                "https://www.goodreads.com/review/list_rss/123?key=test&shelf=read"
            )
        )

    assert imported == 1
    assert importer_threads and importer_threads[0] != event_loop_thread
    assert row("SELECT title FROM reads WHERE title='Worker RSS Book'") == {
        "title": "Worker RSS Book"
    }


def test_cancelled_import_worker_drains_and_rolls_back(database):
    started = threading.Event()
    release = threading.Event()

    def blocked_write():
        with transaction() as con, ingestion._cooperative_import_connection(con):
            con.execute(
                "INSERT INTO reads(title, author, source) VALUES(?, ?, ?)",
                ("Cancelled worker book", "Author", "goodreads_csv"),
            )
            started.set()
            release.wait(2)
            ingestion._import_worker_batch_yield()

    async def cancel_worker():
        task = asyncio.create_task(ingestion.run_in_import_worker(blocked_write))
        assert await asyncio.to_thread(started.wait, 1)
        task.cancel()
        await asyncio.sleep(0.01)
        assert not task.done()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task

    with profile_scope("legacy"):
        asyncio.run(cancel_worker())

    assert row("SELECT id FROM reads WHERE title='Cancelled worker book'") is None


def test_import_worker_restore_epoch_change_rolls_back(database):
    started = threading.Event()
    release = threading.Event()

    def blocked_write():
        with transaction() as con, ingestion._cooperative_import_connection(con):
            con.execute(
                "INSERT INTO reads(title, author, source) VALUES(?, ?, ?)",
                ("Stale worker book", "Author", "goodreads_csv"),
            )
            started.set()
            release.wait(2)
            ingestion._import_worker_batch_yield()

    async def restore_during_worker():
        task = asyncio.create_task(ingestion.run_in_import_worker(blocked_write))
        assert await asyncio.to_thread(started.wait, 1)
        record_restore_epoch(1)
        release.set()
        with pytest.raises(ingestion.RestoreEpochError):
            await task

    with profile_scope("legacy"):
        asyncio.run(restore_during_worker())

    assert row("SELECT id FROM reads WHERE title='Stale worker book'") is None


def test_reconciler_preindexes_metadata_projects_in_memory_and_invalidates_changed_isbn(
    database, monkeypatch
):
    from afterword_engine.identity import read_metadata_identity_hash

    with transaction() as con:
        cur_keep = con.execute(
            "INSERT INTO reads(title, author, rating, read_at, isbn, source) "
            "VALUES(?, ?, ?, ?, ?, ?)",
            ("Piranesi", "Susanna Clarke", 4.0, "2025-01-10", "9781635575637", "goodreads_csv"),
        )
        keep_id = int(cur_keep.lastrowid)
        cur_change = con.execute(
            "INSERT INTO reads(title, author, rating, read_at, isbn, source) "
            "VALUES(?, ?, ?, ?, ?, ?)",
            ("Dune", "Frank Herbert", 5.0, "2025-01-12", "9780441172719", "goodreads_csv"),
        )
        change_id = int(cur_change.lastrowid)
        seeded_rows = [
            dict(r)
            for r in con.execute(
                "SELECT * FROM reads WHERE id IN (?, ?) ORDER BY id",
                (keep_id, change_id),
            ).fetchall()
        ]
        for seeded, work_id in zip(seeded_rows, ("/works/OL100W", "/works/OL200W")):
            con.execute(
                "INSERT INTO read_metadata("
                "read_id, verified_work_id, identity_provider, identity_provider_id, identity_hash"
                ") VALUES(?, ?, 'openlibrary', ?, ?)",
                (
                    int(seeded["id"]),
                    work_id,
                    work_id,
                    read_metadata_identity_hash(seeded),
                ),
            )

    index_calls = 0
    original_index = ingestion._index_verified_read_metadata_rows

    def counting_index(metadata_rows):
        nonlocal index_calls
        index_calls += 1
        return original_index(metadata_rows)

    monkeypatch.setattr(ingestion, "_index_verified_read_metadata_rows", counting_index)

    executed_sql: list[str] = []
    with transaction() as con:
        reconciler = ingestion.ExistingReadReconciler(con)
        assert index_calls == 1
        assert set(reconciler._metadata_by_read_id.keys()) == {keep_id, change_id}

        con.set_trace_callback(executed_sql.append)
        try:
            reconciler.upsert_import_batch(
                [
                    (
                        "Piranesi",
                        "Susanna Clarke",
                        "Translator",
                        5.0,
                        "2025-02-01",
                        "9781635575637",
                        "goodreads_csv",
                        False,
                    ),
                    (
                        "Dune",
                        "Frank Herbert",
                        "",
                        5.0,
                        "2025-02-02",
                        "9780593099322",
                        "goodreads_rss",
                        True,
                    ),
                    (
                        "The Left Hand of Darkness",
                        "Ursula K. Le Guin",
                        "",
                        4.5,
                        "2025-02-03",
                        "9780441478125",
                        "storygraph_csv",
                        False,
                    ),
                ]
            )
        finally:
            con.set_trace_callback(None)

        assert index_calls == 1
        assert not any(
            "SELECT * FROM reads WHERE id=" in stmt for stmt in executed_sql
        )
        assert keep_id in reconciler._metadata_by_read_id
        assert change_id not in reconciler._metadata_by_read_id

        by_title = {item["title"]: item for item in reconciler.items}
        assert by_title["Piranesi"]["read_metadata_work_id"] == "/works/OL100W"
        assert by_title["Piranesi"]["quality_work_id"] == "/works/OL100W"
        assert by_title["Piranesi"]["rating"] == 5.0
        assert by_title["Piranesi"]["additional_authors"] == "Translator"

        assert "read_metadata_work_id" not in by_title["Dune"]
        assert "quality_work_id" not in by_title["Dune"]
        assert by_title["Dune"]["isbn"] == "9780593099322"

        assert by_title["The Left Hand of Darkness"]["id"] > change_id
        assert by_title["The Left Hand of Darkness"]["created_at"]


def test_upsert_imported_reads_batches_rows_with_cooperative_yields_and_dedupes_shelf_keys(
    database, monkeypatch
):
    batch_sizes: list[int] = []
    yield_calls = 0
    original_upsert_batch = ingestion.ExistingReadReconciler.upsert_import_batch
    original_yield = ingestion._import_worker_batch_yield

    def spy_upsert_batch(self, values):
        batch_sizes.append(len(values))
        return original_upsert_batch(self, values)

    def spy_yield():
        nonlocal yield_calls
        yield_calls += 1
        original_yield()

    monkeypatch.setattr(
        ingestion.ExistingReadReconciler, "upsert_import_batch", spy_upsert_batch
    )
    monkeypatch.setattr(ingestion, "_import_worker_batch_yield", spy_yield)

    total = ingestion.IMPORT_READ_UPSERT_BATCH_SIZE * 2 + 35
    read_rows = [
        (
            f"Batched Book {i}",
            f"Author {i % 25}",
            "",
            4.0,
            "2025-03-01",
            None,
            "goodreads_csv",
            False,
        )
        for i in range(total)
    ]

    with transaction() as con:
        con.executemany(
            "INSERT INTO goodreads_shelf_items(shelf, source, title, author) VALUES(?, ?, ?, ?)",
            [
                ("to-read", "goodreads_csv", "Batched Book 0", "Author 0"),
                ("currently-reading", "goodreads_rss", "Batched Book 205", "Author 5"),
                ("to-read", "goodreads_csv", "Unpromoted Shelf Book", "Other Author"),
            ],
        )
        ingestion._upsert_imported_reads(
            con,
            read_rows,
            extra_shelf_delete_keys=[
                ("Batched Book 0", "Author 0"),
                ("Batched Book 0", "Author 0"),
            ],
            extra_shelf_delete_sources=("goodreads_csv", "goodreads_rss"),
        )
        remaining = [
            r["title"]
            for r in con.execute("SELECT title FROM goodreads_shelf_items").fetchall()
        ]

    assert batch_sizes == [
        ingestion.IMPORT_READ_UPSERT_BATCH_SIZE,
        ingestion.IMPORT_READ_UPSERT_BATCH_SIZE,
        35,
    ]
    assert yield_calls == 2
    assert remaining == ["Unpromoted Shelf Book"]


def _create_authenticated_profile_headers(username: str) -> tuple[dict[str, str], str]:
    from afterword_engine import profiles

    profiles.initialize_auth()
    cred = f"cred-{uuid.uuid4().hex}"
    if profiles.account_count() == 0:
        account = profiles.create_first_admin(username, cred)
    else:
        account = profiles.create_account(username, cred)
        profiles.update_password(account["id"], cred)
    session, _ = profiles.create_session(account["id"])
    pid = str(account["profile_id"])
    return {
        "x-bookward-session": session,
        "x-bookward-profile": pid,
    }, pid


def test_csv_upload_disconnect_cancels_worker_rolls_back_and_queues_zero_jobs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from afterword_engine.database import rows

    db_path = tmp_path / "data" / "afterword.db"
    backup_dir = tmp_path / "backups"
    monkeypatch.setattr(settings, "db", str(db_path))
    monkeypatch.setattr(settings, "backup_dir", str(backup_dir))
    headers, profile_id = _create_authenticated_profile_headers("csv-disconnect-reader")
    with profile_scope(profile_id):
        initialize(seed_demo=False)

    csv_lines = [
        "Book Id,Title,Author,Additional Authors,ISBN,ISBN13,My Rating,Date Read,Exclusive Shelf"
    ]
    for idx in range(450):
        shelf = "read" if idx < 350 else "to-read"
        rating = 5 if shelf == "read" else 0
        csv_lines.append(
            f'{idx + 1},"Interrupted Book {idx}","Author {idx}","","","", {rating},2025/02/01,{shelf}'
        )
    csv_bytes = ("\n".join(csv_lines) + "\n").encode("utf-8")

    boundary = "----BookwardDisconnectBoundary"
    multipart_body = (
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="file"; filename="goodreads.csv"\r\n'
        "Content-Type: text/csv\r\n\r\n"
    ).encode("utf-8") + csv_bytes + f"\r\n--{boundary}--\r\n".encode("utf-8")

    entered_batch_yield = threading.Event()
    original_batch_yield = ingestion._import_worker_batch_yield

    def pausing_batch_yield():
        original_batch_yield()
        if getattr(ingestion._IMPORT_THREAD_STATE, "active", False):
            con_check = getattr(ingestion._IMPORT_THREAD_STATE, "cancel_event", None)
            if con_check is not None and not entered_batch_yield.is_set():
                # Pause only once inside the persistence transaction after shelf/read writes began.
                import traceback

                stack_names = {frame.name for frame in traceback.extract_stack()}
                if "_upsert_imported_reads" in stack_names:
                    entered_batch_yield.set()
                    # Cancelling ends this early; allow for a busy CI runner.
                    deadline = time.monotonic() + 20.0
                    while time.monotonic() < deadline:
                        original_batch_yield()
                        time.sleep(0.01)

    monkeypatch.setattr(ingestion, "_import_worker_batch_yield", pausing_batch_yield)

    async def run_aborted_upload():
        raw_headers = [
            (key.lower().encode("latin-1"), value.encode("latin-1"))
            for key, value in {
                **headers,
                "content-type": f"multipart/form-data; boundary={boundary}",
                "content-length": str(len(multipart_body)),
                "host": "testserver",
            }.items()
        ]
        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": "/api/import/csv",
            "raw_path": b"/api/import/csv",
            "query_string": b"",
            "headers": raw_headers,
            "client": ("127.0.0.1", 51000),
            "server": ("testserver", 80),
        }
        inbound: asyncio.Queue[dict] = asyncio.Queue()
        await inbound.put(
            {"type": "http.request", "body": multipart_body, "more_body": False}
        )
        sent: list[dict] = []

        async def send(message: dict) -> None:
            sent.append(message)

        req_task = asyncio.create_task(main.app(scope, inbound.get, send))
        assert await asyncio.to_thread(entered_batch_yield.wait, 30.0)
        await inbound.put({"type": "http.disconnect"})
        await asyncio.wait_for(req_task, timeout=30.0)
        return sent

    sent_messages = asyncio.run(run_aborted_upload())
    start_msg = next(msg for msg in sent_messages if msg["type"] == "http.response.start")
    assert start_msg["status"] == 499

    with profile_scope(profile_id):
        assert rows("SELECT id FROM reads WHERE source != 'demo'") == []
        assert rows("SELECT id FROM goodreads_shelf_items") == []
        assert rows("SELECT id, kind FROM jobs") == []


def test_four_profiles_import_csv_in_parallel_same_profile_serializes_and_queue_full_returns_503(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from fastapi.testclient import TestClient

    db_path = tmp_path / "data" / "afterword.db"
    backup_dir = tmp_path / "backups"
    monkeypatch.setattr(settings, "db", str(db_path))
    monkeypatch.setattr(settings, "backup_dir", str(backup_dir))

    assert ingestion.IMPORT_WORKER_CONCURRENCY == 4
    created = [
        _create_authenticated_profile_headers(f"parallel-reader-{idx}")
        for idx in range(4)
    ]
    profile_ids = [pid for _hdrs, pid in created]
    for pid in profile_ids:
        with profile_scope(pid):
            initialize(seed_demo=False)

    barrier = threading.Barrier(4, timeout=3.0)
    original_import_csv = ingestion.import_csv

    def barrier_import_csv(content: bytes, **kwargs):
        barrier.wait()
        return original_import_csv(content, **kwargs)

    monkeypatch.setattr(main, "import_csv", barrier_import_csv)

    async def run_four_profiles():
        async def upload_for(pid: str, idx: int):
            csv_data = (
                f"Title,Author,My Rating\nParallel Book {idx},Author {idx},5\n"
            ).encode("utf-8")
            with profile_scope(pid):
                upload = UploadFile(filename=f"{pid}.csv", file=io.BytesIO(csv_data))
                return await main._import_csv_upload(upload)

        return await asyncio.gather(
            *(upload_for(pid, idx) for idx, pid in enumerate(profile_ids))
        )

    results = asyncio.run(run_four_profiles())
    assert [r["imported"] for r in results] == [1, 1, 1, 1]

    # Verify concurrent uploads for the same profile still run sequentially.
    active_in_same_profile = 0
    max_active_in_same_profile = 0
    active_lock = threading.Lock()

    def same_profile_import_csv(content: bytes, **kwargs):
        nonlocal active_in_same_profile, max_active_in_same_profile
        with active_lock:
            active_in_same_profile += 1
            max_active_in_same_profile = max(
                max_active_in_same_profile, active_in_same_profile
            )
        try:
            time.sleep(0.05)
            return original_import_csv(content, **kwargs)
        finally:
            with active_lock:
                active_in_same_profile -= 1

    monkeypatch.setattr(main, "import_csv", same_profile_import_csv)

    async def run_same_profile_pair():
        async def one_upload(idx: int):
            payload = f"Title,Author,My Rating\nSerial {idx},Author {idx},4\n".encode("utf-8")
            upload = UploadFile(filename=f"serial-{idx}.csv", file=io.BytesIO(payload))
            return await main._import_csv_upload(upload)

        with profile_scope(profile_ids[0]):
            return await asyncio.gather(one_upload(1), one_upload(2))

    serial_results = asyncio.run(run_same_profile_pair())
    assert [r["imported"] for r in serial_results] == [1, 1]
    assert max_active_in_same_profile == 1

    # Verify queue saturation surfaces ImportQueueFullError 503 with Retry-After: 1.
    monkeypatch.setattr(ingestion, "IMPORT_WORKER_CONCURRENCY", 1)
    monkeypatch.setattr(ingestion, "IMPORT_WORKER_MAX_QUEUE", 0)
    hold_started = threading.Event()
    hold_release = threading.Event()

    def held_import(_content: bytes, **_kwargs):
        hold_started.set()
        hold_release.wait(2.0)
        return {"imported": 1, "source": "goodreads_csv", "shelves": {}}

    monkeypatch.setattr(main, "import_csv", held_import)
    headers_a, prof_a = created[0]
    headers_b, prof_b = created[1]
    with profile_scope(prof_a):
        initialize(seed_demo=False)
    with profile_scope(prof_b):
        initialize(seed_demo=False)

    with TestClient(main.app) as client:
        holder_result: list[int] = []

        def _hold_slot():
            resp = client.post(
                "/api/import/csv",
                headers=headers_a,
                files={"file": ("a.csv", b"Title,Author\nA,B\n", "text/csv")},
            )
            holder_result.append(resp.status_code)

        holder_thread = threading.Thread(target=_hold_slot)
        holder_thread.start()
        try:
            assert hold_started.wait(2.0)
            saturated = client.post(
                "/api/import/csv",
                headers=headers_b,
                files={"file": ("b.csv", b"Title,Author\nC,D\n", "text/csv")},
            )
            assert saturated.status_code == 503
            assert saturated.headers.get("retry-after") == "1"
            assert saturated.json() == {
                "detail": "Import worker queue is full; try again shortly."
            }
        finally:
            hold_release.set()
            holder_thread.join(timeout=3.0)
        assert holder_result == [200]


def test_warm_20k_csv_reimport_completes_without_rebuilding_metadata_by_read_id_per_row(
    database, monkeypatch
):
    from afterword_engine.identity import read_metadata_identity_hash

    buf = io.StringIO()
    buf.write(
        "Book Id,Title,Author,Additional Authors,ISBN,ISBN13,My Rating,Date Read,Exclusive Shelf\n"
    )
    for idx in range(20_000):
        shelf = "read" if idx < 16_000 else ("to-read" if idx < 19_500 else "currently-reading")
        rating = (idx % 5) + 1 if shelf == "read" else 0
        date_read = f"2024/{(idx % 12) + 1:02d}/{(idx % 28) + 1:02d}" if shelf == "read" else ""
        isbn13 = f'="978{100000000 + idx:09d}{(idx % 10)}"'
        buf.write(
            f'{idx + 1},"Library Book {idx}","Author {idx % 2000}","","",{isbn13},{rating},{date_read},{shelf}\n'
        )
    payload = buf.getvalue().encode("utf-8")

    cold = ingestion.import_csv(payload, include_shelves=True)
    assert cold == {
        "imported": 16_000,
        "source": "goodreads_csv",
        "shelves": {"to-read": 3_500, "currently-reading": 500, "did-not-finish": 0},
    }

    with transaction() as con:
        stored_reads = [dict(r) for r in con.execute("SELECT * FROM reads").fetchall()]
        con.executemany(
            "INSERT OR REPLACE INTO read_metadata("
            "read_id, verified_work_id, identity_provider, identity_provider_id, identity_hash"
            ") VALUES(?, ?, 'openlibrary', ?, ?)",
            [
                (
                    int(r["id"]),
                    f"/works/OL{r['id']}W",
                    f"/works/OL{r['id']}W",
                    read_metadata_identity_hash(r),
                )
                for r in stored_reads
            ],
        )

    index_rebuilds = 0
    original_index = ingestion._index_verified_read_metadata_rows

    def spy_index(metadata_rows):
        nonlocal index_rebuilds
        index_rebuilds += 1
        return original_index(metadata_rows)

    monkeypatch.setattr(ingestion, "_index_verified_read_metadata_rows", spy_index)

    started = time.perf_counter()
    warm = ingestion.import_csv(payload, include_shelves=True)
    elapsed = time.perf_counter() - started

    assert warm == {
        "imported": 16_000,
        "source": "goodreads_csv",
        "shelves": {"to-read": 3_500, "currently-reading": 500, "did-not-finish": 0},
    }
    # 1 in ExistingReadReconciler.__init__ + 1 in purge_deleted_shelf_evidence (not 16,000+ per row).
    assert index_rebuilds <= 2
    assert elapsed < 90.0

