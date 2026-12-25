"""Replay evidence is written after the response that served the recommendations."""

import asyncio
import socket
import sqlite3
import threading
import time

import httpx
import pytest
import uvicorn
from starlette.background import BackgroundTasks

from afterword_engine import learning
from afterword_engine.database import connect, database_lock, initialize, transaction
from afterword_engine.decision_evidence import purge_recommendation_evidence
from afterword_engine.main import app
from afterword_engine.tenancy import profile_database_path

from auth_helpers import authenticated_headers


def _evidence(run_id):
    with sqlite3.connect(profile_database_path()) as con:
        return con.execute(
            "SELECT capture_status,reason FROM recommendation_run_evidence WHERE run_id=?",
            (run_id,),
        ).fetchone()


def _slate(run_id):
    with sqlite3.connect(profile_database_path()) as con:
        return con.execute(
            "SELECT COUNT(*) FROM recommendation_impressions WHERE run_id=?",
            (run_id,),
        ).fetchone()[0]


def _serve(*, rerank_state=None):
    """Create a run as a request would, returning its not-yet-run tasks."""

    initialize(seed_demo=True)
    with connect() as con:
        item = dict(
            con.execute(
                "SELECT * FROM candidates WHERE status='recommended' LIMIT 1"
            ).fetchone()
        )
    tasks = BackgroundTasks()
    with learning.run_evidence_after_response(tasks):
        run_id = learning.create_recommendation_run(
            [item],
            decision_evidence={
                "capture_status": "incomplete",
                "reason": "filtered_query",
            },
            llm_rerank_state=rerank_state,
        )
    return run_id, tasks


def test_slate_is_committed_before_evidence_is_written():
    run_id, tasks = _serve()

    assert _slate(run_id) == 1
    assert _evidence(run_id) is None

    asyncio.run(tasks())

    assert _evidence(run_id) == ("incomplete", "filtered_query")


def test_applied_rerank_keeps_evidence_in_the_slate_transaction():
    run_id, tasks = _serve(rerank_state={"applied": True})

    assert not tasks.tasks
    assert _evidence(run_id) is not None


def test_evidence_failure_keeps_the_served_slate(monkeypatch):
    run_id, tasks = _serve()

    def fail(*args, **kwargs):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(learning, "persist_run_evidence", fail)
    asyncio.run(tasks())

    assert _slate(run_id) == 1
    assert _evidence(run_id) is None


def test_erasure_before_the_write_drops_the_captured_evidence():
    run_id, tasks = _serve()
    with transaction() as con:
        purge_recommendation_evidence(con, read_ids=[1], preserve_runs=True)

    asyncio.run(tasks())

    assert _evidence(run_id) == ("incomplete", "erased_before_capture")


def test_removed_run_gets_no_evidence():
    run_id, tasks = _serve()
    with transaction() as con:
        con.execute("DELETE FROM recommendation_runs WHERE id=?", (run_id,))

    asyncio.run(tasks())

    assert _evidence(run_id) is None


def test_restore_before_the_write_gets_no_evidence():
    run_id, tasks = _serve()
    with transaction() as con:
        con.execute(
            "INSERT INTO settings(key,value) VALUES('restore_epoch','7') "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value"
        )

    asyncio.run(tasks())

    assert _evidence(run_id) is None


def test_deleted_profile_gets_no_evidence():
    run_id, tasks = _serve()
    lock = database_lock(profile_database_path())
    lock._mark_deleted()
    try:
        asyncio.run(tasks())
    finally:
        lock._deleted = False

    assert _evidence(run_id) is None


@pytest.mark.parametrize("path", ["/api/recommendations?limit=5", "/api/overview?view=discover"])
def test_response_is_sent_first_and_shutdown_waits_for_evidence(monkeypatch, path):
    initialize(seed_demo=True)
    release = threading.Event()
    persist = learning.persist_run_evidence

    def slow(*args, **kwargs):
        assert release.wait(10)
        return persist(*args, **kwargs)

    monkeypatch.setattr(learning, "persist_run_evidence", slow)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    server = uvicorn.Server(uvicorn.Config(app, lifespan="off", log_level="warning"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]})
    thread.start()
    try:
        while not server.started:
            time.sleep(0.01)
        base_url = f"http://127.0.0.1:{sock.getsockname()[1]}"
        with httpx.Client(
            base_url=base_url,
            headers=authenticated_headers(),
            limits=httpx.Limits(max_connections=1),
            timeout=5,
        ) as client:
            first = client.get(path)
            body = first.json()
            items = body if isinstance(body, list) else body["recommendations"]
            run_id = items[0]["recommendation_run_id"]

            assert _slate(run_id) > 0
            assert _evidence(run_id) is None

            # The same keep-alive connection must not wait for the evidence.
            for next_path in ("/auth/me", "/api/sources"):
                following = client.get(next_path)
                assert following.status_code == 200
                assert (
                    following.extensions["network_stream"]
                    is first.extensions["network_stream"]
                )
            assert _evidence(run_id) is None

        server.should_exit = True
        thread.join(0.3)
        assert thread.is_alive()
    finally:
        release.set()
        server.should_exit = True
        thread.join(10)
        sock.close()

    assert not thread.is_alive()
    assert _evidence(run_id) is not None
