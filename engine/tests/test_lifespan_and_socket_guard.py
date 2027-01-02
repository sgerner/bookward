"""Tests for lifespan background-loop gating and the offline socket guard."""

from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path
import socket
import threading
import time

from fastapi.testclient import TestClient
import httpx
import pytest
import respx

from afterword_engine import api_tokens, covers
from afterword_engine import main as main_module
from afterword_engine import profiles
from afterword_engine.api_tokens import generate_api_token, legacy_hash_api_token
from afterword_engine.config import Settings, settings
from afterword_engine.covers import OPEN_LIBRARY_SEARCH
from afterword_engine.database import connect, initialize, transaction
from afterword_engine.main import app
from afterword_engine.quality import QUALITY_VERSION, audit_candidates
from afterword_engine.tenancy import profile_scope
from conftest import (
    ExternalSocketBlockedError,
    FAST_DUMMY_PASSWORD_HASH,
    FAST_PASSWORD_HASHER,
    FAST_TOKEN_HASH_ITERATIONS,
    PRODUCTION_DUMMY_PASSWORD_HASH,
    PRODUCTION_PASSWORD_HASHER,
    PRODUCTION_TOKEN_HASH_ITERATIONS,
    _is_loopback_host,
)


def test_settings_enable_background_loops_defaults_true_and_reads_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("AFTERWORD_ENABLE_BACKGROUND_LOOPS", raising=False)
    assert Settings().enable_background_loops is True

    monkeypatch.setenv("AFTERWORD_ENABLE_BACKGROUND_LOOPS", "false")
    assert Settings().enable_background_loops is False

    # The test harness disables background loops on the shared settings instance.
    assert settings.enable_background_loops is False


def test_lifespan_skips_workers_schedulers_and_backfills_when_disabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)

    profiles.initialize_auth()
    profiles.create_first_admin("owner", "owner-password-with-enough-length")
    alice = profiles.create_account("alice", "alice-password-with-enough-length")

    legacy_token = generate_api_token()
    with profile_scope("legacy"):
        initialize(seed_demo=False)
        with transaction() as con:
            con.execute(
                "INSERT INTO api_tokens(id,name,token_prefix,token_hash) VALUES(1,?,?,?)",
                ("Legacy token", legacy_token[:12], legacy_hash_api_token(legacy_token)),
            )

    started_loops: list[str] = []

    def unexpected_loop(name: str):
        async def _loop(*_args, **_kwargs):
            started_loops.append(name)

        return _loop

    for loop_name in (
        "worker_loop",
        "source_scheduler_loop",
        "digest_scheduler_loop",
        "goodreads_rss_scheduler_loop",
        "backup_scheduler_loop",
    ):
        monkeypatch.setattr(main_module, loop_name, unexpected_loop(loop_name))

    assert settings.enable_background_loops is False
    with TestClient(app) as client:
        health = client.get("/api/health")
        assert health.status_code == 200
        assert health.json()["ok"] is True
        overview = client.get(
            "/api/v1/overview",
            headers={"Authorization": f"Bearer {legacy_token}"},
        )
        assert overview.status_code == 200

    assert started_loops == []
    for pid in ("legacy", alice["profile_id"]):
        with profile_scope(pid), connect() as con:
            queued = con.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        assert queued == 0


def test_lifespan_starts_and_stops_workers_schedulers_and_queues_backfills_when_enabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.setattr(settings, "enable_background_loops", True)
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)

    profiles.initialize_auth()
    profiles.create_first_admin("owner", "owner-password-with-enough-length")
    alice = profiles.create_account("alice", "alice-password-with-enough-length")

    with profile_scope("legacy"):
        initialize(seed_demo=False)
        with transaction() as con:
            source_id = con.execute(
                "SELECT id FROM sources WHERE url='builtin://upcoming'"
            ).fetchone()[0]
            cid = con.execute(
                "INSERT INTO candidates(title,author,source_url,source_id,status,normalized_key) "
                "VALUES('Pending Book','A Writer','https://example.com/pending',?,'new','pending-book')",
                (source_id,),
            ).lastrowid
            con.execute(
                "UPDATE candidate_quality SET quality_status='pending',audit_version=? "
                "WHERE candidate_id=?",
                (QUALITY_VERSION, cid),
            )
            metadata_cid = con.execute(
                "INSERT INTO candidates(title,author,source_url,source_id,status,normalized_key) "
                "VALUES('Metadata Book','A Writer','https://example.com/metadata',?,'new','metadata-book')",
                (source_id,),
            ).lastrowid
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.9,"
                "work_id='/works/OL999W',audit_version=?,metadata_version='old',metadata_checked_at=NULL "
                "WHERE candidate_id=?",
                (QUALITY_VERSION, metadata_cid),
            )
            con.execute(
                "INSERT INTO reads(title,author,rating,isbn,source) VALUES(?,?,?,?,?)",
                ("Prior Book", "A Writer", 4.0, "9780593099322", "test"),
            )

    with profile_scope(alice["profile_id"]):
        initialize(seed_demo=False)
        with transaction() as con:
            source_id = con.execute(
                "SELECT id FROM sources WHERE url='builtin://upcoming'"
            ).fetchone()[0]
            cid = con.execute(
                "INSERT INTO candidates(title,author,source_url,source_id,status,normalized_key) "
                "VALUES('Metadata Book','A Writer','https://example.com/metadata',?,'new','metadata-book')",
                (source_id,),
            ).lastrowid
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.9,"
                "work_id='/works/OL999W',audit_version=?,metadata_version='old',metadata_checked_at=NULL "
                "WHERE candidate_id=?",
                (QUALITY_VERSION, cid),
            )
            con.execute(
                "INSERT INTO reads(title,author,rating,isbn,source) VALUES(?,?,?,?,?)",
                ("Prior Book", "A Writer", 4.0, "9780593099322", "test"),
            )

    started: list[str] = []
    stopped: list[str] = []

    async def fake_worker_loop(_handler, stop: asyncio.Event) -> None:
        started.append("worker_loop")
        await stop.wait()
        stopped.append("worker_loop")

    def make_fake_scheduler(name: str):
        async def _scheduler(stop: asyncio.Event) -> None:
            started.append(name)
            await stop.wait()
            stopped.append(name)

        return _scheduler

    monkeypatch.setattr(main_module, "worker_loop", fake_worker_loop)
    for scheduler_name in (
        "source_scheduler_loop",
        "digest_scheduler_loop",
        "goodreads_rss_scheduler_loop",
        "backup_scheduler_loop",
    ):
        monkeypatch.setattr(
            main_module, scheduler_name, make_fake_scheduler(scheduler_name)
        )

    expected_loops = {
        "worker_loop",
        "source_scheduler_loop",
        "digest_scheduler_loop",
        "goodreads_rss_scheduler_loop",
        "backup_scheduler_loop",
    }

    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200
        assert set(started) == expected_loops
        assert stopped == []

        with profile_scope("legacy"), connect() as con:
            legacy_kinds = {
                item[0] for item in con.execute("SELECT kind FROM jobs").fetchall()
            }
        with profile_scope(alice["profile_id"]), connect() as con:
            alice_kinds = {
                item[0] for item in con.execute("SELECT kind FROM jobs").fetchall()
            }

        assert legacy_kinds == {
            "metadata",
            "candidate_quality_recovery",
            "read_work_identities",
            "read_metadata",
        }
        assert alice_kinds == {
            "metadata",
            "read_work_identities",
            "read_metadata",
        }

    assert set(stopped) == expected_loops


def test_socket_guard_blocks_unmocked_external_socket_and_httpx_immediately(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "db", str(tmp_path / "guard-quality.db"))
    initialize(seed_demo=False)
    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE url='builtin://upcoming'"
        ).fetchone()[0]
        con.execute(
            "INSERT INTO candidates(title,author,source_url,source_id,status,normalized_key) "
            "VALUES('Unmocked Candidate','Real Author','https://example.com/book',?,'new','unmocked-candidate')",
            (source_id,),
        )

    started = time.monotonic()

    with pytest.raises(ExternalSocketBlockedError, match="93.184.216.34:443"):
        socket.create_connection(("93.184.216.34", 443), timeout=5)

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as raw_sock:
        with pytest.raises(ExternalSocketBlockedError, match="93.184.216.34:443"):
            raw_sock.connect(("93.184.216.34", 443))
        with pytest.raises(ExternalSocketBlockedError, match="93.184.216.34:443"):
            raw_sock.connect_ex(("93.184.216.34", 443))

    with pytest.raises(ExternalSocketBlockedError, match="openlibrary.org:443"):
        httpx.get(OPEN_LIBRARY_SEARCH, timeout=5)

    async def run_async_request() -> None:
        async with httpx.AsyncClient(timeout=5) as client:
            await client.get("https://www.googleapis.com/books/v1/volumes")

    with pytest.raises(ExternalSocketBlockedError, match="www.googleapis.com:443"):
        asyncio.run(run_async_request())

    # Even provider callers wrapped in `except Exception:` fail immediately.
    with pytest.raises(ExternalSocketBlockedError, match="openlibrary.org:443"):
        asyncio.run(audit_candidates(only_pending=False))

    assert time.monotonic() - started < 1.0


def test_socket_guard_allows_loopback_asgi_and_respx_transports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _is_loopback_host("127.0.0.1") is True
    assert _is_loopback_host("::1") is True
    assert _is_loopback_host("[::1]") is True
    assert _is_loopback_host("localhost") is True
    assert _is_loopback_host("openlibrary.org") is False
    assert _is_loopback_host("93.184.216.34") is False

    ready = threading.Event()

    def serve_once(server_sock: socket.socket) -> None:
        ready.set()
        conn, _ = server_sock.accept()
        with conn:
            conn.recv(1024)
            conn.sendall(
                b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok"
            )

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.bind(("127.0.0.1", 0))
        server.listen(2)
        port = server.getsockname()[1]
        worker = threading.Thread(target=serve_once, args=(server,), daemon=True)
        worker.start()
        ready.wait(timeout=2)
        response = httpx.get(f"http://127.0.0.1:{port}/health", timeout=2)
        worker.join(timeout=2)
        assert response.status_code == 200
        assert response.text == "ok"

        ready.clear()
        worker = threading.Thread(target=serve_once, args=(server,), daemon=True)
        worker.start()
        ready.wait(timeout=2)
        with socket.create_connection(("localhost", port), timeout=2) as conn:
            conn.sendall(b"GET / HTTP/1.1\r\nHost: localhost\r\n\r\n")
            assert b"200 OK" in conn.recv(1024)
        worker.join(timeout=2)

    with respx.mock:
        respx.get(OPEN_LIBRARY_SEARCH).mock(
            return_value=httpx.Response(200, json={"docs": []})
        )
        mocked = httpx.get(OPEN_LIBRARY_SEARCH)
        assert mocked.status_code == 200
        assert mocked.json() == {"docs": []}

    monkeypatch.setattr(settings, "db", str(tmp_path / "asgi.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200


def test_monkeypatch_undo_preserves_autouse_guards_and_reverts_per_test_overrides(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, restore_production_kdf
) -> None:
    baseline_rate_sleep = covers._openlibrary_rate_sleep
    expected_db = str(tmp_path / "afterword.db")
    assert settings.db == expected_db
    assert settings.backup_dir == ""
    assert "AFTERWORD_DB" not in os.environ
    assert "AFTERWORD_BACKUP_DIR" not in os.environ
    assert settings.enable_background_loops is False
    assert profiles.PASSWORD_HASHER is FAST_PASSWORD_HASHER
    assert profiles.DUMMY_PASSWORD_HASH == FAST_DUMMY_PASSWORD_HASH
    assert api_tokens.TOKEN_HASH_ITERATIONS == FAST_TOKEN_HASH_ITERATIONS
    assert baseline_rate_sleep is not asyncio.sleep

    recorded_delays: list[float] = []

    async def fake_sleep(delay: float) -> None:
        recorded_delays.append(delay)

    custom_db = str(tmp_path / "custom.db")
    custom_backup_dir = str(tmp_path / "custom-backups")
    monkeypatch.setattr(settings, "db", custom_db)
    monkeypatch.setattr(settings, "backup_dir", custom_backup_dir)
    monkeypatch.setenv("AFTERWORD_DB", custom_db)
    monkeypatch.setenv("AFTERWORD_BACKUP_DIR", custom_backup_dir)
    monkeypatch.setattr(settings, "enable_background_loops", True)
    restore_production_kdf()
    monkeypatch.setattr(covers, "_openlibrary_rate_sleep", fake_sleep)

    assert settings.db == custom_db
    assert settings.backup_dir == custom_backup_dir
    assert os.environ["AFTERWORD_DB"] == custom_db
    assert os.environ["AFTERWORD_BACKUP_DIR"] == custom_backup_dir
    assert settings.enable_background_loops is True
    assert profiles.PASSWORD_HASHER is PRODUCTION_PASSWORD_HASHER
    assert profiles.DUMMY_PASSWORD_HASH == PRODUCTION_DUMMY_PASSWORD_HASH
    assert api_tokens.TOKEN_HASH_ITERATIONS == PRODUCTION_TOKEN_HASH_ITERATIONS
    assert covers._openlibrary_rate_sleep is fake_sleep

    monkeypatch.undo()

    # All five autouse guards stay active and per-test overrides revert to fixture baselines.
    assert settings.db == expected_db
    assert settings.backup_dir == ""
    assert "AFTERWORD_DB" not in os.environ
    assert "AFTERWORD_BACKUP_DIR" not in os.environ
    assert settings.enable_background_loops is False
    assert profiles.PASSWORD_HASHER is FAST_PASSWORD_HASHER
    assert profiles.DUMMY_PASSWORD_HASH == FAST_DUMMY_PASSWORD_HASH
    assert api_tokens.TOKEN_HASH_ITERATIONS == FAST_TOKEN_HASH_ITERATIONS
    assert covers._openlibrary_rate_sleep is baseline_rate_sleep

    started = time.monotonic()
    asyncio.run(covers._openlibrary_rate_sleep(5.0))
    assert recorded_delays == []
    with pytest.raises(ExternalSocketBlockedError, match="93.184.216.34:443"):
        socket.create_connection(("93.184.216.34", 443), timeout=5)
    with pytest.raises(ExternalSocketBlockedError, match="openlibrary.org:443"):
        httpx.get(OPEN_LIBRARY_SEARCH, timeout=5)
    assert time.monotonic() - started < 1.0


@pytest.mark.production_kdf
def test_monkeypatch_undo_preserves_production_kdf_marker_and_other_guards(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    baseline_rate_sleep = covers._openlibrary_rate_sleep
    monkeypatch.setattr(settings, "enable_background_loops", True)
    monkeypatch.setattr(api_tokens, "TOKEN_HASH_ITERATIONS", 123)

    monkeypatch.undo()

    assert settings.enable_background_loops is False
    assert profiles.PASSWORD_HASHER is PRODUCTION_PASSWORD_HASHER
    assert profiles.DUMMY_PASSWORD_HASH == PRODUCTION_DUMMY_PASSWORD_HASH
    assert api_tokens.TOKEN_HASH_ITERATIONS == PRODUCTION_TOKEN_HASH_ITERATIONS
    assert covers._openlibrary_rate_sleep is baseline_rate_sleep
    with pytest.raises(ExternalSocketBlockedError, match="93.184.216.34:443"):
        socket.create_connection(("93.184.216.34", 443), timeout=5)


def test_pytester_unmocked_external_call_fails_active_test_immediately(
    pytester: pytest.Pytester,
) -> None:
    conftest_source = Path(__file__).with_name("conftest.py").read_text()
    pytester.makeconftest(conftest_source)
    pytester.makepyfile(
        test_unmocked="""
        import socket
        import httpx

        def test_unmocked_httpx_fails_immediately():
            httpx.get("https://openlibrary.org/search.json", timeout=5)

        def test_unmocked_socket_fails_immediately():
            socket.create_connection(("93.184.216.34", 443), timeout=5)
        """
    )

    started = time.monotonic()
    result = pytester.runpytest_inprocess("-q")
    elapsed = time.monotonic() - started

    result.assert_outcomes(failed=2)
    result.stdout.fnmatch_lines(
        [
            "*Blocked unmocked non-loopback network connection to openlibrary.org:443*",
            "*Blocked unmocked non-loopback network connection to 93.184.216.34:443*",
        ]
    )
    assert elapsed < 2.0


def test_database_isolation_provides_writable_tmp_path_and_preserves_settings_defaults(
    tmp_path: Path,
) -> None:
    expected_db = tmp_path / "afterword.db"
    assert settings.db == str(expected_db)
    assert settings.backup_dir == ""
    assert "AFTERWORD_DB" not in os.environ
    assert "AFTERWORD_BACKUP_DIR" not in os.environ
    assert Settings().db == "/data/afterword.db"
    assert Settings().backup_dir == ""

    initialize(seed_demo=False)
    assert expected_db.is_file()
    with connect() as con:
        assert con.execute("SELECT COUNT(*) FROM reads").fetchone()[0] == 0


def test_pytester_direct_settings_db_mutation_does_not_leak_between_tests(
    pytester: pytest.Pytester,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AFTERWORD_DB", "/nonexistent/host/afterword.db")
    monkeypatch.setenv("AFTERWORD_BACKUP_DIR", "/nonexistent/host/backups")

    conftest_source = Path(__file__).with_name("conftest.py").read_text()
    pytester.makeconftest(conftest_source)
    pytester.makepyfile(
        test_db_isolation="""
        import os

        from afterword_engine.config import Settings, settings
        from afterword_engine.database import connect, initialize, transaction

        def test_first_mutates_settings_directly(tmp_path):
            assert settings.db == str(tmp_path / "afterword.db")
            assert settings.backup_dir == ""
            assert "AFTERWORD_DB" not in os.environ
            assert "AFTERWORD_BACKUP_DIR" not in os.environ
            assert Settings().db == "/data/afterword.db"
            assert Settings().backup_dir == ""

            settings.db = str(tmp_path / "leaked.db")
            settings.backup_dir = str(tmp_path / "leaked-backups")
            initialize(seed_demo=False)
            with transaction() as con:
                con.execute(
                    "INSERT INTO reads(title,author,source) VALUES('Leaked','Author','test')"
                )

        def test_second_starts_with_clean_isolated_db(tmp_path):
            assert settings.db == str(tmp_path / "afterword.db")
            assert "leaked.db" not in settings.db
            assert settings.backup_dir == ""
            assert "AFTERWORD_DB" not in os.environ
            assert "AFTERWORD_BACKUP_DIR" not in os.environ
            assert Settings().db == "/data/afterword.db"
            assert Settings().backup_dir == ""

            initialize(seed_demo=False)
            with connect() as con:
                assert con.execute("SELECT COUNT(*) FROM reads").fetchone()[0] == 0
        """
    )

    result = pytester.runpytest_inprocess("-q")
    result.assert_outcomes(passed=2)


def test_container_and_uvicorn_graceful_shutdown_budgets_are_aligned() -> None:
    import json
    import yaml

    repo_root = Path(__file__).resolve().parents[2]
    compose_data = yaml.safe_load((repo_root / "compose.yaml").read_text(encoding="utf-8"))
    engine_service = compose_data["services"]["engine"]
    stop_grace_period = int(engine_service["stop_grace_period"].removesuffix("s"))

    dockerfile_text = (repo_root / "engine" / "Dockerfile").read_text(encoding="utf-8")
    cmd_lines = [
        line.strip()
        for line in dockerfile_text.splitlines()
        if line.strip().startswith("CMD ")
    ]
    assert cmd_lines == [
        'CMD ["uvicorn", "afterword_engine.main:app", "--host", "0.0.0.0", "--port", "8000", "--timeout-graceful-shutdown", "25"]'
    ]
    uvicorn_args = json.loads(cmd_lines[0].removeprefix("CMD "))
    uvicorn_timeout = int(uvicorn_args[uvicorn_args.index("--timeout-graceful-shutdown") + 1])
    assert main_module.LIFESPAN_SHUTDOWN_TIMEOUT_SECONDS == 20.0
    # Uvicorn drains/cancels requests first, then separately awaits app lifespan shutdown.
    # Keep ten seconds beyond both windows before Compose sends SIGKILL.
    required_grace_period = (
        uvicorn_timeout + main_module.LIFESPAN_SHUTDOWN_TIMEOUT_SECONDS + 10
    )
    assert stop_grace_period >= required_grace_period


def test_lifespan_drains_loops_concurrently_and_cancels_stragglers_after_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "db", str(tmp_path / "concurrent-drain.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.setattr(settings, "enable_background_loops", True)
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)

    loop_names = (
        "worker_loop",
        "source_scheduler_loop",
        "digest_scheduler_loop",
        "goodreads_rss_scheduler_loop",
        "backup_scheduler_loop",
    )
    drained: list[str] = []

    async def slow_worker(_handler, stop: asyncio.Event) -> None:
        await stop.wait()
        await asyncio.sleep(0.15)
        drained.append("worker_loop")

    def make_slow_scheduler(name: str):
        async def _scheduler(stop: asyncio.Event) -> None:
            await stop.wait()
            await asyncio.sleep(0.15)
            drained.append(name)

        return _scheduler

    monkeypatch.setattr(main_module, "worker_loop", slow_worker)
    for name in loop_names[1:]:
        monkeypatch.setattr(main_module, name, make_slow_scheduler(name))

    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200
        shutdown_started = time.monotonic()
    elapsed = time.monotonic() - shutdown_started
    assert set(drained) == set(loop_names)
    # Sequential awaits would take >= 0.75s (5 * 0.15s); concurrent drain takes ~0.15s.
    assert elapsed < 0.55

    # Now verify stragglers remaining after LIFESPAN_SHUTDOWN_TIMEOUT_SECONDS are cancelled and awaited.
    monkeypatch.setattr(main_module, "LIFESPAN_SHUTDOWN_TIMEOUT_SECONDS", 0.08)
    cancelled_loops: list[str] = []

    async def hung_worker(_handler, _stop: asyncio.Event) -> None:
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled_loops.append("worker_loop")
            raise

    async def hung_backup_scheduler(_stop: asyncio.Event) -> None:
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled_loops.append("backup_scheduler_loop")
            raise

    def make_fast_scheduler(name: str):
        async def _scheduler(stop: asyncio.Event) -> None:
            await stop.wait()

        return _scheduler

    monkeypatch.setattr(main_module, "worker_loop", hung_worker)
    monkeypatch.setattr(main_module, "backup_scheduler_loop", hung_backup_scheduler)
    for name in (
        "source_scheduler_loop",
        "digest_scheduler_loop",
        "goodreads_rss_scheduler_loop",
    ):
        monkeypatch.setattr(main_module, name, make_fast_scheduler(name))

    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200
        timeout_started = time.monotonic()
    timeout_elapsed = time.monotonic() - timeout_started
    assert set(cancelled_loops) == {"worker_loop", "backup_scheduler_loop"}
    assert timeout_elapsed < 0.6


@pytest.mark.production_kdf  # The Uvicorn subprocess verifies the token with production settings.
def test_uvicorn_sigterm_during_active_score_exits_zero_and_requeues_without_touching_foreign_lease(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os
    import signal
    import subprocess
    import sys
    import uuid
    from datetime import UTC, datetime

    db_path = tmp_path / "sigterm-engine.db"
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()

    monkeypatch.setattr(settings, "db", str(db_path))
    monkeypatch.setattr(settings, "backup_dir", str(backup_dir))
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)

    profiles.initialize_auth()
    owner_cred = f"cred-{uuid.uuid4().hex}"
    profiles.create_first_admin("owner", owner_cred)
    api_token = profiles.create_profile_api_token(
        "legacy", "SIGTERM token", scope="read_write"
    )["token"]

    embed_request_started = threading.Event()
    release_embed_server = threading.Event()

    def slow_ollama_server(server_sock: socket.socket) -> None:
        server_sock.settimeout(12.0)
        while not release_embed_server.is_set():
            try:
                conn, _ = server_sock.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            with conn:
                try:
                    conn.recv(4096)
                except OSError:
                    continue
                embed_request_started.set()
                release_embed_server.wait(timeout=12.0)

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as mock_ollama:
        mock_ollama.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        mock_ollama.bind(("127.0.0.1", 0))
        mock_ollama.listen(4)
        ollama_port = mock_ollama.getsockname()[1]

        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind(("127.0.0.1", 0))
            uvicorn_port = probe.getsockname()[1]

        ollama_thread = threading.Thread(
            target=slow_ollama_server, args=(mock_ollama,), daemon=True
        )
        ollama_thread.start()

        fresh_now = datetime.now(UTC).isoformat()
        foreign_job_id = str(uuid.uuid4())
        from afterword_engine.ingestion import METADATA_NORMALIZATION_VERSION

        with profile_scope("legacy"):
            initialize(seed_demo=False)
            with transaction() as con:
                source_id = con.execute(
                    "SELECT id FROM sources WHERE url='builtin://upcoming'"
                ).fetchone()[0]
                con.execute(
                    "INSERT INTO reads(title,author,rating,source) VALUES('Dune','Frank Herbert',5,'test')"
                )
                cid = con.execute(
                    "INSERT INTO candidates("
                    "title,author,description,cover_url,source_url,source_id,"
                    "release_date,date_kind,genres,status,normalized_key"
                    ") VALUES(?,?,?,?,?,?,?,?,?,'new','hyperion-dan-simmons')",
                    (
                        "Hyperion",
                        "Dan Simmons",
                        "Seven pilgrims travel to the Time Tombs on Hyperion.",
                        "https://covers.openlibrary.org/b/id/12345-L.jpg",
                        "https://example.com/hyperion",
                        source_id,
                        "1989-05-01",
                        "day",
                        '["Science Fiction"]',
                    ),
                ).lastrowid
                con.execute(
                    "UPDATE candidate_quality "
                    "SET quality_status='accepted',quality_score=0.9,"
                    "audit_version=?,metadata_version=?,metadata_checked_at=? "
                    "WHERE candidate_id=?",
                    (QUALITY_VERSION, METADATA_NORMALIZATION_VERSION, fresh_now, cid),
                )
                # Pre-insert an unowned running job from another healthy worker; neither startup
                # nor SIGTERM shutdown may reclaim it before its 300-second lease expires.
                con.execute(
                    "INSERT INTO jobs(id,kind,status,started_at,heartbeat_at,lease_token,attempts) "
                    "VALUES(?,?,?,?,?,?,?)",
                    (
                        foreign_job_id,
                        "rebuild_embeddings",
                        "running",
                        fresh_now,
                        fresh_now,
                        "foreign-worker-lease",
                        1,
                    ),
                )

            assert main_module.candidate_metadata_refresh_remaining() == 0
            assert main_module.read_metadata_refresh_remaining() == 0
            assert main_module.read_work_identities_refresh_remaining() == 0
            assert main_module._has_due_quality_recovery() is False

        env = os.environ.copy()
        env.update(
            {
                "AFTERWORD_DB": str(db_path),
                "AFTERWORD_BACKUP_DIR": str(backup_dir),
                "AFTERWORD_BACKUP_INTERVAL_HOURS": "0",
                "AFTERWORD_SOURCE_SYNC_INTERVAL_HOURS": "0",
                "AFTERWORD_ENABLE_BACKGROUND_LOOPS": "true",
                "AFTERWORD_EMBEDDING_BACKEND": "ollama",
                "AFTERWORD_EMBEDDING_MODEL": "slow-test-embed",
                "AFTERWORD_EMBEDDING_URL": f"http://127.0.0.1:{ollama_port}",
                "AFTERWORD_EMBEDDING_ALLOWED_HOSTS": "127.0.0.1",
            }
        )
        env.pop("AFTERWORD_SECRET_KEY", None)

        subprocess_bootstrap = (
            "import signal, sys, uvicorn\n"
            "sys.path.insert(0, \"tests\")\n"
            "import pytest, conftest\n"
            "import afterword_engine.main as m\n"
            "async def _noop_meta(*a, **k): return 0\n"
            "async def _noop_reads(*a, **k): return {'matched': 0, 'updated': 0, 'remaining': 0}\n"
            "m.refresh_missing_candidate_metadata = _noop_meta\n"
            "m.candidate_metadata_refresh_remaining = lambda *a, **k: 0\n"
            "m.refresh_read_work_identities = _noop_reads\n"
            "m.refresh_read_metadata = _noop_reads\n"
            "_mp = pytest.MonkeyPatch()\n"
            "conftest.install_non_loopback_socket_guard(_mp)\n"
            "signal.signal(signal.SIGTERM, lambda *_: None)\n"
            "sys.exit(uvicorn.main())\n"
        )
        engine_dir = Path(__file__).resolve().parents[1]
        proc = subprocess.Popen(
            [
                sys.executable,
                "-c",
                subprocess_bootstrap,
                "afterword_engine.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(uvicorn_port),
                "--timeout-graceful-shutdown",
                "25",
            ],
            cwd=str(engine_dir),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        try:
            health_deadline = time.monotonic() + 10.0
            healthy = False
            while time.monotonic() < health_deadline:
                if proc.poll() is not None:
                    break
                try:
                    resp = httpx.get(
                        f"http://127.0.0.1:{uvicorn_port}/api/health", timeout=0.5
                    )
                    if resp.status_code == 200:
                        healthy = True
                        break
                except httpx.HTTPError:
                    time.sleep(0.1)
            if not healthy:
                # Stop the server first: reading a live process's stdout never returns.
                proc.kill()
                output = proc.communicate(timeout=5.0)[0]
                pytest.fail(f"Uvicorn failed to start:\n{output}")

            score_resp = httpx.post(
                f"http://127.0.0.1:{uvicorn_port}/api/v1/score",
                headers={"Authorization": f"Bearer {api_token}"},
                timeout=5.0,
            )
            assert score_resp.status_code == 200
            score_job_id = score_resp.json()["job_id"]

            if not embed_request_started.wait(timeout=5.0):
                proc.send_signal(signal.SIGTERM)
                try:
                    proc.wait(timeout=5.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5.0)
                output = proc.stdout.read() if proc.stdout else ""
                pytest.fail(
                    f"Active score job never reached mock embedding endpoint:\n{output}"
                )

            sigterm_sent_at = time.monotonic()
            proc.send_signal(signal.SIGTERM)
            exit_code = proc.wait(timeout=10.0)
            shutdown_elapsed = time.monotonic() - sigterm_sent_at
            output = proc.stdout.read() if proc.stdout else ""
            assert exit_code == 0, f"Expected exit code 0 on SIGTERM, got {exit_code}:\n{output}"
            assert shutdown_elapsed < 10.0
        finally:
            release_embed_server.set()
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5.0)
            ollama_thread.join(timeout=2.0)

    with profile_scope("legacy"), connect() as con:
        score_row = con.execute(
            "SELECT status,lease_token,heartbeat_at,started_at,attempts FROM jobs WHERE id=?",
            (score_job_id,),
        ).fetchone()
        foreign_row = con.execute(
            "SELECT status,lease_token,attempts FROM jobs WHERE id=?",
            (foreign_job_id,),
        ).fetchone()
        failed_jobs = con.execute(
            "SELECT kind,error FROM jobs WHERE status='failed'"
        ).fetchall()

    assert not failed_jobs, [dict(item) for item in failed_jobs]

    assert score_row["status"] == "queued"
    assert score_row["lease_token"] is None
    assert score_row["heartbeat_at"] is None
    assert score_row["started_at"] is None
    assert score_row["attempts"] == 0

    assert foreign_row["status"] == "running"
    assert foreign_row["lease_token"] == "foreign-worker-lease"
    assert foreign_row["attempts"] == 1

    # Post-restart v1 deduplicated routes return a runnable queued job rather than a dead running job.
    with TestClient(app) as client:
        auth_headers = {"Authorization": f"Bearer {api_token}"}
        post_restart_score = client.post("/api/v1/score", headers=auth_headers)
        assert post_restart_score.status_code == 200
        assert post_restart_score.json()["job_id"] == score_job_id
        job_detail = client.get(f"/api/v1/jobs/{score_job_id}", headers=auth_headers)
        assert job_detail.status_code == 200
        assert job_detail.json()["status"] == "queued"

        post_restart_sync = client.post("/api/v1/sync", headers=auth_headers)
        assert post_restart_sync.status_code == 200
        sync_id = post_restart_sync.json()["job_id"]
        sync_detail = client.get(f"/api/v1/jobs/{sync_id}", headers=auth_headers)
        assert sync_detail.status_code == 200
        assert sync_detail.json()["status"] == "queued"


def test_lifespan_recovers_expired_running_jobs_and_preserves_live_claims_on_startup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json
    from datetime import UTC, datetime, timedelta

    from afterword_engine.jobs import (
        JOB_LEASE_SECONDS,
        JOB_MAX_ATTEMPTS,
        QUALITY_RECOVERY_MANUAL_KEY,
    )

    monkeypatch.setattr(settings, "db", str(tmp_path / "startup-recovery.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)

    profiles.initialize_auth()
    profiles.create_first_admin("owner", "owner-password-with-enough-length")
    alice = profiles.create_account("alice", "alice-password-with-enough-length")

    fresh_now = datetime.now(UTC).isoformat()
    expired_at = (
        datetime.now(UTC) - timedelta(seconds=JOB_LEASE_SECONDS + 30)
    ).isoformat()

    with profile_scope("legacy"):
        initialize(seed_demo=False)
        with transaction() as con:
            con.execute(
                "INSERT INTO settings(key,value) VALUES(?,?)",
                (QUALITY_RECOVERY_MANUAL_KEY, "1"),
            )
            # Expired running job past JOB_LEASE_SECONDS -> should requeue, keeping attempts.
            con.execute(
                "INSERT INTO jobs(id,kind,status,started_at,heartbeat_at,lease_token,attempts,created_at) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (
                    "legacy-expired-sync",
                    "sync",
                    "running",
                    expired_at,
                    expired_at,
                    "dead-worker-1",
                    2,
                    "2026-12-01 00:00:01",
                ),
            )
            # Live running job with a fresh lease -> must remain untouched on startup.
            con.execute(
                "INSERT INTO jobs(id,kind,status,started_at,heartbeat_at,lease_token,attempts,created_at) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (
                    "legacy-live-sync",
                    "sync",
                    "running",
                    fresh_now,
                    fresh_now,
                    "live-worker-legacy",
                    1,
                    "2026-12-01 00:00:02",
                ),
            )
            # Exhausted expired candidate_quality_recovery job -> should fail and clear QUALITY_RECOVERY_MANUAL_KEY.
            con.execute(
                "INSERT INTO jobs(id,kind,status,started_at,heartbeat_at,lease_token,attempts,created_at) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (
                    "legacy-exhausted-recovery",
                    "candidate_quality_recovery",
                    "running",
                    expired_at,
                    expired_at,
                    "dead-worker-2",
                    JOB_MAX_ATTEMPTS,
                    "2026-12-01 00:00:03",
                ),
            )
            # Expired running rebuild_embeddings & score jobs covered by a queued rebuild_embeddings job -> coalesce.
            con.execute(
                "INSERT INTO jobs(id,kind,status,started_at,heartbeat_at,lease_token,attempts,created_at) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (
                    "legacy-running-rebuild",
                    "rebuild_embeddings",
                    "running",
                    expired_at,
                    expired_at,
                    "dead-worker-3",
                    1,
                    "2026-12-01 00:00:04",
                ),
            )
            con.execute(
                "INSERT INTO jobs(id,kind,status,started_at,heartbeat_at,lease_token,attempts,created_at) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (
                    "legacy-running-score",
                    "score",
                    "running",
                    expired_at,
                    expired_at,
                    "dead-worker-4",
                    1,
                    "2026-12-01 00:00:05",
                ),
            )
            con.execute(
                "INSERT INTO jobs(id,kind,status,started_at,heartbeat_at,lease_token,attempts,created_at) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (
                    "legacy-queued-rebuild",
                    "rebuild_embeddings",
                    "queued",
                    None,
                    None,
                    None,
                    0,
                    "2026-12-01 00:00:06",
                ),
            )

    with profile_scope(alice["profile_id"]):
        initialize(seed_demo=False)
        with transaction() as con:
            # Expired running job on secondary account profile -> should requeue on startup.
            con.execute(
                "INSERT INTO jobs(id,kind,status,started_at,heartbeat_at,lease_token,attempts,created_at) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (
                    "alice-expired-score",
                    "score",
                    "running",
                    expired_at,
                    expired_at,
                    "dead-worker-alice",
                    1,
                    "2026-12-01 00:00:01",
                ),
            )
            # Live running job on secondary account profile -> must remain untouched on startup.
            con.execute(
                "INSERT INTO jobs(id,kind,status,started_at,heartbeat_at,lease_token,attempts,created_at) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (
                    "alice-live-sync",
                    "sync",
                    "running",
                    fresh_now,
                    fresh_now,
                    "live-worker-alice",
                    1,
                    "2026-12-01 00:00:02",
                ),
            )

    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200

        with profile_scope("legacy"), connect() as con:
            sync_row = con.execute(
                "SELECT status,started_at,heartbeat_at,lease_token,attempts FROM jobs WHERE id=?",
                ("legacy-expired-sync",),
            ).fetchone()
            live_sync_row = con.execute(
                "SELECT status,started_at,heartbeat_at,lease_token,attempts FROM jobs WHERE id=?",
                ("legacy-live-sync",),
            ).fetchone()
            exhausted_row = con.execute(
                "SELECT status,error,finished_at,heartbeat_at,lease_token,attempts FROM jobs WHERE id=?",
                ("legacy-exhausted-recovery",),
            ).fetchone()
            manual_flag = con.execute(
                "SELECT value FROM settings WHERE key=?",
                (QUALITY_RECOVERY_MANUAL_KEY,),
            ).fetchone()
            rebuild_row = con.execute(
                "SELECT status,progress,result,error,finished_at,heartbeat_at,lease_token FROM jobs WHERE id=?",
                ("legacy-running-rebuild",),
            ).fetchone()
            score_row = con.execute(
                "SELECT status,progress,result,error,finished_at,heartbeat_at,lease_token FROM jobs WHERE id=?",
                ("legacy-running-score",),
            ).fetchone()
            queued_rebuild_row = con.execute(
                "SELECT status FROM jobs WHERE id=?",
                ("legacy-queued-rebuild",),
            ).fetchone()

        assert sync_row["status"] == "queued"
        assert sync_row["started_at"] is None
        assert sync_row["heartbeat_at"] is None
        assert sync_row["lease_token"] is None
        assert sync_row["attempts"] == 2

        assert live_sync_row["status"] == "running"
        assert live_sync_row["started_at"] == fresh_now
        assert live_sync_row["heartbeat_at"] == fresh_now
        assert live_sync_row["lease_token"] == "live-worker-legacy"
        assert live_sync_row["attempts"] == 1

        assert exhausted_row["status"] == "failed"
        assert exhausted_row["error"] == "Job lease expired after maximum attempts"
        assert exhausted_row["finished_at"] is not None
        assert exhausted_row["heartbeat_at"] is None
        assert exhausted_row["lease_token"] is None
        assert exhausted_row["attempts"] == JOB_MAX_ATTEMPTS
        assert manual_flag["value"] == ""

        assert rebuild_row["status"] == "complete"
        assert rebuild_row["progress"] == 1
        assert rebuild_row["error"] is None
        assert rebuild_row["finished_at"] is not None
        assert rebuild_row["heartbeat_at"] is None
        assert rebuild_row["lease_token"] is None
        assert json.loads(rebuild_row["result"]) == {
            "embeddings": 0,
            "scored": 0,
            "skipped": "superseded_by_queued_job",
            "followup_job_id": "legacy-queued-rebuild",
        }

        assert score_row["status"] == "complete"
        assert score_row["progress"] == 1
        assert score_row["error"] is None
        assert score_row["finished_at"] is not None
        assert score_row["heartbeat_at"] is None
        assert score_row["lease_token"] is None
        assert json.loads(score_row["result"]) == {
            "scored": 0,
            "digest_job_id": None,
            "skipped": "superseded_by_queued_job",
            "followup_job_id": "legacy-queued-rebuild",
        }

        assert queued_rebuild_row["status"] == "queued"

        with profile_scope(alice["profile_id"]), connect() as con:
            alice_row = con.execute(
                "SELECT status,started_at,heartbeat_at,lease_token,attempts FROM jobs WHERE id=?",
                ("alice-expired-score",),
            ).fetchone()
            alice_live_row = con.execute(
                "SELECT status,started_at,heartbeat_at,lease_token,attempts FROM jobs WHERE id=?",
                ("alice-live-sync",),
            ).fetchone()

        assert alice_row["status"] == "queued"
        assert alice_row["started_at"] is None
        assert alice_row["heartbeat_at"] is None
        assert alice_row["lease_token"] is None
        assert alice_row["attempts"] == 1

        assert alice_live_row["status"] == "running"
        assert alice_live_row["started_at"] == fresh_now
        assert alice_live_row["heartbeat_at"] == fresh_now
        assert alice_live_row["lease_token"] == "live-worker-alice"
        assert alice_live_row["attempts"] == 1


def test_lifespan_isolates_profile_error_during_orphaned_job_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import UTC, datetime, timedelta

    from afterword_engine.jobs import JOB_LEASE_SECONDS
    from afterword_engine.tenancy import current_profile_id

    monkeypatch.setattr(settings, "db", str(tmp_path / "startup-recovery-error.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)

    profiles.initialize_auth()
    profiles.create_first_admin("owner", "owner-password-with-enough-length")
    alice = profiles.create_account("alice", "alice-password-with-enough-length")

    expired_at = (
        datetime.now(UTC) - timedelta(seconds=JOB_LEASE_SECONDS + 30)
    ).isoformat()
    for pid, job_id in (("legacy", "legacy-stuck"), (alice["profile_id"], "alice-stuck")):
        with profile_scope(pid):
            initialize(seed_demo=False)
            with transaction() as con:
                con.execute(
                    "INSERT INTO jobs(id,kind,status,started_at,heartbeat_at,lease_token,attempts) "
                    "VALUES(?,?,?,?,?,?,?)",
                    (job_id, "sync", "running", expired_at, expired_at, f"lease-{pid}", 1),
                )

    original_recover = main_module.recover_orphaned_running_jobs

    def flaky_recover() -> int:
        if current_profile_id() == "legacy":
            raise RuntimeError("simulated recovery failure")
        return original_recover()

    monkeypatch.setattr(main_module, "recover_orphaned_running_jobs", flaky_recover)

    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200

    with profile_scope("legacy"), connect() as con:
        legacy_row = con.execute(
            "SELECT status FROM jobs WHERE id=?", ("legacy-stuck",)
        ).fetchone()
    with profile_scope(alice["profile_id"]), connect() as con:
        alice_row = con.execute(
            "SELECT status,lease_token FROM jobs WHERE id=?", ("alice-stuck",)
        ).fetchone()

    assert legacy_row["status"] == "running"
    assert alice_row["status"] == "queued"
    assert alice_row["lease_token"] is None


def test_background_loop_runtime_crash_logs_immediately_and_fails_health_with_503(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(settings, "db", str(tmp_path / "loop-crash.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.setattr(settings, "enable_background_loops", True)
    monkeypatch.setattr(settings, "service_secret", f"health-probe-{os.urandom(8).hex()}")
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)

    worker_crashed = threading.Event()
    drained: list[str] = []

    async def crashing_worker_loop(_handler, _stop: asyncio.Event) -> None:
        try:
            await asyncio.sleep(0)
            raise RuntimeError("internal-worker-crash-marker")
        finally:
            worker_crashed.set()

    def make_healthy_scheduler(name: str):
        async def _scheduler(stop: asyncio.Event) -> None:
            await stop.wait()
            drained.append(name)

        return _scheduler

    monkeypatch.setattr(main_module, "worker_loop", crashing_worker_loop)
    scheduler_names = (
        "source_scheduler_loop",
        "digest_scheduler_loop",
        "goodreads_rss_scheduler_loop",
        "backup_scheduler_loop",
    )
    for name in scheduler_names:
        monkeypatch.setattr(main_module, name, make_healthy_scheduler(name))

    with caplog.at_level(logging.ERROR, logger="afterword_engine.main"):
        with TestClient(app) as client:
            assert worker_crashed.wait(timeout=2.0)

            deadline = time.monotonic() + 2.0
            health = client.get("/api/health")
            while health.status_code != 503 and time.monotonic() < deadline:
                time.sleep(0.01)
                health = client.get("/api/health")

            assert health.status_code == 503
            assert health.json() == {
                "ok": False,
                "detail": "One or more background loops stopped unexpectedly.",
                "failed_loops": ["worker_loop"],
            }
            assert "internal-worker-crash-marker" not in health.text
            assert "RuntimeError" not in health.text
            assert "Traceback" not in health.text

            assert app.state.background_loop_liveness == {
                "worker_loop": "failed",
                "source_scheduler_loop": "running",
                "digest_scheduler_loop": "running",
                "goodreads_rss_scheduler_loop": "running",
                "backup_scheduler_loop": "running",
            }

            crash_records_before_shutdown = [
                record
                for record in caplog.records
                if record.levelno == logging.ERROR and "worker_loop" in record.getMessage()
            ]
            assert len(crash_records_before_shutdown) == 1
            assert crash_records_before_shutdown[0].exc_info is not None
            assert isinstance(crash_records_before_shutdown[0].exc_info[1], RuntimeError)
            assert "internal-worker-crash-marker" in str(
                crash_records_before_shutdown[0].exc_info[1]
            )

            shutdown_started = time.monotonic()

        shutdown_elapsed = time.monotonic() - shutdown_started
        assert shutdown_elapsed < main_module.LIFESPAN_SHUTDOWN_TIMEOUT_SECONDS
        assert set(drained) == set(scheduler_names)

        crash_records_after_shutdown = [
            record
            for record in caplog.records
            if record.levelno == logging.ERROR and "worker_loop" in record.getMessage()
        ]
        assert len(crash_records_after_shutdown) == 1

    # Teardown clears app.state so probes outside lifespan and subsequent restarts stay isolated.
    assert app.state.background_loop_liveness == {}
    direct_health = TestClient(app).get("/api/health")
    assert direct_health.status_code == 200
    assert direct_health.json() == {"ok": True}

    async def healthy_worker_loop(_handler, stop: asyncio.Event) -> None:
        await stop.wait()

    monkeypatch.setattr(main_module, "worker_loop", healthy_worker_loop)
    caplog.clear()
    with caplog.at_level(logging.ERROR, logger="afterword_engine.main"):
        with TestClient(app) as client:
            healthy = client.get("/api/health")
            assert healthy.status_code == 200
            assert healthy.json() == {"ok": True}
    assert caplog.records == []
    assert app.state.background_loop_liveness == {}


def test_background_loop_unexpected_clean_exit_and_multiple_failures_report_sorted_503(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(settings, "db", str(tmp_path / "loop-multi-fail.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.setattr(settings, "enable_background_loops", True)
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)

    clean_exited = threading.Event()
    backup_crashed = threading.Event()

    async def healthy_worker_loop(_handler, stop: asyncio.Event) -> None:
        await stop.wait()

    async def early_return_source_scheduler(_stop: asyncio.Event) -> None:
        await asyncio.sleep(0)
        clean_exited.set()

    async def crashing_backup_scheduler(_stop: asyncio.Event) -> None:
        try:
            await asyncio.sleep(0)
            raise ValueError("internal-backup-failure-text")
        finally:
            backup_crashed.set()

    async def healthy_scheduler(stop: asyncio.Event) -> None:
        await stop.wait()

    monkeypatch.setattr(main_module, "worker_loop", healthy_worker_loop)
    monkeypatch.setattr(
        main_module, "source_scheduler_loop", early_return_source_scheduler
    )
    monkeypatch.setattr(main_module, "digest_scheduler_loop", healthy_scheduler)
    monkeypatch.setattr(main_module, "goodreads_rss_scheduler_loop", healthy_scheduler)
    monkeypatch.setattr(main_module, "backup_scheduler_loop", crashing_backup_scheduler)

    with caplog.at_level(logging.ERROR, logger="afterword_engine.main"):
        with TestClient(app) as client:
            assert clean_exited.wait(timeout=2.0)
            assert backup_crashed.wait(timeout=2.0)

            deadline = time.monotonic() + 2.0
            health = client.get("/api/health")
            while (
                health.status_code != 503
                or len(health.json().get("failed_loops", [])) < 2
            ) and time.monotonic() < deadline:
                time.sleep(0.01)
                health = client.get("/api/health")

            assert health.status_code == 503
            assert health.json() == {
                "ok": False,
                "detail": "One or more background loops stopped unexpectedly.",
                "failed_loops": ["backup_scheduler_loop", "source_scheduler_loop"],
            }
            assert "internal-backup-failure-text" not in health.text
            assert "ValueError" not in health.text

            error_messages = [
                record.getMessage()
                for record in caplog.records
                if record.levelno == logging.ERROR
            ]
            assert any("source_scheduler_loop" in msg for msg in error_messages)
            assert any("backup_scheduler_loop" in msg for msg in error_messages)

            clean_exit_records = [
                record
                for record in caplog.records
                if record.levelno == logging.ERROR
                and "source_scheduler_loop" in record.getMessage()
            ]
            assert len(clean_exit_records) == 1
            assert clean_exit_records[0].exc_info is None

            backup_crash_records = [
                record
                for record in caplog.records
                if record.levelno == logging.ERROR
                and "backup_scheduler_loop" in record.getMessage()
            ]
            assert len(backup_crash_records) == 1
            assert backup_crash_records[0].exc_info is not None
            assert isinstance(backup_crash_records[0].exc_info[1], ValueError)

    assert app.state.background_loop_liveness == {}

