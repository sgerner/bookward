import asyncio
from pathlib import Path
import socket

import httpx
import pytest
import respx

from afterword_engine.associations import (
    Association,
    AssociationCache,
    RateLimiter,
    persist_associations,
    run_association_provider,
)
from afterword_engine.association_sources.openlibrary import (
    OpenLibraryClient,
    OpenLibraryListProvider,
)
from afterword_engine.config import settings
from afterword_engine.database import initialize, row, transaction


@pytest.fixture()
def database(tmp_path: Path):
    settings.db = str(tmp_path / "test.db")
    initialize()
    return settings.db


def _openlibrary_provider_with_entries(entries, *, max_resolutions=75):
    class FixtureClient:
        async def get_json(self, path, params=None):
            if path == "/search.json":
                return {
                    "docs": [
                        {
                            "key": "OL1W",
                            "title": "Seed Book",
                            "author_name": ["Seed Author"],
                        }
                    ]
                }
            if path == "/works/OL1W/lists.json":
                return {
                    "entries": [
                        {
                            "url": "/people/reader/lists/OL2L",
                            "name": "Favorites",
                            "seed_count": 3,
                        }
                    ]
                }
            if path == "/people/reader/lists/OL2L/seeds.json":
                return {"entries": entries}
            raise AssertionError(f"unexpected Open Library path: {path}")

    provider = OpenLibraryListProvider(
        client=FixtureClient(), max_seeds=1, max_lists_per_seed=1,
        max_resolutions=max_resolutions,
    )
    reads = [{"id": 1, "title": "Seed Book", "author": "Seed Author", "rating": 5}]
    return provider, reads


@respx.mock
def test_open_library_list_graph_is_cached_and_excludes_read_seed(database, monkeypatch):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )
    search = respx.get("https://93.184.216.34/search.json").mock(
        return_value=httpx.Response(
            200,
            json={"docs": [{"key": "OL1W", "title": "Loved", "author_name": ["A Author"]}]},
        )
    )
    lists = respx.get("https://93.184.216.34/works/OL1W/lists.json").mock(
        return_value=httpx.Response(
            200,
            json={
                "entries": [
                    {
                        "url": "/people/reader/lists/OL2L",
                        "name": "Favorites",
                        "seed_count": 3,
                    }
                ]
            },
        )
    )
    seeds = respx.get("https://93.184.216.34/people/reader/lists/OL2L/seeds.json").mock(
        return_value=httpx.Response(
            200,
            json={
                "entries": [
                    {
                        "key": "/works/OL1W",
                        "title": "Loved",
                        "authors": [{"name": "A Author"}],
                    },
                    {
                        "key": "/works/OL3W",
                        "title": "New Recommendation",
                        "authors": [{"name": "B Author"}],
                    },
                ]
            },
        )
    )
    client = OpenLibraryClient(
        rate_limiter=RateLimiter(0), cache_ttl_seconds=3600, contact="reader@example.test"
    )
    provider = OpenLibraryListProvider(client=client, max_seeds=5, max_lists_per_seed=1)
    reads = [{"id": 1, "title": "Loved", "author": "A Author", "rating": 5, "isbn": "978-0000000001"}]

    first = asyncio.run(provider.collect(reads))
    second = asyncio.run(provider.collect(reads))

    assert [(item.title, item.author, item.external_id) for item in first] == [
        ("New Recommendation", "B Author", "/works/OL3W")
    ]
    assert [(item.title, item.author) for item in second] == [("New Recommendation", "B Author")]
    assert search.call_count == 1
    assert lists.call_count == 1
    assert seeds.call_count == 1
    assert "contact=reader@example.test" in search.calls[0].request.headers["user-agent"]
    assert seeds.calls[0].request.headers["host"] == "openlibrary.org"


@respx.mock
def test_open_library_missing_author_is_resolved_by_bounded_search(database, monkeypatch):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )
    search = respx.get("https://93.184.216.34/search.json").mock(
        side_effect=[
            httpx.Response(200, json={"docs": [{"key": "OL1W", "title": "Loved", "author_name": ["A Author"]}]}),
            httpx.Response(200, json={"docs": [{"key": "OL3W", "title": "New Recommendation", "author_name": ["B Author"]}]}),
        ]
    )
    respx.get("https://93.184.216.34/works/OL1W/lists.json").mock(
        return_value=httpx.Response(200, json={"entries": [{"url": "/people/r/lists/OL2L", "seed_count": 2}]})
    )
    respx.get("https://93.184.216.34/people/r/lists/OL2L/seeds.json").mock(
        return_value=httpx.Response(
            200,
            json={"entries": [{"key": "/works/OL3W", "title": "New Recommendation"}]},
        )
    )
    provider = OpenLibraryListProvider(
        client=OpenLibraryClient(rate_limiter=RateLimiter(0)), max_lists_per_seed=1, max_resolutions=1
    )
    result = asyncio.run(
        provider.collect([{"id": 1, "title": "Loved", "author": "A Author", "rating": 5, "isbn": "123"}])
    )
    assert len(result) == 1
    assert result[0].author == "B Author"
    assert search.call_count == 2


def test_openlibrary_association_keeps_same_title_with_different_known_author():
    provider, reads = _openlibrary_provider_with_entries(
        [
            {
                "key": "/works/OL3W",
                "title": "The Shared Title",
                "authors": [{"name": "Different Author"}],
            }
        ]
    )
    reads.append(
        {"id": 2, "title": "The Shared Title", "author": "Read Author", "rating": 1}
    )

    result = asyncio.run(provider.collect(reads))

    assert [(item.title, item.author) for item in result] == [
        ("The Shared Title", "Different Author")
    ]


def test_openlibrary_association_excludes_same_title_and_author():
    provider, reads = _openlibrary_provider_with_entries(
        [
            {
                "key": "/works/OL3W",
                "title": "The Shared Title",
                "authors": [{"name": "Read Author"}],
            }
        ]
    )
    reads.append(
        {"id": 2, "title": "The Shared Title", "author": "Read Author", "rating": 1}
    )

    assert asyncio.run(provider.collect(reads)) == []


def test_openlibrary_association_keeps_title_only_fallback_for_unknown_author():
    provider, reads = _openlibrary_provider_with_entries(
        [{"key": "/works/OL3W", "title": "The Shared Title"}],
        max_resolutions=0,
    )
    reads.append(
        {"id": 2, "title": "The Shared Title", "author": "Read Author", "rating": 1}
    )

    assert asyncio.run(provider.collect(reads)) == []


def test_persist_associations_is_evidence_only_and_idempotent(database):
    evidence = Association(
        provider="openlibrary_lists",
        seed_read_id=1,
        external_id="/works/OL3W",
        title="New Recommendation",
        author="B Author",
        source_url="https://openlibrary.org/works/OL3W",
        rank=2,
        metadata={"list_name": "Favorites"},
    )
    assert persist_associations([evidence]) == 1
    assert persist_associations([evidence]) == 1
    candidate = row("SELECT * FROM candidates WHERE normalized_key=?", ("new recommendation b author",))
    assert candidate is not None
    assert candidate["status"] == "new"
    assert candidate["score"] == 0
    source = row("SELECT enabled,kind FROM sources WHERE url='association://openlibrary_lists'")
    assert source == {"enabled": 0, "kind": "association"}
    assert row("SELECT COUNT(*) count FROM association_evidence") ["count"] == 1


def test_persist_association_copies_verified_isbn_to_candidate(database):
    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE url='builtin://upcoming'"
        ).fetchone()[0]
        con.execute(
            "INSERT INTO candidates(title,author,source_id,status,normalized_key) "
            "VALUES('ISBN Association','Writer',?,'new','isbn association writer')",
            (source_id,),
        )

    evidence = Association(
        provider="openlibrary_lists",
        seed_read_id=1,
        external_id="/works/OLISBNW",
        title="ISBN Association",
        author="Writer",
        isbn="978-0-306-40615-7",
    )
    assert persist_associations([evidence]) == 1
    assert row(
        "SELECT isbn13,isbn10 FROM candidates WHERE normalized_key=?",
        ("isbn association writer",),
    ) == {"isbn13": "9780306406157", "isbn10": ""}


def test_association_cache_is_bounded(database):
    cache = AssociationCache(max_entries=2)
    cache.put("test", "one", {"n": 1}, ttl_seconds=60)
    cache.put("test", "two", {"n": 2}, ttl_seconds=60)
    cache.put("test", "three", {"n": 3}, ttl_seconds=60)
    assert cache.get("test", "one") is None
    assert cache.get("test", "two") == {"n": 2}
    assert cache.get("test", "three") == {"n": 3}


def test_rate_limiter_serializes_waits_without_real_sleep():
    current = [0.0]
    delays = []

    async def sleeper(delay):
        delays.append(delay)
        current[0] += delay

    limiter = RateLimiter(1.0, clock=lambda: current[0], sleeper=sleeper)
    asyncio.run(limiter.wait())
    asyncio.run(limiter.wait())
    assert delays == [1.0]


def test_run_association_provider_records_failure(database):
    class BrokenProvider:
        provider = "broken"

        async def collect(self, _reads):
            raise RuntimeError("upstream unavailable")

    with pytest.raises(RuntimeError, match="upstream unavailable"):
        asyncio.run(run_association_provider(BrokenProvider(), []))
    failed = row("SELECT status,error FROM association_runs WHERE provider='broken'")
    assert failed["status"] == "failed"
    assert failed["error"] == "upstream unavailable"


@respx.mock
def test_provider_run_excludes_reads_outside_favorite_seed_subset(database, monkeypatch):
    monkeypatch.setattr(
        socket, "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )
    search = respx.get("https://93.184.216.34/search.json").mock(
        return_value=httpx.Response(200, json={"docs": [
            {"key": "OL1W", "title": "Loved", "author_name": ["A Author"]}
        ]})
    )
    respx.get("https://93.184.216.34/works/OL1W/lists.json").mock(
        return_value=httpx.Response(200, json={"entries": [
            {"url": "/people/r/lists/OL2L", "seed_count": 4}
        ]})
    )
    respx.get("https://93.184.216.34/people/r/lists/OL2L/seeds.json").mock(
        return_value=httpx.Response(200, json={"entries": [
            {"key": "/works/OL3W", "title": "Disliked", "authors": [{"name": "B Author"}]},
            {"key": "/works/OL4W", "title": "Unrated", "authors": [{"name": "C Author"}]},
            {"key": "/works/OL5W", "title": "New Book", "authors": [{"name": "D Author"}]},
        ]})
    )
    provider = OpenLibraryListProvider(
        client=OpenLibraryClient(rate_limiter=RateLimiter(0)), max_lists_per_seed=1
    )
    reads = [
        {"id": 1, "title": "Loved", "author": "A Author", "rating": 5},
        {"id": 2, "title": "Disliked", "author": "B Author", "rating": 1},
        {"id": 3, "title": "Unrated", "author": "C Author", "rating": None},
    ]
    result = asyncio.run(run_association_provider(provider, reads))
    assert result.seeds == 1
    assert result.edges == result.persisted == 1
    assert search.call_count == 1
    assert row("SELECT c.title FROM candidates c JOIN association_evidence e "
               "ON e.candidate_id=c.id WHERE e.provider='openlibrary_lists'") == {"title": "New Book"}
    assert row("SELECT COUNT(*) n FROM candidates WHERE title IN ('Disliked','Unrated')") == {"n": 0}


def test_provider_receives_reads_beyond_runner_seed_limit(database):
    reads = [{"id": i, "title": f"Book {i}", "author": f"Author {i}", "rating": 5}
             for i in range(1, 31)]

    class RecordingProvider:
        provider = "recording"

        async def collect(self, library):
            assert library == reads
            return []

    result = asyncio.run(run_association_provider(RecordingProvider(), reads, persist=False))
    assert result.seeds == 25
    assert result.edges == result.persisted == 0
    assert row("SELECT * FROM sources WHERE url='association://recording'") is None


def test_run_association_provider_persisted_health_transitions_and_preserves_last_scanned(database):
    class ToggleProvider:
        provider = "health_demo"

        def __init__(self):
            self.mode = "ok"

        async def collect(self, _reads):
            if self.mode == "ok":
                return [
                    Association(
                        provider=self.provider,
                        seed_read_id=1,
                        external_id="/works/OLHEALTH1",
                        title="Healthy Pick",
                        author="Author One",
                        source_url="https://openlibrary.org/works/OLHEALTH1",
                    )
                ]
            if self.mode == "empty":
                return []
            raise RuntimeError("HTTP 503 Service Unavailable")

    provider = ToggleProvider()

    first = asyncio.run(run_association_provider(provider, []))
    assert first.persisted == 1
    after_ok = row(
        "SELECT name,kind,enabled,lifecycle,last_status,last_scanned_at,last_attempted_at "
        "FROM sources WHERE url='association://health_demo'"
    )
    assert after_ok is not None
    assert after_ok["kind"] == "association"
    assert after_ok["enabled"] == 0
    assert after_ok["lifecycle"] == "permanent"
    assert after_ok["last_status"] == "ok:1"
    assert after_ok["last_scanned_at"]
    assert after_ok["last_attempted_at"]

    # Pin an older last_scanned_at to verify empty:0 and error:* preserve it.
    with transaction() as con:
        con.execute(
            "UPDATE sources SET last_scanned_at='2026-01-01 00:00:00', "
            "last_attempted_at='2026-01-01 00:00:00' WHERE url='association://health_demo'"
        )

    provider.mode = "empty"
    second = asyncio.run(run_association_provider(provider, []))
    assert second.persisted == 0
    after_empty = row(
        "SELECT last_status,last_scanned_at,last_attempted_at "
        "FROM sources WHERE url='association://health_demo'"
    )
    assert after_empty["last_status"] == "empty:0"
    assert after_empty["last_scanned_at"] == "2026-01-01 00:00:00"
    assert after_empty["last_attempted_at"] != "2026-01-01 00:00:00"

    with transaction() as con:
        con.execute(
            "UPDATE sources SET last_attempted_at='2026-01-02 00:00:00' "
            "WHERE url='association://health_demo'"
        )

    provider.mode = "fail"
    with pytest.raises(RuntimeError, match="HTTP 503"):
        asyncio.run(run_association_provider(provider, []))
    after_fail = row(
        "SELECT last_status,last_scanned_at,last_attempted_at "
        "FROM sources WHERE url='association://health_demo'"
    )
    assert after_fail["last_status"] == "error:HTTP 503 Service Unavailable"
    assert after_fail["last_scanned_at"] == "2026-01-01 00:00:00"
    assert after_fail["last_attempted_at"] != "2026-01-02 00:00:00"


@pytest.mark.parametrize(
    ("raw_message", "expected_status", "forbidden"),
    [
        (
            "Traceback (most recent call last):\n  File \"/app/engine/x.py\", line 12\nRuntimeError: boom",
            "error:The request could not be completed.",
            ("/app/engine", "Traceback"),
        ),
        (
            "sqlite3.OperationalError: unable to open database file /var/lib/bookward/afterword.db",
            "error:The request could not be completed.",
            ("/var/lib/bookward", "sqlite3.OperationalError"),
        ),
        (
            "401 Unauthorized for https://reader:topsecret@api.example.test/v1?api_key=abc123",
            None,
            ("topsecret", "abc123"),
        ),
        (
            "Upstream rejected Bearer supersecrettoken and bkw_tokenvalue123",
            None,
            ("supersecrettoken", "bkw_tokenvalue123"),
        ),
    ],
)
def test_run_association_provider_sanitizes_source_error_status(
    database, raw_message, expected_status, forbidden
):
    class LeakyProvider:
        provider = "leaky_provider"

        async def collect(self, _reads):
            raise RuntimeError(raw_message)

    with pytest.raises(RuntimeError):
        asyncio.run(run_association_provider(LeakyProvider(), [], persist=True))

    source = row(
        "SELECT kind,enabled,lifecycle,last_status,last_scanned_at,last_attempted_at "
        "FROM sources WHERE url='association://leaky_provider'"
    )
    assert source is not None
    assert source["kind"] == "association"
    assert source["enabled"] == 0
    assert source["lifecycle"] == "permanent"
    assert source["last_scanned_at"] is None
    assert source["last_attempted_at"] is not None
    assert source["last_status"].startswith("error:")
    if expected_status is not None:
        assert source["last_status"] == expected_status
    for secret in forbidden:
        assert secret not in source["last_status"]


def test_run_association_provider_persist_false_never_writes_sources_on_failure(database):
    class EphemeralBrokenProvider:
        provider = "google_books_ephemeral"

        async def collect(self, _reads):
            raise RuntimeError("quota exceeded")

    with pytest.raises(RuntimeError, match="quota exceeded"):
        asyncio.run(run_association_provider(EphemeralBrokenProvider(), [], persist=False))

    assert row("SELECT * FROM sources WHERE url='association://google_books_ephemeral'") is None
    failed = row("SELECT status,error FROM association_runs WHERE provider='google_books_ephemeral'")
    assert failed == {"status": "failed", "error": "quota exceeded"}


def test_run_association_provider_marks_cancelled_run_failed(database):
    started = asyncio.Event()

    class HangingProvider:
        provider = "cancelled_demo"

        async def collect(self, _reads):
            started.set()
            await asyncio.Future()

    async def _run():
        task = asyncio.create_task(run_association_provider(HangingProvider(), []))
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(_run())

    cancelled = row(
        "SELECT status,error,finished_at FROM association_runs WHERE provider='cancelled_demo'"
    )
    assert cancelled is not None
    assert cancelled["status"] == "failed"
    assert cancelled["error"] == "Interrupted before completion"
    assert cancelled["finished_at"] is not None
    assert row("SELECT * FROM sources WHERE url='association://cancelled_demo'") is None


def test_run_association_provider_cancellation_preserves_cancelled_job_fence(database):
    from afterword_engine.jobs import bind_job_claim

    started = asyncio.Event()

    class HangingProvider:
        provider = "worker_cancelled_demo"

        async def collect(self, _reads):
            started.set()
            await asyncio.Future()

    async def _run():
        with bind_job_claim("job-assoc-1", "lease-assoc-1") as claim:
            task = asyncio.create_task(run_association_provider(HangingProvider(), []))
            await started.wait()
            claim.mark_cancelled()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

    asyncio.run(_run())

    cancelled = row(
        "SELECT status,error,finished_at FROM association_runs WHERE provider='worker_cancelled_demo'"
    )
    assert cancelled is not None
    assert cancelled["status"] == "running"
    assert not cancelled["error"]
    assert cancelled["finished_at"] is None


@pytest.mark.parametrize(
    "cleanup_error_factory",
    [
        lambda: __import__("afterword_engine.database", fromlist=["RestoreEpochError"]).RestoreEpochError("epoch changed"),
        lambda: __import__("afterword_engine.tenancy", fromlist=["ProfileDeletedError"]).ProfileDeletedError("profile deleted"),
        lambda: __import__("sqlite3").OperationalError("database is locked"),
    ],
)
def test_run_association_provider_cancellation_guards_finish_errors(
    database, monkeypatch, cleanup_error_factory
):
    from afterword_engine import associations as associations_module

    started = asyncio.Event()

    class HangingProvider:
        provider = "guarded_cancel_demo"

        async def collect(self, _reads):
            started.set()
            await asyncio.Future()

    def failing_finish(*_args, **_kwargs):
        raise cleanup_error_factory()

    monkeypatch.setattr(associations_module, "finish_association_run", failing_finish)

    async def _run():
        task = asyncio.create_task(run_association_provider(HangingProvider(), []))
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(_run())


def test_lifespan_startup_preserves_running_associations(tmp_path: Path, monkeypatch):
    from fastapi.testclient import TestClient

    from afterword_engine import profiles
    from afterword_engine.main import app
    from afterword_engine.tenancy import profile_scope

    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    profiles.initialize_auth()
    profiles.create_first_admin("owner", "owner-password-with-enough-length")
    alice = profiles.create_account("alice", "alice-password-with-enough-length")

    for pid, run_id in (("legacy", "legacy-live-run"), (alice["profile_id"], "alice-live-run")):
        with profile_scope(pid):
            initialize(seed_demo=False)
            with transaction() as con:
                con.execute(
                    "INSERT INTO association_runs(id,provider,status,seed_count) VALUES(?,?,?,?)",
                    (run_id, "openlibrary_lists", "running", 2),
                )

    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200

    for pid, run_id in (("legacy", "legacy-live-run"), (alice["profile_id"], "alice-live-run")):
        with profile_scope(pid):
            reconciled = row(
                "SELECT status,error,finished_at FROM association_runs WHERE id=?",
                (run_id,),
            )
            assert reconciled is not None
            assert reconciled["status"] == "running"
            assert not reconciled["error"]
            assert reconciled["finished_at"] is None


def test_worker_cancellation_reconciles_association_run(database, monkeypatch):
    from afterword_engine import jobs as jobs_module, profiles

    profiles.initialize_auth()
    monkeypatch.setattr(jobs_module, "JOB_STOP_GRACE_SECONDS", 0.0)
    monkeypatch.setattr(jobs_module, "JOB_REAPER_SECONDS", 3600)

    started = asyncio.Event()

    class HangingOpenLibraryProvider:
        provider = "openlibrary_lists"

        async def collect(self, _reads):
            started.set()
            await asyncio.Future()

    job_id = jobs_module.enqueue_job("association:openlibrary")

    async def _run():
        stop = asyncio.Event()

        async def handler(kind: str):
            assert kind == "association:openlibrary"
            return await run_association_provider(HangingOpenLibraryProvider(), [])

        worker = asyncio.create_task(
            jobs_module.worker_loop(handler, stop, max_concurrency=1)
        )
        try:
            await asyncio.wait_for(started.wait(), timeout=5.0)
            stop.set()
            await asyncio.wait_for(worker, timeout=5.0)
        finally:
            if not worker.done():
                worker.cancel()
                await asyncio.gather(worker, return_exceptions=True)

    asyncio.run(_run())

    job = row("SELECT status,attempts FROM jobs WHERE id=?", (job_id,))
    assert job == {"status": "queued", "attempts": 0}
    reconciled = row(
        "SELECT status,error,finished_at FROM association_runs WHERE provider='openlibrary_lists'"
    )
    assert reconciled is not None
    assert reconciled["status"] == "failed"
    assert reconciled["error"] == "Interrupted before completion"
    assert reconciled["finished_at"] is not None


def test_aborted_and_failed_job_cleanup_reconciles_association_runs(database):
    from afterword_engine import jobs as jobs_module
    from afterword_engine.database import RestoreEpochError, current_restore_epoch

    epoch = current_restore_epoch()
    now_iso = jobs_module.now()

    with transaction() as con:
        # 1. _requeue_aborted_job: reconciles openlibrary_lists and preserves non-empty error
        con.execute(
            "INSERT INTO jobs(id,kind,status,started_at,heartbeat_at,lease_token,attempts) "
            "VALUES('job-ol','association:openlibrary','running',?,?, 'lease-ol', 1)",
            (now_iso, now_iso),
        )
        con.execute(
            "INSERT INTO association_runs(id,provider,status,seed_count) "
            "VALUES('run-ol-blank','openlibrary_lists','running',1)"
        )
        con.execute(
            "INSERT INTO association_runs(id,provider,status,seed_count,error) "
            "VALUES('run-ol-existing','openlibrary_lists','running',1,'Existing provider error')"
        )
        # 2. _expire_aborted_job (max attempts): reconciles librarything_multirecommendations
        con.execute(
            "INSERT INTO jobs(id,kind,status,started_at,heartbeat_at,lease_token,attempts) "
            "VALUES('job-lt','association:librarything','running',?,?, 'lease-lt', ?)",
            (now_iso, now_iso, jobs_module.JOB_MAX_ATTEMPTS),
        )
        con.execute(
            "INSERT INTO association_runs(id,provider,status,seed_count) "
            "VALUES('run-lt','librarything_multirecommendations','running',1)"
        )
        # 3. _fail_claimed_job: reconciles google_books_associated with job failure error
        con.execute(
            "INSERT INTO jobs(id,kind,status,started_at,heartbeat_at,lease_token,attempts) "
            "VALUES('job-gb','association:google_books','running',?,?, 'lease-gb', 1)",
            (now_iso, now_iso),
        )
        con.execute(
            "INSERT INTO association_runs(id,provider,status,seed_count) "
            "VALUES('run-gb','google_books_associated','running',1)"
        )

    # Restore-epoch fence rejects stale epoch without modifying association_runs.
    with pytest.raises(RestoreEpochError):
        jobs_module._requeue_aborted_job("legacy", "job-ol", "lease-ol", epoch + 1)
    assert (
        row("SELECT status FROM association_runs WHERE id='run-ol-blank'")["status"]
        == "running"
    )

    assert jobs_module._requeue_aborted_job("legacy", "job-ol", "lease-ol", epoch) is True
    assert jobs_module._expire_aborted_job("legacy", "job-lt", "lease-lt", epoch) is True
    assert (
        jobs_module._fail_claimed_job(
            "legacy", "job-gb", "lease-gb", epoch, "Provider request failed"
        )
        is True
    )

    ol_blank = row(
        "SELECT status,error,finished_at FROM association_runs WHERE id='run-ol-blank'"
    )
    assert ol_blank["status"] == "failed"
    assert ol_blank["error"] == "Interrupted before completion"
    assert ol_blank["finished_at"] is not None

    ol_existing = row(
        "SELECT status,error,finished_at FROM association_runs WHERE id='run-ol-existing'"
    )
    assert ol_existing["status"] == "failed"
    assert ol_existing["error"] == "Existing provider error"
    assert ol_existing["finished_at"] is not None

    lt_run = row(
        "SELECT status,error,finished_at FROM association_runs WHERE id='run-lt'"
    )
    assert lt_run["status"] == "failed"
    assert lt_run["error"] == "Job lease expired after maximum attempts"
    assert lt_run["finished_at"] is not None

    gb_run = row(
        "SELECT status,error,finished_at FROM association_runs WHERE id='run-gb'"
    )
    assert gb_run["status"] == "failed"
    assert gb_run["error"] == "Provider request failed"
    assert gb_run["finished_at"] is not None


def test_reap_abandoned_jobs_reconciles_expired_and_stale_association_runs(database):
    from datetime import UTC, datetime, timedelta

    from afterword_engine import jobs as jobs_module

    stale_ts = (
        datetime.now(UTC) - timedelta(seconds=jobs_module.JOB_LEASE_SECONDS + 60)
    ).isoformat()
    fresh_ts = datetime.now(UTC).isoformat()

    with transaction() as con:
        # Expired openlibrary job with a fresh association_runs row -> reconciled on reap
        con.execute(
            "INSERT INTO jobs(id,kind,status,started_at,heartbeat_at,lease_token,attempts) "
            "VALUES('job-ol-expired','association:openlibrary','running',?,?, 'lease-1', 1)",
            (stale_ts, stale_ts),
        )
        con.execute(
            "INSERT INTO association_runs(id,provider,status,seed_count) "
            "VALUES('run-ol-expired','openlibrary_lists','running',2)"
        )
        # Active google_books job renewing heartbeats past JOB_LEASE_SECONDS -> untouched
        con.execute(
            "INSERT INTO jobs(id,kind,status,started_at,heartbeat_at,lease_token,attempts) "
            "VALUES('job-gb-active','association:google_books','running',?,?, 'lease-2', 1)",
            (stale_ts, fresh_ts),
        )
        con.execute(
            "INSERT INTO association_runs(id,provider,status,seed_count,started_at) "
            "VALUES('run-gb-active','google_books_associated','running',2,?)",
            (stale_ts,),
        )
        # Pre-existing stale orphan with no jobs row -> reconciled via stale_before
        con.execute(
            "INSERT INTO association_runs(id,provider,status,seed_count,started_at) "
            "VALUES('run-lt-stale','librarything_multirecommendations','running',2,?)",
            (stale_ts,),
        )
        # Fresh running row without a jobs row -> untouched until JOB_LEASE_SECONDS elapses
        con.execute(
            "INSERT INTO association_runs(id,provider,status,seed_count,started_at) "
            "VALUES('run-lt-fresh','librarything_multirecommendations','running',2,?)",
            (fresh_ts,),
        )

    assert jobs_module._reap_abandoned_jobs() == 1

    ol_run = row(
        "SELECT status,error,finished_at FROM association_runs WHERE id='run-ol-expired'"
    )
    assert ol_run["status"] == "failed"
    assert ol_run["error"] == "Interrupted before completion"
    assert ol_run["finished_at"] is not None

    gb_run = row(
        "SELECT status,error,finished_at FROM association_runs WHERE id='run-gb-active'"
    )
    assert gb_run["status"] == "running"
    assert not gb_run["error"]
    assert gb_run["finished_at"] is None

    lt_stale = row(
        "SELECT status,error,finished_at FROM association_runs WHERE id='run-lt-stale'"
    )
    assert lt_stale["status"] == "failed"
    assert lt_stale["error"] == "Interrupted before completion"
    assert lt_stale["finished_at"] is not None

    lt_fresh = row(
        "SELECT status,error,finished_at FROM association_runs WHERE id='run-lt-fresh'"
    )
    assert lt_fresh["status"] == "running"
    assert not lt_fresh["error"]
    assert lt_fresh["finished_at"] is None


def test_lifespan_startup_reconciles_expired_and_stale_association_runs(
    tmp_path: Path, monkeypatch
):
    from datetime import UTC, datetime, timedelta

    from fastapi.testclient import TestClient

    from afterword_engine import jobs as jobs_module, profiles
    from afterword_engine.main import app
    from afterword_engine.tenancy import profile_scope

    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    profiles.initialize_auth()
    profiles.create_first_admin("owner", "owner-password-with-enough-length")
    alice = profiles.create_account("alice", "alice-password-with-enough-length")

    stale_ts = (
        datetime.now(UTC) - timedelta(seconds=jobs_module.JOB_LEASE_SECONDS + 60)
    ).isoformat()

    for pid in ("legacy", alice["profile_id"]):
        with profile_scope(pid):
            initialize(seed_demo=False)
            with transaction() as con:
                con.execute(
                    "INSERT INTO jobs(id,kind,status,started_at,heartbeat_at,lease_token,attempts) "
                    "VALUES(?,'association:openlibrary','running',?,?, 'lease-crash', 1)",
                    (f"{pid}-crash-job", stale_ts, stale_ts),
                )
                con.execute(
                    "INSERT INTO association_runs(id,provider,status,seed_count) "
                    "VALUES(?,'openlibrary_lists','running',2)",
                    (f"{pid}-crash-run",),
                )
                con.execute(
                    "INSERT INTO association_runs(id,provider,status,seed_count,started_at) "
                    "VALUES(?,'librarything_multirecommendations','running',2,?)",
                    (f"{pid}-stale-run", stale_ts),
                )
                con.execute(
                    "INSERT INTO association_runs(id,provider,status,seed_count) "
                    "VALUES(?,'google_books_associated','running',2)",
                    (f"{pid}-fresh-run",),
                )

    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200

    for pid in ("legacy", alice["profile_id"]):
        with profile_scope(pid):
            crash_job = row("SELECT status FROM jobs WHERE id=?", (f"{pid}-crash-job",))
            assert crash_job == {"status": "queued"}

            crash_run = row(
                "SELECT status,error,finished_at FROM association_runs WHERE id=?",
                (f"{pid}-crash-run",),
            )
            assert crash_run["status"] == "failed"
            assert crash_run["error"] == "Interrupted before completion"
            assert crash_run["finished_at"] is not None

            stale_run = row(
                "SELECT status,error,finished_at FROM association_runs WHERE id=?",
                (f"{pid}-stale-run",),
            )
            assert stale_run["status"] == "failed"
            assert stale_run["error"] == "Interrupted before completion"
            assert stale_run["finished_at"] is not None

            fresh_run = row(
                "SELECT status,error,finished_at FROM association_runs WHERE id=?",
                (f"{pid}-fresh-run",),
            )
            assert fresh_run["status"] == "running"
            assert not fresh_run["error"]
            assert fresh_run["finished_at"] is None


def test_reconciled_interrupted_association_run_qualifies_for_retention_pruning(database):
    from datetime import UTC, datetime, timedelta

    from afterword_engine import jobs as jobs_module
    from afterword_engine.maintenance import (
        ASSOCIATION_RUNS_RETENTION_DAYS,
        prune_operational_tables,
    )

    stale_ts = (
        datetime.now(UTC) - timedelta(seconds=jobs_module.JOB_LEASE_SECONDS + 60)
    ).isoformat()
    with transaction() as con:
        con.execute(
            "INSERT INTO association_runs(id,provider,status,seed_count,started_at) "
            "VALUES('run-prune-me','openlibrary_lists','running',1,?)",
            (stale_ts,),
        )

    assert jobs_module._reap_abandoned_jobs() == 0
    reconciled = row(
        "SELECT status,finished_at FROM association_runs WHERE id='run-prune-me'"
    )
    assert reconciled is not None
    assert reconciled["status"] == "failed"
    assert reconciled["finished_at"] is not None

    with transaction() as con:
        stats = prune_operational_tables(
            con,
            now=datetime.now(UTC) + timedelta(days=ASSOCIATION_RUNS_RETENTION_DAYS + 1),
        )
    assert stats["pruned_association_runs"] == 1
    assert row("SELECT id FROM association_runs WHERE id='run-prune-me'") is None


def test_circuit_breaker_tracks_fatal_errors_thresholds_resets_and_deadlines():
    from afterword_engine.association_sources.common import (
        AssociationRunCircuitBreaker,
        is_fatal_provider_error,
    )

    req = httpx.Request("GET", "https://example.test/api")

    for status in (401, 403, 429):
        fatal_exc = httpx.HTTPStatusError(
            f"HTTP {status}", request=req, response=httpx.Response(status, request=req)
        )
        assert is_fatal_provider_error(fatal_exc) is True
        breaker = AssociationRunCircuitBreaker(max_consecutive_failures=3)
        assert breaker.record_failure(fatal_exc) is True
        assert breaker.should_stop() is True
        assert breaker.attempted_seeds == 1
        assert breaker.total_failures == 1
        assert breaker.succeeded_seeds == 0
        with pytest.raises(httpx.HTTPStatusError):
            breaker.raise_if_total_failure()

    transient = httpx.ConnectTimeout("timed out", request=req)
    assert is_fatal_provider_error(transient) is False
    breaker = AssociationRunCircuitBreaker(max_consecutive_failures=3)
    assert breaker.record_failure(transient) is False
    assert breaker.record_failure(transient) is False
    breaker.record_success()
    assert breaker.consecutive_failures == 0
    assert breaker.succeeded_seeds == 1
    assert breaker.record_failure(transient) is False
    # Partial success must not raise.
    breaker.raise_if_total_failure()

    now = [100.0]
    timed_breaker = AssociationRunCircuitBreaker(
        max_consecutive_failures=5, max_run_seconds=120.0, clock=lambda: now[0]
    )
    assert timed_breaker.should_stop() is False
    now[0] = 220.0
    assert timed_breaker.should_stop() is True
    assert timed_breaker.tripped is True


@respx.mock
def test_openlibrary_total_timeout_trips_circuit_breaker_and_records_failed_run(
    database, monkeypatch
):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )
    search = respx.get("https://93.184.216.34/search.json").mock(
        side_effect=httpx.ConnectTimeout("connect timed out")
    )
    provider = OpenLibraryListProvider(
        client=OpenLibraryClient(rate_limiter=RateLimiter(0)),
        max_seeds=10,
    )
    reads = [
        {"id": i, "title": f"Book {i}", "author": f"Author {i}", "rating": 5}
        for i in range(1, 11)
    ]

    with pytest.raises(httpx.ConnectTimeout):
        asyncio.run(run_association_provider(provider, reads, persist=True))

    assert search.call_count == 3
    failed_run = row(
        "SELECT status,error FROM association_runs WHERE provider='openlibrary_lists'"
    )
    assert failed_run is not None
    assert failed_run["status"] == "failed"
    assert failed_run["error"]
    source = row(
        "SELECT last_status FROM sources WHERE url='association://openlibrary_lists'"
    )
    assert source is not None
    assert source["last_status"].startswith("error:")


def test_openlibrary_wall_clock_budget_aborts_remaining_seeds(monkeypatch):
    from afterword_engine.association_sources import common as common_module

    now = [10.0]
    monkeypatch.setattr(common_module.time, "monotonic", lambda: now[0])

    calls = 0

    class SlowClient:
        async def get_json(self, path, params=None):
            nonlocal calls
            calls += 1
            now[0] += 70.0
            raise httpx.ConnectTimeout("slow timeout")

    provider = OpenLibraryListProvider(
        client=SlowClient(), max_seeds=10, max_consecutive_failures=10, max_run_seconds=120.0
    )
    reads = [
        {"id": i, "title": f"Book {i}", "author": f"Author {i}", "rating": 5}
        for i in range(1, 11)
    ]

    with pytest.raises(httpx.ConnectTimeout):
        asyncio.run(provider.collect(reads))

    # First call advances clock to 80 (< 130); second call advances clock to 150 (>= 130) and trips.
    assert calls == 2


def test_openlibrary_partial_failure_preserves_evidence_and_resets_counter():
    calls = 0

    class MixedClient:
        async def get_json(self, path, params=None):
            nonlocal calls
            if path == "/search.json":
                calls += 1
                title = (params or {}).get("title")
                if title in {"Seed 1", "Seed 2", "Seed 4"}:
                    raise httpx.ConnectTimeout("transient timeout")
                if title == "Seed 3":
                    return {
                        "docs": [
                            {
                                "key": "OL3W",
                                "title": "Seed 3",
                                "author_name": ["Author 3"],
                            }
                        ]
                    }
                return {"docs": []}
            if path == "/works/OL3W/lists.json":
                return {
                    "entries": [
                        {
                            "url": "/people/r/lists/OL1L",
                            "name": "Favorites",
                            "seed_count": 3,
                        }
                    ]
                }
            if path == "/people/r/lists/OL1L/seeds.json":
                return {
                    "entries": [
                        {
                            "key": "/works/OL99W",
                            "title": "Healthy Pick",
                            "authors": [{"name": "Good Author"}],
                        }
                    ]
                }
            raise AssertionError(f"unexpected path: {path}")

    provider = OpenLibraryListProvider(
        client=MixedClient(), max_seeds=5, max_lists_per_seed=1, max_consecutive_failures=3
    )
    reads = [
        {"id": i, "title": f"Seed {i}", "author": f"Author {i}", "rating": 5}
        for i in range(1, 6)
    ]

    result = asyncio.run(provider.collect(reads))

    assert [(item.title, item.author) for item in result] == [
        ("Healthy Pick", "Good Author")
    ]
    # Seed 1 & 2 failed (2 consecutive), Seed 3 succeeded (reset to 0), Seed 4 failed (1), Seed 5 succeeded.
    assert calls == 5


@respx.mock
def test_openlibrary_clean_empty_200_completes_as_empty(database, monkeypatch):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )
    respx.get("https://93.184.216.34/search.json").mock(
        return_value=httpx.Response(200, json={"docs": []})
    )
    provider = OpenLibraryListProvider(
        client=OpenLibraryClient(rate_limiter=RateLimiter(0)), max_seeds=3
    )
    reads = [
        {"id": i, "title": f"Unknown {i}", "author": f"Author {i}", "rating": 5}
        for i in range(1, 4)
    ]

    result = asyncio.run(run_association_provider(provider, reads, persist=True))

    assert result.status == "complete"
    assert result.edges == 0
    assert row("SELECT status,error FROM association_runs WHERE provider='openlibrary_lists'") == {
        "status": "complete",
        "error": None,
    }
    assert row(
        "SELECT last_status FROM sources WHERE url='association://openlibrary_lists'"
    ) == {"last_status": "empty:0"}


def test_openlibrary_partial_list_fetch_failure_preserves_successful_list_results():
    list_fetches: list[str] = []

    class PartialListClient:
        async def get_json(self, path, params=None):
            if path == "/search.json":
                title = (params or {}).get("title")
                return {
                    "docs": [
                        {
                            "key": "OL1W",
                            "title": title,
                            "author_name": ["Author 1"],
                        }
                    ]
                }
            if path == "/works/OL1W/lists.json":
                return {
                    "entries": [
                        {
                            "url": "/people/r/lists/OL1L",
                            "name": "Flaky List",
                            "seed_count": 5,
                        },
                        {
                            "url": "/people/r/lists/OL2L",
                            "name": "Healthy List",
                            "seed_count": 5,
                        },
                    ]
                }
            if path == "/people/r/lists/OL1L/seeds.json":
                list_fetches.append(path)
                raise httpx.ConnectTimeout("transient list timeout")
            if path == "/people/r/lists/OL2L/seeds.json":
                list_fetches.append(path)
                return {
                    "entries": [
                        {
                            "key": "/works/OL99W",
                            "title": "Healthy List Pick",
                            "authors": [{"name": "Good Author"}],
                        }
                    ]
                }
            raise AssertionError(f"unexpected path: {path}")

    provider = OpenLibraryListProvider(
        client=PartialListClient(),
        max_seeds=1,
        max_lists_per_seed=2,
        max_consecutive_failures=1,
    )
    reads = [{"id": 1, "title": "Seed 1", "author": "Author 1", "rating": 5}]

    result = asyncio.run(provider.collect(reads))

    assert list_fetches == [
        "/people/r/lists/OL1L/seeds.json",
        "/people/r/lists/OL2L/seeds.json",
    ]
    assert [(item.title, item.author) for item in result] == [
        ("Healthy List Pick", "Good Author")
    ]


def test_openlibrary_completed_empty_list_lookups_complete_as_empty(database):
    class EmptyListClient:
        async def get_json(self, path, params=None):
            if path == "/search.json":
                title = (params or {}).get("title")
                work_num = "1" if title == "Seed 1" else "2"
                return {
                    "docs": [
                        {
                            "key": f"OL{work_num}W",
                            "title": title,
                            "author_name": [f"Author {work_num}"],
                        }
                    ]
                }
            if path == "/works/OL1W/lists.json":
                return {"entries": []}
            if path == "/works/OL2W/lists.json":
                return {
                    "entries": [
                        {
                            "url": "/people/r/lists/OL2L",
                            "name": "Empty List",
                            "seed_count": 3,
                        }
                    ]
                }
            if path == "/people/r/lists/OL2L/seeds.json":
                return {"entries": []}
            raise AssertionError(f"unexpected path: {path}")

    provider = OpenLibraryListProvider(
        client=EmptyListClient(),
        max_seeds=2,
        max_lists_per_seed=2,
        max_consecutive_failures=1,
    )
    reads = [
        {"id": 1, "title": "Seed 1", "author": "Author 1", "rating": 5},
        {"id": 2, "title": "Seed 2", "author": "Author 2", "rating": 5},
    ]

    result = asyncio.run(run_association_provider(provider, reads, persist=True))

    assert result.status == "complete"
    assert result.edges == 0
    assert row("SELECT status,error FROM association_runs WHERE provider='openlibrary_lists'") == {
        "status": "complete",
        "error": None,
    }
    assert row(
        "SELECT last_status FROM sources WHERE url='association://openlibrary_lists'"
    ) == {"last_status": "empty:0"}


def test_openlibrary_all_selected_list_fetches_failing_trips_breaker_and_records_failed_run(
    database,
):
    search_calls = 0
    list_fetch_calls = 0

    class FailingListsClient:
        async def get_json(self, path, params=None):
            nonlocal search_calls, list_fetch_calls
            if path == "/search.json":
                search_calls += 1
                title = (params or {}).get("title") or ""
                idx = title.split()[-1]
                return {
                    "docs": [
                        {
                            "key": f"OL{idx}W",
                            "title": title,
                            "author_name": [f"Author {idx}"],
                        }
                    ]
                }
            if path.endswith("/lists.json"):
                work_id = path.split("/")[2]
                return {
                    "entries": [
                        {
                            "url": f"/people/r/lists/{work_id}L1",
                            "name": "Failing List 1",
                            "seed_count": 4,
                        },
                        {
                            "url": f"/people/r/lists/{work_id}L2",
                            "name": "Failing List 2",
                            "seed_count": 4,
                        },
                    ]
                }
            if path.endswith("/seeds.json"):
                list_fetch_calls += 1
                raise httpx.ConnectTimeout("list fetch timed out")
            raise AssertionError(f"unexpected path: {path}")

    provider = OpenLibraryListProvider(
        client=FailingListsClient(),
        max_seeds=5,
        max_lists_per_seed=2,
        max_consecutive_failures=3,
    )
    reads = [
        {"id": i, "title": f"Seed {i}", "author": f"Author {i}", "rating": 5}
        for i in range(1, 6)
    ]

    with pytest.raises(httpx.ConnectTimeout):
        asyncio.run(run_association_provider(provider, reads, persist=True))

    # Each seed had all selected list fetches fail, feeding 3 consecutive failures into the breaker.
    assert search_calls == 3
    assert list_fetch_calls == 6
    failed_run = row(
        "SELECT status,error FROM association_runs WHERE provider='openlibrary_lists'"
    )
    assert failed_run is not None
    assert failed_run["status"] == "failed"
    assert failed_run["error"]
    source = row(
        "SELECT last_status FROM sources WHERE url='association://openlibrary_lists'"
    )
    assert source is not None
    assert source["last_status"].startswith("error:")


@pytest.mark.usefixtures("google_books_key")
@pytest.mark.parametrize("status_code", [401, 403])
@respx.mock
def test_google_books_fatal_status_aborts_after_first_request_and_sanitizes_run_error(
    database, monkeypatch, status_code
):
    from afterword_engine.association_sources.google_books import (
        GoogleBooksAssociatedProvider,
        GoogleBooksClient,
    )

    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )
    route = respx.get("https://93.184.216.34/books/v1/volumes").mock(
        return_value=httpx.Response(status_code, json={"error": {"message": "forbidden"}})
    )
    provider = GoogleBooksAssociatedProvider(
        client=GoogleBooksClient("super-secret-google-key", rate_limiter=RateLimiter(0)),
        max_seeds=5,
    )
    reads = [
        {"id": i, "title": f"Book {i}", "author": f"Author {i}", "rating": 5}
        for i in range(1, 6)
    ]

    with pytest.raises(httpx.HTTPStatusError):
        asyncio.run(run_association_provider(provider, reads, persist=True))

    assert route.call_count == 1
    failed_run = row(
        "SELECT status,error FROM association_runs WHERE provider='google_books_associated'"
    )
    assert failed_run is not None
    assert failed_run["status"] == "failed"
    assert "super-secret-google-key" not in failed_run["error"]
    source = row(
        "SELECT last_status FROM sources WHERE url='association://google_books_associated'"
    )
    assert source is not None
    assert source["last_status"].startswith("error:")
    assert "super-secret-google-key" not in source["last_status"]


def test_google_books_partial_failure_and_clean_empty_responses(database):
    from afterword_engine.association_sources.google_books import (
        GoogleBooksAssociatedProvider,
    )

    class MixedGoogleClient:
        async def get_json(self, path, params=None):
            q = (params or {}).get("q", "")
            if path == "/books/v1/volumes":
                if "Seed 1" in q:
                    req = httpx.Request("GET", "https://www.googleapis.com/books/v1/volumes")
                    raise httpx.HTTPStatusError(
                        "503 Service Unavailable",
                        request=req,
                        response=httpx.Response(503, request=req),
                    )
                return {
                    "items": [
                        {
                            "id": "vol-2",
                            "volumeInfo": {"title": "Seed 2", "authors": ["Author 2"]},
                        }
                    ]
                }
            if path == "/books/v1/volumes/vol-2/associated":
                return {
                    "items": [
                        {
                            "id": "cand-1",
                            "volumeInfo": {
                                "title": "Google Pick",
                                "authors": ["Other Author"],
                            },
                        }
                    ]
                }
            raise AssertionError(f"unexpected path: {path}")

    provider = GoogleBooksAssociatedProvider(client=MixedGoogleClient(), max_seeds=2)
    reads = [
        {"id": 1, "title": "Seed 1", "author": "Author 1", "rating": 5},
        {"id": 2, "title": "Seed 2", "author": "Author 2", "rating": 5},
    ]
    partial = asyncio.run(provider.collect(reads))
    assert [(item.title, item.author) for item in partial] == [
        ("Google Pick", "Other Author")
    ]

    class EmptyGoogleClient:
        async def get_json(self, path, params=None):
            return {"items": []}

    empty_provider = GoogleBooksAssociatedProvider(client=EmptyGoogleClient(), max_seeds=2)
    empty_run = asyncio.run(run_association_provider(empty_provider, reads, persist=True))
    assert empty_run.status == "complete"
    assert empty_run.edges == 0
    assert row(
        "SELECT last_status FROM sources WHERE url='association://google_books_associated'"
    ) == {"last_status": "empty:0"}


@pytest.mark.parametrize(
    ("raw_message", "expected_error", "forbidden"),
    [
        (
            "Traceback (most recent call last):\n  File \"/app/engine/x.py\", line 12\nRuntimeError: boom",
            "The request could not be completed.",
            ("/app/engine", "Traceback"),
        ),
        (
            "403 Forbidden for https://www.googleapis.com/books/v1/volumes?q=Dune&key=top-secret-key",
            None,
            ("top-secret-key",),
        ),
        (
            "Upstream rejected Bearer supersecrettoken and bkw_tokenvalue123",
            None,
            ("supersecrettoken", "bkw_tokenvalue123"),
        ),
    ],
)
def test_run_association_provider_sanitizes_association_runs_error(
    database, raw_message, expected_error, forbidden
):
    class LeakyProvider:
        provider = "leaky_run_error"

        async def collect(self, _reads):
            raise RuntimeError(raw_message)

    with pytest.raises(RuntimeError):
        asyncio.run(run_association_provider(LeakyProvider(), [], persist=True))

    failed = row(
        "SELECT status,error FROM association_runs WHERE provider='leaky_run_error'"
    )
    assert failed is not None
    assert failed["status"] == "failed"
    if expected_error is not None:
        assert failed["error"] == expected_error
    for secret in forbidden:
        assert secret not in failed["error"]


@pytest.mark.parametrize("failure_mode", ["timeout", "http_503"])
@respx.mock
def test_librarything_consecutive_openlibrary_failures_trip_breaker_and_record_failed_run(
    database, monkeypatch, failure_mode
):
    from afterword_engine.association_sources.librarything import (
        LIBRARYTHING_METADATA_PROVIDER,
        LIBRARYTHING_PROVIDER,
        LibraryThingProvider,
        librarything_requests_today,
    )

    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )
    if failure_mode == "timeout":
        search = respx.get("https://93.184.216.34/search.json").mock(
            side_effect=httpx.ConnectTimeout("connect timed out")
        )
        expected_exc = httpx.ConnectTimeout
    else:
        search = respx.get("https://93.184.216.34/search.json").mock(
            return_value=httpx.Response(503, json={"error": "unavailable"})
        )
        expected_exc = httpx.HTTPStatusError

    class FixtureLibraryThingClient:
        async def recommendations(self, _isbns, **_kwargs):
            return {
                "request": [{"isbn": "9781111111111", "work": "seed-work"}],
                "recommendations": [
                    {
                        "rank": i,
                        "work": f"rec-work-{i}",
                        "fromworks": ["seed-work"],
                        "isbns": [f"97800000000{i:02d}"],
                    }
                    for i in range(1, 11)
                ],
            }

    provider = LibraryThingProvider(
        "fixture-key",
        client=FixtureLibraryThingClient(),
        metadata_client=OpenLibraryClient(
            rate_limiter=RateLimiter(0),
            request_provider=LIBRARYTHING_METADATA_PROVIDER,
        ),
    )
    reads = [
        {
            "id": 1,
            "title": "Seed Book",
            "author": "Seed Author",
            "rating": 5,
            "isbn": "9781111111111",
        }
    ]

    with pytest.raises(expected_exc):
        asyncio.run(run_association_provider(provider, reads, persist=True))

    assert search.call_count == 3
    failed_run = row(
        "SELECT status,error FROM association_runs WHERE provider=?",
        (LIBRARYTHING_PROVIDER,),
    )
    assert failed_run is not None
    assert failed_run["status"] == "failed"
    assert failed_run["error"]
    source = row(
        "SELECT last_status FROM sources WHERE url=?",
        (f"association://{LIBRARYTHING_PROVIDER}",),
    )
    assert source is not None
    assert source["last_status"].startswith("error:")
    assert row(
        "SELECT COUNT(*) AS count FROM association_requests WHERE provider=? AND status='error'",
        (LIBRARYTHING_METADATA_PROVIDER,),
    ) == {"count": 3}
    assert librarything_requests_today() == 0


@pytest.mark.parametrize("status_code", [401, 403, 429])
@respx.mock
def test_librarything_fatal_openlibrary_status_aborts_after_first_request(
    database, monkeypatch, status_code
):
    from afterword_engine.association_sources.librarything import (
        LIBRARYTHING_METADATA_PROVIDER,
        LIBRARYTHING_PROVIDER,
        LibraryThingProvider,
    )

    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )
    search = respx.get("https://93.184.216.34/search.json").mock(
        return_value=httpx.Response(status_code, json={"error": "blocked"})
    )

    class FixtureLibraryThingClient:
        async def recommendations(self, _isbns, **_kwargs):
            return {
                "request": [{"isbn": "9781111111111", "work": "seed-work"}],
                "recommendations": [
                    {
                        "rank": i,
                        "work": f"rec-work-{i}",
                        "fromworks": ["seed-work"],
                        "isbns": [f"97800000001{i:02d}"],
                    }
                    for i in range(1, 6)
                ],
            }

    provider = LibraryThingProvider(
        "fixture-key",
        client=FixtureLibraryThingClient(),
        metadata_client=OpenLibraryClient(
            rate_limiter=RateLimiter(0),
            request_provider=LIBRARYTHING_METADATA_PROVIDER,
        ),
    )
    reads = [
        {
            "id": 1,
            "title": "Seed Book",
            "author": "Seed Author",
            "rating": 5,
            "isbn": "9781111111111",
        }
    ]

    with pytest.raises(httpx.HTTPStatusError):
        asyncio.run(run_association_provider(provider, reads, persist=True))

    assert search.call_count == 1
    failed_run = row(
        "SELECT status,error FROM association_runs WHERE provider=?",
        (LIBRARYTHING_PROVIDER,),
    )
    assert failed_run is not None
    assert failed_run["status"] == "failed"
    assert failed_run["error"]


def test_librarything_wall_clock_budget_aborts_remaining_lookups(monkeypatch):
    from afterword_engine.association_sources import common as common_module
    from afterword_engine.association_sources.librarything import LibraryThingProvider

    now = [10.0]
    monkeypatch.setattr(common_module.time, "monotonic", lambda: now[0])

    calls = 0

    class FixtureLibraryThingClient:
        async def recommendations(self, _isbns, **_kwargs):
            return {
                "request": [{"isbn": "9781111111111", "work": "seed-work"}],
                "recommendations": [
                    {
                        "rank": i,
                        "work": f"rec-work-{i}",
                        "fromworks": ["seed-work"],
                        "isbns": [f"97800000002{i:02d}"],
                    }
                    for i in range(1, 10)
                ],
            }

    class SlowMetadataClient:
        async def get_json(self, _path, _params=None):
            nonlocal calls
            calls += 1
            now[0] += 70.0
            raise httpx.ConnectTimeout("slow timeout")

    provider = LibraryThingProvider(
        "fixture-key",
        client=FixtureLibraryThingClient(),
        metadata_client=SlowMetadataClient(),
        max_consecutive_failures=10,
        max_run_seconds=120.0,
    )
    reads = [
        {
            "id": 1,
            "title": "Seed Book",
            "author": "Seed Author",
            "rating": 5,
            "isbn": "9781111111111",
        }
    ]

    with pytest.raises(httpx.ConnectTimeout):
        asyncio.run(provider.collect(reads))

    # First lookup advances clock to 80 (< 130); second advances to 150 (>= 130) and trips.
    assert calls == 2


def test_librarything_partial_failure_preserves_evidence_and_resets_counter():
    from afterword_engine.association_sources.librarything import LibraryThingProvider

    calls = 0

    class FixtureLibraryThingClient:
        async def recommendations(self, _isbns, **_kwargs):
            return {
                "request": [{"isbn": "9781111111111", "work": "seed-work"}],
                "recommendations": [
                    {
                        "rank": i,
                        "work": f"rec-work-{i}",
                        "fromworks": ["seed-work"],
                        "isbns": [f"97800000003{i:02d}"],
                    }
                    for i in range(1, 6)
                ],
            }

    class MixedMetadataClient:
        async def get_json(self, _path, params=None):
            nonlocal calls
            calls += 1
            isbn = (params or {}).get("isbn")
            if isbn in {"9780000000301", "9780000000302", "9780000000304"}:
                raise httpx.ConnectTimeout("transient timeout")
            if isbn == "9780000000303":
                return {
                    "docs": [
                        {
                            "key": "/works/OL303W",
                            "title": "Healthy Pick",
                            "author_name": ["Good Author"],
                        }
                    ]
                }
            return {"docs": []}

    provider = LibraryThingProvider(
        "fixture-key",
        client=FixtureLibraryThingClient(),
        metadata_client=MixedMetadataClient(),
        max_consecutive_failures=3,
    )
    reads = [
        {
            "id": 1,
            "title": "Seed Book",
            "author": "Seed Author",
            "rating": 5,
            "isbn": "9781111111111",
        }
    ]

    result = asyncio.run(provider.collect(reads))

    assert [(item.title, item.author) for item in result] == [
        ("Healthy Pick", "Good Author")
    ]
    # Lookups 1 & 2 failed (2 consecutive), 3 succeeded (reset to 0), 4 failed (1), 5 succeeded (None).
    assert calls == 5


@respx.mock
def test_librarything_clean_empty_200_completes_as_empty(database, monkeypatch):
    from afterword_engine.association_sources.librarything import (
        LIBRARYTHING_METADATA_PROVIDER,
        LIBRARYTHING_PROVIDER,
        LibraryThingProvider,
    )

    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )
    respx.get("https://93.184.216.34/search.json").mock(
        return_value=httpx.Response(200, json={"docs": []})
    )

    class FixtureLibraryThingClient:
        async def recommendations(self, _isbns, **_kwargs):
            return {
                "request": [{"isbn": "9781111111111", "work": "seed-work"}],
                "recommendations": [
                    {
                        "rank": i,
                        "work": f"rec-work-{i}",
                        "fromworks": ["seed-work"],
                        "isbns": [f"97800000004{i:02d}"],
                    }
                    for i in range(1, 4)
                ],
            }

    provider = LibraryThingProvider(
        "fixture-key",
        client=FixtureLibraryThingClient(),
        metadata_client=OpenLibraryClient(
            rate_limiter=RateLimiter(0),
            request_provider=LIBRARYTHING_METADATA_PROVIDER,
        ),
    )
    reads = [
        {
            "id": 1,
            "title": "Seed Book",
            "author": "Seed Author",
            "rating": 5,
            "isbn": "9781111111111",
        }
    ]

    result = asyncio.run(run_association_provider(provider, reads, persist=True))

    assert result.status == "complete"
    assert result.edges == 0
    assert row(
        "SELECT status,error FROM association_runs WHERE provider=?",
        (LIBRARYTHING_PROVIDER,),
    ) == {
        "status": "complete",
        "error": None,
    }
    assert row(
        "SELECT last_status FROM sources WHERE url=?",
        (f"association://{LIBRARYTHING_PROVIDER}",),
    ) == {"last_status": "empty:0"}


def _insert_read_with_metadata(
    *,
    title: str,
    author: str,
    rating: int = 5,
    isbn: str = "",
    verified_work_id: str,
    identity_provider: str = "openlibrary",
    identity_provider_id: str | None = None,
    stale_hash: bool = False,
) -> int:
    from afterword_engine.identity import read_metadata_identity_hash

    with transaction() as con:
        read_id = con.execute(
            "INSERT INTO reads(title,author,rating,isbn,source) VALUES(?,?,?,?,'test')",
            (title, author, rating, isbn),
        ).lastrowid
        assert read_id is not None
        read_row = dict(con.execute("SELECT * FROM reads WHERE id=?", (read_id,)).fetchone())
        identity_hash = (
            "stale-identity-hash"
            if stale_hash
            else read_metadata_identity_hash(read_row)
        )
        con.execute(
            "INSERT INTO read_metadata(read_id,verified_work_id,identity_provider,"
            "identity_provider_id,identity_hash) VALUES(?,?,?,?,?)",
            (
                read_id,
                verified_work_id,
                identity_provider,
                verified_work_id if identity_provider_id is None else identity_provider_id,
                identity_hash,
            ),
        )
    return int(read_id)


def test_load_association_job_inputs_projects_fresh_verified_work_ids_and_ignores_stale(
    database,
):
    from afterword_engine.main import _load_association_job_inputs

    with transaction() as con:
        con.execute("DELETE FROM reads")

    fresh_id = _insert_read_with_metadata(
        title="The Three-Body Problem",
        author="Cixin Liu",
        isbn="9780765382030",
        verified_work_id="OL17352669W",
    )
    stale_id = _insert_read_with_metadata(
        title="Dune",
        author="Frank Herbert",
        isbn="9780441172719",
        verified_work_id="OL893415W",
        stale_hash=True,
    )

    provider_settings, loaded_reads = _load_association_job_inputs()

    assert "openlibrary_enabled" in provider_settings
    by_id = {int(item["id"]): item for item in loaded_reads}
    assert by_id[fresh_id].get("quality_work_id") == "/works/OL17352669W"
    assert by_id[fresh_id].get("quality_provider") == "openlibrary"
    assert by_id[stale_id].get("quality_work_id") is None
    assert by_id[stale_id].get("quality_provider") is None


def test_load_association_job_inputs_empty_reads_skips_metadata_query(
    database, monkeypatch
):
    from afterword_engine import main as engine_main

    with transaction() as con:
        con.execute("DELETE FROM reads")

    def fail_if_called(_con):
        raise AssertionError("read_metadata should not be queried when reads is empty")

    monkeypatch.setattr(
        engine_main, "load_verified_read_metadata_rows_in_connection", fail_if_called
    )

    provider_settings, loaded_reads = engine_main._load_association_job_inputs()

    assert "openlibrary_enabled" in provider_settings
    assert loaded_reads == []


def test_openlibrary_provider_suppresses_translated_edition_via_loaded_job_inputs(
    database,
):
    from afterword_engine.main import _load_association_job_inputs

    with transaction() as con:
        con.execute("DELETE FROM reads")

    _insert_read_with_metadata(
        title="The Three-Body Problem",
        author="Cixin Liu",
        isbn="9780765382030",
        verified_work_id="OL17352669W",
    )
    _, reads = _load_association_job_inputs()

    class FixtureClient:
        async def get_json(self, path, params=None):
            if path == "/search.json":
                return {
                    "docs": [
                        {
                            "key": "/works/OL17352669W",
                            "title": "The Three-Body Problem",
                            "author_name": ["Cixin Liu"],
                        }
                    ]
                }
            if path == "/works/OL17352669W/lists.json":
                return {
                    "entries": [
                        {
                            "url": "/people/reader/lists/OL99L",
                            "name": "Sci-Fi Favorites",
                            "seed_count": 3,
                        }
                    ]
                }
            if path == "/people/reader/lists/OL99L/seeds.json":
                return {
                    "entries": [
                        {
                            "key": "/works/OL17352669W",
                            "title": "San Ti",
                            "authors": [{"name": "Liu Cixin"}],
                        },
                        {
                            "key": "/works/OL999999W",
                            "title": "The Dark Forest",
                            "authors": [{"name": "Cixin Liu"}],
                        },
                    ]
                }
            raise AssertionError(f"unexpected Open Library path: {path}")

    provider = OpenLibraryListProvider(
        client=FixtureClient(), max_seeds=1, max_lists_per_seed=1
    )

    result = asyncio.run(provider.collect(reads))

    assert [(item.title, item.author, item.external_id) for item in result] == [
        ("The Dark Forest", "Cixin Liu", "/works/OL999999W")
    ]


def test_librarything_provider_suppresses_translated_edition_via_loaded_job_inputs(
    database,
):
    from afterword_engine.association_sources.librarything import LibraryThingProvider
    from afterword_engine.main import _load_association_job_inputs

    with transaction() as con:
        con.execute("DELETE FROM reads")

    _insert_read_with_metadata(
        title="The Three-Body Problem",
        author="Cixin Liu",
        isbn="9780765382030",
        verified_work_id="OL17352669W",
    )
    _, reads = _load_association_job_inputs()

    class FixtureLibraryThingClient:
        async def recommendations(self, _isbns, **_kwargs):
            return {
                "request": [{"isbn": "9780765382030", "work": "seed-work"}],
                "recommendations": [
                    {
                        "rank": 1,
                        "work": "translated-work",
                        "fromworks": ["seed-work"],
                        "isbns": ["9787536692930"],
                    },
                    {
                        "rank": 2,
                        "work": "unread-work",
                        "fromworks": ["seed-work"],
                        "isbns": ["9780765386694"],
                    },
                ],
            }

    class FixtureMetadataClient:
        async def get_json(self, _path, params=None):
            isbn = (params or {}).get("isbn")
            if isbn == "9787536692930":
                return {
                    "docs": [
                        {
                            "key": "/works/OL17352669W",
                            "title": "San Ti",
                            "author_name": ["Liu Cixin"],
                        }
                    ]
                }
            if isbn == "9780765386694":
                return {
                    "docs": [
                        {
                            "key": "/works/OL999999W",
                            "title": "The Dark Forest",
                            "author_name": ["Cixin Liu"],
                        }
                    ]
                }
            return {"docs": []}

    provider = LibraryThingProvider(
        "fixture-key",
        client=FixtureLibraryThingClient(),
        metadata_client=FixtureMetadataClient(),
    )

    result = asyncio.run(provider.collect(reads))

    assert [(item.title, item.author) for item in result] == [
        ("The Dark Forest", "Cixin Liu")
    ]



