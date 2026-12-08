import asyncio
import socket
import uuid

import httpx
import pytest
import respx

from afterword_engine import ingestion, main, profiles
from afterword_engine.config import settings
from afterword_engine.database import (
    RestoreEpochError,
    connect,
    initialize,
    transaction,
)
from afterword_engine.tenancy import profile_scope


def _fresh_cred() -> str:
    return f"cred-{uuid.uuid4().hex}"


def _rss_for(title: str, author: str, host: str, description: str = "") -> str:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>{title}</title>
        <author>{author}</author>
        <description>{description}</description>
        <link>https://{host}/book</link>
      </item>
    </channel></rss>"""


@pytest.fixture
def isolated_env(tmp_path, monkeypatch):
    db_path = tmp_path / "data" / "afterword.db"
    backup_dir = tmp_path / "backups"
    monkeypatch.setattr(settings, "db", str(db_path))
    monkeypatch.setattr(settings, "backup_dir", str(backup_dir))
    monkeypatch.setattr(settings, "source_sync_interval_hours", 24)
    profiles.initialize_auth()
    return tmp_path


@pytest.mark.parametrize("job_kind", ["sync", "sync_due"])
def test_bounded_sliding_window_caps_tasks_and_buffered_payloads_to_concurrency(
    isolated_env, monkeypatch, job_kind
):
    """Syncing N > SOURCE_SYNC_CONCURRENCY sources never allocates more than
    SOURCE_SYNC_CONCURRENCY active tasks or holds more than SOURCE_SYNC_CONCURRENCY
    parsed payloads in RAM at once, and waits for an earlier commit before fetching beyond the window.
    """
    acct = profiles.create_account(f"window-{job_kind}", _fresh_cred())
    with profile_scope(acct["profile_id"]):
        initialize(seed_demo=False)
        with transaction() as con:
            con.execute("UPDATE sources SET enabled=0")
            for idx in range(12):
                con.execute(
                    "INSERT INTO sources(name,url,enabled,lifecycle) VALUES(?,?,1,'permanent')",
                    (f"Window Feed {idx}", f"https://win-{idx}.example.test/books.xml"),
                )

    concurrency = 3
    monkeypatch.setattr(ingestion, "SOURCE_SYNC_CONCURRENCY", concurrency)

    active_payloads = 0
    peak_payloads = 0
    started_urls: list[str] = []
    committed_urls: list[str] = []
    release_first_commit = asyncio.Event()
    first_window_fetched = asyncio.Event()

    async def fake_fetch_and_parse(
        url: str, *, include_resolved_url: bool = False, **_kwargs
    ):
        nonlocal active_payloads, peak_payloads
        started_urls.append(url)
        active_payloads += 1
        peak_payloads = max(peak_payloads, active_payloads)
        if len(started_urls) == concurrency:
            first_window_fetched.set()
        await asyncio.sleep(0.01)
        idx = url.split("win-")[1].split(".")[0]
        return (
            "application/rss+xml",
            [
                {
                    "title": f"Bounded Book {idx}",
                    "author": f"Author {idx}",
                    "description": f"Synopsis {idx}",
                    "source_url": url,
                }
            ],
            url,
        )

    original_finalize = ingestion._finalize_scanned_source_items

    def tracking_finalize(source, items, remaining_items, raw_count, resolved_url=None):
        nonlocal active_payloads
        committed_urls.append(source["url"])
        try:
            return original_finalize(
                source, items, remaining_items, raw_count, resolved_url
            )
        finally:
            active_payloads -= 1

    original_wait_gate = ingestion._wait_for_source_commit_gate

    async def gated_wait_for_commit():
        await original_wait_gate()
        if not release_first_commit.is_set():
            await release_first_commit.wait()

    async def noop_enrich(items, **_kwargs):
        return items

    async def no_metadata():
        return 0

    async def no_audit(*, only_pending=False, limit=None):
        return {"audited": 0, "accepted": 0, "quarantine": 0, "rejected": 0, "enriched": 0}

    monkeypatch.setattr(ingestion, "_fetch_and_parse_source", fake_fetch_and_parse)
    monkeypatch.setattr(ingestion, "_finalize_scanned_source_items", tracking_finalize)
    monkeypatch.setattr(ingestion, "_wait_for_source_commit_gate", gated_wait_for_commit)
    monkeypatch.setattr(ingestion, "enrich_penguin_random_house_items", noop_enrich)
    monkeypatch.setattr(ingestion, "enrich_book_metadata", noop_enrich)
    monkeypatch.setattr(main, "refresh_missing_candidate_metadata", no_metadata)
    monkeypatch.setattr(main, "audit_candidates", no_audit)
    monkeypatch.setattr(
        main,
        "_score_all_for_current_settings",
        lambda: asyncio.sleep(0, result=(0, False)),
    )

    async def run():
        with profile_scope(acct["profile_id"]):
            sync_task = asyncio.create_task(main.handle_job(job_kind))
            await asyncio.wait_for(first_window_fetched.wait(), timeout=2.0)
            # Give the event loop a few beats to prove sources beyond the window are NOT fetched yet.
            await asyncio.sleep(0.05)
            assert len(started_urls) == concurrency
            assert peak_payloads == concurrency
            assert committed_urls == []

            # Now allow commits to proceed and finish all 12 sources.
            release_first_commit.set()
            return await asyncio.wait_for(sync_task, timeout=5.0)

    result = asyncio.run(run())

    assert result["collected"] == 12
    assert result["errors"] == []
    assert peak_payloads <= concurrency
    assert active_payloads == 0
    assert committed_urls == [
        f"https://win-{idx}.example.test/books.xml" for idx in range(12)
    ]


@respx.mock
def test_enrichment_runs_before_commit_gate_with_bounded_semaphore_and_persists_before_scoring(
    isolated_env, monkeypatch
):
    """Remote metadata enrichment runs ahead of _wait_for_source_commit_gate under
    SOURCE_ENRICHMENT_CONCURRENCY so a slow enrichment on source 0 does not block
    enrichment of later sources, commits remain strictly ordered, and enriched
    metadata is persisted before post-sync scoring runs.
    """
    acct = profiles.create_account("enrich-order", _fresh_cred())
    with profile_scope(acct["profile_id"]):
        initialize(seed_demo=False)
        with transaction() as con:
            con.execute("UPDATE sources SET enabled=0")
            for idx in range(4):
                con.execute(
                    "INSERT INTO sources(name,url,enabled,lifecycle) VALUES(?,?,1,'permanent')",
                    (f"Enrich Feed {idx}", f"https://enrich-{idx}.example.test/books.xml"),
                )

    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )
    monkeypatch.setattr(ingestion, "SOURCE_SYNC_CONCURRENCY", 4)
    monkeypatch.setattr(ingestion, "SOURCE_ENRICHMENT_CONCURRENCY", 2)

    source0_enrichment_started = asyncio.Event()
    source1_enrichment_finished = asyncio.Event()
    release_source0_enrichment = asyncio.Event()

    in_flight_enrichment = 0
    peak_enrichment = 0
    commit_order: list[str] = []
    descriptions_seen_at_scoring: dict[str, str] = {}

    async def fake_prh(items):
        return items

    async def fake_enrich(items, **_kwargs):
        nonlocal in_flight_enrichment, peak_enrichment
        in_flight_enrichment += 1
        peak_enrichment = max(peak_enrichment, in_flight_enrichment)
        try:
            title = items[0]["title"]
            if title == "Book 0":
                source0_enrichment_started.set()
                # Source 0 stays in slow enrichment until source 1 finishes enrichment!
                await asyncio.wait_for(release_source0_enrichment.wait(), timeout=2.0)
            else:
                await asyncio.sleep(0.02)
            enriched = [
                {
                    **item,
                    "description": f"Enriched synopsis for {item['title']}",
                    "genres": ["Science Fiction"],
                }
                for item in items
            ]
            if title == "Book 1":
                source1_enrichment_finished.set()
            return enriched
        finally:
            in_flight_enrichment -= 1

    original_finalize = ingestion._finalize_scanned_source_items

    def tracking_finalize(source, items, remaining_items, raw_count, resolved_url=None):
        commit_order.append(source["name"])
        return original_finalize(
            source, items, remaining_items, raw_count, resolved_url
        )

    async def capturing_score_all():
        with connect() as con:
            for rec in con.execute(
                "SELECT title, description FROM candidates ORDER BY title"
            ).fetchall():
                descriptions_seen_at_scoring[rec["title"]] = rec["description"]
        return len(descriptions_seen_at_scoring), False

    async def no_metadata():
        return 0

    async def no_audit(*, only_pending=False, limit=None):
        return {"audited": 0, "accepted": 0, "quarantine": 0, "rejected": 0, "enriched": 0}

    monkeypatch.setattr(ingestion, "enrich_penguin_random_house_items", fake_prh)
    monkeypatch.setattr(ingestion, "enrich_book_metadata", fake_enrich)
    monkeypatch.setattr(ingestion, "_finalize_scanned_source_items", tracking_finalize)
    monkeypatch.setattr(main, "refresh_missing_candidate_metadata", no_metadata)
    monkeypatch.setattr(main, "audit_candidates", no_audit)
    monkeypatch.setattr(main, "_score_all_for_current_settings", capturing_score_all)

    async def feed_side_effect(request: httpx.Request) -> httpx.Response:
        host = request.headers.get("Host", "")
        idx = host.split("enrich-")[1].split(".")[0]
        return httpx.Response(
            200,
            text=_rss_for(f"Book {idx}", f"Author {idx}", host),
            headers={"content-type": "application/rss+xml"},
        )

    respx.get("https://93.184.216.34/books.xml").mock(side_effect=feed_side_effect)

    async def run():
        with profile_scope(acct["profile_id"]):
            sync_task = asyncio.create_task(main.handle_job("sync"))
            await asyncio.wait_for(source0_enrichment_started.wait(), timeout=2.0)
            # Source 1 MUST finish remote enrichment while Source 0 is still enriching,
            # proving enrichment runs ahead of commit_gate!
            await asyncio.wait_for(source1_enrichment_finished.wait(), timeout=2.0)
            # Neither Source 0 nor Source 1 has finalized yet because Source 0 hasn't
            # finished enriching to release commit_gate[1].
            assert commit_order == []
            release_source0_enrichment.set()
            return await asyncio.wait_for(sync_task, timeout=5.0)

    result = asyncio.run(run())

    assert result["collected"] == 4
    assert result["errors"] == []
    assert peak_enrichment == 2
    assert commit_order == [f"Enrich Feed {idx}" for idx in range(4)]
    assert descriptions_seen_at_scoring == {
        f"Book {idx}": f"Enriched synopsis for Book {idx}" for idx in range(4)
    }


def test_batched_scan_source_persists_completed_chunks_before_mid_scan_cancellation(
    isolated_env, monkeypatch
):
    """Cancelling a batched sync mid-scan preserves enriched chunks that completed
    before cancellation instead of losing them by deferring writes to the commit gate.
    """
    acct = profiles.create_account("cancel-chunks", _fresh_cred())
    with profile_scope(acct["profile_id"]):
        initialize(seed_demo=False)
        with transaction() as con:
            con.execute("UPDATE sources SET enabled=0")
            con.execute(
                "INSERT INTO sources(name,url,enabled,lifecycle) VALUES(?,?,1,'permanent')",
                ("Chunked Feed", "https://chunked.example.test/books.xml"),
            )

    monkeypatch.setattr(ingestion, "SOURCE_METADATA_ENRICHMENT_BATCH_SIZE", 2)
    monkeypatch.setattr(ingestion, "SOURCE_METADATA_ENRICHMENT_MAX_BATCHES", 4)

    async def fake_fetch_and_parse(
        url: str, *, include_resolved_url: bool = False, **_kwargs
    ):
        items = [
            {
                "title": f"Chunked Book {idx}",
                "author": f"Chunk Author {idx}",
                "description": "",
                "source_url": f"https://chunked.example.test/book-{idx}",
            }
            for idx in range(4)
        ]
        if include_resolved_url:
            return ("application/rss+xml", items, url)
        return ("application/rss+xml", items)

    second_chunk_started = asyncio.Event()
    batch_calls = 0

    async def fake_prh(items):
        return items

    async def fake_enrich(items, **_kwargs):
        nonlocal batch_calls
        batch_calls += 1
        if batch_calls == 2:
            second_chunk_started.set()
            await asyncio.sleep(10.0)
        return [
            {
                **item,
                "description": f"Persisted chunk synopsis for {item['title']}",
                "genres": ["Literary Fiction"],
            }
            for item in items
        ]

    monkeypatch.setattr(ingestion, "_fetch_and_parse_source", fake_fetch_and_parse)
    monkeypatch.setattr(ingestion, "enrich_penguin_random_house_items", fake_prh)
    monkeypatch.setattr(ingestion, "enrich_book_metadata", fake_enrich)

    async def run():
        with profile_scope(acct["profile_id"]):
            sync_task = asyncio.create_task(main.handle_job("sync"))
            await asyncio.wait_for(second_chunk_started.wait(), timeout=2.0)
            sync_task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await sync_task

    asyncio.run(run())

    with profile_scope(acct["profile_id"]):
        with connect() as con:
            saved = {
                rec["title"]: (rec["description"], rec["metadata_checked_at"])
                for rec in con.execute(
                    "SELECT c.title, c.description, q.metadata_checked_at "
                    "FROM candidates c JOIN candidate_quality q ON q.candidate_id=c.id "
                    "ORDER BY c.title"
                ).fetchall()
            }

    assert len(saved) == 2
    for title, (description, checked_at) in saved.items():
        assert description == f"Persisted chunk synopsis for {title}"
        assert checked_at


def test_sync_cancels_in_flight_source_tasks_cleanly_on_restore_epoch_error(
    isolated_env, monkeypatch
):
    """A RestoreEpochError from one source cancels all remaining in-flight source
    tasks cleanly so no orphaned background writes continue.
    """
    acct = profiles.create_account("cancel-sync", _fresh_cred())
    with profile_scope(acct["profile_id"]):
        initialize(seed_demo=False)
        with transaction() as con:
            con.execute("UPDATE sources SET enabled=0")
            for idx in range(6):
                con.execute(
                    "INSERT INTO sources(name,url,enabled,lifecycle) VALUES(?,?,1,'permanent')",
                    (f"Cancel Feed {idx}", f"https://cancel-{idx}.example.test/books.xml"),
                )

    monkeypatch.setattr(ingestion, "SOURCE_SYNC_CONCURRENCY", 3)
    cancelled_sources: list[str] = []
    started_sources: list[str] = []
    all_window_started = asyncio.Event()

    async def fake_scan_source(source):
        started_sources.append(source["name"])
        if len(started_sources) == 3:
            all_window_started.set()
        if source["name"] == "Cancel Feed 0":
            await asyncio.wait_for(all_window_started.wait(), timeout=2.0)
            raise RestoreEpochError("Restore epoch advanced mid-sync")
        try:
            await asyncio.sleep(10.0)
        except asyncio.CancelledError:
            cancelled_sources.append(source["name"])
            raise
        return 1

    monkeypatch.setattr(main, "scan_source", fake_scan_source)

    async def run():
        with profile_scope(acct["profile_id"]):
            with pytest.raises(RestoreEpochError):
                await main.handle_job("sync")

    asyncio.run(run())

    # Only the 3 sources in the active window were ever started; sources 3..5 were never allocated.
    assert len(started_sources) == 3
    assert set(cancelled_sources) == {"Cancel Feed 1", "Cancel Feed 2"}
