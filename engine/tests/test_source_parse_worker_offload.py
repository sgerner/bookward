"""Tests for bounded worker-pool source parsing, event-loop responsiveness, and DOM deduplication."""

from __future__ import annotations

import asyncio
import html
import json
import os
import re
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
from afterword_engine.tenancy import current_profile_id, profile_scope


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
    ticks = 0
    max_stall_ms = 0.0
    loop = asyncio.get_running_loop()

    async def ticker():
        nonlocal ticks, max_stall_ms
        while not task.done():
            started = loop.time()
            await asyncio.sleep(0.005)
            ticks += 1
            max_stall_ms = max(max_stall_ms, (loop.time() - started) * 1000.0 - 5.0)

    ticker_task = asyncio.create_task(ticker())
    try:
        result = await task
    finally:
        await ticker_task
    return result, ticks, max_stall_ms


def test_source_parse_worker_pool_is_bounded_and_propagates_contextvars(
    isolated_env, monkeypatch
):
    assert ingestion.SOURCE_PARSE_WORKER_CONCURRENCY == 2
    assert not hasattr(ingestion, "_SOURCE_PARSE_EXECUTOR")
    assert ingestion.SOURCE_PARSE_WORKER_MAX_QUEUE > 0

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
    active_workers = 0
    peak_active_workers = 0
    observed_parse_threads: list[int] = []
    observed_profiles: set[str | None] = set()
    fetch_threads: list[int] = []

    original_parse_initial = ingestion._parse_initial_source_response

    def slow_tracked_parse(*args, **kwargs):
        nonlocal active_workers, peak_active_workers
        with lock:
            active_workers += 1
            peak_active_workers = max(peak_active_workers, active_workers)
            observed_parse_threads.append(threading.get_ident())
            observed_profiles.add(current_profile_id())
        try:
            time.sleep(0.03)
            return original_parse_initial(*args, **kwargs)
        finally:
            with lock:
                active_workers -= 1

    async def fake_fetch_bytes(url: str, **_kwargs):
        fetch_threads.append(threading.get_ident())
        return feed_payloads[url], "application/rss+xml", url, url

    async def noop_enrich(items, **_kwargs):
        return items

    monkeypatch.setattr(
        ingestion, "_parse_initial_source_response", slow_tracked_parse
    )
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
                counts, ticks, max_stall_ms = await _run_with_ticker(sync_all())
            finally:
                running = False
                await health_task

        return loop_thread, counts, ticks, max_stall_ms, health_latencies_ms

    (
        loop_thread,
        counts,
        ticks,
        max_stall_ms,
        health_latencies_ms,
    ) = asyncio.run(run_eight_way_sync())

    assert counts == [60] * 8
    assert len(observed_parse_threads) == 8
    assert all(tid != loop_thread for tid in observed_parse_threads)
    assert all(tid == loop_thread for tid in fetch_threads)
    assert peak_active_workers == 2
    assert len(set(observed_parse_threads)) <= 2
    assert observed_profiles == {acct["profile_id"]}
    assert ticks >= 10
    assert max_stall_ms < 100.0
    assert health_latencies_ms and max(health_latencies_ms) < 250.0


def test_preview_source_and_api_endpoint_parse_off_event_loop_and_keep_cross_profile_responsive(
    isolated_env, monkeypatch
):
    alice = profiles.create_account("preview-alice", _fresh_cred())
    bob = profiles.create_account("preview-bob", _fresh_cred())
    with profile_scope(alice["profile_id"]):
        initialize(seed_demo=False)
    with profile_scope(bob["profile_id"]):
        initialize(seed_demo=False)
    alice_headers = _session_headers(alice["id"], alice["profile_id"])
    bob_headers = _session_headers(bob["id"], bob["profile_id"])

    rss_bytes = _build_rss_feed(80, prefix="Preview")
    parse_threads: list[int] = []
    original_parse = ingestion._parse_book_items_with_html_soup

    def tracked_parse(*args, **kwargs):
        parse_threads.append(threading.get_ident())
        time.sleep(0.05)
        return original_parse(*args, **kwargs)

    async def fake_fetch_bytes(url: str, **_kwargs):
        return (
            rss_bytes,
            "application/rss+xml",
            "https://feeds.example.test/canonical.xml#frag",
            "https://feeds.example.test/canonical.xml#frag",
        )

    monkeypatch.setattr(ingestion, "_parse_book_items_with_html_soup", tracked_parse)
    monkeypatch.setattr(ingestion, "fetch_bytes", fake_fetch_bytes)

    async def run():
        loop_thread = threading.get_ident()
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
                    _stall,
                ) = await _run_with_ticker(preview_and_read_contextvar())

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
                _endpoint_stall,
            ) = await _run_with_ticker(invoke_endpoint_with_concurrent_requests())

        return (
            loop_thread,
            preview_payload,
            observed_last_parse_url,
            ticks,
            preview_resp,
            bob_sources,
            health_resp,
            endpoint_ticks,
        )

    (
        loop_thread,
        preview_payload,
        observed_last_parse_url,
        ticks,
        preview_resp,
        bob_sources,
        health_resp,
        endpoint_ticks,
    ) = asyncio.run(run())

    assert parse_threads and all(tid != loop_thread for tid in parse_threads)
    assert ticks >= 4
    assert endpoint_ticks >= 4
    assert observed_last_parse_url == "https://feeds.example.test/canonical.xml"
    assert preview_payload["url"] == "https://feeds.example.test/canonical.xml"
    assert preview_payload["count"] == 80
    assert preview_resp.status_code == 200
    assert preview_resp.json() == preview_payload
    assert bob_sources.status_code == 200
    assert health_resp.status_code == 200
    assert health_resp.json() == {"ok": True}


def test_enrich_goodreads_blog_items_parses_tooltips_off_event_loop(monkeypatch):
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
    worker_threads: list[int] = []
    original_helper = ingestion._parse_goodreads_blog_tooltips

    async def fake_tooltips(_client, resource_ids):
        http_threads.append(threading.get_ident())
        assert len(resource_ids) == 40
        return tooltips

    def tracked_tooltip_parse(raw_items, raw_tooltips):
        worker_threads.append(threading.get_ident())
        time.sleep(0.04)
        return original_helper(raw_items, raw_tooltips)

    monkeypatch.setattr(ingestion, "_goodreads_tooltips", fake_tooltips)
    monkeypatch.setattr(
        ingestion, "_parse_goodreads_blog_tooltips", tracked_tooltip_parse
    )

    async def run():
        loop_thread = threading.get_ident()
        enriched, ticks, _stall = await _run_with_ticker(
            ingestion.enrich_goodreads_blog_items(items, client=object())
        )
        return loop_thread, enriched, ticks

    loop_thread, enriched, ticks = asyncio.run(run())

    assert http_threads == [loop_thread]
    assert worker_threads and all(tid != loop_thread for tid in worker_threads)
    assert ticks >= 3
    assert enriched == original_helper(items, tooltips)
    assert enriched[0]["title"] == "Tooltip Title 0 & Edition"
    assert enriched[0]["author"] == "Ada Author 0"
    assert enriched[0]["release_date"] == "2024-01-01"
    assert enriched[0]["date_kind"] == "year"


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

    soup_calls: list[tuple[int, str]] = []
    real_bs = ingestion.BeautifulSoup

    def counting_bs(markup, *args, **kwargs):
        raw_preview = (
            markup.decode("utf-8", errors="ignore")[:40]
            if isinstance(markup, (bytes, bytearray))
            else str(markup)[:40]
        )
        soup_calls.append((threading.get_ident(), raw_preview))
        return real_bs(markup, *args, **kwargs)

    fetch_threads: list[int] = []
    original_prh_parse = ingestion._parse_penguin_random_house_product_items

    def slow_prh_parse(*args, **kwargs):
        time.sleep(0.04)
        return original_prh_parse(*args, **kwargs)

    async def fake_fetch(url: str, client=None):
        fetch_threads.append(threading.get_ident())
        assert url == product_url
        return product_html, "text/html"

    monkeypatch.setattr(ingestion, "BeautifulSoup", counting_bs)
    monkeypatch.setattr(
        ingestion, "_parse_penguin_random_house_product_items", slow_prh_parse
    )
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
            enriched, ticks, _stall = await _run_with_ticker(
                ingestion.enrich_penguin_random_house_items(candidate_input)
            )
            soup_count_after_enrich = len(soup_calls)
            resolved = await ingestion.resolve_penguin_random_house_product_description(
                {
                    "title": "The Glass Archive",
                    "author": "Claire Novak",
                    "source_url": product_url,
                    "isbn13": "9780306406157",
                }
            )
        return loop_thread, enriched, ticks, soup_count_after_enrich, resolved

    (
        loop_thread,
        enriched,
        ticks,
        soup_count_after_enrich,
        resolved,
    ) = asyncio.run(run())

    assert fetch_threads == [loop_thread, loop_thread]
    assert ticks >= 3
    # Exactly 1 BeautifulSoup parse for the product HTML in enrich_penguin_random_house_items
    # and 1 in resolve_penguin_random_house_product_description — never 2 per product page,
    # and zero BeautifulSoup calls on the event loop thread.
    assert soup_count_after_enrich == 1
    assert len(soup_calls) == 2
    assert all(tid != loop_thread for tid, _ in soup_calls)

    expected_description = "An archivist uncovers a vanished city & its secret history."
    assert enriched[0]["description"] == expected_description
    assert enriched[0]["isbn13"] == "9780306406157"
    assert enriched[0]["cover_url"] == "https://images1.penguinrandomhouse.com/cover/9780306406157"
    assert enriched[0]["release_date"] == "2025-09-02"
    assert enriched[0]["_description_provider"] == "penguinrandomhouse"
    assert resolved["description"] == expected_description
    assert resolved["isbn13"] == "9780306406157"
    assert resolved["isbn10"] == ""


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

    soup_calls: list[tuple[int, bytes | str]] = []
    real_bs = ingestion.BeautifulSoup

    def counting_bs(markup, *args, **kwargs):
        soup_calls.append((threading.get_ident(), markup))
        return real_bs(markup, *args, **kwargs)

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

    monkeypatch.setattr(ingestion, "BeautifulSoup", counting_bs)
    monkeypatch.setattr(ingestion, "validate_public_url", fake_validate)
    monkeypatch.setattr(ingestion, "fetch_bytes", fake_fetch_bytes)

    async def run():
        loop_thread = threading.get_ident()
        ingestion._LAST_SOURCE_PARSE_URL.set("")
        content_type, items, resolved_url = await ingestion._fetch_and_parse_source(
            landing_url, include_resolved_url=True
        )
        last_parse_url = ingestion._LAST_SOURCE_PARSE_URL.get()
        return loop_thread, content_type, items, resolved_url, last_parse_url

    loop_thread, content_type, items, resolved_url, last_parse_url = asyncio.run(run())

    # Validator and HTTP fetches ran strictly on the event loop; unsafe feed was never fetched.
    assert validator_calls == [
        (loop_thread, discovered_feed),
        (loop_thread, unsafe_feed),
    ]
    assert fetch_calls == [
        (loop_thread, landing_url),
        (loop_thread, discovered_feed),
    ]
    # Landing HTML was parsed into BeautifulSoup ONCE (reused across item parsing and feed ranking),
    # and every BeautifulSoup call ran on a worker thread.
    html_doc_parses = [m for _tid, m in soup_calls if m == landing_html]
    assert len(html_doc_parses) == 1
    assert all(tid != loop_thread for tid, _m in soup_calls)
    # _LAST_SOURCE_PARSE_URL updated on the event loop to the fragment-stripped discovered feed URL.
    assert last_parse_url == "https://cdn.example.test/feeds/books-v2.xml"
    assert resolved_url == "https://cdn.example.test/feeds/books-v2.xml"
    assert content_type == "application/rss+xml"
    assert len(items) == 4
    assert items[0]["title"] == "Discovered Book 0 & Co."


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


def test_monkeypatched_parsers_intercept_worker_calls_and_preserve_existing_candidates(
    isolated_env, monkeypatch
):
    call_threads: list[tuple[str, int]] = []

    async def empty_html_fetch(url: str, **_kwargs):
        return b"<html><head><link rel='alternate' type='application/rss+xml' href='https://example.com/feed.xml'></head><body>temporarily unavailable</body></html>", "text/html"

    def patched_parse_book_items(*_args):
        call_threads.append(("parse_book_items", threading.get_ident()))
        return []

    def patched_discover_feed_urls(*_args, **_kwargs):
        call_threads.append(("discover_feed_urls", threading.get_ident()))
        return []

    monkeypatch.setattr(ingestion, "fetch_bytes", empty_html_fetch)
    monkeypatch.setattr(ingestion, "parse_book_items", patched_parse_book_items)
    monkeypatch.setattr(ingestion, "discover_feed_urls", patched_discover_feed_urls)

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
        loop_thread = threading.get_ident()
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

    assert [name for name, _tid in call_threads] == [
        "parse_book_items",
        "discover_feed_urls",
    ]
    assert all(tid != loop_thread for _name, tid in call_threads)

    # Also verify monkeypatching _penguin_random_house_page_metadata still intercepts PRH loads.
    prh_url = "https://www.penguinrandomhouse.com/books/999/override-book"
    prh_meta_threads: list[int] = []

    async def prh_fetch(_url: str, client=None):
        return b"<html><body>custom</body></html>", "text/html"

    def patched_prh_meta(_content, _source_url):
        prh_meta_threads.append(threading.get_ident())
        return {
            "title": "Override Book",
            "author": "Override Author",
            "description": "Custom patched publisher description.",
            "isbn13": "9780306406157",
            "isbn10": "0306406152",
        }

    monkeypatch.setattr(ingestion, "fetch_bytes", prh_fetch)
    monkeypatch.setattr(
        ingestion, "_penguin_random_house_page_metadata", patched_prh_meta
    )

    loaded = asyncio.run(ingestion._load_penguin_random_house_product_items(prh_url))
    assert loaded == [
        {
            "title": "Override Book",
            "author": "Override Author",
            "description": "Custom patched publisher description.",
            "isbn13": "9780306406157",
            "isbn10": "0306406152",
            "source_url": prh_url,
        }
    ]
    assert prh_meta_threads and prh_meta_threads[0] != threading.get_ident()


def _pid_is_gone(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False
    return False


def test_entry_html_entity_reparse_guard_skips_plain_entities_and_preserves_escaped_html(
    monkeypatch,
):
    fragment_parse_calls = 0
    real_extract = ingestion._extract_html_fragment_books

    def counting_extract(*args, **kwargs):
        nonlocal fragment_parse_calls
        fragment_parse_calls += 1
        return real_extract(*args, **kwargs)

    monkeypatch.setattr(ingestion, "_extract_html_fragment_books", counting_extract)
    monkeypatch.setattr(ingestion, "SOURCE_FEED_HTML_MAX_FRAGMENTS", 300)
    monkeypatch.setattr(ingestion, "SOURCE_FEED_HTML_MAX_BYTES", 2_000_000)

    # 250-entry XML feed with standard &amp; and &mdash; entities inside HTML descriptions
    # must trigger at most 1 BeautifulSoup fragment parse per entry (zero redundant second parses).
    entries = []
    for idx in range(250):
        entries.append(
            f"""<item>
              <title>Essay {idx} by Author {idx}</title>
              <link>https://journal.example.test/posts/{idx}</link>
              <description>&lt;p&gt;Reflections on volume {idx} &amp;amp; craft &amp;mdash; part {idx}.&lt;/p&gt;</description>
            </item>"""
        )
    xml_doc = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<rss version="2.0"><channel><title>Entities</title>{"".join(entries)}</channel></rss>'
    ).encode("utf-8")

    fragment_parse_calls = 0
    items = ingestion.parse_book_items(
        xml_doc, "application/rss+xml", "https://journal.example.test/feed.xml"
    )
    assert len(items) == 250
    assert fragment_parse_calls == 250

    # Escaped '<' that does NOT introduce a new HTML tag (e.g. "5 &lt; 10") must also
    # skip the second BeautifulSoup pass.
    fragment_parse_calls = 0
    no_new_tag = ingestion._parse_entry_html_books(
        ["<p>Score 5 &lt; 10 &amp; 20 &mdash; notes.</p>"],
        "https://journal.example.test/post",
    )
    assert no_new_tag == []
    assert fragment_parse_calls == 1

    # Single-escaped (&lt;, &#60;, &#x3c;) and double-escaped (&amp;lt;) HTML fragments
    # that introduce real book markup MUST still extract books identically.
    escaped_variants = [
        "<p>&lt;article class=&quot;book-card&quot;&gt;&lt;h3 class=&quot;book-title&quot;&gt;The Lathe of Heaven&lt;/h3&gt;&lt;span class=&quot;author-name&quot;&gt;by Ursula K. Le Guin&lt;/span&gt;&lt;/article&gt;</p>",
        "<p>&#60;article class=\"book-card\"&#62;&#60;h3 class=\"book-title\"&#62;The Left Hand of Darkness&#60;/h3&#62;&#60;span class=\"author-name\"&#62;by Ursula K. Le Guin&#60;/span&#62;&#60;/article&#62;</p>",
        "<p>&#x3c;article class=\"book-card\"&#x3e;&#x3c;h3 class=\"book-title\"&#x3e;The Dispossessed&#x3c;/h3&#x3e;&#x3c;span class=\"author-name\"&#x3e;by Ursula K. Le Guin&#x3c;/span&#x3e;&#x3c;/article&#x3e;</p>",
        "&amp;lt;article class=&amp;quot;book-card&amp;quot;&amp;gt;&amp;lt;h3 class=&amp;quot;book-title&amp;quot;&amp;gt;Earthsea&amp;lt;/h3&amp;gt;&amp;lt;span class=&amp;quot;author-name&amp;quot;&amp;gt;by Ursula K. Le Guin&amp;lt;/span&amp;gt;&amp;lt;/article&amp;gt;",
    ]
    for fragment in escaped_variants:
        extracted = ingestion._parse_entry_html_books(
            [fragment],
            "https://journal.example.test/roundup",
        )
        assert len(extracted) == 1, f"Expected book extraction for {fragment!r}"
        assert extracted[0]["author"] == "Ursula K. Le Guin"


def test_feed_parsers_respect_html_budgets_and_early_exit_at_max_items(monkeypatch):
    fragment_parse_calls = 0
    real_extract = ingestion._extract_html_fragment_books

    def counting_extract(*args, **kwargs):
        nonlocal fragment_parse_calls
        fragment_parse_calls += 1
        return real_extract(*args, **kwargs)

    monkeypatch.setattr(ingestion, "_extract_html_fragment_books", counting_extract)

    authors = [
        "Elena Vance",
        "Marcus Lind",
        "Claire Novak",
        "Julian Mercer",
        "Nadia Okafor",
        "Soren Halvorsen",
        "Priya Nair",
        "Tomasz Kowalski",
        "Miriam Alcott",
        "Devon Holloway",
    ]

    # 1. XML feed early exit at max_items
    xml_entries = [
        {
            "title": f"Post {idx}",
            "link": f"https://books.example.test/post-{idx}",
            "description": (
                f'<article class="book-card">'
                f'<h3 class="book-title">The Archive Volume {idx}</h3>'
                f'<span class="author-name">by {authors[idx % len(authors)]}</span>'
                f"</article>"
            ),
        }
        for idx in range(20)
    ]
    fragment_parse_calls = 0
    xml_items = ingestion._parse_xml_feed_items(
        xml_entries,
        "https://books.example.test/feed.xml",
        parse_config=ingestion.SourceParseConfig(
            source_max_items=3,
            source_max_bytes=2_000_000,
            html_max_fragments=100,
            html_max_bytes=500_000,
            html_max_seconds=5.0,
        ),
    )
    assert len(xml_items) == 3
    assert fragment_parse_calls == 3

    # 2. XML feed fragment and byte budgets
    plain_html_entries = [
        {
            "title": f"Note {idx} by {authors[idx % len(authors)]}",
            "link": f"https://books.example.test/note-{idx}",
            "description": f"<p>{'x' * 120} note {idx}</p>",
        }
        for idx in range(20)
    ]
    fragment_parse_calls = 0
    ingestion._parse_xml_feed_items(
        plain_html_entries,
        "https://books.example.test/feed.xml",
        parse_config=ingestion.SourceParseConfig(
            source_max_items=50,
            source_max_bytes=2_000_000,
            html_max_fragments=4,
            html_max_bytes=500_000,
            html_max_seconds=5.0,
        ),
    )
    assert fragment_parse_calls == 4

    fragment_parse_calls = 0
    ingestion._parse_xml_feed_items(
        plain_html_entries,
        "https://books.example.test/feed.xml",
        parse_config=ingestion.SourceParseConfig(
            source_max_items=50,
            source_max_bytes=2_000_000,
            html_max_fragments=100,
            html_max_bytes=350,
            html_max_seconds=5.0,
        ),
    )
    assert fragment_parse_calls <= 2

    # 3. JSON feed early exit at max_items and fragment budget
    json_payload = {
        "version": "https://jsonfeed.org/version/1.1",
        "title": "JSON Roundup",
        "items": [
            {
                "id": f"item-{idx}",
                "url": f"https://books.example.test/json-{idx}",
                "title": f"JSON Post {idx}",
                "content_html": (
                    f'<article class="book-card">'
                    f'<h3 class="book-title">The Lantern Volume {idx}</h3>'
                    f'<span class="author-name">by {authors[idx % len(authors)]}</span>'
                    f"</article>"
                ),
            }
            for idx in range(20)
        ],
    }
    fragment_parse_calls = 0
    json_items = ingestion._parse_json_feed_items(
        json_payload,
        "https://books.example.test/feed.json",
        parse_config=ingestion.SourceParseConfig(
            source_max_items=4,
            source_max_bytes=2_000_000,
            html_max_fragments=100,
            html_max_bytes=500_000,
            html_max_seconds=5.0,
        ),
    )
    assert len(json_items) == 4
    assert fragment_parse_calls == 4

    json_plain_payload = {
        "version": "https://jsonfeed.org/version/1.1",
        "title": "JSON Plain",
        "items": [
            {
                "id": f"plain-{idx}",
                "url": f"https://books.example.test/plain-{idx}",
                "title": f"Essay {idx} by {authors[idx % len(authors)]}",
                "content_html": f"<p>{'y' * 120} paragraph {idx}</p>",
            }
            for idx in range(20)
        ],
    }
    fragment_parse_calls = 0
    ingestion._parse_json_feed_items(
        json_plain_payload,
        "https://books.example.test/feed.json",
        parse_config=ingestion.SourceParseConfig(
            source_max_items=50,
            source_max_bytes=2_000_000,
            html_max_fragments=3,
            html_max_bytes=500_000,
            html_max_seconds=5.0,
        ),
    )
    assert fragment_parse_calls == 3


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

            # 2. Enforce a tight wall-clock timeout and parse pathological HTML while
            #    probing /api/health concurrently on the FastAPI event loop.
            monkeypatch.setattr(ingestion, "SOURCE_PARSE_TIMEOUT_SECONDS", 0.15)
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
            assert health_latencies_ms and max(health_latencies_ms) < 250.0
            assert _pid_is_gone(pid_before)

            # 3. Restore normal timeout and verify a fresh worker subprocess spawns.
            monkeypatch.setattr(ingestion, "SOURCE_PARSE_TIMEOUT_SECONDS", 5.0)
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
    acct = profiles.create_account("queue-full-user", _fresh_cred())
    with profile_scope(acct["profile_id"]):
        initialize(seed_demo=False)
    headers = _session_headers(acct["id"], acct["profile_id"])

    rss_bytes = _build_rss_feed(2, prefix="QueueTest")
    started_event = threading.Event()
    release_event = threading.Event()
    original_parse = ingestion._parse_initial_source_response

    def blocking_parse(*args, **kwargs):
        started_event.set()
        release_event.wait(timeout=5.0)
        return original_parse(*args, **kwargs)

    async def fake_fetch_bytes(url: str, **_kwargs):
        return rss_bytes, "application/rss+xml", url, url

    monkeypatch.setattr(ingestion, "SOURCE_PARSE_WORKER_CONCURRENCY", 1)
    monkeypatch.setattr(ingestion, "SOURCE_PARSE_WORKER_MAX_QUEUE", 0)
    monkeypatch.setattr(ingestion, "_parse_initial_source_response", blocking_parse)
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
        ingestion.shutdown_source_parse_pool(wait=True)

    asyncio.run(run())
