"""Tests for bounded subprocess-pool source parsing, event-loop responsiveness, and DOM deduplication."""

from __future__ import annotations

import asyncio
import html
import json
import os
import re
import statistics
import threading
import time
import uuid
from pathlib import Path

import httpx
import pytest
from bs4 import BeautifulSoup

from afterword_engine import ingestion, main, profiles
from afterword_engine.config import settings
from afterword_engine.database import initialize, row, rows, transaction
from afterword_engine.tenancy import profile_scope


def _fresh_cred() -> str:
    return f"cred-{uuid.uuid4().hex}"


@pytest.fixture()
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    db_path = tmp_path / "afterword.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    monkeypatch.setattr(settings, "backup_dir", str(tmp_path / "backups"))
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)
    profiles.initialize_auth()
    if profiles.account_count() == 0:
        profiles.create_first_admin("owner", _fresh_cred())
    initialize(seed_demo=False)
    return tmp_path


def _session_headers(account_id: str, profile_id: str | None = None) -> dict[str, str]:
    profiles.update_password(account_id, _fresh_cred())
    created = profiles.create_session(account_id)
    session_val = created[0] if isinstance(created, tuple) else created["token"]
    headers = {"x-bookward-session": session_val}
    if profile_id:
        headers["x-bookward-profile"] = profile_id
    return headers


def _legacy_clean_text(value, limit: int = 4000) -> str:
    text = BeautifulSoup(html.unescape(str(value or "")), "html.parser").get_text(
        " ", strip=True
    )
    return re.sub(r"\s+", " ", text).strip()[:limit]


def _build_rss_feed(count: int, *, prefix: str = "RSS") -> bytes:
    entries = []
    for idx in range(count):
        isbn_base = f"9780306406{idx % 1000:03d}"
        # Compute valid EAN-13 check digit so ISBN parsing exercises full item path.
        digits = [int(ch) for ch in isbn_base[:12]]
        checksum = (10 - (sum(d * (1 if i % 2 == 0 else 3) for i, d in enumerate(digits)) % 10)) % 10
        isbn13 = f"{isbn_base[:12]}{checksum}"
        entries.append(
            f"""<item>
              <title>{prefix} Book {idx} &amp;amp; Co.</title>
              <author_name>Author {idx} &amp;#39;Writer&amp;#39;</author_name>
              <link>https://feeds.example.test/books/{idx}</link>
              <isbn13>{isbn13}</isbn13>
              <book_published>2025-0{(idx % 9) + 1}-15</book_published>
              <category>Science Fiction</category>
              <category>Book Reviews</category>
              <description>&lt;p&gt;Detailed synopsis for {prefix} volume {idx} exploring distant worlds &amp;amp; memory.&lt;/p&gt;</description>
            </item>"""
        )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<rss version="2.0"><channel><title>{prefix}</title>{"".join(entries)}</channel></rss>'
    ).encode("utf-8")


async def _run_with_ticker(coro):
    task = asyncio.create_task(coro)
    stalls_ms: list[float] = []
    loop = asyncio.get_running_loop()

    async def ticker():
        while not task.done():
            started = loop.time()
            await asyncio.sleep(0.005)
            stalls_ms.append(max(0.0, (loop.time() - started) * 1000.0 - 5.0))

    ticker_task = asyncio.create_task(ticker())
    try:
        result = await task
    finally:
        await ticker_task
    median_stall_ms = statistics.median(stalls_ms) if stalls_ms else 0.0
    return result, len(stalls_ms), median_stall_ms


def _pid_is_gone(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False
    return False


def test_source_parse_worker_pool_is_bounded_and_offloads_to_subprocesses(
    isolated_env, monkeypatch
):
    assert ingestion.SOURCE_PARSE_WORKER_CONCURRENCY == 2
    assert not hasattr(ingestion, "_SOURCE_PARSE_EXECUTOR")
    assert not hasattr(ingestion, "_resolve_subprocess_parse_op")
    assert ingestion.SOURCE_PARSE_WORKER_MAX_QUEUE > 0
    assert settings.source_parse_timeout_seconds == 30.0

    ingestion.shutdown_source_parse_pool(wait=True)
    try:
        acct = profiles.create_account("sync-fanout", _fresh_cred())
        feed_payloads = {
            f"https://feeds.example.test/source-{idx}.xml": _build_rss_feed(
                60, prefix=f"Fanout-{idx}"
            )
            for idx in range(8)
        }

        with profile_scope(acct["profile_id"]):
            initialize(seed_demo=False)
            source_rows = []
            with transaction() as con:
                for idx, url in enumerate(feed_payloads):
                    sid = con.execute(
                        "INSERT INTO sources(name, url, enabled) VALUES(?, ?, 1)",
                        (f"Fanout {idx}", url),
                    ).lastrowid
                    source_rows.append(
                        {"id": sid, "name": f"Fanout {idx}", "url": url, "filters": "{}"}
                    )

        lock = threading.Lock()
        active_executes = 0
        peak_active_executes = 0
        observed_pool_pids: set[int] = set()
        fetch_threads: list[int] = []

        pool = ingestion._get_source_parse_pool()
        original_execute_sync = pool.execute_sync

        def tracked_execute_sync(*args, **kwargs):
            nonlocal active_executes, peak_active_executes
            with lock:
                active_executes += 1
                peak_active_executes = max(peak_active_executes, active_executes)
            try:
                result = original_execute_sync(*args, **kwargs)
                observed_pool_pids.update(pool.active_pids())
                return result
            finally:
                with lock:
                    active_executes -= 1

        async def fake_fetch_bytes(url: str, **_kwargs):
            fetch_threads.append(threading.get_ident())
            return feed_payloads[url], "application/rss+xml", url, url

        async def noop_enrich(items, **_kwargs):
            return items

        monkeypatch.setattr(pool, "execute_sync", tracked_execute_sync)
        monkeypatch.setattr(ingestion, "fetch_bytes", fake_fetch_bytes)
        monkeypatch.setattr(ingestion, "enrich_book_metadata", noop_enrich)
        monkeypatch.setattr(
            ingestion,
            "enrich_penguin_random_house_items",
            noop_enrich,
        )

        async def run_eight_way_sync():
            loop_thread = threading.get_ident()
            transport = httpx.ASGITransport(app=main.app)
            health_latencies_ms: list[float] = []
            running = True
            loop = asyncio.get_running_loop()

            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                await client.get("/api/health")

                async def probe_health():
                    while running:
                        started = loop.time()
                        resp = await client.get("/api/health")
                        assert resp.status_code == 200
                        assert resp.json() == {"ok": True}
                        health_latencies_ms.append((loop.time() - started) * 1000.0)
                        await asyncio.sleep(0.01)

                async def sync_all():
                    with profile_scope(acct["profile_id"]):
                        async with ingestion.source_sync_context(len(source_rows)) as batch:

                            async def scan_one(index: int, source: dict):
                                async with batch.source_slot(index):
                                    return await ingestion.scan_source(source)

                            return await asyncio.gather(
                                *(
                                    scan_one(idx, src)
                                    for idx, src in enumerate(source_rows)
                                )
                            )

                health_task = asyncio.create_task(probe_health())
                try:
                    counts, ticks, median_stall_ms = await _run_with_ticker(sync_all())
                finally:
                    running = False
                    await health_task

            return loop_thread, counts, ticks, median_stall_ms, health_latencies_ms

        (
            loop_thread,
            counts,
            ticks,
            median_stall_ms,
            health_latencies_ms,
        ) = asyncio.run(run_eight_way_sync())

        assert counts == [60] * 8
        assert all(tid == loop_thread for tid in fetch_threads)
        assert peak_active_executes <= ingestion.SOURCE_PARSE_WORKER_CONCURRENCY
        assert observed_pool_pids
        assert all(pid != os.getpid() for pid in observed_pool_pids)
        assert len(observed_pool_pids) <= ingestion.SOURCE_PARSE_WORKER_CONCURRENCY
        assert ticks >= 5
        assert median_stall_ms < 250.0
        assert health_latencies_ms and statistics.median(health_latencies_ms) < 250.0
    finally:
        ingestion.shutdown_source_parse_pool(wait=True)


def test_preview_source_and_api_endpoint_parse_off_event_loop_and_keep_cross_profile_responsive(
    isolated_env, monkeypatch
):
    ingestion.shutdown_source_parse_pool(wait=True)
    try:
        alice = profiles.create_account("preview-alice", _fresh_cred())
        bob = profiles.create_account("preview-bob", _fresh_cred())
        with profile_scope(alice["profile_id"]):
            initialize(seed_demo=False)
        with profile_scope(bob["profile_id"]):
            initialize(seed_demo=False)
        alice_headers = _session_headers(alice["id"], alice["profile_id"])
        bob_headers = _session_headers(bob["id"], bob["profile_id"])

        rss_bytes = _build_rss_feed(80, prefix="Preview")

        async def fake_fetch_bytes(url: str, **_kwargs):
            return (
                rss_bytes,
                "application/rss+xml",
                "https://feeds.example.test/canonical.xml#frag",
                "https://feeds.example.test/canonical.xml#frag",
            )

        monkeypatch.setattr(ingestion, "fetch_bytes", fake_fetch_bytes)

        async def run():
            transport = httpx.ASGITransport(app=main.app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                await client.get("/api/health")

                # Direct preview_source with ticker + ContextVar verification
                async def preview_and_read_contextvar():
                    payload = await ingestion.preview_source(
                        "https://feeds.example.test/start.xml"
                    )
                    return payload, ingestion._LAST_SOURCE_PARSE_URL.get()

                with profile_scope(alice["profile_id"]):
                    (
                        (preview_payload, observed_last_parse_url),
                        ticks,
                        median_stall_ms,
                    ) = await _run_with_ticker(preview_and_read_contextvar())

                worker_pids = ingestion._get_source_parse_pool().active_pids()

                # Concurrent POST /api/sources/preview on Alice while Bob queries /api/sources and /api/health
                async def invoke_endpoint_with_concurrent_requests():
                    preview_task = asyncio.create_task(
                        client.post(
                            "/api/sources/preview",
                            headers=alice_headers,
                            json={"url": "https://feeds.example.test/start.xml"},
                        )
                    )
                    await asyncio.sleep(0.01)
                    bob_sources, health_resp = await asyncio.gather(
                        client.get("/api/sources", headers=bob_headers),
                        client.get("/api/health"),
                    )
                    preview_resp = await preview_task
                    return preview_resp, bob_sources, health_resp

                (
                    (preview_resp, bob_sources, health_resp),
                    endpoint_ticks,
                    endpoint_median_stall_ms,
                ) = await _run_with_ticker(invoke_endpoint_with_concurrent_requests())

            return (
                worker_pids,
                preview_payload,
                observed_last_parse_url,
                ticks,
                median_stall_ms,
                preview_resp,
                bob_sources,
                health_resp,
                endpoint_ticks,
                endpoint_median_stall_ms,
            )

        (
            worker_pids,
            preview_payload,
            observed_last_parse_url,
            ticks,
            median_stall_ms,
            preview_resp,
            bob_sources,
            health_resp,
            endpoint_ticks,
            endpoint_median_stall_ms,
        ) = asyncio.run(run())

        assert worker_pids and all(pid != os.getpid() for pid in worker_pids)
        assert ticks >= 1
        assert endpoint_ticks >= 1
        assert median_stall_ms < 250.0
        assert endpoint_median_stall_ms < 250.0
        assert observed_last_parse_url == "https://feeds.example.test/canonical.xml"
        assert preview_payload["url"] == "https://feeds.example.test/canonical.xml"
        assert preview_payload["count"] == 80
        assert preview_resp.status_code == 200
        assert preview_resp.json() == preview_payload
        assert bob_sources.status_code == 200
        assert health_resp.status_code == 200
        assert health_resp.json() == {"ok": True}
    finally:
        ingestion.shutdown_source_parse_pool(wait=True)


def test_enrich_goodreads_blog_items_parses_tooltips_off_event_loop(monkeypatch):
    ingestion.shutdown_source_parse_pool(wait=True)
    try:
        items = [
            {
                "title": f"Card Title {idx}",
                "author": "Unknown author",
                "description": "",
                "cover_url": "",
                "source_url": f"https://www.goodreads.com/book/show/{1000 + idx}-book-{idx}",
                "release_date": None,
                "date_kind": "source",
                "genres": ["Fiction"],
            }
            for idx in range(40)
        ]
        tooltips = {
            f"Book.{1000 + idx}": (
                f'<div><h2><a class="readable" href="/book/show/{1000 + idx}-canonical">'
                f"Tooltip Title {idx} &amp;amp; Edition</a></h2>"
                f'<a class="authorName">Ada Author {idx}</a>'
                f'<div class="bookRatingAndPublishing">Published 2024 by Press</div>'
                f'<div id="bookBullets"><span>Rich synopsis for Goodreads book {idx} '
                f"with enough narrative detail to clear tooltip length checks cleanly.</span></div></div>"
            )
            for idx in range(40)
        }

        http_threads: list[int] = []

        async def fake_tooltips(_client, resource_ids):
            http_threads.append(threading.get_ident())
            assert len(resource_ids) == 40
            return tooltips

        monkeypatch.setattr(ingestion, "_goodreads_tooltips", fake_tooltips)

        async def run():
            loop_thread = threading.get_ident()
            enriched, ticks, median_stall_ms = await _run_with_ticker(
                ingestion.enrich_goodreads_blog_items(items, client=object())
            )
            worker_pids = ingestion._get_source_parse_pool().active_pids()
            return loop_thread, enriched, ticks, median_stall_ms, worker_pids

        loop_thread, enriched, ticks, median_stall_ms, worker_pids = asyncio.run(run())

        assert http_threads == [loop_thread]
        assert worker_pids and all(pid != os.getpid() for pid in worker_pids)
        assert ticks >= 1
        assert median_stall_ms < 250.0
        assert enriched == ingestion._parse_goodreads_blog_tooltips(items, tooltips)
        assert enriched[0]["title"] == "Tooltip Title 0 & Edition"
        assert enriched[0]["author"] == "Ada Author 0"
        assert enriched[0]["release_date"] == "2024-01-01"
        assert enriched[0]["date_kind"] == "year"
    finally:
        ingestion.shutdown_source_parse_pool(wait=True)


def test_penguin_random_house_enrichment_offloads_and_parses_single_beautifulsoup_tree(
    isolated_env, monkeypatch
):
    product_url = "https://www.penguinrandomhouse.com/books/777777/the-glass-archive-by-claire-novak"
    product_html = b"""<!doctype html>
    <html>
      <head>
        <meta name="Tealium" data-book-title="The Glass Archive" data-book-authors="Claire Novak" data-book-isbn="9780306406157">
        <meta name="twitter:text:isbn" content="9780306406157">
        <script type="application/ld+json">
          {
            "@context": "https://schema.org",
            "@type": "Book",
            "name": "The Glass Archive",
            "author": {"@type": "Person", "name": "Claire Novak"},
            "image": "https://images1.penguinrandomhouse.com/cover/9780306406157",
            "datePublished": "2025-09-02",
            "genre": ["Literary Fiction", "Speculative Fiction"]
          }
        </script>
      </head>
      <body>
        <div id="book-description-copy">
          <div class="copy-height"><p>An archivist uncovers a vanished city &amp;amp; its secret history.</p></div>
        </div>
      </body>
    </html>"""

    # Verify directly that _parse_penguin_random_house_product_items parses exactly one BeautifulSoup tree.
    soup_calls = 0
    real_bs = ingestion.BeautifulSoup

    def counting_bs(markup, *args, **kwargs):
        nonlocal soup_calls
        soup_calls += 1
        return real_bs(markup, *args, **kwargs)

    with monkeypatch.context() as mp:
        mp.setattr(ingestion, "BeautifulSoup", counting_bs)
        direct_items = ingestion._parse_penguin_random_house_product_items(
            product_html, "text/html", product_url
        )
    assert soup_calls == 1
    assert len(direct_items) == 1

    # Now verify async enrichment and resolution offload to the real subprocess pool.
    ingestion.shutdown_source_parse_pool(wait=True)
    try:
        fetch_threads: list[int] = []

        async def fake_fetch(url: str, client=None):
            fetch_threads.append(threading.get_ident())
            assert url == product_url
            return product_html, "text/html"

        monkeypatch.setattr(ingestion, "fetch_bytes", fake_fetch)

        candidate_input = [
            {
                "title": "The Glass Archive",
                "author": "Claire Novak",
                "description": "",
                "cover_url": "",
                "source_url": product_url,
                "genres": [],
            }
        ]

        async def run():
            loop_thread = threading.get_ident()
            with profile_scope("legacy"):
                enriched, ticks, median_stall_ms = await _run_with_ticker(
                    ingestion.enrich_penguin_random_house_items(candidate_input)
                )
                resolved = await ingestion.resolve_penguin_random_house_product_description(
                    {
                        "title": "The Glass Archive",
                        "author": "Claire Novak",
                        "source_url": product_url,
                        "isbn13": "9780306406157",
                    }
                )
                worker_pids = ingestion._get_source_parse_pool().active_pids()
            return loop_thread, enriched, ticks, median_stall_ms, resolved, worker_pids

        (
            loop_thread,
            enriched,
            ticks,
            median_stall_ms,
            resolved,
            worker_pids,
        ) = asyncio.run(run())

        assert fetch_threads == [loop_thread, loop_thread]
        assert worker_pids and all(pid != os.getpid() for pid in worker_pids)
        assert ticks >= 1
        assert median_stall_ms < 250.0

        expected_description = "An archivist uncovers a vanished city & its secret history."
        assert enriched[0]["description"] == expected_description
        assert enriched[0]["isbn13"] == "9780306406157"
        assert enriched[0]["cover_url"] == "https://images1.penguinrandomhouse.com/cover/9780306406157"
        assert enriched[0]["release_date"] == "2025-09-02"
        assert enriched[0]["_description_provider"] == "penguinrandomhouse"
        assert resolved["description"] == expected_description
        assert resolved["isbn13"] == "9780306406157"
        assert resolved["isbn10"] == ""
    finally:
        ingestion.shutdown_source_parse_pool(wait=True)


def test_html_autodiscovery_reuses_single_soup_preserves_ssrf_validation_and_sets_parse_url(
    monkeypatch,
):
    landing_url = "https://journal.example.test/books"
    unsafe_feed = "https://blocked.example.test/private.xml"
    discovered_feed = "https://journal.example.test/feeds/books.xml"
    redirected_feed = "https://cdn.example.test/feeds/books-v2.xml#section"
    landing_html = f"""<!doctype html>
    <html>
      <head>
        <link rel="alternate" type="application/rss+xml" title="Private" href="{unsafe_feed}">
        <link rel="alternate" type="application/rss+xml" title="Books RSS" href="{discovered_feed}">
      </head>
      <body><h1>Editorial Notes</h1><p>Weekly essays without inline book cards.</p></body>
    </html>""".encode("utf-8")
    rss_bytes = _build_rss_feed(4, prefix="Discovered")

    # Verify single BeautifulSoup parse for landing HTML directly in _parse_initial_source_response.
    html_doc_parses = 0
    real_bs = ingestion.BeautifulSoup

    def counting_bs(markup, *args, **kwargs):
        nonlocal html_doc_parses
        if markup == landing_html:
            html_doc_parses += 1
        return real_bs(markup, *args, **kwargs)

    with monkeypatch.context() as mp:
        mp.setattr(ingestion, "BeautifulSoup", counting_bs)
        ingestion._parse_initial_source_response(
            landing_html, "text/html; charset=utf-8", landing_url, original_url=landing_url
        )
    assert html_doc_parses == 1

    # Verify full async autodiscovery path uses real subprocess pool + off-loop SSRF checks.
    ingestion.shutdown_source_parse_pool(wait=True)
    try:
        validator_calls: list[tuple[int, str]] = []
        fetch_calls: list[tuple[int, str]] = []

        def fake_validate(url: str) -> str:
            validator_calls.append((threading.get_ident(), url))
            if url == unsafe_feed:
                raise ValueError("Blocked non-public address")
            return url

        async def fake_fetch_bytes(url: str, **_kwargs):
            fetch_calls.append((threading.get_ident(), url))
            if url == landing_url:
                return landing_html, "text/html; charset=utf-8", landing_url, landing_url
            if url == discovered_feed:
                return rss_bytes, "application/rss+xml", redirected_feed, redirected_feed
            raise AssertionError(f"Unexpected URL fetched: {url}")

        monkeypatch.setattr(ingestion, "validate_public_url", fake_validate)
        monkeypatch.setattr(ingestion, "fetch_bytes", fake_fetch_bytes)

        async def run():
            loop_thread = threading.get_ident()
            ingestion._LAST_SOURCE_PARSE_URL.set("")
            content_type, items, resolved_url = await ingestion._fetch_and_parse_source(
                landing_url, include_resolved_url=True
            )
            last_parse_url = ingestion._LAST_SOURCE_PARSE_URL.get()
            worker_pids = ingestion._get_source_parse_pool().active_pids()
            return loop_thread, content_type, items, resolved_url, last_parse_url, worker_pids

        (
            loop_thread,
            content_type,
            items,
            resolved_url,
            last_parse_url,
            worker_pids,
        ) = asyncio.run(run())

        # Public URL validation ran off the event loop via asyncio.to_thread; HTTP fetches ran on the event loop; unsafe feed was never fetched.
        assert [url for _tid, url in validator_calls] == [
            discovered_feed,
            unsafe_feed,
        ]
        assert all(tid != loop_thread for tid, _url in validator_calls)
        assert fetch_calls == [
            (loop_thread, landing_url),
            (loop_thread, discovered_feed),
        ]
        assert worker_pids and all(pid != os.getpid() for pid in worker_pids)
        assert last_parse_url == "https://cdn.example.test/feeds/books-v2.xml"
        assert resolved_url == "https://cdn.example.test/feeds/books-v2.xml"
        assert content_type == "application/rss+xml"
        assert len(items) == 4
        assert items[0]["title"] == "Discovered Book 0 & Co."
    finally:
        ingestion.shutdown_source_parse_pool(wait=True)


def test_clean_text_skips_beautifulsoup_without_tags_and_matches_double_escaped_entities(
    monkeypatch,
):
    soup_calls = 0
    real_bs = ingestion.BeautifulSoup

    def counting_bs(*args, **kwargs):
        nonlocal soup_calls
        soup_calls += 1
        return real_bs(*args, **kwargs)

    monkeypatch.setattr(ingestion, "BeautifulSoup", counting_bs)

    plain_and_entity_inputs = [
        None,
        "",
        "   Plain   Title   ",
        "Barnes &amp; Noble",
        "Double &amp;amp; Ampersand",
        "Don&amp;#39;t Stop &amp;quot;Now&amp;quot;",
        "&amp;lt;b&amp;gt;Literal Tag Text&amp;lt;/b&amp;gt;",
        "5 &gt; 3 &amp;amp; 10 &gt; 2",
        "Line 1\r\nLine 2\t\xa0Line 3",
    ]
    for sample in plain_and_entity_inputs:
        before = soup_calls
        cleaned = ingestion._clean_text(sample)
        assert soup_calls == before, f"Expected no BeautifulSoup call for {sample!r}"
        assert cleaned == _legacy_clean_text(sample)

    html_inputs = [
        "<b>Bold</b> &amp;amp; <i>Italic</i>",
        "&lt;p&gt;Single-escaped paragraph &amp;amp; entity&lt;/p&gt;",
        "<i>T</i>he Tower",
        "5 < 10 and 10 > 5",
    ]
    for sample in html_inputs:
        cleaned = ingestion._clean_text(sample)
        assert cleaned == _legacy_clean_text(sample)
    assert soup_calls == len(html_inputs)

    # Parsed bs4.Tag without escaped '<' inside text also skips re-instantiating BeautifulSoup.
    doc = real_bs(
        '<div class="blurb"><p>First &amp;amp; paragraph.</p><p>Second line.</p></div>',
        "html.parser",
    )
    node = doc.select_one("div.blurb")
    assert node is not None
    before_tag = soup_calls
    assert ingestion._clean_text(node) == _legacy_clean_text(node)
    assert soup_calls == before_tag


def test_rss_atom_and_json_feed_outputs_match_direct_parsers_across_preview_and_scan(
    isolated_env, monkeypatch
):
    ingestion.shutdown_source_parse_pool(wait=True)
    try:
        rss_url = "https://feeds.example.test/rss.xml"
        atom_url = "https://feeds.example.test/atom.xml"
        json_url = "https://feeds.example.test/feed.json"

        rss_doc = _build_rss_feed(3, prefix="ParityRSS")
        atom_doc = b"""<?xml version="1.0" encoding="utf-8"?>
        <feed xmlns="http://www.w3.org/2005/Atom">
          <title>Atom Books</title>
          <entry>
            <title>The Quiet Observatory by Elena Vance</title>
            <link href="https://feeds.example.test/atom/quiet-observatory"/>
            <category term="Literary Fiction"/>
            <summary type="html">&lt;p&gt;A coastal astronomer catalogues vanishing stars &amp;amp; letters.&lt;/p&gt;</summary>
          </entry>
        </feed>"""
        json_doc = json.dumps(
            {
                "version": "https://jsonfeed.org/version/1.1",
                "title": "JSON Books",
                "items": [
                    {
                        "id": "jf-1",
                        "url": "https://feeds.example.test/json/northern-archive",
                        "title": "Northern Archive &amp; Notes",
                        "authors": [{"name": "Marcus Lind"}],
                        "summary": "Field dispatches from an Arctic library.",
                        "date_published": "2025-04-10",
                        "tags": ["History", "Nonfiction"],
                        "isbn13": "9780306406157",
                    }
                ],
            }
        ).encode("utf-8")

        payloads = {
            rss_url: (rss_doc, "application/rss+xml"),
            atom_url: (atom_doc, "application/atom+xml"),
            json_url: (json_doc, "application/feed+json"),
        }

        async def fake_fetch_bytes(url: str, **_kwargs):
            body, ctype = payloads[url]
            return body, ctype, url, url

        async def noop_enrich(items, **_kwargs):
            return items

        monkeypatch.setattr(ingestion, "fetch_bytes", fake_fetch_bytes)
        monkeypatch.setattr(ingestion, "enrich_book_metadata", noop_enrich)
        monkeypatch.setattr(
            ingestion, "enrich_penguin_random_house_items", noop_enrich
        )

        with profile_scope("legacy"):
            for url, (raw_bytes, ctype) in payloads.items():
                direct = ingestion._clean_parsed_subjects(
                    ingestion.parse_book_items(raw_bytes, ctype, url)
                )
                fetched_type, fetched_items, resolved = asyncio.run(
                    ingestion._fetch_and_parse_source(url, include_resolved_url=True)
                )
                assert fetched_type == ctype
                assert resolved == url
                assert fetched_items == direct

                preview = asyncio.run(ingestion.preview_source(url))
                assert preview["count"] == len(direct)
                assert [item["title"] for item in preview["sample"]] == [
                    item["title"] for item in direct[:5]
                ]

                with transaction() as con:
                    sid = con.execute(
                        "INSERT INTO sources(name, url, enabled) VALUES(?, ?, 1)",
                        (f"Source {url}", url),
                    ).lastrowid
                source_row = row("SELECT * FROM sources WHERE id=?", (sid,))
                scanned = asyncio.run(ingestion.scan_source(source_row))
                assert scanned == len(direct)

            stored_titles = {
                r["title"] for r in rows("SELECT title FROM candidates")
            }
            assert "ParityRSS Book 0 & Co." in stored_titles
            assert "The Quiet Observatory" in stored_titles
            assert "Northern Archive & Notes" in stored_titles
    finally:
        ingestion.shutdown_source_parse_pool(wait=True)


def test_empty_source_scan_via_subprocess_pool_preserves_existing_candidates(
    isolated_env, monkeypatch
):
    ingestion.shutdown_source_parse_pool(wait=True)
    try:
        async def empty_html_fetch(url: str, **_kwargs):
            return b"<html><body>temporarily unavailable</body></html>", "text/html"

        monkeypatch.setattr(ingestion, "fetch_bytes", empty_html_fetch)

        with profile_scope("legacy"):
            with transaction() as con:
                cursor = con.execute(
                    "INSERT INTO sources(name, url) VALUES(?, ?)",
                    ("Empty source", "https://example.com/empty"),
                )
                con.execute(
                    "INSERT INTO candidates(title, author, source_id, status, normalized_key) VALUES(?, ?, ?, ?, ?)",
                    (
                        "Keep this book",
                        "A Writer",
                        cursor.lastrowid,
                        "recommended",
                        "keep this book a writer",
                    ),
                )
            source = row("SELECT * FROM sources WHERE id=?", (cursor.lastrowid,))
            assert asyncio.run(ingestion.scan_source(source)) == 0
            assert (
                row("SELECT status FROM candidates WHERE title='Keep this book'")["status"]
                == "recommended"
            )
            assert (
                row("SELECT last_status FROM sources WHERE id=?", (cursor.lastrowid,))[
                    "last_status"
                ]
                == "empty:0"
            )
            worker_pids = ingestion._get_source_parse_pool().active_pids()
            assert worker_pids and all(pid != os.getpid() for pid in worker_pids)
    finally:
        ingestion.shutdown_source_parse_pool(wait=True)


def test_subprocess_pool_kills_and_respawns_stuck_worker_on_timeout_while_event_loop_stays_responsive(
    isolated_env, monkeypatch
):
    ingestion.shutdown_source_parse_pool(wait=True)
    try:
        small_rss = _build_rss_feed(2, prefix="Warmup")
        # Build a ~1.8 MB HTML document dense with nested tags so BeautifulSoup
        # blocks inside a single parse call longer than the 0.15s timeout.
        pathological_html = (
            b"<!doctype html><html><body>"
            + (b"<div class='book'><h3><span>Title</span></h3><p><em>By Author</em></p></div>" * 24000)
            + b"</body></html>"
        )
        assert len(pathological_html) <= settings.source_max_bytes

        async def run():
            # 1. Warm up the real spawned subprocess pool and capture worker PID.
            items, _resolvable, title, _candidates = (
                await ingestion._run_in_source_parse_worker(
                    ingestion._parse_initial_source_response,
                    small_rss,
                    "application/rss+xml",
                    "https://feeds.example.test/warmup.xml",
                )
            )
            assert len(items) == 2
            assert title == "Warmup"
            pool = ingestion._get_source_parse_pool()
            pids_before = pool.active_pids()
            assert len(pids_before) == 1
            pid_before = pids_before[0]
            assert pid_before != os.getpid()

            # 2. Enforce a tight configurable timeout and parse pathological HTML while
            #    probing /api/health concurrently on the FastAPI event loop.
            monkeypatch.setattr(settings, "source_parse_timeout_seconds", 0.15)
            transport = httpx.ASGITransport(app=main.app)
            health_latencies_ms: list[float] = []
            loop = asyncio.get_running_loop()

            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                await client.get("/api/health")
                running = True

                async def probe_health():
                    while running:
                        started = loop.time()
                        resp = await client.get("/api/health")
                        assert resp.status_code == 200
                        health_latencies_ms.append((loop.time() - started) * 1000.0)
                        await asyncio.sleep(0.01)

                health_task = asyncio.create_task(probe_health())
                started_parse = time.monotonic()
                try:
                    with pytest.raises(ingestion.SourceParseTimeoutError):
                        await ingestion._run_in_source_parse_worker(
                            ingestion._parse_initial_source_response,
                            pathological_html,
                            "text/html",
                            "https://feeds.example.test/pathological.html",
                        )
                finally:
                    elapsed_parse = time.monotonic() - started_parse
                    running = False
                    await health_task

            assert elapsed_parse < 1.5
            assert health_latencies_ms and statistics.median(health_latencies_ms) < 250.0
            assert _pid_is_gone(pid_before)

            # 3. Restore default timeout and verify a fresh worker subprocess spawns.
            monkeypatch.setattr(settings, "source_parse_timeout_seconds", 30.0)
            recovered_items, _res, recovered_title, _cands = (
                await ingestion._run_in_source_parse_worker(
                    ingestion._parse_initial_source_response,
                    small_rss,
                    "application/rss+xml",
                    "https://feeds.example.test/recovered.xml",
                )
            )
            assert len(recovered_items) == 2
            assert recovered_title == "Warmup"
            pids_after = pool.active_pids()
            assert len(pids_after) == 1
            assert pids_after[0] != pid_before
            assert pids_after[0] != os.getpid()

        asyncio.run(run())
    finally:
        ingestion.shutdown_source_parse_pool(wait=True)


def test_preview_endpoint_returns_503_with_retry_after_when_parse_queue_is_full(
    isolated_env, monkeypatch
):
    ingestion.shutdown_source_parse_pool(wait=True)
    try:
        acct = profiles.create_account("queue-full-user", _fresh_cred())
        with profile_scope(acct["profile_id"]):
            initialize(seed_demo=False)
        headers = _session_headers(acct["id"], acct["profile_id"])

        rss_bytes = _build_rss_feed(2, prefix="QueueTest")
        started_event = threading.Event()
        release_event = threading.Event()
        pool = ingestion._get_source_parse_pool()
        original_execute_sync = pool.execute_sync

        def gated_execute_sync(*args, **kwargs):
            started_event.set()
            release_event.wait(timeout=5.0)
            return original_execute_sync(*args, **kwargs)

        async def fake_fetch_bytes(url: str, **_kwargs):
            return rss_bytes, "application/rss+xml", url, url

        monkeypatch.setattr(ingestion, "SOURCE_PARSE_WORKER_CONCURRENCY", 1)
        monkeypatch.setattr(ingestion, "SOURCE_PARSE_WORKER_MAX_QUEUE", 0)
        monkeypatch.setattr(pool, "execute_sync", gated_execute_sync)
        monkeypatch.setattr(ingestion, "fetch_bytes", fake_fetch_bytes)

        async def run():
            transport = httpx.ASGITransport(app=main.app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                first_task = asyncio.create_task(
                    client.post(
                        "/api/sources/preview",
                        headers=headers,
                        json={"url": "https://feeds.example.test/first.xml"},
                    )
                )
                for _ in range(200):
                    if started_event.is_set():
                        break
                    await asyncio.sleep(0.01)
                assert started_event.is_set()

                saturated_resp = await client.post(
                    "/api/sources/preview",
                    headers=headers,
                    json={"url": "https://feeds.example.test/second.xml"},
                )
                release_event.set()
                first_resp = await first_task
                return first_resp, saturated_resp

        first_resp, saturated_resp = asyncio.run(run())
        assert first_resp.status_code == 200
        assert saturated_resp.status_code == 503
        assert saturated_resp.headers.get("retry-after") == "1"
        assert saturated_resp.headers.get("cache-control") == "private, no-store"
    finally:
        ingestion.shutdown_source_parse_pool(wait=True)


def test_subprocess_propagates_metadata_config_recycles_workers_and_enforces_ipc_limit(
    isolated_env, monkeypatch
):
    ingestion.shutdown_source_parse_pool(wait=True)
    try:
        rss_bytes = _build_rss_feed(10, prefix="SubprocessMeta")

        async def fake_fetch_bytes(url: str, **_kwargs):
            return (
                rss_bytes,
                "application/rss+xml",
                "https://feeds.example.test/meta-canonical.xml#top",
                "https://feeds.example.test/meta-canonical.xml#top",
            )

        monkeypatch.setattr(ingestion, "fetch_bytes", fake_fetch_bytes)
        monkeypatch.setattr(settings, "source_max_items", 3)
        monkeypatch.setattr(ingestion, "SOURCE_PARSE_WORKER_CONCURRENCY", 1)
        monkeypatch.setattr(ingestion, "SOURCE_PARSE_WORKER_MAX_REQUESTS", 2)

        async def run():
            ingestion._LAST_SOURCE_PARSE_URL.set("")
            ingestion._LAST_SOURCE_PARSE_TITLE.set("")
            content_type, items, resolved_url = await ingestion._fetch_and_parse_source(
                "https://feeds.example.test/start.xml",
                include_resolved_url=True,
            )
            assert content_type == "application/rss+xml"
            assert len(items) == 3
            assert resolved_url == "https://feeds.example.test/meta-canonical.xml"
            assert (
                ingestion._LAST_SOURCE_PARSE_URL.get()
                == "https://feeds.example.test/meta-canonical.xml"
            )
            assert ingestion._LAST_SOURCE_PARSE_TITLE.get() == "SubprocessMeta"

            pool = ingestion._get_source_parse_pool()
            first_pid = pool.active_pids()[0]
            assert first_pid != os.getpid()

            # Second request reaches SOURCE_PARSE_WORKER_MAX_REQUESTS == 2 and recycles worker.
            await ingestion._fetch_and_parse_source("https://feeds.example.test/start.xml")
            assert _pid_is_gone(first_pid)

            # Third request spawns a fresh worker PID.
            await ingestion._fetch_and_parse_source("https://feeds.example.test/start.xml")
            second_pid = pool.active_pids()[0]
            assert second_pid != first_pid
            assert second_pid != os.getpid()

            # IPC payload exceeding source_max_bytes is rejected before dispatch.
            monkeypatch.setattr(settings, "source_max_bytes", 256)
            with pytest.raises(ValueError, match="exceeded 256 bytes"):
                await ingestion._run_in_source_parse_worker(
                    ingestion._parse_initial_source_response,
                    b"x" * 512,
                    "application/rss+xml",
                    "https://feeds.example.test/oversized.xml",
                )

        asyncio.run(run())
    finally:
        ingestion.shutdown_source_parse_pool(wait=True)


@pytest.mark.parametrize("enable_loops", [False, True])
def test_lifespan_shutdown_reaps_parser_subprocesses_and_shuts_down_import_executor(
    isolated_env, monkeypatch, enable_loops
):
    ingestion.shutdown_source_parse_pool(wait=True)
    monkeypatch.setattr(settings, "enable_background_loops", enable_loops)

    async def noop_loop(*_args, **_kwargs):
        stop = _args[-1]
        await stop.wait()

    if enable_loops:
        monkeypatch.setattr(main, "worker_loop", noop_loop)
        monkeypatch.setattr(main, "source_scheduler_loop", noop_loop)
        monkeypatch.setattr(main, "digest_scheduler_loop", noop_loop)
        monkeypatch.setattr(main, "goodreads_rss_scheduler_loop", noop_loop)
        monkeypatch.setattr(main, "backup_scheduler_loop", noop_loop)

    rss_bytes = _build_rss_feed(2, prefix="Lifespan")

    async def run():
        worker_pids: list[int] = []
        import_executor_before = None
        async with main.lifespan(main.app):
            await ingestion._run_in_source_parse_worker(
                ingestion._parse_initial_source_response,
                rss_bytes,
                "application/rss+xml",
                "https://feeds.example.test/lifespan.xml",
            )
            worker_pids = ingestion._get_source_parse_pool().active_pids()
            assert worker_pids and all(pid != os.getpid() for pid in worker_pids)

            with profile_scope("legacy"):
                result = await ingestion.run_in_import_worker(lambda: "ok")
                assert result == "ok"
            import_executor_before = ingestion._IMPORT_EXECUTOR
            assert import_executor_before is not None

        assert ingestion._SOURCE_PARSE_POOL is None
        assert all(_pid_is_gone(pid) for pid in worker_pids)
        assert ingestion._IMPORT_EXECUTOR is None
        assert import_executor_before._shutdown is True

        # Subsequent calls cleanly recreate both executors without error.
        with profile_scope("legacy"):
            assert await ingestion.run_in_import_worker(lambda: "recreated") == "recreated"
        items, _res, _title, _cands = await ingestion._run_in_source_parse_worker(
            ingestion._parse_initial_source_response,
            rss_bytes,
            "application/rss+xml",
            "https://feeds.example.test/after-shutdown.xml",
        )
        assert len(items) == 2
        await ingestion.shutdown_source_parse_pool_async()

    asyncio.run(run())


def test_lifespan_shutdown_runs_off_event_loop_with_bounded_wait(
    isolated_env, monkeypatch
):
    monkeypatch.setattr(settings, "enable_background_loops", False)
    monkeypatch.setattr(main, "EXECUTOR_SHUTDOWN_TIMEOUT_SECONDS", 0.15)

    shutdown_threads: list[int] = []
    release_blocker = threading.Event()

    def slow_pool_shutdown(*, wait: bool = True, timeout: float = 5.0) -> None:
        shutdown_threads.append(threading.get_ident())
        release_blocker.wait(timeout=min(0.08, timeout))

    def stuck_import_shutdown(*, wait: bool = True, timeout: float = 5.0) -> None:
        shutdown_threads.append(threading.get_ident())
        # Simulate a slow executor honoring the bounded wait.
        release_blocker.wait(timeout=timeout)

    monkeypatch.setattr(ingestion, "shutdown_source_parse_pool", slow_pool_shutdown)
    monkeypatch.setattr(ingestion, "shutdown_import_executor", stuck_import_shutdown)

    async def run():
        loop_thread = threading.get_ident()
        cm = main.lifespan(main.app)
        await cm.__aenter__()

        started = time.monotonic()
        _, ticks, median_stall_ms = await _run_with_ticker(
            cm.__aexit__(None, None, None)
        )
        elapsed = time.monotonic() - started
        return loop_thread, ticks, median_stall_ms, elapsed

    loop_thread, ticks, median_stall_ms, elapsed = asyncio.run(run())
    release_blocker.set()

    assert len(shutdown_threads) == 2
    assert all(tid != loop_thread for tid in shutdown_threads)
    assert ticks >= 5
    assert median_stall_ms < 250.0
    assert elapsed < 1.0
