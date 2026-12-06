import asyncio
import io
import threading
import time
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
